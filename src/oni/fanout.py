"""A queue for someone who only watches: a stalled dashboard must neither slow a turn down nor lose the card it waits for."""

from __future__ import annotations

import asyncio
from typing import TypeVar

T = TypeVar("T")


class Watcher(asyncio.Queue[T]):
    """Holds ``room`` items. When it is full, news is dropped, except the news that must arrive: that takes the place of the
    oldest item that need not."""

    def __init__(self, room: int) -> None:
        self.room = room
        self._must: list[bool] = []  # for each waiting item, in order: must it arrive?
        super().__init__()

    def _put(self, item: T) -> None:
        super()._put(item)
        self._must.append(False)

    def _get(self) -> T:
        self._must.pop(0)
        return super()._get()

    def offer(self, item: T, must: bool = False, half: bool = False) -> None:
        """``half``: only while the queue is not even half full (words that are being written)."""
        if half and self.qsize() > self.room // 2:
            return
        if self.qsize() >= self.room:
            if not must:
                return
            if False in self._must:  # otherwise it is full of cards, and one more card is still a card
                at = self._must.index(False)
                del self._must[at], self._queue[at]  # type: ignore[attr-defined]
        self.put_nowait(item)
        self._must[-1] = must
