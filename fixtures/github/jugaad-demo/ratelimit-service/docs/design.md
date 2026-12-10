# Design notes (synthetic fixture)

## Why a token bucket

Bursty clients need short bursts without exceeding a sustained rate. A token
bucket allows `capacity` requests at once and refills at `refill_per_s`.

## Multi-replica consistency

Per-process buckets over-admit when the service scales out. The Redis store runs
the check as one Lua script so the read-modify-write is atomic across replicas.

## Trade-offs

- Redis adds a network hop (~0.5 ms); local buckets are used as a first pass.
- Clock skew between replicas does not matter because Redis time is not used;
  the caller passes `now_ms`, so tests inject a fake clock.
