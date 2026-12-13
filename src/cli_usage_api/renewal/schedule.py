"""Per-login renewal and scope scheduling rules. No process or file I/O."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from cli_usage_api.renewal.observations import Observation, Scopes

WINDOW_SECONDS = 290  # Each CLI refreshes within 300 s of expiry; keep a margin.
UNKNOWN_EXPIRY_INTERVAL = 24 * 3600
RETRY_DELAYS = (30, 60, 120, 300, 600)
MAX_INTERVAL = 240  # Below WINDOW_SECONDS, so a check always lands inside the window.
DEFAULT_INTERVAL = 60


def _advanced_scopes(before: Observation, after: Observation) -> set[str]:
    prior = {key: value for key, value in before.scopes if value is not None}
    return {
        key
        for key, value in after.scopes
        if value is not None and (key not in prior or value > prior[key])
    }


@dataclass(slots=True)
class Target:
    """One official CLI login, scheduled from its own stored expiry."""

    name: str
    path: Callable[[], Path]
    observe: Callable[[Path], Observation]
    commands: tuple[tuple[str, ...], ...]
    backup: bool = False
    # Grok scopes that must never be marked stale (e.g. a saved account's selector).
    protected: frozenset[str] = frozenset()
    failures: int = 0
    next_attempt: float = 0.0
    alerted: bool = False
    last_seen: Observation | None = field(default=None)
    # Grok scopes that did not advance after a completed attempt, with the expiry
    # they were stuck at; a later change to that scope's expiry revives it.
    stale: dict[str, datetime | None] = field(default_factory=dict)
    # Scopes due in the latest attempt, and those that were due when it alerted.
    attempted: frozenset[str] = frozenset()
    failed_scopes: frozenset[str] = frozenset()

    def prune_stale(self, observation: Observation) -> None:
        current = dict(observation.scopes)
        for key in [key for key, value in self.stale.items() if current.get(key, 0) != value]:
            del self.stale[key]

    def live_scopes(self, observation: Observation) -> Scopes:
        # A scope protected or chosen by the reader after it went stale is live
        # again; filter here rather than mutate ``stale`` from the event loop.
        keep = self.protected | {observation.preferred}
        return tuple(
            (key, value)
            for key, value in observation.scopes
            if key not in self.stale or key in keep
        )

    def expiry(self, observation: Observation) -> datetime | None:
        """Scheduling expiry: earliest known expiry among non-stale scopes."""
        if not observation.scopes:
            return observation.expires_at
        known = [value for _, value in self.live_scopes(observation) if value is not None]
        return min(known) if known else None

    def other_due(self, observation: Observation, now: datetime) -> datetime | None:
        """Earliest known expiry among live scopes that were not part of the alert."""
        known = [
            value
            for key, value in self.live_scopes(observation)
            if key not in self.failed_scopes and value is not None
        ]
        return min(known) if known else None

    def in_window(self, observation: Observation, now: datetime) -> bool:
        expires_at = self.expiry(observation)
        return expires_at is None or (expires_at - now).total_seconds() <= WINDOW_SECONDS

    def advanced(self, before: Observation, after: Observation) -> bool:
        if not after.usable:
            return False
        if before.scopes or after.scopes:
            if _advanced_scopes(before, after):
                return True
            return self.expiry(before) is None and self.expiry(after) is None
        if after.expires_at is None:
            return before.expires_at is None
        return before.expires_at is None or after.expires_at > before.expires_at

    def due_scopes(self, observation: Observation, now: datetime) -> frozenset[str]:
        return frozenset(
            key
            for key, value in self.live_scopes(observation)
            if value is not None and (value - now).total_seconds() <= WINDOW_SECONDS
        )

    def mark_stale(self, before: Observation, after: Observation) -> list[str]:
        """Ignore only unchanged, due scopes when another definitely advanced."""
        advanced = _advanced_scopes(before, after)
        if not after.usable or not advanced:
            return []
        current = dict(after.scopes)
        candidates = sorted(
            key
            for key in self.attempted - advanced - self.protected - {after.preferred}
            if key in current
        )
        for key in candidates:
            self.stale[key] = current[key]
        return candidates

    def wait_seconds(self, now: datetime, monotonic: float) -> float | None:
        """Next meaningful wakeup, or None when waiting for a changed login."""
        seen = self.last_seen
        if seen is None or not seen.usable:
            return None
        expires_at = self.other_due(seen, now) if self.alerted else self.expiry(seen)
        if self.alerted and expires_at is None:
            return None
        if self.next_attempt > monotonic:
            return self.next_attempt - monotonic
        if expires_at is not None:
            return (expires_at - now).total_seconds() - WINDOW_SECONDS
        return None
