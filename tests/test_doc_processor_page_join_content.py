"""Nothing that a page says gets lost, or merged with its neighbour, at a page join."""

from __future__ import annotations

import pytest
from bs4 import BeautifulSoup, Tag
from test_doc_processor_page_joins import (
    _assemble,
    _text_without_markers,
    concatenate_html_pages,
)
from test_doc_processor_pdf_utils import normalize_extracted_page_html


def _texts(tags: list[Tag]) -> list[str]:
    return [_text_without_markers(tag).strip() for tag in tags]


def _table(first: str, second: str) -> Tag:
    soup = _assemble(
        f'<table class="continues">{first}</table>',
        f'<table class="continued">{second}</table>',
    )
    (table,) = soup.find_all("table")
    return table


def _notes(*pages: str, **options) -> Tag:
    body = "<main_content><p>Text on this page.</p></main_content>"
    html = concatenate_html_pages(
        [f"{body}<footnotes>{page}</footnotes>" for page in pages], **options
    )
    section = BeautifulSoup(html, "html.parser").find("section", id="footnotes")
    assert isinstance(section, Tag)
    return section


HEAD = "<thead><tr><th>Year</th><th>Members</th></tr></thead>"


@pytest.mark.parametrize(
    "row",
    [
        "<tr><th></th><td>999</td></tr>",
        "<tr><th>Year</th><td>999</td></tr>",
        "<tr><th>Year</th><th>Guests</th></tr>",
    ],
)
def test_a_row_is_a_repeated_header_only_when_all_of_it_is_the_same(row):
    first = "<tr><th>Year</th><th>Members</th></tr><tr><th></th><td>111</td></tr>"
    table = _table(first, f"{row}<tr><td>1846</td><td>20</td></tr>")
    expected = " ".join(BeautifulSoup(row, "html.parser").get_text(" ").split())
    assert expected in [" ".join(text.split()) for text in _rows(table)]


def _rows(table: Tag) -> list[str]:
    return [row.get_text(" ") for row in table.find_all("tr")]


def test_a_repeated_header_is_dropped_wherever_it_is_marked():
    two_rows = (
        "<tr><th colspan='2'>Communities</th></tr>"
        "<tr><th>Year</th><th>Members</th></tr>"
    )
    for first in (f"<thead>{two_rows}</thead>", two_rows):
        for second in (f"<thead>{two_rows}</thead>", two_rows):
            table = _table(
                f"{first}<tr><td>1845</td><td>10</td></tr>",
                f"{second}<tr><td>1846</td><td>20</td></tr>",
            )
            assert len(table.find_all("tr")) == 4


def test_a_different_header_stays_in_front_of_its_rows():
    table = _table(
        f"{HEAD}<tbody><tr><td>1845</td><td>10</td></tr></tbody>",
        "<thead><tr><th>Year</th><th>Women</th></tr></thead>"
        "<tbody><tr><td>1845</td><td>4</td></tr></tbody>",
    )
    assert [" ".join(row.split()) for row in _rows(table)] == [
        "Year Members",
        "1845 10",
        "Year Women",
        "1845 4",
    ]
    assert len(table.find_all("thead")) == 1
    assert table.find("tr", recursive=False) is None


def test_every_row_group_and_the_foot_survive_in_order():
    table = _table(
        f"{HEAD}<tbody><tr><td>1845</td><td>10</td></tr></tbody>"
        "<tfoot><tr><td>Carried forward</td><td>10</td></tr></tfoot>",
        f"{HEAD}<tbody><tr><td>1846</td><td>20</td></tr></tbody>"
        "<tbody><tr><td>1847</td><td>7777</td></tr></tbody>"
        "<tfoot><tr><td>Total</td><td>123456</td></tr></tfoot>",
    )
    assert [row.split()[0] for row in _rows(table)] == [
        "Year",
        "1845",
        "Carried",
        "1846",
        "1847",
        "Total",
    ]
    assert [child.name for child in table.find_all(True, recursive=False)] == [
        "thead",
        "tbody",
        "tbody",
        "tbody",
        "tbody",
        "tfoot",
    ]


def test_loose_rows_and_row_groups_are_not_mixed():
    table = _table(
        "<tr><td>1845</td></tr>",
        "<tbody><tr><td>1846</td></tr></tbody><tbody><tr><td>1847</td></tr></tbody>",
    )
    assert _texts(table.find_all("tr")) == ["1845", "1846", "1847"]
    assert table.find("tr", recursive=False) is None


@pytest.mark.parametrize(
    ("caption", "kept"),
    [
        ("Table 3. Members by year", False),
        ("Table 3 (continued)", False),
        ("Table 3. Members by year, cont.", False),
        ("(continued)", False),
        ("Table 3 (women)", True),
        ("Table 4. Guests", True),
    ],
)
def test_a_caption_is_dropped_only_when_it_repeats_the_first(caption, kept):
    table = _table(
        f"<caption>Table 3. Members by year</caption>{HEAD}"
        "<tbody><tr><td>1845</td><td>10</td></tr></tbody>",
        f"<caption>{caption}</caption>{HEAD}"
        "<tbody><tr><td>1846</td><td>20</td></tr></tbody>",
    )
    assert len(table.find_all("caption")) == 1
    rows = _texts(table.find_all("tr"))
    assert (caption in rows) is kept
    if kept:
        (cell,) = [cell for cell in table.find_all("th") if caption in cell.get_text()]
        assert cell["colspan"] == "2"


def test_a_table_without_rows_takes_over_the_header_of_the_next_page():
    table = _table(
        "<caption>Members</caption>", f"{HEAD}<tr><td>1846</td><td>2</td></tr>"
    )
    assert [" ".join(row.split()) for row in _rows(table)] == ["Year Members", "1846 2"]
    assert table.find("thead") is not None


@pytest.mark.parametrize("empty", ["<thead></thead>", "<tbody></tbody>"])
def test_an_empty_row_group_does_not_stand_beside_the_new_header(empty):
    table = _table(
        f"<caption>Members</caption>{empty}", f"{HEAD}<tr><td>1846</td><td>2</td></tr>"
    )
    groups = [child.name for child in table.find_all(True, recursive=False)]
    assert groups == ["caption", "thead", "tbody"]
    assert len(table.find_all("tr")) == 2


def test_a_split_row_is_joined_past_an_empty_row_group():
    table = _table(
        '<tbody><tr class="continues"><td class="continues">A long</td></tr></tbody>'
        "<tbody></tbody>",
        '<tbody><tr class="continued"><td class="continued">entry</td></tr></tbody>',
    )
    assert _texts(table.find_all("tr")) == ["A long entry"]


def test_pages_keep_their_order_when_one_holds_only_a_foot():
    def page(classes, rows):
        return (
            f'<main_content><table class="{classes}">'
            "<thead><tr><th>Year</th></tr></thead>"
            f"{rows}</table></main_content><footnotes></footnotes>"
        )

    html = concatenate_html_pages(
        [
            page(
                "continues",
                '<tbody><tr class="continues">'
                '<td class="continues">A long</td></tr></tbody>',
            ),
            page("continued continues", "<tfoot><tr><td>Sum</td></tr></tfoot>"),
            page(
                "continued",
                '<tbody><tr class="continued">'
                '<td class="continued">entry</td></tr></tbody>',
            ),
        ]
    )
    soup = BeautifulSoup(html, "html.parser")
    pages = [mark.get("title") for mark in soup.find_all("span", class_="pagebreak")]
    assert pages == ["1", "2", "3"]
    assert " ".join(soup.get_text(" ").split()).count("entry") == 1


def test_a_split_row_is_joined_even_when_the_header_changes():
    table = _table(
        "<thead><tr><th>Year</th></tr></thead>"
        '<tbody><tr class="continues"><td class="continues">A long</td></tr></tbody>',
        "<thead><tr><th>Year, continued</th></tr></thead>"
        '<tbody><tr class="continued"><td class="continued">entry</td></tr>'
        "<tr><td>Next</td></tr></tbody>",
    )
    assert "A long entry" in _texts(table.find_all("tr"))
    assert len(table.find_all("tr")) == 4


@pytest.mark.parametrize("joined", [True, False])
def test_the_page_begins_before_the_first_text_of_the_page(joined):
    row = (
        '<td class="continued">entry</td>' if joined else "<td>entry</td><td>more</td>"
    )
    table = _table(
        "<thead><tr><th>Year</th></tr></thead>"
        '<tbody><tr class="continues"><td class="continues">A long</td></tr></tbody>',
        "<thead><tr><th>Other</th></tr></thead>"
        f'<tbody><tr class="continued">{row}</tr></tbody>',
    )
    (marker,) = table.find_all("span", class_="pagebreak")
    marker.replace_with("|")
    text = " ".join(table.get_text(" ").split())
    assert text == (
        "Year A long | entry Other" if joined else "Year A long | Other entry more"
    )


@pytest.mark.parametrize(
    ("first", "second", "tag"),
    [
        (
            "<figure><img src='a.png' alt=''/><figcaption>a) Front view</figcaption></figure>",
            "<figure><img src='b.png' alt=''/><figcaption>b) Side view</figcaption></figure>",
            "figure",
        ),
        ("<pre>a = 1</pre>", "<pre>c = 3</pre>", "pre"),
        ("<aside>A remark</aside>", "<aside>another remark</aside>", "aside"),
        ("<div>One box</div>", "<div>another box</div>", "div"),
        ("<dl><dt>A</dt><dd>one</dd></dl>", "<dl><dt>b</dt><dd>two</dd></dl>", "dl"),
    ],
)
def test_only_paragraphs_are_joined_without_a_mark(first, second, tag):
    assert len(_assemble(first, second).find_all(tag)) == 2


def test_an_unmarked_paragraph_still_continues():
    soup = _assemble("<p>The letter was read</p>", "<p>aloud in the hall.</p>")
    assert _texts(soup.find_all("p")) == ["The letter was read aloud in the hall."]


@pytest.mark.parametrize("marked", [False, True])
def test_two_different_notes_are_never_joined(marked):
    left, right = (" continues", " continued") if marked else ("", "")
    section = _notes(
        f'<div class="footnote{left}" id="n1" data-footnote-label="1">See Smith, p. 4</div>',
        f'<div class="footnote{right}" id="n2" data-footnote-label="2">ibid., p. 9.</div>',
    )
    assert _texts(section.find_all("li")) == ["1 See Smith, p. 4", "2 ibid., p. 9."]


def test_a_marked_note_with_the_same_label_still_continues():
    section = _notes(
        '<div class="footnote continues" id="n1" data-footnote-label="1">See Smith,</div>',
        '<div class="footnote continued" id="n1b" data-footnote-label="1">p. 4.</div>',
    )
    assert _texts(section.find_all("li")) == ["1 See Smith, p. 4."]


def test_text_among_the_notes_is_kept_between_the_lists():
    section = _notes(
        "<h3>Chapter 1</h3>"
        '<div class="footnote" id="a1" data-footnote-label="1">First.</div>'
        "Loose words <em>here</em>"
        "<div><h3>Chapter 2</h3>"
        '<div class="footnote" id="b1" data-footnote-label="1">Second.</div></div>'
        "<p>2. See Smith.</p>"
    )
    children = section.find_all(True, recursive=False)
    assert [child.name for child in children] == ["h3", "ol", "p", "h3", "ol", "p"]
    assert [child.get_text(" ", strip=True) for child in children] == [
        "Chapter 1",
        "1 First.",
        "Loose words here",
        "Chapter 2",
        "1 Second.",
        "2. See Smith.",
    ]
    for notes in section.find_all("ol"):
        assert notes["class"] == ["endnotes-list"]


def test_a_heading_repeated_on_every_page_of_notes_is_kept_once():
    section = _notes(
        '<h2>Notes</h2><div class="footnote" id="a" data-footnote-label="1">First.</div>',
        '<h2>Notes</h2><div class="footnote" id="b" data-footnote-label="2">Second.</div>',
    )
    assert len(section.find_all("h2")) == 1
    assert len(section.find_all("ol")) == 1


def test_the_rest_of_a_note_written_as_a_paragraph_joins_the_note():
    section = _notes(
        '<div class="footnote" id="a" data-footnote-label="1">A long note that</div>',
        '<p class="continued">ends here.</p>'
        '<div class="footnote" id="b" data-footnote-label="2">Second.</div>',
    )
    assert _texts(section.find_all("li")) == [
        "1 A long note that ends here.",
        "2 Second.",
    ]


@pytest.mark.parametrize(
    "options",
    [{"boundary_flags": {0: {"footnotes": "separate"}}}, {"page_numbers": [1, 3]}],
)
def test_the_rest_of_a_note_joins_only_across_an_open_boundary(options):
    section = _notes(
        '<div class="footnote continues" id="a" data-footnote-label="1">A note.</div>',
        '<p class="continued">Something else.</p>',
        **options,
    )
    assert _texts(section.find_all("li")) == ["1 A note."]
    assert _texts(section.find_all("p")) == ["Something else."]


def test_a_requested_merge_joins_the_rest_of_a_note():
    section = _notes(
        '<div class="footnote" id="a" data-footnote-label="1">A long note that</div>',
        "<p>ends here.</p>",
        boundary_flags={0: {"footnotes": "merge"}},
    )
    assert _texts(section.find_all("li")) == ["1 A long note that ends here."]


def test_the_same_heading_opens_the_notes_of_the_next_chapter():
    def notes(scope, *labels):
        return f'<section data-footnote-scope="{scope}"><h2>Notes</h2>' + "".join(
            f'<div class="footnote" id="{scope}-{label}" '
            f'data-footnote-label="{label}">Note.</div>'
            for label in labels
        )

    section = _notes(
        f"{notes('ch1', 1)}</section>{notes('ch2', 1)}</section>",
        f"{notes('ch2', 2)}</section>",
    )
    children = section.find_all(True, recursive=False)
    assert [child.name for child in children] == ["h2", "ol", "h2", "ol"]
    assert [len(notes.find_all("li")) for notes in section.find_all("ol")] == [1, 2]


def test_content_outside_the_page_roots_is_kept():
    page = normalize_extracted_page_html(
        "Here is the page:<main_content><p>First column.</p></main_content>"
        "<p>Second column.</p><footnotes><div class='footnote' id='a'>1 Note.</div>"
        "</footnotes><figure><img src='a.png' alt='A map'/></figure>"
        "<div class='footnote' id='b'>2 Late note.</div>"
    )
    soup = BeautifulSoup(page, "html.parser")
    main, footnotes = soup.find_all(True, recursive=False)
    assert [child.name for child in main.find_all(True, recursive=False)] == [
        "p",
        "p",
        "figure",
    ]
    assert [note["id"] for note in footnotes.find_all(class_="footnote")] == ["a", "b"]
    assert "Here is the page" not in page


def test_notes_inside_the_main_root_are_not_repeated():
    page = normalize_extracted_page_html(
        "<main_content><p>Text.</p><footnotes><p class='footnote'>1 Note.</p>"
        "</footnotes></main_content><footnotes></footnotes>"
    )
    assert page.count("1 Note.") == 1
    assert page.index("<footnotes>") < page.index("1 Note.")


@pytest.mark.parametrize(
    ("note_id", "label"),
    [
        ("fn1", ""),
        ("foot1", ""),
        ("f1", "1"),
        ("f12a", "12a"),
        ("fiv", "iv"),
        ("fIV", "IV"),
        ("fCD", "CD"),
        ("fmid", ""),
        ("f*", "*"),
        ("f注1", "注1"),
        ("f注-1", ""),
        ("f注\uff1a1", ""),
        ("f※1", "※1"),
    ],
)
def test_a_note_label_is_read_only_from_a_plain_id(note_id, label):
    section = _notes(f'<div class="footnote" id="{note_id}">Smith 1990.</div>')
    assert _texts(section.find_all("li")) == [f"{label} Smith 1990.".strip()]


@pytest.mark.parametrize("name", ["f注-1", "f注\uff1a1"])
def test_a_described_target_is_found_on_another_page(name):
    page = concatenate_html_pages(
        [
            '<main_content><p>A<span class="footnote_marker">'
            f'<a href="#{name}">1</a></span>'
            ".</p></main_content><footnotes></footnotes>",
            "<main_content><p>B.</p></main_content><footnotes>"
            f'<div class="footnote" id="{name}">1 Note.</div></footnotes>',
        ]
    )
    soup = BeautifulSoup(page, "html.parser")
    assert soup.find("sup", class_="footnote-unresolved") is None
    target = soup.select_one("sup a")["href"][1:]
    assert soup.find(id=target).get_text().strip().startswith("1 Note.")
