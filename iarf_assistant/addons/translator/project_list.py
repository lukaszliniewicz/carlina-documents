"""A page of an owner's translation projects, each with its true state.

The stored status of a project follows its latest operation. It is "ready" once
the document is planned, before anything is translated, and "failed" after an
export that went wrong. The state here comes from the blocks instead.
"""

from __future__ import annotations

from typing import Any, Literal

from sqlalchemy import ColumnElement, and_, case, func, or_, select

from ...extensions import db
from .models import (
    TranslationOperation,
    TranslationProject,
    TranslationSegment,
    TranslationSourcePlan,
    TranslationSourcePlanActive,
    TranslationTargetBlockActive,
    TranslationTargetBlockRevision,
)
from .operations import ACTIVE_OPERATION_STATES

type ProjectState = Literal[
    "not_planned",
    "planning",
    "planned",
    "translating",
    "partly_translated",
    "translated",
    "completed",
    "in_progress",
]
# Names that agents used before the states had a fixed list.
_SEVERAL: dict[str, frozenset[str]] = {
    "completed": frozenset({"translated"}),
    "in_progress": frozenset({"planning", "translating", "partly_translated"}),
}
_PLANNING_KINDS = frozenset({"plan_document_blocks", "segment"})
_TRANSLATION_KINDS = frozenset(
    {"document_block_translate", "translate", "translate_segment"}
)
_DONE_SEGMENTS = frozenset({"approved", "human_approved"})
MAX_PAGE = 100


def _has_active(condition: ColumnElement[bool]) -> ColumnElement[bool]:
    return (
        select(TranslationOperation.id)
        .where(
            TranslationOperation.project_id == TranslationProject.id,
            TranslationOperation.state.in_(ACTIVE_OPERATION_STATES),
            condition,
        )
        .exists()
    )


def _segments(*conditions: ColumnElement[bool]) -> ColumnElement[int]:
    return (
        select(func.count())
        .select_from(TranslationSegment)
        .where(
            TranslationSegment.project_id == TranslationProject.id,
            TranslationSegment.merged_into_id.is_(None),
            *conditions,
        )
        .correlate(TranslationProject)
        .scalar_subquery()
    )


def _counts() -> tuple[ColumnElement[Any], ColumnElement[Any], ColumnElement[bool]]:
    """Count all units of a project, and the translated ones.

    A plan without any unit is a plan too: of a document that is all code, say.
    """

    blocks = (
        select(TranslationSourcePlan.block_count)
        .join(
            TranslationSourcePlanActive,
            TranslationSourcePlanActive.source_plan_id == TranslationSourcePlan.id,
        )
        .where(TranslationSourcePlanActive.project_id == TranslationProject.id)
        .correlate(TranslationProject)
        .scalar_subquery()
    )
    translated = (
        select(func.count())
        .select_from(TranslationTargetBlockActive)
        .join(
            TranslationSourcePlanActive,
            TranslationSourcePlanActive.source_plan_id
            == TranslationTargetBlockActive.source_plan_id,
        )
        .join(
            TranslationTargetBlockRevision,
            TranslationTargetBlockRevision.id
            == TranslationTargetBlockActive.revision_id,
        )
        .where(
            TranslationSourcePlanActive.project_id == TranslationProject.id,
            TranslationTargetBlockRevision.validation_state == "valid",
        )
        .correlate(TranslationProject)
        .scalar_subquery()
    )
    # Projects of the older engine have segments instead of a plan.
    done = _segments(TranslationSegment.status.in_(_DONE_SEGMENTS))
    return (
        func.coalesce(blocks, _segments()),
        case((blocks.is_(None), done), else_=translated),
        blocks.is_not(None),
    )


def project_page(
    owner_user_id: int,
    *,
    state: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[tuple[TranslationProject, dict[str, Any]]], bool]:
    """Return projects with their progress, and whether more follow them."""

    limit, offset = min(MAX_PAGE, max(1, limit)), max(0, offset)
    total, translated, has_plan = _counts()
    planning = TranslationOperation.kind.in_(_PLANNING_KINDS)
    translating = TranslationOperation.kind.in_(_TRANSLATION_KINDS)
    current = case(
        (_has_active(planning), "planning"),
        (_has_active(translating), "translating"),
        (and_(total == 0, ~has_plan), "not_planned"),
        (total == 0, "translated"),
        (translated == 0, "planned"),
        (translated < total, "partly_translated"),
        else_="translated",
    )
    query = select(
        TranslationProject,
        current.label("state"),
        total.label("total"),
        translated.label("translated"),
    ).where(TranslationProject.user_id == owner_user_id)
    if state is not None:
        query = query.where(
            or_(*(current == name for name in _SEVERAL.get(state, {state})))
        )
    rows = db.session.execute(
        query.order_by(
            TranslationProject.updated_at.desc(), TranslationProject.id.desc()
        )
        .offset(offset)
        .limit(limit + 1)
    ).all()
    page = [
        (
            row[0],
            {
                "state": row.state,
                "total_units": row.total,
                "translated_units": row.translated,
            },
        )
        for row in rows[:limit]
    ]
    return page, len(rows) > limit


__all__ = ["ProjectState", "project_page"]
