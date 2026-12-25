import asyncio
from collections.abc import Callable
from dataclasses import FrozenInstanceError
from unittest.mock import AsyncMock, MagicMock

import pytest
from hexbytes import HexBytes
from web3.exceptions import BadFunctionCallOutput, ContractLogicError

from exitdrill.abi.erc20 import ERC20_ABI
from exitdrill.abi.erc4626 import ERC4626_ABI
from exitdrill.exceptions import (
    ContractCallError,
    ContractNotFoundError,
    ProtocolMismatchError,
    ValidationError,
)
from exitdrill.models import (
    BlockContext,
    ERC4626PositionSnapshot,
    TokenMetadata,
    VaultSnapshot,
)
from exitdrill.protocols.yearn_v3 import (
    YEARN_V3_VAULT_ABI,
    LiquidityRiskFlag,
    YearnV3LiquidityReport,
    YearnV3StrategyDiscovery,
    YearnV3StrategyLiquidity,
    YearnV3StrategyParams,
    YearnV3StrategySnapshot,
    YearnV3VaultSnapshot,
    inspect_yearn_v3_strategies,
    inspect_yearn_v3_strategy,
    inspect_yearn_v3_vault,
)
from exitdrill.validation import ZERO_ADDRESS

BLOCK_NUMBER = 26_177_300
BLOCK_HASH = "0x" + "ab" * 32
BLOCK_TIMESTAMP = 1_700_000_000

VAULT_ADDRESS = "0x696d02Db93291651ED510704c9b286841d506987"
USDC_ADDRESS = "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48"
STRATEGY_1 = "0xdA2f1B3CBa732d779cfF56f0cF9d3Bc8AEA6Cd8D"
STRATEGY_2 = "0x000000000000000000000000000000000000dEaD"


def _make_contract_mock(methods: dict[str, AsyncMock]) -> MagicMock:
    contract = MagicMock()
    for method_name, call_mock in methods.items():
        fn_mock = MagicMock()
        fn_mock.call = call_mock
        setattr(contract.functions, method_name, MagicMock(return_value=fn_mock))
    return contract


def _make_barrier_call(
    *,
    expected_concurrent: int,
    started: list[str],
    all_started: asyncio.Event,
    label: str,
    result: object,
    completed: list[str] | None = None,
    before_start: Callable[[], None] | None = None,
) -> AsyncMock:
    async def _call(*, block_identifier: int) -> object:
        assert block_identifier == BLOCK_NUMBER
        if before_start is not None:
            before_start()
        started.append(label)
        if len(started) == expected_concurrent:
            all_started.set()
        await asyncio.wait_for(all_started.wait(), timeout=1.0)
        if completed is not None:
            completed.append(label)
        return result

    return AsyncMock(side_effect=_call)


def _make_sample_snapshot() -> YearnV3VaultSnapshot:
    return YearnV3VaultSnapshot(
        vault=VaultSnapshot(
            address=VAULT_ADDRESS,
            name="USD yVault",
            symbol="yvUSDC",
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
            total_assets=11_601_729_696_164,
            total_supply=10_500_000_000_000,
        ),
        api_version="3.0.4",
        total_idle=0,
        total_debt=11_601_729_696_164,
        default_queue=(STRATEGY_1, STRATEGY_2),
        use_default_queue=True,
    )


def test_yearn_v3_snapshot_immutability_slots_and_hashability():
    snapshot = _make_sample_snapshot()
    duplicate = _make_sample_snapshot()

    with pytest.raises(FrozenInstanceError):
        snapshot.total_idle = 100

    assert not hasattr(snapshot, "__dict__")
    assert isinstance(snapshot.default_queue, tuple)
    assert snapshot == duplicate
    assert snapshot is not duplicate
    assert hash(snapshot) == hash(duplicate)


@pytest.mark.asyncio
async def test_inspect_yearn_v3_vault_success():
    erc4626_calls = {
        "name": AsyncMock(return_value="USD yVault"),
        "symbol": AsyncMock(return_value="yvUSDC"),
        "decimals": AsyncMock(return_value=6),
        "asset": AsyncMock(return_value=USDC_ADDRESS.lower()),
        "totalAssets": AsyncMock(return_value=11_601_729_696_164),
        "totalSupply": AsyncMock(return_value=10_500_000_000_000),
    }
    yearn_calls = {
        "apiVersion": AsyncMock(return_value="3.0.4"),
        "totalIdle": AsyncMock(return_value=0),
        "totalDebt": AsyncMock(return_value=11_601_729_696_164),
        "get_default_queue": AsyncMock(
            return_value=[STRATEGY_1.lower(), STRATEGY_2.lower()]
        ),
        "use_default_queue": AsyncMock(return_value=True),
    }
    token_calls = {
        "name": AsyncMock(return_value="USD Coin"),
        "symbol": AsyncMock(return_value="USDC"),
        "decimals": AsyncMock(return_value=6),
    }

    erc4626_contract = _make_contract_mock(erc4626_calls)
    yearn_contract = _make_contract_mock(yearn_calls)
    token_contract = _make_contract_mock(token_calls)

    def _contract_dispatch(*, address: str, abi: list[dict]):
        if address == VAULT_ADDRESS and abi == YEARN_V3_VAULT_ABI:
            return yearn_contract
        if address == VAULT_ADDRESS and abi == ERC4626_ABI:
            return erc4626_contract
        if address == USDC_ADDRESS and abi == ERC20_ABI:
            return token_contract
        raise AssertionError(f"Unexpected contract call: address={address}")

    mock_w3 = MagicMock()
    mock_w3.eth.get_block = AsyncMock(
        return_value={
            "number": BLOCK_NUMBER,
            "hash": HexBytes(BLOCK_HASH),
            "timestamp": BLOCK_TIMESTAMP,
        }
    )
    mock_w3.eth.contract.side_effect = _contract_dispatch

    result = await inspect_yearn_v3_vault(mock_w3, VAULT_ADDRESS.lower(), BLOCK_NUMBER)

    assert result == _make_sample_snapshot()
    assert result.default_queue == (STRATEGY_1, STRATEGY_2)
    assert type(result.total_idle) is int
    assert type(result.total_debt) is int
    assert type(result.use_default_queue) is bool

    mock_w3.eth.get_block.assert_awaited_once_with(
        block_identifier=BLOCK_NUMBER,
        full_transactions=False,
    )
    for call_mock in (
        *erc4626_calls.values(),
        *yearn_calls.values(),
        *token_calls.values(),
    ):
        call_mock.assert_awaited_once_with(block_identifier=BLOCK_NUMBER)


@pytest.mark.asyncio
async def test_inspect_yearn_v3_vault_handles_empty_default_queue():
    erc4626_calls = {
        "name": AsyncMock(return_value="USD yVault"),
        "symbol": AsyncMock(return_value="yvUSDC"),
        "decimals": AsyncMock(return_value=6),
        "asset": AsyncMock(return_value=USDC_ADDRESS),
        "totalAssets": AsyncMock(return_value=500),
        "totalSupply": AsyncMock(return_value=500),
    }
    yearn_calls = {
        "apiVersion": AsyncMock(return_value="3.0.4"),
        "totalIdle": AsyncMock(return_value=500),
        "totalDebt": AsyncMock(return_value=0),
        "get_default_queue": AsyncMock(return_value=[]),
        "use_default_queue": AsyncMock(return_value=False),
    }
    token_calls = {
        "name": AsyncMock(return_value="USD Coin"),
        "symbol": AsyncMock(return_value="USDC"),
        "decimals": AsyncMock(return_value=6),
    }

    erc4626_contract = _make_contract_mock(erc4626_calls)
    yearn_contract = _make_contract_mock(yearn_calls)
    token_contract = _make_contract_mock(token_calls)

    def _contract_dispatch(*, address: str, abi: list[dict]):
        if abi == YEARN_V3_VAULT_ABI:
            return yearn_contract
        if abi == ERC4626_ABI:
            return erc4626_contract
        return token_contract

    mock_w3 = MagicMock()
    mock_w3.eth.get_block = AsyncMock(
        return_value={
            "number": BLOCK_NUMBER,
            "hash": HexBytes(BLOCK_HASH),
            "timestamp": BLOCK_TIMESTAMP,
        }
    )
    mock_w3.eth.contract.side_effect = _contract_dispatch

    result = await inspect_yearn_v3_vault(mock_w3, VAULT_ADDRESS, BLOCK_NUMBER)

    assert result.default_queue == ()
    assert result.use_default_queue is False
    assert result.total_idle == 500
    assert result.total_debt == 0


@pytest.mark.asyncio
async def test_inspect_yearn_v3_vault_runs_12_calls_in_wave1_and_3_in_wave2():
    wave1_started: list[str] = []
    erc4626_wave1_completed: list[str] = []
    wave1_all_started = asyncio.Event()

    wave2_started: list[str] = []
    wave2_all_started = asyncio.Event()

    async def _mock_get_block(*, block_identifier: int, full_transactions: bool):
        assert block_identifier == BLOCK_NUMBER
        assert full_transactions is False
        wave1_started.append("block")
        if len(wave1_started) == 12:
            wave1_all_started.set()
        await asyncio.wait_for(wave1_all_started.wait(), timeout=1.0)
        erc4626_wave1_completed.append("block")
        return {
            "number": BLOCK_NUMBER,
            "hash": HexBytes(BLOCK_HASH),
            "timestamp": BLOCK_TIMESTAMP,
        }

    erc4626_calls = {
        "name": _make_barrier_call(
            expected_concurrent=12,
            started=wave1_started,
            completed=erc4626_wave1_completed,
            all_started=wave1_all_started,
            label="erc4626.name",
            result="USD yVault",
        ),
        "symbol": _make_barrier_call(
            expected_concurrent=12,
            started=wave1_started,
            completed=erc4626_wave1_completed,
            all_started=wave1_all_started,
            label="erc4626.symbol",
            result="yvUSDC",
        ),
        "decimals": _make_barrier_call(
            expected_concurrent=12,
            started=wave1_started,
            completed=erc4626_wave1_completed,
            all_started=wave1_all_started,
            label="erc4626.decimals",
            result=6,
        ),
        "asset": _make_barrier_call(
            expected_concurrent=12,
            started=wave1_started,
            completed=erc4626_wave1_completed,
            all_started=wave1_all_started,
            label="erc4626.asset",
            result=USDC_ADDRESS,
        ),
        "totalAssets": _make_barrier_call(
            expected_concurrent=12,
            started=wave1_started,
            completed=erc4626_wave1_completed,
            all_started=wave1_all_started,
            label="erc4626.totalAssets",
            result=11_601_729_696_164,
        ),
        "totalSupply": _make_barrier_call(
            expected_concurrent=12,
            started=wave1_started,
            completed=erc4626_wave1_completed,
            all_started=wave1_all_started,
            label="erc4626.totalSupply",
            result=10_500_000_000_000,
        ),
    }
    yearn_calls = {
        "apiVersion": _make_barrier_call(
            expected_concurrent=12,
            started=wave1_started,
            all_started=wave1_all_started,
            label="yearn.apiVersion",
            result="3.0.4",
        ),
        "totalIdle": _make_barrier_call(
            expected_concurrent=12,
            started=wave1_started,
            all_started=wave1_all_started,
            label="yearn.totalIdle",
            result=0,
        ),
        "totalDebt": _make_barrier_call(
            expected_concurrent=12,
            started=wave1_started,
            all_started=wave1_all_started,
            label="yearn.totalDebt",
            result=11_601_729_696_164,
        ),
        "get_default_queue": _make_barrier_call(
            expected_concurrent=12,
            started=wave1_started,
            all_started=wave1_all_started,
            label="yearn.get_default_queue",
            result=[STRATEGY_1, STRATEGY_2],
        ),
        "use_default_queue": _make_barrier_call(
            expected_concurrent=12,
            started=wave1_started,
            all_started=wave1_all_started,
            label="yearn.use_default_queue",
            result=True,
        ),
    }

    def _assert_erc4626_wave1_finished() -> None:
        assert len(wave1_started) == 12
        assert len(erc4626_wave1_completed) == 7

    token_calls = {
        "name": _make_barrier_call(
            expected_concurrent=3,
            started=wave2_started,
            all_started=wave2_all_started,
            label="token.name",
            result="USD Coin",
            before_start=_assert_erc4626_wave1_finished,
        ),
        "symbol": _make_barrier_call(
            expected_concurrent=3,
            started=wave2_started,
            all_started=wave2_all_started,
            label="token.symbol",
            result="USDC",
            before_start=_assert_erc4626_wave1_finished,
        ),
        "decimals": _make_barrier_call(
            expected_concurrent=3,
            started=wave2_started,
            all_started=wave2_all_started,
            label="token.decimals",
            result=6,
            before_start=_assert_erc4626_wave1_finished,
        ),
    }

    erc4626_contract = _make_contract_mock(erc4626_calls)
    yearn_contract = _make_contract_mock(yearn_calls)
    token_contract = _make_contract_mock(token_calls)

    def _contract_dispatch(*, address: str, abi: list[dict]):
        if abi == YEARN_V3_VAULT_ABI:
            return yearn_contract
        if abi == ERC4626_ABI:
            return erc4626_contract
        return token_contract

    mock_w3 = MagicMock()
    mock_w3.eth.get_block = AsyncMock(side_effect=_mock_get_block)
    mock_w3.eth.contract.side_effect = _contract_dispatch

    result = await inspect_yearn_v3_vault(mock_w3, VAULT_ADDRESS, BLOCK_NUMBER)

    assert result == _make_sample_snapshot()
    assert len(wave1_started) == 12
    assert len(erc4626_wave1_completed) == 7
    assert set(wave2_started) == {"token.name", "token.symbol", "token.decimals"}


@pytest.mark.parametrize(
    "invalid_block_number",
    [-1, True, False, 1.5, "100"],
)
@pytest.mark.asyncio
async def test_inspect_yearn_v3_vault_rejects_invalid_block_number(
    invalid_block_number,
):
    mock_w3 = MagicMock()

    with pytest.raises(ValueError, match="block_number must be a non-negative integer"):
        await inspect_yearn_v3_vault(mock_w3, VAULT_ADDRESS, invalid_block_number)

    mock_w3.eth.get_block.assert_not_called()
    mock_w3.eth.contract.assert_not_called()


@pytest.mark.parametrize(
    "invalid_address",
    ["", "not-an-address", "0x1234"],
)
@pytest.mark.asyncio
async def test_inspect_yearn_v3_vault_rejects_invalid_address(invalid_address):
    mock_w3 = MagicMock()

    with pytest.raises(ValueError):
        await inspect_yearn_v3_vault(mock_w3, invalid_address, BLOCK_NUMBER)

    mock_w3.eth.get_block.assert_not_called()
    mock_w3.eth.contract.assert_not_called()


@pytest.mark.asyncio
async def test_inspect_yearn_v3_vault_propagates_yearn_call_error():
    error = RuntimeError("totalDebt RPC failure")
    erc4626_calls = {
        "name": AsyncMock(return_value="USD yVault"),
        "symbol": AsyncMock(return_value="yvUSDC"),
        "decimals": AsyncMock(return_value=6),
        "asset": AsyncMock(return_value=USDC_ADDRESS),
        "totalAssets": AsyncMock(return_value=11_601_729_696_164),
        "totalSupply": AsyncMock(return_value=10_500_000_000_000),
    }
    yearn_calls = {
        "apiVersion": AsyncMock(return_value="3.0.4"),
        "totalIdle": AsyncMock(return_value=0),
        "totalDebt": AsyncMock(side_effect=error),
        "get_default_queue": AsyncMock(return_value=[STRATEGY_1]),
        "use_default_queue": AsyncMock(return_value=True),
    }
    token_calls = {
        "name": AsyncMock(return_value="USD Coin"),
        "symbol": AsyncMock(return_value="USDC"),
        "decimals": AsyncMock(return_value=6),
    }

    erc4626_contract = _make_contract_mock(erc4626_calls)
    yearn_contract = _make_contract_mock(yearn_calls)
    token_contract = _make_contract_mock(token_calls)

    def _contract_dispatch(*, address: str, abi: list[dict]):
        if abi == YEARN_V3_VAULT_ABI:
            return yearn_contract
        if abi == ERC4626_ABI:
            return erc4626_contract
        return token_contract

    mock_w3 = MagicMock()
    mock_w3.eth.get_block = AsyncMock(
        return_value={
            "number": BLOCK_NUMBER,
            "hash": HexBytes(BLOCK_HASH),
            "timestamp": BLOCK_TIMESTAMP,
        }
    )
    mock_w3.eth.contract.side_effect = _contract_dispatch

    with pytest.raises(RuntimeError) as exc_info:
        await inspect_yearn_v3_vault(mock_w3, VAULT_ADDRESS, BLOCK_NUMBER)

    assert exc_info.value is error


def _make_standard_yearn_mock_w3(
    *,
    erc4626_overrides: dict[str, AsyncMock] | None = None,
    yearn_overrides: dict[str, AsyncMock] | None = None,
    token_overrides: dict[str, AsyncMock] | None = None,
    code: HexBytes | None = None,
) -> MagicMock:
    if code is None:
        code = HexBytes("0x60806040")
    erc4626_calls = {
        "name": AsyncMock(return_value="USD yVault"),
        "symbol": AsyncMock(return_value="yvUSDC"),
        "decimals": AsyncMock(return_value=6),
        "asset": AsyncMock(return_value=USDC_ADDRESS),
        "totalAssets": AsyncMock(return_value=11_601_729_696_164),
        "totalSupply": AsyncMock(return_value=10_500_000_000_000),
        **(erc4626_overrides or {}),
    }
    yearn_calls = {
        "apiVersion": AsyncMock(return_value="3.0.4"),
        "totalIdle": AsyncMock(return_value=0),
        "totalDebt": AsyncMock(return_value=11_601_729_696_164),
        "get_default_queue": AsyncMock(return_value=[STRATEGY_1]),
        "use_default_queue": AsyncMock(return_value=True),
        **(yearn_overrides or {}),
    }
    token_calls = {
        "name": AsyncMock(return_value="USD Coin"),
        "symbol": AsyncMock(return_value="USDC"),
        "decimals": AsyncMock(return_value=6),
        **(token_overrides or {}),
    }

    erc4626_contract = _make_contract_mock(erc4626_calls)
    yearn_contract = _make_contract_mock(yearn_calls)
    token_contract = _make_contract_mock(token_calls)

    def _contract_dispatch(*, address: str, abi: list[dict]):
        if abi == YEARN_V3_VAULT_ABI:
            return yearn_contract
        if abi == ERC4626_ABI:
            return erc4626_contract
        return token_contract

    mock_w3 = MagicMock()
    mock_w3.eth.get_block = AsyncMock(
        return_value={
            "number": BLOCK_NUMBER,
            "hash": HexBytes(BLOCK_HASH),
            "timestamp": BLOCK_TIMESTAMP,
        }
    )
    mock_w3.eth.get_code = AsyncMock(return_value=code)
    mock_w3.eth.contract.side_effect = _contract_dispatch
    return mock_w3


@pytest.mark.asyncio
async def test_inspect_yearn_v3_vault_raises_protocol_mismatch_on_yearn_revert():
    mock_w3 = _make_standard_yearn_mock_w3(
        yearn_overrides={
            "apiVersion": AsyncMock(
                side_effect=ContractLogicError("execution reverted")
            )
        }
    )

    with pytest.raises(ProtocolMismatchError, match="Yearn V3"):
        await inspect_yearn_v3_vault(mock_w3, VAULT_ADDRESS, BLOCK_NUMBER)

    mock_w3.eth.get_code.assert_not_called()


@pytest.mark.asyncio
async def test_inspect_yearn_v3_vault_raises_protocol_mismatch_on_bad_output_with_code():
    mock_w3 = _make_standard_yearn_mock_w3(
        yearn_overrides={
            "totalIdle": AsyncMock(side_effect=BadFunctionCallOutput("empty output"))
        },
        code=HexBytes("0x60806040"),
    )

    with pytest.raises(ProtocolMismatchError, match="Yearn V3"):
        await inspect_yearn_v3_vault(mock_w3, VAULT_ADDRESS, BLOCK_NUMBER)

    mock_w3.eth.get_code.assert_awaited_once_with(
        VAULT_ADDRESS,
        block_identifier=BLOCK_NUMBER,
    )


@pytest.mark.asyncio
async def test_inspect_yearn_v3_vault_raises_contract_not_found_on_eoa():
    mock_w3 = _make_standard_yearn_mock_w3(
        yearn_overrides={
            "apiVersion": AsyncMock(side_effect=BadFunctionCallOutput("empty output"))
        },
        code=HexBytes("0x"),
    )

    with pytest.raises(ContractNotFoundError, match=VAULT_ADDRESS):
        await inspect_yearn_v3_vault(mock_w3, VAULT_ADDRESS, BLOCK_NUMBER)

    mock_w3.eth.get_code.assert_awaited_once_with(
        VAULT_ADDRESS,
        block_identifier=BLOCK_NUMBER,
    )


@pytest.mark.asyncio
async def test_inspect_yearn_v3_vault_raises_protocol_mismatch_on_non_v3_api_version():
    mock_w3 = _make_standard_yearn_mock_w3(
        yearn_overrides={"apiVersion": AsyncMock(return_value="0.4.6")}
    )

    with pytest.raises(ProtocolMismatchError, match="0.4.6"):
        await inspect_yearn_v3_vault(mock_w3, VAULT_ADDRESS, BLOCK_NUMBER)


@pytest.mark.asyncio
async def test_inspect_yearn_v3_vault_preserves_underlying_token_contract_error():
    mock_w3 = _make_standard_yearn_mock_w3(
        token_overrides={
            "symbol": AsyncMock(side_effect=ContractLogicError("execution reverted"))
        }
    )

    with pytest.raises(ContractCallError) as exc_info:
        await inspect_yearn_v3_vault(mock_w3, VAULT_ADDRESS, BLOCK_NUMBER)

    assert exc_info.value.address == USDC_ADDRESS
    assert exc_info.value.function_name == "symbol"


@pytest.mark.asyncio
async def test_inspect_yearn_v3_vault_rejects_zero_address_in_default_queue():
    mock_w3 = _make_standard_yearn_mock_w3(
        yearn_overrides={
            "get_default_queue": AsyncMock(return_value=[STRATEGY_1, ZERO_ADDRESS])
        }
    )

    with pytest.raises(ValidationError, match="Zero address is not allowed"):
        await inspect_yearn_v3_vault(mock_w3, VAULT_ADDRESS, BLOCK_NUMBER)


@pytest.mark.parametrize(
    "bad_api_version",
    ["", "3", "30.0.0", "2.0.0", None, 304],
    ids=["empty", "no_dot", "v30", "v2", "none", "int"],
)
@pytest.mark.asyncio
async def test_inspect_yearn_v3_vault_rejects_non_v3_api_version_edge_cases(
    bad_api_version,
):
    mock_w3 = _make_standard_yearn_mock_w3(
        yearn_overrides={"apiVersion": AsyncMock(return_value=bad_api_version)}
    )

    with pytest.raises(ProtocolMismatchError, match="apiVersion '3.x'"):
        await inspect_yearn_v3_vault(mock_w3, VAULT_ADDRESS, BLOCK_NUMBER)


@pytest.mark.asyncio
async def test_inspect_yearn_v3_vault_maps_erc4626_vault_revert_to_protocol_mismatch():
    mock_w3 = _make_standard_yearn_mock_w3(
        erc4626_overrides={
            "asset": AsyncMock(side_effect=ContractLogicError("execution reverted"))
        }
    )

    with pytest.raises(ProtocolMismatchError, match="Yearn V3"):
        await inspect_yearn_v3_vault(mock_w3, VAULT_ADDRESS, BLOCK_NUMBER)

    mock_w3.eth.get_code.assert_not_called()


@pytest.mark.parametrize(
    "bad_field, bad_value, match",
    [
        ("totalIdle", -1, "total_idle must be a non-negative integer"),
        ("totalDebt", True, "total_debt must be a non-negative integer"),
        ("use_default_queue", 1, "use_default_queue must be a bool"),
        ("use_default_queue", "true", "use_default_queue must be a bool"),
    ],
    ids=["negative_idle", "bool_debt", "int_flag", "str_flag"],
)
@pytest.mark.asyncio
async def test_inspect_yearn_v3_vault_rejects_invalid_decoded_yearn_fields(
    bad_field, bad_value, match
):
    mock_w3 = _make_standard_yearn_mock_w3(
        yearn_overrides={bad_field: AsyncMock(return_value=bad_value)}
    )

    with pytest.raises(ValidationError, match=match):
        await inspect_yearn_v3_vault(mock_w3, VAULT_ADDRESS, BLOCK_NUMBER)


def test_yearn_v3_strategy_params_immutability_slots_and_is_active():
    active = YearnV3StrategyParams(
        activation=1_700_000_000,
        last_report=1_700_010_000,
        current_debt=731_048_220_403,
        max_debt=2**256 - 1,
    )
    inactive = YearnV3StrategyParams(
        activation=0,
        last_report=0,
        current_debt=0,
        max_debt=0,
    )

    assert active.is_active is True
    assert inactive.is_active is False
    assert not hasattr(active, "__dict__")
    assert hash(active) != hash(inactive)

    with pytest.raises(FrozenInstanceError):
        active.current_debt = 0


def test_yearn_v3_strategy_snapshot_immutability_slots_and_hashability():
    params = YearnV3StrategyParams(
        activation=1_700_000_000,
        last_report=1_700_010_000,
        current_debt=731_048_220_403,
        max_debt=2**256 - 1,
    )
    position = ERC4626PositionSnapshot(
        vault_address=STRATEGY_1,
        owner=VAULT_ADDRESS,
        block_number=BLOCK_NUMBER,
        shares=700_000_000_000,
        assets_value=731_500_000_000,
        max_withdraw=731_500_000_000,
        max_redeem=700_000_000_000,
    )
    snapshot = YearnV3StrategySnapshot(
        address=STRATEGY_1,
        vault_address=VAULT_ADDRESS,
        block_number=BLOCK_NUMBER,
        name="Strategy USDC",
        symbol="stratUSDC",
        decimals=6,
        asset_address=USDC_ADDRESS,
        total_assets=1_000_000_000_000,
        total_supply=950_000_000_000,
        params=params,
        position=position,
    )
    duplicate = YearnV3StrategySnapshot(
        address=STRATEGY_1,
        vault_address=VAULT_ADDRESS,
        block_number=BLOCK_NUMBER,
        name="Strategy USDC",
        symbol="stratUSDC",
        decimals=6,
        asset_address=USDC_ADDRESS,
        total_assets=1_000_000_000_000,
        total_supply=950_000_000_000,
        params=params,
        position=position,
    )

    with pytest.raises(FrozenInstanceError):
        snapshot.total_assets = 0

    assert not hasattr(snapshot, "__dict__")
    assert snapshot == duplicate
    assert snapshot is not duplicate
    assert hash(snapshot) == hash(duplicate)
    assert snapshot.params.is_active is True
    assert snapshot.position.owner == VAULT_ADDRESS


def _make_strategy_mock_w3(
    *,
    vault_strategies_call: AsyncMock | None = None,
    strategy_overrides: dict[str, AsyncMock] | None = None,
    strategy_address: str = STRATEGY_1,
    code_by_address: dict[str, HexBytes] | None = None,
) -> tuple[MagicMock, MagicMock, MagicMock]:
    vault_calls = {
        "strategies": vault_strategies_call
        or AsyncMock(
            return_value=(1_700_000_000, 1_700_010_000, 731_048_220_403, 2**256 - 1)
        )
    }
    strategy_calls = {
        "name": AsyncMock(return_value="Aave V3 USDC Lender"),
        "symbol": AsyncMock(return_value="ysUSDC-Aave"),
        "decimals": AsyncMock(return_value=6),
        "asset": AsyncMock(return_value=USDC_ADDRESS),
        "totalAssets": AsyncMock(return_value=1_000_000_000_000),
        "totalSupply": AsyncMock(return_value=950_000_000_000),
        "balanceOf": AsyncMock(return_value=700_000_000_000),
        "maxWithdraw": AsyncMock(return_value=731_500_000_000),
        "maxRedeem": AsyncMock(return_value=700_000_000_000),
        "convertToAssets": AsyncMock(return_value=731_500_000_000),
        **(strategy_overrides or {}),
    }

    vault_contract = _make_contract_mock(vault_calls)
    strategy_contract = _make_contract_mock(strategy_calls)

    def _contract_dispatch(*, address: str, abi: list[dict]):
        if abi == YEARN_V3_VAULT_ABI:
            return vault_contract
        if address == strategy_address and abi == ERC4626_ABI:
            return strategy_contract
        raise AssertionError(f"Unexpected contract call: address={address}")

    default_code = HexBytes("0x60806040")
    codes = code_by_address or {}

    async def _get_code(address: str, *, block_identifier: int) -> HexBytes:
        assert block_identifier == BLOCK_NUMBER
        return codes.get(address, default_code)

    mock_w3 = MagicMock()
    mock_w3.eth.contract.side_effect = _contract_dispatch
    mock_w3.eth.get_code = AsyncMock(side_effect=_get_code)
    return mock_w3, vault_contract, strategy_contract


@pytest.mark.asyncio
async def test_inspect_yearn_v3_strategy_success():
    mock_w3, vault_contract, strategy_contract = _make_strategy_mock_w3(
        strategy_overrides={"asset": AsyncMock(return_value=USDC_ADDRESS.lower())}
    )

    result = await inspect_yearn_v3_strategy(
        mock_w3,
        VAULT_ADDRESS.lower(),
        STRATEGY_1.lower(),
        BLOCK_NUMBER,
    )

    assert result == YearnV3StrategySnapshot(
        address=STRATEGY_1,
        vault_address=VAULT_ADDRESS,
        block_number=BLOCK_NUMBER,
        name="Aave V3 USDC Lender",
        symbol="ysUSDC-Aave",
        decimals=6,
        asset_address=USDC_ADDRESS,
        total_assets=1_000_000_000_000,
        total_supply=950_000_000_000,
        params=YearnV3StrategyParams(
            activation=1_700_000_000,
            last_report=1_700_010_000,
            current_debt=731_048_220_403,
            max_debt=2**256 - 1,
        ),
        position=ERC4626PositionSnapshot(
            vault_address=STRATEGY_1,
            owner=VAULT_ADDRESS,
            block_number=BLOCK_NUMBER,
            shares=700_000_000_000,
            assets_value=731_500_000_000,
            max_withdraw=731_500_000_000,
            max_redeem=700_000_000_000,
        ),
    )
    assert result.params.is_active is True
    vault_contract.functions.strategies.assert_called_once_with(STRATEGY_1)
    strategy_contract.functions.balanceOf.assert_called_once_with(VAULT_ADDRESS)
    strategy_contract.functions.maxWithdraw.assert_called_once_with(VAULT_ADDRESS)
    strategy_contract.functions.maxRedeem.assert_called_once_with(VAULT_ADDRESS)
    strategy_contract.functions.convertToAssets.assert_called_once_with(700_000_000_000)


@pytest.mark.asyncio
async def test_inspect_yearn_v3_strategy_inactive_and_zero_shares_skips_wave2():
    mock_w3, _, strategy_contract = _make_strategy_mock_w3(
        vault_strategies_call=AsyncMock(return_value=(0, 0, 0, 0)),
        strategy_overrides={
            "balanceOf": AsyncMock(return_value=0),
            "maxWithdraw": AsyncMock(return_value=0),
            "maxRedeem": AsyncMock(return_value=0),
            "convertToAssets": AsyncMock(return_value=999),
        },
    )

    result = await inspect_yearn_v3_strategy(
        mock_w3, VAULT_ADDRESS, STRATEGY_1, BLOCK_NUMBER
    )

    assert result.params.is_active is False
    assert result.params.current_debt == 0
    assert result.position.shares == 0
    assert result.position.assets_value == 0
    strategy_contract.functions.convertToAssets.assert_not_called()


@pytest.mark.asyncio
async def test_inspect_yearn_v3_strategy_runs_10_calls_in_wave1_and_1_in_wave2():
    wave1_started: list[str] = []
    position_wave1_completed: list[str] = []
    wave1_all_started = asyncio.Event()
    wave2_started: list[str] = []

    async def _convert_to_assets(*, block_identifier: int) -> int:
        assert block_identifier == BLOCK_NUMBER
        assert len(wave1_started) == 10
        assert len(position_wave1_completed) == 3
        wave2_started.append("convertToAssets")
        return 731_500_000_000

    mock_w3, _, _ = _make_strategy_mock_w3(
        vault_strategies_call=_make_barrier_call(
            expected_concurrent=10,
            started=wave1_started,
            all_started=wave1_all_started,
            label="vault.strategies",
            result=(1_700_000_000, 1_700_010_000, 731_048_220_403, 2**256 - 1),
        ),
        strategy_overrides={
            "name": _make_barrier_call(
                expected_concurrent=10,
                started=wave1_started,
                all_started=wave1_all_started,
                label="strategy.name",
                result="Aave V3 USDC Lender",
            ),
            "symbol": _make_barrier_call(
                expected_concurrent=10,
                started=wave1_started,
                all_started=wave1_all_started,
                label="strategy.symbol",
                result="ysUSDC-Aave",
            ),
            "decimals": _make_barrier_call(
                expected_concurrent=10,
                started=wave1_started,
                all_started=wave1_all_started,
                label="strategy.decimals",
                result=6,
            ),
            "asset": _make_barrier_call(
                expected_concurrent=10,
                started=wave1_started,
                all_started=wave1_all_started,
                label="strategy.asset",
                result=USDC_ADDRESS,
            ),
            "totalAssets": _make_barrier_call(
                expected_concurrent=10,
                started=wave1_started,
                all_started=wave1_all_started,
                label="strategy.totalAssets",
                result=1_000_000_000_000,
            ),
            "totalSupply": _make_barrier_call(
                expected_concurrent=10,
                started=wave1_started,
                all_started=wave1_all_started,
                label="strategy.totalSupply",
                result=950_000_000_000,
            ),
            "balanceOf": _make_barrier_call(
                expected_concurrent=10,
                started=wave1_started,
                completed=position_wave1_completed,
                all_started=wave1_all_started,
                label="position.balanceOf",
                result=700_000_000_000,
            ),
            "maxWithdraw": _make_barrier_call(
                expected_concurrent=10,
                started=wave1_started,
                completed=position_wave1_completed,
                all_started=wave1_all_started,
                label="position.maxWithdraw",
                result=731_500_000_000,
            ),
            "maxRedeem": _make_barrier_call(
                expected_concurrent=10,
                started=wave1_started,
                completed=position_wave1_completed,
                all_started=wave1_all_started,
                label="position.maxRedeem",
                result=700_000_000_000,
            ),
            "convertToAssets": AsyncMock(side_effect=_convert_to_assets),
        },
    )

    result = await inspect_yearn_v3_strategy(
        mock_w3, VAULT_ADDRESS, STRATEGY_1, BLOCK_NUMBER
    )

    assert result.position.assets_value == 731_500_000_000
    assert len(wave1_started) == 10
    assert len(position_wave1_completed) == 3
    assert wave2_started == ["convertToAssets"]


@pytest.mark.asyncio
async def test_inspect_yearn_v3_strategy_separates_vault_and_strategy_errors():
    # 1) Non-Yearn vault reverting on strategies() -> ProtocolMismatchError without get_code.
    mock_w3, _, _ = _make_strategy_mock_w3(
        vault_strategies_call=AsyncMock(
            side_effect=ContractLogicError("execution reverted")
        )
    )
    with pytest.raises(ProtocolMismatchError, match="Yearn V3"):
        await inspect_yearn_v3_strategy(
            mock_w3, VAULT_ADDRESS, STRATEGY_1, BLOCK_NUMBER
        )
    mock_w3.eth.get_code.assert_not_called()

    # 2) Vault EOA (empty code) -> ContractNotFoundError for vault address.
    mock_w3_vault_eoa, _, _ = _make_strategy_mock_w3(
        vault_strategies_call=AsyncMock(
            side_effect=BadFunctionCallOutput("empty output")
        ),
        code_by_address={VAULT_ADDRESS: HexBytes("0x")},
    )
    with pytest.raises(ContractNotFoundError, match=VAULT_ADDRESS):
        await inspect_yearn_v3_strategy(
            mock_w3_vault_eoa, VAULT_ADDRESS, STRATEGY_1, BLOCK_NUMBER
        )
    mock_w3_vault_eoa.eth.get_code.assert_awaited_once_with(
        VAULT_ADDRESS, block_identifier=BLOCK_NUMBER
    )

    # 3) Strategy EOA (empty code) -> ContractNotFoundError for strategy address.
    mock_w3_strat_eoa, _, _ = _make_strategy_mock_w3(
        strategy_overrides={
            "name": AsyncMock(side_effect=BadFunctionCallOutput("empty output"))
        },
        code_by_address={STRATEGY_1: HexBytes("0x")},
    )
    with pytest.raises(ContractNotFoundError, match=STRATEGY_1):
        await inspect_yearn_v3_strategy(
            mock_w3_strat_eoa, VAULT_ADDRESS, STRATEGY_1, BLOCK_NUMBER
        )
    mock_w3_strat_eoa.eth.get_code.assert_awaited_once_with(
        STRATEGY_1, block_identifier=BLOCK_NUMBER
    )

    # 4) Strategy contract reverting on totalAssets() -> ContractCallError for strategy address.
    mock_w3_strat_rev, _, _ = _make_strategy_mock_w3(
        strategy_overrides={
            "totalAssets": AsyncMock(
                side_effect=ContractLogicError("execution reverted")
            )
        }
    )
    with pytest.raises(ContractCallError) as exc_info:
        await inspect_yearn_v3_strategy(
            mock_w3_strat_rev, VAULT_ADDRESS, STRATEGY_1, BLOCK_NUMBER
        )
    assert exc_info.value.address == STRATEGY_1
    assert exc_info.value.function_name == "totalAssets"
    mock_w3_strat_rev.eth.get_code.assert_not_called()


@pytest.mark.asyncio
async def test_inspect_yearn_v3_strategy_same_address_erc4626_error_is_not_protocol_mismatch():
    mock_w3, _, _ = _make_strategy_mock_w3(
        strategy_address=VAULT_ADDRESS,
        strategy_overrides={
            "totalAssets": AsyncMock(
                side_effect=ContractLogicError("execution reverted")
            )
        },
    )

    with pytest.raises(ContractCallError) as exc_info:
        await inspect_yearn_v3_strategy(
            mock_w3, VAULT_ADDRESS, VAULT_ADDRESS, BLOCK_NUMBER
        )

    assert not isinstance(exc_info.value, ProtocolMismatchError)
    assert exc_info.value.address == VAULT_ADDRESS
    assert exc_info.value.function_name == "totalAssets"
    mock_w3.eth.get_code.assert_not_called()


@pytest.mark.parametrize(
    "vault_addr, strat_addr, block_num",
    [
        (VAULT_ADDRESS, STRATEGY_1, -1),
        (VAULT_ADDRESS, STRATEGY_1, True),
        ("bad-vault", STRATEGY_1, BLOCK_NUMBER),
        (ZERO_ADDRESS, STRATEGY_1, BLOCK_NUMBER),
        (VAULT_ADDRESS, "bad-strategy", BLOCK_NUMBER),
        (VAULT_ADDRESS, ZERO_ADDRESS, BLOCK_NUMBER),
    ],
    ids=[
        "negative_block",
        "bool_block",
        "bad_vault",
        "zero_vault",
        "bad_strategy",
        "zero_strategy",
    ],
)
@pytest.mark.asyncio
async def test_inspect_yearn_v3_strategy_rejects_invalid_inputs(
    vault_addr, strat_addr, block_num
):
    mock_w3 = MagicMock()

    with pytest.raises(ValidationError):
        await inspect_yearn_v3_strategy(mock_w3, vault_addr, strat_addr, block_num)

    mock_w3.eth.contract.assert_not_called()


@pytest.mark.parametrize(
    "vault_params, strategy_overrides, match",
    [
        ((1, 2, 3), None, "Expected 4-tuple"),
        ((1, 2, -5, 10), None, "current_debt must be a non-negative integer"),
        (
            None,
            {"asset": AsyncMock(return_value=ZERO_ADDRESS)},
            "Zero address is not allowed",
        ),
        (
            None,
            {"name": AsyncMock(return_value=None)},
            "name/symbol must be strings",
        ),
        (
            None,
            {"decimals": AsyncMock(return_value=256)},
            "decimals must be an integer",
        ),
    ],
    ids=[
        "short_tuple",
        "negative_current_debt",
        "zero_asset",
        "none_name",
        "decimals_out_of_range",
    ],
)
@pytest.mark.asyncio
async def test_inspect_yearn_v3_strategy_rejects_invalid_decoded_fields(
    vault_params, strategy_overrides, match
):
    mock_w3, _, _ = _make_strategy_mock_w3(
        vault_strategies_call=(
            AsyncMock(return_value=vault_params) if vault_params is not None else None
        ),
        strategy_overrides=strategy_overrides,
    )

    with pytest.raises(ValidationError, match=match):
        await inspect_yearn_v3_strategy(
            mock_w3, VAULT_ADDRESS, STRATEGY_1, BLOCK_NUMBER
        )


@pytest.mark.asyncio
async def test_inspect_yearn_v3_strategies_empty_sequence_returns_empty_tuple_without_rpc():
    mock_w3 = MagicMock()

    result = await inspect_yearn_v3_strategies(mock_w3, VAULT_ADDRESS, (), BLOCK_NUMBER)

    assert result == ()
    mock_w3.eth.contract.assert_not_called()


@pytest.mark.asyncio
async def test_inspect_yearn_v3_strategies_preserves_order_and_duplicates(monkeypatch):
    def _make_stub_snapshot(address: str, index: int) -> YearnV3StrategySnapshot:
        return YearnV3StrategySnapshot(
            address=address,
            vault_address=VAULT_ADDRESS,
            block_number=BLOCK_NUMBER,
            name=f"Strategy {index}",
            symbol=f"S{index}",
            decimals=6,
            asset_address=USDC_ADDRESS,
            total_assets=100,
            total_supply=100,
            params=YearnV3StrategyParams(1, 1, 100, 1000),
            position=ERC4626PositionSnapshot(
                vault_address=address,
                owner=VAULT_ADDRESS,
                block_number=BLOCK_NUMBER,
                shares=100,
                assets_value=100,
                max_withdraw=100,
                max_redeem=100,
            ),
        )

    call_count = 0

    async def _fake_inspect(
        w3, vault_address: str, strategy_address: str, block_number: int
    ) -> YearnV3StrategySnapshot:
        nonlocal call_count
        call_count += 1
        assert vault_address == VAULT_ADDRESS
        assert block_number == BLOCK_NUMBER
        return _make_stub_snapshot(strategy_address, call_count)

    monkeypatch.setattr(
        "exitdrill.protocols.yearn_v3.inspector.inspect_yearn_v3_strategy",
        _fake_inspect,
    )

    mock_w3 = MagicMock()
    results = await inspect_yearn_v3_strategies(
        mock_w3,
        VAULT_ADDRESS.lower(),
        [STRATEGY_1.lower(), STRATEGY_2.lower(), STRATEGY_1.lower()],
        BLOCK_NUMBER,
    )

    assert isinstance(results, tuple)
    assert len(results) == 3
    assert [snapshot.address for snapshot in results] == [
        STRATEGY_1,
        STRATEGY_2,
        STRATEGY_1,
    ]


@pytest.mark.asyncio
async def test_inspect_yearn_v3_strategies_respects_max_concurrency_and_order(
    monkeypatch,
):
    strategy_3 = "0x000000000000000000000000000000000000bEEF"
    strategy_4 = "0x000000000000000000000000000000000000cafE"
    strategies = [STRATEGY_1, STRATEGY_2, strategy_3, strategy_4]
    yield_ticks = {STRATEGY_1: 4, STRATEGY_2: 1, strategy_3: 2, strategy_4: 1}

    in_flight = 0
    peak_in_flight = 0

    async def _fake_inspect(
        w3, vault_address: str, strategy_address: str, block_number: int
    ) -> YearnV3StrategySnapshot:
        nonlocal in_flight, peak_in_flight
        in_flight += 1
        peak_in_flight = max(peak_in_flight, in_flight)
        try:
            for _ in range(yield_ticks[strategy_address]):
                await asyncio.sleep(0)
            return YearnV3StrategySnapshot(
                address=strategy_address,
                vault_address=vault_address,
                block_number=block_number,
                name=strategy_address,
                symbol="STRAT",
                decimals=6,
                asset_address=USDC_ADDRESS,
                total_assets=100,
                total_supply=100,
                params=YearnV3StrategyParams(1, 1, 100, 1000),
                position=ERC4626PositionSnapshot(
                    vault_address=strategy_address,
                    owner=vault_address,
                    block_number=block_number,
                    shares=100,
                    assets_value=100,
                    max_withdraw=100,
                    max_redeem=100,
                ),
            )
        finally:
            in_flight -= 1

    monkeypatch.setattr(
        "exitdrill.protocols.yearn_v3.inspector.inspect_yearn_v3_strategy",
        _fake_inspect,
    )

    mock_w3 = MagicMock()
    results = await inspect_yearn_v3_strategies(
        mock_w3,
        VAULT_ADDRESS,
        strategies,
        BLOCK_NUMBER,
        max_concurrency=2,
    )

    assert peak_in_flight == 2
    assert [snapshot.address for snapshot in results] == strategies


@pytest.mark.parametrize(
    "bad_max_concurrency",
    [0, -1, True, False, 1.5, "2"],
    ids=["zero", "negative", "true", "false", "float", "str"],
)
@pytest.mark.asyncio
async def test_inspect_yearn_v3_strategies_rejects_invalid_max_concurrency(
    bad_max_concurrency,
):
    mock_w3 = MagicMock()

    with pytest.raises(ValidationError, match="max_concurrency"):
        await inspect_yearn_v3_strategies(
            mock_w3,
            VAULT_ADDRESS,
            [STRATEGY_1],
            BLOCK_NUMBER,
            max_concurrency=bad_max_concurrency,
        )

    mock_w3.eth.contract.assert_not_called()


@pytest.mark.asyncio
async def test_inspect_yearn_v3_strategies_fail_fast_on_string_or_bad_address():
    mock_w3 = MagicMock()

    with pytest.raises(ValidationError, match="not a string or bytes"):
        await inspect_yearn_v3_strategies(
            mock_w3, VAULT_ADDRESS, STRATEGY_1, BLOCK_NUMBER
        )

    with pytest.raises(ValidationError):
        await inspect_yearn_v3_strategies(
            mock_w3,
            VAULT_ADDRESS,
            [STRATEGY_1, "not-an-address"],
            BLOCK_NUMBER,
        )

    mock_w3.eth.contract.assert_not_called()


def test_yearn_v3_strategy_discovery_immutability_slots_and_hashability():
    discovery = YearnV3StrategyDiscovery(
        vault_address=VAULT_ADDRESS,
        block_number=BLOCK_NUMBER,
        from_block=24_271_831,
        default_queue=(STRATEGY_1,),
        active_strategies=(STRATEGY_1, STRATEGY_2),
        revoked_strategies=(),
        off_queue_active_strategies=(STRATEGY_2,),
        inactive_queue_strategies=(),
    )
    duplicate = YearnV3StrategyDiscovery(
        vault_address=VAULT_ADDRESS,
        block_number=BLOCK_NUMBER,
        from_block=24_271_831,
        default_queue=(STRATEGY_1,),
        active_strategies=(STRATEGY_1, STRATEGY_2),
        revoked_strategies=(),
        off_queue_active_strategies=(STRATEGY_2,),
        inactive_queue_strategies=(),
    )

    with pytest.raises(FrozenInstanceError):
        discovery.from_block = 0

    assert not hasattr(discovery, "__dict__")
    assert discovery == duplicate
    assert discovery is not duplicate
    assert hash(discovery) == hash(duplicate)
    assert isinstance(discovery.default_queue, tuple)
    assert isinstance(discovery.active_strategies, tuple)
    assert isinstance(discovery.off_queue_active_strategies, tuple)


def test_yearn_v3_liquidity_models_immutability_slots_hashability_and_reconciled():
    vault_snapshot = _make_sample_snapshot()
    strategy_snapshot = YearnV3StrategySnapshot(
        address=STRATEGY_1,
        vault_address=VAULT_ADDRESS,
        block_number=BLOCK_NUMBER,
        name="Aave V3 USDC Lender",
        symbol="ysUSDC-Aave",
        decimals=6,
        asset_address=USDC_ADDRESS,
        total_assets=1_000_000_000_000,
        total_supply=950_000_000_000,
        params=YearnV3StrategyParams(
            activation=1_700_000_000,
            last_report=1_700_010_000,
            current_debt=731_048_220_403,
            max_debt=2**256 - 1,
        ),
        position=ERC4626PositionSnapshot(
            vault_address=STRATEGY_1,
            owner=VAULT_ADDRESS,
            block_number=BLOCK_NUMBER,
            shares=700_000_000_000,
            assets_value=731_500_000_000,
            max_withdraw=731_500_000_000,
            max_redeem=700_000_000_000,
        ),
    )
    strat_liq = YearnV3StrategyLiquidity(
        strategy=strategy_snapshot,
        in_default_queue=True,
        queue_index=0,
        estimated_withdrawable=731_048_220_403,
        locked_debt=0,
        unrealized_pnl=451_779_597,
        withdrawable_debt_ratio_bps=10_000,
        debt_limit_utilization_bps=0,
        vault_share_of_strategy_bps=7_315,
    )
    report = YearnV3LiquidityReport(
        vault=vault_snapshot,
        discovery=None,
        strategies=(strat_liq,),
        queue_strategies=(strat_liq,),
        off_queue_strategies=(),
        total_assets=vault_snapshot.vault.total_assets,
        total_idle=0,
        total_debt=vault_snapshot.total_debt,
        discovered_debt=731_048_220_403,
        unaccounted_debt=vault_snapshot.total_debt - 731_048_220_403,
        vault_accounting_gap=0,
        queue_debt=731_048_220_403,
        queue_estimated_withdrawable=731_048_220_403,
        queue_locked_debt=0,
        off_queue_debt=0,
        off_queue_estimated_withdrawable=0,
        off_queue_locked_debt=0,
        default_path_estimated_liquidity=731_048_220_403,
        total_estimated_withdrawable=731_048_220_403,
        total_locked_debt=0,
        total_unrealized_pnl=451_779_597,
        idle_ratio_bps=0,
        default_path_coverage_bps=630,
        total_coverage_bps=630,
        off_queue_debt_ratio_bps=0,
        duplicate_queue_strategies=(),
        missing_queue_strategies=(STRATEGY_2,),
        asset_mismatch_strategies=(),
        inactive_strategies_with_debt=(),
        risk_flags=(
            LiquidityRiskFlag.ZERO_IDLE,
            LiquidityRiskFlag.UNACCOUNTED_DEBT,
            LiquidityRiskFlag.MISSING_QUEUE_STRATEGY,
        ),
    )

    with pytest.raises(FrozenInstanceError):
        strat_liq.locked_debt = 1
    with pytest.raises(FrozenInstanceError):
        report.total_idle = 1

    assert not hasattr(strat_liq, "__dict__")
    assert not hasattr(report, "__dict__")
    assert hash(report) == hash(report)
    assert report.is_debt_reconciled is False
    assert LiquidityRiskFlag.ZERO_IDLE == "zero_idle"
