-- Adapted from CypherFaucet's SQLite reservation and payout ledger design.
-- Copyright (C) 2025-2026 Tech1k <hello@tech1k.com>
-- SPDX-FileCopyrightText: 2026 Verge
-- SPDX-License-Identifier: AGPL-3.0-or-later
CREATE TABLE claims (
    id TEXT PRIMARY KEY,
    destination TEXT,
    address_key TEXT,
    client_key TEXT,
    amount INTEGER NOT NULL CHECK (amount > 0),
    created_at INTEGER NOT NULL,
    settled_at INTEGER,
    status TEXT NOT NULL CHECK (status IN ('pending','successful','failed','uncertain')),
    txid TEXT UNIQUE,
    reason TEXT,
    CHECK (status != 'successful' OR (txid IS NOT NULL AND settled_at IS NOT NULL))
) STRICT;

CREATE UNIQUE INDEX one_unresolved_claim ON claims ((1)) WHERE status IN ('pending','uncertain');
CREATE INDEX claims_address ON claims (address_key, settled_at) WHERE status = 'successful';
CREATE INDEX claims_client ON claims (client_key, settled_at) WHERE status = 'successful';
CREATE INDEX claims_created ON claims (created_at) WHERE status = 'successful';
CREATE INDEX claims_settled ON claims (settled_at) WHERE status = 'successful';

CREATE TABLE totals (
    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
    successful INTEGER NOT NULL,
    distributed INTEGER NOT NULL
) STRICT;
INSERT INTO totals VALUES (1, 0, 0);

CREATE TABLE rate_limits (
    scope TEXT NOT NULL,
    client_key TEXT NOT NULL,
    expires INTEGER NOT NULL,
    hits INTEGER NOT NULL,
    PRIMARY KEY (scope, client_key, expires)
) STRICT;
CREATE INDEX rate_expiry ON rate_limits (expires);

CREATE TABLE settings (
    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
    paused INTEGER NOT NULL CHECK (paused IN (0, 1))
) STRICT;
INSERT INTO settings VALUES (1, 0);

CREATE TABLE claim_events (
    event_id INTEGER PRIMARY KEY,
    claim_id TEXT NOT NULL REFERENCES claims(id),
    recorded_at INTEGER NOT NULL,
    status TEXT NOT NULL,
    reason TEXT
) STRICT;
