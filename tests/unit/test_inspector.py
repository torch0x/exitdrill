import asyncio
from collections.abc import Callable
from unittest.mock import AsyncMock, MagicMock

import pytest
from hexbytes import HexBytes
from web3.exceptions import BadFunctionCallOutput, BlockNotFound, ContractLogicError

from exitdrill.abi.erc20 import ERC20_ABI
from exitdrill.abi.erc4626 import ERC4626_ABI
from exitdrill.exceptions import (
    BlockNotFoundError,
    ContractCallError,
    ContractNotFoundError,
    ValidationError,
)
from exitdrill.inspector import (
    inspect_erc4626_position,
    inspect_erc4626_vault,
    inspect_token,
)
from exitdrill.models import (
    BlockContext,
    ERC4626PositionSnapshot,
    TokenMetadata,
    VaultSnapshot,
)
from exitdrill.validation import ZERO_ADDRESS

BLOCK_NUMBER = 26_177_300
BLOCK_HASH = "0x" + "ab" * 32
BLOCK_TIMESTAMP = 1_700_000_000

VAULT_ADDRESS = "0x696d02Db93291651ED510704c9b286841d506987"
USDC_ADDRESS = "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48"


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


@pytest.mark.asyncio
async def test_inspect_token_success():
    token_calls = {
        "name": AsyncMock(return_value="USD Coin"),
        "symbol": AsyncMock(return_value="USDC"),
        "decimals": AsyncMock(return_value=6),
    }
    token_contract = _make_contract_mock(token_calls)

    mock_w3 = MagicMock()
    mock_w3.eth.contract.return_value = token_contract

    result = await inspect_token(mock_w3, USDC_ADDRESS.lower(), BLOCK_NUMBER)

    assert result == TokenMetadata(
        address=USDC_ADDRESS,
        name="USD Coin",
        symbol="USDC",
        decimals=6,
    )
    mock_w3.eth.contract.assert_called_once_with(
        address=USDC_ADDRESS,
        abi=ERC20_ABI,
    )
    for call_mock in token_calls.values():
        call_mock.assert_awaited_once_with(block_identifier=BLOCK_NUMBER)


@pytest.mark.asyncio
async def test_inspect_token_runs_calls_concurrently():
    started: list[str] = []
    all_started = asyncio.Event()

    token_calls = {
        "name": _make_barrier_call(
            expected_concurrent=3,
            started=started,
            all_started=all_started,
            label="name",
            result="USD Coin",
        ),
        "symbol": _make_barrier_call(
            expected_concurrent=3,
            started=started,
            all_started=all_started,
            label="symbol",
            result="USDC",
        ),
        "decimals": _make_barrier_call(
            expected_concurrent=3,
            started=started,
            all_started=all_started,
            label="decimals",
            result=6,
        ),
    }

    mock_w3 = MagicMock()
    mock_w3.eth.contract.return_value = _make_contract_mock(token_calls)

    result = await inspect_token(mock_w3, USDC_ADDRESS, BLOCK_NUMBER)

    assert result == TokenMetadata(
        address=USDC_ADDRESS,
        name="USD Coin",
        symbol="USDC",
        decimals=6,
    )
    assert set(started) == {"name", "symbol", "decimals"}


@pytest.mark.parametrize(
    "invalid_block_number",
    [-1, True, False, 1.5, "100"],
)
@pytest.mark.asyncio
async def test_inspect_token_rejects_invalid_block_number(invalid_block_number):
    mock_w3 = MagicMock()

    with pytest.raises(ValueError, match="block_number must be a non-negative integer"):
        await inspect_token(mock_w3, USDC_ADDRESS, invalid_block_number)

    mock_w3.eth.contract.assert_not_called()


@pytest.mark.parametrize(
    "invalid_address",
    ["", "not-an-address", "0x1234"],
)
@pytest.mark.asyncio
async def test_inspect_token_rejects_invalid_address(invalid_address):
    mock_w3 = MagicMock()

    with pytest.raises(ValueError):
        await inspect_token(mock_w3, invalid_address, BLOCK_NUMBER)

    mock_w3.eth.contract.assert_not_called()


@pytest.mark.asyncio
async def test_inspect_erc4626_vault_success():
    vault_calls = {
        "name": AsyncMock(return_value="USD yVault"),
        "symbol": AsyncMock(return_value="yvUSDC"),
        "decimals": AsyncMock(return_value=6),
        "asset": AsyncMock(return_value=USDC_ADDRESS.lower()),
        "totalAssets": AsyncMock(return_value=11_601_729_696_164),
        "totalSupply": AsyncMock(return_value=10_500_000_000_000),
    }
    token_calls = {
        "name": AsyncMock(return_value="USD Coin"),
        "symbol": AsyncMock(return_value="USDC"),
        "decimals": AsyncMock(return_value=6),
    }
    vault_contract = _make_contract_mock(vault_calls)
    token_contract = _make_contract_mock(token_calls)

    def _contract_dispatch(*, address: str, abi: list[dict]):
        if address == VAULT_ADDRESS and abi == ERC4626_ABI:
            return vault_contract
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

    result = await inspect_erc4626_vault(mock_w3, VAULT_ADDRESS.lower(), BLOCK_NUMBER)

    assert result == VaultSnapshot(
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
    )
    assert type(result.total_assets) is int
    assert type(result.total_supply) is int
    assert type(result.decimals) is int

    mock_w3.eth.get_block.assert_awaited_once_with(
        block_identifier=BLOCK_NUMBER,
        full_transactions=False,
    )
    for call_mock in (*vault_calls.values(), *token_calls.values()):
        call_mock.assert_awaited_once_with(block_identifier=BLOCK_NUMBER)


@pytest.mark.asyncio
async def test_inspect_erc4626_vault_executes_in_two_concurrent_waves():
    wave1_started: list[str] = []
    wave1_completed: list[str] = []
    wave1_all_started = asyncio.Event()

    wave2_started: list[str] = []
    wave2_all_started = asyncio.Event()

    async def _mock_get_block(*, block_identifier: int, full_transactions: bool):
        assert block_identifier == BLOCK_NUMBER
        assert full_transactions is False
        wave1_started.append("block")
        if len(wave1_started) == 7:
            wave1_all_started.set()
        await asyncio.wait_for(wave1_all_started.wait(), timeout=1.0)
        wave1_completed.append("block")
        return {
            "number": BLOCK_NUMBER,
            "hash": HexBytes(BLOCK_HASH),
            "timestamp": BLOCK_TIMESTAMP,
        }

    vault_calls = {
        "name": _make_barrier_call(
            expected_concurrent=7,
            started=wave1_started,
            completed=wave1_completed,
            all_started=wave1_all_started,
            label="vault.name",
            result="USD yVault",
        ),
        "symbol": _make_barrier_call(
            expected_concurrent=7,
            started=wave1_started,
            completed=wave1_completed,
            all_started=wave1_all_started,
            label="vault.symbol",
            result="yvUSDC",
        ),
        "decimals": _make_barrier_call(
            expected_concurrent=7,
            started=wave1_started,
            completed=wave1_completed,
            all_started=wave1_all_started,
            label="vault.decimals",
            result=6,
        ),
        "asset": _make_barrier_call(
            expected_concurrent=7,
            started=wave1_started,
            completed=wave1_completed,
            all_started=wave1_all_started,
            label="vault.asset",
            result=USDC_ADDRESS,
        ),
        "totalAssets": _make_barrier_call(
            expected_concurrent=7,
            started=wave1_started,
            completed=wave1_completed,
            all_started=wave1_all_started,
            label="vault.totalAssets",
            result=11_601_729_696_164,
        ),
        "totalSupply": _make_barrier_call(
            expected_concurrent=7,
            started=wave1_started,
            completed=wave1_completed,
            all_started=wave1_all_started,
            label="vault.totalSupply",
            result=10_500_000_000_000,
        ),
    }

    def _assert_wave1_finished() -> None:
        assert len(wave1_completed) == 7

    token_calls = {
        "name": _make_barrier_call(
            expected_concurrent=3,
            started=wave2_started,
            all_started=wave2_all_started,
            label="token.name",
            result="USD Coin",
            before_start=_assert_wave1_finished,
        ),
        "symbol": _make_barrier_call(
            expected_concurrent=3,
            started=wave2_started,
            all_started=wave2_all_started,
            label="token.symbol",
            result="USDC",
            before_start=_assert_wave1_finished,
        ),
        "decimals": _make_barrier_call(
            expected_concurrent=3,
            started=wave2_started,
            all_started=wave2_all_started,
            label="token.decimals",
            result=6,
            before_start=_assert_wave1_finished,
        ),
    }

    vault_contract = _make_contract_mock(vault_calls)
    token_contract = _make_contract_mock(token_calls)

    mock_w3 = MagicMock()
    mock_w3.eth.get_block = AsyncMock(side_effect=_mock_get_block)
    mock_w3.eth.contract.side_effect = lambda *, address, abi: (
        vault_contract if address == VAULT_ADDRESS else token_contract
    )

    result = await inspect_erc4626_vault(mock_w3, VAULT_ADDRESS, BLOCK_NUMBER)

    assert result.address == VAULT_ADDRESS
    assert result.asset.address == USDC_ADDRESS
    assert len(wave1_started) == 7
    assert len(wave1_completed) == 7
    assert set(wave2_started) == {"token.name", "token.symbol", "token.decimals"}


@pytest.mark.parametrize(
    "invalid_block_number",
    [-1, True, False, 1.5, "100"],
)
@pytest.mark.asyncio
async def test_inspect_erc4626_vault_rejects_invalid_block_number(invalid_block_number):
    mock_w3 = MagicMock()

    with pytest.raises(ValueError, match="block_number must be a non-negative integer"):
        await inspect_erc4626_vault(mock_w3, VAULT_ADDRESS, invalid_block_number)

    mock_w3.eth.get_block.assert_not_called()
    mock_w3.eth.contract.assert_not_called()


@pytest.mark.parametrize(
    "invalid_address",
    ["", "not-an-address", "0x1234"],
)
@pytest.mark.asyncio
async def test_inspect_erc4626_vault_rejects_invalid_address(invalid_address):
    mock_w3 = MagicMock()

    with pytest.raises(ValueError):
        await inspect_erc4626_vault(mock_w3, invalid_address, BLOCK_NUMBER)

    mock_w3.eth.get_block.assert_not_called()
    mock_w3.eth.contract.assert_not_called()


@pytest.mark.asyncio
async def test_inspect_erc4626_vault_propagates_wave1_error_without_running_wave2():
    error = RuntimeError("RPC call failed")
    vault_calls = {
        "name": AsyncMock(return_value="USD yVault"),
        "symbol": AsyncMock(return_value="yvUSDC"),
        "decimals": AsyncMock(return_value=6),
        "asset": AsyncMock(return_value=USDC_ADDRESS),
        "totalAssets": AsyncMock(side_effect=error),
        "totalSupply": AsyncMock(return_value=10_500_000_000_000),
    }

    mock_w3 = MagicMock()
    mock_w3.eth.get_block = AsyncMock(
        return_value={
            "number": BLOCK_NUMBER,
            "hash": HexBytes(BLOCK_HASH),
            "timestamp": BLOCK_TIMESTAMP,
        }
    )
    mock_w3.eth.contract.return_value = _make_contract_mock(vault_calls)

    with pytest.raises(RuntimeError) as exc_info:
        await inspect_erc4626_vault(mock_w3, VAULT_ADDRESS, BLOCK_NUMBER)

    assert exc_info.value is error
    mock_w3.eth.contract.assert_called_once_with(
        address=VAULT_ADDRESS,
        abi=ERC4626_ABI,
    )


@pytest.mark.asyncio
async def test_inspect_token_raises_contract_not_found_on_empty_code():
    token_calls = {
        "name": AsyncMock(side_effect=BadFunctionCallOutput("empty output")),
        "symbol": AsyncMock(side_effect=BadFunctionCallOutput("empty output")),
        "decimals": AsyncMock(side_effect=BadFunctionCallOutput("empty output")),
    }
    mock_w3 = MagicMock()
    mock_w3.eth.contract.return_value = _make_contract_mock(token_calls)
    mock_w3.eth.get_code = AsyncMock(return_value=HexBytes("0x"))

    with pytest.raises(ContractNotFoundError, match=USDC_ADDRESS):
        await inspect_token(mock_w3, USDC_ADDRESS, BLOCK_NUMBER)

    mock_w3.eth.get_code.assert_awaited_once_with(
        USDC_ADDRESS,
        block_identifier=BLOCK_NUMBER,
    )


@pytest.mark.asyncio
async def test_inspect_token_raises_contract_call_error_when_code_exists():
    token_calls = {
        "name": AsyncMock(return_value="USD Coin"),
        "symbol": AsyncMock(side_effect=BadFunctionCallOutput("bad ABI output")),
        "decimals": AsyncMock(return_value=6),
    }
    mock_w3 = MagicMock()
    mock_w3.eth.contract.return_value = _make_contract_mock(token_calls)
    mock_w3.eth.get_code = AsyncMock(return_value=HexBytes("0x60806040"))

    with pytest.raises(ContractCallError) as exc_info:
        await inspect_token(mock_w3, USDC_ADDRESS, BLOCK_NUMBER)

    assert exc_info.value.address == USDC_ADDRESS
    assert exc_info.value.function_name == "symbol"
    assert exc_info.value.block_number == BLOCK_NUMBER
    mock_w3.eth.get_code.assert_awaited_once_with(
        USDC_ADDRESS,
        block_identifier=BLOCK_NUMBER,
    )


@pytest.mark.asyncio
async def test_inspect_token_raises_contract_call_error_on_revert_without_get_code():
    token_calls = {
        "name": AsyncMock(return_value="USD Coin"),
        "symbol": AsyncMock(side_effect=ContractLogicError("execution reverted")),
        "decimals": AsyncMock(return_value=6),
    }
    mock_w3 = MagicMock()
    mock_w3.eth.contract.return_value = _make_contract_mock(token_calls)
    mock_w3.eth.get_code = AsyncMock()

    with pytest.raises(ContractCallError) as exc_info:
        await inspect_token(mock_w3, USDC_ADDRESS, BLOCK_NUMBER)

    assert exc_info.value.function_name == "symbol"
    mock_w3.eth.get_code.assert_not_called()


@pytest.mark.asyncio
async def test_inspect_token_rejects_zero_address_and_invalid_decoded_fields():
    mock_w3 = MagicMock()
    with pytest.raises(ValidationError, match="Zero address is not allowed"):
        await inspect_token(mock_w3, ZERO_ADDRESS, BLOCK_NUMBER)
    mock_w3.eth.contract.assert_not_called()

    bad_token_calls = {
        "name": AsyncMock(return_value="USD Coin"),
        "symbol": AsyncMock(return_value="USDC"),
        "decimals": AsyncMock(return_value=256),
    }
    mock_w3.eth.contract.return_value = _make_contract_mock(bad_token_calls)
    with pytest.raises(ValidationError, match="decimals must be an integer"):
        await inspect_token(mock_w3, USDC_ADDRESS, BLOCK_NUMBER)


@pytest.mark.asyncio
async def test_inspect_erc4626_vault_raises_contract_not_found_on_eoa_with_single_get_code():
    vault_calls = {
        method: AsyncMock(side_effect=BadFunctionCallOutput("empty output"))
        for method in (
            "name",
            "symbol",
            "decimals",
            "asset",
            "totalAssets",
            "totalSupply",
        )
    }
    mock_w3 = MagicMock()
    mock_w3.eth.get_block = AsyncMock(
        return_value={
            "number": BLOCK_NUMBER,
            "hash": HexBytes(BLOCK_HASH),
            "timestamp": BLOCK_TIMESTAMP,
        }
    )
    mock_w3.eth.contract.return_value = _make_contract_mock(vault_calls)
    mock_w3.eth.get_code = AsyncMock(return_value=HexBytes("0x"))

    with pytest.raises(ContractNotFoundError, match=VAULT_ADDRESS):
        await inspect_erc4626_vault(mock_w3, VAULT_ADDRESS, BLOCK_NUMBER)

    mock_w3.eth.get_code.assert_awaited_once_with(
        VAULT_ADDRESS,
        block_identifier=BLOCK_NUMBER,
    )
    mock_w3.eth.contract.assert_called_once_with(
        address=VAULT_ADDRESS,
        abi=ERC4626_ABI,
    )


@pytest.mark.asyncio
async def test_inspect_erc4626_vault_raises_contract_call_error_on_revert_without_get_code():
    vault_calls = {
        "name": AsyncMock(return_value="USD Coin"),
        "symbol": AsyncMock(return_value="USDC"),
        "decimals": AsyncMock(return_value=6),
        "asset": AsyncMock(side_effect=ContractLogicError("execution reverted")),
        "totalAssets": AsyncMock(side_effect=ContractLogicError("execution reverted")),
        "totalSupply": AsyncMock(return_value=1_000_000),
    }
    mock_w3 = MagicMock()
    mock_w3.eth.get_block = AsyncMock(
        return_value={
            "number": BLOCK_NUMBER,
            "hash": HexBytes(BLOCK_HASH),
            "timestamp": BLOCK_TIMESTAMP,
        }
    )
    mock_w3.eth.contract.return_value = _make_contract_mock(vault_calls)
    mock_w3.eth.get_code = AsyncMock()

    with pytest.raises(ContractCallError) as exc_info:
        await inspect_erc4626_vault(mock_w3, VAULT_ADDRESS, BLOCK_NUMBER)

    assert exc_info.value.address == VAULT_ADDRESS
    assert exc_info.value.function_name == "asset"
    mock_w3.eth.get_code.assert_not_called()
    mock_w3.eth.contract.assert_called_once_with(
        address=VAULT_ADDRESS,
        abi=ERC4626_ABI,
    )


@pytest.mark.asyncio
async def test_inspect_erc4626_vault_rejects_zero_asset_address_before_wave2():
    vault_calls = {
        "name": AsyncMock(return_value="Broken Vault"),
        "symbol": AsyncMock(return_value="BRK"),
        "decimals": AsyncMock(return_value=6),
        "asset": AsyncMock(return_value=ZERO_ADDRESS),
        "totalAssets": AsyncMock(return_value=100),
        "totalSupply": AsyncMock(return_value=100),
    }
    mock_w3 = MagicMock()
    mock_w3.eth.get_block = AsyncMock(
        return_value={
            "number": BLOCK_NUMBER,
            "hash": HexBytes(BLOCK_HASH),
            "timestamp": BLOCK_TIMESTAMP,
        }
    )
    mock_w3.eth.contract.return_value = _make_contract_mock(vault_calls)

    with pytest.raises(ValidationError, match="Zero address is not allowed"):
        await inspect_erc4626_vault(mock_w3, VAULT_ADDRESS, BLOCK_NUMBER)

    mock_w3.eth.contract.assert_called_once_with(
        address=VAULT_ADDRESS,
        abi=ERC4626_ABI,
    )


@pytest.mark.asyncio
async def test_inspect_token_handles_zero_decimals_and_empty_metadata_strings():
    token_calls = {
        "name": AsyncMock(return_value=""),
        "symbol": AsyncMock(return_value=""),
        "decimals": AsyncMock(return_value=0),
    }
    mock_w3 = MagicMock()
    mock_w3.eth.contract.return_value = _make_contract_mock(token_calls)

    result = await inspect_token(mock_w3, USDC_ADDRESS, BLOCK_NUMBER)

    assert result == TokenMetadata(
        address=USDC_ADDRESS,
        name="",
        symbol="",
        decimals=0,
    )


@pytest.mark.parametrize(
    "bad_field, bad_value",
    [("name", b"USDC"), ("symbol", None)],
    ids=["bytes_name", "none_symbol"],
)
@pytest.mark.asyncio
async def test_inspect_token_rejects_non_string_name_or_symbol(bad_field, bad_value):
    token_calls = {
        "name": AsyncMock(return_value="USD Coin"),
        "symbol": AsyncMock(return_value="USDC"),
        "decimals": AsyncMock(return_value=6),
    }
    token_calls[bad_field] = AsyncMock(return_value=bad_value)
    mock_w3 = MagicMock()
    mock_w3.eth.contract.return_value = _make_contract_mock(token_calls)

    with pytest.raises(ValidationError, match="name/symbol must be strings"):
        await inspect_token(mock_w3, USDC_ADDRESS, BLOCK_NUMBER)


@pytest.mark.asyncio
async def test_inspect_erc4626_vault_handles_zero_total_assets_and_supply():
    vault_calls = {
        "name": AsyncMock(return_value="Empty Vault"),
        "symbol": AsyncMock(return_value="empVLT"),
        "decimals": AsyncMock(return_value=18),
        "asset": AsyncMock(return_value=USDC_ADDRESS),
        "totalAssets": AsyncMock(return_value=0),
        "totalSupply": AsyncMock(return_value=0),
    }
    token_calls = {
        "name": AsyncMock(return_value="USD Coin"),
        "symbol": AsyncMock(return_value="USDC"),
        "decimals": AsyncMock(return_value=6),
    }
    vault_contract = _make_contract_mock(vault_calls)
    token_contract = _make_contract_mock(token_calls)

    mock_w3 = MagicMock()
    mock_w3.eth.get_block = AsyncMock(
        return_value={
            "number": BLOCK_NUMBER,
            "hash": HexBytes(BLOCK_HASH),
            "timestamp": BLOCK_TIMESTAMP,
        }
    )
    mock_w3.eth.contract.side_effect = lambda *, address, abi: (
        vault_contract if abi == ERC4626_ABI else token_contract
    )

    result = await inspect_erc4626_vault(mock_w3, VAULT_ADDRESS, BLOCK_NUMBER)

    assert result.total_assets == 0
    assert result.total_supply == 0
    assert result.decimals == 18


@pytest.mark.parametrize(
    "bad_field, bad_value, match",
    [
        ("name", None, "name/symbol must be strings"),
        ("symbol", b"yvUSDC", "name/symbol must be strings"),
        ("decimals", True, "decimals must be an integer"),
        ("totalAssets", -1, "total_assets must be a non-negative integer"),
        ("totalSupply", False, "total_supply must be a non-negative integer"),
    ],
    ids=[
        "none_name",
        "bytes_symbol",
        "bool_decimals",
        "negative_total_assets",
        "bool_total_supply",
    ],
)
@pytest.mark.asyncio
async def test_inspect_erc4626_vault_rejects_invalid_wave1_decoded_fields_before_wave2(
    bad_field, bad_value, match
):
    vault_calls = {
        "name": AsyncMock(return_value="USD yVault"),
        "symbol": AsyncMock(return_value="yvUSDC"),
        "decimals": AsyncMock(return_value=6),
        "asset": AsyncMock(return_value=USDC_ADDRESS),
        "totalAssets": AsyncMock(return_value=1_000),
        "totalSupply": AsyncMock(return_value=1_000),
    }
    vault_calls[bad_field] = AsyncMock(return_value=bad_value)

    mock_w3 = MagicMock()
    mock_w3.eth.get_block = AsyncMock(
        return_value={
            "number": BLOCK_NUMBER,
            "hash": HexBytes(BLOCK_HASH),
            "timestamp": BLOCK_TIMESTAMP,
        }
    )
    mock_w3.eth.contract.return_value = _make_contract_mock(vault_calls)

    with pytest.raises(ValidationError, match=match):
        await inspect_erc4626_vault(mock_w3, VAULT_ADDRESS, BLOCK_NUMBER)

    mock_w3.eth.contract.assert_called_once_with(
        address=VAULT_ADDRESS,
        abi=ERC4626_ABI,
    )


@pytest.mark.asyncio
async def test_inspect_erc4626_vault_wave2_eoa_asset_raises_contract_not_found_for_asset():
    vault_calls = {
        "name": AsyncMock(return_value="USD yVault"),
        "symbol": AsyncMock(return_value="yvUSDC"),
        "decimals": AsyncMock(return_value=6),
        "asset": AsyncMock(return_value=USDC_ADDRESS),
        "totalAssets": AsyncMock(return_value=1_000),
        "totalSupply": AsyncMock(return_value=1_000),
    }
    token_calls = {
        "name": AsyncMock(side_effect=BadFunctionCallOutput("empty output")),
        "symbol": AsyncMock(side_effect=BadFunctionCallOutput("empty output")),
        "decimals": AsyncMock(side_effect=BadFunctionCallOutput("empty output")),
    }
    vault_contract = _make_contract_mock(vault_calls)
    token_contract = _make_contract_mock(token_calls)

    mock_w3 = MagicMock()
    mock_w3.eth.get_block = AsyncMock(
        return_value={
            "number": BLOCK_NUMBER,
            "hash": HexBytes(BLOCK_HASH),
            "timestamp": BLOCK_TIMESTAMP,
        }
    )
    mock_w3.eth.get_code = AsyncMock(return_value=HexBytes("0x"))
    mock_w3.eth.contract.side_effect = lambda *, address, abi: (
        vault_contract if abi == ERC4626_ABI else token_contract
    )

    with pytest.raises(ContractNotFoundError, match=USDC_ADDRESS):
        await inspect_erc4626_vault(mock_w3, VAULT_ADDRESS, BLOCK_NUMBER)

    mock_w3.eth.get_code.assert_awaited_once_with(
        USDC_ADDRESS,
        block_identifier=BLOCK_NUMBER,
    )


@pytest.mark.asyncio
async def test_inspect_erc4626_vault_propagates_block_not_found_without_get_code_or_wave2():
    vault_calls = {
        "name": AsyncMock(return_value="USD yVault"),
        "symbol": AsyncMock(return_value="yvUSDC"),
        "decimals": AsyncMock(return_value=6),
        "asset": AsyncMock(return_value=USDC_ADDRESS),
        "totalAssets": AsyncMock(return_value=1_000),
        "totalSupply": AsyncMock(return_value=1_000),
    }
    mock_w3 = MagicMock()
    mock_w3.eth.get_block = AsyncMock(side_effect=BlockNotFound("not found"))
    mock_w3.eth.get_code = AsyncMock()
    mock_w3.eth.contract.return_value = _make_contract_mock(vault_calls)

    with pytest.raises(BlockNotFoundError):
        await inspect_erc4626_vault(mock_w3, VAULT_ADDRESS, BLOCK_NUMBER)

    mock_w3.eth.get_code.assert_not_called()
    mock_w3.eth.contract.assert_called_once_with(
        address=VAULT_ADDRESS,
        abi=ERC4626_ABI,
    )


@pytest.mark.asyncio
async def test_inspect_erc4626_position_success():
    owner_address = "0xdA2f1B3CBa732d779cfF56f0cF9d3Bc8AEA6Cd8D"
    position_calls = {
        "balanceOf": AsyncMock(return_value=700_000_000_000),
        "maxWithdraw": AsyncMock(return_value=731_048_220_403),
        "maxRedeem": AsyncMock(return_value=700_000_000_000),
        "convertToAssets": AsyncMock(return_value=731_048_220_403),
    }
    vault_contract = _make_contract_mock(position_calls)
    mock_w3 = MagicMock()
    mock_w3.eth.contract.return_value = vault_contract

    result = await inspect_erc4626_position(
        mock_w3,
        VAULT_ADDRESS.lower(),
        owner_address.lower(),
        BLOCK_NUMBER,
    )

    assert result == ERC4626PositionSnapshot(
        vault_address=VAULT_ADDRESS,
        owner=owner_address,
        block_number=BLOCK_NUMBER,
        shares=700_000_000_000,
        assets_value=731_048_220_403,
        max_withdraw=731_048_220_403,
        max_redeem=700_000_000_000,
    )
    mock_w3.eth.contract.assert_called_once_with(
        address=VAULT_ADDRESS,
        abi=ERC4626_ABI,
    )
    vault_contract.functions.balanceOf.assert_called_once_with(owner_address)
    vault_contract.functions.maxWithdraw.assert_called_once_with(owner_address)
    vault_contract.functions.maxRedeem.assert_called_once_with(owner_address)
    vault_contract.functions.convertToAssets.assert_called_once_with(700_000_000_000)
    for call_mock in position_calls.values():
        call_mock.assert_awaited_once_with(block_identifier=BLOCK_NUMBER)


@pytest.mark.asyncio
async def test_inspect_erc4626_position_skips_wave2_when_shares_zero():
    owner_address = "0xdA2f1B3CBa732d779cfF56f0cF9d3Bc8AEA6Cd8D"
    position_calls = {
        "balanceOf": AsyncMock(return_value=0),
        "maxWithdraw": AsyncMock(return_value=0),
        "maxRedeem": AsyncMock(return_value=0),
        "convertToAssets": AsyncMock(return_value=999),
    }
    vault_contract = _make_contract_mock(position_calls)
    mock_w3 = MagicMock()
    mock_w3.eth.contract.return_value = vault_contract

    result = await inspect_erc4626_position(
        mock_w3,
        VAULT_ADDRESS,
        owner_address,
        BLOCK_NUMBER,
    )

    assert result == ERC4626PositionSnapshot(
        vault_address=VAULT_ADDRESS,
        owner=owner_address,
        block_number=BLOCK_NUMBER,
        shares=0,
        assets_value=0,
        max_withdraw=0,
        max_redeem=0,
    )
    vault_contract.functions.convertToAssets.assert_not_called()
    position_calls["convertToAssets"].assert_not_awaited()


@pytest.mark.asyncio
async def test_inspect_erc4626_position_executes_wave1_concurrently_before_wave2():
    owner_address = "0xdA2f1B3CBa732d779cfF56f0cF9d3Bc8AEA6Cd8D"
    wave1_started: list[str] = []
    wave1_completed: list[str] = []
    wave1_all_started = asyncio.Event()
    wave2_started: list[str] = []

    async def _convert_to_assets(*, block_identifier: int) -> int:
        assert block_identifier == BLOCK_NUMBER
        assert len(wave1_completed) == 3
        wave2_started.append("convertToAssets")
        return 731_048_220_403

    position_calls = {
        "balanceOf": _make_barrier_call(
            expected_concurrent=3,
            started=wave1_started,
            completed=wave1_completed,
            all_started=wave1_all_started,
            label="balanceOf",
            result=700_000_000_000,
        ),
        "maxWithdraw": _make_barrier_call(
            expected_concurrent=3,
            started=wave1_started,
            completed=wave1_completed,
            all_started=wave1_all_started,
            label="maxWithdraw",
            result=731_048_220_403,
        ),
        "maxRedeem": _make_barrier_call(
            expected_concurrent=3,
            started=wave1_started,
            completed=wave1_completed,
            all_started=wave1_all_started,
            label="maxRedeem",
            result=700_000_000_000,
        ),
        "convertToAssets": AsyncMock(side_effect=_convert_to_assets),
    }

    mock_w3 = MagicMock()
    mock_w3.eth.contract.return_value = _make_contract_mock(position_calls)

    result = await inspect_erc4626_position(
        mock_w3,
        VAULT_ADDRESS,
        owner_address,
        BLOCK_NUMBER,
    )

    assert result.assets_value == 731_048_220_403
    assert set(wave1_started) == {"balanceOf", "maxWithdraw", "maxRedeem"}
    assert len(wave1_completed) == 3
    assert wave2_started == ["convertToAssets"]


@pytest.mark.parametrize(
    "vault_addr, owner_addr, block_num",
    [
        (VAULT_ADDRESS, USDC_ADDRESS, -1),
        (VAULT_ADDRESS, USDC_ADDRESS, True),
        ("bad-vault", USDC_ADDRESS, BLOCK_NUMBER),
        (ZERO_ADDRESS, USDC_ADDRESS, BLOCK_NUMBER),
        (VAULT_ADDRESS, "bad-owner", BLOCK_NUMBER),
        (VAULT_ADDRESS, ZERO_ADDRESS, BLOCK_NUMBER),
    ],
    ids=[
        "negative_block",
        "bool_block",
        "invalid_vault",
        "zero_vault",
        "invalid_owner",
        "zero_owner",
    ],
)
@pytest.mark.asyncio
async def test_inspect_erc4626_position_rejects_invalid_inputs(
    vault_addr, owner_addr, block_num
):
    mock_w3 = MagicMock()

    with pytest.raises(ValidationError):
        await inspect_erc4626_position(mock_w3, vault_addr, owner_addr, block_num)

    mock_w3.eth.contract.assert_not_called()


@pytest.mark.asyncio
async def test_inspect_erc4626_position_raises_contract_not_found_on_eoa():
    position_calls = {
        method: AsyncMock(side_effect=BadFunctionCallOutput("empty output"))
        for method in ("balanceOf", "maxWithdraw", "maxRedeem")
    }
    mock_w3 = MagicMock()
    mock_w3.eth.contract.return_value = _make_contract_mock(position_calls)
    mock_w3.eth.get_code = AsyncMock(return_value=HexBytes("0x"))

    with pytest.raises(ContractNotFoundError, match=VAULT_ADDRESS):
        await inspect_erc4626_position(
            mock_w3, VAULT_ADDRESS, USDC_ADDRESS, BLOCK_NUMBER
        )

    mock_w3.eth.get_code.assert_awaited_once_with(
        VAULT_ADDRESS,
        block_identifier=BLOCK_NUMBER,
    )


@pytest.mark.asyncio
async def test_inspect_erc4626_position_raises_contract_call_error_on_wave1_and_wave2_revert():
    wave1_calls = {
        "balanceOf": AsyncMock(return_value=100),
        "maxWithdraw": AsyncMock(side_effect=ContractLogicError("execution reverted")),
        "maxRedeem": AsyncMock(return_value=100),
        "convertToAssets": AsyncMock(return_value=100),
    }
    wave1_contract = _make_contract_mock(wave1_calls)
    mock_w3 = MagicMock()
    mock_w3.eth.contract.return_value = wave1_contract
    mock_w3.eth.get_code = AsyncMock()

    with pytest.raises(ContractCallError) as exc_info:
        await inspect_erc4626_position(
            mock_w3, VAULT_ADDRESS, USDC_ADDRESS, BLOCK_NUMBER
        )

    assert exc_info.value.function_name == "maxWithdraw"
    mock_w3.eth.get_code.assert_not_called()
    wave1_contract.functions.convertToAssets.assert_not_called()

    wave2_calls = {
        "balanceOf": AsyncMock(return_value=100),
        "maxWithdraw": AsyncMock(return_value=100),
        "maxRedeem": AsyncMock(return_value=100),
        "convertToAssets": AsyncMock(
            side_effect=ContractLogicError("execution reverted")
        ),
    }
    mock_w3.eth.contract.return_value = _make_contract_mock(wave2_calls)

    with pytest.raises(ContractCallError) as exc_info_w2:
        await inspect_erc4626_position(
            mock_w3, VAULT_ADDRESS, USDC_ADDRESS, BLOCK_NUMBER
        )

    assert exc_info_w2.value.function_name == "convertToAssets"
    mock_w3.eth.get_code.assert_not_called()


@pytest.mark.parametrize(
    "bad_field, bad_value, match",
    [
        ("balanceOf", -1, "shares must be a non-negative integer"),
        ("maxWithdraw", True, "max_withdraw must be a non-negative integer"),
        ("maxRedeem", -5, "max_redeem must be a non-negative integer"),
        ("convertToAssets", False, "assets_value must be a non-negative integer"),
    ],
    ids=["negative_shares", "bool_max_withdraw", "negative_max_redeem", "bool_assets"],
)
@pytest.mark.asyncio
async def test_inspect_erc4626_position_rejects_invalid_decoded_fields(
    bad_field, bad_value, match
):
    position_calls = {
        "balanceOf": AsyncMock(return_value=100),
        "maxWithdraw": AsyncMock(return_value=100),
        "maxRedeem": AsyncMock(return_value=100),
        "convertToAssets": AsyncMock(return_value=100),
    }
    position_calls[bad_field] = AsyncMock(return_value=bad_value)
    mock_w3 = MagicMock()
    mock_w3.eth.contract.return_value = _make_contract_mock(position_calls)

    with pytest.raises(ValidationError, match=match):
        await inspect_erc4626_position(
            mock_w3, VAULT_ADDRESS, USDC_ADDRESS, BLOCK_NUMBER
        )
