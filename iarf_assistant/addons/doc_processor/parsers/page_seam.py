"""Join the text of one block that a page break cut in two.

The nodes of the second half are moved into the first. They are never written
out and parsed again, because text such as ``a<b`` would come back as a tag.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Callable, Iterator

from bs4 import BeautifulSoup, Tag
from bs4.element import NavigableString, PageElement, PreformattedString

from carlina.core.language import is_unspaced_character, join_separator

from .assembly_report import record_join

_BLOCK_TAGS = frozenset(
    {
        "article",
        "blockquote",
        "dd",
        "div",
        "dl",
        "dt",
        "figure",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "li",
        "ol",
        "p",
        "pre",
        "section",
        "table",
        "ul",
    }
)
_HYPHENS = "-\u2010"
_SOFT_HYPHEN = "\u00ad"
_SCOPE_ATTRIBUTES = ("lang", "xml:lang", "dir")


def serialize_nodes(nodes: list[PageElement]) -> str:
    """Write nodes as markup, with text escaped and comments left as comments."""

    return "".join(
        node.decode() if isinstance(node, Tag) else node.output_ready("minimal")
        for node in nodes
        if isinstance(node, (Tag, NavigableString))
    )


def join_text(
    first: Tag,
    second: Tag,
    *,
    join_lists: Callable[[Tag, Tag], bool] | None = None,
) -> None:
    """Continue the text of ``first`` with the content of ``second``.

    ``join_lists`` may first join a list that was split inside both blocks. What
    is left of the second block then follows that list.
    """

    before, after = first.get_text(), second.get_text()
    if join_lists is not None and join_lists(first, second):
        separator = ""
    elif first.name == "pre":
        separator = "" if before.endswith("\n") or after.startswith("\n") else "\n"
    else:
        separator = _close_seam(first, second, before.rstrip(), after.lstrip())
    moved = _second_half(first, second)
    if separator:
        first.append(NavigableString(separator))
    for node in moved:
        first.append(node)
    first.smooth()
    second.decompose()


def join_container(
    first: Tag,
    second: Tag,
    *,
    continues: Callable[[Tag, Tag], bool],
    merge: Callable[[Tag, Tag], None],
) -> None:
    """Continue a note, quotation or section with the content of ``second``.

    Text directly inside the container continues under the container's own mark.
    A paragraph that was split carries its own mark.
    """

    last = _facing_child(first, trailing=True)
    lead = _facing_child(second, trailing=False)
    if (
        isinstance(last, Tag)
        and isinstance(lead, Tag)
        and last.name == lead.name
        and continues(last, lead)
    ):
        merge(last, lead)
        lead.extract()
    elif last is not None and lead is not None:
        target = first if _is_inline(last) else last
        if _is_inline(lead) and (target is first or _is_paragraph(target)):
            join_text(_as_tag(target), _leading_text(second))
        elif target is first and _is_paragraph(lead):
            join_text(first, _as_tag(lead))
    for child in list(second.contents):
        first.append(child)
    second.decompose()


def _close_seam(first: Tag, second: Tag, before: str, after: str) -> str:
    """Trim both edges, drop a hyphen that split a word, return the separator."""

    left = _edge_text(first, trailing=True)
    if left is not None:
        left = _replace(left, left.rstrip())
    right = _edge_text(second, trailing=False)
    if right is not None:
        _replace(right, right.lstrip())

    stem = before.rstrip(_HYPHENS + _SOFT_HYPHEN)
    hyphens = before[len(stem) :]
    if hyphens and after:
        splits_word = hyphens == _SOFT_HYPHEN or (
            len(hyphens) == 1 and _can_split_word(stem[-1:], after[0])
        )
        if splits_word and left is not None:
            _replace(left, left[:-1])
            record_join("dehyphenated")
            return ""
        if stem and not stem[-1].isspace():
            record_join("punctuation")
            return ""
    separator = join_separator(before, after)
    if separator:
        record_join("space")
    elif is_unspaced_character(before[-1:]) or is_unspaced_character(after[:1]):
        record_join("unspaced")
    else:
        record_join("punctuation")
    return separator


def _can_split_word(left: str, right: str) -> bool:
    """Say whether a hyphen between two characters can be a mere line break.

    A digit or a capital after it shows that it was printed for its own sake.
    Hebrew, Arabic and scripts without spaces do not split words with a hyphen.
    """

    return (
        unicodedata.category(left or " ")[0] in "LM"
        and unicodedata.category(right) in {"Ll", "Lm", "Lo"}
        and unicodedata.bidirectional(right) not in {"R", "AL"}
        and not is_unspaced_character(right)
    )


def _edge_text(tag: Tag, *, trailing: bool) -> NavigableString | None:
    """Return the text at one edge and drop blank text outside it.

    Page markers and empty anchors are passed over. There is no such text when
    an image, a line break or a nested block stands at the edge.
    """

    for node in list(_leaves(tag, trailing=trailing)):
        if isinstance(node, Tag):
            return None
        if isinstance(node, PreformattedString):
            continue
        if any(
            parent is not tag and parent.name in _BLOCK_TAGS
            for parent in _parents_within(node, tag)
        ):
            return None
        if node.strip():
            return node
        node.extract()
    return None


def _leaves(tag: Tag, *, trailing: bool) -> Iterator[Tag | NavigableString]:
    for child in reversed(tag.contents) if trailing else iter(tag.contents):
        if isinstance(child, NavigableString):
            yield child
        elif isinstance(child, Tag):
            if child.can_be_empty_element:
                yield child
            else:
                yield from _leaves(child, trailing=trailing)


def _parents_within(node: NavigableString, root: Tag) -> Iterator[Tag]:
    parent = node.parent
    while parent is not None and parent is not root:
        yield parent
        parent = parent.parent


def _replace(node: NavigableString, text: str) -> NavigableString:
    if text == node:
        return node
    replacement = NavigableString(text)
    node.replace_with(replacement)
    return replacement


def _second_half(first: Tag, second: Tag) -> list[PageElement]:
    """Return the nodes to move, still carrying their language and their anchor."""

    moved = list(second.contents)
    root = _document(first)
    if root is None:
        return moved
    attributes = {
        name: str(second[name])
        for name in _SCOPE_ATTRIBUTES
        if second.get(name) and str(second[name]) != _inherited(first, name)
    }
    if not all(_is_inline(node) for node in moved):
        attributes = {}
    identifier = str(second.get("id") or "")
    if identifier and root.find(id=identifier) is None:
        attributes["id"] = identifier
    if not attributes:
        return moved
    carrier = root.new_tag("span", attrs=attributes)
    if attributes.keys() == {"id"}:
        return [carrier, *moved]
    for node in moved:
        carrier.append(node)
    return [carrier]


def _document(tag: Tag) -> BeautifulSoup | None:
    root = tag
    while root.parent is not None:
        root = root.parent
    return root if isinstance(root, BeautifulSoup) else None


def _inherited(tag: Tag, name: str) -> str:
    for node in (tag, *tag.parents):
        value = node.get(name)
        if value:
            return str(value)
    return ""


def _facing_child(tag: Tag, *, trailing: bool) -> PageElement | None:
    for child in reversed(tag.contents) if trailing else iter(tag.contents):
        if isinstance(child, PreformattedString) or (
            isinstance(child, NavigableString) and not child.strip()
        ):
            continue
        if isinstance(child, Tag) and "pagebreak" in (child.get("class") or ()):
            continue
        return child
    return None


def _is_inline(node: PageElement) -> bool:
    return not isinstance(node, Tag) or node.name not in _BLOCK_TAGS


def _is_paragraph(node: PageElement) -> bool:
    return isinstance(node, Tag) and node.name == "p"


def _as_tag(node: PageElement) -> Tag:
    if not isinstance(node, Tag):
        raise TypeError("page-seam-without-element")
    return node


def _leading_text(container: Tag) -> Tag:
    """Take the text in front of the first nested block out of a container."""

    holder = Tag(name="span")
    for node in list(container.contents):
        if not _is_inline(node):
            break
        holder.append(node)
    return holder
