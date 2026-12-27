"""The pilot counter the site builds, run on a small synthetic ledger."""

from __future__ import annotations

import datetime as dt
import json
import shutil
import subprocess
from pathlib import Path

import pytest

LOADER = Path(__file__).resolve().parents[1] / "site" / "data" / "ledger_status.json.js"
FIRST = dt.date(2026, 9, 24)

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="needs Node.js")


def ridge(
    root: Path,
    statuses: list[str | None],
    fallback: frozenset[int] = frozenset(),
    estimated: frozenset[int] = frozenset(),
) -> dict:
    """The loader's Ridge row for one attempt a day; ``None`` is a day without any attempt."""
    (root / "site/data").mkdir(parents=True)
    shutil.copy(LOADER, root / "site/data")
    ledger = root / "data/forecast_issues"
    for offset, status in enumerate(statuses):
        if status is None:
            continue
        day = (FIRST + dt.timedelta(days=offset)).isoformat()
        attempt = ledger / "attempts" / f"a{offset}"
        attempt.mkdir(parents=True)
        started = {"model": "ridge", "delivery_date": day, "started_at": f"{day}T03:00:00+00:00"}
        completed = {"status": status, "completed_at": f"{day}T03:01:00+00:00"}
        if status == "issued":
            completed["issue_id"] = f"i{offset}"
            issue = ledger / "issues" / f"i{offset}"
            issue.mkdir(parents=True)
            provider = "smard" if offset in fallback else "energy_charts"
            generation = {"smard-estimate:Amprion": {}} if offset in estimated else {}
            manifest = {
                "input_providers": {
                    "price": {"energy_charts": {}, provider: {}},
                    "generation": {"energy_charts": {}, provider: {}, **generation},
                }
            }
            # Issues from before the field existed have no provider entry at all.
            (issue / "manifest.json").write_text(json.dumps(manifest if offset else {}))
        (attempt / "started.json").write_text(json.dumps(started))
        (attempt / "completed.json").write_text(json.dumps(completed))
    done = subprocess.run(
        ["node", str(root / "site/data/ledger_status.json.js")],
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(done.stdout)["arms"][0]


def test_fallback_days_count_issued_days_only(tmp_path: Path) -> None:
    row = ridge(tmp_path, ["issued", "issued", "failed", "issued"], fallback=frozenset({1, 2}))
    assert row["issued"] == 3
    assert row["fallback_days"] == 1
    assert row["estimated_days"] == 0


def test_estimated_days_count_issued_days_that_read_an_estimate(tmp_path: Path) -> None:
    days = frozenset({1, 2, 3})
    row = ridge(tmp_path, ["issued", "issued", "failed", "issued"], days, frozenset({1, 2}))
    assert (row["issued"], row["fallback_days"], row["estimated_days"]) == (3, 2, 1)
