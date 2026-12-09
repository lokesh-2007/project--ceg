"""Publish and check audit chain anchors outside the database (2.10).

An anchor is one JSON line in an append-only file held by someone other than the database administrator:
    {"at": ..., "checked": N, "head": "<hash of row N>", "sig": "<HMAC of head with the anchor secret>"}

Checking an anchor confirms that row N of the *current* chain still has the anchored hash, and that the anchor's
signature is valid. A full rewrite with recomputed hashes changes row N's hash, so it fails here even though
`audit.verify` passes.

The anchor secret must be held outside the database. Anchors must be copied off the host on a schedule, or an
attacker with host access can rewrite both the database and the anchor file.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from . import audit


class AnchorError(Exception):
    pass


def _hash_at(conn, position: int) -> str | None:
    row = conn.execute("SELECT hash FROM audit ORDER BY seq LIMIT 1 OFFSET ?", (position - 1,)).fetchone()
    return row["hash"] if row else None


def publish(conn, secret: str, sink: Path, at: str) -> dict[str, Any]:
    """Append a signed anchor for the current head. Refuses to anchor a chain that does not verify."""
    if not secret or len(secret) < 32:
        raise AnchorError("anchor secret must be at least 32 characters, held outside the database")
    result = audit.verify(conn)
    if not result["ok"]:
        raise AnchorError(f"refusing to anchor a broken chain (broken at seq {result.get('broken_at_seq')})")
    record = {"at": at, "checked": result["checked"], "head": result["head"],
              "sig": audit.sign_head(secret, result["head"])}
    with sink.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, sort_keys=True) + "\n")
    return record


def load(sink: Path) -> list[dict[str, Any]]:
    if not sink.exists():
        return []
    return [json.loads(line) for line in sink.read_text(encoding="utf-8").splitlines() if line.strip()]


def check(conn, secret: str, sink: Path) -> dict[str, Any]:
    """Verify the chain and every published anchor against it. Returns a report; never modifies anything."""
    chain = audit.verify(conn)
    problems: list[str] = []
    if not chain["ok"]:
        problems.append(f"chain broken at seq {chain.get('broken_at_seq')}")
    anchors = load(sink)
    previous = 0
    for n, anchor in enumerate(anchors, start=1):
        if not audit.verify_head(secret, anchor["head"], anchor["sig"]):
            problems.append(f"anchor {n}: signature does not verify")
        if anchor["checked"] < previous:
            problems.append(f"anchor {n}: count went backwards ({anchor['checked']} < {previous})")
        previous = anchor["checked"]
        if _hash_at(conn, anchor["checked"]) != anchor["head"]:
            problems.append(f"anchor {n}: row {anchor['checked']} no longer matches the published head")
    return {"ok": not problems, "anchors": len(anchors), "chain_rows": chain.get("checked"), "problems": problems}
