"""Benchmark the hot paths at realistic volume. Prints timings; does not assert.

  python scripts/bench.py --payments 20000
"""
import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import logging  # noqa: E402
logging.disable(logging.CRITICAL)

from pivaan.clock import ManualClock  # noqa: E402
from pivaan.db import connect  # noqa: E402
from pivaan.psp import SimulatedPSP  # noqa: E402
from pivaan.service import PivaanService  # noqa: E402


def timed(label, fn, repeat=3):
    best = min((lambda t0: (fn(), time.perf_counter() - t0)[1])(time.perf_counter()) for _ in range(repeat))
    print(f"{label:<38} {best * 1000:9.1f} ms")
    return best


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--payments", type=int, default=20000)
    ap.add_argument("--db", default=":memory:")
    args = ap.parse_args()
    clock = ManualClock()
    svc = PivaanService(connect(args.db), SimulatedPSP(), clock, gateway_sleep=lambda _s: None)
    t0 = time.perf_counter()
    cases = []
    outcomes = ["success", "pending", "debited_not_credited"]
    for n in range(args.payments):
        r = svc.create_payment(idem_key=f"bench-{n:07d}", payer_vpa=f"u{n}@upi", merchant_id=f"m{n % 500}",
                               amount_paise=1000 + n % 9000, kind="MERCHANT", sim_outcome=outcomes[n % 3])
        cases.append(r["case_id"])
    print(f"seeded {args.payments} payments in {time.perf_counter() - t0:.1f}s")
    for cid in cases[: args.payments // 10]:
        svc.tick(cid)
    print("ticked a tenth of cases to create events, decisions and audit rows\n")

    timed("list first page (50 cases)", lambda: svc.list_cases(limit=50))
    page = svc.list_cases(limit=50)
    tail = page["next"] or {"created_at": page["cases"][-1]["created_at"], "id": page["cases"][-1]["id"]}
    timed("list deep page (cursor, 50 cases)", lambda: svc.list_cases(limit=50, after=(tail["created_at"], tail["id"])))
    timed("case detail (one case)", lambda: svc.case_view(cases[5]))
    timed("sweep (claim and tick a batch)", lambda: svc.sweep(), repeat=1)
    timed("metrics (scrape, incremental audit)", lambda: (svc.metrics(), svc.audit_ok_incremental()), repeat=2)
    timed("audit verify (full chain)", lambda: svc.verify_audit(), repeat=1)
    timed("invariant check (full)", lambda: svc.invariants(), repeat=2)


if __name__ == "__main__":
    main()
