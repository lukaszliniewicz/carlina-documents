"""Shared print-export preparation without changing stored document content."""

from __future__ import annotations

import base64
import binascii
import io
import json
import re
import subprocess
import tempfile
import unicodedata
from collections import Counter
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any
from zipfile import ZipFile

from bs4 import BeautifulSoup, Comment, NavigableString, Tag
from lxml import etree
from carlina.core.diagram_rendering import project_diagrams_html, validate_svg
from carlina.core.export_notes import (
    normalize_export_note_roles,
    without_picture_sources,
)
from carlina.core.text_formats import flatten_ruby_for_text_formats

from .note_marks import settle_note_marks
from .semantic_document import validate_semantic_export

_WORD_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_NS = {"w": _WORD_NS}
_DATA_IMAGE = re.compile(
    r"data:image/(?:png|jpeg|gif|webp|bmp|tiff);base64,([A-Za-z0-9+/=\s]+)",
    re.IGNORECASE,
)
_MAX_IMAGE_BYTES = 25 * 1024 * 1024
# A few letters may read differently in a PDF although they are all there.
_MISSING_CHARACTERS_ALLOWED = 20
# MuPDF Story does not honor CSS overflow-wrap within table cells and can
# silently clip a long, uninterrupted run in a bilingual PDF column. Add
# invisible opportunities in the *print copy only*, never the verified source.
_PDF_PARALLEL_LONG_TOKEN = re.compile(r"[A-Za-z0-9_:/?#@!$&'()*+,;=%.-]{36,}")
_PDF_PARALLEL_WRAP_CHARS = 20


def _soft_wrap_parallel_pdf_tokens(soup: BeautifulSoup) -> None:
    """Prevent silent PDF column clipping without changing source or hrefs."""
    for node in list(soup.find_all(string=True)):
        if not isinstance(node, NavigableString) or isinstance(node, Comment):
            continue
        # Only long text in a narrow side-by-side cell risks clipping. Leave
        # chapter headings, bookmark labels, and all other text byte-for-byte
        # intact in the print projection.
        if not any(
            isinstance(parent, Tag)
            and parent.name == "table"
            and "carlina-bilingual-pair" in (parent.get("class") or [])
            for parent in node.parents
        ):
            continue
        original = str(node)
        wrapped = _PDF_PARALLEL_LONG_TOKEN.sub(
            lambda match: "\u200b".join(
                match.group()[start : start + _PDF_PARALLEL_WRAP_CHARS]
                for start in range(0, len(match.group()), _PDF_PARALLEL_WRAP_CHARS)
            ),
            original,
        )
        if wrapped != original:
            node.replace_with(wrapped)


def docx_reference_path() -> str:
    """Require the immutable, packaged template; never write into program files."""
    path = Path(__file__).with_name("templates") / "reference.docx"
    if not path.is_file():
        raise RuntimeError("document-export-template-unavailable")
    return str(path)


def _title_key(value: str) -> str:
    value = unicodedata.normalize("NFKC", value)
    return " ".join(value.split()).strip().rstrip(".?!:;。！？：；").casefold()


def has_leading_source_title(
    html: str, title: str | None = None, *, without_note_marks: bool = False
) -> bool:
    soup = BeautifulSoup(html, "html.parser")
    if without_note_marks:
        # The title of a translated edition leaves out the marks on its heading.
        for mark in soup.select('h1 [role~="doc-noteref"]'):
            mark.decompose()
    if not title and soup.title:
        title = soup.title.get_text(" ", strip=True)
    if not title or not _title_key(title):
        return False
    root = soup.body or soup
    for node in root.descendants:
        if isinstance(node, Tag) and node.name == "h1":
            if _title_key(node.get_text(" ", strip=True)) == _title_key(title):
                return True
            # Subtitles remain visible source content, but are not part of
            # the main-title comparison for suppressing a generated prefix.
            for subtitle in node.select(".subtitle"):
                subtitle.decompose()
            return _title_key(node.get_text(" ", strip=True)) == _title_key(title)
        if (
            isinstance(node, NavigableString)
            and not isinstance(node, Comment)
            and node.strip()
        ):
            if any(
                parent.name in {"head", "script", "style", "title"}
                or parent.get("role") == "doc-pagebreak"
                or parent.get("epub:type") == "pagebreak"
                for parent in node.parents
            ):
                continue
            return False
    return False


def _set_page_break_before(properties: Any, value: str) -> None:
    """Set the option where the schema wants it: before ``w:bidi`` and the rest."""

    setting = properties.find("w:pageBreakBefore", _NS)
    if setting is None:
        setting = etree.Element(f"{{{_WORD_NS}}}pageBreakBefore")
        earlier = {
            f"{{{_WORD_NS}}}{name}" for name in ("pStyle", "keepNext", "keepLines")
        }
        position = sum(child.tag in earlier for child in properties)
        properties.insert(position, setting)
    setting.set(f"{{{_WORD_NS}}}val", value)


def finish_docx_export(
    data: bytes,
    source_html: str,
    *,
    title: str | None = None,
    start_h2_on_new_page: bool = False,
    without_note_marks: bool = False,
) -> bytes:
    """Drop only a redundant generated title block and apply the print option.

    The source H1, its bookmarks, all source prose and package metadata survive.
    Pandoc's generated Title/Subtitle/Author/Date paragraphs are a single block.
    """
    if type(start_h2_on_new_page) is not bool:
        raise ValueError("document-export-page-break-option")
    source = BeautifulSoup(source_html, "html.parser")
    effective_title = title or (
        source.title.get_text(" ", strip=True) if source.title else ""
    )
    parser = etree.XMLParser(resolve_entities=False, no_network=True)
    with ZipFile(io.BytesIO(data)) as archive:
        document = etree.fromstring(archive.read("word/document.xml"), parser)
        body = document.find("w:body", _NS)
        if body is not None and has_leading_source_title(
            source_html, effective_title, without_note_marks=without_note_marks
        ):
            prefix = []
            seen_title = False
            for paragraph in list(body):
                if paragraph.tag != f"{{{_WORD_NS}}}p":
                    break
                style = paragraph.find("w:pPr/w:pStyle", _NS)
                style_id = (
                    style.get(f"{{{_WORD_NS}}}val", "") if style is not None else ""
                )
                visible = "".join(paragraph.xpath(".//w:t/text()", namespaces=_NS))
                if style_id == "Title" and _title_key(visible) == _title_key(
                    effective_title
                ):
                    seen_title = True
                elif visible and (
                    not seen_title or style_id not in {"Subtitle", "Author", "Date"}
                ):
                    break
                if paragraph.xpath(
                    ".//w:drawing | .//w:pict | .//w:bookmarkStart | .//w:sectPr",
                    namespaces=_NS,
                ):
                    break
                prefix.append(paragraph)
            if seen_title:
                for paragraph in prefix:
                    body.remove(paragraph)

        # Pandoc leaves the columns of a right-to-left table in the other order.
        for table in document.iterfind(".//w:tbl", _NS):
            properties = table.find("w:tblPr", _NS)
            first = table.find(".//w:p", _NS)
            if (
                properties is not None
                and first is not None
                and first.find("w:pPr/w:bidi", _NS) is not None
                and properties.find("w:bidiVisual", _NS) is None
            ):
                style = properties.find("w:tblStyle", _NS)
                properties.insert(
                    0 if style is None else properties.index(style) + 1,
                    etree.Element(f"{{{_WORD_NS}}}bidiVisual"),
                )

        # A leading source page-anchor paragraph is not a title page. Prevent
        # the first visible heading's style from manufacturing a blank page,
        # while retaining every bookmark and any genuine preceding illustration.
        if body is not None:
            # Pandoc wraps source page anchors in otherwise empty paragraphs.
            # They can spill onto a page of their own before a chapter break.
            # Word permits bookmarks directly in the body; hoist them in the
            # same order, without touching prose, ranges, or deliberate spacing.
            bookmark_tags = {
                f"{{{_WORD_NS}}}bookmarkStart",
                f"{{{_WORD_NS}}}bookmarkEnd",
            }
            for paragraph in list(body):
                children = list(paragraph)
                if (
                    paragraph.tag == f"{{{_WORD_NS}}}p"
                    and any(child.tag in bookmark_tags for child in children)
                    and all(
                        child.tag in bookmark_tags | {f"{{{_WORD_NS}}}pPr"}
                        for child in children
                    )
                    and paragraph.find("w:pPr/w:sectPr", _NS) is None
                ):
                    index = body.index(paragraph)
                    for bookmark in [
                        child for child in children if child.tag in bookmark_tags
                    ]:
                        body.insert(index, bookmark)
                        index += 1
                    body.remove(paragraph)
            for paragraph in body:
                if paragraph.tag in {
                    f"{{{_WORD_NS}}}bookmarkStart",
                    f"{{{_WORD_NS}}}bookmarkEnd",
                }:
                    continue
                if paragraph.tag != f"{{{_WORD_NS}}}p" or paragraph.xpath(
                    ".//w:drawing | .//w:pict | .//w:sectPr", namespaces=_NS
                ):
                    break
                if not "".join(
                    paragraph.xpath(".//w:t/text()", namespaces=_NS)
                ).strip():
                    continue
                style = paragraph.find("w:pPr/w:pStyle", _NS)
                if style is not None and style.get(f"{{{_WORD_NS}}}val") in {
                    "Heading1",
                    "Heading2",
                }:
                    properties = paragraph.find("w:pPr", _NS)
                    _set_page_break_before(properties, "0")
                break

        styles = etree.fromstring(archive.read("word/styles.xml"), parser)
        for heading in styles.xpath('//w:style[@w:styleId="Heading2"]', namespaces=_NS):
            properties = heading.find("w:pPr", _NS)
            if properties is None:
                properties = etree.SubElement(heading, f"{{{_WORD_NS}}}pPr")
            _set_page_break_before(properties, "1" if start_h2_on_new_page else "0")
        changed = {
            "word/document.xml": etree.tostring(
                document, xml_declaration=True, encoding="UTF-8", standalone=True
            ),
            "word/styles.xml": etree.tostring(
                styles, xml_declaration=True, encoding="UTF-8", standalone=True
            ),
        }
        buffer = io.BytesIO()
        with ZipFile(buffer, "w") as output:
            for entry in archive.infolist():
                output.writestr(
                    entry, changed.get(entry.filename, archive.read(entry.filename))
                )
    return without_picture_sources(buffer.getvalue())


def render_pdf_export(
    html: str,
    *,
    metadata: Mapping[str, Any],
    images: Mapping[str, bytes] | None = None,
    run_managed_process: Callable[..., Any],
    start_h2_on_new_page: bool = False,
    problems: Counter[str] | None = None,
) -> bytes:
    """Render with the locked add-on runtime in a timeout-bounded subprocess.

    Only exact supplied image bytes or embedded raster data reach the renderer.
    Neither source URLs nor filesystem paths become renderer resource roots.
    """
    if type(start_h2_on_new_page) is not bool:
        raise ValueError("document-export-page-break-option")
    if not callable(run_managed_process):
        raise RuntimeError("document-export-pdf-unavailable")
    soup = BeautifulSoup(html, "html.parser")
    settle_note_marks(soup)
    validate_semantic_export(soup, export_name="PDF export input")
    # MuPDF Story lays ruby out inline, running base and reading together.
    flatten_ruby_for_text_formats(soup)
    normalize_export_note_roles(soup)
    if metadata.get("bilingual-layout") == "parallel":
        _soft_wrap_parallel_pdf_tokens(soup)
    # Existing image sources keep the raster-only policy. Generated SVGs are
    # recognized only after the canonical diagram has passed validation.
    for image in soup.find_all("img"):
        if str(image.get("src") or "").lower().startswith("data:image/svg"):
            raise ValueError("document-export-pdf-image-unavailable")
    figure_ids = [
        str(figure["id"]) for figure in soup.select("figure.mermaid-diagram-v1[id]")
    ]
    generated_svg_sources: set[str] = set()
    if figure_ids:
        soup = BeautifulSoup(project_diagrams_html(str(soup)), "html.parser")
        for figure_id in figure_ids:
            figure = soup.find("figure", id=figure_id)
            if figure is None or "diagram-rendered-v1" not in figure.get("class", []):
                raise ValueError("document-export-pdf-diagram-projection")
            image = figure.find("img")
            if image is None:
                raise ValueError("document-export-pdf-diagram-projection")
            source = str(image.get("src") or "")
            if not source.startswith("data:image/svg+xml;base64,"):
                raise ValueError("document-export-pdf-diagram-projection")
            generated_svg_sources.add(source)
    for tag in soup.find_all(
        ["script", "style", "link", "base", "iframe", "object", "embed"]
    ):
        tag.decompose()
    for tag in soup.find_all(True):
        for name in list(tag.attrs):
            if name in {"style", "srcset", "background"} or name.lower().startswith(
                "on"
            ):
                del tag[name]
    title = str(metadata.get("title") or "").strip()
    if title and not has_leading_source_title(
        str(soup), title, without_note_marks="source-plan" in metadata
    ):
        heading = soup.new_tag("h1")
        heading.string = title
        (soup.body or soup).insert(0, heading)
    with tempfile.TemporaryDirectory(prefix="carlina-pdf-export-") as temporary:
        directory = Path(temporary)
        resources = {}
        svg_images = []
        for index, image in enumerate(soup.find_all("img")):
            source = str(image.get("src") or "")
            if not source:
                continue  # The renderer prints the description in its place.
            generated_svg = source in generated_svg_sources
            data = None if generated_svg else (images or {}).get(source)
            if data is None:
                match = (
                    re.fullmatch(
                        r"data:image/svg\+xml;base64,([A-Za-z0-9+/=]+)", source
                    )
                    if generated_svg
                    else _DATA_IMAGE.fullmatch(source)
                )
                if match is None:
                    raise ValueError("document-export-pdf-image-unavailable")
                try:
                    data = base64.b64decode(
                        re.sub(r"\s+", "", match.group(1)), validate=True
                    )
                except binascii.Error, ValueError:
                    raise ValueError("document-export-pdf-image-invalid") from None
            if not isinstance(data, bytes) or not 0 < len(data) <= _MAX_IMAGE_BYTES:
                raise ValueError("document-export-pdf-image-size")
            if generated_svg:
                data = validate_svg(data)
                if not 0 < len(data) <= _MAX_IMAGE_BYTES:
                    raise ValueError("document-export-pdf-image-size")
            name = f"image-{index}.bin"
            (directory / name).write_bytes(data)
            resources[name] = name
            if generated_svg:
                svg_images.append(name)
            image["src"] = name
        job = directory / "input.json"
        contributors = metadata.get("contributors")
        author_values = (
            metadata.get("authors")
            or metadata.get("creators")
            or (
                contributors.get("authors")
                if isinstance(contributors, Mapping)
                else None
            )
            or metadata.get("author")
            or []
        )
        if isinstance(author_values, str):
            author_values = [author_values]
        authors = []
        for author in author_values:
            if isinstance(author, str):
                authors.append(author)
            elif (
                isinstance(author, Mapping)
                and author.get("name")
                and author.get("role", "author") == "author"
            ):
                authors.append(str(author["name"]))
        job.write_text(
            json.dumps(
                {
                    "html": str(soup),
                    "metadata": {
                        "title": title,
                        "author": "; ".join(authors),
                        "subject": str(metadata.get("description") or ""),
                        "language": str(metadata.get("language") or ""),
                    },
                    "images": resources,
                    "svg_images": svg_images,
                    "start_h2_on_new_page": start_h2_on_new_page,
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        output = directory / "document.pdf"
        try:
            result = run_managed_process(
                [
                    "python",
                    str(Path(__file__).with_name("pdf_renderer.py")),
                    "--input",
                    str(job),
                    "--output",
                    str(output),
                ],
                runtime_unit="document_processing",
                timeout_seconds=120,
                check=False,
            )
            if getattr(result, "returncode", None) != 0 or not output.is_file():
                raise RuntimeError("document-export-pdf-conversion-failed")
            data = output.read_bytes()
        except OSError, subprocess.SubprocessError:
            raise RuntimeError("document-export-pdf-conversion-failed") from None
        if not data.startswith(b"%PDF-"):
            raise RuntimeError("document-export-pdf-conversion-failed")
        report_path = directory / "report.json"
        report = json.loads(report_path.read_bytes()) if report_path.is_file() else {}
        if report.get("characters_missing", 0) > _MISSING_CHARACTERS_ALLOWED:
            raise RuntimeError("document-export-pdf-text-missing")
        if problems is not None:
            problems["image-left-out"] += report.get("images_left_out", 0)
            problems["character-not-printed"] += report.get(
                "characters_without_sign", 0
            )
        return data
