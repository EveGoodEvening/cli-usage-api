"""Nonsecret UI preferences: schema 1 compatibility, schema 2 language, locked updates."""

import json
import threading

import pytest

from cli_usage_api.storage import ConfigError, SettingsStore, UiPreferences


@pytest.fixture
def store(tmp_path):
    return SettingsStore(tmp_path / "private" / "settings.json")


def write(store, content):
    store.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    store.path.write_bytes(content if isinstance(content, bytes) else content.encode())
    store.path.chmod(0o600)


def test_missing_file_has_no_preferences(store):
    assert store.load_preferences() == UiPreferences()
    assert store.load_theme() is None


def test_legacy_schema_1_file_loads_unchanged(store):
    legacy = b'{"schema_version": 1, "theme": "dracula"}'
    write(store, legacy)
    assert store.load_preferences() == UiPreferences(theme="dracula", language=None)
    assert store.load_theme() == "dracula"
    # Loading never rewrites the file.
    assert store.path.read_bytes() == legacy


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        ({"schema_version": 2, "theme": "nord"}, UiPreferences(theme="nord")),
        ({"schema_version": 2, "language": "en"}, UiPreferences(language="en")),
        (
            {"schema_version": 2, "theme": "nord", "language": "zh"},
            UiPreferences(theme="nord", language="zh"),
        ),
        # The store checks syntax only; the app decides which languages it supports.
        ({"schema_version": 2, "language": "fr"}, UiPreferences(language="fr")),
        ({"schema_version": 2, "language": "zh-Hant"}, UiPreferences(language="zh-Hant")),
    ],
)
def test_schema_2_variants_load(store, data, expected):
    write(store, json.dumps(data))
    assert store.load_preferences() == expected


@pytest.mark.parametrize(
    "content",
    [
        '{"schema_version": 1, "theme": "nord", "language": "en"}',
        '{"schema_version": 1, "language": "en"}',
        '{"schema_version": 1}',
        '{"schema_version": 2}',
        '{"schema_version": 2, "theme": "nord", "extra": 1}',
        '{"schema_version": 3, "theme": "nord"}',
        '{"schema_version": true, "theme": "nord"}',
        '{"schema_version": 2, "language": "EN"}',
        '{"schema_version": 2, "language": "english"}',
        '{"schema_version": 2, "language": ""}',
        '{"schema_version": 2, "language": 1}',
        '{"schema_version": 2, "language": null}',
        '{"schema_version": 2, "theme": ""}',
        '{"schema_version": 2, "theme": NaN}',
        '{"schema_version": 2, "language": "en", "language": "zh"}',
        "[]",
        "not json",
    ],
)
def test_invalid_files_raise_and_are_never_overwritten(store, content):
    write(store, content)
    with pytest.raises(ConfigError):
        store.load_preferences()
    with pytest.raises(ConfigError):
        store.save_language("en")
    with pytest.raises(ConfigError):
        store.save_theme("nord")
    assert store.path.read_text() == content


def test_save_without_language_writes_schema_1(store):
    store.save_theme("dracula")
    assert store.path.read_bytes() == b'{"schema_version": 1, "theme": "dracula"}'


def test_save_language_keeps_theme_and_vice_versa(store):
    store.save_theme("dracula")
    store.save_language("en")
    assert json.loads(store.path.read_text()) == {
        "schema_version": 2,
        "theme": "dracula",
        "language": "en",
    }
    store.save_theme("nord")
    assert store.load_preferences() == UiPreferences(theme="nord", language="en")
    store.save_language("zh")
    assert store.load_preferences() == UiPreferences(theme="nord", language="zh")


def test_language_only_file(store):
    store.save_language("en")
    assert json.loads(store.path.read_text()) == {"schema_version": 2, "language": "en"}
    assert store.load_theme() is None


@pytest.mark.parametrize("value", ["", "EN", "english", "e", 1, None])
def test_invalid_language_is_rejected_before_writing(store, value):
    with pytest.raises(ConfigError):
        store.save_language(value)
    assert not store.path.exists()


def test_a_fresh_store_reads_the_saved_language(store):
    store.save_language("en")
    assert SettingsStore(store.path).load_preferences().language == "en"


def test_concurrent_saves_of_different_fields_both_survive(store):
    store.save_theme("nord")
    barrier = threading.Barrier(2)

    def theme():
        barrier.wait()
        for _ in range(20):
            store.save_theme("dracula")

    def language():
        barrier.wait()
        for _ in range(20):
            SettingsStore(store.path).save_language("en")

    threads = [threading.Thread(target=theme), threading.Thread(target=language)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    assert store.load_preferences() == UiPreferences(theme="dracula", language="en")
