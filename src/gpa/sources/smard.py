"""SMARD, the market data platform of the German regulator Bundesnetzagentur (CC BY 4.0).

Two uses. Monthly generation by fuel feeds the generation mix, which reads this instead of
Energy-Charts because that gas series is below the regulator's in most months from 2020 to
2025. Quarter-hour prices, load, wind and solar are the fallback for a forecast run that
Energy-Charts cannot serve. There, solar one control area has not published for the last
finished day is estimated from the other three, under a ``source`` of its own.
"""

from __future__ import annotations

import datetime as dt
import logging
from collections.abc import Callable
from typing import Any, Final
from zoneinfo import ZoneInfo

import httpx
import polars as pl

from gpa.reference import GENERATION_MONTHLY_SCHEMA
from gpa.schema import UTC_DATETIME, empty_frame
from gpa.sources.base import SourceError, UpstreamError, fetch_json, http_client
from gpa.zones import Zone

__all__ = ["ESTIMATED", "SERIES", "SmardSource", "fetch_generation_monthly"]

log = logging.getLogger(__name__)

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
_SOLAR: Final = 4068
_FORECAST_FUELS: Final[dict[str, tuple[int, ...]]] = {"wind": (4067, 1225), "solar": (_SOLAR,)}
"""Onshore and offshore wind, and solar: the only generation a forecast reads."""

_QUARTER_HOURS_FROM: Final = dt.datetime(2025, 9, 30, 22, tzinfo=dt.UTC)
"""The auction cleared hours before delivery on 1 October 2025, local time."""

_REGIONS: Final = {"DE-LU": ("DE-LU", "DE")}
"""Zone to price region and power region: the price is the zone's, the power is Germany's,
the same boundaries the Energy-Charts adapter requests."""


_AREAS: Final = ("50Hertz", "Amprion", "TenneT", "TransnetBW")
"""The four control areas; their solar adds up to the German series."""

ESTIMATED: Final = "smard-estimate:"
"""Prefix of ``source`` on a row whose German solar holds one estimated area, then its name."""

_SHARE_DAYS: Final = 7
"""Days that set the area's share: the most recent ones complete in all four areas."""

_SHARE_WINDOW: Final = 14
"""Days before the estimated one among which they are looked for, so an area that also lacks
the days just before can still be estimated."""

_ESTIMATE_AFTER: Final = dt.time(3)
"""Market time from which an area still missing for yesterday is estimated. The German file
with the whole of the day before was created at 00:31 UTC on the days it was observed; a run
before this hour leaves the gap, so a later one can read the published value. The scheduled
workflow waits until the same hour."""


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

            def get(path: str) -> dict[str, Any]:
                return _get(client, path)

            frame = _quarter_hours(get, zone, dataset, start, end)
            if dataset != "generation":
                return frame
            try:
                return _estimate_solar(get, frame, start, end)
            except SourceError as exc:
                log.warning("solar left as published: %s", exc)
                return frame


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


def _estimate_solar(
    get: Callable[[str], dict[str, Any]],
    frame: pl.DataFrame,
    start: dt.datetime,
    end: dt.datetime,
) -> pl.DataFrame:
    """Complete the last finished local day of German solar when one control area lacks it.

    The missing area is the sum of the other three times its share of their energy over the
    seven most recent days that are complete in all four areas, among the 14 before. Published
    German values stay as they are. With two areas missing, or fewer than seven such days,
    nothing is estimated.
    """
    now = end.astimezone(_TIMEZONE)
    day = now.date() - dt.timedelta(days=1)
    if frame.is_empty() or now.time() < _ESTIMATE_AFTER:
        return frame
    solar = frame.filter(pl.col("fuel") == "solar")
    known = {int(moment.timestamp() * 1000) for moment in solar["ts_utc"]}
    wanted = _day(day)
    if known.issuperset(wanted) or start.timestamp() * 1000 > wanted[0]:
        return frame
    window = [_day(day - dt.timedelta(days=n)) for n in range(1, _SHARE_WINDOW + 1)]
    first, last = (dt.datetime.fromtimestamp(t / 1000, dt.UTC) for t in (window[-1][0], wanted[-1]))
    areas = {
        area: _weeks(get, _SOLAR, area, first, last + dt.timedelta(minutes=15)) for area in _AREAS
    }
    missing = [area for area in _AREAS if not areas[area].keys() >= set(wanted)]
    complete = [d for d in window if all(found.keys() >= set(d) for found in areas.values())]
    if len(missing) != 1 or len(complete) < _SHARE_DAYS:
        log.warning(
            "no estimate of solar for %s: areas missing %s, complete days before %d",
            day,
            missing,
            len(complete),
        )
        return frame
    before = [t for quarters in complete[:_SHARE_DAYS] for t in quarters]
    others = [found for area, found in areas.items() if area not in missing]
    reference = sum(found[t] for found in others for t in before)
    if reference <= 0:
        return frame
    lacking = areas[missing[0]]
    share = sum(lacking[t] for t in before) / reference
    rows = []
    for moment in sorted(set(wanted) - known):
        rest = sum(found[moment] for found in others)
        published = lacking.get(moment)
        rows.append(
            {
                "_epoch": moment,
                "gen_mw": 4.0 * (rest + (share * rest if published is None else published)),
                "source": f"{ESTIMATED}{missing[0]}" if published is None else "smard",
            }
        )
    log.info("solar of %s on %s estimated at %.1f%% of the others", missing[0], day, 100 * share)
    moments = pl.from_epoch("_epoch", time_unit="ms").dt.replace_time_zone("UTC")
    added = pl.DataFrame(rows).select(
        pl.lit(frame["zone"][0]).alias("zone"),
        moments.cast(UTC_DATETIME).alias("ts_utc"),
        pl.lit(15, dtype=pl.Int16).alias("resolution_min"),
        pl.lit("solar").alias("fuel"),
        "gen_mw",
        "source",
    )
    return pl.concat([frame, added]).sort("ts_utc", "fuel")


def _day(day: dt.date) -> list[int]:
    """Every quarter-hour of one local day, in epoch milliseconds: 92, 96 or 100 of them."""
    first, last = (
        dt.datetime.combine(day + dt.timedelta(days=n), dt.time(), _TIMEZONE) for n in (0, 1)
    )
    return list(range(int(first.timestamp() * 1000), int(last.timestamp() * 1000), 900_000))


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
