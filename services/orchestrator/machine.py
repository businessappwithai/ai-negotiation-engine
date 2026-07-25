"""Session lifecycle state machine (architecture §9).

Transitions are the only way session state changes; illegal transitions
raise and route to human review.
"""
from __future__ import annotations

from packages.domain.session import NegotiationSession
from packages.domain.session import SessionState as S

LEGAL_TRANSITIONS: dict[S, set[S]] = {
    S.CREATED:            {S.OUTREACH_SENT, S.ESCALATED_HUMAN, S.ABORTED},
    S.OUTREACH_SENT:      {S.AWAITING_SUPPLIER, S.ABORTED},
    S.AWAITING_SUPPLIER:  {S.PROCESSING_REPLY, S.EXPIRED, S.ABORTED},
    S.PROCESSING_REPLY:   {S.COUNTER_PROPOSED, S.AGREEMENT_REACHED,
                           S.ESCALATED_HUMAN, S.DECLINED, S.ABORTED},
    S.COUNTER_PROPOSED:   {S.AWAITING_SUPPLIER, S.ABORTED},
    S.ESCALATED_HUMAN:    {S.AWAITING_SUPPLIER, S.ABORTED},
    S.AGREEMENT_REACHED:  {S.CONTRACT_GENERATED, S.ESCALATED_HUMAN, S.ABORTED},
    S.CONTRACT_GENERATED: {S.SENT_FOR_SIGNATURE, S.ESCALATED_HUMAN, S.ABORTED},
    S.SENT_FOR_SIGNATURE: {S.SIGNED, S.ESCALATED_HUMAN, S.ABORTED},
    S.SIGNED:             {S.WRITTEN_BACK, S.ESCALATED_HUMAN},
}


class IllegalTransition(Exception):
    pass


def transition(session: NegotiationSession, to: S) -> NegotiationSession:
    if to not in LEGAL_TRANSITIONS.get(session.state, set()):
        raise IllegalTransition(
            f"{session.state.value} -> {to.value} (session {session.id})")
    session.state = to
    session.version += 1
    return session
