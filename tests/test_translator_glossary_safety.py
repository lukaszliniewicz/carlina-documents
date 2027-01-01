"""What people and agents put in the glossary survives runs, dossiers and approvals."""

from __future__ import annotations

import json
from typing import Any

import pytest
from flask_login import LoginManager, login_user, logout_user
from test_translator_block_workflow_e2e import (
    ExternalWorkPending,
    _models,
    _PassiveHarness,
    _scholarly_review,
    _workflow_config,
    _workspace_api,
    app,  # noqa: F401 - shared application fixture
    db,
)
from test_translator_block_workflow_e2e import _state as _workflow_state
from test_translator_working_glossary import (
    BlockContractError,
    _save,
    _setup,
    _term,
    build_glossary_slot,
)

_DOCUMENT = {"kind": "document", "block_ids": []}


@pytest.fixture
def owner(app):  # noqa: F811 - the fixture imported above
    """Act as the signed-in owner, whom an approval needs."""
    LoginManager(app).user_loader(lambda _id: None)

    def act(target, operation, **values):
        user = db.session.get(_models.TranslationProject, target.id).user_id
        with app.test_request_context():
            login_user(_Owner(user))
            try:
                return operation(**values)
            finally:
                logout_user()

    return act


class _Owner:
    is_authenticated = is_active = True
    is_anonymous = False

    def __init__(self, user_id):
        self.id = user_id

    def get_id(self):
        return str(self.id)


@pytest.fixture
def glossary(app, owner):  # noqa: F811
    return _Glossary(owner)


class _Glossary:
    def __init__(self, act):
        self.project, self.plan, self.record, _operation, self.client = _setup()
        self.act = act

    def save(self, *terms, key="one"):
        return _save(self.client, self.project, self.record, list(terms), key)["items"]

    def entries(self):
        return {
            entry["concept_id"]: {
                key: entry[key]
                for key in entry
                if key not in {"revision_id", "revision", "authority", "provenance"}
            }
            for entry in self.client.glossary_get(self.project.id)["items"]
        }

    def authority(self, concept_id):
        return next(
            entry["authority"]
            for entry in self.client.glossary_get(self.project.id)["items"]
            if entry["concept_id"] == concept_id
        )

    def page(self):
        return _workspace_api.build_block_glossary_payload(self.project)

    def research(self, *terms, key="dossier"):
        return self.client.research_dossier_submit(
            self.project.id,
            key,
            {
                "terminology": [
                    {
                        "source_term": source,
                        "target_term": target,
                        "notes": notes,
                        "source_block_ids": [self.plan.blocks[block].id],
                        "confidence": None,
                    }
                    for source, target, notes, block in terms
                ]
            },
            {"method": "test"},
            _DOCUMENT,
        )

    def add(self, source, target):
        return self.act(
            self.project,
            _workspace_api.persist_human_glossary_entry,
            project=self.project,
            source_term=source,
            target_term=target,
            notes=None,
            author_user_id=self.project.user_id,
        )

    def reject(self):
        row = self.page()["suggestions"][0]
        _scholarly_review.resolve_glossary_suggestion(
            self.project,
            row["id"],
            row["version"],
            "rejected",
            actor=_scholarly_review.ReviewActor("owner", self.project.user_id),
        )
        db.session.commit()

    def approve(self, index=0, only=False, **choices):
        row = self.page()["suggestions"][index]
        stated = () if only else ("source_term", "target_term", "notes")
        payload = {key: row[key] for key in stated}
        result = self.act(
            self.project,
            _scholarly_review.resolve_glossary_suggestion,
            project=self.project,
            suggestion_id=row["id"],
            expected_version=row["version"],
            decision="accepted",
            approved_payload={**payload, **choices} if choices else None,
            actor=_scholarly_review.ReviewActor("owner", self.project.user_id),
        )
        db.session.commit()
        return result


def _curated(**values):
    return _term(
        **{
            "notes": "agreed",
            "match_policy": "exact",
            "source_forms": ["Gemeinden"],
            "accepted_target_forms": ["congregations"],
            "verification": "verified",
            **values,
        }
    )


# A run that waits for an agent while the owner works on the glossary.


def _answer(request):
    content = request["messages"][-1]["content"]
    start = content.rfind("\n[writable_source target_language=")
    blocks = json.loads(content[content.find("\n", start + 1) + 1 :])["blocks"]
    results = [
        {
            "n": block["n"],
            "content": block["content"],
            "fields": block.get("fields", []),
            "flags": [],
        }
        for block in blocks
    ]
    return json.dumps({"results": results})


class _Run:
    def __init__(self, app, monkeypatch):  # noqa: F811
        freeze = _workflow_config.freeze_block_workflow_config
        monkeypatch.setattr(
            _workflow_config,
            "freeze_block_workflow_config",
            lambda *a, **k: freeze(*a, **{**k, "translation_scope": None}),
        )
        paragraphs = "".join(
            f"<p>Another paragraph, number {n}.</p>" for n in range(12)
        )
        user, self.project, self.record, operation, _plan = _workflow_state(
            passive=True, extra_html=paragraphs
        )
        self.user = user
        self.passive = _PassiveHarness(app, user, self.project, operation)
        self.claimed: Any = None

    def packet(self):
        """Go on to the next window; None once the run is complete."""
        if self.claimed is not None:
            claimed, request = self.claimed
            self.passive.submit(claimed, _answer(request))
            self.passive.reenter()
        try:
            self.passive.run()
        except ExternalWorkPending as pending:
            self.claimed = self.passive.claim(pending.work_item_id)
            return json.dumps(self.claimed[1]["messages"], ensure_ascii=False)
        return None


@pytest.fixture
def run(app, monkeypatch):  # noqa: F811
    return _Run(app, monkeypatch)


def _lock(run, owner, source="paragraph", target="akapit", **values):
    return owner(
        run.project,
        _workspace_api.persist_human_glossary_entry,
        project=run.project,
        source_term=source,
        target_term=target,
        notes=None,
        author_user_id=run.user.id,
        **values,
    )["entries"][0]


@pytest.mark.parametrize("proposed", [True, False])
def test_a_term_locked_during_a_run_reaches_its_later_windows(run, owner, proposed):
    values = {}
    if proposed:
        client = _setup_client(run)
        entry = _save(
            client,
            run.project,
            run.record,
            [{"source_term": "paragraph", "target_term": "akapit", "sense": "text"}],
        )["items"][0]
        values = {
            "concept_id": entry["concept_id"],
            "expected_proposal_id": entry["revision_id"],
        }
    run.packet()  # the title
    assert ("akapit" in run.packet()) is proposed
    _lock(run, owner, **values)

    later = []
    while (packet := run.packet()) is not None:
        later.append(packet)
    assert len(later) >= 2
    assert all("akapit" in packet and "human_locked" in packet for packet in later)
    systems = [json.loads(packet)[0]["content"] for packet in later]
    assert all("fixed by the owner" in system for system in systems)


def test_a_proposed_term_is_no_order_to_the_model(run):
    _save(
        _setup_client(run),
        run.project,
        run.record,
        [{"source_term": "paragraph", "target_term": "akapit", "sense": "text"}],
    )
    run.packet()
    (system, *_rest) = json.loads(run.packet())
    assert "advisory evidence" in system["content"]
    assert "fixed by the owner" not in system["content"]


def test_a_run_keeps_the_locked_terms_it_started_with(run, owner):
    entry = _lock(run, owner)
    run.packet()  # the title
    assert "akapit" in run.packet()
    _lock(
        run,
        owner,
        target="ustep",
        concept_id=entry["concept_id"],
        expected_active_version=entry["active_version"],
    )

    later = []
    while (packet := run.packet()) is not None:
        later.append(packet)
    assert len(later) >= 2
    assert all("akapit" in packet and "ustep" not in packet for packet in later)


def test_a_term_locked_during_a_run_brings_its_accepted_forms(run, owner):
    run.packet()
    _lock(run, owner, accepted_target_forms=["ust\u0119p"])
    packet = run.packet()
    assert "akapit" in packet
    assert "ust\u0119p" in packet


def _setup_client(run):
    from test_translator_working_glossary import SimpleNamespace, TranslatorClient

    return TranslatorClient(SimpleNamespace(), {"current_user_id": run.user.id})


# Research and analysis.


@pytest.mark.parametrize("target", ["congregation", "parish"])
def test_a_dossier_leaves_a_curated_entry_alone(glossary, target):
    glossary.save(_curated())
    before, page = glossary.entries(), glossary.page()["proposals"]
    glossary.research(("Gemeinde", target, "from research", 0))

    assert glossary.entries() == before
    assert glossary.page()["proposals"] == page
    suggestion = glossary.page()["suggestions"][0]
    assert (suggestion["source_term"], suggestion["target_term"]) == (
        "Gemeinde",
        target,
    )


def test_rejecting_the_suggestion_does_not_hide_the_curated_entry(glossary):
    glossary.save(_curated())
    before = glossary.entries()
    glossary.research(("Gemeinde", "congregation", "agreed", 0))
    glossary.reject()
    assert glossary.entries() == before


def test_a_dossier_may_name_a_term_that_has_two_senses(glossary):
    glossary.save(_term(), _term(target_term="municipality", sense="administrative"))
    before = glossary.entries()
    glossary.research(
        ("Gemeinde", "congregation", None, 0), ("Rat", "council", None, 0)
    )

    added = [entry for key, entry in glossary.entries().items() if key not in before]
    assert [entry["source_term"] for entry in added] == ["Rat"]
    assert before.items() <= glossary.entries().items()
    assert len(glossary.page()["suggestions"]) == 2


def test_a_dossier_may_name_a_term_twice(glossary):
    glossary.research(
        ("Rat", "council", None, 0),
        ("Rat", "council", None, 1),
        ("Rat", "council", "city", 1),
    )
    notes = [row["notes"] for row in glossary.page()["suggestions"]]
    assert sorted(notes, key=str) == [None, "city"]


def test_a_dossier_does_not_undo_a_corrected_headword(glossary):
    glossary.research(("cities", "miasta", None, 0), key="first")
    entry = glossary.client.glossary_get(glossary.project.id)["items"][0]
    glossary.save(
        _term(
            source_term="city",
            target_term="miasto",
            concept_id=entry["concept_id"],
            expected_revision=entry["revision"],
        )
    )
    corrected = glossary.entries()
    glossary.research(("cities", "miasta", None, 0), key="second")
    assert corrected.items() <= glossary.entries().items()


# The owner approves a suggestion.


def test_an_approval_keeps_what_the_entry_already_says(glossary):
    (entry,) = glossary.save(_curated())
    before = glossary.entries()
    glossary.research(("Gemeinde", "congregation", None, 0))
    glossary.approve()

    assert glossary.entries() == before
    assert glossary.authority(entry["concept_id"]) == "human_locked"


def test_an_approval_finds_the_sense_with_the_same_translation(glossary):
    first, second = glossary.save(
        _term(), _term(target_term="municipality", sense="administrative")
    )
    before = glossary.entries()
    glossary.research(("Gemeinde", "congregation", None, 0))
    glossary.approve()

    assert glossary.entries() == before
    assert glossary.authority(first["concept_id"]) == "human_locked"
    assert glossary.authority(second["concept_id"]) == "model_advisory"


def test_an_approval_asks_which_meaning_it_replaces(glossary):
    (entry,) = glossary.save(_curated())
    before = glossary.entries()
    glossary.research(("Gemeinde", "municipality", None, 0))
    with pytest.raises(_scholarly_review.ScholarlyReviewError) as refused:
        glossary.approve()
    assert refused.value.code == "glossary-suggestion-meaning"
    db.session.rollback()
    assert glossary.entries() == before

    glossary.approve(concept_id=entry["concept_id"])
    revised = glossary.entries()
    assert list(revised) == [entry["concept_id"]]
    assert revised[entry["concept_id"]] == {
        **before[entry["concept_id"]],
        "target_term": "municipality",
        "notes": None,
    }


def test_an_approval_can_add_a_second_meaning(glossary):
    glossary.save(_curated())
    before = glossary.entries()
    glossary.research(("Gemeinde", "municipality", None, 0))
    for sense in ("", " Religious "):
        with pytest.raises(_scholarly_review.ScholarlyReviewError) as refused:
            glossary.approve(concept_id=None, sense=sense)
        assert refused.value.code == "glossary-suggestion-sense"
        db.session.rollback()

    glossary.approve(
        concept_id=None,
        sense="administrative",
        kind="name",
        verification="coined",
        accepted_target_forms=["municipalities"],
    )
    after = glossary.entries()
    assert before.items() <= after.items()
    (added,) = [entry for key, entry in after.items() if key not in before]
    assert {
        key: added[key]
        for key in (
            "source_term",
            "target_term",
            "sense",
            "kind",
            "verification",
            "source_forms",
            "accepted_target_forms",
        )
    } == {
        "source_term": "Gemeinde",
        "target_term": "municipality",
        "sense": "administrative",
        "kind": "name",
        "verification": "coined",
        "source_forms": ["Gemeinde"],
        "accepted_target_forms": ["municipalities"],
    }


def test_an_approval_knows_a_meaning_in_another_notation(glossary):
    glossary.save(_curated(sense="caf\u00e9"))
    glossary.research(("Gemeinde", "municipality", None, 0))
    with pytest.raises(_scholarly_review.ScholarlyReviewError) as refused:
        glossary.approve(concept_id=None, sense="Cafe\u0301")
    assert refused.value.code == "glossary-suggestion-sense"


def test_an_approval_is_refused_when_the_entry_changed_meanwhile(glossary):
    (entry,) = glossary.save(_curated())
    seen = glossary.page()["proposals"][0]
    glossary.research(("Gemeinde", "congregation", None, 0))
    glossary.save(
        _curated(
            verification="unverified",
            concept_id=entry["concept_id"],
            expected_revision=entry["revision"],
        ),
        key="two",
    )
    choices = {"concept_id": entry["concept_id"], "verification": "verified"}
    with pytest.raises(_scholarly_review.ScholarlyReviewError) as refused:
        glossary.approve(**choices, expected_proposal_id=seen["proposal_id"])
    assert refused.value.code == "glossary-proposal-conflict"
    db.session.rollback()

    current = glossary.page()["proposals"][0]
    glossary.approve(**choices, expected_proposal_id=current["proposal_id"])
    glossary.research(("Gemeinde", "parish", None, 0), key="second")
    with pytest.raises(_scholarly_review.ScholarlyReviewError) as refused:
        glossary.approve(**choices, expected_active_version=0)
    assert refused.value.code == "glossary-active-conflict"
    db.session.rollback()
    glossary.approve(**choices, expected_active_version=1)
    assert [entry["target_term"] for entry in glossary.entries().values()] == ["parish"]


def test_an_entry_found_by_its_translation_is_checked_too(glossary):
    (entry,) = glossary.save(_curated())
    seen = glossary.page()["proposals"][0]
    glossary.research(("Gemeinde", "congregation", None, 0))
    glossary.save(
        _curated(
            verification="unverified",
            concept_id=entry["concept_id"],
            expected_revision=entry["revision"],
        ),
        key="two",
    )
    with pytest.raises(_scholarly_review.ScholarlyReviewError) as refused:
        glossary.approve(
            verification="verified", expected_proposal_id=seen["proposal_id"]
        )
    assert refused.value.code == "glossary-proposal-conflict"


@pytest.mark.parametrize("route", ["edit", "approval"])
def test_an_edit_drops_no_spelling_of_a_full_entry(glossary, owner, route):
    forms = ["Gemeinde", *(f"Gemeinde {n}" for n in range(127))]
    (entry,) = glossary.save(_curated(source_forms=forms))
    if route == "edit":
        with pytest.raises(_workspace_api.BlockWorkspaceIntegrityError) as refused:
            owner(
                glossary.project,
                _workspace_api.persist_human_glossary_entry,
                project=glossary.project,
                concept_id=entry["concept_id"],
                expected_proposal_id=entry["revision_id"],
                source_term="Kirchengemeinde",
                target_term="congregation",
                notes=None,
                verification="verified",
                author_user_id=glossary.project.user_id,
            )
    else:
        glossary.research(("Gemeinde", "congregation", None, 0))
        with pytest.raises(_scholarly_review.ScholarlyReviewError) as refused:
            glossary.approve(concept_id=entry["concept_id"], source_term="gemeinde")
    assert refused.value.code == "glossary-source-forms"
    assert len(glossary.entries()[entry["concept_id"]]["source_forms"]) == 128


def test_an_approval_may_state_only_what_it_changes(glossary):
    (entry,) = glossary.save(_curated())
    glossary.research(("Gemeinde", "congregation", "from research", 0))
    glossary.approve(only=True, verification="unverified")
    approved = glossary.entries()[entry["concept_id"]]
    assert approved["verification"] == "unverified"
    assert approved["notes"] == "from research"


def test_an_approval_refuses_a_concept_of_another_term(glossary):
    (other,) = glossary.save(_term(source_term="Rat", target_term="council", sense=""))
    glossary.research(("Gemeinde", "municipality", None, 0))
    with pytest.raises(_scholarly_review.ScholarlyReviewError) as refused:
        glossary.approve(concept_id=other["concept_id"])
    assert refused.value.code == "glossary-suggestion-concept"


@pytest.mark.parametrize("rejected", [True, False])
def test_the_owner_can_add_a_term_that_research_only_suggested(glossary, rejected):
    glossary.research(("Rat", "council", None, 0))
    if rejected:
        glossary.reject()
        assert not glossary.entries()
    glossary.add("Rat", "rada")
    assert [entry["target_term"] for entry in glossary.entries().values()] == ["rada"]


def test_the_owner_can_add_a_headword_that_was_corrected(glossary):
    (entry,) = glossary.save(
        _term(source_term="cities", target_term="miasta", sense="")
    )
    with pytest.raises(ValueError, match="glossary-duplicate"):
        glossary.add("cities", "miasta")
    glossary.save(
        _term(
            source_term="city",
            target_term="miasto",
            sense="",
            concept_id=entry["concept_id"],
            expected_revision=entry["revision"],
        ),
        key="two",
    )
    glossary.add("cities", "miasta")
    assert len(glossary.entries()) == 2


# Agents propose terms.


def test_a_refused_batch_names_every_entry_at_fault(glossary):
    (entry,) = glossary.save(_term())
    block_id = glossary.plan.blocks[0].id
    nowhere = {"block_id": block_id, "quote": "nowhere in the book"}
    with pytest.raises(BlockContractError, match="glossary-quote-not-found") as refused:
        glossary.save(
            _term(source_term="Rat", occurrences=[nowhere]),
            _term(source_term="Ort"),
            _term(source_term="Amt", occurrences=[nowhere]),
            key="quotes",
        )
    assert "Entries 1, 3:" in refused.value.detail
    assert "nowhere" not in refused.value.detail

    # A wrong quote does not hide that another entry repeats a term.
    with pytest.raises(BlockContractError, match="glossary-quote-not-found") as refused:
        glossary.save(
            _term(source_term="Rat", occurrences=[nowhere]),
            _term(target_term="parish"),
            key="both",
        )
    assert "Entry 1:" in refused.value.detail
    assert (
        f"Entry 2 (concept_id {entry['concept_id']}, revision 1): "
        "glossary-concept-exists."
    ) in refused.value.detail
    assert len(glossary.entries()) == 1

    with pytest.raises(BlockContractError, match="glossary-concept-exists") as refused:
        glossary.save(
            _term(target_term="parish"),
            _term(source_term="Rat", sense=""),
            _term(source_term="Ort", expected_revision=4),
            _term(concept_id=entry["concept_id"], expected_revision=9),
            key="revisions",
        )
    detail = refused.value.detail
    assert f"Entry 1 (concept_id {entry['concept_id']}, revision 1)" in detail
    assert "Entry 2" not in detail
    assert (
        f"Entries 3 (no concept_id), 4 (concept_id {entry['concept_id']}, revision 1):"
    ) in detail
    assert len(glossary.entries()) == 1


def test_a_refused_batch_names_the_entry_and_the_existing_concept(glossary):
    (entry,) = glossary.save(_term())
    new = _term(source_term="Rat", target_term="council", sense="")
    with pytest.raises(BlockContractError, match="glossary-concept-exists") as refused:
        glossary.save(new, _term(target_term="parish"), key="two")
    assert "Entry 2" in refused.value.detail
    assert entry["concept_id"] in refused.value.detail
    assert "revision 1" in refused.value.detail

    with pytest.raises(BlockContractError, match="glossary-concept-exists") as refused:
        glossary.save(new, _term(source_term="Ort"), _term(source_term="Ort"), key="2b")
    assert "Entry 3" in refused.value.detail
    assert "entry 2 of this call" in refused.value.detail

    glossary.research(("Gemeinde", "congregation", None, 0))
    glossary.approve()
    with pytest.raises(BlockContractError, match="glossary-human-locked") as refused:
        glossary.save(new, _term(target_term="parish"), key="three")
    assert "Entry 2" in refused.value.detail
    assert glossary.save(new, key="four")


def test_a_corrected_headword_can_be_used_again(glossary):
    (entry,) = glossary.save(_term(source_term="cities", target_term="miasta"))
    glossary.save(
        _term(
            source_term="city",
            target_term="miasto",
            concept_id=entry["concept_id"],
            expected_revision=entry["revision"],
        ),
        key="two",
    )
    assert glossary.save(
        _term(source_term="cities", target_term="wielkie miasta"), key="three"
    )


def test_locked_terms_come_first_when_a_window_has_too_many(glossary):
    glossary.save(
        *(_term(target_term=f"rendering {n}", sense=f"sense {n}") for n in range(32))
    )
    glossary.save(
        *(
            _term(target_term=f"rendering {n}", sense=f"sense {n}")
            for n in range(32, 64)
        ),
        key="two",
    )
    entries = glossary.client.glossary_get(glossary.project.id, limit=100)["items"]
    entries[-1]["authority"] = "human_locked"

    class Window:
        block_ids = tuple(block.id for block in glossary.plan.blocks)
        order = 1

    slot = build_glossary_slot(glossary.record, glossary.plan, Window, entries=entries)
    terms = json.loads(slot.content)["terms"]
    assert terms[0]["concept_id"] == entries[-1]["concept_id"]
    assert len(terms) == 48
