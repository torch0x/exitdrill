"""Yearn V3 protocol integration."""

from exitdrill.protocols.yearn_v3.abi import YEARN_V3_VAULT_ABI
from exitdrill.protocols.yearn_v3.inspector import (
    inspect_yearn_v3_strategies,
    inspect_yearn_v3_strategy,
    inspect_yearn_v3_vault,
)
from exitdrill.protocols.yearn_v3.models import (
    YearnV3StrategyParams,
    YearnV3StrategySnapshot,
    YearnV3VaultSnapshot,
)

__all__ = [
    "YEARN_V3_VAULT_ABI",
    "YearnV3StrategyParams",
    "YearnV3StrategySnapshot",
    "YearnV3VaultSnapshot",
    "inspect_yearn_v3_strategies",
    "inspect_yearn_v3_strategy",
    "inspect_yearn_v3_vault",
]
