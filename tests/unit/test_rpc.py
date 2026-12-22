import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest
from hexbytes import HexBytes
from web3.exceptions import BlockNotFound

from exitdrill.exceptions import BlockNotFoundError, ValidationError
from exitdrill.models import BlockContext
from exitdrill.rpc import (
    create_rpc_client,
    get_block_context,
    validate_block_number,
)


@pytest.fixture
def mocked_rpc(monkeypatch):
    mock_w3 = MagicMock()
    mock_w3.provider.disconnect = AsyncMock()
    mock_w3.is_connected = AsyncMock()

    monkeypatch.setattr(
        "exitdrill.rpc.AsyncWeb3",
        MagicMock(return_value=mock_w3),
    )

    mock_provider_constructor = MagicMock()

    monkeypatch.setattr(
        "exitdrill.rpc.AsyncHTTPProvider",
        mock_provider_constructor,
    )
    return mock_w3, mock_provider_constructor


@pytest.mark.asyncio
async def test_create_rpc_client_raises_when_unavailable(mocked_rpc):
    mock_w3, _ = mocked_rpc
    mock_w3.is_connected.return_value = False

    with pytest.raises(ConnectionError, match="RPC is not available."):
        await create_rpc_client("https://rpc.example.invalid")

    mock_w3.provider.disconnect.assert_awaited_once()
    mock_w3.is_connected.assert_awaited_once()


@pytest.mark.asyncio
async def test_create_rpc_client_success(mocked_rpc):
    mock_w3, mock_provider_constructor = mocked_rpc
    mock_w3.is_connected.return_value = True

    future = asyncio.get_running_loop().create_future()
    future.set_result(1)
    mock_w3.eth.chain_id = future

    result = await create_rpc_client("https://rpc.example.invalid")

    assert result is mock_w3
    mock_w3.is_connected.assert_awaited_once()
    mock_w3.provider.disconnect.assert_not_called()
    mock_provider_constructor.assert_called_once_with(
        "https://rpc.example.invalid", request_kwargs={"timeout": 10}
    )


@pytest.mark.asyncio
async def test_create_rpc_client_raises_when_wrong_network(mocked_rpc):
    mock_w3, _ = mocked_rpc
    mock_w3.is_connected.return_value = True

    mock_chain_id = 8453
    future = asyncio.get_running_loop().create_future()
    future.set_result(mock_chain_id)
    mock_w3.eth.chain_id = future

    with pytest.raises(
        ValueError,
        match=f"got chain ID {mock_chain_id}.",
    ):
        await create_rpc_client("https://rpc.example.invalid")

    mock_w3.provider.disconnect.assert_awaited_once()
    mock_w3.is_connected.assert_awaited_once()


@pytest.mark.asyncio
async def test_create_rpc_client_propagates_rpc_error(mocked_rpc):
    mock_w3, _ = mocked_rpc
    mock_w3.is_connected.return_value = True

    future = asyncio.get_running_loop().create_future()
    error = TimeoutError("RPC request timed out")
    future.set_exception(error)
    mock_w3.eth.chain_id = future

    with pytest.raises(TimeoutError) as exc_info:
        await create_rpc_client("https://rpc.example.invalid")

    assert exc_info.value is error
    mock_w3.provider.disconnect.assert_awaited_once()
    mock_w3.is_connected.assert_awaited_once()


@pytest.mark.asyncio
async def test_create_rpc_client_handles_cancellation(mocked_rpc):
    mock_w3, _ = mocked_rpc
    mock_w3.is_connected.side_effect = asyncio.CancelledError()

    with pytest.raises(asyncio.CancelledError):
        await create_rpc_client("https://rpc.example.invalid")

    mock_w3.provider.disconnect.assert_awaited_once()
    mock_w3.is_connected.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_block_context_success():
    mock_w3 = MagicMock()
    expected_hash = "0x" + "ab" * 32
    mock_w3.eth.get_block = AsyncMock(
        return_value={
            "number": 26_177_300,
            "hash": HexBytes(expected_hash),
            "timestamp": 1_700_000_000,
        }
    )

    result = await get_block_context(mock_w3, 26_177_300)

    assert result == BlockContext(
        number=26_177_300,
        hash=expected_hash,
        timestamp=1_700_000_000,
    )
    mock_w3.eth.get_block.assert_awaited_once_with(
        block_identifier=26_177_300,
        full_transactions=False,
    )


@pytest.mark.parametrize(
    "invalid_block_number",
    [-1, True, False, 1.5, "100"],
)
@pytest.mark.asyncio
async def test_get_block_context_rejects_invalid_block_number(invalid_block_number):
    mock_w3 = MagicMock()
    with pytest.raises(ValueError, match="block_number must be a non-negative integer"):
        await get_block_context(mock_w3, invalid_block_number)

    mock_w3.eth.get_block.assert_not_called()


@pytest.mark.parametrize(
    "block_data",
    [
        {"number": 26_177_300, "hash": HexBytes("0x" + "ab" * 32), "timestamp": None},
        {"number": 26_177_300, "hash": None, "timestamp": 1_700_000_000},
        {
            "number": None,
            "hash": HexBytes("0x" + "ab" * 32),
            "timestamp": 1_700_000_000,
        },
    ],
    ids=["missing_timestamp", "missing_hash", "missing_number"],
)
@pytest.mark.asyncio
async def test_get_block_context_raises_on_incomplete_block(block_data):
    mock_w3 = MagicMock()
    mock_w3.eth.get_block = AsyncMock(return_value=block_data)

    with pytest.raises(
        ValueError, match="Incomplete block data returned for block 26177300"
    ):
        await get_block_context(mock_w3, 26_177_300)


@pytest.mark.asyncio
async def test_get_block_context_raises_on_block_number_mismatch():
    mock_w3 = MagicMock()
    mock_w3.eth.get_block = AsyncMock(
        return_value={
            "number": 26_177_301,
            "hash": "0x" + "ab" * 32,
            "timestamp": 1_700_000_000,
        }
    )

    with pytest.raises(
        ValueError, match="Expected block number 26177300, got 26177301."
    ):
        await get_block_context(mock_w3, 26_177_300)


@pytest.mark.parametrize("valid_block_number", [0, 1, 26_177_300])
def test_validate_block_number_accepts_non_negative_int(valid_block_number):
    validate_block_number(valid_block_number)


@pytest.mark.parametrize(
    "invalid_block_number",
    [-1, True, False, 1.5, "100"],
)
def test_validate_block_number_rejects_invalid_values(invalid_block_number):
    with pytest.raises(
        ValidationError, match="block_number must be a non-negative integer"
    ):
        validate_block_number(invalid_block_number)


@pytest.mark.asyncio
async def test_get_block_context_raises_block_not_found_on_web3_error():
    cause = BlockNotFound("Block with id: 999999999 not found.")
    mock_w3 = MagicMock()
    mock_w3.eth.get_block = AsyncMock(side_effect=cause)

    with pytest.raises(BlockNotFoundError, match="Block 999999999 not found.") as exc:
        await get_block_context(mock_w3, 999_999_999)

    assert exc.value.__cause__ is cause


@pytest.mark.asyncio
async def test_get_block_context_raises_block_not_found_on_none():
    mock_w3 = MagicMock()
    mock_w3.eth.get_block = AsyncMock(return_value=None)

    with pytest.raises(BlockNotFoundError, match="Block 999999999 not found."):
        await get_block_context(mock_w3, 999_999_999)


@pytest.mark.asyncio
async def test_get_block_context_handles_genesis_block_and_plain_bytes_hash():
    raw_hash_bytes = bytes.fromhex("cd" * 32)
    mock_w3 = MagicMock()
    mock_w3.eth.get_block = AsyncMock(
        return_value={
            "number": 0,
            "hash": raw_hash_bytes,
            "timestamp": 0,
        }
    )

    result = await get_block_context(mock_w3, 0)

    assert result == BlockContext(
        number=0,
        hash="0x" + "cd" * 32,
        timestamp=0,
    )
    mock_w3.eth.get_block.assert_awaited_once_with(
        block_identifier=0,
        full_transactions=False,
    )
