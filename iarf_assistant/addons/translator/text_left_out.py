"""Say when a large part of a document would stay untranslated.

A quotation in another language stays as it is, and so does hidden text. When
that is much of the document, its markup is usually wrong, and nobody would
notice before reading the finished translation.
"""

from __future__ import annotations

from bisect import bisect_right
from collections import Counter
from dataclasses import dataclass
from html import unescape

from carlina.core.language import language_name

from .block_contract import CoverageEntry, TranslationSourcePlan
from .source_plan_corrections import corrected_exclusions

TEXT_LEFT_OUT_SETTING = "text_left_out"
_NOTABLE_PERCENT = 10
_REASONS = {
    "foreign-language": (
        "is marked as a language other than {language}",
        (
            'If the marks are wrong, create a new translation with "und" (unknown) as '
            "the source language. It translates all text."
        ),
    ),
    "hidden-or-nonprose": (
        "is hidden in the document",
        "If readers should see it, correct the document and create a new translation.",
    ),
    "literal-element": (
        "is marked as code or as preformatted text",
        "If it is prose or verse, correct the document and create a new translation.",
    ),
}


@dataclass(frozen=True, slots=True)
class TextLeftOut:
    """The share of the text that stays as it is, and the main reason.

    It never quotes the text: project settings are not encrypted, and a book is.
    """

    reason: str
    percent: int
    message: str

    def to_dict(self) -> dict[str, object]:
        return {
            "reason": self.reason,
            "percent": self.percent,
            "message": self.message,
        }


def _size(plan: TranslationSourcePlan, entry: CoverageEntry) -> int:
    text = unescape(plan.snapshot.output_html[entry.raw_start : entry.raw_end])
    return sum(not character.isspace() for character in text)


def text_left_out(plan: TranslationSourcePlan) -> TextLeftOut | None:
    """Return the main reason why much of the text has no block, if it has none."""

    removed = corrected_exclusions(plan)
    starts = [start for start, _end, _kept in removed]
    sizes: Counter[str] = Counter()
    for entry in plan.coverage.entries:
        if entry.kind not in {"text", "entity"}:
            continue
        # A passage that the owner took out is not in the translation at all.
        before = bisect_right(starts, entry.raw_start)
        if not before or removed[before - 1][1] <= entry.raw_start:
            sizes[entry.policy_code] += _size(plan, entry)
    left_out = sum(sizes[reason] for reason in _REASONS)
    share = 100 * left_out / max(1, sizes.total())
    if share < _NOTABLE_PERCENT:
        return None
    percent = round(share)
    reason = max(_REASONS, key=lambda reason: sizes[reason])
    what, advice = _REASONS[reason]
    what = what.format(language=language_name(plan.source_language))
    if sizes[reason] == left_out:
        message = (
            f"About {percent} % of the text {what}, so it would stay untranslated."
        )
    else:
        message = (
            f"About {percent} % of the text would stay untranslated, mainly because "
            f"it {what}."
        )
    return TextLeftOut(reason, percent, f"{message} {advice}")


__all__ = ["TEXT_LEFT_OUT_SETTING", "TextLeftOut", "text_left_out"]
