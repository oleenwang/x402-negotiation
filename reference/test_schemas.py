#!/usr/bin/env python3
"""Validates the published JSON Schemas against the spec's normative rules.

The point of this file is not that the schemas parse. It is that the schema
*enforces* the rules the README states normatively. A schema that describes
but does not constrain is documentation, not a specification.

Run: python reference/test_schemas.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parent.parent
SCHEMA_DIR = ROOT / "schema"

results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    results.append((name, ok, detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f"  — {detail}" if detail else ""))
    return ok


def load(name: str) -> dict:
    return json.loads((SCHEMA_DIR / name).read_text(encoding="utf-8"))


def rejects(validator: Draft202012Validator, doc: dict) -> bool:
    return bool(list(validator.iter_errors(doc)))


def main() -> int:
    ext = load("negotiation-extension.schema.json")
    dec = load("negotiation-decision.schema.json")
    offer = load("negotiation-offer.schema.json")

    # Every schema must itself be a valid draft 2020-12 schema.
    for name, sch in [("negotiation-extension", ext), ("negotiation-decision", dec),
                      ("negotiation-offer", offer)]:
        try:
            Draft202012Validator.check_schema(sch)
            check(f"{name}.schema.json is a valid draft 2020-12 schema", True)
        except Exception as e:  # noqa: BLE001
            check(f"{name}.schema.json is a valid draft 2020-12 schema", False, str(e))

    ext_v = Draft202012Validator(ext)
    dec_v = Draft202012Validator(dec)
    offer_v = Draft202012Validator(offer)

    base_info = {
        "version": 1,
        "offerEndpoint": "https://api.example.com/v1/negotiate",
        "expiresIn": 300,
    }

    # --- advertisement ---
    check("minimal advertisement is valid", not rejects(ext_v, dict(base_info)))

    check("tiers without tierScope are rejected (scope MUST be advertised)",
          rejects(ext_v, {**base_info, "volumeTiers": [{"minCalls": 1000, "unitAmount": "9000"}]}),
          "volumeTiers present, tierScope absent")

    check("tiers with tierScope=commitment and no tierWindow are valid",
          not rejects(ext_v, {**base_info, "volumeTiers": [{"minCalls": 1000, "unitAmount": "9000"}],
                              "tierScope": "commitment"}))

    check("tierScope=cumulative without tierWindow is rejected (window MUST be bounded)",
          rejects(ext_v, {**base_info, "volumeTiers": [{"minCalls": 1000, "unitAmount": "9000"}],
                          "tierScope": "cumulative"}),
          "tierWindow absent")

    check("tierScope=cumulative with tierWindow is valid",
          not rejects(ext_v, {**base_info, "volumeTiers": [{"minCalls": 1000, "unitAmount": "9000"}],
                              "tierScope": "cumulative", "tierWindow": 86400}))

    check("an unknown tierScope value is rejected",
          rejects(ext_v, {**base_info, "tierScope": "whatever"}))
    check("a non-HTTPS offerEndpoint is rejected",
          rejects(ext_v, {**base_info, "offerEndpoint": "http://api.example.com/v1/negotiate"}))
    check("a non-integer minCalls is rejected",
          rejects(ext_v, {**base_info, "volumeTiers": [{"minCalls": "1000", "unitAmount": "9000"}],
                          "tierScope": "commitment"}))
    check("a numeric (not string) unitAmount is rejected",
          rejects(ext_v, {**base_info, "volumeTiers": [{"minCalls": 1000, "unitAmount": 9000}],
                          "tierScope": "commitment"}),
          "unitAmount must be a decimal string, like x402 core")
    check("an unknown reason value is rejected",
          rejects(ext_v, {**base_info, "reason": "because_i_said_so"}))
    for reason in ("unknown_agreement", "agreement_exhausted", "offer_expired"):
        check(f"reason={reason} is accepted",
              not rejects(ext_v, {**base_info, "reason": reason, "staleQuoteId": "agr_1"}))

    # --- offer ---
    good_offer = {
        "format": "eip712",
        "payload": {
            "version": 1,
            "resourceUrl": "https://api.example.com/v1/text/extract",
            "scheme": "exact",
            "network": "eip155:8453",
            "asset": "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913",
            "payTo": "0x209693Bc6afc0C5328bA36FaF03C514EF312287C",
            "buyer": "0x1f2e3d4c5b6a798807162534435261708f9e0d1c",
            "calls": 5000,
            "unitAmount": "8000",
            "expiresAt": 1765680300,
            "nonce": "0x" + "ab" * 32,
        },
        "signature": "0x" + "cd" * 65,
    }
    check("a well-formed signed offer is valid", not rejects(offer_v, good_offer))
    check("an offer with a missing signature is rejected", rejects(offer_v, {**good_offer, "signature": None}))
    check("an offer with calls=0 is rejected",
          rejects(offer_v, {**good_offer, "payload": {**good_offer["payload"], "calls": 0}}))
    check("an offer with a numeric unitAmount is rejected",
          rejects(offer_v, {**good_offer, "payload": {**good_offer["payload"], "unitAmount": 8000}}))
    check("an offer with a wrong-length nonce is rejected",
          rejects(offer_v, {**good_offer, "payload": {**good_offer["payload"], "nonce": "0xabcd"}}))
    check("an unknown offer format is rejected", rejects(offer_v, {**good_offer, "format": "jwt"}))

    # --- decision ---
    quoted = {
        "format": "eip712",
        "payload": {
            "version": 1,
            "resourceUrl": "https://api.example.com/v1/text/extract",
            "scheme": "exact",
            "network": "eip155:8453",
            "asset": "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913",
            "payTo": "0x209693Bc6afc0C5328bA36FaF03C514EF312287C",
            "amount": "8000",
            "calls": 5000,
            "validUntil": 1765680300,
        },
        "signature": "0x" + "ef" * 65,
    }
    accept = {
        "version": 1,
        "decision": "ACCEPT",
        "reason": {"code": "accepted_at_tier", "message": "5000 calls at the 1000-call tier price"},
        "agreement": {
            "agreementId": "agr_01J9Z3K4M5N6P7Q8R9S0T1U2V3",
            "resourceUrl": "https://api.example.com/v1/text/extract",
            "scheme": "exact",
            "network": "eip155:8453",
            "asset": "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913",
            "payTo": "0x209693Bc6afc0C5328bA36FaF03C514EF312287C",
            "buyer": "0x1f2e3d4c5b6a798807162534435261708f9e0d1c",
            "unitAmount": "8000",
            "calls": 5000,
            "callsRemaining": 5000,
            "validUntil": 1765680300,
            "binding": "requote",
            "boundTo": {
                "resourceUrl": "https://api.example.com/v1/text/extract",
                "scheme": "exact",
                "network": "eip155:8453",
                "asset": "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913",
                "payTo": "0x209693Bc6afc0C5328bA36FaF03C514EF312287C",
                "acceptIndex": 0,
                "buyer": "0x1f2e3d4c5b6a798807162534435261708f9e0d1c",
            },
        },
        "quotedOffer": quoted,
        "buyer": "0x1f2e3d4c5b6a798807162534435261708f9e0d1c",
    }
    check("an ACCEPT with a signed quote and a binding is valid", not rejects(dec_v, accept))

    no_quote = {k: v for k, v in accept.items() if k != "quotedOffer"}
    check("an ACCEPT without quotedOffer is rejected (the terms MUST be signed)",
          rejects(dec_v, no_quote))

    bad_binding = json.loads(json.dumps(accept))
    del bad_binding["agreement"]["boundTo"]["payTo"]
    check("an agreement without boundTo.payTo is rejected",
          rejects(dec_v, bad_binding),
          "the quote id must be bound to the merchant entry")

    bad_scope = json.loads(json.dumps(accept))
    bad_scope["agreement"]["boundTo"]["acceptIndex"] = -1
    check("a negative acceptIndex is rejected", rejects(dec_v, bad_scope))

    bad_q = json.loads(json.dumps(accept))
    del bad_q["quotedOffer"]["payload"]["calls"]
    check("a quotedOffer without calls is rejected (quantity MUST be signed)",
          rejects(dec_v, bad_q))

    bad_vu = json.loads(json.dumps(accept))
    bad_vu["quotedOffer"]["payload"]["validUntil"] = "2026-01-01T00:00:00Z"
    check("a quotedOffer with a non-integer validUntil is rejected",
          rejects(dec_v, bad_vu),
          "validUntil must be an absolute unix timestamp")

    extra_payload = json.loads(json.dumps(accept))
    extra_payload["quotedOffer"]["payload"]["amountPerCall"] = "8000"
    check("a quotedOffer payload with an unsigned extra field is rejected",
          rejects(dec_v, extra_payload),
          "additionalProperties=false: every field in the payload must be covered by the signature")

    extra_envelope = json.loads(json.dumps(accept))
    extra_envelope["quotedOffer"]["unsignedAmount"] = "1"
    check("a quotedOffer envelope with an extra top-level field is rejected",
          rejects(dec_v, extra_envelope))

    no_reason = {k: v for k, v in accept.items() if k != "reason"}
    check("a decision without a reason is rejected (every outcome must be explained)",
          rejects(dec_v, no_reason))

    counter = {
        "version": 1,
        "decision": "COUNTER_OFFER",
        "reason": {"code": "below_floor_for_volume", "message": "8000 below the tier price"},
        "counter": {"unitAmount": "8500", "calls": 5000, "validUntil": 1765680300},
        "quotedOffer": quoted,
        "buyer": "0x1f2e3d4c5b6a798807162534435261708f9e0d1c",
    }
    check("a COUNTER_OFFER with a signed quote is valid", not rejects(dec_v, counter))
    check("a COUNTER_OFFER without quotedOffer is rejected",
          rejects(dec_v, {k: v for k, v in counter.items() if k != "quotedOffer"}),
          "the countered terms must be signed too, or the client cannot verify them")

    reject = {
        "version": 1,
        "decision": "REJECT",
        "reason": {"code": "below_floor", "message": "6000 is below the floor"},
        "buyer": "0x1f2e3d4c5b6a798807162534435261708f9e0d1c",
    }
    check("a REJECT is valid", not rejects(dec_v, reject))
    check("a REJECT with an unknown reason code is rejected",
          rejects(dec_v, {**reject, "reason": {"code": "nope", "message": "x"}}))
    check("an unknown decision value is rejected",
          rejects(dec_v, {**reject, "decision": "MAYBE"}))

    # --- the captured examples must satisfy the published schemas ---
    for name in ("01-accept.json", "02-counter-offer.json", "03-reject.json"):
        doc = json.loads((ROOT / "examples" / name).read_text(encoding="utf-8"))
        errs = [e.message for e in dec_v.iter_errors(doc["response"])]
        check(f"examples/{name} validates against the decision schema", not errs, str(errs))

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
