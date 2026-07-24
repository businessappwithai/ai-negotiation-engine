"""AgreementReached → filled contract document (architecture §10).

Idempotency: keyed on (session_id, agreed_offer_hash) — re-delivery of the
event re-emits the prior ContractGenerated instead of regenerating.
"""
from __future__ import annotations

from pathlib import Path

from jinja2 import Environment, FileSystemLoader, StrictUndefined

from packages.events.bus import EventBus
from packages.events.types import AgreementReached, ContractGenerated
from services.automation.store import LocalDocumentStore
from services.nlg.formatting import fmt_term


class ContractGeneratorWorker:
    def __init__(self, store: LocalDocumentStore, templates_dir: Path,
                 bus: EventBus) -> None:
        self._store = store
        self._bus = bus
        self._env = Environment(
            loader=FileSystemLoader(str(templates_dir)),
            undefined=StrictUndefined,
            autoescape=False,
            trim_blocks=True,
            lstrip_blocks=True,
        )

    async def handle(self, event: AgreementReached) -> None:
        assert event.session_id is not None
        existing = self._store.find(event.session_id, event.offer_hash)
        if existing is not None:
            await self._bus.publish(ContractGenerated(
                session_id=event.session_id, tenant_id=event.tenant_id,
                document_uri=existing.uri, document_sha256=existing.sha256,
                offer_hash=event.offer_hash))
            return

        template = self._env.get_template(event.contract_template)
        content = template.render(
            mandate_id=event.mandate_id,
            supplier=event.supplier_snapshot,
            effective_date=event.effective_date.isoformat(),
            term_lines=[fmt_term(t, v) for t, v in
                        sorted(event.agreed_offer.terms.items(),
                               key=lambda kv: kv[0].value)],
        )
        stored = self._store.put_text(
            event.session_id, event.offer_hash, event.contract_template, content)
        await self._bus.publish(ContractGenerated(
            session_id=event.session_id, tenant_id=event.tenant_id,
            document_uri=stored.uri, document_sha256=stored.sha256,
            offer_hash=event.offer_hash))
