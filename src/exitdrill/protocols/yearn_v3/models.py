"""Yearn V3 protocol-specific vault snapshot models."""

from dataclasses import dataclass

from exitdrill.models import VaultSnapshot


@dataclass(frozen=True, slots=True)
class YearnV3VaultSnapshot:
    vault: VaultSnapshot
    api_version: str
    total_idle: int
    total_debt: int
    default_queue: tuple[str, ...]
    use_default_queue: bool
