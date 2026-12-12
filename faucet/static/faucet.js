/* SPDX-License-Identifier: AGPL-3.0-or-later */
/* SPDX-FileCopyrightText: 2026 Verge */
"use strict";

const node = (id) => document.getElementById(id);
const number = new Intl.NumberFormat();
let settings;
let ledger;
let daemon;
let widget;
let token = "";
let submitting = false;
let eligibleAt = 0;

const labels = {
    online: "Connected", offline: "Offline", checking: "Checking", isolated: "No peers",
    wrong_network: "Wrong network", degraded: "Degraded", synced: "Synchronized",
    syncing: "Synchronizing", unknown: "Unknown",
};

function amount(value) {
    if (value === null || value === undefined) return "—";
    const [whole, fraction] = value.split(".");
    return number.format(BigInt(whole)) + (fraction ? "." + fraction : "") + " XVG";
}

function duration(value) {
    const seconds = Math.max(0, Math.ceil(value));
    if (seconds >= 3600 && seconds % 3600 === 0) return `${seconds / 3600} h`;
    if (seconds >= 3600) return `${Math.floor(seconds / 3600)} h ${Math.ceil((seconds % 3600) / 60)} m`;
    if (seconds >= 60) return `${Math.floor(seconds / 60)} m ${seconds % 60} s`;
    return `${seconds} s`;
}

function message(text) {
    const feedback = node("feedback");
    feedback.textContent = text;
    feedback.hidden = !text;
}

function render() {
    if (settings) {
        node("claim-amount").textContent = settings.payout_xvg;
        node("payout").textContent = amount(settings.payout_xvg);
        node("cooldown").textContent = `${duration(settings.address_cooldown)} per address · ${duration(settings.ip_cooldown)} per connection`;
    }
    if (ledger) {
        node("distributed").textContent = amount(ledger.total_distributed_xvg);
        node("claims").textContent = number.format(ledger.successful_claims);
        node("remaining").textContent = amount(ledger.remaining_today_xvg);
    }
    if (daemon) {
        node("balance").textContent = amount(daemon.balance_xvg);
        node("height").textContent = daemon.height === null ? "—" : number.format(daemon.height);
        node("daemon").textContent = labels[daemon.connection];
        node("network-indicator").dataset.connection = daemon.connection;
        node("connection-label").textContent = labels[daemon.connection];
        node("sync").textContent = labels[daemon.sync];
        node("daily-reset").textContent = daemon.low_balance
            ? "Faucet balance is low. Daily limit resets at midnight UTC."
            : "Daily distribution resets at midnight UTC.";
    }
    const available = settings?.payouts_enabled && ledger?.payout_state === "open";
    node("request").disabled = !available || !token || submitting;
    node("request").textContent = submitting ? "PROCESSING REQUEST…" : "REQUEST TESTNET XVG";
}

async function api(path, options) {
    const response = await fetch(path, {cache: "no-store", credentials: "omit", ...options});
    const payload = await response.json();
    if (!response.ok || !payload.ok) {
        throw Object.assign(new Error(payload.error?.message ?? "The request could not be completed."), payload.error);
    }
    return payload.data;
}

async function refresh() {
    const [status, stats] = await Promise.allSettled([api("/api/status"), api("/api/stats")]);
    daemon = status.status === "fulfilled" ? status.value : undefined;
    ledger = stats.status === "fulfilled" ? stats.value : undefined;
    if (!daemon) {
        node("connection-label").textContent = "Unavailable";
        node("network-indicator").removeAttribute("data-connection");
        for (const id of ["balance", "height", "daemon", "sync"]) node(id).textContent = "—";
    }
    if (!ledger) for (const id of ["distributed", "claims", "remaining"]) node(id).textContent = "—";
    render();
    if (!submitting && node("feedback").hidden) {
        if (settings?.preview) message("LAN preview. Payouts are paused while you try the interface.");
        else if (ledger?.payout_state === "paused") message("Payouts are temporarily paused.");
        else if (ledger?.payout_state === "uncertain") message("Payouts are on hold while a previous claim is reviewed.");
    }
}

function captcha() {
    window.onFaucetTurnstileLoad = () => {
        widget = window.turnstile.render("#turnstile", {
            sitekey: settings.turnstile_site_key,
            action: "faucet_claim",
            theme: "dark",
            size: "flexible",
            "response-field": false,
            callback: (value) => { token = value; render(); },
            "expired-callback": () => { token = ""; render(); },
            "error-callback": () => { token = ""; message("Verification could not load. Refresh the page to try again."); render(); },
        });
    };
    const script = document.createElement("script");
    script.src = "https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit&onload=onFaucetTurnstileLoad";
    script.async = true;
    script.addEventListener("error", () => message("Verification could not load. Refresh the page to try again."));
    document.head.append(script);
}

function tick() {
    if (eligibleAt) {
        const left = eligibleAt - Date.now() / 1000;
        node("result-next").textContent = left > 0 ? `In ${duration(left)}` : "Eligible now";
    }
}

function success(claim) {
    eligibleAt = claim.next_eligible_at;
    node("result-amount").textContent = amount(claim.amount_xvg);
    node("result-destination").textContent = claim.destination;
    node("result-txid").textContent = claim.txid;
    node("copy-status").textContent = "";
    node("view-tx").href = claim.explorer_url;
    node("result").hidden = false;
    tick();
    node("result-title").focus();
}

node("copy-txid").addEventListener("click", async () => {
    const txid = node("result-txid");
    try {
        if (navigator.clipboard) {
            await navigator.clipboard.writeText(txid.textContent);
        } else {
            const range = document.createRange();
            range.selectNodeContents(txid);
            const selection = window.getSelection();
            selection.removeAllRanges();
            selection.addRange(range);
            if (!document.execCommand("copy")) throw new Error("Clipboard unavailable");
            selection.removeAllRanges();
        }
        node("copy-status").textContent = "Transaction ID copied.";
    } catch {
        node("copy-status").textContent = "Select the transaction ID to copy it manually.";
    }
});

node("claim-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    if (node("request").disabled) return;
    submitting = true;
    message("");
    render();
    try {
        success(await api("/api/claim", {
            method: "POST",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify({address: node("address").value.trim(), turnstile_token: token}),
        }));
    } catch (error) {
        let text = error.code ? error.message : "The claim response was lost. Verify the outcome before trying again.";
        if (error.claim_id) text += ` Claim ID ${error.claim_id}.`;
        if (error.retry_after) text += ` Try again in ${duration(error.retry_after)}.`;
        message(text);
    } finally {
        token = "";
        submitting = false;
        if (widget !== undefined) window.turnstile.reset(widget);
        render();
        refresh();
    }
});

async function init() {
    try {
        settings = await api("/api/config");
        render();
        if (settings.turnstile_site_key) captcha();
    } catch {
        message("The faucet configuration is unavailable. Refresh the page to try again.");
    }
    await refresh();
}

init();
window.setInterval(refresh, 20000);
window.setInterval(tick, 1000);
