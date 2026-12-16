#!/usr/bin/env python3
"""Reference implementation of the x402 `negotiation` extension (draft v0.1).

Scope: the negotiation layer only. It does NOT settle anything onchain — the
EIP-3009 authorization in PAYMENT-SIGNATURE is verified cryptographically and
then dropped. That is deliberate: this file exists to prove the *pricing* flow,
not to be a facilitator.

Run:  python reference/server.py --port 8767
Test: python reference/test_flow.py
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import secrets
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from eth_account import Account
from eth_account.messages import encode_typed_data

ROOT = Path(__file__).resolve().parent.parent

# --- demo terms ------------------------------------------------------------
RESOURCE_URL = "https://api.example.com/v1/text/extract"
SCHEME = "exact"
NETWORK = "eip155:8453"
ASSET = "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913"
PAY_TO = "0x209693Bc6afc0C5328bA36FaF03C514EF312287C"
LIST_AMOUNT = 12000
FLOOR = 6000
MIN_CALLS = int(os.environ.get("X402NEG_MIN_CALLS", "100"))
MAX_CALLS = 100000
EXPIRES_IN = 300
# Tier ladder, as "minCalls:unitAmount" pairs, comma separated. Configurable so
# the accounting-window behaviour can be exercised with a small ladder.
TIERS = tuple(
    (int(part.split(":")[0]), int(part.split(":")[1]))
    for part in os.environ.get("X402NEG_TIERS", "1000:9000,10000:7000").split(",")
)
# Tier accounting mode. "commitment" (default): a tier is unlocked by the `calls`
# the buyer commits to in this offer. "cumulative": a tier is unlocked by the buyer's
# SETTLED calls inside the accounting window, plus the calls committed by this offer.
# See README §4.4 — the mode must be advertised, otherwise the tier is a marketing number.
TIER_SCOPE = os.environ.get("X402NEG_TIER_SCOPE", "commitment")
TIER_WINDOW = int(os.environ.get("X402NEG_TIER_WINDOW", "86400"))
# Production advertisement MUST be https (see schema). The local demo still serves
# plain http, so the advertised URL is decoupled from the listen address.
PUBLIC_BASE = os.environ.get("X402NEG_PUBLIC_BASE", "https://api.example.com")
MAX_OFFER_TTL = 300
RATE_LIMIT_OFFERS = 3      # per buyer per window
RATE_LIMIT_WINDOW = 60.0

NEGOTIATION_DOMAIN = {"name": "x402 negotiation", "version": "1", "chainId": 1}
# NOTE: EIP712Domain is supplied via domain_data; passing it again inside
# message_types makes primary-type inference ambiguous.
NEGOTIATION_TYPES = {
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

# --- state (process-local, as the spec allows) -----------------------------
LOCK = threading.Lock()
SEEN_NONCES: dict[tuple[str, str], float] = {}
OFFER_LOG: dict[str, list[float]] = {}
AGREEMENTS: dict[str, dict] = {}
USED_PAYMENT_NONCES: set[str] = set()
# Settlement idempotency: a retry of the SAME logical settlement (same
# payment-identifier) must not be rejected as a replay, and must not consume a
# second call from the agreement. See README §7.5.
PAYMENT_IDENTIFIERS: dict[str, dict] = {}
# Settled (not merely committed) calls per buyer, for cumulative tier scope.
# Each entry is a (timestamp, calls) pair so the accounting window can be applied.
SETTLED_CALLS: dict[str, list[tuple[float, int]]] = {}
SERVER_KEY = Account.create()


# --- helpers ---------------------------------------------------------------
def now() -> int:
    return int(time.time())


def settled_calls(buyer: str) -> int:
    """Calls this buyer has actually settled inside the accounting window."""
    cutoff = time.time() - TIER_WINDOW
    with LOCK:
        entries = [c for ts, c in SETTLED_CALLS.get(buyer.lower(), []) if ts >= cutoff]
    return sum(entries)


def tier_price(calls: int) -> tuple[int, str]:
    """Lowest advertised unit price at this volume, and why."""
    applicable = [(m, p) for m, p in TIERS if calls >= m]
    if not applicable:
        return LIST_AMOUNT, "list"
    m, p = max(applicable, key=lambda t: t[0])
    return p, f"tier_{m}"


def effective_volume(buyer: str, offered_calls: int) -> int:
    """Volume used for tier lookup, per the advertised tierScope.

    commitment: only the calls this offer commits to.
    cumulative: the buyer's calls settled in the window, plus this offer's calls.
    """
    if TIER_SCOPE == "cumulative":
        return settled_calls(buyer) + offered_calls
    return offered_calls


def negotiation_info(base: str) -> dict:
    info = {
        "version": 1,
        "offerEndpoint": f"{PUBLIC_BASE}/v1/negotiate",
        "acceptIndex": 0,
        "min": str(FLOOR),
        "volumeTiers": [{"minCalls": m, "unitAmount": str(p)} for m, p in TIERS],
        "expiresIn": EXPIRES_IN,
        "formats": ["eip712"],
        "maxCalls": MAX_CALLS,
    }
    # The tier accounting rule must be visible in the advertisement, otherwise a
    # tier is unenforceable in settlement and becomes a marketing number.
    info["tierScope"] = TIER_SCOPE
    if TIER_SCOPE == "cumulative":
        info["tierWindow"] = TIER_WINDOW
    return info



def payment_required(base: str, amount: int, agreement: dict | None = None) -> dict:
    doc = {
        "x402Version": 2,
        "error": "Payment required",
        "resource": {
            "url": RESOURCE_URL,
            "description": "Structured extraction from one document",
            "mimeType": "application/json",
        },
        "accepts": [
            {
                "scheme": SCHEME,
                "network": NETWORK,
                "amount": str(amount),
                "asset": ASSET,
                "payTo": PAY_TO,
                "maxTimeoutSeconds": 60,
            }
        ],
        "extensions": {
            "negotiation": {
                "info": negotiation_info(base),
                "schema": json.loads(
                    (ROOT / "schema" / "negotiation-extension.schema.json").read_text(encoding="utf-8")
                ),
            }
        },
    }
    if agreement is not None:
        doc["extensions"]["negotiation"]["info"].update(
            {
                "agreementId": agreement["agreementId"],
                "unitAmount": agreement["unitAmount"],
                "callsRemaining": agreement["callsRemaining"],
            }
        )
    return doc


def verify_offer(sig_hex: str, payload: dict) -> str | None:
    msg = {
        "version": int(payload["version"]),
        "resourceUrl": payload["resourceUrl"],
        "scheme": payload["scheme"],
        "network": payload["network"],
        "asset": payload["asset"],
        "payTo": payload["payTo"],
        "buyer": payload["buyer"],
        "calls": int(payload["calls"]),
        "unitAmount": str(payload["unitAmount"]),
        "expiresAt": int(payload["expiresAt"]),
        "nonce": payload["nonce"],
    }
    try:
        encoded = encode_typed_data(
            domain_data=NEGOTIATION_DOMAIN,
            message_types=NEGOTIATION_TYPES,
            message_data=msg,
        )
        return Account.recover_message(encoded, signature=sig_hex)
    except Exception:
        return None


def sign_quoted_offer(payload: dict, amount: str, valid_until: int, calls: int) -> dict:
    """Signed, self-contained terms envelope.

    Uses an absolute `validUntil` (not a relative TTL) so the artifact stays
    verifiable offline, across retries and across processes, without needing to
    trust the verifier's clock offset relative to the issuer. Binds
    resourceUrl/scheme/network/asset/payTo AND the committed call count, so a
    signed quote cannot be replayed against a different merchant entry or
    resource, nor have its quantity altered in flight.
    """
    offer_payload = {
        "version": 1,
        "resourceUrl": payload["resourceUrl"],
        "scheme": payload["scheme"],
        "network": payload["network"],
        "asset": payload["asset"],
        "payTo": payload["payTo"],
        "amount": amount,
        "calls": calls,
        "validUntil": valid_until,
    }
    signed = Account.sign_typed_data(
        SERVER_KEY.key,
        domain_data={"name": "x402 offer", "version": "1", "chainId": 1},
        message_types={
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
        },
        message_data=offer_payload,
    )
    return {
        "format": "eip712",
        "acceptIndex": 0,
        "payload": offer_payload,
        "signature": signed.signature.to_0x_hex(),
    }


OFFER_TYPES = {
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


def verify_server_offer(envelope: dict) -> str | None:
    """Verify a server-signed quote envelope offline.

    Returns the recovered signer address, or None if the envelope does not
    verify. This is what a buyer runs before it treats a counter-offer or an
    accepted quote as binding, and it needs no network access to the seller.
    """
    p = envelope.get("payload") or {}
    sig = envelope.get("signature")
    if not p or not sig:
        return None
    try:
        encoded = encode_typed_data(
            domain_data={"name": "x402 offer", "version": "1", "chainId": 1},
            message_types=OFFER_TYPES,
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


def err(status: int, code: str, message: str, **extra) -> tuple[int, dict]:
    body = {"error": {"code": code, "message": message, **extra}}
    return status, body


# The merchant entry this server serves. A quote id is bound to exactly this
# tuple; redemption verifies every field of the binding, not a subset.
BOUND_FIELDS = ("resourceUrl", "scheme", "network", "asset", "payTo", "acceptIndex")


def served_entry() -> dict:
    """The entry currently being served, as the six bound fields."""
    return {
        "resourceUrl": RESOURCE_URL,
        "scheme": SCHEME,
        "network": NETWORK,
        "asset": ASSET,
        "payTo": PAY_TO,
        "acceptIndex": 0,
    }


def binding_mismatch(bound: dict, entry: dict) -> str | None:
    """Name the first bound field that differs from the entry being served.

    Returns None when the binding matches. Every field in the tuple is
    checked: verifying only `payTo`/`asset`/`network` leaves a quote id
    replayable against another resource or another accept entry of the same
    merchant (README §7.4).
    """
    for field in BOUND_FIELDS:
        if bound.get(field) != entry.get(field):
            return field
    return None


def rate_limited(buyer: str) -> float:
    """Return 0 if allowed, else seconds to wait."""
    t = time.time()
    with LOCK:
        bucket = OFFER_LOG.setdefault(buyer, [])
        bucket[:] = [x for x in bucket if t - x < RATE_LIMIT_WINDOW]
        if len(bucket) >= RATE_LIMIT_OFFERS:
            return max(1.0, RATE_LIMIT_WINDOW - (t - bucket[0]))
        bucket.append(t)
    return 0.0


def decide(payload: dict) -> tuple[int, dict]:
    calls = int(payload["calls"])
    unit = int(payload["unitAmount"])

    if calls < MIN_CALLS:
        return 200, {
            "version": 1,
            "decision": "REJECT",
            "buyer": payload["buyer"],
            "reason": {
                "code": "volume_below_minimum",
                "message": f"minimum negotiable volume is {MIN_CALLS} calls",
                "details": {"calls": calls, "minCalls": MIN_CALLS},
            },
        }
    if calls > MAX_CALLS:
        return 200, {
            "version": 1,
            "decision": "REJECT",
            "buyer": payload["buyer"],
            "reason": {
                "code": "volume_above_maximum",
                "message": f"maximum negotiable volume is {MAX_CALLS} calls",
                "details": {"calls": calls, "maxCalls": MAX_CALLS},
            },
        }
    if unit > LIST_AMOUNT:
        # Client is overpaying, which is a client bug: counter down, never accept.
        return 200, {
            "version": 1,
            "decision": "COUNTER_OFFER",
            "buyer": payload["buyer"],
            "reason": {
                "code": "above_list_price",
                "message": f"{unit} exceeds the list price {LIST_AMOUNT}",
            },
            "counter": {"unitAmount": str(LIST_AMOUNT), "calls": calls, "validUntil": now() + EXPIRES_IN},
        }
    if unit < FLOOR:
        return 200, {
            "version": 1,
            "decision": "REJECT",
            "buyer": payload["buyer"],
            "reason": {
                "code": "below_floor",
                "message": f"{unit} is below the floor {FLOOR}",
                "details": {"floor": str(FLOOR)},
            },
        }

    floor_at_volume, why = tier_price(effective_volume(payload["buyer"], calls))
    if unit >= floor_at_volume:
        agreement = {
            "agreementId": "agr_" + secrets.token_urlsafe(18).replace("-", "").replace("_", "")[:24],
            "resourceUrl": payload["resourceUrl"],
            "scheme": payload["scheme"],
            "network": payload["network"],
            "asset": payload["asset"],
            "payTo": payload["payTo"],
            "buyer": payload["buyer"],
            "unitAmount": str(unit),
            "calls": calls,
            "callsRemaining": calls,
            "validUntil": now() + EXPIRES_IN,
            "binding": "requote",
            # What the quote id is bound to, so it cannot be replayed against a
            # different resource/merchant entry (README §7.4). The binding
            # includes the buyer: a quote id is a capability for ONE buyer, not
            # a bearer token that anyone holding the id may redeem.
            "boundTo": {
                "resourceUrl": payload["resourceUrl"],
                "scheme": payload["scheme"],
                "network": payload["network"],
                "asset": payload["asset"],
                "payTo": payload["payTo"],
                "acceptIndex": 0,
                "buyer": payload["buyer"],
            },
        }
        with LOCK:
            AGREEMENTS[agreement["agreementId"]] = dict(agreement)
        return 200, {
            "version": 1,
            "decision": "ACCEPT",
            "buyer": payload["buyer"],
            "reason": {
                "code": "accepted_at_tier" if why != "list" else "accepted_above_floor",
                "message": f"{unit} per call accepted for {calls} calls",
            },
            "agreement": agreement,
            "quotedOffer": sign_quoted_offer(payload, str(unit), agreement["validUntil"], calls),
        }

    # Counter at the midpoint, rounded up, never below the floor.
    target = max(FLOOR, min(floor_at_volume, (unit + floor_at_volume + 1) // 2))
    valid_until = now() + EXPIRES_IN
    return 200, {
        "version": 1,
        "decision": "COUNTER_OFFER",
        "buyer": payload["buyer"],
        "reason": {
            "code": "below_floor_for_volume",
            "message": f"{unit} is below the {floor_at_volume} price for {calls} calls",
            "details": {"tierPrice": str(floor_at_volume), "tierBasis": why},
        },
        "counter": {"unitAmount": str(target), "calls": calls, "validUntil": valid_until},
        # The counter is signed with the same standalone envelope as an accepted
        # quote, so the buyer can verify the server's terms offline and cannot be
        # walked into a different price by a tampered response.
        "quotedOffer": sign_quoted_offer(payload, str(target), valid_until, calls=calls),
    }


def payment_agreement_id(header: str | None) -> str | None:
    """The quote id echoed inside a PaymentPayload, for audit.

    `PaymentPayload.extensions.negotiation.info.agreementId` lets a facilitator,
    a receipt writer or an auditor learn which agreement a settlement belongs
    to. It is read best-effort: a payload that is absent, unparseable or
    simply has no echo yields None rather than an error, because the echo is
    advisory and the header is authoritative.
    """
    if not header:
        return None
    try:
        doc = json.loads(base64.b64decode(header))
        info = doc.get("extensions", {}).get("negotiation", {}).get("info", {})
        value = info.get("agreementId")
        return value if isinstance(value, str) and value else None
    except Exception:  # noqa: BLE001 - an unparseable payload is handled elsewhere
        return None


def verify_payment(header: str, expected_amount: int) -> tuple[bool, str, str | None, str | None]:
    """Verify an EIP-3009 authorization.

    Pure: this function MUST NOT mutate any state. The nonce is recorded by the
    caller, in the same critical section that reserves the call slot, so that a
    nonce cannot be consumed by a request that is later refused (README §7.7).

    Returns (ok, reason, signer, nonce). On success `reason` is empty and
    `signer` is the recovered payer address.
    """
    try:
        doc = json.loads(base64.b64decode(header))
        auth = doc["payload"]["authorization"]
        sig = doc["payload"]["signature"]
        assert doc["payload"]["to"] == PAY_TO or auth["to"] == PAY_TO
        assert int(auth["value"]) == expected_amount
        assert int(auth["validBefore"]) > now()
        msg = {
            "from": auth["from"],
            "to": auth["to"],
            "value": int(auth["value"]),
            "validAfter": int(auth["validAfter"]),
            "validBefore": int(auth["validBefore"]),
            "nonce": auth["nonce"],
        }
        signer = Account.recover_message(
            encode_typed_data(
                domain_data={
                    "name": "USD Coin",
                    "version": "2",
                    "chainId": 8453,
                    "verifyingContract": ASSET,
                },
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
                message_data=msg,
            ),
            signature=sig,
        )
        if signer.lower() != auth["from"].lower():
            return False, "signer_mismatch", None, None
        return True, "", signer, auth["nonce"]
    except AssertionError as exc:
        return False, f"assertion_failed: {exc}", None, None
    except Exception as exc:  # noqa: BLE001 - reference code, report the reason
        return False, f"malformed_payment: {type(exc).__name__}", None, None


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # quieter tests
        if os.environ.get("X402NEG_VERBOSE"):
            sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    # -- plumbing ---------------------------------------------------------
    def _send(self, status: int, body: dict | None = None, headers: dict | None = None):
        raw = json.dumps(body, indent=2).encode() if body is not None else b""
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if raw:
            self.wfile.write(raw)

    def base_url(self) -> str:
        host = self.headers.get("Host", f"127.0.0.1:{self.server.server_address[1]}")
        return f"http://{host}"

    def _body(self) -> bytes:
        n = int(self.headers.get("Content-Length") or 0)
        if n > 8192:
            raise ValueError("body_too_large")
        return self.rfile.read(n)

    # -- routes -----------------------------------------------------------
    def do_GET(self):
        if self.path == "/health":
            return self._send(
                200,
                {
                    "status": "ok",
                    "negotiation": 1,
                    "server_signing_key": SERVER_KEY.address,
                    "agreements": len(AGREEMENTS),
                },
            )
        if self.path == "/openapi.json":
            spec = json.loads((ROOT / "reference" / "openapi.json").read_text(encoding="utf-8"))
            return self._send(200, spec)
        if self.path.split("?")[0] == "/v1/text/extract":
            return self.resource()
        return self._send(404, {"error": {"code": "not_found", "message": self.path}})

    def do_POST(self):
        if self.path == "/v1/negotiate":
            return self.negotiate()
        if self.path.split("?")[0] == "/v1/text/extract":
            return self.resource()
        return self._send(404, {"error": {"code": "not_found", "message": self.path}})

    # -- handlers ---------------------------------------------------------
    def _fresh_challenge(self, reason: str, agree_id: str):
        """Fresh 402 carrying the negotiation advertisement.

        Used when a quote id cannot be honoured (unknown, exhausted, expired).
        The client is told why, and given a live endpoint to re-negotiate, instead
        of being silently charged the list price or given an opaque 4xx.
        """
        body = payment_required(RESOURCE_URL, LIST_AMOUNT)
        body["extensions"]["negotiation"]["info"]["reason"] = reason
        body["extensions"]["negotiation"]["info"]["staleQuoteId"] = agree_id
        return self._send(402, body)

    def resource(self):
        agreement = None
        agree_id = self.headers.get("X402-Negotiation-Id")

        # The quote id may also be echoed inside the PaymentPayload, as
        # `extensions.negotiation.info.agreementId`. That echo is not an
        # alternative to the header: the header decides which price is charged
        # (it must be read before the client constructs the payload), while the
        # echo is what a facilitator, a receipt writer or an auditor reads to
        # learn which agreement the settlement belongs to. When both are
        # present they MUST agree; a mismatch is refused.
        payload_agree_id = payment_agreement_id(self.headers.get("PAYMENT-SIGNATURE"))
        if agree_id and payload_agree_id and agree_id != payload_agree_id:
            return self._send(409, {"error": {"code": "quote_binding_mismatch",
                                              "message": "header and payload quote ids disagree"}})

        if agree_id:
            with LOCK:
                a = AGREEMENTS.get(agree_id)
                agreement = dict(a) if a else None
            if agreement is None:
                # A stale or unknown quote id MUST NOT silently fall back to the list
                # price: the client would think it negotiated. Answer with a fresh 402
                # that carries the negotiation advertisement, so it can re-negotiate.
                return self._fresh_challenge("unknown_agreement", agree_id)
            if agreement["callsRemaining"] <= 0:
                return self._fresh_challenge("agreement_exhausted", agree_id)
            if agreement["validUntil"] < now():
                return self._fresh_challenge("offer_expired", agree_id)
            # The quote id is bound to the (resource, merchant entry) it was issued
            # for. A quote presented against different terms must be refused. Every
            # field of the binding is checked, not just the three that identify the
            # merchant: `resourceUrl`, `scheme` and `acceptIndex` are what stop a
            # quote from being replayed against another resource or another accept
            # entry of the same merchant (README §7.4).
            bound = agreement.get("boundTo") or {}
            bad_field = binding_mismatch(bound, served_entry())
            if bad_field:
                return self._send(409, {"error": {"code": "quote_binding_mismatch",
                                                  "message": "quote id was issued for different terms",
                                                  "field": bad_field}})
            if (bound.get("buyer") or "").lower() != agreement["buyer"].lower():
                return self._send(409, {"error": {"code": "quote_binding_mismatch",
                                                  "message": "quote id is bound to a different buyer",
                                                  "field": "buyer"}})
            amount = int(agreement["unitAmount"])
        else:
            amount = LIST_AMOUNT

        pay_sig = self.headers.get("PAYMENT-SIGNATURE")
        if not pay_sig:
            return self._send(
                402,
                payment_required(self.base_url(), amount, agreement),
                headers={"PAYMENT-REQUIRED": base64.b64encode(
                    json.dumps(payment_required(self.base_url(), amount, agreement)).encode()
                ).decode()},
            )

        # Idempotency: the x402 payment-identifier extension names the logical
        # settlement. A retry of the same identifier returns the original result
        # instead of consuming a second call from the agreement or being rejected
        # as a nonce replay. This MUST be evaluated before the nonce replay
        # check, because a legitimate retry reuses the same nonce.
        #
        # The idempotency record is bound to the payer that produced it
        # (README §7.5). The amount is compared first, because a conflict on the
        # amount grants nothing and must stay a 409; the payer is compared only
        # AFTER the payment signature has been verified, because the payer is
        # the address RECOVERED from that signature. Returning the cached
        # response before verifying the signature would make the identifier a
        # bearer capability: anybody who learned the identifier value and the
        # amount would receive the original settlement result for free.
        pay_id = self.headers.get("X402-PAYMENT-IDENTIFIER")
        prior = None
        if pay_id:
            with LOCK:
                prior = PAYMENT_IDENTIFIERS.get(pay_id)
            if prior is not None and prior["amount"] != amount:
                return self._send(409, {"error": {"code": "payment_identifier_conflict",
                                                  "message": "payment-identifier reused with a different amount"}})

        ok, reason, signer, nonce = verify_payment(pay_sig, amount)
        if not ok:
            return self._send(402, {"error": {"code": "invalid_payment", "message": reason}})

        if pay_id and prior is not None:
            if prior["payer"].lower() != signer.lower():
                return self._send(409, {"error": {"code": "payment_identifier_payer_mismatch",
                                                  "message": "payment-identifier is bound to a different payer"}})
            return self._send(200, prior["response"])

        # --- atomic commit -------------------------------------------------
        # Everything that must not happen twice happens in ONE critical
        # section: the nonce burn, the call-slot reservation and the
        # idempotency record. Checking them in separate critical sections
        # lets two concurrent requests both pass the "one call left" check
        # and both be answered 200, with one decrement silently swallowed
        # (README §7.7).
        with LOCK:
            conflict = None   # (status, code, message)
            fresh = None      # reason for a fresh 402
            response = None
            remaining = None

            # Idempotency is re-checked inside the critical section: two
            # concurrent retries of the same identifier can both miss the
            # fast path above, and only one of them may consume a call.
            if pay_id:
                prior = PAYMENT_IDENTIFIERS.get(pay_id)
                if prior is not None:
                    if prior["amount"] != amount:
                        conflict = (409, "payment_identifier_conflict",
                                    "payment-identifier reused with a different amount")
                    elif prior["payer"].lower() != signer.lower():
                        # The record belongs to a different payer. The signer is
                        # the address recovered from the verified authorization,
                        # so this comparison is meaningful (README §7.5).
                        conflict = (409, "payment_identifier_payer_mismatch",
                                    "payment-identifier is bound to a different payer")
                    else:
                        response = prior["response"]

            if response is None and conflict is None:
                if nonce in USED_PAYMENT_NONCES:
                    conflict = (402, "invalid_payment", "nonce_already_used")
                elif agreement is not None:
                    live = AGREEMENTS.get(agree_id)
                    if live is None:
                        fresh = "unknown_agreement"
                    elif live["callsRemaining"] <= 0:
                        fresh = "agreement_exhausted"
                    elif live["validUntil"] < now():
                        fresh = "offer_expired"
                    else:
                        bad_field = binding_mismatch(live.get("boundTo") or {}, served_entry())
                        if bad_field:
                            conflict = (409, "quote_binding_mismatch",
                                        f"quote id was issued for different terms ({bad_field})")
                        elif signer.lower() != live["buyer"].lower():
                            # The quote id is a capability for one buyer, not a
                            # bearer token: whoever holds the id, the payer must
                            # be the buyer the agreement was issued to.
                            conflict = (409, "quote_binding_mismatch",
                                        "quote id is bound to a different buyer")
                        else:
                            live["callsRemaining"] -= 1
                            remaining = live["callsRemaining"]
                            # Record the settled call so cumulative tier scope
                            # can account for it.
                            SETTLED_CALLS.setdefault(live["buyer"].lower(), []).append((time.time(), 1))

            if response is None and conflict is None and fresh is None:
                USED_PAYMENT_NONCES.add(nonce)
                response = {
                    "result": {"extracted": {"fields": 3, "confidence": 0.94}},
                    "paid": {"amount": str(amount), "payer": signer},
                    "settlement": "not_executed_reference_implementation",
                    "negotiation": None if remaining is None else {
                        "agreementId": agreement["agreementId"],
                        "callsRemaining": remaining,
                    },
                }
                if pay_id:
                    # The record is bound to the payer that produced it, so the
                    # cached response is only ever returned to that payer
                    # (README §7.5).
                    PAYMENT_IDENTIFIERS[pay_id] = {"amount": amount, "payer": signer,
                                                   "response": response}

        if conflict is not None:
            status, code, message = conflict
            return self._send(status, {"error": {"code": code, "message": message}})
        if fresh is not None:
            return self._fresh_challenge(fresh, agree_id)
        return self._send(200, response)

    def negotiate(self):
        try:
            body = self._body()
        except ValueError:
            return self._send(413, {"error": {"code": "malformed_offer", "message": "body too large"}})
        try:
            doc = json.loads(body or b"{}")
        except json.JSONDecodeError:
            return self._send(400, {"error": {"code": "malformed_offer", "message": "invalid JSON"}})

        payload = doc.get("payload") or {}
        required = {
            "version", "resourceUrl", "scheme", "network", "asset", "payTo",
            "buyer", "calls", "unitAmount", "expiresAt", "nonce",
        }
        if not isinstance(payload, dict) or not required.issubset(payload):
            return self._send(400, {"error": {"code": "malformed_offer",
                                              "message": f"missing fields: {sorted(required - set(payload))}"}})
        if doc.get("format") not in ("eip712", "jws"):
            return self._send(415, {"error": {"code": "unsupported_format", "message": str(doc.get("format"))}})
        if doc.get("format") == "jws":
            return self._send(415, {"error": {"code": "unsupported_format",
                                              "message": "jws is reserved in v0.1 and not implemented"}})

        # A server may only negotiate for terms it can actually serve. The offer
        # names a full merchant entry, so all five fields are checked: accepting
        # an offer for a scheme/network this host does not serve would mint a
        # quote id that can never be redeemed (README §7.4).
        if (payload["resourceUrl"], payload["scheme"], payload["network"],
                payload["asset"], payload["payTo"]) != (RESOURCE_URL, SCHEME, NETWORK, ASSET, PAY_TO):
            return self._send(422, {"error": {"code": "resource_not_negotiable",
                                              "message": "terms do not match a negotiable resource"}})

        exp = int(payload.get("expiresAt") or 0)
        if exp <= now():
            return self._send(400, {"error": {"code": "offer_expired", "message": "expiresAt is in the past"}})
        if exp - now() > MAX_OFFER_TTL:
            return self._send(400, {"error": {"code": "offer_expired",
                                              "message": f"expiresAt more than {MAX_OFFER_TTL}s ahead"}})

        buyer = payload["buyer"]
        key = (buyer.lower(), payload["nonce"])
        with LOCK:
            seen = key in SEEN_NONCES
        if seen:
            return self._send(409, {"error": {"code": "duplicate_nonce", "message": "nonce already used"}})

        # Signature first: a per-buyer budget keyed on an unverified claim would let
        # anyone burn a stranger's quota.
        recovered = verify_offer(doc.get("signature") or "", payload)
        if recovered is None or recovered.lower() != buyer.lower():
            return self._send(401, {"error": {"code": "bad_signature",
                                              "message": "signature does not recover to payload.buyer"}})

        wait = rate_limited(buyer.lower())
        if wait:
            return self._send(429, {"error": {"code": "rate_limited",
                                              "message": f"{RATE_LIMIT_OFFERS} offers per {int(RATE_LIMIT_WINDOW)}s per buyer",
                                              "retryAfter": int(wait)}},
                              headers={"Retry-After": str(int(wait))})

        with LOCK:
            SEEN_NONCES[key] = time.time()

        status, body = decide(payload)
        return self._send(status, body)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8767)
    ap.add_argument("--host", default="127.0.0.1")
    args = ap.parse_args()
    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    sys.stderr.write(f"x402 negotiation reference server on http://{args.host}:{args.port}\n")
    sys.stderr.write(f"server signing key: {SERVER_KEY.address}\n")
    srv.serve_forever()


if __name__ == "__main__":
    main()
