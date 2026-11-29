"""Invocation-scoped, source-only indexes for immutable translation plans.

These are disposable assembly accelerators, never durable evidence. No target
pointer, glossary, dossier or owner authorization result belongs in this cache.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from functools import wraps
import logging
from time import perf_counter
from typing import cast

from .block_contract import TranslationBlock, TranslationSourcePlan

BLOCK_MAP_INDEX_NAME = "block-map-v1"


@dataclass(slots=True)
class _SourceIndexScope:
    plan: TranslationSourcePlan
    values: dict[str, object] = field(default_factory=dict)
    hits: int = 0


_scope: ContextVar[_SourceIndexScope | None] = ContextVar(
    "translator_source_index_scope",
    default=None,
)
_shared_scopes: ContextVar[tuple[_SourceIndexScope, ...]] = ContextVar(
    "translator_shared_source_index_scopes",
    default=(),
)


def _scope_for(plan: object) -> _SourceIndexScope | None:
    scope = _scope.get()
    if scope is not None and scope.plan is plan:
        return scope
    for shared in _shared_scopes.get():
        if shared.plan is plan:
            return shared
    return None


@contextmanager
def shared_source_indexes(*plans: TranslationSourcePlan) -> Iterator[None]:
    """Share pure indexes of several plans through one call.

    A source-plan correction reads its predecessor plan and writes its
    successor block by block, so neither fits a single keyword-plan scope.
    The same rules apply: only the same frozen DTO objects share an index,
    and nothing is retained after the block exits, even after an exception.
    """

    scopes = tuple(
        _SourceIndexScope(plan)
        for plan in plans
        if isinstance(plan, TranslationSourcePlan) and _scope_for(plan) is None
    )
    token = _shared_scopes.set(_shared_scopes.get() + scopes)
    try:
        yield
    finally:
        _shared_scopes.reset(token)


def reuse_source_indexes[**P, R](function: Callable[P, R]) -> Callable[P, R]:
    """Share pure indexes through one keyword-plan assembly call.

    Only the same frozen DTO object can share an index. Nested calls using
    another plan get a separate scope, restored even after an exception. No
    plaintext or ORM object is retained beyond the outer assembly invocation.
    """

    @wraps(function)
    def scoped(*args: P.args, **kwargs: P.kwargs) -> R:
        plan = kwargs.get("plan")
        if not isinstance(plan, TranslationSourcePlan) or _scope_for(plan) is not None:
            return function(*args, **kwargs)
        scope = _SourceIndexScope(plan)
        token = _scope.set(scope)
        started = perf_counter()
        try:
            return function(*args, **kwargs)
        finally:
            _scope.reset(token)
            logging.getLogger(__name__).debug(
                "Translator assembly timing function=%s blocks=%d elapsed_ms=%.3f indexes=%d hits=%d",
                function.__name__,
                len(plan.blocks),
                (perf_counter() - started) * 1000,
                len(scope.values),
                scope.hits,
            )

    return scoped


def source_index[T](
    plan: TranslationSourcePlan,
    name: str,
    build: Callable[[], T],
) -> T:
    """Reuse a source-only value; unscoped callers simply compute it afresh."""
    scope = _scope_for(plan)
    if scope is None:
        return build()
    if name not in scope.values:
        scope.values[name] = build()
    else:
        scope.hits += 1
    return cast(T, scope.values[name])


def plan_block_map(plan: TranslationSourcePlan) -> dict[str, TranslationBlock]:
    """Every block of ``plan`` by ID, built once per scope."""

    return source_index(
        plan,
        BLOCK_MAP_INDEX_NAME,
        lambda: {block.id: block for block in plan.blocks},
    )


def plan_block(
    plan: TranslationSourcePlan, block_id: object
) -> TranslationBlock | None:
    """The block of ``plan`` with this ID, or ``None``.

    Inside a scope it is one lookup in the shared block map; outside one it
    scans the plan, which is cheaper than building a map for one lookup.
    """

    if not isinstance(block_id, str):
        return None
    if _scope_for(plan) is None:
        return next((block for block in plan.blocks if block.id == block_id), None)
    return plan_block_map(plan).get(block_id)
