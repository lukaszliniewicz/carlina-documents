"""Remember what this process has verified, so that it need not do it again."""

from __future__ import annotations

import threading
from collections import OrderedDict
from collections.abc import Callable


class VerifiedCache[K, V]:
    """The newest values up to a total weight, for all threads of a process.

    A value must be safe to share: immutable, or copied by whoever reads it.
    The newest one stays, however much it weighs.
    """

    def __init__(
        self, limit: int, weigh: Callable[[V], int] = lambda _value: 1
    ) -> None:
        self._limit = limit
        self._weigh = weigh
        self._values: OrderedDict[K, tuple[V, int]] = OrderedDict()
        self._total = 0
        self._lock = threading.Lock()

    def get(self, key: K) -> V | None:
        """Return a value and count it as the newest one."""

        with self._lock:
            kept = self._values.get(key)
            if kept is None:
                return None
            self._values.move_to_end(key)
            return kept[0]

    def put(self, key: K, value: V) -> None:
        """Keep a value and drop the oldest ones that weigh too much with it."""

        weight = self._weigh(value)
        with self._lock:
            _value, replaced = self._values.pop(key, (None, 0))
            self._values[key] = (value, weight)
            self._total += weight - replaced
            while self._total > self._limit and len(self._values) > 1:
                _key, (_value, dropped) = self._values.popitem(last=False)
                self._total -= dropped

    def keys(self) -> list[K]:
        """List the keys, oldest first."""

        with self._lock:
            return list(self._values)

    def clear(self) -> None:
        """Forget everything, as a new process would."""

        with self._lock:
            self._values.clear()
            self._total = 0
