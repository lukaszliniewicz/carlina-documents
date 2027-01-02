"""What a reader gets from the Word, HTML and Markdown files of a document."""

from __future__ import annotations

import base64
import io
import re
import sys
import zipfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pypandoc
import pytest
from bs4 import BeautifulSoup
from flask import Flask

from carlina.core.language import is_rtl_language
from iarf_assistant.addons.doc_processor import print_export, routes, worker
from iarf_assistant.addons.doc_processor.docx_notes import preserve_repeated_docx_notes
from iarf_assistant.addons.doc_processor.docx_preprocessor import (
    preprocess_html_for_docx,
)

PIXEL = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9Q"
    "DwADhgGAWjR9awAAAABJRU5ErkJggg=="
)


class Queue:
    def set_status(self, _job_id: str, _status: dict[str, Any]) -> None:
        pass


def _members(data: bytes) -> dict[str, str]:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        return {
            name: archive.read(name).decode("utf-8", "replace")
            for name in archive.namelist()
        }


def _words(xml: str) -> str:
    return "".join(re.findall(r"<w:t(?: [^>]*)?>([^<]*)</w:t>", xml))


def _docx(tmp_path: Path, html: str, **options: Any) -> dict[str, str]:
    prepared = preprocess_html_for_docx(html, **options)
    output = tmp_path / "out.docx"
    pypandoc.convert_text(
        prepared,
        "docx",
        format="html",
        outputfile=str(output),
        extra_args=[f"--reference-doc={print_export.docx_reference_path()}"],
    )
    data = preserve_repeated_docx_notes(output.read_bytes(), prepared)
    return _members(print_export.finish_docx_export(data, html))


def _document(tmp_path: Path, html: str, **values: Any) -> SimpleNamespace:
    """A stored PDF extraction with one picture beside its source file."""

    folder = tmp_path / "uploads" / "7" / "doc_processor_docs" / "d1"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "book.pdf").write_bytes(b"%PDF")
    (folder / "p.png").write_bytes(PIXEL)
    language = values.pop("language", None)
    metadata = {"title": "Book", **({"language": language} if language else {})}
    return SimpleNamespace(
        id="d1",
        user_id=7,
        filename="book.pdf",
        file_path=str(folder / "book.pdf"),
        status="completed",
        output_html=html,
        output_markdown=None,
        metadata_record=None,
        settings={"document_metadata": metadata},
        **values,
    )


def _app(tmp_path: Path) -> Flask:
    app = Flask(__name__)
    app.config["CARLINA_UPLOADS_DIR"] = str(tmp_path / "uploads")
    return app


def _text_export(document: SimpleNamespace, export_format: str) -> str:
    uploads = Path(document.file_path).parents[3]
    with _app(uploads.parent).app_context():
        return routes._render_text_document_export(document, export_format)[0]


def test_amounts_keep_their_dollar_signs(tmp_path):
    files = _docx(tmp_path, "<p>It cost $5 in 1990 and $10 now.</p>")

    assert _words(files["word/document.xml"]) == "It cost $5 in 1990 and $10 now."


def test_notes_without_a_reference_are_listed_under_a_heading(tmp_path):
    files = _docx(
        tmp_path,
        '<p>Text<a role="doc-noteref" href="#a">1</a></p>'
        '<aside role="doc-footnote" id="a"><p>Linked note.</p></aside>'
        '<aside role="doc-footnote" id="b"><p>Orphan note.</p></aside>',
        language="de",
    )

    body = _words(files["word/document.xml"])
    assert "AnmerkungenOrphan note." in body
    assert "Linked note." in _words(files["word/footnotes.xml"])


def test_a_heading_called_footnotes_stays(tmp_path):
    files = _docx(tmp_path, '<h2 id="footnotes">Footnotes</h2><p>About them.</p>')

    assert "FootnotesAbout them." in _words(files["word/document.xml"])


def test_a_note_that_cites_a_note_still_exports(tmp_path):
    files = _docx(
        tmp_path,
        '<p>x<a role="doc-noteref" href="#fn1">1</a> '
        'y<a role="doc-noteref" href="#fn2">2</a></p>'
        '<section class="footnotes"><ol>'
        '<li id="fn1" role="doc-endnote"><p>See note '
        '<a role="doc-noteref" href="#fn2">2</a>.</p></li>'
        '<li id="fn2" role="doc-endnote"><p>The other.</p></li></ol></section>',
    )

    notes = _words(files["word/footnotes.xml"])
    assert "See note 2." in notes and "The other." in notes


def test_notes_keep_their_links_when_names_are_taken(tmp_path):
    files = _docx(
        tmp_path,
        '<h2 id="fnref1">Start</h2><p>One<a id="r1" href="#x" role="doc-noteref">1</a>, see '
        '<a href="#fn1">the other note</a>, <a href="#mark">that mark</a> and '
        '<a href="#fnref1">this</a>.</p>'
        '<aside id="x" role="doc-footnote"><p>Cited'
        '<a id="mark" href="#y" role="doc-noteref">2</a>.</p></aside>'
        '<aside id="y" role="doc-footnote"><p>Nested.</p></aside>'
        '<aside id="fn1" role="doc-footnote"><p>Not cited.</p></aside>',
    )

    body = files["word/document.xml"]
    assert "Not cited." in _words(body)
    assert "Cited2." in _words(files["word/footnotes.xml"])
    for name in ("fn1-source", "fnref1-source"):
        assert f'w:anchor="{name}"' in body and f'w:name="{name}"' in body
    assert 'w:anchor="mark"' in body
    assert 'w:name="mark"' in files["word/footnotes.xml"]


def test_word_files_carry_no_local_path(tmp_path):
    picture = tmp_path / "private-folder" / "p.png"
    picture.parent.mkdir()
    picture.write_bytes(PIXEL)

    files = _docx(
        tmp_path,
        '<p><img src="p.png" alt="Chart"/></p>',
        doc_file_path=str(picture.parent / "book.pdf"),
    )

    assert 'descr="Chart"' in files["word/document.xml"]
    assert any(name.startswith("word/media/") for name in files)
    assert not [name for name, text in files.items() if "private-folder" in text]


def test_right_to_left_heading_properties_stay_in_schema_order(tmp_path):
    files = _docx(tmp_path, '<h1 dir="rtl">\u05e9\u05dc\u05d5\u05dd</h1><p>x</p>')

    properties = re.search(r"<w:pPr>(.*?)</w:pPr>", files["word/document.xml"])
    assert properties is not None
    order = re.findall(r"<w:(\w+)", properties[1])
    assert order.index("pageBreakBefore") < order.index("bidi")


@pytest.mark.parametrize("scope", ["document", "project"])
def test_word_files_name_the_language_of_the_text(tmp_path, scope):
    document = _document(tmp_path, "<h1>Book</h1><p>\u6771\u4eac</p>", language="ja")
    project = SimpleNamespace(
        id="p1",
        name="Books",
        user_id=7,
        documents=[SimpleNamespace(document=document)],
    )
    payload = {"user_id": 7, "format": "docx", "document_id": "d1", "project_id": "p1"}
    handler = worker.export_document if scope == "document" else worker.export_project
    row = document if scope == "document" else project

    with (
        _app(tmp_path).app_context(),
        patch.object(worker.db.session, "get", return_value=row),
    ):
        result = handler(payload, Queue(), f"job-{scope}")

    output = Path(result["output_path"])
    styles = _members(output.read_bytes())["word/styles.xml"]
    output.unlink()
    assert 'w:eastAsia="ja"' in styles


def test_html_keeps_ruby_and_opens_right_to_left(tmp_path):
    ruby = "<p><ruby>\u6771\u4eac<rt>\u3068\u3046\u304d\u3087\u3046</rt></ruby></p>"
    japanese = _text_export(_document(tmp_path, ruby), "html")
    hebrew = _text_export(
        _document(tmp_path, "<p>\u05e9\u05dc\u05d5\u05dd</p>", language="he"), "html"
    )

    assert "<rt>\u3068\u3046\u304d\u3087\u3046</rt></ruby>" in japanese
    assert BeautifulSoup(hebrew, "html.parser").html["dir"] == "rtl"


def test_pdf_gets_the_ruby_readings_apart_from_the_text(tmp_path):
    document = _document(
        tmp_path, "<p><ruby>\u99c5<rt>\u3048\u304d</rt></ruby>\u3067</p>"
    )
    seen = []
    client = SimpleNamespace(context=SimpleNamespace(run_managed_process=print))

    with (
        _app(tmp_path).app_context(),
        patch.object(worker.db.session, "get", return_value=document),
        patch.object(worker, "_get_client", return_value=client),
        patch.object(
            print_export,
            "render_pdf_export",
            side_effect=lambda html, **_options: seen.append(html) or b"%PDF",
        ),
    ):
        result = worker.export_document(
            {"format": "pdf", "document_id": "d1"}, Queue(), "job-pdf"
        )

    Path(result["output_path"]).unlink()
    assert "<ruby>\u99c5<rt>\u3048\u304d</rt></ruby>" in seen[0]


def test_markdown_has_footnotes_pictures_and_literal_markup(tmp_path):
    markdown = _text_export(
        _document(
            tmp_path,
            "<h1>Book</h1><p>10<sup>6</sup> H<sub>2</sub>O &lt;tag&gt;</p>"
            "<p># no</p><p>1. May</p><p>\\(a_1 &lt; b\\)</p>"
            '<p>See<sup><a role="doc-noteref" id="r1" href="#fn1">1</a></sup>.</p>'
            '<p><img src="p.png" alt="Chart"/><img src="p.png" alt="[a\\"/></p>'
            "<pre><code># comment &lt;x&gt;</code></pre>"
            '<section role="doc-endnotes"><ol><li id="fn1" role="doc-endnote">'
            '<p>The note. <a role="doc-backlink" href="#r1">\u21a9</a></p>'
            "<p>More of it.</p></li></ol></section>",
        ),
        "md",
    )

    assert "10<sup>6</sup> H<sub>2</sub>O \\<tag>" in markdown
    assert "\n\\# no\n" in markdown and "\n1\\. May\n" in markdown
    assert "\\(a_1 < b\\)" in markdown
    assert "See[^1]." in markdown
    assert "[^1]: The note.\n\n    More of it." in markdown
    assert "![Chart][image-1]![\\[a\\\\][image-2]" in markdown
    assert "[image-1]: data:image/png;base64," in markdown
    assert "# comment <x>" in markdown
    assert "/uploads/" not in markdown and "](#fn" not in markdown
    assert str(tmp_path) not in markdown


def test_markdown_shows_a_note_that_only_a_note_cites_and_an_unlinked_one(tmp_path):
    markdown = _text_export(
        _document(
            tmp_path,
            '<p>x<a role="doc-noteref" href="#a">1</a></p>'
            '<aside role="doc-footnote" id="a"><p>First'
            '<a role="doc-noteref" href="#b">2</a></p></aside>'
            '<aside role="doc-footnote" id="b"><p>Second</p></aside>'
            '<aside role="doc-footnote" id="c"><p>Nobody cites this.</p></aside>',
        ),
        "md",
    )

    assert "[^1]: First<sup>2</sup>\n\n    <sup>2</sup> Second" in markdown
    assert "[^2]" not in markdown
    assert "Nobody cites this." in markdown
    shown = pypandoc.convert_text(markdown, "html", format="gfm")
    assert "Second" in shown and "Nobody cites this." in shown


def test_markdown_leads_to_a_note_that_two_notes_share(tmp_path):
    def note(name: str, text: str, cited: str = "") -> str:
        mark = '<a role="doc-noteref" href="#c">3</a>' if cited else ""
        return f'<aside role="doc-footnote" id="{name}"><p>{text}{mark}</p></aside>'

    marks = "".join(
        f'<a role="doc-noteref" href="#{name}">{number}</a>'
        for number, name in enumerate("ab", 1)
    )
    markdown = _text_export(
        _document(
            tmp_path,
            f"<p>x{marks}</p>{note('a', 'First', 'c')}{note('b', 'Second', 'c')}"
            f"{note('c', 'Shared')}",
        ),
        "md",
    )

    assert "[^1]: First<sup>3</sup>\n\n    <sup>3</sup> Shared" in markdown
    assert "[^2]: Second[^1]" in markdown
    assert markdown.count("Shared") == 1


def test_markdown_keeps_a_wrapped_paragraph_one_paragraph(tmp_path, monkeypatch):
    html = "<p>The result was\n# 4 in the list\n- and a dash\n2. May *x*</p>"
    monkeypatch.setitem(sys.modules, "html_to_markdown", None)
    markdown = _text_export(_document(tmp_path, html), "md")
    shown = BeautifulSoup(
        pypandoc.convert_text(markdown, "html", format="gfm"), "html.parser"
    )

    assert [tag.name for tag in shown.find_all(True)] == ["p"]
    words = " ".join(shown.get_text().split())
    assert words == "The result was # 4 in the list - and a dash 2. May *x*"


def test_word_names_notes_of_notes_by_the_number_they_have(tmp_path):
    prepared = BeautifulSoup(
        preprocess_html_for_docx(
            '<p>x<a role="doc-noteref" href="#a">1</a></p>'
            '<aside role="doc-footnote" id="a"><p>See '
            '<a role="doc-noteref" href="#b">*</a>'
            '<a role="doc-noteref" href="#c">2</a></p></aside>'
            '<aside role="doc-footnote" id="b"><p>Second</p></aside>'
            '<aside role="doc-footnote" id="c"><p>Third</p></aside>'
        ),
        "html.parser",
    )

    assert "See 2,3" in prepared.find(id="fn1").get_text()
    later = prepared.find(class_="unlinked-notes").ol
    assert later["start"] == "2"
    assert [item.get_text(strip=True) for item in later("li")] == ["Second", "Third"]


def test_word_renames_the_labels_of_a_diagram_with_it():
    prepared = preprocess_html_for_docx(
        '<figure class="mermaid-diagram-v1" id="fnref1"><figcaption>Flow</figcaption>'
        '<pre class="mermaid-template"><code>flowchart TD\nn0["{{a}}"]</code></pre>'
        '<div class="mermaid-labels"><p id="fnref1--a">Start</p></div></figure>'
    )
    assert "Start" in prepared


def test_markdown_draws_a_flowchart_with_its_labels(tmp_path):
    markdown = _text_export(
        _document(
            tmp_path,
            '<figure class="mermaid-diagram-v1" id="f"><figcaption>Flow</figcaption>'
            '<pre class="mermaid-template"><code>flowchart TD\nn0["{{a}}"]</code></pre>'
            '<div class="mermaid-labels"><p id="f--a">Start</p></div>'
            "</figure>",
        ),
        "md",
    )

    assert '```mermaid\nflowchart TD\nn0["Start"]' in markdown
    assert "{{" not in markdown


def _project_answer(
    tmp_path: Path, export_format: str, documents: list, mode: str = "concatenated"
) -> Any:
    project = SimpleNamespace(
        id="p1",
        name="Books",
        documents=[SimpleNamespace(document=item) for item in documents],
    )
    query = SimpleNamespace(
        filter_by=lambda **_filters: SimpleNamespace(first_or_404=lambda: project)
    )
    with (
        _app(tmp_path).test_request_context(f"/?format={export_format}&mode={mode}"),
        patch.object(routes, "DocumentProject", SimpleNamespace(query=query)),
        patch.object(routes, "current_user", SimpleNamespace(id=7)),
    ):
        return routes.export_project.__wrapped__("p1")


def _project_export(tmp_path: Path, export_format: str, documents: list) -> str:
    return _project_answer(tmp_path, export_format, documents).get_data(as_text=True)


def test_project_files_keep_code_and_name_each_language(tmp_path):
    documents = [
        _document(
            tmp_path,
            "<h1>Book</h1><pre><code># install it</code></pre>"
            '<nav class="source-toc"><p>Printed contents</p></nav>',
            language="ja",
        )
    ]

    markdown = _project_export(tmp_path, "md", documents)
    page = BeautifulSoup(_project_export(tmp_path, "html", documents), "html.parser")

    assert "\n# install it\n" in markdown and markdown.count("# Book") == 1
    assert "Printed contents" not in markdown
    assert page.html["lang"] == "ja"
    assert page.section["lang"] == "ja" and page.section["dir"] == "ltr"
    assert len(page.find_all("h1")) == 1


def test_markdown_shows_symbols_that_are_only_text(tmp_path):
    prose = r"2 * 3, *x*, snake_case, _y_, `z`, [a](b), C:\_d and \(a_1 * b_2\)"
    exported = _text_export(_document(tmp_path, f"<p>{prose}</p>"), "md").strip()

    assert exported.endswith(r"\(a_1 * b_2\)")
    assert "snake_case" in exported
    shown = BeautifulSoup(pypandoc.convert_text(exported, "html", format="gfm"), "lxml")
    assert shown.find(["em", "code", "a"]) is None
    assert shown.get_text().strip().startswith(prose.partition(r" and \(")[0])


@pytest.mark.parametrize("mode", ["concatenated", "separate"])
@pytest.mark.parametrize("export_format", ["md", "html"])
def test_a_damaged_text_is_refused_with_a_reason(tmp_path, mode, export_format):
    document = _document(tmp_path, "<p>Changed behind the back of the program.</p>")
    error = ValueError("The stored semantic document no longer matches its hash.")
    with patch.object(routes, "export_soup", side_effect=error):
        response, status = _project_answer(tmp_path, export_format, [document], mode)

    assert status == 503
    assert "does not pass its check" in response.get_json()["error"]


@pytest.mark.parametrize(
    ("language", "rtl"),
    [
        ("ar", True),
        ("ckb-IQ", True),
        ("he_IL", True),
        ("pa-Arab-PK", True),
        ("ar-Latn", False),
        ("en-x-arab", False),
        ("ar-u-nu-latn", True),
        ("de-AT", False),
        (None, False),
    ],
)
def test_the_script_of_a_language_decides_its_direction(language, rtl):
    assert is_rtl_language(language) is rtl
