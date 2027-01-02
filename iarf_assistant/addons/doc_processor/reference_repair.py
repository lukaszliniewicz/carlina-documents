"""Repair references that only break when the pages of a book are joined.

Every page is checked before it is accepted, but a page cannot show that its id
occurs on another page as well, or that the chapter it links to was never
marked. Such a fault must not cost the whole book. The repairs keep all text,
and each one is reported with its page.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from bs4 import BeautifulSoup
from bs4.element import AttributeValueList, Tag

from carlina.core.semantic_diagrams import (
    DIAGRAM_CLASS,
    LABELS_CLASS,
    MAX_DIAGRAMS,
    TEMPLATE_CLASS,
    diagnose_mermaid_diagrams,
)
from carlina.core.semantic_images import (
    IMAGE_ALT_CLASS,
    IMAGE_DESCRIPTION_CLASS,
    IMAGE_DESCRIPTION_LINK_CLASS,
    MAX_IMAGE_DESCRIPTIONS,
    diagnose_image_descriptions,
)

from .extraction_issues import (
    MAX_DOCUMENT_ISSUES,
    IssueReportValidationError,
    validate_issue_reports,
)
from .note_marks import is_doc_endnote, is_doc_noteref, name_anchors
from .parsers.assembly_report import STRUCTURES
from .parsers.semantic_validation import diagnose_source_toc_blocks
from .parsers.text_layer import TEXT_LAYER_DIFFERENCES
from .semantic_document import (
    SemanticDocumentResult,
    canonicalize_document_html,
    diagnose_semantic_export,
    serialize_semantic_html,
)

MAX_IDENTIFIER_CHARS = 128
MAX_EXCERPT_CHARS = 200
_TOKEN_REFERENCES = ("aria-describedby", "aria-labelledby", "headers")

# A renamed id changes nothing that a reader sees, so it is no issue to review.
_ISSUE_REASONS = {
    "dead_link_removed": (
        "The link had no target anywhere in the document, so it was changed to plain text."
    ),
    "note_reference_released": (
        "The note reference did not lead to a note with text, so it is no longer marked as one."
    ),
    "source_toc_released": (
        "The printed table of contents was incomplete after the pages were joined, "
        "so it is kept as ordinary content."
    ),
    "diagram_released": (
        "The diagram could not be used in the joined document, so it is kept as ordinary content."
    ),
    "image_description_released": (
        "The image description could not be used in the joined document, "
        "so it is kept as ordinary content."
    ),
    "image_missing": (
        "The file names an image that it does not hold, or that cannot be read. "
        "A note stands in its place."
    ),
    "remote_image_removed": (
        "The document links to a picture on the web, which is not downloaded. "
        "A note stands in its place. Save the picture into the file and import it "
        "again if you need it."
    ),
    "embedded_content_removed": (
        "Embedded content, such as a drawing, video or form field, was left out. "
        "Add it as a picture or text if the document needs it."
    ),
    "attribute_shortened": (
        "The description of a picture or link was longer than 4,096 bytes and has been "
        "cut. Move the rest into the text if it matters."
    ),
    "equation_unconverted": (
        "A formula could not be turned into TeX, so only its plain characters are "
        "kept. Compare it with the source."
    ),
    "equation_missing": (
        "A formula in the file could not be read and is missing from the text. "
        "Add it from the source."
    ),
    "footnote_missing": (
        "A footnote in this RTF file could not be read. Save the file as DOCX and "
        "import it again."
    ),
    "encoding_guessed": (
        "The file is not UTF-8 and does not name its character set, so it was "
        "guessed. Check accented and non-Latin letters, or save the file as UTF-8 "
        "and import it again."
    ),
    "text_lost": (
        "Letters, digits or symbols of the accepted page are missing from the finished "
        "document. Compare this page with the source."
    ),
    "picture_place_unknown": (
        "The place given for this picture was not on the page, so the whole page stands "
        "in its place. Set the borders of the picture."
    ),
    "text_layer_differs": (
        "The transcription differs much from the text that the PDF holds for this page. "
        "It was read twice with the same result. Compare this page with the source."
    ),
    "rows_or_notes_lost": (
        "The finished document has fewer table rows or notes than the accepted pages. "
        "Compare its tables and notes with the source."
    ),
}
_MAX_IMPORT_EXCERPTS = 10
_SOURCE_DAMAGE = frozenset({"encoding_guessed", "image_missing"})


@dataclass(frozen=True)
class ReferenceRepair:
    """One repair; ``page`` is the physical page, if the document has pages."""

    code: str
    page: int | None = None
    excerpt: str = ""


def canonicalize_complete_document(
    html: str, *, user_id: int, source_file_path: str | None
) -> tuple[SemanticDocumentResult, tuple[ReferenceRepair, ...]]:
    """Canonicalize finished output, repairing it only if it needs that."""

    result = canonicalize_document_html(
        html, user_id=user_id, source_file_path=source_file_path
    )
    if not result.errors and not diagnose_semantic_export(
        BeautifulSoup(result.html, "html.parser")
    ):
        return result, _shortened_texts(result)
    repaired, repairs = repair_document_references(result.html)
    final = canonicalize_document_html(
        repaired, user_id=user_id, source_file_path=source_file_path
    )
    notes = [
        {
            "level": "warning",
            "code": repair.code,
            **({"page": str(repair.page)} if repair.page else {}),
        }
        for repair in repairs
    ]
    earlier = [item for item in result.diagnostics if item["level"] == "warning"]
    later = [item for item in final.diagnostics if item not in earlier]
    return (
        replace(final, diagnostics=(*notes, *later, *earlier)),
        (*repairs, *_shortened_texts(result)),
    )


def _shortened_texts(result: SemanticDocumentResult) -> tuple[ReferenceRepair, ...]:
    """Name the descriptions that were too long to keep whole."""

    return tuple(
        ReferenceRepair("attribute_shortened")
        for item in result.diagnostics
        if item["code"] == "attribute_shortened"
    )


def repair_document_references(html: str) -> tuple[str, tuple[ReferenceRepair, ...]]:
    """Return the document with unique ids and only links that lead somewhere."""

    soup = BeautifulSoup(html, "html.parser")
    pages = _Pages(soup)
    repairs = [
        *_rename_repeated_ids(soup, pages),
        *_remove_dead_links(soup, pages),
        *_release_false_note_references(soup, pages),
        *_release_invalid_blocks(soup, pages),
    ]
    return serialize_semantic_html(soup), tuple(repairs)


def with_repair_issues(
    pages: Sequence[dict[str, Any]], repairs: Iterable[ReferenceRepair]
) -> list[dict[str, Any]]:
    """Add the repairs a reader would notice to the issues reported per page.

    Only as far as there is room: the reports that came with the pages are
    valid, and one more must not make the finished document fail over them.
    """

    issues: dict[int | None, list[dict[str, Any]]] = {
        page["page_number"]: list(page["issues"]) for page in pages
    }
    reported = set(issues)
    room = MAX_DOCUMENT_ISSUES - sum(map(len, issues.values()))
    for number, repair in enumerate(repairs, 1):
        reason = _ISSUE_REASONS.get(repair.code)
        if reason is None or room <= 0:
            continue
        reports = issues.setdefault(repair.page, [])
        taken = {report["key"] for report in reports}
        key = f"assembly-{number}"
        while key in taken:
            key += "x"
        report: dict[str, Any] = {
            "key": key,
            "kind": "structure",
            "excerpt": repair.excerpt,
            "reason": reason,
            "suggested_readings": [],
            "references": [],
        }
        try:
            validate_issue_reports([*reports, report])
        except IssueReportValidationError:
            continue
        reports.append(report)
        room -= 1
    return [
        {"page_number": page, "issues": reports}
        for page, reports in sorted(issues.items(), key=lambda item: item[0] or 0)
        if reports or page in reported
    ]


def losses(report: Mapping[str, Any] | None) -> tuple[ReferenceRepair, ...]:
    """Return what the check of the finished document found missing.

    Nothing was repaired there, but it goes the same way to the issue list.
    """

    if report is None:
        return ()
    found = [ReferenceRepair("text_lost", page) for page in report["pages_with_losses"]]
    characters = report["characters"]
    if characters.get("missing_from_notes") or (characters["missing"] and not found):
        found.append(ReferenceRepair("text_lost"))
    if STRUCTURES.intersection(report["lost_elements"]):
        found.append(ReferenceRepair("rows_or_notes_lost"))
    return tuple(found)


def page_findings(
    metrics: Mapping[str, Any] | None, unplaced_pictures: Iterable[int] = ()
) -> tuple[ReferenceRepair, ...]:
    """Return what the extraction accepted although a person should look at it."""

    differing: Iterable[int] = (metrics or {}).get(TEXT_LAYER_DIFFERENCES) or ()
    return (
        *(ReferenceRepair("text_layer_differs", page) for page in differing),
        *(ReferenceRepair("picture_place_unknown", page) for page in unplaced_pictures),
    )


def import_issues(repairs: Iterable[ReferenceRepair]) -> list[dict[str, Any]]:
    """Report the repairs of an imported document, which has no pages.

    One issue for each kind of repair: an old web page may hold hundreds of dead
    links.
    """

    found: dict[str, list[ReferenceRepair]] = {}
    for repair in repairs:
        if repair.code in _ISSUE_REASONS:
            found.setdefault(repair.code, []).append(repair)
    reports: list[dict[str, Any]] = []
    for code, items in found.items():
        excerpts = [item.excerpt for item in items if item.excerpt]
        places = f" ({len(items)} places)" if len(items) > 1 else ""
        reports.append(
            {
                "key": f"import-{code.replace('_', '-')}",
                "kind": "source_damage" if code in _SOURCE_DAMAGE else "structure",
                "excerpt": "\n".join(excerpts[:_MAX_IMPORT_EXCERPTS])[:2000],
                "reason": _ISSUE_REASONS[code] + places,
                "suggested_readings": [],
                "references": [],
            }
        )
    return validate_issue_reports(reports)


class _Pages:
    """Physical page of every element, read from the page markers."""

    def __init__(self, soup: BeautifulSoup) -> None:
        self._page_of: dict[int, int | None] = {}
        page = None
        notes: dict[str, Tag] = {}
        references: dict[str, Tag] = {}
        for tag in soup.find_all(True):
            if _is_page_marker(tag):
                number = _text(tag, "id").rpartition("-")[2]
                page = int(number) if number.isdecimal() else page
                # Elements that open with the marker begin on the new page too.
                inner: Tag = tag
                while inner.parent is not None and not _has_content_before(inner):
                    inner = inner.parent
                    self._page_of[id(inner)] = page
            self._page_of[id(tag)] = page
            if is_doc_endnote(tag):
                notes.setdefault(_text(tag, "id"), tag)
            elif is_doc_noteref(tag):
                references.setdefault(_text(tag, "href").removeprefix("#"), tag)
        # The notes stand together after the last page.
        for identifier, note in notes.items():
            reference = references.get(identifier)
            of_note = self._page_of[id(reference)] if reference is not None else None
            for tag in (note, *note.find_all(True)):
                self._page_of[id(tag)] = of_note

    def of(self, tag: Tag) -> int | None:
        return self._page_of.get(id(tag))


def _rename_repeated_ids(soup: BeautifulSoup, pages: _Pages) -> list[ReferenceRepair]:
    owners: dict[str, list[Tag]] = {}
    for tag in soup.find_all(id=True):
        owners.setdefault(_text(tag, "id"), []).append(tag)
    repeated = {name: tags for name, tags in owners.items() if len(tags) > 1}
    if not repeated:
        return []
    # Say which element each reference means while the old ids still stand.
    # A label moves with its diagram even if no other element has its id.
    follow = list(_references(soup, owners, pages))
    taken = set(owners)
    renamed: set[int] = set()
    repairs: list[ReferenceRepair] = []
    for name, tags in repeated.items():
        keep = next((tag for tag in tags if _is_page_marker(tag)), tags[0])
        for tag in tags:
            if tag is keep or id(tag) in renamed:
                continue
            # The labels of a diagram carry the id of their figure.
            figure = tag.find_parent("figure", class_=DIAGRAM_CLASS)
            owner = (
                figure
                if figure is not None and name.startswith(f"{_text(figure, 'id')}--")
                else tag
            )
            _rename(owner, pages.of(owner), taken, renamed)
            repairs.append(ReferenceRepair("repeated_id_renamed", pages.of(tag)))
    for update in follow:
        update()
    return repairs


def _rename(owner: Tag, page: int | None, taken: set[str], renamed: set[int]) -> None:
    old = _text(owner, "id")
    parts = (
        [
            tag
            for tag in owner.find_all(id=True)
            if _text(tag, "id").startswith(f"{old}--")
        ]
        if _has_class(owner, DIAGRAM_CLASS)
        else []
    )
    endings = ["", *(_text(tag, "id").removeprefix(old) for tag in parts)]
    room = MAX_IDENTIFIER_CHARS - max(map(len, endings))
    suffix = f"-p{page}" if page else "-2"
    number = 2
    while any(
        f"{old[: room - len(suffix)]}{suffix}{ending}" in taken for ending in endings
    ):
        number += 1
        suffix = f"-p{page}-{number}" if page else f"-{number}"
    for tag, ending in zip((owner, *parts), endings, strict=True):
        tag["id"] = f"{old[: room - len(suffix)]}{suffix}{ending}"
        taken.add(_text(tag, "id"))
        renamed.add(id(tag))


def _references(
    soup: BeautifulSoup, owners: dict[str, list[Tag]], pages: _Pages
) -> Iterable[Callable[[], None]]:
    """Yield one update for every attribute that names an id."""

    for tag in soup.find_all(True):
        target = _text(tag, "href")
        if target.startswith("#") and target[1:] in owners:
            owner = _meant(tag, owners[target[1:]], pages)

            def update_link(tag: Tag = tag, owner: Tag = owner) -> None:
                tag["href"] = f"#{_text(owner, 'id')}"

            yield update_link
        for attribute in _TOKEN_REFERENCES:
            tokens = _text(tag, attribute).split()
            if not owners.keys() & set(tokens):
                continue
            named = [
                _meant(tag, owners[token], pages) if token in owners else token
                for token in tokens
            ]

            def update_tokens(
                tag: Tag = tag,
                attribute: str = attribute,
                named: Sequence[Tag | str] = named,
            ) -> None:
                tag[attribute] = " ".join(
                    _text(item, "id") if isinstance(item, Tag) else item
                    for item in named
                )

            yield update_tokens


def _meant(reference: Tag, candidates: list[Tag], pages: _Pages) -> Tag:
    """Choose the element a reference means: same figure or table, page, first."""

    if len(candidates) == 1:
        return candidates[0]
    if is_doc_noteref(reference):
        candidates = [tag for tag in candidates if is_doc_endnote(tag)] or candidates
    for scope in (reference, *reference.parents):
        if scope.name in {"figure", "table"}:
            for tag in candidates:
                if any(parent is scope for parent in (tag, *tag.parents)):
                    return tag
    page = pages.of(reference)
    return next((tag for tag in candidates if pages.of(tag) == page), candidates[0])


def _remove_dead_links(soup: BeautifulSoup, pages: _Pages) -> list[ReferenceRepair]:
    targets = name_anchors(soup)
    repairs: list[ReferenceRepair] = []
    for link in soup.find_all("a", href=True):
        target = _text(link, "href")
        if not target.startswith("#") or target[1:] in targets:
            continue
        repairs.append(
            ReferenceRepair("dead_link_removed", pages.of(link), _excerpt(link))
        )
        _drop_note_role(link)
        for attribute in ("href", "name", "rel", "target"):
            link.attrs.pop(attribute, None)
        if link.attrs:
            link.name = "span"
        else:
            link.unwrap()
    return repairs


def _release_false_note_references(
    soup: BeautifulSoup, pages: _Pages
) -> list[ReferenceRepair]:
    targets = {_text(tag, "id"): tag for tag in soup.find_all(id=True)}
    repairs: list[ReferenceRepair] = []
    for reference in soup.find_all(is_doc_noteref):
        href = _text(reference, "href")
        note = targets.get(href[1:]) if href.startswith("#") else None
        if (
            note is not None
            and is_doc_endnote(note)
            and note.get_text(strip=True)
            and reference.get_text(strip=True)
        ):
            continue
        _drop_note_role(reference)
        repairs.append(
            ReferenceRepair(
                "note_reference_released", pages.of(reference), _excerpt(reference)
            )
        )
    return repairs


def _drop_note_role(tag: Tag) -> None:
    for attribute, name in (
        ("role", "doc-noteref"),
        ("epub:type", "noteref"),
        ("class", "footnote-ref"),
    ):
        _remove_tokens(tag, attribute, {name})


_BLOCKS: tuple[
    tuple[str, frozenset[str], int | None, Callable[[BeautifulSoup], Sequence[str]]],
    ...,
] = (
    (
        "source_toc_released",
        frozenset({"source-toc"}),
        None,
        diagnose_source_toc_blocks,
    ),
    (
        "image_description_released",
        frozenset(
            {IMAGE_ALT_CLASS, IMAGE_DESCRIPTION_CLASS, IMAGE_DESCRIPTION_LINK_CLASS}
        ),
        MAX_IMAGE_DESCRIPTIONS,
        diagnose_image_descriptions,
    ),
    (
        "diagram_released",
        frozenset({DIAGRAM_CLASS, TEMPLATE_CLASS, LABELS_CLASS}),
        MAX_DIAGRAMS,
        diagnose_mermaid_diagrams,
    ),
)


def _release_invalid_blocks(
    soup: BeautifulSoup, pages: _Pages
) -> list[ReferenceRepair]:
    """Keep a marked block that breaks its own rules as ordinary content."""

    repairs: list[ReferenceRepair] = []
    for code, markers, limit, diagnose in _BLOCKS:
        for release_all in (False, True):
            if not diagnose(soup):
                break
            valid = 0
            for block in _marked_blocks(soup, markers):
                if (
                    not release_all
                    and (limit is None or valid < limit)
                    and not diagnose(BeautifulSoup(str(block), "html.parser"))
                ):
                    valid += 1
                    continue
                for tag in (block, *block.find_all(True)):
                    _remove_tokens(tag, "class", markers)
                repairs.append(ReferenceRepair(code, pages.of(block), _excerpt(block)))
    return repairs


def _marked_blocks(soup: BeautifulSoup, markers: frozenset[str]) -> list[Tag]:
    """Return each figure that holds a marker, or the marked element itself."""

    blocks: dict[int, Tag] = {}
    for tag in soup.find_all(True):
        if markers & set(_text(tag, "class").split()):
            block = tag if tag.name == "figure" else tag.find_parent("figure") or tag
            blocks.setdefault(id(block), block)
    return list(blocks.values())


def _remove_tokens(tag: Tag, attribute: str, names: Iterable[str]) -> None:
    tokens = _text(tag, attribute).split()
    kept = [token for token in tokens if token not in names]
    if not kept:
        tag.attrs.pop(attribute, None)
    elif len(kept) < len(tokens):
        tag[attribute] = (
            AttributeValueList(kept) if attribute == "class" else " ".join(kept)
        )


def _has_content_before(tag: Tag) -> bool:
    return any(
        bool(node.find("img") or node.name == "img" or node.get_text(strip=True))
        if isinstance(node, Tag)
        else bool(str(node).strip())
        for node in tag.previous_siblings
    )


def _is_page_marker(tag: Tag) -> bool:
    return _has_class(tag, "pagebreak") and _text(tag, "id").startswith("doc-page-")


def _has_class(tag: Tag, name: str) -> bool:
    return name in _text(tag, "class").split()


def _text(tag: Tag, attribute: str) -> str:
    value = tag.get(attribute)
    return " ".join(value) if isinstance(value, list) else str(value or "")


def _excerpt(tag: Tag) -> str:
    return readable_excerpt(tag.get_text(" ", strip=True))


def readable_excerpt(value: str) -> str:
    """Return a short text that an issue report accepts."""

    text = " ".join(value.split())
    return "".join(
        character
        for character in text[:MAX_EXCERPT_CHARS]
        if unicodedata.category(character) not in {"Cc", "Cs"}
    )
