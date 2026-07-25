from decimal import Decimal

from packages.events.bus import InMemoryEventBus
from packages.events.types import OpportunityCandidateFound
from services.opportunity.miner import MinerWeights, OpportunityMiner
from services.orchestrator.repository import InMemoryRepository
from tests.helpers import make_mandate, make_supplier


async def make_miner(suppliers, weights=None):
    repo = InMemoryRepository()
    for s in suppliers:
        await repo.save_supplier(s)
    bus = InMemoryEventBus()
    return OpportunityMiner(repo, bus, weights=weights), bus


async def test_high_spend_large_gap_supplier_scores_above_threshold():
    supplier = make_supplier("sup-1")
    supplier.annual_spend = Decimal(500_000)
    supplier.current_payment_terms_days = 30  # target is 75: big gap
    miner, bus = await make_miner([supplier])
    mandate = make_mandate()
    mandate.supplier_ids = ["sup-1"]

    candidates = await miner.scan(mandate)

    assert len(candidates) == 1
    assert candidates[0].supplier_id == "sup-1"
    assert any(isinstance(e, OpportunityCandidateFound) for e in bus.published)


async def test_supplier_already_at_target_terms_and_low_relative_spend_scores_low():
    # spend_norm is relative to the cohort's max spend, so this needs a
    # second, much bigger supplier to make "sup-1"'s spend register as small.
    big = make_supplier("sup-big")
    big.annual_spend = Decimal(1_000_000)
    big.current_payment_terms_days = 75  # also at target, isolates spend
    target = make_supplier("sup-1")
    target.annual_spend = Decimal(1)
    target.current_payment_terms_days = 75  # already at target: zero gap
    miner, bus = await make_miner([big, target])
    mandate = make_mandate()
    mandate.supplier_ids = ["sup-big", "sup-1"]

    candidates = await miner.scan(mandate)

    assert "sup-1" not in {c.supplier_id for c in candidates}


async def test_unregistered_supplier_id_is_skipped_not_raised():
    # Regression: mandate.supplier_ids referencing a supplier the repo has
    # never seen used to raise NotFound out of scan() unhandled.
    miner, bus = await make_miner([])
    mandate = make_mandate()
    mandate.supplier_ids = ["sup-does-not-exist"]

    candidates = await miner.scan(mandate)

    assert candidates == []


async def test_no_suppliers_returns_empty():
    miner, bus = await make_miner([])
    mandate = make_mandate()
    mandate.supplier_ids = []

    assert await miner.scan(mandate) == []
    assert bus.published == []


async def test_risk_flags_suppress_an_otherwise_qualifying_supplier():
    supplier = make_supplier("sup-1")
    supplier.annual_spend = Decimal(500_000)
    supplier.current_payment_terms_days = 30
    supplier.risk_flags = ["sanctions_hit", "kyc_incomplete", "watchlist"]
    miner, bus = await make_miner([supplier])
    mandate = make_mandate()
    mandate.supplier_ids = ["sup-1"]

    candidates = await miner.scan(mandate)

    assert candidates == []


async def test_relative_spend_scoring_uses_cohort_max():
    big = make_supplier("sup-big")
    big.annual_spend = Decimal(1_000_000)
    big.current_payment_terms_days = 75  # no terms gap, isolates the spend factor
    small = make_supplier("sup-small")
    small.annual_spend = Decimal(1)
    small.current_payment_terms_days = 75
    miner, bus = await make_miner(
        [big, small], weights=MinerWeights(spend=1.0, terms_gap=0.0,
                                           renewal_proximity=0.0, threshold=0.01))
    mandate = make_mandate()
    mandate.supplier_ids = ["sup-big", "sup-small"]

    candidates = await miner.scan(mandate)

    scores = {c.supplier_id: c.score for c in candidates}
    assert scores["sup-big"] == 1.0  # normalized against itself as max_spend
    assert "sup-small" not in scores  # ~0 relative spend, below threshold
