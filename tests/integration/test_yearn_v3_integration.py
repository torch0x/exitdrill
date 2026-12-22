import pytest

from exitdrill.exceptions import ProtocolMismatchError
from exitdrill.models import TokenMetadata
from exitdrill.protocols.yearn_v3 import inspect_yearn_v3_vault

BLOCK_NUMBER = 26_177_300
VAULT_ADDRESS = "0x696d02Db93291651ED510704c9b286841d506987"
USDC_ADDRESS = "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48"
FIRST_STRATEGY_ADDRESS = "0xdA2f1B3CBa732d779cfF56f0cF9d3Bc8AEA6Cd8D"
SDAI_ADDRESS = "0x83F20F44975D03b1b09e64809B757c47f942BEeA"


@pytest.mark.asyncio
async def test_inspect_yearn_v3_vault_historical_mainnet(rpc_client):
    snapshot = await inspect_yearn_v3_vault(rpc_client, VAULT_ADDRESS, BLOCK_NUMBER)

    assert snapshot.vault.address == VAULT_ADDRESS
    assert snapshot.vault.name == "USD yVault"
    assert isinstance(snapshot.vault.symbol, str) and len(snapshot.vault.symbol) > 0
    assert snapshot.vault.decimals == 6
    assert snapshot.vault.asset == TokenMetadata(
        address=USDC_ADDRESS,
        name="USD Coin",
        symbol="USDC",
        decimals=6,
    )
    assert snapshot.vault.block.number == BLOCK_NUMBER
    assert snapshot.vault.block.hash.startswith("0x")
    assert len(snapshot.vault.block.hash) == 66
    assert snapshot.vault.block.timestamp > 0
    assert snapshot.vault.total_assets == 11_601_729_696_164
    assert snapshot.vault.total_supply > 0

    assert snapshot.api_version == "3.0.4"
    assert snapshot.total_idle == 0
    assert snapshot.total_debt == 11_601_729_696_164
    assert snapshot.vault.total_assets == snapshot.total_idle + snapshot.total_debt
    assert snapshot.use_default_queue is True
    assert isinstance(snapshot.default_queue, tuple)
    assert len(snapshot.default_queue) == 6
    assert snapshot.default_queue[0] == FIRST_STRATEGY_ADDRESS


@pytest.mark.asyncio
async def test_inspect_yearn_v3_vault_on_non_yearn_erc4626_raises_protocol_mismatch(
    rpc_client,
):
    with pytest.raises(ProtocolMismatchError, match="Yearn V3"):
        await inspect_yearn_v3_vault(rpc_client, SDAI_ADDRESS, BLOCK_NUMBER)


@pytest.mark.asyncio
async def test_inspect_yearn_v3_vault_is_reproducible_across_calls(rpc_client):
    first = await inspect_yearn_v3_vault(rpc_client, VAULT_ADDRESS, BLOCK_NUMBER)
    second = await inspect_yearn_v3_vault(rpc_client, VAULT_ADDRESS, BLOCK_NUMBER)

    assert first == second
    assert hash(first) == hash(second)
