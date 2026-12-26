"""Domain exception hierarchy for ExitDrill."""


class ExitDrillError(Exception):
    """Base exception for all ExitDrill errors."""


class ValidationError(ExitDrillError, ValueError):
    """Raised when input parameters or decoded on-chain data fail validation."""


class BlockNotFoundError(ExitDrillError):
    """Raised when a requested Ethereum block cannot be found."""


class ContractNotFoundError(ExitDrillError):
    """Raised when no contract bytecode exists at an address at the target block."""


class ContractCallError(ExitDrillError):
    """Raised when an on-chain contract call fails, reverts, or returns invalid output."""

    def __init__(
        self,
        message: str,
        *,
        address: str,
        function_name: str,
        block_number: int,
    ) -> None:
        super().__init__(message)
        self.address = address
        self.function_name = function_name
        self.block_number = block_number


class ProtocolMismatchError(ExitDrillError):
    """Raised when a deployed contract does not conform to the expected protocol."""


class LogQueryError(ExitDrillError):
    """Raised when an eth_getLogs query cannot be completed for the requested block range."""

    def __init__(
        self,
        message: str,
        *,
        address: str,
        from_block: int,
        to_block: int,
    ) -> None:
        super().__init__(message)
        self.address = address
        self.from_block = from_block
        self.to_block = to_block


class ForkError(ExitDrillError):
    """Raised when managing or interacting with a local EVM fork fails."""
