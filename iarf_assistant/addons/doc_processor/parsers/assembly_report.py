"""Record what page assembly did, and check it against the submitted pages.

Assembly joins accepted page fragments into one document. A batch can pass
validation while the join still changes structure, so assembly records its
decisions and completion compares the canonical document with the submitted
pages. The report holds counts, tag names and physical page numbers only, never
extracted text, so it can live in document settings under any content policy.
"""

from __future__ import annotations

import unicodedata
from collections import Counter, defaultdict
from collections.abc import Callable, Generator, Iterable, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from itertools import islice
from typing import Any, cast

from bs4 import BeautifulSoup, Tag
from bs4.element import NavigableString, PreformattedString

from carlina.core.language import seam_whitespace_is_spurious

ASSEMBLY_REPORT_VERSION = 2
ASSEMBLY_REPORT_SETTING = "assembly_report"
MAX_REPORTED_BOUNDARIES = 50

# Inline and media elements that assembly never needs to remove. A drop in
# their count between the submitted pages and the canonical document means
# markup was lost (for example an element outside the document vocabulary).
# ``rp`` is absent: canonical ruby drops its bracket fallbacks by design.
AUDITED_ELEMENTS = frozenset(
    {
        "a",
        "abbr",
        "b",
        "cite",
        "code",
        "del",
        "em",
        "figure",
        "i",
        "img",
        "ins",
        "kbd",
        "mark",
        "q",
        "rt",
        "ruby",
        "s",
        "samp",
        "small",
        "strong",
        "sub",
        "sup",
        "time",
        "u",
        "var",
    }
)

# Rows and notes may only disappear where assembly joins two halves.
STRUCTURES = frozenset({"table_row", "note"})

# Note markers and labels are renumbered or generated during assembly, so
# their text (``a``, ``注一``, ``12``) is not compared.
_NOTE_LABEL_CLASSES = frozenset(
    {
        "footnote-backref",
        "footnote-marker",
        "footnote-ref",
        "footnote-unresolved",
        "footnote_marker",
        "inline-footnote",
    }
)

_ACTIVE: ContextVar[AssemblyReport | None] = ContextVar(
    "doc_processor_assembly_report", default=None
)


@dataclass
class AssemblyReport:
    """Mutable facts gathered while one document is assembled."""

    joins: Counter[str] = field(default_factory=Counter)
    table_rows: Counter[str] = field(default_factory=Counter)
    ambiguous_table_boundaries: list[tuple[int, int]] = field(default_factory=list)
    input_elements: Counter[str] = field(default_factory=Counter)
    input_characters: Counter[str] = field(default_factory=Counter)
    page_characters: defaultdict[int, Counter[str]] = field(
        default_factory=lambda: defaultdict(Counter)
    )
    note_characters: Counter[str] = field(default_factory=Counter)
    mixed_pages: set[tuple[int, int]] = field(default_factory=set)
    boundary: tuple[int, int] | None = None
    in_notes: bool = False

    def observe_page(
        self,
        html: str,
        *,
        page: int = 1,
        remove_source_toc: Callable[[BeautifulSoup], object] | None = None,
    ) -> None:
        """Count the audited elements and characters of one submitted page.

        ``remove_source_toc`` is the same removal assembly applies to an omitted
        printed table of contents, so omitted contents are not counted as lost.
        """

        soup = BeautifulSoup(html, "html.parser")
        if remove_source_toc is not None:
            remove_source_toc(soup)
        self.input_elements.update(_element_counts(soup))
        self.input_characters.update(_character_counts(soup))
        notes = soup.find("footnotes")
        if notes is not None:
            self.note_characters.update(_character_counts(notes.extract()))
        self.page_characters[page].update(_character_counts(soup))

    def to_inputs(self) -> dict[str, Any]:
        """Return a JSON-safe snapshot to finish after canonicalisation."""

        return {
            "version": ASSEMBLY_REPORT_VERSION,
            "joins": dict(self.joins),
            "table_rows": dict(self.table_rows),
            "ambiguous_table_boundaries": [
                list(pair)
                for pair in self.ambiguous_table_boundaries[:MAX_REPORTED_BOUNDARIES]
            ],
            "input_elements": dict(self.input_elements),
            "input_characters": dict(self.input_characters),
            "page_characters": {
                str(page): dict(counts) for page, counts in self.page_characters.items()
            },
            "note_characters": dict(self.note_characters),
            "mixed_pages": [list(pair) for pair in sorted(self.mixed_pages)],
        }


@contextmanager
def collecting(report: AssemblyReport | None) -> Generator[None]:
    """Make ``report`` the destination for join and table decisions."""

    token = _ACTIVE.set(report)
    try:
        yield
    finally:
        _ACTIVE.reset(token)


def set_boundary(previous_page: int, page: int, *, in_notes: bool = False) -> None:
    """Attribute later decisions to one physical page boundary (1-based)."""

    report = _ACTIVE.get()
    if report is not None:
        report.boundary = (previous_page, page)
        report.in_notes = in_notes


def record_join(kind: str) -> None:
    """Count one text join by the separator it used."""

    report = _ACTIVE.get()
    if report is not None:
        report.joins[kind] += 1


def record_table_row(kind: str) -> None:
    """Count one split table row by how it was resolved."""

    report = _ACTIVE.get()
    if report is None:
        return
    report.table_rows[kind] += 1
    if kind != "ambiguous":
        report.input_elements["table_row"] -= 1
        if report.boundary is not None and not report.in_notes:
            # Each cell holds text of both pages now.
            report.mixed_pages.add(report.boundary)
    if (
        kind == "ambiguous"
        and report.boundary is not None
        and report.boundary not in report.ambiguous_table_boundaries
    ):
        report.ambiguous_table_boundaries.append(report.boundary)


def record_repeated(tag: Tag, *, in_notes: bool = False) -> None:
    """Leave out a heading that a page repeats and the document prints once."""

    report = _ACTIVE.get()
    if report is None:
        return
    characters = _character_counts(tag)
    report.input_characters.subtract(characters)
    report.input_elements.subtract(_element_counts(tag))
    if in_notes or report.in_notes:
        report.note_characters.subtract(characters)
    elif report.boundary is not None:
        report.page_characters[report.boundary[1]].subtract(characters)


def record_joined_note() -> None:
    """Count two halves of a note as one."""

    report = _ACTIVE.get()
    if report is not None:
        report.input_elements["note"] -= 1


def _element_counts(soup: BeautifulSoup | Tag) -> Counter[str]:
    counts: Counter[str] = Counter()
    for tag in (soup, *soup.find_all(True)):
        name = str(tag.name).casefold()
        if name in AUDITED_ELEMENTS:
            counts[name] += 1
        elif name == "tr" and tag.find(["td", "th"]) is not None:
            counts["table_row"] += 1
        if "footnote" in tag.get_attribute_list("class"):
            counts["note"] += 1
    return counts


def _character_counts(soup: BeautifulSoup | Tag) -> Counter[str]:
    counts: Counter[str] = Counter()
    for node in soup.find_all(string=True):
        if not _inside_note_label(node):
            counts.update(_compared_characters(node))
    return counts


def _compared_characters(node: NavigableString) -> list[str]:
    # Punctuation and spaces may change where pages are joined. Letters, marks,
    # digits and symbols must not.
    if isinstance(node, PreformattedString):
        return []
    return [
        character
        for character in unicodedata.normalize("NFC", str(node))
        if unicodedata.category(character)[0] in "LMNS"
    ]


def _places_of_losses(
    soup: BeautifulSoup, snapshot: Mapping[object, object], missing: Counter[str]
) -> tuple[list[int], int]:
    """Return the pages that lost characters, and how many the notes lost.

    Only characters that the whole document misses count, because a join may move
    some to the next page. Pages that share a table row are counted together, and
    named together.
    """

    pages = _mapping(snapshot.get("page_characters")) or {}
    expected = {
        page: Counter(dict(_counter_items(counts)))
        for page, counts in pages.items()
        if isinstance(page, str)
    }
    first_of = {page: page for page in expected}
    for previous, page in sorted(
        _boundary_pairs(snapshot.get("mixed_pages"), limit=None)
    ):
        if str(previous) in first_of and str(page) in first_of:
            first_of[str(page)] = first_of[str(previous)]
    remaining: defaultdict[str, Counter[str]] = defaultdict(Counter)
    for page, counts in expected.items():
        remaining[first_of[page]].update(counts)
    notes = Counter(dict(_counter_items(snapshot.get("note_characters"))))
    page = next(iter(expected), "")
    for node in soup.descendants:
        if isinstance(node, Tag):
            if "pagebreak" in node.get_attribute_list("class"):
                page = str(node.get("title") or "")
        elif isinstance(node, NavigableString) and not _inside_note_label(node):
            if node.find_parent("section", id="footnotes") is not None:
                notes.subtract(_compared_characters(node))
            elif page in first_of:
                remaining[first_of[page]].subtract(_compared_characters(node))
    return (
        [int(page) for page, first in first_of.items() if remaining[first] & missing],
        (notes & missing).total(),
    )


def _inside_note_label(node: NavigableString) -> bool:
    for parent in node.parents:
        if parent.name == "sup":
            return True
        classes = parent.get("class")
        names = classes if isinstance(classes, list) else str(classes or "").split()
        if _NOTE_LABEL_CLASSES.intersection(names):
            return True
    return False


def _spurious_seam_spaces(soup: BeautifulSoup) -> int:
    count = 0
    for marker in soup.find_all("span", class_="pagebreak"):
        before = marker.previous_sibling
        after = marker.next_sibling
        if (
            isinstance(before, NavigableString)
            and isinstance(after, NavigableString)
            and seam_whitespace_is_spurious(str(before), str(after))
        ):
            count += 1
    return count


def finish_assembly_report(
    inputs: object,
    canonical_html: str,
    reference_repairs: Iterable[tuple[str, int | None]] = (),
) -> dict[str, Any] | None:
    """Compare the canonical document with the submitted pages.

    ``reference_repairs`` names each repaired id or link and its physical page.

    Returns ``None`` when ``inputs`` is not a current snapshot, so retained
    executions and non-PDF documents keep their settings unchanged.
    """

    snapshot = _mapping(inputs)
    if snapshot is None or snapshot.get("version") != ASSEMBLY_REPORT_VERSION:
        return None
    soup = BeautifulSoup(canonical_html or "", "html.parser")
    output_elements = _element_counts(soup)
    output_characters = _character_counts(soup)
    input_elements = Counter(dict(_counter_items(snapshot.get("input_elements"))))
    input_characters = Counter(dict(_counter_items(snapshot.get("input_characters"))))

    lost_elements = {
        name: count - output_elements.get(name, 0)
        for name, count in sorted(input_elements.items())
        if count > output_elements.get(name, 0)
    }
    missing = input_characters - output_characters
    added = (output_characters - input_characters).total()
    pages_with_losses, missing_from_notes = (
        _places_of_losses(soup, snapshot, missing) if missing else ([], 0)
    )
    spurious_spaces = _spurious_seam_spaces(soup)
    table_rows = dict(_counter_items(snapshot.get("table_rows")))
    ambiguous = _boundary_pairs(snapshot.get("ambiguous_table_boundaries"))

    advisories: list[str] = []
    if lost_elements.keys() - STRUCTURES:
        advisories.append("inline_elements_lost")
    if lost_elements.keys() & STRUCTURES:
        advisories.append("rows_or_notes_lost")
    if table_rows.get("ambiguous"):
        advisories.append("table_row_continuation_ambiguous")
    if missing or added:
        advisories.append("text_changed_during_assembly")
    if spurious_spaces:
        advisories.append("space_inside_unspaced_text_at_page_join")
    repairs = [
        {"code": code, "page": page}
        for code, page in islice(reference_repairs, MAX_REPORTED_BOUNDARIES)
    ]
    if repairs:
        advisories.append("references_repaired")
    return {
        "version": ASSEMBLY_REPORT_VERSION,
        "status": "advisories" if advisories else "consistent",
        "advisories": advisories,
        "joins": dict(_counter_items(snapshot.get("joins"))),
        "table_rows": table_rows,
        "ambiguous_table_boundaries": ambiguous,
        "lost_elements": lost_elements,
        "characters": {
            "missing": missing.total(),
            "added": added,
            **(
                {"missing_from_notes": missing_from_notes} if missing_from_notes else {}
            ),
        },
        "pages_with_losses": pages_with_losses,
        "spurious_seam_spaces": spurious_spaces,
        **({"reference_repairs": repairs} if repairs else {}),
    }


def _mapping(value: object) -> Mapping[object, object] | None:
    if not isinstance(value, Mapping):
        return None
    return cast("Mapping[object, object]", value)


def _counter_items(value: object) -> list[tuple[str, int]]:
    mapping = _mapping(value)
    if mapping is None:
        return []
    return [
        (key, count)
        for key, count in mapping.items()
        if isinstance(key, str) and type(count) is int and count >= 0
    ]


def _boundary_pairs(
    value: object, limit: int | None = MAX_REPORTED_BOUNDARIES
) -> list[list[int]]:
    if not isinstance(value, list):
        return []
    pairs: list[list[int]] = []
    for item in cast("list[object]", value)[:limit]:
        if not isinstance(item, (list, tuple)):
            continue
        pair = cast("Sequence[object]", item)
        if len(pair) != 2:
            continue
        first, second = pair
        if type(first) is int and type(second) is int and first > 0 and second > 0:
            pairs.append([first, second])
    return pairs


def assembly_check_projection(report: object) -> dict[str, Any]:
    """Return the compact client view: status always, details only when set."""

    snapshot = _mapping(report)
    if snapshot is None:
        return {"status": "unavailable"}
    status = snapshot.get("status")
    projection: dict[str, Any] = {
        "status": status if status in {"consistent", "advisories"} else "unavailable"
    }
    advisories = snapshot.get("advisories")
    if isinstance(advisories, list) and advisories:
        projection["advisories"] = [
            str(item) for item in cast("list[object]", advisories)[:8]
        ]
    for key in (
        "lost_elements",
        "pages_with_losses",
        "ambiguous_table_boundaries",
        "reference_repairs",
    ):
        value = snapshot.get(key)
        if isinstance(value, list):
            value = cast("list[object]", value)[:MAX_REPORTED_BOUNDARIES]
        if value:
            projection[key] = value
    # Reports of earlier versions compared the letters only.
    for key in ("characters", "letters"):
        counts = _mapping(snapshot.get(key))
        if counts is not None and any(counts.values()):
            projection[key] = dict(counts)
    spaces = snapshot.get("spurious_seam_spaces")
    if type(spaces) is int and spaces:
        projection["spurious_seam_spaces"] = spaces
    if projection.get("advisories"):
        projection["review"] = (
            "Check the listed page boundaries with carlina_document_review_boundaries "
            "and the page images before export."
        )
    return projection
