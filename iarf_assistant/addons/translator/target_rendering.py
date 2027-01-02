"""Deterministic target reconstruction and fail-closed semantic validation."""

from __future__ import annotations

import html
import re
import unicodedata
from bisect import bisect_left, bisect_right
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from itertools import accumulate, pairwise
from typing import Any
from urllib.parse import urlparse

from bs4 import BeautifulSoup

from carlina.core.export_notes import reader_labels
from carlina.core.language import is_rtl_language
from carlina.core.semantic_diagrams import diagnose_mermaid_diagrams
from carlina.core.semantic_html import (
    CONTROL_CHARACTER_RE,
    MAX_INLINE_IMAGE_CHARS,
    SAFE_DATA_IMAGE_RE,
    SAFE_LANGUAGE_RE,
    SAFE_LINK_SCHEMES,
)
from carlina.core.semantic_images import diagnose_image_descriptions

from .block_contract import (
    BLOCK_PLANNER_V4,
    CORRECTED_BLOCK_PLANNER_VERSION,
    BlockContractError,
    ProtectedInlineToken,
    TranslationBlock,
    TranslationSourcePlan,
)
from .block_notes import (
    ANNOTATION_PROFILE_STUDY,
    BlockNoteCandidate,
    ReaderNoteCandidate,
    note_anchor_span,
    render_endnotes,
    stable_note_ids,
    stable_reader_note_ids,
    validate_note_candidates,
    without_hidden_controls,
)
from .block_planner import (
    _INLINE,
    DERIVED_DOCUMENT_SCALE,
    _exclusion_reason,
    _LosslessParser,
    _Node,
    _source_offsets,
    _Text,
)
from .source_language import primary_language
from .source_plan_corrections import corrected_exclusions
from .target_contract import (
    TargetBlockCandidate,
    lexical_slots,
    literal_reference_slots,
    token_map,
)
from .target_validation import TargetValidationFinding, require_valid_target_candidate
from .text_units import exclusion_reason, goes_back_whole, is_blank, is_foreign

TARGET_SEMANTIC_VALIDATOR_VERSION = "target-semantic-document-v1"
_OPEN_TAG_RE = re.compile(r"<\s*([A-Za-z][A-Za-z0-9:_-]*)\b[^>]*>")
_LANG_ATTR_RE = re.compile(
    r"\s+(?:xml:lang|lang)\s*=\s*(?:\"[^\"]*\"|'[^']*'|[^\s>]+)", re.IGNORECASE
)
_INLINE_CLOSE_TAG_RE = re.compile(
    r"</\s*(?:a|abbr|b|cite|code|del|em|i|ins|kbd|mark|q|s|samp|small|span|"
    r"strong|sub|sup|time|u|var)\s*>",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class TargetSemanticValidationResult:
    findings: tuple[TargetValidationFinding, ...]
    validator_version: str = TARGET_SEMANTIC_VALIDATOR_VERSION

    @property
    def valid(self) -> bool:
        return not any(finding.severity == "fatal" for finding in self.findings)

    def evidence(self) -> dict[str, object]:
        return {
            "validator_version": self.validator_version,
            "valid": self.valid,
            "findings": [finding.to_dict() for finding in self.findings],
        }


def _source_fragment(block: TranslationBlock, plan: TranslationSourcePlan) -> str:
    source = plan.snapshot.output_html
    if not (0 <= block.source_start < block.source_end <= len(source)):
        raise BlockContractError("target-render-block-span")
    return source[block.source_start : block.source_end]


def _token_contains_only_literal(block: TranslationBlock, token_id: str) -> bool:
    """Whether a token's element scope is intentionally foreign/literal.

    The source planner gives open/close tokens one stable element ID.  A
    translated scope receives the target language; a scope whose owned text is
    entirely literal remains source-authored.  This decision is based only on
    the immutable source plan, never on provider markup.
    """

    token = token_map(block)[token_id]
    if token.kind == "void":
        return True
    peers = [
        item
        for item in token_map(block).values()
        if item.element_id == token.element_id
    ]
    start = min(item.raw_start for item in peers)
    end = max(item.raw_end for item in peers)
    owned = [
        slot
        for slot in block.slots
        if slot.kind != "attribute" and start <= slot.raw_start and slot.raw_end <= end
    ]
    return bool(owned) and all(
        slot.disposition == "literal-preserved" for slot in owned
    )


def _rewrite_token_attributes(
    token_value: str,
    token_start: int,
    token_end: int,
    lexical_replacements: Mapping[tuple[int, int], str],
) -> str:
    replacements = [
        (start - token_start, end - token_start, html.escape(value, quote=True))
        for (start, end), value in lexical_replacements.items()
        if token_start <= start < end <= token_end
    ]
    return (
        _apply_replacements(token_value, replacements) if replacements else token_value
    )


def _render_token(
    block: TranslationBlock,
    token_id: str,
    target_language: str,
    lexical_replacements: Mapping[tuple[int, int], str],
) -> str:
    token = token_map(block)[token_id]
    value = _rewrite_token_attributes(
        token.source_value,
        token.raw_start,
        token.raw_end,
        lexical_replacements,
    )
    if token.kind != "open" or _token_contains_only_literal(block, token_id):
        return value
    return _derive_outer_language(value, target_language)


# Only inline images are restored; other void elements keep their 29ebcd4
# rendering.
_INLINE_OBJECT_TAGS = frozenset({"img"})
# Where a restored inline object goes relative to one candidate part.
_BEFORE_PART, _INSIDE_PART, _AFTER_PART = 0, 1, 2
# Full-width clause punctuation, after which an object may follow without
# whitespace in scripts that do not separate words with spaces.
_CLAUSE_PUNCTUATION = frozenset("\u3001\u3002\uff01\uff0c\uff0e\uff1a\uff1b\uff1f")
# Han, hiragana and katakana: an object may sit between any two of them.
_CJK_RANGES = (
    (0x3005, 0x3007),
    (0x3040, 0x30FF),
    (0x31F0, 0x31FF),
    (0x3400, 0x4DBF),
    (0x4E00, 0x9FFF),
    (0xF900, 0xFAFF),
    (0xFF66, 0xFF9F),
    (0x20000, 0x3134F),
)


@dataclass(frozen=True, order=True, slots=True)
class _Placement:
    phase: int
    offset: int
    order: int
    markup: str


def _target_core(
    block: TranslationBlock,
    candidate: TargetBlockCandidate,
    target_language: str,
    lexical_replacements: Mapping[tuple[int, int], str],
    *,
    ignored_token_ids: frozenset[str] = frozenset(),
    placements: Mapping[int, Sequence[_Placement]] | None = None,
) -> str:
    tokens = token_map(block)
    literals = {slot.id: slot for slot in literal_reference_slots(block)}
    placements = placements or {}
    pieces: list[str] = []
    for index, part in enumerate(candidate.parts):
        placed = sorted(placements.get(index, ()))
        pieces.extend(item.markup for item in placed if item.phase == _BEFORE_PART)
        if part.kind == "text":
            text = part.text or ""
            cursor = 0
            for item in placed:
                if item.phase == _INSIDE_PART:
                    pieces.append(html.escape(text[cursor : item.offset], quote=False))
                    pieces.append(item.markup)
                    cursor = item.offset
            pieces.append(html.escape(text[cursor:], quote=False))
        elif part.kind == "token":
            if (part.token_id or "") not in ignored_token_ids:
                token = tokens.get(part.token_id or "")
                if token is None:
                    raise BlockContractError("target-render-token")
                pieces.append(
                    _render_token(
                        block, token.id, target_language, lexical_replacements
                    )
                )
        elif part.kind == "format":
            tag = part.format_tag or ""
            pieces.append(f"<{tag}>" if part.format_boundary == "open" else f"</{tag}>")
        else:
            literal = literals.get(part.literal_slot_id or "")
            if literal is None:
                raise BlockContractError("target-render-literal")
            # The source span is an immutable exact witness.  It is not a
            # provider string and must not be escaped or normalized again.
            pieces.append(literal.source_value)
        pieces.extend(item.markup for item in placed if item.phase == _AFTER_PART)
    pieces.extend(
        item.markup for item in sorted(placements.get(len(candidate.parts), ()))
    )
    return "".join(pieces)


def _is_cjk(character: str) -> bool:
    code = ord(character)
    return not unicodedata.category(character).startswith("P") and any(
        first <= code <= last for first, last in _CJK_RANGES
    )


def _word_boundary(text: str, position: int) -> bool:
    """Whether an inline object may sit at ``position`` without splitting a word.

    Whitespace separates words. ASCII punctuation counts only through the
    whitespace after it, so numbers, times and URLs stay whole. Full-width
    clause punctuation and the gap between two Han or kana characters count
    too, because those scripts do not put spaces between words.
    """

    if position in {0, len(text)}:
        return True
    before, after = text[position - 1], text[position]
    if before.isspace() or after.isspace():
        return True
    # Full-width punctuation and CJK all lie at or above U+3001.
    if before < "\u3001" or unicodedata.category(after).startswith("P"):
        return False
    return before in _CLAUSE_PUNCTUATION or (_is_cjk(before) and _is_cjk(after))


@dataclass(frozen=True, slots=True)
class _SourceItem:
    """One wire item: an anchor that appears once in every candidate, or text.

    ``text`` is the item's visible text; tokens have none.
    """

    start: int
    anchor: tuple[str, str] | None
    text: str


@dataclass(frozen=True, slots=True)
class _SourceIndex:
    """A block's source wire in raw order, indexed once for every object."""

    items: tuple[_SourceItem, ...]
    starts: tuple[int, ...]
    text: str
    # Visible characters before each item, and the nearest anchor on either
    # side of each item boundary (-1 or len(items) when there is none).
    prefix: tuple[int, ...]
    previous_anchor: tuple[int, ...]
    next_anchor: tuple[int, ...]

    @classmethod
    def of(
        cls, block: TranslationBlock, ignored_token_ids: frozenset[str]
    ) -> _SourceIndex:
        tokens = token_map(block)
        literal_ids = {slot.id for slot in literal_reference_slots(block)}
        slots = {slot.id: slot for slot in block.slots}
        items: list[_SourceItem] = []
        for wire_part in block.wire:
            if wire_part.kind == "token":
                token = tokens.get(wire_part.ref_id)
                if token is not None and token.id not in ignored_token_ids:
                    items.append(_SourceItem(token.raw_start, ("token", token.id), ""))
                continue
            slot = slots[wire_part.ref_id]
            if slot.id in literal_ids:
                items.append(
                    _SourceItem(
                        slot.raw_start,
                        ("literal", slot.id),
                        html.unescape(slot.source_value),
                    )
                )
            elif slot.kind != "attribute" and slot.disposition == "translatable":
                items.append(
                    _SourceItem(slot.raw_start, None, html.unescape(slot.source_value))
                )
        items.sort(key=lambda item: item.start)
        previous_anchor: list[int] = []
        last = -1
        for index, item in enumerate(items):
            previous_anchor.append(last)
            if item.anchor is not None:
                last = index
        previous_anchor.append(last)
        next_anchor = [len(items)] * (len(items) + 1)
        for index in range(len(items) - 1, -1, -1):
            next_anchor[index] = (
                index if items[index].anchor is not None else next_anchor[index + 1]
            )
        return cls(
            items=tuple(items),
            starts=tuple(item.start for item in items),
            text="".join(item.text for item in items),
            prefix=(0, *accumulate(len(item.text) for item in items)),
            previous_anchor=tuple(previous_anchor),
            next_anchor=tuple(next_anchor),
        )

    def anchor(self, index: int) -> tuple[str, str]:
        anchor = self.items[index].anchor
        if anchor is None:
            raise BlockContractError("target-render-object-anchor")
        return anchor


@dataclass(slots=True)
class _Boundaries:
    """Allowed insertion positions in order, with their text part and offset."""

    positions: list[int] = field(default_factory=list[int])
    indices: list[int] = field(default_factory=list[int])
    offsets: list[int] = field(default_factory=list[int])

    def add(self, position: int, index: int, offset: int) -> None:
        self.positions.append(position)
        self.indices.append(index)
        self.offsets.append(offset)

    def _entries(self, low: int, high: int) -> tuple[int, int]:
        """The entry range for parts strictly between two parts."""

        return bisect_right(self.indices, low), bisect_left(self.indices, high)

    def bracket(self, low: int, high: int, goal: float) -> tuple[int, int] | None:
        """The nearest positions at or before and at or after ``goal``.

        Either side falls back to the other when ``goal`` lies outside every
        boundary between the two parts.
        """

        first, last = self._entries(low, high)
        if first >= last:
            return None
        found = bisect_left(self.positions, goal, first, last)
        right = self.positions[min(found, last - 1)]
        left = right if right == goal or found == first else self.positions[found - 1]
        return left, right

    def nearest(
        self,
        low: int,
        high: int,
        goal: float,
        window: tuple[int, int] | None = None,
    ) -> tuple[int, int] | None:
        """The boundary nearest ``goal`` in parts strictly between two parts.

        A ``window`` keeps the result between two positions, inclusive. Ties
        take the earlier position, and then its earlier part.
        """

        first, last = self._entries(low, high)
        if window is not None:
            first = bisect_left(self.positions, window[0], first, last)
            last = bisect_right(self.positions, window[1], first, last)
        if first >= last:
            return None
        found = bisect_left(self.positions, goal, first, last)
        entry = min(
            (entry for entry in (found - 1, found) if first <= entry < last),
            key=lambda entry: (abs(self.positions[entry] - goal), self.positions[entry]),
        )
        entry = bisect_left(self.positions, self.positions[entry], first, last)
        return self.indices[entry], self.offsets[entry]


@dataclass(frozen=True, slots=True)
class _TargetText:
    """A candidate's visible text with its anchors and allowed boundaries."""

    values: tuple[str, ...]
    starts: tuple[int, ...]
    text: str
    # Text parts in order, with where each ends, for exact positions.
    text_indices: tuple[int, ...]
    text_ends: tuple[int, ...]
    anchors: Mapping[tuple[str, str], int]
    forbidden: frozenset[int]
    # "any", plus the subsets with whitespace before, after or on both sides.
    boundaries: Mapping[str, _Boundaries]

    @classmethod
    def of(
        cls,
        block: TranslationBlock,
        candidate: TargetBlockCandidate,
        note_anchor_texts: Sequence[str],
        ignored_token_ids: frozenset[str],
    ) -> _TargetText:
        literals = {slot.id: slot for slot in literal_reference_slots(block)}
        parts = candidate.parts
        values: list[str] = []
        anchors: dict[tuple[str, str], int] = {}
        tags: set[int] = set()
        for index, part in enumerate(parts):
            value = ""
            if part.kind == "text":
                value = part.text or ""
            elif part.kind == "literal":
                anchors["literal", part.literal_slot_id or ""] = index
                value = html.unescape(literals[part.literal_slot_id or ""].source_value)
            elif part.kind == "format":
                tags.add(index)
            elif (part.token_id or "") not in ignored_token_ids:
                anchors["token", part.token_id or ""] = index
                tags.add(index)
            values.append(value)
        starts = (0, *accumulate(len(value) for value in values))[:-1]
        text = "".join(values)
        forbidden = frozenset(
            position
            for anchor in note_anchor_texts
            if anchor
            for found, end in _text_occurrences(text, anchor)
            for position in range(found + 1, end)
        )
        boundaries = {
            name: _Boundaries() for name in ("any", "both", "word-start", "word-end")
        }
        for index, part in enumerate(parts):
            if part.kind != "text":
                continue
            length = len(values[index])
            for offset in range(length + 1):
                position = starts[index] + offset
                tag_edge = (offset == 0 and (index == 0 or index - 1 in tags)) or (
                    offset == length and (index == len(parts) - 1 or index + 1 in tags)
                )
                if position in forbidden or not (
                    tag_edge or _word_boundary(text, position)
                ):
                    continue
                space_before = position > 0 and text[position - 1].isspace()
                space_after = position < len(text) and text[position].isspace()
                boundaries["any"].add(position, index, offset)
                if space_before and space_after:
                    boundaries["both"].add(position, index, offset)
                if position == 0 or space_before:
                    boundaries["word-start"].add(position, index, offset)
                if position == len(text) or space_after:
                    boundaries["word-end"].add(position, index, offset)
        text_indices = tuple(
            index for index, part in enumerate(parts) if part.kind == "text"
        )
        return cls(
            values=tuple(values),
            starts=starts,
            text=text,
            text_indices=text_indices,
            text_ends=tuple(
                starts[index] + len(values[index]) for index in text_indices
            ),
            anchors=anchors,
            forbidden=forbidden,
            boundaries=boundaries,
        )

    def end_of(self, index: int) -> int:
        return self.starts[index] + len(self.values[index])

    def gap_around(self, left: int, right: int) -> tuple[int, int]:
        """Widen a span over the whitespace touching its two ends.

        Every position in the result lies between the same two words, so a
        spacing preference chosen inside it never passes a nearer word.
        """

        while left > 0 and self.text[left - 1].isspace():
            left -= 1
        while right < len(self.text) and self.text[right].isspace():
            right += 1
        return left, right

    def keeps_notes_after(self, index: int) -> bool:
        return self.end_of(index) not in self.forbidden

    def keeps_notes_before(self, index: int) -> bool:
        return self.starts[index] not in self.forbidden

    def text_part_at(self, position: int, low: int, high: int) -> tuple[int, int] | None:
        """The earliest text part strictly between two parts that holds a position."""

        first = bisect_left(self.text_ends, position)
        for entry in (first, first + 1):
            if entry < len(self.text_indices):
                index = self.text_indices[entry]
                if low < index < high and self.starts[index] <= position:
                    return index, position - self.starts[index]
        return None


def _object_placement(
    source: _SourceIndex, target: _TargetText, object_start: int
) -> tuple[int, int, int]:
    """Return the candidate part, phase and offset for one inline object.

    An object that touches an anchor in the source (a protected tag or a
    literal) stays against it. When the target's visible text is the
    source's, the object keeps its exact source offset. Otherwise it goes to
    the allowed boundary nearest its relative position in the source text
    between the same anchors. The source's spacing (whitespace on both sides,
    or on one) only chooses within the whitespace next to the nearest
    boundaries on either side, so it never moves the object past a nearer
    word. No placement splits a translator note's anchor, which must stay
    within one text node.
    """

    index = bisect_left(source.starts, object_start)
    previous, following = source.previous_anchor[index], source.next_anchor[index]
    before = source.prefix[index] - source.prefix[previous + 1]
    after = source.prefix[following] - source.prefix[index]
    count = len(target.values)
    low = -1 if previous < 0 else target.anchors[source.anchor(previous)]
    high = (
        count
        if following == len(source.items)
        else target.anchors[source.anchor(following)]
    )
    if not before and (low < 0 or target.keeps_notes_after(low)):
        return (low, _AFTER_PART, 0) if low >= 0 else (0, _BEFORE_PART, 0)
    if not after and (high == count or target.keeps_notes_before(high)):
        return high, _BEFORE_PART, 0
    if source.text == target.text and source.prefix[index] not in target.forbidden:
        found = target.text_part_at(source.prefix[index], low, high)
        if found is not None:
            return found[0], _INSIDE_PART, found[1]

    share = before / (before + after) if before + after else 0.0
    if low >= high:
        # The translator reordered the surrounding anchors, so use the
        # object's share of the whole block instead.
        low, high = -1, count
        share = source.prefix[index] / source.prefix[-1] if source.prefix[-1] else 0.0
    lowest = target.end_of(low) if low >= 0 else 0
    highest = target.starts[high] if high < count else len(target.text)
    goal = lowest + share * (highest - lowest)
    space_before = before > 0 and source.items[index - 1].text[-1:].isspace()
    space_after = after > 0 and source.items[index].text[:1].isspace()
    spacing = (
        "both"
        if space_before and space_after
        else "word-start"
        if space_before
        else "word-end"
        if space_after
        else "any"
    )
    bracket = target.boundaries["any"].bracket(low, high, goal)
    if bracket is not None:
        found = None
        if spacing != "any":
            found = target.boundaries[spacing].nearest(
                low, high, goal, target.gap_around(*bracket)
            )
        found = found or target.boundaries["any"].nearest(low, high, goal)
        if found is not None:
            return found[0], _INSIDE_PART, found[1]
    # Every boundary between the anchors would split a translator note.
    if low >= 0 and target.keeps_notes_after(low):
        return low, _AFTER_PART, 0
    if high < count and target.keeps_notes_before(high):
        return high, _BEFORE_PART, 0
    return 0, _BEFORE_PART, 0


def _inline_object_placements(
    block: TranslationBlock,
    candidate: TargetBlockCandidate,
    objects: Sequence[tuple[int, str]],
    *,
    ignored_token_ids: frozenset[str],
    note_anchor_texts: Sequence[str],
) -> dict[int, list[_Placement]]:
    """Place source inline objects that the candidate cannot express.

    The planner shows translators an inline image only through its alt text,
    so a candidate never says where the image belongs. Both indexes are built
    once per block, so each object costs two binary searches.
    """

    source = _SourceIndex.of(block, ignored_token_ids)
    target = _TargetText.of(block, candidate, note_anchor_texts, ignored_token_ids)
    placements: dict[int, list[_Placement]] = {}
    for order, (object_start, markup) in enumerate(objects):
        key, phase, offset = _object_placement(source, target, object_start)
        placements.setdefault(key, []).append(_Placement(phase, offset, order, markup))
    return placements


def _source_only_wrapper_tokens(
    block: TranslationBlock,
) -> tuple[tuple[ProtectedInlineToken, ...], tuple[ProtectedInlineToken, ...]]:
    """Return the one deterministic target wrapper around a corrected merge.

    All original source wrapper tokens remain in the plan for byte identity.
    Only the first opening chain and final closing chain wrap the target; the
    intervening close/open boundaries are intentionally absent from target
    markup and from provider/editor candidates.
    """

    tokens = {token.id: token for token in block.protected_inline}
    if not any(token.movement_policy == "source-only" for token in tokens.values()):
        return (), ()
    openings: list[ProtectedInlineToken] = []
    reversed_closings: list[ProtectedInlineToken] = []
    for part in block.wire:
        token = tokens.get(part.ref_id) if part.kind == "token" else None
        if (
            token is None
            or token.kind != "open"
            or token.movement_policy != "source-only"
        ):
            break
        openings.append(token)
    for part in reversed(block.wire):
        token = tokens.get(part.ref_id) if part.kind == "token" else None
        if (
            token is None
            or token.kind != "close"
            or token.movement_policy != "source-only"
        ):
            break
        reversed_closings.append(token)
    if not openings or len(openings) != len(reversed_closings):
        raise BlockContractError("target-render-merge-wrapper")
    if any(
        opening.tag != closing.tag
        for opening, closing in zip(openings, reversed_closings, strict=True)
    ):
        raise BlockContractError("target-render-merge-wrapper")
    return tuple(openings), tuple(reversed(reversed_closings))


def _render_source_only_wrapper(
    token: ProtectedInlineToken,
    *,
    target_language: str,
    lexical_replacements: Mapping[tuple[int, int], str],
) -> str:
    value = _rewrite_token_attributes(
        token.source_value,
        token.raw_start,
        token.raw_end,
        lexical_replacements,
    )
    return (
        _derive_outer_language(value, target_language)
        if token.kind == "open"
        else value
    )


def _apply_replacements(value: str, replacements: list[tuple[int, int, str]]) -> str:
    ordered = sorted(replacements)
    # Offsets address the original value. Overlapping spans would be applied
    # against already shifted text and splice leftovers into the output.
    if any(left[1] > right[0] for left, right in pairwise(ordered)):
        raise BlockContractError("target-render-replacement-overlap")
    pieces: list[str] = []
    cursor = 0
    for start, end, replacement in ordered:
        if start < 0 or end <= start or end > len(value):
            raise BlockContractError("target-render-replacement")
        pieces.extend((value[cursor:start], replacement))
        cursor = end
    pieces.append(value[cursor:])
    return "".join(pieces)


def _derive_outer_language(fragment: str, target_language: str) -> str:
    match = _OPEN_TAG_RE.search(fragment)
    if match is None:
        return fragment
    original = match.group(0)
    stripped = _LANG_ATTR_RE.sub("", original[:-1])
    escaped = html.escape(target_language, quote=True)
    # Preserve a valid void/self-closing opening tag.  The parser accepts both
    # ``/>`` and `` />``; normalize either to one unambiguous space before the
    # closing slash so language attributes remain part of the element.
    if stripped.rstrip().endswith("/"):
        stripped = stripped.rstrip()[:-1].rstrip()
        closing = " />"
    else:
        closing = ">"
    replacement = f'{stripped} lang="{escaped}" xml:lang="{escaped}"{closing}'
    return fragment[: match.start()] + replacement + fragment[match.end() :]


def render_target_block_fragment(
    plan: TranslationSourcePlan,
    plan_id: str,
    block: TranslationBlock,
    candidate: TargetBlockCandidate,
    *,
    target_language: str,
    nested_lexical_replacements: Mapping[tuple[int, int], str] | None = None,
    fixed_token_ids: frozenset[str] = frozenset(),
    legacy_direct_prose: bool = False,
    inline_object_spans: Sequence[tuple[int, int]] = (),
    note_anchor_texts: Sequence[str] = (),
) -> str:
    """Render one validated target block while retaining source wrappers exactly.

    Called without ``inline_object_spans`` this is the fragment witness stored
    with every target revision and re-rendered byte for byte when the revision
    is read, so its output must not change. Document assembly passes the
    sorted source spans of void elements so that inline images the candidate
    cannot express are restored, and the anchors of the block's translator
    notes so that no image splits one.
    """

    if not isinstance(target_language, str) or not SAFE_LANGUAGE_RE.fullmatch(
        target_language
    ):
        raise BlockContractError("target-render-language")
    require_valid_target_candidate(plan, plan_id, block, candidate)
    render_start, render_end = _target_replacement_span(
        block,
        fixed_token_ids,
        legacy_direct_prose=legacy_direct_prose,
    )
    fragment = plan.snapshot.output_html[render_start:render_end]
    nested_lexical_replacements = nested_lexical_replacements or {}
    lexical = {item.slot_id: item.value for item in candidate.lexical_attributes}
    attr_slots = lexical_slots(block)
    if not block.slots or (
        not any(slot.kind != "attribute" for slot in block.slots) and attr_slots
    ):
        # Accessibility-only blocks are a source attribute value span rather
        # than an element fragment.  Its one lexical slot is its whole output.
        if len(attr_slots) != 1:
            raise BlockContractError("target-render-accessibility")
        return html.escape(lexical[attr_slots[0].id], quote=True)

    non_attribute = [
        (item.raw_start, item.raw_end)
        for item in [*block.slots, *block.protected_inline]
        if getattr(item, "kind", None) != "attribute"
        and not (isinstance(item, ProtectedInlineToken) and item.id in fixed_token_ids)
        and not (
            legacy_direct_prose
            and getattr(item, "disposition", None) == "structural-only"
        )
    ]
    core_span: tuple[int, int] | None = None
    if non_attribute:
        start = min(item[0] for item in non_attribute)
        end = max(item[1] for item in non_attribute)
        if not (render_start <= start < end <= render_end):
            raise BlockContractError("target-render-core-span")
        core_span = _cover_ruby_elements(fragment, start, end, render_start)
    replacements: list[tuple[int, int, str]] = []
    for slot in attr_slots:
        if not (render_start <= slot.raw_start < slot.raw_end <= render_end):
            continue
        replacements.append(
            (
                slot.raw_start - render_start,
                slot.raw_end - render_start,
                html.escape(lexical[slot.id], quote=True),
            )
        )
    for (start, end), value in nested_lexical_replacements.items():
        if not (render_start <= start < end <= render_end):
            continue
        if core_span is not None and core_span[0] <= start and end <= core_span[1]:
            # The core replacement owns this span. A token or restored inline
            # object renders the value from its source witness, and markup the
            # target deliberately omits (such as ruby) takes it along.
            continue
        replacements.append(
            (
                start - render_start,
                end - render_start,
                html.escape(value, quote=True),
            )
        )
    if core_span is not None:
        start, end = core_span
        objects = _restored_objects(
            plan.snapshot.output_html,
            _unowned_object_spans(block, core_span, inline_object_spans),
            nested_lexical_replacements,
            target_language,
        )
        core = _target_core(
            block,
            candidate,
            target_language,
            nested_lexical_replacements,
            ignored_token_ids=fixed_token_ids,
            placements=_inline_object_placements(
                block,
                candidate,
                objects,
                ignored_token_ids=fixed_token_ids,
                note_anchor_texts=note_anchor_texts,
            )
            if objects
            else None,
        )
        wrapper_openings, wrapper_closings = _source_only_wrapper_tokens(block)
        if wrapper_openings:
            core = (
                "".join(
                    _render_source_only_wrapper(
                        token,
                        target_language=target_language,
                        lexical_replacements=nested_lexical_replacements,
                    )
                    for token in wrapper_openings
                )
                + core
                + "".join(
                    _render_source_only_wrapper(
                        token,
                        target_language=target_language,
                        lexical_replacements=nested_lexical_replacements,
                    )
                    for token in wrapper_closings
                )
            )
        replacements.append(
            (
                start - render_start,
                end - render_start,
                core,
            )
        )
    rendered = _apply_replacements(fragment, replacements)
    if _has_no_element(plan, block):
        return rendered
    return _derive_outer_language(rendered, target_language)


def _has_no_element(plan: TranslationSourcePlan, block: TranslationBlock) -> bool:
    """Say whether a unit is a run of text beside others in the same element.

    The first tag in it is then a part of the text, and keeps its own language.
    Older plans marked it. Their stored fragments are compared with this output.
    """

    return _has_text_units(plan) and "/direct_prose()[" in block.locator


def _has_text_units(plan: TranslationSourcePlan) -> bool:
    """Say whether the plan follows the rules of ``text_units``, not older ones."""

    version = plan.planner_settings.get("base_planner_version", plan.planner_version)
    return version == BLOCK_PLANNER_V4


def _unowned_object_spans(
    block: TranslationBlock,
    core_span: tuple[int, int],
    spans: Sequence[tuple[int, int]],
) -> list[tuple[int, int]]:
    """Return inline objects inside a core span that no protected token owns."""

    start, end = core_span
    token_starts = {token.raw_start for token in block.protected_inline}
    result: list[tuple[int, int]] = []
    for object_start, object_end in spans[bisect_left(spans, (start, start)) :]:
        if object_start >= end:
            break
        if (
            start <= object_start
            and object_end <= end
            and object_start not in token_starts
        ):
            result.append((object_start, object_end))
            start = object_end  # What is inside goes with it.
    return result


def _restored_objects(
    source: str,
    spans: Sequence[tuple[int, int]],
    lexical_replacements: Mapping[tuple[int, int], str],
    target_language: str,
) -> list[tuple[int, str]]:
    """Render each restored object with the translated values inside it.

    An untranslated object keeps its exact source markup.
    """

    ordered = sorted(lexical_replacements.items())
    keys = [span for span, _value in ordered]
    objects: list[tuple[int, str]] = []
    for start, end in spans:
        values = dict(
            ordered[bisect_left(keys, (start, -1)) : bisect_left(keys, (end, -1))]
        )
        objects.append(
            (
                start,
                _translated_opening_tag(source, (start, end), values, target_language)
                if values
                else source[start:end],
            )
        )
    return objects


def _translated_opening_tag(
    source: str,
    span: tuple[int, int],
    values: Mapping[tuple[int, int], str],
    target_language: str,
) -> str:
    """Render one source opening tag with translated attribute values.

    Translated text makes the target language the element's own language.
    """

    start, end = span
    return _derive_outer_language(
        _rewrite_token_attributes(source[start:end], start, end, values),
        target_language,
    )


def _inline_object_spans(
    nodes: Sequence[_Node], *, text_units: bool
) -> tuple[tuple[int, int], ...]:
    """Source spans of inline elements that a target core may have to restore.

    These are images, and elements without any text that a reader sees, such as
    the mark of a printed page at the start of a paragraph that was merged with
    the one before it. What stands inside content the planner leaves out (a hidden
    container, running marginalia, ruby readings) stays out with it. Only
    ancestors count: an image's own ``hidden`` or ``aria-hidden`` travels with
    its restored markup, and an ``aria-hidden`` image is still visible. The rules
    are those of the plan, or an image would return without the text around it.
    """

    reason = exclusion_reason if text_units else _exclusion_reason
    return tuple(
        sorted(
            (node.start, node.end or node.start_tag_end)
            for node in _empty_inlines(nodes)
            if reason(node.parent) is None
        )
    )


def _empty_inlines(nodes: Sequence[_Node]) -> list[_Node]:
    """Return the inline elements without text that a reader sees."""

    found: list[_Node] = []
    empty: set[int] = set()
    # An element stands before what it holds, so its content is known first.
    for node in reversed(nodes):
        if (
            node.tag in _INLINE_OBJECT_TAGS
            or goes_back_whole(node)
            or (
                node.tag in _INLINE
                and all(
                    id(child) in empty
                    if isinstance(child, _Node)
                    else is_blank(child.raw)
                    for child in node.children
                )
            )
        ):
            empty.add(id(node))
            found.append(node)
    return found


def _cover_ruby_elements(
    fragment: str, start: int, end: int, offset: int
) -> tuple[int, int]:
    """Widen a core span to whole ruby elements.

    Ruby readings are excluded from translation, so a reading at the edge of
    a block lies outside the translated span. Replacing the whole element
    keeps the target well formed and leaves the source reading out of it.
    """

    if "<ruby" not in fragment.casefold():
        return start, end
    roots, _texts = _LosslessParser(fragment).parse()
    for node in _nodes(roots):
        if node.tag != "ruby" or node.end is None:
            continue
        node_start, node_end = node.start + offset, node.end + offset
        if node_start < end and start < node_end:
            start, end = min(start, node_start), max(end, node_end)
    return start, end


def _nodes(roots: Sequence[_Node | object]) -> list[_Node]:
    result: list[_Node] = []
    for item in roots:
        if isinstance(item, _Node):
            result.append(item)
            result.extend(_nodes(item.children))
    return result


def _complete_document_root(roots: Sequence[_Node | _Text]) -> _Node | None:
    """Return the one structurally valid document root, if present."""

    if len(roots) != 1 or not isinstance(roots[0], _Node) or roots[0].tag != "html":
        return None
    root = roots[0]
    root_children = [child for child in root.children if isinstance(child, _Node)]
    heads = [child for child in root_children if child.tag == "head"]
    bodies = [child for child in root_children if child.tag == "body"]
    if len(heads) > 1 or len(bodies) != 1:
        return None
    if heads and heads[0].start > bodies[0].start:
        return None
    for node in _nodes(roots):
        if node.tag == "html" and node is not root:
            return None
        if node.tag in {"head", "body"} and node.parent is not root:
            return None
    return root


def _safe_url(value: str, *, image: bool = False) -> bool:
    if CONTROL_CHARACTER_RE.search(value) or not value or value.strip() != value:
        return False
    if image and value.lower().startswith("data:"):
        return len(value) <= MAX_INLINE_IMAGE_CHARS and bool(
            SAFE_DATA_IMAGE_RE.fullmatch(value)
        )
    parsed = urlparse(value)
    if value.startswith("#"):
        return len(value) > 1 and " " not in value
    if parsed.scheme:
        return parsed.scheme.lower() in SAFE_LINK_SCHEMES and bool(
            parsed.netloc or parsed.path
        )
    # The semantic representation permits local document/media references.
    # Never turn a scheme-relative URL into an implicit network URL.
    return not value.startswith("//") and " " not in value and not value.startswith(":")


# Faults of a book's own markup. A reader sees them in the original as well, so
# a translation may keep those its source has; every other fault stops it.
# The formats accept these. They refuse a dead link, a note mark without its note
# and a missing image description also when the source has them already.
_DIRECTION_RE = re.compile(r"\sdir\s*=", re.IGNORECASE)
_LINK_TAG_RE = re.compile(
    r"<(/?)a(?=[\s/>])(?:[^<>\"']|\"[^\"]*\"|'[^']*')*>", re.IGNORECASE
)
_INHERITABLE_FAULTS = frozenset(
    {
        "target-document-attribute-reference",
        "target-document-figure",
        "target-document-list",
        "target-document-table",
    }
)


def validate_target_semantic_document(
    document: str, *, source: str | None = None
) -> TargetSemanticValidationResult:
    """Validate an assembled target document without repairing it.

    A fault that ``source``, the complete source document, has as often is
    reported instead of rejected.
    """

    faults = _document_faults(document)
    new = {code for code, _detail in faults}
    inherited: set[str] = set()
    if source is not None and new & _INHERITABLE_FAULTS:
        of_source = _document_faults(source)
        inherited = new & _INHERITABLE_FAULTS
        new = {
            code
            for (code, detail), count in faults.items()
            if code not in _INHERITABLE_FAULTS or count > of_source[code, detail]
        }
        inherited -= new
    findings = [TargetValidationFinding(code) for code in sorted(new)]
    findings.extend(
        TargetValidationFinding(code, "report") for code in sorted(inherited)
    )
    if "target-document-heading-order" in new:
        # A heading jump can be an intentional editorial choice.  Preserve it
        # as evidence rather than changing or rejecting valid target bytes.
        findings = [
            item for item in findings if item.code != "target-document-heading-order"
        ]
        findings.append(
            TargetValidationFinding("target-document-heading-order", "report")
        )
    return TargetSemanticValidationResult(tuple(findings))


def _local_references(node: _Node) -> list[str]:
    """Return the ids that one element refers to."""

    result: list[str] = []
    for attr in node.attrs:
        name, value = attr.name.lower(), attr.value or ""
        if name in {"aria-describedby", "aria-labelledby", "headers"}:
            result.extend(value.split())
        elif name == "href" and value.startswith("#"):
            result.append(value[1:])
    return result


def _is_noteref(node: _Node) -> bool:
    return (node.attr("role") or "").lower() == "doc-noteref" or "noteref" in (
        node.attr("epub:type") or ""
    ).lower()


def _document_faults(document: str) -> Counter[tuple[str, str]]:
    """Count the faults of one complete document by code and by what has it."""

    faults: Counter[tuple[str, str]] = Counter()
    if (
        not isinstance(document, str)
        or not document
        or len(document.encode("utf-8")) > 20 * 1024 * 1024
    ):
        return Counter({("target-document-size", ""): 1})
    if CONTROL_CHARACTER_RE.search(document):
        return Counter({("target-document-control", ""): 1})
    try:
        parser = _LosslessParser(document, scale=DERIVED_DOCUMENT_SCALE)
        roots, _texts = parser.parse()
        root = _complete_document_root(roots)
        if root is None:
            return Counter({("target-document-root", ""): 1})
        if any(start > root.start for start, _end in parser.doctype_spans):
            return Counter({("target-document-root", ""): 1})
        for root in roots:
            if isinstance(root, _Node):
                _source_offsets(root, document)
    except BlockContractError:
        return Counter({("target-document-markup", ""): 1})

    nodes = _nodes(roots)
    soup = BeautifulSoup(document, "html.parser")
    for detail in diagnose_image_descriptions(soup):
        faults["target-document-image-description", str(detail)] += 1
    for detail in diagnose_mermaid_diagrams(soup):
        faults["target-document-diagram", str(detail)] += 1
    ids: set[str] = set()
    references: list[tuple[str, str]] = []
    note_ids: set[str] = set()
    headings: list[int] = []
    for node in nodes:
        attrs = {attr.name.lower(): attr.value for attr in node.attrs}
        identifier = attrs.get("id")
        if identifier:
            if identifier in ids:
                faults["target-document-id-duplicate", identifier] += 1
            ids.add(identifier)
        if node.tag in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            headings.append(int(node.tag[1]))
        role = (attrs.get("role") or "").lower()
        epub = (attrs.get("epub:type") or "").lower()
        if identifier and (
            role in {"doc-footnote", "doc-endnote"}
            or "footnote" in epub
            or "endnote" in epub
        ):
            note_ids.add(identifier)
        for name, value in attrs.items():
            if value is None:
                continue
            if name in {"lang", "xml:lang"} and not SAFE_LANGUAGE_RE.fullmatch(value):
                faults["target-document-language", value] += 1
            if name in {"href", "src", "cite"} and not _safe_url(
                value, image=node.tag == "img" and name == "src"
            ):
                faults["target-document-url", value] += 1
        link = attrs.get("href") or ""
        references.extend(
            ("link" if link == f"#{item}" else "attribute", item)
            for item in _local_references(node)
        )
        if _is_noteref(node):
            href = attrs.get("href")
            if not href or not href.startswith("#"):
                faults["target-document-noteref", ""] += 1
            else:
                references.append(("noteref", href[1:]))
        if node.tag in {"ul", "ol"} and any(
            child.tag not in {"li"}
            for child in node.children
            if isinstance(child, _Node)
        ):
            faults["target-document-list", ""] += 1
        if node.tag == "table" and not any(
            child.tag in {"tbody", "thead", "tfoot", "tr"}
            for child in node.children
            if isinstance(child, _Node)
        ):
            faults["target-document-table", ""] += 1
        if node.tag == "figure" and "mermaid-diagram-v1" not in (
            attrs.get("class") or ""
        ).split() and not any(
            child.tag in {"img", "figcaption"}
            for child in node.children
            if isinstance(child, _Node)
        ):
            faults["target-document-figure", ""] += 1
    for kind, target in references:
        if target not in ids:
            named = "-attribute" if kind == "attribute" else ""
            faults[f"target-document{named}-reference", target] += 1
        if kind == "noteref" and target not in note_ids:
            faults["target-document-noteref", target] += 1
    if any(right > left + 1 for left, right in pairwise(headings)):
        faults["target-document-heading-order", ""] += 1
    return faults


def _derive_document_language(document: str, target_language: str) -> str:
    match = re.search(r"<\s*html\b[^>]*>", document, re.IGNORECASE)
    if match is None:
        raise BlockContractError("target-document-root")
    return (
        _derive_outer_language(document[: match.end()], target_language)
        + document[match.end() :]
    )


def _complete_target_document(document: str, target_language: str) -> str:
    """Return one complete target document without changing source evidence.

    Document-processing providers intentionally attest either a complete HTML
    document or a semantic fragment such as ``<main>...</main>``.  Translation
    offsets and hashes remain bound to those exact source bytes.  The preview
    and export boundary, however, requires one complete HTML document, so add a
    target-only envelope after reconstruction when the attested shape is a
    fragment.
    """

    try:
        parser = _LosslessParser(document, scale=DERIVED_DOCUMENT_SCALE)
        roots, _texts = parser.parse()
    except BlockContractError as exc:
        raise BlockContractError("target-document-markup") from exc

    root_nodes = [root for root in roots if isinstance(root, _Node)]
    document_root = _complete_document_root(roots)
    if document_root is not None:
        if any(start > document_root.start for start, _end in parser.doctype_spans):
            raise BlockContractError("target-document-root")
        return _follow_target_direction(
            _derive_document_language(document, target_language), target_language
        )
    shell_nodes = [
        node for node in _nodes(roots) if node.tag in {"html", "head", "body"}
    ]
    if parser.doctype_spans:
        raise BlockContractError("target-document-root")
    if any(node.tag == "html" or node.parent is not None for node in shell_nodes):
        raise BlockContractError("target-document-root")

    escaped = html.escape(target_language, quote=True)
    envelope = f'<html lang="{escaped}" xml:lang="{escaped}">'
    if shell_nodes:
        only_shell = len(shell_nodes) == len(root_nodes) and all(
            not isinstance(root, _Text) or not root.raw.strip() for root in roots
        )
        body_count = sum(node.tag == "body" for node in shell_nodes)
        head_count = sum(node.tag == "head" for node in shell_nodes)
        ordered_shell = sorted(shell_nodes, key=lambda node: node.start)
        if (
            not only_shell
            or body_count > 1
            or head_count > 1
            or (head_count and body_count and ordered_shell[0].tag != "head")
        ):
            raise BlockContractError("target-document-root")
        empty_body = "" if body_count else "<body></body>"
        completed = f"{envelope}{document}{empty_body}</html>"
    else:
        completed = f"{envelope}<body>{document}</body></html>"
    return _follow_target_direction(completed, target_language)


def _follow_target_direction(document: str, target_language: str) -> str:
    """Give a translation the direction of its language, not of its source.

    A passage that was left in its own language keeps its direction. A document
    whose direction already fits stays as it is.
    """

    rtl = is_rtl_language(target_language)
    if not rtl and not _DIRECTION_RE.search(document):
        return document
    contrary = "ltr" if rtl else "rtl"
    try:
        roots, _texts = _LosslessParser(
            document, scale=DERIVED_DOCUMENT_SCALE
        ).parse()
    except BlockContractError as exc:
        raise BlockContractError("target-document-markup") from exc
    for root in roots:
        if isinstance(root, _Node):
            _source_offsets(root, document)
    edits: list[tuple[int, int, str]] = []
    for node in _nodes(roots):
        attr = next((a for a in node.attrs if a.name.lower() == "dir"), None)
        value = (attr.value or "").lower() if attr is not None else ""
        if node.tag == "html" and rtl:
            if attr is None:
                end = node.start + len("<html")
                edits.append((end, end, ' dir="rtl"'))
            elif value != "rtl":
                edits.append((attr.full_start, attr.full_end, 'dir="rtl"'))
        elif (
            attr is not None
            and value == contrary
            and node.tag != "bdo"
            and (
                node.tag in {"html", "body"}
                or not _keeps_direction(node, contrary, target_language)
            )
        ):
            edits.append((attr.full_start, attr.full_end, ""))
    for start, end, replacement in sorted(edits, reverse=True):
        document = document[:start] + replacement + document[end:]
    return document


def _keeps_direction(node: _Node, direction: str, target_language: str) -> bool:
    """Say whether an element holds a passage that reads in ``direction``."""

    tag = node.attr("lang") or node.attr("xml:lang")
    if tag and primary_language(tag) != primary_language(target_language):
        return True
    rtl = ltr = 0
    pending: list[_Node | _Text] = [node]
    while pending:
        item = pending.pop()
        if isinstance(item, _Node):
            pending.extend(item.children)
            continue
        for character in html.unescape(item.raw):
            kind = unicodedata.bidirectional(character)
            rtl += kind in {"R", "AL"}
            ltr += kind == "L"
    if not rtl and not ltr:
        # Numbers and signs have no direction, so somebody has set this one.
        return True
    return rtl > ltr if direction == "rtl" else ltr > rtl


def _coerce_reader_note(
    value: ReaderNoteCandidate | Mapping[str, object], block_id: str
) -> ReaderNoteCandidate:
    """Normalize the internal reader-note projection for semantic rendering."""

    if isinstance(value, ReaderNoteCandidate):
        note = value
    elif isinstance(value, Mapping):
        note_id = value.get("id", value.get("note_id"))
        anchor = value.get("anchor")
        if anchor is not None:
            if not isinstance(anchor, Mapping):
                raise BlockContractError("target-document-note-anchor")
            if set(anchor) - {
                "kind",
                "anchor_kind",
                "text",
                "anchor_text",
                "occurrence_index",
            }:
                raise BlockContractError("target-document-note-anchor")
            kind = anchor.get("kind", anchor.get("anchor_kind"))
            if (
                "kind" in anchor
                and "anchor_kind" in anchor
                and anchor["kind"] != anchor["anchor_kind"]
            ):
                raise BlockContractError("target-document-note-anchor")
            if kind == "whole_block":
                kind = "block"
            anchor_text = anchor.get("text", anchor.get("anchor_text"))
            occurrence = anchor.get("occurrence_index")
        else:
            kind = value.get("anchor_kind", value.get("kind", "block"))
            if (
                "kind" in value
                and "anchor_kind" in value
                and value["kind"] != value["anchor_kind"]
            ):
                raise BlockContractError("target-document-note-anchor")
            anchor_text = value.get("anchor_text")
            occurrence = value.get("occurrence_index")
        citations = value.get("citations", value.get("citation_ids", ()))
        if citations is None:
            citations = ()
        if isinstance(citations, list):
            citations = tuple(citations)
        target_revision_id = value.get("target_revision_id")
        # An earlier version saved notes that hold characters no export can.
        body: Any = value.get("body")
        note = ReaderNoteCandidate(
            id=note_id,
            block_id=value.get("block_id", block_id),
            anchor_kind=kind,
            anchor_text=anchor_text,
            occurrence_index=occurrence,
            body=without_hidden_controls(body) if isinstance(body, str) else body,
            citations=citations,
            target_revision_id=target_revision_id,
        )
    else:
        raise BlockContractError("target-document-note-shape")
    if note.block_id != block_id:
        raise BlockContractError("target-document-note-owner")
    return note


def _text_occurrences(value: str, needle: str) -> list[tuple[int, int]]:
    matches: list[tuple[int, int]] = []
    start = 0
    while True:
        found = value.find(needle, start)
        if found < 0:
            return matches
        matches.append((found, found + len(needle)))
        start = found + 1


def _visible_text_offsets(fragment: str) -> tuple[str, tuple[int, ...]]:
    """Map DOM-visible characters to raw HTML end offsets.

    The lossless parser splits entity references into text nodes, so scanning
    those nodes retains exact raw offsets while decoding entities.  Inline
    element boundaries disappear from visible text, allowing a reader anchor
    to span protected markup without reparsing or serializing the fragment.
    """

    try:
        _roots, text_nodes = _LosslessParser(fragment).parse()
    except BlockContractError as exc:
        raise BlockContractError("target-document-note-anchor") from exc
    visible: list[str] = []
    ends: list[int] = []
    for text_node in text_nodes:
        raw = fragment[text_node.start : text_node.end]
        cursor = 0
        while cursor < len(raw):
            if raw[cursor] == "&":
                semicolon = raw.find(";", cursor + 1)
                if semicolon != -1:
                    token = raw[cursor : semicolon + 1]
                    expanded = html.unescape(token)
                    if expanded != token:
                        visible.extend(expanded)
                        ends.extend([text_node.start + semicolon + 1] * len(expanded))
                        cursor = semicolon + 1
                        continue
            visible.append(raw[cursor])
            ends.append(text_node.start + cursor + 1)
            cursor += 1
    return "".join(visible), tuple(ends)


def _normalized_offsets(value: str) -> tuple[str, list[int]]:
    """Normalize text as a saved anchor was, with each character's source end.

    Characters that only normalize together, such as a letter and the accent
    after it, share the end of their group.
    """

    normalized: list[str] = []
    ends: list[int] = []
    start = 0
    while start < len(value):
        end = start + 1
        while True:
            # Also a halfwidth voicing mark, which combines only once normalized.
            while end < len(value) and unicodedata.combining(
                unicodedata.normalize("NFKC", value[end])[0]
            ):
                end += 1
            group = unicodedata.normalize("NFKC", value[start:end])
            following = value[end : end + 1]
            if not following or unicodedata.normalize(
                "NFKC", value[start : end + 1]
            ) == group + unicodedata.normalize("NFKC", following):
                break
            end += 1
        normalized.append(group)
        ends.extend([end] * len(group))
        start = end
    return "".join(normalized), ends


def _reader_target_anchor_end(fragment: str, note: ReaderNoteCandidate) -> int | None:
    """Return where the text of a note ends, or ``None`` if it is not there."""

    visible, raw_ends = _visible_text_offsets(fragment)
    # The editor shows a space for a character that cannot be shown.
    normalized, ends = _normalized_offsets(CONTROL_CHARACTER_RE.sub(" ", visible))
    occurrences = _text_occurrences(
        normalized, unicodedata.normalize("NFKC", note.anchor_text or "")
    )
    occurrence = note.occurrence_index
    if occurrence is None or occurrence >= len(occurrences):
        return None
    _start, normalized_end = occurrences[occurrence]
    raw_end = raw_ends[ends[normalized_end - 1] - 1]
    # A visible selection that ends inside nested inline elements belongs after
    # those closing elements.  Never cross the containing block close, which
    # keeps the noteref inside the rendered block.
    while raw_end < len(fragment):
        match = _INLINE_CLOSE_TAG_RE.match(fragment, raw_end)
        if match is None:
            break
        raw_end = match.end()
    return raw_end


def _after_link(fragment: str, offset: int) -> int:
    """Move a note mark that would stand inside a link to just after the link."""

    inside = False
    for match in _LINK_TAG_RE.finditer(fragment):
        if match.start() >= offset:
            if inside and match.group(1):
                return match.end()
            if not inside:
                break
        else:
            inside = not match.group(1) and not match.group(0).endswith("/>")
    return offset


def _block_end_insertion_point(fragment: str, *, is_element: bool) -> int:
    """Return where the text of a block ends, inside the element that holds it."""

    text = fragment.rstrip()
    closing_tag = re.search(r"</[^<>]*>\Z", text) if is_element else None
    return closing_tag.start() if closing_tag else len(text)


def _without_controls(document: str) -> str:
    """Drop characters of the source that no document format can hold."""

    return CONTROL_CHARACTER_RE.sub("", document)


def _existing_html_ids(document: str) -> set[str]:
    try:
        _roots, _text_nodes = _LosslessParser(document).parse()
    except BlockContractError:
        return set()
    result: set[str] = set()
    for node in _nodes(_roots):
        for attr in node.attrs:
            if attr.name.lower() == "id" and attr.value:
                result.add(attr.value)
    return result


def _apply_note_insertions(
    fragment: str, insertions: Sequence[tuple[int, int, str]]
) -> str:
    """Apply raw offsets from right to left, preserving service order."""

    result = fragment
    grouped: dict[int, list[tuple[int, str]]] = {}
    for offset, order, reference in insertions:
        grouped.setdefault(offset, []).append((order, reference))
    for offset in sorted(grouped, reverse=True):
        if not 0 <= offset <= len(result):
            raise BlockContractError("target-document-note-anchor")
        references = "".join(reference for _order, reference in sorted(grouped[offset]))
        result = result[:offset] + references + result[offset:]
    return result



def _nested_blocks(
    content_blocks: Sequence[TranslationBlock],
) -> dict[str, tuple[TranslationBlock, ...]]:
    """Return, for each block, the blocks translated on their own inside it.

    An element with text of its own beside a nested block, such as
    ``<dd>Intro<p>More.</p></dd>``, has a source envelope that covers the
    nested block too. Their slots are disjoint, so such a block is
    reconstructed from the text it owns instead of its whole envelope.
    """

    ordered = sorted(content_blocks, key=lambda block: block.source_start)
    starts = [block.source_start for block in ordered]
    return {
        block.id: tuple(
            other
            for other in ordered[
                bisect_left(starts, block.source_start) : bisect_left(
                    starts, block.source_end
                )
            ]
            if other.id != block.id and other.source_end <= block.source_end
        )
        for block in content_blocks
    }


def _enclosing_token_ids(
    block: TranslationBlock,
    nested_blocks: Sequence[TranslationBlock],
) -> frozenset[str]:
    """Keep wrappers spanning nested translated blocks in the source skeleton."""

    if not nested_blocks or not block.protected_inline:
        return frozenset()
    element_spans: dict[str, tuple[int, int]] = {}
    for token in block.protected_inline:
        start, end = element_spans.get(
            token.element_id, (token.raw_start, token.raw_end)
        )
        element_spans[token.element_id] = (
            min(start, token.raw_start),
            max(end, token.raw_end),
        )
    fixed_elements = {
        element_id
        for element_id, (start, end) in element_spans.items()
        if any(
            start <= child.source_start and child.source_end <= end
            for child in nested_blocks
        )
    }
    return frozenset(
        token.id for token in block.protected_inline if token.element_id in fixed_elements
    )


def _target_replacement_span(
    block: TranslationBlock,
    fixed_token_ids: frozenset[str] = frozenset(),
    *,
    legacy_direct_prose: bool = False,
) -> tuple[int, int]:
    """Return the raw source envelope actually owned by one target replacement."""

    if not legacy_direct_prose:
        return block.source_start, block.source_end
    spans = [
        (slot.raw_start, slot.raw_end)
        for slot in block.slots
        if slot.kind != "attribute" and slot.disposition != "structural-only"
    ] + [
        (token.raw_start, token.raw_end)
        for token in block.protected_inline
        if token.id not in fixed_token_ids
    ]
    if not spans:
        raise BlockContractError("target-render-legacy-direct-prose-span")
    start = min(item[0] for item in spans)
    end = max(item[1] for item in spans)
    if not (block.source_start <= start < end <= block.source_end):
        raise BlockContractError("target-render-core-span")
    return start, end


def _attribute_and_content_blocks(
    plan: TranslationSourcePlan,
) -> tuple[list[TranslationBlock], list[TranslationBlock]]:
    attribute_blocks: list[TranslationBlock] = []
    content_blocks: list[TranslationBlock] = []
    for block in plan.blocks:
        if _is_accessibility_attribute_block(block):
            attribute_blocks.append(block)
        else:
            content_blocks.append(block)
    return attribute_blocks, content_blocks


def _replacement_spans(
    content_blocks: Sequence[TranslationBlock],
    nested_blocks: Mapping[str, tuple[TranslationBlock, ...]],
    fixed_tokens: Mapping[str, frozenset[str]],
) -> dict[str, tuple[int, int]]:
    return {
        block.id: _target_replacement_span(
            block,
            fixed_tokens[block.id],
            legacy_direct_prose=bool(nested_blocks[block.id]),
        )
        for block in content_blocks
    }


def _overlapping_ids(spans: Mapping[str, tuple[int, int]]) -> set[str]:
    """Return the blocks whose replaced text reaches into the next one's."""

    ordered = sorted((span, block_id) for block_id, span in spans.items())
    return {
        left_id
        for (left, left_id), (right, _right_id) in pairwise(ordered)
        if left[1] > right[0]
    }


def overlapping_blocks(plan: TranslationSourcePlan) -> tuple[TranslationBlock, ...]:
    """Blocks with text on both sides of a block that is translated on its own."""

    _attributes, content_blocks = _attribute_and_content_blocks(plan)
    nested_blocks = _nested_blocks(content_blocks)
    fixed_tokens = {
        block.id: _enclosing_token_ids(block, nested_blocks[block.id])
        for block in content_blocks
    }
    overlapping = _overlapping_ids(
        _replacement_spans(content_blocks, nested_blocks, fixed_tokens)
    )
    return tuple(block for block in content_blocks if block.id in overlapping)


def render_target_document(
    plan: TranslationSourcePlan,
    plan_id: str,
    candidates: Mapping[str, TargetBlockCandidate],
    *,
    target_language: str,
    notes: Mapping[
        str,
        Sequence[BlockNoteCandidate | ReaderNoteCandidate | Mapping[str, object]],
    ]
    | None = None,
) -> str:
    """Reconstruct one complete target document from exactly one result per block."""

    return _render_target_document(
        plan, plan_id, candidates, target_language=target_language, notes=notes
    )


def _render_target_document(
    plan: TranslationSourcePlan,
    plan_id: str,
    candidates: Mapping[str, TargetBlockCandidate],
    *,
    target_language: str,
    notes: Mapping[
        str,
        Sequence[BlockNoteCandidate | ReaderNoteCandidate | Mapping[str, object]],
    ]
    | None,
) -> str:
    if not isinstance(target_language, str) or not SAFE_LANGUAGE_RE.fullmatch(
        target_language
    ):
        raise BlockContractError("target-render-language")
    if set(candidates) != {block.id for block in plan.blocks}:
        raise BlockContractError("target-document-block-cardinality")
    candidates_by_block = dict(candidates)
    attribute_blocks, content_blocks = _attribute_and_content_blocks(plan)
    attribute_blocks.sort(key=lambda block: block.source_start)
    attribute_starts = [block.source_start for block in attribute_blocks]
    nested_blocks = _nested_blocks(content_blocks)
    fixed_tokens = {
        block.id: _enclosing_token_ids(block, nested_blocks[block.id])
        for block in content_blocks
    }
    replacement_spans = _replacement_spans(content_blocks, nested_blocks, fixed_tokens)
    if _overlapping_ids(replacement_spans):
        raise BlockContractError("target-document-block-overlap")
    source_nodes = _source_nodes(plan)
    object_spans = _inline_object_spans(
        source_nodes, text_units=_has_text_units(plan)
    )
    consumed_attribute_blocks: set[str] = set()
    replacements: list[tuple[int, int, str]] = []
    note_endnotes: list[
        tuple[BlockNoteCandidate | ReaderNoteCandidate, str, str, int]
    ] = []
    if notes is None:
        notes = {}
    elif not isinstance(notes, Mapping):
        raise BlockContractError("target-document-note-shape")
    plan_block_ids = {block.id for block in plan.blocks}
    if any(block_id not in plan_block_ids for block_id in notes):
        raise BlockContractError("target-document-note-owner")
    if any(notes.get(block.id) for block in attribute_blocks if block.id in notes):
        raise BlockContractError("target-document-note-attribute")
    note_number = 0
    note_label = html.escape(reader_labels(target_language).note, quote=True)
    for block in content_blocks:
        candidate = candidates.get(block.id)
        if candidate is None:
            raise BlockContractError("target-document-block-missing")
        replacement_start, replacement_end = replacement_spans[block.id]
        nested = _contained_attribute_values(
            plan,
            plan_id,
            replacement_spans[block.id],
            attribute_blocks[
                bisect_left(attribute_starts, replacement_start) : bisect_left(
                    attribute_starts, replacement_end
                )
            ],
            candidates_by_block,
        )
        consumed_attribute_blocks.update(nested[1])
        block_notes: list[BlockNoteCandidate] = []
        reader_notes: list[ReaderNoteCandidate] = []
        raw_block_notes = notes.get(block.id, ())
        if raw_block_notes is None or isinstance(raw_block_notes, (str, bytes)):
            raise BlockContractError("target-document-note-shape")
        if not isinstance(raw_block_notes, Sequence):
            raise BlockContractError("target-document-note-shape")
        for index, item in enumerate(raw_block_notes):
            if isinstance(item, BlockNoteCandidate):
                note = item
                if note.block_id != block.id:
                    raise BlockContractError("target-document-note-owner")
            elif isinstance(item, ReaderNoteCandidate) or (
                isinstance(item, Mapping)
                and (
                    "anchor_kind" in item
                    or "kind" in item
                    or isinstance(item.get("anchor"), Mapping)
                )
            ):
                reader_notes.append(_coerce_reader_note(item, block.id))
                continue
            elif isinstance(item, Mapping) and set(item) >= {"anchor_text", "body"}:
                legacy_index = len(block_notes)
                note = BlockNoteCandidate(
                    block_id=block.id,
                    anchor_text=item["anchor_text"],
                    body=item["body"],
                    order_index=legacy_index,
                )
            elif isinstance(item, Mapping) and set(item) == {"anchor", "body"}:
                legacy_index = len(block_notes)
                note = BlockNoteCandidate(
                    block_id=block.id,
                    anchor_text=item["anchor"],
                    body=item["body"],
                    order_index=legacy_index,
                )
            else:
                raise BlockContractError("target-document-note-shape")
            if note.order_index != len(block_notes):
                raise BlockContractError("target-document-note-order")
            block_notes.append(note)
        fragment = render_target_block_fragment(
            plan,
            plan_id,
            block,
            candidate,
            target_language=target_language,
            nested_lexical_replacements=nested[0],
            fixed_token_ids=fixed_tokens[block.id],
            legacy_direct_prose=bool(nested_blocks[block.id]),
            inline_object_spans=object_spans,
            note_anchor_texts=tuple(note.anchor_text for note in block_notes),
        )
        if block_notes:
            # Rendering verifies already accepted notes independently of the
            # generation profile, which was enforced against the frozen packet.
            validate_note_candidates(
                block_notes,
                {block.id: fragment},
                annotation_profile=ANNOTATION_PROFILE_STUDY,
            )
        note_specs: list[
            tuple[BlockNoteCandidate | ReaderNoteCandidate, str, str, int]
        ] = []
        for note in [*block_notes, *reader_notes]:
            note_number += 1
            if isinstance(note, BlockNoteCandidate):
                note_id, reference_id = stable_note_ids(block.id, note.order_index)
            else:
                note_id, reference_id = stable_reader_note_ids(note.id)
            note_specs.append((note, note_id, reference_id, note_number))
            note_endnotes.append((note, note_id, reference_id, note_number))

        insertions: list[tuple[int, int, str]] = []
        for service_order, (note, note_id, reference_id, number) in enumerate(
            note_specs
        ):
            end = None
            if isinstance(note, BlockNoteCandidate):
                _start, end = note_anchor_span(fragment, note.anchor_text)
            elif note.anchor_kind == "target":
                end = _reader_target_anchor_end(fragment, note)
            if end is None:
                end = _block_end_insertion_point(
                    fragment,
                    is_element=not nested_blocks[block.id]
                    and "/direct_prose()[" not in block.locator,
                )
            end = _after_link(fragment, end)
            reference = (
                f'<a id="{html.escape(reference_id, quote=True)}" '
                f'href="#{html.escape(note_id, quote=True)}" role="doc-noteref" '
                f'epub:type="noteref" aria-label="{note_label} T{number}">[T{number}]</a>'
            )
            insertions.append((end, service_order, reference))
        if insertions:
            fragment = _apply_note_insertions(fragment, insertions)
        replacements.append((replacement_start, replacement_end, fragment))
    text_replacements = list(replacements)
    replacements.extend(
        _render_standalone_attribute_opening_tags(
            plan,
            plan_id,
            [
                block
                for block in attribute_blocks
                if block.id not in consumed_attribute_blocks
            ],
            candidates_by_block,
            target_language,
            source_nodes=source_nodes,
        )
    )
    replacements.extend(
        _container_languages(
            source_nodes,
            replacements,
            plan.source_language,
            target_language,
            text_units=_has_text_units(plan),
        )
    )
    exclusions = corrected_exclusions(plan)
    if exclusions:
        # A label goes with the element that was excluded around it.
        replacements = [
            item for item in replacements if not _lies_within(item, exclusions)
        ]
        replacements.extend(exclusions)
    # Source plans prove non-overlapping canonical blocks.  Keep an explicit
    # check here because target reconstruction is a separate trust boundary.
    ordered = sorted(replacements)
    if any(left[1] > right[0] for left, right in pairwise(ordered)):
        raise BlockContractError("target-document-block-overlap")
    document = _apply_replacements(plan.snapshot.output_html, replacements)
    if plan.planner_version == CORRECTED_BLOCK_PLANNER_VERSION:
        document = _reconnect_references(
            document, source_nodes, text_replacements, replacements, exclusions
        )
    document = _without_controls(document)
    document = _complete_target_document(document, target_language)
    generated_ids = [item[1] for item in note_endnotes] + [
        item[2] for item in note_endnotes
    ]
    if len(set(generated_ids)) != len(generated_ids) or set(
        generated_ids
    ) & _existing_html_ids(plan.snapshot.output_html):
        raise BlockContractError("target-document-note-id")
    if note_endnotes:
        endnotes = render_endnotes(note_endnotes, language=target_language)
        body_close = re.search(r"</body\s*>", document, re.IGNORECASE)
        if body_close is None:
            raise BlockContractError("target-document-note-root")
        document = (
            document[: body_close.start()] + endnotes + document[body_close.start() :]
        )
    result = validate_target_semantic_document(document)
    if not result.valid:
        result = validate_target_semantic_document(
            document,
            source=_complete_target_document(
                _without_controls(plan.snapshot.output_html), target_language
            ),
        )
    if not result.valid:
        raise BlockContractError("target-document-validation")
    return document


def _lies_within(
    item: tuple[int, int, str], spans: Sequence[tuple[int, int, str]]
) -> bool:
    return any(start <= item[0] and item[1] <= end for start, end, _text in spans)


def _reconnect_references(
    document: str,
    source_nodes: Sequence[_Node],
    text_replacements: Sequence[tuple[int, int, str]],
    replacements: Sequence[tuple[int, int, str]],
    exclusions: Sequence[tuple[int, int, str]],
) -> str:
    """Keep what refers to an element that a correction removed in working order.

    A merge drops the second element and its id, and an exclusion drops all it
    covers. A link to such an id leads to an empty anchor in the block that now
    stands in its place. The mark of an excluded note stays as plain text.
    """

    try:
        nodes = _nodes(_LosslessParser(document).parse()[0])
    except BlockContractError:
        return document
    present = {node.attr("id") for node in nodes}
    removed = {
        identifier: node.start
        for node in source_nodes
        if (identifier := node.attr("id")) and identifier not in present
    }
    if not removed:
        return document

    # Where the text of each block stands in the source and in this document.
    shift = 0
    texts = set(text_replacements)
    placed: list[tuple[int, int, int]] = []
    for item in sorted(replacements):
        start, end, text = item
        if item in texts:
            placed.append((start, end, start + shift))
        shift += len(text) - (end - start)
    by_start = {node.start: node for node in reversed(nodes)}

    referenced = {name for node in nodes for name in _local_references(node)}
    edits: list[tuple[int, int, str]] = []
    anchored: set[str] = set()
    for node in nodes:
        if _is_noteref(node) and (note := (node.attr("href") or "")[1:]) in removed:
            offset = removed[note]
            if any(start <= offset < end for start, end, _text in exclusions):
                if node.end_tag_start is not None and node.end is not None:
                    opening, closing = "", ""
                    if (own := node.attr("id")) and own in referenced:
                        opening = f'<span id="{html.escape(own, quote=True)}">'
                        closing = "</span>"
                    edits.append((node.start, node.start_tag_end, opening))
                    edits.append((node.end_tag_start, node.end, closing))
                continue
        for identifier in _local_references(node):
            offset = removed.get(identifier)
            if offset is None or identifier in anchored:
                continue
            position = _anchor_position(offset, placed, by_start)
            if position is not None:
                escaped = html.escape(identifier, quote=True)
                edits.append((position, position, f'<span id="{escaped}"></span>'))
                anchored.add(identifier)
    for start, end, text in sorted(edits, reverse=True):
        document = document[:start] + text + document[end:]
    return document


def _anchor_position(
    offset: int,
    placed: Sequence[tuple[int, int, int]],
    by_start: Mapping[int, _Node],
) -> int | None:
    """Return the start of the block at, after or else before a source offset."""

    if not placed:
        return None
    position = next(
        (output for _start, end, output in placed if end > offset), placed[-1][2]
    )
    node = by_start.get(position)
    if node is None or node.tag in _INLINE:
        return position
    return node.start_tag_end


def _is_accessibility_attribute_block(block: TranslationBlock) -> bool:
    return bool(lexical_slots(block)) and not any(
        slot.kind != "attribute" for slot in block.slots
    )


def _contained_attribute_values(
    plan: TranslationSourcePlan,
    plan_id: str,
    container: tuple[int, int],
    attribute_blocks: Sequence[TranslationBlock],
    candidates: Mapping[str, TargetBlockCandidate],
) -> tuple[dict[tuple[int, int], str], set[str]]:
    """Map declared accessibility blocks into one replaced source span."""

    values: dict[tuple[int, int], str] = {}
    consumed: set[str] = set()
    for attribute_block in attribute_blocks:
        if not (
            container[0]
            <= attribute_block.source_start
            < attribute_block.source_end
            <= container[1]
        ):
            continue
        slots = lexical_slots(attribute_block)
        if len(slots) != 1:
            raise BlockContractError("target-render-accessibility")
        candidate = candidates.get(attribute_block.id)
        if candidate is None:
            raise BlockContractError("target-document-block-missing")
        require_valid_target_candidate(
            plan,
            plan_id,
            attribute_block,
            candidate,
        )
        value = candidate.lexical_attributes[0].value
        key = (attribute_block.source_start, attribute_block.source_end)
        if key in values:
            raise BlockContractError("target-render-nested-lexical-duplicate")
        values[key] = value
        consumed.add(attribute_block.id)
    return values, consumed


def _source_nodes(plan: TranslationSourcePlan) -> list[_Node]:
    """Parse the immutable source once for document assembly."""

    source = plan.snapshot.output_html
    try:
        roots, _texts = _LosslessParser(source).parse()
        for root in roots:
            if isinstance(root, _Node):
                _source_offsets(root, source)
    except BlockContractError as exc:
        raise BlockContractError("target-render-source") from exc
    return _nodes(roots)


def _attribute_owner_index(
    plan: TranslationSourcePlan, nodes: Sequence[_Node]
) -> dict[tuple[int, int], _Node]:
    """Index canonical attribute-value spans by their verified opening tag.

    Accessibility blocks only retain the value span, so target reconstruction
    uses the parsed immutable source to recover their owning element.  This
    keeps language derivation element-scoped without guessing from source text.
    """

    source = plan.snapshot.output_html
    index: dict[tuple[int, int], _Node] = {}
    for node in nodes:
        for attr in node.attrs:
            if attr.value_start is None or attr.value_end is None:
                continue
            span = (attr.value_start, attr.value_end)
            if (
                span in index
                or not (node.start < span[0] <= span[1] < node.start_tag_end)
                or source[span[0] : span[1]] != (attr.value or "")
            ):
                raise BlockContractError("target-render-attribute-owner")
            # The planner keeps empty values structural-only, so no block can
            # own one; a block pointing at an empty span finds no owner.
            if span[0] < span[1]:
                index[span] = node
    return index


def _render_standalone_attribute_opening_tags(
    plan: TranslationSourcePlan,
    plan_id: str,
    blocks: Sequence[TranslationBlock],
    candidates: Mapping[str, TargetBlockCandidate],
    target_language: str,
    *,
    source_nodes: Sequence[_Node],
) -> list[tuple[int, int, str]]:
    """Replace all translated standalone attributes of each owner atomically."""

    owners = _attribute_owner_index(plan, source_nodes)
    grouped: dict[tuple[int, int], tuple[_Node, dict[tuple[int, int], str]]] = {}
    for block in blocks:
        slots = lexical_slots(block)
        if len(slots) != 1:
            raise BlockContractError("target-render-accessibility")
        candidate = candidates.get(block.id)
        if candidate is None:
            raise BlockContractError("target-document-block-missing")
        require_valid_target_candidate(plan, plan_id, block, candidate)
        slot = slots[0]
        span = (slot.raw_start, slot.raw_end)
        owner = owners.get(span)
        if (
            owner is None
            or slot.source_value != plan.snapshot.output_html[span[0] : span[1]]
        ):
            raise BlockContractError("target-render-attribute-owner")
        owner_span = (owner.start, owner.start_tag_end)
        owner_values = grouped.setdefault(owner_span, (owner, {}))[1]
        if span in owner_values:
            raise BlockContractError("target-render-attribute-duplicate")
        owner_values[span] = candidate.lexical_attributes[0].value

    source = plan.snapshot.output_html
    rendered: list[tuple[int, int, str]] = []
    for (start, end), (_owner, values) in grouped.items():
        rendered.append(
            (
                start,
                end,
                _translated_opening_tag(source, (start, end), values, target_language),
            )
        )
    return rendered


def _container_languages(
    source_nodes: Sequence[_Node],
    replacements: Sequence[tuple[int, int, str]],
    source_language: str,
    target_language: str,
    *,
    text_units: bool,
) -> list[tuple[int, int, str]]:
    """Mark what holds translated text, such as a chapter, with its new language.

    A passage in another language keeps its mark. The mark of a whole chapter is
    often wrong, and a plan that did not trust it has translated the chapter.
    """

    spans = sorted((start, end) for start, end, _value in replacements)
    result: list[tuple[int, int, str]] = []
    for node in source_nodes:
        index = bisect_left(spans, (node.start_tag_end, 0))
        if (
            index == len(spans)
            or spans[index][1] > (node.end or node.start_tag_end)
            or (index and spans[index - 1][1] > node.start)
        ):
            continue  # It holds no translation, or a translation rewrites it.
        for attr in node.attrs:
            if (
                attr.name.lower() in {"lang", "xml:lang"}
                and attr.value
                and attr.value_start is not None
                and attr.value_end is not None
                and (
                    not is_foreign(node, source_language)
                    if text_units
                    else primary_language(attr.value)
                    == primary_language(source_language)
                )
            ):
                value = html.escape(target_language, quote=True)
                result.append((attr.value_start, attr.value_end, value))
    return result


__all__ = [
    "TARGET_SEMANTIC_VALIDATOR_VERSION",
    "TargetSemanticValidationResult",
    "overlapping_blocks",
    "render_target_block_fragment",
    "render_target_document",
    "validate_target_semantic_document",
]
