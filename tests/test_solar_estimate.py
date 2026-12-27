"""Solar one control area lacks for yesterday, estimated from SMARD's other three areas."""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from zoneinfo import ZoneInfo

import polars as pl
import pytest

from gpa import pipeline, store
from gpa.forecast.panel import hourly_residual_load
from gpa.forecast.provenance import input_providers
from gpa.schema import validate
from gpa.sources import smard
from gpa.sources.base import UpstreamError
from gpa.zones import get_zone

ZONE = get_zone("DE-LU")
BERLIN = ZoneInfo("Europe/Berlin")
DAY = dt.date(2026, 12, 25)
MWH = {"50Hertz": 30.0, "Amprion": 20.0, "TenneT": 40.0, "TransnetBW": 10.0}
"""Per quarter-hour: Amprion is a quarter of the other three together."""


def at(day: dt.date, hour: int, minute: int = 0) -> dt.datetime:
    return dt.datetime.combine(day, dt.time(hour, minute), BERLIN).astimezone(dt.UTC)


def provider(
    gaps: dict[str, set[int]],
    *,
    day: dt.date = DAY,
    scale: float = 1.0,
    amprion: dict[int, float] | None = None,
    calls: list[str] | None = None,
):
    """Weekly SMARD files from three Mondays before. ``gaps`` maps an area to quarter-hours
    missing on ``day``, numbered from its first; negative numbers fall on the days before.
    ``amprion`` replaces that area's output on days counted from ``day``."""
    monday = day - dt.timedelta(days=day.weekday() + 21)
    weeks = {
        smard._day(first)[0]: [t for n in range(7) for t in smard._day(first + dt.timedelta(n))]
        for first in (monday + dt.timedelta(weeks=n) for n in range(5))
    }
    other = {
        t: mwh for n, mwh in (amprion or {}).items() for t in smard._day(day + dt.timedelta(n))
    }
    origin = smard._day(day)[0]
    missing = {area: {origin + 900_000 * n for n in found} for area, found in gaps.items()}
    national = set().union(*missing.values())

    def value(series: int, region: str, moment: int) -> float | None:
        if series != 4068:
            return 500.0
        # The day itself is ``scale`` times as sunny as the seven that set the share.
        factor = scale if origin <= moment < origin + 900_000 * len(smard._day(day)) else 1.0
        if region == "DE":
            return None if moment in national else factor * sum(MWH.values())
        if moment in missing.get(region, set()):
            return None
        return other[moment] if region == "Amprion" and moment in other else factor * MWH[region]

    def get(path: str) -> dict:
        if calls is not None:
            calls.append(path)
        if path.endswith("index_quarterhour.json"):
            return {"timestamps": list(weeks)}
        series, region = path.split("/")[:2]
        stamp = int(path.removesuffix(".json").rsplit("_", 1)[1])
        return {"series": [[t, value(int(series), region, t)] for t in weeks[stamp]]}

    return get


def fetch(monkeypatch: pytest.MonkeyPatch, get, now: dt.datetime, days: int = 8) -> pl.DataFrame:
    monkeypatch.setattr(smard, "_get", lambda client, path: get(path))
    frame = smard.SmardSource().fetch(ZONE, "generation", now - dt.timedelta(days=days), now)
    return validate(frame, "generation")


def solar_of(frame: pl.DataFrame, day: dt.date = DAY) -> pl.DataFrame:
    local = pl.col("ts_utc").dt.convert_time_zone("Europe/Berlin").dt.date()
    return frame.filter((pl.col("fuel") == "solar") & (local == day))


WHOLE = set(range(96))


def before(*days: int) -> set[int]:
    """Every quarter-hour of the days so many before ``DAY``."""
    return {96 * -n + quarter for n in days for quarter in range(96)}


MORNING = at(DAY + dt.timedelta(days=1), 9)


@pytest.mark.parametrize("area", list(MWH))
def test_one_missing_area_is_its_share_of_the_other_three(monkeypatch, area):
    """Twice the sun of the days before: the area doubles with the others."""
    frame = fetch(monkeypatch, provider({area: WHOLE}, scale=2.0), MORNING)
    filled = solar_of(frame)
    # Twice 100 MWh a quarter-hour over all four areas, as average MW.
    assert filled["gen_mw"].to_list() == pytest.approx([800.0] * 96)
    assert set(filled["source"]) == {f"smard-estimate:{area}"}


def test_the_manifest_names_the_estimated_area_its_rows_and_span(monkeypatch):
    frame = fetch(monkeypatch, provider({"Amprion": WHOLE}), MORNING)
    providers = input_providers({"generation": frame})["generation"]
    assert providers["smard-estimate:Amprion"] == {
        "rows": 96,
        "first": at(DAY, 0).isoformat(),
        "last": at(DAY, 23, 45).isoformat(),
    }
    assert set(providers) == {"smard", "smard-estimate:Amprion"}


def test_the_forecast_gets_its_residual_load(monkeypatch):
    get = provider({"Amprion": WHOLE})
    frame = fetch(monkeypatch, get, MORNING)
    load = smard.SmardSource().fetch(ZONE, "load", at(DAY, 0), MORNING)
    residual = hourly_residual_load(load, frame, ZONE).filter(pl.col("local_date") == DAY)
    # 2,000 MW of load, less 4,000 MW of wind and 400 MW of solar.
    assert residual["residual_mw"].to_list() == pytest.approx([-2_400.0] * 24)


def test_published_quarter_hours_are_kept_and_only_the_gap_is_estimated(monkeypatch):
    frame = fetch(monkeypatch, provider({"Amprion": set(range(39, 96))}, scale=3.0), MORNING)
    filled = solar_of(frame)
    assert filled["source"].to_list() == ["smard"] * 39 + ["smard-estimate:Amprion"] * 57
    assert filled["gen_mw"].to_list() == pytest.approx([1_200.0] * 96)


@pytest.mark.parametrize(
    "gaps",
    [
        {"Amprion": WHOLE, "TenneT": {50}},
        {area: WHOLE for area in MWH},
        {"Amprion": WHOLE | before(*range(1, 9))},
        {"Amprion": WHOLE | before(1, 3, 5, 7), "50Hertz": before(9, 11, 13, 14)},
    ],
    ids=["two areas", "four areas", "six days in a row", "six days spread over the window"],
)
def test_nothing_is_estimated_without_three_areas_and_seven_days(monkeypatch, gaps):
    """The fifteenth day before is complete in every case, and never counts."""
    frame = fetch(monkeypatch, provider(gaps), MORNING)
    assert set(frame["source"]) == {"smard"}
    assert solar_of(frame).height < 96


@pytest.mark.parametrize(
    ("gaps", "used"),
    [
        ({"Amprion": WHOLE}, range(1, 8)),
        ({"Amprion": WHOLE | {-1}}, range(2, 9)),
        ({"Amprion": WHOLE | before(*range(1, 8))}, range(8, 15)),
        ({"Amprion": WHOLE | before(1, 3, 5, 7), "50Hertz": before(9, 11, 13)}, range(2, 15, 2)),
    ],
    ids=["just before", "one quarter-hour missing", "a week back", "every other day"],
)
def test_the_share_comes_from_the_seven_latest_complete_days(monkeypatch, gaps, used):
    """Amprion makes 40 on those seven days, half of the others' 80, and 1,000 on the rest."""
    output = {-n: 40.0 if n in used else 1_000.0 for n in range(1, 16)}
    filled = solar_of(fetch(monkeypatch, provider(gaps, amprion=output), MORNING))
    # 80 MWh from the others and half of that, as average MW.
    assert filled["gen_mw"].to_list() == pytest.approx([480.0] * 96)


def test_an_area_missing_two_days_running_is_estimated_for_the_second(monkeypatch):
    """Amprion lacks 25 and 26 December 2026; a run at 04:00 on the 27th needs the 26th."""
    second = dt.date(2026, 12, 26)
    get = provider({"Amprion": WHOLE | before(1)}, day=second, scale=2.0)
    frame = fetch(monkeypatch, get, at(dt.date(2026, 12, 27), 4))
    filled = solar_of(frame, second)
    assert filled["gen_mw"].to_list() == pytest.approx([800.0] * 96)
    assert set(filled["source"]) == {"smard-estimate:Amprion"}
    assert solar_of(frame, dt.date(2026, 12, 25)).is_empty()


def test_every_weekly_file_of_the_window_is_read(monkeypatch):
    """From 11 to 25 December 2026 the window spans three files, each starting on a Monday."""
    calls: list[str] = []
    fetch(monkeypatch, provider({"Amprion": WHOLE}, calls=calls), MORNING)
    files = [p for p in calls if p.split("/")[1] == "TenneT" and "index" not in p]
    mondays = [dt.date(2026, 12, n) for n in (7, 14, 21)]
    assert [int(p[:-5].rsplit("_", 1)[1]) for p in files] == [smard._day(d)[0] for d in mondays]


def test_only_yesterday_is_estimated_never_the_running_day(monkeypatch):
    now = at(DAY, 20)
    frame = fetch(monkeypatch, provider({"Amprion": set(range(60, 80))}), now)
    assert set(frame["source"]) == {"smard"} and solar_of(frame).height == 60
    later = at(DAY + dt.timedelta(days=2), 9)
    assert set(fetch(monkeypatch, provider({"Amprion": WHOLE}), later)["source"]) == {"smard"}


def test_a_run_soon_after_midnight_waits_for_the_published_file(monkeypatch):
    get, morning = provider({"Amprion": WHOLE}), DAY + dt.timedelta(days=1)
    assert solar_of(fetch(monkeypatch, get, at(morning, 2, 59))).is_empty()
    assert solar_of(fetch(monkeypatch, get, at(morning, 3))).height == 96


def test_the_workflow_waits_until_the_hour_from_which_an_area_is_estimated():
    path = Path(__file__).parents[1] / ".github" / "workflows" / "forecast.yml"
    waits_until = f"TZ=Europe/Berlin date -d 'today {smard._ESTIMATE_AFTER:%H:%M}'"
    assert waits_until in path.read_text(encoding="utf-8")


def test_no_area_is_requested_when_german_solar_is_complete(monkeypatch):
    calls: list[str] = []
    fetch(monkeypatch, provider({}, calls=calls), MORNING)
    assert not [path for path in calls if path.split("/")[1] in MWH]


def test_a_failure_while_reading_the_areas_leaves_the_published_data(monkeypatch):
    get = provider({"Amprion": WHOLE})

    def failing(path: str) -> dict:
        if path.split("/")[1] in MWH:
            raise UpstreamError("503 after retries")
        return get(path)

    frame = fetch(monkeypatch, failing, MORNING)
    assert solar_of(frame).is_empty() and solar_of(frame, DAY - dt.timedelta(days=1)).height == 96


@pytest.mark.parametrize(("day", "quarters"), [((2026, 10, 25), 100), ((2027, 3, 28), 92)])
def test_clock_change_days_are_estimated_in_full(monkeypatch, day, quarters):
    date = dt.date(*day)
    get = provider({"Amprion": set(range(quarters))}, day=date)
    frame = fetch(monkeypatch, get, at(date + dt.timedelta(days=1), 9))
    assert solar_of(frame, date).height == quarters


def test_a_refresh_reaches_the_estimate_when_the_first_provider_lacks_the_day(
    monkeypatch, tmp_path
):
    """Energy-Charts answers without the solar; the run takes all three series from SMARD."""
    monkeypatch.setenv("GPA_DATA_ROOT", str(tmp_path))
    get = provider({"Amprion": WHOLE})
    monkeypatch.setattr(smard, "_get", lambda client, path: get(path))
    monkeypatch.setattr(pipeline, "now_utc", lambda: MORNING)

    class First:
        name, datasets, max_window_days = "energy_charts", ("price", "load", "generation"), None

        def fetch(self, zone, dataset, start, end):
            frame = smard._quarter_hours(get, zone, dataset, start, end)
            return frame.with_columns(pl.lit(self.name).alias("source"))

    sources = {"energy_charts": First(), "smard": smard.SmardSource()}
    monkeypatch.setattr(pipeline, "get_source", sources.__getitem__)
    names = ("price", "load", "generation")
    pipeline.refresh_inputs("DE-LU", names, fallback="smard", required_day=DAY)
    stored = {name: set(store.read(name, "DE-LU")["source"]) for name in names}
    assert stored["price"] == stored["load"] == {"smard"}
    assert stored["generation"] == {"smard", "smard-estimate:Amprion"}
