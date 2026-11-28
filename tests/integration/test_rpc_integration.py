import os

import pytest

from exitdrill.rpc import create_rpc_client


@pytest.mark.asyncio
async def test_create_rpc_client_connects_to_mainnet():
    rpc_url = os.getenv("ETH_RPC_URL")
    if not rpc_url:
        pytest.skip("ETH_RPC_URL is not configured.")

    client = await create_rpc_client(rpc_url)

    try:
        assert await client.eth.chain_id == 1
        assert await client.eth.block_number > 0
    finally:
        await client.provider.disconnect()
