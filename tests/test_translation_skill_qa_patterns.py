"""The translation skill ships house-style patterns that Translator must accept."""

from __future__ import annotations

import json
import re
from importlib import import_module
from pathlib import Path

import pytest

_APPLICATION_ROOT = "iarf" + "_assistant"
_qa_patterns = import_module(f"{_APPLICATION_ROOT}.addons.translator.qa_patterns")

_LANGUAGE_NOTES = (
    Path(__file__).resolve().parents[1]
    / "integrations"
    / "codex"
    / "skills"
    / "translation"
    / "references"
    / "languages"
)
_JSON_BLOCK = re.compile(r"```json\n(.*?)```", re.DOTALL)
_REWRITTEN = {"dutch.md", "german.md", "japanese.md", "polish.md"}


def _pattern_blocks() -> list[tuple[str, list[dict[str, object]]]]:
    blocks: list[tuple[str, list[dict[str, object]]]] = []
    for path in sorted(_LANGUAGE_NOTES.glob("*.md")):
        found = _JSON_BLOCK.findall(path.read_text(encoding="utf-8"))
        for index, block in enumerate(found):
            blocks.append((f"{path.name}#{index}", json.loads(block)))
    return blocks


def test_rewritten_language_notes_ship_pattern_sets() -> None:
    assert {name.split("#")[0] for name, _ in _pattern_blocks()} >= _REWRITTEN


@pytest.mark.parametrize(("name", "patterns"), _pattern_blocks())
def test_skill_qa_patterns_are_accepted_as_written(
    name: str, patterns: list[dict[str, object]]
) -> None:
    normalized = _qa_patterns.normalize_qa_patterns(patterns)

    assert normalized is not None, name
    # Nothing was dropped as a duplicate and no message was rewritten on the way in.
    assert [item["pattern"] for item in normalized] == [
        item["pattern"] for item in patterns
    ]
    assert [item["message"] for item in normalized] == [
        item["message"] for item in patterns
    ]
