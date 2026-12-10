# ratelimit-service (synthetic fixture)

Synthetic demo repository used by Jugaad AI's **mock GitHub** mode. It is not a
real project and contains no real credentials.

A small token-bucket rate limiter exposed over HTTP. Built to practise talking
about design trade-offs: per-key buckets, clock injection for tests, and a
Redis-backed store for multiple replicas.

## Results (synthetic)

- Cut p99 latency of the limiter check from 4.1 ms to 0.9 ms by batching Redis
  calls with a Lua script.
- Added property-based tests that found an off-by-one in refill timing.
