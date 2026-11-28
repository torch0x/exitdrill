import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

from exitdrill.rpc import create_rpc_client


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
