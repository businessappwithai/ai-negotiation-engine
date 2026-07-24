"""Market Data Service (architecture §11.2).

Point-in-time reads keep argument rendering reproducible in audit replay.
Production: cached commodity/price index feeds.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal


class MarketDataService:
    def __init__(self) -> None:
        self._series: dict[str, list[tuple[date, Decimal]]] = {}

    def set_value(self, index_id: str, as_of: date, value: Decimal) -> None:
        series = self._series.setdefault(index_id, [])
        series.append((as_of, value))
        series.sort()

    async def index_value(self, index_id: str, as_of: date) -> Decimal:
        series = self._series.get(index_id, [])
        eligible = [v for d, v in series if d <= as_of]
        if not eligible:
            raise LookupError(f"no data for {index_id!r} at {as_of}")
        return eligible[-1]

    async def trend(self, index_id: str, months: int) -> list[tuple[date, Decimal]]:
        return list(self._series.get(index_id, []))[-months:]
