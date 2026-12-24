"""Historical strategy discovery for Yearn V3 vaults via StrategyChanged logs and on-chain checks."""

import asyncio
from collections.abc import Sequence
from typing import Any

from web3 import AsyncWeb3
from web3.types import LogReceipt

from exitdrill.exceptions import ContractCallError, ValidationError
from exitdrill.inspector import call_contract_view, diagnose_contract_call_error
from exitdrill.logs import fetch_logs_chunked, find_contract_deployment_block
from exitdrill.protocols.yearn_v3.abi import YEARN_V3_VAULT_ABI
from exitdrill.protocols.yearn_v3.models import YearnV3StrategyDiscovery
from exitdrill.validation import (
    validate_address,
    validate_block_number,
    validate_non_negative_int,
)

STRATEGY_CHANGED_TOPIC0 = AsyncWeb3.keccak(
    text="StrategyChanged(address,uint256)"
).to_0x_hex()


def _validate_positive_int(value: int, *, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValidationError(
            f"{field_name} must be a positive integer, got {value!r}."
        )
    return value


def _topic_to_bytes32(topic: Any) -> bytes:
    if isinstance(topic, (bytes, bytearray)):
        raw = bytes(topic)
    elif isinstance(topic, str) and topic.startswith(("0x", "0X")):
        try:
            raw = bytes.fromhex(topic[2:])
        except ValueError as exc:
            raise ValidationError(f"Invalid hex log topic: {topic!r}.") from exc
    else:
        raise ValidationError(f"Invalid log topic format: {topic!r}.")

    if len(raw) != 32:
        raise ValidationError(f"Expected 32-byte log topic, got {len(raw)} bytes.")
    return raw


def _decode_strategy_changed_strategy(log: LogReceipt) -> str:
    """Extract and validate the indexed strategy address from a StrategyChanged log."""
    topics = log.get("topics")
    if not isinstance(topics, (list, tuple)) or len(topics) < 3:
        raise ValidationError(
            f"StrategyChanged log expected at least 3 topics, got {topics!r}."
        )

    topic0_hex = f"0x{_topic_to_bytes32(topics[0]).hex()}"
    if topic0_hex.lower() != STRATEGY_CHANGED_TOPIC0.lower():
        raise ValidationError(
            f"Unexpected event topic0 {topic0_hex!r}; expected {STRATEGY_CHANGED_TOPIC0!r}."
        )

    strategy_topic = _topic_to_bytes32(topics[1])
    if strategy_topic[:12] != b"\x00" * 12:
        raise ValidationError(
            "Invalid indexed address topic in StrategyChanged log (non-zero padding)."
        )

    # Validate change_type topic is a well-formed 32-byte uint256 word.
    _topic_to_bytes32(topics[2])

    return validate_address(f"0x{strategy_topic[-20:].hex()}")


async def _fetch_default_queue(
    w3: AsyncWeb3,
    vault: Any,
    checksum_vault: str,
    block_number: int,
) -> tuple[str, ...]:
    try:
        raw_default_queue = await call_contract_view(
            vault, checksum_vault, "get_default_queue", block_number
        )
    except ContractCallError as exc:
        await diagnose_contract_call_error(w3, exc, protocol_name="Yearn V3")

    return tuple(validate_address(address) for address in raw_default_queue)


async def _fetch_strategy_activation(
    w3: AsyncWeb3,
    vault: Any,
    checksum_vault: str,
    strategy_address: str,
    block_number: int,
) -> int:
    try:
        raw_params = await call_contract_view(
            vault, checksum_vault, "strategies", block_number, strategy_address
        )
    except ContractCallError as exc:
        await diagnose_contract_call_error(w3, exc, protocol_name="Yearn V3")

    if not isinstance(raw_params, (tuple, list)) or len(raw_params) != 4:
        raise ValidationError(
            f"Expected 4-tuple from strategies({strategy_address}) "
            f"at {checksum_vault} (block {block_number}), got {raw_params!r}."
        )

    return validate_non_negative_int(raw_params[0], field_name="activation")


async def discover_yearn_v3_strategies(
    w3: AsyncWeb3,
    vault_address: str,
    block_number: int,
    *,
    from_block: int | None = None,
    chunk_size: int | None = None,
    min_chunk_size: int = 1,
    max_concurrency: int | None = None,
    extra_candidates: Sequence[str] = (),
) -> YearnV3StrategyDiscovery:
    """Discover all active and revoked Yearn V3 strategies at a pinned historical block."""
    validate_block_number(block_number)
    checksum_vault = validate_address(vault_address)

    if from_block is not None:
        validate_block_number(from_block)
        if from_block > block_number:
            raise ValidationError(
                f"from_block ({from_block}) must be less than or equal to "
                f"block_number ({block_number})."
            )

    if chunk_size is not None:
        _validate_positive_int(chunk_size, field_name="chunk_size")
    _validate_positive_int(min_chunk_size, field_name="min_chunk_size")
    if max_concurrency is not None:
        _validate_positive_int(max_concurrency, field_name="max_concurrency")

    if isinstance(extra_candidates, (str, bytes)):
        raise ValidationError(
            "extra_candidates must be a sequence of addresses, not a string or bytes."
        )
    validated_extras = tuple(validate_address(address) for address in extra_candidates)

    vault = w3.eth.contract(address=checksum_vault, abi=YEARN_V3_VAULT_ABI)

    if from_block is None:
        # Fail fast on non-Yearn contracts or EOAs in 1-2 RPCs before binary search.
        default_queue = await _fetch_default_queue(
            w3, vault, checksum_vault, block_number
        )
        scan_from_block = await find_contract_deployment_block(
            w3, checksum_vault, block_number
        )
        logs = await fetch_logs_chunked(
            w3,
            address=checksum_vault,
            topics=[STRATEGY_CHANGED_TOPIC0],
            from_block=scan_from_block,
            to_block=block_number,
            chunk_size=chunk_size,
            min_chunk_size=min_chunk_size,
            max_concurrency=max_concurrency,
        )
    else:
        scan_from_block = from_block
        default_queue, logs = await asyncio.gather(
            _fetch_default_queue(w3, vault, checksum_vault, block_number),
            fetch_logs_chunked(
                w3,
                address=checksum_vault,
                topics=[STRATEGY_CHANGED_TOPIC0],
                from_block=scan_from_block,
                to_block=block_number,
                chunk_size=chunk_size,
                min_chunk_size=min_chunk_size,
                max_concurrency=max_concurrency,
            ),
        )

    log_strategies = tuple(
        dict.fromkeys(_decode_strategy_changed_strategy(log) for log in logs)
    )
    queue_unique = tuple(dict.fromkeys(default_queue))
    queue_set = set(queue_unique)

    all_candidates = tuple(
        dict.fromkeys((*queue_unique, *log_strategies, *validated_extras))
    )

    if not all_candidates:
        return YearnV3StrategyDiscovery(
            vault_address=checksum_vault,
            block_number=block_number,
            from_block=scan_from_block,
            default_queue=default_queue,
            active_strategies=(),
            revoked_strategies=(),
            off_queue_active_strategies=(),
            inactive_queue_strategies=(),
        )

    if max_concurrency is None:
        activations = await asyncio.gather(
            *(
                _fetch_strategy_activation(
                    w3, vault, checksum_vault, candidate, block_number
                )
                for candidate in all_candidates
            )
        )
    else:
        semaphore = asyncio.Semaphore(max_concurrency)

        async def _bounded_activation(candidate: str) -> int:
            async with semaphore:
                return await _fetch_strategy_activation(
                    w3, vault, checksum_vault, candidate, block_number
                )

        activations = await asyncio.gather(
            *(_bounded_activation(candidate) for candidate in all_candidates)
        )

    activation_by_strategy = dict(zip(all_candidates, activations, strict=True))

    active_strategies = tuple(
        address for address in all_candidates if activation_by_strategy[address] > 0
    )
    off_queue_active_strategies = tuple(
        address for address in active_strategies if address not in queue_set
    )
    inactive_queue_strategies = tuple(
        address for address in queue_unique if activation_by_strategy[address] == 0
    )
    revoked_strategies = tuple(
        address for address in log_strategies if activation_by_strategy[address] == 0
    )

    return YearnV3StrategyDiscovery(
        vault_address=checksum_vault,
        block_number=block_number,
        from_block=scan_from_block,
        default_queue=default_queue,
        active_strategies=active_strategies,
        revoked_strategies=revoked_strategies,
        off_queue_active_strategies=off_queue_active_strategies,
        inactive_queue_strategies=inactive_queue_strategies,
    )
