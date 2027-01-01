"""Text that a page break cut in two is joined without losing a character."""

from __future__ import annotations

import io
import zipfile
from types import SimpleNamespace

import pytest
from bs4 import BeautifulSoup, Tag
from flask import Flask
from test_doc_processor_epub_packager import EPUBPackager
from test_doc_processor_page_joins import (
    _assemble,
    _text_without_markers,
    concatenate_html_pages,
)
from test_doc_processor_parsers import HtmlEpubParser, TxtParser


def _first(soup: BeautifulSoup, selector: str) -> Tag:
    found = soup.select_one(selector)
    assert found is not None
    return found


def _joined(tag: str, left: str, right: str) -> str:
    """Return the text of one block split over two pages."""

    soup = _assemble(
        f'<{tag} class="continues">{left}</{tag}>',
        f'<{tag} class="continued">{right}</{tag}>',
    )
    assert len(soup.find_all(tag)) == 1
    return _text_without_markers(_first(soup, tag))


def _joined_note(left: str, right: str) -> BeautifulSoup:
    def page(number: int, note: str) -> str:
        return (
            f"<main_content><p>Page {number}.</p></main_content>"
            f"<footnotes>{note}</footnotes>"
        )

    html = concatenate_html_pages(
        [
            page(1, f'<div class="footnote continues" id="fn1">{left}</div>'),
            page(2, f'<div class="footnote continued">{right}</div>'),
        ]
    )
    soup = BeautifulSoup(html, "html.parser")
    assert len(soup.select(".footnote")) == 1
    return soup


@pytest.mark.parametrize(
    ("left", "right", "expected"),
    [
        (
            r"Suppose that \(0&lt;x\) and",
            r"\(a&lt;b&lt;c\) holds for all \(n\).",
            r"Suppose that \(0<x\) and \(a<b<c\) holds for all \(n\).",
        ),
        (
            "See Smith &lt;http://www.a.org/b&gt;",
            "accessed.",
            "See Smith <http://www.a.org/b> accessed.",
        ),
        ("AT&amp;T; and", "R&amp;D", "AT&T; and R&D"),
        ("if (i&lt;s &amp;&amp; j&gt;0)", "run();", "if (i<s && j>0) run();"),
        ("&amp;lt; stays", "escaped", "&lt; stays escaped"),
        ("彼は a&lt;b と", "述べた。", "彼は a<b と述べた。"),
    ],
)
@pytest.mark.parametrize("tag", ["p", "li", "td", "dd"])
def test_every_character_survives_the_join(tag, left, right, expected):
    wrap = {"li": "ul", "td": "table", "dd": "dl"}.get(tag)
    if wrap is None:
        assert _joined(tag, left, right) == expected
        return
    opening, closing = ("<tr>", "</tr>") if tag == "td" else ("", "")
    row = ' class="continues"' if tag == "td" else ""
    opening = opening.replace("<tr>", f"<tr{row}>")
    soup = _assemble(
        f'<{wrap} class="continues">{opening}<{tag} class="continues">{left}</{tag}>{closing}</{wrap}>',
        f'<{wrap} class="continued">{opening}<{tag} class="continued">{right}</{tag}>{closing}</{wrap}>',
    )
    assert len(soup.find_all(tag)) == 1
    assert _text_without_markers(_first(soup, tag)) == expected


def test_a_comment_does_not_become_text():
    soup = _assemble(
        '<p class="continues">One<!-- a note --></p>', '<p class="continued">two.</p>'
    )
    assert _first(soup, "p").get_text() == "One two."


@pytest.mark.parametrize(
    ("left", "right", "expected"),
    [
        ("On the uncon-", "scious mind", "On the unconscious mind"),
        ("On the <em>uncon-</em>", "<em>scious</em>", "On the unconscious"),
        ("<b><i>uncon- </i></b>", "scious", "unconscious"),
        ("infor\u00ad", "mation", "information"),
        ("infor\u2010", "mation", "information"),
        ("რეც-", "ხვა", "რეცხვა"),
        ("The war of 1939-", "1945 ended.", "The war of 1939-1945 ended."),
        ("post-", "World War", "post-World War"),
        ("Jean-", "Paul Sartre", "Jean-Paul Sartre"),
        ("he said -", "and left.", "he said - and left."),
        ("he said --", "and left.", "he said -- and left."),
        ("東京-", "大阪", "東京-大阪"),
        ("בית-", "ספר", "בית-ספר"),
    ],
)
def test_only_a_hyphen_that_splits_a_word_is_removed(left, right, expected):
    assert _joined("p", left, right) == expected


@pytest.mark.parametrize(
    ("left", "right", "expected"),
    [
        (
            "This repeats the argument of the",
            "previous chapter.",
            "This repeats the argument of the previous chapter.",
        ),
        ("On the uncon-", "scious.", "On the unconscious."),
        (
            "In <em>Traumdeutung</em>, \n",
            "\n where a&lt;b.",
            "In Traumdeutung, where a<b.",
        ),
        ("以下の議論は前", "章を参照。", "以下の議論は前章を参照。"),
        (
            "<p>The argument of the</p>",
            "previous chapter.",
            "The argument of the previous chapter.",
        ),
        (
            "The argument of the",
            "<p>previous chapter.</p>",
            "The argument of the previous chapter.",
        ),
        (
            '<p class="continues">The argument of the</p>',
            '<p class="continued">previous chapter.</p>',
            "The argument of the previous chapter.",
        ),
    ],
)
def test_a_note_is_joined_by_the_same_rules(left, right, expected):
    note = _first(_joined_note(left, right), ".footnote")
    _first(note, ".footnote-marker").extract()
    assert note.get_text().strip() == expected


def test_a_second_paragraph_of_a_note_stays_a_paragraph():
    note = _first(_joined_note("<p>First.</p>", "<p>Second.</p>"), ".footnote")
    assert [item.get_text() for item in note.find_all("p")] == ["First.", "Second."]


def test_a_note_never_raises_for_a_list_it_contains():
    note = _joined_note(
        '<ol type="1" class="continues"><li>One</li></ol>',
        'text, then <ol type="a" class="continued"><li>Two</li></ol>',
    )
    assert len(_first(note, ".footnote").find_all("ol", recursive=False)) == 2


def test_the_second_half_keeps_its_language_direction_and_anchor():
    soup = _assemble(
        '<p class="continues">He quotes</p>',
        '<p class="continued" lang="he" dir="rtl" id="keep">בראשית ברא</p>',
    )
    assert len(soup.find_all("p")) == 1
    kept = _first(soup, "#keep")
    assert (kept["lang"], kept["dir"]) == ("he", "rtl")
    assert _text_without_markers(kept) == "בראשית ברא"


def test_an_anchor_that_the_first_page_already_has_is_not_repeated():
    soup = _assemble(
        '<p id="same" class="continues">One</p>',
        '<p id="same" class="continued">two</p>',
    )
    assert len(soup.select("#same")) == 1


def test_code_keeps_its_line_break_and_indentation():
    soup = _assemble(
        '<pre class="continues">if a-\n</pre>', '<pre class="continued">    b()</pre>'
    )
    assert _text_without_markers(_first(soup, "pre")) == "if a-\n    b()"


def test_the_page_marker_is_kept_in_front_of_an_image():
    soup = _assemble(
        '<p class="continues"><img src="a.png"/></p>',
        '<p class="continued"><img src="b.png"/></p>',
    )
    assert soup.select_one("#doc-page-2") is not None


LOOSE = "We assume that a &lt;b holds &amp;lt; here.<!-- hidden --><p>Next.</p>"


def _text_of(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    return " ".join(soup.get_text(" ").split())


def _import(source) -> str:
    status, html = HtmlEpubParser(str(source), 1, None, settings={}).process()
    assert status == "COMPLETED"
    return html


def test_html_import_keeps_loose_text(tmp_path):
    source = tmp_path / "loose.html"
    source.write_text(f"<html><body>{LOOSE}</body></html>", encoding="utf-8")
    assert _text_of(_import(source)) == "We assume that a <b holds &lt; here. Next."


def test_epub_import_keeps_loose_text(tmp_path):
    source = tmp_path / "loose.epub"
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("mimetype", "application/epub+zip")
        archive.writestr(
            "META-INF/container.xml",
            '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container" version="1.0">'
            '<rootfiles><rootfile full-path="book.opf" media-type="application/oebps-package+xml"/>'
            "</rootfiles></container>",
        )
        archive.writestr(
            "book.opf",
            '<package xmlns="http://www.idpf.org/2007/opf" version="3.0"><manifest>'
            '<item id="a" href="a.xhtml" media-type="application/xhtml+xml"/></manifest>'
            '<spine><itemref idref="a"/></spine></package>',
        )
        archive.writestr("a.xhtml", f"<html><body>{LOOSE}</body></html>")
    source.write_bytes(buffer.getvalue())
    assert _text_of(_import(source)) == "We assume that a <b holds &lt; here. Next."


def test_text_import_keeps_loose_text():
    html = TxtParser._normalize_chunk_html(LOOSE)
    assert _text_of(html) == "We assume that a <b holds &lt; here. Next."


def test_epub_export_keeps_loose_text(tmp_path):
    document = SimpleNamespace(
        filename="loose.html",
        output_html=f"<main>{LOOSE}</main>",
        output_markdown="",
        settings={"document_metadata": {"title": "Loose text", "language": "en"}},
    )
    target = tmp_path / "loose.epub"
    with Flask(__name__).app_context():
        EPUBPackager(document, str(target)).build()
    with zipfile.ZipFile(target) as archive:
        content = archive.read("EPUB/content-001.xhtml").decode("utf-8")
    assert "We assume that a &lt;b holds &amp;lt; here." in content
    assert "hidden" not in content
