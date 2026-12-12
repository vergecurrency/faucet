# SPDX-License-Identifier: AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Verge
import ipaddress
import math
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

COIN = 1_000_000
MAX_AMOUNT = 16_555_000_000 * COIN
TEST_SITE_KEY = "1x00000000000000000000AA"


def units(value):
    """Parse an XVG decimal exactly, with Verge Core's six decimal places."""
    text = str(value)
    if not re.fullmatch(r"[0-9]{1,11}(?:\.[0-9]{1,6})?", text):
        raise ValueError("Expected an XVG amount with at most six decimal places")
    whole, _, fraction = text.partition(".")
    amount = int(whole) * COIN + int(fraction.ljust(6, "0"))
    if amount > MAX_AMOUNT:
        raise ValueError("XVG amount exceeds the supported range")
    return amount


def xvg(amount):
    whole, fraction = divmod(amount, COIN)
    return f"{whole}.{fraction:06d}".rstrip("0").rstrip(".") if fraction else str(whole)


def rpc_amount(amount):
    """Encode an atomic amount for Verge Core's numeric, truncating RPC parser."""
    whole, fraction = divmod(amount, COIN)
    if not fraction:
        return whole
    number = float(xvg(amount))
    parsed = int(number * COIN)
    if parsed != amount:
        number = math.nextafter(number, math.inf if parsed < amount else -math.inf)
        if int(number * COIN) != amount:
            raise ValueError("FAUCET_PAYOUT_AMOUNT cannot be represented exactly by Verge RPC")
    return number


def env_file(path):
    """Read literal KEY=value lines for native launches. The process environment wins."""
    values = {}
    for line in Path(path).read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        key, sep, value = line.partition("=")
        if not sep or not re.fullmatch(r"[A-Z][A-Z0-9_]*", key):
            raise ValueError("Invalid environment file entry")
        if len(value) >= 2 and value[0] in "\"'" and value[-1] == value[0]:
            value = value[1:-1]
        values[key] = value
    return values


def origin(value, https=False, path_allowed=False):
    parsed = urlsplit(value)
    if (
        parsed.scheme not in ({"https"} if https else {"https", "http"})
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or (not path_allowed and parsed.path not in {"", "/"})
        or any(ord(c) <= 32 or ord(c) >= 127 or c == "\\" for c in value)
    ):
        raise ValueError("Invalid application, explorer, or source URL")
    _ = parsed.port
    return value.rstrip("/")


@dataclass(frozen=True)
class Config:
    name: str
    url: str
    mode: str
    bind: str
    port: int
    threads: int
    rpc_host: str
    rpc_port: int
    rpc_user: str = field(repr=False)
    rpc_password: str = field(repr=False)
    rpc_cookie: str = field(repr=False)
    rpc_wallet: str
    rpc_scheme: str
    rpc_timeout: int
    payout: int
    address_cooldown: int
    ip_cooldown: int
    daily_limit: int
    low_balance: int
    enabled: bool
    site_key: str
    captcha_secret: str = field(repr=False)
    captcha_timeout: int
    explorer: str
    source: str
    db_path: Path
    proxies: tuple
    ip_secret: bytes = field(repr=False)
    request_limit: int
    request_window: int
    claim_limit: int
    global_claim_limit: int
    retention_days: int
    status_interval: int
    log_level: str

    @classmethod
    def load(cls, values=None):
        values = os.environ if values is None else values

        def get(name, default=""):
            return values.get(name, default)

        def number(name, default, low, high):
            value = get(name) or str(default)
            if not re.fullmatch(r"[0-9]{1,9}", value) or not low <= int(value) <= high:
                raise ValueError(f"{name} is out of range")
            return int(value)

        mode = get("APP_ENV", "production")
        if mode not in {"production", "preview"} or get("VERGE_NETWORK", "testnet") != "testnet":
            raise ValueError("APP_ENV must be production or preview and VERGE_NETWORK must be testnet")
        enabled = get("FAUCET_ENABLED", "true" if mode == "production" else "false").lower()
        if enabled not in {"true", "false"} or (mode == "preview" and enabled == "true"):
            raise ValueError("FAUCET_ENABLED must be boolean. Preview requires false")
        site_key = get("TURNSTILE_SITE_KEY") or (TEST_SITE_KEY if mode == "preview" else "")
        captcha_secret = get("TURNSTILE_SECRET_KEY")
        if mode == "production" and any(
            not re.fullmatch(r"[A-Za-z0-9_-]{10,256}", key) or re.fullmatch(r"[123]x0{8,}[A-Za-z]+", key)
            for key in (site_key, captcha_secret)
        ):
            raise ValueError("Production requires real Turnstile site and secret keys")
        rpc_user, rpc_password, cookie = (
            get("VERGE_RPC_USER"),
            get("VERGE_RPC_PASSWORD"),
            get("VERGE_RPC_COOKIE_FILE"),
        )
        if (
            bool(rpc_user) != bool(rpc_password)
            or (cookie and rpc_user)
            or (mode == "production" and not (rpc_user or cookie))
            or ":" in rpc_user
        ):
            raise ValueError("Configure exactly one complete RPC authentication method")
        secret = get("IP_HASH_SECRET").encode()
        if len(secret) < 32:
            raise ValueError("IP_HASH_SECRET must contain at least 32 bytes")
        payout, limit = units(get("FAUCET_PAYOUT_AMOUNT", "20")), units(get("FAUCET_DAILY_LIMIT", "10000"))
        if not 0 < payout <= limit:
            raise ValueError("Daily limit must cover at least one positive payout")
        rpc_amount(payout)
        host = get("VERGE_RPC_HOST", "verged")
        try:
            ipaddress.ip_address(host)
        except ValueError:
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]{0,252}", host):
                raise ValueError("Invalid VERGE_RPC_HOST") from None
        scheme = get("VERGE_RPC_SCHEME", "http")
        if scheme not in {"http", "https"}:
            raise ValueError("Invalid VERGE_RPC_SCHEME")
        level = get("LOG_LEVEL", "info").upper()
        if level not in {"DEBUG", "INFO", "WARNING", "ERROR"}:
            raise ValueError("Invalid LOG_LEVEL")
        return cls(
            name=get("APP_NAME", "VergeQX Testnet Faucet"),
            url=origin(get("APP_URL", "https://faucet.vergecurrency.com"), mode == "production"),
            mode=mode,
            bind=get("APP_BIND", "127.0.0.1"),
            port=number("APP_PORT", 8080, 1, 65535),
            threads=number("APP_THREADS", 12, 4, 64),
            rpc_host=host,
            rpc_port=number("VERGE_RPC_PORT", 20104, 1, 65535),
            rpc_user=rpc_user,
            rpc_password=rpc_password,
            rpc_cookie=cookie,
            rpc_wallet=get("VERGE_RPC_WALLET"),
            rpc_scheme=scheme,
            rpc_timeout=number("VERGE_RPC_TIMEOUT", 30, 1, 120),
            payout=payout,
            address_cooldown=number("FAUCET_ADDRESS_COOLDOWN", 86400, 1, 31_536_000),
            ip_cooldown=number("FAUCET_IP_COOLDOWN", 86400, 1, 31_536_000),
            daily_limit=limit,
            low_balance=units(get("FAUCET_LOW_BALANCE", "1000")),
            enabled=enabled == "true",
            site_key=site_key,
            captcha_secret=captcha_secret,
            captcha_timeout=number("TURNSTILE_TIMEOUT", 5, 1, 30),
            explorer=origin(get("EXPLORER_URL", "https://testnet.vergecurrency.com"), True, True),
            source=origin(get("SOURCE_URL", "https://github.com/vergecurrency/faucet"), False, True),
            db_path=Path(get("DATABASE_PATH", "data/faucet.sqlite")),
            proxies=tuple(
                ipaddress.ip_network(p.strip(), strict=False)
                for p in get("TRUSTED_PROXIES").split(",")
                if p.strip()
            ),
            ip_secret=secret,
            request_limit=number("HTTP_RATE_LIMIT", 120, 1, 10000),
            request_window=number("HTTP_RATE_WINDOW", 60, 1, 3600),
            claim_limit=number("HTTP_CLAIM_RATE_LIMIT", 5, 1, 10000),
            global_claim_limit=number("HTTP_GLOBAL_CLAIM_RATE_LIMIT", 30, 1, 10000),
            retention_days=number("CLAIM_RETENTION_DAYS", 30, 1, 3650),
            status_interval=number("STATUS_INTERVAL", 20, 5, 300),
            log_level=level,
        )
