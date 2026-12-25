"""Yearn V3 protocol-specific vault, strategy, discovery, and liquidity models."""

from dataclasses import dataclass
from enum import StrEnum

from exitdrill.models import ERC4626PositionSnapshot, VaultSnapshot


class LiquidityRiskFlag(StrEnum):
    ZERO_IDLE = "zero_idle"
    OFF_QUEUE_DEBT = "off_queue_debt"
    LOCKED_STRATEGY_DEBT = "locked_strategy_debt"
    UNREALIZED_LOSS = "unrealized_loss"
    UNACCOUNTED_DEBT = "unaccounted_debt"
    VAULT_ACCOUNTING_GAP = "vault_accounting_gap"
    DUPLICATE_QUEUE_ENTRY = "duplicate_queue_entry"
    MISSING_QUEUE_STRATEGY = "missing_queue_strategy"
    ASSET_MISMATCH = "asset_mismatch"
    INACTIVE_STRATEGY_WITH_DEBT = "inactive_strategy_with_debt"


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


@dataclass(frozen=True, slots=True)
class YearnV3StrategyLiquidity:
    strategy: YearnV3StrategySnapshot
    in_default_queue: bool
    queue_index: int | None
    estimated_withdrawable: int
    locked_debt: int
    unrealized_pnl: int
    withdrawable_debt_ratio_bps: int | None
    debt_limit_utilization_bps: int | None
    vault_share_of_strategy_bps: int | None


@dataclass(frozen=True, slots=True)
class YearnV3LiquidityReport:
    vault: YearnV3VaultSnapshot
    discovery: YearnV3StrategyDiscovery | None
    strategies: tuple[YearnV3StrategyLiquidity, ...]
    queue_strategies: tuple[YearnV3StrategyLiquidity, ...]
    off_queue_strategies: tuple[YearnV3StrategyLiquidity, ...]
    total_assets: int
    total_idle: int
    total_debt: int
    discovered_debt: int
    unaccounted_debt: int
    vault_accounting_gap: int
    queue_debt: int
    queue_estimated_withdrawable: int
    queue_locked_debt: int
    off_queue_debt: int
    off_queue_estimated_withdrawable: int
    off_queue_locked_debt: int
    default_path_estimated_liquidity: int
    total_estimated_withdrawable: int
    total_locked_debt: int
    total_unrealized_pnl: int
    idle_ratio_bps: int | None
    default_path_coverage_bps: int | None
    total_coverage_bps: int | None
    off_queue_debt_ratio_bps: int | None
    duplicate_queue_strategies: tuple[str, ...]
    missing_queue_strategies: tuple[str, ...]
    asset_mismatch_strategies: tuple[str, ...]
    inactive_strategies_with_debt: tuple[str, ...]
    risk_flags: tuple[LiquidityRiskFlag, ...]

    @property
    def is_debt_reconciled(self) -> bool:
        return self.unaccounted_debt == 0
