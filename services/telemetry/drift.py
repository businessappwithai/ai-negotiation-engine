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
from packages.events.types import DriftAlarmRaised, MandatePaused, SessionTerminal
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
    """Turns drift alarms into automatic rollback: pause the mandate.

    Also the single place that turns raw per-turn/per-session outcomes into
    the rate-style metrics DriftMonitor tracks (escalation_rate,
    guardrail_block_rate, nlu_low_confidence_rate, conclusion_rate):
    DriftMonitor itself only ever looks at the latest recorded value (plus
    its own history for the z-scored metrics) — it has no notion of "rate"
    on its own, so the rolling window/average has to happen here, once,
    before recording.

    Note: token_cost_per_session has no wiring — nothing in this codebase
    tracks LLM token usage yet (LlmClient.structured_completion returns no
    token counts), so that threshold in DEFAULT_THRESHOLDS never fires.
    """

    def __init__(self, repo: Repository, bus: EventBus,
                 monitor: DriftMonitor, rate_window: int = 20) -> None:
        self._repo = repo
        self._bus = bus
        self.monitor = monitor
        self._rate_window = rate_window
        self._turn_outcomes: dict[str, deque[dict[str, float]]] = defaultdict(
            lambda: deque(maxlen=rate_window))
        self._session_outcomes: dict[str, deque[float]] = defaultdict(
            lambda: deque(maxlen=rate_window))

    def observe_turn(
        self,
        mandate_id: str,
        *,
        escalated: bool,
        guardrail_blocked: bool,
        low_confidence: bool,
        sentiment: float,
        agreed_utility: float | None = None,
    ) -> None:
        """Record one completed turn's outcome. Call once per turn, before
        evaluate_and_enforce."""
        outcomes = self._turn_outcomes[mandate_id]
        outcomes.append({
            "escalated": 1.0 if escalated else 0.0,
            "guardrail_blocked": 1.0 if guardrail_blocked else 0.0,
            "low_confidence": 1.0 if low_confidence else 0.0,
        })
        n = len(outcomes)
        self.monitor.record(mandate_id, "escalation_rate",
                            sum(o["escalated"] for o in outcomes) / n)
        self.monitor.record(mandate_id, "guardrail_block_rate",
                            sum(o["guardrail_blocked"] for o in outcomes) / n)
        self.monitor.record(mandate_id, "nlu_low_confidence_rate",
                            sum(o["low_confidence"] for o in outcomes) / n)
        # Raw per-turn reading, not a window average: the z-score check
        # (min_z) flags a turn whose sentiment is anomalous relative to
        # this mandate's own history; the flat `min` floor also catches any
        # single very negative turn. Deliberately conservative.
        self.monitor.record(mandate_id, "sentiment_mean", sentiment)
        if agreed_utility is not None:
            self.monitor.record(mandate_id, "avg_agreed_utility", agreed_utility)

    def observe_session_terminal(self, mandate_id: str, final_state: str) -> None:
        """Record one concluded session's outcome (call from a SessionTerminal
        handler). ``written_back`` counts as a successful conclusion."""
        outcomes = self._session_outcomes[mandate_id]
        outcomes.append(1.0 if final_state == "written_back" else 0.0)
        self.monitor.record(mandate_id, "conclusion_rate",
                            sum(outcomes) / len(outcomes))

    async def on_session_terminal(self, event: SessionTerminal) -> None:
        assert event.session_id is not None
        session = await self._repo.load(event.session_id)
        self.observe_session_terminal(session.mandate_id, event.final_state)
        await self.evaluate_and_enforce(session.mandate_id)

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
