"""The best 42-day window the forecast page reports, on a small synthetic ledger."""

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


def best_window(root: Path, statuses: list[str | None]) -> dict | None:
    """The loader's window for one Ridge attempt a day; ``None`` is a day without any."""
    (root / "site/data").mkdir(parents=True)
    shutil.copy(LOADER, root / "site/data")
    for offset, status in enumerate(statuses):
        if status is None:
            continue
        day = (FIRST + dt.timedelta(days=offset)).isoformat()
        attempt = root / "data/forecast_issues/attempts" / f"a{offset}"
        attempt.mkdir(parents=True)
        started = {"model": "ridge", "delivery_date": day, "started_at": f"{day}T03:00:00+00:00"}
        completed = {"status": status, "completed_at": f"{day}T03:01:00+00:00"}
        (attempt / "started.json").write_text(json.dumps(started))
        (attempt / "completed.json").write_text(json.dumps(completed))
    done = subprocess.run(
        ["node", str(root / "site/data/ledger_status.json.js")],
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(done.stdout)["arms"][0]["best_window"]


def test_the_earliest_of_the_best_windows_is_reported(tmp_path: Path) -> None:
    # 41 issued days in a row: the windows from day 2 and from day 3 both miss one.
    statuses: list[str | None] = ["failed", "failed", *["issued"] * 41, "abstained", "failed"]
    assert best_window(tmp_path, statuses) == {
        "days": 42,
        "issued": 41,
        "start": "2026-09-25",
        "end": "2026-11-05",
    }


def test_a_day_without_any_attempt_counts_against_the_window(tmp_path: Path) -> None:
    window = best_window(tmp_path, ["issued"] * 10 + [None] * 3 + ["issued"] * 29)
    assert window is not None and window["issued"] == 39


def test_no_window_before_six_weeks(tmp_path: Path) -> None:
    assert best_window(tmp_path, ["issued"] * 41) is None
