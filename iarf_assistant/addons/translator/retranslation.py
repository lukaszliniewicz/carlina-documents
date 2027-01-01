"""Carry out a retranslation that somebody asked for in the workspace.

The workspace starts one with a configured model, and an agent with its own.
Both read the request in the same way.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, cast

from sqlalchemy import and_, or_, update

from ...extensions import db
from .block_continuation import TRANSLATION_SCOPE_CONTRACT_VERSION
from .block_persistence import active_source_plan_pointer
from .models import (
    TranslationOperation,
    TranslationProject,
    TranslationRetranslationRequest,
)
from .operations import ACTIVE_OPERATION_STATES, get_operation
from .scholarly_review import (
    ReviewActor,
    ScholarlyReviewError,
    normalize_annotation_profile,
    recover_retranslation_request,
    retranslation_dossier_pin,
    retranslation_request_record,
    start_retranslation_request,
    transition_retranslation_request,
)

_MAX_POLICY_BYTES = 20_000
_MAX_LISTED = 50
_MAX_INSTRUCTION = 1_000
# A run that ended like this left work, and another can go on with the request.
_UNFINISHED = frozenset({"failed", "partial"})


@dataclass(frozen=True, slots=True)
class Retranslation:
    """One request with the settings of the run that carries it out."""

    request: TranslationRetranslationRequest
    version: int
    settings: dict[str, Any]
    dossier: dict[str, str] | None
    # The run that ended without finishing this request.
    earlier: TranslationOperation | None

    @property
    def scope(self) -> dict[str, object]:
        return {
            "contract_version": TRANSLATION_SCOPE_CONTRACT_VERSION,
            "mode": "explicit",
            "block_ids": requested_blocks(self.request),
        }

    @property
    def idempotency_key(self) -> str:
        if self.earlier is not None:
            return f"retranslate-recover-{self.earlier.id}"
        return f"retranslate-{self.request.id}"

    @property
    def identity(self) -> dict[str, object]:
        """Return what distinguishes this run from every other one."""

        return {
            "request_id": self.request.id,
            "request_fingerprint": self.request.request_fingerprint,
            "request_version": self.version,
            "research_choice": self.request.research_choice,
            "dossier_revision_id": self.dossier["revision_id"]
            if self.dossier
            else None,
            "dossier_record_hash": self.dossier["record_hash"]
            if self.dossier
            else None,
        }

    def bind(self, operation: TranslationOperation, actor: ReviewActor) -> None:
        """Mark the request as started by this operation; do not commit."""

        _read_for_writing(self.request)
        if self.earlier is None:
            start_retranslation_request(
                self.request,
                expected_version=self.version,
                operation=operation,
                actor=actor,
            )
        else:
            recover_retranslation_request(
                self.request,
                expected_version=self.version,
                failed_operation=self.earlier,
                recovery_operation=operation,
                actor=actor,
            )


def _read_for_writing(request: TranslationRetranslationRequest) -> None:
    """Read a request again while nobody else can write to it."""

    db.session.execute(
        update(TranslationRetranslationRequest)
        .where(TranslationRetranslationRequest.id == request.id)
        .values(version=TranslationRetranslationRequest.version)
        .execution_options(synchronize_session=False)
    )
    db.session.refresh(request)


def requested_blocks(request: TranslationRetranslationRequest) -> list[str]:
    blocks: object = request.scope_json.get("resolved_block_ids", [])
    if not isinstance(blocks, list):
        return []
    return [str(block) for block in cast(list[object], blocks)]


def open_requests(project: TranslationProject) -> list[dict[str, object]]:
    """List what an agent could start now, oldest first.

    The packets of a run carry the whole instruction; here it can be cut.
    """

    active = active_source_plan_pointer(project.id)
    if active is None:
        return []
    rows = (
        db.session.query(TranslationRetranslationRequest, TranslationOperation.state)
        .outerjoin(
            TranslationOperation,
            TranslationOperation.id == TranslationRetranslationRequest.operation_id,
        )
        .filter(
            TranslationRetranslationRequest.project_id == project.id,
            TranslationRetranslationRequest.source_plan_id == active.source_plan_id,
            or_(
                TranslationRetranslationRequest.state == "requested",
                and_(
                    TranslationRetranslationRequest.state == "started",
                    TranslationOperation.state.in_(_UNFINISHED),
                ),
            ),
        )
        .order_by(
            TranslationRetranslationRequest.created_at,
            TranslationRetranslationRequest.id,
        )
        .limit(_MAX_LISTED)
    )
    return [
        {
            "id": request.id,
            "state": "requested" if ended is None else f"last_run_{ended}",
            "block_count": len(blocks := requested_blocks(request)),
            # All of them: a dossier has to cover every block of the request.
            "block_ids": blocks,
            "instruction": str(request.custom_prompt or "")[:_MAX_INSTRUCTION],
            "research": request.research_choice,
        }
        for request, ended in rows
    ]


def started_operation(
    project: TranslationProject, request: TranslationRetranslationRequest
) -> TranslationOperation | None:
    """Return the operation of a started request."""

    if request.state != "started":
        return None
    operation = (
        get_operation(request.operation_id, owner_user_id=project.user_id)
        if request.operation_id
        else None
    )
    if (
        operation is None
        or operation.project_id != project.id
        or operation.kind != "document_block_translate"
        or operation.source_plan_id != request.source_plan_id
    ):
        raise ScholarlyReviewError("retranslation-operation-conflict")
    return operation


def prepare(
    project: TranslationProject,
    request: TranslationRetranslationRequest,
    *,
    source_plan_id: str,
    version: int | None = None,
    dossier: Mapping[str, str] | None = None,
    by_agent: bool = False,
) -> Retranslation:
    """Check that a request can start now, and work out its settings.

    An agent brings its own research: its dossier takes the place of whatever
    research the request asks for.
    """

    if request.source_plan_id != source_plan_id:
        raise ScholarlyReviewError("retranslation-source-plan-conflict")
    if request.state in {"completed", "cancelled", "rejected"}:
        raise ScholarlyReviewError("retranslation-terminal")
    earlier = started_operation(project, request)
    if earlier is None and request.state != "requested":
        raise ScholarlyReviewError("retranslation-transition")
    if earlier is not None and earlier.state in ACTIVE_OPERATION_STATES:
        raise ScholarlyReviewError("retranslation-operation-conflict")
    if earlier is not None and earlier.state not in _UNFINISHED:
        raise ScholarlyReviewError("retranslation-recovery-conflict")
    if version is not None and version != request.version:
        raise ScholarlyReviewError("retranslation-version-conflict")
    choice = request.research_choice
    if dossier is None and (
        choice == "await_external" or (by_agent and choice == "fresh_document")
    ):
        raise ScholarlyReviewError("retranslation-await-external")
    pin = dict(dossier) if dossier is not None else None
    if pin is None and choice == "reuse_dossier":
        pin = retranslation_dossier_pin(request)
    return Retranslation(
        request=request,
        version=request.version,
        settings=_settings(project, request, researches=pin is None),
        dossier=pin,
        earlier=earlier,
    )


def close(
    project: TranslationProject,
    request_id: str,
    *,
    expected_version: int,
    actor: ReviewActor,
) -> dict[str, Any]:
    """Close a request that the owner no longer wants; do not commit."""

    request = retranslation_request_record(project, request_id, actor=actor)
    _read_for_writing(request)
    operation = get_operation(request.operation_id) if request.operation_id else None
    if operation is not None and operation.state in ACTIVE_OPERATION_STATES:
        raise ScholarlyReviewError("retranslation-operation-conflict")
    return transition_retranslation_request(
        request, expected_version, "cancelled", actor=actor
    )


def _settings(
    project: TranslationProject,
    request: TranslationRetranslationRequest,
    *,
    researches: bool,
) -> dict[str, Any]:
    """Apply the choices of the request to the settings the project has now."""

    settings: dict[str, Any] = dict(project.settings or {})
    profile = normalize_annotation_profile(request.annotation_profile)
    settings["annotation_profile"] = profile
    settings["enable_translator_notes"] = profile != "none"
    settings["enable_pre_analysis"] = researches
    settings["enable_research"] = researches
    policy: object = settings.get("owner_policy")
    if policy is None:
        policy = settings.get("custom_prompt")
    if policy is not None and not isinstance(policy, str):
        raise ValueError("The current owner policy is invalid.")
    prompt = str(request.custom_prompt or "")
    if prompt.strip():
        addendum = f"Retranslation request addendum:\n{prompt}"
        policy = f"{policy}\n\n{addendum}" if policy else addendum
    if policy is not None and len(policy.encode("utf-8")) > _MAX_POLICY_BYTES:
        raise ValueError(
            "The owner policy and retranslation prompt exceed the 20,000-character limit."
        )
    settings.pop("custom_prompt", None)
    settings.pop("owner_policy", None)
    if policy is not None:
        settings["owner_policy"] = policy
    return settings
