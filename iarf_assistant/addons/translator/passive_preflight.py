"""Pure checks against the exact leased packet, before acceptance.

This is not full product validation or a commit. The worker remains authoritative
for original-source integrity, candidate rendering and persisted targets. Every
rule here is one the worker applies as well, so that an agent can correct an
answer under its lease and never has a good one refused.
No database, source-plan reload, provider call or punctuation splitter belongs here.
"""
from __future__ import annotations

import html
import json
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator, Mapping
from itertools import count
from typing import Any, NamedTuple, cast

from .block_analysis import (
    AnalysisScope,
    parse_analysis_map_result,
    parse_analysis_reduce_result,
)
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
from .fixed_places import FixedPlaces, Inline, is_note_mark, same_place
from .numbered_analysis import FindingsError, packet_numbers, read_findings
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
# Here a raised number belongs to the code and not to a note.
_CODE = {"code", "pre", "samp", "kbd", "var"}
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


class _Element(NamedTuple):
    """An element with the references of the links around it."""

    node: Any
    links: tuple[str, ...]


def _require_filled_elements(source_root: Any, target_root: Any) -> None:
    """Refuse a link or a note number whose text went elsewhere, as the worker does."""

    for source, target in _paired_elements(source_root, target_root):
        node = source.node
        fixed = any((item.text or "").strip() for item in node.iter("lit"))
        if must_stay_filled(
            node.tag, "".join(node.itertext()), fixed_text=fixed
        ) and not "".join(target.node.itertext()).strip():
            raise BlockContractError("target-element-empty")


def _paired_elements(
    source_root: Any, target_root: Any
) -> list[tuple[_Element, _Element]]:
    """Find the source of each element: by its reference, or by the links around it."""

    waiting: dict[tuple[str, str | None], list[_Element]] = defaultdict(list)
    for element in _elements(source_root):
        waiting[element.node.tag, element.node.attrib.get("r")].append(element)
    pairs: list[tuple[_Element, _Element]] = []
    for element in _elements(target_root):
        sources = waiting[element.node.tag, element.node.attrib.get("r")]
        turn = same_place((source.links for source in sources), element.links)
        pairs.append((sources.pop(turn), element))
    return pairs


def _elements(root: Any, links: tuple[str, ...] = ()) -> Iterator[_Element]:
    for node in root:
        if node.tag in {"lit", "sb"}:
            continue
        yield _Element(node, links)
        inside = (*links, node.attrib.get("r", "")) if node.tag in _FIXED else links
        yield from _elements(node, inside)


def _unlinked_notes(root: Any) -> frozenset[str]:
    """Find the references of <sup r="3"><lit r="4">1</lit></sup>: notes without a link.

    Some books have a <span> in the place of <sup>.
    """

    in_code = {part for node in root.iter() if node.tag in _CODE for part in node.iter()}
    return frozenset(
        node.attrib["r"]
        for node in root.iter()
        if node.tag in {"sup", "span"}
        and "r" in node.attrib
        and node not in in_code
        and len(node)
        and not _own_text(node).strip()
        and is_note_mark("".join(node.itertext()))
    )


def _inline_items(root: Any, notes: frozenset[str]) -> Iterator[Inline]:
    """Walk through the links, breaks and fixed texts, in reading order."""

    if root.text:
        yield Inline("text", text=root.text)
    for child in root:
        reference = child.attrib.get("r")
        if child.tag == "lit":
            yield Inline("fixed", reference, child.text or "")
        elif child.tag in _VOID:
            fixed = child.tag in _FIXED
            yield Inline("break" if fixed else "other", reference or child.tag)
        elif child.tag != "sb":
            link = child.tag in _FIXED or reference in notes
            yield Inline("open" if link else "other", reference)
            yield from _inline_items(child, notes)
            yield Inline("close" if link else "other", reference)
        if child.tail:
            yield Inline("text", text=child.tail)


def _numbered(items: Iterable[Inline]) -> list[Inline]:
    """Let the first <br> without a reference stand for the first <br>."""

    numbers: dict[Any, Iterator[int]] = defaultdict(count)
    return [
        item._replace(name=(item.name, next(numbers[item.name])))
        if item.role == "break"
        else item
        for item in items
    ]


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
    notes = _unlinked_notes(source_root)
    places = FixedPlaces(_numbered(_inline_items(source_root, notes)))
    target_items = _numbered(_inline_items(target_root, notes))
    if not places.keeps_order(target_items):
        raise BlockContractError("target-fixed-token-order")
    if not places.keeps_links(target_items):
        raise BlockContractError("target-fixed-reference-order")
    if any(
        source_element.links != element.links
        for source_element, element in _paired_elements(source_root, target_root)
        if element.node.tag not in _FIXED
    ):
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


def _analysis(
    request: Mapping[str, Any], response: Mapping[str, Any]
) -> dict[str, Any] | None:
    """Read an analysis as the worker does, and say where it cannot be read."""

    try:
        packet = json.loads(request["messages"][-1]["content"])
    except (LookupError, TypeError, ValueError, RecursionError):
        return _request_diagnostic()
    numbers = packet_numbers(packet)
    errors: list[dict[str, Any]] = []
    try:
        if numbers is not None:
            read_findings(response, numbers, whole="parts" in packet)
        elif "map_results" in packet:
            parse_analysis_reduce_result(
                response.get("content"),
                source_plan_hash=packet["source_plan_hash"],
                scope_hashes=packet["scope_hashes"],
                mapped_block_ids=packet["mapped_block_ids"],
            )
        elif "scope" in packet:
            parse_analysis_map_result(
                response.get("content"), AnalysisScope.from_dict(packet["scope"])
            )
        else:
            return None
    except FindingsError as exc:
        errors.append({"path": exc.path, "code": exc.code})
    except BlockContractError as exc:
        errors.append({"path": "/content", "code": exc.code})
    return {
        "contract": PREFLIGHT_CONTRACT,
        "scope": "leased_packet_only",
        # Each answer is about its packet as a whole.
        "validated_blocks": 0 if errors else 1,
        "validation_errors": errors,
    }


def preflight_completion(request: Mapping[str, Any], response: Mapping[str, Any]) -> dict[str, Any] | None:
    if not isinstance(request, Mapping):
        return None
    if request.get("source") == "translator_block_analysis":
        return _analysis(request, response)
    if request.get("source") != "translator_block_translation_window":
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
