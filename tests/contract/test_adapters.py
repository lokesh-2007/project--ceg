import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from pivaan.adapters.stub_partner import StubPartnerAdapter  # noqa: E402
from pivaan.psp import SimulatedPSP  # noqa: E402
from tests.contract.adapter_contract import run_contract  # noqa: E402

# Every adapter runs the same contract. Real partner adapters get one line here.
for label, factory in [("simulated", SimulatedPSP), ("stub_partner", StubPartnerAdapter)]:
    for name, fn in run_contract(factory).items():
        globals()[f"test_{label}__{name[5:]}"] = fn
