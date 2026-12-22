"""Protocol-independent ERC-4626 holder position snapshot models."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ERC4626PositionSnapshot:
    vault_address: str
    owner: str
    block_number: int
    shares: int
    assets_value: int
    max_withdraw: int
    max_redeem: int
