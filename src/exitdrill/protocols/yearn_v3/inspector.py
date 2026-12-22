"""Concurrent historical state inspection for Yearn V3 vaults."""

import asyncio

from web3 import AsyncWeb3

from exitdrill.exceptions import (
    ContractCallError,
    ProtocolMismatchError,
    ValidationError,
)
from exitdrill.inspector import (
    call_contract_view,
    diagnose_contract_call_error,
    inspect_erc4626_vault,
)
from exitdrill.protocols.yearn_v3.abi import YEARN_V3_VAULT_ABI
from exitdrill.protocols.yearn_v3.models import YearnV3VaultSnapshot
from exitdrill.validation import (
    validate_address,
    validate_block_number,
    validate_non_negative_int,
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
