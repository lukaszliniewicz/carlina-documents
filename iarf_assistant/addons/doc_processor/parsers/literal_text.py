"""Keep printed ``<`` and ``&`` that a page answer did not escape.

A parser takes the ``<`` in ``a<b and so on`` for a tag and hides everything up
to the next ``>``. A tag of a real answer has known attributes with values, so
the two can be told apart.
"""

from __future__ import annotations

import re
from html import unescape
from html.entities import html5
from html.parser import HTMLParser

from bs4 import BeautifulSoup
from bs4.element import NavigableString

from carlina.core.semantic_html import SEMANTIC_DOCUMENT_TAGS, allowed_attributes

_ROOT = "<main_content"
# Elements without an end tag that an author may mean as markup.
_KNOWN_TAGS = SEMANTIC_DOCUMENT_TAGS | {
    "area",
    "base",
    "big",
    "center",
    "embed",
    "font",
    "footnotes",
    "input",
    "link",
    "main_content",
    "nobr",
    "param",
    "source",
    "track",
}
_FLAGS = frozenset({"border", "compact", "hidden", "noshade", "nowrap", "open"})
_ATTRIBUTE_NAME = re.compile(r"[a-z][a-z0-9_:.-]+")
_END_TAG = re.compile(r"</([a-z][^\s/>]*)")
_REFERENCE = re.compile(r"&(?:#[0-9]+|#[xX][0-9a-fA-F]+|[A-Za-z][A-Za-z0-9]*);")
_VERBATIM = frozenset({"code", "kbd", "pre", "samp"})


class _PrintedAngle(Exception):
    """The parser is at a ``<`` that belongs to the text."""


class _Scanner(HTMLParser):
    def __init__(self, text: str, closed: frozenset[str], root: int) -> None:
        super().__init__(convert_charrefs=False)
        self._text = text
        self._closed = closed
        self._root = root
        self._position = 0

    def updatepos(self, i: int, j: int) -> int:
        """Keep the plain offset; the parser itself counts lines and columns."""

        self._position = max(self._position, j)
        return j

    def first_printed_angle(self) -> int | None:
        try:
            self.feed(self._text)
        except _PrintedAngle:
            return self._position
        # What is left never ended, such as a tag with an open quotation mark.
        start = self._position
        unfinished = self._text.startswith("<", start) and not self._text.startswith(
            "<!--", start
        )
        return start if unfinished else None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if any(
            value is not None and _ATTRIBUTE_NAME.fullmatch(name)
            for name, value in attrs
        ):
            return
        known = allowed_attributes(tag) | _FLAGS
        if (tag not in _KNOWN_TAGS and tag not in self._closed) or any(
            name not in known for name, _value in attrs
        ):
            raise _PrintedAngle

    def handle_comment(self, data: str) -> None:
        if not self._text.startswith("<!--", self._position):
            self._declaration()

    def handle_pi(self, data: str) -> None:
        self._declaration()

    def handle_decl(self, decl: str) -> None:
        self._declaration()

    def unknown_decl(self, data: str) -> None:
        self._declaration()

    def _declaration(self) -> None:
        """An answer may begin with a declaration; inside a page it is printed."""

        if self._position > self._root:
            raise _PrintedAngle


def escape_printed_angles(content: str) -> str:
    """Escape each ``<`` of the text that a parser would take for a tag."""

    lowered = content.lower()
    closed = frozenset(_END_TAG.findall(lowered))
    root = lowered.find(_ROOT)
    parts: list[str] = []
    rest = content
    while True:
        found = _Scanner(rest, closed, root).first_printed_angle()
        if found is None:
            break
        parts.append(rest[:found] + "&lt;")
        rest = rest[found + 1 :]
        root -= found + 1
    return "".join([*parts, rest])


def decode_escaped_references(soup: BeautifulSoup) -> None:
    """Decode text that was escaped twice, such as ``&amp;ndash;``.

    Code may print a reference, and ``&section=2`` in a web address is none.
    The parser escapes any resulting ``<`` again, so this cannot create markup.
    """

    for node in soup.find_all(string=True):
        if type(node) is not NavigableString or any(
            parent.name in _VERBATIM for parent in node.parents
        ):
            continue
        decoded = _REFERENCE.sub(_character, node)
        if decoded != node:
            node.replace_with(decoded)


def _character(reference: re.Match[str]) -> str:
    name = reference[0]
    return unescape(name) if name[1] == "#" or name[1:] in html5 else name
