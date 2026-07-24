"""Drift monitoring with automatic mandate rollback (architecture §15).

On breach: DriftAlarmRaised → MandatePaused. Autonomy resumes only by human
action (re-approving the mandate through the console).
"""
from __future__ import annotations

import statistics
from collections import defaultdict, deque
from dataclasses import dataclass

from packages.domain.models import MandateStatus
from packages.events.bus import EventBus
from packages.events.types import DriftAlarmRaised, MandatePaused
from services.orchestrator.repository import Repository

DEFAULT_THRESHOLDS: dict[str, dict] = {
    "avg_agreed_utility":      {"min_z": -2.5},
    "escalation_rate":         {"max": 0.25},
    "nlu_low_confidence_rate": {"max": 0.15},
    "guardrail_block_rate":    {"max": 0.02},
    "conclusion_rate":         {"min_z": -2.0},
    "sentiment_mean":          {"min": -0.2},
    "token_cost_per_session":  {"max_z": 3.0},
}

_MIN_SAMPLES_FOR_Z = 10


@dataclass
class DriftAlarm:
    mandate_id: str
    metric: str
    value: float
    threshold: str


class DriftMonitor:
    def __init__(self, thresholds: dict[str, dict] | None = None,
                 window: int = 200) -> None:
        self._thresholds = thresholds or DEFAULT_THRESHOLDS
        self._series: dict[tuple[str, str], deque[float]] = defaultdict(
            lambda: deque(maxlen=window))

    def record(self, mandate_id: str, metric: str, value: float) -> None:
        self._series[(mandate_id, metric)].append(value)

    def evaluate(self, mandate_id: str) -> list[DriftAlarm]:
        alarms: list[DriftAlarm] = []
        for (mid, metric), series in self._series.items():
            if mid != mandate_id or not series:
                continue
            rules = self._thresholds.get(metric)
            if not rules:
                continue
            latest = series[-1]
            if "max" in rules and latest > rules["max"]:
                alarms.append(DriftAlarm(mid, metric, latest, f"max={rules['max']}"))
            if "min" in rules and latest < rules["min"]:
                alarms.append(DriftAlarm(mid, metric, latest, f"min={rules['min']}"))
            if len(series) >= _MIN_SAMPLES_FOR_Z and ("max_z" in rules or "min_z" in rules):
                baseline = list(series)[:-1]
                mean = statistics.fmean(baseline)
                stdev = statistics.pstdev(baseline)
                if stdev > 0:
                    z = (latest - mean) / stdev
                    if "max_z" in rules and z > rules["max_z"]:
                        alarms.append(DriftAlarm(mid, metric, latest,
                                                 f"max_z={rules['max_z']}"))
                    if "min_z" in rules and z < rules["min_z"]:
                        alarms.append(DriftAlarm(mid, metric, latest,
                                                 f"min_z={rules['min_z']}"))
        return alarms


class GovernanceService:
    """Turns drift alarms into automatic rollback: pause the mandate."""

    def __init__(self, repo: Repository, bus: EventBus,
                 monitor: DriftMonitor) -> None:
        self._repo = repo
        self._bus = bus
        self.monitor = monitor

    async def evaluate_and_enforce(self, mandate_id: str) -> list[DriftAlarm]:
        alarms = self.monitor.evaluate(mandate_id)
        if not alarms:
            return []
        for alarm in alarms:
            await self._bus.publish(DriftAlarmRaised(
                mandate_id=alarm.mandate_id, metric=alarm.metric,
                value=alarm.value, threshold=alarm.threshold))
        mandate = await self._repo.load_mandate(mandate_id)
        if mandate.status == MandateStatus.ACTIVE:
            mandate.status = MandateStatus.PAUSED
            await self._repo.save_mandate(mandate)
            await self._bus.publish(MandatePaused(
                mandate_id=mandate.id,
                reason="; ".join(f"{a.metric} breached {a.threshold}" for a in alarms)))
        return alarms
