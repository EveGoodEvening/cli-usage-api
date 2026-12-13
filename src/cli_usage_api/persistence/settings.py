"""User interface preferences live independently of account data."""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, replace
from pathlib import Path

from cli_usage_api.core.json_input import strict_json
from cli_usage_api.persistence.files import ConfigFile, config_error


@dataclass(frozen=True, slots=True)
class UiPreferences:
    """Saved nonsecret UI choices; ``None`` means nothing is saved for that field."""

    theme: str | None = None
    language: str | None = None


_LANGUAGE_TAG = re.compile(r"[a-z]{2,3}(?:-[A-Za-z0-9]{2,8})?")


class SettingsStore(ConfigFile):
    """Nonsecret UI preferences, independent of accounts and credential stores.

    Schema 1 is ``{"schema_version": 1, "theme": ...}``; schema 2 adds an optional
    ``language`` and makes each field optional (at least one present). A file
    without a language is still written as schema 1, so older builds keep reading
    it. The store checks syntax only: the app decides which values it supports.
    """

    def __init__(self, path: str | Path | None = None) -> None:
        super().__init__(path, "settings.json")

    @staticmethod
    def _theme(value: object) -> str:
        if not isinstance(value, str) or not 1 <= len(value) <= 128:
            raise config_error()
        return value

    @staticmethod
    def _language(value: object) -> str:
        if not isinstance(value, str) or _LANGUAGE_TAG.fullmatch(value) is None:
            raise config_error()
        return value

    def _read(self, directory: int) -> UiPreferences:
        content = self._read_content(directory)
        if content is None:
            return UiPreferences()
        try:
            data = strict_json(content)
            if type(data) is not dict or type(data.get("schema_version")) is not int:
                raise config_error()
            version = data["schema_version"]
            fields = set(data) - {"schema_version"}
            if version == 1 and fields == {"theme"}:
                return UiPreferences(theme=self._theme(data["theme"]))
            if version == 2 and fields and fields <= {"theme", "language"}:
                return UiPreferences(
                    theme=self._theme(data["theme"]) if "theme" in data else None,
                    language=self._language(data["language"]) if "language" in data else None,
                )
            raise config_error()
        except (ValueError, TypeError, RecursionError, UnicodeError):
            raise config_error() from None

    @staticmethod
    def _encode(preferences: UiPreferences) -> bytes:
        if preferences.language is None:
            # Byte-identical to the schema-1 file older builds write and read.
            data: dict[str, object] = {"schema_version": 1, "theme": preferences.theme}
        else:
            data = {"schema_version": 2}
            if preferences.theme is not None:
                data["theme"] = preferences.theme
            data["language"] = preferences.language
        return json.dumps(data).encode("utf-8")

    def _update(self, **changes: str) -> None:
        # Read-modify-write under the sibling lock: saving one field keeps the other,
        # and a corrupt file raises before anything is overwritten.
        with self._locked() as directory:
            preferences = replace(self._read(directory), **changes)
            self._replace(directory, self._encode(preferences))
            os.fsync(directory)

    def load_preferences(self) -> UiPreferences:
        with self._locked() as directory:
            return self._read(directory)

    def load_theme(self) -> str | None:
        return self.load_preferences().theme

    def save_theme(self, theme: str) -> None:
        self._update(theme=self._theme(theme))

    def save_language(self, language: str) -> None:
        self._update(language=self._language(language))
