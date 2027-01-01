"""Keep what a page says when its content is not where it was asked for."""

from __future__ import annotations

from collections.abc import Callable, Iterator

from bs4 import BeautifulSoup, Tag
from bs4.element import NavigableString, PageElement, PreformattedString

from .page_seam import serialize_nodes

_ROOTS = ("main_content", "footnotes")
_HEADINGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6"})
_BLOCKS = _HEADINGS | {
    "article",
    "aside",
    "blockquote",
    "div",
    "dl",
    "figure",
    "hr",
    "img",
    "nav",
    "ol",
    "p",
    "pre",
    "section",
    "table",
    "ul",
}


def split_page_roots(soup: BeautifulSoup) -> tuple[str, str]:
    """Return the markup of the page text and of its notes, each part once.

    Blocks outside both roots belong to the page and are kept in place. Bare text
    there is a remark of the model about its answer and is not.
    """

    parts: dict[str, list[str]] = {name: [] for name in _ROOTS}

    def add_root(root: Tag) -> None:
        other = _ROOTS[1 - _ROOTS.index(root.name)]
        nested: list[Tag] = []
        while (inner := root.find(other)) is not None:
            nested.append(inner.extract())
        parts[root.name].append(root.decode_contents())
        for inner in nested:
            add_root(inner)

    def add_children(parent: Tag) -> None:
        for child in list(parent.contents):
            if not isinstance(child, Tag):
                continue
            if child.name in _ROOTS:
                add_root(child)
            elif child.find(_ROOTS) is not None:
                add_children(child)
            elif child.name in _BLOCKS and _has_content(child):
                parts["footnotes" if _is_note(child) else "main_content"].append(
                    child.decode()
                )

    if soup.find("main_content") is not None:
        add_children(soup)
    else:
        while (notes := soup.find("footnotes")) is not None:
            parts["footnotes"].append(notes.extract().decode_contents())
        parts["main_content"].append(
            serialize_nodes(list((soup.body or soup).contents))
        )
    return "".join(parts["main_content"]), "".join(parts["footnotes"])


def join_note_fragments(
    notes: BeautifulSoup,
    *,
    continues: Callable[[Tag, Tag], bool],
    merge: Callable[[Tag, Tag], None],
) -> None:
    """Give a note the rest of its text that the next page wrote as a paragraph."""

    previous: Tag | None = None
    for node in _significant(notes):
        if not isinstance(node, Tag):
            previous = None
        elif _is_note(node):
            previous = node
        elif previous is None or node.name != "p" or not continues(previous, node):
            previous = None
        else:
            if previous.name != "p":
                rest = notes.new_tag(previous.name)
                rest["class"] = node.get("class") or ""
                node.wrap(rest)
                node = rest
            merge(previous, node)


def arrange_notes(notes: BeautifulSoup) -> str:
    """Put the notes into lists, with headings and loose text between the lists.

    A heading that the next page of the same notes repeats is kept once.
    """

    arranged: list[Tag] = []
    heading = ""
    items: Tag | None = None
    loose: Tag | None = None
    for node in list(_flattened(notes)):
        if isinstance(node, Tag) and _is_note(node):
            loose = None
            if items is None:
                items = notes.new_tag("ol", attrs={"class": "endnotes-list"})
                arranged.append(items)
            items.append(node.extract())
        elif isinstance(node, Tag) and node.name in _BLOCKS:
            loose = None
            if node.name in _HEADINGS:
                text = " ".join(node.get_text().split())
                if text == heading:
                    continue
                heading = text
            if _has_content(node):
                items = None
                arranged.append(node.extract())
        elif loose is not None:
            loose.append(node.extract())
        elif not isinstance(node, NavigableString) or node.strip():
            items = None
            loose = notes.new_tag("p")
            loose.append(node.extract())
            arranged.append(loose)
    return "\n".join(part.decode() for part in arranged)


def _flattened(parent: Tag) -> Iterator[PageElement]:
    """Yield the content of the notes, opening anything that has notes inside."""

    for child in list(parent.contents):
        if isinstance(child, PreformattedString):
            continue
        if (
            isinstance(child, Tag)
            and not _is_note(child)
            and child.find(class_="footnote")
        ):
            yield from _flattened(child)
            continue
        yield child
        if isinstance(child, Tag):
            yield from child.find_all(class_="footnote")


def _significant(parent: Tag) -> list[PageElement]:
    return [
        child
        for child in parent.contents
        if isinstance(child, Tag)
        or (
            isinstance(child, NavigableString)
            and not isinstance(child, PreformattedString)
            and child.strip()
        )
    ]


def _is_note(tag: Tag) -> bool:
    return "footnote" in (tag.get("class") or ())


def _has_content(tag: Tag) -> bool:
    return bool(
        tag.get_text(strip=True)
        or tag.name in {"hr", "img"}
        or tag.find(["img", "table"]) is not None
    )
