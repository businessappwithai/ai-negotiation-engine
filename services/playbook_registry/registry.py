"""Negotiation Stack: playbook loading and validation (architecture §6).

Playbooks ship as YAML in ``playbooks/``, validated at load time, served
read-only. Later phases move this DB-backed with per-tenant overrides.
"""
from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import BaseModel, Field

from packages.domain.models import MandateKind


class PlaybookError(ValueError):
    pass


class ConcessionStrategyCfg(BaseModel):
    type: str = "time_decay"                 # "time_decay" | "tit_for_tat" | "fixed_ladder"
    curve_exponent: float = 1.0
    min_acceptable_utility: float


class MesoCfg(BaseModel):
    enabled: bool = True
    options_per_round: int = 3
    min_utility_spread: float = 0.0
    max_term_overlap: int = 1


class EscalationCfg(BaseModel):
    flags: set[str] = Field(default_factory=set)   # e.g. supplier_requests_human
    sentiment_below: float | None = None
    round_exceeds: int | None = None

    @classmethod
    def parse(cls, raw_triggers: list) -> "EscalationCfg":
        cfg = cls()
        for item in raw_triggers or []:
            if isinstance(item, str):
                cfg.flags.add(item)
            elif isinstance(item, dict):
                for key, value in item.items():
                    if key == "sentiment_below":
                        cfg.sentiment_below = float(value)
                    elif key == "round_exceeds":
                        cfg.round_exceeds = int(value)
                    else:
                        raise PlaybookError(f"unknown escalation trigger {key!r}")
            else:
                raise PlaybookError(f"invalid escalation trigger {item!r}")
        return cfg


class Playbook(BaseModel):
    id: str
    kind: MandateKind
    description: str = ""
    opening_script: str                       # template path under prompts/
    tone: str = "collaborative"
    argumentation_models: list[str] = Field(default_factory=list)
    concession: ConcessionStrategyCfg
    meso: MesoCfg = Field(default_factory=MesoCfg)
    escalation: EscalationCfg = Field(default_factory=EscalationCfg)
    contract_template: str
    signature_flow: str = "standard_two_party"


class PlaybookRegistry:
    def __init__(self, playbook_dir: Path | str) -> None:
        self._playbooks: dict[str, Playbook] = {}
        self._load(Path(playbook_dir))

    def get(self, playbook_id: str) -> Playbook:
        try:
            return self._playbooks[playbook_id]
        except KeyError:
            raise PlaybookError(f"unknown playbook {playbook_id!r}") from None

    def ids(self) -> list[str]:
        return sorted(self._playbooks)

    def _load(self, playbook_dir: Path) -> None:
        for path in sorted(playbook_dir.glob("*.yaml")):
            raw = yaml.safe_load(path.read_text())
            playbook = self._parse(raw, path)
            if playbook.id in self._playbooks:
                raise PlaybookError(f"duplicate playbook id {playbook.id!r}")
            self._playbooks[playbook.id] = playbook

    @staticmethod
    def _parse(raw: dict, path: Path) -> Playbook:
        try:
            flow = raw["flow"]
            return Playbook(
                id=raw["id"],
                kind=MandateKind(raw["kind"]),
                description=raw.get("description", ""),
                opening_script=flow["opening"]["script"],
                tone=flow["opening"].get("tone", "collaborative"),
                argumentation_models=[m["id"] for m in flow.get("argumentation_models", [])],
                concession=ConcessionStrategyCfg(**flow["concession_strategy"]),
                meso=MesoCfg(**flow.get("meso", {})),
                escalation=EscalationCfg.parse(flow.get("escalation", {}).get("triggers", [])),
                contract_template=flow["closing"]["contract_template"],
                signature_flow=flow["closing"].get("signature_flow", "standard_two_party"),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise PlaybookError(f"invalid playbook {path.name}: {exc}") from exc
