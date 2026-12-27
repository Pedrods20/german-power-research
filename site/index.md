---
title: Market view
---

# German power: price shape and battery value

[One-page brief (PDF)](https://pedrocabral.io/fichas/german-power-prices-batteries.pdf)

```js
const yearly = [...await FileAttachment("data/capacity_price_yearly.parquet").parquet()]
  .filter((d) => d.zone === "DE-LU")
  .sort((a, b) => a.year.localeCompare(b.year));
const shape = [...await FileAttachment("data/price_shape.parquet").parquet()];
const marginYearly = [...await FileAttachment("data/battery_margin_yearly.parquet").parquet()];
const monthlyMargins = [...await FileAttachment("data/battery_monthly.parquet").parquet()];
const attributionRows = [...await FileAttachment("data/battery_attribution.parquet").parquet()];
const revenueStack = [...await FileAttachment("data/revenue_stack.parquet").parquet()];
const quarterHours = [...await FileAttachment("data/quarter_hour_value.parquet").parquet()];
const capacity = [...await FileAttachment("data/capacity.parquet").parquet()];
const ledgerStatus = await FileAttachment("data/ledger_status.json").json();
const ridgeArm = ledgerStatus.arms.find((d) => d.model === "ridge");
const ledgerDate = ledgerStatus.as_of ? ledgerStatus.as_of.slice(0, 10) : "this build";
const yearlyCap = capacity.filter((d) => d.time_step === "yearly" && !d.is_planned);
const capAt = (technology, period) => yearlyCap.find((d) => d.technology === technology && String(d.period) === period);
const first = yearly[0];
const last = yearly[yearly.length - 1];
const latestFull = yearly[yearly.length - 2];
const crisis = yearly.find((d) => d.year === "2022");
const foresight4 = marginYearly
  .filter((d) => d.strategy === "perfect_foresight" && d.energy_mwh === 4)
  .sort((a, b) => a.year.localeCompare(b.year));
const foresight = (period) => foresight4.find((d) => d.year === period);
const eur = (v) => v.toLocaleString("en", {maximumFractionDigits: 0});
const num = (v) => v.toFixed(1);
const pct = (v) => `${v.toFixed(0)}%`;
const share = (v) => pct(100 * v);
const rate = (v) => `${num(100 * v)}%`;
const signedPrice = (v) => `${v >= 0 ? "+" : "−"}${Math.abs(v).toFixed(2)}`;
```

```js
const capture = d3.groups(monthlyMargins.filter((d) => d.energy_mwh === 4), (d) => String(d.month).slice(0, 4))
  .map(([year, rows]) => {
    const total = (strategy) => d3.sum(rows.filter((d) => d.strategy === strategy), (d) => d.profit_eur);
    return {year, perfect: total("perfect_foresight"), naive: total("naive_similar_day"), ridge: total("ridge")};
  })
  .sort((a, b) => a.year.localeCompare(b.year));
const captureRows = capture.flatMap((d) => [
  {year: d.year, strategy: "Repeat the last similar day", value: 100 * d.naive / d.perfect},
  {year: d.year, strategy: "Ridge forecast", value: 100 * d.ridge / d.perfect},
]);
const captureFirst = capture[0];
const captureLast = capture[capture.length - 1];
const surprise = attributionRows.filter((d) => d.energy_mwh === 4 && d.dimension === "shape_surprise");
const typicalDays = surprise.filter((d) => d.bucket.startsWith("1") || d.bucket.startsWith("2"));
const atypical = surprise.find((d) => d.bucket.startsWith("5"));
const disagrees = attributionRows.find((d) => d.energy_mwh === 4 && d.dimension === "forecast_disagreement" && d.bucket.startsWith("5"));
const stack = (year, market) => revenueStack.find((d) => d.energy_mwh === 4 && d.year === year && d.market === market);
const stackLast = d3.max(revenueStack.filter((d) => d.year !== "all"), (d) => d.year);
const closing = (year) => stack(year, "day_ahead").eur_per_mw_day / stack(year, "afrr").eur_per_mw_day;
const quarterUplift = (energy) => {
  const at = (resolution) => quarterHours.find((d) => d.energy_mwh === energy && d.strategy === "perfect_foresight" && d.resolution === resolution);
  return at("quarter_hour").eur_per_mw_day / at("hourly").eur_per_mw_day - 1;
};
const fleetGw = capAt("Battery storage (power)", last.year).value;
const run = (await FileAttachment("data/forecast.json").json()).runs.find((d) => d.zone === "DE-LU");
const sens = [...await FileAttachment("data/battery_sensitivities.parquet").parquet()];
const base4 = sens.find((d) => d.strategy === "ridge" && d.energy_mwh === 4 && d.scenario === "base");
const similar4 = sens.find((d) => d.strategy === "naive_similar_day" && d.energy_mwh === 4 && d.scenario === "base");
const scoreRows = [...await FileAttachment("data/forecast_scores.parquet").parquet()]
  .filter((d) => d.scope === "overall" && String(d.zone) === "DE-LU");
const maeOf = (model) => scoreRows.find((d) => d.model === model).mae;
```

A rule that repeats the last similar day captured most of the simulated
day-ahead margin available to a four-hour battery in Germany–Luxembourg (DE-LU).
A price forecast added value mainly on days when the daily price pattern
departed from recent experience.

- **The simple rule sets a high benchmark.** It captured
  **${pct(100 * captureLast.naive / captureLast.perfect)}** of the margin attainable
  with advance knowledge of realised prices in ${captureLast.year} (through 12 September),
  compared with **${pct(100 * captureFirst.naive / captureFirst.perfect)}** in
  ${captureFirst.year}.
- **The forecast's contribution is concentrated.** The fifth of days with the
  most atypical realised price patterns accounted for
  **${share(atypical.incremental_share)}** of the forecast's incremental gross margin.
  Identifying those days requires realised prices.
- **Balancing capacity remains a separate benchmark.** Simulated day-ahead
  arbitrage margin rose from **${share(closing("2021"))}** of aFRR capacity payments
  in 2021 to **${share(closing(stackLast))}** in ${stackLast} (through 12 September).

- **Day-ahead prices (${first.year} and ${last.year} through ${priceEnd}).** The
  on-peak minus off-peak spread moved from **${signedPrice(first.spread)} to
  ${signedPrice(last.spread)} EUR/MWh**. The average daily high–low range widened
  from **${num(first.intraday_spread_pct_of_price)}% to ${num(last.intraday_spread_pct_of_price)}%**
  of baseload. Negative-price hours rose from **${num(first.negative_pct)}% to ${num(last.negative_pct)}%**.
- **Solar capture (${first.year} and ${last.year} through ${solarEnd}).** Solar’s
  generation-weighted price fell from **${rate(first.solar_capture_rate)} to
  ${rate(last.solar_capture_rate)}** of the average day-ahead price.

[Forecast evidence](./forecast) · [Storage value](./battery) · [Methodology](./methodology)

## 1. The shape carries most of the value

```js
Plot.plot({
  title: "A rule that repeats the shape now takes over 90% of the ceiling",
  subtitle: "Share of the perfect-foresight day-ahead margin captured, 1 MW / 4 MWh battery, one cycle a day. 2020 starts on 3 January; 2026 runs to 12 September.",
  width, height: 280, marginLeft: 50,
  x: {type: "band", label: null},
  y: {label: "% of perfect foresight", grid: true, domain: [70, 100]},
  color: {legend: true, domain: ["Repeat the last similar day", "Ridge forecast"], range: ["#009E73", "#0072B2"]},
  marks: [Plot.lineY(captureRows, {x: "year", y: "value", stroke: "strategy", strokeWidth: 2.5, marker: "circle", tip: true})],
})
```

A 1 MW / 4 MWh battery dispatched once a day can, with perfect foresight, earn
EUR ${eur(foresight(captureLast.year).eur_per_mw_day)}/MW a day in
${captureLast.year}. A rule that repeats the last similar day's prices
captured ${pct(100 * captureFirst.naive / captureFirst.perfect)} of that in
${captureFirst.year} and **${pct(100 * captureLast.naive / captureLast.perfect)}**
in ${captureLast.year}. The forecast sits a few points above it every year. The
more regular the solar-driven shape becomes, the less room is left for a
forecast.

## 2. The forecast earns when the shape breaks

A per-hour Ridge regression, using inputs lagged to the 12:00 auction gate
on the day before delivery, reduced hourly mean absolute error (MAE) by
${num(run.best_skill_vs_best_baseline_pct)}%, from ${maeOf("naive_previous_day").toFixed(2)} to ${maeOf("ridge").toFixed(2)} EUR/MWh,
versus the previous-day forecast, the most accurate simple benchmark.
The retrospective test ran from ${run.test_start} to ${run.test_end}.

Against the similar-day rule, the strongest simple rule by simulated margin,
Ridge added ${num(100 * base4.incremental_vs_best_naive_eur_mw / similar4.profit_eur)}%
to gross margin, or ${eur(base4.incremental_vs_best_naive_eur_mw / (base4.days / 365.25))} EUR/MW
per year (1 MW / 4 MWh, ${base4.days.toLocaleString("en")} common days, before operating,
degradation and capital costs).

On the
${share(d3.sum(typicalDays, (d) => d.day_share))} of days whose shape was most
typical, Ridge **loses** to the simple rule; the most atypical fifth of days
carries **${share(atypical.incremental_share)}** of its gain. Negative-price days
were not the main source of gains. Before the auction, the forecast provides a
separate signal. The fifth of days on which Ridge projected the largest
advantage over the simple rule accounted for
**${share(disagrees.incremental_share)}** of the historical gain. A switching
rule used Ridge only when its projected advantage exceeded a threshold.
Across the battery sizes tested, its margin was within 0.1% of the margin
from using Ridge daily.

[Forecast evidence](./forecast) · [Storage value](./battery)

## 3. Solar capture and the daily price pattern

```js
const spreadSeries = yearly.flatMap((d) => [
  {year: d.year, metric: "On-peak minus off-peak block", value: d.spread_pct_of_price},
  {year: d.year, metric: "Daily high minus low", value: d.intraday_spread_pct_of_price},
]);
```

```js
Plot.plot({
  title: "The block premium fell as the daily range widened",
  subtitle: `Both as a percentage of each year's average price. The range uses hourly prices throughout. ${last.year} runs to ${priceEnd}.`,
  width, height: 320, marginLeft: 60, marginBottom: 40,
  x: {type: "band", label: null},
  y: {label: "% of that year's average price", grid: true},
  color: {legend: true, domain: ["On-peak minus off-peak block", "Daily high minus low"], range: ["#CC79A7", "#0072B2"]},
  marks: [
    Plot.lineY(spreadSeries, {x: "year", y: "value", stroke: "metric", strokeWidth: 2.5, marker: "circle", tip: true}),
    Plot.ruleY([0]),
  ],
})
```

Installed solar rose from ${num(first.solar_capacity_gw)} to
${num(last.solar_capacity_gw)} GW over the sample, and the price solar plants earn
fell from ${rate(first.solar_capture_rate)} to ${rate(last.solar_capture_rate)} of
the average price; wind's barely moved. The on-peak block (08:00–20:00 on
weekdays) went from a EUR ${num(first.spread)}/MWh premium to a
${num(Math.abs(last.spread))} discount, while the gap between the day's highest
and lowest hourly price rose from ${pct(first.intraday_spread_pct_of_price)} to
**${pct(last.intraday_spread_pct_of_price)}** of the average price.
${crisis.year}, the most expensive year, sits at
${pct(crisis.intraday_spread_pct_of_price)}: the gas crisis raised the price
level, and what changed afterwards is the shape.

```js
const shapeYears = [first.year, latestFull.year, last.year];
const shapeRows = shape.filter((d) => shapeYears.includes(d.year));
```

```js
Plot.plot({
  title: "Midday fell below the night; the evening became the peak",
  subtitle: "Mean price by market-local clock hour, indexed to each year's average price (100 = baseload).",
  width, height: 320, marginLeft: 60,
  x: {label: "hour, market local time", ticks: [0, 4, 8, 12, 16, 20, 23], grid: true},
  y: {label: "% of that year's average price", grid: true},
  color: {legend: true, domain: shapeYears, range: ["#999999", "#E69F00", "#0072B2"]},
  marks: [
    Plot.lineY(shapeRows, {x: "local_hour", y: "pct_of_baseload", stroke: "year", strokeWidth: 2.5, tip: true}),
    Plot.ruleY([100], {strokeDasharray: "3,3"}),
  ],
})
```

The day turned from a plateau into a trough between two peaks, and the trough
recurs around the middle of the day. That recurring pattern helps explain why a
simple rule captures much of the simulated margin. The ${crisis.year} gas crisis
coincided with the highest simulated margin in the sample, at
${eur(foresight(crisis.year).eur_per_mw_day)} EUR/MW per day with perfect foresight,
versus ${eur(foresight(last.year).eur_per_mw_day)} EUR/MW per day in ${last.year}
(through 12 September).

## 4. Beyond the day-ahead hour

Quarter-hour products, traded since October 2025, raise the day-ahead arbitrage
ceiling by ${share(quarterUplift(1))} for a 1-hour battery and
${share(quarterUplift(4))} for a 4-hour one, against the 18% by which they widen
the daily price range on the same days. Balancing capacity has paid more
than arbitrage. Since November 2020, aFRR up and down averaged EUR
${eur(stack("all", "afrr").eur_per_mw_day)}/MW a day and FCR
${eur(stack("all", "fcr").eur_per_mw_day)}, against
${eur(stack("all", "day_ahead").eur_per_mw_day)} for day-ahead arbitrage with the
forecast. For a 4-hour battery, simulated arbitrage earned
${share(closing("2021"))} of the aFRR capacity value in 2021 and
${share(closing(stackLast))} in ${stackLast} (through 12 September).

The ${last.year} observation puts Germany’s total installed battery power at
${num(fleetGw)} GW across all sizes. Participation in either reserve market
requires prequalification.

[Storage value](./battery)

## Risks to this view

- **Gas prices.** A cheaper marginal unit would lower the evening peak without
  lifting the midday trough.
- **Grid-scale storage.** Two- to four-hour batteries compete for this
  spread. Competition depends on how much capacity is available to dispatch
  during the same hours.
- **Market design.** Fifteen-minute products, and any change to support payments
  in negative-price hours, change both the trade and its measurement.
- **Evidence.** The results are retrospective, on history inspected during
  development. A prospective pilot has issued forecasts before the gate for
  ${ridgeArm ? ridgeArm.issued : 0} of ${ridgeArm ? ridgeArm.days : 0} delivery
  days attempted (as of ${ledgerDate}). It will show whether the process runs
  reliably, not whether the value holds across seasons.

## Scope

- **Markets:** the DE-LU day-ahead auction, with hourly prices except in the
  quarter-hour study, and German FCR and aFRR capacity auctions. Continuous
  intraday trading is not modelled, for want of a free public price source; it
  is the natural next step.
- **Battery:** 1 MW with 1, 2 or 4 MWh, 90% round-trip efficiency, one
  charge–discharge cycle a day, empty at the start and end of each day. Margins
  are simulated under these assumptions: before operating, degradation and
  capital costs, and not a revenue estimate for a real asset.
- **Partial year:** ${last.year} runs to mid-September, so its figures are not
  full-year values. In complete years since 2019, the January–September daily
  range differed from the full-year figure by −4% to +11% (−36% in 2021, when the
  gas spike came in the fourth quarter).
- **Sources:** Energy-Charts (Fraunhofer ISE, CC BY 4.0), which republishes
  ENTSO-E and SMARD data; Bundesnetzagentur | SMARD.de (CC BY 4.0) for the
  monthly generation mix and as the pilot's second source; and regelleistung.net, the German TSOs' balancing
  platform. [Definitions and assumptions](./methodology).

## Author

Pedro Cabral, power market analyst covering Brazil, Chile and Argentina, with
independent research on the Dutch, German and Danish markets. Hands-on experience in PPA
negotiation and energy procurement for data centres.

[All projects](https://pedrocabral.io/) · [Research repository](https://github.com/Pedrods20/german-power-research) · [GitHub profile](https://github.com/Pedrods20)

---

## Market context

```js
const currency = await FileAttachment("data/data_as_of.json").json();
const dailyPrices = [...await FileAttachment("data/daily_prices.parquet").parquet()];
const mix = [...await FileAttachment("data/generation_mix.parquet").parquet()];
const priceRows = dailyPrices.filter((d) => String(d.zone) === "DE-LU");
const mixRows = mix.filter((d) => String(d.zone) === "DE-LU" && d.fuel !== "imports");
const priceEnd = priceRows.map((d) => String(d.date)).sort().at(-1);
const mixEnd = mixRows.map((d) => String(d.month)).sort().at(-1);
const solarEnd = currency.data_as_of ? currency.data_as_of.slice(0, 10) : "the latest export";
const fuelColor = {coal: "#5A4632", gas: "#56B4E9", nuclear: "#CC79A7", hydro: "#0072B2", hydro_pumped_storage: "#7FB3D5", wind: "#009E73", solar: "#F0E442", biomass: "#8B6F47", other: "#BBBBBB"};
const fuelOrder = Object.keys(fuelColor);
```

Prices through **${priceEnd}**; solar capture through **${solarEnd}**; generation mix through **${mixEnd}**, the last complete month. The forecast and battery tests end on ${run.test_end}.

```js
Plot.plot({
  title: "DE-LU daily average day-ahead price",
  subtitle: "All hours. The 2021–22 gas shock is a price-level event; the shape change above is not.",
  width, height: 280, marginLeft: 55,
  x: {type: "utc", label: null}, y: {label: "EUR/MWh", grid: true},
  marks: [Plot.lineY(priceRows, {x: (d) => new Date(d.date), y: "all_hours", stroke: "#0072B2", tip: true}), Plot.ruleY([0])],
})
```

```js
Plot.plot({
  title: "German monthly generation mix",
  subtitle: "Share of generated energy; imports are excluded and pumped storage is net of pumping.",
  width, height: 320, marginLeft: 55,
  x: {type: "band", label: null, ticks: [...new Set(mixRows.map((d) => d.month))].filter((m) => m.endsWith("-01")), tickFormat: (m) => m.slice(0, 4)}, y: {label: "% of generation", grid: true, domain: [0, 100]},
  color: {domain: fuelOrder, range: fuelOrder.map((f) => fuelColor[f]), legend: true},
  marks: [Plot.barY(mixRows, {x: "month", y: "share_pct", fill: "fuel", order: fuelOrder, tip: true}), Plot.ruleY([0])],
})
```

<div class="note">Generation mix: Bundesnetzagentur | SMARD.de, CC BY 4.0. "Other" adds the regulator's "other conventional" and "other renewables".</div>

<div class="note">Historical data is refreshed monthly. Missing observations remain missing; the charts never turn a provider gap into zero.</div>

<style>
.note {
  border-left: 3px solid var(--theme-foreground-focus);
  padding: .5rem 0 .5rem 1rem;
  color: var(--theme-foreground-muted);
}
</style>
