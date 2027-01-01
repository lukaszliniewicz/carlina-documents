"""The analysis of a book in numbered packets, from the plan to the artifacts."""

from __future__ import annotations

import json
from collections import Counter
from importlib import import_module
from types import SimpleNamespace
from typing import Any

import pytest
from test_translator_block_analysis import _plan
from test_translator_block_workflow_e2e import (
    ExternalWorkPending,
    _DeterministicProvider,
    _findings,
    _generated,
    _PassiveHarness,
    _state,
)
from translator_work_support import app as app
from translator_work_support import db, models, workspace

_translator = workspace.__package__
analysis = import_module(f"{_translator}.block_analysis")
config = import_module(f"{_translator}.block_workflow_config")
contract = import_module(f"{_translator}.block_contract")
numbered = import_module(f"{_translator}.numbered_analysis")
preflight = import_module(f"{_translator}.passive_preflight")
scope_contract = import_module(f"{_translator}.analysis_scope_contract")

BRIEF = {"purpose": "a scholarly edition", "readers": "philosophers"}
WIDE = "\U00020000"
PHASE: dict[str, Any] = {
    "scope_planner_contract": scope_contract.NUMBERED_ANALYSIS_PLANNER_CONTRACT,
    "document": {
        "title": "La pens\u00e9e",
        "source_language": "fr",
        "target_language": "pl",
        "translation_brief": BRIEF,
    },
}


def _book(sections: int, *, paragraphs: int = 7) -> Any:
    return _plan(
        "".join(
            f"<h2>Chapitre {section}</h2>"
            + "".join(
                f"<p>Phrase {index} du chapitre {section}.</p>"
                for index in range(paragraphs)
            )
            for section in range(sections)
        )
    )


def _parts(plan: Any, most: int, begun: Any = ()) -> Any:
    return analysis.plan_numbered_scopes(
        plan, begun, lambda scope: len(scope.block_ids) <= most
    )


def _shown(packet: Any) -> dict[str, Any]:
    return json.loads(packet["messages"][-1]["content"])


def _part(plan: Any, scope: Any, **findings: Any) -> Any:
    """Answer a packet for one part, as far as the store."""

    packet = analysis.build_analysis_packet(plan, scope, phase=PHASE)
    first = packet["input"]["first_number"]
    answer = {**_findings(_shown(packet), question=False), **findings}
    read = numbered.read_findings(answer, range(first, first + len(scope.block_ids)))
    return analysis.AnalysisMapResult.from_dict(
        numbered.stored_part(read, scope.to_dict(), first), scope
    )


def _term(term: str, translation: str | None, *blocks: int) -> dict[str, Any]:
    return {
        "term": term,
        "variants": [],
        "translation": translation,
        "note": "",
        "confidence": 0.9,
        "blocks": list(blocks),
    }


# --- Parts ---


def test_a_book_is_divided_into_few_parts_that_end_before_a_heading() -> None:
    plan = _book(60)
    assert len(plan.blocks) == 480
    parts = _parts(plan, 100)
    assert len(parts) == 5
    roles = {block.id: block.role for block in plan.blocks}
    assert all(roles[part.block_ids[0]] == "heading" for part in parts)
    assert [item for part in parts for item in part.block_ids] == [
        block.id for block in plan.blocks
    ]
    # A later part is told under which headings it stands.
    assert [entry.text for entry in parts[1].heading_path][-1] == "Chapitre 11"


def test_a_section_that_is_too_long_is_divided_at_a_block() -> None:
    parts = _parts(_book(1, paragraphs=99), 30)
    assert [len(part.block_ids) for part in parts] == [30, 30, 30, 10]


def test_parts_that_were_asked_for_stay_as_they_are() -> None:
    plan = _book(60)
    begun = _parts(plan, 100)[:2]
    again = _parts(plan, 200, begun)
    assert again[:2] == begun
    assert len(again) == 4
    with pytest.raises(contract.BlockContractError, match="scope-drift"):
        _parts(plan, 100, begun[1:])


def test_a_block_that_does_not_fit_alone_is_named() -> None:
    with pytest.raises(contract.BlockContractError, match="analysis-oversized-block"):
        _parts(_book(1), 0)


# --- Packets ---


def test_a_packet_names_the_book_and_numbers_its_blocks() -> None:
    plan = _book(4)
    second = _parts(plan, 16)[1]
    packet = analysis.build_analysis_packet(plan, second, phase=PHASE)
    text = str(packet["messages"])
    assert not [block.id for block in plan.blocks if block.id in text]
    assert plan.plan_hash not in text
    shown = _shown(packet)
    assert shown["document"] == PHASE["document"]
    assert shown["earlier_headings"] == ["Chapitre 0", "Chapitre 1"]
    assert shown["blocks"][0] == {
        "n": 17,
        "role": "heading",
        "content": "Chapitre 2",
    }
    assert "json_schema" in shown["response_contract"]


def test_the_findings_of_all_parts_keep_their_numbers() -> None:
    plan = _book(4)
    parts = [
        _part(plan, scope, terms=[_term("id\u00e9e", "idea", 1 + 16 * index, 3, 20)])
        for index, scope in enumerate(_parts(plan, 16))
    ]
    packet = analysis.build_reduce_packet(parts, phase=PHASE)
    shown = _shown(packet)
    assert [part["blocks"] for part in shown["parts"]] == [[1, 16], [17, 32]]
    assert [part["terms"][0]["blocks"] for part in shown["parts"]] == [[1, 3], [17, 20]]
    assert plan.blocks[0].id not in str(packet["messages"])
    answer = _findings(shown, question=True) | {
        "terms": [_term("id\u00e9e", "idea", 17)]
    }
    whole = numbered.stored_whole(
        numbered.read_findings(answer, numbered.packet_numbers(shown)),
        source_plan_hash=plan.plan_hash,
        scope_hashes=packet["input"]["scope_hashes"],
        block_ids=packet["input"]["mapped_block_ids"],
    )
    assert whole["glossary_proposals"][0]["source_block_ids"] == [plan.blocks[16].id]
    assert whole["unresolved"][0]["source_block_ids"] == [plan.blocks[0].id]


# --- Answers ---


def test_a_share_beyond_its_bounds_counts_as_the_bound() -> None:
    share = numbered.__dict__["_Share"]()
    values = [10**400, float("inf"), 1, 0.4, -3]
    assert [share.read(value, "", range(1)) for value in values] == [1, 1, 1, 0.4, 0]


def test_an_answer_is_read_generously() -> None:
    answer = _findings({}, question=False)
    del answer["prohibitions"]
    answer["entities"] = [
        {"name": " Kant ", "type": "person", "aliases": None, "blocks": [9, 2, 2, 77]}
    ]
    fenced = f"```json\n{json.dumps(answer)}\n```"
    read = numbered.read_findings(
        {"role": "assistant", "content": fenced}, range(1, 10)
    )
    assert read["prohibitions"] == []
    assert read["entities"] == [
        {"name": "Kant", "type": "person", "aliases": [], "blocks": [2, 9]}
    ]


@pytest.mark.parametrize(
    ("change", "code", "path"),
    [
        ({"summary": " "}, "empty", "summary"),
        ({"summary": "x" * 4_001}, "too-long", "summary"),
        ({"register": ["formal"]}, "text", "register"),
        ({"guidance": "Be brief."}, "list", "guidance"),
        ({"domains": ["law"] * 17}, "too-many", "domains"),
        ({"unknown": 1}, "shape", ""),
        (
            {"terms": [_term("a", "b", 1), _term("c", "d", 12)]},
            "blocks",
            "terms/1/blocks",
        ),
        (
            {"terms": [_term("a", "b", 1) | {"confidence": "high"}]},
            "number",
            "terms/0/confidence",
        ),
        (
            {"terms": [_term("a", "b", 1) | {"confidence": float("nan")}]},
            "number",
            "terms/0/confidence",
        ),
        # Every entry is short enough, but the whole could not be stored.
        (
            {
                "entities": [
                    {
                        "name": WIDE * numbered.MAX_NAME,
                        "type": "person",
                        "aliases": [WIDE * numbered.MAX_NAME] * 2,
                        "blocks": [1],
                    }
                ]
                * 200
            },
            "too-long",
            "",
        ),
    ],
)
def test_the_check_at_submission_says_where_an_answer_is_wrong(
    change: dict[str, Any], code: str, path: str
) -> None:
    plan = _book(1)
    (scope,) = _parts(plan, 99)
    packet = analysis.build_analysis_packet(plan, scope, phase=PHASE)
    answer = _findings(_shown(packet), question=True)

    def check(content: dict[str, Any]) -> Any:
        return preflight.preflight_completion(
            {"source": "translator_block_analysis", "messages": packet["messages"]},
            {
                "content": json.dumps(content, ensure_ascii=False),
                "finish_reason": "stop",
            },
        )

    assert check(answer)["validation_errors"] == []
    assert check(answer | change)["validation_errors"] == [
        {"path": f"/content/{path}".rstrip("/"), "code": f"analysis-answer-{code}"}
    ]


def test_an_answer_to_an_earlier_packet_is_checked_as_well() -> None:
    plan = _book(1)
    (scope,) = _parts(plan, 99)
    packet = analysis.build_analysis_packet(plan, scope, phase={})
    wrong = {"content": json.dumps({"schema_version": "analysis-map-v1"})}
    request = {"source": "translator_block_analysis", "messages": packet["messages"]}
    assert preflight.preflight_completion(request, wrong)["validation_errors"] == [
        {"path": "/content", "code": "analysis-map-keys"}
    ]


def test_every_answer_within_the_limits_can_be_stored() -> None:
    """The limits count characters, and what is stored is limited in bytes."""

    plan = _book(1)
    (scope,) = _parts(plan, 99)
    wide = WIDE
    part = _part(
        plan,
        scope,
        summary=wide * numbered.MAX_SUMMARY,
        audience=wide * numbered.MAX_AUDIENCE,
        register=wide * numbered.MAX_REGISTER,
        guidance=[wide * numbered.MAX_SENTENCES] * numbered.MAX_RULES,
        entities=[
            {
                "name": wide * numbered.MAX_NAME,
                "type": wide * numbered.MAX_KIND,
                "aliases": [],
                "blocks": [1],
            }
        ]
        * 200,
    )
    whole = analysis.reduce_analysis_results([part])
    assert whole.document_brief["summary"] == wide * numbered.MAX_SUMMARY
    assert whole.style_guide["register"] == wide * numbered.MAX_REGISTER
    assert 0 < len(whole.style_guide["guidance"]) < numbered.MAX_RULES


def test_the_whole_of_a_very_long_book_can_be_read_back() -> None:
    blocks = [f"{number:036d}" for number in range(30_000)]
    findings = {
        **_findings({}, question=False),
        "terms": [_term("Geist", "duch", 29_999)],
    }
    numbers = range(1, len(blocks) + 1)

    assert numbered.read_findings(findings, numbers, whole=True)["terms"]
    with pytest.raises(numbered.FindingsError, match="analysis-answer-too-long"):
        numbered.read_findings(findings, numbers)

    shown = {"parts": [{"part": 1, "blocks": [1, len(blocks)]}]}
    request = {
        "source": "translator_block_analysis",
        "messages": [{"role": "user", "content": json.dumps(shown)}],
    }
    answer = {"content": json.dumps(findings), "finish_reason": "stop"}
    checked = preflight.preflight_completion(request, answer)
    assert checked["validation_errors"] == []

    transport, response_format = analysis._reduce_transport(PHASE)
    packet = {
        "input": {
            "transport": transport,
            "response_format": response_format,
            "phase": PHASE,
            "source_plan_hash": "0" * 64,
            "scope_hashes": ["1" * 64],
            "mapped_block_ids": blocks,
        }
    }
    assert list(analysis._reduce_input(packet)[-1]) == blocks


def test_many_parts_are_put_together_without_a_model() -> None:
    plan = _book(40)
    parts = [
        _part(
            plan,
            scope,
            summary=f"Partie {index}. " + "x" * 3_900,
            domains=[f"domain {index}-{item}" for item in range(10)],
            guidance=[f"rule {index}-{item}" for item in range(40)],
            terms=[_term("id\u00e9e", "idea" if index == 3 else None, 1 + 16 * index)],
        )
        for index, scope in enumerate(_parts(plan, 16))
    ]
    assert len(parts) == 20
    whole = analysis.reduce_analysis_results(parts)
    summary = whole.document_brief["summary"]
    assert len(summary.encode()) <= 16_384
    assert all(f"Partie {index}." in summary for index in range(20))
    assert len(whole.document_brief["domains"]) == 32
    (term,) = whole.glossary_proposals
    assert term["target_term"] == "idea"
    assert len(term["source_block_ids"]) == 20


def test_many_short_paragraphs_leave_no_part_out() -> None:
    parts = [
        "\n\n".join(f"Partie {index}, {item}." for item in range(150))
        for index in range(14)
    ]
    summary = numbered._first_paragraphs("\n\n".join(parts))
    assert len(summary.encode()) <= 16_384
    assert all(f"Partie {index}," in summary for index in range(14))

    uneven = [
        "\n\n".join([f"Partie {index}. " + "x" * 200, "y"] * 18) for index in range(5)
    ]
    summary = numbered._first_paragraphs("\n\n".join([*uneven, "Enfin."]))
    assert len(summary.encode()) <= 16_384
    assert summary.endswith("Enfin.")
    assert all(f"Partie {index}." in summary for index in range(5))


def test_a_term_with_two_meanings_keeps_both() -> None:
    plan = _book(1)
    (scope,) = _parts(plan, 99)
    terms = [
        _term("Geist", "mind", 1),
        _term("Recht", "law", 1) | {"variants": ["Rechts"]},
        _term("Geist", "ghost", 2),
        _term("recht", "right", 2),
        _term("Recht", "Law", 3) | {"variants": ["Rechte"]},
        _term("Geist", None, 4) | {"note": "Which one?"},
    ]
    whole = analysis.reduce_analysis_results([_part(plan, scope, terms=terms)])
    assert [
        (term["source_term"], term["target_term"]) for term in whole.glossary_proposals
    ] == [("Geist", "mind"), ("Recht", "law"), ("Geist", "ghost"), ("recht", "right")]
    geist, recht, *_others = whole.glossary_proposals
    assert geist["source_block_ids"] == [scope.block_ids[0], scope.block_ids[3]]
    assert geist["notes"] == "Which one?"
    assert recht["variants"] == ["Rechts", "Rechte"]


def test_an_entry_that_is_too_long_does_not_keep_out_the_next_ones() -> None:
    fitting = numbered.__dict__["_first"]
    assert fitting(["a" * 50, "b" * 500, "c" * 50], 200) == ["a" * 50, "c" * 50]


def test_a_title_with_marks_that_nobody_sees_can_be_frozen() -> None:
    about = config.__dict__["_analysis_document"]
    languages = {"source_language": "de", "target_language": "pl"}
    frozen = about(languages, "\u200bDie \u200e \u2067 Ethik\u200f \n Kants")
    assert frozen["title"] == "Die Ethik Kants"
    assert about(languages, frozen) == frozen


def test_what_an_artifact_cannot_hold_is_refused_as_an_answer() -> None:
    plan = _book(1)
    (scope,) = _parts(plan, 99)
    whole = analysis.reduce_analysis_results([_part(plan, scope)]).to_dict()
    known = {
        "source_plan_hash": plan.plan_hash,
        "scope_hashes": whole["scope_hashes"],
        "mapped_block_ids": scope.block_ids,
    }
    whole["style_guide"]["register"] = (
        "\u0441\u0442\u0440\u043e\u0433\u0438\u0439 " * 60
    )
    assert analysis.parse_analysis_reduce_result(whole, **known)
    whole["document_brief"]["summary"] = "x" * 20_000
    with pytest.raises(contract.BlockContractError, match="analysis-artifact"):
        analysis.parse_analysis_reduce_result(whole, **known)


# --- Whole runs ---


class _Reader(_DeterministicProvider):
    """Finds one term in every packet and keeps what it was asked."""

    def __init__(self, *about: Any) -> None:
        super().__init__(*about)
        self.asked: list[dict[str, Any]] = []

    def completion(self, **options: Any) -> dict[str, Any]:
        answer = super().completion(**options)
        if options["source"] == "translator_block_analysis":
            packet = json.loads(options["messages"][-1]["content"])
            self.asked.append(packet)
            if "map_results" not in packet and "scope" not in packet:
                findings = _findings(packet, question=False)
                first = packet["blocks"][0]["n"] if "blocks" in packet else 1
                findings["terms"] = [_term(f"term {first}", f"termin {first}", first)]
                message = answer["choices"][0]["message"]
                message["content"] = json.dumps(findings)
        return answer


def _analyse(
    application: Any,
    *,
    blocks_in_a_packet: int,
    whole_fits: bool,
    sectioned: bool = False,
) -> Any:
    """Run until the first window is asked for."""

    user, project, record, operation, plan = _state(
        passive=True,
        passive_analysis=True,
        sectioned_analysis=sectioned,
        extra_html="".join(f"<p>Sentence {index}.</p>" for index in range(9)),
    )
    harness = _PassiveHarness(application, user, project, operation)
    provider = _Reader(plan, record)

    def count(**options: Any) -> int:
        try:
            packet = json.loads(options["messages"][-1]["content"])
        except KeyError, TypeError, ValueError:
            return 1
        shown = packet.get("blocks") or packet.get("source_blocks") or ()
        fits = len(shown) <= blocks_in_a_packet and (
            whole_fits or "parts" not in packet
        )
        return 10 if fits else 10_000_000

    harness.service.token_counter = count
    while True:
        with pytest.raises(ExternalWorkPending) as pending:
            harness.run()
        claimed, request = harness.claim(pending.value.work_item_id)
        if claimed.request["source"] != "translator_block_analysis":
            break
        harness.submit(
            claimed, _generated(provider, claimed.request["source"], request)
        )
        harness.reenter()
    evidence = db.session.query(models.TranslationContextArtifactRevision).first()
    steps = Counter(
        row.analysis_kind
        for row in db.session.query(models.TranslationAnalysisAttempt).all()
    )
    return SimpleNamespace(
        asked=provider.asked,
        plan=plan,
        mode=evidence.evidence_json["reduction_mode"],
        terms=[
            item["source_term"] for item in evidence.evidence_json["glossary_proposals"]
        ],
        parts=steps[analysis.ANALYSIS_KIND],
        consolidations=steps[analysis.ANALYSIS_REDUCE_KIND],
    )


def test_a_book_in_one_part_is_asked_about_once(app: Any) -> None:
    run = _analyse(app, blocks_in_a_packet=99, whole_fits=True)
    assert (run.parts, run.consolidations) == (1, 0)
    assert run.terms == ["term 1"]
    about = run.asked[0]["document"]
    assert about["target_language"] and about["title"]


def test_the_parts_of_a_long_book_are_put_together(app: Any) -> None:
    run = _analyse(app, blocks_in_a_packet=5, whole_fits=True)
    assert run.parts > 1
    assert run.consolidations == 1
    assert run.mode == "provider"
    assert len(run.asked) == run.parts + 1
    assert run.terms == ["term 1"]


def test_findings_that_do_not_fit_one_packet_are_put_together_here(app: Any) -> None:
    run = _analyse(app, blocks_in_a_packet=5, whole_fits=False)
    assert run.parts > 1
    assert run.consolidations == 0
    assert run.mode == "deterministic_fallback"
    assert len(run.terms) == run.parts


def test_a_part_that_was_asked_for_keeps_its_work_item(app: Any) -> None:
    """How the rest is divided follows from a count that can change meanwhile."""

    user, project, _record, operation, _ = _state(
        passive=True,
        passive_analysis=True,
        extra_html="".join(f"<p>Sentence {index}.</p>" for index in range(9)),
    )
    harness = _PassiveHarness(app, user, project, operation)
    asked = []
    for most in (4, 8):
        harness.service.token_counter = lambda most=most, **options: (
            10 if str(options["messages"]).count('"n":') <= most else 10_000_000
        )
        with pytest.raises(ExternalWorkPending) as pending:
            harness.run()
        asked.append(pending.value.work_item_id)
        harness.reenter()
    assert asked[0] == asked[1]


def test_an_operation_from_before_keeps_its_packets(app: Any) -> None:
    run = _analyse(app, blocks_in_a_packet=99, whole_fits=True, sectioned=True)
    assert (run.parts, run.consolidations, run.mode) == (1, 1, "provider")
    assert run.asked[0]["source_blocks"][0]["block_id"] == run.plan.blocks[0].id
