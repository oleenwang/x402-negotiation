# Negotiation Extension for x402 — Draft Proposal

**Status:** Draft / discussion proposal. Not an x402 specification.
**Target:** `x402-foundation/x402`, `specs/extensions/` (as `extension-negotiation.md`) if accepted.
**Version:** 0.1 (2026-12-13)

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

### 4.3 Example advertisement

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
No design work has gone into it beyond reserving the name; treat it as undefined in v0.1.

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
| `reason` | object | always | `{code, message, details?}`. `code` is the machine-readable field. |
| `agreement` | object | `ACCEPT` | §6.2. |
| `quotedOffer` | object | `ACCEPT`, SHOULD | A signed `offer-receipt` offer for the agreed terms (§6.3). |
| `counter` | object | `COUNTER_OFFER` | `{unitAmount, calls, validUntil}`. |
| `buyer` | string | always | Echo of the signer; lets the client detect a response mismatch. |

### 6.2 Agreement

```json
{
  "agreementId": "agr_01J9Z3K4M5N6P7Q8R9S0T1U2V3",
  "resourceUrl": "https://api.example.com/v1/text/extract",
  "buyer": "0x1f2e3d4c5b6a798807162534435261708f9e0d1c",
  "unitAmount": "8000",
  "calls": 5000,
  "callsRemaining": 5000,
  "validUntil": 1765680300,
  "binding": "requote"
}
```

`agreementId` MUST be unguessable and unique (it is used as an idempotency key, not as a
secret; but a guessable id lets an unrelated party burn another buyer's quota, so treat it
as opaque and ≥ 128 bits). `binding` declares which redemption profile applies (§7).

### 6.3 `quotedOffer`

On `ACCEPT`, the server SHOULD return a `quotedOffer` in the existing `offer-receipt`
extension's signed-offer format (`format`, `payload`, `signature`), with:

- `payload.amount` = the agreed `unitAmount`,
- `payload.validUntil` = `agreement.validUntil`,
- all other payload fields copied from the client's offer.

This gives the client a server-signed artifact it can verify offline and present later.
**Open question:** `offer-receipt`'s `amount` means "amount for the `accepts[]` entry", which
here means per-call rather than per-request. Either `offer-receipt` gains an optional
`quantity` field, or the two artifacts stay separate and the agreement is the quantity
carrier. v0.1 does the latter and flags the former (§11.3, Q2).

---

## 7. Redemption

The negotiated price has to survive from "agreement" to "payment" without inventing new
payment semantics. Two profiles are defined; a server picks one per resource and declares it
in `agreement.binding`.

### 7.1 Profile A — `requote` (works with `exact`)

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

### 7.3 Why not put the price in `PaymentPayload` in profile A

Because the client would have to *guess* the amount before paying: `PaymentPayload.accepted.amount`
must match `accepts[].amount`, and a client that pays 8000 against a 12000 challenge is
simply underpaying. Re-quoting is the only way to keep `exact` semantics intact.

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
| `404` | `unknown_agreement` | `X402-Negotiation-Id` names an agreement this server did not issue or has pruned. |
| `409` | `duplicate_nonce` | `(buyer, nonce)` already seen. Also used when redeeming an exhausted agreement. |
| `415` | `unsupported_format` | `format` not in `info.formats`. |
| `422` | `resource_not_negotiable` | The offer's `(resourceUrl, asset, payTo)` triple does not match a negotiable resource. |
| `429` | `rate_limited` | Per-buyer or per-IP budget exceeded. MUST include `Retry-After`. |
| `503` | `negotiation_unavailable` | Server temporarily not accepting offers; client SHOULD fall back to list price. |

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
| **Clock skew** | `expiresAt` is absolute; servers SHOULD allow small skew (≤ 60s) when validating, and clients SHOULD prefer short windows. |
| **Integer surprises** | `unitAmount` is a decimal string, not a number, exactly as in x402 core. `calls × unitAmount` MUST be computed in arbitrary precision and MUST be bounded by `maxCalls`. |

### 10.2 Economic weaknesses (stated plainly)

1. **Commitments are unenforceable.** `calls` binds no funds. A buyer can negotiate 10,000
   calls at tier pricing and consume 3. Recourse is out of scope: it requires escrow or a
   clawback, both of which are settlement-layer concerns and out of scope here. Any server
   adopting this SHOULD price the tier as if the buyer will under-consume.
2. **Adverse selection.** Buyers with high willingness-to-pay do not negotiate. A server that
   accepts every offer at its floor earns the floor from exactly the customers it could have
   charged more. Tiers make this explicit rather than eliminating it.
3. **Free negotiation is free to abuse.** See §11.1. This is the known-weak spot of the whole
   design and it has no clean answer in v0.1.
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

- **Free** (v0.1 default): zero friction, but any agent can spam offers. Server cost is one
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

v0.1 ships the middle ground and does not claim it is sufficient.

### 11.2 Other open questions

- **Extension vs scheme.** A `negotiated-exact` scheme that folds the agreement into
  `PaymentRequirements.extra` would avoid the new header in Profile A but couples pricing to
  one payment scheme. Extension is less invasive; scheme is more enforceable.
- **Counter-offer rounds.** §8 allows unlimited counters (one per nonce). Reasonable servers
  will cap rounds; the spec does not define a counter, and probably should.
- **Multi-buyer aggregation.** Several agents pooling calls into one agreement is a natural
  next step and is entirely undefined here.
- **Facilitator visibility.** A facilitator sees the settled amount but not the agreement, so
  it cannot tell a negotiated discount from an underpayment. That is fine today (the server
  is the price authority) but blocks any facilitator-side price policy.

### 11.3 Questions for maintainers (the ones I actually want answered)

1. Should this be an **extension** at all, or does it belong as a **scheme**
   (`negotiated-exact`) so the price is enforceable inside `PaymentRequirements`?
2. Profile A introduces one request header (`X402-Negotiation-Id`) and a re-quote round trip.
   Is that preferable to Profile B's approach of reusing `upto`/`batch-settlement` caps, given
   that Profile B forces the client to authorize the list price?
3. Should the buyer's offer be signed with the existing `http-message-signatures` extension
   (RFC 9421) instead of a standalone EIP-712 envelope? Reuse beats novelty, but RFC 9421
   covers the *HTTP request*, not the *terms*, which makes it awkward for an artifact that
   must be verifiable later and offline.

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
- **Signed agreement** (`quotedOffer`, §6.3): an `offer-receipt`-compatible signed offer with
  `validUntil`. Clients SHOULD request and store it when the negotiated amount matters for
  accounting or dispute resolution. Signer authorization follows `offer-receipt` §4.5.1
  verbatim — that is, the signing key must be bound to the service identity (payTo key,
  `did:web`, DNS TXT, or an external registry).

v0.1 does not define a separate signature format for the agreement. Reusing `offer-receipt`
is the point: this extension should not introduce a second signing scheme into the ecosystem.

---

## 14. Reference implementation

`reference/server.py` (in this repository) is a dependency-light reference used to validate
this document. It is not production code and does not settle anything onchain. It
implements:

- a 402 challenge carrying `extensions["negotiation"]`;
- `POST /v1/negotiate` with EIP-712 verification, nonce tracking, rate limiting, and all
  three decisions;
- Profile A redemption via `X402-Negotiation-Id`, with `callsRemaining` accounting.

Run `reference/test_flow.py` to exercise accept / counter / reject / replay / rate-limit
paths against it.

## 15. Appendix — full example round trip

```http
POST /v1/text/extract HTTP/1.1
```
```http
HTTP/1.1 402 Payment Required
Content-Type: application/json
PAYMENT-REQUIRED: <base64 PaymentRequired>

{ ... §4.3 ... }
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
  "buyer": "0x1f2e..."
}
```

Client re-signs at 8500 with a new nonce → `ACCEPT` → agreement → next resource request
carries `X402-Negotiation-Id` → 402 with `amount = "8500"` → pay `exact` → 200.

---

## 16. Version history

| Version | Date | Change |
| --- | --- | --- |
| 0.1 | 2026-12-13 | Initial draft: advertisement, offer, decision, agreement, two redemption profiles, threat table, stated weaknesses. |
