"""Run official CLIs in their own process groups with no inherited terminal."""

from __future__ import annotations

import os
import signal
import subprocess
from collections.abc import Callable, Sequence

COMMAND_TIMEOUT = 90
CLI_ENV = {
    "DISABLE_AUTOUPDATER": "1",
    "DISABLE_TELEMETRY": "1",
    "DISABLE_ERROR_REPORTING": "1",
    "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
    "GROK_DISABLE_AUTOUPDATER": "1",
    "GROK_TELEMETRY_ENABLED": "0",
}


def kill_group(process: subprocess.Popen) -> None:
    """SIGKILL a child's whole process group (it leads its own session)."""
    if process.returncode is not None:
        return  # Already reaped: its pid (and group id) may have been reused.
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except OSError:
        pass


def run_command(
    argv: Sequence[str],
    timeout: float = COMMAND_TIMEOUT,
    *,
    track: Callable[[subprocess.Popen | None], None] | None = None,
) -> int | None:
    """Run a CLI without a TTY; discard output; kill its process group on timeout.

    ``track`` receives the live child right after it starts and ``None`` once it
    has been reaped, so a stop request can kill the command in flight.
    """
    try:
        process = subprocess.Popen(
            list(argv),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env={**os.environ, **CLI_ENV},
            start_new_session=True,
        )
    except OSError:
        return None
    try:
        # Tracking can itself be interrupted after Popen has started the child.
        if track is not None:
            track(process)
        return process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        kill_group(process)
        process.wait()
        return None
    except BaseException:
        # e.g. Ctrl-C in standalone mode: the child is in its own session and
        # would otherwise outlive this process and the instance lock.
        kill_group(process)
        process.wait()
        raise
    finally:
        if track is not None:
            track(None)
