"""Say what an agent can do about a refusal, in one sentence and without book text."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field, replace

from ...core.mcp_tool_runtime import McpToolRuntime

_CHANGED = "It changed since you read it. Read it again and send the current version."
_BY_CODE = {
    "glossary-concept-exists": (
        "Another concept already holds this term in this sense. Send the batch without "
        "the entry, with that concept_id and expected_revision to change it, or with "
        "another sense for another meaning."
    ),
    "glossary-concept-owner": (
        "The concept_id is not part of this project's active source plan. Read the "
        "glossary for the current ids."
    ),
    "glossary-do-not-translate": (
        "With kind=do_not_translate the target_term must equal the source_term."
    ),
    "glossary-human-locked": (
        "The owner locked this term. Send the batch without the entry, or give another "
        "meaning its own sense."
    ),
    "glossary-occurrence-limit": "The quote is too common. Quote a longer passage.",
    "glossary-occurrence-owner": (
        "A block_id of the occurrences is not part of the active source plan. Read the "
        "outline for the current ids."
    ),
    "glossary-occurrence-range": (
        "The occurrence_index is larger than the number of times the quote stands in "
        "the block. Count from 1."
    ),
    "glossary-proposal-parameters": (
        "Send 1 to 32 entries, an idempotency_key of at most 160 characters and a "
        "provenance of at most 1,000."
    ),
    "glossary-quote-ambiguous": (
        "The quote stands more than once in its block. Add occurrence_index, counted "
        "from 1, or quote a longer passage."
    ),
    "glossary-quote-not-found": (
        "The quote does not stand in the block. Copy it exactly from the source text, "
        "with its spaces and punctuation."
    ),
    "glossary-revision-conflict": (
        "A new term needs expected_revision 0 and no concept_id; a change needs the "
        "concept_id, once per batch, and its current revision."
    ),
    "note-anchor-missing": (
        "The phrase does not stand in the text, or not that often. Copy it exactly, "
        "with its spaces and punctuation."
    ),
    "note-target-missing": "The block has no translation yet, so a note cannot refer to it.",
    "retranslation-await-external": (
        "The request waits for research. Submit a dossier for its blocks with "
        "carlina_translator_research_dossier_submit, then start it again with "
        "research_dossier_revision_id."
    ),
    "retranslation-dossier": (
        "The dossier has to belong to this project's active source plan and to cover "
        "the blocks that you start."
    ),
    "retranslation-missing": (
        "The project has no such request. Read carlina_translator_get for the open ones."
    ),
    "retranslation-operation-conflict": (
        "A run for this request is still going on. Read carlina_translator_get."
    ),
    "retranslation-recovery-conflict": (
        "The run of this request has ended and left nothing to go on with. The owner "
        "has to close it and ask again in the workspace."
    ),
    "retranslation-source-plan-conflict": (
        "The units of the project changed after this request. The owner has to ask "
        "again in the workspace."
    ),
    "retranslation-terminal": "This request is closed already.",
    "review-block-ids-invalid": (
        "Give a list of different block ids, no more than the tool allows in one call."
    ),
    "review-block-not-found": (
        "A block id is not part of the active source plan. Read the outline for the "
        "current ids."
    ),
    "review-coverage-block": (
        "Each block of the active source plan may stand once in a batch. Read the "
        "outline for the current ids."
    ),
    "review-coverage-entries": "Send 1 to 100 entries.",
    "review-coverage-entry": (
        "An entry has exactly block_id, expected_target_version, scope and "
        "source_anchor_ids. The version is a whole number from 1."
    ),
    "review-coverage-scope": "The scope is block or anchors.",
    "review-coverage-source-anchors": (
        "With scope=block send an empty list of source_anchor_ids; with scope=anchors "
        "list anchors of that block, each once."
    ),
    "review-coverage-target-missing": (
        "The block has no translation yet. Send the batch without it."
    ),
    "review-coverage-target-version": (
        "The translation changed since you read it. Read the block again, then send its "
        "current version."
    ),
    "review-cursor-invalid": "Send next_cursor exactly as the last answer gave it.",
    "review-cursor-mismatch": (
        "The text, its review or the question changed since this cursor was given; your "
        "own edits count as well. Start again without a cursor. When you fetch a range, "
        "set order_start to the first block that you have not read."
    ),
    "review-range-invalid": (
        "order_start and order_end count blocks from 1 and may not go past the last one."
    ),
    "review-regex-timeout": "The pattern takes too long. Make it simpler.",
    "review-result-too-large": "Ask for fewer blocks, or for fewer fields.",
    "review-search-too-broad": "The query has too many hits. Make it more exact.",
    "review-selector-required": "Send either block_ids, or order_start and order_end.",
    "source-plan-active-conflict": (
        "The project has another source plan now. Read the project for the current "
        "source_plan_id and use block ids of that plan."
    ),
    "target-version-conflict": _CHANGED,
}
_BY_ENDING = (
    (
        "-idempotency-conflict",
        "This idempotency_key belongs to a different request. Use a new key.",
    ),
    ("-version-conflict", _CHANGED),
)


class TranslatorRefusal(Exception):
    """A refusal without a detail of its own, together with the advice for its code."""

    def __init__(self, code: str, detail: str, *, retryable: bool) -> None:
        super().__init__(code)
        self.code = code
        self.detail = detail
        self.retryable = retryable


@dataclass(slots=True)
class EntryFailures:
    """Collect what is wrong with the entries of one batch before refusing it.

    An agent reads at most 4,096 characters, and a batch has up to 100 entries: say
    about an entry only what its sender does not know.
    """

    places: dict[str, list[str]] = field(default_factory=dict[str, list[str]])

    def add(self, code: str, index: int, about: str = "") -> None:
        place = f"{index + 1} ({about})" if about else str(index + 1)
        self.places.setdefault(code, []).append(place)

    def __bool__(self) -> bool:
        return bool(self.places)

    @property
    def code(self) -> str:
        return next(iter(self.places))

    @property
    def detail(self) -> str:
        parts = ["Nothing was saved."]
        for code, places in self.places.items():
            listed = f"Entr{'y' if len(places) == 1 else 'ies'} {', '.join(places)}"
            name = "" if code == self.code else f" {code}."
            parts.append(f"{listed}:{name} {advice(code)}".rstrip())
        return " ".join(parts)


def advice(code: str) -> str:
    """Return what to do about a code, or nothing if only the code is known."""

    if code in _BY_CODE:
        return _BY_CODE[code]
    return next((text for ending, text in _BY_ENDING if code.endswith(ending)), "")


def with_advice(runtime: McpToolRuntime) -> McpToolRuntime:
    """Let every Translator tool explain the codes that come without a detail."""

    return replace(runtime, failure=_explaining(runtime.failure))


def _explaining(
    failure: Callable[[BaseException], Exception],
) -> Callable[[BaseException], Exception]:
    def explained(error: BaseException) -> Exception:
        code = getattr(error, "code", None)
        if getattr(error, "detail", "") or not isinstance(code, str):
            return failure(error)
        text = advice(code)
        if not text:
            return failure(error)
        retryable = getattr(error, "retryable", False) is True
        return failure(TranslatorRefusal(code, text, retryable=retryable))

    return explained


__all__ = ["EntryFailures", "TranslatorRefusal", "advice", "with_advice"]
