"""Opt-in keepalive that lets official CLIs renew their own file-backed logins.

The usage reader never refreshes credentials or reads refresh tokens. On a
headless host nobody runs the official CLIs, so their access tokens lapse. This
separate loop invokes each official CLI shortly before its stored access token
expires, so that CLI performs its own refresh and rewrites its own file.

Each CLI only refreshes inside a short pre-expiry window (five minutes for all
three at the inspected source revisions), so the loop schedules from the stored
expiry instead of a fixed timer, and success is judged solely by re-reading the
file and observing that the expiry advanced.

Token fields are read only to check that they are present and to decode expiry
hints (Codex: the access-token JWT ``exp``, decoded without verification). Command
output is discarded; no token value is ever logged or printed.

Grok: every selectable keyed scope is observed separately. An attempt succeeds when
any scope's expiry advanced. A due scope that stays put is marked stale (logged once
and ignored for scheduling) only when the command exited 0 and another scope
advanced in the same attempt, which proves the CLI refreshed its active scope. The
scope a no-selector reader would select (the only modern scope, else legacy) is
never marked stale, nor is an explicit selector of an enabled saved Grok account
reading the default login file (see :func:`grok_protected_scopes`). Any other outcome is
an ordinary failure with retry; after an alert, a different live scope entering
its own window still gets an attempt so it does not lapse with the failed one.

When an attempt leaves the login file missing or unusable, the loop alerts at once
and waits for a new login instead of retrying; a deleted file (logout) also
discards the refresh-token backup.

Claude Code: ``claude auth status`` first (no model call). Its refresh can be
lost when the CLI exits before persisting it, so the credentials file is backed
up (owner-only, same directory) before the attempt and restored only when the
file is left blank or unreadable. A restored backup cannot revive a refresh
token already consumed upstream; that case ends in a manual ``/login`` alert.
If ``auth status`` did not advance the expiry, a minimal Haiku print-mode
request follows, which costs a small amount of subscription quota.

Stopping is cooperative (:meth:`Keepalive.request_stop`): no target or command
starts afterwards, and the in-flight command's process group is killed. A stopped
attempt counts as neither success nor failure.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import os
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Collection, Sequence
from datetime import UTC, datetime
from pathlib import Path

from cli_usage_api.domain import Account, CredentialKind, ProviderId
from cli_usage_api.login import CredentialResolutionError
from cli_usage_api.renewal.files import (
    BACKUP_SUFFIX,
    FileState,
    InstanceLock,
    KeepaliveError,
    file_logger,
    file_state,
    read_limited,
    stamp,
    state_dir,
    write_private,
)
from cli_usage_api.renewal.observations import (
    Observation,
    Scopes,
    claude_path,
    codex_path,
    grok_default_forms,
    grok_path,
    grok_protected_scopes,
    observe_claude,
    observe_codex,
    observe_grok,
    resolve_grok_references,
    scope_label,
)
from cli_usage_api.renewal.process import (
    CLI_ENV,
    COMMAND_TIMEOUT,
    kill_group,
    run_command,
)
from cli_usage_api.renewal.schedule import (
    DEFAULT_INTERVAL,
    MAX_INTERVAL,
    RETRY_DELAYS,
    UNKNOWN_EXPIRY_INTERVAL,
    WINDOW_SECONDS,
    Target,
)

__all__ = [
    "BACKUP_SUFFIX",
    "CLAUDE_MODEL",
    "CLAUDE_MODES",
    "CLAUDE_STATUS",
    "CLI_ENV",
    "CODEX_DOCTOR",
    "COMMAND_TIMEOUT",
    "DEFAULT_INTERVAL",
    "GROK_SESSIONS",
    "LOGIN_PATHS",
    "MAX_INTERVAL",
    "RETRY_DELAYS",
    "UNKNOWN_EXPIRY_INTERVAL",
    "WINDOW_SECONDS",
    "Account",
    "CredentialKind",
    "CredentialResolutionError",
    "FileState",
    "InstanceLock",
    "Keepalive",
    "KeepaliveError",
    "Observation",
    "ProviderId",
    "Scopes",
    "Target",
    "build",
    "claude_path",
    "codex_path",
    "file_logger",
    "grok_default_forms",
    "grok_path",
    "grok_protected_scopes",
    "main",
    "observe_claude",
    "observe_codex",
    "observe_grok",
    "resolve_grok_references",
    "run_async",
    "run_command",
    "state_dir",
]

CLAUDE_STATUS = ("claude", "auth", "status")
CLAUDE_MODEL = (
    "claude",
    "-p",
    "Reply with the single word OK.",
    "--model",
    "haiku",
    "--effort",
    "low",
    "--tools",
    "",
    "--max-turns",
    "1",
    "--output-format",
    "json",
)
CODEX_DOCTOR = ("codex", "doctor", "--json")
GROK_SESSIONS = ("grok", "sessions", "list", "-n", "1")


class Keepalive:
    """The scheduling loop body. ``tick`` runs in a worker thread.

    ``request_stop`` is thread-safe and cooperative: no new target or command starts
    after it, and the official CLI command in flight (when run through the default
    runner) has its process group killed. ``wait_idle`` returns once no tick runs.
    """

    def __init__(
        self,
        targets: Sequence[Target],
        *,
        log: Callable[[str], None],
        run: Callable[[Sequence[str]], int | None] | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self.targets = list(targets)
        self._log = log
        self._run = run if run is not None else self._run_tracked
        self._clock = clock
        self._monotonic = monotonic
        self._state = threading.Lock()
        self._stop = threading.Event()
        self._idle = threading.Event()
        self._idle.set()
        self._process: subprocess.Popen | None = None

    def log(self, message: str) -> None:
        self._log(message)

    @property
    def stopping(self) -> bool:
        return self._stop.is_set()

    def request_stop(self) -> None:
        """Stop starting work and kill the in-flight official CLI command, if any."""
        with self._state:
            self._stop.set()
            if self._process is not None:
                kill_group(self._process)

    def wait_idle(self, timeout: float | None = None) -> bool:
        """Wait until no tick is running; ``True`` when idle."""
        return self._idle.wait(timeout)

    def _track(self, process: subprocess.Popen | None) -> None:
        with self._state:
            self._process = process
            if process is not None and self._stop.is_set():
                kill_group(process)  # Started just as the stop arrived.

    def _run_tracked(self, argv: Sequence[str]) -> int | None:
        return run_command(argv, track=self._track)

    def set_protected(self, name: str, scopes: Collection[str]) -> None:
        """Atomically replace a target's protected Grok scopes."""
        protected = frozenset(scope for scope in scopes if isinstance(scope, str) and scope)
        for target in self.targets:
            if target.name == name:
                target.protected = protected

    def _event(self, target: Target, event: str, observation: Observation | None = None) -> None:
        detail = ""
        expires_at = None if observation is None else target.expiry(observation)
        if expires_at is not None:
            remaining = int((expires_at - self._clock()).total_seconds())
            detail = f" expires_in={remaining}s"
        self._log(f"{target.name} {event}{detail}")

    def tick(self) -> None:
        with self._state:
            if self._stop.is_set():
                return
            self._idle.clear()
        try:
            for target in self.targets:
                if self._stop.is_set():
                    return
                try:
                    self._tick(target)
                except Exception as error:  # noqa: BLE001 - one target must not stop the loop
                    # Only the type name: messages could quote file content.
                    self._log(f"{target.name} tick_error type={type(error).__name__}")
                    target.next_attempt = max(
                        target.next_attempt, self._monotonic() + RETRY_DELAYS[0]
                    )
        finally:
            self._idle.set()

    def _tick(self, target: Target) -> None:
        path = target.path()
        observation = target.observe(path)
        target.prune_stale(observation)
        previous = target.last_seen
        now, monotonic = self._clock(), self._monotonic()
        if not observation.usable and previous is not None and target.backup:
            # Logout can happen during a backoff or while waiting for manual login.
            self._discard_if_logged_out(target, path)
        if not observation.usable and (previous is None or previous.usable):
            self._event(target, "ALERT login file missing or unusable; log in again")
        if target.alerted:
            # Wait for a manual re-login: a changed, usable file state resets.
            if not observation.usable or observation == previous:
                target.last_seen = observation
                other = target.other_due(observation, now) if observation.usable else None
                if (
                    other is not None
                    and (other - now).total_seconds() <= WINDOW_SECONDS
                    and monotonic >= target.next_attempt
                ):
                    # A different live scope is due: give the CLI a chance to renew it.
                    self._attempt(target, path, observation)
                return
            target.alerted = False
            target.failed_scopes = frozenset()
            self._recovered(target, path, observation)
        elif (
            observation.usable
            and previous is not None
            and target.failures
            and (
                not target.in_window(observation, now) or self._later(target, observation, previous)
            )
        ):
            # Renewed without us (e.g. an interactive CLI session or /login).
            self._recovered(target, path, observation)
        target.last_seen = observation
        if monotonic < target.next_attempt or not observation.usable:
            return
        if not target.in_window(observation, now):
            return
        self._attempt(target, path, observation)

    @staticmethod
    def _later(target: Target, observation: Observation, previous: Observation) -> bool:
        current, prior = target.expiry(observation), target.expiry(previous)
        return current is not None and prior is not None and current > prior

    def _recovered(self, target: Target, path: Path, observation: Observation) -> None:
        target.failures, target.next_attempt = 0, 0.0
        self._discard_backup(target, path)
        self._event(target, "recovered", observation)

    def _backup_path(self, target: Target, path: Path) -> Path | None:
        return path.with_name(path.name + BACKUP_SUFFIX) if target.backup else None

    def _discard_backup(self, target: Target, path: Path) -> None:
        backup = self._backup_path(target, path)
        if backup is None:
            return
        try:
            backup.unlink(missing_ok=True)
        except OSError:
            self._event(target, "backup_delete_failed")

    def _attempt(self, target: Target, path: Path, before: Observation) -> None:
        if self._stop.is_set():
            return
        backup = self._backup_path(target, path)
        if backup is not None:
            try:
                write_private(backup, read_limited(path))
            except OSError:
                self._event(target, "backup_failed_skipping")
                self._schedule_retry(target, before)
                return
        target.attempted = target.due_scopes(before, self._clock())
        after = before
        for argv in target.commands:
            if self._stop.is_set():
                self._event(target, "attempt_stopped")
                return
            code = self._run(argv)
            state = file_state(path)
            after = target.observe(path)
            if (
                backup is not None
                and not after.usable
                and self._restore(target, path, backup, state)
            ):
                after = target.observe(path)
            if self._stop.is_set():
                # Killed or interrupted by a stop: neither success nor failure. The
                # restore rules above already kept the file safe; the backup stays.
                self._event(target, f"attempt_stopped via={argv[1]}")
                return
            if not after.usable:
                self._unusable(target, path, after)
                return
            if target.advanced(before, after):
                if code == 0:
                    for key in target.mark_stale(before, after):
                        self._log(f"{target.name} stale_scope_ignored scope={scope_label(key)}")
                target.failures, target.next_attempt = 0, 0.0
                target.alerted, target.failed_scopes = False, frozenset()
                target.last_seen = after
                self._discard_backup(target, path)
                if target.expiry(after) is None:
                    # Unknown expiry: renew on a slow fixed cadence instead.
                    target.next_attempt = self._monotonic() + UNKNOWN_EXPIRY_INTERVAL
                    self._event(
                        target,
                        f"ran_unknown_expiry via={argv[1]} next_in={UNKNOWN_EXPIRY_INTERVAL}s",
                    )
                else:
                    self._event(target, f"refreshed via={argv[1]}", after)
                return
            outcome = "timeout_or_missing" if code is None else f"exit={code}"
            self._event(target, f"not_advanced via={argv[1]} {outcome}", after)
        self._schedule_retry(target, after)

    def _unusable(self, target: Target, path: Path, after: Observation) -> None:
        """The attempt left no usable login: alert now and wait for a new login."""
        target.last_seen = after
        target.alerted = True
        target.failed_scopes = frozenset()
        self._discard_if_logged_out(target, path)
        self._event(target, "ALERT login file missing or unusable; log in again")

    def _discard_if_logged_out(self, target: Target, path: Path) -> None:
        """Only absence, never a read or parse failure, establishes logout."""
        try:
            os.lstat(path)
        except FileNotFoundError:
            self._discard_backup(target, path)
        except OSError:
            pass

    def _restore(self, target: Target, path: Path, backup: Path, state: FileState | None) -> bool:
        """Restore only an unchanged, still-unusable file; never undo a logout or login."""
        if state is None:
            self._event(target, "restore_skipped_file_missing")
            return False
        if target.observe(path).usable:
            return False
        if file_state(path) != state:
            self._event(target, "restore_skipped_file_changed")
            return False
        try:
            write_private(path, read_limited(backup))
        except OSError:
            self._event(target, "restore_failed")
            return False
        self._event(target, "restored_backup")
        return True

    def _schedule_retry(self, target: Target, observation: Observation) -> None:
        target.last_seen = observation
        if target.failures >= len(RETRY_DELAYS):
            target.alerted = True
            target.failed_scopes = target.failed_scopes | target.attempted
            target.next_attempt = self._monotonic() + RETRY_DELAYS[-1]
            kept = "; backup kept" if target.backup else ""
            self._event(target, f"ALERT manual login required{kept}", observation)
            return
        delay = RETRY_DELAYS[target.failures]
        target.failures += 1
        target.next_attempt = self._monotonic() + delay
        self._event(target, f"retry_in={delay}s attempt={target.failures}", observation)

    def sleep_seconds(self, interval: float = DEFAULT_INTERVAL) -> float:
        """Sleep until the next window start or backoff expiry, at most ``interval``."""
        now, monotonic = self._clock(), self._monotonic()
        wait = float(interval)
        for target in self.targets:
            delay = target.wait_seconds(now, monotonic)
            if delay is not None:
                wait = min(wait, delay)
        return max(1.0, wait)


CLAUDE_MODES = {
    "hybrid": (CLAUDE_STATUS, CLAUDE_MODEL),
    "status": (CLAUDE_STATUS,),
    "model": (CLAUDE_MODEL,),
}
LOGIN_PATHS: dict[str, Callable[[], Path]] = {
    "claude": claude_path,
    "codex": codex_path,
    "grok": grok_path,
}


def _target(name: str, claude_mode: str, grok_protected: frozenset[str]) -> Target:
    if name == "claude":
        return Target("claude", claude_path, observe_claude, CLAUDE_MODES[claude_mode], backup=True)
    if name == "codex":
        return Target("codex", codex_path, observe_codex, (CODEX_DOCTOR,))
    return Target("grok", grok_path, observe_grok, (GROK_SESSIONS,), protected=grok_protected)


def build(
    names: Sequence[str] | None,
    claude_mode: str = "hybrid",
    *,
    log: Callable[[str], None],
    grok_protected_scopes: Collection[str] = (),
) -> Keepalive:
    """Build a keepalive for ``names`` (``None``: every CLI whose login file exists).

    Does not take the single-instance lock; see :class:`InstanceLock`.
    """
    if claude_mode not in CLAUDE_MODES:
        raise KeepaliveError(f"Unknown Claude mode; choose one of {', '.join(CLAUDE_MODES)}.")
    if names is None:
        selected = list(LOGIN_PATHS)
    else:
        if isinstance(names, str) or not names:
            raise KeepaliveError("Name at least one CLI to keep alive.")
        if not all(isinstance(name, str) and name in LOGIN_PATHS for name in names):
            raise KeepaliveError(f"Unknown CLI; choose from {', '.join(LOGIN_PATHS)}.")
        selected = list(dict.fromkeys(names))
    present = [name for name in selected if _exists(LOGIN_PATHS[name]())]
    if not present:
        raise KeepaliveError("No official CLI login files found; log in first.")
    if names is None:
        selected = present
    protected = frozenset(
        scope for scope in grok_protected_scopes if isinstance(scope, str) and scope
    )
    return Keepalive([_target(name, claude_mode, protected) for name in selected], log=log)


def _exists(path: Path) -> bool:
    try:
        os.stat(path)
    except OSError:
        return False
    return True


async def run_async(keepalive: Keepalive, stop: asyncio.Event) -> None:
    """Tick in a worker thread until ``stop`` is set or a stop was requested.

    Cancelling an ``asyncio.to_thread`` await does not stop its thread: callers must
    call ``keepalive.request_stop()`` (which kills the in-flight CLI command and
    prevents new ones) and then wait for this coroutine or ``wait_idle``. A stop
    during the sleep returns immediately. Cancellation propagates normally.
    """

    def stopped() -> bool:
        return stop.is_set() or bool(getattr(keepalive, "stopping", False))

    while not stopped():
        try:
            await asyncio.to_thread(keepalive.tick)
            delay = keepalive.sleep_seconds()
        except Exception as error:  # noqa: BLE001 - the loop must outlive one bad tick
            keepalive.log(f"keepalive loop_error type={type(error).__name__}")
            delay = RETRY_DELAYS[0]
        if stopped():
            return
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), timeout=delay)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="usage-keepalive",
        description="Invoke official CLIs shortly before their stored logins expire so "
        "they renew their own credential files. Output contains no secrets.",
    )
    parser.add_argument(
        "--cli",
        action="append",
        choices=tuple(LOGIN_PATHS),
        default=None,
        help="Login to keep alive (repeatable; default: every CLI with a login file).",
    )
    parser.add_argument(
        "--claude-mode",
        choices=tuple(CLAUDE_MODES),
        default="hybrid",
        help="hybrid: 'claude auth status', then a minimal Haiku request only if the "
        "expiry did not advance (uses a little quota). Default: hybrid.",
    )
    parser.add_argument(
        "--interval",
        type=int,
        default=DEFAULT_INTERVAL,
        help=f"Maximum seconds between checks (10-{MAX_INTERVAL}; default "
        f"{DEFAULT_INTERVAL}). The loop also wakes at each window start and backoff expiry.",
    )
    parser.add_argument("--once", action="store_true", help="Check once and exit.")
    return parser


def _log(message: str) -> None:
    print(stamp(message), flush=True)


def _saved_grok_scopes(log: Callable[[str], None]) -> frozenset[str]:
    """Read saved accounts once (never written); fail soft without protection."""
    from cli_usage_api.storage import AccountStore, ConfigError

    try:
        accounts = AccountStore().load()
        return grok_protected_scopes(accounts, resolved=resolve_grok_references(accounts))
    except ConfigError:
        log("accounts unavailable; no protected Grok scopes")
        return frozenset()


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if not 10 <= args.interval <= MAX_INTERVAL:
        print(f"--interval must be between 10 and {MAX_INTERVAL} seconds.", file=sys.stderr)
        return 2
    try:
        keepalive = build(
            args.cli,
            args.claude_mode,
            log=_log,
            grok_protected_scopes=_saved_grok_scopes(_log),
        )
        with InstanceLock():
            _log("keepalive started for " + ", ".join(t.name for t in keepalive.targets))
            while True:
                keepalive.tick()
                if args.once:
                    return 0
                time.sleep(keepalive.sleep_seconds(args.interval))
    except KeepaliveError as error:
        print(str(error), file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 0
