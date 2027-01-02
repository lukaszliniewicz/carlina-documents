"""Say why a document could not be exported, and what helps.

An export runs in a worker, far from the person or the agent who asked for it.
Its reasons are a fixed list of codes and sentences, so that an answer names the
problem and the element, but never repeats a word of the document or a path.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass


class ExportContentError(ValueError):
    """The document holds something that the chosen format cannot."""

    def __init__(self, code: str, message: str, *, target: str = "") -> None:
        super().__init__(message)
        self.code = code
        self.target = target


class ExportImageMissingError(FileNotFoundError):
    """An image of the document is not where it should be."""

    code = "image-missing"


@dataclass(frozen=True, slots=True)
class ExportProblem:
    """A reason with its sentence, and the id of the element it concerns."""

    code: str
    message: str
    target: str = ""

    @property
    def text(self) -> str:
        """The sentence for a reader, with the element."""

        return (
            f"{self.message} Element: {self.target}." if self.target else self.message
        )


_EDIT = " Correct it in the document, then export again."
_AUTOMATIC_IMAGES = ' Choose the automatic image format ("auto").'
_ADVICE = {
    # Something in the document.
    "epub-source-invalid": "The document has links, notes or ids that do not fit."
    + _EDIT,
    "cover-ambiguous": "More than one image is marked as the cover." + _EDIT,
    "diagram-not-drawn": "A diagram could not be drawn." + _EDIT,
    "id-duplicate": "Two elements have the same id." + _EDIT,
    "image-invalid": "An image cannot be read or has no source." + _EDIT,
    "image-missing": "An image file of the document is missing." + _EDIT,
    "image-remote": "An image is only linked from the internet, not stored." + _EDIT,
    "image-too-large": "An image is too large for this format." + _EDIT,
    "image-unsupported": "An image has a format that an EPUB cannot hold." + _EDIT,
    "link-target-missing": "A link leads to a place that does not exist." + _EDIT,
    "link-unsupported": "A link has an address that an EPUB cannot hold." + _EDIT,
    "relationship-across-files": (
        "A table or an image refers to text in another chapter." + _EDIT
    ),
    # The chosen image format.
    "image-not-convertible": (
        "An image cannot be converted to the chosen format without damage."
        + _AUTOMATIC_IMAGES
    ),
    "image-encoder-unavailable": (
        "This installation cannot make images in the chosen format." + _AUTOMATIC_IMAGES
    ),
    # Something changed between the request and the export.
    "document-changed": (
        "The text changed before the export began. Read the current revision and "
        "export again with a new idempotency_key."
    ),
    "epub-review-stale": (
        "The text or the EPUB choices changed after the review. Run the EPUB "
        "preflight again and export with its review_hash."
    ),
    "epub-review-required": (
        "This layout needs a review first. Run the EPUB preflight and export with "
        "its review_hash."
    ),
    "numbering-export-revision-conflict": (
        "The numbering changed before the export began. Export again with a new "
        "idempotency_key."
    ),
    "review-coverage-export-snapshot": (
        "The record of the review could not be used. Read the review coverage and "
        "export again with a new idempotency_key."
    ),
    "review-coverage-export-stale": (
        "The translation or its review changed before the export began. Read the "
        "review coverage and export again with a new idempotency_key."
    ),
    # The translation.
    "target-incomplete": (
        "Some blocks have no translation yet. Translate them, then export again."
    ),
    "target-tampered": (
        "A stored translation no longer matches its block. Save the blocks that the "
        "workspace marks as damaged again, then export."
    ),
    # Programs that make the files.
    "docx-not-made": "The Word file could not be made from this document." + _EDIT,
    "semantic-export-resources": (
        "The document has more pictures than one export can hold. Split it into "
        "smaller projects, then export each."
    ),
    "epub-not-valid": (
        "The finished EPUB did not pass its check. Run the EPUB preflight, which "
        "lists what to correct."
    ),
    "epubcheck-rejected": (
        "EPUBCheck, which this installation requires, rejected the finished book. "
        "Its report is in the application log. Use version 5.3.0, because 5.4.0 "
        "rejects valid headings of the contents list."
    ),
    "export-unavailable": "This installation cannot make files of that format.",
    "pdf-not-made": "The PDF file could not be made from this document." + _EDIT,
    "pdf-text-missing": (
        "Part of the text did not fit on the pages of the PDF. Export to Word, EPUB "
        "or HTML."
    ),
}
# Codes of the separate exporters, and the reason that each one stands for.
_SAME_AS = {
    "document-export-pdf-conversion-failed": "pdf-not-made",
    "document-export-pdf-diagram-projection": "diagram-not-drawn",
    "document-export-pdf-image-invalid": "image-invalid",
    "document-export-pdf-image-size": "image-too-large",
    "document-export-pdf-image-unavailable": "image-missing",
    "document-export-pdf-text-missing": "pdf-text-missing",
    "document-export-pdf-unavailable": "export-unavailable",
    "document-export-template-unavailable": "export-unavailable",
    "review-export-stale": "review-coverage-export-stale",
    "semantic-export-cover-source": "image-missing",
    "semantic-export-cover-source-changed": "document-changed",
    "semantic-export-docx-conversion-failed": "docx-not-made",
    "semantic-export-docx-unavailable": "export-unavailable",
    "semantic-export-epub-validation-failed": "epub-not-valid",
    "semantic-export-epubcheck-failed": "epubcheck-rejected",
    "semantic-export-html-resource-media": "image-unsupported",
    "semantic-export-pdf-conversion-failed": "pdf-not-made",
    "semantic-export-pdf-unavailable": "export-unavailable",
    "semantic-export-resource-changed": "document-changed",
    "semantic-export-resource-media": "image-unsupported",
    "semantic-export-resource-not-found": "image-missing",
    "semantic-export-resource-unavailable": "image-missing",
}
_TARGET_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.:-]{0,127}")


# What a finished export says about parts it could not set.
_WARNINGS = {
    "character-not-printed": (
        "The fonts of the PDF have no sign for some characters, which are empty "
        "boxes now."
    ),
    "equation-not-converted": (
        "Some equations could not be converted and keep their LaTeX source. "
        "Correct them in the document, then export again."
    ),
    "equation-not-drawn": (
        "A PDF made here shows equations as LaTeX source. Export to Word, EPUB or "
        "HTML for set equations."
    ),
    "image-left-out": (
        "Some images are missing or cannot be read. The file has their descriptions "
        "in their place."
    ),
}


def export_warnings(counts: Mapping[str, int]) -> list[dict[str, object]]:
    """Return one warning with its count for each known code."""

    return [
        {"code": code, "count": count, "message": _WARNINGS[code]}
        for code, count in sorted(counts.items())
        if code in _WARNINGS and count > 0
    ]


def export_problem(error: BaseException) -> ExportProblem | None:
    """Name the reason of a failed export, if it is one of those listed here."""

    return known_problem(
        getattr(error, "code", None) or str(error), getattr(error, "target", "")
    )


def explained(error: BaseException, otherwise: str) -> str:
    """Return a sentence for the reason of a refusal, or the given one."""

    problem = export_problem(error)
    if problem is None:
        return otherwise
    return f"{problem.text} {getattr(error, 'detail', '')}".strip()


def known_problem(code: object, target: object = "") -> ExportProblem | None:
    """Return the sentence for a code of an export."""

    name = _SAME_AS.get(str(code), str(code))
    message = _ADVICE.get(name)
    if message is None:
        return None
    element = str(target or "")
    return ExportProblem(
        name, message, element if _TARGET_RE.fullmatch(element) else ""
    )


__all__ = [
    "ExportContentError",
    "ExportImageMissingError",
    "ExportProblem",
    "explained",
    "export_problem",
    "export_warnings",
    "known_problem",
]
