"""Parallel passive batches share one run status and one database."""

from __future__ import annotations

import sqlite3
from types import SimpleNamespace

import fitz
import pytest
from content_storage_support import bind_content_policy
from flask import Flask
from sqlalchemy.exc import OperationalError
from test_doc_processor_recovery_fences import JobRetryLaterError
from test_doc_processor_resume_integration import (
    EncryptionService,
    ExternalWorkPending,
    InstallationKeyStore,
    McpExecution,
    PdfParser,
    ProcessedDocument,
    TaskQueue,
    User,
    claim_next_work,
    create_execution,
    db,
    freeze_recovery_contract,
    issue_access_key,
    normalize_document_batch_plan,
    resolve_access_key,
    submit_work,
    worker,
)
from test_mcp_jobs import McpWorkError, transition_execution

PAGES = 8


@pytest.fixture
def run(tmp_path):
    """A passive run over eight pages, one batch each, four in flight."""

    application = Flask(__name__, instance_path=str(tmp_path / "instance"))
    bind_content_policy(application)
    uploads = tmp_path / "uploads"
    application.config.update(
        SQLALCHEMY_DATABASE_URI=f"sqlite:///{tmp_path / 'run.db'}",
        SQLALCHEMY_TRACK_MODIFICATIONS=False,
        TESTING=True,
        CARLINA_UPLOADS_DIR=str(uploads),
    )
    db.init_app(application)
    application.extensions["carlina_encryption"] = EncryptionService(
        InstallationKeyStore.ephemeral()
    )
    source = uploads / "1" / "doc_processor_docs" / "synthetic.pdf"
    source.parent.mkdir(parents=True)
    with fitz.open() as pdf:
        for number in range(1, PAGES + 1):
            page = pdf.new_page(width=240, height=320)
            page.insert_text((20, 35), f"Synthetic passage number {number}.")
        pdf.save(source)
    with application.app_context():
        db.create_all()
        with db.engine.connect() as connection:
            connection.exec_driver_sql("PRAGMA journal_mode=WAL")
        db.session.add(User(id=1, email="run@example.test", password_hash="test"))
        db.session.commit()
        plan = normalize_document_batch_plan(
            {
                "scheduling_mode": "concurrent",
                "max_in_flight": 4,
                "batches": [
                    {"batch_id": f"b{number}", "start_page": number, "end_page": number}
                    for number in range(1, PAGES + 1)
                ],
            }
        )
        execution = create_execution(
            1,
            "doc_processor",
            "document",
            "synthetic",
            {
                "executor_profile": {
                    "schema_version": "carlina.external-executor.v1",
                    "max_input_tokens": 128000,
                    "max_output_tokens": 4000,
                    "input_modalities": ["text", "image"],
                    "supports_tools": True,
                    "supports_structured_output": True,
                    "supports_reasoning": True,
                    "user_confirmed": True,
                },
                "batch_plan": plan,
            },
            mode="passive",
            queue_job_id="initial",
        )
        settings = {
            "engine_id": "llm_vision",
            "mcp_execution_id": execution.id,
            "mcp_execution_mode": "passive",
            "active_job_id": "initial",
            "mcp_batch_plan": plan,
            "mcp_page_batch_protocol": "carlina.pdf-page-batch.v1",
            "mcp_image_transport": "png-2000-v1",
            "mcp_metadata_policy": "budgeted-v1",
            "pdf_options": {
                "metadata_prepass": False,
                "extract_images": False,
                "correct_images": False,
                "llm_boundary_merge": False,
                "prompt_cache": False,
                "skip_cropping": True,
            },
        }
        document = ProcessedDocument(
            id="synthetic",
            user_id=1,
            filename="synthetic.pdf",
            file_path=str(source),
            status="processing",
            settings=settings,
        )
        db.session.add(document)
        execution.request_json = {
            **execution.request_json,
            "recovery": freeze_recovery_contract(document, source, settings),
        }
        db.session.commit()
        execution_id = execution.id
        key = issue_access_key(1, "agent", ["mcp.work", "mcp.doc_processor"], [])
        principal = resolve_access_key(key.raw_token)
        db.session.commit()
        queue = TaskQueue(application.instance_path, "doc_processor")

        def poll():
            """Deliver the job once; return its result, or None while it waits."""

            db.session.remove()
            try:
                return worker.process_document(
                    {
                        "document_id": "synthetic",
                        "user_id": 1,
                        "mcp_execution_id": execution_id,
                        "mcp_execution_mode": "passive",
                        "engine_id": "llm_vision",
                    },
                    queue,
                    "initial",
                )
            except ExternalWorkPending:
                return None

        def answer_all():
            """Submit every packet on offer, as several agents would between polls."""

            answered = 0
            while claim := claim_next_work(
                principal, "agent", execution_id=execution_id
            ):
                number = claim.request["response_format"]["json_schema"]["schema"][
                    "properties"
                ]["pages"]["items"]["properties"]["page_number"]["enum"][0]
                html = (
                    f"<main_content><p>Synthetic passage number {number}.</p>"
                    "</main_content><footnotes></footnotes>"
                )
                submit_work(
                    principal,
                    claim.work_item_id,
                    claim.lease_token,
                    {
                        "content": {"pages": [{"page_number": number, "html": html}]},
                        "finish_reason": "stop",
                    },
                )
                answered += 1
            return answered

        def state():
            db.session.remove()
            return (
                db.session.get(ProcessedDocument, "synthetic"),
                db.session.get(McpExecution, execution_id),
            )

        yield SimpleNamespace(
            poll=poll, answer_all=answer_all, state=state, execution_id=execution_id
        )
        db.session.remove()
        db.engine.dispose()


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
