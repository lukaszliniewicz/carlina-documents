"""How an owner correction scales with the size of a Translator project.

A dense synthetic book (every block translated except one in fifty, one
glossary concept, one flag and one and a half reader notes per block) is
corrected once. The statement count of the correction is pinned here; the
wall-clock benchmark runs only when ``CARLINA_CORRECTION_BENCHMARK`` names the
block counts to time, for example ``CARLINA_CORRECTION_BENCHMARK=100,300``.
Both run on a WAL database, as the application does, so the correction reads
the predecessor's records before it takes the writer, and the reported
writer time covers only what remains under the lock.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass
from importlib import import_module
from typing import Any

import pytest
from flask import Flask, current_app
from flask_login import login_user, logout_user
from sqlalchemy import event
from test_translator_block_workspace_api import _candidate, _plan, _project
from test_translator_block_workspace_api import app as fixture_app  # noqa: F401

from iarf_assistant.extensions import db
from iarf_assistant.models import User

_TRANSLATOR = "iarf_assistant.addons.translator"
_block_workspace = import_module(f"{_TRANSLATOR}.block_workspace_api")
_corrections = import_module(f"{_TRANSLATOR}.source_plan_correction_persistence")
_query_metrics = import_module("iarf_assistant.core.persistence.query_metrics")
_review_records = import_module(f"{_TRANSLATOR}.review_records")
_scholarly = import_module(f"{_TRANSLATOR}.scholarly_review")
_working_glossary = import_module(f"{_TRANSLATOR}.working_glossary")

pytestmark = pytest.mark.usefixtures("fixture_app")


@pytest.fixture(autouse=True)
def _wal_journal(fixture_app: Flask) -> None:  # noqa: F811
    """Correct on a WAL database, as the application does."""

    with db.engine.connect() as connection:
        connection.exec_driver_sql("PRAGMA journal_mode=WAL")


@dataclass
class _Book:
    project: Any
    plan: Any
    record: Any
    owner: Any


def _dense_book(app: Flask, blocks: int) -> _Book:
    project = _project(f"Dense{blocks}")
    html = (
        "<html><body>"
        + "".join(
            f"<p>Paragraph {index} names the term{index} widget and moves on.</p>"
            for index in range(blocks)
        )
        + "</body></html>"
    )
    plan, record = _plan(project, html)
    owner = db.session.get(User, project.user_id)
    actor = _scholarly.ReviewActor("owner", project.user_id)
    for index, block in enumerate(plan.blocks):
        if index % 50 == 49:
            continue
        _block_workspace.persist_manual_candidate(
            project,
            block.id,
            _candidate(
                plan,
                record,
                block,
                f"Akapit {index} nazywa termin{index} widżet i idzie dalej.",
            ),
            0,
            author_user_id=project.user_id,
        )
    db.session.commit()
    for start in range(0, blocks, 32):
        _working_glossary.propose_glossary(
            project,
            source_plan_id=record.id,
            entries=[
                {
                    "source_term": f"term{index}",
                    "target_term": f"termin{index}",
                    "occurrences": [
                        {"block_id": plan.blocks[index].id, "quote": f"term{index}"}
                    ],
                }
                for index in range(start, min(start + 32, blocks))
            ],
            idempotency_key=f"dense-glossary-{start}",
        )
    db.session.commit()
    for index, block in enumerate(plan.blocks):
        _scholarly.create_reader_note(
            project,
            block_id=block.id,
            body=f"Note on paragraph {index}.",
            actor=actor,
        )
        if index % 2 == 0:
            _scholarly.create_reader_note(
                project,
                block_id=block.id,
                body=f"Anchored remark {index}.",
                actor=actor,
                anchor={
                    "kind": "source",
                    "anchor_text": "widget",
                    "occurrence_index": 0,
                },
            )
        _review_records.create_flag(
            project,
            block_id=block.id,
            kind="assumption",
            body=f"Check paragraph {index}.",
            actor=actor,
            idempotency_key=f"dense-flag-{index}",
        )
    db.session.commit()
    return _Book(project=project, plan=plan, record=record, owner=owner)


def _merge_first_pair(app: Flask, book: _Book, key: str) -> dict[str, Any]:
    with app.test_request_context("/correct"):
        login_user(book.owner)
        try:
            return _corrections.correct_active_source_plan(
                book.project,
                block_id=book.plan.blocks[0].id,
                action="merge_next",
                expected_source_plan_id=book.record.id,
                expected_active_version=1,
                idempotency_key=key,
                owner_user_id=book.project.user_id,
            )
        finally:
            logout_user()


@dataclass
class _Timing:
    wall: float
    cpu: float
    writer: float
    statements: int
    early_reads: bool


def _timed_correction(book: _Book, key: str) -> tuple[_Timing, dict[str, Any]]:
    """Time one correction; ``writer`` runs from its first write to its commit.

    The first write is the active-plan pointer lock, which takes the SQLite
    writer; the commit releases it.
    """

    marks: dict[str, float] = {}
    handed: list[Any] = []
    carry = _corrections._carry_plan_state

    def recording(*args: Any, **kwargs: Any) -> Any:
        handed.append(kwargs.get("prefetched"))
        return carry(*args, **kwargs)

    def on_execute(*args: Any) -> None:
        statement = str(args[2]).lstrip().upper()
        if "lock" not in marks and statement.startswith(("UPDATE", "INSERT", "DELETE")):
            marks["lock"] = time.perf_counter()

    def on_commit(*_args: Any) -> None:
        marks["commit"] = time.perf_counter()

    db.session.expire_all()
    event.listen(db.engine, "before_cursor_execute", on_execute)
    event.listen(db.engine, "commit", on_commit)
    _corrections._carry_plan_state = recording
    started, cpu_started = time.perf_counter(), time.process_time()
    try:
        with _query_metrics.measure_queries() as metrics:
            result = _merge_first_pair(current_app, book, key)
    finally:
        _corrections._carry_plan_state = carry
        event.remove(db.engine, "before_cursor_execute", on_execute)
        event.remove(db.engine, "commit", on_commit)
    timing = _Timing(
        wall=time.perf_counter() - started,
        cpu=time.process_time() - cpu_started,
        writer=marks["commit"] - marks["lock"],
        statements=metrics.statement_count,
        early_reads=bool(handed) and handed[0] is not None,
    )
    return timing, result


def test_correction_statements_do_not_grow_with_the_book():
    """Every carry routine reads and writes per table, not per record."""

    counts = []
    for blocks in (10, 30):
        timing, result = _timed_correction(
            _dense_book(current_app, blocks), f"dense-merge-{blocks}"
        )
        carried = result["carried"]["counts"]
        assert carried["targets"] == blocks - 1
        assert carried["glossary_concepts"] == blocks
        assert carried["reader_notes"] == blocks + blocks // 2
        assert carried["flags"] == blocks
        assert timing.early_reads
        counts.append(timing.statements)
    assert counts[1] == counts[0]


def _benchmark_sizes() -> list[int]:
    raw = os.environ.get("CARLINA_CORRECTION_BENCHMARK", "")
    return [int(value) for value in raw.split(",") if value.strip()]


@pytest.mark.skipif(not _benchmark_sizes(), reason="benchmark not requested")
def test_correction_benchmark():
    for blocks in _benchmark_sizes():
        timing, result = _timed_correction(
            _dense_book(current_app, blocks), f"dense-merge-{blocks}"
        )
        counts = result["carried"]["counts"]
        print(
            f"\n{blocks} blocks: writer held {timing.writer:.2f} s "
            f"({'after' if timing.early_reads else 'before'} the reads), "
            f"wall {timing.wall:.2f} s, cpu {timing.cpu:.2f} s, "
            f"{timing.statements} statements, targets={counts['targets']} "
            f"glossary={counts['glossary_concepts']} "
            f"notes={counts['reader_notes']} flags={counts['flags']}"
        )
