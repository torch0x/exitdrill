"""Protocol-independent ERC-4626 vault snapshot models."""

from dataclasses import dataclass

from exitdrill.models.block import BlockContext
from exitdrill.models.token import TokenMetadata


@dataclass(frozen=True, slots=True)
class VaultSnapshot:
    address: str
    name: str
    symbol: str
    decimals: int
    asset: TokenMetadata
    block: BlockContext
    total_assets: int
    total_supply: int
