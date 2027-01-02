"""A translated edition follows its target language and reads as one book."""
# ruff: noqa: RUF001 - translated labels and text in other scripts

from __future__ import annotations

import io
import zipfile
from importlib import import_module
from types import SimpleNamespace
from typing import Any

import pypandoc
import pytest
from bs4 import BeautifulSoup
from test_doc_processor_mcp_exports import _document, _service
from test_doc_processor_mcp_exports import app as export_app  # noqa: F401
from test_translator_block_workspace_api import app as fixture_app  # noqa: F401
from test_translator_empty_attribute_rendering import (
    TRANSLATIONS,
    _candidates,
    _plan,
)
from test_translator_mcp_exports import setup  # noqa: F401
from test_translator_source_plan_correction_carry import (
    _alignment_persistence,
    _candidate,
    _model_target,
    _scholarly,
    _target_persistence,
    _translated,
)

from carlina.core.epub_export import normalize_epub_options
from carlina.core.language import pandoc_language_options

_PACKAGE = _scholarly.__name__.rpartition(".")[0]


def _module(name: str) -> Any:
    return import_module(f"{_PACKAGE}.{name}")


_export = _module("block_export")
_bilingual = _module("bilingual_export")
_corrections = _module("source_plan_corrections")
_metadata = _module("export_metadata")
_rendering = _module("target_rendering")
_trial = _module("trial_render")
db = _target_persistence.db
TaskQueue = import_module(f"{_PACKAGE.rsplit('.', 2)[0]}.core.task_queue").TaskQueue


def _render(plan: Any, language: str, **notes: Any) -> BeautifulSoup:
    html = _rendering.render_target_document(
        plan, "plan-1", _candidates(plan), target_language=language, **notes
    )
    return BeautifulSoup(html, "html.parser")


def _export_request(plan: Any, language: str, html: str, **options: Any) -> Any:
    record = SimpleNamespace(
        id="source-plan-1",
        plan_hash=plan.plan_hash,
        source_content_hash=plan.snapshot.content_hash,
        source_document_id=plan.snapshot.document_id,
        project=SimpleNamespace(target_lang=language, source_lang="en"),
        project_id="project-1",
    )
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(_export, "rehydrate_source_plan", lambda _record: plan)
        return _export.build_semantic_export_request(
            record, renderer=lambda _record: html, **options
        )


def test_direction_follows_the_target_and_kept_passages_keep_theirs(monkeypatch):
    monkeypatch.setitem(TRANSLATIONS, "שלום", "Peace")
    hebrew = _plan('<div dir="rtl"><p dir="rtl">שלום</p></div>', source_language="he")
    english = _render(hebrew, "en")
    assert not english.select('[dir="rtl"]')

    monkeypatch.setitem(TRANSLATIONS, "Peace", "שלום")
    latin = _plan(
        '<p dir="ltr">Peace</p><p dir="ltr" lang="la">Pax</p>'
        '<p>Peace <span dir="ltr">12-34</span></p>'
    )
    translated = _render(latin, "he")
    assert translated.html["dir"] == "rtl"
    first, kept, _last = translated.find_all("p")
    assert translated.span["dir"] == "ltr"
    assert "dir" not in first.attrs
    assert kept["dir"] == "ltr"


def test_a_note_in_a_link_follows_it_and_labels_speak_the_language():
    plan = _plan('<p>See <a href="https://example.org/">the famous report</a> now.</p>')
    note = {"anchor_text": "famous", "body": "Well known."}
    for language, label in (("ja", "訳注："), ("fi", "Translator’s note: ")):
        soup = _render(plan, language, notes={plan.blocks[0].id: [note]})
        link = soup.find("a", href="https://example.org/")
        assert link.find("a") is None
        assert link.next_sibling["role"] == "doc-noteref"
        shown = soup.find(class_="translator-note-label")
        assert shown.get_text() == label
        assert shown.get("lang") == ("en" if language == "fi" else None)


def test_bilingual_export_pairs_divs_and_runs_of_text():
    source = (
        '<html lang="en"><body><div class="author">Jane Roe<sup>*</sup></div>'
        "<section>Lead <em>in</em><p>Body.</p></section></body></html>"
    )
    target = source.replace("Lead", "Wstęp").replace("Body.", "Treść.")
    result = _bilingual.compose_bilingual_html(
        source,
        target,
        layout="alternating",
        source_language="en",
        target_language="pl",
    )
    text = BeautifulSoup(result, "html.parser").get_text(" ")
    for words in ("Jane Roe", "Lead", "Wstęp", "Body.", "Treść."):
        assert words in text


def test_bilingual_export_of_a_merged_book_keeps_its_title_in_the_translation():
    plan = _plan("<h1>The Way</h1><p>The road goes</p><p>ever on.</p>")
    plan = _corrections.build_successor_plan(
        plan, block_id=plan.blocks[1].id, action="merge_next"
    ).plan
    translated = _trial.source_as_translation(plan, "fr").replace("The Way", "La Voie")

    request = _export_request(
        plan, "fr", translated, export_format="docx", bilingual_layout="parallel"
    )
    assert request.metadata["title"] == "La Voie"
    assert "<title>La Voie</title>" in request.semantic_html

    named = _export_request(
        plan,
        "fr",
        translated,
        export_format="docx",
        export_metadata={"title": "Mine"},
    )
    assert named.metadata["title"] == "Mine"


def test_a_long_bilingual_book_passes_the_limit_of_a_source_document():
    paragraphs = "".join(f'<p id="p{n}" class="a">Line.</p>' for n in range(12_000))
    html = f'<html lang="en"><body>{paragraphs}</body></html>'
    presented = _module("export_presentation").present_export(
        _bilingual.compose_bilingual_html(
            html,
            html,
            layout="alternating",
            source_language="en",
            target_language="pl",
        ),
        {"title": "Long", "language": "pl"},
    )
    assert presented.count("carlina-bilingual-target") == 12_000


def test_long_non_latin_details_fit_and_a_draft_loses_only_what_does_not():
    description = "説" * 4_000
    saved = _metadata.normalize_export_metadata(
        {"description": description, "rights": "п" * 4_000}
    )
    assert saved["description"] == description
    merged = _module("export_metadata_generation").merge_metadata_draft(
        {"metadata": {}, "editable_fields": ["title", "description"]},
        {
            "title": "Path",
            "subtitle": "",
            "authors": [],
            "description": "bad\x00",
            "subjects": [],
        },
    )
    assert merged == {"title": "Path"}


@pytest.mark.usefixtures("fixture_app")
def test_retranslation_retires_the_model_notes_nobody_edited():
    project, plan, record = _translated("RetiredNotes", "<p>Gamma keeps going.</p>", {})
    block = plan.blocks[0]
    first_note = {"anchor": "idzie", "body": "Keeps walking."}
    _model_target(project, plan, record, block, "Gamma idzie dalej.", first_note)

    revision = _target_persistence.persist_target_revision(
        record,
        _candidate(plan, record, block, "Gamma wciąż idzie dalej."),
        target_language=project.target_lang,
        author_type="model",
        notes=[{"anchor": "idzie", "body": "Walks on."}],
    )
    span_set = _alignment_persistence.persist_target_span_set(
        record, revision, verified_plan=plan
    )
    alignment = _alignment_persistence.persist_alignment_revision(
        record, span_set, review_state="needs_review", verified_plan=plan
    )
    _target_persistence.activate_target_revision(
        record,
        block_id=block.id,
        revision_id=revision.id,
        alignment_revision_id=alignment.id,
        expected_version=1,
        verified_plan=plan,
    )
    db.session.commit()

    states = {
        note["body"]: note["state"]
        for note in _scholarly.list_reader_notes(project, include_retired=True)
    }
    assert states == {"Keeps walking.": "retired", "Walks on.": "active"}
    html = _target_persistence.render_persisted_target_document(record)
    assert "Walks on." in html
    assert "Keeps walking." not in html


_RECIPE = {
    "epub_options": {"chapter_level": 2},
    "epub_cover": {"mode": "generated"},
    "epub_image_mode": "webp",
}


def test_mcp_export_applies_the_saved_edition_and_a_retry_keeps_it(
    setup,  # noqa: F811
    monkeypatch,
):
    _app, project, client, _other, queue, _references = setup
    edition = {
        "version": 3,
        "stale": False,
        "effective_recipe": {
            **_RECIPE,
            "epub_options": normalize_epub_options(_RECIPE["epub_options"]),
        },
    }
    monkeypatch.setattr(client, "epub_edition_get", lambda _id: edition)

    started = client.export_document(
        project.id, idempotency_key="saved", use_saved_edition=True
    )
    assert started["saved_edition"] == {"version": 3, "stale": False, "applied": True}
    job = queue.jobs[0][1]
    assert job["epub_cover"] == {"mode": "generated"}
    assert job["epub_image_mode"] == "webp"
    assert job["epub_options"]["chapter_level"] == 2

    edition["effective_recipe"] = {**edition["effective_recipe"], "epub_cover": {}}
    retried = client.export_document(
        project.id, idempotency_key="saved", use_saved_edition=True
    )
    assert retried["operation_id"] == started["operation_id"]
    assert len(queue.jobs) == 1


def test_document_mcp_export_and_preflight_apply_the_saved_edition(
    export_app,  # noqa: F811
):
    with export_app.app_context():
        document = _document()
        queue = TaskQueue(export_app.instance_path, "doc_processor")
        service, _context = _service(export_app, queue)
        plain = service.epub_preflight(document.id, use_saved_edition=True)
        assert "saved_edition" not in plain
        service.epub_edition_save(
            document.id,
            recipe=_RECIPE,
            expected_version=0,
            expected_source_revision=plain["edition_revision"],
        )

        review = service.epub_preflight(document.id, use_saved_edition=True)
        assert review["saved_edition"]["applied"] is True
        assert review["options"]["chapter_level"] == 2

        request = {
            "idempotency_key": "saved",
            "expected_revision": review["revision"],
            "epub_review_hash": review["review_hash"],
            "use_saved_edition": True,
        }
        started = service.export_document(document.id, **request)
        assert started["saved_edition"]["version"] == 1
        _claim, delivery = queue.queue.claim(lease_seconds=30)
        assert delivery["payload"]["epub_cover"] == {"mode": "generated"}
        retried = service.export_document(document.id, **request)
        assert retried["operation_id"] == started["operation_id"]
        queue.close()


@pytest.mark.parametrize(
    ("known", "title"),
    [("The Way", "La Voie"), ("", "La Voie"), ("A Book of Ways", None)],
)
def test_a_heading_stands_for_the_title_only_if_the_source_opens_with_it(known, title):
    plan = SimpleNamespace(
        snapshot=SimpleNamespace(
            output_html="<h1>The Way</h1><p>Text.</p><h1>Later</h1>",
            metadata={"title": known},
        )
    )
    assert _export._translated_title(plan, "<h1>La<br>Voie</h1><p>Texte.</p>") == title


def test_a_long_description_in_any_script_reaches_the_file():
    plan = _plan("<h1>The Way</h1><p>Text.</p>")
    description = "\u66f8" * 4_000
    request = _export_request(
        plan,
        "ja",
        _trial.source_as_translation(plan, "ja"),
        export_format="epub",
        export_metadata={"description": description},
    )
    assert request.metadata["description"] == description


def test_only_a_named_script_or_region_decides_about_chinese():
    labels = _rendering.reader_labels
    assert labels("zh-TW").note == labels("zh-Hant").note != labels("zh").note
    assert labels("zh-Hans-TW").note == labels("zh-x-tw").note == labels("zh").note


@pytest.mark.parametrize(
    ("language", "label"), [("pl", "Przekład"), ("en-GB", "Translated by"), ("fi", "")]
)
def test_a_generated_cover_names_the_translators_in_its_language(
    monkeypatch, language, label
):
    cover = import_module(f"{_PACKAGE.rpartition('.')[0]}.doc_processor.epub_cover")
    written: list[str] = []
    monkeypatch.setattr(
        cover,
        "_insert_cover_text",
        lambda _page, _rect, html, _css: written.append(html),
    )
    cover.render_title_cover(
        {"contributors": {"translators": ["Anna Nowak"]}, "language": language},
        title="Droga",
    )
    assert "Anna Nowak" in written[-1]
    assert label in written[-1] and ("translator-label" in written[-1]) is bool(label)


def test_a_word_file_is_read_in_the_direction_of_its_language(tmp_path):
    processor = f"{_PACKAGE.rpartition('.')[0]}.doc_processor"
    prepare = import_module(f"{processor}.docx_preprocessor").preprocess_html_for_docx
    finish = import_module(f"{processor}.print_export").finish_docx_export
    html = (
        '<p>שלום (1)</p><p dir="ltr" lang="en">Kept (1).</p>'
        "<table><tr><td>א</td><td>ב</td></tr></table>"
    )

    def paragraphs(language: str) -> tuple[list[bool], bool]:
        target = tmp_path / f"{language}.docx"
        pypandoc.convert_text(
            prepare(html),
            "docx",
            format="html",
            outputfile=str(target),
            extra_args=pandoc_language_options(language),
        )
        with zipfile.ZipFile(io.BytesIO(finish(target.read_bytes(), html))) as archive:
            document = archive.read("word/document.xml").decode()
        found = BeautifulSoup(document, "xml")
        return (
            [item.find("bidi") is not None for item in found.find_all("p")],
            found.find("bidiVisual") is not None,
        )

    assert paragraphs("he") == ([True, False, True, True], True)
    assert paragraphs("en") == ([False] * 4, False)
