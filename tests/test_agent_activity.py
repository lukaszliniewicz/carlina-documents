"""How documents and projects are handed to an agent, and what their owner sees."""

from __future__ import annotations

import io
from datetime import timedelta
from importlib import import_module
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from unittest.mock import patch

import pytest
import test_doc_processor_entered_choices as choices
from flask import Flask, g
from passive_run_support import claim_next_work, page_html, passive_run
from test_doc_processor_entered_choices import fixture_app as fixture_app
from test_doc_processor_entered_choices import library as library

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

routes = choices._routes
db = choices.db
_program = routes.__name__.split(".")[0]
_activity = import_module(f"{_program}.core.agent_activity")
_models = import_module(f"{_program}.models")
_translator = import_module(f"{_program}.addons.translator.routes")
_documents = import_module(f"{_program}.addons.doc_processor.models")
_utc = import_module("carlina.core.utc")
_intake = import_module(f"{_program}.addons.doc_processor.intake")
_reasoning = import_module(f"{_program}.addons.doc_processor.reasoning_snapshot")

NO_MODEL = "Choose a model that can read images."


def _post(
    library: Any,
    view: str,
    path: str,
    *args: str,
    model: str | None = NO_MODEL,
    **form: Any,
) -> Any:
    """Call a route as the owner of the library, who has set up no model."""

    with (
        library.application.test_request_context(path, method="POST", data=form),
        patch.object(routes, "current_user", SimpleNamespace(id=1)),
        patch.object(routes, "_enqueue_document_job", return_value="job-1") as queued,
        patch.object(routes, "_get_task_queue", return_value=library.queue),
        patch.object(routes, "_persist_active_job_marker"),
        patch.object(routes, "validate_pdf_model_readiness", return_value=model),
        patch(
            f"{_program}.core.model_router.ModelRouter.get_model_for_tier",
            return_value=None,
        ),
    ):
        answer = getattr(routes, view).__wrapped__(*args)
    response, status = answer if isinstance(answer, tuple) else (answer, 200)
    return status, response.get_json(), [call.args[1] for call in queued.call_args_list]


def _upload(library: Any, name: str, content: bytes, **form: Any) -> Any:
    file = (io.BytesIO(content), name)
    return _post(library, "upload_document", "/api/documents", file=file, **form)


def _listed(library: Any) -> list[dict[str, Any]]:
    with (
        library.application.test_request_context("/api/documents"),
        patch.object(routes, "current_user", SimpleNamespace(id=1)),
    ):
        return routes.list_documents.__wrapped__().get_json()


def test_a_pdf_for_an_agent_needs_no_model(library: Any) -> None:
    status, document, queued = _upload(
        library, "book.pdf", choices._pdf(), reader="agent"
    )

    assert (status, document["status"], queued) == (201, "created", [])
    (shown,) = _listed(library)
    assert shown["agent"] == {"state": "waiting", "last_activity_at": None}


def test_an_agent_reads_whatever_the_chosen_models_can_do(library: Any) -> None:
    refused = _reasoning.ReasoningSnapshotError("This model only thinks a little.")
    form = {"parsing_model": "maker/reader", "metadata_model": "maker/reader"}
    with db.session.no_autoflush:
        collection = _documents.DocumentProject(user_id=1, name="Letters")
        db.session.add(collection)
        db.session.commit()
    target = f"/api/projects/{collection.id}/documents/upload"

    with patch.object(_intake, "build_reasoning_snapshot", side_effect=refused):
        for reader, expected in (("agent", 201), ("model", 400)):
            status, answer, _ = _upload(
                library, "book.pdf", choices._pdf(), reader=reader, **form
            )
            assert status == expected, answer
            status, answer, _ = _post(
                library,
                "upload_project_documents",
                target,
                str(collection.id),
                files=(io.BytesIO(choices._pdf()), "letter.pdf"),
                reader=reader,
                **form,
            )
            assert status == expected, answer


def test_an_agent_starts_the_pdf_that_was_left_for_it(library: Any) -> None:
    _status, document, _queued = _upload(
        library, "book.pdf", choices._pdf(), reader="agent"
    )

    choices._start(library, document["id"], 6)

    row = library.stored(document["id"])
    assert row.status == "processing"
    assert row.settings["mcp_execution_mode"] == "passive"


def test_a_model_still_has_to_be_chosen_otherwise(library: Any) -> None:
    status, answer, _queued = _upload(library, "book.pdf", choices._pdf())
    assert (status, answer["error"]) == (400, NO_MODEL)

    status, answer, _queued = _upload(library, "book.pdf", choices._pdf(), reader="me")
    assert status == 400
    assert "AI agent" in answer["error"]


def test_a_collection_asks_for_a_reader_like_a_single_upload(library: Any) -> None:
    with library.application.app_context():
        collection = _documents.DocumentProject(user_id=1, name="Letters")
        db.session.add(collection)
        db.session.commit()
        collection_id = str(collection.id)

    status, answer, _queued = _post(
        library,
        "upload_project_documents",
        f"/api/projects/{collection_id}/documents/upload",
        collection_id,
        files=(io.BytesIO(choices._pdf()), "book.pdf"),
        reader="me",
    )

    assert status == 400
    assert "AI agent" in answer["error"]
    assert _listed(library) == []


@pytest.mark.parametrize(
    ("options", "queued", "expected"),
    [
        ({}, ["prepare_crop_review"], "preparing_crop_review"),
        ({"metadata_prepass": False}, [], "needs_cropping"),
        ({"skip_cropping": True}, ["process_document"], "processing"),
    ],
)
def test_a_first_start_has_the_same_crop_review_as_an_upload(
    library: Any, options: dict[str, bool], queued: list[str], expected: str
) -> None:
    document = library.imported(options)
    path = f"/api/documents/{document}/process"

    status, answer, tasks = _post(
        library, "process_document", path, document, model=None
    )

    assert (status, answer["success"], tasks) == (200, True, queued)
    assert library.stored(document).status == expected


@pytest.fixture
def run(tmp_path: Path) -> Iterator[Any]:
    with passive_run(tmp_path, pages=2, batches=[(1, 1), (2, 2)], settings={}) as book:
        book.answers = {1: page_html("<p>One.</p>"), 2: page_html("<p>Two.</p>")}
        yield book


def _seen() -> Any:
    db.session.remove()
    return _activity.agent_activity(1, "doc_processor").get("synthetic")


def test_the_owner_sees_whether_an_agent_has_to_act(run: Any) -> None:
    assert _seen() == {"state": "preparing", "last_activity_at": None}

    assert run.poll() is None
    assert _seen() == {"state": "waiting", "last_activity_at": None}

    claim_next_work(run.principal, "reader", execution_id=run.execution_id)
    seen = _seen()
    assert seen["state"] == "working"
    assert seen["last_activity_at"].endswith("Z")

    work = db.session.query(_models.McpWorkItem).filter_by(state="leased").one()
    work.lease_expires_at = _utc.utc_now() - timedelta(minutes=1)
    db.session.commit()
    assert _seen() == {"state": "waiting", "last_activity_at": seen["last_activity_at"]}


def test_a_finished_run_is_not_shown(run: Any) -> None:
    run.extract()
    assert _seen() is None


@pytest.mark.parametrize(
    ("status", "mode", "found", "shown"),
    [
        ("setup", "passive", None, "waiting"),
        ("setup", "managed", None, None),
        ("ready", "passive", None, None),
        ("translating", "passive", "working", "working"),
    ],
)
def test_a_project_for_an_agent_waits_for_it(
    status: str, mode: str, found: str | None, shown: str | None
) -> None:
    project = SimpleNamespace(id="p", status=status, settings={"execution_mode": mode})
    agents = {"p": {"state": found, "last_activity_at": None}} if found else {}

    state = _translator._agent_state(project, agents)

    assert (state or {}).get("state") == shown


@pytest.mark.parametrize("guest", [False, True])
def test_the_status_of_a_project_tells_only_the_owner_about_the_agent(
    *, guest: bool
) -> None:
    operation = SimpleNamespace(state="running")
    project = SimpleNamespace(id="p", user_id=1, status="translating")
    agent = {"state": "waiting", "last_activity_at": None}
    application = Flask(__name__)
    with (
        application.app_context(),
        patch.object(_translator, "_latest_operation", return_value=operation),
        patch.object(
            _translator, "_safe_operation_projection", return_value={"id": "o"}
        ),
        patch.object(_translator, "agent_activity", return_value={"p": agent}),
    ):
        g.is_guest = guest
        status = _translator._project_status_payload(project)

    assert status["latest_operation"].get("agent") == (None if guest else agent)
