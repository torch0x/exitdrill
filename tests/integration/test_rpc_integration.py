import pytest


@pytest.mark.asyncio
async def test_create_rpc_client_connects_to_mainnet(rpc_client):
    assert await rpc_client.eth.chain_id == 1
    assert await rpc_client.eth.block_number > 0
