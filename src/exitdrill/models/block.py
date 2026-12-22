"""Historical Ethereum block context models."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class BlockContext:
    number: int
    hash: str
    timestamp: int
