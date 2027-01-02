"""A PDF has all of its document, or the export says what is missing."""

from __future__ import annotations

import base64
import io
import json
import subprocess
import sys
from collections import Counter
from typing import Any

import pymupdf
import pytest
from bs4 import BeautifulSoup
from PIL import Image

from carlina.core import diagram_rendering, print_layout
from carlina.core.export_notes import describe_missing_pictures
from carlina.core.export_problems import export_warnings, known_problem
from tests.test_doc_processor_faithful_exports import (
    preprocess_html_for_docx,
    print_export,
    routes,
)

SENTENCE = "Sentence number one is here. "
DIAGRAM = (
    '<figure class="mermaid-diagram-v1" id="d"><pre class="mermaid-template"><code>'
    'flowchart TD\nn1["{{a}}"]</code></pre>'
    '<div class="mermaid-labels"><p id="d--a">A</p></div></figure>'
)


def _run(command: list[str], **_options: Any) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        [sys.executable, *command[1:]], capture_output=True, check=False
    )


def _pdf(html: str, **options: Any) -> tuple[pymupdf.Document, Counter[str]]:
    problems: Counter[str] = Counter()
    data = print_export.render_pdf_export(
        html, metadata={}, run_managed_process=_run, problems=problems, **options
    )
    return pymupdf.open(stream=data, filetype="pdf"), problems


def _text(document: pymupdf.Document) -> str:
    return "".join(page.get_text() for page in document)


def _picture(width: int, height: int, kind: str = "PNG") -> str:
    data = io.BytesIO()
    Image.new("RGB", (width, height), (200, 30, 30)).save(data, format=kind)
    encoded = base64.b64encode(data.getvalue()).decode()
    return f"data:image/{kind.lower()};base64,{encoded}"


def _row(*cells: str) -> str:
    return f"<tr>{''.join(f'<td>{cell}</td>' for cell in cells)}</tr>"


@pytest.mark.parametrize("columns", [1, 2])
def test_a_row_that_is_taller_than_a_page_goes_on_over_the_next(columns: int) -> None:
    table = f"<table>{_row(*[SENTENCE * 200] * columns)}</table>"
    document, _problems = _pdf(f"<p>before</p>{table}<p>afterwards</p>")
    assert _text(document).count("Sentence") == 200 * columns
    assert "afterwards" in _text(document)


def test_a_pair_is_divided_after_the_same_sentence() -> None:
    row = _row("Der <em>Satz</em> ist hier. " * 90, "The <em>clause</em> is. " * 90)
    soup = BeautifulSoup(f'<table id="a">{row}</table>', "html.parser")

    def measure(html: str) -> tuple[float, float]:
        return 100, len(BeautifulSoup(html, "html.parser").get_text())

    print_layout.fit_tables(soup, measure, width=200, height=1500)
    rows = soup.find_all("tr")
    assert len(rows) > 2
    for found in rows:
        left, right = (cell.get_text() for cell in found.find_all("td"))
        assert left.count("Satz") == right.count("clause") > 0
        assert left.strip().endswith("hier.") and right.strip().endswith("is.")


def test_a_cell_over_several_rows_reaches_over_the_new_ones() -> None:
    soup = BeautifulSoup(
        "<table><tr><td rowspan='2'>left</td><td>" + SENTENCE * 40 + "</td></tr>"
        "<tr><td>second</td></tr><tr><td>x</td><td>third</td></tr></table>",
        "html.parser",
    )

    def measure(html: str) -> tuple[float, float]:
        return 100, len(BeautifulSoup(html, "html.parser").get_text())

    print_layout.fit_tables(soup, measure, width=200, height=700)
    rows = soup.find_all("tr")
    left = soup.find("td")
    assert left is not None
    second = next(n for n, row in enumerate(rows) if "second" in row.get_text())
    assert int(str(left["rowspan"])) == second + 1 > 2


@pytest.mark.parametrize("columns", [8, 12, 30])
def test_a_wide_table_keeps_all_of_its_columns(columns: int) -> None:
    cells = [f"{number}123456" for number in range(100, 100 + columns)]
    caption = '<caption>About <em id="c">this</em></caption>'
    document, _problems = _pdf(f"<table>{caption}{_row(*cells) * 2}</table>")
    printed = "".join(_text(document).split())
    assert all(printed.count(cell) >= 2 for cell in cells)
    width = document[0].rect.width
    assert all(word[2] < width - 60 for word in document[0].get_text("words"))


@pytest.mark.parametrize(
    "html",
    [
        "<pre>" + "value = 1; " * 30 + "</pre>",
        "<p>https://example.org/" + "long" * 60 + "</p>",
        "<h2>" + "Heading" * 30 + "</h2>",
    ],
)
def test_a_long_line_goes_on_in_the_next(html: str) -> None:
    document, _problems = _pdf(html)
    printed = "".join(_text(document).split())
    wanted = "".join(BeautifulSoup(html, "html.parser").get_text().split())
    assert wanted in printed
    assert "\u200b" not in json.dumps(document.get_toc(), ensure_ascii=False)


def test_a_picture_goes_to_the_next_page_and_is_not_made_smaller() -> None:
    picture = f'<figure><img src="{_picture(600, 800)}" alt="Red"></figure>'
    document, _problems = _pdf("<p>text</p>" * 12 + picture * 2)
    sizes = [
        round(item["bbox"][3] - item["bbox"][1])
        for page in document
        for item in page.get_image_info()
    ]
    assert sizes == [600, 600]


def test_pictures_that_cannot_be_shown_are_described_and_counted() -> None:
    broken = base64.b64encode(b"nothing").decode()
    document, problems = _pdf(
        f'<p>one <img src="{_picture(60, 40, "BMP")}" alt="Bitmap"></p>'
        f'<p>two <img src="{_picture(60, 40, "TIFF")}" alt="Scan"></p>'
        f'<p>three <img src="data:image/png;base64,{broken}" alt="Broken one"></p>'
        '<p>four <img alt="Lost one"></p>'
    )
    assert len(document[0].get_image_info()) == 2
    assert "three [Broken one]" in _text(document)
    assert "four [Lost one]" in _text(document)
    (warning,) = export_warnings(problems)
    assert (warning["code"], warning["count"]) == ("image-left-out", 2)


def test_a_character_without_a_sign_is_counted() -> None:
    _document, problems = _pdf("<p>\U0002a6d6 and letters</p>")
    assert problems["character-not-printed"] == 1


def test_an_export_that_loses_text_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    def loses(command: list[str], **_options: Any) -> Any:
        result = _run(command)
        place = command[command.index("--input") + 1]
        with open(place.replace("input.json", "report.json"), "w") as report:
            json.dump({"characters_missing": 300}, report)
        return result

    with pytest.raises(RuntimeError) as caught:
        print_export.render_pdf_export(
            "<p>text</p>", metadata={}, run_managed_process=loses
        )
    problem = known_problem(str(caught.value))
    assert problem is not None and problem.code == "pdf-text-missing"


def test_scripts_read_back_from_a_pdf_are_not_taken_for_a_loss() -> None:
    text = (
        "Za\u017c\u00f3\u0142\u0107 \u03b1\u03c1\u03c7\u1f74 "
        "\u041f\u0440\u0438\u0432\u0435\u0442 \u05e9\u05c1\u05b8\u05dc\u05d5\u05b9\u05dd "
        "\u65e5\u672c\u8a9e\u3002 \ud55c\uad6d\uc5b4 \u0627\u0644\u0633\u0644\u0627\u0645 "
        "\u0939\u093f\u0928\u094d\u0926\u0940 \u0e44\u0e17\u0e22 \ufb01nal e\u0301tude "
        "10\u00b2 \u00bd"
    )
    _document, problems = _pdf(f"<p>{text}</p>" * 30)
    assert not any(problems.values())


def test_a_described_picture_that_is_missing_does_not_stop_an_export() -> None:
    html = (
        '<figure><img id="i" src="gone.png" alt="A map. Its description follows.">'
        '<p class="image-description-link"><a href="#about">Description</a></p>'
        '<div class="image-description-v1" id="about"><p>North is up.</p></div></figure>'
    )
    missing = html.replace(' src="gone.png"', "")
    for export in (preprocess_html_for_docx, routes.finished_page):
        problems: Counter[str] = Counter()
        found = export(missing + DIAGRAM, problems=problems)
        assert "[A map. Its description follows.]" in found and "North is up." in found
        assert problems["image-left-out"] == 1


def test_a_missing_picture_leaves_its_description_and_id() -> None:
    soup = BeautifulSoup('<p><img id="a" alt="A map"><img src="b"></p>', "html.parser")
    assert describe_missing_pictures(soup) == 1
    assert str(soup) == '<p><span id="a">[A map]</span><img src="b"/></p>'


def test_pictures_do_not_count_as_diagram_source(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []
    draw = diagram_rendering._run_graphviz

    def counted(dot: str, *options: Any) -> bytes:
        calls.append(dot)
        return draw(dot, *options)

    monkeypatch.setattr(diagram_rendering, "_run_graphviz", counted)
    monkeypatch.setattr(diagram_rendering, "MAX_HTML_BYTES", 50_000)
    diagram_rendering._drawn.cache_clear()
    picture = f'<p><img src="data:image/png;base64,{"A" * 60_000}" alt="x"></p>'
    html = f"{picture}{DIAGRAM}{picture}"
    drawn = diagram_rendering.project_diagrams_html(html)
    assert drawn.count(picture) == 2
    assert "diagram-rendered-v1" in drawn
    assert diagram_rendering.project_diagrams_html(html) == drawn
    place = '<p><img src="data:image/png;base64,carlinapicture7=" alt="x"></p>'
    assert place in diagram_rendering.project_diagrams_html(place + DIAGRAM)
    assert len(calls) == 1
