"""Tell which links are note references, and which elements are notes.

Word processors, EPUB 2 and older HTML often mark only one end of the pair, or
give nothing but a class. Here the other end gets its mark, so that the notes of
such a book stay notes in the document, in every export and in a translation.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from urllib.parse import unquote

from bs4 import BeautifulSoup, Tag

# Where an importer sends a link whose target is not in the book. No heading is
# ever given an id with a colon.
MISSING_TARGET = "#carlina:missing"
_REFERENCE_CLASS = "footnote-ref"
_NOTE_ROLES = frozenset({"doc-endnote", "doc-footnote"})
_NOTE_TYPES = frozenset({"endnote", "footnote"})
# What can be a note, and what stands at its beginning to carry only its id.
_NOTE_BLOCKS = frozenset({"aside", "dd", "div", "li", "p"})
_ANCHORS = frozenset({"a", "b", "em", "i", "small", "span", "strong", "sub", "sup"})
_WHOLE_NOTES = frozenset({"aside", "dd", "li"})


def _tokens(tag: Tag, attribute: str) -> set[str]:
    """Read an attribute that the parser gives as a list and we write as text."""

    value = tag.get(attribute)
    text = " ".join(value) if isinstance(value, list) else str(value or "")
    return set(text.split() if attribute == "class" else text.casefold().split())


def _declares_reference(tag: Tag) -> bool:
    return "doc-noteref" in _tokens(tag, "role") or "noteref" in _tokens(
        tag, "epub:type"
    )


def is_doc_noteref(tag: Tag) -> bool:
    return _declares_reference(tag) or _REFERENCE_CLASS in _tokens(tag, "class")


def _declares_note(tag: Tag) -> bool:
    return bool(
        _tokens(tag, "role") & _NOTE_ROLES or _tokens(tag, "epub:type") & _NOTE_TYPES
    )


def is_doc_endnote(tag: Tag) -> bool:
    return _declares_note(tag) or "footnote" in _tokens(tag, "class")


def settle_note_marks(soup: BeautifulSoup, *, imported: bool = False) -> None:
    """Mark the note that a reference leads to, if nothing marks it yet.

    A reference known only by its class is a hint. If it leads to nothing that
    can be a note, it becomes an ordinary link. A reference that declares itself
    is trusted only in an ``imported`` document: in a page that a model has read
    it must lead to a note that is marked, which shows mistakes.
    """

    targets: dict[str, Tag] = {}
    for tag in soup.find_all(id=True):
        targets.setdefault(str(tag["id"]), tag)
    references = soup.find_all(is_doc_noteref)
    for reference in references:
        _spell_target_like_its_id(reference, targets)
    named = {_target_id(reference) for reference in references}
    unresolved: list[Tag] = []
    for reference in references:
        declared = _declares_reference(reference)
        target = targets.get(_target_id(reference))
        if not imported and (
            declared or (target is not None and is_doc_endnote(target))
        ):
            # Both ends are known, or the checks have to judge them as they are.
            continue
        note = _note_of(reference, targets, named)
        if note is not None:
            if not _declares_note(note):
                note["role"] = "doc-endnote"
            if not declared:
                reference["role"] = "doc-noteref"
        elif not declared:
            unresolved.append(reference)
    for reference in unresolved:
        # Another reference may have shown since that its target is a note.
        if _note_of(reference, targets, named) is not None:
            reference["role"] = "doc-noteref"
        else:
            _drop_reference_class(reference)


def prepare_imported_references(soup: BeautifulSoup) -> None:
    """Give the links and notes of an imported document the form the checks expect."""

    targets = name_anchors(soup)
    for link in soup.find_all("a", href=True):
        _spell_target_like_its_id(link, targets)
    settle_note_marks(soup, imported=True)


def name_anchors(root: Tag) -> set[str]:
    """Give ``<a name>``, as older books mark a place, an id; return all ids."""

    targets = {str(tag["id"]) for tag in root.find_all(id=True)}
    for anchor in root.find_all("a", attrs={"name": True}):
        name = str(anchor["name"])
        if name and name not in targets and not anchor.get("id"):
            anchor["id"] = name
            targets.add(name)
    return targets


def _spell_target_like_its_id(link: Tag, targets: Collection[str]) -> None:
    """Undo percent signs in a link; an id never holds any."""

    target = _target_id(link)
    if target not in targets and unquote(target) in targets:
        link["href"] = f"#{unquote(target)}"


def _target_id(reference: Tag) -> str:
    href = str(reference.get("href") or "").strip()
    return href[1:] if href.startswith("#") else ""


def _note_of(
    reference: Tag, targets: Mapping[str, Tag], named: Collection[str]
) -> Tag | None:
    identifier = _target_id(reference)
    target = targets.get(identifier)
    if target is None or not reference.get_text(strip=True):
        return None
    if is_doc_endnote(target):
        return target if target.get_text(strip=True) else None
    note = _enclosing_note(target, identifier, named)
    if (
        note is None
        or not note.get_text(strip=True)
        or any(parent is note for parent in reference.parents)
    ):
        return None
    if note is not target:
        if note.get("id"):
            reference["href"] = f"#{note['id']}"
        else:
            # Everything that led to the anchor leads to the whole note now.
            note["id"] = identifier
            del target["id"]
    return note


def _enclosing_note(target: Tag, identifier: str, named: Collection[str]) -> Tag | None:
    """Return the block that an id stands for, but never a group of notes."""

    for parent in target.parents:
        if is_doc_endnote(parent):
            return None if _holds_other_notes(parent, identifier, named) else parent
    block: Tag | None = target
    while block is not None and block.name in _ANCHORS:
        block = block.parent
    if block is None or block.name not in _NOTE_BLOCKS:
        return None
    if block is not target or block.name == "p":
        whole = block.parent
        if (
            whole is not None
            and whole.name in _WHOLE_NOTES
            and not any(
                isinstance(before, Tag) or str(before).strip()
                for before in block.previous_siblings
            )
            and not _holds_other_notes(whole, identifier, named)
        ):
            block = whole
    return None if _holds_other_notes(block, identifier, named) else block


def _holds_other_notes(block: Tag, identifier: str, named: Collection[str]) -> bool:
    return block.find(is_doc_endnote) is not None or any(
        str(tag["id"]) != identifier and str(tag["id"]) in named
        for tag in block.find_all(id=True)
    )


def _drop_reference_class(reference: Tag) -> None:
    value = reference.get("class")
    names = value if isinstance(value, list) else str(value or "").split()
    kept = [name for name in names if name != _REFERENCE_CLASS]
    if kept:
        reference["class"] = " ".join(kept)
    else:
        del reference["class"]
