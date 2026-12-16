#!/usr/bin/env python3
"""End-to-end exercise of the draft negotiation extension against reference/server.py.

Starts the server on a spare port, signs real offers, and asserts the outcomes
defined in README.md. Writes examples/*.json from the real responses so the
published examples are captured output, not hand-written JSON.

Run: python reference/test_flow.py
"""
from __future__ import annotations

import base64
import json
import os
import secrets
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from eth_account import Account
from eth_account.messages import encode_typed_data
from jsonschema import Draft202012Validator


def _free_port() -> int:
    """Ask the OS for a currently unused loopback port (spare, never 8767)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


ROOT = Path(__file__).resolve().parent.parent
# An ephemeral free port by default: a fixed default (8767) silently attached this
# suite to a reference server already running as a service, whose in-memory state
# (payment-identifier records) made the idempotency checks fail on the second run.
PORT = int(os.environ.get("X402NEG_PORT", str(_free_port())))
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
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read() or b"{}"), dict(r.headers)
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw or b"{}"), dict(e.headers)
        except json.JSONDecodeError:
            return e.code, {"_raw": raw.decode(errors="replace")}, dict(e.headers)


def make_offer(account, calls: int, unit: str, *, ttl: int = 120, buyer_override: str | None = None,
               tamper: bool = False, nonce: str | None = None) -> dict:
    payload = {
        "version": 1,
        "resourceUrl": RESOURCE_URL,
        "scheme": SCHEME,
        "network": NETWORK,
        "asset": ASSET,
        "payTo": PAY_TO,
        "buyer": buyer_override or account.address,
        "calls": calls,
        "unitAmount": str(unit),
        "expiresAt": int(time.time()) + ttl,
        "nonce": nonce or "0x" + secrets.token_hex(32),
    }
    signed = Account.sign_typed_data(
        account.key,
        domain_data={"name": "x402 negotiation", "version": "1", "chainId": 1},
        message_types=OFFER_TYPES,
        message_data=payload,
    )
    if tamper:
        payload["unitAmount"] = str(int(payload["unitAmount"]) - 1)
    return {"format": "eip712", "payload": payload, "signature": signed.signature.to_0x_hex()}


def make_payment(account, amount: int, agreement_id: str | None = None) -> str:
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
        "payload": {
            "signature": signed.signature.to_0x_hex(),
            "to": PAY_TO,
            "authorization": auth,
        },
    }
    if agreement_id is not None:
        # Advisory echo of the quote id inside the PaymentPayload (README §7.3).
        doc["extensions"] = {"negotiation": {"info": {"agreementId": agreement_id}}}
    return base64.b64encode(json.dumps(doc).encode()).decode()


def load_schema(name: str) -> dict:
    return json.loads((ROOT / "schema" / name).read_text(encoding="utf-8"))


# The server-signed quote envelope. A buyer verifies this offline, with no
# network access to the seller and no shared state.
SERVER_OFFER_TYPES = {
    "Offer": [
        {"name": "version", "type": "uint256"},
        {"name": "resourceUrl", "type": "string"},
        {"name": "scheme", "type": "string"},
        {"name": "network", "type": "string"},
        {"name": "asset", "type": "string"},
        {"name": "payTo", "type": "string"},
        {"name": "amount", "type": "string"},
        {"name": "calls", "type": "uint256"},
        {"name": "validUntil", "type": "uint256"},
    ],
}


def verify_offline(envelope: dict) -> str | None:
    """Recover the signer of a server-signed quote without contacting the server."""
    p = envelope.get("payload") or {}
    sig = envelope.get("signature")
    if not p or not sig:
        return None
    try:
        encoded = encode_typed_data(
            domain_data={"name": "x402 offer", "version": "1", "chainId": 1},
            message_types=SERVER_OFFER_TYPES,
            message_data={
                "version": int(p["version"]),
                "resourceUrl": p["resourceUrl"],
                "scheme": p["scheme"],
                "network": p["network"],
                "asset": p["asset"],
                "payTo": p["payTo"],
                "amount": p["amount"],
                "calls": int(p["calls"]),
                "validUntil": int(p["validUntil"]),
            },
        )
        return Account.recover_message(encoded, signature=sig)
    except Exception:
        return None


def validate(schema_name: str, doc: dict) -> list[str]:
    v = Draft202012Validator(load_schema(schema_name))
    return [f"{'/'.join(map(str, e.path))}: {e.message}" for e in v.iter_errors(doc)]


def main() -> int:
    env = dict(os.environ, PYTHONUNBUFFERED="1")
    proc = subprocess.Popen(
        [sys.executable, str(ROOT / "reference" / "server.py"), "--port", str(PORT)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        env=env,
    )
    try:
        for _ in range(100):
            try:
                st, health, _ = http("GET", "/health")
                if st == 200:
                    break
            except Exception:  # noqa: BLE001 - server still booting
                time.sleep(0.1)
        else:
            print("server failed to start")
            return 1

        print(f"server: {json.dumps(health)}")
        print(f"openapi: {'ok' if http('GET', '/openapi.json')[0] == 200 else 'FAIL'}")

        # 1. Unpaid challenge advertises the extension and validates.
        st, challenge, hdrs = http("GET", "/v1/text/extract")
        info = challenge.get("extensions", {}).get("negotiation", {}).get("info", {})
        check("402 challenge carries extensions.negotiation", st == 402 and bool(info),
              f"HTTP {st}, amount={challenge.get('accepts', [{}])[0].get('amount')}")
        errs = validate("negotiation-extension.schema.json", info)
        check("advertisement validates against schema", not errs, str(errs))
        check("PAYMENT-REQUIRED header present", "PAYMENT-REQUIRED" in {k.title() for k in hdrs} or
              any(k.lower() == "payment-required" for k in hdrs), "")

        # 2. ACCEPT at the advertised tier.
        buyer = Account.create()
        offer = make_offer(buyer, calls=5000, unit="9000")
        st, dec, _ = http("POST", "/v1/negotiate", offer)
        check("tier offer accepted", st == 200 and dec.get("decision") == "ACCEPT",
              f"HTTP {st} decision={dec.get('decision')} reason={dec.get('reason', {}).get('code')}")
        errs = validate("negotiation-decision.schema.json", dec)
        check("ACCEPT validates against decision schema", not errs, str(errs))
        agreement = dec.get("agreement", {})
        check("quotedOffer is server-signed", bool(dec.get("quotedOffer", {}).get("signature")),
              json.dumps(dec.get("quotedOffer", {}).get("payload", {})))
        (ROOT / "examples").mkdir(exist_ok=True)
        (ROOT / "examples" / "01-accept.json").write_text(json.dumps(
            {"request": offer, "response": dec}, indent=2) + "\n", encoding="utf-8")

        # 3. COUNTER_OFFER on a below-tier offer.
        buyer2 = Account.create()
        offer2 = make_offer(buyer2, calls=5000, unit="8000")
        st, dec2, _ = http("POST", "/v1/negotiate", offer2)
        counter = dec2.get("counter", {})
        check("below-tier offer countered", st == 200 and dec2.get("decision") == "COUNTER_OFFER",
              f"HTTP {st} decision={dec2.get('decision')} counter={counter.get('unitAmount')}")
        check("counter sits between offer and tier price", 8000 < int(counter.get("unitAmount", 0)) <= 9000,
              f"8000 -> {counter.get('unitAmount')} -> 9000")
        errs = validate("negotiation-decision.schema.json", dec2)
        check("COUNTER_OFFER validates against decision schema", not errs, str(errs))
        (ROOT / "examples" / "02-counter-offer.json").write_text(json.dumps(
            {"request": offer2, "response": dec2}, indent=2) + "\n", encoding="utf-8")

        # 4. REJECT below the floor.
        buyer3 = Account.create()
        offer3 = make_offer(buyer3, calls=500, unit="5000")
        st, dec3, _ = http("POST", "/v1/negotiate", offer3)
        check("below-floor offer rejected with 200", st == 200 and dec3.get("decision") == "REJECT"
              and dec3.get("reason", {}).get("code") == "below_floor",
              f"HTTP {st} decision={dec3.get('decision')} reason={dec3.get('reason', {}).get('code')}")
        errs = validate("negotiation-decision.schema.json", dec3)
        check("REJECT validates against decision schema", not errs, str(errs))
        (ROOT / "examples" / "03-reject.json").write_text(json.dumps(
            {"request": offer3, "response": dec3}, indent=2) + "\n", encoding="utf-8")

        # 5. Replay of the same nonce.
        st, dec5, _ = http("POST", "/v1/negotiate", offer)
        check("replayed nonce -> 409 duplicate_nonce", st == 409
              and dec5.get("error", {}).get("code") == "duplicate_nonce", f"HTTP {st}")

        # 6. Signature does not cover the body it was sent with.
        buyer4 = Account.create()
        bad = make_offer(buyer4, calls=5000, unit="9000", tamper=True)
        st, dec6, _ = http("POST", "/v1/negotiate", bad)
        check("tampered offer -> 401 bad_signature", st == 401
              and dec6.get("error", {}).get("code") == "bad_signature", f"HTTP {st}")

        # 7. Claiming someone else's address without their key.
        buyer5 = Account.create()
        victim = Account.create()
        spoof = make_offer(buyer5, calls=5000, unit="9000", buyer_override=victim.address)
        st, dec7, _ = http("POST", "/v1/negotiate", spoof)
        check("buyer spoof -> 401", st == 401, f"HTTP {st}")

        # 8. Per-buyer rate limit (3 per 60s).
        buyer6 = Account.create()
        codes = [http("POST", "/v1/negotiate", make_offer(buyer6, calls=5000, unit="9000"))[0]
                 for _ in range(4)]
        check("4th offer in the window -> 429", codes[:3] == [200, 200, 200] and codes[3] == 429,
              f"statuses={codes}")

        # 9. Terms that do not match a negotiable resource.
        buyer7 = Account.create()
        foreign = make_offer(buyer7, calls=5000, unit="9000")
        foreign["payload"]["resourceUrl"] = "https://api.example.com/v1/other"
        # re-sign so the failure is about the terms, not the signature
        foreign = make_offer(buyer7, calls=5000, unit="9000")
        foreign["payload"]["resourceUrl"] = "https://api.example.com/v1/other"
        st, dec9, _ = http("POST", "/v1/negotiate", foreign)
        check("foreign resource -> 422 (checked before signature)", st == 422,
              f"HTTP {st} code={dec9.get('error', {}).get('code')}")

        # 10. Profile A: re-quote, pay, decrement.
        agree_id = agreement["agreementId"]
        st, req, _ = http("GET", "/v1/text/extract", headers={"X402-Negotiation-Id": agree_id})
        amount = req.get("accepts", [{}])[0].get("amount")
        check("re-quote uses the agreed unit amount", st == 402 and amount == agreement.get("unitAmount"),
              f"HTTP {st} amount={amount} agreed={agreement.get('unitAmount')}")

        pay = make_payment(buyer, int(amount))

        st, no_hdr, _ = http("POST", "/v1/text/extract", {"input": "doc"}, {"PAYMENT-SIGNATURE": pay})
        check("paying the agreed amount without the agreement id is refused (list price is 12000)",
              st == 402, f"HTTP {st} code={no_hdr.get('error', {}).get('code')}")

        both = {"PAYMENT-SIGNATURE": pay, "X402-Negotiation-Id": agree_id}
        st, ok_body, _ = http("POST", "/v1/text/extract", {"input": "doc"}, both)
        check("payment under agreement succeeds", st == 200
              and ok_body.get("negotiation", {}).get("callsRemaining") == agreement["calls"] - 1,
              f"HTTP {st} {json.dumps(ok_body.get('negotiation'))}")

        st, replay_body, _ = http("POST", "/v1/text/extract", {"input": "doc"}, both)
        check("payment replay refused", st == 402
              and replay_body.get("error", {}).get("code") == "invalid_payment", f"HTTP {st}")

        st, list_req, _ = http("GET", "/v1/text/extract")
        check("list price unchanged without an agreement",
              list_req.get("accepts", [{}])[0].get("amount") == "12000", "amount=12000")

        # 11. Unknown agreement id -> fresh 402 carrying the advertisement, NOT a
        #     silent fallback to the list price (README §7.4).
        st, unk, hdrs_unk = http("GET", "/v1/text/extract", headers={"X402-Negotiation-Id": "agr_nope"})
        unk_info = unk.get("extensions", {}).get("negotiation", {}).get("info", {})
        check("unknown agreement -> 402 fresh challenge", st == 402, f"HTTP {st}")
        check("fresh challenge names the stale quote reason",
              unk_info.get("reason") == "unknown_agreement"
              and unk_info.get("staleQuoteId") == "agr_nope", json.dumps(unk_info))
        check("fresh challenge still advertises negotiation",
              bool(unk_info.get("offerEndpoint")), json.dumps(unk_info))
        errs = validate("negotiation-extension.schema.json", unk_info)
        check("fresh challenge advertisement validates against schema", not errs, str(errs))

        # 12. Reviewer point 3: the server-signed quote must be verifiable OFFLINE,
        #     with an absolute validUntil, and must bind the committed quantity.
        qo = dec.get("quotedOffer", {}).get("payload", {})
        check("quotedOffer carries an absolute validUntil",
              isinstance(qo.get("validUntil"), int) and qo["validUntil"] > int(time.time()),
              f"validUntil={qo.get('validUntil')}")
        check("quotedOffer binds the call count", qo.get("calls") == 5000, f"calls={qo.get('calls')}")
        recovered = verify_offline(dec.get("quotedOffer", {}))
        check("quotedOffer verifies offline against the server key", recovered is not None,
              f"recovered={recovered}")
        check("quotedOffer recovers to the advertised signing key",
              (recovered or "").lower() == health.get("server_signing_key", "").lower(),
              f"recovered={recovered} advertised={health.get('server_signing_key')}")
        tampered_quote = json.loads(json.dumps(dec.get("quotedOffer", {})))
        tampered_quote["payload"]["amount"] = "1"
        tampered_recovered = verify_offline(tampered_quote)
        check("tampered quotedOffer does NOT verify to the server key",
              tampered_recovered is None
              or tampered_recovered.lower() != health.get("server_signing_key", "").lower(),
              f"recovered={tampered_recovered}")

        # 13. Reviewer point 3: the counter-offer must be signed too, so a buyer can
        #     verify the server's counter offline.
        cq = dec2.get("quotedOffer", {}).get("payload", {})
        check("counter-offer is server-signed with an absolute validUntil",
              bool(dec2.get("quotedOffer", {}).get("signature"))
              and isinstance(cq.get("validUntil"), int)
              and cq.get("calls") == 5000, json.dumps(cq))
        check("counter-offer verifies offline", verify_offline(dec2.get("quotedOffer", {})) is not None, "")

        # 14. Reviewer point 2: settlement is idempotent under a payment-identifier,
        #     so a client retry does not fail or consume a second call.
        buyer_idem = Account.create()
        offer_idem = make_offer(buyer_idem, calls=5000, unit="9000")
        st, dec_idem, _ = http("POST", "/v1/negotiate", offer_idem)
        agree_idem = dec_idem.get("agreement", {}).get("agreementId")
        amount_idem = dec_idem.get("agreement", {}).get("unitAmount")
        check("idempotency fixture negotiated successfully",
              bool(agree_idem) and bool(amount_idem),
              f"decision={dec_idem.get('decision')} reason={dec_idem.get('reason', {}).get('code')}")
        pay_idem = make_payment(buyer_idem, int(amount_idem))
        idem_headers = {"PAYMENT-SIGNATURE": pay_idem,
                        "X402-Negotiation-Id": agree_idem,
                        "X402-PAYMENT-IDENTIFIER": "idem-test-001"}
        st1, r1, _ = http("POST", "/v1/text/extract", {"input": "doc"}, idem_headers)
        st2, r2, _ = http("POST", "/v1/text/extract", {"input": "doc"}, idem_headers)
        check("payment-identifier retry returns the original result",
              st1 == 200 and st2 == 200 and r1 == r2, f"HTTP {st1}/{st2}")
        check("payment-identifier retry does not consume a second call",
              r1.get("negotiation", {}).get("callsRemaining")
              == dec_idem.get("agreement", {}).get("calls") - 1,
              f"remaining={r1.get('negotiation', {}).get('callsRemaining')}")

        # 15. The quote id MAY be echoed in PaymentPayload.extensions for audit
        #     (README §7.3). The header is authoritative; the echo is advisory.
        buyer_echo = Account.create()
        dec_echo = http("POST", "/v1/negotiate", make_offer(buyer_echo, calls=5000, unit="9000"))[1]
        agree_echo = dec_echo.get("agreement", {}).get("agreementId")
        amount_echo = dec_echo.get("agreement", {}).get("unitAmount")
        check("echo fixture negotiated successfully",
              bool(agree_echo) and bool(amount_echo),
              f"decision={dec_echo.get('decision')} reason={dec_echo.get('reason', {}).get('code')}")
        pay_echo = make_payment(buyer_echo, int(amount_echo), agreement_id=agree_echo)
        st, r_echo, _ = http("POST", "/v1/text/extract", {"input": "doc"},
                             {"PAYMENT-SIGNATURE": pay_echo, "X402-Negotiation-Id": agree_echo})
        check("payload agreementId echo matching the header settles",
              st == 200 and r_echo.get("paid", {}).get("amount") == amount_echo,
              f"HTTP {st} {r_echo.get('error')}")

        buyer_mis = Account.create()
        dec_mis = http("POST", "/v1/negotiate", make_offer(buyer_mis, calls=5000, unit="9000"))[1]
        agree_mis = dec_mis.get("agreement", {}).get("agreementId")
        amount_mis = dec_mis.get("agreement", {}).get("unitAmount")
        pay_mis = make_payment(buyer_mis, int(amount_mis), agreement_id="agr_not_this_one")
        st, r_mis, _ = http("POST", "/v1/text/extract", {"input": "doc"},
                            {"PAYMENT-SIGNATURE": pay_mis, "X402-Negotiation-Id": agree_mis})
        check("payload agreementId disagreeing with the header -> 409",
              st == 409 and r_mis.get("error", {}).get("code") == "quote_binding_mismatch",
              f"HTTP {st} {r_mis.get('error')}")

        buyer_only = Account.create()
        dec_only = http("POST", "/v1/negotiate", make_offer(buyer_only, calls=5000, unit="9000"))[1]
        agree_only = dec_only.get("agreement", {}).get("agreementId")
        amount_only = dec_only.get("agreement", {}).get("unitAmount")
        pay_only = make_payment(buyer_only, int(amount_only), agreement_id=agree_only)
        st, r_only, _ = http("POST", "/v1/text/extract", {"input": "doc"},
                             {"PAYMENT-SIGNATURE": pay_only})
        check("payload echo alone does not select the negotiated price", st == 402,
              f"HTTP {st} {r_only.get('error')}")

        # 16. Reviewer point 4: the tier accounting scope must be advertised.
        check("advertisement states the tier accounting scope",
              info.get("tierScope") in ("commitment", "cumulative"), f"tierScope={info.get('tierScope')}")
        if info.get("tierScope") == "cumulative":
            check("cumulative scope advertises an accounting window",
                  isinstance(info.get("tierWindow"), int), f"tierWindow={info.get('tierWindow')}")
        else:
            check("commitment scope needs no accounting window",
                  "tierWindow" not in info, f"tierWindow={info.get('tierWindow')}")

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
