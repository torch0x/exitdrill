import pytest

from exitdrill.protocols.yearn_v3.abi import YEARN_V3_VAULT_ABI

BLOCK_NUMBER = 26_177_300

VAULT_ADDRESS = "0x696d02Db93291651ED510704c9b286841d506987"

USDC_ADDRESS = "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48"

STRATEGY_ADDRESS = "0xdA2f1B3CBa732d779cfF56f0cF9d3Bc8AEA6Cd8D"


@pytest.mark.asyncio
async def test_yearn_v3_historical_vault_state(rpc_client):
    vault = rpc_client.eth.contract(
        address=VAULT_ADDRESS,
        abi=YEARN_V3_VAULT_ABI,
    )

    name = await vault.functions.name().call(block_identifier=BLOCK_NUMBER)
    api_version = await vault.functions.apiVersion().call(block_identifier=BLOCK_NUMBER)
    asset = await vault.functions.asset().call(block_identifier=BLOCK_NUMBER)
    decimals = await vault.functions.decimals().call(block_identifier=BLOCK_NUMBER)
    total_assets = await vault.functions.totalAssets().call(
        block_identifier=BLOCK_NUMBER
    )

    assert name == "USD yVault"
    assert api_version == "3.0.4"
    assert decimals == 6
    assert asset == USDC_ADDRESS
    assert total_assets == 11_601_729_696_164


@pytest.mark.asyncio
async def test_yearn_v3_historical_strategy_state(rpc_client):
    vault = rpc_client.eth.contract(
        address=VAULT_ADDRESS,
        abi=YEARN_V3_VAULT_ABI,
    )

    activation, last_report, current_debt, max_debt = await vault.functions.strategies(
        STRATEGY_ADDRESS
    ).call(block_identifier=BLOCK_NUMBER)
    total_assets = await vault.functions.totalAssets().call(
        block_identifier=BLOCK_NUMBER
    )
    total_idle = await vault.functions.totalIdle().call(block_identifier=BLOCK_NUMBER)
    total_debt = await vault.functions.totalDebt().call(block_identifier=BLOCK_NUMBER)
    use_default_queue = await vault.functions.use_default_queue().call(
        block_identifier=BLOCK_NUMBER
    )
    default_queue = await vault.functions.get_default_queue().call(
        block_identifier=BLOCK_NUMBER
    )

    assert total_assets == total_idle + total_debt
    assert total_assets == 11_601_729_696_164
    assert total_idle == 0
    assert total_debt == 11_601_729_696_164
    assert activation > 0
    assert last_report >= activation
    assert current_debt == 731_048_220_403
    assert max_debt == 2**256 - 1
    assert use_default_queue is True
    assert len(default_queue) == 6
    assert default_queue[0] == STRATEGY_ADDRESS
