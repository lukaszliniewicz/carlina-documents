"""A finished document survives restarts, late clicks and project runs."""

from __future__ import annotations

import asyncio
import threading
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

import httpx2
import pytest
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from passive_run_support import page_html, passive_run
from test_doc_processor_assembly_recovery import DocProcessorMcpServiceError
from test_doc_processor_projects import (
    DocumentProject,
    ProjectDocument,
    ProjectRun,
    ProjectRunDocument,
    project_service,
)
from test_doc_processor_resume_integration import (
    DocProcessorMcpService,
    McpExecution,
    PdfParser,
    ProcessedDocument,
    db,
    normalize_document_batch_plan,
    routes,
    worker,
)
from test_mcp_gateway import (
    _create_document_execution,
    _unused_port,
    issue_access_key,
    require_executor_profile,
    start_mcp_gateway,
)

PLAN = normalize_document_batch_plan(
    {
        "scheduling_mode": "sequential",
        "batches": [{"batch_id": "all", "start_page": 1, "end_page": 2}],
    }
)
PROFILE = require_executor_profile(
    {
        "schema_version": "carlina.external-executor.v1",
        "max_input_tokens": 128000,
        "max_output_tokens": 4000,
        "input_modalities": ["text", "image"],
        "supports_tools": True,
        "supports_structured_output": True,
        "supports_reasoning": True,
        "user_confirmed": True,
    }
)
PICTURES = {"extract_images": True, "correct_images": True}
MAP = '<figure><img src="[100, 100, 500, 500]" alt="Map"/></figure>'
MODELS = {"parsing_model": "my-vision-model", "metadata_model": "my-text-model"}


@pytest.fixture
def run(tmp_path):
    with passive_run(
        tmp_path, pages=2, batches=[(1, 2)], settings=dict(MODELS)
    ) as book:
        manager = SimpleNamespace(
            get_loaded_addon=lambda _addon: SimpleNamespace(context=book.context())
        )
        book.application.addon_manager = manager
        yield book


def _finish(run):
    """Extract the book and correct it by hand; return what must survive."""

    run.extract()
    document, _ = run.state()
    document.output_html = document.output_html.replace("number 2", "number two")
    document.metadata_record.title = "My own title"
    worker.sync_processed_document_source(document)
    db.session.commit()
    return _contents(run)


def _contents(run):
    document, _ = run.state()
    return {
        "status": document.status,
        "html": document.output_html,
        "markdown": document.output_markdown,
        # A restored document is handed to the knowledge store again.
        "settings": {
            key: value
            for key, value in document.settings.items()
            if key != "knowledge_synced_at"
        },
        "title": document.metadata_record.title,
        "error": document.error_message,
    }


def _revision(run):
    return run.service().get_document("synthetic")["revision"]


def _start(run, mode="passive", **options):
    """Start the document as the tool does, and hand the run to the harness."""

    passive = {"executor_profile": PROFILE, "batch_plan": PLAN}
    started = _create_document_execution(
        run.application,
        owner_user_id=1,
        document_id="synthetic",
        mode=mode,
        **(passive if mode == "passive" else {}),
        **options,
    )
    run.execution_id = started["execution"]["id"]
    run.job_id = started["queue_job_id"]
    return started


def _restart(run, mode="passive"):
    return _start(
        run, mode, restart_from_scratch=True, expected_revision=_revision(run)
    )


def _cancel(run):
    execution = db.session.get(McpExecution, run.execution_id)
    return run.service().cancel_execution(
        "synthetic",
        execution_id=run.execution_id,
        queue_job_id=execution.queue_job_id,
    )


def _call_tools(run, *names):
    """Call tools about the current run as a connected client would."""

    key = issue_access_key(
        1, "client", ["mcp.access", "mcp.work", "mcp.doc_processor"], []
    )
    db.session.commit()
    db.session.remove()
    port = _unused_port()
    handle = start_mcp_gateway(run.application, host="127.0.0.1", port=port)

    async def call():
        headers = {"authorization": f"Bearer {key.raw_token}"}
        results = []
        async with (
            httpx2.AsyncClient(headers=headers) as http,
            Client(
                streamable_http_client(f"http://127.0.0.1:{port}/mcp", http_client=http)
            ) as client,
        ):
            for name in names:
                result = await client.call_tool(
                    name, {"execution_id": run.execution_id}
                )
                assert result.is_error is False, result.content[0].text
                results.append(result.structured_content)
        return results

    try:
        return asyncio.run(call())
    finally:
        handle.stop()


@contextmanager
def _signed_in(run):
    with (
        patch.object(routes, "current_user", SimpleNamespace(id=1)),
        patch.object(routes, "_get_task_queue", lambda: run.queue),
        patch.object(routes, "_ensure_workers", lambda num_workers=1: None),
        patch.object(routes.blueprint, "addon_context", run.context(), create=True),
    ):
        yield


def _send(run, view, *arguments, method="POST", **json):
    db.session.remove()
    with (
        _signed_in(run),
        run.application.test_request_context("/", method=method, json=json),
    ):
        answer = view.__wrapped__(*arguments)
    response, code = (
        answer if isinstance(answer, tuple) else (answer, answer.status_code)
    )
    return code, response.get_json()


def _elsewhere(run, action):
    """Do something as another process would, with a session of its own."""

    def act():
        with run.application.app_context():
            action()
            db.session.remove()

    thread = threading.Thread(target=act)
    thread.start()
    thread.join()


def _as_managed(run, status, **settings):
    """Turn the fixture's document into one that no agent works on."""

    document, _ = run.state()
    kept = {
        key: value
        for key, value in document.settings.items()
        if not key.startswith("mcp_") and key != "active_job_id"
    }
    document.settings = {**kept, **settings}
    document.status = status
    db.session.commit()


@pytest.fixture
def ready(monkeypatch):
    """Accept any model, and remember the settings each check was given."""

    checked = []

    def accept(_path, settings, **_kwargs):
        checked.append(dict(settings))

    monkeypatch.setattr(routes, "validate_pdf_model_readiness", accept)
    monkeypatch.setattr(DocProcessorMcpService, "_readiness", lambda *_a, **_k: None)
    return checked


@pytest.mark.parametrize("mode", ["passive", "managed"])
@pytest.mark.parametrize("intent", [{}, {"restart_from_scratch": True}])
def test_a_finished_book_is_not_started_by_mistake(run, ready, mode, intent):
    finished = _finish(run)
    with pytest.raises(DocProcessorMcpServiceError) as refused:
        _start(run, mode, **intent)
    assert refused.value.code == "finished_document"
    assert "restart_from_scratch=true" in refused.value.detail
    assert "expected_revision" in refused.value.detail
    assert _contents(run) == finished


@pytest.mark.parametrize("mode", ["passive", "managed"])
def test_a_restart_based_on_an_older_revision_is_refused(run, ready, mode):
    _finish(run)
    revision = _revision(run)
    document, _ = run.state()
    document.output_html = document.output_html.replace("number 1", "number one")
    db.session.commit()
    finished = _contents(run)
    with pytest.raises(DocProcessorMcpServiceError) as refused:
        _start(run, mode, restart_from_scratch=True, expected_revision=revision)
    assert refused.value.code == "revision_conflict"
    assert _contents(run) == finished


@pytest.mark.parametrize("mode", ["passive", "managed"])
def test_cancelling_a_restart_brings_the_finished_book_back(run, ready, mode):
    finished = _finish(run)
    revision = _revision(run)
    _restart(run, mode)
    assert run.state()[0].status == "processing"
    if mode == "passive":
        run.answers = {1: page_html("<p>Another reading.</p>")}
        assert run.poll() is None
        run.answer_all()
    assert _cancel(run)["state"] == "cancelled"
    assert _contents(run) == finished
    assert _revision(run) == revision


def test_the_cancel_tool_ends_the_restart_and_keeps_the_book(run):
    finished = _finish(run)
    _restart(run)
    first, again, status = _call_tools(
        run, "carlina_job_cancel", "carlina_job_cancel", "carlina_job_get"
    )
    for result in (first, again):
        assert result["cancelled"] is True
        assert result["execution"]["status"] == "cancelled"
    assert _contents(run) == finished
    assert status["product"]["state"] == "cancelled"
    assert status["product"]["current_document_state"] == "completed"


@pytest.mark.parametrize("by", ["agent", "page"])
def test_a_failed_restart_can_still_be_given_up(run, monkeypatch, by):
    finished = _finish(run)
    _restart(run)

    def broken(*_args, **_kwargs):
        raise ValueError("something unforeseen")

    with monkeypatch.context() as patched:
        patched.setattr(worker, "_store_semantic_output", broken)
        with pytest.raises(ValueError, match="unforeseen"):
            run.extract()
    document, _ = run.state()
    assert document.status == "error"
    assert document.to_dict()["finished_version_kept"] is True
    if by == "agent":
        assert _cancel(run)["state"] == "failed"
    else:
        code, _ = _send(
            run, routes.control_document_processing, "synthetic", action="stop"
        )
        assert code == 200
    assert _contents(run) == finished


def _fail_last_step(run, monkeypatch):
    def broken(*_args, **_kwargs):
        raise ValueError("something unforeseen")

    with monkeypatch.context() as patched:
        patched.setattr(worker, "_store_semantic_output", broken)
        with pytest.raises(ValueError, match="unforeseen"):
            run.extract()


def test_cancelling_a_failed_restart_twice_gives_the_same_answer(run, monkeypatch):
    finished = _finish(run)
    _restart(run)
    _fail_last_step(run, monkeypatch)
    first, second = _call_tools(run, *["carlina_job_cancel"] * 2)
    assert first["cancelled"] is second["cancelled"] is False
    assert first["execution"]["status"] == second["execution"]["status"] == "failed"
    assert second["product"]["state"] == "failed"
    assert _contents(run) == finished


def _ingestion_error(run, source_id):
    """Return why the knowledge list shows the source of the book as failed."""

    db.session.commit()
    sources = db.metadata.tables["knowledge_source"]
    found = db.select(sources.c.metadata_json).where(sources.c.id == source_id)
    return db.session.execute(found).scalar_one().get("ingestion_error")


def test_stopping_a_retry_after_a_failure_restores_the_knowledge_source(
    run, monkeypatch
):
    finished = _finish(run)
    source_id = finished["settings"]["knowledge_source_id"]
    assert _ingestion_error(run, source_id) is None
    _restart(run)
    _fail_last_step(run, monkeypatch)
    assert "unforeseen" in _ingestion_error(run, source_id)["message"]
    _start(run, restart_from_scratch=True)
    _cancel(run)
    assert _contents(run) == finished
    assert _ingestion_error(run, source_id) is None


def test_a_book_that_a_provider_read_last_does_not_name_the_agent(run, monkeypatch):
    monkeypatch.setattr(
        worker, "_process_with_native_parser", lambda *_: {"interrupted": True}
    )
    protocol = run.state()[0].settings["mcp_page_batch_protocol"]
    _as_managed(run, "created", mcp_page_batch_protocol=protocol)
    worker.process_document({"document_id": "synthetic"}, run.queue, "initial")
    assert run.state()[0].settings["read_by_provider"] is True
    _as_managed(run, "error", read_by_provider=True)
    _start(run)
    assert "read_by_provider" not in run.state()[0].settings


def test_a_completed_restart_replaces_the_book(run):
    _finish(run)
    _restart(run)
    run.answers = {2: page_html("<p>Another reading.</p>")}
    run.extract()
    document, execution = run.state()
    assert (document.status, execution.status) == ("completed", "completed")
    assert "Another reading." in document.output_html
    assert "number two" not in document.output_html
    assert not [key for key in document.settings if "finished" in key]


def test_a_paused_managed_restart_keeps_the_finished_text(run, ready, monkeypatch):
    finished = _finish(run)
    _restart(run, "managed")
    job_id = run.job_id
    monkeypatch.setattr(
        worker,
        "_process_with_external_engine",
        lambda *_args: {
            "interrupted": True,
            "control_action": "pause",
            "html": "<main_content><p>Half a book.</p></main_content>",
            "pdf_state": {"html_parts": ["<p>Half a book.</p>", None]},
        },
    )
    monkeypatch.setattr(
        worker, "_process_with_native_parser", worker._process_with_external_engine
    )
    worker.process_document(
        {
            "document_id": "synthetic",
            "user_id": 1,
            "mcp_execution_id": run.execution_id,
            "mcp_execution_mode": "managed",
        },
        run.queue,
        job_id,
    )
    assert run.state()[0].status == "paused"
    _cancel(run)
    assert _contents(run) == finished


@pytest.mark.parametrize("outcome", ["STOPPED_USER", "PAUSED", "COMPLETED", "INVALID"])
def test_a_provider_run_writes_nothing_after_it_was_cancelled(
    run, ready, monkeypatch, outcome
):
    finished = _finish(run)
    _restart(run, "managed")
    job_id = run.job_id

    class Parser:
        """Reads on for a moment while the run is cancelled elsewhere."""

        def __init__(self, settings):
            self.metrics = {"pages": 1}
            self.settings = {**settings, "document_metadata": {"title": "Misread"}}

        def process(self, **_callbacks):
            if outcome != "INVALID":
                _cancel(run)
            html = "<main_content><p>Half a book.</p></main_content>"
            state = {"html_parts": [html, None], "included_pages": [0, 1]}
            if outcome in {"COMPLETED", "INVALID"}:
                return "COMPLETED", html
            return outcome, state

    def invalid(*_args, **_options):
        _cancel(run)
        raise worker.SemanticDocumentError("A reference leads nowhere.")

    if outcome == "INVALID":
        monkeypatch.setattr(worker, "canonicalize_complete_document", invalid)
    monkeypatch.setattr(
        worker, "get_parser", lambda *_a, settings, **_k: Parser(settings)
    )
    result = worker.process_document(
        {
            "document_id": "synthetic",
            "user_id": 1,
            "engine_id": "llm_vision",
            "mcp_execution_id": run.execution_id,
            "mcp_execution_mode": "managed",
        },
        run.queue,
        job_id,
    )
    assert result["superseded"] or outcome == "PAUSED"
    assert _contents(run) == finished


@pytest.mark.parametrize("outcome", ["PAUSED_USER", "COMPLETED"])
def test_a_stopped_provider_run_leaves_a_newer_run_alone(
    run, ready, monkeypatch, outcome
):
    _as_managed(run, "processing", active_job_id="older")
    newer = {"active_job_id": "newer", "parsing_model": "another", "progress": 7}
    html = "<main_content><p>Half a book.</p></main_content>"

    class Parser:
        """Reads on for a moment while the book is stopped and started again."""

        def __init__(self, settings):
            self.metrics = {"pages": 1}
            self.settings = settings

        def process(self, progress_callback, **_callbacks):
            _elsewhere(run, lambda: _as_managed(run, "processing", **newer))
            progress_callback(50, "Reading on")
            state = {"html_parts": [html, None], "included_pages": [0, 1]}
            return outcome, html if outcome == "COMPLETED" else state

    monkeypatch.setattr(
        worker, "get_parser", lambda *_a, settings, **_k: Parser(settings)
    )
    result = worker.process_document(
        {"document_id": "synthetic", "user_id": 1, "engine_id": "llm_vision"},
        run.queue,
        "older",
    )
    document, _ = run.state()
    assert result["superseded"] is True
    assert (document.status, document.output_html) == ("processing", None)
    assert {key: document.settings[key] for key in newer} == newer


def test_a_late_pause_of_a_provider_run_leaves_a_newer_run_alone(
    run, ready, monkeypatch
):
    _as_managed(run, "processing", active_job_id="older")
    newer = {"active_job_id": "newer", "parsing_model": "another", "progress": 7}
    html = "<main_content><p>Half a book.</p></main_content>"
    state = {"html_parts": [html, None], "included_pages": [0, 1]}
    parser = SimpleNamespace(
        metrics={"pages": 1}, process=lambda *_a, **_k: ("PAUSED_USER", state)
    )
    monkeypatch.setattr(worker, "get_parser", lambda *_a, **_k: parser)
    prepare = worker._semantic_output

    def started_again(*args, **kwargs):
        output = prepare(*args, **kwargs)
        _elsewhere(run, lambda: _as_managed(run, "processing", **newer))
        return output

    monkeypatch.setattr(worker, "_semantic_output", started_again)
    result = worker.process_document(
        {"document_id": "synthetic", "user_id": 1, "engine_id": "llm_vision"},
        run.queue,
        "older",
    )
    document, _ = run.state()
    assert result["superseded"] is True
    assert (document.status, document.output_html) == ("processing", None)
    assert {key: document.settings[key] for key in newer} == newer


def test_stopping_a_restart_on_the_page_brings_the_book_back(run):
    finished = _finish(run)
    _restart(run)
    code, _ = _send(run, routes.control_document_processing, "synthetic", action="stop")
    assert code == 200
    assert _contents(run) == finished
    assert run.state()[1].status == "cancelled"


def test_the_kept_version_is_not_sent_to_the_browser(run):
    _finish(run)
    _restart(run)
    document, _ = run.state()
    assert [key for key in document.settings if "finished" in key]
    assert not [key for key in document.to_dict()["settings"] if "finished" in key]


def test_the_page_does_not_process_a_finished_book_again(run, ready):
    finished = _finish(run)
    code, answer = _send(run, routes.process_document, "synthetic")
    assert code == 409
    assert "finished" in answer["error"]
    assert _contents(run) == finished


@pytest.mark.parametrize("action", ["pause", "stop"])
def test_a_late_click_does_not_strand_a_finished_book(run, action):
    finished = _finish(run)
    code, answer = _send(
        run, routes.control_document_processing, "synthetic", action=action
    )
    assert code == 409
    assert answer["status"] == "completed"
    assert _contents(run) == finished


@pytest.mark.parametrize("status", ["completed", "processing", "reviewing_images"])
def test_an_old_tab_cannot_crop_a_book_that_moved_on(run, status):
    _as_managed(run, status)
    before = run.state()[0].settings
    code, answer = _send(run, routes.set_pdf_crop, "synthetic", crop_boxes={})
    assert code == 409
    assert answer["status"] == status
    document, _ = run.state()
    assert (document.status, document.settings) == (status, before)


def _job_state(run, job_id):
    return run.queue.get_status(job_id)


def test_stop_reaches_the_job_queued_by_the_crop_review(run):
    _as_managed(run, "needs_cropping")
    code, answer = _send(run, routes.set_pdf_crop, "synthetic", crop_boxes={})
    assert code == 200
    job_id = answer["job_id"]
    assert run.state()[0].settings["active_job_id"] == job_id
    _send(run, routes.control_document_processing, "synthetic", action="stop")
    assert _job_state(run, job_id)["cancel_requested"] is True
    result = worker.process_document({"document_id": "synthetic"}, run.queue, job_id)
    assert result["superseded"] is True
    assert run.state()[0].status == "cancelled"


def test_stop_reaches_the_job_queued_by_the_picture_review(run):
    _as_managed(
        run,
        "reviewing_images",
        pdf_state={
            "phase": "PAUSED_IMAGE_REVIEW",
            "included_pages": [0, 1],
            "html_parts": [page_html(MAP), page_html("<p>Two.</p>")],
        },
    )
    db.session.remove()
    review = [
        {
            "page_index": 0,
            "images": [{"img_idx": 0, "bbox": [0, 0, 50, 50], "keep": True}],
        }
    ]
    with (
        _signed_in(run),
        run.application.test_request_context("/", method="PUT", json=review),
    ):
        job_id = routes.update_pdf_images.__wrapped__("synthetic").get_json()["job_id"]
    assert run.state()[0].settings["active_job_id"] == job_id
    _send(run, routes.control_document_processing, "synthetic", action="stop")
    assert _job_state(run, job_id)["cancel_requested"] is True
    result = worker.resume_pdf_parsing({"document_id": "synthetic"}, run.queue, job_id)
    assert result["superseded"] is True
    assert run.state()[0].status == "cancelled"


def test_two_simultaneous_clicks_start_one_job(run, monkeypatch):
    _as_managed(run, "error")
    together = threading.Barrier(2, timeout=20)
    monkeypatch.setattr(
        routes,
        "validate_pdf_model_readiness",
        lambda *_a, **_k: together.wait() and None,
    )
    started = []
    monkeypatch.setattr(
        routes,
        "_enqueue_job",
        lambda *_a, **_k: started.append("job") or f"job-{len(started)}",
    )
    codes = []

    def click():
        with (
            run.application.app_context(),
            run.application.test_request_context("/", method="POST", json={}),
        ):
            answer = routes.process_document.__wrapped__("synthetic")
            codes.append(answer[1] if isinstance(answer, tuple) else answer.status_code)
            db.session.remove()

    db.session.remove()
    with _signed_in(run):
        clicks = [threading.Thread(target=click) for _ in range(2)]
        for thread in clicks:
            thread.start()
        for thread in clicks:
            thread.join(30)
    assert sorted(codes) == [200, 409]
    assert started == ["job"]


def _project(run, *others):
    """A project with the book and some small text documents."""

    source = run.state()[0].file_path.removesuffix("synthetic.pdf")
    project = DocumentProject(user_id=1, name="Shelf", settings={})
    db.session.add(project)
    documents = [db.session.get(ProcessedDocument, "synthetic")]
    for name in others:
        path = f"{source}{name}.txt"
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(name)
        document = ProcessedDocument(
            id=name,
            user_id=1,
            filename=f"{name}.txt",
            file_path=path,
            status="created",
            settings={"engine_id": "native"},
        )
        db.session.add(document)
        documents.append(document)
    db.session.flush()
    for position, document in enumerate(documents):
        db.session.add(
            ProjectDocument(
                project_id=project.id, document_id=document.id, position=position
            )
        )
    db.session.commit()
    return project.id


def _entries(run_id):
    db.session.remove()
    return {
        entry.document_id: entry
        for entry in ProjectRunDocument.query.filter_by(run_id=run_id).all()
    }


@pytest.mark.parametrize(
    ("status", "reason"),
    [
        ("processing", "agent"),
        ("suspended", "agent"),
        ("reviewing_images", "review"),
        ("needs_cropping", "crop"),
    ],
)
def test_a_project_run_leaves_busy_books_alone_and_names_them(run, status, reason):
    project_id = _project(run, "letter")
    document, _ = run.state()
    document.status = status
    if reason in {"review", "crop"}:
        document.settings = {"engine_id": "llm_vision"}
    db.session.commit()
    before = (status, run.state()[0].settings)
    code, answer = _send(run, routes.start_project_run, project_id)
    assert code == 201
    (skipped,) = answer["skipped_documents"]
    assert skipped["id"] == "synthetic"
    assert skipped["filename"] == "synthetic.pdf"
    assert reason in skipped["reason"]
    document, _ = run.state()
    assert (document.status, document.settings) == before
    entries = _entries(answer["id"])
    assert entries["synthetic"].status == "cancelled"
    assert entries["synthetic"].error_message == skipped["reason"]
    assert entries["letter"].status == "processing"


def test_a_project_run_with_nothing_to_do_is_refused(run):
    project_id = _project(run)
    code, answer = _send(run, routes.start_project_run, project_id)
    assert code == 409
    assert answer["skipped_documents"][0]["id"] == "synthetic"
    assert ProjectRun.query.count() == 0


def test_a_project_run_accepts_a_book_that_agents_finished(run):
    finished = _finish(run)
    document, _ = run.state()
    document.settings = {
        **document.settings,
        "parsing_model": "carlina.passive.document",
        "metadata_model": "carlina.passive.document.metadata",
        "reasoning_snapshot": {"from": "another model"},
    }
    db.session.commit()
    project_id = _project(run, "letter")
    code, answer = _send(run, routes.start_project_run, project_id)
    assert code == 201, answer
    entries = _entries(answer["id"])
    assert entries["synthetic"].status == "completed"
    assert entries["letter"].status == "processing"
    assert _contents(run)["html"] == finished["html"]


def _waiting_entry(run, settings):
    """The book as the last, still queued entry of an older project run."""

    project_id = _project(run)
    project_run = ProjectRun(
        project_id=project_id, user_id=1, status="queued", concurrency_limit=1
    )
    db.session.add(project_run)
    db.session.flush()
    db.session.add(
        ProjectRunDocument(
            run_id=project_run.id,
            document_id="synthetic",
            position=0,
            status="queued",
            effective_settings=settings,
        )
    )
    db.session.commit()
    return project_run.id


def test_a_book_finished_while_its_entry_waited_is_not_read_again(run):
    run_id = _waiting_entry(run, {"engine_id": "llm_vision"})
    finished = _finish(run)
    project_service.schedule_project_run(run_id, run.queue)
    assert _entries(run_id)["synthetic"].status == "completed"
    assert _contents(run) == finished


def test_a_run_stopped_while_its_next_book_is_prepared_starts_nothing(run, monkeypatch):
    _as_managed(run, "created")
    run_id = _waiting_entry(run, {"engine_id": "llm_vision"})
    unchanged = project_service.lock_unchanged
    queued = []

    def stop_first(document):
        # The scheduler has read the run, and somebody stops it now.
        monkeypatch.setattr(project_service, "lock_unchanged", unchanged)
        _elsewhere(
            run,
            lambda: project_service.stop_project_run(
                db.session.get(ProjectRun, run_id), run.queue, requested_by=1
            ),
        )
        return unchanged(document)

    monkeypatch.setattr(project_service, "lock_unchanged", stop_first)
    monkeypatch.setattr(run.queue, "enqueue", lambda *job: queued.append(job) or "job")
    project_service.schedule_project_run(run_id, run.queue)
    assert queued == []
    assert _entries(run_id)["synthetic"].status == "cancelled"
    assert run.state()[0].status not in {"queued", "processing"}
    assert db.session.get(ProjectRun, run_id).status == "cancelled"


def test_a_run_stopped_before_its_scheduler_was_replaced_stays_stopped(run):
    _as_managed(run, "created")
    run_id = _waiting_entry(run, {"engine_id": "llm_vision"})

    def heartbeat():
        # The book is dispatched. Somebody stops the run, and then the scheduler
        # finds that another one has replaced it.
        status = db.session.scalar(
            db.select(ProcessedDocument.status).filter_by(id="synthetic")
        )
        if status == "created":
            return True
        _elsewhere(
            run,
            lambda: project_service.stop_project_run(
                db.session.get(ProjectRun, run_id), run.queue, requested_by=1
            ),
        )
        return False

    project_service._schedule_project_run_unlocked(
        run_id, run.queue, heartbeat=heartbeat
    )
    assert _entries(run_id)["synthetic"].status == "cancelled"
    assert run.state()[0].status == "cancelled"
    assert db.session.get(ProjectRun, run_id).status == "cancelled"


def test_a_book_taken_by_an_agent_while_its_entry_waited_is_skipped(run):
    run_id = _waiting_entry(run, {"engine_id": "llm_vision"})
    assert run.poll() is None
    before = _contents(run)["settings"]
    project_service.schedule_project_run(run_id, run.queue)
    entry = _entries(run_id)["synthetic"]
    assert entry.status == "cancelled"
    assert "agent" in entry.error_message
    document, execution = run.state()
    assert (document.status, document.settings) == ("processing", before)
    assert execution.status in {"queued", "running", "waiting_external"}


def test_a_waiting_entry_does_not_bring_old_settings_back(run):
    _as_managed(run, "created", document_metadata={"title": "Old"})
    chosen = {**run.state()[0].settings, "parsing_model": "project-model"}
    run_id = _waiting_entry(run, chosen)
    document, _ = run.state()
    document.settings = {
        **document.settings,
        "document_metadata": {"title": "New"},
        "knowledge_source_id": "source-1",
    }
    db.session.commit()
    project_service.schedule_project_run(run_id, run.queue)
    document, _ = run.state()
    assert document.status == "processing"
    assert document.settings["document_metadata"] == {"title": "New"}
    assert document.settings["knowledge_source_id"] == "source-1"
    assert document.settings["parsing_model"] == "project-model"


def test_a_job_without_a_run_cannot_take_a_book_from_an_agent(run):
    assert run.poll() is None
    before = _contents(run)["settings"]
    result = worker.process_document(
        {"document_id": "synthetic", "user_id": 1}, run.queue, "stray"
    )
    assert result["superseded"] is True
    document, _ = run.state()
    assert (document.status, document.settings) == ("processing", before)


def test_a_passive_run_keeps_the_chosen_models(run):
    run.poll()
    settings = run.state()[0].settings
    assert {key: settings[key] for key in MODELS} == MODELS
    run.answer_all()
    run.extract()
    settings = run.state()[0].settings
    assert {key: settings[key] for key in MODELS} == MODELS


@pytest.mark.parametrize("saved_pages", [False, True])
def test_a_book_with_placeholder_models_can_be_retried_here(run, ready, saved_pages):
    state = {
        "included_pages": [0, 1],
        "html_parts": [page_html("<p>One.</p>"), None],
    }
    _as_managed(
        run,
        "error",
        parsing_model="carlina.passive.document",
        metadata_model="carlina.passive.document.metadata",
        **({"pdf_state": state} if saved_pages else {}),
    )
    code, answer = _send(
        run, routes.process_document, "synthetic", parsing_model="chosen-model"
    )
    assert code == 200, answer
    assert ready[-1]["parsing_model"] == "chosen-model"
    assert not ready[-1]["metadata_model"].startswith("carlina.passive")
    document, _ = run.state()
    assert document.settings["parsing_model"] == "chosen-model"
    if saved_pages:
        assert document.settings["pdf_state"]["html_parts"] == state["html_parts"]


def test_pictures_of_the_finished_book_survive_a_cancelled_restart(tmp_path):
    with passive_run(tmp_path, pages=2, batches=[(1, 2)], pdf_options=PICTURES) as book:
        book.application.addon_manager = SimpleNamespace(
            get_loaded_addon=lambda _addon: SimpleNamespace(context=book.context())
        )
        book.answers = {1: page_html("<p>One.</p>" + MAP)}
        book.extract()
        book.finish_review(book.review_pictures())
        pictures = sorted(tmp_path.glob("uploads/1/**/*.png"))
        assert pictures
        finished = _contents(book)
        _restart(book)
        book.extract()
        assert book.state()[0].status == "reviewing_images"
        with (
            patch.object(
                worker,
                "_store_semantic_output",
                side_effect=ValueError("the last step fails"),
            ),
            pytest.raises(ValueError, match="last step"),
        ):
            book.finish_review(book.review_pictures())
        _cancel(book)
        assert _contents(book) == finished
        assert [path for path in pictures if not path.is_file()] == []


def test_the_parser_still_sees_no_provider_model(run):
    seen = []
    original = PdfParser.__init__

    def watch(self, *arguments, **options):
        seen.append(dict(options.get("settings") or {}))
        original(self, *arguments, **options)

    with patch.object(PdfParser, "__init__", watch):
        run.poll()
    assert seen
    assert seen[0]["parsing_model"] == "carlina.passive.document"
