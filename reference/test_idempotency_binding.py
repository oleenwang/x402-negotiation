#!/usr/bin/env python3
"""Regression test for upstream defect #4 (2026-12-16 review on x402#4710).

Defect 4 — the `payment-identifier` idempotency fast path was a bearer door.

Before the fix, `reference/server.py` evaluated the idempotency lookup BEFORE
`verify_payment`:

    pay_id = self.headers.get("X402-PAYMENT-IDENTIFIER")
    if pay_id:
        with LOCK:
            prior = PAYMENT_IDENTIFIERS.get(pay_id)
        if prior is not None:
            if prior["amount"] != amount:
                return self._send(409, ...)
            return self._send(200, prior["response"])   # <-- no signature check

The cached response was therefore handed to anybody who knew the
`payment-identifier` value and the amount, with no authorization signature at
all. That is the same class of gap as defect #1 (the quote id was a bearer
capability): the settlement result was a capability, not a per-payer right.

The fix binds the idempotency record to the payer that produced it:
the record carries `payer`, and the cached response is only returned when the
signer recovered from the presented payment signature matches that payer.

Negative tests (these are the ones that fail on the old implementation):

  A. A different buyer replaying the identifier with a FRESH, validly signed
     authorization of the same amount must NOT receive the cached 200.
  B. A request with the identifier and a garbage/unverifiable signature must
     NOT receive the cached 200.
  C. The legitimate payer retrying with the SAME authorization still receives
     the original result (the property the extension actually promises).

Run: python reference/test_idempotency_binding.py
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
PORT = int(os.environ.get("X402NEG_IDEM_PORT", "8793"))
BASE = f"http://127.0.0.1:{PORT}"

RESOURCE_URL = "https://api.example.com/v1/text/extract"
SCHEME = "exact"
NETWORK = "eip155:8453"
ASSET = "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913"
PAY_TO = "0x209693Bc6afc0C5328bA36FaF03C514EF312287C"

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
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status, json.loads(r.read() or b"{}"), dict(r.headers)
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw or b"{}"), dict(e.headers)
        except json.JSONDecodeError:
            return e.code, {"_raw": raw.decode(errors="replace")}, dict(e.headers)


def make_offer(account, calls: int = 5000, unit: str = "9000", ttl: int = 120) -> dict:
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


def negotiate(account, calls: int = 5000, unit: str = "9000") -> tuple[str, str]:
    st, dec, _ = http("POST", "/v1/negotiate", make_offer(account, calls, unit))
    if dec.get("decision") != "ACCEPT":
        raise RuntimeError(f"negotiation failed: HTTP {st} {dec}")
    agr = dec["agreement"]
    return agr["agreementId"], agr["unitAmount"]


def main() -> int:
    proc = subprocess.Popen(
        [sys.executable, str(ROOT / "reference" / "server.py"), "--port", str(PORT)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        env=dict(os.environ, PYTHONUNBUFFERED="1"),
    )
    try:
        for _ in range(100):
            try:
                if http("GET", "/health")[0] == 200:
                    break
            except Exception:  # noqa: BLE001 - server still booting
                time.sleep(0.1)
        else:
            print("server failed to start")
            return 1

        # ------------------------------------------------------------------
        # Setup: buyer A settles once under a payment-identifier.
        # ------------------------------------------------------------------
        buyer_a = Account.create()
        agree_a, unit_a = negotiate(buyer_a)
        amount_a = int(unit_a)
        pay_a = make_payment(buyer_a, amount_a)
        pay_id = "idem-binding-probe-001"

        st_a, body_a, _ = http("POST", "/v1/text/extract", {"input": "doc"}, {
            "PAYMENT-SIGNATURE": pay_a,
            "X402-Negotiation-Id": agree_a,
            "X402-PAYMENT-IDENTIFIER": pay_id,
        })
        check("buyer A settles under the payment-identifier",
              st_a == 200 and body_a.get("paid", {}).get("payer"),
              f"HTTP {st_a} {body_a.get('error')}")

        # ------------------------------------------------------------------
        # A. Another buyer replays the identifier with a fresh, VALID signature
        #    of the same amount. Must not get the cached 200.
        # ------------------------------------------------------------------
        buyer_b = Account.create()
        pay_b = make_payment(buyer_b, amount_a)
        st_b, body_b, _ = http("POST", "/v1/text/extract", {"input": "doc"}, {
            "PAYMENT-SIGNATURE": pay_b,
            "X402-Negotiation-Id": agree_a,
            "X402-PAYMENT-IDENTIFIER": pay_id,
        })
        check("A. a different payer replaying the identifier is refused, not served the cached 200",
              st_b != 200,
              f"HTTP {st_b} code={body_b.get('error', {}).get('code')}")
        check("A. the refused replay is a 4xx with a protocol error code",
              st_b in (402, 409) and bool(body_b.get("error", {}).get("code")),
              f"HTTP {st_b} {json.dumps(body_b)[:200]}")

        # ------------------------------------------------------------------
        # B. The identifier plus a garbage signature must not unlock the cache.
        # ------------------------------------------------------------------
        st_c, body_c, _ = http("POST", "/v1/text/extract", {"input": "doc"}, {
            "PAYMENT-SIGNATURE": base64.b64encode(b"not-a-payment").decode(),
            "X402-Negotiation-Id": agree_a,
            "X402-PAYMENT-IDENTIFIER": pay_id,
        })
        check("B. an unverifiable signature with a known identifier is refused, not served the cached 200",
              st_c != 200,
              f"HTTP {st_c} code={body_c.get('error', {}).get('code')}")

        # ------------------------------------------------------------------
        # C. The legitimate payer retrying with the SAME authorization still
        #    receives the original result. This is the property the extension
        #    promises, and the fix must not break it.
        # ------------------------------------------------------------------
        st_d, body_d, _ = http("POST", "/v1/text/extract", {"input": "doc"}, {
            "PAYMENT-SIGNATURE": pay_a,
            "X402-Negotiation-Id": agree_a,
            "X402-PAYMENT-IDENTIFIER": pay_id,
        })
        check("C. the legitimate payer retry still returns the original result",
              st_d == 200 and body_d.get("paid", {}).get("payer", "").lower() == buyer_a.address.lower(),
              f"HTTP {st_d} {json.dumps(body_d.get('error'))}")
        check("C. the legitimate retry consumes no additional call",
              body_d.get("negotiation", {}).get("callsRemaining")
              == body_a.get("negotiation", {}).get("callsRemaining"),
              f"before={body_a.get('negotiation', {}).get('callsRemaining')} "
              f"after={body_d.get('negotiation', {}).get('callsRemaining')}")

        # ------------------------------------------------------------------
        # D. The refused replays must not have consumed calls or created a
        #    second idempotency record for the identifier.
        # ------------------------------------------------------------------
        st_e, body_e, _ = http("GET", "/v1/text/extract", headers={"X402-Negotiation-Id": agree_a})
        remaining = body_e.get("extensions", {}).get("negotiation", {}).get("info", {}).get("callsRemaining")
        check("D. refused replays consumed no calls",
              remaining == body_a.get("negotiation", {}).get("callsRemaining"),
              f"remaining={remaining}")

    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()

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
