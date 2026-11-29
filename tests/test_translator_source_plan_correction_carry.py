"""Per-block state that an owner merge or exclusion carries to the successor plan.

Every project here is synthetic and lives in the temporary root of the shared
workspace fixture. A correction builds a successor plan over the same attested
snapshot; these tests pin what the active project still shows afterwards.
"""

from __future__ import annotations

from dataclasses import dataclass
from importlib import import_module
from typing import Any

import pytest
from flask import Flask, current_app
from flask_login import login_user, logout_user
from test_translator_block_workspace_api import _candidate, _plan, _project
from test_translator_block_workspace_api import app as fixture_app  # noqa: F401

from iarf_assistant.extensions import db
from iarf_assistant.models import User

_TRANSLATOR = "iarf_assistant.addons.translator"
_alignment_persistence = import_module(f"{_TRANSLATOR}.alignment_persistence")
_block_persistence = import_module(f"{_TRANSLATOR}.block_persistence")
_block_workspace = import_module(f"{_TRANSLATOR}.block_workspace_api")
_carry = import_module(f"{_TRANSLATOR}.source_plan_carry")
_corrections = import_module(f"{_TRANSLATOR}.source_plan_correction_persistence")
_integrity = import_module(f"{_TRANSLATOR}.integrity_receipts")
_models = import_module(f"{_TRANSLATOR}.models")
_review_records = import_module(f"{_TRANSLATOR}.review_records")
_scholarly = import_module(f"{_TRANSLATOR}.scholarly_review")
_shared = import_module(f"{_TRANSLATOR}.shared_glossary")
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


def test_correction_receipt_records_carried_state_and_replays_identically():
    scenario = _populated(current_app, "CarryReceipt")
    result = _merge_alpha_beta(current_app, scenario)
    counts = result["carried"]["counts"]
    assert counts == {
        "targets": 2,
        "translator_notes": 1,
        "glossary_concepts": 3,
        "glossary_relocked": 1,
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
