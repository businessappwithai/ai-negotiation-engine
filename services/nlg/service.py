"""NLG service: decisions → supplier-facing language (architecture §7.2).

v1 runs in scripted mode only (Jinja templates with legally approved text).
Generative paraphrasing plugs in later — but always behind the same
number-checker gate, which fails closed to scripted rendering.
"""
from __future__ import annotations

from pathlib import Path

from jinja2 import Environment, FileSystemLoader, StrictUndefined

from packages.domain.models import Offer, Supplier
from services.decision.contracts import Decision, DecisionAction
from services.playbook_registry.registry import Playbook

from .formatting import fmt_term
from .number_checker import assert_terms_match

# Legally approved, numeral-free argumentation snippets, keyed by
# argumentation model id (playbook flow.argumentation_models).
ARGUMENTS: dict[str, str] = {
    "working_capital_mutual_benefit":
        "Aligning payment schedules helps both our organizations plan "
        "working capital with confidence.",
    "early_pay_liquidity_offer":
        "Where liquidity matters to you, an early-payment discount trigger "
        "can release funds sooner.",
    "market_index_reference":
        "Current market index trends support revisiting these commercial terms.",
    "renewal_partnership_value":
        "Renewing together lets both sides plan capacity and pricing with certainty.",
}

_TEMPLATE_BY_ACTION = {
    DecisionAction.PROPOSE_MESO: "nlg/meso.j2",
    DecisionAction.COUNTER_SINGLE: "nlg/meso.j2",
    DecisionAction.ACCEPT: "nlg/accept.j2",
    DecisionAction.HOLD: "nlg/hold.j2",
    DecisionAction.CLARIFY: "nlg/clarify.j2",
    DecisionAction.WALK_AWAY: "nlg/walk_away.j2",
}


class NlgService:
    def __init__(self, prompts_dir: Path) -> None:
        self._env = Environment(
            loader=FileSystemLoader(str(prompts_dir)),
            undefined=StrictUndefined,
            autoescape=False,
            trim_blocks=True,
            lstrip_blocks=True,
        )

    async def render(self, decision: Decision) -> str:
        template_name = _TEMPLATE_BY_ACTION.get(decision.action)
        if template_name is None:
            raise ValueError(f"no template for action {decision.action}")
        text = self._env.get_template(template_name).render(
            options=_format_options(decision.offers),
            argument=ARGUMENTS.get(decision.argumentation_model_id or "", ""),
        )
        # Hard gate: every number in the text must come from the decision.
        assert_terms_match(text, decision.offers)
        return text

    def render_opening(self, playbook: Playbook, supplier: Supplier) -> str:
        return self._env.get_template(playbook.opening_script).render(
            supplier_name=supplier.legal_name,
        )


def _format_options(offers: list[Offer]) -> list[dict]:
    return [
        {
            "index": i + 1,
            "terms": ", ".join(
                fmt_term(t, v)
                for t, v in sorted(offer.terms.items(), key=lambda kv: kv[0].value)
            ),
        }
        for i, offer in enumerate(offers)
    ]
