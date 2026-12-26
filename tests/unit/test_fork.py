import asyncio
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from hexbytes import HexBytes

from exitdrill.exceptions import ForkError, ValidationError
from exitdrill.fork import AnvilFork, _sanitize_output, resolve_anvil_binary
from exitdrill.models import BlockContext, ForkConfig, ForkContext

SECRET_KEY = "alch_super_secret_token_987654"
SECRET_FORK_URL = (
    f"https://user:topsecretpass@eth-mainnet.example.invalid/v2/{SECRET_KEY}?api=hidden"
)
BLOCK_NUMBER = 26_177_300
BLOCK_HASH = "0x" + "cd" * 32
BLOCK_TIMESTAMP = 1_791_819_047
ACCOUNT_1 = "0x0000000000000000000000000000000000000001"
ACCOUNT_2 = "0x0000000000000000000000000000000000000002"


class _FakeStreamReader:
    """Async queue-backed substitute for asyncio.StreamReader."""

    def __init__(self, initial_lines: list[bytes] | None = None) -> None:
        self._queue: asyncio.Queue[bytes] = asyncio.Queue()
        for line in initial_lines or ():
            self._queue.put_nowait(line)

    def feed(self, line: bytes) -> None:
        self._queue.put_nowait(line)

    def feed_eof(self) -> None:
        self._queue.put_nowait(b"")

    async def readline(self) -> bytes:
        return await self._queue.get()


class _FakeProcess:
    def __init__(
        self,
        *,
        stdout_lines: list[bytes] | None = None,
        stderr_lines: list[bytes] | None = None,
        close_stdout_immediately: bool = False,
        close_stderr_immediately: bool = False,
        exit_code: int = 0,
        ignore_terminate: bool = False,
    ) -> None:
        self.stdout = _FakeStreamReader(stdout_lines)
        self.stderr = _FakeStreamReader(stderr_lines)
        if close_stdout_immediately:
            self.stdout.feed_eof()
        if close_stderr_immediately:
            self.stderr.feed_eof()

        self.returncode: int | None = None
        self._exit_code = exit_code
        self._ignore_terminate = ignore_terminate
        self._exited = asyncio.Event()
        self.terminate_called = False
        self.kill_called = False

        if close_stdout_immediately and exit_code != 0:
            self.returncode = exit_code
            self._exited.set()

    def terminate(self) -> None:
        self.terminate_called = True
        if not self._ignore_terminate:
            self.returncode = -15
            self.stdout.feed_eof()
            self.stderr.feed_eof()
            self._exited.set()

    def kill(self) -> None:
        self.kill_called = True
        self.returncode = -9
        self.stdout.feed_eof()
        self.stderr.feed_eof()
        self._exited.set()

    async def wait(self) -> int:
        await self._exited.wait()
        return 0 if self.returncode is None else self.returncode


class _FakeEth:
    def __init__(
        self,
        *,
        chain_id: int = 1,
        block_number: int = BLOCK_NUMBER,
    ) -> None:
        self._chain_id = chain_id
        self._block_number = block_number
        self.get_block = AsyncMock(
            return_value={
                "number": block_number,
                "hash": HexBytes(BLOCK_HASH),
                "timestamp": BLOCK_TIMESTAMP,
            }
        )

    @property
    async def chain_id(self) -> int:
        return self._chain_id

    @property
    async def block_number(self) -> int:
        return self._block_number


def _make_fake_w3(
    *,
    chain_id: int = 1,
    block_number: int = BLOCK_NUMBER,
    rpc_handler: Any | None = None,
) -> MagicMock:
    w3 = MagicMock()
    w3.eth = _FakeEth(chain_id=chain_id, block_number=block_number)
    w3.provider = MagicMock()
    w3.provider.disconnect = AsyncMock()
    if rpc_handler is not None:
        w3.provider.make_request = AsyncMock(side_effect=rpc_handler)
    else:
        w3.provider.make_request = AsyncMock(return_value={"result": None})
    return w3


def test_resolve_anvil_binary_explicit_executable_and_errors(tmp_path: Path):
    fake_anvil = tmp_path / "anvil"
    fake_anvil.write_text("#!/bin/sh\n", encoding="utf-8")
    fake_anvil.chmod(0o755)

    assert resolve_anvil_binary(str(fake_anvil)) == str(fake_anvil)

    non_exec = tmp_path / "not_exec"
    non_exec.write_text("plain", encoding="utf-8")
    non_exec.chmod(0o644)
    with pytest.raises(ForkError, match="not executable"):
        resolve_anvil_binary(str(non_exec))

    with pytest.raises(ForkError, match="not executable"):
        resolve_anvil_binary(str(tmp_path / "does-not-exist"))

    with pytest.raises(ValidationError, match="anvil_path must be a non-empty string"):
        resolve_anvil_binary("   ")


def test_resolve_anvil_binary_path_and_home_fallback(monkeypatch, tmp_path: Path):
    monkeypatch.setattr("exitdrill.fork.shutil.which", lambda name: "/usr/bin/anvil")
    assert resolve_anvil_binary() == "/usr/bin/anvil"

    monkeypatch.setattr("exitdrill.fork.shutil.which", lambda name: None)
    monkeypatch.setattr("exitdrill.fork.Path.home", lambda: tmp_path)

    with pytest.raises(ForkError, match="Foundry 'anvil' binary not found"):
        resolve_anvil_binary()

    foundry_bin = tmp_path / ".foundry" / "bin" / "anvil"
    foundry_bin.parent.mkdir(parents=True)
    foundry_bin.write_text("#!/bin/sh\n", encoding="utf-8")
    foundry_bin.chmod(0o755)
    assert resolve_anvil_binary() == str(foundry_bin)

    def _raise_permission_error(self: Path) -> bool:
        raise PermissionError("Operation not permitted")

    monkeypatch.setattr(Path, "is_file", _raise_permission_error)
    with pytest.raises(ForkError, match="Foundry 'anvil' binary not found"):
        resolve_anvil_binary()


def test_sanitize_output_redacts_url_key_query_and_password():
    raw = (
        f"Failed calling {SECRET_FORK_URL}; "
        f"token={SECRET_KEY}; pass=topsecretpass; q=api=hidden"
    )
    sanitized = _sanitize_output(raw, SECRET_FORK_URL)

    assert SECRET_FORK_URL not in sanitized
    assert SECRET_KEY not in sanitized
    assert "topsecretpass" not in sanitized
    assert "api=hidden" not in sanitized
    assert "<redacted-rpc-url>" in sanitized


def test_anvil_fork_rejects_invalid_config_and_unstarted_access():
    with pytest.raises(ValidationError, match="ForkConfig instance"):
        AnvilFork("not-a-config")  # type: ignore[arg-type]

    fork = AnvilFork(ForkConfig(fork_url=SECRET_FORK_URL, block_number=BLOCK_NUMBER))
    assert fork.is_running is False
    assert SECRET_KEY not in repr(fork)
    assert "topsecretpass" not in repr(fork)

    with pytest.raises(ForkError, match="not running"):
        _ = fork.w3
    with pytest.raises(ForkError, match="not running"):
        _ = fork.context


@pytest.mark.asyncio
async def test_anvil_fork_lifecycle_argv_continuous_drain_and_idempotent_stop(
    monkeypatch,
):
    captured_argv: list[str] = []
    process = _FakeProcess(
        stdout_lines=[
            b"Available Accounts\n",
            b"Listening on 127.0.0.1:54321\n",
        ]
    )
    fake_w3 = _make_fake_w3()

    async def _fake_exec(*argv: str, **kwargs: Any) -> _FakeProcess:
        captured_argv.extend(argv)
        assert kwargs["stdout"] == asyncio.subprocess.PIPE
        assert kwargs["stderr"] == asyncio.subprocess.PIPE
        return process

    monkeypatch.setattr("exitdrill.fork.resolve_anvil_binary", lambda _: "/bin/anvil")
    monkeypatch.setattr("exitdrill.fork.asyncio.create_subprocess_exec", _fake_exec)
    create_client_mock = AsyncMock(return_value=fake_w3)
    monkeypatch.setattr("exitdrill.fork.create_rpc_client", create_client_mock)

    config = ForkConfig(fork_url=SECRET_FORK_URL, block_number=BLOCK_NUMBER)
    async with AnvilFork(config) as fork:
        assert fork.is_running is True
        assert fork.w3 is fake_w3
        assert fork.context == ForkContext(
            rpc_url="http://127.0.0.1:54321",
            host="127.0.0.1",
            port=54321,
            chain_id=1,
            block=BlockContext(
                number=BLOCK_NUMBER,
                hash=BLOCK_HASH,
                timestamp=BLOCK_TIMESTAMP,
            ),
        )
        create_client_mock.assert_awaited_once_with("http://127.0.0.1:54321")

        # Default config must NOT include --no-rate-limit.
        assert "--no-rate-limit" not in captured_argv
        assert "--fork-block-number" in captured_argv
        assert str(BLOCK_NUMBER) in captured_argv

        # Double start while running raises ForkError.
        with pytest.raises(ForkError, match="already running"):
            await fork.start()

        # Verify stdout/stderr keep draining continuously after startup and redact secrets.
        for idx in range(250):
            process.stdout.feed(f"rpc call {idx} via {SECRET_KEY}\n".encode())
        process.stderr.feed(f"warn {SECRET_FORK_URL}\n".encode())
        await asyncio.sleep(0)
        await asyncio.sleep(0)

        logs = fork.recent_logs
        assert len(logs) == 200  # bounded ring buffer
        assert any("rpc call 249" in line for line in logs)
        assert all(SECRET_KEY not in line for line in logs)
        assert all(SECRET_FORK_URL not in line for line in logs)

    assert fork.is_running is False
    fake_w3.provider.disconnect.assert_awaited_once()
    assert process.terminate_called is True
    assert process.kill_called is False

    # Calling stop() again is a safe no-op.
    await fork.stop()
    fake_w3.provider.disconnect.assert_awaited_once()


@pytest.mark.asyncio
async def test_anvil_fork_ipv6_and_opt_in_no_rate_limit(monkeypatch):
    captured_argv: list[str] = []
    process = _FakeProcess(stdout_lines=[b"Listening on [::1]:45678\n"])
    fake_w3 = _make_fake_w3()

    async def _fake_exec(*argv: str, **kwargs: Any) -> _FakeProcess:
        captured_argv.extend(argv)
        return process

    monkeypatch.setattr("exitdrill.fork.resolve_anvil_binary", lambda _: "/bin/anvil")
    monkeypatch.setattr("exitdrill.fork.asyncio.create_subprocess_exec", _fake_exec)
    create_client_mock = AsyncMock(return_value=fake_w3)
    monkeypatch.setattr("exitdrill.fork.create_rpc_client", create_client_mock)

    config = ForkConfig(
        fork_url=SECRET_FORK_URL,
        block_number=BLOCK_NUMBER,
        host="::1",
        no_rate_limit=True,
    )
    async with AnvilFork(config) as fork:
        assert "--no-rate-limit" in captured_argv
        assert fork.context.rpc_url == "http://[::1]:45678"
        assert fork.context.port == 45678
        create_client_mock.assert_awaited_once_with("http://[::1]:45678")


@pytest.mark.asyncio
async def test_anvil_fork_early_exit_fails_fast_and_redacts_secrets(monkeypatch):
    process = _FakeProcess(
        stdout_lines=[],
        stderr_lines=[
            f"Error: failed to connect to {SECRET_FORK_URL} (key {SECRET_KEY})\n".encode()
        ],
        close_stdout_immediately=True,
        close_stderr_immediately=True,
        exit_code=1,
    )

    monkeypatch.setattr("exitdrill.fork.resolve_anvil_binary", lambda _: "/bin/anvil")
    monkeypatch.setattr(
        "exitdrill.fork.asyncio.create_subprocess_exec",
        AsyncMock(return_value=process),
    )

    fork = AnvilFork(ForkConfig(fork_url=SECRET_FORK_URL, block_number=BLOCK_NUMBER))
    with pytest.raises(ForkError, match="exited before becoming ready") as exc_info:
        await fork.start()

    msg = str(exc_info.value)
    assert "exit code 1" in msg
    assert "<redacted-rpc-url>" in msg
    assert SECRET_FORK_URL not in msg
    assert SECRET_KEY not in msg
    assert "topsecretpass" not in msg
    assert fork.is_running is False


@pytest.mark.asyncio
async def test_anvil_fork_startup_timeout_cleans_up(monkeypatch):
    process = _FakeProcess(stdout_lines=[b"Booting...\n"])
    monkeypatch.setattr("exitdrill.fork.resolve_anvil_binary", lambda _: "/bin/anvil")
    monkeypatch.setattr(
        "exitdrill.fork.asyncio.create_subprocess_exec",
        AsyncMock(return_value=process),
    )

    real_wait_for = asyncio.wait_for

    async def _fast_timeout(awaitable: Any, *, timeout: float) -> Any:
        if timeout == 30:
            awaitable.cancel()
            raise TimeoutError
        return await real_wait_for(awaitable, timeout=timeout)

    monkeypatch.setattr("exitdrill.fork.asyncio.wait_for", _fast_timeout)

    fork = AnvilFork(ForkConfig(fork_url=SECRET_FORK_URL, block_number=BLOCK_NUMBER))
    with pytest.raises(ForkError, match="Timed out after 30s"):
        await fork.start()

    assert process.terminate_called is True
    assert fork.is_running is False


@pytest.mark.parametrize(
    "chain_id, block_number, connect_error, match",
    [
        (1, BLOCK_NUMBER, ConnectionError("connection refused"), "Unable to connect"),
        (137, BLOCK_NUMBER, None, "chain_id mismatch"),
        (1, BLOCK_NUMBER - 1, None, "block_number mismatch"),
    ],
    ids=["connect_failed", "wrong_chain_id", "wrong_block_number"],
)
@pytest.mark.asyncio
async def test_anvil_fork_verification_failures_cleanup_process_and_client(
    monkeypatch,
    chain_id,
    block_number,
    connect_error,
    match,
):
    process = _FakeProcess(stdout_lines=[b"Listening on 127.0.0.1:54321\n"])
    fake_w3 = _make_fake_w3(chain_id=chain_id, block_number=block_number)

    monkeypatch.setattr("exitdrill.fork.resolve_anvil_binary", lambda _: "/bin/anvil")
    monkeypatch.setattr(
        "exitdrill.fork.asyncio.create_subprocess_exec",
        AsyncMock(return_value=process),
    )
    if connect_error is not None:
        monkeypatch.setattr(
            "exitdrill.fork.create_rpc_client",
            AsyncMock(side_effect=connect_error),
        )
    else:
        monkeypatch.setattr(
            "exitdrill.fork.create_rpc_client",
            AsyncMock(return_value=fake_w3),
        )

    fork = AnvilFork(ForkConfig(fork_url=SECRET_FORK_URL, block_number=BLOCK_NUMBER))
    with pytest.raises(ForkError, match=match):
        await fork.start()

    assert process.terminate_called is True
    assert fork.is_running is False
    if connect_error is None:
        fake_w3.provider.disconnect.assert_awaited_once()


@pytest.mark.asyncio
async def test_anvil_fork_stop_falls_back_to_kill_when_terminate_hangs(monkeypatch):
    process = _FakeProcess(
        stdout_lines=[b"Listening on 127.0.0.1:54321\n"],
        ignore_terminate=True,
    )
    fake_w3 = _make_fake_w3()

    monkeypatch.setattr("exitdrill.fork.resolve_anvil_binary", lambda _: "/bin/anvil")
    monkeypatch.setattr(
        "exitdrill.fork.asyncio.create_subprocess_exec",
        AsyncMock(return_value=process),
    )
    monkeypatch.setattr(
        "exitdrill.fork.create_rpc_client",
        AsyncMock(return_value=fake_w3),
    )
    monkeypatch.setattr("exitdrill.fork._STOP_WAIT_TIMEOUT_SECONDS", 0.01)

    fork = AnvilFork(ForkConfig(fork_url=SECRET_FORK_URL, block_number=BLOCK_NUMBER))
    await fork.start()
    await fork.stop()

    assert process.terminate_called is True
    assert process.kill_called is True
    fake_w3.provider.disconnect.assert_awaited_once()


@pytest.mark.asyncio
async def test_anvil_fork_snapshot_revert_and_isolated_state(monkeypatch):
    calls: list[tuple[str, list[Any]]] = []
    snapshot_counter = 0

    async def _rpc_handler(method: str, params: list[Any]) -> dict[str, Any]:
        nonlocal snapshot_counter
        calls.append((str(method), list(params)))
        if method == "evm_snapshot":
            snapshot_counter += 1
            return {"result": hex(snapshot_counter)}
        if method == "evm_revert":
            return {"result": True}
        return {"result": None}

    process = _FakeProcess(stdout_lines=[b"Listening on 127.0.0.1:54321\n"])
    fake_w3 = _make_fake_w3(rpc_handler=_rpc_handler)
    monkeypatch.setattr("exitdrill.fork.resolve_anvil_binary", lambda _: "/bin/anvil")
    monkeypatch.setattr(
        "exitdrill.fork.asyncio.create_subprocess_exec",
        AsyncMock(return_value=process),
    )
    monkeypatch.setattr(
        "exitdrill.fork.create_rpc_client",
        AsyncMock(return_value=fake_w3),
    )

    async with AnvilFork(
        ForkConfig(fork_url=SECRET_FORK_URL, block_number=BLOCK_NUMBER)
    ) as fork:
        # Two consecutive isolated_state blocks capture fresh snapshot IDs.
        async with fork.isolated_state() as snap1:
            assert snap1 == "0x1"

        with pytest.raises(RuntimeError, match="boom"):
            async with fork.isolated_state() as snap2:
                assert snap2 == "0x2"
                raise RuntimeError("boom")

        # Invalid snapshot ID fails validation before RPC.
        with pytest.raises(ValidationError, match="hex string"):
            await fork.revert("1")

    assert calls == [
        ("evm_snapshot", []),
        ("evm_revert", ["0x1"]),
        ("evm_snapshot", []),
        ("evm_revert", ["0x2"]),
    ]


@pytest.mark.asyncio
async def test_anvil_fork_set_balance_impersonate_mine_and_rpc_error_sanitization(
    monkeypatch,
):
    calls: list[tuple[str, list[Any]]] = []

    async def _rpc_handler(method: str, params: list[Any]) -> dict[str, Any]:
        calls.append((str(method), list(params)))
        if method == "evm_revert":
            return {"result": False}
        if method == "anvil_mine" and params == ["0x9"]:
            return {"error": {"code": -32000, "message": f"upstream {SECRET_FORK_URL}"}}
        return {"result": None}

    process = _FakeProcess(stdout_lines=[b"Listening on 127.0.0.1:54321\n"])
    fake_w3 = _make_fake_w3(rpc_handler=_rpc_handler)
    monkeypatch.setattr("exitdrill.fork.resolve_anvil_binary", lambda _: "/bin/anvil")
    monkeypatch.setattr(
        "exitdrill.fork.asyncio.create_subprocess_exec",
        AsyncMock(return_value=process),
    )
    monkeypatch.setattr(
        "exitdrill.fork.create_rpc_client",
        AsyncMock(return_value=fake_w3),
    )

    async with AnvilFork(
        ForkConfig(fork_url=SECRET_FORK_URL, block_number=BLOCK_NUMBER)
    ) as fork:
        await fork.set_balance(ACCOUNT_1.lower(), 10**18)

        with pytest.raises(RuntimeError, match="tx failed"):
            async with fork.impersonate(
                ACCOUNT_2.lower(), balance_wei=2 * 10**18
            ) as sender:
                assert sender == ACCOUNT_2
                raise RuntimeError("tx failed")

        await fork.mine(3)

        # Validation errors fail fast without sending RPC.
        with pytest.raises(ValidationError, match="balance_wei"):
            await fork.set_balance(ACCOUNT_1, -1)
        with pytest.raises(ValidationError, match="blocks must be a positive integer"):
            await fork.mine(0)
        with pytest.raises(ValidationError, match="blocks must be a positive integer"):
            await fork.mine(True)

        # Failed revert raises ForkError.
        with pytest.raises(ForkError, match="failed to revert"):
            await fork.revert("0x99")

        # JSON-RPC error payload is sanitized into ForkError.
        with pytest.raises(ForkError, match="returned error") as exc_info:
            await fork.mine(9)
        assert SECRET_FORK_URL not in str(exc_info.value)
        assert SECRET_KEY not in str(exc_info.value)
        assert "<redacted-rpc-url>" in str(exc_info.value)

    assert calls == [
        ("anvil_setBalance", [ACCOUNT_1, hex(10**18)]),
        ("anvil_setBalance", [ACCOUNT_2, hex(2 * 10**18)]),
        ("anvil_impersonateAccount", [ACCOUNT_2]),
        ("anvil_stopImpersonatingAccount", [ACCOUNT_2]),
        ("anvil_mine", ["0x3"]),
        ("evm_revert", ["0x99"]),
        ("anvil_mine", ["0x9"]),
    ]
