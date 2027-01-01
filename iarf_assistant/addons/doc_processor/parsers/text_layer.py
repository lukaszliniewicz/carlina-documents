"""Compare an extracted page with the text that the PDF itself holds.

The page image is what counts. The text layer is evidence: it tells when an
answer belongs to another page or stops half-way. It can also be garbled, in the
wrong script, or full of labels from a map, and then it must not refuse a page.
"""

from __future__ import annotations

import html as html_lib
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass

from bs4 import BeautifulSoup

from carlina.core.language import is_unspaced_character
from carlina.core.semantic_images import (
    IMAGE_ALT_CLASS,
    IMAGE_DESCRIPTION_CLASS,
    IMAGE_DESCRIPTION_LINK_CLASS,
)

from ..image_crops import picture_box
from .semantic_validation import SemanticValidationResult

# The metric that lists the accepted pages which differ from the text layer.
TEXT_LAYER_DIFFERENCES = "text_layer_differences"
_MIN_SOURCE_TOKENS = 40
_MIN_BAG_OVERLAP = 0.35
_MIN_SEQUENCE_OVERLAP = 0.15
_MIN_SOURCE_COVERAGE = 0.72
_MIN_OUTPUT_SOURCE_RATIO = 0.80
_TAIL_TOKENS = 48
_MIN_TAIL_SEQUENCE_OVERLAP = 0.10
# In languages with Latin letters, more than a third of them are vowels. In text
# that comes out of a broken font, a quarter at most look like vowels.
_MIN_LATIN_VOWELS = 0.30
_MIN_REPEATED = 0.8
_SCRIPTS_OF_THEIR_OWN = frozenset({"THAI", "LAO", "MYANMAR", "KHMER", "TIBETAN", "YI"})
_WORD = r"[^\W_]+"
_PAGE = (0.0, 0.0, 1000.0, 1000.0)
_SQUARES = 40
_DESCRIPTIONS = ", ".join(
    f".{name}"
    for name in (IMAGE_ALT_CLASS, IMAGE_DESCRIPTION_CLASS, IMAGE_DESCRIPTION_LINK_CLASS)
)


@dataclass(frozen=True)
class _Page:
    text: str
    # The share of the page that its pictures cover, from 0 to 1.
    pictures: float


def validate_extraction_grounding(
    source_text: str | None,
    normalized_html: str,
    *,
    allow_expected_source_omissions: bool = False,
    allow_empty_output: bool = False,
) -> SemanticValidationResult:
    """Object to a page that has little in common with a usable text layer.

    The thresholds come in pairs. They leave room for repaired hyphens, other
    spaces, running heads that were left out, and corrected recognition errors.
    """

    source = comparable_tokens(source_text)
    if len(source) < _MIN_SOURCE_TOKENS:
        return SemanticValidationResult(True)
    page = _read_page(normalized_html)
    output = comparable_tokens(page.text)
    # Labels inside a picture belong to the picture and are not expected here.
    expected = len(source) * (1 - page.pictures)
    if not output:
        if allow_empty_output or expected < _MIN_SOURCE_TOKENS:
            return SemanticValidationResult(True)
        return SemanticValidationResult(
            False, ("source grounding mismatch (output contains no comparable text)",)
        )
    if not _usable(source_text or "", page.text):
        return SemanticValidationResult(True)

    shared = _shared(source, output)
    if shared / min(len(source), len(output)) < _MIN_BAG_OVERLAP:
        # Some files hold Hebrew or Arabic from left to right.
        lines = (source_text or "").splitlines()
        backwards = comparable_tokens("\n".join(line[::-1] for line in lines))
        if _shared(backwards, output) > shared:
            source, shared = backwards, _shared(backwards, output)
    bag = shared / min(len(source), len(output))
    sequence = _sequence_overlap(source, output)
    if bag < _MIN_BAG_OVERLAP and sequence < _MIN_SEQUENCE_OVERLAP:
        return SemanticValidationResult(
            False,
            (f"source grounding mismatch (bag={bag:.3f}, sequence={sequence:.3f})",),
        )

    # The shorter side decides above, so a page that stops half-way still agrees.
    if allow_expected_source_omissions or not expected:
        return SemanticValidationResult(True)
    coverage = shared / expected
    length = len(output) / expected
    tail = _sequence_overlap(source[-_TAIL_TOKENS:], output[-_TAIL_TOKENS:])
    if (
        coverage < _MIN_SOURCE_COVERAGE
        and length < _MIN_OUTPUT_SOURCE_RATIO
        and tail < _MIN_TAIL_SEQUENCE_OVERLAP
    ):
        return SemanticValidationResult(
            False,
            (
                "source extraction appears incomplete "
                f"(coverage={coverage:.3f}, length={length:.3f}, tail={tail:.3f})",
            ),
        )
    return SemanticValidationResult(True)


def same_transcription(first_html: str, second_html: str) -> bool:
    """Say whether two answers for a page read the same words and numbers from it."""

    texts = [_read_page(answer).text for answer in (first_html, second_html)]
    first, second = (comparable_tokens(text, shortest=1) for text in texts)
    if not first and not second:
        return texts[0].split() == texts[1].split()
    # A table can differ in every figure and still share most of its words.
    figures = [
        [token for token in tokens if any(map(str.isdigit, token))]
        for tokens in (first, second)
    ]
    return all(
        _shared(one, other) >= _MIN_REPEATED * max(len(one), len(other))
        for one, other in ((first, second), figures)
    )


def comparable_tokens(value: object, *, shortest: int = 3) -> list[str]:
    """Return the longer words, and pairs of characters where no spaces are used."""

    text = html_lib.unescape(str(value or ""))
    text = unicodedata.normalize("NFKC", text).replace("\u00ad", "")
    text = re.sub(r"(?<=\w)-\s*\n\s*(?=\w)", "", text).casefold()
    unspaced = "".join(filter(_is_unspaced_letter, sorted(set(text))))
    if not unspaced:
        return [word for word in re.findall(_WORD, text) if len(word) >= shortest]
    # A line ends anywhere in these scripts, so its end says nothing.
    kind = f"[{re.escape(unspaced)}]"
    text = re.sub(rf"(?<={kind})\s+(?={kind})", "", text)
    tokens: list[str] = []
    for run in re.findall(rf"{kind}+|(?:(?!{kind})[^\W_])+", text):
        if run[0] in unspaced:
            tokens.extend(run[at : at + 2] for at in range(len(run) - 1))
        elif len(run) >= shortest:
            tokens.append(run)
    return tokens


def _is_unspaced_letter(character: str) -> bool:
    return (
        is_unspaced_character(character) and unicodedata.category(character)[0] in "LMN"
    )


def _read_page(page_html: str) -> _Page:
    soup = BeautifulSoup(page_html or "", "html.parser")
    for description in soup.select(_DESCRIPTIONS):
        if not description.decomposed:
            description.decompose()
    # Pictures can overlap, so squares of the page are counted and not areas.
    covered: set[tuple[int, int]] = set()
    for image in soup.find_all("img"):
        top, left, bottom, right = picture_box(str(image.get("src") or "")) or _PAGE
        covered.update(
            (row, column)
            for row in range(_squares(top), _squares(bottom))
            for column in range(_squares(left), _squares(right))
        )
    return _Page(soup.get_text(" "), len(covered) / _SQUARES**2)


def _squares(place: float) -> int:
    return round(place * _SQUARES / 1000)


def _usable(source_text: str, output_text: str) -> bool:
    """Say whether the text layer is readable text in the script of the answer."""

    script = _script(source_text)
    if script != _script(output_text):
        return False
    if script != "LATIN":
        return True
    plain = unicodedata.normalize("NFKD", source_text.casefold())
    letters = Counter(character for character in plain if "a" <= character <= "z")
    vowels = sum(letters[vowel] for vowel in "aeiouy")
    return vowels >= _MIN_LATIN_VOWELS * letters.total()


def _script(text: str) -> str:
    """Return the script of most letters, by the names that Unicode gives them."""

    found: Counter[str] = Counter()
    for character, count in Counter(unicodedata.normalize("NFKC", text)).items():
        if character.isalpha() or _is_unspaced_letter(character):
            name = unicodedata.name(character, "").split(" ")[0]
            # Japanese and Chinese mix several kinds of characters.
            mixed = _is_unspaced_letter(character) and name not in _SCRIPTS_OF_THEIR_OWN
            found["EAST ASIAN" if mixed else name] += count
    return found.most_common(1)[0][0] if found else ""


def _shared(first: list[str], second: list[str]) -> int:
    return (Counter(first) & Counter(second)).total()


def _sequence_overlap(first: list[str], second: list[str]) -> float:
    left = Counter(zip(first, first[1:], first[2:], strict=False))
    right = Counter(zip(second, second[1:], second[2:], strict=False))
    shorter = min(left.total(), right.total())
    return (left & right).total() / shorter if shorter else 0.0


__all__ = [
    "TEXT_LAYER_DIFFERENCES",
    "comparable_tokens",
    "same_transcription",
    "validate_extraction_grounding",
]
