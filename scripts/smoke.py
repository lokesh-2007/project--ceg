"""Post-deploy smoke test. Run against a live environment; exit status 1 on any failure.

  python scripts/smoke.py --base-url https://staging.example --ops-key pvk_...
"""
import argparse
import json
import sys
import urllib.error
import urllib.request


def call(base, path, key=None):
    req = urllib.request.Request(base.rstrip("/") + path, headers={"X-API-Key": key} if key else {})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, dict(r.headers), r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read().decode()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", required=True)
    ap.add_argument("--ops-key", default="")
    args = ap.parse_args()
    checks = []

    def check(name, ok, detail=""):
        checks.append(ok)
        print(("PASS  " if ok else "FAIL  ") + name + (f"  {detail}" if detail else ""))

    s, _, body = call(args.base_url, "/api/health")
    health = json.loads(body) if s == 200 else {}
    check("health endpoint", s == 200 and health.get("ok") is True, f"version={health.get('version')}")
    check("environment reports itself", health.get("env") in ("staging", "production"), f"env={health.get('env')}")
    check("simulator is off in production", health.get("env") != "production" or health.get("simulator") is False)

    s, _, _ = call(args.base_url, "/api/ready")
    check("readiness (database reachable)", s == 200)

    s, h, _ = call(args.base_url, "/ops")
    csp = h.get("content-security-policy", "")
    check("operations console served", s == 200)
    check("strict content security policy", "script-src 'self'" in csp and "unsafe-inline" not in csp)
    check("security headers present", h.get("x-frame-options") == "DENY" and h.get("x-content-type-options") == "nosniff")

    s, _, _ = call(args.base_url, "/api/cases")
    check("unauthenticated request refused", s == 401, f"status={s}")

    if args.ops_key:
        s, _, body = call(args.base_url, "/api/metrics", args.ops_key)
        check("metrics available to ops", s == 200 and "pivaan_cases_open" in body)
        s, _, body = call(args.base_url, "/api/audit/verify", args.ops_key)
        check("audit chain intact", s == 200 and json.loads(body).get("ok") is True)
        s, _, _ = call(args.base_url, "/api/invariants", args.ops_key)
        check("no invariant violations", s == 200 and json.loads(call(args.base_url, "/api/invariants", args.ops_key)[2])["violations"] == [])
    else:
        print("SKIP  ops checks (no --ops-key given)")

    failed = checks.count(False)
    print(f"\n{len(checks) - failed}/{len(checks)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
