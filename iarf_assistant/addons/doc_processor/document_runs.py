"""Who may start, stop or replace the run of a document.

Starting a finished document again keeps its finished version in the settings of
the new run until that run completes. Cancelling the run brings it back.
"""

from __future__ import annotations

import hashlib
from collections.abc import Collection, Mapping
from copy import deepcopy
from typing import Any, Final, cast

from sqlalchemy import ColumnElement, CursorResult, update
from sqlalchemy.orm.attributes import flag_modified

from ...core.mcp_jobs import (
    MCP_NONTERMINAL_EXECUTION_STATUSES,
    McpWorkError,
    transition_execution,
)
from ...extensions import db
from ...models import McpExecution
from .models import DocumentMetadata, ProcessedDocument

FINISHED_VERSION: Final = "finished_version"
# The settings of an agent's run stay with its accepted pages. This says that a
# provider started on the document afterwards.
READ_BY_PROVIDER: Final = "read_by_provider"
FINISHED: Final = frozenset({"completed", "completed_with_errors"})
STARTABLE: Final = frozenset({"created", "error", "cancelled", "paused"})
RUNNING: Final = frozenset({"processing", "preparing_crop_review", "pausing"})
STOPPABLE: Final = RUNNING | {
    "suspended",
    "needs_cropping",
    "reviewing_images",
    "paused",
}
_PASSIVE_MODELS: Final = "carlina.passive."
_PLACEHOLDERS: Final = {
    "parsing_model": f"{_PASSIVE_MODELS}document",
    "metadata_model": f"{_PASSIVE_MODELS}document.metadata",
}
_MODEL_KEYS: Final = ("parsing_model", "metadata_model")
_COLUMNS: Any = cast(Any, DocumentMetadata).__table__.columns
_METADATA_FIELDS: Final = tuple(
    str(column.key)
    for column in _COLUMNS
    if column.key not in {"id", "document_id", "created_at", "updated_at"}
)


def _settings(document: ProcessedDocument) -> dict[str, Any]:
    stored: object = document.settings
    return cast(dict[str, Any], stored) if isinstance(stored, dict) else {}


def _digest(html: str | None) -> str:
    return hashlib.sha256((html or "").encode("utf-8")).hexdigest()


def _lock(document: ProcessedDocument, *conditions: ColumnElement[bool]) -> bool:
    """Take the write lock until the next commit if the conditions still hold."""

    with db.session.no_autoflush:
        result = db.session.execute(
            update(ProcessedDocument)
            .where(ProcessedDocument.id == document.id, *conditions)
            .values(
                status=ProcessedDocument.status, updated_at=ProcessedDocument.updated_at
            )
            .execution_options(synchronize_session=False)
        )
    if cast(CursorResult[Any], result).rowcount == 1:
        return True
    db.session.rollback()
    return False


def lock_unchanged(document: ProcessedDocument) -> bool:
    """Lock a document that nobody has changed since this session read it.

    Call it before changing the document. Of two requests that read the same
    state, only the first gets through.
    """

    return _lock(
        document,
        ProcessedDocument.status == document.status,
        ProcessedDocument.updated_at.is_not_distinct_from(document.updated_at),
    )


def lock_in_status(document: ProcessedDocument, statuses: Collection[str]) -> bool:
    """Lock a document and read it again if it has one of these statuses."""

    if not _lock(document, ProcessedDocument.status.in_(tuple(statuses))):
        return False
    db.session.refresh(document)
    return True


def lock_unless_finished(document: ProcessedDocument) -> bool:
    """Lock a document for a worker, unless its finished version is back."""

    if not _lock(document, ProcessedDocument.status.not_in(tuple(FINISHED))):
        return False
    db.session.refresh(document)
    return True


def _bound_execution(document: ProcessedDocument) -> McpExecution | None:
    """Return the unfinished MCP execution that this document belongs to."""

    execution_id = str(_settings(document).get("mcp_execution_id") or "")
    execution = db.session.get(McpExecution, execution_id) if execution_id else None
    if (
        execution is None
        or execution.owner_user_id != document.user_id
        or execution.addon_id != "doc_processor"
        or str(execution.resource_id) != str(document.id)
        or execution.status not in MCP_NONTERMINAL_EXECUTION_STATUSES
    ):
        return None
    return execution


def has_agent_run(document: ProcessedDocument) -> bool:
    return _bound_execution(document) is not None


def busy_reason(document: ProcessedDocument) -> str | None:
    """Say why a project run has to leave this document alone, if it has to."""

    if document.status == "needs_cropping":
        return "Skipped: this document is waiting for its crop review."
    if document.status == "reviewing_images":
        return "Skipped: this document is waiting for its picture review."
    if _bound_execution(document) is not None:
        return "Skipped: an agent is working on this document."
    if document.status in RUNNING or document.status in {"suspended", "finalizing"}:
        return "Skipped: this document is already being processed."
    return None


def keep_finished_version(
    document: ProcessedDocument, settings: dict[str, Any]
) -> None:
    """Add to the settings of a new run what cancelling it has to restore."""

    if document.status not in FINISHED or not document.output_html:
        return
    record: Any = document.metadata_record
    settings[FINISHED_VERSION] = {
        "status": document.status,
        "html_sha256": _digest(document.output_html),
        "settings": deepcopy(_settings(document)),
        "metadata": None
        if record is None
        else {key: deepcopy(getattr(record, key)) for key in _METADATA_FIELDS},
    }


def has_finished_version(document: ProcessedDocument) -> bool:
    kept: object = _settings(document).get(FINISHED_VERSION)
    return isinstance(kept, Mapping) and cast(Mapping[str, Any], kept).get(
        "html_sha256"
    ) == _digest(document.output_html)


def restore_finished_version(document: ProcessedDocument) -> bool:
    """Bring back the version that a run was going to replace; do not commit."""

    from .knowledge_adapter import sync_processed_document_source

    if not has_finished_version(document):
        return False
    # A failed attempt also marked the knowledge source of the document, and a
    # later attempt may have been stopped before it got there.
    failed = (
        document.status == "error"
        or _settings(document).get("knowledge_sync_status") == "failed"
    )
    kept = cast(dict[str, Any], _settings(document)[FINISHED_VERSION])
    document.status = str(kept["status"])
    document.error_message = None
    document.settings = deepcopy(cast(dict[str, Any], kept["settings"]))
    record: Any = document.metadata_record
    if record is not None and kept["metadata"] is not None:
        for key, value in cast(dict[str, Any], kept["metadata"]).items():
            setattr(record, key, deepcopy(value))
    flag_modified(document, "settings")
    if failed:
        sync_processed_document_source(document)
    return True


def release_execution(document: ProcessedDocument) -> None:
    """Cancel the MCP execution of a locked document; do not commit."""

    execution = _bound_execution(document)
    if execution is None:
        return
    try:
        transition_execution(execution, "cancelled")
    except McpWorkError as exc:
        if exc.code != "execution_conflict" or _bound_execution(document) is not None:
            raise
        # It ended by itself since it was read.
    settings = dict(_settings(document))
    settings["mcp_last_execution_id"] = execution.id
    for key in ("mcp_execution_id", "mcp_execution_mode"):
        settings.pop(key, None)
    document.settings = settings
    flag_modified(document, "settings")


def stop_document(document: ProcessedDocument, message: str) -> None:
    """End the run of a locked document; do not commit."""

    release_execution(document)
    if restore_finished_version(document):
        return
    document.settings = {**_settings(document), "progress_msg": message}
    document.status = "cancelled"
    flag_modified(document, "settings")


def uses_passive_models(settings: Mapping[str, Any] | None) -> bool:
    """Tell whether an agent's run left its placeholders instead of models."""

    return any(
        str((settings or {}).get(key) or "").startswith(_PASSIVE_MODELS)
        for key in _MODEL_KEYS
    )


def with_passive_models(settings: Mapping[str, Any]) -> dict[str, Any]:
    """Leave the models open, because an agent is going to read the pages."""

    values = {**settings, **_PLACEHOLDERS}
    values.pop("reasoning_snapshot", None)
    return values


def first_task(file_path: str, settings: Mapping[str, Any]) -> tuple[str | None, str]:
    """Return the first task of a document, if it has one, and its status then."""

    options = cast(dict[str, Any], settings.get("pdf_options") or {})
    if (
        file_path.lower().endswith(".pdf")
        and settings.get("engine_id", "auto") in {"auto", "llm_vision"}
        and not options.get("skip_cropping", False)
    ):
        if options.get("metadata_prepass", True):
            return "prepare_crop_review", "preparing_crop_review"
        return None, "needs_cropping"
    return "process_document", "processing"


def without_passive_models(
    settings: Mapping[str, Any] | None, default_model: str | None = None
) -> dict[str, Any]:
    """Read such placeholders as "no model chosen". Never store this for a
    suspended run: its settings are part of what resuming verifies."""

    values = deepcopy(dict(settings or {}))
    if not uses_passive_models(values):
        return values
    values.pop("reasoning_snapshot", None)
    for key in _MODEL_KEYS:
        if str(values.get(key) or "").startswith(_PASSIVE_MODELS):
            values[key] = default_model
    return values


def keep_chosen_models(
    before: Mapping[str, Any] | None, after: Mapping[str, Any]
) -> dict[str, Any]:
    """Return a passive parser's settings with the models of the document."""

    values = dict(after)
    for key in (*_MODEL_KEYS, "reasoning_snapshot"):
        if key in (before or {}):
            values[key] = (before or {})[key]
        else:
            values.pop(key, None)
    return values
