import pytest

from exitdrill.exceptions import ValidationError
from exitdrill.protocols.yearn_v3 import (
    LiquidityRiskFlag,
    analyze_yearn_v3_liquidity,
    discover_yearn_v3_strategies,
    estimate_yearn_v3_withdrawal_waterfall,
    inspect_yearn_v3_strategies,
    inspect_yearn_v3_vault,
)

BLOCK_NUMBER = 26_177_300
DEPLOY_BLOCK = 24_271_831
VAULT_ADDRESS = "0x696d02Db93291651ED510704c9b286841d506987"
EXPECTED_TOTAL_ASSETS = 11_601_729_696_164


@pytest.mark.asyncio
async def test_analyze_yearn_v3_liquidity_default_queue_partial_mainnet(rpc_client):
    vault_snapshot = await inspect_yearn_v3_vault(
        rpc_client, VAULT_ADDRESS, BLOCK_NUMBER
    )
    queue_snapshots = await inspect_yearn_v3_strategies(
        rpc_client,
        VAULT_ADDRESS,
        vault_snapshot.default_queue,
        BLOCK_NUMBER,
        max_concurrency=4,
    )

    report = analyze_yearn_v3_liquidity(vault_snapshot, queue_snapshots)

    assert report.discovery is None
    assert report.total_assets == EXPECTED_TOTAL_ASSETS
    assert report.total_idle == 0
    assert report.total_debt == EXPECTED_TOTAL_ASSETS
    assert report.vault_accounting_gap == 0
    assert len(report.queue_strategies) == 6
    assert report.off_queue_strategies == ()
    assert report.is_debt_reconciled is False
    assert report.unaccounted_debt > 0
    assert report.idle_ratio_bps == 0
    assert report.default_path_coverage_bps is not None
    assert 0 < report.default_path_coverage_bps < 10_000
    assert report.total_coverage_bps == report.default_path_coverage_bps
    assert LiquidityRiskFlag.ZERO_IDLE in report.risk_flags
    assert LiquidityRiskFlag.UNACCOUNTED_DEBT in report.risk_flags
    assert LiquidityRiskFlag.OFF_QUEUE_DEBT not in report.risk_flags
    assert LiquidityRiskFlag.MISSING_QUEUE_STRATEGY not in report.risk_flags

    covered = estimate_yearn_v3_withdrawal_waterfall(
        report, report.default_path_estimated_liquidity
    )
    assert covered.from_idle == 0
    assert covered.is_fully_covered is True
    assert covered.estimated_shortfall == 0
    assert (
        sum(step.estimated_amount for step in covered.strategy_steps)
        == report.default_path_estimated_liquidity
    )

    full_exit = estimate_yearn_v3_withdrawal_waterfall(report, report.total_assets)
    assert full_exit.is_fully_covered is False
    assert (
        full_exit.total_estimated_fulfilled == report.default_path_estimated_liquidity
    )
    assert (
        full_exit.estimated_shortfall
        == report.total_assets - report.default_path_estimated_liquidity
    )
    assert full_exit.estimated_shortfall > 0

    with pytest.raises(ValidationError, match="use_default_queue is True"):
        estimate_yearn_v3_withdrawal_waterfall(
            report,
            1,
            strategy_queue=[vault_snapshot.default_queue[0]],
        )


@pytest.mark.slow
@pytest.mark.asyncio
async def test_analyze_yearn_v3_liquidity_full_discovery_reconciled_mainnet(
    rpc_client,
    logs_rpc_client,
):
    vault_snapshot = await inspect_yearn_v3_vault(
        rpc_client, VAULT_ADDRESS, BLOCK_NUMBER
    )
    discovery = await discover_yearn_v3_strategies(
        logs_rpc_client,
        VAULT_ADDRESS,
        BLOCK_NUMBER,
        from_block=DEPLOY_BLOCK,
        chunk_size=10_000,
        min_chunk_size=1_000,
        max_concurrency=2,
    )
    active_snapshots = await inspect_yearn_v3_strategies(
        rpc_client,
        VAULT_ADDRESS,
        discovery.active_strategies,
        BLOCK_NUMBER,
        max_concurrency=4,
    )

    report = analyze_yearn_v3_liquidity(
        vault_snapshot,
        active_snapshots,
        discovery=discovery,
    )

    assert report.discovery is discovery
    assert report.is_debt_reconciled is True
    assert report.unaccounted_debt == 0
    assert report.discovered_debt == EXPECTED_TOTAL_ASSETS
    assert report.vault_accounting_gap == 0
    assert len(report.queue_strategies) == 6
    assert len(report.off_queue_strategies) == 11
    assert len(report.strategies) == 17
    assert report.off_queue_debt > 0
    assert report.total_locked_debt > 0
    assert report.default_path_estimated_liquidity < report.total_estimated_withdrawable
    assert report.idle_ratio_bps == 0
    assert report.default_path_coverage_bps is not None
    assert report.total_coverage_bps is not None
    assert report.off_queue_debt_ratio_bps is not None
    assert 0 < report.default_path_coverage_bps < report.total_coverage_bps <= 10_000
    assert 0 < report.off_queue_debt_ratio_bps < 10_000
    assert report.duplicate_queue_strategies == ()
    assert report.missing_queue_strategies == ()
    assert report.asset_mismatch_strategies == ()
    assert report.inactive_strategies_with_debt == ()

    assert LiquidityRiskFlag.ZERO_IDLE in report.risk_flags
    assert LiquidityRiskFlag.OFF_QUEUE_DEBT in report.risk_flags
    assert LiquidityRiskFlag.LOCKED_STRATEGY_DEBT in report.risk_flags
    assert LiquidityRiskFlag.UNACCOUNTED_DEBT not in report.risk_flags

    full_exit = estimate_yearn_v3_withdrawal_waterfall(report, report.total_assets)
    assert full_exit.from_idle == 0
    assert full_exit.is_fully_covered is False
    assert (
        full_exit.total_estimated_fulfilled == report.default_path_estimated_liquidity
    )
    assert (
        full_exit.estimated_shortfall
        == report.total_assets - report.default_path_estimated_liquidity
    )
    assert full_exit.estimated_shortfall > 0
