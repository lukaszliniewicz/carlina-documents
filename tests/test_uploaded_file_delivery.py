"""An uploaded file is shown, but what it holds never runs as the reader."""

from __future__ import annotations

from importlib import import_module
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from unittest.mock import patch

import pytest
import test_doc_processor_entered_choices as choices
from flask import Flask

if TYPE_CHECKING:
    from pathlib import Path

_ROOT = choices._routes.__name__.partition(".")[0]
_pages = import_module(f"{_ROOT}.pages")


@pytest.mark.parametrize(
    ("name", "confined"),
    [
        ("drawing.svg", True),
        ("doc_processor_docs/page.html", True),
        ("made_by_an_addon/index.html", False),
        ("page.xhtml", True),
        ("data.xml", True),
        ("plate.png", False),
        ("book.pdf", False),
    ],
)
def test_a_file_that_can_hold_scripts_is_confined(
    tmp_path: Path, name: str, confined: bool
) -> None:
    stored = tmp_path / "1" / name
    stored.parent.mkdir(parents=True)
    stored.write_bytes(b"<svg/>")
    application = Flask(__name__)
    user = SimpleNamespace(id=1, is_admin=False)
    with (
        application.test_request_context(),
        patch.object(_pages, "current_user", user),
        patch.object(_pages, "uploads_root", return_value=tmp_path),
    ):
        deliver: Any = _pages.uploaded_file
        response = deliver.__wrapped__(f"1/{name}")
        response.direct_passthrough = False
        policy = response.headers.get("Content-Security-Policy", "")
        response.close()

    assert policy.startswith("sandbox;") is confined
