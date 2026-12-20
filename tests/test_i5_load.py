"""LD-08 report verification; run the actual load harness separately."""

import csv
import json
import os
from pathlib import Path

import pytest


@pytest.mark.load
def test_ld08():
    path = os.getenv("LD08_REPORT_DIR")
    if not path:
        pytest.skip("Run load/scheduler.sh, then set LD08_REPORT_DIR=docs")
    p = Path(path)
    r = json.loads((p / "ld08_scheduler.json").read_text())
    assert r.get("error") is None
    assert r["processed"] == r["reporting_overdue"] == 5000
    assert r["elapsed_seconds"] < 30
    rows = list(csv.DictReader((p / "ld08_stats.csv").open()))
    assert int(rows[-1]["Failure Count"]) == 0


@pytest.mark.load
@pytest.mark.parametrize(
    "filename", ["g2_two_readers_stats.csv", "g2_2cpu_stats.csv", "ld08_stats.csv"]
)
def test_d59_api_p95(filename):
    """Check actual Locust artifacts; does not launch load from pytest."""
    path = os.getenv("LD08_REPORT_DIR")
    if not path:
        pytest.skip("Run load/local.sh and load/scheduler.sh first")
    with (Path(path) / filename).open() as f:
        rows = list(csv.DictReader(f))
    measured = {r["Name"]: r for r in rows}
    for name in ("GET plan", "GET plan for edit", "PATCH item"):
        r = measured[name]
        assert int(r["Request Count"]) > 0
        assert int(r["Failure Count"]) == 0
        assert float(r["95%"]) < (300 if r["Type"] == "GET" else 500), (
            filename,
            name,
            r["95%"],
        )
    assert int(measured["Aggregated"]["Failure Count"]) == 0
