"""Rules for the files handed to a reader.

Note markup gets current publishing accessibility semantics, and Word files lose
local picture paths. Only exports change: stored source, revisions and note
identities remain intact, and EPUB types still identify the targets.
"""

# ruff: noqa: RUF001
from __future__ import annotations

import io
import re
import zipfile
from collections import Counter
from dataclasses import dataclass
from itertools import takewhile

from bs4 import BeautifulSoup, Tag

from .diagram_rendering import project_diagrams_html

_PICTURE_WITHOUT_SOURCE = re.compile(r"<img\b(?![^>]*\ssrc=\"[^\"])")

# Words that an export adds to a translated book, by its language: a note mark,
# the label before a note, its references, the alternative text of a cover and the
# line above the translators on a generated one.
_READER_LABELS = {  # Punctuation of the language it names.
    "en": (
        "Translator note",
        "Translator’s note: ",
        "References: ",
        "Cover",
        "Translated by",
    ),
    "pl": (
        "Przypis tłumacza",
        "Przypis tłumacza: ",
        "Źródła: ",
        "Okładka",
        "Przekład",
    ),
    "de": (
        "Anmerkung der Übersetzung",
        "Anmerkung der Übersetzung: ",
        "Quellen: ",
        "Umschlag",
        "Übersetzung",
    ),
    "fr": (
        "Note de traduction",
        "Note de traduction : ",
        "Références : ",
        "Couverture",
        "Traduction",
    ),
    "es": (
        "Nota de traducción",
        "Nota de traducción: ",
        "Referencias: ",
        "Cubierta",
        "Traducción",
    ),
    "it": (
        "Nota di traduzione",
        "Nota di traduzione: ",
        "Riferimenti: ",
        "Copertina",
        "Traduzione",
    ),
    "pt": (
        "Nota de tradução",
        "Nota de tradução: ",
        "Referências: ",
        "Capa",
        "Tradução",
    ),
    "nl": (
        "Noot van de vertaler",
        "Noot van de vertaler: ",
        "Bronnen: ",
        "Omslag",
        "Vertaling",
    ),
    "ru": (
        "Примечание переводчика",
        "Примечание переводчика: ",
        "Источники: ",
        "Обложка",
        "Перевод",
    ),
    "uk": (
        "Примітка перекладача",
        "Примітка перекладача: ",
        "Джерела: ",
        "Обкладинка",
        "Переклад",
    ),
    "cs": (
        "Poznámka překladatele",
        "Poznámka překladatele: ",
        "Zdroje: ",
        "Obálka",
        "Překlad",
    ),
    "he": (
        "הערת המתרגם",
        "הערת המתרגם: ",
        "מקורות: ",
        "כריכה",
        "תרגום",
    ),
    "ar": (
        "ملاحظة المترجم",
        "ملاحظة المترجم: ",
        "المراجع: ",
        "الغلاف",
        "ترجمة",
    ),
    "ja": (
        "訳注",
        "訳注：",
        "参考文献：",
        "表紙",
        "翻訳",
    ),
    "zh": (
        "译者注",
        "译者注：",
        "参考资料：",
        "封面",
        "译者",
    ),
    "zh-hant": (
        "譯者註",
        "譯者註：",
        "參考資料：",
        "封面",
        "譯者",
    ),
    "ko": (
        "옮긴이 주",
        "옮긴이 주: ",
        "참고 문헌: ",
        "표지",
        "옮긴이",
    ),
}
_TRADITIONAL_CHINESE = frozenset({"hant", "tw", "hk", "mo"})


@dataclass(frozen=True, slots=True)
class ReaderLabels:
    note: str
    note_prefix: str
    references: str
    cover: str
    translated_by: str
    # "en" when the language of the book has no words here, otherwise empty.
    fallback_language: str


def reader_labels(language: object) -> ReaderLabels:
    """Return the words to add to a book in ``language``, English if unlisted."""

    primary, *rest = str(language or "en").replace("_", "-").lower().split("-")
    # A single letter begins an extension, which says nothing about the script.
    named = set(takewhile(lambda part: len(part) > 1, rest))
    if primary == "zh" and "hans" not in named and _TRADITIONAL_CHINESE & named:
        primary = "zh-hant"
    words = _READER_LABELS.get(primary)
    return ReaderLabels(
        *(words or _READER_LABELS["en"]), fallback_language="" if words else "en"
    )


def describe_missing_pictures(soup: BeautifulSoup) -> int:
    """Put its description in the place of each picture that has no file."""

    missing = [
        image
        for image in soup.find_all("img")
        if not str(image.get("src") or "").strip()
    ]
    for image in missing:
        description = str(image.get("alt") or "").strip()
        place = Tag(name="span", attrs={"id": image["id"]} if image.get("id") else {})
        place.string = f"[{description or '\u2026'}]"
        image.replace_with(place)
    return len(missing)


def finished_page(html: str, problems: Counter[str] | None = None) -> str:
    """Draw the diagrams of a page, then describe the pictures that have no file.

    In this order, because drawing checks that each long description has a picture.
    """

    html = project_diagrams_html(html)
    if not _PICTURE_WITHOUT_SOURCE.search(html):
        return html
    soup = BeautifulSoup(html, "html.parser")
    left_out = describe_missing_pictures(soup)
    if problems is not None:
        problems["image-left-out"] += left_out
    return str(soup)


def _tokens(tag: Tag, attribute: str) -> set[str]:
    value = tag.get(attribute)
    if isinstance(value, list):
        return {str(token) for token in value}
    return set(str(value or "").split())


def _is_note(tag: Tag) -> bool:
    return bool(
        _tokens(tag, "role") & {"doc-endnote", "doc-footnote"}
        or _tokens(tag, "epub:type") & {"endnote", "footnote"}
    )


def _has_own_note_marker(note_item: Tag) -> bool:
    """Recognize an explicit marker or a declared, visibly printed label."""

    for marker in note_item.find_all(class_="footnote-marker"):
        for ancestor in marker.parents:
            if ancestor is note_item:
                return True
            if ancestor.name == "li" or _is_note(ancestor):
                break

    label = note_item.get("data-footnote-label")
    if not isinstance(label, str) or not label.strip():
        return False
    own_text: list[str] = []
    for text in note_item.strings:
        for ancestor in text.parents:
            if ancestor is note_item:
                own_text.append(str(text))
                break
            if ancestor.name in {"li", "ol", "ul", "script", "style"} or _is_note(
                ancestor
            ):
                break
    return bool(
        re.match(
            r"^" + re.escape(label.strip()) + r"[.)]?(?:\s+|$)",
            "".join(own_text).lstrip(),
        )
    )


def _normalize_marked_note_lists(collection: Tag) -> None:
    """Replace printed-marker note lists with explicit non-numbering semantics."""

    for note_list in collection.find_all(["ol", "ul"]):
        items = note_list.find_all("li", recursive=False)
        if not items or not all(
            _is_note(item) and _has_own_note_marker(item) for item in items
        ):
            continue

        note_list.name = "div"
        note_list["role"] = "list"
        for attribute in ("start", "type", "reversed"):
            note_list.attrs.pop(attribute, None)

        for item in items:
            item.name = "div"
            item["role"] = "listitem"
            item.attrs.pop("value", None)


def normalize_export_note_roles(soup: BeautifulSoup) -> None:
    """Retain note links/labels while removing obsolete or redundant roles.

    Labeled notes keep their printed markers. Explicit list/listitem roles on
    neutral wrappers provide list semantics without adding another visible
    numbering sequence. Unmarked native lists keep their own numbering.
    """

    for collection in soup.find_all(True):
        if "doc-endnotes" not in _tokens(collection, "role"):
            continue
        # Legacy Translator groups contain directly adjacent aside targets.
        # Wrap each consecutive run without moving intervening headings/prose.
        note_list: Tag | None = None
        for child in list(collection.children):
            if not isinstance(child, Tag):
                if str(child).strip():
                    note_list = None
                elif note_list is not None:
                    note_list.append(child.extract())
                continue
            if not _is_note(child):
                note_list = None
                continue
            if note_list is None:
                note_list = soup.new_tag("div", role="list")
                child.insert_before(note_list)
            item = soup.new_tag("div", role="listitem")
            item.append(child.extract())
            note_list.append(item)

    for note in soup.find_all(True):
        roles = _tokens(note, "role")
        obsolete = roles & {"doc-endnote"}
        within_collection = any(
            "doc-endnotes" in _tokens(parent, "role") for parent in note.parents
        )
        if within_collection:
            obsolete |= roles & {"doc-footnote"}
        if not obsolete:
            continue
        if not _tokens(note, "epub:type") & {"footnote", "endnote"}:
            note["epub:type"] = " ".join(
                sorted(_tokens(note, "epub:type") | {"footnote"})
            )
        remaining = roles - obsolete
        if remaining:
            note["role"] = " ".join(sorted(remaining))
        else:
            del note["role"]

    for collection in soup.find_all(True):
        if "doc-endnotes" in _tokens(collection, "role"):
            _normalize_marked_note_lists(collection)


# Pandoc writes the source of every picture here: a local path, or a whole data
# URI. Word shows the description on ``wp:docPr``, which holds the real one.
_PICTURE_SOURCE = re.compile(rb'(<pic:cNvPr\b[^>]*?\sdescr=")[^"]*(")')


def without_picture_sources(data: bytes) -> bytes:
    """Return the DOCX with the source of every picture blanked."""

    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        changed: dict[str, bytes] = {}
        for name in archive.namelist():
            if name.startswith("word/") and name.endswith(".xml"):
                member = archive.read(name)
                cleaned = _PICTURE_SOURCE.sub(rb"\1\2", member)
                if cleaned != member:
                    changed[name] = cleaned
        if not changed:
            return data
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w") as updated:
            for entry in archive.infolist():
                updated.writestr(
                    entry, changed.get(entry.filename, archive.read(entry))
                )
    return output.getvalue()
