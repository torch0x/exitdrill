"""Benchmark 2-wave concurrent vault inspection vs sequential RPC execution."""

import argparse
import asyncio
import os
import statistics
import sys
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from web3 import AsyncWeb3

from exitdrill.abi.erc20 import ERC20_ABI
from exitdrill.abi.erc4626 import ERC4626_ABI
from exitdrill.inspector import call_contract_view, inspect_erc4626_vault
from exitdrill.models import TokenMetadata, VaultSnapshot
from exitdrill.protocols.yearn_v3 import (
    YEARN_V3_VAULT_ABI,
    YearnV3VaultSnapshot,
    inspect_yearn_v3_vault,
)
from exitdrill.rpc import create_rpc_client, get_block_context
from exitdrill.validation import validate_address, validate_block_number

DEFAULT_VAULT_ADDRESS = "0x696d02Db93291651ED510704c9b286841d506987"
DEFAULT_BLOCK_NUMBER = 26_177_300
DEFAULT_RUNS = 3


@dataclass(frozen=True, slots=True)
class BenchmarkResult:
    label: str
    rpc_calls: int
    sequential_ms: tuple[float, ...]
    concurrent_ms: tuple[float, ...]

    @property
    def sequential_median_ms(self) -> float:
        return statistics.median(self.sequential_ms)

    @property
    def concurrent_median_ms(self) -> float:
        return statistics.median(self.concurrent_ms)

    @property
    def speedup(self) -> float:
        return self.sequential_median_ms / self.concurrent_median_ms


async def _inspect_erc4626_sequential(
    w3: AsyncWeb3,
    vault_address: str,
    block_number: int,
) -> VaultSnapshot:
    """Sequential 10-call baseline matching inspect_erc4626_vault's exact RPC workload."""
    checksum_address = validate_address(vault_address)
    block = await get_block_context(w3, block_number)

    vault = w3.eth.contract(address=checksum_address, abi=ERC4626_ABI)
    name = await call_contract_view(vault, checksum_address, "name", block_number)
    symbol = await call_contract_view(vault, checksum_address, "symbol", block_number)
    decimals = await call_contract_view(
        vault, checksum_address, "decimals", block_number
    )
    asset_address = validate_address(
        await call_contract_view(vault, checksum_address, "asset", block_number)
    )
    total_assets = await call_contract_view(
        vault, checksum_address, "totalAssets", block_number
    )
    total_supply = await call_contract_view(
        vault, checksum_address, "totalSupply", block_number
    )

    token = w3.eth.contract(address=asset_address, abi=ERC20_ABI)
    token_name = await call_contract_view(token, asset_address, "name", block_number)
    token_symbol = await call_contract_view(
        token, asset_address, "symbol", block_number
    )
    token_decimals = await call_contract_view(
        token, asset_address, "decimals", block_number
    )

    return VaultSnapshot(
        address=checksum_address,
        name=name,
        symbol=symbol,
        decimals=decimals,
        asset=TokenMetadata(
            address=asset_address,
            name=token_name,
            symbol=token_symbol,
            decimals=token_decimals,
        ),
        block=block,
        total_assets=total_assets,
        total_supply=total_supply,
    )


async def _inspect_yearn_v3_sequential(
    w3: AsyncWeb3,
    vault_address: str,
    block_number: int,
) -> YearnV3VaultSnapshot:
    """Sequential 15-call baseline matching inspect_yearn_v3_vault's exact RPC workload."""
    checksum_address = validate_address(vault_address)
    vault_snapshot = await _inspect_erc4626_sequential(
        w3, checksum_address, block_number
    )

    vault = w3.eth.contract(address=checksum_address, abi=YEARN_V3_VAULT_ABI)
    api_version = await call_contract_view(
        vault, checksum_address, "apiVersion", block_number
    )
    total_idle = await call_contract_view(
        vault, checksum_address, "totalIdle", block_number
    )
    total_debt = await call_contract_view(
        vault, checksum_address, "totalDebt", block_number
    )
    raw_default_queue = await call_contract_view(
        vault, checksum_address, "get_default_queue", block_number
    )
    use_default_queue = await call_contract_view(
        vault, checksum_address, "use_default_queue", block_number
    )

    default_queue = tuple(validate_address(address) for address in raw_default_queue)

    return YearnV3VaultSnapshot(
        vault=vault_snapshot,
        api_version=api_version,
        total_idle=total_idle,
        total_debt=total_debt,
        default_queue=default_queue,
        use_default_queue=use_default_queue,
    )


async def _measure_ms[T](fn: Callable[[], Awaitable[T]]) -> tuple[float, T]:
    start = time.perf_counter()
    result = await fn()
    elapsed_ms = (time.perf_counter() - start) * 1_000.0
    return elapsed_ms, result


async def _run_benchmark[T](
    *,
    label: str,
    rpc_calls: int,
    sequential_fn: Callable[[], Awaitable[T]],
    concurrent_fn: Callable[[], Awaitable[T]],
    runs: int,
) -> BenchmarkResult:
    # Warm up HTTP connection pool / TLS handshake before starting timed runs.
    print(f"[{label}] warm-up...", flush=True)
    await concurrent_fn()

    sequential_samples: list[float] = []
    concurrent_samples: list[float] = []

    for run_index in range(runs):
        # Alternate execution order each run to avoid RPC-side cache bias.
        if run_index % 2 == 0:
            order = "seq->conc"
            seq_ms, seq_result = await _measure_ms(sequential_fn)
            conc_ms, conc_result = await _measure_ms(concurrent_fn)
        else:
            order = "conc->seq"
            conc_ms, conc_result = await _measure_ms(concurrent_fn)
            seq_ms, seq_result = await _measure_ms(sequential_fn)

        if conc_result != seq_result:
            raise AssertionError(
                f"{label}: concurrent and sequential snapshots differ on run {run_index + 1}."
            )

        sequential_samples.append(seq_ms)
        concurrent_samples.append(conc_ms)
        print(
            f"[{label}] run {run_index + 1}/{runs} ({order}): "
            f"seq={seq_ms:.1f} ms, conc={conc_ms:.1f} ms ({seq_ms / conc_ms:.2f}x)",
            flush=True,
        )

    return BenchmarkResult(
        label=label,
        rpc_calls=rpc_calls,
        sequential_ms=tuple(sequential_samples),
        concurrent_ms=tuple(concurrent_samples),
    )


def _format_summary(
    results: list[BenchmarkResult],
    *,
    vault_address: str,
    block_number: int,
    runs: int,
) -> str:
    lines = [
        f"ExitDrill Inspector Latency Benchmark (vault={vault_address}, block={block_number:,}, runs={runs})",
        "Methodology: 1 warm-up run + alternating sequential/concurrent order per run.",
        "",
        f"{'Inspector':<12} {'Calls':>5}  {'Seq median (min..max)':>26}  {'Conc median (min..max)':>26}  {'Speedup':>8}",
        "-" * 85,
    ]
    for result in results:
        seq_str = (
            f"{result.sequential_median_ms:7.1f} ms "
            f"({min(result.sequential_ms):.0f}..{max(result.sequential_ms):.0f})"
        )
        conc_str = (
            f"{result.concurrent_median_ms:7.1f} ms "
            f"({min(result.concurrent_ms):.0f}..{max(result.concurrent_ms):.0f})"
        )
        lines.append(
            f"{result.label:<12} {result.rpc_calls:>5}  {seq_str:>26}  {conc_str:>26}  {result.speedup:>7.2f}x"
        )
    return "\n".join(lines)


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Benchmark 2-wave concurrent vault inspection vs sequential RPC calls."
    )
    parser.add_argument(
        "--vault",
        default=DEFAULT_VAULT_ADDRESS,
        help="Target Yearn V3 / ERC-4626 vault address.",
    )
    parser.add_argument(
        "--block",
        type=int,
        default=DEFAULT_BLOCK_NUMBER,
        help="Historical Ethereum Mainnet block number.",
    )
    parser.add_argument(
        "--runs",
        type=int,
        default=DEFAULT_RUNS,
        help="Number of timed iterations per scenario (default: 3).",
    )
    args = parser.parse_args(argv)
    if args.runs < 1:
        parser.error("--runs must be at least 1.")
    return args


async def _async_main(vault_address: str, block_number: int, runs: int) -> int:
    rpc_url = os.getenv("ETH_RPC_URL")
    if not rpc_url:
        print("Error: ETH_RPC_URL environment variable is required.", file=sys.stderr)
        return 1

    checksum_address = validate_address(vault_address)
    validate_block_number(block_number)

    w3 = await create_rpc_client(rpc_url)
    try:
        erc4626_result = await _run_benchmark(
            label="ERC-4626",
            rpc_calls=10,
            sequential_fn=lambda: _inspect_erc4626_sequential(
                w3, checksum_address, block_number
            ),
            concurrent_fn=lambda: inspect_erc4626_vault(
                w3, checksum_address, block_number
            ),
            runs=runs,
        )
        yearn_v3_result = await _run_benchmark(
            label="Yearn V3",
            rpc_calls=15,
            sequential_fn=lambda: _inspect_yearn_v3_sequential(
                w3, checksum_address, block_number
            ),
            concurrent_fn=lambda: inspect_yearn_v3_vault(
                w3, checksum_address, block_number
            ),
            runs=runs,
        )
    finally:
        await w3.provider.disconnect()

    print()
    print(
        _format_summary(
            [erc4626_result, yearn_v3_result],
            vault_address=checksum_address,
            block_number=block_number,
            runs=runs,
        )
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    return asyncio.run(_async_main(args.vault, args.block, args.runs))


if __name__ == "__main__":
    raise SystemExit(main())
