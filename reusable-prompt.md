# Reusable prompt: whole-home energy optimization (rate plan + solar + battery + payback + carbon + gas)

**What this produces.** The report you found in this repo, but for YOUR home: one
self-contained interactive HTML report (GitHub-Pages-ready) answering whether you're on the
best rate plan, whether a battery pays, whether to expand solar, whether your solar has paid
for itself, whether panel cleaning is worth it, when your grid power is cleanest, and whether
electrifying gas pays — every number scripted, bill-validated, and privacy-audited.

**How to use it.**
- Paste everything below the line into a new Claude Cowork session.
- Have this repo's **DATA-SOURCES-CHEATSHEET.md** open or downloaded — Phase A walks it
  section by section.
- Written for an SDG&E customer with rooftop solar, an EV, a CCA, and NEM 2.0, but Claude
  adapts: any utility/CCA, no solar, no EV, no gas, NBT instead of NEM.
- Solar monitoring is vendor-agnostic — Enphase, SolarEdge, Tesla, SMA, Fronius, and PVOutput
  use different export formats. Check gross production, system size, metering configuration, and time coverage for the chosen source.

---

I want a complete, data-driven analysis of my home energy, ending in ONE unified interactive
HTML report I can publish to GitHub Pages. Ask me clarifying questions first (solar? EV? CCA?
gas service? battery interest?), keep a task list, use subagents for independent sub-analyses,
and verify every number programmatically before presenting.

**EVIDENCE-BASED ONLY — no guesses, no hallucination.** Every number, claim, and conclusion
must trace to a datum you loaded, a figure read off an official source or my bill, or a
calculation you ran and can show me. If you can't compute or cite it, say "not determined" and
tell me what data would settle it. Read facts (climate zone, rate plan, CCA product, credits,
baseline allowance) off my detailed BILL — never infer them from ZIP or assumptions. Label
MODELED vs ACTUAL everywhere; anchor absolute dollars to my real bills; prefer deltas between
two model runs to absolute levels. When two methods disagree, reconcile and quantify the gap
before concluding. No figure appears in the report unless a committed script produced it.

## PHASE A — SETUP & DATA INTAKE (gate: no modeling until this passes)

Walk me through **DATA-SOURCES-CHEATSHEET.md section by section (A–H)**: household basics,
interval data, rate PDFs, detailed bills, solar production + install invoice + cleaning
history, gas, weather/grid data, battery research. **Drive the interview from the
cheatsheet's per-field yaml blocks** — ask each field's `question` by its `id`, honoring
`required_if` (set has_solar / has_ev / has_gas / has_battery_interest /
has_new_load_interest first, from section A) and `privacy`. For each section confirm: what I already
have, what you will pull from my logged-in portals (I'll have Chrome open and logged in —
you drive via the browser extension, but **NEVER type my password**; single clicks only, and
confirm which window holds the session), and what to skip (no solar → E; no gas → F).

**Record the answers as you go:** write per-house values into gitignored
`private/household.yaml` (schema template: `household.example.yaml` at the repo root — the
analysis scripts read it via `analysis/household.py` and fail closed without it), and keep
`private/intake-status.md` current — one line per cheatsheet field id, marked
gathered/skipped. Privacy tiers are binding: `private-only` answers (invoice
amounts, street-level or billing-account context) exist ONLY under `private/`; `secret`
answers (PVOutput API key, monitoring tokens) go ONLY into a gitignored `.env` — never into
`household.yaml`, and neither tier may ever appear in a committed artifact.

Verify every file actually loads: row counts, date coverage, gaps — tell me if a month is
missing. **Check bill coverage in DAYS, not number of files**: sum the billing-period days to
exactly 365. One statement can contain multiple billing periods (short stub cycles) — parse
periods, not files, and dedupe. A hidden shoulder-month gap silently skews every annual
figure. From the detailed bill, record my rate plan, NEM version + true-up date, generation
provider, and climate zone.

**Gate (mechanical):** sections A + B in hand, every one of C–H explicitly confirmed in-use
or skipped, all files verified, `private/household.yaml` written, and every line in
`private/intake-status.md` marked gathered or skipped. **Phase B may not start while any
required field is missing per intake-status.md.**

## PHASE B — ANALYSIS

**1. Rates from official PDFs — don't trust memory (rates change Jan 1 and Jun 1).**
Download the utility's official Total Rates Table PDF for every eligible residential plan:
delivery/UDC, bundled generation (EECC), non-bypassable charges, PCIA by vintage, fixed/base
service charge, baseline credits. If I'm on a CCA, its current adopted schedule and any
per-kWh credits. Current TOU window definitions and my climate zone's baseline allowances.
Save `rates-reference.md` with every figure, source URL, and capture date.

**2. Model every eligible plan against my actual usage.** Price each 15-minute interval:
all-in import = delivery + non-bypassable + (CCA: PCIA + CCA generation | bundled: EECC);
credit exports per my NEM version; add the daily fixed charge and baseline credits; exclude
tiered non-TOU plans if I'm on NEM; model both CCA and bundled if applicable. Also emit a
**marginal price map** — import and export $/kWh for every season × TOU-period cell of my
current plan, from bill-validated rates — and, if I'm grandfathered on NEM 1.0/2.0, re-bill
the same year under NBT-style flat export credits to put a $/yr value on grandfathering.

**3. Solar validation (if I have solar).** The utility meter sees only exports, so get GROSS
production from my monitoring platform (hourly/daily production, whole-home consumption if
metered, system size, inverter model/count, PTO date; PVOutput history if I publish there —
read-only API key only if I paste it, remind me to revoke it). Cross-validate production
across three sources (monitoring meter vs published records vs derived load − imports +
exports); confirm nighttime residual ≈ 0 and totals agree within a few percent. Report
specific yield, capacity factor, self-consumption vs export split, degradation trend. Verify
system size against physics: module count × wattage (kW DC) and inverter count × rating
(kW AC) vs the measured multi-year peak-power distribution. If I've paid for panel cleaning,
MEASURE the effect with a diff-in-diff: same multi-week daily windows around the cleaning
date across several years — uncleaned years are the control for seasonal decline. Quantify
soiling independently from rain recovery (daily precipitation from the free NOAA/RCC ACIS
API, clear-sky-normalized production around rain-after-dry-spell events, plus a
days-since-rain regression); if the two lines of evidence disagree, report the
bracket. Only recommend a future cleaning cadence when a reproduced calculation supports it. Value recovered kWh at the **marginal
midday kWh** rate. Label archived estimates without reproduced calculations and keep them out of purchase conclusions.

**4. Lifetime solar payback (needs my install invoice: price, date, ITC claimed).** Build
the cumulative-value curve: each year's ACTUAL production × that year's blended $/kWh under
the TOU structure in force at the time, scaled by the utility's average-rate history (a rate
index — never today's rates back-cast over history). Find gross and net-of-ITC crossover
dates. State that historical production uses the recent load/value profile and an
approximate rate index. Report a numerical uncertainty interval only if a calculation
produces it; otherwise state that the model calculates no uncertainty interval. Also
state solar's value per year TODAY by re-billing a no-solar
counterfactual on the bill-validated netting model.

**5. Behavior — session-based, energy moved physically, never as lump sums.** Detect EV
charging sessions explicitly (contiguous runs of excess over a rolling baseline, with a
realistic peak-power signature), then shift by PHYSICALLY placing moved kWh into destination
intervals (respect the charger's kW cap, verify energy conservation) and re-bill the modified
year on the validated netting model — "shifted kWh × average rate" misprices the shift.
Report a compliance ladder (EV-only at 100% and 80%; flexible house load as a labeled
stretch) and state how much on-peak load is actually EV vs house (house load may not move).
Add an EV charging report card (sessions, kWh, dollars lost to mistiming and where), a
phantom/always-on baseload decomposition from EV-free quiet nights (median/p10/p90 kW,
duty-cycling signature — present cautiously, mostly legitimate baseload), and midday
self-consumption vs export economics.

**6. Weather normalization.** Daily temperatures (Open-Meteo archive API, free; ACIS as
fallback); regress non-EV daily load on cooling/heating degree-days to isolate A/C kWh/°F,
value pre-cooling and setpoint changes, and enable hot-vs-mild-summer projections.

**7. Battery.** Per-interval arbitrage simulation (charge from would-be exports + overnight
top-up, discharge on-peak, ~90% round trip) for real current products at researched installed
prices; hour-by-hour outage endurance by backup tier (median AND 10th percentile; note that
full-charge-at-outage-start is optimistic). Model every candidate plan WITH and WITHOUT a
battery — battery value depends on the plan's price spread. Check current incentive status
(ITC, SGIP) — do not assume they exist. Run a Monte Carlo on payback AND an explicit
rate-escalation ladder (e.g. 3/5/8/12%/yr → payback and 10-yr NPV). Compute the battery's
marginal saving on the POST-behavior-fix year and state the behavior/battery overlap in
dollars. Label paybacks by what they measure: package payback ≠ battery-alone payback; report both,
never credit free behavior savings to hardware.
**Dispatch policy is the biggest modeling lever; simulate at least three:** evening-only (discharge on-peak only), two-window (+morning house load), and **price-aware** (discharge against every import priced above the battery's stored-energy cost, typically all non-super-off-peak hours; a stored kWh costs only the forgone export credit ÷ RTE, or the super-off-peak rate ÷ RTE). Exclude high-power intervals outside on-peak from battery service with a stated whole-interval power test (ours: 2.5 kW), and describe that test as what it is: it also catches loads the EV session detector does not identify, so do not call all of the excluded load EV charging. Always charge from solar surplus before grid, and report kWh served and cycles/day per policy. In our run the price-aware policy modeled $2,464/yr against $1,718/yr for evening-only, 43% more. Publish it as the basis and show the others as the conservative bracket.

**8. Solar expansion / repowering / inverter upgrade.** Value a marginal midday kWh at its
ACTUAL export credit (often ~10¢ post-2024) vs cost. Read the NEM expansion limit off the
current tariff (ours, NEM-ST Special Condition 9(b): the greater of 10% of the ORIGINAL
interconnected capacity or 1 kW). Remaining headroom depends on the original approved
capacity and every earlier addition; if I cannot document those, report the headroom and any
loss of existing tariff treatment as "not determined" and keep the modeled value of an added
kW separate from that question. If clipping is suspected, MEASURE it from 5-minute
power vs the AC nameplate before recommending any inverter swap — usually it's trivial and
replace-on-failure is right.

**9. Grid-carbon timing (if my ISO publishes it — CAISO does).** Pull real history CSVs
(CAISO Today's Outlook `co2.csv` + `demand.csv`, free), one mid-month day per season; compute
hourly kg CO2/MWh and apply to my 15-minute imports/exports: annual footprint, CO2 avoided by
exports, and the emissions delta of moving mistimed EV charging overnight vs to solar midday.
Cross carbon with tariff, but do not call the cleaner choice free because two windows
post the same rate: midday load can meet my own export and changes the interval net that
non-bypassable charges ride on. Re-bill both placements, or report the cost difference as
"not determined".

**9b. Carbon depth & evidence labeling (addendum to 9).** Sample as many real ISO days as the
fetch channel practically allows; our run covers 364 of the 365 analysis days. Interpolate uncovered days with **month-hour means** of the
covered days in the same calendar month, commit the per-day hourly intensity table alongside
the results, and **label the output by coverage** ("estimated · N days sampled" — never
"measured" unless coverage is near-complete). Sample across the full year: sunny spring
middays, where CAISO's import-inclusive accounting drives intensity to ~0, pull the
export-displacement estimate down, and a one-day-per-season sample misses them.

**10. Gas + electrification (if I have gas).** Gas Green Button daily therms + rate
schedule; split non-heating baseline from space heating; model a heat-pump water heater on a
midday-solar timer; note heat-pump space heating as a bundle-with-HVAC move. Allocate each
statement's billed therms once between the appliances (never more than was billed) and use
the same therms for avoided gas and replacement electricity. Report the payback on every
heating schedule you price, not one. Annual savings do not set an installation order:
without installation dates, a discount rate and an objective, report the order as "not
determined". Check the bills
for whether gas has a real fixed monthly charge before claiming an all-electric
"drop the connection fee" windfall — many gas bills are nearly purely volumetric.

**11. Detailed bill audit (the primary source).** Parse every monthly detailed PDF
(electric AND gas) line-by-line **with a committed script, not an ad-hoc extraction** — the
bill-derived totals anchor every absolute dollar in the report, so they fall under the
"every artifact regenerable by its committed script" gate like everything else. Have the
parser read billing periods from the statement TEXT (one statement can hold two periods when
a rate change splits it), capture printed NBC usage and signed-net kWh separately (the legacy `gross_kwh`
key means printed NBC usage; reconcile its interval basis rather than inferring raw Consumption), record which entity billed generation if that changes mid-corpus, refuse
to publish when a statement is missing or periods fail to tile the window, and extract no
personal identifiers. Where prior summaries exist, regenerating them byte-identically is the
gate that validates the parser. This validates modeled rates to the penny, resolves what the
model can't (whether a CCA credit actually applies, exact product, real climate zone), and
reconciles MODEL vs ACTUAL. If they disagree, find the driver before explaining it —
price each candidate separately with a committed script: netting methodology, window
alignment (the model year and the billed year must cover the same dates), the
billed-versus-modeled generation difference (attribute it to TOU-window shape only if a
run changes the calendar and nothing else),
**rate vintage** (a model priced entirely at current rates can read high against a year
billed at each period's own rates), and coverage gaps. State what stays unexplained, and do not name
a cause the decomposition does not price. In our run the gap was $1,619.16. The priced terms
were window dates $53.96, a billed-versus-modeled generation difference of $273.12 (it
includes a $17.41 delivery/PCIA netting-restart component the other way; no run changed
only the TOU calendar, so its cause was not isolated), sourced delivery and
fixed-charge vintage $72.89, and two generation-side adders the model lacks, $17.03 the
other way. $1,236.21 (76.3%) stayed unexplained, so the driver is not determined.
Anchor absolute dollars to the bills; trust the model for RANKINGS and DELTAS. Cross-check
the bills' NEM year-to-date ledger arithmetic, and compare against the utility's own
plan-comparison tool.

**12. Battery revenue programs — research CURRENT terms; count only what I can enroll in.**
Survey the demand-response/VPP landscape for my territory and battery brand as of today (for
California: the CEC **DSGS** options via the manufacturer's virtual power plant, utility
**ELRP** VPP pilots, CCA storage programs, and **SGIP** status — its general-market budget
closed 12/31/2025). Record closed or ineligible programs explicitly at $0 with the reason;
save program terms and source URLs in a research note and quote them in the report verbatim.
State the caveats: whether VPP export requires a **Rule 21** interconnection modification
(non-export agreements do), and what the tariff says about legacy NEM treatment for the
exact use and connection. Keep four cases apart and state each conditionally: program
enrollment (a search that finds no provision is not an assurance), added generation (ours:
NEM-ST Special Condition 9(b)), a separately interconnected system, and a storage-only
addition (ours: Special Condition 9(d) preserves the remaining legacy period, except that
specified SGIP reservations accepted on or after June 4, 2024 require transition to NBT).
Where the documents do not settle a case, write "not determined".
Count program revenue only when the program explicitly permits it alongside TOU arbitrage
(DSGS does), and keep it OUTSIDE the annual battery payback unless BOTH hold: a backtest of
the program's real event calendar on my measured load covers a full season, and my own
enrollment is confirmed. A manufacturer's advertised per-season amount is a program-terms
comparison, not a result. In our run the backtest of the 2025 DSGS calendar gave a modeled
$97–$213 across 14 aggregation schedules for a partial season (2025-07-24 to 2025-10-30);
a full-season or annual figure was not determined, the CEC limits 2026 participation to
aggregators active in October 2025, and acceptance of a new household site was not
determined. The battery payback therefore carries no program revenue.

**13. Resilience pricing — bound backup value instead of leaving it $0-or-infinite.** Pull
the utility's **Electric System Reliability Annual Report** (SAIDI/SAIFI, by district where
published) and the regulator's **PSPS post-event reports** for my district; convert to
expected outage-hours/yr for my circuit type, then multiply by a household outage-cost
bracket ($/h) to get a $/yr resilience-value bracket, labeled estimated. In our run: coastal
district ~57 SAIDI min/yr including major events and ~zero PSPS exposure → ~1–2.5
outage-hours/yr → $25–250/yr — small.

**14. Fixed-charge restructure — VERIFY it isn't already in the bills before modeling it as
a future.** Where a restructure like California's AB 205 income-graduated fixed charge
exists (CPUC D.24-05-028 plus the utility's implementation resolution), check the bill's
fixed-charge line and the rates module FIRST: in our run the $24.15/mo Base Services Charge
had billed since October 2025, REPLACED the EV plan's prior $16/mo fee, and was already in
`rates.py` — so the "scenario" was a verification. Then add the sensitivity for future
changes: every +$12/mo of fixed charge = +$144/yr on every scenario equally, so rankings and
all marginal behavior/battery figures are unchanged by construction.

**15. Gas HDD decomposition (extends 10).** Regress daily therms on heating degree-days
(base 65°F): the intercept is the weather-independent floor (water heating/cooking) and the
slope × annual HDD is space heating; cross-validate the split against the bills' seasonal
pattern. Then price the heat-pump ladder on that split — HPWH against the floor, heat-pump
space heating against the slope — valuing the added electricity at the **marginal
midday-surplus value**, not the blended rate.

**16. Electrification dividend (if I drive EVs).** Measured EV charging cost (detected
session kWh × the validated all-in rates, plus any DC fast-charging at an estimated price,
labeled as such) versus the gasoline counterfactual: odometer-derived annual miles ÷ a cited
fleet fuel economy (FHWA Highway Statistics VM-1) × the cited state gasoline price (EIA
monthly series). Label the result estimated (its external constants are cited, not
measured), and state it both at current charging times and post-schedule-fix.

**17. Cheap cross-checks:** (a) **away-day baseload** — days with no
EV charging and imports well below the median give an unattended-house floor (a lower bound:
unattended load also eats solar midday); (b) **supercharging-vs-home delta** — DC-fast kWh ×
(estimated DCFC price − home super-off-peak all-in), an upper bound since road-trip energy
can't shift home; (c) **weekend super-off-peak window** — house (non-EV) kWh sitting
outside the weekend sop window, valued by **physically moving it into the same day's sop
intervals and re-billing both the baseline and shifted years with the billing engine**
(never kWh × rate-delta); quote the half-shift, not the fantasy full shift; (d) **representative-year check** — same-months whole-home load across two
monitoring calendar years, so the report can say how typical the analysis year was.

**18. Post-grandfathering (NBT-era) battery value + sequencing.** Re-bill the battery year
under flat export credits (a 3/5/8¢ bracket — a flat-rate sensitivity, NOT a full Avoided
Cost Calculator run) to test whether the battery's marginal value falls when NEM
grandfathering expires. Ours ROSE ($2,464 → $2,500–2,534/yr) because stored surplus then
displaces 51–87¢ imports instead of earning 3–8¢ credits. State the expiry date (PTO +
20 yr), the hardware-warranty overlap (a battery bought today is out of warranty before
expiry), and that NEM 2.0 transfers with the property on sale.

**19. Tornado sensitivity on the battery payback.** Recompute the battery-alone payback
swinging one lever at a time — dispatch policy, install cost, rate escalation, program
revenue, behavior interaction — rank the levers by swing, and present the ranking with the
hardware verdict (ours: dispatch policy 2.5 yr > install cost 2.0 > escalation 0.9 >
EV-fix interaction 0.2, around a 5.9-yr base; program revenue stays outside the ranking
as an additive dollar amount, because the backtest covers part of one season).

## PHASE C — PRE-PUBLICATION GATES (run ALL, mechanically — not from memory)

Also enforce: **one canonical rates module** (every script imports constants + billing engine
from a single `rates.py`; independently declared rates drift), **every committed artifact must
be regenerable by its committed script** (run it, diff the output), and **one pipeline per
package figure** (behavior + hardware = one integrated simulation re-billed end-to-end, never
spliced across models).

1. **Artifact–prose diff.** Every figure in the report must match the committed data
   artifacts (`data/*.json`, `*.csv`). When prose is re-based, REGENERATE the artifacts — a
   stale results JSON will keep publishing a retired number long after the prose is fixed.
2. **Code implements its docs.** Verify each model's docstring against its code. In
   particular: under NEM, non-bypassable charges are **not netted against exports over the
   month**. Our engine charges them on the positive physical net of each 15-minute interval
   and compares that basis with the printed NBC quantities; state the basis your model
   uses. Verify against an actual bill line (e.g. a wildfire-fund charge on more kWh than
   the period's net) before trusting the netting model.
3. **One rate vintage per projection.** Never subtract current-rate model deltas from
   prior-year actual bills. Project on one basis, label it "at constant current rates," and
   note that the audited statement year was billed at each period's own rates.
4. **A committed script per headline number.** If a headline figure has no script in
   `analysis/` that reproduces it, write one before shipping.
5. **Confidence labels.** Tag sections visibly as **measured** (meters/bills/multi-source),
   **modeled** (validated model at current rates), or **estimated** (scaled history, single
   events, sampled days). One cleaning event or four sampled grid days must not read with the
   same authority as a year of 15-minute data.
6. **No process narrative — the report is a snapshot of the current dataset, not a
   changelog of the analysis.** It presents data → analysis → conclusions only, and states
   what the data shows now. Never compare a figure to an earlier version of itself, explain
   why a number moved between revisions, or cite superseded work: no "X% below the earlier
   estimate", no "carried from the retired workpaper", no "supersedes the previous model".
   If a figure changed because the method improved, publish the new figure and why it is
   right — a reader who never saw the old one must not be able to tell there was an old one.
   Corrections, retired scripts, and method lineage live in the technical documentation and
   commit history. Still required, and not process narrative: evidence labels about the
   current data ("estimated · N days sampled"), and reconciliations between two live methods
   run on the same data.
7. **Adversarial verification.** Spawn a subagent to attack the math, rates, and claims
   end-to-end; resolve every finding before anything ships.
8. **Fail-closed artifact discipline.** Derived-results scripts COMPUTE every figure from
   the engines and upstream artifacts — never hard-code a previously computed number.
   Assert cross-artifact consistency at run time (our extended-findings script re-runs the
   dispatch engine and aborts if its battery figures drift more than ~$1.50 from the
   committed dispatch artifact — a mismatch means a stale upstream artifact; regenerate it
   first). Validate every required output section before writing, and write artifacts
   atomically (tmp file + `os.replace`) so a partial or failed run changes nothing on disk.

## PHASE D — DELIVERABLES

**Prose quality pass (required on every regeneration):** finish all report and README prose
with a de-AI-writing edit (in Claude Code, the [humanizer skill](https://github.com/blader/humanizer);
otherwise its source checklist, Wikipedia's ["Signs of AI writing"](https://en.wikipedia.org/wiki/Wikipedia:Signs_of_AI_writing):
no inflated symbolism, no promotional adjectives, no rule-of-three padding, no negative
parallelisms, no filler transitions). Write in the plain voice of an engineering notebook.

**The report must open with a Purpose block** (above the Bottom line): one paragraph stating
what the document is — a decision document computed from measured data by committed scripts —
followed by an enumerated list of the questions it answers, each with a section pointer, and a
closing line explaining the measured/modeled/estimated evidence labels. Adapt the question
list to the analyses actually run (the template carries the reference list).

**Start `index.html` from `report-template.html` (in this repo) — do not build the shell from scratch.** The template already contains the finished dark-theme CSS, the grouped Verdict/Evidence/Audit sticky TOC with scroll-spy, the basic/advanced tier structure (the `<details id="advanced">` audit-trail wrapper with its loud divider summary), the collapsible audit sections with lazy-chart init, the five chart scaffolds, confidence-pill examples, hanging-indent bottom line, and the provenance slot. Your job is to replace every `{{TOKEN}}` with a script-produced value and fill the TODO blocks with your findings — never invent a number to fill a token, and never strip the navigation/provenance machinery.

**One GitHub-Pages-ready folder:** `index.html`, `report-template.html`, `README.md`,
`analysis/*.py`, de-identified aggregates in `data/`, `rates-reference.md` + notes in
`research/`, this prompt and the cheatsheet, and a `.gitignore`d `private/` folder holding
ALL raw PII (Green Button CSVs, bill PDFs, monitoring exports) — never pushed.

**index.html** — one self-contained interactive report (vanilla CSS/JS, Chart.js CDN only),
in TWO tiers. BASIC tier (always visible — the decision narrative and the majority of the
charts): bottom line → data & validation → solar system profile → plan comparison → does-a-
battery-change-the-plan matrix → usage/behavior findings (the four §5 charts) → battery
hardware (arbitrage + outage endurance) → three costed packages (Low = behavior-only $0 /
Mid = +battery / High = +expanded storage; each with its modeled annual balance before
annual settlement at constant current rates, the difference from the baseline balance,
asset-alone payback, backup capability; never present a pre-settlement balance or a
twelfth of it as the bill I will pay) → the "What to do
Monday" appendix. ADVANCED tier (§8–§14, the audit trail, wrapped in ONE closed-by-default
`<details id="advanced">`): expansion/clipping verdict → deep analyses → bill reconciliation
+ gas + electrification → lifetime payback → cleaning & soiling →
carbon/NEM-value/escalation/price-map → methodology & caveats.

**Navigation (required on every regeneration):** sticky TOC in three labeled
groups — **Verdict / Evidence / Audit** — as compact pills under uppercase eyebrow labels;
scroll-spy via ONE IntersectionObserver on the h2s (no scroll listeners), active pill
highlighted; h2 `scroll-margin-top` ≥ nav height; smooth scrolling gated by
`prefers-reduced-motion`. The advanced tier (§8–§14) lives inside ONE closed-by-default
`<details id="advanced">` whose summary is a loud full-width divider — mono uppercase eyebrow
"ADVANCED ANALYSIS", display-font headline "The full evidence", inventory line ("7 sections ·
the full audit trail · methods, source records, and limits for the report's findings"), and a ▸
affordance that rotates when open. Required mitigations: every deep link into the tier
auto-opens it (load-with-hash AND hashchange) before scrolling; nav pills for tier content
(s8–s14) dim to ~55% while it is closed but still navigate; the tier's charts lazy-init on
its first open; a `beforeprint` listener (plus a `matchMedia('print')` fallback) force-opens
the tier and all inner details so printing emits the full report. WITHIN the tier, the
heaviest audit sections are native `<details>/<summary>`, open by default (the tier boundary
is the single intentional closed-by-default element — do not hide content behind additional
closed sections), each summary = the h2 plus a one-line conclusion teaser;
hashchange/load JS opens a collapsed section before jumping to it; charts inside collapsed
sections lazy-init on first open. Quiet back-to-top button (after §1, aria-labeled). Mobile
≤800px: grouped TOC collapses to ≤ ~2 rows with horizontal scroll. Keyboard `:focus-visible`
on pills and summaries. The page must degrade cleanly with JS disabled.

**Design system ("Solar ledger"; required on every regeneration; full spec in REPORT-REQUIREMENTS.md §10):**
light-first theme on warm-white paper with a dark variant via `[data-theme="dark"]` tokens
and a ◐ toggle (localStorage-persisted; honors prefers-color-scheme on first visit). A
SEMANTIC TOU palette — on-peak #BF3B2B, off-peak #C98A3D, super-off-peak #2E7D6B, solar
#E9B62F — applied identically wherever a period appears (day-band, chart series, tables,
price map); never introduce new accent colors for TOU-mapped data. Signature element: the
pure-CSS 24-hour DAY-BAND strip under the header (segments at 0-6-10-14-16-21, ticks and
prices). Typography: Space Grotesk (display), Source Serif 4 (body), IBM Plex Mono with
tabular-nums for every numeral; Google Fonts CDN with system fallbacks. Evidence pills are
mono uppercase stamps (measured=green / modeled=amber / estimated=red, same .pill.g/.y/.r
class names). Header household/window/sources facts render as labeled `.meta` ledger rows,
not a run-on paragraph. Charts take every color from the PAL object (which reads the CSS
tokens — never hardcode hex), use the semantic palette for TOU-mapped series, and add
`,plugins:[onpeakBand]` on any hourly time axis so 4–9pm is shaded. The Chart.js CDN tag is
pinned with an SRI integrity hash — keep integrity/crossorigin attributes, and recompute the
sha384 if the Chart.js version ever changes.

**Provenance note (required on every regeneration; full rule in REPORT-REQUIREMENTS.md §11).**
The methodology section's closing small-print in `index.html` ends with ONE neutral "How this
report was produced" statement, and `README.md` carries the equivalent blockquote immediately
before the report description. It has three clauses, and it names NO tool, vendor, product,
or model: (1) *the analysis, report, and supporting documents were produced with AI
assistance under the owner's direction*; (2) *the data, methods, and conclusions went
through independent and adversarial review*; (3) *the analysis was re-worked to incorporate
the findings*. Publish a clause only if it is true for THIS run, as recorded in the
`provenance` block of `private/household.yaml`. Never drop the note when regenerating either
file.

**If no independent or adversarial review happened, clauses (2) and (3) are FALSE for my
run** and must not be published. Write instead, in plain words: *no independent or
adversarial review of this specific run has been performed.* If only one kind of review
happened, name only that one. `analysis/generate_report.py` writes the no-review statement on
its own, and never emits review-claim text under any circumstance.

**README.md** — clickable live-report link, GitHub-Pages publish steps, a **"What the report
covers"** table (section → the question it answers), and a privacy note.

**Privacy & safety review (MANDATORY before anything is shared or committed).** Audit every
deliverable — report, README, scripts, data, commit messages — for: name, street address,
account/meter/RIN numbers, email/phone, coordinates, utility/solar/PVOutput account or
system IDs, API keys, raw interval/bill files. Refer to location ONLY as a climate zone.
Grep the push-bound files and report the results to me before EVERY commit. Git history is
permanent — if PII ever lands in a commit, recommend delete-and-recreate over scrubbing.
After each commit, verify it actually landed on the remote before moving on.


**README.md structure (required on every regeneration):** (a) a "Companion documents" block immediately after the provenance blockquote, linking TECHNICAL.md, GLOSSARY.md, DATA-SOURCES-CHEATSHEET.md, and reusable-prompt.md with one-line descriptions; (b) a "Reproduce this for your own home - start here" section (blank-slate clone commands, cheatsheet data-gathering, personal private/pii-rules.toml setup, AI route vs manual route, the CLAUDE.md pre-publication gates, then publish); (c) a privacy note describing the MECHANICAL enforcement (pre-commit hook via core.hooksPath .githooks, CI gitleaks workflow, local-only private/pii-rules.toml) - never manual grepping alone; (d) a "Refreshing this analysis" flow reflecting the current pipeline (rates.py as single source of truth -> pipeline scripts -> regeneration diff-check -> report-template.html). Likewise preserve CLAUDE.md's "Commands" section, its mechanical-enforcement privacy text, and the committed requirements.txt in any regeneration of those files.
**EV telemetry cross-validation (whenever the EVs expose their own charging data):** pull each car's charging summary (e.g. Tesla app Charge Stats: trailing-12-month energy by location and TOU bucket, battery-side kWh) and any wall-charger daily export (wall-side kWh), plus odometer + in-service date per car (cheatsheet E2). Cross-validate the session detector on energy (battery/wall ratio should imply an 8-12% charging loss), session counts, and TOU shares; reconcile odometer-implied wall energy against measured charging and attribute residuals to measured real-world consumption before suspecting the detector. Frame the result as what it is: the detector is meter-derived and *cross-checked* by vehicle and charger telemetry — the battery/wall gap is an implied loss (windows rarely align exactly), wall-charger agreement is at the totals level over its clean window, and odometers are a scale sanity-check, not a third energy measurement. In our run: 99.6% aggregate agreement over a 20-day clean window, recorded against an earlier run of the detector; recompute the comparison whenever the detector changes, or say that agreement with the current detector is not determined.

**Also deliver TECHNICAL.md and GLOSSARY.md** (the README links to both): TECHNICAL.md is the methods-section documentation — every script, data schema, algorithm, chart pipeline, and validation chain, written so the analysis can be audited or rebuilt; GLOSSARY.md defines every term of art in plain homeowner English with links to authoritative sources.

**Plan wildcards:** where the utility offers an event-based plan (e.g. SDG&E TOU-DR-P with Reduce Your Use event-day surcharges), simulate it explicitly — price the event-day exposure and test whether a battery that dodges events changes the answer — rather than excluding it silently.

**"What to do Monday" implementation appendix (required):** close the BASIC tier with a short
content-only appendix (id="s15", placed directly after the packages section §7, before the
advanced tier's `<details id="advanced">`) — no new analysis; every item cites the section
that justifies it —
containing: (1) the concrete schedule changes (charger windows, load staggering to respect
the service's coincident-draw limit, the midday-plug-in habit); (2) the pre-battery
checklist (panel/service headroom check, Rule 21 export-capability check, VPP/DSGS
enrollment step); (3) **pre-registered success metrics** for the behavior fix — current
value → target → which bill/cycle to check them on — logged BEFORE the change so the
evaluation can't be gamed; and (4) a **re-run triggers table**: utility and CCA rate-change
dates (SDG&E Jan 1/Jun 1, CEA Feb/Jun), regulator changes to the fixed charge,
fleet/appliance changes, and before-quotes/after-install for a battery — plus a standing
quarterly re-run if the tooling supports scheduled tasks.

**Privacy tooling (create it):** set up the mechanical enforcement the README documents — a gitleaks pre-commit hook under .githooks/ (enabled via git config core.hooksPath .githooks), a committed .gitleaks.toml with generic account-format rules, a CI workflow that rescans full history on push, a local-only private/pii-rules.toml carrying my person-specific patterns (never committed), and a committed requirements.txt for the Python environment.
