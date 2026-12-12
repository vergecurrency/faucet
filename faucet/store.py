# SPDX-License-Identifier: AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Verge
# Copyright (C) 2025-2026 Tech1k <hello@tech1k.com>
# Adapted from CypherFaucet's BEGIN IMMEDIATE reservation and payout ledger.
import os
import sqlite3
import time
from contextlib import closing, contextmanager
from pathlib import Path
from uuid import uuid4

from .errors import Fault

DAY = 86_400


def utc_day(now):
    return now - now % DAY


class Store:
    def __init__(self, config, clock=time.time):
        self.config, self.path, self.clock = config, config.db_path, clock
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with closing(self.connect()) as db:
            db.execute("PRAGMA journal_mode=WAL")
        with self.write() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            migrations = sorted(Path(__file__).with_name("migrations").glob("*.sql"))
            if version > len(migrations):
                raise RuntimeError("Database is newer than this application")
            for migration in migrations[version:]:
                statement = ""
                for line in migration.read_text(encoding="utf-8").splitlines(keepends=True):
                    statement += line
                    if sqlite3.complete_statement(statement):
                        db.execute(statement)
                        statement = ""
                if statement.strip():
                    raise RuntimeError("Incomplete database migration")
                db.execute(f"PRAGMA user_version={int(migration.stem)}")

    def now(self):
        return int(self.clock())

    def connect(self):
        db = sqlite3.connect(self.path, timeout=5, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA synchronous=FULL")
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        return db

    @contextmanager
    def write(self):
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            yield db

    @staticmethod
    def distributed_today(db, now):
        day = utc_day(now)
        return db.execute(
            """SELECT COALESCE(SUM(amount), 0) FROM claims
               WHERE status='successful' AND (created_at >= ? OR settled_at >= ?)""",
            (day, day),
        ).fetchone()[0]

    def stats(self):
        now = self.now()
        with closing(self.connect()) as db, db:
            db.execute("BEGIN")
            totals = dict(db.execute("SELECT successful, distributed FROM totals").fetchone())
            sent = self.distributed_today(db, now)
            held = db.execute(
                "SELECT status, amount FROM claims WHERE status IN ('pending', 'uncertain')"
            ).fetchone()
            paused = bool(db.execute("SELECT paused FROM settings").fetchone()[0])
        return {
            **totals,
            "distributed_today": sent,
            "remaining": max(0, self.config.daily_limit - sent - (held["amount"] if held else 0)),
            "paused": paused,
            "hold": held["status"] if held else None,
            "resets_at": utc_day(now) + DAY,
        }

    def rate_limit(self, client, claim):
        limit = self.config
        now = self.now()
        expires = now - now % limit.request_window + limit.request_window
        buckets = [("api", client, limit.request_limit)]
        if claim:
            buckets.extend((("claim", client, limit.claim_limit), ("global", "-", limit.global_claim_limit)))
        with self.write() as db:
            for scope, key, cap in buckets:
                hit = db.execute(
                    """INSERT INTO rate_limits VALUES (?, ?, ?, 1)
                       ON CONFLICT(scope, client_key, expires) DO UPDATE SET hits=hits+1
                       WHERE hits < ? RETURNING hits""",
                    (scope, key, expires, cap),
                ).fetchone()
                if hit is None:
                    raise Fault(
                        429,
                        "rate_limited",
                        "Too many requests. Try again shortly.",
                        retry_after=expires - now,
                    )

    def reserve(self, destination, address_key, client_key):
        with self.write() as db:
            now = self.now()
            if db.execute("SELECT paused FROM settings").fetchone()[0]:
                raise Fault(503, "paused", "Payouts are paused.")
            held = db.execute("SELECT status FROM claims WHERE status IN ('pending','uncertain')").fetchone()
            if held:
                if held["status"] == "pending":
                    raise Fault(409, "payout_in_progress", "A payout is in progress. Please wait.")
                raise Fault(503, "payout_review", "Payouts are on hold while a previous claim is reviewed.")
            address = db.execute(
                """SELECT MAX(settled_at) FROM claims WHERE status='successful' AND address_key=?""",
                (address_key,),
            ).fetchone()[0]
            client = db.execute(
                """SELECT MAX(settled_at) FROM claims WHERE status='successful' AND client_key=?""",
                (client_key,),
            ).fetchone()[0]
            retry_at = max(
                (address or 0) + self.config.address_cooldown if address is not None else 0,
                (client or 0) + self.config.ip_cooldown if client is not None else 0,
            )
            if retry_at > now:
                raise Fault(
                    429,
                    "cooldown",
                    "This address or connection is still in its claim cooldown.",
                    retry_after=retry_at - now,
                    next_eligible_at=retry_at,
                )
            if self.distributed_today(db, now) + self.config.payout > self.config.daily_limit:
                retry_at = utc_day(now) + DAY
                raise Fault(
                    429,
                    "daily_limit",
                    "Today's distribution allowance has been reached.",
                    retry_after=retry_at - now,
                    next_eligible_at=retry_at,
                )
            claim_id = uuid4().hex
            db.execute(
                """INSERT INTO claims (id, destination, address_key, client_key, amount, created_at, status)
                   VALUES (?, ?, ?, ?, ?, ?, 'pending')""",
                (claim_id, destination, address_key, client_key, self.config.payout, now),
            )
            self.event(db, claim_id, now, "pending", None)
        return claim_id

    @staticmethod
    def event(db, claim_id, now, state, reason):
        db.execute(
            "INSERT INTO claim_events (claim_id, recorded_at, status, reason) VALUES (?, ?, ?, ?)",
            (claim_id, now, state, reason),
        )

    def transition(self, claim_id, expected, state, txid=None, reason=None):
        with self.write() as db:
            now = self.now()
            updated = db.execute(
                """UPDATE claims SET status=?, txid=COALESCE(?, txid), reason=?, settled_at=?
                   WHERE id=? AND status=? RETURNING amount""",
                (state, txid, reason, now if state in {"successful", "failed"} else None, claim_id, expected),
            ).fetchone()
            if updated is None:
                raise RuntimeError("Claim state changed or claim was not found")
            if state == "successful":
                db.execute(
                    "UPDATE totals SET successful=successful+1, distributed=distributed+?",
                    (updated["amount"],),
                )
            self.event(db, claim_id, now, state, reason)
            return now

    def pause(self, value):
        with self.write() as db:
            db.execute("UPDATE settings SET paused=?", (int(value),))

    def inspect(self, claim_id=None):
        with closing(self.connect()) as db:
            if claim_id:
                row = db.execute("SELECT * FROM claims WHERE id=?", (claim_id,)).fetchone()
                if row is None:
                    raise ValueError("Claim was not found")
                result = dict(row)
                result.pop("client_key")
                result["events"] = [
                    dict(event)
                    for event in db.execute(
                        "SELECT recorded_at, status, reason FROM claim_events WHERE claim_id=? ORDER BY event_id",
                        (claim_id,),
                    )
                ]
                return result
            return [
                dict(row)
                for row in db.execute(
                    """SELECT id, destination, amount, created_at, status, txid, reason FROM claims
                   WHERE status IN ('pending','uncertain','failed') ORDER BY created_at DESC LIMIT 100"""
                )
            ]

    def cleanup(self):
        now = self.now()
        age = self.config.retention_days * DAY
        address_age = max(age, self.config.address_cooldown)
        client_age = max(age, self.config.ip_cooldown)
        with self.write() as db:
            db.execute("DELETE FROM rate_limits WHERE expires <= ?", (now,))
            db.execute(
                """UPDATE claims SET destination=NULL, address_key=NULL
                   WHERE settled_at < ? AND address_key IS NOT NULL""",
                (now - address_age,),
            )
            db.execute(
                """UPDATE claims SET client_key=NULL
                   WHERE settled_at < ? AND client_key IS NOT NULL""",
                (now - client_age,),
            )

    def integrity(self):
        with closing(self.connect()) as db, db:
            db.execute("BEGIN")
            return (
                [row[0] for row in db.execute("PRAGMA integrity_check")] == ["ok"]
                and db.execute("PRAGMA foreign_key_check").fetchone() is None
                and tuple(db.execute("SELECT successful, distributed FROM totals").fetchone())
                == tuple(
                    db.execute(
                        "SELECT COUNT(*), COALESCE(SUM(amount), 0) FROM claims WHERE status='successful'"
                    ).fetchone()
                )
            )

    def check(self):
        with closing(self.connect()) as db:
            db.execute("SELECT paused FROM settings").fetchone()

    def backup(self, path):
        target = Path(path)
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        os.close(fd)
        try:
            with closing(self.connect()) as source, closing(sqlite3.connect(target)) as dest:
                source.backup(dest)
        except BaseException:
            target.unlink()
            raise
