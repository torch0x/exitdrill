"""Protocol-independent concurrent on-chain state inspection for ERC-20 and ERC-4626."""

import asyncio

from web3 import AsyncWeb3

from exitdrill.abi.erc20 import ERC20_ABI
from exitdrill.abi.erc4626 import ERC4626_ABI
from exitdrill.models import TokenMetadata, VaultSnapshot
from exitdrill.rpc import get_block_context, validate_block_number


async def inspect_token(
    w3: AsyncWeb3,
    token_address: str,
    block_number: int,
) -> TokenMetadata:
    """Inspect ERC-20 token metadata concurrently at a pinned historical block."""
    validate_block_number(block_number)
    checksum_address = AsyncWeb3.to_checksum_address(token_address)

    token = w3.eth.contract(address=checksum_address, abi=ERC20_ABI)

    name, symbol, decimals = await asyncio.gather(
        token.functions.name().call(block_identifier=block_number),
        token.functions.symbol().call(block_identifier=block_number),
        token.functions.decimals().call(block_identifier=block_number),
    )

    return TokenMetadata(
        address=checksum_address,
        name=name,
        symbol=symbol,
        decimals=decimals,
    )


async def inspect_erc4626_vault(
    w3: AsyncWeb3,
    vault_address: str,
    block_number: int,
) -> VaultSnapshot:
    """Inspect an ERC-4626 vault snapshot at a pinned historical block using 2-wave concurrency."""
    validate_block_number(block_number)
    checksum_address = AsyncWeb3.to_checksum_address(vault_address)

    vault = w3.eth.contract(address=checksum_address, abi=ERC4626_ABI)

    # Wave 1: fetch block context and all independent ERC-4626 vault fields concurrently.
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
        vault.functions.name().call(block_identifier=block_number),
        vault.functions.symbol().call(block_identifier=block_number),
        vault.functions.decimals().call(block_identifier=block_number),
        vault.functions.asset().call(block_identifier=block_number),
        vault.functions.totalAssets().call(block_identifier=block_number),
        vault.functions.totalSupply().call(block_identifier=block_number),
    )

    # Wave 2: inspect the underlying ERC-20 asset discovered in Wave 1.
    asset = await inspect_token(w3, asset_address, block_number)

    return VaultSnapshot(
        address=checksum_address,
        name=name,
        symbol=symbol,
        decimals=decimals,
        asset=asset,
        block=block,
        total_assets=total_assets,
        total_supply=total_supply,
    )
