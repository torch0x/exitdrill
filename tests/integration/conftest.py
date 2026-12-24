import os

import pytest
import pytest_asyncio

from exitdrill.rpc import create_rpc_client


@pytest_asyncio.fixture
async def rpc_client():
    rpc_url = os.getenv("ETH_RPC_URL")
    if not rpc_url:
        pytest.skip("ETH_RPC_URL is not configured.")

    client = await create_rpc_client(rpc_url)

    try:
        yield client
    finally:
        await client.provider.disconnect()


@pytest_asyncio.fixture
async def logs_rpc_client():
    rpc_url = os.getenv("ETH_LOGS_RPC_URL")
    if not rpc_url:
        pytest.skip("ETH_LOGS_RPC_URL is not configured.")

    client = await create_rpc_client(rpc_url)

    try:
        yield client
    finally:
        await client.provider.disconnect()
