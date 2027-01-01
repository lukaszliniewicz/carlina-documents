"""A run that starts again after a packet does not go through finished work."""

from __future__ import annotations

import json
import sqlite3
from collections import Counter
from collections.abc import Callable
from contextlib import closing
from importlib import import_module
from typing import Any

import pytest
from sqlalchemy import delete, text, update
from test_translator_block_workflow_e2e import (
    ExternalWorkPending,
    _DeterministicProvider,
    _generated,
    _PassiveHarness,
    _state,
)
from translator_work_support import app as app
from translator_work_support import counted, db, models, workspace

_translator = workspace.__package__
contract = import_module(f"{_translator}.block_contract")
runtime = import_module(f"{_translator}.block_workflow_runtime")
windows = import_module(f"{_translator}.block_window_runtime")
execution = import_module(f"{_translator}.window_execution")
attempts = import_module(f"{_translator}.analysis_attempts")

Attempt = models.TranslationWindowAttempt


def _paragraphs(count: int) -> str:
    return "".join(
        f"<p>Sentence number {index} of this book.</p>" for index in range(count)
    )


class _Run:
    """A whole book that one agent translates, packet by packet."""

    def __init__(self, application: Any, *, count: int = 6, analysis: bool = False):
        user, project, self.record, operation, plan = _state(
            passive=True,
            passive_analysis=analysis,
            extra_html=_paragraphs(count),
            whole_book=True,
        )
        self.harness = _PassiveHarness(application, user, project, operation)
        self.provider = _DeterministicProvider(plan, self.record)
        self.operation_id = operation.id
        self.block_count = len(plan.blocks)
        self.result: dict[str, Any] | None = None

    def deliver(self) -> bool:
        """Run one delivery and answer its packet; false once the book is done."""

        try:
            _operation, self.result = self.harness.run()
        except ExternalWorkPending as pending:
            work_item_id = pending.work_item_id
        else:
            return False
        claimed, request = self.harness.claim(work_item_id)
        self.harness.submit(
            claimed, _generated(self.provider, claimed.request["source"], request)
        )
        self.harness.reenter()
        return True

    def finish(self, each: Callable[[], None] = lambda: None) -> dict[str, Any]:
        while self.deliver():
            each()
        assert self.result is not None
        return self.result

    def finished(self) -> tuple[Any, ...]:
        operation = self.harness.operation
        issued, _covered, _last = runtime._durable_issued_windows(
            operation=operation, source_plan=self.record
        )
        receipts = windows.finished_window_receipts(
            operation=operation, source_plan=self.record, windows=issued
        )
        db.session.rollback()
        return tuple(receipts)


def _counting(monkeypatch: pytest.MonkeyPatch, owner: Any, name: str) -> Counter[str]:
    calls: Counter[str] = Counter()
    real = getattr(owner, name)

    def call(*args: Any, **options: Any) -> Any:
        calls[name] += 1
        return real(*args, **options)

    monkeypatch.setattr(owner, name, call)
    return calls


def test_finished_windows_are_read_again_only_at_the_end(
    app: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = _Run(app, count=10)
    calls = _counting(monkeypatch, runtime, "recover_staged_window_attempt")
    read: list[int] = []
    statements: list[int] = []
    more = True
    while more:
        before = calls.total()
        with counted() as work:
            more = run.deliver()
        read.append(calls.total() - before)
        statements.append(work.statements)

    result = run.result
    assert result is not None and result["translated_block_count"] == run.block_count
    finished = len(result["window_attempt_ids"])
    # Each delivery looks at the window it was given, and at the next one.
    assert max(read[:-1]) <= 2
    assert read[-1] >= finished - 1
    assert statements[-2] == statements[-4]
    in_use = {
        row.block_id: row.revision_id
        for row in db.session.query(models.TranslationTargetBlockActive).filter_by(
            source_plan_id=run.record.id
        )
    }
    assert sorted(result["active_revision_ids"]) == sorted(in_use.values())
    assert len(result["alignment_revision_ids"]) == run.block_count


@pytest.mark.parametrize("partial", [False, True])
def test_damage_to_a_finished_window_is_found_at_the_end(
    app: Any, monkeypatch: pytest.MonkeyPatch, partial: bool
) -> None:
    run = _Run(app)
    for _ in range(4):
        assert run.deliver()
    first = run.finished()[0]
    db.session.execute(
        update(Attempt)
        .where(Attempt.id == first.attempt_id)
        .values(packet_hash="0" * 64)
    )
    db.session.commit()
    if partial:

        def refuse(*_answer: Any, **_options: Any) -> None:
            raise contract.BlockContractError("compact-markup-cardinality")

        monkeypatch.setattr(execution, "normalize_window_response", refuse)
    with pytest.raises(contract.BlockContractError, match="window-packet-hash"):
        run.finish()


def test_damage_to_the_analysis_is_found_at_the_end(app: Any) -> None:
    run = _Run(app, analysis=True)
    while not db.session.query(models.TranslationContextBaseline).count():
        assert run.deliver()
    attempt = models.TranslationAnalysisAttempt
    damaged = db.session.query(attempt.id).limit(1)
    db.session.execute(
        update(attempt)
        .where(attempt.id == damaged.scalar())
        .values(packet_hash="0" * 64)
    )
    db.session.commit()
    with pytest.raises(contract.BlockContractError):
        run.finish()


def test_a_lost_answer_behind_the_analysis_is_found_at_the_end(app: Any) -> None:
    run = _Run(app, analysis=True)
    while not db.session.query(models.TranslationContextBaseline).count():
        assert run.deliver()
    attempt = models.TranslationAnalysisAttempt
    lost = db.session.query(attempt.id).limit(1).scalar()
    db.session.execute(text("PRAGMA foreign_keys=OFF"))
    db.session.execute(delete(attempt).where(attempt.id == lost))
    db.session.commit()
    with pytest.raises(
        contract.BlockContractError, match="evidence-reuse-artifact-lineage"
    ):
        run.finish()


def test_a_window_counts_as_finished_while_its_texts_are_in_use(app: Any) -> None:
    run = _Run(app)
    for _ in range(5):
        assert run.deliver()
    finished = run.finished()
    assert len(finished) >= 3
    issued, _covered, _last = runtime._durable_issued_windows(
        operation=run.harness.operation, source_plan=run.record
    )
    last = finished[2]
    settings = db.session.get(Attempt, last.attempt_id).settings_json
    for window, receipt in zip(issued, finished, strict=False):
        db.session.rollback()
        assert receipt == windows.recover_staged_window_attempt(
            operation=run.harness.operation,
            source_plan=run.record,
            window=window,
            expected_settings=settings,
        )

    pointer = models.TranslationTargetAlignmentActive
    alignment = models.TranslationAlignmentRevision
    for change in (
        update(Attempt)
        .where(Attempt.id == last.attempt_id)
        .values(dispatch_state="staging_failed"),
        update(alignment)
        .where(alignment.id == last.alignment_revision_ids[0])
        .values(review_state="approved"),
        update(pointer)
        .where(pointer.block_id == last.block_ids[0])
        .values(version=pointer.version + 1),
    ):
        db.session.execute(change.execution_options(synchronize_session=False))
        assert (
            windows.finished_window_receipts(
                operation=run.harness.operation, source_plan=run.record, windows=issued
            )
            == finished[:2]
        )
        db.session.rollback()


def test_an_active_window_is_recovered_while_somebody_else_writes(app: Any) -> None:
    run = _Run(app)
    for _ in range(3):
        assert run.deliver()
    first = run.finished()[0]
    settings = db.session.get(Attempt, first.attempt_id).settings_json
    issued, _covered, _last = runtime._durable_issued_windows(
        operation=run.harness.operation, source_plan=run.record
    )
    db.session.connection().exec_driver_sql("PRAGMA busy_timeout=50")
    db.session.rollback()
    with closing(sqlite3.connect(db.engine.url.database)) as other:
        other.execute("BEGIN IMMEDIATE")
        assert first == windows.recover_staged_window_attempt(
            operation=run.harness.operation,
            source_plan=run.record,
            window=issued[0],
            expected_settings=settings,
        )


def test_a_window_that_was_stored_but_not_used_yet_is_recovered(
    app: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = _Run(app)
    for _ in range(3):
        assert run.deliver()
    real = runtime.finalize_staged_window_attempt

    def stop(*_args: Any, **_options: Any) -> None:
        raise RuntimeError("The computer was switched off.")

    monkeypatch.setattr(runtime, "finalize_staged_window_attempt", stop)
    with pytest.raises(RuntimeError, match="switched off"):
        run.deliver()
    monkeypatch.setattr(runtime, "finalize_staged_window_attempt", real)
    db.session.rollback()
    before = len(run.finished())
    staged = db.session.query(Attempt).filter_by(dispatch_state="staged").count()
    assert staged == before + 1
    db.session.rollback()

    run.harness.reenter()
    result = run.finish()
    assert result["translated_block_count"] == run.block_count
    # No window was translated twice.
    assert db.session.query(Attempt).count() == len(result["window_attempt_ids"])


def test_a_finished_analysis_is_not_gone_through_again(
    app: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = _Run(app, analysis=True)
    settled = _counting(monkeypatch, runtime, "_settle_map")
    planned = _counting(monkeypatch, runtime, "_analysis_scopes_for_operation")
    baselines = db.session.query(models.TranslationContextBaseline)
    while not baselines.filter_by(operation_id=run.operation_id).count():
        assert run.deliver()
    settled.clear()
    planned.clear()
    result = run.finish()
    assert not settled and not planned
    assert result["translated_block_count"] == run.block_count
    baseline = baselines.filter_by(operation_id=run.operation_id).one()
    assert result["analysis_artifact_ids"] == {
        item.item_kind: item.artifact_revision_id
        for item in baseline.items
        if item.artifact_revision_id is not None
    }
    assert len(result["analysis_artifact_ids"]) == 3


def test_each_part_of_an_analysis_is_verified_once_in_a_delivery(
    app: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = _Run(app, count=12, analysis=True)

    def counter(**options: Any) -> int:
        # At most three blocks fit one analysis packet.
        try:
            payload = json.loads(options["messages"][-1]["content"])
        except KeyError, TypeError, ValueError:
            return 1
        blocks = payload.get("source_blocks") if isinstance(payload, dict) else None
        return 10 if blocks is None or len(blocks) <= 3 else 1_000_000

    run.harness.service.token_counter = counter
    verified = _counting(monkeypatch, attempts, "_verify_dispatch_transcript")
    rows = db.session.query(models.TranslationAnalysisAttempt)
    costs: list[tuple[int, int]] = []
    while not db.session.query(models.TranslationContextBaseline).count():
        verified.clear()
        assert run.deliver()
        costs.append((rows.count(), verified.total()))
    assert len(costs) > 5
    # One more finished part costs one more verification, not one more round.
    assert len({verified_now - parts for parts, verified_now in costs[1:-1]}) == 1
