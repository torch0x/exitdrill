"""Protocol-independent liquidity analysis and withdrawal waterfall models."""

from dataclasses import dataclass

BPS_SCALE = 10_000


def to_bps(numerator: int, denominator: int) -> int | None:
    """Compute conservative floor-rounded basis points (10_000 = 100.00%), or None if denominator == 0."""
    if denominator == 0:
        return None
    return (numerator * BPS_SCALE) // denominator


@dataclass(frozen=True, slots=True)
class WithdrawalSourceEstimate:
    address: str
    name: str
    estimated_amount: int
    remaining_after: int


@dataclass(frozen=True, slots=True)
class WithdrawalWaterfallEstimate:
    requested_assets: int
    from_idle: int
    strategy_steps: tuple[WithdrawalSourceEstimate, ...]
    total_estimated_fulfilled: int
    estimated_shortfall: int
    is_fully_covered: bool
