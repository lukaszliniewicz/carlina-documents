"""Parallel passive batches share one run status and one database."""

from __future__ import annotations

import sqlite3

import pytest
from passive_run_support import passive_run
from sqlalchemy.exc import OperationalError
from test_doc_processor_recovery_fences import JobRetryLaterError
from test_doc_processor_resume_integration import PdfParser, db
from test_mcp_jobs import McpWorkError, transition_execution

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
