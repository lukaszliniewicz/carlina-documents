"""Keep what an imported file holds, or say what was left out.

The document vocabulary has no forms, drawings, MathML or web pictures. This
pass rewrites what it can into that vocabulary before canonicalisation and
returns a repair for everything that does not arrive.
"""

from __future__ import annotations

import base64
import binascii
import codecs
import re
from collections.abc import Callable
from pathlib import Path
from urllib.parse import unquote

from bs4 import BeautifulSoup
from bs4.dammit import EncodingDetector, UnicodeDammit
from bs4.element import Tag

from carlina.core.semantic_html import split_url

from ....core.upload_paths import uploads_root
from ..reference_repair import ReferenceRepair, readable_excerpt
from .mathml import local_name, math_text, math_to_tex

_BOMS = (
    (codecs.BOM_UTF8, "utf-8-sig"),
    (codecs.BOM_UTF32_LE, "utf-32"),
    (codecs.BOM_UTF32_BE, "utf-32"),
    (codecs.BOM_UTF16_LE, "utf-16"),
    (codecs.BOM_UTF16_BE, "utf-16"),
)
# Browsers read these names as windows-1252, and files that use them expect it.
_WINDOWS_1252_ALIASES = frozenset({"ascii", "us-ascii", "iso-8859-1", "latin1"})
_UNREADABLE = (
    "The character set of this file could not be recognised. "
    "Save it as UTF-8 and import it again."
)
_UNWRAPPED = frozenset({"button", "form", "noscript"})
_EMBEDDED = frozenset(
    {
        "audio",
        "canvas",
        "embed",
        "iframe",
        "input",
        "object",
        "select",
        "textarea",
        "video",
    }
)
_SILENT_INPUTS = frozenset(
    {
        "button",
        "checkbox",
        "file",
        "hidden",
        "image",
        "password",
        "radio",
        "reset",
        "submit",
    }
)
_DRAWN = frozenset(
    {"circle", "ellipse", "line", "path", "polygon", "polyline", "rect", "text", "use"}
)
_DATA_IMAGE_RE = re.compile(
    r"data:image/(gif|jpeg|png|webp);base64,(.*)", re.IGNORECASE | re.DOTALL
)
MAX_IMPORT_IMAGE_BYTES = 25 * 1024 * 1024
# Makes new elements; the pass is given a body, which cannot.
_ELEMENTS = BeautifulSoup("", "html.parser")

StoreImage = Callable[[bytes, str], str]


def _strict(data: bytes, encoding: str) -> str | None:
    try:
        return data.decode(encoding)
    except LookupError, UnicodeError:
        return None


def decode_source(
    data: bytes, *, html: bool, hint: str | None = None
) -> tuple[str, str | None]:
    """Return the text, and the character set if it had to be guessed.

    No character is ever replaced: a file that cannot be read is refused.
    """

    for mark, encoding in _BOMS:
        if data.startswith(mark):
            text = _strict(data, encoding)
            if text is None:
                raise ValueError(_UNREADABLE)
            return text, None
    declared = (
        EncodingDetector.find_declared_encoding(data, is_html=True) if html else None
    )
    if declared and declared.lower() in _WINDOWS_1252_ALIASES:
        declared = "windows-1252"
    for encoding in (declared, "utf-8"):
        if encoding and (text := _strict(data, encoding)) is not None:
            return text, None
    if hint and (text := _strict(data, hint)) is not None:
        return text, hint
    detected = UnicodeDammit(data, is_html=html)
    text = detected.unicode_markup
    if text is None or detected.contains_replacement_characters or "\x00" in text:
        raise ValueError(_UNREADABLE)
    return text, str(detected.original_encoding)


def guessed_encoding(encoding: str | None) -> tuple[ReferenceRepair, ...]:
    if encoding is None:
        return ()
    return (ReferenceRepair("encoding_guessed", None, encoding),)


def _repair(repairs: list[ReferenceRepair], code: str, excerpt: str = "") -> None:
    repairs.append(ReferenceRepair(code, None, readable_excerpt(excerpt)))


def _replace_math(root: Tag, math: Tag, repairs: list[ReferenceRepair]) -> None:
    block = math.get("display") == "block" or math.get("mode") == "display"
    # Rendered pages repeat a formula as styled characters or as a picture.
    wrapper = math.parent
    while wrapper is not None and wrapper is not root:
        if wrapper.get_attribute_list("class")[:1] in (["katex"], ["mwe-math-element"]):
            for copy in wrapper.select(
                ".katex-html, img[class*=mwe-math-fallback-image]"
            ):
                copy.decompose()
            break
        wrapper = wrapper.parent
    tex = math_to_tex(math)
    if tex is None:
        text = math_text(math)
        _repair(repairs, "equation_unconverted", text)
    else:
        text = f"\\[{tex}\\]" if block else f"\\({tex}\\)"
    math.replace_with(text)


def _replace_drawing(drawing: Tag, repairs: list[ReferenceRepair]) -> None:
    """Keep the pictures and words of an SVG; most books only frame a plate in it."""

    nodes = drawing.find_all(True)
    title = next((node for node in nodes if local_name(node) == "title"), None)
    label = " ".join(title.get_text().split()) if title else ""
    kept: list[Tag | str] = []
    for node in nodes:
        if local_name(node) == "image":
            source = node.get("href") or node.get("xlink:href")
            image = _ELEMENTS.new_tag("img", attrs={"src": str(source or "")})
            if label:
                image["alt"] = label
            kept.append(image)
        elif local_name(node) in {"text", "foreignobject"} and not any(
            local_name(parent) == "foreignobject" for parent in node.parents
        ):
            kept.append(" ".join(node.get_text(" ").split()) + " ")
    if drawing.get("aria-hidden") != "true" and any(
        local_name(node) in _DRAWN for node in nodes
    ):
        _repair(repairs, "embedded_content_removed", label or "Drawing (SVG)")
    for node in kept:
        drawing.insert_before(node)
    drawing.decompose()


def _remove_embedded(tag: Tag, repairs: list[ReferenceRepair]) -> None:
    name = local_name(tag)
    if name == "input":
        # Only what was filled in says something; buttons and ticks do not.
        text = " ".join(str(tag.get("value") or "").split())
        kind = str(tag.get("type") or "text").strip().lower()
        if text and kind not in _SILENT_INPUTS:
            _repair(repairs, "embedded_content_removed", f"input {text}")
    elif name not in {"select", "textarea"} or tag.get_text(strip=True):
        source = str(tag.get("src") or tag.get("data") or "")
        _repair(repairs, "embedded_content_removed", f"{name} {source}".strip())
    # A fallback picture stands for what cannot be played or run.
    for image in tag.find_all("img"):
        tag.insert_before(image.extract())
    tag.decompose()


def prepare_content(root: Tag, repairs: list[ReferenceRepair]) -> None:
    """Rewrite formulas, drawings and form wrappers into document content."""

    for tag in list(root.find_all(True)):
        if tag.decomposed or tag.parent is None:
            continue
        name = local_name(tag)
        if name == "math":
            _replace_math(root, tag, repairs)
        elif name == "svg":
            _replace_drawing(tag, repairs)
        elif name in _EMBEDDED:
            _remove_embedded(tag, repairs)
    for tag in root.find_all(list(_UNWRAPPED)):
        tag.unwrap()


def _local_file(source: str, directory: Path) -> bool:
    """Whether the picture is a file that this document may show.

    Canonicalisation keeps only files in the folder of the owner. A picture
    anywhere else has to be named here, or it would vanish without a word.
    """

    parsed = split_url(source)
    if parsed is None:
        return False
    path = unquote(parsed.path)
    uploads = uploads_root().resolve()
    if path.startswith("/uploads/"):
        candidate = uploads / path.removeprefix("/uploads/")
    else:
        candidate = directory / path
    try:
        directory = directory.resolve()
        owned = directory
        if directory != uploads and directory.is_relative_to(uploads):
            owned = uploads / directory.relative_to(uploads).parts[0]
        candidate = candidate.resolve()
        return candidate.is_relative_to(owned) and candidate.is_file()
    except OSError, ValueError:
        return False


def _data_image(source: str, store: StoreImage) -> str | None:
    match = _DATA_IMAGE_RE.fullmatch(source)
    if match is None:
        return None
    try:
        data = base64.b64decode("".join(match[2].split()), validate=True)
    except binascii.Error, ValueError:
        return None
    if not data or len(data) > MAX_IMPORT_IMAGE_BYTES:
        return None
    kind = match[1].lower()
    return store(data, "jpg" if kind == "jpeg" else kind)


def settle_images(
    root: Tag,
    directory: Path,
    store: StoreImage,
    repairs: list[ReferenceRepair],
) -> None:
    """Give every picture a file of the document, or put a note in its place."""

    for image in root.find_all("img"):
        source = str(image.get("src") or "").strip()
        parsed = split_url(source)
        code = "image_missing"
        if source.lower().startswith("data:"):
            if stored := _data_image(source, store):
                image["src"] = stored
                continue
        elif parsed is not None and (
            parsed.scheme.lower() in {"http", "https"} or source.startswith("//")
        ):
            code = "remote_image_removed"
        elif (
            parsed is not None
            and not parsed.scheme
            and source
            and _local_file(source, directory)
        ):
            # A saved page may ask for "plate.png?v=1", which is still that file.
            image["src"] = re.split("[?#]", source, maxsplit=1)[0]
            continue
        if image.get("width") == "1" and image.get("height") == "1":
            # A tracking pixel of a saved web page shows nothing.
            image.decompose()
            continue
        alt = " ".join(str(image.get("alt") or "").split())
        inline = source.lower().startswith("data:")
        _repair(repairs, code, alt or ("" if inline else source))
        if image.get("alt") == "":
            # Marked as decoration: there is nothing to tell the reader.
            image.decompose()
            continue
        note = _ELEMENTS.new_tag("span")
        if image.get("id"):
            note["id"] = image["id"]
        note.string = f"[Image not included: {alt}]" if alt else "[Image not included]"
        image.replace_with(note)
