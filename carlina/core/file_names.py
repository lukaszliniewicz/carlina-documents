"""File names that are safe to store and to send, in any script."""

from __future__ import annotations

import re
import unicodedata
from pathlib import PurePosixPath
from urllib.parse import quote

from werkzeug.utils import secure_filename

# A file system allows 255 bytes, and a temporary name adds a job id and a suffix.
_MAX_BYTES = 180
_WINDOWS_DEVICE_RE = re.compile(
    r"(?:con|prn|aux|nul|(?:com|lpt)[\d\u00b9\u00b2\u00b3])(?:\.|$)", re.IGNORECASE
)


def _is_kept(character: str) -> bool:
    return character in "._-" or unicodedata.category(character)[0] in "LMN"


def _shortened(name: str) -> str:
    return name.encode()[:_MAX_BYTES].decode(errors="ignore")


def safe_stem(name: object, fallback: str) -> str:
    """Return a name without its extension for a file to create.

    A name in plain ASCII comes out as ``secure_filename`` makes it.
    """

    text = unicodedata.normalize("NFC", str(name or ""))
    if text.isascii():
        text = secure_filename(text)
    else:
        words = "".join(
            " " if character in "/\\" else character
            for character in text
            if character in "/\\" or character.isspace() or _is_kept(character)
        ).split()
        text = "_".join(words).strip("._")
    text = _shortened(text) or fallback
    return f"_{text}" if _WINDOWS_DEVICE_RE.match(text) else text


def is_safe_file_name(name: str) -> bool:
    """Say whether a recorded name could come from the functions above."""

    return 0 < len(name.encode(errors="replace")) <= 255 and all(map(_is_kept, name))


def stored_file_name(name: object) -> str:
    """Return a safe name for the stored copy of a document, with its extension."""

    path = PurePosixPath(str(name or "").replace("\\", "/").strip())
    plain = secure_filename(path.name) if path.name.isascii() else ""
    if (
        PurePosixPath(plain).suffix
        and len(plain) <= _MAX_BYTES
        and not _WINDOWS_DEVICE_RE.match(plain)
    ):
        return plain
    suffix = secure_filename(path.suffix)
    return f"{safe_stem(path.stem, 'document')}.{suffix}" if suffix else ""


def attachment_headers(name: str) -> dict[str, str]:
    """Return the headers that make a browser save a response under a name."""

    # Browsers read the second name; the first is for very old programs.
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    stem, dot, suffix = plain.rpartition(".")
    plain = f"{stem.strip('._ ') or 'document'}{dot}{suffix}"
    value = f'attachment; filename="{plain}"'
    if plain != name:
        value += f"; filename*=UTF-8''{quote(name, safe='')}"
    return {"Content-Disposition": value}


def document_stem(name: object) -> str:
    """Return the name that all exports of a document share."""

    return safe_stem(str(name or "").rsplit(".", 1)[0], "processed_document")


__all__ = [
    "attachment_headers",
    "document_stem",
    "is_safe_file_name",
    "safe_stem",
    "stored_file_name",
]
