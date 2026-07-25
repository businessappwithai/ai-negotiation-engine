from packages.domain.models import MandateStatus
from packages.events.bus import InMemoryEventBus
from packages.events.types import DriftAlarmRaised, MandatePaused, SessionTerminal
from services.orchestrator.repository import InMemoryRepository
from services.telemetry.drift import DriftMonitor, GovernanceService
from tests.helpers import make_mandate

# -- DriftMonitor (pure logic) -------------------------------------------------


def test_max_threshold_triggers_alarm():
    monitor = DriftMonitor(thresholds={"escalation_rate": {"max": 0.25}})
    monitor.record("mand-1", "escalation_rate", 0.5)
    alarms = monitor.evaluate("mand-1")
    assert len(alarms) == 1
    assert alarms[0].metric == "escalation_rate"


def test_value_within_max_threshold_no_alarm():
    monitor = DriftMonitor(thresholds={"escalation_rate": {"max": 0.25}})
    monitor.record("mand-1", "escalation_rate", 0.1)
    assert monitor.evaluate("mand-1") == []


def test_min_threshold_triggers_alarm():
    monitor = DriftMonitor(thresholds={"sentiment_mean": {"min": -0.2}})
    monitor.record("mand-1", "sentiment_mean", -0.9)
    alarms = monitor.evaluate("mand-1")
    assert len(alarms) == 1
    assert alarms[0].metric == "sentiment_mean"


def test_unknown_metric_never_alarms():
    monitor = DriftMonitor(thresholds={"escalation_rate": {"max": 0.25}})
    monitor.record("mand-1", "totally_untracked_metric", 999.0)
    assert monitor.evaluate("mand-1") == []


def test_z_score_alarm_requires_minimum_sample_size():
    monitor = DriftMonitor(thresholds={"avg_agreed_utility": {"min_z": -2.5}})
    for v in [0.5] * 9:
        monitor.record("mand-1", "avg_agreed_utility", v)
    monitor.record("mand-1", "avg_agreed_utility", -50.0)  # would be a huge outlier
    assert monitor.evaluate("mand-1") == []  # only 10 samples total, needs > 10


def test_z_score_alarm_fires_on_outlier_after_min_samples():
    monitor = DriftMonitor(thresholds={"avg_agreed_utility": {"min_z": -2.5}})
    # Needs real variance in the baseline (a dead-flat series has stdev=0,
    # which short-circuits the z-score check entirely).
    baseline = [0.50, 0.52, 0.48, 0.51, 0.49, 0.53, 0.47, 0.50, 0.52, 0.48,
               0.51, 0.49, 0.50, 0.52, 0.48]
    for v in baseline:
        monitor.record("mand-1", "avg_agreed_utility", v)
    monitor.record("mand-1", "avg_agreed_utility", -50.0)
    alarms = monitor.evaluate("mand-1")
    assert any(a.metric == "avg_agreed_utility" for a in alarms)


def test_evaluate_only_looks_at_the_requested_mandate():
    monitor = DriftMonitor(thresholds={"escalation_rate": {"max": 0.25}})
    monitor.record("mand-other", "escalation_rate", 0.9)
    assert monitor.evaluate("mand-1") == []


# -- GovernanceService ----------------------------------------------------------


def make_governance():
    repo = InMemoryRepository()
    bus = InMemoryEventBus()
    governance = GovernanceService(repo, bus, DriftMonitor(), rate_window=5)
    return repo, bus, governance


async def test_observe_turn_escalation_rate_breach_pauses_mandate():
    repo, bus, governance = make_governance()
    mandate = make_mandate()
    await repo.save_mandate(mandate)

    for _ in range(5):
        governance.observe_turn(mandate.id, escalated=True, guardrail_blocked=False,
                                low_confidence=False, sentiment=0.0)
    alarms = await governance.evaluate_and_enforce(mandate.id)

    assert any(a.metric == "escalation_rate" for a in alarms)
    updated = await repo.load_mandate(mandate.id)
    assert updated.status == MandateStatus.PAUSED
    assert any(isinstance(e, DriftAlarmRaised) for e in bus.published)
    assert any(isinstance(e, MandatePaused) for e in bus.published)


async def test_observe_turn_healthy_signals_do_not_pause():
    repo, bus, governance = make_governance()
    mandate = make_mandate()
    await repo.save_mandate(mandate)

    for _ in range(5):
        governance.observe_turn(mandate.id, escalated=False, guardrail_blocked=False,
                                low_confidence=False, sentiment=0.5)
    alarms = await governance.evaluate_and_enforce(mandate.id)

    assert alarms == []
    updated = await repo.load_mandate(mandate.id)
    assert updated.status == MandateStatus.ACTIVE


async def test_evaluate_and_enforce_does_not_republish_for_already_paused_mandate():
    repo, bus, governance = make_governance()
    mandate = make_mandate(status=MandateStatus.PAUSED)
    await repo.save_mandate(mandate)

    for _ in range(5):
        governance.observe_turn(mandate.id, escalated=True, guardrail_blocked=False,
                                low_confidence=False, sentiment=0.0)
    await governance.evaluate_and_enforce(mandate.id)

    assert not any(isinstance(e, MandatePaused) for e in bus.published)


async def test_observe_session_terminal_conclusion_rate_pauses_on_bad_streak():
    repo, bus, governance = make_governance()
    mandate = make_mandate()
    await repo.save_mandate(mandate)
    # A low conclusion (success) rate is the bad direction: enforce a floor.
    governance.monitor._thresholds["conclusion_rate"] = {"min": 0.5}

    for _ in range(5):
        governance.observe_session_terminal(mandate.id, "declined")
    alarms = await governance.evaluate_and_enforce(mandate.id)

    assert any(a.metric == "conclusion_rate" for a in alarms)
    updated = await repo.load_mandate(mandate.id)
    assert updated.status == MandateStatus.PAUSED


async def test_on_session_terminal_handler_loads_session_and_enforces():
    repo, bus, governance = make_governance()
    mandate = make_mandate()
    await repo.save_mandate(mandate)
    from packages.domain.session import NegotiationSession
    from datetime import datetime, timedelta, timezone
    now = datetime(2026, 7, 24, 12, 0, tzinfo=timezone.utc)
    session = NegotiationSession(id="sess-x", mandate_id=mandate.id, supplier_id="sup-1",
                                 created_at=now, deadline=now + timedelta(days=1))
    await repo.save(session)
    governance.monitor._thresholds["conclusion_rate"] = {"min": 0.5}
    for _ in range(5):
        await governance.on_session_terminal(
            SessionTerminal(session_id=session.id, final_state="declined"))

    updated = await repo.load_mandate(mandate.id)
    assert updated.status == MandateStatus.PAUSED
