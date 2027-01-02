"""Turn the common presentation MathML of imported books into TeX."""

from __future__ import annotations

import re

from bs4.element import NavigableString, Tag

_TEX_ANNOTATIONS = {"application/x-tex", "application/tex", "tex"}
_ESCAPES = str.maketrans(
    {
        "\\": "\\backslash ",
        "{": "\\{",
        "}": "\\}",
        "#": "\\#",
        "$": "\\$",
        "%": "\\%",
        "&": "\\&",
        "_": "\\_",
        "^": "\\hat{}",
        "~": "\\sim ",
        # The invisible operators of MathML say nothing in TeX.
        "\u2061": "",
        "\u2062": "",
        "\u2063": "",
        "\u2064": "",
    }
)
_VARIANTS = {
    "normal": "mathrm",
    "bold": "mathbf",
    "italic": "mathit",
    "bold-italic": "boldsymbol",
    "double-struck": "mathbb",
    "script": "mathcal",
    "fraktur": "mathfrak",
    "sans-serif": "mathsf",
    "monospace": "mathtt",
}
_LARGE_OPERATORS = frozenset("\u2211\u220f\u222b\u222c\u222e\u22c3\u22c2")
_GROUPS = frozenset({"math", "mrow", "mstyle", "mpadded", "semantics", "merror", "mtd"})
# Where a typeface can be named for what is inside.
_STYLED = frozenset({"math", "mstyle", "mi", "mn"})


class _Unsupported(Exception):
    pass


def local_name(tag: Tag) -> str:
    return tag.name.rpartition(":")[2].lower()


def _children(tag: Tag) -> list[Tag]:
    return [
        child
        for child in tag.children
        if isinstance(child, Tag) and not local_name(child).startswith("annotation")
    ]


def _token(tag: Tag) -> str:
    return " ".join(tag.get_text().split()).translate(_ESCAPES)


def _symbol(tag: Tag) -> str:
    """Convert a letter or number, whose typeface can be part of its meaning."""

    text = _token(tag)
    variant = next(
        (
            str(holder["mathvariant"]).strip().lower()
            for holder in (tag, *tag.parents)
            if holder.has_attr("mathvariant") and local_name(holder) in _STYLED
        ),
        "",
    )
    if not variant:
        several = local_name(tag) == "mi" and len(text) > 1 and text.isalpha()
        variant = "normal" if several else ""
    if not text or not variant or (variant == "italic" and len(text) == 1):
        return text
    if variant not in _VARIANTS:
        raise _Unsupported(variant)
    return f"\\{_VARIANTS[variant]}{{{text}}}"


def _has_no_bar(fraction: Tag) -> bool:
    thickness = str(fraction.get("linethickness") or "").strip().lower()
    return (
        re.fullmatch(r"0*\.?0*(?:[a-z]+|%)?", thickness) is not None
        and "0" in thickness
    )


def _row(tag: Tag) -> str:
    return "".join(_convert(child) for child in _children(tag))


def _arguments(tag: Tag, count: int) -> list[str]:
    children = _children(tag)
    if len(children) != count:
        raise _Unsupported(tag.name)
    return [_convert(child) for child in children]


def _scripts(tag: Tag) -> str:
    name = local_name(tag)
    if name in {"msup", "msub"}:
        base, script = _arguments(tag, 2)
        return f"{{{base}}}{'^' if name == 'msup' else '_'}{{{script}}}"
    if name == "msubsup":
        base, below, above = _arguments(tag, 3)
        return f"{{{base}}}_{{{below}}}^{{{above}}}"
    parts = _arguments(tag, 3 if name == "munderover" else 2)
    base, first = parts[0], parts[1]
    if base.strip() in _LARGE_OPERATORS:
        if name == "mover":
            return f"{base}^{{{first}}}"
        above = f"^{{{parts[2]}}}" if name == "munderover" else ""
        return f"{base}_{{{first}}}{above}"
    if name == "mover":
        return f"\\overset{{{first}}}{{{base}}}"
    below = f"\\underset{{{first}}}{{{base}}}"
    return f"\\overset{{{parts[2]}}}{{{below}}}" if name == "munderover" else below


def _fenced(tag: Tag) -> str:
    opening = str(tag.get("open", "(")).translate(_ESCAPES)
    closing = str(tag.get("close", ")")).translate(_ESCAPES)
    separators = "".join(str(tag.get("separators", ",")).split())
    parts = [_convert(child) for child in _children(tag)]
    body = "".join(
        part
        if index == 0 or not separators
        else separators[min(index, len(separators)) - 1].translate(_ESCAPES) + part
        for index, part in enumerate(parts)
    )
    return f"{opening}{body}{closing}"


def _convert(tag: Tag) -> str:
    name = local_name(tag)
    if name in {"mi", "mn"}:
        return _symbol(tag)
    if name == "mo":
        return _token(tag)
    if name in {"mtext", "ms"}:
        return f"\\text{{{_token(tag)}}}"
    if name == "mspace":
        return "\\ "
    if name == "mphantom":
        return ""
    if name in _GROUPS:
        return _row(tag)
    if name == "mfrac":
        numerator, denominator = _arguments(tag, 2)
        if _has_no_bar(tag):
            # Two lines without a bar, as in a binomial coefficient.
            return f"\\begin{{matrix}}{numerator} \\\\ {denominator}\\end{{matrix}}"
        return f"\\frac{{{numerator}}}{{{denominator}}}"
    if name == "msqrt":
        return f"\\sqrt{{{_row(tag)}}}"
    if name == "mroot":
        radicand, degree = _arguments(tag, 2)
        return f"\\sqrt[{degree}]{{{radicand}}}"
    if name in {"msup", "msub", "msubsup", "mover", "munder", "munderover"}:
        return _scripts(tag)
    if name == "mfenced":
        return _fenced(tag)
    if name == "mtable":
        rows = (
            " & ".join(_convert(cell) for cell in _children(row))
            for row in _children(tag)
        )
        return "\\begin{matrix}" + " \\\\ ".join(rows) + "\\end{matrix}"
    if name == "mtr":
        raise _Unsupported("a table row outside a table")
    raise _Unsupported(tag.name)


def math_to_tex(math: Tag) -> str | None:
    """Return the TeX of one ``<math>`` element, or ``None`` if it has none."""

    for node in math.find_all(True):
        if (
            local_name(node) == "annotation"
            and str(node.get("encoding", "")).strip().lower() in _TEX_ANNOTATIONS
            and (source := node.get_text().strip())
        ):
            return source
    # Some tools put TeX into ``alttext``, and others a sentence to be read aloud.
    alternative = str(math.get("alttext") or "").strip()
    if any(mark in alternative for mark in "\\^_{"):
        return alternative
    try:
        return _convert(math).strip() or None
    except _Unsupported, RecursionError:
        # Nested too deeply to be a formula that anybody wrote.
        return None


def math_text(math: Tag) -> str:
    """Return the characters a reader sees, without the annotations."""

    strings = (
        str(node)
        for node in math.find_all(string=True)
        if type(node) is NavigableString
        and not any(
            local_name(parent).startswith("annotation") for parent in node.parents
        )
    )
    return " ".join(" ".join(strings).split())
