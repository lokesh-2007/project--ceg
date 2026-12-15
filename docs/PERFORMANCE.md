# Performance Notes

Measured with `python scripts/bench.py --payments N`. One process, in-memory SQLite, single thread.
These numbers show how the code scales. They are **not** production capacity figures. PostgreSQL under
concurrent load has not been measured.

## Results (milliseconds, best of runs)

| Operation | 20,000 payments | 80,000 payments | Before optimization (20,000) |
|---|---|---|---|
| List first page (50 cases) | 0.2 | 0.2 | 8.9 |
| List deep page (cursor) | 0.2 | 0.2 | not measured (benchmark was wrong) |
| Case detail | 0.1 | 0.0 | 1.2 |
| Sweep (claim and tick a batch of 50) | 87 | 390 | 81 |
| Metrics scrape | 19 | 76 | 13 (full audit check per scrape) |
| Full audit verification (on demand) | 73 | 251 | 60 |
| Full invariant check | 14 | 61 | 13 |

## What changed and why

1. **Indexes on case-keyed tables** (migration 9). Case detail and timeline queries previously scanned the
   whole event, decision, action, and complaint tables.
2. **Cursor index on cases** `(created_at, id)`. Keeps paging flat as the table grows.
3. **Incremental audit verification for metrics** (`audit.verify_incremental`). A scrape used to re-verify the
   entire chain. It now checks only rows added since the last checkpoint. The full chain is still verified by
   `/api/audit/verify` and by the nightly ops check.
   **Trade-off:** a row altered before the checkpoint is caught by the full check, not by the scrape.

## Known scaling limits (not yet addressed)

- **Metrics counts** scan tables on every scrape. Fine at this size. At millions of cases, move counts to a
  periodically refreshed summary table.
- **Full invariant check** runs after every sweep. It grows with the data. Move it to a schedule (for example,
  every 15 minutes) once volume justifies it, and keep the per-sweep checks that are cheap.
- **Sweep** holds the process lock while it ticks a batch. Throughput is one batch at a time per process.
- **Concurrency** across replicas relies on lease claiming with `SKIP LOCKED` on PostgreSQL. This is tested
  with four processes for correctness, not for throughput.

## How to reproduce

```bash
python scripts/bench.py --payments 20000
python scripts/bench.py --payments 80000
```

Run on the same hardware before and after any change to the data layer.
