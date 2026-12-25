"""Deterministic liquidity analysis and withdrawal waterfall estimation for Yearn V3 vaults."""

from collections import Counter
from collections.abc import Sequence

from exitdrill.exceptions import ValidationError
from exitdrill.models import (
    WithdrawalSourceEstimate,
    WithdrawalWaterfallEstimate,
    to_bps,
)
from exitdrill.protocols.yearn_v3.models import (
    LiquidityRiskFlag,
    YearnV3LiquidityReport,
    YearnV3StrategyDiscovery,
    YearnV3StrategyLiquidity,
    YearnV3StrategySnapshot,
    YearnV3VaultSnapshot,
)
from exitdrill.validation import (
    validate_address,
    validate_block_number,
    validate_non_negative_int,
)


def _validate_strategy_snapshot(
    snapshot: YearnV3StrategySnapshot,
    *,
    vault_address: str,
    block_number: int,
) -> tuple[str, str]:
    """Validate snapshot integrity and cross-consistency with the parent vault and block."""
    strategy_address = validate_address(snapshot.address)
    snapshot_vault = validate_address(snapshot.vault_address)
    if snapshot_vault != vault_address:
        raise ValidationError(
            f"Strategy {strategy_address} belongs to vault {snapshot_vault}, "
            f"expected {vault_address}."
        )

    validate_block_number(snapshot.block_number)
    if snapshot.block_number != block_number:
        raise ValidationError(
            f"Strategy {strategy_address} snapshot is at block {snapshot.block_number}, "
            f"expected {block_number}."
        )

    strategy_asset = validate_address(snapshot.asset_address)

    position_vault = validate_address(snapshot.position.vault_address)
    if position_vault != strategy_address:
        raise ValidationError(
            f"Strategy {strategy_address} position references vault {position_vault}."
        )

    position_owner = validate_address(snapshot.position.owner)
    if position_owner != vault_address:
        raise ValidationError(
            f"Strategy {strategy_address} position owner is {position_owner}, "
            f"expected {vault_address}."
        )

    validate_block_number(snapshot.position.block_number)
    if snapshot.position.block_number != block_number:
        raise ValidationError(
            f"Strategy {strategy_address} position is at block "
            f"{snapshot.position.block_number}, expected {block_number}."
        )

    validate_non_negative_int(snapshot.total_assets, field_name="strategy.total_assets")
    validate_non_negative_int(snapshot.total_supply, field_name="strategy.total_supply")
    validate_non_negative_int(snapshot.params.activation, field_name="activation")
    validate_non_negative_int(snapshot.params.last_report, field_name="last_report")
    validate_non_negative_int(snapshot.params.current_debt, field_name="current_debt")
    validate_non_negative_int(snapshot.params.max_debt, field_name="max_debt")
    validate_non_negative_int(snapshot.position.shares, field_name="position.shares")
    validate_non_negative_int(
        snapshot.position.assets_value, field_name="position.assets_value"
    )
    validate_non_negative_int(
        snapshot.position.max_withdraw, field_name="position.max_withdraw"
    )
    validate_non_negative_int(
        snapshot.position.max_redeem, field_name="position.max_redeem"
    )

    return strategy_address, strategy_asset


def _build_strategy_liquidity(
    snapshot: YearnV3StrategySnapshot,
    *,
    queue_index: int | None,
) -> YearnV3StrategyLiquidity:
    current_debt = snapshot.params.current_debt
    estimated_withdrawable = min(current_debt, snapshot.position.max_withdraw)
    locked_debt = current_debt - estimated_withdrawable
    unrealized_pnl = snapshot.position.assets_value - current_debt

    return YearnV3StrategyLiquidity(
        strategy=snapshot,
        in_default_queue=queue_index is not None,
        queue_index=queue_index,
        estimated_withdrawable=estimated_withdrawable,
        locked_debt=locked_debt,
        unrealized_pnl=unrealized_pnl,
        withdrawable_debt_ratio_bps=to_bps(estimated_withdrawable, current_debt),
        debt_limit_utilization_bps=to_bps(current_debt, snapshot.params.max_debt),
        vault_share_of_strategy_bps=to_bps(
            snapshot.position.shares, snapshot.total_supply
        ),
    )


def analyze_yearn_v3_liquidity(
    vault_snapshot: YearnV3VaultSnapshot,
    strategies: Sequence[YearnV3StrategySnapshot],
    *,
    discovery: YearnV3StrategyDiscovery | None = None,
) -> YearnV3LiquidityReport:
    """Analyze Yearn V3 vault liquidity, debt reconciliation, and risk flags from snapshots.

    This function is purely analytical and performs no RPC calls. All strategy snapshots
    and optional discovery metadata must match the parent vault address and pinned block
    number. Duplicate identical strategy snapshots in ``strategies`` are deduplicated
    without double-counting, while conflicting snapshots for the same strategy address
    raise ``ValidationError``.
    """
    if isinstance(strategies, (str, bytes)):
        raise ValidationError(
            "strategies must be a sequence of YearnV3StrategySnapshot, not a string or bytes."
        )

    vault_address = validate_address(vault_snapshot.vault.address)
    vault_asset_address = validate_address(vault_snapshot.vault.asset.address)
    block_number = vault_snapshot.vault.block.number
    validate_block_number(block_number)

    total_assets = validate_non_negative_int(
        vault_snapshot.vault.total_assets, field_name="total_assets"
    )
    total_idle = validate_non_negative_int(
        vault_snapshot.total_idle, field_name="total_idle"
    )
    total_debt = validate_non_negative_int(
        vault_snapshot.total_debt, field_name="total_debt"
    )
    if not isinstance(vault_snapshot.use_default_queue, bool):
        raise ValidationError(
            f"use_default_queue must be a bool, got {vault_snapshot.use_default_queue!r}."
        )

    normalized_queue = tuple(
        validate_address(address) for address in vault_snapshot.default_queue
    )

    if discovery is not None:
        discovery_vault = validate_address(discovery.vault_address)
        if discovery_vault != vault_address:
            raise ValidationError(
                f"Discovery vault {discovery_vault} does not match vault {vault_address}."
            )
        validate_block_number(discovery.block_number)
        validate_block_number(discovery.from_block)
        if discovery.from_block > discovery.block_number:
            raise ValidationError(
                f"Discovery from_block ({discovery.from_block}) exceeds "
                f"block_number ({discovery.block_number})."
            )
        if discovery.block_number != block_number:
            raise ValidationError(
                f"Discovery block {discovery.block_number} does not match "
                f"vault block {block_number}."
            )
        discovery_queue = tuple(
            validate_address(address) for address in discovery.default_queue
        )
        if discovery_queue != normalized_queue:
            raise ValidationError(
                "Discovery default_queue does not match vault_snapshot.default_queue."
            )

    snapshots_by_address: dict[str, YearnV3StrategySnapshot] = {}
    asset_by_address: dict[str, str] = {}
    for snapshot in strategies:
        strategy_address, strategy_asset = _validate_strategy_snapshot(
            snapshot,
            vault_address=vault_address,
            block_number=block_number,
        )
        existing = snapshots_by_address.get(strategy_address)
        if existing is not None:
            if existing != snapshot:
                raise ValidationError(
                    f"Conflicting strategy snapshots provided for {strategy_address}."
                )
            continue
        snapshots_by_address[strategy_address] = snapshot
        asset_by_address[strategy_address] = strategy_asset

    first_queue_index: dict[str, int] = {}
    for idx, address in enumerate(normalized_queue):
        first_queue_index.setdefault(address, idx)

    queue_counts = Counter(normalized_queue)
    unique_queue_addresses = tuple(first_queue_index.keys())
    duplicate_queue_strategies = tuple(
        address for address in unique_queue_addresses if queue_counts[address] > 1
    )
    missing_queue_strategies = tuple(
        address
        for address in unique_queue_addresses
        if address not in snapshots_by_address
    )

    queue_strategies = tuple(
        _build_strategy_liquidity(
            snapshots_by_address[address],
            queue_index=first_queue_index[address],
        )
        for address in unique_queue_addresses
        if address in snapshots_by_address
    )
    off_queue_strategies = tuple(
        _build_strategy_liquidity(snapshot, queue_index=None)
        for address, snapshot in snapshots_by_address.items()
        if address not in first_queue_index
    )
    all_strategies = (*queue_strategies, *off_queue_strategies)

    queue_debt = sum(item.strategy.params.current_debt for item in queue_strategies)
    queue_estimated_withdrawable = sum(
        item.estimated_withdrawable for item in queue_strategies
    )
    queue_locked_debt = sum(item.locked_debt for item in queue_strategies)

    off_queue_debt = sum(
        item.strategy.params.current_debt for item in off_queue_strategies
    )
    off_queue_estimated_withdrawable = sum(
        item.estimated_withdrawable for item in off_queue_strategies
    )
    off_queue_locked_debt = sum(item.locked_debt for item in off_queue_strategies)

    discovered_debt = queue_debt + off_queue_debt
    unaccounted_debt = total_debt - discovered_debt
    vault_accounting_gap = total_assets - (total_idle + total_debt)

    default_path_estimated_liquidity = total_idle + queue_estimated_withdrawable
    total_estimated_withdrawable = (
        default_path_estimated_liquidity + off_queue_estimated_withdrawable
    )
    total_locked_debt = queue_locked_debt + off_queue_locked_debt
    total_unrealized_pnl = sum(item.unrealized_pnl for item in all_strategies)

    asset_mismatch_strategies = tuple(
        address
        for item in all_strategies
        if asset_by_address[address := validate_address(item.strategy.address)]
        != vault_asset_address
    )
    inactive_strategies_with_debt = tuple(
        validate_address(item.strategy.address)
        for item in all_strategies
        if not item.strategy.params.is_active and item.strategy.params.current_debt > 0
    )

    risk_flags: list[LiquidityRiskFlag] = []
    if total_assets > 0 and total_idle == 0:
        risk_flags.append(LiquidityRiskFlag.ZERO_IDLE)
    if off_queue_debt > 0:
        risk_flags.append(LiquidityRiskFlag.OFF_QUEUE_DEBT)
    if total_locked_debt > 0:
        risk_flags.append(LiquidityRiskFlag.LOCKED_STRATEGY_DEBT)
    if any(item.unrealized_pnl < 0 for item in all_strategies):
        risk_flags.append(LiquidityRiskFlag.UNREALIZED_LOSS)
    if unaccounted_debt != 0:
        risk_flags.append(LiquidityRiskFlag.UNACCOUNTED_DEBT)
    if vault_accounting_gap != 0:
        risk_flags.append(LiquidityRiskFlag.VAULT_ACCOUNTING_GAP)
    if duplicate_queue_strategies:
        risk_flags.append(LiquidityRiskFlag.DUPLICATE_QUEUE_ENTRY)
    if missing_queue_strategies:
        risk_flags.append(LiquidityRiskFlag.MISSING_QUEUE_STRATEGY)
    if asset_mismatch_strategies:
        risk_flags.append(LiquidityRiskFlag.ASSET_MISMATCH)
    if inactive_strategies_with_debt:
        risk_flags.append(LiquidityRiskFlag.INACTIVE_STRATEGY_WITH_DEBT)

    return YearnV3LiquidityReport(
        vault=vault_snapshot,
        discovery=discovery,
        strategies=all_strategies,
        queue_strategies=queue_strategies,
        off_queue_strategies=off_queue_strategies,
        total_assets=total_assets,
        total_idle=total_idle,
        total_debt=total_debt,
        discovered_debt=discovered_debt,
        unaccounted_debt=unaccounted_debt,
        vault_accounting_gap=vault_accounting_gap,
        queue_debt=queue_debt,
        queue_estimated_withdrawable=queue_estimated_withdrawable,
        queue_locked_debt=queue_locked_debt,
        off_queue_debt=off_queue_debt,
        off_queue_estimated_withdrawable=off_queue_estimated_withdrawable,
        off_queue_locked_debt=off_queue_locked_debt,
        default_path_estimated_liquidity=default_path_estimated_liquidity,
        total_estimated_withdrawable=total_estimated_withdrawable,
        total_locked_debt=total_locked_debt,
        total_unrealized_pnl=total_unrealized_pnl,
        idle_ratio_bps=to_bps(total_idle, total_assets),
        default_path_coverage_bps=to_bps(
            default_path_estimated_liquidity, total_assets
        ),
        total_coverage_bps=to_bps(total_estimated_withdrawable, total_assets),
        off_queue_debt_ratio_bps=to_bps(off_queue_debt, total_debt),
        duplicate_queue_strategies=duplicate_queue_strategies,
        missing_queue_strategies=missing_queue_strategies,
        asset_mismatch_strategies=asset_mismatch_strategies,
        inactive_strategies_with_debt=inactive_strategies_with_debt,
        risk_flags=tuple(risk_flags),
    )


def estimate_yearn_v3_withdrawal_waterfall(
    report: YearnV3LiquidityReport,
    requested_assets: int,
    *,
    strategy_queue: Sequence[str] | None = None,
) -> WithdrawalWaterfallEstimate:
    """Estimate a static Yearn V3 withdrawal waterfall from idle funds and strategy queue.

    Draws from ``report.total_idle`` first, then iterates through unique strategies in
    ``strategy_queue`` (or ``report.queue_strategies`` when ``strategy_queue`` is ``None``).
    Passing a custom ``strategy_queue`` when ``report.vault.use_default_queue`` is ``True``
    raises ``ValidationError`` to match ``VaultV3.vy`` queue enforcement. Passing an
    explicit empty ``strategy_queue=()`` when ``use_default_queue`` is ``False`` models
    an idle-only withdrawal with no strategy pulls.
    """
    validate_non_negative_int(requested_assets, field_name="requested_assets")
    total_idle = validate_non_negative_int(report.total_idle, field_name="total_idle")

    ordered_strategies: list[tuple[str, YearnV3StrategyLiquidity]] = []
    if strategy_queue is not None:
        if report.vault.use_default_queue:
            raise ValidationError(
                "Custom strategy_queue is not allowed when vault.use_default_queue is True."
            )
        if isinstance(strategy_queue, (str, bytes)):
            raise ValidationError(
                "strategy_queue must be a sequence of addresses, not a string or bytes."
            )

        strategy_by_address = {
            validate_address(item.strategy.address): item for item in report.strategies
        }
        seen_addresses: set[str] = set()
        for raw_address in strategy_queue:
            checksum_address = validate_address(raw_address)
            if checksum_address in seen_addresses:
                continue
            item = strategy_by_address.get(checksum_address)
            if item is None:
                raise ValidationError(
                    f"Strategy {checksum_address} in strategy_queue is not present "
                    "in liquidity report."
                )
            validate_non_negative_int(
                item.estimated_withdrawable, field_name="estimated_withdrawable"
            )
            seen_addresses.add(checksum_address)
            ordered_strategies.append((checksum_address, item))
    else:
        # Walk queue_strategies (already skips missing_queue_strategies without KeyError)
        # while defending against duplicates in manually constructed reports.
        seen_addresses = set()
        for item in report.queue_strategies:
            checksum_address = validate_address(item.strategy.address)
            if checksum_address in seen_addresses:
                continue
            validate_non_negative_int(
                item.estimated_withdrawable, field_name="estimated_withdrawable"
            )
            seen_addresses.add(checksum_address)
            ordered_strategies.append((checksum_address, item))

    if requested_assets == 0:
        return WithdrawalWaterfallEstimate(
            requested_assets=0,
            from_idle=0,
            strategy_steps=(),
            total_estimated_fulfilled=0,
            estimated_shortfall=0,
            is_fully_covered=True,
        )

    from_idle = min(requested_assets, total_idle)
    remaining = requested_assets - from_idle
    steps: list[WithdrawalSourceEstimate] = []

    for checksum_address, item in ordered_strategies:
        if remaining == 0:
            break
        available = item.estimated_withdrawable
        if available == 0:
            continue
        pull = min(remaining, available)
        remaining -= pull
        steps.append(
            WithdrawalSourceEstimate(
                address=checksum_address,
                name=item.strategy.name,
                estimated_amount=pull,
                remaining_after=remaining,
            )
        )

    total_estimated_fulfilled = requested_assets - remaining
    return WithdrawalWaterfallEstimate(
        requested_assets=requested_assets,
        from_idle=from_idle,
        strategy_steps=tuple(steps),
        total_estimated_fulfilled=total_estimated_fulfilled,
        estimated_shortfall=remaining,
        is_fully_covered=remaining == 0,
    )
