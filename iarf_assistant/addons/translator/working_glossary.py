"""Live, owner-scoped model terminology, separate from frozen research dossiers.

Reuse encrypted glossary revisions and occurrence receipts. No extra database,
model provider call, fabricated human approval or mutation of prepared packets.
"""
from __future__ import annotations

import copy
import re
import unicodedata
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, cast

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from ...extensions import db
from .analysis_contract import (
    GlossaryPayload,
    private_witness,
    private_witness_candidates,
)
from .block_contract import BlockContractError, canonical_json, sha256_text
from .block_persistence import rehydrate_source_plan, require_active_source_plan
from .block_workspace_api import _load_glossary_source_plan
from .glossary_contract import (
    GlossaryKind,
    GlossaryTermInput,
    GlossaryUsage,
    GlossaryVerification,
)
from .glossary_persistence import (
    create_glossary_concept,
    create_glossary_proposals,
    glossary_occurrence_index,
    lock_glossary_proposal_as_owner,
    persist_glossary_occurrences,
    persist_glossary_revision,
    persist_new_revision_occurrences,
    rehydrate_glossary_revision,
    verify_glossary_active,
)
from .models import (
    TranslationGlossaryActive,
    TranslationGlossaryConcept,
    TranslationGlossaryRevision,
    TranslationGlossarySuggestion,
    TranslationResearchDossierGlossaryProposal,
    TranslationWindowAttempt,
)
from .refusals import EntryFailures
from .source_plan_carry import PlanCarryMap
from .window_contract import ContextSlot

GLOSSARY_CONTRACT = "translator-working-glossary-v1"
GLOSSARY_RESOLVER = "working-glossary-v1"
WINDOW_BLOCK_INDEX_CONTRACT = "translator-window-block-index-v1"
MAX_WINDOW_TERMS = 48
MAX_WINDOW_CHARS = 24_000
# Historical name; the unit is UTF-8 bytes measured via _page_bytes.
MAX_READ_CHARS = 128_000


def _sense(payload: GlossaryPayload) -> str:
    return str((payload.usage or {}).get("sense", ""))


def _normalize_match(value: object) -> str:
    """In-memory matching only; stored digests keep unicode-casefold-v1 bytes."""
    if not isinstance(value, str):
        return ""
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


# Normalized (NFKC + casefold + whitespace) script ranges where words run
# without spaces. Lookup-only substring fallback applies here; spaced scripts
# and Hangul keep strict word boundaries (no morphology analyzer claimed).
_UNSPACED_SCRIPT_RANGES: tuple[tuple[int, int], ...] = (
    (0x3400, 0x4DBF), (0x4E00, 0x9FFF), (0xF900, 0xFAFF),
    (0x2E80, 0x2EFF), (0x2F800, 0x2FA1F),
    (0x20000, 0x2A6DF), (0x2A600, 0x2B73F), (0x2B740, 0x2B81F),
    (0x2B820, 0x2CEAF), (0x2CEB0, 0x2EBE0), (0x30000, 0x3134A),
    (0x3040, 0x309F), (0x30A0, 0x30FF), (0x31F0, 0x31FF),
    (0x0E00, 0x0E7F), (0x0E80, 0x0EFF),
    (0x1000, 0x109F), (0xAA60, 0xAA7F), (0xA9E0, 0xA9FE),
    (0x1780, 0x17FF), (0x19E0, 0x19FF),
)


def _has_unspaced_script(value: str) -> bool:
    for char in value:
        point = ord(char)
        for low, high in _UNSPACED_SCRIPT_RANGES:
            if low <= point <= high:
                return True
    return False


def _contains_form(haystack_normalized: str, form: object) -> bool:
    """Word-boundary match, plus lookup-only substring for unspaced scripts.

    Short ASCII/spaced-script headwords never fire inside compounds (Rat does
    not match Beratung). Han (including supplementary ideographs),
    Hiragana/Katakana, Thai (likewise Lao/Myanmar/Khmer) also match as a plain
    substring of the normalized window text, because those scripts run without
    spaces and ``\\\\w`` boundaries would otherwise suppress every continuous
    occurrence. Hangul keeps strict boundaries: no morphology analyzer is
    claimed. This is a retrieval advisory for window assembly, not an
    automatic equivalence claim; exact anchored occurrence quotes still resolve
    by exact codepoint against the canonical source projection.
    """
    needle = _normalize_match(form)
    if not needle:
        return False
    if re.search(r"(?<!\w)" + re.escape(needle) + r"(?!\w)", haystack_normalized) is not None:
        return True
    return _has_unspaced_script(needle) and needle in haystack_normalized


def _entry(revision: Any, record: Any, *, locked: bool = False) -> dict[str, Any]:
    payload = rehydrate_glossary_revision(revision, record)
    usage = payload.usage or {}
    return {
        "concept_id": revision.concept_id,
        "revision_id": revision.id,
        "revision": revision.revision_number,
        "source_term": payload.source_term,
        "target_term": payload.target_term,
        "notes": payload.notes,
        "sense": usage.get("sense", ""),
        "match_policy": usage.get("match_policy", "preferred"),
        "source_forms": copy.deepcopy(usage.get("source_forms", [payload.source_term])),
        "accepted_target_forms": copy.deepcopy(usage.get("accepted_target_forms", [])),
        "observations": copy.deepcopy(usage.get("observations", [])),
        "provenance": usage.get("provenance", revision.author_type),
        "authority": "human_locked" if locked else "model_advisory",
        "scope": payload.scope,
        "kind": usage.get("kind", "term"),
        "verification": usage.get("verification"),
    }


def _latest_revisions(record: Any) -> list[Any]:
    latest = (
        select(TranslationGlossaryRevision.concept_id.label("concept"),
               func.max(TranslationGlossaryRevision.revision_number).label("number"))
        .where(TranslationGlossaryRevision.source_plan_id == record.id,
               TranslationGlossaryRevision.project_id == record.project_id)
        .group_by(TranslationGlossaryRevision.concept_id)
        .subquery()
    )
    return list(db.session.scalars(
        select(TranslationGlossaryRevision)
        .join(latest, (latest.c.concept == TranslationGlossaryRevision.concept_id)
              & (latest.c.number == TranslationGlossaryRevision.revision_number))
        .order_by(TranslationGlossaryRevision.concept_id)
    ))


def _current_revisions(record: Any) -> list[tuple[Any, bool]]:
    """Only current proposals and human decisions; never resurrect rejects.

    Pinned dossier terminology remains discoverable for subsequent edits via
    its concept_id: currently-proposed dossier revisions appear as ordinary
    model-advisory entries. A linked revision is hidden only when every
    dossier link to it corresponds to a rejected external suggestion with the
    exact same dossier revision, source, target and notes; unrelated reviewer
    rows, other dossiers, or different targets never hide it, and an identical
    proposal reused by another still-proposed dossier stays visible.
    Superseded revisions are hidden because only the latest per concept lists.
    Each item is ``(revision, locked)``; a locked revision is the verified
    active human lock.
    """
    latest = _latest_revisions(record)
    if not latest:
        return []
    link_map = _dossier_links_map(record)
    rejected_keys = _rejected_suggestion_keys(record)
    # One read of the plan's lock pointers instead of a lookup per concept,
    # most of which find none.
    actives = {
        active.concept_id: active
        for active in db.session.scalars(
            select(TranslationGlossaryActive)
            .join(TranslationGlossaryConcept,
                  TranslationGlossaryConcept.id == TranslationGlossaryActive.concept_id)
            .where(TranslationGlossaryConcept.source_plan_id == record.id,
                   TranslationGlossaryConcept.project_id == record.project_id)
        )
    }
    result: list[tuple[Any, bool]] = []
    for revision in latest:
        active = actives.get(revision.concept_id)
        if active is not None:
            result.append((verify_glossary_active(active), True))
        elif revision.revision_state != "proposal" or _is_hidden_link(revision, record, link_map, rejected_keys):
            continue
        else:
            result.append((revision, False))
    return result


def _entries(record: Any) -> list[dict[str, Any]]:
    return [_entry(revision, record, locked=locked) for revision, locked in _current_revisions(record)]


def _dossier_links_map(record: Any) -> dict[str, set[str]]:
    """Glossary revision id to exact linked dossier revision ids."""
    rows = db.session.scalars(
        select(TranslationResearchDossierGlossaryProposal)
        .where(TranslationResearchDossierGlossaryProposal.source_plan_id == record.id,
               TranslationResearchDossierGlossaryProposal.project_id == record.project_id)
    ).all()
    link_map: dict[str, set[str]] = {}
    for link in rows:
        link_map.setdefault(link.glossary_revision_id, set()).add(link.dossier_revision_id)
    return link_map


def _rejected_suggestion_keys(record: Any) -> set[tuple[str, str, str, str | None]]:
    """Exact keys of rejected external dossier suggestions, never approvals."""
    rows = db.session.scalars(
        select(TranslationGlossarySuggestion)
        .where(TranslationGlossarySuggestion.source_plan_id == record.id,
               TranslationGlossarySuggestion.project_id == record.project_id,
               TranslationGlossarySuggestion.state == "rejected",
               TranslationGlossarySuggestion.proposer_kind == "external")
    ).all()
    keys: set[tuple[str, str, str, str | None]] = set()
    for row in rows:
        dossier_id = getattr(row, "dossier_revision_id", None)
        if not dossier_id:
            continue
        source = row.source_term.strip() if isinstance(row.source_term, str) else row.source_term
        target = row.target_term.strip() if isinstance(row.target_term, str) else row.target_term
        notes = row.notes if row.notes else None
        keys.add((dossier_id, source, target, notes))
    return keys


def _is_hidden_link(revision: Any, record: Any, link_map: dict[str, set[str]],
                    rejected_keys: set[tuple[str, str, str, str | None]]) -> bool:
    """Hide only exact rejected links; reviewer rows and other targets stay."""
    dossier_ids = link_map.get(revision.id)
    if not dossier_ids:
        return False
    try:
        payload = rehydrate_glossary_revision(revision, record)
    except BlockContractError:
        return True
    notes = payload.notes if payload.notes else None
    return bool(dossier_ids) and all(
        (dossier_id, payload.source_term, payload.target_term, notes) in rejected_keys
        for dossier_id in dossier_ids
    )


def _current_lemma_map(record: Any) -> dict[tuple[str, str], dict[str, str]]:
    """Verified CURRENT concept map keyed by NFKC lemma and sense.

    Built per proposal batch from the owner- and source-plan-scoped current
    entries (latest revision per concept, exact rejected dossier links hidden,
    human locks included). Legacy ``normalized_term`` digests are casefold-only
    and miss NFKC equivalents such as fullwidth forms, so this map compares the
    CURRENT ``_normalize_match`` (NFKC + casefold + whitespace) lemma AND sense.
    Stored ``normalized_term`` hashes, profiles, and historical receipts are
    untouched. Different senses are distinct keys and remain allowed.
    """
    mapping: dict[tuple[str, str], dict[str, str]] = {}
    for entry in _entries(record):
        key = (_normalize_match(entry.get("source_term")),
               _normalize_match(entry.get("sense", "")))
        if not key[0]:
            continue
        mapping.setdefault(key, {})[str(entry["concept_id"])] = str(entry.get("authority", ""))
    return mapping


def _map_collision(mapping: dict[tuple[str, str], dict[str, str]],
                   *, key: tuple[str, str], self_concept_id: str | None) -> tuple[str, str] | None:
    """Return the code and the other concept that holds this lemma and sense."""
    others = {cid: auth for cid, auth in mapping.get(key, {}).items()
              if cid != self_concept_id}
    for concept_id, authority in others.items():
        if authority == "human_locked":
            return "glossary-human-locked", concept_id
    return next((("glossary-concept-exists", concept_id) for concept_id in others), None)


class GlossaryEntryConflict(BlockContractError):
    """Entries of a batch that cannot be saved, each named without its text."""

    def __init__(self, failures: EntryFailures):
        super().__init__(failures.code)
        self.detail = failures.detail


def _about_conflict(code: str, concept_id: str, batch: dict[str, int]) -> str:
    """Name the other holder of a term: an entry of this batch or a saved concept."""
    if concept_id in batch:
        return f"same term and sense as entry {batch[concept_id] + 1} of this call"
    if code == "glossary-human-locked":
        return f"concept_id {concept_id}"
    return f"concept_id {concept_id}, revision {_latest_revision_number(concept_id)}"


def _latest_revision_number(concept_id: str) -> int | None:
    return db.session.scalar(
        select(func.max(TranslationGlossaryRevision.revision_number))
        .where(TranslationGlossaryRevision.concept_id == concept_id))


def _map_upsert(mapping: dict[tuple[str, str], dict[str, str]], *,
                concept_id: str, lemma: str, sense: str, authority: str = "model_advisory") -> None:
    key = (lemma, sense)
    for existing_key in list(mapping):
        if concept_id in mapping[existing_key]:
            del mapping[existing_key][concept_id]
            if not mapping[existing_key]:
                del mapping[existing_key]
    mapping.setdefault(key, {})[concept_id] = authority


def _page_bytes(page: Any) -> int:
    """Honest UTF-8 response size; len(str) counts codepoints, not bytes."""
    return len(canonical_json(page).encode("utf-8"))


GLOSSARY_VERIFICATION_FILTERS = frozenset({"verified", "unverified", "coined", "unstated"})


def _verification_state(entry: dict[str, Any]) -> str:
    return entry.get("verification") or "unstated"


def read_glossary(project: Any, *, query: str = "", offset: int = 0, limit: int = 50,
                  include_observations: bool = True,
                  verification: str | None = None) -> dict[str, Any]:
    """Bounded paginated read with an honest byte budget, never silent loss.

    Concepts are the pagination unit (one latest revision per concept, so the
    per-request scan is over terminology concepts, not book blocks). The
    ``limit`` cap (max 200) bounds entry count; ``MAX_READ_CHARS`` bounds
    actual UTF-8 response bytes: when a full page would exceed the budget, tail
    entries move to the next page via an honest ``next_offset`` instead of
    being silently dropped. A single entry that still exceeds the budget is
    returned once, explicitly marked ``oversized_entry`` in pagination, so the
    caller can retry with ``include_observations=False``; pagination still
    advances and never loops. ``include_observations=False`` returns a bounded
    compact projection (observations replaced by an explicit
    ``observation_count``) for cheap polling; full evidence stays available
    on the next read.
    """
    if (not isinstance(query, str) or len(query) > 1000
            or type(offset) is not int or offset < 0
            or type(limit) is not int or not 1 <= limit <= 200
            or not isinstance(include_observations, bool)
            or (verification is not None and verification not in GLOSSARY_VERIFICATION_FILTERS)):
        raise BlockContractError("glossary-read-parameters")
    record, _ = _load_glossary_source_plan(project)
    entries = _entries(record)
    by_verification: dict[str, int] = dict.fromkeys(
        ("verified", "unverified", "coined", "unstated"), 0)
    for entry in entries:
        by_verification[_verification_state(entry)] += 1
    if verification is not None:
        entries = [entry for entry in entries if _verification_state(entry) == verification]
    needle = _normalize_match(query)
    if needle:
        normalized_entries = []
        for entry in entries:
            haystacks = [_normalize_match(value) for value in
                         (entry["source_term"], entry["target_term"], entry["sense"], *entry["source_forms"])]
            if any(needle in haystack for haystack in haystacks):
                normalized_entries.append(entry)
        entries = normalized_entries
    total = len(entries)
    page = [copy.deepcopy(item) for item in entries[offset:offset + limit]]
    if not include_observations:
        for item in page:
            item["observation_count"] = len(item.get("observations", []))
            item["observations"] = []
    truncated_by_budget = False
    while len(page) > 1 and _page_bytes(page) > MAX_READ_CHARS:
        page.pop()
        truncated_by_budget = True
    if page:
        next_offset = offset + len(page) if offset + len(page) < total else None
    else:
        next_offset = offset if offset < total else None
    pagination: dict[str, Any] = {"offset": offset, "limit": limit, "total": total,
                       "next_offset": next_offset}
    if truncated_by_budget:
        pagination["truncated_by_budget"] = True
    if len(page) == 1 and _page_bytes(page) > MAX_READ_CHARS:
        pagination["oversized_entry"] = True
    if not include_observations:
        pagination["compact"] = "observations_omitted"
    return {
        "contract": GLOSSARY_CONTRACT,
        "project_id": project.id,
        "source_plan_id": record.id,
        "items": page,
        "pagination": pagination,
        "summary": {"total": sum(by_verification.values()), "by_verification": by_verification},
    }


def _observations(plan: Any, term: GlossaryTermInput) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Resolve exact quotes to codepoint offsets in the canonical projection.

    Quotes resolve against the canonical ``source_projection`` (Unicode
    codepoints, not bytes, not writable-packet rendering). A phrase spanning
    translatable inline formatting is valid only when the whole span is
    contiguously covered by translatable slots; the occurrence validator
    rejects spans crossing protected, template, or identifier gaps. This is
    deliberately narrow: no fuzzy spanning is attempted. Quote the exact
    visible surface, including spacing and punctuation; use occurrence_index
    when the quote repeats in the block.
    """
    blocks = {block.id: block for block in plan.blocks}
    stored, positions = [], []
    for request in term.occurrences:
        block = blocks.get(request.block_id)
        if block is None:
            raise BlockContractError("glossary-occurrence-owner")
        starts = []
        cursor = 0
        while (found := block.projection.find(request.quote, cursor)) >= 0:
            starts.append(found)
            cursor = found + len(request.quote)
            if len(starts) > 4096:
                raise BlockContractError("glossary-occurrence-limit")
        if not starts:
            raise BlockContractError("glossary-quote-not-found")
        if request.occurrence_index is None and len(starts) != 1:
            raise BlockContractError("glossary-quote-ambiguous")
        index = (request.occurrence_index or 1) - 1
        if index >= len(starts):
            raise BlockContractError("glossary-occurrence-range")
        start = starts[index]
        end = start + len(request.quote)
        anchor_id = request.anchor_id
        if anchor_id is None:
            enclosing = [a for a in block.anchors if a.start <= start and end <= a.end]
            if len(enclosing) == 1:
                anchor_id = enclosing[0].id
        stored.append({"block_id": block.id, "anchor_id": anchor_id,
                       "start_offset": start, "end_offset": end,
                       "surface_form": block.projection[start:end]})
        positions.append({"coordinate_system": "source_projection", "block_id": block.id,
                          "anchor_id": anchor_id, "start_offset": start, "end_offset": end})
    return stored, positions


def propose_glossary(project: Any, *, source_plan_id: str, entries: Sequence[Any],
                     idempotency_key: str, provenance: str = "passive-executor") -> dict[str, Any]:
    """Atomic batch append under the active-plan write fence; caller owns commit."""
    if (not isinstance(idempotency_key, str) or not idempotency_key.strip()
            or len(idempotency_key) > 160 or not 1 <= len(entries) <= 32
            or not isinstance(provenance, str) or not provenance.strip() or len(provenance) > 1000):
        raise BlockContractError("glossary-proposal-parameters")
    terms = [GlossaryTermInput.model_validate(entry) for entry in entries]
    record, _ = _load_glossary_source_plan(project)

    def _fingerprint_entry(term: GlossaryTermInput) -> dict[str, Any]:
        # kind and verification arrived with usage v3; leaving them out when
        # unset keeps earlier request fingerprints, and so exact retries, valid.
        value = term.model_dump()
        for key in ("kind", "verification"):
            if value.get(key) is None:
                value.pop(key, None)
        return value

    if record.id != source_plan_id:
        raise BlockContractError("source-plan-active-conflict")
    # Verify source/resolve quotes before obtaining the SQLite writer lock.
    # The subsequent active-plan fence prevents a source transition mid-edit.
    plan = rehydrate_source_plan(record) if any(term.occurrences for term in terms) else None
    failures = EntryFailures()
    resolved: list[tuple[list[dict[str, Any]], list[dict[str, Any]]] | None] = []
    for index, term in enumerate(terms):
        try:
            resolved.append(_observations(plan, term) if term.occurrences else ([], []))
        except BlockContractError as exc:
            failures.add(exc.code, index)
            resolved.append(None)
    # Verify the glossary before others have to wait. Under the lock it is read
    # again, and only what has been added meanwhile still has to be verified.
    _current_lemma_map(record)
    # The entries are also compared with the glossary before any is refused.
    require_active_source_plan(project.id, source_plan_id, lock=True)
    saved: list[dict[str, Any]] = []
    request = {"source_plan_id": record.id,
               "entries": [_fingerprint_entry(item) for item in terms], "provenance": provenance}
    fingerprint = private_witness(request, purpose="translator-working-glossary-request-v1")
    accepted_fingerprints = private_witness_candidates(
        request, purpose="translator-working-glossary-request-v1")
    # Whole-batch savepoint: a later term failure rolls back earlier flushed
    # terms in this batch without touching previously committed revisions.
    # The caller still owns the outer commit. The snapshot below is taken
    # after require_active_source_plan(lock=True) holds the active-plan
    # write/row fence, so concurrent writers serialize on that fence.
    # Duplicates are decided by the verified current entries alone (owner +
    # source-plan scoped, exact rejected links hidden, human locks included),
    # on NFKC + casefold + whitespace lemma AND sense. A headword that was
    # corrected is free again, and the map also covers the earlier entries of
    # this batch. Stored hashes/profiles and historical receipts are unchanged.
    current_map = _current_lemma_map(record)

    with db.session.begin_nested():
        seen_concepts: set[str] = set()
        batch: dict[str, int] = {}
        for index, term in enumerate(terms):
            if term.concept_id is not None:
                if term.concept_id in seen_concepts:
                    failures.add("glossary-revision-conflict", index, "concept_id sent twice")
                    continue
                seen_concepts.add(term.concept_id)
            # Receipt identity binds the whole batch, including its length. Exact
            # retries survive key rotation and never append another revision.
            revision_id = str(uuid.uuid5(uuid.NAMESPACE_URL,
                f"carlina:working-glossary:{project.id}:{record.id}:{idempotency_key}:{index}"))
            existing = db.session.get(TranslationGlossaryRevision, revision_id)
            if existing is not None:
                old = rehydrate_glossary_revision(existing, record)
                if (old.usage or {}).get("request_fingerprint") not in accepted_fingerprints:
                    raise BlockContractError("glossary-idempotency-conflict")
                saved.append(_entry(existing, record))
                _map_upsert(current_map, concept_id=existing.concept_id,
                            lemma=_normalize_match(old.source_term),
                            sense=_normalize_match(_sense(old)),
                            authority="human_locked" if db.session.get(
                                TranslationGlossaryActive, existing.concept_id) is not None else "model_advisory")
                continue
            previous = None
            if term.concept_id is not None:
                concept = db.session.get(TranslationGlossaryConcept, term.concept_id)
                if (concept is None or concept.project_id != project.id
                        or concept.source_plan_id != record.id or concept.owner_user_id != project.user_id):
                    failures.add("glossary-concept-owner", index)
                    continue
                active = db.session.get(TranslationGlossaryActive, concept.id)
                if active is not None:
                    verify_glossary_active(active)
                    failures.add("glossary-human-locked", index, f"concept_id {concept.id}")
                    continue
                latest = TranslationGlossaryRevision.query.filter_by(concept_id=concept.id).order_by(
                    TranslationGlossaryRevision.revision_number.desc()).first()
                if latest is None or latest.revision_number != term.expected_revision:
                    current = latest.revision_number if latest is not None else None
                    failures.add("glossary-revision-conflict", index,
                                 f"concept_id {concept.id}, revision {current}")
                    continue
                previous = rehydrate_glossary_revision(latest, record)
            else:
                if term.expected_revision != 0:
                    failures.add("glossary-revision-conflict", index, "no concept_id")
                    continue
                concept = None
            # CURRENT NFKC duplicate fence (legacy digests miss equivalents).
            # Same lemma + same sense on another concept is blocked; different
            # senses stay allowed. Locked collisions report human-locked.
            _lemma = _normalize_match(term.source_term)
            _sense_key = _normalize_match(term.sense)
            _collision = _map_collision(current_map, key=(_lemma, _sense_key),
                                        self_concept_id=term.concept_id)
            if _collision is not None:
                failures.add(_collision[0], index, _about_conflict(*_collision, batch))
                continue
            evidence = resolved[index]
            if evidence is None:
                continue
            if concept is None:
                concept = create_glossary_concept(record)
            batch[concept.id] = index
            forms = term.source_forms
            if forms is None:
                forms = list((previous.usage or {}).get("source_forms", [])) if previous is not None else []
            target_forms = term.accepted_target_forms
            if target_forms is None:
                target_forms = list((previous.usage or {}).get("accepted_target_forms", [])) if previous is not None else []
            observations, positions = evidence
            forms = list(dict.fromkeys([term.source_term, *forms, *[item["surface_form"] for item in observations]]))
            target_forms = list(dict.fromkeys(form for form in target_forms if form != term.target_term))
            previous_usage = (previous.usage or {}) if previous is not None else {}
            kind = cast(GlossaryKind, term.kind or previous_usage.get("kind", "term"))
            verification = cast(GlossaryVerification | None,
                                term.verification if term.verification is not None
                                else previous_usage.get("verification"))
            if kind == "do_not_translate" and term.target_term != term.source_term:
                failures.add("glossary-do-not-translate", index)
                continue
            usage = GlossaryUsage(sense=term.sense, match_policy=term.match_policy,
                source_forms=forms, accepted_target_forms=target_forms,
                observations=observations, provenance=provenance,
                request_fingerprint=fingerprint, kind=kind, verification=verification)
            payload = GlossaryPayload(source_term=term.source_term, target_term=term.target_term,
                                      notes=term.notes, usage=usage.model_dump())
            try:
                revision = persist_glossary_revision(record, concept, payload=payload,
                    author_type="model", revision_state="proposal", revision_id=revision_id)
            except IntegrityError as exc:
                # Concurrent writer won the same deterministic revision id or
                # the same (concept, revision_number). Fail closed as a write
                # fence conflict; a retry with the same key reuses the winner
                # idempotently via the revision_id lookup above.
                raise BlockContractError("glossary-revision-conflict") from exc
            if positions:
                persist_glossary_occurrences(revision, positions, verified_plan=plan)
            saved.append(_entry(revision, record))
            _map_upsert(current_map, concept_id=concept.id,
                        lemma=_normalize_match(term.source_term),
                        sense=_normalize_match(term.sense))
        if failures:
            raise GlossaryEntryConflict(failures)
    return {"contract": GLOSSARY_CONTRACT, "project_id": project.id,
            "source_plan_id": record.id, "items": saved,
            "authority": "model_advisory", "applies_to": "newly_prepared_windows"}


def snapshot_current_glossary_entries(record: Any) -> list[dict[str, Any]]:
    """One verified CURRENT entries snapshot for reuse across packing probes.

    Snapshot once per packing pass (refreshed per repack and per newly
    admitted window) so terminology reads stay O(windows) instead of
    O(probes). Entries are shared read-only; callers must not mutate them.
    """
    return _entries(record)


def build_glossary_slot(record: Any, plan: Any, window: Any, *,
                        entries: list[dict[str, Any]] | None = None) -> ContextSlot | None:
    """Bounded relevant terminology, already-inflected forms kept as evidence.

    ``entries`` is a snapshot chosen by the caller. Without one, only model
    proposals are used, because locks belong to the baseline.
    """
    block_ids = set(window.block_ids)
    text = _normalize_match(" ".join(
        block.projection for block in plan.blocks if block.id in block_ids))
    selected = []
    if entries is None:
        entries = [entry for entry in _entries(record) if entry["authority"] == "model_advisory"]
    for entry in entries:
        if any(_contains_form(text, form) for form in entry["source_forms"]):
            item = {key: entry[key] for key in (
                "concept_id", "revision_id", "source_term", "target_term", "sense",
                "match_policy", "source_forms", "notes", "authority")}
            if entry.get("kind", "term") != "term":
                item["kind"] = entry["kind"]
            if entry.get("verification") is not None:
                item["verification"] = entry["verification"]
            # The baseline shows them for a locked term, so this has to as well.
            if entry["authority"] == "human_locked" and entry["accepted_target_forms"]:
                item["accepted_target_forms"] = entry["accepted_target_forms"]
            selected.append(item)
    if not selected:
        return None
    # When a window has more terms than fit, the owner's come first.
    selected.sort(key=lambda item: item["authority"] != "human_locked")
    total = len(selected)
    selected = selected[:MAX_WINDOW_TERMS]
    while selected:
        content = canonical_json({"contract_version": GLOSSARY_CONTRACT, "terms": selected,
            "omitted_terms": total - len(selected),
            "guidance": "Use terms contextually; preferred mappings may inflect. Exact mappings request fixed spelling. Different senses are not interchangeable. Human-locked constraints win. This is a frozen snapshot of live model proposals, not new research."})
        if len(content) <= MAX_WINDOW_CHARS:
            break
        selected.pop()
    if not selected:
        raise BlockContractError("glossary-window-budget")
    return ContextSlot("terminology_guidance", content,
        {"resolver": GLOSSARY_RESOLVER, "source_plan_id": record.id},
        f"working-glossary:{record.id}:{window.order}", "1", sha256_text(content), {}, required=True)


def window_block_index_for_dispatch(record: Any, plan: Any, window: Any) -> dict[str, Any]:
    """Read-only n to canonical block/sentence identity for passive packets.

    Writable source blocks use packet-local ``n`` (1-based, window order).
    Glossary occurrence evidence requires canonical ``block_id`` (plus optional
    sentence ``anchor_id``). This mapping lets a passive executor build exact
    quotes without extra outline fetches. It is dispatch metadata only: window
    packet messages, slots and response schema are unchanged, so frozen and
    replayed attempts are unaffected. Executors must ignore unknown contracts.
    """
    by_id = {block.id: block for block in plan.blocks}
    blocks: list[dict[str, Any]] = []
    for position, block_id in enumerate(tuple(window.block_ids), 1):
        block = by_id.get(block_id)
        if block is None:
            raise BlockContractError("glossary-occurrence-owner")
        sentences = [
            {"n": anchor.order, "anchor_id": anchor.id}
            for anchor in sorted(block.anchors, key=lambda item: item.order)
        ]
        blocks.append({"n": position, "block_id": block.id, "sentences": sentences})
    return {
        "contract_version": WINDOW_BLOCK_INDEX_CONTRACT,
        "source_plan_id": record.id,
        "window_order": window.order,
        "blocks": blocks,
    }


def glossary_slot_for_window(operation: Any, record: Any, plan: Any, window: Any,
                             *, verified_evidence: Any = None) -> ContextSlot | None:
    """Reuse the stored glossary snapshot whenever a packet already exists."""
    attempts = TranslationWindowAttempt.query.filter_by(operation_id=operation.id,
        source_plan_id=record.id, window_order=window.order).all()
    matching = [a for a in attempts if tuple(a.block_ids_json) == tuple(window.block_ids)]
    if matching:
        from .window_persistence import rehydrate_window_attempt
        # All retry descendants use the original lexical snapshot. Do not pick
        # a convenient timestamp or mutate a previously leased request.
        snapshots = []
        for attempt in matching:
            packet = rehydrate_window_attempt(attempt, record, verified_plan=plan,
                                               verified_evidence=verified_evidence)
            slots = [s for s in packet.slots if s.provenance.get("resolver") == GLOSSARY_RESOLVER]
            if len(slots) > 1:
                raise BlockContractError("glossary-window-snapshot")
            snapshots.append(slots[0] if slots else None)
        fingerprints = {slot.artifact_hash if slot else None for slot in snapshots}
        if len(fingerprints) != 1:
            raise BlockContractError("glossary-window-snapshot")
        return snapshots[0]
    return build_glossary_slot(record, plan, window)


@dataclass(frozen=True, slots=True)
class CarriedGlossaryConcept:
    """One concept carried from a predecessor plan, as its receipt records it."""

    predecessor_concept_id: str
    predecessor_revision_id: str
    predecessor_record_hash: str
    successor_concept_id: str
    successor_revision_id: str
    successor_revision_number: int
    locked: bool
    relocked: bool
    occurrence_count: int
    dropped_observation_count: int
    skipped_occurrence_count: int

    def receipt(self) -> dict[str, object]:
        return {
            "predecessor_concept_id": self.predecessor_concept_id,
            "predecessor_revision_id": self.predecessor_revision_id,
            "predecessor_record_hash": self.predecessor_record_hash,
            "successor_concept_id": self.successor_concept_id,
            "successor_revision_id": self.successor_revision_id,
            "locked": self.locked,
            "relocked": self.relocked,
            "occurrences": self.occurrence_count,
            "dropped_observations": self.dropped_observation_count,
            "skipped_occurrences": self.skipped_occurrence_count,
        }


def _carried_usage(
    usage: dict[str, object] | None, carry: PlanCarryMap
) -> tuple[dict[str, object] | None, int]:
    """Move retained source observations through the block map."""
    if usage is None:
        return None, 0
    moved: list[dict[str, object]] = []
    dropped = 0
    for observation in cast(list[dict[str, Any]], usage.get("observations") or []):
        span = carry.source_span(str(observation["block_id"]),
                                 int(observation["start_offset"]), int(observation["end_offset"]))
        if span is None:
            dropped += 1
            continue
        block, start, end = span
        anchor_id = observation.get("anchor_id")
        moved.append({**observation, "block_id": block.successor_block_id,
                      "anchor_id": block.anchor_map.get(anchor_id) if isinstance(anchor_id, str) else None,
                      "start_offset": start, "end_offset": end})
    return {**copy.deepcopy(usage), "observations": moved}, dropped


# Validation failures of one span, raised before anything is written. An
# observation can outlive a later edit of the source term, and such a span no
# longer validates: it is skipped, not carried, and counted. Any other
# failure, such as a corrupt revision or a locked database, aborts.
_STALE_OCCURRENCE_CODES = frozenset({
    "glossary-occurrence-owner", "glossary-occurrence-range",
    "glossary-occurrence-term", "glossary-occurrence-anchor",
})


def _observation_coordinates(usage: dict[str, object] | None) -> list[dict[str, object]]:
    """Occurrence coordinates of carried observations."""
    return [
        {"coordinate_system": "source_projection", "block_id": item["block_id"],
         "anchor_id": item.get("anchor_id"), "start_offset": item["start_offset"],
         "end_offset": item["end_offset"]}
        for item in cast(list[dict[str, Any]], (usage or {}).get("observations") or [])
    ]


@dataclass(frozen=True)
class LoadedGlossary:
    """One plan's current glossary revisions, verified before a carry."""

    source_plan_id: str
    # The plan's concepts and revisions, held so the session keeps them.
    rows: tuple[Any, ...]
    current: tuple[tuple[Any, bool, GlossaryPayload], ...]


def load_glossary(predecessor_record: Any) -> LoadedGlossary:
    """Read and verify the visible working glossary of one plan.

    The result is only as current as the transaction it was read in; a
    caller that reads it before taking the active-plan lock must prove that
    nothing was committed since, as an owner correction does.
    """
    # Hold the plan's concepts and revisions in the session while they are
    # verified, so a revision's concept and lineage are found without a read
    # each. The session keeps only rows something still references.
    rows = (
        *db.session.scalars(select(TranslationGlossaryConcept).where(
            TranslationGlossaryConcept.source_plan_id == predecessor_record.id)).all(),
        *db.session.scalars(select(TranslationGlossaryRevision).where(
            TranslationGlossaryRevision.source_plan_id == predecessor_record.id)).all(),
    )
    return LoadedGlossary(
        source_plan_id=predecessor_record.id,
        rows=rows,
        current=tuple(
            (revision, locked, rehydrate_glossary_revision(revision, predecessor_record))
            for revision, locked in _current_revisions(predecessor_record)
        ),
    )


def carry_glossary(predecessor_record: Any, successor_record: Any, *, successor_plan: Any,
                   carry: PlanCarryMap, loaded: LoadedGlossary | None = None,
                   ) -> tuple[CarriedGlossaryConcept, ...]:
    """Copy the visible working glossary of one plan onto another plan.

    Each concept's current revision becomes revision 1 of a new concept on the
    successor, with its observations moved through ``carry``. Unlocked
    proposals keep their authorship. A human lock is carried as a ``system``
    proposal, the only unlocked authorship the persistence layer accepts for
    it, and is then locked again by the owner's own save, which refuses
    unless the current request is authenticated as the project owner. It is
    never left unlocked: the workspace treats an unlocked ``system`` proposal
    as corrupt. Superseded, reviewed and rejected revisions are not carried;
    they stay on the predecessor plan. The caller owns the transaction and
    records the returned provenance. ``loaded`` is the predecessor's glossary
    from ``load_glossary`` when it was read earlier in the same transaction.
    """
    if (successor_record.project_id != predecessor_record.project_id
            or successor_record.id == predecessor_record.id
            or carry.predecessor_plan_id != predecessor_record.id
            or carry.successor_plan_id != successor_record.id
            or (loaded is not None and loaded.source_plan_id != predecessor_record.id)):
        raise BlockContractError("glossary-carry-scope")
    if loaded is None:
        # Read the plan's concepts and revisions first, so each is found in
        # the session while verified; the not-empty check precedes their
        # verification, as it always has.
        held = (
            db.session.scalars(select(TranslationGlossaryConcept).where(
                TranslationGlossaryConcept.source_plan_id == predecessor_record.id)).all(),
            db.session.scalars(select(TranslationGlossaryRevision).where(
                TranslationGlossaryRevision.source_plan_id == predecessor_record.id)).all(),
        )
        current = _current_revisions(predecessor_record)
    else:
        held = loaded.rows
        current = [(revision, locked) for revision, locked, _payload in loaded.current]
    if current and TranslationGlossaryConcept.query.filter_by(
            source_plan_id=successor_record.id).first() is not None:
        raise BlockContractError("glossary-carry-target-not-empty")
    if not current:
        return ()
    moved_payloads: list[tuple[GlossaryPayload, dict[str, object] | None, int]] = []
    for index, (revision, _locked) in enumerate(current):
        payload = (
            loaded.current[index][2]
            if loaded is not None
            else rehydrate_glossary_revision(revision, predecessor_record)
        )
        usage, dropped = _carried_usage(payload.usage, carry)
        moved_payloads.append((GlossaryPayload(
            source_term=payload.source_term, target_term=payload.target_term,
            notes=payload.notes, scope=payload.scope, usage=usage), usage, dropped))
    created = create_glossary_proposals(successor_record, [
        (moved, "system" if locked else revision.author_type)
        for (revision, locked), (moved, _usage, _dropped)
        in zip(current, moved_payloads, strict=True)
    ])
    heads = []
    for (_revision, locked), (moved, _usage, _dropped), (concept, head) in zip(
            current, moved_payloads, created, strict=True):
        if locked:
            # The owner's own save, one concept at a time: a lock is only
            # ever minted by winning its approval request.
            head = lock_glossary_proposal_as_owner(successor_record, concept, head, moved,
                                                   expected_active_version=0)
        heads.append(head)
    # One lookup of the successor's blocks and anchors serves every concept.
    counts = persist_new_revision_occurrences(
        [(head, _observation_coordinates(usage))
         for head, (_moved, usage, _dropped) in zip(heads, moved_payloads, strict=True)],
        verified_plan=successor_plan,
        index=glossary_occurrence_index(successor_record, successor_plan),
        skip_codes=_STALE_OCCURRENCE_CODES,
    )
    del held
    return tuple(
        CarriedGlossaryConcept(
            predecessor_concept_id=revision.concept_id, predecessor_revision_id=revision.id,
            predecessor_record_hash=revision.record_hash, successor_concept_id=concept.id,
            successor_revision_id=head.id, successor_revision_number=head.revision_number,
            locked=locked, relocked=locked, occurrence_count=written,
            dropped_observation_count=dropped, skipped_occurrence_count=skipped)
        for (revision, locked), (_moved, _usage, dropped), (concept, _proposal), head, (written, skipped)
        in zip(current, moved_payloads, created, heads, counts, strict=True))
