"""A locked database makes a job wait. It never ends a worker or loses work."""

from __future__ import annotations

import sqlite3
import threading
from contextlib import closing, contextmanager
from importlib import import_module
from unittest.mock import MagicMock

import pytest
from passive_run_support import passive_run
from sqlalchemy import event
from test_mcp_completion import (
    _pending_work_id,
    _resolve_in_project,
    _translation_window_packet,
)
from test_mcp_completion import passive_app as passive_app
from test_translator_cancellation_maintenance import _operation, _owner, _project
from test_translator_cancellation_maintenance import app as app

_ROOT = "iarf" + "_assistant"
_database = import_module(f"{_ROOT}.database_utils")
_documents = import_module(f"{_ROOT}.addons.doc_processor.worker")
_jobs = import_module(f"{_ROOT}.core.mcp_jobs")
_models = import_module(f"{_ROOT}.models")
_operations = import_module(f"{_ROOT}.addons.translator.operations")
_parser = import_module(f"{_ROOT}.addons.doc_processor.parsers.pdf_parser")
_queue = import_module(f"{_ROOT}.core.task_queue")
_render = import_module(f"{_ROOT}.addons.doc_processor.parsers.pdf_render_pool")
_store = import_module(f"{_ROOT}.core.safe_sqlite_store")
_translator = import_module(f"{_ROOT}.addons.translator.models")
_worker = import_module(f"{_ROOT}.addons.translator.worker")
db = import_module(f"{_ROOT}.extensions").db


@contextmanager
def _held_writer(path):
    """Hold the write lock of a SQLite file, as another process would."""

    with closing(sqlite3.connect(path, timeout=1, isolation_level=None)) as other:
        other.execute("BEGIN IMMEDIATE")
        try:
            yield other
        finally:
            if other.in_transaction:
                other.execute("ROLLBACK")


def _locked() -> sqlite3.OperationalError:
    return sqlite3.OperationalError("database is locked")


def _work_off(queue, handlers, addon_id="busy-test"):
    """Run the real loop of a worker until its queue has been empty for a second."""

    worker = object.__new__(_queue.WorkerNode)
    worker.addon_id = addon_id
    worker.handlers = handlers
    worker.idle_timeout = 1
    worker._get_task_queue = lambda: queue
    worker._run_loop()


@pytest.fixture
def queue(tmp_path, monkeypatch):
    monkeypatch.setattr(_queue, "STATUS_RETRY_SECONDS", 0.05)
    opened = _queue.TaskQueue(str(tmp_path), "busy-test", mirror_runtime=False)
    yield opened
    opened.cache.close()


def test_a_store_opens_while_another_process_writes(tmp_path):
    path = tmp_path / "queue.sqlite3"
    with closing(_store.JsonSQLiteStore(path, timeout=5)) as first:
        first.set("status", {"progress": 1})
    with (
        _held_writer(path),
        closing(_store.JsonSQLiteStore(path, timeout=0.1)) as second,
    ):
        assert second.get("status") == {"progress": 1}


def test_an_error_text_with_half_a_character_is_stored(queue):
    def fail(_payload, _queue_, _job_id):
        raise ValueError("bad text \ud83d")

    job_id = queue.enqueue("fail", {})
    _work_off(queue, {"fail": fail})
    status = queue.get_status(job_id)
    assert status["status"] == "failed"
    assert status["error"] == "bad text \\ud83d"


def _nested(depth: int) -> dict:
    value: dict = {}
    for _ in range(depth):
        value = {"in": value}
    return value


@pytest.mark.parametrize("result", [{"value": {1, 2}}, _nested(200_000)])
def test_a_result_that_cannot_be_stored_fails_its_job(queue, result):
    runs = []
    job_id = queue.enqueue("odd", {})
    _work_off(queue, {"odd": lambda *_a: runs.append(1) or result})
    assert queue.get_status(job_id)["status"] == "failed"
    assert runs == [1]


def test_finished_work_is_recorded_once_the_queue_is_free(queue, monkeypatch):
    runs = []
    job_id = queue.enqueue("work", {})
    real = queue.set_status
    refusals = []

    def busy_at_the_end(identity, status, *args, **kwargs):
        if status.get("status") == "completed" and len(refusals) < 2:
            refusals.append(status)
            raise _locked()
        return real(identity, status, *args, **kwargs)

    monkeypatch.setattr(queue, "set_status", busy_at_the_end)
    _work_off(queue, {"work": lambda *_a: runs.append(1) or {"done": True}})
    assert len(refusals) == 2 and runs == [1]
    assert queue.get_status(job_id)["status"] == "completed"


def test_a_worker_survives_a_status_it_cannot_write(queue, monkeypatch):
    first, second = queue.enqueue("work", {"n": 1}), queue.enqueue("work", {"n": 2})
    real = queue.set_status
    refusals = []

    def busy_once(identity, status, *args, **kwargs):
        if status.get("status") == "processing" and not refusals:
            refusals.append(identity)
            raise _locked()
        return real(identity, status, *args, **kwargs)

    monkeypatch.setattr(queue, "set_status", busy_once)
    runs = []
    _work_off(queue, {"work": lambda payload, *_a: runs.append(payload["n"]) or {}})
    assert refusals == [first]
    assert sorted(runs) == [1, 2]
    for job_id in (first, second):
        assert queue.get_status(job_id)["status"] == "completed"


def test_a_claim_is_renewed_again_after_one_failure():
    stop = MagicMock()
    stop.wait.side_effect = [False, False, True]
    queue = MagicMock()
    queue.renew_claim.side_effect = [_locked(), True]
    node = _queue.WorkerNode("unused", "demo", mirror_runtime=False)
    node._renew_queue_claim(queue, "claim", stop)
    assert queue.renew_claim.call_count == 2


# --- Work for an external agent ---


def _database_path() -> str:
    return str(db.engine.url.database)


def _wait_briefly(monkeypatch):
    monkeypatch.setenv("CARLINA_DB_WRITE_RETRY_SECONDS", "0.2")
    db.session.connection().exec_driver_sql("PRAGMA busy_timeout=50")
    db.session.rollback()


def test_a_locked_database_leaves_no_half_created_work(passive_app, monkeypatch):
    _wait_briefly(monkeypatch)
    packet = _translation_window_packet(indexed=True)
    with (
        _held_writer(_database_path()),
        pytest.raises(_database.DatabaseBusyError) as busy,
    ):
        _resolve_in_project(passive_app, packet)
    assert _jobs.is_store_conflict(busy.value)
    assert _models.McpWorkItem.query.count() == 0
    db.session.rollback()

    work_id = _pending_work_id(passive_app, packet)
    assert [item.id for item in _models.McpWorkItem.query.all()] == [work_id]
    execution = db.session.get(_models.McpExecution, passive_app)
    assert execution.status == "waiting_external"


def test_work_is_created_although_somebody_commits_in_between(passive_app, monkeypatch):
    real = _jobs._matching_work
    visits = []

    def commit_elsewhere(*args):
        found = real(*args)
        visits.append(found)
        if len(visits) == 1:
            with closing(sqlite3.connect(_database_path(), timeout=5)) as other:
                other.execute(
                    "INSERT INTO user(email, password_hash) VALUES ('b@example.test', 'x')"
                )
                other.commit()
        return found

    monkeypatch.setattr(_jobs, "_matching_work", commit_elsewhere)
    assert _pending_work_id(passive_app, _translation_window_packet(indexed=True))
    assert _models.McpWorkItem.query.count() == 1


def test_the_packet_is_encoded_before_the_lock_is_taken(passive_app, monkeypatch):
    content = import_module(f"{_ROOT}.core.encryption").EncryptionService
    names = [name for name in dir(content) if name.startswith("encrypt")]
    assert names
    held = []

    def spy(name):
        real = getattr(content, name)

        def encrypt(self, *args, **kwargs):
            driver = db.session.connection().connection.driver_connection
            held.append(driver.in_transaction)
            return real(self, *args, **kwargs)

        monkeypatch.setattr(content, name, encrypt)

    for name in names:
        spy(name)
    _pending_work_id(passive_app, _translation_window_packet(indexed=True))
    assert held and not held[0]


def test_a_status_that_cannot_be_shown_discards_nothing(
    passive_app, queue, monkeypatch
):
    monkeypatch.setattr(queue, "mirror_runtime", True)
    _wait_briefly(monkeypatch)
    execution = db.session.get(_models.McpExecution, passive_app)
    execution.status = "suspended"
    with _held_writer(_database_path()):
        queue.set_status("job", {"status": "processing", "user_id": 1})
    assert queue.get_status("job")["status"] == "processing"
    assert execution in db.session.dirty and execution.status == "suspended"
    assert _models.RuntimeJob.query.count() == 0

    # Once the database is free, the status is shown and both are saved.
    queue.set_status("job", {"status": "completed"})
    assert not db.session.dirty
    db.session.rollback()
    assert execution.status == "suspended"
    assert _models.RuntimeJob.query.one().status == "completed"


def test_a_refused_status_leaves_the_other_changes_alone(
    passive_app, queue, monkeypatch
):
    monkeypatch.setattr(queue, "mirror_runtime", True)
    db.session.add(
        _models.RuntimeJob(id="job", source_type="workflow", status="running")
    )
    db.session.commit()
    execution = db.session.get(_models.McpExecution, passive_app)
    execution.status = "suspended"
    queue.set_status("job", {"status": "completed"})
    db.session.rollback()
    assert execution.status == "suspended"
    assert _models.RuntimeJob.query.one().status == "running"


def _run_two_jobs(queue, first):
    """Let one worker take a job that goes wrong, and then another one."""

    states = []

    def second(_payload, _queue_, _job_id):
        rows = db.session.query(_models.McpExecution)
        states.extend(row.status for row in rows)

    jobs = [queue.enqueue("first", {}), queue.enqueue("second", {})]
    _work_off(queue, {"first": first, "second": second})
    return [queue.get_status(job)["status"] for job in jobs], states


@pytest.mark.parametrize("refused", ["by a busy database", "by a rule", "at the end"])
def test_a_job_with_refused_changes_does_not_stop_the_next_one(
    passive_app, queue, monkeypatch, refused
):
    monkeypatch.setattr(queue, "mirror_runtime", True)
    path = db.engine.url.database
    runs = []

    def refuse(_connection):
        event.remove(db.engine, "commit", refuse)
        raise _locked()

    def first(_payload, _queue_, _job_id):
        runs.append(1)
        db.session.get(_models.McpExecution, passive_app).status = "suspended"
        if refused == "by a busy database":
            db.session.connection().exec_driver_sql("PRAGMA busy_timeout=50")
            with _held_writer(path):
                db.session.commit()
        elif refused == "by a rule":
            db.session.add(_models.RuntimeJob(id=None, source_type=None))
        else:
            event.listen(db.engine, "commit", refuse)
        raise ValueError("the job's own error")

    ended, states = _run_two_jobs(queue, first)
    assert ended == ["failed", "completed"]
    assert runs == [1]
    assert states and "suspended" not in states


def test_progress_that_cannot_be_stored_leaves_the_run_alone(tmp_path):
    with passive_run(tmp_path, pages=1, batches=[(1, 1)]) as run:
        document = db.session.get(_documents.ProcessedDocument, "synthetic")
        report = _documents._make_document_progress_callback(document, None, run.job_id)
        db.session.connection().exec_driver_sql("PRAGMA busy_timeout=50")
        db.session.rollback()
        with _held_writer(db.engine.url.database):
            report(40, "Page 1")
        assert document.settings.get("progress_msg") != "Page 1"
        report(60, "Page 2")
        db.session.expire_all()
        assert document.settings["progress_msg"] == "Page 2"


def test_two_workers_create_one_item_for_one_request(passive_app):
    from flask import current_app

    application = current_app._get_current_object()
    packet = _translation_window_packet(indexed=True)
    start = threading.Barrier(2)
    found, errors = [], []

    def create():
        with application.app_context():
            try:
                start.wait(timeout=5)
                found.append(_jobs.get_or_create_work(passive_app, packet).work_item_id)
            except Exception as exc:
                errors.append(exc)
            finally:
                db.session.remove()

    threads = [threading.Thread(target=create) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=20)
    assert errors == []
    assert len(found) == 2 and len(set(found)) == 1


# --- Translation jobs ---


def test_a_superseded_attempt_gives_the_write_lock_back(passive_app):
    superseded = import_module(f"{_ROOT}.core.mcp_completion").PassiveAttemptSuperseded

    def replaced(session):
        session.execute(db.text("UPDATE mcp_execution SET status = status"))
        raise superseded()

    with pytest.raises(superseded):
        _database.run_transaction_with_retry(
            db.session, replaced, operation_name="test"
        )
    with _held_writer(_database_path()):
        pass


def _translation(key="busy", kind="document_block_translate"):
    owner = _owner(f"{key}@example.test")
    project = _project(owner, key)
    operation = _operation(project, key, kind)
    return {
        "project_id": project.id,
        "operation_id": operation.id,
        "user_id": owner.id,
    }


def _stored(payload):
    db.session.expire_all()
    return db.session.get(_translator.TranslationOperation, payload["operation_id"])


@pytest.mark.parametrize(
    "conflict",
    [
        _database.DatabaseBusyError("step", attempts=3, elapsed_seconds=20),
        _jobs.McpWorkError("execution_conflict", "x", status_code=409, retryable=True),
        _worker.JobRetryLaterError("later", delay_seconds=7),
        _locked(),  # The queue is a file of its own.
    ],
)
def test_a_translation_waits_for_the_database_and_goes_on(app, conflict):
    payload = _translation()
    runs = []

    def handler(_payload, _queue_, _job):
        runs.append(1)
        if len(runs) == 1:
            raise conflict
        return {"ok": True}

    guarded = _worker._guard_project_job(handler)
    queue = MagicMock()
    queue.is_cancel_requested.return_value = False
    with pytest.raises(_worker.JobRetryLaterError):
        guarded(payload, queue, "job-1")
    waiting = _stored(payload)
    assert waiting.state == "running" and waiting.queue_job_id == "job-1"
    assert waiting.error_code is None

    assert guarded(payload, queue, "job-1") == {"ok": True}
    assert runs == [1, 1]


def test_a_translation_that_cannot_be_claimed_yet_waits(app, monkeypatch):
    payload = _translation("claim")

    def conflict(*_a, **_k):
        raise _operations.TranslationOperationTransitionConflict(
            payload["operation_id"], expected_version=1
        )

    monkeypatch.setattr(_worker, "claim_operation", conflict)
    guarded = _worker._guard_project_job(lambda *_a: pytest.fail("ran"))
    with pytest.raises(_worker.JobRetryLaterError):
        guarded(payload, MagicMock(), "job-1")
    assert _stored(payload).state == "queued"


def test_the_model_is_asked_again_before_the_delivery_waits():
    conflict, failure = _locked(), RuntimeError("no answer")
    last = _worker.MAX_PROVIDER_FAILURES_PER_TURN
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(_worker, "db", MagicMock())
        assert _worker._may_ask_again(conflict, last - 1)
        assert _worker._may_ask_again(failure, last - 1)
        assert not _worker._may_ask_again(failure, last)
        with pytest.raises(sqlite3.OperationalError):
            _worker._may_ask_again(conflict, last)
        assert _worker.db.session.rollback.call_count == 2


def test_a_superseded_attempt_drops_what_was_written_before_it(passive_app):
    superseded = import_module(f"{_ROOT}.core.mcp_completion").PassiveAttemptSuperseded

    def replaced(_resolution):
        raise superseded()

    db.session.execute(db.text("UPDATE mcp_execution SET status = status"))
    with pytest.raises(superseded):
        _jobs.get_or_create_work(
            passive_app,
            _translation_window_packet(indexed=True),
            before_commit=replaced,
        )
    with _held_writer(_database_path()):
        pass
    assert _models.McpWorkItem.query.count() == 0


def test_a_real_failure_still_ends_the_translation(app):
    payload = _translation("real")

    def handler(*_a):
        raise RuntimeError("no such font")

    with pytest.raises(RuntimeError):
        _worker._guard_project_job(handler)(payload, MagicMock(), "job-1")
    assert _stored(payload).state == "failed"


def test_the_queue_offers_a_waiting_translation_again(app, queue, monkeypatch):
    payload = _translation("loop")
    monkeypatch.setattr(_worker, "BUSY_RETRY_SECONDS", 0.05)
    runs = []

    def handler(_payload, _queue_, _job):
        runs.append(1)
        if len(runs) == 1:
            raise _database.DatabaseBusyError("step", attempts=1, elapsed_seconds=1)
        return {"ok": True}

    job_id = queue.enqueue("translate", payload)
    _work_off(queue, {"translate": _worker._guard_project_job(handler)})
    assert runs == [1, 1]
    assert queue.get_status(job_id)["status"] == "completed"


def test_a_waiting_export_can_be_cancelled(app, queue, monkeypatch):
    payload = _translation("cancel", "document_block_export")
    monkeypatch.setattr(_worker, "BUSY_RETRY_SECONDS", 0.05)
    runs = []

    def handler(_payload, _queue_, job_id):
        runs.append(1)
        _operations.request_cancellation(_stored(payload))
        db.session.commit()
        queue.set_status(job_id, {"cancel_requested": True})
        raise _locked()

    job_id = queue.enqueue("export_document_blocks", payload)
    guarded = _worker._guard_project_job(handler)
    _work_off(queue, {"export_document_blocks": guarded}, "translator")
    assert runs == [1]
    assert queue.get_status(job_id)["status"] == "cancelled"
    assert _stored(payload).state == "cancelled"


# --- Documents ---


def test_a_document_waits_for_its_queue(tmp_path, monkeypatch):
    with passive_run(tmp_path, pages=2, batches=[(1, 2)]) as run:
        real = run.queue.set_status
        refusals = []

        def busy_once(*args, **kwargs):
            if not refusals:
                refusals.append(1)
                raise _locked()
            return real(*args, **kwargs)

        monkeypatch.setattr(run.queue, "set_status", busy_once)
        with pytest.raises(_queue.JobRetryLaterError):
            run.poll()
        document, _execution = run.state()
        assert document.status != "error" and document.error_message is None
        assert run.poll() is None


def test_a_busy_database_does_not_skip_the_evaluation():
    parser = object.__new__(_parser.PdfParser)
    parser.llm_service = MagicMock()
    parser.settings = {"mcp_execution_mode": "passive", "pdf_options": {}}
    parser._evaluation_prompt_template = "{original_prompt}\n{original_output}"
    parser._completion_kwargs = MagicMock(return_value={})
    parser._record_model_use = MagicMock()
    parser._record_evaluation_decision = MagicMock()
    parser._uses_passive_page_batches = lambda: True
    parser._completion_with_provider_fallback = MagicMock(side_effect=_BUSY)
    page = "<main_content><p>Text.</p></main_content><footnotes></footnotes>"
    with pytest.raises(_database.DatabaseBusyError):
        parser._evaluate_output("Prompt.", page, "test/model", page_number=3)
    parser._record_evaluation_decision.assert_not_called()


def _busy_once(monkeypatch, error):
    """Let the first attempt to store a packet fail."""

    real = _jobs.get_or_create_work
    calls = []

    def busy_once(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise error
        return real(*args, **kwargs)

    monkeypatch.setattr(_jobs, "get_or_create_work", busy_once)


_BUSY = _database.DatabaseBusyError("step", attempts=3, elapsed_seconds=20)


def test_prepared_metadata_survives_a_locked_database(tmp_path, monkeypatch):
    _busy_once(monkeypatch, _BUSY)
    with passive_run(
        tmp_path, pages=2, batches=[(1, 2)], pdf_options={"metadata_prepass": True}
    ) as run:
        with pytest.raises(_queue.JobRetryLaterError):
            run.poll()
        document, _execution = run.state()
        assert document.status != "error" and document.error_message is None
        assert run.poll() is None
        assert _models.McpWorkItem.query.count() == 1


def test_a_busy_renderer_pauses_the_preparation(tmp_path, monkeypatch):
    _busy_once(monkeypatch, _render.RenderError("WorkerTimeout", phase="worker_ready"))
    with passive_run(
        tmp_path, pages=2, batches=[(1, 2)], pdf_options={"metadata_prepass": True}
    ) as run:
        assert run.poll() == {"suspended": True, "resumable": True}
        document, _execution = run.state()
        assert document.status != "error"


def test_a_crop_review_waits_for_the_database(tmp_path, monkeypatch):
    _busy_once(monkeypatch, _BUSY)
    with passive_run(
        tmp_path,
        pages=2,
        batches=[(1, 2)],
        pdf_options={"metadata_prepass": True, "metadata_delete_flagged_pages": True},
    ) as run:
        payload = {
            "document_id": "synthetic",
            "user_id": 1,
            "mcp_execution_id": run.execution_id,
            "mcp_execution_mode": "passive",
        }
        with pytest.raises(_queue.JobRetryLaterError):
            _documents.prepare_crop_review(payload, run.queue, run.job_id)
        document, _execution = run.state()
        assert document.status == "preparing_crop_review"
        with pytest.raises(_queue.ExternalWorkPending):
            _documents.prepare_crop_review(payload, run.queue, run.job_id)
        assert _models.McpWorkItem.query.count() == 1


def test_stopping_ends_a_crop_review_that_waits_for_a_renderer(tmp_path, monkeypatch):
    with passive_run(
        tmp_path,
        pages=2,
        batches=[(1, 2)],
        pdf_options={"metadata_prepass": True, "metadata_delete_flagged_pages": True},
    ) as run:
        waited = []

        @contextmanager
        def occupied(parser, *_arguments, **_options):
            _render._check_cancel(parser._render_control_callback)
            run.queue.set_status(run.job_id, {"cancel_requested": True})
            waited.append(True)
            _render._check_cancel(parser._render_control_callback)
            yield pytest.fail("The crop review went on waiting.")

        monkeypatch.setattr(_parser.PdfParser, "_prepared_page_images", occupied)
        payload = {
            "document_id": "synthetic",
            "user_id": 1,
            "mcp_execution_id": run.execution_id,
            "mcp_execution_mode": "passive",
        }
        _documents.prepare_crop_review(payload, run.queue, run.job_id)
        assert waited == [True]
        assert run.state()[0].status == "needs_cropping"


def test_a_prepared_crop_review_is_not_prepared_again(tmp_path, monkeypatch):
    told = []

    def tell(_payload, status, *_args):
        told.append(status)
        if len(told) == 1:
            raise _BUSY

    monkeypatch.setattr(_documents, "_sync_project_entry", tell)
    with passive_run(tmp_path, pages=1, batches=[(1, 1)]) as run:
        payload = {"document_id": "synthetic"}
        with pytest.raises(_queue.JobRetryLaterError):
            _documents.prepare_crop_review(payload, run.queue, run.job_id)
        document, _execution = run.state()
        assert document.status == "needs_cropping"

        again = _documents.prepare_crop_review(payload, run.queue, run.job_id)
        assert again == {"message": "Crop review is ready."}
        assert told == ["needs_cropping", "needs_cropping"]

        # The owner has cropped it in the meantime, and the extraction runs.
        document.status = "processing"
        document.settings = {**document.settings, "active_job_id": "newer"}
        db.session.commit()
        late = _documents.prepare_crop_review(payload, run.queue, run.job_id)
        assert late["superseded"] is True
        document, _execution = run.state()
        assert document.status == "processing"
        assert document.settings["active_job_id"] == "newer"
        assert len(told) == 2


def test_a_database_error_is_shown_without_its_statement(tmp_path):
    from sqlalchemy.exc import OperationalError

    with passive_run(tmp_path, pages=1, batches=[(1, 1)]) as run:
        error = OperationalError(
            "UPDATE doc SET x=:x", {"x": "private"}, sqlite3.OperationalError("disk")
        )
        document, _execution = run.state()
        assert _documents._mark_document_error(document.id, error, job_id=run.job_id)
        document, _execution = run.state()
        assert document.status == "error"
        assert "private" not in document.error_message
        assert "database operation failed" in document.error_message


def test_an_accepted_answer_wakes_the_waiting_job(queue, tmp_path):
    """The job goes on at once, and its own timer stays as the way back."""

    runs = []

    def handler(payload, _queue_, _job_id):
        runs.append(payload["name"])
        if len(runs) == 1:
            raise _queue.ExternalWorkPending(
                "waiting", delay_seconds=3600, work_item_id="answer"
            )
        return "done"

    job = queue.enqueue("wait", {"name": "first"})
    token, entry = queue.queue.claim(lease_seconds=60)
    with pytest.raises(_queue.ExternalWorkPending):
        handler(entry["payload"], queue, job)
    assert queue.queue.expedite(job) is False  # Still running.
    assert queue.queue.defer(token, 3600)
    assert queue.queue.next_available_delay() > 3000

    wake = _queue.wake_waiting_job
    assert wake(str(tmp_path), "busy-test", "another job") is False
    assert queue.queue.next_available_delay() > 3000
    assert wake(str(tmp_path), "busy-test", job) is True
    assert wake(str(tmp_path), "busy-test", job) is False  # It waits no more.
    _work_off(queue, {"wait": handler})
    assert runs == ["first", "first"]
    assert queue.get_status(job)["status"] == "completed"


def test_waking_a_job_never_fails_a_submission(queue, tmp_path, monkeypatch):
    monkeypatch.setattr(_queue, "WAKE_SECONDS", 0.05)
    assert _queue.wake_waiting_job(str(tmp_path), "never-used", "job") is False
    assert not (tmp_path / "task_queues" / "never-used").exists()
    with _held_writer(queue.store_path):
        assert _queue.wake_waiting_job(str(tmp_path), "busy-test", "job") is False
