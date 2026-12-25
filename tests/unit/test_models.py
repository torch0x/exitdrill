from dataclasses import FrozenInstanceError

import pytest

from exitdrill.models import (
    BPS_SCALE,
    BlockContext,
    ERC4626PositionSnapshot,
    TokenMetadata,
    VaultSnapshot,
    WithdrawalSourceEstimate,
    WithdrawalWaterfallEstimate,
    to_bps,
)


@pytest.fixture
def sample_block() -> BlockContext:
    return BlockContext(number=123456, hash="0x1234abcd5678", timestamp=123456789)


@pytest.fixture
def sample_token() -> TokenMetadata:
    return TokenMetadata(address="0xaddress", name="token", symbol="tkn", decimals=6)


@pytest.fixture
def sample_vault(
    sample_token: TokenMetadata, sample_block: BlockContext
) -> VaultSnapshot:
    return VaultSnapshot(
        address="0xVaultAddress",
        name="vault",
        symbol="vlt",
        decimals=12,
        asset=sample_token,
        block=sample_block,
        total_assets=1000,
        total_supply=1000,
    )


def test_models_dataclasses_immutability(
    sample_block: BlockContext, sample_token: TokenMetadata, sample_vault: VaultSnapshot
):
    with pytest.raises(FrozenInstanceError):
        sample_block.number = 654321

    with pytest.raises(FrozenInstanceError):
        sample_token.decimals = 12

    with pytest.raises(FrozenInstanceError):
        sample_vault.decimals = 15


def test_models_use_slots(
    sample_block: BlockContext,
    sample_token: TokenMetadata,
    sample_vault: VaultSnapshot,
):
    for instance in (sample_block, sample_token, sample_vault):
        assert not hasattr(instance, "__dict__")


def test_vault_snapshot_composition_and_equality(sample_vault: VaultSnapshot):
    duplicate = VaultSnapshot(
        address="0xVaultAddress",
        name="vault",
        symbol="vlt",
        decimals=12,
        asset=TokenMetadata(
            address="0xaddress",
            name="token",
            symbol="tkn",
            decimals=6,
        ),
        block=BlockContext(
            number=123456,
            hash="0x1234abcd5678",
            timestamp=123456789,
        ),
        total_assets=1000,
        total_supply=1000,
    )

    assert sample_vault == duplicate
    assert sample_vault is not duplicate
    assert sample_vault.asset.symbol == "tkn"
    assert sample_vault.block.number == 123456


def test_erc4626_position_snapshot_immutability_slots_and_hashability():
    position = ERC4626PositionSnapshot(
        vault_address="0xVaultAddress",
        owner="0xOwnerAddress",
        block_number=26_177_300,
        shares=500_000,
        assets_value=510_000,
        max_withdraw=400_000,
        max_redeem=392_156,
    )
    duplicate = ERC4626PositionSnapshot(
        vault_address="0xVaultAddress",
        owner="0xOwnerAddress",
        block_number=26_177_300,
        shares=500_000,
        assets_value=510_000,
        max_withdraw=400_000,
        max_redeem=392_156,
    )

    with pytest.raises(FrozenInstanceError):
        position.shares = 0

    assert not hasattr(position, "__dict__")
    assert position == duplicate
    assert position is not duplicate
    assert hash(position) == hash(duplicate)


def test_to_bps_conservative_floor_and_edge_cases():
    assert BPS_SCALE == 10_000
    assert to_bps(0, 1_000) == 0
    assert to_bps(500, 1_000) == 5_000
    assert to_bps(1_000, 1_000) == 10_000
    # Conservative floor rounding: 1/3 = 33.3333...% -> 3_333 bps, not 3_334.
    assert to_bps(1, 3) == 3_333
    assert to_bps(2, 3) == 6_666
    # Over-100% ratios and uint256 denominators work without overflow.
    assert to_bps(120, 100) == 12_000
    assert to_bps(731_048_220_403, 2**256 - 1) == 0
    # Zero denominator returns None.
    assert to_bps(0, 0) is None
    assert to_bps(100, 0) is None


def test_withdrawal_waterfall_models_immutability_slots_and_hashability():
    step = WithdrawalSourceEstimate(
        address="0xStrategy1",
        name="Strategy One",
        estimated_amount=700_000,
        remaining_after=300_000,
    )
    estimate = WithdrawalWaterfallEstimate(
        requested_assets=1_000_000,
        from_idle=0,
        strategy_steps=(step,),
        total_estimated_fulfilled=700_000,
        estimated_shortfall=300_000,
        is_fully_covered=False,
    )
    duplicate = WithdrawalWaterfallEstimate(
        requested_assets=1_000_000,
        from_idle=0,
        strategy_steps=(step,),
        total_estimated_fulfilled=700_000,
        estimated_shortfall=300_000,
        is_fully_covered=False,
    )

    with pytest.raises(FrozenInstanceError):
        step.estimated_amount = 0
    with pytest.raises(FrozenInstanceError):
        estimate.is_fully_covered = True

    assert not hasattr(step, "__dict__")
    assert not hasattr(estimate, "__dict__")
    assert estimate == duplicate
    assert hash(estimate) == hash(duplicate)
