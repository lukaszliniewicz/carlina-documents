"""Inline images that the source plan keeps out of the translator's wire.

The planner exposes an inline ``<img>`` to translators only through its alt
text, so a target candidate never says where the image belongs. Document
assembly must keep every such image, translate its alt text once and leave the
translated text around it intact.
"""

from __future__ import annotations

import base64
import hashlib
import io
import re
import zipfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import patch

import pytest
from bs4 import BeautifulSoup
from flask import Flask
from PIL import Image

from carlina.core.semantic_export import SemanticExportResource
from iarf_assistant.addons.doc_processor.epub_packager import EPUBPackager
from iarf_assistant.addons.doc_processor.epub_validation import validate_epub_structure
from iarf_assistant.addons.translator import (
    compact_markup,
    target_rendering,
    target_validation,
)
from iarf_assistant.addons.translator.block_contract import (
    AttestedDocumentSnapshot,
    BlockContractError,
    SourceProviderAttestation,
    TranslationBlock,
    TranslationSourcePlan,
)
from iarf_assistant.addons.translator.block_export import (
    build_semantic_export_request,
)
from iarf_assistant.addons.translator.block_notes import BlockNoteCandidate
from iarf_assistant.addons.translator.block_planner import plan_document_blocks
from iarf_assistant.addons.translator.target_contract import TargetBlockCandidate

ALTS = {"Map": "Carte", "Pin": "Épingle", "Chart": "Graphique"}
LANG = 'lang="fr" xml:lang="fr"'


def _plan(body: str) -> TranslationSourcePlan:
    source = f'<html lang="en"><body>{body}</body></html>'
    digest = hashlib.sha256(source.encode()).hexdigest()
    snapshot = AttestedDocumentSnapshot(
        id="doc-1",
        document_id="doc-1",
        output_html=source,
        content_hash=digest,
        semantic_content_hash=digest,
        metadata={},
        provenance={},
    )
    return plan_document_blocks(
        snapshot,
        project_id="project-1",
        source_attestation=SourceProviderAttestation(
            provider_addon_id="doc-provider",
            provider_capability_id="semantic-document",
            owner_id="owner-1",
            resource_id="doc-1",
        ),
        source_language="en",
    )


def _content_block(plan: TranslationSourcePlan) -> TranslationBlock:
    (block,) = [item for item in plan.blocks if item.role != "accessibility_text"]
    return block


def _candidates(
    plan: TranslationSourcePlan, content: str
) -> dict[str, TargetBlockCandidate]:
    candidates: dict[str, TargetBlockCandidate] = {}
    for number, block in enumerate(plan.blocks, 1):
        wire = compact_markup.compact_source_block(block, number=number)
        fields = cast("list[dict[str, str]]", wire["fields"])
        candidate = compact_markup.normalize_compact_result(
            plan=plan,
            plan_id="plan-1",
            block=block,
            expected_number=number,
            value={
                "n": number,
                "content": wire["content"]
                if block.role == "accessibility_text"
                else content,
                "fields": [
                    {**field, "value": ALTS[field["value"]]} for field in fields
                ],
            },
        )
        assert isinstance(candidate, TargetBlockCandidate)
        assert target_validation.validate_target_candidate(
            plan, "plan-1", block, candidate
        ).valid
        candidates[block.id] = candidate
    return candidates


def _document(body: str, content: str, **kwargs: Any) -> str:
    plan = _plan(body)
    return target_rendering.render_target_document(
        plan,
        "plan-1",
        _candidates(plan, content),
        target_language="fr",
        **kwargs,
    )


def _paragraph(document: str) -> str:
    match = re.search(r"<p\b.*?</p>", document, re.DOTALL)
    assert match is not None
    return match.group(0)


def test_image_between_text_runs_is_kept_and_the_tail_is_not_spliced() -> None:
    body = '<p>A figure <img src="a.png" alt="Map"/> here.</p>'
    document = _document(body, "Une figure ici.")

    assert _paragraph(document) == (
        f'<p {LANG}>Une figure<img src="a.png" alt="Carte"/> ici.</p>'
    )
    assert target_rendering.validate_target_semantic_document(document).valid


def test_stored_block_witness_is_unchanged_by_document_assembly() -> None:
    """Persisted revisions re-render this witness byte for byte on every read."""

    plan = _plan('<p>A figure <img src="a.png" alt="Map"/> here.</p>')
    block = _content_block(plan)
    candidate = _candidates(plan, "Une figure ici.")[block.id]

    witness = target_rendering.render_target_block_fragment(
        plan, "plan-1", block, candidate, target_language="fr"
    )

    assert witness == f"<p {LANG}>Une figure ici.</p>"


@pytest.mark.parametrize(
    ("body", "content", "expected"),
    [
        (
            '<p><img src="a.png" alt="Map"/> A figure here.</p>',
            " Une figure ici.",
            f'<p {LANG}><img src="a.png" alt="Carte"/> Une figure ici.</p>',
        ),
        (
            '<p>A figure here. <img src="a.png" alt="Map"/></p>',
            "Une figure ici. ",
            f'<p {LANG}>Une figure ici. <img src="a.png" alt="Carte"/></p>',
        ),
        (
            '<p>One <img src="a.png" alt="Map"/> two '
            '<img src="b.png" alt="Pin"/> three.</p>',
            "Un deux trois.",
            f'<p {LANG}>Un <img src="a.png" alt="Carte"/>deux '
            '<img src="b.png" alt="Épingle"/>trois.</p>',
        ),
        (
            '<p>Icons <img src="a.png" alt="Map"/><img src="b.png" alt="Pin"/>'
            " here.</p>",
            "Icônes ici.",
            f'<p {LANG}>Icônes<img src="a.png" alt="Carte"/>'
            '<img src="b.png" alt="Épingle"/> ici.</p>',
        ),
    ],
    ids=["start", "end", "two-separate", "two-adjacent"],
)
def test_every_image_is_kept_once_in_source_order(
    body: str, content: str, expected: str
) -> None:
    document = _document(body, content)

    assert _paragraph(document) == expected


@pytest.mark.parametrize(
    ("body", "content", "expected"),
    [
        (
            '<p>A <em>big <img src="a.png" alt="Map"/></em> figure.</p>',
            "Une <em>grande</em> figure.",
            f'<p {LANG}>Une <em {LANG}>grande<img src="a.png" alt="Carte"/></em>'
            " figure.</p>",
        ),
        (
            '<p>A <em><img src="a.png" alt="Map"/>big</em> figure.</p>',
            "Une <em>grande</em> figure.",
            f'<p {LANG}>Une <em {LANG}><img src="a.png" alt="Carte"/>grande</em>'
            " figure.</p>",
        ),
        (
            '<p>See <a href="https://example.org/">the '
            '<img src="a.png" alt="Map"/> map</a> now.</p>',
            'Voir <a r="1">la carte</a> maintenant.',
            f'<p {LANG}>Voir <a href="https://example.org/" {LANG}>la '
            '<img src="a.png" alt="Carte"/>carte</a> maintenant.</p>',
        ),
    ],
    ids=["emphasis-end", "emphasis-start", "inside-link"],
)
def test_image_inside_inline_markup_stays_inside_it(
    body: str, content: str, expected: str
) -> None:
    document = _document(body, content)

    assert _paragraph(document) == expected


def test_image_never_splits_a_translator_note_anchor() -> None:
    plan = _plan('<p>A figure <img src="a.png" alt="Map"/> here.</p>')
    block = _content_block(plan)
    note = BlockNoteCandidate(
        block_id=block.id, anchor_text="figure ici", body="Note.", order_index=0
    )

    document = target_rendering.render_target_document(
        plan,
        "plan-1",
        _candidates(plan, "Une figure ici."),
        target_language="fr",
        notes={block.id: [note]},
    )

    paragraph = _paragraph(document)
    assert paragraph.startswith(
        f'<p {LANG}>Une <img src="a.png" alt="Carte"/>figure ici<a '
    )
    assert 'role="doc-noteref"' in paragraph


def test_overlapping_replacements_fail_closed() -> None:
    with pytest.raises(BlockContractError, match="target-render-replacement-overlap"):
        target_rendering._apply_replacements("abcdef", [(0, 3, "x"), (2, 4, "y")])


def test_inline_image_survives_epub_packaging(tmp_path: Path) -> None:
    image = io.BytesIO()
    Image.new("RGB", (8, 8), (40, 80, 120)).save(image, format="PNG")
    data_url = "data:image/png;base64," + base64.b64encode(image.getvalue()).decode()
    document = _document(
        f'<h1>Figures</h1><p>A figure <img id="map" src="{data_url}" alt="Map"/>'
        " here.</p>",
        "Une figure ici.",
    )
    source = SimpleNamespace(
        id="11111111-1111-1111-1111-111111111111",
        filename="synthetic.html",
        file_path=str(tmp_path / "synthetic.html"),
        output_html=document,
        output_markdown=None,
        metadata_record=None,
        settings={"document_metadata": {"title": "Figures", "language": "fr"}},
    )
    output = tmp_path / "inline-image.epub"
    with Flask(__name__).app_context():
        EPUBPackager(
            source, str(output), options={}, allowed_resource_roots=[tmp_path]
        ).build()

    assert validate_epub_structure(str(output)) == (True, None)
    with zipfile.ZipFile(output) as archive:
        content = "".join(
            archive.read(name).decode()
            for name in archive.namelist()
            if name.startswith("EPUB/content-") and name.endswith(".xhtml")
        )
    image = BeautifulSoup(content, "xml").find(id="map")
    assert image is not None
    assert image["alt"] == "Carte"
    assert image.parent is not None
    assert image.parent.name == "p"
    assert image.parent.get_text() == "Une figure ici."


@pytest.mark.parametrize("export_format", ["epub", "html", "docx", "pdf"])
def test_export_request_keeps_the_inline_image_resource(export_format: str) -> None:
    """A dropped resource image used to fail the manifest check on export."""

    ref = "res_abcdefghijklmnop"
    document = _document(
        f'<p>A figure <img src=".carlina-resources/{ref}" alt="Chart"/> here.</p>',
        "Une figure ici.",
    )
    resource = SemanticExportResource(
        ref=ref,
        media_type="image/png",
        filename="figure.png",
        byte_length=1,
        sha256="a" * 64,
        owner_attestation="b" * 64,
    )
    snapshot = SimpleNamespace(
        id="document-1",
        document_id="document-1",
        content_hash="c" * 64,
        semantic_content_hash="d" * 64,
        metadata={"title": "Figures", "language": "en"},
        provenance={"knowledge_source_id": "source-1"},
        resources=(resource,),
        filename="book.html",
        captured_at="2026-08-26T10:00:00+00:00",
        source_updated_at="2026-08-25T10:00:00+00:00",
    )
    plan = SimpleNamespace(plan_hash="e" * 64, snapshot=snapshot)
    record = SimpleNamespace(
        id="plan-1",
        plan_hash=plan.plan_hash,
        source_content_hash=snapshot.content_hash,
        source_document_id=snapshot.document_id,
        project=SimpleNamespace(target_lang="fr"),
    )
    with patch(
        "iarf_assistant.addons.translator.block_export.rehydrate_source_plan",
        return_value=plan,
    ):
        request = build_semantic_export_request(
            record, export_format=export_format, renderer=lambda _record: document
        )

    assert request.resources == (resource,)
    assert f'src=".carlina-resources/{ref}" alt="Graphique"' in request.semantic_html
