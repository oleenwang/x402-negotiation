#!/usr/bin/env python3
"""Proves the tier accounting scope is real, not decorative.

Scenario (ladder = 20 calls -> 7000, i.e. `X402NEG_TIERS=20:7000`):

  * Buyer A settles 20 calls. Its settled volume is now 20 inside the window.
  * Buyer A then makes a SMALL offer of 5 calls at 7000.
  * Buyer B (fresh, never settled anything) makes the SAME offer of 5 calls at 7000.

Under `cumulative` scope the tier lookup uses settled volume + this offer:
  A -> 20 + 5 = 25 >= 20  => the 7000 tier applies, so A's offer is ACCEPTed at 7000.
  B ->  0 + 5 =  5 <  20  => no tier applies, so B is COUNTERed up to the list price.
  A and B therefore get DIFFERENT outcomes, which is only possible if the server
  really tracks per-buyer settled volume.

Under `commitment` scope the tier lookup uses only this offer's `calls`:
  A -> 5 and B -> 5, so both are treated identically. A's settled history has no effect.

The two scopes are run against separate server processes with separate state, so
no volume leaks between them.

Run: python reference/test_tier_scope.py
"""
from __future__ import annotations

import base64
import json
import os
import secrets
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from eth_account import Account
from eth_account.messages import encode_typed_data

ROOT = Path(__file__).resolve().parent.parent
PORT = int(os.environ.get("X402NEG_TIER_PORT", "8769"))
BASE = f"http://127.0.0.1:{PORT}"

RESOURCE_URL = "https://api.example.com/v1/text/extract"
SCHEME = "exact"
NETWORK = "eip155:8453"
ASSET = "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913"
PAY_TO = "0x209693Bc6afc0C5328bA36FaF03C514EF312287C"

LADDER = "20:7000"
SETTLE_CALLS = 20
SMALL_CALLS = 5
SMALL_UNIT = "7000"

OFFER_TYPES = {
    "NegotiationOffer": [
        {"name": "version", "type": "uint256"},
        {"name": "resourceUrl", "type": "string"},
        {"name": "scheme", "type": "string"},
        {"name": "network", "type": "string"},
        {"name": "asset", "type": "string"},
        {"name": "payTo", "type": "string"},
        {"name": "buyer", "type": "address"},
        {"name": "calls", "type": "uint256"},
        {"name": "unitAmount", "type": "string"},
        {"name": "expiresAt", "type": "uint256"},
        {"name": "nonce", "type": "bytes32"},
    ],
}

results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    results.append((name, ok, detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f"  — {detail}" if detail else ""))
    return ok


def http(method: str, path: str, body: dict | None = None, headers: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read() or b"{}"), dict(r.headers)
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw or b"{}"), dict(e.headers)
        except json.JSONDecodeError:
            return e.code, {"_raw": raw.decode(errors="replace")}, dict(e.headers)


def make_offer(account, calls: int, unit: str, *, ttl: int = 120) -> dict:
    payload = {
        "version": 1,
        "resourceUrl": RESOURCE_URL,
        "scheme": SCHEME,
        "network": NETWORK,
        "asset": ASSET,
        "payTo": PAY_TO,
        "buyer": account.address,
        "calls": calls,
        "unitAmount": str(unit),
        "expiresAt": int(time.time()) + ttl,
        "nonce": "0x" + secrets.token_hex(32),
    }
    signed = Account.sign_typed_data(
        account.key,
        domain_data={"name": "x402 negotiation", "version": "1", "chainId": 1},
        message_types=OFFER_TYPES,
        message_data=payload,
    )
    return {"format": "eip712", "payload": payload, "signature": signed.signature.to_0x_hex()}


def make_payment(account, amount: int) -> str:
    auth = {
        "from": account.address,
        "to": PAY_TO,
        "value": int(amount),
        "validAfter": 0,
        "validBefore": int(time.time()) + 300,
        "nonce": "0x" + secrets.token_hex(32),
    }
    signed = Account.sign_typed_data(
        account.key,
        domain_data={"name": "USD Coin", "version": "2", "chainId": 8453, "verifyingContract": ASSET},
        message_types={
            "TransferWithAuthorization": [
                {"name": "from", "type": "address"},
                {"name": "to", "type": "address"},
                {"name": "value", "type": "uint256"},
                {"name": "validAfter", "type": "uint256"},
                {"name": "validBefore", "type": "uint256"},
                {"name": "nonce", "type": "bytes32"},
            ],
        },
        message_data=auth,
    )
    doc = {
        "x402Version": 2,
        "scheme": SCHEME,
        "network": NETWORK,
        "payload": {"signature": signed.signature.to_0x_hex(), "to": PAY_TO, "authorization": auth},
    }
    return base64.b64encode(json.dumps(doc).encode()).decode()


def price_of(decision: dict):
    """The unit price the server actually settled on for a decision."""
    if decision.get("decision") == "ACCEPT":
        return decision.get("agreement", {}).get("unitAmount")
    return decision.get("counter", {}).get("unitAmount")


def run_scope(scope: str) -> dict:
    """Start a server in the given tier scope and observe the two buyers."""
    env = dict(os.environ, PYTHONUNBUFFERED="1",
               X402NEG_TIER_SCOPE=scope,
               X402NEG_TIER_WINDOW="86400",
               X402NEG_TIERS=LADDER,
               X402NEG_MIN_CALLS="1")
    proc = subprocess.Popen(
        [sys.executable, str(ROOT / "reference" / "server.py"), "--port", str(PORT)],
        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, env=env,
    )
    try:
        for _ in range(100):
            try:
                if http("GET", "/health")[0] == 200:
                    break
            except Exception:  # noqa: BLE001 - still booting
                time.sleep(0.1)
        else:
            raise RuntimeError("server failed to start")

        st, challenge, _ = http("GET", "/v1/text/extract")
        info = challenge.get("extensions", {}).get("negotiation", {}).get("info", {})

        # Buyer A: buy a 25-call block at the tier price, then settle calls in it.
        a = Account.create()
        st, dec_a, _ = http("POST", "/v1/negotiate", make_offer(a, calls=SETTLE_CALLS + 5, unit="7000"))
        agree_a = dec_a.get("agreement", {})
        if not agree_a:
            return {"info": info, "error": f"buyer A could not negotiate: {dec_a}"}

        settled = 0
        for _ in range(SETTLE_CALLS):
            # A distinct payment per call: each settlement has its own nonce.
            pay = make_payment(a, int(agree_a["unitAmount"]))
            st, _b, _ = http("POST", "/v1/text/extract", {"input": "d"},
                             {"PAYMENT-SIGNATURE": pay,
                              "X402-Negotiation-Id": agree_a["agreementId"]})
            if st == 200:
                settled += 1
            else:
                break

        # Buyer A now makes a SMALL offer. Which tier applies reveals the scope.
        st, dec_small_a, _ = http("POST", "/v1/negotiate", make_offer(a, calls=SMALL_CALLS, unit=SMALL_UNIT))
        small_a = price_of(dec_small_a)

        # Buyer B: fresh buyer, same offer, never settled anything.
        b = Account.create()
        st, dec_small_b, _ = http("POST", "/v1/negotiate", make_offer(b, calls=SMALL_CALLS, unit=SMALL_UNIT))
        small_b = price_of(dec_small_b)

        return {"info": info, "settled": settled, "small_a": small_a, "small_b": small_b,
                "decision_a": dec_small_a.get("decision"), "decision_b": dec_small_b.get("decision")}
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


def main() -> int:
    # --- cumulative scope ---
    cum = run_scope("cumulative")
    check("cumulative scope advertises tierScope=cumulative",
          cum["info"].get("tierScope") == "cumulative", f"tierScope={cum['info'].get('tierScope')}")
    check("cumulative scope advertises an accounting window",
          isinstance(cum["info"].get("tierWindow"), int), f"tierWindow={cum['info'].get('tierWindow')}")
    check("buyer A settled calls in the window", cum.get("settled") == SETTLE_CALLS,
          f"settled={cum.get('settled')} (expected {SETTLE_CALLS})")
    check("cumulative scope prices buyer A's small offer using its settled history",
          cum.get("decision_a") == "ACCEPT" and int(cum.get("small_a") or 0) == 7000,
          f"buyerA({SMALL_CALLS} calls, {cum.get('settled')} settled) -> "
          f"{cum.get('decision_a')} @ {cum.get('small_a')} (expected ACCEPT @ 7000)")
    check("cumulative scope does not leak buyer A's volume to buyer B",
          cum.get("decision_b") == "COUNTER_OFFER",
          f"buyerB -> {cum.get('decision_b')} @ {cum.get('small_b')} (expected COUNTER_OFFER)")

    # --- commitment scope ---
    com = run_scope("commitment")
    check("commitment scope advertises tierScope=commitment",
          com["info"].get("tierScope") == "commitment", f"tierScope={com['info'].get('tierScope')}")
    check("commitment scope advertises no accounting window",
          "tierWindow" not in com["info"], f"tierWindow={com['info'].get('tierWindow')}")
    check("commitment scope ignores settled history (A and B treated identically)",
          com.get("decision_a") == com.get("decision_b")
          and com.get("small_a") == com.get("small_b"),
          f"buyerA -> {com.get('decision_a')} @ {com.get('small_a')}, "
          f"buyerB -> {com.get('decision_b')} @ {com.get('small_b')}")
    check("commitment scope prices a small offer with no tier (list price)",
          com.get("decision_b") == "COUNTER_OFFER" and int(com.get("small_b") or 0) > 7000,
          f"buyerB -> {com.get('decision_b')} @ {com.get('small_b')} (expected a counter above 7000)")

    passed = sum(1 for _, ok, _ in results if ok)
    total = len(results)
    print(f"\n{passed}/{total} checks passed")
    if passed != total:
        print("\nfailures:")
        for name, ok, detail in results:
            if not ok:
                print(f"  - {name} {detail}")
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
