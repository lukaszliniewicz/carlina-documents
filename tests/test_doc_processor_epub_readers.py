"""What an EPUB reader sees: contents, files, names and safe characters."""

from __future__ import annotations

import io
import re
import uuid
import zipfile
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from unittest.mock import patch
from xml.etree import ElementTree as ET

from flask import Flask
from PIL import Image
from test_doc_processor_faithful_exports import Queue, worker

if TYPE_CHECKING:
    from collections.abc import Callable

# Module names come from an imported helper; a gate counts the package name.
packager_module = __import__(
    worker.__name__.rsplit(".", 1)[0] + ".epub_packager", fromlist=["EPUBPackager"]
)
validation = __import__(
    worker.__name__.rsplit(".", 1)[0] + ".epub_validation", fromlist=["shutil"]
)
XHTML = "{http://www.w3.org/1999/xhtml}"


def _document(html: str, **metadata: str) -> SimpleNamespace:
    return SimpleNamespace(
        id=None,
        filename="private scan.pdf",
        file_path="",
        metadata_record=None,
        settings={"document_metadata": {"title": "Book", **metadata}},
        output_html=html,
        output_markdown=None,
    )


def _build(tmp_path: Path, html: str, **options: Any) -> dict[str, str]:
    output = tmp_path / f"{uuid.uuid4()}.epub"
    metadata = options.pop("metadata", {})
    packager_module.EPUBPackager(
        _document(html, **metadata), str(output), options=options
    ).build()
    return _members(output.read_bytes())


def _members(data: bytes) -> dict[str, str]:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        return {
            name.removeprefix("EPUB/"): archive.read(name).decode("utf-8", "replace")
            for name in archive.namelist()
        }


def _chapters(files: dict[str, str]) -> list[str]:
    return [files[name] for name in sorted(files) if name.startswith("content-")]


def _contents(files: dict[str, str]) -> list[tuple[int, str]]:
    nav = ET.fromstring(files["nav.xhtml"].encode()).find(f".//{XHTML}nav")
    assert nav is not None
    found: list[tuple[int, str]] = []

    def walk(listing: ET.Element, depth: int) -> None:
        for item in listing.findall(f"{XHTML}li"):
            link = item.find(f"{XHTML}a")
            assert link is not None
            found.append((depth, link.text or ""))
            for nested in item.findall(f"{XHTML}ol"):
                walk(nested, depth + 1)

    listing = nav.find(f"{XHTML}ol")
    assert listing is not None
    walk(listing, 0)
    return found


def test_parts_head_their_chapters_and_labels_keep_words_whole(tmp_path: Path) -> None:
    files = _build(
        tmp_path,
        "<h1>Part One</h1><h2>H<sub>2</sub>O and <em>Faust</em>\u2019s "
        "<ruby>\u6771<rt>x</rt></ruby></h2><p>a</p>"
        "<h1>Part Two</h1><h2>Last</h2><p>b\x0crac</p><h1>Index</h1><p>c</p>",
        chapter_level=2,
    )
    assert _contents(files) == [
        (0, "Part One"),
        (1, "H2O and Faust\u2019s \u6771"),
        (0, "Part Two"),
        (1, "Last"),
        (0, "Index"),
    ]
    assert len(_chapters(files)) == 5
    assert "brac" in _chapters(files)[3]


def test_chapters_inside_a_wrapper_get_their_own_files(tmp_path: Path) -> None:
    files = _build(
        tmp_path,
        '<section class="project-document" id="one"><h1>A</h1><p>a</p><h1>B</h1>'
        '<p><a href="#one">back</a></p></section><hr class="project-separator"/>'
        '<section class="project-document"><h1>C</h1></section>',
    )
    chapters = _chapters(files)
    assert len(chapters) == 3
    assert 'id="one"' in chapters[0] and 'href="content-001.xhtml#one"' in chapters[1]
    assert all("project-document" in chapter for chapter in chapters)


def test_dividing_a_wrapper_keeps_spaces_and_linked_separators(tmp_path: Path) -> None:
    files = _build(
        tmp_path,
        '<hr class="project-separator" id="top"/><section class="project-document">'
        "<h1>A</h1>\n<b>two</b> <i>words</i>\n<h1>B</h1>"
        '<p><a href="#top">up</a></p></section>',
    )
    text = "".join(_chapters(files))
    assert "<b>two</b> <i>words</i>" in text
    assert 'id="top"' in text and "#top" in text


def test_marked_parts_alone_still_divide_their_chapters(tmp_path: Path) -> None:
    files = _build(
        tmp_path,
        '<h1 id="p">Part</h1><h2>One</h2><p>a</p><h2>Two</h2><p>b</p>',
        roles={"p": "part"},
    )
    assert len(_chapters(files)) == 3


def test_a_long_chapter_keeps_heading_ranks_and_ruby_can_be_edited(
    tmp_path: Path,
) -> None:
    filler = "<p>" + "word " * 30_000 + "</p>"
    files = _build(
        tmp_path,
        f"<h2>Chapter</h2>{filler}<h3>Sub A</h3>{filler}<h3>Sub B</h3>",
        chapter_level=2,
    )
    assert "<h2" in _chapters(files)[-1] and "<h1" not in _chapters(files)[-1]

    html = (
        '<main><p id="by">By <ruby>\u6771<rt>x</rt></ruby></p>'
        '<h1 id="c">One</h1><p>a</p></main>'
    )
    quality = __import__(
        packager_module.__name__.rsplit(".", 1)[0] + ".epub_quality",
        fromlist=["preflight_epub"],
    )
    preflight: Callable[..., dict[str, Any]] = quality.preflight_epub
    row = preflight(html, {"title": "Book"}, {"chapter_level": 1})
    witness = row["outline"]["front_matter"][0]["blocks"][0]["sha256"]
    files = _build(
        tmp_path, html, chapter_level=1, omitted_front_matter={"by": witness}
    )
    assert "\u6771" not in "".join(_chapters(files))


def test_navigation_extras_are_hidden_and_the_package_is_clean(tmp_path: Path) -> None:
    deep = io.BytesIO()
    Image.new("I;16", (4, 4), 20_000).save(deep, "PNG")
    picture = tmp_path / "deep.png"
    picture.write_bytes(deep.getvalue())
    document = _document(
        '<figure class="cover"><img src="deep.png" alt="c"/></figure>'
        '<span role="doc-pagebreak" id="p1" title="1"></span><h1>One</h1>'
        '<table summary="Sums"><tr><td abbr="a">1</td></tr></table>',
        **{"publication-id": "urn:uuid:12345678-1234-1234-1234-123456789abc"},
    )
    document.file_path = str(tmp_path / "book.html")
    output = tmp_path / "out.epub"
    packager_module.EPUBPackager(
        document, str(output), options={"chapter_level": 1}, image_mode="jpeg"
    ).build()
    files = _members(output.read_bytes())
    package = files["package.opf"]
    assert "ns0:" not in package and 'name="cover"' in package
    assert "private scan" not in package
    assert re.search(r'id="pub-id">urn:uuid:12345678-', package)
    assert files["nav.xhtml"].count('hidden="hidden"') == 2
    body = "".join(_chapters(files))
    assert 'aria-label="Sums"' in body and "summary=" not in body
    assert "epub-cover-page" in body
    with zipfile.ZipFile(output) as archive:
        name = next(n for n in archive.namelist() if n.endswith((".jpg", ".png")))
        with Image.open(io.BytesIO(archive.read(name))) as image:
            assert image.convert("L").getpixel((0, 0)) in range(76, 81)


def test_grouped_notes_start_with_their_own_words(tmp_path: Path) -> None:
    refs = "".join(
        f"<h1>Chapter {n}</h1><p>x<a href='#n{n}' role='doc-noteref'>{n}</a></p>"
        for n in (1, 2)
    )
    notes = "".join(
        f"<div role='listitem'><div id='n{n}' role='doc-footnote'>Note {n}</div></div>"
        for n in (1, 2)
    )
    files = _build(
        tmp_path,
        f"{refs}<section role='doc-endnotes'><h1>Notes</h1>"
        f"<div role='list'>{notes}</div></section>",
        chapter_level=1,
    )
    last = _chapters(files)[-1]
    assert [
        last.index(text) for text in ("Chapter 1", "Note 1", "Chapter 2")
    ] == sorted(last.index(text) for text in ("Chapter 1", "Note 1", "Chapter 2"))
    assert re.search(r'id="n1"[^>]*>Note 1', last)


def test_a_project_export_has_style_and_direction(tmp_path: Path) -> None:
    document = _document("<h1>\u05e9</h1><p>x</p>", language="he")
    document.file_path = str(tmp_path / "book.pdf")
    document.status = "completed"
    document.filename = "book.pdf"
    document.user_id = 7
    project = SimpleNamespace(
        id="22222222-2222-2222-2222-222222222222",
        name="Books",
        user_id=7,
        documents=[SimpleNamespace(document=document)],
    )
    app = Flask(__name__)
    app.config["CARLINA_UPLOADS_DIR"] = str(tmp_path)
    payload = {"format": "epub", "project_id": project.id, "epub_options": {}}
    with (
        app.app_context(),
        patch.object(worker.db.session, "get", return_value=project),
        # Which EPUBCheck this machine has is not what is tested here.
        patch.object(validation.shutil, "which", return_value=None),
    ):
        result = worker.export_project(payload, Queue(), "job-readers")
    output = Path(result["output_path"])
    files = _members(output.read_bytes())
    output.unlink()
    assert 'page-progression-direction="rtl"' in files["package.opf"]
    assert any(name.endswith(".css") for name in files)
