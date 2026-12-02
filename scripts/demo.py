"""Scripted demo: runs the three core stories and prints each case's timeline.

Usage (from the project root):  python scripts/demo.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from datetime import datetime  # noqa: E402

from pivaan.clock import IST, ManualClock  # noqa: E402
from pivaan.db import connect  # noqa: E402
from pivaan.psp import SimulatedPSP  # noqa: E402
from pivaan.service import Conflict, PivaanService  # noqa: E402


def show(svc, case_id, title):
    v = svc.case_view(case_id)
    print(f"\n== {title}  [{case_id}]  final state: {v['state']}")
    for e in v["events"]:
        when = datetime.fromisoformat(e["at"]).astimezone(IST).strftime("%H:%M:%S")
        print(f"   {when} IST  {e['from_state'] or '-':>20} -> {e['to_state']:<20} {e['reason']}")
    for d in v["decisions"]:
        print(f"   decision: {d['action']:<16} {d['verdict']:<16} conf {d['confidence']:.2f}")
    if v["complaint"]:
        print("   complaint draft generated (first line):", v["complaint"]["body"].splitlines()[0])


def main():
    clock = ManualClock()
    psp = SimulatedPSP()
    svc = PivaanService(connect(":memory:"), psp, clock)

    # Story 1: a merchant payment is debited but not credited; the partner reverses it.
    p1 = svc.create_payment(idem_key="demo-0001", payer_vpa="ravi@upi", merchant_id="chai-07",
                            amount_paise=4000, kind="MERCHANT", sim_outcome="debited_not_credited")
    show(svc, svc.tick(p1["case_id"])["case_id"], "1. Debited, not credited, reversed")

    # Story 2: a retap is blocked while the first payment is still open.
    p2 = svc.create_payment(idem_key="demo-0002", payer_vpa="asha@upi", merchant_id="auto-3",
                            amount_paise=12000, kind="P2P", sim_outcome="pending")
    try:
        svc.create_payment(idem_key="demo-0003", payer_vpa="asha@upi", merchant_id="auto-3",
                           amount_paise=12000, kind="P2P")
    except Conflict as exc:
        print(f"\n== 2. Retap blocked: {exc}")
    clock.advance(200)
    show(svc, svc.tick(p2["case_id"])["case_id"], "2. Pending past threshold, then credited")
    psp.resolve(svc._payment_row(p2["payment_id"])["psp_ref"], "SUCCESS")
    show(svc, svc.tick(p2["case_id"])["case_id"], "2b. Credit confirmed")

    # Story 3: the partner fails to reverse; the deadline passes; a complaint is escalated.
    p3 = svc.create_payment(idem_key="demo-0004", payer_vpa="meena@upi", merchant_id="shop-22",
                            amount_paise=75000, kind="P2P", sim_outcome="debited_not_credited",
                            sim_reversal_mode="fail")
    for _ in range(3):
        svc.tick(p3["case_id"])
    clock.advance(3 * 86400)
    show(svc, svc.tick(p3["case_id"])["case_id"], "3. Reversal fails, deadline passes, escalated")
    psp.set_reversal_mode(svc._payment_row(p3["payment_id"])["psp_ref"], "ok")
    view = svc.tick(p3["case_id"])
    show(svc, view["case_id"], "3b. Partner reverses after escalation")
    print(f"   compensation accrued: Rs {view['compensation_paise'] / 100:,.2f}")

    print("\nAudit chain:", svc.verify_audit())


if __name__ == "__main__":
    main()
