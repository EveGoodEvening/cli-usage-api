"""Lifecycle of the opt-in login renewal worker embedded in either host."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Callable, Sequence

from cli_usage_api import keepalive
from cli_usage_api.commands.arguments import CommandError
from cli_usage_api.domain import Account, sanitize_text
from cli_usage_api.renewal.files import stamp


class KeepaliveService:
    """usage-keepalive in the host event loop; logs to its private file only.

    ``echo`` (headless api serve) also prints log lines to stdout. In the dashboard,
    an ``ALERT`` line raises a warning notification instead; nothing is written to
    the terminal the TUI owns. As a ``UsageApp`` observer, account changes replace
    the protected Grok scopes. ``stop`` requests a cooperative stop (no new target
    or command; the in-flight official CLI's process group is killed) and waits for
    the worker thread; ``join`` waits without a bound, so the instance lock is
    released only after the worker has returned.
    """

    STOP_SECONDS = 10.0

    def __init__(
        self,
        names: Sequence[str] | None,
        claude_mode: str | None,
        accounts: Sequence[Account],
        *,
        echo: bool,
        log_file: Callable[[str], None] | None = None,
    ) -> None:
        self._file = log_file if log_file is not None else keepalive.file_logger()
        self._echo = echo
        self._alert: Callable[[str], None] | None = None
        # Resolved once here: later account changes are matched lexically, so
        # token-supplied references never cause filesystem lookups on the loop.
        self._grok_defaults = keepalive.grok_default_forms()
        # References already saved at startup are resolved now, before the loop runs,
        # so a symlinked or unnormalized saved path keeps its protection.
        self._grok_resolved = keepalive.resolve_grok_references(accounts)
        try:
            self.keepalive = keepalive.build(
                names,
                claude_mode or "hybrid",
                log=self.log,
                grok_protected_scopes=keepalive.grok_protected_scopes(
                    accounts, default_forms=self._grok_defaults, resolved=self._grok_resolved
                ),
            )
        except keepalive.KeepaliveError as error:
            raise CommandError(str(error)) from None
        self.names = tuple(target.name for target in self.keepalive.targets)
        self._stop: asyncio.Event | None = None
        self._task: asyncio.Task | None = None
        self._stopped_logged = False

    def publish(self, snapshot) -> None:
        """Observer hook; snapshots are irrelevant to keepalive."""

    def accounts_changed(self, accounts: Sequence[Account]) -> None:
        """Observer hook: protect the selectors the changed accounts now read."""
        self.keepalive.set_protected(
            "grok",
            keepalive.grok_protected_scopes(
                tuple(accounts), default_forms=self._grok_defaults, resolved=self._grok_resolved
            ),
        )

    @property
    def note(self) -> str:
        if self._task is None:
            return ""
        return "keepalive " + ",".join(self.names)

    def log(self, message: str) -> None:
        # Called from keepalive's worker thread as well as the loop thread.
        self._file(message)
        if self._echo:
            print(stamp(message), flush=True)
        alert = self._alert
        if alert is not None and "ALERT" in message:
            alert(message)

    async def start(self, host=None) -> None:
        if host is not None:
            loop = asyncio.get_running_loop()
            text = sanitize_text

            def alert(message: str) -> None:
                with contextlib.suppress(RuntimeError):
                    loop.call_soon_threadsafe(
                        lambda: host.notify(
                            text(message, max_length=200),
                            title="keepalive",
                            severity="warning",
                            timeout=60,
                        )
                    )

            self._alert = alert
        self._stop = asyncio.Event()
        self.log("keepalive started for " + ", ".join(self.names))
        self._task = asyncio.create_task(
            keepalive.run_async(self.keepalive, self._stop), name="usage-keepalive"
        )

    async def stop(self) -> None:
        self._alert = None
        # Cancelling the to_thread await would not stop the worker thread: ask it
        # to stop (killing the in-flight CLI) and wait for it to actually return.
        self.keepalive.request_stop()
        if self._task is None or self._stop is None:
            return
        self._stop.set()
        try:
            await asyncio.wait_for(asyncio.shield(self._task), self.STOP_SECONDS)
        except TimeoutError:
            self._task.cancel()
            with contextlib.suppress(BaseException):
                await self._task
        except Exception:  # noqa: BLE001, S110 - Shutdown continues; no detail is printed.
            pass
        if self.keepalive.wait_idle(0):
            self._log_stopped()
        else:
            self.log("keepalive stopping; waiting for the running command to end")

    def join(self) -> None:
        """Block until the worker has returned (called before releasing the lock)."""
        self.keepalive.request_stop()
        self.keepalive.wait_idle()
        if self._task is not None:
            self._log_stopped()

    def _log_stopped(self) -> None:
        if not self._stopped_logged:
            self._stopped_logged = True
            self.log("keepalive stopped")


@contextlib.contextmanager
def keepalive_lock(service: KeepaliveService):
    """Hold the instance lock until ``service``'s worker thread has returned."""
    try:
        lock = keepalive.InstanceLock().__enter__()
    except keepalive.KeepaliveError as error:
        raise CommandError(str(error)) from None
    try:
        yield
    finally:
        try:
            service.join()
        finally:
            lock.__exit__(None, None, None)
