import pytest

from exitdrill.exceptions import ProtocolMismatchError
from exitdrill.protocols.yearn_v3 import (
    discover_yearn_v3_strategies,
    inspect_yearn_v3_strategies,
    inspect_yearn_v3_vault,
)

BLOCK_NUMBER = 26_177_300
DEPLOY_BLOCK = 24_271_831
VAULT_ADDRESS = "0x696d02Db93291651ED510704c9b286841d506987"
SDAI_ADDRESS = "0x83F20F44975D03b1b09e64809B757c47f942BEeA"
USDC_ADDRESS = "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48"


@pytest.mark.asyncio
async def test_discover_yearn_v3_strategies_non_yearn_vault_fails_fast(rpc_client):
    with pytest.raises(ProtocolMismatchError, match="Yearn V3"):
        await discover_yearn_v3_strategies(
            rpc_client,
            SDAI_ADDRESS,
            BLOCK_NUMBER,
            from_block=None,
        )


@pytest.mark.asyncio
async def test_discover_yearn_v3_strategies_narrow_window_with_extra_candidates(
    rpc_client,
):
    discovery = await discover_yearn_v3_strategies(
        rpc_client,
        VAULT_ADDRESS,
        BLOCK_NUMBER,
        from_block=BLOCK_NUMBER - 9,
        chunk_size=10,
        max_concurrency=3,
        extra_candidates=[USDC_ADDRESS],
    )

    assert discovery.vault_address == VAULT_ADDRESS
    assert discovery.block_number == BLOCK_NUMBER
    assert discovery.from_block == BLOCK_NUMBER - 9
    assert len(discovery.default_queue) == 6
    assert set(discovery.default_queue).issubset(set(discovery.active_strategies))
    assert discovery.inactive_queue_strategies == ()
    # Inactive non-strategy address from extra_candidates must never pollute revoked_strategies.
    assert USDC_ADDRESS not in discovery.active_strategies
    assert USDC_ADDRESS not in discovery.revoked_strategies


@pytest.mark.slow
@pytest.mark.asyncio
async def test_discover_yearn_v3_strategies_full_history_reconciles_total_debt(
    rpc_client,
    logs_rpc_client,
):
    vault_snapshot = await inspect_yearn_v3_vault(
        rpc_client, VAULT_ADDRESS, BLOCK_NUMBER
    )
    discovery = await discover_yearn_v3_strategies(
        logs_rpc_client,
        VAULT_ADDRESS,
        BLOCK_NUMBER,
        from_block=DEPLOY_BLOCK,
        chunk_size=10_000,
        min_chunk_size=1_000,
        max_concurrency=2,
    )

    assert len(discovery.default_queue) == 6
    assert len(discovery.active_strategies) == 17
    assert len(discovery.revoked_strategies) == 15
    assert len(discovery.off_queue_active_strategies) == 11
    assert discovery.inactive_queue_strategies == ()

    active_snapshots = await inspect_yearn_v3_strategies(
        rpc_client,
        VAULT_ADDRESS,
        discovery.active_strategies,
        BLOCK_NUMBER,
        max_concurrency=4,
    )
    funded_strategies = [s for s in active_snapshots if s.params.current_debt > 0]
    assert len(funded_strategies) == 7
    assert (
        sum(s.params.current_debt for s in active_snapshots)
        == vault_snapshot.total_debt
    )
