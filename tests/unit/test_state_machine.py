from datetime import timedelta

import pytest

from packages.domain.session import NegotiationSession, SessionState as S
from services.orchestrator.machine import IllegalTransition, transition
from tests.helpers import FIXED_NOW


def make_session() -> NegotiationSession:
    return NegotiationSession(
        id="sess-x", mandate_id="mand-1", supplier_id="sup-1",
        created_at=FIXED_NOW, deadline=FIXED_NOW + timedelta(days=14))


def test_happy_path_transitions_bump_version():
    session = make_session()
    path = [S.OUTREACH_SENT, S.AWAITING_SUPPLIER, S.PROCESSING_REPLY,
            S.AGREEMENT_REACHED, S.CONTRACT_GENERATED, S.SENT_FOR_SIGNATURE,
            S.SIGNED, S.WRITTEN_BACK]
    for i, state in enumerate(path, start=1):
        transition(session, state)
        assert session.version == i
    assert session.is_terminal


def test_illegal_transition_raises():
    session = make_session()
    with pytest.raises(IllegalTransition):
        transition(session, S.SIGNED)


def test_terminal_states_have_no_exits():
    session = make_session()
    session.state = S.WRITTEN_BACK
    for target in S:
        with pytest.raises(IllegalTransition):
            transition(session, target)
