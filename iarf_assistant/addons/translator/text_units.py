"""Cut a document into units of translation, as planner version 4 does.

A unit is a run of text and inline elements without any block-level element in
it. Every element that is not inline starts a new one, so a list item with a
nested list gives a unit before the list, one for each nested item, and one for
the text after it. A translation replaces exactly its own run, and the elements
around it stay as they are in the source.

The rules here are frozen: a stored plan is rebuilt with them and compared. To
change one, add a planner version.
"""

# These are the newest rules of the planner, which shares its parser with them.
# pyright: reportPrivateUsage=false

from __future__ import annotations

import re
import uuid
from collections import deque
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass
from html import unescape

from carlina.core.semantic_html import SAFE_LANGUAGE_RE

from .block_contract import CoverageEntry, SourceSlot, TranslationBlock, sha256_text
from .block_planner import (
    _EXCLUDED_TAGS,
    _INLINE,
    _LITERAL_TAGS,
    _MARGINALIA_RE,
    _PRINTED_RE,
    _RUBY_READING_TAGS,
    _anchors,
    _break_slot,
    _build_projection,
    _element_tokens,
    _has_ancestor,
    _has_class_ancestor,
    _inherited_prose_role,
    _iter_nodes,
    _Node,
    _node_locator,
    _note_ancestor,
    _noteref,
    _role,
    _slot_id,
    _Text,
    _text_locator,
    _wire,
    is_page_break,
)
from .source_language import primary_language

# What can stand in a sentence. Any other element is a unit of its own.
_RUBY_TAGS = frozenset({"rp", "rt", "ruby"})
_IN_TEXT = _INLINE | _RUBY_TAGS | {"img"}
_NOTE_ROLES = frozenset({"doc-endnote", "doc-footnote"})
_NOTE_TYPES = frozenset({"endnote", "footnote"})
# The date in <time> is ordinary text. Its form for machines is an attribute.
_FIXED_TAGS = _LITERAL_TAGS - {"time"}
_TOC_PAGE_LABEL_RE = re.compile(r"toc-page-label", re.IGNORECASE)
_WHOLE_TEXT_TAGS = frozenset({"body", "html", "main"})
_NOTE_SECTION_ROLES = frozenset({"doc-endnotes", "doc-footnotes"})
_CHAPTER_ID_RE = re.compile(r"epub-document-[0-9]+")
# A backslash belongs to the character after it, so the line break "\\[4pt]" in
# an equation does not open another one.
_FIXED_TEXT_RE = re.compile(
    r"(?<!\\)(?:\\\\)*(?P<equation>\\(?:"
    r"\((?:[^\\]|\\[^()\[\]])*+\\\)"
    r"|\[(?:[^\\]|\\[^\[\]])*+\\\]))"
    r"|(?P<template>\{\{[^{}]{1,256}\}\})",
    re.DOTALL,
)
# An equation with words, such as "\text{Profit}" or "\text{if}", has something
# to translate. Short names of quantities and units, such as "\text{kg}", do not.
_WORDS_IN_EQUATION_RE = re.compile(
    r"\\(?:text\w*|mbox|intertext)\s*\{(?:"
    r"(?:by|et|if|is|ob|of|on|or|ou|se|si|to)\}|[^{}]*?"
    r"(?:[^\W\d_]{3}|[^\W\d_a-zA-Z]{2}|[^\W\d_]{2}\s|\s[^\W\d_]{2}))"
)
# The number of a printed page: "12", "[xii]", "p. 12", "Page 12-13", "12r".
_ROMAN = r"(?=[ivxlcdm])m{0,4}(?:cm|cd|d?c{0,4})(?:xc|xl|l?x{0,4})(?:ix|iv|v?i{0,4})"
_PAGE_LABEL_RE = re.compile(
    rf"[\W_]*(?:(?:pages?|[^\W\d_]{{1,3}})\W*(?=\d)|(?:pages?|[^\W\d_]{{1,3}})\W+)?"
    rf"(?:\d{{1,5}}[^\W\d_]?|{_ROMAN})(?:\W+(?:\d{{1,5}}[^\W\d_]?|{_ROMAN}))?[\W_]*",
    re.IGNORECASE,
)
_LONGEST_PAGE_LABEL = 40
# Formulas and icons that a program draws out of letters.
_DRAWN_RE = re.compile(r"katex|mathjax|mjx|icon", re.IGNORECASE)
# Spacers that some books put alone into a paragraph.
_INVISIBLE = dict.fromkeys(map(ord, "\u00ad\u200b\u200c\u200d\u200e\u200f\u2060\ufeff"))

_FIXED_POLICIES = {"equation": "equation", "template": "template-token"}
_EXCLUDED = "excluded-with-reason"
_FIXED = "literal-preserved"
_WORDS = ("translatable", "semantic-prose")
_SPACE = ("translatable", "inline-space")

type _Item = _Node | _Text


@dataclass(frozen=True, slots=True)
class _Piece:
    """A stretch of text that is treated alike, and the text node it begins in."""

    text: _Text
    start: int
    end: int
    disposition: str
    policy: str

    @property
    def is_whole(self) -> bool:
        return (self.start, self.end) == (self.text.start, self.text.end)

    @property
    def kind(self) -> str:
        return "entity" if self.text.entity and self.is_whole else "text"

    @property
    def locator(self) -> str:
        locator, origin = _text_locator(self.text), self.text.start
        if self.is_whole:
            return locator
        return f"{locator}/run[{self.start - origin}:{self.end - origin}]"


@dataclass(frozen=True, slots=True)
class _Run:
    """Neighbouring inline content, without the empty things at its edges."""

    parent: _Node | None
    number: int
    content: tuple[_Item, ...]
    edges: tuple[_Item, ...]
    fills_parent: bool


@dataclass(frozen=True, slots=True)
class _Unit:
    identity: str
    role: str
    locator: str
    start: int
    end: int


class _Source:
    """One parsed document, and what its text is."""

    def __init__(self, roots: Sequence[_Item], html: str, language: str) -> None:
        self.html = html
        self._roots = roots
        self._language = language
        self._policies: dict[int, tuple[str, str]] = {}
        # Elements that are units of their own, or that hold one.
        self._dividing: set[int] = set()
        # Elements with text that a reader sees.
        self._worded: set[int] = set()
        for root in roots:
            self._survey(root)

    def _survey(self, item: _Item) -> None:
        if isinstance(item, _Text):
            return
        for child in item.children:
            self._survey(child)
        if any(id(child) in self._dividing for child in item.children) or (
            _stands_alone(item)
        ):
            self._dividing.add(id(item))
        if any(map(self._has_text, item.children)):
            self._worded.add(id(item))

    def _has_text(self, item: _Item) -> bool:
        if isinstance(item, _Node):
            return id(item) in self._worded
        return not is_blank(item.raw) and self.policy(item.parent)[0] != _EXCLUDED

    def runs(self) -> Iterator[_Run]:
        yield from self._runs_of(None, self._roots)
        for node in _iter_nodes(self._roots):
            if id(node) in self._dividing:
                yield from self._runs_of(node, node.children)

    def _runs_of(
        self, parent: _Node | None, children: Sequence[_Item]
    ) -> Iterator[_Run]:
        whole = not any(id(child) in self._dividing for child in children)
        number = 0
        run: list[_Item] = []
        for child in (*children, None):
            if child is not None and id(child) not in self._dividing:
                run.append(child)
                continue
            worded = [index for index, item in enumerate(run) if self._has_text(item)]
            first, last = (worded[0], worded[-1] + 1) if worded else (0, 0)
            number += bool(worded)
            yield _Run(
                parent,
                number,
                tuple(run[first:last]),
                (*run[:first], *run[last:]),
                fills_parent=whole,
            )
            run = []

    def policy(self, parent: _Node | None) -> tuple[str, str]:
        """Say what becomes of the words in an element."""

        key = id(parent)
        if key not in self._policies:
            self._policies[key] = self._find_policy(parent)
        return self._policies[key]

    def _find_policy(self, parent: _Node | None) -> tuple[str, str]:
        excluded = exclusion_reason(parent)
        if excluded is not None:
            return _EXCLUDED, excluded
        if _has_ancestor(parent, _FIXED_TAGS):
            return _FIXED, "literal-element"
        if is_page_break(parent) or is_in_page_label(parent):
            return _FIXED, "printed-locator"
        if _noteref(parent):
            return _FIXED, "note-reference"
        if _has_class_ancestor(parent, _TOC_PAGE_LABEL_RE):
            return _FIXED, "toc-page-label"
        if is_foreign(parent, self._language):
            return _FIXED, "foreign-language"
        return _WORDS

    def pieces(self, items: Iterable[_Item]) -> Iterator[_Piece]:
        for group in _adjoining_texts(items):
            disposition, policy = self.policy(group[0].parent)
            start, end = group[0].start, group[-1].end
            if disposition == _EXCLUDED or (
                disposition == _FIXED and not is_blank(self.html[start:end])
            ):
                yield _Piece(group[0], start, end, disposition, policy)
            else:
                yield from self._prose_pieces(group)

    def _prose_pieces(self, texts: Sequence[_Text]) -> Iterator[_Piece]:
        """Keep an equation or a template in one piece, whatever entities it has."""

        waiting = deque(texts)
        cursor, last = texts[0].start, texts[-1].end
        fixed = [
            (*match.span(kind), policy)
            for match in _FIXED_TEXT_RE.finditer(self.html, cursor, last)
            for kind, policy in _FIXED_POLICIES.items()
            if match[kind] and not _WORDS_IN_EQUATION_RE.search(match[kind])
        ]
        for start, end, policy in (*fixed, (last, last, "")):
            while cursor < start:
                text = waiting[0]
                stop = min(start, text.end)
                free = _SPACE if is_blank(self.html[cursor:stop]) else _WORDS
                yield _Piece(text, cursor, stop, *free)
                cursor = stop
                if cursor == text.end:
                    waiting.popleft()
            if start < end:
                yield _Piece(waiting[0], start, end, _FIXED, policy)
                cursor = end
                while waiting and waiting[0].end <= cursor:
                    waiting.popleft()


def _stands_alone(node: _Node) -> bool:
    if node.tag not in _IN_TEXT:
        return True
    if node.tag in _RUBY_TAGS:
        return False
    if "toc-entry-title" in node.classes():
        return True
    types = (node.attr("epub:type") or "").lower().split()
    return (node.attr("role") or "").lower() in _NOTE_ROLES or any(
        kind in _NOTE_TYPES for kind in types
    )


def _holds_a_chapter(node: _Node) -> bool:
    return node.tag in _WHOLE_TEXT_TAGS or (
        node.tag == "section"
        and (
            (node.attr("role") or "").lower() in _NOTE_SECTION_ROLES
            or _CHAPTER_ID_RE.fullmatch(node.attr("id") or "") is not None
        )
    )


def _ancestors(node: _Node | None) -> Iterator[_Node]:
    while node is not None:
        yield node
        node = node.parent


def _texts(items: Iterable[_Item]) -> Iterator[_Text]:
    for item in items:
        if isinstance(item, _Text):
            yield item
        else:
            yield from _texts(item.children)


def is_out_of_sight(node: _Node | None) -> bool:
    """Say whether an element or one around it hides its text."""

    unknown: list[_Node] = []
    while node is not None and node.out_of_sight is None:
        unknown.append(node)
        node = node.parent
    hidden = node is not None and bool(node.out_of_sight)
    for item in reversed(unknown):
        hidden = hidden or _hides_its_text(item)
        item.out_of_sight = hidden
    return hidden


def _hides_its_text(node: _Node) -> bool:
    """Say whether an element hides its text, or only draws something with it.

    ``aria-hidden`` hides nothing from a reader who sees the page. Words that
    have it, such as the first letter of a chapter, are translated.
    """

    if node.has_attr("hidden") or "hidden" in node.classes():
        return True
    return (node.attr("aria-hidden") or "").lower() == "true" and (
        _has_class_ancestor(node, _DRAWN_RE)
        or not any(
            character.isalpha()
            for text in _texts(node.children)
            for character in unescape(text.raw)
        )
    )


def exclusion_reason(node: _Node | None) -> str | None:
    """Why content at ``node`` stays out of a translation, if it does."""

    if _has_ancestor(node, _EXCLUDED_TAGS) or is_out_of_sight(node):
        return "hidden-or-nonprose"
    if _has_ancestor(node, _RUBY_READING_TAGS):
        return "ruby-reading"
    if _has_class_ancestor(node, _MARGINALIA_RE):
        return "running-marginalia"
    return None


def goes_back_whole(node: _Node) -> bool:
    """Say whether an inline element has text, but none that a reader sees.

    That is the mark of a printed page with its number, or a formula that is
    drawn. A translator cannot see it, so it returns to its place as it is.
    """

    return node.tag in _INLINE and _texts_held(node) == (False, True)


def _texts_held(node: _Node) -> tuple[bool, bool]:
    """Say whether an element holds text that is seen, and text that is not."""

    if node.texts_held is None:
        seen = unseen = False
        for item in node.children:
            if isinstance(item, _Node):
                inner = _texts_held(item)
                seen, unseen = seen or inner[0], unseen or inner[1]
            elif not is_blank(item.raw):
                hidden = is_out_of_sight(node)
                seen, unseen = seen or not hidden, unseen or hidden
        node.texts_held = seen, unseen
    return node.texts_held


def _placed_elements(items: Iterable[_Item]) -> Iterator[_Node]:
    """Yield the elements that a translation has to place itself."""

    for item in items:
        if isinstance(item, _Node) and not goes_back_whole(item):
            yield item
            yield from _placed_elements(item.children)


def is_in_page_label(node: _Node | None, label: str = "") -> bool:
    """Say whether an element, or a label on it, is the number of a printed page.

    A class such as "pagebreak" is not enough, because it can also say that a
    chapter begins on a new page.
    """

    for marked in _ancestors(node):
        if _PRINTED_RE.search(" ".join(marked.classes())):
            words = ""
            for text in _texts(marked.children):
                words += unescape(text.raw)
                if len(words) > _LONGEST_PAGE_LABEL:
                    break
            return any(
                0 < len(value) <= _LONGEST_PAGE_LABEL
                and _PAGE_LABEL_RE.fullmatch(value) is not None
                for value in (words, label)
            )
    return False


def is_blank(raw: str) -> bool:
    """Say whether a reader would see nothing in this piece of a source."""

    return not unescape(raw).translate(_INVISIBLE).strip()


def is_foreign(node: _Node | None, source_language: str) -> bool:
    """Say whether an element stands in a passage marked as another language.

    The language of a whole book or chapter is often a leftover of the program
    that made the file, so the chosen source language decides there.
    """

    language = primary_language(source_language)
    while node is not None and language is not None:
        tag = node.attr("lang") or node.attr("xml:lang")
        if tag and SAFE_LANGUAGE_RE.fullmatch(tag) and not _holds_a_chapter(node):
            return primary_language(tag) not in {None, language}
        node = node.parent
    return False


def holds_foreign_text(node: _Node, source_language: str) -> bool:
    """Say whether an element has words that stay in another language.

    A label on it stays too. Translating one sets the language of its element.
    """

    return is_foreign(node, source_language) and any(
        not is_blank(text.raw)
        for texts in _adjoining_texts(node.children)
        for text in texts
    )


def _adjoining_texts(items: Iterable[_Item]) -> Iterator[list[_Text]]:
    """Put texts together that only an entity divides, since each is a node."""

    group: list[_Text] = []
    for item in items:
        if isinstance(item, _Text) and group and group[-1].end == item.start:
            group.append(item)
            continue
        if group:
            yield group
        group = [item] if isinstance(item, _Text) else []
        if isinstance(item, _Node):
            yield from _adjoining_texts(item.children)
    if group:
        yield group


def _needs_translation(pieces: Sequence[_Piece], html: str) -> bool:
    words = [
        unescape(html[piece.start : piece.end])
        for piece in pieces
        if (piece.disposition, piece.policy) == _WORDS
    ]
    if any(piece.policy == "equation" for piece in pieces):
        # A full stop or a number beside an equation goes with it.
        return any(character.isalpha() for text in words for character in text)
    return bool(words)


def _unit(run: _Run) -> _Unit:
    parent = run.parent
    role = _role(parent) if parent is not None else None
    if parent is not None and role is not None and run.fills_parent:
        locator = _node_locator(parent)
        return _Unit(
            f"{locator}:{parent.start}:{role}",
            role,
            locator,
            parent.start,
            parent.end or parent.start_tag_end,
        )
    last = run.content[-1]
    start, end = run.content[0].start, last.end
    if end is None:
        raise ValueError("An element of a parsed document has no end.")
    if role is None:
        role = "note_body" if _note_ancestor(parent) else _inherited_prose_role(parent)
    place = _node_locator(parent) if parent is not None else "document"
    locator = f"{place}/direct_prose()[{run.number}]"
    return _Unit(
        f"direct:{locator}:{start}", role or "direct_prose", locator, start, end
    )


def _slot(piece: _Piece, html: str, namespace: uuid.UUID) -> SourceSlot:
    raw = html[piece.start : piece.end]
    return SourceSlot(
        id=_slot_id(namespace, piece.locator, piece.start, piece.kind),
        locator=piece.locator,
        kind=piece.kind,
        disposition=piece.disposition,
        policy_code=piece.policy,
        raw_start=piece.start,
        raw_end=piece.end,
        projection_start=None,
        projection_end=None,
        source_value=raw,
        source_hash=sha256_text(raw),
    )


def _block(
    run: _Run,
    pieces: Sequence[_Piece],
    html: str,
    *,
    namespace: uuid.UUID,
    language: str,
    manifest_ends: Callable[[str], Sequence[int] | None],
) -> TranslationBlock:
    unit = _unit(run)
    identity = str(uuid.uuid5(namespace, f"block:{unit.identity}"))
    elements = list(_placed_elements(run.content))
    projection, slots = _build_projection(
        [
            *(
                _slot(piece, html, namespace)
                for piece in pieces
                if piece.disposition != _EXCLUDED
            ),
            *(
                _break_slot(namespace, element, html, narrow_span=True)
                for element in elements
                if element.tag == "br"
            ),
        ],
        html,
    )
    tokens = tuple(
        sorted(
            (
                token
                for element in elements
                if element.tag in _INLINE
                for token in _element_tokens(namespace, element, html)
            ),
            key=lambda token: (token.raw_start, token.raw_end, token.id),
        )
    )
    return TranslationBlock(
        id=identity,
        order=1,
        role=unit.role,
        locator=unit.locator,
        source_start=unit.start,
        source_end=unit.end,
        projection=projection,
        projection_hash=sha256_text(projection),
        slots=slots,
        protected_inline=tokens,
        wire=_wire(slots, tokens),
        anchors=_anchors(
            namespace,
            identity,
            projection,
            language,
            manifest_ends=manifest_ends(projection),
        ),
    )


def _unowned(piece: _Piece, html: str) -> CoverageEntry:
    """Account for text that stays in the document as it is."""

    disposition, policy = piece.disposition, piece.policy
    if (disposition, policy) == _SPACE:
        disposition, policy = "structural-only", "whitespace"
    elif (disposition, policy) == _WORDS:
        disposition, policy = _FIXED, "equation"
    return CoverageEntry(
        locator=piece.locator,
        kind=piece.kind,
        disposition=disposition,
        policy_code=policy,
        raw_start=piece.start,
        raw_end=piece.end,
        source_hash=sha256_text(html[piece.start : piece.end]),
    )


def _owned(slot: SourceSlot, block_id: str) -> CoverageEntry:
    return CoverageEntry(
        locator=slot.locator,
        kind=slot.kind,
        disposition=slot.disposition,
        policy_code=slot.policy_code,
        raw_start=slot.raw_start,
        raw_end=slot.raw_end,
        source_hash=slot.source_hash,
        block_id=block_id,
    )


def plan_text_units(
    roots: Sequence[_Item],
    html: str,
    *,
    namespace: uuid.UUID,
    language: str,
    manifest_ends: Callable[[str], Sequence[int] | None],
) -> tuple[list[TranslationBlock], list[CoverageEntry]]:
    """Return a block for each unit, and an account of all text in the source."""

    source = _Source(roots, html, language)
    blocks: list[TranslationBlock] = []
    coverage: list[CoverageEntry] = []
    for run in source.runs():
        pieces = list(source.pieces(run.content))
        unowned = list(source.pieces(run.edges))
        if _needs_translation(pieces, html):
            block = _block(
                run,
                pieces,
                html,
                namespace=namespace,
                language=language,
                manifest_ends=manifest_ends,
            )
            blocks.append(block)
            coverage.extend(_owned(slot, block.id) for slot in block.slots)
            unowned.extend(piece for piece in pieces if piece.disposition == _EXCLUDED)
        else:
            unowned.extend(pieces)
        coverage.extend(_unowned(piece, html) for piece in unowned)
    return blocks, coverage


__all__ = [
    "exclusion_reason",
    "goes_back_whole",
    "holds_foreign_text",
    "is_blank",
    "is_in_page_label",
    "plan_text_units",
]
