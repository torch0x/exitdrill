import pytest

from exitdrill.exceptions import ValidationError
from exitdrill.models import (
    BlockContext,
    ERC4626PositionSnapshot,
    TokenMetadata,
    VaultSnapshot,
    WithdrawalSourceEstimate,
    WithdrawalWaterfallEstimate,
)
from exitdrill.protocols.yearn_v3 import (
    LiquidityRiskFlag,
    YearnV3StrategyDiscovery,
    YearnV3StrategyParams,
    YearnV3StrategySnapshot,
    YearnV3VaultSnapshot,
    analyze_yearn_v3_liquidity,
    estimate_yearn_v3_withdrawal_waterfall,
)

BLOCK_NUMBER = 26_177_300
BLOCK_HASH = "0x" + "ab" * 32
BLOCK_TIMESTAMP = 1_740_000_000

VAULT_ADDRESS = "0x696d02Db93291651ED510704c9b286841d506987"
OTHER_VAULT = "0x83F20F44975D03b1b09e64809B757c47f942BEeA"
USDC_ADDRESS = "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48"
DAI_ADDRESS = "0x6B175474E89094C44Da98b954EedeAC495271d0F"

STRATEGY_1 = "0x0000000000000000000000000000000000000001"
STRATEGY_2 = "0x0000000000000000000000000000000000000002"
STRATEGY_3 = "0x0000000000000000000000000000000000000003"
STRATEGY_4 = "0x0000000000000000000000000000000000000004"


def _make_vault_snapshot(
    *,
    vault_address: str = VAULT_ADDRESS,
    asset_address: str = USDC_ADDRESS,
    block_number: int = BLOCK_NUMBER,
    total_assets: int = 1_000,
    total_supply: int = 1_000,
    total_idle: int = 200,
    total_debt: int = 800,
    default_queue: tuple[str, ...] = (STRATEGY_1, STRATEGY_2),
    use_default_queue: bool = True,
) -> YearnV3VaultSnapshot:
    return YearnV3VaultSnapshot(
        vault=VaultSnapshot(
            address=vault_address,
            name="USD yVault",
            symbol="yvUSDC",
            decimals=6,
            asset=TokenMetadata(
                address=asset_address,
                name="USD Coin",
                symbol="USDC",
                decimals=6,
            ),
            block=BlockContext(
                number=block_number,
                hash=BLOCK_HASH,
                timestamp=BLOCK_TIMESTAMP,
            ),
            total_assets=total_assets,
            total_supply=total_supply,
        ),
        api_version="3.0.4",
        total_idle=total_idle,
        total_debt=total_debt,
        default_queue=default_queue,
        use_default_queue=use_default_queue,
    )


def _make_strategy_snapshot(
    address: str,
    *,
    name: str | None = None,
    vault_address: str = VAULT_ADDRESS,
    block_number: int = BLOCK_NUMBER,
    asset_address: str = USDC_ADDRESS,
    total_assets: int = 1_000,
    total_supply: int = 1_000,
    activation: int = 1_700_000_000,
    last_report: int = 1_700_010_000,
    current_debt: int = 500,
    max_debt: int = 1_000,
    shares: int = 500,
    assets_value: int | None = None,
    max_withdraw: int | None = None,
    max_redeem: int | None = None,
    position_vault_address: str | None = None,
    position_owner: str | None = None,
    position_block_number: int | None = None,
) -> YearnV3StrategySnapshot:
    resolved_assets_value = current_debt if assets_value is None else assets_value
    resolved_max_withdraw = (
        resolved_assets_value if max_withdraw is None else max_withdraw
    )
    resolved_max_redeem = shares if max_redeem is None else max_redeem
    return YearnV3StrategySnapshot(
        address=address,
        vault_address=vault_address,
        block_number=block_number,
        name=name or f"Strategy {address[-4:]}",
        symbol="STRAT",
        decimals=6,
        asset_address=asset_address,
        total_assets=total_assets,
        total_supply=total_supply,
        params=YearnV3StrategyParams(
            activation=activation,
            last_report=last_report,
            current_debt=current_debt,
            max_debt=max_debt,
        ),
        position=ERC4626PositionSnapshot(
            vault_address=position_vault_address or address,
            owner=position_owner or vault_address,
            block_number=(
                block_number if position_block_number is None else position_block_number
            ),
            shares=shares,
            assets_value=resolved_assets_value,
            max_withdraw=resolved_max_withdraw,
            max_redeem=resolved_max_redeem,
        ),
    )


def _make_discovery(
    *,
    vault_address: str = VAULT_ADDRESS,
    block_number: int = BLOCK_NUMBER,
    from_block: int = 24_271_831,
    default_queue: tuple[str, ...] = (STRATEGY_1, STRATEGY_2),
    active_strategies: tuple[str, ...] = (STRATEGY_1, STRATEGY_2, STRATEGY_3),
    revoked_strategies: tuple[str, ...] = (),
    off_queue_active_strategies: tuple[str, ...] = (STRATEGY_3,),
    inactive_queue_strategies: tuple[str, ...] = (),
) -> YearnV3StrategyDiscovery:
    return YearnV3StrategyDiscovery(
        vault_address=vault_address,
        block_number=block_number,
        from_block=from_block,
        default_queue=default_queue,
        active_strategies=active_strategies,
        revoked_strategies=revoked_strategies,
        off_queue_active_strategies=off_queue_active_strategies,
        inactive_queue_strategies=inactive_queue_strategies,
    )


def test_analyze_yearn_v3_liquidity_reconciled_with_idle_queue_and_off_queue():
    vault = _make_vault_snapshot(
        total_assets=1_000,
        total_idle=200,
        total_debt=800,
        default_queue=(STRATEGY_1, STRATEGY_2),
    )
    discovery = _make_discovery()
    strat1 = _make_strategy_snapshot(
        STRATEGY_1,
        name="Aave V3 USDC",
        current_debt=500,
        max_debt=1_000,
        total_assets=1_020,
        total_supply=1_000,
        shares=500,
        assets_value=510,
        max_withdraw=550,
    )
    strat2 = _make_strategy_snapshot(
        STRATEGY_2,
        name="Idle Reserve",
        current_debt=0,
        max_debt=0,
        total_assets=0,
        total_supply=0,
        shares=0,
        assets_value=0,
        max_withdraw=0,
    )
    strat3 = _make_strategy_snapshot(
        STRATEGY_3,
        name="Pendle PT Off-Queue",
        current_debt=300,
        max_debt=300,
        total_assets=610,
        total_supply=600,
        shares=300,
        assets_value=305,
        max_withdraw=250,
    )

    # Pass strategies out of queue order to verify deterministic queue-first ordering.
    report = analyze_yearn_v3_liquidity(
        vault,
        [strat3, strat2, strat1],
        discovery=discovery,
    )

    assert report.vault is vault
    assert report.discovery is discovery
    assert [item.strategy.address for item in report.queue_strategies] == [
        STRATEGY_1,
        STRATEGY_2,
    ]
    assert [item.strategy.address for item in report.off_queue_strategies] == [
        STRATEGY_3
    ]
    assert [item.strategy.address for item in report.strategies] == [
        STRATEGY_1,
        STRATEGY_2,
        STRATEGY_3,
    ]

    liq1, liq2, liq3 = report.strategies
    assert liq1.in_default_queue is True
    assert liq1.queue_index == 0
    assert liq1.estimated_withdrawable == 500
    assert liq1.locked_debt == 0
    assert liq1.unrealized_pnl == 10
    assert liq1.withdrawable_debt_ratio_bps == 10_000
    assert liq1.debt_limit_utilization_bps == 5_000
    assert liq1.vault_share_of_strategy_bps == 5_000

    assert liq2.in_default_queue is True
    assert liq2.queue_index == 1
    assert liq2.estimated_withdrawable == 0
    assert liq2.locked_debt == 0
    assert liq2.unrealized_pnl == 0
    assert liq2.withdrawable_debt_ratio_bps is None
    assert liq2.debt_limit_utilization_bps is None
    assert liq2.vault_share_of_strategy_bps is None

    assert liq3.in_default_queue is False
    assert liq3.queue_index is None
    assert liq3.estimated_withdrawable == 250
    assert liq3.locked_debt == 50
    assert liq3.unrealized_pnl == 5
    assert liq3.withdrawable_debt_ratio_bps == 8_333
    assert liq3.debt_limit_utilization_bps == 10_000
    assert liq3.vault_share_of_strategy_bps == 5_000

    assert report.total_assets == 1_000
    assert report.total_idle == 200
    assert report.total_debt == 800
    assert report.discovered_debt == 800
    assert report.unaccounted_debt == 0
    assert report.is_debt_reconciled is True
    assert report.vault_accounting_gap == 0
    assert report.queue_debt == 500
    assert report.queue_estimated_withdrawable == 500
    assert report.queue_locked_debt == 0
    assert report.off_queue_debt == 300
    assert report.off_queue_estimated_withdrawable == 250
    assert report.off_queue_locked_debt == 50
    assert report.default_path_estimated_liquidity == 700
    assert report.total_estimated_withdrawable == 950
    assert report.total_locked_debt == 50
    assert report.total_unrealized_pnl == 15
    assert report.idle_ratio_bps == 2_000
    assert report.default_path_coverage_bps == 7_000
    assert report.total_coverage_bps == 9_500
    assert report.off_queue_debt_ratio_bps == 3_750
    assert report.duplicate_queue_strategies == ()
    assert report.missing_queue_strategies == ()
    assert report.asset_mismatch_strategies == ()
    assert report.inactive_strategies_with_debt == ()
    assert report.risk_flags == (
        LiquidityRiskFlag.OFF_QUEUE_DEBT,
        LiquidityRiskFlag.LOCKED_STRATEGY_DEBT,
    )


def test_analyze_yearn_v3_liquidity_empty_vault_has_none_bps_and_no_zero_idle_flag():
    vault = _make_vault_snapshot(
        total_assets=0,
        total_supply=0,
        total_idle=0,
        total_debt=0,
        default_queue=(),
    )

    report = analyze_yearn_v3_liquidity(vault, ())

    assert report.strategies == ()
    assert report.is_debt_reconciled is True
    assert report.vault_accounting_gap == 0
    assert report.idle_ratio_bps is None
    assert report.default_path_coverage_bps is None
    assert report.total_coverage_bps is None
    assert report.off_queue_debt_ratio_bps is None
    assert report.risk_flags == ()


def test_analyze_yearn_v3_liquidity_flags_per_strategy_unrealized_loss_despite_net_profit():
    vault = _make_vault_snapshot(
        total_assets=1_000,
        total_idle=200,
        total_debt=800,
        default_queue=(STRATEGY_1, STRATEGY_2),
    )
    strat1 = _make_strategy_snapshot(
        STRATEGY_1, current_debt=500, assets_value=1_000, max_withdraw=500
    )
    strat2 = _make_strategy_snapshot(
        STRATEGY_2, current_debt=300, assets_value=290, max_withdraw=290
    )

    report = analyze_yearn_v3_liquidity(vault, [strat1, strat2])

    assert report.total_unrealized_pnl == 490
    assert LiquidityRiskFlag.UNREALIZED_LOSS in report.risk_flags
    assert LiquidityRiskFlag.LOCKED_STRATEGY_DEBT in report.risk_flags


def test_analyze_yearn_v3_liquidity_vault_share_bps_survives_total_strategy_loss():
    vault = _make_vault_snapshot(
        total_assets=500,
        total_idle=0,
        total_debt=500,
        default_queue=(STRATEGY_1,),
    )
    strat1 = _make_strategy_snapshot(
        STRATEGY_1,
        current_debt=500,
        total_assets=0,
        total_supply=1_000,
        shares=1_000,
        assets_value=0,
        max_withdraw=0,
    )

    report = analyze_yearn_v3_liquidity(vault, [strat1])

    liq = report.strategies[0]
    assert liq.vault_share_of_strategy_bps == 10_000
    assert liq.estimated_withdrawable == 0
    assert liq.locked_debt == 500
    assert liq.unrealized_pnl == -500
    assert liq.withdrawable_debt_ratio_bps == 0
    assert LiquidityRiskFlag.LOCKED_STRATEGY_DEBT in report.risk_flags
    assert LiquidityRiskFlag.UNREALIZED_LOSS in report.risk_flags


def test_analyze_yearn_v3_liquidity_detects_all_ten_risk_flags_without_double_counting_queue():
    vault = _make_vault_snapshot(
        total_assets=1_050,
        total_idle=0,
        total_debt=1_000,
        default_queue=(STRATEGY_1, STRATEGY_2, STRATEGY_1, STRATEGY_3),
    )
    strat1 = _make_strategy_snapshot(
        STRATEGY_1,
        asset_address=DAI_ADDRESS,
        current_debt=400,
        assets_value=390,
        max_withdraw=300,
    )
    strat2 = _make_strategy_snapshot(
        STRATEGY_2,
        activation=0,
        current_debt=200,
        assets_value=200,
        max_withdraw=200,
    )
    strat4 = _make_strategy_snapshot(
        STRATEGY_4,
        current_debt=100,
        assets_value=100,
        max_withdraw=100,
    )

    report = analyze_yearn_v3_liquidity(vault, [strat1, strat2, strat4])

    assert [item.queue_index for item in report.queue_strategies] == [0, 1]
    assert report.queue_debt == 600
    assert report.queue_estimated_withdrawable == 500
    assert report.queue_locked_debt == 100
    assert report.off_queue_debt == 100
    assert report.discovered_debt == 700
    assert report.unaccounted_debt == 300
    assert report.is_debt_reconciled is False
    assert report.vault_accounting_gap == 50
    assert report.duplicate_queue_strategies == (STRATEGY_1,)
    assert report.missing_queue_strategies == (STRATEGY_3,)
    assert report.asset_mismatch_strategies == (STRATEGY_1,)
    assert report.inactive_strategies_with_debt == (STRATEGY_2,)
    assert report.risk_flags == tuple(LiquidityRiskFlag)


def test_analyze_yearn_v3_liquidity_negative_unaccounted_debt_sets_flag():
    vault = _make_vault_snapshot(
        total_assets=100,
        total_idle=0,
        total_debt=100,
        default_queue=(STRATEGY_1,),
    )
    strat1 = _make_strategy_snapshot(STRATEGY_1, current_debt=150)

    report = analyze_yearn_v3_liquidity(vault, [strat1])

    assert report.unaccounted_debt == -50
    assert report.is_debt_reconciled is False
    assert LiquidityRiskFlag.UNACCOUNTED_DEBT in report.risk_flags


def test_analyze_yearn_v3_liquidity_deduplicates_identical_strategy_snapshots():
    vault = _make_vault_snapshot(
        total_assets=500,
        total_idle=0,
        total_debt=500,
        default_queue=(STRATEGY_1,),
    )
    strat1 = _make_strategy_snapshot(STRATEGY_1, current_debt=500, max_withdraw=500)

    report = analyze_yearn_v3_liquidity(vault, [strat1, strat1])

    assert len(report.strategies) == 1
    assert report.discovered_debt == 500
    assert report.is_debt_reconciled is True


def test_analyze_yearn_v3_liquidity_rejects_conflicting_duplicate_strategy_snapshots():
    vault = _make_vault_snapshot(
        total_assets=500,
        total_idle=0,
        total_debt=500,
        default_queue=(STRATEGY_1,),
    )
    strat1_a = _make_strategy_snapshot(STRATEGY_1, current_debt=500)
    strat1_b = _make_strategy_snapshot(STRATEGY_1, current_debt=450)

    with pytest.raises(ValidationError, match="Conflicting strategy snapshots"):
        analyze_yearn_v3_liquidity(vault, [strat1_a, strat1_b])


def test_analyze_yearn_v3_liquidity_rejects_string_or_bytes_strategies():
    vault = _make_vault_snapshot()

    with pytest.raises(ValidationError, match="not a string or bytes"):
        analyze_yearn_v3_liquidity(vault, STRATEGY_1)  # type: ignore[arg-type]

    with pytest.raises(ValidationError, match="not a string or bytes"):
        analyze_yearn_v3_liquidity(vault, b"strategies")  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "strategy_kwargs, discovery_kwargs, match",
    [
        ({"vault_address": OTHER_VAULT}, None, "belongs to vault"),
        ({"block_number": BLOCK_NUMBER + 1}, None, "snapshot is at block"),
        ({"position_vault_address": STRATEGY_2}, None, "position references vault"),
        ({"position_owner": OTHER_VAULT}, None, "position owner"),
        ({"position_block_number": BLOCK_NUMBER - 1}, None, "position is at block"),
        ({"current_debt": -1}, None, "current_debt must be a non-negative integer"),
        ({}, {"vault_address": OTHER_VAULT}, "Discovery vault"),
        ({}, {"block_number": BLOCK_NUMBER + 1}, "Discovery block"),
        (
            {},
            {"from_block": BLOCK_NUMBER + 1, "block_number": BLOCK_NUMBER},
            "Discovery from_block",
        ),
        ({}, {"default_queue": (STRATEGY_2, STRATEGY_1)}, "Discovery default_queue"),
    ],
    ids=[
        "strategy_vault_mismatch",
        "strategy_block_mismatch",
        "position_vault_mismatch",
        "position_owner_mismatch",
        "position_block_mismatch",
        "negative_current_debt",
        "discovery_vault_mismatch",
        "discovery_block_mismatch",
        "discovery_from_gt_block",
        "discovery_queue_mismatch",
    ],
)
def test_analyze_yearn_v3_liquidity_cross_validation_errors(
    strategy_kwargs, discovery_kwargs, match
):
    vault = _make_vault_snapshot(default_queue=(STRATEGY_1, STRATEGY_2))
    strat1 = _make_strategy_snapshot(STRATEGY_1, **strategy_kwargs)
    discovery = (
        _make_discovery(**discovery_kwargs) if discovery_kwargs is not None else None
    )

    with pytest.raises(ValidationError, match=match):
        analyze_yearn_v3_liquidity(vault, [strat1], discovery=discovery)


def test_analyze_yearn_v3_liquidity_rejects_non_bool_use_default_queue():
    vault = _make_vault_snapshot(use_default_queue=1)  # type: ignore[arg-type]

    with pytest.raises(ValidationError, match="use_default_queue must be a bool"):
        analyze_yearn_v3_liquidity(vault, ())


def test_waterfall_zero_request_returns_empty_covered_estimate():
    vault = _make_vault_snapshot(
        total_assets=500,
        total_idle=100,
        total_debt=400,
        default_queue=(STRATEGY_1,),
    )
    strat1 = _make_strategy_snapshot(STRATEGY_1, current_debt=400, max_withdraw=400)
    report = analyze_yearn_v3_liquidity(vault, [strat1])

    estimate = estimate_yearn_v3_withdrawal_waterfall(report, 0)

    assert estimate == WithdrawalWaterfallEstimate(
        requested_assets=0,
        from_idle=0,
        strategy_steps=(),
        total_estimated_fulfilled=0,
        estimated_shortfall=0,
        is_fully_covered=True,
    )


def test_waterfall_idle_only_coverage_touches_no_strategies():
    vault = _make_vault_snapshot(
        total_assets=1_000,
        total_idle=500,
        total_debt=500,
        default_queue=(STRATEGY_1,),
    )
    strat1 = _make_strategy_snapshot(STRATEGY_1, current_debt=500, max_withdraw=500)
    report = analyze_yearn_v3_liquidity(vault, [strat1])

    estimate = estimate_yearn_v3_withdrawal_waterfall(report, 300)

    assert estimate == WithdrawalWaterfallEstimate(
        requested_assets=300,
        from_idle=300,
        strategy_steps=(),
        total_estimated_fulfilled=300,
        estimated_shortfall=0,
        is_fully_covered=True,
    )


def test_waterfall_multi_step_skips_zero_liquidity_and_stops_when_covered():
    vault = _make_vault_snapshot(
        total_assets=1_300,
        total_idle=100,
        total_debt=1_200,
        default_queue=(STRATEGY_1, STRATEGY_2, STRATEGY_3, STRATEGY_4),
    )
    strat1 = _make_strategy_snapshot(
        STRATEGY_1, name="Empty Strat", current_debt=0, max_withdraw=0
    )
    strat2 = _make_strategy_snapshot(
        STRATEGY_2, name="Strat Two", current_debt=300, max_withdraw=300
    )
    strat3 = _make_strategy_snapshot(
        STRATEGY_3, name="Strat Three", current_debt=400, max_withdraw=400
    )
    strat4 = _make_strategy_snapshot(
        STRATEGY_4, name="Strat Four", current_debt=500, max_withdraw=500
    )
    report = analyze_yearn_v3_liquidity(vault, [strat1, strat2, strat3, strat4])

    estimate = estimate_yearn_v3_withdrawal_waterfall(report, 600)

    assert estimate == WithdrawalWaterfallEstimate(
        requested_assets=600,
        from_idle=100,
        strategy_steps=(
            WithdrawalSourceEstimate(
                address=STRATEGY_2,
                name="Strat Two",
                estimated_amount=300,
                remaining_after=200,
            ),
            WithdrawalSourceEstimate(
                address=STRATEGY_3,
                name="Strat Three",
                estimated_amount=200,
                remaining_after=0,
            ),
        ),
        total_estimated_fulfilled=600,
        estimated_shortfall=0,
        is_fully_covered=True,
    )


def test_waterfall_shortfall_matches_default_path_boundary():
    vault = _make_vault_snapshot(
        total_assets=1_000,
        total_idle=100,
        total_debt=900,
        default_queue=(STRATEGY_1,),
    )
    strat1 = _make_strategy_snapshot(STRATEGY_1, current_debt=600, max_withdraw=500)
    strat2 = _make_strategy_snapshot(STRATEGY_2, current_debt=300, max_withdraw=300)
    report = analyze_yearn_v3_liquidity(vault, [strat1, strat2])

    assert report.default_path_estimated_liquidity == 600

    exact = estimate_yearn_v3_withdrawal_waterfall(report, 600)
    assert exact.is_fully_covered is True
    assert exact.estimated_shortfall == 0

    over = estimate_yearn_v3_withdrawal_waterfall(report, 601)
    assert over.is_fully_covered is False
    assert over.total_estimated_fulfilled == 600
    assert over.estimated_shortfall == 1


def test_waterfall_partial_report_skips_missing_queue_strategies_without_key_error():
    vault = _make_vault_snapshot(
        total_assets=900,
        total_idle=100,
        total_debt=800,
        default_queue=(STRATEGY_1, STRATEGY_2, STRATEGY_3),
    )
    strat1 = _make_strategy_snapshot(
        STRATEGY_1, name="Queue First", current_debt=200, max_withdraw=200
    )
    strat3 = _make_strategy_snapshot(
        STRATEGY_3, name="Queue Third", current_debt=300, max_withdraw=300
    )
    report = analyze_yearn_v3_liquidity(vault, [strat1, strat3])

    assert report.missing_queue_strategies == (STRATEGY_2,)

    estimate = estimate_yearn_v3_withdrawal_waterfall(report, 700)

    assert estimate.from_idle == 100
    assert [step.address for step in estimate.strategy_steps] == [
        STRATEGY_1,
        STRATEGY_3,
    ]
    assert estimate.total_estimated_fulfilled == 600
    assert estimate.estimated_shortfall == 100
    assert estimate.is_fully_covered is False


def test_waterfall_duplicate_default_queue_entry_is_not_double_drawn():
    vault = _make_vault_snapshot(
        total_assets=300,
        total_idle=0,
        total_debt=300,
        default_queue=(STRATEGY_1, STRATEGY_1),
    )
    strat1 = _make_strategy_snapshot(STRATEGY_1, current_debt=300, max_withdraw=300)
    report = analyze_yearn_v3_liquidity(vault, [strat1])

    estimate = estimate_yearn_v3_withdrawal_waterfall(report, 500)

    assert len(estimate.strategy_steps) == 1
    assert estimate.total_estimated_fulfilled == 300
    assert estimate.estimated_shortfall == 200
    assert estimate.is_fully_covered is False


@pytest.mark.parametrize(
    "requested_assets, custom_queue",
    [
        (100, [STRATEGY_1]),
        (0, [STRATEGY_1]),
        (0, ()),
    ],
    ids=["non_zero_queue", "zero_amount_non_empty_queue", "zero_amount_empty_queue"],
)
def test_waterfall_rejects_custom_queue_when_use_default_queue_is_true(
    requested_assets, custom_queue
):
    vault = _make_vault_snapshot(
        total_assets=500,
        total_idle=100,
        total_debt=400,
        default_queue=(STRATEGY_1,),
        use_default_queue=True,
    )
    strat1 = _make_strategy_snapshot(STRATEGY_1, current_debt=400, max_withdraw=400)
    report = analyze_yearn_v3_liquidity(vault, [strat1])

    with pytest.raises(ValidationError, match="use_default_queue is True"):
        estimate_yearn_v3_withdrawal_waterfall(
            report,
            requested_assets,
            strategy_queue=custom_queue,
        )


def test_waterfall_custom_queue_when_use_default_queue_is_false():
    vault = _make_vault_snapshot(
        total_assets=900,
        total_idle=100,
        total_debt=800,
        default_queue=(STRATEGY_1,),
        use_default_queue=False,
    )
    strat1 = _make_strategy_snapshot(
        STRATEGY_1, name="Queue Strat", current_debt=300, max_withdraw=300
    )
    strat2 = _make_strategy_snapshot(
        STRATEGY_2, name="Off-Queue Strat", current_debt=500, max_withdraw=500
    )
    report = analyze_yearn_v3_liquidity(vault, [strat1, strat2])

    # Custom order putting off-queue first, with duplicate lowercase entry deduplicated.
    custom = estimate_yearn_v3_withdrawal_waterfall(
        report,
        750,
        strategy_queue=[STRATEGY_2.lower(), STRATEGY_2, STRATEGY_1],
    )
    assert custom.from_idle == 100
    assert custom.strategy_steps == (
        WithdrawalSourceEstimate(
            address=STRATEGY_2,
            name="Off-Queue Strat",
            estimated_amount=500,
            remaining_after=150,
        ),
        WithdrawalSourceEstimate(
            address=STRATEGY_1,
            name="Queue Strat",
            estimated_amount=150,
            remaining_after=0,
        ),
    )
    assert custom.is_fully_covered is True

    # Explicit empty custom queue withdraws from idle only.
    idle_only = estimate_yearn_v3_withdrawal_waterfall(report, 250, strategy_queue=())
    assert idle_only == WithdrawalWaterfallEstimate(
        requested_assets=250,
        from_idle=100,
        strategy_steps=(),
        total_estimated_fulfilled=100,
        estimated_shortfall=150,
        is_fully_covered=False,
    )


@pytest.mark.parametrize(
    "requested_assets, strategy_queue, match",
    [
        (-1, None, "requested_assets must be a non-negative integer"),
        (True, None, "requested_assets must be a non-negative integer"),
        (False, None, "requested_assets must be a non-negative integer"),
        (1.5, None, "requested_assets must be a non-negative integer"),
        ("100", None, "requested_assets must be a non-negative integer"),
        (0, STRATEGY_1, "not a string or bytes"),
        (100, b"0x0000000000000000000000000000000000000001", "not a string or bytes"),
        (0, ["not-an-address"], "Invalid Ethereum address"),
        (0, [STRATEGY_3], "not present in liquidity report"),
    ],
    ids=[
        "negative_requested",
        "bool_true_requested",
        "bool_false_requested",
        "float_requested",
        "str_requested",
        "str_strategy_queue_zero_amount",
        "bytes_strategy_queue",
        "invalid_address_zero_amount",
        "unknown_strategy_zero_amount",
    ],
)
def test_waterfall_rejects_invalid_inputs_fail_fast(
    requested_assets, strategy_queue, match
):
    vault = _make_vault_snapshot(
        total_assets=500,
        total_idle=100,
        total_debt=400,
        default_queue=(STRATEGY_1,),
        use_default_queue=False,
    )
    strat1 = _make_strategy_snapshot(STRATEGY_1, current_debt=400, max_withdraw=400)
    report = analyze_yearn_v3_liquidity(vault, [strat1])

    with pytest.raises(ValidationError, match=match):
        estimate_yearn_v3_withdrawal_waterfall(
            report,
            requested_assets,
            strategy_queue=strategy_queue,
        )
