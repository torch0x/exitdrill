from unittest.mock import AsyncMock, MagicMock

import pytest

from exitdrill.cli import (
    _async_main,
    _format_bps,
    _format_token_amount,
    _parse_args,
    format_liquidity_report,
)
from exitdrill.exceptions import ProtocolMismatchError
from exitdrill.models import (
    BlockContext,
    ERC4626PositionSnapshot,
    TokenMetadata,
    VaultSnapshot,
)
from exitdrill.protocols.yearn_v3 import (
    YearnV3StrategyDiscovery,
    YearnV3StrategyParams,
    YearnV3StrategySnapshot,
    YearnV3VaultSnapshot,
    analyze_yearn_v3_liquidity,
)

BLOCK_NUMBER = 26_177_300
BLOCK_HASH = "0x" + "ab" * 32
BLOCK_TIMESTAMP = 1_740_000_000
VAULT_ADDRESS = "0x696d02Db93291651ED510704c9b286841d506987"
USDC_ADDRESS = "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48"
STRATEGY_1 = "0x0000000000000000000000000000000000000001"
STRATEGY_2 = "0x0000000000000000000000000000000000000002"


def _make_sample_snapshots(
    *,
    default_queue: tuple[str, ...] = (STRATEGY_1,),
) -> tuple[
    YearnV3VaultSnapshot,
    YearnV3StrategySnapshot,
    YearnV3StrategySnapshot,
    YearnV3StrategyDiscovery,
]:
    vault = YearnV3VaultSnapshot(
        vault=VaultSnapshot(
            address=VAULT_ADDRESS,
            name="USD yVault",
            symbol="yvUSD",
            decimals=6,
            asset=TokenMetadata(
                address=USDC_ADDRESS,
                name="USD Coin",
                symbol="USDC",
                decimals=6,
            ),
            block=BlockContext(
                number=BLOCK_NUMBER,
                hash=BLOCK_HASH,
                timestamp=BLOCK_TIMESTAMP,
            ),
            total_assets=1_000_000_000,
            total_supply=1_000_000_000,
        ),
        api_version="3.0.4",
        total_idle=0,
        total_debt=1_000_000_000,
        default_queue=default_queue,
        use_default_queue=True,
    )
    strat1 = YearnV3StrategySnapshot(
        address=STRATEGY_1,
        vault_address=VAULT_ADDRESS,
        block_number=BLOCK_NUMBER,
        name="Aave V3 USDC Strategy With Very Long Name",
        symbol="ysAave",
        decimals=6,
        asset_address=USDC_ADDRESS,
        total_assets=600_000_000,
        total_supply=600_000_000,
        params=YearnV3StrategyParams(
            activation=1_700_000_000,
            last_report=1_700_010_000,
            current_debt=600_000_000,
            max_debt=1_000_000_000,
        ),
        position=ERC4626PositionSnapshot(
            vault_address=STRATEGY_1,
            owner=VAULT_ADDRESS,
            block_number=BLOCK_NUMBER,
            shares=600_000_000,
            assets_value=601_500_000,
            max_withdraw=601_500_000,
            max_redeem=600_000_000,
        ),
    )
    strat2 = YearnV3StrategySnapshot(
        address=STRATEGY_2,
        vault_address=VAULT_ADDRESS,
        block_number=BLOCK_NUMBER,
        name="Pendle PT Off-Queue",
        symbol="ysPT",
        decimals=6,
        asset_address=USDC_ADDRESS,
        total_assets=400_000_000,
        total_supply=400_000_000,
        params=YearnV3StrategyParams(
            activation=1_700_000_000,
            last_report=1_700_010_000,
            current_debt=400_000_000,
            max_debt=400_000_000,
        ),
        position=ERC4626PositionSnapshot(
            vault_address=STRATEGY_2,
            owner=VAULT_ADDRESS,
            block_number=BLOCK_NUMBER,
            shares=400_000_000,
            assets_value=400_000_000,
            max_withdraw=0,
            max_redeem=0,
        ),
    )
    discovery = YearnV3StrategyDiscovery(
        vault_address=VAULT_ADDRESS,
        block_number=BLOCK_NUMBER,
        from_block=24_271_831,
        default_queue=default_queue,
        active_strategies=(STRATEGY_1, STRATEGY_2),
        revoked_strategies=(),
        off_queue_active_strategies=(STRATEGY_2,),
        inactive_queue_strategies=(),
    )
    return vault, strat1, strat2, discovery


@pytest.mark.parametrize(
    "amount, decimals, signed, expected",
    [
        (0, 6, False, "0.000000"),
        (0, 6, True, "0.000000"),
        (11_601_729_696_164, 6, False, "11,601,729.696164"),
        (1_500_000, 6, True, "+1.500000"),
        (-1_500_000, 6, True, "-1.500000"),
        (1_234, 0, False, "1,234"),
        # 18 decimals conservatively truncated to 6 fraction digits without float rounding.
        (1_999_999_999_999_999_999, 18, False, "1.999999"),
        # Handles arbitrary-precision uint256 cleanly.
        (2**256 - 1, 0, False, f"{2**256 - 1:,}"),
    ],
)
def test_format_token_amount_exact_integer_formatting(
    amount, decimals, signed, expected
):
    assert _format_token_amount(amount, decimals, signed=signed) == expected


@pytest.mark.parametrize(
    "bps, expected",
    [
        (None, "n/a"),
        (0, "0.00%"),
        (7_579, "75.79%"),
        (10_000, "100.00%"),
        (-125, "-1.25%"),
    ],
)
def test_format_bps(bps, expected):
    assert _format_bps(bps) == expected


def test_format_liquidity_report_renders_fast_and_discovery_modes():
    vault, strat1, strat2, discovery = _make_sample_snapshots()

    fast_report = analyze_yearn_v3_liquidity(vault, [strat1])
    fast_text = format_liquidity_report(fast_report)
    assert "Inspection Mode:   default_queue only (fast mode)" in fast_text
    assert "reconciled=NO" in fast_text
    assert "Risk Flags: zero_idle, unaccounted_debt" in fast_text
    assert "10%" in fast_text and "50%" in fast_text and "100%" in fast_text
    assert "COVERED" in fast_text and "SHORTFALL" in fast_text

    full_report = analyze_yearn_v3_liquidity(
        vault, [strat1, strat2], discovery=discovery
    )
    full_text = format_liquidity_report(full_report)
    assert "Inspection Mode:   full discovery (from block 24,271,831)" in full_text
    assert "reconciled=YES" in full_text
    assert "Risk Flags: zero_idle, off_queue_debt, locked_strategy_debt" in full_text
    assert (
        "Discovery:  2 active (1 off-queue), 0 revoked, 0 inactive in queue"
        in full_text
    )
    assert "Q[0]" in full_text and "OFF" in full_text


def test_parse_args_valid_fast_and_discover_flags():
    fast = _parse_args(["--vault", VAULT_ADDRESS, "--block", str(BLOCK_NUMBER)])
    assert fast.vault == VAULT_ADDRESS
    assert fast.block == BLOCK_NUMBER
    assert fast.discover is False
    assert fast.from_block is None

    full = _parse_args(
        [
            "--vault",
            VAULT_ADDRESS,
            "--block",
            str(BLOCK_NUMBER),
            "--discover",
            "--from-block",
            "24271831",
            "--chunk-size",
            "5000",
            "--min-chunk-size",
            "500",
            "--logs-concurrency",
            "3",
            "--max-concurrency",
            "0",
        ]
    )
    assert full.discover is True
    assert full.from_block == 24_271_831
    assert full.chunk_size == 5_000
    assert full.min_chunk_size == 500
    assert full.logs_concurrency == 3
    assert full.max_concurrency == 0


@pytest.mark.parametrize(
    "argv",
    [
        [],
        ["--vault", VAULT_ADDRESS],
        ["--block", str(BLOCK_NUMBER)],
        ["--vault", VAULT_ADDRESS, "--block", "-1"],
        ["--vault", VAULT_ADDRESS, "--block", "100", "--from-block", "10"],
        [
            "--vault",
            VAULT_ADDRESS,
            "--block",
            "100",
            "--discover",
            "--from-block",
            "101",
        ],
        ["--vault", VAULT_ADDRESS, "--block", "100", "--chunk-size", "0"],
        [
            "--vault",
            VAULT_ADDRESS,
            "--block",
            "100",
            "--chunk-size",
            "100",
            "--min-chunk-size",
            "200",
        ],
        ["--vault", VAULT_ADDRESS, "--block", "100", "--logs-concurrency", "0"],
        ["--vault", VAULT_ADDRESS, "--block", "100", "--max-concurrency", "-1"],
    ],
    ids=[
        "missing_all",
        "missing_block",
        "missing_vault",
        "negative_block",
        "from_block_without_discover",
        "from_block_gt_block",
        "zero_chunk_size",
        "min_gt_chunk_size",
        "zero_logs_concurrency",
        "negative_max_concurrency",
    ],
)
def test_parse_args_rejects_invalid_combinations(argv):
    with pytest.raises(SystemExit) as exc_info:
        _parse_args(argv)
    assert exc_info.value.code == 2


@pytest.mark.asyncio
async def test_async_main_requires_eth_rpc_url(monkeypatch, capsys):
    monkeypatch.delenv("ETH_RPC_URL", raising=False)
    args = _parse_args(["--vault", VAULT_ADDRESS, "--block", str(BLOCK_NUMBER)])

    code = await _async_main(args)

    assert code == 1
    assert "ETH_RPC_URL" in capsys.readouterr().err


@pytest.mark.asyncio
async def test_async_main_rejects_bad_vault_before_connecting(monkeypatch, capsys):
    monkeypatch.setenv("ETH_RPC_URL", "https://rpc.example.invalid/secret-key")
    create_mock = AsyncMock()
    monkeypatch.setattr("exitdrill.cli.create_rpc_client", create_mock)
    args = _parse_args(["--vault", "not-an-address", "--block", str(BLOCK_NUMBER)])

    code = await _async_main(args)

    assert code == 1
    create_mock.assert_not_awaited()
    err = capsys.readouterr().err
    assert "Invalid Ethereum address" in err
    assert "secret-key" not in err


@pytest.mark.asyncio
async def test_async_main_fast_mode_deduplicates_queue_and_disconnects(
    monkeypatch, capsys
):
    vault, strat1, _, _ = _make_sample_snapshots(default_queue=(STRATEGY_1, STRATEGY_1))
    fake_w3 = MagicMock()
    fake_w3.provider.disconnect = AsyncMock()

    monkeypatch.setenv("ETH_RPC_URL", "https://rpc.example.invalid/primary-secret")
    monkeypatch.delenv("ETH_LOGS_RPC_URL", raising=False)
    monkeypatch.setattr(
        "exitdrill.cli.create_rpc_client", AsyncMock(return_value=fake_w3)
    )
    monkeypatch.setattr(
        "exitdrill.cli.inspect_yearn_v3_vault", AsyncMock(return_value=vault)
    )
    inspect_strategies_mock = AsyncMock(return_value=(strat1,))
    monkeypatch.setattr(
        "exitdrill.cli.inspect_yearn_v3_strategies", inspect_strategies_mock
    )

    args = _parse_args(["--vault", VAULT_ADDRESS.lower(), "--block", str(BLOCK_NUMBER)])
    code = await _async_main(args)

    assert code == 0
    # Duplicate queue entry was deduplicated for RPC calls, yet still flagged in report.
    inspect_strategies_mock.assert_awaited_once_with(
        fake_w3,
        VAULT_ADDRESS,
        (STRATEGY_1,),
        BLOCK_NUMBER,
        max_concurrency=4,
    )
    fake_w3.provider.disconnect.assert_awaited_once()
    captured = capsys.readouterr()
    assert "duplicate_queue_entry" in captured.out
    assert "primary-secret" not in captured.out
    assert "primary-secret" not in captured.err


@pytest.mark.asyncio
async def test_async_main_discover_uses_separate_logs_client_and_closes_both_on_error(
    monkeypatch, capsys
):
    primary_w3 = MagicMock()
    primary_w3.provider.disconnect = AsyncMock()
    logs_w3 = MagicMock()
    logs_w3.provider.disconnect = AsyncMock()

    vault, strat1, strat2, discovery = _make_sample_snapshots()

    async def _fake_create_client(url: str) -> MagicMock:
        if "logs-secret" in url:
            return logs_w3
        return primary_w3

    monkeypatch.setenv("ETH_RPC_URL", "https://rpc.example.invalid/primary-secret")
    monkeypatch.setenv("ETH_LOGS_RPC_URL", "https://rpc.example.invalid/logs-secret")
    monkeypatch.setattr("exitdrill.cli.create_rpc_client", _fake_create_client)
    monkeypatch.setattr(
        "exitdrill.cli.inspect_yearn_v3_vault", AsyncMock(return_value=vault)
    )
    discover_mock = AsyncMock(return_value=discovery)
    monkeypatch.setattr("exitdrill.cli.discover_yearn_v3_strategies", discover_mock)
    monkeypatch.setattr(
        "exitdrill.cli.inspect_yearn_v3_strategies",
        AsyncMock(return_value=(strat1, strat2)),
    )

    args = _parse_args(
        [
            "--vault",
            VAULT_ADDRESS,
            "--block",
            str(BLOCK_NUMBER),
            "--discover",
            "--from-block",
            "24271831",
        ]
    )
    code = await _async_main(args)

    assert code == 0
    discover_mock.assert_awaited_once_with(
        logs_w3,
        VAULT_ADDRESS,
        BLOCK_NUMBER,
        from_block=24_271_831,
        chunk_size=10_000,
        min_chunk_size=1_000,
        max_concurrency=2,
    )
    primary_w3.provider.disconnect.assert_awaited_once()
    logs_w3.provider.disconnect.assert_awaited_once()
    captured = capsys.readouterr()
    assert "reconciled=YES" in captured.out
    assert "primary-secret" not in captured.out
    assert "logs-secret" not in captured.out

    # Verify both clients are still closed when a domain error occurs mid-run.
    primary_w3.provider.disconnect.reset_mock()
    logs_w3.provider.disconnect.reset_mock()
    monkeypatch.setattr(
        "exitdrill.cli.inspect_yearn_v3_vault",
        AsyncMock(side_effect=ProtocolMismatchError("Not a Yearn V3 vault")),
    )

    err_code = await _async_main(args)
    assert err_code == 1
    primary_w3.provider.disconnect.assert_awaited_once()
    logs_w3.provider.disconnect.assert_awaited_once()
    err_out = capsys.readouterr().err
    assert "Not a Yearn V3 vault" in err_out
    assert "primary-secret" not in err_out
    assert "logs-secret" not in err_out
