"""A merged or excluded block never costs the export of the whole translation."""

from __future__ import annotations

from dataclasses import replace
from importlib import import_module
from types import SimpleNamespace

import pytest
from test_translator_block_workspace_api import app as fixture_app  # noqa: F401
from test_translator_exportable import _database_plan, _render
from test_translator_numbering_sync import (
    CORRECTED,
    PINNED,
    apply_numbering_sync,
    preview_numbering_sync,
)
from test_translator_source_plan_correction_carry import (
    SourcePlanCorrectionError,
    _active,
    _apply,
    _plan,
    _project,
)

from carlina.core.semantic_export import SemanticExportResource
from iarf_assistant.extensions import db

_TRANSLATOR = "iarf_assistant.addons.translator"
_contract = import_module(f"{_TRANSLATOR}.block_contract")
_corrections = import_module(f"{_TRANSLATOR}.source_plan_corrections")
_export = import_module(f"{_TRANSLATOR}.block_export")
_left_out = import_module(f"{_TRANSLATOR}.text_left_out")
_trial = import_module(f"{_TRANSLATOR}.trial_render")
_source = import_module("test_translator_empty_attribute_rendering")
_source_plan = _source._plan

_LINKED = (
    '<ul><li><a href="#one">One</a></li><li><a href="#two">Two</a></li></ul>'
    '<h2 id="one">One</h2><h2 id="two">Two</h2><p>Text.</p>'
)
_NOTED = (
    '<p>Text<a id="r1" href="#n1" role="doc-noteref">1</a>.</p><p>More.</p>'
    '<section role="doc-endnotes"><ol><li id="n1" role="doc-endnote">'
    '<p>Note. <a href="#r1" role="doc-backlink">Back</a></p></li>'
    "<li><p>Other.</p></li></ol></section>"
)


def _correct(plan, number, action="exclude"):
    """Correct the block with this number, from 1, and return the new plan."""

    return _corrections.build_successor_plan(
        plan, block_id=plan.blocks[number - 1].id, action=action
    ).plan


def _number(plan, text):
    return [block.order for block in plan.blocks if block.projection == text][-1]


# Merging.


@pytest.mark.parametrize(
    ("body", "code"),
    [
        ("<h2>PART ONE</h2><h3>The Beginning</h3>", "correction-merge-tags"),
        ("<table><tr><td>A</td><td>B</td></tr></table>", "correction-merge-cells"),
        ("<table><tr><th>A</th><th>B</th></tr></table>", "correction-merge-cells"),
        ("<p>A</p><h2>B</h2>", "correction-merge-incompatible"),
    ],
)
def test_blocks_that_cannot_be_joined_are_not_merged(body, code):
    with pytest.raises(_contract.BlockContractError) as refused:
        _correct(_source_plan(body), 1, "merge_next")
    assert refused.value.code == code
    assert _corrections.CORRECTION_MESSAGES[code]


def test_a_merge_that_was_stored_earlier_still_replays(monkeypatch):
    plan = _source_plan("<h2>PART ONE</h2><h3>The Beginning</h3>")
    with monkeypatch.context() as earlier:
        earlier.setattr(_corrections, "_require_mergeable", lambda *_args: None)
        merged = _correct(plan, 1, "merge_next")
    assert _corrections.rebuild_corrected_plan(merged).plan_hash == merged.plan_hash


def test_a_link_to_the_second_of_two_merged_headings_still_works():
    plan = _correct(_source_plan(_LINKED), 3, "merge_next")
    assert '<h2 id="one"><span id="two"></span>ONE TWO</h2><p>TEXT.</p>' in _render(
        plan
    )


# Excluding.


@pytest.mark.parametrize(
    ("body", "text", "expected"),
    [
        (_LINKED, "Two", '<h2 id="one">ONE</h2><p><span id="two"></span>TEXT.</p>'),
        (
            _NOTED,
            "Text1.",
            '<p><span id="r1"></span>MORE.</p><section role="doc-endnotes">',
        ),
        ("<p>Only.</p>", "Only.", ""),
        (
            '<p><a href="#s">See</a></p><section id="s"><p>A</p></section><p>B</p>',
            "A",
            '<p><a href="#s">SEE</a></p><p><span id="s"></span>B</p>',
        ),
        (
            '<section aria-label="Preface"><p>A</p></section><p>B</p>',
            "A",
            '<section aria-label="PREFACE"></section><p>B</p>',
        ),
        (
            "<table><tr><td>A</td><td>B</td><td>C</td></tr></table>",
            "B",
            "<td>A</td><td></td><td>C</td>",
        ),
        (
            "<table><tr><td><p>A</p></td><td>B</td></tr></table>",
            "A",
            "<tr><td></td><td>B</td></tr>",
        ),
        (
            "<dl><dt>A</dt><dd>B</dd><dt>C</dt><dd>D</dd></dl>",
            "B",
            "<dt>A</dt><dd></dd>",
        ),
        (
            "<ul><li><p>A</p></li><li><p>B</p></li></ul>",
            "A",
            "<ul><li><p>B</p></li></ul>",
        ),
    ],
)
def test_an_excluded_block_leaves_a_document_that_works(body, text, expected):
    plan = _source_plan(body)
    plan = _correct(plan, _number(plan, text))
    rendered = _render(plan)
    assert expected in rendered if expected else not rendered
    assert _trial.export_problem(plan) is None
    assert _corrections.rebuild_corrected_plan(plan).plan_hash == plan.plan_hash


def test_the_mark_of_an_excluded_note_stays_as_text():
    plan = _source_plan(_NOTED)
    number = next(block.order for block in plan.blocks if "Note." in block.projection)
    rendered = _render(_correct(plan, number))
    assert rendered.startswith("<p>TEXT1.</p><p>MORE.</p>")
    assert "OTHER." in rendered


def _with_note_reference(reference, more="<p>More.</p>"):
    return _NOTED.replace(
        '<a id="r1" href="#n1" role="doc-noteref">1</a>', reference
    ).replace("<p>More.</p>", more)


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        (  # Two references of one mark to the same note.
            _with_note_reference(
                '<a href="#n1" aria-describedby="n1" role="doc-noteref">1</a>'
            ),
            "<p>TEXT1.</p><p>MORE.</p>",
        ),
        (  # A link to the note comes before its mark.
            _with_note_reference(
                'x <a href="#n1">see</a> <a href="#n1" role="doc-noteref">1</a>'
            ),
            '<p>TEXTX <a href="#n1">SEE</a> 1.</p><p>MORE.</p>',
        ),
        (  # Something leads to the mark itself.
            _with_note_reference(
                '<a id="m" href="#n1" role="doc-noteref">1</a>',
                '<p><a href="#m">More.</a></p>',
            ),
            '<p>TEXT<span id="m">1</span>.</p><p><a href="#m">MORE.</a></p>',
        ),
    ],
)
def test_the_mark_of_an_excluded_note_loses_only_its_link(body, expected):
    plan = _source_plan(body)
    number = next(block.order for block in plan.blocks if "Note." in block.projection)
    corrected = _correct(plan, number)
    assert _render(corrected).startswith(expected)
    assert _trial.export_problem(corrected) is None


def test_a_mark_keeps_its_note_when_only_its_description_is_excluded():
    plan = _source_plan(
        '<p>Text<a href="#n1" aria-describedby="d" role="doc-noteref">1</a>.</p>'
        '<p id="d">About.</p><section role="doc-endnotes"><ol>'
        '<li id="n1" role="doc-endnote"><p>Note.</p></li></ol></section>'
    )
    rendered = _render(_correct(plan, _number(plan, "About.")))
    assert 'href="#n1"' in rendered and '<span id="d"></span>' in rendered


@pytest.mark.parametrize(
    ("body", "text", "expected"),
    [
        ('<section aria-label="L"><p>A</p></section><p>B</p>', "A", "<p>B</p>"),
        ("<table><tr><td><p>A</p></td><td>B</td></tr></table>", "A", "<td></td><td>B"),
    ],
)
def test_an_exclusion_that_was_stored_with_its_wrapper_exports(
    body, text, expected, monkeypatch
):
    plan = _source_plan(body)
    with monkeypatch.context() as earlier:
        earlier.setattr(
            _corrections,
            "_new_exclusion_span",
            lambda block, owner: _corrections._exclusion_span(
                block, owner.snapshot.output_html
            ),
        )
        plan = _correct(plan, _number(plan, text))
    assert _corrections.rebuild_corrected_plan(plan).plan_hash == plan.plan_hash
    assert expected in _render(plan)


# In a project.


@pytest.mark.usefixtures("fixture_app")
def test_a_correction_that_would_stop_the_export_changes_nothing(fixture_app):  # noqa: F811
    project = _project("italics")
    plan, _record = _plan(
        project,
        "<html><body><p><em>A letter that</em></p><p><em>runs on</em></p>"
        "<p><em>to a third.</em></p></body></html>",
    )
    _apply(
        fixture_app,
        project,
        block_id=plan.blocks[0].id,
        action="merge_next",
        key="merge-1",
    )
    record, merged = _active(project)
    with pytest.raises(SourcePlanCorrectionError) as refused:
        _apply(
            fixture_app,
            project,
            block_id=merged.blocks[0].id,
            action="merge_next",
            key="merge-2",
        )
    assert refused.value.code == "correction-unexportable"
    assert refused.value.message.startswith("Nothing was changed")
    assert _active(project)[0].id == record.id


@pytest.mark.usefixtures("fixture_app")
def test_excluding_the_block_that_stops_the_export_clears_the_notice(fixture_app):  # noqa: F811
    project = _project("repair")
    _database_plan(
        project,
        '<html><body><p>A</p><p>B <a href="//host/x">C</a></p><p>D</p></body></html>',
    )
    db.session.commit()
    _record, plan = _active(project)
    assert _trial.EXPORT_PROBLEM_SETTING in project.settings
    _apply(
        fixture_app, project, block_id=plan.blocks[2].id, action="exclude", key="other"
    )
    assert _trial.EXPORT_PROBLEM_SETTING in project.settings
    _record, plan = _active(project)
    _apply(fixture_app, project, block_id=plan.blocks[1].id, action="exclude", key="it")
    assert _trial.EXPORT_PROBLEM_SETTING not in project.settings


@pytest.mark.usefixtures("fixture_app")
def test_the_notice_of_untranslated_text_follows_a_correction(fixture_app):  # noqa: F811
    project = _project("left-out")
    _database_plan(
        project,
        '<html><body><p>A</p><p>B <i lang="la">Gallia est omnis</i></p></body></html>',
    )
    db.session.commit()
    _record, plan = _active(project)
    assert _left_out.TEXT_LEFT_OUT_SETTING in project.settings
    _apply(fixture_app, project, block_id=plan.blocks[1].id, action="exclude", key="it")
    assert _left_out.TEXT_LEFT_OUT_SETTING not in project.settings


@pytest.mark.usefixtures("fixture_app")
def test_numbering_that_a_merged_list_cannot_take_is_left_for_review(fixture_app):  # noqa: F811
    def current():
        return replace(
            plan.snapshot,
            output_html=CORRECTED,
            content_hash=_contract.sha256_text(CORRECTED),
            semantic_content_hash=_contract.sha256_text(CORRECTED),
        ).to_dict()

    def preview():
        return preview_numbering_sync(
            project, owner_user_id=project.user_id, load_current_source=current
        )

    project = _project("numbering")
    plan, _record = _plan(project, PINNED)
    before = preview()
    assert (len(before["changes"]), before["conflicts"]) == (1, [])
    _apply(
        fixture_app,
        project,
        block_id=plan.blocks[0].id,
        action="merge_next",
        key="merge",
    )
    after = preview()
    assert after["changes"] == []
    assert [item["reason"] for item in after["conflicts"]] == ["corrected_structure"]
    with pytest.raises(ValueError, match="numbering-selection-conflict"):
        apply_numbering_sync(
            project,
            owner_user_id=project.user_id,
            load_current_source=current,
            preview_token=after["preview_token"],
            selected_ids=[before["changes"][0]["id"]],
            idempotency_key="apply",
        )


@pytest.mark.parametrize("layout", ["none", "parallel"])
def test_the_image_of_an_excluded_block_leaves_the_export(monkeypatch, layout):
    refs = ["res_abcdefghijklmnop", "res_bbcdefghijklmnop"]
    body = (
        f'<p>Imprint <img src=".carlina-resources/{refs[0]}" alt=""/></p>'
        f'<p>Text <img src=".carlina-resources/{refs[1]}" alt=""/> goes on.</p>'
    )
    resources = tuple(
        SemanticExportResource(
            ref=ref,
            media_type="image/png",
            filename="figure.png",
            byte_length=1,
            sha256="a" * 64,
            owner_attestation="b" * 64,
        )
        for ref in refs
    )
    plan = _source.plan_document_blocks(
        replace(_source_plan(body).snapshot, resources=resources),
        project_id="project-1",
        source_attestation=_source_plan(body).source_attestation,
        source_language="en",
    )
    plan = _correct(plan, 1)
    record = SimpleNamespace(
        id="plan-1",
        plan_hash=plan.plan_hash,
        source_content_hash=plan.snapshot.content_hash,
        source_document_id=plan.snapshot.document_id,
        project=SimpleNamespace(target_lang="fr", source_lang="en"),
    )
    monkeypatch.setattr(_export, "rehydrate_source_plan", lambda _record: plan)
    request = _export.build_semantic_export_request(
        record,
        export_format="html",
        bilingual_layout=layout,
        renderer=lambda _record: _trial.source_as_translation(plan),
    )
    assert [resource.ref for resource in request.resources] == [refs[1]]
    assert refs[0] not in request.semantic_html
