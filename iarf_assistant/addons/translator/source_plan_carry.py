"""Carry plan-scoped translation work from one source plan to another.

Almost every per-block record is scoped to a source plan. When a successor
plan replaces the active one, the records that are translation work have to
move with it, or the active project silently loses them. A ``PlanCarryMap``
says where each predecessor block went. The owning modules copy their own
records through it:

* ``carry_active_targets`` in ``source_plan_correction_persistence`` (targets,
  joined targets of merged blocks, and their translator notes);
* ``working_glossary.carry_glossary`` (concepts, current revisions, locks and
  occurrences);
* ``shared_glossary.carry_binding``;
* ``scholarly_review.carry_glossary_suggestions``;
* ``scholarly_review.carry_reader_notes``;
* ``review_records.carry_flags``.

Each routine carries the current state as new records on the successor plan.
History and attribution stay on the predecessor plan, which is never written
to, and the caller's receipt links the old and new identities.
``PLAN_SCOPED_TABLE_POLICY`` records the decision for every plan-scoped table.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

from .block_contract import (
    BlockContractError,
    TranslationBlock,
    TranslationSourcePlan,
)

CARRY_RECEIPT_CONTRACT = "translation-source-plan-carry-v1"

Disposition = Literal["carry", "leave", "re-derive"]


@dataclass(frozen=True, slots=True)
class BlockCarry:
    """Where one predecessor block's source text lives in the successor plan.

    ``projection_offset`` is the codepoint offset of the predecessor block's
    projection inside the successor block's projection. ``whole`` means the
    successor block is exactly this block, so block-level work such as a
    target can move with it.
    """

    successor_block_id: str
    projection_offset: int
    anchor_map: Mapping[str, str]
    whole: bool


@dataclass(frozen=True, slots=True)
class PlanCarryMap:
    predecessor_plan_id: str
    successor_plan_id: str
    blocks: Mapping[str, BlockCarry]
    removed_block_ids: tuple[str, ...]

    def source_span(
        self, block_id: str, start: int, end: int
    ) -> tuple[BlockCarry, int, int] | None:
        """Map a span of a predecessor projection into the successor block."""

        moved = self.blocks.get(block_id)
        if moved is None:
            return None
        return moved, start + moved.projection_offset, end + moved.projection_offset


def _fail() -> BlockContractError:
    return BlockContractError("plan-carry-block-map")


def _constituent_offsets(
    successor_block: TranslationBlock,
    constituents: list[TranslationBlock],
) -> list[int]:
    """Locate each constituent's projection inside a merged successor block."""

    if len(constituents) == 1:
        if constituents[0].projection != successor_block.projection or len(
            constituents[0].anchors
        ) != len(successor_block.anchors):
            raise _fail()
        return [0]
    # Merged blocks always have anchors (the merge refuses otherwise), and the
    # constituents' anchors are concatenated in order, so the first anchor of
    # each constituent fixes its offset.
    offsets: list[int] = []
    anchor_index = 0
    previous_end = 0
    for constituent in constituents:
        if not constituent.anchors or anchor_index >= len(successor_block.anchors):
            raise _fail()
        offset = (
            successor_block.anchors[anchor_index].start - constituent.anchors[0].start
        )
        end = offset + len(constituent.projection)
        if (
            offset < previous_end
            or successor_block.projection[offset:end] != constituent.projection
        ):
            raise _fail()
        offsets.append(offset)
        previous_end = end
        anchor_index += len(constituent.anchors)
    if anchor_index != len(successor_block.anchors):
        raise _fail()
    return offsets


def build_plan_carry_map(
    predecessor: TranslationSourcePlan,
    successor: TranslationSourcePlan,
    block_map: Mapping[str, str | None],
    *,
    predecessor_plan_id: str,
    successor_plan_id: str,
    moved_block_ids: frozenset[str] = frozenset(),
) -> PlanCarryMap:
    """Verify a block map against both plans and derive offsets and anchors.

    ``block_map`` names, for every predecessor block, the successor block that
    now holds its text, or ``None`` when the text left the plan. Several
    predecessor blocks may map to one successor block, in document order.
    The text and anchors of every mapping are checked, and the successor
    blocks must keep the predecessor's document order, so a wrong map fails
    before any record is copied. Text alone cannot tell two identical blocks
    apart; order can.

    ``moved_block_ids`` names predecessor blocks the caller deliberately
    moved, such as a source matcher that follows a paragraph to its new
    position in a revised source. Those blocks are left out of the order
    check, but each must map to a successor block it fills alone. An owner
    correction never moves a block and passes none.
    """

    predecessor_blocks = {block.id: block for block in predecessor.blocks}
    successor_blocks = {block.id: block for block in successor.blocks}
    if set(block_map) != set(predecessor_blocks):
        raise _fail()
    grouped: dict[str, list[TranslationBlock]] = {}
    removed: list[str] = []
    for block in predecessor.blocks:
        target = block_map[block.id]
        if target is None:
            removed.append(block.id)
            continue
        if target not in successor_blocks:
            raise _fail()
        grouped.setdefault(target, []).append(block)
    carried: dict[str, BlockCarry] = {}
    for successor_id, constituents in grouped.items():
        successor_block = successor_blocks[successor_id]
        offsets = _constituent_offsets(successor_block, constituents)
        anchor_index = 0
        for constituent, offset in zip(constituents, offsets, strict=True):
            anchors = successor_block.anchors[
                anchor_index : anchor_index + len(constituent.anchors)
            ]
            if any(
                moved.start != anchor.start + offset
                for anchor, moved in zip(constituent.anchors, anchors, strict=True)
            ):
                raise _fail()
            carried[constituent.id] = BlockCarry(
                successor_block_id=successor_id,
                projection_offset=offset,
                anchor_map={
                    anchor.id: moved.id
                    for anchor, moved in zip(constituent.anchors, anchors, strict=True)
                },
                whole=len(constituents) == 1,
            )
            anchor_index += len(constituent.anchors)
    if any(
        block_id not in carried or not carried[block_id].whole
        for block_id in moved_block_ids
    ):
        raise _fail()
    previous_order = 0
    for block in predecessor.blocks:
        moved = carried.get(block.id)
        if block.id in moved_block_ids or moved is None:
            continue
        order = successor_blocks[moved.successor_block_id].order
        if order < previous_order:
            raise _fail()
        previous_order = order
    if not predecessor_plan_id or predecessor_plan_id == successor_plan_id:
        raise _fail()
    return PlanCarryMap(
        predecessor_plan_id=predecessor_plan_id,
        successor_plan_id=successor_plan_id,
        blocks=carried,
        removed_block_ids=tuple(removed),
    )


def carried_record_id(kind: str, successor_plan_id: str, predecessor_id: str) -> str:
    """Deterministic identity for a record carried onto a successor plan."""

    return str(
        uuid.uuid5(
            uuid.NAMESPACE_URL,
            f"carlina:translator:carry:{kind}:{successor_plan_id}:{predecessor_id}",
        )
    )


@dataclass(frozen=True, slots=True)
class TablePolicy:
    disposition: Disposition
    reason: str


def _carry(reason: str) -> TablePolicy:
    return TablePolicy("carry", reason)


def _leave(reason: str) -> TablePolicy:
    return TablePolicy("leave", reason)


def _rederive(reason: str) -> TablePolicy:
    return TablePolicy("re-derive", reason)


_WORK = "translation work; the current state moves to the successor"
_ATTESTED = "an attestation about one plan, revision or actor; it stays with that plan"
_EVIDENCE = "operation evidence bound to the plan it ran on"
_RESEARCH = "research evidence; the next research run starts afresh"
_ANALYSIS = "analysis output; the next operation re-runs analysis for the new plan"
_EMBEDDING = "a vector projection; rebuilt for the new plan when it is needed"

# Every table with a ``source_plan_id`` (or predecessor/successor plan) column.
# ``carry`` copies the current state; ``leave`` keeps the record with the plan
# it describes; ``re-derive`` rebuilds it from the successor plan, either
# during the transition or on the next run that needs it. Child tables without
# a plan column (glossary active pointers, reader-note heads) follow their
# parents. A test fails when a new plan-scoped table is not listed here.
PLAN_SCOPED_TABLE_POLICY: Mapping[str, TablePolicy] = {
    # Plan structure and pointers.
    "translation_source_plan_active": _rederive(
        "the active pointer advances to the successor under the version fence"
    ),
    "translation_block": _rederive("persisted afresh from the successor plan"),
    "translation_source_anchor": _rederive("persisted afresh from the successor plan"),
    "translation_source_plan_correction": _leave(
        "the transition receipt itself; it names both plans"
    ),
    "translation_numbering_overlay": _leave(
        "a source-plan transition is refused while numbering entries exist"
    ),
    # Targets and their derived alignment.
    "translation_target_block_revision": _carry(
        "the active revision of a whole block, or the joined revisions of two "
        "merged blocks, is copied as a system revision; earlier revisions stay"
    ),
    "translation_target_block_note": _carry(
        "translator notes are copied with the carried revision"
    ),
    "translation_target_block_active": _rederive("new pointers for carried targets"),
    "translation_target_span_set": _rederive("segmented again for carried targets"),
    "translation_target_span": _rederive("segmented again for carried targets"),
    "translation_alignment_revision": _rederive(
        "automatic alignment, marked needs_review, for carried targets"
    ),
    "translation_alignment_group": _rederive("follows the re-derived alignment"),
    "translation_target_alignment_active": _rederive(
        "follows the re-derived alignment"
    ),
    "translation_target_edit_idempotency": _leave(
        "actor-scoped edit receipts for the plan they were written on"
    ),
    "translation_target_edit_reason": _leave(
        "explains one revision, which is not copied"
    ),
    "translation_target_revision_share_attribution": _leave(_ATTESTED),
    # Glossary.
    "translation_block_glossary_concept": _carry(_WORK),
    "translation_block_glossary_revision": _carry(
        "the current revision of each visible concept; human locks are "
        "re-minted only under the authenticated owner"
    ),
    "translation_block_glossary_occurrence": _rederive(
        "rewritten from the carried revision's observations"
    ),
    "translation_project_glossary_binding": _carry(
        "rebound to the successor through the concept map"
    ),
    "translation_block_glossary_suggestion": _carry(
        "pending reviewer suggestions are copied in queue order; external "
        "(dossier) suggestions stay with their dossier revision and resolved "
        "ones stay as history"
    ),
    "translation_research_dossier_glossary_proposal": _leave(_RESEARCH),
    "translation_context_impact": _leave(
        "candidate evidence of one glossary change on one plan"
    ),
    # Reader notes and review.
    "translation_reader_note": _carry(_WORK),
    "translation_reader_note_revision": _carry(
        "the head revision, with system authorship and a remapped anchor"
    ),
    "translation_review_flag_event": _carry(
        "each flag is reopened with the owner as actor and its current state"
    ),
    "translation_block_review_revision": _leave(_ATTESTED),
    "translation_block_review_head": _leave(_ATTESTED),
    "translation_review_coverage": _leave(_ATTESTED),
    "translation_qa_disposition": _leave(_ATTESTED),
    "translation_retranslation_request": _leave(
        "bound to an operation and a source scope on one plan"
    ),
    "translation_memory_entry": _leave(
        "sealed against an approved alignment on one plan"
    ),
    # Operations, analysis and research.
    "translation_operation": _leave(_EVIDENCE),
    "translation_window_attempt": _leave(_EVIDENCE),
    "translation_window_attempt_revision": _leave(_EVIDENCE),
    "translation_block_workflow_config": _leave(_EVIDENCE),
    "translation_operation_evidence_reuse": _leave(_EVIDENCE),
    "translation_analysis_attempt": _leave(_EVIDENCE),
    "translation_context_baseline": _leave(_EVIDENCE),
    "translation_context_baseline_item": _leave(_EVIDENCE),
    "translation_semantic_census": _rederive(_ANALYSIS),
    "translation_semantic_occurrence": _rederive(_ANALYSIS),
    "translation_context_artifact": _rederive(_ANALYSIS),
    "translation_context_artifact_revision": _rederive(_ANALYSIS),
    "translation_research_dossier": _leave(_RESEARCH),
    "translation_research_dossier_revision": _leave(_RESEARCH),
    "translation_research_run": _leave(_RESEARCH),
    "translation_research_turn": _leave(_RESEARCH),
    "translation_research_tool_call": _leave(_RESEARCH),
    "translation_research_tool_result_blob": _leave(_RESEARCH),
    "translation_embedding_generation": _rederive(_EMBEDDING),
    "translation_embedding_entry": _rederive(_EMBEDDING),
    "translation_embedding_active": _rederive(_EMBEDDING),
}


__all__ = [
    "CARRY_RECEIPT_CONTRACT",
    "PLAN_SCOPED_TABLE_POLICY",
    "BlockCarry",
    "PlanCarryMap",
    "TablePolicy",
    "build_plan_carry_map",
    "carried_record_id",
]
