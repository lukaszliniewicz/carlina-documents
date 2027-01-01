"""Take a small PDF through a passive extraction, as agents and a reviewer would."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import fitz
from content_storage_support import bind_content_policy
from flask import Flask
from test_doc_processor_resume_integration import (
    DocProcessorMcpService,
    EncryptionService,
    ExternalWorkPending,
    InstallationKeyStore,
    McpExecution,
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
    routes,
    submit_work,
    worker,
)

ISSUES_POLICY = "issues-v1"


def page_html(body: str, notes: str = "") -> str:
    return f"<main_content>{body}</main_content><footnotes>{notes}</footnotes>"


class PassiveRun:
    """One document, its execution and the agent that answers the packets."""

    def __init__(self, application: Flask, principal: Any, execution_id: str):
        self.application = application
        self.principal = principal
        self.execution_id = execution_id
        self.job_id = "initial"
        self.queue = TaskQueue(application.instance_path, "doc_processor")
        self.answers: dict[int, str] = {}
        self.issues: dict[int, list[dict[str, Any]]] = {}
        self.sent: list[tuple[str, dict[str, Any]]] = []

    def state(self) -> tuple[ProcessedDocument, McpExecution]:
        db.session.remove()
        document = db.session.get(ProcessedDocument, "synthetic")
        execution = db.session.get(McpExecution, self.execution_id)
        assert document is not None
        assert execution is not None
        return document, execution

    def poll(self, job_id: str | None = None) -> dict[str, Any] | None:
        """Deliver the job once; return its result, or None while it waits."""

        db.session.remove()
        try:
            return worker.process_document(
                {
                    "document_id": "synthetic",
                    "user_id": 1,
                    "mcp_execution_id": self.execution_id,
                    "mcp_execution_mode": "passive",
                    "engine_id": "llm_vision",
                },
                self.queue,
                job_id or self.job_id,
            )
        except ExternalWorkPending:
            return None

    def answer_all(self) -> int:
        """Submit every packet on offer, as several agents would between polls."""

        answered = 0
        while claim := claim_next_work(
            self.principal, "agent", execution_id=self.execution_id
        ):
            schema = claim.request["response_format"]["json_schema"]["schema"]
            item = schema["properties"]["pages"]["items"]
            pages: list[dict[str, Any]] = []
            for number in item["properties"]["page_number"]["enum"]:
                page: dict[str, Any] = {
                    "page_number": number,
                    "html": self.answers.get(
                        number, page_html(f"<p>Synthetic passage number {number}.</p>")
                    ),
                }
                if "blank" in item["properties"]:
                    page["blank"] = False
                if "issues" in item["properties"]:
                    page["issues"] = self.issues.get(number, [])
                pages.append(page)
            submit_work(
                self.principal,
                claim.work_item_id,
                claim.lease_token,
                {"content": {"pages": pages}, "finish_reason": "stop"},
            )
            answered += 1
        return answered

    def extract(self, rounds: int = 20) -> dict[str, Any]:
        """Answer packets until the job returns something."""

        for _ in range(rounds):
            result = self.poll()
            if result is not None:
                return result
            self.answer_all()
        raise AssertionError("The run did not finish.")

    def review_pictures(
        self, change: Callable[[dict[str, Any]], None] | None = None
    ) -> dict[str, Any]:
        """Save the picture review; return the payload of the job it queues."""

        sent = self.sent

        def enqueue(name: str, payload: Mapping[str, Any]) -> str:
            sent.append((name, dict(payload)))
            return f"after-review-{len(sent)}"

        queue = SimpleNamespace(
            enqueue=enqueue, get_status=lambda _job: {"status": "queued", "user_id": 1}
        )
        with (
            patch.object(routes, "current_user", SimpleNamespace(id=1)),
            patch.object(routes, "_get_task_queue", lambda: queue),
            patch.object(routes, "_ensure_workers", lambda num_workers=1: None),
        ):
            with self.application.test_request_context("/review"):
                review = routes.get_pdf_images.__wrapped__("synthetic").get_json()
            if change is not None:
                change(review)
            with self.application.test_request_context(
                "/review", method="PUT", json=review
            ):
                answer = routes.update_pdf_images.__wrapped__("synthetic")
        assert not isinstance(answer, tuple), answer[0].get_json()
        assert sent[-1][0] == "resume_pdf_parsing"
        return sent[-1][1]

    def finish_review(self, payload: dict[str, Any]) -> dict[str, Any]:
        db.session.remove()
        return worker.resume_pdf_parsing(
            payload, self.queue, f"after-review-{len(self.sent)}"
        )

    def work_off(self) -> dict[str, Any]:
        """Let the worker process take one queued job; return the job's status."""

        claim, delivery = self.queue.queue.claim(lease_seconds=30)
        db.session.remove()
        worker.worker._process_job(self.queue, delivery)
        self.queue.queue.ack(claim)
        return self.queue.get_status(delivery["job_id"])

    def context(self) -> SimpleNamespace:
        return SimpleNamespace(
            application=self.application,
            ensure_worker_pool=lambda *_args, **_kwargs: None,
            get_task_queue=lambda _addon: self.queue,
        )

    def service(self) -> DocProcessorMcpService:
        return DocProcessorMcpService(self.context(), 1)


@contextmanager
def passive_run(
    tmp_path: Path,
    *,
    pages: int,
    batches: Sequence[tuple[int, int]],
    scheduling: dict[str, Any] | None = None,
    pdf_options: dict[str, Any] | None = None,
    settings: dict[str, Any] | None = None,
) -> Iterator[PassiveRun]:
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
        for number in range(1, pages + 1):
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
                **(scheduling or {"scheduling_mode": "sequential"}),
                "batches": [
                    {"batch_id": f"b{start}", "start_page": start, "end_page": end}
                    for start, end in batches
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
        frozen = {
            "engine_id": "llm_vision",
            "mcp_execution_id": execution.id,
            "mcp_execution_mode": "passive",
            "active_job_id": "initial",
            "mcp_batch_plan": plan,
            "mcp_page_batch_protocol": "carlina.pdf-page-batch.v1",
            "mcp_image_transport": "png-2000-v1",
            "mcp_metadata_policy": "budgeted-v1",
            **(settings or {}),
            "pdf_options": {
                "metadata_prepass": False,
                "extract_images": False,
                "correct_images": False,
                "llm_boundary_merge": False,
                "prompt_cache": False,
                "skip_cropping": True,
                **(pdf_options or {}),
            },
        }
        document = ProcessedDocument(
            id="synthetic",
            user_id=1,
            filename="synthetic.pdf",
            file_path=str(source),
            status="processing",
            settings=frozen,
        )
        db.session.add(document)
        execution.request_json = {
            **execution.request_json,
            "recovery": freeze_recovery_contract(document, source, frozen),
        }
        db.session.commit()
        key = issue_access_key(1, "agent", ["mcp.work", "mcp.doc_processor"], [])
        principal = resolve_access_key(key.raw_token)
        execution_id = execution.id
        db.session.commit()
        run = PassiveRun(application, principal, execution_id)
        try:
            yield run
        finally:
            db.session.remove()
            run.queue.close()
            db.engine.dispose()
