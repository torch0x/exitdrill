from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from hexbytes import HexBytes

from exitdrill.models import (
    BlockContext,
    ERC4626PositionSnapshot,
    TokenMetadata,
    VaultSnapshot,
)
from exitdrill.protocols.yearn_v3 import (
    STRATEGY_CHANGE_ADDED,
    STRATEGY_CHANGE_REVOKED,
    STRATEGY_CHANGED_TOPIC0,
    LiquidityRiskFlag,
    YearnV3LiquidityReport,
    YearnV3StrategyParams,
    YearnV3StrategySnapshot,
    YearnV3VaultSnapshot,
    analyze_yearn_v3_liquidity,
    discover_yearn_v3_strategies,
    estimate_yearn_v3_withdrawal_waterfall,
    inspect_yearn_v3_strategies,
    inspect_yearn_v3_vault,
)

DEPLOY_BLOCK = 10_000
BLOCK_NUMBER = 10_025
BLOCK_HASH = "0x" + "de" * 32
BLOCK_TIMESTAMP = 1_740_000_000

VAULT_ADDRESS = "0x696d02Db93291651ED510704c9b286841d506987"
USDC_ADDRESS = "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48"

STRATEGY_1 = "0x0000000000000000000000000000000000000001"
STRATEGY_2 = "0x0000000000000000000000000000000000000002"
STRATEGY_3 = "0x0000000000000000000000000000000000000003"
STRATEGY_4 = "0x0000000000000000000000000000000000000004"


def _encode_address_topic(address: str) -> HexBytes:
    return HexBytes("0x" + "00" * 12 + address[2:].lower())


def _encode_uint256_topic(value: int) -> HexBytes:
    return HexBytes(value.to_bytes(32, "big"))


def _make_strategy_changed_log(
    strategy_address: str,
    change_type: int,
    *,
    block_number: int,
    tx_index: int = 0,
    log_index: int = 0,
) -> dict[str, Any]:
    return {
        "address": VAULT_ADDRESS,
        "topics": [
            HexBytes(STRATEGY_CHANGED_TOPIC0),
            _encode_address_topic(strategy_address),
            _encode_uint256_topic(change_type),
        ],
        "data": HexBytes("0x"),
        "blockNumber": block_number,
        "transactionIndex": tx_index,
        "logIndex": log_index,
    }


def _build_simulated_mainnet_w3() -> tuple[MagicMock, list[int]]:
    """Build a coherent in-memory AsyncWeb3 mock for end-to-end pipeline verification."""
    observed_call_blocks: list[int] = []

    strategy_params: dict[str, tuple[int, int, int, int]] = {
        STRATEGY_1: (1_700_000_001, 1_700_010_000, 500_000_000, 1_000_000_000),
        STRATEGY_2: (1_700_000_002, 1_700_010_000, 0, 500_000_000),
        STRATEGY_3: (1_700_000_003, 1_700_010_000, 400_000_000, 400_000_000),
        STRATEGY_4: (0, 0, 0, 0),
    }

    strategy_state: dict[str, dict[str, Any]] = {
        STRATEGY_1: {
            "name": "Aave V3 USDC",
            "symbol": "ysUSDC-Aave",
            "decimals": 6,
            "asset": USDC_ADDRESS,
            "totalAssets": 1_020_000_000,
            "totalSupply": 1_000_000_000,
            "shares": 500_000_000,
            "assets_value": 510_000_000,
            "max_withdraw": 510_000_000,
            "max_redeem": 500_000_000,
        },
        STRATEGY_2: {
            "name": "Reserve Idle Strategy",
            "symbol": "ysUSDC-Reserve",
            "decimals": 6,
            "asset": USDC_ADDRESS,
            "totalAssets": 0,
            "totalSupply": 0,
            "shares": 0,
            "assets_value": 0,
            "max_withdraw": 0,
            "max_redeem": 0,
        },
        STRATEGY_3: {
            "name": "Pendle PT Off-Queue",
            "symbol": "ysUSDC-Pendle",
            "decimals": 6,
            "asset": USDC_ADDRESS,
            "totalAssets": 390_000_000,
            "totalSupply": 400_000_000,
            "shares": 400_000_000,
            "assets_value": 390_000_000,
            "max_withdraw": 300_000_000,
            "max_redeem": 307_692_307,
        },
    }

    all_logs = [
        _make_strategy_changed_log(
            STRATEGY_1, STRATEGY_CHANGE_ADDED, block_number=10_002, log_index=0
        ),
        _make_strategy_changed_log(
            STRATEGY_2, STRATEGY_CHANGE_ADDED, block_number=10_005, log_index=0
        ),
        _make_strategy_changed_log(
            STRATEGY_4, STRATEGY_CHANGE_ADDED, block_number=10_008, log_index=0
        ),
        _make_strategy_changed_log(
            STRATEGY_4, STRATEGY_CHANGE_REVOKED, block_number=10_015, log_index=1
        ),
        _make_strategy_changed_log(
            STRATEGY_3, STRATEGY_CHANGE_ADDED, block_number=10_022, log_index=0
        ),
    ]

    class _FakeFunctionCall:
        def __init__(self, result: Any) -> None:
            self._result = result

        async def call(self, *, block_identifier: int) -> Any:
            observed_call_blocks.append(block_identifier)
            assert block_identifier == BLOCK_NUMBER
            return self._result

    class _FakeFunctions:
        def __init__(self, address: str) -> None:
            self._address = address

        def __getattr__(self, fn_name: str):
            def _invoke(*args: Any) -> _FakeFunctionCall:
                if self._address == USDC_ADDRESS:
                    token_values = {
                        "name": "USD Coin",
                        "symbol": "USDC",
                        "decimals": 6,
                    }
                    return _FakeFunctionCall(token_values[fn_name])

                if self._address == VAULT_ADDRESS:
                    vault_values = {
                        "name": "USD yVault",
                        "symbol": "yvUSDC",
                        "decimals": 6,
                        "asset": USDC_ADDRESS,
                        "totalAssets": 1_000_000_000,
                        "totalSupply": 950_000_000,
                        "apiVersion": "3.0.4",
                        "totalIdle": 100_000_000,
                        "totalDebt": 900_000_000,
                        "get_default_queue": [STRATEGY_1, STRATEGY_2],
                        "use_default_queue": True,
                    }
                    if fn_name == "strategies":
                        assert len(args) == 1
                        return _FakeFunctionCall(strategy_params[args[0]])
                    return _FakeFunctionCall(vault_values[fn_name])

                if self._address in strategy_state:
                    state = strategy_state[self._address]
                    if fn_name == "balanceOf":
                        assert args == (VAULT_ADDRESS,)
                        return _FakeFunctionCall(state["shares"])
                    if fn_name == "maxWithdraw":
                        assert args == (VAULT_ADDRESS,)
                        return _FakeFunctionCall(state["max_withdraw"])
                    if fn_name == "maxRedeem":
                        assert args == (VAULT_ADDRESS,)
                        return _FakeFunctionCall(state["max_redeem"])
                    if fn_name == "convertToAssets":
                        assert args == (state["shares"],)
                        return _FakeFunctionCall(state["assets_value"])
                    return _FakeFunctionCall(state[fn_name])

                raise AssertionError(
                    f"Unexpected call {fn_name}{args} on {self._address}"
                )

            return _invoke

    def _contract(*, address: str, abi: list[dict[str, Any]]) -> MagicMock:
        contract = MagicMock()
        contract.functions = _FakeFunctions(address)
        return contract

    async def _get_block(
        block_identifier: int, *, full_transactions: bool = False
    ) -> dict[str, Any]:
        assert block_identifier == BLOCK_NUMBER
        assert full_transactions is False
        return {
            "number": BLOCK_NUMBER,
            "hash": HexBytes(BLOCK_HASH),
            "timestamp": BLOCK_TIMESTAMP,
        }

    async def _get_code(address: str, *, block_identifier: int) -> HexBytes:
        assert address == VAULT_ADDRESS
        if block_identifier >= DEPLOY_BLOCK:
            return HexBytes("0x60806040")
        return HexBytes("0x")

    async def _get_logs(filter_params: dict[str, Any]) -> list[dict[str, Any]]:
        assert filter_params["address"] == VAULT_ADDRESS
        assert filter_params["topics"] == [STRATEGY_CHANGED_TOPIC0]
        lo = filter_params["fromBlock"]
        hi = filter_params["toBlock"]
        return [log for log in all_logs if lo <= log["blockNumber"] <= hi]

    mock_w3 = MagicMock()
    mock_w3.eth.contract.side_effect = _contract
    mock_w3.eth.get_block = AsyncMock(side_effect=_get_block)
    mock_w3.eth.get_code = AsyncMock(side_effect=_get_code)
    mock_w3.eth.get_logs = AsyncMock(side_effect=_get_logs)
    return mock_w3, observed_call_blocks


@pytest.mark.asyncio
async def test_yearn_v3_end_to_end_pipeline_is_reconciled_pinned_and_reproducible():
    async def _run_pipeline() -> tuple[YearnV3LiquidityReport, list[int]]:
        mock_w3, call_blocks = _build_simulated_mainnet_w3()
        vault_snapshot = await inspect_yearn_v3_vault(
            mock_w3, VAULT_ADDRESS, BLOCK_NUMBER
        )
        discovery = await discover_yearn_v3_strategies(
            mock_w3,
            VAULT_ADDRESS,
            BLOCK_NUMBER,
            from_block=None,
            chunk_size=10,
            max_concurrency=2,
        )
        strategy_snapshots = await inspect_yearn_v3_strategies(
            mock_w3,
            VAULT_ADDRESS,
            discovery.active_strategies,
            BLOCK_NUMBER,
            max_concurrency=2,
        )
        report = analyze_yearn_v3_liquidity(
            vault_snapshot,
            strategy_snapshots,
            discovery=discovery,
        )
        return report, call_blocks

    report, call_blocks = await _run_pipeline()
    second_report, _ = await _run_pipeline()

    # Every eth_call across vault, discovery, and strategy inspection was block-pinned.
    assert len(call_blocks) > 0
    assert set(call_blocks) == {BLOCK_NUMBER}

    # Discovery found exact deployment block via eth_getCode binary search and classified all strategies.
    assert report.discovery is not None
    assert report.discovery.from_block == DEPLOY_BLOCK
    assert report.discovery.default_queue == (STRATEGY_1, STRATEGY_2)
    assert report.discovery.active_strategies == (STRATEGY_1, STRATEGY_2, STRATEGY_3)
    assert report.discovery.off_queue_active_strategies == (STRATEGY_3,)
    assert report.discovery.revoked_strategies == (STRATEGY_4,)

    # Liquidity analysis reconciles 100% of debt and detects off-queue, locked, and loss risks.
    assert report.is_debt_reconciled is True
    assert report.unaccounted_debt == 0
    assert report.vault_accounting_gap == 0
    assert report.discovered_debt == 900_000_000
    assert report.queue_debt == 500_000_000
    assert report.off_queue_debt == 400_000_000
    assert report.default_path_estimated_liquidity == 600_000_000
    assert report.total_estimated_withdrawable == 900_000_000
    assert report.total_locked_debt == 100_000_000
    assert report.total_unrealized_pnl == 0  # +10 USDC on S1 offset by -10 USDC on S3
    assert report.risk_flags == (
        LiquidityRiskFlag.OFF_QUEUE_DEBT,
        LiquidityRiskFlag.LOCKED_STRATEGY_DEBT,
        LiquidityRiskFlag.UNREALIZED_LOSS,
    )

    # Withdrawal waterfall covers exact default path and exposes off-queue shortfall on 100% exit.
    covered = estimate_yearn_v3_withdrawal_waterfall(report, 600_000_000)
    assert covered.from_idle == 100_000_000
    assert len(covered.strategy_steps) == 1
    assert covered.strategy_steps[0].address == STRATEGY_1
    assert covered.strategy_steps[0].estimated_amount == 500_000_000
    assert covered.strategy_steps[0].remaining_after == 0
    assert covered.is_fully_covered is True

    full_exit = estimate_yearn_v3_withdrawal_waterfall(report, report.total_assets)
    assert full_exit.is_fully_covered is False
    assert full_exit.total_estimated_fulfilled == 600_000_000
    assert full_exit.estimated_shortfall == 400_000_000

    # End-to-end determinism and hashability.
    assert report == second_report
    assert hash(report) == hash(second_report)


def _assert_exact_int(value: Any, label: str) -> None:
    assert type(value) is int, f"{label} must be exact int, got {type(value).__name__}."


def _make_invariant_case(
    *,
    total_assets: int,
    total_idle: int,
    total_debt: int,
    default_queue: tuple[str, ...],
    use_default_queue: bool,
    strategy_specs: list[tuple[str, int, int, int, int]],
) -> tuple[YearnV3VaultSnapshot, list[YearnV3StrategySnapshot]]:
    vault = YearnV3VaultSnapshot(
        vault=VaultSnapshot(
            address=VAULT_ADDRESS,
            name="Invariant Vault",
            symbol="yvINV",
            decimals=6,
            asset=TokenMetadata(
                address=USDC_ADDRESS, name="USD Coin", symbol="USDC", decimals=6
            ),
            block=BlockContext(
                number=BLOCK_NUMBER, hash=BLOCK_HASH, timestamp=BLOCK_TIMESTAMP
            ),
            total_assets=total_assets,
            total_supply=total_assets,
        ),
        api_version="3.0.4",
        total_idle=total_idle,
        total_debt=total_debt,
        default_queue=default_queue,
        use_default_queue=use_default_queue,
    )
    snapshots = [
        YearnV3StrategySnapshot(
            address=addr,
            vault_address=VAULT_ADDRESS,
            block_number=BLOCK_NUMBER,
            name=f"Strategy {idx}",
            symbol=f"S{idx}",
            decimals=6,
            asset_address=USDC_ADDRESS,
            total_assets=max(assets_value, 1),
            total_supply=max(debt, 1),
            params=YearnV3StrategyParams(
                activation=1_700_000_000,
                last_report=1_700_010_000,
                current_debt=debt,
                max_debt=max_debt,
            ),
            position=ERC4626PositionSnapshot(
                vault_address=addr,
                owner=VAULT_ADDRESS,
                block_number=BLOCK_NUMBER,
                shares=debt,
                assets_value=assets_value,
                max_withdraw=max_withdraw,
                max_redeem=debt,
            ),
        )
        for idx, (addr, debt, max_debt, assets_value, max_withdraw) in enumerate(
            strategy_specs
        )
    ]
    return vault, snapshots


@pytest.mark.parametrize(
    "case_kwargs",
    [
        {
            "total_assets": 0,
            "total_idle": 0,
            "total_debt": 0,
            "default_queue": (),
            "use_default_queue": True,
            "strategy_specs": [],
        },
        {
            "total_assets": 1_000,
            "total_idle": 1_000,
            "total_debt": 0,
            "default_queue": (),
            "use_default_queue": True,
            "strategy_specs": [],
        },
        {
            "total_assets": 1_000,
            "total_idle": 0,
            "total_debt": 1_000,
            "default_queue": (STRATEGY_1, STRATEGY_2),
            "use_default_queue": True,
            "strategy_specs": [
                (STRATEGY_1, 600, 1_000, 620, 620),
                (STRATEGY_2, 100, 500, 95, 50),
                (STRATEGY_3, 300, 300, 300, 200),
            ],
        },
        {
            "total_assets": 1_050,
            "total_idle": 200,
            "total_debt": 800,
            "default_queue": (STRATEGY_1, STRATEGY_1, STRATEGY_2),
            "use_default_queue": False,
            "strategy_specs": [
                (STRATEGY_1, 500, 500, 480, 400),
            ],
        },
    ],
    ids=[
        "empty_vault",
        "fully_idle_vault",
        "zero_idle_mixed_queue_and_off_queue",
        "duplicate_and_missing_queue_with_gap",
    ],
)
def test_liquidity_and_waterfall_accounting_invariants(case_kwargs):
    vault, strategies = _make_invariant_case(**case_kwargs)
    report = analyze_yearn_v3_liquidity(vault, strategies)

    # Exact raw integer types across all vault financial aggregates.
    for field_name in (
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
    ):
        _assert_exact_int(getattr(report, field_name), field_name)

    # Core accounting & monotonicity identities.
    assert report.queue_debt + report.off_queue_debt == report.discovered_debt
    assert report.discovered_debt + report.unaccounted_debt == report.total_debt
    assert (
        report.total_idle + report.total_debt + report.vault_accounting_gap
        == report.total_assets
    )
    assert (
        report.queue_estimated_withdrawable + report.queue_locked_debt
        == report.queue_debt
    )
    assert (
        report.off_queue_estimated_withdrawable + report.off_queue_locked_debt
        == report.off_queue_debt
    )
    assert report.queue_locked_debt + report.off_queue_locked_debt == (
        report.total_locked_debt
    )
    assert (
        0
        <= report.total_idle
        <= report.default_path_estimated_liquidity
        <= report.total_estimated_withdrawable
    )
    assert report.is_debt_reconciled is (report.unaccounted_debt == 0)

    for item in report.strategies:
        _assert_exact_int(item.estimated_withdrawable, "estimated_withdrawable")
        _assert_exact_int(item.locked_debt, "locked_debt")
        _assert_exact_int(item.unrealized_pnl, "unrealized_pnl")
        assert (
            item.estimated_withdrawable + item.locked_debt
            == item.strategy.params.current_debt
        )
        assert 0 <= item.estimated_withdrawable <= item.strategy.params.current_debt
        assert item.estimated_withdrawable <= item.strategy.position.max_withdraw

    # Waterfall identities across boundary amounts.
    probe_amounts = sorted(
        {
            0,
            1,
            report.total_idle,
            report.default_path_estimated_liquidity,
            report.default_path_estimated_liquidity + 1,
            report.total_assets,
            report.total_assets + 1,
        }
    )
    for amount in probe_amounts:
        wf = estimate_yearn_v3_withdrawal_waterfall(report, amount)
        _assert_exact_int(wf.requested_assets, "requested_assets")
        _assert_exact_int(wf.from_idle, "from_idle")
        _assert_exact_int(wf.total_estimated_fulfilled, "total_estimated_fulfilled")
        _assert_exact_int(wf.estimated_shortfall, "estimated_shortfall")

        step_sum = sum(step.estimated_amount for step in wf.strategy_steps)
        assert wf.from_idle + step_sum == wf.total_estimated_fulfilled
        assert wf.total_estimated_fulfilled + wf.estimated_shortfall == amount
        assert wf.is_fully_covered is (wf.estimated_shortfall == 0)
        assert wf.total_estimated_fulfilled <= report.default_path_estimated_liquidity

        if wf.strategy_steps:
            prev_remaining = amount - wf.from_idle
            for step in wf.strategy_steps:
                assert step.estimated_amount > 0
                assert step.remaining_after == prev_remaining - step.estimated_amount
                assert step.remaining_after < prev_remaining
                prev_remaining = step.remaining_after
            assert wf.strategy_steps[-1].remaining_after == wf.estimated_shortfall
