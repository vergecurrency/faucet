# SPDX-License-Identifier: AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Verge
import argparse
import json
import logging
import os
import sqlite3
from pathlib import Path

from .config import Config, env_file, xvg
from .errors import Fault
from .rpc import RPCError, Verge, txid_valid
from .service import Faucet
from .store import Store

LOG = logging.getLogger("faucet")


def show(data):
    print(json.dumps(data, indent=2))


def reconcile(args, store, verge):
    claim = store.inspect(args.id)
    if claim["status"] != "uncertain":
        raise ValueError(
            "Only an uncertain claim can be reconciled. Use recover-pending after stopping the service."
        )
    verge.chain()
    if args.txid and not txid_valid(args.txid):
        raise ValueError("Expected a lowercase hexadecimal transaction ID")
    if args.txid and claim["txid"] and args.txid != claim["txid"]:
        raise ValueError("The supplied transaction ID differs from the ID recorded at dispatch")
    found = {value for value in (claim["txid"], args.txid) if value}
    found.update(verge.find(args.id, args.pages))
    if len(found) > 1:
        raise ValueError("Multiple wallet transactions match. Investigate before changing the ledger.")
    txid = next(iter(found), None)
    if txid and verge.paid(txid, claim):
        if args.failed:
            raise ValueError("A matching payout is confirmed or in the local mempool")
        store.transition(args.id, "uncertain", "successful", txid, "verified_by_operator")
        show({"status": "successful", "txid": txid})
    elif args.failed:
        if not args.confirm_no_payment or not 8 <= len(args.failed.strip()) <= 300:
            raise ValueError(
                "Provide an evidence note and confirm that no payment occurred or can be broadcast"
            )
        if txid:
            data = verge.transaction(txid)
            outgoing = [d for d in data["details"] if d.get("category") == "send"]
            if (
                data.get("comment") != verge.marker(args.id)
                or data.get("confirmations") != 0
                or not outgoing
                or any(d.get("abandoned") is not True for d in outgoing)
            ):
                raise ValueError("A matching wallet transaction still requires investigation")
        store.transition(args.id, "uncertain", "failed", txid, args.failed.strip())
        show({"status": "failed"})
    else:
        show(
            {
                "status": "uncertain",
                "candidate_txid": txid,
                "message": "Review the wallet and chain evidence.",
            }
        )


def serve(config, faucet):
    from waitress import serve as wsgi_serve

    from .web import MAX_BODY, Website

    site = Website(faucet)
    stop = faucet.start_polling()
    try:
        wsgi_serve(
            site,
            host=config.bind,
            port=config.port,
            threads=config.threads,
            max_request_body_size=MAX_BODY,
            max_request_header_size=16384,
            connection_limit=100,
            channel_timeout=30,
            cleanup_interval=10,
            expose_tracebacks=False,
            ident="VergeQX Faucet",
            # The app validates the raw XFF chain against the actual peer.
            clear_untrusted_proxy_headers=False,
        )
    finally:
        stop.set()


def build_parser():
    parser = argparse.ArgumentParser(prog="python -m faucet")
    parser.add_argument("--env-file", type=Path, help="Native launch dotenv file")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in (
        "serve",
        "stats",
        "balance",
        "allowance",
        "pause",
        "resume",
        "integrity",
        "rpc-test",
        "cleanup",
    ):
        commands.add_parser(name)
    commands.add_parser("inspect").add_argument("id", nargs="?")
    commands.add_parser("backup").add_argument("path")
    recovery = commands.add_parser("recover-pending")
    recovery.add_argument("id")
    recovery.add_argument("--confirm-stopped", action="store_true")
    review = commands.add_parser("reconcile")
    review.add_argument("id")
    review.add_argument("--txid")
    review.add_argument("--pages", type=int, choices=range(1, 101), default=5, metavar="1–100")
    review.add_argument("--failed", metavar="EVIDENCE")
    review.add_argument("--confirm-no-payment", action="store_true")
    return parser


def run(args, config):
    store = Store(config)
    verge = Verge(config)
    faucet = Faucet(config, store, verge)
    match args.command:
        case "serve":
            serve(config, faucet)
        case "stats":
            ledger = store.stats()
            for key in ("distributed", "distributed_today", "remaining"):
                ledger[f"{key}_xvg"] = xvg(ledger.pop(key))
            show(ledger)
        case "allowance":
            ledger = store.stats()
            show({"remaining_xvg": xvg(ledger["remaining"]), "resets_at": ledger["resets_at"]})
        case "balance":
            verge.chain()
            show({"balance_xvg": xvg(verge.balance())})
        case "rpc-test":
            faucet.poll()
            status = faucet.status()
            show(status)
            return 0 if status["connection"] == "online" and status["wallet"] == "ready" else 1
        case "pause" | "resume":
            store.pause(args.command == "pause")
            show({"paused": args.command == "pause", "enabled_by_environment": config.enabled})
        case "inspect":
            show(store.inspect(args.id))
        case "cleanup":
            store.cleanup()
            show({"cleaned": True})
        case "integrity":
            ok = store.integrity()
            show({"integrity": ok})
            return 0 if ok else 1
        case "backup":
            store.backup(args.path)
            show({"backup": args.path})
        case "recover-pending":
            if not args.confirm_stopped:
                raise ValueError("Stop all faucet processes before explicitly confirming recovery")
            store.transition(args.id, "pending", "uncertain", reason="recovered_by_operator")
            show({"status": "uncertain"})
        case "reconcile":
            reconcile(args, store, verge)
    return 0


def main():
    os.umask(0o077)
    args = build_parser().parse_args()
    try:
        config = Config.load({**env_file(args.env_file), **os.environ} if args.env_file else None)
        logging.basicConfig(level=config.log_level, format="%(asctime)s %(levelname)s %(message)s")
        return run(args, config)
    except (ValueError, RuntimeError, Fault) as error:
        logging.error("%s", error)
    except (OSError, sqlite3.Error, RPCError) as error:
        logging.error("Command failed (%s)", type(error).__name__)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
