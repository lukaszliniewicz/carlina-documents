"""Translator work that has to grow in step with a book, not with its square."""

from __future__ import annotations

from array import array
from collections.abc import Callable, Iterator
from importlib import import_module
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import text
from test_translator_block_planner import _snapshot, plan_document_blocks
from test_translator_block_workflow_e2e import _translator, db
from test_translator_block_workflow_e2e import app as app

contract = import_module(f"{_translator}.block_contract")
planner = import_module(f"{_translator}.block_planner")
analysis = import_module(f"{_translator}.block_analysis")
runtime = import_module(f"{_translator}.block_workflow_runtime")
notes = import_module(f"{_translator}.note_relations")
precedent = import_module(f"{_translator}.sentence_precedent")
context = import_module(f"{_translator}.segment_context")
qa = import_module(f"{_translator}.qa_diagnostics")


def _plan(html: str, **options: Any) -> Any:
    return plan_document_blocks(
        _snapshot(f"<main>{html}</main>"),
        project_id="project-1",
        source_language="en",
        **options,
    )


def _calls(
    monkeypatch: pytest.MonkeyPatch, module: Any, name: str
) -> list[tuple[Any, ...]]:
    calls: list[tuple[Any, ...]] = []
    original: Callable[..., Any] = getattr(module, name)

    def counting(*args: Any, **options: Any) -> Any:
        calls.append(args)
        return original(*args, **options)

    monkeypatch.setattr(module, name, counting)
    return calls


@pytest.mark.parametrize(
    "version",
    sorted(
        version
        for version in contract.SUPPORTED_BLOCK_PLANNER_VERSIONS
        if "-planner-" in version
    ),
)
def test_the_elements_of_a_parent_are_read_once_for_all_its_texts(
    monkeypatch: pytest.MonkeyPatch, version: str
) -> None:
    reads = _calls(monkeypatch, planner, "_inline_tokens")
    breaks = _calls(monkeypatch, planner, "_break_slots")
    html = "".join(
        f"Loose <em>text</em> {number}<br/>goes on.<p>Paragraph.</p>\n"
        for number in range(30)
    )

    plan = _plan(html, planner_version=version)

    assert sum("Loose" in block.projection for block in plan.blocks) == 30
    of_main = [args for args in (*reads, *breaks) if args[1].tag == "main"]
    assert len(of_main) <= 2


def _book_with_notes(count: int) -> Any:
    return _plan(
        "".join(
            f'<p>Text <a href="#n{number}" role="doc-noteref">{number}</a>.</p>'
            for number in range(count)
        )
        + "".join(
            f'<aside id="n{number}" role="doc-footnote"><p>Note {number}.</p></aside>'
            for number in range(count)
        )
    )


def test_a_note_is_found_without_reading_every_block(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plan = _book_with_notes(60)
    looked_at: list[object] = []

    class Watched(list[Any]):
        def __getitem__(self, key: Any) -> Any:
            found = super().__getitem__(key)
            looked_at.extend(found if isinstance(key, slice) else [found])
            return found

    index: Any = notes._BlocksByPosition
    prepare = index.__init__

    def watch(self: Any, blocks: Any) -> None:
        prepare(self, blocks)
        self._blocks = Watched(self._blocks)

    monkeypatch.setattr(index, "__init__", watch)

    relations = notes.build_note_relations(plan)

    assert len(relations.references) == 60
    assert [blocks[0].projection for blocks in relations.notes.values()] == [
        f"Note {number}." for number in range(60)
    ]
    assert 0 < len(looked_at) <= 6 * 60


def test_the_size_of_a_block_is_taken_once_for_all_scopes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plan = _plan("".join(f"<p>Paragraph {number}.</p>" for number in range(40)))
    sizes = _calls(monkeypatch, analysis, "_block_size")

    scopes = analysis.build_analysis_scopes(
        plan, max_input_bytes=2_000, context_bytes=0
    )

    assert len(sizes) == len(plan.blocks)
    assert len(scopes) > 1
    for scope in scopes:
        part = [block for block in plan.blocks if block.id in scope.block_ids]
        assert scope.source_bytes == len(
            analysis.canonical_json(
                {
                    "blocks": list(scope.block_ids),
                    "heading_path": [item.to_dict() for item in scope.heading_path],
                }
            ).encode()
        ) + sum(analysis._block_size(block) for block in part)


def test_a_finished_analysis_is_not_divided_again(
    monkeypatch: pytest.MonkeyPatch, app: Any
) -> None:
    plan = _plan("<h1>One</h1><p>Text.</p><h1>Two</h1><p>More.</p>")
    done = analysis.build_analysis_scopes(plan)
    monkeypatch.setattr(runtime, "discover_analysis_scopes", lambda *_a, **_k: done)
    planned = _calls(monkeypatch, runtime, "build_analysis_scopes")
    monkeypatch.setattr(
        runtime, "_analysis_packet_fits", lambda *_a, **_k: pytest.fail("measured")
    )

    scopes = runtime._analysis_scopes_for_operation(
        plan=plan,
        operation=SimpleNamespace(id="operation-1"),
        source_plan=SimpleNamespace(plan_hash=plan.plan_hash),
        phase={"scope_planner_contract": "any"},
        budget={},
        token_counter=None,
    )

    assert scopes == done
    assert planned == []


_SENTENCES = (
    "The teacher walked along the river with a pupil",
    "Every monastery in the valley keeps its own calendar",
    "Nobody remembers who carried the bell to the mountain",
    "A letter from the capital arrived after the harvest",
)


def _sentence_plan() -> Any:
    return _plan(
        "".join(
            f"<p>{_SENTENCES[number % 4]} {number // 4 * 'again '}today.</p>"
            for number in range(40)
        )
    )


def _all_matches(query: Any, units: tuple[Any, ...]) -> set[tuple[str, str]]:
    """Compare the query with every sentence, as the definition says."""

    return {
        (unit.block.id, "exact" if unit.exact_key == query.exact_key else "approximate")
        for unit in units
        if unit.exact_key == query.exact_key
        or precedent.dice_similarity(query.normalized, unit.normalized) >= 0.85
    }


def test_similar_sentences_are_found_through_their_rarest_parts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plan = _sentence_plan()
    index = precedent._sentence_index(plan)
    block_ids = {block.id for block in plan.blocks}
    built = _calls(monkeypatch, precedent, "_unique_character_trigrams")
    found = 0
    for query in index.units:
        matches = precedent._candidate_matches(query, index, block_ids)
        assert {(unit.block.id, kind) for unit, kind, _ in matches} == _all_matches(
            query, index.units
        )
        found += len(matches)
    assert found > len(index.units)
    built.clear()
    precedent._candidate_matches(index.units[0], index, block_ids)
    assert len(built) <= 1 + len(plan.blocks) // 4
    # Only sentences of blocks that have a translation count.
    assert precedent._candidate_matches(index.units[0], index, set()) == []


def test_the_sentences_of_a_book_are_indexed_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plan = _sentence_plan()
    read = _calls(monkeypatch, precedent, "_units")

    index = precedent._sentence_index(plan)

    assert precedent._sentence_index(plan) is index
    assert len(read) == 1
    assert all(type(numbers) is array for numbers in index.by_trigram.values())


def test_the_block_before_a_window_is_looked_for_from_there(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plan = _plan(f"<p>{_SENTENCES[0]}.</p>" * 200)
    read = _calls(monkeypatch, context, "normalize_context_text")

    nearest: Iterator[Any] = context._predecessor_candidates(plan, plan.blocks[150])

    assert next(nearest) is plan.blocks[149]
    assert len(read) == 1


class _Dictionary:
    available = True

    def __init__(self, known: set[str]) -> None:
        self.language = "en_US"
        self.known = known
        self.asked: list[str] = []

    def check(self, word: str) -> bool:
        return word in self.known

    def suggest(self, word: str) -> tuple[str, ...]:
        self.asked.append(word)
        return ("of the",) if word == "ofthe" else ()


@pytest.mark.parametrize("spelling", [True, False])
def test_suggestions_are_asked_for_only_where_a_finding_shows_them(
    *, spelling: bool
) -> None:
    dictionary = _Dictionary({"of", "the", "text"})
    names = [f"Zqx{chr(97 + number)}vrk" for number in range(20)]

    findings = qa._linguistic_findings(
        workspace=SimpleNamespace(record=SimpleNamespace(id="plan-1")),
        pages={},
        block=SimpleNamespace(id="block-1", order=1, role="paragraph"),
        target_version=1,
        source_text="",
        target_text=" ".join([*names, "ofthe", "text"]),
        target_dictionary=dictionary,
        source_dictionary=SimpleNamespace(available=False),
        accepted_words=set(),
        include_spelling=spelling,
    )

    shown = names[: qa.MAX_SPELL_FINDINGS_PER_BLOCK] if spelling else []
    assert dictionary.asked == [*shown, "ofthe"]
    assert [item["code"] for item in findings].count("joined-token") == 1


def test_a_word_is_looked_up_once_for_all_checks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked: list[str] = []

    def suggest(word: str) -> list[str]:
        asked.append(word)
        return ["one"]

    qa._SUGGESTIONS.clear()
    for signature in ("one", "one", "two"):
        dictionary = qa._EnchantDictionary("xx")
        dictionary.signature = signature
        dictionary._dictionary = SimpleNamespace(suggest=suggest)
        assert dictionary.suggest("onee") == ("one",)
    assert asked == ["onee", "onee"]
    qa._SUGGESTIONS.clear()


def test_a_failed_lookup_is_tried_again(monkeypatch: pytest.MonkeyPatch) -> None:
    answers = iter([RuntimeError("no dictionary"), ["one"]])

    def suggest(_word: str) -> list[str]:
        answer = next(answers)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(qa, "_SUGGESTIONS", type(qa._SUGGESTIONS)(8))
    dictionary = qa._EnchantDictionary("xx")
    dictionary._dictionary = SimpleNamespace(suggest=suggest)

    assert dictionary.suggest("onee") == ()
    assert dictionary.suggest("onee") == ("one",)


def test_a_very_long_word_is_not_cut_at_every_letter() -> None:
    dictionary = _Dictionary({"of", "the"})
    dictionary.check = lambda _word: pytest.fail("looked up a part")  # type: ignore[method-assign]

    assert not qa._reads_as_two_words("x" * 65_536, dictionary)


@pytest.mark.parametrize(
    ("table", "column"),
    [
        ("translation_target_block_revision", "parent_revision_id"),
        ("translation_window_attempt", "retry_of_attempt_id"),
        ("translation_window_attempt", "rebase_of_attempt_id"),
        ("translation_segment", "merged_into_id"),
    ],
)
def test_the_children_of_a_deleted_row_are_found_by_an_index(
    app: Any, table: str, column: str
) -> None:
    steps = db.session.execute(
        text(f"EXPLAIN QUERY PLAN SELECT 1 FROM {table} WHERE {column} = 'x'")
    ).all()

    assert [step for step in steps if "SCAN" in step[-1]] == []
