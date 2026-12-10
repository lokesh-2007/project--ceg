"""Regenerate docs/THRESHOLDS.md from pivaan/thresholds.py."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from pivaan.thresholds import THRESHOLDS  # noqa: E402

lines = [
    "# Thresholds",
    "",
    "Generated from `pivaan/thresholds.py`. Change values there, then run `python scripts/gen_thresholds.py`.",
    "Any change must be followed by `python scripts/chaos.py` and a dated entry in `CHANGELOG.md`.",
    "",
    "| Threshold | Setting | Default | Unit | Owner | Rationale |",
    "|---|---|---|---|---|---|",
]
for t in THRESHOLDS:
    lines.append(f"| {t.name} | `{t.env}` | {t.default} | {t.unit} | {t.owner} | {t.rationale} |")
(ROOT / "docs" / "THRESHOLDS.md").write_text("\n".join(lines) + "\n")
print("docs/THRESHOLDS.md written")
