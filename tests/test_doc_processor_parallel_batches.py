"""Parallel passive batches share one run status and one database."""

from __future__ import annotations

import sqlite3

import pytest
from passive_run_support import page_html, passive_run
from sqlalchemy.exc import OperationalError
from test_doc_processor_recovery_fences import JobRetryLaterError
from test_doc_processor_resume_integration import PdfParser, db, resume_execution
from test_mcp_jobs import McpWorkError, McpWorkItem, transition_execution

PAGES = 8


@pytest.fixture
def run(tmp_path):
    """A passive run over eight pages, one batch each, four in flight."""

    with passive_run(
        tmp_path,
        pages=PAGES,
        batches=[(number, number) for number in range(1, PAGES + 1)],
        scheduling={"scheduling_mode": "concurrent", "max_in_flight": 4},
    ) as started:
        yield started


def _finish(run):
    for _ in range(PAGES + 2):
        if run.poll() is not None:
            break
        run.answer_all()
    document, execution = run.state()
    assert document.error_message is None
    assert document.status == "completed"
    assert execution.status == "completed"
    for number in range(1, PAGES + 1):
        assert f"Synthetic passage number {number}." in document.output_html


def test_answers_that_arrive_together_complete_the_document(run):
    _finish(run)


def test_a_locked_database_in_one_batch_postpones_the_job(run, monkeypatch):
    assert run.poll() is None
    assert run.answer_all() == 4
    original = PdfParser._call_page_batch_model
    calls = []

    def locked_once(parser, *args, **kwargs):
        calls.append(kwargs.get("batch_id"))
        if len(calls) == 2:
            raise OperationalError(
                "UPDATE", {}, sqlite3.OperationalError("database is locked")
            )
        return original(parser, *args, **kwargs)

    monkeypatch.setattr(PdfParser, "_call_page_batch_model", locked_once)
    with pytest.raises(JobRetryLaterError):
        run.poll()
    document, execution = run.state()
    assert document.status == "processing"
    assert document.error_message is None
    assert execution.status in {"running", "waiting_external"}
    _finish(run)


@pytest.mark.parametrize("target", ["running", "waiting_external"])
def test_a_status_change_is_applied_to_the_status_another_thread_left(run, target):
    _, stale = run.state()
    assert stale.status == "queued"
    _change_elsewhere(
        run, "running" if target == "waiting_external" else "waiting_external"
    )
    assert transition_execution(stale, target).status == target
    db.session.commit()


@pytest.mark.parametrize("meanwhile", ["suspended", "cancelled"])
def test_a_status_change_never_replaces_a_suspension_or_an_end(run, meanwhile):
    _, stale = run.state()
    assert stale.status == "queued"
    _change_elsewhere(run, meanwhile)
    with pytest.raises(McpWorkError) as refused:
        transition_execution(stale, "waiting_external")
    assert refused.value.code == "execution_conflict"
    db.session.rollback()
    assert run.state()[1].status == meanwhile


def _change_elsewhere(run, status):
    """Commit a status through another connection while this session holds the old one."""

    database = db.engine.url.database
    with sqlite3.connect(database) as connection:
        connection.execute(
            "UPDATE mcp_execution SET status = ? WHERE id = ?",
            (status, run.execution_id),
        )
    connection.close()


def test_a_later_batch_does_not_inherit_the_resumes_of_another(tmp_path, monkeypatch):
    original = PdfParser._validate_page_model_content

    def refuse_drafts(parser, text, *args, **kwargs):
        if "Draft" in text:
            raise ValueError("incomplete")
        return original(parser, text, *args, **kwargs)

    monkeypatch.setattr(PdfParser, "_validate_page_model_content", refuse_drafts)
    with passive_run(tmp_path, pages=2, batches=[(1, 1), (2, 2)]) as run:
        for failing in (1, 2):
            run.answers = {
                number: page_html(
                    f"<p>{'Draft' if number == failing else 'Passage'} {number}.</p>"
                )
                for number in (1, 2)
            }
            assert run.extract() == {"suspended": True, "resumable": True}
            reason = run.state()[0].settings["mcp_recovery"]["reason"]
            assert reason["batch_id"] == f"b{failing}"
            resume_execution(run.service(), run.execution_id, f"resume-{failing}-key")
            run.job_id = run.state()[1].queue_job_id
        asked = [
            McpWorkItem.query.filter_by(batch_id=batch, state="completed").count()
            for batch in ("b1", "b2")
        ]
        assert asked == [4, 3]


@pytest.mark.parametrize("mode", ["concurrent", "sequential"])
def test_a_batch_that_keeps_failing_pauses_the_run_and_gets_a_new_packet(
    tmp_path, monkeypatch, mode
):
    original = PdfParser._validate_page_model_content

    def refuse_drafts(parser, text, *args, **kwargs):
        if "Draft" in text:
            raise ValueError("incomplete")
        return original(parser, text, *args, **kwargs)

    monkeypatch.setattr(PdfParser, "_validate_page_model_content", refuse_drafts)
    with passive_run(
        tmp_path,
        pages=4,
        batches=[(number, number) for number in range(1, 5)],
        scheduling={"scheduling_mode": mode, "max_in_flight": 4}
        if mode == "concurrent"
        else None,
    ) as run:
        run.answers[2] = page_html("<p>Draft of passage number 2.</p>")
        assert run.extract() == {"suspended": True, "resumable": True}
        document, execution = run.state()
        assert document.status == execution.status == "suspended"
        reason = document.settings["mcp_recovery"]["reason"]
        assert reason["error_code"] == "batch_validation_failed"
        assert reason["batch_id"] == "b2"
        read = [bool(part) for part in document.settings["pdf_state"]["html_parts"]]
        assert read == [True, False, mode == "concurrent", mode == "concurrent"]

        # The same mistake again: the run pauses again, after three new answers.
        for answer in ("<p>Draft again.</p>", "<p>Synthetic passage number 2.</p>"):
            run.answers[2] = page_html(answer)
            before = McpWorkItem.query.filter_by(batch_id="b2").count()
            resume_execution(run.service(), run.execution_id, f"resume-{before}-key")
            run.job_id = run.state()[1].queue_job_id
            result = run.extract()
            new = McpWorkItem.query.filter_by(batch_id="b2").count() - before
            assert new == (3 if "Draft" in answer else 1)
        assert "suspended" not in result
        document, execution = run.state()
        assert document.status == execution.status == "completed"
        for number in range(1, 5):
            assert f"Synthetic passage number {number}." in document.output_html
