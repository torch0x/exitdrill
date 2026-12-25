import pytest

from exitdrill.protocols.yearn_v3 import (
    LiquidityRiskFlag,
    YearnV3LiquidityReport,
    analyze_yearn_v3_liquidity,
    estimate_yearn_v3_withdrawal_waterfall,
    inspect_yearn_v3_strategies,
    inspect_yearn_v3_vault,
)

EARLIER_BLOCK = 25_000_000
LATER_BLOCK = 26_177_300

YVUSD_ADDRESS = "0x696d02Db93291651ED510704c9b286841d506987"
YVWETH_ADDRESS = "0xc56413869c6CDf96496f2b1eF801fEDBdFA7dDB0"
WETH_ADDRESS = "0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2"

EXPECTED_YVUSD_ASSETS_EARLIER = 7_139_251_744_093
EXPECTED_YVUSD_ASSETS_LATER = 11_601_729_696_164

REPORT_INT_FIELDS = (
    "total_assets",
    "total_idle",
    "total_debt",
    "discovered_debt",
    "unaccounted_debt",
    "vault_accounting_gap",
    "queue_debt",
    "queue_estimated_withdrawable",
    "queue_locked_debt",
    "off_queue_debt",
    "off_queue_estimated_withdrawable",
    "off_queue_locked_debt",
    "default_path_estimated_liquidity",
    "total_estimated_withdrawable",
    "total_locked_debt",
    "total_unrealized_pnl",
)


async def _build_queue_liquidity_report(
    rpc_client,
    vault_address: str,
    block_number: int,
) -> YearnV3LiquidityReport:
    vault_snapshot = await inspect_yearn_v3_vault(
        rpc_client, vault_address, block_number
    )
    queue_snapshots = await inspect_yearn_v3_strategies(
        rpc_client,
        vault_address,
        tuple(dict.fromkeys(vault_snapshot.default_queue)),
        block_number,
        max_concurrency=4,
    )
    return analyze_yearn_v3_liquidity(vault_snapshot, queue_snapshots)


@pytest.mark.asyncio
async def test_yearn_v3_multi_block_state_evolution_mainnet(rpc_client):
    earlier = await _build_queue_liquidity_report(
        rpc_client, YVUSD_ADDRESS, EARLIER_BLOCK
    )
    later = await _build_queue_liquidity_report(rpc_client, YVUSD_ADDRESS, LATER_BLOCK)

    assert earlier.vault.vault.block.number == EARLIER_BLOCK
    assert later.vault.vault.block.number == LATER_BLOCK
    assert earlier.vault.vault.block.hash != later.vault.vault.block.hash
    assert earlier.vault.vault.block.timestamp < later.vault.vault.block.timestamp

    assert earlier.total_assets == EXPECTED_YVUSD_ASSETS_EARLIER
    assert later.total_assets == EXPECTED_YVUSD_ASSETS_LATER
    assert earlier.vault_accounting_gap == 0
    assert later.vault_accounting_gap == 0

    # Default queue membership and queue-level lock state evolved between blocks.
    assert earlier.vault.default_queue != later.vault.default_queue
    assert earlier.queue_locked_debt > 0
    assert LiquidityRiskFlag.LOCKED_STRATEGY_DEBT in earlier.risk_flags
    assert later.queue_locked_debt == 0


@pytest.mark.asyncio
async def test_yearn_v3_second_mainnet_vault_18_decimals_yvweth(rpc_client):
    report = await _build_queue_liquidity_report(
        rpc_client, YVWETH_ADDRESS, LATER_BLOCK
    )

    assert report.vault.vault.address == YVWETH_ADDRESS
    assert report.vault.vault.symbol == "yvWETH-1"
    assert report.vault.vault.decimals == 18
    assert report.vault.api_version == "3.0.2"
    assert report.vault.vault.asset.address == WETH_ADDRESS
    assert report.vault.vault.asset.symbol == "WETH"
    assert report.vault.vault.asset.decimals == 18
    assert report.vault.vault.block.number == LATER_BLOCK

    assert report.total_assets > 0
    assert report.vault_accounting_gap == 0
    assert len(report.queue_strategies) == 3
    assert report.total_locked_debt > 0
    assert report.default_path_coverage_bps is not None
    assert 0 < report.default_path_coverage_bps < 5_000
    assert LiquidityRiskFlag.ZERO_IDLE in report.risk_flags
    assert LiquidityRiskFlag.LOCKED_STRATEGY_DEBT in report.risk_flags
    assert LiquidityRiskFlag.UNACCOUNTED_DEBT in report.risk_flags

    # 10% exit is covered via liquid queue strategies; 50% hits shortfall due to Q[0] lock + off-queue debt.
    ten_pct = estimate_yearn_v3_withdrawal_waterfall(
        report, (report.total_assets * 10) // 100
    )
    fifty_pct = estimate_yearn_v3_withdrawal_waterfall(
        report, (report.total_assets * 50) // 100
    )
    assert ten_pct.is_fully_covered is True
    assert ten_pct.estimated_shortfall == 0
    assert fifty_pct.is_fully_covered is False
    assert fifty_pct.estimated_shortfall > 0


@pytest.mark.asyncio
async def test_yearn_v3_mainnet_report_reproducibility_and_exact_int_types(rpc_client):
    first = await _build_queue_liquidity_report(rpc_client, YVWETH_ADDRESS, LATER_BLOCK)
    second = await _build_queue_liquidity_report(
        rpc_client, YVWETH_ADDRESS, LATER_BLOCK
    )

    assert first == second
    assert hash(first) == hash(second)

    for field_name in REPORT_INT_FIELDS:
        assert type(getattr(first, field_name)) is int

    for item in first.strategies:
        assert type(item.estimated_withdrawable) is int
        assert type(item.locked_debt) is int
        assert type(item.unrealized_pnl) is int

    wf = estimate_yearn_v3_withdrawal_waterfall(first, first.total_assets)
    assert type(wf.requested_assets) is int
    assert type(wf.from_idle) is int
    assert type(wf.total_estimated_fulfilled) is int
    assert type(wf.estimated_shortfall) is int
    for step in wf.strategy_steps:
        assert type(step.estimated_amount) is int
        assert type(step.remaining_after) is int
