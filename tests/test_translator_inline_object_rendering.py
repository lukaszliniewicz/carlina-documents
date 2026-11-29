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
from content_storage_support import bind_content_policy
from flask import Flask
from PIL import Image

from carlina.core.semantic_export import SemanticExportResource
from carlina.core.semantic_html import SEMANTIC_HTML_CONTRACT_VERSION
from iarf_assistant.addons.doc_processor.epub_packager import EPUBPackager
from iarf_assistant.addons.doc_processor.epub_validation import validate_epub_structure
from iarf_assistant.addons.translator import (
    compact_markup,
    target_rendering,
    target_validation,
)
from iarf_assistant.addons.translator.alignment_persistence import (
    persist_alignment_revision,
    persist_target_span_set,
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
from iarf_assistant.addons.translator.block_notes import (
    BlockNoteCandidate,
    stable_note_ids,
)
from iarf_assistant.addons.translator.block_persistence import (
    persist_source_plan,
    rehydrate_source_plan,
    source_attestation_for_project,
)
from iarf_assistant.addons.translator.block_planner import plan_document_blocks
from iarf_assistant.addons.translator.models import TranslationProject
from iarf_assistant.addons.translator.target_contract import TargetBlockCandidate
from iarf_assistant.addons.translator.target_persistence import (
    activate_initial_target_revisions,
    persist_target_revision,
    rehydrate_target_revision,
    render_persisted_target_document,
)
from iarf_assistant.core.encryption import EncryptionService, InstallationKeyStore
from iarf_assistant.extensions import db
from iarf_assistant.models import User

ALTS = {"Map": "Carte", "Pin": "Épingle", "Chart": "Graphique"}
LANG = 'lang="fr" xml:lang="fr"'
CARTE = f'<img src="a.png" alt="Carte" {LANG} />'
EPINGLE = f'<img src="b.png" alt="Épingle" {LANG} />'
FIGURE = '<p>A figure <img src="a.png" alt="Map"/> here.</p>'


def _snapshot(source: str) -> AttestedDocumentSnapshot:
    digest = hashlib.sha256(source.encode()).hexdigest()
    return AttestedDocumentSnapshot(
        id="doc-1",
        document_id="doc-1",
        output_html=source,
        content_hash=digest,
        semantic_content_hash=digest,
        metadata={},
        provenance={},
        captured_at="2026-11-29T10:00:00Z",
        semantic_contract_version=SEMANTIC_HTML_CONTRACT_VERSION,
    )


def _plan(body: str) -> TranslationSourcePlan:
    return plan_document_blocks(
        _snapshot(f'<html lang="en"><body>{body}</body></html>'),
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
    plan: TranslationSourcePlan, content: str | None, plan_id: str = "plan-1"
) -> dict[str, TargetBlockCandidate]:
    """Translate alt text through ``ALTS``; ``content=None`` keeps the source."""

    candidates: dict[str, TargetBlockCandidate] = {}
    for number, block in enumerate(plan.blocks, 1):
        wire = compact_markup.compact_source_block(block, number=number)
        fields = cast("list[dict[str, str]]", wire["fields"])
        candidate = compact_markup.normalize_compact_result(
            plan=plan,
            plan_id=plan_id,
            block=block,
            expected_number=number,
            value={
                "n": number,
                "content": wire["content"]
                if content is None or block.role == "accessibility_text"
                else content,
                "fields": [
                    {**field, "value": ALTS.get(field["value"], field["value"])}
                    for field in fields
                ],
            },
        )
        assert isinstance(candidate, TargetBlockCandidate)
        assert target_validation.validate_target_candidate(
            plan, plan_id, block, candidate
        ).valid
        candidates[block.id] = candidate
    return candidates


def _document(body: str, content: str | None, **kwargs: Any) -> str:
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


def _noted_paragraph(body: str, content: str | None, anchor: str) -> tuple[str, str]:
    """Render with one translator note; return the paragraph and its noteref."""

    plan = _plan(body)
    block = _content_block(plan)
    note = BlockNoteCandidate(
        block_id=block.id, anchor_text=anchor, body="Note.", order_index=0
    )
    document = target_rendering.render_target_document(
        plan,
        "plan-1",
        _candidates(plan, content),
        target_language="fr",
        notes={block.id: [note]},
    )
    note_id, reference_id = stable_note_ids(block.id, 0)
    noteref = (
        f'<a id="{reference_id}" href="#{note_id}" role="doc-noteref" '
        'epub:type="noteref" aria-label="Translator note T1">[T1]</a>'
    )
    return _paragraph(document), noteref


def test_image_between_text_runs_is_kept_and_the_tail_is_not_spliced() -> None:
    document = _document(FIGURE, "Une figure ici.")

    assert _paragraph(document) == f"<p {LANG}>Une figure{CARTE} ici.</p>"
    assert target_rendering.validate_target_semantic_document(document).valid


def test_stored_block_witness_is_unchanged_by_document_assembly() -> None:
    """Persisted revisions re-render this witness byte for byte on every read."""

    plan = _plan(FIGURE)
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
            f"<p {LANG}>Un {CARTE}deux {EPINGLE}trois.</p>",
        ),
        (
            '<p>Icons <img src="a.png" alt="Map"/><img src="b.png" alt="Pin"/>'
            " here.</p>",
            "Icônes ici.",
            f"<p {LANG}>Icônes{CARTE}{EPINGLE} ici.</p>",
        ),
    ],
    ids=["start", "end", "two-separate", "two-adjacent"],
)
def test_every_image_is_kept_once_in_source_order(
    body: str, content: str, expected: str
) -> None:
    assert _paragraph(_document(body, content)) == expected


@pytest.mark.parametrize(
    ("body", "content", "expected"),
    [
        (
            '<p>A <em>big <img src="a.png" alt="Map"/></em> figure.</p>',
            "Une <em>grande</em> figure.",
            f"<p {LANG}>Une <em {LANG}>grande{CARTE}</em> figure.</p>",
        ),
        (
            '<p>A <em><img src="a.png" alt="Map"/>big</em> figure.</p>',
            "Une <em>grande</em> figure.",
            f"<p {LANG}>Une <em {LANG}>{CARTE}grande</em> figure.</p>",
        ),
        (
            '<p>See <a href="https://example.org/">the '
            '<img src="a.png" alt="Map"/> map</a> now.</p>',
            'Voir <a r="1">la carte</a> maintenant.',
            f'<p {LANG}>Voir <a href="https://example.org/" {LANG}>la '
            f"{CARTE}carte</a> maintenant.</p>",
        ),
        (
            '<p>Run <code>ab<img src="a.png" alt="Map"/>cd</code> now.</p>',
            'Lancer <code><lit r="1">ab</lit><lit r="2">cd</lit></code> maintenant.',
            f"<p {LANG}>Lancer <code>ab{CARTE}cd</code> maintenant.</p>",
        ),
    ],
    ids=["emphasis-end", "emphasis-start", "inside-link", "between-literals"],
)
def test_image_touching_protected_markup_stays_against_it(
    body: str, content: str, expected: str
) -> None:
    assert _paragraph(_document(body, content)) == expected


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        (
            '<p>A text <span class="running-header">Page '
            '<img src="p.png" alt="Map"/> 12</span> here.</p>',
            f'<p {LANG}>A text <span class="running-header" {LANG}></span> here.</p>',
        ),
        (
            '<p>A text <span class="hidden">Gone <img src="a.png" alt="Map"/>'
            "</span> here.</p>",
            f'<p {LANG}>A text <span class="hidden" {LANG}></span> here.</p>',
        ),
        (
            '<p>A text <span aria-hidden="true">Gone <img src="a.png" alt="Map"/>'
            "</span> here.</p>",
            f'<p {LANG}>A text <span aria-hidden="true" {LANG}></span> here.</p>',
        ),
        # Only images are restored: other void elements render as on 29ebcd4.
        ("<p>One two<hr/>three four</p>", f"<p {LANG}>One twothree four</p>"),
    ],
    ids=["running-header", "hidden-class", "aria-hidden", "rule"],
)
def test_content_the_planner_leaves_out_renders_as_before(
    body: str, expected: str
) -> None:
    """Expected strings are the 29ebcd4 output for the untranslated text."""

    assert _paragraph(_document(body, None)) == expected


@pytest.mark.parametrize(
    "image",
    [
        '<img src="a.png" alt="Map" aria-hidden="true"/>',
        # Bare: an empty attribute value fails attribute ownership until #4.
        '<img src="a.png" alt="Map" hidden/>',
    ],
    ids=["aria-hidden", "hidden"],
)
def test_image_own_hiding_attribute_travels_with_it(image: str) -> None:
    """Only ancestors exclude an image; a decorative image is still shown."""

    body = f"<p>A figure {image} here.</p>"

    assert (
        _paragraph(_document(body, "Une figure ici."))
        == f"<p {LANG}>Une figure{image} ici.</p>"
    )


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        (
            "Total 1,234,567.89 euros",
            f"<p {LANG}>Total {CARTE}1,234,567.89 euros</p>",
        ),
        ("À 10:30:15 heures", f"<p {LANG}>À 10:30:15{CARTE} heures</p>"),
        (
            "Voir www.example.org ici",
            f"<p {LANG}>Voir {CARTE}www.example.org ici</p>",
        ),
    ],
    ids=["number", "time", "url"],
)
def test_ascii_punctuation_inside_a_word_is_not_a_boundary(
    content: str, expected: str
) -> None:
    """The source share puts each goal inside the number, time or address."""

    body = '<p>Sum <img src="a.png" alt="Map"/> paid.</p>'

    assert _paragraph(_document(body, content)) == expected


@pytest.mark.parametrize(
    ("body", "content", "expected"),
    [
        # Between two Han or kana characters is a boundary.
        (
            '<p>漢<img src="a.png" alt="Map"/>字です</p>',
            "漢字だよ",
            f"<p {LANG}>漢{CARTE}字だよ</p>",
        ),
        # Whitespace on both sides in the source prefers it on both sides.
        (FIGURE, "Une figure  ici.", f"<p {LANG}>Une figure {CARTE} ici.</p>"),
        # ...but only next to the nearest boundaries, never across words.
        (
            '<p>aa bb cc dd ee <img src="a.png" alt="Map"/> ff gg hh ii jj</p>',
            "aa bb cc dd ee ff gg hh ii  jj",
            f"<p {LANG}>aa bb cc dd ee {CARTE}ff gg hh ii  jj</p>",
        ),
    ],
    ids=["cjk", "spacing", "stray-double-space"],
)
def test_boundaries_follow_the_script_and_the_source_spacing(
    body: str, content: str, expected: str
) -> None:
    assert _paragraph(_document(body, content)) == expected


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        (
            '<p>漢<img src="a.png" alt="Map"/>字です</p>',
            f"<p {LANG}>漢{CARTE}字です</p>",
        ),
        (
            '<p>これは図です<img src="a.png" alt="Map"/>。次の文。</p>',
            f"<p {LANG}>これは図です{CARTE}。次の文。</p>",
        ),
        ('<p>A <img src="a.png" alt="Map"/> b.</p>', f"<p {LANG}>A {CARTE} b.</p>"),
        (
            '<p>word<img src="a.png" alt="Map"/>, next</p>',
            f"<p {LANG}>word{CARTE}, next</p>",
        ),
    ],
    ids=["cjk", "before-full-stop", "spaced", "before-comma"],
)
def test_identical_text_reproduces_the_source_position(
    body: str, expected: str
) -> None:
    assert _paragraph(_document(body, None)) == expected


def test_translated_alt_takes_the_target_language() -> None:
    body = '<p>Text <img src="a.png" alt="Map" lang="en"/> more.</p>'

    assert _paragraph(_document(body, "Texte  plus.")) == (
        f"<p {LANG}>Texte {CARTE} plus.</p>"
    )


def test_untranslated_alt_keeps_its_source_attributes() -> None:
    """A printed page label's alt text is literal, so it is not translated."""

    body = '<p>Text <img class="pagenum" src="a.png" alt="12" lang="en"/> more.</p>'

    assert _paragraph(_document(body, "Texte  plus.")) == (
        f'<p {LANG}>Texte <img class="pagenum" src="a.png" alt="12" lang="en"/>'
        " plus.</p>"
    )


def test_reordered_tags_fall_back_to_the_share_of_the_whole_block() -> None:
    body = (
        '<p>A <em>x</em> text <img src="a.png" alt="Map"/> more <strong>y</strong>.</p>'
    )

    assert _paragraph(
        _document(body, "<strong>y</strong> un <em>x</em> texte plus.")
    ) == (
        f"<p {LANG}><strong {LANG}>y</strong> un <em {LANG}>x</em> texte{CARTE}"
        " plus.</p>"
    )


def test_image_never_splits_a_translator_note_anchor() -> None:
    paragraph, noteref = _noted_paragraph(FIGURE, "Une figure ici.", "figure ici")

    assert paragraph == f"<p {LANG}>Une {CARTE}figure ici{noteref}.</p>"


def test_image_falls_back_to_the_block_start_when_every_position_splits_a_note() -> (
    None
):
    """The note covers all text between the two literal anchors around it."""

    body = '<p>{{a}} one two <img src="a.png" alt="Map"/> three four {{b}}</p>'
    text = "{{a}} one two  three four {{b}}"

    paragraph, noteref = _noted_paragraph(body, None, text)

    assert paragraph == f"<p {LANG}>{CARTE}{text}{noteref}</p>"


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


@pytest.fixture
def app(tmp_path: Path):
    application = Flask(__name__, instance_path=str(tmp_path / "instance"))
    bind_content_policy(application)
    application.config.update(
        SQLALCHEMY_DATABASE_URI=f"sqlite:///{tmp_path / 'inline.db'}",
        SQLALCHEMY_TRACK_MODIFICATIONS=False,
        SECRET_KEY="inline-image-test",
        TESTING=True,
    )
    db.init_app(application)
    context = application.app_context()
    context.push()
    keys = InstallationKeyStore(tmp_path / "keys.json")
    keys.initialize()
    application.extensions["carlina_encryption"] = EncryptionService(keys)
    db.create_all()
    try:
        yield application
    finally:
        db.session.remove()
        with db.engine.begin() as connection:
            connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
            db.metadata.drop_all(connection)
        db.engine.dispose()
        context.pop()


@pytest.mark.usefixtures("app")
def test_persisted_revision_round_trips_and_renders_the_image() -> None:
    owner = User(email="inline-image@example.test", password_hash="x")
    db.session.add(owner)
    db.session.flush()
    project = TranslationProject(
        user_id=owner.id,
        name="Inline image",
        source_lang="en",
        target_lang="fr",
        engine_contract="document-block-v1",
        document_id="doc-1",
        settings={
            "source_reference": {
                "version": 1,
                "capability": "document.processing",
                "provider_addon_id": "doc-provider",
                "provider_capability_id": "document-processing",
                "resource_type": "document",
                "resource_id": "doc-1",
            }
        },
    )
    db.session.add(project)
    db.session.flush()
    record, _ = persist_source_plan(
        project,
        plan_document_blocks(
            _snapshot(f'<html lang="en"><body>{FIGURE}</body></html>'),
            project_id=project.id,
            source_attestation=source_attestation_for_project(project),
            source_language="en",
        ),
    )
    db.session.commit()
    plan = rehydrate_source_plan(record)
    candidates = _candidates(plan, "Une figure ici.", plan_id=record.id)
    revisions = {
        block.id: persist_target_revision(
            record,
            candidates[block.id],
            target_language="fr",
            author_type="model",
            verified_plan=plan,
        )
        for block in plan.blocks
    }
    activate_initial_target_revisions(
        record,
        [
            (
                revision,
                persist_alignment_revision(
                    record, persist_target_span_set(record, revision)
                ),
            )
            for revision in revisions.values()
        ],
        verified_plan=plan,
    )
    db.session.commit()
    paragraph = _content_block(plan)

    assert (
        rehydrate_target_revision(revisions[paragraph.id], record)
        == (candidates[paragraph.id])
    )
    assert revisions[paragraph.id].rendered_fragment == (
        f"<p {LANG}>Une figure ici.</p>"
    )
    assert _paragraph(render_persisted_target_document(record)) == (
        f"<p {LANG}>Une figure{CARTE} ici.</p>"
    )
