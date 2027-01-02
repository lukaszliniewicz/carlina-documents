from __future__ import annotations

import copy
import re
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from urllib.parse import unquote, urlparse

from bs4 import BeautifulSoup, NavigableString, Tag
from carlina.core.export_notes import finished_page
from carlina.core.text_formats import flatten_ruby_for_text_formats

from iarf_assistant.core.upload_paths import resolve_upload_reference

from .epub_structure import epub_labels
from .math_export import protect_unconvertible
from .note_marks import settle_note_marks
from .semantic_document import (
    canonicalize_document_html,
    is_current_semantic_document,
    is_doc_endnote,
    is_doc_noteref,
    is_legacy_note_id,
    semantic_result_for_stored_html,
    validate_semantic_export,
)

MAX_DOCX_IMAGE_BYTES = 25 * 1024 * 1024
SAFE_DOCX_IMAGE_SUFFIXES = {
    ".bmp",
    ".gif",
    ".jpeg",
    ".jpg",
    ".png",
    ".tif",
    ".tiff",
    ".webp",
}


_GENERATED_NOTE_ID = re.compile(r"^fn(ref)?[0-9]+(-[0-9]+)?$")


def _follows_note_mark(reference: Tag) -> bool:
    previous = reference.previous_sibling
    while isinstance(previous, NavigableString) and not previous.strip():
        previous = previous.previous_sibling
    return isinstance(previous, Tag) and is_doc_noteref(previous)


def _attribute_tokens(value: object) -> set[str]:
    if isinstance(value, (list, tuple, set)):
        return {token.casefold() for item in value for token in str(item).split()}
    return set(str(value or "").casefold().split())


def _is_semantic_note_backlink(tag: Tag) -> bool:
    """Match only note backlinks, not ordinary internal links in note bodies."""
    if tag.name != "a":
        return False
    return bool(
        "doc-backlink" in _attribute_tokens(tag.get("role"))
        or "backlink" in _attribute_tokens(tag.get("epub:type"))
        or _attribute_tokens(tag.get("class")) & {"footnote-backlink", "footnote-back"}
    )


_DOCX_NOTE_MARKER_CLASSES = {"footnote-marker", "doc-footnote-marker-item"}
_DOCX_NOTE_HEADING_TAGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
_DOCX_NOTE_FORMATTING_TAGS = {
    "b",
    "br",
    "code",
    "del",
    "em",
    "i",
    "ins",
    "mark",
    "s",
    "small",
    "span",
    "strong",
    "sub",
    "sup",
    "u",
    "wbr",
}
_DOCX_NOTE_RETURN_LINK_FORMATTING_TAGS = _DOCX_NOTE_FORMATTING_TAGS - {"br", "wbr"}
_DOCX_NOTE_NON_PROSE_TAGS = {
    "audio",
    "canvas",
    "embed",
    "figure",
    "hr",
    "iframe",
    "img",
    "math",
    "object",
    "svg",
    "table",
    "video",
}
_DOCX_NOTE_RETURN_GLYPHS = {"↩", "↩\ufe0e", "↩\ufe0f"}


def _is_docx_note_return_link(tag: Tag, reference_ids: Sequence[str]) -> bool:
    """Match semantic backlinks or a plain arrow to this note's own marker."""
    if _is_semantic_note_backlink(tag):
        return True
    if tag.name != "a" or not reference_ids:
        return False

    href = tag.get("href")
    if not isinstance(href, str) or not href.startswith("#"):
        return False
    target_id = unquote(urlparse(href).fragment)
    if target_id not in reference_ids:
        return False
    if tag.get_text(strip=True) not in _DOCX_NOTE_RETURN_GLYPHS:
        return False
    return all(
        descendant.name in _DOCX_NOTE_RETURN_LINK_FORMATTING_TAGS
        for descendant in tag.find_all(True)
    )


def _docx_note_marker_token(value: object) -> str | None:
    """Return a bounded marker token with only numeric punctuation normalized."""
    token = re.sub(r"\s+", " ", str(value or "")).strip()
    if not re.fullmatch(r"[0-9A-Za-z*†‡§#]{1,8}(?:[.]?)", token):
        numeric = re.fullmatch(r"(?:\[(\d+)\]|\((\d+)\))\.?", token)
        if numeric:
            return numeric.group(1) or numeric.group(2)
        return None
    if token.endswith(".") and token[:-1].isdigit():
        token = token[:-1]
    return token


def _docx_note_heading_is_presentation_only(heading: Tag) -> bool:
    return all(
        descendant.name in _DOCX_NOTE_FORMATTING_TAGS
        for descendant in heading.find_all(True)
    )


def _docx_note_has_prior_substantive_content(note: Tag, heading: Tag) -> bool:
    for node in note.descendants:
        if node is heading:
            return False
        if isinstance(node, NavigableString):
            if str(node).strip():
                return True
        elif node.name in _DOCX_NOTE_NON_PROSE_TAGS:
            return True
        elif _attribute_tokens(node.get("class")) & {
            "math",
            "display-math",
            "inline-math",
        }:
            return True
    return False


def _remove_duplicate_docx_note_heading(
    fn_copy: Tag, reference_labels: set[str]
) -> None:
    """Drop one marker-only first heading when its target-local label proves it."""
    if not reference_labels:
        return
    heading = fn_copy.find(list(_DOCX_NOTE_HEADING_TAGS))
    if (
        heading is None
        or not _docx_note_heading_is_presentation_only(heading)
        or _docx_note_has_prior_substantive_content(fn_copy, heading)
    ):
        return
    heading_token = _docx_note_marker_token(heading.get_text(" ", strip=True))
    if heading_token in reference_labels and re.fullmatch(
        r"(?:\d+|[*†‡§#]+)", heading_token or ""
    ):
        heading.decompose()


def strip_note_markers(
    note: Tag, reference_ids: Sequence[str], reference_labels: set[str]
) -> None:
    """Take out what only presents a note whose number the target format writes.

    A leading number in the body can be a date, a quantity or a citation, so only
    explicit markers, return links and a heading that repeats the label go.
    """

    for marker in note.find_all(True):
        if (
            marker.parent is not None
            and _attribute_tokens(marker.get("class")) & _DOCX_NOTE_MARKER_CLASSES
        ):
            marker.decompose()
    for backlink in note.find_all("a"):
        if _is_docx_note_return_link(backlink, reference_ids):
            backlink.decompose()
    _remove_duplicate_docx_note_heading(note, reference_labels)


def _is_hidden_inline(tag: Tag) -> bool:
    return tag.name in {"span", "a"} and (
        tag.has_attr("hidden") or "hidden" in _attribute_tokens(tag.get("class"))
    )


def _carry_direction(soup: BeautifulSoup) -> None:
    """Put the direction of a paragraph on a wrapper, where Pandoc reads it."""

    for paragraph in soup.find_all("p", dir=["ltr", "rtl"]):
        around = paragraph.find_parent(dir=True)
        if around is None or around.get("dir") != paragraph["dir"]:
            paragraph.wrap(soup.new_tag("div", dir=str(paragraph["dir"])))


def _drop_hidden_text(soup: BeautifulSoup, references: Sequence[Tag]) -> None:
    """Remove text that Pandoc would show, such as the number in a page mark.

    Hidden blocks stay, because books keep their notes in them, and so does a note
    that has no other words. The number of a note stays too: Word writes its own.
    """

    kept = {id(item) for reference in references for item in reference.descendants}
    for note in soup.find_all(is_doc_endnote):
        texts = list(note.find_all(string=True))
        if not any(
            any(map(str.isalpha, text))
            and not any(map(_is_hidden_inline, text.parents))
            for text in texts
        ):
            kept.update(map(id, texts))
    seen: set[int] = set()
    for hidden in soup.find_all(_is_hidden_inline):
        if id(hidden) in seen:
            continue
        inside = list(hidden.descendants)
        seen.update(map(id, inside))
        for item in inside:
            if isinstance(item, NavigableString) and id(item) not in kept:
                item.extract()


def preprocess_html_for_docx(
    html_content: str,
    doc_file_path: str | None = None,
    uploads_dir: Path | None = None,
    allowed_resource_roots: list[Path] | None = None,
    user_id: int | None = None,
    settings: dict | None = None,
    language: str | None = None,
    problems: Counter[str] | None = None,
) -> str:
    """
    Preprocesses rich HTML to optimize it for Pandoc conversion to DOCX.
    This guarantees that footnotes, math, headers, and images are formatted
    exactly as Pandoc expects to build native Word objects.
    """
    if not html_content:
        return ""

    if is_current_semantic_document(settings):
        html_content = semantic_result_for_stored_html(html_content, settings).html
    elif user_id is not None:
        html_content = canonicalize_document_html(
            html_content,
            user_id=user_id,
            source_file_path=doc_file_path,
            uploads_dir=uploads_dir,
            relaxed=True,
        ).html
    soup = BeautifulSoup(html_content, "html.parser")
    # Pandoc has no ruby model and would run base and reading together.
    flatten_ruby_for_text_formats(soup)

    if str(doc_file_path or "").lower().endswith(".pdf"):
        from .parsers.pdf_utils import remove_source_toc_blocks

        remove_source_toc_blocks(soup)

    # 1. Image path resolution
    # Ensure images use absolute paths so Pandoc can find them during zip packaging.
    source_dir = None
    allowed_roots = []
    if doc_file_path:
        source_path = (
            resolve_upload_reference(doc_file_path, uploads_dir=uploads_dir)
            if uploads_dir
            else None
        )
        source_path = source_path or Path(doc_file_path)
        source_dir = (
            source_path if source_path.is_dir() else source_path.parent
        ).resolve()
        allowed_roots.append(source_dir)
    for root in allowed_resource_roots or []:
        try:
            allowed_roots.append(Path(root).resolve())
        except OSError:
            continue

    for img in soup.find_all("img"):
        src = str(img.get("src") or "").strip()
        if src and not src.lower().startswith("data:"):
            parsed = urlparse(src)
            candidate = None
            if src.startswith("//"):
                candidate = None
            elif parsed.scheme == "file":
                decoded_file_path = unquote(parsed.path or "")
                if re.match(r"^/[A-Za-z]:/", decoded_file_path):
                    decoded_file_path = decoded_file_path[1:]
                candidate = Path(decoded_file_path)
            elif parsed.scheme and not (
                len(parsed.scheme) == 1 and re.match(r"^[A-Za-z]:[\\/]", src)
            ):
                candidate = None
            elif parsed.scheme:
                candidate = Path(src)
            elif source_dir is not None:
                decoded = unquote(parsed.path or src)
                if decoded.startswith("/uploads/") and uploads_dir is not None:
                    candidate = Path(uploads_dir) / decoded.removeprefix("/uploads/")
                elif decoded.startswith("/"):
                    candidate = None
                else:
                    candidate = source_dir / decoded

            try:
                resolved = candidate.resolve() if candidate is not None else None
                if resolved is None or not any(
                    resolved.is_relative_to(root) for root in allowed_roots
                ):
                    raise ValueError
                if (
                    not resolved.is_file()
                    or resolved.suffix.lower() not in SAFE_DOCX_IMAGE_SUFFIXES
                    or resolved.stat().st_size > MAX_DOCX_IMAGE_BYTES
                ):
                    raise ValueError
                img["src"] = str(resolved)
            except OSError, RuntimeError, ValueError:
                img.attrs.pop("src", None)

    # 2. Footnote restructuring
    # We find all footnote references in the text: <a class="footnote-ref"> or <a role="doc-noteref">
    # and map them to their corresponding footnote target.
    # Then we reconstruct them using standard Pandoc HTML structure.

    # Validate before any target is removed.  The same diagnostic is used by
    # EPUB packaging, so the semantic representation has one reference
    # contract across both export paths.
    settle_note_marks(soup)
    validate_semantic_export(soup, export_name="DOCX export input")

    refs = soup.find_all(is_doc_noteref)
    if not refs:
        # Fallback to links pointing to targets starting with fn-
        refs = soup.find_all(
            "a",
            href=lambda h: (
                h
                and h.startswith("#fn-")
                and (target := soup.find(id=h[1:])) is not None
                and is_doc_endnote(target)
            ),
        )

    _drop_hidden_text(soup, refs)
    _carry_direction(soup)

    footnote_targets: dict[str, Tag] = {}
    for element in soup.find_all(True):
        fn_id = str(element.get("id") or "").strip()
        if not fn_id or element.name == "a":
            continue
        if is_doc_endnote(element) or is_legacy_note_id(fn_id):
            footnote_targets[fn_id] = element

    # Word cannot nest footnotes, so a reference inside a note becomes plain text.
    note_ids = {id(target) for target in footnote_targets.values()}
    nested_refs = [
        ref
        for ref in refs
        if any(id(parent) in note_ids for parent in ref.parents)
    ]
    nested_ids = {id(ref) for ref in nested_refs}
    refs = [ref for ref in refs if id(ref) not in nested_ids]

    # Re-map references and assign sequential numbers
    ref_mappings = {}  # original_target_id -> (num, [unique ref ids])
    reference_labels_by_target: dict[str, set[str]] = {}
    rewritten_reference_nodes = {id(ref) for ref in refs}
    link_target_mappings: dict[str, str] = {}
    counter = 1

    for ref in refs:
        href = ref.get("href")
        if not isinstance(href, str) or not href.startswith("#"):
            continue
        target_id = unquote(href[1:])
        marker_token = _docx_note_marker_token(ref.get_text(" ", strip=True))
        if marker_token is not None:
            reference_labels_by_target.setdefault(target_id, set()).add(marker_token)

        # If this target has not been numbered yet, number it
        if target_id not in ref_mappings:
            ref_mappings[target_id] = (counter, [])
            counter += 1

        num, ref_ids = ref_mappings[target_id]
        ref_id = f"fnref{num}" if not ref_ids else f"fnref{num}-{len(ref_ids) + 1}"
        ref_ids.append(ref_id)
        original_ref_id = str(ref.get("id") or "").strip()
        if original_ref_id:
            link_target_mappings[original_ref_id] = ref_id
        link_target_mappings[target_id] = f"fn{num}"

        # Rewrite the reference link to match Pandoc's expectation
        ref["href"] = f"#fn{num}"
        ref["id"] = ref_id
        ref["role"] = "doc-noteref"
        ref["class"] = "footnote-ref"

        # Pandoc reads the text content inside the reference link
        # We replace the content inside with the clean number wrapped in sup
        ref.clear()
        sup = soup.new_tag("sup")
        sup.string = str(num)
        ref.append(sup)

        # Adjacent source and translator references must read as "1,2", not
        # the single footnote number "12", after Word assigns native numbers.
        if _follows_note_mark(ref):
            separator = soup.new_tag("sup")
            separator.string = ","
            ref.insert_before(separator)

    # Notes that the text does not cite follow the others and count on.
    numbers = {target_id: number for target_id, (number, _refs) in ref_mappings.items()}
    for target_id in footnote_targets:
        numbers.setdefault(target_id, len(numbers) + 1)
    adjacent = {id(ref) for ref in nested_refs if _follows_note_mark(ref)}
    for ref in nested_refs:
        number = numbers.get(unquote(str(ref.get("href") or "")[1:]))
        sup = soup.new_tag("sup")
        # The number the reader sees at the note; else the mark as printed.
        sup.string = str(number or ref.get_text(strip=True))
        if id(ref) in adjacent:
            sup.string = f",{sup.string}"
        if ref.get("id"):
            # An ordinary link may lead to this mark.
            place = soup.new_tag("span", id=str(ref["id"]))
            place.append(sup)
            sup = place
        ref.replace_with(sup)

    # The generated names fn1 and fnref1 may be in use for something else.
    ids = {str(element["id"]) for element in soup.find_all(id=True)}
    for element in soup.find_all(id=_GENERATED_NOTE_ID):
        name = str(element["id"])
        if id(element) in rewritten_reference_nodes or name in ref_mappings:
            continue
        free = f"{name}-source"
        while any(used == free or used.startswith(f"{free}--") for used in ids):
            free += "-source"
        ids.add(free)
        element["id"] = link_target_mappings[name] = free
        # The labels of a diagram are named after it.
        for label in element.find_all(id=re.compile(rf"^{re.escape(name)}--")):
            renamed = f"{free}{str(label['id'])[len(name):]}"
            ids.add(renamed)
            link_target_mappings[str(label["id"])] = renamed
            label["id"] = renamed

    # Note markers and targets receive Pandoc IDs. Keep ordinary links to
    # those nodes valid as well, including links inside copied note bodies.
    # Already rewritten noterefs must not be mapped twice when source IDs
    # overlap the generated namespace (for example fn2 followed by fn1).
    for link in soup.find_all("a", href=True):
        if id(link) in rewritten_reference_nodes:
            continue
        href = str(link.get("href") or "")
        if href.startswith("#"):
            replacement = link_target_mappings.get(unquote(href[1:]))
            if replacement is not None:
                link["href"] = f"#{replacement}"

    # Now, gather the footnote contents and build a clean Pandoc footnotes section
    ordered_footnotes = []
    processed_targets = set()

    # First, append the ones that were referenced, in order of reference appearance
    for target_id, (num, ref_ids) in ref_mappings.items():
        fn_element = footnote_targets.get(target_id)
        if fn_element:
            processed_targets.add(target_id)
            # Create standard li element
            li = soup.new_tag("li", id=f"fn{num}", role="doc-endnote")

            fn_copy = copy.deepcopy(fn_element)
            strip_note_markers(
                fn_copy, ref_ids, reference_labels_by_target.get(target_id, set())
            )

            # Preserve the source order and all body nodes.  The previous
            # paragraph-only branch could silently drop labels/text that sat
            # beside a paragraph, which is especially damaging for OCR notes.
            for child in list(fn_copy.contents):
                li.append(child)

            # Add backlink to the last paragraph of the footnote
            last_p = li.find_all("p")[-1] if li.find_all("p") else li
            backlink_a = soup.new_tag(
                "a",
                href=f"#{ref_ids[0]}",
                role="doc-backlink",
                **{"class": "footnote-back"},
            )
            backlink_a.string = " ↩"
            last_p.append(backlink_a)

            ordered_footnotes.append(li)

    unlinked_targets = [
        (target_id, copy.deepcopy(target))
        for target_id, target in footnote_targets.items()
        if target_id not in processed_targets
    ]

    # Clean up the original footnote tags from the body so they don't render twice
    for target in footnote_targets.values():
        target.decompose()

    # Remove containers that the notes left empty. A heading that happens to be
    # called "Footnotes" has the same id and stays.
    for container in soup.find_all(
        ["section", "div", "ol", "footnotes"],
        id=["footnotes", "document-footnotes"],
    ):
        if container.decomposed:
            continue
        if not container.get_text(strip=True) and container.find("img") is None:
            container.decompose()

    # Append the new clean footnotes section at the bottom of the body
    if ordered_footnotes:
        section = soup.new_tag("section", role="doc-endnotes", **{"class": "footnotes"})
        hr = soup.new_tag("hr")
        section.append(hr)
        ol = soup.new_tag("ol")
        for li in ordered_footnotes:
            ol.append(li)
        section.append(ol)
        soup.append(section)
    if unlinked_targets:
        # Pandoc consumes the whole endnotes section, so notes that nothing cites
        # go into the body, under a heading.
        root = soup.find("html")
        if language is None and root is not None:
            language = str(root.get("lang") or "")
        remainder = soup.new_tag("section", attrs={"class": "unlinked-notes"})
        heading = soup.new_tag("h2")
        heading.string = epub_labels(language or "en")["notes"]
        remainder.append(heading)
        unlinked_list = soup.new_tag("ol")
        if ordered_footnotes:
            unlinked_list["start"] = str(len(ordered_footnotes) + 1)
        for target_id, fn_element in unlinked_targets:
            li = soup.new_tag("li", id=str(fn_element.get("id") or target_id))
            fn_element.attrs.pop("id", None)
            fn_element.attrs.pop("role", None)
            fn_element.attrs.pop("epub:type", None)
            if fn_element.name in {"li", "div", "section"}:
                for child in list(fn_element.contents):
                    li.append(child)
            else:
                li.append(fn_element)
            unlinked_list.append(li)
        remainder.append(unlinked_list)
        (soup.body or soup).append(remainder)

    validate_semantic_export(soup, export_name="DOCX export")
    unconverted = protect_unconvertible(soup)
    if problems is not None:
        problems["equation-not-converted"] += unconverted

    # Canonical and owned-resource checks above apply to the source. Render the
    # restricted diagram only after the final semantic validation.
    return finished_page(str(soup), problems)
