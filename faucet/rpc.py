# SPDX-License-Identifier: AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Verge
# Copyright (C) 2025-2026 Tech1k <hello@tech1k.com>
# Adapts CypherFaucet's authenticated Core JSON-RPC and selected-wallet transport.
import base64
import hashlib
import http.client
import json
import re
from decimal import Decimal
from pathlib import Path
from time import monotonic
from urllib.parse import quote
from uuid import uuid4

from .config import rpc_amount, units
from .errors import Fault

TXID_PATTERN = re.compile(r"[0-9a-f]{64}")
TESTNET_GENESIS = "000005e0bb94e3a30a565d1a14ad95a189d47ca45c5bbbe48ee7a32eab8cb980"


class RPCError(Exception):
    """A sanitized Verge Core error. Transport or protocol errors have no RPC code."""

    def __init__(self, code=None):
        super().__init__("Verge RPC request failed")
        self.code = code


def txid_valid(value):
    return isinstance(value, str) and TXID_PATTERN.fullmatch(value) is not None


class Verge:
    def __init__(self, config):
        self.config = config

    def call(self, method, params=(), *, wallet=False):
        config = self.config
        rpc_id = uuid4().hex
        path = "/wallet/" + quote(config.rpc_wallet, safe="") if wallet and config.rpc_wallet else "/"
        connection_type = (
            http.client.HTTPSConnection if config.rpc_scheme == "https" else http.client.HTTPConnection
        )
        connection = connection_type(config.rpc_host, config.rpc_port, timeout=config.rpc_timeout)
        try:
            credentials = f"{config.rpc_user}:{config.rpc_password}"
            if config.rpc_cookie:
                credentials = Path(config.rpc_cookie).read_text(encoding="utf-8").strip()
                if ":" not in credentials:
                    raise RPCError()
            auth = base64.b64encode(credentials.encode()).decode("ascii")
            request = json.dumps({"jsonrpc": "1.0", "id": rpc_id, "method": method, "params": params})
            deadline = monotonic() + config.rpc_timeout
            connection.request(
                "POST",
                path,
                request,
                {
                    "Content-Type": "application/json",
                    "Authorization": f"Basic {auth}",
                },
            )
            with connection.getresponse() as response:
                if response.status not in (200, 400, 404, 500):
                    raise RPCError()
                data = bytearray()
                while True:
                    if monotonic() >= deadline:
                        raise RPCError()
                    chunk = response.read1(65_536)
                    if not chunk:
                        break
                    data.extend(chunk)
                    if len(data) > 4 * 1024 * 1024:
                        raise RPCError()
                reply = json.loads(data, parse_float=Decimal)
                if not isinstance(reply, dict) or reply.get("id") != rpc_id:
                    raise RPCError()
                error = reply.get("error")
                if isinstance(error, dict) and type(error.get("code")) is int:
                    raise RPCError(error["code"])
                if response.status != 200 or error is not None or "result" not in reply:
                    raise RPCError()
                return reply["result"]
        except (OSError, http.client.HTTPException, ValueError, RecursionError):
            raise RPCError() from None
        finally:
            connection.close()

    def chain(self):
        result = self.call("getblockchaininfo")
        if (
            not isinstance(result, dict)
            or result.get("chain") != "test"
            or self.call("getblockhash", [0]) != TESTNET_GENESIS
        ):
            raise Fault(503, "wrong_network", "The daemon's Verge testnet network could not be verified.")
        return result

    @staticmethod
    def synced(chain):
        return (
            chain.get("initialblockdownload") is False
            and type(chain.get("blocks")) is int
            and type(chain.get("headers")) is int
            and chain["blocks"] > 0
            and chain["blocks"] >= chain["headers"] > 0
        )

    def network(self):
        data = self.call("getnetworkinfo")
        if not isinstance(data, dict) or type(data.get("connections")) is not int:
            raise RPCError()
        return data

    def balance(self):
        try:
            return units(self.call("getbalance", [None, 0, False], wallet=True))
        except ValueError:
            raise RPCError() from None

    def wallet(self, now):
        data = self.call("getwalletinfo", wallet=True)
        if not isinstance(data, dict) or not isinstance(data.get("walletname"), str):
            raise RPCError()
        unlock = data.get("unlocked_until")
        if "unlocked_until" in data and (type(unlock) is not int or unlock <= now):
            raise Fault(503, "wallet_locked", "The faucet wallet is locked.")
        if data.get("private_keys_enabled") is False:
            raise Fault(503, "wallet_unavailable", "The faucet wallet cannot spend funds.")

    def destination(self, address):
        result = self.call("validateaddress", [address])
        if not isinstance(result, dict) or type(result.get("isvalid")) is not bool:
            raise RPCError()
        script = result.get("scriptPubKey")
        if not result["isvalid"] or result.get("isstealth") is True or script == "":
            raise Fault(400, "invalid_address", "Enter a valid legacy or post-quantum Verge testnet address.")
        if not isinstance(script, str) or not re.fullmatch(r"(?:[0-9a-fA-F]{2})+", script):
            raise RPCError()
        return hashlib.sha256(bytes.fromhex(script)).hexdigest()

    @staticmethod
    def marker(claim_id):
        return f"verge-faucet:{claim_id}"

    def send(self, address, amount, claim_id):
        return self.call(
            "sendtoaddress",
            [address, rpc_amount(amount), self.marker(claim_id), "", False, False],
            wallet=True,
        )

    def transaction(self, txid):
        return self.call("gettransaction", [txid, False], wallet=True)

    def paid(self, txid, claim):
        data = self.transaction(txid)
        if (
            not isinstance(data, dict)
            or data.get("txid") != txid
            or data.get("comment") != self.marker(claim["id"])
        ):
            return False
        confirmations = data.get("confirmations")
        details = data.get("details")
        if type(confirmations) is not int or confirmations < 0 or not isinstance(details, list):
            return False
        for item in details:
            if (
                not isinstance(item, dict)
                or item.get("category") != "send"
                or item.get("abandoned") is not False
                or not isinstance(item.get("address"), str)
            ):
                continue
            try:
                amount = units(str(item.get("amount")).removeprefix("-"))
                if not str(item.get("amount")).startswith("-") or amount != claim["amount"]:
                    continue
                if self.destination(item["address"]) != claim["address_key"]:
                    continue
            except (Fault, ValueError):
                continue
            if confirmations > 0:
                return True
            mempool = self.call("getmempoolentry", [txid])
            return isinstance(mempool, dict) and bool(mempool)
        return False

    def find(self, claim_id, pages):
        seen = set()
        for page in range(pages):
            rows = self.call("listtransactions", ["*", 100, 100 * page, False], wallet=True)
            if not isinstance(rows, list):
                raise RPCError()
            for row in rows:
                if isinstance(row, dict) and row.get("comment") == self.marker(claim_id):
                    txid = row.get("txid")
                    if txid_valid(txid) and txid not in seen:
                        seen.add(txid)
            if len(rows) < 100:
                break
        return sorted(seen)
