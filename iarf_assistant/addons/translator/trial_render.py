"""Assemble a document from its own source text, as a trial of the export.

Only the finished translation of a whole book used to show that a document
cannot be put together again. The same renderer with the source text in place
of a translation shows it before any work is done.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from urllib.parse import unquote

from bs4 import BeautifulSoup, Tag

from .block_contract import (
    TranslationBlock,
    TranslationSourcePlan,
)
from .compact_markup import source_candidate
from .source_indexes import shared_source_indexes
from .target_contract import TargetBlockCandidate, structural_fingerprint
from .target_rendering import (
    overlapping_blocks,
    render_target_block_fragment,
    render_target_document,
)

EXPORT_PROBLEM_SETTING = "export_problem"
_TRIAL_ID = "trial"
_LANGUAGE = "und"
_MAX_BLOCKS = 20
_RENDER_ERRORS = (TypeError, ValueError, KeyError, AttributeError)
_MESSAGES = {
    "target-document-block-overlap": (
        "A block has text both before and after another block inside it, and the "
        "export cannot place its translation around that block."
    ),
    "target-document-id-duplicate": "Two elements would have the same id.",
    "target-document-markup": "An element would be opened and never closed.",
    "target-document-note-empty": (
        "A note mark has no text, or the note that it leads to is empty."
    ),
    "target-document-root": "Nothing would be left in the body of the document.",
    "target-document-size": "The document is too large to export.",
    "target-document-url": "A link or image has an address that an export cannot hold.",
    "target-document-validation": (
        "A link, a note reference or a description would point to something that "
        "is not there."
    ),
}
_OTHER_MESSAGE = "The document could not be put together again from its blocks."


def assembly_message(code: str) -> str:
    """Say in plain words why a document could not be assembled."""

    return _MESSAGES.get(code, _OTHER_MESSAGE)


@dataclass(frozen=True, slots=True)
class ExportProblem:
    """Why a document cannot be exported, and the blocks it concerns."""

    code: str
    block_orders: tuple[int, ...] = ()

    @property
    def message(self) -> str:
        return assembly_message(self.code)

    def to_dict(self) -> dict[str, object]:
        return {
            "code": self.code,
            "message": self.message,
            "blocks": list(self.block_orders),
        }


def _echo(plan: TranslationSourcePlan, block: TranslationBlock) -> TargetBlockCandidate:
    parts, attributes = source_candidate(block)
    return TargetBlockCandidate(
        source_plan_id=_TRIAL_ID,
        source_plan_hash=plan.plan_hash,
        block_id=block.id,
        structural_fingerprint=structural_fingerprint(plan, block),
        parts=parts,
        lexical_attributes=attributes,
    )


def _problem(error: Exception, blocks: tuple[TranslationBlock, ...]) -> ExportProblem:
    code = getattr(error, "code", None)
    return ExportProblem(
        code if isinstance(code, str) else "target-document-markup",
        tuple(block.order for block in blocks[:_MAX_BLOCKS]),
    )


def block_problem(
    plan: TranslationSourcePlan, block: TranslationBlock
) -> ExportProblem | None:
    """Try one block on its own, as a saved translation of it is rendered."""

    try:
        render_target_block_fragment(
            plan, _TRIAL_ID, block, _echo(plan, block), target_language=_LANGUAGE
        )
    except _RENDER_ERRORS as error:
        return _problem(error, (block,))
    return None


def source_as_translation(plan: TranslationSourcePlan) -> str:
    """Assemble the document of a translation that changes no word."""

    with shared_source_indexes(plan):
        candidates: Mapping[str, TargetBlockCandidate] = {
            block.id: _echo(plan, block) for block in plan.blocks
        }
        return render_target_document(
            plan, _TRIAL_ID, candidates, target_language=_LANGUAGE
        )


def _declares_mark(tag: Tag) -> bool:
    return (
        str(tag.get("role") or "").casefold() == "doc-noteref"
        or "noteref" in str(tag.get("epub:type") or "").casefold().split()
    )


def _has_empty_note(document: str) -> bool:
    """Look for what the exporter refuses, although the document is whole."""

    soup = BeautifulSoup(document, "html.parser")
    targets = {str(tag["id"]): tag for tag in soup.find_all(id=True)}
    for mark in soup.find_all(
        lambda tag: _declares_mark(tag) or "footnote-ref" in (tag.get("class") or [])
    ):
        note = targets.get(unquote(str(mark.get("href") or "").strip()[1:]))
        if note is None and not _declares_mark(mark):
            continue
        if not mark.get_text(" ", strip=True) or (
            note is not None and not note.get_text(" ", strip=True)
        ):
            return True
    return False


def export_problem(plan: TranslationSourcePlan) -> ExportProblem | None:
    """Return what would stop the export of this document, or ``None``."""

    with shared_source_indexes(plan):
        try:
            if _has_empty_note(source_as_translation(plan)):
                return ExportProblem("target-document-note-empty")
        except _RENDER_ERRORS as error:
            if getattr(error, "code", None) == "target-document-block-overlap":
                return _problem(error, overlapping_blocks(plan))
            for block in plan.blocks:
                problem = block_problem(plan, block)
                if problem is not None:
                    return problem
            return _problem(error, ())
    return None


__all__ = [
    "EXPORT_PROBLEM_SETTING",
    "ExportProblem",
    "assembly_message",
    "block_problem",
    "export_problem",
    "source_as_translation",
]
