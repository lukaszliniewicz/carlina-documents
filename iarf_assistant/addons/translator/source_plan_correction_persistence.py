"""Transactional active-plan corrections for the semantic block workspace."""

from __future__ import annotations

import hashlib
import html
import logging
import sqlite3
import threading
import unicodedata
import uuid
from collections import OrderedDict
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any, cast

from sqlalchemy import select, type_coerce, update
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import joinedload, selectinload
from sqlalchemy.types import NullType

from carlina.core.utc import utc_iso, utc_now_db

from ...extensions import db
from .alignment_persistence import (
    build_alignment_revision,
    build_target_span_set,
    rehydrate_alignment_revision,
)
from .block_contract import (
    CORRECTED_BLOCK_PLANNER_VERSION,
    BlockContractError,
    TranslationBlock,
    canonical_json,
    sha256_text,
)
from .block_contract import TranslationSourcePlan as TranslationSourcePlanValue
from .block_notes import ANNOTATION_PROFILE_STUDY, BlockNoteCandidate
from .block_persistence import (
    ensure_database_transaction,
    note_export_problem,
    note_text_left_out,
    persist_source_plan,
    rehydrate_source_plan,
    require_active_source_plan,
    verify_source_plan_identity,
)
from .integrity_receipts import make_receipt, verify_receipt
from .models import (
    TranslationAlignmentRevision,
    TranslationSourcePlanActive,
    TranslationSourcePlanCorrection,
    TranslationTargetAlignmentActive,
    TranslationTargetBlockActive,
    TranslationTargetBlockNote,
    TranslationTargetBlockRevision,
    TranslationTargetSpanSet,
)
from .models import TranslationBlock as TranslationBlockRecord
from .models import TranslationSourcePlan as TranslationSourcePlanRecord
from .operations import (
    canonical_request_fingerprint,
    find_active_operation,
    reconcile_expired_active_operation,
)
from .rehydration_cache import TranslationRehydrationCache
from .review_records import (
    LoadedFlagHistories,
    carry_flags,
    flag_summaries,
    load_flag_histories,
)
from .scholarly_review import (
    LoadedReaderNotes,
    ScholarlyReviewError,
    carry_glossary_suggestions,
    carry_reader_notes,
    load_reader_notes,
    reader_note_summaries,
)
from .shared_glossary import SharedGlossaryError, carry_binding
from .source_indexes import plan_block, shared_source_indexes
from .source_plan_carry import (
    CARRY_RECEIPT_CONTRACT,
    PlanCarryMap,
    build_plan_carry_map,
)
from .source_plan_corrections import (
    CORRECTION_MESSAGES,
    CORRECTION_SETTINGS_CONTRACT,
    MERGE_BOUNDARY_TEXT,
    SUPPORTED_CORRECTION_ACTIONS,
    CorrectionPlanResult,
    build_successor_plan,
)
from .target_contract import (
    TargetBlockCandidate,
    TargetTextPart,
    literal_reference_slots,
    structural_fingerprint,
    target_text,
)
from .target_persistence import (
    activate_initial_target_revisions,
    build_target_revision,
    rehydrate_target_block_notes,
    rehydrate_target_revision,
    verify_active_pair,
)
from .target_validation import validate_target_candidate
from .text_left_out import text_left_out
from .working_glossary import LoadedGlossary, carry_glossary, load_glossary
from .trial_render import ExportProblem, block_problem, export_problem

CORRECTION_RECEIPT_CONTRACT = "translation-source-plan-correction-v1"
_CORRECTION_RECEIPT_PURPOSE = "translator-source-plan-correction-receipt-v1"


class SourcePlanCorrectionError(RuntimeError):
    """A bounded correction failure safe for an API error code."""

    def __init__(self, code: str, reason: str | None = None):
        self.code = code
        self.message = " ".join(
            part for part in (CORRECTION_MESSAGES.get(code), reason) if part
        )
        super().__init__(code)


def _require_exportable(
    predecessor: TranslationSourcePlanValue, result: CorrectionPlanResult
) -> ExportProblem | None:
    """Refuse a correction that would stop the export of the whole document.

    A document that could not be exported before may still be corrected: that
    can be the way to repair it. The problem that remains is returned.
    """

    with shared_source_indexes(predecessor, result.plan):
        merged = plan_block(result.plan, result.result_block_id)
        problem = block_problem(result.plan, merged) if merged is not None else None
        if problem is None:
            problem = export_problem(result.plan)
            if problem is None or export_problem(predecessor) is not None:
                return problem
    raise SourcePlanCorrectionError("correction-unexportable", problem.message)


def _block_semantic_identity(block: TranslationBlock) -> str:
    """Compare a rekeyed block without treating new plan identities as content."""

    return sha256_text(
        canonical_json(
            {
                "role": block.role,
                "locator": block.locator,
                "source_start": block.source_start,
                "source_end": block.source_end,
                "projection": block.projection,
                "projection_hash": block.projection_hash,
                "slots": [slot.to_dict() for slot in block.slots],
                "tokens": [token.to_dict() for token in block.protected_inline],
                "wire": [part.to_dict() for part in block.wire],
                "anchors": [
                    {
                        "order": anchor.order,
                        "start": anchor.start,
                        "end": anchor.end,
                        "source_hash": anchor.source_hash,
                        "splitter_profile": anchor.splitter_profile,
                        "splitter_version": anchor.splitter_version,
                    }
                    for anchor in block.anchors
                ],
            }
        )
    )


def _receipt_values(row: TranslationSourcePlanCorrection) -> dict[str, object]:
    return {
        "contract_version": row.contract_version,
        "id": row.id,
        "project_id": row.project_id,
        "owner_user_id": row.owner_user_id,
        "predecessor_source_plan_id": row.predecessor_source_plan_id,
        "successor_source_plan_id": row.successor_source_plan_id,
        "active_version": row.active_version,
        "action": row.action,
        "idempotency_key": row.idempotency_key,
        "request_fingerprint": row.request_fingerprint,
        "change": row.change_json,
        "target_reuse": row.target_reuse_json,
        "created_at": utc_iso(row.created_at, timespec="microseconds"),
    }


def _verify_correction(row: TranslationSourcePlanCorrection) -> None:
    if (
        row.contract_version != CORRECTION_RECEIPT_CONTRACT
        or row.action not in SUPPORTED_CORRECTION_ACTIONS
        or not isinstance(row.change_json, Mapping)
        or not isinstance(row.target_reuse_json, list)
    ):
        raise BlockContractError("source-plan-correction-corrupt")
    verify_receipt(
        stored=row.record_receipt,
        purpose=_CORRECTION_RECEIPT_PURPOSE,
        values=_receipt_values(row),
        code="source-plan-correction-corrupt",
    )


_EXCERPT_CHARS = 160
_NOT_CARRIED_LIMIT = 50


def _excerpt(text: str) -> str:
    plain = " ".join(text.split())
    if len(plain) <= _EXCERPT_CHARS:
        return plain
    return plain[: _EXCERPT_CHARS - 1].rstrip() + "\u2026"


def _block_orders(block_ids: set[str]) -> dict[str, int]:
    if not block_ids:
        return {}
    return {
        row.id: row.order_index
        for row in TranslationBlockRecord.query.filter(
            TranslationBlockRecord.id.in_(sorted(block_ids))
        ).all()
    }


def _safe_result(
    row: TranslationSourcePlanCorrection, project: Any
) -> dict[str, object]:
    _verify_correction(row)
    change = cast(Mapping[str, object], row.change_json)
    return {
        "contract": CORRECTION_RECEIPT_CONTRACT,
        "correction_id": row.id,
        "action": row.action,
        "source_plan": {
            "id": row.successor_source_plan_id,
            "version": row.active_version,
        },
        "affected_block_count": int(change.get("affected_block_count", 0)),
        "reused_target_count": len(cast(list[object], row.target_reuse_json)),
        **_carried_summary(
            change,
            len(cast(list[object], row.target_reuse_json)),
            project=project,
            predecessor_plan_id=row.predecessor_source_plan_id,
        ),
    }


def _carried_summary(
    change: Mapping[str, object],
    targets: int,
    *,
    project: Any,
    predecessor_plan_id: str,
) -> dict[str, object]:
    """Counts, losses and display context for the caller.

    The receipt keeps identities only; block order, excerpts and flag
    states are read from those identities here, so an idempotent replay
    returns the same records with their current text and state. Receipts
    written before per-block state was carried have no ``carried`` entry, and
    their replay result has none either.
    """

    carried = change.get("carried")
    if not isinstance(carried, Mapping):
        return {}
    material = cast(Mapping[str, Any], carried)
    glossary = cast(list[Mapping[str, Any]], material["glossary"])
    reader_notes = cast(list[Mapping[str, Any]], material["reader_notes"])
    not_carried = cast(list[Mapping[str, Any]], material["not_carried"])
    shown = not_carried[:_NOT_CARRIED_LIMIT]
    reanchored = [item for item in reader_notes if item["anchor"] == "block"]
    note_summaries = reader_note_summaries(
        [
            *(str(item["predecessor_id"]) for item in shown if item["kind"] == "reader_note"),
            *(str(item["successor_note_id"]) for item in reanchored),
        ]
    )
    flag_ids = [str(item["predecessor_id"]) for item in shown if item["kind"] == "flag"]
    flags = (
        flag_summaries(project, predecessor_plan_id, flag_ids) if flag_ids else {}
    )
    blocks = {
        str(summary["block_id"])
        for summary in [*note_summaries.values(), *flags.values()]
    }
    orders = _block_orders(blocks)

    def lost(item: Mapping[str, Any]) -> dict[str, object]:
        summary = (
            flags.get(str(item["predecessor_id"]))
            if item["kind"] == "flag"
            else note_summaries.get(str(item["predecessor_id"]))
        )
        result: dict[str, object] = dict(item)
        if summary is None:
            return result
        result["block_order"] = orders.get(summary["block_id"])
        result["excerpt"] = _excerpt(summary["body"])
        if item["kind"] == "flag":
            result["flag_kind"] = summary["kind"]
            result["state"] = summary["state"]
        return result

    def moved(item: Mapping[str, Any]) -> dict[str, object]:
        result: dict[str, object] = {
            "predecessor_note_id": item["predecessor_note_id"],
            "successor_note_id": item["successor_note_id"],
        }
        summary = note_summaries.get(str(item["successor_note_id"]))
        if summary is not None:
            result["block_id"] = summary["block_id"]
            result["block_order"] = orders.get(summary["block_id"])
            result["excerpt"] = _excerpt(summary["body"])
        return result

    summary: dict[str, object] = {
        "counts": {
            "targets": targets,
            "translator_notes": len(material["translator_notes"]),
            "glossary_concepts": len(glossary),
            "glossary_relocked": sum(1 for item in glossary if item["relocked"]),
            "glossary_suggestions": len(material.get("glossary_suggestions", [])),
            "reader_notes": len(reader_notes),
            "flags": len(material["flags"]),
            "shared_glossary_binding": material["shared_glossary_binding"],
        },
        "reanchored_reader_notes": [moved(item) for item in reanchored],
        "not_carried": [lost(item) for item in shown],
        "not_carried_total": len(not_carried),
    }
    merged_target = material.get("merged_target")
    if isinstance(merged_target, Mapping):
        summary["merged_target"] = dict(cast(Mapping[str, object], merged_target))
    return {"carried": summary}


def _existing_correction(
    *, project_id: str, idempotency_key: str, request_fingerprint: str
) -> TranslationSourcePlanCorrection | None:
    row = TranslationSourcePlanCorrection.query.filter_by(
        project_id=project_id,
        idempotency_key=idempotency_key,
    ).one_or_none()
    if row is None:
        return None
    _verify_correction(row)
    if row.request_fingerprint != request_fingerprint:
        raise SourcePlanCorrectionError("source-plan-correction-idempotency-conflict")
    return row


_SENTENCE_FINAL = frozenset(".!?…‼⁇⁈⁉‽。！？｡．︒﹒﹖﹗։؟۔।॥።፧፨།༎။")
_CLOSING_MARKS = frozenset("'\"’”»」』）")
# Closing brackets and quotes, including the initial-quote characters that
# German, Czech and Danish use to close ("“", "‘", "«"), and invisible format
# characters such as a right-to-left mark or a zero-width space.
_CLOSING_CATEGORIES = frozenset({"Pe", "Pf", "Pi", "Cf"})
# Note references and printed page labels follow the sentence they mark.
_TRAILING_REFERENCE_POLICIES = frozenset({"note-reference", "printed-locator"})
# Chinese and Japanese run sentences together without a space.
_UNSPACED_TARGET_LANGUAGES = frozenset({"ja", "zh", "yue"})
PREVIOUS_TRANSLATION_FIELD_CHARS = 4_000


def ends_sentence(text: str) -> bool:
    """Whether ``text`` ends a sentence once closing quotes and brackets go."""

    end = len(text)
    while end and (
        text[end - 1].isspace()
        or text[end - 1] in _CLOSING_MARKS
        or unicodedata.category(text[end - 1]) in _CLOSING_CATEGORIES
    ):
        end -= 1
    return end > 0 and text[end - 1] in _SENTENCE_FINAL


def block_ends_sentence(block: TranslationBlock) -> bool:
    """``ends_sentence`` for a block, past trailing note references."""

    end = len(block.projection)
    for slot in sorted(
        block.slots, key=lambda item: item.projection_end or 0, reverse=True
    ):
        if (
            slot.policy_code not in _TRAILING_REFERENCE_POLICIES
            or slot.projection_start is None
            or slot.projection_end is None
        ):
            continue
        if slot.projection_end < len(block.projection[:end].rstrip()):
            break
        end = min(end, slot.projection_start)
    return ends_sentence(block.projection[:end])


def _join_boundary(target_language: str | None) -> str:
    primary = (target_language or "").replace("_", "-").split("-")[0].casefold()
    return "" if primary in _UNSPACED_TARGET_LANGUAGES else MERGE_BOUNDARY_TEXT


@dataclass(frozen=True, slots=True)
class MergedTarget:
    """What became of the targets of the blocks one merge joined."""

    successor_block_id: str
    state: str
    reason: str
    previous: tuple[dict[str, str], ...]


@dataclass(frozen=True, slots=True)
class CarriedTargets:
    """Targets carried to a successor plan and the identities they took."""

    reuse: list[dict[str, object]]
    revisions: dict[str, str]
    translator_notes: dict[str, str]
    # Predecessor revision ID to the verified (pointer, revision, candidate)
    # its carried copy was activated with, for callers that anchor to it.
    contexts: dict[
        str,
        tuple[
            TranslationTargetBlockActive,
            TranslationTargetBlockRevision,
            TargetBlockCandidate,
        ],
    ]
    merged: tuple[MergedTarget, ...]
    translated_block_ids: frozenset[str]


@dataclass(frozen=True, slots=True)
class _VerifiedTarget:
    revision: TranslationTargetBlockRevision
    candidate: TargetBlockCandidate
    note_rows: tuple[TranslationTargetBlockNote, ...]
    notes: tuple[Any, ...]


@dataclass(frozen=True, slots=True)
class _CarriedTarget:
    predecessors: tuple[tuple[str, _VerifiedTarget], ...]
    successor_block_id: str
    candidate: TargetBlockCandidate
    reason: str


def _joined_candidate(
    successor_record: TranslationSourcePlanRecord,
    successor: TranslationSourcePlanValue,
    block: TranslationBlock,
    left: TargetBlockCandidate,
    right: TargetBlockCandidate,
    *,
    boundary: str,
) -> TargetBlockCandidate:
    """Left parts, the boundary, then right parts, in the merged block's terms.

    The merge makes the outer wrappers the two blocks shared source-only, so
    target references to them go; everything else is validated as it stands.
    """

    source_only = {
        token.id
        for token in block.protected_inline
        if token.movement_policy == "source-only"
    }
    parts: list[TargetTextPart] = []

    def add(part: TargetTextPart) -> None:
        if part.kind == "token" and part.token_id in source_only:
            return
        if part.kind == "text" and parts and parts[-1].kind == "text":
            parts[-1] = TargetTextPart(
                kind="text", text=(parts[-1].text or "") + (part.text or "")
            )
            return
        parts.append(part)

    for part in left.parts:
        add(part)
    if boundary and not (
        target_text(left)[-1:].isspace() or target_text(right)[:1].isspace()
    ):
        add(TargetTextPart(kind="text", text=boundary))
    for part in right.parts:
        add(part)
    return TargetBlockCandidate(
        source_plan_id=successor_record.id,
        source_plan_hash=successor.plan_hash,
        block_id=block.id,
        structural_fingerprint=structural_fingerprint(successor, block),
        parts=tuple(parts),
        lexical_attributes=(*left.lexical_attributes, *right.lexical_attributes),
    )


class LoadedTargets:
    """Active targets of one plan with everything verifying them reads.

    The pointers, every revision of the plan (a revision's parents are
    verified with it), the active alignments with their groups and spans,
    and the translator notes of the active revisions are read in a few
    statements and kept referenced, so the session holds them. ``verified``
    checks one block's active pair once and remembers only a success: a
    failure is raised again wherever the carry needs that block.

    The rows are only as current as the transaction they were read in; a
    caller that reads them before taking the active-plan lock must prove
    that nothing was committed since, as an owner correction does.
    """

    def __init__(
        self,
        record: TranslationSourcePlanRecord,
        plan: TranslationSourcePlanValue,
    ) -> None:
        self.record = record
        self.plan = plan
        self.pointers = list(
            TranslationTargetBlockActive.query.populate_existing()
            .filter_by(source_plan_id=record.id)
            .order_by(TranslationTargetBlockActive.block_id)
            .all()
        )
        self.pointer_by_block = {pointer.block_id: pointer for pointer in self.pointers}
        self.alignment_pointers = {
            pointer.block_id: pointer
            for pointer in TranslationTargetAlignmentActive.query.populate_existing()
            .filter(TranslationTargetAlignmentActive.source_plan_id == record.id)
            .all()
            if pointer.block_id in self.pointer_by_block
        }
        self.revisions = (
            {
                row.id: row
                for row in TranslationTargetBlockRevision.query.populate_existing()
                .filter(TranslationTargetBlockRevision.source_plan_id == record.id)
                .all()
            }
            if self.pointers
            else {}
        )
        active_revision_ids = {pointer.revision_id for pointer in self.pointers}
        self.note_rows: dict[str, list[TranslationTargetBlockNote]] = {}
        if self.pointers:
            for row in (
                TranslationTargetBlockNote.query.filter(
                    TranslationTargetBlockNote.source_plan_id == record.id
                )
                .order_by(
                    TranslationTargetBlockNote.order_index, TranslationTargetBlockNote.id
                )
                .all()
            ):
                if row.revision_id in active_revision_ids:
                    self.note_rows.setdefault(row.revision_id, []).append(row)
        self.alignments = (
            {
                row.id: row
                for row in TranslationAlignmentRevision.query.populate_existing()
                .join(
                    TranslationTargetAlignmentActive,
                    TranslationTargetAlignmentActive.alignment_revision_id
                    == TranslationAlignmentRevision.id,
                )
                .filter(
                    TranslationTargetAlignmentActive.source_plan_id == record.id,
                    TranslationAlignmentRevision.source_plan_id == record.id,
                )
                .options(
                    selectinload(cast(Any, TranslationAlignmentRevision).groups),
                    joinedload(cast(Any, TranslationAlignmentRevision).span_set).selectinload(
                        cast(Any, TranslationTargetSpanSet).spans
                    ),
                )
                .all()
            }
            if self.alignment_pointers
            else {}
        )
        self.cache = TranslationRehydrationCache()
        self._verified: dict[str, _VerifiedTarget] = {}

    def verified(self, block_id: str) -> _VerifiedTarget:
        known = self._verified.get(block_id)
        if known is not None:
            return known
        pointer = self.pointer_by_block[block_id]
        alignment_pointer = self.alignment_pointers.get(block_id)
        revision = self.revisions.get(pointer.revision_id)
        alignment = (
            None
            if alignment_pointer is None
            else self.alignments.get(alignment_pointer.alignment_revision_id)
        )
        if alignment_pointer is None or revision is None or alignment is None:
            raise BlockContractError("source-plan-correction-reuse-pair")
        verify_active_pair(
            pointer,
            alignment_pointer,
            revision=revision,
            alignment=alignment,
        )
        candidate = rehydrate_target_revision(
            revision,
            self.record,
            verified_plan=self.plan,
            verification_cache=self.cache,
        )
        rehydrate_alignment_revision(
            alignment,
            self.record,
            verified_plan=self.plan,
            verification_cache=self.cache,
        )
        rows = tuple(self.note_rows.get(revision.id, ()))
        notes = (
            tuple(
                rehydrate_target_block_notes(
                    revision,
                    self.record,
                    rows=list(rows),
                    verified_plan=self.plan,
                    verification_cache=self.cache,
                )
            )
            if rows
            else ()
        )
        target = _VerifiedTarget(revision, candidate, rows, notes)
        self._verified[block_id] = target
        return target

    def prefetch(self, block_ids: Collection[str]) -> None:
        """Verify the active targets of ``block_ids`` ahead of the carry."""

        for pointer in self.pointers:
            if pointer.block_id in block_ids:
                try:
                    self.verified(pointer.block_id)
                except BlockContractError:
                    # Left for the carry, which raises or falls back exactly
                    # where it would have without this pass.
                    continue


def carry_active_targets(
    predecessor_record: TranslationSourcePlanRecord,
    successor_record: TranslationSourcePlanRecord,
    carry: PlanCarryMap,
    *,
    predecessor: TranslationSourcePlanValue,
    successor: TranslationSourcePlanValue,
    loaded: LoadedTargets | None = None,
) -> CarriedTargets:
    """Repersist each verified active target that still fits its block.

    A whole, unchanged block keeps its target. Two merged blocks keep theirs
    joined when both have a verified target, the left one ends a sentence
    and the joined target validates for the merged block; otherwise the
    merged block starts untranslated and ``merged`` names the targets it
    had. A carried revision is a ``system`` revision with the translator
    notes of its sources; its alignment is re-derived and needs review.
    Activation then creates the reader notes that mirror those translator
    notes, as it does for any new target. Excluded blocks lose their target.
    """

    predecessor_blocks = {block.id: block for block in predecessor.blocks}
    successor_blocks = {block.id: block for block in successor.blocks}
    if loaded is None:
        loaded = LoadedTargets(predecessor_record, predecessor)
    elif loaded.record.id != predecessor_record.id or loaded.plan is not predecessor:
        raise BlockContractError("source-plan-correction-reuse-scope")
    pointers = loaded.pointers
    pointer_by_block = loaded.pointer_by_block
    verification_cache = loaded.cache
    verified = loaded.verified

    planned: list[_CarriedTarget] = []
    for pointer in pointers:
        moved = carry.blocks.get(pointer.block_id)
        if moved is None or not moved.whole:
            continue
        predecessor_block = predecessor_blocks.get(pointer.block_id)
        successor_block = successor_blocks.get(moved.successor_block_id)
        if (
            predecessor_block is None
            or successor_block is None
            or _block_semantic_identity(predecessor_block)
            != _block_semantic_identity(successor_block)
        ):
            raise BlockContractError("source-plan-correction-reuse-identity")
        target = verified(pointer.block_id)
        planned.append(
            _CarriedTarget(
                predecessors=((pointer.block_id, target),),
                successor_block_id=successor_block.id,
                candidate=TargetBlockCandidate(
                    source_plan_id=successor_record.id,
                    source_plan_hash=successor.plan_hash,
                    block_id=successor_block.id,
                    structural_fingerprint=structural_fingerprint(
                        successor, successor_block
                    ),
                    parts=target.candidate.parts,
                    lexical_attributes=target.candidate.lexical_attributes,
                ),
                reason="unchanged",
            )
        )

    groups: dict[str, list[TranslationBlock]] = {}
    for block in predecessor.blocks:
        moved = carry.blocks.get(block.id)
        if moved is not None and not moved.whole:
            groups.setdefault(moved.successor_block_id, []).append(block)
    merged: list[MergedTarget] = []
    for successor_block_id, constituents in groups.items():
        previous = tuple(
            {
                "predecessor_block_id": block.id,
                "predecessor_target_revision_id": pointer_by_block[block.id].revision_id,
            }
            for block in constituents
            if block.id in pointer_by_block
        )
        if len(previous) != len(constituents):
            reason = "part_untranslated"
        elif not block_ends_sentence(constituents[0]):
            reason = "mid_sentence"
        else:
            reason = "validation_failed"
            successor_block = successor_blocks[successor_block_id]
            try:
                if len(constituents) != 2:
                    raise BlockContractError("source-plan-correction-join-shape")
                left, right = (verified(block.id) for block in constituents)
                candidate = _joined_candidate(
                    successor_record,
                    successor,
                    successor_block,
                    left.candidate,
                    right.candidate,
                    boundary=_join_boundary(left.revision.target_language),
                )
                if validate_target_candidate(
                    successor, successor_record.id, successor_block, candidate
                ).valid:
                    planned.append(
                        _CarriedTarget(
                            predecessors=(
                                (constituents[0].id, left),
                                (constituents[1].id, right),
                            ),
                            successor_block_id=successor_block_id,
                            candidate=candidate,
                            reason="joined",
                        )
                    )
                    reason = "joined"
            except BlockContractError:
                # A part that fails the carry checks, or a join that does not
                # fit the merged block, leaves the block to be retranslated.
                pass
        merged.append(
            MergedTarget(
                successor_block_id=successor_block_id,
                state="joined" if reason == "joined" else "retranslate",
                reason=reason,
                previous=() if reason == "joined" else previous,
            )
        )

    built: list[
        tuple[
            _CarriedTarget,
            TranslationTargetBlockRevision,
            tuple[TranslationTargetBlockNote, ...],
        ]
    ] = []
    for item in planned:
        sources = [target for _block_id, target in item.predecessors]
        notes = [note for target in sources for note in target.notes]
        try:
            # Notes were checked against the frozen profile when generated;
            # the structural Study ceiling is the same bound rehydration
            # applies. Everything is validated before anything is written,
            # so a joined target whose notes no longer fit leaves nothing.
            successor_revision, successor_notes = build_target_revision(
                successor_record,
                item.candidate,
                target_language=sources[0].revision.target_language,
                author_type="system",
                verified_plan=successor,
                notes=[
                    BlockNoteCandidate(
                        block_id=item.successor_block_id,
                        anchor_text=note.anchor_text,
                        body=note.body,
                        order_index=index,
                    )
                    for index, note in enumerate(notes)
                ],
                annotation_profile=ANNOTATION_PROFILE_STUDY,
            )
        except BlockContractError:
            if item.reason != "joined":
                raise
            merged = [
                replace(
                    outcome,
                    state="retranslate",
                    reason="validation_failed",
                    previous=tuple(
                        {
                            "predecessor_block_id": block_id,
                            "predecessor_target_revision_id": target.revision.id,
                        }
                        for block_id, target in item.predecessors
                    ),
                )
                if outcome.successor_block_id == item.successor_block_id
                else outcome
                for outcome in merged
            ]
            continue
        built.append((item, successor_revision, successor_notes))

    # One flush per table, parents first. Span sets and alignments are built
    # from the written revisions, and each new row is verified once with the
    # shared cache before activation relies on it.
    ensure_database_transaction()
    db.session.add_all([revision for _item, revision, _notes in built])
    db.session.flush()
    db.session.add_all([note for _item, _revision, notes in built for note in notes])
    db.session.flush()
    span_sets = [
        build_target_span_set(
            successor_record,
            revision,
            verified_plan=successor,
            verification_cache=verification_cache,
        )
        for _item, revision, _notes in built
    ]
    db.session.add_all(span_sets)
    db.session.flush()
    successor_alignments = [
        build_alignment_revision(
            successor_record,
            span_set,
            review_state="needs_review",
            verified_plan=successor,
            verification_cache=verification_cache,
        )
        for span_set in span_sets
    ]
    db.session.add_all(successor_alignments)
    db.session.flush()

    activations: list[
        tuple[TranslationTargetBlockRevision, TranslationAlignmentRevision]
    ] = []
    reused: list[dict[str, object]] = []
    revision_map: dict[str, str] = {}
    note_ids: dict[str, str] = {}
    carried_candidates: list[
        tuple[
            tuple[str, ...], TranslationTargetBlockRevision, TargetBlockCandidate
        ]
    ] = []
    for (item, successor_revision, successor_notes), successor_alignment in zip(
        built, successor_alignments, strict=True
    ):
        sources = [target for _block_id, target in item.predecessors]
        rows = tuple(row for target in sources for row in target.note_rows)
        for old, new in zip(rows, successor_notes, strict=True):
            note_ids[old.id] = new.id
        activations.append((successor_revision, successor_alignment))
        carried_candidates.append(
            (
                tuple(target.revision.id for target in sources),
                successor_revision,
                item.candidate,
            )
        )
        for target in sources:
            revision_map[target.revision.id] = successor_revision.id
        if item.reason == "unchanged":
            reused.append(
                {
                    "reason": "unchanged",
                    "predecessor_block_id": item.predecessors[0][0],
                    "successor_block_id": item.successor_block_id,
                    "predecessor_revision_id": sources[0].revision.id,
                    "predecessor_revision_receipt": sources[0].revision.revision_record_hash,
                    "successor_revision_id": successor_revision.id,
                    "successor_revision_receipt": successor_revision.revision_record_hash,
                }
            )
        else:
            reused.append(
                {
                    "reason": item.reason,
                    "predecessor_block_ids": [
                        block_id for block_id, _target in item.predecessors
                    ],
                    "successor_block_id": item.successor_block_id,
                    "predecessor_revision_ids": [
                        target.revision.id for target in sources
                    ],
                    "predecessor_revision_receipts": [
                        target.revision.revision_record_hash for target in sources
                    ],
                    "successor_revision_id": successor_revision.id,
                    "successor_revision_receipt": successor_revision.revision_record_hash,
                }
            )
    active = {
        pointer.block_id: pointer
        for pointer in activate_initial_target_revisions(
            successor_record,
            activations,
            verified_plan=successor,
            verification_cache=verification_cache,
        )
    }
    contexts: dict[
        str,
        tuple[
            TranslationTargetBlockActive,
            TranslationTargetBlockRevision,
            TargetBlockCandidate,
        ],
    ] = {}
    for predecessor_revision_ids, successor_revision, candidate in carried_candidates:
        pointer = active.get(successor_revision.block_id)
        if pointer is None or pointer.revision_id != successor_revision.id:
            raise BlockContractError("source-plan-correction-reuse-pair")
        for predecessor_revision_id in predecessor_revision_ids:
            contexts[predecessor_revision_id] = (pointer, successor_revision, candidate)
    return CarriedTargets(
        reuse=reused,
        revisions=revision_map,
        translator_notes=note_ids,
        contexts=contexts,
        merged=tuple(merged),
        translated_block_ids=frozenset(pointer_by_block),
    )


# Verified, immutable inputs of ``previous_translations``, which runs on every
# workspace page and review fetch that shows an untranslated merged block.
# A creating receipt is keyed by its plan and a digest of every stored column
# of its row, so a hit returns refs verified from exactly those bytes and any
# change to the row misses and verifies afresh. An earlier plan is keyed by
# its row and plan hash; verification proved the plan it returns has that
# hash, and the project snapshot it binds is immutable. A correction never
# reads these caches: it verifies the receipt it carries forward.
_PREVIOUS_REFS_CACHE_SIZE = 64
_PREVIOUS_PLANS_CACHE_SIZE = 4
_previous_refs_cache: OrderedDict[
    tuple[str, str, str, str | None], dict[str, list[dict[str, str]]]
] = OrderedDict()
_previous_plans_cache: OrderedDict[
    tuple[str, str, str], TranslationSourcePlanValue
] = OrderedDict()
_previous_cache_lock = threading.Lock()


def _cached(cache: OrderedDict[Any, Any], key: object) -> Any | None:
    with _previous_cache_lock:
        value = cache.get(key)
        if value is not None:
            cache.move_to_end(key)
        return value


def _remember(cache: OrderedDict[Any, Any], key: object, value: object, size: int) -> None:
    with _previous_cache_lock:
        cache[key] = value
        cache.move_to_end(key)
        while len(cache) > size:
            cache.popitem(last=False)


def _stored_receipt_columns() -> tuple[list[str], list[Any]]:
    """Every column of the receipt table, selected as stored.

    Coercing to ``NullType`` drops each column type's result processing, so
    no value is decoded, decrypted or normalised before it is hashed.
    """

    table = cast(Any, TranslationSourcePlanCorrection).__table__
    columns = sorted(table.columns, key=lambda column: column.name)
    return [column.name for column in columns], [
        type_coerce(column, NullType()).label(f"stored_{column.name}")
        for column in columns
    ]


def _stored_digest(names: list[str], stored: Sequence[object]) -> str:
    return hashlib.sha256(repr((names, tuple(stored))).encode("utf-8")).hexdigest()


def _stored_correction_digest(correction_id: str) -> str | None:
    """SHA-256 of every stored column of one receipt row, as stored."""

    names, stored = _stored_receipt_columns()
    found = db.session.execute(
        select(*stored).where(TranslationSourcePlanCorrection.id == correction_id)
    ).first()
    return None if found is None else _stored_digest(names, tuple(found))


def _fresh_correction(
    correction_id: str,
) -> tuple[TranslationSourcePlanCorrection | None, str | None]:
    """One receipt row read afresh, with the digest of the bytes it came from.

    A single statement returns the row and its stored columns, and
    ``populate_existing`` replaces any copy the session already holds, so the
    row that is verified is the row that is hashed.
    """

    names, stored = _stored_receipt_columns()
    found = db.session.execute(
        select(TranslationSourcePlanCorrection, *stored)
        .where(TranslationSourcePlanCorrection.id == correction_id)
        .execution_options(populate_existing=True)
    ).first()
    if found is None:
        return None, None
    return found[0], _stored_digest(names, tuple(found)[1:])


def _creating_correction_refs(
    project_id: str, source_plan_id: str, *, reuse_verified: bool = True
) -> dict[str, list[dict[str, str]]]:
    """``previous_translation`` of the verified receipt that created a plan.

    The receipt holds the whole block map and carry record, so verifying it
    grows with the book. With ``reuse_verified`` a receipt whose stored row
    is byte for byte one already verified for this plan is not verified
    again; a correction passes ``False``.
    """

    identity = (
        db.session.query(TranslationSourcePlanCorrection.id)
        .filter_by(project_id=project_id, successor_source_plan_id=source_plan_id)
        .order_by(TranslationSourcePlanCorrection.active_version.desc())
        .first()
    )
    if identity is None:
        return {}
    correction_id = str(identity[0])
    if reuse_verified:
        stored = _stored_correction_digest(correction_id)
        cached = (
            None
            if stored is None
            else _cached(
                _previous_refs_cache,
                (project_id, source_plan_id, correction_id, stored),
            )
        )
        if cached is not None:
            return _copied_refs(cached)
    row, digest = _fresh_correction(correction_id)
    if (
        row is None
        or row.project_id != project_id
        or row.successor_source_plan_id != source_plan_id
    ):
        raise BlockContractError("source-plan-correction-corrupt")
    _verify_correction(row)
    refs = _previous_translation_refs(row)
    # Keyed by the bytes just verified, which may differ from those looked up.
    if reuse_verified and digest is not None:
        _remember(
            _previous_refs_cache,
            (project_id, source_plan_id, correction_id, digest),
            _copied_refs(refs),
            _PREVIOUS_REFS_CACHE_SIZE,
        )
    return refs


def _copied_refs(
    refs: Mapping[str, list[dict[str, str]]],
) -> dict[str, list[dict[str, str]]]:
    return {block_id: [dict(part) for part in parts] for block_id, parts in refs.items()}


def _verified_earlier_plan(
    project_id: str, record: TranslationSourcePlanRecord
) -> TranslationSourcePlanValue:
    """A rehydrated earlier plan, verified once per record and plan hash.

    Once cached, the plan's block and anchor rows are not read again, so a
    row changed later goes unnoticed here for the life of the process: the
    cache keeps returning the plan as first verified. Rereading those rows is
    the cost the cache exists to avoid, and skipping it is sound because plan
    rows are immutable by contract.
    Corrections never use this cache, and rehydrating the plan directly or in
    a new process still fails closed on a changed row.
    """

    key = (project_id, str(record.id), str(record.plan_hash))
    cached = _cached(_previous_plans_cache, key)
    if cached is not None:
        return cast(TranslationSourcePlanValue, cached)
    plan = rehydrate_source_plan(record)
    _remember(_previous_plans_cache, key, plan, _PREVIOUS_PLANS_CACHE_SIZE)
    return plan


def _previous_translation_refs(
    row: TranslationSourcePlanCorrection | None,
) -> dict[str, list[dict[str, str]]]:
    if row is None:
        return {}
    carried = cast(Mapping[str, object], row.change_json).get("carried")
    refs = (
        cast(Mapping[str, object], carried).get("previous_translation")
        if isinstance(carried, Mapping)
        else None
    )
    if refs is None:
        return {}
    if not isinstance(refs, Mapping):
        raise BlockContractError("source-plan-correction-corrupt")
    return {
        str(block_id): [dict(cast(Mapping[str, str], part)) for part in cast(list[object], parts)]
        for block_id, parts in cast(Mapping[str, object], refs).items()
    }


def _reader_text(candidate: TargetBlockCandidate, block: TranslationBlock) -> str:
    """Plain target text, with the source values of literal references."""

    literals = {slot.id: slot for slot in literal_reference_slots(block)}
    visible: list[str] = []
    for part in candidate.parts:
        if part.kind == "text":
            visible.append(part.text or "")
        elif part.kind == "literal":
            slot = literals.get(part.literal_slot_id or "")
            if slot is not None and isinstance(slot.source_value, str):
                visible.append(html.unescape(slot.source_value))
    return "".join(visible)


def _capped(text: str) -> tuple[str, bool]:
    if len(text) <= PREVIOUS_TRANSLATION_FIELD_CHARS:
        return text, False
    return text[:PREVIOUS_TRANSLATION_FIELD_CHARS], True


def previous_translations(
    project_id: str,
    source_plan_id: str,
    block_ids: Sequence[str],
    *,
    planner_version: str,
) -> dict[str, dict[str, object]]:
    """Earlier translations of untranslated blocks, as plain reference text.

    A merge that could not keep the targets of its blocks records them in its
    receipt, and later corrections pass the record on while the block stays
    untranslated. Each part gives the source and target text of one earlier
    block, each capped at ``PREVIOUS_TRANSLATION_FIELD_CHARS``. A part whose
    target no longer verifies is left out rather than shown unverified.
    """

    wanted = set(block_ids)
    # Only a plan made by a correction has a creating receipt to read.
    if not wanted or planner_version != CORRECTED_BLOCK_PLANNER_VERSION:
        return {}
    refs = {
        block_id: parts
        for block_id, parts in _creating_correction_refs(
            project_id, source_plan_id
        ).items()
        if block_id in wanted
    }
    if not refs:
        return {}
    revisions = {
        row.id: row
        for row in TranslationTargetBlockRevision.query.filter(
            TranslationTargetBlockRevision.id.in_(
                [
                    part["predecessor_target_revision_id"]
                    for parts in refs.values()
                    for part in parts
                ]
            )
        ).all()
    }
    plans: dict[
        str, tuple[TranslationSourcePlanRecord, TranslationSourcePlanValue] | None
    ] = {}
    blocks_by_plan: dict[str, dict[str, TranslationBlock]] = {}
    result: dict[str, dict[str, object]] = {}
    for block_id, parts in refs.items():
        shown: list[dict[str, object]] = []
        for part in parts:
            revision = revisions.get(part["predecessor_target_revision_id"])
            if revision is None or revision.block_id != part["predecessor_block_id"]:
                continue
            if revision.source_plan_id not in plans:
                record = db.session.get(
                    TranslationSourcePlanRecord, revision.source_plan_id
                )
                try:
                    plans[revision.source_plan_id] = (
                        None
                        if record is None or record.project_id != project_id
                        else (record, _verified_earlier_plan(project_id, record))
                    )
                except BlockContractError:
                    plans[revision.source_plan_id] = None
            loaded = plans[revision.source_plan_id]
            if loaded is not None and revision.source_plan_id not in blocks_by_plan:
                blocks_by_plan[revision.source_plan_id] = {
                    item.id: item for item in loaded[1].blocks
                }
            block = (
                None
                if loaded is None
                else blocks_by_plan[revision.source_plan_id].get(revision.block_id)
            )
            if loaded is None or block is None:
                continue
            try:
                candidate = rehydrate_target_revision(
                    revision, loaded[0], verified_plan=loaded[1]
                )
            except BlockContractError:
                continue
            source_text, source_cut = _capped(block.projection)
            target_value, target_cut = _capped(_reader_text(candidate, block))
            shown.append(
                {
                    "source_text": source_text,
                    "target_text": target_value,
                    "truncated": source_cut or target_cut,
                }
            )
        if shown:
            result[block_id] = {"reason": "merged", "parts": shown}
    return result


@dataclass(frozen=True)
class _PredecessorState:
    """Predecessor records read and verified before the writer is taken."""

    targets: LoadedTargets | None = None
    glossary: LoadedGlossary | None = None
    reader_notes: LoadedReaderNotes | None = None
    flags: LoadedFlagHistories | None = None


def _best_effort[T](load: Callable[[], T]) -> T | None:
    try:
        return load()
    except Exception:  # noqa: BLE001
        # Whatever failed, the locked carry reads this part again and fails
        # exactly where, and with what, it would have without the early read.
        return None


def _load_predecessor_state(
    project: Any,
    record: TranslationSourcePlanRecord,
    plan: TranslationSourcePlanValue,
    block_map: Mapping[str, str | None],
) -> _PredecessorState:
    targets = _best_effort(lambda: LoadedTargets(record, plan))
    if targets is not None:
        kept = {block_id for block_id, successor in block_map.items() if successor}
        _best_effort(lambda: targets.prefetch(kept))
    return _PredecessorState(
        targets=targets,
        glossary=_best_effort(lambda: load_glossary(record)),
        reader_notes=_best_effort(lambda: load_reader_notes(project, record.id)),
        flags=_best_effort(lambda: load_flag_histories(project, record.id)),
    )


def _snapshot_reads_available() -> bool:
    """A fresh SQLite connection in WAL mode, where readers never block."""

    session = db.session()
    if session.new or session.dirty or session.deleted:
        # Their autoflush would take the writer before the first read.
        return False
    connection = session.connection()
    if connection.dialect.name != "sqlite":
        return False
    proxied = connection.connection
    driver = getattr(proxied, "driver_connection", proxied)
    if bool(getattr(driver, "in_transaction", False)):
        return False
    mode = connection.exec_driver_sql("PRAGMA journal_mode").scalar()
    return str(mode).lower() == "wal"


def _upgrade_refused(exc: OperationalError) -> bool:
    """Any SQLITE_BUSY: _SNAPSHOT, _RECOVERY, _TIMEOUT or the plain code."""

    code = getattr(exc.orig, "sqlite_errorcode", None)
    return isinstance(code, int) and code & 0xFF == sqlite3.SQLITE_BUSY


def _lock_after_snapshot_reads(
    project: Any,
    *,
    predecessor_record: TranslationSourcePlanRecord,
    predecessor: TranslationSourcePlanValue,
    block_map: Mapping[str, str | None],
    expected_source_plan_id: str,
) -> tuple[TranslationSourcePlanActive, _PredecessorState | None]:
    """Take the active-plan pointer lock, reading the predecessor first.

    Reading and verifying the predecessor's records is a large share of a
    correction, and every other write in the database waits while the
    writer is held. In WAL mode those reads run first, inside one deferred
    transaction, so they all see one snapshot. Taking the lock then upgrades
    that transaction to the writer, and SQLite grants the upgrade only if
    nothing was committed after the snapshot began: it refuses with
    SQLITE_BUSY_SNAPSHOT when something was, and with SQLITE_BUSY while
    another writer holds the lock. A granted upgrade proves the records read
    are the records under the lock. A refusal rolls the snapshot back, and
    the correction takes the lock first and reads afterwards, as it does
    outside WAL mode.
    """

    if _snapshot_reads_available():
        ensure_database_transaction()
        with shared_source_indexes(predecessor):
            state = _load_predecessor_state(
                project, predecessor_record, predecessor, block_map
            )
        try:
            pointer = require_active_source_plan(
                project.id, expected_source_plan_id, lock=True
            )
        except OperationalError as exc:
            if not _upgrade_refused(exc):
                raise
            db.session.rollback()
            logging.getLogger(__name__).info(
                "Source-plan correction reads again under the lock: SQLite "
                "refused the snapshot upgrade (code %s).",
                getattr(exc.orig, "sqlite_errorcode", None),
            )
        else:
            return pointer, state
    pointer = require_active_source_plan(project.id, expected_source_plan_id, lock=True)
    return pointer, None


def _carry_plan_state(
    project: Any,
    *,
    predecessor_record: TranslationSourcePlanRecord,
    successor_record: TranslationSourcePlanRecord,
    predecessor: TranslationSourcePlanValue,
    successor: TranslationSourcePlanValue,
    carry: PlanCarryMap,
    prefetched: _PredecessorState | None = None,
) -> tuple[list[dict[str, object]], dict[str, object]]:
    """Carry every ``carry`` record of ``PLAN_SCOPED_TABLE_POLICY``.

    Targets go first, because activation creates the mirrored reader notes
    and flags record the target they were opened against. Locked glossary
    terms are locked again by the owner's own save, which requires the
    authenticated owner; without one the correction fails and nothing is
    written. ``prefetched`` is predecessor state already read and verified
    in this transaction; a routine without its part reads its own.
    """

    loaded = prefetched or _PredecessorState()
    targets = carry_active_targets(
        predecessor_record,
        successor_record,
        carry,
        predecessor=predecessor,
        successor=successor,
        loaded=loaded.targets,
    )
    glossary = carry_glossary(
        predecessor_record,
        successor_record,
        successor_plan=successor,
        carry=carry,
        loaded=loaded.glossary,
    )
    binding = carry_binding(
        project,
        predecessor_plan_id=predecessor_record.id,
        successor_record=successor_record,
        concepts={
            item.predecessor_concept_id: (
                item.successor_concept_id,
                item.successor_revision_id,
                item.successor_revision_number,
            )
            for item in glossary
        },
    )
    suggestions = carry_glossary_suggestions(project, carry=carry)
    reader_notes, dropped_notes = carry_reader_notes(
        project,
        predecessor_blocks=predecessor.blocks,
        successor_record=successor_record,
        successor_blocks=successor.blocks,
        carry=carry,
        targets=targets.contexts,
        translator_notes=targets.translator_notes,
        loaded=loaded.reader_notes,
    )
    flags, dropped_flags = carry_flags(
        project, successor_blocks=successor.blocks, carry=carry, loaded=loaded.flags
    )
    # An untranslated block that maps unchanged keeps the earlier
    # translations it was shown. A merge that could not join lists, part by
    # part, each translated part's target or what an untranslated part showed.
    earlier = (
        _creating_correction_refs(
            str(project.id), predecessor_record.id, reuse_verified=False
        )
        if predecessor.planner_version == CORRECTED_BLOCK_PLANNER_VERSION
        else {}
    )
    previous: dict[str, list[dict[str, str]]] = {}
    for block_id, parts in earlier.items():
        moved = carry.blocks.get(block_id)
        if (
            moved is not None
            and moved.whole
            and block_id not in targets.translated_block_ids
        ):
            previous[moved.successor_block_id] = parts
    for outcome in targets.merged:
        if outcome.state == "joined":
            continue
        own = {part["predecessor_block_id"]: part for part in outcome.previous}
        parts: list[dict[str, str]] = []
        for block in predecessor.blocks:
            moved = carry.blocks.get(block.id)
            if (
                moved is None
                or moved.whole
                or moved.successor_block_id != outcome.successor_block_id
            ):
                continue
            if block.id in own:
                parts.append(own[block.id])
            else:
                parts.extend(earlier.get(block.id, []))
        if parts:
            previous[outcome.successor_block_id] = parts
    material: dict[str, object] = {
        "contract": CARRY_RECEIPT_CONTRACT,
        "translator_notes": [
            {"predecessor_note_id": old, "successor_note_id": new}
            for old, new in sorted(targets.translator_notes.items())
        ],
        "glossary": [item.receipt() for item in glossary],
        "glossary_suggestions": suggestions,
        "shared_glossary_binding": binding,
        "reader_notes": reader_notes,
        "flags": flags,
        "not_carried": [*dropped_notes, *dropped_flags],
        "previous_translation": previous,
    }
    if targets.merged:
        outcome = targets.merged[0]
        material["merged_target"] = {"state": outcome.state, "reason": outcome.reason}
    return targets.reuse, material


def correct_active_source_plan(
    project: Any,
    *,
    block_id: str,
    action: str,
    expected_source_plan_id: str,
    expected_active_version: int,
    idempotency_key: str,
    owner_user_id: int,
) -> dict[str, object]:
    """Apply one owner correction and atomically advance the active plan."""

    request_material = {
        "project_id": str(project.id),
        "block_id": block_id,
        "action": action,
        "expected_source_plan_id": expected_source_plan_id,
        "expected_active_version": expected_active_version,
    }
    fingerprint = canonical_request_fingerprint(request_material)
    try:
        existing = _existing_correction(
            project_id=str(project.id),
            idempotency_key=idempotency_key,
            request_fingerprint=fingerprint,
        )
        if existing is not None:
            return _safe_result(existing, project)
        if action not in SUPPORTED_CORRECTION_ACTIONS:
            raise SourcePlanCorrectionError("source-plan-correction-action")
        if (
            not isinstance(expected_active_version, int)
            or isinstance(expected_active_version, bool)
            or expected_active_version < 1
        ):
            raise SourcePlanCorrectionError("source-plan-correction-version")
        active_operation = reconcile_expired_active_operation(project.id, owner_user_id)
        if active_operation is not None:
            raise SourcePlanCorrectionError("source-plan-correction-active-operation")
        # Source plans are immutable, so the successor is built and its source
        # identity verified (a replay of every correction over the whole
        # document) before the writer lock is taken. Under the lock only the
        # pointer and the active operation have to be checked again.
        unlocked = require_active_source_plan(project.id, expected_source_plan_id)
        if unlocked.version != expected_active_version:
            raise SourcePlanCorrectionError("source-plan-correction-conflict")
        predecessor_record = db.session.get(
            TranslationSourcePlanRecord, unlocked.source_plan_id
        )
        if predecessor_record is None:
            raise BlockContractError("source-plan-active-missing")
        predecessor = rehydrate_source_plan(predecessor_record)
        result = build_successor_plan(
            predecessor,
            block_id=block_id,
            action=action,
        )
        verify_source_plan_identity(result.plan)
        remaining_problem = _require_exportable(predecessor, result)
        left_out = text_left_out(result.plan)
        pointer, prefetched = _lock_after_snapshot_reads(
            project,
            predecessor_record=predecessor_record,
            predecessor=predecessor,
            block_map=result.block_map,
            expected_source_plan_id=expected_source_plan_id,
        )
        if pointer.version != expected_active_version:
            raise SourcePlanCorrectionError("source-plan-correction-conflict")
        if find_active_operation(project.id, owner_user_id=owner_user_id) is not None:
            raise SourcePlanCorrectionError("source-plan-correction-active-operation")
        successor_record, _created = persist_source_plan(project, result.plan)
        note_export_problem(project, remaining_problem)
        note_text_left_out(project, left_out)
        successor = rehydrate_source_plan(successor_record)
        # Block lookups and structural fingerprints are indexed once per plan
        # for the whole carry instead of once per carried record.
        with shared_source_indexes(predecessor, successor):
            reused, carried = _carry_plan_state(
                project,
                predecessor_record=predecessor_record,
                successor_record=successor_record,
                predecessor=predecessor,
                successor=successor,
                carry=build_plan_carry_map(
                    predecessor,
                    successor,
                    result.block_map,
                    predecessor_plan_id=predecessor_record.id,
                    successor_plan_id=successor_record.id,
                ),
                prefetched=prefetched,
            )
        # The early reads' rows need not outlive the carry.
        prefetched = None
        next_version = pointer.version + 1
        now = utc_now_db()
        changed = db.session.execute(
            update(TranslationSourcePlanActive)
            .where(
                TranslationSourcePlanActive.project_id == project.id,
                TranslationSourcePlanActive.source_plan_id == predecessor_record.id,
                TranslationSourcePlanActive.version == pointer.version,
            )
            .values(
                source_plan_id=successor_record.id,
                version=next_version,
                updated_at=now,
            )
        )
        if getattr(changed, "rowcount", None) != 1:
            raise SourcePlanCorrectionError("source-plan-correction-conflict")
        change = {
            "settings_contract": CORRECTION_SETTINGS_CONTRACT,
            "predecessor_plan_hash": predecessor.plan_hash,
            "successor_plan_hash": result.plan.plan_hash,
            "predecessor_coverage_hash": predecessor.coverage.content_hash,
            "successor_coverage_hash": result.plan.coverage.content_hash,
            "affected_block_count": len(result.affected_block_ids),
            "affected_block_ids": list(result.affected_block_ids),
            "result_block_id": result.result_block_id,
            "block_map": dict(result.block_map),
            "carried": carried,
        }
        row = cast(
            Any,
            TranslationSourcePlanCorrection(
                id=str(uuid.uuid4()),
                contract_version=CORRECTION_RECEIPT_CONTRACT,
                project_id=project.id,
                owner_user_id=owner_user_id,
                predecessor_source_plan_id=predecessor_record.id,
                successor_source_plan_id=successor_record.id,
                active_version=next_version,
                action=action,
                idempotency_key=idempotency_key,
                request_fingerprint=fingerprint,
                change_json=change,
                target_reuse_json=reused,
                record_receipt="0" * 64,
                created_at=now,
            ),
        )
        row.record_receipt = make_receipt(
            purpose=_CORRECTION_RECEIPT_PURPOSE,
            values=_receipt_values(row),
        )
        db.session.add(row)
        db.session.flush()
        _verify_correction(row)
        # Built before the commit: a result that cannot be built rolls the
        # correction back instead of reporting failure for an applied one.
        result = _safe_result(row, project)
        db.session.commit()
        return result
    except SourcePlanCorrectionError:
        db.session.rollback()
        raise
    except (BlockContractError, ScholarlyReviewError, SharedGlossaryError) as exc:
        db.session.rollback()
        raise SourcePlanCorrectionError(exc.code) from exc
    except IntegrityError as exc:
        db.session.rollback()
        existing = _existing_correction(
            project_id=str(project.id),
            idempotency_key=idempotency_key,
            request_fingerprint=fingerprint,
        )
        if existing is not None:
            return _safe_result(existing, project)
        raise SourcePlanCorrectionError("source-plan-correction-failed") from exc
    except Exception as exc:
        db.session.rollback()
        raise SourcePlanCorrectionError("source-plan-correction-failed") from exc


__all__ = [
    "CORRECTION_RECEIPT_CONTRACT",
    "PREVIOUS_TRANSLATION_FIELD_CHARS",
    "CarriedTargets",
    "MergedTarget",
    "SourcePlanCorrectionError",
    "carry_active_targets",
    "correct_active_source_plan",
    "block_ends_sentence",
    "ends_sentence",
    "previous_translations",
]
