import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiohttp import ClientResponseError, RequestInfo
from hexbytes import HexBytes
from multidict import CIMultiDict, CIMultiDictProxy
from web3.exceptions import Web3RPCError
from yarl import URL

from exitdrill.exceptions import (
    ContractNotFoundError,
    LogQueryError,
    ValidationError,
)
from exitdrill.logs import fetch_logs_chunked, find_contract_deployment_block
from exitdrill.validation import ZERO_ADDRESS

VAULT_ADDRESS = "0x696d02Db93291651ED510704c9b286841d506987"
TOPIC_0 = "0x" + "aa" * 32


def _make_log(block_number: int, tx_index: int, log_index: int) -> dict:
    return {
        "address": VAULT_ADDRESS,
        "blockNumber": block_number,
        "transactionIndex": tx_index,
        "logIndex": log_index,
        "topics": [HexBytes(TOPIC_0)],
        "data": HexBytes("0x"),
    }


def _make_client_response_error(
    status: int, *, headers: dict[str, str] | None = None
) -> ClientResponseError:
    request_info = RequestInfo(
        url=URL("https://rpc.example.invalid/v2/secret-key"),
        method="POST",
        headers=CIMultiDictProxy(CIMultiDict()),
        real_url=URL("https://rpc.example.invalid/v2/secret-key"),
    )
    return ClientResponseError(
        request_info=request_info,
        history=(),
        status=status,
        message="Bad Request" if status == 400 else "Too Many Requests",
        headers=CIMultiDictProxy(CIMultiDict(headers or {})),
    )


@pytest.mark.asyncio
async def test_find_contract_deployment_block_binary_search():
    deploy_block = 24_271_831
    queried_blocks: list[int] = []

    async def _get_code(address: str, *, block_identifier: int) -> HexBytes:
        assert address == VAULT_ADDRESS
        queried_blocks.append(block_identifier)
        return (
            HexBytes("0x60806040")
            if block_identifier >= deploy_block
            else HexBytes("0x")
        )

    mock_w3 = MagicMock()
    mock_w3.eth.get_code = AsyncMock(side_effect=_get_code)

    result = await find_contract_deployment_block(
        mock_w3,
        VAULT_ADDRESS.lower(),
        26_177_300,
    )

    assert result == deploy_block
    assert len(queried_blocks) <= 28


@pytest.mark.asyncio
async def test_find_contract_deployment_block_boundary_cases():
    # Deployed already at min_block.
    mock_w3_min = MagicMock()
    mock_w3_min.eth.get_code = AsyncMock(return_value=HexBytes("0x6080"))
    assert (
        await find_contract_deployment_block(
            mock_w3_min, VAULT_ADDRESS, 200, min_block=100
        )
        == 100
    )
    assert mock_w3_min.eth.get_code.await_count == 2

    # Deployed exactly at max_block when min_block == max_block.
    mock_w3_eq = MagicMock()
    mock_w3_eq.eth.get_code = AsyncMock(return_value=HexBytes("0x6080"))
    assert (
        await find_contract_deployment_block(
            mock_w3_eq, VAULT_ADDRESS, 500, min_block=500
        )
        == 500
    )
    assert mock_w3_eq.eth.get_code.await_count == 1

    # Deployed exactly at max_block (no code at max_block - 1).
    async def _only_at_max(address: str, *, block_identifier: int) -> HexBytes:
        return HexBytes("0x6080") if block_identifier == 100 else HexBytes("0x")

    mock_w3_max = MagicMock()
    mock_w3_max.eth.get_code = AsyncMock(side_effect=_only_at_max)
    assert (
        await find_contract_deployment_block(
            mock_w3_max, VAULT_ADDRESS, 100, min_block=0
        )
        == 100
    )


@pytest.mark.asyncio
async def test_find_contract_deployment_block_raises_contract_not_found():
    mock_w3 = MagicMock()
    mock_w3.eth.get_code = AsyncMock(return_value=HexBytes("0x"))

    with pytest.raises(ContractNotFoundError, match=VAULT_ADDRESS):
        await find_contract_deployment_block(mock_w3, VAULT_ADDRESS, 1_000_000)

    mock_w3.eth.get_code.assert_awaited_once_with(
        VAULT_ADDRESS,
        block_identifier=1_000_000,
    )


@pytest.mark.parametrize(
    "address, min_block, max_block",
    [
        (ZERO_ADDRESS, 0, 100),
        ("bad-address", 0, 100),
        (VAULT_ADDRESS, -1, 100),
        (VAULT_ADDRESS, 0, True),
        (VAULT_ADDRESS, 200, 100),
    ],
    ids=["zero_addr", "bad_addr", "neg_min", "bool_max", "min_gt_max"],
)
@pytest.mark.asyncio
async def test_find_contract_deployment_block_rejects_invalid_inputs(
    address, min_block, max_block
):
    mock_w3 = MagicMock()

    with pytest.raises(ValidationError):
        await find_contract_deployment_block(
            mock_w3, address, max_block, min_block=min_block
        )

    mock_w3.eth.get_code.assert_not_called()


@pytest.mark.asyncio
async def test_fetch_logs_chunked_inclusive_chunks_and_canonical_sort():
    observed_ranges: list[tuple[int, int]] = []

    async def _get_logs(params: dict) -> list[dict]:
        assert params["address"] == VAULT_ADDRESS
        assert params["topics"] == [TOPIC_0]
        lo = params["fromBlock"]
        hi = params["toBlock"]
        observed_ranges.append((lo, hi))
        if lo == 100:
            return [_make_log(103, 1, 2), _make_log(101, 0, 0)]
        if lo == 104:
            return [_make_log(104, 0, 5), _make_log(104, 0, 1)]
        return [_make_log(109, 2, 0)]

    mock_w3 = MagicMock()
    mock_w3.eth.get_logs = AsyncMock(side_effect=_get_logs)

    logs = await fetch_logs_chunked(
        mock_w3,
        address=VAULT_ADDRESS.lower(),
        topics=[TOPIC_0],
        from_block=100,
        to_block=109,
        chunk_size=4,
    )

    assert observed_ranges == [(100, 103), (104, 107), (108, 109)]
    assert isinstance(logs, tuple)
    assert [
        (log["blockNumber"], log["transactionIndex"], log["logIndex"]) for log in logs
    ] == [
        (101, 0, 0),
        (103, 1, 2),
        (104, 0, 1),
        (104, 0, 5),
        (109, 2, 0),
    ]


@pytest.mark.asyncio
async def test_fetch_logs_chunked_exact_single_inclusive_chunk():
    observed_ranges: list[tuple[int, int]] = []

    async def _get_logs(params: dict) -> list[dict]:
        observed_ranges.append((params["fromBlock"], params["toBlock"]))
        return []

    mock_w3 = MagicMock()
    mock_w3.eth.get_logs = AsyncMock(side_effect=_get_logs)

    logs = await fetch_logs_chunked(
        mock_w3,
        address=VAULT_ADDRESS,
        from_block=100,
        to_block=109,
        chunk_size=10,
    )

    assert logs == ()
    assert observed_ranges == [(100, 109)]


@pytest.mark.asyncio
async def test_fetch_logs_chunked_adaptive_split_with_max_concurrency_one():
    observed_ranges: list[tuple[int, int]] = []
    in_flight = 0
    peak_in_flight = 0

    async def _get_logs(params: dict) -> list[dict]:
        nonlocal in_flight, peak_in_flight
        in_flight += 1
        peak_in_flight = max(peak_in_flight, in_flight)
        try:
            await asyncio.sleep(0)
            lo = params["fromBlock"]
            hi = params["toBlock"]
            observed_ranges.append((lo, hi))
            if hi - lo + 1 > 5:
                raise Web3RPCError(
                    "query returned more than 10000 results",
                    rpc_response={
                        "error": {
                            "code": -32005,
                            "message": "query returned more than 10000 results",
                        }
                    },
                )
            return [_make_log(lo, 0, 0)]
        finally:
            in_flight -= 1

    mock_w3 = MagicMock()
    mock_w3.eth.get_logs = AsyncMock(side_effect=_get_logs)

    # max_concurrency=1 must NOT deadlock during recursive range splitting.
    logs = await fetch_logs_chunked(
        mock_w3,
        address=VAULT_ADDRESS,
        from_block=100,
        to_block=109,
        min_chunk_size=1,
        max_concurrency=1,
    )

    assert peak_in_flight == 1
    assert observed_ranges == [(100, 109), (100, 104), (105, 109)]
    assert [log["blockNumber"] for log in logs] == [100, 105]


@pytest.mark.asyncio
async def test_fetch_logs_chunked_adaptive_split_on_exceeds_limit_error():
    observed_ranges: list[tuple[int, int]] = []

    async def _get_logs(params: dict) -> list[dict]:
        lo = params["fromBlock"]
        hi = params["toBlock"]
        observed_ranges.append((lo, hi))
        if hi - lo + 1 > 10_000:
            raise Web3RPCError(
                "{'code': -32602, 'message': 'range 49999 exceeds limit of 10000'}",
                rpc_response={
                    "error": {
                        "code": -32602,
                        "message": "range 49999 exceeds limit of 10000",
                    }
                },
            )
        return [_make_log(lo, 0, 0)]

    mock_w3 = MagicMock()
    mock_w3.eth.get_logs = AsyncMock(side_effect=_get_logs)

    logs = await fetch_logs_chunked(
        mock_w3,
        address=VAULT_ADDRESS,
        from_block=1,
        to_block=20_000,
        chunk_size=20_000,
        min_chunk_size=1_000,
    )

    assert observed_ranges == [(1, 20_000), (1, 10_000), (10_001, 20_000)]
    assert [log["blockNumber"] for log in logs] == [1, 10_001]


@pytest.mark.asyncio
async def test_fetch_logs_chunked_raises_log_query_error_at_min_chunk_size():
    async def _always_too_big(params: dict) -> list[dict]:
        raise Web3RPCError(
            "Log response size exceeded",
            rpc_response={
                "error": {"code": -32602, "message": "Log response size exceeded"}
            },
        )

    mock_w3 = MagicMock()
    mock_w3.eth.get_logs = AsyncMock(side_effect=_always_too_big)

    with pytest.raises(LogQueryError) as exc_info:
        await fetch_logs_chunked(
            mock_w3,
            address=VAULT_ADDRESS,
            from_block=100,
            to_block=107,
            min_chunk_size=5,
        )

    assert exc_info.value.address == VAULT_ADDRESS
    assert exc_info.value.from_block == 100
    assert exc_info.value.to_block == 103
    # 1 initial call [100, 107] + split into [100, 103] and [104, 107] (span 4 <= 5 -> stop).
    assert mock_w3.eth.get_logs.await_count == 3


@pytest.mark.parametrize(
    "rpc_error",
    [
        Web3RPCError(
            "Too many requests",
            rpc_response={"error": {"code": 429, "message": "Rate limit exceeded"}},
        ),
        Web3RPCError(
            "Rate limit exceeded",
            rpc_response={
                "error": {
                    "code": -32005,
                    "message": "Compute units rate limit exceeded",
                }
            },
        ),
        Web3RPCError(
            "Unauthorized API key",
            rpc_response={"error": {"code": -32600, "message": "Invalid API key"}},
        ),
        Web3RPCError(
            "Internal error",
            rpc_response={"error": {"code": -32603, "message": "Internal error"}},
        ),
    ],
    ids=["http_429_code", "rate_limit_32005", "auth_error", "internal_error"],
)
@pytest.mark.asyncio
async def test_fetch_logs_chunked_does_not_split_non_range_rpc_errors(rpc_error):
    mock_w3 = MagicMock()
    mock_w3.eth.get_logs = AsyncMock(side_effect=rpc_error)

    with pytest.raises(Web3RPCError) as exc_info:
        await fetch_logs_chunked(
            mock_w3,
            address=VAULT_ADDRESS,
            from_block=100,
            to_block=10_000,
        )

    assert exc_info.value is rpc_error
    assert mock_w3.eth.get_logs.await_count == 1


@pytest.mark.asyncio
async def test_fetch_logs_chunked_maps_http_400_to_log_query_error_without_leaking_url():
    err_400 = _make_client_response_error(400)
    mock_w3 = MagicMock()
    mock_w3.eth.get_logs = AsyncMock(side_effect=err_400)

    with pytest.raises(LogQueryError) as exc_info:
        await fetch_logs_chunked(
            mock_w3,
            address=VAULT_ADDRESS,
            from_block=100,
            to_block=1_000,
        )

    assert exc_info.value.__cause__ is err_400
    assert exc_info.value.from_block == 100
    assert exc_info.value.to_block == 1_000
    assert "secret-key" not in str(exc_info.value)
    assert mock_w3.eth.get_logs.await_count == 1

    # HTTP 429 must propagate directly without being wrapped or split when retries are exhausted.
    err_429 = _make_client_response_error(429)
    mock_w3.eth.get_logs = AsyncMock(side_effect=err_429)
    with pytest.raises(ClientResponseError) as exc_429:
        await fetch_logs_chunked(
            mock_w3,
            address=VAULT_ADDRESS,
            from_block=100,
            to_block=1_000,
            max_retries=2,
            retry_base_delay=0.0,
        )
    assert exc_429.value is err_429
    assert mock_w3.eth.get_logs.await_count == 3


@pytest.mark.asyncio
async def test_fetch_logs_chunked_retries_http_429_with_backoff_and_recovers(
    monkeypatch,
):
    recorded_delays: list[float] = []

    async def _fake_sleep(delay: float) -> None:
        recorded_delays.append(delay)

    monkeypatch.setattr("exitdrill.logs.asyncio.sleep", _fake_sleep)

    attempts = 0

    async def _flaky_get_logs(params: dict) -> list[dict]:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise _make_client_response_error(429)
        if attempts == 2:
            raise _make_client_response_error(429, headers={"Retry-After": "1.5"})
        return [_make_log(150, 0, 0)]

    mock_w3 = MagicMock()
    mock_w3.eth.get_logs = AsyncMock(side_effect=_flaky_get_logs)

    logs = await fetch_logs_chunked(
        mock_w3,
        address=VAULT_ADDRESS,
        from_block=100,
        to_block=1_000,
        max_retries=3,
        retry_base_delay=0.5,
    )

    assert [log["blockNumber"] for log in logs] == [150]
    assert attempts == 3
    # Attempt 1 -> 0.5 * 2**0 = 0.5; Attempt 2 -> max(0.5 * 2**1, Retry-After 1.5) = 1.5.
    assert recorded_delays == [0.5, 1.5]


@pytest.mark.asyncio
async def test_fetch_logs_chunked_respects_max_concurrency():
    in_flight = 0
    peak_in_flight = 0

    async def _get_logs(params: dict) -> list[dict]:
        nonlocal in_flight, peak_in_flight
        in_flight += 1
        peak_in_flight = max(peak_in_flight, in_flight)
        try:
            for _ in range(3):
                await asyncio.sleep(0)
            return [_make_log(params["fromBlock"], 0, 0)]
        finally:
            in_flight -= 1

    mock_w3 = MagicMock()
    mock_w3.eth.get_logs = AsyncMock(side_effect=_get_logs)

    logs = await fetch_logs_chunked(
        mock_w3,
        address=VAULT_ADDRESS,
        from_block=100,
        to_block=159,
        chunk_size=10,
        max_concurrency=2,
    )

    assert peak_in_flight == 2
    assert [log["blockNumber"] for log in logs] == [100, 110, 120, 130, 140, 150]


@pytest.mark.parametrize(
    "kwargs",
    [
        {"address": ZERO_ADDRESS, "from_block": 0, "to_block": 10},
        {"address": "bad", "from_block": 0, "to_block": 10},
        {"address": VAULT_ADDRESS, "from_block": -1, "to_block": 10},
        {"address": VAULT_ADDRESS, "from_block": 20, "to_block": 10},
        {"address": VAULT_ADDRESS, "from_block": 0, "to_block": 10, "chunk_size": 0},
        {
            "address": VAULT_ADDRESS,
            "from_block": 0,
            "to_block": 10,
            "chunk_size": True,
        },
        {
            "address": VAULT_ADDRESS,
            "from_block": 0,
            "to_block": 10,
            "min_chunk_size": 0,
        },
        {
            "address": VAULT_ADDRESS,
            "from_block": 0,
            "to_block": 10,
            "max_concurrency": 0,
        },
        {
            "address": VAULT_ADDRESS,
            "from_block": 0,
            "to_block": 10,
            "max_concurrency": False,
        },
        {
            "address": VAULT_ADDRESS,
            "from_block": 0,
            "to_block": 10,
            "max_retries": -1,
        },
        {
            "address": VAULT_ADDRESS,
            "from_block": 0,
            "to_block": 10,
            "max_retries": True,
        },
        {
            "address": VAULT_ADDRESS,
            "from_block": 0,
            "to_block": 10,
            "retry_base_delay": -0.1,
        },
        {
            "address": VAULT_ADDRESS,
            "from_block": 0,
            "to_block": 10,
            "retry_base_delay": True,
        },
        {
            "address": VAULT_ADDRESS,
            "from_block": 0,
            "to_block": 10,
            "retry_base_delay": float("nan"),
        },
        {
            "address": VAULT_ADDRESS,
            "from_block": 0,
            "to_block": 10,
            "retry_base_delay": float("inf"),
        },
    ],
    ids=[
        "zero_addr",
        "bad_addr",
        "neg_from",
        "from_gt_to",
        "zero_chunk",
        "bool_chunk",
        "zero_min_chunk",
        "zero_concurrency",
        "bool_concurrency",
        "neg_retries",
        "bool_retries",
        "neg_delay",
        "bool_delay",
        "nan_delay",
        "inf_delay",
    ],
)
@pytest.mark.asyncio
async def test_fetch_logs_chunked_rejects_invalid_inputs(kwargs):
    mock_w3 = MagicMock()

    with pytest.raises(ValidationError):
        await fetch_logs_chunked(mock_w3, **kwargs)

    mock_w3.eth.get_logs.assert_not_called()
