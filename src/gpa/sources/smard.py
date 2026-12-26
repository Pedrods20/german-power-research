"""SMARD, the market data platform of the German regulator Bundesnetzagentur (CC BY 4.0).

Two uses. Monthly generation by fuel feeds the generation mix, which reads this instead of
Energy-Charts because that gas series is below the regulator's in most months from 2020 to
2025. Quarter-hour prices, load, wind and solar are the fallback for a forecast run that
Energy-Charts cannot serve.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable
from typing import Any, Final
from zoneinfo import ZoneInfo

import httpx
import polars as pl

from gpa.reference import GENERATION_MONTHLY_SCHEMA
from gpa.schema import UTC_DATETIME, empty_frame
from gpa.sources.base import UpstreamError, fetch_json, http_client
from gpa.zones import Zone

__all__ = ["SERIES", "SmardSource", "fetch_generation_monthly"]

_BASE: Final = "https://www.smard.de/app/chart_data"
_TIMEZONE: Final = ZoneInfo("Europe/Berlin")

SERIES: Final[dict[int, tuple[str, int]]] = {
    1223: ("coal", 1),  # lignite
    4069: ("coal", 1),  # hard coal
    4071: ("gas", 1),
    1224: ("nuclear", 1),
    1225: ("wind", 1),  # offshore
    4067: ("wind", 1),  # onshore
    4068: ("solar", 1),
    1226: ("hydro", 1),
    4066: ("biomass", 1),
    1227: ("other", 1),  # other conventional
    1228: ("other", 1),  # other renewables
    4070: ("hydro_pumped_storage", 1),
    4387: ("hydro_pumped_storage", -1),  # pumping consumption, so the fuel is net output
}
"""Provider filter id to fuel and sign; ids sharing a fuel are summed."""

_ENDED: Final = frozenset({1224})
"""Nuclear closed in April 2023: the provider stops the series, which is not a gap."""

_PRICE: Final = 4169
_LOAD: Final = 410
_FORECAST_FUELS: Final[dict[str, tuple[int, ...]]] = {"wind": (4067, 1225), "solar": (4068,)}
"""Onshore and offshore wind, and solar: the only generation a forecast reads."""

_QUARTER_HOURS_FROM: Final = dt.datetime(2025, 9, 30, 22, tzinfo=dt.UTC)
"""The auction cleared hours before delivery on 1 October 2025, local time."""

_REGIONS: Final = {"DE-LU": ("DE-LU", "DE")}
"""Zone to price region and power region: the price is the zone's, the power is Germany's,
the same boundaries the Energy-Charts adapter requests."""


class SmardSource:
    """Quarter-hour prices, load, wind and solar, for a forecast run's isolated store.

    Generation holds wind and solar only, so it must not replace the committed history.
    """

    name: str = "smard"
    datasets: tuple[str, ...] = ("price", "load", "generation")
    max_window_days: int | None = None

    def fetch(self, zone: Zone, dataset: str, start: dt.datetime, end: dt.datetime) -> pl.DataFrame:
        if dataset not in self.datasets:
            raise ValueError(f"{self.name} cannot produce dataset {dataset!r}")
        if zone.code not in _REGIONS:
            raise UpstreamError(f"zone {zone.code} has no SMARD region")
        with http_client() as client:
            return _quarter_hours(lambda path: _get(client, path), zone, dataset, start, end)


def _quarter_hours(
    get: Callable[[str], dict[str, Any]],
    zone: Zone,
    dataset: str,
    start: dt.datetime,
    end: dt.datetime,
) -> pl.DataFrame:
    price_region, power_region = _REGIONS[zone.code]
    if dataset == "price":
        if start < _QUARTER_HOURS_FROM:
            raise UpstreamError("SMARD quarter-hour prices start with delivery on 1 October 2025")
        prices = _weeks(get, _PRICE, price_region, start, end)
        frame = _frame(prices, "price").with_columns(currency=pl.lit(zone.currency))
        columns = ["price", "currency"]
    elif dataset == "load":
        frame = _frame(_power([_weeks(get, _LOAD, power_region, start, end)]), "load_mw")
        columns = ["load_mw"]
    else:
        frame = pl.concat(
            _frame(
                _power([_weeks(get, series, power_region, start, end) for series in ids]), "gen_mw"
            ).with_columns(fuel=pl.lit(fuel))
            for fuel, ids in _FORECAST_FUELS.items()
        )
        columns = ["fuel", "gen_mw"]
    if frame.is_empty():
        return empty_frame(dataset)
    return frame.select(
        pl.lit(zone.code).alias("zone"),
        "ts_utc",
        pl.lit(15, dtype=pl.Int16).alias("resolution_min"),
        *columns,
        pl.lit("smard").alias("source"),
    ).sort("ts_utc", *(c for c in columns if c == "fuel"))


def _weeks(
    get: Callable[[str], dict[str, Any]],
    series: int,
    region: str,
    start: dt.datetime,
    end: dt.datetime,
) -> dict[int, float]:
    """One series by epoch milliseconds; the provider serves one file per local week."""
    first, last = start.timestamp() * 1000, end.timestamp() * 1000
    stamps = sorted(get(f"{series}/{region}/index_quarterhour.json").get("timestamps") or [])
    found: dict[int, float] = {}
    for position, stamp in enumerate(stamps):
        following = stamps[position + 1] if position + 1 < len(stamps) else last
        if stamp >= last or following <= first:
            continue
        payload = get(f"{series}/{region}/{series}_{region}_quarterhour_{stamp}.json")
        for moment, value in payload.get("series") or []:
            if moment % 900_000:
                raise UpstreamError(f"SMARD series {series} is not on quarter-hour boundaries")
            if value is not None and first <= moment < last:
                found[moment] = float(value)
    return found


def _power(components: list[dict[int, float]]) -> dict[int, float]:
    """MWh per quarter-hour as average MW, where every component has published a value."""
    published = set.intersection(*(set(component) for component in components))
    return {moment: 4.0 * sum(c[moment] for c in components) for moment in published}


def _frame(values: dict[int, float], name: str) -> pl.DataFrame:
    frame = pl.DataFrame(
        {"_epoch": list(values), name: list(values.values())},
        schema={"_epoch": pl.Int64, name: pl.Float64},
    )
    utc = pl.from_epoch("_epoch", time_unit="ms").dt.replace_time_zone("UTC").cast(UTC_DATETIME)
    return frame.select(utc.alias("ts_utc"), name)


def fetch_generation_monthly(first_year: int = 2019) -> pl.DataFrame:
    """Net MWh per fuel and local month, for months every running series has published."""
    with http_client() as client:
        return _monthly(lambda path: _get(client, path), first_year)


def _get(client: httpx.Client, path: str) -> dict[str, Any]:
    payload = fetch_json(f"{_BASE}/{path}", client=client)
    if not isinstance(payload, dict):
        raise UpstreamError(f"unexpected payload type {type(payload).__name__} from {path}")
    return payload


def _monthly(get: Callable[[str], dict[str, Any]], first_year: int) -> pl.DataFrame:
    values = {series: _series(get, series, first_year) for series in SERIES}
    running = [set(found) for series, found in values.items() if series not in _ENDED]
    # The month in progress is null upstream; a month one fuel lacks would inflate the others.
    complete = set.intersection(*running)
    rows = [
        {"month": month, "fuel": fuel, "energy_mwh": sign * found[month], "source": "smard"}
        for (fuel, sign), found in zip(SERIES.values(), values.values(), strict=True)
        for month in complete & set(found)
    ]
    frame = pl.DataFrame(rows, schema=GENERATION_MONTHLY_SCHEMA)
    return (
        frame.group_by("month", "fuel", "source")
        .agg(pl.col("energy_mwh").sum())
        .select(GENERATION_MONTHLY_SCHEMA.names())
        .sort("month", "fuel")
    )


def _series(get: Callable[[str], dict[str, Any]], series: int, first_year: int) -> dict[str, float]:
    """One series by ``YYYY-MM``; the provider serves one file per local year."""
    found = {}
    for stamp in get(f"{series}/DE/index_month.json").get("timestamps") or []:
        if _local(stamp).year < first_year:
            continue
        for start, value in get(f"{series}/DE/{series}_DE_month_{stamp}.json").get("series") or []:
            if value is not None:
                found[f"{_local(start):%Y-%m}"] = float(value)
    return found


def _local(milliseconds: int) -> dt.datetime:
    return dt.datetime.fromtimestamp(milliseconds / 1000, _TIMEZONE)
