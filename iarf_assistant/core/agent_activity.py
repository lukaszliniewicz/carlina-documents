"""Tell the owner of a document or a project what its external agent is doing."""

from __future__ import annotations

from typing import TYPE_CHECKING, Final, Literal, TypedDict

from sqlalchemy import func

from ..models import McpExecution, McpWorkItem, db
from .mcp_jobs import MCP_ACTIVE_EXECUTION_STATUSES
from .utc import as_utc, utc_iso, utc_now

if TYPE_CHECKING:
    from collections.abc import Iterable
    from datetime import datetime

_OPEN: Final = ("pending", "leased")


class AgentActivity(TypedDict):
    """The state of an agent's run.

    ``waiting``: an agent has to take the next packet. ``working``: an agent holds
    one. ``preparing``: the program itself is busy with the run.
    """

    state: Literal["waiting", "working", "preparing"]
    last_activity_at: str | None


def agent_activity(
    owner_user_id: int, addon_id: str, resource_ids: Iterable[str] | None = None
) -> dict[str, AgentActivity]:
    """Describe the active agent runs of an owner, by document or project."""

    runs = db.session.query(McpExecution.id, McpExecution.resource_id).filter(
        McpExecution.owner_user_id == owner_user_id,
        McpExecution.addon_id == addon_id,
        McpExecution.mode == "passive",
        McpExecution.status.in_(MCP_ACTIVE_EXECUTION_STATUSES),
    )
    if resource_ids is not None:
        runs = runs.filter(McpExecution.resource_id.in_(tuple(resource_ids)))
    resources = {
        run: str(resource) for run, resource in runs.order_by(McpExecution.created_at)
    }
    if not resources:
        return {}
    rows = (
        db.session.query(
            McpWorkItem.execution_id,
            McpWorkItem.state,
            func.max(McpWorkItem.lease_expires_at),
            func.max(McpWorkItem.leased_at),
            func.max(McpWorkItem.completed_at),
        )
        .filter(McpWorkItem.execution_id.in_(tuple(resources)))
        .group_by(McpWorkItem.execution_id, McpWorkItem.state)
    )
    now = utc_now()
    held: set[str] = set()
    is_open: set[str] = set()
    latest: dict[str, datetime] = {}
    for run, state, expires, leased, completed in rows:
        if state in _OPEN:
            is_open.add(run)
        if state == "leased" and as_utc(expires) > now:
            held.add(run)
        times = [as_utc(value) for value in (leased, completed) if value is not None]
        if times:
            latest[run] = max(*times, latest.get(run, times[0]))
    return {
        resource: {
            "state": "working"
            if run in held
            else "waiting"
            if run in is_open
            else "preparing",
            "last_activity_at": utc_iso(latest[run]) if run in latest else None,
        }
        for run, resource in resources.items()
    }


__all__ = ["AgentActivity", "agent_activity"]
