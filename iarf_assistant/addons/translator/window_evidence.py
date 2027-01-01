"""Choose from the evidence of a whole book what one window needs.

An operation pins its analysis or its research dossier once, for the whole book.
Repeating all of it in every packet costs more than the text to translate, and with
an ordinary list of terms no block fits beside it. Under the frozen policy
``WINDOW_EVIDENCE_POLICY`` a window therefore gets what concerns its own blocks:

* names that occur in its text, or that were noted for one of its blocks;
* terms that the live glossary cannot bring, because nothing in the text resembles
  them or because they have no translation yet; the glossary brings all the others,
  also in an inflected form; and
* from a dossier, what was noted for its blocks, with the references it cites.

What is closest to the text comes first, and what does not fit is counted. What is
said about the book as a whole stays the same in every window, shortened where it is
very long. Nothing is removed from the stored evidence. Operations that were started
without the policy keep the packets they had.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import replace
from typing import Any, NamedTuple, cast

from .block_contract import (
    BlockContractError,
    TranslationSourcePlan,
    canonical_json,
    sha256_text,
)
from .term_matching import InflectedText
from .window_contract import (
    WINDOW_EVIDENCE_POLICY,
    ContextSlot,
    TranslationWindow,
)

TERMINOLOGY_CONTRACT = "analysis-terminology-guidance-v2"
DOSSIER_CONTRACT = "translation-external-research-dossier-v2"
# In characters. All the evidence together stays below half of a usual packet.
MAX_BRIEF = 8_000
MAX_GUIDANCE = 8_000
MAX_NAMES = 6_000
MAX_TERMS = 6_000
# What was noted for the blocks themselves; one note may have 4,000 characters.
MAX_REMARK = 1_000
# One title, name or address of a source that is cited here.
MAX_SOURCE = 200
_ROOM = {
    "allusions": 4_000,
    "annotation_proposals": 4_500,
    "entities": 2_500,
    "references": 1_000,
    "terminology": 2_000,
    "unresolved_questions": 1_000,
}

type Item = dict[str, Any]


class _Window(NamedTuple):
    """The text of a window, and the number that each of its blocks has there."""

    text: InflectedText
    numbers: dict[str, int]

    def noted(self, item: Mapping[str, Any]) -> list[int]:
        """Number the blocks of this window that an item was noted for."""

        links = item.get("source_block_ids") or ()
        return sorted(self.numbers[link] for link in links if link in self.numbers)

    def closeness(self, item: Mapping[str, Any]) -> int | None:
        """Say how certainly a name belongs here: 0 is best, None is not at all."""

        names = (item["name"], *item.get("aliases", ()))
        if self.noted(item):
            return 0
        if any(map(self.text.has, names)):
            return 1
        return 2 if any(map(self.text.has_part_of, names)) else None


def evidence_for_window(
    slots: Sequence[ContextSlot],
    plan: TranslationSourcePlan,
    window: TranslationWindow,
) -> tuple[ContextSlot, ...]:
    """Reduce the evidence slots of an operation to what this window needs."""

    numbers = {item: number for number, item in enumerate(window.block_ids, 1)}
    text = " ".join(block.projection for block in plan.blocks if block.id in numbers)
    here = _Window(InflectedText(text), numbers)
    return tuple(part for slot in slots for part in _reduced(slot, here))


def _reduced(slot: ContextSlot, here: _Window) -> Iterator[ContextSlot]:
    resolver, kind = slot.provenance.get("resolver"), slot.provenance.get("kind")
    if resolver == "phase5-analysis-terminology-v1":
        reduce = _terms
    elif resolver == "phase5-baseline-v1" and kind in _ARTIFACTS:
        reduce = _ARTIFACTS[kind]
    elif resolver == "phase5-external-dossier-v1":
        yield from _dossier(slot, here)
        return
    else:
        yield slot
        return
    content = reduce(_content(slot), here)
    if content is not None:
        yield _with(slot, content)


def _content(slot: ContextSlot) -> Item:
    try:
        value: object = json.loads(slot.content)
    except ValueError as exc:
        raise BlockContractError("window-evidence-content") from exc
    if not isinstance(value, dict):
        raise BlockContractError("window-evidence-content")
    return cast(Item, value)


def _with(slot: ContextSlot, content: Item, *, part: str = "") -> ContextSlot:
    text = canonical_json(content)
    return replace(
        slot,
        content=text,
        artifact_id=slot.artifact_id + part,
        artifact_hash=sha256_text(text),
        provenance={**slot.provenance, "selection": WINDOW_EVIDENCE_POLICY},
    )


def _fitting(found: Mapping[str, list[Any]], room: Mapping[str, int]) -> Item:
    """Keep the first items of each list that fit, and count the others."""

    chosen: Item = {}
    omitted: dict[str, int] = {}
    for key, items in found.items():
        left = room[key]
        kept: list[Any] = []
        for item in items:
            size = len(canonical_json(item))
            # One that is too long does not keep out those that follow.
            if size <= left:
                left -= size
                kept.append(item)
        chosen[key] = kept
        if len(kept) < len(items):
            omitted[key] = len(items) - len(kept)
    return {**chosen, "omitted": omitted} if omitted else chosen


def _closest(items: Iterable[Item], here: _Window) -> list[Item]:
    """Return the names that concern a window, the most certain ones first."""

    found = [(here.closeness(item), item) for item in items]
    return [item for place in range(3) for rank, item in found if rank == place]


def shortened(text: str, characters: int) -> str:
    """End a long text with a whole paragraph, or at least with a whole word."""

    if len(text) <= characters:
        return text
    start = text[: characters - 2]
    ends = (start.rfind(mark) for mark in ("\n\n", ". ", " "))
    end = next((place for place in ends if place > characters // 2), len(start) - 1)
    return f"{start[: end + 1].rstrip()} \u2026"


def _brief(artifact: Item, _here: _Window) -> Item:
    content = artifact["content"]
    return {
        **artifact,
        "content": {**content, "summary": shortened(content["summary"], MAX_BRIEF)},
    }


def _style(artifact: Item, _here: _Window) -> Item:
    content = artifact["content"]
    rules = {key: content[key] for key in ("guidance", "prohibitions")}
    room = dict.fromkeys(rules, MAX_GUIDANCE // 2)
    return {**artifact, "content": {**content, **_fitting(rules, room)}}


def _register(artifact: Item, here: _Window) -> Item | None:
    entities = _closest(artifact["content"]["entities"], here)
    if not entities:
        return None
    content = _fitting({"entities": entities}, {"entities": MAX_NAMES})
    return {**artifact, "content": content}


_ARTIFACTS: dict[object, Callable[[Item, _Window], Item | None]] = {
    "document_brief": _brief,
    "style_guide": _style,
    "entity_register": _register,
}


def _hidden_terms(items: Iterable[Item], here: _Window) -> list[Item]:
    """Find what was noted about terms here and the live glossary does not bring."""

    found: list[Item] = []
    for item in items:
        resembled = here.text.has(item["source_term"])
        meant = here.noted(item) or any(map(here.text.has, item.get("variants", ())))
        if item["target_term"]:
            # The glossary finds what the text resembles, and knows if the owner
            # rejected or replaced it. It does not have the forms of an analysis.
            concerns = not resembled and meant
        else:
            concerns = item["notes"] and (resembled or meant)
        if concerns:
            notes = shortened(item["notes"] or "", MAX_REMARK)
            keys = ("source_term", "target_term")
            found.append(_filled({**{key: item[key] for key in keys}, "notes": notes}))
    return found


def _terms(content: Item, here: _Window) -> Item | None:
    terms = _hidden_terms(content["terms"], here)
    if not terms:
        return None
    return {
        "contract_version": TERMINOLOGY_CONTRACT,
        **_fitting({"terms": terms}, {"terms": MAX_TERMS}),
    }


def _dossier(slot: ContextSlot, here: _Window) -> Iterator[ContextSlot]:
    """Separate what concerns the whole book from what concerns these blocks.

    The first part is the same in every window, so that an agent that keeps its
    context does not have to be sent it again.
    """

    content = _content(slot)
    payload = content["payload"]
    about = {
        "contract_version": DOSSIER_CONTRACT,
        "conclusion_provenance": content["conclusion_provenance"],
        "evidence_verification_state": content["evidence_verification_state"],
    }
    questions = payload["unresolved_questions"]
    book = {
        "document_brief": shortened(payload["document_brief"], MAX_BRIEF),
        **_fitting(
            {
                "style_guidance": payload["style_guidance"],
                "unresolved_questions": [
                    shortened(item["question"], MAX_REMARK)
                    for item in questions
                    if not item["source_block_ids"]
                ],
            },
            {"style_guidance": MAX_GUIDANCE, "unresolved_questions": MAX_GUIDANCE},
        ),
    }
    if any(book.values()):
        yield _with(slot, {**about, "about": "the whole text", **_filled(book)})
    blocks = _filled(_noted_here(payload, here))
    if blocks:
        yield _with(
            slot, {**about, "about": "blocks of this window", **blocks}, part=":blocks"
        )


def _filled(values: Item) -> Item:
    return {key: value for key, value in values.items() if value}


def _noted_here(payload: Item, here: _Window) -> Item:
    notes = [
        {
            "blocks": [here.numbers[item["block_id"]]],
            # Which one it is, when a block has the same words more than once.
            **{
                key: item[key]
                for key in ("anchor_kind", "anchor_text", "occurrence_index")
                if item["anchor_text"]
            },
            "body": item["body"],
            "references": item["reference_ids"],
        }
        for item in payload["annotation_proposals"]
        if item["block_id"] in here.numbers
    ]
    allusions = [
        {
            "blocks": here.noted(item),
            "label": item["label"],
            "explanation": shortened(item["explanation"], MAX_REMARK),
            "references": item["reference_ids"],
        }
        for item in payload["allusions"]
        if here.noted(item)
    ]
    questions = [
        {
            "blocks": here.noted(item),
            "question": shortened(item["question"], MAX_REMARK),
        }
        for item in payload["unresolved_questions"]
        if here.noted(item)
    ]
    entities = [
        {
            "name": item["name"],
            "kind": item["kind"],
            "description": shortened(item["description"], MAX_REMARK // 2),
        }
        for item in _closest(payload["entities"], here)
    ]
    found = {
        "allusions": allusions,
        "annotation_proposals": notes,
        "entities": entities,
        "terminology": _hidden_terms(payload["terminology"], here),
        "unresolved_questions": questions,
    }
    chosen = _fitting(found, _ROOM)
    cited = {
        reference
        for item in (*chosen["allusions"], *chosen["annotation_proposals"])
        for reference in item["references"]
    }
    references = [
        {key: shortened(value, MAX_SOURCE) for key, value in item.items() if value}
        for item in payload["references"]
        if item["reference_id"] in cited
    ]
    fitting = _fitting({"references": references}, _ROOM)
    named = {item["reference_id"] for item in fitting["references"]}
    for item in (*chosen["allusions"], *chosen["annotation_proposals"]):
        item["references"] = [key for key in item["references"] if key in named]
    omitted = {**chosen.pop("omitted", {}), **fitting.pop("omitted", {})}
    return {**chosen, **fitting, "omitted": omitted}
