#!/usr/bin/env python3
"""Produce real signed x402 negotiation offers/payments for curl-driven verification.

Writes the request bodies to files so the HTTP calls can be made with plain curl
and the payloads shown verbatim.

  python deploy/make_signed.py --out /root/.hermes/cache/scratch/negcurl
"""
from __future__ import annotations

import argparse
import json
import secrets
import time
from pathlib import Path

from eth_account import Account
from eth_account.messages import encode_typed_data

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


def offer_body(account, calls: int, unit: str, ttl: int = 300) -> dict:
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
    return {"format": "eip712", "payload": payload,
            "signature": signed.signature.to_0x_hex()}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--accept-unit", default="9000",
                    help="unit price for the accept-at-tier offer (default 9000)")
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    a = Account.create()
    b = Account.create()
    (out / "buyer_a.json").write_text(json.dumps({"address": a.address, "key": a.key.hex()}))
    (out / "buyer_b.json").write_text(json.dumps({"address": b.address, "key": b.key.hex()}))

    (out / "offer_a.json").write_text(json.dumps(offer_body(a, 5000, "8000")))
    (out / "offer_b.json").write_text(json.dumps(offer_body(b, 5000, "8000")))
    # An offer that asks for the tier price itself, so the server answers ACCEPT.
    # The unit price and the expiry must match what the server currently advertises
    # in extensions.negotiation.info.volumeTiers, otherwise the server counters.
    (out / "offer_a_accept.json").write_text(
        json.dumps(offer_body(a, 5000, args.accept_unit)))
    print("buyer A", a.address)
    print("buyer B", b.address)
    print("wrote", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
