"""Windows hold as much text as an agent can use, and a submission is checked fully."""

from __future__ import annotations

import json
import random
import re
import time
from importlib import import_module
from typing import Any

import pytest
import test_translator_block_translation as _block
from test_translator_window_attempts import _state, _window
from test_translator_window_attempts import app as app

_ROOT = "iarf" + "_assistant"
_translator = f"{_ROOT}.addons.translator"
_contract = import_module(f"{_translator}.window_contract")
_execution = import_module(f"{_translator}.window_execution")
_markup = import_module(f"{_translator}.compact_markup")
_places = import_module(f"{_translator}.fixed_places")
_preflight = import_module(f"{_translator}.passive_preflight")
_rendering = import_module(f"{_translator}.target_rendering")
_translation = import_module(f"{_translator}.block_translation")
_validation = import_module(f"{_translator}.target_validation")
_config = import_module(f"{_translator}.block_workflow_config")
BlockContractError = import_module(f"{_translator}.block_contract").BlockContractError

PLAIN = _contract.WRITABLE_SOURCE_CONTRACT_VERSION
NOTES = _contract.NOTES_WRITABLE_SOURCE_CONTRACT_VERSION
STUDY = _contract.STUDY_NOTES_WRITABLE_SOURCE_CONTRACT_VERSION
SINGLE_COPY = _contract.SINGLE_COPY_WRITABLE_SOURCE_CONTRACT_VERSION
LOCATED = _contract.LOCATED_SOURCE_WRITABLE_CONTRACT_VERSION

SOURCE = (
    "<html><body>"
    "<p>One <em>two</em> and <em>three</em><br>four &amp; five.</p>"
    '<p>See <a href="#n1" epub:type="noteref">1</a> and <a href="#n2">the '
    "<strong>second</strong></a> or <strong>third</strong>.</p>"
    "<ul><li>First</li><li>Second <code>x = 1</code> item</li></ul>"
    '<p><em>Wholly <span lang="de">wrapped</span></em></p>'
    '<figure><img src="a.png" alt="A map"><figcaption>Map.</figcaption></figure>'
    '<p id="n1">Note one.</p><p id="n2">Note two.</p>'
    '<p>Read <a href="#n1">the report&nbsp;</a>of <em>1999</em>.</p>'
    "<p>In the 19<sup>th</sup> century, H<sub>2</sub>O."
    '<sup><a href="#n2" epub:type="noteref">2</a></sup></p>'
    "</body></html>"
)


# What grammar moves, and what keeps its order.
MOVING = (
    "<html><body>"
    "<p>Replace <code>foo</code> with <code>bar</code> in {{name}} by {{day}}.</p>"
    '<p>From <a href="#a">Berlin</a> to <a href="#b"><code>R</code> town</a>.</p>'
    '<p>The <i lang="la">mos maiorum</i> and the <i lang="la">res publica</i>.</p>'
    '<p>One<a href="#a" epub:type="noteref">1</a> two'
    '<a href="#b" epub:type="noteref">2</a> end.</p>'
    '<p>Ada<br><a href="#a">Street</a> 5<br>London</p>'
    "<p>Call <code>a</code><code>b</code> now.</p>"
    '<p>A <a href="#a"><em>red</em> door</a> and a <a href="#b"><em>blue</em> or '
    "<em>green</em> one</a>, <em>always</em>.</p>"
    '<p>Use <a href="#a"><code>open</code></a> before '
    '<a href="#b"><code>close</code></a>.</p>'
    '<p id="a" role="doc-footnote">A note.</p><p id="b" role="doc-footnote">B.</p>'
    "</body></html>"
)

NUMBERED = (
    "<html><body>"
    '<p>Red<sup role="doc-noteref">1</sup> and blue<sup role="doc-noteref">2</sup>.</p>'
    '<p>See<a href="#a" role="doc-noteref">ii</a> and'
    '<a href="#b" role="doc-noteref">iii</a> there.</p>'
    '<p>Use <a href="#a"><code>utf8</code></a> before '
    '<a href="#b"><code>sha256</code></a>.</p>'
    '<p>One<a href="#a" role="doc-noteref">&dagger;</a> two'
    '<a href="#b" role="doc-noteref">&Dagger;</a> end.</p>'
    "<p>Of <code>x<sup>1</sup></code> and <code>y<sup>2</sup></code>.</p>"
    '<p>Now<span role="doc-noteref">3</span> and'
    ' then<span role="doc-noteref">4</span>.</p>'
    '<p id="a" role="doc-footnote">A note.</p><p id="b" role="doc-footnote">B.</p>'
    "</body></html>"
)


def _source_blocks(plan: Any) -> list[dict[str, Any]]:
    return [
        _markup.compact_source_block(block, number=n, implicit_outer_wrappers=True)
        for n, block in enumerate(plan.blocks, 1)
    ]


def _request(blocks: list[dict[str, Any]], version: str) -> dict[str, Any]:
    writable = json.dumps({"contract_version": version, "blocks": blocks})
    return {
        "source": "translator_block_translation_window",
        "messages": [
            {
                "role": "user",
                "content": f"Go.\n[writable_source target_language=pl]\n{writable}",
            }
        ],
    }


def _errors(
    blocks: list[dict[str, Any]], results: object, version: str = PLAIN
) -> list[dict[str, Any]]:
    checked = _preflight.preflight_completion(
        _request(blocks, version), {"content": {"results": results}}
    )
    return checked["validation_errors"]


def _require_filled(plan: Any, normalized: Any) -> None:
    """What the worker checks in a new answer after it is normalised."""

    aligned = isinstance(normalized[0], tuple)
    candidates = normalized[0] if aligned else normalized
    for block, candidate in zip(plan.blocks, candidates, strict=True):
        _validation.require_filled_elements(block, candidate)


def _accepted_by_worker(state: Any, results: object, version: str = PLAIN) -> bool:
    _project, plan, record, _operation = state
    try:
        normalized = _execution.normalize_window_response(
            {"results": results},
            plan=plan,
            plan_id=record.id,
            window=_window(plan),
            writable_source_contract_version=version,
        )
        _require_filled(plan, normalized)
    except BlockContractError:
        return False
    return True


def _results(blocks: list[dict[str, Any]], **more: object) -> list[dict[str, Any]]:
    return [
        {"n": row["n"], "content": row["content"], "fields": row["fields"], **more}
        for row in blocks
    ]


def _distorted(content: str, chance: random.Random) -> str:
    """Delete, repeat, swap or rewrite pieces of a fragment, as a model might."""

    pieces = re.findall(r"<[^>]+>|[^<]+", content)
    for _ in range(chance.randint(1, 2)):
        if not pieces:
            break
        at = chance.randrange(len(pieces))
        other = chance.randrange(len(pieces))
        action = chance.choice(["delete", "repeat", "swap", "swap", "text", "marker"])
        if action == "delete":
            del pieces[at]
        elif action == "repeat":
            pieces.insert(other, pieces[at])
        elif action == "swap":
            pieces[at], pieces[other] = pieces[other], pieces[at]
        elif action == "text":
            pieces[at] = chance.choice(
                ["", " ", "Tora", "&nbsp;", "a & b", "&amp;nbsp;"]
            )
        else:
            pieces.insert(at, "<sb/>")
    return "".join(pieces)


@pytest.mark.parametrize("source", [SOURCE, MOVING, NUMBERED])
def test_a_submission_is_refused_exactly_when_the_worker_would_refuse_it(app, source):
    state = _state(source)
    blocks = _source_blocks(state[1])
    assert _errors(blocks, _results(blocks)) == []
    chance = random.Random(7)
    refused = accepted = 0
    for _ in range(600):
        results = _results(blocks)
        row = chance.choice(results)
        row["content"] = _distorted(row["content"], chance)
        worker = _accepted_by_worker(state, results)
        errors = _errors(blocks, results)
        assert (errors == []) is worker, (row, errors)
        refused += not worker
        accepted += worker
    assert refused > 100 and accepted > 50


@pytest.mark.parametrize(
    ("number", "order", "code"),
    [
        # Japanese and German put the second name first.
        (1, r"(<code>.*?</code>)(.*)(<code>.*?</code>)", None),
        (1, r"(<lit[^>]*>\{\{name.*?</lit>)(.*)(<lit[^>]*>\{\{day.*?</lit>)", None),
        (2, r"(<a.*?</a>)( to )(<a.*?</a>)", None),
        (3, r"(<i.*?</i>)(.*)(<i.*?</i>)", None),
        (5, r"(Ada)(<br[^>]*/>)(<a.*?</a>)", None),
        (7, r"(<a.*?</a>)( and a )(<a.*?</a>)", None),
        (8, r"(<a.*?</a>)( before )(<a.*?</a>)", None),
        # Notes are numbered in the order of their places.
        (4, r"(<a.*?</a>)(.*)(<a.*?</a>)", "target-fixed-token-order"),
        # Fixed texts that touch each other are one text.
        (6, r"(<code>.*?</code>)()(<code>.*?</code>)", "target-fixed-token-order"),
        # A fixed text stays in its link.
        (2, r"(<a r=.[0-9]+.>)()(<code>.*?</code>)", "target-fixed-reference-order"),
    ],
)
def test_links_and_terms_move_where_grammar_needs_it(app, number, order, code):
    _check_move(MOVING, number, order, code)


@pytest.mark.parametrize(
    ("number", "element", "moves"),
    [
        (1, "sup", False),
        (2, "a", False),
        (4, "a", False),
        (6, "span", False),
        # A digit in a name or a power does not make it a note.
        (3, "a", True),
        (5, "code", True),
    ],
)
def test_only_notes_have_to_keep_their_order(app, number, element, moves):
    order = rf"(<{element}\b.*?</{element}>)(.*)(<{element}\b.*?</{element}>)"
    code = None if moves else "target-fixed-token-order"
    _check_move(NUMBERED, number, order, code)


def test_a_long_number_is_read_quickly_and_is_no_note():
    before = time.perf_counter()
    assert not _places.is_note_mark("1" + " -" * 50_000 + "x")
    assert time.perf_counter() - before < 1
    assert _places.is_note_mark(" " * 100 + "12 ")


def _check_move(source: str, number: int, order: str, code: str | None) -> None:
    state = _state(source)
    blocks = _source_blocks(state[1])
    results = _results(blocks)
    row = results[number - 1]
    moved = re.sub(order, r"\3\2\1", row["content"], count=1)
    assert moved != row["content"], row["content"]
    row["content"] = moved
    assert [error["code"] for error in _errors(blocks, results)] == [code] * bool(code)
    assert _accepted_by_worker(state, results) is (code is None)


@pytest.mark.parametrize(
    ("number", "was", "now"),
    [(2, "<strong>", "<u>"), (4, "<em>", ""), (9, '<a r="1">', "")],
)
def test_a_refusal_says_which_block_it_is_about(app, number, was, now):
    state = _state(SOURCE)
    _project, plan, record, _operation = state
    results = _results(_source_blocks(plan))
    row = next(row for row in results[number - 1 :] if was in row["content"])
    row["content"] = row["content"].replace(was, now, 1)
    with pytest.raises(BlockContractError) as refused:
        _execution.normalize_window_response(
            {"results": results},
            plan=plan,
            plan_id=record.id,
            window=_window(plan),
            writable_source_contract_version=PLAIN,
        )
    assert refused.value.block_number == row["n"]


def test_moved_links_and_terms_are_in_the_finished_document(app):
    state = _state(MOVING)
    _project, plan, record, _operation = state
    results = _results(_source_blocks(plan))
    for row in results[:3]:
        row["content"] = re.sub(
            r"^(.*?)(<(code|a|i)\b.*?</\3>)(.*)(<\3\b.*</\3>)",
            r"\1\5\4\2",
            row["content"],
        )
    candidates = _execution.normalize_window_response(
        {"results": results},
        plan=plan,
        plan_id=record.id,
        window=_window(plan),
        writable_source_contract_version=PLAIN,
    )
    document = _rendering.render_target_document(
        plan,
        record.id,
        {block.id: found for block, found in zip(plan.blocks, candidates, strict=True)},
        target_language="en",
    )
    checked = _rendering.validate_target_semantic_document(document)
    assert checked.valid, checked
    words = re.sub(r"<[^>]+>", "", document)
    assert "Replace bar with foo in" in words
    assert "From R town to Berlin." in words
    assert "The res publica and the mos maiorum." in words


@pytest.mark.parametrize(
    ("number", "was", "now", "accepted"),
    [
        # A link and a raised number need what they stand for.
        (
            2,
            "the <strong>second</strong></a>",
            "<strong></strong></a>the second",
            False,
        ),
        (-1, "<sub>2</sub>", "<sub></sub>2", False),
        (-1, "O.<sup><a", "O.<sup></sup><a", False),
        # A space that stays behind, also a fixed one, does not fill a link.
        (-2, '<a r="1">the report', 'the report<a r="1">', False),
        # Emphasis and the letters of an ordinal may have no counterpart.
        (-2, "<em>1999</em>", "<em></em>1999", True),
        (1, "<em>two</em>", "<em></em>two", True),
        (-1, "19<sup>th</sup>", "XIX<sup></sup>", True),
    ],
)
def test_no_link_or_raised_number_is_left_empty(app, number, was, now, accepted):
    state = _state(SOURCE)
    blocks = _source_blocks(state[1])
    results = _results(blocks)
    row = results[number if number < 0 else number - 1]
    assert was in row["content"], row["content"]
    row["content"] = row["content"].replace(was, now)
    if now.endswith("</sup><a"):
        row["content"] = row["content"].replace("</a></sup>", "</a>")
    errors = _errors(blocks, results)
    assert [error["code"] for error in errors] == (
        [] if accepted else ["target-element-empty"]
    )
    assert _accepted_by_worker(state, results) is accepted


def _note(anchor: object, body: object = "Ok.") -> dict[str, object]:
    return {"anchor": anchor, "body": body}


@pytest.mark.parametrize("version", [NOTES, STUDY])
def test_notes_are_refused_exactly_when_the_worker_would_refuse_them(app, version):
    state = _state(SOURCE)
    blocks = _source_blocks(state[1])
    anchors = ["One", "two", "three", "One two", "four & five", "absent", "", "the"]
    chance = random.Random(11)
    verdicts = set()
    for _ in range(300):
        results = [dict(row, notes=[]) for row in _results(blocks)]
        row = chance.choice(results[:2])
        row["notes"] = [
            _note(chance.choice(anchors), chance.choice(["Ok.", "Ok.", "", "x" * 5000]))
            for _ in range(chance.randint(1, 3))
        ]
        worker = _accepted_by_worker(state, results, version)
        errors = _errors(blocks, results, version)
        assert (errors == []) is worker, (row, errors)
        verdicts.add(worker)
    assert verdicts == {True, False}


def _aligned_packet(state: Any, version: str, profile: str) -> dict[str, Any]:
    """The request of a real sentence-aligned window, as an agent receives it."""

    _project, plan, record, _operation = state
    execution = _block._profile()
    config = _block._config(plan, record, execution)
    config.update(writable_source_contract_version=version, annotation_profile=profile)
    packet = _translation.build_window_material(
        plan=plan,
        source_plan_id=record.id,
        window=_block._window(plan),
        frozen_config=config,
        workflow_config=_block._workflow_config(),
        execution_profile=execution,
        source_plan_record=record,
        include_continuity=False,
        token_counter=_block._counter,
    ).packet
    return {
        "source": "translator_block_translation_window",
        "messages": [dict(message) for message in packet.messages],
    }


def _aligned_results(request: dict[str, Any]) -> list[dict[str, Any]]:
    """Every block as one sentence that stands for all its source sentences."""

    writable = json.loads(request["messages"][-1]["content"].rsplit("]\n", 1)[1])
    return [
        {
            "n": row["n"],
            "content": row["content"] + ("<sb/>" if row["content"] else ""),
            "fields": [
                field
                if row["content"]
                else {**field, "value": field["value"] + "<sb/>"}
                for field in row["fields"]
            ],
            "notes": [],
            "alignment": {
                "groups": [
                    {
                        "source": list(range(1, len(row["sentences"]) + 1)),
                        "target": [1],
                    }
                ]
            },
        }
        for row in writable["blocks"]
    ]


@pytest.mark.parametrize("version", [PLAIN, SINGLE_COPY, LOCATED])
def test_a_result_number_may_be_written_as_a_decimal(app, version):
    state = _block._state(SOURCE)
    if version == PLAIN:
        blocks = _source_blocks(state[1])
        request, results = _request(blocks, version), _results(blocks)
    else:
        request = _aligned_packet(state, version, "none")
        results = _aligned_results(request)

    def errors(number: object) -> list[dict[str, Any]]:
        answer = {"results": [{**results[0], "n": number}, *results[1:]]}
        content = json.dumps(answer)
        checked = _preflight.preflight_completion(request, {"content": content})
        return checked["validation_errors"]

    assert errors(1.0) == []
    for wrong in (True, 2, 1.5, "1", None):
        assert [item["code"] for item in errors(wrong)] == ["compact-result-number"]


@pytest.mark.parametrize("version", [SINGLE_COPY, LOCATED])
@pytest.mark.parametrize("profile", ["none", "study"])
def test_an_aligned_submission_is_judged_as_by_the_worker(app, version, profile):
    state = _block._state(SOURCE)
    _project, plan, record, _operation = state
    request = _aligned_packet(state, version, profile)
    whole = _aligned_results(request)
    chance = random.Random(3)

    def worker_accepts(content: object) -> bool:
        try:
            normalized = _execution.normalize_window_response(
                content,
                plan=plan,
                plan_id=record.id,
                window=_block._window(plan),
                writable_source_contract_version=version,
                annotation_profile=profile,
                target_language="pl",
            )
            _require_filled(plan, normalized)
        except BlockContractError:
            return False
        return True

    def errors(content: object) -> list[dict[str, Any]]:
        checked = _preflight.preflight_completion(request, {"content": content})
        return checked["validation_errors"]

    assert errors({"results": whole}) == []
    fenced = "```json\n" + json.dumps({"results": whole}) + "\n```"
    assert worker_accepts(fenced)
    assert errors(fenced) == []
    verdicts = []
    for _ in range(400):
        results = json.loads(json.dumps(whole))
        row = chance.choice(results)
        change = chance.choice(["content", "content", "groups", "note", "role"])
        if change == "content":
            row["content"] = _distorted(row["content"], chance)
        elif change == "groups":
            row["alignment"]["groups"] = chance.choice(
                [
                    [],
                    [{"source": [1], "target": [1]}],
                    [{"source": [1, 2], "target": [1]}],
                ]
            )
        elif change == "note":
            row["notes"] = [_note(chance.choice(["One", "First", "absent"]))]
        else:
            row["role"] = chance.choice(["paragraph", "list_item"])
        worker = worker_accepts({"results": results})
        found = errors({"results": results})
        assert (found == []) is worker, (change, row, found)
        verdicts.append(worker)
    assert verdicts.count(True) > 40
    assert verdicts.count(False) > 100


@pytest.mark.parametrize(
    "spelling", ["\u2018One\u2019", "&lsquo;One&rsquo;", "&amp;lsquo;One&amp;rsquo;"]
)
@pytest.mark.parametrize("source", ["One", "Write &amp;lsquo; here"])
def test_a_note_finds_its_text_however_a_quote_is_spelled(app, spelling, source):
    state = _state(f"<html><body><p>{source}</p></body></html>")
    blocks = _source_blocks(state[1])
    for anchor in ("\u2018One\u2019", "&lsquo;One\u2019", "One"):
        results = [
            dict(row, content=spelling, notes=[_note(anchor)])
            for row in _results(blocks)
        ]
        worker = _accepted_by_worker(state, results, STUDY)
        assert (_errors(blocks, results, STUDY) == []) is worker, anchor


def test_every_wrong_note_is_named(app):
    blocks = _source_blocks(_state(SOURCE)[1])
    results = [dict(row, notes=[]) for row in _results(blocks)]
    results[0]["notes"] = [_note("One"), _note("absent")]
    results[2]["notes"] = [_note("also absent")]
    paths = [error["path"] for error in _errors(blocks, results, STUDY)]
    assert paths == ["/content/results/0/notes/1", "/content/results/2/notes/0"]


def test_too_many_notes_are_refused_before_each_is_looked_up(app, monkeypatch):
    blocks = _source_blocks(_state(SOURCE)[1])
    results = [dict(row, notes=[]) for row in _results(blocks)]
    results[0]["notes"] = [_note("absent")] * 7
    looked_up: list[Any] = []
    monkeypatch.setattr(
        _preflight,
        "validate_note_candidates",
        lambda notes, *_args, **_kwargs: looked_up.extend(notes),
    )
    assert [(e["path"], e["code"]) for e in _errors(blocks, results, STUDY)] == [
        ("/content/results/0/notes", "block-note-block-cap")
    ]
    assert looked_up == []


def _planned(texts: list[str], settings: dict[str, Any]) -> list[int]:
    """The number of blocks in each window of a project with these settings."""

    _project, plan, record, _operation = _block._state(
        "<html><body>" + "".join(f"<p>{text}</p>" for text in texts) + "</body></html>"
    )
    profile = _block._profile()
    planned = _translation.plan_ordered_window_materials(
        plan=plan,
        source_plan_id=record.id,
        frozen_config=_block._config(plan, record, profile),
        workflow_config=_block._workflow_config(),
        execution_profile=profile,
        window_profile=_translation.derive_window_profile(
            profile, **_translation.window_limits(settings)
        ),
        token_counter=_block._counter,
    )
    return [len(material.window.block_ids) for material in planned.materials]


@pytest.mark.parametrize(
    ("texts", "settings", "expected"),
    [
        # Short blocks go together, up to 32.
        (["Item."] * 40, {}, [32, 8]),
        # About 8 KB of text, whatever the number of blocks.
        (["ab" * 500] * 20, {}, [8, 8, 4]),
        # The first four go together however long they are, as they always did.
        (["ab" * 1500] * 6, {}, [4, 2]),
        # A number that somebody chose is taken literally.
        (["Item."] * 10, {"translation_batch_max_blocks": 4}, [4, 4, 2]),
        (["ab" * 500] * 12, {"translation_batch_max_blocks": 12}, [12]),
    ],
)
def test_windows_are_sized_by_text_unless_a_limit_is_set(
    app, texts, settings, expected
):
    assert _planned(texts, settings) == expected


def test_only_automatic_windows_get_the_new_profile():
    profile = _block._profile()
    chosen = _translation.derive_window_profile(
        profile, **_translation.window_limits({"translation_batch_max_blocks": 4})
    ).to_dict()
    automatic = _translation.derive_window_profile(
        profile, **_translation.window_limits({})
    ).to_dict()
    assert chosen["profile_version"] == "5"
    assert "target_source_bytes" not in chosen
    assert automatic["profile_version"] == "6"
    assert automatic["target_source_bytes"] == 8_000
    for frozen in (chosen, automatic):
        assert _config._normalize_window_profile(frozen) == frozen
    with pytest.raises(BlockContractError):
        _translation.derive_window_profile(
            profile, profile_version="5", target_source_bytes=8_000
        )
