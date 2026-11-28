"""Gate results on the real-site fixture must match every answer the owner has filled in (tests/fixtures/sitefinder_sites.yaml).
Rows without owner answers are skipped; the file is built by scripts/sitefinder_fixture.py. Needs the database."""
from pathlib import Path
import pytest, yaml

F = Path(__file__).parent / "fixtures" / "sitefinder_sites.yaml"
ROWS = [r for r in (yaml.safe_load(F.read_text()) if F.exists() else []) or [] if r.get("owner_expected")]


@pytest.mark.skipif(not ROWS, reason="no owner-checked fixture rows yet")
@pytest.mark.parametrize("row", ROWS, ids=lambda r: str(r["parcel_id"]))
def test_gates_match_owner_check(row):
    from backend.sitefinder import loader, screen
    rec = loader.record([row["parcel_id"]])
    assert rec is not None, "parcel not loaded"
    got = {g["gate"]: g["result"] for g in screen.gates(rec)}
    for gate, want in row["owner_expected"].items():
        assert got.get(gate) == want, f"{gate}: tool {got.get(gate)}, you said {want}"
