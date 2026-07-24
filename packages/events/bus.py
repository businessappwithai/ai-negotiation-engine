"""Event bus abstraction.

Production: Kafka/Redpanda, partitioned by session_id (see architecture §12).
The in-memory implementation dispatches synchronously and in subscription
order, which makes tests deterministic — the same ordering guarantee a
single-partition consumer group gives in production.
"""
from __future__ import annotations

from typing import Awaitable, Callable, Protocol
from uuid import UUID

from .types import BaseEvent

Handler = Callable[[BaseEvent], Awaitable[None]]


class EventBus(Protocol):
    def subscribe(self, event_type: type[BaseEvent], handler: Handler) -> None: ...
    async def publish(self, event: BaseEvent) -> None: ...


class InMemoryEventBus:
    def __init__(self) -> None:
        self._subs: dict[type[BaseEvent], list[Handler]] = {}
        self._seen: set[tuple[int, UUID]] = set()   # (handler id, event id) dedupe
        self.published: list[BaseEvent] = []        # full log, for tests/inspection

    def subscribe(self, event_type: type[BaseEvent], handler: Handler) -> None:
        self._subs.setdefault(event_type, []).append(handler)

    async def publish(self, event: BaseEvent) -> None:
        self.published.append(event)
        for handler in self._subs.get(type(event), []):
            key = (id(handler), event.event_id)
            if key in self._seen:
                continue
            self._seen.add(key)
            await handler(event)
