"""Say what is wrong with a page that an agent submitted, and how to correct it.

Nothing here repeats text of the page: an element name, a code and fixed advice.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

_NOTE_PREFIX = "footnote input shape:"
_ELEMENT_RE = re.compile(r"unsupported element <([a-z][a-z0-9:_.-]{0,31})>", re.ASCII)
_CODE_RE = re.compile(r"[a-z][a-z0-9_-]{0,63}", re.ASCII)

# The beginning of a diagnostic: the field at fault, its code and the advice.
_BY_PREFIX: tuple[tuple[str, str, str, str], ...] = (
    (
        "blank declaration requires",
        "blank",
        "blank-requires-empty-html",
        (
            "A page marked as blank needs empty main_content and footnotes. Set blank to "
            "false if the page shows anything."
        ),
    ),
    (
        "blank declaration required",
        "blank",
        "blank-declaration-required",
        (
            "The page has no content. Set blank to true if the page is empty to the eye; "
            "otherwise transcribe it."
        ),
    ),
    (
        "required roots",
        "html",
        "semantic-roots",
        "Return one main_content followed by one footnotes, and nothing outside them.",
    ),
    (
        "unstructured text",
        "html",
        "unstructured-text",
        (
            "Put every text that stands directly in main_content or footnotes into an "
            "element such as p or h2."
        ),
    ),
    (
        "footnote reference",
        "html",
        "footnote-reference",
        "Each reference needs the id of a footnote on the same page as its target.",
    ),
    (
        "unsafe link",
        "html",
        "unsafe-link",
        "Remove links that run a script; keep their text.",
    ),
    (
        "duplicate id=",
        "html",
        "duplicate-id",
        "Give every element an id of its own.",
    ),
    (
        "unsupported element",
        "html",
        "unsupported-element",
        (
            "Use an element of the document vocabulary instead of the one named here. If "
            "the angle brackets are printed on the page, write &lt; and &gt;."
        ),
    ),
    (
        "terminal failure",
        "html",
        "terminal-model-response",
        "The answer was cut off or blocked. Submit the complete page.",
    ),
    (
        "empty",
        "html",
        "page-semantic-contract",
        (
            "The page has no HTML. Return main_content and footnotes, and set blank to "
            "true if the page is empty."
        ),
    ),
    (
        "blocked or",
        "html",
        "page-semantic-contract",
        (
            "The answer is a remark about a blocked or cut off answer. Return the page "
            "itself in main_content and footnotes."
        ),
    ),
    (
        "source grounding mismatch",
        "html",
        "text-layer-mismatch",
        (
            "The page has little in common with the text that the PDF holds for it. Check "
            "that this is the right page and that nothing is missing. If your "
            "transcription is right, submit it again unchanged."
        ),
    ),
    (
        "source extraction appears incomplete",
        "html",
        "text-layer-incomplete",
        (
            "The page is much shorter than the text that the PDF holds for it, and its "
            "end is missing. Add what is missing. If the page is complete, submit it "
            "again unchanged."
        ),
    ),
    (
        "picture without a place",
        "html",
        "picture-place",
        (
            "The src of every img gives the place of the picture on the page as "
            "[ymin, xmin, ymax, xmax], with four numbers from 0 to 1000 and not in "
            "pixels. The second pair is larger than the first."
        ),
    ),
    (
        "svg extraction",
        "html",
        "page-semantic-contract",
        (
            "SVG is not kept. Use the Mermaid diagram figure, or an img with the bounding "
            "box of the picture on the page."
        ),
    ),
)
_BY_CODE = {
    "list_invalid_child": "Only li may stand directly in ol or ul. Put text and "
    "nested lists into an li.",
    "list_invalid_start": "The start of an ol must be a whole number.",
    "list_invalid_type": "The type of an ol must be 1, a, A, i or I.",
    "list_item_without_list": "Put every li directly into an ol or a ul.",
    "list_invalid_value": "Only an li of an ol may have a value, and it must be a whole "
    "number.",
    "list-continuation-ordinal-conflict": "The number of the first item does not follow "
    "the list on the page before. Check both numbers, or leave out the continuation "
    "classes if this is a new list.",
    "list-continuation-style-conflict": "The list on the page before has another kind of "
    "numbering. Use the same type, or leave out the continuation classes if this is a "
    "new list.",
    "source_toc_contains_link": "Leave links out of the printed table of contents.",
    "source_toc_contains_list": "Leave ol and ul out of the printed table of contents.",
    "diagram-duplicate-id": "Give every diagram and label an id that the page uses only "
    "once.",
    "diagram-figure-id": "Give the diagram figure an id of letters, digits, _ and -.",
    "diagram-figure-structure": "A diagram figure holds one template, one set of labels, "
    "and at most a caption and a description.",
    "diagram-label-reference": "The template uses a label that has no paragraph. Add the "
    "label, or remove the placeholder.",
    "diagram-label-unused": "A label is never used in the template. Use it, or remove it.",
    "diagram-labels-invalid": "Each label is a p with plain text, and its id is the id "
    "of the figure, two hyphens and the key.",
    "diagram-limit": "The diagram is too large. Simplify it, or keep it as a picture with "
    "its bounding box.",
    "diagram-template-invalid": "The template is a pre with one code element that holds "
    "a supported Mermaid flowchart, with a placeholder for every label.",
}
_SOURCE_TOC_ADVICE = (
    "Leave out the printed table of contents as the extraction contract describes."
)
_DIAGRAM_ADVICE = (
    "Use the elements and classes of the diagram contract, or keep the diagram as a "
    "picture with its bounding box."
)
_GENERAL_ADVICE = "Check the page against the extraction contract."


def page_problem(diagnostics: Sequence[str]) -> tuple[str, dict[str, str]]:
    """Return the field at fault and what to tell the agent about it."""

    found = diagnostics[0] if diagnostics else ""
    lowered = found.casefold()
    if lowered.startswith(_NOTE_PREFIX):
        rule = found[len(_NOTE_PREFIX) :].strip()
        return "html", {"code": "footnote-input-shape", "hint": f"Notes: {rule}."}
    for prefix, field, code, hint in _BY_PREFIX:
        if lowered.startswith(prefix):
            problem = {"code": code, "hint": hint}
            if element := _ELEMENT_RE.match(lowered):
                problem["element"] = element[1]
            return field, problem
    if not _CODE_RE.fullmatch(found):
        return "html", {"code": "page-semantic-contract", "hint": _GENERAL_ADVICE}
    in_contents = found.startswith("source_toc_")
    code = "source-toc-contract" if in_contents else "page-semantic-contract"
    return "html", {"code": code, "detail": found, "hint": advice(found)}


def advice(code: str) -> str:
    """Return the sentence for one code of the page checks."""

    if code in _BY_CODE:
        return _BY_CODE[code]
    if code.startswith("source_toc_"):
        return _SOURCE_TOC_ADVICE
    return _DIAGRAM_ADVICE if code.startswith("diagram-") else _GENERAL_ADVICE


__all__ = ["advice", "page_problem"]
