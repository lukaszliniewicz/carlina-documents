"""Decide which worker pools to refill, and when.

A worker that crashes or runs out of memory leaves its jobs in the queue, and only
a start of the application or another job used to bring a new one. The web process
therefore looks at its pools every few seconds. An add-on whose workers were stopped
on purpose is left alone, and one whose workers keep dying is tried less and less
often.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Protocol

SUPERVISION_SECONDS = 10
_FIRST_WAIT_SECONDS = 10.0
_LONGEST_WAIT_SECONDS = 600.0
# A worker that lived this long did not die of its start.
_STEADY_SECONDS = 300.0


class WorkerProcess(Protocol):
    def poll(self) -> int | None: ...


@dataclass(slots=True)
class _Pool:
    spawn_lock: threading.RLock = field(default_factory=threading.RLock)
    kept: bool = False
    crashed: bool = False
    crashes: int = 0
    not_before: float = 0.0


class WorkerSupervision:
    """What the web process remembers about the pools that it started."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._pools: dict[str, _Pool] = {}
        self._started: dict[int, float] = {}

    def spawn_lock(self, addon_id: str) -> threading.RLock:
        """Return the lock to hold while workers are counted, started or stopped."""

        return self._pool(addon_id).spawn_lock

    def keep(self, addon_id: str) -> None:
        """Refill this pool from now on."""

        self._pool(addon_id).kept = True

    def leave(self, addon_id: str | None = None) -> None:
        """Do not refill this pool, or any pool, until it is started again."""

        with self._lock:
            pools = [
                pool for name, pool in self._pools.items() if addon_id in {None, name}
            ]
        for pool in pools:
            pool.kept = pool.crashed = False

    def kept(self) -> list[str]:
        with self._lock:
            return [name for name, pool in self._pools.items() if pool.kept]

    def started(self, process: WorkerProcess) -> None:
        self._started[id(process)] = self._clock()

    def dismissed(self, process: WorkerProcess) -> None:
        """Forget a worker that is stopped on purpose: its end is no crash."""

        self._started.pop(id(process), None)

    def ended(self, addon_id: str, process: WorkerProcess) -> None:
        """Note how a worker ended. One that found no work leaves with code 0."""

        since = self._started.pop(id(process), None)
        code: int | None = None
        with suppress(Exception):
            code = process.poll()
        if since is None or not code:
            return
        if self._clock() - since >= _STEADY_SECONDS:
            self._pool(addon_id).crashes = 0
        self.failed(addon_id)

    def failed(self, addon_id: str) -> None:
        """Wait longer with every crash before the next start."""

        pool = self._pool(addon_id)
        wait = min(
            _FIRST_WAIT_SECONDS * 2 ** min(pool.crashes, 10), _LONGEST_WAIT_SECONDS
        )
        pool.crashes += 1
        pool.crashed = True
        pool.not_before = self._clock() + wait

    def full(self, addon_id: str) -> None:
        self._pool(addon_id).crashed = False

    def crashed(self, addon_id: str) -> bool:
        """Say whether a crashed worker still has to be replaced."""

        return self._pool(addon_id).crashed

    def may_start(self, addon_id: str) -> bool:
        return self._clock() >= self._pool(addon_id).not_before

    def _pool(self, addon_id: str) -> _Pool:
        with self._lock:
            return self._pools.setdefault(addon_id, _Pool())


worker_supervision = WorkerSupervision()


__all__ = ["SUPERVISION_SECONDS", "WorkerSupervision", "worker_supervision"]
