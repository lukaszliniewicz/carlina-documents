"""Wait with lapsed operation leases until workers had time to renew them.

After a start, or when the computer slept, the leases of healthy operations have
lapsed too. Their workers come back within minutes and continue.
"""

from __future__ import annotations

import time
from collections.abc import Callable

CHECK_SECONDS = 60
_SLEPT_SECONDS = 3 * CHECK_SECONDS
# A queue claim of five minutes, and a minute to spare.
_PATIENCE_SECONDS = 360


class LeasePatience:
    """Only the process with the scheduler calls ``tick``; others never wait."""

    def __init__(self, clock: Callable[[], float] = time.time) -> None:
        self._clock = clock
        self._last_tick: float | None = None
        self._noticed: float | None = None
        self._until = 0.0

    def tick(self) -> None:
        """Note that the scheduler runs. A long gap means that it just began."""

        now = self._clock()
        if self._last_tick is None or now - self._last_tick > _SLEPT_SECONDS:
            self._until = now + _PATIENCE_SECONDS
        self._last_tick = now

    def waiting(self) -> bool:
        if self._last_tick is None:
            return False
        now = self._clock()
        if now - self._last_tick > _SLEPT_SECONDS and self._noticed != self._last_tick:
            # A request came before the scheduler woke up. The wait ends even if
            # it never does, because somebody may have paused it.
            self._noticed = self._last_tick
            self._until = now + _PATIENCE_SECONDS
        return now < self._until


lease_patience = LeasePatience()


__all__ = ["CHECK_SECONDS", "LeasePatience", "lease_patience"]
