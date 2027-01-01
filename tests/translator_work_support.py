"""Count what the Translator does with a book, and time it on larger ones.

The counts are the same on a busy machine, so tests can set limits on them
(``test_translator_work_counts.py``). Run the file itself for times::

    pixi run python tests/translator_work_support.py 150 1500
"""

from __future__ import annotations

import sys
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from unittest.mock import patch

from sqlalchemy import event
from test_translator_block_workflow_e2e import (
    ExternalWorkPending,
    _candidate,
    _DeterministicProvider,
    _generated,
    _PassiveHarness,
    _persistence,
    _state,
    _translator,
    db,
    import_module,
)
from test_translator_block_workflow_e2e import app as _app

from carlina.content_codec import ContentCodec

workspace = import_module(f"{_translator}.block_workspace_api")
alignment = import_module(f"{_translator}.alignment_persistence")
targets = import_module(f"{_translator}.target_persistence")
operations = import_module(f"{_translator}.operations")
models = import_module(f"{_translator}.models")
app = _app

_WRITES = ("INSERT", "UPDATE", "DELETE", "REPLACE", "BEGIN IMMEDIATE")


@dataclass(slots=True)
class Work:
    """What one piece of work cost."""

    statements: int = 0
    # How often a whole source plan was read back and checked, and how often
    # while nobody else could write to the database.
    plan_checks: int = 0
    plan_checks_while_writing: int = 0
    # How many texts were encoded or decoded for the database, and how many of
    # them in that time.
    texts: int = 0
    texts_while_writing: int = 0
    seconds: float = 0.0
    writing: list[float] = field(default_factory=list)

    def __str__(self) -> str:
        return (
            f"{self.seconds:8.2f} s {self.statements:7} statements "
            f"{self.plan_checks:4} plan checks ({self.plan_checks_while_writing} "
            f"while writing) {self.texts:7} texts ({self.texts_while_writing} while "
            f"writing)  longest write {max(self.writing, default=0):6.2f} s"
        )


@contextmanager
def counted() -> Iterator[Work]:
    """Count the work of everything inside, in this process."""

    work = Work()
    engine = db.engine
    since: dict[int, float] = {}
    check = _persistence._rehydrate

    def on_statement(
        connection: Any, _cursor: Any, statement: str, *_rest: Any
    ) -> None:
        work.statements += 1
        if statement.lstrip().upper().startswith(_WRITES):
            since.setdefault(id(connection.connection.dbapi_connection), time.time())

    def on_end(connection: Any) -> None:
        started = since.pop(id(connection.connection.dbapi_connection), None)
        if started is not None:
            work.writing.append(time.time() - started)

    def counting(method: Any) -> Any:
        def counted_text(codec: Any, *args: Any, **options: Any) -> Any:
            work.texts += 1
            work.texts_while_writing += bool(since)
            return method(codec, *args, **options)

        return counted_text

    def counted_check(record: Any) -> Any:
        work.plan_checks += 1
        work.plan_checks_while_writing += bool(since)
        return check(record)

    event.listen(engine, "before_cursor_execute", on_statement)
    event.listen(engine, "commit", on_end)
    event.listen(engine, "rollback", on_end)
    started = time.time()
    try:
        with (
            patch.object(_persistence, "_rehydrate", counted_check),
            patch.object(
                ContentCodec, "encode_text", counting(ContentCodec.encode_text)
            ),
            patch.object(
                ContentCodec, "decode_text", counting(ContentCodec.decode_text)
            ),
        ):
            yield work
    finally:
        work.seconds = time.time() - started
        event.remove(engine, "before_cursor_execute", on_statement)
        event.remove(engine, "commit", on_end)
        event.remove(engine, "rollback", on_end)


def paragraphs(count: int) -> str:
    return "".join(
        f"<h2>Chapter {index // 12 + 1}</h2>"
        if index % 12 == 0
        else f"<p>This is the first sentence of paragraph {index}. Here is <em>another"
        f"</em> one, and it is longer. The third one ends the paragraph.</p>"
        for index in range(count)
    )


def translate_rest(project: Any, record: Any, plan: Any) -> None:
    """Give every other block a target, as a finished translation has."""

    done = {
        block_id
        for (block_id,) in db.session.query(
            models.TranslationTargetBlockActive.block_id
        ).filter_by(source_plan_id=record.id)
    }
    pairs = []
    for block in plan.blocks:
        if block.id in done:
            continue
        candidate = _candidate(plan, record, block, "Zdanie po polsku. I drugie.")
        revision = targets.persist_target_revision(
            record,
            candidate,
            target_language=project.target_lang,
            author_type="model",
            verified_plan=plan,
        )
        spans = alignment.persist_target_span_set(record, revision, verified_plan=plan)
        group = alignment.persist_alignment_revision(record, spans, verified_plan=plan)
        pairs.append((revision, group))
    targets.activate_initial_target_revisions(record, pairs, verified_plan=plan)
    db.session.commit()


def deliver(harness: _PassiveHarness) -> str:
    """Run one delivery until it waits for an agent; return the work item."""

    try:
        harness.run()
    except ExternalWorkPending as pending:
        db.session.commit()
        return pending.work_item_id
    return ""


def measure(application: Any, count: int) -> Iterator[tuple[str, Work]]:
    """Take a book of this length through the usual work of the Translator."""

    with counted() as work:
        user, project, record, operation, plan = _state(
            passive=True, extra_html=paragraphs(count)
        )
    yield "create the project", work
    harness = _PassiveHarness(application, user, project, operation)
    with counted() as work:
        item = deliver(harness)
    yield "first packet", work
    provider = _DeterministicProvider(plan, record)
    claimed, request = harness.claim(item)
    harness.submit(
        claimed, _generated(provider, "translator_block_translation_window", request)
    )
    harness.reenter()
    with counted() as work:
        deliver(harness)
    yield "delivery after a submission", work
    operations.finish_operation(harness.operation, "completed")
    db.session.commit()
    translate_rest(project, record, plan)
    with counted() as work:
        workspace.build_workspace_payload(project, offset=0, limit=20)
    yield "a page of the workspace", work
    block = plan.blocks[-1]
    with counted() as work:
        workspace.persist_manual_candidate(
            project,
            block.id,
            _candidate(plan, record, block, "Poprawione zdanie."),
            1,
            author_user_id=user.id,
        )
    yield "an edit", work
    with counted() as work:
        targets.render_persisted_target_document(record)
        db.session.commit()
    yield "the finished document", work


@contextmanager
def opened_application() -> Iterator[Any]:
    """Open the application on an empty database of its own."""

    with tempfile.TemporaryDirectory() as folder:
        yield from app.__wrapped__(Path(folder))  # type: ignore[attr-defined]


def main(counts: list[int]) -> None:
    for count in counts:
        with opened_application() as application:
            print(f"{count} blocks")
            for name, work in measure(application, count):
                print(f"  {name:28}{work}")


if __name__ == "__main__":
    main([int(value) for value in sys.argv[1:]] or [150])
