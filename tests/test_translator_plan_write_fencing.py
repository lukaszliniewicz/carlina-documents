"""Writes prepared against a superseded source plan are refused.

A writer reads the active plan, then writes records scoped to it. If an owner
correction commits a successor plan in between, the write must not land on the
old plan, where the carry has already run and nobody would see it. Each test
captures plan P1, commits a correction to P2, and then lets a writer that still
holds P1 try again. All projects are synthetic and live in the shared fixture's
temporary root.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from importlib import import_module
from typing import Any

import pytest
from test_translator_block_workspace_api import _plan as _plan_for
from test_translator_block_workspace_api import _project
from test_translator_block_workspace_api import app as fixture_app  # noqa: F401

from iarf_assistant.extensions import db

_TRANSLATOR = "iarf_assistant.addons.translator"
_block_workspace = import_module(f"{_TRANSLATOR}.block_workspace_api")
_corrections = import_module(f"{_TRANSLATOR}.source_plan_correction_persistence")
_models = import_module(f"{_TRANSLATOR}.models")
_review_records = import_module(f"{_TRANSLATOR}.review_records")
_scholarly = import_module(f"{_TRANSLATOR}.scholarly_review")

ReviewActor = _scholarly.ReviewActor
ScholarlyReviewError = _scholarly.ScholarlyReviewError

pytestmark = pytest.mark.usefixtures("fixture_app")

_HTML = (
    "<html><body>"
    "<p>Alpha widget turns.</p>"
    "<p>Beta widget waits.</p>"
    "<p>Delta is marginal.</p>"
    "</body></html>"
)


@dataclass
class _Superseded:
    project: Any
    stale: Any
    alpha_id: str
    note_id: str
    flag_id: str
    reviewer: Any

    @property
    def owner(self) -> Any:
        return ReviewActor("owner", self.project.user_id)


def _superseded(name: str) -> _Superseded:
    """A project whose plan P1 has just been replaced by a correction."""

    project = _project(name)
    plan, _record = _plan_for(project, _HTML)
    owner = ReviewActor("owner", project.user_id)
    alpha, _beta, delta = plan.blocks
    note = _scholarly.create_reader_note(
        project, block_id=alpha.id, body="Written on P1.", actor=owner
    )
    flag = _review_records.create_flag(
        project,
        block_id=alpha.id,
        kind="assumption",
        body="Raised on P1.",
        actor=owner,
        idempotency_key="flag-p1",
    )
    _grant, raw_grant = _scholarly.issue_share_grant(
        project, label="Reviewer", role="reviewer", actor=owner
    )
    db.session.commit()
    reviewer = _scholarly.resolve_share_grant(project, raw_grant)
    stale = _block_workspace.load_block_source_plan(project)
    _corrections.correct_active_source_plan(
        project,
        block_id=delta.id,
        action="exclude",
        expected_source_plan_id=stale.record.id,
        expected_active_version=1,
        idempotency_key="exclude-delta",
        owner_user_id=project.user_id,
    )
    return _Superseded(
        project=project,
        stale=stale,
        alpha_id=alpha.id,
        note_id=note["id"],
        flag_id=flag["id"],
        reviewer=reviewer,
    )


def _hold_stale_plan(monkeypatch: pytest.MonkeyPatch, case: _Superseded) -> None:
    """Make every writer read P1, as one that read it before the commit would."""

    stale = case.stale
    monkeypatch.setattr(
        _scholarly,
        "_workspace",
        lambda _project: (stale, stale.record, list(stale.plan.blocks)),
    )
    monkeypatch.setattr(
        _review_records,
        "_source_plan",
        lambda _project: (stale.record, list(stale.plan.blocks)),
    )
    monkeypatch.setattr(
        _block_workspace, "load_block_source_plan", lambda _project: stale
    )


def _rows(model: str, case: _Superseded) -> int:
    return int(
        getattr(_models, model)
        .query.filter_by(source_plan_id=case.stale.record.id)
        .count()
    )


def _create_note(case: _Superseded) -> object:
    return _scholarly.create_reader_note(
        case.project, block_id=case.alpha_id, body="Too late.", actor=case.owner
    )


def _revise_note(case: _Superseded) -> object:
    return _scholarly.revise_reader_note(
        case.project,
        case.note_id,
        expected_head_version=1,
        actor=case.owner,
        body="Too late.",
    )


def _create_flag(case: _Superseded) -> object:
    return _review_records.create_flag(
        case.project,
        block_id=case.alpha_id,
        kind="revisit",
        body="Too late.",
        actor=case.owner,
        idempotency_key="flag-late",
    )


def _transition_flag(case: _Superseded) -> object:
    return _review_records.transition_flag(
        case.project,
        flag_id=case.flag_id,
        action="resolve",
        expected_sequence=1,
        actor=case.owner,
        idempotency_key="resolve-late",
        note="Too late.",
    )


def _create_suggestion(case: _Superseded) -> object:
    return _scholarly.create_glossary_suggestion(
        case.project, "widget", "widżet", None, case.reviewer, "suggest-late"
    )


_SCHOLARLY_WRITERS: list[tuple[str, Callable[[_Superseded], object], str]] = [
    ("create_reader_note", _create_note, "TranslationReaderNoteRevision"),
    ("revise_reader_note", _revise_note, "TranslationReaderNoteRevision"),
    ("create_flag", _create_flag, "TranslationReviewFlagEvent"),
    ("transition_flag", _transition_flag, "TranslationReviewFlagEvent"),
    ("create_glossary_suggestion", _create_suggestion, "TranslationGlossarySuggestion"),
]


@pytest.mark.parametrize(
    ("writer", "model"),
    [(write, model) for _name, write, model in _SCHOLARLY_WRITERS],
    ids=[name for name, _write, _model in _SCHOLARLY_WRITERS],
)
def test_review_writes_to_a_superseded_plan_are_refused(
    monkeypatch: pytest.MonkeyPatch,
    writer: Callable[[_Superseded], object],
    model: str,
):
    case = _superseded(f"Fence{writer.__name__}")
    before = _rows(model, case)
    _hold_stale_plan(monkeypatch, case)

    with pytest.raises(ScholarlyReviewError) as refused:
        writer(case)

    assert refused.value.code == "source-plan-active-conflict"
    assert _rows(model, case) == before
    db.session.rollback()


def test_owner_glossary_save_to_a_superseded_plan_is_refused(
    monkeypatch: pytest.MonkeyPatch,
):
    case = _superseded("FenceGlossarySave")
    concepts = _rows("TranslationGlossaryConcept", case)
    _hold_stale_plan(monkeypatch, case)

    with pytest.raises(_block_workspace.BlockWorkspaceIntegrityError) as refused:
        _block_workspace.persist_human_glossary_entry(
            case.project,
            source_term="widget",
            target_term="widżet",
            notes=None,
            author_user_id=case.project.user_id,
        )

    assert refused.value.code == "source-plan-active-conflict"
    assert _rows("TranslationGlossaryConcept", case) == concepts
    assert _rows("TranslationGlossaryRevision", case) == 0


def test_writers_on_the_active_plan_still_succeed():
    case = _superseded("FenceActivePlan")
    active = _block_workspace.load_block_source_plan(case.project)
    created = _scholarly.create_reader_note(
        case.project,
        block_id=active.plan.blocks[0].id,
        body="On P2.",
        actor=case.owner,
    )
    db.session.commit()
    assert created["block_id"] == active.plan.blocks[0].id
