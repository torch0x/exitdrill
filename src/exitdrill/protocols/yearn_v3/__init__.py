"""Yearn V3 protocol integration."""

from exitdrill.protocols.yearn_v3.abi import (
    STRATEGY_CHANGE_ADDED,
    STRATEGY_CHANGE_REVOKED,
    YEARN_V3_VAULT_ABI,
)
from exitdrill.protocols.yearn_v3.analysis import (
    analyze_yearn_v3_liquidity,
    estimate_yearn_v3_withdrawal_waterfall,
)
from exitdrill.protocols.yearn_v3.discovery import (
    STRATEGY_CHANGED_TOPIC0,
    discover_yearn_v3_strategies,
)
from exitdrill.protocols.yearn_v3.inspector import (
    inspect_yearn_v3_strategies,
    inspect_yearn_v3_strategy,
    inspect_yearn_v3_vault,
)
from exitdrill.protocols.yearn_v3.models import (
    LiquidityRiskFlag,
    YearnV3LiquidityReport,
    YearnV3StrategyDiscovery,
    YearnV3StrategyLiquidity,
    YearnV3StrategyParams,
    YearnV3StrategySnapshot,
    YearnV3VaultSnapshot,
)

__all__ = [
    "STRATEGY_CHANGED_TOPIC0",
    "STRATEGY_CHANGE_ADDED",
    "STRATEGY_CHANGE_REVOKED",
    "YEARN_V3_VAULT_ABI",
    "LiquidityRiskFlag",
    "YearnV3LiquidityReport",
    "YearnV3StrategyDiscovery",
    "YearnV3StrategyLiquidity",
    "YearnV3StrategyParams",
    "YearnV3StrategySnapshot",
    "YearnV3VaultSnapshot",
    "analyze_yearn_v3_liquidity",
    "discover_yearn_v3_strategies",
    "estimate_yearn_v3_withdrawal_waterfall",
    "inspect_yearn_v3_strategies",
    "inspect_yearn_v3_strategy",
    "inspect_yearn_v3_vault",
]
