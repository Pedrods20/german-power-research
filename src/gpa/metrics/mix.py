"""Generation mix as shares of monthly energy."""

from __future__ import annotations

import polars as pl

__all__ = ["generation_mix"]


def generation_mix(monthly: pl.DataFrame) -> pl.DataFrame:
    """Energy share by fuel and month.

    Pumped storage can be net negative over a month; its share is then negative and
    the others exceed 100 percent, which is the honest arithmetic.
    """
    return monthly.select(
        "month",
        "fuel",
        "energy_mwh",
        (pl.col("energy_mwh") / pl.col("energy_mwh").sum().over("month") * 100.0).alias(
            "share_pct"
        ),
    ).sort(["month", "share_pct"], descending=[False, True])
