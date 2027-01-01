"""Frozen active-target coverage for literal translate-remaining operations."""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping
from typing import cast

from sqlalchemy import and_

from ...extensions import db
from .block_contract import BlockContractError
from .block_persistence import rehydrate_source_plan
from .models import (
    TranslationAlignmentRevision,
    TranslationSourcePlan,
    TranslationTargetAlignmentActive,
    TranslationTargetBlockActive,
    TranslationTargetBlockRevision,
)
from .rehydration_cache import TranslationRehydrationCache
from .target_persistence import rehydrate_target_revision, verify_active_pair

PROTECTED_TARGETS_CONTRACT_VERSION = "translator-protected-targets-v1"
MAX_PROTECTED_TARGETS = 50_000
TRANSLATION_SCOPE_CONTRACT_VERSION = "translator-translation-scope-v1"
TRANSLATION_SCOPE_MODES = frozenset({"pending", "explicit"})
_HASH_CHARS = frozenset("0123456789abcdef")
_TARGET_KEYS = frozenset(
    {"block_id", "revision_id", "revision_record_hash", "version", "pair_receipt"}
)


def _fail(code: str = "block-continuation-invalid") -> BlockContractError:
    return BlockContractError(code)


def _identifier(value: object, *, maximum: int = 128) -> str:
    if (
        not isinstance(value, str)
        or not value
        or value != value.strip()
        or len(value) > maximum
        or not value.isprintable()
    ):
        raise _fail()
    return value


def _digest(value: object) -> str:
    if (
        not isinstance(value, str)
        or len(value) != 64
        or any(character not in _HASH_CHARS for character in value)
    ):
        raise _fail()
    return value


def normalize_protected_targets(value: object) -> dict[str, object]:
    """Return the sole canonical JSON shape accepted by the workflow config."""

    if not isinstance(value, Mapping) or set(value) != {
        "contract_version",
        "targets",
    }:
        raise _fail()
    if value.get("contract_version") != PROTECTED_TARGETS_CONTRACT_VERSION:
        raise _fail()
    raw_targets = value.get("targets")
    if not isinstance(raw_targets, list) or len(raw_targets) > MAX_PROTECTED_TARGETS:
        raise _fail()
    targets: list[dict[str, object]] = []
    seen: set[str] = set()
    for raw in raw_targets:
        if not isinstance(raw, Mapping) or set(raw) != _TARGET_KEYS:
            raise _fail()
        block_id = _identifier(raw.get("block_id"))
        if block_id in seen:
            raise _fail()
        seen.add(block_id)
        revision_id = _identifier(raw.get("revision_id"), maximum=36)
        version = raw.get("version")
        if not isinstance(version, int) or isinstance(version, bool) or version < 1:
            raise _fail()
        targets.append(
            {
                "block_id": block_id,
                "revision_id": revision_id,
                "revision_record_hash": _digest(raw.get("revision_record_hash")),
                "version": version,
                "pair_receipt": _digest(raw.get("pair_receipt")),
            }
        )
    return {
        "contract_version": PROTECTED_TARGETS_CONTRACT_VERSION,
        "targets": targets,
    }


def normalize_translation_scope(value: object) -> dict[str, object]:
    """Return the exact block scope frozen for one translation operation."""

    if not isinstance(value, Mapping) or set(value) != {
        "contract_version",
        "mode",
        "block_ids",
    }:
        raise _fail("block-translation-scope")
    if value.get("contract_version") != TRANSLATION_SCOPE_CONTRACT_VERSION:
        raise _fail("block-translation-scope")
    mode = value.get("mode")
    raw_block_ids = value.get("block_ids")
    if mode not in TRANSLATION_SCOPE_MODES or not isinstance(raw_block_ids, list):
        raise _fail("block-translation-scope")
    if len(raw_block_ids) > MAX_PROTECTED_TARGETS:
        raise _fail("block-translation-scope")
    block_ids = [_identifier(item) for item in raw_block_ids]
    if len(set(block_ids)) != len(block_ids):
        raise _fail("block-translation-scope")
    if (mode == "pending" and block_ids) or (mode == "explicit" and not block_ids):
        raise _fail("block-translation-scope")
    return {
        "contract_version": TRANSLATION_SCOPE_CONTRACT_VERSION,
        "mode": mode,
        "block_ids": block_ids,
    }


def snapshot_protected_targets(source_plan: TranslationSourcePlan) -> dict[str, object]:
    """Freeze every currently active, verified target in source-block order."""

    plan = rehydrate_source_plan(source_plan)
    pointers = {
        pointer.block_id: pointer
        for pointer in TranslationTargetBlockActive.query.populate_existing()
        .filter_by(source_plan_id=source_plan.id)
        .all()
    }
    alignment_pointers = {
        pointer.block_id: pointer
        for pointer in TranslationTargetAlignmentActive.query.populate_existing()
        .filter_by(source_plan_id=source_plan.id)
        .all()
    }
    revisions = (
        {
            row.id: row
            for row in TranslationTargetBlockRevision.query.populate_existing()
            .filter(
                TranslationTargetBlockRevision.id.in_(
                    [pointer.revision_id for pointer in pointers.values()]
                )
            )
            .all()
        }
        if pointers
        else {}
    )
    alignments = (
        {
            row.id: row
            for row in TranslationAlignmentRevision.query.populate_existing()
            .filter(
                TranslationAlignmentRevision.id.in_(
                    [
                        pointer.alignment_revision_id
                        for pointer in alignment_pointers.values()
                    ]
                )
            )
            .all()
        }
        if alignment_pointers
        else {}
    )
    verification_cache = TranslationRehydrationCache()
    block_ids = {block.id for block in plan.blocks}
    if not set(pointers).issubset(block_ids):
        raise _fail("block-continuation-owner")
    targets: list[dict[str, object]] = []
    for block in plan.blocks:
        pointer = pointers.get(block.id)
        if pointer is None:
            continue
        alignment_pointer = alignment_pointers.get(block.id)
        revision = revisions.get(pointer.revision_id)
        alignment = (
            None
            if alignment_pointer is None
            else alignments.get(alignment_pointer.alignment_revision_id)
        )
        if alignment_pointer is None or revision is None or alignment is None:
            raise _fail("block-continuation-pair")
        verify_active_pair(
            pointer,
            alignment_pointer,
            revision=revision,
            alignment=alignment,
        )
        rehydrate_target_revision(
            revision,
            source_plan,
            verified_plan=plan,
            verification_cache=verification_cache,
        )
        if revision.block_id != block.id or revision.source_plan_id != source_plan.id:
            raise _fail("block-continuation-owner")
        targets.append(
            {
                "block_id": block.id,
                "revision_id": revision.id,
                "revision_record_hash": revision.revision_record_hash,
                "version": pointer.version,
                "pair_receipt": pointer.pair_receipt,
            }
        )
    return normalize_protected_targets(
        {
            "contract_version": PROTECTED_TARGETS_CONTRACT_VERSION,
            "targets": targets,
        }
    )


def _targets_in_use(source_plan: TranslationSourcePlan) -> dict[str, dict[str, object]]:
    """Read which pairs are in use, without the texts that they stand for."""

    target, pair, revision = (
        TranslationTargetBlockActive,
        TranslationTargetAlignmentActive,
        TranslationTargetBlockRevision,
    )
    rows = (
        db.session.query(
            target.block_id,
            target.revision_id,
            revision.revision_record_hash,
            target.version,
            target.pair_receipt,
        )
        .join(
            pair,
            and_(
                pair.source_plan_id == target.source_plan_id,
                pair.block_id == target.block_id,
                pair.revision_id == target.revision_id,
                pair.version == target.version,
            ),
        )
        .join(
            revision,
            and_(
                revision.id == target.revision_id,
                revision.source_plan_id == target.source_plan_id,
                revision.block_id == target.block_id,
            ),
        )
        .filter(target.source_plan_id == source_plan.id)
    )
    return {row.block_id: dict(row._mapping) for row in rows}


def freeze_protected_targets(
    source_plan: TranslationSourcePlan,
) -> Callable[[], dict[str, object]]:
    """Verify the targets in use, and return what hands them to a new operation.

    Verifying a long translation takes seconds, so it happens before the operation
    takes the writer. Only if somebody edited a block in between is it repeated.
    """

    frozen = snapshot_protected_targets(source_plan)

    def confirmed() -> dict[str, object]:
        if _by_block(frozen) == _targets_in_use(source_plan):
            return frozen
        return snapshot_protected_targets(source_plan)

    return confirmed


def _by_block(material: Mapping[str, object]) -> dict[str, dict[str, object]]:
    targets = cast(list[dict[str, object]], material["targets"])
    return {str(item["block_id"]): item for item in targets}


def verify_protected_targets(
    source_plan: TranslationSourcePlan,
    value: object,
    *,
    to_replace: Collection[str] = (),
) -> frozenset[str]:
    """Make sure the frozen pairs are still in use, and return their block IDs.

    The blocks ``to_replace`` are the ones that the operation translates again. A
    run that goes on after its first window finds its own work there.

    Their texts were verified when they were frozen, and neither a revision nor its
    receipt can change afterwards. Whatever uses a text verifies it again.
    """

    plan = rehydrate_source_plan(source_plan)
    protected = _by_block(normalize_protected_targets(value))
    if not {block.id for block in plan.blocks}.issuperset(protected):
        raise _fail("block-continuation-owner")
    protected = {key: item for key, item in protected.items() if key not in to_replace}
    if protected:
        in_use = _targets_in_use(source_plan)
        if any(in_use.get(block_id) != item for block_id, item in protected.items()):
            raise _fail("block-continuation-drift")
    return frozenset(protected)


__all__ = [
    "PROTECTED_TARGETS_CONTRACT_VERSION",
    "TRANSLATION_SCOPE_CONTRACT_VERSION",
    "freeze_protected_targets",
    "normalize_protected_targets",
    "normalize_translation_scope",
    "snapshot_protected_targets",
    "verify_protected_targets",
]
