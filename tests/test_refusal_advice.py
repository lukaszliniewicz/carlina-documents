"""A refusal names its cause and what helps, and never repeats the book."""

from __future__ import annotations

import importlib
import re
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import ValidationError

from carlina.core import export_problems
from carlina.core.export_problems import ExportContentError

_HOST = "iarf" + "_assistant"
_DOCUMENTS = f"{_HOST}.addons.doc_processor"
_TRANSLATOR = f"{_HOST}.addons.translator"
_gateway: Any = importlib.import_module(f"{_HOST}.core.mcp_gateway")
_input = importlib.import_module(f"{_DOCUMENTS}.issue_report_input")
_issues = importlib.import_module(f"{_DOCUMENTS}.extraction_issues")
_jobs: Any = importlib.import_module(f"{_HOST}.core.mcp_jobs")
_messages = importlib.import_module(f"{_TRANSLATOR}.failure_messages")
_problems = importlib.import_module(f"{_DOCUMENTS}.page_problems")
_refusals = importlib.import_module(f"{_TRANSLATOR}.refusals")
_preflight = importlib.import_module(f"{_DOCUMENTS}.passive_preflight")
_runtime = importlib.import_module(f"{_HOST}.core.mcp_tool_runtime")
_ROOT = Path(__file__).parents[1]


# Exports.


def test_a_busy_queue_does_not_hide_why_an_export_failed():
    worker = importlib.import_module(f"{_DOCUMENTS}.worker")

    def export(*_args: object) -> None:
        raise ExportContentError("id-duplicate", "Two elements have one id.")

    def busy(*_args: object) -> None:
        raise sqlite3.OperationalError("database is locked")

    run = vars(worker)["_names_its_problem"](export)
    with pytest.raises(ExportContentError, match="one id"):
        run({}, SimpleNamespace(set_status=busy), "job")


def test_every_reason_of_a_failed_export_has_a_sentence():
    packages = (_ROOT / _HOST / "addons").rglob("*.py")
    codes = {
        code
        for path in packages
        for code in re.findall(
            r'ExportContentError\(\s*"([a-z-]+)"', path.read_text(encoding="utf-8")
        )
    }
    assert len(codes) > 10
    unknown = [code for code in codes if export_problems.known_problem(code) is None]
    assert unknown == []


def test_every_reason_fits_into_an_operation_of_the_translator():
    advice = vars(export_problems)["_ADVICE"]
    same = vars(export_problems)["_SAME_AS"]
    assert set(same.values()) <= set(advice)
    for code in [*advice, *same]:
        error = ExportContentError(code, "private words", target="x" * 128)
        message, stable = _messages.operation_failure(error)
        assert 0 < len(message) <= _messages.MAX_MESSAGE
        assert "private" not in message
        assert re.fullmatch(r"[a-z0-9_]{1,64}", stable)
    for message in vars(_messages)["_MESSAGES"].values():
        assert len(message) <= _messages.MAX_MESSAGE


def test_an_element_is_named_only_if_its_id_is_plain():
    plain = export_problems.known_problem("id-duplicate", "chapter-3")
    assert plain is not None
    assert plain.text.endswith("Element: chapter-3.")
    words = export_problems.known_problem("id-duplicate", "A private title")
    assert words is not None
    assert "private" not in words.text


# Pages of an extraction.


def _checked(body: str, *, notes: str = "") -> tuple[str, dict[str, str]]:
    html = f"<main_content>{body}</main_content><footnotes>{notes}</footnotes>"
    result = _preflight.validate_page_declaration(
        html, declared_blank=False, strict_note_input=True, strict_vocabulary=True
    )
    assert result.valid is False
    return _problems.page_problem(result.diagnostics)


@pytest.mark.parametrize(
    ("body", "code", "detail", "words"),
    [
        ("<ol><p>x</p></ol>", "page-semantic-contract", "list_invalid_child", "li"),
        (
            "<ol start='a'><li>x</li></ol>",
            "page-semantic-contract",
            "list_invalid_start",
            "whole number",
        ),
        (
            "<figure class='mermaid-diagram-v1' id='d'><p>x</p></figure>",
            "page-semantic-contract",
            "diagram-figure-structure",
            "diagram",
        ),
        (
            "<p>The safety filter for chlorine.</p>",
            "page-semantic-contract",
            None,
            "phrase",
        ),
        ("<section><svg></svg></section>", "unsupported-element", None, "vocabulary"),
        ("Loose words", "unstructured-text", None, "such as p"),
    ],
)
def test_a_refused_page_says_which_rule_and_what_helps(body, code, detail, words):
    field, problem = _checked(body)
    assert field == "html"
    assert problem["code"] == code
    assert problem.get("detail") == detail
    assert words in problem["hint"]


def test_a_note_in_the_wrong_shape_gets_the_rule():
    _, problem = _checked("<p>A<a class='footnote-ref' href='#f1'>1</a></p>")
    assert problem["code"] == "footnote-input-shape"
    assert "span.footnote_marker" in problem["hint"]


def test_the_advice_passes_the_check_of_the_work_answer():
    hints = [*vars(_problems)["_BY_CODE"].values()]
    hints += [row[3] for row in vars(_problems)["_BY_PREFIX"]]
    bound = vars(_jobs)["_bound_validation_errors"]
    for hint in hints:
        raw = {"path": "/content/pages/0/html", "code": "c", "hint": hint}
        ((kept),) = bound([{**raw, "detail": "list_invalid_child", "element": "rb"}])
        assert kept["hint"] == hint
        assert (kept["detail"], kept["element"]) == ("list_invalid_child", "rb")
    ((kept),) = bound([{"path": "/", "code": "c", "hint": "two\nlines", "detail": "A"}])
    assert not {"hint", "detail"} & set(kept)


# Answers to a packet.


def _refused_answer(content: object) -> Any:
    with pytest.raises(_jobs.McpWorkError) as refused:
        _jobs.validate_response({"content": content}, {"messages": []})
    return refused.value


def test_an_empty_answer_and_one_that_is_too_long_are_told_apart():
    empty = _refused_answer("  ")
    assert "empty" in empty.detail
    limit = _jobs.MAX_CONTENT_BYTES
    long = _refused_answer("\u0142" * (limit // 2 + 1))
    assert f"{limit + 2:,}" in long.detail
    assert f"{limit:,}" in long.detail
    assert empty.code == long.code == "invalid_response"
    assert "invalid type" in _refused_answer(7).detail


# Issue reports.

_REPORT = {
    "key": "name-1",
    "kind": "name_check",
    "excerpt": "Ruskin\r\nsecond line",
    "reason": "Two spellings",
    "suggested_readings": ["Ruskin"],
    "references": [{"url": "https://example.org/a", "title": "", "note": ""}],
}
_REFERENCE = {"url": "https://example.org/a", "title": "", "note": ""}


@pytest.mark.parametrize(
    ("change", "field"),
    [
        ({}, None),
        ({"reason": "r" * 2000, "excerpt": ""}, None),
        ({"excerpt": "\r\n" * 2000}, None),
        ({"key": "1st"}, "key"),
        ({"key": "a\n"}, "key"),
        ({"kind": "guess"}, "kind"),
        ({"reason": " "}, "reason"),
        ({"excerpt": "x" * 2001}, "excerpt"),
        ({"excerpt": "tab\there"}, "excerpt"),
        ({"suggested_readings": ["a"] * 6}, "suggested_readings"),
        ({"suggested_readings": "Ruskin"}, "suggested_readings"),
        ({"references": [{"url": "https://example.org"}]}, "title"),
        ({"references": [{**_REFERENCE, "url": "example.org"}]}, "url"),
        ({"references": [{**_REFERENCE, "url": "http://a:99999/"}]}, "url"),
        ({"confidence": 1}, "confidence"),
    ],
)
def test_the_tool_takes_the_same_reports_as_the_ledger_and_names_the_field(
    change, field
):
    report = {**_REPORT, **change}
    if field is None:
        taken = _input.IssueReport.model_validate(report).model_dump()
        assert _issues.validate_issue_reports([taken]) == (
            _issues.validate_issue_reports([report])
        )
        return
    with pytest.raises(ValidationError) as refused:
        _input.IssueReport.model_validate(report)
    assert any(field in error["loc"] for error in refused.value.errors())
    with pytest.raises(_issues.IssueReportValidationError):
        _issues.validate_issue_reports([report])


# The Translator.


def _told(error: Exception) -> Any:
    runtime = _runtime.McpToolRuntime(
        app=SimpleNamespace(),
        authorize=SimpleNamespace(),
        in_app=SimpleNamespace(),
        failure=lambda found: found,
    )
    return _refusals.with_advice(runtime).failure(error)


class _CodedError(Exception):
    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(code)
        self.code = code
        self.detail = detail


def test_a_code_without_a_detail_gets_the_advice_for_it():
    told = _told(_CodedError("review-cursor-mismatch"))
    assert told.code == "review-cursor-mismatch"
    assert "order_start" in told.detail
    assert "current version" in _told(_CodedError("note-version-conflict")).detail
    assert "new key" in _told(_CodedError("dossier-idempotency-conflict")).detail
    own = _CodedError("review-cursor-mismatch", "Its own detail.")
    assert _told(own) is own
    unknown = _CodedError("something-else")
    assert _told(unknown) is unknown


def test_a_batch_lists_its_entries_by_cause():
    failures = _refusals.EntryFailures()
    assert not failures
    failures.add("glossary-concept-exists", 1, "concept_id a, revision 3")
    failures.add("glossary-quote-not-found", 4)
    failures.add("glossary-concept-exists", 6)
    assert failures.code == "glossary-concept-exists"
    assert failures.detail.startswith(
        "Nothing was saved. Entries 2 (concept_id a, revision 3), 7: Another"
    )
    assert "Entry 5: glossary-quote-not-found. The quote" in failures.detail


def test_a_full_batch_names_every_entry_within_the_limit_of_an_answer():
    failures = _refusals.EntryFailures()
    for index in range(100):
        if index % 2:
            failures.add("review-coverage-target-version", index, "version 1234")
        else:
            failures.add("review-coverage-target-missing", index)
    told = str(_gateway._tool_failure(_CodedError(failures.code, failures.detail)))
    named = re.findall(r"(?:Entries|,) (\d+)", told)
    assert sorted(map(int, named)) == list(range(1, 101))
    assert "100 (version 1234): review-coverage-target-version. The" in told
    assert told.endswith(_refusals.advice("review-coverage-target-version"))
