"""Turn the equations of an exported file into what its format can show.

``\\( \\)`` and ``\\[ \\]`` mark equations in the stored text and stay there. Only
the exported file gets MathML or Word equations, made by Pandoc. An equation that
Pandoc cannot read keeps its source text and is counted, so that it can be told.
"""

from __future__ import annotations

import copy
import html
import logging
import re
from collections.abc import Iterator, Sequence
from importlib import import_module
from itertools import pairwise
from typing import Protocol, cast

from bs4 import BeautifulSoup, Tag
from bs4.element import NavigableString

from carlina.core.semantic_diagrams import DIAGRAM_CLASS

logger = logging.getLogger(__name__)

# The input format with which Pandoc reads the two delimiters, and only those.
PANDOC_MATH_HTML = "html+tex_math_single_backslash"

_EQUATION = re.compile(r"\\\((?P<inline>.+?)\\\)|\\\[(?P<display>.+?)\\\]", re.DOTALL)
_VERBATIM = frozenset(
    {
        "code",
        "kbd",
        "math",
        "pre",
        "samp",
        "script",
        "style",
        "svg",
        "textarea",
        "title",
    }
)


class _Pandoc(Protocol):
    def convert_text(
        self, source: str, to: str, *, format: str, extra_args: list[str]
    ) -> str: ...


def _source(match: re.Match[str]) -> tuple[str, bool]:
    display = match["display"] is not None
    return match["display" if display else "inline"], display


def _is_verbatim(tag: Tag) -> bool:
    # A diagram is checked label by label when it is drawn.
    return tag.name in _VERBATIM or DIAGRAM_CLASS in (tag.get("class") or [])


def _equations(
    soup: BeautifulSoup | Tag,
) -> Iterator[tuple[NavigableString, list[re.Match[str]]]]:
    for node in list(soup.find_all(string=True)):
        if type(node) is not NavigableString or any(map(_is_verbatim, node.parents)):
            continue
        if matches := list(_EQUATION.finditer(node)):
            yield node, matches


def equations_as_source(tag: Tag) -> Tag:
    """Put the source back for MathML, for labels that hold text only."""

    equations = tag.find_all(
        lambda item: item.name.rsplit(":", 1)[-1] == "math" and item.has_attr("alttext")
    )
    if not equations:
        return tag
    tag = copy.copy(tag)
    for equation in tag.find_all(
        lambda item: item.name.rsplit(":", 1)[-1] == "math" and item.has_attr("alttext")
    ):
        block = equation.get("display") == "block"
        opening, closing = ("\\[", "\\]") if block else ("\\(", "\\)")
        equation.replace_with(f"{opening}{equation['alttext']}{closing}")
    tag.smooth()
    return tag


def count_equations(soup: BeautifulSoup | Tag) -> int:
    return sum(len(matches) for _node, matches in _equations(soup))


def _to_mathml(sources: Sequence[tuple[str, bool]]) -> dict[tuple[str, bool], Tag]:
    """Convert every equation of a file in one Pandoc call."""

    if not sources:
        return {}
    blocks: list[str] = []
    for index, (tex, display) in enumerate(sources):
        opening, closing = ("\\[", "\\]") if display else ("\\(", "\\)")
        text = f"{opening}{html.escape(tex, quote=False)}{closing}"
        blocks.append(f'<div id="e{index}">{text}</div>')
    try:
        pandoc = cast(_Pandoc, import_module("pypandoc"))
        result = pandoc.convert_text(
            "".join(blocks), "html", format=PANDOC_MATH_HTML, extra_args=["--mathml"]
        )
    except ImportError, OSError, RuntimeError:
        logger.warning("Pandoc could not convert equations.", exc_info=True)
        return {}
    output = BeautifulSoup(result, "html.parser")
    converted: dict[tuple[str, bool], Tag] = {}
    for index, source in enumerate(sources):
        block = output.find(id=f"e{index}")
        equation = block.find("math") if isinstance(block, Tag) else None
        if not isinstance(equation, Tag):
            continue
        # The source goes into ``alttext``; a second copy as annotation would
        # only be read twice.
        for annotation in equation.find_all("annotation"):
            annotation.decompose()
        for semantics in equation.find_all("semantics"):
            semantics.unwrap()
        equation.attrs.pop("xmlns", None)
        equation["alttext"] = source[0]
        converted[source] = equation
    return converted


def _nearest_id(node: NavigableString) -> str:
    for parent in node.parents:
        if parent.get("id"):
            return str(parent["id"])
    return ""


def embed_mathml(soups: Sequence[BeautifulSoup | Tag]) -> list[str]:
    """Replace equations with MathML.

    Return, for each equation left as it was, the id of the element around it.
    """

    found = [item for soup in soups for item in _equations(soup)]
    converted = _to_mathml(
        list(dict.fromkeys(_source(m) for _node, matches in found for m in matches))
    )
    failed: list[str] = []
    for node, matches in found:
        text = str(node)
        pieces: list[NavigableString | Tag] = []
        end = 0
        for match in matches:
            equation = converted.get(_source(match))
            if equation is None:
                failed.append(_nearest_id(node))
                continue
            pieces.append(NavigableString(text[end : match.start()]))
            pieces.append(copy.copy(equation))
            end = match.end()
        if pieces:
            pieces.append(NavigableString(text[end:]))
            node.replace_with(*[piece for piece in pieces if piece != ""])
    return failed


def protect_unconvertible(soup: BeautifulSoup) -> int:
    """Keep Pandoc from rewriting equations it cannot read, and count them.

    It would print them between dollar signs. An empty element inside the
    delimiter leaves the text as written.
    """

    found = list(_equations(soup))
    converted = _to_mathml(
        list(dict.fromkeys(_source(m) for _node, matches in found for m in matches))
    )
    count = 0
    for node, matches in found:
        failed = [m for m in matches if _source(m) not in converted]
        if not failed:
            continue
        count += len(failed)
        text = str(node)
        cuts = [0, *(m.start() + 1 for m in failed), len(text)]
        pieces: list[NavigableString | Tag] = []
        for start, end in pairwise(cuts):
            if pieces:
                pieces.append(soup.new_tag("span"))
            pieces.append(NavigableString(text[start:end]))
        node.replace_with(*pieces)
    return count
