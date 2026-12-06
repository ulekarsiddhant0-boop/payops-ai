# 005 — Persist a bounded Go ledger posting intent

## Decision

Track up to 24 synthetic capture proofs per merchant. Select eligible captures deterministically. Prioritize `PAY-1043` and exclude fixture observations whose amounts, currencies, or entries disagree with the capture. Commit an application intent before contacting the Go service. Reuse the existing SHA-256 key derived from the merchant, payment identifier, amount, and currency at every attempt.

Verify the posted transfer against both of its account histories. Link the evidence, mark the intent complete, and write the audit event in one application transaction. Retain pending intent state after failures. Startup and the authorized ledger recovery endpoint can retry it. Deliberate synthetic resets clear the local selection while the same financial tuple still reuses its upstream key.

## Guarantees

The Go service deduplicates its account and deposit operations. The application serializes linkage and records one successful local audit event per committed transition. Requests across the HTTP boundary can run more than once. The services commit independently, so a committed upstream proof may exist before a recovering application attaches it. A linked journal that cannot be read is surfaced as missing or unavailable. Cached identity and observation time remain visible with cached provenance, and the application excludes cached amounts from financial decisions.

## Scope and recovery checks

The coverage statistic measures active application links. The sample status shows current retrieval for the featured journal. The offline benchmark uses fixture evidence. This proof integrates gross captures. Refunds continue to affect local reconciliation through deterministic refund records.

Tests cover a committed upstream journal with a lost response, a local failure before committing the attachment, a restarted database client, concurrent retry, missing local linkage, upstream outage, and a missing upstream journal. The integration workflow uses the pinned native Go service when available.

## Implementation

See [ledger_linkage.py](../../backend/app/ledger_linkage.py), the [linkage migration](../../backend/migrations/005_ledger_linkage.sql), [ledger client](../../backend/app/ledger.py), and [finance recovery tests](../../backend/tests/test_finance_core.py).
