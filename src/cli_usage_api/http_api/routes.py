"""Exact v1 routes. Path matching runs only after authentication."""

from __future__ import annotations

from dataclasses import dataclass

from cli_usage_api.core.identity import CANONICAL_UUID

ALL_METHODS = "GET, HEAD, OPTIONS, POST, PUT, PATCH, DELETE"
KNOWN_METHODS = frozenset(ALL_METHODS.split(", "))
READ_METHODS = "GET, HEAD, OPTIONS"
WRITE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
NO_BODY_ROUTES = frozenset({"remove", "reconnect"})

_ACCOUNTS = "/api/v1/accounts"
_ACCOUNT_PATH = _ACCOUNTS + "/"


@dataclass(frozen=True, slots=True)
class Match:
    route: str | None = None
    account_id: str | None = None
    allow: str | None = None


def _methods(**actions: str) -> dict[str, str]:
    # The insertion order defines Allow. HEAD and GET always share an action.
    if "GET" in actions:
        return {"GET": actions["GET"], "HEAD": actions["GET"], **actions}
    return actions


_FIXED = {
    "/api/v1/session": _methods(GET="session"),
    "/api/v1/dashboard": _methods(GET="dashboard"),
    _ACCOUNTS: _methods(GET="accounts", POST="create"),
    _ACCOUNT_PATH + "prepare": _methods(POST="prepare"),
    _ACCOUNT_PATH + "order": _methods(PUT="order"),
}
_ACCOUNT = _methods(GET="account", PATCH="update", DELETE="remove")
_RECONNECT = _methods(POST="reconnect")


def resolve(path: str, method: str) -> Match:
    """A missing route with an Allow header is 405. A missing path is 404."""
    actions = _FIXED.get(path)
    account_id = None
    if actions is not None:
        # Historically GET/HEAD /accounts/prepare and /order fall through as bad IDs.
        if method in {"GET", "HEAD"} and "GET" not in actions:
            return Match()
    elif path.startswith(_ACCOUNT_PATH):
        account_id, slash, tail = path[len(_ACCOUNT_PATH) :].partition("/")
        if not CANONICAL_UUID.fullmatch(account_id):
            return Match()
        if not slash:
            actions = _ACCOUNT
        elif tail == "reconnect":
            actions = _RECONNECT
        else:
            return Match()
    else:
        return Match()
    action = actions.get(method)
    if action is None:
        return Match(allow=", ".join((*actions, "OPTIONS")))
    return Match(action, account_id)
