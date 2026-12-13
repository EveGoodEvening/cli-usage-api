"""Offline installed-entry check of account writes in both HTTP serving modes.

Run with "uv run python scripts/api_smoke.py". Each process gets a new temporary
home, one synthetic API token, a loopback socket and disabled accounts without a
credential source. No provider, first-party CLI or external HTTP endpoint is used.
"""

from __future__ import annotations

import json
import signal
import socket
import time
from http.client import HTTPConnection
from pathlib import Path

from tui_smoke import PtySession, SmokeFailure, installed_usage

from cli_usage_api.storage import ApiTokenStore

HOST = "127.0.0.1"
ORIGIN = "http://localhost:5173"
ACCOUNTS = "/api/v1/accounts"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise SmokeFailure(message)


class Probe:
    def __init__(self) -> None:
        # Ask the OS for a free port immediately before launching the CLI.
        with socket.socket() as sock:
            sock.bind((HOST, 0))
            self.port = sock.getsockname()[1]
        self.token = ""

    def prepare_home(self, home: Path) -> None:
        store = ApiTokenStore(home / "config" / "cli-usage-api" / "api_tokens.json")
        self.token, _ = store.create("isolated smoke")

    def request(
        self,
        method: str,
        path: str,
        body: dict | None = None,
        *,
        revision: str | None = None,
        authenticated: bool = True,
        expected: int = 200,
    ) -> dict:
        headers = {"Origin": ORIGIN}
        if authenticated:
            headers["Authorization"] = f"Bearer {self.token}"
        if revision is not None:
            headers["If-Match"] = f'"{revision}"'
        payload = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            payload = json.dumps(body).encode()
        connection = HTTPConnection(HOST, self.port, timeout=3)
        try:
            connection.request(method, path, body=payload, headers=headers)
            response = connection.getresponse()
            require(response.status == expected, f"{method} {path} returned {response.status}.")
            require(response.getheader("Access-Control-Allow-Origin") == ORIGIN, "CORS mismatch.")
            data = response.read(1024 * 1024)
            require(self.token.encode() not in data, "Token appeared in a response.")
            return json.loads(data)
        finally:
            connection.close()

    def check(self, terminal: PtySession, embedded: bool) -> None:
        deadline = time.monotonic() + 10
        while True:
            try:
                health = self.request("GET", "/healthz", authenticated=False)
                require(health == {"status": "ok"}, "Invalid health check.")
                break
            except ConnectionRefusedError:
                if time.monotonic() >= deadline or terminal.child.poll() is not None:
                    raise SmokeFailure("Installed API did not start.") from None
                terminal.drain(0.1)
        self.request("GET", ACCOUNTS, authenticated=False, expected=401)
        session = self.request("GET", "/api/v1/session")
        require(session["auth"] == "token" and session["capabilities"]["writable"], "Wrong mode.")
        require(self.request("GET", ACCOUNTS)["accounts"] == [], "Temporary home was not empty.")
        first, second = [
            self.request(
                "POST",
                ACCOUNTS,
                {
                    "provider": "codex_subscription",
                    "label": label,
                    "enabled": False,
                    "source": None,
                },
                expected=201,
            )["account"]
            for label in ("SmokeAlpha", "SmokeBeta")
        ]
        if embedded:
            terminal.expect("SmokeAlpha")
        path = f"{ACCOUNTS}/{first['id']}"
        changed = self.request(
            "PATCH", path, {"label": "RenamedAccount"}, revision=first["revision"]
        )["account"]
        if embedded:
            terminal.expect("RenamedAccount")
        conflict = self.request("DELETE", path, revision=first["revision"], expected=409)
        require(conflict == {"error": "conflict"}, "Stale edit was accepted.")
        self.request("PUT", f"{ACCOUNTS}/order", {"ids": [second["id"], first["id"]]})
        views = self.request("GET", "/api/v1/dashboard")["accounts"]
        require(
            [view["account"]["label"] for view in views] == ["SmokeBeta", "RenamedAccount"],
            "Dashboard did not publish the saved order.",
        )
        for account in (changed, second):
            self.request("DELETE", f"{ACCOUNTS}/{account['id']}", revision=account["revision"])
        require(self.request("GET", ACCOUNTS)["accounts"] == [], "Removal was not published.")


def run(embedded: bool) -> None:
    probe = Probe()
    args = (
        ["--api", "--api-host", HOST, "--api-port"]
        if embedded
        else ["api", "serve", "--host", HOST, "--port"]
    )
    command = [installed_usage(), *args, str(probe.port), "--allow-origin", ORIGIN]
    with PtySession(command, prepare_home=probe.prepare_home) as terminal:
        probe.check(terminal, embedded)
        if embedded:
            terminal.send(b"q")
        else:
            terminal.child.send_signal(signal.SIGINT)
        terminal.wait_exit()
        if embedded:
            terminal.assert_restored()
        require(probe.token.encode() not in terminal.capture, "Token appeared in terminal output.")
    print("Embedded dashboard + API passed." if embedded else "Standalone API passed.")


if __name__ == "__main__":
    run(embedded=False)
    run(embedded=True)
