"""Reference tables outside the interval store, replaced wholesale on every write."""

from __future__ import annotations

import os
from pathlib import Path

import polars as pl

from gpa.store import atomic_parquet

CAPACITY_SCHEMA = pl.Schema(
    {
        "country": pl.String,
        "time_step": pl.String,
        "period": pl.String,
        "as_of": pl.Date,
        "technology": pl.String,
        "value": pl.Float64,
        "unit": pl.String,
        "is_planned": pl.Boolean,
        "source": pl.String,
    }
)
"""Installed capacity: ``period`` is the provider's label, ``as_of`` the date it ends.

A "planned" series is a policy target, not a measurement, so it is a separate row.
"""

ABLATION_SCHEMA = pl.Schema(
    {
        "zone": pl.String,
        "model": pl.String,
        "include_fundamentals": pl.Boolean,
        "n": pl.Int64,
        "mae": pl.Float64,
        "rmse": pl.Float64,
        "skill_vs_best_baseline_pct": pl.Float64,
        "test_start": pl.String,
        "test_end": pl.String,
    }
)
"""Overall scores with and without fundamentals: a labelled diagnostic, never a release."""

QUARTER_HOUR_SCHEMA = pl.Schema(
    {
        "strategy": pl.String,
        "resolution": pl.String,
        "power_mw": pl.Float64,
        "energy_mwh": pl.Float64,
        "days": pl.UInt32,
        "profit_eur": pl.Float64,
        "eur_per_mw_day": pl.Float64,
        "sample_start": pl.Date,
        "sample_end": pl.Date,
    }
)
"""Battery margin on quarter-hour prices against the same days' hourly averages."""

BALANCING_SCHEMA = pl.Schema(
    {
        "delivery_date": pl.Date,
        "product": pl.String,
        "block_start_hour": pl.Int8,
        "price_eur_mw_h": pl.Float64,
        "source": pl.String,
    }
)
"""German balancing capacity prices per four-hour block: FCR, aFRR_POS and aFRR_NEG."""

GENERATION_MONTHLY_SCHEMA = pl.Schema(
    {
        "month": pl.String,
        "fuel": pl.String,
        "energy_mwh": pl.Float64,
        "source": pl.String,
    }
)
"""German net generation by fuel and local month, for the generation-mix chart only."""

_TABLES = {
    "capacity": (
        "capacity/installed_power.parquet",
        CAPACITY_SCHEMA,
        ["country", "time_step", "technology", "as_of"],
    ),
    "fundamentals_ablation": (
        "fundamentals_ablation/scores.parquet",
        ABLATION_SCHEMA,
        ["model", "include_fundamentals"],
    ),
    "quarter_hour_value": (
        "quarter_hour_value/margins.parquet",
        QUARTER_HOUR_SCHEMA,
        ["energy_mwh", "strategy", "resolution"],
    ),
    "balancing_capacity": (
        "balancing/capacity_results.parquet",
        BALANCING_SCHEMA,
        ["delivery_date", "product", "block_start_hour"],
    ),
    "generation_monthly": (
        "generation/monthly.parquet",
        GENERATION_MONTHLY_SCHEMA,
        ["month", "fuel"],
    ),
}


def path(name: str) -> Path:
    default = Path(__file__).resolve().parents[2] / "data" / "reference"
    return Path(os.environ.get("GPA_REFERENCE_ROOT") or default) / _TABLES[name][0]


def read(name: str) -> pl.DataFrame:
    file = path(name)
    return pl.read_parquet(file) if file.exists() else pl.DataFrame(schema=_TABLES[name][1])


def write(name: str, frame: pl.DataFrame) -> Path:
    """Replace the table: a provider re-serves its full series, and a revised target may vanish."""
    _, schema, keys = _TABLES[name]
    file = path(name)
    if not frame.is_empty():
        atomic_parquet(frame.select(schema.names()).sort(keys), file)
    return file
