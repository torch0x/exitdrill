import os

import pytest

from exitdrill.exceptions import ForkError
from exitdrill.fork import AnvilFork, resolve_anvil_binary
from exitdrill.models import ForkConfig
from exitdrill.protocols.yearn_v3 import (
    inspect_yearn_v3_strategies,
    inspect_yearn_v3_vault,
)

BLOCK_NUMBER = 26_177_300
VAULT_ADDRESS = "0x696d02Db93291651ED510704c9b286841d506987"
FIRST_STRATEGY_ADDRESS = "0xdA2f1B3CBa732d779cfF56f0cF9d3Bc8AEA6Cd8D"
EXPECTED_TOTAL_ASSETS = 11_601_729_696_164
EXPECTED_FIRST_STRATEGY_DEBT = 731_048_220_403

TEST_SENDER = "0x000000000000000000000000000000000000dEaD"
TEST_RECIPIENT = "0x000000000000000000000000000000000000bEEF"


def _require_fork_config() -> ForkConfig:
    rpc_url = os.getenv("ETH_RPC_URL")
    if not rpc_url:
        pytest.skip("ETH_RPC_URL is not configured.")
    try:
        anvil_path = resolve_anvil_binary()
    except ForkError:
        pytest.skip("Foundry 'anvil' binary is not installed.")
    return ForkConfig(
        fork_url=rpc_url,
        block_number=BLOCK_NUMBER,
        anvil_path=anvil_path,
    )


@pytest.mark.asyncio
async def test_anvil_fork_matches_historical_yearn_v3_mainnet_state():
    config = _require_fork_config()

    async with AnvilFork(config) as fork:
        assert fork.is_running is True
        assert fork.context.chain_id == 1
        assert fork.context.host == "127.0.0.1"
        assert fork.context.port > 0
        assert fork.context.block.number == BLOCK_NUMBER
        assert fork.context.block.hash.startswith("0x")
        assert len(fork.context.block.hash) == 66

        vault = await inspect_yearn_v3_vault(fork.w3, VAULT_ADDRESS, BLOCK_NUMBER)
        assert vault.vault.address == VAULT_ADDRESS
        assert vault.vault.total_assets == EXPECTED_TOTAL_ASSETS
        assert vault.total_idle == 0
        assert vault.total_debt == EXPECTED_TOTAL_ASSETS
        assert vault.api_version == "3.0.4"
        assert vault.use_default_queue is True
        assert len(vault.default_queue) == 6
        assert vault.default_queue[0] == FIRST_STRATEGY_ADDRESS

        strategies = await inspect_yearn_v3_strategies(
            fork.w3,
            VAULT_ADDRESS,
            vault.default_queue,
            BLOCK_NUMBER,
            max_concurrency=3,
        )
        assert len(strategies) == 6
        assert strategies[0].params.current_debt == EXPECTED_FIRST_STRATEGY_DEBT

    assert fork.is_running is False


@pytest.mark.asyncio
async def test_anvil_fork_impersonate_set_balance_mine_and_isolated_state_revert():
    config = _require_fork_config()
    transfer_wei = 10**18
    funding_wei = 5 * 10**18

    async with AnvilFork(config) as fork:
        initial_sender_balance = await fork.w3.eth.get_balance(TEST_SENDER)
        initial_recipient_balance = await fork.w3.eth.get_balance(TEST_RECIPIENT)
        assert await fork.w3.eth.block_number == BLOCK_NUMBER

        # Scenario 1: fund + impersonate + execute local tx without private key, then revert.
        async with fork.isolated_state():
            async with fork.impersonate(TEST_SENDER, balance_wei=funding_wei) as sender:
                assert await fork.w3.eth.get_balance(sender) == funding_wei
                tx_hash = await fork.w3.eth.send_transaction(
                    {
                        "from": sender,
                        "to": TEST_RECIPIENT,
                        "value": transfer_wei,
                    }
                )
                receipt = await fork.w3.eth.wait_for_transaction_receipt(tx_hash)
                assert receipt["status"] == 1

            assert (
                await fork.w3.eth.get_balance(TEST_RECIPIENT)
                == initial_recipient_balance + transfer_wei
            )
            assert await fork.w3.eth.block_number == BLOCK_NUMBER + 1

        # State and block number must revert cleanly to exact pinned baseline.
        assert await fork.w3.eth.block_number == BLOCK_NUMBER
        assert await fork.w3.eth.get_balance(TEST_SENDER) == initial_sender_balance
        assert (
            await fork.w3.eth.get_balance(TEST_RECIPIENT) == initial_recipient_balance
        )

        # Scenario 2 immediately after revert proves isolated_state creates a fresh snapshot.
        async with fork.isolated_state():
            await fork.mine(2)
            assert await fork.w3.eth.block_number == BLOCK_NUMBER + 2

        assert await fork.w3.eth.block_number == BLOCK_NUMBER
