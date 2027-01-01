"""A lost worker, a busy renderer and an absent agent do not cost a book its work."""

from __future__ import annotations

import json
import socket
import sqlite3
import threading
import time
from importlib import import_module
from pathlib import Path
from typing import Any

import httpx
import pytest
from filelock import FileLock
from passive_run_support import passive_run
from test_doc_processor_render_pool import _fake_script
from test_mcp_gateway import gateway

__all__ = ["gateway"]  # A fixture, which pytest finds by its name.

_ROOT = "iarf" + "_assistant"
_jobs = import_module(f"{_ROOT}.core.mcp_jobs")
_models = import_module(f"{_ROOT}.models")
_queue = import_module(f"{_ROOT}.core.task_queue")
_render = import_module(f"{_ROOT}.addons.doc_processor.parsers.pdf_render_pool")
_worker = import_module(f"{_ROOT}.addons.doc_processor.worker")
db = import_module(f"{_ROOT}.extensions").db


def _give_up(run: Any, job_id: str, **payload: Any) -> None:
    _worker.worker._lost_job(
        "process_document",
        {"document_id": "synthetic", "user_id": 1, **payload},
        run.queue,
        job_id,
        _queue.WorkerLostError(),
    )


def test_an_agent_run_whose_job_ended_its_workers_can_be_resumed(
    tmp_path: Path,
) -> None:
    with passive_run(tmp_path, pages=2, batches=[(1, 1), (2, 2)]) as run:
        assert run.poll() is None
        run.answer_all()
        _give_up(run, "another-job", mcp_execution_id=run.execution_id)
        assert run.state()[0].status == "processing"
        _give_up(run, run.job_id, mcp_execution_id=run.execution_id)
        document, execution = run.state()
        assert (document.status, execution.status) == ("suspended", "suspended")
        reason = document.settings["mcp_recovery"]["reason"]
        assert reason["error_code"] == "worker_lost"


def test_a_book_without_agents_says_that_its_workers_ended(tmp_path: Path) -> None:
    with passive_run(tmp_path, pages=1, batches=[(1, 1)]) as run:
        document, _execution = run.state()
        settings = dict(document.settings or {})
        for key in ("mcp_execution_id", "mcp_execution_mode"):
            settings.pop(key, None)
        document.settings = {**settings, "active_job_id": "job"}
        document.status = "processing"
        db.session.commit()
        _give_up(run, "job")
        document, _execution = run.state()
        assert document.status == "error"
        assert "worker process ended" in document.error_message


@pytest.mark.parametrize("agents", [True, False])
def test_a_project_hears_of_a_lost_job_at_the_second_attempt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, agents: bool
) -> None:
    documents = import_module(f"{_worker.__package__}.models")
    projects = import_module(f"{_worker.__package__}.project_service")
    with passive_run(tmp_path, pages=1, batches=[(1, 1)]) as run:
        if agents:
            assert run.poll() is None
        job_id = run.job_id if agents else "job"
        document, _execution = run.state()
        if not agents:
            settings = dict(document.settings or {})
            for key in ("mcp_execution_id", "mcp_execution_mode"):
                settings.pop(key, None)
            document.settings = {**settings, "active_job_id": job_id}
            document.status = "processing"
        project = documents.DocumentProject(user_id=1, name="Project")
        project_run = documents.ProjectRun(
            project=project, user_id=1, status="processing"
        )
        entry = documents.ProjectRunDocument(
            run=project_run, document=document, status="processing", job_id=job_id
        )
        db.session.add_all([project, project_run, entry])
        db.session.commit()
        entry_id = entry.id
        payload = {"project_run_document_id": entry_id}
        if agents:
            payload["mcp_execution_id"] = run.execution_id
        real = projects.sync_project_run_document

        def busy(*_arguments: Any, **_options: Any) -> None:
            raise sqlite3.OperationalError("database is locked")

        monkeypatch.setattr(projects, "sync_project_run_document", busy)
        with pytest.raises(sqlite3.OperationalError):
            _give_up(run, job_id, **payload)
        assert run.state()[0].status == ("suspended" if agents else "error")
        monkeypatch.setattr(projects, "sync_project_run_document", real)
        _give_up(run, job_id, **payload)
        db.session.expire_all()
        entry = db.session.get(documents.ProjectRunDocument, entry_id)
        assert entry.status == ("paused" if agents else "error")
        assert entry.job_id is None


def test_a_book_waits_for_its_turn_to_render_longer_than_a_page_may_take(
    tmp_path: Path,
) -> None:
    others = tmp_path / "coord"
    others.mkdir()
    slot = FileLock(str(others / "slot-0.lock"), thread_local=False)
    slot.acquire()
    release = threading.Timer(2.5, slot.release)
    metrics: list[dict[str, float]] = []
    # The limit covers the start of a small interpreter, but not the wait.
    limit = 2
    started = time.monotonic()
    release.start()
    with _render.prepared_pages(
        tmp_path / "unused.pdf",
        tmp_path / "out",
        [{"page_index": 0, "crop_box": None}],
        settings={},
        coordination_dir=others,
        on_metrics=metrics.append,
        config=_render.RenderConfig(1, 1, limit),
        _worker_script=_fake_script(tmp_path),
    ) as pages:
        assert len(list(pages)) == 1
    assert time.monotonic() - started > limit
    assert metrics[0]["pool_wait_seconds"] > limit


def _waiting_claim(gateway: Any, name: str) -> bytes:
    """A claim of an agent, as the bytes of one current MCP request."""

    meta = {
        "io.modelcontextprotocol/protocolVersion": "2026-07-28",
        "io.modelcontextprotocol/clientInfo": {"name": "agent", "version": "1"},
        "io.modelcontextprotocol/clientCapabilities": {},
    }
    arguments = {
        "worker_id": name,
        "execution_id": gateway.execution_id,
        "wait_seconds": 30,
    }
    params = {"name": "carlina_work_claim", "arguments": arguments, "_meta": meta}
    body = json.dumps(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": params}
    ).encode()
    head = (
        "POST /mcp HTTP/1.1",
        f"Host: {gateway.endpoint.split('/')[2]}",
        f"Authorization: Bearer {gateway.token}",
        "Content-Type: application/json",
        "Accept: application/json, text/event-stream",
        "MCP-Protocol-Version: 2026-07-28",
        "Mcp-Method: tools/call",
        "Mcp-Name: carlina_work_claim",
        f"Content-Length: {len(body)}",
    )
    return "\r\n".join(head).encode() + b"\r\n\r\n" + body


def _older_request(gateway: Any, body: Any, session: str = "") -> tuple[str, Any]:
    """Send one request as clients of the protocol with sessions do."""

    headers = {
        "Authorization": f"Bearer {gateway.token}",
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        "MCP-Protocol-Version": "2025-11-25",
        **({"Mcp-Session-Id": session} if session else {}),
    }
    with httpx.Client(timeout=20) as client:
        answer = client.post(
            gateway.endpoint, json={"jsonrpc": "2.0", **body}, headers=headers
        )
    answer.raise_for_status()
    content = answer.json() if answer.content else None
    return answer.headers.get("mcp-session-id", ""), content


def test_an_agent_with_a_session_is_not_taken_for_gone(gateway: Any) -> None:
    hello = {
        "protocolVersion": "2025-11-25",
        "capabilities": {},
        "clientInfo": {"name": "agent", "version": "1"},
    }
    session, _ = _older_request(
        gateway, {"id": 1, "method": "initialize", "params": hello}
    )
    _older_request(gateway, {"method": "notifications/initialized"}, session)
    claim = {
        "name": "carlina_work_claim",
        "arguments": {"worker_id": "agent", "execution_id": gateway.execution_id},
    }
    _session, answer = _older_request(
        gateway, {"id": 2, "method": "tools/call", "params": claim}, session
    )
    assert json.loads(answer["result"]["content"][0]["text"])["lease_token"]


def test_no_work_is_leased_to_an_agent_that_has_gone(gateway: Any) -> None:
    with gateway.app.app_context():
        principal = _jobs.resolve_access_key(gateway.token)
        db.session.commit()
        held = _jobs.claim_next_work(
            principal, "first", execution_id=gateway.execution_id
        )
        db.session.commit()
    host, port = gateway.endpoint.split("/")[2].split(":")
    with socket.create_connection((host, int(port)), timeout=10) as agent:
        agent.sendall(_waiting_claim(gateway, "gone"))
        agent.settimeout(1.5)
        with pytest.raises(TimeoutError):  # It waits, and the line stays open.
            agent.recv(4096)
    time.sleep(0.2)
    with gateway.app.app_context():
        _jobs.release_work(principal, held.work_item_id, held.lease_token)
        db.session.commit()
    time.sleep(1.5)
    with gateway.app.app_context():
        work = db.session.get(_models.McpWorkItem, held.work_item_id)
        assert work.state == "pending"
