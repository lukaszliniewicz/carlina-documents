"""Which pages of a PDF a run reads.

Two stored options decide it. ``page_range`` is text as a person enters it,
with pages counted from 1. ``excluded_pages`` holds indexes counted from 0.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping
from contextlib import suppress
from typing import cast

_DASHES = dict.fromkeys(map(ord, "\u2010\u2011\u2012\u2013\u2014\u2015\u2212"), "-")
_PAGES_RE = re.compile(r"(\d{1,9})(?:\s*-\s*(\d{1,9}))?")
_MAX_LISTED_PAGE = 100_000


PAGE_SIDES_SETTING = "crop_sides_policy"
_PAGE_SIDES_VERSION = "counts-excluded-v1"


class PageSelectionError(ValueError):
    """A page selection that does not say which pages to read."""


def parse_page_range(value: object, total_pages: int) -> set[int]:
    """Read a stored range as page indexes, and the whole document if it has none.

    A run that has begun must keep the pages it began with, so this never fails
    and passes over what it cannot read. ``checked_page_range`` refuses that
    when the range is entered.
    """

    pages: set[int] = set()
    for part in str(value or "").split(","):
        try:
            numbers = [int(number) for number in part.split("-")]
        except ValueError:
            continue
        if len(numbers) <= 2:
            pages.update(range(max(1, numbers[0]) - 1, min(total_pages, numbers[-1])))
    return pages or set(range(total_pages))


def _items(value: object) -> list[object]:
    if isinstance(value, (list, tuple, set)):
        return list(cast("Iterable[object]", value))
    return [] if value is None else list(str(value).split(","))


def parse_page_indexes(value: object) -> list[int]:
    """Read stored page indexes, which are counted from 0."""

    indexes: set[int] = set()
    for item in _items(value):
        with suppress(ValueError):
            indexes.add(int(str(item)))
    return sorted(index for index in indexes if index >= 0)


def _entered_pages(value: object, field: str) -> tuple[str, list[range]]:
    text = unicodedata.normalize("NFKC", str(value or "")).translate(_DASHES).strip()
    spans: list[range] = []
    for part in filter(None, map(str.strip, text.split(","))):
        match = _PAGES_RE.fullmatch(part)
        first, last = (int(match[1]), int(match[2] or match[1])) if match else (0, 0)
        if not 1 <= first <= last:
            raise PageSelectionError(
                f'{field}: "{part[:40]}" is not a page or a range of pages. Pages '
                'are counted from 1, for example "1-5, 8".'
            )
        spans.append(range(first - 1, last))
    if text and not spans:
        raise PageSelectionError(f'{field}: "{text[:40]}" names no page.')
    return text, spans


def checked_page_range(value: object) -> str:
    """Return an entered page range with plain hyphens, or refuse it."""

    return _entered_pages(value, "page_range")[0]


def page_indexes_from_numbers(value: object, field: str) -> list[int]:
    """Turn entered page numbers, counted from 1, into the stored indexes."""

    _text, spans = _entered_pages(",".join(map(str, _items(value))), field)
    if any(span.stop > _MAX_LISTED_PAGE for span in spans):
        raise PageSelectionError(f"{field}: no PDF has that many pages.")
    return sorted({index for span in spans for index in span})


def selected_pages(options: Mapping[str, object], total_pages: int) -> list[int]:
    """Return the indexes of the pages to read, or refuse the selection."""

    _text, spans = _entered_pages(options.get("page_range"), "page_range")
    excluded = parse_page_indexes(options.get("excluded_pages"))
    missing = [span.start for span in spans if span.start >= total_pages]
    missing += [index for index in excluded if index >= total_pages]
    if missing:
        raise PageSelectionError(
            f"There is no page {missing[0] + 1}: this PDF has {total_pages} page(s)."
        )
    pages = parse_page_range(checked_page_range(options.get("page_range")), total_pages)
    included = sorted(pages.difference(excluded))
    if not included:
        raise PageSelectionError("Every chosen page is excluded, so none is left.")
    return included


def keep_page_sides(settings: dict[str, object]) -> None:
    """Note at the start of a run that its sides count the excluded pages too.

    A run from before this rule keeps the sides that its saved pages were cut by.
    """

    if not _has_saved_pages(settings.get("pdf_state")):
        settings[PAGE_SIDES_SETTING] = _PAGE_SIDES_VERSION


def counts_excluded_pages(settings: Mapping[str, object], state: object) -> bool:
    """Say whether an excluded page takes a side, for the run with this state."""

    return PAGE_SIDES_SETTING in settings or not _has_saved_pages(state)


def _has_saved_pages(state: object) -> bool:
    if not isinstance(state, Mapping):
        return False
    parts = cast("Mapping[str, object]", state).get("html_parts")
    return any(part is not None for part in _items(parts))


def crop_sides(
    pages: Iterable[int], included: Iterable[int], first_side: str
) -> dict[int, str]:
    """Say which pages lie left and right, counting the excluded ones as well.

    The book was scanned with them, so leaving one out turns no other page.
    """

    wanted = set(included)
    sides = ("left", "right") if first_side == "left" else ("right", "left")
    return {
        page: sides[place % 2]
        for place, page in enumerate(sorted(pages))
        if page in wanted
    }


__all__ = [
    "PageSelectionError",
    "checked_page_range",
    "counts_excluded_pages",
    "crop_sides",
    "keep_page_sides",
    "page_indexes_from_numbers",
    "parse_page_indexes",
    "parse_page_range",
    "selected_pages",
]
