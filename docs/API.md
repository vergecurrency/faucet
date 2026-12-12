# HTTP API

<!-- SPDX-FileCopyrightText: 2026 Verge -->
<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->

The API and website share the same payout service. Use HTTPS for production. All responses are JSON. Successful results use `{"ok":true,"data":{...}}`. Errors use `{"ok":false,"error":{"code":"...","message":"..."}}`, with optional `claim_id`, `retry_after`, and `next_eligible_at`. Monetary values are exact decimal strings in XVG. Times are Unix seconds in UTC.

| Method and route | Data |
| --- | --- |
| `GET /api/config` | Currency, network, timezone, payout, cooldowns, daily limit, explorer base, Turnstile site key, preview mode and the environment's payout flag. |
| `GET /api/status` | Daemon connection, sync, height, spendable `balance_xvg`, wallet state, peer count, sample time and low-balance flag. Unavailable values are `null`. |
| `GET /api/stats` | Successful claims, `total_distributed_xvg`, `distributed_today_xvg`, `remaining_today_xvg`, `daily_reset_at`, and `payout_state`. |
| `GET /api/health` | HTTP/storage liveness. A synchronized or unlocked wallet is not required for liveness. |
| `POST /api/claim` | The exact JSON keys `address` and `turnstile_token`. Use a fresh Turnstile token from the deployment hostname and action `faucet_claim`. Maximum body size is 8 KiB. Returns 201 on observed broadcast or confirmation. |

```bash
BASE=https://faucet.vergecurrency.com
curl -fsS "$BASE/api/status"
curl -fsS "$BASE/api/stats"
# ADDRESS and TURNSTILE_TOKEN must be set before this request.
jq -n --arg addr "$ADDRESS" --arg token "$TURNSTILE_TOKEN" \
  '{address:$addr,turnstile_token:$token}' |
  curl -i "$BASE/api/claim" -H 'Content-Type: application/json' --data-binary @-
```

A successful claim includes `claim_id`, `status` (`successful`), `destination`, `amount_xvg`, `txid`, `explorer_url`, and `next_eligible_at`. A browser's `Origin`, when present, must match `APP_URL`. CLI clients may omit the origin. There is no CORS grant or authenticated browser session.

| HTTP | Example codes |
| --- | --- |
| 400 | `invalid_request`, `invalid_address`, `captcha_required`, `captcha_failed` |
| 403 | `origin_rejected` |
| 404, 405 | `not_found`, `method_not_allowed` |
| 409 | `payout_in_progress` |
| 413, 415 | `body_too_large`, `json_required` |
| 429 | `cooldown`, `daily_limit`, `rate_limited`, `busy`. The response includes `Retry-After`. |
| 503 | `paused`, `wrong_network`, `rpc_unavailable`, `syncing`, `isolated`, `wallet_unavailable`, `wallet_locked`, `insufficient_funds`, `payout_uncertain`, `payout_review`, or unavailable storage or verification. |

If a payout is uncertain, retain its claim ID and allow the operator to review the transaction. A network failure after submitting a claim can mean the request reached the daemon.
