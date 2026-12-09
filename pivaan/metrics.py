"""Prometheus text rendering for Pi Vaani metrics. Pure functions, no web framework.

The API layer calls `render(service.metrics())`. Keeping this here means the exported names can be
tested without FastAPI, and `ops/alerts.yml` can be checked against what is actually exported.

Every name exported here must appear in docs/RUNBOOK.md section 10 or ops/alerts.yml, or be removed.
"""
from __future__ import annotations

from typing import Any


def _label(value: Any) -> str:
    """Escape a label value per the Prometheus text format."""
    return str(value).replace("\\", "\\\\").replace("\"", "\\\"").replace("\n", "\\n")


def render(m: dict[str, Any]) -> str:
    lines: list[str] = []

    def family(name: str, kind: str, samples: list[tuple[str, Any]]) -> None:
        lines.append(f"# TYPE {name} {kind}")
        for labels, value in samples:
            lines.append(f"{name}{labels} {value}")

    family("pivaan_cases", "gauge",
           [(f'{{state="{_label(s)}"}}', n) for s, n in sorted(m["cases_by_state"].items())])
    family("pivaan_cases_open", "gauge", [("", m["cases_open"])])
    family("pivaan_intents_unconfirmed", "gauge", [("", m["intents_unconfirmed"])])
    family("pivaan_webhooks_total", "gauge",
           [(f'{{result="{_label(r)}"}}', n) for r, n in sorted(m["webhooks_by_result"].items())])
    family("pivaan_automation_paused", "gauge", [("", m["automation_paused"])])
    family("pivaan_invariant_violations", "gauge", [("", m["invariant_violations"])])
    family("pivaan_partner_circuit_open", "gauge", [("", m["circuit_open"])])
    # Added in 2.5: computed by service.metrics() since 2.1 but never exported.
    family("pivaan_compensation_owed_paise", "gauge", [("", m["compensation_owed_paise"])])
    family("pivaan_findings_open", "gauge", [("", m["findings_open"])])
    # Added in 2.8: reversals accepted by the partner but not yet confirmed. Held, never re-requested.
    family("pivaan_reversals_in_flight", "gauge", [("", m["reversals_in_flight"])])
    return "\n".join(lines) + "\n"


EXPORTED_NAMES = frozenset({
    "pivaan_cases", "pivaan_cases_open", "pivaan_intents_unconfirmed", "pivaan_webhooks_total",
    "pivaan_automation_paused", "pivaan_invariant_violations", "pivaan_partner_circuit_open",
    "pivaan_compensation_owed_paise", "pivaan_findings_open", "pivaan_reversals_in_flight",
})
