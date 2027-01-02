"""What the HTML and Markdown files of a document share.

Both start from the same canonical HTML as the concatenated PDF. Markdown needs
its own care for notes, pictures and diagrams, which the converter would flatten.
"""

from __future__ import annotations

import copy
import html
import itertools
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import unquote

from bs4 import BeautifulSoup, Tag
from bs4.element import NavigableString, PageElement

from carlina.core.language import is_rtl_language
from carlina.core.semantic_diagrams import (
    DIAGRAM_CLASS,
    LABELS_CLASS,
    TEMPLATE_CLASS,
    materialize_mermaid,
)
from carlina.core.text_formats import html_to_markdown_on_the_fly

from .docx_preprocessor import strip_note_markers
from .semantic_document import (
    canonicalize_document_html,
    is_current_semantic_document,
    is_doc_endnote,
    is_doc_noteref,
    semantic_result_for_stored_html,
)


@dataclass
class MarkdownNumbering:
    """Labels that stay unique when several documents share one file."""

    notes: Iterator[int] = field(default_factory=lambda: itertools.count(1))
    images: Iterator[int] = field(default_factory=lambda: itertools.count(1))


def export_soup(
    document: Any, raw_html: str, *, user_id: int | None = None
) -> BeautifulSoup:
    """Return one document's canonical HTML, free of local paths."""

    settings = getattr(document, "settings", None)
    # A row without HTML has no snapshot to verify: a placeholder or its Markdown.
    if is_current_semantic_document(settings) and getattr(document, "output_html", ""):
        html = semantic_result_for_stored_html(raw_html, settings).html
    else:
        html = canonicalize_document_html(
            raw_html,
            user_id=getattr(document, "user_id", None) or user_id or 0,
            source_file_path=document.file_path,
            relaxed=True,
        ).html
    soup = BeautifulSoup(html, "html.parser")
    if str(document.file_path or "").lower().endswith(".pdf"):
        from .parsers.pdf_utils import remove_source_toc_blocks

        remove_source_toc_blocks(soup)
    # A link to a stored file leads nowhere outside this installation.
    for link in soup.find_all("a", href=True):
        if str(link["href"]).strip().lower().startswith(("/uploads/", "file:")):
            del link["href"]
    return soup


def unwrap_document(soup: BeautifulSoup) -> str | None:
    """Keep only what belongs in a body, and return the direction of the root."""

    direction = None
    for head in soup.find_all("head"):
        head.decompose()
    for wrapper in soup.find_all(["html", "body"]):
        direction = direction or str(wrapper.get("dir") or "") or None
        wrapper.unwrap()
    return direction


def markdown_from_soup(soup: BeautifulSoup, numbering: MarkdownNumbering) -> str:
    """Convert to Markdown with real footnotes, whole pictures and diagrams."""

    soup = copy.copy(soup)
    _materialize_diagrams(soup)
    definitions = _set_pictures_aside(soup, numbering.images)
    notes = _take_notes_out(soup, numbering.notes)
    blocks = [_convert(str(soup))]
    for number, note in notes:
        first, *rest = _convert(note.decode_contents()).strip().split("\n")
        lines = [f"[^{number}]: {first}"]
        lines += [f"    {line}" if line else "" for line in rest]
        blocks.append("\n".join(lines))
    text = "\n\n".join(block.strip("\n") for block in blocks if block.strip())
    for placeholder, (markdown, _definition) in definitions.items():
        text = text.replace(placeholder, markdown)
    for number, _note in notes:
        text = text.replace(f"\ue000n{number}\ue001", f"[^{number}]")
    if definitions:
        text += "\n\n" + "\n".join(item for _markdown, item in definitions.values())
    return f"{text}\n" if text else ""


def _convert(html: str) -> str:
    return html_to_markdown_on_the_fly(html, portable=True)


def _materialize_diagrams(soup: BeautifulSoup) -> None:
    for figure in soup.find_all("figure", class_=DIAGRAM_CLASS):
        try:
            source = materialize_mermaid(figure)
        except ValueError:
            continue
        template = figure.find(class_=TEMPLATE_CLASS, recursive=False)
        if template is None:
            continue
        block = soup.new_tag("pre")
        code = soup.new_tag("code", attrs={"class": "language-mermaid"})
        code.string = source
        block.append(code)
        template.replace_with(block)
        for labels in figure.find_all(class_=LABELS_CLASS, recursive=False):
            labels.decompose()


def _set_pictures_aside(
    soup: BeautifulSoup, numbers: Iterator[int]
) -> dict[str, tuple[str, str]]:
    """Keep the text readable: picture data goes to the end of the file."""

    pictures: dict[str, tuple[str, str]] = {}
    for image in soup.find_all("img"):
        source = str(image.get("src") or "")
        alt = " ".join(str(image.get("alt") or "").split())
        if not source.startswith("data:"):
            # Not embeddable: the description is all a reader can be given.
            image.replace_with(NavigableString(alt))
            continue
        number = next(numbers)
        placeholder = f"\ue000i{number}\ue001"
        escaped = re.sub(r"([\\\[\]])", r"\\\1", alt)
        pictures[placeholder] = (
            f"![{escaped}][image-{number}]",
            f"[image-{number}]: {source}",
        )
        image.replace_with(NavigableString(placeholder))
    return pictures


def _target_id(reference: Tag) -> str:
    return unquote(str(reference.get("href") or "").removeprefix("#"))


def _add_notes_of_note(
    soup: BeautifulSoup,
    notes: dict[str, Tag],
    labels: dict[str, int],
    homes: dict[str, str],
    target: str,
) -> None:
    """Put a note that only another note cites below that one.

    Markdown readers drop a footnote whose only mark stands in a footnote.
    """

    waiting = [notes[target]]
    while waiting:
        for link in waiting.pop(0).find_all(is_doc_noteref):
            cited = _target_id(link)
            if cited not in notes or cited in labels:
                continue
            mark = link.get_text(strip=True) or "*"
            sign: PageElement = soup.new_tag("sup", string=mark)
            if homes.get(cited, target) != target:
                # It stands below another note, which can be cited here as well.
                sign = NavigableString(f"\ue000n{labels[homes[cited]]}\ue001")
            around = link.parent
            whole = (
                around is not None
                and around.name == "sup"
                and around.get_text(strip=True) == link.get_text(strip=True)
            )
            back = [str(link["id"])] if link.get("id") else []
            (around if whole and around is not None else link).replace_with(sign)
            if cited in homes:
                continue
            homes[cited] = target
            part = soup.new_tag("div")
            note = notes[cited].extract()
            strip_note_markers(note, back, {mark})
            part.extend(list(note.contents))
            label = soup.new_tag("sup")
            label.string = mark
            opening = part.find("p") or part
            opening.insert(0, " ")
            opening.insert(0, label)
            notes[target].append(part)
            waiting.append(part)


def _take_notes_out(
    soup: BeautifulSoup, numbers: Iterator[int]
) -> list[tuple[int, Tag]]:
    """Number the notes a reader can reach from the text and remove their bodies.

    A note that nothing cites stays where it is: Markdown readers hide a footnote
    definition without a reference.
    """

    notes = {
        str(note["id"]): note
        for note in soup.find_all(is_doc_endnote)
        if note.get("id") and note.name != "a"
    }
    references = [
        link for link in soup.find_all(is_doc_noteref) if _target_id(link) in notes
    ]
    note_nodes = {id(note) for note in notes.values()}
    pending = [
        _target_id(link)
        for link in references
        if not any(id(parent) in note_nodes for parent in link.parents)
    ]
    labels: dict[str, int] = {}
    for target in pending:
        if target not in labels:
            labels[target] = next(numbers)
    homes: dict[str, str] = {}
    for target in labels:
        _add_notes_of_note(soup, notes, labels, homes, target)
    references = [link for link in references if not link.decomposed and link.parent]

    markers: dict[str, set[str]] = {}
    return_ids: dict[str, list[str]] = {}
    for link in references:
        target = _target_id(link)
        markers.setdefault(target, set()).add(link.get_text(strip=True))
        if link.get("id"):
            return_ids.setdefault(target, []).append(str(link["id"]))
        if target in labels:
            marker = NavigableString(f"\ue000n{labels[target]}\ue001")
            # The superscript around a reference would surround the footnote mark.
            parent = link.parent
            if (
                parent is not None
                and parent.name == "sup"
                and parent.get_text(strip=True) == link.get_text(strip=True)
            ):
                parent.replace_with(marker)
            else:
                link.replace_with(marker)

    taken: list[tuple[int, Tag]] = []
    for target, number in labels.items():
        note = notes[target].extract()
        strip_note_markers(note, return_ids.get(target, []), markers.get(target, set()))
        taken.append((number, note))
    for container in soup.find_all(["section", "div", "ol"]):
        if container.decomposed:
            continue
        if (
            "doc-endnotes" in str(container.get("role") or "")
            or str(container.get("id") or "") in {"footnotes", "document-footnotes"}
        ) and not (container.get_text(strip=True) or container.find("img")):
            container.decompose()
    return taken


def shared_language(languages: Iterable[object]) -> str | None:
    """The language of a file made from several documents; ``mul`` if they differ."""

    named = {
        str(language).strip().casefold(): str(language).strip()
        for language in languages
        if str(language or "").strip()
    }
    if len(named) > 1:
        return "mul"
    return next(iter(named.values()), None)


def language_attributes(language: object) -> str:
    """``lang`` and ``dir`` for the part of a file that holds one document."""

    value = str(language or "").strip()
    if not value:
        return ""
    direction = "rtl" if is_rtl_language(value) else "ltr"
    return f' lang="{html.escape(value)}" dir="{direction}"'
