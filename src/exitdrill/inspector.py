"""Protocol-independent concurrent on-chain state inspection for ERC-20 and ERC-4626."""

import asyncio
from typing import Any, NoReturn

from web3 import AsyncWeb3
from web3.exceptions import BadFunctionCallOutput, ContractLogicError

from exitdrill.abi.erc20 import ERC20_ABI
from exitdrill.abi.erc4626 import ERC4626_ABI
from exitdrill.exceptions import (
    ContractCallError,
    ContractNotFoundError,
    ProtocolMismatchError,
    ValidationError,
)
from exitdrill.models import ERC4626PositionSnapshot, TokenMetadata, VaultSnapshot
from exitdrill.rpc import get_block_context
from exitdrill.validation import (
    validate_address,
    validate_block_number,
    validate_decimals,
    validate_non_negative_int,
)


async def call_contract_view(
    contract: Any,
    address: str,
    function_name: str,
    block_number: int,
    *args: Any,
) -> Any:
    """Invoke a read-only contract function pinned to block_number with structured errors."""
    try:
        return await getattr(contract.functions, function_name)(*args).call(
            block_identifier=block_number
        )
    except BadFunctionCallOutput as exc:
        raise ContractCallError(
            f"Contract call {function_name}() returned invalid output "
            f"at {address} (block {block_number}).",
            address=address,
            function_name=function_name,
            block_number=block_number,
        ) from exc
    except ContractLogicError as exc:
        raise ContractCallError(
            f"Contract call {function_name}() reverted "
            f"at {address} (block {block_number}): {exc}",
            address=address,
            function_name=function_name,
            block_number=block_number,
        ) from exc


async def diagnose_contract_call_error(
    w3: AsyncWeb3,
    exc: ContractCallError,
    *,
    protocol_name: str | None = None,
) -> NoReturn:
    """Diagnose a failed contract call by lazily checking bytecode on BadFunctionCallOutput."""
    if isinstance(exc.__cause__, BadFunctionCallOutput):
        code = await w3.eth.get_code(exc.address, block_identifier=exc.block_number)
        if not code:
            raise ContractNotFoundError(
                f"No contract code found at {exc.address} at block {exc.block_number}."
            ) from exc

    if protocol_name is not None:
        raise ProtocolMismatchError(
            f"Contract at {exc.address} (block {exc.block_number}) does not appear "
            f"to implement {protocol_name}: {exc.function_name}() failed."
        ) from exc

    raise exc


async def inspect_token(
    w3: AsyncWeb3,
    token_address: str,
    block_number: int,
) -> TokenMetadata:
    """Inspect ERC-20 token metadata concurrently at a pinned historical block."""
    validate_block_number(block_number)
    checksum_address = validate_address(token_address)

    token = w3.eth.contract(address=checksum_address, abi=ERC20_ABI)

    try:
        name, symbol, decimals = await asyncio.gather(
            call_contract_view(token, checksum_address, "name", block_number),
            call_contract_view(token, checksum_address, "symbol", block_number),
            call_contract_view(token, checksum_address, "decimals", block_number),
        )
    except ContractCallError as exc:
        await diagnose_contract_call_error(w3, exc)

    if not isinstance(name, str) or not isinstance(symbol, str):
        raise ValidationError(
            f"Token metadata name/symbol must be strings at {checksum_address} "
            f"(block {block_number})."
        )
    validated_decimals = validate_decimals(decimals)

    return TokenMetadata(
        address=checksum_address,
        name=name,
        symbol=symbol,
        decimals=validated_decimals,
    )


async def inspect_erc4626_vault(
    w3: AsyncWeb3,
    vault_address: str,
    block_number: int,
) -> VaultSnapshot:
    """Inspect an ERC-4626 vault snapshot at a pinned historical block using 2-wave concurrency."""
    validate_block_number(block_number)
    checksum_address = validate_address(vault_address)

    vault = w3.eth.contract(address=checksum_address, abi=ERC4626_ABI)

    # Wave 1: fetch block context and all independent ERC-4626 vault fields concurrently.
    try:
        (
            block,
            name,
            symbol,
            decimals,
            asset_address,
            total_assets,
            total_supply,
        ) = await asyncio.gather(
            get_block_context(w3, block_number),
            call_contract_view(vault, checksum_address, "name", block_number),
            call_contract_view(vault, checksum_address, "symbol", block_number),
            call_contract_view(vault, checksum_address, "decimals", block_number),
            call_contract_view(vault, checksum_address, "asset", block_number),
            call_contract_view(vault, checksum_address, "totalAssets", block_number),
            call_contract_view(vault, checksum_address, "totalSupply", block_number),
        )
    except ContractCallError as exc:
        await diagnose_contract_call_error(w3, exc)

    if not isinstance(name, str) or not isinstance(symbol, str):
        raise ValidationError(
            f"Vault metadata name/symbol must be strings at {checksum_address} "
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

    # Wave 2: inspect the underlying ERC-20 asset discovered in Wave 1.
    asset = await inspect_token(w3, validated_asset_address, block_number)

    return VaultSnapshot(
        address=checksum_address,
        name=name,
        symbol=symbol,
        decimals=validated_decimals,
        asset=asset,
        block=block,
        total_assets=validated_total_assets,
        total_supply=validated_total_supply,
    )


async def inspect_erc4626_position(
    w3: AsyncWeb3,
    vault_address: str,
    owner_address: str,
    block_number: int,
) -> ERC4626PositionSnapshot:
    """Inspect an owner's ERC-4626 share position and withdrawal limits at a pinned block."""
    validate_block_number(block_number)
    checksum_vault = validate_address(vault_address)
    checksum_owner = validate_address(owner_address)

    vault = w3.eth.contract(address=checksum_vault, abi=ERC4626_ABI)

    # Wave 1: fetch share balance and ERC-4626 withdrawal/redemption limits concurrently.
    try:
        shares, max_withdraw, max_redeem = await asyncio.gather(
            call_contract_view(
                vault, checksum_vault, "balanceOf", block_number, checksum_owner
            ),
            call_contract_view(
                vault, checksum_vault, "maxWithdraw", block_number, checksum_owner
            ),
            call_contract_view(
                vault, checksum_vault, "maxRedeem", block_number, checksum_owner
            ),
        )
    except ContractCallError as exc:
        await diagnose_contract_call_error(w3, exc)

    validated_shares = validate_non_negative_int(shares, field_name="shares")
    validated_max_withdraw = validate_non_negative_int(
        max_withdraw, field_name="max_withdraw"
    )
    validated_max_redeem = validate_non_negative_int(
        max_redeem, field_name="max_redeem"
    )

    # Wave 2: convert held shares to underlying assets (skip RPC when shares == 0).
    if validated_shares == 0:
        validated_assets_value = 0
    else:
        try:
            assets_value = await call_contract_view(
                vault,
                checksum_vault,
                "convertToAssets",
                block_number,
                validated_shares,
            )
        except ContractCallError as exc:
            await diagnose_contract_call_error(w3, exc)
        validated_assets_value = validate_non_negative_int(
            assets_value, field_name="assets_value"
        )

    return ERC4626PositionSnapshot(
        vault_address=checksum_vault,
        owner=checksum_owner,
        block_number=block_number,
        shares=validated_shares,
        assets_value=validated_assets_value,
        max_withdraw=validated_max_withdraw,
        max_redeem=validated_max_redeem,
    )
