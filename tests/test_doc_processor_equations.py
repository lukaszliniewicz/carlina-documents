"""Equations marked ``\\( \\)`` and ``\\[ \\]`` are set in the exported files."""

from __future__ import annotations

import re
import zipfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch
from xml.etree import ElementTree as ET

from bs4 import BeautifulSoup
from flask import Flask
from test_doc_processor_mcp_exports import _document as _stored_document
from test_doc_processor_mcp_exports import _service, app

from iarf_assistant.addons.doc_processor import print_export, routes, worker
from iarf_assistant.addons.doc_processor.epub_packager import EPUBPackager
from iarf_assistant.addons.doc_processor.epub_validation import validate_epub_file
from iarf_assistant.addons.doc_processor.mcp_review import _revision
from iarf_assistant.core.task_queue import TaskQueue

MATHML = "{http://www.w3.org/1998/Math/MathML}math"
HTML = (
    "<h1>Mass \\(m\\)</h1>"
    "<p>Energy is \\(E = mc^2\\), for \\(a &lt; b\\).</p>"
    "<p>\\[\\int_0^1 x\\,dx\\]</p>"
    "<p>Broken: \\(\\foo{1\\). It cost $5, not $6.</p>"
    "<pre><code>\\(verbatim\\)</code></pre>"
)


__all__ = ["app"]


class Queue:
    def set_status(self, _job_id: str, _status: dict[str, Any]) -> None:
        pass


def _document(tmp_path: Path, html: str = HTML) -> SimpleNamespace:
    return SimpleNamespace(
        id="d1",
        user_id=7,
        filename="book.txt",
        file_path=str(tmp_path / "book.txt"),
        status="completed",
        output_html=html,
        output_markdown=None,
        metadata_record=None,
        settings={"document_metadata": {"title": "Book", "language": "en"}},
    )


def _app(tmp_path: Path) -> Flask:
    app = Flask(__name__)
    app.config["CARLINA_UPLOADS_DIR"] = str(tmp_path / "uploads")
    return app


def _export(tmp_path: Path, export_format: str) -> dict[str, Any]:
    client = SimpleNamespace(context=SimpleNamespace(run_managed_process=print))
    with (
        _app(tmp_path).app_context(),
        patch.object(worker.db.session, "get", return_value=_document(tmp_path)),
        patch.object(worker, "_get_client", return_value=client),
    ):
        return worker.export_document(
            {"format": export_format, "document_id": "d1"}, Queue(), "job-math"
        )


def _codes(result: dict[str, Any]) -> list[tuple[str, int]]:
    return [(item["code"], item["count"]) for item in result.get("warnings", [])]


def test_word_has_equations_and_names_the_one_it_could_not_read(tmp_path):
    result = _export(tmp_path, "docx")

    output = Path(result["output_path"])
    with zipfile.ZipFile(output) as archive:
        xml = archive.read("word/document.xml").decode()
    output.unlink()
    text = "".join(re.findall(r"<w:t(?: [^>]*)?>([^<]*)</w:t>", xml))

    # The heading, two inline and one displayed equation.
    assert xml.count("<m:oMath>") == 4
    assert "Broken: \\(\\foo{1\\). It cost $5, not $6." in text
    assert "\\(verbatim\\)" in text and "E = mc^2" not in text
    assert _codes(result) == [("equation-not-converted", 1)]


def test_pdf_keeps_the_source_and_says_so_once(tmp_path):
    with patch.object(print_export, "render_pdf_export", return_value=b"%PDF"):
        result = _export(tmp_path, "pdf")

    Path(result["output_path"]).unlink()
    assert _codes(result) == [("equation-not-drawn", 5)]


def test_html_has_mathml_with_the_source_as_alternative_text(tmp_path):
    with _app(tmp_path).app_context():
        page = routes._render_text_document_export(_document(tmp_path), "html")[0]
    soup = BeautifulSoup(page, "html.parser")

    assert [item["alttext"] for item in soup.find_all("math")] == [
        "m",
        "E = mc^2",
        "a < b",
        "\\int_0^1 x\\,dx",
    ]
    assert soup.find("math", display="block") is not None
    assert "Broken: \\(\\foo{1\\)." in page and "\\(verbatim\\)" in page


def _epub(tmp_path: Path, **options: Any) -> tuple[EPUBPackager, dict[str, str]]:
    document = _document(tmp_path)
    document.id = "123e4567-e89b-12d3-a456-426614174000"
    output = tmp_path / "book.epub"
    with _app(tmp_path).app_context():
        packager = EPUBPackager(document, str(output), **options)
        packager.build()
    with zipfile.ZipFile(output) as archive:
        members = {
            name: archive.read(name).decode()
            for name in archive.namelist()
            if name.endswith((".opf", ".xhtml"))
        }
    return packager, members


def test_epub_has_mathml_passes_validation_and_labels_headings(tmp_path):
    packager, members = _epub(tmp_path)
    with _app(tmp_path).app_context():
        validation = validate_epub_file(str(packager.output_path))

    assert validation.passed, validation.message
    documents = [
        ET.fromstring(text)
        for name, text in members.items()
        if name.startswith("EPUB/content-")
    ]
    equations = [node for root in documents for node in root.iter(MATHML)]
    assert [node.get("alttext") for node in equations][:2] == ["m", "E = mc^2"]
    assert 'properties="mathml"' in members["EPUB/package.opf"]
    assert "Mass \\(m\\)" in members["EPUB/nav.xhtml"]
    assert packager.problems["equation-not-converted"] == 1


def test_epub_publishing_report_lists_the_unread_equation(tmp_path):
    packager, _members = _epub(tmp_path, options={"chapter_level": 1})
    with _app(tmp_path).app_context():
        report = packager.quality_report(structure="passed")

    assert report is not None
    assert "equation-not-converted" in [item["code"] for item in report["issues"]]


def test_an_agent_reads_the_warning_with_the_finished_export(app):
    with app.app_context():
        document = _stored_document(html="<p>\\(\\foo{1\\)</p>")
        queue = TaskQueue(app.instance_path, "doc_processor")
        service, _context = _service(app, queue)
        operation_id = service.export_document(
            document.id,
            export_format="html",
            idempotency_key="equation-warning",
            expected_revision=_revision(document.output_html),
        )["operation_id"]
        _claim, delivery = queue.queue.claim(lease_seconds=30)

        result = worker.mcp_export_document(delivery["payload"], queue, operation_id)
        queue.set_status(operation_id, {"status": "completed", "result": result})
        ready = service.export_document_get(document.id, operation_id)

    assert [(item["code"], item["count"]) for item in ready["warnings"]] == [
        ("equation-not-converted", 1)
    ]
