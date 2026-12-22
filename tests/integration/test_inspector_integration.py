import pytest

from exitdrill.exceptions import ContractCallError, ContractNotFoundError
from exitdrill.inspector import (
    inspect_erc4626_position,
    inspect_erc4626_vault,
    inspect_token,
)
from exitdrill.models import TokenMetadata

BLOCK_NUMBER = 26_177_300
VAULT_ADDRESS = "0x696d02Db93291651ED510704c9b286841d506987"
USDC_ADDRESS = "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48"
FIRST_STRATEGY_ADDRESS = "0xdA2f1B3CBa732d779cfF56f0cF9d3Bc8AEA6Cd8D"
SDAI_ADDRESS = "0x83F20F44975D03b1b09e64809B757c47f942BEeA"
DAI_ADDRESS = "0x6B175474E89094C44Da98b954EedeAC495271d0F"


@pytest.mark.asyncio
async def test_inspect_token_usdc_historical(rpc_client):
    token = await inspect_token(rpc_client, USDC_ADDRESS, BLOCK_NUMBER)

    assert token == TokenMetadata(
        address=USDC_ADDRESS,
        name="USD Coin",
        symbol="USDC",
        decimals=6,
    )


@pytest.mark.asyncio
async def test_inspect_erc4626_vault_yearn_usdc_historical(rpc_client):
    snapshot = await inspect_erc4626_vault(rpc_client, VAULT_ADDRESS, BLOCK_NUMBER)

    assert snapshot.address == VAULT_ADDRESS
    assert snapshot.name == "USD yVault"
    assert isinstance(snapshot.symbol, str) and len(snapshot.symbol) > 0
    assert snapshot.decimals == 6
    assert snapshot.asset == TokenMetadata(
        address=USDC_ADDRESS,
        name="USD Coin",
        symbol="USDC",
        decimals=6,
    )
    assert snapshot.block.number == BLOCK_NUMBER
    assert snapshot.block.hash.startswith("0x")
    assert len(snapshot.block.hash) == 66
    assert snapshot.block.timestamp > 0
    assert snapshot.total_assets == 11_601_729_696_164
    assert snapshot.total_supply > 0
    assert type(snapshot.total_assets) is int
    assert type(snapshot.total_supply) is int


@pytest.mark.asyncio
async def test_inspect_erc4626_vault_pre_deployment_block_raises_contract_not_found(
    rpc_client,
):
    with pytest.raises(ContractNotFoundError, match=VAULT_ADDRESS):
        await inspect_erc4626_vault(rpc_client, VAULT_ADDRESS, 1_000_000)


@pytest.mark.asyncio
async def test_inspect_erc4626_vault_on_non_vault_erc20_raises_contract_call_error(
    rpc_client,
):
    with pytest.raises(ContractCallError) as exc_info:
        await inspect_erc4626_vault(rpc_client, USDC_ADDRESS, BLOCK_NUMBER)

    assert exc_info.value.address == USDC_ADDRESS
    assert exc_info.value.block_number == BLOCK_NUMBER


@pytest.mark.asyncio
async def test_inspect_erc4626_vault_sdai_historical_protocol_independence(rpc_client):
    snapshot = await inspect_erc4626_vault(rpc_client, SDAI_ADDRESS, BLOCK_NUMBER)

    assert snapshot.address == SDAI_ADDRESS
    assert snapshot.symbol == "sDAI"
    assert snapshot.decimals == 18
    assert snapshot.asset == TokenMetadata(
        address=DAI_ADDRESS,
        name="Dai Stablecoin",
        symbol="DAI",
        decimals=18,
    )
    assert snapshot.block.number == BLOCK_NUMBER
    assert snapshot.total_assets > 0
    assert snapshot.total_supply > 0
    assert type(snapshot.total_assets) is int
    assert type(snapshot.total_supply) is int


@pytest.mark.asyncio
async def test_inspect_erc4626_position_yearn_vault_in_strategy_historical(rpc_client):
    position = await inspect_erc4626_position(
        rpc_client,
        FIRST_STRATEGY_ADDRESS,
        VAULT_ADDRESS,
        BLOCK_NUMBER,
    )

    assert position.vault_address == FIRST_STRATEGY_ADDRESS
    assert position.owner == VAULT_ADDRESS
    assert position.block_number == BLOCK_NUMBER
    assert position.shares > 0
    assert position.assets_value > 0
    assert position.max_withdraw >= 0
    assert position.max_redeem >= 0
    assert type(position.shares) is int
    assert type(position.assets_value) is int
    assert type(position.max_withdraw) is int
    assert type(position.max_redeem) is int
