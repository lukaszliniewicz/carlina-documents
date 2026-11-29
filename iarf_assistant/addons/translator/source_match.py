"""Content correspondence between the blocks of two source plans.

When a document is corrected in Document Processor, a new snapshot yields a new
plan whose block, slot, token and anchor IDs all differ, even for untouched
text: the planner namespace includes the snapshot hash and IDs embed absolute
offsets. This module pairs blocks by what they contain, never by ID, so that
work attached to unchanged blocks can be carried to the new plan.

A block has four keys:

- *text*: its translatable text and structural skeleton. Adjacent translatable
  text and entity slots form one run of decoded text, so ``&mdash;`` and a
  literal em dash compare equal. Whitespace entities such as ``&#160;`` are
  structural slots, which targets reference, so they stay distinct from the
  literal character. Other slots and inline tokens appear by kind,
  disposition, policy and tag. Blocks pair only on equal text keys.
- *detail*: the values that targets reference by ID and render from the source
  (literal and structural slot text, token attributes) plus excluded text inside
  the block, such as ruby readings. A difference is carried with the target and
  reported as a change.
- *shape*: role and the first slot's ancestor tag path, without sibling indices.
- sentence anchors, compared separately so that a segmenter change re-derives
  alignments instead of dropping targets.

Text keys are aligned patience-style: keys unique in both sides anchor first
(longest increasing subsequence), and only the remaining gaps fall back to a
bounded longest-common-subsequence table. Remaining gaps pair blocks of similar
text in order as *revised*. A unique block found on both sides outside the
alignment is *moved*. All of this work draws on fixed budgets, and a region
too large to analyse is reported as *restructured*, never paired by position.
The result is deterministic and conservative: only blocks with equal text keys
are ever carryable.
"""

from __future__ import annotations

import bisect
import re
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from html.parser import HTMLParser
from types import MappingProxyType
from typing import Literal, override

from .block_contract import (
    CORRECTED_BLOCK_PLANNER_VERSION,
    BlockContractError,
    ProtectedInlineToken,
    SourceSlot,
    TranslationBlock,
    TranslationSourcePlan,
    canonical_json,
    sha256_text,
)
from .source_plan_corrections import normalize_correction_settings

SOURCE_MATCH_CONTRACT = "translator-source-match-v1"

# Gaps without unique anchors fall back to an exact LCS table of this many
# cells at most. A larger gap is left unpaired and reported as restructured.
MAX_FALLBACK_CELLS = 250_000
# Element visits and table cells the whole alignment may spend. Ordinary books
# use a small fraction; adversarial orderings that would make the anchor
# recursion superlinear stop here and are reported as restructured.
MAX_ALIGNMENT_WORK = 5_000_000
# Similar-text pairing inside one gap compares every pair of blocks; the whole
# match may compare at most MAX_SIMILARITY_WORK pairs.
MAX_SIMILARITY_CELLS = 2_500
MAX_SIMILARITY_WORK = 60_000
# Two blocks are "revised" versions of each other when their character-bigram
# Dice coefficient reaches MIN_DICE and their lengths differ by no more than
# MIN_LENGTH_RATIO allows. OCR corrections stay far above both; a paragraph
# split into halves falls below the length ratio and becomes restructured.
MIN_DICE = 0.7
MIN_LENGTH_RATIO = 0.6

MatchKind = Literal[
    "equal",
    "relabelled",
    "moved",
    "revised",
    "restructured",
    "inserted",
    "removed",
]
DetailChange = Literal["shape", "literals", "attributes", "excluded"]
CARRYABLE_KINDS: frozenset[MatchKind] = frozenset({"equal", "relabelled", "moved"})
_KIND_ORDER: tuple[MatchKind, ...] = (
    "equal",
    "relabelled",
    "moved",
    "revised",
    "restructured",
    "inserted",
    "removed",
)
_ELEMENT_SEGMENT = re.compile(r"([^\[\]/()@]+)\[\d+\]")
_RUN_KINDS = frozenset({"text", "entity"})


class _StartTag(HTMLParser):
    """Parse one start tag into its name and canonical attributes."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tag: str | None = None
        self.attrs: tuple[tuple[str, str], ...] = ()

    @override
    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self.tag is None:
            self.tag = tag.lower()
            self.attrs = tuple(
                sorted((name.lower(), value or "") for name, value in attrs)
            )

    @override
    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)


@dataclass(frozen=True, slots=True)
class BlockCorrespondence:
    """One aligned region: carried pair, revised pair, or an unpaired run.

    For carryable kinds ``changes`` names what differs besides text, and the
    maps translate IDs from the old block to the new one: ``token_map`` covers
    every inline token and ``slot_map`` every slot outside a text run. That
    includes every slot a target references by ID: literal-preserved and
    structural-only slots and translatable attribute slots such as ``alt``.
    ``anchor_map`` is ``None`` when sentence spans differ, in which case
    alignments must be re-derived.
    """

    kind: MatchKind
    old_block_ids: tuple[str, ...]
    new_block_ids: tuple[str, ...]
    changes: tuple[DetailChange, ...] = ()
    token_map: Mapping[str, str] | None = None
    slot_map: Mapping[str, str] | None = None
    anchor_map: Mapping[str, str] | None = None

    def to_dict(self) -> dict[str, object]:
        result: dict[str, object] = {
            "kind": self.kind,
            "old_block_ids": list(self.old_block_ids),
            "new_block_ids": list(self.new_block_ids),
        }
        if self.kind in CARRYABLE_KINDS:
            result["changes"] = list(self.changes)
            result["anchors_equal"] = self.anchor_map is not None
        return result


@dataclass(frozen=True, slots=True)
class SourcePlanMatch:
    """Every block of both plans, each in exactly one correspondence.

    Entries follow the new plan's order. Old blocks keep their order too,
    except that a moved block appears where it now stands.
    """

    old_plan_hash: str
    new_plan_hash: str
    entries: tuple[BlockCorrespondence, ...]
    contract: str = SOURCE_MATCH_CONTRACT

    def carried_block_map(self) -> dict[str, str]:
        """Old block ID to new block ID for every carryable pair."""

        return {
            entry.old_block_ids[0]: entry.new_block_ids[0]
            for entry in self.entries
            if entry.kind in CARRYABLE_KINDS
        }

    def counts(self) -> dict[str, int]:
        counter = Counter(entry.kind for entry in self.entries)
        return {kind: counter.get(kind, 0) for kind in _KIND_ORDER}


@dataclass(slots=True)
class _Budget:
    remaining: int

    def take(self, amount: int) -> bool:
        if amount > self.remaining:
            return False
        self.remaining -= amount
        return True


@dataclass(frozen=True, slots=True)
class _Signature:
    text: str
    shape: str
    literals: str
    attributes: str
    excluded: str


def _digest(value: object) -> str:
    return sha256_text(canonical_json(value))


class _Signer:
    """Compute block signatures for one plan, caching parsed start tags."""

    def __init__(self, plan: TranslationSourcePlan) -> None:
        self._tags: dict[str, tuple[str, tuple[tuple[str, str], ...]]] = {}
        excluded = sorted(
            (
                entry.raw_start,
                entry.raw_end,
                entry.kind,
                entry.policy_code,
                entry.source_hash,
            )
            for entry in plan.coverage.entries
            if entry.disposition == "excluded-with-reason"
        )
        self._excluded = excluded
        self._excluded_starts = [item[0] for item in excluded]

    def _start_tag(
        self, raw: str, fallback: str
    ) -> tuple[str, tuple[tuple[str, str], ...]]:
        cached = self._tags.get(raw)
        if cached is None:
            parser = _StartTag()
            parser.feed(raw)
            parser.close()
            cached = (parser.tag or fallback, parser.attrs)
            self._tags[raw] = cached
        return cached

    def _excluded_within(self, block: TranslationBlock) -> list[list[object]]:
        low = bisect.bisect_left(self._excluded_starts, block.source_start)
        high = bisect.bisect_left(self._excluded_starts, block.source_end)
        return [
            [kind, policy, source_hash]
            for _start, end, kind, policy, source_hash in self._excluded[low:high]
            if end <= block.source_end
        ]

    def signature(self, block: TranslationBlock) -> _Signature:
        ordered: list[tuple[int, int, int, int]] = [
            (slot.raw_start, slot.raw_end, 0, index)
            for index, slot in enumerate(block.slots)
        ]
        ordered.extend(
            (token.raw_start, token.raw_end, 1, index)
            for index, token in enumerate(block.protected_inline)
        )
        ordered.sort()
        skeleton: list[list[object]] = []
        literals: list[str] = []
        attributes: list[list[object]] = []
        run: list[str] = []

        def flush() -> None:
            if run:
                skeleton.append(["T", "".join(run)])
                run.clear()

        for _start, _end, family, index in ordered:
            if family == 0:
                slot = block.slots[index]
                text = _slot_text(block, slot)
                if slot.disposition == "translatable" and slot.kind in _RUN_KINDS:
                    run.append(text)
                    continue
                flush()
                skeleton.append(["S", slot.kind, slot.disposition, slot.policy_code])
                if slot.disposition != "translatable":
                    literals.append(text)
                else:
                    skeleton[-1].append(text)
            else:
                flush()
                token = block.protected_inline[index]
                skeleton.append(["K", token.kind, token.tag, token.movement_policy])
                attributes.append(self._token_attributes(token))
        flush()
        return _Signature(
            text=_digest(skeleton),
            shape=_digest([block.role, _tag_path(block)]),
            literals=_digest(literals),
            attributes=_digest(attributes),
            excluded=_digest(self._excluded_within(block)),
        )

    def _token_attributes(self, token: ProtectedInlineToken) -> list[object]:
        if token.kind == "close":
            return []
        _tag, attrs = self._start_tag(token.source_value, token.tag)
        return [list(pair) for pair in attrs]


def _slot_text(block: TranslationBlock, slot: SourceSlot) -> str:
    start = slot.projection_start or 0
    end = slot.projection_end or 0
    return block.projection[start:end]


def _tag_path(block: TranslationBlock) -> list[str]:
    """Return the first real slot's ancestor tags, without sibling indices."""

    locator = next(
        (
            slot.locator
            for slot in block.slots
            if not slot.locator.startswith("derived:")
        ),
        "",
    )
    path: list[str] = []
    for segment in locator.split("/"):
        element = _ELEMENT_SEGMENT.fullmatch(segment)
        if element is not None:
            path.append(element.group(1))
        elif segment.startswith("@"):
            path.append(segment)
            break
        else:
            break
    return path


def _comparability(plan: TranslationSourcePlan) -> tuple[str, str, str]:
    version = plan.planner_version
    if version == CORRECTED_BLOCK_PLANNER_VERSION:
        settings = normalize_correction_settings(plan.planner_settings)
        version = str(settings["base_planner_version"])
    return version, plan.source_language, plan.language_profile


def _changes(old: _Signature, new: _Signature) -> tuple[DetailChange, ...]:
    changes: list[DetailChange] = []
    if old.shape != new.shape:
        changes.append("shape")
    if old.literals != new.literals:
        changes.append("literals")
    if old.attributes != new.attributes:
        changes.append("attributes")
    if old.excluded != new.excluded:
        changes.append("excluded")
    return tuple(changes)


def _skeleton_slots(block: TranslationBlock) -> list[str]:
    """Slots outside text runs, in the order the text key lists them."""

    ordered = sorted(
        enumerate(block.slots),
        key=lambda item: (item[1].raw_start, item[1].raw_end, item[0]),
    )
    return [
        slot.id
        for _index, slot in ordered
        if not (slot.disposition == "translatable" and slot.kind in _RUN_KINDS)
    ]


def _tokens(block: TranslationBlock) -> list[str]:
    return [
        token.id
        for token in sorted(
            block.protected_inline, key=lambda item: (item.raw_start, item.raw_end)
        )
    ]


def _anchor_map(
    old: TranslationBlock, new: TranslationBlock
) -> Mapping[str, str] | None:
    def spans(block: TranslationBlock) -> list[tuple[int, int, str, str]]:
        return [
            (anchor.start, anchor.end, anchor.splitter_profile, anchor.splitter_version)
            for anchor in block.anchors
        ]

    if old.projection != new.projection or spans(old) != spans(new):
        return None
    return MappingProxyType(
        {
            left.id: right.id
            for left, right in zip(old.anchors, new.anchors, strict=True)
        }
    )


def _carried(
    kind: MatchKind,
    old: TranslationBlock,
    new: TranslationBlock,
    changes: tuple[DetailChange, ...],
) -> BlockCorrespondence:
    # Equal text keys fix the count and order of tokens and referenceable
    # slots, so positional maps are exact; strict zips assert it.
    return BlockCorrespondence(
        kind=kind,
        old_block_ids=(old.id,),
        new_block_ids=(new.id,),
        changes=changes,
        token_map=MappingProxyType(dict(zip(_tokens(old), _tokens(new), strict=True))),
        slot_map=MappingProxyType(
            dict(zip(_skeleton_slots(old), _skeleton_slots(new), strict=True))
        ),
        anchor_map=_anchor_map(old, new),
    )


def _unique_anchors(
    old: Sequence[str],
    new: Sequence[str],
    old_range: tuple[int, int],
    new_range: tuple[int, int],
) -> list[tuple[int, int]]:
    """Pairs of keys unique in both ranges, reduced to an increasing chain."""

    old_counts = Counter(old[old_range[0] : old_range[1]])
    new_counts = Counter(new[new_range[0] : new_range[1]])
    new_position = {
        new[index]: index for index in range(*new_range) if new_counts[new[index]] == 1
    }
    candidates = [
        (index, new_position[old[index]])
        for index in range(*old_range)
        if old_counts[old[index]] == 1 and old[index] in new_position
    ]
    # Longest increasing subsequence of new positions (patience sorting).
    tails: list[int] = []
    tail_items: list[int] = []
    previous: list[int] = [-1] * len(candidates)
    for item, (_old_index, new_index) in enumerate(candidates):
        slot = bisect.bisect_left(tails, new_index)
        if slot == len(tails):
            tails.append(new_index)
            tail_items.append(item)
        else:
            tails[slot] = new_index
            tail_items[slot] = item
        previous[item] = tail_items[slot - 1] if slot else -1
    chain: list[tuple[int, int]] = []
    item = tail_items[-1] if tail_items else -1
    while item != -1:
        chain.append(candidates[item])
        item = previous[item]
    chain.reverse()
    return chain


def _lcs_pairs(
    old_count: int,
    new_count: int,
    same: Callable[[int, int], bool],
) -> list[tuple[int, int]]:
    """Exact longest common subsequence under ``same``, with stable ties."""

    table = [[0] * (new_count + 1) for _ in range(old_count + 1)]
    for old_index in range(old_count - 1, -1, -1):
        row, below = table[old_index], table[old_index + 1]
        for new_index in range(new_count - 1, -1, -1):
            row[new_index] = (
                below[new_index + 1] + 1
                if same(old_index, new_index)
                else max(below[new_index], row[new_index + 1])
            )
    pairs: list[tuple[int, int]] = []
    old_index = new_index = 0
    while old_index < old_count and new_index < new_count:
        if (
            same(old_index, new_index)
            and table[old_index][new_index] == table[old_index + 1][new_index + 1] + 1
        ):
            pairs.append((old_index, new_index))
            old_index += 1
            new_index += 1
        elif table[old_index + 1][new_index] >= table[old_index][new_index + 1]:
            old_index += 1
        else:
            new_index += 1
    return pairs


def _align(
    old: Sequence[str], new: Sequence[str], budget: _Budget | None = None
) -> tuple[list[tuple[int, int]], set[tuple[int, int]]]:
    """Monotonic index pairs of equal keys, patience-style.

    Also returns the start ``(old, new)`` of every gap left unanalysed because
    it exceeded ``MAX_FALLBACK_CELLS`` or the remaining work budget; such a gap
    contains no pairs, so it starts exactly where the preceding pair ends.
    """

    work = budget if budget is not None else _Budget(MAX_ALIGNMENT_WORK)
    pairs: list[tuple[int, int]] = []
    unanalysed: set[tuple[int, int]] = set()
    stack: list[tuple[int, int, int, int]] = [(0, len(old), 0, len(new))]
    while stack:
        old_low, old_high, new_low, new_high = stack.pop()
        while (
            old_low < old_high and new_low < new_high and old[old_low] == new[new_low]
        ):
            pairs.append((old_low, new_low))
            old_low += 1
            new_low += 1
        while (
            old_low < old_high
            and new_low < new_high
            and old[old_high - 1] == new[new_high - 1]
        ):
            old_high -= 1
            new_high -= 1
            pairs.append((old_high, new_high))
        if old_low >= old_high or new_low >= new_high:
            continue
        if not work.take((old_high - old_low) + (new_high - new_low)):
            unanalysed.add((old_low, new_low))
            continue
        anchors = _unique_anchors(old, new, (old_low, old_high), (new_low, new_high))
        if anchors:
            previous_old, previous_new = old_low, new_low
            for old_index, new_index in anchors:
                pairs.append((old_index, new_index))
                stack.append((previous_old, old_index, previous_new, new_index))
                previous_old, previous_new = old_index + 1, new_index + 1
            stack.append((previous_old, old_high, previous_new, new_high))
        elif (cells := (old_high - old_low) * (new_high - new_low)) > (
            MAX_FALLBACK_CELLS
        ) or not work.take(cells):
            unanalysed.add((old_low, new_low))
        else:
            pairs.extend(
                _key_lcs(old[old_low:old_high], new[new_low:new_high], old_low, new_low)
            )
    pairs.sort()
    return pairs, unanalysed


def _key_lcs(
    old: Sequence[str], new: Sequence[str], old_offset: int, new_offset: int
) -> list[tuple[int, int]]:
    return [
        (old_offset + left, new_offset + right)
        for left, right in _lcs_pairs(
            len(old), len(new), lambda left, right: old[left] == new[right]
        )
    ]


def _bigrams(text: str) -> Counter[str]:
    folded = " ".join(text.casefold().split())
    if len(folded) < 2:
        return Counter([folded]) if folded else Counter()
    return Counter(folded[index : index + 2] for index in range(len(folded) - 1))


def _similar(
    left: str,
    right: str,
    left_grams: Counter[str] | None = None,
    right_grams: Counter[str] | None = None,
) -> bool:
    if not left or not right:
        return left == right
    if min(len(left), len(right)) / max(len(left), len(right)) < MIN_LENGTH_RATIO:
        return False
    left_grams = _bigrams(left) if left_grams is None else left_grams
    right_grams = _bigrams(right) if right_grams is None else right_grams
    total = left_grams.total() + right_grams.total()
    shared = (left_grams & right_grams).total()
    return total > 0 and 2 * shared / total >= MIN_DICE


def _unpaired(
    old_blocks: Sequence[TranslationBlock],
    new_blocks: Sequence[TranslationBlock],
) -> list[BlockCorrespondence]:
    """Classify blocks that no pair claimed between two pairs."""

    if (
        old_blocks
        and new_blocks
        and _similar(
            " ".join(block.projection for block in old_blocks),
            " ".join(block.projection for block in new_blocks),
        )
    ):
        return [
            BlockCorrespondence(
                "restructured",
                tuple(block.id for block in old_blocks),
                tuple(block.id for block in new_blocks),
            )
        ]
    return [
        *(BlockCorrespondence("removed", (block.id,), ()) for block in old_blocks),
        *(BlockCorrespondence("inserted", (), (block.id,)) for block in new_blocks),
    ]


def _gap_entries(
    old_blocks: Sequence[TranslationBlock],
    new_blocks: Sequence[TranslationBlock],
    *,
    analysed: bool,
    budget: _Budget,
) -> list[BlockCorrespondence]:
    cells = len(old_blocks) * len(new_blocks)
    if (
        old_blocks
        and new_blocks
        and (not analysed or cells > MAX_SIMILARITY_CELLS or not budget.take(cells))
    ):
        return [
            BlockCorrespondence(
                "restructured",
                tuple(block.id for block in old_blocks),
                tuple(block.id for block in new_blocks),
            )
        ]
    old_grams = [_bigrams(block.projection) for block in old_blocks]
    new_grams = [_bigrams(block.projection) for block in new_blocks]
    pairs = _lcs_pairs(
        len(old_blocks),
        len(new_blocks),
        lambda left, right: _similar(
            old_blocks[left].projection,
            new_blocks[right].projection,
            old_grams[left],
            new_grams[right],
        ),
    )
    entries: list[BlockCorrespondence] = []
    old_cursor = new_cursor = 0
    for old_index, new_index in [*pairs, (len(old_blocks), len(new_blocks))]:
        entries.extend(
            _unpaired(
                old_blocks[old_cursor:old_index], new_blocks[new_cursor:new_index]
            )
        )
        if old_index < len(old_blocks) and new_index < len(new_blocks):
            entries.append(
                BlockCorrespondence(
                    "revised", (old_blocks[old_index].id,), (new_blocks[new_index].id,)
                )
            )
        old_cursor, new_cursor = old_index + 1, new_index + 1
    return entries


def _with_moves(
    entries: list[BlockCorrespondence],
    old_blocks: Mapping[str, tuple[TranslationBlock, _Signature]],
    new_blocks: Mapping[str, tuple[TranslationBlock, _Signature]],
) -> list[BlockCorrespondence]:
    """Pair removed and inserted blocks whose text keys are unique on both sides."""

    removed = Counter(
        old_blocks[entry.old_block_ids[0]][1].text
        for entry in entries
        if entry.kind == "removed"
    )
    inserted = Counter(
        new_blocks[entry.new_block_ids[0]][1].text
        for entry in entries
        if entry.kind == "inserted"
    )
    movable = {
        key for key, count in removed.items() if count == 1 and inserted[key] == 1
    }
    if not movable:
        return entries
    origin = {
        old_blocks[entry.old_block_ids[0]][1].text: entry.old_block_ids[0]
        for entry in entries
        if entry.kind == "removed"
        and old_blocks[entry.old_block_ids[0]][1].text in movable
    }
    moved_from = set(origin.values())
    result: list[BlockCorrespondence] = []
    for entry in entries:
        if entry.kind == "removed" and entry.old_block_ids[0] in moved_from:
            continue
        if entry.kind == "inserted":
            new_block, new_signature = new_blocks[entry.new_block_ids[0]]
            old_id = origin.get(new_signature.text)
            if old_id is not None:
                old_block, old_signature = old_blocks[old_id]
                result.append(
                    _carried(
                        "moved",
                        old_block,
                        new_block,
                        _changes(old_signature, new_signature),
                    )
                )
                continue
        result.append(entry)
    return result


def match_source_plans(
    old: TranslationSourcePlan, new: TranslationSourcePlan
) -> SourcePlanMatch:
    """Pair the blocks of ``old`` with those of ``new`` by content.

    Both plans must come from the same base planner version, source language
    and language profile; otherwise identical text can be planned differently
    and ``source-match-incomparable`` is raised.
    """

    if _comparability(old) != _comparability(new):
        raise BlockContractError("source-match-incomparable")
    old_signer, new_signer = _Signer(old), _Signer(new)
    old_signatures = [old_signer.signature(block) for block in old.blocks]
    new_signatures = [new_signer.signature(block) for block in new.blocks]
    pairs, unanalysed = _align(
        [signature.text for signature in old_signatures],
        [signature.text for signature in new_signatures],
    )
    entries: list[BlockCorrespondence] = []
    similarity = _Budget(MAX_SIMILARITY_WORK)
    old_cursor = new_cursor = 0
    for old_index, new_index in [*pairs, (len(old.blocks), len(new.blocks))]:
        entries.extend(
            _gap_entries(
                old.blocks[old_cursor:old_index],
                new.blocks[new_cursor:new_index],
                analysed=(old_cursor, new_cursor) not in unanalysed,
                budget=similarity,
            )
        )
        if old_index < len(old.blocks) and new_index < len(new.blocks):
            changes = _changes(old_signatures[old_index], new_signatures[new_index])
            entries.append(
                _carried(
                    "relabelled" if changes else "equal",
                    old.blocks[old_index],
                    new.blocks[new_index],
                    changes,
                )
            )
        old_cursor, new_cursor = old_index + 1, new_index + 1
    entries = _with_moves(
        entries,
        {
            block.id: (block, signature)
            for block, signature in zip(old.blocks, old_signatures, strict=True)
        },
        {
            block.id: (block, signature)
            for block, signature in zip(new.blocks, new_signatures, strict=True)
        },
    )
    return SourcePlanMatch(
        old_plan_hash=old.plan_hash,
        new_plan_hash=new.plan_hash,
        entries=tuple(entries),
    )


__all__ = [
    "CARRYABLE_KINDS",
    "MAX_ALIGNMENT_WORK",
    "MAX_FALLBACK_CELLS",
    "MAX_SIMILARITY_CELLS",
    "MAX_SIMILARITY_WORK",
    "MIN_DICE",
    "MIN_LENGTH_RATIO",
    "SOURCE_MATCH_CONTRACT",
    "BlockCorrespondence",
    "DetailChange",
    "MatchKind",
    "SourcePlanMatch",
    "match_source_plans",
]
