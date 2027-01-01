"""A finished translation can be exported, whatever the book and its corrections."""

from __future__ import annotations

import hashlib
import random
import re
import time
import unicodedata
from types import SimpleNamespace
from typing import cast

import pytest
from bs4 import BeautifulSoup
from test_translator_block_workspace_api import _project
from test_translator_block_workspace_api import app as fixture_app  # noqa: F401
from test_translator_empty_attribute_rendering import (
    AttestedDocumentSnapshot,
    TargetBlockCandidate,
    _plan,
    compact_markup,
    target_rendering,
)
from test_translator_target_blocks import BLOCK_PLANNER_VERSION, BlockContractError

from iarf_assistant.addons.doc_processor.semantic_document import (
    canonicalize_document_html,
    diagnose_semantic_export,
)
from iarf_assistant.addons.translator import scholarly_review, worker
from iarf_assistant.addons.translator.block_export import BlockExportError
from iarf_assistant.addons.translator.block_persistence import (
    plan_and_persist_source_snapshot,
    rehydrate_source_plan,
)
from iarf_assistant.addons.translator.trial_render import (
    EXPORT_PROBLEM_SETTING,
    export_problem,
)

BLOCK_PLANNER_V3 = "document-block-planner-v3"


def _database_plan(project, html):
    digest = hashlib.sha256(html.encode()).hexdigest()
    snapshot = AttestedDocumentSnapshot(
        id="doc-1",
        document_id="doc-1",
        output_html=html,
        content_hash=digest,
        semantic_content_hash=digest,
        metadata={},
        provenance={},
        captured_at="2026-08-26T12:00:00+00:00",
    )
    return plan_and_persist_source_snapshot(project, snapshot, source_language="en")


def _candidates(plan, translate=str.upper):
    """Translate every text by changing its letters, and keep its markup."""

    candidates = {}
    for number, block in enumerate(plan.blocks, 1):
        wire = compact_markup.compact_source_block(block, number=number)
        content = "".join(
            part if part.startswith(("<", "&")) else translate(part)
            for part in re.split(
                r"(<lit.*?</lit>|<[^>]*>|&[^;]*;)", cast("str", wire["content"])
            )
        )
        fields = cast("list[dict[str, str]]", wire["fields"])
        candidate = compact_markup.normalize_compact_result(
            plan=plan,
            plan_id="plan-1",
            block=block,
            expected_number=number,
            value={
                "n": number,
                "content": content,
                "fields": [
                    {**field, "value": translate(field["value"])} for field in fields
                ],
            },
        )
        assert isinstance(candidate, TargetBlockCandidate)
        candidates[block.id] = candidate
    return candidates


def _render(plan, notes=None, translate=str.upper):
    document = target_rendering.render_target_document(
        plan,
        "plan-1",
        _candidates(plan, translate),
        target_language="fr",
        notes=notes,
    )
    return re.sub(r' (?:xml:)?lang="fr"', "", document).split("<body>")[1][:-14]


# Text before or after a nested block.


@pytest.mark.parametrize(
    "body",
    [
        "<dl><dt>Term</dt><dd>Intro<p>More.</p></dd></dl>",
        "<dl><dt>Term</dt><dd>Intro <em>here</em><ul><li>One</li><li>Two</li></ul></dd></dl>",
        "<dl><dt>Term</dt><dd><p>More.</p>Tail</dd></dl>",
        '<figure><img src="a.png" alt=""/><figcaption>Map.<p>Source.</p></figcaption></figure>',
        "<table><caption>Table<p>Values.</p></caption><tr><td>1</td></tr></table>",
        "<h2>Part<p>One</p></h2>",
        "<ul><li><div>Note<p>Inner.</p></div></li></ul>",
    ],
)
def test_text_beside_a_nested_block_is_exported(body):
    assert _render(_plan(body)) == re.sub(
        r">([^<]*)<", lambda text: f">{text.group(1).upper()}<", body
    )


# Faults of the source.


@pytest.mark.parametrize(
    "body",
    [
        '<figure><a href="#x"><img src="a.png" alt=""/></a></figure><p id="x">X</p>',
        "<figure><table><tr><td>A</td></tr></table></figure>",
        "<figure><pre>CODE</pre></figure>",
        "<ul><li>A</li><ul><li>B</li></ul></ul>",
        '<ol><li>A</li><span class="pagebreak" id="doc-page-2"></span><li>B</li></ol>',
        '<table><tr><td headers="gone">A</td></tr></table>',
        '<p aria-describedby="gone">A</p>',
    ],
)
def test_a_fault_of_the_source_does_not_stop_the_export(body):
    assert _render(_plan(body)) == body


@pytest.mark.parametrize(
    "body",
    [
        "<p>A</p>",
        "<ul><li>A</li><ul><li>B</li></ul></ul>",
        '<p aria-describedby="gone">A</p>',
        '<p><a href="#gone">A</a></p>',
        '<p><a href="#gone" aria-describedby="gone">A</a></p>',
        '<p>A<a href="#n" role="doc-noteref">1</a></p><p id="n">Not a note.</p>',
        '<p>A<a href="#n" role="doc-noteref">1</a></p><p id="n" role="doc-endnote">N</p>',
        '<p>A<a href="#n" role="doc-noteref"></a></p><p id="n" role="doc-endnote">N</p>',
        '<p>A<a href="#n" role="doc-noteref">1</a></p><p id="n" role="doc-endnote"></p>',
        '<p>A<a href="#n" class="footnote-ref">1</a></p><p id="n" class="footnote"></p>',
        '<p><img src="a.png" alt="" class="image-description-v1"/></p>',
    ],
)
def test_the_trial_render_refuses_what_every_format_refuses(body):
    plan = _plan(body)
    soup = BeautifulSoup(plan.snapshot.output_html, "html.parser")
    refused = bool(diagnose_semantic_export(soup))
    assert (export_problem(plan) is not None) is refused


def test_a_new_fault_still_stops_the_export(monkeypatch):
    # Only the translation holds a capital B.
    plan = _plan('<p aria-describedby="gone">A</p><p>b</p>')
    finish = target_rendering._complete_target_document
    monkeypatch.setattr(
        target_rendering,
        "_complete_target_document",
        lambda *args: finish(*args).replace(">B<", '><a href="#lost">B</a><'),
    )
    with pytest.raises(BlockContractError, match="target-document-validation"):
        _render(plan)


@pytest.mark.parametrize("character", ["\x0c", "\x08", "\x92", "\ufffe"])
def test_a_control_character_of_the_source_disappears(character):
    body = (
        f"<p>a {character}rac b <code>m{character}n</code></p><pre>x{character}y</pre>"
    )
    assert _render(_plan(body)) == "<p>A  RAC B <code>mn</code></p><pre>xy</pre>"


def test_a_control_character_does_not_move_the_sentences_of_a_packet():
    plan = _plan("<p>One \x0crac &amp; two. Three\x92s.</p>")
    row = compact_markup.compact_source_block(
        plan.blocks[0], number=1, locate_sentences=True
    )
    span = row["sentences"][0]["spans"][0]
    assert "\x0c" not in row["content"]
    assert row["content"][span["start"] : span["end"]] == "One  rac "


def test_a_name_with_only_a_space_to_translate_needs_no_text():
    assert _render(_plan("<p>{{name}} </p>")) == "<p>{{name}} </p>"
    assert _render(_plan("<p>{{name}}\x08</p>")) == "<p>{{name}} </p>"


# Notes.


def _noted(text, anchor, *, kind="target", occurrence=0, body="Note."):
    plan = _plan(f"<p>{text}</p>")
    note = {
        "id": "note-1",
        "block_id": plan.blocks[0].id,
        "anchor_kind": kind,
        "anchor_text": anchor,
        "occurrence_index": occurrence,
        "body": body,
        "citations": [],
    }
    document = _render(plan, {plan.blocks[0].id: [note]}, translate=str)
    return re.sub(r"<a id=.*?</a>", "*", document).split("</p>")[0][3:], document


@pytest.mark.parametrize(
    ("text", "anchor", "expected"),
    [
        (
            "«\u00a0Bonjour\u00a0» dit-il.",
            "« Bonjour »",
            "«\u00a0Bonjour\u00a0»* dit-il.",
        ),
        (
            "Die \uff29\uff21\uff32\uff26 hier.",
            "IARF",
            "Die \uff29\uff21\uff32\uff26* hier.",
        ),
        ("Mówi „jaźń… tak”.", "jaźń...", "Mówi „jaźń…* tak”."),
        ("ka\u0301va a ka\u0301va", "k\u00e1va", "ka\u0301va* a ka\u0301va"),
        ("Plain text here.", "text", "Plain text* here."),
        ("Plain text here.", "gone", "Plain text here.*"),
        ("a\uff9e\u0301 here.", "\u00e1", "a\uff9e\u0301* here."),
        # The editor shows a space for the character, and the export drops it.
        ("<code>A\x7fB</code> tail", "A B", "<code>AB</code>* tail"),
    ],
)
def test_a_note_is_placed_where_its_text_is_or_at_the_end(text, anchor, expected):
    assert _noted(text, anchor)[0] == expected


def test_offsets_are_those_of_the_whole_normalized_text():
    chance = random.Random(5)
    signs = "a e\u0301\u0323\uff9e\uff76\u1112\u1161\u11ab\u2026\ufb01\u3099\u0f71\u0f74\u00bd"
    for _ in range(3000):
        text = "".join(chance.choices(signs, k=chance.randint(1, 7)))
        normalized, ends = target_rendering._normalized_offsets(text)
        assert normalized == unicodedata.normalize("NFKC", text), ascii(text)
        assert len(ends) == len(normalized)
        assert ends == sorted(ends)


@pytest.mark.parametrize("version", [BLOCK_PLANNER_V3, BLOCK_PLANNER_VERSION])
def test_a_note_at_the_end_of_text_beside_a_nested_block(version):
    plan = _plan(
        "<dl><dt>T</dt><dd>Intro <em>here</em> tail <p>More.</p></dd></dl>",
        planner_version=version,
    )
    block = next(block for block in plan.blocks if "tail" in block.projection)
    note = {
        "id": "note-1",
        "block_id": block.id,
        "anchor_kind": "block",
        "anchor_text": None,
        "occurrence_index": None,
        "body": "Note.",
        "citations": [],
    }
    document = _render(plan, {block.id: [note]}, translate=str)
    assert "<em>here</em> tail* <p>" in re.sub(r"<a id=.*?</a>", "*", document)


def test_a_note_is_placed_quickly_beside_a_long_run_of_accents():
    started = time.perf_counter()
    text = "x a" + "\u0301" * 20_000
    assert _noted(text, "x")[0].startswith("x* a")
    assert time.perf_counter() - started < 5


def test_a_note_counts_occurrences_as_it_was_saved():
    text = "A\u00a0B and A B and A B."
    assert _noted(text, "A B", occurrence=1)[0] == "A\u00a0B and A B* and A B."


def test_a_note_whose_source_text_is_gone_stays_with_its_block():
    assert _noted("Plain text here.", "gone", kind="source")[0] == "Plain text here.*"


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ("می\u200cشود", "می\u200cشود"),
        ("co\u00adoperate", "co\u00adoperate"),
        ("a\x08b\u202ec", "abc"),
    ],
)
def test_a_note_may_hold_joiners_but_no_hidden_controls(body, expected):
    assert f">{expected} <a " in _noted("Plain text here.", "text", body=body)[1]


def test_a_large_book_builds_each_index_once(monkeypatch):
    from iarf_assistant.addons.translator import source_indexes

    built = []
    original = source_indexes.source_index

    def count(plan, name, build):
        return original(plan, name, lambda: built.append(name) or build())

    monkeypatch.setattr(source_indexes, "source_index", count)
    plan = _plan("".join(f"<p>Text {number}.</p>" for number in range(40)))
    candidates = _candidates(plan)
    built.clear()
    target_rendering.render_target_document(
        plan, "plan-1", candidates, target_language="fr"
    )
    assert built.count(source_indexes.BLOCK_MAP_INDEX_NAME) == 1


# The trial render.


@pytest.mark.parametrize(
    ("body", "code", "blocks"),
    [
        ("<p>A</p><p>B <em>c</em></p>", None, ()),
        (
            "<p>A</p><dl><dt>T</dt><dd>Intro<p>More.</p> tail</dd></dl>",
            "target-document-block-overlap",
            (3,),
        ),
        ('<p>A</p><p><a href="//host/x">B</a></p>', "target-document-validation", ()),
    ],
)
def test_the_trial_render_finds_what_stops_an_export(body, code, blocks):
    problem = export_problem(_plan(body, planner_version=BLOCK_PLANNER_V3))
    assert (problem and problem.code) == code
    assert (problem.block_orders if problem else ()) == blocks


@pytest.mark.usefixtures("fixture_app")
def test_a_new_project_notes_what_would_stop_its_export():
    project = _project("trial")
    _database_plan(
        project, '<html><body><p>A <a href="//host/x">link</a></p></body></html>'
    )
    noted = project.settings[EXPORT_PROBLEM_SETTING]
    assert noted["code"] == "target-document-validation"
    assert noted["blocks"] == []
    assert "would point to something" in noted["message"]
    assert project.settings["source_reference"]

    fine = _project("trial-fine")
    _database_plan(fine, "<html><body><p>A</p></body></html>")
    assert EXPORT_PROBLEM_SETTING not in fine.settings


def test_a_failed_export_says_why():
    message, code = worker._operation_failure(
        BlockExportError("target-document-block-overlap")
    )
    assert code == "document_not_exportable"
    assert message.startswith("This translation cannot be exported. A block has text")
    assert worker._operation_failure(BlockExportError("target-tampered")) == (
        "Translator operation failed.",
        "worker_failed",
    )


@pytest.mark.parametrize("written", ["a \x0crac b", "a &#12;rac b"])
def test_a_new_document_holds_no_control_character(written):
    result = canonicalize_document_html(f"<p>{written}</p>", user_id=1)
    assert result.html == "<p>a rac b</p>"
    assert [item["code"] for item in result.diagnostics] == [
        "control_character_removed"
    ]


def test_the_address_of_an_image_still_names_its_file(tmp_path):
    result = canonicalize_document_html(
        '<p><img src="a\x85b.png" alt="A\x85 map"></p>',
        user_id=1,
        source_file_path="/uploads/1/book/source.html",
        uploads_dir=tmp_path,
    )
    image = BeautifulSoup(result.html, "html.parser").find("img")
    assert image["src"] == "/uploads/1/book/a\x85b.png"
    assert image["alt"] == "A map"


def test_the_checks_see_an_attribute_without_its_control_characters():
    result = canonicalize_document_html(
        '<p>A<a href="https://example.test/n" role="doc-\x92noteref">1</a></p>',
        user_id=1,
    )
    assert 'role="doc-noteref"' in result.html
    assert [item["code"] for item in result.diagnostics] == [
        "noteref_missing_local_target",
        "control_character_removed",
    ]


def test_a_note_that_holds_only_a_control_character_is_empty():
    result = canonicalize_document_html(
        '<p>A<a href="#n" role="doc-noteref">1</a></p><section role="doc-endnotes">'
        '<ol><li id="n" role="doc-endnote">\x7f</li></ol></section>',
        user_id=1,
    )
    codes = [item["code"] for item in result.diagnostics]
    assert "noteref_target_empty" in codes
    assert "control_character_removed" in codes


@pytest.mark.parametrize("character", ["\u0092", "&#146;x"])
def test_a_note_can_stand_on_a_protected_text_as_it_is_shown(character):
    part = SimpleNamespace(kind="literal", literal_slot_id="s")
    slot = SimpleNamespace(id="s", source_value=f"m{character}n")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(scholarly_review, "literal_reference_slots", lambda _b: (slot,))
        shown = scholarly_review._reader_target_projection(
            SimpleNamespace(parts=(part,)), object()
        )
    assert shown == compact_markup._slot_text(slot)
    assert not compact_markup.CONTROL_CHARACTER_RE.search(shown)


@pytest.mark.usefixtures("fixture_app")
def test_a_note_with_a_hidden_control_is_not_saved():
    project = _project("note")
    record, _created = _database_plan(project, "<html><body><p>A</p></body></html>")
    block_id = rehydrate_source_plan(record).blocks[0].id
    owner = scholarly_review.ReviewActor(user_id=project.user_id, role="owner")
    for body in ("a\x08b", "a\u202eb"):
        with pytest.raises(scholarly_review.ScholarlyReviewError, match="note body"):
            scholarly_review.create_reader_note(
                project, block_id=block_id, body=body, actor=owner
            )
    saved = scholarly_review.create_reader_note(
        project, block_id=block_id, body="co\u00adoperate", actor=owner
    )
    assert saved["body"] == "co\u00adoperate"
