"""Where links, line breaks and fixed texts may stand in a translation.

Grammar moves a link, a term or a piece of code to another part of the sentence.
Line breaks and the numbers of notes keep their order, and so do fixed texts that
touch each other. A fixed text stays in its link.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Hashable, Iterable
from typing import NamedTuple


class Inline(NamedTuple):
    """A step through the content: open, close, break, fixed or text."""

    role: str
    name: Hashable = None
    text: str = ""


class FixedPlaces:
    """The places in a source, to compare a translation with."""

    def __init__(self, source: Iterable[Inline]) -> None:
        items = tuple(source)
        self._groups = _groups(items)
        self._order = self._in_order(items)
        self._links = _links_around(items)

    def keeps_order(self, target: Iterable[Inline]) -> bool:
        return self._in_order(target) == self._order

    def keeps_links(self, target: Iterable[Inline]) -> bool:
        return _links_around(target) == self._links

    def _in_order(self, items: Iterable[Inline]) -> dict[int, list[Hashable]]:
        found: dict[int, list[Hashable]] = defaultdict(list)
        for role, name, _text in items:
            if role != "close" and (group := self._groups.get((role, name))):
                found[group].append((role, name))
        return dict(found)


def same_place(
    sources: Iterable[tuple[Hashable, ...]], links: tuple[Hashable, ...]
) -> int:
    """Choose the source of an element that has no reference of its own.

    Two plain <em> differ only in the links around them, so the first one within
    the same links is taken, or else the first.
    """

    return next((turn for turn, known in enumerate(sources) if known == links), 0)


def _groups(items: tuple[Inline, ...]) -> dict[tuple[str, Hashable], int]:
    """Number what keeps its order: 1 for breaks and notes, then runs of fixed text."""

    groups: dict[tuple[str, Hashable], int] = {}
    # The fixed text of each open link, or None if it holds other text as well.
    inside: dict[Hashable, str | None] = {}
    run = 2
    for role, name, text in items:
        if role == "open":
            inside[name] = ""
        elif role == "close":
            if is_note_mark(inside.pop(name, None) or ""):
                groups["open", name] = 1
        elif role == "break":
            groups[role, name] = 1
        elif role == "fixed":
            groups[role, name] = run
            inside = {
                link: None if before is None else before + text
                for link, before in inside.items()
            }
        elif role == "text":
            run += 1
            if text.strip():
                inside = dict.fromkeys(inside)
    return groups


_LONGEST_MARK = 40
# "12", "12a", "b", "*", "iv" or "note 3", but neither "utf8" nor "sort".
_NOTE_MARK = re.compile(
    r"[\W_]*(?:[^\W\d_]{2,}\.?\s+(?=\d))?"
    r"(?:[^\W\d_]|[^\W\d_]?\d+|\d+[^\W\d_]|\d[\d\W_]*"
    r"|(?:xc|xl|l?x{0,3})(?:ix|iv|v?i{0,3}))"
    r"[\W_]*",
    re.IGNORECASE,
)


def is_note_mark(text: str) -> bool:
    """Tell the number or sign of a note from the name of a function or a place."""

    text = text.strip()
    return 0 < len(text) <= _LONGEST_MARK and _NOTE_MARK.fullmatch(text) is not None


def _links_around(
    items: Iterable[Inline],
) -> dict[tuple[str, Hashable], tuple[Hashable, ...]]:
    links: list[Hashable] = []
    found: dict[tuple[str, Hashable], tuple[Hashable, ...]] = {}
    for role, name, _text in items:
        if role == "open":
            links.append(name)
        elif role == "close" and name in links:
            links.remove(name)
        elif role in {"break", "fixed"}:
            found[role, name] = tuple(links)
    return found


__all__ = ["FixedPlaces", "Inline", "is_note_mark", "same_place"]
