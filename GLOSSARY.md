# Glossary

Plain-English definitions of every term of art used in this home-energy analysis (the report in `index.html` and its companion docs), written for homeowners rather than engineers; terms link to authoritative public sources where available.

---

## Billing, rates & tariffs

**AB 205 fixed charge (income-graduated fixed charge)** — The 2022 California law, implemented by CPUC Decision D.24-05-028, that restructured residential electric bills around a flat monthly fixed charge (with income-based CARE/FERA discounts) offset by lower per-kWh rates. For SDG&E it took effect as the $24.15/month Base Services Charge billed from October 2025, and it is already in this report's bills and model. [CPUC Decision D.24-05-028](https://docs.cpuc.ca.gov/PublishedDocs/Published/G000/M531/K686/531686019.PDF)

**Avoided Cost Calculator (ACC)** — The CPUC's official hourly model of what a unit of customer generation saves the grid; it sets the export credit values under the Net Billing Tariff. This report prices its NEM 2.0 grandfathering value and the battery's NBT-era marginal value against SDG&E's hourly ACC-derived export-pricing table (`analysis/nem3_grandfathering.py`); a flat 3–8¢/kWh bracket remains in use only as a supplementary sensitivity check for the battery figures (`extended_findings.py`'s `nbt_2039`). [CPUC: Avoided Cost Calculator](https://www.cpuc.ca.gov/industries-and-topics/electrical-energy/demand-side-management/energy-efficiency/idsm)

**Base Services Charge (BSC)** — A fixed charge of about $0.79 per day that every SDG&E residential customer pays just for being connected, regardless of how much energy is used. Because all residential plans now carry the same BSC, it doesn't affect which plan is cheapest. [SDG&E: electric billing & the BSC](https://www.sdge.com/electric-billing)

**Baseline allowance** — A monthly amount of energy priced at the lowest tier, set by your climate zone, the season, and your billing-cycle length. It matters on tiered plans; the EV plans in this report don't use it. [SDG&E baseline allowance calculator](https://www.sdge.com/baseline-allowance-calculator)

**California Climate Credit** — A credit (roughly $40–80) applied automatically to California utility bills about twice a year, funded by the state's carbon cap-and-trade program. It reduces what you pay out of pocket but isn't a usage charge, so this report tracks it separately. [CPUC: California Climate Credit](https://www.cpuc.ca.gov/consumer-support/financial-assistance-savings-and-discounts/california-climate-credit)

**CCA (Community Choice Aggregation)** — A program that lets cities buy electricity on behalf of their residents instead of the utility doing it. The utility (SDG&E) still delivers the power and sends the bill; only the "generation" line changes. [CalCCA](https://cal-cca.org)

**CEA (Clean Energy Alliance)** — The CCA serving several North San Diego County cities; it is this home's generation provider. Its "Clean Impact Plus" product is the specific offering shown on the bills. [Clean Energy Alliance](https://thecleanenergyalliance.org)

**Climate zone** — SDG&E divides its territory into Coastal, Inland, Mountain, and Desert zones, which set the baseline allowance (milder zones get smaller allowances). This home is in the Coastal zone. [SDG&E climate zone map](https://www.sdge.com/baseline-allowance-calculator)

**EECC (Electric Energy Commodity Cost, "bundled generation")** — SDG&E's own price for the energy itself, charged to customers who have *not* switched to a CCA. "Bundled" means SDG&E supplies both delivery and generation. [SDG&E total electric rates](https://www.sdge.com/total-electric-rates)

**Grandfathering** — Being allowed to stay on an old, more favorable set of rules after the rules change for new customers. This home's solar is grandfathered on NEM 2.0 for about 20 years from its 2019 turn-on date. Before annual settlement, the modeled annual total under the current Net Billing Tariff is **$2,106.33–$2,458.39 per year** higher than under NEM 2.0, re-billing the same measured year against SDG&E's hourly export-pricing table. Annual settlement is not modeled, so this is not a payable-bill difference, and the settled value is not determined. The range has one source: whether the export credit includes SDG&E's bundled Generation component (the household's usage data is not the source of the range). [CPUC: NEM and Net Billing](https://www.cpuc.ca.gov/industries-and-topics/electrical-energy/demand-side-management/customer-generation/net-energy-metering-and-net-billing)

**kWh vs kW** — A kilowatt (kW) is a *rate* of energy use, like speed; a kilowatt-hour (kWh) is an *amount* of energy, like distance traveled. Running a 1 kW appliance for one hour uses 1 kWh. [EIA: measuring electricity](https://www.eia.gov/energyexplained/electricity/measuring-electricity.php)

**NBT (Net Billing Tariff) / Solar Billing Plan** — The rules for California solar systems connected since April 2023 (sometimes called "NEM 3.0"). Exports are credited at the grid's "avoided cost" (often 3–8¢/kWh) instead of near-retail rates, which is why keeping NEM 2.0 status matters. [CPUC: NEM and Net Billing](https://www.cpuc.ca.gov/industries-and-topics/electrical-energy/demand-side-management/customer-generation/net-energy-metering-and-net-billing)

**NEM 1.0 / NEM 2.0 (Net Energy Metering)** — Older solar billing rules under which energy you export to the grid earns credits at close to the full retail rate. NEM 2.0 (this home's version) requires a time-of-use plan and separately bills small "non-bypassable charges" (~2.1¢/kWh at this model's rates). See the NBC entry for the interval rule. [CPUC: NEM and Net Billing](https://www.cpuc.ca.gov/industries-and-topics/electrical-energy/demand-side-management/customer-generation/net-energy-metering-and-net-billing)

**Net metering true-up / relevant period** — Solar customers' energy charges and export credits accumulate on a running ledger over a 12-month "relevant period," then settle in one annual "true-up" statement. Monthly bills during the year mostly collect fixed and non-bypassable charges. [SDG&E: net energy metering](https://www.sdge.com/more-information/customer-generation)

**Netted export rate** — The monthly energy settlement value of an exported kWh when it cancels an imported kWh in the same billing month and the same time-of-use period: the full energy price of that period (delivery plus generation plus PCIA), which in this home's weekday-midday super-off-peak cell is 10.4–10.6¢. It is the higher of the two ways a NEM 2.0 export can settle. The other is the surplus credit (7.6¢ summer, 7.8¢ winter in that same cell), paid only once a period's ledger has already gone net-negative for the month, so there is no import left to cancel. `analysis/rates.py` computes the two as `energy()` and `credit()`; §8 of the report brackets a whole year of exports between them, with the day-type assumption that bracket rests on stated there. Both rates describe monthly energy settlement only. The model separately charges NBC on positive physical interval net; a change in physical flows can change that charge. See the NBC entry.

**Non-bypassable charges (NBC)** — Charges that fund public programs, including low-income assistance, efficiency, nuclear decommissioning, and the state wildfire fund. SDG&E’s NEM-ST tariff bases them on consumption net of exports within each metered interval, aggregated monthly. Exports in another interval do not cancel those charges. The canonical model uses `max(Consumption − Generation, 0)` in each physical interval. Across 16 covered bill periods, reconstructed NBC usage differs from printed usage by −0.995 kWh in total, with a maximum absolute period difference of 1.56 kWh (`data/nbc_bill_reconciliation.json`). Exact utility interval mapping, precision, and grouped rounding remain unresolved. [NEM-ST, SC 1(f)](https://tariffsprd.sdge.com/view/tariff/?bookId=ELEC&tarfKey=871&utilId=SDGE)

**On-peak / off-peak / super-off-peak** — The three price windows on SDG&E's time-of-use plans. On-peak (4–9pm daily) is the most expensive (61–87¢/kWh all-in on this home's plan); super-off-peak (overnight, plus weekday 10am–2pm on the EV plans) is the cheapest (~12.5¢); off-peak is everything in between (~51¢ here). [SDG&E pricing plans](https://www.sdge.com/residential/pricing-plans)

**Franchise fee (equivalent surcharge)** — A line item (1.10% of a base charge) that both bundled and CCA customers pay, funding the fee cities collect for utility use of public rights-of-way. On this home's bills the base changes with the provider: on bundled service it's 1.10% of the small Wildfire Fund Charge alone ($8.07 → $0.09 on the 2024-06-27 statement); on CCA service, renamed "Franchise Fee Equivalent Surcharge," it's 1.10% of a much larger figure ($189.93 → $2.09 on the 2026-07-02 statement). California CCAs generally collect a franchise-fee-equivalent surcharge on generation revenue because that revenue no longer flows through the utility once a customer enrolls. What the $189.93 base reconciles to on this statement is not determined (it doesn't match any single printed subtotal), so that mechanism is offered as context. On these two statements the CCA-era fee is $2.00 higher. Its total across all statements is not determined.

**PCIA (Power Charge Indifference Adjustment)** — A per-kWh "exit fee" CCA customers pay SDG&E to cover long-term power contracts the utility signed before they left. It keeps remaining bundled customers from bearing those legacy costs alone. It shows up as its own line only on CCA bills; bundled customers pay a PCIA-equivalent too, folded into the single bundled generation charge; a bundled statement says so in its own text ("$1.97 of your Electricity Generation Charge is your bundled PCIA charge"). [CPUC: PCIA](https://www.cpuc.ca.gov/industries-and-topics/electrical-energy/electric-costs/power-charge-indifference-adjustment)

**Plan names (EV-TOU-5, EV-TOU-2, TOU-DR1, TOU-DR2, TOU-DR-P, TOU-ELEC, DR)** — SDG&E's residential rate plans. The "EV" plans offer very cheap super-off-peak power for overnight vehicle charging; the "TOU-DR" plans are general time-of-use plans; DR is the old tiered (non-TOU) plan, which NEM 2.0 customers can't use. [SDG&E pricing plans](https://www.sdge.com/residential/pricing-plans)

**Rate escalation** — The assumed yearly percentage increase in electricity prices that a payback scenario applies. Each escalation rate that a payback scenario in this report applies is assumed; no artifact derives one from this household's bills. The fitted trends of delivery rates and of the delivery spread describe past bills and are not escalation inputs. A higher assumed rate shortens the escalated battery payback estimates; a simple payback does not use it, and the rooftop solar payback values past production at historical rates.

**Rate vintage** — The edition of the rate tables used to compute a dollar figure. This report's model uses June 2026 rates. Historical delivery rates and fixed charges explain part of the difference from actual bills. Missing historical rates and other unresolved terms prevent a complete explanation. Use actual bills for absolute spending; model differences remain conditional savings estimates. See [the bill audit](index.html#s10) and `data/reprice_by_vintage.json`.

**Signed credit balance before settlement** — The sum of a year's signed monthly balances from the billing model: charges count as positive and export credits count as negative. It is not a payable bill. The model applies no annual true-up, no forfeiture of unused credits, no minimum charge and no payment for net surplus. When the balance falls below the year's fixed charges, the amount the household pays is not determined. The tariff stress test, the grandfathering range, the charging-shift scenarios and the package results report this quantity (`data/tou_structure_stress.json`, `data/nem3_grandfathering.json`, `data/behavior_rebuild.json`, `data/package_results.json`). A saving from those models is a change in this balance, not a payable-bill reduction.

**Matched price basis** — A comparison in which both fuels are priced at rates from the same date. The electrification results are published two ways: with electricity at June 2026 rates and gas at each historical statement's own rates (two vintages), and on a matched basis with gas repriced at the rates in force on the date the electricity rates took effect, read from the segment of the gas statement that covers that date. The matched basis applies one summer gas price to therms burned mostly in winter, so it is not a forecast (`data/heat_pump_conversion.json`, `price_basis`).

**Reduce Your Use / demand-response events** — Occasional utility-called days (on plans like TOU-DR-P) when customers pay a steep surcharge (~$1.16/kWh) for use during the event window, in exchange for lower rates the rest of the year. [SDG&E pricing plans](https://www.sdge.com/residential/pricing-plans)

**Therm** — The billing unit for natural gas, roughly the energy in 100 cubic feet of gas (about 29 kWh of heat). This home uses ~343 therms/yr, mostly for winter space heating. [EIA: energy units & calculators](https://www.eia.gov/energyexplained/units-and-calculators/)

**TOU (time-of-use)** — Any rate plan where the price per kWh depends on the time of day and season rather than being flat. The whole strategy of this report (charge the EV overnight or midday, avoid 4–9pm) comes from TOU price differences. [SDG&E pricing plans](https://www.sdge.com/residential/pricing-plans)

**UDC (Utility Distribution Company, "delivery")** — SDG&E in its role as owner of the wires: the delivery portion of each kWh's price. Every customer pays UDC delivery charges regardless of who supplies the generation. [SDG&E rates & regulations](https://www.sdge.com/rates-and-regulations)

---

## Solar & hardware

**ANSI C84.1 Range A** — The normal service-voltage range: 114–126 V for nominal 120 V service, and 228–252 V for nominal 240 V service. Service limits differ from equipment utilization limits and address sustained voltage. This definition uses [PG&E's *Voltage Tolerance Boundary*, July 2018, pages 1–2](https://www.pge.com/assets/pge/docs/contact-us/report-an-issue/Voltage_Tolerance.pdf), a utility interpretation that does not identify the ANSI edition. The full standard was not obtained. Rounded gateway samples within this range do not establish calibrated service-point compliance or rule out events between samples. See the [service-voltage study](research/service-voltage.md).

**Capacity factor** — Actual annual energy output divided by what the system would make running at full rated power 24/7. This array's calculated capacity factor is ~18.7%; that value does not establish equipment health. [Wikipedia: capacity factor](https://en.wikipedia.org/wiki/Capacity_factor)

**Clipping** — An inverter limits AC output when available DC power exceeds its conversion limit. This array has a 9.45 kW AC ceiling. The archived sample does not establish full-year clipping loss or component health.

**CT (current transformer) / consumption metering** — Small clamp sensors on the home's wiring that let the solar gateway measure whole-home usage, not just solar production. The saved SAM exports do not establish whether this home has independent consumption CTs.

**DC vs AC rating** — Panels are rated in DC watts (here 10,050 W); inverters cap output in AC watts (here ~9,450 W). A modest DC-over-AC ratio is normal design, since panels rarely hit their lab-rated maximum on a roof.

**Degradation** — The slow decline in panel output with age. Fitting this array's size-normalized yearly output for 2021–2025 gives a naive trend of 1.3–1.8%/yr of decline (`data/gross_import_decomposition.json`). That metric is not weather-normalized, and a single measured cleaning swung production 11.8%, so the true ageing rate is not determined here. These records do not establish component health. See [§9 of the report](index.html#s9) for the full workup.

**Enphase Enlighten** — The monitoring website/app for Enphase solar systems, showing per-panel production; the source of this report's hourly consumption and daily production data. Other brands (SolarEdge, Tesla, SMA) have equivalents. [Enphase Enlighten](https://enlighten.enphaseenergy.com)

**Microinverter** — A small inverter mounted under each solar panel that converts that one panel's DC power to household AC, instead of one big central inverter for the whole array. Each panel operates and reports independently. [Wikipedia: solar micro-inverter](https://en.wikipedia.org/wiki/Solar_micro-inverter)

**Performance ratio (PR)** — The standard solar-industry normalization metric: actual AC energy delivered divided by what the array would deliver at its rated efficiency under the actual plane-of-array irradiance it received, beyond size and day count. It is what lets you compare a cloudy year to a sunny one on equal footing. This repo has no measured irradiance record for this array (no on-site pyranometer, no purchased satellite-irradiance feed), so a true PR is not determined here. `analysis/gross_import_decomposition.py` uses these study inputs: a deterministic Haurwitz clear-sky model (solar geometry only, no cloud cover) to normalize for day length and sun angle, day-matched calendar-window comparisons that use each year's own measured data to sidestep the missing irradiance series, and an empirically fitted ambient-temperature sensitivity as a magnitude check. Each is labeled when used. [Wikipedia: photovoltaic system performance](https://en.wikipedia.org/wiki/Photovoltaic_system_performance)

**PTO (permission to operate)** — The utility's formal green light to switch on a new solar system, after inspection and paperwork. The PTO date (here December 2019) starts the clock on NEM grandfathering. [SDG&E customer generation](https://www.sdge.com/more-information/customer-generation)

**PVOutput** — A free public website where solar owners publish their systems' output; it provides this report's multi-year production record; independence from other production feeds is unresolved. [pvoutput.org](https://pvoutput.org)

**Rule 21 (interconnection)** — The CPUC tariff governing how customer solar and battery systems connect to the utility grid. A battery under a non-export agreement needs the applicable interconnection change before it can export in a virtual power plant. Storage-only additions ordinarily keep the remaining NEM 2.0 term under NEM-ST SC 9(d). Customers who apply and have an SGIP reservation accepted on or after June 4, 2024 must move to NBT, with two exceptions. The exceptions cover Residential Solar and Storage Equity and low-income-qualified Equity Resiliency residential customers. Check the exact connection and incentive category. [CPUC: Rule 21 interconnection](https://www.cpuc.ca.gov/industries-and-topics/electrical-energy/infrastructure/rule-21-interconnection); [Current SDG&E Rule 21](https://tariffsprd.sdge.com/view/tariff/?bookId=ELEC&tarfKey=96&utilId=SDGE); [NEM-ST SC 9(d), sheet 28, effective September 3, 2024](https://tariffsprd.sdge.com/view/tariff/?bookId=ELEC&tarfKey=871&utilId=SDGE).

**SAM 8760** — An Enphase export used as hourly load in this study: 8,760 values, one per hour (24 × 365). The saved files do not establish the physical sensing point or installed CT configuration. NREL's System Advisor Model uses this format. [NREL SAM](https://sam.nrel.gov)

**Self-consumption vs export** — Solar energy used inside the house the moment it's made (full retail value) versus surplus sent to the grid (credited at lower export rates). This home exports 60% of its production; 63% of those exports leave in the 10am–2pm window, the timing mismatch the report addresses.

**Soiling** — Dirt, dust, and grime on panels that blocks sunlight and cuts output until rain or a cleaning washes it off. The archived study estimates 0.45–2.4% lost per dry month; those estimates do not establish future cleaning payback. [Wikipedia: soiling (solar energy)](https://en.wikipedia.org/wiki/Soiling_(solar_energy))

**Specific yield** — Annual production per kW of installed panels (kWh/kW/yr), which lets you compare systems of different sizes. The report's 1,642 kWh/kW/yr uses recorded production and the array's stated DC capacity.

**V2H (vehicle-to-home)** — Future capability for an EV to power the house from its own battery. Relevant because a car's 60–100 kWh pack dwarfs any wall battery and would change the storage math.

---

## Batteries & storage

**Arbitrage** — Buying (or storing) energy when it's cheap and using it when it's expensive. A home battery earns most of its keep by storing ~12–14¢ energy and displacing 51–87¢ grid imports.

**Cycle** — One full charge-and-discharge of the battery's capacity. Warranties typically assume about one cycle per day; the recommended dispatch here runs ~1.0 cycle/day.

**Dispatch policy (evening-only / two-window / price-aware)** — The rules that decide *when* the battery charges and discharges. Evening-only covers just the 4–9pm peak; two-window adds the morning shoulder; price-aware discharges against every import priced above what the stored energy cost, and stores surplus only where the export it gives up is cheaper than the import that kWh can serve. Price-aware is worth ~$746/yr more than evening-only here ($2,464 against $1,718, `data/battery_dispatch_policies.json`), under the simulated rules. This comparison does not establish that a product controller supports those rules.

**DSGS (Demand Side Grid Support)** — A California Energy Commission program that pays customers, including home-battery owners enrolled through their manufacturer's virtual power plant, for reducing load or exporting during summer grid emergencies. The dated DSGS backtest is separate from CEA Battery Bonus and does not establish household eligibility for either program. A household enrolls through one of ~14 anonymized VPP aggregations, so this report backtests it per aggregation: against the 2025 event calendar and this household's own measured load, a hypothetical Powerwall 3 would have net-earned **$97–$213** across the 14 individual aggregation schedules over the observed 2025-07-24–2025-10-30 partial season (not an annual figure; measured on the unconditional-charge dispatch, not the published one; 20% reserve assumption; every 2025 event hour was a mandatory monthly test; July 2025 is excluded from revenue because its event hours straddle the measured window). The all-aggregations union figure, $138.52, sits inside that range. A full-season or annual figure is not determined, so the report treats DSGS as an amount added on top of the battery's own arbitrage payback and keeps it out of the payback-year figure. The CEC's 2026-season restriction applies to aggregators, not households: it freezes which VPP aggregators may participate (those active in October 2025) and caps each one's 2026 payment at its own October-2025 share of program funds, which discourages adding new sites without barring a household from joining an aggregator that already qualifies. Whether this household's own aggregator would accept a new enrollment is not determined from the public, anonymized CEC data. [CEC: Demand Side Grid Support Program](https://www.energy.ca.gov/programs-and-topics/programs/demand-side-grid-support-program)

**ELRP (Emergency Load Reduction Program)** — A CPUC demand-response pilot paying roughly $2/kWh for load reduction or battery export during called grid-emergency events. The Tesla–SDG&E ELRP virtual power plant closed to new enrollment in 2024, so it counts $0 in this report's battery revenue survey. [CPUC: ELRP](https://www.cpuc.ca.gov/elrp)

**Knee (sizing curve)** — The first tested capacity whose increment exceeds the warranty period in marginal payback. The test compares added storage against the previous grid point, using the Powerwall 3's 10-year warranty term. The model sweeps capacity from 5 to 40 kWh and prices each increment against a cost model fit to two same-power Tesla configurations. It lands at 20 kWh here in both the current and post-EV-fix scenarios; no shipping product sits exactly there (13.5 kWh undershoots it, 27 kWh overshoots it). The result screens bill savings under these assumptions; it does not price resilience.

**Optimality gap** — The dollar or percentage difference between a simulated dispatch policy and the best possible schedule on the same hardware and measured year. It bounds the extra modeled saving within those model assumptions. A linear program supplies the schedule that minimizes the modeled annual balance. Compared with the simulated price-aware policy, it gives a $79.47/yr gap (3.2% of the simulated policy's own saving). The simulated policy captures 96.9% of the theoretical maximum at this hardware. This does not establish a shipping controller's performance.

**Perfect-foresight dispatch** — A battery schedule computed with full, error-free knowledge of an entire year's consumption and solar production in advance. It is the theoretical ceiling any controller on the same hardware could reach, used here to bound how much a smarter controller (or a real day-ahead forecast) is worth. Computed as a linear program that minimizes the exact monthly NEM-netting bill (a per-kWh price-arbitrage proxy can bill worse), verified by re-billing its own output through the same canonical billing engine used everywhere else in this report.

**Powerwall 3 (PW3)** — Tesla's current home battery (13.5 kWh storage, 11.5 kW output, expandable), used as the reference hardware in this report's simulations. Enphase's IQ Battery line is the modeled alternative. [Tesla Powerwall](https://www.tesla.com/powerwall)

**Round-trip efficiency** — The fraction of energy put into a battery that comes back out after charging and inverter losses. It is modeled here at 90% in the canonical home-storage study (store 10 kWh, get back 9). The separate exploratory portable study assumes 85% for its matched home and portable batteries. These are model assumptions, not measured product efficiencies.

**State of charge (SOC)** — How full the battery is right now, as a percentage. Outage-endurance figures depend on the SOC when the power goes out. [Wikipedia: state of charge](https://en.wikipedia.org/wiki/State_of_charge)

**VPP (virtual power plant)** — A fleet of home batteries (or other flexible resources) coordinated by software to act like a single power plant, discharging together during grid events in exchange for payments to each owner. Here it is the enrollment vehicle for DSGS: Tesla's app aggregates Powerwalls and passes the program credits through. [Tesla: Virtual Power Plant](https://www.tesla.com/support/energy/virtual-power-plant)

---

## Grid & markets

**Average emissions rate** — The grid-wide average kg CO₂ per MWh generated at a given time, computed from every generation source dispatched in that period; it is what `carbon_fullyear.py` computes from CAISO's public hourly CO₂-by-source and demand data. It answers "how clean is the grid mix right now"; the question "what happens if I add or remove one more kWh of demand" needs the marginal rate below. [CAISO emissions](https://www.caiso.com/todays-outlook/emissions)

**CAISO (California Independent System Operator)** — The nonprofit that runs California's high-voltage grid and wholesale electricity market, and publishes real-time data on demand, supply, and emissions. This report's grid-carbon numbers come from its public "Today's Outlook" data. [CAISO Today's Outlook](https://www.caiso.com/todays-outlook)

**Duck curve** — The shape of California's daily grid demand after subtracting solar: a midday belly (lots of sun) and a steep evening neck (sun sets while demand peaks). It explains why midday power is cheap and clean while 4–9pm is expensive. [DOE: confronting the duck curve](https://www.energy.gov/eere/articles/confronting-duck-curve-how-address-over-generation-solar-energy)

**Grid carbon intensity** — How much CO₂ is emitted per unit of grid electricity (kg CO₂/MWh), which varies by hour. Measured from CAISO data across 364 of the analysis year's 365 days, the solar-midday window (10am–2pm) averages 109.1 kg CO₂/MWh against 270.1 overnight (midnight–6am), about 2.5× cleaner, comparing window average to window average; a single-hour comparison gives a different number (`data/carbon_fullyear_results.json`). [CAISO emissions](https://www.caiso.com/todays-outlook/emissions)

**Marginal emissions rate** — The emissions change per added or removed unit of electricity demand at a given time. It depends on which generating resources respond, rather than the average mix of all generation. This report does not compute a marginal rate. The CAISO "Today's Outlook" history endpoints used by `carbon_fullyear.py` do not supply one. `carbon_dispatch_tradeoff.py` reads that study's committed average-intensity output, `data/caiso_hourly_intensity.csv`. The average-carbon result therefore does not establish the size or direction of a marginal day/night difference. [WattTime: what is marginal emissions](https://www.watttime.org/aer/what-is-marginal-emissions/)

**PSPS (Public Safety Power Shutoff)** — A deliberate, pre-announced utility shutoff during dangerous fire weather, concentrated in high fire-threat districts. Coastal urban circuits like this home's sit outside those tiers (the December 2024 PSPS added roughly zero coastal outage minutes), which is why this report prices resilience low here. [CPUC: PSPS](https://www.cpuc.ca.gov/psps/)

**SAIDI / SAIFI** — The standard utility reliability indices (defined by IEEE Standard 1366): SAIDI is the average outage minutes per customer per year, SAIFI the average number of interruptions per customer. Read from SDG&E's Electric System Reliability Annual Report, they turn "what is backup worth?" into an expected outage-hours-per-year figure (~1–2.5 h/yr for this coastal district). [CPUC: electric reliability reports](https://www.cpuc.ca.gov/industries-and-topics/electrical-energy/infrastructure/electric-reliability)

---

## Home loads & electrification

**Degree-days (CDD/HDD)** — A weather yardstick: each degree the day's average temperature sits above 65°F adds one cooling degree-day (CDD); below 65°F, one heating degree-day (HDD). They let the report estimate how much of the bill is air conditioning and predict hot-vs-mild-summer costs. [EIA: degree-days](https://www.eia.gov/energyexplained/units-and-calculators/degree-days.php)

**Electrification** — Replacing gas appliances, such as a water heater or furnace, with electric appliances. This report's heat-pump savings depend on appliance gas shares, operating hours, efficiency, electrical fit, and the replacement cost comparison. The water heater's gas share and the furnace's hourly heating schedule remain unmeasured, so the report gives the furnace payback for each heating-schedule case it prices. The preferred installation order of the two appliances is not determined: annual savings do not set a dated order. The model does not establish an unconditional purchase recommendation. See [the appliance cases](index.html#wh-real-interval).

**Electrification dividend** — This report's term for the money saved by driving on electricity instead of gasoline: the measured home-charging cost (plus estimated supercharging) versus what the same miles would cost at the cited state gasoline price and fleet fuel economy. It is about $3,191/yr here today, rising toward ~$4,429/yr once all charging lands super-off-peak.

**HPWH (heat-pump water heater)** — A water heater that moves heat from the surrounding air into the tank rather than making heat directly, using roughly a third the energy of a standard electric unit. On a super-off-peak timer it can run largely on cheap overnight power, with a second solar-coincident window on weekdays (10am–2pm). Most of the cheap running time is overnight, since super-off-peak on this tariff is 00:00–06:00 daily plus that midday slice. [DOE: heat pump water heaters](https://www.energy.gov/energysaver/heat-pump-water-heaters)

**Phantom load / always-on baseload** — Power the house draws around the clock even when "nothing" is on: refrigeration, pool pumps, chargers, standby electronics. This home's overnight floor is a median 1.03 kW, which held across the year costs about $3,155/yr priced against the hourly price map and $3,194/yr through a full NEM re-bill. A meter cannot tell you how much of that floor can be switched off, so the report measures the rate of return per 100 W removed.

**Pre-cooling** — Running the A/C hard during cheap midday hours (often on your own solar) so the house coasts through the expensive 4–9pm window with the thermostat eased up.

---

## Electrical service & panel

*Section numbers in this group follow the 2020 National Electrical Code (NFPA 70). Earlier and later editions renumber and reword some of them.*

**AHJ (authority having jurisdiction)** — Whoever actually enforces the electrical code where you live: usually the city or county building department and its inspector. Code sections that say a method is allowed "where acceptable to the authority having jurisdiction" mean the inspector can decline your evidence, so a calculation done at home is a scoping exercise until they sign it.

**Backfeed breaker** — A breaker that carries power *into* the panel instead of out to a load, the one a solar inverter or a battery connects through. Both its rating and its position on the busbar matter, because the bar has to carry the utility's supply and the backfed supply at the same time. The 120% busbar rule turns on where it sits and on 125% of the inverter's output current rather than on the breaker's own rating; the sum-of-breakers alternative counts the rating. Changing it is the kind of change Rule 21 interconnection paperwork covers.

**Existing-dwelling load calculation** — Sizing a service from what a house has actually drawn rather than from what its equipment could theoretically draw. The paper route (the standard method in Article 220 Part III, or the optional dwelling-unit calculation in NEC 220.82) adds up nameplate ratings and applies fixed demand factors, assumed diversity, since not everything runs at once. The existing-dwelling method (NEC 220.87) replaces that assumption with measurement: real recorded demand from the meter. For a house with a year of interval data the measured route is both easier and tighter, because the assumed factors are deliberately conservative.

**MCA (minimum circuit ampacity)** — The current a piece of equipment's branch circuit must be able to carry, printed on the appliance's nameplate (heat pump, heat-pump water heater, EV charger). It already includes the code's continuous-load margin, so it runs above the appliance's actual running current. It is the figure you add to an existing load when checking whether a new appliance fits the service.

**NEC 220.87 ("Determining Existing Loads")** — The code section that lets an existing dwelling's calculated load be taken from metered history instead of a nameplate tally. The main route, 220.87(1), uses the maximum demand data for a 1-year period; that demand at 125% plus the new load must not exceed the ampacity of the feeder or the rating of the service, and the feeder or service must carry the overcurrent protection required by 240.4 and 230.90 respectively. An Exception permits a maximum demand continuously recorded over a minimum 30-day period at 15-minute intervals where a year of data is not available, but that Exception is not permitted if the feeder or service has a renewable energy system (solar photovoltaic or wind electric) or employs any form of peak load shaving. A house with solar therefore has no 30-day shortcut and needs the full year, which is what utility interval data gives you. Whether the record you bring counts as acceptable evidence is still the inspector's call under the code's general meaning of *approved*, not a condition written into this section. [NFPA 70 (National Electrical Code)](https://www.nfpa.org/codes-and-standards/nfpa-70-standard-development/70)

**NEC 705.12(B)(3)(2) (the "120% busbar rule")** — The limit on how much backfed solar or battery current a panel can accept: 125% of the power source's output circuit current plus the rating of the overcurrent device protecting the busbar (the main breaker) may not exceed 120% of the busbar's ampacity, and the two sources must sit at opposite ends of a bus that carries loads. The 20% allowance exists because supply from both ends never fully stacks on any one span of bar. Older editions counted the backfeed breaker's rating rather than 125% of source current; since a breaker is sized at or above that figure and rounded up to a standard size, the old form is the stricter of the two and still turns up on worksheets. [NFPA 70 (National Electrical Code)](https://www.nfpa.org/codes-and-standards/nfpa-70-standard-development/70)

**NEC 705.12(B)(3)(3) (the "sum of breakers" rule)** — The alternative to the 120% rule: the ampere ratings of all overcurrent devices on the panelboard, load devices as well as supply devices, excluding the one protecting the busbar, added up must not exceed the busbar's ampacity. It sets no requirement about where the backfeed sits, but because it counts the load breakers too, a fully populated house panel rarely passes it. A third option, 705.12(B)(3)(1), requires 125% of the source's output circuit current plus the rating of the overcurrent device protecting the busbar to stay within the busbar's ampacity, with no opposite-end condition and no 20% allowance. [NFPA 70 (National Electrical Code)](https://www.nfpa.org/codes-and-standards/nfpa-70-standard-development/70)

**Noncoincident loads (NEC 220.60)** — Loads that cannot run at the same time (an A/C compressor and an electric furnace, say), of which only the largest is counted in a load calculation. The rule has a second half: if a motor or air-conditioning load is part of the noncoincident load and is not the largest of them, 125% of either the motor load or the air-conditioning load, whichever is larger, is used in the calculation. Measured demand data settles which loads actually coincide instead of leaving it to assumption.

---

## Money & incentives

**ITC (Investment Tax Credit)** — The federal tax credit (30% for this system's 2019 vintage) for solar and battery purchases; it expired for residential systems at the end of 2025, so this report's battery math assumes no ITC. [IRS: Residential Clean Energy Credit](https://www.irs.gov/credits-deductions/residential-clean-energy-credit)

**NPV (net present value)** — The value today of a stream of future savings, after discounting because a dollar later is worth less than a dollar now. A positive NPV means the investment beats the chosen discount rate. [Wikipedia: net present value](https://en.wikipedia.org/wiki/Net_present_value)

**SGIP (Self-Generation Incentive Program)** — California's rebate program for home batteries (~$200/kWh in the tier once relevant here). Its general-market budget closed December 31, 2025, so this report's battery math counts no SGIP; the remaining budgets serve income-qualified equity and resilience customers. [SGIP program site](https://www.selfgenca.com)

**Simple payback** — Complete purchase cost divided by that purchase's own modeled annual saving. In this report that saving is a change in a modeled balance before settlement, not a payable-bill reduction. The ratio excludes interest, discounting, and rate changes. Hardware payback excludes free behavior savings. An added component needs its own incremental cost and saving. Assumed-cost payback does not establish actual payback or equipment life; this report also gives NPV.

---

## Methods, data & statistics

**Clear-sky normalization** — Dividing solar output by a theoretical clear-sky value from the Haurwitz model. This index accounts for sun angle and day length. It does not measure clouds or isolate weather, soiling, and aging. A change in the index alone does not establish the cause.

**Counterfactual** — A "what if" version of the year (the same house with no solar, say, or with the EV charged at better times), re-billed under the same rules so the difference isolates one change's dollar value.

**Diff-in-differences (difference-in-differences)** — Comparing the before-vs-after change in the year something happened (the 2024 panel cleaning) against the same calendar window in normal years, so seasonal decline doesn't get mistaken for the cleaning's effect. [Wikipedia: difference in differences](https://en.wikipedia.org/wiki/Difference_in_differences)

**Green Button data** — A standardized download of your own detailed meter data (here, 15-minute electric imports/exports) available from your utility's website. It is the raw material for this entire analysis. [Green Button](https://www.greenbuttondata.org)

**Interval data** — Meter readings recorded in short fixed steps (15 minutes here) rather than monthly totals, making it possible to price every slice of the day under any rate plan.

**Measured / modeled / estimated** — This report's three evidence labels. **Measured** means a value comes from meters, bills, or checked source records. **Modeled** means a calculation uses stated physical, billing, or dispatch assumptions. The label does not establish complete bill reconciliation, product support, or tariff accuracy. **Estimated** means approximate inputs or limited observations support the result; read its stated limits. The bill audit describes the unresolved model-versus-actual difference.

**Compliance scenario** — A modeled case that answers "what is the modeled balance if this share of the load moves", not "can the household move it". The EV-shift scenarios move charging energy into super-off-peak intervals under two constraints only: a destination cap per 15-minute interval and energy conservation. The cap is the charger's power. It counts the EV charging already in the interval and the shifted energy placed there; it does not cap the whole import of the interval. They enforce no trip deadline and do not model whether a vehicle is at home. The house-load scenarios use an assumed share, identify no appliance, and apply the same cap to the shifted house load as an assumption. Shifted load that lands in an interval with recorded export reduces that export before it raises import; the model assumes the two coincide inside the interval (`data/behavior_rebuild.json`, `scenario_assumptions`).

**Archived record** — A stored value that its script copies through unchanged and does not recompute. A byte-identical regeneration of an archived record shows only that the copy is exact; it is not evidence that the value is still current (`data/extra_results.json`, `provenance`).

**Monte Carlo** — Running a calculation thousands of times with the uncertain inputs randomly varied, to see the range of plausible outcomes rather than one number; used here for a conservative battery-payback range. [Wikipedia: Monte Carlo method](https://en.wikipedia.org/wiki/Monte_Carlo_method)

**Non-intrusive load monitoring (NILM)** — Estimating individual appliance use from a shared whole-home electricity measurement. Power changes can suggest appliance on/off events, but overlapping loads and variable power can make separation uncertain. A stored sampling interval alone does not establish detection accuracy; independent appliance measurements must test it. [Hart: technical overview](https://www.georgehart.com/research/nalm.html), [Batra et al.: NILMTK](https://arxiv.org/html/1404.3878).

**Weather normalization** — A calculation that accounts for weather differences between periods. Its scope depends on its inputs. Degree-days describe temperature-driven demand; a clear-sky index accounts for solar geometry but does not remove cloud effects. This report does not establish a fully weather-normalized aging rate.

**Charge Stats (Tesla app)** — The per-vehicle charging summary in the Tesla mobile app: trailing-12-month energy added, split by location (home / Supercharger / other) and TOU bucket. Reports battery-side kWh (energy into the pack), which runs 8–12% below wall-side meter readings due to charging losses. [Tesla: charging support](https://www.tesla.com/support/charging)

**Wall Connector** — Tesla's hardwired home charging unit. Networked models log per-day delivered energy (wall-side kWh), exportable from the app/portal; note its uploads can batch under poor connectivity, shifting energy across the final days of an export. [Tesla: Wall Connector](https://www.tesla.com/support/wall-connector)

**Rated miles** — The range figure a Tesla adds per kWh charged at its EPA-rated efficiency. Real-world consumption typically achieves ~80–90% of rated, so "miles added" in Charge Stats exceeds odometer miles driven.

**MPPT (maximum power point tracking)** — The electronics that continuously adjust a panel's operating voltage to extract the most power available; microinverters do this per panel, so one shaded module doesn't drag down the rest.

**AC coupling** — Connecting a battery to the home's AC wiring alongside an existing solar inverter system, rather than sharing the solar DC bus. Lets a battery like the Powerwall 3 work with any existing microinverter fleet without touching the array.

**Rate Relief Credit** — A per-kWh bill credit some CCAs apply to certain products. Whether it applies is read off the detailed bill; in this analysis the bills showed it does not apply to this account's product. [Clean Energy Alliance](https://thecleanenergyalliance.org)

**Supercharger** — Tesla's DC fast-charging network; energy delivered there appears in the car's Charge Stats but never on the home meter, which is why it's separated in the EV-fleet validation. [Tesla Supercharger](https://www.tesla.com/supercharger)

**Tornado (sensitivity) analysis** — Recomputing a result (here the battery payback) while swinging one input at a time through its plausible range, then ranking the inputs by how far each moves the answer (the sorted bar chart resembles a tornado). It shows dispatch policy and the install cost (an installed-price estimate, not a site quote) dominate this battery's hardware-only payback, ahead of rate escalation and the EV-fix interaction. DSGS revenue is not one of these levers, because its backtest covers only a partial season. [Wikipedia: tornado diagram](https://en.wikipedia.org/wiki/Tornado_diagram)
