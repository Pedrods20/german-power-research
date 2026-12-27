"""Ingestion orchestration tests.

One dataset failing must never stop the others, and a run fails only when a
target genuinely failed. Fake sources stand in for the network.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import replace
from itertools import pairwise
from pathlib import Path
from zoneinfo import ZoneInfo

import polars as pl
import pytest

from gpa import pipeline, store
from gpa.forecast.panel import build_panel
from gpa.pipeline import Outcome
from gpa.schema import empty_frame
from gpa.sources.base import UpstreamError
from gpa.zones import EUROPEAN_PEAKLOAD, Zone, get_zone

START = dt.datetime(2026, 6, 1, tzinfo=dt.UTC)
END = dt.datetime(2026, 6, 8, tzinfo=dt.UTC)
HOURS = 7 * 24


@pytest.fixture(autouse=True)
def temporary_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Redirect the store so no test can touch the committed repository data."""
    monkeypatch.setenv("GPA_DATA_ROOT", str(tmp_path))
    return tmp_path


def load_rows(zone: str, start: dt.datetime, end: dt.datetime) -> pl.DataFrame:
    """A valid load frame spanning the requested window, hourly."""
    stamps = pl.datetime_range(start, end, "1h", time_zone="UTC", eager=True, closed="left")
    return pl.DataFrame(
        {
            "zone": [zone] * stamps.len(),
            "ts_utc": stamps,
            "resolution_min": [60] * stamps.len(),
            "load_mw": [1000.0 + i for i in range(stamps.len())],
            "source": ["fake"] * stamps.len(),
        },
        schema={
            "zone": pl.String,
            "ts_utc": pl.Datetime("us", "UTC"),
            "resolution_min": pl.Int16,
            "load_mw": pl.Float64,
            "source": pl.String,
        },
    )


class FakeSource:
    """A source whose behaviour each test dictates."""

    name: str = "fake"
    datasets: tuple[str, ...] = ("load",)
    max_window_days: int | None = None

    def __init__(self, behaviour: str = "ok", max_window_days: int | None = None) -> None:
        self.behaviour = behaviour
        self.max_window_days = max_window_days
        self.calls: list[tuple[dt.datetime, dt.datetime]] = []

    def fetch(self, zone: Zone, dataset: str, start: dt.datetime, end: dt.datetime) -> pl.DataFrame:
        self.calls.append((start, end))
        if self.behaviour == "upstream":
            raise UpstreamError("provider returned 503")
        if self.behaviour == "boom":
            raise RuntimeError("an error nobody anticipated")
        if self.behaviour == "empty":
            return empty_frame("load")
        if self.behaviour == "bad_schema":
            return load_rows(zone.code, start, end).with_columns(
                pl.lit("not a number").alias("load_mw")
            )
        return load_rows(zone.code, start, end)


class PublishedPrices:
    """Day-ahead prices as an auction releases them.

    Each local delivery day becomes available whole at 13:00 market time on the
    day before, after the noon gate, and nothing later than ``now`` exists.
    """

    name: str = "published"
    datasets: tuple[str, ...] = ("price",)
    max_window_days: int | None = None

    def __init__(self, now: dt.datetime) -> None:
        self.now = now
        self.calls: list[tuple[dt.datetime, dt.datetime]] = []

    def fetch(self, zone: Zone, dataset: str, start: dt.datetime, end: dt.datetime) -> pl.DataFrame:
        self.calls.append((start, end))
        market = ZoneInfo(zone.timezone)
        stamps = pl.datetime_range(start, end, "1h", time_zone="UTC", eager=True, closed="left")
        published = [
            stamp
            for stamp in stamps.to_list()
            if dt.datetime.combine(
                stamp.astimezone(market).date() - dt.timedelta(days=1), dt.time(13), market
            )
            <= self.now
        ]
        if not published:
            return empty_frame("price")
        hours = [int(stamp.timestamp()) // 3600 for stamp in published]
        return pl.DataFrame(
            {
                "zone": [zone.code] * len(published),
                "ts_utc": published,
                "resolution_min": [60] * len(published),
                "price": [30.0 + hour % 24 + 0.1 * (hour // 24) for hour in hours],
                "currency": ["EUR"] * len(published),
                "source": [self.name] * len(published),
            },
            schema={
                "zone": pl.String,
                "ts_utc": pl.Datetime("us", "UTC"),
                "resolution_min": pl.Int16,
                "price": pl.Float64,
                "currency": pl.String,
                "source": pl.String,
            },
        )


def fake_zone(code: str = "ZZ-TEST", source: str = "fake") -> Zone:
    return Zone(
        code=code,
        name=f"Test zone {code}",
        timezone="Europe/Berlin",
        currency="EUR",
        peak=EUROPEAN_PEAKLOAD,
        sources={"load": source},
        source_keys={},
    )


def install(
    monkeypatch: pytest.MonkeyPatch,
    zones: list[Zone],
    sources: dict[str, FakeSource],
) -> None:
    """Point the registry and the zone list at the fakes for one test."""
    monkeypatch.setattr(pipeline, "ZONES", tuple(zones))
    monkeypatch.setattr(pipeline, "get_zone", {z.code: z for z in zones}.__getitem__)
    monkeypatch.setattr(pipeline, "get_source", sources.__getitem__)


# --- Outcome classification -------------------------------------------------


def test_a_successful_fetch_is_written(monkeypatch: pytest.MonkeyPatch) -> None:
    zone = fake_zone()
    install(monkeypatch, [zone], {"fake": FakeSource("ok")})

    results = pipeline.ingest(start=START, end=END)

    assert len(results) == 1
    assert results[0].outcome is Outcome.WRITTEN
    assert results[0].rows == HOURS
    assert store.read("load", zone.code).height == HOURS


def test_an_empty_provider_response_is_empty_not_failed(monkeypatch: pytest.MonkeyPatch) -> None:
    """A provider with nothing for the window is a normal outcome."""
    install(monkeypatch, [fake_zone()], {"fake": FakeSource("empty")})

    results = pipeline.ingest(start=START, end=END)

    assert results[0].outcome is Outcome.EMPTY


def test_an_upstream_error_is_failed(monkeypatch: pytest.MonkeyPatch) -> None:
    install(monkeypatch, [fake_zone()], {"fake": FakeSource("upstream")})

    results = pipeline.ingest(start=START, end=END)

    assert results[0].outcome is Outcome.FAILED
    assert "503" in results[0].detail


def test_a_schema_violation_is_failed_and_writes_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A provider that changed shape must fail loudly, not store bad rows."""
    zone = fake_zone()
    install(monkeypatch, [zone], {"fake": FakeSource("bad_schema")})

    results = pipeline.ingest(start=START, end=END)

    assert results[0].outcome is Outcome.FAILED
    assert "schema" in results[0].detail.lower()
    assert store.read("load", zone.code).is_empty()


def test_an_unanticipated_exception_is_contained(monkeypatch: pytest.MonkeyPatch) -> None:
    """A bug in one adapter must degrade to FAILED, never crash the run."""
    install(monkeypatch, [fake_zone()], {"fake": FakeSource("boom")})

    results = pipeline.ingest(start=START, end=END)

    assert results[0].outcome is Outcome.FAILED
    assert "RuntimeError" in results[0].detail


# --- Isolation between zones ------------------------------------------------


def test_one_failing_zone_does_not_stop_the_others(monkeypatch: pytest.MonkeyPatch) -> None:
    """The rule the whole module exists to guarantee.

    A broken provider must leave every other target updating normally.
    """
    zones = [fake_zone("AA", "fake"), fake_zone("BB", "broken"), fake_zone("DD", "fake")]
    install(monkeypatch, zones, {"fake": FakeSource("ok"), "broken": FakeSource("upstream")})

    counts = pipeline.summarise(pipeline.ingest(start=START, end=END))

    assert counts == {"written": 2, "empty": 0, "failed": 1}
    assert store.read("load", "AA").height == HOURS
    assert store.read("load", "DD").height == HOURS


def test_an_unknown_source_name_fails_only_its_own_target(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    zone = fake_zone(source="typo")

    def raising(name: str) -> FakeSource:
        raise KeyError(f"unknown source {name!r}")

    monkeypatch.setattr(pipeline, "ZONES", (zone,))
    monkeypatch.setattr(pipeline, "get_source", raising)

    results = pipeline.ingest(start=START, end=END)

    assert results[0].outcome is Outcome.FAILED
    assert "typo" in results[0].detail


# --- Chunking ---------------------------------------------------------------


def test_a_source_window_cap_overrides_the_callers_chunk(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A provider may reject long windows, so the source cap has to win.

    The caller asks for 60-day chunks; the source declares 2. The run must issue
    several short requests rather than one the provider would reject.
    """
    source = FakeSource("ok", max_window_days=2)
    install(monkeypatch, [fake_zone()], {"fake": source})

    pipeline.ingest(start=START, end=END, chunk_days=60)

    assert len(source.calls) == 4
    for call_start, call_end in source.calls:
        assert call_end - call_start <= dt.timedelta(days=2)


def test_an_uncapped_source_uses_the_callers_chunk(monkeypatch: pytest.MonkeyPatch) -> None:
    source = FakeSource("ok", max_window_days=None)
    install(monkeypatch, [fake_zone()], {"fake": source})

    pipeline.ingest(start=START, end=END, chunk_days=60)

    assert len(source.calls) == 1
    assert source.calls[0] == (START, END)


def test_chunks_tile_the_window_without_gaps_or_overlap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = FakeSource("ok", max_window_days=3)
    install(monkeypatch, [fake_zone()], {"fake": source})

    pipeline.ingest(start=START, end=END)

    assert source.calls[0][0] == START
    assert source.calls[-1][1] == END
    for (_, previous_end), (next_start, _) in pairwise(source.calls):
        assert previous_end == next_start


# --- Dry run ----------------------------------------------------------------


def test_dry_run_validates_but_writes_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    """Proves an adapter works without touching the committed repository."""
    zone = fake_zone()
    install(monkeypatch, [zone], {"fake": FakeSource("ok")})

    results = pipeline.ingest(start=START, end=END, dry_run=True)

    assert results[0].outcome is Outcome.WRITTEN
    assert results[0].rows == HOURS
    assert store.read("load", zone.code).is_empty()


# --- Target selection -------------------------------------------------------


def test_resolve_targets_defaults_to_every_zone_and_dataset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    install(monkeypatch, [fake_zone("AA"), fake_zone("BB")], {"fake": FakeSource()})

    assert len(pipeline.resolve_targets()) == 2


def test_resolve_targets_narrows_by_zone_and_dataset(monkeypatch: pytest.MonkeyPatch) -> None:
    install(monkeypatch, [fake_zone("AA"), fake_zone("BB")], {"fake": FakeSource()})

    assert [target[0].code for target in pipeline.resolve_targets(zones=["BB"])] == ["BB"]
    assert pipeline.resolve_targets(datasets=["price"]) == []


# --- Window validation ------------------------------------------------------


def test_a_naive_start_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    """A naive datetime would be silently assumed UTC and shift every window."""
    install(monkeypatch, [fake_zone()], {"fake": FakeSource()})

    with pytest.raises(ValueError, match="timezone-aware"):
        pipeline.ingest(start=dt.datetime(2026, 6, 1), end=END)


def test_a_naive_end_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    install(monkeypatch, [fake_zone()], {"fake": FakeSource()})

    with pytest.raises(ValueError, match="timezone-aware"):
        pipeline.ingest(start=START, end=dt.datetime(2026, 6, 8))


def test_an_inverted_window_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    install(monkeypatch, [fake_zone()], {"fake": FakeSource()})

    with pytest.raises(ValueError, match="must precede"):
        pipeline.ingest(start=END, end=START)


def test_a_negative_lookback_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    install(monkeypatch, [fake_zone()], {"fake": FakeSource()})

    with pytest.raises(ValueError, match="negative"):
        pipeline.ingest(lookback_days=-1)


# --- Checkpoint and publication horizon -------------------------------------

NOW = dt.datetime(2026, 6, 30, 8, tzinfo=dt.UTC)  # 10:00 in Berlin, before the D-1 gate


def pin_clock(monkeypatch: pytest.MonkeyPatch, now: dt.datetime = NOW) -> None:
    monkeypatch.setattr(pipeline, "now_utc", lambda: now)


def delivery_features(zone: Zone, delivery: dt.date) -> pl.DataFrame:
    prepared = build_panel(store.read("price", zone.code), zone, delivery_date=delivery)
    return prepared.frame.filter(pl.col("local_date") == delivery)


def test_a_cold_store_starts_the_lookback_before_now(monkeypatch: pytest.MonkeyPatch) -> None:
    source = FakeSource()
    install(monkeypatch, [fake_zone()], {"fake": source})
    pin_clock(monkeypatch)

    [result] = pipeline.ingest(lookback_days=7)

    assert source.calls == [(NOW - dt.timedelta(days=7), NOW)]
    assert (result.start, result.end) == (NOW - dt.timedelta(days=7), NOW)
    assert "2026-06-23 08:00 to 2026-06-30 08:00 UTC" in str(result)


def test_a_run_after_missed_schedules_resumes_from_the_checkpoint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Three months without a run are recovered in one call. A fixed trailing
    window would have fetched the last week and left the rest missing forever."""
    zone = fake_zone()
    seeded_until = NOW - dt.timedelta(days=90)
    store.write(load_rows(zone.code, seeded_until - dt.timedelta(days=3), seeded_until), "load")
    source = FakeSource()
    install(monkeypatch, [zone], {"fake": source})
    pin_clock(monkeypatch)

    pipeline.ingest(lookback_days=7)

    resume = seeded_until - dt.timedelta(hours=1) - dt.timedelta(days=7)
    assert source.calls[0][0] == resume
    assert source.calls[-1][1] == NOW
    assert all(first[1] == second[0] for first, second in pairwise(source.calls))
    stamps = store.read("load", zone.code)["ts_utc"]
    assert stamps.min() == resume
    assert stamps.max() == NOW - dt.timedelta(hours=1)
    assert stamps.diff().drop_nulls().unique().to_list() == [dt.timedelta(hours=1)]


def test_a_recent_checkpoint_still_refetches_the_revision_overlap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    zone = fake_zone()
    store.write(
        load_rows(zone.code, NOW - dt.timedelta(days=1), NOW - dt.timedelta(hours=2)), "load"
    )
    source = FakeSource()
    install(monkeypatch, [zone], {"fake": source})
    pin_clock(monkeypatch)

    pipeline.ingest(lookback_days=7)

    assert source.calls == [(NOW - dt.timedelta(hours=3) - dt.timedelta(days=7), NOW)]


def test_only_datasets_published_before_delivery_extend_past_now(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    zone = replace(fake_zone(), sources={"load": "fake", "price": "published"})
    load, prices = FakeSource(), PublishedPrices(NOW)
    install(monkeypatch, [zone], {"fake": load, "published": prices})
    pin_clock(monkeypatch)

    pipeline.ingest(lookback_days=1)

    assert load.calls[-1][1] == NOW
    assert prices.calls[-1][1] == NOW + dt.timedelta(days=pipeline.PUBLISHED_AHEAD_DAYS["price"])


def test_prices_published_ahead_of_now_do_not_move_the_overlap_forward(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """After the D-1 auction the store holds delivery day D, which is later than
    now. The overlap must still count back from now, not from tomorrow."""
    afternoon = NOW + dt.timedelta(hours=6)  # 16:00 in Berlin, after publication
    zone = get_zone("DE-LU")
    prices = PublishedPrices(afternoon)
    install(monkeypatch, [zone], {"energy_charts": prices})
    pin_clock(monkeypatch, afternoon)

    pipeline.ingest(["DE-LU"], ["price"], lookback_days=2)
    assert store.last_ingested("price", "DE-LU") == dt.datetime(2026, 7, 1, 21, tzinfo=dt.UTC)

    pipeline.ingest(["DE-LU"], ["price"], lookback_days=2)
    assert prices.calls[-1] == (
        afternoon - dt.timedelta(days=2),
        afternoon + dt.timedelta(days=2),
    )


def test_explicit_bounds_ignore_the_checkpoint(monkeypatch: pytest.MonkeyPatch) -> None:
    zone = fake_zone()
    store.write(load_rows(zone.code, END, END + dt.timedelta(days=30)), "load")
    source = FakeSource()
    install(monkeypatch, [zone], {"fake": source})

    pipeline.ingest(start=START, end=END)

    assert source.calls == [(START, END)]


def test_an_explicit_end_on_an_empty_store_counts_back_the_lookback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = FakeSource()
    install(monkeypatch, [fake_zone()], {"fake": source})

    pipeline.ingest(end=END, lookback_days=7)

    assert source.calls == [(START, END)]


def test_a_morning_run_keeps_the_previous_days_already_published_prices(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """At 10:00 on D-1 the whole of D-1 has been public since the day before.
    Its daily aggregates are features for delivery day D, and the panel drops
    an incomplete day entirely, so a request capped at now left D without them."""
    zone = get_zone("DE-LU")
    install(monkeypatch, [zone], {"energy_charts": PublishedPrices(NOW)})
    pin_clock(monkeypatch)

    pipeline.ingest(["DE-LU"], ["price"], lookback_days=10)

    target = delivery_features(zone, dt.date(2026, 7, 1))
    assert target.height == 24
    assert target.select("price_d1", "price_d1_mean", "price_d1_end").null_count().row(0) == (
        0,
        0,
        0,
    )
    assert target["price"].null_count() == 24


def test_capping_prices_at_now_reproduces_the_missing_previous_day(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Negative control for the test above: the old ceiling starves day D."""
    zone = get_zone("DE-LU")
    install(monkeypatch, [zone], {"energy_charts": PublishedPrices(NOW)})

    pipeline.ingest(["DE-LU"], ["price"], start=NOW - dt.timedelta(days=10), end=NOW)

    target = delivery_features(zone, dt.date(2026, 7, 1))
    assert target["price_d1_mean"].null_count() == 24
    assert target["price_d1"].null_count() > 0


# --- Reporting --------------------------------------------------------------


def test_summarise_counts_every_outcome_including_zeros() -> None:
    assert pipeline.summarise([]) == {"written": 0, "empty": 0, "failed": 0}


def test_result_renders_rows_when_written_and_detail_otherwise() -> None:
    written = pipeline.IngestResult("AA", "load", "fake", Outcome.WRITTEN, rows=1234)
    failed = pipeline.IngestResult("BB", "load", "fake", Outcome.FAILED, detail="503")

    assert "1,234 rows" in str(written)
    assert "503" in str(failed)


# --- One provider per forecast run ------------------------------------------


class Provider:
    """Load and generation, or a failure on the named datasets; it records its calls."""

    max_window_days: int | None = None
    datasets: tuple[str, ...] = ("load", "generation")

    def __init__(self, name: str, failing: dict[str, str] | None = None) -> None:
        self.name = name
        self.failing = failing or {}
        self.calls: list[str] = []

    def fetch(self, zone: Zone, dataset: str, start: dt.datetime, end: dt.datetime) -> pl.DataFrame:
        self.calls.append(dataset)
        mode = self.failing.get(dataset)
        if mode == "upstream":
            raise UpstreamError("503 after retries")
        if mode == "bug":
            raise RuntimeError("payload changed shape")
        if mode == "empty":
            return empty_frame(dataset)
        rows = load_rows(zone.code, START, END).with_columns(source=pl.lit(self.name))
        if dataset == "generation":
            rows = rows.rename({"load_mw": "gen_mw"}).with_columns(fuel=pl.lit("wind"))
        return rows


def refresh(monkeypatch: pytest.MonkeyPatch, primary: Provider, backup: Provider):
    zone = replace(fake_zone(), sources={"load": "primary", "generation": "primary"})
    install(monkeypatch, [zone], {"primary": primary, "backup": backup})  # type: ignore[dict-item]
    results = pipeline.refresh_inputs(zone.code, ["load", "generation"], fallback="backup")
    stored = {name: set(store.read(name, zone.code)["source"]) for name in ("load", "generation")}
    return results, stored


def test_a_healthy_primary_never_calls_the_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    backup = Provider("backup")
    results, stored = refresh(monkeypatch, Provider("primary"), backup)
    assert stored == {"load": {"primary"}, "generation": {"primary"}}
    assert backup.calls == []
    assert [r.outcome for r in results] == [Outcome.WRITTEN] * 2


@pytest.mark.parametrize("mode", ["upstream", "empty", "bug"])
def test_a_partial_primary_failure_moves_every_dataset_to_the_fallback(
    monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    """Load arrived from the primary, but the run must not mix the two providers."""
    results, stored = refresh(
        monkeypatch, Provider("primary", {"generation": mode}), Provider("backup")
    )
    assert stored == {"load": {"backup"}, "generation": {"backup"}}
    assert results[0].outcome is Outcome.FAILED and results[0].source == "primary"
    assert results[-1].outcome is Outcome.WRITTEN


def test_the_first_failure_stops_further_requests_to_the_primary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    primary = Provider("primary", {"load": "upstream"})
    refresh(monkeypatch, primary, Provider("backup"))
    assert primary.calls == ["load"]


def test_a_spent_time_budget_moves_on_to_the_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pipeline, "PRIMARY_BUDGET_SECONDS", -1.0)
    primary = Provider("primary")
    _, stored = refresh(monkeypatch, primary, Provider("backup"))
    assert primary.calls == []
    assert stored["load"] == {"backup"}


def test_both_providers_failing_writes_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    results, stored = refresh(
        monkeypatch,
        Provider("primary", {"generation": "upstream"}),
        Provider("backup", {"generation": "upstream"}),
    )
    assert stored == {"load": set(), "generation": set()}
    assert results[-1].outcome is Outcome.FAILED


class Quarters:
    """Complete quarter-hours of load, wind and solar, but for one fuel on one local day."""

    max_window_days: int | None = None
    datasets: tuple[str, ...] = ("load", "generation")

    def __init__(self, name: str, *, lacking: str = "", held: int = 0, down: bool = False) -> None:
        self.name, self.lacking, self.held, self.down = name, lacking, held, down
        self.calls: list[str] = []

    def fetch(self, zone: Zone, dataset: str, start: dt.datetime, end: dt.datetime) -> pl.DataFrame:
        self.calls.append(dataset)
        if self.down:
            raise UpstreamError("503 after retries")
        day, stop = (
            dt.datetime.combine(REQUIRED + dt.timedelta(days=n), dt.time(), ZoneInfo(zone.timezone))
            for n in (0, 1)
        )
        stamps = pl.datetime_range(
            day.astimezone(dt.UTC) - dt.timedelta(days=1),
            stop.astimezone(dt.UTC),
            "15m",
            closed="left",
            eager=True,
        )
        base = pl.DataFrame({"ts_utc": stamps}).select(
            pl.lit(zone.code).alias("zone"),
            pl.col("ts_utc").cast(pl.Datetime("us", "UTC")),
            pl.lit(15, dtype=pl.Int16).alias("resolution_min"),
        )
        if dataset == "load":
            columns = [pl.lit(50_000.0).alias("load_mw"), pl.lit(self.name).alias("source")]
            return base.with_columns(columns)
        frames = []
        for fuel in ("solar", "wind"):
            rows = base
            if fuel == self.lacking:
                missing_from = day.astimezone(dt.UTC) + dt.timedelta(minutes=15 * self.held)
                rows = rows.filter(pl.col("ts_utc") < missing_from)
            frames.append(
                rows.with_columns(
                    pl.lit(fuel).alias("fuel"),
                    pl.lit(1_000.0).alias("gen_mw"),
                    pl.lit(self.name).alias("source"),
                )
            )
        return pl.concat(frames).sort("ts_utc", "fuel")


REQUIRED = dt.date(2026, 10, 26)


def refresh_for(monkeypatch: pytest.MonkeyPatch, primary: Quarters, backup: Quarters, day=REQUIRED):
    zone = replace(get_zone("DE-LU"), sources={"load": "primary", "generation": "primary"})
    install(monkeypatch, [zone], {"primary": primary, "backup": backup})  # type: ignore[dict-item]
    results = pipeline.refresh_inputs(
        zone.code, ["load", "generation"], fallback="backup", required_day=day
    )
    stored = {name: set(store.read(name, zone.code)["source"]) for name in ("load", "generation")}
    return results, stored


@pytest.mark.parametrize("held", [0, 39, 95])
def test_a_primary_without_the_solar_of_the_day_needed_yields_to_the_fallback(
    monkeypatch: pytest.MonkeyPatch, held: int
) -> None:
    """The provider answers, with load and wind in full and none or part of the solar."""
    primary, backup = Quarters("primary", lacking="solar", held=held), Quarters("backup")
    results, stored = refresh_for(monkeypatch, primary, backup)
    assert stored == {"load": {"backup"}, "generation": {"backup"}}
    assert "2026-10-26 incomplete" in results[0].detail
    assert (results[-1].source, results[-1].outcome) == ("backup", Outcome.WRITTEN)


def test_a_complete_primary_is_kept_when_a_day_is_required(monkeypatch: pytest.MonkeyPatch) -> None:
    backup = Quarters("backup")
    results, stored = refresh_for(monkeypatch, Quarters("primary"), backup)
    assert stored == {"load": {"primary"}, "generation": {"primary"}}
    assert backup.calls == []
    assert [r.outcome for r in results] == [Outcome.WRITTEN] * 2


@pytest.mark.parametrize("backup", [{"lacking": "solar"}, {"down": True}])
def test_the_primary_is_kept_when_the_fallback_cannot_complete_the_day(
    monkeypatch: pytest.MonkeyPatch, backup: dict[str, object]
) -> None:
    """The run goes on, so that the naive forecasts still get their prices."""
    primary = Quarters("primary", lacking="solar")
    results, stored = refresh_for(monkeypatch, primary, Quarters("backup", **backup))  # type: ignore[arg-type]
    assert stored == {"load": {"primary"}, "generation": {"primary"}}
    assert (results[-1].source, results[-1].outcome) == ("primary", Outcome.WRITTEN)


def test_the_real_zone_can_refresh_every_issue_input_from_smard() -> None:
    from gpa.forecast.provenance import ISSUE_SOURCES
    from gpa.sources import REGISTRY

    assert set(ISSUE_SOURCES) <= set(REGISTRY["smard"].datasets)
    assert set(ISSUE_SOURCES) <= set(get_zone("DE-LU").sources)
