"""Work that has to grow in step with the size of a book, not with its square."""

from __future__ import annotations

import hashlib
from collections.abc import Iterator
from importlib import import_module
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from bs4 import BeautifulSoup, Tag
from content_storage_support import bind_content_policy
from flask import Flask
from passive_run_support import (
    EncryptionService,
    InstallationKeyStore,
    ProcessedDocument,
    User,
    db,
    worker,
)
from sqlalchemy import event

from carlina.core.semantic_export import (
    SemanticExportRequest,
    SemanticExportResource,
)

_package = worker.__package__
document_review = import_module(f"{_package}.document_review")
epub_notes = import_module(f"{_package}.epub_notes")
semantic_export = import_module(f"{_package}.semantic_export")
pdf_utils = import_module(f"{_package}.parsers.pdf_utils")


@pytest.fixture
def library(tmp_path: Path) -> Iterator[Flask]:
    app = Flask(__name__, root_path=str(tmp_path))
    bind_content_policy(app)
    app.config.update(
        SQLALCHEMY_DATABASE_URI=f"sqlite:///{tmp_path / 'library.db'}",
        SQLALCHEMY_TRACK_MODIFICATIONS=False,
        CARLINA_UPLOADS_DIR=str(tmp_path / "uploads"),
    )
    db.init_app(app)
    app.extensions["carlina_encryption"] = EncryptionService(
        InstallationKeyStore.ephemeral()
    )
    with app.app_context():
        db.create_all()
        db.session.add(User(id=1, email="owner@example.test", password_hash="test"))
        db.session.commit()
        yield app
        db.session.remove()
        db.engine.dispose()


def _add_document(uploads: Path, document_id: str, images: int) -> ProcessedDocument:
    owner = uploads / "1"
    owner.mkdir(parents=True, exist_ok=True)
    tags: list[str] = []
    for index in range(images):
        name = f"{document_id}-{index}.png"
        _ = (owner / name).write_bytes(name.encode())
        tags.append(f'<img src="/uploads/1/{name}" alt="Figure"/>')
    document = ProcessedDocument(
        id=document_id,
        user_id=1,
        filename="book.html",
        file_path="/uploads/1/book.html",
        status="completed",
        output_html=f"<main><h1>Book</h1>{''.join(tags)}</main>",
        settings={},
    )
    db.session.add(document)
    db.session.commit()
    return document


@pytest.mark.parametrize(
    ("indexed", "named", "reads"),
    [(True, "named", 1), (False, "named", 1), (True, "", 2), (False, "", 2)],
)
def test_export_reads_the_library_once_for_all_resources(
    library: Flask, *, indexed: bool, named: str, reads: int
) -> None:
    uploads = Path(str(library.config["CARLINA_UPLOADS_DIR"]))
    for number in range(3):
        _ = _add_document(uploads, f"other-{number}", 1)
    document = _add_document(uploads, "named", 6)
    resources, html = semantic_export.capture_snapshot_resources(document)
    if indexed:
        db.session.commit()
    else:
        # A snapshot from before the index was committed.
        db.session.rollback()
    db.session.expire_all()
    request = SemanticExportRequest(
        semantic_html=html,
        semantic_html_sha256=hashlib.sha256(html.encode()).hexdigest(),
        metadata={"source-snapshot": {"document-id": named}},
        resources=tuple(SemanticExportResource.from_dict(item) for item in resources),
        format="html",
        include_source_toc=False,
        profile_id="linear-work",
        profile_version="1",
    )
    statements: list[str] = []

    def record(*arguments: object) -> None:
        statements.append(str(arguments[2]))

    event.listen(db.engine, "before_cursor_execute", record)
    try:
        artifact = semantic_export.export_semantic_document(
            request, resolver=semantic_export.DocumentResourceResolver(user_id=1)
        )
    finally:
        event.remove(db.engine, "before_cursor_execute", record)

    assert artifact.data.count(b"data:image/png;base64,") == 6
    # Without a name, the list is read, and then the text of those without an index.
    assert len(statements) == reads


def _parsed_characters(pages: int, monkeypatch: pytest.MonkeyPatch) -> int:
    parsed: list[int] = []

    def counting(markup: str, parser: str) -> BeautifulSoup:
        parsed.append(len(markup))
        return BeautifulSoup(markup, parser)

    html = [
        "<main_content><ul class='continues'>"
        + "".join(f"<li>entry {page} {item}</li>" for item in range(20))
        + "</ul></main_content>"
        for page in range(pages)
    ]
    with monkeypatch.context() as patch:
        patch.setattr(pdf_utils, "BeautifulSoup", counting)
        assembled = pdf_utils.concatenate_html_pages(html)
    assert assembled.count("<li>") == pages * 20
    return sum(parsed)


def test_a_continued_list_is_not_parsed_again_for_every_page(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    short = _parsed_characters(10, monkeypatch)
    long = _parsed_characters(20, monkeypatch)

    assert long < short * 2.5


def test_note_index_does_not_compare_every_pair_of_notes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    count = 100
    references = "".join(
        f'<a role="doc-noteref" id="r{i}" href="#n{i}">{i}</a>' for i in range(count)
    )
    notes = "".join(
        f'<li id="n{i}" role="doc-endnote">note <a class="backlink" href="#r{i}">up</a></li>'
        for i in range(count)
    )
    review = document_review.DocumentReview(
        f"<main><p>{references}</p><section role='doc-endnotes'><ol>{notes}</ol></section></main>"
    )
    calls: list[None] = []
    original = document_review._is_descendant

    def counting(tag: Tag, ancestor: Tag) -> bool:
        calls.append(None)
        return original(tag, ancestor)

    monkeypatch.setattr(document_review, "_is_descendant", counting)
    index = review._build_note_index()

    assert len(index["bodies"]) == count
    assert len(calls) <= count


def test_page_furniture_removal_does_not_search_for_each_element(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    review = document_review.DocumentReview(
        "<main>"
        + "".join(
            f'<p class="page_header">H{i}</p><p>body {i}</p><p class="page_footer">F</p>'
            for i in range(50)
        )
        + "</main>"
    )
    searches: list[None] = []
    original = Tag.index

    def counting(self: Tag, element: Tag) -> int:
        searches.append(None)
        return original(self, element)

    monkeypatch.setattr(Tag, "index", counting)
    html, report = review.remove_page_furniture(["header", "footer"])

    assert report["removed_count"] == 100
    assert "page_header" not in html
    assert "body 49" in html
    assert searches == []


def test_note_placement_numbers_each_list_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    count = 60
    soup = BeautifulSoup(
        "<main><h1>One</h1><p>"
        + "".join(f'<a href="#n{i}">{i}</a>' for i in range(count))
        + '</p><section role="doc-endnotes"><ol start="3">'
        + "".join(f'<li id="n{i}" role="doc-footnote">x</li>' for i in range(count))
        + "</ol></section></main>",
        "html.parser",
    )
    listings: list[None] = []
    original = Tag.find_all

    def counting(self: Tag, *args: object, **kwargs: object) -> object:
        if args[:1] == ("li",):
            listings.append(None)
        return original(self, *args, **kwargs)

    monkeypatch.setattr(Tag, "find_all", counting)
    epub_notes.place_chapter_notes(
        soup,
        {
            "note_arrangement": {
                "numbering": "chapter",
                "placement": "book_endnotes",
                "scope_heading_level": 1,
            }
        },
    )

    assert [str(note.get("value")) for note in soup.select("li[id]")] == [
        str(number) for number in range(3, count + 3)
    ]
    assert len(listings) == 1


def test_native_extraction_converts_no_markdown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = Flask(__name__, root_path=str(tmp_path))
    bind_content_policy(app)
    source = tmp_path / "uploads" / "1" / "book.docx"
    source.parent.mkdir(parents=True)
    _ = source.write_bytes(b"source")
    parser = MagicMock()
    parser.process.return_value = ("COMPLETED", "<p>Text</p>")
    parser.metrics = {}
    convert = MagicMock(return_value="Text")
    monkeypatch.setattr(pdf_utils, "convert_html_to_clean_markdown", convert)
    monkeypatch.setattr(worker, "get_parser", MagicMock(return_value=parser))
    for name in ("LLMService", "_sync_document_metadata", "flag_modified"):
        monkeypatch.setattr(worker, name, MagicMock())
    monkeypatch.setattr(worker.db.session, "commit", MagicMock())
    document = SimpleNamespace(file_path="/uploads/1/book.docx", user_id=1, settings={})

    with app.app_context():
        result = worker._process_with_native_parser(document)

    assert result["html"] == "<p>Text</p>"
    convert.assert_not_called()
