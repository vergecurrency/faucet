# SPDX-License-Identifier: AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Verge
# Copyright (C) 2025-2026 Tech1k <hello@tech1k.com>
# Adapts CypherFaucet's validate, reserve, send and record payout flow.
import hashlib
import hmac
import http.client
import ipaddress
import json
import logging
import sqlite3
import threading
from urllib.parse import urlencode, urlsplit

from .config import xvg
from .errors import Fault
from .rpc import RPCError, txid_valid

LOG = logging.getLogger(__name__)
CAPTCHA_ACTION = "faucet_claim"
# These Verge Core errors are emitted before CommitTransaction. A generic wallet
# error can also be emitted after wallet insertion, so it stays ambiguous.
DEFINITELY_NOT_SENT = {
    -5: (400, "invalid_address", "The daemon cannot pay this destination."),
    -6: (503, "insufficient_funds", "The faucet has insufficient spendable funds."),
    -13: (503, "wallet_locked", "The faucet wallet is locked."),
    -18: (503, "wallet_unavailable", "The faucet wallet is unavailable."),
    -19: (503, "wallet_unavailable", "The faucet wallet is unavailable."),
}


def address_ip(value):
    value = ipaddress.ip_address(value)
    if isinstance(value, ipaddress.IPv6Address):
        if value.scope_id:
            raise ValueError("Scoped address")
        return value.ipv4_mapped or value
    return value


def client_id(config, peer, forwarded):
    try:
        address = address_ip(peer)
    except ValueError:
        raise Fault(400, "invalid_client", "The client address could not be identified.") from None
    if any(address in subnet for subnet in config.proxies):
        try:
            chain = forwarded.split(",")
            if not forwarded or len(forwarded) > 2048 or len(chain) > 32:
                raise ValueError("Missing or oversized forwarding header")
            for value in reversed(chain):
                address = address_ip(value.strip())
                if not any(address in subnet for subnet in config.proxies):
                    break
            else:
                raise ValueError("No untrusted client in forwarding header")
        except ValueError:
            raise Fault(400, "invalid_client", "The proxy did not supply a valid client address.") from None
    return hmac.new(config.ip_secret, address.packed, hashlib.sha256).hexdigest()


def siteverify(secret, token, timeout):
    connection = http.client.HTTPSConnection("challenges.cloudflare.com", timeout=timeout)
    try:
        connection.request(
            "POST",
            "/turnstile/v0/siteverify",
            urlencode(
                {
                    "secret": secret,
                    "response": token,
                }
            ),
            {"Content-Type": "application/x-www-form-urlencoded"},
        )
        with connection.getresponse() as response:
            if response.status != 200:
                raise ValueError("Turnstile response unavailable")
            data = response.read(16_385)
            return json.loads(data) if len(data) <= 16_384 else None
    except (OSError, ValueError, http.client.HTTPException, RecursionError):
        return None
    finally:
        connection.close()


class Faucet:
    def __init__(self, config, store, verge, verify=siteverify):
        self.config = config
        self.store = store
        self.verge = verge
        self.verify = verify
        self.snapshot = {
            "connection": "checking",
            "sync": "unknown",
            "height": None,
            "observed_at": None,
            "balance": None,
            "wallet": "unknown",
            "peers": None,
        }
        self.poller = None
        self.claim_slots = threading.BoundedSemaphore(max(1, config.threads // 2))

    def captcha(self, token):
        result = self.verify(self.config.captcha_secret, token, self.config.captcha_timeout)
        if not isinstance(result, dict):
            raise Fault(503, "captcha_unavailable", "Verification is temporarily unavailable.")
        if (
            result.get("success") is not True
            or result.get("action") != CAPTCHA_ACTION
            or result.get("hostname") != urlsplit(self.config.url).hostname
        ):
            raise Fault(400, "captcha_failed", "Complete a new verification and try again.")

    def poll(self):
        state = {
            "connection": "offline",
            "sync": "unknown",
            "height": None,
            "balance": None,
            "wallet": "unknown",
            "peers": None,
        }
        try:
            chain = self.verge.chain()
            state["connection"] = "online"
            state["sync"] = "synced" if self.verge.synced(chain) else "syncing"
            if type(chain.get("blocks")) is int:
                state["height"] = chain["blocks"]
            network = self.verge.network()
            state["peers"] = network["connections"]
            try:
                self.verge.wallet(self.store.now())
                state["wallet"] = "ready"
            except Fault as error:
                state["wallet"] = "locked" if error.code == "wallet_locked" else "unavailable"
            except RPCError:
                state["wallet"] = "unavailable"
            if state["wallet"] in {"ready", "locked"} and state["sync"] == "synced":
                state["balance"] = self.verge.balance()
                if network.get("networkactive") is not True or network["connections"] <= 0:
                    state["connection"] = "isolated"
        except Fault:
            state["connection"] = "wrong_network"
        except RPCError:
            if state["connection"] == "online":
                state["connection"] = "degraded"
        state["observed_at"] = self.store.now()
        self.snapshot = state

    def start_polling(self):
        def run():
            next_cleanup = 0
            while True:
                self.poll()
                if self.store.now() >= next_cleanup:
                    try:
                        self.store.cleanup()
                    except sqlite3.Error:
                        LOG.error("Database cleanup failed")
                    next_cleanup = self.store.now() + 60
                stop.wait(self.config.status_interval)
                if stop.is_set():
                    return

        stop = threading.Event()
        self.poller = threading.Thread(target=run, daemon=True, name="daemon-status")
        self.poller.start()
        return stop

    def status(self):
        status = dict(self.snapshot)
        balance = status["balance"]
        status["balance_xvg"] = xvg(balance) if balance is not None else None
        status["low_balance"] = balance is not None and balance <= self.config.low_balance
        if status["observed_at"] is not None and self.store.now() - status["observed_at"] > (
            self.config.status_interval + self.config.rpc_timeout * 5
        ):
            status.update(
                connection="checking",
                sync="unknown",
                height=None,
                peers=None,
                wallet="unknown",
                balance_xvg=None,
                low_balance=False,
            )
        del status["balance"]
        return status

    def preflight(self, address):
        chain = self.verge.chain()
        if not self.verge.synced(chain):
            raise Fault(503, "syncing", "The Verge testnet daemon is synchronizing.")
        network = self.verge.network()
        if network.get("networkactive") is not True or network["connections"] <= 0:
            raise Fault(503, "isolated", "The daemon is disconnected from the Verge testnet.")
        address_key = self.verge.destination(address)
        self.verge.wallet(self.store.now())
        if self.verge.balance() < self.config.payout:
            raise Fault(503, "insufficient_funds", "The faucet has insufficient spendable funds.")
        return address_key

    def claim(self, address, token, client):
        if not self.config.enabled:
            raise Fault(503, "paused", "Payouts are paused.")
        if not self.claim_slots.acquire(blocking=False):
            raise Fault(429, "busy", "The faucet is busy. Try again shortly.", retry_after=5)
        try:
            return self.request_claim(address, token, client)
        finally:
            self.claim_slots.release()

    def request_claim(self, address, token, client):
        stats = self.store.stats()
        if stats["paused"]:
            raise Fault(503, "paused", "Payouts are paused.")
        if stats["hold"] == "uncertain":
            raise Fault(503, "payout_review", "Payouts are on hold while a previous claim is reviewed.")
        self.captcha(token)
        try:
            address_key = self.preflight(address)
        except RPCError as error:
            if error.code in {-18, -19, -32601}:
                raise Fault(503, "wallet_unavailable", "The faucet wallet is unavailable.") from None
            raise Fault(503, "rpc_unavailable", "The Verge daemon could not complete the checks.") from None

        claim_id = self.store.reserve(address, address_key, client)
        try:
            chain = self.verge.chain()
            if not self.verge.synced(chain):
                raise Fault(503, "syncing", "The Verge testnet daemon is synchronizing.")
        except (Fault, RPCError) as error:
            fault = (
                error
                if isinstance(error, Fault)
                else Fault(503, "rpc_unavailable", "The Verge daemon became unavailable before payment.")
            )
            self.store.transition(claim_id, "pending", "failed", reason=fault.code)
            raise fault from None
        return self.pay(claim_id, address, address_key)

    def pay(self, claim_id, address, address_key):
        amount = self.config.payout
        txid = None
        try:
            result = self.verge.send(address, amount, claim_id)
        except RPCError as error:
            if error.code is not None:
                LOG.warning("Payout RPC error %d for claim %s", error.code, claim_id)
            if error.code in DEFINITELY_NOT_SENT:
                fault = Fault(*DEFINITELY_NOT_SENT[error.code])
                self.store.transition(claim_id, "pending", "failed", reason=fault.code)
                raise fault from None
        else:
            if txid_valid(result):
                txid = result
                claim = {"id": claim_id, "amount": amount, "address_key": address_key}
                try:
                    paid = self.verge.paid(txid, claim)
                except RPCError:
                    paid = False
                if paid:
                    settled = self.store.transition(claim_id, "pending", "successful", txid)
                    return {
                        "claim_id": claim_id,
                        "status": "successful",
                        "destination": address,
                        "amount_xvg": xvg(amount),
                        "txid": txid,
                        "explorer_url": f"{self.config.explorer}/tx/{txid}",
                        "next_eligible_at": settled
                        + max(self.config.address_cooldown, self.config.ip_cooldown),
                    }
        self.store.transition(claim_id, "pending", "uncertain", txid, "broadcast_unverified")
        LOG.warning("Payout requires review. Claim %s", claim_id)
        raise Fault(
            503, "payout_uncertain", "The payout needs review. Keep this claim ID.", claim_id=claim_id
        )
