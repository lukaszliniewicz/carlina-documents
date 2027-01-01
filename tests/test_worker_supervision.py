"""Workers that crashed come back, and a job that ends them all is given up."""

from __future__ import annotations

import os
import signal
import sqlite3
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from importlib import import_module
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

_ROOT = "iarf" + "_assistant"
_process = import_module(f"{_ROOT}.core.addons.managed_process_orchestration")
_queue = import_module(f"{_ROOT}.core.task_queue")
_supervision = import_module(f"{_ROOT}.core.addons.worker_supervision")


class _Process:
    _pids = iter(range(5000, 9000))

    def __init__(self, code: int | None = None) -> None:
        self.pid = next(self._pids)
        self.code = code

    def poll(self) -> int | None:
        return self.code

    def terminate(self) -> None:
        self.code = -15

    def wait(self, timeout: float | None = None) -> int | None:
        del timeout
        return self.code


class _Manager(_process.ManagedProcessOrchestrationMixin):
    """An add-on host whose processes are only pretended."""

    def __init__(self, folder: Path) -> None:
        self.app = SimpleNamespace(
            root_path=str(folder / "app"), instance_path=str(folder), config={}
        )
        self.addon = folder / "app" / "demo"
        self.addon.mkdir(parents=True)
        (self.addon / "worker.py").touch()
        self._worker_lock = threading.RLock()
        self._active_workers_by_addon: dict[str, list[_Process]] = {}
        self._active_workers: list[_Process] = []
        self._worker_log_handles: dict[str, list[Any]] = {}

    def get_addon_directory(self, _addon_id: str) -> Path:
        return self.addon

    def _resolve_worker_app_runtime_bridge(self, *_names: str) -> str:
        return "none"

    def _python_environment_for_runtime(self, *_names: Any, **_kind: Any) -> None:
        return None

    def _addon_environment_paths(self, *_names: Any) -> SimpleNamespace:
        return SimpleNamespace(lib_dir=self.addon / "lib", site_paths=())

    def start(self, workers: int = 1) -> list[_Process]:
        return self.spawn_managed_workers(
            "demo", "worker.py", num_workers=workers, execution_environment="app"
        )


class _Pool(SimpleNamespace):
    manager: _Manager
    spawned: list[_Process]
    now: float
    next_code: int | None

    def tick(self, seconds: float = 0.0) -> int:
        """Look at the workers after some time; return how many ran ever."""

        self.now += seconds
        self.manager.supervise_workers()
        return len(self.spawned)


@pytest.fixture
def pool(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _Pool:
    found = _Pool(spawned=[], now=0.0, next_code=None, manager=_Manager(tmp_path))
    supervision = _supervision.WorkerSupervision(clock=lambda: found.now)
    monkeypatch.setattr(_process, "worker_supervision", supervision)

    def spawn(*_command: Any, **_options: Any) -> _Process:
        found.spawned.append(_Process(found.next_code))
        return found.spawned[-1]

    monkeypatch.setattr(_process.subprocess, "Popen", spawn)
    monkeypatch.setattr(
        _process, "time", SimpleNamespace(sleep=lambda _s: time.sleep(0.01))
    )
    return found


def _add_job(folder: Path, name: str = "work") -> str:
    queue = _queue.TaskQueue(str(folder), "demo", mirror_runtime=False)
    return str(queue.enqueue(name, {}))


def test_a_crashed_worker_is_replaced_and_an_idle_one_is_not(pool: _Pool) -> None:
    pool.manager.start(2)
    assert pool.tick() == 2
    pool.spawned[0].code = 0  # It found no work for a while and left.
    assert pool.tick(100) == 2
    pool.spawned[1].code = -9
    assert pool.tick() == 2
    assert pool.tick(10) == 4


def test_waiting_jobs_bring_an_idle_pool_back(pool: _Pool, tmp_path: Path) -> None:
    pool.manager.start()
    pool.spawned[0].code = 0
    assert pool.tick(10) == 1
    _add_job(tmp_path)
    assert pool.tick(10) == 2
    assert pool.tick(10) == 2


def test_stopped_workers_stay_stopped(pool: _Pool, tmp_path: Path) -> None:
    _add_job(tmp_path)
    pool.manager.start()
    assert pool.manager.stop_addon_workers("demo") == 1
    assert pool.tick(1000) == 1
    pool.manager.start()
    pool.manager.cleanup_managed_processes()
    assert pool.tick(1000) == 2


def test_workers_that_keep_dying_are_tried_less_often(pool: _Pool) -> None:
    pool.manager.start()
    waits = []
    for _ in range(9):
        pool.spawned[-1].code = 1
        count, waited = pool.tick(), 0
        while pool.tick() == count:
            pool.now += 10
            waited += 10
        waits.append(waited)
    assert waits == [10, 20, 40, 80, 160, 320, 600, 600, 600]
    pool.now += 300  # This one worked for a while.
    pool.spawned[-1].code = 1
    count = pool.tick()
    assert pool.tick(10) == count + 1


def test_a_start_that_fails_is_tried_again_later(pool: _Pool, tmp_path: Path) -> None:
    pool.manager.start()
    _add_job(tmp_path)
    pool.spawned[0].code = 0
    pool.next_code = 1
    assert pool.tick() == 2
    assert pool.tick(9) == 2
    pool.next_code = None
    assert pool.tick(1) == 3
    assert pool.manager.get_worker_state("demo")["running"] == 1


def _in_background(call: Callable[[], Any]) -> tuple[threading.Thread, list[Any]]:
    answers: list[Any] = []
    thread = threading.Thread(target=lambda: answers.append(call()), daemon=True)
    thread.start()
    return thread, answers


def test_simultaneous_requests_start_one_worker(pool: _Pool) -> None:
    started = [_in_background(pool.manager.start) for _ in range(4)]
    for thread, _answers in started:
        thread.join(timeout=10)
    assert [answers for _thread, answers in started] == [[pool.spawned]] * 4
    assert len(pool.spawned) == 1


def test_an_end_waits_for_a_start_that_is_under_way(
    pool: _Pool, monkeypatch: pytest.MonkeyPatch
) -> None:
    spawning, go_on = threading.Event(), threading.Event()
    spawn = _process.subprocess.Popen

    def slow(*command: Any, **options: Any) -> _Process:
        spawning.set()
        assert go_on.wait(10)
        return spawn(*command, **options)

    monkeypatch.setattr(_process.subprocess, "Popen", slow)
    start, _answers = _in_background(pool.manager.start)
    assert spawning.wait(10)
    end, _answers = _in_background(pool.manager.cleanup_managed_processes)
    end.join(timeout=0.2)
    go_on.set()
    start.join(timeout=10)
    end.join(timeout=10)
    assert [process.code for process in pool.spawned] == [-15]
    assert pool.tick(60) == 1


def test_a_refill_follows_a_restart_with_other_settings(
    pool: _Pool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pool.manager.start()
    pool.spawned[0].code = 0
    _add_job(tmp_path)
    supervision = _process.worker_supervision
    lock, asked = supervision.spawn_lock, threading.Event()

    def spawn_lock(addon_id: str) -> Any:
        asked.set()
        return lock(addon_id)

    with lock("demo"):
        monkeypatch.setattr(supervision, "spawn_lock", spawn_lock)
        refill, _answers = _in_background(pool.manager.supervise_workers)
        assert asked.wait(10)
        pool.manager.stop_addon_workers("demo")
        pool.manager.start(workers=2)
    refill.join(timeout=10)
    assert len(pool.spawned) == 3
    pool.spawned[-1].code = 1
    assert pool.tick() == 3
    assert pool.tick(10) == 4


class _Gone(BaseException):
    """Ends a worker in the middle of its job, like a crash would."""


def _node(
    folder: Path, run: Callable[..., Any], monkeypatch: pytest.MonkeyPatch
) -> Any:
    node = _queue.WorkerNode(str(folder), "demo", idle_timeout=1, mirror_runtime=False)
    node.handler("work")(run)
    monkeypatch.setattr(node, "_rest", lambda _seconds: time.sleep(0.001))
    return node


def _lapse_claims(queue: Any) -> None:
    with queue.queue.cache._write_transaction() as connection:
        connection.execute("UPDATE json_queue_claims SET expires_at = 1")


def _crash(queue: Any) -> None:
    """Claim the next job and never answer for it."""

    queue.queue.claim(lease_seconds=300)
    _lapse_claims(queue)


def test_a_job_that_ended_three_workers_is_given_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ran: list[str] = []
    lost: list[tuple[Any, ...]] = []
    queue = _queue.TaskQueue(str(tmp_path), "demo", mirror_runtime=False)
    first = queue.enqueue("work", {"page": 1})
    for _ in range(3):
        _crash(queue)
    second = queue.enqueue("work", {"page": 2})
    node = _node(tmp_path, lambda _p, _q, job_id: ran.append(job_id), monkeypatch)

    @node.on_lost_job
    def record(name: str, payload: Any, _queue: Any, job_id: str, error: Any) -> None:
        lost.append((name, payload, job_id, error.code))

    node._run_loop()

    assert ran == [second]
    assert lost == [("work", {"page": 1}, first, "worker_lost")]
    status = queue.get_status(first)
    assert status["status"] == "failed"
    assert "worker process ended" in status["error"]
    assert not queue.queue.has_entries()


def test_a_cancelled_job_ends_as_cancelled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    queue = _queue.TaskQueue(str(tmp_path), "demo", mirror_runtime=False)
    job_id = queue.enqueue("work", {})
    for _ in range(3):
        _crash(queue)
    queue.set_status(job_id, {"status": "processing"})
    queue.request_cancel(job_id)
    node = _node(tmp_path, lambda *_job: None, monkeypatch)
    lost = node.on_lost_job(lambda *_job: pytest.fail("It was given up."))
    assert lost is not None
    node._run_loop()
    assert queue.get_status(job_id)["status"] == "cancelled"


def test_a_lost_job_is_recorded_later_when_the_database_is_busy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_queue, "STATUS_RETRY_SECONDS", 0.01)
    queue = _queue.TaskQueue(str(tmp_path), "demo", mirror_runtime=False)
    job_id = queue.enqueue("work", {})
    for _ in range(3):
        _crash(queue)
    node = _node(tmp_path, lambda *_job: pytest.fail("It ran again."), monkeypatch)
    states: list[str] = []

    @node.on_lost_job
    def record(*_job: Any) -> None:
        states.append(queue.get_status(job_id)["status"])
        if len(states) < 6:
            raise sqlite3.OperationalError("database is locked")

    node._run_loop()
    assert len(states) == 6
    assert "failed" not in states
    assert queue.get_status(job_id)["status"] == "failed"
    assert not queue.queue.has_entries()


def test_jobs_that_wait_or_are_given_back_do_not_count(tmp_path: Path) -> None:
    queue = _queue.TaskQueue(str(tmp_path), "demo", mirror_runtime=False)
    queue.enqueue("work", {})
    for _ in range(5):
        token, _job = queue.queue.claim(lease_seconds=300)
        assert queue.queue.deliveries(token) == 1
        assert queue.queue.defer(token, 0.001)
        time.sleep(0.005)
        token, _job = queue.queue.claim(lease_seconds=300)
        assert queue.queue.deliveries(token) == 1
        assert queue.queue.release(token)
    _crash(queue)
    token, _job = queue.queue.claim(lease_seconds=300)
    assert queue.queue.deliveries(token) == 2


def test_a_start_gives_back_what_the_last_run_had_begun(tmp_path: Path) -> None:
    queue = _queue.TaskQueue(str(tmp_path), "demo", mirror_runtime=False)
    job_id = queue.enqueue("work", {})
    queue.queue.claim(lease_seconds=300)
    with pytest.raises(IndexError):
        queue.queue.claim(lease_seconds=300)
    assert _queue.free_claimed_jobs(tmp_path) == 1
    token, job = queue.queue.claim(lease_seconds=300)
    assert (job["job_id"], queue.queue.deliveries(token)) == (job_id, 1)
    assert _queue.free_claimed_jobs(tmp_path / "empty") == 0


def test_a_lapsed_claim_belongs_to_its_worker_until_another_takes_it(
    tmp_path: Path,
) -> None:
    queue = _queue.TaskQueue(str(tmp_path), "demo", mirror_runtime=False).queue
    queue.append({"job_id": "slow"})
    token, _job = queue.claim(lease_seconds=300)
    with queue.cache._write_transaction() as connection:
        connection.execute("UPDATE json_queue_claims SET expires_at = 1")
    assert queue.renew_claim(token, lease_seconds=300)
    with queue.cache._write_transaction() as connection:
        connection.execute("UPDATE json_queue_claims SET expires_at = 1")
    with pytest.raises(IndexError):
        queue.claim(lease_seconds=300, take_over=False)
    other, _job = queue.claim(lease_seconds=300)
    assert other != token
    assert not queue.renew_claim(token, lease_seconds=300)
    assert not queue.ack(token)
    assert queue.ack(other)


def test_taking_over_one_job_leaves_the_others_with_their_workers(
    tmp_path: Path,
) -> None:
    queue = _queue.TaskQueue(str(tmp_path), "demo", mirror_runtime=False)
    for name in ("first", "second"):
        queue.queue.append({"job_id": name})
    tokens = [queue.queue.claim(lease_seconds=300)[0] for _ in range(2)]
    _lapse_claims(queue)
    taken, job = queue.queue.claim(lease_seconds=300)
    assert job["job_id"] == "first"
    assert [
        queue.queue.renew_claim(token, lease_seconds=300) for token in (*tokens, taken)
    ] == [False, True, True]


def test_a_busy_database_does_not_hide_that_workers_were_lost(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_queue, "STATUS_RETRY_SECONDS", 0.01)
    queue = _queue.TaskQueue(str(tmp_path), "demo", mirror_runtime=False)
    job_id = queue.enqueue("work", {})
    for _ in range(3):
        _crash(queue)
    node = _node(tmp_path, lambda *_job: pytest.fail("It ran again."), monkeypatch)
    real = _queue.TaskQueue.get_status
    asked: list[str] = []

    def busy(self: Any, job: str) -> Any:
        asked.append(job)
        if len(asked) <= 2:
            raise sqlite3.OperationalError("database is locked")
        return real(self, job)

    monkeypatch.setattr(_queue.TaskQueue, "get_status", busy)
    node._run_loop()
    assert len(asked) > 2
    assert queue.get_status(job_id)["status"] == "failed"


@pytest.mark.parametrize("holder_lives", [True, False])
def test_a_new_worker_lets_the_others_renew_first(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, holder_lives: bool
) -> None:
    monkeypatch.setattr(_queue, "TAKE_OVER_WAIT_SECONDS", 0.3)
    queue = _queue.TaskQueue(str(tmp_path), "demo", mirror_runtime=False)
    job_id = queue.enqueue("work", {})
    token, _job = queue.queue.claim(lease_seconds=300)
    _lapse_claims(queue)
    ran: list[float] = []
    node = _queue.WorkerNode(
        str(tmp_path), "demo", idle_timeout=1, mirror_runtime=False
    )
    node.handler("work")(lambda *_job: ran.append(time.monotonic()))
    rests: list[float] = []

    def rest(_seconds: float) -> None:
        rests.append(time.monotonic())
        if holder_lives and len(rests) == 5:
            assert queue.queue.renew_claim(token, lease_seconds=300)
        if holder_lives and len(rests) == 400:
            assert queue.queue.ack(token)
        time.sleep(0.001)

    monkeypatch.setattr(node, "_rest", rest)
    started = time.monotonic()
    node.start()
    if holder_lives:
        assert not ran
    else:
        # More rests than the idle limit allows: it stayed for the lapsed claim.
        assert len(ran) == 1 and ran[0] - started >= 0.3
        assert queue.get_status(job_id)["status"] == "completed"


@pytest.mark.parametrize("during", ["rest", "job", "between"])
def test_after_a_sleep_the_others_may_renew_first(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, during: str
) -> None:
    clock = SimpleNamespace(wall=1000.0, run=50.0)

    def rest(seconds: float) -> bool:
        clock.wall, clock.run = clock.wall + seconds, clock.run + seconds
        return True

    def sleep(_seconds: float) -> bool:
        # On Windows both clocks go on while the computer sleeps.
        return rest(3600)

    monkeypatch.setattr(
        _queue,
        "time",
        SimpleNamespace(
            time=lambda: clock.wall,
            monotonic=lambda: clock.run,
            sleep=sleep if during == "rest" else rest,
        ),
    )
    asked: list[dict[str, Any]] = []
    queue = SimpleNamespace(claim=lambda **how: asked.append(how))
    node = _queue.WorkerNode(str(tmp_path), "demo", mirror_runtime=False)
    node._claim(queue)
    if during == "rest":
        node._rest(0.5)
    elif during == "job":
        node._renew_queue_claim(queue, "a claim", SimpleNamespace(wait=sleep))
    else:
        node._rest(0.5)
        sleep(0)
    node._claim(queue)
    monkeypatch.setattr(_queue.time, "sleep", rest)
    node._rest(100)
    node._claim(queue)
    assert [how.get("take_over", True) for how in asked] == [True, False, True]


@pytest.mark.skipif(os.name == "nt", reason="Windows ends a process without a signal")
def test_a_stopped_worker_gives_its_job_back(tmp_path: Path) -> None:
    queue = _queue.TaskQueue(str(tmp_path), "demo", mirror_runtime=False)
    queue.enqueue("work", {})
    script = f"""
import sys, time, types
from flask import Flask
sys.modules["{_ROOT}.app"] = types.SimpleNamespace(create_app=lambda: Flask("worker"))
from {_ROOT}.core import worker_runtime
from {_ROOT}.core.task_queue import WorkerNode
node = WorkerNode({str(tmp_path)!r}, "demo", mirror_runtime=False)
@node.handler("work")
def work(payload, task_queue, job_id):
    print("busy", flush=True)
    time.sleep(60)
worker_runtime.run_worker_node(node)
"""
    with subprocess.Popen(
        [sys.executable, "-c", script], stdout=subprocess.PIPE, text=True
    ) as process:
        assert process.stdout is not None
        try:
            assert any(line.strip() == "busy" for line in process.stdout)
            assert queue.queue.active_claims()
            process.send_signal(signal.SIGTERM)
            assert process.wait(timeout=10) == 143
        finally:
            process.kill()
    assert not queue.queue.active_claims()
    token, _job = queue.queue.claim(lease_seconds=300)
    assert queue.queue.deliveries(token) == 1
