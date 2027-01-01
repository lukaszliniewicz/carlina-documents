"""The project list tells an agent what is translated, page by page."""

from __future__ import annotations

import asyncio
from importlib import import_module
from types import SimpleNamespace

import pytest
from sqlalchemy import event
from test_translator_mcp_registration import _register
from test_translator_target_persistence import (
    _alignment,
    _candidate,
    _plan_for,
    _project,
)
from test_translator_target_persistence import app as fixture_app  # noqa: F401

_ADDON = "iarf" + "_assistant.addons.translator"
_models = import_module(f"{_ADDON}.models")
_targets = import_module(f"{_ADDON}.target_persistence")
_client = import_module(f"{_ADDON}.api_client").TranslatorClient
db = import_module("iarf" + "_assistant.extensions").db
ToolError = import_module("mcp.server.mcpserver.exceptions").ToolError
_TWO = "<html><body><p>Dao is a term.</p><p>So is De.</p></body></html>"


@pytest.fixture
def listing(request):
    """An owner with a project of two planned blocks, and the owner's list."""

    request.getfixturevalue("fixture_app")
    project = _project()
    plan, record = _plan_for(project, _TWO)
    db.session.commit()
    client = _client(SimpleNamespace(), {"current_user_id": project.user_id})

    def translate(index):
        block = plan.blocks[index]
        revision = _targets.persist_target_revision(
            record,
            _candidate(plan, record, block, "Termin."),
            target_language="pl",
            author_type="model",
        )
        _targets.activate_target_revision(
            record,
            block_id=block.id,
            revision_id=revision.id,
            alignment_revision_id=_alignment(record, revision).id,
            expected_version=0,
        )
        db.session.commit()

    def operation(kind, state):
        row = _models.TranslationOperation(
            project_id=project.id,
            owner_user_id=project.user_id,
            kind=kind,
            state=state,
            idempotency_key=f"{kind}-{state}",
            request_fingerprint="a" * 64,
        )
        db.session.add(row)
        db.session.commit()
        return row

    def another(name):
        row = _models.TranslationProject(
            user_id=project.user_id,
            name=name,
            source_lang="en",
            target_lang="pl",
            settings={},
        )
        db.session.add(row)
        db.session.commit()
        return row

    return SimpleNamespace(
        another=another,
        client=client,
        operation=operation,
        project=project,
        translate=translate,
    )


def _only(listing):
    (item,) = listing.client.project_page()["projects"]
    return item["state"], item["translated_units"], item["total_units"]


def test_the_state_follows_the_blocks(listing):
    listing.project.status = "completed"
    db.session.commit()
    assert _only(listing) == ("planned", 0, 2)
    listing.translate(0)
    assert _only(listing) == ("partly_translated", 1, 2)
    listing.translate(1)
    assert _only(listing) == ("translated", 2, 2)


def test_running_work_shows_but_not_an_export_or_an_analysis(listing):
    listing.translate(0)
    for kind, state, shown in (
        ("document_block_export", "running", "partly_translated"),
        ("analyze_terminology", "running", "partly_translated"),
        ("document_block_translate", "queued", "translating"),
        ("plan_document_blocks", "running", "planning"),
    ):
        operation = listing.operation(kind, state)
        assert _only(listing)[0] == shown
        operation.state = "failed"
        db.session.commit()
    assert _only(listing)[0] == "partly_translated"


def test_a_project_without_a_plan_or_with_segments(listing):
    empty = listing.another("Empty")
    older = listing.another("Older")
    for position, status in enumerate(["approved", "human_approved", "pending"]):
        db.session.add(
            _models.TranslationSegment(
                project_id=older.id,
                order_index=position,
                html_tag="p",
                original_text="x",
                status=status,
            )
        )
    db.session.commit()
    shown = {
        item["id"]: (item["state"], item["translated_units"], item["total_units"])
        for item in listing.client.project_page()["projects"]
    }
    assert shown[empty.id] == ("not_planned", 0, 0)
    assert shown[older.id] == ("partly_translated", 2, 3)


@pytest.mark.parametrize("state", ["translated", "not_planned"])
def test_a_document_without_text_to_translate_is_finished(listing, state):
    plan = db.session.query(_models.TranslationSourcePlan).one()
    plan.block_count = 0
    db.session.flush()
    found = listing.client.project_page(state=state)["projects"]
    assert len(found) == (state == "translated")
    db.session.rollback()


def test_the_filter_reaches_projects_beyond_the_first_page(listing):
    """It used to look for finished projects among the newest few only."""

    listing.translate(0)
    listing.translate(1)
    for number in range(5):
        listing.another(f"Newer {number}")
    page = listing.client.project_page
    for name in ("translated", "completed"):
        found = page(state=name, limit=1)
        assert [item["id"] for item in found["projects"]] == [listing.project.id]
        assert found["has_more"] is False
        assert found["next_offset"] is None
    assert page(state="in_progress")["projects"] == []


def test_every_project_is_on_exactly_one_page(listing):
    for number in range(4):
        listing.another(f"Book {number}")
    seen, offset = [], 0
    while offset is not None:
        found = listing.client.project_page(limit=2, offset=offset)
        assert found["has_more"] is (found["next_offset"] is not None)
        seen += [item["id"] for item in found["projects"]]
        offset = found["next_offset"]
    assert len(seen) == len(set(seen)) == 5


def test_other_owners_projects_stay_out(listing):
    _plan_for(_project("another-owner@example.test"))
    db.session.commit()
    assert len(listing.client.project_page()["projects"]) == 1


def test_a_page_counts_all_projects_in_one_query(listing):
    statements = []

    def record(_connection, _cursor, statement, *_rest):
        if "translation_target_block_active" in statement:
            statements.append(statement)

    for number in range(3):
        listing.another(f"Book {number}")
    event.listen(db.engine, "before_cursor_execute", record)
    try:
        listing.client.project_page()
    finally:
        event.remove(db.engine, "before_cursor_execute", record)
    assert len(statements) == 1


def test_the_tool_offers_the_states_and_refuses_others(tmp_path):
    server, _app, _owners, client = _register(tmp_path)
    call = server.call_tool
    asyncio.run(call("carlina_translator_list", {"status": "completed", "offset": 50}))
    assert client.calls == [
        ("project_page", (), {"state": "completed", "limit": 50, "offset": 50})
    ]
    for wrong in ({"status": "ready"}, {"limit": 0}, {"limit": 101}, {"offset": -1}):
        with pytest.raises(ToolError):
            asyncio.run(call("carlina_translator_list", wrong))
    assert len(client.calls) == 1
