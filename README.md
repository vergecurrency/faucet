<!-- SPDX-FileCopyrightText: 2026 Verge -->
<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->

<p align="center">
  <a href="https://vergecurrency.com"><img src="https://raw.githubusercontent.com/vergecurrency/.github/main/profile/assets/header.svg" alt="Verge Currency — decentralized, open source, built to evolve" width="100%"></a>
</p>

<h1 align="center">VERGEQX TESTNET FAUCET</h1>

<p align="center"><strong>TESTNET XVG // POST-QUANTUM PAYMENTS</strong><br>
Explore the future of post-quantum cryptocurrency.</p>

<p align="center">
  <a href="https://github.com/vergecurrency/faucet/actions/workflows/ci.yml?query=branch%3Amain"><img src="https://github.com/vergecurrency/faucet/actions/workflows/ci.yml/badge.svg?branch=main" alt="Faucet CI status on main"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-AGPL--3.0--or--later-05D9E8?style=for-the-badge&amp;labelColor=0D0221" alt="AGPL-3.0-or-later license"></a>
  <a href="#docker-deployment"><img src="https://img.shields.io/badge/Docker-Compose-9D4EDD?style=for-the-badge&amp;labelColor=0D0221&amp;logo=docker" alt="Docker Compose deployment"></a>
  <a href="https://testnet.vergecurrency.com"><img src="https://img.shields.io/badge/Explorer-Testnet-FF2A6D?style=for-the-badge&amp;labelColor=0D0221" alt="Verge testnet explorer"></a>
</p>

<p align="center">
  <a href="https://vergecurrency.com"><img src="https://raw.githubusercontent.com/vergecurrency/.github/main/profile/assets/link-website.svg" alt="Verge Currency website"></a>
  <a href="https://github.com/vergecurrency/verge/releases"><img src="https://raw.githubusercontent.com/vergecurrency/.github/main/profile/assets/link-download.svg" alt="Verge Core wallet releases"></a>
  <a href="https://mempool.vergecurrency.com"><img src="https://raw.githubusercontent.com/vergecurrency/.github/main/profile/assets/link-explorer.svg" alt="Verge mainnet explorer"></a>
</p>

<p align="center">
  <a href="#claim-testnet-xvg">CLAIM XVG</a> &nbsp;//&nbsp;
  <a href="#docker-deployment">DEPLOY</a> &nbsp;//&nbsp;
  <a href="#verge-daemon-and-wallet">WALLET SETUP</a> &nbsp;//&nbsp;
  <a href="#environment-variables">CONFIGURATION</a> &nbsp;//&nbsp;
  <a href="#api-and-operations">API &amp; OPERATIONS</a> &nbsp;//&nbsp;
  <a href="#tests-and-contributing">TESTS</a>
</p>

---

## Claim Testnet XVG

Use a legacy or VergeQX post-quantum testnet receiving address to request XVG at [faucet.vergecurrency.com](https://faucet.vergecurrency.com). The faucet requires a Turnstile challenge and works without an account. A successful claim returns a transaction ID and a link to the testnet explorer.

| Setting | Default |
| :-- | :-- |
| Payout | **20 XVG** per claim |
| Address and IP cooldown | **24 hours** each |
| Daily distribution limit | **10,000 XVG**, resets at midnight UTC |

The dashboard shows the wallet's spendable balance, daemon connectivity, synchronization, and payout totals. VergeQX introduces post-quantum addresses, post-quantum messaging, and post-quantum proof of stake. [Verge Core](https://github.com/vergecurrency/verge)

> [!NOTE]
> Testnet XVG has no monetary value and is intended exclusively for development, testing and experimentation.

![VergeQX faucet LAN preview showing the claim form, test verification widget, and live testnet network status](docs/faucet-preview.png)

The screenshot was captured with a live Verge-Qt testnet connection and payouts paused. The Turnstile widget uses Cloudflare's test site key in this mode.

## Architecture

```mermaid
flowchart LR
    Browser --> Nginx
    Nginx --> Faucet["Faucet · Waitress WSGI"]
    Faucet --> Turnstile["Cloudflare Turnstile · Siteverify"]
    Faucet --> SQLite["SQLite · ledger and cooldowns"]
    Faucet --> Verge["Verge-Qt or verged · private RPC"]
    Admin["Admin CLI"] --> SQLite
    Admin --> Verge
```

One Python service serves the API and a static HTML, CSS, and JavaScript frontend. It uses one runtime dependency, Waitress. SQLite serializes payout reservations across processes. Payouts with uncertain outcomes hold the next payout until an operator reconciles them. The daemon validates destinations, signs wallet transactions, and handles broadcast. The faucet never creates or funds a wallet.

## Docker deployment

Install Docker Engine with Compose v2.33.1 or later and register your site's hostname with Cloudflare Turnstile. The default stack starts the faucet and pulls `vergecurrency/verge:latest` from Docker Hub for its testnet node. [Official Verge Core image](https://hub.docker.com/r/vergecurrency/verge)

```bash
cp .env.example .env
chmod 600 .env
nano .env
docker compose up -d --build
docker compose ps
curl -fsS http://127.0.0.1:8080/api/health
```

Before starting in production, fill in both Turnstile keys and generate separate values for `VERGE_RPC_PASSWORD` and `IP_HASH_SECRET` with `openssl rand -hex 32`. The bundled node uses the RPC username `faucet` by default. Compose publishes the faucet HTTP port on loopback by default and keeps RPC on a dedicated Docker network. The faucet runs as UID 10001 and stores SQLite in `faucet-data`. The daemon stores chain and wallet data in `verge-testnet-data`.

For a Docker preview on your LAN, set `APP_ENV=preview`, `FAUCET_ENABLED=false`, `FAUCET_PUBLISH_IP=<host LAN IP>`, and `APP_URL=http://<host LAN IP>:8080`. Open that URL from another computer on the LAN. The host firewall needs to permit TCP 8080.

For maintenance rebuilds, `docker compose build --no-cache` refreshes distribution package updates. Use `docker compose up -d --wait` to apply the rebuilt faucet image and check Docker Hub for an updated node image. Keep both volumes across releases. Use `docker compose stop` to stop the containers and preserve their state.

### Initialize the bundled testnet wallet

Startup waits for the testnet node to respond to RPC while block synchronization continues in the background. On a fresh volume, run these commands from the same checkout to create the dedicated wallet and check connectivity.

```bash
compose=(docker compose)
verge_cli=("${compose[@]}" exec -T verged verge-cli -testnet -datadir=/coin/home -conf=/tmp/verge-faucet.conf)
"${verge_cli[@]}" createwallet faucet
"${verge_cli[@]}" getblockchaininfo
"${compose[@]}" exec -T faucet python -m faucet rpc-test
```

Once synchronized, run `"${verge_cli[@]}" -rpcwallet=faucet getnewaddress "" pq` and fund that address manually with testnet XVG. Keep the node volume and a wallet backup. The daemon loads the existing `faucet` wallet after a restart. Payouts require synchronization and spendable funds. [Wallet funding and backups](#verge-daemon-and-wallet)

The bundled node and faucet use container addresses on `172.31.251.0/28` for RPC. If this overlaps an existing network, set `VERGE_BUNDLED_RPC_SUBNET` and choose `VERGE_BUNDLED_FAUCET_IP` and `VERGE_BUNDLED_NODE_IP` inside that subnet before creating the stack.

### Ubuntu 26.04 LTS with host Nginx

Run these commands on a fresh Ubuntu server with a TLS certificate for `faucet.vergecurrency.com`. If Docker Engine and Compose v2 are already installed, skip the Docker package installation. On a machine with an existing Nginx installation, integrate the example into the existing configuration. The example uses the standard Let's Encrypt paths, which can also be replaced with your certificate paths.

```bash
sudo apt update
sudo apt install -y docker.io docker-compose-v2 git nginx
sudo systemctl enable --now docker
git clone https://github.com/vergecurrency/faucet.git
cd faucet
cp .env.example .env
chmod 600 .env
nano .env
sudo docker compose up -d --build
sudo install -m 0644 deploy/nginx/faucet.vergecurrency.com.conf /etc/nginx/sites-available/verge-faucet
sudo ln -s /etc/nginx/sites-available/verge-faucet /etc/nginx/sites-enabled/verge-faucet
sudo nginx -t
sudo systemctl enable --now nginx
sudo systemctl reload nginx
curl -fsS https://faucet.vergecurrency.com/api/health
```

After startup, [initialize and fund the bundled wallet](#initialize-the-bundled-testnet-wallet). If you manage Docker with `sudo`, use it for the wallet commands too.

For host Nginx through the standard Compose bridge, start with `TRUSTED_PROXIES=172.31.250.1/32`. Verify that the bridge gateway is the WSGI socket peer for your Docker installation. If using a native app on the same host, set `TRUSTED_PROXIES=127.0.0.1/32` and use an IPv4 loopback upstream. Keep the public app behind Nginx and have Nginx overwrite `X-Forwarded-For` with its resolved client address. For proxied Cloudflare DNS, use **Full (strict)** TLS and add the current [Cloudflare address ranges](https://www.cloudflare.com/ips/) as `set_real_ip_from` entries before enabling `real_ip_header CF-Connecting-IP`. Restrict origin access to Cloudflare if bypass prevention is required. Keep the RPC interface private.

### Verge daemon and wallet

For an existing Verge Core v27.1 or later testnet node, set its private RPC connection in `.env` and use `docker compose -f docker-compose.yml -f docker-compose.external.yml up -d --build`. Use the same Compose files with `exec`, `logs`, and `stop`. If you install Verge Core directly on the host, use the latest stable release for your platform. [Latest Verge Core release](https://github.com/vergecurrency/verge/releases/latest)

When moving an existing faucet to another wallet, pause payouts and reconcile pending or uncertain claims with the original wallet before switching. Keep the existing SQLite volume for claim and cooldown history. [Payout recovery](docs/OPERATIONS.md#reconciliation)

Verge Core reports the active public testnet as `test` and listens on TCP **20104** by default. Use a dedicated testnet wallet and unique RPC credentials. The `VERGE.conf` example below applies to a daemon on the Linux host using the standard faucet Compose bridge. Generate `rpcauth` with the utility from your installed Verge Core release and put the corresponding cleartext client password only in the faucet environment. [Verge Core rpcauth utility](https://github.com/vergecurrency/verge/blob/master/share/rpcauth/rpcauth.py)

```ini
testnet=1
server=1

[test]
rpcport=20104
rpcbind=127.0.0.1
rpcbind=172.31.250.1
rpcallowip=172.31.250.2/32
rpcauth=REPLACE_WITH_GENERATED_RPCAUTH_VALUE
walletbroadcast=1
```

Create the Compose bridge before starting a daemon configured to bind to its gateway. For an existing daemon bound to loopback you can use the native installation below or a deliberately configured private TCP/TLS tunnel. Leave `VERGE_RPC_WALLET` empty only when one wallet is loaded. An encrypted wallet must be unlocked by an administrator when payouts are expected. The application never unlocks one. Keep this wallet scoped to testnet funds and allow room above the payout amount for fees.

| RPC topology | Configuration |
| --- | --- |
| Daemon on the Linux host | Use the private Compose gateway and `rpcbind`/`rpcallowip` shown above, or your designated host-only interface. Choose a different Compose subnet if this example conflicts with your network. |
| Existing daemon in Docker | Attach the node and faucet to an operator-managed private Docker network, with `verged` as the node's network alias. In the node's `[test]` section, set `rpcbind=0.0.0.0` inside the container and set `rpcallowip` to the private network CIDR or the faucet's IP on that network. Leave the RPC port unpublished. Set `VERGE_RPC_HOST=verged` and `VERGE_RPC_NETWORK` to the network name, then start with `docker compose -f docker-compose.yml -f docker-compose.external.yml -f docker-compose.rpc-network.yml up -d --build`. |
| Separately hosted daemon | Set the RPC host to a private WireGuard/VPN peer or a private HTTPS reverse proxy with a trusted certificate. Set `VERGE_RPC_SCHEME=https` for that proxy. Direct Verge Core RPC is HTTP and uses Basic authentication. Disable retries at the RPC proxy and constrain the methods and network clients it accepts. |

Fund the dedicated wallet manually after verifying the chain with `verge-cli -testnet getblockchaininfo`. Obtain a receiving address from the testnet wallet you administer using the Receive tab or `verge-cli -testnet -rpcwallet=<wallet> getnewaddress "" pq`. Send **50,000 testnet XVG** from an existing testnet wallet as an initial funding target and wait for funds to become spendable. Use a wallet backup appropriate for VergeQX before funding. Inspect availability with the faucet's `balance` command.

After a daemon upgrade, run the faucet's `rpc-test` command and confirm that the node is synchronized and that the wallet accepts both legacy and post-quantum testnet addresses before resuming payouts. [RPC compatibility review](docs/SECURITY.md)

### Native local or LAN preview

With Python 3.12 and an existing daemon, a native testnet preview can read RPC on its own loopback, including a Verge-Qt session on the same computer. The preview uses Cloudflare's public browser test site key and disables payouts at startup.

```bash
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install --require-hashes -r requirements.txt
cat > .env.local <<EOF
APP_ENV=preview
APP_URL=http://127.0.0.1:8080
FAUCET_ENABLED=false
VERGE_RPC_HOST=127.0.0.1
VERGE_RPC_COOKIE_FILE=$HOME/.verge/testnet3/.cookie
IP_HASH_SECRET=$(openssl rand -hex 32)
EOF
chmod 600 .env.local
python -m faucet --env-file .env.local serve
```

Use `.venv\Scripts\python.exe` on Windows and set `VERGE_RPC_COOKIE_FILE` to the running testnet instance's actual `testnet3\.cookie`. For LAN access set `APP_URL=http://<LAN_IP>:8080` and `APP_BIND=<LAN_IP>`, then open the URL on the other computer. The host's OS firewall must already permit that inbound LAN connection. Use a real Turnstile hostname and HTTPS for payout-enabled production.

## Environment variables

Copy [the environment template](.env.example). Time and accounting use UTC. All XVG amounts are decimal strings with up to six decimal places.

| Settings | Defaults and use |
| --- | --- |
| `APP_NAME`, `APP_URL`, `APP_ENV` | VergeQX Testnet Faucet, `https://faucet.vergecurrency.com`, `production`. The URL is the browser origin and Turnstile hostname. |
| `APP_BIND`, `APP_PORT`, `APP_THREADS` | Native loopback, `8080`, 12. Compose binds inside the container on all interfaces. |
| `FAUCET_PUBLISH_IP`, `FAUCET_PUBLISH_PORT` | Compose host bind `127.0.0.1:8080`. |
| `VERGE_RPC_HOST`, `VERGE_RPC_PORT`, `VERGE_RPC_SCHEME` | The default stack sets `verged:20104` over HTTP. Set a private endpoint when using an existing node. |
| `VERGE_RPC_USER`, `VERGE_RPC_PASSWORD`, `VERGE_RPC_COOKIE_FILE` | The bundled node uses a user/password pair. An existing node also supports a readable cookie file. For Docker cookies a read-only mount must expose the cookie to UID 10001 and support cookie rotation. |
| `VERGE_RPC_WALLET`, `VERGE_RPC_TIMEOUT`, `VERGE_NETWORK` | The bundled node uses the `faucet` wallet. An existing node uses its single loaded wallet if this is empty. RPC I/O timeout is 30 seconds by default. The faucet requires `testnet`. |
| `VERGE_BUNDLED_RPC_SUBNET`, `VERGE_BUNDLED_FAUCET_IP`, `VERGE_BUNDLED_NODE_IP` | Bundled node's dedicated RPC subnet and static IPs. Defaults are `172.31.251.0/28`, `172.31.251.2`, and `172.31.251.3`. |
| `FAUCET_PAYOUT_AMOUNT`, `FAUCET_DAILY_LIMIT`, `FAUCET_LOW_BALANCE` | 20, 10,000, and 1,000 XVG. |
| `FAUCET_ADDRESS_COOLDOWN`, `FAUCET_IP_COOLDOWN` | 86,400 seconds each. |
| `FAUCET_ENABLED` | `true` in production. Set `false` for maintenance. The CLI pause also persists in SQLite. |
| `TURNSTILE_SITE_KEY`, `TURNSTILE_SECRET_KEY`, `TURNSTILE_TIMEOUT` | The real widget key and secret are mandatory in production. Server timeout defaults to 5 seconds. |
| `DATABASE_PATH`, `CLAIM_RETENTION_DAYS` | `/data/faucet.sqlite` in Docker. Settled claim identifiers are redacted after 30 days or the relevant cooldown, whichever is longer. |
| `TRUSTED_PROXIES`, `IP_HASH_SECRET` | Comma-separated proxy CIDRs, empty by default. Stable random HMAC key of at least 32 bytes. |
| `HTTP_RATE_LIMIT`, `HTTP_CLAIM_RATE_LIMIT`, `HTTP_GLOBAL_CLAIM_RATE_LIMIT`, `HTTP_RATE_WINDOW` | 120 API requests and 5 claims per client, 30 claims across clients, per 60 seconds. Health requests are storage-only and bypass application rate storage. |
| `STATUS_INTERVAL`, `LOG_LEVEL` | 20 seconds between daemon samples and `info`. |
| `EXPLORER_URL`, `SOURCE_URL` | The official testnet explorer base and the source URL for the running version. |

Create a Turnstile widget for the exact hostname in `APP_URL`. The widget uses the action `faucet_claim`. The backend submits the one-time token to Siteverify over HTTPS and requires a successful token, matching hostname and matching action. Individual client IPs are omitted from the Siteverify payload.

## API and operations

[API reference and examples](docs/API.md) · [Admin commands and payout recovery](docs/OPERATIONS.md) · [Verge Core compatibility and security review](docs/SECURITY.md)

| Symptom | Check |
| --- | --- |
| App exits on startup | Check that the production origin uses HTTPS, the hash key is strong, RPC credentials are present, Turnstile keys are real, and the SQLite parent directory is writable. |
| Daemon offline or on the wrong chain | Run `docker compose exec -T faucet python -m faucet rpc-test`. Verify the private route, authentication, RPC bind and allow rules, and testnet genesis. |
| Wallet unavailable, locked, or low on funds | Check the wallet selection, unlock it in Verge Core if needed, and review spendable balance. |
| Users share an IP cooldown | Confirm proxy IPv4/IPv6 addresses, the exact trusted WSGI peer, and that Nginx sets a fresh forwarding header. |
| Claim pending after a restart | Keep payouts on hold and follow the reconciliation runbook. |
| Explorer does not list a recent payout | Indexing can lag the daemon's mempool. Check the transaction in the wallet with `gettransaction`. |

## Tests and Contributing

CI runs on Ubuntu 26.04 for pushes and pull requests. It installs hash-pinned dependencies, runs tests and lint checks, audits dependencies, builds the faucet, and scans the resulting image. The bundled node smoke test runs on an isolated network with an empty test wallet and payouts disabled. The unit suite mocks RPC and Turnstile. [Workflow runs](https://github.com/vergecurrency/faucet/actions/workflows/ci.yml)

Use Python 3.12, install the runtime requirements, and run `python -m unittest discover -s tests -v`, `ruff check .`, `ruff format --check .`, and `node --check faucet/static/faucet.js`. To add the read-only live test, set `VERGE_INTEGRATION_ENV_FILE` to a trusted env file for a real VergeQX testnet node and run the same suite. It uses public address fixtures and read-only RPCs. Use a dedicated testnet instance for any manually authorized spend testing.

## Attribution and license

Copyright © 2026 Verge. This port adapts CypherFaucet’s authenticated Core RPC transport, SQLite payout reservations, and shared claim flow. The Verge port introduces a Python service, SQLite state machine, a single-currency interface, keyed client identifiers, and manual wallet administration. [Copyright notices](NOTICE)

The application is available under the GNU Affero General Public License v3 or later, without warranty. Operators should point `SOURCE_URL` to the corresponding source of the version served, including modifications. The Verge Currency website logo is distributed under its upstream MIT license. [Application license](LICENSE) · [Logo license](docs/VERGE-LOGO-LICENSE)

The README uses the shared Verge branding assets linked from Verge Core. [Verge header and graphics](https://github.com/vergecurrency/.github/tree/main/profile/assets)
