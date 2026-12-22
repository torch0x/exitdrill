"""Protocol-independent token metadata models."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class TokenMetadata:
    address: str
    name: str
    symbol: str
    decimals: int
