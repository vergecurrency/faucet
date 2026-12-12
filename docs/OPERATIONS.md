# Administration and recovery

<!-- SPDX-FileCopyrightText: 2026 Verge -->
<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->

Use the operating system or Docker access controls to restrict these commands. The HTTP service has no administration endpoints.

Use the Compose files selected at startup for administration. If you connected an existing daemon, replace `docker compose` below with `docker compose -f docker-compose.yml -f docker-compose.external.yml` and include the private-network overlay if you used it.

The bundled `verged` has a two-minute shutdown grace period. In the isolated v27.1.0 smoke test, Docker sometimes reached that deadline with the wallet loaded. The test wallet reopened from the volume on restart. Verify graceful shutdown on your synced node and keep a separate backup of the wallet.

```bash
docker compose exec -T faucet python -m faucet stats
docker compose exec -T faucet python -m faucet balance
docker compose exec -T faucet python -m faucet allowance
docker compose exec -T faucet python -m faucet pause
docker compose exec -T faucet python -m faucet resume
docker compose exec -T faucet python -m faucet inspect
docker compose exec -T faucet python -m faucet inspect CLAIM_ID
docker compose exec -T faucet python -m faucet integrity
docker compose exec -T faucet python -m faucet backup /data/faucet-backup.sqlite
docker compose cp faucet:/data/faucet-backup.sqlite ./faucet-backup.sqlite
docker compose exec -T faucet python -m faucet rpc-test
docker compose exec -T faucet python -m faucet cleanup
```

For native usage replace the Docker prefix with `python -m faucet --env-file .env.local`. Protect backups as you protect the database. The backup command uses SQLite's online backup API and refuses to overwrite files. Restoring an older ledger against a wallet that continued sending can lose reservations, cooldowns and accounting. Pause payouts, verify the wallet's recent transfers and reconstruct or reconcile missing payments before bringing the service back online.

## Reconciliation

A reservation is written durably **before** sending. A single pending or uncertain reservation holds all new payouts. A completed reservation cannot be paid again by the app. If the daemon reports it accepted a transaction, the faucet still checks the selected wallet transaction, exact outgoing amount, destination script, claim comment, and local mempool or confirmed chain. Each transaction ID can be counted only once. The payout day begins at midnight UTC. A claim spanning midnight is counted on both its reservation and settlement days.

1. Record the claim ID and keep payouts paused. Inspect the claim and its transition history.
2. If the record is still `pending` after a crash, stop **all** faucet processes before recovering it. A graceful pause stops new reservations but does not cancel an in-flight send. Run the one-off recovery against the same volume.
3. Reconcile the uncertain claim against the same dedicated testnet wallet. Each wallet payment carries the wallet-local comment `verge-faucet:CLAIM_ID`. The command scans recent entries and can check an explicit `--txid`. It verifies the marker, exact amount and destination, plus confirmation or local mempool inclusion. It cannot issue a payment.
4. If evidence is inconclusive, keep the hold. Absence from the mempool or recent wallet scan alone is not evidence the transaction never happened. Check wallet history, daemon lifecycle and wallet logs, and the chain. For a known transaction, the CLI only permits failure when the matching outgoing wallet entry is abandoned and has zero confirmations. Also verify independently that it cannot be mined or rebroadcast before recording a manual failure. Supply a concise non-sensitive evidence note.
5. Check integrity and resume when the operator has resolved the hold.

```bash
docker compose exec -T faucet python -m faucet pause
docker compose stop faucet
docker compose run --rm --no-deps faucet recover-pending CLAIM_ID --confirm-stopped
docker compose run --rm --no-deps faucet reconcile CLAIM_ID --pages 10
# Alternative when the wallet transaction ID is known:
docker compose run --rm --no-deps faucet reconcile CLAIM_ID --txid TXID
# Only after affirmative evidence of no payout:
docker compose run --rm --no-deps faucet reconcile CLAIM_ID \
  --failed 'REPLACE_WITH_VERIFIED_EVIDENCE' --confirm-no-payment
docker compose run --rm --no-deps faucet integrity
docker compose run --rm --no-deps faucet resume
docker compose up -d
```

The service clears expired rate counters every minute. It redacts old client hashes and destination data for settled claims after the retention and cooldown windows, and keeps unresolved records and aggregate accounting. Changing `IP_HASH_SECRET` changes client identifiers, so existing IP cooldowns no longer match. Pause for the active IP cooldown window when rotating it if continuity is needed. Retention changes apply prospectively to data still present.
