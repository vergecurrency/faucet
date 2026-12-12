# Verge Core compatibility and security review

<!-- SPDX-FileCopyrightText: 2026 Verge -->
<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->

## Source evidence

Reviewed [VergeQX v27.1.0](https://github.com/vergecurrency/verge/releases/tag/v27.1.0), with RPC behavior cross-checked at the updated release build commit [209c7220](https://github.com/vergecurrency/verge/tree/209c722038d2503e0ab06b53c9e752ebb779bb1c).

| RPC or source | Verified behavior |
| --- | --- |
| [`chainparamsbase.cpp`](https://github.com/vergecurrency/verge/blob/209c7220/src/chainparamsbase.cpp), [`chainparams.cpp`](https://github.com/vergecurrency/verge/blob/209c7220/src/chainparams.cpp) | Chain name `test`, testnet RPC port 20104, separate `testnet3` data directory, public testnet genesis `000005e0bb94e3a30a565d1a14ad95a189d47ca45c5bbbe48ee7a32eab8cb980`. Legacy Base58 and network-specific `vergeqxtest` post-quantum destinations are supported. |
| [`validateaddress`](https://github.com/vergecurrency/verge/blob/209c7220/src/rpc/misc.cpp), [destination decoding](https://github.com/vergecurrency/verge/blob/209c7220/src/key_io.cpp) | Accepts one address and returns `isvalid` and `scriptPubKey`. Shares the destination decoder with `sendtoaddress`. Rejects stealth destinations at the faucet because Verge uses a different send RPC for these. Uses the returned script to enforce the same cooldown on alternate encodings of one destination. |
| [`getblockchaininfo`, `getblockhash`, `getmempoolentry`](https://github.com/vergecurrency/verge/blob/209c7220/src/rpc/blockchain.cpp) | Reads chain, blocks, headers and initial download status. Checks the genesis at height zero. Uses a transaction ID to check local mempool acceptance. |
| [`getnetworkinfo`](https://github.com/vergecurrency/verge/blob/209c7220/src/rpc/net.cpp) | Takes no arguments. Reports `networkactive` and the number of connections. |
| [Wallet RPCs](https://github.com/vergecurrency/verge/blob/209c7220/src/wallet/rpcwallet.cpp) | `getbalance [null,0,false]` requests spendable funds without account semantics or watch-only funds. `getwalletinfo` exposes `unlocked_until` for encrypted wallets. `sendtoaddress [address,amount,comment,"",false,false]` requires a JSON number, assigns a wallet-local comment, keeps fees separate, and disables opt-in RBF. `gettransaction [txid,false]` returns wallet transaction details. `listtransactions ["*",count,skip,false]` finds wallet-local comments. Named wallet paths are `/wallet/<URL-encoded-name>`. |
| [`CommitTransaction`](https://github.com/vergecurrency/verge/blob/209c7220/src/wallet/wallet.cpp), [`amount.h`](https://github.com/vergecurrency/verge/blob/209c7220/src/amount.h) | The wallet adds an outgoing transaction before mempool acceptance and can return a txid even when immediate broadcast fails. One XVG is 1,000,000 atomic units. |

The wallet calls `SafeAmountFromValue`, which requires a JSON number and truncates after converting to atomic units. The faucet checks the numeric representation at the RPC boundary and keeps monetary accounting in integer units. A read-only `listunspent` probe confirmed the same parser behavior in the live v27.1 wallet. [Amount parser](https://github.com/vergecurrency/verge/blob/209c7220/src/rpc/server.cpp) · [UniValue numeric type check](https://github.com/vergecurrency/verge/blob/209c7220/src/univalue/lib/univalue_get.cpp)

The official testnet explorer serves transaction pages at `/tx/<txid>`. The route and its backing API were checked against [an existing testnet transaction](https://testnet.vergecurrency.com/tx/8009ab7006c8b846b20f323293a3e95d458daeb21b502e9f5f549eaf96374a35).

## Supply chain and payout paths

- The upstream clone is an ignored review copy and is excluded from Docker. No upstream PHP, automatic funding code, assets for other currencies, JavaScript packages, or third-party scripts from the upstream project run in the faucet. The original AGPL and notices accompany the adapted RPC and reservation patterns.
- The runtime has one hash-pinned Python dependency and a digest-pinned base image. The build installs from pinned wheels and removes the Python package installer from the runtime filesystem. CI checks representative payout failures, scans dependency advisories, and builds and scans the container. Scans and source review cannot establish the absence of every defect or backdoor.
- RPC target and method come from server code and operator configuration. Public requests cannot select a method, wallet, host, or amount. The service authenticates directly, uses timeouts, verifies the testnet chain and genesis, and checks synchronization and spendability before dispatch. Use distinct RPC credentials and a private endpoint for the testnet instance so a restarted or reconfigured endpoint cannot authenticate as mainnet.
- The claim service verifies Turnstile and caps HTTP attempts before daemon work. A SQLite immediate transaction guards per-address and per-client cooldowns, the UTC allowance and admin pause. A partial unique index enforces one unresolved reservation, including across multiple processes using the same file.
- Sends are never retried by the faucet. Ambiguous failures or missing mempool/chain evidence hold new payouts. A backup rollback, another process paying from the same wallet outside the faucet, or loss of the SQLite file bypasses ledger guarantees. Back up and use a dedicated wallet.
- User input is passed to SQLite as parameters and to the browser as text. The frontend has no session cookies. Claim requests require JSON plus Turnstile, and browser requests with a foreign Origin or cross-site Fetch Metadata are rejected. The service uses CSP, frame restrictions, MIME sniffing protection and HTTPS HSTS in production.
- Client identity is an HMAC of an IP normalized by the application. It only parses a forwarded chain when the actual peer is trusted, from right to left, and ignores `CF-Connecting-IP` at the application layer. Restrict proxy trust to the nearest operating proxies. Only Nginx should interpret the Cloudflare header and only from Cloudflare addresses.
- SQLite keeps destination and client identifiers only as long as required for cooldowns and review. Nginx's example disables access logs. The wallet and public testnet separately retain transaction information. Keep host and Cloudflare log policies consistent with the service's privacy expectations.

Use one Compose deployment backed by a local SQLite volume. A database write failure following an RPC send can leave the claim pending. Recover it with the [operator runbook](OPERATIONS.md). Public live payout testing, origin proxy routing, and a real Turnstile widget should be verified in an authorized production-like environment before opening payouts.
