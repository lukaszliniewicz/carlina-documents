"""What a source holds arrives in the document, or an issue names what did not."""

from __future__ import annotations

import base64
import time
import zipfile
from importlib import import_module
from io import BytesIO
from typing import TYPE_CHECKING

import pypandoc
import pytest
from bs4 import BeautifulSoup
from PIL import Image
from test_doc_processor_epub_ingestion import HtmlEpubParser, write_epub
from test_doc_processor_import_references import _processed

if TYPE_CHECKING:
    from pathlib import Path

_ADDON = "iarf" + "_assistant.addons.doc_processor"
_parsers = import_module(f"{_ADDON}.parsers")
_fb2 = import_module(f"{_ADDON}.parsers.fb2_parser")
_txt = import_module(f"{_ADDON}.parsers.txt_parser")
_quality = import_module(f"{_ADDON}.epub_quality")
_packager = import_module(f"{_ADDON}.epub_packager")
_review = import_module(f"{_ADDON}.document_review")
_semantic = import_module(f"{_ADDON}.semantic_document")
_repair = import_module(f"{_ADDON}.reference_repair")


def _png(side: int = 4) -> bytes:
    buffer = BytesIO()
    Image.effect_noise((side, side), 64).save(buffer, "PNG")
    return buffer.getvalue()


def _canonical(html: str, path: Path | None = None) -> str:
    return _semantic.canonicalize_document_html(
        html, user_id=1, source_file_path=str(path) if path else None
    ).html


def _import(path: Path):
    parser = HtmlEpubParser(str(path), 1, None)
    html = parser.process()[1]
    return html, [repair.code for repair in parser.import_repairs]


def _html_file(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "page.html"
    path.write_text(f"<html><body>{body}</body></html>", encoding="utf-8")
    return path


def test_formulas_become_tex_and_an_unknown_one_keeps_its_characters(tmp_path):
    body = (
        "<p>x <math><mfrac><mi>a</mi><msup><mi>b</mi><mn>2</mn></msup></mfrac></math>"
        ' <math display="block" alttext="E=mc^2"><mi>E</mi></math>'
        ' <math alttext="the root of z"><msqrt><mi>z</mi></msqrt></math>'
        " <math><semantics><mi>y</mi>"
        '<annotation encoding="application/x-tex">y_1</annotation>'
        "</semantics></math>"
        " <math><menclose><mn>7</mn></menclose></math></p>"
    )
    html, codes = _import(_html_file(tmp_path, body))

    assert r"\(\frac{a}{{b}^{2}}\)" in html
    assert r"\[E=mc^2\]" in html
    assert r"\(\sqrt{z}\)" in html
    assert r"\(y_1\)" in html
    assert "7</p>" in html
    assert codes == ["equation_unconverted"]


def test_formulas_keep_what_their_typeface_and_their_bar_mean(tmp_path):
    body = (
        "<p><math><mi mathvariant='double-struck'>R</mi></math>"
        " <math><mstyle mathvariant='bold'><mi>v</mi><mn>0</mn></mstyle></math>"
        " <math><mi mathvariant='normal'>d</mi><mi mathvariant='italic'>x</mi></math>"
        " <math><mfrac linethickness='0pt'><mi>n</mi><mi>k</mi></mfrac></math>"
        " <math><mfrac linethickness='2pt'><mi>p</mi><mi>q</mi></mfrac></math>"
        " <math><mi mathvariant='tailed'>t</mi></math></p>"
    )
    html, codes = _import(_html_file(tmp_path, body))

    assert r"\(\mathbb{R}\)" in html
    assert r"\(\mathbf{v}\mathbf{0}\)" in html
    assert r"\(\mathrm{d}x\)" in html
    assert r"\(\begin{matrix}n \\ k\end{matrix}\)" in html
    assert r"\(\frac{p}{q}\)" in html
    assert codes == ["equation_unconverted"]


def test_epub_keeps_formulas_and_a_plate_framed_in_svg(tmp_path):
    path = write_epub(
        tmp_path / "book.epub",
        chapter="<html><body><p id='réf'>x <m:math xmlns:m='x'><m:mi>a</m:mi>"
        "</m:math></p><svg viewBox='0 0 1 1'><image xlink:href='plate.png'/></svg>"
        "</body></html>",
    )
    with zipfile.ZipFile(path, "a") as archive:
        archive.writestr("OPS/text/plate.png", _png())
    html, codes = _import(path)

    assert r"\(a\)" in html
    image = BeautifulSoup(html, "html.parser").find("img")
    assert (tmp_path / str(image["src"]).rpartition("/")[2]).is_file()
    assert codes == []


def test_a_picture_outside_the_folder_of_the_owner_is_named(tmp_path):
    (tmp_path / "other.png").write_bytes(_png())
    folder = tmp_path / "mine"
    folder.mkdir()
    (folder / "own.png").write_bytes(_png())
    body = (
        '<p><img alt="own" src="own.png"><img alt="above" src="../other.png">'
        f'<img alt="elsewhere" src="{tmp_path / "other.png"}"></p>'
    )
    html, codes = _import(_html_file(folder, body))

    assert [image["alt"] for image in BeautifulSoup(html, "html.parser")("img")] == [
        "own"
    ]
    assert codes == ["image_missing", "image_missing"]


def test_text_in_forms_and_buttons_stays(tmp_path):
    body = (
        '<form><h1>Title</h1><p>Body <button>text</button></p><input value="no">'
        "</form><video src='film.mp4'></video>"
    )
    html, codes = _import(_html_file(tmp_path, body))

    assert "Title" in html
    assert "Body text" in _canonical(html)
    # The entry that was filled in, and the film.
    assert codes == ["embedded_content_removed"] * 2


def test_a_page_with_nothing_to_keep_is_refused(tmp_path):
    path = _html_file(tmp_path, "<canvas></canvas>")

    with pytest.raises(ValueError, match="Nothing readable"):
        _import(path)


def test_large_data_pictures_become_files_and_web_pictures_are_named(tmp_path):
    data = _png(1000)
    assert len(data) > 800_000 * 3 // 4
    encoded = base64.b64encode(data).decode()
    body = (
        f'<p><img alt="fig" src="data:image/png;base64,{encoded}"></p>'
        '<p><img alt="far" src="https://example.org/a.png"></p>'
        '<p><img src="missing.png"></p>'
    )
    path = _html_file(tmp_path, body)
    html, codes = _import(path)

    sources = [
        image.get("src")
        for image in BeautifulSoup(_canonical(html, path), "html.parser")("img")
    ]
    assert len(sources) == 1
    assert "[Image not included: far]" in html
    assert codes == ["remote_image_removed", "image_missing"]
    assert next(tmp_path.glob("html_*.png")).read_bytes() == data


@pytest.mark.parametrize(
    ("name", "encoding", "text", "declared"),
    [
        ("a.html", "windows-1251", "Привет, мир и книги для читателей", True),
        ("b.txt", "cp1250", "Zażółć gęślą jaźń i wszystkie źródła książek", False),
        ("c.txt", "utf-8-sig", "Title", False),
        ("d.txt", "utf-16", "Zażółć", False),
    ],
)
def test_other_character_sets_are_read_without_replacement(
    tmp_path, name, encoding, text, declared
):
    path = tmp_path / name
    head = f'<meta charset="{encoding}">' if declared else ""
    body = f"{head}<p>{text}</p>" if path.suffix == ".html" else text
    path.write_bytes(body.encode(encoding))
    parser = _parsers.get_parser(str(path), 1, None)
    html = parser.process()[1]

    assert text in html
    assert "\ufeff" not in html
    codes = [repair.code for repair in parser.import_repairs]
    assert codes == (["encoding_guessed"] if encoding == "cp1250" else [])
    assert _repair.import_issues(parser.import_repairs) is not None


def test_an_unreadable_file_is_refused(tmp_path):
    path = tmp_path / "noise.txt"
    path.write_bytes(bytes(range(128, 256)) * 3)

    with pytest.raises(ValueError, match="character set"):
        _txt.TxtParser(str(path), 1, None).process()


def test_old_word_files_are_refused_with_advice(tmp_path):
    with pytest.raises(ValueError, match="DOCX"):
        _parsers.get_parser(str(tmp_path / "old.doc"), 1, None)


def _pandoc_file(tmp_path: Path, kind: str, source: str) -> Path:
    path = tmp_path / f"book.{kind}"
    pypandoc.convert_text(
        source,
        to=kind,
        format="markdown",
        outputfile=str(path),
        extra_args=["--standalone", f"--resource-path={tmp_path}"],
    )
    return path


TITLED = """---
title: My Title
subtitle: The Sub
author: An Author
date: 2020
---

Text.
"""


def test_word_title_lines_are_kept_once(tmp_path):
    html = _import(_pandoc_file(tmp_path, "docx", TITLED))[0]
    for line in ("My Title", "The Sub", "An Author", "2020"):
        assert html.count(line) == 1

    repeated = _pandoc_file(tmp_path, "docx", TITLED + "\n# My Title\n")
    assert _import(repeated)[0].count("My Title") == 1


@pytest.mark.parametrize("kind", ["odt", "rtf"])
def test_odt_and_rtf_pictures_are_stored(tmp_path, kind):
    (tmp_path / "p.png").write_bytes(_png())
    html = _import(_pandoc_file(tmp_path, kind, "![pic](p.png)\n"))[0]

    source = str(BeautifulSoup(html, "html.parser").find("img")["src"])
    assert (tmp_path / source).is_file()
    assert source.startswith(f"{kind}_")


def test_a_lost_odt_formula_is_named(tmp_path):
    path = _pandoc_file(tmp_path, "odt", "With $x^2$ here.\n")

    assert _import(path)[1] == ["equation_missing"]


def test_word_formulas_arrive_as_tex(tmp_path):
    path = _pandoc_file(tmp_path, "docx", "With $x^2$ here.\n\n$$y=\\frac{1}{2}$$\n")
    html, codes = _import(path)

    assert r"\(x^{2}\)" in html
    assert r"\[y = \frac{1}{2}\]" in html
    assert "script" not in html
    assert codes == []


def test_a_formula_that_arrived_does_not_hide_a_lost_one(tmp_path):
    path = _pandoc_file(tmp_path, "odt", "With $x^2$ here and $y+1$ there.\n")
    with zipfile.ZipFile(path) as archive:
        members = {item: archive.read(item) for item in archive.infolist()}
    with zipfile.ZipFile(path, "w") as archive:
        for item, data in members.items():
            # Pandoc reads a formula under the address that LibreOffice writes.
            archive.writestr(item, data.replace(b'"Formula-0/"', b'"./Formula-0"'))
    parser = HtmlEpubParser(str(path), 1, None)
    html = parser.process()[1]

    assert "x^{2}" in html
    (repair,) = parser.import_repairs
    assert (repair.code, repair.excerpt) == ("equation_missing", "y+1")


def test_notes_of_an_fb2_book_are_no_headings(tmp_path):
    path = tmp_path / "book.fb2"
    path.write_text(
        '<FictionBook xmlns="http://www.gribuser.ru/xml/fictionbook/2.0" '
        'xmlns:l="http://www.w3.org/1999/xlink"><body><section><title><p>One</p>'
        '</title><p>A<a l:href="#n1" type="note">[1]</a>'
        '<a l:href="#n2" type="note">[2]</a></p></section></body>'
        '<body name="comments"><title><p>Notes</p></title>'
        '<section id="n1"><title><p>1</p></title><p>First.</p></section>'
        '<section id="n2"><title><p>On names</p></title><p>Second.</p></section>'
        "</body></FictionBook>",
        encoding="utf-8",
    )
    html = _fb2.Fb2Parser(str(path), 1, None).process()[1]
    soup = BeautifulSoup(html, "html.parser")

    headings = [tag.get_text() for tag in soup(["h1", "h2", "h3"])]
    assert headings == ["One", "Notes"]
    assert soup.find(attrs={"data-footnote-label": "1"}).get_text() == "First."
    assert soup.find("strong").get_text() == "On names"


def test_titles_of_fb2_notes_keep_their_words_and_targets(tmp_path):
    path = tmp_path / "book.fb2"
    path.write_text(
        '<FictionBook xmlns="http://www.gribuser.ru/xml/fictionbook/2.0" '
        'xmlns:l="http://www.w3.org/1999/xlink"><body><section><title><p>One</p>'
        '</title><p>A<a l:href="#n1" type="note">*</a><a l:href="#" type="note">x</a>'
        '<a l:href="#t1">title</a><a l:href="#t2">mark</a></p></section></body>'
        '<body name="extra"><section><title><p>Plain</p></title><p>Text.</p>'
        '</section></body><body name="notes"><title><p>Notes</p></title>'
        '<section id="n1"><title><p id="t1">Civil</p></title><p>First.</p></section>'
        '<section id="n2"><title><p>Li</p></title><p>Second.</p></section>'
        '<section id="n3"><title><p id="t2">XIV</p></title><p>Third.</p></section>'
        "</body></FictionBook>",
        encoding="utf-8",
    )
    html = _fb2.Fb2Parser(str(path), 1, None).process()[1]
    soup = BeautifulSoup(html, "html.parser")

    assert [tag.get_text() for tag in soup("strong")] == ["Civil", "Li"]
    assert soup.find(attrs={"data-footnote-label": "XIV"}).get_text() == "Third."
    # A link without a target makes no notes of an ordinary part.
    assert [tag.get_text() for tag in soup(["h1", "h2"])] == ["One", "Plain", "Notes"]
    targets = [
        link["href"][1:] for link in soup("a") if link.get_text() in {"title", "mark"}
    ]
    assert len(targets) == 2 and all(soup.find(id=target) for target in targets)


def test_a_description_with_very_many_spaces_is_read_quickly():
    started = time.perf_counter()
    assert _semantic._one_line("a" + " " * 100_000 + "b \n c") == (
        "a" + " " * 100_000 + "b c"
    )
    assert time.perf_counter() - started < 1


def test_descriptions_are_joined_or_cut_and_empty_values_stay():
    long = "あ" * 1500
    result = _semantic.canonicalize_document_html(
        f'<ol reversed=""><li><img src="data:image/png;base64,AA==" alt="a\n b">'
        f'<img src="data:image/png;base64,AA==" alt=""><span title="{long}">x</span>'
        "</li></ol>",
        user_id=1,
    )
    soup = BeautifulSoup(result.html, "html.parser")

    assert soup.ol["reversed"] == "reversed"
    assert [image["alt"] for image in soup("img")] == ["a b", ""]
    assert soup.span["title"] == "あ" * 1365
    assert [item["code"] for item in result.diagnostics] == ["attribute_shortened"]
    assert _canonical(result.html) == result.html


def test_a_broken_address_costs_only_the_link(tmp_path):
    html, _ = _import(_html_file(tmp_path, '<p><a href="http://[oops">x</a></p>'))

    assert _canonical(html) == "<p><a>x</a></p>"
    import_module("carlina.core.semantic_export").validate_semantic_export_html(
        "<p>x</p>"
    )


def test_a_picture_without_source_is_reported_and_can_be_deleted():
    html = '<p id="a">Text</p><figure><img alt="lost"/></figure>'
    report = _quality.preflight_epub(html, {"title": "T"}, {})

    assert "image-source-missing" in str(report)
    review = _review.DocumentReview(html)
    figure = review._nodes[-1]
    edited = review.apply_edits(
        [
            {
                "element_id": figure.element_id,
                "delete_element": True,
                "expected_text": "",
            }
        ]
    )
    assert "<img" not in edited


def _without_picture(html: str) -> str:
    review = _review.DocumentReview(html)
    (figure,) = [node for node in review._nodes if node.tag.name == "figure"]
    return review.apply_edits(
        [
            {
                "element_id": figure.element_id,
                "delete_element": True,
                "expected_text": "",
            }
        ]
    )


def test_a_picture_without_source_goes_unless_something_points_to_it():
    figure = '<figure><img id="plate" src=" " alt="lost"/></figure>'
    assert "plate" not in _without_picture(f"<p>Text</p>{figure}")

    with pytest.raises(ValueError, match="protected"):
        _without_picture(f'<p>See <a href="#plate">the plate</a>.</p>{figure}')


def test_entries_and_words_in_drawings_are_named_and_a_query_is_no_loss(tmp_path):
    (tmp_path / "plate.png").write_bytes(_png())
    body = (
        '<form>Name <input value="Anna"><input type="hidden" value="x"></form>'
        "<svg><foreignObject><p>Important text</p><svg><text>Inner</text></svg>"
        "</foreignObject></svg>"
        '<p><img src="plate.png?v=1" alt="Plate"></p>'
    )
    parser = HtmlEpubParser(str(_html_file(tmp_path, body)), 1, None)
    html = parser.process()[1]

    assert [(repair.code, repair.excerpt) for repair in parser.import_repairs] == [
        ("embedded_content_removed", "input Anna"),
        ("embedded_content_removed", "Drawing (SVG)"),
    ]
    assert "Important text" in html and html.count("Inner") == 1
    assert 'src="plate.png"' in html


def test_a_formula_of_endless_depth_costs_only_itself(tmp_path):
    deep = "<mrow>" * 3_000 + "<mi>x</mi>" + "</mrow>" * 3_000
    html, codes = _import(
        _html_file(tmp_path, f"<p>Before <math>{deep}</math> after.</p>")
    )

    assert "Before x after." in html
    assert codes == ["equation_unconverted"]


def test_a_shortened_description_is_listed():
    html = f'<p>Text <img alt="a" title="{"x" * 5_000}" src="a.png"></p>'
    _result, repairs = _repair.canonicalize_complete_document(
        html, user_id=1, source_file_path=None
    )

    assert "attribute_shortened" in [repair.code for repair in repairs]
    assert "has been cut" in _repair.import_issues(repairs)[0]["reason"]


def test_a_lost_picture_takes_no_page_mark_or_cited_target_with_it():
    for figure, rest in (
        ('<figure><span role="doc-pagebreak"></span><img alt="x"/></figure>', ""),
        (
            '<figure><img id="plate" alt="lost"/></figure>',
            '<blockquote cite="#plate">Words</blockquote>',
        ),
    ):
        with pytest.raises(ValueError, match="protected"):
            _without_picture(f"<p>Text</p>{figure}{rest}")


def test_a_lost_picture_leaves_its_long_description_as_text():
    soup = BeautifulSoup(
        '<figure><img alt="Plate" hidden id="p">'
        '<div class="image-description-v1" id="d">Details.</div></figure>',
        "html.parser",
    )
    _packager._describe_lost_image(soup, soup.img)

    assert str(soup.span) == '<span hidden="" id="p">Plate</span>'
    assert soup.find(id="d").get_text() == "Details."
    assert soup.find(id="d").get("class") is None


def test_a_body_without_a_name_is_read_by_what_it_holds(tmp_path):
    def headings(second: str) -> list[str]:
        path = tmp_path / "book.fb2"
        path.write_text(
            '<FictionBook xmlns="http://www.gribuser.ru/xml/fictionbook/2.0" '
            'xmlns:l="http://www.w3.org/1999/xlink"><body>'
            "<section><title><p>I</p></title><p>Chapter"
            '<a type="note" l:href="#n1">1</a></p></section></body>'
            f"<body>{second}</body></FictionBook>",
            encoding="utf-8",
        )
        html = _fb2.Fb2Parser(str(path), 1, None).process()[1]
        found = BeautifulSoup(html, "html.parser").find_all(["h1", "h2", "h3"])
        return [title.get_text(strip=True) for title in found]

    nested = "<section><title><p>A</p></title><p>A note.</p></section>"
    note = f'<section id="n1">{nested}</section>'
    chapter = "<section><title><p>II</p></title><p>Text.</p></section>"
    assert headings(note + "<section><p>Nobody cites it.</p></section>") == ["I"]
    assert headings(chapter + chapter + note) == ["I", "II", "II", "A"]


def test_a_section_of_notes_does_not_turn_a_book_into_notes(tmp_path):
    path = tmp_path / "book.fb2"
    path.write_text(
        '<FictionBook xmlns="http://www.gribuser.ru/xml/fictionbook/2.0" '
        'xmlns:l="http://www.w3.org/1999/xlink"><body>'
        "<section><title><p>I</p></title><p>Chapter"
        '<a type="note" l:href="#n1">1</a></p></section>'
        '<section id="n1"><p>A note.</p></section></body></FictionBook>',
        encoding="utf-8",
    )
    soup = BeautifulSoup(_fb2.Fb2Parser(str(path), 1, None).process()[1], "html.parser")

    assert [title.get_text(strip=True) for title in soup.find_all(["h1", "h2"])] == [
        "I"
    ]


@pytest.mark.parametrize(
    "settings", [{}, {"mcp_extraction_issues_policy": "issues-v1"}]
)
def test_an_import_lists_web_pictures_in_the_issues(tmp_path, monkeypatch, settings):
    def write(path):
        path.write_text(
            "<h1>T</h1>" + '<img src="https://example.org/a.png" alt="far">' * 25,
            encoding="utf-8",
        )

    with _processed(tmp_path, "web.html", write, settings) as (document, issues):
        assert document.status == "completed"
        (issue,) = issues
        assert "(25 places)" in issue["report"]["reason"]
