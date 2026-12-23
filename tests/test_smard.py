"""SMARD monthly generation: fuel mapping, signs, local months and incomplete months."""

from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo

from gpa.sources import smard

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
