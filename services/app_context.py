"""Composition root: wires the whole engine graph.

Local/dev/test builds use in-memory infrastructure (bus, repo, fake
connector/e-sign). Production swaps these for Kafka, PostgreSQL, and real
adapters behind the same interfaces — nothing else changes.

Subscription order matters and mirrors partition ordering in production:
the LifecycleHandler must apply each state transition before the next
automation stage consumes the same event.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable

from packages.connectors.fake import FakeProcurementConnector
from packages.events.bus import InMemoryEventBus
from packages.events.types import (AgreementReached, ContractGenerated,
                                   ErpWritebackConfirmed, OpportunityApproved,
                                   SessionCreated, SessionTerminal,
                                   SignatureCompleted, SignatureDeclined,
                                   SignatureRequested, SupplierMessageReceived,
                                   SupplierVerificationFailed, SupplierVerified)
from packages.identity.machine import InMemoryIdentityService
from packages.llm.client import FakeLlmClient, LlmClient
from services import paths
from services.audit.log import AuditLog
from services.automation.store import LocalDocumentStore
from services.automation.workers.contract_generator import ContractGeneratorWorker
from services.automation.workers.erp_writeback import ErpWritebackWorker
from services.automation.workers.signature_router import (FakeESignAdapter,
                                                          SignatureRouterWorker)
from services.automation.workers.supplier_verifier import SupplierVerifierWorker
from services.decision.engine import DecisionEngine
from services.guardrail.service import GuardrailService
from services.market_data.service import MarketDataService
from services.nlg.service import NlgService
from services.nlu.service import NluService
from services.opportunity.miner import OpportunityMiner
from services.orchestrator.handlers import (LifecycleHandler, SessionStarter,
                                            TurnHandler)
from services.orchestrator.repository import InMemoryRepository
from services.playbook_registry.registry import PlaybookRegistry
from services.telemetry.drift import DriftMonitor, GovernanceService


@dataclass
class AppContext:
    bus: InMemoryEventBus
    repo: InMemoryRepository
    audit: AuditLog
    identity: InMemoryIdentityService
    playbooks: PlaybookRegistry
    engine: DecisionEngine
    guardrails: GuardrailService
    nlu: NluService
    nlg: NlgService
    turn_handler: TurnHandler
    starter: SessionStarter
    lifecycle: LifecycleHandler
    miner: OpportunityMiner
    market_data: MarketDataService
    governance: GovernanceService
    connector: FakeProcurementConnector
    esign: FakeESignAdapter
    doc_store: LocalDocumentStore


def build_app_context(
    llm_client: LlmClient | None = None,
    now_fn: Callable[[], datetime] | None = None,
    var_dir: Path | None = None,
) -> AppContext:
    bus = InMemoryEventBus()
    repo = InMemoryRepository()
    audit = AuditLog(now_fn=now_fn)
    identity = InMemoryIdentityService(now_fn=now_fn)
    playbooks = PlaybookRegistry(paths.PLAYBOOKS_DIR)
    engine = DecisionEngine()
    guardrails = GuardrailService(
        identity, repo,
        today_fn=(lambda: now_fn().date()) if now_fn else None,
    )
    llm = llm_client or FakeLlmClient()
    nlu = NluService(llm, paths.PROMPTS_DIR)
    nlg = NlgService(paths.PROMPTS_DIR)
    connector = FakeProcurementConnector()
    esign = FakeESignAdapter()
    doc_store = LocalDocumentStore(var_dir or paths.VAR_DIR / "documents")
    market_data = MarketDataService()

    governance = GovernanceService(repo, bus, DriftMonitor())
    starter = SessionStarter(repo, playbooks, nlg, bus, now_fn=now_fn)
    turn_handler = TurnHandler(repo, nlu, engine, guardrails, nlg,
                               playbooks, bus, audit, governance, now_fn=now_fn)
    lifecycle = LifecycleHandler(repo, bus)
    contract_generator = ContractGeneratorWorker(doc_store, paths.TEMPLATES_DIR, bus)
    signature_router = SignatureRouterWorker(esign, bus, auto_complete=True)
    erp_writeback = ErpWritebackWorker(connector, repo, bus)
    supplier_verifier = SupplierVerifierWorker(repo, bus)
    miner = OpportunityMiner(repo, bus)

    # -- wiring (order matters: lifecycle transitions before dependent workers)
    bus.subscribe(OpportunityApproved, starter.on_opportunity_approved)
    bus.subscribe(SessionCreated, supplier_verifier.handle)
    bus.subscribe(SupplierVerified, starter.on_supplier_verified)
    bus.subscribe(SupplierVerificationFailed, starter.on_supplier_verification_failed)
    bus.subscribe(SupplierMessageReceived, turn_handler.on_supplier_message)
    bus.subscribe(AgreementReached, contract_generator.handle)
    bus.subscribe(ContractGenerated, lifecycle.on_contract_generated)
    bus.subscribe(ContractGenerated, signature_router.handle)
    bus.subscribe(SignatureRequested, lifecycle.on_signature_requested)
    bus.subscribe(SignatureCompleted, lifecycle.on_signature_completed)
    bus.subscribe(SignatureCompleted, erp_writeback.handle)
    bus.subscribe(SignatureDeclined, lifecycle.on_signature_declined)
    bus.subscribe(ErpWritebackConfirmed, lifecycle.on_erp_writeback_confirmed)
    bus.subscribe(SessionTerminal, governance.on_session_terminal)

    return AppContext(
        bus=bus, repo=repo, audit=audit, identity=identity,
        playbooks=playbooks, engine=engine, guardrails=guardrails,
        nlu=nlu, nlg=nlg, turn_handler=turn_handler, starter=starter,
        lifecycle=lifecycle, miner=miner, market_data=market_data,
        governance=governance, connector=connector, esign=esign,
        doc_store=doc_store,
    )
