"""Ids and links that only break when pages are joined are repaired, not refused."""

from __future__ import annotations

import json

import pytest
from bs4 import BeautifulSoup
from test_doc_processor_epub_packager import diagnose_semantic_export
from test_doc_processor_issue_ledger import validate_issue_reports
from test_doc_processor_page_joins import concatenate_html_pages
from test_doc_processor_resume_integration import worker
from test_semantic_image_descriptions import (
    _crop,
    _diagram,
    diagnose_image_descriptions,
    diagnose_mermaid_diagrams,
)

from carlina.core.semantic_diagrams import MAX_DIAGRAMS

MAX_ISSUES_PER_PAGE = 20
MAX_ISSUE_BYTES_PER_PAGE = 64 * 1024
MAX_ISSUES_PER_DOCUMENT = 10_000


def _book(*pages, notes=()):
    notes = [*notes, *[""] * (len(pages) - len(notes))]
    return concatenate_html_pages(
        [
            f"<main_content>{body}</main_content><footnotes>{note}</footnotes>"
            for body, note in zip(pages, notes, strict=True)
        ]
    )


def _complete(html):
    return worker.canonicalize_complete_document(html, user_id=1, source_file_path=None)


def _repair(html):
    plain = worker.canonicalize_document_html(html, user_id=1)
    result, repairs = _complete(html)
    assert result.errors == ()
    soup = BeautifulSoup(result.html, "html.parser")
    assert diagnose_semantic_export(soup) == []
    assert soup.get_text() == BeautifulSoup(plain.html, "html.parser").get_text()
    return soup, [(repair.code, repair.page) for repair in repairs]


def test_a_sound_document_keeps_every_byte():
    html = _book('<p id="a">One</p>', '<p><a href="#a">back</a></p>')
    plain = worker.canonicalize_document_html(html, user_id=1)
    assert _complete(html) == (plain, ())


def test_references_follow_the_repeated_id_of_their_own_page():
    soup, repairs = _repair(
        _book(
            '<p id="a">One</p><p><a href="#a">first</a></p>',
            '<p><a href="#a">between</a></p>',
            '<p id="a">Three</p><p><a href="#a">second</a></p>',
        )
    )
    assert repairs == [("repeated_id_renamed", 3)]
    targets = {link.get_text(): link["href"] for link in soup.find_all("a")}
    assert targets == {"first": "#a", "between": "#a", "second": "#a-p3"}


def test_table_cells_keep_the_headers_of_their_own_table():
    table = (
        '<table><tr><th id="year">{0}</th></tr>'
        '<tr><td headers="year">{0}</td></tr></table>'
    )
    soup, repairs = _repair(_book(table.format("A"), table.format("B")))
    assert repairs == [("repeated_id_renamed", 2)]
    for header, cell in zip(soup.find_all("th"), soup.find_all("td"), strict=True):
        assert header.get_text() == cell.get_text()
        assert cell.get_attribute_list("headers") == [header["id"]]


def test_described_pictures_and_diagrams_stay_valid_under_a_new_id():
    page = _crop() + _diagram()
    soup, repairs = _repair(_book(page, page, page))
    assert {code for code, _ in repairs} == {"repeated_id_renamed"}
    assert diagnose_image_descriptions(soup) == ()
    assert diagnose_mermaid_diagrams(soup) == ()
    assert len(soup.select("figure.mermaid-diagram-v1")) == 3
    links = soup.select("p.image-description-link > a")
    assert [link["href"] for link in links] == [
        "#crop-description",
        "#crop-description-p2",
        "#crop-description-p3",
    ]


def test_a_dead_link_becomes_text_and_keeps_its_own_anchor():
    soup, repairs = _repair(
        _book(
            '<p>See <a href="#chapter-9">chapter <i>9</i></a>.</p>'
            '<p><a id="here" href="#nowhere">There</a> and <a href="#here">here</a></p>'
        )
    )
    assert repairs == [("dead_link_removed", 1), ("dead_link_removed", 1)]
    assert "See chapter <i>9</i>." in str(soup)
    assert '<span id="here">There</span>' in str(soup)
    assert soup.find("a", href="#here") is not None


def test_an_old_style_anchor_is_a_target():
    soup, repairs = _repair(
        '<p><a name="k">K</a></p><p><a href="#k">to K</a> <a href="#x">x</a></p>'
    )
    assert repairs == [("dead_link_removed", None)]
    assert soup.find(id="k").get_text() == "K"
    assert soup.find("a", href="#k") is not None


def test_a_link_in_a_note_is_reported_with_the_page_of_the_note():
    html = _book(
        "<p>One<sup>1</sup>.</p>",
        "<p>Two.</p>",
        notes=['<div class="footnote"><sup>1</sup> See <a href="#gone">it</a>.</div>'],
    )
    soup, repairs = _repair(html)
    assert repairs == [("dead_link_removed", 1)]
    assert soup.find(role="doc-noteref") is not None


def test_a_reference_to_ordinary_text_is_no_longer_a_note_reference():
    soup, repairs = _repair(
        _book('<p>One<a role="doc-noteref" href="#p2">*</a></p>', '<p id="p2">Two.</p>')
    )
    assert repairs == [("note_reference_released", 1)]
    assert str(soup.find("a")) == '<a href="#p2">*</a>'


def test_only_the_diagrams_beyond_the_limit_are_released():
    page = _diagram(descriptions=False)
    soup, repairs = _repair(_book(*[page] * (MAX_DIAGRAMS + 2)))
    assert [page for code, page in repairs if code == "diagram_released"] == [
        MAX_DIAGRAMS + 1,
        MAX_DIAGRAMS + 2,
    ]
    assert len(soup.select("figure.mermaid-diagram-v1")) == MAX_DIAGRAMS
    assert len(soup.find_all("figure")) == MAX_DIAGRAMS + 2


def test_a_long_id_stays_within_the_allowed_length():
    name = "x" * 128
    soup, _ = _repair(_book(f'<p id="{name}">1</p>', f'<p id="{name}">2</p>'))
    first, second = soup.find_all("p")
    assert first["id"] == name
    assert second["id"] == "x" * 125 + "-p2"


def test_repairs_are_kept_with_their_page_as_document_diagnostics():
    html = _book("<p>One</p>", '<p><a href="#gone">link</a></p>')
    result, _ = _complete(html)
    assert result.errors == ()
    assert result.diagnostics[0] == {
        "level": "warning",
        "code": "dead_link_removed",
        "page": "2",
    }


@pytest.mark.parametrize("reported", [0, MAX_ISSUES_PER_PAGE])
def test_issues_list_what_a_reader_would_notice(reported):
    repairs = [
        worker.ReferenceRepair("repeated_id_renamed", 1),
        worker.ReferenceRepair("dead_link_removed", 2, "chapter 9"),
        worker.ReferenceRepair("dead_link_removed", None, "no page"),
    ]
    pages = worker.with_repair_issues(
        [{"page_number": 2, "issues": [{"key": "own"}] * reported}], repairs
    )
    assert [page["page_number"] for page in pages] == [None, 2]
    assert [issue["excerpt"] for issue in pages[0]["issues"]] == ["no page"]
    added = pages[1]["issues"][reported:]
    assert [issue["excerpt"] for issue in added] == ([] if reported else ["chapter 9"])


def _report(key, size=10):
    return {
        "key": key,
        "kind": "other",
        "excerpt": "x" * min(size, 2_000),
        "reason": "y" * min(size, 2_000),
        "suggested_readings": ["z" * 500] * (5 if size > 2_000 else 0),
        "references": [],
    }


def test_a_repair_never_makes_accepted_issues_invalid():
    repairs = [
        worker.ReferenceRepair("dead_link_removed", 1, "chapter 9"),
        worker.ReferenceRepair("dead_link_removed", 2, "chapter 9"),
    ]
    taken = [_report("assembly-1"), _report("assembly-1x")]
    full = [_report(f"own-{number}", 9_000) for number in range(9)]
    full.append(_report("last", 2_000))
    size = len(json.dumps(full, sort_keys=True, separators=(",", ":")))
    readings, rest = divmod(MAX_ISSUE_BYTES_PER_PAGE - 50 - size, 503)
    full[-1]["suggested_readings"] = ["z" * 500] * readings + ["z" * rest]
    validate_issue_reports(full)
    first, second = worker.with_repair_issues(
        [{"page_number": 1, "issues": taken}, {"page_number": 2, "issues": full}],
        repairs,
    )
    assert first["issues"][:2] == taken
    assert first["issues"][2]["excerpt"] == "chapter 9"
    assert len(validate_issue_reports(first["issues"])) == 3
    assert second["issues"] == full


def test_repairs_stop_at_the_issue_limit_of_the_document():
    pages = [
        {"page_number": page, "issues": [_report(f"own-{n}") for n in range(19)]}
        for page in range(1, 527)
    ]
    repairs = [
        worker.ReferenceRepair("dead_link_removed", page, "x") for page in range(1, 527)
    ]
    issues = worker.with_repair_issues(pages, repairs)
    assert sum(len(page["issues"]) for page in issues) == MAX_ISSUES_PER_DOCUMENT


def test_a_link_follows_a_label_that_only_one_of_two_diagrams_has():
    left = _diagram(figure_id="d")
    right = left.replace("{{unused}}", "{{right}}").replace("d--unused", "d--right")
    assert 'id="d--right"' in right
    soup, repairs = _repair(
        _book(left, f'{right}<p><a href="#d--right">see the right</a></p>')
    )
    assert ("repeated_id_renamed", 2) in repairs
    (link,) = [tag for tag in soup.find_all("a") if tag.get_text() == "see the right"]
    assert soup.find(id=link["href"][1:]).find_parent("figure")["id"] == "d-p2"
