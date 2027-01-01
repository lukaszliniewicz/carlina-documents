"""Indexes of an immutable source plan, built once and kept with the plan.

They only speed up assembly and are never durable evidence. They hold what follows
from the plan alone: no translation, glossary, dossier or permission belongs here.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import cast

from .block_contract import TranslationBlock, TranslationSourcePlan

BLOCK_MAP_INDEX_NAME = "block-map-v1"


def source_index[T](
    plan: TranslationSourcePlan,
    name: str,
    build: Callable[[], T],
) -> T:
    """Return an index of this very plan object, and build it at the first use."""

    if name not in plan.indexes:
        plan.indexes[name] = build()
    return cast("T", plan.indexes[name])


def plan_block_map(plan: TranslationSourcePlan) -> dict[str, TranslationBlock]:
    """Every block of ``plan`` by ID."""

    return source_index(
        plan,
        BLOCK_MAP_INDEX_NAME,
        lambda: {block.id: block for block in plan.blocks},
    )


def plan_block(
    plan: TranslationSourcePlan, block_id: object
) -> TranslationBlock | None:
    """The block of ``plan`` with this ID, or ``None``."""

    return plan_block_map(plan).get(block_id) if isinstance(block_id, str) else None
