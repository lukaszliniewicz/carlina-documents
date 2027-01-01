"""A window gets the part of a book's analysis and research that concerns it."""

from __future__ import annotations

import json
from importlib import import_module
from types import SimpleNamespace
from typing import Any

import pytest
from test_translator_block_workflow_e2e import (
    ExternalWorkPending,
    _DeterministicProvider,
    _generated,
    _PassiveHarness,
    _state,
)
from translator_work_support import app as app
from translator_work_support import db, models, workspace

_translator = workspace.__package__
baselines = import_module(f"{_translator}.context_baselines")
config = import_module(f"{_translator}.block_workflow_config")
contract = import_module(f"{_translator}.block_contract")
window_contract = import_module(f"{_translator}.window_contract")
evidence = import_module(f"{_translator}.window_evidence")
matching = import_module(f"{_translator}.term_matching")

BOOK = (
    "<p>Immanuel Kants Ethik beginnt mit der Pflicht.</p>"
    "<p>Von den Gemeinden schreibt er selten.</p>"
    "<p>Die Gemeinde bleibt ihm fremd.</p>"
)


def _slot(slot_type: str, resolver: str, content: Any, **provenance: Any) -> Any:
    text = contract.canonical_json(content)
    return window_contract.ContextSlot(
        slot_type,
        text,
        {"resolver": resolver, **provenance},
        f"{slot_type}:1",
        "1",
        contract.sha256_text(text),
        {},
        required=True,
    )


def _artifact(kind: str, content: dict[str, Any]) -> Any:
    return _slot(
        "structural_context",
        "phase5-baseline-v1",
        {"schema_version": "v1", "kind": kind, "language": "de", "content": content},
        kind=kind,
    )


class _Book:
    def __init__(self) -> None:
        *_rest, self.plan = _state(passive=True, extra_html=BOOK)
        self.blocks = {block.projection: block.id for block in self.plan.blocks}

    def block(self, start: str) -> str:
        return next(
            number for text, number in self.blocks.items() if text.startswith(start)
        )

    def reduced(self, slot: Any, *starts: str) -> list[dict[str, Any]]:
        ids = tuple(self.block(start) for start in starts)
        window = window_contract.TranslationWindow(1, ids, ("0" * 64,) * len(ids))
        return [
            json.loads(part.content)
            for part in evidence.evidence_for_window((slot,), self.plan, window)
        ]


@pytest.fixture
def book(app: Any) -> _Book:
    return _Book()


def test_a_window_gets_the_names_in_its_text(book: _Book) -> None:
    register = _artifact(
        "entity_register",
        {
            "entities": [
                {"name": "Immanuel Kant", "type": "person", "aliases": []},
                {"name": "Moses", "type": "person", "aliases": ["Gemeinde Israels"]},
                *(
                    {"name": f"Nebenfigur{index}", "type": "person", "aliases": []}
                    for index in range(500)
                ),
            ]
        },
    )
    (found,) = book.reduced(register, "Immanuel")
    assert [item["name"] for item in found["content"]["entities"]] == ["Immanuel Kant"]
    (found,) = book.reduced(register, "Die Gemeinde")
    assert [item["name"] for item in found["content"]["entities"]] == ["Moses"]
    assert book.reduced(register, "Second paragraph") == []


def _terms(*terms: tuple[str, str | None, str, list[str]]) -> Any:
    return _slot(
        "terminology_guidance",
        "phase5-analysis-terminology-v1",
        {
            "contract_version": "analysis-terminology-guidance-v1",
            "terms": [
                {
                    "source_term": source,
                    "target_term": target,
                    "notes": notes,
                    "scope": "document",
                    "source_block_ids": linked,
                    "confidence": 1,
                    "status": "proposed",
                }
                for source, target, notes, linked in terms
            ],
        },
    )


def test_a_term_that_the_text_writes_differently_is_found_by_its_block(
    book: _Book,
) -> None:
    linked = [book.block("Von den"), book.block("Die Gemeinde")]
    terms = _terms(
        ("Ekklesia", "kongregacja", "", linked), ("Gemeinde", "gmina", "", linked)
    )
    (found,) = book.reduced(terms, "Von den")
    # The live glossary brings the other one.
    assert found["terms"] == [{"source_term": "Ekklesia", "target_term": "kongregacja"}]
    assert book.reduced(terms, "Immanuel") == []


def test_what_was_noted_about_an_undecided_term_is_shown(book: _Book) -> None:
    terms = _terms(
        ("Gemeinde", None, "A parish or a commune?", []), ("Pflicht", None, "", [])
    )
    (found,) = book.reduced(terms, "Von den")
    assert found["terms"] == [
        {"source_term": "Gemeinde", "notes": "A parish or a commune?"}
    ]
    assert book.reduced(terms, "Immanuel") == []


def test_an_undecided_term_is_also_found_in_a_form_that_was_noted(book: _Book) -> None:
    content = json.loads(
        _terms(("Ekklesia", None, "A parish or a commune?", [])).content
    )
    content["terms"][0]["variants"] = ["Gemeinde"]
    terms = _slot("terminology_guidance", "phase5-analysis-terminology-v1", content)

    (found,) = book.reduced(terms, "Von den")
    assert [item["source_term"] for item in found["terms"]] == ["Ekklesia"]
    assert book.reduced(terms, "Immanuel") == []


def test_the_closest_names_come_first_and_the_rest_is_counted(book: _Book) -> None:
    (here,) = book.reduced(
        _dossier(
            book,
            entities=[
                *(
                    {"name": f"Maria Kants Tochter {index}", "kind": "person"}
                    | {"description": "x" * 400, "source_block_ids": []}
                    for index in range(40)
                ),
                {"name": "Pflicht", "kind": "idea", "description": "y" * 7_000}
                | {"source_block_ids": []},
                {"name": "The king", "kind": "person", "description": "Frederick."}
                | {"source_block_ids": [book.block("Immanuel")]},
            ],
        ),
        "Immanuel",
    )[1:]
    names = [item["name"] for item in here["entities"]]
    assert names[:3] == ["The king", "Pflicht", "Maria Kants Tochter 0"]
    assert here["omitted"] == {"entities": 42 - len(names)}


def test_a_long_remark_does_not_keep_out_the_next_ones(book: _Book) -> None:
    block = book.block("Immanuel")
    (here,) = book.reduced(
        _dossier(
            book,
            annotation_proposals=[
                {
                    "block_id": block,
                    "anchor_kind": "source",
                    "anchor_text": "Pflicht",
                    "occurrence_index": 0,
                    "body": body,
                    "reference_ids": [],
                }
                for body in ("z" * 6_000, "Short.")
            ],
        ),
        "Immanuel",
    )[1:]
    assert [item["body"] for item in here["annotation_proposals"]] == ["Short."]
    assert here["omitted"] == {"annotation_proposals": 1}


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("Gemeinde", "Von den Gemeinden schreibt er"),
        ("kategorischer Imperativ", "des kategorischen Imperativs"),
        ("Haus", "die alten H\u00e4user"),
        ("Franz Kafka", "proza Kafki jest"),
        ("Anna", "dla Anny i Piotra"),
        ("Warszawa", "w Warszawie"),
        (
            "\u041c\u043e\u0441\u043a\u0432\u0430",
            "\u0432 \u041c\u043e\u0441\u043a\u0432\u0435",
        ),
        (
            "\u03a3\u03c9\u03ba\u03c1\u03ac\u03c4\u03b7\u03c2",
            "\u03c4\u03bf\u1fe6 \u03a3\u03c9\u03ba\u03c1\u03ac\u03c4\u03bf\u03c5\u03c2",
        ),
        ("\uae40\ucca0\uc218", "\uae40\ucca0\uc218\ub294 \uac14\ub2e4"),
        (
            "\u0627\u0644\u063a\u0632\u0627\u0644\u064a",
            "\u0642\u0627\u0644 \u0648\u0627\u0644\u063a\u0632\u0627\u0644\u064a",
        ),
        (
            "\u05d9\u05e8\u05d5\u05e9\u05dc\u05d9\u05dd",
            "\u05d1\u05d9\u05e8\u05d5\u05e9\u05dc\u05d9\u05dd \u05d4\u05d9\u05d4",
        ),
        (
            "\u0927\u0930\u094d\u092e",
            "\u0927\u0930\u094d\u092e\u094b\u0902 \u0915\u093e",
        ),
        ("Paul R\u00e9e", "R\u00e9e schrieb ihr"),
        ("Immanuel Kant", "Kants Ethik"),
    ],
)
def test_a_name_is_found_in_the_form_that_the_text_has(name: str, text: str) -> None:
    words = matching.InflectedText(text)
    assert words.has(name) or words.has_part_of(name)


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("Kant", "das kann er"),
        ("Rat", "die Beratung"),
        ("Anna", "annehmen kann man es"),
        ("Alexander von Humboldt", "ein Haus von innen"),
        ("\u304b", "\u304c"),
        ("\u0917\u0940\u0924\u093e", "\u0917\u0924\u093f"),
    ],
)
def test_a_word_that_only_looks_similar_is_not_the_name(name: str, text: str) -> None:
    words = matching.InflectedText(text)
    assert not words.has(name)
    assert not words.has_part_of(name)


def _dossier(book: _Book, **payload: Any) -> Any:
    return _slot(
        "research_evidence",
        "phase5-external-dossier-v1",
        {
            "contract_version": "translation-external-research-dossier-v1",
            "conclusion_provenance": "external_unverified",
            "evidence_verification_state": "unverified",
            "scope": {"kind": "document", "block_ids": []},
            "payload": {
                "document_brief": "A lecture.",
                "style_guidance": ["Keep the long sentences."],
                "entities": [],
                "terminology": [],
                "references": [],
                "allusions": [],
                "unresolved_questions": [],
                "annotation_proposals": [],
                **payload,
            },
        },
    )


def test_a_dossier_is_divided_into_the_book_and_the_blocks(book: _Book) -> None:
    kant, von = book.block("Immanuel"), book.block("Von den")
    dossier = _dossier(
        book,
        references=[
            {
                "reference_id": name,
                "title": f"Title {name}",
                "authors": "",
                "url": None,
                "locator": None,
                "note": None,
            }
            for name in ("cited", "unused", "elsewhere")
        ],
        allusions=[
            {
                "label": "Duty",
                "explanation": "The first sentence of the Groundwork.",
                "source_block_ids": [kant],
                "reference_ids": ["cited"],
            },
            {
                "label": "Other",
                "explanation": "Somewhere else.",
                "source_block_ids": [von],
                "reference_ids": ["elsewhere"],
            },
        ],
        unresolved_questions=[
            {"question": "Who spoke?", "source_block_ids": []},
            {"question": "Which duty?", "source_block_ids": [kant]},
        ],
        annotation_proposals=[
            {
                "block_id": kant,
                "anchor_kind": "source",
                "anchor_text": "Pflicht",
                "occurrence_index": 0,
                "body": "Kant's term.",
                "reference_ids": [],
            }
        ],
    )
    whole, here = book.reduced(dossier, "Second paragraph", "Immanuel")
    assert whole["document_brief"] == "A lecture."
    assert whole["unresolved_questions"] == ["Who spoke?"]
    assert [item["label"] for item in here["allusions"]] == ["Duty"]
    assert here["allusions"][0]["blocks"] == [2]
    assert here["annotation_proposals"][0]["blocks"] == [2]
    assert here["unresolved_questions"] == [{"blocks": [2], "question": "Which duty?"}]
    assert here["references"] == [{"reference_id": "cited", "title": "Title cited"}]
    assert kant not in json.dumps([whole, here])
    # The first part stays the same; a window without notes gets only that.
    assert book.reduced(dossier, "Second paragraph") == [whole]


def test_notes_name_their_place_and_only_sources_that_are_there(book: _Book) -> None:
    kant = book.block("Immanuel")
    dossier = _dossier(
        book,
        references=[
            {
                "reference_id": name,
                "title": "A very long title " * 60,
                "authors": "",
                "url": None,
                "locator": None,
                "note": None,
            }
            for name in ("r1", "r2", "r3", "r4", "r5")
        ],
        annotation_proposals=[
            {
                "block_id": kant,
                "anchor_kind": "source",
                "anchor_text": "Pflicht",
                "occurrence_index": place,
                "body": "Kant's term.",
                "reference_ids": [f"r{place + 1}" for place in range(5)],
            }
            for place in (0, 1)
        ],
    )
    (_whole, here) = book.reduced(dossier, "Immanuel")
    notes = here["annotation_proposals"]
    assert [item["occurrence_index"] for item in notes] == [0, 1]
    assert {item["anchor_kind"] for item in notes} == {"source"}
    named = [item["reference_id"] for item in here["references"]]
    assert "r1" in named and len(named) < 5
    assert all(item["references"] == named for item in notes)
    assert here["omitted"] == {"references": 5 - len(named)}


def test_very_long_evidence_is_shortened(book: _Book) -> None:
    brief = "A sentence about the book. " * 2_000
    questions = [
        {"question": f"Question {index}? " * 20, "source_block_ids": []}
        for index in range(1_000)
    ]
    (whole,) = book.reduced(
        _dossier(
            book,
            document_brief=brief,
            style_guidance=["Keep it plain. " * 50] * 256,
            unresolved_questions=questions,
        ),
        "Second paragraph",
    )
    assert whole["document_brief"].endswith("about the book. \u2026")
    assert len(json.dumps(whole)) < 26_000
    summary = _artifact(
        "document_brief", {"summary": brief, "domains": ["law"], "audience": "all"}
    )
    (short,) = book.reduced(summary, "Second paragraph")
    assert len(short["content"]["summary"]) <= evidence.MAX_BRIEF
    assert short["content"]["domains"] == ["law"]


def test_other_slots_stay_as_they_are(book: _Book) -> None:
    window = window_contract.TranslationWindow(
        1, (book.block("Immanuel"),), ("0" * 64,)
    )
    slots = (
        _slot("research_evidence", "phase5-baseline-v1", "A conclusion."),
        _slot("document_metadata", "another", {"title": "Ethik"}),
    )
    assert evidence.evidence_for_window(slots, book.plan, window) == slots


class _Terminologist(_DeterministicProvider):
    """Finds as many terms as a careful reader of a real book."""

    def completion(self, **options: Any) -> dict[str, Any]:
        answer = super().completion(**options)
        message = answer["choices"][0]["message"]
        response = json.loads(message["content"])
        if "terms" in response:
            response["terms"] = [
                {
                    "term": f"Fachwort{index}",
                    "variants": [],
                    "translation": f"termin{index}",
                    "note": "",
                    "confidence": 0.9,
                    "blocks": list(range(1, 11)),
                }
                for index in range(300)
            ]
            response["terms"] += [
                {
                    "term": term,
                    "variants": variants,
                    "translation": translation,
                    "note": "",
                    "confidence": 0.9,
                    "blocks": [1],
                }
                for term, variants, translation in (
                    ("Gemeinde", [], "kongregacja"),
                    ("gehen", ["ging"], "odchodzi\u0107"),
                )
            ]
            message["content"] = json.dumps(response)
        return answer


def _translate(application: Any) -> list[dict[str, Any]]:
    extra = "".join(f"<p>Satz {index} mit Fachwort{index}.</p>" for index in range(8))
    extra += "<p>Das gilt auch in den Gemeinden.</p><p>Dann ging er fort.</p>"
    user, project, record, operation, plan = _state(
        passive=True, passive_analysis=True, extra_html=extra, whole_book=True
    )
    harness = _PassiveHarness(application, user, project, operation)
    provider = _Terminologist(plan, record)
    requests = []
    while True:
        try:
            harness.run()
        except ExternalWorkPending as pending:
            claimed, request = harness.claim(pending.work_item_id)
            requests.append(request)
            harness.submit(
                claimed, _generated(provider, claimed.request["source"], request)
            )
            harness.reenter()
        else:
            return requests


def test_a_long_list_of_terms_does_not_fill_the_packets(app: Any) -> None:
    requests = _translate(app)
    windows = [str(request["messages"]) for request in requests[1:]]
    assert len(windows) == 13
    assert max(map(len, windows)) < 30_000
    # The term of its own text is there, and none of the others.
    *_rest, seventh, inflected, irregular = windows
    assert "termin7" in seventh and "termin6" not in seventh
    # So is one that the text has in another form, which the analysis may have noted.
    assert "kongregacja" in inflected and "kongregacja" not in seventh
    assert "odchodzi\u0107" in irregular and "odchodzi\u0107" not in inflected


def test_an_operation_from_before_keeps_all_its_terms(
    app: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    freeze = config.freeze_block_workflow_config

    def without_the_policy(*values: Any, **options: Any) -> Any:
        material = freeze(*values, **options)
        assert material.pop("window_evidence") == evidence.WINDOW_EVIDENCE_POLICY
        return material

    monkeypatch.setattr(config, "freeze_block_workflow_config", without_the_policy)
    with pytest.raises(contract.BlockContractError, match="window-oversized-block"):
        _translate(app)
    frozen = db.session.query(models.TranslationBlockWorkflowConfig).one()
    assert "window_evidence" not in frozen.config_json


def test_a_term_may_be_noted_for_any_number_of_blocks() -> None:
    term = {
        "source_term": "Begriff",
        "target_term": None,
        "notes": "",
        "scope": "document",
        "source_block_ids": [f"block-{index}" for index in range(500)],
        "confidence": 0.5,
        "status": "proposed",
    }
    revision = SimpleNamespace(
        id="revision",
        analysis_state="model",
        profile_id=baselines.__dict__["_ANALYSIS_REDUCE_PROFILE_ID"],
        profile_version="1",
        evidence_json={"glossary_proposals": [term], "reduction_mode": "provider"},
        evidence_hash="0" * 64,
        record_hash="0" * 64,
        revision_number=1,
    )
    baseline = SimpleNamespace(id="baseline", record_hash="0" * 64)
    slot = baselines.__dict__["_analysis_terminology_slot"](revision, baseline)
    assert json.loads(slot.content)["terms"] == [term]
    term["variants"] = ["Begriffe"]
    slot = baselines.__dict__["_analysis_terminology_slot"](revision, baseline)
    assert json.loads(slot.content)["terms"] == [term]
