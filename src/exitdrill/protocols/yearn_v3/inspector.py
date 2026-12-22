"""Concurrent historical state inspection for Yearn V3 vaults and strategies."""

import asyncio
from collections.abc import Sequence

from web3 import AsyncWeb3

from exitdrill.abi.erc4626 import ERC4626_ABI
from exitdrill.exceptions import (
    ContractCallError,
    ProtocolMismatchError,
    ValidationError,
)
from exitdrill.inspector import (
    call_contract_view,
    diagnose_contract_call_error,
    inspect_erc4626_position,
    inspect_erc4626_vault,
)
from exitdrill.protocols.yearn_v3.abi import YEARN_V3_VAULT_ABI
from exitdrill.protocols.yearn_v3.models import (
    YearnV3StrategyParams,
    YearnV3StrategySnapshot,
    YearnV3VaultSnapshot,
)
from exitdrill.validation import (
    validate_address,
    validate_block_number,
    validate_decimals,
    validate_non_negative_int,
)

_POSITION_FUNCTIONS = frozenset(
    {"balanceOf", "maxWithdraw", "maxRedeem", "convertToAssets"}
)


async def inspect_yearn_v3_vault(
    w3: AsyncWeb3,
    vault_address: str,
    block_number: int,
) -> YearnV3VaultSnapshot:
    """Inspect a Yearn V3 vault snapshot concurrently at a pinned historical block."""
    validate_block_number(block_number)
    checksum_address = validate_address(vault_address)

    vault = w3.eth.contract(address=checksum_address, abi=YEARN_V3_VAULT_ABI)

    try:
        (
            vault_snapshot,
            api_version,
            total_idle,
            total_debt,
            raw_default_queue,
            use_default_queue,
        ) = await asyncio.gather(
            inspect_erc4626_vault(w3, checksum_address, block_number),
            call_contract_view(vault, checksum_address, "apiVersion", block_number),
            call_contract_view(vault, checksum_address, "totalIdle", block_number),
            call_contract_view(vault, checksum_address, "totalDebt", block_number),
            call_contract_view(
                vault, checksum_address, "get_default_queue", block_number
            ),
            call_contract_view(
                vault, checksum_address, "use_default_queue", block_number
            ),
        )
    except ContractCallError as exc:
        if exc.address != checksum_address:
            raise
        await diagnose_contract_call_error(w3, exc, protocol_name="Yearn V3")

    if not isinstance(api_version, str) or not api_version.startswith("3."):
        raise ProtocolMismatchError(
            f"Expected Yearn V3 vault (apiVersion '3.x') at {checksum_address} "
            f"(block {block_number}), got {api_version!r}."
        )

    validated_total_idle = validate_non_negative_int(
        total_idle, field_name="total_idle"
    )
    validated_total_debt = validate_non_negative_int(
        total_debt, field_name="total_debt"
    )
    if not isinstance(use_default_queue, bool):
        raise ValidationError(
            f"use_default_queue must be a bool, got {use_default_queue!r}."
        )

    default_queue = tuple(validate_address(address) for address in raw_default_queue)

    return YearnV3VaultSnapshot(
        vault=vault_snapshot,
        api_version=api_version,
        total_idle=validated_total_idle,
        total_debt=validated_total_debt,
        default_queue=default_queue,
        use_default_queue=use_default_queue,
    )


async def inspect_yearn_v3_strategy(
    w3: AsyncWeb3,
    vault_address: str,
    strategy_address: str,
    block_number: int,
) -> YearnV3StrategySnapshot:
    """Inspect a Yearn V3 strategy's vault accounting and ERC-4626 liquidity state."""
    validate_block_number(block_number)
    checksum_vault = validate_address(vault_address)
    checksum_strategy = validate_address(strategy_address)

    vault = w3.eth.contract(address=checksum_vault, abi=YEARN_V3_VAULT_ABI)
    strategy = w3.eth.contract(address=checksum_strategy, abi=ERC4626_ABI)

    try:
        (
            raw_params,
            name,
            symbol,
            decimals,
            asset_address,
            total_assets,
            total_supply,
            position,
        ) = await asyncio.gather(
            call_contract_view(
                vault, checksum_vault, "strategies", block_number, checksum_strategy
            ),
            call_contract_view(strategy, checksum_strategy, "name", block_number),
            call_contract_view(strategy, checksum_strategy, "symbol", block_number),
            call_contract_view(strategy, checksum_strategy, "decimals", block_number),
            call_contract_view(strategy, checksum_strategy, "asset", block_number),
            call_contract_view(
                strategy, checksum_strategy, "totalAssets", block_number
            ),
            call_contract_view(
                strategy, checksum_strategy, "totalSupply", block_number
            ),
            inspect_erc4626_position(
                w3, checksum_strategy, checksum_vault, block_number
            ),
        )
    except ContractCallError as exc:
        if exc.address == checksum_vault and exc.function_name == "strategies":
            await diagnose_contract_call_error(w3, exc, protocol_name="Yearn V3")
        if exc.function_name in _POSITION_FUNCTIONS:
            raise
        await diagnose_contract_call_error(w3, exc)

    if not isinstance(raw_params, (tuple, list)) or len(raw_params) != 4:
        raise ValidationError(
            f"Expected 4-tuple from strategies({checksum_strategy}) "
            f"at {checksum_vault} (block {block_number}), got {raw_params!r}."
        )
    activation, last_report, current_debt, max_debt = raw_params
    params = YearnV3StrategyParams(
        activation=validate_non_negative_int(activation, field_name="activation"),
        last_report=validate_non_negative_int(last_report, field_name="last_report"),
        current_debt=validate_non_negative_int(current_debt, field_name="current_debt"),
        max_debt=validate_non_negative_int(max_debt, field_name="max_debt"),
    )

    if not isinstance(name, str) or not isinstance(symbol, str):
        raise ValidationError(
            f"Strategy metadata name/symbol must be strings at {checksum_strategy} "
            f"(block {block_number})."
        )
    validated_decimals = validate_decimals(decimals)
    validated_asset_address = validate_address(asset_address)
    validated_total_assets = validate_non_negative_int(
        total_assets, field_name="total_assets"
    )
    validated_total_supply = validate_non_negative_int(
        total_supply, field_name="total_supply"
    )

    return YearnV3StrategySnapshot(
        address=checksum_strategy,
        vault_address=checksum_vault,
        block_number=block_number,
        name=name,
        symbol=symbol,
        decimals=validated_decimals,
        asset_address=validated_asset_address,
        total_assets=validated_total_assets,
        total_supply=validated_total_supply,
        params=params,
        position=position,
    )


async def inspect_yearn_v3_strategies(
    w3: AsyncWeb3,
    vault_address: str,
    strategy_addresses: Sequence[str],
    block_number: int,
    *,
    max_concurrency: int | None = None,
) -> tuple[YearnV3StrategySnapshot, ...]:
    """Inspect multiple Yearn V3 strategies concurrently, preserving 1-to-1 order and length."""
    validate_block_number(block_number)
    checksum_vault = validate_address(vault_address)

    if max_concurrency is not None and (
        isinstance(max_concurrency, bool)
        or not isinstance(max_concurrency, int)
        or max_concurrency < 1
    ):
        raise ValidationError(
            f"max_concurrency must be a positive integer or None, got {max_concurrency!r}."
        )

    if isinstance(strategy_addresses, (str, bytes)):
        raise ValidationError(
            "strategy_addresses must be a sequence of addresses, not a string or bytes."
        )

    checksum_strategies = tuple(
        validate_address(address) for address in strategy_addresses
    )
    if not checksum_strategies:
        return ()

    if max_concurrency is None:
        snapshots = await asyncio.gather(
            *(
                inspect_yearn_v3_strategy(w3, checksum_vault, strategy, block_number)
                for strategy in checksum_strategies
            )
        )
        return tuple(snapshots)

    semaphore = asyncio.Semaphore(max_concurrency)

    async def _bounded_inspect(strategy_address: str) -> YearnV3StrategySnapshot:
        async with semaphore:
            return await inspect_yearn_v3_strategy(
                w3, checksum_vault, strategy_address, block_number
            )

    snapshots = await asyncio.gather(
        *(_bounded_inspect(strategy) for strategy in checksum_strategies)
    )
    return tuple(snapshots)
