"""Protocol-independent local Ethereum Mainnet fork management powered by Foundry Anvil."""

import asyncio
import os
import re
import shutil
from collections import deque
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from types import TracebackType
from typing import Any, Self
from urllib.parse import urlsplit

from web3 import AsyncWeb3
from web3.types import RPCEndpoint

from exitdrill.exceptions import ExitDrillError, ForkError, ValidationError
from exitdrill.models import ForkConfig, ForkContext
from exitdrill.rpc import create_rpc_client, get_block_context
from exitdrill.validation import validate_address, validate_non_negative_int

__all__ = ["AnvilFork", "resolve_anvil_binary"]

_LISTENING_PATTERN = re.compile(r"Listening on\s+(?:\[[^\]]+\]|[^\s:]+):(\d+)\b")
_LOG_BUFFER_MAX_LINES = 200
_STOP_WAIT_TIMEOUT_SECONDS = 5
_EARLY_EXIT_DRAIN_TIMEOUT_SECONDS = 1
_REDACTED = "<redacted-rpc-url>"


class _AnvilEarlyExitError(Exception):
    """Internal sentinel raised when anvil closes stdout before emitting a listening port."""


def _is_executable_file(path: Path) -> bool:
    try:
        return path.is_file() and os.access(path, os.X_OK)
    except OSError:
        return False


def resolve_anvil_binary(anvil_path: str | None = None) -> str:
    """Locate an executable Foundry ``anvil`` binary via explicit path, PATH, or ~/.foundry/bin."""
    if anvil_path is not None:
        if not isinstance(anvil_path, str) or not anvil_path.strip():
            raise ValidationError("anvil_path must be a non-empty string or None.")
        candidate = Path(anvil_path).expanduser()
        if _is_executable_file(candidate):
            return str(candidate)
        resolved = shutil.which(anvil_path)
        if resolved is not None:
            return resolved
        raise ForkError(f"Configured anvil binary is not executable: {anvil_path!r}.")

    from_path = shutil.which("anvil")
    if from_path is not None:
        return from_path

    default_foundry_bin = Path.home() / ".foundry" / "bin" / "anvil"
    if _is_executable_file(default_foundry_bin):
        return str(default_foundry_bin)

    raise ForkError(
        "Foundry 'anvil' binary not found on PATH or at ~/.foundry/bin/anvil. "
        "Install Foundry or pass ForkConfig(anvil_path=...)."
    )


def _extract_secret_fragments(fork_url: str) -> tuple[str, ...]:
    """Collect URL and credential/key fragments that must never appear in logs or errors."""
    stripped = fork_url.strip()
    fragments: set[str] = {fork_url, stripped}
    parsed = urlsplit(stripped)

    if parsed.password:
        fragments.add(parsed.password)
    if parsed.query:
        fragments.add(parsed.query)
    if parsed.path and parsed.path != "/":
        fragments.add(parsed.path)
        for segment in parsed.path.split("/"):
            if len(segment) >= 8:
                fragments.add(segment)

    return tuple(sorted((f for f in fragments if f), key=len, reverse=True))


def _sanitize_output(text: str, fork_url: str) -> str:
    """Redact the upstream fork URL and API key fragments from diagnostic text."""
    sanitized = text
    for fragment in _extract_secret_fragments(fork_url):
        sanitized = sanitized.replace(fragment, _REDACTED)
    return sanitized


def _format_local_rpc_url(host: str, port: int) -> str:
    if ":" in host and not host.startswith("["):
        return f"http://[{host}]:{port}"
    return f"http://{host}:{port}"


def _validate_positive_int(value: int, *, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValidationError(
            f"{field_name} must be a positive integer, got {value!r}."
        )
    return value


class AnvilFork:
    """Async lifecycle and EVM state controller for a pinned local Foundry Anvil fork."""

    def __init__(self, config: ForkConfig) -> None:
        if not isinstance(config, ForkConfig):
            raise ValidationError(
                f"config must be a ForkConfig instance, got {type(config).__name__}."
            )
        self._config = config
        self._process: asyncio.subprocess.Process | None = None
        self._w3: AsyncWeb3 | None = None
        self._context: ForkContext | None = None
        self._log_buffer: deque[str] = deque(maxlen=_LOG_BUFFER_MAX_LINES)
        self._drain_tasks: list[asyncio.Task[None]] = []

    def __repr__(self) -> str:
        status = "running" if self.is_running else "stopped"
        return f"AnvilFork(status={status!r}, config={self._config!r})"

    @property
    def config(self) -> ForkConfig:
        return self._config

    @property
    def is_running(self) -> bool:
        return (
            self._process is not None
            and self._process.returncode is None
            and self._w3 is not None
            and self._context is not None
        )

    @property
    def w3(self) -> AsyncWeb3:
        if self._w3 is None:
            raise ForkError("AnvilFork is not running; call start() or use async with.")
        return self._w3

    @property
    def context(self) -> ForkContext:
        if self._context is None:
            raise ForkError("AnvilFork is not running; call start() or use async with.")
        return self._context

    @property
    def recent_logs(self) -> tuple[str, ...]:
        """Return recent sanitized stdout/stderr lines emitted by the anvil subprocess."""
        return tuple(self._log_buffer)

    def _build_argv(self, binary: str) -> list[str]:
        argv = [
            binary,
            "--host",
            self._config.host,
            "--port",
            str(self._config.port),
            "--chain-id",
            str(self._config.chain_id),
            "--fork-url",
            self._config.fork_url,
            "--fork-block-number",
            str(self._config.block_number),
        ]
        if self._config.no_rate_limit:
            argv.append("--no-rate-limit")
        return argv

    async def _drain_stream(
        self,
        stream: asyncio.StreamReader,
        stream_name: str,
        *,
        ready_port_future: asyncio.Future[int] | None = None,
    ) -> None:
        while True:
            raw_line = await stream.readline()
            if not raw_line:
                break
            line = _sanitize_output(
                raw_line.decode("utf-8", errors="replace").rstrip("\r\n"),
                self._config.fork_url,
            )
            self._log_buffer.append(f"[{stream_name}] {line}")

            if ready_port_future is not None and not ready_port_future.done():
                match = _LISTENING_PATTERN.search(line)
                if match is not None:
                    port = int(match.group(1))
                    if 1 <= port <= 65_535:
                        ready_port_future.set_result(port)

        if ready_port_future is not None and not ready_port_future.done():
            ready_port_future.set_exception(_AnvilEarlyExitError())

    def _format_recent_logs_tail(self, limit: int = 10) -> str:
        tail = list(self._log_buffer)[-limit:]
        if not tail:
            return "(no output captured)"
        return " | ".join(tail)

    async def start(self) -> ForkContext:
        """Start the pinned local Anvil fork, connect AsyncWeb3, and verify chain/block."""
        if self._process is not None or self._w3 is not None:
            raise ForkError("AnvilFork is already running.")

        binary = resolve_anvil_binary(self._config.anvil_path)
        argv = self._build_argv(binary)
        self._log_buffer.clear()

        try:
            process = await asyncio.create_subprocess_exec(
                *argv,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except OSError as exc:
            raise ForkError(
                f"Failed to launch anvil process ({type(exc).__name__})."
            ) from exc

        self._process = process
        loop = asyncio.get_running_loop()
        ready_port_future: asyncio.Future[int] = loop.create_future()

        if process.stdout is None or process.stderr is None:
            await self.stop()
            raise ForkError("Anvil subprocess was created without stdout/stderr pipes.")

        self._drain_tasks = [
            asyncio.create_task(
                self._drain_stream(
                    process.stdout,
                    "stdout",
                    ready_port_future=ready_port_future,
                )
            ),
            asyncio.create_task(self._drain_stream(process.stderr, "stderr")),
        ]

        try:
            try:
                bound_port = await asyncio.wait_for(
                    ready_port_future,
                    timeout=self._config.startup_timeout_seconds,
                )
            except _AnvilEarlyExitError as exc:
                try:
                    return_code = await asyncio.wait_for(
                        process.wait(),
                        timeout=_EARLY_EXIT_DRAIN_TIMEOUT_SECONDS,
                    )
                except TimeoutError:
                    return_code = process.returncode
                try:
                    await asyncio.wait_for(
                        asyncio.gather(*self._drain_tasks, return_exceptions=True),
                        timeout=_EARLY_EXIT_DRAIN_TIMEOUT_SECONDS,
                    )
                except TimeoutError:
                    pass
                raise ForkError(
                    f"Anvil exited before becoming ready (exit code {return_code}). "
                    f"Recent output: {self._format_recent_logs_tail()}"
                ) from exc
            except TimeoutError as exc:
                raise ForkError(
                    f"Timed out after {self._config.startup_timeout_seconds}s waiting "
                    f"for anvil to listen on {self._config.host}. "
                    f"Recent output: {self._format_recent_logs_tail()}"
                ) from exc

            local_rpc_url = _format_local_rpc_url(self._config.host, bound_port)
            try:
                w3 = await create_rpc_client(local_rpc_url)
            except ConnectionError as exc:
                raise ForkError(
                    f"Unable to connect to local anvil RPC at {local_rpc_url}."
                ) from exc
            self._w3 = w3

            actual_chain_id = await w3.eth.chain_id
            if actual_chain_id != self._config.chain_id:
                raise ForkError(
                    f"Fork chain_id mismatch: expected {self._config.chain_id}, "
                    f"got {actual_chain_id}."
                )

            actual_block_number = await w3.eth.block_number
            if actual_block_number != self._config.block_number:
                raise ForkError(
                    f"Fork block_number mismatch: expected {self._config.block_number}, "
                    f"got {actual_block_number}."
                )

            block_context = await get_block_context(w3, self._config.block_number)
            self._context = ForkContext(
                rpc_url=local_rpc_url,
                host=self._config.host,
                port=bound_port,
                chain_id=actual_chain_id,
                block=block_context,
            )
            return self._context
        except BaseException:
            await self.stop()
            raise

    async def stop(self) -> None:
        """Disconnect AsyncWeb3, terminate anvil, and stop background log drain tasks."""
        w3 = self._w3
        process = self._process
        drain_tasks = list(self._drain_tasks)

        self._w3 = None
        self._context = None
        self._process = None
        self._drain_tasks = []

        try:
            try:
                if w3 is not None:
                    await w3.provider.disconnect()
            finally:
                if process is not None and process.returncode is None:
                    try:
                        process.terminate()
                    except ProcessLookupError:
                        pass
                    else:
                        try:
                            await asyncio.wait_for(
                                process.wait(),
                                timeout=_STOP_WAIT_TIMEOUT_SECONDS,
                            )
                        except TimeoutError:
                            with suppress(ProcessLookupError):
                                process.kill()
                            await process.wait()
        finally:
            for task in drain_tasks:
                if not task.done():
                    task.cancel()
            if drain_tasks:
                await asyncio.gather(*drain_tasks, return_exceptions=True)

    async def __aenter__(self) -> Self:
        await self.start()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.stop()

    async def _rpc_request(self, method: str, params: list[Any]) -> Any:
        try:
            response = await self.w3.provider.make_request(RPCEndpoint(method), params)
        except ExitDrillError:
            raise
        except Exception as exc:
            sanitized = _sanitize_output(str(exc), self._config.fork_url)
            raise ForkError(f"Fork RPC '{method}' failed: {sanitized}") from exc

        if not isinstance(response, dict):
            raise ForkError(
                f"Fork RPC '{method}' returned unexpected payload: {type(response).__name__}."
            )
        if "error" in response and response["error"] is not None:
            sanitized_err = _sanitize_output(
                str(response["error"]), self._config.fork_url
            )
            raise ForkError(f"Fork RPC '{method}' returned error: {sanitized_err}")
        return response.get("result")

    async def snapshot(self) -> str:
        """Create a point-in-time EVM state snapshot via ``evm_snapshot``."""
        result = await self._rpc_request("evm_snapshot", [])
        if (
            not isinstance(result, str)
            or not result.startswith("0x")
            or len(result) < 3
        ):
            raise ForkError(f"Unexpected evm_snapshot result: {result!r}.")
        return result

    async def revert(self, snapshot_id: str) -> None:
        """Revert the local fork to a previously captured ``evm_snapshot`` ID."""
        if (
            not isinstance(snapshot_id, str)
            or not snapshot_id.startswith("0x")
            or len(snapshot_id) < 3
        ):
            raise ValidationError(
                f"snapshot_id must be a hex string starting with '0x', got {snapshot_id!r}."
            )
        result = await self._rpc_request("evm_revert", [snapshot_id])
        if result is not True:
            raise ForkError(
                f"Fork failed to revert to snapshot {snapshot_id!r} (result={result!r})."
            )

    @asynccontextmanager
    async def isolated_state(self) -> AsyncIterator[str]:
        """Run a block against a fresh EVM snapshot and unconditionally revert on exit."""
        snapshot_id = await self.snapshot()
        try:
            yield snapshot_id
        finally:
            await self.revert(snapshot_id)

    async def set_balance(self, address: str, balance_wei: int) -> None:
        """Set an account's local ETH balance (wei) via ``anvil_setBalance``."""
        checksum_address = validate_address(address)
        validate_non_negative_int(balance_wei, field_name="balance_wei")
        await self._rpc_request(
            "anvil_setBalance",
            [checksum_address, hex(balance_wei)],
        )

    async def impersonate_account(self, address: str) -> str:
        """Enable transaction signing impersonation for ``address`` on the local fork."""
        checksum_address = validate_address(address)
        await self._rpc_request("anvil_impersonateAccount", [checksum_address])
        return checksum_address

    async def stop_impersonating_account(self, address: str) -> None:
        """Disable transaction signing impersonation for ``address`` on the local fork."""
        checksum_address = validate_address(address)
        await self._rpc_request("anvil_stopImpersonatingAccount", [checksum_address])

    @asynccontextmanager
    async def impersonate(
        self,
        address: str,
        *,
        balance_wei: int | None = None,
    ) -> AsyncIterator[str]:
        """Impersonate an account for local fork transactions, always stopping on exit."""
        checksum_address = validate_address(address)
        if balance_wei is not None:
            validate_non_negative_int(balance_wei, field_name="balance_wei")
            await self.set_balance(checksum_address, balance_wei)

        await self.impersonate_account(checksum_address)
        try:
            yield checksum_address
        finally:
            await self.stop_impersonating_account(checksum_address)

    async def mine(self, blocks: int = 1) -> None:
        """Advance the local fork by ``blocks`` blocks via ``anvil_mine``."""
        validated_blocks = _validate_positive_int(blocks, field_name="blocks")
        await self._rpc_request("anvil_mine", [hex(validated_blocks)])
