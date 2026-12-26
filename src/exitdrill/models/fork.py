"""Protocol-independent local EVM fork configuration and runtime context models."""

from dataclasses import dataclass, field

from exitdrill.exceptions import ValidationError
from exitdrill.models.block import BlockContext
from exitdrill.validation import validate_block_number

__all__ = ["ForkConfig", "ForkContext"]


@dataclass(frozen=True, slots=True)
class ForkConfig:
    fork_url: str = field(repr=False)
    block_number: int
    host: str = "127.0.0.1"
    port: int = 0
    chain_id: int = 1
    startup_timeout_seconds: int = 30
    no_rate_limit: bool = False
    anvil_path: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.fork_url, str) or not self.fork_url.strip():
            raise ValidationError("fork_url must be a non-empty string.")
        validate_block_number(self.block_number)
        if not isinstance(self.host, str) or not self.host.strip():
            raise ValidationError("host must be a non-empty string.")
        if (
            isinstance(self.port, bool)
            or not isinstance(self.port, int)
            or not 0 <= self.port <= 65_535
        ):
            raise ValidationError(
                f"port must be an integer between 0 and 65535, got {self.port!r}."
            )
        if (
            isinstance(self.chain_id, bool)
            or not isinstance(self.chain_id, int)
            or self.chain_id < 1
        ):
            raise ValidationError(
                f"chain_id must be a positive integer, got {self.chain_id!r}."
            )
        if (
            isinstance(self.startup_timeout_seconds, bool)
            or not isinstance(self.startup_timeout_seconds, int)
            or self.startup_timeout_seconds < 1
        ):
            raise ValidationError(
                "startup_timeout_seconds must be a positive integer, "
                f"got {self.startup_timeout_seconds!r}."
            )
        if not isinstance(self.no_rate_limit, bool):
            raise ValidationError(
                f"no_rate_limit must be a bool, got {self.no_rate_limit!r}."
            )
        if self.anvil_path is not None and (
            not isinstance(self.anvil_path, str) or not self.anvil_path.strip()
        ):
            raise ValidationError("anvil_path must be a non-empty string or None.")


@dataclass(frozen=True, slots=True)
class ForkContext:
    rpc_url: str
    host: str
    port: int
    chain_id: int
    block: BlockContext
