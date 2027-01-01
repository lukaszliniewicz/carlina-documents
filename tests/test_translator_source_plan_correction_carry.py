"""Per-block state that an owner merge or exclusion carries to the successor plan.

Every project here is synthetic and lives in the temporary root of the shared
workspace fixture. A correction builds a successor plan over the same attested
snapshot; these tests pin what the active project still shows afterwards.

Every connection requests WAL, so a correction here reads the predecessor's
records before it takes the writer. The lock-first path is covered by the
tests that run outside WAL or have the upgrade refused.
"""

from __future__ import annotations

import sqlite3
import threading
import time
from dataclasses import dataclass
from importlib import import_module
from types import SimpleNamespace
from typing import Any

import pytest
from flask import Flask, current_app
from flask_login import login_user, logout_user
from sqlalchemy import event
from sqlalchemy.exc import OperationalError
from test_translator_block_workspace_api import _candidate, _plan, _project
from test_translator_block_workspace_api import app as fixture_app  # noqa: F401

from iarf_assistant.extensions import db
from iarf_assistant.models import User

_TRANSLATOR = "iarf_assistant.addons.translator"
_alignment_persistence = import_module(f"{_TRANSLATOR}.alignment_persistence")
_block_contract = import_module(f"{_TRANSLATOR}.block_contract")
_block_persistence = import_module(f"{_TRANSLATOR}.block_persistence")
_block_workspace = import_module(f"{_TRANSLATOR}.block_workspace_api")
_carry = import_module(f"{_TRANSLATOR}.source_plan_carry")
_corrections = import_module(f"{_TRANSLATOR}.source_plan_correction_persistence")
_document_review = import_module(f"{_TRANSLATOR}.document_review")
_plan_corrections = import_module(f"{_TRANSLATOR}.source_plan_corrections")
_integrity = import_module(f"{_TRANSLATOR}.integrity_receipts")
_models = import_module(f"{_TRANSLATOR}.models")
_review_records = import_module(f"{_TRANSLATOR}.review_records")
_scholarly = import_module(f"{_TRANSLATOR}.scholarly_review")
_shared = import_module(f"{_TRANSLATOR}.shared_glossary")
_target_contract = import_module(f"{_TRANSLATOR}.target_contract")
_target_persistence = import_module(f"{_TRANSLATOR}.target_persistence")
_working_glossary = import_module(f"{_TRANSLATOR}.working_glossary")

ReviewActor = _scholarly.ReviewActor
SourcePlanCorrectionError = _corrections.SourcePlanCorrectionError

pytestmark = pytest.mark.usefixtures("fixture_app")


_HTML = (
    "<html><body>"
    "<p>Alpha widget turns.</p>"
    "<p>Beta widget waits.</p>"
    "<p>Gamma keeps going.</p>"
    "<p>Delta is marginal.</p>"
    "</body></html>"
)


@dataclass
class _Scenario:
    project: Any
    plan: Any
    record: Any
    owner: Any
    locked_concept_id: str
    proposal_concept_id: str
    source_note_id: str
    block_note_id: str
    target_note_id: str
    retired_note_id: str
    open_flag_id: str
    resolved_flag_id: str
    translator_note_id: str
    mirrored_note_id: str
    asset_id: str


def _owner_actor(project: Any) -> Any:
    return ReviewActor("owner", project.user_id)


def _model_target_with_note(project: Any, plan: Any, record: Any, block: Any) -> Any:
    """Activate a model revision with one translator note, as a window would."""

    candidate = _candidate(plan, record, block, "Gamma idzie dalej.")
    revision = _target_persistence.persist_target_revision(
        record,
        candidate,
        target_language=project.target_lang,
        author_type="model",
        notes=[{"anchor": "idzie", "body": "Literally: keeps walking."}],
    )
    span_set = _alignment_persistence.persist_target_span_set(
        record, revision, verified_plan=plan
    )
    alignment = _alignment_persistence.persist_alignment_revision(
        record, span_set, review_state="needs_review", verified_plan=plan
    )
    _target_persistence.activate_target_revision(
        record,
        block_id=block.id,
        revision_id=revision.id,
        alignment_revision_id=alignment.id,
        expected_version=0,
        verified_plan=plan,
    )
    db.session.commit()
    return revision


def _populated(app: Flask, name: str) -> _Scenario:
    project = _project(name)
    plan, record = _plan(project, _HTML)
    owner = db.session.get(User, project.user_id)
    actor = _owner_actor(project)
    alpha, beta, gamma, delta = plan.blocks

    for block, text in (
        (alpha, "Alfa widżet obraca się."),
        (beta, "Beta widżet czeka."),
        (delta, "Delta jest marginalna."),
    ):
        _block_workspace.persist_manual_candidate(
            project,
            block.id,
            _candidate(plan, record, block, text),
            0,
            author_user_id=project.user_id,
        )
    translator_revision = _model_target_with_note(project, plan, record, gamma)
    translator_note = _models.TranslationTargetBlockNote.query.filter_by(
        revision_id=translator_revision.id
    ).one()
    mirrored = next(
        note
        for note in _scholarly.list_reader_notes(project, include_retired=True)
        if f"legacy-target-note-v1:{translator_note.id}" in note["citations"]
    )

    with app.test_request_context("/glossary"):
        login_user(owner)
        locked = _block_workspace.persist_human_glossary_entry(
            project,
            source_term="widget",
            target_term="widżet",
            notes="Owner decision.",
            author_user_id=project.user_id,
        )
        logout_user()
    locked_concept_id = locked["entries"][0]["concept_id"]
    proposal = _working_glossary.propose_glossary(
        project,
        source_plan_id=record.id,
        entries=[
            {
                "source_term": "keeps going",
                "target_term": "idzie dalej",
                "occurrences": [{"block_id": gamma.id, "quote": "keeps going"}],
            },
            {
                "source_term": "waits",
                "target_term": "czeka",
                "occurrences": [{"block_id": beta.id, "quote": "waits"}],
            },
        ],
        idempotency_key="carry-proposals",
    )
    db.session.commit()

    source_note = _scholarly.create_reader_note(
        project,
        block_id=beta.id,
        body="Waiting is the point.",
        actor=actor,
        anchor={"kind": "source", "anchor_text": "widget", "occurrence_index": 0},
    )
    block_note = _scholarly.create_reader_note(
        project,
        block_id=delta.id,
        body="Printed in the margin.",
        actor=actor,
    )
    target_note = _scholarly.create_reader_note(
        project,
        block_id=gamma.id,
        body="Keep the motion.",
        actor=actor,
        anchor={"kind": "target", "anchor_text": "dalej", "occurrence_index": 0},
    )
    retired_note = _scholarly.create_reader_note(
        project,
        block_id=alpha.id,
        body="Superseded remark.",
        actor=actor,
    )
    _scholarly.transition_reader_note(
        project,
        retired_note["id"],
        expected_head_version=1,
        next_state="retired",
        actor=actor,
    )
    db.session.commit()

    open_flag = _review_records.create_flag(
        project,
        block_id=alpha.id,
        kind="assumption",
        body="Is it a gadget?",
        actor=actor,
        idempotency_key="flag-open",
        excerpt="widget",
    )
    resolved_flag = _review_records.create_flag(
        project,
        block_id=gamma.id,
        kind="revisit",
        body="Check the verb.",
        actor=actor,
        idempotency_key="flag-resolved",
    )
    _review_records.transition_flag(
        project,
        flag_id=resolved_flag["id"],
        action="resolve",
        expected_sequence=1,
        actor=actor,
        idempotency_key="flag-resolve",
        note="The verb is right.",
    )
    db.session.commit()

    asset = _shared.create_asset(
        project.user_id,
        project_id=project.id,
        name="Widgets",
        concept_ids=[locked_concept_id],
        idempotency_key="carry-asset",
    )
    db.session.commit()
    assert proposal["items"]
    return _Scenario(
        project=project,
        plan=plan,
        record=record,
        owner=owner,
        locked_concept_id=locked_concept_id,
        proposal_concept_id=proposal["items"][0]["concept_id"],
        source_note_id=source_note["id"],
        block_note_id=block_note["id"],
        target_note_id=target_note["id"],
        retired_note_id=retired_note["id"],
        open_flag_id=open_flag["id"],
        resolved_flag_id=resolved_flag["id"],
        translator_note_id=translator_note.id,
        mirrored_note_id=mirrored["id"],
        asset_id=asset["id"],
    )


def _correct(
    app: Flask,
    scenario: _Scenario,
    *,
    block_id: str,
    action: str,
    key: str,
    record: Any | None = None,
    version: int = 1,
    authenticated: bool = True,
) -> dict[str, Any]:
    plan_record = record or scenario.record
    with app.test_request_context("/correct"):
        if authenticated:
            login_user(scenario.owner)
        try:
            return _corrections.correct_active_source_plan(
                scenario.project,
                block_id=block_id,
                action=action,
                expected_source_plan_id=plan_record.id,
                expected_active_version=version,
                idempotency_key=key,
                owner_user_id=scenario.project.user_id,
            )
        finally:
            if authenticated:
                logout_user()


def _active(project: Any) -> tuple[Any, Any]:
    pointer = _block_persistence.active_source_plan_pointer(project.id)
    record = db.session.get(_models.TranslationSourcePlan, pointer.source_plan_id)
    return record, _block_persistence.rehydrate_source_plan(record)


def _merge_alpha_beta(app: Flask, scenario: _Scenario) -> dict[str, Any]:
    return _correct(
        app,
        scenario,
        block_id=scenario.plan.blocks[0].id,
        action="merge_next",
        key="merge-alpha-beta",
    )


def _notes_by_body(project: Any) -> dict[str, dict[str, Any]]:
    return {
        note["body"]: note
        for note in _scholarly.list_reader_notes(
            project, include_proposed=True, include_retired=True
        )
    }


def test_merge_carries_locked_and_proposed_glossary_with_occurrences():
    scenario = _populated(current_app, "CarryGlossary")
    _merge_alpha_beta(current_app, scenario)
    record, plan = _active(scenario.project)
    merged, gamma = plan.blocks[0], plan.blocks[1]

    locked = _block_workspace.build_block_glossary_payload(scenario.project)["entries"]
    assert [(entry["source_term"], entry["target_term"]) for entry in locked] == [
        ("widget", "widżet")
    ]
    assert locked[0]["notes"] == "Owner decision."
    assert locked[0]["concept_id"] != scenario.locked_concept_id

    current = {
        entry["source_term"]: entry
        for entry in _working_glossary.snapshot_current_glossary_entries(record)
    }
    assert set(current) == {"widget", "keeps going", "waits"}
    assert current["widget"]["authority"] == "human_locked"
    assert current["keeps going"]["authority"] == "model_advisory"
    assert current["keeps going"]["provenance"] == "passive-executor"
    # Observations follow the block map: "waits" sat in the right-hand
    # constituent and now lies inside the merged block, shifted by "Alpha
    # widget turns. ".
    waits = current["waits"]["observations"][0]
    assert waits["block_id"] == merged.id
    assert merged.projection[waits["start_offset"] : waits["end_offset"]] == "waits"
    assert current["keeps going"]["observations"][0]["block_id"] == gamma.id

    occurrences = _models.TranslationGlossaryOccurrence.query.filter_by(
        source_plan_id=record.id
    ).all()
    assert sorted(
        (row.block_id, plan_block.projection[row.start_offset : row.end_offset])
        for row in occurrences
        for plan_block in plan.blocks
        if plan_block.id == row.block_id
    ) == sorted([(merged.id, "waits"), (gamma.id, "keeps going")])


def test_merge_carries_reader_notes_and_remaps_source_anchors():
    scenario = _populated(current_app, "CarryNotes")
    _merge_alpha_beta(current_app, scenario)
    record, plan = _active(scenario.project)
    merged, gamma, delta = plan.blocks

    notes = _notes_by_body(scenario.project)
    source = notes["Waiting is the point."]
    assert source["block_id"] == merged.id
    assert source["state"] == "active"
    assert source["anchor_kind"] == "source"
    assert source["anchor_text"] == "widget"
    # The merged block repeats "widget"; the note keeps pointing at the
    # second constituent's occurrence.
    assert source["occurrence_index"] == 1
    assert source["author_type"] == "system"

    target = notes["Keep the motion."]
    assert target["block_id"] == gamma.id
    assert target["state"] == "active"
    assert target["anchor_kind"] == "target"
    pointer = db.session.get(
        _models.TranslationTargetBlockActive,
        {"source_plan_id": record.id, "block_id": gamma.id},
    )
    assert target["target_revision_id"] == pointer.revision_id

    assert notes["Printed in the margin."]["block_id"] == delta.id
    assert notes["Superseded remark."]["state"] == "retired"
    assert notes["Superseded remark."]["block_id"] == merged.id


def test_merge_degrades_a_target_anchor_whose_target_did_not_carry():
    scenario = _populated(current_app, "CarryTargetAnchor")
    alpha = scenario.plan.blocks[0]
    note = _scholarly.create_reader_note(
        scenario.project,
        block_id=alpha.id,
        body="About obraca.",
        actor=_owner_actor(scenario.project),
        anchor={"kind": "target", "anchor_text": "obraca", "occurrence_index": 0},
    )
    db.session.commit()
    result = _merge_alpha_beta(current_app, scenario)

    carried = _notes_by_body(scenario.project)["About obraca."]
    assert carried["anchor_kind"] == "block"
    assert carried["state"] == "needs_review"
    assert {
        item["predecessor_note_id"]
        for item in result["carried"]["reanchored_reader_notes"]
    } == {note["id"]}


def test_merge_carries_flags_with_their_state():
    scenario = _populated(current_app, "CarryFlags")
    _merge_alpha_beta(current_app, scenario)
    _record, plan = _active(scenario.project)
    merged, gamma = plan.blocks[0], plan.blocks[1]

    listing = _review_records.list_flags(
        scenario.project,
        actor=_owner_actor(scenario.project),
        states=["open", "resolved", "dismissed"],
    )
    by_body = {item["body"]: item for item in listing["items"]}
    assert set(by_body) == {"Is it a gadget?", "Check the verb."}
    opened = by_body["Is it a gadget?"]
    assert (opened["block_id"], opened["state"], opened["kind"]) == (
        merged.id,
        "open",
        "assumption",
    )
    assert opened["excerpt"] == "widget"
    resolved = by_body["Check the verb."]
    assert (resolved["block_id"], resolved["state"]) == (gamma.id, "resolved")
    assert resolved["history"][-1]["note"] == "The verb is right."
    assert {opened["id"], resolved["id"]}.isdisjoint(
        {scenario.open_flag_id, scenario.resolved_flag_id}
    )


def test_merge_carries_translator_notes_and_mirrored_reader_note_state():
    scenario = _populated(current_app, "CarryTranslatorNotes")
    _scholarly.revise_reader_note(
        scenario.project,
        scenario.mirrored_note_id,
        expected_head_version=1,
        actor=_owner_actor(scenario.project),
        anchor={"kind": "target", "anchor_text": "dalej", "occurrence_index": 0},
    )
    _scholarly.transition_reader_note(
        scenario.project,
        scenario.mirrored_note_id,
        expected_head_version=2,
        next_state="retired",
        actor=_owner_actor(scenario.project),
    )
    db.session.commit()
    _merge_alpha_beta(current_app, scenario)
    record, plan = _active(scenario.project)
    gamma = plan.blocks[1]

    pointer = db.session.get(
        _models.TranslationTargetBlockActive,
        {"source_plan_id": record.id, "block_id": gamma.id},
    )
    carried = _models.TranslationTargetBlockNote.query.filter_by(
        revision_id=pointer.revision_id
    ).all()
    assert [(row.anchor_text, row.body) for row in carried] == [
        ("idzie", "Literally: keeps walking.")
    ]
    mirrored = [
        note
        for note in _scholarly.list_reader_notes(scenario.project, include_retired=True)
        if f"legacy-target-note-v1:{carried[0].id}" in note["citations"]
    ]
    assert len(mirrored) == 1
    assert mirrored[0]["state"] == "retired"
    assert mirrored[0]["body"] == "Literally: keeps walking."
    # The owner moved the note to another word; the counterpart follows.
    assert (mirrored[0]["anchor_kind"], mirrored[0]["anchor_text"]) == (
        "target",
        "dalej",
    )
    assert mirrored[0]["target_revision_id"] == pointer.revision_id


def test_merge_carries_a_mirrored_note_of_an_earlier_target_revision():
    """A translator note's reader note outlives a hand edit of its target."""

    scenario = _populated(current_app, "CarryEarlierMirror")
    project, plan, record = scenario.project, scenario.plan, scenario.record
    gamma = plan.blocks[2]
    _scholarly.revise_reader_note(
        project,
        scenario.mirrored_note_id,
        expected_head_version=1,
        actor=_owner_actor(project),
        body="Owner wording: keeps walking.",
    )
    db.session.commit()
    _block_workspace.persist_manual_candidate(
        project,
        gamma.id,
        _candidate(plan, record, gamma, "Gamma idzie dalej naprzód."),
        1,
        author_user_id=project.user_id,
    )
    db.session.commit()
    before = _notes_by_body(project)["Owner wording: keeps walking."]
    edited = db.session.get(
        _models.TranslationTargetBlockActive,
        {"source_plan_id": record.id, "block_id": gamma.id},
    )
    # The hand-edited revision has no translator notes of its own; the
    # mirrored note now follows it.
    assert before["target_revision_id"] == edited.revision_id
    assert not _models.TranslationTargetBlockNote.query.filter_by(
        revision_id=edited.revision_id
    ).all()

    result = _merge_alpha_beta(current_app, scenario)
    successor_record, successor_plan = _active(project)
    successor_gamma = successor_plan.blocks[1]
    pointer = db.session.get(
        _models.TranslationTargetBlockActive,
        {"source_plan_id": successor_record.id, "block_id": successor_gamma.id},
    )

    carried = _notes_by_body(project)["Owner wording: keeps walking."]
    assert carried["id"] != scenario.mirrored_note_id
    assert carried["block_id"] == successor_gamma.id
    assert carried["state"] == before["state"]
    assert carried["citations"] == before["citations"]
    assert (carried["anchor_kind"], carried["anchor_text"]) == ("target", "idzie")
    assert carried["target_revision_id"] == pointer.revision_id
    assert result["carried"]["not_carried"] == []
    assert result["carried"]["reanchored_reader_notes"] == []


def test_merge_rebinds_the_shared_glossary():
    scenario = _populated(current_app, "CarryShared")
    _merge_alpha_beta(current_app, scenario)
    record, _plan_value = _active(scenario.project)

    state = _shared.project_state(
        scenario.project.user_id, project_id=scenario.project.id
    )
    assert state["stale_source_plan"] is False
    assert state["source_plan_id"] == record.id
    linked = [term for term in state["local_terms"] if term["asset_concept_id"]]
    assert [term["source_term"] for term in linked] == ["widget"]
    preview = _shared.preview_import(
        scenario.project.user_id,
        project_id=scenario.project.id,
        asset_id=scenario.asset_id,
        revision=1,
        mode="copy",
    )
    assert [row["status"] for row in preview["rows"]] == ["unchanged"]


def test_exclude_carries_state_and_reports_records_of_the_excluded_block():
    scenario = _populated(current_app, "CarryExclude")
    delta = scenario.plan.blocks[3]
    flag = _review_records.create_flag(
        scenario.project,
        block_id=delta.id,
        kind="source_defect",
        body="Marginalia, not text.",
        actor=_owner_actor(scenario.project),
        idempotency_key="flag-delta",
    )
    db.session.commit()
    result = _correct(
        current_app,
        scenario,
        block_id=delta.id,
        action="exclude",
        key="exclude-delta",
    )
    _record, plan = _active(scenario.project)
    assert len(plan.blocks) == 3

    notes = _notes_by_body(scenario.project)
    assert "Printed in the margin." not in notes
    assert notes["Waiting is the point."]["occurrence_index"] == 0
    assert notes["Keep the motion."]["state"] == "active"
    flags = _review_records.list_flags(
        scenario.project,
        actor=_owner_actor(scenario.project),
        states=["open", "resolved", "dismissed"],
    )
    assert {item["body"] for item in flags["items"]} == {
        "Is it a gadget?",
        "Check the verb.",
    }
    assert (
        len(_block_workspace.build_block_glossary_payload(scenario.project)["entries"])
        == 1
    )

    carried = result["carried"]
    assert {
        (item["kind"], item["predecessor_id"]) for item in carried["not_carried"]
    } == {
        ("reader_note", scenario.block_note_id),
        ("flag", flag["id"]),
    }
    assert all(item["reason"] == "block-excluded" for item in carried["not_carried"])
    assert carried["not_carried_total"] == 2
    by_kind = {item["kind"]: item for item in carried["not_carried"]}
    assert by_kind["reader_note"]["block_order"] == 4
    assert by_kind["reader_note"]["excerpt"] == "Printed in the margin."
    assert by_kind["flag"]["block_order"] == 4
    assert by_kind["flag"]["excerpt"] == "Marginalia, not text."
    assert (by_kind["flag"]["flag_kind"], by_kind["flag"]["state"]) == (
        "source_defect",
        "open",
    )
    # Display context is read from identities, so a replay matches exactly.
    replay = _correct(
        current_app,
        scenario,
        block_id=delta.id,
        action="exclude",
        key="exclude-delta",
    )
    assert replay == result


def test_correction_receipt_records_carried_state_and_replays_identically():
    scenario = _populated(current_app, "CarryReceipt")
    result = _merge_alpha_beta(current_app, scenario)
    counts = result["carried"]["counts"]
    assert counts == {
        "targets": 3,
        "translator_notes": 1,
        "glossary_concepts": 3,
        "glossary_relocked": 1,
        "glossary_suggestions": 0,
        "reader_notes": 5,
        "flags": 2,
        "shared_glossary_binding": "rebound",
    }
    row = _models.TranslationSourcePlanCorrection.query.one()
    assert row.contract_version == "translation-source-plan-correction-v1"
    carried = row.change_json["carried"]
    assert {item["predecessor_concept_id"] for item in carried["glossary"]} >= {
        scenario.locked_concept_id,
        scenario.proposal_concept_id,
    }
    assert any(
        item["predecessor_flag_id"] == scenario.open_flag_id
        for item in carried["flags"]
    )

    replay = _merge_alpha_beta(current_app, scenario)
    assert replay == result
    assert (
        _models.TranslationGlossaryConcept.query.filter_by(
            source_plan_id=result["source_plan"]["id"]
        ).count()
        == 3
    )


def test_existing_receipts_without_carried_state_still_verify():
    scenario = _populated(current_app, "CarryLegacyReceipt")
    result = _merge_alpha_beta(current_app, scenario)
    row = _models.TranslationSourcePlanCorrection.query.one()
    change = dict(row.change_json)
    change.pop("carried")
    row.change_json = change
    row.record_receipt = _integrity.make_receipt(
        purpose="translator-source-plan-correction-receipt-v1",
        values=_corrections._receipt_values(row),
    )
    db.session.commit()

    replay = _merge_alpha_beta(current_app, scenario)
    assert replay["correction_id"] == result["correction_id"]
    assert "carried" not in replay

    row.change_json = {**change, "affected_block_count": 9}
    db.session.commit()
    with pytest.raises(
        SourcePlanCorrectionError, match="source-plan-correction-corrupt"
    ):
        _merge_alpha_beta(current_app, scenario)


def test_relocking_requires_the_authenticated_owner_and_rolls_back_atomically():
    scenario = _populated(current_app, "CarryAuthority")
    with pytest.raises(SourcePlanCorrectionError, match="glossary-approval-actor"):
        _correct(
            current_app,
            scenario,
            block_id=scenario.plan.blocks[0].id,
            action="merge_next",
            key="merge-anonymous",
            authenticated=False,
        )
    record, _plan_value = _active(scenario.project)
    assert record.id == scenario.record.id
    assert (
        _models.TranslationSourcePlan.query.filter_by(
            project_id=scenario.project.id
        ).count()
        == 1
    )
    assert _models.TranslationSourcePlanCorrection.query.count() == 0


def test_successive_corrections_keep_carrying():
    scenario = _populated(current_app, "CarryTwice")
    first = _merge_alpha_beta(current_app, scenario)
    record, plan = _active(scenario.project)
    _correct(
        current_app,
        scenario,
        block_id=plan.blocks[2].id,
        action="exclude",
        key="exclude-after-merge",
        record=record,
        version=first["source_plan"]["version"],
    )
    notes = _notes_by_body(scenario.project)
    assert notes["Waiting is the point."]["occurrence_index"] == 1
    assert "Printed in the margin." not in notes
    assert (
        len(_block_workspace.build_block_glossary_payload(scenario.project)["entries"])
        == 1
    )
    state = _shared.project_state(
        scenario.project.user_id, project_id=scenario.project.id
    )
    assert state["stale_source_plan"] is False


_SPLIT_HTML = (
    "<html><body>"
    "<p>The widget turns</p>"
    "<p>and then it waits.</p>"
    "<p>Gamma keeps going.</p>"
    "<p>Delta is marginal.</p>"
    "</body></html>"
)


def _translated(name: str, html: str, texts: dict[int, str]) -> tuple[Any, Any, Any]:
    """A synthetic project whose listed blocks carry an owner translation."""

    project = _project(name)
    plan, record = _plan(project, html)
    for index, text in texts.items():
        block = plan.blocks[index]
        _block_workspace.persist_manual_candidate(
            project,
            block.id,
            _candidate(plan, record, block, text),
            0,
            author_user_id=project.user_id,
        )
    db.session.commit()
    return project, plan, record


def _model_target(
    project: Any, plan: Any, record: Any, block: Any, text: str, note: dict[str, str]
) -> Any:
    candidate = _candidate(plan, record, block, text)
    revision = _target_persistence.persist_target_revision(
        record,
        candidate,
        target_language=project.target_lang,
        author_type="model",
        notes=[note],
    )
    span_set = _alignment_persistence.persist_target_span_set(
        record, revision, verified_plan=plan
    )
    alignment = _alignment_persistence.persist_alignment_revision(
        record, span_set, review_state="needs_review", verified_plan=plan
    )
    _target_persistence.activate_target_revision(
        record,
        block_id=block.id,
        revision_id=revision.id,
        alignment_revision_id=alignment.id,
        expected_version=0,
        verified_plan=plan,
    )
    db.session.commit()
    return revision


def _apply(app: Flask, project: Any, *, block_id: str, action: str, key: str) -> Any:
    pointer = _block_persistence.active_source_plan_pointer(project.id)
    owner = db.session.get(User, project.user_id)
    with app.test_request_context("/correct"):
        login_user(owner)
        try:
            return _corrections.correct_active_source_plan(
                project,
                block_id=block_id,
                action=action,
                expected_source_plan_id=pointer.source_plan_id,
                expected_active_version=pointer.version,
                idempotency_key=key,
                owner_user_id=project.user_id,
            )
        finally:
            logout_user()


def _active_target(record: Any, block_id: str) -> Any:
    return db.session.get(
        _models.TranslationTargetBlockActive,
        {"source_plan_id": record.id, "block_id": block_id},
    )


def _creating_receipt(record: Any) -> Any:
    return _models.TranslationSourcePlanCorrection.query.filter_by(
        successor_source_plan_id=record.id
    ).one()


def _revision_id(record: Any, block: Any) -> str:
    return str(_active_target(record, block.id).revision_id)


def test_merge_joins_the_targets_of_two_complete_sentences():
    project, plan, record = _translated("JoinTargets", _HTML, {})
    alpha, beta = plan.blocks[0], plan.blocks[1]
    left = _model_target(
        project,
        plan,
        record,
        alpha,
        "Alfa widżet obraca się.",
        {"anchor": "obraca", "body": "Turns, as a wheel does."},
    )
    right = _model_target(
        project,
        plan,
        record,
        beta,
        "Beta widżet czeka.",
        {"anchor": "czeka", "body": "Waits patiently."},
    )

    result = _apply(
        current_app, project, block_id=alpha.id, action="merge_next", key="join"
    )

    assert result["carried"]["merged_target"] == {"state": "joined", "reason": "joined"}
    successor_record, successor_plan = _active(project)
    merged = successor_plan.blocks[0]
    revision = db.session.get(
        _models.TranslationTargetBlockRevision,
        _revision_id(successor_record, merged),
    )
    candidate = _target_persistence.rehydrate_target_revision(
        revision, successor_record, verified_plan=successor_plan
    )
    assert _target_contract.target_text(candidate) == (
        "Alfa widżet obraca się. Beta widżet czeka."
    )
    assert revision.author_type == "system"
    notes = (
        _models.TranslationTargetBlockNote.query.filter_by(revision_id=revision.id)
        .order_by(_models.TranslationTargetBlockNote.order_index)
        .all()
    )
    assert [(row.anchor_text, row.body) for row in notes] == [
        ("obraca", "Turns, as a wheel does."),
        ("czeka", "Waits patiently."),
    ]
    mirrored = {
        note["body"]
        for note in _scholarly.list_reader_notes(project)
        if note["block_id"] == merged.id
    }
    assert mirrored == {"Turns, as a wheel does.", "Waits patiently."}
    joined = [
        item
        for item in _creating_receipt(successor_record).target_reuse_json
        if item["reason"] == "joined"
    ]
    assert joined == [
        {
            "reason": "joined",
            "predecessor_block_ids": [alpha.id, beta.id],
            "successor_block_id": merged.id,
            "predecessor_revision_ids": [left.id, right.id],
            "predecessor_revision_receipts": [
                left.revision_record_hash,
                right.revision_record_hash,
            ],
            "successor_revision_id": revision.id,
            "successor_revision_receipt": revision.revision_record_hash,
        }
    ]
    payload = _block_workspace.build_workspace_payload(project, offset=0, limit=10)
    assert "previous_translation" not in payload["blocks"][0]


def test_formatted_blocks_join_without_their_shared_wrapper():
    html = (
        "<html><body><p><em>Alpha turns.</em></p><p><em>Beta waits.</em></p>"
        "</body></html>"
    )
    project = _project("JoinFormatted")
    plan, record = _plan(project, html)
    for block, text in zip(
        plan.blocks, ("Alfa się obraca.", "Beta czeka."), strict=True
    ):
        opening, closing = block.protected_inline
        _block_workspace.persist_manual_candidate(
            project,
            block.id,
            _target_contract.TargetBlockCandidate(
                source_plan_id=record.id,
                source_plan_hash=plan.plan_hash,
                block_id=block.id,
                structural_fingerprint=_target_contract.structural_fingerprint(
                    plan, block
                ),
                parts=(
                    _target_contract.TargetTextPart(kind="token", token_id=opening.id),
                    _target_contract.TargetTextPart(kind="text", text=text),
                    _target_contract.TargetTextPart(kind="token", token_id=closing.id),
                ),
                lexical_attributes=(),
            ),
            0,
            author_user_id=project.user_id,
        )
    db.session.commit()

    result = _apply(
        current_app,
        project,
        block_id=plan.blocks[0].id,
        action="merge_next",
        key="join-formatted",
    )

    assert result["carried"]["merged_target"] == {"state": "joined", "reason": "joined"}
    successor_record, successor_plan = _active(project)
    merged = successor_plan.blocks[0]
    revision = db.session.get(
        _models.TranslationTargetBlockRevision,
        _revision_id(successor_record, merged),
    )
    candidate = _target_persistence.rehydrate_target_revision(
        revision, successor_record, verified_plan=successor_plan
    )
    assert [part.kind for part in candidate.parts] == ["text"]
    assert _target_contract.target_text(candidate) == "Alfa się obraca. Beta czeka."


def test_mid_sentence_merge_leaves_the_block_to_retranslate_with_earlier_text():
    project, plan, record = _translated(
        "MidSentence",
        _SPLIT_HTML,
        {0: "Widżet się obraca", 1: "i potem czeka.", 2: "Gamma idzie dalej."},
    )
    left, right = plan.blocks[0], plan.blocks[1]
    revisions = [_revision_id(record, left), _revision_id(record, right)]

    result = _apply(
        current_app, project, block_id=left.id, action="merge_next", key="mid"
    )

    assert result["carried"]["merged_target"] == {
        "state": "retranslate",
        "reason": "mid_sentence",
    }
    successor_record, successor_plan = _active(project)
    merged = successor_plan.blocks[0]
    assert _active_target(successor_record, merged.id) is None
    carried = _creating_receipt(successor_record).change_json["carried"]
    assert carried["previous_translation"] == {
        merged.id: [
            {
                "predecessor_block_id": left.id,
                "predecessor_target_revision_id": revisions[0],
            },
            {
                "predecessor_block_id": right.id,
                "predecessor_target_revision_id": revisions[1],
            },
        ]
    }
    expected = {
        "reason": "merged",
        "parts": [
            {
                "source_text": left.projection,
                "target_text": "Widżet się obraca",
                "truncated": False,
            },
            {
                "source_text": right.projection,
                "target_text": "i potem czeka.",
                "truncated": False,
            },
        ],
    }
    payload = _block_workspace.build_workspace_payload(project, offset=0, limit=10)
    assert payload["blocks"][0]["previous_translation"] == expected
    assert "previous_translation" not in payload["blocks"][1]
    fetched = _document_review.review_fetch(project, block_ids=[merged.id])
    assert fetched["items"][0]["previous_translation"] == expected


def test_previous_translations_verify_a_receipt_and_an_earlier_plan_once(
    monkeypatch: pytest.MonkeyPatch,
):
    project, plan, _record = _translated(
        "PreviousOnce",
        _SPLIT_HTML,
        {0: "Widżet się obraca", 1: "i potem czeka.", 2: "Gamma idzie dalej."},
    )
    _apply(
        current_app,
        project,
        block_id=plan.blocks[0].id,
        action="merge_next",
        key="once",
    )
    successor_record, successor_plan = _active(project)
    merged = successor_plan.blocks[0]

    def read() -> dict[str, Any]:
        return _corrections.previous_translations(
            project.id,
            successor_record.id,
            [merged.id],
            planner_version=successor_plan.planner_version,
        )

    first = read()
    assert [part["target_text"] for part in first[merged.id]["parts"]] == [
        "Widżet się obraca",
        "i potem czeka.",
    ]
    calls: list[str] = []
    for module, name in (
        (_corrections, "_verify_correction"),
        (_block_persistence, "_rehydrate"),
    ):
        original = getattr(module, name)

        def counted(
            *args: Any, _original: Any = original, _name: str = name, **kw: Any
        ):
            calls.append(_name)
            return _original(*args, **kw)

        monkeypatch.setattr(module, name, counted)
    assert read() == first
    assert calls == []

    # A row changed in place, receipt untouched, is not the one verified.
    receipt = _creating_receipt(successor_record)
    receipt.change_json = {**receipt.change_json, "affected_block_count": 9}
    db.session.commit()
    with pytest.raises(
        _block_contract.BlockContractError, match="source-plan-correction-corrupt"
    ):
        read()
    assert calls == ["_verify_correction"]


def test_a_receipt_changed_under_a_held_copy_is_verified_as_stored():
    project, plan, _record = _translated(
        "PreviousHeld",
        _SPLIT_HTML,
        {0: "Widżet się obraca", 1: "i potem czeka.", 2: "Gamma idzie dalej."},
    )
    _apply(
        current_app,
        project,
        block_id=plan.blocks[0].id,
        action="merge_next",
        key="held",
    )
    successor_record, successor_plan = _active(project)
    project_id, successor_id = str(project.id), str(successor_record.id)
    merged_id, planner = successor_plan.blocks[0].id, successor_plan.planner_version

    def read() -> dict[str, Any]:
        return _corrections.previous_translations(
            project_id, successor_id, [merged_id], planner_version=planner
        )

    # This session holds the receipt when another connection rewrites a
    # column its receipt binds.
    held = _creating_receipt(successor_record)
    assert held.idempotency_key == "held"
    remembered = _cache_keys_naming(successor_id)
    with db.engine.begin() as connection:
        connection.exec_driver_sql(
            "UPDATE translation_source_plan_correction "
            "SET idempotency_key = 'tampered' WHERE id = ?",
            (held.id,),
        )
    with pytest.raises(
        _block_contract.BlockContractError, match="source-plan-correction-corrupt"
    ):
        read()
    assert _cache_keys_naming(successor_id) == remembered
    db.session.remove()
    with pytest.raises(
        _block_contract.BlockContractError, match="source-plan-correction-corrupt"
    ):
        read()


def test_merge_with_an_untranslated_part_keeps_the_other_for_reference():
    project, plan, record = _translated(
        "PartUntranslated", _HTML, {0: "Alfa widżet obraca się."}
    )
    alpha = plan.blocks[0]
    revision_id = _revision_id(record, alpha)

    result = _apply(
        current_app, project, block_id=alpha.id, action="merge_next", key="part"
    )

    assert result["carried"]["merged_target"] == {
        "state": "retranslate",
        "reason": "part_untranslated",
    }
    successor_record, successor_plan = _active(project)
    merged = successor_plan.blocks[0]
    assert _active_target(successor_record, merged.id) is None
    assert _creating_receipt(successor_record).change_json["carried"][
        "previous_translation"
    ] == {
        merged.id: [
            {
                "predecessor_block_id": alpha.id,
                "predecessor_target_revision_id": revision_id,
            }
        ]
    }


def test_join_that_fails_validation_falls_back_to_retranslation(
    monkeypatch: pytest.MonkeyPatch,
):
    project, plan, record = _translated(
        "JoinInvalid", _HTML, {0: "Alfa widżet obraca się.", 1: "Beta widżet czeka."}
    )
    alpha, beta = plan.blocks[0], plan.blocks[1]
    revisions = [_revision_id(record, alpha), _revision_id(record, beta)]
    monkeypatch.setattr(
        _corrections,
        "validate_target_candidate",
        lambda *_args: SimpleNamespace(valid=False),
    )

    result = _apply(
        current_app, project, block_id=alpha.id, action="merge_next", key="invalid"
    )

    assert result["carried"]["merged_target"] == {
        "state": "retranslate",
        "reason": "validation_failed",
    }
    assert result["carried"]["counts"]["targets"] == 0
    successor_record, successor_plan = _active(project)
    merged = successor_plan.blocks[0]
    assert _active_target(successor_record, merged.id) is None
    assert [
        part["predecessor_target_revision_id"]
        for part in _creating_receipt(successor_record).change_json["carried"][
            "previous_translation"
        ][merged.id]
    ] == revisions


def test_previous_translation_follows_the_block_until_it_is_translated():
    project, plan, _record = _translated(
        "PreviousPropagates",
        _SPLIT_HTML,
        {0: "Widżet się obraca", 1: "i potem czeka."},
    )
    _apply(
        current_app, project, block_id=plan.blocks[0].id, action="merge_next", key="m1"
    )
    first_record, first_plan = _active(project)
    refs = _creating_receipt(first_record).change_json["carried"][
        "previous_translation"
    ][first_plan.blocks[0].id]

    _apply(
        current_app,
        project,
        block_id=first_plan.blocks[2].id,
        action="exclude",
        key="exclude-delta",
    )
    second_record, second_plan = _active(project)
    merged = second_plan.blocks[0]
    assert _creating_receipt(second_record).change_json["carried"][
        "previous_translation"
    ] == {merged.id: refs}
    payload = _block_workspace.build_workspace_payload(project, offset=0, limit=10)
    assert payload["blocks"][0]["previous_translation"]["reason"] == "merged"

    _block_workspace.persist_manual_candidate(
        project,
        merged.id,
        _candidate(second_plan, second_record, merged, "Widżet się obraca i czeka."),
        0,
        author_user_id=project.user_id,
    )
    db.session.commit()
    _apply(
        current_app,
        project,
        block_id=second_plan.blocks[1].id,
        action="exclude",
        key="exclude-gamma",
    )
    third_record, _third_plan = _active(project)
    assert (
        _creating_receipt(third_record).change_json["carried"]["previous_translation"]
        == {}
    )


def test_a_further_merge_keeps_the_earlier_translations_of_its_parts():
    project, plan, _record = _translated(
        "ChainedMerge",
        _SPLIT_HTML,
        {0: "Widżet się obraca", 1: "i potem czeka.", 2: "Gamma idzie dalej."},
    )
    _apply(
        current_app, project, block_id=plan.blocks[0].id, action="merge_next", key="m1"
    )
    first_record, first_plan = _active(project)
    earlier = _creating_receipt(first_record).change_json["carried"][
        "previous_translation"
    ][first_plan.blocks[0].id]
    gamma = first_plan.blocks[1]
    gamma_revision = _revision_id(first_record, gamma)

    result = _apply(
        current_app,
        project,
        block_id=first_plan.blocks[0].id,
        action="merge_next",
        key="m2",
    )

    assert result["carried"]["merged_target"] == {
        "state": "retranslate",
        "reason": "part_untranslated",
    }
    second_record, second_plan = _active(project)
    merged = second_plan.blocks[0]
    assert _creating_receipt(second_record).change_json["carried"][
        "previous_translation"
    ] == {
        merged.id: [
            *earlier,
            {
                "predecessor_block_id": gamma.id,
                "predecessor_target_revision_id": gamma_revision,
            },
        ]
    }
    payload = _block_workspace.build_workspace_payload(project, offset=0, limit=10)
    assert [
        part["target_text"]
        for part in payload["blocks"][0]["previous_translation"]["parts"]
    ] == ["Widżet się obraca", "i potem czeka.", "Gamma idzie dalej."]


def test_a_result_that_cannot_be_built_rolls_the_correction_back(
    monkeypatch: pytest.MonkeyPatch,
):
    project, plan, record = _translated(
        "ResultFails", _HTML, {0: "Alfa widżet obraca się."}
    )

    def unreadable(*_args: object, **_kwargs: object) -> dict[str, object]:
        raise KeyError("glossary")

    monkeypatch.setattr(_corrections, "_carried_summary", unreadable)

    with pytest.raises(
        _corrections.SourcePlanCorrectionError, match="source-plan-correction-failed"
    ):
        _apply(
            current_app,
            project,
            block_id=plan.blocks[0].id,
            action="merge_next",
            key="unreadable",
        )
    active_record, _active_plan = _active(project)
    assert active_record.id == record.id
    assert (
        _models.TranslationSourcePlanCorrection.query.filter_by(
            project_id=project.id
        ).count()
        == 0
    )


def test_pending_reviewer_suggestions_move_to_the_successor_plan():
    scenario = _populated(current_app, "CarrySuggestions")
    project = scenario.project
    owner_actor = _owner_actor(project)
    _grant, raw_grant = _scholarly.issue_share_grant(
        project, label="Reviewer", role="reviewer", actor=owner_actor
    )
    reviewer = _scholarly.resolve_share_grant(project, raw_grant)
    first = _scholarly.create_glossary_suggestion(
        project, "gadget", "gadżet", "Older word.", reviewer, "suggest-gadget"
    )
    second = _scholarly.create_glossary_suggestion(
        project, "turns", "obraca", None, reviewer, "suggest-turns"
    )
    rejected = _scholarly.create_glossary_suggestion(
        project, "waits", "czeka", None, reviewer, "suggest-waits"
    )
    with current_app.test_request_context("/suggestions"):
        login_user(scenario.owner)
        _scholarly.resolve_glossary_suggestion(
            project, rejected["id"], 1, "rejected", actor=owner_actor
        )
        logout_user()
    db.session.commit()

    result = _merge_alpha_beta(current_app, scenario)

    assert result["carried"]["counts"]["glossary_suggestions"] == 2
    record, _plan_value = _active(project)
    pending = _scholarly.list_glossary_suggestions(project)
    assert [(item["source_term"], item["version"]) for item in pending] == [
        ("gadget", 1),
        ("turns", 1),
    ]
    assert {item["id"] for item in pending}.isdisjoint({first["id"], second["id"]})
    assert [item["created_at"] for item in pending] == [
        first["created_at"],
        second["created_at"],
    ]
    rows = _models.TranslationGlossarySuggestion.query.filter_by(
        source_plan_id=record.id
    ).all()
    assert {row.proposer_kind for row in rows} == {"reviewer"}
    assert {row.share_grant_id for row in rows} == {reviewer.share_grant_id}
    receipt = _creating_receipt(record).change_json["carried"]["glossary_suggestions"]
    assert receipt == [
        {
            "predecessor_suggestion_id": first["id"],
            "successor_suggestion_id": pending[0]["id"],
        },
        {
            "predecessor_suggestion_id": second["id"],
            "successor_suggestion_id": pending[1]["id"],
        },
    ]
    everything = _scholarly.list_glossary_suggestions(project, include_resolved=True)
    assert {item["id"] for item in everything} == {
        pending[0]["id"],
        pending[1]["id"],
        rejected["id"],
    }

    with current_app.test_request_context("/suggestions"):
        login_user(scenario.owner)
        try:
            with pytest.raises(_scholarly.ScholarlyReviewError) as stale:
                _scholarly.resolve_glossary_suggestion(
                    project, first["id"], 1, "accepted", actor=owner_actor
                )
            assert stale.value.code == "glossary-suggestion-plan-superseded"
            accepted = _scholarly.resolve_glossary_suggestion(
                project, pending[0]["id"], 1, "accepted", actor=owner_actor
            )
        finally:
            logout_user()
    db.session.commit()
    assert accepted["state"] == "accepted"
    locked = _block_workspace.build_block_glossary_payload(project)["entries"]
    assert "gadget" in {entry["source_term"] for entry in locked}


def test_reanchored_notes_carry_display_context():
    scenario = _populated(current_app, "CarryReanchorContext")
    alpha = scenario.plan.blocks[0]
    _scholarly.create_reader_note(
        scenario.project,
        block_id=alpha.id,
        body="About obraca, a long remark " + "x" * 300,
        actor=_owner_actor(scenario.project),
        anchor={"kind": "target", "anchor_text": "obraca", "occurrence_index": 0},
    )
    db.session.commit()
    result = _merge_alpha_beta(current_app, scenario)
    _record, plan = _active(scenario.project)

    moved = result["carried"]["reanchored_reader_notes"]
    assert len(moved) == 1
    assert moved[0]["block_id"] == plan.blocks[0].id
    assert moved[0]["block_order"] == 1
    assert len(moved[0]["excerpt"]) == 160
    assert moved[0]["excerpt"].startswith("About obraca, a long remark x")
    assert moved[0]["excerpt"].endswith("…")


def test_a_trailing_note_reference_does_not_hide_the_sentence_end():
    project = _project("NoteReferenceEnd")
    plan, _record = _plan(
        project,
        "<html><body>"
        '<p>Alpha turns.<a role="doc-noteref" href="#n1">1</a></p>'
        '<p>Beta waits <a role="doc-noteref" href="#n2">2</a></p>'
        "</body></html>",
    )
    first, second = plan.blocks[0], plan.blocks[1]

    assert first.projection.endswith("turns.1")
    assert _corrections.block_ends_sentence(first)
    assert not _corrections.block_ends_sentence(second)


def test_a_japanese_join_adds_no_space():
    project = _project("JoinJapanese")
    project.target_lang = "ja"
    db.session.commit()
    plan, record = _plan(project, _HTML)
    for index, text in ((0, "アルファが回る。"), (1, "ベータが待つ。")):
        block = plan.blocks[index]
        _block_workspace.persist_manual_candidate(
            project,
            block.id,
            _candidate(plan, record, block, text),
            0,
            author_user_id=project.user_id,
        )
    db.session.commit()

    result = _apply(
        current_app,
        project,
        block_id=plan.blocks[0].id,
        action="merge_next",
        key="join-ja",
    )

    assert result["carried"]["merged_target"] == {"state": "joined", "reason": "joined"}
    successor_record, successor_plan = _active(project)
    merged = successor_plan.blocks[0]
    revision = db.session.get(
        _models.TranslationTargetBlockRevision,
        _revision_id(successor_record, merged),
    )
    assert revision.target_language == "ja"
    candidate = _target_persistence.rehydrate_target_revision(
        revision, successor_record, verified_plan=successor_plan
    )
    assert _target_contract.target_text(candidate) == "アルファが回る。ベータが待つ。"


def test_sentence_end_detection():
    ends = _corrections.ends_sentence
    assert ends("It turns.")
    assert ends("“It turns!”  ")
    assert ends("Il dit « oui. »")
    assert ends("回る。」")
    assert ends("(Really?)")
    assert ends("Er sagte: „Ja.“")
    assert ends("Han sagde: »Ja.«")
    assert ends("هل تعرف؟\u200f")
    assert ends("It turns.\u200b")
    assert ends("回る\uff0e")
    assert ends("འདི་ཡིན།")
    assert ends("ပြီးပြီ။")
    assert not ends("It turns")
    assert not ends("It turns,")
    assert not ends("")


_DUPLICATE_HTML = (
    "<html><body><p>Same words.</p><p>Same words.</p><p>Other words.</p></body></html>"
)


def test_block_map_rejects_a_swap_of_identical_blocks():
    project = _project("SwapDuplicates")
    plan, record = _plan(project, _DUPLICATE_HTML)
    first, second, third = plan.blocks
    swapped = {first.id: second.id, second.id: first.id, third.id: third.id}
    with pytest.raises(
        _block_contract.BlockContractError, match="plan-carry-block-map"
    ):
        _carry.build_plan_carry_map(
            plan,
            plan,
            swapped,
            predecessor_plan_id=record.id,
            successor_plan_id="successor",
        )
    kept = _carry.build_plan_carry_map(
        plan,
        plan,
        {block.id: block.id for block in plan.blocks},
        predecessor_plan_id=record.id,
        successor_plan_id="successor",
    )
    assert all(moved.whole for moved in kept.blocks.values())


def test_block_map_accepts_a_declared_move():
    project = _project("DeclaredMove")
    plan, record = _plan(project, _DUPLICATE_HTML)
    first, second, third = plan.blocks
    carry = _carry.build_plan_carry_map(
        plan,
        plan,
        {first.id: second.id, second.id: first.id, third.id: third.id},
        predecessor_plan_id=record.id,
        successor_plan_id="successor",
        moved_block_ids=frozenset({first.id}),
    )
    assert carry.blocks[first.id].successor_block_id == second.id


def test_block_map_rejects_a_declared_move_into_a_merged_block():
    project = _project("MovedMerge")
    plan, record = _plan(project, _HTML)
    result = _plan_corrections.build_successor_plan(
        plan, block_id=plan.blocks[0].id, action="merge_next"
    )
    with pytest.raises(
        _block_contract.BlockContractError, match="plan-carry-block-map"
    ):
        _carry.build_plan_carry_map(
            plan,
            result.plan,
            result.block_map,
            predecessor_plan_id=record.id,
            successor_plan_id="successor",
            moved_block_ids=frozenset({plan.blocks[0].id}),
        )


def test_every_plan_scoped_table_is_classified():
    scoped = {
        table.name
        for table in db.metadata.sorted_tables
        if table.name.startswith("translation_")
        and {"source_plan_id", "predecessor_source_plan_id"} & set(table.columns.keys())
    }
    policy = _carry.PLAN_SCOPED_TABLE_POLICY
    assert scoped <= set(policy), sorted(scoped - set(policy))
    assert set(policy) <= scoped, sorted(set(policy) - scoped)
    assert {item.disposition for item in policy.values()} <= {
        "carry",
        "leave",
        "re-derive",
    }
    assert all(item.reason for item in policy.values())


def _record_prefetched(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """The predecessor state each carry was handed: ``None`` means locked reads."""

    handed: list[Any] = []
    original = _corrections._carry_plan_state

    def recording(*args: Any, **kwargs: Any) -> Any:
        handed.append(kwargs.get("prefetched"))
        return original(*args, **kwargs)

    monkeypatch.setattr(_corrections, "_carry_plan_state", recording)
    return handed


def _flag_states(project: Any) -> dict[str, str]:
    listing = _review_records.list_flags(
        project,
        actor=_owner_actor(project),
        states=["open", "resolved", "dismissed"],
    )
    return {item["body"]: item["state"] for item in listing["items"]}


def test_correction_reads_the_predecessor_before_taking_the_writer(
    monkeypatch: pytest.MonkeyPatch,
):
    scenario = _populated(current_app, "SnapshotQuiet")
    handed = _record_prefetched(monkeypatch)
    writes: list[str] = []
    original = _corrections._load_predecessor_state

    def watched(*args: Any, **kwargs: Any) -> Any:
        def on_execute(*event_args: Any) -> None:
            statement = str(event_args[2]).lstrip().upper()
            if statement.startswith(("INSERT", "UPDATE", "DELETE")):
                writes.append(statement)

        event.listen(db.engine, "before_cursor_execute", on_execute)
        try:
            return original(*args, **kwargs)
        finally:
            event.remove(db.engine, "before_cursor_execute", on_execute)

    monkeypatch.setattr(_corrections, "_load_predecessor_state", watched)
    result = _merge_alpha_beta(current_app, scenario)

    assert writes == []
    [state] = handed
    assert state is not None
    assert None not in (state.targets, state.glossary, state.reader_notes, state.flags)
    assert result["carried"]["counts"]["flags"] == 2


def test_a_commit_during_the_early_reads_sends_the_correction_through_the_lock(
    monkeypatch: pytest.MonkeyPatch,
):
    scenario = _populated(current_app, "SnapshotCommit")
    handed = _record_prefetched(monkeypatch)
    app = current_app._get_current_object()  # type: ignore[attr-defined]
    project_id, gamma_id = scenario.project.id, scenario.plan.blocks[2].id
    open_flag_id = scenario.open_flag_id
    failures: list[BaseException] = []
    original = _corrections._load_predecessor_state

    def reads_then_review_writes(*args: Any, **kwargs: Any) -> Any:
        state = original(*args, **kwargs)
        # The snapshot holds the open flag as open and no third flag.
        assert state.flags is not None and len(state.flags.histories) == 2

        def review_writes() -> None:
            try:
                with app.app_context():
                    project = db.session.get(_models.TranslationProject, project_id)
                    actor = _owner_actor(project)
                    _review_records.create_flag(
                        project,
                        block_id=gamma_id,
                        kind="revisit",
                        body="Opened meanwhile.",
                        actor=actor,
                        idempotency_key="flag-meanwhile",
                    )
                    _review_records.transition_flag(
                        project,
                        flag_id=open_flag_id,
                        action="resolve",
                        expected_sequence=1,
                        actor=actor,
                        idempotency_key="flag-resolved-meanwhile",
                        note="Settled meanwhile.",
                    )
                    db.session.commit()
            except BaseException as exc:  # surfaced below
                failures.append(exc)

        writer = threading.Thread(target=review_writes)
        writer.start()
        writer.join()
        return state

    monkeypatch.setattr(
        _corrections, "_load_predecessor_state", reads_then_review_writes
    )
    result = _merge_alpha_beta(current_app, scenario)

    assert failures == []
    # Both writes committed after the snapshot began, so the upgrade was
    # refused and the carry read again under the lock: the new flag is not
    # lost and the resolved flag is not copied from the stale snapshot.
    assert handed == [None]
    assert result["carried"]["counts"]["flags"] == 3
    assert _flag_states(scenario.project) == {
        "Is it a gadget?": "resolved",
        "Check the verb.": "resolved",
        "Opened meanwhile.": "open",
    }


def test_a_writer_holding_the_lock_sends_the_correction_through_the_lock(
    monkeypatch: pytest.MonkeyPatch,
):
    scenario = _populated(current_app, "SnapshotBusy")
    handed = _record_prefetched(monkeypatch)
    engine = db.engine
    holding = threading.Event()
    original = _corrections._load_predecessor_state

    def hold_writer() -> None:
        with engine.connect() as connection:
            connection.exec_driver_sql("BEGIN IMMEDIATE")
            holding.set()
            time.sleep(0.5)
            connection.rollback()

    holder = threading.Thread(target=hold_writer)

    def reads_then_writer_holds(*args: Any, **kwargs: Any) -> Any:
        state = original(*args, **kwargs)
        holder.start()
        assert holding.wait(5)
        return state

    monkeypatch.setattr(
        _corrections, "_load_predecessor_state", reads_then_writer_holds
    )
    result = _merge_alpha_beta(current_app, scenario)
    holder.join()

    # A reader cannot wait for a writer, so the upgrade was refused at once;
    # the locked path then waited for the writer to finish, as it always has.
    assert handed == [None]
    assert result["carried"]["counts"]["flags"] == 2
    assert _flag_states(scenario.project) == {
        "Is it a gadget?": "open",
        "Check the verb.": "resolved",
    }


def _set_journal(mode: str) -> None:
    db.session.remove()
    db.engine.dispose()
    with db.engine.connect() as connection:
        assert (
            connection.exec_driver_sql(f"PRAGMA journal_mode={mode}").scalar() == mode
        )


def _carried_summary(project: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {
        "counts": result["carried"]["counts"],
        "merged_target": result["carried"].get("merged_target"),
        "flags": _flag_states(project),
        "notes": {
            body: (note["state"], note["anchor_kind"], note["anchor_text"])
            for body, note in _notes_by_body(project).items()
        },
        "glossary": [
            (entry["source_term"], entry["target_term"])
            for entry in _block_workspace.build_block_glossary_payload(project)[
                "entries"
            ]
        ],
    }


def test_outside_wal_the_correction_reads_under_the_lock_with_the_same_result(
    monkeypatch: pytest.MonkeyPatch,
):
    handed = _record_prefetched(monkeypatch)
    in_wal = _populated(current_app, "JournalWal")
    wal_summary = _carried_summary(
        in_wal.project, _merge_alpha_beta(current_app, in_wal)
    )

    _set_journal("delete")
    rollback = _populated(current_app, "JournalDelete")
    rollback_summary = _carried_summary(
        rollback.project, _merge_alpha_beta(current_app, rollback)
    )

    assert handed[0] is not None
    assert handed[1] is None
    assert rollback_summary == wal_summary
    assert wal_summary["counts"]["flags"] == 2


def _row_counts() -> dict[str, int]:
    with db.engine.connect() as connection:
        return {
            table.name: connection.exec_driver_sql(
                f'SELECT COUNT(*) FROM "{table.name}"'
            ).scalar_one()
            for table in db.metadata.sorted_tables
        }


def _cache_keys_naming(value: str) -> list[str]:
    caches = (
        _corrections._previous_refs_cache.keys(),
        import_module(f"{_TRANSLATOR}.qa_diagnostics")._QA_BLOCK_CACHE,
    )
    return [repr(key) for cache in caches for key in cache if value in repr(key)]


def test_a_failure_mid_carry_on_the_snapshot_path_leaves_nothing_behind(
    monkeypatch: pytest.MonkeyPatch,
):
    scenario = _populated(current_app, "SnapshotFailure")
    handed = _record_prefetched(monkeypatch)
    persisted: list[str] = []
    persist = _corrections.persist_source_plan

    def recording_persist(*args: Any, **kwargs: Any) -> Any:
        record, created = persist(*args, **kwargs)
        persisted.append(str(record.id))
        return record, created

    def failing_reader_notes(*_args: Any, **_kwargs: Any) -> Any:
        # Targets, translator notes and the glossary are flushed by now.
        raise _scholarly.ScholarlyReviewError("injected-carry-failure")

    monkeypatch.setattr(_corrections, "persist_source_plan", recording_persist)
    monkeypatch.setattr(_corrections, "carry_reader_notes", failing_reader_notes)
    before = _row_counts()
    with pytest.raises(SourcePlanCorrectionError, match="injected-carry-failure"):
        _merge_alpha_beta(current_app, scenario)

    assert handed[0] is not None
    assert _row_counts() == before
    [successor_id] = persisted
    assert db.session.get(_models.TranslationSourcePlan, successor_id) is None
    assert _cache_keys_naming(successor_id) == []
    pointer = _block_persistence.active_source_plan_pointer(scenario.project.id)
    assert (pointer.source_plan_id, pointer.version) == (scenario.record.id, 1)

    # The same request then succeeds and carries everything.
    monkeypatch.undo()
    handed = _record_prefetched(monkeypatch)
    result = _merge_alpha_beta(current_app, scenario)
    assert handed[0] is not None
    assert result["carried"]["counts"]["flags"] == 2
    assert _cache_keys_naming(successor_id) == []


@pytest.mark.parametrize(
    ("code", "falls_back"),
    [(sqlite3.SQLITE_BUSY_RECOVERY, True), (sqlite3.SQLITE_IOERR, False)],
)
def test_only_a_busy_upgrade_falls_back(
    monkeypatch: pytest.MonkeyPatch, code: int, falls_back: bool
):
    scenario = _populated(current_app, f"Upgrade{code}")
    handed = _record_prefetched(monkeypatch)
    lock = _corrections.require_active_source_plan
    calls: list[bool] = []

    def refusing_once(*args: Any, **kwargs: Any) -> Any:
        calls.append(bool(kwargs.get("lock")))
        if kwargs.get("lock") and calls.count(True) == 1:
            refused = sqlite3.OperationalError("refused")
            refused.sqlite_errorcode = code
            raise OperationalError("UPDATE", {}, refused)
        return lock(*args, **kwargs)

    monkeypatch.setattr(_corrections, "require_active_source_plan", refusing_once)
    if falls_back:
        result = _merge_alpha_beta(current_app, scenario)
        assert handed == [None]
        assert result["carried"]["counts"]["flags"] == 2
    else:
        with pytest.raises(
            SourcePlanCorrectionError, match="source-plan-correction-failed"
        ):
            _merge_alpha_beta(current_app, scenario)
        assert handed == []
        pointer = _block_persistence.active_source_plan_pointer(scenario.project.id)
        assert (pointer.source_plan_id, pointer.version) == (scenario.record.id, 1)
    assert calls.count(True) == (2 if falls_back else 1)
