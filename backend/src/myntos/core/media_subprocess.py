"""Shared isolation helpers for untrusted media-parser child processes (SEC-28).

Keeps zero third-party or ``myntos`` imports so lightweight worker scripts
(``python -I -m ...``) can import :func:`apply_media_worker_limits` without
pulling in the application package or adding startup latency.
"""

from __future__ import annotations

import asyncio
import contextlib
import resource
from typing import Final

# Minimal allowlisted environment for child processes decoding untrusted images
# or PDFs. Never pass the API process's ``os.environ`` (which carries database
# URLs, R2 credentials, encryption keys, and webhook secrets).
_MINIMAL_CHILD_ENV: Final[dict[str, str]] = {
    "PATH": "/usr/bin:/bin",
    "LANG": "C.UTF-8",
    "LC_ALL": "C.UTF-8",
}


def safe_media_subprocess_env() -> dict[str, str]:
    """Return a fresh minimal environment dict stripped of all application secrets."""
    return dict(_MINIMAL_CHILD_ENV)


class SubprocessOutputLimitError(RuntimeError):
    """Raised when an isolated media worker exceeds its stdout/stderr byte cap."""


async def _read_bounded_stream(
    stream: asyncio.StreamReader | None,
    max_bytes: int,
) -> bytes:
    if stream is None:
        return b""
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await stream.read(65_536)
        if not chunk:
            return b"".join(chunks)
        total += len(chunk)
        if total > max_bytes:
            raise SubprocessOutputLimitError("media subprocess output exceeded byte limit")
        chunks.append(chunk)


async def communicate_bounded(
    proc: asyncio.subprocess.Process,
    input_bytes: bytes,
    *,
    timeout_seconds: float,
    max_stdout_bytes: int,
    max_stderr_bytes: int = 64 * 1024,
) -> tuple[bytes, bytes]:
    """Feed ``input_bytes`` with bounded stdout/stderr, killing the child on overflow or timeout."""

    async def _feed_stdin() -> None:
        if proc.stdin is None:
            return
        try:
            proc.stdin.write(input_bytes)
            await proc.stdin.drain()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            proc.stdin.close()

    stdin_task = asyncio.create_task(_feed_stdin())
    stdout_task = asyncio.create_task(_read_bounded_stream(proc.stdout, max_stdout_bytes))
    stderr_task = asyncio.create_task(_read_bounded_stream(proc.stderr, max_stderr_bytes))
    tasks = (stdin_task, stdout_task, stderr_task)

    async def _run() -> tuple[bytes, bytes]:
        _, out, err = await asyncio.gather(*tasks)
        await proc.wait()
        return out, err

    try:
        return await asyncio.wait_for(_run(), timeout=timeout_seconds)
    except BaseException:
        # Kill the child and close pipe transports BEFORE awaiting ``proc.wait()``:
        # if stdout/stderr hit StreamReader's high-water mark and paused reading
        # before ``SubprocessOutputLimitError`` stopped draining, Python's
        # ``BaseSubprocessTransport`` otherwise blocks ``proc.wait()`` forever
        # waiting for ``pipe_connection_lost`` on the paused read pipe.
        if proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
        transport = getattr(proc, "_transport", None)
        if transport is not None:
            for fd in (0, 1, 2):
                pipe = transport.get_pipe_transport(fd)
                if pipe is not None:
                    pipe.close()
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if proc.returncode is None:
            await proc.wait()
        raise


def apply_media_worker_limits(
    address_space_bytes: int,
    *,
    cpu_seconds: int = 15,
) -> None:
    """Apply bounded memory, CPU, and core-dump limits inside an untrusted media child.

    Clamps requested soft/hard limits against any stricter hard limit already
    imposed by systemd or a container runtime so ``setrlimit`` never raises
    ``ValueError`` when running inside restricted environments.
    """
    _clamp_rlimit(resource.RLIMIT_AS, address_space_bytes)
    _clamp_rlimit(resource.RLIMIT_CPU, max(1, cpu_seconds))
    _clamp_rlimit(resource.RLIMIT_CORE, 0)
    _clamp_rlimit(resource.RLIMIT_FSIZE, 0)


def _clamp_rlimit(limit_kind: int, target: int) -> None:
    try:
        _soft, hard = resource.getrlimit(limit_kind)
    except (OSError, ValueError):
        return
    effective = target if hard == resource.RLIM_INFINITY else min(target, hard)
    try:
        resource.setrlimit(limit_kind, (effective, effective))
    except (OSError, ValueError):
        return
