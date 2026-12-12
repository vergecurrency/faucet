#!/bin/sh
# SPDX-FileCopyrightText: 2026 Verge
# SPDX-License-Identifier: AGPL-3.0-or-later

set -eu
export LC_ALL=C
umask 077

case "${VERGE_RPC_USER:-}" in
    ''|*[!a-zA-Z0-9_.-]*)
        echo 'VERGE_RPC_USER must use letters, digits, dots, underscores or hyphens.' >&2
        exit 1
        ;;
esac

case "${VERGE_RPC_PASSWORD:-}" in
    ''|*[!a-zA-Z0-9._~-]*)
        echo 'VERGE_RPC_PASSWORD must use URL-safe characters. Generate one with openssl rand -hex 32.' >&2
        exit 1
        ;;
esac
if [ "${#VERGE_RPC_PASSWORD}" -lt 32 ]; then
    echo 'VERGE_RPC_PASSWORD must have at least 32 characters.' >&2
    exit 1
fi

faucet_ip=$1
wallet_dir=/coin/home/testnet3/wallets
mkdir -p "$wallet_dir"

printf '[test]\nrpcuser=%s\nrpcpassword=%s\n' "$VERGE_RPC_USER" "$VERGE_RPC_PASSWORD" \
    > /tmp/verge-faucet.conf
unset VERGE_RPC_USER VERGE_RPC_PASSWORD

# -nowallet suppresses the default wallet without disabling wallet RPCs.
if [ -f "$wallet_dir/faucet/wallet.dat" ]; then
    set -- -wallet=faucet
else
    set -- -nowallet
fi

exec verged -testnet=1 -server=1 -daemon=0 -printtoconsole -datadir=/coin/home \
    -conf=/tmp/verge-faucet.conf "-walletdir=$wallet_dir" -rpcport=20104 \
    -rpcbind=0.0.0.0 "-rpcallowip=$faucet_ip/32" "$@"
