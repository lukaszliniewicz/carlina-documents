"""Deterministic, evidence-preserving source-plan corrections.

The document snapshot never changes here.  A correction derives a new semantic
grouping from the same attested bytes, retains the predecessor plan as durable
evidence, and records enough canonical material to reproduce the successor.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from functools import lru_cache
from typing import cast

from .block_contract import (
    BASE_BLOCK_PLANNER_VERSIONS,
    CORRECTED_BLOCK_PLANNER_VERSION,
    BlockContractError,
    BlockWirePart,
    CoverageEntry,
    CoverageWitness,
    ProtectedInlineToken,
    SourceAnchor,
    SourceSlot,
    TranslationBlock,
    TranslationSourcePlan,
    _plain_value,
    canonical_json,
    sha256_text,
)

CORRECTION_SETTINGS_CONTRACT = "translation-source-plan-corrections-v1"
MERGE_BOUNDARY_TEXT = " "
SUPPORTED_CORRECTION_ACTIONS = frozenset({"merge_previous", "merge_next", "exclude"})
MAX_CORRECTION_STEPS = 10_000
_WRAPPER_EXCLUSION_ROLES = frozenset(
    {
        "blockquote",
        "definition_body",
        "definition_term",
        "document_title",
        "figure_caption",
        "heading",
        "list_item",
        "note_body",
        "paragraph",
        "source_toc_entry",
        "table_caption",
    }
)
_CELL_ROLES = frozenset({"table_cell", "table_header"})
# Removing one of these moves its neighbours to the wrong place.
_KEPT_WHEN_EMPTY = frozenset({"dd", "dt", "td", "th"})
_KEPT_WRAPPERS = _KEPT_WHEN_EMPTY | {"body", "html", "main"}
CORRECTION_MESSAGES = {
    "correction-adjacent-missing": "There is no block to merge with on that side.",
    "correction-exclude-overlap": (
        "This block is part of another block. Exclude the outer one instead."
    ),
    "correction-merge-cells": (
        "Table cells cannot be merged, because the rest of the row would move."
    ),
    "correction-merge-incompatible": (
        "Only blocks of the same kind that follow each other directly can be merged."
    ),
    "correction-merge-tags": (
        "These blocks are different elements, such as headings of two levels, so "
        "they cannot be merged."
    ),
    "correction-unexportable": (
        "Nothing was changed, because the translation could not be exported afterwards."
    ),
}
_CORRECTION_KEYS = frozenset(
    {
        "action",
        "block_id",
        "adjacent_block_id",
        "direction",
        "reason_code",
        "source_start",
        "source_end",
        "source_hash",
    }
)
_SETTINGS_KEYS = frozenset(
    {
        "contract_version",
        "base_planner_version",
        "base_planner_settings",
        "base_plan_hash",
        "corrections",
    }
)
_DETERMINISTIC_FORMAT_TAGS = frozenset({"b", "em", "i", "strong", "sub", "sup", "u"})


@dataclass(frozen=True, slots=True)
class CorrectionPlanResult:
    plan: TranslationSourcePlan
    block_map: Mapping[str, str | None]
    affected_block_ids: tuple[str, ...]
    result_block_id: str | None


def _hash(value: object, code: str) -> str:
    if (
        not isinstance(value, str)
        or len(value) != 64
        or any(character not in "0123456789abcdef" for character in value)
    ):
        raise BlockContractError(code)
    return value


def _identifier(value: object, code: str, *, maximum: int = 128) -> str:
    if (
        not isinstance(value, str)
        or not value
        or value != value.strip()
        or len(value.encode("utf-8")) > maximum
    ):
        raise BlockContractError(code)
    return value


def _optional_identifier(value: object, code: str) -> str | None:
    if value is None:
        return None
    return _identifier(value, code)


def _integer(value: object, code: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise BlockContractError(code)
    return value


def _normalize_entry(value: object) -> dict[str, object]:
    if not isinstance(value, Mapping) or set(value) != _CORRECTION_KEYS:
        raise BlockContractError("correction-entry")
    action = value.get("action")
    if action not in SUPPORTED_CORRECTION_ACTIONS:
        raise BlockContractError("correction-action")
    block_id = _identifier(value.get("block_id"), "correction-block")
    adjacent = _optional_identifier(
        value.get("adjacent_block_id"), "correction-adjacent"
    )
    direction = value.get("direction")
    reason_code = _identifier(value.get("reason_code"), "correction-reason", maximum=96)
    source_start = _integer(value.get("source_start"), "correction-source-span")
    source_end = _integer(value.get("source_end"), "correction-source-span")
    source_hash = value.get("source_hash")
    if action == "exclude":
        if (
            adjacent is not None
            or direction is not None
            or source_start is None
            or source_end is None
            or source_end <= source_start
        ):
            raise BlockContractError("correction-exclude-entry")
        source_hash = _hash(source_hash, "correction-source-hash")
    else:
        expected_direction = "previous" if action == "merge_previous" else "next"
        if (
            adjacent is None
            or direction != expected_direction
            or source_start is not None
            or source_end is not None
            or source_hash is not None
        ):
            raise BlockContractError("correction-merge-entry")
    return {
        "action": action,
        "block_id": block_id,
        "adjacent_block_id": adjacent,
        "direction": direction,
        "reason_code": reason_code,
        "source_start": source_start,
        "source_end": source_end,
        "source_hash": source_hash,
    }


def normalize_correction_settings(value: object) -> dict[str, object]:
    if not isinstance(value, Mapping) or set(value) != _SETTINGS_KEYS:
        raise BlockContractError("correction-settings")
    if value.get("contract_version") != CORRECTION_SETTINGS_CONTRACT:
        raise BlockContractError("correction-settings-contract")
    base_version = value.get("base_planner_version")
    if base_version not in BASE_BLOCK_PLANNER_VERSIONS:
        raise BlockContractError("correction-base-planner")
    base_settings = value.get("base_planner_settings")
    if not isinstance(base_settings, Mapping):
        raise BlockContractError("correction-base-settings")
    corrections = value.get("corrections")
    if (
        not isinstance(corrections, (list, tuple))
        or not corrections
        or len(corrections) > MAX_CORRECTION_STEPS
    ):
        raise BlockContractError("correction-entries")
    return {
        "contract_version": CORRECTION_SETTINGS_CONTRACT,
        "base_planner_version": base_version,
        # Retained sentence manifests contain recursively frozen mappings.
        # Correction receipts need their plain JSON form, not a shallow copy.
        "base_planner_settings": _plain_value(base_settings),
        "base_plan_hash": _hash(value.get("base_plan_hash"), "correction-base-hash"),
        "corrections": [_normalize_entry(item) for item in corrections],
    }


def _step_fingerprint(corrections: list[dict[str, object]]) -> str:
    return sha256_text(canonical_json(corrections))


@lru_cache(maxsize=8)
def _parsed_namespace(namespace: str) -> uuid.UUID:
    try:
        return uuid.UUID(namespace)
    except (TypeError, ValueError, AttributeError) as exc:
        raise BlockContractError("correction-namespace") from exc


def _derived_id(namespace: str, *parts: object) -> str:
    name = ":".join(str(part) for part in parts)
    return str(uuid.uuid5(_parsed_namespace(namespace), name))


@dataclass(slots=True, eq=False)
class _Moving:
    """A block on its way through corrections.

    Each correction gives every block and anchor a new id. Building them anew
    each time would take most of a replay, so only the ids move.
    """

    block: TranslationBlock
    id: str
    anchor_ids: list[str]
    merged_into: _Moving | None = None
    excluded_for: str | None = None

    @classmethod
    def begin(cls, block: TranslationBlock) -> _Moving:
        return cls(block, block.id, [anchor.id for anchor in block.anchors])

    def rekey(self, *, step_hash: str, namespace: str) -> None:
        self.id = _derived_id(namespace, "correction", step_hash, "block", self.id)
        self.anchor_ids = [
            _derived_id(
                namespace, "correction", step_hash, "anchor", self.id, anchor_id
            )
            for anchor_id in self.anchor_ids
        ]

    def settle(self, order: int) -> TranslationBlock:
        """Build the block with its present ids and place."""

        return replace(
            self.block,
            id=self.id,
            order=order,
            anchors=tuple(
                replace(anchor, id=anchor_id)
                for anchor, anchor_id in zip(
                    self.block.anchors, self.anchor_ids, strict=True
                )
            ),
        )

    def outcome(self) -> _Moving:
        """Follow the merges to the block that holds this text now."""

        current = self
        while current.merged_into is not None:
            current = current.merged_into
        return current


def _outer_wrapper_pairs(
    block: TranslationBlock,
) -> tuple[tuple[ProtectedInlineToken, ProtectedInlineToken], ...]:
    tokens = {token.id: token for token in block.protected_inline}
    if any(token.movement_policy == "source-only" for token in tokens.values()):
        openings: list[ProtectedInlineToken] = []
        closings: list[ProtectedInlineToken] = []
        for part in block.wire:
            token = tokens.get(part.ref_id) if part.kind == "token" else None
            if (
                token is None
                or token.kind != "open"
                or token.movement_policy != "source-only"
            ):
                break
            openings.append(token)
        for part in reversed(block.wire):
            token = tokens.get(part.ref_id) if part.kind == "token" else None
            if (
                token is None
                or token.kind != "close"
                or token.movement_policy != "source-only"
            ):
                break
            closings.append(token)
        if len(openings) != len(closings):
            raise BlockContractError("correction-merge-structure")
        return tuple(zip(openings, closings, strict=True))
    left = 0
    right = len(block.wire) - 1
    result: list[tuple[ProtectedInlineToken, ProtectedInlineToken]] = []
    while left < right:
        opening_part = block.wire[left]
        closing_part = block.wire[right]
        if opening_part.kind != "token" or closing_part.kind != "token":
            break
        opening = tokens.get(opening_part.ref_id)
        closing = tokens.get(closing_part.ref_id)
        if (
            opening is None
            or closing is None
            or opening.kind != "open"
            or closing.kind != "close"
            or opening.element_id != closing.element_id
            or opening.tag != closing.tag
        ):
            break
        result.append((opening, closing))
        left += 1
        right -= 1
    return tuple(result)


def _shift_slot(slot: SourceSlot, offset: int) -> SourceSlot:
    return replace(
        slot,
        projection_start=(
            None if slot.projection_start is None else slot.projection_start + offset
        ),
        projection_end=(
            None if slot.projection_end is None else slot.projection_end + offset
        ),
    )


def _merged_anchors(
    left: TranslationBlock,
    right: TranslationBlock,
    *,
    merged_projection: str,
    new_block_id: str,
    step_hash: str,
    namespace: str,
) -> tuple[SourceAnchor, ...]:
    if not left.anchors or not right.anchors:
        raise BlockContractError("correction-merge-anchors")
    shift = len(left.projection) + len(MERGE_BOUNDARY_TEXT)
    combined: list[tuple[int, int, str, str]] = []
    for anchor in left.anchors:
        end = anchor.end
        if anchor is left.anchors[-1]:
            end += len(MERGE_BOUNDARY_TEXT)
        combined.append(
            (anchor.start, end, anchor.splitter_profile, anchor.splitter_version)
        )
    combined.extend(
        (
            anchor.start + shift,
            anchor.end + shift,
            anchor.splitter_profile,
            anchor.splitter_version,
        )
        for anchor in right.anchors
    )
    return tuple(
        SourceAnchor(
            id=_derived_id(
                namespace,
                "correction",
                step_hash,
                "anchor",
                new_block_id,
                index,
            ),
            order=index,
            start=start,
            end=end,
            source_hash=sha256_text(merged_projection[start:end]),
            splitter_profile=profile,
            splitter_version=version,
        )
        for index, (start, end, profile, version) in enumerate(combined, 1)
    )


def _source_only_boundary_wrappers(
    left: TranslationBlock,
    right: TranslationBlock,
) -> tuple[tuple[ProtectedInlineToken, ...], tuple[ProtectedInlineToken, ...]]:
    left_wrappers = _outer_wrapper_pairs(left)
    right_wrappers = _outer_wrapper_pairs(right)
    left_boundary_ids: set[str] = set()
    right_boundary_ids: set[str] = set()
    for (left_open, left_close), (right_open, right_close) in zip(
        left_wrappers, right_wrappers
    ):
        if (
            left_open.tag not in _DETERMINISTIC_FORMAT_TAGS
            or left_open.tag != right_open.tag
            or left_close.tag != right_close.tag
            or left_open.source_value != right_open.source_value
            or left_close.source_value != right_close.source_value
            or left_open.movement_policy != right_open.movement_policy
            or left_close.movement_policy != right_close.movement_policy
            or re.fullmatch(
                rf"<\s*{re.escape(left_open.tag)}\s*>",
                left_open.source_value,
                re.IGNORECASE,
            )
            is None
            or re.fullmatch(
                rf"</\s*{re.escape(left_close.tag)}\s*>",
                left_close.source_value,
                re.IGNORECASE,
            )
            is None
        ):
            break
        left_boundary_ids.update((left_open.id, left_close.id))
        right_boundary_ids.update((right_open.id, right_close.id))
    return (
        tuple(
            replace(token, movement_policy="source-only")
            if token.id in left_boundary_ids
            else token
            for token in left.protected_inline
        ),
        tuple(
            replace(token, movement_policy="source-only")
            if token.id in right_boundary_ids
            else token
            for token in right.protected_inline
        ),
    )


def _merge_gap_is_safe(
    left: TranslationBlock, right: TranslationBlock, source: str
) -> bool:
    """Accept whitespace or one exact matching semantic wrapper boundary."""

    gap = source[left.source_end : right.source_start]
    if not gap.strip():
        return True
    opening = re.search(
        r"(?P<opening><\s*(?P<tag>[A-Za-z][A-Za-z0-9:_-]*)(?:\s[^<>]*)?>)\s*$",
        source[: left.source_start],
    )
    if opening is None:
        return False
    tag = re.escape(opening.group("tag"))
    boundary = re.fullmatch(
        rf"\s*</\s*{tag}\s*>\s*(?P<opening><\s*{tag}(?:\s[^<>]*)?>)\s*",
        gap,
        re.IGNORECASE,
    )
    if boundary is None or boundary.group("opening") != opening.group("opening"):
        return False
    return (
        re.match(
            rf"\s*</\s*{tag}\s*>",
            source[right.source_end :],
            re.IGNORECASE,
        )
        is not None
    )


def _exclusion_span(block: TranslationBlock, source: str) -> tuple[int, int]:
    """Expand a standalone semantic block to its exact enclosing wrapper."""

    if block.role not in _WRAPPER_EXCLUSION_ROLES:
        return block.source_start, block.source_end
    opening = re.search(
        r"<\s*(?P<tag>[A-Za-z][A-Za-z0-9:_-]*)(?:\s[^<>]*)?>\s*$",
        source[: block.source_start],
    )
    if opening is None:
        return block.source_start, block.source_end
    tag = re.escape(opening.group("tag"))
    closing = re.match(
        rf"\s*</\s*{tag}\s*>",
        source[block.source_end :],
        re.IGNORECASE,
    )
    if closing is None:
        return block.source_start, block.source_end
    return opening.start(), block.source_end + closing.end()


def _new_exclusion_span(
    block: TranslationBlock, blocks: Iterable[TranslationBlock], source: str
) -> tuple[int, int]:
    """Expand a new exclusion to its wrapper, unless something needs the wrapper.

    The document needs its body, a row needs its cells, and the label of a
    wrapper is a block of its own. Stored exclusions keep the span they have.
    """

    start, end = _exclusion_span(block, source)
    opening = re.match(r"<\s*([A-Za-z][A-Za-z0-9:_-]*)[^<>]*>", source[start:end])
    if (start, end) == (block.source_start, block.source_end) or opening is None:
        return start, end
    if opening.group(1).lower() in _KEPT_WRAPPERS or any(
        start <= other.source_start and other.source_end <= block.source_start
        for other in blocks
    ):
        return block.source_start, block.source_end
    return start, end


def _own_tag(block: TranslationBlock, source: str) -> str | None:
    """Return the element that a block replaces, or ``None`` for loose text."""

    if any(token.raw_start == block.source_start for token in block.protected_inline):
        return None
    opening = re.match(
        r"<\s*([A-Za-z][A-Za-z0-9:_-]*)", source[block.source_start : block.source_end]
    )
    return opening.group(1).lower() if opening else None


def _require_mergeable(
    left: TranslationBlock, right: TranslationBlock, source: str
) -> None:
    """Refuse a new merge that would break the document.

    Only for new corrections: stored plans are replayed as they were made.
    """

    if left.role in _CELL_ROLES and right.role in _CELL_ROLES:
        raise BlockContractError("correction-merge-cells")
    if left.role == right.role and _own_tag(left, source) != _own_tag(right, source):
        raise BlockContractError("correction-merge-tags")


def _merge_blocks(
    left: TranslationBlock,
    right: TranslationBlock,
    *,
    source: str,
    order: int,
    step_hash: str,
    namespace: str,
) -> TranslationBlock:
    if (
        left.role != right.role
        or left.role == "accessibility_text"
        or left.source_end > right.source_start
        or not _merge_gap_is_safe(left, right, source)
    ):
        raise BlockContractError("correction-merge-incompatible")
    left_tokens, right_tokens = _source_only_boundary_wrappers(left, right)
    boundary_position = left.source_end
    boundary = SourceSlot(
        id=_derived_id(namespace, "correction", step_hash, "boundary"),
        locator=f"derived:merge-boundary:{step_hash[:16]}",
        kind="boundary",
        disposition="translatable",
        policy_code="owner-merge-boundary",
        raw_start=boundary_position,
        raw_end=boundary_position,
        projection_start=len(left.projection),
        projection_end=len(left.projection) + len(MERGE_BOUNDARY_TEXT),
        source_value="",
        source_hash=sha256_text(""),
    )
    shift = len(left.projection) + len(MERGE_BOUNDARY_TEXT)
    slots = (
        *left.slots,
        boundary,
        *(_shift_slot(slot, shift) for slot in right.slots),
    )
    if len({slot.id for slot in slots}) != len(slots):
        raise BlockContractError("correction-merge-slot-identity")
    tokens = (*left_tokens, *right_tokens)
    if len({token.id for token in tokens}) != len(tokens):
        raise BlockContractError("correction-merge-token-identity")
    projection = left.projection + MERGE_BOUNDARY_TEXT + right.projection
    block_id = _derived_id(
        namespace,
        "correction",
        step_hash,
        "merge",
        left.id,
        right.id,
    )
    return TranslationBlock(
        id=block_id,
        order=order,
        role=left.role,
        locator=f"derived:merge:{step_hash[:24]}",
        source_start=left.source_start,
        source_end=right.source_end,
        projection=projection,
        projection_hash=sha256_text(projection),
        slots=tuple(slots),
        protected_inline=tuple(tokens),
        wire=(
            *left.wire,
            BlockWirePart(kind="slot", ref_id=boundary.id),
            *right.wire,
        ),
        anchors=_merged_anchors(
            left,
            right,
            merged_projection=projection,
            new_block_id=block_id,
            step_hash=step_hash,
            namespace=namespace,
        ),
    )


def _apply_step(
    blocks: list[_Moving],
    entry: Mapping[str, object],
    *,
    step_hash: str,
    source: str,
    namespace: str,
) -> list[_Moving]:
    """Return the blocks that one correction leaves, under their new ids."""

    action = str(entry["action"])
    index = next(
        (place for place, item in enumerate(blocks) if item.id == entry["block_id"]),
        None,
    )
    if index is None:
        raise BlockContractError("correction-block-owner")
    if action == "exclude":
        merged, left = None, index
        for item in _excluded(blocks, blocks[index].block, entry, source=source):
            item.excluded_for = str(entry["reason_code"])
    else:
        left = index - 1 if action == "merge_previous" else index
        if not 0 <= left < len(blocks) - 1:
            raise BlockContractError("correction-adjacent-missing")
        pair = blocks[left], blocks[left + 1]
        adjacent = pair[0] if action == "merge_previous" else pair[1]
        if adjacent.id != entry["adjacent_block_id"]:
            raise BlockContractError("correction-adjacent-owner")
        merged = _Moving.begin(
            _merge_blocks(
                pair[0].settle(left + 1),
                pair[1].settle(left + 2),
                source=source,
                order=left + 1,
                step_hash=step_hash,
                namespace=namespace,
            )
        )
        for item in pair:
            item.merged_into = merged
    remaining: list[_Moving] = []
    for place, item in enumerate(blocks):
        if item.merged_into is None and item.excluded_for is None:
            item.rekey(step_hash=step_hash, namespace=namespace)
            remaining.append(item)
        elif merged is not None and place == left:
            remaining.append(merged)
    return remaining


def _excluded(
    blocks: list[_Moving],
    selected: TranslationBlock,
    entry: Mapping[str, object],
    *,
    source: str,
) -> list[_Moving]:
    """Return an excluded block with everything inside it."""

    if not any(
        (entry["source_start"], entry["source_end"]) == (start, end)
        and entry["source_hash"] == sha256_text(source[start:end])
        for start, end in (
            _exclusion_span(selected, source),
            _new_exclusion_span(selected, (item.block for item in blocks), source),
        )
    ):
        raise BlockContractError("correction-exclude-source")
    if any(
        item.block is not selected
        and item.block.source_start <= selected.source_start
        and selected.source_end <= item.block.source_end
        for item in blocks
    ):
        raise BlockContractError("correction-exclude-overlap")
    return [
        item
        for item in blocks
        if selected.source_start <= item.block.source_start
        and item.block.source_end <= selected.source_end
    ]


def _correct(
    plan: TranslationSourcePlan, settings: dict[str, object], *, applied: int
) -> CorrectionPlanResult:
    """Apply the corrections that a plan does not have yet, and build the result.

    Only the last plan is built: its hash covers all steps before it.
    """

    corrections = cast(list[dict[str, object]], settings["corrections"])
    source = plan.snapshot.output_html
    begun = {block.id: _Moving.begin(block) for block in plan.blocks}
    remaining = list(begun.values())
    for count in range(applied + 1, len(corrections) + 1):
        remaining = _apply_step(
            remaining,
            corrections[count - 1],
            step_hash=_step_fingerprint(corrections[:count]),
            source=source,
            namespace=plan.namespace,
        )
    coverage: list[CoverageEntry] = []
    for entry in plan.coverage.entries:
        if entry.block_id is None:
            coverage.append(entry)
            continue
        moving = begun.get(entry.block_id)
        if moving is None:
            raise BlockContractError("correction-coverage-owner")
        outcome = moving.outcome()
        if outcome.excluded_for is None:
            coverage.append(replace(entry, block_id=outcome.id))
        else:
            coverage.append(
                replace(
                    entry,
                    disposition="excluded-with-reason",
                    policy_code=outcome.excluded_for,
                    block_id=None,
                )
            )
    affected = {
        block_id: item.outcome()
        for block_id, item in begun.items()
        if item.merged_into is not None or item.excluded_for is not None
    }
    return CorrectionPlanResult(
        plan=TranslationSourcePlan.create(
            snapshot=plan.snapshot,
            source_attestation=plan.source_attestation,
            project_id=plan.project_id,
            planner_version=CORRECTED_BLOCK_PLANNER_VERSION,
            source_language=plan.source_language,
            language_profile=plan.language_profile,
            planner_settings=settings,
            settings_fingerprint=sha256_text(canonical_json(settings)),
            namespace=plan.namespace,
            blocks=tuple(
                item.settle(order) for order, item in enumerate(remaining, 1)
            ),
            coverage=CoverageWitness.create(tuple(coverage)),
        ),
        block_map={
            block_id: None if item.outcome().excluded_for else item.outcome().id
            for block_id, item in begun.items()
        },
        affected_block_ids=tuple(sorted(affected)),
        result_block_id=next(
            (item.id for item in affected.values() if item.excluded_for is None), None
        ),
    )


def _base_settings(current: TranslationSourcePlan) -> dict[str, object]:
    if current.planner_version == CORRECTED_BLOCK_PLANNER_VERSION:
        return normalize_correction_settings(current.planner_settings)
    if current.planner_version not in BASE_BLOCK_PLANNER_VERSIONS:
        raise BlockContractError("correction-base-planner")
    return {
        "contract_version": CORRECTION_SETTINGS_CONTRACT,
        "base_planner_version": current.planner_version,
        "base_planner_settings": current.to_dict()["planner_settings"],
        "base_plan_hash": current.plan_hash,
        "corrections": [],
    }


def build_successor_plan(
    current: TranslationSourcePlan,
    *,
    block_id: str,
    action: str,
) -> CorrectionPlanResult:
    if action not in SUPPORTED_CORRECTION_ACTIONS:
        raise BlockContractError("correction-action")
    selected = next((block for block in current.blocks if block.id == block_id), None)
    if selected is None:
        raise BlockContractError("correction-block-owner")
    index = current.blocks.index(selected)
    adjacent: TranslationBlock | None = None
    direction: str | None = None
    if action == "merge_previous":
        if index == 0:
            raise BlockContractError("correction-adjacent-missing")
        adjacent = current.blocks[index - 1]
        direction = "previous"
    elif action == "merge_next":
        if index + 1 >= len(current.blocks):
            raise BlockContractError("correction-adjacent-missing")
        adjacent = current.blocks[index + 1]
        direction = "next"
    if adjacent is not None:
        left, right = sorted((selected, adjacent), key=lambda block: block.order)
        _require_mergeable(left, right, current.snapshot.output_html)
    exclusion_start, exclusion_end = _new_exclusion_span(
        selected, current.blocks, current.snapshot.output_html
    )
    entry = {
        "action": action,
        "block_id": selected.id,
        "adjacent_block_id": adjacent.id if adjacent is not None else None,
        "direction": direction,
        "reason_code": (
            "owner-excluded-marginalia" if action == "exclude" else "owner-merged"
        ),
        "source_start": exclusion_start if action == "exclude" else None,
        "source_end": exclusion_end if action == "exclude" else None,
        "source_hash": (
            sha256_text(current.snapshot.output_html[exclusion_start:exclusion_end])
            if action == "exclude"
            else None
        ),
    }
    normalized_entry = _normalize_entry(entry)
    settings = _base_settings(current)
    settings["corrections"] = [*list(settings["corrections"]), normalized_entry]
    normalized_settings = normalize_correction_settings(settings)
    return _correct(current, normalized_settings, applied=len(settings["corrections"]) - 1)


def rebuild_corrected_plan(expected: TranslationSourcePlan) -> TranslationSourcePlan:
    if expected.planner_version != CORRECTED_BLOCK_PLANNER_VERSION:
        raise BlockContractError("correction-plan-version")
    settings = normalize_correction_settings(expected.planner_settings)
    from .block_planner import plan_document_blocks

    base = plan_document_blocks(
        expected.snapshot,
        project_id=expected.project_id,
        source_attestation=expected.source_attestation,
        source_language=expected.source_language,
        language_profile=expected.language_profile,
        settings=settings["base_planner_settings"],
        planner_version=str(settings["base_planner_version"]),
    )
    if base.plan_hash != settings["base_plan_hash"]:
        raise BlockContractError("correction-base-hash")
    return _correct(base, settings, applied=0).plan


def corrected_exclusion_spans(
    plan: TranslationSourcePlan,
) -> tuple[tuple[int, int], ...]:
    if getattr(plan, "planner_version", None) != CORRECTED_BLOCK_PLANNER_VERSION:
        return ()
    settings = normalize_correction_settings(plan.planner_settings)
    return tuple(
        (int(entry["source_start"]), int(entry["source_end"]))
        for entry in settings["corrections"]
        if entry["action"] == "exclude"
    )


def corrected_exclusions(
    plan: TranslationSourcePlan,
) -> tuple[tuple[int, int, str], ...]:
    """Return what replaces each excluded part of the source, in order.

    An excluded cell, term or definition stays as an empty element, so that the
    rest of its row or list keeps its place.
    """

    source = plan.snapshot.output_html
    result: list[tuple[int, int, str]] = []
    for start, end in sorted(
        corrected_exclusion_spans(plan), key=lambda span: (span[0], -span[1])
    ):
        if not 0 <= start < end <= len(source):
            raise BlockContractError("correction-exclude-source")
        if result and end <= result[-1][1]:
            continue
        kept = re.fullmatch(
            r"(?P<opening><\s*(?P<tag>[A-Za-z][A-Za-z0-9:_-]*)[^<>]*>).*"
            r"(?P<closing></\s*(?P=tag)\s*>)",
            source[start:end],
            re.DOTALL,
        )
        replacement = ""
        if kept is not None and kept.group("tag").lower() in _KEPT_WHEN_EMPTY:
            replacement = kept.group("opening") + kept.group("closing")
        result.append((start, end, replacement))
    return tuple(result)


def source_without_exclusions(plan: TranslationSourcePlan) -> str:
    """Return the source document as a corrected translation shows it."""

    source = plan.snapshot.output_html
    pieces: list[str] = []
    cursor = 0
    for start, end, kept in corrected_exclusions(plan):
        pieces.extend((source[cursor:start], kept))
        cursor = end
    pieces.append(source[cursor:])
    return "".join(pieces)


__all__ = [
    "CORRECTION_MESSAGES",
    "CORRECTION_SETTINGS_CONTRACT",
    "SUPPORTED_CORRECTION_ACTIONS",
    "CorrectionPlanResult",
    "build_successor_plan",
    "corrected_exclusion_spans",
    "corrected_exclusions",
    "normalize_correction_settings",
    "rebuild_corrected_plan",
    "source_without_exclusions",
]
