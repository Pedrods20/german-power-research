# German Power Market Research

Day-ahead price shape, forecasting and battery arbitrage in Germany–Luxembourg (DE-LU), 2019–2026.

**[Read the research note](https://pedrocabral.io/german-power-research/)** · [Forecast](https://pedrocabral.io/german-power-research/forecast) · [Storage](https://pedrocabral.io/german-power-research/battery) · [Methodology](https://pedrocabral.io/german-power-research/methodology) · [All projects](https://pedrocabral.io/)

![Mean DE-LU day-ahead price by hour, indexed to each year's average, 2019, 2025 and 2026: midday fell below the night and the evening became the peak](docs/price-shape.png)

## Bottom line

A rule that repeats prices from the most recent similar day captured **93% of the simulated perfect-foresight day-ahead margin** for a 1 MW / 4 MWh battery in Germany–Luxembourg from January to 12 September 2026. Across the full 2020–2026 test, an hourly Ridge forecast added **4.8% to simulated gross margin** over that rule. Gains were concentrated on days when the usual price pattern broke.

## Key findings

1. **A simple rule captures most of the value.** Repeating prices from the most recent similar day captured 81% of the simulated perfect-foresight margin in 2020 (from 3 January) and 93% in 2026 (through 12 September), for a 1 MW / 4 MWh battery limited to one cycle a day.
2. **Forecast accuracy and dispatch margin use separate benchmarks.** From 3 January 2020 to 12 September 2026, the hourly Ridge forecast reduced mean absolute error (MAE) by 24.3%, from €29.14/MWh to €22.07/MWh, versus the previous-day forecast (58,645 hours). Against the similar-day dispatch rule, the strongest simple rule by simulated margin, Ridge added 4.8% to gross margin, or €4,408/MW per year (2,404 common days, 1 MW / 4 MWh). The most atypical fifth of days accounted for 77% of that gain. Ridge underperformed the rule on the most typical 40% of days.
3. **Where it will earn is visible at the gate.** The fifth of days on which the forecast disagrees most with the simple rule carries 64% of its gain. Trading the forecast only on those days adds nothing, because the model already follows the shape when the two agree.
4. **Peak hours lost their premium as solar capture fell.** The on-peak minus off-peak spread moved from +€10.57/MWh in 2019 to −€1.11/MWh from 1 January to 2 December 2026 (336 complete days). The average daily high–low range widened from 79.9% to 124.2% of baseload over the same comparison. Solar’s capture rate fell from 92.8% in 2019 to 52.1% from 1 January to 1 December 2026.
5. **Balancing capacity payments exceeded simulated day-ahead margin.** On common days from November 2020 to September 2026, automatic frequency restoration reserve (aFRR) capacity averaged €649/MW per day and frequency containment reserve (FCR) averaged €407/MW per day, versus €294/MW per day for simulated day-ahead arbitrage. Germany’s installed battery power totalled 21.1 GW across all sizes in the 2026 observation. Participation in either reserve market requires prequalification.
6. **Quarter-hour products add 4–9%** to the arbitrage ceiling, most for 1-hour batteries.

Forecast-based dispatch underperformed its strongest naive comparator on 827 of 2,404 days. Battery figures are simulated day-ahead margins before operating, degradation and capital costs, not revenue estimates for a real asset.

## Method

- Data: Energy-Charts (Fraunhofer ISE), which republishes ENTSO-E and SMARD figures, the monthly generation mix from Bundesnetzagentur | SMARD.de, and German balancing auction results from regelleistung.net, versioned in the repository.
- Forecast: walk-forward from 2020, using lagged inputs intended to be available by the 12:00 day-ahead auction gate, scored against LightGBM and three naive benchmarks. Published figures come from a frozen, content-addressed release that CI checks on every build.
- Battery: dynamic-programming dispatch on the forecast, settled at realised prices; 1 MW at 1, 2 and 4 MWh, 90% round trip.
- Prospective pilot: since 23 September 2026 a scheduled job issues the forecast and the three naive comparators before each gate and archives the inputs each one used. It reads Energy-Charts first and SMARD second, and can estimate one missing control area's solar from the other three, as described in the [methodology](https://pedrocabral.io/german-power-research/methodology).
- Stack: Python (Polars, NumPy, LightGBM), Observable Framework, GitHub Actions.

## Scope

The retrospective evaluation uses data inspected during development and subject to provider revisions. The prospective pilot records what was available before each auction. The study is zonal and covers the day-ahead auction and FCR and aFRR capacity. Continuous intraday, activation energy and imbalance settlement are out of scope for want of free public data. Prices run to 2 December 2026 and generation, including the solar capture rate, to 1 December 2026. The forecast and battery evaluation runs from 3 January 2020 to 12 September 2026. Each 2026 figure states its end date.

## Author

Pedro Cabral, power market analyst covering Brazil, Chile and Argentina, with independent research on the Dutch, German and Danish markets. Hands-on experience in PPA negotiation and energy procurement for data centres. [GitHub](https://github.com/Pedrods20)

<details>
<summary>Reproduce</summary>

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\Activate.ps1
pip install -e ".[dev]"
gpa validate
gpa balancing                    # FCR and aFRR results; slow on the first run
gpa quarter-hour-study
gpa export
npm ci
npm run build
```

The repository holds the versioned data and the frozen forecast release; `gpa export --check` confirms the site tables match them. Definitions and assumptions are in the [methodology](https://pedrocabral.io/german-power-research/methodology).

</details>

Code: [MIT](LICENSE). Data remains subject to provider terms.
