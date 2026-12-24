"""Protocol-independent contract deployment lookup and chunked historical log fetching."""

import asyncio
from collections.abc import Sequence
from typing import Any

from aiohttp import ClientResponseError
from web3 import AsyncWeb3
from web3.exceptions import Web3RPCError
from web3.types import FilterParams, LogReceipt

from exitdrill.exceptions import (
    ContractNotFoundError,
    LogQueryError,
    ValidationError,
)
from exitdrill.validation import validate_address, validate_block_number

_SPLITTABLE_RPC_CODES = frozenset({-32005, -32602, -32000, -32600})
_NON_SPLITTABLE_MARKERS = (
    "rate limit",
    "too many requests",
    "unauthorized",
    "forbidden",
    "api key",
    "compute units",
)
_RANGE_OR_SIZE_MARKERS = (
    "block range",
    "log response size",
    "response size exceeded",
    "query returned more than",
    "too many results",
    "max range",
    "exceeds max",
    "exceed maximum",
    "range is too large",
    "more than 10000",
)


def _validate_positive_int(value: int, *, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValidationError(
            f"{field_name} must be a positive integer, got {value!r}."
        )
    return value


def _is_range_or_size_rpc_error(exc: Web3RPCError) -> bool:
    """Return True only when Web3RPCError explicitly indicates a block-range or log-size limit."""
    error_code: int | None = None
    rpc_message = ""
    if isinstance(exc.rpc_response, dict):
        error_payload = exc.rpc_response.get("error")
        if isinstance(error_payload, dict):
            raw_code = error_payload.get("code")
            if isinstance(raw_code, int) and not isinstance(raw_code, bool):
                error_code = raw_code
            raw_msg = error_payload.get("message")
            if isinstance(raw_msg, str):
                rpc_message = raw_msg

    combined_text = f"{rpc_message} {exc.message}".lower()

    if any(marker in combined_text for marker in _NON_SPLITTABLE_MARKERS):
        return False

    if error_code is not None and error_code not in _SPLITTABLE_RPC_CODES:
        return False

    return any(marker in combined_text for marker in _RANGE_OR_SIZE_MARKERS)


def _to_int(value: Any) -> int:
    if isinstance(value, str):
        return int(value, 16) if value.startswith(("0x", "0X")) else int(value)
    return int(value)


def _log_sort_key(log: LogReceipt) -> tuple[int, int, int]:
    return (
        _to_int(log["blockNumber"]),
        _to_int(log["transactionIndex"]),
        _to_int(log["logIndex"]),
    )


async def find_contract_deployment_block(
    w3: AsyncWeb3,
    address: str,
    max_block: int,
    *,
    min_block: int = 0,
) -> int:
    """Find the exact first block where contract bytecode exists using binary search."""
    checksum_address = validate_address(address)
    validate_block_number(min_block)
    validate_block_number(max_block)

    if min_block > max_block:
        raise ValidationError(
            f"min_block ({min_block}) must be less than or equal to max_block ({max_block})."
        )

    code_at_max = await w3.eth.get_code(checksum_address, block_identifier=max_block)
    if not code_at_max:
        raise ContractNotFoundError(
            f"No contract code found at {checksum_address} at block {max_block}."
        )

    if min_block == max_block:
        return max_block

    code_at_min = await w3.eth.get_code(checksum_address, block_identifier=min_block)
    if code_at_min:
        return min_block

    # Invariant: no code at low, code exists at high.
    low = min_block
    high = max_block
    while high - low > 1:
        mid = (low + high) // 2
        code = await w3.eth.get_code(checksum_address, block_identifier=mid)
        if code:
            high = mid
        else:
            low = mid

    return high


async def fetch_logs_chunked(
    w3: AsyncWeb3,
    *,
    address: str,
    from_block: int,
    to_block: int,
    topics: Sequence[Any] | None = None,
    chunk_size: int | None = None,
    min_chunk_size: int = 1,
    max_concurrency: int | None = None,
) -> tuple[LogReceipt, ...]:
    """Fetch eth_getLogs over inclusive [from_block, to_block] with chunking and adaptive split."""
    checksum_address = validate_address(address)
    validate_block_number(from_block)
    validate_block_number(to_block)

    if from_block > to_block:
        raise ValidationError(
            f"from_block ({from_block}) must be less than or equal to to_block ({to_block})."
        )

    if chunk_size is not None:
        _validate_positive_int(chunk_size, field_name="chunk_size")
    _validate_positive_int(min_chunk_size, field_name="min_chunk_size")
    if max_concurrency is not None:
        _validate_positive_int(max_concurrency, field_name="max_concurrency")

    semaphore = (
        asyncio.Semaphore(max_concurrency) if max_concurrency is not None else None
    )
    topics_list = list(topics) if topics is not None else None

    async def _get_logs_once(lo: int, hi: int) -> list[LogReceipt]:
        filter_params: FilterParams = {
            "address": checksum_address,
            "fromBlock": lo,
            "toBlock": hi,
        }
        if topics_list is not None:
            filter_params["topics"] = topics_list

        if semaphore is None:
            return list(await w3.eth.get_logs(filter_params))
        async with semaphore:
            return list(await w3.eth.get_logs(filter_params))

    async def _fetch_range(lo: int, hi: int) -> list[LogReceipt]:
        try:
            return await _get_logs_once(lo, hi)
        except ClientResponseError as exc:
            if exc.status == 400:
                raise LogQueryError(
                    f"RPC rejected eth_getLogs for {checksum_address} on [{lo}, {hi}] "
                    "(HTTP 400); the provider likely enforces a smaller block-range limit.",
                    address=checksum_address,
                    from_block=lo,
                    to_block=hi,
                ) from exc
            raise
        except Web3RPCError as exc:
            if not _is_range_or_size_rpc_error(exc):
                raise

            span = hi - lo + 1
            if span <= min_chunk_size or lo >= hi:
                raise LogQueryError(
                    f"eth_getLogs exceeded range/size limit for {checksum_address} on "
                    f"[{lo}, {hi}] (span={span}, min_chunk_size={min_chunk_size}).",
                    address=checksum_address,
                    from_block=lo,
                    to_block=hi,
                ) from exc

            mid = (lo + hi) // 2
            left_logs, right_logs = await asyncio.gather(
                _fetch_range(lo, mid),
                _fetch_range(mid + 1, hi),
            )
            return [*left_logs, *right_logs]

    if chunk_size is None:
        initial_ranges = [(from_block, to_block)]
    else:
        initial_ranges = [
            (lo, min(lo + chunk_size - 1, to_block))
            for lo in range(from_block, to_block + 1, chunk_size)
        ]

    chunk_results = await asyncio.gather(
        *(_fetch_range(lo, hi) for lo, hi in initial_ranges)
    )
    all_logs = [log for batch in chunk_results for log in batch]
    all_logs.sort(key=_log_sort_key)
    return tuple(all_logs)
