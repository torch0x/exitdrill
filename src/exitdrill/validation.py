"""Shared input and decoded on-chain data validation helpers."""

from web3 import AsyncWeb3

from exitdrill.exceptions import ValidationError

ZERO_ADDRESS = "0x0000000000000000000000000000000000000000"


def validate_block_number(block_number: int) -> None:
    """Validate that block_number is a non-negative integer (excluding bool)."""
    if (
        isinstance(block_number, bool)
        or not isinstance(block_number, int)
        or block_number < 0
    ):
        raise ValidationError(
            f"block_number must be a non-negative integer, got {block_number!r}."
        )


def validate_address(address: str, *, allow_zero: bool = False) -> str:
    """Validate and normalize an Ethereum address to EIP-55 checksum format."""
    if not isinstance(address, str):
        raise ValidationError(
            f"Ethereum address must be a string, got {type(address).__name__}."
        )

    try:
        checksum_address = AsyncWeb3.to_checksum_address(address)
    except (TypeError, ValueError) as exc:
        raise ValidationError(f"Invalid Ethereum address: {address!r}.") from exc

    if not allow_zero and checksum_address == ZERO_ADDRESS:
        raise ValidationError("Zero address is not allowed.")

    return checksum_address


def validate_decimals(decimals: int) -> int:
    """Validate that token or vault decimals are an integer within uint8 range (0..255)."""
    if (
        isinstance(decimals, bool)
        or not isinstance(decimals, int)
        or not 0 <= decimals <= 255
    ):
        raise ValidationError(
            f"decimals must be an integer between 0 and 255, got {decimals!r}."
        )
    return decimals


def validate_non_negative_int(value: int, *, field_name: str) -> int:
    """Validate that an on-chain integer accounting field is a non-negative int."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValidationError(
            f"{field_name} must be a non-negative integer, got {value!r}."
        )
    return value
