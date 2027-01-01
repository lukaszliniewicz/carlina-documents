"""Assemble continued HTML tables while retaining physical page markers."""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from itertools import takewhile

from bs4 import BeautifulSoup, Tag

from .assembly_report import record_repeated, record_table_row

_BLOCK_TAGS = frozenset(
    {
        "blockquote",
        "div",
        "dl",
        "figure",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "ol",
        "p",
        "pre",
        "table",
        "ul",
    }
)

_GROUPS = ["thead", "tbody", "tfoot"]
# "Table 3 (continued)" repeats the caption "Table 3. Members by year".
_CONTINUATION_NOTE = re.compile(
    r"[\s.,;:(\[\u2013\u2014-]*"
    r"(?:continued|continuation|cont(?:['\u2019]?d)?|ci\u0105g dalszy|c\. ?d|cd"
    r"|doko\u0144czenie|fortsetzung|forts|suite|continuaci\u00f3n|continua\u00e7\u00e3o"
    r"|segue|continua|\u7d9a\u304d|\u3064\u3065\u304d|\u7eed|\u7e8c)"
    r"[\s.)\]]*\Z",
    re.IGNORECASE,
)


def _place_page_markers(
    first: Tag, rows: Sequence[Tag], markers: Sequence[Tag]
) -> None:
    """Put discarded markers before incoming text or after the preceding data."""
    incoming_cell = next(
        (
            cells[0]
            for row in rows
            if (cells := row.find_all(["td", "th"], recursive=False))
        ),
        None,
    )
    if incoming_cell is not None:
        for marker in reversed(markers):
            incoming_cell.insert(0, marker.extract())
        return

    target_cell = next(
        (
            cell
            for cell in reversed(first.find_all(["td", "th"]))
            if cell.find_parent("table") is first
        ),
        None,
    )
    destination = (
        target_cell
        if target_cell is not None
        else first.find("caption", recursive=False)
    )
    for marker in markers:
        if isinstance(destination, Tag):
            destination.append(marker.extract())
        else:
            first.insert_before(marker.extract())


def merge_continued_table(
    first: Tag,
    second: Tag,
    *,
    row_continues: Callable[[Tag, Tag], bool],
    merge_row: Callable[[Tag, Tag], None],
) -> None:
    """Merge one continued table into its predecessor without losing content.

    Only a header or caption that says the same as the first one is dropped.
    Any other stays as rows in front of the rows it belongs to, and every row
    group and foot keeps its place.
    """

    markers = list(second.find_all("span", class_="pagebreak"))
    header, bodies, foot = _incoming_rows(first, second)

    target = _last_body(first)
    last_row = _rows(target)[-1:]
    split_row = next((rows[0] for rows in bodies[:1] if rows), None)
    if split_row is not None and not (
        last_row
        and not _page_begins_after(last_row[0], first)
        and row_continues(last_row[0], split_row)
    ):
        split_row = None

    following = [*(row for rows in bodies for row in rows), *foot]
    joined = False
    if split_row is not None:
        # Its text comes first now, in front of a header that stays.
        markers = _markers_outside(markers, following)
        _place_page_markers(first, [split_row], markers)
        joined = merge_split_row(
            last_row[0], split_row, cell_continues=row_continues, join_cells=merge_row
        )
    if joined:
        bodies[0].pop(0)
    else:
        if split_row is None:
            markers = _markers_outside(markers, [*header, *following])
        _place_page_markers(first, [*header, *following], markers)

    _append_rows(first, target, header, bodies, foot)
    second.decompose()


def _markers_outside(markers: Sequence[Tag], rows: Sequence[Tag]) -> list[Tag]:
    kept = {id(row) for row in rows}
    return [
        marker
        for marker in markers
        if not any(id(ancestor) in kept for ancestor in marker.parents)
    ]


def _incoming_rows(
    first: Tag, second: Tag
) -> tuple[list[Tag], list[list[Tag]], list[Tag]]:
    """Return the header rows, row groups and foot rows that ``second`` adds."""

    known = _header_keys(first)
    header: list[Tag] = []
    for head in second.find_all("thead", recursive=False):
        for row in _rows(head):
            if _repeats_header(row, known):
                record_repeated(row)
            else:
                header.append(row)
    bodies: list[list[Tag]] = []
    foot: list[Tag] = []
    loose = False
    for child in second.find_all(["tbody", "tfoot", "tr"], recursive=False):
        if child.name == "tfoot":
            foot.extend(_rows(child))
        elif child.name == "tbody":
            bodies.append(_rows(child))
        elif loose:
            bodies[-1].append(child)
        else:
            bodies.append([child])
        loose = child.name == "tr"
    if bodies:
        while (
            bodies[0]
            and _is_header(bodies[0][0])
            and _repeats_header(bodies[0][0], known)
        ):
            record_repeated(bodies[0].pop(0))

    caption = second.find("caption", recursive=False)
    if caption is not None:
        if _repeats_caption(caption, first.find("caption", recursive=False)):
            record_repeated(caption)
        else:
            header.insert(0, _caption_row(first, second, caption))
    return header, bodies, foot


def _append_rows(
    first: Tag, target: Tag, header: list[Tag], bodies: list[list[Tag]], foot: list[Tag]
) -> None:
    bodies = [rows for rows in bodies if rows]
    if header and not _has_rows(first):
        for group in first.find_all(_GROUPS, recursive=False):
            if group.find(True) is None:
                group.decompose()
        _append_group(first, "thead", header)
        header = []
    first_foot = first.find("tfoot", recursive=False)
    if first_foot is not None and (header or bodies):
        # A foot closes the table, so one from an earlier page becomes a group.
        first_foot.name = "tbody"
        first.append(first_foot.extract())
        first_foot = None
    elif bodies and not header and _rows(target):
        for row in bodies.pop(0):
            target.append(row)
    if header:
        bodies = [[*header, *(bodies[0] if bodies else [])], *bodies[1:]]
    for rows in bodies:
        _append_group(first, "tbody", rows)
    if foot and first_foot is not None:
        for row in foot:
            first_foot.append(row)
    elif foot:
        _append_group(first, "tfoot", foot)


def _append_group(table: Tag, name: str, rows: list[Tag]) -> None:
    """Add a row group; loose rows get one too, as HTML does not mix the two."""

    loose = table.find_all("tr", recursive=False)
    if loose and name == "tbody":
        wrapper = _new_tag(table, "tbody")
        loose[0].insert_before(wrapper)
        for row in loose:
            wrapper.append(row)
    group = _new_tag(table, name)
    table.append(group)
    for row in rows:
        group.append(row)


def _page_begins_after(row: Tag, table: Tag) -> bool:
    """Say whether a later page already has a foot below the last row.

    Joining the next page to that row would put the pages out of order.
    """

    following = list(row.find_next_siblings())
    if row.parent is not None and row.parent is not table:
        following.extend(row.parent.find_next_siblings())
    return any(part.find("span", class_="pagebreak") for part in following)


def _last_body(table: Tag) -> Tag:
    bodies = table.find_all("tbody", recursive=False)
    filled = [body for body in bodies if _rows(body)]
    return (filled or bodies or [table])[-1]


def _has_rows(table: Tag) -> bool:
    groups = table.find_all(_GROUPS, recursive=False)
    return any(_rows(group) for group in (table, *groups))


def _rows(group: Tag) -> list[Tag]:
    return list(group.find_all("tr", recursive=False))


def _is_header(row: Tag) -> bool:
    cells = _direct_cells(row)
    return bool(cells) and all(cell.name == "th" for cell in cells)


def _row_key(row: Tag) -> tuple[str, ...]:
    return tuple(_plain_text(cell) for cell in _direct_cells(row))


def _header_keys(table: Tag) -> set[tuple[str, ...]]:
    """Return the text of every header row, also where nothing marks a header."""

    keys = {
        _row_key(row)
        for head in table.find_all("thead", recursive=False)
        for row in _rows(head)
    }
    for group in (table, *table.find_all("tbody", recursive=False)):
        keys.update(_row_key(row) for row in takewhile(_is_header, _rows(group)))
    return keys


def _repeats_header(row: Tag, known: set[tuple[str, ...]]) -> bool:
    return _row_key(row) in known and row.find("img") is None


def _repeats_caption(caption: Tag, first: Tag | None) -> bool:
    text = _CONTINUATION_NOTE.sub("", _plain_text(caption))
    if first is None or not text:
        return not text
    printed = _plain_text(first)
    return printed.startswith(text) and not printed[len(text) :][:1].isalnum()


def _caption_row(first: Tag, second: Tag, caption: Tag) -> Tag:
    """Turn a caption of its own into a row, because a table has one caption."""

    columns = max(
        (
            sum(_span(cell) for cell in _direct_cells(row))
            for table in (first, second)
            for row in table.find_all("tr")
            if row.find_parent("table") is table
        ),
        default=1,
    )
    row, cell = _new_tag(first, "tr"), _new_tag(first, "th")
    if columns > 1:
        cell["colspan"] = str(columns)
    for child in list(caption.contents):
        cell.append(child)
    row.append(cell)
    return row


def _plain_text(tag: Tag) -> str:
    return " ".join(tag.get_text().split())


def _direct_cells(row: Tag) -> list[Tag]:
    return list(row.find_all(["td", "th"], recursive=False))


def _span(cell: Tag) -> int:
    value = str(cell.get("colspan") or "1").strip()
    return int(value) if value.isdigit() and int(value) > 0 else 1


def _has_content(cell: Tag) -> bool:
    if cell.find(["img", "figure", "table"]) is not None:
        return True
    return any(
        str(text).strip()
        for text in cell.find_all(string=True)
        if not any(
            "pagebreak" in (parent.get("class") or ()) for parent in text.parents
        )
    )


def _block_children(cell: Tag) -> list[Tag]:
    children = [child for child in cell.contents if isinstance(child, Tag)]
    if children and all(child.name in _BLOCK_TAGS for child in children):
        return children
    return []


def _join_continued_cell(
    previous: Tag,
    incoming: Tag,
    join_cells: Callable[[Tag, Tag], None],
) -> None:
    """Join text cut mid-passage, keeping block boundaries inside the cells."""

    previous_blocks = _block_children(previous)
    incoming_blocks = _block_children(incoming)
    if previous_blocks and incoming_blocks:
        last, first = previous_blocks[-1], incoming_blocks[0]
        if last.name == first.name and last.name not in {"table", "figure"}:
            join_cells(last, first)
            if first.parent is incoming:
                first.extract()
        for child in list(incoming.contents):
            previous.append(child)
        incoming.decompose()
        return
    if previous_blocks or incoming_blocks:
        _append_cell_block(previous, incoming)
        return
    join_cells(previous, incoming)


def _append_cell_block(previous: Tag, incoming: Tag) -> None:
    """Add new content to the same column without joining it to earlier text."""

    if not _block_children(previous) and _has_content(previous):
        wrapper = _new_tag(previous, "p")
        for child in list(previous.contents):
            wrapper.append(child.extract())
        previous.append(wrapper)
    if _block_children(incoming):
        for child in list(incoming.contents):
            previous.append(child.extract())
    else:
        wrapper = _new_tag(previous, "p")
        for child in list(incoming.contents):
            wrapper.append(child.extract())
        previous.append(wrapper)
    incoming.decompose()


def _new_tag(tag: Tag, name: str) -> Tag:
    root = tag
    while root.parent is not None:
        root = root.parent
    if not isinstance(root, BeautifulSoup):
        raise TypeError("table-cell-without-document")
    return root.new_tag(name)


def merge_split_row(
    previous: Tag,
    incoming: Tag,
    *,
    cell_continues: Callable[[Tag, Tag], bool],
    join_cells: Callable[[Tag, Tag], None],
) -> bool:
    """Merge a row split across a page boundary column by column.

    Each incoming cell belongs to the column it occupies: a cell marked as
    continuing joins the text of the same column, other non-empty cells add
    new content to that column, and empty cells only hold the column open.
    A lone incoming cell keeps the historical contract and continues the last
    column. Any other shape is ambiguous: the incoming row stays separate and
    the boundary is reported for review. Returns whether the row was consumed.
    """

    previous_cells = _direct_cells(previous)
    incoming_cells = _direct_cells(incoming)
    if not incoming_cells:
        incoming.decompose()
        return True
    if not previous_cells:
        record_table_row("ambiguous")
        return False

    if len(incoming_cells) == 1 and len(previous_cells) > 1:
        cell = incoming_cells[0]
        if not cell_continues(previous_cells[-1], cell):
            record_table_row("ambiguous")
            return False
        _join_continued_cell(previous_cells[-1], cell, join_cells)
        incoming.decompose()
        record_table_row("single_cell")
        return True

    if [_span(cell) for cell in previous_cells] != [
        _span(cell) for cell in incoming_cells
    ]:
        record_table_row("ambiguous")
        return False

    for previous_cell, incoming_cell in zip(
        previous_cells, incoming_cells, strict=True
    ):
        if not _has_content(incoming_cell):
            for marker in incoming_cell.find_all("span", class_="pagebreak"):
                previous_cell.append(marker.extract())
            incoming_cell.decompose()
        elif cell_continues(previous_cell, incoming_cell):
            _join_continued_cell(previous_cell, incoming_cell, join_cells)
        elif _has_content(previous_cell):
            _append_cell_block(previous_cell, incoming_cell)
        else:
            for child in list(incoming_cell.contents):
                previous_cell.append(child.extract())
            incoming_cell.decompose()
    incoming.decompose()
    record_table_row("column_aligned")
    return True
