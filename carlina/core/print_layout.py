"""Make the print copy of a document fit its pages, and find out if it did.

MuPDF Story drops what it cannot place: a table row taller than a page, with all that
follows it, and whatever is wider than the page. It says nothing about it, but it can
measure, so tables are measured and changed before the pages are made.
"""

from __future__ import annotations

import copy
import re
import unicodedata
from collections import Counter
from collections.abc import Callable, Iterable

from bs4 import BeautifulSoup, Tag
from bs4.element import NavigableString

# Width and height that a piece of HTML takes on a page without end.
Measure = Callable[[str], tuple[float, float]]

_FONT_SIZES = (10, 8.5, 7)
# Longer words than this may not fit on a line of a page.
_LONG_WORD = re.compile(r"[^\s\u2e80-\uffff]{60,}")
_SENTENCE_END = re.compile(
    r"[.!?\u2026][\"')\]\u00bb\u2019\u201d]*\s+"
    r"|[\u3002\uff01\uff1f][\u300d\u300f\uff09\u201d]*"
)


def fit_tables(
    soup: BeautifulSoup, measure: Measure, *, width: float, height: float
) -> None:
    """Shrink tables that are too wide and split rows that are too tall."""

    for table in soup.find_all("table"):
        if table.find_parent("table") is not None:
            continue
        for part in _fit_width(table, measure, width):
            if measure(str(part))[1] > height:
                _split_rows(part, measure, height)


def _fit_width(table: Tag, measure: Measure, width: float) -> list[Tag]:
    """Shrink a table, divide its columns, or at last let its words break."""

    if measure(str(table))[0] <= width:
        return [table]
    original = copy.copy(table)
    for size in _FONT_SIZES:
        table["style"] = f"font-size: {size}pt"
        for cell in table.find_all(["td", "th"]):
            cell["style"] = "padding: 2pt"
        if measure(str(table))[0] <= width:
            return [table]
    halves = _divide_columns(original)
    if halves:
        table.replace_with(*halves)
        return [part for half in halves for part in _fit_width(half, measure, width)]
    for characters in (5, 1):
        _let_words_break(table, characters)
        if measure(str(table))[0] <= width:
            break
    return [table]


def _divide_columns(table: Tag) -> list[Tag]:
    """Make two tables of one. Both have the first column, which names the rows."""

    rows = _rows(table)
    counts = {len(_cells(row)) for row in rows}
    spans = any(
        _span(cell, name) > 1
        for row in rows
        for cell in _cells(row)
        for name in ("colspan", "rowspan")
    )
    if spans or len(counts) != 1 or (columns := counts.pop()) < 4:
        return []
    middle = (columns + 1) // 2
    first, second = copy.copy(table), copy.copy(table)
    for part, left_out in (
        (first, range(middle, columns)),
        (second, range(1, middle)),
    ):
        for row in _rows(part):
            cells = _cells(row)
            for index in left_out:
                cells[index].decompose()
    second.attrs.pop("id", None)
    for caption in second.find_all("caption"):
        caption.decompose()
    for element in second.find_all(id=True):
        if first.find(id=element["id"]) is not None:
            del element["id"]
    return [first, second]


def _let_words_break(table: Tag, characters: int) -> None:
    for node in _texts(table):
        text = str(node).replace("\u200b", "")
        node.replace_with(
            re.sub(r"\S+", lambda word: _breakable(word[0], characters), text)
        )


def let_long_words_break(soup: BeautifulSoup) -> None:
    """Allow a line to end inside addresses and other very long words."""

    for node in _texts(soup):
        text = _LONG_WORD.sub(lambda word: _breakable(word[0], 20), node)
        if text != node:
            node.replace_with(text)


def _breakable(word: str, characters: int) -> str:
    """Add places to break, but none between a letter and its accent."""

    parts = [""]
    for character in word:
        if len(parts[-1]) >= characters and not unicodedata.combining(character):
            parts.append("")
        parts[-1] += character
    return "\u200b".join(parts)


def _texts(element: Tag) -> list[NavigableString]:
    return [
        node for node in element.find_all(string=True) if type(node) is NavigableString
    ]


def _rows(table: Tag) -> list[Tag]:
    return [row for row in table.find_all("tr") if row.find_parent("table") is table]


def _cells(row: Tag) -> list[Tag]:
    return row.find_all(["td", "th"], recursive=False)


def _span(cell: Tag, name: str) -> int:
    value = str(cell.get(name) or "")
    return int(value) if value.isascii() and value.isdigit() and value != "0" else 1


def _shell(element: Tag) -> Tag:
    """Copy an element without its content, and without an id that is in use."""

    attributes = {key: value for key, value in element.attrs.items() if key != "id"}
    return Tag(name=element.name, attrs=attributes)


def _split_rows(table: Tag, measure: Measure, height: float) -> None:
    rows = _rows(table)
    # The longest cell of each column, because the columns get their width from them.
    columns = zip(*([str(cell) for cell in _cells(row)] for row in rows), strict=False)
    ruler = f"<tr>{''.join(max(column, key=len) for column in columns)}</tr>"

    def size(*content: object) -> float:
        frame = _shell(table)
        frame.append(BeautifulSoup("".join(map(str, content)), "html.parser"))
        return measure(str(frame))[1]

    alone = size(ruler)
    for row in rows:
        waiting = [row]
        while waiting:
            part = waiting.pop()
            if size(part, ruler) - alone <= height:
                continue
            rest = _split_row(part)
            if rest is not None:
                waiting += [rest, part]


def _add_style(element: Tag, rule: str) -> None:
    rules = [str(element["style"])] if element.get("style") else []
    element["style"] = "; ".join([*rules, rule])


def _split_row(row: Tag) -> Tag | None:
    """Move the second half of every cell into a new row after this one."""

    cells = [cell for cell in _cells(row) if _span(cell, "rowspan") == 1]
    texts = ["".join(_texts(cell)) for cell in cells]
    if max(map(len, texts), default=0) < 2:
        return None
    places = _middle_of_all(texts)
    rest = _shell(row)
    for cell, place in zip(cells, places, strict=True):
        other = _split_at(cell, place)
        _add_style(cell, "border-bottom: none")
        _add_style(other, "border-top: none")
        rest.append(other)
    _widen_spans(row)
    row.insert_after(rest)
    return rest


def _widen_spans(row: Tag) -> None:
    """Let the cells that reach over a row also reach over the new one."""

    above = [row, *row.find_previous_siblings("tr")]
    for distance, earlier in enumerate(above):
        for cell in _cells(earlier):
            span = _span(cell, "rowspan")
            if span > max(distance, 1):
                cell["rowspan"] = str(span + 1)


def _middle_of_all(texts: list[str]) -> list[int]:
    """Divide texts after the same sentence if they have as many, else near the middle."""

    ends = [[match.end() for match in _SENTENCE_END.finditer(text)] for text in texts]
    inner = [
        [end for end in found if end < len(text)]
        for found, text in zip(ends, texts, strict=True)
    ]
    if inner[0] and len({len(found) for found in inner}) == 1:
        return [found[len(found) // 2] for found in inner]
    return [
        _nearest(found or [m.end() for m in re.finditer(r"\s+", text)], len(text) // 2)
        for found, text in zip(inner, texts, strict=True)
    ]


def _nearest(places: Iterable[int], middle: int) -> int:
    return min(
        (place for place in places if middle / 2 <= place <= middle * 1.5),
        key=lambda place: abs(place - middle),
        default=middle,
    )


def _split_at(element: Tag, place: int) -> Tag:
    """Move what follows a place in the text into a copy, and return the copy."""

    rest = _shell(element)
    for node in _texts(element):
        if place > len(node):
            place -= len(node)
            continue
        moved: NavigableString | Tag = NavigableString(node[place:])
        first = NavigableString(node[:place])
        node.replace_with(first)
        current: NavigableString | Tag = first
        while (parent := current.parent) is not None:
            half = rest if parent is element else _shell(parent)
            half.append(moved)
            for sibling in list(current.next_siblings):
                half.append(sibling)
            if parent is element:
                break
            current, moved = parent, half
        break
    return rest


def _countable(text: str) -> Counter[str]:
    """Count letters and digits of the scripts that can be read back from a PDF."""

    return Counter(
        character
        for character in unicodedata.normalize("NFKC", text)
        if character.isalnum()
        and (
            character < "\u0600"
            or "\u1e00" <= character < "\u2000"
            or "\u2e80" <= character <= "\uffff"
        )
    )


def missing_characters(expected: str, printed: str) -> int:
    """Count the letters of a text that its PDF does not have."""

    missing = _countable(expected) - _countable(printed)
    return sum(missing.values())
