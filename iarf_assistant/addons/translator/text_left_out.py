"""Say when a large part of a document would stay untranslated.

A quotation in another language stays as it is, and so does hidden text. When
that is much of the document, its markup is usually wrong, and nobody would
notice before reading the finished translation.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from html import unescape

from carlina.core.language import language_name

from .block_contract import CoverageEntry, TranslationSourcePlan

TEXT_LEFT_OUT_SETTING = "text_left_out"
_NOTABLE_PERCENT = 10
_REASONS = {
    "foreign-language": (
        "is marked as a language other than {language}, so it would stay untranslated",
        (
            'If the marks are wrong, create a new translation with "und" (unknown) as '
            "the source language. It translates all text."
        ),
    ),
    "hidden-or-nonprose": (
        "is hidden in the document, so it would stay untranslated",
        "If readers should see it, correct the document and create a new translation.",
    ),
    "literal-element": (
        "is marked as code or as preformatted text, so it would stay untranslated",
        "If it is prose or verse, correct the document and create a new translation.",
    ),
}


@dataclass(frozen=True, slots=True)
class TextLeftOut:
    """The share of the text that stays as it is, and why.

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

    sizes: Counter[str] = Counter()
    for entry in plan.coverage.entries:
        if entry.kind in {"text", "entity"}:
            sizes[entry.policy_code] += _size(plan, entry)
    reason = max(_REASONS, key=lambda reason: sizes[reason])
    share = 100 * sizes[reason] / max(1, sizes.total())
    if share < _NOTABLE_PERCENT:
        return None
    percent = round(share)
    what, advice = _REASONS[reason]
    what = what.format(language=language_name(plan.source_language))
    return TextLeftOut(
        reason,
        percent,
        f"About {percent} % of the text {what}. {advice}",
    )


__all__ = ["TEXT_LEFT_OUT_SETTING", "TextLeftOut", "text_left_out"]
