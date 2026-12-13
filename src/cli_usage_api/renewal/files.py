"""Private renewal state, single-instance lock, bounded backups and redacted logs."""

from __future__ import annotations

import contextlib
import fcntl
import os
import stat
import tempfile
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Self

from cli_usage_api.login import MAX_FILE_BYTES

BACKUP_SUFFIX = ".keepalive-backup"
FileState = tuple[int, int, int]


class KeepaliveError(Exception):
    """Curated, secret-free setup error (invalid names, no logins, lock held)."""


def state_dir() -> Path:
    return Path.home() / ".local" / "state" / "usage-keepalive"


def read_limited(path: Path) -> bytes:
    """Apply the login file limit again when backing up or restoring a changed file."""
    with path.open("rb") as handle:
        content = handle.read(MAX_FILE_BYTES + 1)
    if len(content) > MAX_FILE_BYTES:
        raise OSError("Login file too large.")
    return content


def file_state(path: Path) -> FileState | None:
    try:
        status = os.stat(path)
    except OSError:
        return None
    return (status.st_ino, status.st_mtime_ns, status.st_size)


def write_private(path: Path, content: bytes) -> None:
    """Atomically write ``0600`` content through a unique same-directory temp file.

    ``mkstemp`` creates the temp with ``O_CREAT | O_EXCL`` (and ``O_NOFOLLOW``), so
    it can neither collide with nor follow a planted name; ``os.replace`` swaps the
    directory entry itself and never writes through a symlink at ``path``.
    """
    fd, temporary = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".keepalive-tmp", dir=path.parent
    )
    try:
        with os.fdopen(fd, "wb") as handle:
            os.fchmod(handle.fileno(), 0o600)
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temporary)
        raise


def _private_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True, mode=0o700)


class InstanceLock:
    """Single-instance advisory lock on ``~/.local/state/usage-keepalive/keepalive.lock``."""

    def __init__(self, path: Path | None = None) -> None:
        self._path = path
        self._fd: int | None = None

    def __enter__(self) -> Self:
        path = self._path or state_dir() / "keepalive.lock"
        try:
            _private_dir(path.parent)
            fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        except OSError as error:
            raise KeepaliveError("Cannot open the usage-keepalive lock file.") from error
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            os.close(fd)
            raise KeepaliveError("Another usage-keepalive is already running.") from error
        self._fd = fd
        return self

    def __exit__(self, *_exc: object) -> None:
        if self._fd is not None:
            fd, self._fd = self._fd, None
            os.close(fd)  # Closing the descriptor releases the flock.


def stamp(message: str) -> str:
    return f"{datetime.now(UTC).strftime('%Y-%m-%dT%H:%M:%SZ')} {message}"


def file_logger(path: Path | None = None) -> Callable[[str], None]:
    """Return a logger appending timestamped lines to an owner-only log file.

    Defaults to ``~/.local/state/usage-keepalive/keepalive.log``. The file is opened
    per line with ``O_NOFOLLOW``, created ``0600``, and must be a regular file; any
    ``OSError`` drops the line instead of raising.
    """
    target = path or state_dir() / "keepalive.log"

    def log(message: str) -> None:
        data = (stamp(message) + "\n").encode("utf-8", "replace")
        try:
            if path is None:
                _private_dir(target.parent)
            fd = os.open(
                target,
                os.O_WRONLY
                | os.O_APPEND
                | os.O_CREAT
                | os.O_NOFOLLOW
                | os.O_NONBLOCK
                | os.O_CLOEXEC,
                0o600,
            )
            try:
                if stat.S_ISREG(os.fstat(fd).st_mode):
                    os.write(fd, data)
            finally:
                os.close(fd)
        except OSError:
            return

    return log
