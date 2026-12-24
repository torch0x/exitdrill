import pytest

from exitdrill.logs import fetch_logs_chunked, find_contract_deployment_block
from exitdrill.protocols.yearn_v3 import STRATEGY_CHANGED_TOPIC0

BLOCK_NUMBER = 26_177_300
EXPECTED_DEPLOY_BLOCK = 24_271_831
VAULT_ADDRESS = "0x696d02Db93291651ED510704c9b286841d506987"


@pytest.mark.asyncio
async def test_find_contract_deployment_block_yearn_usdc_historical(rpc_client):
    deploy_block = await find_contract_deployment_block(
        rpc_client,
        VAULT_ADDRESS,
        BLOCK_NUMBER,
    )

    assert deploy_block == EXPECTED_DEPLOY_BLOCK


@pytest.mark.asyncio
async def test_fetch_logs_chunked_narrow_window_on_mainnet(rpc_client):
    logs = await fetch_logs_chunked(
        rpc_client,
        address=VAULT_ADDRESS,
        topics=[STRATEGY_CHANGED_TOPIC0],
        from_block=EXPECTED_DEPLOY_BLOCK,
        to_block=EXPECTED_DEPLOY_BLOCK + 9,
        chunk_size=10,
    )

    assert isinstance(logs, tuple)
