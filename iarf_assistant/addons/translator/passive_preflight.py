"""Pure checks against the exact leased single-copy packet, before acceptance.

This is not full product validation or a commit. The worker remains authoritative
for original-source integrity, candidate rendering and persisted targets. Every
rule here is one the worker applies as well, so that an agent can correct an
answer under its lease and never has a good one refused.
No database, source-plan reload, provider call or punctuation splitter belongs here.
"""
from __future__ import annotations

import html
import json
from collections import Counter
from collections.abc import Iterator, Mapping
from typing import Any, cast

from .block_contract import BlockContractError
from .block_notes import (
    ANNOTATION_PROFILE_NONE,
    ANNOTATION_PROFILE_RESTRAINED,
    ANNOTATION_PROFILE_STUDY,
    max_notes_per_block,
    normalize_annotation_profile,
    note_from_provider,
    validate_note_candidates,
)
from .compact_markup import (
    MAX_SENTENCE_MARKERS,
    _decode_model_entities,
    _entity_lexemes,
    parse_compact_fragment,
)
from .response_flags import block_response_flags
from .sentence_alignment import _manifest_groups
from .target_validation import must_stay_filled
from .window_contract import (
    COMPACT_WRITABLE_SOURCE_CONTRACT_VERSION,
    LOCATED_SOURCE_WRITABLE_CONTRACT_VERSION,
    NOTES_WRITABLE_SOURCE_CONTRACT_VERSION,
    SINGLE_COPY_WRITABLE_SOURCE_CONTRACT_VERSION,
    STUDY_NOTES_WRITABLE_SOURCE_CONTRACT_VERSION,
    WRITABLE_SOURCE_CONTRACT_VERSION,
    writable_response_flags,
)
from .window_execution import window_results

PREFLIGHT_CONTRACT = "translator-packet-preflight-v1"
# Packets whose answers are whole blocks without sentence markers, and the note
# profile each of them stands for.
_BLOCK_MODE_PROFILES = {
    COMPACT_WRITABLE_SOURCE_CONTRACT_VERSION: ANNOTATION_PROFILE_NONE,
    WRITABLE_SOURCE_CONTRACT_VERSION: ANNOTATION_PROFILE_NONE,
    NOTES_WRITABLE_SOURCE_CONTRACT_VERSION: ANNOTATION_PROFILE_RESTRAINED,
    STUDY_NOTES_WRITABLE_SOURCE_CONTRACT_VERSION: ANNOTATION_PROFILE_STUDY,
}
_MAX_ERRORS = 20
# Elements that keep their order and their place around other elements.
_FIXED = {"a", "br", "wbr"}
_VOID = {"br", "img", "hr", "wbr", "input", "area", "base", "embed", "link", "meta", "param", "source", "track", "col"}


def _inventory(root: Any, *, marked: bool) -> tuple[Counter, dict[str, str]]:
    elements: Counter = Counter()
    literals = {}
    for node in root.iter():
        if node is root or (marked and node.tag == "sb"):
            continue
        if not isinstance(node.tag, str) or set(node.attrib) - {"r"}:
            raise BlockContractError("compact-markup-attribute")
        elements[(node.tag, tuple(sorted(node.attrib.items())))] += 1
        if node.tag in _VOID and (node.text or len(node)):
            raise BlockContractError("compact-void-content")
        if node.tag == "lit":
            if len(node) or set(node.attrib) != {"r"} or node.attrib["r"] in literals:
                raise BlockContractError("compact-literal-shape")
            literals[node.attrib["r"]] = node.text or ""
    return elements, literals


def _require_filled_elements(source_root: Any, target_root: Any) -> None:
    """Refuse a link or a note number whose text went elsewhere, as the worker does."""

    target = _elements(target_root)
    for key, node in _elements(source_root).items():
        fixed = any((item.text or "").strip() for item in node.iter("lit"))
        if must_stay_filled(
            node.tag, "".join(node.itertext()), fixed_text=fixed
        ) and not "".join(target[key].itertext()).strip():
            raise BlockContractError("target-element-empty")


def _elements(root: Any) -> dict[tuple[str, str], Any]:
    """Name each element by its reference, or by its turn among its kind."""

    found: dict[tuple[str, str], Any] = {}
    seen: Counter = Counter()
    for node in root.iter():
        if node is root or node.tag in {"lit", "sb"}:
            continue
        reference = node.attrib.get("r")
        if reference is None:
            reference = f"#{seen[node.tag]}"
            seen[node.tag] += 1
        found[node.tag, reference] = node
    return found


def _fixed_structure(root: Any) -> tuple[list[tuple[str, ...]], dict[Any, Any]]:
    """Return the order of links, breaks and literals, and what lies inside links."""

    order: list[tuple[str, ...]] = []
    scopes: dict[Any, Any] = {}
    seen: Counter = Counter()

    def walk(node: Any, links: tuple[str, ...]) -> None:
        for child in node:
            if child.tag == "sb":
                continue
            reference = child.attrib.get("r", "")
            if child.tag == "lit":
                order.append(("lit", reference))
                continue
            if child.tag not in _FIXED:
                # Without a reference, the first <em> stands for the first <em>.
                name = reference or str(seen[child.tag])
                seen[child.tag] += not reference
                scopes[child.tag, bool(reference), name] = links
                walk(child, links)
                continue
            order.append(("open", child.tag, reference))
            walk(child, (*links, reference))
            order.append(("close", child.tag, reference))

    walk(root, ())
    return order, scopes


def _own_text(root: Any) -> str:
    """Return the text that is there to translate, without protected literals."""

    parts = [root.text or ""]
    for child in root:
        if child.tag != "lit":
            parts.append(_own_text(child))
        parts.append(child.tail or "")
    return "".join(parts)


def _decode_entities(source_root: Any, target_root: Any) -> None:
    """Read ``&amp;rsquo;`` as the worker does, unless the source spells it so."""

    literal = frozenset(
        entity for text in _texts(source_root) for entity in _entity_lexemes(text)
    )
    for node in target_root.iter():
        if node.text and node.tag != "lit":
            node.text = _decode_model_entities(node.text, preserve=literal)
        if node.tail:
            node.tail = _decode_model_entities(node.tail, preserve=literal)


def _texts(root: Any) -> Iterator[str]:
    for node in root.iter():
        if node.text and node.tag != "lit":
            yield node.text
        if node.tail:
            yield node.tail


def _reading_text(root: Any) -> str:
    """Return the text as it is rendered: elements divide it, literals do not."""

    parts = [html.escape(root.text or "")]
    for child in root:
        inner = _reading_text(child)
        parts.append(
            inner if child.tag in {"lit", "sb"} else f"<{child.tag}>{inner}</{child.tag}>"
        )
        parts.append(html.escape(child.tail or ""))
    return "".join(parts)


def _units(root: Any, *, field: bool = False) -> int:
    count = 0
    pending: list[str] = []

    def walk(node: Any) -> None:
        nonlocal count
        if node.tag == "sb":
            if node.attrib or node.text or len(node):
                raise BlockContractError("sentence-marker-shape")
            if not "".join(pending).strip():
                raise BlockContractError("sentence-marker-empty")
            pending.clear()
            count += 1
            if count > MAX_SENTENCE_MARKERS:
                raise BlockContractError("sentence-marker-limit")
            return
        if field and node is not root:
            raise BlockContractError("sentence-marker-shape")
        if node.tag in _VOID and (node.text or len(node)):
            raise BlockContractError("compact-void-content")
        if node.tag == "lit" and len(node):
            raise BlockContractError("compact-literal-shape")
        pending.append(node.text or "")
        for child in node:
            walk(child)
            pending.append(child.tail or "")
        if node.tag == "br":
            pending.append("\n")

    try:
        walk(root)
    except RecursionError as exc:
        raise BlockContractError("compact-markup-depth") from exc
    if not count:
        raise BlockContractError("sentence-marker-missing")
    if "".join(pending).strip():
        raise BlockContractError("sentence-marker-final")
    return count


def _result_shape(
    source: Mapping[str, Any], target: object, *, profile: str, marked: bool, flags: bool
) -> Mapping[str, Any]:
    if not isinstance(target, Mapping):
        raise BlockContractError("compact-result-shape")
    expected = {"n", "content", "fields"}
    if profile != ANNOTATION_PROFILE_NONE:
        expected.add("notes")
    if marked:
        expected.update({"notes", "alignment"})
    extra = set(target) - expected
    if flags:
        extra.discard("flags")
    elif profile == ANNOTATION_PROFILE_NONE and target.get("role") == source.get("role"):
        extra.discard("role")
    if extra or not expected <= set(target):
        raise BlockContractError("compact-result-shape")
    number = target.get("n")
    # The worker compares numbers, so an answer that says 1.0 is right as well.
    if isinstance(number, bool) or number != source["n"]:
        raise BlockContractError("compact-result-number")
    return target


def _block(source: Mapping[str, Any], target: Mapping[str, Any], *, marked: bool) -> Any:
    source_root = parse_compact_fragment(source["content"])
    target_root = parse_compact_fragment(target["content"], marked=marked)
    expected_elements, expected_literals = _inventory(source_root, marked=False)
    elements, literals = _inventory(target_root, marked=marked)
    if elements != expected_elements:
        raise BlockContractError("compact-markup-cardinality")
    if literals != expected_literals:
        raise BlockContractError("compact-literal-value")
    expected_order, expected_scopes = _fixed_structure(source_root)
    order, scopes = _fixed_structure(target_root)
    if order != expected_order:
        raise BlockContractError("target-fixed-reference-order")
    if scopes != expected_scopes:
        raise BlockContractError("target-fixed-token-scope")
    _decode_entities(source_root, target_root)
    if _own_text(source_root).strip() and not _own_text(target_root).strip():
        raise BlockContractError("target-text-empty")
    _require_filled_elements(source_root, target_root)
    fields = target.get("fields")
    if not isinstance(fields, list) or len(fields) != len(source["fields"]):
        raise BlockContractError("compact-field-cardinality")
    for item, expected in zip(fields, source["fields"], strict=True):
        if (
            not isinstance(item, Mapping)
            or set(item) != {"name", "value"}
            or item["name"] != expected["name"]
            or not isinstance(item["value"], str)
        ):
            raise BlockContractError("compact-field-shape")
    if marked:
        _alignment(source, target, target_root, fields)
    return target_root


def _alignment(
    source: Mapping[str, Any], target: Mapping[str, Any], target_root: Any, fields: list[Any]
) -> None:
    body_text = "".join(target_root.itertext()).strip()
    if not body_text and fields:
        if any(node.tag == "sb" for node in target_root.iter()):
            raise BlockContractError("sentence-marker-empty")
        count = sum(_units(parse_compact_fragment(item["value"], marked=True), field=True) for item in fields)
    else:
        count = _units(target_root)
    alignment = target.get("alignment")
    if not isinstance(alignment, Mapping) or set(alignment) != {"groups"}:
        raise BlockContractError("sentence-alignment-shape")
    _manifest_groups(alignment["groups"], source_count=len(source["sentences"]), target_count=count)


def _note_errors(notes: object, root: Any, *, profile: str, path: str) -> list[dict[str, Any]]:
    """Check every note of a block by itself, then the notes together."""

    if not isinstance(notes, list):
        return [{"path": path, "code": "block-note-cardinality"}]
    if profile != ANNOTATION_PROFILE_NONE and len(notes) > max_notes_per_block(profile):
        # Each anchor is looked up in the whole block, so a long list would take long.
        return [{"path": path, "code": "block-note-block-cap"}]
    fragments = {"block": _reading_text(root)}
    errors = []
    candidates = []
    for index, value in enumerate(notes):
        try:
            note = note_from_provider("block", value, order_index=index)
            validate_note_candidates((note,), fragments, annotation_profile=profile)
            candidates.append(note)
        except BlockContractError as exc:
            errors.append({"path": f"{path}/{index}", "code": exc.code})
    if not errors:
        try:
            validate_note_candidates(candidates, fragments, annotation_profile=profile)
        except BlockContractError as exc:
            errors.append({"path": path, "code": exc.code})
    return errors


def _request_diagnostic() -> dict[str, Any]:
    return {"contract": PREFLIGHT_CONTRACT, "scope": "leased_packet_only",
            "validated_blocks": 0,
            "validation_errors": [{"path": "/request/messages", "code": "window-request-contract"}]}


def _response_diagnostic() -> dict[str, Any]:
    return {"contract": PREFLIGHT_CONTRACT, "scope": "leased_packet_only",
            "validated_blocks": 0,
            "validation_errors": [{"path": "/content/results", "code": "window-response-contract"}]}


def preflight_completion(request: Mapping[str, Any], response: Mapping[str, Any]) -> dict[str, Any] | None:
    if not isinstance(request, Mapping) or request.get("source") != "translator_block_translation_window":
        return None
    messages = request.get("messages", [])
    if not isinstance(messages, list):
        return _request_diagnostic()
    # Last user-role writable message wins. The delimiter inside valid JSON is
    # escaped (json.dumps emits backslash-n, not a literal newline), so an
    # embedded source string cannot pose as the outer envelope; rsplit on the
    # literal newline delimiter is safe and no source text is logged.
    candidate_raw: str | None = None
    for message in messages:
        if not isinstance(message, Mapping) or message.get("role") != "user":
            continue
        text = message.get("content")
        if not isinstance(text, str) or "\n[writable_source target_language=" not in text:
            continue
        tail = text.rsplit("\n[writable_source target_language=", 1)[1]
        _language, separator, raw = tail.partition("]\n")
        if separator:
            candidate_raw = raw
    if candidate_raw is None:
        return None  # historical transports retain their original worker path
    try:
        writable = json.loads(candidate_raw)
    except (ValueError, TypeError, RecursionError):
        return _request_diagnostic()
    if not isinstance(writable, Mapping):
        return None
    version = writable.get("contract_version")
    marked = version in {
        SINGLE_COPY_WRITABLE_SOURCE_CONTRACT_VERSION,
        LOCATED_SOURCE_WRITABLE_CONTRACT_VERSION,
    }
    if not marked and version not in _BLOCK_MODE_PROFILES:
        return None  # historical transports retain their original worker path
    try:
        profile = (
            normalize_annotation_profile(writable.get("annotation_profile"))
            if marked
            else _BLOCK_MODE_PROFILES[version]
        )
    except BlockContractError:
        return _request_diagnostic()
    if not isinstance(response, Mapping):
        return _response_diagnostic()
    try:
        # Reads a fenced or slightly damaged answer exactly as the worker does.
        results = window_results(cast("Mapping[str, Any] | str", response.get("content")))
    except BlockContractError:
        return _response_diagnostic()
    blocks = writable.get("blocks")
    flags_enabled = writable_response_flags(writable)
    errors = []
    if not isinstance(blocks, list) or len(results) != len(blocks):
        errors.append({"path": "/content/results", "code": "window-response-cardinality"})
    else:
        notes_expected = marked or profile != ANNOTATION_PROFILE_NONE
        for index, (source, result) in enumerate(zip(blocks, results, strict=True)):
            path = f"/content/results/{index}"
            try:
                target = _result_shape(
                    source, result, profile=profile, marked=marked, flags=flags_enabled
                )
                root = _block(source, target, marked=marked)
                if notes_expected:
                    errors.extend(
                        {**error, "block_number": index + 1}
                        for error in _note_errors(
                            target["notes"], root, profile=profile, path=f"{path}/notes"
                        )
                    )
                if flags_enabled and "flags" in target:
                    block_response_flags(
                        target.get("flags"), block_id=str(index + 1), number=index + 1
                    )
            except (BlockContractError, ValueError, TypeError, KeyError) as exc:
                code = exc.code if isinstance(exc, BlockContractError) else "window-response-contract"
                errors.append({"path": path, "code": code, "block_number": index + 1})
            except RecursionError:
                errors.append({"path": path, "code": "compact-markup-depth", "block_number": index + 1})
            if len(errors) >= _MAX_ERRORS:
                del errors[_MAX_ERRORS:]
                break
    return {"contract": PREFLIGHT_CONTRACT, "scope": "leased_packet_only",
            "validated_blocks": len(blocks) if not errors else 0, "validation_errors": errors}
