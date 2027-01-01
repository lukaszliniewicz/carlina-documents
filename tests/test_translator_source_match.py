from __future__ import annotations

import dataclasses
import hashlib
import itertools

import pytest

from carlina.core.semantic_html import SEMANTIC_HTML_CONTRACT_VERSION

# One legacy package reference keeps the namespace ratchet minimal.
from iarf_assistant.addons.translator import (
    block_contract,
    block_planner,
    source_match,
    source_plan_corrections,
    target_contract,
)

AttestedDocumentSnapshot = block_contract.AttestedDocumentSnapshot
BlockContractError = block_contract.BlockContractError
SourceAnchor = block_contract.SourceAnchor
SourceProviderAttestation = block_contract.SourceProviderAttestation
TranslationBlock = block_contract.TranslationBlock
TranslationSourcePlan = block_contract.TranslationSourcePlan
SourcePlanMatch = source_match.SourcePlanMatch
plan_document_blocks = block_planner.plan_document_blocks
match_source_plans = source_match.match_source_plans
build_successor_plan = source_plan_corrections.build_successor_plan


def _plan(html: str, *, source_language: str = "en") -> TranslationSourcePlan:
    digest = hashlib.sha256(html.encode()).hexdigest()
    snapshot = AttestedDocumentSnapshot(
        id="doc-1",
        document_id="doc-1",
        output_html=html,
        content_hash=digest,
        semantic_content_hash=digest,
        metadata={},
        provenance={},
        semantic_contract_version=SEMANTIC_HTML_CONTRACT_VERSION,
    )
    return plan_document_blocks(
        snapshot,
        project_id="project-1",
        source_attestation=SourceProviderAttestation(
            provider_addon_id="doc-processor",
            provider_capability_id="document.processing",
            owner_id="owner-1",
            resource_id="doc-1",
        ),
        source_language=source_language,
    )


def _main(*paragraphs: str) -> str:
    return "<main>" + "".join(f"<p>{text}</p>" for text in paragraphs) + "</main>"


def _text(plan: TranslationSourcePlan, block_id: str) -> str:
    return next(block.projection for block in plan.blocks if block.id == block_id)


def _block(plan: TranslationSourcePlan, block_id: str) -> TranslationBlock:
    return next(block for block in plan.blocks if block.id == block_id)


def _summary(
    match: SourcePlanMatch, old: TranslationSourcePlan, new: TranslationSourcePlan
) -> list[tuple[str, tuple[str, ...], tuple[str, ...]]]:
    """Check coverage invariants and describe entries by their text."""

    old_seen = [item for entry in match.entries for item in entry.old_block_ids]
    new_seen = [item for entry in match.entries for item in entry.new_block_ids]
    assert sorted(old_seen) == sorted(block.id for block in old.blocks)
    assert new_seen == [block.id for block in new.blocks]
    if not any(entry.kind == "moved" for entry in match.entries):
        assert old_seen == [block.id for block in old.blocks]
    return [
        (
            entry.kind,
            tuple(_text(old, item) for item in entry.old_block_ids),
            tuple(_text(new, item) for item in entry.new_block_ids),
        )
        for entry in match.entries
    ]


def _kinds(old: TranslationSourcePlan, new: TranslationSourcePlan) -> list[str]:
    return [
        kind for kind, _old, _new in _summary(match_source_plans(old, new), old, new)
    ]


BOOK = (
    "<main><h2>One</h2><p>First <em>quiet</em> paragraph.</p>"
    "<p>Second paragraph about the river.</p><p>Third paragraph.</p></main>"
)


def test_identical_documents_carry_every_block_with_id_maps() -> None:
    old, new = _plan(BOOK), _plan(BOOK)
    match = match_source_plans(old, new)

    assert {entry.kind for entry in match.entries} == {"equal"}
    assert match.counts()["equal"] == len(old.blocks)
    for entry in match.entries:
        old_block = _block(old, entry.old_block_ids[0])
        new_block = _block(new, entry.new_block_ids[0])
        assert entry.changes == ()
        assert entry.token_map is not None
        assert entry.anchor_map is not None
        assert set(entry.token_map) == {t.id for t in old_block.protected_inline}
        assert set(entry.token_map.values()) == {
            t.id for t in new_block.protected_inline
        }
        assert list(entry.anchor_map.values()) == [a.id for a in new_block.anchors]


def test_correction_revises_one_block_and_carries_shifted_neighbours() -> None:
    old = _plan(BOOK)
    new = _plan(BOOK.replace("about the river.", "about the rivers."))
    match = match_source_plans(old, new)

    assert _summary(match, old, new) == [
        ("equal", ("One",), ("One",)),
        ("equal", ("First quiet paragraph.",), ("First quiet paragraph.",)),
        (
            "revised",
            ("Second paragraph about the river.",),
            ("Second paragraph about the rivers.",),
        ),
        ("equal", ("Third paragraph.",), ("Third paragraph.",)),
    ]
    # Every ID changes with the snapshot, so carrying needs the map.
    carried = match.carried_block_map()
    assert all(old_id != new_id for old_id, new_id in carried.items())


def test_inserted_and_removed_blocks_leave_neighbours_carried() -> None:
    old = _plan(BOOK)
    inserted = _plan(
        BOOK.replace("<p>Third", "<p>A dropped line, now restored.</p><p>Third")
    )
    removed = _plan(BOOK.replace("<p>Second paragraph about the river.</p>", ""))

    assert _kinds(old, inserted) == ["equal", "equal", "equal", "inserted", "equal"]
    assert _summary(match_source_plans(old, removed), old, removed)[2] == (
        "removed",
        ("Second paragraph about the river.",),
        (),
    )


def test_a_deletion_beside_a_correction_never_pairs_unrelated_blocks() -> None:
    old = _plan(
        _main(
            "Heading text.",
            "A paragraph that was deleted entirely.",
            "The quick brown fox jumps over the lazy dog.",
            "Tail text.",
        )
    )
    new = _plan(
        _main(
            "Heading text.",
            "The quick brown fox jumped over the lazy dog.",
            "Restored lines about a completely different matter.",
            "Tail text.",
        )
    )

    assert _summary(match_source_plans(old, new), old, new) == [
        ("equal", ("Heading text.",), ("Heading text.",)),
        ("removed", ("A paragraph that was deleted entirely.",), ()),
        (
            "revised",
            ("The quick brown fox jumps over the lazy dog.",),
            ("The quick brown fox jumped over the lazy dog.",),
        ),
        (
            "inserted",
            (),
            ("Restored lines about a completely different matter.",),
        ),
        ("equal", ("Tail text.",), ("Tail text.",)),
    ]


def test_heading_level_and_role_changes_are_relabelled_not_revised() -> None:
    old = _plan(BOOK)
    level = match_source_plans(old, _plan(BOOK.replace("<h2>One</h2>", "<h3>One</h3>")))
    demoted_plan = _plan(BOOK.replace("<h2>One</h2>", "<p>One</p>"))
    demoted = match_source_plans(old, demoted_plan).entries[0]

    assert (level.entries[0].kind, level.entries[0].changes) == (
        "relabelled",
        ("shape",),
    )
    assert demoted.kind == "relabelled"
    assert (
        _block(demoted_plan, demoted.new_block_ids[0]).role
        != _block(old, demoted.old_block_ids[0]).role
    )


def test_split_paragraph_is_restructured() -> None:
    old = _plan(BOOK)
    new = _plan(
        BOOK.replace(
            "<p>Second paragraph about the river.</p>",
            "<p>Second paragraph.</p><p>About the river.</p>",
        )
    )
    summary = _summary(match_source_plans(old, new), old, new)

    assert summary[2] == (
        "restructured",
        ("Second paragraph about the river.",),
        ("Second paragraph.", "About the river."),
    )
    assert summary[3][0] == "equal"


def test_moved_block_is_carried_where_it_now_stands() -> None:
    old = _plan(
        _main("Head.", "A misplaced caption.", "Body one.", "Body two.", "Tail.")
    )
    new = _plan(
        _main("Head.", "Body one.", "Body two.", "A misplaced caption.", "Tail.")
    )
    match = match_source_plans(old, new)

    assert _summary(match, old, new) == [
        ("equal", ("Head.",), ("Head.",)),
        ("equal", ("Body one.",), ("Body one.",)),
        ("equal", ("Body two.",), ("Body two.",)),
        ("moved", ("A misplaced caption.",), ("A misplaced caption.",)),
        ("equal", ("Tail.",), ("Tail.",)),
    ]
    assert len(match.carried_block_map()) == 5


def test_repeated_blocks_stay_in_order_around_an_insertion() -> None:
    old = _plan(_main("Ibid.", "Body.", "Ibid.", "End."))
    new = _plan(_main("Ibid.", "Body.", "New.", "Ibid.", "End."))
    match = match_source_plans(old, new)

    assert _kinds(old, new) == ["equal", "equal", "inserted", "equal", "equal"]
    old_ibid = [block.id for block in old.blocks if block.projection == "Ibid."]
    new_ibid = [block.id for block in new.blocks if block.projection == "Ibid."]
    carried = match.carried_block_map()
    assert [carried[item] for item in old_ibid] == new_ibid


def test_reference_and_literal_repairs_are_carried_with_changes() -> None:
    def note(text: str, ref: str = '<a href="#n1" class="noteref">1</a>') -> str:
        return f"<main><p>{text} {ref} for the details.</p></main>"

    old = _plan(note("See the note"))
    reserialised = _plan(note("See the note", "<a class='noteref' href=\"#n1\">1</a>"))
    retargeted = _plan(note("See the note", '<a href="#n2" class="noteref">1</a>'))
    repaired = _plan(note("See the notes"))

    assert match_source_plans(old, reserialised).entries[0].kind == "equal"
    entry = match_source_plans(old, retargeted).entries[0]
    assert (entry.kind, entry.changes) == ("relabelled", ("attributes",))
    assert match_source_plans(old, repaired).entries[0].kind == "revised"


def test_slot_map_covers_every_slot_a_target_references() -> None:
    paragraph = (
        'A figure <img src="a.png" alt="Map of the river"/> of'
        ' <i lang="la">terra incognita</i>&#160;here.'
    )
    old = _plan(_main(paragraph))
    new = _plan(_main("A new preface.", paragraph))

    def referenced(block: TranslationBlock) -> list[str]:
        return [
            slot.id
            for slot in (
                *target_contract.lexical_slots(block),
                *target_contract.literal_reference_slots(block),
            )
        ]

    carried = [
        entry for entry in match_source_plans(old, new).entries if entry.kind == "equal"
    ]
    # The paragraph keeps its literal and no-break space; the alt text is its
    # own block whose only slot is a translatable attribute.
    assert {_block(old, entry.old_block_ids[0]).role for entry in carried} == {
        "paragraph",
        "accessibility_text",
    }
    for entry in carried:
        old_block = _block(old, entry.old_block_ids[0])
        new_block = _block(new, entry.new_block_ids[0])
        assert referenced(old_block)
        assert entry.slot_map is not None
        assert [entry.slot_map[slot] for slot in referenced(old_block)] == referenced(
            new_block
        )


def test_reserialised_image_is_equal() -> None:
    old = _plan('<main><p>A figure <img src="a.png" alt="Map"/> here.</p></main>')
    new = _plan("<main><p>A figure <img alt='Map' src=\"a.png\"> here.</p></main>")

    assert match_source_plans(old, new).entries[0].kind == "equal"


def test_owner_merges_are_comparable_with_a_fresh_plan() -> None:
    def merged(plan: TranslationSourcePlan) -> TranslationSourcePlan:
        return build_successor_plan(
            plan, block_id=plan.blocks[1].id, action="merge_next"
        ).plan

    old = merged(_plan(BOOK))
    fresh = _plan(BOOK)

    # The seed compares a corrected plan with a fresh one; corrections are
    # replayed afterwards, so the merged block is restructured here.
    assert _summary(match_source_plans(old, fresh), old, fresh)[1] == (
        "restructured",
        (_block(old, old.blocks[1].id).projection,),
        ("First quiet paragraph.", "Second paragraph about the river."),
    )
    replayed = merged(fresh)
    assert _kinds(old, replayed) == ["equal", "equal", "equal"]


def test_entity_spelling_does_not_change_text() -> None:
    old = _plan(_main("Before&mdash;after, then more."))
    new = _plan(_main("Before—after, then more."))

    assert match_source_plans(old, new).entries[0].kind == "equal"


def test_changed_sentence_spans_keep_content_but_drop_the_anchor_map() -> None:
    old = _plan(_main("Dr. Smith arrived. He sat down."))
    block = old.blocks[0]
    whole = SourceAnchor(
        id="single-anchor",
        order=1,
        start=0,
        end=len(block.projection),
        source_hash=block_contract.sha256_text(block.projection),
    )
    fields = {
        field.name: getattr(old, field.name)
        for field in dataclasses.fields(old)
        if field.init and field.name not in {"plan_hash", "contract_version"}
    }
    fields["blocks"] = (dataclasses.replace(block, anchors=(whole,)),)
    new = TranslationSourcePlan.create(**fields)

    entry = match_source_plans(old, new).entries[0]
    assert entry.kind == "equal"
    assert entry.anchor_map is None
    assert entry.to_dict()["anchors_equal"] is False


def test_plans_from_different_languages_are_incomparable() -> None:
    with pytest.raises(BlockContractError, match="source-match-incomparable"):
        match_source_plans(_plan(BOOK), _plan(BOOK, source_language="fr"))


def test_large_repetitive_documents_stay_bounded() -> None:
    def book(count: int, suffix: str) -> str:
        paragraphs: list[str] = []
        for index in range(count):
            paragraphs += ["Ibid.", f"Paragraph number {index}{suffix}"]
        return _main(*paragraphs)

    within_old, within_new = _plan(book(150, ".")), _plan(book(150, "!"))
    counts = match_source_plans(within_old, within_new).counts()
    assert (counts["equal"], counts["revised"]) == (150, 150)

    beyond_old, beyond_new = _plan(book(400, ".")), _plan(book(400, "!"))
    counts = match_source_plans(beyond_old, beyond_new).counts()
    # The leading "Ibid." pairs; the rest has no unique anchor and exceeds the
    # fallback table, so it is reported, not analysed.
    assert (counts["equal"], counts["restructured"]) == (1, 1)


def test_adversarial_orderings_stop_at_the_alignment_budget() -> None:
    # Each level of the anchor recursion finds one new unique key and recounts
    # the rest, which is quadratic without a budget.
    count = 3_000
    old: list[str] = []
    new: list[str] = []
    for index in range(1, count + 1):
        old += [f"a{index + 1}", f"a{index}"]
        new += [f"fresh{index}", f"a{index + 1}", f"a{index}"]

    budget = source_match._Budget(200_000)
    pairs, unanalysed = source_match._align(old, new, budget)

    assert unanalysed
    assert budget.remaining >= 0
    assert pairs == sorted(pairs)
    assert all(
        left[0] < right[0] and left[1] < right[1]
        for left, right in itertools.pairwise(pairs)
    )
    assert not unanalysed & set(pairs)


def test_an_exhausted_alignment_budget_reports_restructured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def book(order: list[int]) -> str:
        return _main(*(f"Paragraph {index} of the book." for index in order))

    old = _plan(book([2, 1, 3, 2, 4, 3]))
    new = _plan(book([9, 2, 1, 8, 3, 2, 7, 4, 3, 6]))
    monkeypatch.setattr(source_match, "MAX_ALIGNMENT_WORK", 0)

    summary = _summary(match_source_plans(old, new), old, new)

    assert [kind for kind, _old, _new in summary] == ["restructured"]


def test_similar_text_pairing_stops_at_its_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def book(suffix: str) -> str:
        paragraphs: list[str] = []
        for chapter in range(3):
            paragraphs += [
                f"Chapter heading {chapter}",
                f"A paragraph in {chapter}{suffix}",
            ]
        return _main(*paragraphs)

    old, new = _plan(book(".")), _plan(book("!"))
    monkeypatch.setattr(source_match, "MAX_SIMILARITY_WORK", 2)

    kinds = _kinds(old, new)

    # Each one-by-one gap costs one comparison: two are paired, the third is not.
    assert kinds == [
        "equal",
        "revised",
        "equal",
        "revised",
        "equal",
        "restructured",
    ]
