"""Read-only CLI report for Yearn V3 historical liquidity analysis and withdrawal waterfalls."""

import argparse
import asyncio
import os
import sys

from exitdrill.exceptions import ExitDrillError
from exitdrill.protocols.yearn_v3 import (
    YearnV3LiquidityReport,
    analyze_yearn_v3_liquidity,
    discover_yearn_v3_strategies,
    estimate_yearn_v3_withdrawal_waterfall,
    inspect_yearn_v3_strategies,
    inspect_yearn_v3_vault,
)
from exitdrill.rpc import create_rpc_client
from exitdrill.validation import validate_address, validate_block_number

DEFAULT_CHUNK_SIZE = 10_000
DEFAULT_MIN_CHUNK_SIZE = 1_000
DEFAULT_LOGS_CONCURRENCY = 2
DEFAULT_MAX_CONCURRENCY = 4
WATERFALL_PERCENTAGES = (10, 50, 100)


def _format_token_amount(
    amount: int,
    decimals: int,
    *,
    signed: bool = False,
    max_fraction_digits: int = 6,
) -> str:
    """Format a raw integer token amount without using floating-point arithmetic."""
    sign = "-" if amount < 0 else ("+" if signed and amount > 0 else "")
    abs_amount = abs(amount)
    if decimals == 0:
        return f"{sign}{abs_amount:,}"
    scale = 10**decimals
    whole, frac = divmod(abs_amount, scale)
    frac_str = f"{frac:0{decimals}d}"
    if decimals > max_fraction_digits:
        frac_str = frac_str[:max_fraction_digits]
    return f"{sign}{whole:,}.{frac_str}"


def _format_bps(bps: int | None) -> str:
    """Format integer basis points (10_000 = 100.00%) without floating-point arithmetic."""
    if bps is None:
        return "n/a"
    sign = "-" if bps < 0 else ""
    whole, frac = divmod(abs(bps), 100)
    return f"{sign}{whole}.{frac:02d}%"


def _short_address(address: str) -> str:
    return f"{address[:6]}..{address[-4:]}"


def _truncate(text: str, max_len: int) -> str:
    if len(text) <= max_len:
        return text
    return text[: max_len - 3] + "..."


def format_liquidity_report(report: YearnV3LiquidityReport) -> str:
    """Render a human-readable Yearn V3 liquidity and withdrawal waterfall report."""
    vault = report.vault
    core_vault = vault.vault
    asset = core_vault.asset
    decimals = asset.decimals
    symbol = asset.symbol

    def fmt(value: int, *, signed: bool = False) -> str:
        return f"{_format_token_amount(value, decimals, signed=signed)} {symbol}"

    mode = (
        f"full discovery (from block {report.discovery.from_block:,})"
        if report.discovery is not None
        else "default_queue only (fast mode)"
    )

    lines = [
        "=== ExitDrill Yearn V3 Liquidity Report ===",
        f"Vault:             {core_vault.name} ({core_vault.symbol}) | {core_vault.address}",
        f"Protocol:          Yearn V3 (apiVersion {vault.api_version}) | use_default_queue={vault.use_default_queue}",
        f"Underlying Asset:  {asset.name} ({symbol}, {decimals} decimals) | {asset.address}",
        f"Pinned Block:      {core_vault.block.number:,} | timestamp={core_vault.block.timestamp} | hash={core_vault.block.hash}",
        f"Inspection Mode:   {mode}",
        "",
        "--- Liquidity Tiers & Accounting ---",
        f"Total Assets:                  {fmt(report.total_assets):>28}",
        f"Tier 0 (Total Idle):           {fmt(report.total_idle):>28}  ({_format_bps(report.idle_ratio_bps)})",
        f"Total Vault Debt:              {fmt(report.total_debt):>28}",
        f"  Discovered Debt:             {fmt(report.discovered_debt):>28}",
        f"  Unaccounted Debt:            {fmt(report.unaccounted_debt, signed=True):>28}  (reconciled={'YES' if report.is_debt_reconciled else 'NO'})",
        f"  Vault Accounting Gap:        {fmt(report.vault_accounting_gap, signed=True):>28}",
        f"Tier 1 (Default Path Liq.):    {fmt(report.default_path_estimated_liquidity):>28}  ({_format_bps(report.default_path_coverage_bps)} of assets)",
        f"  Queue Debt / Locked:         {fmt(report.queue_debt):>28}  / {fmt(report.queue_locked_debt)}",
        f"Tier 2 (Off-Queue Debt):       {fmt(report.off_queue_debt):>28}  ({_format_bps(report.off_queue_debt_ratio_bps)} of debt)",
        f"  Off-Queue Withdr. / Locked:  {fmt(report.off_queue_estimated_withdrawable):>28}  / {fmt(report.off_queue_locked_debt)}",
        f"Total Est. Withdrawable:       {fmt(report.total_estimated_withdrawable):>28}  ({_format_bps(report.total_coverage_bps)} of assets)",
        f"Total Locked Debt:             {fmt(report.total_locked_debt):>28}",
        f"Total Unrealized PnL:          {fmt(report.total_unrealized_pnl, signed=True):>28}",
        "",
        f"--- Strategies ({len(report.strategies)} inspected: {len(report.queue_strategies)} queue, {len(report.off_queue_strategies)} off-queue) ---",
        (
            f"{'Slot':<6} {'Act':<3} {'Strategy':<36} "
            f"{'Debt':>18} {'Est.Withdr':>18} {'Locked':>16} {'Unreal.PnL':>16} "
            f"{'Wdr%':>7} {'Shr%':>7}"
        ),
        "-" * 135,
    ]

    for item in report.strategies:
        slot = f"Q[{item.queue_index}]" if item.in_default_queue else "OFF"
        active = "yes" if item.strategy.params.is_active else "no"
        label = (
            f"{_truncate(item.strategy.name, 22)} "
            f"({_short_address(item.strategy.address)})"
        )
        lines.append(
            f"{slot:<6} {active:<3} {label:<36} "
            f"{_format_token_amount(item.strategy.params.current_debt, decimals):>18} "
            f"{_format_token_amount(item.estimated_withdrawable, decimals):>18} "
            f"{_format_token_amount(item.locked_debt, decimals):>16} "
            f"{_format_token_amount(item.unrealized_pnl, decimals, signed=True):>16} "
            f"{_format_bps(item.withdrawable_debt_ratio_bps):>7} "
            f"{_format_bps(item.vault_share_of_strategy_bps):>7}"
        )

    lines.append("")
    lines.append("--- Risk Flags & Anomalies ---")
    if report.risk_flags:
        lines.append(
            "Risk Flags: " + ", ".join(flag.value for flag in report.risk_flags)
        )
    else:
        lines.append("Risk Flags: none")

    if report.discovery is not None:
        lines.append(
            f"Discovery:  {len(report.discovery.active_strategies)} active "
            f"({len(report.discovery.off_queue_active_strategies)} off-queue), "
            f"{len(report.discovery.revoked_strategies)} revoked, "
            f"{len(report.discovery.inactive_queue_strategies)} inactive in queue"
        )
    if report.duplicate_queue_strategies:
        lines.append(
            "Duplicate Queue Entries:      "
            + ", ".join(report.duplicate_queue_strategies)
        )
    if report.missing_queue_strategies:
        lines.append(
            "Missing Queue Strategies:     "
            + ", ".join(report.missing_queue_strategies)
        )
    if report.asset_mismatch_strategies:
        lines.append(
            "Asset Mismatch Strategies:    "
            + ", ".join(report.asset_mismatch_strategies)
        )
    if report.inactive_strategies_with_debt:
        lines.append(
            "Inactive Strategies w/ Debt:  "
            + ", ".join(report.inactive_strategies_with_debt)
        )

    lines.append("")
    lines.append("--- Static Withdrawal Waterfall (Default Path) ---")
    lines.append(
        f"{'Exit':>5}  {'Requested':>18}  {'From Idle':>16}  {'Fulfilled':>18}  "
        f"{'Shortfall':>18}  {'Status':<9}  Steps"
    )
    lines.append("-" * 120)

    for pct in WATERFALL_PERCENTAGES:
        requested = (report.total_assets * pct) // 100
        wf = estimate_yearn_v3_withdrawal_waterfall(report, requested)
        status = "COVERED" if wf.is_fully_covered else "SHORTFALL"
        steps_summary = (
            ", ".join(
                f"{_short_address(step.address)}:{_format_token_amount(step.estimated_amount, decimals)}"
                for step in wf.strategy_steps
            )
            or "-"
        )
        lines.append(
            f"{pct:>4}%  "
            f"{_format_token_amount(wf.requested_assets, decimals):>18}  "
            f"{_format_token_amount(wf.from_idle, decimals):>16}  "
            f"{_format_token_amount(wf.total_estimated_fulfilled, decimals):>18}  "
            f"{_format_token_amount(wf.estimated_shortfall, decimals):>18}  "
            f"{status:<9}  {steps_summary}"
        )

    return "\n".join(lines)


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Inspect a Yearn V3 vault at a pinned Ethereum block and print a "
            "deterministic liquidity and withdrawal waterfall report."
        )
    )
    parser.add_argument(
        "--vault",
        required=True,
        help="Target Yearn V3 vault address.",
    )
    parser.add_argument(
        "--block",
        type=int,
        required=True,
        help="Historical Ethereum Mainnet block number.",
    )
    parser.add_argument(
        "--discover",
        action="store_true",
        help=(
            "Run full StrategyChanged log discovery (uses ETH_LOGS_RPC_URL if set, "
            "otherwise ETH_RPC_URL) for 100%% debt reconciliation."
        ),
    )
    parser.add_argument(
        "--from-block",
        type=int,
        default=None,
        help="Optional starting block for --discover (skips deployment binary search).",
    )
    parser.add_argument(
        "--chunk-size",
        type=int,
        default=DEFAULT_CHUNK_SIZE,
        help=f"Block range chunk size for --discover (default: {DEFAULT_CHUNK_SIZE}).",
    )
    parser.add_argument(
        "--min-chunk-size",
        type=int,
        default=DEFAULT_MIN_CHUNK_SIZE,
        help=f"Minimum adaptive chunk size for --discover (default: {DEFAULT_MIN_CHUNK_SIZE}).",
    )
    parser.add_argument(
        "--logs-concurrency",
        type=int,
        default=DEFAULT_LOGS_CONCURRENCY,
        help=f"Max concurrent eth_getLogs calls for --discover (default: {DEFAULT_LOGS_CONCURRENCY}).",
    )
    parser.add_argument(
        "--max-concurrency",
        type=int,
        default=DEFAULT_MAX_CONCURRENCY,
        help=(
            f"Max concurrent strategy inspections; 0 for unbounded "
            f"(default: {DEFAULT_MAX_CONCURRENCY})."
        ),
    )
    args = parser.parse_args(argv)

    if args.block < 0:
        parser.error("--block must be a non-negative integer.")
    if args.from_block is not None and not args.discover:
        parser.error("--from-block requires --discover.")
    if args.from_block is not None and (
        args.from_block < 0 or args.from_block > args.block
    ):
        parser.error("--from-block must be between 0 and --block.")
    if args.chunk_size < 1:
        parser.error("--chunk-size must be at least 1.")
    if args.min_chunk_size < 1 or args.min_chunk_size > args.chunk_size:
        parser.error("--min-chunk-size must be between 1 and --chunk-size.")
    if args.logs_concurrency < 1:
        parser.error("--logs-concurrency must be at least 1.")
    if args.max_concurrency < 0:
        parser.error("--max-concurrency must be 0 (unbounded) or a positive integer.")

    return args


async def _async_main(args: argparse.Namespace) -> int:
    rpc_url = os.getenv("ETH_RPC_URL")
    if not rpc_url:
        print("Error: ETH_RPC_URL environment variable is required.", file=sys.stderr)
        return 1

    try:
        checksum_vault = validate_address(args.vault)
        validate_block_number(args.block)
    except (ExitDrillError, ConnectionError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    max_concurrency = None if args.max_concurrency == 0 else args.max_concurrency
    logs_rpc_url = os.getenv("ETH_LOGS_RPC_URL") if args.discover else None

    try:
        w3 = await create_rpc_client(rpc_url)
    except ConnectionError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    logs_w3 = None
    try:
        if args.discover and logs_rpc_url and logs_rpc_url != rpc_url:
            logs_w3 = await create_rpc_client(logs_rpc_url)

        vault_snapshot = await inspect_yearn_v3_vault(w3, checksum_vault, args.block)

        discovery = None
        if args.discover:
            discovery_client = logs_w3 or w3
            discovery = await discover_yearn_v3_strategies(
                discovery_client,
                checksum_vault,
                args.block,
                from_block=args.from_block,
                chunk_size=args.chunk_size,
                min_chunk_size=args.min_chunk_size,
                max_concurrency=args.logs_concurrency,
            )
            target_strategies = discovery.active_strategies
        else:
            target_strategies = tuple(dict.fromkeys(vault_snapshot.default_queue))

        strategy_snapshots = await inspect_yearn_v3_strategies(
            w3,
            checksum_vault,
            target_strategies,
            args.block,
            max_concurrency=max_concurrency,
        )
        report = analyze_yearn_v3_liquidity(
            vault_snapshot,
            strategy_snapshots,
            discovery=discovery,
        )
    except (ExitDrillError, ConnectionError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    finally:
        if logs_w3 is not None:
            await logs_w3.provider.disconnect()
        await w3.provider.disconnect()

    print(format_liquidity_report(report))
    return 0


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    return asyncio.run(_async_main(args))


if __name__ == "__main__":
    raise SystemExit(main())
