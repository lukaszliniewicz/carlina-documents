"""Bounded, evidence-fenced assembly of completed passive PDF page batches.

A passive run that failed or was suspended can become a document when every
selected page has a valid accepted answer. The error that stopped it does not
matter. The run and its answers stay as they are; the result belongs to a new
completed execution.
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from bs4 import BeautifulSoup
from bs4.element import NavigableString, PageElement, Tag
from sqlalchemy import update
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm.attributes import flag_modified

from carlina.core.utc import utc_now_db

from carlina.content_storage import content_codec_from_context
from ...core.mcp_jobs import McpWorkError
from ...extensions import db
from ...models import McpExecution, McpWorkItem
from .batching import normalize_document_batch_plan
from .execution_recovery import (
    _contract,
    _matches_source,
    selected_pages,
    settings_fingerprint,
)
from .format_utils import html_to_markdown_on_the_fly
from .image_crops import is_left_empty
from .issue_ledger import import_extraction_issues
from .document_runs import FINISHED_VERSION
from .knowledge_adapter import sync_processed_document_source
from .mcp_review import _revision
from .mcp_service import DocProcessorMcpService, DocProcessorMcpServiceError
from .models import ProcessedDocument
from .note_arrangement import note_arrangement_enabled
from .page_batch_response import parse_page_batch_response_details
from .parsers.assembly_report import (
    ASSEMBLY_REPORT_SETTING,
    AssemblyReport,
    finish_assembly_report,
)
from .parsers.pdf_utils import concatenate_html_pages, normalize_extracted_page_html
from .parsers.semantic_validation import (
    LITERAL_TEXT_POLICY_SETTING,
    LITERAL_TEXT_POLICY_VERSION,
)
from .passive_preflight import validate_page_declaration
from .pdf_recovery import is_complete_pdf_image_review_state
from .reference_repair import (
    ReferenceRepair,
    canonicalize_complete_document,
    losses,
    page_findings,
    with_repair_issues,
)
from .semantic_document import SemanticDocumentResult, semantic_settings

_LIST_CONFLICTS = frozenset(
    {"list-continuation-style-conflict", "list-continuation-ordinal-conflict"}
)
_MAX_PAGE = 256 * 1024
_MAX_REPAIR = 1024 * 1024
_MAX_FETCH = 1024 * 1024
_MAX_SNAPSHOT = 20 * 1024 * 1024
_MAX_LISTED_REPAIRS = 50
_KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z")

# Takes the pages of the document and cuts out their pictures. Returns the pages
# with file references, the source box of each file, and the numbers of the pages
# with a picture whose place is not known.
CropPictures = Callable[[list[str]], tuple[list[str], dict[str, Any], list[int]]]


class AssemblyRecoveryError(DocProcessorMcpServiceError):
    def __init__(self, message: str, *, code: str, context: dict | None = None):
        super().__init__(message, code=code)
        self.context = context or {}


def _error(code: str, message: str) -> AssemblyRecoveryError:
    return AssemblyRecoveryError(message, code=code)


def _json(value: Any) -> bytes:
    return json.dumps(
        value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")


def _hash(value: bytes | str) -> str:
    return hashlib.sha256(value.encode("utf-8") if isinstance(value, str) else value).hexdigest()


def _stamp(value: Any) -> str | None:
    return value.isoformat() if value is not None else None


def _raw_text_nodes(node: PageElement) -> tuple[str, ...]:
    """Keep source characters exactly, apart from structural formatting gaps."""
    if isinstance(node, NavigableString):
        parent = node.parent
        if (not str(node).strip() and isinstance(parent, Tag)
                and parent.name in {"ol", "ul", "main_content", "footnotes"}):
            return ()
        return (str(node),)
    if isinstance(node, Tag):
        return tuple(text for child in node.contents for text in _raw_text_nodes(child))
    return ()


def _attributes(tag: Tag, *, omit_continuation: bool = False) -> tuple:
    attrs = []
    for name, raw in sorted(tag.attrs.items()):
        if name == "class" and omit_continuation:
            raw = [item for item in (raw if isinstance(raw, list) else str(raw).split())
                   if item not in {"continues", "continues-next", "continued",
                                   "continued-from-previous"}]
            if not raw:
                continue
        value = tuple(raw) if isinstance(raw, list) else str(raw)
        attrs.append((name, value))
    return tuple(attrs)


def _ordinal(list_tag: Tag, items: list[Tag]) -> list[int | None]:
    if list_tag.name != "ol":
        return [None] * len(items)
    reversed_list = list_tag.has_attr("reversed")
    try:
        raw_start = list_tag.get("start")
        current = int(str(raw_start) if raw_start is not None else
                      (len(items) if reversed_list else 1))
    except (TypeError, ValueError):
        raise _error("invalid_repair", "Ordered list has an invalid start value.") from None
    result = []
    for item in items:
        if item.has_attr("value"):
            try:
                current = int(str(item["value"]))
            except (TypeError, ValueError):
                raise _error("invalid_repair", "List item has an invalid ordinal.") from None
        result.append(current)
        current += -1 if reversed_list else 1
    return result


def _protected_lineage(tag: Tag) -> tuple:
    """Keep section and non-list container ownership through list relocation."""
    ancestors = (
        (parent.name, _attributes(parent, omit_continuation=True))
        for parent in tag.parents
        if isinstance(parent, Tag)
        and parent.name not in {"[document]", "ol", "ul", "li"}
    )
    return tuple(reversed(tuple(ancestors)))


def _topology_signature(html: str) -> tuple:
    """Freeze visible and protected evidence while permitting list relocation.

    A picture has no text of its own, so its place in the text is kept too.

    Each item is matched in source order with its effective style and ordinal.
    Wrapper splitting may duplicate an otherwise identical list declaration.
    """
    soup = BeautifulSoup(html, "html.parser")
    if any(not tag.find("li", recursive=False) for tag in soup.find_all(["ol", "ul"])):
        raise _error("invalid_repair", "Empty list wrappers cannot be recovered.")
    visible = _raw_text_nodes(soup)
    pictures = []
    passed = 0
    for node in soup.descendants:
        if isinstance(node, NavigableString):
            passed += sum(map(len, _raw_text_nodes(node)))
        elif isinstance(node, Tag) and node.name == "img":
            pictures.append((_attributes(node), passed))
    protected = []
    for tag in soup.find_all(True):
        if tag.name in {"ol", "ul", "li"}:
            continue
        direct = tuple(str(child) for child in tag.contents
                       if isinstance(child, NavigableString) and _raw_text_nodes(child))
        protected.append((tag.name, _attributes(tag, omit_continuation=True),
                          _protected_lineage(tag), direct))
    items = []
    for tag in soup.find_all("li"):
        parent = tag.parent
        if not isinstance(parent, Tag) or parent.name not in {"ol", "ul"}:
            raise _error("invalid_repair", "List items require an owning list.")
        siblings = parent.find_all("li", recursive=False)
        own_index = next(i for i, sibling in enumerate(siblings) if sibling is tag)
        own_ordinal = _ordinal(parent, siblings)[own_index]
        wrapper_attrs = tuple((name, value) for name, value in _attributes(parent, omit_continuation=True)
                              if name != "start")
        direct_label = tuple(
            text for child in tag.contents
            if not isinstance(child, Tag) or child.name not in {"ol", "ul"}
            for text in _raw_text_nodes(child)
        )
        items.append((tag.name, _attributes(tag, omit_continuation=True),
                      _protected_lineage(tag), parent.name, wrapper_attrs,
                      own_ordinal, direct_label))
    return visible, tuple(protected), tuple(items), tuple(pictures)


def _without_pictures(html: str) -> str:
    """Return a page without its pictures and without empty paragraphs.

    The review moves a picture that gets a caption out of its paragraph, and
    leaves the paragraph of a picture that it deletes.
    """

    soup = BeautifulSoup(html, "html.parser")
    for tag in soup.find_all(["figure", "img"]):
        if not tag.decomposed:
            tag.decompose()
    for tag in reversed(soup.find_all(True)):
        if is_left_empty(tag):
            tag.decompose()
    return "".join(str(soup).split())


def _keeps_literal_text(settings: object) -> bool:
    return (
        isinstance(settings, dict)
        and settings.get(LITERAL_TEXT_POLICY_SETTING) == LITERAL_TEXT_POLICY_VERSION
    )


def _checkpoint_page(
    checkpoint: object, accepted: str, *, reviewed: bool, literal_text: bool
) -> str:
    """Choose between a stored page and the same page from its accepted answer.

    The accepted answer is the evidence. A stored page counts when it is that
    answer, or differs only in the pictures that somebody reviewed. Anything
    else was written by an earlier version and is replaced.
    """

    if not isinstance(checkpoint, str) or not checkpoint.strip():
        return accepted
    if normalize_extracted_page_html(
        checkpoint, literal_text=literal_text
    ) == accepted or (
        reviewed and _without_pictures(checkpoint) == _without_pictures(accepted)
    ):
        return checkpoint
    return accepted


@dataclass(frozen=True)
class _Snapshot:
    execution: McpExecution
    document: ProcessedDocument
    pages: dict[int, str]
    blank: dict[int, bool]
    issues: list[dict[str, Any]]
    work: tuple[tuple[str, int, str], ...]
    revision: str
    batch_count: int
    boundary_flags: dict
    page_count: int
    pictures: int


@dataclass(frozen=True)
class _Candidate:
    document: SemanticDocumentResult
    changed: list[int]
    reference_repairs: tuple[ReferenceRepair, ...]
    assembly_report: dict[str, Any] | None
    image_crops: dict[str, Any]
    # What the extraction accepted although a person should look at it.
    findings: tuple[ReferenceRepair, ...]


class AssemblyRecoveryService:
    """Owner-scoped, no-provider recovery of a run whose pages are all accepted."""

    def __init__(self, documents: DocProcessorMcpService):
        self.documents = documents

    @staticmethod
    def _has_newer_execution(execution: McpExecution) -> bool:
        return db.session.query(McpExecution.id).filter(
            McpExecution.owner_user_id == execution.owner_user_id,
            McpExecution.addon_id == "doc_processor",
            McpExecution.resource_kind == "document",
            McpExecution.resource_id == execution.resource_id,
            McpExecution.created_at > execution.created_at,
            McpExecution.id != execution.id,
        ).first() is not None

    @staticmethod
    def _work_versions(execution: McpExecution) -> set[tuple[str, int]]:
        rows = db.session.query(McpWorkItem.id, McpWorkItem.version).filter_by(
            execution_id=execution.id, dispatch_phase="page_extraction"
        )
        return {(item_id, version) for item_id, version in rows}

    def _snapshot(self, execution_id: str) -> _Snapshot:
        execution = db.session.get(McpExecution, str(execution_id), populate_existing=True)
        if execution is None or execution.owner_user_id != self.documents.owner_user_id:
            raise _error("not_found", "Execution was not found.")
        document = self.documents._document(execution.resource_id, fresh=True)
        if (execution.addon_id, execution.resource_kind, execution.mode) != (
            "doc_processor", "document", "passive"
        ) or execution.resource_id != document.id:
            raise _error("execution_conflict", "Execution is not a passive document run.")
        settings = document.settings if isinstance(document.settings, dict) else {}
        if (execution.status, document.status) not in {
            ("failed", "error"), ("suspended", "suspended")
        }:
            raise _error("recovery_unavailable", "Only a failed or suspended execution can be recovered.")
        binding = settings.get("mcp_execution_id") or settings.get("mcp_last_execution_id")
        if binding != execution.id or settings.get("active_job_id"):
            raise _error("execution_conflict", "Document execution binding changed.")
        if self._has_newer_execution(execution):
            raise _error("execution_conflict", "A newer document execution exists.")
        contract = _contract(execution)
        if contract is None:
            raise _error("recovery_unavailable", "Frozen source proof is unavailable.")
        try:
            _matches_source(contract, self.documents._stored_source(document))
        except McpWorkError as exc:
            raise _error(exc.code, str(exc)) from None
        plan = execution.request_json.get("batch_plan") if isinstance(execution.request_json, dict) else None
        if not isinstance(plan, dict) or plan != settings.get("mcp_batch_plan"):
            raise _error("execution_conflict", "Frozen batch plan differs from document settings.")
        try:
            normalized = normalize_document_batch_plan(plan)
        except (TypeError, ValueError) as exc:
            raise _error("recovery_incomplete", "Batch plan is invalid.") from exc
        source = self.documents._stored_source(document)
        page_count = self.documents._pdf_page_count(source)
        if type(page_count) is not int or page_count < 1:
            raise _error("source_unavailable", "PDF page count is unavailable.")
        batches = normalized["batches"] if normalized else []
        selected_numbers = selected_pages(settings, page_count) or set(range(1, page_count + 1))
        batch_pages = {
            batch["batch_id"]: [number for number in range(batch["start_page"], batch["end_page"] + 1)
                                if number in selected_numbers]
            for batch in batches
        }
        if selected_numbers != {number for numbers in batch_pages.values() for number in numbers}:
            raise _error("recovery_incomplete", "Batch plan does not cover every selected page.")
        rows = McpWorkItem.query.filter_by(execution_id=execution.id, dispatch_phase="page_extraction").all()
        by_batch: dict[str, list[McpWorkItem]] = {batch["batch_id"]: [] for batch in batches}
        for row in rows:
            if row.batch_id not in by_batch or row.state != "completed":
                raise _error("recovery_incomplete", "Page work is incomplete or outside the plan.")
            by_batch[row.batch_id].append(row)
        pages: dict[int, str] = {}
        blank: dict[int, bool] = {}
        issues: list[dict[str, Any]] = []
        work: list[tuple[str, int, str]] = []
        size = 0
        response_bytes = 0
        for batch in batches:
            numbers = batch_pages[batch["batch_id"]]
            if not numbers:
                continue
            entries = by_batch[batch["batch_id"]]
            completed_units = [row.unit_index for row in entries if row.state == "completed"]
            if len(completed_units) != len(set(completed_units)):
                raise _error("recovery_incomplete", "Duplicate page work unit exists.")
            terminal = [row for row in entries if row.state == "completed"
                        and row.is_batch_terminal_unit and type(row.unit_index) is int]
            if not terminal:
                raise _error("recovery_incomplete", "Accepted terminal page work is missing.")
            greatest = max(row.unit_index for row in terminal)
            candidates = [row for row in terminal if row.unit_index == greatest]
            if len(candidates) != 1:
                raise _error("recovery_incomplete", "Terminal page work is ambiguous.")
            selected = candidates[0]
            for row in entries:
                accepted = row.accepted_response_json
                if row.state == "completed" and not isinstance(accepted, dict):
                    raise _error("recovery_incomplete", "Accepted page response is missing.")
                if isinstance(accepted, dict):
                    encoded = _json(accepted)
                    response_bytes += len(encoded)
                    if response_bytes + size > _MAX_SNAPSHOT:
                        raise _error("recovery_too_large", "Recovery snapshot exceeds 20 MiB.")
                    work.append((row.id, row.version, _hash(encoded)))
            accepted = selected.accepted_response_json
            content = accepted.get("content") if isinstance(accepted, dict) else None
            if not isinstance(content, str):
                raise _error("recovery_incomplete", "Accepted page response is invalid.")
            try:
                parsed = parse_page_batch_response_details(
                    content, numbers,
                    allow_blank=settings.get("mcp_page_blank_policy") is not None,
                    allow_issues=settings.get("mcp_extraction_issues_policy") == "issues-v1",
                )
            except (TypeError, ValueError) as exc:
                raise _error("recovery_incomplete", "Accepted page response cannot be parsed.") from exc
            for number, page in parsed.items():
                declaration = validate_page_declaration(
                    page.html, declared_blank=page.blank,
                    literal_text=_keeps_literal_text(settings),
                )
                if not declaration.valid:
                    raise _error("recovery_incomplete", "Accepted page declaration is invalid.")
                html = declaration.normalized_html or ""
                size += len(html.encode("utf-8"))
                if size + response_bytes > _MAX_SNAPSHOT:
                    raise _error("recovery_too_large", "Recovery snapshot exceeds 20 MiB.")
                pages[number] = html
                blank[number] = page.blank
                issues.append({"page_number": number, "issues": list(page.issues)})
        state = settings.get("pdf_state")
        parts = state.get("html_parts") if isinstance(state, dict) else None
        if isinstance(parts, list) and len(parts) == page_count:
            reviewed = is_complete_pdf_image_review_state(state)
            for number, accepted_page in pages.items():
                pages[number] = _checkpoint_page(
                    parts[number - 1], accepted_page, reviewed=reviewed,
                    literal_text=_keeps_literal_text(settings),
                )
        pictures = sum(
            len(BeautifulSoup(html, "html.parser").find_all("img"))
            for html in pages.values() if "<img" in html.lower()
        )
        boundary_flags = state.get("boundary_flags") if isinstance(state, dict) else None
        if not isinstance(boundary_flags, dict):
            boundary_flags = {}
        evidence = {
            "execution": execution.id, "document": document.id,
            "execution_status": execution.status, "document_status": document.status,
            "execution_updated": _stamp(execution.updated_at),
            "document_updated": _stamp(document.updated_at),
            "source": contract["source"], "settings": settings_fingerprint(settings),
            "plan": normalized, "work": sorted(work),
            "pages": [(number, _hash(pages[number])) for number in sorted(pages)],
            "boundary_flags": _hash(_json(boundary_flags)),
        }
        return _Snapshot(execution, document, pages, blank, issues, tuple(sorted(work)),
                         _hash(_json(evidence)), len(batches), boundary_flags,
                         page_count, pictures)

    def _candidate(
        self, snap: _Snapshot, repairs: list[dict], crop: CropPictures | None = None
    ) -> _Candidate:
        changed = []
        pages = dict(snap.pages)
        for repair in repairs:
            number = repair["page_number"]
            original = pages[number]
            if _hash(original) != repair["expected_sha256"]:
                raise _error("revision_conflict", "A repaired page hash changed.")
            declaration = validate_page_declaration(
                repair["html"], declared_blank=snap.blank[number],
                literal_text=_keeps_literal_text(snap.document.settings),
            )
            if not declaration.valid:
                raise _error("invalid_repair", "Repair violates the page declaration.")
            proposed = declaration.normalized_html or ""
            if _topology_signature(original) != _topology_signature(proposed):
                raise _error("invalid_repair", "Repair changed text, attributes, labels or ordinals.")
            pages[number] = proposed
            if proposed != original:
                changed.append(number)
        parts = [pages.get(number, "") for number in range(1, snap.page_count + 1)]
        image_crops: dict[str, Any] = {}
        unplaced: list[int] = []
        if crop is not None:
            parts, image_crops, unplaced = crop(parts)
        report = AssemblyReport()
        try:
            merged = concatenate_html_pages(
                parts, snap.boundary_flags,
                toc_handling=(snap.document.settings.get("pdf_options") or {}).get("toc_handling", "omit"),
                preserve_note_labels=note_arrangement_enabled(snap.document.settings),
                assembly_report=report,
            )
        except ValueError as exc:
            reason = getattr(exc, "reason_code", None) or str(exc)
            if reason in _LIST_CONFLICTS:
                error = _error(reason, reason)
                context = {}
                for field in ("previous_page", "page_number", "section"):
                    value = getattr(exc, field, None)
                    if (field == "section" and value in {"main_content", "footnotes"}) or (
                        field != "section" and type(value) is int and 1 <= value <= snap.page_count
                    ):
                        context[field] = value
                error.context = context
                raise error from None
            raise _error("assembly_conflict", "Page assembly failed.") from exc
        semantic, reference_repairs = canonicalize_complete_document(
            merged, user_id=snap.document.user_id,
            source_file_path=snap.document.file_path,
        )
        if semantic.errors:
            raise _error("semantic_conflict", "Assembled document has unresolved semantic references.")
        finished = finish_assembly_report(
            report.to_inputs(), semantic.html,
            [(repair.code, repair.page) for repair in reference_repairs],
        )
        return _Candidate(
            semantic, changed, (*reference_repairs, *losses(finished)), finished, image_crops,
            page_findings(snap.document.settings.get("metrics"), unplaced),
        )

    def _queue_pictures(
        self, snap: _Snapshot, key_hash: str, arguments: dict[str, Any]
    ) -> dict[str, Any]:
        """Hand a book with pictures to the worker, which renders their pages.

        The document does not change until the worker has stored all of it.
        """

        job_id = str(uuid.uuid5(
            uuid.NAMESPACE_URL,
            f"carlina:assembly-recovery-job:{self.documents.owner_user_id}:{snap.execution.id}:{key_hash}",
        ))
        queue = self.documents._queue()
        job = queue.get_status(job_id)
        status = str(job.get("status") or "unknown")
        if status in {"failed", "cancelled", "completed"}:
            result = job.get("result")
            refused = result if isinstance(result, Mapping) else {}
            if refused.get("state") == "completed":
                return dict(refused)
            raise _error(
                str(refused.get("error_code") or "recovery_failed"),
                str(refused.get("error") or "The pictures could not be prepared.")
                + " Inspect again and apply with a new idempotency key.",
            )
        if status == "unknown":
            queue.enqueue_once(
                "recover_document",
                {
                    "user_id": self.documents.owner_user_id,
                    "document_id": snap.document.id,
                    "execution_id": snap.execution.id,
                    "arguments": content_codec_from_context().encode_text(
                        _json(arguments).decode("utf-8")
                    ),
                },
                job_id=job_id,
            )
            status = "queued"
        return {
            "state": "queued" if status == "queued" else "running",
            "job_id": job_id,
            "next_action": "Repeat this call unchanged until state is completed.",
        }

    @staticmethod
    def _repairs(value: Any, pages: Mapping[int, str]) -> list[dict]:
        if value is None:
            return []
        if not isinstance(value, list) or len(value) > 16:
            raise _error("invalid_repair", "At most 16 page repairs are allowed.")
        total = 0
        seen = set()
        for item in value:
            if not isinstance(item, dict) or set(item) != {"page_number", "expected_sha256", "html"}:
                raise _error("invalid_repair", "A repair requires page_number, expected_sha256 and html.")
            number = item["page_number"]
            if type(number) is not int or number not in pages or number in seen:
                raise _error("invalid_repair", "Repair page is invalid or duplicated.")
            if not isinstance(item["expected_sha256"], str) or not re.fullmatch(r"[0-9a-f]{64}", item["expected_sha256"]):
                raise _error("invalid_repair", "Expected page hash is invalid.")
            if not isinstance(item["html"], str):
                raise _error("invalid_repair", "Repair HTML must be text.")
            size = len(item["html"].encode("utf-8"))
            total += size
            if size > _MAX_PAGE or total > _MAX_REPAIR:
                raise _error("recovery_too_large", "Repair payload exceeds its byte limit.")
            seen.add(number)
        return sorted(value, key=lambda item: item["page_number"])

    def run(
        self, execution_id: str, operation: str = "inspect", *,
        page_numbers: list[int] | None = None, repairs: list[dict[str, Any]] | None = None,
        expected_revision: str | None = None, preview_token: str | None = None,
        idempotency_key: str | None = None, crop: CropPictures | None = None,
    ) -> dict[str, Any]:
        if operation not in {"inspect", "fetch", "preview", "apply"}:
            raise _error("invalid_operation", "Unsupported recovery operation.")
        key_hash = request_hash = ""
        if operation == "apply":
            if not isinstance(idempotency_key, str) or not _KEY.fullmatch(idempotency_key):
                raise _error("invalid_idempotency_key", "A bounded idempotency key is required.")
            request_hash = _hash(_json({"execution_id": execution_id, "repairs": repairs,
                                        "expected_revision": expected_revision,
                                        "preview_token": preview_token}))
            key_hash = _hash(f"{self.documents.owner_user_id}\0{execution_id}\0{idempotency_key}")
            execution = db.session.get(McpExecution, str(execution_id))
            if execution is not None and execution.owner_user_id == self.documents.owner_user_id:
                document = self.documents._document(execution.resource_id, fresh=True)
                receipt = (document.settings or {}).get("mcp_assembly_recovery_receipt")
                if isinstance(receipt, dict) and receipt.get("key_hash") == key_hash:
                    if receipt.get("request_hash") != request_hash:
                        raise _error("idempotency_conflict", "Idempotency key was reused for different input.")
                    return {**receipt, "state": "completed", "idempotent": True}
        snap = self._snapshot(execution_id)
        base = {"execution_id": snap.execution.id, "document_id": snap.document.id,
                "snapshot_revision": snap.revision, "validated_pages": len(snap.pages),
                "validated_batches": snap.batch_count, "pictures": snap.pictures,
                "excluded_pages": [number for number in range(1, snap.page_count + 1)
                                   if number not in snap.pages]}
        if operation == "inspect":
            try:
                found = self._candidate(snap, []).reference_repairs
            except DocProcessorMcpServiceError as exc:
                return {**base, "ready": False, "conflict": exc.code,
                        "conflict_context": getattr(exc, "context", {})}
            return {**base, "ready": True, "conflict": None,
                    **_reference_repair_view(found)}
        if operation == "fetch":
            if not isinstance(page_numbers, list) or not 1 <= len(page_numbers) <= 4:
                raise _error("invalid_page_numbers", "Fetch requires one to four page numbers.")
            if any(type(number) is not int or number not in snap.pages for number in page_numbers) or len(set(page_numbers)) != len(page_numbers):
                raise _error("invalid_page_numbers", "Page numbers are invalid or duplicated.")
            selected = [{"page_number": number, "html": snap.pages[number],
                         "sha256": _hash(snap.pages[number]), "blank": snap.blank[number]}
                        for number in page_numbers]
            if sum(len(page["html"].encode("utf-8")) for page in selected) > _MAX_FETCH:
                raise _error("recovery_too_large", "Fetch exceeds 1 MiB.")
            return {**base, "pages": selected}
        if expected_revision != snap.revision:
            raise _error("revision_conflict", "Recovery snapshot changed; inspect again.")
        normalized = self._repairs(repairs, snap.pages)
        candidate = self._candidate(snap, normalized)
        changed = candidate.changed
        token = _hash(_json({"snapshot": snap.revision, "repairs": normalized,
                             "candidate": _hash(candidate.document.html)}))
        # Cutting out the pictures still changes their references.
        result = {**base, "preview_token": token,
                  "revision": None if snap.pictures else _revision(candidate.document.html),
                  "changed_pages": changed, "changed_page_count": len(changed),
                  **_reference_repair_view(candidate.reference_repairs)}
        if operation == "preview":
            return result
        if preview_token != token:
            raise _error("preview_conflict", "Preview token changed; preview again.")
        if snap.pictures:
            if crop is None:
                return {**base, **self._queue_pictures(snap, key_hash, {
                    "repairs": repairs, "expected_revision": expected_revision,
                    "preview_token": preview_token, "idempotency_key": idempotency_key,
                })}
            candidate = self._candidate(snap, normalized, crop)
        candidate_html = candidate.document.html
        candidate_revision = _revision(candidate_html)
        candidate_markdown = html_to_markdown_on_the_fly(candidate_html)
        try:
            with db.session.no_autoflush:
                binding_key = ("mcp_execution_id" if
                               (snap.document.settings or {}).get("mcp_execution_id") == execution_id
                               else "mcp_last_execution_id")
                reserved_execution_result = db.session.execute(
                    update(McpExecution).where(
                        McpExecution.id == snap.execution.id,
                        McpExecution.owner_user_id == self.documents.owner_user_id,
                        McpExecution.status == snap.execution.status,
                        McpExecution.updated_at == snap.execution.updated_at,
                    ).values(updated_at=McpExecution.updated_at)
                    .execution_options(synchronize_session=False)
                )
                reserved_document_result = db.session.execute(
                    update(ProcessedDocument).where(
                        ProcessedDocument.id == snap.document.id,
                        ProcessedDocument.user_id == self.documents.owner_user_id,
                        ProcessedDocument.status == snap.document.status,
                        ProcessedDocument.updated_at == snap.document.updated_at,
                        ProcessedDocument.settings["active_job_id"].as_string().is_(None),
                        ProcessedDocument.settings[binding_key].as_string() == execution_id,
                    ).values(updated_at=ProcessedDocument.updated_at)
                    .execution_options(synchronize_session=False)
                )
                reserved_execution = (reserved_execution_result.rowcount
                                      if isinstance(reserved_execution_result, CursorResult) else 0)
                reserved_document = (reserved_document_result.rowcount
                                     if isinstance(reserved_document_result, CursorResult) else 0)
                if reserved_execution != 1 or reserved_document != 1:
                    raise _error("revision_conflict", "Recovery source changed before apply.")
                # Both rows are the ones that the snapshot verified. Parsing every
                # page again would keep others waiting, so only the versions of the
                # accepted work are compared.
                db.session.expire_all()
                execution, document = snap.execution, snap.document
                if self._work_versions(execution) != {item[:2] for item in snap.work} or (
                    self._has_newer_execution(execution)
                ):
                    raise _error("revision_conflict", "Recovery evidence changed before apply.")
                new_execution_id = str(uuid.uuid5(
                    uuid.NAMESPACE_URL,
                    f"carlina:assembly-recovery:{self.documents.owner_user_id}:{execution_id}:{key_hash}",
                ))
                now = utc_now_db()
                source_contract = _contract(execution)
                if source_contract is None:
                    raise _error("recovery_unavailable", "Frozen source proof changed.")
                recovered_execution = McpExecution()
                recovered_execution.id = new_execution_id
                recovered_execution.owner_user_id = document.user_id
                recovered_execution.addon_id = "doc_processor"
                recovered_execution.resource_kind = "document"
                recovered_execution.resource_id = document.id
                recovered_execution.mode = "passive"
                recovered_execution.status = "completed"
                recovered_execution.created_at = now
                recovered_execution.updated_at = now
                recovered_execution.started_at = now
                recovered_execution.completed_at = now
                recovered_execution.request_json = {
                    "contract": "assembly-recovery-v1", "recovered_from": execution_id,
                    "batch_plan": execution.request_json["batch_plan"],
                    "source_proof": source_contract["source"],
                }
                db.session.add(recovered_execution)
                audit = {"schema": "assembly-recovery-v1", "document_id": document.id,
                         "source_execution_id": execution_id, "new_execution_id": new_execution_id,
                         "snapshot_revision": snap.revision, "work": snap.work,
                         "repairs": [{"page_number": entry["page_number"],
                                      "original_sha256": _hash(snap.pages[entry["page_number"]]),
                                      "original_html": snap.pages[entry["page_number"]],
                                      "new_html": new_html, "new_sha256": _hash(new_html)}
                                     for entry in normalized
                                     for new_html in [normalize_extracted_page_html(
                                         entry["html"],
                                         literal_text=_keeps_literal_text(document.settings),
                                     )]]}
                encoded_audit = content_codec_from_context().encode_text(
                    _json(audit).decode("utf-8")
                )
                settings = semantic_settings(dict(document.settings or {}),
                                             candidate.document, mode="completed")
                for field in ("pdf_state", "active_job_id", "mcp_execution_id", "mcp_execution_mode",
                              "mcp_recovery", "progress", "progress_msg", "extraction_issues_checkpoint",
                              ASSEMBLY_REPORT_SETTING, "image_crops", FINISHED_VERSION):
                    settings.pop(field, None)
                if candidate.assembly_report is not None:
                    settings[ASSEMBLY_REPORT_SETTING] = candidate.assembly_report
                if candidate.image_crops:
                    settings["image_crops"] = candidate.image_crops
                settings["mcp_last_execution_id"] = new_execution_id
                receipt = {"key_hash": key_hash, "request_hash": request_hash,
                           "source_execution_id": execution_id,
                           "new_execution_id": new_execution_id, "revision": candidate_revision,
                           "validated_pages": len(snap.pages), "validated_batches": snap.batch_count,
                           "changed_pages": changed}
                settings["mcp_assembly_recovery_receipt"] = receipt
                settings["mcp_assembly_recovery_audit"] = encoded_audit
                document.settings = settings
                flag_modified(document, "settings")
                document.status = "completed"
                document.output_html = candidate_html
                document.output_markdown = candidate_markdown
                document.error_message = None
                db.session.flush()
                issues = snap.issues
                if settings.get("mcp_extraction_issues_policy") == "issues-v1":
                    issues = with_repair_issues(
                        issues, (*candidate.reference_repairs, *candidate.findings)
                    )
                import_extraction_issues(document, issues, source_revision=candidate_revision)
                sync_processed_document_source(document)
            db.session.commit()
            return {**receipt, "state": "completed", "idempotent": False}
        except Exception:
            db.session.rollback()
            raise


def _reference_repair_view(repairs: tuple[ReferenceRepair, ...]) -> dict[str, Any]:
    """List what storing the document will repair, for somebody to check first."""

    if not repairs:
        return {}
    return {
        "reference_repairs": [
            {"code": repair.code, "page": repair.page, "text": repair.excerpt}
            for repair in repairs[:_MAX_LISTED_REPAIRS]
        ]
    }


def recover_with_pictures(payload: Mapping[str, Any], parser: Any) -> dict[str, Any]:
    """Finish a queued recovery in the worker, where pages can be rendered."""

    arguments = json.loads(
        content_codec_from_context(legacy_strategy="system").decode_text(payload["arguments"])
    )

    def crop(parts: list[str]) -> tuple[list[str], dict[str, Any], list[int]]:
        cropped = parser.crop_recovered_pictures(parts)
        return cropped, dict(parser.image_crop_sources), parser.unplaced_pictures

    service = AssemblyRecoveryService(
        DocProcessorMcpService(None, payload["user_id"])
    )
    try:
        return service.run(payload["execution_id"], "apply", **arguments, crop=crop)
    except Exception as exc:
        # Nothing was saved, so no document shows the pictures of this attempt.
        parser.discard_recovered_pictures()
        if not isinstance(exc, DocProcessorMcpServiceError):
            raise
        db.session.rollback()
        return {"state": "failed", "error_code": exc.code, "error": exc.detail}
