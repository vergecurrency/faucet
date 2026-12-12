# SPDX-License-Identifier: AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Verge
import json
import logging
import sqlite3
from html import escape
from http import HTTPStatus
from pathlib import Path
from urllib.parse import urlsplit

from .config import xvg
from .errors import Fault
from .service import client_id

LOG = logging.getLogger(__name__)
STATIC = Path(__file__).with_name("static")
MAX_BODY = 8192
CSP = (
    "default-src 'none'; script-src 'self' https://challenges.cloudflare.com; "
    "style-src 'self'; img-src 'self'; frame-src https://challenges.cloudflare.com; "
    "connect-src 'self' https://challenges.cloudflare.com; base-uri 'none'; "
    "form-action 'self'; frame-ancestors 'none'; object-src 'none'"
)
ASSETS = {
    "/assets/style.css": ("style.css", "text/css; charset=utf-8"),
    "/assets/faucet.js": ("faucet.js", "text/javascript; charset=utf-8"),
    "/assets/verge.svg": ("verge.svg", "image/svg+xml"),
}


class Website:
    def __init__(self, faucet):
        self.faucet = faucet
        config = faucet.config
        self.home = (
            (STATIC / "index.html")
            .read_text(encoding="utf-8")
            .replace("{{SOURCE_URL}}", escape(config.source, quote=True))
            .replace("{{APP_NAME}}", escape(config.name, quote=True))
            .encode()
        )
        self.assets = {
            route: (mime, (STATIC / filename).read_bytes()) for route, (filename, mime) in ASSETS.items()
        }
        for route, filename in (("/license", "LICENSE"), ("/notices", "NOTICE")):
            self.assets[route] = ("text/plain; charset=utf-8", (STATIC.parent.parent / filename).read_bytes())
        url = urlsplit(config.url)
        # Browsers omit a port equal to the protocol default from Origin.
        port = url.port
        host = url.hostname
        if ":" in host:
            host = f"[{host}]"
        self.origin = f"{url.scheme}://{host}"
        if port and port != (443 if url.scheme == "https" else 80):
            self.origin += f":{port}"

    def __call__(self, env, respond):
        try:
            status, mime, body, headers = self.route(env)
        except Fault as error:
            status, mime, body, headers = self.json(
                {
                    "ok": False,
                    "error": {"code": error.code, "message": str(error), **error.details},
                },
                error.status,
            )
            if "retry_after" in error.details:
                headers.append(("Retry-After", str(error.details["retry_after"])))
        except sqlite3.Error as error:
            LOG.error("Database request failed (%s)", type(error).__name__)
            status, mime, body, headers = self.json(
                {
                    "ok": False,
                    "error": {
                        "code": "storage_unavailable",
                        "message": "Storage is temporarily unavailable.",
                    },
                },
                503,
            )
        except Exception as error:
            LOG.error("Request failed (%s)", type(error).__name__)
            status, mime, body, headers = self.json(
                {
                    "ok": False,
                    "error": {"code": "internal", "message": "The request could not be completed."},
                },
                500,
            )
        headers.extend(
            [
                ("Content-Type", mime),
                ("Content-Length", str(len(body))),
                ("Content-Security-Policy", CSP),
                ("Referrer-Policy", "no-referrer"),
                ("X-Content-Type-Options", "nosniff"),
                ("X-Frame-Options", "DENY"),
                ("Permissions-Policy", "camera=(), microphone=(), geolocation=(), payment=()"),
            ]
        )
        if self.faucet.config.mode == "production":
            headers.append(("Strict-Transport-Security", "max-age=31536000"))
        respond(f"{status} {HTTPStatus(status).phrase}", headers)
        return [b"" if env["REQUEST_METHOD"] == "HEAD" else body]

    @staticmethod
    def json(data, status=200):
        return (
            status,
            "application/json; charset=utf-8",
            json.dumps(data).encode(),
            [("Cache-Control", "no-store")],
        )

    def route(self, env):
        path, method = env["PATH_INFO"], env["REQUEST_METHOD"]
        if path == "/" or path in self.assets:
            if method not in {"GET", "HEAD"}:
                return self.method("GET, HEAD")
            mime, body = self.assets.get(path, ("text/html; charset=utf-8", self.home))
            cache = "no-cache" if path == "/" else "public, max-age=300"
            return 200, mime, body, [("Cache-Control", cache)]
        reads = {"/api/health", "/api/config", "/api/status", "/api/stats"}
        if path not in reads | {"/api/claim"}:
            raise Fault(404, "not_found", "This page or API endpoint does not exist.")
        claim = path == "/api/claim"
        if method not in ({"POST"} if claim else {"GET", "HEAD"}):
            return self.method("POST" if claim else "GET, HEAD")
        faucet = self.faucet
        if path == "/api/health":
            faucet.store.check()
            return self.json({"ok": True, "data": {"state": "alive"}})
        client = client_id(faucet.config, env.get("REMOTE_ADDR", ""), env.get("HTTP_X_FORWARDED_FOR", ""))
        faucet.store.rate_limit(client, claim)
        settings = faucet.config
        if claim:
            address, token = self.claim_input(env)
            return self.json({"ok": True, "data": faucet.claim(address, token, client)}, 201)
        if path == "/api/config":
            data = {
                "currency": "XVG",
                "currency_name": "Verge",
                "network": "testnet",
                "timezone": "UTC",
                "payout_xvg": xvg(settings.payout),
                "address_cooldown": settings.address_cooldown,
                "ip_cooldown": settings.ip_cooldown,
                "daily_limit_xvg": xvg(settings.daily_limit),
                "explorer_url": settings.explorer,
                "turnstile_site_key": settings.site_key,
                "preview": settings.mode == "preview",
                "payouts_enabled": settings.enabled,
            }
        elif path == "/api/status":
            data = faucet.status()
        else:
            ledger = faucet.store.stats()
            data = {
                "total_distributed_xvg": xvg(ledger["distributed"]),
                "successful_claims": ledger["successful"],
                "distributed_today_xvg": xvg(ledger["distributed_today"]),
                "remaining_today_xvg": xvg(ledger["remaining"]),
                "daily_reset_at": ledger["resets_at"],
                "payout_state": "paused"
                if ledger["paused"] or not settings.enabled
                else ledger["hold"] or "open",
            }
        return self.json({"ok": True, "data": data})

    def method(self, allow):
        status, mime, body, headers = self.json(
            {
                "ok": False,
                "error": {"code": "method_not_allowed", "message": "This method is unavailable."},
            },
            405,
        )
        return status, mime, body, [*headers, ("Allow", allow)]

    def claim_input(self, env):
        origin = env.get("HTTP_ORIGIN")
        if (origin is not None and origin != self.origin) or env.get("HTTP_SEC_FETCH_SITE") == "cross-site":
            raise Fault(403, "origin_rejected", "This request origin is unavailable.")
        if env.get("CONTENT_TYPE", "").split(";", 1)[0].strip().lower() != "application/json":
            raise Fault(415, "json_required", "Send an application/json request.")
        try:
            length = int(env.get("CONTENT_LENGTH") or 0)
        except ValueError:
            length = 0
        if length > MAX_BODY:
            raise Fault(413, "body_too_large", "The request body is too large.")
        if length <= 0:
            raise Fault(400, "invalid_request", "A JSON claim body is required.")
        try:
            data = json.loads(env["wsgi.input"].read(length).decode("utf-8"))
        except (ValueError, RecursionError):
            raise Fault(400, "invalid_request", "A valid JSON claim body is required.") from None
        if not isinstance(data, dict) or set(data) != {"address", "turnstile_token"}:
            raise Fault(400, "invalid_request", "Supply an address and verification token.")
        address, token = data["address"], data["turnstile_token"]
        if (
            not isinstance(address, str)
            or not 1 <= len(address) <= 4096
            or not all(33 <= ord(char) <= 126 for char in address)
        ):
            raise Fault(400, "invalid_address", "Enter a Verge testnet address without spaces.")
        if (
            not isinstance(token, str)
            or not 1 <= len(token) <= 2048
            or not all(33 <= ord(char) <= 126 for char in token)
        ):
            raise Fault(400, "captcha_required", "Complete the verification before requesting XVG.")
        return address, token
