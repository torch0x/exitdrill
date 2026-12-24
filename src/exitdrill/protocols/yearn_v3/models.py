"""Yearn V3 protocol-specific vault and strategy snapshot models."""

from dataclasses import dataclass

from exitdrill.models import ERC4626PositionSnapshot, VaultSnapshot


@dataclass(frozen=True, slots=True)
class YearnV3VaultSnapshot:
    vault: VaultSnapshot
    api_version: str
    total_idle: int
    total_debt: int
    default_queue: tuple[str, ...]
    use_default_queue: bool


@dataclass(frozen=True, slots=True)
class YearnV3StrategyParams:
    activation: int
    last_report: int
    current_debt: int
    max_debt: int

    @property
    def is_active(self) -> bool:
        return self.activation > 0


@dataclass(frozen=True, slots=True)
class YearnV3StrategySnapshot:
    address: str
    vault_address: str
    block_number: int
    name: str
    symbol: str
    decimals: int
    asset_address: str
    total_assets: int
    total_supply: int
    params: YearnV3StrategyParams
    position: ERC4626PositionSnapshot


@dataclass(frozen=True, slots=True)
class YearnV3StrategyDiscovery:
    vault_address: str
    block_number: int
    from_block: int
    default_queue: tuple[str, ...]
    active_strategies: tuple[str, ...]
    revoked_strategies: tuple[str, ...]
    off_queue_active_strategies: tuple[str, ...]
    inactive_queue_strategies: tuple[str, ...]
