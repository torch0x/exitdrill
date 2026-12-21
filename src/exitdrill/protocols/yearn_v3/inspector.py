"""Concurrent historical state inspection for Yearn V3 vaults."""

import asyncio

from web3 import AsyncWeb3

from exitdrill.inspector import inspect_erc4626_vault
from exitdrill.protocols.yearn_v3.abi import YEARN_V3_VAULT_ABI
from exitdrill.protocols.yearn_v3.models import YearnV3VaultSnapshot
from exitdrill.rpc import validate_block_number


async def inspect_yearn_v3_vault(
    w3: AsyncWeb3,
    vault_address: str,
    block_number: int,
) -> YearnV3VaultSnapshot:
    """Inspect a Yearn V3 vault snapshot concurrently at a pinned historical block."""
    validate_block_number(block_number)
    checksum_address = AsyncWeb3.to_checksum_address(vault_address)

    vault = w3.eth.contract(address=checksum_address, abi=YEARN_V3_VAULT_ABI)

    (
        vault_snapshot,
        api_version,
        total_idle,
        total_debt,
        raw_default_queue,
        use_default_queue,
    ) = await asyncio.gather(
        inspect_erc4626_vault(w3, checksum_address, block_number),
        vault.functions.apiVersion().call(block_identifier=block_number),
        vault.functions.totalIdle().call(block_identifier=block_number),
        vault.functions.totalDebt().call(block_identifier=block_number),
        vault.functions.get_default_queue().call(block_identifier=block_number),
        vault.functions.use_default_queue().call(block_identifier=block_number),
    )

    default_queue = tuple(
        AsyncWeb3.to_checksum_address(address) for address in raw_default_queue
    )

    return YearnV3VaultSnapshot(
        vault=vault_snapshot,
        api_version=api_version,
        total_idle=total_idle,
        total_debt=total_debt,
        default_queue=default_queue,
        use_default_queue=use_default_queue,
    )
