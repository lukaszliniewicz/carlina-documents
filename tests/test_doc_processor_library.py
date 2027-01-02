"""What the library knows about each document, and the addresses it can be opened with."""

from __future__ import annotations

from importlib import import_module
from typing import Any

import pytest
import test_agent_activity as activity
import test_doc_processor_entered_choices as choices
from flask import Flask
from test_doc_processor_entered_choices import fixture_app as fixture_app
from test_doc_processor_entered_choices import library as library

routes = choices._routes
db = choices.db
_addon = routes.__name__.rpartition(".")[0]
_models = import_module(f"{_addon}.models")


def _import(library: Any) -> str:
    _status, document, _queued = activity._upload(
        library, "book.pdf", choices._pdf(), reader="agent"
    )
    return document["id"]


@pytest.mark.parametrize(
    "path", ["", "documents/one", "collections/two", "documents/one?view=issues"]
)
def test_every_address_of_the_library_leads_to_its_page(path: str) -> None:
    application = Flask(__name__)
    application.register_blueprint(routes.blueprint, url_prefix="/addons/doc_processor")
    adapter = application.url_map.bind("localhost")

    endpoint, _arguments = adapter.match(
        f"/addons/doc_processor/{path.partition('?')[0]}"
    )

    assert endpoint == "doc_processor.index"


def test_the_library_counts_the_issues_that_need_a_decision(library: Any) -> None:
    document_id = _import(library)
    with library.application.app_context():
        for number, status in enumerate(["open", "confirmed", "resolved", "dismissed"]):
            db.session.add(
                _models.DocProcessorIssue(
                    document_id=document_id,
                    owner_user_id=1,
                    source_key=f"page:{number}",
                    source_revision="1",
                    status=status,
                    payload={},
                )
            )
        db.session.commit()

    (shown,) = activity._listed(library)

    assert shown["open_issues"] == 2


@pytest.mark.parametrize(
    ("run_status", "entry_status", "status"),
    [
        ("running", "queued", 409),
        ("paused", "queued", 409),
        ("completed", "queued", 200),
    ],
)
def test_a_run_starts_its_documents_itself(
    library: Any, run_status: str, entry_status: str, status: int
) -> None:
    document_id = _import(library)
    with library.application.app_context():
        project = _models.DocumentProject(user_id=1, name="Letters")
        db.session.add(project)
        db.session.flush()
        run = _models.ProjectRun(
            project_id=project.id, user_id=1, status=run_status, concurrency_limit=1
        )
        db.session.add(run)
        db.session.flush()
        db.session.add(
            _models.ProjectRunDocument(
                run_id=run.id, document_id=document_id, status=entry_status
            )
        )
        db.session.commit()

    answered, answer, queued = activity._post(
        library,
        "process_document",
        f"/api/documents/{document_id}/process",
        document_id,
        model=None,
    )

    assert answered == status, answer
    assert bool(queued) is (status == 200)
    assert ("run of a collection" in answer.get("error", "")) is (status == 409)
