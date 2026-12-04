# TECHNICAL.md — Methods and Reproduction Reference

This document specifies, at reproduction-grade detail, every script in `analysis/`, the exact
schema of every input and output file, and the provenance of every chart in `index.html`. It is
written for someone who wants to run the same analysis on their own home. It deliberately does
not repeat the narrative context in `README.md` (what the project is), `DATA-SOURCES-CHEATSHEET.md`
(where to download each input), or `CLAUDE.md` (operating rules and lessons learned). Read those
first; this file is the methods section.

Subject system, stated once: a single-family home in the SDG&E Coastal climate zone with a
10.05 kW DC rooftop array (30 microinverters, ~9.45 kW AC), two EVs (all-electric transportation), NEM 2.0, and Clean Energy
Alliance (CEA) generation on the EV-TOU-5 rate. Analysis window: the 365 days 2025-07-24 through
2026-07-23. All raw inputs containing personal identifiers live in `private/` (gitignored); only
de-identified aggregates are committed under `data/`.

<a id="nbc-meter-interval-clarification"></a>
**NBC basis, checked October 22, 2026.** The canonical NEM-ST model charges
non-bypassable charges on `sum(max(Consumption - Generation, 0))` across physical
15-minute rows. Monthly energy export credits cannot erase NBC.
[NEM-ST SC 1(f), sheet 6](https://tariffsprd.sdge.com/view/tariff/?bookId=ELEC&tarfKey=871&utilId=SDGE)
specifies metered-interval net consumption.

`analysis/nbc_bill_reconciliation.py` owns `data/nbc_bill_reconciliation.json`.
Across 16 fully covered periods (456 days, 43,776 rows), printed NBC usage totals
29,255 kWh and modeled positive net totals 29,254.005 kWh. The summed residual is
−0.995 kWh; mean absolute residual is 0.5196875 kWh; maximum absolute residual is 1.56 kWh.
Raw Consumption totals 29,425.370 kWh. Utility interval mapping, precision, grouped
rounding, rate segmentation, and midnight cutoffs remain unresolved. This check supports
the numerical basis without proving exact utility replication. The compatibility bill key
`gross_kwh` means printed NBC usage, not the raw Consumption channel.

NBT studies retain their separate gross-import pricing assumption. Historical discussion
of a monthly-net-to-gross NBC correction describes that earlier method, not the current engine.
The annual model remains July 24, 2025–July 23, 2026 at frozen June 2026 rates.
The broader 30-statement electric corpus covers service from May 25, 2024 through
November 25, 2026; it does not change the fixed annual bill audit.

---

## 1. Pipeline overview

The pipeline has three stages: raw exports from utility/monitoring portals (private), Python
scripts that reduce them to de-identified aggregates and simulation results (`analysis/` →
`data/`), and a single self-contained HTML report whose charts read an inlined JavaScript object
`D = {...}` (`index.html`).

```
private/1-raw-data/  (gitignored, never committed)
│
├── Electric_15_Minute_<range>.csv   SDG&E Green Button, 15-min imports/exports
├── enphase_sam8760_2025.csv         Enphase SAM 8760 hourly whole-home load, cal. 2025
├── enphase_sam8760_2026.csv         Enphase SAM 8760 hourly whole-home load, cal. 2026
├── gas_daily_jul25-jul26.csv        SDG&E gas Green Button, daily therms
├── electric-bills/*.pdf             12 detailed electric bill PDFs
├── gas-bills/*.pdf                  12 detailed gas bill PDFs
└── bill_summary.json                parsed bill lines (pdfplumber output)
        │
        │  analysis/ scripts (pandas/numpy; rate tables hard-coded from tariff PDFs)
        ▼
┌────────────────────────────┬──────────────────────────────────────────────┐
│ analyze_norelief.py        │ plan_results.csv, hourly_profile.csv,        │
│ (analyze.py = relief       │ monthly.csv, stats.json (gitignored);        │
│  variant, *_relief files)  │ report_data.json: see report_data.py         │
│ battery_backup_sims.py     │ battery_sim.json, backup_endurance.json      │
│ deep_analyses.py           │ deep_results.json                           │
│ billing_model_nem.py       │ (stdout: bill-validated annual baseline)     │
│ lifetime_payback.py        │ (stdout: cumulative-value table, crossovers) │
│ behavior_rebuild.py        │ behavior_rebuild.json                        │
│ battery_dispatch_policies.py│ battery_dispatch_policies.json              │
│ battery_plan_matrix.py     │ battery_plan_matrix.json (§4 matrix)         │
│ soiling_analysis.py        │ soiling_results.json                         │
│ carbon_timing.py RETIRED   │ carbon_results.json (now SOURCE data)        │
│ carbon_fullyear.py         │ carbon_fullyear_results.json,                │
│                            │ caiso_hourly_intensity.csv                   │
│ extended_findings.py       │ extended_results.json                        │
│ package_results.py         │ package_results.json (recomposition)         │
│ in-session steps (§3.7/§3.11)│ extra_results.json,                        │
│                            │ cleaning_study_daily.csv,                    │
│                            │ weather_results.json,                        │
│                            │ threeway_production_validation.csv,          │
│                            │ electric/gas_bill_summary.csv, pvoutput_*,   │
│                            │ enphase_daily_production.csv,                │
│                            │ gas_monthly_therms.csv, weather_daily_*.csv  │
└────────────────────────────┴──────────────────────────────────────────────┘
        │
        │  artifact values projected into the inlined `const D = {...}` block
        ▼
index.html  →  Chart.js canvases: grid flows, storage, monthly energy, TOU, carbon,
               delivery-price gaps, and matched balcony purchase comparisons (§5)
               (plus HTML tables/cards populated from the same data/ artifacts)
```

Two things to understand about the flow:

1. **The report does not fetch `data/` at runtime.** `index.html` is fully self-contained: the
   chart arrays enter the `D` object, and every table/card number is static HTML. The
   `data/` folder is the audit trail. `generate_report.py` fills chart placeholders from
   committed artifacts, including the matched balcony projection (§3.32). After a rerun,
   check both the chart data and prose figures against their sources (`CLAUDE.md` §3).
2. **Two generations of billing model coexist.** `analyze*.py` price the two meter channels
   of every 15-minute interval separately at published table rates: imports at the full
   rate, exports at the rate minus NBC (§3.1). `billing_model_nem.py` implements NEM 2.0
   monthly per-TOU-period netting with NBC on positive physical interval net at bill-derived
   rates, and was compared against the 12 actual bills. On EV-TOU-5 with CEA generation the
   two totals are $4,881.73 (`data/plan_results.csv`) and $4,901.38
   (`data/behavior_rebuild.json`, `baseline.model_bill`): a 0.4% difference. The two scripts
   differ in netting method, NBC basis, rate basis and holiday convention at once; no
   committed script separates those four contributions (§6.3). Plan *rankings* come from the
   table-rate plan scripts; battery and behavior *deltas* come from the canonical `rates.py`
   engine (§3.8, §3.13);
   absolute dollar levels in the report are anchored to actual bills, and forward projections
   are stated on the single §3.6 basis at constant 6/1/2026 rates.

---

## 2. Input data formats

### 2.1 SDG&E Green Button electric interval CSV (`Electric_15_Minute_<range>.csv`)

The file begins with **13 metadata rows** (two comma-separated fields each: Name, Address,
Account Number, Disclaimer, Title, Resource, Meter Number, Interval UOM, Reading Start, Reading
End, Total Duration, Total Usage, UOM). These rows contain the personal identifiers that make
the file private. Every script skips them with `pd.read_csv(..., skiprows=13)`.

Row 14 is the header; each subsequent row is one 15-minute interval, all fields quoted:

| Column | Format | Meaning |
|---|---|---|
| `Meter Number` | string | meter ID (unused by the scripts) |
| `Date` | `M/D/YYYY` | interval date, local time |
| `Start Time` | `h:mm AM/PM` | interval start, local time |
| `Duration` | `15` | minutes |
| `Consumption` | kWh, 4 decimals | **grid imports** during the interval |
| `Generation` | kWh, 4 decimals | **grid exports** (solar surplus) during the interval |
| `Net` | kWh | `Consumption − Generation` |

Critical semantics: `Consumption` is *grid import*, not household load, and `Generation` is
*grid export*, not solar production. Self-consumed solar is invisible to this file, which is why
the Enphase consumption data (§2.2) is required for load/production analysis. The export used
here covers 2025-06-27 through 2026-07-26 (`data/gross_import_decomposition.json`,
`meta.data_sources`); the model scripts window it to the 365 days
2025-07-24 through 2026-07-23. One export is in use; no analysis reads a second one. Timestamps are parsed with
`pd.to_datetime(Date + " " + Start Time, format="%m/%d/%Y %I:%M %p")`.

### 2.2 Enphase SAM 8760 hourly consumption (`enphase_sam8760_<year>.csv`)

One file per calendar year. A single column with header `kWh` and exactly 8,760 hourly values
(8,761 lines including the header), representing whole-home consumption from Jan 1 00:00 to
Dec 31 23:00 **local time**; hours in the future of the current year are zero. No identifiers.
`battery_backup_sims.py` and `deep_analyses.py` assign the values to
`pd.date_range("<year>-01-01", periods=8760, freq="h")` and stitch the two years into the
rolling 365-day window. The saved exports do not establish their quantity definition, physical sensing point, or installed CT configuration.

### 2.3 Enphase daily production (`data/enphase_daily_production.csv`)

Committed (de-identified). Columns: `Date/Time` (`MM/DD/YYYY`), `Energy Delivered (kWh)`, the
revenue-grade production-CT daily totals, one row per day of the analysis window (366 data rows).

### 2.4 PVOutput records (committed under `data/`)

- `pvoutput_daily.csv`: `date` (ISO), `generated_kwh`, the daily gross generation from the
  microinverter fleet as published to PVOutput, same window.
- `pvoutput_5min_sample.csv`: one sample day (288 five-minute rows) with columns
  `DATE, TIME, ENERGY_OUT, POWER_OUT, ENERGY_IN, POWER_IN, TEMPERATURE, VOLTAGE` (PVOutput
  donation-API intraday format; `POWER_OUT` in watts is the field used for the clipping check).
- `pvoutput_yearly_2020-2025.csv`: `year, kwh_generated, kwh_exported, avg_eff_kwh_per_kw_day,
  days`; per-year statistics used for the degradation trend (e.g. 2021 efficiency 4.749,
  2025 4.501 kWh/kW/day).

### 2.5 Gas Green Button daily CSV (`gas_daily_jul25-jul26.csv`)

Same envelope as §2.1: 13 metadata rows (with `Interval UOM = Day`, `UOM = Therms`), then header
`Meter Number, Date, Start Time, Duration, Consumption` with `Duration = "Day"` and
`Consumption` in therms per day (read at ~6:59 AM). Aggregated in-session to
`data/gas_monthly_therms.csv` (`month` as `YYYY-MM`, `therms`); the window total is 342.6 therms.

### 2.6 Open-Meteo daily temperature

Daily mean temperatures were pulled from the Open-Meteo archive API (JSON response with parallel
daily arrays of dates and temperatures) for the home's approximate coordinates, and persisted as
`data/weather_daily_tmean.csv`: an unnamed date index column plus one unnamed value column
(header `0`) holding the daily mean temperature in °F (e.g. 2025-07-24 → 67.6). The cooling
regression (§3.7) uses degree-day bases of 65 °F (CDD) and 60 °F (HDD).

### 2.7 Detailed bill PDFs

Twelve electric and twelve gas monthly "detailed bill" PDFs from the utility portal, parsed with
**pdfplumber** in-session. The extracted electric fields are archived privately as
`private/1-raw-data/bill_summary.json` (a list of 12 objects with keys `period` (e.g.
`"10/28/25 - 11/25/25"`), `days`, `net_kwh`, `gross_kwh`, `sdge_delivery`, `cca_generation`,
`current_charges`) and committed de-identified as `data/electric_bill_summary.csv` (same columns).
Gas bills reduce to `data/gas_bill_summary.csv`: `file_month, therms, total_gas_service,
baseline_rate, nonbaseline_rate` (e.g. Jan 2026: 72 therms, $203.25, baseline $2.00635/therm,
non-baseline $2.37659/therm).

---

## 3. Script-by-script reference

All scripts are Python 3 requiring only `pandas` and `numpy` (`billing_model_nem.py` needs only
those two; nothing else imports anything beyond the standard library). None takes command-line
arguments; input paths are constants at the top of each file (`analyze*.py` read
`CSV = "usage.csv"` from the working directory like the rest). The scripts expect files in
the working directory under fixed names:

- `usage.csv` → your Green Button 15-minute export (§2.1)
- `samA.csv` → SAM 8760 for the **current** calendar year (here 2026)
- `samB.csv` → SAM 8760 for the **prior** calendar year (here 2025)

Also edit the window anchor `end = dt.datetime(2026,7,24)` (the exclusive end of the 365-day
window) in every script to the day after your last full data day.

### 3.0 Shared preprocessing and constants (identical logic in the six original scripts; §3.8–3.10 reuse the same loading, window, and TOU rules)

**Loading.** `read_csv(skiprows=13)`; strip column whitespace; build `dt` from `Date` +
`Start Time`; coerce `Consumption`/`Generation` (and `Net` in `analyze*.py`) to numeric; filter
to `end − 365 days ≤ dt < end`.

**Season.** `summer ("S")` = months **June–October** (`month in {6,7,8,9,10}`); all other months
are winter (`"W"`).

**TOU period assignment** (3-period plans; windows effective May 2026, identical for SDG&E and
CEA), computed per 15-minute interval from fractional hour `h`:

- **on-peak**: 16:00–21:00 (4–9 pm), every day of the year;
- **super-off-peak (sop)**: weekdays `h < 6` or `10 ≤ h < 14`; weekends `h < 14`;
- **off-peak**: everything else (weekdays 6–10, 14–16, 21–24; weekends 14–16, 21–24).

For the 2-period plan TOU-DR2, `analyze*.py` use simply on = 16–21, off = otherwise.

**Holidays.** Eight tariff holidays take weekend TOU windows (New Year's, Presidents' Day =
3rd Mon Feb, Memorial Day = last Mon May, July 4, Labor Day = 1st Mon Sep, Veterans Day,
Thanksgiving = 4th Thu Nov, Christmas), each confirmed individually against the bills by
`analysis/tou_audit.py`. The rule lives in `rates.holidays()`/`rates.off_peak_day()` and every
pipeline script gets it through `rates.period_at`, so the historical per-script inconsistency
(§6.5) is closed. Weekend-falling holidays carry the documented observed-day rule (SDG&E
holiday-TOU page, read 2026-07-29): a Sunday holiday is also observed the following Monday, a
Saturday holiday does not shift. That rule is documentation-sourced, not yet bill-confirmed:
no weekend holiday sits in the audited corpus, and its first effective date (2027-07-05) is
outside every current analysis window, so it changes no committed artifact. Adjudication is
executable: `tou_audit.weekend_shift_evidence()` scores the no-shift / observed-Friday /
observed-Monday variants against each statement's printed buckets whenever a weekend holiday
enters an audited period, with an identifiability bound of 0.5 kWh per moved bucket
(sub-rounding separations report `indeterminate`, untested dates are listed, and a decisive
contradiction of the documented rule fails the audit verdict). `tou_audit`'s own `as_billed`
baseline keeps actual dates only, since it reproduces what the statements demonstrate.

**Rate constants** (all $/kWh unless noted; sources and effective dates in
`research/rates-reference.md`):

| Constant | Value | Meaning |
|---|---|---|
| `WFNBC_DWR` | 0.00591 | Wildfire Fund NBC + DWR bond charge |
| `PCIA` | 0.02828 | Power Charge Indifference Adjustment, 2023-vintage CCA customer |
| `NBC` | 0.01515 + 0.00000 − 0.00007 + 0.00591 ≈ 0.02099 | non-bypassable charges (PPP + ND + CTC + WF-NBC/DWR); not credited on exports |
| `BSC` | 0.79343 $/day | Base Services Charge, all residential plans |
| `CEA_RELIEF` | −0.03871 | CEA Clean Impact rate-relief credit (the bill audit later proved it does not apply to this account; see §3.2/§6.2) |
| `BASELINE_CREDIT` | −0.10663 | credit on net consumption up to 130% of baseline (TOU-DR1/DR2/DR-P only) |
| `BASELINE` | S 9.0 / W 9.2 kWh/day | Schedule DR basic baseline allowance for the SDG&E Coastal zone, the zone printed on the detailed bill (`research/rates-reference.md`, "Baseline (Schedule DR, kWh/day)"; the Inland row is 10.4/9.6). It enters only the three baseline-credit plans (TOU-DR1/DR2/DR-P); the lowest-cost plan (EV-TOU-5) has no baseline credit. Substitute your own zone's allowance from Schedule DR. |

**SDG&E delivery (UDC) totals, effective 6/1/2026** (from `analyze*.py`; S = summer, W = winter;
same value on/off where the plan doesn't differentiate delivery):

| Plan | S on | S off | S sop | W on | W off | W sop |
|---|---|---|---|---|---|---|
| EV-TOU-5 | 0.31711 | 0.31711 | 0.04114 | 0.31711 | 0.31711 | 0.04114 |
| EV-TOU-2 | 0.30372 | 0.30372 | 0.16275 | 0.30372 | 0.30372 | 0.16275 |
| TOU-DR1 | 0.32948 | 0.32948 | 0.32948 | 0.32948 | 0.32948 | 0.32948 |
| TOU-DR2 | 0.33396 | 0.32750 | — | 0.32948 | 0.32948 | — |
| TOU-DR-P | 0.32948 | 0.32948 | 0.32948 | 0.32948 | 0.32948 | 0.32948 |
| TOU-ELEC | 0.25317 | 0.25317 | 0.25317 | 0.25317 | 0.25317 | 0.25317 |

**CEA generation, effective 6/1/2026** (Clean Impact schedule):

| Plan | S on | S off | S sop | W on | W off | W sop |
|---|---|---|---|---|---|---|
| EV-TOU-5 / EV-TOU-2 / TOU-ELEC | 0.51684 | 0.15975 | 0.04961 | 0.24430 | 0.15782 | 0.05187 |
| TOU-DR1 | 0.55397 | 0.22298 | 0.04914 | 0.19791 | 0.08433 | 0.05138 |
| TOU-DR2 | 0.53685 | 0.14663 | — | 0.19180 | 0.06703 | — |
| TOU-DR-P | 0.38778 | 0.15609 | 0.04914 | 0.13854 | 0.05903 | 0.05138 |

**SDG&E bundled generation (EECC), effective 6/1/2026** (used only for the "what if you left the
CCA" comparison):

| Plan | S on | S off | S sop | W on | W off | W sop |
|---|---|---|---|---|---|---|
| EV-TOU-5 / EV-TOU-2 | 0.47019 | 0.17311 | 0.08147 | 0.19990 | 0.14337 | 0.07410 |
| TOU-DR1 | 0.34920 | 0.12853 | 0.04121 | 0.27475 | 0.19304 | 0.10228 |
| TOU-DR2 | 0.34920 | 0.08432 | — | 0.27475 | 0.13777 | — |
| TOU-DR-P | 0.19848 | 0.15523 | 0.08247 | 0.25057 | 0.17606 | 0.09329 |
| TOU-ELEC | 0.45690 | 0.12945 | 0.08637 | 0.24311 | 0.11774 | 0.07856 |

The all-in retail rate per interval is `UDC + WFNBC_DWR + PCIA + CEA_gen` for a CCA customer, or
`UDC + WFNBC_DWR + EECC` bundled. Export credit per kWh is `max(rate − NBC, 0)` (NEM 2.0:
retail minus non-bypassable charges).

### 3.1 `analysis/analyze.py` — plan billing model (separate-channel table-rate pricing, with relief credit)

**Purpose.** Price the 365-day usage record under all six eligible TOU plans, for both CEA and
bundled-SDG&E generation, and emit the aggregate usage profiles.

**Inputs.** The Green Button CSV only (path constant `CSV`).

**Algorithm.**
1. Load and window as in §3.0; assign `p3` (3-period TOU with holiday handling) and `p2`
   (2-period, for TOU-DR2).
2. For each of the six plans × {CEA, SDGE}: build the per-interval rate vector; charges =
   Σ(`Consumption` × rate); credits = Σ(`Generation` × max(rate − NBC, 0)); energy = charges −
   credits. The CEA runs in this script add `CEA_RELIEF` to the generation rate.
3. Baseline credit (TOU-DR1/DR2/DR-P only): group by calendar month; if monthly `Net` sum > 0,
   credit `min(net, 1.3 × BASELINE[season] × days) × BASELINE_CREDIT`. `BASELINE` is the
   Coastal row (summer 9.0, winter 9.2 kWh/day). `days` counts the days of that calendar
   month inside the window. A month takes the summer allowance when more than half of its
   intervals fall in June to October. On this dataset the credit is −$461.24/yr on each of
   the three plans (`data/plan_results.csv`, `baseline_credit`).
4. Fixed charge = `BSC × 365`. Total = energy + baseline credit + fixed.

**The netting method, stated exactly.** This is not the `rates.py` engine (§3.12b).

- The script prices the two meter channels of every 15-minute row separately. Each
  `Consumption` (import) kWh pays the full rate. Each `Generation` (export) kWh earns the
  full rate minus NBC. Nothing is netted before pricing, and no month or TOU period is
  floored at zero.
- The rate is constant inside one (calendar month, TOU period) cell. With cell imports I,
  cell exports E, cell rate r and NBC n, the cell costs I·r − E·(r − n). Read as netting,
  this is the net kWh of the cell priced at the rate that excludes NBC, plus NBC on every
  kWh of the import channel: (I − E)·(r − n) + I·n. A net-export cell earns r − n per net
  kWh. The cells are calendar months, not billing periods.
- The NBC basis is the gross import channel. `rates.py` charges NBC on the positive
  physical interval net, `max(Consumption − Generation, 0)`. The two bases differ by NBC
  times the sum of `min(Consumption, Generation)`. No committed script or artifact
  publishes that difference for this dataset.
- On the CEA rows PCIA sits inside the rate, so an export offsets it. `rates.py` does not
  credit PCIA on a net-export cell (§3.6). The SDG&E-bundled rows use SDG&E's bundled
  generation rate (`EECC`) and carry no PCIA term.
- The rates are the published 6/1/2026 tables, one vintage for the whole year. This is the
  labeled table-rate exception of `CLAUDE.md` §9 for the cross-plan ranking. Use the totals
  to rank plans, not as bill levels.

`analysis/test_analyze_plans.py` holds both scripts to this method. It runs each script on a
synthetic 365-day `usage.csv` with 12 non-zero intervals and compares four plan totals with
paper arithmetic on the published rate tables. It has nine cases. One interval carries
import and export together, so a script that netted the interval first fails. Two months
reach the Coastal 130% cap, and the Inland allowance gives a different credit there, so a
script that used the Inland allowance fails. Two more fixtures hold the NBC identity. One
imported kWh with no export must cost the rate once, not the rate plus a second NBC. One
cell with 100 kWh imported and 40 kWh exported must cost (I − E)·(r − n) + I·n, which
equals (I − E)·r + E·n, and must not cost (I − E)·r + I·n. One case reads both `bill()`
docstrings for the two correct forms and the bundled-row PCIA statement. One case compares
the declared `BASELINE` with the Coastal row of `research/rates-reference.md`.
5. Usage statistics: annual import/export/net totals; import/export kWh by (season, period);
   the all-in EV-TOU-5+CEA rate applied per interval to get on-peak import cost; night
   (<6 am) import kWh; mean import/export/net per 15-minute interval grouped by hour of day;
   calendar-month sums.

**Outputs.** `plan_results.csv` (columns `plan, provider, energy, baseline_credit, fixed,
total`), `hourly_profile.csv` (`dt` = hour 0–23; `imp, exp, net` = mean kWh per 15-minute
interval at that hour; multiply by 4 for average kW), `monthly.csv` (`dt` = `YYYY-MM`;
`imp, exp, net` kWh; 13 rows because the window makes the first and last calendar months
partial), and `stats.json` (gitignored run product; `data/report_data.json` is produced by `analysis/report_data.py`, §3.7).

**Run:** from the private/verify sandbox (usage.csv present), `python3 analyze_norelief.py`, the live variant that reproduces the committed artifacts. `analyze.py` is the superseded relief-credit variant; it writes gitignored `*_relief` outputs for comparison only.

### 3.2 `analysis/analyze_norelief.py` — the published variant (no relief credit)

Byte-for-byte the same model as `analyze.py` with one change: the CEA runs call
`bill(p, "CEA", relief=False)`, i.e. the −$0.03871/kWh relief credit is not applied. The
bill audit later confirmed this is the correct model for this account (the bills show CEA
product "Clean Impact Plus" with only a +$0.001/kWh adder and no relief line), so the
committed `data/plan_results.csv` is this script's output; e.g. EV-TOU-5/CEA energy
$4,592.12 + fixed $289.60 = total $4,881.73, matching the report's $4,882. Keep `analyze.py` if
your CCA product does earn a credit; otherwise run this one. The netting method, the NBC
basis and the Coastal baseline allowance are those of §3.1.

**Comparison with the SDG&E plan tool.** `research/sdge-plan-comparison-capture.md` holds
the tool's estimate for four plans this script also prices. The tool uses bundled SDG&E
rates, so the comparison uses the `SDGE` rows of `data/plan_results.csv`. The order of the
four plans is the same. The model is above the tool on each plan: EV-TOU-5 $4,575.58 vs
$4,519.65 (+1.24%), EV-TOU-2 $5,536.82 vs $5,464.92 (+1.32%), TOU-DR1 $6,465.87 vs
$6,373.78 (+1.44%), TOU-DR2 $6,720.42 vs $6,621.44 (+1.49%). The tool prices the last 12
months of billed usage; this script prices the 365-day interval window. The two inputs are
not the same year, and the cause of the 1.2% to 1.5% difference is not determined.

### 3.3 `analysis/battery_backup_sims.py` — arbitrage value + outage endurance

**Inputs.** `usage.csv`, `samA.csv` (2026), `samB.csv` (2025).

**Rates.** EV-TOU-5 only: `UDC + WFNBC + PCIA + CEA` per interval, no relief credit; NBC as in
§3.0.

**Part 1 — arbitrage `sim(cap, pwr, name, eff=0.90, charge_pwr=None)`.** `pwr` is the
discharge cap; `charge_pwr` (issue #40, default `None` reuses `pwr`) is the charge cap.
The two Tesla configs pass different charge rates, both from the same datasheet (see
research/battery-research-notes.md): the bare 1× PW3 passes `charge_pwr=5.0`, PW3 + 1
Expansion passes `charge_pwr=8.0`. An earlier version applied the bare-unit 5 kW figure
to both configs, against the datasheet's own with-expansion rating; the correction is
empirically inert here, since 8 kW never binds tighter than the symmetric 11.5 kW
baseline for this household's data at 27 kWh, so the corrected `net_annual_savings`
reproduces the pre-issue-40 figure exactly. The 11.5 kW discharge rating is the same
for both configs; only charge differs. The
Enphase configs have no cited charge rating in this project and keep the symmetric
default. Dispatch is described in §4. Simulated
configurations `(usable kWh, power kW)`: 1× Enphase IQ 5P (5, 3.84); 1× IQ 10C (10, 7.08);
1× Tesla Powerwall 3 (13.5, 11.5); 3× IQ 5P (15, 7.68); 2× IQ 10C (20, 7.08); PW3 + 1 Expansion
(27, 11.5). Output `battery_sim.json`: per config, `onpeak_offset_value`,
`forgone_export_credits`, `grid_charge_cost`, `net_annual_savings` (= offset − forgone − grid),
`equiv_full_cycles` (Σ discharge ÷ capacity). Example: 1× PW3 → offset $2,262, forgone $382,
grid $201, net $1,680/yr, 229 cycles.

**Part 2 — backup endurance.** (a) Stitch the two SAM 8760 series onto hourly indexes for 2025
and 2026 and slice the window 2025-07-24 → 2026-07-23 23:00 → hourly whole-home load `load`.
(b) Resample the Green Button data to hourly sums of imports/exports. (c) Derive hourly solar
production as `prod = clip(load − imports + exports, 0)`, from the identity load = production +
imports − exports. (d) EV heuristic: hours with `load > 7` kWh are EV-charging hours; EV
component = `load − 1.5`; `nonev = load − ev`. (e) Two backup tiers: `t1` (essentials) =
`min(nonev, 0.7)`, a 0.7 kW cap; `t2` = whole house minus EV. (f) Endurance loop per §4.
Output `backup_endurance.json`: keys `"<config>|<tier>"` → `{median_h, p10_h}` over all
simulated outage starts (e.g. `"PW3|t1"` → median 336 h = the 14-day cap, 10th percentile 90 h;
`"PW3|t2"` → median 7 h). Configs here: IQ 5P, IQ 10C, PW3, PW3+Exp.

**Run:** `python3 battery_backup_sims.py` from a directory containing the three input files.
Both outputs are staged in full and then promoted as one set through `analysis/publish.py`'s
`promote_set()` (`write_artifacts()`, issue #228), so a failure during either serialization
leaves the previous pair in place and parseable; reader isolation across the two renames is
not claimed, as `publish.py` states.

### 3.4 `analysis/package_sims.py` — RETIRED, kept as historical record

> **This script is no longer in the repository** (deleted 2026-07-24, commit `15f14bb`). Its
> plan × battery matrix is superseded by `battery_plan_matrix.py` (§3.16) and its package
> figures by the integrated pipeline (§3.13). The section is kept because two things still
> trace to it: the legacy matrix quoted below as historical record, and the `$1,347/yr`
> Monte Carlo base still carried as a fixed constant in `deep_analyses.py` (§3.9) — the
> report labels that figure's provenance in §13. Its behavior method — trimming intervals to
> a 2.5 kW cap and re-billing the trimmed energy at an averaged super-off-peak rate — is the
> year-end lump-sum shortcut `CLAUDE.md` §1b now forbids; `behavior_rebuild.py` (§3.12)
> replaced it with physical energy movement. Do not reuse the method described here.

**Inputs.** `usage.csv` only. **Baseline scenario:** EV-TOU-5, CEA generation without relief
credit, current behavior.

**Behavior adjustment `behavior_adjust(cons)`.** Cap = 0.625 kWh per 15-minute interval
(= 2.5 kW). Two edits to the import series: (1) any on-peak interval above the cap is
trimmed to the cap; (2) any off-peak 6–9 am interval above the cap (charging spill-over past
6 am) is trimmed to the cap. All trimmed energy (`moved_kwh` = 2,507 kWh/yr on this dataset) is
assumed re-consumed overnight and billed at the plan's super-off-peak all-in rate, averaged
across seasons. See §6.4 for the caveat.

**Battery dispatch.** Same unconditional-charge price-aware logic as §4 (charge condition here is "any non-on-peak period
with exports", which is equivalent to the other scripts' sop/off condition since exports are
zero after 4 pm in practice). Configurations: PW3 (13.5, 11.5) and PW3+Expansion (27, 11.5).

**Annual cost `annual_cost(plan, cons, gen, battery, moved_kwh)`.** Interval net cost =
charges − export credits − battery on-peak offset + forgone export credit + grid-charge cost;
monthly series = interval net grouped by month + days × BSC; annual total = interval net sum +
moved-load cost + 365 × BSC + baseline credit (TOU-DR1 only, same rule as §3.1).

**Outputs (script stdout/JSON).**
- `plan_battery_matrix`: EV-TOU-5 / EV-TOU-2 / TOU-DR1 × {no_battery, with_PW3, battery_value}
  (e.g. EV-TOU-5: $4,861 → $3,192, battery worth $1,680/yr). **Superseded:** report §4 now
  publishes the regenerable matrix from `battery_plan_matrix.py` (§3.16, the price-aware
  dispatch billed under each top-3 plan's table rates); this legacy evening-only matrix is
  historical record only. The published battery economics remain the §3.13
  integrated-pipeline figures.
- `baseline`: annual cost $4,861, average/min/max modeled monthly bill.
- `moved_kwh`: 2507.
- `battery_marginal_after_behavior`: the battery's own savings measured *after* behavior fixes
  (PW3 $1,347/yr; PW3X $1,351/yr), the asset-alone figure required by `CLAUDE.md` §2.

**The committed `data/package_results.json` was regenerated** on the superseding basis
(session-based shifts from `behavior_rebuild.py` §3.8 + the price-aware dispatch from
`battery_dispatch_policies.py` §3.13, NBC on positive physical interval net, 6/1/2026 rates) after the
pre-publication artifact–prose gate (`CLAUDE.md` §9) caught the stale script output still
carrying a retired package-payback framing. `analysis/package_results.py` composes it and
computes no new bill: every dollar figure is read from `behavior_rebuild.json` and
`battery_dispatch_policies.json`, and the site limits are read from
`data/service_headroom.json`. Its schema:

- `basis` — provenance string (also records the modeled baseline's window, 2025-07-24
  through 2026-07-23, and the actual 365-day billed baseline $3,282 for service 2025-06-27
  through 2026-06-26, a different window, billed at each period's own rates);
- `quantity_label`, `settlement_modeled` (false) — every bill figure in the artifact is a
  modeled signed annual balance before settlement, every savings figure is a modeled
  change in that balance, and each payback divides a cost estimate by such a change. None
  is a payable bill or a payable-bill reduction; the settled amount is not determined;
- `model_baseline_current_rates`: **4901** (= §3.6 output);
- `packages.LOW`: `cost` 0, `savings_yr` 1222, `savings_range` [1010, 1701], `note`,
  `free_fix_scenario` "a", `projected_bill_current_rates_yr` **3679**;
- `packages.MID`: `cost` 14500, `savings_yr` **3600**, `battery_alone_yr` **2464**
  (price-aware; `battery_alone_post_ev_fix_yr` **2378**), `battery_alone_payback_yr` **5.9**,
  `battery_alone_payback_post_fix_yr` **6.1**, `battery_alone_payback_evening_only_yr` 8.4,
  `projected_bill_current_rates_yr` **1302**, `note` (single integrated shift-then-battery run);
- `packages.MID.payback_load_basis` — names the load each payback is computed on. The 5.9
  and the 8.4 are on `baseline_load_before_free_fix`; the 6.1 is on `load_after_free_fix`.
  Compare 8.4 with 5.9, never with 6.1.
- `packages.MID.dispatch_policy_comparison` — the published policy and the evening-only
  policy on one load basis (`baseline_load_before_free_fix`): $2,464/yr and 5.9 yr against
  $1,718/yr and 8.4 yr. `evening_only_payback_after_free_fix_yr` is null with status
  `not_determined`: `battery_dispatch_policies.json` publishes the evening-only policy on
  the baseline load only, so no committed artifact prices it on the load after the free fix.
- `packages.HIGH`: `cost` 20400, `savings_yr` 3818, `marginal_vs_mid_yr` **218** post-behavior (~27-yr marginal payback on the
  $5,900 expansion, which it does not earn back inside the warranty; what it buys is
  outage endurance), `projected_bill_current_rates_yr` 1083;
- `site_constraints` — the battery's interconnection verdict, copied from the
  `battery_inverter` block of `data/service_headroom.json` (see below);
- `superseded` — records that dividing hardware cost by combined behavior+battery savings is
  invalid; battery-alone payback is the right hardware metric.

**`site_constraints`: the paybacks are hardware-only figures, and the installed payback is
not determined.** The block carries `interconnection_verdict` ("FAILS as the panel
stands"), the three `panel_tests`, `panel_tests_failed` (the ampacity leg of the 120%
busbar rule and the sum-of-breakers rule), `panel_tests_not_determined` (the
breaker-position leg of the 120% rule), `backfeed_breaker_a` 60.0 and
`busbar_backfeed_shortfall_a` 45.0. It lists four `alternative_connections` (a supply-side
tap, the sum-of-breakers rule after a branch change, a listed power control system, a
main-breaker downgrade) with `alternative_connections_priced` false and
`connection_cost_usd` null. `installed_payback_determined` is false and
`installed_payback_status` is `not_determined`. The reason is in
`installed_payback_reason`: the $14,500 cost is an installed-price estimate from
`research/battery-research-notes.md`, not a quote for a connection this panel supports,
and no artifact prices any alternative connection.

The block keeps panel suitability and the connection quote apart. Both are needed
(`installed_payback_requires`), and `installed_payback_blockers` names each one that is
missing.

- `load_side_connection_status` is `fail` when either leg of the 120% busbar rule fails,
  `pass` only when both legs pass, and `not_determined` otherwise.
  `panel_supports_load_side_connection` is false, true or `not_determined` to match. Here
  the status is `fail`.
- `connection_quote_present` is false and `connection_quote_status` is `absent`.
  `connection_quote_source` gives the reason: neither the intake schema nor any committed
  artifact has a field for an installer quote.
- `installed_payback_determined` is true only with status `pass` and a quote present. A
  panel that passes both legs without a quote still gives `not_determined`. Because no
  quote field exists, the flag is false for every household.
- Here the blockers are `load_side_connection_failed` and `connection_quote_absent`.

**Fail-closed dependency on `data/service_headroom.json`.** `package_results.py` reads the
committed artifact that `service_headroom.py` writes. It stops with `SystemExit` when the
file is missing, when the `battery_inverter` block or one of its fields is missing, or when
a field has an unknown value. It does not publish a payback without the site verdict
beside it. Run `service_headroom.py` first when its inputs changed.
`analysis/test_package_results.py` covers the read, the both-legs rule, the quote
requirement, the fail-closed paths and the load-basis labels.

**Run (historical):** the generating script was removed; regenerate package figures with the integrated pipeline (`behavior_rebuild.py` + `battery_dispatch_policies.py`) instead (script output only; rebuild the
committed artifact from §3.6/§3.8 results as above).

### 3.5 `analysis/deep_analyses.py` — five targeted studies

**Inputs.** `usage.csv`, `samB.csv`, `samA.csv`, and from the intake `household.has_ev` and
`household.plan`. Rates: this household's plan + CEA (no relief). All results land in
`deep_results.json`.

1. **Plan-vs-TOU-DR-P battery wildcard.** TOU-DR-P priced with UDC 0.32948 flat and the CEA
   TOU-DR-P generation row (§3.0), plus a Reduce-Your-Use surcharge of **$1.16/kWh** on 15
   assumed event days (the 15 summer days with the highest on-peak imports), 4–9 pm. The other
   side is the plan the intake declares, read from `household.plan` and priced from `PLAN_RATES`,
   the script's own published SDG&E UDC + CEA table (6/1/2026, the same values `analyze.py`
   declares for the cross-plan ranking — a labelled exception to the one-rates-module rule, since
   `rates.py` carries this household's own bill-derived plan and nothing else). `PLAN_RATES`
   covers the three plans `battery_plan_matrix.py` ranks (EV-TOU-5, EV-TOU-2, TOU-ELEC) plus
   TOU-DR-P; a household on any other plan is refused by name rather than priced from a table
   that does not carry it, TOU-DR1 because its baseline credit is a structural term this block
   does not model and TOU-DR2 because it is a two-period tariff with no super-off-peak rate to
   read. On this household's EV-TOU-5 that gives three scenarios: TOU-DR-P with a PW3 that dodges
   every event ($6,757), EV-TOU-5 with the same PW3 ($3,202), TOU-DR-P with no battery and all
   events hit ($7,527). A household already on TOU-DR-P is priced the other way round — its plan
   against every other plan in the table, since nothing in the intake says which one it would
   otherwise be on — so section 9's heading always has a rival to name: the cheapest one, the
   same rival its adjoining standing is ranked against, off one shared minimum both readers
   call. Each key names its plan
   and its configuration
   (`<plan> + <battery>` or `<plan> no battery`, plus an optional parenthetical note that is
   not part of the configuration; the plan is one `plan_results.csv` prices and the battery is
   one token), and `report_tokens.py` enforces that shape when it reads the block. Section 0's
   card ranks the household's plan on the battery configuration alone, its own `+ PW3` total
   against the cheapest rival's `+ PW3` total, because that is the question section 9's
   heading asks ("can TOU-DR-P + a battery beat EV-TOU-5?"); the no-battery total is context
   and never decides the standing, so a plan's cheapest entry is never compared with another
   plan's cheapest entry in a different configuration (issue #202). The note is parsed only to
   keep it out of the configuration and is never compared across plans. A block in which any
   plan lacks the battery entry or names two batteries is refused by name rather than ranked,
   and a non-finite total drops the scenario from the card and refuses the section 9 heading,
   so the two readers never disagree about the rival.
2. **Phantom/baseload — superseded workpaper (issue #140). Not published anywhere in the
   report; do not cite it.** Take 3–5 am intervals with `Consumption ≤ 0.5` kWh (excludes EV
   charging); baseload kW = 25th percentile × 4 → 1.02 kW → 8,935 kWh/yr. Energy only: this
   block states no dollar figure (issue #172). The always-on load this block estimates is
   priced in §3.28, from that section's own separate measurement of it by a
   different extraction rule, not from the 1.02 kW figure above:
   `analysis/quiet_night_floor.py` → `data/quiet_night_floor.json`.

   The dollar field this block once carried, `annual_cost_at_blend`, was the annual kWh
   times a hardcoded flat `0.20` $/kWh on the annualization line, with `rates(UDC5, CEA5)`
   computed on the line above and then not used by that block, giving $1,787/yr. The
   hour-weighted all-in import rate across the analysis year is **$0.37527/kWh**
   (`rates.allin` over the year's own 35,040 fifteen-minute stamps, assigned by
   `rates.period_at` so the holiday rule applies, weighted by how many fall in each season ×
   period), so the same 8,935 kWh is about **$3,353** on a flat blend; the literal priced the
   energy 47% low. The field was deleted rather than repriced, for two reasons.
   `quiet_night_floor.py` already prices the always-on load two ways through `rates.py` and
   those two agree to 1.2% (§3.28), and those are the report's figures. What it prices is its
   own estimate of that load, not this block's: it applies an independently designed
   per-night rule (the 1–5 am median import power; a night is dropped whole once any interval
   in the window reaches `HIGH_DEMAND_GATE_KW` = 2 kW; 43 of 365 nights survive) and reads
   **1.03 kW**, against the **1.02 kW** this per-interval rule reads (3–5 am,
   `Consumption ≤ 0.5` kWh per interval, 25th percentile). They are two closely matching but
   separate measurements of one physical load, so a reprice here would put a third number on
   one load, the split §3.28 and issue #140 closed. And a flat all-import blend is the wrong
   shape for a solar house in any case: part of a constant floor displaces exports, worth
   `rates.credit` (no NBC), rather than avoiding imports at `rates.allin`, which is the split
   `quiet_night_floor.py` models and a single blended rate cannot.
3. **EV charging sessions.** Interval kW = `Consumption × 4`; intervals with kW > 6.5 are
   charger-on; contiguous runs form sessions. EV-only energy is taken per interval: each
   15-minute import less an `EV_SESSION_HOUSE_BASE_KW` house base × 0.25 h, summed over the
   session; sessions < 3 kWh discarded. Results: 573 sessions, 13,457 kWh of EV-only energy;
   `cost_total` $2,839/yr is that energy priced at each interval's actual rate,
   `cost_if_all_sop` $1,698 is the same energy if every session had charged in
   super-off-peak, and `wasted_vs_perfect` $1,142/yr is their difference: what the timing of
   the sessions cost, with the house base on neither side. `onpeak_kwh_in_sessions` (948
   kWh) and `offpeak_kwh_in_sessions` (1,709 kWh) are gross session imports by period,
   house base included; they say where the sessions sat, not how much EV-only energy fell
   there. Both operands price one quantity (issue #229): the house base comes off each
   interval before anything is priced, so the actual-timing side cannot carry the base at
   whatever period it fell under. The super-off-peak counterfactual prices each session's
   kWh at its own season's sop rate, read from the same `PLAN_RATES` row for
   `household.plan` the actual-timing cost uses (issue #278: both sides used to price every
   household's sessions off the hardcoded EV-TOU-5 row, whatever plan the intake declared),
   so one rate vintage sits on both sides of the subtraction. It
   replaced a hardcoded `0.1257` $/kWh, the second flat literal issue #172 found in this
   script.

   **The house base is derived from a measured quantity, not typed in as a literal (issue
   #267).** `EV_SESSION_HOUSE_BASE_KW` is read, via `_read_night_floor_kw`, from the
   committed `data/quiet_night_floor.json`'s `night_floor.median_kw` — currently **1.03
   kW**, §3.28's per-night quiet-floor measurement (the 1–5 am median import power, whole
   night dropped once any interval reaches the 2 kW exclusion gate, 43 of 365 nights kept,
   cross-priced two independent ways there and agreeing to 1.2%). This is chosen over this
   script's own 3–5 am per-interval rule (`base_kw` above, 1.02 kW) because §3.28's per-night
   design is the more carefully built of the two measurements, and it replaces the retired
   flat `0.4` kW literal that had no source at all. It remains an assumed stand-in, not a
   settled fact: a single whole-house meter cannot separate the house's own draw from the
   charger's while both run, so no interval inside a session can measure this quantity
   directly, and whether the house draws its quiet-night floor while the charger runs —
   more, less, or the same — is not determined by anything measured here. Reading the
   published quiet-night measurement is the closest defensible stand-in available, not a
   claim that the question is settled. The base enters `wasted_vs_perfect` only through
   session intervals outside super-off-peak (its share is −base × 0.25 h × Σ(interval rate
   − sop rate) over those intervals), so a larger base lowers the figure — the sensitivity is
   about −$102/yr per additional kW of assumed base, session set held fixed; it also scales
   `kwh_total`, `avg_kwh`, `cost_if_all_sop` and the 3 kWh cutoff (hence `count`) directly.
   Swapping the base from 0.4 kW to the measured 1.03 kW moves every one of those keys: count
   580 → 573, `kwh_total` 14,226 → 13,457, `avg_kwh` 24.5 → 23.5,
   `sessions_touching_onpeak` 50 → 47, `onpeak_kwh_in_sessions` 958 → 948,
   `offpeak_kwh_in_sessions` 1,716 → 1,709, `cost_total` $3,009 → $2,839, `cost_if_all_sop`
   $1,795 → $1,698, `wasted_vs_perfect` $1,214 → $1,142. `test_deep_analyses.py` pins the
   base to this artifact source directly — it stages the same `night_floor.median_kw` key
   into a fixture `data/quiet_night_floor.json` and reads the value back out of that staged
   file for its hand computations, rather than executing a literal out of
   `deep_analyses.py`'s own source (there is no literal left to execute), and separately
   asserts the generator fails closed when the artifact is missing or malformed. Reading
   `quiet_night_floor.json` from `deep_analyses.py` creates no run-to-run generator-order
   dependency: it is a "data"-owned artifact (`test_scripts_runnable.py`'s `OWNS` map),
   written in place to the repo's committed `data/` directory by `quiet_night_floor.py`
   rather than produced fresh per run in the working directory the way
   `battery_dispatch_policies.json` is, so there is only the one committed copy to read and
   it is always present in git — the same shape every other "data"-owned artifact this
   pipeline reads already carries.

   All three dollar figures remain workpaper values, not published ones: the report's
   EV-mistiming numbers come from `behavior_rebuild.py`'s canonical NEM re-bill ($1,222/yr at
   100% compliance) and `extended_findings.py`'s `home_ev_cost_if_all_sop` ($1,742/yr), both
   priced through `rates.py`. Those use a different session detector (563 sessions, 13,806
   kWh, against 573 and 13,457 kWh here) and a different method, and this workpaper figure
   is not reconciled to them.
4. **Vacation detection.** Daily sums of the SAM hourly load excluding hours > 7 kWh (crude
   non-EV load); away threshold = max(10th percentile, 20 kWh/day) = 26.3; 37 away-days detected
   against a 37.7 kWh/day non-EV median.
5. **Monte Carlo battery ROI.** N = 5,000 draws, `numpy` RNG seed 42; annual rate escalation ~
   U(0, 10%); capacity fade ~ U(0.5%, 2.5%)/yr; installed price ~ U($12,500, $17,000); year-1
   marginal savings read from `data/battery_dispatch_policies.json`
   (`post_behavior.mid.battery_marginal`, currently **$2,378**, the integrated
   shift-then-battery marginal; it reads the artifact because a hardcoded $1,347 carried from
   the retired `package_sims.py` went stale across two pipeline reruns); 25-year horizon; payback linearly interpolated; NPV over 10 years at
   4% discount. The saving of year *yr* is the year-1 saving × (1 + escalation)^(yr − 1) ×
   (1 − fade)^(yr − 1), with the escalation and fade of that draw. Every statistic is a statistic of a per-draw quantity
   (`_monte_carlo_stats()`): draw *i* has its own payback year and its own ten-year net
   value, `Σ(yr 1..10) s_yr / 1.04^yr − price[i]`, and `npv10_at_4pct_median` is the median
   of those net values. It is not the median discounted saving minus the median price; a
   median is not additive, so that difference is the net value of no draw. A draw that does
   not repay within 25 years has payback NaN: the payback percentiles skip it, and it
   counts as not repaid within the warranty. The simulation varies only escalation, fade
   and installed price; the dispatch policy is fixed at the base case. Results
   (`data/deep_results.json`, `monte_carlo`): median payback 5.7 yr (p10 5.0, p90 6.6), 100%
   probability of payback within a 10-year warranty, median 10-yr NPV +$7,548. These are hardware-only figures on an
   assumed installed-price range, not a site quote; the installed payback is not determined
   (`data/package_results.json`, `site_constraints`). This distribution brackets
   the §3.13 price-aware basis (~5.9–6.1 yr simple payback at $2,378–2,464/yr).

**Run:** `python3 deep_analyses.py` next to the three inputs.

### 3.6 `analysis/billing_model_nem.py` — NEM 2.0 monthly netting with bill comparison

**Purpose.** Model monthly per-TOU-period NEM 2.0 energy netting and compare against the
12 real bills. The NBC energy base remains subject to the
[meter-interval clarification](#nbc-meter-interval-clarification).

**Rates (read off the detailed bills, EV-TOU-5 + CEA "Clean Impact Plus", 6/1/2026).** UDC:
summer on/off 0.30203, winter on/off 0.31174, super-off-peak 0.02606 both seasons; CEA
generation as in §3.0; NBC 0.021 flat; PCIA 0.02828; BSC 0.79343/day. `energy(s,p) =
UDC + CEA + PCIA` (the netted energy rate; NBC is handled separately); `credit(s,p) =
UDC + CEA` (exports are credited at delivery + generation only; PCIA and NBC are never
refunded).

**Algorithm (`bill()`).** For each billing month (calendar month here): add `days × BSC` plus
`NBC × sum(max(import_i − physical_export_i, 0))` over physical meter intervals.
Monthly energy credits cannot erase this separate charge. The bill reconciliation and
remaining utility-mechanics limits appear in the [NBC clarification](#nbc-meter-interval-clarification).
Then for each (season, period) cell within the month compute `net = Σ imports −
Σ exports`; if `net ≥ 0` charge `net × energy(s,p)`, else credit `net × credit(s,p)`. Sum
across months. This is the "monthly per-TOU-period NEM netting" referred to throughout the
report. An earlier revision netted the NBC along with the energy charges, a
code-vs-docstring bug caught by the `CLAUDE.md` §9 gate; the correction adds
NBC × (gross imports − Σ positive period nets) ≈ **+$208/yr** on this dataset.
That historical correction compared gross imports with monthly TOU nets; it did not test
the tariff's separate metered-interval rule.

**Output.** Prints the modeled annual baseline **$4,901** at 6/1/2026 rates against the actual billed $3,282 (365-day audit); the
reconciliation of that gap is §6.3. Adapt `bill()` (it accepts arbitrary import/export column
names) to re-score behavior or battery scenarios under the implemented billing assumptions.

**Run:** `python3 billing_model_nem.py` next to `usage.csv`.

### 3.7 In-session artifacts (no committed generator script)

Several `data/` files were produced by short ad-hoc steps during the analysis session rather
than by a committed script; they are documented here so they can be regenerated:

- **`report_data.json`** — produced by `analysis/report_data.py` (since 2026-07-27; before
  that it was the output of an uncommitted as-run variant of `analyze.py`, which is why it
  went stale through every refresh while the prose around it moved). `analysis/
  test_report_consistency.py` fails if the report's chart arrays drift from it.
  **Basis:** every series is computed from the canonical module
  (`rates.allin`/`energy`/`credit`, day types from `rates.off_peak_day`) instead of the
  legacy published rate tables. kWh is the same on both bases (the old and new generators
  agree exactly on imports, exports and the hour-of-day profiles); the dollars differ,
  because the charts had been drawn on table rates while every dollar in the prose was
  bill-derived. On the same input the annual netted energy cost reads $4,093 canonical
  against $4,559 legacy, and gross on-peak import cost $2,969 against $2,951; both bases run
  on the superseded pre-correction export (private/1-raw-data/superseded/), the last input
  both generators existed for. The current artifact reads $4,124 / $2,998 on the corrected
  input. Contents: all-in EV-TOU-5
  rates per season/period (`rates_ev5`); seasonal 24-hour average import/export profiles
  (`hourly_S`, `hourly_W`); monthly labels/imports/exports/netted cost; the `periods_chart`
  block the §5 chart is drawn from; per-(season, period)
  import/export/cost split (`period_split`); on-peak summary (4,022 kWh imported, $2,998 gross
  cost, 41.7% of energy cost); annual totals (imports 23,376, exports 9,964 kWh). The old
  `ev`, `battery` and `shift_*` keys are gone: behavior_rebuild.json and
  battery_dispatch_policies.json model those properly, and report_data.py dropped the
  duplicates deliberately.
- **`threeway_production_validation.csv`** — regenerated by `analysis/threeway_production_
  validation.py` (§9 of this file; issue #37); originally an in-session computation with no
  committed generator. Date-indexed daily `pvoutput` and `enphase_meter` (each source's own
  daily production total, passed through from `pvoutput_daily.csv`/`enphase_daily_production.csv`
  unchanged) plus a third, derived column, `meter_derived`: `sum(max(sam_hour − import_hour +
  export_hour, 0))` over each day's 24 hours, from the Enphase SAM 8760 hourly load series and the
  Green Button meter's own 15-minute import/export, the same identity `analysis/
  service_headroom.py`'s `derive_pv()` uses. `meter_derived` is null on the two DST transition
  dates inside the window (2025-11-02, 2026-03-08): the SAM export's flat 24-hours-a-day grid and
  the Green Button meter's real wall-clock day (25 hours fall-back, 23 hours spring-forward) do not
  align on those two dates, so no value is computed for them; all 365
  calendar rows stay in the file, and `pvoutput`/`enphase_meter` (reference series,
  unaffected by the SAM/wall-clock mismatch) are populated normally on both dates. Over the other
  363 days, `meter_derived` tracks `enphase_meter` at r=0.99996, MAE 0.160 kWh/day, ratio 1.0032,
  and `pvoutput` at r=0.99986, MAE 0.789 kWh/day, ratio 0.9831, inside the ≈2.05% (ratio 1.0205)
  spread the two reference series already carry between themselves (`analysis/
  test_threeway_production_validation.py` proves the DST dates are excluded from these
  figures). Annual totals: `pvoutput` 16,839.4 kWh and `enphase_meter` 16,501.9 kWh
  over all 365 days; `meter_derived` 16,459.2 kWh over its 363 measured days (not directly
  comparable to the other two 365-day totals). These are this generator's own reproduced figures,
  with the comparable-date statistics used in report §1. Acquisition independence remains unresolved.
- **`weather_results.json`** — archived daily regression estimate, without a reproduced owner.
  Its roughly 1,738 kWh/yr cooling estimate is not measured appliance consumption.
  The archived shift/setpoint values do not establish savings or a purchase recommendation.
- **`electric_bill_summary.csv` / `gas_bill_summary.csv`** — regenerated by `analysis/parse_bills.py` (§9 of this file); originally in-session pdfplumber extractions (§2.7).
- **`pvoutput_daily.csv`, `pvoutput_5min_sample.csv`, `pvoutput_yearly_2020-2025.csv`,
  `enphase_daily_production.csv`** — portal exports/scrapes, reformatted to the schemas in §2.
- **`gas_monthly_therms.csv`, `weather_daily_tmean.csv`** — monthly resample of the gas Green
  Button file; Open-Meteo pull (§2.5–2.6).

### 3.8 `analysis/behavior_rebuild.py` — session-based EV/behavior shift model

**Purpose.** Supersedes the crude 2.5 kW-cap shift (§3.4/§6.4): detects EV sessions
explicitly, physically moves their energy into destination intervals, and re-bills the
modified year on the bill-validated NEM netting.

**Inputs.** `usage.csv` only. Rates are identical to `billing_model_nem.py` (bill-read
EV-TOU-5 + CEA "Clean Impact Plus", 6/1/2026); billing uses the same monthly per-TOU-period
NEM netting (`bill_monthly()`).

**EV detection.** Import power (kW = Consumption × 4) minus a centered rolling-24 h
(96-interval) 20th-percentile baseline (tracks the always-on house floor, immune to
multi-hour charge blocks); candidate intervals have excess ≥ 2.5 kW; a session is a
contiguous candidate run ≥ 30 min whose *peak* excess ≥ 8 kW (the EV charges at ~11.5 kW;
nothing else in the house sustains 8 kW); EV kWh per interval = clip(excess, 0, 11.5 kW) ×
0.25 h, capped at the interval's actual import. Detected: 563 sessions, 13,806 kWh/yr
(vs ~13,100 expected), of which 911 kWh on-peak, 1,708 off-peak, 11,188 already
super-off-peak. The 1,708 kWh covers every off-peak hour: 312.1 kWh sits at 9pm to
midnight and 1,395.4 kWh in the other off-peak hours (`ev_shift_band_split.a`, below).

**Scenario ladder (energy conserved, not lump-summed).** Shifted kWh are removed from their
source intervals and poured into super-off-peak intervals starting at the next midnight,
under a destination cap of 2.875 kWh per 15-minute interval (11.5 kW; "The destination
cap" below).
(a) EV-only, 100% compliance: 2,618 kWh moved, **$1,222/yr** saved; (b) EV-only, 80%
compliance (one seeded draw): $1,010; (c) + 25% of remaining on-peak house load: $1,701;
(d) stretch, + 50%: $2,181. All four are compliance scenarios, with the limits stated
under "What the scenarios do not model" below. (Canonical engine, NBC on positive physical interval net; the script imports
`rates.py`.) A 13.5 kWh / 11.5 kW / 90%-RTE battery re-simulated on top of
(a): $1,887/yr marginal on the baseline → **$1,752/yr after behavior** ($135/yr of
double-counting avoided). These battery figures are the evening-only dispatch
variant, retired as the published basis. The published battery economics come from the
integrated pipeline in `battery_dispatch_policies.py` (§3.13), which runs the EV shift
first and then the price-aware battery on the shifted load, re-billing end-to-end
($2,464/yr baseline marginal; $2,378/yr post-behavior marginal), with no overlap
subtraction anywhere. This script's evening-only overlap figures remain only as a
workpaper illustration of *why* behavior and hardware must be simulated in one pipeline.

**Output `data/behavior_rebuild.json`.** Keys: `window`; `baseline` (`model_bill` $4,901.38
on the canonical interval-net NBC engine, matching §3.6's **$4,901**).
A load shift conserves load, not gross import: shifted load that lands in an interval with
recorded export reduces that export and adds less import ("Import and export after a
shift" below). A shift can also change the positive interval net, and therefore NBC.
`actual_billed` $3,282, so use conditional deltas, per the in-file note;
`month_min/max`;
`imports_kwh`, `exports_kwh`, `onpeak_import_kwh`); `detection` (rule string, `sessions`,
`ev_kwh_total/expected/onpeak/offpeak/sop_already`, `avg_session_kwh`); `scenarios.a–d`
(`label`, `bill`, `saved`, `month_min/max`, `kwh_moved`, plus `sessions_selected` /
`sessions_moved` / `house_kwh_moved` where applicable); `battery` (`spec`, `marginal_on_baseline`,
`marginal_after_scenario_a`, `double_count_avoided`); `note`; `scenario_assumptions`;
`quantity_label`; `settlement_modeled` (false); `ev_shift_band_split`;
`high_power_intervals`; `shifted_load_channels`. Each `scenario_assumptions` entry
carries a `destination_cap` block.

**The destination cap (`scenario_assumptions.*.destination_cap`).** The cap is 2.875 kWh
per 15-minute interval, which is 11.5 kW (`charger.kw`, household intake). What counts
against it differs by scenario (`counts_against_cap`).

- Scenarios a and b: the detected EV charging already in the interval plus the EV kWh
  that the shift places there.
- Scenarios c and d: those two quantities plus the house-load kWh that the scenario
  places there. `shift_house()` receives them as `occupied`, so the house-load shift
  fills only the room that the EV shift left. For the EV kWh the basis is the charger
  power. For the house load the basis is "assumed" (`basis_for_house_load`): no evidence
  ties household load to the charger rating.

`check_destination_cap()` tests the occupancy at every destination interval after the
last shift of the scenario (`checked`: "after the shift" for a and b, "after both shifts"
for c and d) and stops the run when an interval is above the cap. On a household with no
EV, `occupied` is the whole import of the interval. The cap does not limit the whole
import of an interval (`whole_interval_import_capped` false). The largest 15-minute import
is 4.49 kWh before any shift, 5.04 kWh after scenarios a, b and c, and 5.34 kWh after
scenario d (`shifted_load_channels.scenarios.*.largest_interval_import_kwh_before` and
`_after`).

**Import and export after a shift (`shifted_load_channels`).** `physical_channels()`
turns each shifted load series into the two meter channels. Load added to an interval
first reduces the export recorded in that interval, and only the remainder raises import.
Load removed from a source interval reduces import and leaves export as recorded. A
15-minute record does not show whether load and export coincide inside an interval; the
rule treats them as coincident (`coincidence_within_interval` "assumed").

| Scenario | kWh added to destinations | of which met by recorded export | Import after | Export after |
|---|---|---|---|---|
| baseline | | | 23,376.5 | 9,963.5 |
| a | 2,618.4 | 70.5 | 23,306.0 | 9,893.0 |
| b | 2,116.0 | 40.7 | 23,335.7 | 9,922.8 |
| c | 3,396.3 | 80.9 | 23,295.6 | 9,882.6 |
| d | 4,174.1 | 96.6 | 23,279.9 | 9,866.9 |

All of the export-met kWh is in the super-off-peak 6am to 2pm group; none is in midnight
to 6am. In scenario a, 61 destination intervals have recorded export, and 70.5 of the
165.0 kWh placed in the 6am to 2pm group meets it. Import and export each fall by the
export-met kWh, so the signed net of every interval is the same as when the shifted
import is paired with the recorded export. The scenario bills do not change
(`effect_on_scenario_bills`): the billing engine reads period sums of import less export
and the positive interval net. The script bills each scenario both ways and stops when
the two differ. The routing matters to a model that reads the two channels separately:
the battery and panel models take both channels from it (§3.13, §3.32).

**Where the moved kWh came from and went (`ev_shift_band_split.a`, `.b`).** The split is
read from the placement trace and reports kWh only. For scenario a the 2,618.4 kWh moved
has this source (`source_kwh_by_band`): 911.0 kWh on-peak (34.8%), 312.1 kWh off-peak at
9pm to midnight (11.9%), 1,395.4 kWh in the other off-peak hours (53.3%). Its destination
(`destination_kwh_by_group`) is 2,453.4 kWh in super-off-peak midnight to 6am and 165.0 kWh
in super-off-peak 6am to 2pm; 0.0 kWh lands outside super-off-peak.
`source_band_to_destination_group_kwh` is the cross table, paired first in, first out
within each pool, in the order the placement rule poured the energy. `kwh_placed_earlier_than_source` is 50.9 kWh (32.9 kWh from on-peak,
18.0 kWh from 9pm to midnight). Scenario b: 753.5 / 216.1 / 1,146.4 kWh by source band,
2,018.0 and 98.0 kWh by destination, 0.0 kWh placed earlier.

**No dollar share per band (`ev_shift_band_split.dollar_attribution`).**
`per_band_dollar_share` is "not_determined". `scenarios.a.saved` and `scenarios.b.saved`
are each one re-billed year against the baseline year, for the combined shift. No run moves
one band's kWh alone, and monthly per-period netting does not make the saving additive
across bands, so a kWh share is not a dollar share. A matched re-bill per band (the baseline
year with only that band's kWh moved, at the same rates) settles it; none is run.

**High-power intervals are a separate quantity (`high_power_intervals`).** The battery
models withhold service from an interval outside on-peak when the interval's whole import
is at or above 2.5 kW (`analysis/battery_dispatch_policies.py`, `serve_ok`). That test is
not the session detector above, which needs a contiguous run of at least two intervals,
each at least 2.5 kW above the rolling baseline, with a peak excess of at least 8 kW. An
interval can pass the 2.5 kW test and belong to no detected session, and the EV shift moves
detected session kWh only. `by_band` gives, per band, the interval count, the import kWh,
the detected EV kWh, and the import kWh that scenario a does not move. On-peak: 2,606.8 kWh
in 1,888 intervals, of which 911.0 kWh is detected EV. Off-peak (both bands): 2,548.2 kWh,
of which scenario a moves 1,707.5 kWh and leaves 840.7 kWh. No matched re-bill prices a
move of the load that is not detected EV.

**What the dollar figures are (`quantity_label`).** Every model bill in the artifact
(`baseline.model_bill`, `scenarios.*.bill`) is a signed annual balance before settlement:
the sum of the 13 signed monthly balances that `rates.bill_nem` returns for this window,
one per calendar month it touches. Every `saved` and marginal figure is a change in that
balance. None is a payable bill or a payable-bill reduction, because the script applies
no annual true-up, credit forfeiture or minimum charge. `baseline.actual_billed` is the
one billed amount.

`baseline.actual_billed_window` gives the billed $3,282 its own window: 2025-06-27 to
2026-06-26, 365 days, 13 bill periods, source `data/electric_bill_summary.csv` (sum of
`current_charges`), with `same_window_as_model` false. The model window is 2025-07-24 to
2026-07-23. The two figures cover different days as well as different rate vintages
(§3.27).

**What the scenarios do not model (`scenario_assumptions.a–d`).** Each scenario has
`kind` "compliance scenario". It answers "what is the bill if this energy moves", not
"can the household move it".

- **No trip deadline and no vehicle availability.** `trip_deadline_enforced` and
  `vehicle_availability_modeled` are false in all four. The placement enforces two
  constraints only: the destination cap per 15-minute interval (above), and energy
  conservation. The `destination_rule` searches super-off-peak intervals with room from
  the midnight after the session starts, forward without a time limit, then backward from
  the end of the data window when the forward search runs out.
- **Scenario a, measured delay (`shift_delay`).** 152 of the 563 detected sessions hold
  energy that moves (`pools_moved`); 2,618.4 kWh moves and 0.0 kWh stays unplaced. Per
  kWh, the delay from source interval to destination interval is median 16.5 h, p90
  20.5 h, max 27.5 h. 1,433.6 kWh lands more than 12 h later and 33.6 kWh more than 24 h
  later. 50.9 kWh lands earlier than its source, all of it placed by the backward search
  at the end of the window. Per session, 103 complete more than 12 h later and 4 more
  than 24 h later. Pairing is first in, first out within each session.
- **Scenario b is one seeded draw.** `selection_seed` 42, `selection_probability` 0.8,
  `selection_draws_run` 1. The draw selects 456 of 563 sessions
  (`scenarios.b.sessions_selected`); 123 of them hold energy that moves, 2,116.0 kWh
  (`scenarios.b.sessions_moved`, equal to `shift_delay.pools_moved`). One draw gives no
  spread, so the $1,010 has no interval around it.
- **Scenarios c and d use an assumed share.** `movable_share` 0.25 and 0.5,
  `movable_share_basis` "assumed", `appliances_identified` false, `deadline_enforced`
  false. The house energy is the stated share of every on-peak interval's remaining
  non-EV import: 777.9 kWh (c) and 1,555.7 kWh (d). No appliance is identified, so
  whether that load can move is not determined. `house_shift_delay` gives the delay per
  kWh from source to destination: median 7.75 h, p90 10.5 h, max 18.75 h in both
  scenarios; 37.4 kWh (c) and 79.3 kWh (d) land more than 12 h later.

The delay figures are diagnostics. `analysis/test_behavior_rebuild.py` checks them against
a paper trace and checks that tracing does not change the shift.

### 3.9 `analysis/soiling_analysis.py` — soiling loss from rain-recovery events

**Purpose.** Quantify panel-soiling losses without a dedicated soiling station, using rain
events as natural cleanings. Pure Python (stdlib only; its own OLS and t-distribution
p-values via the incomplete beta function).

**Inputs.** `pvoutput_daily.csv` and the Enphase daily production export; daily
precipitation transcribed verbatim into the script from the **NOAA/RCC ACIS** web service
(`data.rcc-acis.org/StnData`, nearest airport gauge; free, no key). ACIS was used because
the Open-Meteo archive API returned empty bodies through the sanctioned fetch proxy for
every query variant, so no satellite irradiance exists and normalization is deterministic.

**Algorithm.**
1. Normalize each day's kWh by a deterministic clear-sky GHI (Haurwitz model, pure solar
   geometry with Spencer declination, 120 s integration) → daily performance index; drop
   near-zero outage days.
2. Flag **clear days**: performance ≥ 95% of the local ±10-day 90th percentile.
3. **Rain events** (≥ 5 mm after a dry spell; wet clusters merged): compare pre vs post
   10-day clear-day medians, raw and seasonally adjusted (harmonic-regression residuals).
   Seasonally adjusted recoveries across the four events: **0 to +3.4%**.
4. **Days-since-rain regression** on clear days: log(perf) ~ seasonal harmonics (sin/cos of
   day-of-year, two orders) + days-since-rain, with a VIF diagnostic (≈ 5.2; the soiling
   term is partly collinear with season). Result: 0.45%/month (PVOutput
   series) / 0.64%/month (Enphase series), against **2.4%/month implied by the verified 2024
   cleaning** (+11.8% gain after 134 dry days). The two lines of evidence disagree and are
   reported as a **~0.45–2.4%/month bracket**.
5. **Annual economics**, modeling loss(t) = rate × days-since-rain (capped): scenario A
   (this year's evidence) 217 kWh ≈ $68/yr; scenario B (2024-cleaning evidence) 1,106 kWh ≈
   $348/yr, both at the script's $0.315/kWh blended value (an earlier blended estimate,
   retained in the committed artifact; `lifetime_payback.py` §3.12 later refined the
   current-TOU blended value to $0.3011/kWh, immaterial to the order-of-magnitude verdict).

**Output `data/soiling_results.json`.** Keys: `meta` (window, sources, thresholds);
`production_crosscheck`; `pvoutput` / `enphase` (each with `n_days_used`, `n_clear_days`,
`monthly_median_clearday_perf_kwh_per_kwhm2`, `events[]` (id, wet window, event_mm,
dry_days_before, n_clear_pre/post, `recovery_pct_raw`, `recovery_pct_seasonal_adj`,
`implied_soiling_rate_pct_per_month`) and `regression`); `sanity_check_2024_cleaning`
(including `known_cleaning_gain_basis`, the per-year windows, medians and ratios the
+11.8% gain is computed from; see §3.11); `annual_economics` (both scenarios + caveat).

Both blocks that rest on the measured cleaning, `sanity_check_2024_cleaning` and
`annual_economics.scenario_B_2024_cleaning_evidence`, are written in two shapes: the
numeric one above, and a `status` string for a household whose `private/household.yaml`
`cleaning_history` records no cleaning on the date the gain was measured for, or whose
`data/cleaning_study_daily.csv` cannot support the comparison. That second shape is the
ordinary outcome of the reproduction path, not a broken artifact, so every consumer must
read it: `report_tokens.py`'s `SEC12_TEASER`, `SOILING_RATE_RANGE`, `CLEANING_EFFECT_PCT`
and `CLEANING_EFFECT_CLAIM` render "not determined" with the artifact's own reason rather
than raising (issues #167, #170), and §12's evidence pill follows the same state so an
undetermined gain is never labelled `measured` (issue #168).

### 3.10 `analysis/carbon_timing.py` — grid-carbon timing (real CAISO data)

**Purpose.** When is a grid kWh cleanest for this household, and what do EV-charging-time
choices cost in CO2? Imports `behavior_rebuild.py` and reuses its `load()` and
`detect_sessions()` exactly.

**Intensity source (real ISO data, no synthetic curves).** CAISO "Today's Outlook" history
endpoints, `https://www.caiso.com/outlook/history/YYYYMMDD/co2.csv` (5-min CO2 by source,
metric tonnes/hour) and `.../demand.csv` (5-min demand, MW), for four mid-season sample
days inside the analysis year (mid-Oct 2025; mid-Jan, mid-Apr, mid-Jul 2026). Hourly
grid-average intensity: kg CO2/MWh = 1000 × mean(total CO2 mT/h, all sources incl. imports)
÷ mean(demand MW), applied to the household's 15-minute data by season and hour of day. Raw
CSVs are cached in a local `caiso_data/` directory (not committed).

> **`carbon_timing.py` is RETIRED (2026-07-27)** and cannot run: the raw CAISO day
> files it read from `caiso_data/` were never committed. It is kept for provenance,
> because it documents where the four sample days came from and how their numbers
> were derived. **`data/carbon_results.json` must not be deleted with it** — that file
> is not a derived artifact awaiting regeneration but the preserved record of those
> four days, and `carbon_fullyear.py` still reads it (`build_covered_from_raw`) to
> reconstruct them. Retiring the pair together, which is the obvious-looking cleanup,
> would break the live carbon pipeline. Use `carbon_fullyear.py` for grid-carbon work.

**Results (in `data/carbon_results.json`).** Overnight 00–06 h averages **279 kg CO2/MWh**
vs **125** at solar midday 10–14 h (on-peak 16–21 h: 164): overnight charging is the
dirtiest window, midday the cleanest. Household import footprint: **5,490 kg CO2/yr**.
Moving the 2,575 mistimed EV kWh to midday saves 153 kg/yr, while moving it overnight would
add 239 kg/yr (midday beats overnight by 391 kg/yr). Solar exports avoid ~**1,217 kg/yr**.
Cost: on the post-May-2026 EV-TOU-5 windows, weekday 10–14 h is super-off-peak, the same
posted rate period as overnight. Equal posted rates do not settle the cost of midday
against overnight charging. Midday load can meet recorded export in its interval and
changes the positive interval net that carries NBC; overnight load cannot. No re-bill
prices the two placements against each other, so the cost difference is not determined.

**Output schema.** `source` (endpoints, sample days, method); `intensity_kg_per_mwh`
(`annual_avg_by_hour` [24], `by_season_by_hour` {DJF/MAM/JJA/SON × 24},
`window_means_annual`); `household_inputs`; `footprints_kg_co2_per_yr` (scenarios a/b/c +
`detail` deltas); `solar_exports_avoided_kg_co2_per_yr`; `cost_vs_carbon` (simple reprice
vs the netting-correct §3.8 scenario-a saving; the artifact's stored $1,179.93 is the
scenario-a value as of that run, while the current committed `behavior_rebuild.json` says
$1,222.26); `caveats` (4 sample days, not 365;
grid-average not marginal intensity; displacement assumption for exports).

**Status.** Superseded as the report's §13 carbon basis by the 364/365-day full year in
`carbon_fullyear.py` (§3.15); this 4-day study remains the workpaper and supplies the four
legacy seasonal days that `carbon_fullyear.py` reconstructs from `carbon_results.json`.

### 3.11 In-session studies: cleaning effect, lifetime payback, and `extra_results.json`

**Panel-cleaning diff-in-diff (`data/cleaning_study_daily.csv`).** The array was
professionally cleaned on **2024-08-12** ($200). Daily generation for windows around that
date was pulled for 2021–2024 via the PVOutput **`getoutput`** API (donor feature; the
public daily list works too). CSV schema: `date` (YYYYMMDD), `generated_kwh`; 60 rows
(30-day pre + post windows) per control year 2021–2023, a wider 100-day window for the
2024 cleaning year (280 data rows); the 2025 control window is already in
`data/pvoutput_daily.csv`. Method: compute the post/pre production ratio across the Aug 12
boundary in the cleaned year and in each uncleaned control year; the controls estimate the
pure seasonal decline (they fall 5–8%); the cleaned year *rose* 5%. Diff-in-diff result:
**+11.8% median cleaning effect** (+10.9% on clear-sky p90 days; peak power +8.6%;
daily peak-power records in `data/cleaning_study_peaks_2024.csv`, columns `date,peak_w`).
The array logged 0 kWh on the cleaning day itself (panels offline during the wash),
corroborating the date.

That +11.8% is computed by `analysis/soiling_analysis.py`'s `cleaning_diff_in_diff()`
(issue #164, the "script per headline number" gate, `CLAUDE.md` §9; it was previously a
literal in that module). Both halves of the estimator are stated in the function: the
window is the 30 days strictly before and strictly after the cleaning
date, with the cleaning day itself excluded in every year (the treated year's own record
carries 0.0 kWh that day, and the control years' record omits the same calendar day);
control-year selection is every calendar year in the record other than the treated one
whose two windows both hold at least one day, so it follows what the CSV covers rather than
a list written in the code. Each year contributes the median of each window and their
post ÷ pre ratio; the gain is the treated year's ratio over the mean of the control years',
minus one. On the committed record: treated 2024 at 1.051, controls 2021–2023 and 2025
averaging 0.9398, giving **11.832% → +11.8%**. The 2025 control's pre-window covers 19 days
rather than 30 (its daily record starts 2025-07-24); every year's day counts and medians
are published in `data/soiling_results.json` under
`sanity_check_2024_cleaning.known_cleaning_gain_basis`, so a short window is visible in the
artifact. Dropping 2025 and using only the three
complete-window control years gives 11.851%, a 0.02-point difference; the estimate does not
turn on that choice. Everything the report derives from the gain (`known_implied_soiling_
loss_pct` 10.6%, `known_rate_equiv_pct_per_month` 2.4, scenario B's 1,106 kWh / $348 a year)
is computed from the figure as published, so the artifact's own arithmetic closes.
Guarded from both sides by `analysis/test_soiling_analysis.py`: a synthetic record with a
known gain injected into it, and the committed record checked against the committed
artifact.

**Lifetime payback.** Install invoice: **$37,845 paid Dec 2019** (PTO 2019-12-27). Initially
an in-session computation; now reproduced by the committed `analysis/lifetime_payback.py`
(§3.12, the "script per headline number" gate, `CLAUDE.md` §9). Cumulative value = each
year's actual production × a blended $/kWh value from the recent load/value profile,
using the TOU structure in force when the energy was produced,
scaled by the utility's rate history (a rate index, not today's rates back-cast over
history). The model steps the TOU structure on a configured date, 2026-03-01, so 2026 is
valued day by day (§3.12) and comes to $3,233 in the configured case. The curve **reaches
$37,845** (gross) during 2026 in every stored case, and no recovery date is established:
across the six stored cases the margin on 2026-07-23 ranges from $16 to $2,353 and the
crossing date ranges from 2026-03-01 to 2026-07-23 (`gross_recovery`, §3.12). Two inputs
that the evidence does not settle set those ranges: the change date, which the committed
evidence cannot separate from 2026-02-28 to 2026-05-01 in the main scenario, and the
assumed Mar/Apr weekday midday window. The configured case is one of the six: it crosses
on 2026-07-22 and stands at $37,868 on 2026-07-23, a margin of $23. The curve crosses the
net cost of $26,492 in **2024**, at 77% of that year's production, if the 30% federal ITC
was claimed; the calendar date of that crossing is not determined, because the committed
daily production series do not cover 2024 from January 1, so cumulative production from
the start of that year cannot be dated. In the main scenario the dated part of 2024
places that crossing no earlier than 2024-08-01; without the assumed window the dated
part gives no bound. Current-year model value of solar: **$4,952/yr**: a
no-solar counterfactual re-billed on the validated netting model (NBC on positive physical interval net) costs
$9,853/yr vs the modeled $4,901/yr baseline. Caveat: the rate-index scaling of historical
value is approximate and does not reconstruct historical household use. The model does
not calculate an uncertainty interval for crossover dates.

**`data/extra_results.json` keys** (all from in-session computations on the same
15-minute dataset and bill-validated rates, except `escalation`, which issue #34 found
had no committed generator at all; `analysis/extra_results.py` now
reproduces it from the same dated constant described below, byte-identical to what
was already committed, and copies the other six keys through unchanged):

- `phantom` — **superseded workpaper (issue #140). Not published anywhere in the report; do
  not cite it.** It has no committed generator and never had one (see the `git log` evidence
  in §3.28), so nothing in this repo can reproduce it, which is what disqualifies it from
  backing a published figure (CLAUDE.md §0), not any demonstrated error in its values; §3.28's independent re-measurement lands close to them. The live figure for this load is
  §3.28's, from `analysis/quiet_night_floor.py` → `data/quiet_night_floor.json`. The key
  stays frozen in the artifact per the issue #34 / PR #103 decision, and its contents are
  recorded here so a future reader who finds it knows which it is: baseload decomposed from
  44 EV-free quiet nights: median **1.025 kW**
  (p10 0.785, p90 1.36); `monthly_kw` seasonal profile peaking Sep–Oct (1.37 kW) with a May
  low (0.845); `cycling_std_kw` 0.142 (compressor-like duty cycling present);
  `annual_kwh_at_median` 8,979; `lowest5_daily_import_kwh` (the lowest occupied-day import
  floor is ~10.7–11.7 kWh/day). `analysis/quiet_night_floor.py` (§3.28) independently
  re-measures the same physical quantity and gets 43 quiet nights / median 1.03 kW, a small
  disagreement investigated under issue #114; see §3.28's closing paragraph for what was
  checked and what could not be recovered. "EV-free" is a plausible partial description of
  phantom's original rule: issue #114 found an EV-session-absence rule lands close to 43/44
  in count but does not reproduce phantom's own median/p10 (see §3.28).
- `escalation` — **retired variant** of the battery rate-escalation ladder ($14,500
  installed, the superseded $1,743/yr evening-only base saving from §3.8, 1%/yr capacity
  fade, 5% discount): 3%/yr → 7.8 yr payback / NPV10 +$102; 5% → 7.3 / +$1,373;
  8% → 6.8 / +$3,535; 12% → 6.2 / +$6,973. The published ladder (report §13) is
  `data/battery_dispatch_policies.json → escalation_published_pw3_post_behavior`, rebased on the §3.13
  post-behavior $2,378/yr marginal: 3% → 5.8 yr / +$5,422; 5% → 5.6 / +$7,155;
  8% → 5.3 / +$10,105; 12% → 4.9 / +$14,797.
- `price_map` — all-in import and export $/kWh for all six season × TOU-period cells
  from bill-validated rates (e.g. `S_on` 0.8681/0.8189, `S_sop` 0.125/0.0757, `W_on`
  0.6053/0.556).
- `nbt` — the same year re-billed under NBT-style flat export credits at 3/5/8¢, NBC charged
  on gross imports in all variants (`note`): `nbt3c` $7,151 / `nbt5c` $6,953 / `nbt8c` $6,655
  vs archived `nem2_nbc_gross` **$4,884** → `gf_value` [1772, 2268]: **NEM 2.0 grandfathering is
  worth ~$1,772–2,268/yr** at current rates.
- `cleaning` — archived cadence estimates copied by `extra_results.py`, without a reproduced calculation.
  They do not establish an optimum, future recovered energy, cleaning payback, or a purchase recommendation.
- `trueup` — archived annual true-up ledger amounts (charges $1,005.31, credits $492.91,
  net $512.40). `provenance.trueup_arithmetic_check` confirms only that charges minus
  credits equals the stored net. No committed bill artifact carries these ledger lines, so
  this is arithmetic on three stored numbers, not a reconciliation against a statement.
- `provenance` — classifies every top-level key (`provenance.keys.<key>.kind`). Six keys are
  `archived_record`: `phantom`, `price_map`, `nbt`, `cleaning`, `trueup`, `ev_fleet`. The
  script copies each through unchanged and does not recompute it, so a byte-identical
  regeneration is not evidence that an archived value is still current. Two keys are
  `calculated`: `escalation` (with one archived input, the retired $1,743 base saving) and
  `provenance` itself. The block also holds two calculated comparisons:
  `ev_fleet_detector_comparison` (§3.12c) and `trueup_arithmetic_check`.

  **Upstream artifacts (`provenance.upstream_artifacts`).** The script reads two sibling
  artifacts: `behavior_rebuild.json` (`detection.sessions`, `detection.ev_kwh_total`) for
  the detector comparison, and `battery_dispatch_policies.json`
  (`post_behavior.mid.battery_marginal`) for the basis sentence of `escalation`. Their
  generators write into the working directory, and `data/` holds the last promoted run.
  `_resolve_artifact()` therefore reads the copy in the working directory of this run when
  one exists, and the committed `data/` copy otherwise (`resolution_rule`, the precedence
  that `package_results.py` uses). A working-directory copy that differs from the committed
  copy wins, and the script prints a notice. For each file the block records `read_from`,
  the `sha256` of the bytes read, `matches_committed_copy` and `written_by`. A
  working-directory copy that is byte-identical to the committed copy is recorded as
  `data/<name>`, so the artifact does not depend on the directory of the run.

  Two consequences follow. First, `data/extra_results.json` changes whenever either
  upstream artifact changes by one byte, because its hash is recorded: regenerate
  `extra_results.json` after `behavior_rebuild.py` and `battery_dispatch_policies.py`.
  Second, the script stops with `SystemExit` when neither copy exists, when a copy does
  not parse, or when a needed field is missing. It does not fall back past a broken copy.

  The detector comparison carries a `status`. It is `available` here. It is
  `not_applicable` when `behavior_rebuild.json` publishes its `detection` block as the
  no-EV stub; the rest of the artifact is then unaffected. It is `unavailable`, with a
  `reason`, when a detector wall-kWh figure used as a divisor is zero; the script then
  computes no ratio.
- (the former `lifetime` key moved to its own script-owned artifact,
  `data/lifetime_payback.json`, written by `analysis/lifetime_payback.py` on every derived
  run and byte-diffed by the §9 gate; the hand-recorded copy here had drifted.)

**System-size verification (in-session).** Registration: 30 × Panasonic 335 W modules =
**10.05 kW DC**; 30 × Enphase IQ7X microinverters ≈ **9.45 kW AC**. Measured multi-year
peak powers of 9,204–9,233 W ≈ 97–98% of the AC ceiling, so registration and physics agree.

### 3.12 `analysis/lifetime_payback.py` — lifetime solar payback (blended-value method)

**Purpose.** The committed reproduction of the lifetime-payback headline (§3.11): when did
cumulative solar value cross the install invoice? Stdlib-only; prints a year-by-year table
with crossover markers.

**Method (documented in the docstring).**
1. **Blended $/kWh today** = (no-solar counterfactual bill − with-solar bill) ÷ annual
   production, both computed with the §3.6 netting model (`billing_model_nem.bill`) at
   current rates, computed under both TOU structures: the windows the model applies
   before its configured change date, 2026-03-01 (sop midnight–6 am on weekdays, plus 10 am–2 pm in Mar/Apr; midnight–2 pm
   on weekends and the eight tariff holidays, through `rates.off_peak_day`) for
   production before that date, and the current windows for production from that date
   on. The weekend and holiday window is the one
   `tou_audit.py`'s `as_billed` rule reproduces from the audited statements before
   2026-03-01; earlier years have no interval data, so the same windows are assumed for
   them. The Mar/Apr weekday midday window is assumed: no audited statement before
   2026-03-01 covers a March or April. The artifact carries the result without it
   (`sensitivity_without_march_april_midday`). The no-solar load series is the hourly whole-home
   consumption (monitoring consumption meter) re-billed as if all imported.
2. **Each year's value** = that year's actual metered production × the blended $/kWh of
   the TOU structure in force when it was produced × (that year's utility average
   residential rate ÷ the current average rate), a published-rate index, never today's
   rates back-cast. The model steps the structure on `TOU_CHANGE_DATE` (2026-03-01, the
   configured date; the evidence for each scenario is described below), inside a calendar
   year. That year is valued day by day from the dated daily production in
   `data/pvoutput_daily.csv`: days before the change date at the old-structure value,
   days from it on at the current-structure value (`blend_for()`). The artifact records
   the configured split in `tou_change`: 2,098 kWh before the date and 7,795 kWh from it
   on.
3. **Crossovers**: cumulative value vs invoice gross, and vs invoice × 0.70 (30% federal ITC
   for 2019 systems). A crossing carries a calendar date only when dated daily production
   covers its year from January 1; the date is then the first day on which the running
   value reaches the target. Otherwise the artifact carries the year and the share of that
   year's production at the crossing, with `date` null and the reason in `date_basis`.
   Where part of such a year is dated (`data/cleaning_study_daily.csv`),
   `crossing_date_bounds()` places the year's undated production first on the earliest
   undated day and then on the latest one. The two placements bound the crossing day,
   and `date_bounds` stores each bound that is tighter than the year itself (`not_before`,
   `not_after`; null where the dated part gives none).
4. **Change dates the evidence cannot separate.** For each scenario the script derives
   the range of change dates that give every metered interval the same TOU period
   (`unseparated_change_dates()`), computes the gross-cost result at the earliest,
   configured and latest date of that range (`change_date_cases()`), and compares the
   stored cases (`gross_recovery()`). The page states a recovery date only when
   `gross_recovery.recovery_date_established` is true.

**Evidence for the change date, per scenario.** `data/tou_audit_summary.json` →
`midday_sop_changeover` supports this much: within the statement period 2/27/26–3/27/26,
a changeover on 2026-02-28, 2026-03-01 or 2026-03-02 leaves the same best residual
(0.54 kWh), so the audit lists the three days as `indistinguishable_days` and cannot tell
them apart. `configured` (2026-03-01) is the day the audit code is set to, not a day the
residuals select. The payback script uses that configured day as its central case. The
audit's fit (`tou_audit.refit_changeover()`) treats weekday 10 am–2 pm as off-peak before
the candidate day. Its three-day tie is therefore the bound on the change date only for
a model whose earlier windows have no weekday midday super-off-peak period in March: the
scenario without the assumed Mar/Apr window (`sensitivity_without_march_april_midday`).

In the main scenario the earlier windows already carry the weekday 10 am–2 pm period in
March and April. The earlier and the current windows then put every hour of every day
from 2026-02-28 through 2026-04-30 in the same TOU period, and they first differ on
2026-05-01 (`windows_differ()`). Every change date from 2026-02-28 to 2026-05-01 gives
each metered interval the same period, so the printed TOU quantities are the same for
all of them and the committed evidence cannot separate them. 2026-05-01 is the last
change date with identical interval assignments. No later change date is scored against
the statements, so that day is not an upper bound that the bills establish. The artifact
stores both ranges in `tou_change.unseparated_dates`: `main`
2026-02-28 to 2026-05-01, and `without_march_april_midday` 2026-02-28 to 2026-03-02, one
day either side of the configured date.

**Limit of the valuation inside that range.** The interval assignment is the same for
every change date in a range. The valuation is not: `blend_for()` prices each day at one
of two annual blended values and steps between them on the chosen date. In the main
scenario a change on 2026-05-01 prices March and April production at $0.4224 per kWh
and a change on 2026-02-28 prices it at $0.3011, although both structures assign those
intervals alike. An annual blended rate that steps on any date in the range prices March
and April at one of two annual averages. A month-by-month valuation of the change year,
which would price those months by their own period mix, is not implemented. The artifact
therefore stores the result at both ends of each range beside the configured date
(`change_date_cases`): in the main scenario, production valued before the change date
runs from 2,046 kWh (2026-02-28) to 5,285 kWh (2026-05-01).

**Fail-closed checks.** The script exits with `SystemExit`, before the artifact write, when:

- `data/pvoutput_daily.csv` is missing, a row does not parse, a day appears twice, or a
  kWh value is negative or not finite (`load_dated_production()`);
- the dated days of a year that the series covers from January 1 do not sum to that
  year's `PROD` entry within 1.0 kWh (`DATED_TOLERANCE_KWH`, `year_days()`); two
  production records for one year that disagree stop the run;
- the year that contains the change date is not covered on every day through the last
  production date (`cumulative_table()`); an annual total cannot be split at a date;
- the as-billed windows fail an audited bucket, no audited statement covers the first day
  on which a scenario's earlier and current windows differ, or the range without the
  Mar/Apr window is not the audit's own tie (`unseparated_change_dates()`);
- the configured change date lies outside a scenario's range (`change_date_cases()`);
- the load or production input does not cover the exact valuation window, or the energy
  balance fails (`derive_blended()`).

A year that the dated series does not cover from January 1 is not an error unless it
contains the change date: the script values it from the annual total and publishes no
calendar date for a crossing inside it.

**Where its inputs come from.** The per-house facts are read from `private/household.yaml`
through `analysis/household.py`, which fails closed when the file or a required key is
missing: `INVOICE` ← `solar.install_invoice_usd` (the figure published as `invoice_usd` in
`data/lifetime_payback.json`; `public-ok`, §11), `PAID` ← `solar.install_paid_date` (printed
in the run header, nothing computes from it), `PTO` ← `household.pto_date`. None of the three
is a literal in the script.

**Constants at the top of the file** (edit for your system): `ITC` 0.30 (a public tariff
rate, not a household fact), `PROD` {2020–2026 actual kWh; 2026 partial}, `RATE_IDX` {approx.
SDG&E average residential ¢/kWh by year, 32→48}, `TOU_CHANGE_DATE` 2026-03-01 (the
configured change date, one of the dates the evidence leaves open),
`DATED_PRODUCTION` `pvoutput_daily.csv`, `PARTIAL_DATED_PRODUCTION`
`cleaning_study_daily.csv`, `THIN_MARGIN_DAYS` 7, `DATE_AGREEMENT_DAYS` 1,
`FALLBACK_OLD` **0.4224** $/kWh (the TOU structure before the change date, at current
rates), `FALLBACK_NEW` **0.3011** $/kWh (current TOU structure). Both are
fallbacks only; when the raw inputs are present both blended values and the production
denominator are derived from the data and written to `data/lifetime_payback.json`.

**Results.** In the configured case 2026 production through 2026-07-23 is worth $3,233,
and cumulative value is $37,868 against the $37,845 gross cost: that case crosses on
2026-07-22 and holds a margin of $23 on 2026-07-23. It is one of six stored cases, and it
is not the result. Every stored case reaches the gross cost during 2026
(`gross_recovery.every_case_reaches_gross_cost`). Across the six cases the margin on
2026-07-23 runs from $16 to $2,353 (`margin_usd_min`, `margin_usd_max`) and the crossing
date runs from 2026-03-01 to 2026-07-23 (`crossing_date_earliest`,
`crossing_date_latest`), so `recovery_date_established` is false and no recovery date is
published. The rule: a date is established only when every stored case crosses on a
dated day, those days lie within 1 day of each other, and the smallest margin is at least
the value of the last 7 days of production at the current-structure blended value ($115,
`thin_margin_usd`). Per scenario (`gross_recovery.by_scenario`): the main scenario
crosses between 2026-06-29 and 2026-07-23 with margins of $16 to $409; the scenario
without the assumed Mar/Apr weekday midday window crosses on 2026-03-01 in all three of
its cases, with margins of $2,338 to $2,353. No audited statement tests the window, so
which scenario holds is not determined. Net-of-ITC
cost ($26,492) crossed in **2024**, at 77% of that year's production; the date is not
determined, because the committed daily production series do not cover 2024 from
January 1, so cumulative production from the start of that year cannot be dated, and a
share of an annual total does not establish a calendar date or a season. The dated part
of 2024 is 5,472 kWh, from 2024-07-03 to 2024-10-10; the other 11,182 kWh of the annual
total has no dates (`crossover.net_itc.date_bounds`). The crossing needs 12,885 kWh of
2024 production, more than the undated part, so in the main scenario it falls no earlier
than 2024-08-01 (`not_before`); its latest day is not bounded. Without the assumed
Mar/Apr weekday midday window the old-structure blended value is $0.4500/kWh instead of
$0.4224, cumulative value reaches $40,191 by 2026-07-23 with the configured 2026-03-01
change date, and the net cost is
crossed at 52% of 2024 production. That crossing needs 8,685 kWh, less than the undated
part, so the dated part gives no bound. Every dollar figure in the artifact is rounded
once, to the nearest dollar, from its unrounded value (`rounding`); a margin is rounded
from the unrounded difference, so whole-dollar figures need not add up exactly.
Every target carries an explicit `reached` state, `margin_usd`
and `date_basis` in `crossover`. Headline values live in
`data/lifetime_payback.json` (script-owned, §9-gated). Caveat printed with the results: the rate
index is approximate and historical production uses the recent load/value profile. The
model does not calculate an uncertainty interval for crossover dates.

**Run:** `python3 analysis/lifetime_payback.py`. It reads `private/household.yaml` for
the three per-house facts and the committed `data/pvoutput_daily.csv` for the dated
split, and it exits without either. Without `usage.csv`, `samA.csv` and `samB.csv` in
the working directory it uses the fallback blended values and does not write the
artifact.

---


### 3.12b `rates.py` — canonical rate constants + billing engine

Single source of truth for bill-derived rate constants and the NEM billing mechanics
(energy netted per month/season/period; NBC on positive physical interval net; BSC per day). Imported by
`billing_model_nem.py`, `behavior_rebuild.py`, and `battery_dispatch_policies.py`.
Legacy `analyze.py` and `analyze_norelief.py` retain published rate-table values (differ
slightly from billed values, e.g. UDC on-peak 0.31711 vs 0.30203) and their own netting
method and NBC basis (§3.1), acceptable for cross-plan ranking, not for absolute dollars.
Their EV-TOU-5/CEA total is $4,881.73 (`data/plan_results.csv`) against the canonical
$4,901.38 baseline.

### 3.12c EV-fleet validation data (in `extra_results.json → ev_fleet` + `wall_charger_daily.csv`)

The session detector's EV attribution is meter-derived and cross-checked by vehicle and
charger telemetry (two energy cross-checks plus an odometer scale sanity-check, not three
independent energy measurements):

1. **Tesla app Charge Stats** (trailing 12 months, Aug 2025–Jul 2026, battery-side kWh,
   captured 2026-07-24): combined home 12,828 kWh across 612 sessions, supercharging
   1,300 kWh (9% of total), rated miles added 41,221. The archived cross-check was
   recorded against an earlier detector run: 560 sessions and 13,723 kWh wall-side
   (`ev_fleet.crosscheck`). On those figures the implied wall-to-battery gap is 6.5%. The
   current detector finds 563 sessions and 13,806.4 kWh (`data/behavior_rebuild.json`,
   `detection`), 3 sessions and 83.4 kWh more, and on those figures the gap is 7.1%
   (`provenance.ev_fleet_detector_comparison.wall_to_battery_gap`;
   `archived_record_matches_current_detector` is false). Either gap is plausibly (not
   provably) charging loss, since typical AC loss is 8–12% and the app window and meter
   year overlap heavily but are not identical. Blended app peak share ~5.8% vs archived
   detector on-peak 6.4%; the current detector's on-peak share is 6.6% (911.0 of
   13,806.4 kWh). The 612 app sessions and the detector sessions cover different windows,
   so the two counts are not comparable one for one.
2. **Tesla Wall Connector daily export** (`data/wall_charger_daily.csv`: columns `date,kwh`,
   wall-side, Jul 1–24 2026): an archived comparison (`ev_fleet.wall_charger_daily`) over
   a short clean window (20 July days, Jul 1–20). It records charger 708.9 kWh against
   706.1 kWh from the archived detector, 99.6% aggregate agreement and r = 0.985 daily;
   individual days scatter more (mean |diff| 2.4 kWh/day, ~7% of a typical charging day),
   so the agreement is at the totals level. The export's final rows show the Wall
   Connector's batched-upload lag (excluded from the clean window; full aligned period
   agrees to 94.6%). The 20 charger rows sum to 708.9 kWh. No committed artifact holds the
   daily detector series, and no committed script recomputes the 706.1 kWh, the 99.6% or
   the correlation. These figures describe the archived detector (560 sessions,
   `provenance.keys.ev_fleet.recorded_against_detector`). Agreement between the charger
   export and the current 563-session detector is not determined.
3. **Owner odometers** (Model 3 LR AWD, Model Y LR AWD; ~34,000 driven mi/yr lifetime
   average): a scale sanity-check only. With the app's energy totals this yields ~420 Wh/mi
   battery-side effective consumption (~83% of rated), consistent with real-world AWD
   consumption rather than detector over-attribution.
The `ev_fleet` JSON block records all three plus per-car TOU splits and the household's
zero-ICE status. It is an archived record (`provenance.keys.ev_fleet.kind`): every ratio in
`ev_fleet.crosscheck`, including its verdict, was derived from the stored detector figures
and stays as archived.

### 3.13 `battery_dispatch_policies.py` — dispatch-policy comparison (published battery basis)

Simulates four dispatch policies per 15-minute interval for both configurations
(13.5 kWh Powerwall 3 and 27 kWh PW3+Expansion, both 11.5 kW discharge but different
continuous charge caps, 5 kW bare-unit / 8 kW with-expansion per Tesla's own datasheet,
issue #40, see research/battery-research-notes.md; 90% RTE): **evening-only**
(discharge 4–9pm; overnight top-up to 60%), **two-window** (+6–9am house load),
**price-aware with an unconditional charge** (`"greedy"`: discharge against every
non-super-off-peak import; top-up toward full in any super-off-peak gap; store every kWh
of surplus there is room for), and **`"value"`, the published policy** (`PUBLISHED_POLICY`),
which adds a conservative finite charge-cost gate. Rationale, established by re-billing
each policy's whole modified year rather than by a per-import threshold: stored energy
costs 11.7¢/kWh from solar surplus (100% of which the published rule takes from the
midday super-off-peak cell) to 14.0¢ (grid top-up), against table import rates of
51–87¢ outside super-off-peak. The current policy checks eligible imports against decision-time
lot costs and applies the conservative gate described below before charging.
The whole-stream rebill establishes savings; this price range alone does not prove
final settled profit for every stored lot. Ordering matters: solar surplus charges before the
grid (10am–2pm is both super-off-peak and peak solar). High-power intervals (whole-interval import ≥2.5 kW
outside on-peak) are excluded from service on a household with an EV. The code names this
rule `ev_spillover`; it is a power test, not the EV session detector, and 840.7 kWh of the
off-peak load it withholds is not detected EV charging (§3.8, `high_power_intervals`). Results
(`data/battery_dispatch_policies.json`): 1×PW3 $1,718 / $1,952 / $2,327 / **$2,464** per
year; 27 kWh $2,064 / $2,296 / $2,793 / **$2,933**; the published policy runs
~1.01 / 0.60 cycles per day. The report's battery economics use it
($2,378/yr post-EV-fix from the integrated shift-then-battery run); the §4 plan matrix is
regenerated by `battery_plan_matrix.py` (§3.16). The
escalation ladder in report §13 is seeded from the post-behavior $2,378 marginal. In the 6.3% of
intervals carrying both import and export, discharge-window imports are served rather than
storing the surplus — an interval carrying both flows is outside super-off-peak by
definition, so what it gives up is an off- or on-peak export, and the margin is a few
cents plus the round-trip loss avoided. The artifact also carries an `inputs` block, the report §6
sentence's serviceable-load inputs on the canonical period assignment: non-super-off-peak
import **8,521 kWh**, on-peak **4,022**, servable off-peak house load (< 2.5 kW) **1,950**,
serviceable total **5,972**. Reconciliation: the §5 periods chart's non-SOP total reads
**8,520 kWh** (from `report_data.json`, off-peak + on-peak) against **8,521** here. Both
now use the canonical period assignment including the eight bill-confirmed tariff holidays,
so the ~40 kWh convention gap that used to separate them is closed and the 1 kWh residual is
independent rounding of the same quantity. `analysis/test_report_consistency.py` asserts the
two stay within 1 kWh of each other.

**The "value" policy (issue #240): the price-aware dispatch with both sides priced,
adopted as the published basis.**
Run `stored_kwh_cost` (above, issue #189) against `"greedy"` and only 47.6% of the surplus
that policy stores is midday surplus; 50% of it is 6-10h and 14-16h off-peak surplus whose
forgone export is worth `rates.energy(off)` in a net-import bucket, 53.5c per kWh delivered
after the round trip, more than the 51.1-51.9c off-peak import it may then serve. (Those
two figures are `"greedy"`'s, and are not readable from the committed artifact: the block
is computed on `PUBLISHED_POLICY`, so `share_of_surplus_kwh` there reads 1.0 and the
off-peak cell is absent -- which is the whole result of this issue, and the reason the
`"greedy"` numbers are quoted here rather than cited to a field that no longer holds
them.) `"greedy"`
cannot see that because it prices neither side: it stores every kWh it has room for.
The current `"value"` policy uses `(energy + NBC) / RTE` as a conservative finite
charge-cost bound for both solar storage and grid top-up. `VALUE_CHARGE_REF="floor"`
uses the season's minimum eligible credit rate; `"best"` uses its maximum eligible
all-in rate. These references cover eligible discharge-window intervals, whether or
not an import occurs there.

The lot ledger starts with the complete baseline monthly positions and updates them
for accepted actions. It prices actual finite monthly-energy changes separately from
physical interval NBC changes, splitting at either zero boundary. Discharge uses the
most expensive eligible lot whose recorded delivered cost is below the import's
finite avoided cost. Trace comparisons are decision-time evidence, not a guarantee
of final settled profit for each lot: subsequent actions can change monthly settlement.
The final whole-stream counterfactual rebill supplies the policy's savings result.
The discharge window, high-power exclusion, both-flows rule and super-off-peak
exclusion remain; grid top-up also passes the conservative charge gate.

The committed current-year policy comparison is `data/battery_dispatch_policies.json`.
For one Powerwall 3, evening-only saves $1,718/yr, two-window saves $1,952/yr,
greedy saves $2,327/yr, and the published price-aware policy saves $2,464/yr.
After the free EV shift, the published battery marginal is $2,378/yr for one unit
and $2,596/yr for the 27 kWh configuration. These are model results at frozen June 2026 rates.

**The channels the post-behavior runs read (`post_behavior_channels`).**
`free_fix_channels()` returns both meter channels after the free fix. Load that the fix
adds to an interval first reduces the export recorded in that interval, and only the
remainder raises import (`behavior_rebuild.physical_channels`, §3.8;
`coincidence_within_interval` "assumed"). The block records 2,618.4 kWh moved, 70.5 kWh of
it met by recorded export, import 23,306.0 kWh and export 9,893.0 kWh. A dispatch model
reads import and export separately. A shifted import series beside the recorded export
shows the same kWh twice in an interval, once as import and once as surplus; the routed
pair does not. The billed saving of the free fix itself is the same on either pair,
because the signed interval nets are equal. Every model that dispatches hardware on the
post-fix year takes the pair from this function: `battery_plan_matrix.py`,
`battery_sizing_curve.py`, `tou_structure_stress.py`, `uncertainty_propagation.py`,
`irreducible_bill.py`, `extended_findings.py` and `portable_solar_storage.py`.

The perfect-foresight artifact reports a $2,543.47/yr optimum and a $79.47/yr gap
against the published whole-dollar saving, 3.23% of that saving.
Its comparison uses the same hardware envelope. It does not establish that a commercial
controller can deliver the modeled schedule. The measured load and the hypothetical
battery remain separate evidence categories.

**Where the published policy is named, and what adopting it moved.** `PUBLISHED_POLICY`
in `battery_dispatch_policies.py` is the single place the report's dispatch is chosen;
every caller that models the shipping battery reads it rather than a policy literal, and
scripts that read the artifact instead of importing the module read its
`published_policy` key. The three `run_batt` callers that deliberately model something
else keep their own rule and say so: `carbon_dispatch_tradeoff.py`'s Run B is
carbon-minimizing by construction and carries no price gate (Run A and Run C do, Run C
through the shared `value_charge_gate()`), and the policy table above still publishes
`"greedy"` and the two window policies as labelled sensitivities. Adopting `"value"` moved
`pw3`, `pw3x` and `post_behavior` here and, through them, `tou_spread.json`,
`irreducible_bill.json`, `package_results.json`, `deep_results.json`,
`uncertainty_results.json`, `battery_plan_matrix.json`, `battery_sizing_curve.json`,
`perfect_foresight_dispatch.json`, `nem3_grandfathering.json`, `quiet_night_floor.json`,
`tou_structure_stress.json`, `carbon_dispatch_tradeoff.json`, `dsgs_vpp_backtest.json`
and report §6's figures and prose — one regeneration of the whole chain. Three artifact
keys were renamed with it, because a key called `greedy_*` holding another policy's
numbers is a silent lie: `pw3/pw3x.greedy_profile_S` → `published_profile_S`,
`onpeak_after_greedy` → `onpeak_after_published`, and
`escalation_greedy_pw3_post_behavior` → `escalation_published_pw3_post_behavior`;
`perfect_foresight_dispatch.json`'s `greedy_comparison` became `published_comparison`
(with a `published_policy` field of its own). The three original policies still ignore
the two `run_batt` keywords `"value"` added
(`case_the_three_original_policies_ignore_the_value_arguments`), and
`case_the_shared_charge_gate_alone_reproduces_the_published_dispatch` checks on the
measured year that the shared gate, without the lot ledger, reproduces this policy
exactly — which is what lets `dsgs_vpp_backtest.run_batt_vpp` and Run C use the gate
alone.

### 3.14 `analysis/extended_findings.py` — extended findings batch (`data/extended_results.json`)

One script computes the report's extended findings (§6 VPP/resilience framing, §9 dividend
workups, §10 AB 205 + gas HDD decomposition, §13 2039 strategy, battery-payback tornado).
It is built fail-closed: it computes, validates, and only then publishes; a partial or
failed run changes nothing on disk.

**Inputs.** `usage.csv` (the Green Button export) beside the script, the two SAM-8760 files
and the gas Green Button CSV under `private/1-raw-data/`, `data/weather_daily_tmean.csv`
(HDD base 65°F), the committed `data/battery_dispatch_policies.json` (as the
cross-artifact assertion target), the committed `data/dsgs_vpp_backtest.json` (read-only;
its two union-scenario net-revenue points feed `tornado_battery.dsgs_excluded_note`'s
additive-dollar report, §3.19; not a tornado lever input, see §3.14/§3.19 below), and the
imported modules `behavior_rebuild.py`, `battery_dispatch_policies.py`, and `rates.py`,
plus cited external constants recorded with sources in
`research/extended-research-notes.md`: EIA California gasoline 12-month mean $4.65/gal,
FHWA Highway Statistics VM-1 on-road fleet economy 23.4 mpg, supercharger price estimate
$0.45/kWh (labeled estimate), SDG&E 2024 reliability report SAIDI figures, CPUC
D.24-05-028 / Resolution E-5355 (BSC $24.15/mo = $0.79343/day, matching `rates.py`
exactly). The DSGS/Tesla VPP program-terms figure ($150–350/season) is not an input here (issue
#10): the DSGS dollars come from `dsgs_vpp_backtest.py`'s committed backtest
(`_load_dsgs_backtest()`, fail-closed if the artifact or its expected keys are missing,
the same read-only convention `nem3_grandfathering.py`'s `load_nbt_2039_reference()` uses
for its own sibling artifact), and they enter only as an additive-dollar note (see
below).
All repo paths (`data/`, `private/1-raw-data/`) resolve against the repo root, found by
walking up from the CWD (then from the script's location), so the documented
`private/verify` copy-and-run sandbox needs no path edits.

**Fail-closed design (the part everything else depends on):**

- **Battery figures are computed at run time.** The script re-runs the dispatch
  engine itself (`bp.run_batt`/`bp.billed` from the imported `battery_dispatch_policies`
  module) for all three PW3 policies, plus the integrated post-behavior case (EV shift via
  `behavior_rebuild.shift_ev` first, then the price-aware battery, re-billed end-to-end),
  and asserts every result within ±$1.50 of the committed
  `battery_dispatch_policies.json` (`pw3.{evening,twowin,greedy,value}.save` and
  `post_behavior.mid.battery_marginal`). A mismatch aborts with "regenerate
  battery_dispatch_policies.json first"; the tornado and NBT sections are built only
  from those computed values.
- **Input validation fails closed:** empty/truncated SAM-8760 files, a gas/weather merge
  under 300 days, or a non-physical gas floor/heating split each abort the run.
- **Publication gate + atomic write:** before writing, all nine required output sections
  must exist (`ab205`, `electrification_dividend`, `away_days`, `supercharge_delta`,
  `weekend_sop`, `representative_year`, `gas_decomposition`, `nbt_2039`,
  `tornado_battery`), the dividend must be positive, `rates.py`'s BSC must equal the
  adopted $24.15/mo fixed charge, and each NBT battery marginal must be within sanity
  bounds of the NEM 2.0 marginal. The JSON is then written to a temp file and `os.replace`d
  into `data/extended_results.json`. The `CLAUDE.md` Commands
  regeneration gate re-runs the script and requires `git diff --exit-code` on the
  committed artifact.

**Outputs**
(`data/extended_results.json` keys): `ab205`, `electrification_dividend`, `away_days`,
`supercharge_delta`, `weekend_sop` (CLAUDE.md §1b compliant: weekend non-EV import in
hours ≥14 is physically moved into the same day's 0–14 super-off-peak intervals,
spread uniformly, and both the baseline and the shifted year are re-billed with
`rates.bill_nem`; half-shift $415/yr, full shift $829/yr),
`representative_year`, `gas_decomposition` (364-day
HDD regression: floor 0.376 therms/day → 137 therms/yr; slope 0.1812 therms/HDD → 206
therms/yr), `nbt_2039` (price-aware battery marginal $2,500–2,534/yr under 3–8¢ flat
exports vs $2,464 under NEM 2.0), and `tornado_battery` (payback swings: dispatch 2.5 yr >
install cost 2.0 > escalation 0.9 > EV-fix interaction 0.2 around the 5.9-yr base; the
install-cost lever swings an installed-price estimate, not a site quote).
**DSGS is not one of these levers** (issue #10): every other lever varies an annual input,
but the DSGS backtest is a partial-season observation (2025-07-24..2025-10-30 only), so
`BATT_COST / (G + dsgs_dollars)` would misrepresent four months of VPP revenue as a full
year's recurring figure, the payback-arithmetic problem CLAUDE.md §2 exists to catch. An
earlier version of this script computed a `dsgs_revenue` lever this way; it was removed rather than re-labeled, because a caveat does not repair payback arithmetic and CLAUDE.md leans toward removing a shaky calculation over defending it. `tornado_battery.dsgs_excluded_note` reports the backtested dollars
($138.52 at 20% reserve, primary; $197.70 at 0%-reserve sensitivity, both over the observed
2025-07-24..2025-10-30 window, not an annual figure; both read from
`data/dsgs_vpp_backtest.json` at runtime) as an additive amount on top of the arbitrage
payback above, once a full season is measured, and points to `per_aggregation_sensitivity`
for the range across individual aggregation schedules (see §3.19). Figures derived purely
from external estimates (outage-hour exposure) carry **estimated** pills in the report;
artifact-derived ones, including DSGS VPP revenue since issue #10, carry
**modeled**/**measured** per source. The report's "What to do Monday" appendix is
content-only: it cites §5/§6/§9/§13 figures and introduces no new artifacts.

### 3.15 `analysis/carbon_fullyear.py` — full-year CAISO carbon sampling (`data/carbon_fullyear_results.json`)

Upgrades the §13 carbon workup from 4 seasonal days (and this issue's own prior 28-day
sample) to the **full analysis year**: all 365 days from 2025-07-24 to 2026-07-23 were
fetched individually from CAISO's public per-day history endpoints,
`https://www.caiso.com/outlook/history/YYYYMMDD/co2.csv` (5-min CO₂ by source, mT/h) and
`.../demand.csv` (5-min CAISO demand, MW), by direct HTTP fetch; no proxy or allowlist
barrier was encountered fetching a full year in this environment. 364 of the 365 requests
came back usable and are cached individually in `private/1-raw-data/caiso_raw/`
(gitignored). Per covered day: hourly kg CO₂/MWh = 1000 × mean(total CO₂ mT/h, all sources
incl. imports) ÷ mean(CAISO demand MW). The one uncovered day is interpolated with that
month's hour-of-day mean of the covered days, then the per-date-per-hour intensity table
(`data/caiso_hourly_intensity.csv`, committed) is applied to the household's 15-minute
import/export data by date and hour.

**The one gap is a finding, not a fetch failure.** 2026-03-08 (the spring-forward DST date)
carries a row labeled 02:00 in CAISO's own raw CO₂ and demand files, but every 5-minute
value in that row is blank in both files (confirmed by inspecting the raw files
directly). The script's all-24-hours validity check refuses
to trust a day it cannot fully verify, so it drops the whole date rather than accepting
twenty-three good hours beside one bad one, and 2026-03-08 falls back to March's month-hour
mean like any other uncovered day. The fall-back date, 2025-11-02, needed no such fallback:
CAISO publishes a flat 24-hour grid for it, so the household's two real 1am quarter-hour
blocks both match against CAISO's single reported 1am value; this is an approximation, not
a second gap.

**Intensity-source resolution order (fail-closed, atomic).** The script resolves its
intensity input in this order: (1) the raw per-day CAISO cache
`private/1-raw-data/caiso_raw/` (gitignored local archive; the 4 legacy seasonal days are
reconstructed from `carbon_results.json` as before); (2) if the raw cache is absent, the
committed `data/caiso_hourly_intensity.csv`, which holds every covered day × 24 h and
is sufficient to recompute `carbon_fullyear_results.json` byte-identically (covered-day
arrays are canonicalized to the CSV's 0.1 kg/MWh resolution in both modes, so the two paths
produce the same artifacts). **Fail-closed:** if the available coverage (either source) has
fewer covered days than the committed results artifact records, the script aborts; a
truncated/empty aggregate CSV also aborts.
**Atomic dual-write:** all outputs are validated first, then the CSV and JSON are written
to temp files and `os.replace`d together; a failed run changes nothing on disk. All paths
resolve against the repo root (found by walking up from the CWD, then from the script), so
the `private/verify` sandbox pattern needs no path edits.

**Filling the day-cache (`analysis/fetch_caiso_days.py`).** The raw cache is private
scratch rebuilt from a public source: it holds nothing about the household, and the
committed `data/caiso_hourly_intensity.csv` is the published form of it. The fetcher
downloads one pair of files per calendar day from CAISO's "Today's Outlook" history,
`https://www.caiso.com/outlook/history/YYYYMMDD/co2.csv` and `.../demand.csv`, and stores
each response body byte for byte as `caiso_co2_YYYYMMDD.csv` and
`caiso_demand_YYYYMMDD.csv`. From the repository root:

```bash
./.venv/bin/python analysis/fetch_caiso_days.py START END              # YYYY-MM-DD, both inclusive
./.venv/bin/python analysis/fetch_caiso_days.py START --through-window
./.venv/bin/python analysis/test_fetch_caiso_days.py                    # its guard suite, no network
```

`--through-window` takes the end date from `analysis/model_window.py`. The request carries
the calendar date and a generic client name, with no credential, cookie or household value.
*File format.* Both files are CRLF text on a flat grid of 288 five-minute rows, 00:00 to
23:55 Pacific prevailing time. `co2.csv` has the columns `Time`, `Biogas CO2`,
`Biomass CO2`, `Natural Gas CO2`, `Coal CO2`, `Imports CO2`, `Geothermal CO2` (mT CO₂ per
hour). `demand.csv` has `Time`, `Day ahead forecast`, `Hour ahead forecast`,
`Current demand`, `Demand response` (MW) and one closing 00:00 row for the following
midnight. Neither file states its own date; the date is in the URL and the cache file name.
Daylight-saving days keep the 288-row grid: the spring-forward day carries a blank 02:00
hour in both files and is stored as published, and the fall-back day has a single 01:00
hour. *Guarantees.* A day that already has both files is skipped and never overwritten;
files are created by a no-clobber link from a temporary file, and both bodies are checked
in memory before either is written. A day is not stored when a response is missing (HTTP
404), empty, truncated, off the 288-row grid, non-numeric, redirected to another day,
last modified no later than its own date, or identical to a neighbouring cached day, or
when it has a blank interval outside the spring-forward 02:00 hour. Nothing is filled or
estimated, and the run exits 1 if any requested day is absent from the cache at the end.
*Politeness rule.* Requests are sequential, with a pause of at least one second before
each one (`--pause` raises it and cannot lower it), and a failed request is retried at
most twice with a longer pause.

**One coverage number.** `COVERAGE_MIN = 350` (of 365) is the single constant
that both gates the run (fewer than 350 covered days is a hard abort, even on a first-ever
run with no prior artifact to regress against; the missing dates are named individually)
and decides the `measured` label (≥350 covered days). Earlier drafts of
this script carried two different constants for those two decisions with no stated reason
for the gap. At 364/365 covered, this run
clears it by 14 days and is labeled `measured`.

**Headline outputs** (`data/carbon_fullyear_results.json`): import footprint 5,402.4 kg/yr;
export displacement 915.1 kg/yr; mistimed-EV shift +232.8 kg/yr (to overnight) vs −182.8
(to midday), gap 415.6 kg/yr; window means 270.1 / 109.1 / 158.4 kg/MWh (overnight 00–06 /
midday 10–14 / on-peak 16–21). Grid-average (not marginal) intensity; the dollar side of EV
retiming is unchanged (both destination windows are super-off-peak on EV-TOU-5).

**AC3 reproduction check (`test_carbon_fullyear.py::case_ac3_28day_reproduction_within_2pct`).**
Before the 28-day intensity source was retired in favor of the full 365-day raw cache, the
new source had to be shown to agree with the old one (CLAUDE.md §0 demands the measured
gap). For each of the 28 dates the old,
committed 28-day `data/caiso_hourly_intensity.csv` covered, the test recomputes hourly
kg/MWh from the fresh 365-day raw cache and compares hour-by-hour against the old snapshot
(embedded in the test so the check survives the file's shape changing to 365 days). Result:
overall mean absolute relative difference **0.039%**, worst date 2026-05-08 at **0.137%**,
both inside the test's 2% tolerance.

### 3.16 `analysis/battery_plan_matrix.py` — battery × plan matrix (`data/battery_plan_matrix.json`)

The regenerable basis of report §4. For the top-3 plans in `data/plan_results.csv`
(EV-TOU-5 plus the two nearest competitors, EV-TOU-2 and TOU-ELEC; CEA generation, no
relief credit), it bills the same 365 days without a battery and with the §3.13
price-aware 13.5 kWh / 11.5 kW PW3 dispatch (`run_batt` imported from
`battery_dispatch_policies.py`) under each plan's own rates. Rates are published
rate-table values (the `CLAUDE.md` §9 canonical-rates exception for cross-plan ranking),
and billing replicates `analyze_norelief.py` exactly (each 15-minute import priced at the
full rate, each 15-minute export credited at max(rate − NBC, 0), §3.1; BSC × 365;
holiday-as-weekend TOU assignment) so the no-battery column
ties out to the committed `data/plan_results.csv` (asserted in-script). All three plans
share the same 2026 three-period TOU windows, so a single dispatch trace is billed under
each plan. Results: EV-TOU-5 $4,882 → $2,424 (battery value **$2,458/yr**), EV-TOU-2
$5,843 → $4,084 ($1,759), TOU-ELEC $6,356 → $5,308 ($1,048); the battery is worth the most
on EV-TOU-5 among these three table-rate plans. The matrix tests only the three leaders
of the no-battery comparison; it does not rank the other plans with storage. The artifact also records a
`canonical_crosscheck_ev_tou_5` block ($4,901 no-battery / $2,464 battery value from
`battery_dispatch_policies.json`, asserted within $100). The two no-battery balances
differ by $19.65 ($4,901.38 against $4,881.73). The engines differ in more than one way:
the rate basis (published tables against bill-derived), the billing rule (each interval's
import and export priced as separate channels, against monthly net energy per TOU period),
and the NBC basis (inside the import rate and out of the export credit, against the
positive physical net of each interval). Both use the canonical holiday calendar
(`rates.period_at`, §6.5), so the calendar is not a cause. No run changes one input or
rule at a time, so the cause of the $19.65 is not determined. The bill-derived engine
prices only EV-TOU-5, the billed plan, so this
block checks the battery value of that one plan. It is not a second ranking of plans. Run from `private/verify` (repo root found by walking up); writes
`data/battery_plan_matrix.json` atomically.

**Two fields per bill (issue #177).** Every modeled total is written twice. The bare field
(`no_battery`, `with_battery`, `battery_value`, `package_bill`, `package_save`) is the
whole-dollar value the report's tables print. Its `_cents` twin (`no_battery_cents`,
`with_battery_cents`, `battery_value_cents`, `package_bill_cents`, `package_save_cents`) is
the same total in integer cents, and it is the field a consumer ranks or differences: the
report's §4 verdict, its row class, and the runner-up margin (`report_tokens._bpm_cheapest`,
`_bpm_rivals`) take which plan is cheapest off the cents, where a tie is two totals equal
to the cent (`_BPM_MATERIAL_USD`, one cent, the resolution a bill is settled in). The
whole-dollar cells used to be the only copy and the report ranked on them; two bills a few
cents apart round to the same dollar and read as a tie, and a battery that flips two plans
by cents leaves every dollar cell where it was. The sizes the verdict quotes still come
from the whole-dollar cells, so the heading, the table under it, §3's table and §0's
runner-up margin print one figure for one quantity. `battery_value_cents` and
`package_save_cents` are exact integer differences of the cents fields they come from;
their whole-dollar neighbours are rounded independently off the unrounded difference and
can sit a dollar from the cents' own rounding. `report_tokens` refuses a row whose dollar
cell is more than $0.50 from its cents twin, since the generator writes both from one bill
and a wider gap means a hand-edited or half-updated artifact. On this household the cents
are 488173 / 242419 (EV-TOU-5), 584296 / 408404 (EV-TOU-2), 635622 / 530793 (TOU-ELEC),
margins of hundreds of dollars, so the ranked verdict is the same as on the dollar cells.
The §4 table's rival-row order (`report_blocks._s4_battery_plan_rows`) and the §0 runner-up
pick read the cents too, and the #141 margin pins now read them: `test_report_consistency.py`
holds each plan's no-battery margin over the household's plan to `plan_results.csv` within
$2.01 (two of the generator's $1.00 tie-outs plus two cents roundings; it was $3.00 with the
whole-dollar cells), and `test_generate_report.py` holds a single level within $1.01.

**Mid package on every plan (`mid_package_on_plans`, issue #200).** The same artifact also
prices the report's mid package (EV shift scenario a, all sessions,
`behavior_rebuild.shift_ev`, first, then the 13.5 kWh published dispatch on the shifted
year) under each of the three plans, so a household whose ranking favors a plan other
than its current one can read what the package is worth on that plan. One integrated
pipeline per plan, re-billed end-to-end (`CLAUDE.md` §9's one-pipeline rule): shift, then
dispatch, then bill the whole modified year under the plan's own table rates. The shift is plan-independent for the same reason the single
dispatch trace is: `shift_ev` selects intervals by TOU period label only (on/off → SOP)
and all three plans share the 2026 three-period windows. **Baseline:** deltas against the
same plan's modeled no-package year (the `no_battery` column), published-table basis, one
rate vintage. Results (2,618 kWh moved): EV-TOU-5 $4,882 → $1,250 (package save
**$3,631/yr**), EV-TOU-2 $5,843 → $3,263 ($2,580), TOU-ELEC $6,356 → $4,856 ($1,501);
the package, like the bare battery, is worth the most on EV-TOU-5. A second fail-closed
crosscheck asserts the table-rate EV-TOU-5 package save against the canonical engine's
`post_behavior.mid.combined_save` ($3,600, bill-derived rates) within $100. The observed
difference between the two methods is $31 ($3,631 against $3,600). It is not attributed
to the rate basis alone: as in the battery crosscheck above, the two engines also bill
imports, exports and PCIA by different rules. `bill_plan()` prices each interval's import
and export as separate channels at table rates; PCIA and NBC sit inside the import rate,
and each exported kWh is credited at that rate less NBC, which keeps PCIA in the credit.
`rates.bill_nem` nets energy per month and TOU period, credits a net-negative period
without PCIA, and charges NBC on the positive physical net of each interval. No run changes one input or rule at a time, so no split
of the $31 between rates and billing rules is established. A dispatch
artifact with no `post_behavior.mid` block aborts the run. A household with no EV
(`household.has_ev` false) degenerates cleanly rather than refusing: `detect_sessions`
returns an EV-free year, `kwh_moved` records 0, and the package row equals the battery
row. Guarded end-to-end on the synthetic house by `test_battery_plan_matrix.py`, including
a mutation-grade negative that plants a divergent `post_behavior.mid` target and asserts
the generator aborts naming the mid-package crosscheck with nothing written.

### 3.17 `analysis/carbon_dispatch_tradeoff.py` — does cost-minimizing dispatch fight carbon-minimizing dispatch? (`data/carbon_dispatch_tradeoff.json`)

§3.15 established that the cheapest grid hours are also the dirtiest. This script asks the
question that observation implies but §3.13's dispatch comparison never answered: does the
battery's own cost-minimizing schedule make the household's grid CO₂ worse than not having a
battery at all, and what would fixing that cost in dollars?

**Three runs, one battery model.** All three share the exact constants `battery_dispatch_
policies.py` already uses (13.5 kWh usable, 11.5 kW, 90% round-trip efficiency), imported,
and the same billing engine (`rates.bill_nem` via `battery_
dispatch_policies.billed()`); the charge/discharge decision differs between them by design,
but that decision difference also changes how much load each policy serves (Run A cycles
4,958 kWh/yr against Run B's 2,394), so this does not isolate a pure objective effect at
matched utilization; see the throughput caveat below. Runs B and C carry their own copy of
`run_batt`'s ≥2.5 kW high-power exclusion, and gate it the same way: on
`behavior_rebuild.EV_ANALYSIS` (the intake flag `household.has_ev`, issue #246), so a
household with no EV has every off-peak import battery-servable in all three runs.

- **Run A (cost-minimizing).** Calls `battery_dispatch_policies.run_batt(...,
  bp.PUBLISHED_POLICY)` directly, unmodified, the same policy
  `data/battery_dispatch_policies.json`'s published `pw3` figure comes from. A cross-check inside the artifact asserts Run A's computed
  saving against that committed figure within $5.
- **Run B (carbon-minimizing, new).** Mirrors Run A's control structure with the TOU-period
  decision replaced by an intensity-based one: discharge when the measured per-interval grid
  intensity is above a threshold ("dirty"), grid-charge only when below it ("clean"). One
  deliberate narrowing: Run A's actual discharge window is
  the OR of an unconditional on-peak carve-out and a non-super-off-peak/low-kW clause, and a
  binary clean/dirty split has no analogue for the unconditional carve-out, so Run B omits it.
  Unlike Run A, Run B also declines to store solar surplus during a dirty hour and exports it
  instead: storing it forgoes that
  hour's own (large, dirty-hour) export credit for an uncertain future discharge credit, and
  after round-trip losses that trade is not guaranteed to pay off even though the later
  discharge is also, separately, classified dirty. Measured directly on the real committed
  year, 14.6% of solar-surplus intervals are themselves above the charge threshold. Run A has
  no analogue to this risk (price has no equivalent "forgone credit"
  failure mode). Run B also uses a separate, higher threshold for discharge than for charge:
  charging c kWh delivers only c·ETA² (~0.9, the round-trip efficiency) on later discharge, so
  a single shared threshold lets a near-threshold pair straddle the break-even line. Charging
  at 184 kg/MWh and discharging at 186 with a 185 threshold nets more emissions
  (186 < 184/0.9 = 204.4), even though each side individually passed its own dirty/clean test.
  The discharge threshold (charge threshold ÷ ETA² = 185.0 ÷ 0.9 = 205.6 kg/MWh here)
  guarantees every allowed charge/discharge combination is net non-negative for carbon,
  regardless of which specific charged kWh a pooled (non-FIFO) state of charge later delivers
  at which specific discharge, proved from the arithmetic in
  `test_carbon_dispatch_tradeoff.py`.
- **Run C (union/efficient, new).** Discharges whenever either Run A's or Run B's condition
  holds; grid-charges only when both cheap and clean hold. This isolates the
  conflicting hours (cheap-but-dirty, clean-but-expensive) from the hours both objectives
  would serve anyway.

**Run B's charge threshold is derived from Run A.** Its charge window is sized to the same
fraction of the year as Run A's non-super-off-peak discharge window, measured directly from
this household's own TOU assignment (`rates.period_at` via `behavior_rebuild.load()`),
so the comparison isolates *which* hours get served, not how many. Charge
threshold = the intensity value at that fraction's quantile of the year's per-interval
intensity array: 185.0 kg/MWh. Target clean/dirty split 46.74%/53.26%; achieved 46.75%/53.25%
(ties at the underlying data's 0.1 kg/MWh resolution keep the achieved split close to, not
exactly on, the target). The discharge threshold (185.0 ÷ 0.9 = 205.6 kg/MWh) is derived from
that charge threshold, not independently fit, so it carries no separate free parameter.

**Net, not gross, CO₂.** The three policies consume different amounts of exportable solar via
battery charging (Run A's own solar-charging displaces 832.2 kg/yr of exports, Run C's only
627.2), so ranking policies on gross import CO₂ alone drops that difference and can
invert which policy is cleaner for the atmosphere: on gross import alone Run C reads cleaner
than Run B (4,941.7 vs 4,979.2 kg, `policies.C_union.import_co2_kg` against
`policies.B_carbon_min.import_co2_kg`), but net accounting (import minus that policy's own
export-avoided) reverses it (`net_co2_kg` 4,314.6 against 4,243.1). Every comparison below is therefore
net; gross import and gross export-avoided are still reported per policy in the artifact as a
breakdown.

**Results** (all figures against the no-battery baseline: $4,901.38/yr, 4,487.2 kg net
CO₂/yr): Run A saves $2,464.25/yr but *raises* net CO₂ by 442.9 kg/yr above the baseline:
grid-charging during super-off-peak means charging during the year's dirtiest hours (270.1
kg/MWh overnight vs. 158.4 on-peak, §3.15's own window means). Run B avoids 244.1 kg/yr net
but keeps only $144.58 of the saving. Run C recovers $1,934.79/yr (79% of Run A's saving)
while still avoiding 172.7 kg/yr net, 71.4 kg/yr less than Run B, a small carbon
cost for capturing roughly 13.4 times more of the dollar saving. Run C is judged a
distinct third outcome by requiring both
its $ and its CO₂ to be within 2% of a policy's own figures to count as "not meaningfully
different": its bill sits 37.6% from Run B's, so the test fails against B even though its net
CO₂ now sits within 1.7% of Run B's own.

**Tradeoff figures.** Cost penalty of the clean policy (Run B's bill minus Run A's bill):
$2,319.67/yr. CO₂ penalty of the cheap policy (Run A's net CO₂ minus Run B's net CO₂): 687.0
kg/yr. Both are also expressed per kWh cycled (63.1¢/kWh and 0.187 kg/kWh respectively),
normalized by the mean of Run A's and Run B's own kWh cycled-through figures; the two
runs are different dispatch schedules with different total throughput, so no single run's
throughput is uniquely the right denominator. Because Run A and Run B are not throughput-matched (see
above), these $/kg figures describe these two specific heuristic policies as implemented, not
a bound on what a jointly re-optimized, throughput-matched carbon-vs-cost tradeoff would show.

**Average vs. marginal basis (GLOSSARY: average vs. marginal emissions rate).** Every CO₂
figure here, like §3.15's, values energy at grid-average intensity, the only figure CAISO's
public history endpoints support; they do not publish a marginal rate or per-hour
marginal-fuel identification. The direction of the difference (not quantified): marginal generation
is disproportionately gas overnight (where average intensity is already gas-heavy, so the
marginal-vs-average gap there may be small) and increasingly displaces cleaner marginal
resources at solar-heavy midday, so a marginal accounting would likely show an even larger
clean-midday-vs-dirty-overnight gap than the average-based figures above already show, the
same directional caveat §3.15 states for its own figures. Exports (including the export
reduction each policy's own solar-charging causes) are valued at the same average intensity
at the export hour, the identical "avoided emissions" convention §3.15 uses for its own
export-avoided figure.

**Inputs and provenance.** Intensity: the committed `data/caiso_hourly_intensity.csv`
(364/365 real days), read via `carbon_fullyear.build_covered_from_committed_csv()`; the raw CAISO day-cache is not touched by this script. The one uncovered
day (2026-03-08, §3.15) is filled by that month's hour-of-day mean, mirroring `carbon_
fullyear.py`'s own construction (not exposed there as a standalone function; the underlying
CSV reader is shared). Household side: private Green
Button 15-min data via `behavior_rebuild.load()`. Run from `private/verify` with `usage.csv`,
`behavior_rebuild.py`, `battery_dispatch_policies.py`, `carbon_fullyear.py` and `rates.py`
beside it; writes `data/carbon_dispatch_tradeoff.json`.

### 3.18 `analysis/nem3_grandfathering.py` — NEM 2.0 grandfathering value + battery-marginal reconciliation (`data/nem3_grandfathering.json`)

**Purpose.** Two related questions, both re-billed on the same measured 15-minute year:
what is this household's NEM 2.0 grandfathering actually worth against SDG&E's real Net
Billing Tariff (NBT, "Solar Billing Plan") export pricing (rather than the flat 3–8¢/kWh
assumption used elsewhere), and, added in a later phase, how does the price-aware
battery's own marginal value under that same real hourly schedule compare with
`extended_findings.py`'s existing flat-credit `nbt_2039` figures.

**Rate table (`data/nbt_export_rates_2026.csv`, public).** Built from SDG&E's own published
MIDAS export-pricing files (`--build-rates`, needs the private raw archive at
`private/1-raw-data/sdge_nbt_export_rates/`; the normal run needs only the committed CSV).
Two vintages are priced for TARIFF_YEAR = 2026 only: NBT26 (a 9-year *escalating* rate
schedule, of which only year 1/2026 is priced here) and NBT00 (no-lock, current-year-only),
found to be byte-identical in this one year (flagged in the script's own docstring, not
papered over). NBT26 locks a 9-year *schedule*, not a repeated snapshot: the raw NBT26 archive shows
rates escalating year over year (this household's own "Jan Weekend HS0" Generation rate:
$0.087115/kWh in 2026, $0.090474/kWh in 2027). This script prices only that schedule's first
year, as a like-for-like comparison against NBT00's own single-year guarantee, not a claim
about the full 9-year path. Because both vintages' year 1 coincide, the vintage component of
the grandfathering-value band has zero width for now (`vintage_band_usd_per_yr` in the
artifact); the published band is not zero-width, though, because it also carries the
generation-component sensitivity below.

**Export credit = SDG&E Delivery + Generation + a flat $0.01/kWh CEA "Solar Impact" bonus,
with the Generation component an unresolved ambiguity.** This household is on a CCA (Clean
Energy Alliance), and SDG&E's own export-pricing methodology page states its Generation
component is "applicable only to bundled customers", which excludes CCA customers. Against that, CEA's own "Solar
Impact" program page states, unhedged, that its export credit equals "the same export credit
pricing paid by SDG&E" plus the $0.01/kWh adder, with no component breakdown; no CEA document
spelling out a separate NBT-specific generation-credit rate was found. The script uses CEA's
direct statement as the primary assumption (the most specific evidence for what this
household's account receives) but publishes a Delivery-only alternative alongside
it (`generation_component_sensitivity` in the artifact) so the reader sees the range this
ambiguity creates before settlement: $2,106.33/yr (primary) vs $2,458.39/yr
(Delivery-only). Each is a difference between two modeled annual totals with no annual
settlement applied, so neither is a payable-bill difference. Removing the
Generation credit raises the NBT bill and widens the grandfathering value, so the primary
figure is the more conservative (lower) of the two. Import side stays gross-billed at
`rates.allin()` (no monthly netting), the same assumption `extended_findings.py`'s own
`bill_flat_export()` already uses for its flat-credit NBT proxy.

**What the published range is, and what it is not.** The artifact labels the quantity
(`quantity_label`): a pre-settlement scenario value, the difference between two modeled
annual totals that use different billing methods. The NBT total charges the year's gross
imports at the all-in import rate (`rates.allin()`), adds fixed charges and subtracts the
year's export credits. The NEM 2.0 total (`rates.bill_nem()`) nets imports against exports
within each month and TOU period and prices each net quantity: a net import at the energy
rate, a net export at the credit rate. It adds fixed charges and a non-bypassable charge
on positive interval net imports. `settlement_modeled` is false and `settled_value` is
`not_determined`.
`settlement_not_modeled` lists the four mechanics the script does not apply: a credit bank
carried between months or years, forfeiture of unused credits at true-up, a minimum-bill
or fixed-charge floor on a credit balance, and net surplus compensation at annual
settlement. The range is therefore not a payable-bill difference.

The range $2,106.33 to $2,458.39 has one source (`range_sources_count` 1,
`range_source`): whether the export credit includes SDG&E's bundled Generation component.
Its width is `range_width_usd_per_yr` $352.06, equal to
`generation_component_export_credit_usd_per_yr`, the Generation-component credit on this
household's exports. The two vintages add no width in this tariff year, and the script
varies no other input. The range is a two-point sensitivity on one assumption, not an
uncertainty interval.

**Grandfathering result.** NEM 2.0 modeled annual balance before settlement $4,901.38/yr
vs the NBT counterfactual balance $7,007.70/yr (both vintages) → **$2,106.33/yr**
grandfathering value, a difference between two balances before settlement and not a
payable-bill difference (computed from the
full-precision balances before rounding either total to display precision; subtracting
the two rounded totals shown here gives $2,106.32, one cent off, and the artifact's own stored
value, rounded once at the end, is the correct one), kWh-weighted realized
export credit ~4.7¢/kWh (this household's exports concentrate at midday, exactly where the
real hourly schedule is cheapest). Same order of magnitude as the retired flat-cent bracket
in `data/extra_results.json → nbt.gf_value` ($1,772–2,268/yr, issue #34, not touched by this
script).

**Battery-marginal reconciliation vs `extended_findings.py`'s `nbt_2039` (issue #9 AC6).**
`extended_findings.py`'s `nbt_2039` block prices the price-aware battery's marginal bill
savings (no-battery bill minus with-battery bill, `bp.run_batt(d, imp0, gen0, 13.5,
bp.PUBLISHED_POLICY, charge_kw=bp.CHARGE_KW)`) under three flat export-credit assumptions:
$2,534/yr at 3¢, $2,520/yr at 5¢, $2,500/yr at 8¢, against $2,464/yr under NEM 2.0 today. This script adds the same marginal
priced against the real hourly NBT schedule for TARIFF_YEAR = 2026 only (a snapshot, not a
projection to 2039 or any other future year: NBT26's
own 9-year schedule escalates, and 2039 is 13 years beyond even that lock period), reusing
the identical `bp.run_batt` dispatch (so only the export-pricing assumption differs) and
billing both the no-battery and with-battery series through
its own `bill_nbt()`. Result: **$2,517.25/yr** for both vintages (NBT26/NBT00 year-1 figures
again coincide), **+$53.25** above the NEM 2.0 figure (consistent with the nbt_2039
finding that the battery is worth more once exports price at NBT rather than near-retail), and
inside the existing flat 3–8¢ bracket ($2,500–2,534/yr), within $2.75 of the 5¢
figure (vs −$16.75 from the 3¢ figure and +$17.25 from the 8¢ figure). The
disagreement is stated for each reference point in the artifact
(`battery_marginal_reconciliation_vs_nbt_2039 → disagreement_vs_reference`): for this
household's measured export shape, the real hourly schedule lands
close to the middle of the flat-cent bracket that was meant as a placeholder for it, so
the two methods corroborate each other at today's rates. `extended_
findings.py` and its `nbt_2039` figures are read-only from this script's perspective
(`json.load`); issue #34 owns any future change to that generator.

**Fail-closed design.** `load_rate_table()` and `bill_nbt()` abort (`SystemExit`) on any
(month, day-type, hour) bucket the household's data touches that the committed rate table
does not cover. `load_nbt_2039_reference()` similarly
aborts if `data/extended_results.json` or its `nbt_2039` section (or one of its 3c/5c/8c
buckets) is missing; a stale or absent reference must not be treated as "nothing to
reconcile against." The CSV and JSON outputs are both written to temp files and `os.replace`d,
so a partial/failed run changes neither.

**Inputs and provenance.** `usage.csv` (Green Button) via `behavior_rebuild.load()`, the
committed `data/nbt_export_rates_2026.csv`, `data/electric_bill_summary.csv` (actual-billed
anchor, context only), `data/extended_results.json` (the `nbt_2039` reference, read-only),
and the imported `battery_dispatch_policies` module (`bp.run_batt`). Run
from `private/verify` with `usage.csv`, `behavior_rebuild.py`, `battery_dispatch_policies.py`
and `rates.py` beside it; writes `data/nem3_grandfathering.json`.

### 3.19 `analysis/dsgs_vpp_backtest.py` — DSGS VPP revenue backtest against the real 2025 event calendar (`data/dsgs_vpp_backtest.json`, `data/dsgs_event_calendar_2025.csv`)

**Purpose (issue #10).** §6's DSGS revenue figure used to be a program-terms extrapolation
("estimated · program terms cited", ~$150–350/season from Tesla's own marketing). This
script replaces it with a backtest: the real 2025 DSGS Option 3 event calendar, replayed
against this household's own measured 15-minute load and solar, for a hypothetical
Powerwall 3 (this household owns no battery today). Every figure in the artifact is
labeled hypothetical for that reason. `run_batt_vpp` carries its own copy of `run_batt`'s
≥2.5 kW high-power exclusion and gates it on the same intake flag
(`behavior_rebuild.EV_ANALYSIS`, `household.has_ev`, issue #246), which is what keeps its
empty-calendar byte-identity to `run_batt` true on a household with no EV as well.

**Source data.** California Energy Commission docket 22-RENEW-01: TN 269155 (filed
2026-03-12, "Anonymized Data - Staff Analysis of the DSGS 2025 Program Performance",
`private/1-raw-data/dsgs_events/dsgs_2025_performance.xlsx`: Data Dictionary, Monthly
Aggregation Dataset, and a 361,008-row Hourly Discharge Dataset covering the full May–Oct
2025 season) and TN 266629 (filed 2025-10-16, "Staff Analysis of the DSGS Program 2024
Performance Data", pages 10/20/23, for the second program year's event list). Public CEC
policy data, not personal to this household; same commit reasoning as §3.18's rate table.

**Finding: no real 2025 emergency dispatches.** The Data Dictionary states outright
that the "Capacity" (LMP-triggered) and "Energy-Only" (day-of EEA) event types had zero
occurrences in 2025; every event hour that season is "Test Capacity" or "Test
Non-Capacity", a mandatory monthly test. Confirmed
independently against the raw 361,008-row dataset.

**Ambiguities, and how each was checked:**
- **UDC identity.** The file anonymizes utilities as "UDC 1"–"UDC 4"; UDC2 is inferred as
  SDG&E by 2025 enrollment scale (82,776 site-months, third largest, plausible for SDG&E's
  smaller territory) and cross-checked against TN 266629's 2024 analysis, which uses real
  utility names and shows the same relative ordering (PG&E > SCE > SDG&E > LADWP) one year
  earlier. This corroborates the inference; the anonymized file cannot prove it.
- **Aggregation union, an upper-bound scenario, not the headline.** Restricted to
  UDC2 × Residential × Stationary × 2-hour resource duration (the category matching a
  residential Powerwall-class battery), ~14 distinct anonymized aggregations each run their
  own monthly test on their own schedule; a real household sees only one aggregation's
  hours. The committed calendar uses the union of all distinct (date,
  hour) event slots across that category (68 slots; 16 with aggregations disagreeing on
  event type, resolved by majority vote, ties toward "Test Capacity"); this is deliberately
  inclusive, so it overstates event frequency rather than guessing at one arbitrary
  aggregation's schedule. Because a real household belongs to exactly one aggregation,
  `per_aggregation_sensitivity()` independently re-runs the same backtest against each of
  the 14 individual aggregations' own calendars and reports the resulting range (see
  "Revenue, net" below); the union-based gross/net/kWh/miss-rate figures are labeled as
  that range's inclusive upper-bound scenario.
- **Payment-rate source.** Primary: empirical, each month's "Monthly Capacity Payment ($)"
  ÷ "Demonstrated Capacity (MW)" across UDC2/Residential/2-hr rows with positive
  demonstrated capacity, essentially constant within a month (<0.03% relative spread).
  Tesla's $150–350/season program-terms figure is kept only as an order-of-magnitude sanity
  check (same commit as §6's retired framing).
- **Event-hour-only reserve floor (issue #10).** No numeric reserve fraction exists anywhere
  in this repo (checked against `battery_backup_sims.py` and `extended_findings.py`), and the
  outage-endurance sims assume the opposite convention (a full battery
  at outage start, no reserve withheld). `BACKUP_RESERVE_FRAC = 0.20` here is therefore an
  assumed, uncited operating parameter, with a 0%-reserve sensitivity computed alongside it
  so the report can see how much the assumption matters. It is enforced only during a
  declared DSGS event hour (both the ordinary and event-forced discharge are capped against
  it then; see Dispatch model below), not as a continuously held standing backup-reserve
  setting: ordinary, non-VPP arbitrage in the hours before an event is unaffected, so a real
  Powerwall's own always-on reserve setting would leave less charge available by
  the time a declared event starts than this event-hour-only figure implies. The event-only
  scoping was chosen over a standing floor because it matches the issue's own
  framing ("a backup reserve reduces dispatchable capacity DURING events"), keeps the tested
  empty-event-set byte-identity guarantee to `battery_dispatch_policies.run_batt` intact
  (which a standing floor would break), and adds no new constraint
  on the household's own everyday no-VPP arbitrage. Every mention of this parameter, in
  the artifact's `backup_reserve_caveat`/`miss_rate.note` fields, this document, and
  `index.html`, is labeled "event-hour-only" for this reason.
- **2026-season enrollment eligibility (issue #10).** Olivine's FAQ paraphrase,
  "participation in the 2026 season is limited to storage VPP aggregators that participated
  in October 2025", is an aggregator-level restriction, not a household-level bar. The
  authoritative source (CEC DSGS Program Guidelines, Fifth Edition, TN 269649, Section
  II.C.1 + Appendix A) freezes which aggregators may receive 2026 funding at all, not whether
  a new household's battery can join an aggregator that already qualifies. What the
  Guidelines do additionally establish (Appendix A): each qualifying aggregator's total 2026
  compensation is capped at its own October-2025 pro-rata share of program funds, so
  enrolling new sites does not increase what the aggregator gets paid, an economic
  disincentive rather than a rule against it. Whether a specific aggregator (Tesla is a
  listed Option 3 provider generally) both participated in October 2025 and would accept a
  new residential site under that funding cap is **not determined** from the public,
  anonymized CEC data; this dataset cannot identify which real aggregator this household's
  utility corresponds to. An earlier reading of the FAQ as a household-level bar ("could not
  join at all") was wrong and is retracted in the artifact, §6, and GLOSSARY.md.
- **Grandfathering interaction, searched and nothing found.** The issue asks separately
  whether DSGS enrollment (distinct from mere battery ownership) affects NEM 2.0
  grandfathering. Searched the authoritative source directly: the CEC's DSGS Program
  Guidelines, Fifth Edition (89 pages, TN 269649): zero occurrences of "net energy
  metering", "net billing", "NBT", or "grandfath"; its 4 "NEM" hits are all the unrelated
  term "VNEM" (Virtual Net Energy Metering, a multi-tenant billing arrangement). Olivine's
  FAQ has no NEM mention either. That is a searched absence in the program documents. It
  is not an assurance from the tariff or the utility that enrollment leaves NEM status
  unchanged. The NEM-ST tariff governs legacy treatment, and
  `grandfathering_interaction_finding` keeps four cases apart
  (`research/sb868-portable-solar-storage.md` §4): (a) program enrollment of installed
  equipment, where an effect is neither established nor ruled out; (b) added generation
  under Special Condition 9(b), where this household's remaining headroom and the
  consequence of exceeding the limit are not determined
  (`data/marginal_capacity_value.json` `verdict_check`); (c) a separately interconnected
  system, where the applicable tariff depends on the proposed connection and is not
  determined; (d) a storage-only addition, where Special Condition 9(d) preserves the
  remaining legacy period, except that specified SGIP reservations accepted on or after
  June 4, 2024 require transition to NBT. The household owns no battery, so (d) describes
  a hypothetical purchase.

**Dispatch model.** `run_batt_vpp()` mirrors `battery_dispatch_policies.run_batt()`'s
PUBLISHED policy for non-event intervals — it gates its own charging on that policy's own
`value_charge_gate()` masks rather than a fourth copy of the rule (issue #240), and
`test_dsgs_vpp_backtest.py` asserts the two series agree interval by interval to 1e-9 kWh
against an empty event set (not to the bit: the published policy meters a discharge out of
a lot ledger, so the same energy is summed in a different order) and, only during a real 2025 DSGS event hour
inside this household's measured window, forces discharge up to the greater of the
household's own load and its remaining headroom above the reserve floor and the 11.5 kW
power cap, the behavior a revenue-maximizing VPP aggregator commands. An event
hour where SOC is already at or below the reserve floor is a miss (SOC-constrained and
counted). The reserve floor binds on the whole event hour, not just the
event-forced increment: the ordinary/BAU-equivalent arbitrage discharge is also capped at
the reserve floor during a declared event hour. A regression test with real,
non-zero house load covers this (the zero-load fixtures used elsewhere never exercise the
ordinary branch during an event hour); without the cap the ordinary branch drew through
the floor in 38 of 46 in-window event hours.

**No charging from solar surplus during a declared event hour (issue #10).** The
export-charging branch is skipped whenever `is_event[i]` is true, regardless of
`disch_win`/`imp[i]` (`and not is_event[i]` in its condition). Without the guard the
battery could charge from solar surplus and discharge that same energy again via the
event-forcing block in the same interval, round-tripping solar that would have exported
directly anyway (at an `ETA` round-trip loss) while crediting the full amount as
"event_discharge"; on the real 2025 backtest that touched 12 intervals. Solar surplus
during an event hour passes straight through to export, and the event-forcing block still
maximizes discharge from whatever SOC already exists. Covered by a regression test
(`case_solar_surplus_during_an_event_hour_does_not_round_trip_through_the_battery`) built
on the same three-prior-hours-of-real-load fixture as the reserve-floor regression above,
with a solar surplus and zero concurrent consumption declared during the event hour.

**Revenue, net — union-calendar scenario (upper bound, not the headline).** Gross = the
empirical $/kW-month rate × this household's monthly LMP-weighted demonstrated capacity
(Test Capacity hours only, per the Data Dictionary's own rule; demonstrated capacity nets
a prescriptive baseline derived the same empirical way, ~10.8% of nameplate), summed over
the participation months inside the measured window that are not excluded as partial
(see below), over the observed 2025-07-24..2025-10-30 window (not an annual figure):
**$127.26**. Opportunity cost is computed: `rates.bill_nem` re-billed for
the full measured window with vs without the VPP dispatch modification (the same
"re-bill the modified year" technique the rest of this repo's battery/behavior work uses,
CLAUDE.md §1b), from a dispatch run that excludes any partial month's
event-forcing (see "Partial calendar months" below). It came
out small and slightly negative (**−$11.26**): DSGS event hours fall inside 4–9pm on-peak,
already this household's highest-value discharge window under ordinary price-aware
dispatch, so the extra forced export there mostly draws down SOC that would otherwise have
been used in cheaper off-peak/super-off-peak hours (refilled overnight anyway) rather than
costing expensive on-peak service later, a NEM-netting effect specific to
this household's usage pattern. Net = **$138.52** at the 20% reserve
(primary); a 0%-reserve sensitivity gives $186.56 gross, −$11.14 opportunity cost,
**$197.70** net. AC4's kWh figure: **181.12 kWh** delivered across the 46 in-window event
hours at 20% reserve (240.04 kWh at 0% reserve), `revenue.<scenario>.total_discharge_kwh`
in the artifact (from the full event set, including any partial month, since AC2 requires
every in-window event replayed), event-forced discharge (which `run_batt_vpp` routes
entirely to export) plus any concurrent ordinary/BAU discharge that hour, matching the
CEC's own Net Discharge crediting basis rather than a narrower grid-export-only figure (see
the artifact's `total_discharge_kwh_note`). Earlier versions overstated the delivered kWh,
the gross revenue and the net revenue: they round-tripped solar surplus through the battery
during event hours, priced July's partial month at the full rate, and let July's dispatch
effect into the opportunity cost (each corrected as described above and below). Miss rate:
24 of 46 in-window event hours (52.2%) at 20% reserve vs 17 of 46 (37.0%) at 0% reserve,
the expected direction (the tighter reserve leaves less headroom for both ordinary and
event-forced discharge, so more hours fall short of the 1 kWh miss threshold; see the
artifact's `miss_rate.note`). Miss rate is unaffected by the partial-month exclusion:
it measures whether the battery could serve an event hour that exists, a
question the July in-window hours can still answer even though their revenue cannot be
validly priced.

**Partial calendar months are priced as $0.** DSGS's own "Monthly DC" (Demonstrated
Capacity) is defined as an
LMP-weighted average over all of an aggregation's event hours in a calendar month. July
2025 has event hours on both sides of this household's measured-window boundary (one
pre-window test, 2025-07-22, and three in-window tests, 2025-07-29..31), so the
household's own measured load exists for only 6 of July's 8 real event hours. Pricing
that incomplete 6-hour subset at July's full published $/kW-month rate would misrepresent
a partial month as a complete settlement (July's in-window-only
demonstrated capacity, priced at the full rate, would contribute $31.27 to gross
revenue). Any month with
event hours on both sides of the window boundary is therefore excluded from
`monthly_gross_usd`/net revenue
entirely, in both reserve scenarios and in `per_aggregation_sensitivity` (each
aggregation's own calendar is checked independently, since a different aggregation's July
schedule could in principle be entirely in- or out-of-window). July's in-window hours
still appear in `hour_detail` and count toward the miss rate; that dispatch simulation is
unaffected, only the monthly capacity payment is invalid for the incomplete month. Which
month(s) were excluded, and why, is disclosed in the artifact's `partial_months_note`.

The opportunity cost follows the same rule. A second dispatch run
(`event_set_priced`, excluding any partial month) is used exclusively for the opportunity
cost feeding `net_revenue`/`net_revenue0`, while the full event set (including July) is
still used for `hour_detail`/`miss_rate`/`total_discharge_kwh`: AC2 requires every
in-window event to be replayed, and that requirement and the revenue-consistency
requirement pull in different directions unless the two are computed separately. Without
the split, July's bill effect stayed inside the opportunity cost after July's revenue was
zeroed, overstating net revenue.

**Revenue, net — per-individual-aggregation range (the real range a household could see).**
`per_aggregation_sensitivity()` isolates each of the 14 individual aggregations in the
UDC2/Residential/Stationary/2-hour category (grouping the same Hourly Discharge Dataset
rows by "Aggregation Identifier (anonymized)" instead of unioning them) and re-runs the
identical `backtest()` pipeline against each one's own calendar, at the same 20% reserve.
Across all 14, over the same observed 2025-07-24..2025-10-30 window: **net revenue
$96.99–$213.19**, **miss rate 50.0%–60.0%**; this is
the range a real single-aggregation household could have earned. The union
figure above sits inside this range rather than bounding it from above (a household
on a smaller, better-timed aggregation calendar can net more than the union: fewer event
hours can mean less opportunity cost without proportionally less demonstrated capacity).
Committed in the artifact's `per_aggregation_sensitivity` field (`net_usd_min/max`,
`miss_rate_min/max`, and the full 14-row `per_aggregation` breakdown).

**This is the one block in the artifact that is not recomputed on every run, and it says
so (issue #240).** Recomputing it needs the private raw CEC per-aggregation event file
(`private/1-raw-data/dsgs_events/dsgs_2025_performance.xlsx`). When that file is present,
`per_aggregation_sensitivity()` recomputes the range on
`battery_dispatch_policies.PUBLISHED_POLICY` and stamps it `dispatch_policy: <that
policy>`, `recomputed: true`. When it is absent — the normal case for CI, a fresh clone,
and every checkout here today — `per_aggregation_sensitivity_or_preserved()` carries the
committed block forward verbatim rather than overwriting real evidence with a placeholder,
and `_stamp_preserved()` marks it: `recomputed: false`, a `recomputed_reason` naming the
missing file, `published_dispatch_policy`, and `dispatch_policy_matches_published`. Where
the two disagree it adds a `dispatch_policy_warning` naming both. The stamp never guesses:
a block committed before the field existed gets `dispatch_policy: "not recorded: ..."`
instead of an invented policy, and re-stamping an already-stamped block is idempotent, so
the artifact stays byte-reproducible on every archive-less regeneration.

**As committed today, that range is the `"greedy"` (unconditional-charge) dispatch's, while
every other figure in the artifact is the published `"value"` dispatch's.** The raw event
file is in no checkout available here, so the range cannot be brought onto the published
dispatch until it is re-staged; the artifact's own `dispatch_policy_warning` says this, and
report §6, §0, §7 and GLOSSARY.md label the published $97–$213 range accordingly. The one
`dispatch_policy: "greedy"` value in the committed block is a one-time provenance backfill:
the block is byte-identical at `bed2520` (before the adoption) and `dd52fba` (after), so it
demonstrably predates the published policy, and seeding that fact once is what lets
`_stamp_preserved()` carry it forward. `test_dsgs_vpp_backtest.py` covers all of this
(`case_archive_less_path_stamps_the_carried_forward_block`,
`case_the_stamp_guard_fails_on_the_unstamped_return_it_replaced`,
`case_committed_artifact_carries_the_dispatch_provenance`).

**Coverage gaps: this is a partial season, not a complete
one.** This household's measured window starts 2025-07-24, so 22 May–July 2025 event
hours are outside it and get zero revenue attributed (a data-availability gap, not
extrapolated). Every gross/net/kWh/miss-rate figure above therefore covers only
2025-07-24 through 2025-10-30, roughly the back two-thirds of the May–October 2025 season,
not a complete season and not an annualized figure, as stated in the artifact's
`partial_season_caveat` field. A full season would very likely earn more (it only adds
event hours relative to the partial figure here), but a full-season or annual revenue
figure is **not determined**: it is not extrapolated from the partial figure, because no
measured load exists for the missing May–July hours in any year this household has been
metered. Per CLAUDE.md §2's payback standard, this figure is therefore never
combined with a full year of arbitrage savings to produce a payback-year claim;
`extended_findings.py`'s `tornado_battery.dsgs_excluded_note` (§3.14) reports it only as
an additive dollar amount on top of the arbitrage payback, once a full season is measured.
The 2026 DSGS season's tail overlaps the window,
but the CEC had not published 2026 performance data as of this run (2025's data itself was
not filed until March 2026), so it also gets zero revenue attributed.
The 2024 event list from TN 266629 (three statewide 2-hour events on 2024-07-10,
2024-09-04, 2024-09-05, plus an aggregate 26 event-hours/16 days) satisfies the
second-program-year requirement but contributes no revenue either way: it predates this
household's measured window regardless of whether a rate could be found for it, and in
fact no 2024 per-event payment rate is published (TN 266629 states the rate "varies by
month" without printing the figures), so the 2024 rate is **not determined**.

**Reconciliation with §6.** The retired estimate's $150–350/season range and this
backtest's $127.26 gross for the ~3 in-window, fully-priced participation months (August,
September, October; July is excluded as a partial month, above) are the same order of
magnitude (a partial season at the program-terms rate), the sanity check the module's
own docstring sets out to perform. `extended_findings.py`'s `tornado_battery` does not
turn this into a payback-year figure (§3.14):
`dsgs_excluded_note` reads this artifact's two union-scenario net-revenue figures
read-only ($138.52 primary, $197.70 0%-reserve sensitivity, both over the observed
2025-07-24..2025-10-30 window) and reports them as an
additive dollar amount on top of the arbitrage-only `base_payback_yr` (5.9 yr). Across the
14 individual aggregation schedules
(`per_aggregation_sensitivity`), the additive DSGS dollars run $96.99–$213.19 over that
same window, the
range a real single-aggregation household could see on top of its own arbitrage payback.

**Event-aware SOC pre-staging, an additive sensitivity (issue #53).**
`run_batt_vpp()` above dispatches reactively: it only changes behavior once `is_event[i]`
is true for the current interval, with no advance knowledge of an upcoming scheduled event.
But DSGS's monthly "Test Capacity"/"Test Non-Capacity" tests are scheduled in advance
(`data/dsgs_event_calendar_2025.csv` exists as committed data for that reason), and
this section's own earlier finding (2025 had zero real emergency dispatches) means every
real 2025 event this household could have seen was one of these calendar-published monthly
tests. Since DSGS capacity payments are based on demonstrated performance
during the test, a revenue-motivated household has a financial incentive
to plan around a known calendar rather than dispatch reactively and hope enough charge is
left. Modeling it is a pure dispatch-logic question over data
this script already reads (`event_set`, built from the same committed calendar above), and
how much foresight matters is itself a finding for the report whichever way the delta
cuts.

**What "known in advance" is confirmed to mean (issue #53).** This household's own DSGS
category is Option 3, Storage VPP (the module docstring's UDC2/Residential/Stationary/2-hr
filter). The CEC's own published DSGS Option 3 program FAQ (`dsgs.olivineinc.com/faq/`,
checked 2026-08) states: "VPP aggregators must notify the CEC of planned test events no
later than 3:00 p.m. on the day preceding the planned test event", so the aggregator itself
has at least day-ahead knowledge of its own scheduled test (it is the one scheduling it).
That same source does not document whether, or how far ahead, an individual enrolled
customer is notified by their aggregator. Same-day household-level awareness, the
assumption this sensitivity models, is therefore a modeled assumption resting on a
confirmed fact one link up the chain (the aggregator knows), not a confirmed notice chain
reaching the household. That is a weaker claim than "the household is scheduled in
advance" read as a household-level fact.

**The rule.** All 34 distinct 2025 event
dates have their 1–2 event hours entirely within `hour_end` 17–21 (`floor_hour` 16–20),
inside `run_batt_vpp()`'s own `disch_win` window (`16 <= h < 21`), the same window
the reactive path already treats as ordinary peak-arbitrage-discharge territory. So on an
event day, the reactive dispatch can spend SOC on ordinary bill-arbitrage discharge in the
peak hours strictly before that day's event hour(s) arrive, potentially leaving less SOC
available once the event-forcing block tries to maximize demonstrated capacity. The rule:
on any calendar date with at least one hour in `event_set`, suppress the ordinary
`disch_win`-triggered arbitrage-discharge branch (only that branch, never the
event-forcing block) for hours on that date strictly before the date's first event hour.
From the first event hour onward (including the event hour itself), dispatch is
unchanged from the reactive path; a date with no event in `event_set` is
unaffected. No multi-day lookahead is implemented or needed: the issue's own framing, and
the calendar's own same-day shape, are both about a known same-day test, not
a household planning multiple days ahead.

Mechanically, a new `run_batt_vpp(..., prestage=False)` keyword (default `False`,
preserving every existing call site and the tested empty-event-set byte-identity guarantee
to `battery_dispatch_policies.run_batt` exactly) gates only the `disch_win` branch's own
activation via a separate `disch_win_active` flag; the solar-surplus charge branch's
condition still reads the true, unsuppressed `disch_win`, so a suppressed interval with
house import and no solar surplus simply takes no dispatch action at all that interval
(the household pays ordinary retail import price, same as if it had no battery for it).
`backtest()` calls `run_batt_vpp(..., prestage=True)` a second time, alongside the existing
reactive calls, at the same primary 20% reserve and the same
priced-months-only opportunity-cost split already used for the reactive figures, and embeds
the result in a new, additive `prestaged_sensitivity` field; every existing `revenue`/
`miss_rate`/`hour_detail` key is untouched (a fresh `backtest()` run reproduces
`data/dsgs_vpp_backtest.json`'s pre-existing `reserve_20pct`/`reserve_0pct_sensitivity`/
`hour_detail` sections byte-for-byte, `case_prestaging_leaves_committed_reactive_figures_
untouched`).

**The delta vs. reactive: foresight shows up as more revenue per served hour, not as fewer
misses.** Over this household's
real 2025 event calendar and measured load, pre-staging raises net revenue from $138.52 to
**$169.79** (+$31.27, +22.6%) and gross revenue from $127.26 to $176.96 (+$49.70), with
opportunity cost moving from −$11.26 to **$7.17** (pre-staging trades away some
off-peak-hour arbitrage savings the reactive path was capturing, and that giveback now
outweighs the bill impact of the extra event-hour export instead of very nearly cancelling
against it). Total delivered
discharge across the 46 in-window event hours rises from 181.12 kWh to 235.65 kWh
(+54.53 kWh, +30.1%). The miss rate, by contrast, moves only marginally: 23 of 46 misses
(50.0%) vs the reactive path's 24 of 46 (52.2%), a single additional event hour served.
The mechanism: pre-staging can only ever leave SOC
entering an event hour greater than or equal to the reactive path's SOC at that same
moment (proved by induction over the shared, monotone-nondecreasing charge/discharge
update rule both paths use, and confirmed empirically: the pre-staged miss count never
exceeds the reactive miss count on this dataset, `case_prestaged_sensitivity_is_additive_
and_internally_consistent`), so it mostly helps event hours that were already delivering
some demonstrated capacity deliver more of it, rather than converting a fully
SOC-exhausted miss into a hit. See the artifact's own
`prestaged_sensitivity.delta_vs_reactive.note` for the same figures in narrative form.
These figures are **modeled**, not measured: this household owns no battery today, so no
real pre-staging behavior was ever observed; it is an
alternative dispatch policy replayed against the same real load/calendar the reactive
backtest already uses.

**These are union-calendar figures (issue #53). A real household would not have this
foreknowledge, but that does not make $169.79/+22.6% a ceiling on realizable benefit.** A
single real household belongs to exactly one aggregation and knows only that aggregation's
own test calendar, never the union of all ~14 aggregations' combined schedules this figure
assumes foreknowledge of. The union calendar, though, is an inclusive upper bound on event
frequency only (more candidate event hours than any real household saw), not on the
resulting dollar economics. Pre-staging trades event-hour revenue against forgone off-peak
arbitrage, a trade-off not proven monotonic in event count, and the reactive figures
elsewhere in this section already show the union total can land inside the
per-aggregation range rather than above every member of it; a smaller, more selectively
timed real calendar is not guaranteed to earn less. `per_aggregation_sensitivity()`
also computes a `prestaged_net_usd_min`/`_max` range per aggregation, scoped to that
aggregation's own calendar only, mirroring how the reactive headline's own
realizable range works. That range needs the private raw CEC archive to
(re)compute, which was not available when this sensitivity was added, so the committed
artifact's `per_aggregation_sensitivity` section still predates it (flagged
there via `prestaged_range_pending_archive_regeneration`). Until a future run with the
archive present recomputes it, read the $169.79/+22.6% figure as one scenario
computed from an inclusive event-frequency assumption, not as a bound in either direction
on what a real single-aggregation household would have earned.

**Fail-closed design.** Every ambiguity above is asserted in
`test_dsgs_vpp_backtest.py`. The event calendar and results JSON are
each written to a temp file and `os.replace`d, so a partial/failed run changes neither.
`--build-calendar` (rebuilding `data/dsgs_event_calendar_2025.csv` from the raw archive)
is a separate, explicit flag from the normal run (which reads the committed CSV); the
raw `.xlsx` is not required for a normal regeneration.

**Inputs and provenance.** `usage.csv` (Green Button) via `behavior_rebuild.load()`, the
committed `data/dsgs_event_calendar_2025.csv`, and the imported `battery_dispatch_policies`
module (`bp.run_batt`/`bp.billed`). Run from `private/verify` with
`usage.csv`, `behavior_rebuild.py`, `battery_dispatch_policies.py` and `rates.py` beside
it; writes `data/dsgs_vpp_backtest.json` (and, with `--build-calendar` and the raw archive
present, `data/dsgs_event_calendar_2025.csv`).

---

### 3.20 `analysis/cca_rate_extraction.py` — CEA's own charged per-TOU generation rates, extracted from every CCA-era bill (`data/cca_generation_rates.csv`)

**Purpose (issue #11, Phase 1).** `rates_history.py`'s `RateSet.cca_generation()` fails
closed by design on every CCA-era date: that API does not integrate the separate
`data/cca_generation_rates.csv` artifact, which now carries CEA's charged per-TOU rates.
`parse_bills.py` supplies only the period total (`bill_periods_electric.cca_generation`).
This owner extends `bill_decomposition.py`'s single-statement `cca_block()` parsing
approach (the same
section anchors, the same per-line regex, the same kWh-rounding tolerance, the same
"named lines must sum to the printed total" gate) across all 23 CCA-era statement PDFs,
so later phases (§3.21) have a per-TOU CCA rate to reprice against instead of a
period total.

**The 23 statements, the 24 periods.** `data/bill_periods_electric.csv` carries 24 rows
with `generation_provider == "CCA"`, spanning 23 distinct statement dates; one statement
(2025-10-31) bills two periods (a stub cycle straddling SDG&E's move from the flat Monthly
Service Fee to the per-day Base Services Charge, issue #7), printing two separate CCA
generation-charge sections, each with its own "Billing Period" line. The script does not
assume one section per PDF: it finds every section a statement's PDF contains,
matches each section to the right row of `bill_periods_electric.csv` by its own printed
billing-period line, and fails closed if the section count or the billing periods found do
not exactly match what that CSV says the statement should contain.

**Finding: CEA's own charged rate did not move once in the captured period.** Extracted
across all 23 statements (Jan 2025 – Dec 2026), CEA's per-(season, TOU) generation rate is
identical on every statement that prints that cell (winter 0.2443 / 0.15782 / 0.05187
on-peak/off-peak/super-off-peak; summer 0.51684 / 0.15975 / 0.04961), and its Clean Impact
Plus product-adder rate is 0.001/kWh on every one of the 23 statements.
`test_cca_rate_extraction.py`'s
`case_cca_rate_is_flat_across_the_whole_corpus` asserts it against the extracted rows. This
contrasts with `data/rate_vintages.csv`'s `generation_printed_comparison` rows,
which show SDG&E's printed bundled-generation (EECC) comparison table moving on the same
23 statements (summer on-peak 0.40592 → 0.47019 → 0.48396): the bundled
comparison table moved with the tariff vintage while the CCA's own charged rate this
household paid did not move once. The earlier bundled baseline is a different kind of
evidence: 0.38826 is the summer on-peak rate SDG&E charged on the 2024 bundled statements
(that file's `generation` rows), not a figure from the 23 CCA statements. This is what the
23 statements on
file show, not a property of the CCA tariff going forward; a later statement
could break the pattern.

**Format variation found, and why it needed no special-casing.** 2025-10-01's statement
interleaves a right-hand "Breakdown of Current Charges" column into the same extracted
text lines as the CCA section (the same interleaving `bill_decomposition.py`'s
`printed_tou_blocks()` documents for the 2026 SDG&E delivery/generation tables). It does
not break this parser: every per-line regex anchors on a complete printed phrase that
stays contiguous on one extracted line even when other columns are interleaved elsewhere,
and the section boundary is an exact string search that the interleaving does not touch.

**Disclosed ambiguity: the Clean Impact Plus line's own kWh base.** CEA prints, e.g.,
"Clean Impact Plus 945 kWh X $0.001 .95" alongside a period whose `net_kwh` (per
`bill_periods_electric.csv`) is 946.0, close but not identical; the same one-or-two-kWh
gap recurs on other statements. The statements do not say what quantity Clean Impact Plus
is levied on; it is not simply `net_kwh`. The script records exactly what is printed (kwh,
rate, usd) and does not assert what the kWh base represents; the
`clean_impact_plus` rows' own `note` field says so.

**Fail-closed design.** Each statement's section(s) must sum to the printed "Total CCA
Electric Generation Charges" line within the corpus's standard rounding tolerance, and the
set of (statement, period) rows the PDFs actually produce must exactly match
`bill_periods_electric.csv`'s expected 24-row CCA universe; a missing PDF, an extra
section, or a mismatched billing-period line stops the run. `data/cca_generation_rates.csv` is written atomically; run twice →
byte-identical.

**Output** `data/cca_generation_rates.csv`. Registered in `test_scripts_runnable.py` under
`NEEDS_PRIVATE_ARCHIVE` (the per-TOU CCA charges are printed nowhere else), so the §9
byte-for-byte gate covers it locally.

**Tests** `analysis/test_cca_rate_extraction.py`, 16 cases, split the same way as this
repo's other bill-PDF-dependent suites: cases that need no private archive (parsing logic
against synthetic statement text, the corpus-shape assertions) run unconditionally; the
cases needing the real PDFs gate on `_require_archive()` and skip with the reason named
when this checkout lacks `private/`.

---

### 3.21 `analysis/cca_bundled_counterfactual.py` — was switching to the CCA a win? (`data/cca_bundled_counterfactual.json`)

**Purpose (issue #11, Phase 2/3).** §3.20 established what CEA itself charged, per
(period, season, TOU) cell, on every one of the 24 CCA-era billing periods, and found the
charged rate never moved. This script reprices in two directions, and the two do not share
a price source. Direction A prices the CCA periods' usage at the bundled comparison SDG&E
printed on the same statements, a same-date price. Direction B prices the 7 bundled periods'
usage (216 days, 5/25/24–12/26/24) at the flat rate CEA charged later (12/27/24–11/25/26);
no CCA rate of the same date exists for any of those 216 days. So the answer is
not anchored to one hand-picked pair of statements the way
`bill_decomposition.py`'s `provider_effect_whole_period()` is (that function answers
exactly this trade-off for exactly one CCA statement, 2026-07-02, against exactly one
bundled statement, 2024-06-27; read here as a methodology reference and a reconciliation
target). It re-derives nothing already committed: bundled-side rates
come from `rates_history.RateSet.generation()` / `generation_comparison_table()`
(imported, read-only), and CEA's per-TOU rates come from the committed
`data/cca_generation_rates.csv` (§3.20). Its only new extraction is two direct bill-line
citations, the bundled statement's own PCIA sentence and each era's franchise-fee line,
read off the same two anchor statements `bill_decomposition.py` already uses, because no
committed artifact carries either fact.

**Direction A — the 24 CCA periods repriced at bundled rates (MODELED · same-date bill
rates).** For each CCA period's actual per-(season, TOU) kWh, this asks what SDG&E's own
bundled-generation comparison table printed for that exact date, the same same-statement
diagnostic `bill_decomposition.py`'s module docstring documents at length: on a CCA date this
is SDG&E's bundled-generation (EECC) comparison, printed for reference rather than charged,
and it is the only place a same-date bundled rate exists for a CCA-billed date.

**Why the label is modeled, not measured.** Both
multiplicands here are real, bill-printed figures (the household's own measured kWh, and
SDG&E's own same-date printed bundled-generation comparison rate), but the dollar total
this calculation produces was never billed to anyone: it is this script's own
reconstruction of a bundled arrangement the household never had on this date, for a period it
was billed by CEA. CLAUDE.md §9's confidence tiers distinguish an observed fact (a
meter reading, an actual bill line: measured) from a validated computation on real,
current-for-that-date inputs (modeled); this is the latter. The qualifier "same-date bill
rates" travels with the label everywhere it is reported (this script's own
`confidence_detail` field, `index.html`'s pills, this section) because it is a
stronger modeled figure than one built from a rate table with no date-specific verification
(contrast `index.html`'s whole-year, one-current-rate reading, labeled plain "modeled ·
current rates, whole year"); every input here is the real bill-printed number for the
date being priced. Bundled comparison dollars are priced at segment level
(`data/bill_tou_detail.csv`'s own segment/segment_days columns),
never at one representative date's rate applied to the whole period's kWh: a period whose
printed comparison table itself changed mid-cycle (a rate revision landed inside a billing
cycle, e.g. 1/28/25–2/26/25, four days at the old winter rate and 26 at the new one) prints
two segments at two different $/kWh, and both are priced at their own rate. Applying one representative date's rate to the whole period would lose that
segment distinction. Segment-level pricing uses each printed segment's own rate and kWh. Each (period, season, TOU) cell is classified MIXED-SIGN first (see below),
then, for the remaining cells, PRICED (billed as a net import, comparison present; 66 of 84
cells, the only ones the energy-only total sums), ABSENT (billed as a net export, no
comparison printed; 11 cells; SDG&E prints nothing because a net-export bucket settles at
the annual true-up under NEM 2.0, not because its bundled rate is zero), or CARRIED-EXPORT
(billed as a net export in that specific period, yet a same-date bundled rate is still
knowable because it was carried across the gap from flanking direct observations elsewhere
in the corpus, `rates_history`'s "carried" tier; 3 cells, excluded from the priced total for
the same NEM-2.0-defers-the-dollar reason as ABSENT, reported separately).
**Result: CEA charged $3,442.97 against $3,463.74 of same-date bundled comparison over the
699 days on file: $20.77 less, $10.85/yr less.**

**Mixed-sign cells (issue #11).** A (period, season, TOU) cell's kWh in
`data/cca_generation_rates.csv` is
a period-total net figure, but the underlying printed generation-comparison segments in
`data/bill_tou_detail.csv` can carry both signs within that same period (part net-exported,
where SDG&E prints its $0.00000/deferred-to-the-true-up sentinel, part net-imported, with a
real per-kWh comparison rate) even though the two sub-stretches net down to one signed total.
Summing such a cell's segments' kWh and dollars together whenever the period total is
positive produces a per-cell "effective rate" (`bundled_comparison_usd` / summed kWh) that
blends a real, same-date printed rate with a $0 sentinel for energy no bundled comparison
exists for at all, a rate no tariff SDG&E ever printed. Checked against every
generation-section row in `data/bill_tou_detail.csv`: exactly **4** (period, season, TOU)
cells in the whole 84-cell CCA corpus carry mixed-sign segments. All 4 are caught
up front, before any disposition decision, regardless of the period's net kWh
(two net-export aggregates and two net-import aggregates). **Resolution: exclude the whole mixed-sign cell**, never split or prorate
its real CCA-side dollar between the two segments. The alternative (price only the
net-import segment(s) and treat the export segment(s) like a whole-cell export) was
considered and rejected: CEA's own bill only prices the whole cell's net kWh (no bill line
prices one sub-segment on its own), so recovering a segment-level CCA dollar would require
assuming the flat charged rate applies exactly per sub-segment kWh, which does not reconcile
to the cent the way every other figure in this script does (CEA's own per-period dollar
already carries a documented half-kWh unrounding tolerance that a synthetic split would
inherit and compound). Excluding the whole cell keeps every priced dollar
bill-reconciled on both sides, at the cost of some information (each excluded row still
discloses its own segments/import_segment_kwh/export_segment_kwh, just not
summed into any headline). **Result: 4 cells excluded, CEA's own real whole-cell charge for
them totals −$23.01** (`direction_a.excluded_mixed_sign_cca_usd` /
`.excluded_mixed_sign_note`, `.excluded_mixed_sign_detail`), a separate disposition from the
net-export bucket below, since a mixed-sign cell is not necessarily billed as a net export
overall (two of the 4 net to imports for its period). Direction B
(`bundled_generation_cells()`) is checked for the same risk and found
structurally immune today: it never derives an effective rate by dividing a summed dollar by
a summed kWh, so a mixed-sign bundled cell would not reproduce this defect, but it still
fails closed if one is ever found (0 of the 7 bundled-era periods' cells mix signs today).

**This figure is narrower than "was switching to the CCA a win": it prices only the
net-import, single-sign cells.** The 14 excluded (11 ABSENT + 3 CARRIED-EXPORT) cells carry
a real CEA credit of −$338.87 on the household's own bills. That is CEA's side alone, not a
provider difference: the −$20.77 priced-cell delta is CEA minus bundled, and for these cells
the bundled credit is not determined. A bundled credit equal to CEA's gives a provider
difference of $0.00 on them, so the credit establishes neither the size nor the direction of
the export-side provider effect and is not compared with the priced-cell delta. There is no
same-date SDG&E bundled counterfactual to compare
it against: NEM 2.0 defers a net-export bucket's dollar value to the annual true-up, so
SDG&E's bill prints no bundled comparison for these cells at all (an absence, not a
bundled rate of zero, the same Settlement-is-not-a-price distinction
`bill_decomposition.py`'s `Settlement` type enforces). A further 4 MIXED-SIGN cells (−$23.01)
are excluded for the different reason described above. What the bundled side would have
credited for either excluded category is **not determined** here: reconstructing the
net-export side would mean rebuilding the whole NEM annual true-up (which nets exports
against imports across the compensation year at rates this repo has not extracted for the
export side), and the mixed-sign side is not knowable from any single bill line at all; both
are a larger undertaking, scoped as their own follow-up rather than
estimated. `data/cca_bundled_counterfactual.json` carries both live
(`direction_a.excluded_net_export_cca_credit_usd` / `.excluded_net_export_note` and
`.excluded_mixed_sign_cca_usd` / `.excluded_mixed_sign_note`), computed from the same
committed CSV as every other Direction-A figure. Direction B carries the
analogous, modeled disclosure for its own excluded net-export cells (10 cells, a hypothetical
−$472.80 CEA-side credit, weaker evidence since CEA did not serve this household during the
bundled periods) in
`direction_b.excluded_net_export_hypothetical_cca_credit_usd`. The practical
consequence: the whole-household answer to whether switching to the CCA was a win is **not
fully determined** by this analysis; the −$10.85/yr figure is the answer for the
net-import, single-sign cells, and `recommendation.text` states this scope.

**Direction B — the 7 bundled periods repriced at CCA rates (MODELED).** For each
bundled-era period's actual generation kWh (summed from `data/bill_tou_detail.csv`'s
`section='generation'` rows), this asks what CEA's own flat charged rate (§3.20's finding:
one value per season × TOU cell across the whole observed CCA era) would have billed. This
is modeled: CEA did not serve this household during the bundled periods (its service starts
the day after the last one ends), so applying the rate it charged later to
that usage is an explicit, labeled assumption. The same net-import/
net-export split applies: of 27 cells, 17 are priced and 10 are excluded as net exports,
for the same NEM 2.0
reason. Direction B publishes an energy-only figure only: a "whole period arrangement"
figure matching `provider_effect_whole_period()`'s second scope would need CEA's
product adders and CCA-only unbundling riders (PCIA-equivalent, ICA, EDP credit) that no
committed artifact carries and that CEA did not charge for the bundled periods; inventing one
would be the guess CLAUDE.md §0 forbids, so it is reported as not determined. **Result: SDG&E charged $934.19 against $1,014.44 CEA's flat rate would
have billed over the 216 days on file: $80.25 more, $135.70/yr.**

**Provider effect vs vintage effect, generalizing `bill_decomposition.py`'s two-statement
identity (`g1 − g0 = (s1 − g0) + (g1 − s1)`) across every Direction-A-priced cell.** `g0` is
the last bundled rate SDG&E actually charged before the 12/27/24 CCA switch (directly
evidenced, late in the bundled era per season); `s1` is Direction A's same-date bundled
comparison; `g1` is CEA's own charged rate (§3.20's flat finding). `vintage_usd = kWh ×
(s1 − g0)`: how much SDG&E's own bundled rate moved from the pre-switch baseline to this
later date, holding usage fixed, attributable to tariff vintage, not the provider switch.
`provider_usd = kWh × (g1 − s1)`: CEA vs SDG&E's bundled rate on the same later date,
attributable to the switch, not vintage. Over the subset of Direction-A-priced cells with a
vintage baseline, `provider_usd + vintage_usd` sums to the total change to the cent
(`identity_check.residual_usd == 0.0`, asserted in `test_cca_bundled_counterfactual.py`):
**rate-based provider effect −$18.16, vintage effect $377.60**. The CCA side of this split is exactly
zero by construction: §3.20 found CEA's charged rate never moved, so 100% of the drift in
"what CEA would charge now vs then" is a bundled-side vintage phenomenon. Two cells
(summer/off_peak, winter/off_peak) have no bundled-charged observation anywhere in the
bundled era (this household's off-peak buckets were net-export whenever billed bundled),
so `g0` does not exist for them; their 10 (of 66) Direction-A rows still count fully toward
Direction A's headline (which needs no `g0`) and are simply excluded from, and disclosed
as excluded from, the provider/vintage split. (The four MIXED-SIGN cells above also fall in these two off-peak groups;
excluding them leaves
`vintage_effect_usd` unchanged, since none of them had a `g0`.)

**The two directions disagree in sign, so no percent difference between them is stated; rate
vintage contributes to the gap, but the share of the gap it explains is not determined.**
Direction A (−$10.85/yr) and Direction B
(+$135.70/yr) are not two readings of the same question. Direction A prices CEA against the
same-date bundled rate, so the vintage drift above nets out of it by construction. Direction
B has no CCA rate from its own periods to anchor to, so it necessarily
compares the bundled rate charged in those periods
against CEA's rate as charged later, the "one rate vintage per projection"
trap CLAUDE.md §9 names elsewhere in this repo. **What is known**: the
provider/vintage split above measures the vintage effect at $377.60 over the Direction-A
priced cells that have a vintage baseline, against a rate-based provider effect of −$18.16 over the same
cells (`kWh × (g1 − s1)`, `identity_check.shared_subset_provider_usd`). The two have opposite
signs, so no ratio between them is stated; in absolute size the
vintage effect is the larger. Over all Direction-A priced cells, including those with no
vintage baseline, the billed-dollar provider effect is −$20.77 (`provider_effect_usd`: CEA's
printed charges less the bundled comparison dollars). The two provider figures differ in
calculation as well as in cell set. CEA's
own charged rate never moved once across the whole corpus while SDG&E's bundled comparison
rate rose substantially; these are bill-printed facts, and they act in the direction of the
gap between the two directions. **What is not known**: the $377.60 figure is computed entirely
from Direction A's own 699-day sample, its own weights, and its own set of priced cells;
there is no mathematical identity tying it to Direction B's independently computed $135.70
result.
Direction A and Direction B also differ in period count (24 vs 7), seasonal composition
(billed days: two summers of 153 and 153 days and three winters of 156, 212 and 25 days, vs
one summer of 153 days and two winters of 7 and 56 days with no day in Jan–Apr), usage weights,
and a partly different set of included cells; none of this has been separately decomposed
from the vintage effect, so it is not ruled out as an additional contributor to the gap. A common-weight, common-cell decomposition across Direction A and Direction B
has not been performed; this reconciliation names the vintage effect as verified and positive,
not as a complete accounting of the gap. This does not weaken the recommendation: **Direction
A is the recommendation basis** (modeled · same-date bill rates, 699 billed days against
Direction B's 216, with the seasonal coverage above) on
its own terms, because its same-date comparison avoids vintage drift by construction,
while Direction B has no CCA rate from its own periods to anchor to and necessarily mixes
multiple effects,
and that reasoning holds whether or not the full gap is ever decomposed. Direction B's
figure (+$135.70/yr against −$10.85/yr) is not averaged with Direction A's.

**Reconciliation with the existing single-statement figures (`bill_decomposition.py`,
§10).** That script's `provider_effect_whole_period()` runs exactly this same comparison
for exactly one CCA statement (2026-07-02) against exactly one bundled statement
(2024-06-27), publishing two scopes: energy-only over the five cells the bundled table
prices (CEA $170.59 vs $180.46 bundled, **−$9.87**, CEA cheaper) and the whole-period
arrangement including riders and adders (CEA's side $197.97 vs the same $180.46,
**+$17.51**, CEA costlier). The 2026-07-02 statement is itself one of Direction A's 24
sampled periods: summing its own five priced cells in `direction_a.priced_detail` gives
exactly −$9.87, matching `bill_decomposition.py`'s independently computed figure for the
same statement to the cent; the two scripts agree on this one data point, which is why it
is used here as a cross-check
reference. It is not the only period in the 24-period sample that reads CCA-cheaper, nor
even the most extreme one: grouping `direction_a.priced_detail` by period, 12 of the 24
priced periods have a net-negative provider delta (CEA cheaper), ranging from −$1.36 to
−$27.87. The period totals come from `direction_a.priced_detail.provider_delta_usd`.
Averaged across all 24 periods, including these 12, CEA cost less than bundled would have;
the full 699-day average is the −$10.85/yr priced-cell headline above.
The two single-statement figures in `bill_decomposition.py`/§10 remain correct for that one
statement; they are not superseded, only placed in the context of the fuller sample.

**PCIA, read directly off the bundled statement.** The 2024-06-27 (bundled) statement's own
generation-charge line states "$1.97 of your Electricity Generation Charge is your bundled
PCIA charge", confirming
that bundled service carries a PCIA-equivalent component baked into its generation charge
even though bundled customers see no separate PCIA line item (unlike CCA customers, who see
"PCIA 2023 1,001 kWh x $.02828 28.31" as its own line). This does not resolve `rates.py`'s
documented ambiguity about how PCIA behaves on net kWh in a net-negative period: no bundled
statement in this household's own bundled-era corpus (2024-06-27 – 2024-12-30) ever went
net-negative for the whole period, and the bundled generation charge is not itemized
per-kWh anywhere on the bill (a single dollar figure, not a rate applied to a kWh
quantity); the bundled side is more opaque here.

**Franchise fee, a finding not previously in this repo.** The franchise-fee line
item survives the provider switch under both names, "Franchise Fees on Electric Energy
Supplied by" (bundled, 2024-06-27: $8.07 × 1.10% = $0.09) and "Franchise Fee Equivalent
Surcharge" (CCA, 2026-07-02: $189.93 × 1.10% = $2.09), but its base changes: on the
bundled statement it is 1.10% of the Wildfire Fund Charge alone (a small non-bypassable
per-kWh charge on gross imports); on the CCA statement it is 1.10% of a much larger figure
under the renamed line, consistent with California CCAs collecting a franchise-fee-
equivalent surcharge on generation revenue specifically because that revenue no longer
flows through the utility once a customer enrolls in a CCA (cities would otherwise lose the
franchise fee on it). On these two anchor statements the CCA-era fee is $2.00 higher,
and the base is not proportional to the same quantity in both eras, so it is real and
provider-attributable, and not captured by either direction's per-TOU-cell energy-only
repricing. What the CCA-era statement's $189.93 base is could not be reconciled to
any single printed subtotal on the statement; it is reported as **not determined**.
No committed artifact extracts this line for all 31 periods, so its systematic dollar
contribution across the whole corpus is likewise not determined here.

**Fail-closed design.** `data/cca_bundled_counterfactual.json` is written atomically; the
two directions' numeric results depend only on committed CSV/engine data and regenerate
identically with or without the private PDF archive present; only the PCIA and
franchise-fee bill-line citations need the two anchor PDFs directly. A net-import cell
lacking a same-date bundled comparison raises rather than pricing at zero (it has
never happened, but the guard is unconditional); the provider/vintage identity check
(`residual_usd == 0.0`) is asserted.

**Output** `data/cca_bundled_counterfactual.json`. Registered in `test_scripts_runnable.py`
under `NEEDS_PRIVATE_ARCHIVE` (the same dependency shape as `irreducible_bill.py`: it needs
`data/cca_generation_rates.csv` and `data/bill_tou_detail.csv`, which themselves derive
from the bill PDF corpus), so the §9 byte-for-byte gate covers it locally.

**Tests** `analysis/test_cca_bundled_counterfactual.py`, 39 cases, split the same way:
cases exercising the numeric core (the classification rules, the mixed-sign-cell
regressions, the provider/vintage identity, the reconciliation arithmetic) run
unconditionally against committed CSV/engine data; the cases needing the two real anchor
PDFs (the PCIA and franchise-fee citations) gate on `_require_archive()` and skip with the
reason named when this checkout lacks `private/`.

### 3.22 `analysis/battery_sizing_curve.py` — a sizing curve, not a two-product comparison (`data/battery_sizing_curve.json`)

**Purpose (issue #12).** §3.13 (`battery_dispatch_policies.py`) only ever compared two
shipping configs (13.5 kWh Powerwall 3 and 27 kWh PW3+Expansion, both at 11.5 kW), which
answers "which of these two" but never "how much storage this house wants." This
script re-runs the same published price-aware dispatch (`run_batt` on
`battery_dispatch_policies.PUBLISHED_POLICY`) across an energy grid (5–40
kWh, holding power at 11.5 kW, the rate both shipping Tesla configs share) and a power
grid (5–15 kW, holding energy at 13.5 kWh, the base Powerwall 3), on both current
behavior and post-behavior (EV-shifted) load, on the measured year via the same canonical
engine (`rates.bill_nem`) and the identical high-power exclusion rule (≥2.5 kW outside
on-peak is never battery-served) at every grid point. Both shipping configs' own capacity
and power (13.5 kWh, 27 kWh, 11.5 kW) are added to the grids as exact points, so they lie
on the swept curve.

**`run_batt` generalized.** Instead of a second dispatch loop,
`battery_dispatch_policies.run_batt()` gained optional `power_kw=11.5` and `soc0=None`
parameters (both default to the exact prior behavior: `battery_dispatch_
policies.json` and `battery_plan_matrix.json` regenerate identically after the change,
and every one of the ~30 other call sites across the analysis package, which never pass
either new parameter, is unaffected) and now returns after asserting its own internal
energy-conservation identity (`soc == soc0 + thru - served/ETA`, i.e. every joule leaving
the pack matches one that entered it net of the round-trip loss); `SystemExit` if it does
not hold, CLAUDE.md §1b. `battery_sizing_curve.py` adds a second, independent conservation
check per grid point (`_check_conservation`): the import series' total discharge relief
must equal `served` exactly, and the export series' total solar-routed-to-charging plus
grid top-up must equal `thru` net of the round-trip loss, as defense in depth
(`analysis/test_battery_sizing_curve.py` fails both checks closed against a
synthetically corrupted `served`/`thru` value). The return tuple's arity was deliberately
left unchanged (still `imp, exp, served, thru`) rather than adding a fifth "final SOC"
value: with ~30 call sites elsewhere in the package unpacking exactly four values, that
would have forced changes far outside this issue's scope. `battery_sizing_curve.py`
instead derives the final SOC itself from the same public identity `run_batt` already
asserts (`soc0 + thru - served / ETA`); see the steady-state paragraph below.

**Steady-state dispatch.** `run_batt()` always started at `soc0 = cap/2` and ran the
measured year exactly once. On the real data, this house's published dispatch always
saturates against a hard boundary (empty or full) within the year, so the starting soc0
has no lasting effect once it does. Until it converges, though, larger capacities carry a
larger absolute amount of un-costed "free" starting charge (current-behavior, which drains
toward empty: observed year-1 ending SOC ranged from 0 kWh at 5-27 kWh capacity to 5.0 kWh
at 40 kWh) or un-recovered "stranded" ending charge (post-behavior, which can end the year
over 90% full: observed year-1 ending SOC ranged from 4.3 kWh at 5 kWh capacity to 39.3
kWh at 40 kWh). That is an arbitrary boundary effect that grows with capacity and could in
principle contaminate the reported annual savings, marginals, and knee.
`_steady_state_run()` removes it: iterate `run_batt`, feeding each pass's ending SOC
forward as the next pass's starting SOC, until the two converge to within 0.01 kWh
(`STEADY_STATE_TOL_KWH`), which yields a steady annual charge/discharge cycle instead of a
transient. On this house's data, every grid point converges in exactly one extra pass (the
policy's aggressive daily cycling erases any memory of the starting condition
almost immediately), and the corrected annual savings differ from the single-pass,
boundary-contaminated figures by single-digit dollars per grid point (e.g. 13.5 kWh
current-behavior: $2,464.25 → $2,463.36). The defect was worth fixing regardless
(CLAUDE.md §0/§1: a result should not depend on an arbitrary boundary condition), even
though its numeric impact on this dataset is small; the knee's location (20 kWh, both
scenarios) and the sensitivity conclusion (energy binds) are the same either way. One
consequence: a single-pass run shows post-EV-fix savings past 30 kWh declining very
slightly, and that decline is the boundary artifact itself (the growing "stranded" ending
charge at higher capacities). The steady-state data shows a flat plateau instead (kWh
served and saving both exactly unchanged from 30 through 40 kWh), which is also the more
physically sensible result. If the SOC iteration ever failed to converge within 8 passes,
`_steady_state_run()` raises `SystemExit` naming the capacity and power at fault instead
of returning an unconverged result.

**Cost model, fit to same-power price estimates only.** The energy sweep holds power fixed at 11.5
kW, so its cost model is fit to only the two configurations that also run at 11.5 kW. Their
costs are the installed-price estimates of `research/battery-research-notes.md`, not site quotes:
PW3 $14,500/13.5 kWh and PW3+Expansion $20,400/27 kWh, giving slope $437.04/kWh, intercept
$8,600.00. `index.html` §6's other two priced configs (IQ 5P $8,500/5 kWh at 3.8 kW, IQ
10C $13,000/10 kWh at 7.1 kW) are excluded from this fit and kept only as documented
context (`cost_model.excluded_from_fit`): their own kW differs from the 11.5 kW reference,
so blending them in would price some of their lower power capability into a per-kWh rate
applied to a fixed-power sweep. A four-config fit gives slope $512.80/kWh, materially
higher for exactly that reason, and is not used. Because both shipping configs are the
fit's only two anchors, the fitted cost at 13.5 kWh and 27 kWh equals their estimated
cost exactly (no residual). The power sweep reports the physical curve (dollars saved, kWh
served) only; no real anchor isolates power-only cost scaling, so its cost and payback
stay `null` (**not determined**, CLAUDE.md §0), never guessed from the energy-fit slope.

**Knee, pre-declared.** Because the cost fit is linear, the marginal cost of one more kWh
is the same constant (the fit's own slope, $437.04/kWh) at every grid point. The knee is
the smallest energy-grid point whose own marginal kWh (versus the previous grid point)
fails to pay back that constant marginal cost within **10 years**, the Powerwall 3
warranty term §6 already cites. The rule is stated in the script before the sweep runs.
Result on the real data: **20 kWh** in both scenarios (marginal saving/kWh drops to $42.38
current-behavior, $22.66 post-behavior; marginal payback 10.3 yr / 19.3 yr, both past the
$437.04/10 ≈ $43.70/kWh/yr line a 10-year payback requires). The knee's location is unchanged by either the cost-model change or the steady-state correction or on the steady-state iteration above; only its stated
marginal-payback years do.

**Sensitivity, as a local elasticity.** Comparing the energy sweep's top-to-bottom dollar
span (5–40 kWh) against the power sweep's (5–15 kW) directly to decide which "binds" is
not a valid comparison: the two spans cover different units and arbitrarily different
relative ranges (8× vs 3×), so the classification could flip under a different choice of
grid endpoints without any change in the house's actual sensitivity. The script uses a
**local elasticity** instead: an unequal-spacing 3-point (Lagrange) derivative at the
shared reference point (13.5 kWh, 11.5 kW), using the reference's own row and the grid
points immediately flanking it in each sweep, normalized to percent-change-in-saving per
percent-change-in-the-dimension. That is a local derivative property, immune to how far
either grid extends beyond that neighborhood. A plain secant between the reference's two
neighbors (the ordinary centered-difference formula) would not do: it estimates the
derivative at the neighbors' midpoint, and that midpoint is not the reference whenever the
grid is not symmetric around it, which is true for both grids here (energy neighbors sit
3.5 kWh below / 1.5 kWh above 13.5 kWh; power neighbors sit 1.5 kW below / 1.0 kW above
11.5 kW). The unequal-spacing formula (`h0 = ref-lo`, `h1 = hi-ref`) reduces to the
ordinary centered difference when `h0 == h1`, and `analysis/test_battery_sizing_curve.py`
checks it against a known quadratic `f(x) = x²` on a deliberately asymmetric grid, where
it is exact. Result: energy elasticity 0.45 current-behavior / 0.37 post-behavior vs power
elasticity 0.0023 / ~0. Energy is far more sensitive at this reference point in both
scenarios, and a plain secant between the flanking grid points puts the two dimensions in
the same order, so the qualitative conclusion does not depend on which formula is used:
capacity is what this house's load shape responds to near the reference configuration. No
secant figure is quoted here. `battery_sizing_curve.py` computes and commits only the
unequal-spacing derivative above, so a secant value in this paragraph would have nothing
in `data/` behind it (CLAUDE.md section 0); the published elasticities the rest of this
paragraph cites are the artifact's own. Both sweeps' `save_usd` at the shared reference point
are asserted equal to the float epsilon, since they describe the identical 13.5 kWh/11.5
kW configuration.

**Power sweep's own charge-power confound.** The power sweep is meant to isolate discharge
power as the sole varying dimension. Letting `charge_kw=None` (symmetric: charge power
tracking whatever hypothetical discharge power a point swept to) at every power-sweep
point except the real REF_POWER_KW=11.5 kW anchor, where it was held at the cited 5 kW,
let charge power drift alongside the named dimension between the reference and its
immediate neighbors, contaminating the power-elasticity derivative with a second moving
variable. `charge_kw` is therefore held at 5 kW at every power-sweep point. This is the
right control because the hypothetical reference battery keeps the same capacity and
charge circuitry in this sweep (only the hypothetical discharge rating varies), so 5 kW
isolates discharge power without inventing a rating for a hypothetical unit. Effect on the
real data: the non-anchor power-sweep points' `save_usd` shift down a few cents each (less
charging capacity than the symmetric fallback gave them); power elasticity moves from
0.003 → 0.0023 current-behavior and from 0.0004 → ~1e-15 (a true zero: `save_usd` is
identical to the penny at kw = 10, 11.5, 12.5, 15 once the confound is removed)
post-behavior. Both changes sharpen the qualitative conclusion (energy binds, power does
not): the energy/power elasticity ratio moves from ~158× to 191.7× current-behavior;
post-behavior's ratio is no longer a finite number to report (there is no measurable local
power sensitivity left to form a ratio against, so
`sensitivity.energy_elasticity_ratio_to_power_real` reports `null` in place of a large
number from dividing by floating-point noise). Neither the knee (still 20 kWh, both
scenarios) nor either shipping product's `save_usd`/payback moved; this control is
confined to the power sweep's own five non-13.5-kWh points and the derived
power-elasticity number.

**Energy elasticity's own smaller confound, and why the published number is unchanged.**
The energy sweep's per-point charge rate (5 kW at/below 13.5 kWh, 8 kW above; §3.13/this
section, correct and unchanged) means the energy elasticity's own flanking point above the
reference (15 kWh) uses a different charge rate (8 kW) than the reference itself (5 kW): a
small second variable moving alongside the intended one (capacity) in that one derivative.
This is correct and must stay for the full curve (knee, payback, shipping products all
price real per-product hardware), so it is not "fixed" there. Instead,
`sensitivity.energy_elasticity_charge_held_fixed_diagnostic` recomputes the same local
derivative a second way, counterfactually holding the 15 kWh flanking point's charge rate
at 5 kW too (diagnostic only; it does not touch the published `energy_sweep_at_11.5kw`
rows or `energy_elasticity`). Result: 0.4503 (charge-held-fixed) vs 0.4499 (published,
real-hardware) current-behavior, a 0.1% difference; 0.3666 vs 0.3658 post-behavior, a 0.2%
difference. The >150×-energy-vs-power conclusion is unaffected either way (191.9× vs
191.7× current-behavior; post-behavior has no finite power elasticity to compare against
under either variant). The published `energy_elasticity` stays the real-hardware number
(it is more representative: every point really does run its own product's real charge
rate); the diagnostic exists to show the confound's size is negligible next to the ~190×
gap driving the conclusion.

**Shipping products located on the curve.** At 13.5 kWh / 11.5 kW: $2,463.36/yr saved
current-behavior (hardware-only payback 5.89 yr, exactly the payback of the $14,500 price estimate, since
13.5 kWh is one of the fit's only two anchors, matching §6's cited ~5.9–6.1 yr range),
$2,378.30/yr post-behavior (payback 6.10 yr, the §6 figure). At 27 kWh / 11.5 kW:
$2,931.09/yr current-behavior, $2,597.64/yr post-behavior (payback 7.85 yr). Both are
cross-checked against `battery_dispatch_policies.json`'s own published `pw3`/`pw3x` save
and `post_behavior.mid`/`high.battery_marginal` figures, within $1.91 (the largest gap
is the 27 kWh current-behavior point, $2,933 against $2,931.09). That canonical
artifact is deliberately single-pass (correcting its own boundary condition is a separate
concern outside this issue's scope), so a small, expected gap between the two remains;
$1.91 against $1,000+ savings figures is itself evidence the steady-state iteration is a
minor refinement here. The **gap between the economic optimum and what can actually be
bought**: the knee (20 kWh) marks the first capacity whose own marginal kWh no longer
clears the 10-year payback bar, 15 kWh is the largest capacity that still does, and no
shipping product sits at either 15 or 20 kWh. The choice in practice is 13.5 kWh (leaves
some economic value below 15 kWh on the table) or 27 kWh (well past the knee); no 15 or 20
kWh product exists.

**Output** `data/battery_sizing_curve.json`. Registered in `test_scripts_runnable.py`
under `CI_RUNNABLE` (needs only `usage.csv` via `behavior_rebuild.load()` and
`household.yaml`, the same dependency shape as `battery_dispatch_policies.py`; there is no
tie-out assertion against archive-derived data inside the generator itself, unlike
`battery_plan_matrix.py`, so synthetic CI inputs run it cleanly without tripping a
divergence check).

**Tests** `analysis/test_battery_sizing_curve.py`, 33 cases: synthetic-frame unit tests of
the cost fit (including that only the two same-power configs are anchors, that the two
different-power configs are excluded with a named reason, and that the fitted cost passes
through both shipping configs exactly), the conservation checks (including two fail-closed
corruption cases), the marginal-difference helper, the knee-detection rule,
`_locate_products()`'s two fail-closed guards (a shipping product absent from the swept
kWh grid, and one whose own kW does not match the energy sweep's reference power), and the
local-elasticity sensitivity calculation (that it is unaffected by a grid point far
outside the reference neighborhood, that it fails closed on a reference point with no
flanking neighbor, and that it reproduces the exact analytic derivative of a known
quadratic on a deliberately asymmetric grid, the case that distinguishes the
unequal-spacing formula from a plain secant) need no private archive at all; cases
cross-checking the 13.5 kWh point and the steady-state shipping saves' bounded gap against
`battery_dispatch_policies.json`, the sensitivity conclusion, the knee's presence, and
byte-identical regeneration gate on `_require_archive()` and SKIP with the reason named
when this checkout lacks `private/`. Issue #40 Finding 1's sweep added cases pinning that
the energy sweep routes `CHARGE_KW_WITH_EXPANSION` above 13.5 kWh (not the bare-unit rate)
and that the committed artifact's 27 kWh point matches it (a uniform-5kW figure would
not). The power-sweep and elasticity confounds above have their own cases: a spy-based
regression proving every power-sweep point shares the same fixed `charge_kw` regardless of
its own varying discharge power (needs no private archive; a synthetic fixture with
`power_kw` varying across the grid); a live case (needs the real archive) asserting the
charge-held-fixed diagnostic elasticity stays within 2% of the published one and that
energy still dominates power by >10x under either variant; and a committed-artifact
regression pin on the `power_elasticity` values themselves (0.0023 current-behavior, ~0
post-behavior, never the symmetric-fallback 0.003/0.0004) and on the ratio fields'
null-handling when there is no finite power sensitivity to divide by.

### 3.23 `analysis/perfect_foresight_dispatch.py` — how much is a smarter controller worth? (`data/perfect_foresight_dispatch.json`)

**Purpose (issue #13).** The published price-aware policy (§3.13) is a threshold
heuristic: apply a conservative charge-cost bound, then serve eligible imports whose
finite avoided cost exceeds the lot's recorded decision-time cost (§3.13). This does not
guarantee final settled profit for each lot. This study checks how
close that gets to the best any controller could do on this house's own measured year, at
identical hardware (13.5 kWh, 11.5 kW discharge / 5 kW charge, Tesla's own datasheet,
issue #40; 90% round-trip) and the identical high-power exclusion (≥2.5 kW outside
on-peak never battery-served, and, like `run_batt`'s, applied only on a household whose
intake says it has an EV: `ev_spillover_mask()` reads `behavior_rebuild.EV_ANALYSIS` and is
all-False otherwise, issue #246; the published comparison it quotes from
`battery_dispatch_policies.json` is refused, in both directions, when that artifact's
`post_behavior.free_fix_scenario` disagrees with the same flag, a flag match that a
different household with the same flag passes, and dropped from the comparison, announced
by name, when its `baseline_bill_current_rates` differs from this frame's own `billed()`
baseline by more than the artifact's whole-dollar rounding, so a foreign frame's published
saving is never quoted while the synthetic CI run keeps its optional cross-check, issue
#247). This script
computes the true annual-bill-minimizing
dispatch directly, as a linear program. That is a different thing from a heuristic or from
naive price arbitrage: `rates.bill_nem_monthly` nets import against export per (month,
season, TOU-period) bucket, charging the bucket's net position at the higher "energy" rate
if positive or crediting it at the lower "credit" rate if negative, and separately charges
non-bypassable costs (NBC) on positive physical interval net regardless of monthly energy netting.
This optimizer minimizes the implemented model's bill. Its NBC convention retains the
[remaining utility-mechanics limits](#nbc-meter-interval-clarification). An optimizer
that just chases the biggest per-interval price spread can bill worse, because it ignores
which side of zero a bucket's net position lands on, or that NBC keeps accruing on positive interval net even when energy nets to zero.

**LP formulation.** Per 15-minute interval (n = 35,040/year): `grid_topup_i` ≥ 0 (extra
grid import to charge), `solar_absorbed_i` ∈ [0, gen0_i] (solar surplus retained to charge
instead of exported), `discharge_i` ∈ [0, imp0_i] (serves import, capped at the interval's
own gross import so the battery can reduce it to zero but never manufacture new export
beyond gen0_i), `soc_i` ∈ [0, cap]. `imp_i` and `exp_i` are **derived, not free
variables**: `imp_i := imp0_i - discharge_i + grid_topup_i`,
`exp_i := gen0_i - solar_absorbed_i`. This matches `battery_dispatch_policies.run_batt`'s
own convention exactly (see "Gross-flow preservation" below): an interval with no battery
action reproduces `imp0_i`/`gen0_i` exactly, gross flows included. Constraints: combined
charge-power cap (`grid_topup_i + solar_absorbed_i ≤ power_kw/4`), SOC continuity
(`soc_i = soc_{i-1} + (grid_topup_i+solar_absorbed_i)·ETA - discharge_i/ETA`), a **cyclic
SOC boundary** (`soc_init = soc_{n-1}`, a steady annual cycle with no one-time year-1
starting-charge windfall or ending stranded-charge deficit; issue #12's review caught
exactly this class of bug in the heuristic dispatch script, and this script builds the
boundary in from the start), and EV exclusion (`discharge_i` forced to 0 wherever kW ≥ 2.5
outside on-peak). Objective (minimize; BSC excluded as dispatch-invariant):
`NBC·sum(npos_i)`, with `npos_i ≥ 0` and
`npos_i ≥ imp0_i − gen0_i + grid_topup_i + solar_absorbed_i − discharge_i`,
plus, for each of the ~36–39 (month, season,
period) buckets with `net_b = x_b - y_b` (the standard convex-piecewise-linear-as-LP
split, `x_b, y_b ≥ 0`), `sum_b[energy_rate_b·x_b - credit_rate_b·y_b]`, the exact
structure of `rates.bill_nem_monthly`. Solved via `scipy.optimize.linprog` (HiGHS), a new
dependency (`requirements.txt`), solving in ~1-3 seconds for the full year.

**Gross-flow preservation.** A formulation with free `imp_i`/`exp_i` variables tied only
to the signed net `imp0_i - gen0_i`, with `discharge_i` bounded only by power/SOC (no cap
tied to `imp0_i`), breaks the physical comparison. It discards simultaneous gross channels and
can allow discharge beyond the observed import channel, creating export beyond observed
production. Interval-net NBC does not remove the need to preserve the dispatch envelope.
Both are ruled out by construction:
`discharge_i ≤ imp0_i` and `solar_absorbed_i ≤ gen0_i` mean the battery can never move
`imp_i` or `exp_i` outside `[0, imp0_i]` / `[0, gen0_i]`. `rolling_day_ahead`'s execution
loop applies the same rule when it applies the plan to real data, with discharge
additionally capped at the real `imp0_i` (never the forecast's) so execution can never
manufacture export beyond what the house actually generated even if the plan implied it
could.

**Impact of gross-flow preservation.** With the signed-net formulation, the headline was a
64.4% optimality gap ($3,829.61/yr theoretical maximum vs $2,329/yr greedy, the greedy
figure at the time). With gross flows preserved, perfect foresight saved $2,546.24/yr, a
$217.24/yr gap, 9.3% of greedy's own saving, at that same $2,329/yr greedy figure. (Issue
#40 later cited the Powerwall 3's real 5 kW charge / 11.5 kW discharge split and moved
both sides of this comparison again, and issue #240's priced charge rule moved the
heuristic side once more; see that paragraph below for the current $2,543.47/yr /
$79.47/yr / 3.2% figures against today's $2,464/yr published saving.) Over $1,283/yr of the
signed-net "optimum" violated the comparison's constraints: NBC relief from collapsed
channels under the model's convention, and unsupported manufactured exports. The NBC
component is not independent proof of the tariff's billing base. This is the difference between "the
shipping policy leaves most of the value on the table" and the finding this section
reports, "the shipping policy is already close to the ceiling for this hardware."

**Verification (the AC's own explicit requirement).** The LP's objective, plus the BSC it
deliberately excludes, is re-billed through `rates.bill_nem` directly and must agree to
within $0.000001, enforced with a `SystemExit` inside the generator itself, in addition to the
separate test, since "verified" has to mean a property the artifact-producing script
checks every run. Observed agreement: **$5.9 × 10^-12**. Comparing the LP objective directly
against `rates.bill_nem`'s output (which includes BSC) shows a $289.60 discrepancy,
exactly `365 × $0.79343` (BSC) and not a modeling bug; the check adds BSC back to the LP
objective before comparing.

**Energy conservation.** Checked via exact algebraic identities derived directly from the
net-flow relationship (`sum(imp-exp) - sum(house_net) = charge_sum - discharge_sum`), plus
two invariants the gross-flow rule guarantees: `exp` never exceeds `gen0` (no manufactured
export) and `discharge` never exceeds `imp0` (never flips an interval to export).
Simultaneous gross import and export in the same interval is expected and correct whenever
the real data has it (~6.3% of intervals); a stricter check that rejected them would
reject exactly the intervals the gross-flow rule exists to preserve, so the two invariants
above are the check. Charging and discharging in the same interval is only flagged as
wasteful when that interval has just one real flow to work with; at a simultaneous-flow
interval, discharging to serve the real import while separately storing the real solar
surplus are two independent, individually rational actions. On the real data, all 311 such
simultaneous-action intervals are simultaneous-flow intervals, none are single-flow.

**Combined bidirectional power cap.** Capping `discharge_i` at `min(imp0_i, power_kw/4)`
and capping `grid_topup_i + solar_absorbed_i` (combined charging) at `power_kw/4`
separately leaves the two caps untied: an interval could charge at the full power rating
and discharge at the full power rating simultaneously, demanding 2x the battery's rated
throughput through what is physically one bidirectional inverter, which no single-inverter
battery can do. `_solve_lp`'s constraint set therefore carries
`grid_topup_i + solar_absorbed_i + discharge_i ≤ power_kw/4` as one combined inequality
(two independent ones would not do), `rolling_day_ahead`'s execution-time re-clip inherits
the same combined-cap logic automatically (execution only clips down from a plan that
itself respects the combined cap), and `_check_conservation` and the day-ahead's own
inline conservation check carry a matching hard check. On this house's real data, the
annual LP never wants combined throughput above the cap even without this constraint:
simultaneous full charge and full discharge always wastes round-trip efficiency for no
bill benefit, so the cost-minimizing solution avoids it on its own, and the annual
headline figures of that era ($2,546.24/yr perfect-foresight save, $217.24/yr gap; issue
#40's power-split change later moved them to $2,545.39/yr and $217.39/yr, and issue
#240's priced charge rule then moved the heuristic side again, to today's $79.47/yr) are the
same with or without the constraint. The day-ahead case does move slightly: a single day's
local LP, optimizing over a much shorter horizon with a fixed starting SOC, finds the
combined cap binding on some days, moving day-ahead's save from $1,711.13/yr to
**$1,711.28/yr** (a $0.15/yr correction) and the purchasing-statement's "day-ahead worse
than the shipping policy" gap from $617.87 to $617.72. Instrumentation of the real data shows the
combined throughput topping out at exactly the power cap (2.875 kWh/interval = 11.5 kW ÷
4), never above it, in both the annual and day-ahead traces: the constraint closed a
modeling gap without materially changing the published figures. (Issue #40 later
generalized this combined cap to the real, asymmetric 5 kW charge / 11.5 kW discharge
rates and moved the day-ahead figure again, by a similar small amount and for a related
reason; see the next paragraph for the current numbers.)

**Issue #40: generalizing the combined cap to asymmetric charge/discharge rates.** Tesla's
own official 2025 Powerwall 3 Datasheet gives different continuous ratings for a single
unit's charge and discharge directions, 5 kW charge vs. 11.5 kW discharge (see
research/battery-research-notes.md), where the combined cap above assumed one shared
`power_kw` for both. The combined constraint is generalized to a normalized form,
`discharge_i/power_kw + (grid_topup_i+solar_absorbed_i)/charge_kw ≤ 1/4`, which reduces
algebraically to the symmetric constraint whenever `charge_kw == power_kw` (verified:
byte-identical artifact regeneration at the symmetric default). Splitting it into two
independent rows (`discharge_i ≤ power_kw/4` and
`grid_topup_i+solar_absorbed_i ≤
charge_kw/4` as separate inequalities) instead of one
combined row silently reintroduces the exact bug the combined cap exists to prevent
(simultaneous full-rate charge and full-rate discharge through what is physically one
bidirectional inverter); that variant fails to reproduce the committed artifact
byte-identically even at symmetric power (the day-ahead figure reverts to $1,711.13/yr).
The regression guards are `test_perfect_foresight_dispatch.py`'s
`case_solve_lp_combined_power_cap_row_is_normalized_not_two_independent_rows` and
`case_solve_lp_symmetric_normalized_row_is_bit_identical_to_the_fourth_pass_constraint`
(both inspect the real `A_ub` matrix handed to the solver directly and fail when the
two-independent-rows bug is reinstated), plus
`case_check_conservation_rejects_simultaneous_moderate_charge_and_discharge_that_only_
combined_check_catches`,
so this specific class of regression can't recur silently.
`case_solve_lp_does_not_choose_simultaneous_full_rate_charge_and_discharge_at_symmetric_
power`
is not a regression guard (an independent code review, PR #69, showed it still passes when
the bug is reinstated, because its specific scenario's own economic optimum avoids
simultaneous charge/discharge regardless of whether the combined cap is enforced: fixed
SOC boundary, free/unpriced ending SOC; see the test's own docstring for the full
mechanism). It is kept as a smoke check on `_solve_lp`'s basic behavior.

At the real 5 kW charge / 11.5 kW discharge rates (now this script's own production
default), the effect is small, **~$4/yr, ~0.23%** on the day-ahead persistence figure,
similar in kind to (though larger than) the symmetric combined cap's own $0.15/yr effect
above. Annual and day-ahead-perfect-horizon figures move by under $1 (from a $1-smaller
committed `published_save_usd` cross-check, not from the charge cap itself; see below). The
day-ahead persistence case is the one affected because its LP re-solves independently for
each of 365 days, each starting from a fixed real SOC where the annual solve has a
free-to-choose cyclic boundary: on a day whose starting SOC sits low enough that the
planning LP wants to recharge briskly, the real 5 kW charge cap (vs. the symmetric 11.5 kW
assumption) binds on some individual days, the same mechanism (a shorter, more
power-constrained per-day optimization) the symmetric cap's own $0.15/yr effect came from.
Current figures (this script's own production default, `charge_kw=5.0`): annual
perfect-foresight save $2,543.47/yr (gap $79.47/yr, 3.2% of the published policy's own
$2,464/yr saving, 96.9% of theoretical maximum captured); day-ahead persistence save
$1,714.12/yr; day-ahead perfect-horizon save $2,535.18/yr;
myopic-horizon effect $8.29/yr; forecast-error effect $821.06/yr; leak-sensitivity bound
$28.22/yr. The published `pw3` saving in `battery_dispatch_policies.json` moved twice
after that era — to $2,327/yr under issue #40's charge/discharge split, then to the priced-charge rule that now saves $2,464/yr
when issue #240 made it the published basis (§3.13) — which is why
`published_save_usd` above is neither $2,329 nor $2,328.

**The true optimum barely cycles more than the heuristic.** With gross flows preserved,
the LP's own cycling (1.06 cycles/day, 4,941.44 kWh discharged) is close to the published
policy's own 1.01 cycles/day, 4,710 kWh, a modest difference. The signed-net formulation's figure of 1.69
cycles/day, 7,922 kWh discharged was itself a symptom of the same bug: much of that
"extra" cycling was manufactured export and free-netted import that never had to
physically move through the battery at all.

**Day-ahead forecast (the realistic middle case): a disclosed underperformance, not a bug.** This
case commits to a full day's charge/discharge schedule in advance, planned against only a
persistence forecast: yesterday's actual house-net profile, time-of-day aligned, stands in
for tomorrow's forecast, including a forecast of which future intervals will fall
under the high-power exclusion (also persisted from yesterday's real mask; handing the planning LP the real
future mask would give it perfect advance knowledge and undercut the "forecast quality,
not perfect knowledge" premise, and roughly half of this house's true excluded high-power
intervals cannot be reliably anticipated by persistence). The real exclusion rule and
real SOC/power feasibility are both still enforced at execution regardless of what the
plan assumed. Forecast error: MAE 0.6682 kWh, RMSE 1.1766 kWh per 15-minute interval (a
sizable per-interval error). **Result: $1,714.12/yr saved, worse than the shipping
policy's $2,464/yr.**

**Isolating forecast error from the myopic planning horizon.** Each day's local LP fixes
SOC at the real start-of-day level but leaves it free at day's end; unlike the annual
solve's cyclic boundary, no value is placed on SOC held past midnight. Attributing
day-ahead's entire shortfall versus the true optimum to forecast pre-commitment therefore
needs a second, independent cause ruled out first: a day-ahead controller could
underperform even with a perfect forecast, simply because its planning horizon never sees
past midnight. `rolling_day_ahead(..., perfect=True)` runs the identical day-by-day
architecture (same SOC handling, same real bucket-offset carry-forward) but plans against
the real same-day data instead of a persistence forecast. Result: **$2,535.18/yr saved,
within $8.29 of the true annual optimum ($2,543.47/yr)**. That $8.29/yr is the
myopic-horizon effect on its own, holding forecast quality at perfect; the remaining
$821.06/yr (of the persistence run's total $829.35/yr shortfall) is attributable to
imperfect forecasting, holding the horizon fixed at one day. The horizon confound is small
on this house's data; the day-ahead case's underperformance is almost entirely a
forecasting problem. Mechanism for the forecast cost: pre-committing to a schedule the day
before hard-caps how much the battery can discharge at each interval to whatever the
forecast anticipated (`discharge_i ≤ forecast_imp0_i` during planning); when reality
diverges, which it does substantially every day, that cap forecloses value the shipping
policy's simpler real-time reactivity (react to whatever import is actually happening
right now, with no schedule to be wrong about) does not give up. The day-ahead run also
ends the year holding 5.49 kWh of un-cashed-out SOC (vs starting near 0), a secondary
symptom of the same limitation.

**Disclosed leakage: day 0 and DST-mismatched days.** 4 of 365 days have no same-length
day to persist from (DST transitions) and fall back to their own actual data for that day
only. Day 0 has the same problem for a different reason: its "prior day" (day 364 of the
same year, via the wraparound convention) is, chronologically, 364 days in the future
relative to day 0's own true position; a single year of data has no real prior year to
draw a persistence source from. Day 0 is therefore tracked with the DST days
(`n_days_with_leaked_future_information` = 5), excluded from the forecast-error
statistics, and disclosed with a quantified bound (`leak_sensitivity_usd`): re-billing
with those 5 days' dispatch replaced by no battery action at all changes the reported
day-ahead save by **$28.22/yr**, small next to the $829.35/yr gap it sits inside, so the
leak is bounded and does not materially affect the headline figure.

**Bucket netting carries the real month-to-date position forward.** Each day's bucket-net
constraint is offset by the already-realized net position accrued earlier the same month
in that bucket (it is the past, never a forecast), via `_solve_lp`'s optional
`bucket_offsets` parameter (default zero, exactly correct for the annual solve, where
every bucket starts empty). A day-ahead controller has this information; it is not a
forecast quantity. Resetting every bucket to zero at the start of every day's local LP
would discard it and conflate forecast error with an avoidable loss of already-known
information. The offset reaches the LP objective directly: a synthetic +100 kWh offset
shifts a test LP's objective by the expected ~$50
(`analysis/test_perfect_foresight_
dispatch.py`). This mechanism leaves the gross-flow correction to the headline day-ahead figure unchanged, but it is an independently tested correctness property of the
day-ahead planning LP.

**Purchasing statement.** The shipping policy already captures **96.9% of the theoretical
maximum** at this hardware; a $79.47/yr optimality gap is small next to the $2,464/yr it
already saves, so there is not much room for any controller, however smart, to add. A
naive day-ahead pre-committed schedule based on simple persistence forecasting is not a
reliable way to capture more of that gap and can do worse than the shipping policy
($749.88/yr worse, in this case). Against the annual optimum the day-ahead run falls
$829.35/yr short, and that gap is almost entirely a forecasting problem
($821.06/yr), not a planning-horizon problem ($8.29/yr), so a longer planning horizon
alone would not fix it either. No shipping product changes the controller, only the
hardware, so closing the small remaining gap is a firmware/software question, but this
data does not show that "add a day-ahead forecast" is the answer; the shipping policy's
simpler real-time reactivity is, on this evidence, the safer choice.

**Output** `data/perfect_foresight_dispatch.json`. Registered in
`test_scripts_runnable.py` under `CI_RUNNABLE` (needs only `usage.csv` via
`behavior_rebuild.load()` and `household.yaml`; its optional cross-check against
`battery_dispatch_policies.json` is read-only and skipped gracefully if absent, so
synthetic CI inputs run it cleanly).

**Tests** `analysis/test_perfect_foresight_dispatch.py`, 28 cases: synthetic-frame unit
tests of the bucket assignment (matches `bill_nem_monthly`'s own grouping), the core LP
solver (a same-bucket case where netting alone correctly leaves the battery idle; a
two-bucket case that forces physical battery use since netting cannot substitute for it
across buckets, a case that asserts nonzero charge/discharge on both buckets, without
which a regression that disabled the battery entirely would pass: with the bounds
monkeypatched to (0,0), 17 of the 18 cases then in the file still passed; EV-exclusion
enforcement; both SOC boundary modes; the bucket-offset mechanism reaching the objective
by the expected amount; and that the combined-throughput power-cap row in `A_ub` binds
`grid_topup`, `solar_absorbed`, and `discharge` together, a structural check on the
constraint matrix itself since the real data's own economics never push combined use above
the cap, so a purely behavioral assertion would pass even with the row removed), the
gross-flow-preserving conservation checks (simultaneous real import/export allowed,
manufactured export and over-discharge both caught, wasteful single-flow simultaneous
charge/discharge still caught, and the same combined-power-cap violation caught by
`_check_conservation` directly), and the day-ahead forecast machinery (cyclic persistence
for day 0, energy conservation, SOC bounds under heavy load, a nonzero real prior-day
contribution to a bucket the next day also touches, `perfect=True` reporting exactly zero
forecast error and reacting to a same-day spike a persistence forecast would have missed,
and the real high-power exclusion enforced at execution even when a forecast-based plan,
blind to a real future high-power spike, would otherwise have discharged into it) need no
private archive at all; cases requiring the $0.000001 agreement with `rates.bill_nem`, the real
annual solve's conservation and cyclic closure, the
day-ahead-never-beats-perfect-foresight bound (day-ahead vs the shipping policy is deliberately not
asserted either way; it is a disclosed finding, not a test assumption), the
perfect-horizon variant never beating the true optimum, the leak-sensitivity bound staying
small on the real measured year, and byte-identical regeneration gate on
`_require_archive()` and SKIP with the reason named when this checkout lacks `private/`.

### 3.24 `analysis/tou_structure_stress.py` — stress-testing the tariff STRUCTURE, not the rate level (`data/tou_structure_stress.json`)

**Why this is a different sensitivity than §13's escalation ladder.**
`battery_dispatch_
policies.escalation()` (§13, index.html's "Battery payback vs rate
escalation" table) holds the TOU window shapes fixed and varies how fast $/kWh prices
rise. Issue #14's premise: for a battery with a 10-15 year horizon, a redrawn window
boundary (on-peak starting an hour earlier, the midday super-off-peak window narrowing)
changes the arithmetic more than any plausible escalation rate, and it was completely
unmodeled. This script holds today's prices fixed and varies the window shapes instead:
on-peak start/end, the weekday midday super-off-peak window, and the summer-season month
set.

**Corpus check first (the issue's own first acceptance criterion).** Before inventing
hypothetical scenarios, the household's own bill corpus was checked for a structural
change that already happened. It has one: `tou_audit.py`'s `refit_changeover()`
independently fits the changeover day for the weekday 10am-2pm window from statement
residuals (35.4 kWh unexplained assuming no changeover, 0.5 kWh assuming one). The fit
ties on three days, 2026-02-28, 2026-03-01 and 2026-03-02, and does not select one of
them; `tou_audit.MIDDAY_SOP_START` is set to 2026-03-01. Before the changeover those
hours were off-peak; after, super-off-peak. That is exactly the shape of the "midday super-off-peak narrowed"
scenario, so that scenario reverts to the pre-2026-03-01 structure directly: measured,
in-corpus precedent. `lifetime_payback.py` separately hardcodes a third, older window
shape (`_per_old`: weekday midday SOP only in March/April, before 2026-03-01) for its multi-year valuation,
but unlike the 2026-03-01 change, no `tou_audit.py` function scores that March/April window against a bill, and
the bill corpus here only starts 2024-05-25. It is noted as a lead for a future audit and
is not treated as measured precedent.

**The other three scenarios have no in-corpus precedent**, so each cites external, checked
grounding instead of inventing a number, per the issue's own instruction to label an
ungrounded scenario hypothetical:

- **On-peak widened** (16-21 → 14-21, 5h → 7h) and **on-peak shifted later** (16-21 →
  17-22) both draw on the same real, checked history: SDG&E's own on-peak window was
  **11am-6pm (7 hours)** for roughly 30 years before the CPUC's **March 2019** mandated
  default-TOU transition moved it to today's 4-9pm (5 hours), explicitly to track the
  evening "duck curve" net-demand peak as rooftop solar grew (KPBS "SDG&E's New
  Time-Of-Use Plan Explained", Jul 2019; Utility Dive "California utilities prep nation's
  biggest time-of-use rate roll-out"). Widening tests a partial reversion toward that
  historical width (7h, though not the historical clock hours, 11-18); shifting later
  tests a further, smaller move in the same direction the 2019 transition already moved
  (16-21 → 17-22, a further step in the same direction, not the transition's own endpoint). The direction is precedented;
  the specific magnitude modeled in each case is a bounding choice. Both are labeled
  **historically motivated**, a tier below **measured**: the direction and mechanism are
  real precedent, but neither scenario's own clock hours were ever themselves observed.
- **Summer season extended** one month (Jun-Oct → Jun-Nov) has **no precedent**: SDG&E's
  summer is already longer than PG&E's or SCE's (5 months vs 4 each), and no CPUC
  proceeding defining a longer season turned up in a direct check. Labeled
  **hypothetical** in both the artifact (`precedent: "hypothetical"`) and the report
  prose, motivated only by real (if not yet regulatorily acted-on) evidence that
  California's fire/heat season is measurably lengthening into the traditionally cooler
  months (NOAA/Yale Climate Connections coverage of the Jan 2025 LA fires; Scripps
  Institution of Oceanography Santa Ana wind-timing research): a directional motivation,
  not a settled precedent.

**Mechanics: no changes to `rates.py`, `behavior_rebuild.py`, or
`battery_dispatch_
policies.py`.** `rates.py`'s canonical `period()`/`period_at()` remain
the single source of truth for the current tariff. `period_variant()` in the new script is
a parametrized generalization (`on_start`, `on_end`, `weekday_sop_windows`,
`weekend_sop_end`), and `test_tou_structure_stress.py` checks that it reproduces
`rates.period` exactly at today's own parameters, across a fine hour grid, both day types.
`assign_structure()` builds a scenario's own `p`/`seas` columns on a copy of the real
measured year; Consumption/Generation (physical reality) never change, only which TOU
bucket each interval is billed under. Because
`behavior_rebuild.build_sop_index/shift_ev/shift_house` and
`battery_dispatch_policies.
run_batt` already read `p`/`hour`/`seas` off the frame they
are given instead of importing `rates.py` directly, re-running them against a scenario
frame naturally re-derives the EV shift's destination window and the battery's discharge
windows under that scenario's own structure, with zero code changes in either module.
(This module's own hardcoded "on"/ "off"/"sop" string constants, by design a parametrized
alternative to the canonical rule, pass `test_scripts_runnable.py`'s
`case_tou_assignment_comes_from_the_canonical_
module` check via its `imports_loader`
branch, since the script does import `behavior_rebuild`; the dedicated reproduction test
above is the actual correctness guarantee.)

**The three reported numbers, per scenario, and the combined verdict.** Each scenario
reports `baseline_delta_usd` (change to the no-behavior, no-battery bill),
`behavior_save_
delta_usd` (change to the EV-shift-only saving, 100% compliance), and
`battery_marginal_
delta_usd` (change to the published price-aware battery's marginal
saving on top of the shifted load). All three are recomputed fresh for the current
structure inside this same script (none is read from a sibling artifact), so every
comparison is apples-to-apples on identical code and identical physical data. A combined
`total_package_impact_usd = baseline_delta -
behavior_delta - battery_delta` answers
"which structural change moves the signed balance most, and by how much": the change in
the signed annual credit balance before settlement of a fully-optimized household (EV
shift + price-aware battery) under that scenario, holding physical usage fixed. It is not
a change in what the household pays.

**Every dollar figure is a signed credit balance before settlement, not a payable bill.**
The artifact states this in `quantity_label`: each `*_usd` figure is a signed annual
credit balance before annual settlement (the sum of the 13 signed monthly balances from
`rates.bill_nem`, one per calendar month that the modeled year touches;
`monthly_balances_summed` 13), or a change in one. `settlement_modeled` is false and
`payable_bill_after_settlement` is `not_determined`: the script applies no annual true-up,
no credit forfeiture and no minimum charge. A negative `total_package_impact_usd` is a
lower signed balance. It is not a payable-bill reduction of that size.

The artifact compares each post-package balance with one floor, `annual_fixed_charge_usd`
$289.60 (`rates.BSC` × the billing days of the modeled year). Per scenario it writes
`post_package_signed_balance_usd`, `post_package_balance_minus_fixed_charge_usd` and
`post_package_balance_below_fixed_charge`; the current structure carries the same three in
`current_balance_diagnostics` ($1,300.81, $1,011.21 above the floor).

| Scenario | Change in signed balance | Post-package signed balance | Balance minus fixed charge |
|---|---|---|---|
| On-peak widened | −$522.93 | $777.89 | +$488.29 |
| On-peak shifted later | +$136.25 | $1,437.06 | +$1,147.46 |
| Midday super-off-peak narrowed | −$1,397.83 | −$97.01 | −$386.62 |
| Summer extended | −$0.81 | $1,300.00 | +$1,010.40 |

`scenarios_with_balance_below_fixed_charge` names one scenario, `midday_sop_narrowed`. Its
post-package balance is a net credit of $97.01, $386.62 below the fixed charge. What the
household pays in that case is not determined, because the settlement of a credit balance
is not modeled.

**Independent cross-check.** The current-structure figures this script recomputes from
scratch ($4,901.38 baseline, $1,222.26 behavior save) agree with `behavior_rebuild.json`'s
scenario (a) to the cent, an independent proof that the reused pipeline (`shift_ev`) is
wired correctly (`test_tou_structure_stress.py`). The battery marginal ($2,378.30) is
deliberately $0.80 off the single-pass post-behavior MID figure ($2,377.50,
`uncertainty_results.json` `calibration.mid_nominal_single_pass`;
`battery_dispatch_policies.json` rounds it to $2,378); see the steady-state boundary
paragraph immediately below for why.

**Steady-state battery boundary.** `run_batt` always starts at `soc0=cap/2` and runs the
year once: a one-time year-1 boundary condition, not a steady annual cycle, the same issue
`battery_sizing_curve.py`'s capacity sweep corrects with `_steady_state_run` (§3.22). Left
uncorrected here, a scenario whose altered window shape happens to leave the battery
meaningfully fuller or emptier at year's end than another scenario would fold un-costed
"free" starting charge or un-recovered "stranded" ending charge into the very delta this
script exists to report. Measured before the fix, the boundary drift (ending SOC minus
starting SOC) was 6.054-6.056 kWh across the current structure and all four scenarios,
nearly identical regardless of scenario, unlike issue #12's sweep across capacities, where
the drift's magnitude itself varied with capacity. The script corrects it anyway, on this
project's own rule that "a fix that barely moves the numbers can still be the correct
fix": `_steady_state_battery()` is a local reimplementation of
`battery_sizing_curve._steady_state_run`'s convergence loop (iterating `run_batt`, feeding
each pass's ending SOC forward as the next pass's starting SOC, until they converge to
within 0.01 kWh), local because importing that module's underscore-prefixed internal
helper across a script boundary is not this repo's convention. **Result: every scenario's
own `battery_marginal_
delta_usd` and `total_package_impact_usd` are unchanged to the
cent** (the near-identical boundary drift across scenarios cancels almost entirely in the
differencing); only the current structure's own absolute battery marginal moved, from
$2,377.50 (the one-shot figure) to $2,378.30 (the steady-state figure), an $0.80
correction, confirming the boundary artifact was real but immaterial to every published
dollar figure in this section.

**Result: a counterintuitive finding, checked against the physical data.** On-peak
shifting later raises the signed annual credit balance before settlement the most
(**+$136.25/yr**, with the EV shift and battery applied; `worst_scenario`). This is a
change in a signed balance, not a cost to the household; the change in the settled payable
amount is not determined. The cause is physical: the
newly-captured evening hour (9-10pm) is pure grid import with no solar to offset it (731.8
kWh imported, 0 kWh exported in that slot across the measured year, every day of the week;
the on-peak window applies daily, weekends included). Widening on-peak and narrowing the
midday super-off-peak window each lower this household's signed balance before settlement
(−$522.93/yr and −$1,397.83/yr; the second is not a payable-bill reduction, see the
table above): both reclassify hours when this household is a heavy net exporter
(10am-4pm weekday: 6,508 kWh exported vs 459 kWh imported across the 10am-4pm weekday
window in the measured year) into periods with a materially higher export credit rate, a
windfall a grid-dependent household would not see. This inverts the naive "wider/narrower
window = worse" intuition for a net-exporting solar household specifically; the
import/export figures above are the evidence. The summer extension is roughly neutral
(−$0.81/yr).

**Tests** `analysis/test_tou_structure_stress.py`, 26 cases, including hand arithmetic
for the balance diagnostics, the quantity label and `settlement_modeled` false, and the
committed flag on the midday scenario: `period_variant` reproduces
`rates.period` exactly at CURRENT's parameters; `assign_structure` preserves physical
load; each scenario's window reclassification checked directly (midday-narrowed reverts
weekday 10-14 to off-peak while leaving 0-6 and on-peak alone; widened reclassifies 14-16;
shifted-later drops 16-17 and picks up 21-22; summer-extended reclassifies only November);
`run_batt`'s discharge window tracks a scenario's own on-peak reassignment and not the
hardcoded clock hours (a synthetic fixture places a single >=2.5 kW spike at a slot that
changes on/off status between structures, isolating the discriminating case so an unfixed
bug fails instead of passing vacuously); every scenario's precedent label is one of
measured-in-corpus/historically-motivated/hypothetical (the "historically motivated" tier
is distinct from "measured," for a scenario whose direction is real precedent but whose
exact magnitude was never itself observed), the summer-extension scenario specifically
must be hypothetical, and the midday-narrowed scenario specifically must be measured,
in-corpus; the midday-narrowed precedent note cites `tou_audit.MIDDAY_SOP_START` live and
not a hand-copied date; `total_package_impact_usd` is the exact hand-derived combination
of the three deltas; every scenario's EV shift conserves energy; the steady-state battery
boundary converges (soc0 approx soc_final within STEADY_STATE_TOL_KWH) for the current
structure and all four scenarios on the real measured year; the current-structure
recomputation matches the committed sibling artifacts; the committed `worst_scenario` is
the true argmax on the real measured year; and byte-identical artifact regeneration.

**Output** `data/tou_structure_stress.json`. Registered in `test_scripts_runnable.py`
under `CI_RUNNABLE` (needs only `usage.csv` via `behavior_rebuild.load()` and
`household.yaml`; unlike `perfect_foresight_dispatch.py` it reads no sibling artifact at
all, only recomputing its own current-structure baseline fresh, so there is no optional
cross-check to skip).

### 3.25 `analysis/uncertainty_propagation.py` — putting an error bar on the recommendation: a 7-input Monte Carlo that reproduces the old 3-input one as a verified special case (`data/uncertainty_results.json`)

**Why the old Monte Carlo was not enough (issue #15).** `deep_analyses.py`'s `monte_carlo`
block draws three inputs (rate escalation, battery capacity fade, install cost) around one
point base case (`post_behavior.mid.battery_marginal`). That is real uncertainty
propagation, but it is not the uncertainty this project has actually measured elsewhere:
issue #4 found the escalation trend itself "not determined" (`data/tou_spread.json`'s
`per_period.summer/winter` verdicts: a structural break, not a survives-scrutiny trend);
the three-way production validation (`data/threeway_production_validation.csv`) shows two
production series (PVOutput and the Enphase record) whose annual totals differ by about 2%,
and whether those two series are independently sensed is not determined; the soiling analysis (`data/soiling_results.json`) has two different rate
estimates depending on which evidence window is trusted ("split evidence" in its own
words); round-trip efficiency is a nameplate spec, never independently measured here; and
the battery-marginal base case is itself conditional on an EV-charging behavior shift
persisting, which is a real, previously unquantified risk. This script draws all seven of
those inputs and reports the payback/NPV question as a probability distribution instead of
a point estimate, without editing `deep_analyses.py` or its artifact (both stay
byte-identical; this script never imports `deep_analyses.py`).

**The seven input distributions and their evidential basis:**

| Input | Distribution | Evidential basis |
|---|---|---|
| Escalation | Uniform(0%, 12%) | **Estimated.** `data/tou_spread.json`'s `battery.uniform_ladder` bounding range (3/5/8/12%); the escalation trend itself is "not determined" in that artifact, so this is a bounding scenario range, not a measured rate. Floor kept at the old model's 0%; ceiling asserted at build time to equal the ladder's own top scenario, so a future `tou_spread.json` regeneration cannot silently drift out of sync. |
| Degradation (battery capacity fade) | Uniform(0.5%, 2.5%)/yr | Manufacturer (Powerwall 3) warranty degradation curve, unchanged from the old Monte Carlo. This is battery fade. The report does not determine the separate solar panel degradation rate; see index.html §9 and §3.26 below. |
| Install cost | Uniform($12,500, $17,000) | **Assumed.** An installed-price range, the same bounds as the `deep_analyses.py` Monte Carlo (§3.5). No site quote exists (`data/package_results.json`, `site_constraints.connection_quote_present` false), and no committed source derives the two bounds. |
| EV-behavior persistence | Beta(2,1) compliance fraction *c*, mean 0.667 | **Estimated.** Blends `battery_dispatch_policies.json`'s pre-behavior marginal (the published `pw3` save, *c*=0) and post-behavior marginal (`post_behavior.mid.battery_marginal`, *c*=1), the only two compliance points the pipeline computes. This is a modeled, not-yet-implemented change (§7 recommends it as a pending action, "do it this week"; this household has not sustained it), which is why the prior is the mild Beta(2,1) and not a more confident Beta(4,1). The mild skew toward *c*=1 reflects only the indirect evidence that ~80% of this household's EV charging already lands in favorable windows unshifted (2,618 of ~13,100 kWh/yr currently mis-timed, per `behavior_rebuild.py`'s own session detection). |
| Soiling / production loss | Triangular(0, 0, lossB) | `data/soiling_results.json`'s two named, different scenarios, reframed relative to the observed baseline: the Green Button `Generation` column is this year's actual, already-soiled production, and scenario A **is** "this year's evidence", so the observed data already embeds roughly scenario A's own loss, and scaling it down by scenario A's raw loss fraction would double-subtract that loss. `lossB` = the incremental further loss (as a fraction of measured annual generation) to reach `scenario_B_2024_cleaning_evidence`'s worse, dirtier rate, relative to that same observed baseline, never scenario B's raw loss applied on top of an already-reduced series. Converted into a battery-saving derate via a calibrated sensitivity (below). |
| Round-trip efficiency (RTE) | Uniform(85%, 95%) | **Engineering estimate** around the Powerwall 3 nameplate 90% round-trip spec (`battery_dispatch_policies.py`'s `ETA = sqrt(0.90)`); no independent RTE measurement exists in this repo for this household. |
| Production measurement spread | Normal(mean 1.0, sd ≈2.05%) | **Assumed sensitivity, not a measured error distribution** (`inputs.production_measurement_spread.stats.prod_sigma_status`). The sd is set to one number: the absolute relative difference between the PVOutput and Enphase full-year totals in `data/threeway_production_validation.csv` (365 days, ≈2.05%; the larger day-to-day relative std is ≈2.8%, and the artifact records both). One observed difference cannot estimate a standard deviation. It bounds the true production error only if the two series are independently sensed, and that is **not determined** (`stats.source_independence`): nothing in this repository establishes how the PVOutput series is acquired relative to the Enphase record, and a shared instrument hides a shared error. The CSV's `meter_derived` column is an arithmetic check, not an independent sensor, and this script does not read it. The draw is routed through the same calibrated generation-sensitivity as soiling (`soil_slope_loss`/`soil_slope_surplus`, below), never applied as a direct 1:1 multiplier on the dollar saving: a production-measurement discrepancy and a soiling-driven generation change are uncertainty about the identical physical quantity, so an equal-fraction change from either source must move the saving identically, provided it is on the same side. A shortfall from either source routes through `soil_slope_loss`; a surplus from either source routes through `soil_slope_surplus` (issue #89; the two are separate numbers because `scale_production()`'s loss/surplus reallocation is asymmetric by physical design). A 1:1 response would overstate this lever's swing roughly 1/`soil_slope`-fold. |

**Calibrating the RTE and soiling saving-sensitivity from the real engine.** The script
does not guess how much a change in round-trip efficiency or a soiling-driven generation
loss moves the battery's marginal saving; it reruns
`battery_dispatch_policies.run_batt`/`.billed` (imported read-only, never edited) at RTE ∈
{0.85, 0.90, 0.95} and generation scaled by {1, 1-lossA, 1-lossB}, on both the pre- and
post-behavior load: six to eight real dispatch reruns. `ETA` is a module-level constant
`run_batt` reads by name at call time, not a function parameter, so a temporary
`battery_dispatch_policies.ETA = ...` override for one calibration call (restored
immediately after) changes its behavior without editing the file. Each lever's no-battery
baseline bill is recomputed at the same generation scale as its battery run; billing the
scaled-generation battery run against an unscaled-generation baseline folds the direct
cost of lost solar into what is supposed to be an isolated battery effect and pulls the
soiling slope sharply, spuriously negative. A linear factor(x) = 1 + slope·(x - nominal)
is fit by least squares to each lever's points, kept separate per side (issue #107; see
"Mid/pre slope averaging" below). The two sides' slopes land close together (e.g. RTE
+0.497 vs +0.535 per unit RTE), but each side's own slope is applied to that side's own
nominal value first, and the two dollar results are then blended by `c`. Soiling is
likewise two slopes, a loss side and a steeper surplus side (issue #89):
`soil_slope_loss_mid` +0.1391/`_pre` +0.1037, `soil_slope_surplus_mid` +0.1967/`_pre`
+0.1620 at this household's calibration. At this household's real `lossB` (5.28%, the
Monte Carlo's actual 0-`lossB` range), the four slopes move the battery marginal by
roughly 0.55–1.04% at the top of that range, `soil_slope_loss_pre` the smallest effect,
`soil_slope_surplus_mid` the largest. Every calibration point runs `run_batt` to a
converged, steady-annual-cycle SOC boundary (iterating with each pass's ending SOC fed
forward as the next pass's starting SOC until they agree within 0.01 kWh) instead of a
single pass from a fixed `cap/2` start, the same boundary treatment
`tou_structure_stress.py`'s own `_steady_state_
battery` applies for issue #14,
reimplemented locally here. This nominal recomputation (`pre_nominal` $2,463.36,
`mid_nominal` $2,378.30) legitimately differs from `battery_dispatch_policies.json`'s own
committed figures (the published `pw3` save $2,464, `post_behavior.mid.battery_marginal`
$2,378)
by ~$1-2, the known, expected size of the steady-state-vs-single-pass difference and not a
stale artifact, so the build-time cross-check instead recomputes a separate single-pass
figure (`pre_nominal_single_pass`/ `mid_nominal_single_pass`, using
`battery_dispatch_policies.py`'s own single-pass method exactly, which that module is out
of this issue's scope to change) and compares that against the committed artifact within
$1, raising `SystemExit` on disagreement, the same fail-loud convention
`deep_analyses.py`'s own `_base_save()` uses for a stale sibling artifact. Both figures
and the reasoning are recorded in the artifact's own
`calibration.steady_state_vs_
single_pass_note` field.

**Gross production reconstructed from SAM 8760, not net export (issue #60, resolved).**
The Green Button `Generation` column is net grid export, not gross PV production, since
self-consumed solar never crosses the meter. Scaling that column directly by a loss/noise
fraction understates both the soiling and production-measurement-spread slopes, because
the self-consumed share of any lost production is invisible to it.

`reconstruct_gross_production()`/`scale_production()` do the reconstruction. Four
properties of theirs matter, and none of them is visible to the algebraic
energy-conservation check (which verifies that the reallocation's own arithmetic is
self-consistent, never that `P` means the right physical thing or that an allocation is
otherwise physically sound):

**SAM data identity.** The two staged Enphase SAM 8760 exports (`samA.csv`/`samB.csv`) are
the assumed hourly load input that `threeway_production_validation.py`'s own
`load_sam_hourly()` reads, not a direct production series. The saved single-column
files do not establish the physical sensing point or installed consumption CTs.
Assigning their raw hourly value straight to `P` (production) would claim ~29,866 kWh/yr
of PV production against this repo's own validated `meter_derived` total of 16,459.2
kWh/yr, an ~82% overstatement. Gross production is instead derived per hour via the same
identity `threeway_production_validation.py`'s own `derive_daily()` uses,
`pv_hour =
max(sam_load_hour - import_hour + export_hour, 0.0)`, computed from this
script's own already-loaded 15-minute data grouped into hours (reimplemented locally per
this repo's established convention for this exact situation, instead of importing across
the module boundary).

**Intra-hour split.** A flat `pv_hour / N` split across each hour's intervals ignores real
intra-hour shape and produces a physically impossible negative implied household load on
407 of 35,040 intervals. Each net-exporting interval within an hour therefore gets its own
net export as a floor first, and only the hour's remaining production is spread evenly
across all its intervals. This still sums to `pv_hour` exactly, and it keeps the
diagnostic implied-load figure non-negative everywhere it is mathematically possible to
(zero deficit hours exist anywhere in this household's real measured year).

**DST clock alignment.** The SAM 8760 export is a flat 24-hours-a-day grid, never adjusted
for DST (this repo's own documented fact: `service_headroom.py`'s "DST" section,
`threeway_production_validation.py`'s own `dst_dates_in()` exclusion), while Green Button
`d` is true wall clock (23 real hours on the spring-forward day, 25 on fall-back). Joining
the two by bare `(date, hour)` on either transition date silently pairs SAM's flat-clock
hour against the wrong real wall-clock hour for ~48 of 35,040 intervals a year. The script
handles it the same way this repo's own precedent does: the two DST transition dates are
excluded from the SAM join entirely, with a conservative, explicitly-labeled fallback
(`P =
max(net, 0)`, i.e. no self-consumption modeled for those ~48 intervals) in place of
a misaligned join for 2 days out of 365. This reconstruction lands at 16,521.4 kWh/yr,
0.4% from the validated 16,459.2 kWh figure; the gap is fully explained by covering 363
non-DST days (this script's own measured window minus the two DST-fallback dates) against
that validation's own stricter, differently-scoped 363-day window, and is not a
discrepancy to chase further.

**Import never decreases under a production loss.** Reallocating in `scale_production()`
via `D`/an "overlap" component (2,206 of 35,040 intervals with simultaneous import and
export) scaled proportionally with `gen_scale` correctly lets export shrink on a
net-importing overlap interval, but it also lets import shrink on a net-exporting overlap
interval whenever export alone has enough margin to absorb the whole loss, which is
physically backwards: less production available can only require the same or more grid
draw to meet a fixed load, never less. Worked example:
`P=5, imp0=1, gen0=4, gen_scale=0.8` should reduce export from 4 to 3 while leaving import
at 1 exactly (a 1 kWh loss, smaller than the 4 kWh export margin, fully absorbed by export
alone); the overlap-scaling version instead produces export 2.8, import 0.8, importing
less after a production loss. The model the script uses is simpler and needs no
`D`/"overlap" in the core math at all: a shortfall (`loss = P * (1 - gen_scale)`) reduces the real measured export (`gen0`) directly,
floored at 0, with only the excess spilling into import, which is otherwise untouched
(monotonic in `gen_scale` by construction, never negative for a loss). Export is tied to
production, so it absorbs a shortfall first, however much of it exists, including any
simultaneous-flow portion, since `gen0` already is the gross export for that
interval.

**One pair of meter channels per scenario.** `marginal(imp_base, gen_base, ...)` takes
the import and export channels of one scenario together. The pre-behavior runs read the
recorded pair. The post-behavior runs read the pair that
`battery_dispatch_policies.free_fix_channels()` returns: load that the free fix adds to
an interval reduces the export recorded there before it raises import (§3.8), so the
post-fix export is lower than the recorded export wherever shifted load meets surplus
(70.5 kWh in the year, `post_behavior_channels.kwh_met_by_recorded_export`). No
post-behavior run pairs the shifted import with the recorded export. The shifted load is
routed first and production is scaled second. `scale_production()`'s docstring states
when the other order gives the same two channels, and `test_uncertainty_propagation.py`
holds a hand-built interval for each side.

**The correction, quantified and energy-conservation-checked.** At this household's own
`lossB` (5.28%), the lost 872.2 kWh/yr splits into 790.7 kWh less export and 81.6 kWh more
import (the two sum to the total lost, exactly, to a fraction of a kWh:
`calibration.production_reconstruction.energy_conservation_check`). ~9% of the lost energy
was being self-consumed, invisible to export-only scaling entirely, and it increases
import (billed near the full retail rate) instead of only reducing export (billed at the
lower NEM credit rate), which confirms the issue's own "likely understates" hypothesis
with a specific, quantified mechanism. The artifact preserves the historical export-only slope, 0.0561, and reports a
current loss-side slope of 0.1391 (`old_vs_new_soil_slope`), about 2.5 times larger.
Their different billing/model vintages mean this comparison does not isolate the
original fix's effect. The current `soil_slope_mid * lossB` product is about 0.73%. At the original issue #60 resolution, the corrected calibration made a modest change
to the then-published Monte Carlo (soiling/production-measurement-spread remain low-swing tornado
levers, dominated by install cost, escalation and degradation): median payback unchanged
at 5.8 yr, p10 unchanged at 5.1 yr, p90 narrows slightly from 6.9 to 6.8 yr, 10-yr NPV
median rises from $7,474 to $7,510 at 4% discount ($4,318 to $4,359 at 7%). Those are historical effect sizes; current Monte Carlo results use the artifact's
current output fields below.

**Two-sided soiling/production-measurement slope (issue #89, resolved).** A single
`soil_slope` fit from one loss-side dispatch rerun (`gen_scale = 1-lossB`) and applied
linearly to both directions in `save1_of()`, to a `loss` (soiling, always ≥0) and a
`prod_noise`-implied `(1 - prod_noise)` (production-measurement, either sign), was exact
before issue #60 (the old `gen0*gen_scale` scaling was linear in `gen_scale`, so
extrapolating its own fitted slope cost nothing). Issue #60's `scale_production()` is
deliberately asymmetric (a loss reduces export first; a surplus reduces the scenario's own
import first, self-consumption absorbing it, before spilling into more export), so
extrapolating the loss-fit slope to the surplus side is no longer exact.
`dispatch_calibration()` therefore reruns a real third dispatch point at the mirrored
surplus scenario (`gen_scale = 1+lossB`) every regeneration and fits `soil_slope_surplus`
from it directly: two separate 2-point fits (`{nominal, loss}` and `{surplus, nominal}`),
not one 3-point line through all three, since the physical relationship is piecewise.
`save1_of()` selects `soil_slope_loss` or `soil_slope_surplus` by the sign of its input
(`np.where`, vectorized-safe for both the Monte Carlo's array draws and
tornado()/escalation_downside_sensitivity()'s scalar calls). At this household's own
`lossB` (5.28%), the current surplus-side slope is 0.1967 and the loss-side slope
is 0.1391, a ratio of about 1.41. Extrapolating the loss-side fit predicts $2,360.83
against a modeled surplus dispatch result of $2,353.60. The artifact records a
$7.23 gap, 0.30% of the nominal marginal value, before displayed-value rounding
(`calibration.production_reconstruction.surplus_slope_fix`). The separate surplus
fit removes that extrapolation gap by construction. A smaller residual from averaging
mid/pre slopes is treated separately below; neither check is a measured household saving.

**Combining loss and prod_noise before selecting a slope side.** `loss` and `prod_noise`
both perturb the same physical quantity (true generation relative to nominal). Applying
them as two independent multiplicative factors, each separately selecting its own slope
side by its own sign, is exact while both sides share one slope (pre-#89), but with
different loss/surplus slopes it introduces a first-order spurious bias whenever the two
draws partially offset (e.g. a soiling-loss draw coinciding with an equal-and-opposite
production-measurement-surplus draw). Quantified at this household's real
`prod_sigma`/`lossB` via a 2M-draw simulation: a +0.28% mean bias across the Monte Carlo's
own draw distribution, so the bias is present across the Monte Carlo's actual draws. The
script combines the two into one exact shortfall variable before any slope is selected:
`true_relative_generation = (1 - loss) * prod_noise`, so `combined_x = loss + x - loss*x`
where `x = 1 - prod_noise`: one slope side, one factor. The recorded historical figures (swing 0.0761 yr, NPV $7,496/$4,357) describe this
combined version at issue #89's resolution; issue #107 (below) shifts them once more, and that paragraph carries the
current published values.

**Mid/pre slope averaging (issue #107, resolved).** Averaging every slope-based lever
(`rte_slope`, and after issue #89 `soil_slope_loss`/`soil_slope_surplus`) across the mid-
and pre-behavior calibration runs into one value, then applying it to the already
`c`-blended `base_marginal = c*mid + (1-c)*pre`, uses a slope that is half pre-behavior at
`c=1` (pure post-behavior), so the real mid-only calibration point is never exactly
reproduced, and symmetrically at `c=0`. Quantified at this household's real soil-surplus
point in the current artifact: the averaged-slope prediction is $2,355.78 against
the modeled dispatch result of $2,353.60, a $2.18 difference between displayed
values (about 0.09%). `save1_of()` now applies each
side's own slope to that side's own nominal value first (`mid*factor_mid`,
`pre*factor_pre`), then blends the two resulting dollar figures by `c`
(`c*mid_adjusted +
(1-c)*pre_adjusted`), instead of blending the two marginals before
applying one averaged factor. Because `soil_slope_loss`/`soil_slope_surplus` are each fit
from an exact 2-point line (`{nominal, loss}` or `{surplus, nominal}`), this makes
`save1_of()` reproduce the real soil calibration points exactly at `c=1`/`c=0`, to a
residual of 0.0 (to float precision) at this household's own calibration
(`calibration.mid_pre_slope_unaveraging_fix.soil_surplus_point_mid` in the artifact). The
RTE lever is not exactly reproduced even so: `rte_slope_mid`/`rte_slope_pre` are each fit
by least squares across three points (`RTE_LO`/`RTE_NOM`/`RTE_HI`), which leaves an
inherent best-fit residual (well under 0.2% either way at this household's real
calibration, `calibration.mid_pre_slope_unaveraging_fix.rte_points_mid` in the artifact)
independent of mid/pre averaging; a single straight line generally cannot pass through
three real (non-collinear) points exactly. Removing the mid/pre averaging removes its
contribution to that gap (the specific thing this issue targets) but cannot remove the
3-point-fit residual itself. That residual does not shrink uniformly, and its direction
differs between the mid and pre sides: at this household's real calibration, the mid side
gets worse at `RTE_LO` and better at `RTE_HI`, while the pre side is the opposite, better
at `RTE_LO` and worse at `RTE_HI` (the averaged-slope error happens to partially cancel
the independent 3-point-fit residual on whichever side/point it coincidentally lines up
with, with no consistent pattern across sides). Both sides remain well under 0.2% either
way regardless of direction; the artifact's `rte_points_mid`/`rte_points_pre` carry the
exact old/new numbers. Downstream this is a very small correction, smaller than issue
#89's own: `production_measurement_spread`'s own tornado swing widens again, from 0.0761
yr to 0.0789 yr at full precision (both still round to the same 0.1 yr in the published,
rounded artifact field); the 10-yr NPV median moved by about $1 at a 4% discount rate and
about $3 at 7%, and payback median/p10/p90 did not move at the published 1dp rounding.
(Those are the SIZES of that fix's effect, measured when it landed; the artifact's own
current percentiles are in the paragraph above, and have moved since for other reasons.)

**Correlation structure: assumed independent, stated bias direction.** All seven draws are
independent random variables. No correlation between them is measured anywhere in this
repo, so none is modeled numerically, but two plausible real correlations both point the
same direction: (a) escalation and soiling could positively correlate (a warmer/drier
climate pattern raising both wildfire-driven rate escalation and soiling accumulation);
(b) round-trip efficiency and capacity fade both trend with cell aging and heat, so a
hard-cycled or hot-climate pack would tend to show both together. Modeling all seven as
independent therefore likely understates the true probability of the worst-of-both-worlds
tail (e.g. high escalation together with high soiling, or low RTE together with high fade)
relative to reality, because independent sampling under-represents scenarios that share a
common root cause. No numeric correction is applied; no data in this repo quantifies
either correlation (CLAUDE.md §0: state what would settle it, not a guessed value).

**Reproducing the old 3-input Monte Carlo as a verified special case (issue #15's AC5).**
`legacy_reproduction()` draws exactly the old three inputs, in the old order, from the
same seeded `numpy.random.default_rng(42)`, fed the committed (already-rounded)
`post_behavior.
mid.battery_marginal` as its base case, matching `deep_analyses.py`'s own
`_base_save()`, which reads that same rounded committed figure and not an unrounded
recomputation (feeding this script's own higher-precision recomputation instead makes the
resulting NPV differ from the committed artifact by $3 after 5,000 draws; that is the
rounding mismatch, not RNG drift). The other four levers are not drawn at all in this mode
and are never touched by the RNG stream, so the (escalation, fade, price) arrays are
bit-identical to `deep_analyses.
py`'s own, and `test_uncertainty_propagation.py`'s
`case_legacy_reproduction_matches_committed_deep_results_exactly` asserts every field of
`data/deep_results.json`'s `monte_carlo` block matches to < 1e-9: exact equality, because
a fixed-seed RNG has no sampling variance left to be close about.

**Tornado reconciliation against `data/extended_results.json`'s `tornado_battery` (issue
#15's AC6).** `extended_findings.py`'s tornado sweeps four different things:
`install_cost`, `dispatch_policy` (a discrete design choice among the four policies,
not an uncertain physical input), `post_behavior` (a 2-point sensitivity: G vs G_POST),
and `escalation_5yr_avg` (an average-uplift approximation over a narrower 0-8% band). This
script's own ranking, most-to-least swing on the real measured year: **install_cost**
(1.5 yr, over $12.5-17k), **escalation** (1.4 yr, over 0-12%), **round_trip_efficiency**
(0.3 yr), **degradation** and **ev_persistence** (0.2 yr each), **soiling** and
**production_measurement_spread** (0.0 yr each at published precision, this order matching
the artifact's own `tornado.ranked_by_swing`; both round to the same 0.0 yr on the rounded
`swing_yr` the script actually ranks by, so the tie is broken by insertion order, not by
the full-precision values; both route through the same generation-sensitivity,
see below, which holds their realistic-range effect below a tenth of a year at full
precision (0.033 and 0.046 yr respectively, `swing_yr_precise`)). Reconciliation:
`install_cost` (the one directly shared lever, same
band) matches closely (old 2.0 yr vs new 1.5 yr; both root in the same
`post_behavior.mid.battery_marginal`-derived base case); `escalation`'s larger swing here
(1.4 yr vs the old model's 0.9 yr) is an expected reordering, not a disagreement, since
the old sweep used a narrower 0-8% band with an average-uplift approximation and this one
sweeps the full 0-12% ladder-bound range directly; `ev_persistence` generalizes the old
`post_behavior` 2-point lever into a continuous Beta(2,1) blend across the same two
endpoints and lands on a swing of the same order (0.2 yr vs 0.2 yr); `dispatch_policy`
(the old model's largest lever, 2.5 yr) has no counterpart here because it is a design
choice the household makes, not an uncertain input to propagate, and this Monte Carlo
holds it fixed at the published policy throughout, matching the old model's own base case; `soiling`,
`round_trip_efficiency` and `production_measurement_spread` are new levers this issue
adds, never quantified anywhere else in the repo. The full numeric comparison is
regenerated into the artifact's own
`tornado.reconciliation_vs_extended_results_tornado_battery` field.

**The full-model result (`battery_marginal_only_full_model`, N=5,000, seed 43, on the real
measured year).** Payback median 5.5 yr (p10-p90 4.8-6.5 yr); under this model's stated
assumptions, 5,000 of 5,000 draws repay within the 10-yr warranty and within 15 years; 0
of 5,000 draws never repaid within the 25-year horizon this script treats as the outer
bound of "never" (the same horizon `deep_analyses.py`'s own loop already uses,
`range(1, 26)`). A finite 5,000-draw sample observing zero failures does not itself prove
a true probability of exactly 1.0, so the artifact reports the raw counts and a one-sided
95% Clopper-Pearson bound: repayment-within-warranty is bounded below at 99.94%, and
never-repaying is bounded above at 0.06%. That bound is itself only a finite-sample
statement conditional on this exact model: it quantifies sampling error within the seven
assumed input distributions, not uncertainty in whether those distributions or their
independence assumption are themselves correct, several of which are labeled "estimated"
above. The artifact records this distinction in a dedicated `epistemic_caveat` field,
separate from the sampling-only `finite_sample_caveat`, and the report states the result
as conditional on the model, never as an unconditional real-world guarantee. NPV: 10-yr
median $8,853 at a 4% discount rate ($5,494 at 7%); 15-yr median $20,944 at 4% ($13,880 at
7%), reported per draw as the standard `-price + PV(savings)`. `data/deep_results.json`'s
`npv10_at_4pct_median` and `legacy_reproduction()` use the same definition: the median of
each draw's own ten-year net value, never the median saving minus the median price
(`legacy_reproduction.diffs.npv10_at_4pct_median` is 0, at $7,548).

**Run** from `private/verify` per the standard sandbox (needs `usage.csv`/`samA.csv`/
`samB.csv`/`rates.py`/`behavior_rebuild.py`/`battery_dispatch_policies.py` beside it, plus
`private/household.yaml`; recomputes its own calibration fresh every run, with no cached
intermediate state, so two runs on the same inputs are byte-identical, verified with
`cmp`). Tests: `analysis/test_uncertainty_propagation.py`, following
`test_battery_sizing_
curve.py`'s convention (`household.PATH` stubbed with a synthetic
YAML before import so the file imports cleanly with no private data; archive-dependent
cases gate on the private Green Button archive's presence and SKIP instead of failing when
it is absent). Registered in `test_scripts_runnable.py`'s `MANIFEST` (generator) and
`NEEDS_PRIVATE_ARCHIVE`, not `CI_RUNNABLE`, matching `battery_plan_matrix.py`'s and
`carbon_dispatch_tradeoff.py`'s classification: its hard tie-out against the committed
`battery_dispatch_policies.json` and `data/deep_results.json` (built from the real year)
must diverge and trip on synthetic inputs by design, so it runs against the real archive
only.

**Two scope questions from issue #15's review, resolved without a model change (issue
#59).** Both are checked against real evidence and documented in the artifact itself
(`dispatch_policy_adherence_note`, `escalation_two_sided_evidence_note`) and in this
script's own module docstring.

*Dispatch-policy adherence risk*, whether the Powerwall's own automation reliably executes
the chosen dispatch policy (distinct from which policy to choose, already addressed by
`reconcile_tornado()`'s existing note), was checked (WebSearch, 2026-08) for a citable
adherence/no-show rate against: Tesla's own published specs; Wood Mackenzie and EnergySage
industry reports; a Solar Insure Powerwall reliability study
(solarinsure.com/tesla-powerwall-reliability-study); CPUC's ELRP demand-response
load-impact evaluation (calmac.org/publications/PY2024_SCE_DR_Program_Report_ELRP_
FINAL_PUBLIC.pdf); and a PG&E-sponsored residential-battery VPP pilot study (dret-ca.com).
None of these quantifies dispatch-schedule adherence: the Solar Insure figure is a
warranty-claims hardware failure rate (unit died / needed replacement), not a measure of
whether a working unit follows its configured schedule; CPUC's evaluation aggregates
across technologies without isolating residential battery storage; no compliance metric
could be confirmed in the PG&E pilot study. Left "not determined" per CLAUDE.md §0,
bounded to the sources actually checked.

*Two-sided escalation distribution*, whether the `Uniform(0.00, 0.12)` escalation input
should allow for rates falling as well as rising. `esc` scales `save1` (the battery's
marginal saving, proportional to the on-peak/off-peak/super-off-peak spread it arbitrages)
by one uniform factor in `payback_of()`/`npv_of()`, so the decision-relevant question is
the spread trend, not any single period's own absolute level, and `tou_spread.json`'s own
dedicated, structural-break-tested spread analysis already answers that: "not determined"
in both seasons (`battery.per_period`), which is unknown and is evidence for neither a
positive nor a zero-floored range. (`tou_spread.py` seeds that battery block from
`battery_dispatch_policies.json`'s `post_behavior.mid.battery_marginal`, and refuses the
artifact, in both directions, when its `post_behavior.free_fix_scenario` disagrees with the
intake flag `behavior_rebuild.EV_ANALYSIS`, so a household with no EV cannot publish the
committed EV household's seed as its own; a flag match that a different household with the
same flag passes, since this script has no frame to check identity against; issue #247.)

Per-TOU-cell absolute-level trends (on-peak delivery rates: summer +6.27%/yr with a 95% CI
that excludes zero, winter +6.79%/yr with a 95% CI of [-0.02, 14.07] that includes zero) do
not prove the 0% floor correct:
that conflates "the price level in each period has risen" with "the arbitrage margin has
risen", two different quantities. Winter on-peak and winter off-peak, for example, carry
the same first and last delivery rate (rate_first $0.26687 and rate_last $0.2971 for
both; 6.79%/yr vs 7.45%/yr, on windows that start on different dates), exactly the case where both periods
rising together leaves the spread roughly flat and is not evidence that it widened. What is true: no cell or
spread-level figure in this repo, at any rigor, shows a statistically significant negative
trend for this household's own tariff (super-off-peak's negative point estimate, ~-21%/yr
both seasons, has a 95% CI crossing zero in both: [-61.89, 62.02] summer, [-49.24, 20.68]
winter). Externally (WebSearch, 2026-08), California IOU electric rates have fallen in a
real, documented multi-year episode: PG&E's residential rates dropped in several separate
2024-2025 rate actions, ~$12/mo lower by October 2025 for a typical customer
(pge.com/en/newsroom/ currents/energy-savings,
nasdaq.com/press-release/pge-lower-electric-prices-jan-1-fourth-
decrease-two-years-2025-12-30), driven by an identified mechanism, AB 1054 wildfire-safety
capital costs rolling off the rate base (docs.cpuc.ca.gov/PublishedDocs/Efile/G000/M523/
K181/523181110.PDF), a real, citable magnitude for a rate decline. But that mechanism is
not shown to apply to SDG&E specifically: the same research found SDG&E's own electric
delivery rate rose over a comparable recent window even as its gas transportation rate
fell. PG&E's magnitude is not validly transferable into an SDG&E-specific negative bound
without fabricating one.

**Decision: the 0% floor is kept, and labeled as an assumption.** It is an inherited
assumption from `deep_analyses.py`'s original design, not one this repo's evidence proves
correct: a stated limitation of the current model, not a resolved question. Replacing it
with a different unevidenced negative number (self-invented or borrowed from PG&E) would
trade one unproven assumption for another. `data/uncertainty_results.json`'s
`escalation_two_sided_evidence_note` carries this reasoning, including the retracted
per-cell argument, and what would actually settle the underlying question, a
per-TOU-period battery-savings model built from real dispatch reruns at each period's own
separately-measured rate path in place of one blended scalar, was filed as issue #87 (a
model-design change, out of issue #59's own scope box).

**Issue #87 resolved as "document the gap," not "build the model."** `tou_spread.json`'s
`delivery_cell_escalation` gives on-peak a positive fitted trend in both seasons, with a 95%
CI that excludes zero in summer only (summer 6.27%/yr, CI [1.77, 10.97], r² 0.792; winter
6.79%/yr, CI [-0.02, 14.07], r² 0.657). Super-off-peak, the charging leg and the other side of the arbitrage spread, has
a large negative point estimate in both seasons (~-21%/yr) but a CI wide enough to cross
zero by a wide margin ([-61.89, 62.02] summer, [-49.24, 20.68] winter): a noisy estimate,
not a resolved one (`summer_off_peak` is separately unresolved: 2 vintages). Combining
the on-peak trend with an unresolved super-off-peak point estimate to build
a per-period spread trend would manufacture a specific-looking widening number that is
really just whichever central estimate the noisy leg happened to land on, the same
per-cell-as-clean-input error described above, applied to a trend instead of a level. The
spread-level structural-break test, which differences the two legs directly so the wide
super-off-peak uncertainty carries straight through instead of hiding inside a
confident-looking on-peak number, is the sound version of the same question, and it
already cannot resolve a trend from the same underlying data (4 independent post-break
price levels in summer, 5 in winter). A per-period model built from these per-cell trends
would not be mathematically equivalent to `esc`'s existing blended scalar (the two legs'
point estimates plainly differ), but it would inherit at least as much uncertainty as the
direct spread test already found inadequate, since super-off-peak's own wide-crossing-zero
CI is the actual bottleneck either way. The documented-gap branch of #87's own acceptance
criteria is therefore the only evidence-based choice today. A longer bill corpus is needed
first (`tou_spread.py`'s own estimate: reaching into 2028 would roughly double the
independent units). `test_uncertainty_propagation.py`'s
`case_spread_trend_is_still_not_determined_so_esc_stays_a_blended_scalar` guards this: it
reads `tou_spread.json`'s own verdict and `post_break.adequate` fields and fails once the
corpus grows enough to resolve them, which is the signal to revisit #87 for real.

**Showing the downside's consequence.** Labeling the 0% floor as unproven while the Monte
Carlo still structurally cannot sample a negative escalation draw leaves a gap: a reader
could not judge what that excluded downside would actually cost.
`escalation_
downside_sensitivity()` closes it without fabricating a probability
distribution: a plain what-if grid (0%, -3%, -6%, -9%, -12%) run through the same
`payback_of()` at the exact nominal save1/fade/price `tornado()`'s own escalation lever
sweeps (the Beta(2,1)-blended nominal save1, not the raw post-behavior `mid` alone, so
that this grid's +0% point agrees with the figure it claims to match), explicitly labeled
as carrying no evidence-backed weight for any point (`not_a_probability_distribution` in
the artifact). This grid's +0% point is identical, by construction, to `tornado()`'s own
escalation lever's ESC_LO payback endpoint (6.4 yr), not to `tornado()`'s overall
`nominal_payback_yr` (5.5 yr), which uses 6%, not 0%, escalation, a different scenario.
The result: payback stays within the 10-yr warranty down to -9%/yr (7.0 yr at -3%, 7.8 at
-6%, 9.2 at -9%) and misses it only at -12%/yr (11.8 yr), a concrete, computed answer to "how
much downside would it take to matter," reported as a labeled sensitivity, the same
pattern `dsgs_vpp_backtest.py`'s own additive sensitivities already established in this
repo, never folded into the Monte Carlo's own percentile claims.

---

### 3.26 `analysis/gross_import_decomposition.py` — printed NBC usage rises: is it the house or the array? (`data/gross_import_decomposition.json`)

**The question (issue #16).** Two comparable early-summer bill periods
(`data/bill_periods_
electric.csv`) show printed NBC usage climbing and net imports climbing
faster: 5/25/24-6/25/24 (32 days) billed 1,438 kWh printed NBC / 346 kWh net; 5/29/26-6/26/26
(29 days) billed 1,934 kWh printed NBC / 987 kWh net. Net rising faster than printed NBC usage is the
pattern compatible with several causes of a production problem, a consumption problem, or both. This script
conditionally attributes the 496 kWh NBC-usage change under its stated shape assumptions.
The calibration fits one endpoint; it does not prove a resolution-only discrepancy.
SAM physical provenance and acquisition independence remain unresolved. Existing collected
production and hourly weather history needs quality checks before another study window.

**What this repo actually has, stated before anything is computed (CLAUDE.md sec 0).** No
measured plane-of-array irradiance exists anywhere in this repo: no on-site pyranometer,
no purchased satellite/NSRDB feed. A true weather-normalized Performance Ratio is
therefore not determined (GLOSSARY.md's "Performance ratio (PR)" entry states this
explicitly). The fixed comparison uses the preserved study exports and daily series cited below.
Longer production history and hourly weather exist in the live project; those sources
need aligned quality checks before they can support another comparison window.
The reconstructed 2024 production and load figures below are estimates built from
the bill's own `net_kwh`/`gross_kwh` (exact) and 2024's exact
calendar-year PVOutput total (`data/pvoutput_yearly_2020-2025.csv`), never a fabricated
interval series.

**Normalization basis actually used (AC1).** Three things, each labeled for what it is,
none of them a substitute for real irradiance:
1. A deterministic Haurwitz clear-sky model, reused read-only from `analysis/soiling_
analysis.py`'s `clearsky_ghi_kwh_m2()` (never
   reimplemented), normalizes for solar geometry (day length, sun angle, calendar
   effects), not for actual cloud cover. Precomputed once over a day-of-year lookup table
   (`_clearsky_doy_table()`, 366 entries from a real leap year) instead of recomputed per calendar year, since
   the Spencer declination the function uses depends only on day-of-year. Annual totals
   for 2021-2025 vary only ~0.15% year to year (leap-day effect only). Geometry
   alone cannot explain the observed 14.0% peak-to-trough swing in PVOutput's `avg_eff_kwh_per_kw_day`
(2022 4.839 -> 2023 4.245). This check does not isolate weather, soiling, or panel aging.
2. Day-matched calendar-window comparison: the 2024 production estimate is transferred via
   this year's own empirically measured seasonal fraction (this window's share of a
   trailing year's output), not via clear-sky geometry. The two disagree by ~10%
   (clear-sky geometry predicts a larger share than what actually happened), which is
   itself evidence for using the empirical fraction: it is consistent with San Diego's
   real, well-documented late-May/June "June gloom" marine layer, which the clear-sky
   model cannot see. The geometric fraction is still reported
   (`seasonal_fraction_clearsky_geometric`) for transparency, not blended in.
3. An empirically fitted ambient-temperature sensitivity, not a manufacturer datasheet
   coefficient asserted as fact: `temperature_sensitivity_block()` reuses
   `soiling_analysis.
py`'s own regression machinery (`ols()`, `t_pvalue()`, `days_since_rain()`,
   `build_table()`, `flag_clear_days()`, all imported read-only) and adds Open-Meteo daily mean temperature (`data/weather_daily_tmean.csv`)
as one more regressor alongside its existing seasonal harmonics and days-since-rain terms,
on the same 2025-07-24..2026-07-23 clear-day sample (176-177 days depending on which
household latitude flows through the clear-day filter). Result: -0.117%/degF
(-0.211%/degC), t=-2.02, p=0.045, n=176, correctly signed (hotter ambient days show lower
clear-sky-normalized output) and smaller in magnitude than the commonly cited manufacturer
cell-temperature coefficient (~-0.35%/degC above 25degC STC) because ambient daily-mean
temperature damps the true midday cell-temperature swing; the two numbers measure
different physical quantities and are not directly comparable. This regression cannot be
extended before 2025-07-24 (no daily temperature record exists earlier in this repo), so
it is a magnitude check for the one year available, not a correction applied to the multi-year
trend.

**Naive degradation trend and limits of attribution (AC2, AC6).**
`degradation_block()` refits the 2021-2025
`avg_eff_kwh_per_kw_day` series (excluding 2020's partial 357-day year, matching
index.html's own "full years 2021-2025" framing) three ways: OLS (-1.765%/yr), CAGR
first-to-last (-1.332%/yr), and Theil-Sen median-of-pairwise-slopes (-1.484%/yr, a check
against the 2023 outlier dominating a 5-point OLS). Their span, rounded to one decimal, is
the "~1.3-1.8%/yr" naive band index.html publishes and
`report_tokens.DEGRADATION_NAIVE_RANGE` renders; the band is those three estimators, so
the page states no containment the artifact does not already carry.

The current report states that true panel degradation and its bounds are not determined.
The artifact retains `existing_report_best_estimate_range_pct_per_yr` (`[0.5, 1.0]`)
and `existing_report_location` as historical compatibility fields. Its
`existing_report_fields_scope` labels them explicitly; neither field supplies a current
conclusion or model input. That historical band was an unsupported downward adjustment
to the naive trend. `current_report_status` records `NOT DETERMINED` for both the
true degradation rate and its bounds. The report test checks those conclusions and
rejects restoration of the unsupported band or a best-estimate claim.

`soiling_results.json`'s 2024-08-12 cleaning study (`sanity_check_2024_cleaning`,
reused read-only) estimates an 11.8% production gain after ~134 dry days (~4.4 months)
with no rain. The difference-in-differences estimate uses measured daily production
and control years. The attribution to cleaning is an estimate, not a direct measurement.
Its magnitude exceeds the naive four-year change (-5.22%, 2021 to 2025), but the
two percentages cover different time windows.

**Why the cleaning event does not bracket true degradation.** Using the cleaning event to
argue a bound (true degradation sits between ~0%/yr, if the observed swing is entirely
soiling/weather timing, and the naive rate, if none of it is) only rules out one direction
of confounding: it assumes soiling/weather can only make the naive trend look worse than
true degradation, when it could just as easily mask a true degradation rate worse than the
naive trend shows, if later years in the 2021-2025 span happened to be sunnier or had less
soiling accumulation. The event demonstrates a short-term soiling effect; it does not
measure an annual correction or bound either weather or soiling over a full year.
Earlier daily production samples support the cleaning study, but the weather
and production inputs used for this study do not cover the full 2021-2025 span well enough to isolate panel
aging. True degradation and its bounds are not determined from these data. The report's
degradation subsection states that limit beside the artifact-derived naive range.

**Gross household load, not net import (AC3).** The Green Button
`Consumption`/`Generation` columns are net import/export, never gross load (self-consumed
solar never crosses that meter; issue #15's work established this and it is reconfirmed
here: summing `Consumption` over the 2026 window gives 1,949.9 kWh, 0.82% off the bill's
1,934 kWh NBC-usage figure, and `Generation` sums to 963.1 kWh, 1.7% off the
bill-derived 947 kWh export; both are import/export cross-checks, not load). Gross load
for 2026 is read from the SAM hourly load series archive (SAM 8760, reusing
`deep_analyses.py`'s own `samA`/`samB` concatenation pattern exactly: same index
construction, same source files, never reinvented): 2,643.3 kWh for the comparison window.
An arithmetic identity check (`Net_kwh` (bill, exact) + measured PVOutput
production for the window = 2,681.4 kWh) differs from the SAM figure by 1.44%
(`period_2026_ct_vs_identity_agreement_pct_diff`). The cause of that difference is not
determined, and it is not an empirical error bound: the saved export does not establish
the SAM sensing point or that the two series are acquired separately
(`period_2026_identity_check_basis`). For scale, the PVOutput and Enphase full-year totals
in `data/threeway_production_validation.csv` differ by about 2.05%, the one number that
`uncertainty_propagation.py` uses as its assumed `prod_sigma` (§3.25). No CT/SAM-8760 archive exists before 2025 (`enphase_sam8760_2025.csv` is
the earliest), so the 2024 side is not measured; it is estimated as `Net_kwh_2024` (346.0,
exact) plus the estimated 2024 production, and the artifact says so explicitly.

**The decomposition (AC4): a physically grounded counterfactual.** Decomposing gross
import using only period-total consumption and production
(`Consumption = Net_kwh + Production`) does not work: that is an exact identity for net
import but not for gross import, because gross import depends on the interval-level
overlap between load and production, not on period totals alone
(`Gross_import = Consumption - Production + Export`, and `Export` is itself a third
approximate interval-net export quantity, `gross_kwh - net_kwh`, conditional on NBC semantics and whole-kWh rounding, that a two-total identity silently drops).
Concretely, the total-only approach decomposes the observed net change (641 kWh) and not
the observed gross change (496 kWh) issue #16 actually asks about, a 145 kWh, ~29% miss,
far outside AC4's 5% tolerance. `decomposition_block()` instead builds an
hourly-resolution counterfactual: 2026's actual hourly CT load and an hourly-derived
production series (`CT_load - GreenButton_import + GreenButton_export`, reconstructing
production entirely from meter data at hourly resolution, the same SAM-8760-based
gross-production reconstruction `uncertainty_propagation.py`'s own
`reconstruct_gross_production()` implements (issue #60), built independently here for a
different purpose) feed `sum(max(0, load - production))`.

**How the decomposition is constructed, and what each choice prevents.** Each of the seven
choices below changes the method itself.

1. *Day-count-consistent production estimate.* Scaling the 2026 hourly series to
   2024-estimated aggregate levels with scale factors derived from two independently
   estimated numbers (a weather/seasonal-rate production estimate and a bill-identity
   consumption estimate) happens to land within 0.86% of the observed 496 kWh change, but
   that agreement is not a validation: it transfers the 29-day 2026 window's production
   estimate directly onto the 2024 bill's 32-day total, a silent day-count mismatch. With
   the day count corrected (a per-day rate ratio, transferred using the same 29 measured
   days; sampling a different, differently-dated window introduces more noise than the
   day-count fix removes), the two independent estimates sit far enough apart that the decomposition's error rose to 23.8% before the redesign in item 2. The close agreement was accidental, propped up by the
   bug's own error cancelling other noise.
2. *One free parameter, pinned by an identity.* Once production_scale is chosen,
   consumption_scale is not a second free estimate at all; it is pinned by an exact
   accounting identity: gross consumption = bill-exact net_kwh (a fact, not an estimate) +
   estimated production. Production_scale is therefore the one free parameter, back-solved
   (via `scipy.optimize.brentq`) to the value that makes a simulated corner match its bill
   total precisely, with no reliance on a separately derived estimate landing there by
   coincidence. A small, fitted `hourly_resolution_correction` factor
   calibrates the hourly positive-part sum to the 2026 printed NBC target; its transfer to other corners is assumed. The fit does not isolate a resolution-only bias.
3. *The identity's "0% error" is not a validation.* With no 2024 hourly shape available,
   the accounting identity pins production_scale uniquely only under a chosen shape
   assumption (2024 shares 2026's diurnal shape, scaled uniformly); a different, equally
   defensible assumption could back-solve to a materially different split while satisfying
   the identical bill totals. `identifiability_robustness_check()` tests this directly: it
   re-solves under one materially different, still data-grounded shape assumption
   (consumption decline concentrated in EV-charging hours, per `detect_sessions()`, in
   place of a uniform spread) and compares the resulting split.
4. *Comparable units in that comparison.* Comparing the EV-concentrated scenario's raw
   production-energy delta against the default scenario's Shapley NBC-usage
   contribution compares different physical quantities, since the part of a production change
   that export absorbs does not change NBC usage.
   `_shapley_two_factor` is therefore generalized into `_shapley_two_factor_vectors`
   (accepts full alternative hourly vectors as well as scalar scale factors) so both
   scenarios go through the identical decomposition.
5. *The back-solve's identity uses the simulated production series.* The accounting
   identity is only internally consistent if the production figure it uses is the same
   series the hourly simulation actually scales (the meter-derived `CT_load -
   GreenButton_import +
GreenButton_export` series). Using the
   PVOutput total instead, which differs by ~1.7% (the cause of the difference is not
   determined), makes the "exact" identity match gross import
   while implying a net import different from the bill-exact fact it is supposed to be
   pinned to. The identity is therefore derived from the meter-derived series' own sum;
   the PVOutput figure remains the separate, clearly-labeled weather/seasonal-rate
   cross-check only. `identifiability_robustness_check()`'s
own accounting follows the same rule.
6. *A correctly sized template, so no vector represents a day count it was not measured
   at.* Item 1 corrects the weather-based production estimate's day count, but scaling the
   real 29-day 2026 vector to represent a 32-day 2024 total in the decomposition's own
   hourly simulation compresses 3 missing days' worth of energy into 29 real hours,
   distorting the nonlinear `max(0, load - production)` overlap the whole method depends
   on. No amount of scaling a 29-hour-count vector can correctly represent a 32-day
   period; the vector is simply the wrong length. `template_hourly_vectors()` therefore
   builds a real 32-day 2026 window (`TEMPLATE_START`..`TEMPLATE_END`, May 25-June 25,
   matching `PERIOD_2024`'s own day count and calendar span exactly, and falling entirely
   inside the archive's coverage), and `_solve_year_scales()` back-solves both years
   symmetrically against this one shared, correctly-sized template; 2026 is not
   special-cased as "the exact corner, scale fixed at 1" and gets its own back-solved
   production_scale relative to the template, just like 2024 does. Every vector in every
   corner of the Shapley decomposition is the same 768-hour (32-day) length.
   `identifiability_robustness_check()`'s own EV-concentrated scenario is built the same
   way (`_solve_year_scales_ev_shape()`, symmetric, template-based).
7. *No degradation bracket.* `degradation_block()` publishes the naive estimators
   and states that the true rate and its bounds are not determined. It does not turn
   their signed slopes into a 0%-to-naive-rate bound. Weather and soiling can affect
   the apparent trend in either direction, so correcting a bracket's sign cannot
   justify such a bracket.

**The answer, on comparable, dimensionally consistent grounds.** Under the default
scenario (both years share the 32-day template's diurnal shape, each scaled uniformly to
its own bill), `consumption_term_kwh` = +491.0 kWh; `production_term_kwh` = +5.0 kWh; both
endpoints match their bills exactly by construction, the decomposed sum equals the
observed 496 kWh change to the same precision (0.0% error), and the AC4 test that pins it
in `test_gross_import_decomposition.py` asserts exact equality, with no tolerance.

**The back-solved production ratio is not a valid rate comparison, even though the
decomposition it feeds is fine.** `production_scale_2024_over_2026` (1.024) reads as "2024
produced ~2.4% more than 2026", and against the independent weather/seasonal-rate estimate
(`production_scale_estimated_from_weather` = 1.088) that would be a 5.9% gap, framed as
rough agreement. That comparison conflates a day-count-fitting artifact with signal:
`production_scale_2026` is fit so a nonlinear NBC-usage equation matches 2026's 29-day
bill using the 32-day template's shape, while `production_scale_2024` is fit against
2024's own 32-day bill using the same template. Since 2024's target already matches the
template's length exactly and 2026's doesn't, fitting a 32-day-shaped simulation to a
29-day target mechanically pulls `production_scale_2026` toward roughly 29/32 ≈ 0.906
independent of any real production change (`production_scale_2026_vs_template` = 0.917,
close to that ratio). Applying a day-count correction (`1.024 × 29/32 ≈ 0.928`) does more
than shrink the disagreement: it flips the direction relative to the weather-based
estimate (0.928 vs 1.088), and since that correction is itself only an approximation for a
nonlinear fit, presenting its specific value as authoritative would trade one questionable
precision claim for another.
`production_scale_2024_over_2026`/`production_scale_backsolved_from_bill` therefore remain
in the artifact for transparency and reproducibility, explicitly labeled as not a
day-count-clean rate comparison
(`production_scale_backsolved_not_a_clean_rate_comparison`), and no numeric "cross-check"
against the weather-based estimate appears in the artifact's interpretive framing or the
report prose. **The Shapley decomposition itself, `consumption_term_kwh`,
`production_term_kwh`, and the observed-change match, is unaffected**: it is computed
directly from the four well-defined corners, each exact by construction against its own
bill, and never depended on the scale ratio being independently interpretable as a rate.

Under the EV-concentrated alternative shape, the split is +469.7 kWh consumption against
+26.3 kWh production, its own terms summing to the observed 496 kWh change exactly, just
like the default scenario's (a property `test_gross_import_decomposition.py`'s own test
asserts explicitly, alongside the default scenario's sum). With both scenarios computed in
the same units and against the same correctly-sized template, the finding is reassuring:
+5.0 kWh (uniform scaling) and +26.3 kWh (EV-concentrated) are both small relative to the
~470-491 kWh consumption term either scenario reports, and the "consumption story, not a
production story" conclusion holds under either diurnal-shape assumption; it is not an
artifact of one modeling choice.
`case_identifiability_robustness_check_reports_an_alternative_shape_honestly` pins this
exact agreement (`conclusion_robust_to_this_alternative_shape` = `True`) so a future
regeneration that silently reintroduces either the units-mismatch bug or the compression
artifact, both of which produce dramatic, attention-grabbing "divergences" in place of
this quieter, correct agreement, would be caught and not mistaken for a more interesting
finding.

This neither confirms nor contradicts the multi-year degradation trend above. Both
scenarios' production terms (+5.0 kWh and +26.3 kWh) have the sign that a decline in output
gives. Each is a modeled contribution to the change in printed NBC usage, not a change in
generation, so its size is not a measure of a generation decline. This short, two-years-apart, no-2024-daily-data comparison does not measure a
degradation rate: the size of any real per-year decline is not determined here.

**EV attribution (AC5): real detection, bounded.** `ev_block()` runs
`analysis/behavior_rebuild.py`'s `detect_sessions()` (imported read-only, never modified)
on the 2026 comparison window's own 15-minute Green Button slice: 50 sessions, 1,253.0
kWh, 47.4% of that window's CT-measured gross consumption. Both vehicles (Tesla Model 3
since Aug 2021, Model Y since Jun 2022) were already owned during the 2024 comparison
period, so EV charging existed in both windows; the private Green Button archive staged
for this analysis does not reach back to May/June 2024, so `detect_sessions()` cannot run
on the earlier period at all. Because 2026's measured EV energy alone (1,253 kWh) exceeds
the entire observed consumption increase, the true EV share of the increase (as opposed to
of 2026's own total consumption) cannot be bounded usefully tighter than 0-100% from data
in this repo; the artifact records `true_share_of_increase: "NOT DETERMINED"` in place of
a guess, and names what would settle it (a Green Button export or Tesla Charge Stats
history covering May-June 2024).

**Registration and reproduction.** Registered in `test_scripts_runnable.py`'s `MANIFEST`
(generator, `OWNS` = `[("cwd", "gross_import_decomposition.json")]`, matching
`behavior_
rebuild.py`'s cwd-artifact convention) and `NEEDS_PRIVATE_ARCHIVE` (both SAM
8760 exports plus the raw Green Button export have no synthetic stand-in, same shape as
`service_headroom.py`), not `CI_RUNNABLE`: its hourly reconstruction and decomposition
need a real two-EV household's real two-year-apart billing periods, which no invented
fixture carries. Also added to `analysis/check_coverage.sh`'s suite and generator lists so
its lines count toward the package coverage floor. **Run** from `private/verify` per the
standard sandbox (needs `usage.csv`/`samA.csv`/`samB.csv` beside it, plus the committed
`data/` files and `private/
household.yaml`; writes `gross_import_decomposition.json` to
the CWD, promoted to `data/` by hand). Tests:
`analysis/test_gross_import_decomposition.py`, following
`test_uncertainty_
propagation.py`'s convention (`household.PATH` stubbed with a synthetic
YAML before import; archive-dependent cases gate on the real archive's presence and SKIP
instead of failing when absent; this checkout has the archive staged, so those cases run
for real). The tests that pin the acceptance criteria are
`case_decomposition_sums_within_5_pct_of_observed_change` (AC4) and
`case_
degradation_reproduces_the_soiling_modules_own_validation_target` (AC2, pinned to
`soiling_
results.json`'s own committed `known_cleaning_gain_pct` so a future regeneration
cannot silently drift out of sync with this script's documented reconciliation).

---

### 3.27 `analysis/reprice_by_vintage.py` — reprice the billed year at its own tariff vintages (`data/reprice_by_vintage.json`)

**The question (issue #30).** `billing_model_nem.py`'s native 365-day rolling window
(2025-07-24 .. 2026-07-23) prices the whole year at frozen 6/1/2026 rates
and prints **$4,901/yr**, a modeled annual balance before settlement. The 13 real billing periods (`data/bill_periods_electric.csv`,
cross-checked against `data/electric_bill_summary.csv`) span a different 365-day window,
2025-06-27..2026-06-26, and accrued **$3,282.22** of real `current_charges`. §6.3 used to
attribute the whole ~$1,622 gap to "rate vintage": the bills were mostly rendered on
cheaper 2025 tariffs. Issue #3 measured that claim directly on two matched periods and
found it doesn't hold: delivery price level barely moved while its shape rotated hard.
This script measures the vintage effect over the *whole* billed year using
`analysis/rates_history.py` (the UDC delivery tariff actually in force on each historical
date, sourced from the bill PDFs' own printed rate lines), and separates it from a second,
previously unexamined confound: the $4,901 and $3,282.22 figures were never computed over
the same 365-day window in the first place.

**The decomposition.** Eight terms, each "the previous total plus one correction," landing
exactly on the actual bills: a pure algebraic identity by construction, asserted to the
cent. The 8-term version is the current one; shorter decompositions under-count because
they fold three distinct quantities (the bridge value, CEA's flat rate, and the CIP and surcharge adders) into one term and attribute it to vintage.
`bill_window_all_current_vintage_modeled_total`, the bill-aligned window priced with
`billing_model_nem.bill()`'s own unmodified methodology, is the bridge value that keeps
`window_effect` from absorbing generation and fixed-charge effects its two sides would
otherwise price differently. The generation-side gap is not a vintage effect:
`analysis/cca_rate_extraction.py`'s own committed `data/cca_generation_rates.csv` shows
CEA's charged per-TOU generation rate never moved once across the whole CCA era and is
identical to `rates.CEA`'s current table, re-verified here against these specific 13
periods; what remains on the generation side is a measured difference between billed and
modeled generation dollars. The TOU-window calendar is one candidate contributor to it,
and the attribution to window shape alone is not established (below). And two small,
real, unmodeled generation-side line items with no `rates.py` counterpart at all, CEA's
"Clean Impact Plus" (CIP) per-kWh product adder and a per-period state surcharge tax, are
separated into their own terms so that `generation_tou_window_effect` does not carry
them.

```
$4,901.38   native_window_total              billing_model_nem's own window, current vintage,
                                             modeled
  + $-53.96    window_effect                   bill-aligned window vs. native window, BOTH SIDES
                                             modeled the same way
  + $-273.12   generation_tou_window_effect    NOT a vintage effect (CEA's rate is proven flat and
                                             equal to current) -- a billed-versus-modeled
                                             generation difference ($-290.53) plus a $17.41
                                             delivery/PCIA netting-restart component; cause
                                             not isolated (see below)
  + $+13.09    cip_adder_usd                   real, unmodeled CEA product adder -- no rates.py
                                             counterpart, so neither vintage nor window-shape
  + $+3.94     state_surcharge_tax_usd         real, unmodeled per-period state tax -- same
                                             reasoning as the CIP adder
  + $-25.50    fixed_charge_vintage_effect     actually a vintage/regime effect: flat Monthly
                                             Service Fee vs. today's per-day Base Services Charge
  + $-47.39    delivery_vintage_effect         UDC delivery at its own historical vintage vs.
                                             current (SOURCED portion only -- see caveat below)
  + $-1,236.21 residual_total                  whatever is left -- the real, previously
                                             undecomposed gap
  = $3,282.22  actual_total_sum                the bills' own accrued current_charges

  total_vintage_effect (delivery + fixed-charge; generation/CIP/surcharge EXCLUDED) = $-72.89
```

**Generation rate vintage is zero, by evidence.** `_verify_cca_generation_rate_flat()`
reads `data/cca_generation_rates.csv`, filters to `authority == "charged_tariff"` rows for
the three real TOU cells on exactly these 13 periods, and confirms every (season, TOU)
cell's charged rate is both flat across every period that bills it and identical to
`rates.CEA`'s current value to 5 decimal places: true for all six cells, zero exceptions,
all 13 periods covered. `build()` runs this check and fails closed if a future
regeneration of the corpus ever shows the rate moving. There is therefore no "generation
vintage" term in this decomposition; CEA charged exactly today's rate throughout the
analysis year.

**The sourced-vs-total caveat.** `total_vintage_effect` is **-$72.89, about 4.5% of the
$1,619.16 gap**, but this is the sourced, measurable portion of rate vintage. It is
neither a ceiling nor a floor on the true total. `delivery_vintage_effect` is a clean
comparison only over the
kWh `rates_history.py` can actually source a historical delivery rate for; **1,168.3 kWh
across 247 days** (the off-peak delivery bucket this household net-exported through for
most of the analysis year) has no sourced historical rate at all, and that slice's own
vintage effect (unknown, where generation's is zero by evidence) is folded into
`residual_total` instead, indistinguishable there from a model-vs-bill mechanics gap (the
second candidate below). The script prices those kWh at the current rate on both sides
(`_delivery_and_pcia_kwh()`, the `unpriced` branch), so their rate difference is omitted
from the term. The omitted difference can offset or reinforce the sourced -$72.89; its
sign and size are unknown, so the missing rates prevent a bound on the total vintage
effect.
`delivery_vintage_effect` alone is **-$47.39 (about 2.9%)**, still confirming issue #3's
finding (delivery price level barely moved) at the scale of the whole year, for the
portion it can measure. `fixed_charge_vintage_effect` is **-$25.50 (about 1.6%)**, an
undisputed structural change (Monthly Service Fee → Base Services Charge, October 2025,
issue #7) with no sourcing gap at all (it's a real, fully known dollar figure on both
sides).

**`generation_tou_window_effect` (-$273.12, about 16.9% of the gap): a measured
difference with two components, not an isolated effect of the TOU calendar.** The key name
is kept for its readers and does not establish a cause
(`generation_tou_window_effect_meaning`). No run reprices the same intervals with only the
TOU calendar changed, so the share of the difference that the calendar causes is not
determined. It differences
`bill_window_current_vintage_total` (delivery + PCIA computed by
`_delivery_and_pcia_kwh()`, called separately per bill period and summed) against
`bill_window_all_current_vintage_modeled_total` (`billing_model_nem.bill()` called once on
the whole bill-aligned window as a continuous frame), minus `fixed_charge_vintage_effect`,
`cip_adder_usd`, and `state_surcharge_tax_usd`. It splits into two named, quantified
pieces:
- `generation_clean_tou_effect` (**-$290.53**): real billed generation dollars, with the
  CIP adder and the state surcharge tax subtracted out first (see below), minus a
  continuous-window, current-vintage CEA model of the remainder.
  `billing_model_nem.load()` assigns every historical interval's TOU period via
  `rates.period_at()`'s current window shape, applied uniformly to every historical date;
  the real statements billed generation against kWh bucketed by whichever window shape was
  actually in force at the time. CEA's on/off/sop rates differ by roughly
  $0.11-0.47/kWh, so kWh classified into a different TOU period is priced differently.
  The different period assignment is therefore one candidate contributor to this
  difference, together with ordinary rounding and any other difference between billed and
  modeled TOU kWh; the script does not separate them
  (`generation_clean_tou_effect_meaning`).
  `_verify_and_compute_generation_side_
  fees()` independently confirms, for every
  period, that the three real TOU-cell dollars plus CIP plus the surcharge tax reconstruct
  the real `cca_generation` figure to the cent, so no other generation-side line item is
  inside this figure.
- `delivery_pcia_restart_artifact_usd` (**+$17.41**, split $15.96 delivery / $1.45 PCIA):
  a per-bill-period-restart artifact, not a generation dollar and not a TOU-window-shape
  effect (`delivery_pcia_restart_artifact_usd_meaning`). Bill periods don't align with calendar-month
  boundaries, so a calendar month that nets positive overall can split at a bill-period
  boundary into a negative-looking fragment that `_delivery_and_pcia_kwh()`'s own
  zero-clamp drops. That function run on the bill-aligned window as one continuous frame
  finds zero net-negative buckets, so `bmn.bill()` never actually credits any of them;
  every occurrence this script finds is an artifact of its own per-bill-period restart.
  This figure is the direct, actual difference between the per-period-summed and
  continuous-window delivery/PCIA totals (a per-negative-bucket estimate using a UDC+CEA
  "credit-rate" placeholder, `negative_bucket_mechanics_gap_usd`, overstates it by about
  $6.66 by folding in part of generation's own effect, and is retired).
  `delivery_vintage_effect` is unaffected: both its sides come from the same
  per-bill-period-restarted calls, so this artifact cancels out of their difference.

**`cip_adder_usd` (+$13.09) and `state_surcharge_tax_usd` (+$3.94) are real, fully known,
and not a vintage or window-shape effect at all.** Both are directly billed line items in
`data/cca_generation_rates.csv` (the `clean_impact_plus` and `state_surcharge_tax` rows)
with no counterpart anywhere in `rates.py`'s current-vintage table: there is nothing to
compare either against for a vintage claim, and neither depends on how interval kWh gets
bucketed into TOU periods, so there is no window-shape claim either. They are simply real
money `billing_model_nem.bill()`'s model structurally never counts, in every year,
regardless of vintage or window. `_verify_and_compute_generation_side_fees()` verifies
CIP's own rate is flat at $0.001/kWh across all 13 periods (the evidence for calling its
own vintage effect essentially zero, the same rigor applied to core CEA generation); the
state surcharge tax has no rate at all (a flat per-period dollar fee), so no flatness
question even applies to it.

**The residual is the dominant term, and it is not determined by this script, with one
strong, unproven lead.** `residual_total` is **-$1,236.21, about 76.3% of the gap**, and
does not depend on how the generation/fixed-charge gap gets further decomposed. Three
explicitly named, non-exclusive candidates, none ruled in or out:
1. **PCIA / NBC vintage.** `rates_history.py` cannot source either historically (no
   committed artifact carries them); both are held at the current `rates.py` vintage in
   every total this script computes, so they cancel out of every vintage term and cannot
   explain any of them. Unlike generation, there is no independent evidence either stayed
   flat. Any real historical difference lands in `residual_total` instead,
   indistinguishable there from a mechanics gap. Out of scope to resolve further here
   (issue #27).
2. **Unsourceable off-peak delivery.** `delivery/summer/off_peak` and
   `delivery/winter/off_peak` are flagged "absent" in `data/rate_vintages.csv` across most
   of the analysis year: this household net-exported during those specific hours (weekday
   6-10am/2-4pm, weekend 2-4pm) on nearly every statement, in both seasons, until a recent
   shift, so no bill ever printed a positive off-peak delivery kWh line to source a
   historical rate from. Calling `rates_history.bill_nem_monthly()` directly on a whole
   period (the design's original approach) raises the instant it meets one such day,
   discarding an entire period's worth of otherwise-good evidence, sometimes over a 3-4
   day gap at a period's edge. The script instead prices day-by-day via `RateSet.cells()`
   (a non-raising per-cell lookup), substituting the current-vintage rate only for the
   specific unsourceable (day, TOU-bucket) slice, 1,168.3 kWh across 247 of the 365 days,
   so that slice contributes exactly zero to `delivery_vintage_effect` (it is priced
   identically on both sides) and any real historical difference for it lands in
   `residual_total` instead. **This is a deviation from issue #30's original design**
   (which called for a single whole-period `bill_nem_monthly(...,
delivery_only=True)` call): run against the real corpus, that call
   fails on 11 of the 13 periods. See the script's own docstring and `_delivery_and_pcia_kwh()`
for the full reasoning.
3. **A documented, pre-existing TOU-window vintage limitation, inherited unmodified from
   `billing_model_nem.py`.** `rates.py`'s own docstring records that the weekday 10am-2pm
   super-off-peak window took effect 2026-03-01 (before that, those hours were off-peak;
   the bill audit ties 2026-02-28, 2026-03-01 and 2026-03-02 and does not select one)
   and warns that applying the current window to earlier dates "misallocates 250-360 kWh
   per period between off-peak and super-off-peak." `billing_model_nem.load()` (reused
   here read-only, per CLAUDE.md) assigns every historical interval's TOU period via the
   current window rule uniformly, so this limitation is baked into both
   `native_window_total` and every per-period figure this script computes (including
   `generation_tou_window_effect`'s own construction above, where the same assignment is
   one candidate contributor to the generation difference). The data shows a striking,
   observed-not-confirmed pattern: 99.0% of `residual_total` (-$1,223.95 of -$1,236.21)
   falls in the 9 periods ending before 2026-03-01, and the 4 periods ending on or after
   it net to only -$12.27 combined (`notes.residual_concentration` in the artifact). The
   alignment with the documented window change date is circumstantial, not a proven causal
   decomposition; rebuilding TOU assignment from the historical window shapes is out of
   scope for this script.

The quantity checks distinguish raw `Consumption`, positive physical interval net,
and signed interval net. Raw `Consumption` differs from printed NBC usage by up to
0.93%, but those are unlike candidates; that difference cannot exclude metering or
window effects as contributors to the bill residual. Across the fixed 13 audit periods,
positive physical interval net differs from printed NBC usage by −2.58 kWh in total,
with a 1.56 kWh maximum absolute period difference. Signed interval net is separately
compared with printed `Total Usage`. `reprice_by_vintage.json:notes.kwh_reconciliation`
records these checks. Exact utility interval mapping, precision and grouped rounding
remain unresolved; none of these quantity checks explains the whole dollar residual.

**Registration and reproduction.** Registered in `test_scripts_runnable.py`'s `MANIFEST`
(generator, `OWNS` = `[("data", "reprice_by_vintage.json")]`; it writes directly into
`ROOT/data` via its own `_repo_root()` walk-up, matching `rates_history.py`'s convention
and not the cwd-then-promote pattern some other generators use) and
`NEEDS_PRIVATE_ARCHIVE` (needs `usage.csv` via `billing_model_nem.load()` for the interval
reconciliation). Also added to `analysis/check_coverage.sh`'s suite and generator lists.
**Run** from `private/verify` per the standard sandbox; writes
`data/reprice_by_vintage.json` directly (no manual promotion step). Tests:
`analysis/test_reprice_by_vintage.py` (28 cases): fabricated-CSV cases for every Step 1
fail-closed assertion (CCA-provider boundary, period-set cross-check, current_charges
arithmetic, 365-day sum, period contiguity), a fabricated-frame case for the date-level
interval-coverage gap plus a separate pair of cases for `_check_slot_coverage()`'s
stricter 15-minute slot-level check (one fabricating a truncated day that passes the
date-only `_check_coverage()` but is correctly rejected by the slot-level check, one
confirming full slot coverage passes), a fabricated-frame unit test pinning
`_delivery_and_pcia_kwh()`'s calendar-month netting restart exactly, a case confirming
`_continuous_current_vintage_components()`'s five components sum exactly to `bmn.bill()`'s
own total, a case confirming the restart artifact matches a direct, independent
per-period-vs-continuous difference (not a per-negative-bucket formula), four cases for
`_verify_cca_generation_rate_flat()`'s fail-closed checks (including one that runs against
the real committed `data/cca_generation_rates.csv`, no private archive needed), five cases
for `_verify_and_compute_generation_side_fees()` (real-corpus totals for `cip_adder_usd`
and `state_surcharge_tax_usd` pinned to the cent, a non-flat CIP rate rejected, a missing
CIP row rejected, a missing surcharge row rejected, a per-period reconciliation mismatch
rejected), a pure-arithmetic case exercising `_aggregate()`'s own 8-term telescoping
identity on two unrelated fabricated scenarios (one zero-fee, one with nonzero
CIP/surcharge values), two cases for `_aggregate()`'s internal consistency cross-checks
(NBC cancellation, the generation/fixed-charge reconstruction), and end-to-end cases
against the real staged archive asserting the identity holds, the artifact write
round-trips, both new fee fields land in a plausible range, and both
`window_effect < total_vintage_effect` and
`total_vintage_effect <
generation_tou_window_effect` (regression guards against two
inverted relationships that shorter decompositions produced).

---

### 3.28 `analysis/quiet_night_floor.py` — pricing the always-on load (`data/quiet_night_floor.json`)

**Purpose (issue #17).** §3.11's `phantom` key reports a ~1 kW overnight import floor and
de-prioritizes it: the owner identifies the cause as home-lab compute (report prose,
index.html §13; not independently recorded in any structured data file or in this
document), so the floor is never costed. This script re-measures the floor directly from
interval data (not by reading `phantom`'s hand-recorded numbers), prices it two
independent ways, and reconciles them. Its battery section dispatches through
`battery_dispatch_policies.run_batt`, whose high-power exclusion runs only on a household
whose intake says it has an EV, so `battery_interaction.caveat` is a claim about that gate
and follows the same flag (`behavior_rebuild.EV_ANALYSIS`, issue #246): the confound it
describes cannot arise on a household with no EV, and the caveat then says so instead.

**This artifact is the report's only source for this load (issue #140).** Report §0, §9
and §13 all resolve the floor's magnitude, energy, cost and sensitivity through the
`NIGHT_FLOOR_*` and `PHANTOM_METHOD_DISCREPANCY` tokens in `analysis/report_tokens.py`,
every one of which reads this file, so the three sections cannot state different figures
for one load. The two older `phantom` workpapers are labelled superseded where they are
documented (§3.5 item 2 and §3.11) and are cited nowhere in the report. Which of the three
could back a published figure was decided on reproducibility: `extra_results.json:phantom`
has no generator at all, `deep_results.json:phantom` has one but states that load's energy
and no price (it priced it at a hardcoded flat `0.20` $/kWh against a $0.375/kWh
hour-weighted all-in import rate until issue #172 deleted the field), and this script
draws every rate from `rates.py` and prices the load twice.

**Measurement (issue AC1).** `night_floor_series()` computes a new, independently-designed
per-night rule: for each calendar night, the median 1-5am import power, excluding any
night whose max 1-5am power reaches `HIGH_DEMAND_GATE_KW` (2 kW) entirely (not zeroed, not
averaged in). This is deliberately not the existing per-interval rule in §3.5 item 2
(`deep_analyses.py`: 3-5am window, `Consumption <= 0.5` kWh per interval, 25th
percentile): a per-interval filter can admit a night with a brief high-demand spike as
"quiet" so long as its other intervals stay low, letting spillover contaminate the
aggregate; a per-night gate excludes the whole night once any interval in it crosses the
threshold, the more appropriate shape for isolating an all-night continuous floor. The
field is named `excluded_high_demand`, not `ev_night`: a dryer, a heat-pump defrost cycle,
or a well pump trips the identical gate, and on this household's real data the gate
excludes ~88% of nights (322 of 365), reported explicitly as
`night_floor.selection_caveat`. The kept measurement (43 quiet nights, median 1.03 kW)
agrees closely with `phantom`'s own hand-computed figures (44 nights, 1.025 kW), even
though this script is the first committed generator for either rule.
`hour_of_day_profile()` is a separate, SAM-based 24-hour distribution with unresolved sensing provenance
(p10/median/p90 of Enphase SAM 8760 whole-home consumption by hour), the only signal that
can see the floor persisting through daylight, where an import-only measurement reads near
zero because solar is covering it.

**Physical floor-removal model (`_split_floor`).** A constant `floor_kw` is subtracted
from every 15-minute interval; energy that cannot reduce measured import (because solar
was already covering it) flows to increased export only in an interval that actually has
metered generation there. Where `Consumption < floor` and `Generation == 0` in the same
interval, crediting the shortfall as freed export would invent energy that was never
metered, so it is dropped (clamped to zero), not credited; `floor_assumption_violations()`
quantifies the residual (on the real measured year: 4,221 intervals, 219.5 kWh, 2,234 of
them before 6am or after 7pm where solar is physically impossible, ~$85.52/yr dropped at
the export rate), making every pricing figure below conservative by roughly that amount.
The split is therefore not an unconditional identity; the clamp is the reason.

**Two pricing methods, reconciled (issue AC2/AC3).** Both price the identical
`_split_floor` allocation: (a) `price_method_a` multiplies each interval's
`reduce_from_import`/`leftover` by `rates.allin()`/`rates.credit()` for that interval's
own season/period, with no monthly aggregation, and prices NBC from the physical
before-and-after interval channels in place of the price map's unconditional NBC adder; (b) `price_method_b` re-bills the
counterfactual year with `rates.bill_nem` (the canonical monthly-netting engine) and
differences three billed series (baseline, import reduced only, import reduced and export
increased) to isolate the avoided-import and displaced-export channels exactly as the
engine would price them. Both report `avoided_import_usd` and `displaced_export_usd`
separately, never pre-summed (CLAUDE.md §1b); on the real measured year, method (b) puts
~74% of the floor's cost in avoided grid import and ~26% in displaced solar export credit
(method (a): ~76% and ~24%), priced at very different marginal rates.

**Reconciliation (`gap_decomposition`).** The two methods disagree by a small, fully
explained amount (-1.23% on the real measured year). The primary mechanism is PCIA
(`rates.PCIA`, $0.02828/kWh) being priced differently inside a (year-month, season,
period) bucket whose net sign does not change: monthly netting values an extra exported
kWh sitting inside an already net-positive bucket at the full retail energy rate (credit +
PCIA, since it is really just offsetting more of the same net-positive import), while
method (a)'s flat price_map always prices a "leftover" kWh at the plain export credit
rate, undervaluing it by PCIA/kWh. The symmetric case (an avoided-import kWh inside an
already net-negative bucket) overvalues by PCIA/kWh in the opposite direction.
`sign_flip_buckets`, buckets whose aggregate sign flips between the billed year and the
counterfactual, is a smaller, secondary contributor, reported as `sign_flip_residual_usd`
(gap minus the PCIA effect). Sign flips are not the sole cause of the gap: a
counterexample with metered solar, zero sign flips anywhere, and a real nonzero gap is one
the sign-flip-only story predicts as ~$0 and the PCIA mechanism predicts correctly.
`test_quiet_night_floor.case_reconciliation_gap_is_explained_by_pcia_not_
sign_flips`
asserts both that the sign-flip-only prediction misses (falsifying it) and that the PCIA
prediction matches closely (confirming it) on the same fixture.
`pricing.reconciliation.scope_of_agreement` states what this reconciliation does and does
not prove: it validates the netting/aggregation treatment only (both methods share the
identical `_split_floor` allocation and the identical `rates.py` constants), not the rate
constants themselves and not the physical floor-allocation model, where the larger,
separately-quantified `floor_assumption_violations` limitation actually lives.

**Sensitivity (issue AC4, `sensitivity_per_100w`).** Re-bills (method b) at 100 W steps
from 100 to 1,200 W (`MAX_REDUCTION_W`). The ladder's `reduction_w` axis counts watts
removed from the measured floor, not a resulting floor level: the 100 W rung is the first
100 W stripped off the 1,030 W floor as it stands, and the 1,000 W rung is the tenth such
step, priced for a household that already stripped 900 W. `usd_per_100w_at_current_floor`
is therefore the first rung ($322.66), which is the rate a household standing at its own
measured floor is asking for; reading a deeper rung as "the step nearest this floor"
prices the wrong slice, and the field's own `note` states the axis so a consumer cannot
repeat that reading.

`marginal_range` publishes the spread twice, and neither half isolates tariff curvature.
`reachable` covers the rungs at or below the measured floor (100-1,000 W,
$289.06-$322.66); `full_ladder` adds the 1,100 W and 1,200 W rungs ($248.97-$322.66),
which ask for more than the floor holds. The two labels differ only in where the boundary
is drawn, and the boundary is drawn at the median floor (1,030 W) while `_split_floor`
clamps per interval against that interval's own metered import and drops the remainder
where there is no generation. A median is not a minimum, so rungs well below the boundary
are clamped as well, and calling the lower range "the removal the metered load can supply"
claims more than the split delivers.

The 1,000 W rung measures the size of that error, and every figure in this paragraph comes
from the four per-rung fields the artifact publishes: `requested_kwh`, `delivered_kwh`,
`dropped_kwh` and `marginal_delivery_ratio`. That rung asks for 8,760.0 kWh across the
year and the meter supplies 8,569.38 of it, dropping 190.62 kWh, or 2.18% of the request.
The dilution is concentrated in the rung's own marginal slice (the tenth 100 W), whose
`marginal_delivery_ratio` is 0.9259: it delivers about 811 of the 876 kWh it asks for, so
7.41% of the slice is discarded before any rate is applied. Divide the slice's saving by
that ratio and it prices at $312.19 per delivered 100 W instead of the published $289.06.
That single correction accounts for $23.13 of the $33.60 `reachable` spread, 69% of it,
and the first rung is essentially undiluted at 0.9999, so the top of the range needs no
such correction.

Some figures in the rest of this section are computed from the private 15-minute interval
series and are not stored in `data/quiet_night_floor.json`, so the public artifact alone does
not reproduce them. They are: the interval shares (43.1%, 52.7% and 28.0%); the hour-of-day
placement of the dropped energy, its $0.4207/kWh price, and the three figures built on that
price ($27.30, $316.36 and 81%); and every flat-price-map channel figure (the channel rates
$0.3947, $0.3883, $0.2740 and $0.2892 per kWh and their ratios of 69% and 74%; the `leftover`
shares 27.17%, 33.44% and 38.73%; the per-delivered rates $317.00, $311.12 and $316.56; the
residuals $5.88 and $0.45; and the 92% share). The 69% delivery share of the `reachable`
spread is a different figure and comes from the artifact's per-rung fields.

The direct evidence for the shortfall is per-interval, and those `marginal_delivery_ratio`
fields are that evidence; `night_floor.p10_kw` is not, and must not be cited as though it
were. That field (0.822 kW against a 1.030 kW median) is a percentile over the 43 quiet
nights by their own nightly medians, one value per night; it says nothing about how many
individual 15-minute intervals sit under a rung. Measured over intervals instead (the
share of the year's 15-minute intervals whose metered import is below the per-interval kWh
a rung asks to remove, computed directly off the same `Consumption` series `_split_floor`
clamps against), 43.1% of intervals draw less than the 1,030 W floor asks, 52.7% less than
the 1,200 W rung asks, and 28.0% less than even the first 100 W rung asks. The interval
evidence is much stronger than the nightly decile it replaces, and the last of those three
figures matters most: clamping is not a deep-rung phenomenon that begins somewhere down
the ladder. It is present at every rung, including the one whose delivery ratio is 0.9999.
What changes along the ladder is where the clamped remainder goes, which the next
paragraphs take up.

That 69% is a lower bound on the delivery correction, not an upper one, because dividing
by `marginal_delivery_ratio` prices the dropped kWh at the slice's own blended delivered
rate ($289.06 / 811.10 kWh = $0.3564/kWh), and the dropped energy is not cheap energy. The
slice drops 64.90 kWh (876.0 requested less 811.10 delivered), and summed by hour of day
that energy peaks at 07:00-09:00 and 16:00-19:00, not overnight: the clamp bites wherever
metered import is already below the request, which on this house is the shoulder hours.
Value it instead at the import price of the period each dropped kWh actually falls in (a
TOU-weighted $0.4207/kWh, the dropped-kWh-weighted mean of `price_map_from_rates()`'s
import cell for each interval's own season and period) and the rung prices at $289.06 +
64.90 x $0.4207 = $316.36 per delivered 100 W instead of $312.19, making the delivery
correction worth $27.30 of the $33.60 spread, about 81% of it. That alternative valuation
is a decomposition of the measured slice at published rates, not a re-billed
counterfactual: no unclamped year is constructed and no unmetered kWh is credited. The
69% figure errs downward; a reader who prefers the conservative figure can keep 69%,
knowing that the correction for where the dropped energy sits is larger.

Apply the same division to every rung and the per-delivered-100W rate runs $322.69 down to
$312.19 across the reachable range and $309.55 at 1,200 W: a spread of $10.50 reachable
and $13.14 full-ladder, against $33.60 and $73.69 as published. Most of the published fall
is therefore incomplete delivery: each successive slice removes a smaller share of what it
requests. What survives the division is still not tariff curvature, and the division does
not isolate it, because a third mechanism sits between the two. `_split_floor` returns the
delivered energy in two channels worth very different money: `reduce_from_import`, energy
that comes off metered import, and `leftover`, the clamped remainder credited as extra
export where generation is nonzero. Price each marginal slice's two channels at the flat
price map (`pricing.price_map`'s import and export cells, without method (a)'s interval NBC
adjustment), divide each channel's dollars by that channel's own marginal kWh, and the
interval series gives the two rates (the prices are public, the per-channel kWh are not): on
the measured year the marginal import channel is worth $0.3947/kWh at the first rung and
$0.3883/kWh at the 1,000 W rung, while the marginal export channel is worth $0.2740/kWh
and $0.2892/kWh at the same two rungs, 69% and 74% of the import channel's own rate at the
same rung, or about three-quarters as much. And the mix drifts: `leftover` is 27.17% of
the first rung's delivered energy, 33.44% at the 1,000 W rung and 38.73% at 1,200 W. A
"per delivered kWh" rate is therefore an average over a changing blend of a dearer and a
cheaper channel, and it falls partly because the blend shifts toward the cheaper one, apart
from any movement in either channel's own rate.

Size the two with a shift-share on that flat price map, which, unlike method
(b)'s monthly netting, factors exactly into per-channel rates times per-channel
quantities. Priced that way, the per-delivered-100 W rate falls from $317.00 at the first
rung to $311.12 at 1,000 W, a residual of $5.88 after the delivery division. Hold the
channel mix at the first rung's 27.17% leftover and let only the per-channel rates drift, and
the same rate falls from $317.00 to $316.56, a fall of $0.45 before rounding. That $0.45 is
the fall at the first rung's fixed channel shares; it depends on that choice of shares and is
not a measurement of tariff curvature. The other 92% of the $5.88 that survives the delivery
division comes from the change in the channel shares themselves, from 27.17% leftover to
33.44%. Both figures are a
decomposition of the measured slices at published rates, not a re-billed counterfactual.
They also do not carry over unchanged to the published method (b) numbers, whose residual
is larger ($10.50 against the flat map's $5.88) and which differ from the flat map by
method (a)'s interval NBC adjustment and by the monthly netting the reconciliation above
quantifies. So the safe reading of the published
figures is the bounding one: the per-delivered-100 W figures ($322.69 down to $312.19
reachable, $309.55 at 1,200 W) still include the channel-mix effect and are not a measurement
of curvature.
Three mechanisms move the published marginal (incomplete
delivery, the drifting import/export channel mix inside the delivered energy, and the drift
of each channel's own rate), and dividing by `marginal_delivery_ratio` removes the first of the three and
only the first.

Prose that quotes the published spread must say the removal is partly unsupplied; quoting
$289-323 as a range the metered load supplies repeats the error these fields exist to
expose, and `marginal_range.note` states the same limitation on the artifact itself.

The general linear-fit slope inherits the same dilution, and issue #264 requires every fit
that spans rungs the floor cannot supply to say so in its own name, not just in a shared
note: `usd_per_100w_general_average.value_usd` ($310.72) fits the 100-1,000 W reachable
rungs alone and is still pulled down by their own clamping, while
`usd_per_100w_full_ladder_average.value_usd` ($303.64) fits the whole 100-1,200 W ladder
and is pulled down hardest by the 1,100 W and 1,200 W rungs that exceed the measured
floor. `linearity_note` carries the reachable-only max deviation ($25.71, 0.83% of savings
at 1,000 W); `linearity_note_full_ladder` carries the same figure across the full ladder
($73.74, 2.03% of savings at 1,200 W). Neither pair measures curvature, for the reason
above: a bucket sign flip inside the tested range
would show up as nonlinearity here, but so does dropped energy, and so does the drifting
import/export channel mix. Dividing each rung's saving by its `marginal_delivery_ratio`
separates out the dropped energy and nothing else; the channel mix survives that division.
On the flat price map, the change in channel shares carries most of what is left, per the
shift-share above.

**Battery interaction (issue AC5, `battery_interaction`).** Re-runs
`battery_dispatch_policies.run_batt` (same published policy, same Powerwall 3 config, the
same steady-state SOC convergence §3.24 established) on the baseline and floor-removed
series, isolating the floor's own effect (no EV-shift behavior model stacked on top). On
the real measured year, removing the ~1 kW floor cuts the battery's own marginal saving by
roughly 44%: the floor persists into the 4-9pm on-peak window the battery discharges into,
so a smaller floor leaves less expensive import for the battery to displace. Reported with
a noted, uncorrected confound: `run_batt`'s high-power gate is evaluated on each
series' own import values, so a small amount of energy becomes servable only in the
counterfactual purely because the floor's removal pushed it under the gate threshold, not
because of any real behavioral change (~$26/yr in the conservative direction on the real
year).

**Confidence labels (issue AC6).** `confidence_labels()` keeps the measured load (two
source series with unresolved acquisition independence: 15-minute import data and SAM hourly load) separate from
the attested cause (owner's word only, report prose, not independently verified with a
plug-meter study), and separately labels the pricing and battery-interaction sections as
modeled (both assume the measured floor magnitude holds constant across all 8,760 hours of
the year).

**The 43-vs-44 quiet-night discrepancy (issue #114), investigated.** This script's own
measurement (43 quiet nights, median 1.03 kW) and §3.11's `phantom` figures (44 nights,
1.025 kW) are allowed to disagree by design; `cross_check_night_floor` reports the gap as
a corroboration, not an assertion of equality. Issue #114 asked for the specific mechanism
behind the 1-night gap, evidenced. Checking EV presence only within the 43 nights this
script's gate already selected cannot test what an independently-applied EV-free rule
would select from all 365 nights, so the investigation cross-references
`behavior_rebuild.detect_sessions` against every one of the 365 measured nights:
- §3.11's "44 EV-free quiet nights" phrasing suggests phantom's rule is EV-session
  absence, not (or not only) a demand-magnitude gate. Classifying nights by "zero EV kWh
  in the window" alone (no demand gate at all) gives: 1-5am window 69 (of 365 eligible
  nights), 0-5am 49 (365), 0-6am 42 (365), 1-6am 59 (365), 9pm-6am (the literal
  "overnight" reading) 40 (of only 364 eligible: this wrapped window's own final calendar
  date has no "next day" data to read, so it's excluded as ineligible, not counted as
  non-quiet; see the committed
  `issue_114_investigation.ev_absence_by_window.*.n_eligible_nights` field). Several land
  close to 43/44 in count, so EV-absence is a live, plausible candidate. But none of these
  EV-free-only variants reproduces phantom's own median/p10 (1.025/0.785 kW); the
  closest-by-count 0-6am variant gives median 1.08, p10 0.822, both above phantom's
  figures, so EV-absence alone is not a sufficient rule either.
- A gate-boundary case exists on 2026-05-03: one interval reads exactly 0.500 kWh (2.00
  kW), landing exactly on `HIGH_DEMAND_GATE_KW` under this script's `>=` comparison, which
  excludes the night. A `>` comparison would flip it to quiet, illustrating the kind of
  sensitivity that could produce a 1-night gap, but not confirmed as the specific missing
  night: including it moves May's monthly median from 0.845 kW to 0.85 kW, while
  `phantom`'s own May figure is 0.845 kW, the value this script already reproduces exactly
  without that night. Since July is the one month whose median actually differs between
  the two artifacts (1.04 here vs 1.035 published), the missing 44th night, if there is a
  single one, more likely sits in July.
- A 1-5am gate sweep, executed on the committed dataset (July's other nights do not all
  peak at 12 kW or higher: 2026-07-09 peaks at 4.40 kW and 2025-07-25 at 6.64 kW, both
  well under 12): raising the gate does add a 4th July quiet night, but only at ≥4.5 kW,
  where it also grows the total count to 62 (median 1.05, July median 1.045), far past
  phantom's 44. The current 2.0 kW gate is the only value tested that keeps the total near
  phantom's 44 (43) while July stays at 3, not 4; gate values in between (2.5–4.4 kW) grow
  the total (51–61) without ever adding a 4th July night. A single uniform gate change
  cannot reach phantom's July figure without also blowing the total count far past 44; if
  phantom's rule really differs from this script's specifically in July, it is not a
  simple uniform-gate difference. A per-month or non-gate mechanism would be needed, which
  was not tested here.
- `phantom` has no lost generator to recover:
  `git log --diff-filter=A -- data/
  extra_results.json` shows it was added directly as a
  data file (commit 29f8573, "Add soiling, cleaning-study, carbon, and extras data
  outputs") with no generator script ever committed alongside it, consistent with
  `analysis/extra_results.py`'s own documentation that `phantom` is a one-time in-session
  computation this repo has no reproducible record of (issue #34/PR #103's deliberate
  decision to freeze it instead of reverse-engineering a methodology that cannot be
  verified).

**Conclusion:** the exact night(s) and exact rule behind the 44-vs-43 gap are not
recoverable from currently available evidence (CLAUDE.md §0). What is established: an
EV-session-absence rule is a live, count-plausible candidate for phantom's own "EV-free"
description (several tested windows land within a few nights of 43/44), and EV-absence
alone does not reproduce phantom's own median/p10 shape (every tested window comes out
measurably above phantom's 1.025/0.785 kW). What this evidence does not establish is why:
whether the original rule combined EV-detection with something else, used a different
EV-detection method than `detect_sessions`, or was not EV-based at all despite the
"EV-free" label; the evidence bounds the space of plausible explanations without selecting
one. No artifact was changed as a result of the investigation's own conclusion (the new
`issue_114_investigation` diagnostic field is a real artifact addition, committed so these
counts, sweep values, and boundary nights are pinned by a test and not hand-typed prose):
`quiet_night_floor.json`'s own 43/1.03 kW figures remain its independently reproducible
measurement, and `phantom` stays frozen per the already-documented issue #34/PR #103
decision.

**Reproduction.** `price_map_from_rates()` computes the price map straight from `rates.py`
(the canonical module) and cross-checks it against the committed
`data/extra_results.json ->
price_map` the issue cites, to the cent, never reading that
artifact as the operative rate source. `quiet_night_floor.json` is written directly to
`data/` (repo-root discovery, atomic tmp-then-replace, the same convention §3.24/§3.27
use); `test_quiet_night_floor.py` covers the night-floor extraction, both pricing methods
individually, the reconciliation (including the falsifying test above), the sensitivity
calculation, the confidence-label distinction, and byte-identical artifact regeneration.

### 3.29 `analysis/all_electric_endgame.py` — costing the all-electric endgame (`data/all_electric_endgame.json`)

**Purpose (issue #20).** Appliance-by-appliance paybacks understate the last gas
conversion, because only the final one could ever release a per-meter fixed charge. This
script prices the remaining two gas conversions (water heater, furnace) alone, together,
and in each of the two possible sequences,
checks whether a per-meter charge exists to release at all, enumerates every remaining gas
end use, checks service headroom, and researches meter removal, reusing
`heat_pump_conversion.py` (issue #1/#109) and `service_headroom.py` (issue #6) instead of
reimplementing either.

**AC1: fixed vs. volumetric charges.** Two real gas bill PDFs were read directly (a
9-therm summer statement and a 61-therm winter statement, `FIXED_CHARGE_EVIDENCE`): every
line item on both is a $/therm rate or a percentage of one; no fixed/customer charge
exists on this household's GR-Residential rate at all. `fixed_charge_regression()` puts a
real number on index.html's existing qualitative "near-zero fixed floor" claim: fitting
all 30 real billed periods' own `(therms, billed_amount)` pairs gives an intercept of
**−$2.25 ± $2.81**, within about one standard error of zero. There is no tension between
that regression and a per-meter charge to resolve: the regression is correct because the
charge does not exist, and the bill PDFs establish that independently of the regression's
own intercept.

**AC2: remaining gas end uses.** `gas_end_use_enumeration()` reuses
`heat_pump_conversion.
isolate_heating_therms()` unmodified: the HDD regression's floor
(137 therms/yr) and heating slope (205 therms/yr) sum to the annual total by construction
(a regression's own intercept and slope are complementary components of the same fit). A
second, independent cross-check was added here: the printed therms of the 12 gas
*statements* in the fixed audit (service 2025-06-27 to 2026-06-26) sum to 341, against the
342 rounded, annualized therms from daily meter readings over a different window. The two
meter-read processes (a monthly statement read and an export of one total per day) agree
to 0.3%.

What the floor actually *is*, beyond "at least the water heater," is reported here as
**not determined**, and not filled in from a private inference. Reading
`private/household.yaml
-> panel.schedule` and `panel.no_dryer_or_water_heater_circuit`
directly (both read from equipment photos for issue #6) to argue cooking is electric here
is exactly what the repo's own pre-commit privacy gate refuses: TECHNICAL.md §11.3 tiers
both fields `private-only` precisely because "the same fact... is available publicly from
`appliance_fuels`, which is where an artifact takes it from," and publishing a
panel-derived inference in a committed artifact would leak private intake detail
regardless of how strong the private evidence looked (CLAUDE.md §4 forbids that outright).
`cooking_fuel_evidence()` reads *only* `household.appliance_fuels`
(DATA-SOURCES-CHEATSHEET.md's own direct-answer, public-ok field for this exact question),
which was never filled in `private/household.yaml`, so the function, and every downstream
section that depends on it, reports the fuel mix as unknown.

That narrows AC6/AC7: it is **not determined** whether a third gas end use (cooking, a
clothes dryer, or both) remains unconverted after the two conversions the issue's own body
names. `third_end_use_gap()` sizes only the *possibility* of a clothes dryer's own usage
(a national, uncited-to-this-household benchmark bracket of 3.2–9 therms/month,
"estimated" tier, never asserted as evidence one exists here) and states that the gas
meter cannot be confirmed removable after only the two named conversions until
`household.appliance_fuels` is answered directly. A fully costed dryer conversion, if one
turns out to be needed, is out of this issue's own scope box and is named as a follow-up.

**AC3/AC4: water-heater costing and real-interval electric rebilling.** The gas saving
of the floor is priced by `floor_savings_by_period()`, a sibling of
`heat_pump_conversion.gas_savings_by_period()`. Both use one function,
`heat_pump_conversion.period_gas_charges()`, which prices the three per-therm charges of
one billing period in one state. A saving is the difference between two states of the same
period (`period_gas_saving()`): the period as billed, and the period with the appliance's
therms removed.

**One allocation of each statement's billed therms (`ALLOCATION_RULE`,
`allocate_period_therms()`).** Two estimates claim therms from one meter read: the
non-heating floor (the regression's daily floor times the period's days) and space heating
(each day's HDD share of the annual estimate, capped at that day's reading less the floor,
`_capacity_capped_days()`). The daily readings of a period do not sum to its billed therms,
so the two claims together can exceed what the statement billed. The 2026-06-01 statement
bills 15 therms against 11.28 of floor and 5.84 of capped heating. Each statement's billed
therms are therefore allocated once, in this order:

1. The floor, at most the billed therms.
2. Space heating, at most the billed therms that the floor leaves. Heating that does not
   fit is clipped, every day of the period by the same factor (`allocated_heating_days()`).
3. The rest: billed therms that neither estimate claims.

The same allocated therms are removed from the gas bill and converted to replacement
electricity, in the single-appliance states and in the joint state. The generator stops
when an appliance's gas-state therms and electric-load therms differ by more than rounding,
for the year and for each statement (`therm_allocation.by_appliance`, `by_statement`,
`gas_and_electricity_use_the_same_therms_on_every_statement` true). The electric therms of
a statement are read back from the added-load series that a billing call priced: the kWh
that series holds on the days the statement's therms were placed on, divided by
`kwh_per_therm` (`therm_allocation.by_statement_basis`). The read-back covers these
series: for the water heater, every UEF and schedule case of the standalone re-bill and
the series of the joint re-bill; for the furnace, the series of the joint re-bill. It
excludes three groups of series. The standalone furnace re-bill belongs to the other
generator, `heat_pump_conversion.py`, and is not read back here. The share scenarios and
the payback crossover scale a series built from the same schedule, and those scaled
series are not read back. The
largest statement difference is 0.0003 therms for the water heater and 0.0 for the
furnace (`largest_statement_difference_therms`).

**Each statement day's water-heater therms convert to electricity on that date for 338
of the 365 statement days; the other 27 days (7.59375 therms), which fall before the
electric window, are a modeled placement on the same month and day in 2026, inside it
(`therm_allocation.water_heater_electric_schedule`, `water_heater_electric_schedule()`).**
The gas statements and the electric interval year do not cover the same days. The
electric window runs 2025-07-24 to 2026-07-23; the statements of the fixed annual window
hold 365 statement days (`statement_days`).
338 of them fall inside the electric window and keep their date. The other 27, all on
the statement dated 2025-07-30, fall before the window and are placed on the
electric-window day with the same calendar month and day. No electric day is left without
water-heater load (`electric_days_with_no_water_heater_load` 0). The rule applies to every
water-heater electric figure: each UEF and schedule case, every share scenario, the
standalone payback crossover and the joint re-bill (`applies_to`). The generator stops
when a statement day has no day with the same calendar date in the electric window.

On the fixed annual window the allocation places 341.0 billed therms: water heater
134.20, space heating 141.05, rest 65.76. Heating is clipped by 4.15 therms/yr in all, on
the statements dated 2025-10-29 (0.69), 2026-04-30 (1.33), 2026-06-01 (2.12) and 2026-06-30
(0.01) (`heat_pump_conversion.json` `therm_allocation.statements_with_clipped_heating`).
The 141.05 allocated and 4.15 clipped therms are quoted from `heat_pump_conversion.json`
(`reconciled_heating_therms_yr`, `therm_allocation.heating_therms_clipped_to_billed_yr`),
which sums its statement rows after it rounds each to a hundredth of a therm.
`gas_states.appliance_therms` in the endgame artifact rounds the unrounded annual sums
instead and carries 141.04 and 4.14 (`appliance_therms_rounding`); the two artifacts
describe the same therms. Row rounding accumulates, so a column of rounded statement rows
can differ from its annual figure by more than a hundredth:
`gas_states.by_statement_sum_less_annual_therms` holds, per column, the sum of the
rounded rows less the annual figure. It is 0.01 therms for the furnace column and for the
clipped-heating column, which is the 141.05 against 141.04 and the 4.15 against 4.14
above. It is -0.02 therms for the water-heater column: the rounded water-heater rows sum
to 0.02 therms less than the 134.20 annual figure. `therm_conservation_check`
confirms, per statement, that the four parts equal the billed therms and that each state's
read equals the billed therms less the therms that state removes.

**One series of segment totals, and a prorated counterfactual read
(`SEGMENT_TOTAL_SERIES`, `COUNTERFACTUAL_READ_RULE`).** A statement prints one meter read
for the period. Where a rate changes mid-cycle, the statement splits that total across the
rate segments by their share of the period's days and bills each share. A state with gas
removed is billed the same way, in two steps:

1. The state's period read is the billed therms less the therms removed in that period,
   never below zero.
2. Each rate segment of every per-therm charge (Gas Service, the Gas Energy Charge, and
   the Public Purpose Programs / State Regulatory Fee line) holds its day-count share of
   that read (`_segment_billed_therms()`, in `period_gas_charges()`).

Only the sum of the removed therms enters the price. The day on which a therm was burned
does not. In a two-day, 20-therm period priced at $1 then $2, the bill is $30; removing 10
therms leaves a 10-therm read prorated 5 and 5, which costs $15, so the saving is $15
whichever day the therms came off. The daily Green Button readings are a different
quantity. They decide how many heating therms a day can carry and never where a therm sits
on a bill: on the 2026-01-29 statement's 5-day segment the daily readings sum to 16.24
therms and the day-count share is 11.25.

The shares are not rounded to whole therms. A counterfactual read is fractional and no
statement shows how such a read rounds, so every state, the as-billed state included, is
priced on unrounded shares. A modeled as-billed charge can therefore differ from the
printed one by the price of a fraction of a therm per segment.

What the tracked data shows about the statement proration: `data/bill_gas_detail.csv`
carries printed segment therms for the fee line only, where that line splits
(2025-01-29 and 2026-01-29). Both are the day-count shares rounded to a whole therm (15 and 82 of 97
therms against 15.16 and 81.84; 11 and 61 of 72 against 11.25 and 60.75; 5 and 27 of 32
days). The file carries no printed segment therms for Gas Service or the Gas Energy
Charge, so tracked data cannot check those lines. A read-only pass over the private gas
statements found every printed segment quantity within half a therm of its day-count share
and summing to the period total, wherever Gas Service or the Gas Energy Charge splits. No
committed test repeats that pass.

**Two checks that stop the run (`flat_rate_check`, `therm_conservation_check`).**
`gas_removal_states()` re-prices the four states at one dollar a therm on each of the
three charges and both tiers. With one rate, segment boundaries cannot change a charge, so
each state must cost three dollars times its therms: as billed $1,023.00, water heater
removed $620.41, furnace removed $599.87, both removed $197.28. The generator stops when a
state differs. Because every state prorates a read that is never negative,
`therms_removed_beyond_billed` is 0.0.

**A split fee line takes dates only from quantities that reproduce them
(`_other_fees_day_ranges()`).** The fee line prints a split by therm count, with no day
counts and no dates. Its segments take the day ranges of a day-based charge type only when
both conditions hold for the same period: that charge type splits into the same number of
segments, and the fee line's printed therm quantities equal the day-count proration of the
period's therms over those ranges to within half a therm and sum to the period's therms
(`_fee_therms_match_day_proration()`). The Gas Energy Charge is tried first, then Gas
Service. Equal segment counts alone establish nothing: two 15-day energy segments beside
fee quantities of 5 and 25 therms do not date the fee change, and the pricing run stops;
the matched rate selection reports the same case as `unavailable`. Both
statements that split in this corpus pass (2025-01-29 and 2026-01-29, the quantities
above).

**A segment with no printed nonbaseline rate.** Such a segment billed no nonbaseline
therms. The unrounded share can still sit a fraction of a therm above the day-count share
of the allowance, because the statement rounds both to whole therms.
`_gas_service_charge()` prices the segment wholly at the baseline rate when the billed
total exceeds the allowance share by at most `SEGMENT_ALLOCATION_TOLERANCE_THERMS` (0.5
therm, inclusive). Beyond that, the therms above the allowance have no rate and are not
priced. `period_gas_saving()` stops the run when a removal changes them, and
`all_electric_endgame.gas_removal_states()` stops the run for any state total that holds
them. The largest overflow in the fixed annual window is 0.46875 therms (2025-10-29,
segment 0).

**Top-of-ladder pricing, confirmed with a hand-worked example.** Pricing the floor at the
*bottom* of each Gas Service segment's tier ladder, on the reasoning that "always-on usage
occupies the cheap tier first," is backwards. The dollar savings from removing any
quantity of usage from a bill is a whole-bill delta, `bill(T) - bill(T-X)`, which under a
convex (tiered) rate is always exactly the cost of the top X therms of the original total,
a general mathematical fact about savings from a reduction under increasing marginal cost,
true regardless of which appliance the removed X therms are conceptually attributed to.
Whichever end use is being removed is marginal to that removal; the furnace's own removal
(heating converts, floor stays) is correctly priced at the top by
`heat_pump_conversion._gas_service_segment_tier_cost()` already, and the water heater's
own removal (floor converts, heating stays) needs the identical top-of-ladder treatment,
not its inverse. Concrete counterexample: a 60-therm period, 20-therm baseline allowance,
$2.00/$2.38 rates, removing 11 floor therms. True whole-bill savings `bill(60) -
bill(49)`
= 11 × $2.38 = **$26.18** (every removed therm was marginal); the bottom-of-ladder method
gives 11 × $2.00 = **$22.00**, a 16% understatement. The published saving is that
whole-bill delta, priced as two states by `period_gas_charges()`. The marginal-slice form
of the same saving, `_priced_at_top_of_ladder()` (a thin wrapper around
`heat_pump_conversion._gas_service_segment_tier_cost()`), stays as the independent second
statement that `gas_removal_states()` checks the state differences against (below).
Regression-tested by `case_priced_at_top_of_ladder_spills_into_nonbaseline` and
`case_priced_at_top_of_ladder_matches_reviewers_hand_worked_example`, which reproduces the
counterexample above.

Two further real-data traps matter in any per-day gas-cost allocation:

- **Day-level capping against the daily meter export amplifies read-date noise.** Capping
  the floor at `min(floor_per_day, that day's real gas.csv reading)`, mirroring heating's
  own `_capacity_capped_days()`, does not work here. 143 of 365 real days in `gas.csv`
  read *below* `floor_per_day` (0.376 therms/day), all 143 of them at exactly 0.00 (the
  dataset is bimodal at this resolution: every real day reads either 0.00 or ≥1.014
  therms, no partial values in between), which is ordinary meter-read-date batching noise,
  not zero usage. Applying a day-level cap against that noise understates the annual floor
  by roughly 40%. `floor_per_day` is already a regression output, smoothed across a full
  year of exactly this same noise, so it is applied uniformly per day; `gas.csv`'s own
  daily resolution is not consulted for the floor's own capacity at all
  (`_floor_capped_days()`'s own docstring has the full account).
- **An uncapped floor can exceed a low-usage period's own real billed total.** With the
  day-level cap removed, the lowest-usage statement of the fixed annual window
  (2025-07-30, 9 billed therms over 32 days, rank 12 of the 12 in that window) would be
  assigned 10.5 floor-therms by the annual-average
  constant alone, more floor gas than the meter actually read that month, since the
  regression's floor is a year-round average and this household's real non-heating usage
  is not perfectly flat month to month. `_floor_capped_days()` caps at the *period's own
  real billed total* (`bill_periods_gas.csv`'s own `therms` column) divided evenly across
  its days instead: the real, non-noisy meter read, not the noisy daily export.
  Across the whole corpus the minimum is the 8-therm statement of 2026-08-28, which is
  outside the fixed annual window and enters no saving.

Restricted throughout to the 12 gas statements of the fixed audit (service 2025-06-27 to
2026-06-26, the same window
`heat_pump_
conversion.py`'s own $406.87/yr heating figure resolves to),
`floor_savings_by_period()` gives **$360.38/yr** (134.2 floor-therms/yr) as the current
annual gas cost of the *whole* non-heating floor. The as-billed state of that window prices
at $922.08 on the unrounded series, against $922.34 of printed charges
(`gas_states.as_billed_vs_printed_usd`, difference −$0.26). The difference is the
statements' whole-therm rounding of each segment. Savings are differences between states
on the one series, not against the printed total. Because that floor's own composition beyond the water heater is not
determined (above) and cannot be separated from a single, unsplit gas meter regardless,
this is reported as an explicit **upper bound** on the water heater step's own true
savings, not a precise water-heater-only figure
(`water_heater_conversion.upper_bound_caveat`).

**No single-point HPWH payback is published as the headline case.** The pure, 100%-floor
computation above is mechanically correct *if* the whole floor is water heating, but that
composition is not determined (AC2); publishing its own payback alone would treat an
unverified assumption as settled precision, which CLAUDE.md §0 forbids.
`water_heater_share_sensitivity()` re-runs the same real-interval-billed computation (a
real re-price: `floor_savings_by_period()`'s own `water_heater_share` parameter takes that
share of each statement's placed floor before re-running the full tier-pricing loop, and
`wh_
electric_cost_scenarios()` re-sizes the HPWH's own electric load from the scaled
therms; a linear dollar-scaling of the 100% figure would be wrong, since tiered rates
aren't exactly linear in therms) at three scenarios: `100pct_full_floor` (the pure
computation, still a live possibility if this household has neither a gas dryer nor gas
cooking), and two dryer scenarios, `if_dryer_present_at_benchmark_low` and
`if_dryer_present_at_benchmark_high`.

Each dryer scenario subtracts the benchmark's therms from the allocated floor
(`water_heater_share_scenarios()`, `water_heater_share_leaving()`). The allocated floor is
the 134.20 floor therms the statements hold (`allocated_floor_therms_yr`,
`allocated_floor_therms()`). It is not the 137-therm floor of the HDD regression, and no
share is inverted from a percentage of that regression floor. The low end of the dryer
benchmark is 38 therms/yr, which leaves the water heater 96.20 therms, a 71.7% share
(`water_heater_share` 0.7168). The high end is 108 therms/yr, which leaves 26.20 therms, a
19.5% share (0.1952). Every statement keeps that share of the floor it holds. The
generator stops when a named quantity leaves the water heater nothing. The percentages in
`third_end_use_gap` are of the regression floor (`pct_of_floor_denominator_therms_yr` 137)
and the share scenarios do not use them.

**Those three scenarios are not a "bounded sensitivity range."**
`cooking_fuel_
evidence()` and `gas_end_use_enumeration()` already say gas cooking (in
addition to a dryer) might also share the same non-heating floor, unresolved by the same
missing `household.
appliance_fuels` answer; if cooking is gas, the true water-heater
share could sit *below* the 19.5% "low" scenario, so calling those three a bound would
overstate the evidence. `COOKING_
THERMS_YR_RANGE` (40–60 therms/yr for a typical 4-burner
gas range/cooktop, chefsresource.com and prodhut.com, 2026, corroborated in order of
magnitude by a separate monthly-usage-pattern estimate from learnmetrics.com, 2026, the
same consumer/contractor-guide evidentiary tier the dryer benchmark already uses) sizes
cooking's own possible claim on the floor the same way the dryer benchmark sizes the
dryer's.

**The dryer-and-cooking-high-ends-combined residual is not a fourth scenario.** Publishing
that residual (`residual_if_dryer_and_cooking_both_present_at_benchmark_high`) as a live
fourth "scenario", complete with its own $0.00/yr floor savings, $0.00/yr net savings, and
a "no payback" table row, would be wrong: 108 dryer-therms/yr + 60 cooking-therms/yr = 168
exceeds the 134.20 floor therms the statements hold and the regression's 137-therm floor
(78.8% plus 43.8% = 122.6% of the regression floor, `pct_of_floor_denominator`), so that
residual share is **0.0**. That is internally impossible for this household, a stronger
defect than being unverified: the issue's own body states "water heating is gas today,"
and `gas_end_use_enumeration`'s own `non_heating_floor.floor_composition` already states
the floor is "at minimum the water heater", so a scenario asserting the water heater's own
share is exactly zero asserts something already known false about this household. The
mechanical arithmetic only shows that `DRYER_THERMS_PER_MONTH_RANGE`'s own high end and
`COOKING_THERMS_YR_RANGE`'s own high end, two independent, uncited-to-this-household
external benchmarks, cannot both be true simultaneously for this household; it does not
show the water heater itself uses zero gas. Publishing that arithmetic as a fourth payback
scenario would overstate certainty in the opposite direction from the earlier concern
(CLAUDE.md §0 forbids asserting a known-false input as a live outcome just as much as it
forbids overclaiming an unverified one). The script reports exactly three live scenarios
(100%/71.7%/19.5%) plus a separate, non-scenario `benchmark_incompatibility_check`: the
mechanical residual-share number is kept (a checkable computation showing exactly how far
the two high ends overshoot the floor), but it carries no
`floor_savings_annual_usd`/`electric_cost_increase_usd`/`annual_net_savings_usd`/`payback`
fields and does not appear among `scenarios`; a known-false input has no payback to
report. Inventing a small-but-nonzero floor share instead was considered and rejected: no
source pins what this household's own true minimum water-heater share actually is, so any
such number would itself be a guess, the same evidentiary failure from the opposite
direction. None of the three live scenarios is asserted as a proven mathematical bound:
the benchmarks are external and uncited to this household, and an even lower true share (a
heavier dryer or cooking load, or another unlisted gas end use) cannot be ruled out from
them. Every payback this script publishes downstream carries a `not_verified_caveat`
pointing back to this table, which describes the three shares as illustrative scenarios
and leaves the 100% figure unsettled.

Electric load placement mirrors `heat_pump_conversion.build_hp_load_series` /
`electric_cost_scenarios` exactly (absorb existing solar first, spill into new grid import
only once that interval's export is exhausted, re-bill the whole measured year with
`rates.bill_nem()`, CLAUDE.md §1b) with a different day-weighting
(`build_wh_load_series`): each electric day gets the share of the annual kWh that its
allocated water-heater therms are of the year's (the schedule above, passed as
`day_therms`). Within the day the load is spread `uniform`, concentrated in
`super_off_peak`, or concentrated in `on_peak` (the high-cost bracket partner). `super_off_peak` is
`rates.period()`'s "sop" code, a HPWH's realistic discretionary-timer placement. The
scenario is named for the rate period it targets: on this household's EV-TOU-5 tariff sop
runs 00:00–06:00 plus weekday 10:00–14:00 and weekend 00:00–14:00, mostly overnight and
early-morning hours, and only the weekday 10:00–14:00 slice is solar-coincident, so a
"midday" label would misdescribe it (issue
#20).
Efficiency is UEF (Uniform Energy Factor, the correct metric for a storage-type heat-pump
water heater; it already folds in standby loss, unlike a furnace heat pump's COP), from a
cited product family (Rheem ProTerra, UEF 3.5–4.0, 2026-08). The existing gas water
heater's own efficiency (needed to convert metered therms into delivered heat, the
quantity a HPWH replaces; the same role `FURNACE_AFUE` plays for the furnace) is DOE's
federal minimum UEF for a residential gas storage water heater (0.60, the low end of the
0.59–0.64 band found). That is the assumption most favorable to the heat pump, the same
convention `FURNACE_AFUE`'s own comment establishes.

At the headline UEF (3.88), `uniform` distribution, 100%-floor basis: electric cost
increase **$224.03/yr**, net savings **$136.35/yr**, central-install ($4,200) payback
**30.8 yr** (20.5 yr low / 58.7 yr high install). At the more conservative 71.7%-share
basis: net savings $99.13/yr, central payback 42.4 yr. At the 19.5%-share basis: net
savings $29.35/yr, central payback 143.1 yr. The `super_off_peak` lean is far better on
the 100% basis ($72.38/yr electric increase, net $288.00/yr) and the `on_peak` lean erases
savings entirely ($431.14/yr electric increase, net **negative**), the same
real-interval-billing sensitivity `heat_pump_conversion.py` already established for the
furnace, now shown for the water heater too. Install-cost bracket ($2,800–$8,000, central
$4,200) is general contractor-pricing guidance (Angi/Fixr/HomeGuide/hotwater.com, 2026)
and carries the "estimated" tier; the furnace's figure comes from a CA-specific
engineering study. SGIP, the one CPUC incentive program covering heat-pump water heaters
specifically, closed its ratepayer budgets 2025-12-31 regardless of appliance type
(re-cited from `heat_pump_conversion.INCENTIVE_USD`'s own sources, not re-verified), so
`WH_INCENTIVE_USD = 0`.

**AC5 — service headroom.** Reuses `data/service_headroom.json`'s own already-committed
`heat_pump_only` case (`fixed_added_load_a=0`, i.e. panel-wide spare capacity before *any*
new 240 V load: 37.03 A conservative / 76.46 A measured) as the ampacity baseline. The
furnace conversion reuses the existing A/C circuit (`heat_pump_replaces_ac`, verdict
`pass`, which credits the outgoing A/C's own removed demand against the historical summer
coincident-peak basis, saying nothing about the incoming heat pump's own equipment
ampacity), so the water heater's own new 30 A/240 V circuit (NEC 422.13, 125% of a 4,500 W
backup element = 23.44 A) is checked against that same spare capacity, leaving 13.59 A /
53.02 A. **That remaining figure is a ceiling on the furnace heat pump's own MCA and does
not verify a fit** (issue #20): `heat_pump_only`'s own `remaining_headroom_a` is itself a
solved-for term (its own note: "No heat pump has been selected, so the term is solved for
rather than assumed: this is the largest minimum circuit ampacity that fits"), and
`heat_pump_replaces_ac`'s own `remaining_headroom_a` is the same solved-for shape (its own
`remaining_is`: "the largest heat-pump MCA that fits..."), so neither case gives a fixed
remaining number for an assumed real unit; subtracting only the water heater's own fixed
code load from either treats the furnace heat pump's own electrical demand as zero. No
specific heat-pump model is selected anywhere in this issue's own furnace analysis
(`heat_pump_conversion.py` prices a COP bracket, `COP_SCENARIOS`: 2.8/3.5/4.2, and no
single nameplate MCA), so `ampacity_verdict` is `not_determined` whenever the ceiling is
non-negative, since a `pass` would need a nameplate; it is a `fail` only when the ceiling
is already negative on both bases (i.e. even a zero-amp heat pump would not fit), which
holds regardless of which unit, if any, is eventually chosen. What would settle the
`not_determined` case: a specific heat-pump model's nameplate MCA, checked against the
13.59 A / 53.02 A ceiling. **Physical panel space is a hard blocker regardless**:
`service_headroom.physical_fit()` is called directly with the panel's own
already-committed `spaces_free=1`; a new 240 V circuit needs 2 adjacent spaces, and only 1
remains. This blocks the water heater's own new circuit independent of the ampacity result
and is not relieved by the furnace conversion (which frees no space of its own). The same
summer-only measurement-window gap `heat_pump_conversion.py`'s own docstring already names
for the furnace's winter-season demand applies here too, inherited rather than resolved.

**AC6 — meter removal.** WebSearch findings, each cited with a URL and fetch date
(`METER_REMOVAL_RESEARCH`): no fee to remove/cap a gas meter in most circumstances (a
consumer-advocacy source, not SDG&E's own tariff book); SDG&E's own Rule 11.H (the
electric tariff; the analogous gas Rule 11 PDF could not be located at a working URL)
requires only ≥2 business days' notice for a customer-requested discontinuance, no fee
named; SDG&E eliminated residential reconnection fees for *nonpayment* disconnections in
2020 (a different scenario). The cost of *re-establishing* gas service after a full
removal is marked **NOT DETERMINED**: a secondary source cited a $5.85 "Schedule SE"
figure that could not be verified against a current, fetchable SDG&E tariff PDF, and it is
unclear whether that figure (if current) would cover a licensed plumber's line
inspection/pressure test. It is flagged per CLAUDE.md §0, with what would settle it named.

**AC7 — two steps, two illustrative sequences, no installation order.** AC1's
$0-fixed-charge finding makes the "credit the release only to the final step" rule
trivially satisfied either way: crediting $0 to whichever step is last changes nothing.
`sequencing_and_paybacks()` reports each step's standalone payback with and without the
(zero) credit, for both steps (`final_step_alone_payback.by_final_step`), because neither
step is established as the final one. `standalone_payback_ranking` lists the two steps by
standalone simple payback, shorter first. It ranks two annual figures and is not an
installation order (`standalone_payback_ranking_basis`). All figures below are on the pure
100%-water-heater-share basis (the share rule above); `not_verified_caveat` points to
`water_heater_share_sensitivity` for the same figures at the lower shares.

**Four directly priced gas states (`sequencing_and_paybacks.gas_states`).**
`gas_removal_states()` prices the fixed annual window in four states, all on the one
allocation and the one series: as billed $922.08, water heater removed $561.70, furnace
removed $515.22, both removed $174.22 (`gas_charges_usd`). The states hold 341.0, 206.8,
199.96 and 65.76 therms (`state_therms`). Every gas saving in the artifact is a difference
between two of them.

- An appliance alone is the as-billed state less that appliance's removed state: water
  heater $360.38/yr, furnace $406.87/yr.
- Both together is the as-billed state less the both-removed state: $747.86/yr.
- The final step is the first appliance's removed state less the both-removed state
  (`final_step_gas_savings_usd`): the furnace after the water heater $387.48/yr, the water
  heater after the furnace $341.00/yr.

The final step is therefore two priced states. It is not a standalone figure less an
overlap that another basis estimates.

*Gas-side interaction.* The two standalone gas savings sum to $767.25/yr, which is
$19.39/yr more than the joint $747.86/yr (`interaction_usd`,
`tier_interaction_overstatement_usd`). `interaction_by_charge_type_usd` puts all of it on
Gas Service: $19.39, against $0.00 for the Gas Energy Charge and $0.00 for other fees.
Every state prorates its own period read and no state removes more than the billed
therms, so the two flat charges are additive. The gap comes from the tier ladder alone:
both standalone savings take the same nonbaseline therms off the top.

*The check is not a tautology (`marginal_slice_check`).* `_marginal_slice_saving()`
re-derives the joint saving a second way: two sequenced marginal slices per segment, in
each order, with `_priced_at_top_of_ladder()` for Gas Service and `_flat_segment_cost()`
for the two flat charges. It checks the tier arithmetic on the same proration. Both orders
give $747.86. The generator stops unless each agrees with the state difference to half a
cent. `check_states_match_standalone_figures()` also stops the run unless the states
reproduce the two published standalone gas savings.

This household's real gas corpus has 12 statements with a mid-cycle Gas Service rate change
(`bill_gas_detail.csv`, e.g. 2025-01-29: 5 days at $1.56901/$1.87417, 27 days at
$1.61980/$1.91783), so the states price each segment at its own printed rates. A
period-blended rate is a different basis.

*Electric-side correction: one joint physical allocation and rebill.*
`joint_electric_cost_scenario()` sums the furnace and water-heater added-load series
from their existing placement functions, absorbs solar once, and calls `rates.bill_nem()`
once. `electric_interaction_overstatement()` compares this joint increase with the two
independent increases: the current correction is **$0.07/yr** ($543.95 joint against $224.03 + $319.85).

For monthly bucket net `n`, energy cost is `E*max(n,0) - C*max(-n,0)`, where
`E = energy()` and `C = credit()`. NBC separately adds `NBC*max(interval_net,0)`.
Both costs are convex (`E >= C`, `NBC >= 0`). For nonnegative loads `a` and `b`,
`F(n+a+b)-F(n) >= F(n+a)-F(n)+F(n+b)-F(n)`, so the joint increase is at least
the independent sum before display rounding. A strict gap needs a monthly-energy or
physical interval NBC zero boundary. Shared solar absorption alone is insufficient;
inside fixed linear regions, the dollar increases add exactly despite physical overlap.
The tests retain that zero-gap case and independently derive a boundary-crossing gap.

**Basis match between `furnace_headline` and the joint rebill (issue #127).** Issue #119
moved `furnace_headline["annual_electric_cost_increase_usd"]` (the term this function
reads from `heat_pump_conversion.json`) onto that module's capacity-capped daily
placement, but left `joint_electric_cost_scenario()`'s own internal furnace-added-load
series on the older, uncapped `day_hdd/total_hdd` shape (`HPC.build_hp_load_series()`
called without a `capped_heat_by_day` key), since issue #119's own scope box named this
file's own accounting as a separate, pre-existing gap. That left
`electric_interaction_overstatement()` conflating the double-claimed-solar effect above
with a second, unrelated effect: two different placement bases for the same physical
furnace load inside one script, inflating $0.14/yr (pre-#119) to $2.74/yr. The script now
recomputes the capped per-day shape here too, via the same
`HPC.gas_savings_by_period(iso)` call `heat_pump_conversion.py`'s own `build()` makes
(`iso` is the same `HPC.isolate_heating_therms()` result this script already loads, and
the call is a deterministic function of the same real gas/weather data, so it reproduces
`heat_pump_conversion.json`'s own committed `reconciled_heating_therms_yr` exactly),
threaded into `furnace_iso["capped_heat_by_day"]` before
`joint_electric_cost_scenario()`'s own call. An assert (tolerance derived from the
recomputed period count, same formula as issue #119's own reconciliation check) fails
closed if a future private-data refresh regenerates one artifact but not the other. With
both bases consistent at issue #127, `electric_interaction_overstatement_usd` was $0.13/yr, close to the
pre-#119 $0.14/yr; #119 itself slightly changed the furnace's own headline electric cost.
`complete_transition_payback`'s own combined figures then moved as a result (unlike under issue
#119 itself, whose combined figures happened to net out unaffected): $191.67/yr →
$194.28/yr, 97.7 yr → 96.4 yr, a small improvement. The pre-#127 figures were internally
consistent given the joint rebill's own then-current inputs; they priced the furnace's own
joint-scenario electric cost on a shape this script's other reads of
`heat_pump_conversion.json` had already moved past. Neither `build_hp_load_series()` nor
`build_wh_load_series()` enforces a per-interval kW/circuit-amperage cap, and
`rates.bill_nem()` has no demand-charge component either, so summing the two series for
billing purposes does not interact with the panel-level cumulative-headroom check
`service_headroom_check()` (AC5) already makes for both loads together.

The combined figure is directly priced ("one pipeline per package figure... never by
adding numbers from different models," CLAUDE.md §9): the both-removed gas saving less one
joint electric rebill (`combined_savings_basis`). $747.86 − $543.95 = **$203.91/yr**
combined net saving, on a combined install of $18,729: **91.8 yr** payback. The naive sum
of the two standalone net savings is $223.37/yr ($136.35 + $87.02). It exceeds the
combined figure by $19.46: the $19.39 gas interaction plus the $0.07 electric interaction
(`standalone_sum_less_corrections_usd` $203.91 is the cross-check).

**Standalone and sequenced paybacks answer different questions.**

- **Standalone** (`final_step_alone_payback.by_final_step`, `savings_basis` "standalone"):
  the water heater 30.8 yr on $136.35/yr, the furnace **167.0 yr** on $87.02/yr. Each is
  the step as if it were the only conversion, identical with and without the $0 credit. It
  is not the payback of a step taken after the other.
- **Sequenced** (`sequenced_step_paybacks.by_order`, final step `savings_basis`
  "incremental"): the first step at its standalone saving, the final step at the joint
  saving minus the first step's saving, so the two step savings add back to the joint
  result (`step_savings_add_back_to_joint` true).

| Sequence (`sequence_kind` "illustrative") | First step | Final step adds | Final-step payback |
|---|---|---|---|
| `water_heater_then_furnace` | water heater, $136.35/yr, 30.8 yr | furnace, $67.56/yr | 215.1 yr ($14,529) |
| `furnace_then_water_heater` | furnace, $87.02/yr, 167.0 yr | water heater, $116.89/yr | 35.9 yr ($4,200) |

Both sequences sum to $203.91/yr. The $19.46/yr between a step's standalone and
incremental saving is the two interactions (`interaction_overstatement_usd`). Each step
carries a `status` of `payback` or `no_payback`; a step with a non-positive saving has a
null `payback_years`. The two sequences are priced the same way and neither is a chosen or
preferred sequence (`sequence_note`). The matched basis carries the same block under
`matched_june2026_basis.sequenced_step_paybacks`; a reader of one basis takes every figure
from that basis's block.

**The installation order is not determined (`installation_order`).** Every block that
compares the two steps carries `installation_order` "not_determined" and
`installation_order_missing_inputs`: the installation dates of the two appliances (the
length and season of the interval between them), a discount rate for that interval, and
the decision objective. This holds at every water-heater share, on both install-cost bases
and on both price bases. The savings here are repeated whole-year figures. Both sequences
end at the same joint saving and the same combined cost
(`same_joint_saving_and_combined_install_in_both_sequences` true) and differ only between
the two installations. What each appliance saves in that interval depends on its dates,
because the furnace saves in the heating months and the water heater all year.
`case_summer_interval_reverses_an_annually_dominant_step` holds a dated interval in which
the step that dominates on annual figures is behind.

`annual_comparison()` states what the annual figures do establish, as facts about annual
figures: `lower_install_cost_step`, `larger_annual_net_saving_step`, and `annual_dominance`
("holds" when one step costs no more and saves no less per year than the other and is
strictly better on one of the two). At the headline 100% share the water heater costs less
($4,200 against $14,529) and saves more per year ($136.35 against $87.02), so
`annual_dominance` holds on both price bases. That is not an order. No payback here
represents a confirmed meter removal: whether a third end use (AC2) remains unpriced and
unconverted is not determined.

**Price basis: the published figures mix two rate vintages; a matched basis is published
beside them.** Both `data/heat_pump_conversion.json` and `data/all_electric_endgame.json`
carry a `price_basis` block.

- `price_basis.published_result` (`single_rate_vintage` false). Electricity is
  `rates.bill_nem()` at the frozen June 2026 constants. Gas is each historical statement's
  own printed rates, segment by segment (`data/bill_gas_detail.csv`). The two fuels are at
  different vintages, so the published net savings and paybacks ($406.87/yr avoided gas,
  $87.02/yr furnace net, $136.35/yr water-heater net, $203.91/yr combined, 167.0, 47.1 and
  91.8 yr) are not a one-vintage projection (`CLAUDE.md` §9).
- `price_basis.matched_june2026_basis` (`single_rate_vintage` true). Electricity is
  unchanged. Gas uses the rates in force on 2026-06-01, the date the electricity rates
  took effect: for each charge type, the rate segment of the 2026-06-30 statement whose
  own service days include that date. The rates are baseline 2.00489, non-baseline 2.37832,
  gas energy 0.26781, other fees 0.15104 $/therm. They price the same therms, periods and
  tier positions as the published result (`quantity_basis`).

**How the matched gas rates are selected (`gas_statement_selection`,
`gas_rate_source_rows`).** The script does not type the statement.
`select_matched_gas_statement()` picks it by service coverage of the date the electricity
rates took effect. That date is the typed constant `rates.RATES_EFFECTIVE_DATE`
(`datetime.date(2026, 6, 1)`); `electricity_rate_effective_date()` stops the run unless
the value is exactly a `datetime.date`. No docstring is parsed, so the selection also runs
under `python -OO`. The statement issue date plays no part, because another household on
a different billing cycle covers the same tariff month under a different issue date.

1. The script takes the one gas statement whose printed service period contains the rate
   date (`matched_by` "service_period_contains_rate_date"). Here that is the 2026-06-30
   statement, service period 2026-05-29 to 2026-06-26.
2. Inside that statement, for each charge type, `matched_gas_rate_basis()` takes the
   segment whose own service days include the rate date (`_segment_covering()`). Gas
   Service and the Gas Energy Charge carry day counts. A Public Purpose Programs / State
   Regulatory Fee line that splits carries therm counts. It takes the day ranges of a
   day-based charge type only when the segment counts agree and its printed therm
   quantities reproduce the day-count proration of those ranges (above); otherwise the
   matched basis is `unavailable`. On the selected statement the fee line does not split. `gas_rate_source_rows` records each
   chosen segment with its service dates. Here the Gas Service segment starts on
   2026-05-29 and the Gas Energy Charge segment starts on 2026-06-01; both end on
   2026-06-26.
3. There is no fallback. A statement that ended before the rate date is never selected,
   however close: its rates belong to another service period. The matched basis is then
   `unavailable`, and the `reason` names the latest earlier statement and says that its
   rates are not used.

The matched block carries one of three `status` values, in both artifacts
(`price_basis.matched_june2026_basis.status`, and the top-level
`matched_june2026_basis.status` of the endgame artifact).

- `available`: one statement qualifies and prints all four rates. This household has this
  status.
- `unavailable`, with a `reason`: no statement's service period contains the rate date,
  more than one does, the selected statement lacks a charge type, its segment day counts
  do not locate the date, or the covering segment prints no value for a rate. The script
  does not price a missing rate as zero and does not borrow it from another segment or
  another statement. The published-basis
  result does not depend on the matched block, so the generator still completes.
- `not_applicable`: the household has no gas service. The no-gas artifact is
  `{"applicable": false, "reason": ..., "price_basis": {"matched_june2026_basis":
  {"status": "not_applicable", ...}}}`.

The endgame script stops when the status in `heat_pump_conversion.json` differs from the
status that `bill_gas_detail.csv` gives now. Run `heat_pump_conversion.py` first.

| Figure | Published basis | Matched June 2026 basis |
|---|---|---|
| Furnace avoided gas | $406.87/yr | $379.86/yr |
| Furnace realized gas rate | $2.8845/therm | $2.6932/therm |
| Furnace net saving, COP 2.8 | +$7.00/yr | −$20.01/yr |
| Furnace net saving, COP 3.5 | +$87.02/yr | +$60.01/yr |
| Furnace net saving, COP 4.2 | +$140.35/yr | +$113.34/yr |
| Furnace payback, COP 3.5, standalone | 167.0 yr | 242.1 yr |
| Furnace payback, COP 3.5, marginal over AC replacement | 47.1 yr | 68.3 yr |
| Furnace payback, COP 4.2, standalone | 103.5 yr | 128.2 yr |
| Furnace payback, COP 4.2, marginal over AC replacement | 29.2 yr | 36.2 yr |
| Water-heater avoided gas (100% share) | $360.38/yr | $347.61/yr |
| Water-heater net saving (headline UEF, 100% share) | $136.35/yr | $123.58/yr |
| Water-heater payback, central install | 30.8 yr | 34.0 yr |
| Gas charges, as-billed state | $922.08/yr | $866.83/yr |
| Joint gas saving, both removed | $747.86/yr | $707.44/yr |
| Naive sum of the two net savings | $223.37/yr | $183.59/yr |
| Gas interaction (Gas Service tier ladder) | $19.39/yr | $20.04/yr |
| Combined net saving | $203.91/yr | $163.49/yr |
| Complete-transition payback | 91.8 yr | 114.6 yr |
| Furnace saving as the final step, after the water heater | $67.56/yr | $39.91/yr |
| Furnace payback as the final step | 215.1 yr | 364.0 yr |
| Water-heater saving as the final step, after the furnace | $116.89/yr | $103.48/yr |
| Water-heater payback as the final step | 35.9 yr | 40.6 yr |

All uniform-schedule furnace rows are uniform heating; the schedule cases are below. The
final-step rows are the two illustrative sequences, not an order.

The matched basis lowers every furnace net saving by $27.01/yr. At COP 2.8 on the uniform
schedule the sign changes (`net_savings_sign_changes_vs_published_basis` true) and there
is no payback. The standalone payback ranking does not change
(`standalone_payback_ranking_changes_vs_published_basis` false). The keys are
`gas_savings_annual_usd_matched_june2026_basis`, `payback_matched_june2026_basis.<cop>`,
`payback_by_schedule_case_matched_june2026_basis` and
`shortest_payback_over_all_published_cases_matched_june2026_basis`
in the heat-pump artifact, and `matched_june2026_basis` in the endgame artifact. The
endgame's matched block covers the headline scenario only (`scope`); the share sensitivity,
share robustness and reconciliation sections stay on the published basis.

Limitation (`price_basis.matched_june2026_basis.limitation`): the matched basis is not a
forecast of winter gas prices. The Gas Energy Charge reprices within most billing cycles
in this corpus, and this basis applies one observed June 2026 value to therms burned
mostly in winter. Which basis better predicts a future year is not determined; a dated
winter gas tariff on the same vintage as the electric rates would settle it.

**Furnace payback on every schedule case (`payback_by_schedule_case`,
`schedule_case_paybacks()`).** The heat-pump artifact publishes, per COP, the payback on
each of the three schedule cases it rebills (`uniform`: each heating day's kWh spread
evenly across that day; `off_peak`: in that day's super-off-peak intervals; `on_peak`: in
that day's on-peak intervals), on both install-cost bases and both price bases. Each entry
carries `status` (`payback` or `no_payback`) and `within_useful_life` against the study's
15-year horizon (`npv_horizon_years`). The household's actual heating schedule is not
determined, so no case is the expected one.

Published price basis, simple payback in years (standalone $14,529 / over AC replacement
$4,098), with the annual net saving:

| COP | Uniform | Super-off-peak | On-peak |
|---|---|---|---|
| 2.8 | $7.00: 2,075.6 / 585.4 | $268.64: 54.1 / 15.3 | −$295.03: no payback |
| 3.5 | $87.02: 167.0 / 47.1 | $296.33: 49.0 / 13.8 | −$154.61: no payback |
| 4.2 | $140.35: 103.5 / 29.2 | $314.78: 46.2 / 13.0 | −$61.01: no payback |

`shortest_payback_over_all_published_cases` reads all nine cases per cost basis. On the
over-AC-replacement cost the shortest is 13.0 yr (COP 4.2, super-off-peak), and two cases
fall within 15 years (13.0 and 13.8 yr; `cases_within_useful_life`). The shortest
uniform-schedule case is 29.2 yr (`shortest_uniform_schedule`), outside 15 years. On the
standalone cost the shortest is 46.2 yr and no case falls within 15 years. Three cases, all
on-peak, have no payback (`cases_with_no_payback`). On the matched basis the over-AC
shortest is 14.2 yr (COP 4.2, super-off-peak), the one case within 15 years; COP 3.5 and
2.8 on that schedule are 15.2 and 17.0 yr; four cases have no payback (the three on-peak
cases and COP 2.8 uniform); the standalone shortest is 50.5 yr. A simple payback within 15
years and a negative discounted NPV can hold together; the artifact carries both.

**The standalone payback ranking is checked against the share uncertainty that
`water_heater_share_sensitivity()` (above) establishes.**
`sequencing_share_robustness()` probes each of the three named share scenarios and
compares the water heater's central-install standalone payback with the furnace's payback
across shares (`_crossover_water_heater_share()`, reusing `HPC.payback_and_npv()` and
`_wh_net_savings_at_share()`, a single-scenario version of the water-heater rebill at the
headline UEF and the uniform placement). The result is the `share_robustness` field of
`sequencing_and_paybacks`.

**The crossover has five explicit outcomes (`crossover_outcome`).** A reader takes
`crossover_outcome` first and `crossover_water_heater_share` second. The outcome is one of
`crossing_at_share`, `no_crossing_water_heater_shorter_at_every_share`,
`no_crossing_furnace_shorter_at_every_share`, `endpoint_tie`, and `no_finite_payback` (with
`crossover_no_finite_payback_for` naming the appliance). A null share never stands for one
of them, and a finite payback compared with a missing one does not raise. The search runs
over shares from 0.0001 to 1 (`crossover_searched_shares`). Each block also carries
`crossover_kind` "standalone_payback_crossover" and
`crossover_establishes_installation_order` false: a crossover is the share at which two
standalone simple paybacks are equal. It does not say which appliance to install first.

- Against the furnace's **167.0-year standalone** payback ($14,529 installed), the outcome
  is `crossing_at_share` at **16.6% water-heater share** (`crossover_water_heater_share`
  0.1663), below the lowest illustrated scenario (19.5%). The standalone payback ranking is
  the same at all three named scenarios
  (`standalone_payback_ranking_same_across_named_scenarios` true): water heater 30.8, 42.4
  and 143.1 yr.
- Against the furnace's **47.1-year marginal-over-AC-replacement** payback ($4,098
  installed), reported as `marginal_basis`, the outcome is `crossing_at_share` at **64.0%
  water-heater share** (0.6404), between the 19.5% and 71.7% scenarios. The ranking differs
  across the named scenarios on this basis.

**Per scenario: annual facts, and no order.** Each named scenario carries
`standalone_payback_ranking`, `lower_install_cost_step`, `larger_annual_net_saving_step`,
`annual_dominance`, `step_with_lower_cost_and_larger_annual_saving`, and
`installation_order` "not_determined" with its missing inputs. The furnace saves
$87.02/yr in every row.

| Water-heater share | Furnace at $14,529 (standalone): annual dominance | Furnace at $4,098 (over AC replacement): annual dominance |
|---|---|---|
| 100% ($136.35/yr) | holds, water heater | does not hold |
| 71.7% ($99.13/yr) | holds, water heater | does not hold |
| 19.5% ($29.35/yr) | does not hold | holds, furnace |

At 19.5% on the standalone basis the water heater ranks first by payback (143.1 yr against
167.0 yr) and costs less, but it saves $29.35/yr against the furnace's $87.02/yr. At 100%
and 71.7% on the over-AC basis the water heater saves more but costs more ($4,200 against
$4,098). In all six cells the installation order is not determined: an annual dominance
is a fact about repeated whole-year figures, and the order depends on the installation
dates, the discount rate and the objective. The true share is not verified and can sit
below 19.5% (above). `combined_install` stays on the standalone basis throughout
(CLAUDE.md §2); the published-basis combined saving is $203.91/yr and the matched-basis
one is $163.49/yr.

**Gas usage by period kind (`gas_usage_by_period_kind`).** A statement period and a
calendar month are different period kinds, and the artifact publishes them under separate
keys. `statement_period_therms` (source `data/bill_periods_gas.csv`, the fixed annual
statements) gives 341.0 therms and $922.34 billed; the highest statement is 72 therms
($203.25, statement date 2026-01-29), the second highest 61 therms ($170.88), the lowest
9 therms ($22.94). `calendar_month_meter_therms` (source `data/gas_monthly_therms.csv`,
daily meter readings by calendar month) gives 342.6 therms over 11 complete months and two
partial ones (2025-07, 2026-07); the highest complete month is 2025-12 at 67.0 therms, the
second highest 2026-01 at 65.9, the lowest 2026-06 at 12.2. Statement dollars belong with
statement therms (`note`).

**AC8 — reconciliation.** The furnace figures are cited directly from
`heat_pump_conversion.json` without recomputation, so they agree exactly by construction.
The water heater figure (100%-share basis) is compared against
`extended_results.json -> gas_decomposition`'s own older `hpwh_saving_yr` ($205/yr, a flat
"midday solar timer" rate estimate): this script's own real-interval-billed net savings
($136.35/yr at the headline UEF/uniform basis) is $68.65/yr lower (`gap_usd` −68.65).

The two estimates do not price the same conversion (`gap_note`,
`old_estimate_assumptions`, `new_estimate_assumptions`):

- The flat estimate converts 80% of the regression's non-heating floor
  (`floor_share_converted` 0.8), treats every therm of gas input as delivered heat (gas
  water-heater efficiency 1.0), and uses a heat-pump COP of 3.5. It prices gas at one flat
  rate per therm and the replacement electricity at one flat midday value per kWh.
- The interval estimate converts the whole floor the statements hold (134.20 therms,
  `floor_share_converted` 1.0) at a gas water-heater efficiency of 0.6 and a heat-pump UEF
  of 3.88. It prices gas at each statement's printed tiered rates and re-bills the added
  load on 15-minute intervals under a uniform schedule.

No matched calculation moves from one estimate to the other one input at a time, so the
$68.65 difference is not decomposed into floor share, efficiency, schedule and price
(`difference_decomposed` false). Within the interval estimate alone,
`water_heater_conversion.electric_cost_by_scenario.central_3.88` is the schedule-only
comparison: its `uniform`, `super_off_peak` and `on_peak` cases share one UEF (3.88). The
table's other UEF keys (`low_3.5`, `high_4.0`) change the efficiency as well.

Two further quantities are published separately and are not the same thing.

- `printed_charges_less_modeled_joint_saving`: `residual_usd` **$174.48/yr** is the
  statements' printed charges less the modeled joint gas saving ($922.34 − $747.86,
  `printed_less_modeled_residual()`). Its two components are the gas that the both-removed
  state still bills ($174.22) and the difference between the printed charges and the
  modeled as-billed state ($0.26). It is a residual between printed and modeled
  quantities. It is not the value of heating therms that the allocation does not place.
- `regression_heating_therms_not_allocated`: the HDD regression's annual heating estimate
  is 205 therms and the allocation places 141.05 on statements, so 63.95 therms/yr are not
  allocated. The quantity has two parts.
  `of_which_placed_on_no_statement_therms_yr` is 59.80: the regression's estimate less the
  day-level capacity-capped heating. The cap holds each day's heating to that day's metered
  therms less the daily floor, and the therms it rejects reach no statement.
  `of_which_clipped_to_billed_therms_yr` is 4.15: capped heating that exceeds the billed
  therms its statement has left after the floor. It is clipped on the statements dated
  2025-10-29, 2026-04-30, 2026-06-01 and 2026-06-30 (`clipped_statements`), whose billed
  therms are all allocated already, so this allocation establishes no further avoided
  charge for it. Neither part is credited to a conversion step, and `usd` is
  "not_determined" for both.

**Reproduction.** `all_electric_endgame.json` is written directly to `data/` (repo-root
discovery via `heat_pump_conversion.ROOT`, atomic tmp-then-replace, the same convention
every other generator in this section uses); `test_all_electric_endgame.py`
covers every pure function against synthetic fixtures, including several "tests must fail
on the defect they name" positive controls: a synthetic corpus with a $15 fixed charge the
regression must recover; the top-of-ladder fix's own hand-worked counterexample,
reproduced exactly and checked against both the correct answer and the old buggy one; a
large tier-boundary overflow that must fail closed; the gas-side tier-interaction
correction; and the electric-side interaction correction (`joint_electric_cost_scenario()`
/ `electric_interaction_overstatement()`), backed by a hand-derivable synthetic-frame
example where two loads that would each independently claim a household's entire real
solar export (48.0 kWh across a 10-day window) are shown to jointly claim only that same
48.0 kWh once while their dollar increases remain additive. A second fixture starts
at -0.75 kWh interval net and adds 0.5 kWh per load: its independently derived gap is
`sum(0.25 * (energy - credit + NBC)) = $11.8272` across 960 intervals. This case fails
if joint cost is replaced by the independent sum. The printed-less-modeled residual has a hand calculation
(`case_printed_less_modeled_residual_hand_calc`) and a real-archive case that also covers
the allocation and the two period kinds
(`case_real_archive_residual_allocation_and_period_kinds`); a naming/mask
check on `build_wh_load_series`'s sop-targeting scenario (`super_off_peak`, confirmed to
place load only in `p == "sop"` intervals); `water_heater_share_sensitivity()` reporting
exactly three scenarios plus a non-priced `benchmark_incompatibility_check`;
`sequencing_share_robustness()`'s own bisection and order-detection logic checked with
monkeypatched, deterministic net-savings functions so its logic is tested independent of
the real archive; and `tier_interaction_overstatement()`'s segment-level rewrite checked
against a hand-worked two-segment fixture and against an end-to-end reconstruction of the
retired period-level formula on the real archive, both showing the two bases diverge. The
one-series rule has its own cases: a tier ladder where a joint saving priced from two
series differs from the saving on one series
(`case_reviewers_ladder_joint_saving_is_priced_on_one_series`,
`case_states_on_two_series_cannot_be_combined`); the final step as the difference of two
priced states on the real archive; each price basis carrying its own final-step device and
figures; the five crossover outcomes, including a missing payback that does not raise
(`case_crossover_outcome_*`); a payback ranking that does not become an order
(`case_share_robustness_separates_the_payback_ranking_from_the_order`); and a dated summer
interval that reverses an annually dominant step
(`case_summer_interval_reverses_an_annually_dominant_step`).
`test_heat_pump_conversion.py` covers the segment totals as the statement proration and
not the daily meter sum, the tier position that follows the billed segment total, the
counterfactual read prorated like the original read (the two-day $15 example), a flat-rate
saving that does not depend on segment boundaries, an allocation that never places more
therms than the statement billed, clipped heating as the same therms for gas and
electricity, a split fee that equal segment counts do not date, the nine schedule cases by
hand, the typed rate date, selection with docstrings stripped, selection by the covering
segment, and the absence of a fallback to an earlier cycle. Each case that guards a fix was verified by reverting that fix, confirming the case fails, then re-applying it. Real-archive cases (end-to-end `build()`, byte-identical regeneration) are
gated behind `SkipCase`.

### 3.30 `analysis/dry_run.py` — what would this generator change? (tooling; owns no artifact)

`./.venv/bin/python analysis/dry_run.py <generator.py> [--check] [-- args...]`. It is
tooling: it reports what a generator would write into `data/` without letting it write
anything, so the §9 regeneration gate's question can be answered without regenerating.
Registered in `test_scripts_runnable.py`'s `MANIFEST` as `library`; it owns no artifact,
and that role asserts it imports with no side effects.

**How a sandbox can contain a generator.** Generators locate the repo two ways, and a
sandbox has to satisfy both: `ROOT = Path(__file__).resolve().parent.parent`, which
follows the script and ignores the CWD, and `_repo_root()` (`carbon_fullyear.py` and ~33
siblings), the nearest ancestor holding both `analysis/` and `data/`, probed from
`Path.cwd()` first. Both are satisfied only if the sandbox holds copies of `analysis/` and
`data/` and the generator is executed from the sandbox's own copy of the script with the
sandbox as CWD: `parent.parent` then resolves to the sandbox, and `_repo_root()` resolves
to it on its first probe. Neither idiom has any way to name the real repo, and
`_repo_root()`'s own `SystemExit` on finding no ancestor with both directories is the
backstop, so a malformed sandbox exits non-zero instead of quietly finding the real
`data/`. `test_dry_run.py` exercises both idioms.

**What this containment is, and is not (issue #151).** The argument above is PATH
DERIVATION, not an OS-enforced boundary. The generator runs as an ordinary subprocess
with the caller's own filesystem permissions, so it only holds for the two idioms this
codebase actually uses; a generator that writes to an absolute path, or one built from an
environment variable, is bound by neither and could write anywhere the user can write. The
before/after hash of `data/` and stat-manifest of `private/` (below) exist to DETECT that,
not to prevent it -- no container, `sandbox-exec`, or namespace stands between the
generator and the rest of the filesystem. Owner decision (2026-09-04): document this limit
rather than build the OS-enforced boundary that would close it. `dry_run.py` runs this
repository's own generators as a development aid; it is not a sandbox for untrusted code
and must never be described as one.

**The sandbox.** A `mkdtemp` tree under the system temp dir, refused outright if it is
entangled with the checkout. Tracked files are copied out (`git ls-files`), the generator
itself is copied even when untracked (the report notes it), and the `private/` archive is
copied, never symlinked, MINUS any top-level `private/verify*` directory (issue #158 AC2):
a symlink would be a writable path from the sandbox into the authoritative raw archive,
where a stray write could truncate a bill PDF and a before/after manifest could only report
the damage afterwards, and `private/verify*` is skipped because no generator reads a
NESTED copy of it inside the sandbox -- the documented workflow runs a generator with its
CWD set to `private/verify/` and reads `usage.csv`/`samA.csv`/`samB.csv` as plain relative
paths, which is exactly what the separate CWD-fixture staging (below) reproduces, straight
from the real `private/verify/`, never through this nested copy. Measured on this
project's primary checkout (2026-09-12, will differ on any other clone): skipping it cuts
the copy from ~222 MB / ~6,135 files to about half that, since `private/verify-*` scratch
trees from past ad hoc runs accumulate at the top level of `private/` and nothing removes
them. `copytree(symlinks=False)` dereferences, so a checkout that stages bill PDFs as
symlinks carries no route back out. `PYTHONPATH` is cleared so the real `analysis/` can
never be imported, the run is bounded by `--timeout` (1800 s default), and disposal
refuses any path that is not the prefixed temp sandbox this process created.

**Stranded sandboxes, and why the sweep needs a lock.** `TemporaryDirectory` and the
`finally` that disposes of this one both unwind only on an ordinary exit; a `SIGKILL`
between `mkdtemp` and teardown leaves a full copy of `private/` on disk, findable but
unwatched by every other control in the repo: the pre-commit hook reads staged content, CI
reads committed history, `privacy_tiers.py` reads tracked files, and none of them looks at
`$TMPDIR` (issue #187). Each run therefore sweeps the temp dir for prefixed leftovers
before seeding its own. Abandonment cannot be inferred from the name alone, so every
sandbox holds an exclusively `flock`ed `.sandbox.lock` for its whole lifetime and the
sweep tries a non-blocking lock on each candidate first: the kernel drops a process's
locks however it dies, so a marker that locks cleanly proves nobody is using that sandbox
and one that refuses proves a sibling run still is. A candidate carrying no marker is a
third case and not a sweepable one: a run sits prefixed-but-unmarked between `mkdtemp` and
its own lock, and a `dry_run.py` predating this mechanism never marked itself at all, so
an absent marker is indistinguishable from a live run and the sweep must not create one to
test with. Those candidates are reported to stderr and left exactly as found: AC2 asks
that leftovers be removed *or reported*, and reporting is the only defensible answer when
liveness is unknowable. A marker that exists but cannot be read (permissions, an I/O
error) gets the same answer for the same reason, so the lock helper distinguishes
contention (`EWOULDBLOCK`/`EAGAIN`, a live sibling, the one healthy case and the only
silent one) from every other failure, which is reported with its cause. Silence would
otherwise be indistinguishable from "nothing to do" in exactly the case where a copy of
`private/` persists on every future run. So there are four outcomes: a provably abandoned
sandbox is removed, a live sibling is passed over silently, an unmarked candidate is
reported, and an unreadable marker is reported with its cause. The marker is also
published atomically: an owner creates it under a temporary name, locks it there, and
links it onto `.sandbox.lock`; `os.link` refuses to overwrite, so losing that race is an
`EEXIST` and no sibling is clobbered, and a `flock` is attached to the open file
description, whichever name it has. Creating the file and locking it as two visible steps
would leave the canonical name on disk unlocked for an instant, which is precisely the
state the sweep reads as "provably abandoned". The lock is held through the `rmtree`, and
`run_generator` passes the marker fd to each child (`pass_fds`), since a `flock` belongs
to the open file description: an orphaned generator outliving a killed parent keeps the
sandbox looking in use, which is the crash shape the sweep exists to survive. A stale
sandbox that cannot be removed is reported to stderr and left alone; it belongs to a prior
run, so it must not fail the current one. The three comparison copies
(`-baseline`/`-head`/`-index`) can hold no marker of their own, since nothing keeps them
open, so their liveness is unknowable and they are never standalone sweep candidates; the
sweep reaches one only through an owning sandbox it has just claimed and removed, and
`--keep-sandbox` renames them out of the prefix alongside the sandbox itself, so a kept
tree keeps the baseline it was compared against instead of orphaning it. The same
prefix/marker/sweep pattern guards the three test suites that stage the real archive:
`test_scripts_runnable.py`
(`sdge-scripts-runnable-`), `test_parse_bills.py` (`sdge-parse-bills-`) and
`test_stage_private_data.py` (`sdge-stage-private-`).

**Why a "no changes" verdict can be believed.** Three things must hold before any diff is
reported: the generator exited 0, the sandbox was populated (`analysis/` and `data/` both
present and non-empty), and the run left a TRACE -- it either wrote something (every seeded
file is backdated a day, so any write at all lands newer) or DELETED something, visible
only in the diff since a deleted file cannot be caught by mtime. A run with neither a write
nor a removal is a failure; a deletion-only run is reported as that removal, since deleting
an artifact is a real change, not rejected as a no-op. That mtime-not-content rule is the
same one `test_scripts_runnable.py` uses, for the same reason: several generators
legitimately reproduce the committed bytes, so content equality cannot separate "reproduced
it" from "never opened it". The real `data/` is hashed before and after the run and
`private/` stat-manifested before and after; either one changing is reported as a failure,
not as a diff.

**The diff.** The sandbox's `data/` against the baseline: `data/` as it stands on disk
(`--baseline worktree`, the default), as of HEAD (`--baseline head`, materialised with
`git archive HEAD`), or as currently staged (`--baseline index`, materialised by running
`git write-tree` and archiving the tree it returns). `write-tree` changes no ref, no index
entry and no working-tree file, but it is not read-only end to end: it adds one loose,
content-addressed object to `.git/objects` (skipped if that exact tree already exists),
unreferenced the moment the command returns and eventually garbage-collected -- ordinary
git-gc litter, not a change to the repo's tracked state, but a real write this module's
"writes nothing into the repo" claim is about the tracked tree and `data/`, not
`.git/objects`, and does not cover. An index with unmerged entries makes `write-tree` fail,
which `dry_run.py` reports as a FAILURE rather than "no changes," same as any other git
call in this module. JSON is described by top-level keys added, removed and changed; CSV by
header change and by rows added or removed as a multiset; anything else by byte length.
Added paths `.gitignore` would exclude are put to `git check-ignore` and dropped, so
`parse_bills.py`'s publication lock is not reported as a new artifact. Generators that
write their artifact into the CWD while the repo commits it under `data/` are compared the
way the §9 gate's `cmp` does.

**Exit codes.** 0 ran cleanly (with `--check`, nothing would change); 1 `--check` and at
least one artifact would change; 2 the dry run itself failed, which is never reported as
"no changes". `--check` is therefore the non-mutating counterpart of the §9 gate, which
stays the authority when the regeneration is meant to be committed: the gate leaves the
rebuilt artifact in the tree. The gate's own comparison (`git diff --exit-code data/...`,
no ref) is the working tree against the INDEX, and `--baseline index` (issue #158 AC4) is
the one baseline that matches it exactly -- `--baseline head` compares against HEAD
instead, which diverges from the index the moment an artifact is `git add`ed but not yet
committed, and `--baseline worktree` (the default) diverges from the index whenever the
working tree holds `data/` content the index does not (an unstaged edit, or an edit made
after staging -- staging alone, with no further edit, leaves the working tree and the
index identical). Each generator also gets its own sandbox, seeded from the repo's own
artifacts, so a chain where one generator consumes another's freshly rewritten output is
not reproduced; run the gate for a chain.

**Tests.** `test_dry_run.py` (48 cases), run by CI and counted by `check_coverage.sh`. Among
them: the real `data/` is byte-identical after a dry run; both repo-root idioms land their
writes in the sandbox; a generator that writes nothing, one that crashes, and an empty or
rootless sandbox are each a failure rather than "no changes"; a generator that only deletes
an artifact is reported as a removal, not a no-op; a generator writing under `private/` or
over a CWD fixture cannot reach the real one; a generator reading a NESTED
`private/verify/` path fails closed naming the missing file; a sandbox escape is caught by
the `data/` hash guard; disposal refuses any path that is not its own sandbox; `--check`
exits 0 when a generator reproduces its artifact; `--baseline index` agrees with `git
diff --exit-code` against a repo where HEAD, the index and the working tree each hold
different content for the same artifact; and an index with unmerged entries makes
`--baseline index` fail closed (exit 2) with no sandbox left stranded.

### 3.31 `analysis/marginal_capacity_value.py` — what one more kW of panels is worth (`data/marginal_capacity_value.json`)

**Purpose (issue #190).** §8 prices what the year's exports fetched (a bounded range,
issue #182). That range is not what an added panel would earn: exports are the residual
left after household load, not the shape of added production, so part of an added panel's
output displaces an import in the interval it is made and the rest leaves the meter as an
extra export. Under NEM 2.0 those two settle differently, month by month and TOU period by
TOU period. This script answers the question the only way CLAUDE.md §1b allows: it places
the added production into the real 15-minute intervals, re-bills the whole year through
`rates.bill_nem_monthly()`, and takes the difference. No figure in the artifact is a rate
times a quantity.

**The marginal generation profile, and where it comes from.** No hourly production feed is
committed (`data/enphase_daily_production.csv` is daily), so the hourly series is derived
from two source series with unresolved acquisition independence, using the identity `pv_hour = max(sam_hour - import_hour +
export_hour, 0)`: `sam_hour` is the Enphase SAM 8760 hourly load value
(`samA.csv`/`samB.csv`, read through `threeway_production_validation.load_sam_hourly()`),
import and export are the revenue meter's own 15-minute columns summed to the hour. It is
the same identity `threeway_production_validation.csv`'s `meter_derived` column (§3.7)
uses, and the run refuses to price
anything until the derived daily totals agree with that committed column on every shared
non-DST day (tolerance 0.05 kWh; the artifact reports 363 days at 0.000 kWh) and the annual
total has been reconciled against the production source's daily record (a separate
instrument, so this one is published, not asserted: ratio 1.0032 over the 363 non-DST
days). The two DST transition Sundays cannot be aligned between the flat SAM grid and the
wall-clock meter, so they carry no increment; the artifact publishes their share of the
year's metered production (0.58%), which bounds the understatement.

**The increment.** One added kW DC on a `kw_dc` array scales each hour's derived
production by `(kw_dc + 1) / kw_dc`, so the increment is `pv_hour / kw_dc`. It is spread
evenly over the hour's quarter-hours (the SAM grid is hourly; the intra-hour shape is a
stated assumption) and placed into each interval: it first reduces that interval's import,
and whatever is left once the import reaches zero becomes export. Energy conservation is
asserted. The split is published (`per_added_kw.import_offset_pct` / `exported_pct`: on
this household 15.8% of the added output displaces an import and 84.2% leaves the meter),
because the two are worth very different amounts and which dominates is exactly what an
estimate cannot know.

**The value, and why it is what it is.** Both years go through `rates.bill_nem_monthly()`
(monthly per-period NEM 2.0 netting, NBC on positive physical interval net, BSC per day) at constant current
rates, and `per_added_kw.bill_delta_usd_yr` is the difference: $481.36/yr for 1,637.7
added kWh, 29.39¢ per added kWh, labelled modeled. A settlement decomposition is computed
independently from the tariff's own pieces and must reproduce the engine's delta to the
cent, so the artifact can say why: in a (month, season, period) bucket the increment lowers
the net by its whole amount, offset and export alike; while the bucket stays net-positive
that kWh is worth `rates.energy()` (it cancels an import at the retail rate), the part that
pushes a bucket below zero settles at `rates.credit()`, and NBC is saved only on the kWh
that displaced a gross import. On this household 1,555.5 kWh net inside still-net-positive
buckets, 82.2 kWh run three winter off-peak buckets to surplus, and $4.23 is NBC. That is
also the export-crediting note the figure carries: an added kWh that leaves the meter is
credited the way the bills credit it, not at an unconditional `credit()` call.

**Assumptions, every one in the artifact.** DC/AC ratio: the added kW carries the array's
own ratio (`solar.kw_dc` / `solar.kw_ac` from the intake). Clipping: two cases are priced
and the intake decides which one `per_added_kw` publishes. With one inverter per module
(`solar.inverter_count == solar.module_count`, both above one) the AC ceiling scales with
the array, because an added module brings its own inverter; with any other architecture
the ceiling stays at today's `solar.kw_ac` and the scaled hourly energy is clipped there.
The artifact carries the rule, its two inputs, the case it chose (`clipping.primary_case`,
repeated as `per_added_kw.clipping_case`) and both cases' figures, the way
`battery_dispatch_policies.json` carries `free_fix_scenario`, so a reader can see the
branch rather than infer it. On this household (30 microinverters on 30 modules) the
scaled case is primary; the fixed-ceiling case clips 1.3 kWh in 12 hours and lands $0.14/yr
lower. Both cases clip hourly energy, so each is a lower bound on its own clipping loss.
Degradation: the added kW produces at the measured array's own specific yield in the
measured year, with no first-year uplift and no degradation adjustment, because nothing
committed measures either. Rates: constant current rates, the same vintage as every other
modeled figure; the bills the engine is validated against were partly on older tariffs.
NEM 2.0: the value is that of a kW billed under NEM 2.0 netting. Whether this household
can add it under its existing tariff treatment is not determined (`verdict_check`, below).

**The payback is not a figure this repo publishes.** Retrofit dollars per watt is a fact
about a local installer market on a date, which nothing here collects. The artifact carries
a $/W ladder (`payback_sensitivity`, $2.00 to $4.00/W, 4.2 to 8.3 years on this value)
labelled as an assumption at every rung, and `EXPANSION_PAYBACK_YEARS` stays a
`report_tokens.KNOWN_GAPS` entry whose reason now names the artifact as the yield half and
the uncollected $/W as what still blocks it.

**What `verdict_check` does and does not establish.** The tariff rule (`tariff_rule`) is
NEM-ST Special Condition 9(b), sheet 27, effective February 14, 2024: growth by the greater
of 10% of the ORIGINAL interconnected nameplate capacity or 1 kW, subject to annual onsite
load (`research/sb868-portable-solar-storage.md` §4). The only capacity input in this repo
is today's DC nameplate, which establishes neither the original capacity nor earlier
additions. Three fields are therefore "not_determined": `remaining_expansion_headroom`,
`added_kw_within_remaining_allowance`, and `loss_of_existing_tariff_treatment_if_exceeded`.
`inputs_that_would_settle_it` lists four: the original interconnected capacity and the
utility's capacity method, every addition since interconnection, annual onsite load as the
utility applies it, and the proposed connection route.

`conditional_allowance` is arithmetic under three stated assumptions (today's DC nameplate
equals the original capacity, no addition since, the onsite-load limit does not bind): 1.005
kW. Its `status` is "conditional arithmetic, not a finding about this household".
`nem2_status_value_usd_yr` repeats the modeled, pre-settlement range from
`data/nem3_grandfathering.json`, $2,106.33 to $2,458.39/yr.
`grandfathering_over_added_kw_value` (4.4 to 5.1) divides that range by the modeled value
of the priced kW. It is a ratio of two modeled figures. It is not an amount that this
addition puts at risk, and it supports no purchase verdict on its own.

**Fail-closed behaviour.** The run stops, writing nothing, on a missing `household.yaml`
(through `household.py`), a missing or non-positive nameplate, a fractional or zero
inverter or module count, a missing SAM hour inside the window, a derived hour above the
AC nameplate, a daily tie-out miss against `threeway_production_validation.csv`, a day
absent from the production CT's record, a decomposition that does not reproduce the
engine's delta, and a bill that rises with added production (the engine is monotone in the
netted kWh, so a negative delta is a broken input, not a finding). The artifact is written
atomically. Two runs are byte-identical (sha256), which
`test_marginal_capacity_value.py` proves against the real archive.

**Tokens.** `MARGINAL_KW_VALUE_YR`, `MARGINAL_KW_IMPORT_OFFSET_PCT` and
`MARGINAL_KW_ADDED_KWH` read `per_added_kw`; the first two refuse an artifact whose
`added_kw_dc` is not 1.0 rather than rescale it, because a bill delta under monthly netting
is not linear in the increment. `MARGINAL_KW_GRANDFATHERING_MULTIPLE` recomputes the
`verdict_check` ratio from `data/nem3_grandfathering.json` and the bill delta and refuses
the artifact if its own copy has drifted. §8 publishes the four in one place, in the
sentence that follows the export-valuation range, with a `modeled` pill and the
not-determined headroom clause; `test_report_consistency.py`'s §8 pins hold that sentence to the artifact and
refuse any other sentence that attaches a price to added capacity.

**Tests.** `analysis/test_marginal_capacity_value.py` (14 cases): synthetic frames prove the
value is the bill delta and that no cell of the price map times the added kWh reproduces it
where a bucket changes sign; the decomposition is reconciled against the engine on frames
where a bucket stays positive, starts negative, and flips; placement is import-first with
energy conserved; each hour's increment lands on its own quarter-hours and DST days carry
none; the fixed ceiling clips only hours whose scaled energy exceeds it; the clipping case
follows the intake's counts and refuses malformed ones; a rising bill is refused; the
payback ladder is labelled an assumption and refuses to divide by nothing; `verdict_check`
does not determine headroom from today's nameplate, and the committed artifact states no
headroom; the committed artifact is internally consistent; the generator fails closed without `private/`; and, with
the archive, two runs reproduce the committed bytes. Not verified end to end in CI (§6.7's
second tier): it needs both SAM exports and the raw Green Button file, and its tie-out
against the committed real-year `meter_derived` column would reject any synthetic year.


### 3.32 `analysis/portable_solar_storage.py` — exploratory portable PV and storage (`data/portable_solar_storage.json`)

This study models prospective hardware. The household owns no battery. Every Powerwall
case is hypothetical. The study uses the measured 2025-07-24 through 2026-07-23 meter
window and frozen June 2026 rates. Original NEM hardware savings are differences between
modeled annual balances before settlement, taken from the post-free-fix baseline at those
same rates. They exclude the separate free-behavior saving. The post-fix rows read the
import and export channels of `battery_dispatch_policies.free_fix_channels()`: shifted
load first reduces the export recorded in its destination interval (§3.8), so no interval
carries the shifted load as import beside the surplus that the load consumes. The
generator stops when the routed export exceeds the recorded export or when the routing
changes an interval net.
The schema-version-3 artifact includes joint home/balcony cases. Its NBT sensitivity below uses signed cost ledgers and matched behavior baselines.
Equipment, circuit, export-settlement, and legal evidence appears in
[`research/sb868-portable-solar-storage.md`](research/sb868-portable-solar-storage.md).
These exploratory results do not establish lawful grid-parallel operation or a purchase recommendation.

**Inputs and physical method.** `load_inputs()` needs staged `usage.csv`, `samA.csv`,
and `samB.csv` in its working directory, plus `private/household.yaml`. It uses
`behavior_rebuild.load()` and `battery_dispatch_policies.free_fix_shift()` without a
separate TOU calendar. Added PV uses §3.31's production derivation, DC nameplate,
three-way tie-out, and reconciliation with the production CT's record (the separate
acquisition of that record is not established). Both DST transition days
carry zero added PV. Every meter row represents 0.25 elapsed hours.

`dispatch()` preserves gross import and export channels. It accounts separately for
direct PV, source-specific charging, losses, continuous AC standby, curtailment, and DC
state of charge (SOC). Controllers act in order on remaining flows. Batteries do not
intentionally export. The optional shared AC cap includes added PV and every battery's
discharge. This AC-coupled model does not capture DC production above the cap. The
annual SOC vector iterates to a `1e-8` kWh tolerance; nonconvergence raises an error.

Every original NEM bill uses `rates.bill_nem_monthly()`, including NBC on positive physical interval net, PCIA,
delivery, CEA generation, and fixed charges. Credited, zero-credit, and incremental
zero-export cases use separate physical and billing accounts. Zero-credit removes
compensation for incremental meter exports, including displaced rooftop exports.
Zero-export curtails only new residual PV. These are disclosed counterfactual accounts;
they do not establish legal settlement or prove perfect device export control.

NEM-ST specifies NBC on consumption net of exports within each metered interval. The
fifteen-minute channel/billing-interval reconciliation remains open. Every original NEM savings
figure and price ceiling retains the model convention; exact reproduction does not establish
tariff accuracy. See the [NBC clarification](#nbc-meter-interval-clarification).

**Joint home/balcony matrix.** Schema 3 adds 42 scenarios: 12 home-plus-PV,
24 home-plus-PV-plus-portable, and six matched no-PV controls. These retain the
post-free-fix baseline, 20% reserve, 85% round-trip efficiency, 10 W standby per
controller, and the simple schedule. Home storage uses 13.5/27 kWh. The primary
balcony system uses 1 kW DC, a 0.8 kW shared AC cap, and 3.84 kWh portable storage;
the higher-cap sensitivity uses 1.5 kW DC and 1.2 kW shared AC.

`shared_ac_battery_indices` explicitly selects the portable controller for that
cap. New PV always uses the balcony cap, including PV sent into home storage.
Home discharge retains its individual limit. Empty membership caps only new PV;
omitted membership preserves the original all-controller cap behavior. Invalid,
duplicate, boolean, negative, and out-of-range indices fail closed. Each controller
keeps its own source accounts, power limits, standby, losses, reserve, and SOC.

Both `home_first` and `small_first` priorities operate on remaining physical flows.
They represent directional sensitivities, not proven hardware coordination. The 120
new marginal comparisons price balcony after home, home after balcony, portable after
home-plus-PV, and panels after matched home-plus-portable. All 138 marginal rows use
complete before/after bills on matched behavior baselines. No independent savings
addition enters a joint result. The primary results, component offsets, before/after
IDs, and cost ladders appear in the [research comparison](research/sb868-portable-solar-storage.md#joint-home-storage-balcony-pv-and-portable-storage-comparison).

Generic home-alone savings are $1,964.18/year at 13.5 kWh and $2,490.47/year at 27 kWh.
These differ from the canonical price-aware/no-standing-reserve purchase case. A
balcony increment cannot be added to its $2,378/year post-behavior battery saving.
The fixed daily charge remains unchanged; gas stays unchanged and excluded.

`financial_sensitivities.incremental_complete_cost_sensitivities` stores 12 selected
0.8 kW packages: panels-only and panels-plus-portable, each home baseline, and both
credit treatments. Combined home cases use home-first priority. Each package states
its matched `baseline_id`, incremental saving, null actual-cost economics, and four
assumed complete incremental costs. Home-battery cost is excluded. Five-/ten-year
ceilings use 5% real discount, 1% annual savings decline, and zero real escalation;
unknown ownership costs reduce the available initial price. Assumed-cost payback and
NPV do not establish an actual quote or equipment life. Negative savings retain their
sign and no positive-payback value. `provenance.joint_extension` dates and hashes this
extension separately from the inherited baseline provenance.

**Hourly chart aggregates.** The outer artifact remains schema 3. Its additive
`chart_data` block uses schema 1. The generator aggregates existing dispatch traces;
it does not dispatch again or infer hourly shapes from annual totals. Twelve sources
cover the post-free-fix starting case and three additions: panels, portable storage,
and both. Each group uses no home storage, 13.5 kWh home storage, or 27 kWh home storage.
Joint cases use home-first priority. The primary panels have 1 kW DC capacity.
Added PV and portable discharge share a 0.8 kW AC cap. The charts remain generic
hardware cases, rather than product-specific controller results.

`chart_data.basis` records the window, interval duration, rate snapshot, behavior,
policy, summer months, and averaging rule. Summer covers June through October.
`basis.seasons.S` and `.W` each retain 24 interval counts and elapsed-hour denominators.
Each `profiles` entry names its source path and supplies both seasons. The arrays
`imports_avg_kw`, `physical_exports_avg_kw`, and `credited_exports_avg_kw` each contain
24 values. Separate `totals_kwh` fields retain the seasonal energy accounts.

For each tariff season and local clock hour, average power equals summed interval
kWh divided by summed elapsed hours. Each meter interval contributes 0.25 hours.
The repeated fall hour contributes both copies; the missing spring hour contributes
no interval. All matched sources use the same denominators. Multiplying each hourly
average by its elapsed-hour denominator recovers seasonal energy. Summer plus winter
recovers annual energy. Added PV remains zero on the two DST transition dates,
as the physical model states. Interval records remain private.

This rule differs from `report_data.py`'s average-day denominator: that owner divides
each hour's energy by the season's day count. Winter profiles therefore need not
overlay exactly. The new charts name the elapsed-hour basis. Physical exports mean
outward meter flow; credited exports mean the portion compensated under the selected
account. The hourly panels show physical exports. The credit assumption changes
the financial comparison rather than those physical lines. Battery discharge alone
does not measure net import reduction or bill saving.

**Matched report projection.** `generate_report.balcony_chart_projection()` copies the
hourly basis and profiles into `D.balcony`. It maps the `0`, `13.5`, and `27`
home-storage choices to their matched starting source and added-purchase sources.
It projects monthly and financial values from existing source rows. It adds no
rates, dispatch, forecast, quote, or product qualification.

The `months` list retains thirteen calendar buckets and marks both Julys as partial.
For each panels-only or combined purchase and each export-credit assumption, monthly
additional saving equals the matched complete before bill minus the complete after
bill. `post_free_fix` resolves to `baseline.post_behavior`. Other starting cases use
the matched home-storage scenario's bill. The projection retains aligned before/after
totals and source IDs. The unrounded monthly differences sum to the annual increment;
partial months do not become annualized months.

Payback points copy `financial_sensitivities.incremental_complete_cost_sensitivities`.
Its assumed complete incremental costs are $1,000, $2,500, $5,000, and $7,500.
Those costs cover only the named addition, including its connection and installation;
they exclude home storage already present in the starting case. Simple payback divides
that cost by the purchase's own first-year modeled saving. Free behavior savings never
enter that denominator. The projection preserves negative savings and null paybacks.
No-extra-credit and hypothetical-credit curves are separate assumptions, rather than
confidence bounds. Actual complete cost and actual payback remain undetermined.
The existing five-/ten-year discounted cost ceilings retain their separate assumptions.

**Decision-support interface.** The outer artifact remains schema 3. Its appended
`decision_support` block uses schema 1. `build_decision_support(study)` consumes the
existing scenarios, monthly bills, canonical references, marginal rows and frozen
manufacturer observations. It adds no dispatch, physical scenario or NBT repricing.
All 117 scenario objects, 138 marginal objects, nine canonical references and NBT
objects retain their values. The inherited joint provenance hash names current source.

`common_options` compares five families: PV, matched-cap portable storage, both,
13.5 kWh home storage and 27 kWh home storage. It retains both added-export treatments.
The common model uses the post-free-fix baseline, frozen June 2026 rates, simple
schedule, 20% reserve, 85% RTE and 10 W standby per controller. Whole-meter access
is hypothetical. The canonical price-aware/no-reserve purchase result stays separate.

`operating_cases` copies annual physical/battery accounts and derives monthly savings
from matched complete bills. It retains thirteen calendar buckets, including both
partial Julys. Seasonal contributions use `rates.SUMMER_MONTHS`; they sum to annual
saving and do not bound weather uncertainty. Peak import uses a maximum, not a sum.
`purchase_increments` stores before/after IDs and source marginal indices where those
pairs exist. Four panel pairs derive matched existing-scenario differences; their
source marginal index stays null. No standalone savings addition enters a result.

`candidate_allowances` maps eight exact dated equipment variants to generic scenario
hypotheses. Bare equipment and available connection-hardware bundles remain separate.
Prices, availability, source URLs and warranty scopes retain the October 23, 2026
observations. Larger inverter/battery warranties cover five years; bundle accessories
have separate terms. Ten-year cashflows assume continued operation and do not establish
life. A conditional whole-meter result does not establish a product simulation.

`ownership_allowance` discounts first-year saving at year end, with no first-year
fade. Later savings decline at the stated annual rate. Each annual cost enters at
year end; service enters only when its year falls inside the horizon. The total
affordable initial cost equals discounted savings minus discounted ownership costs.
Remaining allowance subtracts advertised equipment. Negative savings and allowances
retain their signs. `installed_cost_usd`, `actual_installed_payback_years` and
`actual_installed_npv_usd` remain null. The cost ladders carry assumptions, not quotes,
failure probabilities, service-life guarantees, backup revenue or VPP revenue.

`evening_output_example` is frozen-rate arithmetic, not interval household dispatch.
The 1.2 kW output from 16:00 to 24:00 supplies 9.6 kWh: 6 kWh on-peak and 3.6 kWh
off-peak. Grid input is delivered energy divided by 85% RTE. Nominal capacity is
delivered energy divided by `(1 - reserve) * sqrt(RTE)`, from full charge to 20%
reserve, before standby. Seasonal avoided purchases subtract super-off-peak recharge
cost. Thirty days repeats that arithmetic; annual forecast stays null. Full eligible
imports in every interval, full starting charge and no outage are conditions.
Charging duration/power feasibility, monthly NEM netting and forgone solar export
value prevent treating this illustration as household savings or product eligibility.

`report_blocks.py` renders the selected rows and numerical explanations mechanically.
`report_tokens._balcony_decision_support()` checks schema, unique IDs, distinct common
tracks, source bills/assumptions, finite amounts, monthly/seasonal sums, equipment-only
labels and financial identities. It refuses invented installed economics and malformed
evening arithmetic. This helper is outside the token registry, so adding evidence does
not multiply the large-artifact token poison sweep. Rendered consistency checks read
cells independently and preserve negative residual allowances. Existing fixed-prose,
annual-unit, privacy and numeric guards retain their scope. The common comparison
appears before purchase recommendations; detailed balcony tables retain their source
values as supporting evidence. Five evidence tables show common choices, seasonal operation, equipment
allowances, ownership assumptions and monthly savings. A sixth compact table separates
the evening example's seasonal avoided purchases, recharge cost and daily net.

**Present-2026 NBT signed ledgers.** `present_2026_nbt_sensitivity` reprices the same
physical traces for all 117 scenarios, nine canonical references, and 138 marginal pairs.
Each of four cases retains `unchanged_behavior` and `post_free_fix` baselines.
Rows with unchanged behavior use the first; all other rows use the second.
Hardware deltas subtract each after-hardware ledger from its matched baseline ledger.
Marginals subtract paired hardware ledgers and refuse mismatched behavior baselines.

Free-behavior deltas remain separate. Canonical references retain their own capacity,
discharge power, charge power, and policy identities. Both controller orders remain visible.
The sensitivity does not dispatch again or optimize for NBT.

`load_nbt_context()` uses `nem3_grandfathering.load_rate_table()` and the public
`data/nbt_export_rates_2026.csv`. Cases cross `NBT00`/`NBT26` with
`delivery_generation_cea_bonus`/`delivery_cea_bonus_only`.
Both assumptions include the CEA $0.01/kWh bonus. Both vintages have equal first-year
2026 prices; later schedule values do not enter this study.
The block records the CSV SHA-256 and the NBT/rates engine hashes.

The shared loader checks exact vintage/component/month/day/hour domains, unique keys,
complete coverage, and finite numeric rates before the pivot. It refuses missing keys
without interpolation. Public rate loading and `bill_nbt()` need no household intake;
household-dependent imports occur inside their callers.

`nbt_bill_comparison()` accepts matched gross imports, credited exports, and physical
exports. `_nbt_bill()` checks equal lengths, finite nonnegative flows, and credited
exports no greater than physical exports plus `1e-9` kWh.
It checks datetime values and timestamp agreement with month, canonical season, and
`rates.period_at()` TOU labels. It derives holiday/weekend labels through
`rates.off_peak_day()`. Export pricing uses observed local month/day-type/hour labels
against the saved 2026 table.

Quarter-hour kWh sum without resampling; repeated fall-DST
rows remain, and the missing spring hour stays absent. The wrapper refuses missing or
nonfinite touched rate buckets and leaves the supplied arrays unchanged.

`nem3_grandfathering.bill_nbt()` supplies the authoritative signed ledger total.
Gross imports incur canonical UDC, CEA generation, PCIA, and NBC; distinct service dates
incur BSC. This NBT NBC assumption differs from NEM's positive physical interval net.
Export delivery, generation, and bonus credits enter as negative components.
Annual/monthly totals and all eight components must agree within `1e-7` USD before rounding.

Existing rooftop exports also receive the selected NBT prices.
`credited` prices all physical exports; `zero_credit`/`zero_export` price the remaining
old-export credit channel. This allocation establishes no SB 868 compensation entitlement.

Every baseline, scenario, and reference exposes `settlement_diagnostics` with annual/monthly
charge/credit pools, nonnegative delivery/generation excesses, negative months, imports,
physical/credited exports, and modeled net-export flags. The bonus joins generation solely
for diagnostics; PCIA stays outside both pools pending exact eligibility research.
These diagnostics do not clip credits or implement credit banks, relevant periods,
floors, or net-surplus compensation. `nsc_usd` stays null.

Current SDG&E eligible credits carry forward during NBT service; CEA terms describe annual
remaining-credit forfeiture and separate surplus settlement. The provider rules are distinct.
Calendar months do not establish billing or relevant periods.

The block's `payable_bill_established`, `actual_tariff_accuracy_established`,
`settlement_credit_limits_applied`, and `future_transition_projection` flags remain false.
NBT `economics` stays null because settlement credit limits and relevant-period treatment
are not modeled. No NBT installed-price ceiling, NPV, or payback follows.
`scenario_ranges` gives four-case extrema, not rigorous settlement-savings bounds.

`unavailable_scenarios.post_nem_adoption.annual_savings_usd` remains null and points to this
present sensitivity. Future tariff, equipment price, and supported configuration remain unknown.
Original NEM results and economics retain their separate basis.
See [the study's dated source limits and comparison](research/sb868-portable-solar-storage.md#present-2026-nbt-sensitivity-fixed-flows-signed-costs-before-settlement-limits).

**Interpretation limits.** The schedule uses permitted solar surplus and super-off-peak
grid charging, with off/on-peak discharge. It makes no optimality claim. The base reserve,
round-trip efficiency, and standby values are assumptions, not measured product behavior.
Interval data cannot resolve instantaneous simultaneous flows. Sequential controllers
represent priority, not CT feedback or transient behavior. A delayed production proxy
does not represent measured west-facing irradiance. Backup runtime assumes a constant
load with no outage solar recharge. Installed quotes and household circuit capability
remain unknown. Discounted price ceilings are screening values before unknown costs.

**Reproduction and registration.** From the repository root, after private intake and
meter/SAM staging:

```bash
cd private/verify
test -f usage.csv && test -f samA.csv && test -f samB.csv
../../.venv/bin/python ../../analysis/portable_solar_storage.py
git diff --exit-code -- ../../data/portable_solar_storage.json
```

The generator atomically replaces only `data/portable_solar_storage.json`; it does not
write interval traces. `test_scripts_runnable.py` registers it in `MANIFEST`, declares
exclusive artifact ownership in `OWNS`, and places the real CLI in
`NEEDS_PRIVATE_ARCHIVE`. The real-archive gate checks that it writes its artifact and
reproduces the committed bytes. `check_coverage.sh` runs its suite and real generator
without changing the 90% coverage floor or privacy exclusions.

**Archive-free checks.** `analysis/test_portable_solar_storage.py` imports the module
without private intake. It exercises the complete `build_study(...,
include_references=False)` scenario matrix, marginal comparisons, physical dispatch,
monthly rebilling, and economics on synthetic inputs. `VERIFIED_ELSEWHERE_IN_CI`
names the matrix case and hand-computed reserve/loss/power and monthly NBC/credit cases.
The census runs those cases in a fresh archive-free root. CI runs the full suite;
real household loading, production reconciliation, and artifact byte reproduction
remain local-only. The suite fails on missing sources rather than reporting success
through an unconditional skip.

The hourly cases also check DST denominators, identical counts across matched sources,
finite 24-value arrays, and seasonal/annual energy reconciliation. Source checks keep
physical flows separate from credited exports. Report-projection checks compare
monthly deltas and complete-cost points directly with their existing artifact rows.

---

### 3.32a `analysis/portable_equipment.py`: European equipment and cost proxies

`analysis/portable_equipment.py` owns only `data/portable_equipment.json`.
It compares European equipment with assumed US adaptations and dated US battery prices.
The [supporting study](research/sb868-portable-solar-storage.md#european-equipment-as-a-proxy-for-future-us-designs)
states the product evidence and source limits. Price observations date to October 24, 2026.
Neither the artifact nor the modeled paybacks establish US availability, compatibility,
certification, measured product performance, or a complete installed quote.

The generator uses §3.32's household loader, PV profile, dispatch, and monthly NEM billing.
It needs the same private meter/SAM inputs and production reconciliation evidence.
The baseline is the existing rooftop system after the free EV schedule change, without
home storage. Frozen June 2026 EV-TOU-5/CEA rates price both sides of each comparison.
The observation window remains July 24, 2025 through July 23, 2026.
Hardware savings exclude the free schedule saving. They cannot be added to the separate
home-storage or joint-system results in `portable_solar_storage.json`.

**Physical assumptions.** The capacity cases use 7.68, 11.52, 12.288, 12.8, and
13.0048 kWh. Aggregate output is 0.8 or 1.2 kW, shared by new PV and battery discharge.
Every case uses one aggregate controller, 1.2 kW charging, 20% reserve,
85% round-trip efficiency, and 10 W continuous AC standby. These are comparison
assumptions. Multiple devices and a separate conversion hub may have different losses,
standby, accessible loads, and control behavior.

Discharge is allowed from 16:00 to midnight and serves remaining imports.
Grid charging is allowed only during the tariff's super-off-peak intervals.
The no-panel case charges through the grid channel. Panel cases also accept new-PV
surplus. Existing rooftop exports stay outside this controller's solar-charge allocation.
The calculation restores those exports to the physical and credited accounts before billing.
That accounting choice preserves their baseline credit; it does not establish physical
source separation behind one meter. Grid-channel charging can coincide with rooftop exports.

New exports receive no credit. They remain in the physical export array and therefore
enter the canonical positive interval-net NBC calculation. The model does not impose
zero export. Source allocation, settlement eligibility, and instantaneous flows remain
distinct questions. Every annual saving is a difference between complete modeled bills.
Monthly bills retain their components and physical accounts; they are not actual statements.

Each capacity/output pair has a no-panel control and a 1.6 kW DC case.
The 12.8 kWh Balco reference also has a 1.8 kW DC case at each output limit.
The resulting 22 cases use the existing rooftop production proxy.
AC clipping occurs before storage, so the model excludes direct-DC clipping recovery.
Panel placement, shade, mounting, and product-specific electrical matching remain unmeasured.
Annual state of charge must close without an initial stored-energy subsidy.

**Artifact interface.** `cases[].id` has the form
`equipment_{capacity:g}kwh_{output:g}kw_pv{dc:g}kw`.
Each `summary` contains annual savings, the complete bill, physical/battery accounts,
and conditional economics from the shared model. `baseline` stores the comparison basis.
`window`, `rate_basis`, `load_basis`, `assumptions`, `limits`, and `sources` record its scope.
`new_pv_marginals`, `output_cap_marginals`, and `capacity_marginals` retain matched
`before_id` and `after_id` values. Their annual savings subtract complete scenario results;
they do not allocate a package saving in proportion to equipment cost.

**Cost calculations.** `costs.rows` links each equipment basket to its modeled capacity,
output, and panel case. The US APEX, DELTA Pro Ultra, and DELTA Pro Ultra X prices stay
separate from the European hub/meter allowance. Integrated STREAM, Zendure, and Balco
references use European equipment prices. A future feed-in hub is an assumed alternative
to a Smart Home Panel, Gateway, or AT1 transfer connection. Transfer equipment is not a
mandatory cost in that proxy; a supported design must establish the actual route.

The exchange rate is 1.1193 USD/EUR from the ECB's October 23, 2026 reference.
German EcoFlow and Zendure variants use advertised zero-VAT prices.
BLUETTI European prices include 19% VAT; the calculation divides those prices by 1.19
before conversion. US sales tax remains excluded. This tax treatment normalizes price
references; it does not establish a buyer's tax eligibility or an import cost.

The common panel/freight allowance is $1,593.99 for 1.6 kW DC of US-priced panels.
The separate Balco bundle uses its European package price and 1.8 kW DC panel capacity.
Its European panel cost must not be presented as the common US allowance.
Price sensitivities multiply EU-derived costs by 1, 1.5, or 2 while known US battery
prices and the common US panel allowance stay fixed. The bundle's European panels
follow its multiplier. These multipliers are assumptions, not future regional price forecasts.

Each cost case retains `source_case`, `battery_only_source_case`, and their annual savings.
`panel_increment_annual_savings_usd` subtracts the same battery's no-panel result.
`panel_increment_cost_usd` prices the corresponding panel addition.
`panel_only_simple_payback_years` uses those two increments.
The `price_sensitivities` array divides each component subtotal by the complete case's
annual saving. Neither ratio includes free behavior or an unrelated home battery's saving.

Component subtotals exclude mounting, meter installation, site wiring, tax, and other
unquoted costs. Simple payback also excludes degradation, maintenance, financing,
replacement, and discounting. Five-/ten-year cost ceilings retain the shared model's
5% real discount, 1% annual savings decline, and zero real tariff escalation.
They precede unknown ownership costs. Actual installed payback remains undetermined.

**Reproduction.** From the repository root, after private intake and meter/SAM staging:

```bash
cd private/verify
test -f usage.csv && test -f samA.csv && test -f samB.csv
../../.venv/bin/python ../../analysis/portable_equipment.py
git diff --exit-code -- ../../data/portable_equipment.json
```

The synthetic suite needs no private archive:

```bash
./.venv/bin/python analysis/test_portable_equipment.py
```

Publication also needs artifact reproduction, report consistency, coverage, and privacy
checks. The generator's exclusive output belongs to the script census.
Shared dispatch checks cover conservation, reserve, charge/output limits, and annual SOC.
Equipment checks cover matched savings and panel increments, price arithmetic, and
the distinction between observed equipment prices and assumed US adaptations.

---

### 3.33 `analysis/service_voltage.py` — sampled voltage evidence (`data/service_voltage.json`)

The generator describes monitored readings and conditional associations. It does not
establish calibrated service-point compliance, utility-side causation, or lost production.
The public artifact contains aggregates. Exact acquisition times, raw rows, source
identifiers, and database access remain private.

**Frozen inputs and reproduction.** The default input directory is
`private/1-raw-data/service-telemetry/`. It contains `manifest.json`, `meter.csv`,
`mirror.csv`, `eagle.csv`, `generation.csv`, and `weather.csv`. The generator never connects
to a live database. Run `.venv/bin/python analysis/service_voltage.py`; use `--input-dir DIR`
for a synthetic or separately staged snapshot and `--output FILE` for an explicit output.
The normal output is `data/service_voltage.json`. A successful run writes deterministic,
sorted JSON through a temporary file beside the output, then replaces the output atomically.
An invalid input leaves an existing output intact.

The schema-v1 manifest states the time zone (`America/Los_Angeles`), complete local-date
bounds (`start`, `end_exclusive`), and each source's fixed filename, SHA256, and row count.
`load_snapshot()` checks those declarations against the five CSVs. `read_source()` checks
exact column order, ordered unique timestamps, explicit offsets, cadence alignment, numeric
values, and physical bounds. Empty numeric cells remain missing; they never become zero.
NaN/Inf text and malformed inputs fail closed. `build_study(input_dir)` performs the full
analysis without a database or credentials. The private manifest records source queries,
units, clocks, provenance, and the snapshot's source revision. Public provenance uses hashes.

**Measurement chain and missing evidence.** Local gateway voltage takes precedence over its
PVOutput mirror. The mirror supplies additional available fields, but it remains the same
instrument chain. Separate channel summaries retain available leg and line evidence;
paired calculations need both legs. The mirror's semantic-quality flag masks voltage and
frequency where deployment history makes their meaning uncertain. Solar remains separate
from that mask. The collector rounds and filters values. Neither those operations nor
line-versus-leg arithmetic supplies calibration, measurement accuracy, or the sensing point.

Coverage uses expected source slots and reports missing time separately. Daily denominators
follow local dates, including daylight-saving changes. The latest-60-local-date denominator
uses calendar dates rather than a fixed elapsed-hour subtraction. Estimated represented
duration stops at the source cadence; a sample never fills a long gap. Outside-range duration
is an estimate from sampled evidence, not a measured sustained excursion. Range A comparisons
use inclusive service boundaries of 114–126 V per leg and 228–252 V line. Utilization limits
and momentary-event limits differ. Frequency statistics describe the instrument chain and
reported resolution; they do not establish grid frequency quality.

**Power alignment and statistical method.** Grid demand uses watts, with import positive
and export negative. Solar joins at its exact five-minute slot. Grid power joins within an
explicit 30-second tolerance without a gap fill. The owner states that no battery is
installed. Inferred gross load equals contemporaneous grid demand plus solar power;
negative inferred loads receive an exclusion count. Timestamp alignment does not establish
simultaneous acquisition or instrument freshness. Reported mirror consumption does not
serve as independent gross-load truth. The poller generation tee uses its source timestamp
for comparison with the historical mirror; absent comparisons remain insufficient evidence.
The study does not treat an unresolved generation-source disagreement as production truth.

Voltage regressions condition on solar, inferred gross load, local-hour harmonics, and day
effects. A nighttime import model reduces solar-related confounding. Production regressions
use hourly means with at least eleven common five-minute slots, modeled plane-of-array
irradiance of at least 100 W/m², irradiance squared, temperature and its irradiance
interaction, local-hour harmonics, and a quadratic seasonal trend. The irradiance label
refers to the preceding hour. Leave-one-date-out predictions measure expected-power
reference error. Daily-cluster CR1 confidence intervals permit dependence within each date;
they do not remove dependence across dates or measurement error. Sensitivities remove
inferred load, retain final weather only, and shift weather by one hour in each direction.

The expected-power reference does not establish verified unconstrained production.
Reverse causality, modeled weather, shading, soiling, unknown instrument accuracy, and
missing inverter event evidence limit causal interpretation. No sampled excursion does not
prove continuous compliance or zero curtailment. `causal_loss_kwh` and `causal_cost_usd`
remain null. A future priced counterfactual needs identified physical loss and canonical
rates applied to aligned interval flows. This study supplies no numerical purchase or
complaint recommendation.

**Pipeline and clean-room gates.** `test_scripts_runnable.py` registers this generator as
the sole owner of `data/service_voltage.json` and as a private-archive generator. Its CI
mapping runs qualified tests for a full synthetic `build_study()`, a known conditional
production slope, missing production evidence, and hash-failure output preservation in an
archive-free copy. The mapping checks actual executed test IDs and successful outcomes;
missing methods, skips, and failures fail the check. CI also runs the complete dedicated
suite. `check_coverage.sh` runs that suite and the real generator under the existing 90%
statement-coverage floor.

`stage-private-data.sh` copies the snapshot when its source directory exists. Its absence
permits unrelated studies; `service_voltage.py` itself still fails closed without it. A
present snapshot needs all six fixed ordinary, singly-named files. Source paths refuse
symbolic links and special files. Destination paths use the existing repository,
registration, ignore, ownership, symbolic-link, hard-link, special-file, and stale-file
guards. Copies land in the existing private staging directories before any replacement.
The script copies only the six frozen inputs. It never copies the export helper, `.env`,
or arbitrary files beside them. Manifest content and hash checks belong to the generator,
not the copy operation. The public source and measurement discussion appears in
[research/service-voltage.md](research/service-voltage.md).

---

## 4. Battery simulation methodology

**Arbitrage dispatch (identical unconditional-charge policy in `battery_backup_sims.py`,
`package_sims.py` (removed; the integrated pipeline replaced it), `deep_analyses.py`).**
State: `soc` (kWh), starts at 0. For each 15-minute interval (`step = 0.25` h), in order:

1. **Charge from would-be exports first.** If the period is not on-peak, `Generation > 0`,
   and `soc < cap`: charge `min(Generation, power × 0.25, cap − soc)`. This energy is not
   free: the sim books its **forgone export credit** `charge × max(rate − NBC, 0)` as a
   cost.
2. **Otherwise, overnight super-off-peak top-up to a 60% cap.** If the period is super-off-peak,
   the hour is < 6, and `soc < 0.6 × cap`: charge `min(power × 0.25, 0.6 × cap − soc)` from the
   grid at the full super-off-peak retail rate (booked as **grid-charge cost**). The 60% ceiling
   reserves headroom for the next day's free solar surplus.
3. **Discharge on-peak.** If the period is on-peak, `Consumption > 0`, and `soc > 0`: discharge
   `min(Consumption, power × 0.25, soc × eff)` with `eff = 0.90`; `soc` decreases by
   `discharge / eff` (the 90% round-trip efficiency is applied entirely at discharge); the
   avoided cost `discharge × rate` is booked as **on-peak offset value**.

Net annual savings = offset − forgone credits − grid-charge cost. The battery never exports to
the grid, never discharges off-peak, and rates are EV-TOU-5 + CEA (no relief). Configurations
simulated are listed in §3.3 (arbitrage: six configs from 5 to 27 kWh usable) and §3.4
(packages: PW3 and PW3+Expansion only).

**Backup endurance (Part 2 of `battery_backup_sims.py`) differs in kind.** It is an hourly
outage survival simulation, not a tariff simulation. An outage is started at **18:00 (6 pm) of
every day** in the window. Each run: `soc` starts at **full capacity**; each hour the backed-up
load (capped at inverter power) nets against derived solar production; a deficit drains
`net × 1.05` from the battery (5% inverter loss) and the run ends ("lights out") when the
battery cannot cover the hour; a surplus recharges at 90% efficiency up to capacity. The run is
**capped at 14 days (336 h)**. Reported per config × tier: median and 10th-percentile endurance
hours across all ~365 outage starts.

Two caveats, also printed in the report: the **full state-of-charge at outage start is
optimistic** (a battery doing daily arbitrage will often be partially discharged at 6 pm),
and median values equal to 336 h mean "hit the 14-day simulation cap"; read them as "rides
out typical outages" and no more.

---

## 5. Chart generation (`index.html`)

Chart.js 4.4.3 loads from CDN. Ten canvases read the inlined `const D = {...}` object.
Mapping of every canvas id → `D` arrays → producing computation:

| Canvas id | Type | `D` arrays (length) | Units | Produced by |
|---|---|---|---|---|
| `hourly` | line, 4 series | `hourlyS_imp`, `hourlyS_exp`, `hourlyW_imp`, `hourlyW_exp` (24 each) | average-day grid import/export kW by local hour, split summer/winter | `report_data.json → hourly_S / hourly_W` from `analysis/report_data.py`; each hourly energy total divides by season day count. Exports are meter surplus, rather than gross PV production. Winter includes DST count effects. |
| `battery` | line, 3 series | `bat_now_S`, `bat_pw3_S`, `bat_pw3x_S` (24 each) | summer average-day grid-import kW: unchanged behavior, hypothetical PW3, hypothetical PW3+Expansion | `bat_now_S` is `hourlyS_imp` rounded; the two battery series use **§3.13 price-aware dispatch** and the same day-count denominator, committed as `data/battery_dispatch_policies.json → pw3/pw3x.published_profile_S`. This baseline precedes the free EV change. Annual on-peak imports fall 4,022 → 870 kWh with PW3, → 329 with expansion; those annual totals do not describe summer alone. |
| `monthly` | bar ×2 + line | `mLabels` (13), `mImp`, `mExp` (kWh), `mCost` ($) | calendar months Jul 2025*–Jul 2026* (* = partial); energy and dollars use separate axes | `report_data.json → monthly`, from `analysis/report_data.py`; import/export totals round for the chart. Cost uses canonical monthly netted energy at frozen bill-derived rates. It excludes NBC and the daily BSC, so it is not an actual bill. |
| `periods` | horizontal bar ×2, separate unit axes | inline literals: kWh `[14856, 4498, 4022]`, $ `[1875, 2316, 2998]` | annual import kWh and gross import cost on distinct scales for super-off-peak / off-peak / on-peak | `report_data.json → periods_chart`, produced by `analysis/report_data.py`; gross import cost precedes export credits. The on-peak $2,998 matches `report_data.json → onpeak.import_cost`. The consistency check anchors both raw arrays to this canvas. |
| `carbon` | line, 1 series | `carb` (24) | CAISO grid CO₂ intensity, kg/MWh, annual average by hour of day | `data/carbon_fullyear_results.json → intensity_kg_per_mwh.annual_avg_by_hour` (from `carbon_fullyear.py` §3.15 — 364/365 real CAISO days + one month-hour-mean interpolated day; the original 4-day `carbon_results.json` series from `carbon_timing.py` remains as the §3.10 workpaper) |
| `spread` | line, summer/winter | `spLabels`, `spSummer`, `spWinter`, `spBreak` | delivery-only on-peak minus super-off-peak price gap, $/kWh | `data/tou_spread.json → delivery_spread`, from `analysis/tou_spread.py`; points name rate-segment midpoints. Dashed lines show pre-break segments. Null values separate season gaps. The caption states the chart's date-spacing convention. |
| `balcony-imports` | line, up to 4 series | `balcony.profiles[source].seasons[S/W].imports_avg_kw` (24 each) | grid-import average kW by local hour | `portable_solar_storage.json → chart_data` via `generate_report.balcony_chart_projection()` (§3.32); elapsed-hour denominator, post-free-fix matched sources. Curves show starting equipment, panels, portable battery, and both. |
| `balcony-exports` | line, up to 4 series | `balcony.profiles[source].seasons[S/W].physical_exports_avg_kw` (24 each) | physical grid-export average kW by local hour | The same twelve matched sources and elapsed-hour denominators as `balcony-imports`. These lines show physical exports; financial credit assumptions do not change them. |
| `balcony-monthly-chart` | grouped bars | `balcony.home_storage[choice].purchases[panels/combined][credited/zero_credit].monthly_savings_usd` (13 each) | additional bill saving, dollars per calendar bucket | Matched complete before/after monthly bills from `portable_solar_storage.json`; both partial Julys stay explicit. Frozen June 2026 rates apply to both bills. Negative savings remain negative. |
| `balcony-payback` | lines/points | the same purchase rows' `cost_sensitivities` | assumed complete incremental cost, dollars; simple payback, years | Existing financial source rows at $1,000/$2,500/$5,000/$7,500. The named addition excludes home storage already in the starting case. Null payback stays null. Actual payback remains undetermined. |

The balcony section is a main decision section at `#balcony-solar`, linked from
Question 11 and the TOC. Home-storage controls select none, 13.5 kWh, or 27 kWh.
Season controls select summer or winter for the hourly panels. Purchase controls
select panels or panels plus portable storage for the financial comparisons.
Both credit assumptions remain visible together. Static source tables supply readable
values without JavaScript; controls update those tables with the charts. The hourly
panels use the same local-hour axis and mark the on-peak window. Theme and print
styles preserve units, labels, and access to the source values.

Everything else in the report (plan table §3, battery tables §4/§6, package cards §7,
deep-dive figures §9, bill audit §10) is static HTML transcribed from `plan_results.csv`,
`battery_plan_matrix.json` (the §4 matrix), `package_results.json`, `battery_sim.json`,
`backup_endurance.json`, `deep_results.json`, `weather_results.json`, and the bill
summaries. The extended findings woven into §6 (VPP/resilience, tornado), §9 (dividend,
away-days, `supercharge_delta`/weekend workups), §10 (AB 205, gas HDD decomposition), §13 (2039
NBT strategy, full-year carbon) and the "What to do Monday" appendix are transcribed the
same way from `extended_results.json` and `carbon_fullyear_results.json`. After any rerun,
check the generated `D` block and prose numbers, then search the HTML for the old figures
(`CLAUDE.md` §3).

**Report structure conventions (preserve on regeneration; specs in `CLAUDE.md` §9 and `REPORT-REQUIREMENTS.md` §§10–11).**

- **One rate vintage per projection:** the §7 package cards state each package's modeled
  annual balance before settlement **at constant 6/1/2026 rates**
  (`data/package_results.json → packages.*.projected_bill_current_rates_yr`): LOW $3,679,
  MID $1,302, HIGH $1,083, against the $4,901 no-change model baseline, never against the
  $3,282 actual (service 2025-06-27 to 2026-06-26, billed at each period's own rates),
  which is noted as non-comparable. These
  are sums of signed monthly balances. The artifact's `quantity_label` states that none is
  a payable bill, that no annual true-up, credit forfeiture or minimum charge is applied,
  and that the settled amount is not determined. The cards must not print a per-month
  bill: a twelfth of a pre-settlement balance is not a monthly payment.
- **Confidence labels:** inline pills tag claims as `measured`
  (meters/bills/checked source records), `modeled` (stated model assumptions at current rates), or
  `estimated` (rate index, single cleaning event, cited external program terms). §§1–10
  are measured/modeled throughout; pills appear in §§11–13 where evidence is thinner, plus
  on the extended findings inside §6 (VPP revenue / resilience value, estimated), §9
  (dividend, estimated) and §10 (AB 205, measured), and §14 defines the legend.
- **Navigation:** sticky TOC grouped Verdict / Evidence / Audit with scroll-spy (one
  IntersectionObserver); the three heaviest audit sections (§9 deep dives, §12 cleaning,
  §13 carbon/NEM) are native `<details>` blocks, open by default (collapsible) with
  one-line conclusion teasers; charts inside them lazy-init on first open; back-to-top
  button; JS-off degradation.
- **Decision sequence:** the main narrative explains the existing system and usage,
  settles plan/free-change choices, compares home storage and balcony purchases, then
  gives purchase actions. Stable `sN` anchors remain. The matched hardware screen
  precedes recommendations; each purchase keeps its own saving, complete cost, and limits.
- **Provenance note:** the closing small-print of §14 (and the equivalent README
  blockquote) carries the required "How this report was produced" statement. It is one
  neutral statement with no tool or model name; a review or re-work clause appears only
  when it is true for the run (`REPORT-REQUIREMENTS.md` §11). It must survive every
  regeneration.

### 5.1 The Version row (`analysis/stamp_report_version.py`, issue #251)

`index.html` is hand-authored, so nothing regenerates it and nothing dated it: the Window
row's "report generated" clause came from a token that was resolved once and then sat
unchanged while the figures beside it changed. The header ledger now carries a **Version**
row directly after Window, `<span class="meta-v" id="report-version">YYYY-MM-DD · build
0123456789</span>`, and one script owns its text.

- **What is hashed.** `sha256` of the page's bytes with only the build digits of that span
  replaced by a fixed placeholder (the span is normalized to
  `<date> · build @@REPORT_VERSION@@`); the first 10 hex digits are the build. The build
  digits must be excluded or the stamp would change the bytes it digests. The date is in
  the hash: the build is a digest of the page as dated, so a hand-edited date fails
  `--check` as surely as a hand-edited figure. `stamp` is still idempotent, on a later day
  too: it first recomputes the fingerprint for the date the row already holds, and a row
  whose build equals it is a self-consistent pair that is left byte-identical, so the date
  stays the day the content last changed. Only an inconsistent row is rewritten, with
  today's date and the fingerprint computed for today's date. Every other byte is in the
  hash, so any edit elsewhere on the page changes the build. The row identifies a
  revision; it does not prove freshness. A restored older page carries its own older
  stamp, and that stamp is still self-consistent, so `--check` accepts it: the guard
  catches a page edited without a restamp, not a page rolled back with one.
- **Why not a git SHA.** The commit that writes the stamp changes `index.html`, so a stamp
  can never equal the SHA of its own commit, and CI checks out at depth 1 with no history to
  compare against. A fingerprint is computed from the file and checked from the file.
- **The gate.** `stamp_report_version.py --check [PATH]` parses the row's date (a real
  calendar date per `datetime.date.fromisoformat`; `9999-99-99` is malformed and stale),
  recomputes the build for that date, prints `STAMP OK <value>` and exits 0 when it
  matches, and exits 1 naming the expected and found builds when it does not; it never
  writes. `analysis/test_stamp_report_version.py` runs it against the committed
  `index.html` in CI, so a page edited without a restamp fails the build. It also proves
  the guard fires (a one-byte edit outside the span changes the build), that a date-only
  edit and a malformed date go stale too, that a consistent row dated in the past survives
  a restamp byte-identically, that the atomic write keeps the page's permission bits
  (`mkstemp` creates the temp file 0600; without a `chmod` the replace would turn the
  tracked 0644 page into a 0600 one), that a page with no Version row is refused by both
  modes (neither inserts one), and that `--check` leaves bytes and mtime untouched.
- **The generated page.** `report-template.html` carries the same row as `{{REPORT_VERSION}}`,
  which `report_tokens.py` resolves to `<date> · build unstamped`; `generate_report.py` then
  stamps the staged `index.generated.html`, runs the whole-page prose-rhythm gate of §5.3 on
  the stamped bytes, and promotes the page only when that gate is clean, so the generated page
  carries a real build and meets the same rhythm limits as the committed one. Writes are
  atomic (temp file beside the page + `os.replace`) and preserve the page's mode; a page
  that did not exist gets 0644 masked by the process umask.

### 5.2 Prose-block length (`analysis/prose_blocks.py`, issue #255)

REPORT-REQUIREMENTS.md §10 caps a paragraph of running prose at about 800 characters. The cap had no
instrument, and an audit found 46 blocks over it, the longest near 3,800 characters.
`prose_blocks.py` is the instrument. It parses a page with the standard library's
`html.parser`, returns every running-prose block with its source line and visible-text
length, and reports which blocks exceed a cap.

- **What is a block.** The innermost `p`, `li`, `figcaption`, `summary`, `blockquote`,
  `dd`, `dt`, `h1`-`h4` or `div` that directly holds the text. A nested block tag starts a
  new block, so a `div.note` holding three `p`s yields the three `p`s, and a `div.note`
  holding bare text yields the div. Inline tags (`b`, `span`, `a`) do not split a block.
  Blocks under 4 words are ignored, so a figure card or a short heading cannot trip the cap.
  That floor is `extract()`'s `min_words` argument, and it belongs to the cap rather than to
  the extractor: §5.3 passes `min_words=1` because a three-word card can still shout a word.
- **What is excluded.** The whole subtree of `script`, `style`, `nav`, `table`, `svg`,
  `canvas`, `button`, `select`, `option`, `label`, `pre` and `code`, and of any element
  whose class list contains `day-band`, `dayband`, `band`, `meta`, `nav`, `skip`, `toc`,
  `pill`, `legend`, `back-to-top` or `progress`. A `code` span or an evidence pill inside a
  paragraph is stripped, so a `data/x.json` citation does not count toward the paragraph's
  length. Class matching is by token: `class="pill y"` is excluded, `class="pillbox"` is not.
  Code spans and pills are citations and stamps, not sentences a reader parses, which is why
  they do not count; measured with them, the three longest such blocks on the current page
  run 836 to 864 characters, inside the cap's tilde.
- **Measurement.** `<br>` becomes a space, entities are decoded, whitespace collapses to
  single spaces; `chars` is the length of that text and `words` its whitespace-separated
  token count. Each block records the 1-based source line of its opening tag.
- **Tiers.** `--tier basic|advanced` splits the page at the line of its
  `<details id="advanced">`: blocks that open before it are basic, blocks from it on are
  advanced. A page with no such element is all basic. `advanced_lines()` finds that
  element by parsing and returns every match: an id written inside an HTML comment or a
  script string is not an element, and `id="advanced-help"` is not `id="advanced"`. The
  source scan this replaced matched both, so a comment mentioning `advanced-help` moved
  the boundary to the comment's own line and re-tiered the whole page. `advanced_line()`
  keeps the single-value contract (first match, or `None`); §5.3 reads the list instead,
  because it must refuse rather than guess.
- **The CLI.** `prose_blocks.py [--max-chars N] [--tier T] [--list] [PATH]` (PATH defaults
  to `<repo root>/index.html`). Without `--max-chars` it prints
  `PROSE BLOCKS <N> blocks, <W> words` and exits 0. With `--max-chars N` it prints
  `PROSE BLOCKS <N> blocks, <W> words, <K> over N`, one `L<line> <tag> <chars> chars: <preview>`
  line per offender, and exits 1 when K > 0; a clean page reads `PROSE BLOCKS OK ...`.
  `analysis/test_prose_blocks.py` covers each exclusion and boundary rule on synthetic
  pages, the cap on an 801- and an 800-character paragraph, the tier split, the exit codes,
  and a read-only run over the committed `index.html`. The 800-character gate on the
  committed page itself is enforced by §5.3's suite.

### 5.3 Prose rhythm (`analysis/prose_rhythm.py`, issue #256)

`prose_lint.py` gates the fragments that go *into* the page and `prose_blocks.py` measures
how long a paragraph runs. Neither ever read the finished `index.html`, so four habits of
machine prose accumulated across roughly thirty commits with every suite green: em dashes at
17 per 1,000 words, 156 ALL-CAPS emphasis words, "X, not Y" tails, and the intensifiers
in `prose_lint.INTENSIFIERS`. Issues #251–#255 removed them. `prose_rhythm.py` is the
gate that keeps them gone.

- **What it measures.** The blocks come from `prose_blocks.extract(html, min_words=1)`, so
  the day-band, the `.meta` ledger, nav, pills, tables and `<code>` spans are already out
  and everything else is in, short blocks and headings included. Short blocks are in
  because §5.2's 4-word floor exists for the 800-character cap, which a three-word card
  cannot break, while a three-word card can shout a word as loudly as a paragraph.
  Headings are in for the same reason, with one exception: the em-dash metric alone skips
  them, because REPORT-REQUIREMENTS.md §10 makes a heading verdict part of the design language, the
  same as a day-band label or a table cell, so an em dash there is a typographic separator
  the template asks for. That exemption is about dashes; an ALL-CAPS word, an intensifier
  or an `"X, not Y"` tail in a heading is the same habit it is in a paragraph and is
  counted. Two denominators follow: `prose_words` (the non-heading blocks) for em dashes,
  `words` (every measured block) for tails, and each metric's message names the one it
  used. Every block's text is normalized before any pattern runs, so a typographic variant
  cannot walk past a rule written for the plain form.
- **The four metrics, per tier.** (1) Em dashes per 1,000 non-heading words: every code
  point in `LONG_DASHES` (`—` U+2014, `―` U+2015, the two- and three-em dashes
  U+2E3A/U+2E3B and the small and vertical presentation forms U+FE58/U+FE31, all folded to
  `—` by `normalize()`) plus the ` -- ` substitute, which needs whitespace on both sides
  so a hyphenated compound or a numeric range never counts. The en dash U+2013 counts only when spaced on both sides, so the compact ranges this report writes with it (`6–9pm`, `2024–2025`) never count.
  (2) `"X, not Y"` tails per 1,000 words: a comma followed by `not`, allowing a straight
  or curly closing quote between the two (`"measured," not "modeled"` is the same tail),
  and `rather than`. (3) ALL-CAPS emphasis, an absolute count: a run of three or more
  capitals that is not in the module's `ACRONYMS` allowlist; a hyphenated chain such as `EV-TOU-5` is matched as one token and `SDG` as a bare run, and both are exempt because they are listed there, while a shouted hyphenated chain that is not listed still counts. (4) Intensifiers, an
  absolute count, over `prose_lint.INTENSIFIERS`, the one canonical word list, imported so
  the fragment gate and the page gate cannot drift. Carried over from §5.2: no block over
  800 characters, checked by calling `prose_blocks.over_limit()` on every measured block
  of the tier, headings and short blocks included, so a paragraph holding one long token
  is reported. The standalone `prose_blocks.py --max-chars` report keeps its own four-word
  floor, and this gate is the stricter of the two.
- **The package labels `LOW`, `MID`, `HIGH`.** These are §7's package names and ordinary
  English words at once. They used to sit in `ACRONYMS`, which licensed "the cost is HIGH"
  anywhere on the page, so they live in `PACKAGE_LABELS` now and are exempt only where
  they are being used as a *name*, which takes two things together. The page must define
  the label, by carrying a package-card heading of the shape `LOW — $0 · behavior only`
  (`package_labels()` reads them off the headings of the whole page, since §14's
  methodology names packages §7 defines); and the occurrence must not sit in predicate
  position: a copula or a degree word, then any run of adverbs and degree words, then the
  label, so `the cost is still HIGH` is reported along with `the cost is HIGH`. Both
  conditions hold for every one of the 19 sites on the committed page (`§7 LOW`,
  `more than MID`, `7.9% of LOW's bill`, `MID and HIGH both come in lower than LOW`,
  `Recommendation: LOW today`). The second rule also reports `the recommendation is LOW`
  even when it means the package; that is the intended trade, since the sentence is
  ambiguous to a reader too.
- **The tier boundary.** `measure()` calls `prose_blocks.advanced_lines()` and raises
  `TierBoundaryError` for a `basic` or `advanced` measurement unless the page carries
  exactly one `<details id="advanced">`. A page with none, or with two, is a defect in the
  page, and reading it as one big basic tier would dilute every rate on it by however many
  advanced words the reader never counted, which is what the old source scan did once a
  decoy id in a comment moved the boundary to line 1. The boundary is compared as a
  character offset from that parser pass (`prose_blocks.advanced_offsets()`), never as a
  line: same-line or minified markup puts blocks either side of the marker on one line,
  and a line comparison then assigns a whole tier to the wrong side. `--tier all` spans
  the whole page either way, so it neither needs the boundary nor checks one; the CLI's
  default measures all three tiers, so an ordinary run always checks it.
- **The thresholds and their provenance.** Em dashes ≤ 3.0 per 1,000 words and ALL-CAPS =
  0 are the acceptance criteria of issue #252; `"X, not Y"` ≤ 1.5 per 1,000 words and
  intensifiers = 0 are those of issue #253; the 800-character block cap is REPORT-REQUIREMENTS.md §10
  by way of issue #255. They are ceilings, and the committed page sits under every one:
  the basic tier reads 0.1 em dashes per 1,000 non-heading words and 0.2 tails per 1,000
  words over 8,208 words, the advanced tier 0.1 and 1.1 over 15,343 words, and both carry
  zero ALL-CAPS words, zero intensifiers and zero over-cap blocks. A tier would need
  roughly two dozen new em dashes before the first threshold bit; a rate that suddenly
  sits near its ceiling is itself the signal.
- **Adding an acronym.** When new prose introduces one, the CLI names it under
  `ALL-CAPS emphasis:` with its source line. Add it to the `ACRONYMS` frozenset in the
  group it belongs to and rerun; never widen the regex, and never put an ordinary English
  word there; that is what `PACKAGE_LABELS` is for. Entries the running prose does not
  currently use (`JSON`, `PVWATTS`, …) are on the page inside the tables and `<code>`
  spans the extractor excludes, and stay in the list so restating one in prose is not a
  false alarm. Two-letter forms are deliberately absent: the three-or-more rule cannot
  reach them.
- **The CLI.** `prose_rhythm.py [--tier basic|advanced|all] [--strict] [PATH]` (PATH
  defaults to `<repo root>/index.html`). It prints one
  `PROSE RHYTHM tier=… words=… em=… tails=… caps=… intensifiers=… long-blocks=…` line per
  tier measured (the default `--tier all` reports basic, advanced and the whole page),
  then an indented violation and offender list under any tier that breaks a limit, and a
  final `PROSE RHYTHM OK` or `PROSE RHYTHM FAIL: N violation(s)`. `--strict` turns a
  violation into exit 1. A missing file and a page whose tier boundary is not exactly one
  element both exit 2 with `PROSE RHYTHM ERROR`, an error about the input and no verdict
  on it.
- **The suite.** `analysis/test_prose_rhythm.py` runs each metric against a synthetic page
  on both sides of its threshold (3 em dashes in 1,000 words passes at exactly 3.0/1k, the
  same 3 in 999 words fails), covers the allowlist, the heading rule, the tier split and
  the CLI exit codes, asserts the committed `index.html` clears every limit in both tiers,
  and then proves the gate bites: for each metric it injects the defect into an in-memory
  copy of the committed page and asserts that rule, and only that rule, fires. It reads
  `index.html` and `analysis/` only, so it runs in CI with no `private/` and no git
  history. Four groups of cases guard the evasions an adversarial review found, each
  written to fail against the code before its fix: a 3-word block and a heading that
  shout, claim candour or carry a tail; a package label on a page with no cards and one in
  predicate position; each long-dash code point, the `&mdash;`/`&#8213;` entity spellings
  and a closing quote between the comma and `not`; and a decoy `id="advanced-help"` in a
  comment, a real one, zero markers and two.

---

## 6. Validation and known limitations

**6.1 Three-way production comparison.** The reproducible generator
`analysis/threeway_production_validation.py` excludes the two DST transition dates from
`meter_derived`. Over 363 common dates, its total is 16,459.2 kWh; it tracks
`enphase_meter` at r=0.99996 (MAE 0.160 kWh/day) and `pvoutput` at r=0.99986
(MAE 0.789 kWh/day). The reference-series correlation is 0.99989 on the same dates.
The saved SAM files each contain one kWh column and 8,760 rows. They do not establish
independent consumption CTs or the installed sensing configuration. These comparisons
support arithmetic consistency, not independent measurement or component health.

**6.2 Bill-audit validation.** All 12 detailed electric bills were parsed. The modeled CEA
generation rates matched the billed rates **to the penny** ($0.51684 / $0.15975 / $0.04961
summer on/off/sop). The audit corrected two model assumptions: the CEA relief credit does
not apply (product is "Clean Impact Plus", hence `analyze_norelief.py` is the published
model), and the climate zone is Coastal (affects only the baseline-credit plans, which
lose regardless).

**6.3 Model-vs-actual reconciliation.** The audit initially covered 338 days ($3,004) with
a 27-day gap; the October 2025 statement closed it, giving a complete 365-day actual of
**$3,282/yr** (12 statements, 13 billing periods; see `data/electric_bill_summary.csv`,
whose `days` column sums to 365 and whose delivery+generation columns sum to $3,282.22).
The table-rate plan script (§3.2) gives $4,881.73 for EV-TOU-5 with CEA generation
(`data/plan_results.csv`). Monthly per-TOU-period netting with NBC on positive physical
interval net (`billing_model_nem.py`) gives **$4,901.38**. The two totals differ by $19.65
(0.4%), against a model-to-bill gap of $1,619.16, so the choice between these two billing
methods is not the source of the gap. The 0.4% combines four differences (netting method,
NBC basis, rate basis, holiday convention); no committed script separates them. The model
prices the *entire* year at current 6/1/2026 rates, while the statements span earlier
tariffs, so rate vintage is one candidate for the gap. It is not the measured driver.
Issue #3 measured it on two matched periods and found delivery price level barely moved
while its shape rotated hard; §3.27 (`analysis/reprice_by_vintage.py`, issue #30) measures it over all 13 billing
periods, against the actual UDC delivery tariff in force each period and the real fixed
charge, separated from CEA generation. The driver of the gap is not determined.

The result: sourced rate-vintage changes (delivery + fixed charge) account for **-$73 of
the gap (about 4.5%)**, small, and consistent with issue #3's finding at the scale of the
whole year, for the portion `rates_history.py` can price. Most of the gap stays
unresolved (the -$1,236 below). The -$72.89 is the sourced
portion, not a floor: 1,168.3 kWh across 247 days of off-peak delivery has no sourced
historical rate, and the calculation assigns those kWh the current rate on both sides.
The omitted rate difference can offset or reinforce the sourced -$72.89. Its sign and size
are unknown, so the missing rates prevent a bound on the total vintage effect (§3.27's
sourced-vs-total caveat). The two annual totals also cover different service dates. The
$4,901.38 model window runs 2025-07-24 to 2026-07-23, priced throughout at 6/1/2026 rates.
The $3,282.22 actual covers service 2025-06-27 to 2026-06-26, billed at each period's own
rates, which include the delivery rates effective 2026-06-01. A second confound, that
these two windows are not the same 365 days, explains only -$54 (about 3.3%), once
compared on a
like-for-like modeled basis.

The largest attributed term is neither of those. **generation_tou_window_effect, -$273
(about 16.9%)**, is no vintage effect: `data/cca_generation_rates.csv`
shows CEA's charged generation rate never moved and equals today's rate exactly, on every
one of these 13 periods. The term is a measured difference with two components: billed
TOU-only generation dollars less a continuous-window model of them (-$290.53), and a
delivery/PCIA netting-restart component (+$17.41). The model assigns TOU periods by the
current window calendar on every date, which is one candidate contributor; no run changes
only the calendar, so attribution to window shape alone is not established and the cause
is not isolated. Two small
real-but-unmodeled generation-side fees (CEA's "Clean Impact Plus" product adder, +$13 or
0.8%, and a per-period state surcharge tax, +$4 or 0.2%) are separated into their own
terms so they do not ride inside this figure.

The remaining **-$1,236 (about 76.3%)** is the still-undecomposed model-vs-bill gap; §3.27
names three non-exclusive candidates (unsourceable historical PCIA/NBC vintage, an
off-peak delivery bucket this household net-exported through for most of the analysis year
and so never has a historical rate for, and the same TOU-window-shape limitation acting on
delivery/PCIA/NBC) without ruling any in or out. Consequence adopted throughout: absolute
dollars are anchored to actual bills; the model is trusted for rankings and deltas
(savings), which are driven by on-peak arbitrage priced identically in every variant.

**6.4 The 2.5 kW behavior cap is partly aspirational.** `behavior_adjust()` moves *all*
import energy above 2.5 kW in the on-peak and 6–9 am windows, but only ~931 kWh of on-peak
session energy is identifiably the EV (§3.5); the rest includes house loads (HVAC,
cooking) that may not be movable. The published behavior bracket does not use that crude
cap; it comes from the §3.8 session-based model: **$1,010–1,222/yr** for EV-timing alone
(80–100% compliance; compliance scenarios with no trip deadline, and the 80% figure is one
seeded draw, §3.8), **$1,701/yr** adding a 25% flexible-house-load shift ($2,181/yr at
the aggressive 50% stretch).

**6.5 Holiday handling — RESOLVED.** This section used to record a per-script inconsistency:
the legacy ranking pair applied a holiday-as-weekend rule while the pipeline scripts used bare
`weekday >= 5`. The bills settled it (`analysis/tou_audit.py` confirms all eight tariff
holidays individually), the rule now lives in `rates.off_peak_day`/`period_at`, and every
pipeline script was migrated; `analysis/test_rates.py` and `analysis/test_scripts_runnable.py`
guard against a private copy reappearing. Kept as a heading because other sections cite §6.5.

**6.6 Other limitations** (from report §14): rate tables go stale on SDG&E (Jan/Jun) and
CEA (Feb/Jun) revision cycles; TOU-DR-P event surcharges are only modeled in the §3.5
wildcard; battery installed prices are estimates, and the installed payback is not determined
because no supported connection is priced (`package_results.json`, `site_constraints`;
§3.4); the simple price-aware battery-alone paybacks in `package_results.json` (5.9 yr on
the baseline load, 6.1 yr on the load after the free fix; 8.4 yr evening-only on the
baseline load) use no discounting
or escalation (the Monte Carlo in §3.5 and the published escalation ladder in
`battery_dispatch_policies.json` §3.13 handle both); the endurance sims' full-SOC and
14-day-cap assumptions (§4); `deep_analyses.py` reads `base_save` from
`battery_dispatch_policies.json` (`post_behavior.mid.battery_marginal`), so rerun order
matters (§7): regenerate the dispatch artifact before the Monte Carlo.

**One artifact field is not bit-stable across regenerations.**
`data/heat_pump_conversion.json` → `isolation.floor_therms_per_day` is an `np.polyfit`
intercept. The repository history holds two serialized values for it that differ in the
last digits: 0.37596640615294263 in earlier commits, and 0.3759664061529428 in the
committed artifact. Six read-only recomputations on the current machine each give
0.3759664061529428. The environments that produced the two values are not recorded, so
the cause of the difference is not determined. Byte identity of this artifact is therefore
shown for repeated runs in one environment only; it is not established across machines or
numerical-library builds, and a byte-identity check can fail on this one field without any
change to the method. No published figure depends on those digits.

**6.7 What CI actually verifies, and what stays local-only (issue #44).** A green CI badge
on a pull request is a claim about a specific, checkable set of properties, recorded here
so the badge stops implying more coverage than it has. `analysis/test_scripts_runnable.py`
classifies every generator into exactly one of three tiers, and the case-by-case tier
assignment (`CI_RUNNABLE` / `NEEDS_PRIVATE_ARCHIVE`, plus `VERIFIED_ELSEWHERE_IN_CI` for
the second tier) is itself guarded
(`case_every_generator_is_covered_by_one_of_the_two_tiers`,
`case_verified_elsewhere_mapping_is_real_and_wired_into_ci`), so this can't silently drift
from the code:

- **`CI_RUNNABLE` (16 generators)** — `behavior_rebuild.py`,
  `battery_dispatch_policies.py`, `package_results.py`, `report_data.py`, `analyze.py`,
  `analyze_norelief.py`, `carbon_fullyear.py`, `tou_audit.py`, `rates_history.py`,
  `tou_spread.py`, `nem3_grandfathering.py`, `dsgs_vpp_backtest.py`,
  `battery_sizing_curve.py`, `perfect_foresight_dispatch.py`, `tou_structure_stress.py`,
  `extra_results.py`.
  These run end to end in CI against a synthetic Green Button export shaped by
  `test_scripts_runnable.py`'s own fixture (a real household file only has to look like
  this: 96-slot/DST-adjusted days, an EV session signature, a solar shape). **CI verifies
  their main computational path directly**, with no skip path at all
  (`case_the_ci_tier_cannot_skip`).
- **`NEEDS_PRIVATE_ARCHIVE` (22 generators)** need an input that shared fixture cannot
  supply (a bill-PDF corpus, a SAM-8760 pair, a monitoring production history, or a
  fail-closed tie-out against a real-year-derived committed artifact that a synthetic run
  must legitimately fail). Before issue #44, CI's only exercise of these was
  `test_scripts_runnable.py`'s own real-archive case, which skips entirely on a runner (no
  `private/`), so a defect in, say, `service_headroom.py`'s `build()` could pass every CI
  check (demonstrated: a 10% error injected into `build()` on a fresh archive-less
  checkout still reported 78/81 passed, 3 skipped, exit 0). A named test file with a CI
  step is not evidence of coverage on its own: in a clean-room checkout (a `git archive`
  checkout with no `private/` at all) every case that invokes the real generator can skip
  without the archive, leaving only leaf/unit checks on synthetic text to run, and a
  review of an earlier version of this table found 9 of its 15 coverage claims false that
  way. `case_verified_elsewhere_mapping_is_real_and_wired_into_ci` therefore builds a
  fresh archive-free root (the real `analysis/` + the real committed `data/`, no
  `private/` anywhere) and runs every claimed case there, failing if any of them skips.
  The count as of this commit:
  - **9 of 22 have computational coverage in CI**, each by its own dedicated test file whose
    claimed case that mechanical check confirmed runs to a pass with no private archive
    present:
    - `service_headroom.py` (`test_service_headroom.py`, pre-existing).
    - `battery_backup_sims.py`, `deep_analyses.py`, `lifetime_payback.py`,
      `soiling_analysis.py`, `extended_findings.py` (added for issue #44's first pass).
      Each was validated by deliberate fault injection: a small arithmetic defect planted
      in a scratch copy of the generator's main path was confirmed to turn its test red,
      then reverted and confirmed green again.
    - `battery_plan_matrix.py`: its fail-closed tie-out against
      `battery_dispatch_policies.json` does not have to diverge on synthetic inputs, as
      its NEEDS_PRIVATE_ARCHIVE entry once claimed. A working demonstration satisfies it:
      an independently-computed reference bill, transcribing the generator's own
      published-rate-table formula, promoted into a throwaway `data/` as the tie-out
      target. `test_battery_plan_matrix.py` formalizes this and was fault-injection tested
      the same way as the first five.
    - `carbon_dispatch_tradeoff.py`: `compute()` runs end to end on the synthetic Green
      Button fixture against the real, public, committed `data/caiso_hourly_intensity.csv`
      (aggregate CAISO grid data with nothing household-specific in it, so no synthesis
      needed), with a promoted `battery_dispatch_policies.json` tie-out and an independent
      hand-computed baseline-CO2 check. Fault-injection tested.
    - `portable_solar_storage.py`: `build_study(..., include_references=False)` runs the
      scenario matrix on synthetic inputs, with separate hand-computed physical and
      monthly billing cases. Real household loading, production reconciliation, and
      artifact byte reproduction remain local-only (§3.32).
  - **13 of 22 lack this archive-free integration coverage.** Per generator, what was
    checked before concluding this:
    - `marginal_capacity_value.py` (issue #190) — **assessed, not attempted.** It needs
      both SAM 8760 exports and the raw Green Button file to derive the hourly production
      it scales, and it refuses to price anything until that derived series reproduces
      the committed real-year `threeway_production_validation.csv` `meter_derived`
      column day by day, so a synthetic year fails the tie-out by design; a promoted
      synthetic copy of that CSV would be the same shape of demonstration as
      `battery_plan_matrix.py`'s and is plausible, but is not done. Its 13-case suite
      covers every pure function on synthetic frames and runs in CI (§3.31).
    - `uncertainty_propagation.py` — **assessed, harder than it first looked.** Its own
      code comments describe "the same tie-out shape as `battery_plan_matrix.py`", but
      `build()` cross-checks four committed artifacts at once
      (`battery_dispatch_policies.json`, `tou_spread.json` (its `ESC_HI` must match
      `tou_spread.json`'s own escalation-ladder ceiling exactly), `deep_results.json`
      (reproduced to float-equality via a specific rounding chain through
      `battery_dispatch_policies.json`'s `post_behavior.mid.battery_marginal`), and
      `extended_results.json`'s `tornado_battery` block), all of which would need to
      derive from the same synthetic fixture with sub-dollar tolerances between them. That
      is a four-generator consistent-artifact chain, which a single promoted JSON cannot
      supply; not attempted given the effort already spent on this issue.
    - `gross_import_decomposition.py` — **assessed, partially promising.** Its
      bill-ground-truth read (`load_bill_periods()`) is against
      `data/bill_periods_electric.csv`, which is public and committed, so no bill-PDF
      corpus is needed for that part. But it requires that file to contain rows for two
      specific hardcoded historical statement periods (`PERIOD_2024`, `PERIOD_2026`) and
      reconciles a real two-calendar-year-apart pair of SAM 8760 exports against them; a
      synthetic fixture would need to land inside those exact real date windows. Plausibly
      tractable with more time; not attempted.
    - `reprice_by_vintage.py` — **not independently assessed in depth**; grouped with
      `gross_import_decomposition.py` on the strength of its own NEEDS_PRIVATE_ARCHIVE
      entry (reconciles interval data against the real 13-period bill corpus), without
      reading its source. Not attempted.
    - `parse_bills.py`, `bill_decomposition.py`, `irreducible_bill.py`,
      `cca_rate_extraction.py`, `cca_bundled_counterfactual.py` need a bill-PDF-shaped
      text corpus (these parse PDF statement text directly), which is a larger,
      qualitatively different fixture-building effort than a synthetic Green Button export
      or a promoted JSON artifact. **Believed disproportionate effort relative to this
      issue's scope; not attempted.**
    - `quiet_night_floor.py`, `threeway_production_validation.py`,
      `heat_pump_conversion.py`, and `all_electric_endgame.py` also sit in
      `NEEDS_PRIVATE_ARCHIVE` without a `VERIFIED_ELSEWHERE_IN_CI` entry. They need
      SAM/monitoring or gas inputs and their derived evidence. The portable study's
      integration does not establish archive-free coverage for those generators.
- **The real-archive byte-tie-out itself** (`case_generators_run_on_the_real_archive`:
  every `NEEDS_PRIVATE_ARCHIVE` and `CI_RUNNABLE` generator reproduces its committed
  artifact byte-for-byte against the actual private data) is **local-only**: CI runners
  never have `private/`, so this case always skips there. It is the strongest single check
  in the suite (it is literally the CLAUDE.md §9 regeneration gate folded in) and must be
  run manually (`./.venv/bin/python analysis/test_scripts_runnable.py` from the
  `private/verify` sandbox, or from a checkout with `private/` staged) before trusting a
  change to any generator.

CI either runs a generator's real logic against real or fixture-shaped data, or says which
generator it did not run and why. The "which generators are covered" claim is itself
checked against a live run of each claimed case, so a name in a dict is never taken as
coverage.

---

## 7. Reproduction checklist

1. **Gather inputs** per `DATA-SOURCES-CHEATSHEET.md`: Green Button 15-minute electric CSV
   (13 months), two calendar years of hourly whole-home consumption (Enphase SAM 8760 or your
   monitoring platform's equivalent), daily production export, ~12 detailed electric (and gas)
   bill PDFs, gas Green Button daily CSV, and your tariff PDFs (SDG&E Total Rates Tables +
   CCA schedule, current revision).
2. **Place raw files in `private/1-raw-data/`** and verify `.gitignore` covers them
   (`git status --ignored`). Nothing in `private/` is ever committed.
3. **Update the constants** at the top of each script: the `CSV` path (`analyze*.py`) or
   copy your files to `usage.csv` / `samA.csv` / `samB.csv` in the working directory; the
   window anchor `end = dt.datetime(...)`; the UDC/EECC/CEA rate tables, `PCIA` (your
   vintage), `NBC`/`WFNBC_DWR`, `BSC`, baseline allowances for *your* climate zone, and
   whether any CCA credit applies (check your detailed bill, not the CCA marketing page).
   Battery configs and hardware prices in `battery_backup_sims.py`/`package_sims.py`
   (removed; the integrated pipeline replaced it) as quoted to you.
4. **Run the scripts in dependency order** (Python 3 with `pandas` and `numpy`):
   1. `analyze_norelief.py` (and/or `analyze.py` if your CCA credit applies) → plan table,
      profiles;
   2. `battery_backup_sims.py` → arbitrage + endurance;
   3. `battery_dispatch_policies.py` → dispatch policies and the post-behavior battery
      marginal (`post_behavior.mid.battery_marginal`);
   4. `deep_analyses.py`: it reads that marginal from the dispatch artifact itself, so no
      constant needs editing; just run it after step 3;
   5. `billing_model_nem.py` → compare its output to your actual bills before quoting any
      absolute dollar figure (per `CLAUDE.md` §1; expect it to read high if it prices
      history at current rates). Check the tariff's NBC billing interval and energy base
      against source-meter definitions and bill quantities. A bill total above monthly net
      usage alone cannot establish the within-interval rule
      ([NBC clarification](#nbc-meter-interval-clarification));
   6. `behavior_rebuild.py` → session-based shift ladder (imported by the integrated
      battery pipeline; its standalone evening-only overlap figures are workpaper-only);
   7. `battery_dispatch_policies.py` → the three-policy comparison whose **price-aware**
      results are the published battery basis and escalation ladder (§3.13);
      then `battery_plan_matrix.py` → regenerates `data/battery_plan_matrix.json` (the §4
      battery × plan matrix; ties out to `plan_results.csv`, cross-checks the dispatch
      artifact); then `package_results.py` → composes `data/package_results.json` (the
      LOW/MID/HIGH package artifact) from the behavior + dispatch artifacts, no new
      computation. It also reads the committed `data/service_headroom.json` and fails
      closed without it, so run `service_headroom.py` before it when that artifact is
      absent or its inputs changed;
   8. `lifetime_payback.py` (if you have solar and the install invoice) → the invoice, the
      date it was paid and the PTO date come from `private/household.yaml`; update the
      script's own `PROD`/`RATE_IDX`/blended constants first (§3.12);
   9. `extended_findings.py` → the extended-findings batch (§3.14). Run it only after
      `behavior_rebuild.json` and `battery_dispatch_policies.json` are current: it
      recomputes the battery dispatch figures from the engine and aborts if they drift
      more than ±$1.50 from the committed dispatch artifact, then writes
      `extended_results.json` atomically (tmp + `os.replace`);
   10. `carbon_timing.py` (4 seasonal days) and/or `carbon_fullyear.py` (§3.15, the
       report's carbon basis; uses the raw day-cache `private/1-raw-data/caiso_raw/` when
       present, else rebuilds exactly from the committed
       `data/caiso_hourly_intensity.csv`; `carbon_results.json` supplies the reconstructed
       legacy days in raw mode) → the §13 carbon artifacts.
5. **Rebuild the derived artifacts** (§3.7): daily-production cross-validation, weather
   regression, bill-summary CSVs; or skip them for a plan/battery-only analysis.
6. **Refresh `index.html`.** When regenerating from scratch, start from
   `report-template.html` (the de-personalized skeleton; see `REPORT-REQUIREMENTS.md` §10 and
   `reusable-prompt.md` Phase D) and fill its `{{TOKEN}}` placeholders; when updating in
   place, replace every array in the `D = {...}` block from the new
   `report_data.json`/`monthly.csv`/dispatch output, then update the static tables and
   prose figures; grep the HTML for each old number. Either way, finish with
   `./.venv/bin/python analysis/stamp_report_version.py` so the header's Version row
   matches the page (§5.1); its test fails in CI otherwise.
7. **Before committing anything**, run the PII grep required by `CLAUDE.md` §4 over every
   push-bound file (names, addresses, account/meter numbers, coordinates, system IDs, API
   keys) and confirm zero matches.

## 8. LLM configuration and AI workflow

This analysis was produced with AI assistance, under the owner's direction and under
written, committed rules. The configuration, so a reader can audit the process or
reproduce it:

- **Tools and roles.** The analysis, the report and the supporting documents are
  AI-assisted. The data, methods and conclusions went through an independent review and an
  adversarial review, and the analysis was re-worked to incorporate the findings. An
  adversarial review takes an explicit base commit, so its scope covers everything since
  the last reviewed commit. Agent sessions also run the repo's operations (regeneration
  gates, privacy scans, deployments). The report's §14 provenance note states this as one
  neutral sentence, names no tool or model, and survives every regeneration
  (`REPORT-REQUIREMENTS.md` §11). No tool or model is credited in the report, in this
  document, or in a committed artifact.
- **Agent contract.** `CLAUDE.md` is the binding operating manual for any agent working in
  this repo: the evidence-only mandate (§0), bill-validation-first ordering (§1), payback
  honesty (§2), privacy enforcement (§4), and the pre-publication gates (§9). The report
  design, provenance and README requirements live in `REPORT-REQUIREMENTS.md` (§§10–12).
  `reusable-prompt.md` is the entry-point prompt that rebuilds the entire
  analysis for a new household; `report-template.html` is the report shell it fills.
- **Review loop.** Work lands on main; adversarial reviews run against the last-reviewed
  base; every finding is either fixed and verified (with the fix's own regeneration-gate
  run) or explicitly rejected with a reason. A finding is never closed by description
  alone; the §9 "code implements its docs" gate exists because that failure recurred.
- **Prose control.** Report and README prose must end each regeneration with a
  de-AI-writing pass: the [humanizer skill](https://github.com/blader/humanizer) in Claude
  Code, whose checklist is Wikipedia's ["Signs of AI
  writing"](https://en.wikipedia.org/wiki/Wikipedia:Signs_of_AI_writing) (maintained by
  WikiProject AI Cleanup). Structural em dashes in the report's ledger design (day-band,
  tables, meta rows) are exempt; the pass targets running prose.
- **What is not configured here.** Model choice, skills, and agent settings live in the
  operator's environment; the repo itself carries everything an agent needs to behave
  correctly (`CLAUDE.md`, the cheatsheet, the template, the gates), so the analysis is not
  tied to any one vendor's tooling.

### 8.1 `analysis/generate_report.py` — filling the report without an agent harness (issue #39)

The bullets above describe the tooling used to build this repo's own `index.html`. This
subsection describes a different, later capability: a reader who has cloned the repo, run
Phases A–C, and regenerated `data/*.json` for their own household can turn those artifacts
into a finished report with a paid LLM API key and no agentic coding tool at all.

- **Provider abstraction (`analysis/llm_providers.py`).** One chokepoint,
  `_post_json(url, headers, body)`, built on `urllib.request` alone, with zero new
  dependencies, verified against `requirements.txt` by `test_llm_providers.py`'s own AST
  walk (no other function in the module may construct a `Request` or call `urlopen`).
  Three ~40-line adapters (`_call_anthropic`, `_call_openai`, `_call_google`) each build
  that vendor's own native request shape (Anthropic's Messages API, OpenAI's Chat
  Completions API, Google's `generateContent`) and normalize the response to
  `{text, finish_reason, usage}`. An OpenAI-compatibility shim was rejected, since
  Anthropic's and Google's compat endpoints are second-class and lag on parameters. No
  dated snapshot model id is hardcoded anywhere: `PROVIDERS[*]["default_model"]` is the
  literal sentinel `DEFAULT_MODEL_SENTINEL`, and `call()`/`generate_report.py` both fail
  closed if a real id was never configured; `--list-models` calls each vendor's own
  model-list endpoint so the id comes from the vendor.
- **Credentials.** A ten-line `KEY=VALUE` parser (`load_env()`) reads a repo-root `.env`
  (`.env.example` documents `ANTHROPIC_API_KEY` / `OPENAI_API_KEY` / `GEMINI_API_KEY`),
  with no `python-dotenv` dependency and no key ever accepted as a CLI argument. Every
  loaded key value is registered with `_register_secret()`; `_redact()`/`_redact_loaded()`
  scrub it from every exception message `llm_providers.py` raises, proven by an
  induced-error test that crafts an HTTP error body echoing a fabricated key and asserts
  the raised `ProviderError` never contains it.
- **Egress allowlist (`llm_providers.preflight()`).** The privacy gate for this new
  network path (`CLAUDE.md` §4): every item contributing to a request body must be one of
  `data_file` (a git-tracked path under `data/`), `template_file` (`report-template.html`
  itself), `claude_excerpt` / `todo_text` (caller-asserted literal strings: a TODO block's
  own instruction text, or a resolved token's rendered value labeled `NAME = value`), or
  `household_token` (a `(name, value)` pair `preflight()` re-resolves through
  `report_tokens.resolve_token()` itself before trusting it, so a stale or tampered value
  can never reach a request body under that label). `private/household.yaml` is never an
  eligible `data_file`: its `public-ok` values enter a request only as already-rendered
  token strings. The assembled request body is then scanned with this repo's own gitleaks
  rule chain (`.gitleaks.toml`, plus `private/pii-rules.toml` when present) before
  anything may be sent; a missing or non-functional gitleaks binary refuses, so the scan
  is never skipped. `--dry-run` writes every would-be request body under
  `private/llm_dry_run/` and calls `preflight()` with `dry_run=True`, which returns before
  any adapter could plausibly be called, so a payload can be inspected, and its cost
  estimated, before a single API call is spent.
- **The classification map (`analysis/report_blocks.py`).** Parses every actionable
  `<!-- TODO ... -->` block out of `report-template.html` (104 of them; the top-of-file
  authoring-instructions comment is excluded, and `test_report_blocks.py` re-parses the
  template fresh on every run to prove the map still covers it exactly) and classifies
  each one `prose` (an LLM writes it, tokens only), `data` (filled mechanically: one table
  row per plan/policy/year/season, or a vestigial comment already covered by an adjacent
  `{{TOKEN}}`), or `human` (a fact this pipeline has never measured: a hardware price
  quote, incentive-program status, or a new statistic such as a degradation rate or a
  regression coefficient, with no `report_tokens.TOKENS` entry at all).
  `generate_report.py` fails closed on any block the map doesn't cover.
- **The numeral guard.** `generate_report.py` hands the model one `TODO` block's own text
  plus that block's scoped token values (every token live in its `<h2>` section, union any
  token its own instruction names) and nothing else, never the surrounding HTML, CSS, or
  JS. `find_fragment_violations()` then rejects any returned fragment containing a digit
  that is not inside a `{{TOKEN}}` reference naming a real `report_tokens.TOKENS` entry,
  or a `§N` section reference; a committed literal allowlist for anything else starts
  empty and stays that way absent a reviewed, cited exception. A violation, an abnormal
  `finish_reason`, or a `prose_lint.py` violation (the mechanical gate for CLAUDE.md's
  banned constructions: rule-of-three padding, negative parallelism, filler transitions,
  promotional adjectives, and §9's literal process-narrative ban strings) earns exactly
  one corrective retry, then hard-fails that block by name. A failed block is reported; it
  is never spliced in partially or silently dropped.
- **Retiring a `TODO` block into a literal token (issue #180).** Not every fill-in site
  stays free-hand prose forever. Section 2's closing "key architectural fact" paragraph
  (`s2#5` in the old classification map) restated, in hand-written words, two figures
  `report_tokens.py` already derives and already renders elsewhere on the page: the
  export share and the 10am–2pm midday share that feed `S2_VERDICT`. A guard that
  screened that hand-written prose for referent errors (`test_report_consistency.py`'s
  `_assert_the_two_shares_stay_apart`, a blocklist over named time-of-day phrases) caught
  the shape of error it was told about and missed every paraphrase it wasn't — "During
  peak solar production, 60% …", "… when the sun is highest", "… at lunchtime" all read
  clean. The fix was not a bigger blocklist: the paragraph is now the literal token
  `{{S2_EXPORT_TIMING_NOTE}}`, and `report_tokens._s2_export_timing_note` builds it from
  the exact same `_exported_share` / `_midday_export_share` calls `S2_VERDICT` reads, so
  the verdict line and the paragraph cannot drift apart, and a referent error can only
  enter through the token's own formula, not through an edit to `index.html`'s prose.
  `report_blocks.py`'s `CLASSIFICATION` map lost the `s2#5` entry accordingly, since
  `report_blocks.parse_todo_blocks()` no longer finds a `<!-- TODO -->` comment there to
  classify. The blocklist guard stays in the test suite: it is the only protection left
  for every OTHER hand-written restatement of a token-backed figure (§8's "more panels"
  paragraph states the same two shares in prose today), and its own docstring says so.
- **Caching and determinism.** Every prose block's accepted fragment is cached under
  `private/report_cache/`, keyed by a hash of the block id, a prompt-version constant, its
  exact scoped token values, its own TODO text, the provider, and the model id. Re-running
  with nothing changed reuses every cache entry (zero new API calls, byte-identical
  output); changing one artifact value changes the resolved token(s) it feeds and
  invalidates only the block(s) whose scope named it; both are asserted by call-count in
  `test_generate_report.py`.
- **Provenance override.** `report_tokens.py` builds `PROVENANCE_STATEMENT` from four
  required true-or-false answers in the `provenance` block of `private/household.yaml`
  (`ai_assisted`, `independent_review_performed`, `adversarial_review_performed`,
  `reworked_after_review`) and two optional scope answers (`ai_assisted_in_part`,
  `review_covered_part_only`), which narrow a claim to "parts of" the outputs or "Part of"
  the data, methods and conclusions. An absent optional answer counts as false. The token
  refuses any answer that is not a YAML boolean, a re-work or a part-scope review claimed
  with no review, and `ai_assisted_in_part` beside `ai_assisted: true`. The answers are household data, which is why
  `_is_household_sourced` deliberately excludes the token from the `household_token`
  egress label: this module replaces the statement, so re-resolving it against
  `household.yaml` would check a value that never travels. `resolve_tokens_with_gaps()`
  does not resolve the token at all (`PROVENANCE_OVERRIDDEN`), because a run of this
  script is a new page and no household answer about an earlier page describes it.
  `apply_provenance_overrides()` then writes `GENERATED_PROVENANCE_STATEMENT` for this
  module's output only: a fixed, digit-free sentence that names no provider and no model
  and says that no independent or adversarial review of this specific run has been
  performed. The provider and model of the run stay in the private run manifest. The
  statement is never overridable (`--human-answers` cannot touch it), because a script
  cannot check that a review happened and must never assert one it did not perform.
  `test_generate_report.py` asserts that the generated file never claims a review or a
  re-work.
- **Whole-page claim refusal.** The controlled statement is the only place where a
  generated page may say how it was produced. `find_provenance_claims()` splits text into
  sentences and refuses three shapes: a review claim, a production claim, and a named tool,
  vendor or model. Both voices count: "audited by an outside firm" and "A second analyst
  audited this report." are the same claim. Sentences about the data ("the audited year",
  "cross-checked by charger telemetry") pass. The check runs twice. `find_fragment_violations()`
  applies it to each prose fragment, where the single retry can still correct the text.
  `provenance_claim_failures()` applies it to the reader-visible text of the finished page
  (comments, scripts and styles removed), so it also sees a token value, a table cell and a
  `--human-answers` entry, which skip the fragment guard. That check needs the controlled
  statement to stand on the page exactly once, removes it, and refuses any claim in the
  rest. A failure has kind `provenance-claim`. The run records the failure in the
  private run manifest (it writes the manifest before the check and again with the failure),
  promotes no page, and the earlier `index.generated.html` stays in place.
- **Human-in-the-loop completion and final write.** `human`-classified blocks, and the
  three `KNOWN_GAPS` tokens (`report_tokens.py`) that appear in live template markup
  outside any `TODO` comment, are filled only from a caller-supplied `--human-answers`
  JSON file of literal, operator-researched text. If any block or gap token is left
  unresolved, no page is written: the run records each failure in the private run manifest,
  reports exactly what is missing and exits
  non-zero. On success, the fully spliced document (including the `<script>` block's
  `const D` chart-data placeholders, filled mechanically from the same artifacts
  `test_report_consistency.py` already checks `index.html`'s hand-written arrays against)
  is staged to a temp file, stamped (§5.1), and measured by the whole-page prose-rhythm
  gate (`prose_rhythm.check()`, §5.3) over the same three tiers `prose_rhythm.py --strict`
  holds the committed page to. `prose_lint.py` sees one fragment at a time; the em-dash and
  tail limits are rates over a tier, so a run whose every fragment cleared the fragment gate
  can still assemble a page that breaks them (issue #263). A page that breaks any limit is
  not promoted: the run records one failure of kind `prose-rhythm` per violating tier in the
  manifest, carrying the gate's own violation list and offender snippets, and exits
  non-zero, so the previous `index.generated.html` survives intact. Otherwise the staged
  file is handed to `analysis/publish.py`'s `promote_set()` as
  `index.generated.html`, the same crash-consistent, single-writer promotion
  `battery_plan_matrix.py` and its siblings use for `data/*.json`. `index.html` is never
  written to; `test_generate_report.py` proves this by running a full generation into a
  directory holding a copy of the real `index.html` and asserting it comes out
  byte-unchanged.

---

## 9. Bill PDF parsing (`analysis/parse_bills.py`)

Added 2026-07-27, when the bill corpus was extended from 12 to 25 statements per fuel.
It also closes a `CLAUDE.md` §9 gap: `electric_bill_summary.csv` and `gas_bill_summary.csv` had been
produced by an in-session pdfplumber extraction with no committed script.

**Inputs** (gitignored):
`private/1-raw-data/electric-bills/sdge_electric_<statement-date>.pdf` and
`.../gas-bills/sdge_gas_<statement-date>.pdf`. Filenames carry the statement date; billing
periods are read from the PDF text, never inferred from the filename.

**Outputs** (committed, de-identified):

| File | Contents |
|---|---|
| `data/bill_periods_electric.csv` | one row per electric billing period: `statement_date, period, days, generation_provider, net_kwh, gross_kwh, sdge_delivery, cca_generation, current_charges, base_services_charge` |
| `data/bill_periods_gas.csv` | one row per gas period: `statement_date, period, period_end_month, therms, total_gas_service, billed_amount, baseline_rate, nonbaseline_rate, baseline_allowance_therms, gas_energy_charge_rate, other_fees_rate` — `baseline_rate`/`nonbaseline_rate`/`gas_energy_charge_rate` are each a day-weighted blend across however many rate segments the period has (issue #98; see `bill_gas_detail.csv` below for the segment-level detail this collapses); `other_fees_rate` (Public Purpose Programs + State Regulatory Fee combined, issue #98) is a therm-weighted blend instead, since that charge type splits by therm count on a mid-period rate change and not by days |
| `data/bill_tou_detail.csv` | long format: `statement_date, period, section (delivery/generation), season, tou_period, kwh, rate_per_kwh` — the rates as printed on each bill |
| `data/bill_gas_detail.csv` | long format (issue #98): `statement_date, period, charge_type (gas_service/gas_energy/other_fees), segment, segment_days, segment_therms, baseline_rate, nonbaseline_rate, energy_rate, other_fees_rate` — one row per rate segment for each gas charge type. "Gas Service" (the tiered baseline/non-baseline rate) and "Gas Energy Charge" (a flat, untiered $/therm charge on every therm) split by day on a mid-period rate change; "other_fees" (Public Purpose Programs + State Regulatory Fee combined, issue #98) is also flat and untiered but splits by therm count instead. All three charge types have independent segment counts within one period, so `charge_type` is the discriminator and only the columns relevant to it are populated. This is what a true marginal-tier gas rebilling needs and `bill_periods_gas.csv`'s blended columns cannot provide — see `heat_pump_conversion.py`'s `gas_savings_by_period()` for the reference consumer |
| `data/electric_bill_summary.csv`, `data/gas_bill_summary.csv` | regenerated in their original schemas |
| `data/bill_corpus_boundary.json` | where the electric corpus stops and why: `rule`, the `export` that defines the boundary (path, statement count, span), `statements_parsed`/`statements_published`, the published statement and period spans, `excluded_statements` (each with its periods, billed days, calendar span, `reason` and `exclusion_ends_when`), and `window_coverage` (window read from `data/behavior_rebuild.json`, days covered, days missing, the missing date ranges, and how many of those days the excluded statements would supply), and `gas_corpus`: the boundary is electric-only, so this block says what governs the gas artifacts instead: `restricted_by_this_boundary` (always false) with `what_governs_it_instead` (the export's rows are electric statements, so applying the rule to gas would exclude gas bills on evidence that was never about them), `statements_published`, `published_period_span`, the overlap with the electric exclusions counted in days (`days_published_inside_an_excluded_electric_period`, `periods_inside_an_excluded_electric_period` — see issue #159), and the `summary_statements_presence_check` sub-record of what `_validate()`'s check 1 did for gas on this run: `list`, `applied` (true, false, or null when no gas corpus was parsed), `statements_listed`, `statements_listed_and_present`, plus `statements_published_the_list_does_not_name` when it ran (published gas statements the list never names are covered by no completeness check, whether they fall past its last date or sit inside its span) or `check_is_applied_when` when it did not, and a `what_it_means` sentence in every state. A fork's corpus shares none of the pinned dates, so check 1 skips and this block records the gas corpus's completeness as unverified, with no claim of a guard that never ran; electric carries no equivalent field and needs none, its completeness being established positively by the export above. Written on every run: an empty `excluded_statements` list is the positive record that the export covered the whole corpus, except on a run with no export staged, which adds a `boundary_not_derived` block: `export_looked_for` (the path searched), `reason` (the rule had nothing to derive the boundary from, so the empty list records that nothing was excluded and says nothing about whether anything needed to be), `consequence` (every parsed statement was published unchecked, so neither a statement the export does not cover nor an export row with no PDF here could be detected), and `boundary_is_derived_when` (the export is staged at that path and the parser re-run; no cutoff date is stored anywhere, so nothing has to be edited when it arrives). The key exists only on those runs, so a repository with an export staged serialises without it |

**The corpus boundary.** A statement is inside the reconcilable corpus if and only if
SDG&E's billing-history export
(`private/1-raw-data/electric_billing_history_2024-2026.csv`) also carries a row for it:
the export reconciliation in `bill_decomposition.py` cannot cover a statement the export
does not carry, so publishing one would claim coverage the export does not corroborate.
The boundary is derived from the export on every run and no cutoff date is stored: staging
an export that covers the statement publishes it again with nothing to edit or remember (a
re-pull does that for a statement newer than the export; one older needs an export
reaching further back, since the export is a rolling window), where a hardcoded date would
go on truncating the corpus until somebody found it. The restriction is never silent
(CLAUDE.md §1: coverage is counted in days, not files): `parse_bills.py` prints the
excluded statements, the reason, the remedy and the day-coverage shortfall, and
`bill_corpus_boundary.json` records the same facts alongside the artifacts it describes.
`bill_decomposition.py` derives the same boundary from the same export, so the two cannot
drift, and cross-checks the recorded boundary against it whenever the artifact is present,
refusing a record that still names a statement the export has since caught up with.

The asymmetry is deliberate. A PDF the export does not cover can be handled by narrowing
what is published. An export row with no PDF cannot: it is positive evidence of a
statement this parser has never read, i.e. a corpus missing a bill it would claim to
reconcile, so it fails the run closed. So do an export hole in the middle of the corpus
(excluding it would punch a gap into an otherwise contiguous series) and an export sharing
no statement with the corpus at all. With no export staged the boundary is underivable, so
nothing is excluded and both the run's own output and the artifact's
`boundary_not_derived` block say so; a console notice does not survive into the committed
evidence, and a reader of the artifact must not be able to mistake "not checked" for
"checked, nothing excluded". `test_parse_bills.py` covers all six shapes, including the
pair that proves the boundary is derived: the same corpus and the same statement, excluded
under an export that omits it and published under one that covers it.

**Reproduction gate.** The script rewrites the two legacy summaries from the same parse.
`gas_bill_summary.csv` regenerates byte-identically to the version committed before the
script existed, and `electric_bill_summary.csv` reproduces 12 of its 13 rows exactly. The
regeneration command in `CLAUDE.md` runs the parser and diffs all six artifacts.

**One correction the gate surfaced.** The thirteenth row differed: the original in-session
extraction recorded `gross_kwh` = 1,344 for the `10/1/25 - 10/27/25` period, but the
statement prints 1,904 twice, once as "Non Bypassable Charges Usage" and again as the kWh
basis of the Wildfire Fund Charge. The committed artifact was wrong and is corrected here.
The error was inert: no analysis script reads this file (it is reference evidence for
§10), and the value appears in no published figure. Net kWh, all charge columns, the
365-day coverage, and the $3,282.22 annual total are unchanged.

**Parsing decisions that matter.**
- *Periods, not files* (§1). One statement can hold two billing periods when a rate change
  splits it: the Oct 2025 statement yields `9/26/25 - 9/30/25` and `10/1/25 - 10/27/25`.
  31 electric periods come from 30 statements. Duplicate periods raise `SystemExit`.
- *Bill quantities.* `net_kwh` is the bill's "Total Usage"; the legacy field `gross_kwh`
  holds its "Non Bypassable Charges Usage" (987 net vs 1,934 NBC kWh on the Jun 2026 period).
  The field name does not establish whether the utility nets directional channels within
  each metered interval. This evidence rules out monthly net usage as the NBC base;
  see the [NBC clarification](#nbc-meter-interval-clarification).
- *Generation provider changes mid-corpus.* Through the 11/26/24 - 12/26/24 period the
  account was on SDG&E bundled generation with no CCA pages, so generation is inside
  `sdge_delivery` and `cca_generation` is 0. From 12/27/24 - 1/27/25 onward CEA bills
  generation separately. `generation_provider` records which, because the columns mean
  different things across that boundary.
- *Printed-number quirks.* Negative quantities use U+2212 MINUS SIGN, and rates omit the
  leading zero (`$.04013`). The number pattern accepts both.
- *Two-column extraction.* `extract_text()` interleaves right-column charge lines between a
  TOU block's "kWh used" and "Rate/kWh" rows, and the phrase "kWh used" also appears in the
  usage graphic and the glossary. TOU rows are therefore anchored on the
  `<SEASON> USAGE On-Peak` headers and read within a bounded window.
- *Rate segments inside a period.* When a tariff change lands mid-cycle the bill splits
  the period into segments ("3 Days Charge ...", then "26 Days Charge ..."), each with its
  own $/kWh for the same season. Those segments are kept as separate rows, keyed by
  `segment` with the segment's `segment_days`, because collapsing them would discard the
  per-bill evidence of a rate vintage change.
- *Fail closed, corpus-wide.* Per-period checks are not enough: a statement that is absent
  or misnamed simply would not appear, so the artifacts would be rewritten a few periods
  short with no error. Before anything is written the script requires every statement the
  committed summaries are built from, rejects duplicate periods, requires each fuel's
  periods to tile its window exactly (one day between a period's inclusive end and the
  next period's start; more is a missing statement, less is an overlap that would
  double-count days, usage and dollars, and overlapping period strings are distinct so the
  duplicate check cannot see them), requires TOU rows for every period with unique
  `period/section/season/segment/tou_period` keys, and reconciles delivery TOU kWh against
  each period's net usage.
- *Transactional publication.* The six artifacts are one evidence set. Each is staged to a
  `.tmp` and swapped in only after every validation passes; if any swap fails, the ones
  already swapped are restored from backups, so a failed run leaves the committed set
  exactly as it was. Each rollback is attempted independently, so one failure cannot abort
  the rest, and the backups are deleted only once the set is known consistent (all
  published, or all restored). If a restore itself fails the surviving `.bak` files are
  left on disk on purpose and the error names every stale artifact and where its previous
  contents are; deleting them would turn a partial publication into unrecoverable evidence
  loss. Because those `.bak` files are then the only copy, the function refuses to run at
  all while any of them exists: a retry would back the stale artifact up over its own
  recovery copy and destroy the previous evidence for good. Recovery is a deliberate
  manual step.
- *Serialized across processes.* That leftover-backup check is a check-then-act, and every
  run would otherwise stage through identically-named files, so two concurrent runs could
  consume or delete each other's staging and backup files. Publication therefore holds an
  exclusive `flock` on `data/.parse_bills.lock` across the whole publish/rollback/cleanup
  sequence, and stages through pid-qualified temp paths. Measured before the lock existed:
  two simultaneous publishers corrupted the artifact set in 11 of 15 runs, several times
  leaving a mix of both runs' output while one reported success; with the lock, 0 of 15.

**Negative tests** (`analysis/test_parse_bills.py`, run with the venv python). Each builds
a throwaway repo from the real corpus, breaks one thing, and asserts the parser exits
non-zero *and* leaves the artifacts untouched: a missing summary statement, an electric
statement missing from the middle of the window, a gas statement missing from the middle
of its window (the fuels bill on different cycles, so each needs its own continuity
check), and TOU headers that stop matching. Three further cases drive the publication step
directly: a writer that fails before any swap, an `os.replace` that fails part-way through
the swaps (asserting every published file is restored), one that fails during the restore
too (asserting the backups survive and the error explains manual recovery), and a retry
after that failure (asserting it refuses and leaves the recovery copies byte-intact). Two
cases cover concurrency (one publishing while the lock is held, and two simultaneous
processes asserting that the set ends internally consistent with nothing left behind), and
two feed `_validate` overlapping electric and gas periods. Thirteen cases in total. Only
the five corpus-dependent ones skip when the gitignored PDFs are absent; the eight
covering publication, rollback and concurrency use temp files or the committed `data/`
artifacts and therefore run in a clean checkout and in CI (`.github/workflows/tests.yml`);
skipping the whole suite would have let a broken lock pass the documented command with
exit code 0.

**Corpus-consistency gate (`analysis/test_corpus_consistency.py`).** `parse_bills.py`
rewrites the bill artifacts; other generators and hand-edited sentences describe the same
corpus. A refresh that stops after the parser leaves the bill artifacts on the new corpus
and the rest of the publication on the old one. This suite makes that state fail. Its
authority is the manifest `data/bill_corpus_boundary.json` (statements published,
statement-date span, service-period span, and the gas equivalents). The electric period
count comes from `data/bill_periods_electric.csv`, after the suite checks that CSV against
the manifest. The suite derives every expectation from those two files, so a complete
refresh needs no edit to the suite. The suite also checks the manifest against itself:
it ties each count and date to another committed file or to another manifest field (the
export record to the published set, the window-coverage block to
`data/behavior_rebuild.json` and the period CSV, the gas presence check to
`SUMMARY_STATEMENTS_GAS` in `parse_bills.py`).

The suite checks each publication site on its own. Four structures carry that:

- `SITES`: one entry per place in `README.md`, `TECHNICAL.md` or `index.html` that states
  a corpus count or a span date. An entry is an id, a file, a kind, a short anchor
  pattern, and the derived fact that each figure in the anchor must equal. The anchor must
  match exactly once. A reworded or removed sentence loses its anchor and fails under its
  own id; a second sentence with the same figure cannot stand in for it. The kinds have
  separate derivations: `corpus` (the full published corpus, which moves on every
  refresh), `audit` (the fixed annual audit sample from the two bill-summary CSVs, which
  must not move with the corpus), and `subset` (a derived subset with its own artifact).
- `CLAIM_SHAPES`: the wordings that `check_census()` treats as a corpus claim, whatever
  value they carry: a count before "statements", "periods", "bills" or "PDFs" (or a
  hyphenated "-statement", "-period", "-bill"), a day total of 100 or more within 60
  characters of a corpus word, a date-to-date span, and a statement named as an extreme
  of the corpus by usage. The census also searches for each current
  corpus value in any wording. Every hit must be a listed site or an exemption.
- `EXEMPT`: census hits that are not corpus-size or corpus-span claims, each with a
  pattern and a statement of what the figure is. An exemption that matches nothing fails
  the census, so a stale one is removed.
- `check_artifact_strings()`: the same two steps for the note strings inside the corpus
  artifacts (`ARTIFACT_SITES`, `ARTIFACT_EXEMPT`), where a generator can hard-code a count
  that no extent field records. A record that a note names as an extreme of the corpus is
  accepted only at the derived value.

It has 15 cases. Five check the committed tree: the bill artifacts match the manifest;
every whole-corpus artifact records the manifest's extent; every fixed-window artifact
stays inside the corpus; every listed site states its derived value; every listed artifact
string states the corpus. One checks that every corpus-shaped claim in the three prose
files is listed or exempt, and that injected sentences, some with a wrong figure, are each
reported in each file. One checks that every script that reads a bill artifact is
classified, so a new consumer cannot join the corpus unchecked. The other eight are
negative cases on synthetic trees or generated mutations, and each fails when the checker
stays silent:

- a refresh of the bill artifacts alone is reported at every downstream extent and at
  every listed site and artifact string whose figure moved, and at no fixed-audit site;
- a manifest that the bill CSVs do not match is reported;
- each listed site reports a moved value, a reworded sentence, both at once, a removed
  sentence and a duplicated anchor;
- the reworded count sentence that an earlier form of the suite accepted (a changed
  count with "billing" added before the noun) is reported by its listed site and by the
  census;
- each count and date of the manifest is reported when it alone moves by one;
- every extent that an artifact check reads is reported when it alone moves;
- each listed artifact string reports its mutations, and a wrong count injected into each
  artifact is reported;
- a reworded corpus sentence, an artifact that dropped its extent field, a missing
  artifact, a missing audit summary and an artifact that is no longer JSON each fail
  closed under their own id.

Stated limits. A new sentence in a wording outside `CLAIM_SHAPES` is invisible: a bare
"all N" with no statement, period, bill or PDF noun is not a census shape, nor is a
singular noun, a day total under 100 or with no corpus word nearby, or a number above
twenty written as a word. Listed sites of those shapes are checked; only an unlisted new
one is missed. An exemption says that a figure is a different quantity; it does not
derive that figure. Whether an anchor is attached to the right fact is a reading made
once, when the entry is written. Prose outside the three files and strings in artifacts
outside `ARTIFACT_STRING_FILES` are not read.

The suite reads tracked files only and runs in CI. Every expectation is derived from the
manifest and the bill CSVs. When a listed sentence is reworded, update that entry's anchor
in the same change; a new corpus-shaped sentence needs a `SITES` or `EXEMPT` entry. Never
change an expected value to make a sentence pass.

**Current corpus.** 31 electric periods spanning 915 continuous days with no
gaps between consecutive periods; the 13 periods of the report's audited year sum to 365
days and $3,282.22, matching §10; delivery TOU kWh ties to `net_kwh` in all 31 periods.

**Privacy.** The PDFs carry name, service address, account and meter numbers, and the CCA
service-delivery-point id; none are extracted. How the household pays its bills (arrangements, schedules,
balances owed) is private-tier and never emitted.

## 10. Year-over-year bill decomposition (`analysis/bill_decomposition.py`)

Added for issue #3. Separates the change between two comparable early-summer billing
periods, `5/25/24 - 6/25/24` (32 days, bundled, net 346 kWh, $48.25) and
`5/29/26 - 6/26/26` (29 days, CCA, net 987 kWh, $398.56), into price, quantity, TOU mix
and provider. They are the fixed comparison anchors within the longer corpus; both straddle the 6/1
winter→summer boundary, and one provider break sits between them.

**The cost series is the accrual; the export's column is a payment series.** SDG&E's
billing-history export (`private/1-raw-data/electric_billing_history_2024-2026.csv`)
reports `current_charges` of $0.00 for the 2024 statement and for every statement through
2025-04-02. Under NEM 2.0 the energy component accrues to the annual true-up rather than
being billed monthly, so that column is a payment series. `billing_mode_scan()` reads
every statement before any arithmetic runs and hands each one to `classify_statement()`,
which establishes its mode from its own text or refuses:

* **`Payment Required This Month: No`** must carry one of the two recognised true-up
  deferral sentences
  (`*Payment not required for NEM charges. Your account will true up on …` /
  `Payment is not required at this time. Your account will true-up on …`), which name the
  date the charge is accruing towards. The payment flag alone is not accepted as evidence
  of accrual (a wording change or a real billing-mode change would flip it silently), so a
  statement without one stops the run, named.
* **`Payment Required This Month: Yes`** must prove it is the annual settlement rather than an
  ordinary payable bill. It has to say so (`Net Energy Metering Annual True-Up Bill`, `Your
  account has been settled and all applicable generation credits have been applied.`), it has
  to carry a billing period ending on the true-up date the *preceding* statements printed, and
  its own `True-Up Date:` field has to agree. Any of the four failing stops the run.

Scanning runs in date order so each claimed settlement is matched against the true-up date
that was actually being accrued towards, and that expectation is cleared once a settlement
consumes it. Every count and every sentence in `billing_mode_finding()` is then derived
from the validated rows; nothing is a constant, so the artifact cannot go on asserting
uninterrupted accrual against its own scan. Findings: the mode never changed (28 of the 30
statements accrue and carry their deferral sentence, and the other two, 2024-12-30 and
2026-01-06, are annual settlements, each proved against the true-up date the earlier
statements named), and both compared periods are accruing statements. What changed, on
**2025-05-02**, is presentation: the separate NEM ledger block disappears and the same
accrued charge starts appearing on the Account Summary line the export follows.
`export_reconciliation()` explains every export row as
`period accrual − the part deferred into the NEM ledger + the account-level California Climate Credit`;
all 30 statements reconcile to $0.00.

**Sources, and the CCA authority boundary.** Delivery and the 2024 generation table come
from `data/bill_tou_detail.csv`, cross-checked line by line against the PDF. The
**charged** CCA generation is read from the statement's Community Choice Aggregation page
(`Generation On-Peak Summer 205 kWh X $0.51684`), which is the only place it appears
anywhere in the repository; `parse_bills.py` does not extract it, which is why
`rates_history.cca_generation()` fails closed. The bundled-generation table SDG&E also
prints on a CCA statement is never priced as supply: the statement cancels it to the cent
on the next line (`Electricity Generation Credit -180.46` against $180.46 of table), the
script asserts that cancellation, and the table is used only as the same-date bundled
counterfactual in the provider term.

**A settlement $0 is not a price, and the type makes it unusable as one.** Under NEM 2.0 a
TOU bucket billed as a net export prints `Rate/kWh $.00000` and is charged $0: the export
went to the annual true-up, so no price was charged and none can be read off the
statement. Coercing that to `0.0` and multiplying reconciles perfectly while measuring the
settlement change and printing it as a price. The same defect appeared in three different
published figures here (the per-cell price split, the headline provider figure, and the
price and quantity bounds themselves), so it is closed at the representation rather than
by convention. A cell whose rate is not observable carries a `Settlement` object instead
of a number. Every arithmetic operator on it raises `SettlementNotAPrice` (a `SystemExit`
subclass), and so do `float()`, `int()`, `round()`, `bool()` and the comparisons, which
kills the `rate or 0.0` idiom as well as `q(p₁−p₀)`. `json.dumps` refuses it too, so it
cannot reach the artifact by accident. There are exactly three deliberate readings:
`observed_rate()`, which returns the float or refuses by name (a `Settlement`, a missing
comparison, or a $0 on a cell that *was* an import, where a $0 is a parsing artefact);
`is_observed()`, which tests; and `json_price()`, which renders `null`. Every rate in the
module is constructed by `_effective_rate()` and every dollar counterfactual by
`_counterfactual_usd()`, so there is no path that produces a bare zero.

**Method.** A cell is **priced** when it was billed as a net import in **both** periods,
the only condition under which a rate is observable at both ends (three of six here, the
same set `like_for_like` reports). Per priced cell `c = (season, TOU period)`, with `q`
the net kWh and `p` the *effective billed* rate (charge ÷ net kWh):

| term | formula | computed over |
|---|---|---|
| Laspeyres price / quantity | `Σ q₀(p₁−p₀)` / `Σ p₀(q₁−q₀)` | priced cells |
| Paasche price / quantity | `Σ q₁(p₁−p₀)` / `Σ p₁(q₁−q₀)` | priced cells |
| interaction | `Σ (p₁−p₀)(q₁−q₀)` | priced cells |
| scale / TOU mix (of the Laspeyres quantity term) | `(Q₁−Q₀)Σp₀w₀` / `Q₁Σp₀(w₁−w₀)` | priced cells |
| delivery vintage / supply vintage / provider | `q(d₁−d₀)` / `q(s₁−g₀)` / `q(g₁−s₁)`, `s₁` = the same-date bundled comparison | priced cells |
| netting/settlement | `Σ (current − base)`, the cell's whole dollar change | the other cells |

so the energy change reads

```
energy change = (price + quantity + interaction, over the priced cells)
              +  netting/settlement          (the export-flipped cells, whole)
```

`Q` in the scale/mix split is the **priced cells'** net kWh (952 → 798); the periods' own
totals are 346 and 987. Every `p₀` in it is a rate the 2024 statement charged, so no kWh
is valued at a settlement $0, and none can be, because the arithmetic on a `Settlement`
raises.

**Three presentation decisions, all because balancing algebra is not the same as a true
statement.**

*No index term is computed where no price exists, and the flipped cells' money is carried
outside the index.* On a cell billed as a net export at either end there is no rate to
compare, so there is no price effect, no quantity effect and no vintage or provider term
for it. Giving such a cell's contribution its own name **inside** the price split would
still leave it inside the published price figure (a renamed term is still a term), so it
is taken out instead. Each flipped cell's complete dollar change is a top-level component,
`decomposition.aggregate.netting_settlement`, published undecomposed beside the price and
quantity figures. The price split has three terms and no fourth.
`decomposition.aggregate.scope` names which cells are in which set, and
`priced_cells.reading.covers` repeats it on the figure itself.

*The provider comparison is published twice, because its two halves cover different
scopes.* SDG&E's printed bundled table prices a cell only where that cell was billed as a
net import; on a current net-export cell it prints $0 by deferred settlement, which is a
`Settlement` here, so it cannot be netted against the credit CEA books there. Meanwhile
the CCA-only riders (PCIA, the incremental procurement cost adjustment, the economic
development program credit) and CEA's product adders are charged **once per period on the
period's own kWh** (there is no per-TOU-cell charge), and the statements support no
allocation of them to a cell set; inventing a pro-rata rule and presenting it as evidence
is not an option. Adding whole-period riders to a cell-restricted CEA total therefore
compares two quantity scopes at once. `provider_effect_whole_period()` publishes two
figures instead, each stating what it covers: `energy_only_on_the_common_cells` (CEA's
per-TOU charges against the printed bundled table, over exactly the cells that table
prices: same cells, same kWh, energy only, no riders on either side) and
`whole_period_arrangement` (everything the CCA arrangement charged for supply over the
period against the whole printed table, with the cells the table does not price named
along with the CEA dollars booked on them). A net-export cell carrying a *non-zero*
printed comparison would be an observed bundled export counterfactual, so the function
raises on it.

*No per-year price figure is published.* The index compares two matched endpoints 2.01
years apart with no comparable pair between them, so a compound-equivalent per-year rate
would be a transformation of two points, with no observed annual change behind it.
`price_index` carries `is_total_change_not_a_rate` and `no_annual_rate_path` saying
exactly that, and every percentage it publishes is a total change over the window.

*Price and quantity are published as intervals.* Paasche price ≡ Laspeyres price +
interaction, so quoting the Paasche figure as "the" price effect hands the entire
interaction to price while the note beside it says the interaction is not allocated. The
artifact publishes each effect as the interval between its two readings, whose width is
exactly the interaction term, plus both exact pairings (`reading.exact_pairings`). There
is no bare `price_usd` or `quantity_usd` key, and no figure anywhere in the artifact or
the report is described as the amount price "accounts for".

Everything outside the TOU energy lines is carried as its own named term (fixed charge,
non-bypassable + wildfire, CCA unbundling riders, applied NEM generation credit, taxes,
CEA product adders). A statement line the script does not name breaks the reconciliation
against `bill_periods_electric.current_charges` and the run fails; nothing is absorbed
silently.

**Results.** Observed +$350.31, components +$350.31, residual **$0.00**, on the identity

```
+350.31  =  (−18.68 price + 68.99 quantity + 34.16 interaction)   priced cells, +84.47
          +   94.46                                               netting/settlement
          +  171.38                                               non-energy bridge
```

TOU energy is +$178.93 of that: **+$84.47 over the three priced cells** (summer on-peak,
summer super-off-peak, winter super-off-peak; imports in both periods) and **+$94.46 of
netting/settlement** over the three that flipped (summer off-peak, winter on-peak, winter
off-peak). Across the priced cells the two exact pairings read base-weighted price −$18.68
with current-weighted quantity +$103.15, and current-weighted price +$15.48 with
base-weighted quantity +$68.99; each sums to $84.47, and the **$34.16** width of each
interval is the interaction term. Splitting the base-weighted quantity term: scale
−$20.77, TOU mix +$89.76, on the priced cells' 952 → 798 net kWh. The largest single line
in the whole comparison is the **applied NEM generation credit, +$123.33**: the 2024
statement applied $128.39 of credit against a $128.39 energy charge, cancelling it exactly
and leaving the bill equal to its fixed and non-bypassable block; the 2026 statement
applied $5.06.

The provider comparison, both scopes: **energy only over the five cells the printed
bundled table prices**, CEA $170.59 against $180.46 of bundled SDG&E supply, **−$9.87
(−5.5%)**; and the **whole-period arrangement**, CEA's per-TOU charges on all six cells
plus its product adders plus the CCA-only riders, $197.97 against the same $180.46,
**+$17.51 (+9.7%)**. The gap between the two scopes is the winter off-peak cell, a net
export in 2026, where CEA booked **−$2.25** and the bundled table prints nothing because
the export settled at the annual true-up. The per-cell price split, on 2026 weights, is
−$0.63 delivery vintage / +$25.11 supply vintage / −$9.00 provider over the three priced
cells (−$10.81 / +$16.49 / −$24.36 on 2024 weights); those three terms are the whole of
the priced cells' price effect and there is no fourth. On the same three cells the
fixed-weight price index is −14.6% (Laspeyres) / +7.8% (Paasche) / −4.0% (Fisher) over
2.01 years, with super-off-peak delivery −35.1%, on-peak delivery +14.2% and SDG&E bundled
generation +20.6% to +21.1%. A blended $/kWh over the same cells would read +97.8%, almost
all of it mix.

**Output** `data/bill_decomposition.json`, written atomically; run twice → byte-identical.
Registered in `test_scripts_runnable.py` under `NEEDS_PRIVATE_ARCHIVE` (it needs the PDFs), so
the §9 byte-for-byte gate covers it locally.

**Tests** `analysis/test_bill_decomposition.py`, 30 cases. Twenty-nine run in a clean checkout
against the committed artifact and the committed bill artifacts; only the regeneration case
needs the private archive, and it skips with the reason named. The synthetic fixtures build
their cells through the generator's own rate constructors, so an export cell in a fixture
carries a `Settlement` exactly as a real one does.

*The type-level rule.* `case_a_settlement_non_price_refuses_every_arithmetic_use` walks
twenty arithmetic, coercion and comparison routes on a `Settlement` (including `s or 0.0`,
which is how the coercion used to happen) and asserts each raises naming the cell and the
rate, that `observed_rate()` refuses it, that `json_price()` renders `null`, and that
`json.dumps` cannot emit it. `case_an_import_cell_priced_at_zero_is_refused_as_a_tariff`
drives the other side: an import-in-both cell whose base delivery, base supply or
same-date comparison rate is $0, or is a `Settlement`, is refused.

*Scope of the published figures.* `case_the_published_index_covers_only_the_priced_cells`
asserts every aggregate (both price readings, both quantity readings, the interaction, the
scale/mix split and all six vintage/provider terms) equals the sum over the priced rows
and nothing else, that the price split has exactly three keys with no `netting_regime_usd`
among them, that the quantity split's kWh totals are the priced cells' rather than the
periods', and that the split's dollars are the same dollars `like_for_like` publishes.
`case_the_energy_change_is_priced_cells_plus_settlement` asserts each flipped cell's
complete change is carried as the top-level component, that both exact pairings close on
the priced cells' change with nothing left over for it, and that the report states it
separately. `case_a_flipped_cell_is_outside_every_index_term` drives the same rule from a
synthetic pair where the exporting cell would otherwise have produced a large spurious
supply vintage, and asserts its row publishes no index key at all.
`case_the_decomposition_is_per_cell_not_only_aggregate` asserts a settlement row carries
no index term (neither a zero nor a null) and
`case_the_quantity_split_prices_no_kwh_at_a_settlement_zero` asserts the scale/mix split
now values every kWh at an observed tariff and that the disclosure it used to need is
gone.

*The two provider scopes.* `case_the_provider_comparison_publishes_two_scopes` asserts
both readings exist and state what they cover, that the energy-only one is cell-matched on
both sides with the riders and adders nowhere in it, that the whole-period one carries the
ledger's own rider and adder lines and names the export cell as the scope gap with its
dollar size, that the two differ, and that `index.html` quotes both and no longer carries
the retired mixed-scope figure.
`case_a_current_export_cell_cannot_enter_the_provider_comparison` drives the exclusion
synthetically: the export cell's row carries `null` on the bundled side (never a $0), its
−$2.00 appears only inside the whole-period CCA total, a cell with no counterfactual is
refused, a period with no current import cell is refused, and an export cell carrying a
*non-zero* printed comparison raises instead of being dropped.

*The billing mode.* `case_an_accruing_statement_needs_its_deferral_sentence` feeds
synthetic statement text with `Payment Required This Month: No` and no deferral sentence
and asserts the run stops by name, accepts both printed wordings, and checks every
accruing statement in the corpus carries one.
`case_a_payable_statement_must_prove_it_is_the_annual_settlement` drives four refusals (a
payable statement that never says it is a settlement, one with no earlier true-up date to
close, one whose period does not end on that date, and one whose own `True-Up Date:` field
disagrees), then asserts the valid case records what proved it and that both committed
settlements carry the matching quotes, period end and printed date.
`case_the_billing_mode_counts_come_from_the_validated_rows` asserts every published count
and the prose itself are derived from the scan, and that the retired hard-coded "the two
annual settlement statements" is gone.

*The identities and the reading.* Three synthetic fixtures pin what the identities are
supposed to do (price-only and quantity-only movement collapse the two readings; the
interaction term equals the spread when both move), one feeds a cell whose dollars
contradict its rate and asserts the identity check refuses it, one removes a cell's
same-date comparison rate and asserts the split is refused, and
`case_the_published_reading_allocates_none_of_the_interaction` asserts the published
intervals are exactly the two readings, that their width equals the interaction, that no
bare `price_usd`/`quantity_usd` key exists, that the reading names the cells it covers,
and that `index.html` carries both bounds, states no point attribution, and carries none
of the retired all-cell figures.

## 11. Intake privacy tiers: what may appear in a committed artifact

Every intake field in [`DATA-SOURCES-CHEATSHEET.md`](DATA-SOURCES-CHEATSHEET.md) carries one
of three tiers, and the tier decides where the answer may go:

| tier | may appear in `index.html`, `data/`, `analysis/`, `README.md`, commit messages | where it lives |
|---|---|---|
| `public-ok` | yes | `private/household.yaml`, and in artifacts as needed |
| `private-only` | never | `private/household.yaml` only (gitignored) |
| `secret` | never | a gitignored `.env` only — never `household.yaml` |

`CLAUDE.md` §4 states the rule as binding. This section records where the boundary actually
sits, why it sits there, and what a reader should not expect the enforcement to catch.

### 11.1 What enforces it

- **The pre-commit gate**, which runs two scans over the staged content and refuses to
  commit if either cannot run. `git config core.hooksPath .githooks` turns on a `gitleaks`
  run over staged changes, chaining the committed generic rules (`.gitleaks.toml`) with
  the local-only person-specific rules (`private/pii-rules.toml`, gitignored, never
  committed; it contains the values it guards). CI re-scans full history on every push
  with the committed rules only, so the local hook is the real gate for anything
  person-specific. The hook then runs `analysis/privacy_tiers.py --staged`, which is the
  same tier scan the suites run, restricted to the blobs this commit would add or change,
  read out of the index (the working tree can differ). Before it scans anything it checks
  that every tiered field still resolves to a locatable subject and refuses if one does
  not (§11.6): a rule pointed at nothing reports every tree as clean. It then blocks on a
  hit, naming the field id, the yaml path and the file and never the value. A hit inside a
  file's own declared literal is excused only where the same file already declared that
  literal in the baseline this change is measured against (§11.5), which needs no
  configuration and no committed count, so the hook behaves the same way in a fork with
  somebody else's intake in it. Where `private/household.yaml` is absent (somebody else's
  clone) the value half cannot run: the hook says so in terms and allows the commit,
  because refusing would make the repo uncommittable for everyone but its owner, and the
  key/path rules of §11.5 and the resolver check both still run. Cost on this tree: about
  0.30 s end to end for an ordinary commit, gitleaks included, and about 1.0 s for the
  scan over all 107 files. The baseline costs nothing until a coincidence exists: the blob
  is fetched only for a file whose own literals hold a private answer, which on an
  ordinary commit is none of them; a commit that re-stages all three files where this tree
  does coincide pays 0.15 s more.
- **The commit-msg gate.** The tier table above puts commit messages inside the boundary,
  and a pre-commit hook cannot see one: it runs before the message exists.
  `.githooks/commit-msg` runs `analysis/privacy_tiers.py --message` over the proposed
  message with the same locally resolved needles, blocks on a hit naming the field id and
  never the value, and fails closed: a scanner that cannot run refuses the commit. It
  follows the hook beside it in every other respect: the same interpreter search, the same
  exit codes, and the same "say so and allow" where `private/household.yaml` is absent.
  `core.hooksPath` already points at `.githooks`, so the file needs no separate enabling
  step. Cost: about 0.17 s end to end.
- **A tier scan over one artifact.** `analysis/test_service_headroom.py` parses the
  cheatsheet's field blocks, reads the matching values out of `private/household.yaml`,
  and fails if any `private-only` value turns up in `data/service_headroom.json`, as a
  value or anywhere in its prose. It is the case that would have caught the meter class,
  which had reached the artifact quoted inside a provenance sentence. It refuses to pass
  when its needle universe comes back empty, so a broken resolver reads as a broken scan.
- **The id → path contract**, in the cheatsheet under "The `id` → `private/household.yaml`
  path contract". A tier is attached to a field id; the value sits at a yaml path; anything
  enforcing the tiers has to resolve one to the other, and a resolver that quietly finds
  nothing reports every field clean. The contract fixes the resolution order, lists every id
  whose path cannot be derived, declares the ids that store no yaml value at all, and
  requires a gate to distinguish *checked* from *unchecked* in what it prints.

- **A repo-wide tier gate.** `analysis/test_privacy_tiers.py` runs the same scan over every
  tracked file `git ls-files` reports, minus `private/`. It matters that the scope is the
  tracked tree rather than `data/`: of the eleven places the install figure had reached, six
  were in `index.html` and this file, neither of which has a generator, so a gate scoped to
  generator output would have caught fewer than half of them. The suite also fails on an
  intake key with no cheatsheet block, because a field with no tier contributes no needle and
  is invisible to the scan by construction.
- **What CI can and cannot be.** `private/household.yaml` is gitignored, so no runner
  holds a household answer, and shipping one there would be the disclosure this whole
  section exists to prevent. The two cases that need real values (the repo-wide value scan
  and the reverse gate that every intake key is tiered) therefore skip on a runner. They
  skip loudly: the suite prints a banner naming each skipped case and the reason, and the
  workflow step is named for what it actually covers, so a green check cannot be read as
  real-value coverage. Everything else runs there in full, including both halves of the
  §11.5 key/path rule, which need no private data. The real-value scan runs on every
  commit in the pre-commit hook, which is what `CLAUDE.md` §4 means by the local hook
  being the real gate.

### 11.2 Two fields re-tiered to `public-ok` (issue #38)

**`solar.install_invoice_usd`** — the total installed price of the array, read off the
install invoice. It was tagged `private-only` while its value was committed in
`data/lifetime_payback.json`, in this file, and in five places in the published report. The
tier was re-examined rather than the value removed, and it moved to `public-ok`:

- The repo publishes the array's kW DC, module count, inverter model and count, the PTO date
  to the day, the climate zone, the rate plan, the NEM vintage, a year of 15-minute metered
  consumption and twelve months of billed dollars. An install price for a residential array
  is a market fact about a transaction next to that, and it is attached to no name, address,
  account number, meter number or coordinate.
- It is reconstructible to within about $5 from figures published in the same artifact.
  The crossover fractions and the cumulative-value series in `data/lifetime_payback.json`
  bracket it directly, so deleting the key would have removed the label and left the
  number.
- Keeping it private would have meant removing the lifetime-payback audit trail, and
  `CLAUDE.md` §9 requires a committed script that reproduces every headline figure. The
  invoice is the denominator of the payback headline.

The invoice document stays `private-only`: it carries the name, the address and the
account details that the price does not.

**`solar.install_paid_date`** — its year-month is the `pto_date`'s year-month, and
`pto_date` is `public-ok` and published to the day. Holding the paid month private while
publishing the interconnection day was an inconsistency. `analysis/lifetime_payback.py`
prints it in its run header and computes nothing from it.

Neither re-tiering changed a published figure. Nothing was added to any artifact and nothing
was removed from one; what changed is that the artifacts and the tiers now say the same
thing.

**`solar.itc_claimed` stayed `private-only`.** It describes the household's tax return and
nothing about the array, and no artifact needs it: `lifetime_payback.py` publishes both
the gross and the net-of-ITC crossover as scenarios, so a `null` answer costs nothing.

### 11.3 The panel fields (issue #6)

Section E3 of the cheatsheet is tiered field by field, and the split is between a rating
and an identity:

- **`public-ok`: the bare equipment ratings** — service amps, busbar amps, meter-socket
  continuous amps, assembly kA, space and circuit counts, backfeed breaker amps, and which
  end of the busbar a breaker sits on. Each comes from a short list of standard values that
  millions of dwellings share, and the published headroom and NEC 705.12(B)(3)(2) verdicts
  cannot be audited without them.
- **`private-only`: the identifying detail** — catalog numbers for the main breaker and the
  enclosure, the breaker family, the enclosure description, the meter class, and the whole
  circuit schedule, whose `device` markings and door-legend `label`s describe the inside of
  one particular house.
- **One derived exception**, admitted deliberately: the ampere rating of the branch
  overcurrent device serving the existing air conditioning, published as
  `noncoincident_loads.existing_ac_ocpd_a`. It is a standard NEC 240.6(A) ampere size, and
  the rule depends on it: the NEC 220.60 noncoincident credit bound is 125% of it. The label
  that selected it, and the words searched for, stay private.

Issue #38 tiered the three panel keys that had no field block, on the same principle.
`panel.tandem_density` is `public-ok`: it summarises the schedule more coarsely than
`data/service_headroom.json` already does, since the artifact publishes the exact
`twin_density_devices` count derived from the same list. `panel.schedule_confidence` and
`panel.no_dryer_or_water_heater_circuit` are `private-only`: both are read off the door
legend, no script reads either, and the exception above admits a schedule-derived value only
where the rule depends on it and it is a standard rating. The same fact as the second is available
publicly from `appliance_fuels`, which is where an artifact takes it from.

### 11.3a The condenser nameplate field (issue #45)

`panel.existing_ac_nameplate_rla_a` — the existing air conditioner's or heat pump
condenser's own nameplate rated-load amps (RLA), added for the fifth
`heat_pump_replaces_ac` case (a heat pump replacing the existing A/C on its own circuit,
where every other case adds a load). The field holds RLA because MCA (NEC 440.32/440.33)
already carries a 125% margin on the largest motor, and the case applies its own,
independently justified 125% (the NEC 220.87(2) factor) on top of whatever this field
holds; recording MCA would compound two different margins and overstate the credit. It is
`public-ok`, on the principle 11.3 states: it is a bare equipment rating (the same class
of fact as `solar.kw_ac` and `charger.kw`, both already `public-ok`), the rule depends on it
(the case's own noncoincident-credit arithmetic is 125% of it, and AC1/AC2 of the issue
require that arithmetic shown), and a `private-only` tier here would make the credit
unpublishable; the case would have nothing to show. This is a different fact from
`existing_ac_ocpd_a` (11.3's derived exception): that is the branch breaker's rating, read
off the schedule; this is the equipment's own draw, and NEC 440.22(A) (240.6(A) is only
the standard-ampere-rating list) permits a breaker to be sized up to 175-225% of the
equipment's RLA, so the two numbers routinely differ. The case also caps the heat pump MCA
it solves for at `existing_ac_ocpd_a` (the existing breaker's own rating): a solved MCA
above it would need larger branch conductors too, which is no longer "reusing the circuit"
for free, and the cap itself is only an upper bound on the true conductor ampacity, never
a measurement of it (`conductor_ampacity_caveat` names this when it binds). The case fails
closed without the RLA reading: `not_determined`, with no assumed credit and no guessed
`fail` either, since an unbounded real credit could still rescue a case that fails only at
zero credit (CLAUDE.md §0); see `analysis/service_headroom.py`'s
`heat_pump_replacement_case()`.

### 11.4 The monitoring feeds (issue #38)

The `monitoring` list had no field block at all, so none of its keys had a tier and no gate
could see them. Section E4 now tiers them per key, on the line between a capability and an
address:

- **`public-ok`** — `source`, `measures`, `resolution`, `finest_history_interval`,
  `solar_cts_fitted`, `history_depth_verified`, `live_since`, `status`. These are properties
  of a product, or measurements of what it returned when probed. Every owner of the same
  monitor has the same answers.
- **`private-only`** — `url`, `api`, `owned_by`. A monitoring site URL is usually built
  around the system id (`/systems/<id>`, `?sid=<id>`), which is the "utility/solar/PVOutput
  account id" `CLAUDE.md` §4 keeps out of committed artifacts; `api` is an access path into
  one household's account; `owned_by` is a path on the operator's own machine. The list as a
  container is `private-only` for the same reason: publishing it publishes those three.
- **`secret`, and therefore not in `household.yaml` at all** — the credentials themselves.
  `api` records the access method and the names of the `.env` variables. A key, token,
  password or session cookie written into that field is a secret in the wrong file.

A tier here follows what the field can hold, whatever one household's answer happens to
be. `monitoring[].url` is `private-only` even where a particular entry holds a bare
dashboard link with no id in it.

### 11.5 What literal enforcement cannot see

A value scan searches committed files for answers from `private/household.yaml`.
For typed numeric answers that produce a needle, JSON compares complete numeric tokens
by exact `Decimal` value. Equivalent decimal and exponent forms match. A distinct number
containing the same digits does not match.

JSON strings and keys retain substring protection for numeric answers.
Numeric-looking string answers retain their existing
identifier rules. Prose and YAML retain their existing scan rules.

A gate that reports "clean" found no match under these rules. It does not catch these:

- **Reformatting.** A price held as `30000.0` in the intake is `30,000` in prose or `$30k`
  in a chart label. A date held as `2021-04` is `Apr 2021` in a sentence. A scan for the
  intake spelling sees none of those.
- **Rendering in English.** A month name, a spelled-out number, a rounded figure: all
  publish the value without publishing the string.
- **Arithmetic.** A derived figure carries the input without quoting it. The net-of-ITC
  cost in `data/lifetime_payback.json` is 0.70 × the invoice; the crossover fractions and
  the cumulative-value series bracket the invoice to about $5. That is why
  `solar.install_invoice_usd` could not have been kept private by deleting the key; §11.2
  records it as part of that decision.
- **Non-distinctive values.** A boolean is `true`. A one-word enum is `high`. A scan for
  either flags every file in the repo, so a literal check on those fields is worthless in
  both directions. They are not left uncovered: the cheatsheet states a greppable
  substitute (no committed artifact carries a key of that name, and no committed script
  reads that path), and `privacy_tiers.unsearchable_fields()` derives the class it applies
  to from the tiers and the declared field types, so a private-only boolean added later is
  covered without anyone remembering. The two mechanisms are made to partition off one
  constant: `Needle.text_searchable` decides whether the scanner can search for a value in
  unstructured text at all, and both the scanner's skip and this derivation read it, so a
  field cannot look searched to one and unsearchable to the other. The substitute reaches
  structured keys and script reads; it cannot reach the value itself. The sub-floor word
  itself goes on being unsearched in running prose and in a commit message, which is what
  the floor is for: dropping it and searching this household's two sub-floor door legends
  in value position returns four matches on a tree that discloses nothing, in `index.html`
  and in the two service-headroom modules. The derivation is per field, so a field holding
  one searchable answer stays with the value scan and a short answer beside it is reached
  by neither half; pushing it down to the leaf was measured and rejected, since the leaf
  here is `panel.schedule[].label` and banning the key `label` fires on nine committed
  artifacts whose labels are chart series and issue-form fields. `scan_artifact_keys`
  checks JSON and YAML keys at any depth and CSV headers; `scan_script_reads` checks the
  accessor call, a read of a container above the key, and the path written as a bare
  string literal (matched by exact equality, so a docstring that merely mentions the path
  is not a read) and, in the shell and yaml this repo also tracks, the dotted path as a
  whole token outside comments. Markdown and HTML are deliberately not searched for a
  path: several of them have to name one to document this rule. Neither half
  needs a private value, so both run in CI as well as in the hooks.
  `household.example.yaml` is exempt from the key half in writing, in `KEY_RULE_EXEMPT`
  (carrying every intake key is what makes it the schema), and stays subject to every
  value rule.
- **Anything the tracked tree does not hold.** The gate reads `git ls-files` minus
  `private/`, so it sees every committed text file, and nothing else. An image, a PDF, and
  anything not yet added are outside it, covered by the gitleaks hook's patterns and by
  review, a different net with different holes. Commit messages are inside the boundary
  and outside this scan; `.githooks/commit-msg` is what covers them (§11.1).
- **A literal the repository already carried.** A test module and the example template are
  scanned like any other file; there is no file class the scan skips, since an exemption
  for fixtures cannot tell an invented fixture from a pasted answer, which is the
  copy-paste the gate exists to catch. What excuses a hit is the repository's own history:
  a needle found inside a literal the file declares is excused only where the baseline
  version of that same file already declared the same literal, and only as many times as
  the baseline declared it. A literal that was already there was written by somebody who
  did not have these answers; a literal this change introduces or rewords, and that
  matches a private answer, is the paste the gate exists to catch. The baseline is the
  merge base with the trunk, falling back to `HEAD` (so a value pasted in an earlier
  commit on the same branch cannot launder itself into the next commit's excuse), and a
  repository with no commits excuses nothing. Only three file classes declare literals at
  all: a `test_*.py` module, `household.example.yaml`, and the cheatsheet's `question:`
  scalars. Everywhere else (every artifact in `data/`, every line of prose in `index.html`
  and `TECHNICAL.md`, which is where the meter-class leak landed) nothing is eligible and
  nothing is excused for being old.

  A span is the AST node position of a python string, the composer mark of a yaml scalar
  or the cheatsheet's `question:` scalar, so the same value in a comment, a docstring or
  prose still fails; a python string standing alone as a statement is prose rather than a
  fixture literal, so a docstring is never eligible. The comparison is on what the literal
  says rather than on its source bytes, so re-quoting a fixture or moving it to another
  line does not make it new. Nothing about the rule is household-specific. What it
  replaces was a committed table of how many of this household's answers coincided with
  the fixtures in each file. That table held for one house. Anyone following the
  "Reproduce this for your own home" flow in `README.md` has their own labels coinciding a
  different number of times, and every commit they made would have been blocked as a stale
  row until they edited shared scanner code to match their own private answers: hostile,
  and an invitation to write a private figure into a committed file. The baseline rule is
  also strictly stronger: a count cannot see a swap that keeps the total, and it excused
  every further occurrence of a value once one was declared, so a fixture label pasted a
  second time into a sentence that says what it is moved no count. A second occurrence is
  a second span, and it fails. The cost: a private value already committed inside one of
  those three classes' literals before this rule existed goes on being excused, which is
  exactly what the count rule excused too.

The practical consequence: **a literal scan is a floor.** It proves nothing about the
reformatted, rendered, derived and non-distinctive values above. The tier list in the
cheatsheet is the record of what may be published, and a value's tier is a decision, made
once and written down with its reasoning, the way the two decisions in §11.2 are written
down. A gate checks that a decision is being kept where it can see it; it does not make
the decision, and it does not see everywhere.

### 11.6 A tier whose subject cannot be located

The path contract in [`DATA-SOURCES-CHEATSHEET.md`](DATA-SOURCES-CHEATSHEET.md) requires
that anything enforcing the tiers **fail loudly** when a field id resolves to no path and
is not declared path-less. The reason is stated there: a tier whose subject cannot be
located is a broken rule, and a gate that reports it clean is the exact failure the
contract exists to prevent. A mistyped or renamed id resolves to a key the schema has no
room for, so it yields no needle, bans no key and removes itself from the universe the
scan searches, and the scan then reports the tree clean with that field unchecked.

`privacy_tiers.gate()` now makes that check before it scans anything and raises rather
than continuing; `main()` reports it as a block, naming the ids and the paths they derived
to. Resolution is a property of the cheatsheet and the committed `household.example.yaml`
alone, so the check runs identically in CI, in a clone with no private file, and in the
hook, the place CLAUDE.md §4 calls the real gate.

## 12. The irreducible bill (`analysis/irreducible_bill.py`)

Added for issue #7. Every payback the report quotes divides a cost by a change in a
modeled annual balance before settlement. Only one component is owed no matter what the
household buys or does: a per-day fixed charge (Base Services Charge, or the Monthly
Service Fee it replaced). This script states that strict floor in dollars, as a share of
the fixed 12-statement audit of actual bills (service 2025-06-27 to 2026-06-26) and of
each `package_results.json` package's own
modeled balance (`projected_bill_current_rates_yr`). The package denominators are
pre-settlement balances, so those shares are shares of a modeled balance. They are not
shares of the bill that the household pays, which is not determined.

Non-bypassable charges (NBC) from the bills are reported alongside it as a
**separate** figure (real money, currently owed, that cannot be avoided by switching
generation provider or NEM structure) and are not summed into the floor. NBC "cannot be
avoided by switching provider" does not mean its dollar amount is fixed regardless of
usage. NBC depends on the applicable imported-energy base. The canonical NEM-ST model uses positive physical interval net,
while the tariff specifies metered-interval net consumption; see the
[NBC clarification](#nbc-meter-interval-clarification). Under the model's convention, a
purchase that reduces positive physical interval net reduces modeled NBC too; this script's
own `compute_package_gross_imports()` shows it: LOW, MID and HIGH each import less gross
energy than the baseline (−70.5, −267.4 and −192.9 kWh, `gross_import_kwh_vs_baseline`),
and `build_package_floor_fractions()` recomputes a *lower* NBC dollar figure
for all three. Only the fixed charge is invariant under every purchase, by
construction, and that invariance is what a floor requires. The denominators of those
fractions come from `data/package_results.json`, so before dividing, the script checks that
the artifact carries the same EV applicability as this run: its
`packages.LOW.free_fix_scenario` and the numerator's own `free_fix_scenario` must both agree
with the intake flag `behavior_rebuild.EV_ANALYSIS`, in both directions, or the run refuses
and writes nothing (issue #247). That is a flag match, not an identity check: a different
household with the same flag passes it.

**The four-bucket classification.** Every one of the 31 electric periods in
`data/bill_periods_electric.csv` is split into exactly four buckets that sum to
`current_charges` to within the reconciliation tolerance (below). Note that this sum
(`four_bucket_arithmetic_check_pass` in the artifact) is a tautology, not independent
verification: bucket 4 (`netted_energy`) is *defined* as the residual of the other three,
so adding all four back together is algebraically guaranteed to reproduce
`current_charges` regardless of whether buckets 1–3 were extracted from the bill
correctly; it can only ever miss by cent-rounding. It is published only as a coding-error
sanity check. The actual independent verification is the cross-check described next.

| bucket | source | irreducible? |
|---|---|---|
| `fixed_charge` | `bill_periods_electric.fixed_charge_total` — whichever of Base Services Charge or the Monthly Service Fee it replaced that period actually billed | **yes** — accrues per day regardless of usage; this is the only bucket the artifact calls a floor |
| `non_bypassable_gross` | printed "Non-Bypassable Charges" + "Wildfire Fund Charge"; the legacy field name does not determine the metered-interval billing rule | no — real, currently owed, and cannot be avoided by switching generation provider; its amount depends on the tariff's energy base, which a purchase can change |
| `taxes_and_fees` | printed "Total Taxes & Fees on Electric Charges" | no — its two largest components (Franchise Fee Equivalent Surcharge, State Regulatory Fee) are levied on the energy charge or on kWh counted elsewhere, so they shrink roughly in proportion to whatever a purchase reduces |
| `netted_energy` | the residual: `current_charges − fixed_charge − non_bypassable_gross − taxes_and_fees` | no — the bucket a battery, behavior change or bigger panel can most directly touch, though `non_bypassable_gross` also moves under those same purchases |

`STRICTLY_IRREDUCIBLE = fixed_charge`, summed only over the window below; the other three
buckets are excluded by construction. `non_bypassable_gross` is reported alongside it as
its own figure and is not summed in; `combined` (both added together) is kept for
reference and is explicitly not itself called a floor (see below).

**The independent cross-check.** A residual proves nothing by construction: bucket 4 could
silently absorb an extraction error in any of the other three. So `netted_energy` is
checked against a *second*, independently sourced computation per period: the printed
delivery TOU table plus the actual charged supply (the CCA page total on a CCA period, or
the SDG&E generation TOU table on a bundled period) plus the riders that ride on top of
supply (PCIA, the Incremental Procurement Cost Adjustment, the Economic Development
Program Credit, the Applied Generation Credit). On a CCA period SDG&E also prints its own
bundled-generation comparison table plus a matching credit that cancels it to the cent,
checked per period as `generation_credit_cancel_usd` and excluded from the supply term (it
nets to zero by construction; the CCA page total is the actual charge). The two
computations must agree to within **$0.50** (the issue's own stated tolerance, never
widened) on every one of the 31 periods; the worst observed residual is $0.01 in absolute
size (−$0.01 on the 9/26/24 – 10/25/24 period, which the artifact names as
`worst_residual_period`; the same absolute size occurs twice more, later), so the tolerance was never tested
against its own edge.

**Two parsing gaps found while building this.** `bill_decomposition._LINE_PATTERNS`
anchored its per-kWh-rate lines on a literal `x $`, with no allowance for a minus sign
printed *before* the dollar sign; SDG&E prints PCIA that way routinely
(`PCIA 2023 802 kWh x -$.03161 -25.35`, 2025-03-04 statement), and the unmodified pattern
simply failed to match, silently undercounting PCIA. `irreducible_bill.py` carried its own
patterns (`_OWN_PATTERNS`) that allowed the leading sign, discovered here because this
script's independent cross-check came out $25.35 high on that exact statement until the
sign was allowed for; issue #46 has since fixed `bill_decomposition._LINE_PATTERNS` itself
to accept the sign in either position (neither of the two statements that module's own
year-over-year comparison uses happened to trigger the gap, so its committed artifact is
unchanged by the fix). Separately, those same per-kWh-rate lines (Wildfire Fund Charge,
PCIA, the Incremental Procurement Cost Adjustment) can reprint more than once *within a
single period* when a mid-cycle rate change splits it into segments (confirmed: wildfire
on 2025-03-04 and 2026-02-02; PCIA on 2025-03-04 and 2026-05-04); each reprint is a
portion of the same charge and must be summed, since it is no conflict.
`bill_decomposition.py`'s own conflict guard has no segment-summing concept and refuses
any same-period duplicate with differing values, conflicting or segmented alike, which is
why `irreducible_bill.py` still carries its own patterns and sums same-name segments
(`_SUM_ACROSS_SEGMENTS`) instead of calling `bill_decomposition.charge_lines()` for this
purpose.

**Scoping a two-period statement.** The 2025-10-31 statement carries two billing periods
(a 5-day stub then a 27-day remainder) in one PDF. `period_text_chunks()` does not
allocate the statement's totals across the two periods by a formula; it splits the
statement's own text at each period's `Billing Period: … Total Days: N` anchor through to
that period's own closing `Total Electric Service $X` line, and fails closed if the anchor
count found does not match what `bill_periods_electric.csv` says the statement carries.
Each period's Non-Bypassable Charges / Wildfire Fund Charge / Total Taxes & Fees are then
read from its own chunk only.

**The 12-month floor.** `build_floor()` sums `fixed_charge` alone over
`parse_bills.SUMMARY_STATEMENTS_ELEC`, the fixed audit window that the bill summaries
already use: service 2025-06-27 to 2026-06-26 (12 statements; 2025-10-31 splits into two
periods, both in-window, so the window covers 13 periods). The window is a fixed list of
statements. It does not move when a later statement enters the corpus, so it is not the
latest 12 statements in `data/bill_periods_electric.csv`. **One rate vintage per period:**
each
period's `fixed_charge` is what that period billed, $16.00/month before 2025-10-01 and the
per-day Base Services Charge from 2025-10-01 (the CPUC Resolution E-5355 transition; see
`analysis/rates_history.py`); today's rate is never applied backward onto an older period.
In the audit window, 4 of 13 periods billed the flat Monthly Service Fee
(`strictly_irreducible_monthly_service_fee_usd` = $50.67) and 9 billed the per-day Base
Services Charge (`strictly_irreducible_base_services_charge_usd` = $213.43). Over the audit window (service 2025-06-27 to
2026-06-26) the strict floor is
`strictly_irreducible_usd` = **$264.10, 8.05%** of that window's $3,282.22 billed total.
`non_bypassable_usd_historical` is reported alongside it and not summed in: **$479.76,
14.62%**, real money billed over the same window, but not itself a floor (see below).
`combined_usd_historical` (**$743.86, 22.66%**) sums the two for reference only; it is
explicitly not the answer to "what can never be removed."

**Per-package floor fractions.** `build_package_floor_fractions()` reports what share of
each LOW/MID/HIGH package's `projected_bill_current_rates_yr`
(`data/package_results.json`, itself a fully current-rate, 365-day model via
`rates.bill_nem_monthly()`) is the strict floor, and separately what share is
non-bypassable charges at that package's own modeled usage: how much of a package's
headline saving is even reachable, and how much of what's left is movable. Built at a
**single, current, rate vintage throughout**, matching how the denominator was constructed
(CLAUDE.md §9):

- `strictly_irreducible_usd` is `annual_days × rates.BSC`, the same construction
  `rates.bill_nem_monthly()` itself uses to price the fixed charge inside every package's
  own `projected_bill_current_rates_yr` (`days.nunique() × BSC`, summed month by month).
  `annual_days` is `compute_package_gross_imports()`'s own distinct-calendar-day count of
  the 365-day interval frame the package models were built from. This term is invariant
  across packages (a per-day charge does not depend on how much energy is imported), the
  only figure here that is a floor.
- `non_bypassable_usd` is `compute_package_gross_imports()`'s per-package modeled
  positive physical interval-net kWh × `rates.NBC`, re-running the exact package definitions
  `battery_dispatch_policies.py` already committed to (LOW =
  the 100%-EV-shift scenario, as the two meter channels that
  `battery_dispatch_policies.free_fix_channels()` returns; MID/HIGH =
  `battery_dispatch_policies.run_batt()` at 13.5/27.0 kWh usable, on
  `PUBLISHED_POLICY`, dispatched on those channels),
  read-only against the raw interval export. LOW's gross import is 70.5 kWh below the
  baseline (23,306.0 against 23,376.5 kWh): that much shifted charging meets export
  recorded in its destination interval (§3.8, `shifted_load_channels`). MID's and HIGH's
  gross imports depend on dispatch, with round-trip loss only one of the influences, so a
  "held constant, conservative understatement" assumption would be wrong. This term is not held constant
  across packages, and it is not itself irreducible; a different or larger purchase would
  move it further.
- `combined_usd` sums both for reference; it is not itself a floor.

Two rules follow. The fixed-charge term is priced at the same current vintage as
everything else being divided: the household's actual historical 12-month total is a mix
of the pre-2025-10-01 flat Monthly Service Fee and the post-transition per-day Base
Services Charge, and using it here would mix a third rate vintage into a fraction whose
other term and denominator are current-vintage, which CLAUDE.md §9 forbids. And the two
terms are never summed into one `floor_usd`: "non-bypassable" means a charge cannot be
avoided by switching generation provider, and says nothing about its dollar amount being
fixed regardless of usage. The model prices NBC per positive physical interval-net kWh, and `non_bypassable_usd`
is a per-package recomputation that, on this corpus, comes out lower for MID and HIGH than
for LOW/the baseline, so a purchase moves it. `strictly_irreducible_usd` and
`non_bypassable_usd` are therefore reported as separate figures, with only the former
called a floor. `twelve_month_floor` is untouched by either rule and stays entirely
historical on purpose: it answers "what did these components actually cost over the last
12 real months," a different question from "what fraction of a current-rate modeled
balance is each component."

On the current artifacts, the fixed term is $289.60/yr for every package.
The non-bypassable term uses each package's own positive interval-net quantity, including
physical exports. The routing of shifted load through recorded export lowers LOW's gross
import and leaves its interval nets, and therefore its NBC, as they are without the
routing.

| Package | Fixed fraction | NBC ($/yr) | NBC fraction | Combined fraction |
|---|---:|---:|---:|---:|
| HIGH | 26.7% | $485.66 | 44.8% | 71.6% |
| LOW | 7.9% | $486.74 | 13.2% | 21.1% |
| MID | 22.2% | $484.12 | 37.2% | 59.4% |

**Baseline floor fraction (`build_baseline_floor_fraction()`).** The $4,901/yr modeled
annual balance before settlement includes $289.60/yr fixed charges and
$488.15/yr NBC, a combined $777.75/yr.
Only the fixed term is irreducible. The historical `twelve_month_floor` uses actual
billed components and remains a separate rate-vintage comparison.

**Minimum-bill provision.** This household's pre-2025-10-01 statements (the template
dropped the block after that date) carry a "Minimum Charge Adjustment" concept in their
Net Metering Summary glossary: if the household is a net generator **for the year**, basic
service fees plus taxes represent all it owes. No statement in the 31-period corpus ever
prints this as an actual dollar line item. `build_minimum_bill_provision()` in
`analysis/irreducible_bill.py` searches the text of every statement with
`_MIN_CHARGE_LINE_ITEM` on each run, and the committed artifact records
`minimum_bill_provision.dollar_line_item_ever_printed` as an empty list.
The provision's own trigger condition is the **annual sum** of `net_kwh`, where "the year"
means the utility's own annual NEM true-up year; a single period being net-negative does
not trigger it, and an arbitrary 12-statement billing window is the wrong sum. Testing
`any(net_kwh < 0)` across the 13 `SUMMARY_STATEMENTS_ELEC` window periods would be wrong
for a window with one export month and eleven larger import months whose annual sum stayed
positive, so the script sums first, then tests the sign.

The window being summed is the true-up year, and no billing-statement window: every
statement prints its own "True-Up Date:" field (`bill_decomposition._TRUE_UP_FIELD`,
reused read-only), and this household's true-up date is **12/26 (2024, 2025) then 12/28
(2026)**, anchored to the 12/27/2019 PTO date. `SUMMARY_STATEMENTS_ELEC`'s 13 periods
straddle two different true-up years on this corpus (its first 7 periods print true-up
date 12/26/2025, its last 6 print 12/28/2026), so summing across the whole window would
mix partial data from two different actual settlement years, which is not "net generator
for the year" in the sense the provision means it. `statement_true_up_date()` reads each
statement's printed field, and `group_periods_by_true_up_year()` groups every period in
the corpus (the whole corpus, since a true-up year can, and here does, sit partly outside
the fixed bill audit) by which true-up year it accrues toward, then checks whether the
corpus covers a complete cycle: contiguous periods, ending exactly on the true-up date,
totalling a real year's days (365, or 366 across a leap February). On this corpus exactly
one true-up year is complete: **12/26/2025**, running 2024-12-27 through 2025-12-26 (365
days, 13 periods, spanning statements 2025-01-31 through 2026-01-06), a different set of
statements from `SUMMARY_STATEMENTS_ELEC`'s own window (2025-08-01 through 2026-07-02),
which only partially overlaps it. That true-up year's own `annual_net_kwh_sum` is **12,124
kWh**, positive, so the provision's trigger condition never held; the naive
`SUMMARY_STATEMENTS_ELEC` sum is a different number (13,102 kWh), so the choice of window
changes the figure and not only its label. `annual_net_kwh_sum`/`annual_net_generator` now
report that true-up-year figure; `annual_trigger_basis`/`annual_trigger_limitation` say
whether a complete cycle was found (here: yes) or the closest available approximation is
being used instead, with the limitation stated; `true_up_years` carries the full per-year
detail (including the two incomplete years: 2024-12-26, only 216 of at least 365 days covered since
the corpus starts mid-cycle, and 2026-12-28, still accruing at 334 days). A complete
cycle is 365 or 366 days (`_TRUE_UP_YEAR_MIN_DAYS`, `_TRUE_UP_YEAR_MAX_DAYS`). The artifact
records the days covered (`total_days`) and no cycle length for an incomplete year: the
true-up date before 2024-12-26 is earlier than the corpus, so the length of that cycle is
not determined from tracked data.
`monthly_net_position_window` and `any_period_net_generator_in_window` are separate,
explicitly month-level, informational detail over the fixed bill audit's periods (service
2025-06-27 to 2026-06-26) and are not the trigger. A test with a mixed-sign synthetic true-up year (`test_irreducible_bill.py`)
proves the sum-then-sign rule independently of any PDF, and a corpus-dependent test proves
the true-up-year grouping itself separates the printed dates correctly and that its annual
sum differs from the naive window sum. Separately, `research/rates-reference.md`'s
$0.413/day minimum-bill figure belongs to a different, separately-metered legacy EV-TOU
variant, confirmed not applicable to this household's bundled-meter EV-TOU-5 plan by every
statement's own "Rate: Time of Use - EVTOU5-Residential" header. No EV-TOU-5-specific
minimum-bill dollar figure was found anywhere in the bills or in
`research/rates-reference.md`.

**NBC bill-quantity cross-check.** This script locates the printed Wildfire Fund Charge
line on the 9/26/25 – 9/30/25 period of the
2025-10-31 statement (`Wildfire Fund Charge 308 kWh x $.00595 1.83`) and confirms the
printed 308 kWh matches `bill_periods_electric.csv`'s `gross_kwh` (308) for that period
and differs from its `net_kwh` (224). This proves the printed NBC base differs from the
period's net usage. It does not prove the tariff prohibits netting within each metered
interval, or resolve the source channels' relationship to that interval.
`test_irreducible_bill.py` checks the live extraction with fabricated statement text whose
kWh value differs. See the [NBC clarification](#nbc-meter-interval-clarification).

**Output** `data/irreducible_bill.json`, written atomically; run twice → byte-identical.
Registered in `test_scripts_runnable.py` under `NEEDS_PRIVATE_ARCHIVE` (it needs the bill PDF
corpus, the same dependency shape as `parse_bills.py` and `bill_decomposition.py`), so the §9
byte-for-byte gate covers it locally.

**Tests** `analysis/test_irreducible_bill.py`, 43 cases. Thirteen run in a clean checkout
with no private archive (the PCIA sign-handling and multi-segment-summing cases against
synthetic text, the mixed-sign annual-vs-monthly minimum-bill-trigger case (built on
`group_periods_by_true_up_year()` directly with a synthetic true-up-date mapping), the
synthetic package-floor-fraction arithmetic-direction case, the gross-import sanity-check
unit test, the raw-interval-CSV match-count check, the fail-closed cases against the
committed `bill_periods_electric.csv` and synthetic charge-line text, and two cases that
cover `_select_true_up_years()`'s two branches directly against synthetic true-up-year
groups: zero complete cycles found (`closest_available_approximation`, picks the group
covering the most days) and no true-up-year groups at all (`no_true_up_date_found`)); the
remaining thirty (the four-bucket arithmetic check, the netted-energy cross-check, the
dual-period-statement scoping proof, the strict-floor, package-fraction and baseline-floor
consistency checks, the minimum-bill-provision and true-up-year-grouping checks against
the real corpus, the NBC bill-quantity cross-check, and the byte-identical regeneration case)
need the private bill PDF corpus and skip by name (`SkipCase`) when it is absent, matching
`test_bill_decomposition.py`'s own guard.

Two of those thirty are a regression pair on the real corpus:
`case_reducing_gross_imports_reduces_non_bypassable_usd` pins that MID's and HIGH's
`non_bypassable_usd` are each strictly lower than LOW's (the direction the artifact's own
numbers show, as an explicit named assertion), and
`case_strictly_irreducible_usd_is_identical_across_packages_on_real_data` pins that
`strictly_irreducible_usd` is identical across all three packages despite their
gross-import totals differing, the one invariance that makes it a floor.

Four more cover the baseline floor and the true-up year.
`case_baseline_floor_matches_current_rate_split` and
`case_baseline_floor_differs_from_historical_split` pin that `baseline_floor`'s split is
internally consistent, priced identically to every package's fixed term, divided into the
same current-rate `model_baseline_current_rates` total the report compares it against, and
numerically different from `twelve_month_floor`'s historical split, so the current-rate
split is no no-op. `case_true_up_years_group_by_printed_true_up_date` (real-corpus,
`SkipCase`-guarded) pins that the printed true-up dates separate into three groups
(2024-12-26, 2025-12-26, 2026-12-28), only the middle one is a complete cycle, and the
`SUMMARY_STATEMENTS_ELEC` fixed bill audit neither contains nor excludes it wholly; it
straddles it. `case_true_up_year_annual_sum_differs_from_naive_window_sum` pins that the
true-up-year annual sum (12,124 kWh) differs from the naive window sum (13,102 kWh) on the
real corpus.
