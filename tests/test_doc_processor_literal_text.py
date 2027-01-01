"""Printed ``<`` and ``&`` stay text, and lost text is noticed at the end."""

from __future__ import annotations

from importlib import import_module

import pytest
from bs4 import BeautifulSoup
from test_doc_processor_page_joins import _page
from test_doc_processor_ruby import _response, _vocabulary_request

_ADDON = "iarf" + "_assistant.addons.doc_processor."
_literal = import_module(_ADDON + "parsers.literal_text")
_pages = import_module(_ADDON + "parsers.pdf_utils")
_policy = import_module(_ADDON + "parsers.semantic_validation")
_preflight = import_module(_ADDON + "passive_preflight")
_report = import_module(_ADDON + "parsers.assembly_report")
_repair = import_module(_ADDON + "reference_repair")
_recovery = import_module(_ADDON + "execution_recovery")
_prompting = import_module(_ADDON + "prompting")


def _read(main: str, **options: bool) -> BeautifulSoup:
    html = _pages.normalize_extracted_page_html(_page(main), **options)
    return BeautifulSoup(html, "html.parser")


@pytest.mark.parametrize(
    "printed",
    [
        r"Assume \(a<b \le c\) and continue. More follows.",
        "if (i<s && j>0) run(); while (count<max && ok) x<<y;",
        "List<String> names; #include <stdio.h>",
        "Press <Ctrl>+<C> or write to <me@example.org>.",
        'Here a<b ="an open quotation mark',
        "<?php echo 1 ?> and a<!b and </3",
        "R&D, ?a=1&section=2 and 1 < 2",
    ],
)
def test_printed_angles_hide_no_text(printed):
    assert _read(f"<p>{printed}</p>").p.get_text() == printed


def test_real_markup_is_left_alone():
    html = _page(
        '<!-- note --><p class="continued">A <a href="x" title="He said "hi"">link</a>'
        "<br/><img src='a.png' alt=''/></p><ol reversed><li value=\"3\">c</ol>"
        "<table border><tr><td nowrap>x</td></tr></table>"
    )
    assert _literal.escape_printed_angles(html) == html


@pytest.mark.parametrize(
    ("answer", "text"),
    [
        ("<p>A &amp;ndash; B &amp;#167;</p>", "A \u2013 B \u00a7"),
        ("<p>?a=1&amp;section=2&amp;copy=3</p>", "?a=1&section=2&copy=3"),
        ("<p>AT&amp;T; x</p>", "AT&T; x"),
        ("<pre><code>s = '&amp;nbsp;'</code></pre>", "s = '&nbsp;'"),
    ],
)
def test_only_whole_references_outside_code_are_decoded_twice(answer, text):
    assert _read(answer).main_content.get_text().strip() == text


def test_a_comment_stays_a_comment():
    assert _read("<p>Text<!-- a &amp;amp; b --></p>").p.get_text() == "Text"


def test_a_retained_run_reads_its_pages_as_before():
    formula = r"<p>Assume \(a<b \le c\) and continue.</p>"
    assert _read(formula, literal_text=False).p.get_text() == r"Assume \(a"
    settings = {"mcp_execution_mode": "passive"}
    assert not _policy.literal_text_enabled(settings)
    assert _prompting.extraction_contract_instruction(settings) == ""
    settings[_policy.LITERAL_TEXT_POLICY_SETTING] = _policy.LITERAL_TEXT_POLICY_VERSION
    assert _policy.literal_text_enabled(settings)
    assert "literal-text-v1" in _prompting.extraction_contract_instruction(settings)
    assert _recovery.settings_fingerprint(settings) != _recovery.settings_fingerprint(
        {"mcp_execution_mode": "passive"}
    )


def test_a_submission_is_read_as_the_packet_says():
    request = _vocabulary_request(strict=True)
    answer = _response(_page("<p>List<String> names</p>"))
    (error,) = _preflight.preflight_completion(request, answer)["validation_errors"]
    assert error["element"] == "string"
    request["dispatch"]["literal_text"] = _policy.LITERAL_TEXT_POLICY_VERSION
    assert _preflight.preflight_completion(request, answer)["validation_errors"] == []


def _check(pages: list[str], spoil: tuple[str, str] = ("", "")) -> dict:
    report = _report.AssemblyReport()
    html = _pages.concatenate_html_pages(pages, assembly_report=report)
    assert spoil[0] in html
    return _report.finish_assembly_report(
        report.to_inputs(), html.replace(*spoil) if spoil[0] else html
    )


def _table(*rows: str) -> str:
    cells = "".join(f"<tr><td>{row}</td></tr>" for row in rows)
    return f"<thead><tr><th>Year 1</th></tr></thead><tbody>{cells}</tbody></table>"


TABLES = [
    _page("<p>Before 1</p><table><caption>Sales 7</caption>" + _table("10", "20")),
    _page(
        '<table class="continued"><caption>Sales 7</caption>'
        + _table("999", "40")
        + "<p>After 2</p>"
    ),
]


def test_a_repeated_header_and_caption_are_not_reported_lost():
    assert _check(TABLES)["status"] == "consistent"


def _contents(entry: str) -> str:
    return (
        '<nav class="source-toc continued"><h2 class="source-toc-title">Contents</h2>'
        f'<div class="toc-entry"><span class="toc-entry-title">{entry}</span></div></nav>'
    )


def test_omitted_contents_are_not_compared():
    pages = [
        _page(_contents("One")),
        _page(_contents("Two") + "<p>Contents</p>"),
    ]
    assert _check(pages)["status"] == "consistent"
    lost = _check(pages, ("<p>Contents</p>", ""))
    assert lost["characters"]["missing"] == len("Contents")


def test_a_note_that_goes_on_inside_a_section_is_one_note():
    def section(text: str) -> str:
        return (
            '<section class="continued"><div class="footnote continued">'
            f"{text}</div></section>"
        )

    pages = [_page(section("1 The first half")), _page(section("and the second."))]
    assert _check(pages)["lost_elements"] == {}


def test_a_lost_row_of_digits_is_found_on_its_page():
    check = _check(TABLES, ("<tr><td>40</td></tr>", ""))
    assert check["advisories"] == ["rows_or_notes_lost", "text_changed_during_assembly"]
    assert check["lost_elements"] == {"table_row": 1}
    assert check["characters"] == {"missing": 2, "added": 0}
    assert check["pages_with_losses"] == [2]
    projection = _report.assembly_check_projection(check)
    assert projection["pages_with_losses"] == [2]
    (group,) = _repair.with_repair_issues([], _repair.losses(check))[1:]
    assert group["page_number"] == 2
    assert "missing" in group["issues"][0]["reason"]


NOTES = [
    "<main_content><p>One</p></main_content><footnotes>"
    '<div class="footnote" id="n1">First \u2713</div>'
    '<div class="footnote continues" id="n2">Second</div></footnotes>',
    "<main_content><p>Two</p></main_content><footnotes>"
    '<div class="footnote continued" id="n2">half</div>'
    '<div class="footnote" id="n3">Third</div></footnotes>',
]


def test_a_note_across_two_pages_counts_once():
    assert _check(NOTES)["status"] == "consistent"


def test_a_lost_note_is_listed_without_a_page():
    check = _check(NOTES, ("First \u2713", ""))
    assert check["characters"]["missing"] == 6
    assert check["pages_with_losses"] == []
    assert [loss.page for loss in _repair.losses(check)] == [None]
    (group,) = _repair.with_repair_issues([], _repair.losses(check))
    assert group["page_number"] is None


def test_a_loss_in_the_notes_is_listed_beside_one_on_a_page():
    report = _report.AssemblyReport()
    html = _pages.concatenate_html_pages(NOTES, assembly_report=report)
    spoilt = html.replace("Two", "").replace("Third", "")
    check = _report.finish_assembly_report(report.to_inputs(), spoilt)
    assert check["characters"] == {
        "missing": 8,
        "added": 0,
        "missing_from_notes": 5,
    }
    assert [loss.page for loss in _repair.losses(check)] == [2, None]


def test_added_characters_do_not_hide_a_loss_on_their_page():
    pages = [_page("<p>One</p>"), _page("<p>abc</p>"), _page("<p>Two</p>")]
    check = _check(pages, ("abc", "xyz"))
    assert check["characters"] == {"missing": 3, "added": 3}
    assert check["pages_with_losses"] == [2]


def test_every_page_with_a_loss_gets_an_issue():
    pages = [_page(f"<p>\u2713 {number}</p>") for number in range(60)]
    check = _check(pages, ("\u2713", ""))
    assert check["pages_with_losses"] == list(range(1, 61))
    assert len(_repair.losses(check)) == 60
    shown = _report.assembly_check_projection(check)["pages_with_losses"]
    assert shown == list(range(1, 51))


def test_a_row_shared_by_two_pages_names_both_when_text_is_lost():
    def table(first: str, second: str, flow: str) -> str:
        cells = f'<td class="{flow}">{first}</td><td class="{flow}">{second}</td>'
        return f"<table class='{flow}'><tr class='{flow}'>{cells}</tr></table>"

    pages = [
        _page("<p>Start</p>" + table("upper left and", "upper right and", "continues")),
        _page(table("lower left", "lower right", "continued") + "<p>After</p>"),
        _page("<p>Last</p>"),
    ]
    assert _check(pages)["status"] == "consistent"
    check = _check(pages, ("lower right", ""))
    assert check["characters"]["missing"] == 10
    assert check["pages_with_losses"] == [1, 2]
    assert _check(pages, ("Last", ""))["pages_with_losses"] == [3]


def test_headings_repeated_in_the_notes_do_not_hide_a_loss_on_the_page():
    def page(text: str, note: str) -> str:
        return (
            f"<main_content><p>{text}</p></main_content><footnotes><h2>Notes</h2>"
            f'<div class="footnote" id="n{note}">Note {note}</div></footnotes>'
        )

    pages = [page("First", "1"), page("Other", "2")]
    assert _check(pages)["status"] == "consistent"
    assert _check(pages, ("Other", ""))["pages_with_losses"] == [2]


def test_a_note_that_became_loose_text_is_noticed():
    pages = [
        "<main_content><p>One</p></main_content><footnotes>"
        '<div class="continues">Introduction</div></footnotes>',
        "<main_content><p>Two</p></main_content><footnotes>"
        '<div class="footnote continued" id="n1">to the note</div></footnotes>',
    ]
    assert _check(pages)["lost_elements"] == {"note": 1}


def test_a_report_of_an_earlier_version_stays_readable():
    old = {
        "version": 1,
        "status": "advisories",
        "advisories": ["text_changed_during_assembly"],
        "letters": {"missing": 2, "added": 0},
    }
    projection = _report.assembly_check_projection(old)
    assert projection["letters"] == {"missing": 2, "added": 0}
