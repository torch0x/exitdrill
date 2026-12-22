import pytest

from exitdrill.exceptions import BlockNotFoundError
from exitdrill.rpc import get_block_context


@pytest.mark.asyncio
async def test_create_rpc_client_connects_to_mainnet(rpc_client):
    assert await rpc_client.eth.chain_id == 1
    assert await rpc_client.eth.block_number > 0


@pytest.mark.asyncio
async def test_get_block_context_historical_mainnet_block(rpc_client):
    block_context = await get_block_context(rpc_client, 26_177_300)

    assert block_context.number == 26_177_300
    assert block_context.hash.startswith("0x")
    assert len(block_context.hash) == 66
    assert block_context.timestamp > 0


@pytest.mark.asyncio
async def test_get_block_context_future_block_raises_block_not_found(rpc_client):
    with pytest.raises(BlockNotFoundError):
        await get_block_context(rpc_client, 999_999_999)
