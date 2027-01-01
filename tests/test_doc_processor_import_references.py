"""The notes and links of an imported book survive, and a dead link costs no book."""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from importlib import import_module
from types import SimpleNamespace

import pypandoc
import pytest
from bs4 import BeautifulSoup, Tag
from passive_run_support import passive_run
from test_doc_processor_epub_ingestion import HtmlEpubParser, write_epub

_ADDON = "iarf" + "_assistant.addons.doc_processor"
_docx = import_module(f"{_ADDON}.docx_preprocessor")
_epub = import_module(f"{_ADDON}.epub_packager")
_fb2 = import_module(f"{_ADDON}.parsers.fb2_parser")
_ledger = import_module(f"{_ADDON}.issue_ledger")
_marks = import_module(f"{_ADDON}.note_marks")
_repair = import_module(f"{_ADDON}.reference_repair")
_semantic = import_module(f"{_ADDON}.semantic_document")
_worker = import_module(f"{_ADDON}.worker")

BOOK = """# Über uns

Text[^1] and [a link](#über-uns) and [a dead one](#nowhere).

[^1]: A note.

    Its second paragraph.
"""


def _write(tmp_path, kind):
    path = tmp_path / f"book.{kind[:4]}"
    pypandoc.convert_text(
        BOOK,
        to=kind,
        format="markdown",
        outputfile=str(path),
        extra_args=["--standalone", "--metadata", "title=Book"],
    )
    return path


def _import(path):
    html = HtmlEpubParser(str(path), 1, None).process()[1]
    result, repairs = _repair.canonicalize_complete_document(
        html, user_id=1, source_file_path=str(path)
    )
    assert not result.errors
    return BeautifulSoup(result.html, "html.parser"), [item.code for item in repairs]


def _noted(soup) -> Tag:
    """Return the note that the only note reference leads to."""

    (reference,) = soup.find_all(_marks.is_doc_noteref)
    note = soup.find(id=reference["href"][1:])
    assert isinstance(note, Tag)
    assert _marks.is_doc_endnote(note)
    return note


def test_a_note_of_a_word_rtf_file_is_a_note(tmp_path):
    path = tmp_path / "book.rtf"
    path.write_text(
        r"{\rtf1\ansi\pard Text{\super\chftn{\footnote\pard\plain"
        r"\super\chftn\nosupersub  A note.\par}} and more.\par}",
        encoding="ascii",
    )
    soup, _repairs = _import(path)
    assert "A note." in _noted(soup).get_text()


@pytest.mark.parametrize("kind", ["docx", "odt", "epub2", "epub3", "html"])
def test_a_note_of_an_imported_book_is_a_note(tmp_path, kind):
    soup, repairs = _import(_write(tmp_path, kind))
    text = _noted(soup).get_text(" ", strip=True)
    assert "A note." in text
    assert "Its second paragraph." in text
    assert repairs == ["dead_link_removed"]
    assert "a dead one" in soup.get_text()
    assert soup.find("a", string="a link") is not None


@pytest.mark.parametrize(
    "notes",
    [
        '<section epub:type="endnotes"><ol><li id="n1">Note.</li></ol></section>',
        '<section epub:type="rearnotes"><p id="n1" epub:type="rearnote">Note.</p></section>',
        '<div><p><a id="n1" href="#r1">1</a> Note.</p><p><a id="n2"></a>Other.</p></div>',
        '<ol><li><p><a name="n1"></a>Note.</p><p>More.</p></li></ol>',
    ],
)
def test_a_reference_marks_its_note_however_the_book_writes_it(tmp_path, notes):
    path = tmp_path / "book.html"
    path.write_text(
        '<p>Text<a epub:type="noteref" id="r1" href="#n1">1</a>'
        f'<a class="footnote-ref" href="#n2">2</a></p>{notes}',
        encoding="utf-8",
    )
    html = HtmlEpubParser(str(path), 1, None).process()[1]
    soup = BeautifulSoup(html, "html.parser")
    note = soup.find(id="n1")
    assert note.name in {"li", "p"}
    assert _marks.is_doc_endnote(note)
    assert "Note." in note.get_text()
    assert "Other." not in note.get_text()
    assert ("More." in note.get_text()) is ("More." in notes)


@pytest.mark.parametrize(
    "target",
    [
        '<h2 id="n1">A chapter</h2>',
        '<section id="n1"><p>All the notes.</p></section>',
        '<div id="n1"><p id="n2">One.</p><p id="n3">Two.</p></div>',
        '<p id="n1"></p>',
        '<div id="n1"><aside role="doc-footnote">A note of its own.</aside></div>',
    ],
)
def test_a_reference_makes_no_note_of_anything_else(target):
    soup = BeautifulSoup(
        '<p>A<a class="footnote-ref big" href="#n1">1</a>'
        '<a class="footnote-ref" href="#n2">2</a>'
        f'<a class="footnote-ref" href="#n3">3</a></p>{target}',
        "html.parser",
    )
    _marks.settle_note_marks(soup)
    assert not _marks.is_doc_endnote(soup.find(id="n1"))
    # A class alone is only a hint, so this is an ordinary link now.
    assert soup.find("a", href="#n1")["class"] == "big"


@pytest.mark.parametrize("order", [("outer", "inner"), ("inner", "outer")])
def test_two_references_to_one_note_may_come_in_any_order(order):
    links = " ".join(
        f'<a class="footnote-ref" href="#{name}">{name}</a>' for name in order
    )
    soup = BeautifulSoup(
        f'<p>{links}</p><p id="outer"><span id="inner"></span>Note.</p>', "html.parser"
    )
    _marks.settle_note_marks(soup)
    assert all(map(_marks.is_doc_noteref, soup.find_all("a")))
    assert {link["href"] for link in soup.find_all("a")} == {"#outer"}


def test_an_edit_leaves_notes_alone_that_are_known_by_class():
    html = (
        '<p>A<a class="footnote-ref" href="#n">1</a></p>'
        '<div class="footnote" id="n">Note.</div>'
    )
    result = _semantic.canonicalize_document_html(html, user_id=1)
    assert not result.errors
    assert "doc-" not in result.html


def test_a_page_that_a_model_read_must_mark_its_notes():
    page = '<p>A<a role="doc-noteref" href="#n">1</a></p><p id="n">Note.</p>'
    codes = [
        item["code"]
        for item in _semantic.canonicalize_document_html(page, user_id=1).errors
    ]
    assert codes == ["noteref_target_not_endnote"]


@pytest.mark.parametrize(
    "note",
    [
        '<div class="footnote"><p><a id="n1"></a>Note.</p><p>More.</p></div>',
        '<div role="doc-endnote"><p id="n1">Note.</p><p>More.</p></div>',
    ],
)
def test_a_reference_into_a_marked_note_means_the_whole_note(note):
    soup = BeautifulSoup(
        f'<p>A<a class="footnote-ref" href="#n1">1</a></p>{note}', "html.parser"
    )
    _marks.settle_note_marks(soup)
    assert "More." in _noted(soup).get_text()


STORED_ENCODED = (
    '<p>Text<a class="footnote-ref" href="#%C3%BCber" id="r1">1</a></p>'
    '<div id="\u00fcber"><p>A note.</p></div>'
)


def test_an_encoded_link_finds_its_note_in_an_export():
    soup = BeautifulSoup(STORED_ENCODED, "html.parser")
    _marks.settle_note_marks(soup)
    assert _noted(soup).get_text() == "A note."


STORED = (
    '<p>Text<a class="footnote-ref" href="#fn1" id="r1">1</a></p>'
    '<div id="fn1"><p>A note. <a href="#r1">Back</a></p></div>'
)


def test_a_stored_book_with_class_marks_can_be_exported_and_edited(tmp_path):
    with pytest.raises(ValueError, match="does not resolve to a doc-endnote"):
        _semantic.validate_semantic_export(
            BeautifulSoup(STORED, "html.parser"), export_name="Before"
        )
    assert "A note." in _docx.preprocess_html_for_docx(STORED)
    document = SimpleNamespace(
        id="1",
        output_html=STORED,
        output_markdown="",
        file_path=None,
        filename="book.html",
        user_id=1,
        metadata_record=None,
        settings={"document_metadata": {"title": "Book", "language": "en"}},
    )
    output = tmp_path / "book.epub"
    _epub.EPUBPackager(document, str(output)).build()
    assert output.stat().st_size

    edited = _semantic.canonicalize_document_html(STORED, user_id=1)
    assert not edited.errors
    _noted(BeautifulSoup(edited.html, "html.parser"))


@pytest.mark.parametrize(
    "link", ["a-notes.xhtml#gone", "#gone", "other.xhtml", "other.xhtml#note"]
)
def test_a_dead_link_of_an_epub_becomes_text(tmp_path, link):
    chapter = (
        "<html><body><h1>Missing target</h1>"
        f'<p>See <a href="{link}">there</a>.</p></body></html>'
    )
    soup, repairs = _import(write_epub(tmp_path / "book.epub", chapter=chapter))
    assert "See there." in soup.get_text()
    assert soup.find("a", string="there") is None
    assert repairs.count("dead_link_removed") >= 1


def test_an_epub_link_may_lead_to_a_named_anchor_or_a_repeated_id(tmp_path):
    chapter = (
        '<html><body><p><a href="#k">One</a> <a href="#twice">Two</a></p>'
        '<p>Here<a name="k"></a></p><p id="twice">First</p><p id="twice">Second</p>'
        "</body></html>"
    )
    soup, repairs = _import(write_epub(tmp_path / "book.epub", chapter=chapter))
    assert "repeated_id_renamed" in repairs
    for text, place in (("One", "Here"), ("Two", "First")):
        target = soup.find(id=soup.find("a", string=text)["href"][1:])
        assert place in (target.get_text() or target.parent.get_text())


def test_a_dead_link_of_an_fb2_book_becomes_text(tmp_path):
    path = tmp_path / "book.fb2"
    path.write_text(
        '<FictionBook xmlns:l="http://www.w3.org/1999/xlink"><body><section>'
        "<title><p>Missing target</p></title>"
        '<p>See <a l:href="#gone">there</a>.</p></section></body></FictionBook>',
        encoding="utf-8",
    )
    html = _fb2.Fb2Parser(str(path), 1, None).process()[1]
    result, repairs = _repair.canonicalize_complete_document(
        html, user_id=1, source_file_path=str(path)
    )
    assert not result.errors
    assert "See there." in BeautifulSoup(result.html, "html.parser").get_text()
    assert [item.code for item in repairs] == ["dead_link_removed"]


def test_an_instruction_for_a_program_does_not_stay_in_the_text():
    """The Translator refused a whole book because of one."""

    result = _semantic.canonicalize_document_html(
        '<main><p>One <?pagebreak number="172"?>two.</p></main>', user_id=1
    )
    assert result.html == "<main><p>One two.</p></main>"
    assert not result.errors


def test_a_lost_picture_with_a_tab_in_its_name_is_listed(tmp_path):
    path = tmp_path / "book.fb2"
    path.write_text(
        '<FictionBook xmlns:l="http://www.w3.org/1999/xlink"><body><section>'
        '<image l:href="#gone" alt="A&#9;map"/><p>Text.</p></section></body>'
        "</FictionBook>",
        encoding="utf-8",
    )
    parser = _fb2.Fb2Parser(str(path), 1, None)
    assert "[Image missing: A" in parser.process()[1]
    (issue,) = _repair.import_issues(parser.import_repairs)
    assert issue["excerpt"] == "A map"


_DEAD_LINKS = '<p><a href="#top">Top</a> <a href="#gone">Gone</a></p>'


def _write_html(path):
    path.write_text(f"<h1>Old</h1>{_DEAD_LINKS}", encoding="utf-8")


def _write_epub(path):
    write_epub(path, chapter=f"<html><body>{_DEAD_LINKS}</body></html>")


def _write_fb2(path):
    links = _DEAD_LINKS.replace("href", "l:href")
    path.write_text(
        '<FictionBook xmlns:l="http://www.w3.org/1999/xlink"><body><section>'
        f"{links}</section></body></FictionBook>",
        encoding="utf-8",
    )


@contextmanager
def _processed(tmp_path, name, write, settings=None):
    """Import one file as the worker does; give the document and its issues."""

    with passive_run(tmp_path, pages=1, batches=[(1, 1)]) as run:
        db = _worker.db
        addon = SimpleNamespace(context=run.context())
        run.application.addon_manager = SimpleNamespace(
            get_loaded_addon=lambda _addon: addon
        )
        source = tmp_path / "uploads" / "1" / "doc_processor_docs" / name
        write(source)
        document = _worker.ProcessedDocument(
            id=str(uuid.uuid4()),
            user_id=1,
            filename=name,
            file_path=str(source),
            status="processing",
            settings={
                "active_job_id": "import-job",
                "engine_id": "llm_vision",
                **(settings or {}),
            },
        )
        db.session.add(document)
        db.session.commit()
        queue = SimpleNamespace(set_status=lambda *_args, **_kwargs: None)
        _worker.process_document({"document_id": document.id}, queue, "import-job")

        db.session.refresh(document)
        issues = _ledger.IssueLedgerService(run.service()).list(document.id)
        yield document, issues["items"]


@pytest.mark.parametrize(
    ("name", "write"),
    [("old.html", _write_html), ("old.epub", _write_epub), ("old.fb2", _write_fb2)],
)
def test_an_import_lists_what_it_left_out(tmp_path, name, write):
    with _processed(tmp_path, name, write) as (document, issues):
        assert document.status == "completed"
        (issue,) = issues
        assert issue["page_number"] is None
        assert issue["report"]["excerpt"].startswith("Top\nGone")
        assert "places)" in issue["report"]["reason"]
        assert ">Gone<" not in document.output_html
        assert "Gone" in document.output_html


def test_a_full_issue_list_costs_no_finished_import(tmp_path, monkeypatch):
    monkeypatch.setattr(_ledger, "MAX_DOCUMENT_ISSUES", 0)
    with _processed(tmp_path, "old.html", _write_html) as (document, issues):
        assert document.status == "completed"
        assert "Gone" in document.output_html
        assert issues == []
