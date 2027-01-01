"""Find a term in a text, for choosing what an agent is shown."""

from __future__ import annotations

import re
import unicodedata
from bisect import bisect_left
from collections.abc import Iterator
from functools import lru_cache
from typing import NamedTuple


def normalize_match(value: object) -> str:
    """In-memory matching only; stored digests keep unicode-casefold-v1 bytes."""
    if not isinstance(value, str):
        return ""
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


# Normalized (NFKC + casefold + whitespace) script ranges where words run
# without spaces. Lookup-only substring fallback applies here; spaced scripts
# and Hangul keep strict word boundaries (no morphology analyzer claimed).
_UNSPACED_SCRIPT_RANGES: tuple[tuple[int, int], ...] = (
    (0x3400, 0x4DBF),
    (0x4E00, 0x9FFF),
    (0xF900, 0xFAFF),
    (0x2E80, 0x2EFF),
    (0x2F800, 0x2FA1F),
    (0x20000, 0x2A6DF),
    (0x2A600, 0x2B73F),
    (0x2B740, 0x2B81F),
    (0x2B820, 0x2CEAF),
    (0x2CEB0, 0x2EBE0),
    (0x30000, 0x3134A),
    (0x3040, 0x309F),
    (0x30A0, 0x30FF),
    (0x31F0, 0x31FF),
    (0x0E00, 0x0E7F),
    (0x0E80, 0x0EFF),
    (0x1000, 0x109F),
    (0xAA60, 0xAA7F),
    (0xA9E0, 0xA9FE),
    (0x1780, 0x17FF),
    (0x19E0, 0x19FF),
)


def _has_unspaced_script(value: str) -> bool:
    for char in value:
        point = ord(char)
        for low, high in _UNSPACED_SCRIPT_RANGES:
            if low <= point <= high:
                return True
    return False


def contains_form(haystack_normalized: str, form: object) -> bool:
    """Word-boundary match, plus lookup-only substring for unspaced scripts.

    Short ASCII/spaced-script headwords never fire inside compounds (Rat does
    not match Beratung). Han (including supplementary ideographs),
    Hiragana/Katakana, Thai (likewise Lao/Myanmar/Khmer) also match as a plain
    substring of the normalized window text, because those scripts run without
    spaces and ``\\\\w`` boundaries would otherwise suppress every continuous
    occurrence. Hangul keeps strict boundaries: no morphology analyzer is
    claimed. This is a retrieval advisory for window assembly, not an
    automatic equivalence claim; exact anchored occurrence quotes still resolve
    by exact codepoint against the canonical source projection.
    """
    needle = normalize_match(form)
    if not needle or needle not in haystack_normalized:
        return False
    if (
        re.search(r"(?<!\w)" + re.escape(needle) + r"(?!\w)", haystack_normalized)
        is not None
    ):
        return True
    return _has_unspaced_script(needle)


# --- Words that inflect ---

# The last vowel of a word is the first letter that an ending replaces.
_VOWELS = frozenset(
    "aeiouy"
    "\u0430\u0435\u0438\u043e\u0443\u044b\u044d\u044e\u044f"  # Cyrillic
    "\u03b1\u03b5\u03b7\u03b9\u03bf\u03c5\u03c9"  # Greek
)
_ARABIC_ARTICLE = "\u0627\u0644"


class InflectedText:
    """A text in which terms and names are also found in another form.

    A list of terms has dictionary forms, where the text has "Gemeinden" or
    "Kafki". Without a dictionary of the language, words are compared by their
    beginnings and without accents. This may find a word too many, so it serves to
    choose what an agent is shown and never to judge a translation.
    """

    def __init__(self, text: str) -> None:
        self.text = normalize_match(text)
        self._plain = _without_accents(self.text)
        self._sequence = re.findall(r"\w+", self._plain)
        self._places: dict[str, list[int]] = {}
        for place, word in enumerate(self._sequence):
            self._places.setdefault(word, []).append(place)
        self._words = sorted(self._places)

    def has(self, form: str) -> bool:
        """Find a term or a whole name, with any ending on each of its words."""

        plain = _without_accents(normalize_match(form))
        if any(unicodedata.category(letter).startswith("M") for letter in plain):
            # Here vowels are marks, at which Python ends a word, so a single
            # consonant would count as one. An ending may follow the whole term.
            found = (
                plain in self._plain
                and re.search(rf"(?<!\w){re.escape(plain)}", self._plain) is not None
            )
        else:
            words = [_inflected(word) for word in re.findall(r"\w+", plain)]
            found = bool(words) and self._has_words(words)
        return found or contains_form(self.text, form)

    def has_part_of(self, name: str) -> bool:
        """Find a name by one of its words, as in "Kants Ethik" for Immanuel Kant.

        Of the short words, only the last one counts: "Rée", but not "von".
        """

        words = re.findall(r"\w+", _without_accents(normalize_match(name)))
        return any(
            self._has_words([form])
            for word in words
            if len(word) >= 4
            for form in (_inflected(word), _Word(word, _ANY_LENGTH))
        ) or (
            len(words) > 1
            and 2 <= len(words[-1]) < 4
            and self._has_words([_inflected(words[-1])])
        )

    def _has_words(self, words: list[_Word]) -> bool:
        """Find these words, one directly after the other."""

        first, *others = words
        if not all(word.stem in self._plain for word in words):
            return False
        size = len(words)
        return any(
            all(
                form.matches(word)
                for form, word in zip(
                    others, self._sequence[place + 1 : place + size], strict=True
                )
            )
            for found in self._forms(first)
            for place in self._places[found]
            if place + size <= len(self._sequence)
        )

    def _forms(self, word: _Word) -> Iterator[str]:
        start = 0 if word.inside else bisect_left(self._words, word.stem)
        for index in range(start, len(self._words)):
            found = self._words[index]
            if word.matches(found):
                yield found
            elif not word.inside and not found.startswith(word.stem):
                return


_ANY_LENGTH = 1_000


class _Word(NamedTuple):
    """The beginning that all forms of a word share, and how long they can be."""

    stem: str
    longest: int
    inside: bool = False

    def matches(self, word: str) -> bool:
        if self.inside:
            return self.stem in word
        return len(word) <= self.longest and word.startswith(self.stem)


@lru_cache(maxsize=8_192)
def _inflected(word: str) -> _Word:
    length = len(word)
    script = unicodedata.name(word[0], "").partition(" ")[0]
    if script in {"ARABIC", "HEBREW"}:
        # Articles, prepositions and "and" are written together with the word.
        stem = word.removeprefix(_ARABIC_ARTICLE) if length > 4 else word
        return _Word(stem, len(stem), inside=len(stem) > 2)
    if script == "HANGUL":
        # Particles follow a word without a space.
        return _Word(word, _ANY_LENGTH if length > 1 else length)
    if length < 3 or not word.isalpha():
        return _Word(word, length)
    stem = word
    if length > 5:
        stem = word[:-2]
    elif length > 3 and word[-1] in _VOWELS:
        stem = word[:-1]
    return _Word(stem, length + min(length - 1, 4))


def _without_accents(text: str) -> str:
    """Write "Häuser" and "Σωκράτης" without marks, which change with the form."""

    if text.isascii():
        return text
    return unicodedata.normalize(
        "NFC",
        "".join(
            letter
            for letter in unicodedata.normalize("NFD", text)
            if not _is_accent(unicodedata.combining(letter))
        ),
    )


def _is_accent(combining_class: int) -> bool:
    """Tell accents and the points of Hebrew and Arabic from letters in mark form."""

    return 10 <= combining_class <= 36 or combining_class >= 200
