"""SMARD: the monthly generation table, and the quarter-hour fallback of a forecast run."""

from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo

import polars as pl
import pytest

from gpa.forecast.panel import hourly_mean
from gpa.schema import validate
from gpa.sources import smard
from gpa.sources.base import UpstreamError
from gpa.zones import get_zone

BERLIN = ZoneInfo("Europe/Berlin")


def _ms(year: int, month: int) -> int:
    return int(dt.datetime(year, month, 1, tzinfo=BERLIN).timestamp() * 1000)


def _provider(overrides: dict[int, list[float | None]]):
    """Two years of files; each series is 10 MWh a month in 2023 unless overridden."""

    def get(path: str) -> dict:
        series = int(path.split("/")[0])
        if path.endswith("index_month.json"):
            return {"timestamps": [_ms(2018, 1), _ms(2023, 1)]}
        assert path.endswith(f"_month_{_ms(2023, 1)}.json"), "years before the first are skipped"
        values = overrides.get(series, [10.0, 10.0, 10.0])
        return {"series": [[_ms(2023, m), v] for m, v in enumerate(values, start=1)]}

    return get


def _fuels(frame, month: str) -> dict[str, float]:
    return {r["fuel"]: r["energy_mwh"] for r in frame.iter_rows(named=True) if r["month"] == month}


def test_series_sharing_a_fuel_are_summed_and_pumping_is_subtracted():
    frame = smard._monthly(_provider({4071: [7.0] * 3, 4387: [14.0] * 3}), 2019)
    january = _fuels(frame, "2023-01")
    assert january["coal"] == january["wind"] == january["other"] == 20.0
    assert january["gas"] == 7.0
    assert january["hydro_pumped_storage"] == -4.0


def test_a_month_missing_one_running_fuel_is_left_out_not_zeroed():
    frame = smard._monthly(_provider({4071: [7.0, 7.0, None]}), 2019)
    assert sorted(set(frame["month"])) == ["2023-01", "2023-02"]


def test_the_end_of_nuclear_does_not_end_the_table():
    frame = smard._monthly(_provider({1224: [5.0]}), 2019)
    assert _fuels(frame, "2023-01")["nuclear"] == 5.0
    assert "nuclear" not in _fuels(frame, "2023-02")
    assert _fuels(frame, "2023-03")["gas"] == 10.0


# --- Quarter-hour fallback for a forecast run --------------------------------

QUARTER = 900_000
WEEK = int(dt.datetime(2026, 12, 21, tzinfo=BERLIN).timestamp() * 1000)
PREVIOUS_WEEK = int(dt.datetime(2026, 12, 14, tzinfo=BERLIN).timestamp() * 1000)
FROM = dt.datetime(2026, 12, 20, 23, tzinfo=dt.UTC)  # Monday 21 December, local midnight
TO = FROM + dt.timedelta(hours=1)


def _weekly(overrides: dict[int, list[float | None]], calls: list[str] | None = None):
    """Four quarter-hours of one week; every series is 100 unless overridden."""

    def get(path: str) -> dict:
        if calls is not None:
            calls.append(path)
        if path.endswith("index_quarterhour.json"):
            return {"timestamps": [PREVIOUS_WEEK, WEEK]}
        series = int(path.split("/")[0])
        values = overrides.get(series, [100.0] * 4)
        return {"series": [[WEEK + i * QUARTER, v] for i, v in enumerate(values)]}

    return get


def _fetch(get, dataset: str, start: dt.datetime = FROM, end: dt.datetime = TO):
    frame = smard._quarter_hours(get, get_zone("DE-LU"), dataset, start, end)
    return validate(frame, dataset)


def test_quarter_hour_energy_becomes_average_power():
    # 12,500 MWh in 15 minutes is 50,000 MW.
    load = _fetch(_weekly({410: [12_500.0] * 4}), "load")
    assert load["load_mw"].to_list() == [50_000.0] * 4
    assert load["resolution_min"].to_list() == [15] * 4
    assert load["ts_utc"][0] == FROM
    energy = (load["load_mw"] * load["resolution_min"] / 60).sum()
    assert energy == 50_000.0


def test_wind_is_onshore_plus_offshore_and_a_missing_component_is_not_zero():
    frame = _fetch(_weekly({4067: [10.0] * 4, 1225: [5.0, 5.0, None, 5.0]}), "generation")
    wind = frame.filter(pl.col("fuel") == "wind")
    assert wind["gen_mw"].to_list() == [60.0] * 3
    assert FROM + dt.timedelta(minutes=30) not in wind["ts_utc"].to_list()
    assert set(frame["fuel"]) == {"wind", "solar"}


def test_solar_published_later_than_wind_stays_missing():
    frame = _fetch(_weekly({4068: [None] * 4}), "generation")
    assert set(frame["fuel"]) == {"wind"}


def test_prices_keep_their_unit_sign_and_zone():
    calls: list[str] = []
    prices = _fetch(_weekly({4169: [-5.0, 0.0, 12.34, 100.0]}, calls), "price")
    assert prices["price"].to_list() == [-5.0, 0.0, 12.34, 100.0]
    assert set(prices["currency"]) == {"EUR"} and set(prices["source"]) == {"smard"}
    assert all(path.startswith("4169/DE-LU/") for path in calls)


def test_the_window_is_half_open_and_only_its_weeks_are_requested():
    calls: list[str] = []
    end = FROM + dt.timedelta(minutes=30)
    assert _fetch(_weekly({}, calls), "load", end=end).height == 2
    assert not [path for path in calls if str(PREVIOUS_WEEK) in path]


@pytest.mark.parametrize(("day", "hours"), [((2026, 10, 25), 25), ((2027, 3, 28), 23)])
def test_clock_change_days_keep_every_quarter_hour(day, hours):
    start = dt.datetime(*day, tzinfo=BERLIN).astimezone(dt.UTC)
    end = (dt.datetime(*day, tzinfo=BERLIN) + dt.timedelta(days=1)).astimezone(dt.UTC)
    first = int(start.timestamp() * 1000)

    def get(path: str) -> dict:
        if path.endswith("index_quarterhour.json"):
            return {"timestamps": [first]}
        return {"series": [[first + i * QUARTER, 1.0] for i in range(hours * 4)]}

    load = _fetch(get, "load", start, end)
    hourly = hourly_mean(load, get_zone("DE-LU"), "load_mw")
    assert load.height == hours * 4
    assert hourly["covered_hours"].sum() == hours


def test_an_unexpected_cadence_or_an_hourly_era_price_is_refused():
    def shifted(path: str) -> dict:
        if path.endswith("index_quarterhour.json"):
            return {"timestamps": [WEEK]}
        return {"series": [[WEEK + 60_000, 1.0]]}

    with pytest.raises(UpstreamError, match="quarter-hour"):
        _fetch(shifted, "load")
    with pytest.raises(UpstreamError, match="October 2025"):
        _fetch(_weekly({}), "price", dt.datetime(2025, 9, 1, tzinfo=dt.UTC))
