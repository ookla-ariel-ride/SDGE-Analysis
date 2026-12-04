#!/usr/bin/env python3
"""The all-electric endgame: what closing the gas meter is actually worth (issue #20).

Depends on #1 (`heat_pump_conversion.py` / `data/heat_pump_conversion.json`, the furnace
conversion, refined by issue #109) and #6 (`service_headroom.py` / `data/service_headroom.json`,
the panel-headroom check). Both are reused here, not reimplemented: this script imports
`heat_pump_conversion` for its already-committed furnace figures and its gas-savings
machinery (the segment/tier pricing helpers, applied here to the NON-heating floor instead of
the heating slice), and reads the already-committed `service_headroom.json` cases for the
panel-headroom check rather than re-deriving the gross-load envelope.

AC1 -- fixed vs volumetric gas charges. Two real bill PDFs were read directly (one low-usage,
one high-usage; `fixed_charge_evidence()` checks their typed therms against the parsed bills
and derives where each ranks in the corpus) and every line item on both is either a
$/therm rate or a percentage of one -- see FIXED_CHARGE_EVIDENCE below. A regression of all
parsed billed periods' own (therms, billed_amount) pairs (build()'s own `fixed_charge_
regression`) puts a real dollar figure on the "near-zero" claim already in index.html rather
than leaving it as a qualitative read of a chart: the fitted intercept is small relative to a
typical bill and not reliably distinguishable from zero given the corpus's own scatter -- see
that field's own `note`. There is no tension to resolve: GR-Residential genuinely has no
separate fixed/customer charge, confirmed by the bill PDFs directly and by the regression.
index.html's sentence on this agrees with both.

AC2 -- remaining gas end uses. `heat_pump_conversion.isolate_heating_therms()` is reused
unmodified: space heating (HDD-regression slope, 205 therms/yr raw) plus a non-heating floor
(HDD-regression intercept, 137 therms/yr) sum to the metered annual total by construction (a
regression's own floor + slope explain 100% of what it fits) -- see `gas_end_use_enumeration`
for the exact figures and the SECOND, INDEPENDENT cross-check against the pinned 12 real
gas *bills* (not the daily meter file), which agrees with the
daily-meter annual total to within 1%.

What the floor actually consists of is NOT DETERMINED from committed public data, and this
script deliberately stops there rather than resolving it from private evidence. This
household's own panel schedule (`private/household.yaml` -> `panel.schedule`, read from
equipment photos, issue #6) may well bear on the question -- but that field, and
`panel.no_dryer_or_water_heater_circuit`, are BOTH private-only (TECHNICAL.md section 11.3:
"the same fact... is available publicly from `appliance_fuels`, which is where an artifact
takes it from"). This script does not read the panel schedule to
determine whether cooking is gas or electric here: publishing a panel-derived inference would
leak private intake detail into a public artifact, which CLAUDE.md section 4 forbids outright
regardless of how strong the private evidence looks, and the repo's own pre-commit privacy
gate refuses such a commit. `cooking_fuel_evidence()` reads ONLY the public-ok
`household.appliance_fuels` field (DATA-SOURCES-CHEATSHEET.md's own direct-answer channel for
this exact question), which was never filled in `private/household.yaml` -- so this script
reports the floor's own composition as genuinely unknown rather than guessing from private
evidence it cannot cite.

That has a real, honestly-stated consequence for AC6/AC7: it is NOT DETERMINED whether a
household laundry dryer or a gas cooktop is a THIRD gas end use, distinct from both
conversions this issue's own body names (water heater, furnace). This script prices water
heater + furnace exactly as the issue's own body asks, but states explicitly
(`third_end_use_gap`) that the gas meter cannot be confirmed removable after only those two
steps until this is resolved -- narrowing AC7's own "meter removal" framing to what the public
data actually supports, rather than either asserting or silently implying two steps empty the
meter. `third_end_use_gap` sizes only the POSSIBILITY (an external, uncited-to-this-household,
"estimated" tier benchmark for a typical gas dryer's own usage), names answering
`household.appliance_fuels` directly as the actual fix, and names a fully costed dryer
conversion (if one turns out to be needed) as a follow-up issue, out of this issue's own scope
box either way.

AC3/AC4 -- water heater costing, real-interval electric rebilling. Every gas saving here is
the difference between two DIRECTLY PRICED STATES of the fixed annual window's gas bill, all on
one series of segment totals (`heat_pump_conversion.SEGMENT_TOTAL_SERIES`: each state's
period read -- the billed therms less the therms that state removes -- prorated to its rate
segments by days, which is how the statements themselves bill a split period): the bill as billed, with the water heater's floor removed, with the
furnace's heating removed, and with both removed (`gas_removal_states()`, pricing each state
with `heat_pump_conversion.period_gas_charges()`). The saving from removing any quantity X is a
WHOLE-BILL delta, `bill(T) - bill(T-X)`, which under a convex (tiered) schedule is the cost of
the TOP X therms of the original total, whichever appliance they are attributed to.

  - an appliance alone = as billed - that appliance removed (`floor_savings_by_period()` for
    the water heater; `data/heat_pump_conversion.json` for the furnace, checked to the cent
    against the furnace-removed state here);
  - both = as billed - both removed;
  - the final step of a sequence = first appliance removed - both removed.

The two standalone savings sum to more than the joint saving, because both reach into the same
top of the tier ladder. `tier_interaction_overstatement()` reports that gap; it is a
difference between states, never an overlap estimated on a second basis. Three checks stop the
generator: therm conservation per statement, a flat-rate re-pricing in which rate-segment
boundaries cannot matter, and the joint saving re-derived as sequenced marginal slices
(`_marginal_slice_saving()`).

Therms come from ONE feasible allocation of each statement's billed therms
(`heat_pump_conversion.ALLOCATION_RULE`): the floor first, of which the water heater is a
stated share; then heating, capped day by day (`heat_pump_conversion._capacity_capped_days`)
and then at the billed therms the floor leaves; then the rest. No state removes more gas than
a statement billed, and the replacement electricity of each appliance is built from the same
therms its gas state removes (`therm_allocation`). Restricted to the fixed annual window of
`parse_bills.SUMMARY_STATEMENTS_GAS`, the window the furnace figure resolves to.

The electric side needs one joint rebill of the combined added-load series.
`joint_electric_cost_scenario()` sums the series from the same furnace and water-heater
placement functions used by the independent scenarios, absorbs solar once, and bills once.
Physical overlap alone does not imply a positive dollar interaction: billing is additive
while monthly energy buckets and physical interval nets remain in the same linear regions.
For nonnegative added loads, convex monthly energy and interval NBC charges make the joint
increase at least the independent sum before display rounding. A strict gap needs a zero
boundary crossing in monthly energy or physical interval NBC. `electric_interaction_
overstatement()` quantifies that gap, and `complete_transition_payback` subtracts both
this electric correction and the separate gas-tier correction from combined savings.

Electric load placement mirrors `heat_pump_conversion.build_hp_load_series` /
`electric_cost_scenarios` exactly (absorb existing solar first, spill into new grid import
only once that interval's export is exhausted, re-bill the whole measured year with
rates.bill_nem()) but with a DIFFERENT day-weighting: the floor runs at a roughly constant
daily rate (not HDD-driven), so `build_wh_load_series` spreads it uniformly across the real
days it actually ran (from `_floor_capped_days`'s own per-day floor allocation) rather than by
HDD share. Efficiency is by UEF (Uniform Energy Factor), not COP -- the correct metric for a
storage-type heat-pump water heater (it already folds in standby loss, unlike a furnace heat
pump's COP) -- from a real, cited product family (Rheem ProTerra, UEF ~3.5-4.0 in heat-pump
mode; see HPWH_UEF_SCENARIOS).

AC5 -- service headroom. Reuses `data/service_headroom.json`'s own already-committed
`heat_pump_only` case (fixed_added_load_a=0, i.e. panel-wide spare capacity before ANY new
240 V load) as the ampacity baseline, and calls `service_headroom.physical_fit()` directly
(not reimplemented) with the panel's own already-committed `spaces_free` to score the water
heater's own new-circuit physical fit. See `service_headroom_check` for the result, including
whether it is a hard blocker.

AC6 -- meter removal. Web research findings, cited with dates and URLs; anything not settled by
a citable primary source is marked not_determined rather than guessed, per CLAUDE.md section 0.

AC7 -- two paybacks. AC1's own finding (a genuinely $0 fixed charge on this rate) makes the
issue's own "credit the fixed-charge release only to the final step" rule trivial to satisfy:
crediting $0 to whichever step is last changes nothing, so the fixed charge gives no reason to
sequence one way or the other. The preferred INSTALLATION ORDER is not determined: every saving
here is a repeated whole-year figure, and which appliance is ahead between two installations
depends on their dates (the furnace saves in the heating months, the water heater all year),
which are not inputs. The annual facts are published as annual comparisons
(`standalone_payback_ranking`, `annual_comparison()`). `final_step_alone_payback` reports each
step's figure with and without the (zero) credit explicitly, for both steps, at its STANDALONE
saving, labeled `savings_basis: standalone`. `sequenced_step_paybacks` prices each step
in sequence, for both sequences symmetrically: the first step at its standalone saving, the final step at its
INCREMENTAL saving (joint saving minus the first step's), so the two add back to the joint
result. The final step carries the whole interaction. `complete_transition_payback`'s own combined savings
correct TWO interactions (issue #20, both a direct
consequence of pricing floor removal at the top of the tier ladder): summing each
step's own INDEPENDENTLY-computed
marginal GAS savings overstates the true joint savings whenever both reach into the same
period's nonbaseline tier, since that shared marginal region gets priced twice (`tier_
interaction_overstatement()`); summing each step's own INDEPENDENTLY-rebilled ELECTRIC cost
increase can understate the true joint electric cost when a monthly-energy or interval-NBC
zero boundary is crossed (`electric_interaction_overstatement()`, backed by one joint
rebill of the combined added-load series, `joint_electric_cost_scenario()`). Both corrections are quantified and netted out of the headline
combined savings, never left silently in it (CLAUDE.md section 9). Every water-heater-derived
payback in this section (this one and `final_step_alone_payback` when the water heater is
last) is the PURE 100%-floor-is-water-heater basis and carries a `not_verified_caveat`
pointing at `water_heater_share_sensitivity` (above) rather than presenting itself
as settled.

AC8 -- reconciliation against `heat_pump_conversion.json` (should match exactly, since its own
committed figures are cited directly, not recomputed) and against `extended_results.json ->
gas_decomposition`'s older flat-rate HPWH estimate (`hpwh_saving_yr: 205`), which WILL differ
from this script's own real-interval-billed figure -- both are reported and the gap is
quantified explicitly.

Run AFTER behavior_rebuild.py in the same working directory (needs its staged usage.csv);
writes data/all_electric_endgame.json.
"""
import datetime as dt
import json
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rates as R
import household as hh
import behavior_rebuild as BR
import heat_pump_conversion as HPC
import service_headroom as SH
import parse_bills as PB

ROOT = HPC.ROOT
DATA = HPC.DATA
GAS_CSV = HPC.GAS_CSV

HAS_GAS = HPC.HAS_GAS

# ---------------------------------------------------------------------------
# AC1 -- fixed vs volumetric gas charges: direct bill evidence.
# ---------------------------------------------------------------------------
# Two real gas bill PDFs for this household's own GR-Residential rate, read
# directly (private/1-raw-data/gas-bills/), one summer/low-usage and one
# winter/high-usage statement so a fixed-charge floor small enough to hide
# under a high winter bill would not be missed. Every line item on both is
# either a straight $/therm rate or a percentage of one -- there is no line
# item on either bill that is a flat per-statement or per-day charge.
FIXED_CHARGE_EVIDENCE = [
    {
        "pdf": "private/1-raw-data/gas-bills/sdge_gas_2025-07-30.pdf",
        "statement_date": "2025-07-30",
        "period": "Jun 27, 2025 - Jul 28, 2025",
        "therms": 9.0,
        "total_charges_usd": 22.94,
        "line_items": [
            "Gas Service: 1 therm @ $2.04568 (4 of 32 days) + 8 therms @ "
            "$2.03321 (28 of 32 days) = $18.32",
            "Gas Energy Charge, Public Purpose Programs, State Regulatory "
            "Fee: each a flat $/therm rate on every therm (page 2-3 of the "
            "PDF)",
        ],
        "finding": "its printed line items contain no flat minimum or "
                   "fixed charge",
    },
    {
        "pdf": "private/1-raw-data/gas-bills/sdge_gas_2025-12-30.pdf",
        "statement_date": "2025-12-30",
        "period": "Nov 26, 2025 - Dec 26, 2025",
        "therms": 61.0,
        "total_charges_usd": 170.88,
        "line_items": [
            "Gas Service: 36 baseline therms @ $2.02136 + 25 nonbaseline "
            "therms @ $2.37552 = $132.16",
            "Gas Energy Charge: 10 therms @ $.47997 (5 of 31 days) + 51 "
            "therms @ $.52402 (26 of 31 days) = $31.53",
            "Public Purpose Programs: 61 therms @ $.115410 = $7.04",
            "State Regulatory Fee: 61 therms @ $.002500 = $0.15",
        ],
        "finding": "every component is volumetric here too",
    },
]


def fixed_charge_evidence():
    """FIXED_CHARGE_EVIDENCE with each statement's usage rank DERIVED from
    data/bill_periods_gas.csv, never typed. The typed period, therms and
    total charges of each entry were read off the PDF; they are checked
    against the parsed row for the same statement and fail closed on any
    difference, so a transcription slip cannot reach the artifact. The note
    then states where the statement's therms rank in the whole parsed corpus
    and in the fixed annual window, as computed."""
    periods = pd.read_csv(HPC.GAS_PERIODS_CSV)
    window = set(PB.SUMMARY_STATEMENTS_GAS)
    in_window = periods[periods["statement_date"].isin(window)]

    def rank(frame, therms):
        """1 = the highest-usage statement of `frame`."""
        return int((frame["therms"] > therms).sum()) + 1

    out = []
    for entry in FIXED_CHARGE_EVIDENCE:
        rows = periods[periods["statement_date"] == entry["statement_date"]]
        if len(rows) != 1:
            raise SystemExit(
                f"all_electric_endgame.py: fixed-charge evidence statement "
                f"{entry['statement_date']} has {len(rows)} rows in "
                "bill_periods_gas.csv, not exactly one")
        row = rows.iloc[0]
        typed = (entry["period"], entry["therms"], entry["total_charges_usd"])
        parsed = (row["period"], float(row["therms"]), float(row["billed_amount"]))
        if typed != parsed:
            raise SystemExit(
                f"all_electric_endgame.py: fixed-charge evidence for "
                f"{entry['statement_date']} is typed as {typed} but "
                f"bill_periods_gas.csv has {parsed}")
        therms = float(row["therms"])
        corpus_rank = rank(periods, therms)
        note = (f"a {therms:g}-therm statement, usage rank {corpus_rank} of "
                f"{len(periods)} parsed statements (1 is the highest; the "
                f"corpus runs from {periods['therms'].min():g} to "
                f"{periods['therms'].max():g} therms)")
        if entry["statement_date"] in window:
            note += (f" and rank {rank(in_window, therms)} of the "
                     f"{len(in_window)} in the fixed annual window "
                     f"({in_window['therms'].min():g} to "
                     f"{in_window['therms'].max():g} therms)")
        fields = {k: v for k, v in entry.items() if k != "finding"}
        out.append({**fields, "note": f"{note} -- {entry['finding']}",
                    "usage_rank_in_corpus": corpus_rank,
                    "corpus_statements": int(len(periods))})
    return out


def fixed_charge_regression():
    """Linear regression of all parsed billed periods' own (therms,
    billed_amount) pairs -- a real, script-computed number for index.html's
    existing qualitative "near-zero fixed floor" claim, not a restatement of
    it. Uses data/bill_periods_gas.csv directly (the same file heat_pump_
    conversion.py's own gas_savings_by_period() reads), no new data source.
    """
    periods = pd.read_csv(HPC.GAS_PERIODS_CSV)
    therms = periods["therms"].to_numpy(dtype=float)
    billed = periods["billed_amount"].to_numpy(dtype=float)
    slope, intercept = np.polyfit(therms, billed, 1)
    resid = billed - (slope * therms + intercept)
    # a crude standard error on the intercept, enough to say whether it is
    # distinguishable from zero given this corpus's own scatter -- not a
    # rigorous confidence interval, just a script-backed magnitude check.
    n = len(therms)
    dof = n - 2
    s2 = float((resid ** 2).sum() / dof)
    x_mean = float(therms.mean())
    sxx = float(((therms - x_mean) ** 2).sum())
    se_intercept = (s2 * (1.0 / n + x_mean ** 2 / sxx)) ** 0.5
    return {
        "n_periods": int(n),
        "slope_usd_per_therm": round(float(slope), 4),
        "intercept_usd": round(float(intercept), 2),
        "intercept_std_error_usd": round(se_intercept, 2),
        "note": (f"full-corpus diagnostic: all {n} parsed periods, statement dates "
                 f"{periods['statement_date'].min()} through "
                 f"{periods['statement_date'].max()}; newer statements extend "
                 "this evidence without moving the fixed annual savings window. "
                 "The fitted per-statement intercept is small relative to a "
                 "typical bill and within roughly one standard error of "
                 "zero given this corpus's own scatter -- consistent with, "
                 "not merely suggestive of, a genuinely zero fixed charge; "
                 "the bill PDFs above are the harder evidence, this "
                 "regression is a cross-check on the same claim, not a "
                 "replacement for reading the bill"),
    }


# ---------------------------------------------------------------------------
# AC2 -- what the non-heating floor actually is.
# ---------------------------------------------------------------------------
def cooking_fuel_evidence():
    """Whether cooking (and, by the same DATA-SOURCES-CHEATSHEET.md
    question, the water heater and space heating) run on gas or electricity,
    read from the ONE public-ok source for this fact: household.
    appliance_fuels.

    This deliberately does NOT read panel.schedule or panel.no_dryer_or_
    water_heater_circuit, even though this household's own panel schedule
    (read for issue #6) may well hold relevant evidence: TECHNICAL.md
    section 11.3 tiers both fields private-only precisely because "the same
    fact... is available publicly from appliance_fuels, which is where an
    artifact takes it from." Reading either into this script would put
    private intake detail (equipment photos, door-legend text) into this
    script's own committed output -- CLAUDE.md section 4 forbids that
    outright, and this repo's own pre-commit privacy gate refuses it
    mechanically."""
    appliance_fuels = hh.get("appliance_fuels", required=False)
    # A present-but-non-null answer is NOT the same as a resolved-favorably
    # answer: appliance_fuels is unstructured free text (DATA-SOURCES-
    # CHEATSHEET.md's own format hint is "cooking ____", not a fixed enum),
    # and an answer of e.g. "cooking: gas" would mean a third gas end use
    # DOES remain -- the opposite of resolved. This script deliberately does
    # NOT parse free text into a gas/electric verdict (auto-parsing nuance
    # like "gas cooktop but electric oven" risks silently misreading it,
    # which is itself a CLAUDE.md section 0 "never guess" violation), so
    # "answered_but_not_interpreted" is a real third state distinct from
    # both "not determined" and any claim of resolution -- see
    # third_end_use_gap below, which must not collapse this state into
    # "resolved" either (issue #20).
    return {
        "appliance_fuels_field_present": appliance_fuels is not None,
        "verdict": ("answered_but_not_interpreted" if appliance_fuels is not None
                   else "not determined"),
        "note": (
            "household.appliance_fuels was answered directly at intake, but "
            "this script does not parse free text into a gas/electric "
            "verdict -- read the field's own recorded value directly to "
            "determine this household's actual fuel mix; presence of an "
            "answer alone settles nothing about the third-end-use gap."
            if appliance_fuels is not None else
            "the DATA-SOURCES-CHEATSHEET.md appliance_fuels field -- the "
            "one public-ok source for what fuels this household's major "
            "appliances (pool, water heater, space heating, cooking) -- was "
            "never filled in private/household.yaml, so this script cannot "
            "determine, and does not guess, whether cooking here is gas or "
            "electric. Recommend: ask directly and record the answer in "
            "household.appliance_fuels, then re-run this script."),
    }


# A national, uncited-to-this-household benchmark (not measured for this
# house -- "estimated" tier): typical gas clothes dryer usage, used ONLY to
# size the possibility named in third_end_use_gap() below, never to assert
# a dryer exists. Two real figures found (a monthly-average vendor estimate
# at ~3.2 therms/month, and a load-frequency-based range of 4-9 therms/month
# for moderate-to-heavy laundry use); reported as a bracket, not a point
# estimate, since neither is specific to this household.
DRYER_THERMS_PER_MONTH_RANGE = (3.2, 9.0)

# A second national, uncited-to-this-household benchmark, same "estimated"
# tier and same evidentiary standard as DRYER_THERMS_PER_MONTH_RANGE above
# (issue #20): typical gas
# range/cooktop annual usage, used ONLY to size water_heater_share_
# sensitivity()'s own benchmark_incompatibility_check below, never to
# assert this household
# cooks with gas. Two real figures found: a specific annual figure for a
# typical 4-burner gas range (40-60 therms/yr -- chefsresource.com "How
# Many Therms Does a Gas Stove Use?" and prodhut.com, both 2026) and a
# broader monthly-usage-pattern estimate (3-10 therms/month = 36-120
# therms/yr -- learnmetrics.com, 2026) that corroborates the same order of
# magnitude from an independent estimation method. The narrower, more
# directly-annual figure (40-60) is used, since it is the more specific,
# directly-cited claim rather than one requiring an extra "how many hours a
# day" assumption on top.
COOKING_THERMS_YR_RANGE = (40.0, 60.0)
COOKING_THERMS_YR_BASIS = (
    "typical 4-burner gas range/cooktop annual usage -- chefsresource.com "
    "('How Many Therms Does a Gas Stove Use?') and prodhut.com, both 2026, "
    "corroborated in order of magnitude by a separate monthly-usage-pattern "
    "estimate (learnmetrics.com, 3-10 therms/month = 36-120 therms/yr, "
    "2026); consumer/contractor-guide tier evidence, the SAME evidentiary "
    "standard DRYER_THERMS_PER_MONTH_RANGE above already uses, not a "
    "primary utility or DOE study -- not measured for this household and "
    "not evidence that cooking here is gas")


def third_end_use_gap(floor_therms_yr, cooking_fuel):
    """AC2/AC6: whether a gas end use besides the water heater (cooking
    and/or a clothes dryer) might remain unconverted after this issue's own
    two named steps -- reported CONDITIONALLY, since household.
    appliance_fuels (the one public-ok source for this) is unanswered and
    this script does not infer a fuel mix from private panel data (see
    cooking_fuel_evidence's own docstring)."""
    lo, hi = DRYER_THERMS_PER_MONTH_RANGE
    lo_yr, hi_yr = round(lo * 12), round(hi * 12)
    lo_c, hi_c = COOKING_THERMS_YR_RANGE
    lo_c_yr, hi_c_yr = round(lo_c), round(hi_c)
    # NOTE: field_answered is presence-only, not resolution. appliance_fuels
    # is unstructured free text -- an answer of "cooking: gas" would mean a
    # third gas end use DOES remain, the opposite of resolved-in-the-
    # favorable-direction. Mere presence must never be reported as
    # "resolved"; only a human reading the field's own recorded text can
    # settle this (issue #20 -- reporting "resolved" from presence alone
    # would silently declare the gap closed on a household whose own answer
    # says cooking runs on gas).
    field_answered = cooking_fuel["appliance_fuels_field_present"]
    return {
        "gap": ("NOT DETERMINED whether a third gas end use (cooking, and/or "
                "a clothes dryer) remains unconverted after the water-heater "
                "and furnace steps priced here -- "
                "household.appliance_fuels, the one public-ok source for "
                "this household's own fuel mix, was never answered. If "
                "either is gas, the meter cannot actually be removed after "
                "just those two conversions." if not field_answered else
                "household.appliance_fuels has been answered -- read its "
                "own recorded text directly to determine whether cooking or "
                "a dryer here run on gas; this script does not parse free "
                "text into a verdict, so it cannot itself declare the gap "
                "closed."),
        "possible_dryer_rough_magnitude_therms_yr": [lo_yr, hi_yr],
        "possible_dryer_pct_of_floor_range": [round(100 * lo_yr / floor_therms_yr, 1),
                                              round(100 * hi_yr / floor_therms_yr, 1)],
        "possible_cooking_rough_magnitude_therms_yr": [lo_c_yr, hi_c_yr],
        "possible_cooking_pct_of_floor_range": [round(100 * lo_c_yr / floor_therms_yr, 1),
                                                round(100 * hi_c_yr / floor_therms_yr, 1)],
        "possible_cooking_basis": COOKING_THERMS_YR_BASIS,
        "pct_of_floor_denominator_therms_yr": floor_therms_yr,
        "pct_of_floor_denominator": (
            "the HDD regression's annual non-heating floor "
            "(non_heating_floor_therms_yr). The share scenarios in "
            "water_heater_conversion.water_heater_share_sensitivity do not use "
            "these percentages: each subtracts the benchmark's therms from the "
            "floor therms the statements hold "
            "(water_heater_conversion.floor_therms_annual)"),
        "basis": ("external benchmark (HomeGuide/SlashPlan-class contractor "
                  "and DOE-adjacent usage guides, 2026), not measured for "
                  "this household and not evidence a dryer exists here -- "
                  "sizes the possibility only, for the case where it does. "
                  f"Not separable from other shares of the {floor_therms_yr:g}"
                  "-therm/yr floor with the single, unsplit gas meter this "
                  "household has. The cooking benchmark above sizes a "
                  "SECOND, independent possibility the same way -- both can "
                  "in principle draw on the SAME floor at once, see "
                  "water_heater_share_sensitivity's own "
                  "benchmark_incompatibility_check."),
        "recommendation": ("answer household.appliance_fuels directly (a "
                           "single interview question, DATA-SOURCES-"
                           "CHEATSHEET.md section E1) to resolve this "
                           "before treating either conversion as sufficient "
                           "to remove the gas meter; a fully costed "
                           "gas-to-electric dryer conversion, if one turns "
                           "out to be needed, is not part of this study."),
        "not_priced_here": True,
    }


def annual_gas_periods(n_trailing=12):
    """The summary's fixed statement scope, never the newest archive rows.

    Bill intake can extend the corpus while gas.csv and the electricity model
    retain their original years. Missing or duplicated selected statements are
    data faults, not permission to replace a month with a newer statement.
    n_trailing selects a suffix WITHIN this explicit scope for callers that
    price a smaller subset. A fork changes the parser's shared statement list.
    """
    wanted = tuple(PB.SUMMARY_STATEMENTS_GAS)
    if not wanted or len(wanted) != len(set(wanted)):
        raise SystemExit("all_electric_endgame.py: SUMMARY_STATEMENTS_GAS must "
                         "contain a nonempty list of unique statement dates")
    periods = pd.read_csv(HPC.GAS_PERIODS_CSV)
    counts = periods["statement_date"].value_counts()
    missing = sorted(set(wanted) - set(counts.index))
    duplicate = sorted(s for s in wanted if counts.get(s, 0) > 1)
    if missing or duplicate:
        raise SystemExit(
            "all_electric_endgame.py: fixed annual gas scope is incomplete or "
            f"ambiguous: missing selected statements {missing}; duplicate selected "
            f"statements {duplicate}. Restore the selected rows; newer bills "
            "cannot replace them.")
    return (periods[periods["statement_date"].isin(wanted)]
            .sort_values("statement_date").tail(n_trailing).copy())


def gas_end_use_enumeration(iso):
    """AC2: every gas end use, quantified in therms, cross-checked against
    the metered total TWO independent ways -- the daily meter file's own
    annual total (trivially exact: a regression's floor + slope explain
    100% of what it fits) and, newly, the fixed annual gas BILLS'
    own printed therms (a second, independent meter reading -- the monthly
    statement read, not the export of one total per day)."""
    total = iso["annual_total_therms"]
    heating = iso["hdd_regression"]["heating_therms_yr"]
    floor = iso["hdd_regression"]["floor_therms_yr"]
    sum_pct_of_total = round(100 * (heating + floor) / total, 2)

    last12 = annual_gas_periods()
    bill_therms_12mo = float(last12["therms"].sum())
    bill_vs_meter_pct = round(100 * abs(bill_therms_12mo - total) / total, 2)

    cooking = cooking_fuel_evidence()
    return {
        "annual_total_therms_meter": total,
        "space_heating_therms_yr": heating,
        "non_heating_floor_therms_yr": floor,
        "sum_check": {
            "heating_plus_floor_therms": heating + floor,
            "pct_of_metered_total": sum_pct_of_total,
            "note": ("exact by construction: the HDD regression's own floor "
                     "(intercept) and heating slope are complementary "
                     "components of the same fit, so they sum to the fitted "
                     "annual total; this is the enumeration's internal "
                     "consistency check, not an independent cross-check"),
        },
        "independent_bill_cross_check": {
            "trailing_12_statement_therms": bill_therms_12mo,
            "daily_meter_annual_total_therms": total,
            "pct_difference": bill_vs_meter_pct,
            "note": (f"an independent check: {len(last12)} monthly statement reads "
                     f"selected by parse_bills.SUMMARY_STATEMENTS_GAS "
                     f"({last12.iloc[0]['statement_date']} through "
                     f"{last12.iloc[-1]['statement_date']}; statement dates) "
                     "against the unchanged daily Green Button "
                     "export's own annual sum -- two different meter-read "
                     "processes agreeing within "
                     f"{bill_vs_meter_pct}% is real corroboration, not "
                     "circular"),
        },
        "space_heating": {
            "therms_yr": heating,
            "source": "heat_pump_conversion.isolate_heating_therms() (HDD "
                      "regression, reused unmodified)",
        },
        "non_heating_floor": {
            "therms_yr": floor,
            "cooking_fuel_evidence": cooking,
            "floor_composition": (
                "not determined from committed public data -- at minimum the "
                "water heater; possibly also cooking and/or a clothes dryer, "
                "depending on this household's own fuel mix, which household."
                "appliance_fuels does not yet record (see cooking_fuel_"
                "evidence above)"),
            "not_further_separable": ("even where the fuel mix is known, "
                                      "individual appliance shares cannot be "
                                      "split from this household's single, "
                                      "unsplit gas meter -- see "
                                      "third_end_use_gap for the external "
                                      "benchmark bracket used only to size a "
                                      "POSSIBLE dryer share, never to invent "
                                      "a split of this figure"),
        },
        "third_end_use_gap": third_end_use_gap(floor, cooking),
    }


# ---------------------------------------------------------------------------
# AC3/AC4 -- water-heater conversion: floor gas savings + real-interval
# electric rebilling.
# ---------------------------------------------------------------------------
def _floor_capped_days(period_start, period_end, floor_per_day, period_total_therms,
                       water_heater_share=1.0):
    """One (day, therms) pair per real calendar day of the period: the
    constant floor_per_day allocated to EVERY real day, capped at that
    PERIOD's own real billed total divided evenly across its own days (a
    period plainly cannot have more floor gas attributed to it than it
    billed in total), times `water_heater_share`, the part of that placed
    floor the water heater is taken to be. The share applies to the floor the
    statement can hold, so the water heater and the floor's other uses always
    add up to the placed floor (HPC.ALLOCATION_RULE).

    This deliberately does NOT mirror heating's own _capacity_capped_days(),
    which caps against real DAILY data, because gas.csv's own daily
    resolution is measurably lumpy at this small a scale: 143 of 365 real
    days read BELOW floor_per_day (0.376 therms/day), all 143 of them at
    exactly 0.00 (the dataset is bimodal at this resolution -- every real
    day reads either 0.00 or >= 1.014 therms, with no partial values in
    between) -- ordinary meter-read-date batching noise (heat_pump_
    conversion.py's own module docstring documents the same read-date noise
    at the PERIOD level, "not uniformly small"). A day-level cap against
    that noise was tried and rejected (checked, not assumed: it silently
    zeroed out about 40% of the floor against the trailing-year HDD-
    regression total). The PERIOD-level real billed total has no such
    noise -- it is the actual meter read the statement was billed on -- and
    still catches the real physical constraint a day-level cap was really
    protecting: the lowest-usage statement of the fixed annual window
    (2025-07-30, 9 billed therms over 32 days; fixed_charge_evidence()
    derives that rank from the bill CSV) bills LESS in total than the annual-
    average floor_per_day times its own day count would imply (10.5 vs 9),
    since the regression's floor is a year-round AVERAGE and this
    household's real non-heating usage is not perfectly flat month to
    month -- capping at the period's own real total is what makes that
    physically impossible ("more floor gas than the meter read that month")
    unreachable, while still trusting the smoothed annual constant over any
    single day's read."""
    period_days = (period_end - period_start).days + 1
    day_floor = min(floor_per_day, period_total_therms / period_days) * water_heater_share
    return [(period_start + dt.timedelta(days=i), day_floor)
            for i in range(period_days)]


# --- Issue #20: floor removal must be priced at the TOP of each Gas Service
# segment's tier ladder, not the bottom. ---
#
# The dollar SAVINGS from removing any quantity X of usage from a bill is
# bill(T) - bill(T-X): a whole-bill delta, not an itemized "this appliance's
# own conceptual slice of the ladder" attribution. Because SDG&E's tiered
# rate is convex (the marginal $/therm is non-decreasing in total usage),
# bill(T) - bill(T-X) is ALWAYS exactly the cost of the TOP X therms of the
# ORIGINAL total T -- this is a general mathematical fact about savings from
# a reduction under an increasing-marginal-cost schedule, true regardless of
# which appliance the removed X therms are conceptually attributed to. It
# does not matter that the floor is "always-on, baseline-tier-shaped"
# usage; what matters is that the floor is the quantity being REMOVED here
# (the water heater converts, the rest of the bill's usage -- heating, and
# anything else -- stays), so it is the floor that is marginal to this
# removal, exactly mirroring heat_pump_conversion.py's own furnace-removal
# case (there, heating is what's removed, so heating is marginal and floor
# stays behind at the bottom).
#
# Pricing the floor at the CHEAP end, on the reasoning that "always-on usage
# occupies the cheap tier first", is wrong. A concrete counterexample: a 60-therm
# period, 20-therm baseline allowance, $2.00/$2.38 rates, removing 11 floor
# therms. True whole-bill savings (bill(60) - bill(49)): 11 x $2.38 =
# $26.18, since the period never drops below the baseline allowance and so
# every removed therm was marginal (nonbaseline). The bottom-of-ladder
# method gives 11 x $2.00 = $22.00 -- a 16% understatement, reproduced
# exactly by test_all_electric_endgame.py's own
# case_priced_at_top_of_ladder_matches_reviewers_hand_worked_example.
#
# The saving is therefore priced as exactly that whole-bill delta: two states
# of the period priced by heat_pump_conversion.period_gas_charges(), as billed
# and with the floor removed, on one series of segment totals. The marginal-
# slice form of the same saving (_priced_at_top_of_ladder(), below) is kept as
# the independent check.


# The half-therm bound HPC._gas_service_charge() applies to a segment that
# prints no nonbaseline rate, under the name this module's marginal-slice
# wrapper has always used. One value, owned by heat_pump_conversion.py.
FLOOR_ESTIMATION_TOLERANCE_THERMS = HPC.SEGMENT_ALLOCATION_TOLERANCE_THERMS


def _priced_at_top_of_ladder(total_therms, marginal_therms, baseline_allowance,
                             baseline_rate, nonbaseline_rate, context):
    """The MARGINAL-SLICE form of a Gas Service saving: the price of the top
    `marginal_therms` of a segment holding `total_therms`, which equals
    charge(total) - charge(total - marginal) on a two-tier ladder. A thin
    wrapper around heat_pump_conversion._gas_service_segment_tier_cost().

    Published savings are differences between directly priced states
    (HPC.period_gas_charges()). This function is the independent second
    statement of the same saving that gas_removal_states() checks those
    differences against.

    The only added logic: when the segment's bill printed no
    nonbaseline_rate (it never crossed into that tier) and the day-count
    shares would place at most FLOOR_ESTIMATION_TOLERANCE_THERMS of
    marginal_therms there, the bill's evidence wins and the full
    marginal_therms prices at the baseline rate. A larger apparent overflow
    reaches HPC's function unchanged, which fails closed on it."""
    if nonbaseline_rate is None or pd.isna(nonbaseline_rate):
        non_marginal = max(0.0, total_therms - marginal_therms)
        baseline_ceiling = min(baseline_allowance, total_therms)
        overlap_baseline = min(max(0.0, baseline_ceiling - non_marginal), marginal_therms)
        overflow = marginal_therms - overlap_baseline
        if overflow <= FLOOR_ESTIMATION_TOLERANCE_THERMS + 1e-9:
            return marginal_therms * baseline_rate
    return HPC._gas_service_segment_tier_cost(
        total_therms=total_therms, heating_therms=marginal_therms,
        baseline_allowance=baseline_allowance, baseline_rate=baseline_rate,
        nonbaseline_rate=nonbaseline_rate, context=context)


def _trailing_gas_periods(n_trailing):
    """annual_gas_periods() with parsed dates, oldest first."""
    trailing = annual_gas_periods(n_trailing)
    trailing["statement_date"] = pd.to_datetime(trailing["statement_date"]).dt.date
    trailing[["period_start", "period_end"]] = trailing["period"].str.split(
        " - ", expand=True).apply(lambda c: pd.to_datetime(c, format="%b %d, %Y").dt.date)
    return trailing.sort_values("period_start").reset_index(drop=True)


def _period_state(row, gas_detail, rate_override):
    """(context, positional arguments of HPC.period_gas_charges() up to the
    segments) for one statement row, with `rate_override` applied to the four
    rate columns only."""
    context = f"{row['statement_date']} [{row['period']}]"
    detail = gas_detail.get(str(row["statement_date"]))
    if not detail or not all(ct in detail for ct in
                             ("gas_service", "gas_energy", "other_fees")):
        raise SystemExit(
            f"all_electric_endgame.py: {context} is missing one or more "
            f"of gas_service/gas_energy/other_fees in bill_gas_detail.csv")
    return context, (
        row["period_start"], row["period_end"], row["therms"],
        row["baseline_allowance_therms"],
        HPC._apply_rate_override(detail["gas_service"], rate_override,
                                 ("baseline_rate", "nonbaseline_rate")),
        HPC._apply_rate_override(detail["gas_energy"], rate_override, ("energy_rate",)),
        HPC._apply_rate_override(detail["other_fees"], rate_override, ("other_fees_rate",)))


def floor_savings_by_period(iso, n_trailing=12, water_heater_share=1.0, rate_override=None):
    """Sibling of heat_pump_conversion.gas_savings_by_period(), priced for the
    non-heating FLOOR instead of the heating slice: each statement's saving is
    the difference between two directly priced states of that period on
    HPC.SEGMENT_TOTAL_SERIES -- as billed, and with the floor therms removed
    (HPC.period_gas_charges(), the same function the furnace figure uses).

    Restricted to the final `n_trailing` statements WITHIN the parser's pinned
    SUMMARY_STATEMENTS_GAS scope, never the newest statements in the archive.
    This is the same fixed annual window as the other gas figures and the one
    heat_pump_conversion.py's heating figure resolves to (its full-corpus
    loop contributes nothing outside this window; gas_removal_states() checks
    that to the cent). floor_savings_by_period() has no gas.csv dependency:
    _floor_capped_days() allocates against each period's BILLED total.

    `water_heater_share`: the floor's composition beyond "at least the water
    heater" is NOT DETERMINED (gas_end_use_enumeration, cooking_fuel_
    evidence). A share below 1.0 re-runs this same pricing against that share
    of each statement's placed floor, so water_heater_share_sensitivity is a
    real re-pricing, not a linear dollar-scaling of the 100%-floor figure.

    `rate_override` (issue #321): None prices each segment at its own printed
    rates (the published basis). A dict of the four gas rates re-prices the
    SAME floor therms at that one set of rates -- see
    heat_pump_conversion.matched_gas_rate_basis()."""
    trailing = _trailing_gas_periods(n_trailing)
    gas_detail = HPC.load_gas_detail()
    floor_per_day = iso["floor_therms_per_day"]

    rows = []
    total_savings, total_floor_therms = 0.0, 0.0
    for _, row in trailing.iterrows():
        context, state = _period_state(row, gas_detail, rate_override)
        capped_days = _floor_capped_days(
            row["period_start"], row["period_end"], floor_per_day, row["therms"],
            water_heater_share)
        floor_therms_period = sum(f for _, f in capped_days)
        savings = HPC.period_gas_saving(state, [], capped_days, context)
        total_savings += savings
        total_floor_therms += floor_therms_period
        rows.append({
            "statement_date": str(row["statement_date"]),
            "floor_therms_attributed": round(float(floor_therms_period), 2),
            "floor_savings_usd": round(float(savings), 2),
        })
    return rows, round(total_savings, 2), round(total_floor_therms, 2)


# A real, cited HPWH product family (Rheem ProTerra, the current market
# leader for this size class) rather than a generic assumption --
# manufacturer-published UEF (Uniform Energy Factor -- the correct metric
# for a storage-type water heater; it already folds in standby loss, unlike
# a furnace heat pump's COP) across its own model range, 2026-08.
HPWH_UEF_SCENARIOS = {"low_3.5": 3.5, "central_3.88": 3.88, "high_4.0": 4.0}

# The existing GAS water heater's own efficiency, needed to convert metered
# THERMS (fuel input) into delivered heat (the quantity a HPWH actually has
# to replace) -- the same role FURNACE_AFUE plays in heat_pump_
# conversion.py. DOE's current federal minimum Uniform Energy Factor for a
# gas STORAGE water heater of this household's likely size class (a
# residential 40-55 gallon tank) is 0.59-0.64; 0.60 is used, the low end of
# that band and also close to the historical minimum -- the SAME
# more-heat-pump-favorable convention heat_pump_conversion.py's own
# FURNACE_AFUE comment establishes (a less-efficient existing gas unit
# delivers LESS heat per therm, so LESS heat needs replacing, understating
# rather than overstating the HPWH's required kWh). This household's own
# water heater nameplate UEF was never recorded (not in private/
# household.yaml, no equipment photo archived the way the panel was for
# issue #6).
GAS_WH_UEF = 0.60
GAS_WH_UEF_NOTE = ("DOE federal minimum UEF for a residential gas storage "
                   "water heater, <=55 gal (0.64) / ~40 gal (~0.59) -- "
                   "energy.gov / hotwater.com DOE regulations pages, "
                   "2026-08 -- 0.60 used as the low end of that band, the "
                   "assumption most favorable to the heat pump (a more "
                   "efficient existing unit would mean MORE delivered heat "
                   "to replace, raising required kWh), not a worst-case "
                   "pick to flatter the electric side")

# Installed-cost bracket: general contractor-pricing guides (Angi, Fixr,
# HomeGuide, hotwater.com/A.O. Smith, 2026), not a CA-specific engineering
# study the way heat_pump_conversion.py's furnace figure is -- "estimated"
# tier, kept as a bracket rather than a single point estimate, following the
# same convention heat_pump_conversion.py's own INSTALL_COST_SENSITIVITY_USD
# uses for its own web-sourced (non-primary-study) bracket.
WH_INSTALL_COST_LOW_USD = 2800
WH_INSTALL_COST_CENTRAL_USD = 4200
WH_INSTALL_COST_HIGH_USD = 8000
WH_INSTALL_COST_NOTE = (
    "general contractor-pricing guides (Angi, Fixr, HomeGuide, hotwater.com "
    "/ A.O. Smith), 2026 -- not a CA-specific engineering study the way "
    "heat_pump_conversion.py's furnace figure is; central is Angi's own "
    "quoted installed average ($4,200), low/high are Fixr's/hotwater.com's "
    "own quoted brackets ($2,800-$8,000)")

# Same incentive research heat_pump_conversion.py already did for this
# household, re-cited rather than re-run: SGIP (the one CPUC program that
# DOES cover heat-pump water heaters specifically, unlike space-heating
# HVAC) closed its ratepayer budgets 2025-12-31 regardless of appliance
# type -- see heat_pump_conversion.INCENTIVE_USD's own docstring / sources
# list, which this script does not duplicate.
WH_INCENTIVE_USD = 0
WH_INCENTIVE_NOTE = ("SGIP (the CPUC program covering heat-pump water "
                     "heaters specifically) closed its ratepayer budgets "
                     "2025-12-31 regardless of appliance type -- see "
                     "heat_pump_conversion.INCENTIVE_USD's own sources "
                     "list, re-cited not re-verified")


ELECTRIC_SCHEDULE_RULE = (
    "each statement day's allocated water-heater therms are converted to "
    "electricity on that same date, except a statement day outside the "
    "electric window: its therms are placed on the electric-window day with "
    "the same calendar month and day, a modeled placement on a different "
    "date. The gas statements and the electric interval year do not cover "
    "the same days. This block counts both groups: days_on_the_same_date "
    "and therms_on_the_same_date keep their date; "
    "days_on_the_same_calendar_date_of_the_electric_window and "
    "therms_on_the_same_calendar_date_of_the_electric_window are the modeled "
    "placement, from statement_days_outside_the_electric_window to "
    "placed_on_electric_days. Each statement's replacement electricity is "
    "built from the therms its gas state removes")


def water_heater_statement_days(iso, n_trailing=12, water_heater_share=1.0):
    """[(statement_date, [(day, therms), ...]), ...]: the water heater's
    allocated therms on every day of every statement in the fixed annual
    window, from _floor_capped_days() with the arguments
    floor_savings_by_period() and gas_removal_states() give it. These are the
    therms the water-heater-removed gas state takes off each statement."""
    trailing = _trailing_gas_periods(n_trailing)
    floor_per_day = iso["floor_therms_per_day"]
    return [(str(row["statement_date"]),
             _floor_capped_days(row["period_start"], row["period_end"], floor_per_day,
                                row["therms"], water_heater_share))
            for _, row in trailing.iterrows()]


def water_heater_electric_schedule(d, statement_days):
    """Carries each statement's water-heater therms into the electric window
    (ELECTRIC_SCHEDULE_RULE; CLAUDE.md section 1b: energy is moved to actual
    destination intervals, not spread as an annual lump).

    `statement_days` is water_heater_statement_days()'s output. A statement
    day inside the electric window keeps its date. A day outside it goes to
    the window's day with the same calendar month and day (29 February to
    28 February when the window has no 29 February). The generator stops when
    a day has no such destination.

    Returns {"therms_by_electric_day": {date: therms},
             "by_statement": [{"statement_date", "therms", "statement_days",
                               "days_on_the_same_date",
                               "days_on_the_same_calendar_date_of_the_electric_window",
                               "therms_on_the_same_date",
                               "therms_on_the_same_calendar_date_of_the_electric_window",
                               "moved": [(statement day, electric day)],
                               "placements": [(electric day, therms)]}]}.
    Therms are unrounded; the placements of all statements sum to
    therms_by_electric_day."""
    electric_days = sorted(set(d["dt"].dt.date))
    if not electric_days:
        raise SystemExit("all_electric_endgame.py: d has no dates to place "
                         "the water heater's load into")
    in_window = set(electric_days)
    by_month_day = {}
    for day in electric_days:
        by_month_day.setdefault((day.month, day.day), day)
    therms_by_electric_day = dict.fromkeys(electric_days, 0.0)
    by_statement = []
    for statement_date, days in statement_days:
        placements, same_date, same_calendar_date = [], 0, 0
        same_date_therms, moved_therms, moved = 0.0, 0.0, []
        for day, therms in days:
            if day in in_window:
                target = day
                same_date += 1
                same_date_therms += therms
            else:
                target = by_month_day.get((day.month, day.day))
                if target is None and (day.month, day.day) == (2, 29):
                    target = by_month_day.get((2, 28))
                if target is None:
                    raise SystemExit(
                        f"all_electric_endgame.py: statement {statement_date} day "
                        f"{day} has no day with the same calendar date in the "
                        f"electric window ({electric_days[0]} to {electric_days[-1]}), "
                        "so its water-heater therms cannot be converted to "
                        "electricity on a real interval")
                same_calendar_date += 1
                moved_therms += therms
                moved.append((day, target))
            therms_by_electric_day[target] += therms
            placements.append((target, therms))
        by_statement.append({
            "statement_date": statement_date,
            "therms": sum(t for _, t in days),
            "statement_days": len(days),
            "days_on_the_same_date": same_date,
            "days_on_the_same_calendar_date_of_the_electric_window": same_calendar_date,
            "therms_on_the_same_date": same_date_therms,
            "therms_on_the_same_calendar_date_of_the_electric_window": moved_therms,
            "moved": moved,
            "placements": placements,
        })
    return {"therms_by_electric_day": therms_by_electric_day, "by_statement": by_statement}


def furnace_statement_schedule(iso, n_trailing=12):
    """The furnace's allocated heating therms per statement day, in the shape
    water_heater_electric_schedule() returns, from
    HPC.allocated_heating_days() with the arguments gas_removal_states() gives
    it. heat_pump_conversion.build_hp_load_series() converts each day's
    heating on that same date and nowhere else, so every placement keeps its
    date: a statement day the electric window does not cover converts nothing,
    and statement_therms_comparison() then reports the shortfall."""
    by_day, by_statement = {}, []
    for _, row in _trailing_gas_periods(n_trailing).iterrows():
        context = f"{row['statement_date']} [{row['period']}]"
        heat_days, _ = HPC.allocated_heating_days(
            row["period_start"], row["period_end"], float(row["therms"]), iso, context)
        for day, therms in heat_days:
            by_day[day] = by_day.get(day, 0.0) + therms
        by_statement.append({"statement_date": str(row["statement_date"]),
                             "therms": sum(t for _, t in heat_days),
                             "statement_days": len(heat_days),
                             "placements": list(heat_days)})
    return {"therms_by_electric_day": by_day, "by_statement": by_statement}


def statement_electric_therms(d, series, schedule, kwh_per_therm):
    """Per statement, the therms an added-load `series` actually converts:
    the kWh the series holds on the electric days the statement's therms were
    placed on, divided by `kwh_per_therm`. Read back from the SERIES that is
    re-billed, not from the schedule it was built from, so it is evidence of
    what the electric side prices. An electric day shared by two statement
    days is split between them in proportion to their therms."""
    day_kwh = series.groupby(d["dt"].dt.date).sum()
    day_therms = schedule["therms_by_electric_day"]
    out = []
    for statement in schedule["by_statement"]:
        kwh = sum(float(day_kwh.get(day, 0.0)) * therms / day_therms[day]
                  for day, therms in statement["placements"] if day_therms[day] > 0)
        out.append({"statement_date": statement["statement_date"],
                    "electric_load_kwh": kwh,
                    "electric_load_therms": kwh / kwh_per_therm})
    return out


def build_wh_load_series(d, ann_wh_kwh, day_therms=None):
    """Three added-Consumption Series (index-aligned to d), one per
    distribution scenario, mirroring heat_pump_conversion.build_hp_load_
    series's own solar-netting/interval-placement pattern but with a
    DIFFERENT day-weighting.

    `day_therms` ({date: therms}, water_heater_electric_schedule()'s
    therms_by_electric_day) gives each day the share of ann_wh_kwh its
    allocated water-heater therms are of the year's: the statement allocation
    the gas side removes, carried into the electric window. Only the
    proportions are used, so a schedule built at a 100% share serves every
    share. Without it each real calendar day `d` covers gets an EQUAL share
    of ann_wh_kwh (a constant daily rate with no statement allocation
    behind it); build() always supplies it.

      uniform         -- spread evenly across every interval of each day.
      super_off_peak  -- concentrated in each day's own super-off-peak
                 (rates.period()'s "sop" code) intervals -- the
                 discretionary-timer placement index.html describes as
                 physically realistic for a water heater (it can run on a
                 schedule, unlike a thermostat-driven heating load). This
                 is NOT a "midday" placement: on this household's EV-TOU-5
                 tariff sop is 00:00-06:00 plus 10:00-14:00 on weekdays and
                 00:00-14:00 on weekends (rates.period()) -- mostly
                 overnight and early-morning hours, only the weekday
                 10:00-14:00 slice genuinely coincides with peak solar. It
                 is named for the RATE PERIOD it targets (the genuinely
                 cheapest tariff period on this schedule, the same
                 convention heat_pump_conversion.build_hp_load_series uses
                 for its own sop-targeting `off_peak` scenario), not for a
                 daytime/solar-timer story: the scenario places load in
                 super-off-peak intervals, which is not the same thing as
                 "midday".
      on_peak -- concentrated in each day's own on-peak intervals -- the
                 illustrative high-cost lean, the water-heater-side bracket
                 partner to `super_off_peak`.

    Neither `super_off_peak` nor `on_peak` is a computed cost extremum, the
    same caveat heat_pump_conversion.build_hp_load_series states for its own
    on_peak/off_peak bracket."""
    dates = d["dt"].dt.date
    unique_dates = dates.unique()
    n_days = len(unique_dates)
    if n_days == 0:
        raise SystemExit("all_electric_endgame.py: d has no dates to place "
                         "the water heater's load into")
    if day_therms is None:
        day_kwh = dict.fromkeys(unique_dates, ann_wh_kwh / n_days)
    else:
        outside = sorted(set(day_therms) - set(unique_dates))
        total_therms = sum(day_therms.values())
        if outside or total_therms <= 0 or min(day_therms.values()) < 0:
            raise SystemExit(
                "all_electric_endgame.py: the water heater's day schedule must "
                "hold non-negative therms, some of them positive, on days of the "
                f"electric window only (total {total_therms:g} therms; "
                f"{len(outside)} days outside the window)")
        day_kwh = {day: ann_wh_kwh * day_therms.get(day, 0.0) / total_therms
                   for day in unique_dates}
    out = {"uniform": pd.Series(0.0, index=d.index),
           "super_off_peak": pd.Series(0.0, index=d.index),
           "on_peak": pd.Series(0.0, index=d.index)}
    fallback_days = {"super_off_peak": 0, "on_peak": 0}
    for day in unique_dates:
        kwh_per_day = day_kwh[day]
        if kwh_per_day == 0:
            continue
        mask = dates == day
        n = int(mask.sum())
        out["uniform"].loc[mask] += kwh_per_day / n

        sop_mask = mask & (d["p"] == "sop")
        n_sop = int(sop_mask.sum())
        if n_sop > 0:
            out["super_off_peak"].loc[sop_mask] += kwh_per_day / n_sop
        else:
            out["super_off_peak"].loc[mask] += kwh_per_day / n
            fallback_days["super_off_peak"] += 1

        on_mask = mask & (d["p"] == "on")
        n_on = int(on_mask.sum())
        if n_on > 0:
            out["on_peak"].loc[on_mask] += kwh_per_day / n_on
        else:
            out["on_peak"].loc[mask] += kwh_per_day / n
            fallback_days["on_peak"] += 1
    return out, fallback_days


def wh_electric_cost_scenarios(d, floor_therms_yr, day_therms=None, billed_series=None):
    """{uef_key: {dist_key: annual electric cost increase usd}}, same
    solar-absorb-first-then-grid-import netting and rates.bill_nem()
    re-billing pattern as heat_pump_conversion.electric_cost_scenarios --
    reused verbatim in structure, not reimplemented independently, since
    CLAUDE.md section 1b's requirement (real intervals, solar absorbed
    first, whole year re-billed) is identical for any added load.

    `billed_series`, when a dict, receives {(uef_key, dist_key): series}: the
    added-load series each re-bill priced, for a caller that checks what was
    billed rather than a series it builds again."""
    base_bill = R.bill_nem(d, imp="Consumption", exp="Generation")
    out = {}
    for uef_key, uef in HPWH_UEF_SCENARIOS.items():
        ann_wh_kwh = floor_therms_yr * HPC.KWH_PER_THERM * GAS_WH_UEF / uef
        if ann_wh_kwh <= 0:
            # Fails closed rather than a bare ZeroDivisionError below. No
            # caller passes water_heater_share=0.0 (see the module-level
            # comment above water_heater_share_sensitivity()), but the
            # named shares here are COMPUTED from external benchmarks
            # (water_heater_share_scenarios()), not constants, so a
            # benchmark reaching the whole allocated floor would otherwise
            # arrive here as a zero load.
            raise SystemExit(
                f"all_electric_endgame.py: wh_electric_cost_scenarios got "
                f"floor_therms_yr={floor_therms_yr:g}, giving a "
                f"non-positive ann_wh_kwh for {uef_key} -- refusing to "
                "price a zero-or-negative water-heating load")
        added, fallback_days = build_wh_load_series(d, ann_wh_kwh, day_therms)
        scen = {}
        for dist_key, series in added.items():
            total_added = float(series.sum())
            if abs(total_added - ann_wh_kwh) / ann_wh_kwh > 0.001:
                raise SystemExit(
                    f"all_electric_endgame.py: {uef_key}/{dist_key} added "
                    f"{total_added:.1f} kWh, not the {ann_wh_kwh:.1f} kWh "
                    "the water-heating load requires -- energy is not "
                    "conserved")
            absorbed = pd.concat([d["Generation"], series], axis=1).min(axis=1)
            remainder = series - absorbed
            f = d.copy()
            f["Generation"] = d["Generation"] - absorbed
            f["Consumption"] = d["Consumption"] + remainder
            assert abs(float(absorbed.sum() + remainder.sum()) - total_added) < 0.01, (
                uef_key, dist_key, "solar-netting step lost or duplicated energy")
            new_bill = R.bill_nem(f, imp="Consumption", exp="Generation")
            if billed_series is not None:
                billed_series[(uef_key, dist_key)] = series
            scen[dist_key] = {
                "added_kwh": round(total_added),
                "solar_absorbed_kwh": round(float(absorbed.sum())),
                "electric_cost_increase_usd": round(new_bill - base_bill, 2),
            }
        out[uef_key] = scen
        out[uef_key]["_fallback_days"] = fallback_days
    return out, round(base_bill, 2)


def joint_electric_cost_scenario(d, furnace_iso, furnace_cop, ann_wh_kwh, wh_day_therms=None,
                                 billed_series=None):
    """The COMBINED furnace + water-heater added-load series, netted against
    solar and re-billed ONCE -- the correct joint electric-cost delta for
    `sequencing_and_paybacks`'s own complete-transition scenario (issue #20).

    Independently billed loads can count the same physical export absorption twice.
    That physical overlap does not alone imply a dollar gap: billing remains additive
    inside fixed-sign monthly-energy and interval-NBC regions. This function sums
    the added-load series from `heat_pump_conversion.build_hp_load_series` and
    `build_wh_load_series`, absorbs solar once, and calls `rates.bill_nem()` once.
    It therefore preserves both physical allocation and any billing-boundary interaction.

    Neither `build_hp_load_series()` nor `build_wh_load_series()` enforces
    a per-interval kW/circuit-amperage cap -- each only allocates a day's
    (or heating-day's) total kWh across some subset of that day's own real
    intervals, with no check on how many watts that implies in any single
    interval. `rates.bill_nem()` itself has no demand-charge/kW-rate
    component either (rates.py: pure TOU-and-NEM netting on kWh, see its
    own module docstring) -- so summing the two series here changes
    electric BILLING correctly without interacting with, weakening, or
    needing any interval-level power cap. The real physical question --
    can the panel actually supply both loads at once -- is a PANEL-level
    check, already made CUMULATIVELY for the furnace heat pump and the
    water heater by `service_headroom_check()` (AC5, whose own docstring
    opens "cumulative headroom for furnace heat pump + water heater"); this
    function does not duplicate, weaken, or bypass that check.

    `billed_series`, when a dict, receives the two series whose sum this
    function re-bills, under "furnace" and "water_heater"."""
    furnace_added, ann_heat_kwh, _ = HPC.build_hp_load_series(d, furnace_iso, furnace_cop)
    wh_added, _ = build_wh_load_series(d, ann_wh_kwh, wh_day_therms)
    combined = furnace_added["uniform"] + wh_added["uniform"]
    if billed_series is not None:
        billed_series["furnace"] = furnace_added["uniform"]
        billed_series["water_heater"] = wh_added["uniform"]
    total_added = float(combined.sum())
    expected = ann_heat_kwh + ann_wh_kwh
    if expected > 0 and abs(total_added - expected) / expected > 0.001:
        raise SystemExit(
            f"all_electric_endgame.py: joint_electric_cost_scenario added "
            f"{total_added:.1f} kWh, not the {expected:.1f} kWh the "
            "combined furnace + water-heater load requires -- energy is "
            "not conserved")
    base_bill = R.bill_nem(d, imp="Consumption", exp="Generation")
    absorbed = pd.concat([d["Generation"], combined], axis=1).min(axis=1)
    remainder = combined - absorbed
    f = d.copy()
    f["Generation"] = d["Generation"] - absorbed
    f["Consumption"] = d["Consumption"] + remainder
    assert abs(float(absorbed.sum() + remainder.sum()) - total_added) < 0.01, (
        "joint_electric_cost_scenario: solar-netting step lost or duplicated energy")
    new_bill = R.bill_nem(f, imp="Consumption", exp="Generation")
    return {
        "furnace_added_kwh": round(ann_heat_kwh),
        "water_heater_added_kwh": round(ann_wh_kwh),
        "combined_added_kwh": round(total_added),
        "solar_absorbed_kwh": round(float(absorbed.sum())),
        "electric_cost_increase_usd": round(new_bill - base_bill, 2),
        "basis": ("uniform distribution for both loads, furnace at central "
                  "COP 3.5, water heater at the headline UEF -- matching "
                  "each conversion's own headline scenario basis"),
    }


def electric_interaction_overstatement(wh_electric_increase_usd, furnace_electric_increase_usd,
                                       joint_electric_increase_usd):
    """How much `complete_transition_payback`'s naive combined savings
    OVERSTATES the true combined savings by summing two INDEPENDENTLY
    rebilled electric-cost increases rather than rebilling the combined
    added-load series once (issue #20 -- the ELECTRIC-side counterpart to `tier_interaction_
    overstatement()`'s gas-side correction; same CLAUDE.md section 9
    requirement, "one pipeline per package figure").

    For a monthly energy bucket with net n, cost is
    energy * max(n, 0) - credit * max(-n, 0). Physical interval NBC adds
    NBC * max(interval_net, 0). Both are convex because energy >= credit
    and NBC >= 0. For nonnegative added loads a and b, each convex cost F
    satisfies F(n+a+b)-F(n) >= F(n+a)-F(n)+F(n+b)-F(n).
    The full-precision joint increase is therefore at least the independent
    sum. Equality holds inside linear regions; a strict gap needs a monthly
    energy or physical interval NBC zero boundary. Physical overlap alone
    does not establish a positive dollar interaction. Displayed inputs and
    this returned difference are rounded to cents."""
    independent_sum = round(wh_electric_increase_usd + furnace_electric_increase_usd, 2)
    overstatement = round(joint_electric_increase_usd - independent_sum, 2)
    return {
        "wh_independent_electric_increase_usd": wh_electric_increase_usd,
        "furnace_independent_electric_increase_usd": furnace_electric_increase_usd,
        "independent_sum_electric_increase_usd": independent_sum,
        "joint_electric_increase_usd": joint_electric_increase_usd,
        "overstatement_usd": overstatement,
        "note": ("Positive means the independent electric-cost increases understate "
                 "the joint increase and overstate combined savings. Convex monthly "
                 "energy and physical interval NBC charges give a nonnegative "
                 "interaction before display rounding. A strict gap needs a zero "
                 "boundary; shared physical export absorption alone is insufficient. "
                 "The combined loads are physically netted and rebilled once."),
    }


# Issue #20: the pure computation above
# prices the WHOLE non-heating floor as if it were 100% water heater, even
# though gas_end_use_enumeration's own cooking_fuel_evidence says that
# composition is NOT DETERMINED. CLAUDE.md section 0 forbids treating an
# unverified assumption as a headline point estimate -- this function
# propagates that uncertainty through as explicit scenarios instead of
# hiding it behind one number. 1.0 is the pure computation, kept because it
# is the mechanically correct answer to "if the whole floor is water
# heater"; the next two take third_end_use_gap's OWN possible-dryer therms
# (38 and 108 therms/yr) off the ALLOCATED floor, the therms the statements
# hold, so each row prices the dryer quantity it names (a household with no
# dryer needs no such adjustment at all, hence 1.0 remains a real, live
# possibility, not a straw-man ceiling).
#
# The three scenarios are not a bound. index.html's own cooking_
# fuel_evidence section says gas COOKING might ALSO share this same
# floor, unresolved by the same missing household.appliance_fuels answer --
# if cooking is gas, the true water-heater share could sit below the
# high-dryer scenario. COOKING_THERMS_YR_RANGE (same evidentiary tier as the dryer
# benchmark) sizes cooking's own possible claim on the floor the same way
# the dryer benchmark sizes the dryer's.
#
# The dryer-and-cooking-high-ends-combined RESIDUAL is NOT a scenario. A
# zero water-heater share with its own $0.00/yr savings and a "no payback"
# row is internally impossible, not merely unverified: this household
# is KNOWN to have a gas water heater today (gas_end_use_enumeration's own
# non_heating_floor.floor_composition states the floor is "at
# minimum the water heater"), so a scenario asserting the water heater's
# OWN share is exactly ZERO asserts something known false about
# this household, not an open question. The mechanical arithmetic (on this
# household's real data, 108 dryer-therms/yr + 60 cooking-therms/yr = 168,
# against a 137-therm/yr floor) only shows that DRYER_THERMS_PER_MONTH_
# RANGE's own high end and COOKING_THERMS_YR_RANGE's own high end -- two
# independent, uncited-to-this-household EXTERNAL benchmarks -- cannot BOTH
# be true simultaneously for this household; it does not show the water
# heater uses zero gas. A payback scenario built on that arithmetic would
# assert a known-false input as a live outcome (CLAUDE.md section 0). The
# mechanical number is kept -- it is a real, checkable computation, and
# shows exactly how far the two high ends overshoot the floor -- and is
# reported as
# `benchmark_incompatibility_check`, a diagnostic, NOT a member of
# `scenarios`: no floor_savings/electric_cost/net_savings/payback is
# computed or published for it, since a known-false input has no real
# payback to report. A small-but-nonzero floor share is not invented
# instead (CLAUDE.md section 0 forbids a
# floor value with no evidentiary basis just as much as it forbids an
# impossible zero -- no source pins what the true minimum water-heater
# share actually is, so any such number would itself be a guess).
DRYER_SCENARIO_KEYS = ("if_dryer_present_at_benchmark_low",
                       "if_dryer_present_at_benchmark_high")
FULL_FLOOR_SCENARIO_KEY = "100pct_full_floor"


def allocated_floor_therms(iso, n_trailing=12):
    """The UNROUNDED non-heating floor therms the fixed annual window's
    statements hold: _floor_capped_days() at a 100% share, summed over the
    statements floor_savings_by_period() and gas_removal_states() price.

    This is the quantity every share of the floor is a share OF. The HDD
    regression's annual floor (iso["hdd_regression"]["floor_therms_yr"]) is
    larger wherever a statement billed less than the regression's daily floor
    times its days, so a share of the regression floor is a different number
    of therms from the same share of this one."""
    trailing = _trailing_gas_periods(n_trailing)
    floor_per_day = iso["floor_therms_per_day"]
    return sum(
        sum(f for _, f in _floor_capped_days(
            row["period_start"], row["period_end"], floor_per_day, row["therms"]))
        for _, row in trailing.iterrows())


def water_heater_share_leaving(allocated_floor_therms_yr, other_use_therms_yr):
    """The water heater's share of the allocated floor once
    `other_use_therms_yr` of it belong to another appliance:
    (allocated - other) / allocated, unrounded, so that share times the
    allocated floor is exactly the allocated floor less the named therms.

    Stops the generator when the named therms leave nothing: this household
    runs a gas water heater, so a zero or negative remainder is not a case to
    price."""
    remaining = allocated_floor_therms_yr - other_use_therms_yr
    if other_use_therms_yr < 0 or remaining <= 0:
        raise SystemExit(
            f"all_electric_endgame.py: {other_use_therms_yr:g} therms/yr of another "
            f"gas use leave {remaining:.2f} of the {allocated_floor_therms_yr:.2f} "
            "allocated floor therms for the water heater -- refusing to price a "
            "zero-or-negative water-heating load")
    return remaining / allocated_floor_therms_yr


def water_heater_share_scenarios(iso, dryer_therms_yr_range):
    """{scenario key: {"water_heater_share" (unrounded), "dryer_therms_yr"}} for
    the three named scenarios. Each dryer scenario prices the dryer quantity
    it names: the benchmark's therms come off the allocated floor
    (allocated_floor_therms()), never a percentage of another quantity."""
    lo_dryer, hi_dryer = dryer_therms_yr_range
    allocated = allocated_floor_therms(iso)
    out = {FULL_FLOOR_SCENARIO_KEY: {"water_heater_share": 1.0, "dryer_therms_yr": 0.0}}
    for key, dryer in zip(DRYER_SCENARIO_KEYS, (lo_dryer, hi_dryer)):
        out[key] = {"water_heater_share": water_heater_share_leaving(allocated, dryer),
                    "dryer_therms_yr": float(dryer)}
    return out


def water_heater_share_sensitivity(iso, d, dryer_therms_yr_range,
                                   cooking_therms_yr_range, headline_uef,
                                   regression_floor_therms_yr, wh_day_therms=None):
    """AC3/AC4: floor_savings_annual_usd, electric cost, net
    savings and payback at explicit water-heater-share assumptions, each a
    REAL re-price (floor_savings_by_period + wh_electric_cost_scenarios
    re-run at the scaled floor_per_day/therms, not a linear dollar-scale of
    the 100% figure -- see floor_savings_by_period's own water_heater_share
    docstring paragraph). Headline-UEF, uniform-distribution basis only
    (matching this script's own primary reference elsewhere), to keep the
    output to the scenarios that matter rather than a full UEF x
    distribution x share cross product no reader asked for.

    Reports exactly THREE live scenarios (the whole allocated floor, and the
    allocated floor less the dryer benchmark's low-end and high-end therms),
    plus a separate, non-scenario `benchmark_incompatibility_check` -- see the
    module-level comment immediately above this function (issue #20) for why a fourth
    "0%-share" scenario
    is not published as a live payback outcome.

    Each dryer scenario removes the therms it names from the ALLOCATED floor
    (water_heater_share_scenarios()), so `floor_therms_annual` is the
    allocated floor less `dryer_therms_yr`. `regression_floor_therms_yr` is
    used only to state the benchmarks as percentages of the regression's
    floor in benchmark_incompatibility_check; no priced quantity uses it.
    `wh_day_therms` is the electric-window schedule of the water heater's
    statement therms (water_heater_electric_schedule()); every share scales
    it in proportion."""
    lo_dryer, hi_dryer = dryer_therms_yr_range
    lo_cooking, hi_cooking = cooking_therms_yr_range
    allocated = allocated_floor_therms(iso)
    share_scenarios = water_heater_share_scenarios(iso, dryer_therms_yr_range)
    scenarios = {}
    for key, scenario in share_scenarios.items():
        share = scenario["water_heater_share"]
        rows, savings_usd, therms_annual = floor_savings_by_period(iso, water_heater_share=share)
        if abs(therms_annual - (allocated - scenario["dryer_therms_yr"])) > 0.005 + 1e-9:
            raise SystemExit(
                f"all_electric_endgame.py: scenario {key} prices {therms_annual} "
                f"water-heater therms, not the {allocated:.2f} allocated floor "
                f"therms less the {scenario['dryer_therms_yr']:g} dryer therms it names")
        electric, _ = wh_electric_cost_scenarios(d, therms_annual, wh_day_therms)
        electric_increase = electric[headline_uef]["uniform"]["electric_cost_increase_usd"]
        net_savings = round(savings_usd - electric_increase, 2)
        scenarios[key] = {
            "water_heater_share": round(share, 4),
            "allocated_floor_therms_yr": round(allocated, 2),
            "dryer_therms_yr": scenario["dryer_therms_yr"],
            "floor_therms_annual": therms_annual,
            "floor_savings_annual_usd": savings_usd,
            "electric_cost_increase_usd": electric_increase,
            "annual_net_savings_usd": net_savings,
            "payback": {
                "low_install": HPC.payback_and_npv(
                    net_savings, WH_INSTALL_COST_LOW_USD, HPC.DISCOUNT_RATES, HPC.NPV_HORIZON_YEARS),
                "central_install": HPC.payback_and_npv(
                    net_savings, WH_INSTALL_COST_CENTRAL_USD, HPC.DISCOUNT_RATES, HPC.NPV_HORIZON_YEARS),
                "high_install": HPC.payback_and_npv(
                    net_savings, WH_INSTALL_COST_HIGH_USD, HPC.DISCOUNT_RATES, HPC.NPV_HORIZON_YEARS),
            },
        }

    hi_dryer_pct = round(100 * hi_dryer / regression_floor_therms_yr, 1)
    hi_cooking_pct = round(100 * hi_cooking / regression_floor_therms_yr, 1)
    combined_hi_pct = round(hi_dryer_pct + hi_cooking_pct, 1)
    combined_hi_therms = hi_dryer + hi_cooking
    # The share the two high ends would leave the water heater, on the floor
    # the scenarios price.
    residual_share = round(max(0.0, 1 - combined_hi_therms / allocated), 3)
    incompatible = residual_share <= 0.0
    benchmark_incompatibility_check = {
        "dryer_benchmark_high_therms_yr": float(hi_dryer),
        "cooking_benchmark_high_therms_yr": float(hi_cooking),
        "combined_therms_yr": float(combined_hi_therms),
        "allocated_floor_therms_yr": round(allocated, 2),
        "regression_floor_therms_yr": regression_floor_therms_yr,
        "pct_of_floor_denominator": "regression_floor_therms_yr",
        "dryer_benchmark_high_pct_of_floor": hi_dryer_pct,
        "cooking_benchmark_high_pct_of_floor": hi_cooking_pct,
        "combined_pct_of_floor": combined_hi_pct,
        "mechanical_residual_water_heater_share": residual_share,
        "verdict": "implausible_for_this_household" if incompatible else "not_triggered",
        "not_a_scenario": True,
        "note": ((
            f"the dryer benchmark's own high end ({hi_dryer:g} therms/yr) plus "
            f"the cooking benchmark's own high end ({hi_cooking:g} therms/yr) "
            f"together claim {combined_hi_therms:g} therms/yr, more than the "
            f"{allocated:.2f} floor therms the statements hold and more than "
            f"the regression's {regression_floor_therms_yr:g}-therm floor "
            f"({hi_dryer_pct}% plus {hi_cooking_pct}% = {combined_hi_pct}% of "
            "the regression floor). This "
            "household is KNOWN to have a gas water heater today (the premise this "
            "study prices; gas_end_use_enumeration's own "
            "non_heating_floor.floor_composition: 'at minimum the water "
            "heater'), so a scenario claiming the water heater's own share "
            "is exactly zero would assert something already known false, "
            "not merely unverified. The correct reading is the reverse: "
            "these two SPECIFIC external, uncited-to-this-household "
            "high-end benchmarks cannot BOTH be true simultaneously for "
            "this household -- at most one applies at its own high end "
            "here, or both apply at less than their own high ends -- not "
            "that the water heater consumes zero gas. This is NOT a "
            "payback scenario: no floor_savings/electric_cost/net_savings/"
            "payback is computed or published for it."
        ) if incompatible else (
            f"the dryer benchmark's own high end ({hi_dryer:g} therms/yr) plus "
            f"the cooking benchmark's own high end ({hi_cooking:g} therms/yr) "
            f"together claim {combined_hi_therms:g} therms/yr, less than the "
            f"{allocated:.2f} floor therms the statements hold, so the two "
            "high-end benchmarks are not mutually incompatible on this "
            "household's own numbers and no incompatibility is flagged."
        )),
    }

    return {
        "basis": ("household.appliance_fuels was never answered at intake, so "
                  "the floor's own composition beyond 'at least the water "
                  "heater' is NOT DETERMINED (see gas_end_use_enumeration). "
                  "These are ILLUSTRATIVE scenarios built from external, "
                  "uncited-to-this-household usage benchmarks (a typical gas "
                  "dryer and a typical gas range/cooktop), NOT a proven "
                  "mathematical bound on the water heater's own true share: "
                  "the 100pct scenario is the mechanically pure computation "
                  "(and remains live if this household has neither a gas "
                  "dryer nor gas cooking); the other two apply only the "
                  "dryer benchmark, at its low and high end: each subtracts "
                  "the benchmark's therms (dryer_therms_yr) from the "
                  "allocated floor (allocated_floor_therms_yr, the floor "
                  "therms the statements hold), so floor_therms_annual is "
                  "what that dryer leaves the water heater and "
                  "water_heater_share is their ratio. Every statement keeps "
                  "that share of the floor it holds. A THIRD "
                  "external benchmark (typical gas cooking, "
                  "COOKING_THERMS_YR_RANGE) is not folded into a fourth "
                  "scenario here -- see benchmark_incompatibility_check "
                  "below, which shows the dryer's and cooking's own high "
                  "ends together would claim more of the floor than exists, "
                  "which is evidence those two specific high-end "
                  "assumptions can't both hold at once for a household "
                  "known to run a gas water heater, not evidence the water "
                  "heater itself uses no gas. The true water-heater share "
                  "-- and the true payback -- could still be lower than "
                  "every scenario shown here (an even heavier dryer or "
                  "cooking load, or another unlisted gas end use, cannot be "
                  "ruled out from these benchmarks), or could be the full "
                  "100pct if this household has neither. Report the range "
                  "as illustrative, not as a settled bracket."),
        "headline_uef": headline_uef,
        "scenarios": scenarios,
        "benchmark_incompatibility_check": benchmark_incompatibility_check,
    }


def _wh_net_savings_at_share(iso, d, share, headline_uef, base_bill=None, unit_uniform_series=None,
                             wh_day_therms=None):
    """The water heater's real-repriced annual net savings ($) at an
    ARBITRARY water_heater_share, restricted to the (headline_uef, uniform)
    basis this script's own headline figures already use -- a leaner
    single-scenario rebill than wh_electric_cost_scenarios()'s own full
    3-UEF x 3-distribution grid, which sequencing_share_robustness()'s own
    bisection search below does not need (it calls this dozens of times).
    Reuses floor_savings_by_period() and build_wh_load_series() directly
    (not reimplemented) -- the SAME functions wh_electric_cost_scenarios()
    itself calls -- and rates.bill_nem() for the rebill, mirroring wh_
    electric_cost_scenarios()'s own solar-absorb-first netting pattern
    (CLAUDE.md section 1b). `base_bill` does not depend on `share`, so a
    caller running many trial shares (a bisection search) may compute it
    once and pass it in rather than re-billing the SAME unmodified year on
    every trial.

    `unit_uniform_series` is an optional PRECOMPUTED build_wh_load_series()
    "uniform" series for ann_wh_kwh=1.0 (built with the same `wh_day_therms`
    schedule, when there is one). build_wh_load_series()'s own
    uniform allocation has no share-dependent branching at all (every
    interval gets its day's fixed fraction of the year, divided by the day's
    interval count; a share scales every statement's therms alike, so the
    fractions do not move)
    -- so it is EXACTLY linear in ann_wh_kwh, and `unit_series *
    ann_wh_kwh` reproduces build_wh_load_series(d, ann_wh_kwh)["uniform"]
    exactly, not an approximation. build_wh_load_series() itself walks
    every one of ~365 real days with a fresh boolean mask over the whole
    year's own interval series (profiled at ~0.9s/call on this
    household's real archive) -- expensive to repeat on every one of a
    bisection search's dozens of trial shares for no reason, since only
    the SCALE changes between trials, never the shape. A caller running
    many trial shares should compute this once (`build_wh_load_series(d,
    1.0)[0]["uniform"]`) and pass it in."""
    _, savings_usd, therms_annual = floor_savings_by_period(iso, water_heater_share=share)
    if base_bill is None:
        base_bill = R.bill_nem(d, imp="Consumption", exp="Generation")
    ann_wh_kwh = therms_annual * HPC.KWH_PER_THERM * GAS_WH_UEF / HPWH_UEF_SCENARIOS[headline_uef]
    if unit_uniform_series is None:
        added, _ = build_wh_load_series(d, 1.0, wh_day_therms)
        unit_uniform_series = added["uniform"]
    series = unit_uniform_series * ann_wh_kwh
    absorbed = pd.concat([d["Generation"], series], axis=1).min(axis=1)
    remainder = series - absorbed
    f = d.copy()
    f["Generation"] = d["Generation"] - absorbed
    f["Consumption"] = d["Consumption"] + remainder
    new_bill = R.bill_nem(f, imp="Consumption", exp="Generation")
    assert abs(float(absorbed.sum() + remainder.sum()) - float(series.sum())) < 0.01, (
        "_wh_net_savings_at_share: solar-netting step lost or duplicated energy")
    return round(savings_usd - (new_bill - base_bill), 2)


CROSSOVER_KIND = "standalone_payback_crossover"
# Every outcome of comparing the two standalone paybacks across the searched
# water-heater shares. "No crossing" always says which appliance is shorter,
# and a payback that does not exist is its own outcome: none of them is a
# bare null that a reader could take for another.
CROSSOVER_CROSSING = "crossing_at_share"
CROSSOVER_WATER_HEATER_ALWAYS = "no_crossing_water_heater_shorter_at_every_share"
CROSSOVER_FURNACE_ALWAYS = "no_crossing_furnace_shorter_at_every_share"
CROSSOVER_ENDPOINT_TIE = "endpoint_tie"
CROSSOVER_NO_FINITE_PAYBACK = "no_finite_payback"
CROSSOVER_OUTCOMES = (CROSSOVER_CROSSING, CROSSOVER_WATER_HEATER_ALWAYS,
                      CROSSOVER_FURNACE_ALWAYS, CROSSOVER_ENDPOINT_TIE,
                      CROSSOVER_NO_FINITE_PAYBACK)
CROSSOVER_SEARCH_FLOOR_SHARE = 1e-4


def _crossover_water_heater_share(iso, d, headline_uef, target_payback_years, base_bill=None,
                                  install_usd=None, unit_uniform_series=None):
    """Compares the water heater's central-install standalone payback with
    `target_payback_years` (the furnace's standalone payback) across
    water_heater_share in [CROSSOVER_SEARCH_FLOOR_SHARE, 1] and returns
    {"outcome", "share", ...}. `outcome` is one of CROSSOVER_OUTCOMES:

      crossing_at_share   -- the two paybacks are equal at `share`, found by
                             bisection; below it the furnace is shorter
      no_crossing_water_heater_shorter_at_every_share
      no_crossing_furnace_shorter_at_every_share
      endpoint_tie        -- the paybacks are equal at an end of the interval
                             (`share` says which) and do not cross inside it
      no_finite_payback   -- the furnace has no positive saving, or the
                             water heater has none at either end of the
                             searched shares, so there is no pair of
                             paybacks to compare; `no_finite_payback_for`
                             names which

    `share` is null for every outcome but a crossing and an endpoint tie.
    Paybacks are compared at the one-decimal precision they are published at.

    Net savings is empirically monotonically INCREASING in water_heater_share
    on this household's real data, so payback years is monotonically
    DECREASING in share and a bisection is valid; that is a property of this
    real run, not proven for an arbitrary gas tariff, so the search checks
    both ends before it returns any outcome that describes the water heater
    and stops the generator if the ends contradict it (a shorter payback at
    the low end than at the 100% end, or a finite payback at the low end and
    none at the 100% end). That covers the endpoint ties, the no-crossing
    outcomes and the water heater's no_finite_payback as well as the
    bisection. A furnace with no payback is returned first: no water-heater
    share changes it.
    Reuses HPC.payback_and_npv() and _wh_net_savings_at_share() at each trial
    share."""
    install_usd = WH_INSTALL_COST_CENTRAL_USD if install_usd is None else install_usd
    if base_bill is None:
        base_bill = R.bill_nem(d, imp="Consumption", exp="Generation")
    if unit_uniform_series is None:
        added, _ = build_wh_load_series(d, 1.0)
        unit_uniform_series = added["uniform"]

    def payback_at(share):
        net = _wh_net_savings_at_share(iso, d, share, headline_uef, base_bill=base_bill,
                                       unit_uniform_series=unit_uniform_series)
        return HPC.payback_and_npv(
            net, install_usd, HPC.DISCOUNT_RATES, HPC.NPV_HORIZON_YEARS)["payback_years"]

    lo, hi = CROSSOVER_SEARCH_FLOOR_SHARE, 1.0

    def result(outcome, share=None, **extra):
        return {"outcome": outcome, "share": share, "searched_shares": [lo, hi], **extra}

    pb_hi = payback_at(hi)
    if target_payback_years is None:
        missing = ["furnace"] + (
            [] if pb_hi is not None else ["water_heater_at_100pct_share"])
        return result(CROSSOVER_NO_FINITE_PAYBACK, no_finite_payback_for=missing)
    pb_lo = payback_at(lo)
    # The order of the two ends is checked before ANY outcome about the water
    # heater is returned, the endpoint ties, the two no-crossing outcomes and
    # the missing payback at the 100% end included: each of them states what
    # holds across the whole interval from its two ends alone. No payback
    # (None) is longer than any finite one, at either end.
    if pb_hi is None:
        if pb_lo is not None:
            raise SystemExit(
                "all_electric_endgame.py: the water heater's standalone payback is "
                f"{pb_lo} yr at a {lo:g} share and it has no finite payback at 100% "
                f"(the furnace's is {target_payback_years} yr) -- payback is not "
                "decreasing in the share, so the two ends do not bound the shares "
                "between them and no crossover outcome can be stated")
        return result(CROSSOVER_NO_FINITE_PAYBACK,
                      no_finite_payback_for=["water_heater_at_100pct_share"])
    if pb_lo is not None and pb_lo < pb_hi:
        raise SystemExit(
            "all_electric_endgame.py: the water heater's standalone payback is "
            f"{pb_lo} yr at a {lo:g} share and {pb_hi} yr at 100% (the furnace's is "
            f"{target_payback_years} yr) -- payback is not decreasing in the share, "
            "so the two ends do not bound the shares between them and no "
            "crossover outcome can be stated")
    if pb_hi > target_payback_years:
        return result(CROSSOVER_FURNACE_ALWAYS)
    if pb_hi == target_payback_years:
        return result(CROSSOVER_ENDPOINT_TIE, share=hi)
    if pb_lo is not None and pb_lo < target_payback_years:
        return result(CROSSOVER_WATER_HEATER_ALWAYS)
    if pb_lo is not None and pb_lo == target_payback_years:
        return result(CROSSOVER_ENDPOINT_TIE, share=lo)
    for _ in range(40):
        mid = (lo + hi) / 2
        pb_mid = payback_at(mid)
        if pb_mid is None or pb_mid > target_payback_years:
            lo = mid
        else:
            hi = mid
        if hi - lo < 1e-4:
            break
    return {"outcome": CROSSOVER_CROSSING, "share": round(hi, 4),
            "searched_shares": [CROSSOVER_SEARCH_FLOOR_SHARE, 1.0]}


def _crossover_note(crossover, target_furnace_payback_years, basis_label):
    """One sentence set per CROSSOVER_OUTCOMES member; none names an
    installation order."""
    tail = (" It ranks two standalone paybacks and does not establish which "
            "appliance should be installed first.")
    outcome = crossover["outcome"]
    if outcome == CROSSOVER_NO_FINITE_PAYBACK:
        return ("no standalone payback comparison: "
                + " and ".join(crossover["no_finite_payback_for"]).replace("_", " ")
                + " has no positive annual saving on this basis, so no finite "
                "payback exists to compare and no crossover is defined.")
    furnace = f"{target_furnace_payback_years:g}-year {basis_label} simple payback"
    if outcome == CROSSOVER_CROSSING:
        return ("a standalone payback crossover: the water_heater_share at which "
                "the water heater's standalone central-install simple payback "
                f"equals the furnace's {furnace}, found by bisection on the same "
                "real-interval gas/electric re-pricing the named scenarios use. "
                "Below it the furnace has the shorter standalone payback." + tail)
    if outcome == CROSSOVER_WATER_HEATER_ALWAYS:
        return ("no standalone payback crossover in the searched shares: the water "
                "heater's standalone central-install simple payback is shorter "
                f"than the furnace's {furnace} at every share searched." + tail)
    if outcome == CROSSOVER_FURNACE_ALWAYS:
        return ("no standalone payback crossover in the searched shares: the "
                f"furnace's {furnace} is shorter than the water heater's "
                "standalone central-install simple payback at every share "
                "searched, the 100% share included." + tail)
    if outcome == CROSSOVER_ENDPOINT_TIE:
        return ("the two standalone simple paybacks are equal, at one-decimal "
                f"precision, at the {crossover['share']:g} end of the searched "
                f"shares (the furnace's {furnace}) and do not cross inside them."
                + tail)
    raise SystemExit(f"all_electric_endgame.py: unknown crossover outcome {outcome!r}")


def _name_or_tie(a_name, a_value, b_name, b_value, larger):
    """Which of two steps has the larger (or smaller) value, or "tie"."""
    if a_value == b_value:
        return "tie"
    return a_name if (a_value > b_value) == larger else b_name


def _share_robustness_on_basis(iso, d, headline_uef, wh_share_scenarios, furnace_install_usd,
                               furnace_annual_net_savings_usd, target_furnace_payback_years,
                               base_bill, unit_uniform_series, basis_label):
    """One furnace install-cost basis: at each named water-heater share, the
    two steps' annual figures (install cost, annual net saving, standalone
    simple payback), which step ranks first on each, and the outcome of
    comparing the two STANDALONE paybacks across shares.

    `furnace_install_usd` is the install cost that belongs to
    `target_furnace_payback_years` (the standalone cost for the standalone
    basis, the marginal-over-AC cost for the marginal basis), so the annual
    comparison uses the same cost the payback was computed from.

    Nothing here is an installation order. Every figure is a repeated
    whole-year figure; which appliance to install first also depends on
    ORDER_MISSING_INPUTS, at every share, the 100% share included."""
    furnace = {"install_usd": furnace_install_usd,
               "annual_net_savings_usd": furnace_annual_net_savings_usd}
    named = {}
    same_ranking = True
    inf = float("inf")
    furnace_pb = (target_furnace_payback_years
                  if target_furnace_payback_years is not None else inf)
    for key, share in wh_share_scenarios.items():
        net = _wh_net_savings_at_share(iso, d, share, headline_uef, base_bill=base_bill,
                                       unit_uniform_series=unit_uniform_series)
        pb = HPC.payback_and_npv(net, WH_INSTALL_COST_CENTRAL_USD, HPC.DISCOUNT_RATES,
                                 HPC.NPV_HORIZON_YEARS)["payback_years"]
        water_heater = {"install_usd": WH_INSTALL_COST_CENTRAL_USD,
                        "annual_net_savings_usd": net}
        wh_pb = pb if pb is not None else inf
        if wh_pb == inf and furnace_pb == inf:
            ranking = CROSSOVER_NO_FINITE_PAYBACK   # neither step has a payback to rank
        else:
            # shorter standalone payback listed first; a tie lists the water
            # heater first
            ranking = (["water_heater", "furnace"] if wh_pb <= furnace_pb
                       else ["furnace", "water_heater"])
        named[key] = {
            "water_heater_share": round(share, 4),
            "water_heater_annual_net_savings_usd": net,
            "water_heater_payback_years": pb,
            "water_heater_install_usd": WH_INSTALL_COST_CENTRAL_USD,
            "furnace_annual_net_savings_usd": furnace_annual_net_savings_usd,
            "furnace_install_usd": furnace_install_usd,
            "standalone_payback_ranking": ranking,
            **annual_comparison({"water_heater": water_heater, "furnace": furnace}),
        }
        same_ranking = same_ranking and ranking == ["water_heater", "furnace"]

    crossover = _crossover_water_heater_share(
        iso, d, headline_uef, target_furnace_payback_years, base_bill=base_bill,
        unit_uniform_series=unit_uniform_series)

    return {
        "furnace_payback_years_basis": basis_label,
        "furnace_payback_years": target_furnace_payback_years,
        "furnace_install_usd": furnace_install_usd,
        "named_scenarios": named,
        "standalone_payback_ranking_same_across_named_scenarios": same_ranking,
        "installation_order": ORDER_NOT_DETERMINED,
        "installation_order_missing_inputs": list(ORDER_MISSING_INPUTS),
        "crossover_kind": CROSSOVER_KIND,
        "crossover_establishes_installation_order": False,
        "crossover_outcome": crossover["outcome"],
        "crossover_water_heater_share": crossover["share"],
        "crossover_searched_shares": crossover["searched_shares"],
        "crossover_no_finite_payback_for": crossover.get("no_finite_payback_for", []),
        "crossover_note": _crossover_note(crossover, target_furnace_payback_years, basis_label),
    }


def sequencing_share_robustness(iso, d, headline_uef, wh_share_scenarios, furnace_install_usd,
                                furnace_annual_net_savings_usd, furnace_payback_years,
                                furnace_payback_years_marginal=None,
                                furnace_install_usd_marginal=None, wh_day_therms=None):
    """The two steps' annual comparison at each water-heater-share scenario
    water_heater_share_sensitivity() reports, and where their standalone
    paybacks cross. The headline figures are computed at the 100% share,
    which is not verified; the true share could sit below every scenario
    shown.

    Two facts are published per share, and neither is an installation order:

      1. Which step has the shorter standalone simple payback.
         `crossover_outcome` says whether that ranking flips across shares
         and `crossover_water_heater_share` where.
      2. Which step costs less to install and which saves more per year
         (annual_comparison()).

    The preferred installation order is "not_determined" at every share on
    both cost bases. An annual saving is a whole-year total: the furnace earns
    its saving in the heating months and the water heater all year, so over
    the interval between two installations either can be ahead, whatever the
    annual totals say. Settling it needs ORDER_MISSING_INPUTS.

    Each basis compares one furnace payback with the install cost it was
    computed from: the standalone cost by default (the basis of
    combined_install, CLAUDE.md section 2), and, when
    `furnace_payback_years_marginal` and `furnace_install_usd_marginal` are
    given, the marginal-over-AC-replacement cost as `marginal_basis`. No
    combined saving is computed at a non-headline share."""
    base_bill = R.bill_nem(d, imp="Consumption", exp="Generation")
    # Computed ONCE and reused for every trial share below -- see
    # _wh_net_savings_at_share()'s docstring for why this is exact.
    unit_uniform_series = build_wh_load_series(d, 1.0, wh_day_therms)[0]["uniform"]

    standalone = _share_robustness_on_basis(
        iso, d, headline_uef, wh_share_scenarios, furnace_install_usd,
        furnace_annual_net_savings_usd, furnace_payback_years,
        base_bill, unit_uniform_series, "standalone")

    marginal = None
    if furnace_payback_years_marginal is not None or furnace_install_usd_marginal is not None:
        if furnace_install_usd_marginal is None:
            raise SystemExit(
                "all_electric_endgame.py: sequencing_share_robustness() needs "
                "the furnace's marginal-over-AC install cost to test the "
                "marginal basis; a payback without the cost it was computed "
                "from cannot be compared")
        marginal = _share_robustness_on_basis(
            iso, d, headline_uef, wh_share_scenarios, furnace_install_usd_marginal,
            furnace_annual_net_savings_usd, furnace_payback_years_marginal,
            base_bill, unit_uniform_series, "marginal_over_ac_replacement")

    out = {
        "basis": ("at each water-heater share scenario: the two steps' install "
                  "costs, annual net savings and standalone simple paybacks, "
                  "and which step ranks first on each. These are repeated "
                  "whole-year comparisons; the preferred installation order is "
                  "not determined at any share. The true share is "
                  "not verified and could sit below every scenario shown. "
                  "Compared against the furnace's STANDALONE install cost (the basis "
                  "of combined_install)" + (
                      "; marginal_basis repeats the comparison against the "
                      "furnace's marginal-over-AC-replacement install cost, a "
                      "different hypothetical and not a second combined-"
                      "savings figure"
                      if marginal is not None else
                      "; no marginal-over-AC-replacement comparison was run for "
                      "this build")),
        **{k: v for k, v in standalone.items()
           if k not in ("furnace_payback_years_basis", "furnace_payback_years",
                        "furnace_install_usd")},
        "marginal_basis": marginal,
    }
    return out


# ---------------------------------------------------------------------------
# AC5 -- service headroom, reusing service_headroom.py's own committed
# artifact and its own physical_fit() function directly.
# ---------------------------------------------------------------------------
# NEC 422.13: a storage-type water heater of 3 imperial gallons or more is a
# CONTINUOUS load; branch conductors/OCPD sized at not less than 125% of the
# nameplate rating. A HPWH's own worst-case draw is its electric-resistance
# BACKUP element (typically 4,500 W at 240 V -- Rheem ProTerra spec sheets,
# 2026-08), not its compressor (2-3 A in normal heat-pump-only operation) --
# the code load has to cover the worst case, matching the "standard 30 A
# circuit" every manufacturer spec sheet found in this research calls for.
WH_BACKUP_ELEMENT_W = 4500
WH_CODE_LOAD_A = round(WH_BACKUP_ELEMENT_W / SH.SERVICE_VOLTAGE_V * 1.25, 2)
WH_CODE_LOAD_BASIS = ("NEC 422.13 (water heater as a continuous load, 125% "
                      "of nameplate) applied to a 4,500 W backup resistance "
                      f"element at {SH.SERVICE_VOLTAGE_V} V -- matches the "
                      "standard 30 A/240 V dedicated circuit every "
                      "manufacturer spec sheet found calls for")


def service_headroom_check():
    """AC5: cumulative headroom for furnace heat pump + water heater,
    reusing data/service_headroom.json's own already-committed cases
    (not re-deriving the gross-load envelope) and service_headroom.
    physical_fit() called directly (not reimplemented) for the water
    heater's own new-circuit physical fit."""
    sh_path = os.path.join(DATA, "service_headroom.json")
    if not os.path.exists(sh_path):
        raise SystemExit(f"all_electric_endgame.py: {sh_path} not found -- "
                         "run service_headroom.py first")
    sh = json.load(open(sh_path))
    cases = {c["case"]: c for c in sh["cases"]}

    hp_only = cases["heat_pump_only"]
    hp_replaces_ac = cases["heat_pump_replaces_ac"]
    spare = hp_only["remaining_headroom_a"]
    spare_conservative = spare["conservative_basis"]["binding"]
    spare_measured = spare["measured_basis"]["binding"]

    # Physical space: the water heater needs a NEW 240 V circuit (no
    # existing circuit to reuse -- panel.no_dryer_or_water_heater_circuit),
    # unlike the furnace, which reuses the existing A/C circuit
    # (heat_pump_replaces_ac, no new breaker or space). spaces_free is the
    # SAME already-committed panel figure service_headroom.py's own
    # second_evse_only case already uses for an equivalent new-240V-circuit
    # case.
    spaces_free = hp_only["spaces"]["spaces_free"]
    physical_fit = SH.physical_fit(new_2pole_breakers=1, spaces_free=spaces_free,
                                   adjacent_free_pairs=None)

    after_wh_conservative = round(spare_conservative - WH_CODE_LOAD_A, 4)
    after_wh_measured = round(spare_measured - WH_CODE_LOAD_A, 4)

    # after_wh_* is a CEILING on the furnace heat pump's own MCA (the
    # largest unit that would still fit alongside a full-code water
    # heater) -- it is NOT a verified combined fit, because the furnace
    # heat pump's own equipment ampacity is never subtracted anywhere in
    # this computation. heat_pump_only's remaining_headroom_a is itself a
    # SOLVED-FOR term (its own service_headroom.json note: "No heat pump
    # has been selected, so the term is solved for rather than assumed:
    # this is the largest minimum circuit ampacity that fits") -- it
    # already equals the panel's total spare capacity with a heat pump's
    # own draw at zero, not a headroom figure with a real unit's demand
    # already debited. heat_pump_replaces_ac's own remaining_headroom_a is
    # the SAME shape (also solved-for, per its own "remaining_is": "the
    # largest heat-pump MCA that fits...") -- crediting the outgoing A/C's
    # removed load changes the ceiling's SIZE, not the fact that it is
    # still a ceiling, not a fixed remaining number for an assumed unit.
    # Nowhere in this issue's own furnace analysis is one specific
    # heat-pump model selected: heat_pump_conversion.py prices a COP
    # BRACKET (COP_SCENARIOS: 2.8/3.5/4.2), not one nameplate MCA. So a
    # 'pass' verdict here would assert something not knowable from this
    # artifact. A 'fail' verdict does NOT have that problem: if the
    # ceiling is already negative on BOTH bases, the water heater's own
    # fixed code load alone -- with ZERO heat pump amps added -- already
    # exceeds spare capacity, which holds regardless of which heat pump,
    # if any, is eventually chosen.
    ampacity_verdict = ("fail" if after_wh_conservative < 0 and after_wh_measured < 0
                        else "not_determined")

    return {
        "basis": ("furnace heat pump reuses the existing A/C circuit "
                  "(service_headroom.json's own heat_pump_replaces_ac "
                  "case, verdict "
                  f"{hp_replaces_ac['ampacity_verdict']!r}) -- that verdict "
                  "credits the outgoing A/C's own removed demand against "
                  "the historical summer coincident PEAK the panel's spare "
                  "capacity is measured from; it says nothing about the "
                  "incoming heat pump's own equipment ampacity (MCA), "
                  "which this check never subtracts because no specific "
                  "heat-pump model is selected anywhere in the furnace analysis (heat_pump_conversion.py prices a "
                  "COP bracket, not one nameplate unit). The water "
                  "heater's own new 30 A/240 V circuit, whose code load IS "
                  "fixed and known, is checked against the SAME panel-wide "
                  "spare capacity heat_pump_only's own case already "
                  "establishes (fixed_added_load_a=0, i.e. before any new "
                  "240 V load); what is left after that subtraction is a "
                  "CEILING on the furnace heat pump's own MCA, not a "
                  "verified combined installation -- see known_gap"),
        "water_heater_code_load_a": WH_CODE_LOAD_A,
        "water_heater_code_load_basis": WH_CODE_LOAD_BASIS,
        "spare_before_any_new_load_a": {
            "conservative_basis": spare_conservative, "measured_basis": spare_measured},
        "spare_after_water_heater_a": {
            "conservative_basis": after_wh_conservative, "measured_basis": after_wh_measured},
        "ampacity_verdict": ampacity_verdict,
        "physical_fit_verdict": physical_fit,
        "physical_fit_basis": (
            f"spaces_free={spaces_free} (data/service_headroom.json, panel "
            "occupancy); a 240 V circuit needs 2 adjacent full-size spaces "
            "-- service_headroom.physical_fit() called directly, not "
            "reimplemented"),
        "hard_blocker": physical_fit == "fail",
        "hard_blocker_note": (
            "PHYSICAL PANEL SPACE, not ampacity, is the binding constraint: "
            f"only {spaces_free} free full-size space(s) remain and a new "
            "240 V water-heater circuit needs 2 -- this fails regardless of "
            "how much amperage headroom the ampacity check above shows. "
            "The furnace conversion frees no space of its own (it reuses "
            "the A/C's existing circuit), so it does not relieve this "
            "blocker either. Resolving it (a subpanel, tandem-breaker "
            "consolidation, or removing another circuit) is not analyzed here." if physical_fit == "fail" else
            "no physical-space blocker found"),
        "known_gap": ("TWO gaps, not one. (1) service_headroom.json's own "
                      "cases are built from a SUMMER coincident-peak "
                      "measurement window (service_headroom.py's gross-load "
                      "reconstruction); a water heater and a space-heating "
                      "heat pump both draw the most in WINTER, a season "
                      "the underlying measurement window does not cover -- "
                      "the same already-documented gap heat_pump_"
                      "conversion.py's own module docstring names for the "
                      "furnace's added load. This check inherits that gap "
                      "rather than resolving it. (2) No specific furnace "
                      "heat-pump model has been selected anywhere in this analysis -- heat_pump_conversion.py "
                      "prices a COP bracket (COP_SCENARIOS: 2.8/3.5/4.2), "
                      "not one nameplate unit -- so spare_after_water_"
                      "heater_a is a CEILING on the largest heat-pump MCA "
                      "that would still fit, not a verified combined "
                      "installation: this check cannot certify that any "
                      "real unit fits (ampacity_verdict is 'not_"
                      "determined' whenever that ceiling is non-negative). "
                      "The one exception is a genuine 'fail': if "
                      "spare_after_water_heater_a is already negative on "
                      "BOTH bases, even a zero-amp heat pump would not "
                      "fit, which holds regardless of gap (2). What would "
                      "settle gap (2): a specific heat-pump model's "
                      "nameplate MCA, checked against "
                      "spare_after_water_heater_a."),
    }


# ---------------------------------------------------------------------------
# AC6 -- meter removal research (WebSearch, cited; CLAUDE.md section 0: say
# so explicitly wherever a definitive citable answer was not found).
# ---------------------------------------------------------------------------
METER_REMOVAL_RESEARCH = {
    "removal_fee": {
        "finding": "no fee to remove/cap a gas meter in most circumstances",
        "confidence": "not a primary SDG&E tariff citation -- a consumer "
                      "advocacy resource (QuitCarbon), not SDG&E's own "
                      "tariff book, states this plainly; SDG&E's own "
                      "disconnection page (sdge.com/disconnection, fetched "
                      "2026-08) describes the STOP-SERVICE PROCESS (call "
                      "877-789-9866 or use the online Stop Service portal) "
                      "but does not itself state a dollar fee either way "
                      "for a customer-requested, non-delinquency "
                      "disconnection",
        "sources": [
            "https://www.quitcarbon.com/help/removing-your-gas-meter "
            "(fetched 2026-08)",
            "https://www.sdge.com/disconnection (fetched 2026-08)",
        ],
    },
    "voluntary_disconnection_process": {
        "finding": ("SDG&E Rule 11.H (ELECTRIC tariff, "
                    "sdge.com/sites/default/files/elec_elec-rules_erule11.pdf"
                    ", fetched 2026-08): a customer requesting service "
                    "discontinuance must give >= 2 business days' notice; "
                    "the customer remains responsible for charges until "
                    "the requested date. No fee is named in this rule for "
                    "a customer-requested discontinuance."),
        "confidence": ("this is the ELECTRIC rules PDF, not the gas book -- "
                       "the analogous GAS Rule 11 PDF could not be located "
                       "at a working URL during this research; SDG&E's gas "
                       "and electric tariff books commonly mirror this "
                       "class of customer-service rule, but that parallel "
                       "was NOT independently confirmed for gas "
                       "specifically. NOT DETERMINED for gas without "
                       "reading the actual gas Rule 11."),
        "sources": [
            "https://www.sdge.com/sites/default/files/elec_elec-rules_erule11.pdf "
            "(fetched 2026-08, ELECTRIC rules)",
        ],
    },
    "reconnection_fee_nonpayment": {
        "finding": "SDG&E eliminated residential reconnection fees for "
                   "NONPAYMENT-related disconnections as of 2020-06-20 "
                   "(a CPUC decision) -- a different scenario from a full "
                   "voluntary meter removal followed by a later NEW gas "
                   "service installation, but indicative of SDG&E's current "
                   "posture toward reconnection-type fees generally.",
        "confidence": "well-sourced for the nonpayment case specifically; "
                      "does not directly answer the voluntary-removal case",
        "sources": ["web search, 2026-08 (secondary sources; no direct "
                    "CPUC decision document was fetched)"],
    },
    "future_reconnection_cost": {
        "finding": "NOT DETERMINED. A gas meter fully removed (not merely "
                   "capped) and later wanted again is, functionally, a NEW "
                   "gas service installation, not a same-day reconnection: "
                   "SDG&E's own 'Schedule SE' (Service Establishment "
                   "Charge) tariff governs new/re-instituted service, and a "
                   "secondary source cited a $5.85 SEC figure, but this "
                   "could not be verified against a current, fetchable "
                   "SDG&E tariff PDF during this research, and it is not "
                   "clear that figure (if current) covers the full real "
                   "cost of restoring gas to a fully-capped/removed line "
                   "(a licensed plumber's line inspection/pressure test and "
                   "a permit are the typical real-world requirements for "
                   "bringing a capped gas line back into service, per "
                   "general industry practice, not an SDG&E-specific "
                   "citation).",
        "confidence": "not determined -- stated as such rather than guessed",
        "what_would_settle_it": ("SDG&E's own current Gas Rules tariff book "
                                 "(Rule 11 and Schedule SE), or a direct "
                                 "call to SDG&E's tariff line "
                                 "(858-654-1748 / tariffbook@sdge.com, "
                                 "found via sdge.com/rates-and-regulations/"
                                 "current-and-effective-tariffs, 2026-08)"),
    },
}


GAS_STATES = ("as_billed", "water_heater_removed", "furnace_removed", "both_removed")
GAS_CHARGE_TYPES = ("gas_service", "gas_energy", "other_fees")
# One dollar a therm on every charge and both tiers: three dollars a therm
# whatever the segments are. Used only by gas_removal_states()'s flat-rate
# check.
FLAT_CHECK_RATES = {"baseline_rate": 1.0, "nonbaseline_rate": 1.0,
                    "energy_rate": 1.0, "other_fees_rate": 1.0}
FLAT_CHECK_USD_PER_THERM = 3.0


def _marginal_slice_saving(state, already_removed_days, removed_days, context):
    """The gas saving from removing `removed_days` from a period that has
    `already_removed_days` removed already, stated as MARGINAL SLICES: the
    period's read before the removal and the therms taken off it are each
    prorated to the rate segments by days, and each segment's slice is priced
    from the top of what the segment holds, by _priced_at_top_of_ladder() (Gas
    Service) and HPC._flat_segment_cost() (the two flat charges). It prices a
    slice where HPC.period_gas_charges() prices two whole states, and writes
    the day-count share out itself, so agreement between the two checks the
    tier arithmetic. It uses the same proration; the checks that do not are
    gas_removal_states()'s flat-rate and therm-conservation checks."""
    start, end, therms, allowance, gs_segs, ge_segs, of_segs = state
    period_days = (end - start).days + 1
    gs_ranges = HPC._segment_day_ranges(
        start, end, [x["segment_days"] for x in gs_segs], f"{context} gas_service")
    ge_ranges = HPC._segment_day_ranges(
        start, end, [x["segment_days"] for x in ge_segs], f"{context} gas_energy")
    of_ranges = HPC._other_fees_day_ranges(
        gs_ranges, ge_ranges, of_segs, context, therms) or [(start, end)]
    read = max(0.0, therms - sum(t for _, t in already_removed_days))
    taken_total = min(sum(t for _, t in removed_days), read)
    total = 0.0
    for charge_type, ranges, segs in (("gas_service", gs_ranges, gs_segs),
                                      ("gas_energy", ge_ranges, ge_segs),
                                      ("other_fees", of_ranges, of_segs)):
        for (seg_start, seg_end), seg in zip(ranges, segs):
            share = ((seg_end - seg_start).days + 1) / period_days
            held, taken = read * share, taken_total * share
            if charge_type == "gas_service":
                total += _priced_at_top_of_ladder(
                    total_therms=held, marginal_therms=taken,
                    baseline_allowance=allowance * share,
                    baseline_rate=seg["baseline_rate"],
                    nonbaseline_rate=seg["nonbaseline_rate"],
                    context=f"{context} gas_service segment {seg['segment']}")
            else:
                rate = seg["energy_rate" if charge_type == "gas_energy" else "other_fees_rate"]
                total += HPC._flat_segment_cost(taken, rate)
    return total


def gas_removal_states(iso, n_trailing=12, rate_override=None, water_heater_share=1.0):
    """The fixed annual window's gas bill in FOUR directly priced states, all
    on HPC.SEGMENT_TOTAL_SERIES: as billed, water heater removed, furnace
    removed, both removed.

    Every gas saving in this artifact is a difference between two of these
    states, each priced by HPC.period_gas_charges():
        an appliance alone     = as billed - that appliance removed
        both                   = as billed - both removed
        the final step         = first appliance removed - both removed
    Each state's period read is the billed therms less the therms removed,
    and every per-therm charge prorates that read by days
    (HPC.COUNTERFACTUAL_READ_RULE). Under a convex (tiered) rate the two
    standalone savings sum to at least the joint saving; that gap is
    `interaction_usd`.

    The removed therms come from ONE feasible allocation of each statement's
    billed therms (HPC.ALLOCATION_RULE): the floor first, of which the water
    heater is `water_heater_share`; then heating, in what the floor leaves
    (HPC.allocated_heating_days()); then the rest. No state can remove more
    than a statement billed; the generator stops if one does. The same
    allocated therms drive the replacement electricity.

    Three checks, each failing closed:
      therm conservation  -- per statement, water heater + other floor uses +
                             furnace + rest = billed, and each state's read is
                             the billed therms less what that state removes;
      flat-rate check     -- the four states re-priced at one dollar a therm on
                             every charge must cost three dollars times the
                             state's therms. With one rate the segment
                             boundaries cannot matter, so this does not repeat
                             the proration it checks;
      marginal-slice check -- the joint saving re-derived as two sequenced
                             marginal slices in each order
                             (_marginal_slice_saving()); checks the tier
                             arithmetic.
    `as_billed_vs_printed_usd` compares the as-billed state with the
    statements' printed charges; the difference is the statement's whole-therm
    rounding of each segment, which the unrounded series does not reproduce.

    `rate_override` re-prices the same therms at one set of gas rates."""
    trailing = _trailing_gas_periods(n_trailing)
    gas_detail = HPC.load_gas_detail()
    floor_full = iso["floor_therms_per_day"]

    totals = {name: dict.fromkeys(GAS_CHARGE_TYPES, 0.0) for name in GAS_STATES}
    state_therms = dict.fromkeys(GAS_STATES, 0.0)
    flat_usd = dict.fromkeys(GAS_STATES, 0.0)
    placed = dict.fromkeys(("billed", "water_heater", "other_floor_uses", "furnace", "rest",
                            "furnace_clipped_to_billed"), 0.0)
    slices = {"water_heater_first": 0.0, "furnace_first": 0.0}
    rows = []
    for _, row in trailing.iterrows():
        context, state = _period_state(row, gas_detail, rate_override)
        _, flat_state = _period_state(row, gas_detail, FLAT_CHECK_RATES)
        start, end, therms = row["period_start"], row["period_end"], float(row["therms"])
        floor_days = _floor_capped_days(start, end, floor_full, therms, water_heater_share)
        # Heating is placed after the WHOLE floor, whatever share of the floor
        # the water heater is, exactly as heat_pump_conversion.py places it.
        heat_days, allocation = HPC.allocated_heating_days(start, end, therms, iso, context)
        if [d for d, _ in floor_days] != [d for d, _ in heat_days]:
            raise SystemExit(
                f"all_electric_endgame.py: {context} floor and heating "
                "allocations do not cover the same days")
        water_heater = sum(f for _, f in floor_days)
        furnace = sum(h for _, h in heat_days)
        other_floor = allocation["floor_therms"] - water_heater
        rest = therms - water_heater - other_floor - furnace
        if min(water_heater, other_floor, furnace, rest) < -1e-9:
            raise SystemExit(
                f"all_electric_endgame.py: {context} allocates more therms than "
                f"the statement's {therms:g} billed (water heater "
                f"{water_heater:.4f}, other floor uses {other_floor:.4f}, furnace "
                f"{furnace:.4f}, rest {rest:.4f})")
        removed = {
            "as_billed": [],
            "water_heater_removed": floor_days,
            "furnace_removed": heat_days,
            "both_removed": [(d, f + h) for (d, f), (_, h) in zip(floor_days, heat_days)],
        }
        expected_read = {"as_billed": therms, "water_heater_removed": therms - water_heater,
                         "furnace_removed": therms - furnace,
                         "both_removed": therms - water_heater - furnace}
        charges = {name: HPC.period_gas_charges(*state, removed[name], context)
                   for name in GAS_STATES}
        if any(sum(charges[name]["gas_service_unpriced_therms"]) > 1e-6
               for name in GAS_STATES):
            raise SystemExit(
                f"all_electric_endgame.py: {context} holds Gas Service therms "
                "above a segment's allowance share with no printed "
                "nonbaseline_rate in bill_gas_detail.csv, so a state total "
                "cannot be priced -- baseline_allowance_therms or the rate "
                "extraction disagrees with the bill.")
        for name in GAS_STATES:
            if (charges[name]["removed_beyond_billed_therms"] > 1e-9
                    or abs(charges[name]["period_read_therms"] - expected_read[name]) > 1e-9):
                raise SystemExit(
                    f"all_electric_endgame.py: {context} state {name} reads "
                    f"{charges[name]['period_read_therms']:.4f} therms, not the "
                    f"{expected_read[name]:.4f} its allocation leaves -- a state "
                    "removed therms the statement did not bill")
            for charge_type in GAS_CHARGE_TYPES:
                totals[name][charge_type] += charges[name][f"{charge_type}_usd"]
            state_therms[name] += expected_read[name]
            flat_usd[name] += HPC.period_gas_charges(
                *flat_state, removed[name], context)["total_usd"]
        for key, value in (("billed", therms), ("water_heater", water_heater),
                           ("other_floor_uses", other_floor), ("furnace", furnace),
                           ("rest", rest),
                           ("furnace_clipped_to_billed", allocation["heating_clipped_therms"])):
            placed[key] += value
        slices["water_heater_first"] += (
            _marginal_slice_saving(state, [], floor_days, context)
            + _marginal_slice_saving(state, floor_days, heat_days, context))
        slices["furnace_first"] += (
            _marginal_slice_saving(state, [], heat_days, context)
            + _marginal_slice_saving(state, heat_days, floor_days, context))
        billed = charges["as_billed"]["total_usd"]
        rows.append({
            "statement_date": str(row["statement_date"]),
            "billed_therms": therms,
            "water_heater_therms": round(water_heater, 2),
            "other_floor_uses_therms": round(other_floor, 2),
            "furnace_therms": round(furnace, 2),
            "rest_therms": round(max(0.0, rest), 2),
            "furnace_therms_clipped_to_billed": round(allocation["heating_clipped_therms"], 2),
            "as_billed_usd": round(billed, 2),
            "water_heater_alone_saving_usd": round(
                billed - charges["water_heater_removed"]["total_usd"], 2),
            "furnace_alone_saving_usd": round(
                billed - charges["furnace_removed"]["total_usd"], 2),
            "both_saving_usd": round(billed - charges["both_removed"]["total_usd"], 2),
        })

    bill = {name: sum(totals[name].values()) for name in GAS_STATES}
    saving = {"water_heater_alone": bill["as_billed"] - bill["water_heater_removed"],
              "furnace_alone": bill["as_billed"] - bill["furnace_removed"],
              "both": bill["as_billed"] - bill["both_removed"]}
    for order, value in slices.items():
        if abs(value - saving["both"]) > 0.005:
            raise SystemExit(
                f"all_electric_endgame.py: the joint gas saving is "
                f"{saving['both']:.4f} as the difference between two priced "
                f"states but {value:.4f} as two sequenced marginal slices "
                f"({order}) -- the two derivations disagree")
    for name in GAS_STATES:
        expected = FLAT_CHECK_USD_PER_THERM * state_therms[name]
        if abs(flat_usd[name] - expected) > 1e-6:
            raise SystemExit(
                f"all_electric_endgame.py: state {name} costs {flat_usd[name]:.6f} "
                f"at one dollar a therm on every charge, not the {expected:.6f} "
                f"its {state_therms[name]:.4f} therms require -- the proration "
                "lost or invented therms")
    if abs(placed["billed"] - placed["water_heater"] - placed["other_floor_uses"]
           - placed["furnace"] - placed["rest"]) > 1e-6:
        raise SystemExit(
            "all_electric_endgame.py: the appliance allocation does not add back "
            f"to the billed therms: {placed}")
    interaction_by_type = {
        charge_type: round(
            2 * totals["as_billed"][charge_type]
            - totals["water_heater_removed"][charge_type]
            - totals["furnace_removed"][charge_type]
            - (totals["as_billed"][charge_type] - totals["both_removed"][charge_type]), 2) + 0.0
        for charge_type in GAS_CHARGE_TYPES}
    printed = None
    if rate_override is None:
        printed_usd = round(float(trailing["billed_amount"].sum()), 2)
        printed = {
            "as_billed_state_usd": round(bill["as_billed"], 2),
            "printed_charges_usd": printed_usd,
            "difference_usd": round(round(bill["as_billed"], 2) - printed_usd, 2),
            "note": ("the as-billed state priced on the unrounded day-count "
                     "shares against the statements' printed charges "
                     "(data/bill_periods_gas.csv billed_amount). A statement "
                     "bills whole therms per segment; the series does not "
                     "round, so the two differ by the price of fractions of "
                     "a therm. Savings are differences between states on "
                     "this one series, not against the printed total."),
        }
    return {
        "segment_total_series": HPC.SEGMENT_TOTAL_SERIES,
        "counterfactual_read_rule": HPC.COUNTERFACTUAL_READ_RULE,
        "allocation_rule": HPC.ALLOCATION_RULE,
        "statements": int(len(trailing)),
        "water_heater_share": water_heater_share,
        "appliance_therms": {key: round(value, 2) for key, value in placed.items()},
        "appliance_therms_rounding": APPLIANCE_THERMS_ROUNDING_NOTE,
        "by_statement_sum_less_annual_therms": {
            key: round(sum(r[column] for r in rows) - round(placed[key], 2), 2) + 0.0
            for key, column in APPLIANCE_THERMS_ROW_COLUMNS.items()},
        "state_therms": {name: round(state_therms[name], 2) for name in GAS_STATES},
        "gas_charges_usd": {name: round(bill[name], 2) for name in GAS_STATES},
        "gas_savings_usd": {name: round(value, 2) for name, value in saving.items()},
        "final_step_gas_savings_usd": {
            "furnace_after_water_heater": round(
                bill["water_heater_removed"] - bill["both_removed"], 2),
            "water_heater_after_furnace": round(
                bill["furnace_removed"] - bill["both_removed"], 2),
        },
        "final_step_basis": ("the first appliance's removed state less the "
                             "both-removed state: two directly priced states "
                             "on one segment-total series"),
        "interaction_usd": round(
            saving["water_heater_alone"] + saving["furnace_alone"] - saving["both"], 2),
        "interaction_by_charge_type_usd": interaction_by_type,
        "therms_removed_beyond_billed": 0.0,
        "therm_conservation_check": {
            "billed_therms": round(placed["billed"], 2),
            "placed_therms": round(placed["water_heater"] + placed["other_floor_uses"]
                                   + placed["furnace"] + placed["rest"], 2),
            "agrees": True,
            "basis": ("per statement, water heater + other floor uses + furnace "
                      "+ rest equal the billed therms, and each state's read "
                      "equals the billed therms less the therms that state "
                      "removes; the generator stops otherwise"),
        },
        "flat_rate_check": {
            "usd_per_therm": FLAT_CHECK_USD_PER_THERM,
            "state_charges_usd": {name: round(flat_usd[name], 2) for name in GAS_STATES},
            "state_therms_times_rate_usd": {
                name: round(FLAT_CHECK_USD_PER_THERM * state_therms[name], 2)
                for name in GAS_STATES},
            "agrees": True,
            "basis": ("the four states re-priced at one dollar a therm on each of "
                      "the three charges and both tiers. With one rate the rate "
                      "segment boundaries cannot change a charge, so each state "
                      "must cost three dollars times its therms; the generator "
                      "stops otherwise"),
        },
        "marginal_slice_check": {
            "both_removed_saving_usd": {k: round(v, 2) for k, v in slices.items()},
            "agrees_with_state_difference": True,
            "basis": ("the joint saving re-derived as two sequenced marginal "
                      "slices per segment, in each order; it must match the "
                      "difference between the as-billed and both-removed "
                      "states to half a cent or the generator stops. It checks "
                      "the tier arithmetic on the same proration"),
        },
        "as_billed_vs_printed_usd": printed,
        "by_statement": rows,
    }


def tier_interaction_overstatement(iso, n_trailing=12, rate_override=None,
                                   water_heater_share=1.0):
    """How much the SUM of the two standalone gas savings overstates the
    joint saving: `[bill(T)-bill(T-F)] + [bill(T)-bill(T-H)]` against
    `bill(T) - bill(T-F-H)`, with all four bills priced as states on one
    series by gas_removal_states(). Under a convex (tiered) rate the sum is
    never less than the joint saving, because the shared top of the ladder
    is priced twice; where the two removals together exceed a segment's
    billed therms the flat charges contribute as well.

    Returns `overstatement_usd` (all three charge types), its split by charge
    type, and the full `states` record it was derived from. Restricted to the
    final `n_trailing` statements of the fixed annual scope, the window
    floor_savings_by_period() uses."""
    states = gas_removal_states(iso, n_trailing, rate_override, water_heater_share)
    return {
        "overstatement_usd": states["interaction_usd"],
        "overstatement_by_charge_type_usd": states["interaction_by_charge_type_usd"],
        "states": states,
        "note": ("the two standalone gas savings summed, less the joint "
                 "saving, each a difference between directly priced states on "
                 "one segment-total series. Non-negative under a convex rate."),
    }


# ---------------------------------------------------------------------------
# AC3/AC7 -- sequencing and the two paybacks.
# ---------------------------------------------------------------------------
def _cents(usd):
    """Whole cents, so dollar comparisons never go through float subtraction."""
    return int(round(usd * 100))


# The preferred INSTALLATION ORDER of the two appliances is not determined by
# anything this artifact holds. Every saving here is a repeated whole-year
# figure. Both orders end at the same joint saving and the same combined cost;
# they differ only between the two installations, and what each appliance
# saves in that interval depends on WHEN the interval falls: the furnace earns
# its saving in the heating months, the water heater all year. Between a late
# July and a late August installation the furnace saves nothing and the water
# heater saves a month of gas, so the water heater first is ahead over that
# interval even where the furnace has the lower cost and the larger annual
# saving. No installation dates are inputs, so the order stays not determined
# at every water-heater share and on both cost bases. The annual figures are
# published as what they are.
ORDER_NOT_DETERMINED = "not_determined"
ORDER_MISSING_INPUTS = [
    "the installation dates of the two appliances (the length and season of "
    "the interval between them)",
    "a discount rate for that interval",
    "the decision objective (for example least cost outstanding, or most "
    "saving while only one step is done)",
]
ORDER_NOT_DETERMINED_NOTE = (
    "the preferred installation order is not determined. The savings here are "
    "repeated whole-year figures. Both orders end at the same joint saving and "
    "combined cost and differ only between the two installations; what each "
    "appliance saves in that interval depends on its dates, because the "
    "furnace saves in the heating months and the water heater all year. The "
    "installation dates, a discount rate and the decision objective are not "
    "inputs of this artifact.")
PAYBACK_RANKING_BASIS = (
    "standalone simple payback ranking: the appliance with the shorter "
    "standalone payback is listed first. It ranks two annual figures and is "
    "not an installation order.")
SEQUENCE_KIND = "illustrative"
SEQUENCE_NOTE = (
    "each of the two possible sequences is priced the same way and published "
    "under by_order; neither is a chosen or preferred sequence")


def annual_comparison(steps):
    """The repeated-whole-year comparison of two steps, as facts about annual
    figures. `steps` is {name: {"install_usd", "annual_net_savings_usd"}} at
    each step's STANDALONE saving. Returns which step costs less to install,
    which saves more per year, and whether one step does both
    (`annual_dominance`). None of it is an installation order: see
    ORDER_NOT_DETERMINED_NOTE."""
    (a, x), (b, y) = steps.items()
    lower_cost = _name_or_tie(a, x["install_usd"], b, y["install_usd"], larger=False)
    larger_saving = _name_or_tie(a, _cents(x["annual_net_savings_usd"]),
                                 b, _cents(y["annual_net_savings_usd"]), larger=True)
    dominant = None
    for first, f, other, o in ((a, x, b, y), (b, y, a, x)):
        if (f["install_usd"] <= o["install_usd"]
                and _cents(f["annual_net_savings_usd"]) >= _cents(o["annual_net_savings_usd"])
                and (f["install_usd"] < o["install_usd"]
                     or _cents(f["annual_net_savings_usd"]) > _cents(o["annual_net_savings_usd"]))):
            dominant = first
    return {
        "lower_install_cost_step": lower_cost,
        "larger_annual_net_saving_step": larger_saving,
        "annual_dominance": "holds" if dominant else "does_not_hold",
        "step_with_lower_cost_and_larger_annual_saving": dominant,
        "annual_comparison_basis": (
            "repeated whole-year figures at each step's standalone saving; a "
            "step dominates when it costs no more and saves no less per year "
            "than the other, and is strictly better on one of the two"),
        "installation_order": ORDER_NOT_DETERMINED,
        "installation_order_missing_inputs": list(ORDER_MISSING_INPUTS),
    }


def _sequenced_step(saving_usd, install_usd):
    """One step's simple payback with an explicit status. A non-positive
    saving never repays its cost: payback_years is null, status no_payback."""
    pb = HPC.payback_and_npv(saving_usd, install_usd, HPC.DISCOUNT_RATES,
                             HPC.NPV_HORIZON_YEARS)
    return {"install_usd": install_usd,
            "status": "payback" if pb["payback_years"] is not None else "no_payback",
            **pb}


def sequenced_step_paybacks(steps, joint_annual_net_savings_usd,
                            interaction_overstatement_usd, fixed_charge_release_usd,
                            rounding_slack_cents=2):
    """Each conversion step priced IN SEQUENCE, for both possible sequences,
    symmetrically. Neither sequence is chosen: the installation order is not
    determined (ORDER_NOT_DETERMINED_NOTE).

    In a sequence the first step converts an otherwise unconverted home, so
    its saving is its standalone saving. The final step converts a home whose
    other appliance is already electric, so its saving is the INCREMENTAL one:
    joint saving minus the first step's saving. The final step therefore
    carries the whole gas-tier and electricity interaction; its standalone
    saving credits it with dollars the first step already claimed.

    `steps` is {name: {"install_usd", "annual_net_savings_usd"}} with each
    saving the step's STANDALONE net saving. `interaction_overstatement_usd`
    is the sum of the tier and electricity corrections that
    `joint_annual_net_savings_usd` already nets out.

    Two identities are checked and fail closed:
      first-step saving + final-step incremental saving = joint saving
      final-step incremental saving
          = its standalone saving + fixed-charge release - interaction
    The second derives the incremental saving a different way, from the
    corrections rather than from the joint total. The joint total is priced
    directly (joint gas states less one joint electric rebill) while the
    standalone savings and the two corrections are each rounded to cents on
    their own, so the two routes may differ by rounding alone:
    `rounding_slack_cents`, two cents by default, covers that and nothing
    larger."""
    names = list(steps)
    if len(names) != 2:
        raise SystemExit(
            "all_electric_endgame.py: sequenced_step_paybacks() prices exactly "
            f"two steps; got {names}")
    joint_c = _cents(joint_annual_net_savings_usd)

    def one_order(first, last):
        first_saving = round(steps[first]["annual_net_savings_usd"], 2)
        incremental = round((joint_c - _cents(first_saving)) / 100, 2)
        independent = round(
            steps[last]["annual_net_savings_usd"] + fixed_charge_release_usd
            - interaction_overstatement_usd, 2)
        if abs(_cents(incremental) - _cents(independent)) > rounding_slack_cents:
            raise SystemExit(
                f"all_electric_endgame.py: with {first} first, {last}'s incremental "
                f"saving is {incremental} as joint minus first step but {independent} "
                "as its standalone saving less the interaction corrections -- the "
                "joint saving and the corrections disagree by more than rounding")
        last_standalone = _sequenced_step(
            round(steps[last]["annual_net_savings_usd"], 2), steps[last]["install_usd"])
        add_back = round(first_saving + incremental, 2)
        if abs(_cents(add_back) - joint_c) > 1:
            raise SystemExit(
                f"all_electric_endgame.py: with {first} first, the two step savings "
                f"sum to {add_back}, not the joint saving "
                f"{joint_annual_net_savings_usd}")
        return {
            "sequence": [first, last],
            "sequence_kind": SEQUENCE_KIND,
            "first_step": {
                "step": first,
                "savings_basis": "standalone",
                "annual_net_savings_usd": first_saving,
                **_sequenced_step(first_saving, steps[first]["install_usd"]),
            },
            "final_step": {
                "step": last,
                "savings_basis": "incremental",
                "annual_incremental_net_savings_usd": incremental,
                "standalone_annual_net_savings_usd": round(
                    steps[last]["annual_net_savings_usd"], 2),
                "standalone_minus_incremental_usd": round(
                    (_cents(steps[last]["annual_net_savings_usd"])
                     - _cents(incremental)) / 100, 2),
                "standalone_payback_years": last_standalone["payback_years"],
                "standalone_status": last_standalone["status"],
                **_sequenced_step(incremental, steps[last]["install_usd"]),
            },
            "joint_annual_net_savings_usd": joint_annual_net_savings_usd,
            "step_savings_sum_usd": add_back,
            "step_savings_add_back_to_joint": True,
        }

    a, b = names
    return {
        "basis": ("each step priced in sequence: the first step at its "
                  "standalone saving, the final step at its incremental "
                  "saving (joint saving minus the first step's saving), so "
                  "the two step savings add back to the joint saving. "
                  "Standalone install costs for both steps. Simple payback "
                  "is install cost divided by that step's saving; a "
                  "non-positive saving has no payback."),
        "sequence_kind": SEQUENCE_KIND,
        "sequence_note": SEQUENCE_NOTE,
        "installation_order": ORDER_NOT_DETERMINED,
        "installation_order_missing_inputs": list(ORDER_MISSING_INPUTS),
        "installation_order_note": ORDER_NOT_DETERMINED_NOTE,
        "interaction_overstatement_usd": interaction_overstatement_usd,
        "fixed_charge_release_usd": fixed_charge_release_usd,
        "by_order": {f"{a}_then_{b}": one_order(a, b), f"{b}_then_{a}": one_order(b, a)},
        "same_joint_saving_and_combined_install_in_both_sequences": True,
        "annual_comparison": {
            "steps": {name: {"install_usd": steps[name]["install_usd"],
                             "standalone_annual_net_savings_usd": round(
                                 steps[name]["annual_net_savings_usd"], 2),
                             "standalone_payback_years": _sequenced_step(
                                 round(steps[name]["annual_net_savings_usd"], 2),
                                 steps[name]["install_usd"])["payback_years"]}
                      for name in names},
            **annual_comparison(steps),
        },
    }


def sequencing_and_paybacks(fixed_charge_verdict_is_zero, wh_install_usd,
                            wh_annual_net_savings_usd, wh_payback_years,
                            furnace_install_usd, furnace_annual_net_savings_usd,
                            furnace_payback_years, tier_interaction,
                            electric_interaction, joint_annual_net_savings_usd=None):
    """The combined-transition payback and each step's payback as the final
    step, reusing heat_pump_conversion.payback_and_npv() for every figure.

    `tier_interaction` (tier_interaction_overstatement()'s own return
    value) corrects `complete_transition_payback`'s own combined savings
    for the tier-ladder interaction CLAUDE.md section 9 warns composite
    figures must not carry silently: summing the water heater's and the
    furnace's own INDEPENDENTLY-computed marginal GAS savings (each
    correct on its own for "this step alone") overstates the TRUE savings
    from doing both, since both reach into the same periods' nonbaseline
    tier.

    `electric_interaction` (electric_interaction_overstatement()'s own
    return value) corrects the SAME combined savings for the mirror-image
    problem on the ELECTRIC side: summing the water heater's and the
    furnace's own INDEPENDENTLY-rebilled electric-cost increases can
    UNDERSTATE the true combined electric cost when the added loads cross a
    monthly-energy or physical interval NBC zero boundary. Physical overlap
    alone is insufficient. Both corrections are applied here, never left as a
    footnote next to an uncorrected headline number.

    `joint_annual_net_savings_usd` is the DIRECTLY priced joint result: the
    both-removed gas state's saving less the one joint electric rebill. When
    given it IS the combined saving, and the standalone sum less the two
    corrections becomes the cross-check sequenced_step_paybacks() runs. When
    None the combined saving is that sum less the corrections.

    `standalone_payback_ranking` lists the two steps by standalone simple
    payback. It is not an installation order: `installation_order` is
    "not_determined" (ORDER_NOT_DETERMINED_NOTE), and both sequences are
    published symmetrically."""
    fixed_charge_release_usd = 0.0 if fixed_charge_verdict_is_zero else None
    if fixed_charge_release_usd is None:
        raise SystemExit(
            "all_electric_endgame.py: sequencing_and_paybacks() assumes "
            "AC1's own $0-fixed-charge finding; a nonzero finding would "
            "need this function's own credit-only-to-the-last-step logic "
            "rewritten, not silently defaulted")

    steps = [
        {"name": "water_heater", "install_usd": wh_install_usd,
         "annual_net_savings_usd": wh_annual_net_savings_usd,
         "payback_years": wh_payback_years},
        {"name": "furnace", "install_usd": furnace_install_usd,
         "annual_net_savings_usd": furnace_annual_net_savings_usd,
         "payback_years": furnace_payback_years},
    ]

    def _pb_sort_key(s):
        return (s["payback_years"] if s["payback_years"] is not None else float("inf"))

    # shorter standalone payback first; a tie keeps the water heater first
    ranking = ([s["name"] for s in sorted(steps, key=_pb_sort_key)]
               if any(s["payback_years"] is not None for s in steps)
               else CROSSOVER_NO_FINITE_PAYBACK)

    combined_install = wh_install_usd + furnace_install_usd
    naive_combined_annual_net_savings = (wh_annual_net_savings_usd
                                         + furnace_annual_net_savings_usd
                                         + fixed_charge_release_usd)
    corrected_sum = round(
        naive_combined_annual_net_savings
        - tier_interaction["overstatement_usd"]
        - electric_interaction["overstatement_usd"], 2)
    combined_annual_net_savings = (corrected_sum if joint_annual_net_savings_usd is None
                                   else round(joint_annual_net_savings_usd, 2))
    complete_transition = HPC.payback_and_npv(
        combined_annual_net_savings, combined_install, HPC.DISCOUNT_RATES,
        HPC.NPV_HORIZON_YEARS)

    # Each step as the final step at its STANDALONE saving, with and without
    # the fixed-charge release. Sequenced, a final step earns only what the
    # joint result adds to the first step; that is sequenced_step_paybacks.
    by_final_step = {}
    for s in steps:
        with_credit = HPC.payback_and_npv(
            s["annual_net_savings_usd"] + fixed_charge_release_usd,
            s["install_usd"], HPC.DISCOUNT_RATES, HPC.NPV_HORIZON_YEARS)
        without_credit = HPC.payback_and_npv(
            s["annual_net_savings_usd"],
            s["install_usd"], HPC.DISCOUNT_RATES, HPC.NPV_HORIZON_YEARS)
        by_final_step[s["name"]] = {
            "step": s["name"],
            "install_usd": s["install_usd"],
            "with_fixed_charge_credit": with_credit,
            "without_fixed_charge_credit": without_credit,
            "identical_because_credit_is_zero": bool(
                with_credit["payback_years"] == without_credit["payback_years"]),
        }

    sequenced = sequenced_step_paybacks(
        {s["name"]: {"install_usd": s["install_usd"],
                     "annual_net_savings_usd": s["annual_net_savings_usd"]} for s in steps},
        combined_annual_net_savings,
        round(tier_interaction["overstatement_usd"]
              + electric_interaction["overstatement_usd"], 2),
        fixed_charge_release_usd)

    return {
        "standalone_payback_ranking": ranking,
        "standalone_payback_ranking_basis": PAYBACK_RANKING_BASIS,
        "installation_order": ORDER_NOT_DETERMINED,
        "installation_order_missing_inputs": list(ORDER_MISSING_INPUTS),
        "installation_order_note": ORDER_NOT_DETERMINED_NOTE,
        "basis": ("`standalone_payback_ranking` lists the two steps by "
                  "standalone simple payback, shorter first; it is an annual "
                  "comparison and `installation_order` is not determined. "
                  "fixed_charge_check's "
                  "finding (a genuinely $0 fixed gas charge on this rate) makes the "
                  "rule 'credit the meter-release value only to the final step' "
                  "trivially satisfied either way -- "
                  "crediting $0 to whichever step is last changes nothing, "
                  "so there is no fixed-charge-driven reason to sequence "
                  "one way over the other, unlike a rate WITH a real "
                  "per-meter charge would produce. The ranking is derived "
                  "from the 100%-water-heater-share basis alone -- see "
                  "this section's own share_robustness for the same annual "
                  "comparison across the water-heater-share scenarios "
                  "water_heater_share_sensitivity establishes."),
        "fixed_charge_release_usd": fixed_charge_release_usd,
        "complete_transition_payback": {
            "combined_install_usd": combined_install,
            "combined_annual_net_savings_usd": combined_annual_net_savings,
            "combined_savings_basis": (
                "directly priced: the both-removed gas state's saving less one "
                "joint electric rebill" if joint_annual_net_savings_usd is not None
                else "the standalone sum less the two interaction corrections"),
            "standalone_sum_less_corrections_usd": corrected_sum,
            "naive_summed_annual_net_savings_usd": round(naive_combined_annual_net_savings, 2),
            "tier_interaction_overstatement_usd": tier_interaction["overstatement_usd"],
            "tier_interaction_note": (
                "the two standalone GAS savings summed, less the joint gas "
                "saving, each a difference between directly priced states on "
                "one segment-total series (gas_removal_states()). Every "
                "state prorates its own period read, so the gap comes from "
                "the Gas Service tier ladder alone: both standalone savings "
                "take the same nonbaseline therms off the top. "
                "combined_annual_net_savings_usd is priced directly; "
                "naive_summed_annual_net_savings_usd less this correction "
                "and electric_interaction_overstatement_usd is the "
                "cross-check, standalone_sum_less_corrections_usd (composite figures must not silently add numbers "
                "from two separate models)."),
            "electric_interaction_overstatement_usd": electric_interaction["overstatement_usd"],
            "electric_interaction_note": (
                "combined_annual_net_savings_usd also subtracts this "
                "correction -- see electric_interaction_overstatement(): "
                "summing each step's own independently-rebilled electric-"
                "cost increase can understate the joint cost across monthly-energy "
                "or physical interval NBC zero boundaries. Physical overlap "
                "alone does not imply a positive dollar interaction."),
            **complete_transition,
        },
        "final_step_alone_payback": {
            "savings_basis": "standalone",
            "savings_basis_note": (
                "each step's STANDALONE payback, as if it were the only "
                "conversion, published for both steps because neither is "
                "established as the final one. It is not the payback of a "
                "step taken after the other; that sequenced figure is "
                "sequenced_step_paybacks.by_order[...].final_step"),
            "by_final_step": by_final_step,
            "note": ("reported both ways, making the 'only the last step gets it' framing "
                     "checkable -- with fixed_charge_release_usd=0.0 "
                     "(fixed_charge_check's finding) the two are numerically "
                     "identical, which is the correct, checkable outcome "
                     "of that rule on THIS rate, not a shortcut around it"),
        },
        "sequenced_step_paybacks": sequenced,
        "third_end_use_caveat": ("neither payback above represents a "
                                 "CONFIRMED gas-meter removal: see "
                                 "third_end_use_gap -- whether a third gas "
                                 "end use (possibly cooking, possibly a "
                                 "clothes dryer) remains unconverted and "
                                 "unpriced after these two steps is not "
                                 "determined, so the meter cannot be "
                                 "confirmed removable yet even once both "
                                 "pay for themselves"),
        "not_verified_caveat": ("the water-heater half of the paybacks "
                                "above (complete_transition_payback and the "
                                "water heater's own final_step_alone_payback "
                                "entry) is built on the "
                                "PURE 100%-water-heater assumption, NOT "
                                "VERIFIED against this household's own "
                                "actual fuel mix -- see water_heater_"
                                "conversion.water_heater_share_sensitivity "
                                "for the same figures at explicit, "
                                "illustrative water-heater-share scenarios "
                                "(not a proven bound -- see that section's "
                                "own basis)"),
    }


# ---------------------------------------------------------------------------
# The same transition with BOTH fuels on one vintage.
# ---------------------------------------------------------------------------
def check_states_match_standalone_figures(states, water_heater_gas_savings_usd,
                                          furnace_gas_savings_usd, label):
    """Fail closed unless the directly priced gas states reproduce the two
    STANDALONE gas savings they sit beside, to the cent: the water heater's
    from floor_savings_by_period() and the furnace's from
    data/heat_pump_conversion.json. A difference means the three figures are
    not on one segment-total series (or the furnace artifact is stale), and a
    final step computed from them would mix bases -- the defect this check
    exists to make impossible to publish."""
    got = states["gas_savings_usd"]
    for step, state_value, standalone in (
            ("water heater", got["water_heater_alone"], water_heater_gas_savings_usd),
            ("furnace", got["furnace_alone"], furnace_gas_savings_usd)):
        if _cents(state_value) != _cents(standalone):
            raise SystemExit(
                f"all_electric_endgame.py: {label}: the {step}'s gas saving is "
                f"{state_value} as a difference between priced states but "
                f"{standalone} as published standalone -- the two are not on "
                "one segment-total series; run heat_pump_conversion.py first "
                "(issue #321)")


def _sign_change(matched_net, published_net):
    """True when a net saving is positive on one basis and not on the other."""
    return bool((matched_net > 0) != (published_net > 0))


def matched_june2026_basis(iso, hpc_data, wh_headline, furnace_install_usd,
                           electric_interaction, published_floor_therms, published_sequencing,
                           joint_electric_increase_usd=None):
    """Re-prices the gas side of BOTH steps at the one June 2026 set of gas
    rates heat_pump_conversion.matched_gas_rate_basis() reads from
    data/bill_gas_detail.csv, leaving every electric figure as published (the
    electric re-bills already use the frozen June 2026 tariff). Therms, periods
    and tier positions are the published ones; only the gas price vintage
    changes. The furnace half is cited from data/heat_pump_conversion.json's
    own payback_matched_june2026_basis, exactly as the published furnace half
    is cited from its `payback`, after checking that artifact used the same
    rates this script reads now.

    The joint result is priced directly, as on the published basis: the
    both-removed gas state at the matched rates (gas_removal_states()) less
    `joint_electric_increase_usd`, the one joint electric rebill. The
    matched block carries its OWN standalone payback ranking and both
    sequences' figures (`sequenced_step_paybacks.by_order`); nothing in it is
    taken from the published basis. Its installation order is not determined
    either.

    Returns {"price_basis": label object, "result": figures}. The published
    keys elsewhere in the artifact are not touched."""
    name = HPC.MATCHED_BASIS_NAME
    matched = HPC.matched_gas_rate_basis()
    hpc_basis = hpc_data.get("price_basis", {}).get(name)
    if not hpc_basis or hpc_basis.get("status") != matched["status"]:
        raise SystemExit(
            "all_electric_endgame.py: data/heat_pump_conversion.json's "
            f"{name} status is {(hpc_basis or {}).get('status')!r} but "
            f"bill_gas_detail.csv gives {matched['status']!r} now -- the "
            "artifact is stale; run heat_pump_conversion.py first (issue #321)")
    if matched["status"] != HPC.MATCHED_STATUS_AVAILABLE:
        # The furnace artifact carries no matched figures, so there is no
        # one-vintage joint result to build. Mirror its status and reason.
        block = HPC.matched_basis_status_block(matched["status"], matched["reason"])
        return {"price_basis": {**block,
                                "gas_statement_selection": matched["statement_selection"]},
                "result": {"status": block["status"], "reason": block["reason"]}}
    rates = matched["rates_usd_per_therm"]
    if (hpc_basis.get("gas_rates_usd_per_therm") != rates
            or hpc_basis.get("gas_statement_selection") != matched["statement_selection"]
            or f"payback_{name}" not in hpc_data):
        raise SystemExit(
            "all_electric_endgame.py: data/heat_pump_conversion.json carries no "
            f"{name} result at the gas rates bill_gas_detail.csv gives now -- "
            "the artifact is stale; run heat_pump_conversion.py first (issue #321)")
    furnace = hpc_data[f"payback_{name}"]["central_3.5"]

    _, floor_savings_matched, floor_therms_matched = floor_savings_by_period(
        iso, rate_override=rates)
    if floor_therms_matched != published_floor_therms:
        raise SystemExit(
            "all_electric_endgame.py: the matched-basis run attributed different "
            "floor therms than the published run -- a rate override must change "
            "prices only, never quantities (issue #321)")
    wh_electric = wh_headline["annual_electric_cost_increase_usd"]
    wh_net = round(floor_savings_matched - wh_electric, 2)
    wh_payback = HPC.payback_and_npv(
        wh_net, WH_INSTALL_COST_CENTRAL_USD, HPC.DISCOUNT_RATES, HPC.NPV_HORIZON_YEARS)

    tier = tier_interaction_overstatement(iso, rate_override=rates)
    states = tier["states"]
    check_states_match_standalone_figures(
        states, floor_savings_matched, furnace["annual_gas_savings_usd"],
        f"the {name} figures")
    joint_net = (None if joint_electric_increase_usd is None else round(
        states["gas_savings_usd"]["both"] - joint_electric_increase_usd, 2))
    seq = sequencing_and_paybacks(
        fixed_charge_verdict_is_zero=True,
        wh_install_usd=WH_INSTALL_COST_CENTRAL_USD,
        wh_annual_net_savings_usd=wh_net,
        wh_payback_years=wh_payback["payback_years"],
        furnace_install_usd=furnace_install_usd,
        furnace_annual_net_savings_usd=furnace["annual_net_savings_usd"],
        furnace_payback_years=furnace["standalone"]["payback_years"],
        tier_interaction=tier,
        electric_interaction=electric_interaction,
        joint_annual_net_savings_usd=joint_net)
    complete = seq["complete_transition_payback"]
    pub_complete = published_sequencing["complete_transition_payback"]
    pub_wh_net = wh_headline["annual_net_savings_usd"]

    price_basis = {
        "status": HPC.MATCHED_STATUS_AVAILABLE,
        "keys": [name],
        "electricity": HPC.ELECTRICITY_PRICE_BASIS,
        "gas": hpc_basis["gas"].replace(
            "heating therms", "water-heater floor and heating therms"),
        "quantity_basis": HPC.MATCHED_QUANTITY_BASIS,
        "gas_statement_selection": matched["statement_selection"],
        "gas_rates_usd_per_therm": rates,
        "gas_rate_source": "data/bill_gas_detail.csv",
        "gas_rate_source_rows": matched["source_rows"],
        "single_rate_vintage": True,
        "limitation": hpc_basis["limitation"],
    }
    result = {
        "status": HPC.MATCHED_STATUS_AVAILABLE,
        "scope": ("headline scenario only: water heater at the headline UEF, "
                  "central install cost and 100% water-heater share; furnace at "
                  "central COP 3.5, standalone install cost. The share "
                  "sensitivity, share robustness and reconciliation sections "
                  "are published-basis only."),
        "water_heater": {
            "annual_gas_savings_usd": floor_savings_matched,
            "annual_electric_cost_increase_usd": wh_electric,
            "annual_net_savings_usd": wh_net,
            "central_install": wh_payback,
            "published_basis_annual_net_savings_usd": pub_wh_net,
            "net_savings_change_vs_published_basis_usd": round(wh_net - pub_wh_net, 2),
            "net_savings_sign_changes_vs_published_basis": _sign_change(wh_net, pub_wh_net),
        },
        "furnace_central_cop_3_5": {
            "source": f"data/heat_pump_conversion.json payback_{name} (reused directly)",
            "savings_basis": "standalone",
            **furnace,
        },
        "sequenced_step_paybacks": seq["sequenced_step_paybacks"],
        "gas_states": states,
        "tier_interaction_overstatement_usd": tier["overstatement_usd"],
        "electric_interaction_overstatement_usd": electric_interaction["overstatement_usd"],
        "standalone_payback_ranking": seq["standalone_payback_ranking"],
        "standalone_payback_ranking_basis": seq["standalone_payback_ranking_basis"],
        "standalone_payback_ranking_changes_vs_published_basis": (
            seq["standalone_payback_ranking"]
            != published_sequencing["standalone_payback_ranking"]),
        "installation_order": seq["installation_order"],
        "installation_order_missing_inputs": seq["installation_order_missing_inputs"],
        "installation_order_note": seq["installation_order_note"],
        "final_step_alone_payback": seq["final_step_alone_payback"],
        "complete_transition_payback": {
            "combined_install_usd": complete["combined_install_usd"],
            "naive_summed_annual_net_savings_usd": complete["naive_summed_annual_net_savings_usd"],
            "combined_annual_net_savings_usd": complete["combined_annual_net_savings_usd"],
            "combined_savings_basis": complete["combined_savings_basis"],
            "standalone_sum_less_corrections_usd": complete["standalone_sum_less_corrections_usd"],
            "payback_years": complete["payback_years"],
            **({"npv": complete["npv"]} if "npv" in complete else {"note": complete["note"]}),
            "published_basis_combined_annual_net_savings_usd":
                pub_complete["combined_annual_net_savings_usd"],
            "published_basis_payback_years": pub_complete["payback_years"],
            "net_savings_change_vs_published_basis_usd": round(
                complete["combined_annual_net_savings_usd"]
                - pub_complete["combined_annual_net_savings_usd"], 2),
            "net_savings_sign_changes_vs_published_basis": _sign_change(
                complete["combined_annual_net_savings_usd"],
                pub_complete["combined_annual_net_savings_usd"]),
        },
    }
    return {"price_basis": price_basis, "result": result}


# ---------------------------------------------------------------------------
# build() / main()
# ---------------------------------------------------------------------------
RESIDUAL_LABEL = (
    "residual between the statements' printed charges and the modeled joint "
    "gas saving")
RESIDUAL_NOT_VALUE_NOTE = (
    "this residual is what the statements charged less what the model removes "
    "when both appliances convert. It is the gas the both-removed state still "
    "bills (the floor's other uses and the therms the allocation places with "
    "neither appliance) plus the difference between the printed charges and "
    "the modeled as-billed state. It is not the value of the regression's "
    "heating therms that the allocation does not place; no dollar value is "
    "determined for those therms "
    "(reconciliation.regression_heating_therms_not_allocated)")

# The two artifacts round the same allocation at different points. Documents
# quote the heat_pump_conversion.json basis, which the furnace's replacement
# electricity is also built from.
HEATING_THERMS_ROUNDING_NOTE = (
    "allocated and clipped heating therms are quoted from "
    "data/heat_pump_conversion.json (reconciled_heating_therms_yr and "
    "therm_allocation.heating_therms_clipped_to_billed_yr), which sums its "
    "statement rows after rounding each to a hundredth of a therm. "
    "sequencing_and_paybacks.gas_states.appliance_therms rounds the unrounded "
    "annual sums instead. Row rounding accumulates, so the two differ by "
    "sequencing_and_paybacks.gas_states.by_statement_sum_less_annual_therms")
APPLIANCE_THERMS_ROW_COLUMNS = {
    "billed": "billed_therms",
    "water_heater": "water_heater_therms",
    "other_floor_uses": "other_floor_uses_therms",
    "furnace": "furnace_therms",
    "rest": "rest_therms",
    "furnace_clipped_to_billed": "furnace_therms_clipped_to_billed",
}
APPLIANCE_THERMS_ROUNDING_NOTE = (
    "each annual figure is the unrounded statement quantities summed, then "
    "rounded to a hundredth of a therm. by_statement rounds each statement "
    "first and the row rounding accumulates, so a column of rounded rows can "
    "differ from its annual figure by more than a hundredth. "
    "gas_states.by_statement_sum_less_annual_therms holds, per column, the sum of the "
    "rounded rows less the annual figure. "
    "data/heat_pump_conversion.json sums rounded statement rows "
    "(reconciled_heating_therms_yr, "
    "therm_allocation.heating_therms_clipped_to_billed_yr); quote heating "
    "therms from that artifact")

# What extended_findings.py's flat water-heater estimate assumes
# (gas_decomposition.hpwh_kwh = floor x share x 29.3 / COP, with no gas
# efficiency factor). check_flat_estimate_assumptions() stops the build when
# data/extended_results.json no longer agrees with these.
FLAT_ESTIMATE_FLOOR_SHARE = 0.8
FLAT_ESTIMATE_GAS_EFFICIENCY = 1.0
FLAT_ESTIMATE_HPWH_COP = 3.5
FLAT_ESTIMATE_KWH_TOLERANCE = 2.0


def check_flat_estimate_assumptions(gas_decomposition):
    """Stops the build unless the flat estimate's published kWh
    (gas_decomposition.hpwh_kwh) is what FLAT_ESTIMATE_* describe: the
    regression floor (floor_therms_day x 365) times the floor share, times
    29.3 kWh/therm and the gas efficiency, over the COP. The description in
    the reconciliation is published only for an estimate it fits."""
    try:
        floor_therms = float(gas_decomposition["floor_therms_day"]) * 365
        published_kwh = float(gas_decomposition["hpwh_kwh"])
    except (KeyError, TypeError, ValueError):
        raise SystemExit(
            "all_electric_endgame.py: data/extended_results.json gas_decomposition "
            "publishes hpwh_saving_yr without floor_therms_day and hpwh_kwh, so the "
            "flat estimate's assumptions cannot be checked before describing them")
    expected_kwh = (floor_therms * FLAT_ESTIMATE_FLOOR_SHARE * HPC.KWH_PER_THERM
                    * FLAT_ESTIMATE_GAS_EFFICIENCY / FLAT_ESTIMATE_HPWH_COP)
    # floor_therms_day is published to three decimals: half a unit of the last
    # place over a year, converted, is under one kWh; hpwh_kwh is a whole kWh.
    if abs(expected_kwh - published_kwh) > FLAT_ESTIMATE_KWH_TOLERANCE:
        raise SystemExit(
            "all_electric_endgame.py: data/extended_results.json gas_decomposition."
            f"hpwh_kwh is {published_kwh:g}, not the {expected_kwh:.0f} kWh a "
            f"{FLAT_ESTIMATE_FLOOR_SHARE:g} floor share at gas efficiency "
            f"{FLAT_ESTIMATE_GAS_EFFICIENCY:g} and COP {FLAT_ESTIMATE_HPWH_COP:g} "
            "gives -- the flat estimate's assumptions changed; update "
            "FLAT_ESTIMATE_* to describe it")


def flat_vs_interval_gap_note(allocated_floor_therms_yr, headline_uef, gap_usd):
    """What each of the two water-heater estimates converts and at what
    efficiency, and that nothing decomposes the difference between them."""
    gap = ("the difference" if gap_usd is None
           else f"the ${abs(gap_usd):.2f} difference")
    return (
        "the two estimates price different conversions. The flat estimate "
        "(data/extended_results.json gas_decomposition.hpwh_saving_yr) converts "
        f"{FLAT_ESTIMATE_FLOOR_SHARE:.0%} of the regression's non-heating floor, "
        "treats every therm of gas input as delivered heat (gas water-heater "
        f"efficiency {FLAT_ESTIMATE_GAS_EFFICIENCY:g}), and prices gas at one "
        "flat rate per therm and the replacement electricity at one flat midday "
        f"value per kWh, at a heat-pump COP of {FLAT_ESTIMATE_HPWH_COP:g}. The "
        "interval estimate converts the whole floor the statements hold "
        f"({allocated_floor_therms_yr:.2f} therms) at a gas water-heater "
        f"efficiency of {GAS_WH_UEF:g} and a heat-pump UEF of "
        f"{HPWH_UEF_SCENARIOS[headline_uef]:g}, prices gas at each statement's "
        "printed tiered rates, and re-bills the added load on 15-minute "
        "intervals under a uniform schedule. No matched calculation moves "
        f"from one estimate to the other one input at a time, so {gap} is not "
        "decomposed into floor share, efficiency, schedule and price. Within "
        "the interval estimate alone, "
        f"water_heater_conversion.electric_cost_by_scenario.{headline_uef} is the "
        "schedule-only comparison: its uniform, super_off_peak and on_peak cases "
        f"share one UEF ({HPWH_UEF_SCENARIOS[headline_uef]:g}). The table's other "
        "UEF keys change the efficiency as well")


STATEMENT_THERMS_CHECK_BASIS = (
    "per statement, the therms the appliance's gas state removes against the "
    "therms its replacement electric load converts. The electric therms are "
    "read back from the added-load series that is re-billed: the kWh it holds "
    "on the days the statement's therms were placed on, divided by "
    "kwh_per_therm. The generator stops if a statement's two figures differ "
    "by more than the rounding of the annual total they are scaled from. The "
    "series read back are the ones the billing calls priced: for the water "
    "heater, every UEF and schedule case of the standalone re-bill and the "
    "joint re-bill's series; for the furnace, the joint re-bill's series. "
    "The share scenarios and the payback crossover scale a series built from "
    "the same schedule; those series are not read back")


def statement_therms_comparison(step, gas_statement_therms, electric_statements,
                                annual_therms_unrounded, annual_therms_published,
                                gas_state_rows, gas_row_key):
    """[{statement_date, gas_state_therms_removed, electric_load_therms,
    electric_load_kwh, difference_therms}] for one appliance, failing closed
    when a statement's replacement electricity is not built from the therms
    its gas state removes.

    `gas_statement_therms` is [(statement_date, unrounded therms)] from the
    allocation; `electric_statements` is statement_electric_therms()'s
    reading of the re-billed series. The electric load is scaled from the
    published (hundredth-of-a-therm) annual total, so a statement may differ
    from the unrounded allocation by its share of that rounding and no more.
    The rounded gas figure must equal the gas state's own published row."""
    if [s for s, _ in gas_statement_therms] != [e["statement_date"] for e in electric_statements] \
            or [s for s, _ in gas_statement_therms] != [r["statement_date"] for r in gas_state_rows]:
        raise SystemExit(
            f"all_electric_endgame.py: the {step}'s gas states and replacement "
            "electricity do not cover the same statements")
    rows = []
    for (statement_date, gas_therms), electric, state_row in zip(
            gas_statement_therms, electric_statements, gas_state_rows):
        share = gas_therms / annual_therms_unrounded if annual_therms_unrounded > 0 else 0.0
        allowed = abs(annual_therms_published - annual_therms_unrounded) * share + 1e-6
        difference = electric["electric_load_therms"] - gas_therms
        if abs(difference) > allowed or round(gas_therms, 2) != state_row[gas_row_key]:
            raise SystemExit(
                f"all_electric_endgame.py: on the {statement_date} statement the {step}'s "
                f"gas state removes {state_row[gas_row_key]} therms "
                f"({gas_therms:.4f} allocated) but its replacement electric load "
                f"converts {electric['electric_load_therms']:.4f} -- the two fuels "
                "are not on one statement allocation")
        rows.append({
            "statement_date": statement_date,
            "gas_state_therms_removed": round(gas_therms, 2),
            "electric_load_therms": round(electric["electric_load_therms"], 2),
            "electric_load_kwh": round(electric["electric_load_kwh"], 1),
            "difference_therms": round(difference, 4) + 0.0,
        })
    return rows


def printed_less_modeled_residual(printed_charges_usd, joint_gas_saving_usd,
                                  as_billed_state_usd, both_removed_state_usd):
    """The residual between the fixed annual window's PRINTED gas charges and
    the modeled JOINT gas saving (as-billed state less both-removed state),
    with its two components:

        printed - joint saving
            = both-removed state charges              (gas still billed)
            + (printed - modeled as-billed state)     (printed vs modeled)

    The identity is checked to a cent and fails closed. Inputs are dollars
    rounded to cents; comparisons are in whole cents."""
    residual_c = _cents(printed_charges_usd) - _cents(joint_gas_saving_usd)
    still_billed_c = _cents(both_removed_state_usd)
    printed_vs_modeled_c = _cents(printed_charges_usd) - _cents(as_billed_state_usd)
    if abs(residual_c - still_billed_c - printed_vs_modeled_c) > 1:
        raise SystemExit(
            "all_electric_endgame.py: printed charges less the joint gas saving is "
            f"{residual_c / 100:.2f} but its components sum to "
            f"{(still_billed_c + printed_vs_modeled_c) / 100:.2f} -- the joint "
            "saving is not the difference between the as-billed and both-removed "
            "states")
    return {
        "label": RESIDUAL_LABEL,
        "printed_charges_usd": round(printed_charges_usd, 2),
        "modeled_joint_gas_saving_usd": round(joint_gas_saving_usd, 2),
        "residual_usd": round(residual_c / 100, 2),
        "components_usd": {
            "gas_still_billed_in_the_both_removed_state": round(still_billed_c / 100, 2),
            "printed_charges_less_modeled_as_billed_state": round(
                printed_vs_modeled_c / 100, 2),
        },
        "note": RESIDUAL_NOT_VALUE_NOTE,
    }


def gas_usage_by_period_kind(gas_daily):
    """Gas use under two separately labeled period kinds, because they are
    different quantities and a sentence must not mix them:

      statement_period_therms    -- what each of the fixed annual window's
                                    statements billed (data/bill_periods_gas.csv;
                                    cross-checked against
                                    data/gas_bill_summary.csv), per printed
                                    service period
      calendar_month_meter_therms -- the daily meter readings summed by
                                    calendar month (data/gas_monthly_therms.csv,
                                    checked here against the daily readings)

    A statement period runs from late one month to late the next, so the two
    series differ month by month even where their annual totals agree."""
    periods = annual_gas_periods().sort_values("statement_date")
    statements = [{"statement_date": str(r["statement_date"]), "service_period": r["period"],
                   "therms": float(r["therms"]), "billed_usd": float(r["billed_amount"])}
                  for _, r in periods.iterrows()]
    summary_path = os.path.join(DATA, "gas_bill_summary.csv")
    summary_agrees = None
    if os.path.exists(summary_path):
        summary = pd.read_csv(summary_path)
        summary_agrees = (sorted(float(t) for t in summary["therms"])
                          == sorted(s["therms"] for s in statements))
        if not summary_agrees:
            raise SystemExit(
                "all_electric_endgame.py: data/gas_bill_summary.csv and the fixed "
                "annual statements in data/bill_periods_gas.csv list different "
                "therms -- run parse_bills.py")
    months_path = os.path.join(DATA, "gas_monthly_therms.csv")
    if not os.path.exists(months_path):
        raise SystemExit(f"all_electric_endgame.py: {months_path} not found")
    by_month = gas_daily.groupby(lambda day: f"{day.year:04d}-{day.month:02d}")
    measured, days_read = by_month.sum(), by_month.count()
    months = []
    for _, r in pd.read_csv(months_path, dtype={"month": str}).iterrows():
        month = r["month"]
        if month not in measured.index or abs(float(measured[month]) - float(r["therms"])) > 0.051:
            raise SystemExit(
                f"all_electric_endgame.py: data/gas_monthly_therms.csv lists "
                f"{r['therms']} therms for {month}; the daily readings sum to "
                f"{float(measured[month]) if month in measured.index else None}")
        year, mon = int(month[:4]), int(month[5:7])
        days_in_month = (dt.date(year + mon // 12, mon % 12 + 1, 1)
                         - dt.date(year, mon, 1)).days
        months.append({"month": month, "therms": float(r["therms"]),
                       "days_with_readings": int(days_read[month]),
                       "complete_month": bool(int(days_read[month]) == days_in_month)})
    complete = [m for m in months if m["complete_month"]]

    def extremes(rows, key):
        ordered = sorted(rows, key=lambda x: (x["therms"], x[key]))
        return {"lowest": ordered[0], "highest": ordered[-1],
                "second_highest": ordered[-2] if len(ordered) > 1 else None}

    return {
        "note": ("two different period kinds: a statement period is the printed "
                 "service period a statement billed; a calendar month is the daily "
                 "meter readings summed by month. They are not interchangeable, "
                 "and statement dollars belong with statement therms"),
        "statement_period_therms": {
            "source": "data/bill_periods_gas.csv (the fixed annual statements)",
            "agrees_with_gas_bill_summary_csv": summary_agrees,
            "statements": statements,
            "annual_therms": round(sum(s["therms"] for s in statements), 1),
            "annual_billed_usd": round(sum(s["billed_usd"] for s in statements), 2),
            **extremes(statements, "statement_date"),
        },
        "calendar_month_meter_therms": {
            "source": "data/gas_monthly_therms.csv (daily meter readings by calendar month)",
            "months": months,
            "complete_months": len(complete),
            "partial_months": [m["month"] for m in months if not m["complete_month"]],
            "total_therms": round(sum(m["therms"] for m in months), 1),
            **({f"{k}_complete_month": v for k, v in extremes(complete, "month").items()}
               if complete else {}),
        },
    }


def build():
    if not HAS_GAS:
        return {**HPC.not_applicable_artifact(),
                HPC.MATCHED_BASIS_NAME: {"status": HPC.MATCHED_STATUS_NOT_APPLICABLE,
                                         "reason": HPC.NO_GAS_REASON}}

    d = BR.load()
    iso = HPC.isolate_heating_therms()

    evidence = fixed_charge_evidence()
    fixed_charge_check = {
        "bill_evidence": evidence,
        "regression": fixed_charge_regression(),
        "verdict": "confirmed -- GR-Residential has no separate fixed/customer "
                  "gas charge; every line item on both bill PDFs read directly "
                  "is a $/therm rate or a percentage of one",
        "resolution": ("no tension between index.html's existing 'near-zero "
                       "fixed floor' regression claim and a per-meter fixed "
                       "charge -- the regression is correct because there "
                       "genuinely is no such charge on this rate, confirmed "
                       "by reading two real bill PDFs directly ("
                       + " and ".join(f"a {e['therms']:g}-therm statement"
                                      for e in evidence)
                       + ") "
                       "line by line, not merely inferred from the "
                       "regression's own intercept alone"),
    }

    enumeration = gas_end_use_enumeration(iso)

    floor_rows, floor_savings_annual, floor_therms_annual = floor_savings_by_period(iso)
    # The statement allocation the gas side removes, carried into the electric
    # window: every water-heater load below is built on this schedule.
    wh_schedule = water_heater_electric_schedule(d, water_heater_statement_days(iso))
    wh_day_therms = wh_schedule["therms_by_electric_day"]
    wh_billed = {}
    electric, base_bill = wh_electric_cost_scenarios(d, floor_therms_annual, wh_day_therms,
                                                     billed_series=wh_billed)

    wh_paybacks = {}
    for uef_key in HPWH_UEF_SCENARIOS:
        electric_increase = electric[uef_key]["uniform"]["electric_cost_increase_usd"]
        net_savings = floor_savings_annual - electric_increase
        wh_paybacks[uef_key] = {
            "annual_gas_savings_usd": floor_savings_annual,
            "annual_electric_cost_increase_usd": electric_increase,
            "annual_net_savings_usd": round(net_savings, 2),
            "low_install": HPC.payback_and_npv(
                net_savings, WH_INSTALL_COST_LOW_USD, HPC.DISCOUNT_RATES, HPC.NPV_HORIZON_YEARS),
            "central_install": HPC.payback_and_npv(
                net_savings, WH_INSTALL_COST_CENTRAL_USD, HPC.DISCOUNT_RATES, HPC.NPV_HORIZON_YEARS),
            "high_install": HPC.payback_and_npv(
                net_savings, WH_INSTALL_COST_HIGH_USD, HPC.DISCOUNT_RATES, HPC.NPV_HORIZON_YEARS),
        }

    headline_uef = "central_3.88"
    wh_headline = wh_paybacks[headline_uef]

    third_gap = enumeration["third_end_use_gap"]
    share_sensitivity = water_heater_share_sensitivity(
        iso, d, third_gap["possible_dryer_rough_magnitude_therms_yr"],
        third_gap["possible_cooking_rough_magnitude_therms_yr"],
        headline_uef, enumeration["non_heating_floor_therms_yr"], wh_day_therms)

    hpc_path = os.path.join(DATA, "heat_pump_conversion.json")
    if not os.path.exists(hpc_path):
        raise SystemExit(f"all_electric_endgame.py: {hpc_path} not found -- "
                         "run heat_pump_conversion.py first (issue #1/#109)")
    hpc_data = json.load(open(hpc_path))
    furnace_headline = hpc_data["payback"]["central_3.5"]
    furnace_install_usd = hpc_data["install_cost"]["standalone_usd"]
    furnace_payback_years = furnace_headline["standalone"]["payback_years"]
    # The furnace's OWN marginal-over-AC-replacement payback (a homeowner
    # already due for an AC replacement pays only the marginal cost of
    # upgrading it to a heat pump) -- used ONLY for sequencing_share_
    # robustness()'s own second, marginal-basis check below, never for
    # combined_install itself,
    # which stays on the standalone basis throughout (CLAUDE.md section 2).
    furnace_payback_years_marginal = furnace_headline["marginal_over_ac_replacement"]["payback_years"]

    interaction = tier_interaction_overstatement(iso)
    gas_states = interaction["states"]
    check_states_match_standalone_figures(
        gas_states, floor_savings_annual, hpc_data["gas_savings_annual_usd"],
        "the published figures")

    # Issue #20: the electric
    # side is non-additive too, exactly mirroring the gas side above. Build
    # the SAME furnace added-load basis heat_pump_conversion.json's own
    # central_3.5 headline used (its own reconciled_heating_therms_yr, not
    # recomputed here) and the SAME water-heater added-load basis this
    # script's own headline UEF used, sum them, and rebill ONCE.
    #
    # Issue #127: furnace_iso must ALSO carry the SAME capacity-capped daily
    # heating shape heat_pump_conversion.json's own payback/electric_cost_
    # by_scenario figures were built from (issue #119) -- otherwise
    # joint_electric_cost_scenario()'s own furnace-added-load series places
    # the SAME physical furnace load on the older, uncapped day_hdd/total_hdd
    # shape while furnace_headline (below) reports the capped-shape figure,
    # mixing two bases for one quantity inside a single joint rebill.
    # Recompute the shape via the SAME HPC.gas_savings_by_period(iso) call
    # heat_pump_conversion.py's own build() makes (not reimplemented, reused
    # directly like every other HPC.* helper this file already calls), using
    # the SAME `iso` already loaded above. Both calls are deterministic
    # functions of the same real gas/weather data, computing the IDENTICAL
    # expression (round(sum(r["heating_therms_attributed"] for r in rows), 2))
    # over what should be the same rows -- unlike issue #119's own analogous
    # check (which compares two DIFFERENTLY-rounded aggregations of the same
    # values and genuinely needs rounding-order slack), there is no
    # legitimate source of disagreement here on matching data, so this
    # compares for exact agreement rather than borrowing that tolerance
    # (issue #127: the borrowed 0.005-per-period
    # tolerance lets a real 0.11-therm injected drift pass silently). Fails
    # closed (matching the missing-artifact check three lines above, not a
    # bare assert an optimized interpreter run could strip) if a private-
    # data refresh regenerates one artifact but not the other.
    day_gas_rows, _, _, day_heat_therms = HPC.gas_savings_by_period(iso)
    day_reconciled_check = round(
        sum(r["heating_therms_attributed"] for r in day_gas_rows), 2)
    if abs(day_reconciled_check - hpc_data["reconciled_heating_therms_yr"]) > 1e-9:
        raise SystemExit(
            "all_electric_endgame.py: recomputed reconciled heating "
            f"({day_reconciled_check} therms) disagrees with heat_pump_"
            f"conversion.json's own committed reconciled_heating_therms_yr "
            f"({hpc_data['reconciled_heating_therms_yr']}) -- the artifact "
            "is stale (regenerated from different private data than this "
            "script's own iso); run heat_pump_conversion.py to regenerate "
            "it from the same private data before this script")
    furnace_iso = {**iso, "annual_heating_therms": day_reconciled_check,
                   "capped_heat_by_day": day_heat_therms}
    furnace_cop = HPC.COP_SCENARIOS["central_3.5"]
    # Issue #127: the therms-total check above
    # cannot prove the artifact's own DAY-BY-DAY shape still matches -- a
    # stale heat_pump_conversion.json regenerated from OLDER private data
    # could coincidentally reconcile to the same annual total while
    # redistributing heat across different days, silently reintroducing the
    # exact basis mismatch this fix closes, just one level deeper. Directly
    # recompute the SAME dollar figure furnace_headline is about to be
    # combined with (heat_pump_conversion.electric_cost_scenarios()'s own
    # central-COP/uniform electric_cost_increase_usd, not reimplemented)
    # against this script's OWN freshly-loaded `iso` -- if the artifact is
    # stale, a different real day-by-day placement produces a materially
    # different TOU-priced bill, not merely a different-but-coincidentally-
    # equal number.
    verify_electric, _ = HPC.electric_cost_scenarios(d, furnace_iso)
    verify_furnace_electric = verify_electric["central_3.5"]["uniform"]["electric_cost_increase_usd"]
    # Both sides are already round(..., 2) dollar figures (heat_pump_
    # conversion.electric_cost_scenarios()'s own convention), so compare the
    # rounded CENTS directly rather than a float-subtraction threshold --
    # the exact float-precision trap issue #119 hit and fixed on a similar
    # comparison (a one-cent gap can evaluate to 0.009999999999990905,
    # slipping a real one-cent drift PAST a naive "< 0.01" bound, the
    # opposite failure direction from a threshold too tight -- issue #127,
    # confirmed by injecting a one-cent-stale value).
    if round(verify_furnace_electric, 2) != round(furnace_headline["annual_electric_cost_increase_usd"], 2):
        raise SystemExit(
            "all_electric_endgame.py: recomputed furnace electric cost increase "
            f"({verify_furnace_electric}) disagrees with heat_pump_conversion.json's "
            f"own committed figure ({furnace_headline['annual_electric_cost_increase_usd']}) -- "
            "the artifact is stale (regenerated from different private data "
            "than this script's own iso, even though the annual therms total "
            "happens to reconcile); run heat_pump_conversion.py to regenerate "
            "it from the same private data before this script")
    ann_wh_kwh_headline = (floor_therms_annual * HPC.KWH_PER_THERM * GAS_WH_UEF
                           / HPWH_UEF_SCENARIOS[headline_uef])
    joint_billed = {}
    joint_electric = joint_electric_cost_scenario(d, furnace_iso, furnace_cop, ann_wh_kwh_headline,
                                                  wh_day_therms, billed_series=joint_billed)
    electric_interaction = electric_interaction_overstatement(
        wh_electric_increase_usd=wh_headline["annual_electric_cost_increase_usd"],
        furnace_electric_increase_usd=furnace_headline["annual_electric_cost_increase_usd"],
        joint_electric_increase_usd=joint_electric["electric_cost_increase_usd"])
    # The joint result, priced directly: one both-removed gas state and one
    # joint electric rebill (CLAUDE.md section 9, one pipeline per package
    # figure). The final step is this less the first step.
    joint_net = round(gas_states["gas_savings_usd"]["both"]
                      - joint_electric["electric_cost_increase_usd"], 2)

    sequencing = sequencing_and_paybacks(
        fixed_charge_verdict_is_zero=True,
        wh_install_usd=WH_INSTALL_COST_CENTRAL_USD,
        wh_annual_net_savings_usd=wh_headline["annual_net_savings_usd"],
        wh_payback_years=wh_headline["central_install"]["payback_years"],
        furnace_install_usd=furnace_install_usd,
        furnace_annual_net_savings_usd=furnace_headline["annual_net_savings_usd"],
        furnace_payback_years=furnace_payback_years,
        tier_interaction=interaction,
        electric_interaction=electric_interaction,
        joint_annual_net_savings_usd=joint_net,
    )
    sequencing["gas_states"] = gas_states

    # The annual comparison above is made at the 100%-water-heater-share basis
    # alone: repeat it at the SAME share scenarios water_heater_share_
    # sensitivity() reports, and state how the two standalone paybacks compare
    # across shares.
    share_scenario_shares = {
        k: v["water_heater_share"] for k, v in water_heater_share_scenarios(
            iso, third_gap["possible_dryer_rough_magnitude_therms_yr"]).items()}
    if list(share_scenario_shares) != list(share_sensitivity["scenarios"]):
        raise SystemExit("all_electric_endgame.py: the share robustness and the share "
                         "sensitivity do not cover the same scenarios")
    sequencing["share_robustness"] = sequencing_share_robustness(
        iso, d, headline_uef, share_scenario_shares,
        furnace_install_usd=furnace_install_usd,
        furnace_annual_net_savings_usd=furnace_headline["annual_net_savings_usd"],
        furnace_payback_years=furnace_payback_years,
        furnace_payback_years_marginal=furnace_payback_years_marginal,
        furnace_install_usd_marginal=hpc_data["install_cost"]["marginal_over_ac_replacement_usd"],
        wh_day_therms=wh_day_therms,
    )

    headroom = service_headroom_check()

    ext_path = os.path.join(DATA, "extended_results.json")
    ext_data = json.load(open(ext_path)) if os.path.exists(ext_path) else {}
    flat_decomposition = ext_data.get("gas_decomposition", {})
    old_hpwh_saving = flat_decomposition.get("hpwh_saving_yr")
    if old_hpwh_saving is not None:
        check_flat_estimate_assumptions(flat_decomposition)

    reconciled_heating_therms = hpc_data["reconciled_heating_therms_yr"]
    raw_heating_therms = iso["hdd_regression"]["heating_therms_yr"]
    not_allocated_therms = round(raw_heating_therms - reconciled_heating_therms, 2)
    trailing12_billed_total = round(
        annual_gas_periods()["billed_amount"].sum(), 2)
    residual = printed_less_modeled_residual(
        trailing12_billed_total, gas_states["gas_savings_usd"]["both"],
        gas_states["gas_charges_usd"]["as_billed"],
        gas_states["gas_charges_usd"]["both_removed"])

    # ONE allocation for both fuels: the therms each gas state removes must be
    # the therms the replacement electric loads were built from.
    appliance_therms = gas_states["appliance_therms"]
    wh_kwh_per_therm = HPC.KWH_PER_THERM * GAS_WH_UEF / HPWH_UEF_SCENARIOS[headline_uef]
    furnace_kwh_per_therm = HPC.KWH_PER_THERM * HPC.FURNACE_AFUE / furnace_cop
    same_therms = {
        "water_heater": {
            "gas_state_therms_removed": appliance_therms["water_heater"],
            "electric_load_therms": floor_therms_annual,
            "kwh_per_therm": round(wh_kwh_per_therm, 4),
            "electric_load_kwh": joint_electric["water_heater_added_kwh"],
        },
        "furnace": {
            "gas_state_therms_removed": appliance_therms["furnace"],
            "electric_load_therms": day_reconciled_check,
            "kwh_per_therm": round(furnace_kwh_per_therm, 4),
            "electric_load_kwh": joint_electric["furnace_added_kwh"],
        },
    }
    for step, rec in same_therms.items():
        if (abs(rec["gas_state_therms_removed"] - rec["electric_load_therms"]) > 0.011
                or abs(rec["electric_load_therms"] * rec["kwh_per_therm"]
                       - rec["electric_load_kwh"]) > 0.6):
            raise SystemExit(
                f"all_electric_endgame.py: the {step.replace('_', ' ')}'s gas states "
                f"remove {rec['gas_state_therms_removed']} therms but its replacement "
                f"electric load is built from {rec['electric_load_therms']} therms "
                f"({rec['electric_load_kwh']} kWh) -- the two fuels are not on one "
                "allocation")
    # The same equality statement by statement, read back from the series the
    # electric side re-bills.
    # Every series read back here is the object a re-bill priced, handed over
    # by the billing call itself; none is built again for the check.
    def wh_statement_check(series, kwh_per_therm):
        return statement_therms_comparison(
            "water heater",
            [(st["statement_date"], st["therms"]) for st in wh_schedule["by_statement"]],
            statement_electric_therms(d, series, wh_schedule, kwh_per_therm),
            allocated_floor_therms(iso), floor_therms_annual,
            gas_states["by_statement"], "water_heater_therms")

    wh_by_statement = wh_statement_check(wh_billed[(headline_uef, "uniform")], wh_kwh_per_therm)
    for (uef_key, _dist_key), series in wh_billed.items():
        wh_statement_check(series, HPC.KWH_PER_THERM * GAS_WH_UEF / HPWH_UEF_SCENARIOS[uef_key])
    if wh_statement_check(joint_billed["water_heater"], wh_kwh_per_therm) != wh_by_statement:
        raise SystemExit(
            "all_electric_endgame.py: the joint re-bill's water-heater series does not "
            "convert the statement therms the standalone re-bill's series converts")
    for row, st in zip(wh_by_statement, wh_schedule["by_statement"]):
        row["statement_days"] = st["statement_days"]
        row["days_on_the_same_date"] = st["days_on_the_same_date"]
        row["days_on_the_same_calendar_date_of_the_electric_window"] = st[
            "days_on_the_same_calendar_date_of_the_electric_window"]
    furnace_schedule = furnace_statement_schedule(iso)
    furnace_series = joint_billed["furnace"]
    furnace_annual = sum(st["therms"] for st in furnace_schedule["by_statement"])
    furnace_by_statement = statement_therms_comparison(
        "furnace",
        [(st["statement_date"], st["therms"]) for st in furnace_schedule["by_statement"]],
        statement_electric_therms(d, furnace_series, furnace_schedule, furnace_kwh_per_therm),
        furnace_annual, furnace_annual,
        gas_states["by_statement"], "furnace_therms")
    same_therms["water_heater"]["by_statement"] = wh_by_statement
    same_therms["furnace"]["by_statement"] = furnace_by_statement
    for rec in same_therms.values():
        rec["largest_statement_difference_therms"] = max(
            abs(r["difference_therms"]) for r in rec["by_statement"])
    electric_days = sorted(wh_day_therms)
    wh_moved = [pair for st in wh_schedule["by_statement"] for pair in st["moved"]]
    therm_allocation = {
        "rule": HPC.ALLOCATION_RULE,
        "appliance_therms_yr": appliance_therms,
        "appliance_therms_rounding": APPLIANCE_THERMS_ROUNDING_NOTE,
        "gas_and_electricity_use_the_same_therms": True,
        "gas_and_electricity_use_the_same_therms_on_every_statement": True,
        "by_appliance": same_therms,
        "basis": ("for each appliance, the therms its gas state removes and the "
                  "therms its replacement electric load is built from, in the "
                  "single-appliance and joint states alike, for the year and "
                  "for each statement; the generator stops if they differ by "
                  "more than rounding"),
        "by_statement_basis": STATEMENT_THERMS_CHECK_BASIS,
        "water_heater_electric_schedule": {
            "rule": ELECTRIC_SCHEDULE_RULE,
            "electric_window": [str(electric_days[0]), str(electric_days[-1])],
            "statement_days": sum(r["statement_days"] for r in wh_by_statement),
            "days_on_the_same_date": sum(r["days_on_the_same_date"] for r in wh_by_statement),
            "days_on_the_same_calendar_date_of_the_electric_window": sum(
                r["days_on_the_same_calendar_date_of_the_electric_window"]
                for r in wh_by_statement),
            "therms_on_the_same_date": round(sum(
                st["therms_on_the_same_date"] for st in wh_schedule["by_statement"]), 5),
            "therms_on_the_same_calendar_date_of_the_electric_window": round(sum(
                st["therms_on_the_same_calendar_date_of_the_electric_window"]
                for st in wh_schedule["by_statement"]), 5),
            "statement_days_outside_the_electric_window": (
                [str(min(wh_moved)[0]), str(max(wh_moved)[0])] if wh_moved else []),
            "placed_on_electric_days": (
                [str(min(t for _, t in wh_moved)), str(max(t for _, t in wh_moved))]
                if wh_moved else []),
            "placement_is_modeled": True,
            "electric_days_with_no_water_heater_load": sum(
                1 for v in wh_day_therms.values() if v == 0),
            "applies_to": ("every water-heater electric figure: each UEF and "
                           "schedule case, every share scenario, the standalone "
                           "payback crossover and the joint re-bill"),
        },
        "by_statement_source": "sequencing_and_paybacks.gas_states.by_statement",
    }

    reconciliation = {
        "furnace_vs_heat_pump_conversion_json": {
            "source": "data/heat_pump_conversion.json (cited directly, not "
                      "recomputed)",
            "gas_savings_annual_usd": hpc_data["gas_savings_annual_usd"],
            "agreement": "exact by construction",
        },
        "water_heater_vs_extended_results_gas_decomposition": {
            "old_estimate_net_usd_yr": old_hpwh_saving,
            "old_method": "flat 'midday solar timer' rate estimate "
                          "(extended_findings.py's gas_decomposition), not "
                          "real-interval billed",
            "new_estimate_net_usd_yr": wh_headline["annual_net_savings_usd"],
            "new_method": "real 15-minute intervals, solar absorbed first, "
                          "whole year re-billed with rates.bill_nem() "
                          "(this script)",
            "gap_usd": (round(wh_headline["annual_net_savings_usd"] - old_hpwh_saving, 2)
                       if old_hpwh_saving is not None else None),
            "gap_note": flat_vs_interval_gap_note(
                round(allocated_floor_therms(iso), 2), headline_uef,
                (round(wh_headline["annual_net_savings_usd"] - old_hpwh_saving, 2)
                 if old_hpwh_saving is not None else None)),
            "difference_decomposed": False,
            "old_estimate_assumptions": {
                "floor": "the HDD regression's annual non-heating floor",
                "floor_share_converted": FLAT_ESTIMATE_FLOOR_SHARE,
                "gas_water_heater_efficiency": FLAT_ESTIMATE_GAS_EFFICIENCY,
                "heat_pump_water_heater_cop": FLAT_ESTIMATE_HPWH_COP,
                "gas_price": "one flat rate per therm",
                "electricity_price": "one flat midday value per kWh",
            },
            "new_estimate_assumptions": {
                "floor": ("the floor therms the statements hold "
                          "(water_heater_conversion.floor_therms_annual)"),
                "floor_share_converted": 1.0,
                "gas_water_heater_efficiency": GAS_WH_UEF,
                "heat_pump_water_heater_uef": HPWH_UEF_SCENARIOS[headline_uef],
                "gas_price": "each statement's printed tiered rates",
                "electricity_price": ("the year re-billed on 15-minute intervals, "
                                      "uniform schedule"),
            },
        },
        "printed_charges_less_modeled_joint_saving": residual,
        "regression_heating_therms_not_allocated": {
            "regression_heating_therms_yr": raw_heating_therms,
            "allocated_heating_therms_yr": reconciled_heating_therms,
            "not_allocated_therms_yr": not_allocated_therms,
            "of_which_clipped_to_billed_therms_yr": hpc_data["therm_allocation"][
                "heating_therms_clipped_to_billed_yr"],
            "rounding": HEATING_THERMS_ROUNDING_NOTE,
            "usd": ORDER_NOT_DETERMINED,
            "of_which_placed_on_no_statement_therms_yr": round(
                not_allocated_therms - hpc_data["therm_allocation"][
                    "heating_therms_clipped_to_billed_yr"], 2),
            "clipped_statements": [
                r["statement_date"] for r in hpc_data["therm_allocation"][
                    "statements_with_clipped_heating"]],
            "clipped_statements_source": (
                "data/heat_pump_conversion.json "
                "therm_allocation.statements_with_clipped_heating"),
            "note": ("the HDD regression's annual heating estimate less the "
                     "heating therms the allocation places on statements. It "
                     "has two parts. of_which_placed_on_no_statement_therms_yr "
                     "is the regression's estimate less the day-level "
                     "capacity-capped heating: the cap holds each day's "
                     "heating to that day's metered therms less the daily "
                     "floor, and what it rejects reaches no statement. "
                     "of_which_clipped_to_billed_therms_yr is capped heating "
                     "that exceeds the billed therms its statement has left "
                     "after the floor: it is clipped on the dated statements "
                     "in clipped_statements, whose billed therms are all "
                     "allocated already, so this allocation establishes no "
                     "further avoided charge for it. Neither part is credited "
                     "to a conversion step and no dollar value is determined "
                     "for either; printed_charges_less_modeled_joint_saving is "
                     "a different quantity"),
        },
    }

    matched_basis = matched_june2026_basis(
        iso, hpc_data, wh_headline, furnace_install_usd, electric_interaction,
        floor_therms_annual, sequencing,
        joint_electric_increase_usd=joint_electric["electric_cost_increase_usd"])

    out = {
        "applicable": True,
        "price_basis": {
            "published_result": {
                "keys": ["water_heater_conversion", "furnace_conversion",
                         "sequencing_and_paybacks", "reconciliation",
                         "therm_allocation"],
                "electricity": HPC.ELECTRICITY_PRICE_BASIS,
                "gas": ("each historical gas statement's own printed rates, "
                        "segment by segment (data/bill_gas_detail.csv): the "
                        "water heater over the 12 statements in "
                        "water_heater_conversion.floor_savings_by_period, the "
                        "furnace as stated in data/heat_pump_conversion.json "
                        "price_basis.published_result"),
                "single_rate_vintage": False,
                "note": ("the two fuels are priced at different vintages, so "
                         "these net savings and paybacks are not a one-vintage "
                         "projection"),
            },
            HPC.MATCHED_BASIS_NAME: matched_basis["price_basis"],
        },
        HPC.MATCHED_BASIS_NAME: matched_basis["result"],
        "basis": ("furnace figures cited directly from heat_pump_conversion.json, "
                  "not recomputed; water-"
                  "heater figures built by reusing heat_pump_conversion.py's "
                  "own segment-tier gas-pricing helpers for the non-heating "
                  "floor and its own real-interval electric-rebilling "
                  "pattern; service-headroom figures reused from "
                  "service_headroom.json and its own "
                  "physical_fit() function"),
        "fixed_charge_check": fixed_charge_check,
        "gas_end_use_enumeration": enumeration,
        "gas_usage_by_period_kind": gas_usage_by_period_kind(iso["gas_daily"]),
        "therm_allocation": therm_allocation,
        "water_heater_conversion": {
            "floor_savings_by_period": floor_rows,
            "floor_savings_annual_usd": floor_savings_annual,
            "floor_therms_annual": floor_therms_annual,
            "upper_bound_caveat": (
                "floor_savings_annual_usd prices the WHOLE non-heating "
                "floor, which may include other gas end uses besides the "
                "water heater (gas_end_use_enumeration.non_heating_floor."
                "floor_composition: not determined from committed public "
                "data) -- a HPWH replaces only the water-heater share, "
                "which cannot be separated from this household's single, "
                "unsplit gas meter, so this is an UPPER BOUND on the water "
                "heater step's own true gas savings, not a precise "
                "water-heater-only figure"),
            "not_verified_caveat": (
                "payback below (and every figure derived from it, including "
                "sequencing_and_paybacks) is the PURE 100%-water-heater "
                "computation and is NOT VERIFIED against this household's "
                "own actual appliance fuel mix, which is not determined "
                "(see cooking_fuel_evidence). See water_heater_share_"
                "sensitivity for the same figures propagated across "
                "explicit, illustrative water-heater-share scenarios (NOT "
                "a proven bound -- the true share could be lower still) "
                "rather than asserting this one as the true answer (no false precision on an unverified "
                "input)."),
            "baseline_electric_bill_usd": base_bill,
            "electric_cost_by_scenario": electric,
            "gas_wh_uef_assumed": GAS_WH_UEF,
            "gas_wh_uef_basis": GAS_WH_UEF_NOTE,
            "hpwh_uef_scenarios": HPWH_UEF_SCENARIOS,
            "install_cost": {
                "low_usd": WH_INSTALL_COST_LOW_USD,
                "central_usd": WH_INSTALL_COST_CENTRAL_USD,
                "high_usd": WH_INSTALL_COST_HIGH_USD,
                "note": WH_INSTALL_COST_NOTE,
            },
            "incentives": {"usd": WH_INCENTIVE_USD, "note": WH_INCENTIVE_NOTE},
            "payback": wh_paybacks,
            "headline_uef": headline_uef,
            "water_heater_share_sensitivity": share_sensitivity,
        },
        "furnace_conversion": {
            "source": "data/heat_pump_conversion.json (reused directly)",
            "gas_savings_annual_usd": hpc_data["gas_savings_annual_usd"],
            "install_cost_standalone_usd": furnace_install_usd,
            "install_cost_marginal_over_ac_usd":
                hpc_data["install_cost"]["marginal_over_ac_replacement_usd"],
            "payback_central_cop_3_5": furnace_headline,
        },
        "sequencing_and_paybacks": sequencing,
        "joint_electric_cost_scenario": joint_electric,
        "service_headroom_check": headroom,
        "meter_removal_research": METER_REMOVAL_RESEARCH,
        "reconciliation": reconciliation,
    }
    return out


def main():
    out = build()
    tmp = os.path.join(DATA, "all_electric_endgame.json.tmp")
    with open(tmp, "w") as fh:
        json.dump(out, fh, indent=1, sort_keys=True)
    os.replace(tmp, os.path.join(DATA, "all_electric_endgame.json"))
    print("wrote data/all_electric_endgame.json")
    if out["applicable"]:
        wh = out["water_heater_conversion"]["payback"]["central_3.88"]
        fc = out["furnace_conversion"]["payback_central_cop_3_5"]
        print(f"water heater: net savings ${wh['annual_net_savings_usd']}/yr, "
              f"central-install payback {wh['central_install']['payback_years']} yr")
        print(f"furnace (reused from heat_pump_conversion.json): net savings "
              f"${fc['annual_net_savings_usd']}/yr, standalone payback "
              f"{fc['standalone']['payback_years']} yr")


if __name__ == "__main__":
    main()
