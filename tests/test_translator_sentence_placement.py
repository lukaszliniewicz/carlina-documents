"""A reworded sentence keeps its links, emphasis and notes at the right words."""

from __future__ import annotations

import random
import re
from importlib import import_module

import pytest

_ADDON = "iarf" + "_assistant.addons.translator."
_alignment = import_module(_ADDON + "sentence_alignment")
_placement = import_module(_ADDON + "sentence_placement")
TargetTextPart = import_module(_ADDON + "target_contract").TargetTextPart
BlockContractError = import_module(_ADDON + "block_contract").BlockContractError

_PIECE = re.compile(r"</?\w+/?>|\{[^}]*\}|[^<{]+")


def _parts(marked: str) -> list:
    """Read ``<em>`` as a mark and ``{1}`` as fixed text."""

    parts = []
    for number, piece in enumerate(_PIECE.findall(marked)):
        if piece[0] == "{":
            part = TargetTextPart(kind="literal", literal_slot_id=f"slot-{number}")
            parts.append(_placement.MarkedPart(part, piece[1:-1], "literal"))
        elif piece[0] == "<":
            role = (
                "close" if piece[1] == "/" else "single" if piece[-2] == "/" else "open"
            )
            part = TargetTextPart(kind="token", token_id=f"token-{number}")
            parts.append(_placement.MarkedPart(part, "", role))
        else:
            part = TargetTextPart(kind="text", text=piece)
            parts.append(_placement.MarkedPart(part, piece, "text"))
    return parts


def _reword(marked: str, wording: str, sentence: str | None = None) -> str:
    parts = _parts(marked)
    shown = {
        item.part.token_id or item.part.literal_slot_id: piece
        for item, piece in zip(parts, _PIECE.findall(marked), strict=True)
    }
    plain = "".join(item.text for item in parts)
    sentence = sentence or plain
    start = plain.index(sentence)
    placed = _placement.place_sentence(
        parts,
        start,
        start + len(sentence),
        wording,
        _alignment._sentence_edit_opcodes,
    )
    return "".join(
        part.text
        if part.kind == "text"
        else shown[part.token_id or part.literal_slot_id]
        for part in placed
    )


TITLE = "Czyta\u0142 <a>Eneid\u0119</a> codziennie."


@pytest.mark.parametrize(
    ("marked", "expected"),
    [
        # The marked words move.
        (TITLE, "Czyta\u0142 codziennie <a>Eneid\u0119</a>."),
        (TITLE, "<a>Eneid\u0119</a> czyta\u0142 codziennie."),
        (
            "W <em>Byciu i czasie</em> Heidegger pyta o bycie.",
            "Heidegger pyta o bycie w <em>Byciu i czasie</em>.",
        ),
        ("<em>Zawsze</em> tam chodzi\u0142.", "Chodzi\u0142 tam <em>zawsze</em>."),
        # The marked words change where they stand.
        (TITLE, "Czyta\u0142 <a>Iliad\u0119</a> codziennie."),
        (TITLE, "Czytywa\u0142 <a>Iliad\u0119</a> codziennie."),
        ("<em>Tak</em>!", "<em>Nie</em>!"),
        (
            "To <em>jedyny</em> pow\u00f3d.",
            "To <em>najlepszy i jedynie s\u0142uszny</em> pow\u00f3d.",
        ),
        # A note number never joins another number.
        (
            "Zmar\u0142 w Rzymie<a>{1}</a>, gdzie mieszka\u0142.",
            "Zmar\u0142 w Rzymie w 1912 r.<a>{1}</a> Tam mieszka\u0142.",
        ),
        (
            "Zmar\u0142 w Rzymie<a>{1}</a>, gdzie mieszka\u0142.",
            "Zmar\u0142 w Rzymie<a>{1}</a> i mia\u0142 1 syna, gdzie mieszka\u0142.",
        ),
        # A word may end in a number, but the number of a note is no part of it.
        ("See <a>Book</a> today.", "See <a>Book2</a> today."),
        ("See <a><em>Book</em></a> today.", "See <a><em>Book2</em></a> today."),
        ("A <em>word</em>.<a>{1}</a>", "A <em>word</em><a>{1}</a>."),
        ("It has 5 m<sup>2</sup> now.", "It has 5 km<sup>2</sup> now."),
        # Fixed text stays whole while everything around it changes.
        (
            "Traktat {De anima} szczeg\u00f3\u0142owo wyja\u015bnia nauk\u0119 o duszy.",
            "Nauk\u0119 o duszy szczeg\u00f3\u0142owo wyja\u015bnia traktat {De anima}.",
        ),
        # Fixed text keeps its place when a mark holds the same words.
        ("Read <em>Book</em> and {Book}.", "Read <em>Novel</em> and {Book}."),
        (
            "Read <em>Book</em> and <a>the {Book} shop</a>.",
            "Read <em>Novel</em> and <a>the {Book} store</a>.",
        ),
        # The same words elsewhere are not the marked ones.
        ("He <a>ran</a> then ran home.", "He <a>walked</a> then ran home."),
        ("He ran then <a>ran</a> home.", "He ran then <a>walked</a> home."),
        # Nested marks, a mark on part of a word, and a script without spaces.
        (
            "Zob. <a>tom <em>drugi</em></a>, s. 5.",
            "Na s. 5 zob. <a>tom <em>drugi</em></a>.",
        ),
        ("Das ist un<em>m\u00f6glich</em> so.", "So ist das un<em>m\u00f6glich</em>."),
        (
            "\u5f7c\u306f<em>\u8ad6\u8a9e</em>\u3092\u8aad\u3080\u3002",
            "\u6bce\u65e5<em>\u8ad6\u8a9e</em>\u3092\u5f7c\u306f\u8aad\u3080\u3002",
        ),
        # A line break keeps the words on its sides.
        ("Ada Nowak<br/>ul. D\u0142uga 5", "Ada Nowak<br/>ul. Kr\u00f3tka 5"),
    ],
)
def test_marks_follow_their_words(marked, expected):
    assert _reword(marked, re.sub(r"<[^>]*>|[{}]", "", expected)) == expected


@pytest.mark.parametrize(
    ("marked", "wording", "code"),
    [
        # The marked words are gone.
        (TITLE, "Czyta\u0142 codziennie.", "formatting"),
        ("To <em>jedyny</em> pow\u00f3d.", "Jest tylko jeden.", "formatting"),
        ("Ada Nowak<br/>ul. D\u0142uga 5", "Ada Kowalska, Warszawa", "formatting"),
        # Two marks changed places.
        ("<a>Jan</a> i <em>Ewa</em> szli.", "Ewa i Jan szli.", "formatting"),
        # Both places are as good as the other.
        ("Tu <em>nie</em>.", "I nie tam, i nie tam.", "ambiguous"),
        # Fixed text is missing, or only part of another number.
        ("Rok{1}.", "Rok 1912.", "protected-text"),
    ],
)
def test_a_mark_without_a_clear_place_is_refused(marked, wording, code):
    with pytest.raises(BlockContractError, match=f"sentence-edit-{code}"):
        _reword(marked, wording)


def test_only_the_chosen_sentence_changes():
    marked = "<em>Raz. Dwa <a>trzy</a>. Cztery</em> pi\u0119\u0107."
    assert (
        _reword(marked, " Trzy, dwa.", " Dwa trzy.")
        == "<em>Raz. <a>Trzy</a>, dwa. Cztery</em> pi\u0119\u0107."
    )
    # The emphasis begins in this sentence and goes on in the next.
    marked = "Jeden <em>dwa. Trzy</em> cztery."
    assert _reword(marked, "Raz dwa.", "Jeden dwa.") == "Raz <em>dwa. Trzy</em> cztery."


def test_no_edit_empties_a_mark_or_cuts_a_word():
    chance = random.Random(7)
    vocabulary = ["jeden", "dwa", "trzy", "cztery", "12", "pi\u0119\u0107"]
    accepted = 0
    for _ in range(3_000):
        words = [chance.choice(vocabulary) for _ in range(6)]
        first = chance.randrange(6)
        last = chance.randrange(first, 6)
        marked = list(words)
        marked[first] = "<em>" + marked[first]
        marked[last] += "</em>"
        new = list(words)
        for _ in range(chance.randrange(1, 4)):
            new[chance.randrange(len(new))] = chance.choice([*vocabulary, "nowy"])
        if chance.random() < 0.3:
            chance.shuffle(new)
        wording = " ".join(new) + "."
        try:
            result = _reword(" ".join(marked) + ".", wording)
        except BlockContractError:
            continue
        accepted += 1
        assert re.sub("<[^>]*>", "", result) == wording
        before, inside, after = re.split("</?em>", result)
        assert inside.strip()
        assert not re.search(r"\w$", before)
        assert not re.search(r"^\w", after)
    assert accepted > 1_500
