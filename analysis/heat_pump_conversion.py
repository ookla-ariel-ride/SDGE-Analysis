#!/usr/bin/env python3
"""Heat-pump conversion: replace the gas furnace + AC, priced per interval (issue #1).

Two things this script does NOT do, and why, stated up front so the design is
checkable against CLAUDE.md's own rules:

  - It does NOT distribute the heat pump's electric load using an INVENTED
    hourly shape. This household's gas meter reports DAILY totals only
    (`private/1-raw-data/gas.csv`, Interval UOM: Day) and there is no hourly
    outdoor-temperature series anywhere in this repo (only
    `data/weather_daily_tmean.csv`, also daily) -- so there is no measured
    basis for a specific hour-of-day heating curve. Rather than assume one
    (a "typical morning/evening heating shape" is a real HVAC convention --
    ASHRAE Handbook--Fundamentals Ch.17 documents an overnight-setback
    "pickup load" recovery peak -- but this house's own OWN diurnal shape
    was never measured), this script illustrates the sensitivity with an
    on-peak/off-peak BRACKET (each side spreads the day's kWh evenly across
    every interval of its own TOU window -- a plausible concentrated shape,
    not a computed cost extremum; a real schedule concentrated into one
    specific interval within that window could in principle land outside
    this bracket, Codex review, issue #1, pass 3) plus a UNIFORM-within-day
    illustrative midpoint
    (each heating day's own kWh spread evenly across that day's own real
    intervals) for a single reference number to anchor the payback tables
    against. Uniform spreading is itself a real, specific operational
    assumption -- not an absence of one, and not more likely to be true
    than either bracket end (Codex adversarial review, issue #1, pass 2) --
    so it is never called a "central estimate" below, and the bracket, not
    the midpoint, is the honest disclosure of what this script actually
    knows.
  - It does NOT credit any purchase incentive. As of this run (2026-08),
    every federal/state/utility incentive that could apply to this
    conversion is confirmed closed: the federal 25C credit terminated for
    property placed in service after 2025-12-31 under the One Big Beautiful
    Bill Act (P.L. 119-21) -- irs.gov/credits-deductions/energy-efficient-
    home-improvement-credit, and its OBBB FAQ; TECH Clean California's
    single-family heat-pump-HVAC incentive reservations closed statewide
    2025-11-14 -- techcleanca.com/incentives/single-family-incentives/;
    HEEHRA (the federal IRA rebate TECH administers in CA) reports
    single-family rebates "fully reserved for projects statewide" as of
    2026-02-24 -- techcleanca.com/incentives/heehrarebates/; SGIP (CPUC)
    covers batteries and heat-pump WATER heaters, not space-heating HVAC,
    and its ratepayer budgets closed 2025-12-31 regardless; SDG&E's own
    electrification page names no dedicated HVAC heat-pump rebate, only a
    referral to a third-party readiness program. INCENTIVE_USD is 0 for
    exactly this reason -- not an oversight, a verified absence, re-checked
    at whatever date this script is next run (the constant is dated below).

Furnace therms are isolated TWO independent ways and cross-checked (issue's
own AC): a summer-month floor average (rates.SUMMER_MONTHS, the same months
this repo already treats as non-heating for every other purpose) and an HDD
regression against data/weather_daily_tmean.csv (the same method, same
weather file, as extended_findings.py's existing gas_decomposition -- this
script's own regression is expected to closely reproduce it, and asserts so;
a material drift between them would mean the weather file or the gas export
changed and needs investigating, not silently accepting two different
"true" floors).

Electric cost is computed by ADDING the heat pump's modeled kWh into real
15-minute Consumption intervals and re-billing the WHOLE measured year with
rates.bill_nem() -- the same canonical NEM engine every other script in this
repo bills through, never a year-end lump-sum rate multiply (CLAUDE.md
section 1b). This is what makes the NEM interaction (added winter import
first offsetting whatever export credit that period already had, only then
spending on volumetric energy charges) come out of the SAME arithmetic the
household's real bills are validated against, not a separate assumption.

Gas savings are priced at each REAL billing period's own TRUE MARGINAL-TIER
rate, at SEGMENT level. Each period's heating therms are first placed inside
the statement's billed therms after the non-heating floor (ALLOCATION_RULE).
The saving is then the difference between two priced states of the period:
as billed, and with those therms off the period's read. Each state's read is
prorated by days to each charge type's own chronological rate segments
(data/bill_gas_detail.csv), as the statement itself prorates one meter read
(COUNTERFACTUAL_READ_RULE), and each segment is priced at the Gas Service
tier(s) its share occupies (split at that segment's own day-proportional
share of the period's printed baseline_allowance_therms) plus the separate,
flat, untiered Gas Energy Charge AND other_fees rate (Public Purpose Programs
+ State Regulatory Fee combined) -- see gas_savings_by_period()'s,
period_gas_charges()'s, and _other_fees_day_ranges()'s own docstrings for
the full mechanism. This
replaced an earlier period-level blended-rate approximation (issue #98's own
version, which itself replaced a still-earlier total_gas_service / therms
blend) once parse_bills.py started extracting per-segment detail into
bill_gas_detail.csv. A real gas bill PDF for this household's own
GR-Residential rate (sdge_gas_2025-07-30.pdf) was read directly to confirm
there is NO separate fixed/customer charge on this rate schedule -- every
line item is per-therm or a percentage of the per-therm charge -- so
eliminating heating gas usage removes that share of the bill in full, with
no minimum floor left behind.

Run AFTER behavior_rebuild.py in the same working directory (needs its
staged usage.csv); writes data/heat_pump_conversion.json.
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


def repo_root():
    for base in (os.getcwd(), os.path.dirname(os.path.abspath(__file__))):
        p = base
        for _ in range(8):
            if os.path.exists(os.path.join(p, "data", "plan_results.csv")):
                return p
            p = os.path.dirname(p)
    raise SystemExit("repo root not found (data/plan_results.csv)")


ROOT = repo_root()
DATA = os.path.join(ROOT, "data")
GAS_CSV = os.path.join(ROOT, "private", "1-raw-data", "gas.csv")
WEATHER_CSV = os.path.join(DATA, "weather_daily_tmean.csv")
GAS_PERIODS_CSV = os.path.join(DATA, "bill_periods_gas.csv")
GAS_DETAIL_CSV = os.path.join(DATA, "bill_gas_detail.csv")

KWH_PER_THERM = 29.3   # same conversion extended_findings.py uses (EIA/DOE standard)

# Metered gas THERMS are furnace FUEL INPUT, not delivered heat -- a furnace
# below 100% AFUE (Annual Fuel Utilization Efficiency) burns more fuel than
# the heat it actually delivers, and it is the DELIVERED heat a heat pump
# has to replace, not the raw therms (Codex adversarial review, issue #1,
# pass 1: treating therms as 100% delivered heat overstates the heat pump's
# required kWh, and so overstates its electric cost, by 1/AFUE). This
# household's own furnace nameplate AFUE was never recorded (not in
# private/household.yaml, not in any committed intake field) -- 0.78 is
# used instead: the SAME existing-furnace assumption the cited CZ7
# cost-effectiveness study uses for its own baseline (Table 3, "Heating
# Efficiency 78 AFUE"), and also the historical federal minimum efficiency
# for residential gas furnaces sold in the US for decades before the 2028
# 95-AFUE standard takes effect (cited in that same study, section 2.4).
# A furnace built to a higher voluntary efficiency tier delivers MORE
# useful heat per therm burned, meaning the heat pump would have to
# replace MORE heat for the same metered gas usage, raising its required
# kWh and cost -- so 0.78, the low end of the plausible existing-furnace
# range, is the assumption more FAVORABLE to the heat pump, not a
# worst-case pick made to flatter the gas side.
FURNACE_AFUE = 0.78

# Three coefficients of performance spanning this issue's own requested range;
# coastal-mild climate (this household's own climate_zone: "Coastal",
# private/household.yaml, bill-confirmed) favors the high end, so all three
# are carried through rather than picking one.
COP_SCENARIOS = {"low_2.8": 2.8, "central_3.5": 3.5, "high_4.2": 4.2}

# The two discount rates already established in this repo for a payback/NPV
# figure (battery_dispatch_policies.escalation()'s 5%, deep_analyses.py's/
# test_deep_analyses.py's 4%) -- reused rather than a third, novel rate.
DISCOUNT_RATES = (0.04, 0.05)

NPV_HORIZON_YEARS = 15   # this study's own HPSH EUL (Table 8, cited in INSTALL_COST_NOTE)

# Install-cost scenarios, sourced from the one CA-specific, CZ7-relevant primary
# source found: "2025 Cost-Effectiveness Study: Single Family AC to Heat Pump
# Replacement" (Frontier Energy / Misti Bruceri & Associates for the CA
# Statewide Codes & Standards Program, funded by PG&E/SCE/SDG&E under CPUC
# auspices, rev 2025/06/09) -- localenergycodes.com/content/resources, PDF
# hosted at pinole.gov/wp-content/uploads/2025/07/2025-Single-Family-AC-to-HP-
# Cost-eff-Study.pdf. Table 4 (p.15) sizes this household's own climate zone
# (CZ7, SDG&E territory, EV-TOU-5 electrification tariff -- this household's
# OWN plan, Table 5 p.16) at 3.0 tons for BOTH the AC-only and heat-pump
# paths. Table 8 (p.19) gives the year-2026 first-cost comparison for the
# FULL HPSH replacement (no gas furnace kept, matching this issue's own
# "replace gas furnace + AC" scope, not the dual-fuel DFHP alternative that
# keeps a gas connection) for a 4-ton EXAMPLE system -- the study tabulates
# 4-ton as its worked example regardless of CZ7's own 3.0-ton sizing, so
# these dollar figures are cited as a 4-ton reference point, not rescaled to
# 3 tons (no cited $/ton scaling factor exists to rescale them correctly;
# guessing one would violate CLAUDE.md section 0). A smaller, 3-ton system
# is expected to cost somewhat less than the figures below, directionally,
# not quantified further.
INSTALL_COST_NOTE = (
    "2025 CA Statewide Codes & Standards Cost-Effectiveness Study (PG&E/SCE/"
    "SDG&E, CPUC), Tables 7-8 -- CZ7/SDG&E/EV-TOU-5, 4-ton example system "
    "(this household's own CZ7 sizing, Table 4, is 3.0 tons; a smaller "
    "system would likely cost somewhat less, not quantified)")
INSTALL_COST_STANDALONE_USD = 14529    # Table 8: "AC fails, install new HP & AHU", 2026
# The TRUE "AC-only" comparator (Codex adversarial review, issue #1, pass 2):
# Table 8's $13,808 "AC fails, install new AC & furnace" line is a
# SIMULTANEOUS AC-and-furnace replacement, not the AC-only counterfactual
# this issue's own AC asks for ("marginal cost over an AC replacement that
# would happen eventually anyway", i.e. the furnace keeps running as-is).
# Table 7 (the DFHP dual-fuel scenario, which keeps the existing furnace as
# backup) tabulates exactly that: "AC fails, install new AC, keep existing
# furnace" = $10,431 in 2026 -- the real cost of replacing ONLY the AC,
# leaving the furnace alone. That is the correct baseline to net the full
# HPSH replacement against for a genuine "eventually anyway" framing.
INSTALL_COST_AC_ONLY_REPLACEMENT_USD = 10431   # Table 7: "AC fails, install new AC, keep existing furnace", 2026
INSTALL_COST_MARGINAL_USD = INSTALL_COST_STANDALONE_USD - INSTALL_COST_AC_ONLY_REPLACEMENT_USD

# A wider bracket for the sensitivity table, from web-sourced contractor
# pricing guides (rough estimates, not California-specific, kept ONLY as a
# sensitivity bound around the cited CEC-study point estimate above, never
# as the primary figure): San Diego-specific $14,000-$24,000 before
# incentives (climateprosd.com); general CA $9,000-$16,000-$18,000
# (hvacprojectcost.com, eamechanical.com).
INSTALL_COST_SENSITIVITY_USD = (10000, 14529, 20000)

# Every incentive checked and confirmed closed/expired as of this date --
# see the module docstring for the source list. Re-verify before reusing
# this constant on a later run.
INCENTIVE_USD = 0
INCENTIVE_VERIFIED_DATE = "2026-08-06"


def _flag(path):
    v = hh.get(path, required=False)
    if v is None:
        raise SystemExit(f"private/household.yaml is missing {path}")
    if not isinstance(v, bool):
        raise SystemExit(f"{path} in private/household.yaml must be a YAML boolean")
    return v


HAS_GAS = _flag("household.has_gas")


def load_gas_daily():
    """{date: therms} for every day in the gas Green Button export."""
    gas = pd.read_csv(GAS_CSV, skiprows=13)
    gas.columns = [c.strip().lower() for c in gas.columns]
    gas["date"] = pd.to_datetime(gas["date"]).dt.date
    gas["therms"] = pd.to_numeric(gas["consumption"], errors="coerce")
    if gas["therms"].isna().any():
        raise SystemExit("heat_pump_conversion.py: unparseable therms value in gas.csv")
    return gas.set_index("date")["therms"]


def load_weather_daily():
    """{date: mean temp F} for every day the weather file carries."""
    w = pd.read_csv(WEATHER_CSV, skiprows=1, names=["date", "tf"])
    w["date"] = pd.to_datetime(w["date"]).dt.date
    return w.set_index("date")["tf"]


def summer_baseline_floor(gas_daily):
    """Annual non-heating floor (therms/yr), method 1: the average daily
    rate over rates.SUMMER_MONTHS -- the same months this repo already
    treats as having no space heating for every other purpose -- times 365.
    No weather data needed; this is the simplest, most defensible baseline
    and does not depend on the HDD regression agreeing with it."""
    dates = pd.Series(gas_daily.index)
    in_summer = dates.map(lambda d: d.month in R.SUMMER_MONTHS)
    summer_days = gas_daily[in_summer.values]
    if len(summer_days) < 60:
        raise SystemExit(
            f"heat_pump_conversion.py: only {len(summer_days)} summer days in "
            "gas.csv -- too few to estimate a non-heating floor")
    daily_floor = float(summer_days.mean())
    return daily_floor, daily_floor * 365


def hdd_regression(gas_daily, weather_daily):
    """(floor_therms_day, slope_therms_per_hdd, per-day HDD Series), method 2:
    linear regression of daily therms against heating-degree-days (base
    65F), reproducing extended_findings.py's own gas_decomposition method
    exactly (same weather file, same regression) so the two can be
    cross-checked rather than silently diverging."""
    merged = pd.DataFrame({"therms": gas_daily}).join(
        pd.DataFrame({"tf": weather_daily}), how="inner")
    if len(merged) < 300:
        raise SystemExit(
            f"heat_pump_conversion.py: gas/weather merge too small "
            f"({len(merged)} days) -- schema drift?")
    hdd = np.clip(65 - merged["tf"].astype(float), 0, None)
    slope, floor = np.polyfit(hdd, merged["therms"], 1)
    return float(floor), float(slope), pd.Series(hdd.values, index=merged.index)


def isolate_heating_therms():
    """Both isolation methods, cross-checked, plus the per-day HDD weights
    method 2 needs for allocating heating kWh to specific calendar days."""
    gas_daily = load_gas_daily()
    weather_daily = load_weather_daily()

    floor_day_summer, ann_floor_summer = summer_baseline_floor(gas_daily)
    ann_total = float(gas_daily.sum()) * 365 / len(gas_daily)
    ann_heat_summer = ann_total - ann_floor_summer

    floor_day_hdd, slope_hdd, hdd_by_day = hdd_regression(gas_daily, weather_daily)
    ann_floor_hdd = floor_day_hdd * 365
    ann_heat_hdd = ann_total - ann_floor_hdd

    if not (ann_floor_summer > 0 and ann_heat_summer > 0
            and ann_floor_hdd > 0 and ann_heat_hdd > 0):
        raise SystemExit(
            "heat_pump_conversion.py: both isolation methods must find a "
            "positive floor AND a positive heating slope -- this house has "
            "both a water-heating floor and space heating; a method finding "
            "otherwise signals a real data problem, not a fact about this house")

    floor_disagreement_pct = abs(ann_floor_summer - ann_floor_hdd) / ann_floor_hdd * 100
    heating_disagreement_pct = abs(ann_heat_summer - ann_heat_hdd) / ann_heat_hdd * 100
    return {
        "annual_total_therms": round(ann_total),
        "summer_baseline": {
            "method": "average daily therms over rates.SUMMER_MONTHS x 365",
            "floor_therms_yr": round(ann_floor_summer),
            "heating_therms_yr": round(ann_heat_summer),
        },
        "hdd_regression": {
            "method": "linear regression, daily therms vs HDD base 65F "
                      "(same method and weather file as extended_findings.py's "
                      "gas_decomposition)",
            "floor_therms_yr": round(ann_floor_hdd),
            "heating_therms_yr": round(ann_heat_hdd),
            "slope_therms_per_hdd": round(slope_hdd, 4),
        },
        # Codex review, issue #1: report BOTH disagreements distinctly, never
        # let one stand in for the other in prose -- floor and heating are
        # different quantities with different (and here, different-looking)
        # agreement percentages.
        "cross_check": {
            "floor_disagreement_pct": round(floor_disagreement_pct, 1),
            "heating_disagreement_pct": round(heating_disagreement_pct, 1),
            "note": ("the two independent methods' non-heating floors "
                     f"({round(ann_floor_summer)} vs {round(ann_floor_hdd)} "
                     f"therms/yr, {round(floor_disagreement_pct, 1)}% apart) "
                     "and heating estimates "
                     f"({round(ann_heat_summer)} vs {round(ann_heat_hdd)} "
                     f"therms/yr, {round(heating_disagreement_pct, 1)}% apart) "
                     "are compared as cross-checks, not averaged; the HDD "
                     "regression drives every downstream figure below since "
                     "it alone can attribute a SPECIFIC day's therms to that "
                     "day's own heating demand, which the electric "
                     "re-billing needs"),
        },
        "annual_heating_therms": round(ann_heat_hdd),
        "floor_therms_per_day": floor_day_hdd,
        "hdd_by_day": hdd_by_day,
        "total_hdd": float(hdd_by_day.sum()),
        # issue #109 round 4: the REAL per-day meter readings, so
        # gas_savings_by_period()'s day-level capacity cap can be built from
        # actual measured daily therms where they exist, rather than only
        # the day-proportional (therms/period_days) proxy every day used to
        # share. Not JSON-serialized (excluded from build()'s "isolation"
        # output the same way hdd_by_day is).
        "gas_daily": gas_daily,
    }


def _gas_service_segment_tier_cost(total_therms, heating_therms, baseline_allowance,
                                    baseline_rate, nonbaseline_rate, context):
    """True marginal-tier price of the TOP `heating_therms` of a SINGLE Gas
    Service rate SEGMENT's own `total_therms` and `baseline_allowance` (issue
    #109 -- segment-level generalization of issue #98's period-level rule) --
    i.e. what those specific therms cost given where they sit in that
    segment's own two-tier ladder, not a period-wide blended average $/therm.
    Called once per Gas Service segment by gas_savings_by_period(); a period
    that never split still has exactly one segment (its own whole self), so
    this is the ONLY tiering implementation now -- there is no separate
    period-level path to keep in sync.

    Heating is modeled as the MARGINAL (highest) slice of usage WITHIN THIS
    SEGMENT: the non-heating "floor" runs every day regardless, so the
    heating-specific therms are the ones a heat pump would remove FROM THE
    TOP of what this segment actually billed, not an arbitrary subset spread
    across both tiers. SDG&E bills the baseline allowance first (cheapest)
    and only the therms beyond it at the nonbaseline rate, so the heating
    slice occupies the tariff's MORE expensive tier first, working down,
    until the slice is exhausted:
        - the therms strictly above `max(baseline_allowance, non_heat_therms)`
          are nonbaseline-tier (priced at nonbaseline_rate);
        - whatever of the slice remains below that line is baseline-tier
          (priced at baseline_rate).
    The flat Gas Energy Charge and Public Purpose Programs/State Regulatory
    Fee rates are NOT part of this function any more (issue #109): each has
    its own, independent segment structure (see gas_savings_by_period()) and
    is priced separately by _flat_segment_cost(), then summed alongside this
    function's own per-segment result.

    A segment whose own nonbaseline_rate came out blank (bill_gas_detail.csv:
    this segment's own printed Gas Service block was single-column, i.e. it
    never crossed its own share of the baseline allowance) must therefore
    have its ENTIRE heating slice fall in the baseline tier -- if it doesn't,
    something upstream (the day-proportional total_therms/baseline_allowance
    estimate below, or the heating attribution itself) is inconsistent with
    the bill, and this fails closed rather than treating a missing rate as
    zero.
    """
    non_heat_therms = max(0.0, total_therms - heating_therms)
    baseline_ceiling = min(baseline_allowance, total_therms)
    overlap_baseline = max(0.0, baseline_ceiling - non_heat_therms)
    overlap_baseline = min(overlap_baseline, heating_therms)
    overlap_nonbaseline = heating_therms - overlap_baseline
    if overlap_nonbaseline > 1e-6 and (nonbaseline_rate is None or pd.isna(nonbaseline_rate)):
        raise SystemExit(
            f"heat_pump_conversion.py: {context} needs "
            f"{overlap_nonbaseline:.2f} nonbaseline-tier heating therms "
            f"(segment total {total_therms:g} therms, segment baseline "
            f"allowance {baseline_allowance:g}) but bill_gas_detail.csv has "
            f"no nonbaseline_rate for this Gas Service segment -- "
            f"baseline_allowance_therms, the heating attribution, or the "
            f"rate extraction disagree with the bill.")
    nonbaseline_rate = 0.0 if pd.isna(nonbaseline_rate) else nonbaseline_rate
    return overlap_baseline * baseline_rate + overlap_nonbaseline * nonbaseline_rate


def _flat_segment_cost(heating_therms, rate):
    """Cost of `heating_therms` at a single flat, untiered per-therm `rate`
    (a Gas Energy Charge or Public Purpose Programs/State Regulatory Fee
    segment, each priced on every therm regardless of tier) -- trivial
    multiplication, factored out only so every flat-rate segment (gas_energy
    and other_fees alike) shares one obviously-correct implementation."""
    return heating_therms * rate


def _segment_day_ranges(period_start, period_end, seg_days_list, context):
    """Chronological (start, end) inclusive date tuples, one per entry of
    `seg_days_list`, partitioning [period_start, period_end] in order --
    segment 0 is the EARLIEST calendar days of the period (the OLDER rate,
    before a mid-cycle change), matching bill_gas_detail.csv's own segment
    numbering (parse_bills.py prints/extracts segments in the order they
    appear on the bill, which is chronological). Fails closed if the
    segment day counts don't sum to the period's own real day span --
    bill_gas_detail.csv disagreeing with bill_periods_gas.csv's own printed
    period range is a real data inconsistency, not something to silently
    paper over by rescaling."""
    period_days = (period_end - period_start).days + 1
    total = sum(int(d) for d in seg_days_list)
    if total != period_days:
        raise SystemExit(
            f"heat_pump_conversion.py: {context} segment day counts "
            f"{list(seg_days_list)} sum to {total}, not the period's own "
            f"{period_days} days ({period_start} - {period_end}) -- "
            f"bill_gas_detail.csv disagrees with bill_periods_gas.csv's own "
            f"period range.")
    ranges = []
    cur = period_start
    for days in seg_days_list:
        end = cur + dt.timedelta(days=int(days) - 1)
        ranges.append((cur, end))
        cur = end + dt.timedelta(days=1)
    return ranges


def _capacity_capped_days(period_start, period_end, hdd_by_day, total_hdd, ann_heat,
                          heating_capable_per_day, floor_per_day, gas_daily, context):
    """One (day, heating_therms) pair per REAL CALENDAR DAY of the period
    (issue #109, round 3 -- closing issue #118, two independent Codex
    adversarial-review passes on round 2): each day's own real HDD share of
    the ANNUAL heating estimate, capped at that SAME day's own heating-
    capable ceiling.

    Round 2 capped once per charge-type SEGMENT (often several real days
    wide) instead of once per real day -- within a multi-day segment, a
    cold day could still silently borrow a warm day's unused capacity. That
    gap was real and material on the real archive (round 2's segment-level
    cap credited 166.15 heating-therms/yr; the true day-level cap credits
    146.79, a 13% overstatement, independently reproduced by two Codex
    passes and by hand before that fix, not a rounding-noise concern).

    ROUND 4 (issue #109, Codex `review` pass, not adversarial-review): round
    3's own per-day ceiling was `heating_capable_per_day`, itself only a
    day-PROPORTIONAL estimate (the period's printed total therms divided
    evenly across its own real days) -- a fabricated uniform split, even
    though this module already has REAL per-day meter readings available
    (`load_gas_daily()`, the Green Button daily export). Fixed by pricing
    each real day's own capacity from its OWN real metered therms
    (`gas_daily`) wherever gas.csv actually covers that day: `max(0,
    real_day_therms - floor_per_day)`, not the period-wide proxy. This
    household's real gas.csv covers 2025-07-25 through 2026-07-24.
    Every day with nonzero heating demand has its own gas reading; that
    does not mean its whole billing period falls inside this window.
    The 2026-07-30 statement spans 2026-06-27 through 2026-07-28 and has
    0.2 HDD, but contributes zero capacity-capped heating. A missing daily
    gas reading with positive demand still fails closed below.
    `heating_capable_per_day` is kept ONLY as the fallback for (a)
    a day `gas_daily` genuinely has no reading for, when `gas_daily` itself
    is None (see below), or (b) the rare zero-demand day where which
    ceiling applies cannot matter (`min(0, anything) == 0`).

    `gas_daily` is None in two legitimate cases, each documented at its own
    call site rather than silently treated the same: `isolate_heating_
    therms()` always populates it from the real gas.csv when called for a
    real run (so it is never None in build()'s own pipeline), but a unit
    test can construct `iso` by hand without it to deliberately exercise
    the proxy-only path on a fixture that has no real daily data to give.
    When `gas_daily` IS provided (real run, or a test that supplies
    synthetic daily data) but is missing a reading for a day that actually
    has nonzero heating demand, this fails closed (mirrors
    _gas_service_segment_tier_cost()'s missing-nonbaseline-rate convention:
    a value that's actually NEEDED for a nonzero computation must be
    real, never silently defaulted) rather than quietly falling back to
    the coarser proxy for that one day and mispricing a real dollar figure.

    This is the day-level cap. One more limit follows it, at period level:
    allocated_heating_days() places the period's capped heating inside the
    statement's billed therms after the floor (ALLOCATION_RULE) and scales
    every day by one factor when it does not fit. The period's capped total
    here can only shrink relative to a coarser-grained cap, never grow (each
    day's own capacity sums exactly to the coarser cap's own total capacity,
    and min() is subadditive)."""
    out = []
    d = period_start
    while d <= period_end:
        hdd = float(hdd_by_day.get(d, 0.0))
        demand = ann_heat * (hdd / total_hdd) if total_hdd > 0 else 0.0
        if gas_daily is not None and d in gas_daily.index:
            capacity = max(0.0, float(gas_daily.loc[d]) - floor_per_day)
        elif gas_daily is not None and demand > 1e-9:
            raise SystemExit(
                f"heat_pump_conversion.py: {context} needs {d}'s own real "
                f"metered daily gas usage (that day's HDD implies "
                f"{demand:.4f} therms of heating demand) but gas.csv has no "
                f"reading for {d} -- falling back to the period-wide "
                f"day-proportional proxy for just this one day would "
                f"silently misprice a real dollar figure; investigate the "
                f"gas.csv coverage gap (or this period's own date range) "
                f"before pricing this period.")
        else:
            capacity = heating_capable_per_day
        out.append((d, min(demand, capacity)))
        d += dt.timedelta(days=1)
    return out


# ---------------------------------------------------------------------------
# ONE segment-total series for every gas state.
#
# A statement prints one meter read for the whole period. Where a rate changes
# mid-cycle the statement splits that printed total across the rate segments by
# their share of the period's days and bills each share. The committed detail
# (data/bill_gas_detail.csv) carries printed segment therms for the Public
# Purpose Programs line only: on both statements where that line splits, the
# printed therms are the day-count shares of the period total rounded to a
# whole therm (15 and 82 of 97, 11 and 61 of 72, over 5 and 27 of 32 days).
# The as-billed state priced on day-count shares reproduces the fixed annual
# window's printed charges to within the price of those rounded fractions
# (all_electric_endgame.json gas_states.as_billed_vs_printed_usd). The daily
# Green Button readings are a different quantity: on the 2026-01-29
# statement's 5-day segment they sum to 16.24 therms, the day-count share is
# 11.25, and the statement bills 11.
#
# A COUNTERFACTUAL state is billed the same way. Removing an appliance changes
# the period's meter read; the statement would prorate THAT read by days. So a
# state is priced in two steps: (1) the period read = billed therms less the
# therms removed in the period, never below zero; (2) each rate segment of
# every per-therm charge holds its day-count share of that read. The day on
# which a therm was burned does not enter the price: in a two-day, 20-therm
# period priced at $1 then $2, removing 10 therms leaves a 10-therm read
# prorated 5 / 5 and saves $15, whichever day the therms came off.
#
# The daily readings still decide HOW MANY heating therms a day can carry
# (_capacity_capped_days()); they never decide where a therm sits on a bill.
#
# What the series is not: the statement's own whole-therm rounding. A
# counterfactual read is not a whole number of therms and no statement shows
# how such a read would round, so every state -- the bill as billed included
# -- is priced on the unrounded shares. A modeled as-billed charge can
# therefore differ from the printed one by the price of a fraction of a therm
# per segment.
# ---------------------------------------------------------------------------
SEGMENT_TOTAL_SERIES = (
    "each statement's period read, allocated to a rate segment by that "
    "segment's share of the period's days (the statement's own proration; "
    "unrounded)")
COUNTERFACTUAL_READ_RULE = (
    "a state's period read is the statement's billed therms less the therms "
    "removed in that period, never below zero; every per-therm charge then "
    "prices its rate segments on the day-count shares of that read. The shares "
    "are not rounded to whole therms: a counterfactual read is fractional and "
    "the statements do not show how one rounds")

# A segment that prints no nonbaseline rate billed no nonbaseline therms. The
# unrounded day-count share can still sit a fraction of a therm above the
# day-count share of the allowance, because the statement rounds both to whole
# therms. Up to this many therms of such overflow are priced at the baseline
# rate, as the statement did; more than that contradicts the statement and
# fails closed. Half a therm is the reach of one whole-therm rounding and the
# bound is inclusive: on the 2024-10-29 statement's 5-day segment the shares
# are 14 x 5/30 = 2.33 billed against 11 x 5/30 = 1.83 allowed, exactly half a
# therm over, and the statement prints 2 baseline therms and no nonbaseline
# therms. The comparison carries 1e-9 of float slack for that exact case. The
# largest overflow in the fixed annual window is 0.46875 therms (2025-10-29,
# segment 0).
SEGMENT_ALLOCATION_TOLERANCE_THERMS = 0.5


def _segment_billed_therms(seg_days, period_therms, period_days):
    """A rate segment's total therms on SEGMENT_TOTAL_SERIES."""
    return period_therms * seg_days / period_days


def _gas_service_charge(therms, segment_billed_therms, baseline_allowance,
                        baseline_rate, nonbaseline_rate):
    """(charge in dollars, therms left unpriced) for the Gas Service line of
    ONE segment holding `therms`: the allowance at the baseline rate, the rest
    at the nonbaseline rate. `therms` is the segment's billed total in the
    as-billed state and less than that in any state with gas removed.

    A segment with no printed nonbaseline rate is priced wholly at the
    baseline rate when its BILLED total exceeds its allowance share by no more
    than SEGMENT_ALLOCATION_TOLERANCE_THERMS (inclusive). Beyond that the
    statement and the shares disagree: the therms above the allowance have no
    rate, are NOT priced (never as zero dollars of saving, never at the
    baseline rate) and are returned as the second value. A caller that needs
    them fails closed -- period_gas_saving() when a removal changes them,
    all_electric_endgame.gas_removal_states() for any published state total."""
    if nonbaseline_rate is None or pd.isna(nonbaseline_rate):
        overflow = max(0.0, segment_billed_therms - baseline_allowance)
        if overflow <= SEGMENT_ALLOCATION_TOLERANCE_THERMS + 1e-9:
            return therms * baseline_rate, 0.0
        return (min(therms, baseline_allowance) * baseline_rate,
                max(0.0, therms - baseline_allowance))
    return (min(therms, baseline_allowance) * baseline_rate
            + max(0.0, therms - baseline_allowance) * nonbaseline_rate), 0.0


def period_gas_charges(start, end, period_therms, baseline_allowance,
                       gs_segs, ge_segs, of_segs, removed_days, context):
    """The three per-therm charges of ONE billing period in ONE state: the
    period as billed (`removed_days` empty) or with gas removed.

    `removed_days` is [(date, therms removed that day)]. Only its SUM enters
    the price (COUNTERFACTUAL_READ_RULE): the state's period read is
    `period_therms` less that sum, floored at zero, and each rate segment of
    each charge type holds its day-count share of the read. A state cannot
    bill negative therms, so therms removed beyond the period's billed total
    earn nothing and are returned in `removed_beyond_billed_therms`.

    `gas_service_unpriced_therms` lists, per Gas Service segment, therms
    above the allowance that have no printed nonbaseline rate (see
    _gas_service_charge()); they are excluded from the dollar totals.

    A saving is the difference between two states' `total_usd`
    (period_gas_saving()). Every gas saving in this module and in
    all_electric_endgame.py is such a difference on this one series."""
    period_days = (end - start).days + 1
    gs_ranges = _segment_day_ranges(
        start, end, [s["segment_days"] for s in gs_segs], f"{context} gas_service")
    ge_ranges = _segment_day_ranges(
        start, end, [s["segment_days"] for s in ge_segs], f"{context} gas_energy")
    # other_fees splits by therm count on the statement; an unsplit one is one
    # segment over the whole period, a split one takes the day ranges its own
    # printed therm quantities reproduce (_other_fees_day_ranges()).
    of_ranges = _other_fees_day_ranges(
        gs_ranges, ge_ranges, of_segs, context, period_therms) or [(start, end)]
    removed = sum(float(t) for _, t in (removed_days or []))
    read = max(0.0, period_therms - removed)

    def held(ranges):
        """[(billed share, share of this state's read)] per segment."""
        return [(_segment_billed_therms((seg_end - seg_start).days + 1,
                                        period_therms, period_days),
                 _segment_billed_therms((seg_end - seg_start).days + 1, read, period_days))
                for seg_start, seg_end in ranges]

    gs_usd, unpriced = 0.0, []
    for (seg_start, seg_end), (billed, left), seg in zip(gs_ranges, held(gs_ranges), gs_segs):
        allowance = baseline_allowance * ((seg_end - seg_start).days + 1) / period_days
        usd, no_rate = _gas_service_charge(
            left, billed, allowance, seg["baseline_rate"], seg["nonbaseline_rate"])
        gs_usd += usd
        unpriced.append(no_rate)
    ge_usd = sum(left * seg["energy_rate"]
                 for (_, left), seg in zip(held(ge_ranges), ge_segs))
    of_usd = sum(left * seg["other_fees_rate"]
                 for (_, left), seg in zip(held(of_ranges), of_segs))
    return {"gas_service_usd": gs_usd, "gas_energy_usd": ge_usd, "other_fees_usd": of_usd,
            "total_usd": gs_usd + ge_usd + of_usd,
            "period_read_therms": read,
            "gas_service_unpriced_therms": unpriced,
            "removed_beyond_billed_therms": max(0.0, removed - period_therms)}


def period_gas_saving(state, before_days, after_days, context):
    """Dollars saved by moving ONE billing period from the state with
    `before_days` removed to the state with `after_days` removed: the
    difference between two period_gas_charges() totals. `state` is that
    function's first seven arguments.

    Fails closed when the move changes the therms a Gas Service segment holds
    above its allowance and the statement prints no nonbaseline rate for that
    segment: the saving needs a rate the bill does not give. Unpriced therms
    that the move leaves untouched cancel and do not block it."""
    before = period_gas_charges(*state, before_days, context)
    after = period_gas_charges(*state, after_days, context)
    for index, (was, now) in enumerate(zip(before["gas_service_unpriced_therms"],
                                           after["gas_service_unpriced_therms"])):
        if abs(was - now) > 1e-6:
            raise SystemExit(
                f"heat_pump_conversion.py: {context} gas_service segment "
                f"{state[4][index]['segment']} needs {abs(was - now):.2f} "
                "nonbaseline-tier therms priced but bill_gas_detail.csv has "
                "no nonbaseline_rate for this Gas Service segment -- "
                "baseline_allowance_therms, the removed therms, or the rate "
                "extraction disagree with the bill.")
    return before["total_usd"] - after["total_usd"]


# ---------------------------------------------------------------------------
# ONE feasible allocation of each statement's billed therms.
#
# Two estimates claim therms from one meter read: the non-heating floor (the
# regression intercept times the period's days) and space heating (each day's
# HDD share of the annual estimate, capped at that day's reading less the
# floor). The daily readings of a period do not sum to its billed therms, so
# the two claims together can exceed what the statement billed: the 2026-06-01
# statement bills 15 therms against 11.28 of floor and 5.84 of capped heating.
# A household cannot electrify more gas than it bought.
#
# The rule follows the order the day-level cap already uses, where the floor is
# reserved before heating gets a day's remaining capacity: the floor is placed
# first (at most the billed therms), heating takes at most what the floor
# leaves, and whatever is left is the rest. Heating that does not fit is
# clipped, each day of the period by the same factor, and the SAME clipped
# therms are removed from the gas bill and converted to replacement
# electricity in every state.
# ---------------------------------------------------------------------------
ALLOCATION_RULE = (
    "each statement's billed therms are allocated once, in this order: the "
    "non-heating floor (the regression's daily floor times the period's days, "
    "at most the billed therms), then space heating (the day-level "
    "capacity-capped heating, at most the billed therms the floor leaves), "
    "then the rest. Heating that does not fit is clipped, every day of the "
    "period by the same factor. Avoided gas and replacement electricity use "
    "these same therms in every state")
ALLOCATION_FLOAT_SLACK_THERMS = 1e-9


def allocate_period_therms(period_therms, floor_wanted, heating_wanted):
    """ALLOCATION_RULE for one statement. Returns the therms placed
    (`floor_therms`, `heating_therms`, `rest_therms`, summing to
    `period_therms`) and the therms each estimate wanted beyond its place
    (`floor_clipped_therms`, `heating_clipped_therms`)."""
    if period_therms < 0 or floor_wanted < 0 or heating_wanted < 0:
        raise SystemExit(
            "heat_pump_conversion.py: allocate_period_therms() needs "
            f"non-negative therms; got billed {period_therms!r}, floor "
            f"{floor_wanted!r}, heating {heating_wanted!r}")
    floor = min(floor_wanted, period_therms)
    room = period_therms - floor
    # float slack: a heating estimate equal to the room by construction is not
    # a clip
    heating = heating_wanted if heating_wanted <= room + ALLOCATION_FLOAT_SLACK_THERMS else room
    return {"floor_therms": floor, "heating_therms": heating,
            "rest_therms": max(0.0, period_therms - floor - heating),
            "floor_clipped_therms": floor_wanted - floor,
            "heating_clipped_therms": heating_wanted - heating}


def allocated_heating_days(start, end, period_therms, iso, context):
    """([(day, heating therms)], allocation) for one statement: the day-level
    capacity-capped heating (_capacity_capped_days()) placed by
    allocate_period_therms(). When the period's capped heating exceeds the
    billed therms the floor leaves, every day is scaled by one factor so the
    days sum to the allocated heating. The one source of heating therms for
    the gas states AND the replacement electric load, in this module and in
    all_electric_endgame.py."""
    period_days = (end - start).days + 1
    floor_per_day = iso["floor_therms_per_day"]
    capped_days = _capacity_capped_days(
        start, end, iso["hdd_by_day"], iso["total_hdd"], iso["annual_heating_therms"],
        max(0.0, period_therms / period_days - floor_per_day), floor_per_day,
        iso.get("gas_daily"), context)
    wanted = sum(h for _, h in capped_days)
    allocation = allocate_period_therms(period_therms, floor_per_day * period_days, wanted)
    if allocation["heating_clipped_therms"] > 0:
        scale = allocation["heating_therms"] / wanted
        capped_days = [(day, h * scale) for day, h in capped_days]
    return capped_days, allocation


def _fee_therms_match_day_proration(ranges, of_segs, period_therms):
    """True when the therm quantities a split fee line PRINTS are the
    day-count proration of the period's therms over `ranges`, to the reach of
    one whole-therm rounding (half a therm, inclusive), and add up to the
    period's therms. `period_therms` None means the printed quantities' own
    sum (a caller that has only the statement detail)."""
    printed = [seg.get("segment_therms") for seg in of_segs]
    if any(p is None or pd.isna(p) for p in printed):
        return False
    printed = [float(p) for p in printed]
    total = sum(printed) if period_therms is None else float(period_therms)
    if abs(sum(printed) - total) > 1e-9:
        return False
    period_days = sum((seg_end - seg_start).days + 1 for seg_start, seg_end in ranges)
    return all(
        abs(p - _segment_billed_therms((seg_end - seg_start).days + 1, total, period_days))
        <= SEGMENT_ALLOCATION_TOLERANCE_THERMS + 1e-9
        for p, (seg_start, seg_end) in zip(printed, ranges))


def _other_fees_day_ranges(gs_ranges, ge_ranges, of_segs, context, period_therms=None):
    """Day ranges for the segments of other_fees (Public Purpose Programs +
    State Regulatory Fee), or None if the line never split (the common case:
    count the single-segment other_fees statements in
    data/bill_gas_detail.csv; two statements split, named below).

    Unlike Gas Service and the Gas Energy Charge, other_fees prints a split by
    THERM COUNT, with no day counts and no dates. Its segments take the day
    ranges of a day-based charge type only when BOTH hold for the same period:
      1. that charge type splits into the same number of segments, and
      2. the fee line's printed therm quantities equal the day-count proration
         of the period's therms over those ranges, to within one whole-therm
         rounding, and sum to the period's therms
         (_fee_therms_match_day_proration()).
    Equal segment counts alone establish nothing: two 15-day energy segments
    beside fee quantities of 5 and 25 therms do not date the fee change.

    Both statements that split in this household's corpus pass: 2025-01-29
    (15 and 82 of 97 therms; 5 and 27 of 32 days give 15.16 and 81.84) and
    2026-01-29 (11 and 61 of 72 therms; 11.25 and 60.75). The Gas Energy
    Charge is tried first, then Gas Service. When neither passes there is no
    dated evidence for the fee segments and this fails closed; the matched
    rate selection reports that as "unavailable"."""
    if len(of_segs) == 1:
        return None
    for ranges in (ge_ranges, gs_ranges):
        if len(ranges) == len(of_segs) and _fee_therms_match_day_proration(
                ranges, of_segs, period_therms):
            return ranges
    raise SystemExit(
        f"heat_pump_conversion.py: {context} other_fees split into "
        f"{len(of_segs)} segments printed by therm count "
        f"({[seg.get('segment_therms') for seg in of_segs]}), and neither the "
        f"Gas Energy Charge's {len(ge_ranges)} nor Gas Service's "
        f"{len(gs_ranges)} day-based segments reproduce those quantities by "
        "day-count proration -- the service days each fee segment covers are "
        "not established; investigate before pricing it (see "
        "_other_fees_day_ranges()).")


def load_gas_detail():
    """{statement_date_str: {charge_type: [segment dict, ...]}}, each segment
    dict sorted by its own `segment` column (chronological order, per
    parse_bills.py's own construction -- segment 0 is always the earliest
    calendar days/therms of the period). Every real period has at least one
    segment per charge type (parse_bills.py prints one even when a charge
    type never splits mid-cycle), so gas_savings_by_period() can go through
    this segment-level path uniformly -- there is no separate period-level
    fallback to keep in sync (issue #109)."""
    if not os.path.exists(GAS_DETAIL_CSV):
        raise SystemExit(
            f"heat_pump_conversion.py: {GAS_DETAIL_CSV} not found -- "
            "gas_savings_by_period() needs it for segment-level pricing "
            "(issue #109); run parse_bills.py first.")
    detail = pd.read_csv(GAS_DETAIL_CSV)
    out = {}
    for stmt, g in detail.groupby("statement_date"):
        out[str(stmt)] = {ct: g2.sort_values("segment").to_dict("records")
                          for ct, g2 in g.groupby("charge_type")}
    return out


# ---------------------------------------------------------------------------
# ONE rate vintage per projection (CLAUDE.md section 9; issue #321).
#
# The published result subtracts electricity priced by rates.bill_nem() at the
# FROZEN June 2026 tariff from gas priced at each HISTORICAL statement's own
# printed rates. That is two vintages in one difference. The matched-basis
# result re-prices the SAME physical therms (same periods, same day-level
# capacity cap, same position in each segment's own tier ladder) at ONE set of
# gas rates: the rates in force on the date the electric model's rates took
# effect, read from data/bill_gas_detail.csv -- never typed here.
#
# That date is rates.RATES_EFFECTIVE_DATE, a typed constant. It is imported,
# not parsed out of a docstring, so the selection works under `python -OO`.
#
# The rates are SELECTED, never typed, and by SERVICE DAYS at two levels:
#   1. the gas statement whose printed service period contains the date;
#   2. inside that statement, for each charge type, the rate segment whose own
#      days include the date. A statement that straddles a rate change prints
#      two rates for one charge type; only one of them was in force on the date.
# When no statement in the corpus contains the date the matched comparison is
# "unavailable". The latest earlier statement is a different service period:
# its rate is not published under the one-vintage label, whatever the gap.
# A statement's ISSUE date plays no part: another household on a different
# cycle covers the same tariff month under a different issue date.
#
# When the selected statement does not print all four rates the comparison is
# also "unavailable", with the reason -- the published result does not depend
# on it, so the generator does not abort. A missing rate is never priced as
# zero and never borrowed from another statement. A no-gas household gets
# status "not_applicable".
#
# What this basis is NOT: a forecast of next winter's gas price. The Gas
# Energy Charge is a commodity rate that this corpus shows repricing within
# most billing cycles; the June 2026 value is one observed month, applied to
# therms burned mostly in winter. Neither basis is established as the correct
# projection -- the matched basis only removes the vintage mismatch.
# ---------------------------------------------------------------------------
MATCHED_BASIS_NAME = "matched_june2026_basis"
MATCHED_STATUS_AVAILABLE = "available"
MATCHED_STATUS_UNAVAILABLE = "unavailable"
MATCHED_STATUS_NOT_APPLICABLE = "not_applicable"
NO_GAS_REASON = "household.has_gas is false"
ELECTRICITY_RATE_DATE_SOURCE = "analysis/rates.py RATES_EFFECTIVE_DATE"
MATCHED_STATEMENT_RULE = (
    "the gas statement whose printed service period contains the electricity "
    "rate effective date and, inside it, for each charge type the rate segment "
    "whose own service days include that date; when no statement in the corpus "
    "contains the date the matched basis is unavailable, because an earlier "
    "statement's rates belong to a different service period; the statement "
    "issue date is not used")
MATCHED_QUANTITY_BASIS = (
    "The matched case freezes prices and retains historical quantities and "
    "tier positions.")


def electricity_rate_effective_date(value=None):
    """The date the electric model's frozen rates took effect: the typed
    rates.RATES_EFFECTIVE_DATE. Fails closed unless it is exactly a
    datetime.date -- the matched basis must not guess which vintage the
    electric side is on, and a string or a datetime would compare wrongly
    against service dates."""
    value = getattr(R, "RATES_EFFECTIVE_DATE", None) if value is None else value
    if type(value) is not dt.date:
        raise SystemExit(
            "heat_pump_conversion.py: analysis/rates.py RATES_EFFECTIVE_DATE is "
            f"{value!r}, not a datetime.date -- the electricity rate vintage "
            "date the matched gas basis is selected by cannot be read "
            "(issue #321)")
    return value


ELECTRICITY_RATE_EFFECTIVE_DATE = electricity_rate_effective_date()
ELECTRICITY_PRICE_BASIS = (
    "rates.bill_nem() at the frozen June 2026 tariff constants in "
    "analysis/rates.py (EV-TOU-5 delivery + CCA generation, effective "
    f"{ELECTRICITY_RATE_EFFECTIVE_DATE.isoformat()}), applied to every "
    "interval of the measured year")


def _parse_service_period(text):
    """(start, end) dates of a printed 'Mon DD, YYYY - Mon DD, YYYY' period."""
    start, end = (dt.datetime.strptime(part.strip(), "%b %d, %Y").date()
                  for part in str(text).split(" - "))
    return start, end


def select_matched_gas_statement(statement_periods, rate_date):
    """Pick the matched-basis statement by SERVICE COVERAGE of `rate_date`.

    `statement_periods` is {statement_date_str: (period_start, period_end)}.
    Returns a selection record. `statement_date` is None, with a `reason`,
    unless exactly one statement's service period contains `rate_date`. A
    statement that ended before the date is never selected, however close:
    its rates are another service period's."""
    record = {
        "rule": MATCHED_STATEMENT_RULE,
        "electricity_rate_effective_date": rate_date.isoformat(),
        "electricity_rate_date_source": ELECTRICITY_RATE_DATE_SOURCE,
        "statement_date": None,
    }
    containing = sorted(stmt for stmt, (start, end) in statement_periods.items()
                        if start <= rate_date <= end)
    if len(containing) > 1:
        record["reason"] = (
            f"{len(containing)} gas statements' service periods contain "
            f"{rate_date.isoformat()} ({', '.join(containing)}); which one "
            "carries the matched rates is not determined")
        return record
    if not containing:
        earlier = sorted((end, stmt) for stmt, (start, end) in statement_periods.items()
                         if end < rate_date)
        nearest = (f"; the latest earlier statement is {earlier[-1][1]}, whose "
                   f"service period ended {earlier[-1][0].isoformat()}, and its "
                   "rates are not used" if earlier else "")
        record["reason"] = (
            "no gas statement's service period contains the electricity rate "
            f"effective date {rate_date.isoformat()}{nearest}")
        return record
    chosen = containing[0]
    start, end = statement_periods[chosen]
    record.update({
        "statement_date": chosen,
        "matched_by": "service_period_contains_rate_date",
        "service_period_start": start.isoformat(),
        "service_period_end": end.isoformat(),
    })
    return record


def _segment_covering(ranges, rate_date):
    """Index of the one (start, end) range that contains `rate_date`."""
    hits = [i for i, (start, end) in enumerate(ranges) if start <= rate_date <= end]
    return hits[0] if len(hits) == 1 else None


def matched_gas_rate_basis(rate_date=None):
    """The four gas $/therm rates in force ON `rate_date`, read from
    data/bill_gas_detail.csv: inside the statement chosen by
    select_matched_gas_statement(), the segment of each charge type whose own
    service days include the date. Gas Service and Gas Energy Charge segments
    carry day counts; a Public Purpose Programs/State Regulatory Fee line that
    splits carries therm counts and takes the day ranges of the day-based
    charge type with the same segment count (_other_fees_day_ranges()).

    Returns {"status": "available", "rates_usd_per_therm", "source_rows",
    "statement_selection"} or {"status": "unavailable", "reason",
    "statement_selection"}. Unavailable covers: no statement whose service
    period contains the date, a missing charge type, segment day counts that
    do not locate the date, or a rate the covering segment does not print -- a
    missing rate is never priced as zero or replaced by another segment's or
    another statement's."""
    rate_date = ELECTRICITY_RATE_EFFECTIVE_DATE if rate_date is None else rate_date
    all_detail = load_gas_detail()
    statement_periods = {}
    for stmt, by_type in all_detail.items():
        printed = sorted({seg["period"] for segs in by_type.values() for seg in segs})
        if len(printed) != 1:
            raise SystemExit(
                f"heat_pump_conversion.py: statement {stmt} carries {len(printed)} "
                "different printed service periods in bill_gas_detail.csv -- "
                "run parse_bills.py (issue #321)")
        statement_periods[stmt] = _parse_service_period(printed[0])
    selection = select_matched_gas_statement(statement_periods, rate_date)

    def unavailable(reason):
        return {"status": MATCHED_STATUS_UNAVAILABLE, "reason": reason,
                "statement_selection": {k: v for k, v in selection.items() if k != "reason"}}

    statement_date = selection["statement_date"]
    if statement_date is None:
        return unavailable(selection["reason"])
    detail = all_detail[statement_date]
    start, end = statement_periods[statement_date]
    for charge_type in ("gas_service", "gas_energy", "other_fees"):
        if not detail.get(charge_type):
            return unavailable(
                f"statement {statement_date} has no {charge_type} segment in "
                "data/bill_gas_detail.csv, so the matched gas basis cannot take "
                "all four rates from one statement")
    ranges = {}
    try:
        for charge_type in ("gas_service", "gas_energy"):
            ranges[charge_type] = _segment_day_ranges(
                start, end, [s["segment_days"] for s in detail[charge_type]],
                f"{statement_date} {charge_type}")
        ranges["other_fees"] = _other_fees_day_ranges(
            ranges["gas_service"], ranges["gas_energy"], detail["other_fees"],
            statement_date) or [(start, end)]
    except (SystemExit, TypeError, ValueError) as exc:
        return unavailable(
            f"statement {statement_date}'s segment day counts do not locate "
            f"{rate_date.isoformat()} within its service period ({exc}), so the "
            "segment in force on that date is not determined")
    rates, rows = {}, []
    for charge_type, columns in (("gas_service", ("baseline_rate", "nonbaseline_rate")),
                                 ("gas_energy", ("energy_rate",)),
                                 ("other_fees", ("other_fees_rate",))):
        index = _segment_covering(ranges[charge_type], rate_date)
        if index is None:
            return unavailable(
                f"statement {statement_date} has no single {charge_type} segment "
                f"whose service days include {rate_date.isoformat()}")
        covering = detail[charge_type][index]
        for col in columns:
            value = covering[col]
            if value is None or pd.isna(value):
                return unavailable(
                    f"statement {statement_date} {charge_type} segment "
                    f"{int(covering['segment'])} prints no {col}, so the matched gas "
                    "basis cannot take all four rates from one statement")
            rates[col] = float(value)
        seg_start, seg_end = ranges[charge_type][index]
        rows.append({"statement_date": statement_date, "charge_type": charge_type,
                     "segment": int(covering["segment"]), "columns": list(columns),
                     "segment_service_start": seg_start.isoformat(),
                     "segment_service_end": seg_end.isoformat()})
    return {"status": MATCHED_STATUS_AVAILABLE, "rates_usd_per_therm": rates,
            "source_rows": rows, "statement_selection": selection}


def matched_basis_status_block(status, reason):
    """The price_basis entry for a matched comparison that carries no
    figures: 'unavailable' (a gas household without a usable statement) or
    'not_applicable' (no gas service)."""
    return {"status": status, "reason": reason, "keys": []}


def not_applicable_artifact():
    """The whole artifact for a household without gas service."""
    return {"applicable": False, "reason": NO_GAS_REASON,
            "price_basis": {MATCHED_BASIS_NAME: matched_basis_status_block(
                MATCHED_STATUS_NOT_APPLICABLE, NO_GAS_REASON)}}


def _apply_rate_override(segs, rate_override, columns):
    """Copies of `segs` with `columns` replaced by `rate_override`'s values --
    quantities, day counts and segment order untouched, so only the PRICE
    vintage changes. `rate_override=None` returns `segs` itself."""
    if rate_override is None:
        return segs
    return [{**seg, **{col: rate_override[col] for col in columns}} for seg in segs]


def gas_savings_by_period(iso, rate_override=None):
    """Real per-statement gas savings: each billed period's own share of
    annual heating therms (from that period's OWN days' HDD, never a flat
    annual average) priced at each of the period's own charge-type SEGMENTS'
    own TRUE MARGINAL rate (issue #109, generalizing issue #98's period-level
    marginal-tier pricing to segment level) -- the tier(s) the heating slice
    actually sits in within EACH Gas Service segment, plus the flat Gas
    Energy Charge and Public Purpose Programs/State Regulatory Fee rate each
    of THEIR OWN segments charges every therm -- rather than a period-wide
    blended average $/therm for any of the three charge types.

    HOW A PERIOD IS PRICED. (1) The period's capped heating is placed inside
    the statement's billed therms after the floor (ALLOCATION_RULE,
    allocated_heating_days()). (2) The saving is the difference between the
    period as billed and the period with those therms off its read; each
    state's read is prorated to the rate segments by day count for every
    per-therm charge (COUNTERFACTUAL_READ_RULE, period_gas_charges()). The
    day a therm was burned decides how many heating therms a period carries
    and where the replacement electricity lands; it does not decide which rate
    segment the therm is priced in, because the statement prorates one read.
    Where a paragraph below describes placing therms on a segment by the days
    they were burned, that describes the capacity cap, not the price.

    HISTORY (why this exists, Codex adversarial review, issue #1 then #98,
    several passes). Two real gas bill PDFs for this household's own
    GR-Residential rate were read directly (sdge_gas_2025-07-30.pdf, a
    low-usage summer statement; sdge_gas_2025-12-30.pdf, a 61-therm winter
    statement) to see what a gas bill actually contains: FOUR separate
    charges. "Gas Service" is the two-tier baseline/nonbaseline rate
    (baseline_rate/nonbaseline_rate); a SEPARATE "Gas Energy Charge" line
    prices EVERY therm (baseline and nonbaseline alike) at a third, flat,
    untiered rate (~$0.50/therm on the December statement); "Public Purpose
    Programs" and a "State Regulatory Fee" add a further, similarly flat,
    untiered other_fees_rate (~$0.12-0.16/therm across this corpus). Pricing
    heating therms at nonbaseline_rate ALONE would OMIT the Gas Energy
    Charge and the other two fees entirely (issue #98, pass 1: a first
    version did exactly this and omitted a real, quantified ~$23/yr).
    parse_bills.py extracts baseline_allowance_therms and day-weighted-
    blended per-period rates into data/bill_periods_gas.csv, plus full
    per-segment detail (each charge type's own chronological rate segments,
    with their own day or therm counts and their own rates) into
    data/bill_gas_detail.csv.

    Issue #98 priced every therm at bill_periods_gas.csv's PERIOD-LEVEL
    blend, even though EVERY charge type can split into segments with
    different rates within one period (a mid-cycle rate change, independent
    of the heating attribution's own day-level HDD weighting) --
    quantified as small (issue #98's own closing note, then issue #109's own
    body): a Gas Service tier-boundary channel affecting 3 of the 25 real
    periods, and a Gas Energy Charge flat-rate-averaging channel affecting
    all 9 real heating periods (counts of the 25-statement corpus examined
    then, not of the current one), together bounded well under the $23/yr the
    other-fees fix above had already closed. This function now allocates the
    heating slice AND the non-heating floor to each charge type's OWN
    chronological segments first (day-range boundaries for Gas Service/Gas
    Energy Charge, straight from bill_gas_detail.csv's own segment_days;
    Public Purpose Programs/State Regulatory Fee borrows Gas Energy
    Charge's or Gas Service's day ranges when their segment counts match,
    the only case this real corpus ever produces -- see
    _other_fees_day_ranges()), then prices each segment's own attributed
    heating therms at that segment's own rate (tiered for Gas Service, flat
    for Gas Energy Charge/other_fees) as the difference between two priced
    states of the period (period_gas_charges()). _gas_service_segment_tier_
    cost() and _flat_segment_cost() state the same saving as a marginal slice
    and are the independent form all_electric_endgame.py checks the state
    differences against. A period
    whose charge types never split still resolves to exactly one segment
    each, covering the whole period -- algebraically identical to the old
    period-level computation, not a separate code path that could drift
    from it.

    ROUND 2 (issue #109, adversarial re-review): the first version of this
    fix allocated the heating slice across segments by day-level HDD share,
    but still capped the PERIOD's total heating attribution once, at the
    period level (`therms - floor_per_day * period_days`), before doing
    that allocation -- so a period whose heating HDD concentrates almost
    entirely in one segment could still borrow spare capacity from a
    DIFFERENT segment that had no heating demand to justify it (this
    household's real 2026-03-31 period does exactly this: a 2-day segment
    with zero HDD, a 27-day segment with all of it). The issue's own text
    asks for the floor to be reserved "at the SEGMENT level for every
    charge type", not just the pricing -- this was a real gap against that
    text, not merely an interpretation choice. Fixed (in that round) by
    reserving the floor once per multi-day CELL of the finest partition
    every day-based charge type's own segments agreed on.

    ROUND 3 (issue #109, two independent Codex adversarial-review passes;
    closes issue #118): round 2's cell was still often several real days
    wide (whichever charge type split least often set the cell width), so
    a cold day inside one cell could still silently borrow a warm day's
    unused capacity WITHIN that same cell -- the identical bug one
    granularity level down. Quantified before fixing, not assumed: round
    2's cell-level cap credited 166.15 heating-therms/yr on the real
    archive; the true day-level cap credits 146.78, a 19.37-therm (13%)
    overstatement, reproduced independently by two Codex passes and by
    hand. Fixed by reserving the floor (and capping heating demand against
    it) once per REAL CALENDAR DAY (_capacity_capped_days()) -- the finest
    granularity this model's own day-proportional-usage proxy can support,
    since `heating_capable_per_day` is already a single constant for the
    whole period under that proxy (a period's printed total therms divided
    evenly across its own real days), so per-day capping needs no merged
    multi-charge-type partition at all: every charge type's own segments
    are sums of one or more of the SAME real days by construction,
    so they always sum back to the SAME
    period total regardless of which charge type's segmentation produced
    them -- there is no risk of Gas Service crediting a different total
    than Gas Energy Charge for the same period. Each round's cap can only
    shrink `heating_therms_attributed` relative to the previous, coarser
    round's (never grow it: a finer partition's own total capacity always
    sums to the coarser partition's, and summing a per-partition-cell
    minimum can never exceed the minimum of the sums), and that SAME
    shrunk total is what downstream reconciliation (build()) and the
    electric heat-pump load sizing use -- displaced heating therms are not
    reallocated to a different, non-heating-demand day; the model's belief
    about how much heating this period actually delivered legitimately
    shrinks, which is the whole point of reserving the floor per real day
    rather than once per period or once per multi-day segment.

    ROUND 4 (issue #109, plain Codex `review` pass, not adversarial-review):
    round 3's own per-day ceiling (`heating_capable_per_day`) was itself
    still a fabricated uniform proxy -- the period's printed total therms
    divided evenly across its own real days -- even though this module
    already loads REAL per-day meter readings elsewhere (load_gas_daily(),
    the Green Button daily export) for the HDD regression. Fixed by pricing
    each real day's own capacity from ITS OWN real metered therms wherever
    gas.csv covers that day (`max(0, real_day_therms - floor_per_day)`),
    using the day-proportional proxy only for zero-demand days without a
    reading, or for test fixtures without daily gas data. This household's
    real gas.csv (2025-07-25 through 2026-07-24) covers every day with
    nonzero heating demand, not every whole billing period with nonzero
    HDD. The 2026-07-30 statement extends through 2026-07-28 and records
    0.2 HDD, but its capacity-capped heating contribution is zero. A missing
    daily gas reading with positive demand still fails closed; the real
    archive does not use a proxy for such a day. Real metered
    days' own totals don't exactly reproduce their period's own printed
    bill total (ordinary meter-read-date-vs-billing-date noise -- across
    every fully-gas.csv-covered period in this household's real corpus, the
    gap ranges from 0.01 therms up to 1.83 (2026-03-02: billed 58.0,
    real daily readings sum to 59.83) and 1.39 (2025-11-28: billed 34.0,
    real sum 32.61) -- not uniformly small) -- used as-is per day, not
    rescaled to match the bill, since it's each day's own reading, not the
    bill's total, that determines that day's own capacity.
    `reconciled_heating_therms_yr` moves from 146.79 (round 3's
    day-proportional proxy) to 145.19 (round 4's real daily data) -- a
    smaller shift than round 3's own correction, as expected once the
    finest defensible granularity (a real day) is reached and the only
    remaining question is which number describes that same day, not how
    many further days to split it into.

    SEGMENT TOTALS AND ALLOWANCES. bill_gas_detail.csv does not carry a Gas
    Service or Gas Energy Charge segment's billed therm count, so each
    segment's total therms and its share of the printed
    baseline_allowance_therms are both the day-count share of the period's
    printed figure (SEGMENT_TOTAL_SERIES; see the note above
    _segment_billed_therms() for the statement evidence). The saving is
    priced as the difference between two states of the period on that one
    series, by period_gas_charges(): the period as billed and the period with
    the capped heating therms removed. The daily meter readings set each
    day's heating capacity only; they are not a second series of segment
    totals.

    `rate_override` (issue #321, finding 10): None prices every segment at
    its own printed rates (the published, historical-statement basis). A dict
    with baseline_rate / nonbaseline_rate / energy_rate / other_fees_rate
    re-prices the SAME therms -- same periods, same capped days, same tier
    position within each segment -- at that one set of rates instead; see
    matched_gas_rate_basis().

    Returns (rows, total_savings, total_allocated_heat, day_heat_therms).
    `day_heat_therms` (issue #119) is {date: capacity-capped heating therms}
    for every real calendar day of every real billing period this function
    processed -- the exact per-day shape it already computed via
    _capacity_capped_days() above to price each period, now also handed back
    so build_hp_load_series() can place electric load using this SAME capped
    shape instead of independently re-deriving an uncapped hdd_by_day
    proportion (see that function's own docstring for why the two can
    disagree, and why that disagreement matters for TOU-sensitive electric
    costing even when the ANNUAL totals reconcile).
    """
    periods = pd.read_csv(GAS_PERIODS_CSV)
    periods["statement_date"] = pd.to_datetime(periods["statement_date"]).dt.date
    gas_detail = load_gas_detail()
    hdd_by_day = iso["hdd_by_day"]
    total_hdd = iso["total_hdd"]
    ann_heat = iso["annual_heating_therms"]
    # iso["gas_daily"] is absent for a unit test's hand-built iso that
    # deliberately has no real daily gas data (see _capacity_capped_days());
    # always populated in a real run, since isolate_heating_therms() loads it.

    # Each period's own REAL service dates come straight from the CSV's own
    # "period" column ("Mon DD, YYYY - Mon DD, YYYY", the exact range SDG&E
    # itself prints on the statement) -- NOT reconstructed from adjacent
    # statement_dates. Codex adversarial review, issue #1, pass 3: an
    # earlier version of this function assumed "period" was unparseable
    # prose and rebuilt each period as (previous statement_date, this one],
    # which can be off by several real days from the printed range (the
    # 2025-11-28 statement's own printed period is Oct 28-Nov 25; the
    # reconstruction gave approximately Oct 30-Nov 28) -- shifting which
    # calendar days' HDD gets attributed to which period, and to which
    # period's own realized $/therm rate.
    periods[["period_start", "period_end"]] = periods["period"].str.split(
        " - ", expand=True).apply(lambda c: pd.to_datetime(c, format="%b %d, %Y").dt.date)
    periods = periods.sort_values("period_start").reset_index(drop=True)
    for i in range(1, len(periods)):
        prev_end = periods.loc[i - 1, "period_end"]
        this_start = periods.loc[i, "period_start"]
        gap = (this_start - prev_end).days
        if gap != 1:
            raise SystemExit(
                f"heat_pump_conversion.py: gas billing periods are not "
                f"contiguous -- {periods.loc[i - 1, 'statement_date']}'s period "
                f"ends {prev_end}, but {periods.loc[i, 'statement_date']}'s "
                f"period starts {this_start} ({gap - 1} day gap, or an "
                "overlap if negative) -- a real coverage gap changes which "
                "days' HDD gets attributed to which period's own rate")
    rows = []
    total_savings = 0.0
    total_allocated_heat = 0.0
    # Issue #119: every real day's own capacity-capped heating therms
    # (_capacity_capped_days()'s own output for each period, flattened across
    # every period into one dict) -- the SAME per-day shape this function
    # already computes and prices below, now also handed back so
    # build_hp_load_series() can place electric load using it instead of
    # independently re-deriving an uncapped day_hdd/total_hdd proportion (see
    # that function's own docstring for why the two shapes can disagree).
    # Periods are already checked contiguous/non-overlapping above, so each
    # real calendar day is written here exactly once.
    day_heat_therms = {}
    for i, row in periods.iterrows():
        start, end = row["period_start"], row["period_end"]
        context = f"{row['statement_date']} [{row['period']}]"
        period_hdd = hdd_by_day[(hdd_by_day.index >= start) & (hdd_by_day.index <= end)].sum()
        heat_share = ann_heat * (period_hdd / total_hdd) if total_hdd > 0 else 0.0
        therms = row["therms"]

        detail = gas_detail.get(str(row["statement_date"]))
        if not detail or not all(ct in detail for ct in
                                 ("gas_service", "gas_energy", "other_fees")):
            raise SystemExit(
                f"heat_pump_conversion.py: {context} is missing one or more "
                f"of gas_service/gas_energy/other_fees in bill_gas_detail.csv "
                f"-- every real period must have all three (parse_bills.py "
                f"prints one segment even when a charge type never splits).")
        # rate_override (issue #321): the matched-basis run prices the SAME
        # segments' own therms at one stated set of rates. Only the four rate
        # columns are replaced; None leaves every segment exactly as printed.
        gs_segs = _apply_rate_override(detail["gas_service"], rate_override,
                                       ("baseline_rate", "nonbaseline_rate"))
        ge_segs = _apply_rate_override(detail["gas_energy"], rate_override, ("energy_rate",))
        of_segs = _apply_rate_override(detail["other_fees"], rate_override,
                                       ("other_fees_rate",))

        # The non-heating floor (water heating, cooking) runs every day, so its
        # share of EVERY REAL DAY is reserved, against that day's own metered
        # therms where gas.csv has them, before heating is capped -- once per
        # calendar day (_capacity_capped_days()), never once per period or per
        # multi-day segment, so a cold day cannot borrow a warm day's unused
        # capacity. The period's capped heating is then placed inside the
        # statement's BILLED therms after the floor (ALLOCATION_RULE): the
        # daily readings do not sum to the billed read, and a period cannot
        # give up more gas than it was billed.
        capped_days, allocation = allocated_heating_days(start, end, therms, iso, context)
        heating_therms_attributed = sum(h for _, h in capped_days)
        for cd, ch in capped_days:
            assert cd not in day_heat_therms, (
                f"heat_pump_conversion.py: {context} re-wrote {cd}'s capped "
                "heating therms -- billing periods should have been checked "
                "contiguous/non-overlapping above")
            day_heat_therms[cd] = ch

        # The saving is the difference between two directly priced states of
        # this period on SEGMENT_TOTAL_SERIES: as billed, and with the
        # allocated heating therms taken off the period's read, which is then
        # prorated across the rate segments by days (period_gas_charges()).
        state = (start, end, therms, row["baseline_allowance_therms"],
                 gs_segs, ge_segs, of_segs)
        savings = period_gas_saving(state, [], capped_days, context)
        all_in_rate = (savings / heating_therms_attributed
                       if heating_therms_attributed > 0 else 0.0)
        total_savings += savings
        total_allocated_heat += heat_share
        rows.append({
            "statement_date": str(row["statement_date"]),
            "therms": float(therms),
            "period_hdd": round(float(period_hdd), 1),
            "heating_therms_attributed": round(float(heating_therms_attributed), 2),
            "heating_therms_clipped_to_billed": round(
                float(allocation["heating_clipped_therms"]), 2),
            "floor_therms_reserved": round(float(allocation["floor_therms"]), 2),
            "realized_rate_usd_per_therm": round(float(all_in_rate), 4),
            "gas_savings_usd": round(float(savings), 2),
        })
    return rows, round(total_savings, 2), round(total_allocated_heat), day_heat_therms


def build_hp_load_series(d, iso, cop):
    """Three added-Consumption Series (index-aligned to d), one per
    distribution scenario, each summing to the SAME total heating kWh
    (energy conservation, CLAUDE.md section 1b) but placed in different
    intervals:

      uniform    -- ILLUSTRATIVE MIDPOINT, not a privileged central estimate.
                    Each heating day's own kWh (from that day's own HDD
                    share) spreads evenly across that day's own real
                    intervals -- a real, specific operational assumption
                    (uniform-in-time), not the absence of one.
      on_peak    -- ILLUSTRATIVE high-cost lean: every kWh spread evenly
                    across that day's on-peak (4-9pm) intervals only.
      off_peak   -- ILLUSTRATIVE low-cost lean: every kWh spread evenly
                    across that day's SUPER-OFF-PEAK intervals only
                    (rates.period()'s "sop" code) -- the genuinely cheapest
                    tariff period, not "not on-peak" (Codex adversarial
                    review, issue #1, pass 3: EV-TOU-5 has THREE tiers, not
                    two; a load spread across off-peak AND super-off-peak
                    together is not the cheap lean, since super-off-peak
                    alone prices lower than off-peak). Physically plausible
                    too: weekday super-off-peak runs before 6am and
                    10am-2pm -- exactly the overnight/pre-dawn window
                    ASHRAE's own pickup-load convention (cited in this
                    module's own docstring) says heating demand
                    concentrates in.

    Neither on_peak nor off_peak is a computed cost extremum: each spreads
    evenly across every interval of its own TOU window rather than solving
    for the single cheapest or costliest interval placement, so a real
    schedule concentrated into one specific interval within that window
    could in principle land outside this bracket in either direction
    (Codex review, issue #1, pass 3). These are illustrative
    TOU-concentrated distributions, not proven upper/lower bounds.

    A day with zero intervals of the required kind (on_peak/super-off-peak)
    falls back to uniform for that day alone, logged, never silently dropped
    -- weekend days can plausibly need this (rates.period() gives a weekend
    day sop only before 2pm, off afterward, so a mask CAN come up empty).

    Each heating day's own kWh (issue #119) comes from
    `iso["capped_heat_by_day"]` when the caller supplies it -- the SAME
    capacity-capped per-day shape gas_savings_by_period() actually priced
    (build() threads its `day_heat_therms` return value through under this
    key) -- rather than an independently-derived day_hdd/total_hdd
    proportion of the (already capped/reconciled) annual total. The two
    shapes can disagree on WHICH specific days carry the heat even when
    their annual totals match exactly: a day where the non-heating floor
    consumed most of that day's own real billed usage has little capacity
    left for heating regardless of how much HDD it had, and the raw
    proportion has no way to know that. Since electric cost is TOU/interval-
    sensitive, crediting a day with more (or less) heating load than it
    actually delivered can misplace kWh into a different-priced interval
    even while the annual dollars still reconcile.

    `capped_heat_by_day` is None for a caller (or a hand-built test `iso`)
    that never populated it -- falls back unchanged to the day_hdd/total_hdd
    proportion, matching this function's pre-#119 behavior exactly.
    """
    hdd_by_day = iso["hdd_by_day"]
    total_hdd = iso["total_hdd"]
    capped_heat_by_day = iso.get("capped_heat_by_day")
    ann_heat_kwh = iso["annual_heating_therms"] * KWH_PER_THERM * FURNACE_AFUE / cop
    kwh_per_therm = KWH_PER_THERM * FURNACE_AFUE / cop

    dates = d["dt"].dt.date
    out = {"uniform": pd.Series(0.0, index=d.index),
           "on_peak": pd.Series(0.0, index=d.index),
           "off_peak": pd.Series(0.0, index=d.index)}
    fallback_days = {"on_peak": 0, "off_peak": 0}
    for day, day_hdd in hdd_by_day.items():
        if day_hdd <= 0 or total_hdd <= 0:
            continue
        if capped_heat_by_day is not None:
            day_kwh = capped_heat_by_day.get(day, 0.0) * kwh_per_therm
        else:
            day_kwh = ann_heat_kwh * (day_hdd / total_hdd)
        mask = dates == day
        n = int(mask.sum())
        if n == 0:
            continue   # day not covered by the electric window at all
        out["uniform"].loc[mask] += day_kwh / n

        on_mask = mask & (d["p"] == "on")
        n_on = int(on_mask.sum())
        if n_on > 0:
            out["on_peak"].loc[on_mask] += day_kwh / n_on
        else:
            out["on_peak"].loc[mask] += day_kwh / n
            fallback_days["on_peak"] += 1

        sop_mask = mask & (d["p"] == "sop")
        n_sop = int(sop_mask.sum())
        if n_sop > 0:
            out["off_peak"].loc[sop_mask] += day_kwh / n_sop
        else:
            out["off_peak"].loc[mask] += day_kwh / n
            fallback_days["off_peak"] += 1

    return out, ann_heat_kwh, fallback_days


def electric_cost_scenarios(d, iso):
    """{cop_key: {dist_key: annual electric cost increase usd}}, every kWh
    total verified to conserve against ann_heat_kwh before being trusted.

    Added load consumes available exports first, then raises imports. This
    retains the physical flow convention used by the storage models. Both
    this allocation and adding the same load directly to Consumption produce
    the same signed interval net, so the corrected NEM bill is identical.
    Export absorption remains a modeled interval allocation, not evidence of
    subinterval timing or instantaneous simultaneous flow.
    """
    base_bill = R.bill_nem(d, imp="Consumption", exp="Generation")
    out = {}
    for cop_key, cop in COP_SCENARIOS.items():
        added, ann_heat_kwh, fallback_days = build_hp_load_series(d, iso, cop)
        scen = {}
        for dist_key, series in added.items():
            total_added = float(series.sum())
            if ann_heat_kwh > 0 and abs(total_added - ann_heat_kwh) / ann_heat_kwh > 0.001:
                raise SystemExit(
                    f"heat_pump_conversion.py: {cop_key}/{dist_key} added "
                    f"{total_added:.1f} kWh, not the {ann_heat_kwh:.1f} kWh "
                    "the heating load requires -- energy is not conserved")
            absorbed = pd.concat([d["Generation"], series], axis=1).min(axis=1)
            remainder = series - absorbed
            f = d.copy()
            f["Generation"] = d["Generation"] - absorbed
            f["Consumption"] = d["Consumption"] + remainder
            # the netting step must not change total delivered energy: every
            # added kWh is now EITHER absorbed solar (Generation reduced) OR
            # new import (Consumption increased), never both, never lost
            assert abs(float(absorbed.sum() + remainder.sum()) - total_added) < 0.01, (
                cop_key, dist_key, "solar-netting step lost or duplicated energy")
            new_bill = R.bill_nem(f, imp="Consumption", exp="Generation")
            scen[dist_key] = {
                "added_kwh": round(total_added),
                "solar_absorbed_kwh": round(float(absorbed.sum())),
                "electric_cost_increase_usd": round(new_bill - base_bill, 2),
            }
        out[cop_key] = scen
        out[cop_key]["_fallback_days"] = fallback_days
    return out, round(base_bill, 2)


def payback_and_npv(annual_net_savings, install_cost, discount_rates, years):
    if annual_net_savings <= 0:
        return {"payback_years": None,
                "note": "no positive annual savings on this basis -- no payback"}
    payback = install_cost / annual_net_savings
    npv = {}
    for r in discount_rates:
        pv = sum(annual_net_savings / ((1 + r) ** y) for y in range(1, years + 1))
        npv[f"{int(r * 100)}pct"] = round(pv - install_cost)
    return {"payback_years": round(payback, 1), "npv": npv}


def matched_basis_paybacks(published_paybacks, matched_gas_savings_annual,
                           install_standalone, install_marginal, discount_rates, years):
    """Per-COP paybacks with gas at the matched basis and the electric cost
    increase taken unchanged from `published_paybacks` (it is already on the
    June 2026 basis). Each entry also carries the published net saving and
    whether its SIGN differs, so a reader sees directly whether a near-zero
    published result survives the change of gas vintage (issue #321)."""
    out = {}
    for cop_key, pub in published_paybacks.items():
        electric_increase = pub["annual_electric_cost_increase_usd"]
        net = matched_gas_savings_annual - electric_increase
        pub_net = pub["annual_net_savings_usd"]
        out[cop_key] = {
            "annual_gas_savings_usd": matched_gas_savings_annual,
            "annual_electric_cost_increase_usd": electric_increase,
            "annual_net_savings_usd": round(net, 2),
            "standalone": payback_and_npv(net, install_standalone, discount_rates, years),
            "marginal_over_ac_replacement": payback_and_npv(
                net, install_marginal, discount_rates, years),
            "published_basis_annual_net_savings_usd": pub_net,
            "net_savings_change_vs_published_basis_usd": round(round(net, 2) - pub_net, 2),
            "net_savings_sign_changes_vs_published_basis": bool(
                (round(net, 2) > 0) != (pub_net > 0)),
        }
    return out


SCHEDULE_CASES = ("uniform", "on_peak", "off_peak")
SCHEDULE_CASE_LABELS = {
    "uniform": "each heating day's kWh spread evenly across that day",
    "on_peak": "each heating day's kWh in that day's on-peak intervals",
    "off_peak": "each heating day's kWh in that day's super-off-peak intervals",
}
COST_BASES = {"standalone": "standalone_usd",
              "marginal_over_ac_replacement": "marginal_over_ac_replacement_usd"}


def schedule_case_paybacks(gas_savings_annual, electric, install_costs, discount_rates,
                           years):
    """Simple payback and NPV for EVERY published heating schedule case, per
    COP and per cost basis, and the shortest payback over all of them.

    `electric` is electric_cost_scenarios()'s result; `install_costs` is
    {cost basis: dollars}. A case whose net saving is not positive has no
    payback and says so. A case with a positive net saving must carry a
    payback: anything else fails closed, so a sentence about "the shortest
    payback" can never be derived from a subset of the cases.

    `within_useful_life` compares the unrounded payback with `years`, the
    study's useful life for the equipment."""
    cases, flat = {}, {basis: [] for basis in install_costs}
    for cop_key, by_schedule in electric.items():
        cases[cop_key] = {}
        for schedule in SCHEDULE_CASES:
            if schedule not in by_schedule:
                raise SystemExit(
                    f"heat_pump_conversion.py: {cop_key} has no {schedule} "
                    "schedule case; every published case needs a payback record")
            increase = by_schedule[schedule]["electric_cost_increase_usd"]
            net = round(gas_savings_annual - increase, 2)
            entry = {"schedule": SCHEDULE_CASE_LABELS[schedule],
                     "annual_gas_savings_usd": gas_savings_annual,
                     "annual_electric_cost_increase_usd": increase,
                     "annual_net_savings_usd": net}
            for basis, cost in install_costs.items():
                pb = payback_and_npv(net, cost, discount_rates, years)
                if net > 0 and pb.get("payback_years") is None:
                    raise SystemExit(
                        f"heat_pump_conversion.py: {cop_key}/{schedule}/{basis} "
                        f"saves ${net}/yr but carries no payback")
                within = bool(net > 0 and cost / net <= years)
                entry[basis] = {**pb, "status": "payback" if net > 0 else "no_payback",
                                "within_useful_life": within}
                flat[basis].append((cop_key, schedule, net, cost, pb.get("payback_years"),
                                    within))
            cases[cop_key][schedule] = entry
    shortest = {}
    for basis, rows in flat.items():
        paying = [r for r in rows if r[2] > 0]
        record = {
            "install_cost_usd": install_costs[basis],
            "useful_life_years": years,
            "cases_published": len(rows),
            "cases_with_no_payback": [
                {"cop": r[0], "schedule": r[1], "annual_net_savings_usd": r[2]}
                for r in rows if r[2] <= 0],
            "cases_within_useful_life": [
                {"cop": r[0], "schedule": r[1], "annual_net_savings_usd": r[2],
                 "payback_years": r[4]} for r in rows if r[5]],
        }
        if paying:
            best = min(paying, key=lambda r: r[3] / r[2])
            record.update({"status": "payback", "cop": best[0], "schedule": best[1],
                           "annual_net_savings_usd": best[2], "payback_years": best[4],
                           "within_useful_life": best[5]})
        else:
            record.update({"status": "no_payback", "payback_years": None,
                           "within_useful_life": False})
        uniform = [r for r in rows if r[1] == "uniform" and r[2] > 0]
        if uniform:
            best_uniform = min(uniform, key=lambda r: r[3] / r[2])
            record["shortest_uniform_schedule"] = {
                "cop": best_uniform[0], "annual_net_savings_usd": best_uniform[2],
                "payback_years": best_uniform[4], "within_useful_life": best_uniform[5]}
        else:
            record["shortest_uniform_schedule"] = {
                "status": "no_payback", "payback_years": None, "within_useful_life": False}
        shortest[basis] = record
    return {"cases": cases, "shortest": shortest}


def sensitivity_table(iso, electric, gas_realized_rate_avg, gas_rows):
    """COP x install-cost x gas-price grid, each row a real payback/NPV, all
    on the PRIMARY (uniform) electric-distribution basis -- the on/off-peak
    bracket sensitivity is reported separately, alongside, not multiplied
    into this table (a 3x3x3x3 grid would bury the reader in scenarios no
    one asked to compare at once).

    low/central/high gas prices all share the SAME basis -- the TRUE
    MARGINAL-TIER realized rate gas_savings_by_period() actually bills a
    heating period's slice at (gas_savings_usd / heating_therms_attributed,
    the same per-period `realized_rate_usd_per_therm` figure in
    data/heat_pump_conversion.json's own gas_savings_by_period array),
    never a mix of that true-marginal rate and the period's blended
    average (issue #98, Codex adversarial review round 1: an earlier
    version of this function paired a true-marginal `central` against
    low/high still drawn from the retired total_gas_service/therms blended
    figure -- two different quantities, silently no longer sharing a basis
    once gas_savings_by_period() stopped using the blended average itself.
    Before that: Codex adversarial review, issue #1, pass 1, caught the
    same class of bug in the PRIOR design -- an earlier version compared a
    single-tier rate's low/high against an all-in blended-rate central,
    which could and did invert the ordering -- and a still-earlier attempt
    at using the nonbaseline tier rate alone turned out to OMIT two real
    charge components entirely, see gas_savings_by_period()'s own
    docstring). low/high come from the observed range of that SAME
    per-period true-marginal rate across this household's own real heating
    periods (periods with zero heating_therms_attributed have no realized
    rate to observe and are excluded, not treated as a zero price)."""
    per_period_rate = pd.Series([r["realized_rate_usd_per_therm"] for r in gas_rows
                                 if r["heating_therms_attributed"] > 0])
    gas_price_lo, gas_price_hi = float(per_period_rate.min()), float(per_period_rate.max())
    assert gas_price_lo <= gas_realized_rate_avg <= gas_price_hi, (
        "sensitivity_table: low/central/high gas prices are not monotonically "
        f"ordered ({gas_price_lo}, {gas_realized_rate_avg}, {gas_price_hi}) -- "
        "they no longer share the same rate basis")
    gas_prices = {"low": gas_price_lo, "central": gas_realized_rate_avg, "high": gas_price_hi}

    rows = []
    for cop_key in COP_SCENARIOS:
        electric_increase = electric[cop_key]["uniform"]["electric_cost_increase_usd"]
        ann_heat_kwh = electric[cop_key]["uniform"]["added_kwh"]
        for cost_key, cost in zip(("low", "central", "high"), INSTALL_COST_SENSITIVITY_USD):
            for price_key, price in gas_prices.items():
                gas_savings = iso["annual_heating_therms"] * price
                net_savings = gas_savings - electric_increase
                pb = payback_and_npv(net_savings, cost, DISCOUNT_RATES, NPV_HORIZON_YEARS)
                rows.append({
                    "cop": cop_key, "install_cost": cost_key,
                    "gas_price": price_key,
                    "install_cost_usd": cost,
                    "gas_price_usd_per_therm": round(price, 4),
                    "annual_heating_kwh": ann_heat_kwh,
                    "gas_savings_usd": round(gas_savings, 2),
                    "electric_cost_increase_usd": electric_increase,
                    "annual_net_savings_usd": round(net_savings, 2),
                    "payback_years": pb["payback_years"],
                })
    return rows


def build():
    if not HAS_GAS:
        return not_applicable_artifact()

    d = BR.load()
    iso = isolate_heating_therms()
    gas_rows, gas_savings_annual, allocated_heat_therms, day_heat_therms = gas_savings_by_period(iso)
    if abs(allocated_heat_therms - iso["annual_heating_therms"]) > 2:
        raise SystemExit(
            "heat_pump_conversion.py: gas savings allocated across billing "
            f"periods ({allocated_heat_therms} therms) disagrees with the "
            f"annual heating estimate ({iso['annual_heating_therms']} therms) "
            "by more than 2 therms -- the period date-range reconstruction "
            "or the HDD allocation has a bug")
    gas_realized_rate_avg = sum(r["gas_savings_usd"] for r in gas_rows) / \
        sum(r["heating_therms_attributed"] for r in gas_rows if r["heating_therms_attributed"] > 0)

    # Codex review, issue #1, pass 3 (P1): the raw HDD-regression estimate
    # (iso["annual_heating_therms"]) is an unconstrained annual extrapolation;
    # once each period's own non-heating floor is reserved (above), not all
    # of it can actually be attributed to a specific billed period without
    # exceeding what that period billed. Sizing the heat pump's electric
    # load on the raw (larger) figure while crediting gas savings on the
    # capped (smaller) figure silently modeled and paid for two different
    # amounts of heat. Reconcile: the heat pump only has to replace, and
    # only earns credit for, the therms this analysis can actually attribute
    # to a real billed period -- so both sides use the SAME reconciled total.
    reconciled_heat_therms = round(
        sum(r["heating_therms_attributed"] for r in gas_rows), 2)
    # day_heat_therms and reconciled_heat_therms both derive from the SAME
    # per-period capped_days values (not independently re-derived), so they
    # cannot structurally diverge -- but they ARE rounded in a different
    # ORDER (reconciled_heat_therms sums each period's own already-rounded
    # heating_therms_attributed; day_heat_therms sums every real day's own
    # unrounded value). That alone produces a real, expected residual of up
    # to 0.005 therms PER PERIOD even with zero bug. A fixed 0.01 tolerance
    # passed on this household's then-25-period archive only by ~1e-14 of
    # float luck (145.19 vs 145.18369...155904486, rounding to a diff of
    # 0.009999999999990905) -- caught by adversarial review, since the next
    # billing period added, or a rate change moving one period's attribution
    # across a rounding boundary, could tip the same real residual to the
    # other side of a fixed constant and halt the pipeline on a period-
    # boundary-bug message describing a bug that doesn't exist. Size the
    # tolerance to the rounding-order bound instead so it stays honest as
    # the period count changes, while a genuine dropped/duplicated day (an
    # order of magnitude larger than a few cents) still fails closed.
    day_sum_tolerance = 0.005 * len(gas_rows) + 1e-6
    assert abs(sum(day_heat_therms.values()) - reconciled_heat_therms) < day_sum_tolerance, (
        "heat_pump_conversion.py: day_heat_therms sums to "
        f"{sum(day_heat_therms.values())}, not reconciled_heat_therms "
        f"({reconciled_heat_therms}, tolerance {day_sum_tolerance:.4f}) -- "
        "the per-day and per-period capped heat totals have diverged by "
        "more than rounding-order noise can explain")
    # issue #119: hand the SAME capped per-day shape to build_hp_load_series()
    # (via electric_cost_scenarios()) so it places heating kWh using the
    # shape gas_savings_by_period() actually priced, not an independently
    # re-derived uncapped hdd_by_day proportion of this (already capped)
    # reconciled total.
    iso_reconciled = {**iso, "annual_heating_therms": reconciled_heat_therms,
                      "capped_heat_by_day": day_heat_therms}

    electric, baseline_bill_usd = electric_cost_scenarios(d, iso_reconciled)

    paybacks = {}
    for cop_key in COP_SCENARIOS:
        electric_increase = electric[cop_key]["uniform"]["electric_cost_increase_usd"]
        net_savings = gas_savings_annual - electric_increase
        paybacks[cop_key] = {
            "annual_gas_savings_usd": gas_savings_annual,
            "annual_electric_cost_increase_usd": electric_increase,
            "annual_net_savings_usd": round(net_savings, 2),
            "standalone": payback_and_npv(
                net_savings, INSTALL_COST_STANDALONE_USD, DISCOUNT_RATES, NPV_HORIZON_YEARS),
            "marginal_over_ac_replacement": payback_and_npv(
                net_savings, INSTALL_COST_MARGINAL_USD, DISCOUNT_RATES, NPV_HORIZON_YEARS),
        }

    install_costs = {"standalone": INSTALL_COST_STANDALONE_USD,
                     "marginal_over_ac_replacement": INSTALL_COST_MARGINAL_USD}
    scenario_electric = {cop_key: {k: v for k, v in electric[cop_key].items()
                                   if not k.startswith("_")} for cop_key in COP_SCENARIOS}
    schedule_cases = schedule_case_paybacks(
        gas_savings_annual, scenario_electric, install_costs, DISCOUNT_RATES,
        NPV_HORIZON_YEARS)
    for cop_key in COP_SCENARIOS:
        uniform_case = schedule_cases["cases"][cop_key]["uniform"]
        for basis in install_costs:
            if uniform_case[basis].get("payback_years") != paybacks[cop_key][basis][
                    "payback_years"]:
                raise SystemExit(
                    f"heat_pump_conversion.py: {cop_key} uniform-schedule {basis} "
                    "payback differs between payback and payback_by_schedule_case")

    # Issue #321 finding 10: the SAME therms and the SAME electric re-bill,
    # with gas re-priced at one June 2026 set of rates so both fuels share a
    # vintage. Added ALONGSIDE the published figures above, which are unchanged.
    matched = matched_gas_rate_basis()
    matched_figures = {}
    if matched["status"] == MATCHED_STATUS_AVAILABLE:
        matched_rows, matched_gas_savings_annual, _, matched_day_heat = gas_savings_by_period(
            iso, rate_override=matched["rates_usd_per_therm"])
        if matched_day_heat != day_heat_therms:
            raise SystemExit(
                "heat_pump_conversion.py: the matched-basis run attributed different "
                "heating therms than the published run -- a rate override must "
                "change prices only, never quantities (issue #321)")
        matched_figures = {
            f"gas_savings_annual_usd_{MATCHED_BASIS_NAME}": matched_gas_savings_annual,
            f"gas_realized_rate_avg_usd_per_therm_{MATCHED_BASIS_NAME}": round(
                sum(r["gas_savings_usd"] for r in matched_rows)
                / sum(r["heating_therms_attributed"] for r in matched_rows
                      if r["heating_therms_attributed"] > 0), 4),
            f"payback_{MATCHED_BASIS_NAME}": matched_basis_paybacks(
                paybacks, matched_gas_savings_annual, INSTALL_COST_STANDALONE_USD,
                INSTALL_COST_MARGINAL_USD, DISCOUNT_RATES, NPV_HORIZON_YEARS),
        }
        matched_schedule_cases = schedule_case_paybacks(
            matched_gas_savings_annual, scenario_electric, install_costs, DISCOUNT_RATES,
            NPV_HORIZON_YEARS)
        matched_figures[f"payback_by_schedule_case_{MATCHED_BASIS_NAME}"] = (
            matched_schedule_cases["cases"])
        matched_figures[
            f"shortest_payback_over_all_published_cases_{MATCHED_BASIS_NAME}"] = (
            matched_schedule_cases["shortest"])
        matched_block = {
            "status": MATCHED_STATUS_AVAILABLE,
            "keys": [f"gas_savings_annual_usd_{MATCHED_BASIS_NAME}",
                     f"gas_realized_rate_avg_usd_per_therm_{MATCHED_BASIS_NAME}",
                     f"payback_{MATCHED_BASIS_NAME}",
                     f"payback_by_schedule_case_{MATCHED_BASIS_NAME}",
                     f"shortest_payback_over_all_published_cases_{MATCHED_BASIS_NAME}"],
            "electricity": ELECTRICITY_PRICE_BASIS,
            "gas": (f"the rates in force on "
                    f"{matched['statement_selection']['electricity_rate_effective_date']}"
                    ", the electricity rate effective date: for each charge "
                    "type, the rate segment of the "
                    f"{matched['statement_selection']['statement_date']} gas "
                    "statement whose service days include that date "
                    "(data/bill_gas_detail.csv), applied to the same "
                    "heating therms, periods and tier positions as the "
                    "published result"),
            "quantity_basis": MATCHED_QUANTITY_BASIS,
            "gas_statement_selection": matched["statement_selection"],
            "gas_rates_usd_per_therm": matched["rates_usd_per_therm"],
            "gas_rate_source": "data/bill_gas_detail.csv",
            "gas_rate_source_rows": matched["source_rows"],
            "single_rate_vintage": True,
            "limitation": ("not a forecast of future winter gas prices: the "
                           "Gas Energy Charge reprices within most billing "
                           "cycles in this corpus, and this basis applies one "
                           "observed June 2026 value to therms burned mostly "
                           "in winter. Which basis better predicts a future "
                           "year is not determined; a dated winter gas tariff "
                           "on the same vintage as the electric rates would "
                           "settle it."),
        }
    else:
        matched_block = {
            **matched_basis_status_block(matched["status"], matched["reason"]),
            "gas_statement_selection": matched["statement_selection"],
        }
    price_basis = {
        "published_result": {
            "keys": ["gas_savings_annual_usd", "gas_savings_by_period",
                     "gas_realized_rate_avg_usd_per_therm", "payback",
                     "payback_by_schedule_case",
                     "shortest_payback_over_all_published_cases",
                     "sensitivity_table"],
            "electricity": ELECTRICITY_PRICE_BASIS,
            "gas": ("each historical gas statement's own printed rates, segment "
                    "by segment (data/bill_gas_detail.csv); the statements "
                    "that carry heating therms are listed in "
                    "gas_statements_with_heating_therms"),
            "gas_statements_with_heating_therms": [
                r["statement_date"] for r in gas_rows if r["heating_therms_attributed"] > 0],
            "single_rate_vintage": False,
            "note": ("the two fuels are priced at different vintages, so the "
                     "net saving is not a one-vintage projection"),
        },
        MATCHED_BASIS_NAME: matched_block,
    }

    out = {
        "applicable": True,
        "price_basis": price_basis,
        **matched_figures,
        "basis": ("furnace therms isolated two ways and cross-checked; heat "
                  "pump kWh added into real 15-minute intervals and the "
                  "whole measured year re-billed with rates.bill_nem() "
                  "(canonical NEM engine, never a lump-sum multiply); gas "
                  "savings priced at each real billing period's own "
                  "realized $/therm"),
        "isolation": {k: v for k, v in iso.items() if k not in ("hdd_by_day", "gas_daily")},
        "reconciled_heating_therms_yr": reconciled_heat_therms,
        "therm_allocation": {
            "rule": ALLOCATION_RULE,
            "heating_therms_allocated_yr": reconciled_heat_therms,
            "heating_therms_clipped_to_billed_yr": round(
                sum(r["heating_therms_clipped_to_billed"] for r in gas_rows), 2),
            "statements_with_clipped_heating": [
                {"statement_date": r["statement_date"], "billed_therms": r["therms"],
                 "floor_therms_reserved": r["floor_therms_reserved"],
                 "heating_therms_allocated": r["heating_therms_attributed"],
                 "heating_therms_clipped_to_billed": r["heating_therms_clipped_to_billed"]}
                for r in gas_rows if r["heating_therms_clipped_to_billed"] > 0],
            "replacement_electricity": (
                "the heat pump's added kWh are built from these same allocated "
                "heating therms, day by day"),
        },
        "gas_pricing": {
            "segment_total_series": SEGMENT_TOTAL_SERIES,
            "counterfactual_read_rule": COUNTERFACTUAL_READ_RULE,
        },
        "gas_savings_by_period": gas_rows,
        "gas_savings_annual_usd": gas_savings_annual,
        "gas_realized_rate_avg_usd_per_therm": round(gas_realized_rate_avg, 4),
        "baseline_electric_bill_usd": baseline_bill_usd,
        "electric_cost_by_scenario": electric,
        "cooling_side": {
            "treatment": "roughly a wash vs a like-for-like AC replacement, "
                        "not separately re-billed",
            "seer2_note": ("2026 federal minimum residential ducted "
                           "efficiency is 14.3 SEER2/11.7 EER2 (the exact "
                           "baseline the CZ7 cost-effectiveness study above "
                           "uses for its new-AC comparison, Table 8); "
                           "mid-tier units run 16-18 SEER2, high-efficiency "
                           "19-21+ SEER2. Coastal San Diego's mild summers "
                           "mean the cooling-side efficiency delta between a "
                           "heat pump's cooling mode and a same-tier "
                           "standalone AC is small and not separately "
                           "quantified here -- a secondary term."),
        },
        "install_cost": {
            "note": INSTALL_COST_NOTE,
            "standalone_usd": INSTALL_COST_STANDALONE_USD,
            "ac_only_replacement_usd": INSTALL_COST_AC_ONLY_REPLACEMENT_USD,
            "marginal_over_ac_replacement_usd": INSTALL_COST_MARGINAL_USD,
            "sensitivity_range_usd": list(INSTALL_COST_SENSITIVITY_USD),
        },
        "incentives": {
            "usd": INCENTIVE_USD,
            "verified_date": INCENTIVE_VERIFIED_DATE,
            "sources": [
                "IRS 25C credit: terminated for property placed in service "
                "after 2025-12-31 under P.L. 119-21 (One Big Beautiful Bill "
                "Act) -- irs.gov/credits-deductions/energy-efficient-home-"
                "improvement-credit",
                "TECH Clean California single-family heat-pump-HVAC "
                "reservations: closed statewide 2025-11-14 -- "
                "techcleanca.com/incentives/single-family-incentives/",
                "HEEHRA (federal IRA rebate, CA-administered via TECH): "
                "single-family rebates fully reserved statewide as of "
                "2026-02-24 -- techcleanca.com/incentives/heehrarebates/",
                "SGIP (CPUC): covers batteries and heat-pump water heaters, "
                "not space-heating HVAC; ratepayer budgets closed "
                "2025-12-31 regardless",
                "SDG&E residential electrification page: no dedicated HVAC "
                "heat-pump rebate named, only a referral to a third-party "
                "readiness program (CHERP) -- sdge.com/residential/savings-"
                "center/tips/home-electrification",
            ],
        },
        "payback": paybacks,
        "payback_by_schedule_case": schedule_cases["cases"],
        "shortest_payback_over_all_published_cases": schedule_cases["shortest"],
        "sensitivity_table": sensitivity_table(iso_reconciled, electric, gas_realized_rate_avg, gas_rows),
        "npv_horizon_years": NPV_HORIZON_YEARS,
        "discount_rates": list(DISCOUNT_RATES),
    }
    return out


def main():
    out = build()
    tmp = os.path.join(DATA, "heat_pump_conversion.json.tmp")
    with open(tmp, "w") as fh:
        json.dump(out, fh, indent=1, sort_keys=True)
    os.replace(tmp, os.path.join(DATA, "heat_pump_conversion.json"))
    print("wrote data/heat_pump_conversion.json")
    if out["applicable"]:
        c = out["payback"]["central_3.5"]
        print(f"central COP (3.5): net savings ${c['annual_net_savings_usd']}/yr, "
              f"standalone payback {c['standalone']['payback_years']} yr, "
              f"marginal-over-AC payback {c['marginal_over_ac_replacement']['payback_years']} yr")


if __name__ == "__main__":
    main()
