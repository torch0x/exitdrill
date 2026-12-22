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
    YearnV3StrategyParams,
    YearnV3StrategySnapshot,
    YearnV3VaultSnapshot,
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
