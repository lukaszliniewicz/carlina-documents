"""Fit a reworded sentence around its links, emphasis and fixed text.

An editor supplies plain words. The marks of the old sentence, such as a link,
an italic title or a note number, have to end up around the same words, wherever
those now stand. A mark whose place is not clear is refused, because nobody
would notice a link around the wrong words.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Hashable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from itertools import pairwise, takewhile

from carlina.core.language import is_unspaced_character

from .block_contract import BlockContractError
from .target_contract import TargetTextPart

Opcodes = Sequence[tuple[str, int, int, int, int]]
Differ = Callable[[Sequence[Hashable], Sequence[Hashable]], Opcodes]
type _Place = tuple[int, int]

_WORD = re.compile(r"\s+|\w+|.", re.DOTALL)
_CONTEXT = 200


@dataclass(frozen=True, slots=True)
class MarkedPart:
    """A candidate part with the text it shows and the kind of mark it is."""

    part: TargetTextPart
    text: str
    role: str  # text, literal, open, close or single


@dataclass(frozen=True, slots=True)
class _Unit:
    """What has to find its place: a wrapper, a fixed text or a single mark."""

    parts: tuple[MarkedPart, ...]
    start: int
    end: int

    @property
    def is_literal(self) -> bool:
        return self.parts[0].role == "literal"


def place_sentence(
    parts: Sequence[MarkedPart], start: int, end: int, wording: str, diff: Differ
) -> tuple[TargetTextPart, ...]:
    """Replace the text from ``start`` to ``end`` and keep every mark with it."""

    split = _split_at(_split_at(list(parts), start), end)
    first, last = _selection(split, start, end)
    placed = _place(split[first:last], wording, diff)
    return _join_text([*split[:first], *placed, *split[last:]])


def _split_at(parts: list[MarkedPart], offset: int) -> list[MarkedPart]:
    cursor = 0
    for index, item in enumerate(parts):
        local = offset - cursor
        if 0 < local < len(item.text):
            if item.role != "text":
                raise BlockContractError("sentence-edit-protected-text")
            halves = (item.text[:local], item.text[local:])
            parts[index : index + 1] = [_text(half) for half in halves]
            break
        cursor += len(item.text)
    return parts


def _selection(parts: list[MarkedPart], start: int, end: int) -> tuple[int, int]:
    """Return the parts of the sentence, with the marks that begin or end in it."""

    inside: list[int] = []
    cursor = 0
    for index, item in enumerate(parts):
        if item.text and start <= cursor < end:
            inside.append(index)
        cursor += len(item.text)
    first, last = inside[0], inside[-1] + 1
    closes = _pairs(parts)
    opens = {close: opened for opened, close in closes.items()}
    while first and first <= closes.get(first - 1, -1) < last:
        first -= 1
    while last < len(parts) and first <= opens.get(last, -1) < last:
        last += 1
    return first, last


def _pairs(parts: Sequence[MarkedPart]) -> dict[int, int]:
    pairs: dict[int, int] = {}
    opened: list[int] = []
    for index, item in enumerate(parts):
        if item.role == "open":
            opened.append(index)
        elif item.role == "close" and opened:
            pairs[opened.pop()] = index
    return pairs


def _place(parts: Sequence[MarkedPart], wording: str, diff: Differ) -> list[MarkedPart]:
    old = "".join(item.text for item in parts)
    if old == wording:
        return list(parts)
    units = _units(parts)
    places = _unchanged_places(
        units, _literal_places(parts, old, wording), old, wording
    )
    _edited_places(units, places, old, wording, diff)
    result: list[MarkedPart] = []
    cursor = 0
    for unit, place in zip(units, places, strict=True):
        assert place is not None
        start, end = place
        result.append(_text(wording[cursor:start]))
        if end > start and unit.parts[0].role == "open":
            result.append(unit.parts[0])
            result.extend(_place(unit.parts[1:-1], wording[start:end], diff))
            result.append(unit.parts[-1])
        else:
            result.extend(unit.parts)
        cursor = end
    result.append(_text(wording[cursor:]))
    return result


def _units(parts: Sequence[MarkedPart]) -> list[_Unit]:
    units: list[_Unit] = []
    pairs = _pairs(parts)
    index = cursor = 0
    while index < len(parts):
        item = parts[index]
        last = pairs.get(index, index) + 1
        members = tuple(parts[index:last])
        end = cursor + sum(len(member.text) for member in members)
        if item.role != "text":
            units.append(_Unit(members, cursor, end))
        index, cursor = last, end
    return units


def _literal_places(
    parts: Sequence[MarkedPart], old: str, wording: str
) -> dict[_Place, _Place]:
    """Find the fixed texts first, also those inside a mark.

    A link around the same words could otherwise take the place of one.
    """

    places: dict[_Place, _Place] = {}
    offset = cursor = 0
    for item in parts:
        unit = _Unit((item,), offset, offset + len(item.text))
        offset = unit.end
        if item.role != "literal" or not item.text:
            continue
        try:
            place = _find(unit, old, wording, cursor, {})
        except BlockContractError:
            # The marks before it may tell which of the places it is.
            continue
        if place is None:
            raise BlockContractError("sentence-edit-protected-text")
        places[unit.start, unit.end] = place
        cursor = place[1]
    return places


def _unchanged_places(
    units: list[_Unit], literals: dict[_Place, _Place], old: str, wording: str
) -> list[_Place | None]:
    """Find the units whose own text is still in the sentence."""

    places: list[_Place | None] = []
    cursor = 0
    for unit in units:
        place = None
        if unit.end > unit.start:
            place = literals.get((unit.start, unit.end)) if unit.is_literal else None
            place = place or _find(unit, old, wording, cursor, literals)
            if place is not None:
                cursor = place[1]
            elif unit.is_literal:
                raise BlockContractError("sentence-edit-protected-text")
        places.append(place)
    return places


def _leaves_literals(
    unit: _Unit, place: _Place, literals: Mapping[_Place, _Place]
) -> bool:
    """Say whether the fixed texts stay inside, before or after the unit."""

    return all(
        place[0] <= new_start and new_end <= place[1]
        if unit.start <= start and end <= unit.end
        else (new_end <= place[0] if end <= unit.start else place[1] <= new_start)
        for (start, end), (new_start, new_end) in literals.items()
    )


def _find(
    unit: _Unit,
    old: str,
    wording: str,
    cursor: int,
    literals: Mapping[_Place, _Place],
) -> _Place | None:
    text = old[unit.start : unit.end]
    for flags in (0,) if unit.is_literal else (0, re.IGNORECASE):
        occurs = re.compile(f"(?=({re.escape(text)}))", flags)
        found = [
            place
            for match in occurs.finditer(wording, cursor)
            if _stands_alone(unit, old, wording, place := match.span(1), literals)
            and _leaves_literals(unit, place, literals)
        ]
        if not found:
            continue
        # The same words occur twice: the text around them tells which.
        shared = [_shared_context(unit, old, wording, place) for place in found]
        best = max(shared)
        if shared.count(best) > 1:
            raise BlockContractError("sentence-edit-ambiguous")
        place = found[shared.index(best)]
        elsewhere = max(
            (
                _shared_context(_Unit(unit.parts, *match.span(1)), old, wording, place)
                for match in occurs.finditer(old)
                if match.start() != unit.start
            ),
            default=-1,
        )
        # These words may be the other ones, and the marked ones were reworded.
        # Fixed text was not, so it has to be somewhere.
        if best > elsewhere or (unit.is_literal and best == elsewhere):
            return place
    return None


def _stands_alone(
    unit: _Unit,
    old: str,
    wording: str,
    place: _Place,
    literals: Mapping[_Place, _Place],
) -> bool:
    """Say whether the text is a word here, and not a piece of another one."""

    start, end = place
    before, after = wording[max(start - 1, 0) : start], wording[end : end + 1]
    # The number of a note or the 2 in "m2" stands alone at the end of a word.
    mixed = not unit.is_literal and not wording[start:end].strip().isdigit()
    return (
        before == old[max(unit.start - 1, 0) : unit.start]
        or any(start == place_end for _, place_end in literals.values())
        or not _one_word(before, wording[start], mixed=mixed)
    ) and (
        after == old[unit.end : unit.end + 1]
        or any(end == place_start for place_start, _ in literals.values())
        or not _one_word(wording[end - 1], after, mixed=mixed)
    )


def _one_word(left: str, right: str, *, mixed: bool) -> bool:
    """Say whether two characters belong together, as also in "Book2" if mixed."""

    if not left or not right:
        return False
    if is_unspaced_character(left) or is_unspaced_character(right):
        return False
    kinds = {unicodedata.category(character)[0] for character in (left, right)}
    if mixed:
        return kinds <= {"L", "M", "N"}
    return kinds <= {"L", "M"} or kinds == {"N"}


def _shared_context(unit: _Unit, old: str, wording: str, place: _Place) -> int:
    before = zip(
        reversed(old[max(unit.start - _CONTEXT, 0) : unit.start]),
        reversed(wording[: place[0]]),
        strict=False,
    )
    after = zip(old[unit.end : unit.end + _CONTEXT], wording[place[1] :], strict=False)
    return _agreement(before) + _agreement(after)


def _agreement(pairs: zip[tuple[str, str]]) -> int:
    """Count the letters and digits that agree; a space says nothing."""

    return sum(
        left.isalnum() for left, _ in takewhile(lambda pair: pair[0] == pair[1], pairs)
    )


def _edited_places(
    units: list[_Unit],
    places: list[_Place | None],
    old: str,
    wording: str,
    diff: Differ,
) -> None:
    """Place the remaining units by the words that stayed on both sides."""

    index = 0
    while index < len(units):
        if places[index] is not None:
            index += 1
            continue
        last = index
        while last < len(units) and places[last] is None:
            last += 1
        previous = places[index - 1] if index else None
        following = places[last] if last < len(units) else None
        old_start = units[index - 1].end if previous else 0
        old_end = units[last].start if following else len(old)
        new_start = previous[1] if previous else 0
        new_end = following[0] if following else len(wording)
        group = units[index:last]
        edges = {edge - old_start for unit in group for edge in (unit.start, unit.end)}
        moved = _Edges(
            old[old_start:old_end],
            wording[new_start:new_end],
            edges,
            (previous is not None, following is not None),
            diff,
        )
        cursor = 0
        for offset, unit in enumerate(group):
            start, end = moved.place(unit.start - old_start, unit.end - old_start)
            if start < cursor:
                raise BlockContractError("sentence-edit-formatting")
            places[index + offset] = (new_start + start, new_start + end)
            cursor = end
        index = last


class _Edges:
    """Where the edges of a mark go when the words around it are compared."""

    def __init__(
        self,
        old: str,
        new: str,
        edges: set[int],
        placed_beside: tuple[bool, bool],
        diff: Differ,
    ) -> None:
        self._old, self._new, self._diff = old, new, diff
        self._words, self._old_offsets = _words(old, edges)
        new_words, self._new_offsets = _words(new, set())
        self._equal = [
            code[1:] for code in diff(self._words, new_words) if code[0] == "equal"
        ]
        self._sizes = (len(self._words), len(new_words))
        self._placed_beside = placed_beside

    def place(self, start: int, end: int) -> tuple[int, int]:
        """Return the new edges of a mark that stood between the old ones."""

        if start == end:
            place = self._between_kept_characters(start)
            return place, place
        first, last = self._old_offsets.index(start), self._old_offsets.index(end)
        before = self._kept(reversed(range(first)), self._placed_beside[0])
        after = self._kept(range(last, self._sizes[0]), self._placed_beside[1])
        new_start = self._moved(first, prefer_end=True)
        new_end = self._moved(last, prefer_end=False)
        # One neighbour that stayed is enough, unless nothing else is there.
        if (
            not (before or after or before is after is None)
            or not self._new[new_start:new_end].strip()
        ):
            raise BlockContractError("sentence-edit-formatting")
        return new_start, new_end

    def _kept(self, indexes: Iterable[int], placed: bool) -> bool | None:
        """Say whether the nearest word stayed, or None if there is none."""

        for index in indexes:
            if any(character.isalnum() for character in self._words[index]):
                return any(
                    start <= index < end for start, end, _new, _new_end in self._equal
                )
        return True if placed else None

    def _between_kept_characters(self, offset: int) -> int:
        """Place a mark without text, such as a line break, between characters."""

        if offset == 0:
            return 0
        if offset == len(self._old):
            return len(self._new)
        for code, start, end, new_start, _new_end in self._diff(self._old, self._new):
            if code == "equal" and start < offset < end:
                return new_start + offset - start
        raise BlockContractError("sentence-edit-formatting")

    def _moved(self, word: int, *, prefer_end: bool) -> int:
        candidates: list[tuple[bool, int]] = []
        for old_start, old_end, new_start, new_end in self._equal:
            if old_start < word < old_end:
                return self._new_offsets[new_start + word - old_start]
            if word == old_end:
                candidates.append((prefer_end, new_end))
            elif word == old_start:
                candidates.append((not prefer_end, new_start))
        if not candidates and word in {0, self._sizes[0]}:
            candidates.append((True, 0 if word == 0 else self._sizes[1]))
        if not candidates:
            raise BlockContractError("sentence-edit-formatting")
        return self._new_offsets[max(candidates)[1]]


def _words(text: str, edges: set[int]) -> tuple[list[str], list[int]]:
    """Split text into words, and also at the given edges."""

    offsets = {0, len(text), *edges}
    for match in _WORD.finditer(text):
        offsets.add(match.start())
        offsets.update(
            index
            for index in range(match.start(), match.end())
            if is_unspaced_character(text[index])
            or (index and is_unspaced_character(text[index - 1]))
        )
    ordered = sorted(offsets)
    return [text[start:end] for start, end in pairwise(ordered)], ordered


def _text(value: str) -> MarkedPart:
    return MarkedPart(TargetTextPart(kind="text", text=value), value, "text")


def _join_text(parts: Sequence[MarkedPart]) -> tuple[TargetTextPart, ...]:
    joined: list[TargetTextPart] = []
    for item in parts:
        if item.role == "text" and not item.text:
            continue
        previous = joined[-1] if joined else None
        if item.role == "text" and previous is not None and previous.kind == "text":
            joined[-1] = TargetTextPart(
                kind="text", text=(previous.text or "") + item.text
            )
        else:
            joined.append(item.part)
    return tuple(joined)
