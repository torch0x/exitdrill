import pytest
from eth_utils import abi_to_signature
from web3 import AsyncWeb3

from exitdrill.abi.erc20 import ERC20_ABI
from exitdrill.abi.erc4626 import ERC4626_ABI
from exitdrill.protocols.yearn_v3.abi import (
    STRATEGY_CHANGE_ADDED,
    STRATEGY_CHANGE_REVOKED,
    YEARN_V3_VAULT_ABI,
)


@pytest.mark.parametrize(
    "abi",
    [ERC20_ABI, ERC4626_ABI, YEARN_V3_VAULT_ABI],
    ids=["erc20", "erc4626", "yearn_v3"],
)
def test_abi_has_unique_function_signatures(abi):
    signatures = [abi_to_signature(entry) for entry in abi]
    assert len(signatures) == len(set(signatures))


@pytest.mark.parametrize(
    "base_abi, extended_abi",
    [
        (ERC20_ABI, ERC4626_ABI),
        (ERC4626_ABI, YEARN_V3_VAULT_ABI),
    ],
    ids=["erc20_to_erc4626", "erc4626_to_yearn"],
)
def test_abi_composition_preserves_base_functions(base_abi, extended_abi):
    signatures_base = {abi_to_signature(entry) for entry in base_abi}
    signatures_extended = {abi_to_signature(entry) for entry in extended_abi}

    assert signatures_base.issubset(signatures_extended)


@pytest.mark.parametrize(
    "abi, expected_count",
    [
        (ERC20_ABI, 5),
        (ERC4626_ABI, 17),
        (YEARN_V3_VAULT_ABI, 23),
    ],
    ids=["erc20", "erc4626", "yearn_v3"],
)
def test_abi_creates_valid_contract(abi, expected_count):
    w3 = AsyncWeb3()
    contract = w3.eth.contract(abi=abi)

    functions = contract.all_functions()
    assert len(functions) == expected_count


def test_yearn_v3_abi_includes_strategy_changed_event():
    w3 = AsyncWeb3()
    contract = w3.eth.contract(abi=YEARN_V3_VAULT_ABI)

    event = contract.events.StrategyChanged
    assert abi_to_signature(event.abi) == "StrategyChanged(address,uint256)"
    assert event.abi["anonymous"] is False
    assert [inp["indexed"] for inp in event.abi["inputs"]] == [True, True]
    assert STRATEGY_CHANGE_ADDED == 1
    assert STRATEGY_CHANGE_REVOKED == 2
