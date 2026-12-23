from __future__ import annotations

import asyncio
import json
import threading
from typing import Any


class _AdminEventBus:
    """
    Lightweight, thread-safe in-memory SSE pub/sub for MESO Admin live updates.
    Zero database polling overhead when idle; sub-100ms push latency on mutations.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._subscribers: set[asyncio.Queue[str | None]] = set()

    def bind_loop(self, loop: asyncio.AbstractEventLoop | None = None) -> None:
        try:
            running = loop or asyncio.get_running_loop()
        except RuntimeError:
            return
        with self._lock:
            self._loop = running

    def subscribe(self) -> asyncio.Queue[str | None]:
        self.bind_loop()
        q: asyncio.Queue[str | None] = asyncio.Queue(maxsize=32)
        with self._lock:
            self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[str | None]) -> None:
        with self._lock:
            self._subscribers.discard(q)

    def publish(self, event_type: str, **data: Any) -> None:
        with self._lock:
            if not self._subscribers or self._loop is None or self._loop.is_closed():
                return
            loop = self._loop
            targets = list(self._subscribers)

        payload = json.dumps({"type": event_type, **data}, separators=(",", ":"))

        def _deliver() -> None:
            for q in targets:
                if q.full():
                    try:
                        q.get_nowait()
                    except asyncio.QueueEmpty:
                        pass
                try:
                    q.put_nowait(payload)
                except asyncio.QueueFull:
                    pass

        try:
            loop.call_soon_threadsafe(_deliver)
        except RuntimeError:
            pass

    def close_all(self) -> None:
        """Signals all open SSE streams to terminate cleanly on server shutdown."""
        with self._lock:
            loop = self._loop
            targets = list(self._subscribers)
            self._subscribers.clear()
        if not targets or loop is None or loop.is_closed():
            return

        def _signal_close() -> None:
            for q in targets:
                while q.full():
                    try:
                        q.get_nowait()
                    except asyncio.QueueEmpty:
                        break
                try:
                    q.put_nowait(None)
                except asyncio.QueueFull:
                    pass

        try:
            loop.call_soon_threadsafe(_signal_close)
        except RuntimeError:
            pass


admin_event_bus = _AdminEventBus()


def publish_admin_event(event_type: str, **data: Any) -> None:
    admin_event_bus.publish(event_type, **data)
