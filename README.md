# Negotiation Extension for x402 — Draft Proposal

**Status:** Draft / discussion proposal. Not an x402 specification.
**Target:** `x402-foundation/x402`, `specs/extensions/` (as `extension-negotiation.md`) if accepted.
**Version:** 0.6 (2026-12-16) — supersedes 0.5, 0.4, 0.3, 0.2 (2026-12-16) and 0.1 (2026-12-13)

---

## 0. Changes in 0.5, and where they came from

Version 0.1 was posted as [`x402-foundation/x402#4710`](https://github.com/x402-foundation/x402/issues/4710).
On 2026-12-15, `minia2auk` (GitHub `author_association: CONTRIBUTOR` — a community
contributor commenting from the paying-client side, **not** a maintainer of the
repository) replied with four substantive objections. Version 0.2 answered each of
them in the normative text, and each answer is backed by an executable check in
`reference/`.

On 2026-12-16, the same commenter returned with a review of the **reference
implementation** and found three concrete defects in it — places where the code did
not do what the 0.2 text said it should. All three are fixed in 0.4, each with a
regression test that fails against the previous implementation.

### 0.1 — the fourth defect, found in the 2026-12-16T01:07Z review

After 0.4 was published, the same reviewer returned with a **fourth** defect, in the
settlement idempotency path. It is the same class as defect #1 and it is worth stating
plainly, because the pattern is the point:

| # | Defect | Where it is answered | What changed |
| --- | --- | --- | --- |
| 4 | **The `payment-identifier` idempotency fast path was a bearer door.** The cached response was returned *before* the payment signature was verified, so anyone who learned the identifier value and the amount received the original settlement result without paying. | §7.5 | The idempotency record now carries the `payer` that produced it. The server verifies the payment authorization **first**, recovers the payer from the signature, and only returns the cached response when that payer matches. A replay by a different payer is refused with `409 payment_identifier_payer_mismatch`; an unverifiable signature is refused with `402 invalid_payment`. |

The defect was reproduced against the 0.4 implementation before it was fixed, not
assumed: `reference/test_idempotency_binding.py` fails **3 of 7** checks on the 0.4
code (a different payer and an unverifiable signature both received the cached `200`)
and passes 7 of 7 on 0.5.

The general rule that 0.5 adds to the document is stated in §7.5 and §10.1:

> **A cached settlement result is a per-payer right, not a bearer capability.**
> Any path that returns a previously produced result MUST be gated on the identity
> recovered from a verified authorization, not on the knowledge of an identifier.

### 0.4 — three implementation defects found in the 2026-12-15T21:52Z review

| # | Defect found in `reference/server.py` (minia2auk, 2026-12-16, community contributor) | Where it is answered | What changed |
| --- | --- | --- | --- |
| 1 | **Buyer binding is stated but not checked.** `boundTo` carried no buyer and redemption never compared the payer against `agreement.buyer`, so anyone holding a quote id could redeem it with their own wallet. | §7.4 | `boundTo` now carries `buyer`. Redemption recovers the payer address **from the payment signature** and compares it to `agreement.buyer`; a mismatch is refused with `409 quote_binding_mismatch`. A refused redemption consumes neither a call nor the nonce, so the legitimate buyer keeps their quote. |
| 2 | **`boundTo` verification is narrower than the document.** Only `payTo`, `asset` and `network` were compared, though six fields were documented. | §7.4 | All six fields are now compared against the entry actually being served, by a single helper with one negative test row per field. A binding field the server cannot compare MUST NOT be advertised as bound. The `negotiation-decision` schema now requires all seven fields and rejects extras. |
| 3 | **Concurrency with `callsRemaining`.** The remaining-call check, the nonce insert and the `payment-identifier` record were separate lock acquisitions, so concurrent redemptions of the last call could both be answered `200`. | §7.6 | The check, the decrement, the nonce reservation and the idempotency record are now committed in **one critical section**. Signature verification was made side-effect free so the nonce is reserved only at commit time. New normative section §7.6. |

The three defects were confirmed against the previous implementation before the fix, not
assumed: the buyer-binding test fails on the old code, and a concurrency probe over 8
rounds showed the old code serving **two, and once four, `200`s for a single remaining
call** in 3 of 8 runs, against 0 of 8 for the fixed code. See §14.1.

Nothing in 0.4 changes the shape of the 402 challenge, the wire formats, or the three
decision outcomes. Existing clients that ignore `extensions["negotiation"]` are
unaffected.

### 0.2 — four design objections (reviewed 2026-12-15T02:00Z)

| # | Objection (minia2auk, 2026-12-15, community contributor) | Where it is answered | What changed |
| --- | --- | --- | --- |
| 1 | Should this be an extension or a scheme? A scheme named `negotiated` risks being proposed as a new settlement mechanism. An extension that reduces the negotiated quote to `accepts[].amount` at the 402 door is safer and reuses existing settlement. | §7.1, §7.7 | Profile A (`requote`) is stated as the **default and normative** profile. A dedicated settlement scheme is explicitly out of scope; the negotiated price is always carried by the ordinary `accepts[].amount`, so every existing facilitator, spend-cap and receipt check works unmodified. |
| 2 | Pin down redemption wiring: what is a quote id bound to, is it single-use, and how does a stale/used id behave? Silently charging list price on a stale id is a footgun. | §7.4, §7.5 | New normative text. A quote id is bound to `(resourceUrl, scheme, network, asset, payTo, acceptIndex)` and carries that binding in `agreement.boundTo`. Settlement is idempotent under the x402 `payment-identifier` extension. A stale, unknown or exhausted quote id returns a **fresh 402 that still carries the negotiation advertisement** plus a `reason`, never a silent fallback to list price. |
| 3 | The signed offer should be verifiable offline across retries, use an absolute `validUntil` rather than a relative TTL, and bind `payTo`/asset/network so a counter-offer cannot be replayed against another seller. | §5.3, §6.3 | The server's signed quote envelope (`quotedOffer`) is now returned on **both** `ACCEPT` and `COUNTER_OFFER`, uses an absolute `validUntil`, and binds `resourceUrl/scheme/network/asset/payTo` **and the committed call count**. A buyer can recover the signer with no network call to the seller. |
| 4 | `volumeTiers` needs a stated accounting window and a stated owner of the counter, otherwise the tier is unenforceable in settlement and is only a marketing number. | §4.4 | New normative section. `tierScope` is now a required advertisement field (`commitment` or `cumulative`), and `cumulative` requires `tierWindow`. The reference implementation implements both, and `reference/test_tier_scope.py` proves they behave differently. |

Nothing in 0.2 changes the shape of the 402 challenge or the three decision
outcomes. Existing clients that ignore `extensions["negotiation"]` are unaffected.

**0.3 (2026-12-16)** adds two things on top of 0.2: a correction (the 2026-12-15 commenter
is a community contributor with `author_association: CONTRIBUTOR`, not a maintainer) and
the advisory `agreementId` echo inside `PaymentPayload.extensions` with its
`409 quote_binding_mismatch` / `402 invalid_payment` rules (§7.3). The reference
implementation and `test_flow.py` cover the echo; the three suites now run 89 checks.

---

## 1. Summary

x402 prices are fixed at challenge time. A server publishes `accepts[].amount` in the
`402 Payment Required` response, and a client either pays that exact amount or walks away.
There is no in-protocol way for a client to say *"I want 5,000 calls at a lower unit price"*
and no way for a server to answer *"9,000 atomic per call, good for 5 minutes."*

The `negotiation` extension adds that missing step as **optional, pre-settlement data
exchange**. It defines:

1. an optional `extensions["negotiation"]` advertisement inside the existing v2
   `PaymentRequired` document;
2. a bearer-signed **offer** a client may POST to a server-declared `offerEndpoint`;
3. a **decision** document with three business outcomes: `ACCEPT`, `COUNTER_OFFER`, `REJECT`;
4. an **agreement** that binds a unit price to a quantity and an expiry.

The extension moves no funds and defines no settlement. Once an agreement exists, payment
still runs through the ordinary x402 flow (`exact`, `upto`, or `batch-settlement`) and the
usual facilitator/EIP-3009 path. Negotiation is a pricing layer, not a payment layer.

A conforming server that does not implement this extension is unaffected: the field is
absent, and clients that do not implement it never send anything.

---

## 2. Motivation

### 2.1 Price is a constant, volume is not

An agent that will call an endpoint 10,000 times in an hour and an agent that will call it
once receive the same `accepts[].amount`. Servers cannot express "cheaper per call at
volume" without either (a) publishing several tiers as separate resources, (b) writing
per-client pricing into the resource itself, or (c) negotiating off-protocol over email.
All three are common today, none is machine-readable.

### 2.2 Servers cannot probe their own demand curve

A server that guesses wrong on price either leaves revenue on the table or prices itself
out of a market. Fixed prices are an all-or-nothing instrument. A counter-offer mechanism
lets a server discover the clearing price per client without publishing that price to
everyone.

### 2.3 Per-call settlement is gas-dominated at small ticket sizes

x402 settles per request. `batch-settlement` already addresses the settlement half of this
problem by moving value later; it does **not** address the pricing half — the client still
commits `amount` as published. A negotiated per-call unit price is what makes a batch
economically meaningful at low ticket sizes.

### 2.4 Why the existing schemes and extensions do not cover this

| Existing piece | What it does | Why it is not negotiation |
| --- | --- | --- |
| `scheme_upto` | Client authorizes a maximum; server settles the amount actually consumed. | Price per unit is still server-declared. `upto` answers "how much did I use", not "what is the rate". |
| `scheme_batch_settlement` | Client commits, access is granted, value settles later; server may charge below the committed max. | Dynamic pricing already exists, but it is **unilateral and post-hoc**: the client has no way to influence the rate before committing. No quantity is bound to the price. |
| `extensions/extension-offer-and-receipt` | Server cryptographically signs the terms it published; receipts prove delivery. | Signs an offer, does not *accept* one. There is no client-side artifact and no counter-offer. |
| `extensions/payment-identifier` | Idempotency key for `PaymentPayload`. | Orthogonal; used *by* this extension for replay protection of redemption. |
| `extensions/http-message-signatures` | Client identity via RFC 9421. | Provides the signing primitive; deliberately left as an alternative to the envelope format defined here (see §11.3, Q3). |

The gap is narrow but real: **there is no buyer-initiated offer, and no quantity-conditional
price.** That is the entire scope of this proposal.

---

## 3. Terminology

| Term | Meaning |
| --- | --- |
| **list price** | The `accepts[i].amount` a server publishes in its ordinary 402 response. |
| **unit amount** | Price for one call of the resource, in atomic token units of `accepts[i].asset`. |
| **offer** | A client-signed document proposing `calls` at `unitAmount`. |
| **decision** | The server's reply to an offer: `ACCEPT`, `COUNTER_OFFER`, or `REJECT`. |
| **agreement** | The resulting object binding `(resourceUrl, buyer, unitAmount, calls, validUntil)`. |
| **redeem** | The act of paying under an agreement, by any x402 scheme. |
| **floor** | `negotiation.info.min` — the lowest unit amount the server will ever accept. |
| **tier** | A `volumeTiers` entry: a quantity threshold at which the server accepts a given unit amount unconditionally. |
| **tier scope** | `negotiation.info.tierScope` — which volume unlocks a tier: the calls committed by the offer (`commitment`), or the buyer's settled calls in a window plus this offer (`cumulative`). §4.4. |
| **quote id** | `agreement.agreementId` — the opaque handle the client presents to redeem at the agreed price. Bound to a merchant entry (§7.4). |
| **binding** | `agreement.boundTo` — the `(resourceUrl, scheme, network, asset, payTo, acceptIndex)` a quote id was issued for. |
| **payment-identifier** | The x402 idempotency key naming a logical settlement. A retry with the same identifier returns the original result and consumes no additional call (§7.5). |

The key words MUST, MUST NOT, SHOULD, SHOULD NOT, MAY are to be interpreted as in RFC 2119.

---

## 4. Discovery: the advertisement

### 4.1 Placement

A server that supports negotiation advertises it in the `extensions` map of
`PaymentRequired` (x402 v2 §5.1.2), using the standard `{info, schema}` shape:

```
extensions["negotiation"].info
extensions["negotiation"].schema   (JSON Schema for the info object)
```

The extension is scoped to the response, not to a single `accepts[]` entry: a client matches
it to an entry using `acceptIndex` (convenience only, MUST NOT be treated as authoritative)
or by matching `resourceUrl`, `scheme`, `network`, `asset`, `payTo` against the entry it
intends to pay.

### 4.2 `info` fields

| Field | Type | Req | Description |
| --- | --- | --- | --- |
| `version` | integer | Yes | Negotiation schema version. `1`. |
| `offerEndpoint` | string (URI) | Yes | Absolute `https` URL accepting `POST` offers (§5). |
| `acceptIndex` | integer | No | Which `accepts[]` entry this applies to. Convenience only. |
| `min` | string | No | Hard floor for unit amount. Server MUST NOT accept below this. |
| `volumeTiers` | array | No | Unconditional price ladder. Sorted ascending by `minCalls`. |
| `tierScope` | string | Yes | How tier eligibility is computed: `commitment` or `cumulative`. See §4.4. |
| `tierWindow` | integer | Conditional | Accounting window in seconds. REQUIRED when `tierScope` is `cumulative`. |
| `expiresIn` | integer | Yes | Seconds a decision or agreement remains valid, counted from issuance. |
| `formats` | array of string | No | Accepted offer envelope formats: `eip712`, `jws`. Default `["eip712"]`. |
| `maxCalls` | integer | No | Upper bound on `calls` in a single offer. Servers SHOULD set it to bound integer arithmetic. |

`volumeTiers[]` entries:

| Field | Type | Description |
| --- | --- | --- |
| `minCalls` | integer | Quantity threshold, inclusive. |
| `unitAmount` | string | Unit amount the server accepts with no negotiation at or above `minCalls`. |

**Normative rule (tiers are promises).** If an offer satisfies an advertised tier
(`calls >= tier.minCalls` and `unitAmount >= tier.unitAmount`), the server MUST reply
`ACCEPT`. A tier that the server is free to decline is a lie, and a client that cannot
trust tiers has no reason to compute one.

**Normative rule (floor is absolute).** If `min` is present, no offer with
`unitAmount < min` may ever produce `ACCEPT`, **including via counter-offer**. A
counter-offer below `min` MUST NOT be emitted.

### 4.4 Tier accounting: scope, window, and who owns the counter

A `volumeTiers` entry is only meaningful if the server can say **which volume** it is
counting. "1,000 calls" is ambiguous: 1,000 calls committed by this offer, or 1,000
calls this buyer has made in the last month? Those are different commercial products
and only one of them can be settled against.

A server advertising `volumeTiers` MUST also advertise `tierScope`, which selects the
accounting rule:

| `tierScope` | Tier lookup uses | Server MUST also advertise | Meaning |
| --- | --- | --- | --- |
| `commitment` | The `calls` committed by the offer being decided. | — | A bulk commitment discount. The buyer promises N calls at a unit price; the server holds that price for N calls of this agreement. Volume is scoped to the agreement, so there is no counter to keep and no window to expire. |
| `cumulative` | The buyer's calls **settled** inside the accounting window, **plus** the `calls` committed by the offer being decided. | `tierWindow` (seconds) | A relationship discount. The price reflects the buyer's actual history. The counter is the server's, and the window bounds how far back it looks. |

**Normative rule (the scope MUST be visible).** A server that advertises `volumeTiers`
MUST advertise `tierScope`. A tier ladder without a stated scope is not a promise a
client can rely on, because the server and the client may disagree about which volume
unlocked the tier — and the disagreement always resolves in the server's favour.

**Normative rule (the window MUST be bounded).** When `tierScope` is `cumulative`, the
server MUST advertise `tierWindow`, and MUST count only calls settled within
`tierWindow` seconds of the evaluation. The window is the server's to choose; clients
MUST NOT assume a default.

**Normative rule (the counter belongs to the server).** The server owns the counter and
MUST compute it per buyer identity. A buyer MAY split volume across identities to
unlock a tier it has not earned; that is a known and accepted weakness of `cumulative`
scope, and it is the reason `commitment` exists as the default. This proposal does not
attempt to solve buyer identity (§11.1).

**Normative rule (committed is not settled).** Under `cumulative`, only calls that have
actually been settled count toward the window. Committed-but-unsettled calls MUST NOT
be counted, or a buyer could unlock a tier by opening many agreements and never paying
for them.

**Worked example.** Ladder: `20 calls -> 7000`, floor `6000`, list `12000`.

- Buyer A settles 20 calls, then offers 5 calls at `7000`.
  - `cumulative`: A's volume is `20 + 5 = 25 >= 20`, so the tier applies and the
    server MUST reply `ACCEPT` at `7000`.
  - `commitment`: A's volume is `5 < 20`, so no tier applies and the server MUST NOT
    reply `ACCEPT` at `7000`; it would counter at the list price.
- Buyer B, who has settled nothing, offers the same 5 calls at `7000` and is treated
  identically under `commitment`, and identically to A under `cumulative` if A had
  settled nothing.

`reference/test_tier_scope.py` asserts exactly this, in both directions, against two
separate server processes.

### 4.5 Example advertisement

```json
{
  "x402Version": 2,
  "resource": {
    "url": "https://api.example.com/v1/text/extract",
    "description": "Structured extraction from one document",
    "mimeType": "application/json"
  },
  "accepts": [
    {
      "scheme": "exact",
      "network": "eip155:8453",
      "amount": "12000",
      "asset": "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913",
      "payTo": "0x209693Bc6afc0C5328bA36FaF03C514EF312287C",
      "maxTimeoutSeconds": 60
    }
  ],
  "extensions": {
    "negotiation": {
      "info": {
        "version": 1,
        "offerEndpoint": "https://api.example.com/v1/negotiate",
        "acceptIndex": 0,
        "min": "6000",
        "volumeTiers": [
          { "minCalls": 1000,  "unitAmount": "9000" },
          { "minCalls": 10000, "unitAmount": "7000" }
        ],
        "tierScope": "commitment",
        "expiresIn": 300,
        "formats": ["eip712"],
        "maxCalls": 100000
      },
      "schema": { "...": "see schema/negotiation-extension.schema.json" }
    }
  }
}
```

---

## 5. The offer

### 5.1 Endpoint

`POST` to `offerEndpoint`, `Content-Type: application/json`, body is a single envelope:

```json
{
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
    "expiresAt": 1765680000,
    "nonce": "0x9f2c1a7b4e3d2c1b8a7968574635241302f1e0d9c8b7a6958473625140392f1e"
  },
  "signature": "0x8c1f...9a"
}
```

The `{format, payload, signature}` envelope is deliberately identical in shape to the
`offer-receipt` extension (§3.1 of that spec) so that implementations reuse one parser and
one verifier.

### 5.2 Payload fields

| Field | Type | Req | Description |
| --- | --- | --- | --- |
| `version` | integer | Yes | `1`. Selects the signing schema. |
| `resourceUrl` | string | Yes | Absolute URL of the resource being negotiated. MUST equal the resource the client is paying for. |
| `scheme` | string | Yes | Scheme the offer is valid under. |
| `network` | string | Yes | CAIP-2 network identifier. |
| `asset` | string | Yes | Token contract address. |
| `payTo` | string | Yes | Recipient. Binding this field prevents an offer from being replayed against a different merchant. |
| `buyer` | string | Yes (eip712) | Signer address; the party the agreement is bound to. |
| `calls` | integer | Yes | Quantity the client commits to at `unitAmount`. |
| `unitAmount` | string | Yes | Proposed price per call, atomic units. |
| `expiresAt` | integer | Yes | Unix seconds. The server MUST reject offers where `expiresAt <= now`. |
| `nonce` | string | Yes | 32-byte hex. Unique per buyer. Prevents a captured offer from being resubmitted. |

`calls` is a **statement of intent, not a transfer obligation**. Nothing in this extension
forces the buyer to consume the committed quantity, and nothing compensates the server if
the buyer does not. That asymmetry is intentional (see §10.2) and is the main economic
criticism this proposal has to answer.

### 5.3 Signing (format `eip712`)

Domain, EIP-712, fixed and **not** tied to the payment network (mirrors `offer-receipt` §4.5
step 3, which uses a static `chainId: 1`):

```
{ "name": "x402 negotiation", "version": "1", "chainId": 1 }
```

Types (normative; MUST NOT be transmitted on the wire):

```javascript
{
  "primaryType": "NegotiationOffer",
  "types": {
    "EIP712Domain": [
      { "name": "name",    "type": "string"  },
      { "name": "version", "type": "string"  },
      { "name": "chainId", "type": "uint256" }
    ],
    "NegotiationOffer": [
      { "name": "version",     "type": "uint256" },
      { "name": "resourceUrl", "type": "string"  },
      { "name": "scheme",      "type": "string"  },
      { "name": "network",     "type": "string"  },
      { "name": "asset",       "type": "string"  },
      { "name": "payTo",       "type": "string"  },
      { "name": "buyer",       "type": "address" },
      { "name": "calls",       "type": "uint256" },
      { "name": "unitAmount",  "type": "string"  },
      { "name": "expiresAt",   "type": "uint256" },
      { "name": "nonce",       "type": "bytes32" }
    ]
  }
}
```

`format: "jws"` is reserved: JSON Web Signature over the canonical JSON of `payload`, with
`kid` resolving to the buyer's key per `offer-receipt` §4.5.1's authorization approaches.
No design work has gone into it beyond reserving the name; treat it as undefined in v0.2.

### 5.4 What the server MUST verify

In this order (cheapest first, so an attacker cannot force expensive work):

1. Body parses and validates against `schema/negotiation-offer.schema.json` (also reachable
   as the alias `schema/offer.schema.json`).
2. `format` is in `info.formats`.
3. `resourceUrl`, `scheme`, `network`, `asset`, `payTo` match an entry this server serves.
4. `expiresAt > now`, and `expiresAt - now <= maxTimeoutSeconds` of the entry (an offer with
   a one-hour life is not a price signal, it is an option).
5. `nonce` unseen for this `buyer`.
6. Signature recovers to `payload.buyer`.
7. Rate limit for `buyer` (and for the source IP) not exceeded.

Only then does it evaluate price. Steps 1–6 are cheap and stateless except step 5; a server
SHOULD keep nonces in a TTL map keyed by `(buyer, nonce)` with TTL = the offer's lifetime.

---

## 6. The decision

### 6.1 Business outcomes are `200`

Every well-formed, correctly-signed, non-abusive offer receives `HTTP 200` and one of three
`decision` values. **Do not encode business outcomes as 4xx** — a `REJECT` is a successful
negotiation round in which the answer happened to be no, and 4xx would make it
indistinguishable from a malformed request to proxies, retry logic, and agent error
handling.

```json
{
  "version": 1,
  "decision": "COUNTER_OFFER",
  "reason": { "code": "below_floor_for_volume", "message": "8000 is below the 10000 tier price for 5000 calls" },
  "counter": {
    "unitAmount": "9000",
    "calls": 5000,
    "validUntil": 1765680300
  },
  "buyer": "0x1f2e3d4c5b6a798807162534435261708f9e0d1c"
}
```

| Field | Type | Present | Description |
| --- | --- | --- | --- |
| `version` | integer | always | `1`. |
| `decision` | string | always | `ACCEPT` \| `COUNTER_OFFER` \| `REJECT`. |
| `reason` | object | always | `{code, message}`. **Mandatory on every outcome**, including `ACCEPT`: a client that gets a price it did not expect needs to know why, and an `ACCEPT` without a reason hides whether the price came from a tier, from the floor, or from the server's discretion. The `code` is a stable machine-readable token; the `message` is human-facing and MAY change. An optional `details` object MAY carry extra machine-readable context. |
| `agreement` | object | `ACCEPT` | §6.2. |
| `quotedOffer` | object | `ACCEPT`, `COUNTER_OFFER` | A signed offer for the quoted terms (§6.3). |
| `counter` | object | `COUNTER_OFFER` | `{unitAmount, calls, validUntil}`. |
| `buyer` | string | always | Echo of the signer; lets the client detect a response mismatch. |

### 6.2 Agreement

```json
{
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
    "acceptIndex": 0
  }
}
```

`agreementId` MUST be unguessable and unique (it is used as an idempotency key, not as a
secret; but a guessable id lets an unrelated party burn another buyer's quota, so treat it
as opaque and ≥ 128 bits). `binding` declares which redemption profile applies (§7).

`boundTo` records the merchant entry the quote id was issued for. See §7.4.

### 6.3 `quotedOffer`

The server MUST return a `quotedOffer` on `ACCEPT` and on `COUNTER_OFFER`, in the existing
`offer-receipt` extension's signed-offer format (`format`, `payload`, `signature`):

- `payload.amount` = the agreed (or countered) `unitAmount`,
- `payload.calls` = the committed call count,
- `payload.validUntil` = the absolute unix timestamp at which the terms stop being valid,
- all other payload fields copied from the client's offer.

**Normative rule (the quoted terms are signed).** A server MUST NOT communicate a
negotiated price to a client in unsigned form. The `quotedOffer` is what makes the
price a verifiable artifact rather than an assertion.

**Normative rule (absolute expiry).** `payload.validUntil` MUST be an absolute unix
timestamp in seconds. A relative TTL MUST NOT be used, because a relative value cannot
be verified offline: the verifier would have to trust the issuer's clock and the
transport's latency, and the artifact would stop being verifiable the moment it
crosses a process boundary or is retried later.

**Normative rule (the signature binds the terms).** The signed payload MUST cover
`resourceUrl`, `scheme`, `network`, `asset`, `payTo`, `amount` and `calls`. A quote
that does not bind `payTo` can be replayed against a different merchant; a quote that
does not bind `calls` can have its quantity altered in flight.

A client MUST verify the signature before treating the terms as binding, and MAY verify
it offline: recovering the signer requires only the signed payload and the signature,
not a network round trip to the seller. The reference implementation exposes this as
`verify_server_offer()` in `reference/server.py` and exercises it in
`reference/test_flow.py`.

**Open question:** `offer-receipt`'s `amount` means "amount for the `accepts[]` entry",
which here means per-call rather than per-request. Either `offer-receipt` gains an
optional `quantity` field, or the two artifacts stay separate and the agreement is the
quantity carrier. v0.2 does the latter and flags the former (§11.3, Q2).

---

## 7. Redemption

The negotiated price has to survive from "agreement" to "payment" without inventing new
payment semantics. Two profiles are defined; a server picks one per resource and declares it
in `agreement.binding`.

### 7.1 Profile A — `requote` (works with `exact`) — the default

**Profile A is the default and the normative profile.** A server that implements this
extension MUST make Profile A available, and MUST NOT require a client to use anything
else to obtain a negotiated price.

The rationale is that Profile A requires **no new settlement machinery**. The negotiated
price is carried by the ordinary `accepts[].amount`, so:

- existing facilitators settle it without knowing this extension exists;
- existing client-side spend caps and per-call allowlists see the negotiated price, not
  the list price, and therefore still enforce the limit the buyer actually agreed to;
- existing receipt and audit tooling sees a normal `PaymentRequired` / `PaymentPayload`
  pair;
- no new scheme name enters the `scheme` field, so no new settlement mechanism is
  proposed.

A dedicated settlement scheme (e.g. `scheme: "negotiated"`) is explicitly **out of scope**
for this proposal. Proposing one would invite the settlement layer to grow a second
mechanism, and would require every facilitator to learn it, for no gain.

The client presents the agreement id on the resource request:

```http
POST /v1/text/extract HTTP/1.1
X402-Negotiation-Id: agr_01J9Z3K4M5N6P7Q8R9S0T1U2V3
```

The server answers `402` as usual, but with `accepts[0].amount` = the agreed `unitAmount`,
and echoes `extensions["negotiation"].info` containing:

```json
{ "version": 1, "agreementId": "agr_01J9Z...", "callsRemaining": 4999, "unitAmount": "8000" }
```

The client pays that amount through the ordinary `exact` flow. The server decrements
`callsRemaining` on successful settlement and invalidates the agreement at zero or at
`validUntil`, whichever comes first.

`X402-Negotiation-Id` is the only new wire artifact in this profile. Rationale: the price
must be visible *before* the client constructs `PaymentPayload`, so it cannot ride inside
`PaymentPayload`; and a custom header is cheaper for existing proxies than a query param
that collides with resource routing.

### 7.2 Profile B — `ceiling` (works with `upto`, `batch-settlement`)

`accepts[0].amount` stays the list price and acts as the cap. The client echoes the
agreement in `PaymentPayload.extensions["negotiation"].info`:

```json
{ "version": 1, "agreementId": "agr_01J9Z...", "unitAmount": "8000", "calls": 5000 }
```

The server settles at `unitAmount` (≤ cap) and the cap protects the client if the server
misbehaves. No new header, no re-quote round trip; the cost is that the client must
authorize the full list price. This is the profile that composes with `batch-settlement`'s
existing dynamic pricing.

Profile B is **optional and explicitly secondary**. It requires the client to authorize
the list price before it knows the negotiated one, which is in tension with a client's
own maximum-spend policy: a client that caps its per-call spend at the negotiated price
cannot use Profile B at all. It exists so that a server already using `upto` or
`batch-settlement` can support negotiation without changing its settlement path.

### 7.3 Why not put the price in `PaymentPayload` in profile A

Because the client would have to *guess* the amount before paying: `PaymentPayload.accepted.amount`
must match `accepts[].amount`, and a client that pays 8000 against a 12000 challenge is
simply underpaying. Re-quoting is the only way to keep `exact` semantics intact.

**The quote id MAY be echoed in `PaymentPayload.extensions.negotiation.info.agreementId`
(advisory).** The echo is an audit aid: a facilitator, receipt writer or auditor can
learn which agreement a settlement belongs to from the payment artifact alone, without
seeing the request headers. It is **not** a price selector:

- the `X402-Negotiation-Id` request header is authoritative; it is read before the
  client builds the payload and it decides `accepts[].amount`;
- a payload echo that disagrees with the header MUST be refused with
  `409 quote_binding_mismatch` (an agreement whose id was swapped in flight is an
  attempt to attribute a settlement to a different quote);
- an echo with no header MUST NOT be honoured as a price selector — the request is
  priced at the list price and a payment built for the negotiated amount is simply
  underpaying, so it is refused with `402 invalid_payment`.

A server that ignores the echo altogether is still conformant: it loses auditability,
not correctness.

### 7.4 What a quote id is bound to

A quote id is a **capability for one buyer against one merchant entry**, not a bearer
token. Whoever holds it can consume the agreement's remaining calls, so it MUST be bound
to both the entry it was issued for and the buyer it was issued to, and the binding MUST
travel with it so that a server can check it.

**Normative rule (binding is explicit).** An agreement MUST carry a `boundTo` object
naming the `(resourceUrl, scheme, network, asset, payTo, acceptIndex)` it was issued for,
**plus the `buyer` it was issued to**. A server MUST verify that the entry it is about to
serve matches `boundTo` before honouring the quote id, and MUST refuse with
`409 quote_binding_mismatch` if it does not.

Without this rule, a quote id issued for one resource could be replayed against another
resource or another merchant entry on the same host, at a price the buyer never agreed to.

**Normative rule (every field is compared).** A server MUST compare **every** field of
the tuple, not a subset. Checking `payTo`, `asset` and `network` but not `resourceUrl`,
`scheme` or `acceptIndex` is not a weaker form of this rule — it is a different and
insufficient one:

- `resourceUrl` stops a quote for `/v1/text/extract` being redeemed against `/v1/ocr`
  on the same host;
- `scheme` and `network` stop a quote agreed for `exact`/`eip155:8453` being redeemed
  as `upto` on another chain, where the facilitator would settle different terms than
  the buyer priced;
- `acceptIndex` stops a quote agreed against one entry of a multi-entry `accepts[]` being
  redeemed against a sibling entry with a different payTo.

A binding field the server cannot compare MUST NOT be advertised as bound. The
comparison MUST be against the entry **actually being served**.

**Normative rule (a quote id is not a bearer token for another buyer).** A quote id MUST
be bound to the buyer identity in the agreement. A server MUST reject a redemption whose
paying address differs from `agreement.buyer`, unless it has established that the
different identity is controlled by the same party.

The payer MUST be the address **recovered from the payment authorization signature**,
not a `buyer` field echoed in the request body, a header, or the payment payload — those
are attacker-controlled. Where a server supports delegated or sponsored payment, the
agreement MUST record the delegating buyer explicitly and the server MUST verify the
delegation rather than infer it from the presence of a quote id.

**Normative rule (a refused redemption consumes nothing).** A redemption refused for a
buyer mismatch MUST leave `callsRemaining` unchanged and MUST NOT record the payment
authorization's nonce as used. Otherwise the legitimate buyer loses their own quote and
the refused party's authorization is silently burned. Servers SHOULD answer "wrong buyer"
and "no such quote" alike, with `409 quote_binding_mismatch`, and SHOULD NOT
distinguish them in the response body.

### 7.5 Stale, unknown and exhausted quote ids

A client holds a quote id across retries, across a slow network, and across restarts. The
quote may have expired, been fully consumed, or never existed. The server has to answer
that situation, and the answer must not mislead the client.

**Normative rule (no silent fallback).** When a presented quote id cannot be honoured —
it is unknown, expired, or exhausted — the server MUST NOT silently fall back to the list
price. The client asked for a negotiated price; silently charging the list price would
look like the negotiation succeeded.

**Normative rule (fresh challenge).** Instead, the server MUST return a fresh `402`
`PaymentRequired` document that:

- carries `accepts[].amount` at the current list price, so the client can still proceed
  if it chooses to;
- still carries `extensions["negotiation"].info`, so the client can immediately
  re-negotiate rather than treating the response as a dead end;
- carries `info.reason` with one of `unknown_agreement`, `agreement_exhausted`,
  `offer_expired`, and `info.staleQuoteId` naming the offending id.

The response status is `402`, not `4xx`. The request was well-formed; the *state* of the
quote is what failed, and `402` keeps the client's retry path uniform.

**Normative rule (settlement is idempotent).** A client that retries a settlement it has
already sent MUST NOT be charged twice, and MUST NOT be told it is underpaying. The x402
`payment-identifier` extension already names the logical settlement; a server that
supports this extension MUST use it, if present, as the idempotency key:

- the first settlement with a given `payment-identifier` proceeds normally;
- a repeat with the same `payment-identifier`, the same amount **and the same payer**
  returns the original result, including the original `callsRemaining`, and MUST NOT
  consume a second call;
- a repeat with the same `payment-identifier` but a *different* amount MUST be refused
  with `409 payment_identifier_conflict`;
- a repeat with the same `payment-identifier` and the same amount but a *different payer*
  MUST be refused with `409 payment_identifier_payer_mismatch`.

A server MUST evaluate the idempotency check **before** the payment-nonce replay check,
because a legitimate retry reuses the same authorization nonce. The reference implementation
does exactly this.

**Normative rule (the idempotency record is bound to its payer).** An idempotency record
names a *logical settlement*, and a logical settlement belongs to one payer. A server MUST
NOT return a previously produced settlement result to a request whose payer it has not
established.

Concretely, the payer of a request is the address **recovered from the verified payment
authorization** — never a claim in a header, never the identifier itself. Therefore:

1. The server MUST verify the payment authorization **before** returning a cached
   result. A server MUST NOT short-circuit on an identifier match alone.
2. The idempotency record MUST carry the payer that produced it, and the server MUST
   compare the recovered payer against it.
3. A mismatch MUST be refused. The refusal MUST be a `409` with
   `payment_identifier_payer_mismatch`; it grants nothing, and it MUST NOT consume a
   call, burn a nonce, or return any part of the cached result.
4. A request whose authorization does not verify MUST be refused with
   `402 invalid_payment`, whatever the identifier says.

The failure this prevents is a free settlement. If the cached result is returned before
the authorization is verified, the identifier behaves as a bearer capability: any party
that learns the identifier value and the amount — from a log, a proxy, an error
message, or another payment in the same batch — receives the original settlement result
without paying for it. The server has then settled twice for one payment, and the
second settlement was free.

This is the same class of defect as the buyer-binding gap in §7.4, reached through a
different door. The two rules are one rule: **an identifier is a key, not a
credential.** §7.4 binds the quote id to a buyer; this section binds the settlement id
to a payer.

### 7.6 Atomic settlement

A server that decrements a committed call count MUST treat the decrement, the recording
of the payment authorization's nonce as used, and the recording of the idempotency result
as **one atomic operation**. These three facts MUST become visible together, or not at
all.

The failure this prevents is specific. If a server checks `callsRemaining > 0` under a
lock, releases it, verifies the signature, and only then re-acquires the lock to
decrement, two concurrent redemptions of the **last** remaining call can both pass the
check, both be answered `200`, and one decrement is lost. The buyer receives two settled
results for one committed call, and the server has silently over-promised capacity.

The same window exists between the idempotency lookup and the idempotency write: two
concurrent retries of the same `payment-identifier` can both miss the record and both
consume a call.

**Normative rule (atomic commit).** Therefore:

- the remaining-call check, the decrement, the nonce reservation and the idempotency
  record MUST be committed in a single critical section;
- the payment signature MUST be verified **before** that critical section is entered, so
  no lock is held across expensive work — but the nonce MUST NOT be recorded as used
  until that section commits it;
- a server MAY hold a reservation across an external facilitator call rather than
  committing immediately, in which case the reservation MUST be released if settlement
  fails, and that release MUST be atomic with the failure;
- the response returned to a retried request MUST be the original response, including the
  original `callsRemaining`, and MUST NOT consume an additional call.

A server that cannot make this atomic MUST NOT expose a committed call count. The
guarantee is the point of the extension: a committed call count that a concurrent
redemption can overrun is worse than no commitment at all, because the buyer has priced
against it.

**Normative rule (nonces are reserved, not burned).** Signature verification alone MUST
have no side effect. A server that records the nonce as used during verification denies
a legitimate retry that reuses the same authorization, and — because the idempotency
check must run before the nonce replay check — breaks the retry contract above.

### 7.7 What this extension does not propose

For the avoidance of doubt, this extension does **not** propose:

- a new `scheme` value, and therefore no new settlement mechanism (§7.1);
- any change to how funds move, to the facilitator, or to EIP-3009;
- refunds, chargebacks, escrow, slashing, reputation, or dispute arbitration — those
  belong to the settlement and application layers, not to price discovery;
- a buyer-identity or reputation system, which is what would make `cumulative` tier scope
  safe against volume splitting (§4.4).

---

## 8. State machine

```
                402 + extensions["negotiation"]
   IDLE ───────────────────────────────────────────► ADVERTISED
                                                       │
                                    client POSTs offer │
                                                       ▼
                                                    OFFERED
                                        ┌──────────────┼──────────────┐
                                ACCEPT  │       COUNTER_OFFER         │ REJECT
                                        ▼              │              ▼
                                    AGREED ◄───────────┘ (client accepts  REJECTED
                                        │                 counter, new nonce)  (terminal)
                     redeem n ≤ calls   │
                                        ▼
                                    REDEEMED ──callsRemaining == 0──► EXHAUSTED
                                        │
                            validUntil < now
                                        ▼
                                     EXPIRED
```

Transitions and who may cause them:

| From | To | Trigger | Notes |
| --- | --- | --- | --- |
| IDLE | ADVERTISED | server | Purely server-side; client does nothing. |
| ADVERTISED | OFFERED | client `POST` | Offer is signed and unexpired. |
| OFFERED | AGREED | server `ACCEPT` | Includes tier hits (§4.2). |
| OFFERED | REJECTED | server `REJECT` | Terminal for that `(buyer, nonce)`. |
| OFFERED | OFFERED | server `COUNTER_OFFER` | Client must re-sign with a **new nonce**; counters are not binding until accepted. |
| AGREED | REDEEMED | settlement | One call per settlement, unless a scheme settles several calls at once. |
| REDEEMED | EXHAUSTED | `callsRemaining == 0` | Server MUST refuse redemption after this. |
| AGREED/REDEEMED | EXPIRED | clock | No partial-refund semantics; unused quantity is simply lost (§10.2). |

State is server-local. Nothing is written onchain, and a facilitator has no part in it.

---

## 9. Error handling

### 9.1 Protocol errors (non-200)

| HTTP | `error.code` | When |
| --- | --- | --- |
| `400` | `malformed_offer` | Body is not a valid offer (schema violation). |
| `400` | `offer_expired` | `expiresAt <= now`, or `expiresAt` beyond the allowed window. |
| `401` | `bad_signature` | Signature does not recover to `payload.buyer`. |
| `409` | `duplicate_nonce` | `(buyer, nonce)` already seen. |
| `409` | `quote_binding_mismatch` | The quote id was issued for a different `(resourceUrl, scheme, network, asset, payTo, acceptIndex)` than the entry being served (§7.4). |
| `409` | `payment_identifier_conflict` | A `payment-identifier` was reused with a different amount (§7.5). |
| `409` | `payment_identifier_payer_mismatch` | A `payment-identifier` was replayed by a payer other than the one the record is bound to (§7.5). |
| `413` | `malformed_offer` | Request body too large. |
| `415` | `unsupported_format` | `format` not in `info.formats`. |
| `422` | `resource_not_negotiable` | The offer's `(resourceUrl, asset, payTo)` triple does not match a negotiable resource. |
| `429` | `rate_limited` | Per-buyer or per-IP budget exceeded. MUST include `Retry-After`. |
| `503` | `negotiation_unavailable` | Server temporarily not accepting offers; client SHOULD fall back to list price. |

Separately, on the **resource** request rather than the offer endpoint, a payment that
fails verification is answered with `402` and `error.code = "invalid_payment"` — the same
status as the ordinary x402 challenge, because from the client's point of view the payment
did not clear and a fresh challenge is the correct response.

**Note on stale quote ids.** A `X402-Negotiation-Id` naming an unknown, expired or
exhausted agreement is **not** a protocol error and is **not** answered with `4xx`. The
request was well-formed; the quote's state is what failed. The server answers with a
fresh `402` `PaymentRequired` that carries the current list price, the negotiation
advertisement, and `info.reason` naming the cause (§7.5). A `404` here would break the
client's fallback path and teach clients that a lost quote id is a dead end.

Error body:

```json
{ "error": { "code": "rate_limited", "message": "3 offers per 60s per buyer", "retryAfter": 42 } }
```

### 9.2 Business codes inside `200` `reason.code`

`accepted_at_tier` · `accepted_above_floor` · `below_floor` ·
`below_floor_for_volume` · `above_list_price` · `volume_below_minimum` ·
`volume_above_maximum` · `resource_not_negotiable`

`above_list_price` deserves a note: an offer **above** the list price is not an error, it is
a client bug, and the server MUST counter-offer *down* to the list price rather than accept
a windfall. Accepting it silently trains clients to overpay and poisons any price discovery
the server wanted from this mechanism.

### 9.3 Client fallback rule

If negotiation fails for **any** reason — `503`, `429`, a `REJECT`, an unreachable
`offerEndpoint` — the client MUST be able to proceed at the list price from the original
`402`. Negotiation MUST NOT become a hard dependency of the payment path. This is the single
most important compatibility property of the extension.

---

## 10. Security considerations

### 10.1 Threat table

| Threat | Mitigation |
| --- | --- |
| **Forged offer** — attacker signs as a victim to burn their quota or lock a price. | Signature over the full payload; `buyer` is recovered from the signature, never trusted from the body. Rate limits keyed on the recovered address. |
| **Replay** — a captured offer resubmitted to mint duplicate agreements. | `nonce` uniqueness per buyer, TTL-scoped; agreements are counted, not implicitly renewable. |
| **Cross-resource replay** — an offer for a cheap resource replayed against an expensive one. | `resourceUrl`, `asset`, `payTo`, `network`, `scheme` are all inside the signed payload and MUST be matched against the served resource. |
| **Option-holding** — client holds an agreement and sits on it, denying the server the ability to reprice. | `expiresAt` bound to `maxTimeoutSeconds`; `expiresIn` SHOULD be minutes, not days. |
| **DoS via signature work** | Verify cheap fields first (§5.4 order); rate limit before recovery where possible; recovery is ~50µs, so the real cost is bandwidth — cap body size (e.g. 8 KiB). |
| **DoS via negotiation spam** | Per-buyer and per-IP token buckets; a signed offer costs the sender a key, not money, so limits are the only defence. See §11.1. |
| **Quota burn** — attacker exhausts a competitor's `calls` allocation. | Agreements are per-`buyer` and require that buyer's signature; `callsRemaining` decrements only on settlement, never on offer. |
| **Price probing / scraping the demand curve** | The floor and tiers are public by construction; anything the server does not want public MUST NOT appear in `volumeTiers`. |
| **Clock skew** | `expiresAt` is absolute; servers SHOULD allow small skew (≤ 60s) when validating, and clients SHOULD prefer short windows. The server's signed `quotedOffer.validUntil` is also absolute, so it can be checked offline without trusting a relative TTL. |
| **Integer surprises** | `unitAmount` is a decimal string, not a number, exactly as in x402 core. `calls × unitAmount` MUST be computed in arbitrary precision and MUST be bounded by `maxCalls`. |
| **Quote id replayed on another resource or merchant** | The agreement carries `boundTo`; the server MUST check it against the entry it is about to serve and refuse with `409 quote_binding_mismatch` (§7.4). |
| **Stale quote silently charged at list price** | Forbidden. A stale/unknown/exhausted quote id produces a fresh `402` carrying the advertisement and `info.reason`, so the client can see that the negotiation did not apply (§7.5). |
| **Retried settlement charged twice** | Settlement is keyed by the x402 `payment-identifier`; a repeat with the same identifier, amount and payer returns the original result and consumes no additional call (§7.5). |
| **Free settlement via a leaked identifier** | The idempotency record is bound to the payer recovered from the verified authorization. A cached result is returned only to that payer; a different payer or an unverifiable signature is refused (§7.5). An identifier is a key, not a credential. |
| **Tampered server counter-offer** | The counter is returned in the same signed `quotedOffer` envelope as an accepted quote, binding `amount` and `calls`. A client MUST verify before accepting. |
| **Volume splitting to unlock a tier** | Acknowledged, not solved. `cumulative` scope is the server's counter per buyer identity; a buyer MAY split identities to defeat it. `commitment` scope exists because it is immune to this (§4.4, §11.1). |

### 10.2 Economic weaknesses (stated plainly)

1. **Commitments are unenforceable.** `calls` binds no funds. A buyer can negotiate 10,000
   calls at tier pricing and consume 3. Recourse is out of scope: it requires escrow or a
   clawback, both of which are settlement-layer concerns and out of scope here. Any server
   adopting this SHOULD price the tier as if the buyer will under-consume.
2. **Adverse selection.** Buyers with high willingness-to-pay do not negotiate. A server that
   accepts every offer at its floor earns the floor from exactly the customers it could have
   charged more. Tiers make this explicit rather than eliminating it.
3. **Free negotiation is free to abuse.** See §11.1. This is the known-weak spot of the whole
   design and it has no clean answer in v0.2.
4. **No privacy for the buyer.** In `eip712` format the buyer's address is the negotiation
   identity, and it is linkable across resources on the same server. A privacy-preserving
   variant would need blind signatures or an attestation relay; out of scope.

### 10.3 What must not go into this layer

Refunds, chargebacks, dispute arbitration, escrow, slashing, reputation, and delivery proof
are explicitly **not** part of negotiation. They belong to settlement (`auth-capture`,
`clearing`) or to an application layer above x402. A negotiation extension that grows a
refund clause stops being a pricing mechanism and becomes an under-specified exchange.

---

## 11. Known weaknesses and open design questions

### 11.1 The free-lunch problem (unresolved)

Should a negotiation request itself cost money?

- **Free** (v0.2 default): zero friction, but any agent can spam offers. Server cost is one
  ECDSA recovery plus state per nonce; at 1k req/s that is a real bill, and rate limits are
  trivially defeated by generating fresh keys (Sybil). Since `buyer` is just an address, key
  generation is free.
- **Paid**: a micro-payment (or a facilitator-issued voucher) per offer kills Sybil spam but
  adds a payment round-trip *before* the payment, plus a refund path when the offer is
  rejected, which is its own can of worms.
- **Middle ground worth discussing**: bound the damage instead of pricing the request —
  cap per-IP offers, make `expiresIn` short, require the offer to be at or above a
  "serious" threshold (e.g. `calls >= minCalls` of the lowest tier) so only buyers with real
  volume can participate at all, and let tier hits be answered from a stateless table so the
  common case costs no storage.

v0.2 ships the middle ground and does not claim it is sufficient.

### 11.2 Other open questions

- **Extension vs scheme.** *Resolved in v0.2 in favour of extension* — see §0 row 1 and
  §7.1. Profile A is the normative profile, and a dedicated `negotiated` scheme is
  explicitly out of scope. What remains open is whether the ecosystem wants the *optional*
  Profile B (`ceiling`) at all, given that it forces the client to authorize the list
  price.
- **Counter-offer rounds.** §8 allows unlimited counters (one per nonce). Reasonable servers
  will cap rounds; the spec does not define a counter, and probably should.
- **Multi-buyer aggregation.** Several agents pooling calls into one agreement is a natural
  next step and is entirely undefined here.
- **Facilitator visibility.** A facilitator sees the settled amount but not the agreement, so
  it cannot tell a negotiated discount from an underpayment. That is fine today (the server
  is the price authority) but blocks any facilitator-side price policy.
- **Where the tier counter lives.** §4.4 defines the *rule* for tier accounting, but not
  where the counter is stored. A stateless server cannot offer `cumulative` scope without
  external state, and a stateful one has to decide what happens on failover. This is the
  main operational cost of `cumulative` and is a reason `commitment` is the default.

### 11.3 Questions for maintainers (updated for v0.2)

Question 1 from v0.1 was discussed in the 2026-12-15 issue comment by `minia2auk`
(community contributor, not a maintainer): the extension form is preferred, with the
negotiated price reduced to `accepts[].amount` at the 402 door. v0.2 implements exactly
that and makes it normative (§7.1). The remaining questions:

1. ~~Should this be an extension or a scheme?~~ **Answered by a community contributor on
   2026-12-15 — extension.** Maintainer confirmation is still wanted. Does that answer
   extend to the optional Profile B (`ceiling`), or should v0.3 drop Profile B entirely
   and ship Profile A only?
2. Profile A introduces one request header (`X402-Negotiation-Id`) and a re-quote round trip.
   Is that preferable to Profile B's approach of reusing `upto`/`batch-settlement` caps, given
   that Profile B forces the client to authorize the list price?
3. Should the buyer's offer be signed with the existing `http-message-signatures` extension
   (RFC 9421) instead of a standalone EIP-712 envelope? Reuse beats novelty, but RFC 9421
   covers the *HTTP request*, not the *terms*, which makes it awkward for an artifact that
   must be verifiable later and offline.
4. The server's reply is signed with a standalone EIP-712 `Offer` type (§6.3). Should that
   reuse the `offer-receipt` extension's existing signed-offer type verbatim, so that
   `offer-receipt` gains an optional `calls` field instead of this proposal defining a
   second signed-offer type?
5. Is `tierScope` the right name and the right split? An alternative is to require
   `minCalls` to carry its own window (e.g. `minCalls: 1000, windowSeconds: 2592000`)
   so that different tiers can have different windows.

---

## 12. Compatibility

| Concern | Behaviour |
| --- | --- |
| Server without the extension | Unchanged. No new fields, no new endpoints. |
| Client without the extension | Unchanged. It never sees `extensions["negotiation"]` unless the server added it, and ignores unknown extension keys per x402 v2 §5.1.2. |
| Client that implements it against a non-supporting server | Field absent → client pays list price. |
| Server that implements it with a non-supporting client | The extra `extensions` entry is inert data. Tier prices are never applied because the client never sends an agreement id. |
| v1 | Not supported. v1 has no `extensions.info` advertisement path; a v1 shim would have to overload `extra` and is deliberately out of scope. |
| Facilitators | Unaffected. No new `PaymentPayload` fields are required in Profile A; Profile B adds only an echoed extension. |
| Proxies / caches | `402` bodies grow by a few hundred bytes; `X402-Negotiation-Id` must be forwarded. Caches keyed on the resource URL MUST vary on that header. |

---

## 13. Authorization and authenticity of the decision

An `ACCEPT` is only useful if the client can prove later that the server agreed. Two levels:

- **Transport-level**: ordinary TLS. Sufficient for immediate redemption; useless for
  showing a third party what was agreed.
- **Signed agreement** (`quotedOffer`, §6.3): a signed offer carrying the agreed
  `amount`, the committed `calls`, and an absolute `validUntil`. The server MUST return it
  on both `ACCEPT` and `COUNTER_OFFER`. Clients SHOULD request and store it when the
  negotiated amount matters for accounting or dispute resolution, and MUST be able to
  verify it offline (§6.3). Signer authorization follows `offer-receipt` §4.5.1
  verbatim — that is, the signing key must be bound to the service identity (payTo key,
  `did:web`, DNS TXT, or an external registry).

v0.2 does not define a separate signature format for the agreement. Reusing the
`offer-receipt` shape is the point: this extension should not introduce a second signing
scheme into the ecosystem.

---

## 14. Reference implementation

`reference/server.py` (in this repository) is a dependency-light reference used to validate
this document. It is not production code and does not settle anything onchain. It
implements:

- a 402 challenge carrying `extensions["negotiation"]`, including `tierScope`;
- `POST /v1/negotiate` with EIP-712 verification, nonce tracking, rate limiting, and all
  three decisions;
- Profile A redemption via `X402-Negotiation-Id`, with `callsRemaining` accounting;
- advisory `agreementId` echo in `PaymentPayload.extensions.negotiation.info`, with a
  `409 quote_binding_mismatch` when header and payload disagree;
- quote-id binding (`boundTo`) with `409 quote_binding_mismatch` on mismatch;
- fresh-402 handling for stale, unknown and exhausted quote ids, carrying `info.reason`;
- settlement idempotency keyed on the x402 `payment-identifier`, evaluated **before** the
  nonce replay check, with the record **bound to its payer** so that a cached result is
  returned only to the payer that produced it (§7.5);
- a signed `quotedOffer` on both `ACCEPT` and `COUNTER_OFFER`, verifiable offline via
  `verify_server_offer()`;
- both tier accounting scopes (`commitment`, `cumulative`), selectable with
  `X402NEG_TIER_SCOPE` and `X402NEG_TIER_WINDOW`.

### 14.1 Tests

| Command | What it proves |
| --- | --- |
| `python reference/test_flow.py` | The full protocol surface: advertisement, all three decisions, schema validation of every response, signature and tamper rejection, nonce replay, rate limiting, foreign resources, Profile A re-quote, settlement, settlement replay, stale-quote fresh 402, offline verification of the signed quote, payment-identifier idempotency, and the advisory `agreementId` echo (matching, conflicting, echo-only). 41 checks. |
| `python reference/test_tier_scope.py` | That `tierScope` is behaviourally real: under `cumulative`, a buyer with settled history is priced differently from a fresh buyer making the identical offer, and under `commitment` both are priced identically. 9 checks. |
| `python reference/test_schemas.py` | That the published JSON Schemas *enforce* the normative rules in this document — tier scope is mandatory when tiers are advertised, `tierWindow` is mandatory under `cumulative`, every decision carries a reason, `quotedOffer` is mandatory on `ACCEPT` and `COUNTER_OFFER`, its payload carries the signed quantity and an absolute `validUntil`, and no unsigned field can ride along. 39 checks. |
| `python reference/test_binding.py` | That the three defects fixed in 0.4 stay fixed: a different payer cannot redeem another buyer's quote id, and a refusal consumes neither a call nor the nonce; each of the six `boundTo` fields is compared, with a negative row per field; concurrent redemptions of the last remaining call produce exactly one `200`; and concurrent retries of one `payment-identifier` consume exactly one call. 19 checks. |
| `python reference/test_idempotency_binding.py` | That the fourth defect fixed in 0.5 stays fixed: the idempotency record is bound to its payer. A different payer replaying the identifier is refused with `409 payment_identifier_payer_mismatch`; an unverifiable signature is refused with `402 invalid_payment`; the legitimate payer still receives the original result and consumes no extra call. Fails 3 of 7 checks against the 0.4 implementation. 7 checks. |

All five suites are self-contained: they start the server on a spare port, sign real
EIP-712 payloads, and assert against live HTTP responses. `test_flow.py` asks the OS for
an ephemeral free port by default (override with `X402NEG_PORT`), so it cannot attach to a
reference server already listening on 8767 and inherit its in-memory state.

```console
$ python reference/test_flow.py
...
41/41 checks passed

$ python reference/test_tier_scope.py
...
9/9 checks passed

$ python reference/test_schemas.py
...
39/39 checks passed

$ python reference/test_binding.py
...
19/19 checks passed

$ python reference/test_idempotency_binding.py
...
7/7 checks passed
```

**The 0.5 fix was verified against the previous implementation, not assumed.**
`reference/test_idempotency_binding.py` was run against the 0.4 `reference/server.py`
before the fix and failed 3 of 7 checks: a different payer replaying the identifier
received the cached `200` (HTTP 200, `payment_identifier_payer_mismatch` absent), and so
did a request carrying an unverifiable signature. Against 0.5 all 7 pass.

**The 0.4 fixes were verified against the previous implementation, not assumed.**
Restoring the pre-fix `reference/server.py` and running the new suite against it fails
the buyer-binding checks, and a concurrency probe over 8 rounds against the pre-fix
server showed it answering `200` **twice, and once four times, for a single remaining
call** in 3 of 8 runs; the fixed server answered `200` exactly once in 8 of 8 runs.

### 14.2 Running the reference server

The reference server is a plain `http.server` application with no external dependencies beyond
`eth-account`. To run it locally:

```bash
python reference/server.py --host 127.0.0.1 --port 8767
```

`deploy/x402-negotiation-ref.service` is a ready-made systemd unit that runs it on
`127.0.0.1:8767`. `deploy/make_signed.py` and `deploy/make_payment.py` produce the signed
offer and payment bodies used to drive it with plain `curl`:

```bash
python deploy/make_signed.py --out /tmp/neg
python deploy/make_payment.py --keys /tmp/neg --amount 9000 --out /tmp/neg/pay.txt
curl -s -X POST http://127.0.0.1:8767/v1/negotiate \
  -H 'Content-Type: application/json' --data @/tmp/neg/offer_a.json
```

Both helpers write to the directory you name and never print key material to stdout.

## 15. Appendix — full example round trip

```http
POST /v1/text/extract HTTP/1.1
```
```http
HTTP/1.1 402 Payment Required
Content-Type: application/json
PAYMENT-REQUIRED: <base64 PaymentRequired>

{ ... §4.5 ... }
```

```http
POST /v1/negotiate HTTP/1.1
Content-Type: application/json

{ "format": "eip712", "payload": { "calls": 5000, "unitAmount": "8000", ... }, "signature": "0x..." }
```

```http
HTTP/1.1 200 OK

{
  "version": 1,
  "decision": "COUNTER_OFFER",
  "reason": { "code": "below_floor_for_volume", "message": "8000 below the 10000-call tier price of 7000" },
  "counter": { "unitAmount": "8500", "calls": 5000, "validUntil": 1765680300 },
  "quotedOffer": {
    "format": "eip712",
    "payload": {
      "version": 1,
      "resourceUrl": "https://api.example.com/v1/text/extract",
      "scheme": "exact",
      "network": "eip155:8453",
      "asset": "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913",
      "payTo": "0x209693Bc6afc0C5328bA36FaF03C514EF312287C",
      "amount": "8500",
      "calls": 5000,
      "validUntil": 1765680300
    },
    "signature": "0x8c1f...9a"
  },
  "buyer": "0x1f2e..."
}
```

Client re-signs at 8500 with a new nonce → `ACCEPT` → agreement → next resource request
carries `X402-Negotiation-Id` → 402 with `amount = "8500"` → pay `exact` → 200.

If the quote id has expired by then, the server answers with a fresh 402 carrying the
advertisement and `info.reason: "offer_expired"`, so the client can re-negotiate rather
than being silently charged 12000.

---

## 16. Version history

| Version | Date | Change |
| --- | --- | --- |
| 0.6 | 2026-12-16 | Adds §17, a table of the venues where the proposal is under discussion, including the Technical Steering Committee agenda topic ([tsc#23](https://github.com/x402-foundation/tsc/issues/23)). No wire format, normative rule or behaviour changed. |
| 0.1 | 2026-12-13 | Initial draft: advertisement, offer, decision, agreement, two redemption profiles, threat table, stated weaknesses. |
| 0.3 | 2026-12-16 | Corrects attribution of the 2026-12-15 comment (community contributor, not a maintainer). Specifies the advisory `agreementId` echo inside `PaymentPayload.extensions` and the `409 quote_binding_mismatch` / `402 invalid_payment` rules for it (§7.3); reference implementation and `test_flow.py` extended to 41 checks (89 across the three suites). Upstream-styled spec draft added at `upstream/extension-negotiation.md`. |
| 0.2 | 2026-12-16 | Answers the four objections raised in the 2026-12-15 issue comment by `minia2auk` (community contributor, not a maintainer). Profile A made normative and a dedicated scheme ruled out (§7.1, §7.7). Quote-id binding, stale-quote fresh-402 and settlement idempotency added (§7.4, §7.5). Signed quote on both `ACCEPT` and `COUNTER_OFFER`, absolute `validUntil`, quantity bound into the signature (§6.3). Tier accounting scope, window and counter ownership specified and implemented (§4.4). Advisory `agreementId` echo in `PaymentPayload.extensions` specified (§7.3). Schemas and reference implementation updated; 89 executable checks across three suites now cover the new behaviour. |
| 0.5 | 2026-12-16 | Fixes the fourth implementation defect, reported against the reference implementation by `minia2auk` in the 2026-12-16T01:07Z comment on [#4710](https://github.com/x402-foundation/x402/issues/4710) (community contributor, not a maintainer): **the `payment-identifier` idempotency fast path returned the cached settlement result before the payment authorization was verified**, making the identifier a bearer capability — anyone who learned the identifier value and the amount received the original settlement result without paying. The idempotency record now carries the `payer` that produced it; the authorization is verified first, the payer is recovered from the signature, and the cached result is returned only to that payer. A different payer is refused with `409 payment_identifier_payer_mismatch`; an unverifiable signature is refused with `402 invalid_payment`. New normative text in §7.5 and a new threat row in §10.1; `reference/test_idempotency_binding.py` added with 7 checks that fail 3 of 7 against the 0.4 implementation (115 across the five suites). |
| 0.4 | 2026-12-16 | Fixes three implementation defects reported against the reference implementation by `minia2auk` in the 2026-12-16 comment on [#4710](https://github.com/x402-foundation/x402/issues/4710) (community contributor, not a maintainer). (1) **Buyer binding was stated but not checked** — `boundTo` now carries `buyer`, and redemption compares the address *recovered from the payment signature* against `agreement.buyer`; a refusal consumes neither a call nor the nonce (§7.4). (2) **`boundTo` verification was narrower than the document** — all six binding fields are now compared, not three; a negative test row exists per field (§7.4). (3) **`callsRemaining`, nonce and idempotency were not atomic** — they are now committed in one critical section, so concurrent redemptions of the last call cannot both succeed (§7.6). New normative text in §7.4 and §7.6; `reference/test_binding.py` added with 19 checks covering all three defects (108 across the four suites). `boundTo` schema tightened to require all seven fields and reject extras. |


---

## 17. Where this is being discussed

This is a proposal, so the discussion is the deliverable. Every venue below is live and
linked; none of them is a vanity mirror.

| Venue | What it is | Link |
| --- | --- | --- |
| Upstream feature issue | The proposal itself, with the design questions, and the review thread that produced versions 0.2, 0.4 and 0.5 | [#4710](https://github.com/x402-foundation/x402/issues/4710) |
| Upstream PR | Adds this document as `specs/extensions/extension-negotiation.md`, so the change is visible as a diff against the spec tree | [#4749](https://github.com/x402-foundation/x402/pull/4749) |
| Technical Steering Committee | Agenda topic: the four open design questions (§11.3) put to the TSC | [tsc#23](https://github.com/x402-foundation/tsc/issues/23) |
| A2A x402 extension | The same idea in the agent-to-agent context, where a buyer is an agent rather than a client | [a2a-x402#253](https://github.com/google-agentic-commerce/a2a-x402/issues/253) |
| This repository | The full draft, the schemas, the reference implementation and its executable checks | `oleenwang/x402-negotiation` |

**If you are a maintainer and want to close this out**: the questions in §11.3 are the ones
that need answers. A short answer to any one of them, in the issue, is more useful than a
merge, and closing the issue with "not planned" is a perfectly good outcome for a proposal.

---

## 18. License

This proposal and its reference implementation are released under the Apache License 2.0
(see [`LICENSE`](LICENSE)), matching the license of the `x402-foundation/x402` repository it
proposes changes to.
