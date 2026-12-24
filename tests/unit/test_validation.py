import pytest

from exitdrill.exceptions import (
    BlockNotFoundError,
    ContractCallError,
    ContractNotFoundError,
    ExitDrillError,
    LogQueryError,
    ProtocolMismatchError,
    ValidationError,
)
from exitdrill.validation import (
    ZERO_ADDRESS,
    validate_address,
    validate_block_number,
    validate_decimals,
    validate_non_negative_int,
)

USDC_ADDRESS = "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48"


def test_exception_hierarchy_and_contract_call_error_attributes():
    assert issubclass(ValidationError, ExitDrillError)
    assert issubclass(ValidationError, ValueError)
    assert issubclass(BlockNotFoundError, ExitDrillError)
    assert issubclass(ContractNotFoundError, ExitDrillError)
    assert issubclass(ContractCallError, ExitDrillError)
    assert issubclass(ProtocolMismatchError, ExitDrillError)
    assert issubclass(LogQueryError, ExitDrillError)

    log_err = LogQueryError(
        "range too large",
        address=USDC_ADDRESS,
        from_block=100,
        to_block=200,
    )
    assert log_err.address == USDC_ADDRESS
    assert log_err.from_block == 100
    assert log_err.to_block == 200

    err = ContractCallError(
        "boom",
        address=USDC_ADDRESS,
        function_name="symbol",
        block_number=26_177_300,
    )
    assert err.address == USDC_ADDRESS
    assert err.function_name == "symbol"
    assert err.block_number == 26_177_300
    assert str(err) == "boom"


@pytest.mark.parametrize("valid_block_number", [0, 1, 26_177_300])
def test_validate_block_number_accepts_valid_values(valid_block_number):
    validate_block_number(valid_block_number)


@pytest.mark.parametrize("invalid_block_number", [-1, True, False, 1.5, "100", None])
def test_validate_block_number_rejects_invalid_values(invalid_block_number):
    with pytest.raises(ValidationError, match="block_number must be a non-negative"):
        validate_block_number(invalid_block_number)


def test_validate_address_normalizes_to_checksum():
    assert validate_address(USDC_ADDRESS.lower()) == USDC_ADDRESS
    assert validate_address(USDC_ADDRESS) == USDC_ADDRESS


def test_validate_address_zero_address_handling():
    with pytest.raises(ValidationError, match="Zero address is not allowed"):
        validate_address(ZERO_ADDRESS)

    assert validate_address(ZERO_ADDRESS, allow_zero=True) == ZERO_ADDRESS


@pytest.mark.parametrize("non_string", [None, 123, b"\x00" * 20, []])
def test_validate_address_rejects_non_string(non_string):
    with pytest.raises(ValidationError, match="Ethereum address must be a string"):
        validate_address(non_string)


@pytest.mark.parametrize(
    "malformed",
    ["", "not-an-address", "0x1234", "0x" + "g" * 40, f" {USDC_ADDRESS} "],
)
def test_validate_address_rejects_malformed_strings(malformed):
    with pytest.raises(ValidationError, match="Invalid Ethereum address"):
        validate_address(malformed)


@pytest.mark.parametrize("valid_decimals", [0, 6, 18, 255])
def test_validate_decimals_accepts_uint8(valid_decimals):
    assert validate_decimals(valid_decimals) == valid_decimals


@pytest.mark.parametrize("invalid_decimals", [-1, 256, True, False, 6.0, "6", None])
def test_validate_decimals_rejects_invalid_values(invalid_decimals):
    with pytest.raises(ValidationError, match="decimals must be an integer"):
        validate_decimals(invalid_decimals)


@pytest.mark.parametrize("valid_value", [0, 1, 10**30])
def test_validate_non_negative_int_accepts_valid_values(valid_value):
    assert (
        validate_non_negative_int(valid_value, field_name="total_assets") == valid_value
    )


@pytest.mark.parametrize("invalid_value", [-1, True, False, 1.5, "100", None])
def test_validate_non_negative_int_rejects_invalid_values(invalid_value):
    with pytest.raises(
        ValidationError, match="total_assets must be a non-negative integer"
    ):
        validate_non_negative_int(invalid_value, field_name="total_assets")
