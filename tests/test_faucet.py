# SPDX-FileCopyrightText: 2026 Verge
# SPDX-License-Identifier: AGPL-3.0-or-later

import io
import json
import os
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from unittest.mock import MagicMock, patch
from wsgiref.util import setup_testing_defaults

from faucet.__main__ import build_parser, reconcile
from faucet.config import COIN, Config, env_file, units, xvg
from faucet.errors import Fault
from faucet.rpc import TESTNET_GENESIS, RPCError, Verge
from faucet.service import Faucet, client_id
from faucet.store import DAY, Store
from faucet.web import Website

LEGACY = "oUPDVsCSHgSeje53qTHkua42XttA1CCmBZ"
PQ = "vergeqxtest1pnnfkmresnwfgnfys6kfskglkfy0gt6jppj28rmn0y2jfugqjpusxnr5cu"
VALUES = {
    "IP_HASH_SECRET": "testing-" * 5,
    "VERGE_RPC_USER": "user",
    "VERGE_RPC_PASSWORD": "password",
    "TURNSTILE_SITE_KEY": "official-test-fixture-site-key",
    "TURNSTILE_SECRET_KEY": "official-test-fixture-secret-key",
}


class Node(Verge):
    def __init__(self, config):
        super().__init__(config)
        self.chain_id = "test"
        self.genesis = TESTNET_GENESIS
        self.height = 26976
        self.headers = self.height
        self.ibd = False
        self.available = True
        self.locked = False
        self.online = True
        self.funds = "25000.123456"
        self.send_error = None
        self.hold = None
        self.confirmations = 0
        self.in_mempool = True
        self.sent = []
        self.scripts = {LEGACY: "76a914" + "a7" * 20 + "88ac", PQ: "5220" + "b2" * 32}
        self.transactions = {}

    def call(self, method, params=(), *, wallet=False):
        if not self.available:
            raise RPCError()
        match method:
            case "getblockchaininfo":
                return {
                    "chain": self.chain_id,
                    "blocks": self.height,
                    "headers": self.headers,
                    "initialblockdownload": self.ibd,
                }
            case "getblockhash":
                assert params == [0]
                return self.genesis
            case "getnetworkinfo":
                return {"networkactive": self.online, "connections": 5 if self.online else 0}
            case "validateaddress":
                address = params[0]
                lookup = address.lower() if address.lower().startswith("vergeqx") else address
                return {
                    "isvalid": lookup in self.scripts,
                    "address": address,
                    "scriptPubKey": self.scripts.get(lookup),
                }
            case "getwalletinfo":
                assert wallet
                return {"walletname": "faucet", **({"unlocked_until": 0} if self.locked else {})}
            case "getbalance":
                assert wallet and params == [None, 0, False]
                return Decimal(self.funds)
            case "sendtoaddress":
                assert wallet and params[3:] == ["", False, False]
                if type(params[1]) not in (int, float):
                    raise RPCError(-1)
                self.sent.append(params)
                if self.hold:
                    entered, resume = self.hold
                    entered.set()
                    assert resume.wait(3)
                if self.send_error and self.send_error.code is not None:
                    raise self.send_error
                txid = f"{len(self.sent):064x}"
                address, amount, comment = params[:3]
                self.transactions[txid] = {
                    "txid": txid,
                    "comment": comment,
                    "confirmations": self.confirmations,
                    "details": [
                        {
                            "category": "send",
                            "address": address,
                            "amount": Decimal("-" + xvg(int(amount * COIN))),
                            "abandoned": False,
                        }
                    ],
                }
                if self.send_error:
                    raise self.send_error
                return txid
            case "gettransaction":
                assert wallet and params[1] is False
                if params[0] not in self.transactions:
                    raise RPCError(-5)
                return self.transactions[params[0]]
            case "getmempoolentry":
                if not self.in_mempool:
                    raise RPCError(-5)
                return {"vsize": 120}
            case "listtransactions":
                assert wallet and params == ["*", 100, 0, False]
                return list(self.transactions.values())
        raise AssertionError(f"Unexpected RPC method {method}")


class FaucetTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.clock = 20_000 * DAY + 200
        self.config = Config.load({**VALUES, "DATABASE_PATH": str(Path(directory.name) / "faucet.sqlite")})
        self.store = Store(self.config, lambda: self.clock)
        self.verge = Node(self.config)
        self.captcha_calls = []
        self.captcha_reply = {
            "success": True,
            "hostname": "faucet.vergecurrency.com",
            "action": "faucet_claim",
        }
        self.faucet = Faucet(self.config, self.store, self.verge, self.verify)
        self.website = Website(self.faucet)

    def verify(self, secret, token, timeout):
        self.assertEqual(secret, VALUES["TURNSTILE_SECRET_KEY"])
        self.captcha_calls.append((token, timeout))
        return self.captcha_reply

    def claim(self, address=LEGACY, client="client-a"):
        return self.faucet.claim(address, "token", client)

    def fault(self, code, address=LEGACY, client="client-a"):
        with self.assertRaises(Fault) as ctx:
            self.claim(address, client)
        self.assertEqual(ctx.exception.code, code)
        return ctx.exception

    def api(self, path, method="GET", body=None, **options):
        env = {}
        setup_testing_defaults(env)
        encoded = json.dumps(body).encode() if body is not None else b""
        env.update(
            {
                "PATH_INFO": path,
                "REQUEST_METHOD": method,
                "REMOTE_ADDR": "192.0.2.5",
                "CONTENT_TYPE": "application/json",
                "CONTENT_LENGTH": str(len(encoded)),
                "wsgi.input": io.BytesIO(encoded),
                **options,
            }
        )
        result = {}

        def start(status, headers):
            result.update(status=int(status.split()[0]), headers=dict(headers))

        data = b"".join(self.website(env, start))
        result["body"] = json.loads(data) if data else None
        return result

    def test_legacy_and_post_quantum(self):
        for address, client in ((LEGACY, "client-a"), (PQ, "client-b")):
            with self.subTest(address=address):
                claim = self.claim(address, client)
                self.assertEqual(claim["destination"], address)
                self.assertEqual(claim["amount_xvg"], "20")
                self.assertEqual(
                    claim["explorer_url"], f"https://testnet.vergecurrency.com/tx/{claim['txid']}"
                )
                self.assertEqual(claim["next_eligible_at"], self.clock + DAY)
        self.assertEqual(self.store.stats()["distributed"], 2 * self.config.payout)

    def test_invalid_address(self):
        self.fault("invalid_address", "invalid")
        self.assertEqual(self.verge.sent, [])

    def test_mainnet_and_unknown_genesis_rejected(self):
        self.verge.chain_id = "main"
        self.fault("wrong_network")
        self.verge.chain_id, self.verge.genesis = "test", "0" * 64
        self.fault("wrong_network")
        self.assertEqual(self.verge.sent, [])

    def test_unavailable_and_unsynchronized_daemon(self):
        self.verge.available = False
        self.fault("rpc_unavailable")
        self.verge.available, self.verge.ibd = True, True
        self.fault("syncing")
        self.verge.ibd = False
        self.verge.headers += 1
        self.fault("syncing")
        self.verge.headers = self.verge.height
        self.verge.online = False
        self.fault("isolated")

    def test_funds_locked_and_wallet_unavailable(self):
        self.verge.funds = "19.999999"
        self.fault("insufficient_funds")
        self.verge.locked = True
        self.fault("wallet_locked")
        with patch.object(self.verge, "wallet", side_effect=RPCError(-18)):
            self.fault("wallet_unavailable")

    def test_address_and_ip_cooldown(self):
        self.claim(PQ.upper())
        self.assertEqual(self.fault("cooldown", PQ, "client-b").details["retry_after"], DAY)
        self.fault("cooldown", LEGACY)
        self.clock += DAY
        self.assertEqual(self.claim(LEGACY)["status"], "successful")

    def test_captcha_verification(self):
        for reply, expected in (
            (None, "captcha_unavailable"),
            ({"success": False}, "captcha_failed"),
            ({**self.captcha_reply, "hostname": "foreign.test"}, "captcha_failed"),
            ({**self.captcha_reply, "action": "unrelated"}, "captcha_failed"),
        ):
            with self.subTest(reply=reply):
                self.captcha_reply = reply
                self.fault(expected)
                if reply is None:
                    self.captcha_reply = {
                        "success": True,
                        "hostname": "faucet.vergecurrency.com",
                        "action": "faucet_claim",
                    }
        self.assertEqual(len(self.captcha_calls), 4)
        self.assertEqual(self.verge.sent, [])

    def test_daily_limit_and_day_rollover(self):
        self.store.config = replace(self.config, daily_limit=self.config.payout)
        self.claim()
        self.fault("daily_limit", PQ, "client-b")
        self.assertEqual(self.store.stats()["remaining"], 0)
        self.clock += DAY
        self.claim(PQ, "client-b")
        self.assertEqual(self.store.stats()["distributed_today"], self.config.payout)

    def test_payout_crossing_midnight_charges_both_days(self):
        self.store.config = replace(self.config, daily_limit=self.config.payout)
        self.clock = DAY * 20_000 - 1
        send = self.verge.send

        def delayed(*args):
            self.clock += 2
            return send(*args)

        with patch.object(self.verge, "send", side_effect=delayed):
            self.claim()
        self.assertEqual(self.store.stats()["remaining"], 0)
        self.fault("daily_limit", PQ, "client-b")

    def test_concurrent_requests_share_one_durable_reservation(self):
        entered, resume = threading.Event(), threading.Event()
        self.verge.hold = entered, resume
        other_process = Faucet(self.config, Store(self.config, lambda: self.clock), self.verge, self.verify)
        with ThreadPoolExecutor(max_workers=4) as pool:
            work = pool.submit(self.claim)
            try:
                self.assertTrue(entered.wait(2))
                contenders = [
                    pool.submit(other_process.claim, PQ, "token", f"other-{idx}") for idx in range(3)
                ]
                for contender in contenders:
                    with self.assertRaises(Fault):
                        contender.result(timeout=2)
                self.assertEqual(len(self.verge.sent), 1)
            finally:
                resume.set()
            self.assertEqual(work.result(timeout=2)["status"], "successful")
        self.fault("cooldown")

    def test_timeout_holds_and_reconciliation_never_sends(self):
        self.verge.send_error = RPCError()
        error = self.fault("payout_uncertain")
        claim_id = error.details["claim_id"]
        self.fault("payout_review", PQ, "another")
        self.assertEqual(self.store.inspect(claim_id)["status"], "uncertain")
        with patch("sys.stdout", new=io.StringIO()):
            reconcile(build_parser().parse_args(["reconcile", claim_id]), self.store, self.verge)
        self.assertEqual(self.store.inspect(claim_id)["status"], "successful")
        self.assertEqual(len(self.verge.sent), 1)
        self.fault("cooldown")

    def test_txid_without_mempool_acceptance_is_uncertain(self):
        self.verge.in_mempool = False
        error = self.fault("payout_uncertain")
        row = self.store.inspect(error.details["claim_id"])
        self.assertTrue(row["txid"])
        self.assertEqual(self.store.stats()["successful"], 0)

    def test_duplicate_txid_cannot_be_recorded_twice(self):
        first = self.claim()
        claim_id = self.store.reserve(PQ, self.verge.destination(PQ), "client-b")
        with self.assertRaisesRegex(Exception, "UNIQUE constraint"):
            self.store.transition(claim_id, "pending", "successful", first["txid"])
        self.assertEqual(self.store.stats()["successful"], 1)
        self.assertEqual(self.store.inspect(claim_id)["status"], "pending")

    def test_commit_uses_exact_amount_and_pauses_when_requested(self):
        self.faucet.config = replace(self.config, payout=units("0.000249"))
        self.store.config = self.faucet.config
        self.assertEqual(self.claim()["amount_xvg"], "0.000249")
        self.assertEqual(int(self.verge.sent[0][1] * COIN), 249)
        self.assertEqual(self.store.stats()["distributed"], 249)
        self.store.pause(True)
        self.fault("paused", PQ, "client-b")

    def test_definite_rejection_releases_reservation(self):
        self.verge.send_error = RPCError(-13)
        self.fault("wallet_locked")
        self.assertEqual(self.store.inspect()[0]["status"], "failed")
        self.verge.send_error = None
        self.assertEqual(self.claim()["status"], "successful")

    def test_pending_survives_restart_backup_and_cleanup_preserve_accounting(self):
        self.claim()
        pending = self.store.reserve(PQ, self.verge.destination(PQ), "other")
        restarted = Store(self.config, lambda: self.clock)
        self.assertEqual(restarted.stats()["hold"], "pending")
        self.assertTrue(restarted.integrity())
        with self.assertRaises(Fault):
            restarted.reserve(PQ, self.verge.destination(PQ), "other")
        self.clock += DAY * 35
        restarted.cleanup()
        self.assertEqual(restarted.inspect(pending)["destination"], PQ)
        backup = self.config.db_path.with_name("backup.sqlite")
        restarted.backup(backup)
        copied = Store(replace(self.config, db_path=backup))
        self.assertTrue(copied.integrity())
        self.assertEqual(copied.stats()["distributed"], self.config.payout)

    def test_proxy_trust_and_ipv4_mapped_normalization(self):
        self.assertEqual(
            client_id(self.config, "192.0.2.1", "198.51.100.1"),
            client_id(self.config, "::ffff:192.0.2.1", "spoofed"),
        )
        trusted = Config.load({**VALUES, "TRUSTED_PROXIES": "172.18.0.1/32,10.0.0.10/32"})
        self.assertEqual(
            client_id(trusted, "172.18.0.1", "spoofed, 192.0.2.1, 10.0.0.10"),
            client_id(self.config, "192.0.2.1", ""),
        )
        with self.assertRaises(Fault):
            client_id(trusted, "172.18.0.1", "")

    def test_api_success_status_headers_and_security(self):
        self.faucet.poll()
        for path in ("/api/health", "/api/status", "/api/stats", "/api/config"):
            result = self.api(path)
            self.assertEqual(result["status"], 200)
            self.assertTrue(result["body"]["ok"])
            self.assertIn("Content-Security-Policy", result["headers"])
            self.assertNotIn(VALUES["VERGE_RPC_PASSWORD"], json.dumps(result["body"]))
            self.assertNotIn(VALUES["TURNSTILE_SECRET_KEY"], json.dumps(result["body"]))
        good = {"address": PQ, "turnstile_token": "present"}
        other = self.api("/api/claim", "POST", good, HTTP_ORIGIN="https://untrusted.example")
        self.assertEqual(other["status"], 403)
        huge = self.api("/api/claim", "POST", good, CONTENT_LENGTH="9000")
        self.assertEqual(huge["status"], 413)
        bad_type = self.api("/api/claim", "POST", good, CONTENT_TYPE="application/x-www-form-urlencoded")
        self.assertEqual(bad_type["status"], 415)
        success = self.api("/api/claim", "POST", good, HTTP_ORIGIN=self.config.url)
        self.assertEqual(success["status"], 201)
        self.assertTrue(success["body"]["ok"])
        self.assertEqual(self.api("/api/claim")["headers"]["Allow"], "POST")
        repeated = self.api("/api/claim", "POST", good, HTTP_CF_CONNECTING_IP="198.51.100.10")
        self.assertEqual(repeated["body"]["error"]["code"], "cooldown")
        self.assertGreater(int(repeated["headers"]["Retry-After"]), 0)

    def test_http_rate_limit_and_expired_bucket(self):
        self.store.config = replace(self.config, request_limit=1)
        self.assertEqual(self.api("/api/config")["status"], 200)
        self.assertEqual(self.api("/api/status")["status"], 429)
        self.clock += self.config.request_window
        self.store.cleanup()
        self.assertEqual(self.api("/api/status")["status"], 200)


class ConfigTests(unittest.TestCase):
    def test_exact_decimal(self):
        self.assertEqual(units("0.000001"), 1)
        self.assertEqual(xvg(units("110000000.123456")), "110000000.123456")
        for value in ("0.0000001", "NaN", "1e-6", "-1", "1_000", "16555000001"):
            with self.assertRaises(ValueError):
                units(value)

    def test_fail_closed_configuration(self):
        with self.assertRaises(ValueError):
            Config.load({})
        with self.assertRaises(ValueError):
            Config.load({**VALUES, "VERGE_NETWORK": "mainnet"})
        with self.assertRaises(ValueError):
            Config.load({**VALUES, "TURNSTILE_SITE_KEY": "1x00000000000000000000AA"})
        with self.assertRaises(ValueError):
            Config.load({**VALUES, "APP_ENV": "preview", "FAUCET_ENABLED": "true"})
        self.assertFalse(Config.load({**VALUES, "APP_ENV": "preview"}).enabled)

    def test_rpc_headers_wallet_encoding_and_decimal_parsing(self):
        config = replace(Config.load(VALUES), rpc_wallet="faucet / test")
        rpc = Verge(config)
        transport = MagicMock()
        outlet = transport.getresponse.return_value.__enter__.return_value
        outlet.status = 200

        def response(*_):
            request = json.loads(transport.request.call_args.args[2])
            return f'{{"id":"{request["id"]}","error":null,"result":10.000001}}'.encode()

        outlet.read1.side_effect = [None, b""]

        def getresponse():
            outlet.read1.side_effect = [response(), b""]
            return transport.getresponse.return_value

        transport.getresponse.side_effect = getresponse
        with patch("faucet.rpc.http.client.HTTPConnection", return_value=transport):
            self.assertEqual(rpc.balance(), 10_000_001)
        request = transport.request.call_args.args
        self.assertEqual(request[0:2], ("POST", "/wallet/faucet%20%2F%20test"))
        self.assertTrue(request[3]["Authorization"].startswith("Basic "))
        self.assertEqual(json.loads(request[2])["params"], [None, 0, False])


@unittest.skipUnless(os.getenv("VERGE_INTEGRATION_ENV_FILE"), "optional read-only Verge testnet RPC")
class LiveVergeTests(unittest.TestCase):
    def test_testnet_wallet_and_both_public_address_fixtures(self):
        config = Config.load(env_file(os.environ["VERGE_INTEGRATION_ENV_FILE"]))
        rpc = Verge(config)
        self.assertEqual(rpc.chain()["chain"], "test")
        self.assertIsInstance(rpc.network()["connections"], int)
        self.assertGreaterEqual(rpc.balance(), 0)
        self.assertNotEqual(rpc.destination(LEGACY), rpc.destination(PQ))
        with self.assertRaises(Fault):
            rpc.destination("not-a-verge-address")
        # listunspent shares sendtoaddress's amount parser and cannot make a payment.
        options = {"minimumAmount": 100, "maximumCount": 1}
        self.assertIsInstance(rpc.call("listunspent", [0, 9999999, [], True, options], wallet=True), list)
