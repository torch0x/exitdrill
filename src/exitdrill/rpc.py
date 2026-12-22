"""Asynchronous Ethereum RPC client and historical block context retrieval."""

from web3 import AsyncHTTPProvider, AsyncWeb3
from web3.exceptions import BlockNotFound

from exitdrill.exceptions import BlockNotFoundError, ValidationError
from exitdrill.models import BlockContext
from exitdrill.validation import validate_block_number

__all__ = ["create_rpc_client", "get_block_context", "validate_block_number"]


async def create_rpc_client(rpc_url: str) -> AsyncWeb3:
    """Create and validate an asynchronous Ethereum mainnet RPC client. The caller is responsible for disconnecting the provider."""
    w3 = AsyncWeb3(AsyncHTTPProvider(rpc_url, request_kwargs={"timeout": 10}))

    try:
        if not await w3.is_connected():
            raise ConnectionError("RPC is not available.")

        chain_id = await w3.eth.chain_id
        if chain_id != 1:
            raise ValueError(
                f"Expected Ethereum Mainnet (chain ID = 1), got chain ID {chain_id}."
            )

    except BaseException:
        await w3.provider.disconnect()
        raise

    return w3


async def get_block_context(w3: AsyncWeb3, block_number: int) -> BlockContext:
    """Fetch and validate historical block metadata for the given block number."""
    validate_block_number(block_number)

    try:
        block_data = await w3.eth.get_block(
            block_identifier=block_number, full_transactions=False
        )
    except BlockNotFound as exc:
        raise BlockNotFoundError(f"Block {block_number} not found.") from exc

    if block_data is None:
        raise BlockNotFoundError(f"Block {block_number} not found.")

    returned_number = block_data.get("number")
    raw_hash = block_data.get("hash")
    block_timestamp = block_data.get("timestamp")

    if returned_number is None or raw_hash is None or block_timestamp is None:
        raise ValidationError(
            f"Incomplete block data returned for block {block_number}."
        )

    if returned_number != block_number:
        raise ValidationError(
            f"Expected block number {block_number}, got {returned_number}."
        )

    block_hash = (
        raw_hash.to_0x_hex()
        if hasattr(raw_hash, "to_0x_hex")
        else f"0x{raw_hash.hex()}"
    )

    return BlockContext(
        number=returned_number, hash=block_hash, timestamp=block_timestamp
    )
