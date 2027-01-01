from __future__ import annotations

import logging
import uuid
from copy import deepcopy
from pathlib import Path
from typing import Any

from sqlalchemy.orm.attributes import flag_modified

from carlina.core.utc import utc_now_db
from iarf_assistant.core.upload_paths import resolve_upload_reference, uploads_root
from iarf_assistant.extensions import db

from .document_runs import (
    FINISHED,
    STOPPABLE,
    busy_reason,
    has_agent_run,
    lock_in_status,
    lock_unchanged,
    stop_document,
)
from .intake import build_effective_settings as _build_effective_settings
from .models import ProcessedDocument, ProjectRun, ProjectRunDocument

logger = logging.getLogger(__name__)
ACTIVE_STATUSES = {"scheduling", "preparing_crop_review", "processing"}
MANUAL_STATUSES = {"needs_cropping", "reviewing_images"}
TERMINAL_STATUSES = {"completed", "error", "cancelled"}
ENDED_RUNS = {"completed", "completed_with_errors", "cancelled"}
MAX_PROJECT_CONCURRENCY = 10
SOURCE_MISSING_ERROR = "Source file missing."
# What a run decides about a document when it is created. Everything else in the
# settings belongs to the document and may have changed by the time it is its turn.
RUN_CONFIGURATION = (
    "engine_id",
    "requested_engine_id",
    "engine_options",
    "parsing_model",
    "metadata_model",
    "reasoning_snapshot",
    "processing_profile",
    "pdf_options",
    "crop_box",
    "crop_boxes",
)
PROJECT_SCHEDULER_LEASE_SECONDS = 30.0
PROJECT_SCHEDULER_SIGNAL_SECONDS = 30.0


def build_effective_settings(
    document_settings: dict | None,
    overrides: dict | None = None,
    *,
    user=None,
) -> dict:
    """Compatibility export for the shared project settings contract."""

    return _build_effective_settings(document_settings, overrides, user=user)


def clear_project_document_activity(document: ProcessedDocument):
    if not isinstance(document.settings, dict):
        return
    document.settings.pop("active_project_run_document_id", None)
    document.settings.pop("active_job_id", None)
    document.settings.pop("progress", None)
    document.settings.pop("progress_msg", None)
    flag_modified(document, "settings")


def clear_project_document_job(document: ProcessedDocument):
    if not isinstance(document.settings, dict):
        return
    if "active_job_id" not in document.settings:
        return
    document.settings.pop("active_job_id", None)
    flag_modified(document, "settings")


def _initial_task(entry: ProjectRunDocument) -> tuple[str, str]:
    document = entry.document
    settings = entry.effective_settings or {}
    engine_id = settings.get("engine_id", "auto")
    pdf_options = settings.get("pdf_options") or {}
    is_pdf = str(document.file_path).lower().endswith(".pdf")
    crop_review = is_pdf and engine_id in {"auto", "llm_vision"} and not pdf_options.get("skip_cropping", False)
    if crop_review and pdf_options.get("metadata_prepass", True):
        return "prepare_crop_review", "preparing_crop_review"
    if crop_review:
        return "", "needs_cropping"
    return "process_document", "processing"


def _document_source_path(document: ProcessedDocument) -> Path | None:
    """Resolve a document source using the canonical, mutable uploads root."""
    try:
        source_path = resolve_upload_reference(
            document.file_path,
            uploads_dir=uploads_root(),
        )
    except (OSError, RuntimeError, TypeError, ValueError):
        return None
    if source_path is None or not source_path.is_file():
        return None
    return source_path


def _mark_source_missing(entry: ProjectRunDocument, document: ProcessedDocument | None = None):
    """Close a stale queue entry without leaving document activity markers behind."""
    entry.status = "error"
    entry.error_message = SOURCE_MISSING_ERROR
    entry.job_id = None
    entry.completed_at = utc_now_db()
    if document is not None:
        clear_project_document_activity(document)
    db.session.commit()


def skip_entry(entry: ProjectRunDocument, reason: str | None):
    """Close an entry whose document is finished or has to be left alone."""

    entry.status = "cancelled" if reason else "completed"
    entry.error_message = reason
    entry.job_id = None
    entry.completed_at = utc_now_db()


def _dispatch_settings(entry: ProjectRunDocument, document: ProcessedDocument) -> dict:
    """Apply the run's configuration to the settings the document has now."""

    chosen = entry.effective_settings or {}
    settings = deepcopy(document.settings or {})
    for key in RUN_CONFIGURATION:
        if key in chosen:
            settings[key] = deepcopy(chosen[key])
        else:
            settings.pop(key, None)
    settings["active_project_run_document_id"] = entry.id
    return settings


def _restore_dispatch_snapshot(
    entry: ProjectRunDocument,
    document: ProcessedDocument,
    *,
    dispatched: str,
    entry_status: str,
    entry_started_at,
    entry_completed_at,
    entry_error_message,
    entry_job_id,
    document_status: str,
    document_settings: dict | None,
    document_error_message,
):
    """Undo an unqueued dispatch mutation after losing scheduler ownership.

    An entry that has left the status it was dispatched with was stopped or taken
    over meanwhile, and so is a document that no longer works for it.
    """

    restored = ProjectRunDocument.query.filter_by(
        id=entry.id, status=dispatched
    ).update(
        {
            "status": entry_status,
            "started_at": entry_started_at,
            "completed_at": entry_completed_at,
            "error_message": entry_error_message,
            "job_id": entry_job_id,
        }
    )
    if restored != 1:
        db.session.rollback()
        return
    # Nobody else can write from here to the commit.
    db.session.refresh(document)
    working_for = (document.settings or {}).get("active_project_run_document_id")
    if document.status == dispatched and working_for == entry.id:
        document.status = document_status
        document.settings = deepcopy(document_settings)
        document.error_message = document_error_message
        flag_modified(document, "settings")
    db.session.commit()


def refresh_project_run(run_id: str) -> ProjectRun | None:
    run = db.session.get(ProjectRun, run_id)
    if not run:
        return None

    statuses = [entry.status for entry in run.documents]
    now = utc_now_db()
    # The documents of a run can be deleted, and then nothing is left to wait for.
    if all(status in TERMINAL_STATUSES for status in statuses):
        if run.stop_requested:
            run.status = "cancelled"
        elif any(status == "error" for status in statuses):
            run.status = "completed_with_errors"
        else:
            run.status = "completed"
        run.completed_at = run.completed_at or now
    elif run.stop_requested:
        run.status = "stopping"
    elif run.pause_requested and not any(status in ACTIVE_STATUSES for status in statuses):
        run.status = "paused"
    elif any(status in ACTIVE_STATUSES for status in statuses):
        run.status = "running"
    elif any(status in MANUAL_STATUSES for status in statuses):
        run.status = "waiting_for_review"
    else:
        run.status = "queued"
    db.session.commit()
    return run


def active_runs_of(document: ProcessedDocument) -> list[str]:
    """Return the unfinished project runs that a document belongs to."""

    rows = (
        db.session.query(ProjectRunDocument.run_id)
        .join(ProjectRun)
        .filter(
            ProjectRunDocument.document_id == document.id,
            ProjectRun.status.not_in(ENDED_RUNS),
        )
        .distinct()
    )
    return [run_id for (run_id,) in rows]


def stop_project_run(run: ProjectRun, task_queue, *, requested_by: int) -> ProjectRun | None:
    """End a run, whatever its documents wait for.

    Stopping again also ends a run that an earlier version left behind.
    """

    run_id = run.id
    run.stop_requested = True
    run.pause_requested = False
    # The scheduler and the workers of this run see it from here on.
    db.session.commit()
    for entry in ProjectRunDocument.query.filter_by(run_id=run_id).all():
        if entry.status not in TERMINAL_STATUSES:
            _stop_entry(entry, task_queue, requested_by=requested_by)
    return refresh_project_run(run_id)


def _stop_entry(entry: ProjectRunDocument, task_queue, *, requested_by: int) -> None:
    document: Any = entry.document
    if entry.job_id:
        try:
            task_queue.request_cancel(
                entry.job_id,
                requested_by=requested_by,
                reason="User requested project stop",
            )
        except Exception:
            # Its worker finds the document stopped.
            logger.warning("Unable to signal job %s.", entry.job_id, exc_info=True)
    if document is not None and entry.status == "queued":
        # It has no claim yet on a document that others work on.
        if (
            document.status not in FINISHED
            and busy_reason(document) is None
            and lock_unchanged(document)
        ):
            document.status = "cancelled"
    elif document is not None:
        if lock_in_status(document, STOPPABLE):
            working_for = (document.settings or {}).get("active_project_run_document_id")
            if working_for in {None, entry.id} and not has_agent_run(document):
                clear_project_document_activity(document)
                stop_document(document, "Stopped with the project run.")
        elif document.status == "finalizing":
            # Its worker is storing the finished text and ends the entry itself.
            return
    entry.status = "completed" if document is not None and document.status in FINISHED else "cancelled"
    entry.job_id = None
    entry.completed_at = utc_now_db()
    db.session.commit()


def schedule_project_run(run_id: str, task_queue) -> ProjectRun | None:
    cache = getattr(task_queue, "cache", None)
    lock_key = f"project_schedule_lock:{run_id}"
    signal_key = f"project_schedule_wake:{run_id}"
    lock_token = uuid.uuid4().hex
    lock_store = (
        cache
        if cache is not None
        and callable(getattr(cache, "acquire_or_signal", None))
        and callable(getattr(cache, "heartbeat", None))
        and callable(getattr(cache, "renew_or_release", None))
        and callable(getattr(cache, "delete_if_value", None))
        else None
    )
    if lock_store is None:
        return _schedule_project_run_unlocked(run_id, task_queue)
    try:
        acquisition = lock_store.acquire_or_signal(
            lock_key,
            lock_token,
            expire=PROJECT_SCHEDULER_LEASE_SECONDS,
            signal_key=signal_key,
            signal_expire=PROJECT_SCHEDULER_SIGNAL_SECONDS,
        )
    except Exception:
        logger.warning(
            "Unable to acquire project scheduler lock for run %s.",
            run_id,
            exc_info=True,
        )
        return refresh_project_run(run_id)
    if acquisition != "acquired":
        return refresh_project_run(run_id)

    rerun_requested = False
    ownership_lost = False

    def heartbeat() -> bool:
        nonlocal ownership_lost, rerun_requested
        lease_state, demand_consumed = lock_store.heartbeat(
            lock_key,
            lock_token,
            expire=PROJECT_SCHEDULER_LEASE_SECONDS,
            signal_key=signal_key,
            signal_expire=PROJECT_SCHEDULER_SIGNAL_SECONDS,
        )
        if lease_state != "owned":
            ownership_lost = True
            return False
        rerun_requested = rerun_requested or demand_consumed
        return True

    try:
        while True:
            rerun_requested = False
            result = _schedule_project_run_unlocked(run_id, task_queue, heartbeat=heartbeat)
            if ownership_lost:
                return result
            if rerun_requested:
                continue
            lease_state = lock_store.renew_or_release(
                lock_key,
                lock_token,
                expire=PROJECT_SCHEDULER_LEASE_SECONDS,
                signal_key=signal_key,
                signal_expire=PROJECT_SCHEDULER_SIGNAL_SECONDS,
            )
            if lease_state != "signaled":
                return result
    except Exception:
        try:
            lock_store.delete_if_value(lock_key, lock_token)
        except Exception:
            logger.warning(
                "Unable to clean up project scheduler lock for run %s.",
                run_id,
                exc_info=True,
            )
        raise


def _schedule_project_run_unlocked(run_id: str, task_queue, heartbeat=None) -> ProjectRun | None:
    run = db.session.get(ProjectRun, run_id)
    if not run:
        return None
    if run.pause_requested or run.stop_requested or run.status in ENDED_RUNS:
        return refresh_project_run(run_id)

    active_count = ProjectRunDocument.query.filter(
        ProjectRunDocument.run_id == run.id,
        ProjectRunDocument.status.in_(ACTIVE_STATUSES),
    ).count()
    concurrency_limit = max(1, min(MAX_PROJECT_CONCURRENCY, int(run.concurrency_limit or 1)))
    slots = max(0, concurrency_limit - active_count)
    if not slots:
        return refresh_project_run(run_id)

    attempts_remaining = ProjectRunDocument.query.filter_by(run_id=run.id, status="queued").count()
    while slots > 0 and attempts_remaining > 0:
        candidate = (
            ProjectRunDocument.query.filter_by(run_id=run.id, status="queued")
            .order_by(ProjectRunDocument.position.asc())
            .first()
        )
        if not candidate:
            break
        attempts_remaining -= 1

        if heartbeat is not None and not heartbeat():
            return refresh_project_run(run_id)

        original_entry_status = candidate.status
        original_entry_started_at = candidate.started_at
        original_entry_completed_at = candidate.completed_at
        original_entry_error_message = candidate.error_message
        original_entry_job_id = candidate.job_id
        candidate_document: Any = candidate.document
        original_document_status = candidate_document.status if candidate_document else "created"
        original_document_settings = deepcopy(candidate_document.settings) if candidate_document else None
        original_document_error = candidate_document.error_message if candidate_document else None

        # Preflight before claiming the entry.  A project can outlive its
        # uploaded source, and claiming a stale entry only creates a state
        # that can never be serviced.
        if candidate_document is None or _document_source_path(candidate_document) is None:
            _mark_source_missing(candidate, candidate_document)
            continue
        busy = busy_reason(candidate_document)
        if busy or candidate_document.status in FINISHED:
            skip_entry(candidate, busy)
            db.session.commit()
            continue

        if heartbeat is not None and not heartbeat():
            return refresh_project_run(run_id)

        claimed = ProjectRunDocument.query.filter_by(id=candidate.id, status="queued").update(
            {"status": "scheduling", "started_at": candidate.started_at or utc_now_db()}
        )
        db.session.commit()
        if claimed != 1:
            continue

        if heartbeat is not None and not heartbeat():
            entry = db.session.get(ProjectRunDocument, candidate.id)
            if entry is not None and entry.document is not None:
                _restore_dispatch_snapshot(
                    entry,
                    entry.document,
                    dispatched="scheduling",
                    entry_status=original_entry_status,
                    entry_started_at=original_entry_started_at,
                    entry_completed_at=original_entry_completed_at,
                    entry_error_message=original_entry_error_message,
                    entry_job_id=original_entry_job_id,
                    document_status=original_document_status,
                    document_settings=original_document_settings,
                    document_error_message=original_document_error,
                )
            return refresh_project_run(run_id)

        db.session.refresh(run)
        entry: Any = db.session.get(ProjectRunDocument, candidate.id)
        if run.stop_requested or run.pause_requested:
            entry.status = "cancelled" if run.stop_requested else "queued"
            if run.stop_requested:
                entry.completed_at = utc_now_db()
            db.session.commit()
            break
        document = entry.document
        # The source may disappear after the claim (for example, cleanup of
        # an upload racing with the scheduler).  Fence every subsequent state
        # transition on a fresh canonical-file check.
        if document is None or _document_source_path(document) is None:
            _mark_source_missing(entry, document)
            continue

        if heartbeat is not None and not heartbeat():
            _restore_dispatch_snapshot(
                entry,
                document,
                dispatched="scheduling",
                entry_status=original_entry_status,
                entry_started_at=original_entry_started_at,
                entry_completed_at=original_entry_completed_at,
                entry_error_message=original_entry_error_message,
                entry_job_id=original_entry_job_id,
                document_status=original_document_status,
                document_settings=original_document_settings,
                document_error_message=original_document_error,
            )
            return refresh_project_run(run_id)

        if document.status != original_document_status or not lock_unchanged(document):
            # Somebody else took the document. Look at the entry once more.
            entry = db.session.get(ProjectRunDocument, candidate.id)
            entry.status = "queued"
            db.session.commit()
            attempts_remaining += 1
            continue
        # Nobody else can write from here to the commit. The run may have been
        # stopped since it was read above, and then this entry has ended.
        db.session.refresh(entry)
        if entry.status != "scheduling":
            db.session.rollback()
            continue
        document.settings = _dispatch_settings(entry, document)
        task_name, status = _initial_task(entry)
        entry.status = status
        document.status = status
        document.error_message = None
        flag_modified(document, "settings")
        db.session.commit()

        if heartbeat is not None and not heartbeat():
            _restore_dispatch_snapshot(
                entry,
                document,
                dispatched=status,
                entry_status=original_entry_status,
                entry_started_at=original_entry_started_at,
                entry_completed_at=original_entry_completed_at,
                entry_error_message=original_entry_error_message,
                entry_job_id=original_entry_job_id,
                document_status=original_document_status,
                document_settings=original_document_settings,
                document_error_message=original_document_error,
            )
            return refresh_project_run(run_id)

        if not task_name:
            continue

        # Do not enqueue a job for a source deleted after document mutation.
        # Restore the document snapshot so no active-project marker remains.
        if _document_source_path(document) is None:
            document.status = original_document_status
            document.settings = original_document_settings
            document.error_message = original_document_error
            flag_modified(document, "settings")
            entry.status = "error"
            entry.error_message = SOURCE_MISSING_ERROR
            entry.job_id = None
            entry.completed_at = utc_now_db()
            db.session.commit()
            continue

        if heartbeat is not None and not heartbeat():
            _restore_dispatch_snapshot(
                entry,
                document,
                dispatched=status,
                entry_status=original_entry_status,
                entry_started_at=original_entry_started_at,
                entry_completed_at=original_entry_completed_at,
                entry_error_message=original_entry_error_message,
                entry_job_id=original_entry_job_id,
                document_status=original_document_status,
                document_settings=original_document_settings,
                document_error_message=original_document_error,
            )
            return refresh_project_run(run_id)

        payload = {
            "document_id": document.id,
            "engine_id": (document.settings or {}).get("engine_id", "auto"),
            "project_run_document_id": entry.id,
            "user_id": run.user_id,
        }
        try:
            job_id = task_queue.enqueue(task_name, payload)
        except Exception:
            logger.exception(
                "Unable to enqueue project run document %s for run %s.",
                entry.id,
                run.id,
            )
            entry.status = "error"
            entry.error_message = "Processing could not be queued. Please try a new run."
            entry.completed_at = utc_now_db()
            document.status = "error"
            document.error_message = entry.error_message
            clear_project_document_activity(document)
            db.session.commit()
            continue

        if heartbeat is not None and not heartbeat():
            # The bounded enqueue has already happened.  Do not write a job
            # marker or dispatch another entry after ownership is lost; the
            # worker will synchronize this entry when it starts.
            return refresh_project_run(run_id)
        # Claim the persisted job marker with a conditional update.  This
        # closes the refresh-to-commit gap: a worker that synchronously moves
        # the entry to terminal/manual/paused state wins, and this scheduler
        # transaction must not write stale markers over it.
        claimed = ProjectRunDocument.query.filter(
            ProjectRunDocument.id == entry.id,
            ProjectRunDocument.status == status,
            ProjectRunDocument.job_id.is_(None),
        ).update({"job_id": job_id}, synchronize_session=False)
        if claimed != 1:
            db.session.rollback()
            continue
        db.session.expire(document)
        document.settings = dict(document.settings or {})
        document.settings["active_job_id"] = job_id
        flag_modified(document, "settings")
        db.session.commit()
        slots -= 1

    return refresh_project_run(run_id)


def sync_project_run_document(project_run_document_id: str | None, status: str, task_queue=None, error=None):
    if not project_run_document_id:
        return None
    entry = db.session.get(ProjectRunDocument, project_run_document_id)
    if not entry:
        return None

    if entry.run.stop_requested and status not in TERMINAL_STATUSES:
        status = "cancelled"
        if entry.document:
            entry.document.status = "cancelled"
    entry.status = status
    entry.error_message = str(error) if error else None
    if status not in ACTIVE_STATUSES:
        entry.job_id = None
        if entry.document:
            clear_project_document_job(entry.document)
    if entry.document and status != "completed":
        entry.effective_settings = deepcopy(entry.document.settings or {})
        entry.effective_settings.pop("active_job_id", None)
        entry.effective_settings.pop("active_project_run_document_id", None)
    if status in TERMINAL_STATUSES:
        entry.completed_at = utc_now_db()
        if entry.document:
            clear_project_document_activity(entry.document)
    db.session.commit()

    run_id = entry.run_id
    refresh_project_run(run_id)
    if task_queue is not None:
        schedule_project_run(run_id, task_queue)
    return entry


def attach_manual_review_job(document: ProcessedDocument, job_id: str, status: str):
    entry_id = (document.settings or {}).get("active_project_run_document_id")
    if not entry_id:
        return
    entry = db.session.get(ProjectRunDocument, entry_id)
    if not entry:
        return
    entry.status = status
    entry.job_id = job_id
    db.session.commit()


def find_and_link_active_project_run_document(document: ProcessedDocument) -> str | None:
    """
    Finds if this document is part of any active/incomplete project run,
    links it in the document settings, and returns the project run document ID.
    """
    if not document:
        return None

    from .models import ProjectRun, ProjectRunDocument
    active_query = (
        ProjectRunDocument.query
        .join(ProjectRun)
        .filter(
            ProjectRunDocument.document_id == document.id,
            ~ProjectRun.status.in_({"completed", "completed_with_errors", "cancelled"})
        )
    )
    existing_entry_id = (document.settings or {}).get("active_project_run_document_id")
    run_doc = active_query.filter(ProjectRunDocument.id == existing_entry_id).first() if existing_entry_id else None
    if run_doc is None:
        run_doc = active_query.order_by(ProjectRun.created_at.desc(), ProjectRunDocument.position.asc()).first()
    if run_doc:
        if document.settings is None:
            document.settings = {}
        document.settings["active_project_run_document_id"] = run_doc.id
        flag_modified(document, "settings")
        return run_doc.id
    return None
