import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest
from hexbytes import HexBytes
from web3.exceptions import ContractLogicError

from exitdrill.exceptions import ProtocolMismatchError, ValidationError
from exitdrill.protocols.yearn_v3 import (
    STRATEGY_CHANGE_ADDED,
    STRATEGY_CHANGE_REVOKED,
    STRATEGY_CHANGED_TOPIC0,
    YEARN_V3_VAULT_ABI,
    YearnV3StrategyDiscovery,
    discover_yearn_v3_strategies,
)
from exitdrill.validation import ZERO_ADDRESS

BLOCK_NUMBER = 26_177_300
DEPLOY_BLOCK = 24_271_831
VAULT_ADDRESS = "0x696d02Db93291651ED510704c9b286841d506987"
STRATEGY_Q1 = "0xdA2f1B3CBa732d779cfF56f0cF9d3Bc8AEA6Cd8D"
STRATEGY_Q2_INACTIVE = "0x000000000000000000000000000000000000dEaD"
STRATEGY_OFF_QUEUE = "0x000000000000000000000000000000000000bEEF"
STRATEGY_REVOKED = "0x000000000000000000000000000000000000cafE"
STRATEGY_EXTRA_ACTIVE = "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48"
STRATEGY_EXTRA_INACTIVE = "0x6B175474E89094C44Da98b954EedeAC495271d0F"


def _make_strategy_changed_log(
    strategy_address: str,
    change_type: int,
    block_number: int,
    tx_index: int = 0,
    log_index: int = 0,
) -> dict:
    strategy_topic = HexBytes(b"\x00" * 12 + bytes.fromhex(strategy_address[2:]))
    change_type_topic = HexBytes(change_type.to_bytes(32, "big"))
    return {
        "address": VAULT_ADDRESS,
        "blockNumber": block_number,
        "transactionIndex": tx_index,
        "logIndex": log_index,
        "topics": [
            HexBytes(STRATEGY_CHANGED_TOPIC0),
            strategy_topic,
            change_type_topic,
        ],
        "data": HexBytes("0x"),
    }


def _make_vault_contract(
    *,
    default_queue_call: AsyncMock,
    strategies_by_address: dict[str, tuple[int, int, int, int]] | None = None,
    strategies_side_effect=None,
) -> MagicMock:
    contract = MagicMock()

    queue_fn = MagicMock()
    queue_fn.call = default_queue_call
    contract.functions.get_default_queue = MagicMock(return_value=queue_fn)

    def _strategies_fn(strategy_address: str) -> MagicMock:
        fn = MagicMock()
        if strategies_side_effect is not None:

            async def _call(*, block_identifier: int):
                return await strategies_side_effect(strategy_address, block_identifier)

            fn.call = AsyncMock(side_effect=_call)
        else:
            params = (strategies_by_address or {}).get(strategy_address, (0, 0, 0, 0))
            fn.call = AsyncMock(return_value=params)
        return fn

    contract.functions.strategies = MagicMock(side_effect=_strategies_fn)
    return contract


@pytest.mark.asyncio
async def test_discover_yearn_v3_strategies_with_explicit_from_block_and_classification():
    # Wave 1 barrier proves get_default_queue() and get_logs() run concurrently when from_block is set.
    wave1_started: list[str] = []
    wave1_all_started = asyncio.Event()

    async def _get_default_queue(*, block_identifier: int) -> list[str]:
        assert block_identifier == BLOCK_NUMBER
        wave1_started.append("queue")
        if len(wave1_started) == 2:
            wave1_all_started.set()
        await asyncio.wait_for(wave1_all_started.wait(), timeout=1.0)
        # Include an intentional duplicate in default_queue to verify it is preserved as-is.
        return [
            STRATEGY_Q1.lower(),
            STRATEGY_Q2_INACTIVE.lower(),
            STRATEGY_Q1.lower(),
        ]

    async def _get_logs(params: dict) -> list[dict]:
        assert params["address"] == VAULT_ADDRESS
        assert params["topics"] == [STRATEGY_CHANGED_TOPIC0]
        assert params["fromBlock"] == DEPLOY_BLOCK
        assert params["toBlock"] == BLOCK_NUMBER
        wave1_started.append("logs")
        if len(wave1_started) == 2:
            wave1_all_started.set()
        await asyncio.wait_for(wave1_all_started.wait(), timeout=1.0)
        return [
            _make_strategy_changed_log(
                STRATEGY_OFF_QUEUE, STRATEGY_CHANGE_ADDED, DEPLOY_BLOCK + 10
            ),
            _make_strategy_changed_log(
                STRATEGY_OFF_QUEUE, STRATEGY_CHANGE_REVOKED, DEPLOY_BLOCK + 20
            ),
            # Re-added later -> on-chain activation > 0 must classify it as active.
            _make_strategy_changed_log(
                STRATEGY_OFF_QUEUE, STRATEGY_CHANGE_ADDED, DEPLOY_BLOCK + 30
            ),
            _make_strategy_changed_log(
                STRATEGY_REVOKED, STRATEGY_CHANGE_ADDED, DEPLOY_BLOCK + 40
            ),
            _make_strategy_changed_log(
                STRATEGY_REVOKED, STRATEGY_CHANGE_REVOKED, DEPLOY_BLOCK + 50
            ),
            _make_strategy_changed_log(
                STRATEGY_Q1, STRATEGY_CHANGE_ADDED, DEPLOY_BLOCK + 60
            ),
        ]

    activations = {
        STRATEGY_Q1: (1_700_000_001, 1_700_000_001, 500, 1_000),
        STRATEGY_Q2_INACTIVE: (0, 0, 0, 0),
        STRATEGY_OFF_QUEUE: (1_700_000_002, 1_700_000_002, 300, 1_000),
        STRATEGY_REVOKED: (0, 0, 0, 0),
        STRATEGY_EXTRA_ACTIVE: (1_700_000_003, 1_700_000_003, 200, 1_000),
        STRATEGY_EXTRA_INACTIVE: (0, 0, 0, 0),
    }

    vault_contract = _make_vault_contract(
        default_queue_call=AsyncMock(side_effect=_get_default_queue),
        strategies_by_address=activations,
    )
    mock_w3 = MagicMock()
    mock_w3.eth.contract.return_value = vault_contract
    mock_w3.eth.get_logs = AsyncMock(side_effect=_get_logs)
    mock_w3.eth.get_code = AsyncMock()

    result = await discover_yearn_v3_strategies(
        mock_w3,
        VAULT_ADDRESS.lower(),
        BLOCK_NUMBER,
        from_block=DEPLOY_BLOCK,
        extra_candidates=[
            STRATEGY_EXTRA_ACTIVE.lower(),
            STRATEGY_EXTRA_INACTIVE.lower(),
        ],
    )

    assert result == YearnV3StrategyDiscovery(
        vault_address=VAULT_ADDRESS,
        block_number=BLOCK_NUMBER,
        from_block=DEPLOY_BLOCK,
        default_queue=(STRATEGY_Q1, STRATEGY_Q2_INACTIVE, STRATEGY_Q1),
        active_strategies=(STRATEGY_Q1, STRATEGY_OFF_QUEUE, STRATEGY_EXTRA_ACTIVE),
        revoked_strategies=(STRATEGY_REVOKED,),
        off_queue_active_strategies=(STRATEGY_OFF_QUEUE, STRATEGY_EXTRA_ACTIVE),
        inactive_queue_strategies=(STRATEGY_Q2_INACTIVE,),
    )
    assert set(wave1_started) == {"queue", "logs"}
    mock_w3.eth.contract.assert_called_once_with(
        address=VAULT_ADDRESS,
        abi=YEARN_V3_VAULT_ABI,
    )
    # Deployment binary search must not run when from_block is explicitly provided.
    mock_w3.eth.get_code.assert_not_called()
    # STRATEGY_Q1 appeared twice in default_queue and once in logs, but strategies() is queried once.
    assert vault_contract.functions.strategies.call_count == 6


@pytest.mark.asyncio
async def test_discover_yearn_v3_strategies_from_block_none_fails_fast_before_binary_search():
    vault_contract = _make_vault_contract(
        default_queue_call=AsyncMock(
            side_effect=ContractLogicError("execution reverted")
        )
    )
    mock_w3 = MagicMock()
    mock_w3.eth.contract.return_value = vault_contract
    mock_w3.eth.get_code = AsyncMock()
    mock_w3.eth.get_logs = AsyncMock()

    with pytest.raises(ProtocolMismatchError, match="Yearn V3"):
        await discover_yearn_v3_strategies(
            mock_w3, VAULT_ADDRESS, BLOCK_NUMBER, from_block=None
        )

    mock_w3.eth.get_code.assert_not_called()
    mock_w3.eth.get_logs.assert_not_called()


@pytest.mark.asyncio
async def test_discover_yearn_v3_strategies_from_block_none_uses_deployment_block():
    async def _get_code(address: str, *, block_identifier: int) -> HexBytes:
        assert address == VAULT_ADDRESS
        return (
            HexBytes("0x6080") if block_identifier >= DEPLOY_BLOCK else HexBytes("0x")
        )

    vault_contract = _make_vault_contract(
        default_queue_call=AsyncMock(return_value=[STRATEGY_Q1]),
        strategies_by_address={
            STRATEGY_Q1: (1_700_000_001, 1_700_000_001, 500, 1_000),
            STRATEGY_OFF_QUEUE: (1_700_000_002, 1_700_000_002, 300, 1_000),
        },
    )
    mock_w3 = MagicMock()
    mock_w3.eth.contract.return_value = vault_contract
    mock_w3.eth.get_code = AsyncMock(side_effect=_get_code)
    mock_w3.eth.get_logs = AsyncMock(
        return_value=[
            _make_strategy_changed_log(
                STRATEGY_OFF_QUEUE, STRATEGY_CHANGE_ADDED, DEPLOY_BLOCK + 5
            )
        ]
    )

    result = await discover_yearn_v3_strategies(
        mock_w3, VAULT_ADDRESS, BLOCK_NUMBER, from_block=None
    )

    assert result.from_block == DEPLOY_BLOCK
    assert result.active_strategies == (STRATEGY_Q1, STRATEGY_OFF_QUEUE)
    assert result.off_queue_active_strategies == (STRATEGY_OFF_QUEUE,)
    mock_w3.eth.get_logs.assert_awaited_once_with(
        {
            "address": VAULT_ADDRESS,
            "fromBlock": DEPLOY_BLOCK,
            "toBlock": BLOCK_NUMBER,
            "topics": [STRATEGY_CHANGED_TOPIC0],
        }
    )


@pytest.mark.asyncio
async def test_discover_yearn_v3_strategies_empty_vault_skips_wave2():
    vault_contract = _make_vault_contract(default_queue_call=AsyncMock(return_value=[]))
    mock_w3 = MagicMock()
    mock_w3.eth.contract.return_value = vault_contract
    mock_w3.eth.get_logs = AsyncMock(return_value=[])

    result = await discover_yearn_v3_strategies(
        mock_w3, VAULT_ADDRESS, BLOCK_NUMBER, from_block=DEPLOY_BLOCK
    )

    assert result == YearnV3StrategyDiscovery(
        vault_address=VAULT_ADDRESS,
        block_number=BLOCK_NUMBER,
        from_block=DEPLOY_BLOCK,
        default_queue=(),
        active_strategies=(),
        revoked_strategies=(),
        off_queue_active_strategies=(),
        inactive_queue_strategies=(),
    )
    vault_contract.functions.strategies.assert_not_called()


@pytest.mark.asyncio
async def test_discover_yearn_v3_strategies_respects_max_concurrency_in_wave2():
    candidates = [
        STRATEGY_Q1,
        STRATEGY_OFF_QUEUE,
        STRATEGY_REVOKED,
        STRATEGY_EXTRA_ACTIVE,
    ]
    in_flight = 0
    peak_in_flight = 0

    async def _bounded_strategy_call(
        strategy_address: str, block_identifier: int
    ) -> tuple[int, int, int, int]:
        nonlocal in_flight, peak_in_flight
        assert block_identifier == BLOCK_NUMBER
        in_flight += 1
        peak_in_flight = max(peak_in_flight, in_flight)
        try:
            for _ in range(3):
                await asyncio.sleep(0)
            return (1_700_000_000, 1_700_000_000, 100, 1_000)
        finally:
            in_flight -= 1

    vault_contract = _make_vault_contract(
        default_queue_call=AsyncMock(return_value=candidates),
        strategies_side_effect=_bounded_strategy_call,
    )
    mock_w3 = MagicMock()
    mock_w3.eth.contract.return_value = vault_contract
    mock_w3.eth.get_logs = AsyncMock(return_value=[])

    result = await discover_yearn_v3_strategies(
        mock_w3,
        VAULT_ADDRESS,
        BLOCK_NUMBER,
        from_block=DEPLOY_BLOCK,
        max_concurrency=2,
    )

    assert peak_in_flight == 2
    assert result.active_strategies == tuple(candidates)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"vault_address": ZERO_ADDRESS, "block_number": BLOCK_NUMBER},
        {"vault_address": VAULT_ADDRESS, "block_number": -1},
        {
            "vault_address": VAULT_ADDRESS,
            "block_number": 100,
            "from_block": 101,
        },
        {
            "vault_address": VAULT_ADDRESS,
            "block_number": BLOCK_NUMBER,
            "chunk_size": 0,
        },
        {
            "vault_address": VAULT_ADDRESS,
            "block_number": BLOCK_NUMBER,
            "min_chunk_size": False,
        },
        {
            "vault_address": VAULT_ADDRESS,
            "block_number": BLOCK_NUMBER,
            "max_concurrency": True,
        },
        {
            "vault_address": VAULT_ADDRESS,
            "block_number": BLOCK_NUMBER,
            "extra_candidates": STRATEGY_Q1,
        },
        {
            "vault_address": VAULT_ADDRESS,
            "block_number": BLOCK_NUMBER,
            "extra_candidates": [STRATEGY_Q1, ZERO_ADDRESS],
        },
    ],
    ids=[
        "zero_vault",
        "neg_block",
        "from_gt_block",
        "zero_chunk",
        "bool_min_chunk",
        "bool_concurrency",
        "str_extras",
        "zero_extra",
    ],
)
@pytest.mark.asyncio
async def test_discover_yearn_v3_strategies_rejects_invalid_inputs(kwargs):
    mock_w3 = MagicMock()

    with pytest.raises(ValidationError):
        await discover_yearn_v3_strategies(mock_w3, **kwargs)

    mock_w3.eth.contract.assert_not_called()
    mock_w3.eth.get_logs.assert_not_called()
    mock_w3.eth.get_code.assert_not_called()


@pytest.mark.parametrize(
    "malformed_log, match",
    [
        (
            {
                "blockNumber": DEPLOY_BLOCK,
                "transactionIndex": 0,
                "logIndex": 0,
                "topics": [HexBytes(STRATEGY_CHANGED_TOPIC0)],
            },
            "at least 3 topics",
        ),
        (
            {
                "blockNumber": DEPLOY_BLOCK,
                "transactionIndex": 0,
                "logIndex": 0,
                "topics": [
                    HexBytes("0x" + "11" * 32),
                    HexBytes(b"\x00" * 12 + bytes.fromhex(STRATEGY_Q1[2:])),
                    HexBytes((1).to_bytes(32, "big")),
                ],
            },
            "Unexpected event topic0",
        ),
        (
            {
                "blockNumber": DEPLOY_BLOCK,
                "transactionIndex": 0,
                "logIndex": 0,
                "topics": [
                    HexBytes(STRATEGY_CHANGED_TOPIC0),
                    HexBytes(b"\x01" + b"\x00" * 11 + bytes.fromhex(STRATEGY_Q1[2:])),
                    HexBytes((1).to_bytes(32, "big")),
                ],
            },
            "non-zero padding",
        ),
    ],
    ids=["too_few_topics", "wrong_topic0", "non_zero_padding"],
)
@pytest.mark.asyncio
async def test_discover_yearn_v3_strategies_rejects_malformed_logs(
    malformed_log, match
):
    vault_contract = _make_vault_contract(default_queue_call=AsyncMock(return_value=[]))
    mock_w3 = MagicMock()
    mock_w3.eth.contract.return_value = vault_contract
    mock_w3.eth.get_logs = AsyncMock(return_value=[malformed_log])

    with pytest.raises(ValidationError, match=match):
        await discover_yearn_v3_strategies(
            mock_w3, VAULT_ADDRESS, BLOCK_NUMBER, from_block=DEPLOY_BLOCK
        )
