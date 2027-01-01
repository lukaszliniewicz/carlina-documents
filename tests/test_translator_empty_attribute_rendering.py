"""Empty attribute values in the source do not block target rendering.

The planner classifies an empty value, such as ``alt=""`` on a decorative image
or ``hidden=""``, as structural-only, so no block translates it. Document
assembly must keep it verbatim instead of rejecting the whole document, while
translated attributes still resolve to exactly one verified owner.
"""

from __future__ import annotations

import hashlib
from typing import cast

import pytest

from iarf_assistant.addons.translator import compact_markup, target_rendering
from iarf_assistant.addons.translator.block_contract import (
    AttestedDocumentSnapshot,
    SourceProviderAttestation,
    TranslationSourcePlan,
)
from iarf_assistant.addons.translator.block_planner import plan_document_blocks
from iarf_assistant.addons.translator.target_contract import TargetBlockCandidate

TRANSLATIONS = {
    "A caption.": "Une légende.",
    "A figure  here.": "Une figure ici.",
    "Map": "Carte",
    "Text.": "Texte.",
    "A  b.": "Un  b.",
}
LANG = 'lang="fr" xml:lang="fr"'


def _plan(
    body: str, *, source_language: str = "en", **options: object
) -> TranslationSourcePlan:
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
        source_language=source_language,
        **options,
    )


def _candidates(plan: TranslationSourcePlan) -> dict[str, TargetBlockCandidate]:
    candidates: dict[str, TargetBlockCandidate] = {}
    for number, block in enumerate(plan.blocks, 1):
        wire = compact_markup.compact_source_block(block, number=number)
        content = cast("str", wire["content"])
        fields = cast("list[dict[str, str]]", wire["fields"])
        candidate = compact_markup.normalize_compact_result(
            plan=plan,
            plan_id="plan-1",
            block=block,
            expected_number=number,
            value={
                "n": number,
                "content": TRANSLATIONS.get(content, content),
                "fields": [
                    {**field, "value": TRANSLATIONS[field["value"]]} for field in fields
                ],
            },
        )
        assert isinstance(candidate, TargetBlockCandidate)
        candidates[block.id] = candidate
    return candidates


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        pytest.param(
            '<p>A <span hidden="">secret</span> b.</p>',
            f'<p {LANG}>Un <span hidden="">secret</span> b.</p>',
            id="hidden-span",
        ),
        pytest.param(
            '<figure><img src="a.png" alt=""/><figcaption>A caption.</figcaption>'
            "</figure>",
            f'<figure><img src="a.png" alt=""/>'
            f"<figcaption {LANG}>Une légende.</figcaption></figure>",
            id="decorative-figure",
        ),
        pytest.param(
            '<p>A figure <img src="a.png" alt=""/> here.</p>',
            f'<p {LANG}>Une figure<img src="a.png" alt=""/> ici.</p>',
            id="decorative-inline-image",
        ),
        pytest.param(
            '<p>Text.</p><img src="a.png" alt=""/><img src="b.png" alt="Map"/>',
            f'<p {LANG}>Texte.</p><img src="a.png" alt=""/>'
            f'<img src="b.png" alt="Carte" {LANG} />',
            id="decorative-beside-translated-image",
        ),
    ],
)
def test_empty_attribute_values_render_verbatim(body: str, expected: str) -> None:
    plan = _plan(body)

    document = target_rendering.render_target_document(
        plan, "plan-1", _candidates(plan), target_language="fr"
    )

    assert document == f"<html {LANG}><body>{expected}</body></html>"


def test_empty_attribute_values_have_no_owner_to_resolve() -> None:
    """A block pointing at an empty value still finds no owner and fails closed."""

    plan = _plan('<p>Text.</p><img src="a.png" alt=""/><img src="b.png" alt="Map"/>')
    source = plan.snapshot.output_html
    empty = source.index('alt=""') + len('alt="')
    translated = source.index('alt="Map"') + len('alt="')

    owners = target_rendering._attribute_owner_index(
        plan, target_rendering._source_nodes(plan)
    )

    assert (empty, empty) not in owners
    assert all(start < end for start, end in owners)
    owner = owners[(translated, translated + len("Map"))]
    assert source[owner.start : owner.start_tag_end] == '<img src="b.png" alt="Map"/>'
