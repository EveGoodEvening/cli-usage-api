"""Private POSIX path traversal, stable sibling locks and same-directory replacement."""

from __future__ import annotations

import fcntl
import os
import stat
import threading
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

MAX_FILE_BYTES = 1_048_576


class ConfigError(ValueError):
    """A safe configuration failure, without paths or file contents."""


def config_error() -> ConfigError:
    return ConfigError(
        "Cannot use local configuration. Check its schema and user-owned "
        "0700 directory / 0600 regular files; configuration was not repaired automatically."
    )


class ConfigFile:
    """Shared private file I/O; callers own schema and commit-error semantics."""

    def __init__(self, path: str | Path | None, filename: str) -> None:
        if path is None:
            root = os.environ.get("XDG_CONFIG_HOME")
            base = Path(root) if root and Path(root).is_absolute() else Path.home() / ".config"
            path = base / "cli-usage-api" / filename
        self.path = Path(os.path.abspath(path))
        self._thread_lock = threading.RLock()

    @contextmanager
    def _directory(self) -> Generator[int, None, None]:
        fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
        try:
            # Walk with directory descriptors so ancestor symlinks are not followed.
            for component in self.path.parent.parts[1:]:
                try:
                    os.mkdir(component, mode=0o700, dir_fd=fd)
                except FileExistsError:
                    pass
                child = os.open(component, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                os.close(fd)
                fd = child
            info = os.fstat(fd)
            if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
                raise config_error()
            yield fd
        finally:
            os.close(fd)

    @staticmethod
    def _check_file(fd: int) -> None:
        info = os.fstat(fd)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) != 0o600
            or info.st_nlink != 1
            or info.st_size > MAX_FILE_BYTES
        ):
            raise config_error()

    @contextmanager
    def _locked(self) -> Generator[int, None, None]:
        try:
            with self._thread_lock, self._directory() as directory:
                fd = os.open(
                    f".{self.path.name}.lock",
                    os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK,
                    0o600,
                    dir_fd=directory,
                )
                try:
                    self._check_file(fd)
                    fcntl.flock(fd, fcntl.LOCK_EX)
                    yield directory
                finally:
                    os.close(fd)
        except OSError:
            raise config_error() from None

    def _read_content(self, directory: int) -> bytes | None:
        try:
            fd = os.open(
                self.path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory
            )
        except FileNotFoundError:
            return None
        try:
            self._check_file(fd)
            with os.fdopen(fd, "rb", closefd=False) as source:
                content = source.read(MAX_FILE_BYTES + 1)
            if len(content) > MAX_FILE_BYTES:
                raise config_error()
        finally:
            os.close(fd)
        return content

    def _replace(self, directory: int, content: bytes) -> None:
        temporary = f".{self.path.name}.{uuid4()}.tmp"
        fd = os.open(
            temporary,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
            0o600,
            dir_fd=directory,
        )
        try:
            with os.fdopen(fd, "wb", closefd=False) as target:
                target.write(content)
                target.flush()
                os.fsync(fd)
            os.replace(temporary, self.path.name, src_dir_fd=directory, dst_dir_fd=directory)
        finally:
            os.close(fd)
            try:
                os.unlink(temporary, dir_fd=directory)
            except FileNotFoundError:
                pass
