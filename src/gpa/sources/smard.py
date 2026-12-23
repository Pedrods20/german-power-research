"""SMARD, the market data platform of the German regulator Bundesnetzagentur (CC BY 4.0).

Monthly generation by fuel for Germany, as the regulator revises it. The monthly generation
mix reads this instead of Energy-Charts, whose gas series is below the regulator's in most
months from 2020 to 2025.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable
from typing import Any, Final
from zoneinfo import ZoneInfo

import httpx
import polars as pl

from gpa.reference import GENERATION_MONTHLY_SCHEMA
from gpa.sources.base import UpstreamError, fetch_json, http_client

__all__ = ["SERIES", "fetch_generation_monthly"]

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
