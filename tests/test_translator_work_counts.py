"""What the Translator may do with a book for each packet, page and edit."""

from __future__ import annotations

from importlib import import_module
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import update
from test_translator_block_workflow_e2e import (
    _PASSIVE_EXECUTOR_PROFILE,
    _candidate,
    _state,
)
from translator_work_support import (
    Work,
    counted,
    db,
    measure,
    opened_application,
    operations,
    translate_rest,
    workspace,
)
from translator_work_support import app as app

_translator = workspace.__package__
api_client = import_module(f"{_translator}.api_client")
continuation = import_module(f"{_translator}.block_continuation")
database_utils = import_module(f"{_translator.split('.')[0]}.database_utils")
corrections = import_module(f"{_translator}.source_plan_correction_persistence")
glossary = import_module(f"{_translator}.glossary_persistence")
persistence = import_module(f"{_translator}.block_persistence")
analysis = import_module(f"{_translator}.analysis_persistence")
contract = import_module(f"{_translator}.block_contract")
models = import_module(f"{_translator}.models")
working_glossary = import_module(f"{_translator}.working_glossary")
VerifiedCache = import_module(f"{_translator}.verified_cache").VerifiedCache


def _steps(count: int) -> dict[str, Work]:
    with opened_application() as application:
        return dict(measure(application, count))


def test_a_book_is_verified_once_and_its_length_adds_no_statements() -> None:
    short, long = _steps(24), _steps(72)
    assert {name: work.plan_checks for name, work in long.items()} == {
        "create the project": 1,
        "first packet": 0,
        "delivery after a submission": 0,
        "a page of the workspace": 0,
        "an edit": 0,
        "the finished document": 0,
    }
    assert all(work.plan_checks_while_writing == 0 for work in long.values())
    for per_step in ("statements", "texts_while_writing"):
        assert {name: getattr(work, per_step) for name, work in short.items()} == {
            name: getattr(work, per_step) for name, work in long.items()
        }
    # An edit reads its own block, and nothing else of the book.
    assert short["an edit"].texts == long["an edit"].texts


def test_prepared_rows_are_what_the_session_would_store(app: Any) -> None:
    _user, _project, record, _operation, _plan = _state(passive=True)
    model = models.TranslationSourceAnchor
    columns = [column.name for column in model.__table__.columns]
    stored = list(db.session.query(model).order_by(model.order_index))
    values = [{name: getattr(row, name) for name in columns} for row in stored]
    db.session.query(model).delete()
    db.session.commit()

    missing = {"created_at": None}
    write = database_utils.prepare_insert(
        db.session, [model(**{**value, **missing}) for value in values]
    )
    assert not db.session.new and db.session.query(model).count() == 0
    write()
    db.session.commit()
    again = list(db.session.query(model).order_by(model.order_index))
    for row, value in zip(again, values, strict=True):
        assert row.created_at is not None
        assert {
            name: getattr(row, name) for name in columns if name not in missing
        } == {name: kept for name, kept in value.items() if name not in missing}
    assert persistence.rehydrate_source_plan(record, fresh=True)


def test_an_edit_before_a_run_begins_is_frozen_with_it(app: Any) -> None:
    user, project, record, operation, plan = _state(passive=True)
    operations.finish_operation(operation, "failed", message="Ended.")
    db.session.commit()
    translate_rest(project, record, plan)
    frozen = continuation.freeze_protected_targets(record)
    before = frozen()
    assert frozen() is before
    assert len(before["targets"]) == len(plan.blocks)

    block = plan.blocks[1]
    workspace.persist_manual_candidate(
        project,
        block.id,
        _candidate(plan, record, block, "Nowe zdanie. I drugie."),
        1,
        author_user_id=user.id,
    )
    after = frozen()
    changed = [
        new["block_id"]
        for old, new in zip(before["targets"], after["targets"], strict=True)
        if old != new
    ]
    assert changed == [block.id]
    assert continuation.verify_protected_targets(record, after)
    with pytest.raises(contract.BlockContractError, match="block-continuation-drift"):
        continuation.verify_protected_targets(record, before)


def _damage(model: Any, **values: Any) -> None:
    """Change rows behind the back of the application, as a broken disk would."""

    db.session.commit()
    db.session.execute(
        update(model).values(**values).execution_options(synchronize_session=False)
    )
    db.session.commit()


def test_a_verified_plan_still_answers_to_its_row_and_its_project(app: Any) -> None:
    _user, project, record, _operation, plan = _state(passive=True)
    known = persistence.rehydrate_source_plan(record)
    assert known.plan_hash == plan.plan_hash
    assert persistence.rehydrate_source_plan(record) is known

    record.source_filename = "another-book.pdf"
    with pytest.raises(contract.BlockContractError, match="persisted-plan-filename"):
        persistence.rehydrate_source_plan(record)
    db.session.rollback()
    record.coverage_witness = {**record.coverage_witness, "content_hash": "0" * 64}
    with pytest.raises(contract.BlockContractError, match="persisted-plan-coverage"):
        persistence.rehydrate_source_plan(record)
    db.session.rollback()
    project.source_content_hash = "0" * 64
    with pytest.raises(contract.BlockContractError, match="source-pin"):
        persistence.rehydrate_source_plan(record)
    db.session.rollback()


def test_a_run_and_a_correction_read_the_whole_book_anew(app: Any) -> None:
    user, project, record, operation, plan = _state(passive=True)
    operations.finish_operation(operation, "failed", message="Ended.")
    db.session.commit()
    queue = SimpleNamespace(
        enqueue=lambda *_args, **_kwargs: "job", get_status=lambda _job: None
    )
    client = api_client.TranslatorClient(
        SimpleNamespace(get_task_queue=lambda _addon: queue),
        {"current_user_id": user.id},
    )
    with counted() as started:
        client.start_block_translation(
            project.id, executor_profile=_PASSIVE_EXECUTOR_PROFILE
        )
    assert started.plan_checks == 1
    operations.finish_operation(
        operations.find_active_operation(project.id, owner_user_id=user.id),
        "cancelled",
        message="Ended.",
    )
    db.session.commit()

    # This session has read the rows that another one changes.
    assert record.anchors[0].source_hash != "0" * 64
    with db.engine.begin() as elsewhere:
        elsewhere.execute(
            update(models.TranslationSourceAnchor).values(source_hash="0" * 64)
        )
    assert persistence.rehydrate_source_plan(record).plan_hash == plan.plan_hash
    with pytest.raises(contract.BlockContractError):
        persistence.rehydrate_source_plan(record, fresh=True)
    with pytest.raises(corrections.SourcePlanCorrectionError):
        corrections.correct_active_source_plan(
            project,
            owner_user_id=user.id,
            block_id=plan.blocks[0].id,
            action="merge_next",
            expected_source_plan_id=record.id,
            expected_active_version=1,
            idempotency_key="damaged",
        )


def test_the_census_of_a_book_is_verified_once(app: Any) -> None:
    _user, _project, record, _operation, _plan = _state(passive=True)
    census = analysis.persist_semantic_census(record)
    db.session.commit()
    analysis.rehydrate_semantic_census(census, record)

    _damage(models.TranslationSemanticOccurrence, occurrence_hash="0" * 64)
    assert analysis.persist_semantic_census(record).id == census.id
    analysis._verified_censuses.clear()
    with pytest.raises(contract.BlockContractError, match="occurrence"):
        analysis.persist_semantic_census(record)


def test_a_proposed_term_is_verified_once_and_nobody_can_change_it(app: Any) -> None:
    _user, project, record, _operation, _plan = _state(passive=True)
    working_glossary.propose_glossary(
        project,
        source_plan_id=record.id,
        entries=[
            {
                "source_term": "door",
                "target_term": "drzwi",
                "source_forms": ["doors"],
                "expected_revision": 0,
            }
        ],
        idempotency_key="door",
    )
    db.session.commit()
    [revision] = models.TranslationGlossaryRevision.query.all()
    first = glossary.rehydrate_glossary_revision(revision, record)
    first.usage["source_forms"].append("changed by a caller")
    again = glossary.rehydrate_glossary_revision(revision, record)
    assert again.usage["source_forms"] == ["door", "doors"]

    for column, value in {"author_type": "human", "concept_id": "another"}.items():
        setattr(revision, column, value)
        with (
            db.session.no_autoflush,
            pytest.raises(contract.BlockContractError, match="glossary-revision-owner"),
        ):
            glossary.rehydrate_glossary_revision(revision, record)
        db.session.rollback()


def test_a_plan_without_blocks_counts_as_what_it_still_holds() -> None:
    plans = persistence.verified_source_plans
    weigh = plans.__dict__["_weigh"]
    book = SimpleNamespace(
        blocks=(), snapshot=SimpleNamespace(output_html="x" * 80_000)
    )
    assert weigh(book) == 11


def test_the_cache_keeps_the_newest_up_to_a_weight() -> None:
    cache = VerifiedCache(5, weigh=len)
    cache.put("a", "12")
    cache.put("b", "12")
    assert cache.get("a") == "12"
    cache.put("c", "12")
    assert cache.keys() == ["a", "c"]
    # A value that replaces another one weighs instead of it.
    cache.put("a", "123")
    assert cache.keys() == ["c", "a"]
    cache.put("whole book", "123456789")
    assert cache.keys() == ["whole book"]
    cache.clear()
    assert cache.get("whole book") is None
