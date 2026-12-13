# Examples

These three files are captured I/O from `reference/server.py`, produced by
`reference/test_flow.py`. They are not hand-written:

- `01-accept.json` — 5,000 calls at 9,000 atomic, which meets the advertised
  `{minCalls: 1000, unitAmount: 9000}` tier → `ACCEPT` with an agreement and a
  server-signed `quotedOffer`.
- `02-counter-offer.json` — 5,000 calls at 8,000 atomic, below that tier → `COUNTER_OFFER`
  at 8,500 (midpoint, rounded up, never below the floor).
- `03-reject.json` — 500 calls at 5,000 atomic, below the advertised floor of 6,000 →
  `REJECT` with `reason.code = below_floor`, **HTTP 200**.

Each file is `{"request": <signed NegotiationOffer>, "response": <decision>}`.

The buyer addresses and signatures are real signatures from ephemeral keys generated
inside the test run; the private keys were never written anywhere and the addresses hold
nothing. Re-running the test produces new signatures with the same shape.

The `accept` example's `quotedOffer` is signed by the reference server's own key, which
that process prints at startup and exposes on `GET /health`. It is an `offer-receipt`
format artifact, so it can be verified with that extension's verifier unchanged.
