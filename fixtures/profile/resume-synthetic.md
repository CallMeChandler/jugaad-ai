# Meera Kulkarni (SYNTHETIC TEST PERSONA — not a real person)

Backend engineer · Pune, India (fictional) · meera.synthetic@example.invalid

## Summary

Backend engineer with four years of experience building payment and ledger services in Python and Go. Focus on reliability, idempotent APIs and PostgreSQL performance.

## Experience

### Ledgerline Payments (fictional company) — Software Engineer II, 2023–2025

- Designed an idempotent payout API using idempotency keys stored in PostgreSQL with a unique constraint; duplicate payout incidents dropped from 11 per quarter to 0 over two quarters.
- Led migration of the reconciliation job from a nightly cron to an event-driven worker on Kafka; end-to-end reconciliation delay fell from about 24 hours to under 15 minutes.
- Introduced a read-through Redis cache for merchant configuration with 60-second TTL and explicit invalidation on update; p95 latency of the checkout config endpoint fell from 180 ms to 35 ms.
- Mentored two junior engineers through their first on-call rotations and wrote the team's incident runbook template.
- Disagreed with a product manager about launching without rate limits; proposed a one-week compromise with per-merchant token buckets, which shipped on schedule.

### Tiffinbox (fictional company) — Software Engineer, 2021–2023

- Built order-assignment service in Python/FastAPI handling about 40 requests per second at peak.
- Reduced a slow PostgreSQL report query from 9 s to 400 ms by adding a composite index and rewriting a correlated subquery as a join.
- Wrote property-based tests for the delivery-fee calculator that found two rounding bugs before release.

## Education

B.Tech in Computer Engineering, fictional Institute of Technology, 2021.

## Skills

Python, Go, PostgreSQL, Redis, Kafka, Docker, FastAPI, gRPC, observability with OpenTelemetry.
