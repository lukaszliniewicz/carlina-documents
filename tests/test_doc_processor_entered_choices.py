"""Pages, names and defaults are taken as someone entered them, or refused."""

from __future__ import annotations

import io
from importlib import import_module
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from pypdf import PdfWriter
from test_doc_processor_mcp_service import EXECUTOR_PROFILE, Queue, _service
from test_doc_processor_mcp_service import app as fixture_app  # noqa: F401

_ADDON = "iarf" + "_assistant.addons.doc_processor"
_exports = import_module(f"{_ADDON}.mcp_exports")
_intake = import_module(f"{_ADDON}.intake")
_models = import_module(f"{_ADDON}.models")
_pages = import_module(f"{_ADDON}.page_selection")
_parser = import_module(f"{_ADDON}.parsers.pdf_parser")
_routes = import_module(f"{_ADDON}.routes")
_service_module = import_module(f"{_ADDON}.mcp_service")
_settings = import_module(f"{_ADDON}.mcp_settings")
_names = import_module("carlina.core.file_names")
db = import_module("iarf" + "_assistant.extensions").db
Refused = _service_module.DocProcessorMcpServiceError
_EN_DASH = "\u2013"
_JAPANESE = "\u65e5\u672c\u8a9e\u306e\u672c"
_RUSSIAN = "\u0412\u043e\u0439\u043d\u0430 \u0438 \u043c\u0438\u0440"


def _pdf(count=6):
    writer = PdfWriter()
    for _ in range(count):
        writer.add_blank_page(width=72, height=72)
    data = io.BytesIO()
    writer.write(data)
    return data.getvalue()


@pytest.fixture
def library(request, tmp_path):
    """An owner's documents, with a function that imports a PDF."""

    application, upload_root = request.getfixturevalue("fixture_app")
    application.config["DOC_PROCESSOR_MAX_UPLOAD_BYTES"] = 1024 * 1024
    queue = Queue()
    service = _service(application, 1, queue)

    def imported(options=None, name="book.pdf", pages=6):
        path = tmp_path / name
        path.write_bytes(_pdf(pages))
        settings = {} if options is None else {"settings": {"pdf_options": options}}
        return service.import_document(path, **settings)["id"]

    def stored(document_id):
        return db.session.get(_models.ProcessedDocument, document_id)

    return SimpleNamespace(
        application=application,
        imported=imported,
        queue=queue,
        service=service,
        stored=stored,
        uploads=upload_root,
    )


# Page ranges.


@pytest.mark.parametrize(
    ("entered", "indexes"),
    [
        ("", [0, 1, 2, 3, 4, 5]),
        (None, [0, 1, 2, 3, 4, 5]),
        ("2-3, 5", [1, 2, 4]),
        (f"2{_EN_DASH}3", [1, 2]),
        ("5 - 9", [4, 5]),
        ("\uff12\uff0c\uff14", [1, 3]),
        ("2,,", [1]),
    ],
)
def test_a_page_range_names_the_printed_order_from_one(entered, indexes):
    assert _pages.selected_pages({"page_range": entered}, 6) == indexes


@pytest.mark.parametrize(
    "entered", ["xx", "1 to 5", "3-1", "0", "0-4", "1-2-3", "-5", "4-", ",", "1.5"]
)
def test_a_page_range_that_cannot_be_read_is_refused(entered):
    with pytest.raises(_pages.PageSelectionError, match="page_range: "):
        _pages.checked_page_range(entered)


@pytest.mark.parametrize(
    ("options", "message"),
    [
        ({"page_range": "7"}, "no page 7: this PDF has 6"),
        ({"page_range": "1-2, 350-400"}, "no page 350"),
        ({"excluded_pages": [6]}, "no page 7"),
        ({"page_range": "2-3", "excluded_pages": [1, 2]}, "none is left"),
    ],
)
def test_a_selection_has_to_fit_the_pdf(options, message):
    with pytest.raises(_pages.PageSelectionError, match=message):
        _pages.selected_pages(options, 6)


def test_a_run_that_has_begun_keeps_the_pages_it_began_with():
    """These readings are older than the checks, and a resumed run repeats them."""

    everything = {0, 1, 2, 3}
    assert _pages.parse_page_range(f"2{_EN_DASH}3", 4) == everything
    assert _pages.parse_page_range("9", 4) == everything
    assert _pages.parse_page_range("xx, 2-3, 0", 4) == {1, 2}
    assert _pages.parse_page_range("0-2, 4-9", 4) == {0, 1, 3}
    assert _pages.parse_page_indexes("2, x, 0, -1, 2") == [0, 2]
    assert _pages.parse_page_indexes({2, 0, "4"}) == [0, 2, 4]


def test_an_agent_counts_pages_from_one_everywhere(library):
    options = {"exclude_page_numbers": [1, 6], "page_range": f"1{_EN_DASH}6"}
    document = library.imported(options)
    assert library.stored(document).settings["pdf_options"]["excluded_pages"] == [0, 5]
    shown = library.service.get_document(document)["effective_settings"]["pdf_options"]
    assert shown["exclude_page_numbers"] == [1, 6]
    assert shown["page_range"] == "1-6"
    assert "excluded_pages" not in shown

    library.service.configure_document(
        document, {"pdf_options": {"exclude_page_numbers": "2-3, 5"}}
    )
    options = library.stored(document).settings["pdf_options"]
    assert options["excluded_pages"] == [1, 2, 4]
    assert options["page_range"] == "1-6"
    library.service.configure_document(
        document, {"pdf_options": {"exclude_page_numbers": None}}
    )
    assert library.stored(document).settings["pdf_options"]["excluded_pages"] == []


def test_the_field_that_counted_from_zero_says_what_replaced_it(library):
    with pytest.raises(Refused, match="replaced by exclude_page_numbers") as caught:
        library.imported({"excluded_pages": [1]})
    assert caught.value.code == "invalid_settings"
    with pytest.raises(ValueError, match="replaced by exclude_page_numbers"):
        _settings.DocumentSettings.model_validate(
            {"pdf_options": {"excluded_pages": [1]}}
        )
    schema = _settings.DocumentSettings.model_json_schema()
    assert "excluded_pages" not in schema["$defs"]["McpPdfOptions"]["properties"]


@pytest.mark.parametrize(
    "options",
    [
        {"page_range": "350-400"},
        {"page_range": "xx"},
        {"exclude_page_numbers": [7]},
        {"exclude_page_numbers": "one"},
        {"exclude_page_numbers": "1-6"},
    ],
)
def test_an_agent_is_told_about_pages_that_do_not_exist(library, options):
    with pytest.raises(Refused) as caught:
        library.imported(options)
    assert caught.value.code == "invalid_page_selection"
    document = library.imported()
    before = dict(library.stored(document).settings)
    with pytest.raises(Refused):
        library.service.configure_document(document, {"pdf_options": options})
    db.session.expire_all()
    assert library.stored(document).settings == before


# The start of a run.


def _start(library, document, *ends, **choices):
    starts = [1, *(end + 1 for end in ends)]
    return library.service.start_document(
        document,
        execution_id="run-1",
        mode="passive",
        executor_profile={**EXECUTOR_PROFILE, "max_input_tokens": 256_000},
        batch_plan={
            "schema_version": "carlina.document-batches.v1",
            "scheduling_mode": "sequential",
            "batches": [
                {"batch_id": f"b{first}", "start_page": first, "end_page": last}
                for first, last in zip(starts, ends, strict=False)
            ],
        },
        **choices,
    )


def test_a_batch_plan_has_to_cover_the_chosen_pages(library):
    document = library.imported()
    with pytest.raises(
        Refused, match=r"first missing: 3, 4, 5, 6.*has 6 page"
    ) as caught:
        _start(library, document, 1, 2)
    assert caught.value.code == "invalid_batch_plan"
    assert library.queue.enqueued == []
    assert library.stored(document).status == "created"

    library.service.configure_document(
        document, {"pdf_options": {"page_range": "1-4", "exclude_page_numbers": "3, 4"}}
    )
    _start(library, document, 1, 2)
    assert len(library.queue.enqueued) == 1


def test_a_stored_range_is_checked_before_a_new_run(library):
    document = library.imported()
    row = library.stored(document)
    options = dict(row.settings["pdf_options"])
    row.settings = {**row.settings, "pdf_options": {**options, "page_range": "xx"}}
    db.session.commit()
    with pytest.raises(Refused) as caught:
        _start(library, document, 6)
    assert caught.value.code == "invalid_page_selection"

    dashed = {**options, "page_range": f"2{_EN_DASH}3"}
    row.settings = {**row.settings, "pdf_options": dashed}
    db.session.commit()
    _start(library, document, 3)
    db.session.expire_all()
    assert library.stored(document).settings["pdf_options"]["page_range"] == "2-3"


# Defaults.


def test_an_option_without_a_value_keeps_its_default():
    given = dict.fromkeys(_intake._BOOLEAN_PDF_OPTIONS)
    normalized = _intake.normalize_pdf_processing_options
    assert normalized(given) == normalized({})
    assert normalized({"extract_images": False})["extract_images"] is False


def test_an_agent_import_removes_running_headers_like_the_web_form(library):
    def removes(document):
        return library.stored(document).settings["pdf_options"]["removehf"]

    document = library.imported()
    assert removes(document) is True
    assert removes(library.imported({"removehf": None, "parallel_pages": 2})) is True
    kept = library.imported({"removehf": False})
    library.service.configure_document(kept, {"pdf_options": {"evaluate": True}})
    assert removes(kept) is False


# Left and right pages.


def test_an_excluded_page_does_not_turn_the_pages_after_it():
    parser = object.__new__(_parser.PdfParser)
    parser.settings = {"crop_boxes": {"first_page_side": "right"}}
    sides = parser._build_page_side_map([1, 3, 4], parity_pages={1, 2, 3, 4})
    assert sides == {1: "right", 3: "right", 4: "left"}
    shown = _routes._build_page_selection(6, "2-5", [2], "right")
    assert shown[1] == [1, 3, 4]
    assert {page: shown[2][page] for page in shown[1]} == sides


def test_a_run_from_before_the_rule_keeps_the_sides_of_its_saved_pages():
    def sides(**settings):
        parser = object.__new__(_parser.PdfParser)
        parser.settings = settings
        return parser._build_page_side_map([1, 3, 4], parity_pages={1, 2, 3, 4})

    older = {"pdf_state": {"html_parts": [None, "<p>Saved</p>"]}}
    _pages.keep_page_sides(older)
    assert sides(**older) == {1: "right", 3: "left", 4: "right"}
    new = {"pdf_state": {"html_parts": [None, None]}}
    _pages.keep_page_sides(new)
    expected = {1: "right", 3: "right", 4: "left"}
    assert sides(**new) == sides() == expected
    assert sides(**{**new, **older}) == expected


# File names.


@pytest.mark.parametrize(
    ("name", "stored"),
    [
        (f"{_JAPANESE}.pdf", f"{_JAPANESE}.pdf"),
        (f"{_RUSSIAN} 2.PDF", f"{_RUSSIAN} 2.PDF".replace(" ", "_")),
        ("My Book (1).pdf", "My_Book_1.pdf"),
        ("report_.pdf", "report_.pdf"),
        ("report .pdf", "report_.pdf"),
        ("../../etc/passwd.pdf", "passwd.pdf"),
        ("C:\\books\\\u00e9t\u00e9.pdf", "\u00e9t\u00e9.pdf"),
        ("con.pdf", "_con.pdf"),
        ("com\u00b9.pdf", "_com\u00b9.pdf"),
        ("\U0001f642.pdf", "document.pdf"),
        ("\u672c" * 200 + ".pdf", "\u672c" * 60 + ".pdf"),
        ("no extension", ""),
    ],
)
def test_a_name_in_any_script_can_be_stored(name, stored):
    assert _names.stored_file_name(name) == stored
    assert not stored or _names.is_safe_file_name(stored)


@pytest.mark.parametrize(
    "name", ["", "a/b.pdf", "a b.pdf", 'a".pdf', "a\n.pdf", "x" * 256]
)
def test_a_recorded_name_is_checked(name):
    assert not _names.is_safe_file_name(name)


def test_a_download_has_a_plain_and_a_full_name():
    assert _names.attachment_headers("a_b.md") == {
        "Content-Disposition": 'attachment; filename="a_b.md"'
    }
    value = _names.attachment_headers(f"{_JAPANESE}.epub")["Content-Disposition"]
    assert value.startswith(
        "attachment; filename=\"document.epub\"; filename*=UTF-8''%E6"
    )
    value.encode("ascii")


def test_a_book_with_a_japanese_name_is_imported_and_found_again(library):
    document = library.imported(name=f"{_JAPANESE}.pdf")
    row = library.stored(document)
    assert row.filename == f"{_JAPANESE}.pdf"
    assert Path(row.file_path).name == f"{_JAPANESE}.pdf"
    source = library.service.get_document(document)["source"]
    assert source["page_count"] == 6


# The web form.


def _upload(library, name, **form):
    with (
        library.application.test_request_context(
            "/addons/doc_processor/api/documents",
            method="POST",
            data={"file": (io.BytesIO(_pdf()), name), "engine": "llm_vision", **form},
            content_type="multipart/form-data",
        ),
        patch.object(_routes, "current_user", SimpleNamespace(id=1)),
        patch.object(_routes, "_enqueue_document_job", return_value="job-1"),
        patch.object(_routes, "_get_task_queue", return_value=library.queue),
        patch.object(_routes, "validate_pdf_model_readiness", return_value=None),
        patch(
            f"{_routes.__name__.split('.')[0]}.core.model_router.ModelRouter"
            ".get_model_for_tier",
            return_value="provider/default",
        ),
    ):
        return _routes.upload_document.__wrapped__()


@pytest.mark.parametrize(
    ("page_range", "said"), [("350-400", "no page 350"), ("false", "false")]
)
def test_the_web_form_refuses_pages_that_do_not_exist(library, page_range, said):
    response, status = _upload(library, "book.pdf", page_range=page_range)
    assert status == 400
    assert said in response.get_json()["error"]
    assert db.session.query(_models.ProcessedDocument).count() == 0
    assert [path for path in library.uploads.rglob("*") if path.is_file()] == []


def test_the_web_form_reads_a_long_dash(library):
    _response, status = _upload(library, f"{_RUSSIAN}.pdf", page_range=f"2{_EN_DASH}3")
    assert status in {201, 202}
    (row,) = db.session.query(_models.ProcessedDocument).all()
    assert row.settings["pdf_options"]["page_range"] == "2-3"
    assert row.filename == f"{_RUSSIAN}.pdf"
