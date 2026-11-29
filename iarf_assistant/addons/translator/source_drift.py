"""Whether a project's source document changed after its snapshot was captured.

A project pins one immutable snapshot. Document Processor may later correct the
same document; this module compares the review revision recorded at capture
with the provider's current one. The result is advisory: it never changes a
project. A revision that was not compared is reported as ``unknown`` with a
reason instead of being guessed from timestamps, which capture itself advances.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Literal, Required, TypedDict

SOURCE_SYNC_CONTRACT = "translator-source-sync-state-v1"

SourceSyncStateName = Literal["current", "changed", "unknown", "unavailable"]
SourceSyncReason = Literal[
    "document_unavailable",
    "document_not_completed",
    "operation_active",
    "revision_not_recorded",
    "revision_unsupported",
    "review_schema_changed",
    "source_plan_pending",
    "source_plan_unreadable",
]


class SourceSyncState(TypedDict, total=False):
    contract: Required[str]
    state: Required[SourceSyncStateName]
    reason: SourceSyncReason
    captured_revision: str
    current_revision: str


def _text(mapping: Mapping[str, object] | None, key: str) -> str | None:
    if mapping is None:
        return None
    value = mapping.get(key)
    return value if isinstance(value, str) and value else None


def revision_recorded(captured_provenance: Mapping[str, object] | None) -> bool:
    """Whether the snapshot recorded a review revision that can be compared."""

    return (
        _text(captured_provenance, "review_revision") is not None
        and _text(captured_provenance, "review_schema") is not None
    )


def not_compared(reason: SourceSyncReason) -> SourceSyncState:
    """Report that no comparison was made, and why."""

    return {"contract": SOURCE_SYNC_CONTRACT, "state": "unknown", "reason": reason}


def source_sync_state(
    *,
    captured_provenance: Mapping[str, object] | None,
    current: Mapping[str, object] | None,
) -> SourceSyncState:
    """Compare the captured review revision with the provider's current one.

    ``captured_provenance`` is the active plan's stored source provenance.
    ``current`` is the provider's ``get_document_revision`` result, or ``None``
    when the document could not be read.
    """

    captured_revision = _text(captured_provenance, "review_revision")
    captured_schema = _text(captured_provenance, "review_schema")
    result: SourceSyncState = {"contract": SOURCE_SYNC_CONTRACT, "state": "unknown"}
    if captured_revision is not None:
        result["captured_revision"] = captured_revision
    if current is None:
        result["state"] = "unavailable"
        result["reason"] = "document_unavailable"
        return result
    current_revision = _text(current, "review_revision")
    if current_revision is None:
        result["state"] = "unavailable"
        result["reason"] = "document_not_completed"
        return result
    result["current_revision"] = current_revision
    if captured_revision is None or captured_schema is None:
        result["reason"] = "revision_not_recorded"
    elif captured_schema != _text(current, "review_schema"):
        result["reason"] = "review_schema_changed"
    elif captured_revision == current_revision:
        result["state"] = "current"
    else:
        result["state"] = "changed"
    return result


__all__ = [
    "SOURCE_SYNC_CONTRACT",
    "SourceSyncReason",
    "SourceSyncState",
    "SourceSyncStateName",
    "not_compared",
    "revision_recorded",
    "source_sync_state",
]
