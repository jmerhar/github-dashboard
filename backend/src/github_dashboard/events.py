"""Telling open pages that something changed: an in-process fan-out to each event stream.

The collector publishes the name of each job that stored something; every connected stream has
its own bounded queue, so one stalled browser can neither hold up the collector nor grow memory
without bound. A full queue drops the message: the page reloads everything on any message, so
the ones already waiting say enough.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from contextlib import contextmanager

#: Messages one stream may have waiting before more are dropped.
DEPTH = 100


class Broadcaster:
    """Hands each published job name to every subscribed stream."""

    def __init__(self, depth: int = DEPTH) -> None:
        self._depth = depth
        self._queues: set[asyncio.Queue[str]] = set()

    @property
    def subscribers(self) -> int:
        """How many streams are listening."""
        return len(self._queues)

    def publish(self, name: str) -> None:
        """Queue ``name`` for every subscriber that has room for it."""
        for queue in self._queues:
            if queue.qsize() < self._depth:
                queue.put_nowait(name)

    @contextmanager
    def subscribe(self) -> Iterator[asyncio.Queue[str]]:
        """A queue that receives what is published until the block ends."""
        queue: asyncio.Queue[str] = asyncio.Queue()
        self._queues.add(queue)
        try:
            yield queue
        finally:
            self._queues.discard(queue)


async def next_changes(queue: asyncio.Queue[str], timeout: float) -> list[str]:
    """Wait up to ``timeout`` seconds for a message, then take every other one already waiting,
    so a burst reaches the page as one. Returns the distinct names, or none on a timeout."""
    try:
        first = await asyncio.wait_for(queue.get(), timeout)
    except TimeoutError:
        return []
    names = [first]
    while not queue.empty():
        names.append(queue.get_nowait())
    return sorted(set(names))
