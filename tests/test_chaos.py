from pivaan.chaos import run_all


def test_every_failure_scenario_passes():
    results = run_all()
    failed = [f"{r.name}: {r.detail}" for r in results if not r.passed]
    assert failed == [], failed
    assert len(results) >= 8
