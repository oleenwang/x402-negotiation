#!/usr/bin/env python3
"""Build a base64 PAYMENT-SIGNATURE for an existing negotiation agreement.

Reads the buyer key + unit amount and writes the payment header
value to a file, so the settlement call can be made with plain curl.

  python deploy/make_payment.py --keys <dir> --amount <atomic> --out <file>

The agreement id is NOT an argument here: it travels in the `X402-Negotiation-Id`
header of the settlement call, not inside the payment authorization.
"""
from __future__ import annotations

import argparse
import base64
import json
import secrets
import time
from pathlib import Path

from eth_account import Account
from eth_account.messages import encode_typed_data

NETWORK = "eip155:8453"
ASSET = "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913"
PAY_TO = "0x209693Bc6afc0C5328b5c36Bc4a9a15f0Bf00d78c7134"
PAY_TO = "0x209693Bc6afc0C5328bA36FaF03C514EF312287C"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--keys", required=True)
    ap.add_argument("--amount", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--buyer-file", default="buyer_a.json",
                    help="file in --keys holding {address, key} for the payer")
    args = ap.parse_args()

    keys = json.loads((Path(args.keys) / args.buyer_file).read_text())
    account = Account.from_key(bytes.fromhex(keys["key"]))

    amount = int(args.amount)
    auth = {
        "from": account.address,
        "to": PAY_TO,
        "value": amount,
        "validAfter": 0,
        "validBefore": int(time.time()) + 300,
        "nonce": "0x" + secrets.token_hex(32),
    }
    signed = Account.sign_typed_data(
        account.key,
        domain_data={"name": "USD Coin", "version": "2", "chainId": 8453,
                     "verifyingContract": ASSET},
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
        "scheme": "exact",
        "network": NETWORK,
        "payload": {"signature": signed.signature.to_0x_hex(), "to": PAY_TO,
                    "authorization": auth},
    }
    Path(args.out).write_text(base64.b64encode(json.dumps(doc).encode()).decode())
    print("payer", account.address, "amount", amount, "->", args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
