# Privacy linkage review of the combined public release

## Scope and method

This document reviews what the tracked files, read together, reveal about one household,
and which outside records could link them to that household. It is a methods document. It
changes no data and no generator.

The review covers every tracked file under `data/` (65 files, `git ls-files data`), the
inlined `const D = {...}` block in `index.html`, the report prose, `README.md`,
`TECHNICAL.md`, `GLOSSARY.md` and `household.example.yaml`. For each data file it records:

- granularity (interval, hourly, daily, per bill, monthly, annual);
- whether the file carries exact calendar dates or clock times;
- the household activity or attribute the file reveals;
- which generators and tests read the exact dates (`grep` over `analysis/`).

Two different questions are kept apart:

- **Identifiers.** Name, street address, account, meter and service numbers, e-mail, phone,
  coordinates, monitoring-system ids, API keys. The mechanical gates test for these.
- **Linkage and activity.** Fields that are each permitted, and that together either match
  an outside record or describe when the household is home, asleep, away, or charging.
  No mechanical gate tests for these.

**Actual identification: not determined.** This review did not attempt to identify the
household, did not query any outside service, and did not open any outside record. Every
linkage path below is a statement about which fields would have to match, not a finding
that a match exists.

## Release decision

The release keeps exact dates in `data/quiet_night_floor.json`,
`data/service_headroom.json` and `data/wall_charger_daily.csv`. That is the owner's
decision, and the disclosure is an accepted risk. None of the mitigations listed under
"Candidate mitigations, ranked" is applied. The linkage assessment below therefore stands
as written: it describes the tree as published. The candidate-mitigation table stays as a
reference for a later decision.

## What the mechanical gates cover

| Gate | What it tests | What it does not test |
|---|---|---|
| gitleaks, committed `.gitleaks.toml` | Secret patterns and generic utility account-format patterns | Any combination of permitted fields |
| gitleaks, local person-specific rules | The household's own name, address, account and meter strings | Reformatted values; anything derived |
| `analysis/privacy_tiers.py` | Literal private-only intake answers in tracked files; keys and script reads for unsearchable fields | Values derived from a private-only document; public-ok fields in combination |

`analysis/privacy_tiers.py` states the same limit in its own docstring ("anything DERIVED
arithmetically from a private value"). The intake fields whose answer is a document in
`private/1-raw-data/` are declared pathless there (`PATHLESS_FIELDS`, class `document`), so
the gate holds no needle for them. Tables derived from those documents are therefore
outside both gates by construction.

No tracked file names a PVOutput system id, a monitoring-site URL, a street, a city, a ZIP
code or coordinates. `git grep -n -i "pvoutput.org\|sid=\|system id\|latitude\|longitude"`
returns only field definitions and prose (`DATA-SOURCES-CHEATSHEET.md`,
`GLOSSARY.md`, `TECHNICAL.md`) and the placeholder URL at
`household.example.yaml`. The precipitation gauge's station id is withheld
(`analysis/soiling_analysis.py:13`, `data/soiling_results.json:9`).

## Tier observation: tables derived from private-only documents

Two intake fields are tiered private-only with type `file`, and a tracked file carries a
table derived from each:

| Intake field (`DATA-SOURCES-CHEATSHEET.md`) | Tier | Tracked derivative |
|---|---|---|
| `wall_charger_export` | private-only | `data/wall_charger_daily.csv`: the per-day delivered kWh, 24 dated rows |
| `ev_charge_stats` | private-only | `data/extra_results.json` → `ev_fleet.tesla_app_stats_12mo`: per-vehicle 12-month energy by location and time-of-use share |

The same pattern holds for the bill PDFs and the interval export, whose derived tables are
the published evidence. The tier text does not say whether a private-only document tier
binds its derived tables. For the bills the derivation is an aggregation. For
`data/wall_charger_daily.csv` the tracked table has the same rows and the same resolution
as the export the tier describes. Whether that file is inside the tier is an owner
decision; the tier vocabulary does not settle it.

## Per-file record: `data/`

"Exact dates read by" lists the scripts that need the date values themselves, not only the
file. `tests` means the generator's own `analysis/test_<name>.py` suite.

### Files with dated household measurements

| File | Granularity | Exact dates | Reveals | Exact dates read by |
|---|---|---|---|---|
| `quiet_night_floor.json` | Nightly, 365 nights (`night_floor.daily_series`) | Yes, one row per night | `excluded_high_demand` flags each night whose 1–5 am load crossed 2 kW (322 of 365). The 43 unflagged nights are the nights with no high overnight load, which bounds nights without overnight charging. Also nightly median kW and within-night variation | `quiet_night_floor.py`, `report_tokens.py`, tests |
| `wall_charger_daily.csv` | Daily, 24 days | Yes | Charger energy per calendar day: which days a vehicle charged at home and how much | No script. Prose only (the Wall Connector paragraph of `index.html`, `TECHNICAL.md` §3.12c) |
| `service_headroom.json` | 15-minute points | Yes, with clock time: 14 monthly peak timestamps, the annual peak timestamp, five intervals around it | Time of day of the largest household load in each month; load before and after the annual peak. Also panel rating, busbar, PV backfeed breaker, meter socket rating, space counts, charger kW | `service_headroom.py`, tests |
| `pvoutput_5min_sample.csv` | 5-minute, one day | Yes, one date, 288 clock times | Production power and temperature through one day | `service_headroom.py` (reads the file); `index.html` cites it |
| `pvoutput_daily.csv` | Daily, 365 days | Yes | Daily production to 0.001 kWh | `soiling_analysis.py`, `threeway_production_validation.py`, `gross_import_decomposition.py`, `report_tokens.py` |
| `enphase_daily_production.csv` | Daily, 365 days plus total | Yes | Daily production to 0.01 kWh from a second feed | `soiling_analysis.py`, `threeway_production_validation.py`, `marginal_capacity_value.py`, `gross_import_decomposition.py` |
| `threeway_production_validation.csv` | Daily, 365 days | Yes | Three production series side by side, one derived from the revenue meter | `threeway_production_validation.py`, `uncertainty_propagation.py`, `marginal_capacity_value.py`, `service_headroom.py`, `portable_solar_storage.py` |
| `cleaning_study_daily.csv` | Daily, 329 days, 2021–2025 | Yes | Daily production around one cleaning date in five years | `soiling_analysis.py`, `gross_import_decomposition.py`, `report_tokens.py`, `report_blocks.py` |
| `cleaning_study_peaks_2024.csv` | Daily, 60 days | Yes | Daily peak watts around the cleaning | `report_tokens.py` |
| `soiling_results.json` | Events | Yes: cleaning date, rain-event start and end dates | The date the array was cleaned | `soiling_analysis.py`, `uncertainty_propagation.py`, `gross_import_decomposition.py` |
| `service_voltage.json` | Daily coverage rows, 89 days; voltage distributions | Yes | Per-day sample counts for each collector (which days each device reported); service voltage percentiles by generation bin | `service_voltage.py`, tests |
| `dsgs_vpp_backtest.json` | Event hours, 46 rows | Yes, date and hour | Modeled battery state and discharge in each event hour. The battery is hypothetical; the discharge is bounded by measured load in that hour | `dsgs_vpp_backtest.py`, tests |
| `nbc_bill_reconciliation.json` | Per bill period: 16 reconciled and 15 excluded; 2 listed daylight-saving days; no unbilled interval day is listed | Yes | Period start and end, interval-row counts, kWh per period; SHA-256 and byte size of each raw input file | `nbc_bill_reconciliation.py`, `rates.py`, `irreducible_bill.py` |
| `carbon_fullyear_results.json` | Annual results; 364 listed dates | Yes (coverage dates of the grid series, not household data) | Annual import, export and detected EV kWh | `carbon_fullyear.py` |
| `monthly.csv` | Monthly, 13 rows | Month only | Import, export and net kWh per month | `analyze.py`, `analyze_norelief.py` |
| `gas_monthly_therms.csv` | Monthly, 13 rows | Month only | Gas use per month | No script reads it |
| `hourly_profile.csv` | 24 hour-of-day means over the year | No | The household's average day: import and export by hour. Shows the hours of sustained high import | `analyze.py`, `analyze_norelief.py` |

### Files with dated billing records

| File | Granularity | Exact dates | Reveals | Exact dates read by |
|---|---|---|---|---|
| `bill_periods_electric.csv` | Per bill period, 31 rows | Statement date and period | Net and gross kWh, delivery, generation, total charges, fixed charges, generation provider per period | `parse_bills.py`, `rates_history.py`, `reprice_by_vintage.py`, `tou_audit.py`, `cca_rate_extraction.py`, `bill_decomposition.py` |
| `bill_tou_detail.csv` | Per bill, per TOU line, 258 rows | Statement date and period | kWh and rate per season, segment and TOU period | Same set, plus `tou_spread.py`, `report_tokens.py` |
| `electric_bill_summary.csv` | Per bill period, 13 rows | Period | The annual-baseline periods: kWh and dollars | `parse_bills.py`, `reprice_by_vintage.py`, `nem3_grandfathering.py`, `report_tokens.py` |
| `bill_periods_gas.csv` | Per bill period, 30 rows | Statement date and period | Therms, gas charges, billed amount | `parse_bills.py`, `heat_pump_conversion.py`, `all_electric_endgame.py` |
| `bill_gas_detail.csv` | Per bill segment, 134 rows | Statement date and period | Therms and rates per segment | Same as above |
| `gas_bill_summary.csv` | Monthly, 12 rows | Month | Therms and gas charges | `parse_bills.py`, `report_tokens.py` |
| `bill_corpus_boundary.json` | Corpus summary | Span dates | Statement count and span; the private path name of the billing-history export | `parse_bills.py`, `bill_decomposition.py` |
| `bill_decomposition.json` | Per statement | Statement dates | Per-statement billing mode and ledgers | `bill_decomposition.py` |
| `rate_rebilling_residuals.csv` | Per bill period, 31 rows | Statement date and period | Printed TOU energy dollars per period | `rates_history.py` |
| `rate_vintages.csv` | Per rate span, 177 rows | Span start and end | Tariff rates as printed on this household's bills; span dates follow its billing cycle | `rates_history.py`, `reprice_by_vintage.py`, `cca_rate_extraction.py`, `cca_bundled_counterfactual.py` |
| `cca_generation_rates.csv` | Per bill, per TOU line, 156 rows | Statement date and period; statement file names built from the statement date | Generation kWh, rate and dollars per line | `cca_rate_extraction.py`, `rates_history.py`, `tou_spread.py`, `reprice_by_vintage.py` |
| `cca_bundled_counterfactual.json` | Per statement cell | Statement dates | Priced kWh per cell | `cca_bundled_counterfactual.py` |
| `irreducible_bill.json` | Per bill period | Statement dates | Fixed and non-bypassable charges per period; true-up statement dates | `irreducible_bill.py` |
| `reprice_by_vintage.json` | Per bill period, 13 rows | Period start and end | Billed and modeled dollars and kWh per period | `reprice_by_vintage.py`, `test_report_consistency.py` |
| `tou_audit.csv`, `tou_audit_summary.json` | Per bill period and TOU bucket, 45 rows | Period | Billed against rebuilt kWh per bucket | `tou_audit.py`, `report_tokens.py` |
| `heat_pump_conversion.json` | Per gas statement, 30 rows | Statement dates. `price_basis.matched_june2026_basis.gas_statement_selection` also gives one statement date with its service-period start and end | Modeled gas saving per statement. The selection record repeats one billing-cycle boundary that `bill_gas_detail.csv` already carries; it adds no new date. `gas_rate_source_rows` adds the service start and end of the rate segment chosen for each charge type. Those dates follow from the segment day counts and the period in `bill_gas_detail.csv`; a mid-cycle segment start is a tariff rate-change date, not a household event. `therm_allocation.statements_with_clipped_heating` names four statement dates with their billed therms (already in `bill_periods_gas.csv`) and the modeled split of those therms between the floor and heating; it is per statement and gives no day. `payback_by_schedule_case` and `shortest_payback_over_all_published_cases` hold modeled dollars and paybacks for nine heating-schedule cases on two cost bases. They are scenario results on annual totals: they carry no date, and they do not state when the household heats, because the heating schedule is an assumption of each case | `heat_pump_conversion.py`, `all_electric_endgame.py` |
| `all_electric_endgame.json` | Per statement, 12 rows | Statement dates. Its `price_basis` block repeats the same selection record and segment rows | Modeled floor saving per statement. `sequencing_and_paybacks.gas_states` and `matched_june2026_basis.gas_states` add, per statement, the modeled as-billed gas charge and the modeled saving with the water heater removed, the furnace removed, and both removed. The as-billed figure restates a charge that `bill_periods_gas.csv` already carries, to the rounding of the model. The three savings split each month's gas between a constant floor and weather-driven heating; that split shows in which billing months the home heats. It is monthly, and it gives no day and no clock time. The state totals are annual. `gas_states.by_statement` also gives, per statement, the therms allocated to the water heater, the furnace and the rest; that is the same monthly heating split in therms. `sequenced_step_paybacks`, `annual_comparison` and `installation_order` hold annual modeled figures and labels and no date. `gas_usage_by_period_kind` restates two tables that are already public: statement therms, billed dollars and printed service periods for the 12 fixed annual statements (`bill_periods_gas.csv`, `gas_bill_summary.csv`), and calendar-month meter therms for 13 months (`gas_monthly_therms.csv`). It adds one detail: `days_with_readings` per month. For the two partial months (7 and 24 days) that count bounds the first and last day of the private daily gas export. That is a property of the export window, not a household event | `all_electric_endgame.py` |
| `gross_import_decomposition.json` | Two bill periods; annual | Two statement dates, window dates | Consumption change between two periods, EV share, degradation | `gross_import_decomposition.py` |

### Files with household attributes and no dated activity

| File | Granularity | Exact dates | Reveals |
|---|---|---|---|
| `extra_results.json` | Annual | Two vehicle purchase dates; a capture date | `ev_fleet`: vehicle models and trims, purchase dates, odometer readings, annual miles, per-vehicle charging energy by location (home, fast charger, work, other), session counts, the shared-charger arrangement, days with sessions. `provenance.ev_fleet_detector_comparison`: session count and wall kWh of the archived and the current detector. `provenance.upstream_artifacts`: the SHA-256 of `behavior_rebuild.json` and `battery_dispatch_policies.json` as read. Both are tracked aggregate artifacts, so each digest matches a public file and confirms no private input. A run that reads a differing working-directory copy records the digest of that unpublished aggregate and says so in `read_from` |
| `extended_results.json` | Annual | Permission-to-operate date | `away_days`: count of low-import days with no detected charging and their median import; `nbt_2039` |
| `nem3_grandfathering.json` | Annual | Permission-to-operate date; window | Rate plan, CCA product, NEM version |
| `marginal_capacity_value.json` | Annual | Window, two excluded dates | Array kW DC and AC, module count, inverter model and count |
| `portable_solar_storage.json` | Annual and monthly scenario results | Window and study dates | Module make and count, inverter model, charger make and kW, battery count; SHA-256 of the three private input files |
| `portable_equipment.json` | Annual scenario results | Window and source-check dates | Modeled cases on the measured load |
| `behavior_rebuild.json` | Annual | Window bounds; the bounds of the bill-audit window (`baseline.actual_billed_window`) | Detected charging sessions, mistimed kWh, modeled shifts. `scenario_assumptions` adds annual shift-delay aggregates: sessions with energy moved, kWh moved, delay percentiles in hours, kWh and sessions delayed more than 12 h and 24 h, and the kWh placed by the backward search. That last figure is tied to a date range: 50.9 kWh of mistimed charging had no later cheap interval before the stated window end, so it sits in the final days of the window. The artifact gives no session date and no clock time. Delay percentiles in whole and quarter hours describe the modeled move, and they also bound when in the day the mistimed charging occurs. The house-load scenarios add the same aggregates per day of on-peak load. `ev_shift_band_split` adds annual kWh of detected charging by clock band (4pm to 9pm, 9pm to midnight, the other off-peak hours) and the modeled destination bands, for two scenarios. It splits the earlier off-peak total at 9pm, so it states how much charging starts in the late evening over the year. `high_power_intervals` adds, per band, the annual count of 15-minute intervals with import at or above 2.5 kW, their kWh, and the count with no detected charging. That count is an annual aggregate of high-load evening activity that is not vehicle charging. Neither block carries a date, a session, or a clock time finer than its band. `scenario_assumptions.*.destination_cap` states the cap per 15-minute interval and its basis, the charger power; the charger kW is already a public-ok intake field. `shifted_load_channels` adds, per scenario, annual kWh of shifted load, the part of it that meets recorded export, the count of destination intervals with recorded export, annual import and export after the shift, and the largest single 15-minute import of the year before and after the shift. The export-met kWh sits in one band (super-off-peak from 6am); it says how much modeled daytime charging coincides with solar surplus over the year. The largest 15-minute import is a new household attribute: one annual maximum, with no date and no clock time (`service_headroom.json` already publishes dated peak demand, which is the stronger disclosure). All of these are annual aggregates of a modeled shift |
| `deep_results.json` | Annual | None | Session count, session energy and cost, always-on load |
| `lifetime_payback.json` | Annual, by year | Year | Installation invoice total (`invoice_usd`), production and value per year |
| `pvoutput_yearly_2020-2025.csv` | Annual, 6 rows | Year | Generated and exported kWh per year, days reported |
| `package_results.json` | Annual and scenario aggregates | None | `site_constraints`: the backfeed breaker rating of the modeled battery, the pass, fail or not-determined result of three panel tests, the busbar shortfall in amperes, and the absence of a connection quote. These restate the `battery_inverter` block of `service_headroom.json`; the panel ratings behind them are public-ok intake fields. The quote fields state only that no quote field exists |
| `weather_results.json`, `report_data.json`, `plan_results.csv`, `battery_dispatch_policies.json` (its `post_behavior_channels` block repeats the annual shifted, export-met, import and export kWh of `behavior_rebuild.json`), `battery_plan_matrix.json`, `battery_sim.json`, `battery_sizing_curve.json`, `backup_endurance.json`, `perfect_foresight_dispatch.json`, `tou_spread.json`, `tou_structure_stress.json`, `uncertainty_results.json`, `carbon_results.json`, `carbon_dispatch_tradeoff.json` | Annual or scenario aggregates | Window dates at most | Annual bill levels, load-shift and battery model results. No per-day household series |

### Files that are not household data

| File | Content |
|---|---|
| `caiso_hourly_intensity.csv` | Grid carbon intensity by date and hour; public grid data |
| `nbt_export_rates_2026.csv` | Published utility export prices |
| `dsgs_event_calendar_2025.csv` | Published program event calendar |
| `weather_daily_tmean.csv` | Daily mean temperature, 365 days. Not household data, but a regional temperature series that narrows the weather region when matched against station records |

## Quasi-identifiers outside `data/`

| Attribute | Where stated | Tier of the intake field |
|---|---|---|
| Utility, climate zone, CCA and product, rate plan | `index.html`, `README.md`, `data/nem3_grandfathering.json` | public-ok |
| Reliability district name | `index.html` | Not an intake field |
| "Coastal airport gauge" as the rain source | `index.html`, `data/soiling_results.json:9` | Station id withheld |
| Array: kW DC, kW AC, module count, module make and wattage, inverter model and count | `index.html`, `data/marginal_capacity_value.json`, `data/portable_solar_storage.json` | public-ok |
| Permission-to-operate date, exact day | `index.html`, `data/extended_results.json`, `data/nem3_grandfathering.json` | public-ok (`pto_date`) |
| Installation invoice total and payment month | `index.html`, `data/lifetime_payback.json` | public-ok (`install_invoice_usd`) |
| Vehicles: models and trims, in-service months, odometer readings | `index.html`, `data/extra_results.json` | public-ok (`vehicles`) |
| Dwelling type; no combustion vehicles; one shared charger and its kW | `index.html`, `data/extra_results.json` | public-ok (`charger_kw`) |
| Panel: service, busbar and socket ratings, backfeed breaker, space counts, breaker end | `data/service_headroom.json` → `panel` | public-ok |

The inlined `const D` block in `index.html` (about 79,000 characters) carries seasonal
hour-of-day import and export profiles, monthly import, export and cost, and the modeled
balcony cases. It contains two calendar dates (the window bounds) and no clock-time
stamps. It adds no dated series beyond those in `data/`.

`household.example.yaml` contains placeholders only. `README.md` states the utility, the
climate zone and the two-vehicle household. Its repository-layout table names the
identifiers removed from the tracked tree: name, address,
account and meter numbers, coordinates and monitoring-system ids. The same table states
that activity patterns remain visible as a stated, accepted disclosure (dated per-night
demand flags, dated charger energy, dated peak times, bill dates and amounts, equipment
and vehicle details, and raw-input hashes) and that the gates do not test linkage across
those fields. Its privacy note names the three files that keep exact dates. It does not
call the tree free of personal data.

## Linkage assessment

Each row names the outside record, the public fields that would match it, and what a match
then exposes. None of these matches was attempted.

| Outside record held by a third party | Public fields that would match | Strength of the match | What linkage then reveals |
|---|---|---|---|
| A public solar-monitoring page for the same system, if one is public (not determined from the repository) | 365 daily production values to 0.001 kWh (`pvoutput_daily.csv`), six annual totals with day counts, 329 further daily values from 2021–2025, a full 5-minute day | A year of daily values at that precision is unique among systems. Such pages commonly show a system name and an approximate location | Everything in the release, attached to that page's location |
| An interconnection or permit record for the site | kW DC, kW AC, module make, wattage and count, inverter model and count, permission-to-operate date, installed cost | The combination of an exact approval day with the exact equipment list is narrow within one utility's coastal zone and one CCA's territory | Address-level linkage, if the record carries an address or a small area |
| An installer's or equipment vendor's customer record | Same equipment list, invoice total, payment month | High for the holder of that record | Same |
| A bill, or the billing history, for the account | Statement dates, billed amounts to the cent, kWh per period, across 30 statements | One statement is enough: date plus amount plus kWh | Confirms the household; adds nothing the holder lacks about bills, and adds all other files |
| A copy of any raw input file | SHA-256 and byte size in `nbc_bill_reconciliation.json` and `portable_solar_storage.json` | Exact; a hash match is conclusive | Confirms the household for anyone who ever held the file |
| A neighbor's or visitor's observation | Two named vehicle models, one wall charger, a 30-module array, an absence on known dates, an array cleaning on a known date | Each alone is weak; together with the CCA territory and coastal zone they narrow to few homes | The observer learns the full release |
| A vehicle record (sale listing, service or registration history) | Model, trim, in-service date, odometer reading at a stated capture date | Narrow for the holder of such a record | Links a vehicle to the release |

What becomes known once the release is linked to an address:

- **Overnight charging nights.** `quiet_night_floor.json` flags each of 365 nights as high
  demand or not. With `wall_charger_daily.csv` it shows which nights a vehicle charged.
- **Charging near the window end.** `behavior_rebuild.json` states that 50.9 kWh of
  on-peak or off-peak charging had no later super-off-peak interval inside the window
  (`scenario_assumptions.a.shift_delay.kwh_placed_by_backward_search`). That places some
  mistimed charging in the last days before the stated window end. It gives no date.
- **Low-activity days.** `extended_results.json` publishes a count of low-import days
  (`away_days.n_away`) and the threshold. It does not list the dates. The nightly series and
  the dated daily production do not by themselves list them either; the dated per-night
  flag is the closest published proxy for presence.
- **The daily routine in aggregate.** `hourly_profile.csv` and the report's seasonal
  profiles show the average hours of high import. They carry no dates.
- **Peak moments.** `service_headroom.json` gives the clock time of the largest load in
  each of 14 months.
- **Spending.** Every electric and gas bill amount for 30 statements, with dates.
- **Property and equipment.** Solar equipment and its cost, two vehicles with mileage,
  panel ratings and free spaces, and the statement that no battery is installed.
- **Travel pattern in aggregate.** Annual miles per vehicle, share of fast-charger energy,
  and a small share of energy charged at a workplace.

The published data is historical. The latest dated household series ends in December 2026.
It describes a past pattern, not a live feed. A regular pattern can persist.

## What stays in history

Anything already pushed stays in the public git history after a later commit coarsens or
removes it. A mitigation below changes what a new reader of the current tree sees; it does
not withdraw what earlier commits published. Removing content from history is a separate
owner decision (`CLAUDE.md` §4, which recommends delete-and-recreate over scrubbing when
PII has been committed).

## Candidate mitigations, ranked

Ranked by privacy benefit against the evidence that the change would cost. Each row is a
candidate, and no row is applied ("Release decision" above). This review changes no data.
The current tree carries every field that the rows name: for row 1,
`data/wall_charger_daily.csv` is tracked with its 24 dated rows. The table is a reference
for a later decision. "Breaks" lists what reads
the exact data today and needs a matching change.

| Rank | File | Proposed coarsening | Breaks or needs change | Effort and benefit |
|---|---|---|---|---|
| 1 | `data/wall_charger_daily.csv` | Remove the dated rows; publish the comparison result only (days compared, total kWh on each side, agreement, correlation) in an artifact a script writes | No script reads the file. The Wall Connector paragraph of `index.html` quotes its totals; `README.md` and `TECHNICAL.md` §3.12c describe it. The quoted figures then need a committed generator (§9 "a script per headline number") | Low effort. Removes dated per-day charging. Also resolves the tier question above |
| 2 | `data/quiet_night_floor.json` → `night_floor.daily_series` | Replace the 365 dated rows with month-level counts of excluded and kept nights and month-level medians (`monthly_median_kw` is already present); keep `july_boundary_nights` as counts | `quiet_night_floor.py` writes it; `report_tokens.py` reads `daily_series`; `test_quiet_night_floor.py` and `test_report_tokens.py` assert on it. Any chart drawn from the nightly series needs a monthly form | Medium effort. Removes the only published per-night presence proxy |
| 3 | `data/service_headroom.json` → `maximum_demand` timestamps | Keep month, weekday, hour of day, season and TOU period (already in `peak_coincident`); drop the day and minute from `timestamp_local`, `peak_timestamp_local`, `intervals_around_the_peak`, `dst_guard.*_at`, `independent_corroboration.at` | `service_headroom.py` and `test_service_headroom.py`. The DST guard needs the date internally; it can keep it in memory and publish the verdict | Medium effort. Removes the dated clock-time points (14 monthly peaks, the annual peak, five surrounding intervals, and the guard timestamps); the headroom figures do not change |
| 4 | `data/extra_results.json` → `ev_fleet` | Publish in-service year instead of the day; round odometers; drop trim; publish fleet totals in place of the per-vehicle `tesla_app_stats_12mo` location split | No script reads `purchased`, `odometer_mi` or `tesla_app_stats_12mo` (`grep` over `analysis/` returns none). `index.html` quotes the models, months, odometers and derived miles; annual-miles figures change if inputs are rounded, so round only the published copy | Low to medium effort. Weakens the vehicle-record and observation paths |
| 5 | Permission-to-operate date (`index.html`, `data/extended_results.json`, `data/nem3_grandfathering.json`) | Publish month and year | `extended_findings.py`, `nem3_grandfathering.py`, `lifetime_payback.py` and `report_tokens.py` read the intake field; many tests pin the string. The 20-year end date is already stated as approximate | Medium effort (wide test surface). Weakens the interconnection-record path. The field is tiered public-ok, so this is also a tier decision |
| 6 | Installation invoice total (`index.html`, `data/lifetime_payback.json` → `invoice_usd`) | Round, or state cost per watt | `lifetime_payback.py` and its tokens; the payback date is computed from the exact figure, so round only the published copy | Low effort. Weakens the installer-record path |
| 7 | `pvoutput_daily.csv`, `enphase_daily_production.csv`, `threeway_production_validation.csv`, `cleaning_study_daily.csv`, `cleaning_study_peaks_2024.csv`, `pvoutput_5min_sample.csv`, `pvoutput_yearly_2020-2025.csv` | Round daily kWh to whole numbers, or publish monthly totals with the daily series kept private | Seven generators read daily rows from the tracked copies (listed in the tables above); the three-way validation, soiling, degradation, clipping and uncertainty results are computed from the dated daily values. Rounding changes every downstream artifact; moving the files private ends CI reproduction of those results | High effort. Removes the strongest single linkage path. The largest evidence cost of any row here |
| 8 | Raw-input SHA-256 and byte sizes (`nbc_bill_reconciliation.json` → `sources`, `portable_solar_storage.json` → `provenance.input_sha256`) | Publish a keyed digest, or keep the plain digests in a private manifest | `nbc_bill_reconciliation.py`, `portable_solar_storage.py` and their tests; the staleness checks compare these digests | Medium effort. Removes a conclusive confirmation path that only a holder of the file can use |
| 9 | Bill tables (`bill_periods_*.csv`, `bill_tou_detail.csv`, `bill_gas_detail.csv`, `cca_generation_rates.csv`, `rate_vintages.csv`, `rate_rebilling_residuals.csv`, and the per-statement JSON) | Replace statement dates with ordinal period ids and keep period lengths; or shift all dates by a fixed private offset | Rate-vintage dating depends on true calendar dates: tariff changes take effect on real dates, and `rates_history.py`, `reprice_by_vintage.py`, `tou_audit.py`, `cca_bundled_counterfactual.py`, `bill_decomposition.py` and `parse_bills.py`'s reproduction gate all read them. An offset breaks the match to published tariff effective dates | Very high effort. Low benefit: a bill holder already knows the account, and amounts alone still match |
| 10 | `data/service_voltage.json` → per-day coverage rows | Publish coverage per source as totals and worst-day figures | `service_voltage.py`, `test_service_voltage.py`, `test_report_tokens.py` | Low to medium effort. Low benefit: the rows show collector uptime, not household activity |
| 11 | `data/soiling_results.json` and report prose: cleaning date | Publish month and year | `soiling_analysis.py`; `index.html` states the date; the difference-in-difference windows are centered on it, so only the published copy can be coarsened | Low effort. Low benefit alone |
| 12 | Report prose: reliability district name (`index.html`), "coastal airport gauge" | State the outage figure with the source document and without the district name | Report prose and its source citation; the figure needs its source to stay traceable (§0) | Low effort. Narrows location granularity from a district to the utility's coastal zone and the CCA territory |

Rows 1 to 4 remove dated activity and cost little evidence. Rows 5 to 8 reduce linkage and
change intake tiers or reproduction mechanics. Rows 7 and 9 trade directly against the
project's evidence rule, because the dated values are the evidence that the published
figures reproduce from.

## Limits of this review

- It reads the current tree. It does not enumerate what earlier commits published.
- It does not test any linkage against an outside record. Uniqueness statements describe
  the precision and count of published values, not a measured match rate.
- It does not assess images, the rendered charts, or file metadata.
- It classifies by field, not by value. A coarser field can still be narrow in a small
  population; the size of the population that shares this household's utility zone, CCA,
  array and vehicles is not determined.
