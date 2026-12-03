#!/usr/bin/env python3
"""Tests for all_electric_endgame.py (issue #20).

Same pattern as test_heat_pump_conversion.py: point household.PATH at a
synthetic household BEFORE importing so this file always imports cleanly,
and gate archive-dependent cases (the real measured year, the real gas
export, byte-identical regeneration) behind SkipCase rather than failing.

Run from the repo root:  ./.venv/bin/python analysis/test_all_electric_endgame.py
"""
import calendar
import datetime as dt
import glob
import json
import os
import pathlib
import sys
import tempfile

import numpy as np
import pandas as pd

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import suite_runner  # noqa: E402

import household as _hh
_HH_DIR = tempfile.TemporaryDirectory()
_hh.PATH = pathlib.Path(_HH_DIR.name) / "household.yaml"
_hh.PATH.write_text(
    "household:\n  pto_date: 2019-12-01\n  has_ev: true\n  has_gas: true\n"
    "location:\n  lat: 33.0\n"
    "solar:\n  install_invoice_usd: 30000\n  install_paid_date: 2019-12-01\n"
    "charger:\n  kw: 11.5\ncleaning_history: []\n"
    "misc:\n  miles_per_year: 12000\n  supercharge_kwh_yr: 500\n")
_hh._cache = None
# Deliberately no panel: block, and no appliance_fuels key -- this module's
# own cooking_fuel_evidence() must read ONLY the public-ok household.
# appliance_fuels field, never panel.schedule or panel.no_dryer_or_water_
# heater_circuit (both private-only, TECHNICAL.md section 11.3). An earlier
# version of the fixture carried a synthetic panel.schedule whose label text
# ('Oven', 'Range (30-2P)...') happened to coincide with this household's
# own REAL panel labels and tripped the repo's own pre-commit privacy gate
# on this test file -- removed along with the code that read it.

import rates as R                        # noqa: E402
import behavior_rebuild as br            # noqa: E402
import heat_pump_conversion as hpc       # noqa: E402
import service_headroom as sh            # noqa: E402
import all_electric_endgame as A         # noqa: E402
import parse_bills as pb                # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
USAGE_GLOB = str(ROOT / "private" / "1-raw-data" / "Electric_15_Minute_*.csv")
HOUSEHOLD_YAML = ROOT / "private" / "household.yaml"
REAL_GAS_CSV = ROOT / "private" / "1-raw-data" / "gas.csv"

CASES = []


def case(fn):
    CASES.append(fn)
    return fn


class SkipCase(Exception):
    """Raised by a case whose preconditions this checkout cannot meet."""


def _require_archive():
    files = sorted(glob.glob(USAGE_GLOB))
    if not files or not HOUSEHOLD_YAML.is_file() or not REAL_GAS_CSV.is_file():
        raise SkipCase(f"needs the private archive ({USAGE_GLOB}), "
                       f"{HOUSEHOLD_YAML} and {REAL_GAS_CSV}, which this "
                       "checkout does not have")
    br.CSV = files[0]
    return files[0]


# ---------------------------------------------------------------------------
# Synthetic gas/weather fixtures (mirrors test_heat_pump_conversion.py's own)
# ---------------------------------------------------------------------------
def _synthetic_gas_and_weather(tmp_path, floor=0.4, slope=0.15, days=365,
                               start=dt.date(2025, 1, 1)):
    dates = [start + dt.timedelta(days=i) for i in range(days)]
    rows_gas = ["Name,Test\nAddress,Test\nAccount Number,0\nDisclaimer,x\n"
               "Title,x\nResource,Gas\nMeter Number,1\nInterval UOM,Day\n"
               "Reading Start,x\nReading End,x\nTotal Duration,x\n"
               "Total Usage,x\nUOM,Therms\n"
               "Meter Number,Date,Start Time,Duration,Consumption\n"]
    rows_w = ["header\n"]
    for i, d in enumerate(dates):
        frac = abs((i - days / 2) / (days / 2))
        hdd = 30 * frac
        tf = 65 - hdd
        therms = floor + slope * hdd
        rows_gas.append(f'"1","{d.month}/{d.day}/{d.year}","6:59 AM","Day","{therms:.4f}"\n')
        rows_w.append(f"{d.isoformat()},{tf:.2f}\n")
    (tmp_path / "gas.csv").write_text("".join(rows_gas))
    (tmp_path / "weather_daily_tmean.csv").write_text("".join(rows_w))


class _GasWeatherFixture:
    def __init__(self, tmp, **kw):
        self.tmp = tmp
        self.kw = kw

    def __enter__(self):
        _synthetic_gas_and_weather(self.tmp, **self.kw)
        self._real = (hpc.GAS_CSV, hpc.WEATHER_CSV)
        hpc.GAS_CSV = str(self.tmp / "gas.csv")
        hpc.WEATHER_CSV = str(self.tmp / "weather_daily_tmean.csv")
        return self

    def __exit__(self, *exc):
        hpc.GAS_CSV, hpc.WEATHER_CSV = self._real
        return False


def _gas_detail_rows(statement_date, period, gas_service, gas_energy, other_fees):
    rows = []
    for i, (days, bl_rate, nb_rate) in enumerate(gas_service):
        rows.append(dict(statement_date=statement_date, period=period,
                         charge_type="gas_service", segment=i, segment_days=days,
                         segment_therms=np.nan, baseline_rate=bl_rate, nonbaseline_rate=nb_rate,
                         energy_rate=np.nan, other_fees_rate=np.nan))
    for i, (days, er) in enumerate(gas_energy):
        rows.append(dict(statement_date=statement_date, period=period,
                         charge_type="gas_energy", segment=i, segment_days=days,
                         segment_therms=np.nan, baseline_rate=np.nan, nonbaseline_rate=np.nan,
                         energy_rate=er, other_fees_rate=np.nan))
    for i, (therms, ofr) in enumerate(other_fees):
        rows.append(dict(statement_date=statement_date, period=period,
                         charge_type="other_fees", segment=i, segment_days=np.nan,
                         segment_therms=therms, baseline_rate=np.nan, nonbaseline_rate=np.nan,
                         energy_rate=np.nan, other_fees_rate=ofr))
    return rows


def _single_segment_detail(statement_date, period, period_days, therms,
                           baseline_rate, nonbaseline_rate, energy_rate, other_fees_rate):
    return _gas_detail_rows(
        statement_date, period,
        gas_service=[(period_days, baseline_rate, nonbaseline_rate)],
        gas_energy=[(period_days, energy_rate)],
        other_fees=[(therms, other_fees_rate)])


class _GasDetailFixture:
    """Points hpc.GAS_PERIODS_CSV/GAS_DETAIL_CSV (all_electric_endgame.py's
    own floor_savings_by_period() reads these through the hpc module, not
    its own copies) at a temporary fixture pair."""

    def __init__(self, periods_df, detail_rows, statement_dates=None):
        self.periods_df = periods_df
        self.detail_rows = detail_rows
        # Synthetic fixtures declare their own annual scope. Append tests pass
        # the original dates explicitly so newer rows cannot redefine it.
        self.statement_dates = (list(statement_dates) if statement_dates is not None
                                else sorted(set(periods_df["statement_date"])))

    def __enter__(self):
        self._td = tempfile.TemporaryDirectory()
        tmp = pathlib.Path(self._td.name)
        periods_csv = tmp / "bill_periods_gas.csv"
        detail_csv = tmp / "bill_gas_detail.csv"
        self.periods_df.to_csv(periods_csv, index=False)
        pd.DataFrame(self.detail_rows).to_csv(detail_csv, index=False)
        self._real = (hpc.GAS_PERIODS_CSV, hpc.GAS_DETAIL_CSV)
        self._statement_dates = pb.SUMMARY_STATEMENTS_GAS
        pb.SUMMARY_STATEMENTS_GAS = self.statement_dates
        hpc.GAS_PERIODS_CSV, hpc.GAS_DETAIL_CSV = str(periods_csv), str(detail_csv)
        return self

    def __exit__(self, *exc):
        hpc.GAS_PERIODS_CSV, hpc.GAS_DETAIL_CSV = self._real
        pb.SUMMARY_STATEMENTS_GAS = self._statement_dates
        self._td.cleanup()
        return False


def _make_periods_df(rows):
    """rows: [(statement_date, period_str, therms, billed_amount,
    baseline_allowance_therms), ...]"""
    return pd.DataFrame([{
        "statement_date": r[0], "period": r[1], "period_end_month": "x",
        "therms": r[2], "total_gas_service": r[3], "billed_amount": r[3],
        "baseline_rate": 2.0, "nonbaseline_rate": 2.4,
        "baseline_allowance_therms": r[4], "gas_energy_charge_rate": 0.5,
        "other_fees_rate": 0.12,
    } for r in rows])


# ---------------------------------------------------------------------------
# AC1 -- fixed_charge_regression
# ---------------------------------------------------------------------------
@case
def case_fixed_charge_regression_recovers_a_known_zero_intercept():
    """A synthetic corpus built as EXACTLY slope*therms (zero intercept, no
    noise) must recover an intercept indistinguishable from zero -- the
    positive control for the near-zero-fixed-charge claim."""
    rows = [(f"2025-{m:02d}-01", f"p{m}", float(t), round(2.6 * t, 2), 11.0)
            for m, t in enumerate(range(5, 30), start=1)]
    df = _make_periods_df(rows)
    with _GasDetailFixture(df, []):
        result = A.fixed_charge_regression()
    assert abs(result["intercept_usd"]) < 0.05, result
    assert result["n_periods"] == len(rows)
    assert abs(result["slope_usd_per_therm"] - 2.6) < 0.01, result
    return f"zero-intercept synthetic corpus recovers intercept={result['intercept_usd']} (true 0)"


@case
def case_fixed_charge_regression_detects_a_real_fixed_charge():
    """The same synthetic corpus, but with a genuine $15 fixed charge added
    to every statement, must recover an intercept near $15 -- proves this
    regression would actually catch a real fixed charge if this rate had
    one, not just report near-zero regardless of the input (tests must fail
    on the defect they name)."""
    rows = [(f"2025-{m:02d}-01", f"p{m}", float(t), round(2.6 * t + 15.0, 2), 11.0)
            for m, t in enumerate(range(5, 30), start=1)]
    df = _make_periods_df(rows)
    with _GasDetailFixture(df, []):
        result = A.fixed_charge_regression()
    assert abs(result["intercept_usd"] - 15.0) < 0.05, result
    return f"a genuine $15 fixed charge is recovered as intercept={result['intercept_usd']}"


# ---------------------------------------------------------------------------
# AC2 -- cooking_fuel_evidence / third_end_use_gap / gas_end_use_enumeration
# ---------------------------------------------------------------------------
@case
def case_cooking_fuel_evidence_not_determined_without_appliance_fuels():
    """The default fixture household has no appliance_fuels key (the common,
    real-world case for this household) -- cooking_fuel_evidence() must
    report 'not determined', never infer a fuel mix from panel.schedule or
    panel.no_dryer_or_water_heater_circuit, both of which are private-only
    and MUST NOT be read by this function at all (a prior version read them
    directly and was blocked by the repo's own pre-commit privacy gate --
    this test is the regression guard for that fix)."""
    ev = A.cooking_fuel_evidence()
    assert ev["verdict"] == "not determined", ev
    assert ev["appliance_fuels_field_present"] is False, ev
    assert "electric_cooking_circuits_found" not in ev, (
        "cooking_fuel_evidence() must not read or report panel-schedule "
        "derived detail at all -- that key's mere presence would mean this "
        "function is reading a private-only field again")
    assert "no_dryer_or_water_heater_circuit" not in ev
    return "with no appliance_fuels answer, cooking_fuel_evidence() reports 'not determined', reading no private-only panel field"


@case
def case_cooking_fuel_evidence_reads_only_the_public_appliance_fuels_field():
    """When household.appliance_fuels IS answered (a different household's
    intake, or this one's own future state once answered), the function
    must report it present and read -- proving it actually reads that
    field, not just always returning 'not determined' regardless of input
    -- but must NOT claim the answer has been interpreted into a verdict:
    'answered_but_not_interpreted' is a real third state, distinct from
    'not determined' AND from any claim of resolution, since appliance_
    fuels is unstructured free text this script deliberately does not
    parse (Codex adversarial review, issue #20 -- presence alone used to
    be conflated with a favorable resolution)."""
    real_path, real_cache = _hh.PATH, _hh._cache
    tmp_dir = tempfile.TemporaryDirectory()
    try:
        _hh.PATH = pathlib.Path(tmp_dir.name) / "household.yaml"
        _hh.PATH.write_text(
            "household:\n  has_gas: true\n"
            "appliance_fuels: 'pool: none, water heater: gas, heating: gas, cooking: electric'\n")
        _hh._cache = None
        ev = A.cooking_fuel_evidence()
        assert ev["verdict"] == "answered_but_not_interpreted", ev
        assert ev["appliance_fuels_field_present"] is True, ev
        assert "resolved" not in ev["note"].lower(), ev
    finally:
        _hh.PATH, _hh._cache = real_path, real_cache
        tmp_dir.cleanup()
    return "a real appliance_fuels answer is read and reported as 'answered_but_not_interpreted', never as resolved"


@case
def case_third_end_use_gap_bracket_arithmetic():
    cooking_fuel = {"appliance_fuels_field_present": False}
    gap = A.third_end_use_gap(137, cooking_fuel)
    lo, hi = A.DRYER_THERMS_PER_MONTH_RANGE
    assert gap["possible_dryer_rough_magnitude_therms_yr"] == [round(lo * 12), round(hi * 12)]
    assert gap["not_priced_here"] is True
    assert gap["possible_dryer_pct_of_floor_range"][0] < gap["possible_dryer_pct_of_floor_range"][1]
    assert "NOT DETERMINED" in gap["gap"]
    # Finding 2 (Codex adversarial review, issue #20 round 2): the same
    # bracket arithmetic, now also sized for cooking -- consumed by
    # water_heater_share_sensitivity's own benchmark_incompatibility_check.
    lo_c, hi_c = A.COOKING_THERMS_YR_RANGE
    assert gap["possible_cooking_rough_magnitude_therms_yr"] == [round(lo_c), round(hi_c)]
    assert gap["possible_cooking_pct_of_floor_range"][0] < gap["possible_cooking_pct_of_floor_range"][1]
    return "third_end_use_gap reports a bracket, not a point estimate, and states NOT DETERMINED when appliance_fuels is unanswered"


@case
def case_third_end_use_gap_defers_to_appliance_fuels_when_present():
    cooking_fuel = {"appliance_fuels_field_present": True}
    gap = A.third_end_use_gap(137, cooking_fuel)
    assert "NOT DETERMINED" not in gap["gap"], gap
    assert "appliance_fuels" in gap["gap"]
    return "third_end_use_gap defers to a real appliance_fuels answer rather than guessing when one exists"


@case
def case_third_end_use_gap_does_not_claim_resolved_from_mere_presence():
    """Codex adversarial review, issue #20 (MEDIUM, all_electric_endgame.py):
    appliance_fuels is UNSTRUCTURED free text, not a fixed enum -- ANY
    non-null answer, even one that literally says 'cooking: gas', used to
    be reported as 'resolved by household.appliance_fuels's own recorded
    answer', which is backwards: a gas answer means a third gas end use
    DOES remain, the opposite of resolved-in-the-favorable-direction. This
    is the regression guard for that exact bug -- mere presence of an
    answer must never be reported as 'resolved'; the reader must be told
    to go read the field's own recorded text."""
    cooking_fuel = {"appliance_fuels_field_present": True}
    gap = A.third_end_use_gap(137, cooking_fuel)
    assert "resolved" not in gap["gap"].lower(), gap
    assert "appliance_fuels" in gap["gap"], gap
    assert "read" in gap["gap"].lower(), gap
    return "third_end_use_gap's presence-only branch never claims 'resolved' -- it tells the reader to read appliance_fuels's own recorded text directly"


@case
def case_gas_end_use_enumeration_sums_to_the_metered_total():
    with tempfile.TemporaryDirectory() as td:
        tmp = pathlib.Path(td)
        with _GasWeatherFixture(tmp, floor=0.4, slope=0.15):
            iso = hpc.isolate_heating_therms()
            periods_df = _make_periods_df([
                (f"2025-{m:02d}-01", f"p{m}", 20.0, 50.0, 11.0) for m in range(1, 13)])
            with _GasDetailFixture(periods_df, []):
                enum_ = A.gas_end_use_enumeration(iso)
    assert enum_["sum_check"]["pct_of_metered_total"] == 100.0, enum_["sum_check"]
    assert enum_["non_heating_floor"]["floor_composition"].startswith(
        "not determined from committed public data"), enum_["non_heating_floor"]
    return "floor + heating sum to exactly 100% of the metered annual total"


# ---------------------------------------------------------------------------
# AC3/AC4 -- _priced_at_top_of_ladder / _floor_capped_days / floor_savings_by_period
#
# Codex adversarial review, issue #20 round 1, Finding 1: floor removal must
# be priced at the TOP of the tier ladder (the marginal, most-expensive
# rung), not the bottom -- a first version got this backwards. The case
# below reproduces the reviewer's own hand-worked counterexample exactly:
# a 60-therm period, 20-therm baseline allowance, $2.00/$2.38 rates,
# removing 11 floor therms. True whole-bill savings bill(60)-bill(49) =
# 11 x $2.38 = $26.18 (every removed therm was marginal, since the period
# never drops below the baseline allowance). The old, buggy bottom-of-
# ladder method gave 11 x $2.00 = $22.00 -- reproduced below and asserted
# WRONG, so a regression back to that logic fails this test.
# ---------------------------------------------------------------------------
@case
def case_priced_at_top_of_ladder_matches_reviewers_hand_worked_example():
    """The exact counterexample from Codex adversarial review, issue #20
    round 1, Finding 1: proves floor removal is priced at the marginal
    (top) end of the ladder, matching a true whole-bill before/after delta,
    not the bottom end a first, buggy version used."""
    total, allowance, br, nbr, removed = 60.0, 20.0, 2.00, 2.38, 11.0

    def bill(t):
        base = min(t, allowance)
        nb = max(0.0, t - allowance)
        return base * br + nb * nbr

    true_whole_bill_savings = bill(total) - bill(total - removed)
    old_buggy_bottom_of_ladder = min(removed, allowance) * br + max(0.0, removed - allowance) * nbr
    assert abs(true_whole_bill_savings - 26.18) < 0.005, true_whole_bill_savings
    assert abs(old_buggy_bottom_of_ladder - 22.00) < 0.005, old_buggy_bottom_of_ladder
    assert true_whole_bill_savings != old_buggy_bottom_of_ladder

    priced = A._priced_at_top_of_ladder(
        total_therms=total, marginal_therms=removed, baseline_allowance=allowance,
        baseline_rate=br, nonbaseline_rate=nbr, context="test")
    assert abs(priced - true_whole_bill_savings) < 1e-9, (priced, true_whole_bill_savings)
    assert abs(priced - old_buggy_bottom_of_ladder) > 1.0, (
        "the fix must actually change the number, not coincidentally match the old one")
    return (f"_priced_at_top_of_ladder matches the reviewer's own hand-worked "
           f"whole-bill delta (${priced:.2f}), not the old bottom-of-ladder "
           f"bug (${old_buggy_bottom_of_ladder:.2f})")


@case
def case_priced_at_top_of_ladder_baseline_only():
    cost = A._priced_at_top_of_ladder(
        total_therms=5.0, marginal_therms=5.0, baseline_allowance=11.0,
        baseline_rate=2.0, nonbaseline_rate=2.4, context="test")
    assert abs(cost - 10.0) < 1e-9, cost
    return "a marginal removal that never reaches the allowance prices at baseline_rate only"


@case
def case_priced_at_top_of_ladder_spills_into_nonbaseline():
    """total=30, allowance=11, removing the top 15 therms (i.e. what
    remains after removal is 15, still above the 11-therm allowance) --
    the removed 15 must split 4 nonbaseline / 11 baseline, at the TOP of
    the ladder, not simply 'up to the allowance is baseline' the way the
    old bottom-of-ladder bug would price it (11 baseline + 4 nonbaseline
    is the SAME split by coincidence here only because non_remaining=15
    already exceeds the allowance on its own -- the discriminating case is
    the reviewer's own hand-worked example above, where total > allowance
    and the remainder does NOT already exceed it)."""
    cost = A._priced_at_top_of_ladder(
        total_therms=30.0, marginal_therms=15.0, baseline_allowance=11.0,
        baseline_rate=2.0, nonbaseline_rate=2.4, context="test")
    expected = 15.0 * 2.4  # non_remaining = 30-15 = 15 >= allowance, so the
                           # WHOLE marginal slice is nonbaseline
    assert abs(cost - expected) < 1e-9, cost
    return "a marginal removal entirely above the allowance's own remaining share prices at nonbaseline_rate throughout"


@case
def case_priced_at_top_of_ladder_small_overflow_folds_back_to_baseline():
    """A tiny overflow (within FLOOR_ESTIMATION_TOLERANCE_THERMS) against a
    segment whose real bill never crossed into nonbaseline (nonbaseline_rate
    is None) must NOT fail closed -- it is day-proportion estimation noise,
    per this function's own docstring."""
    cost = A._priced_at_top_of_ladder(
        total_therms=11.05, marginal_therms=11.05, baseline_allowance=11.0,
        baseline_rate=2.0, nonbaseline_rate=None, context="test")
    assert abs(cost - 11.05 * 2.0) < 1e-9, cost
    return "a small overflow against a never-crossed segment folds back to baseline, no failure"


@case
def case_priced_at_top_of_ladder_large_overflow_fails_closed():
    """A LARGE overflow against a segment with no nonbaseline_rate at all
    must fail closed -- proves the tolerance has a real ceiling (tests must
    fail on the defect they name: a version of this function with the
    tolerance check removed, or set absurdly high, would NOT catch this)."""
    try:
        A._priced_at_top_of_ladder(
            total_therms=20.0, marginal_therms=20.0, baseline_allowance=11.0,
            baseline_rate=2.0, nonbaseline_rate=None, context="test-context-marker")
        raise AssertionError("a 9-therm overflow with no nonbaseline_rate was silently accepted")
    except SystemExit as e:
        assert "test-context-marker" in str(e), e
        assert "nonbaseline" in str(e), e
    return "a large overflow against a never-crossed segment fails closed"


@case
def case_floor_and_furnace_take_segment_totals_from_one_function():
    """Both scripts price on heat_pump_conversion._segment_billed_therms():
    30 therms over 30 days put 15 in a 15-day segment. Neither module keeps
    a second way to total a segment (the daily-reading sum is gone)."""
    assert abs(hpc._segment_billed_therms(15, 30.0, 30) - 15.0) < 1e-9
    assert not hasattr(hpc, "_segment_real_or_proxy_therms")
    assert not hasattr(A, "_floor_segment_total_therms")
    assert A.FLOOR_ESTIMATION_TOLERANCE_THERMS == hpc.SEGMENT_ALLOCATION_TOLERANCE_THERMS == 0.5
    return "one segment-total function serves the water heater, the furnace and the joint state"


@case
def case_floor_capped_days_caps_at_the_periods_own_real_total():
    """A period whose real billed total is LESS than floor_per_day times
    its own day count must cap the floor at that real total, not silently
    attribute more floor gas than the meter actually read that period."""
    start, end = dt.date(2025, 7, 1), dt.date(2025, 7, 31)
    period_days = (end - start).days + 1
    floor_per_day = 0.376
    # period only billed 9 therms total -- far under 31*0.376=11.66
    days = A._floor_capped_days(start, end, floor_per_day, period_total_therms=9.0)
    assert len(days) == period_days
    total = sum(f for _, f in days)
    assert abs(total - 9.0) < 1e-9, total
    return "a low-usage period caps the floor at its own real billed total, not the annual average"


@case
def case_floor_capped_days_uncapped_when_period_total_is_generous():
    start, end = dt.date(2025, 12, 1), dt.date(2025, 12, 31)
    period_days = (end - start).days + 1
    floor_per_day = 0.376
    days = A._floor_capped_days(start, end, floor_per_day, period_total_therms=70.0)
    total = sum(f for _, f in days)
    assert abs(total - floor_per_day * period_days) < 1e-9, total
    return "a generously-billed period is not capped -- the full floor_per_day constant is used"


@case
def case_floor_savings_by_period_never_split_segment_matches_hand_calc():
    """The trivial, never-split case (one segment per charge type, the
    common case): floor_savings_by_period()'s own output must match a
    hand-computed figure exactly, the same regression-safety shape
    test_heat_pump_conversion.py's own _single_segment_detail fixture is
    built for.

    Period total (20 therms) is deliberately LARGER than the floor's own
    computed share (12 therms, from floor=0.4/day x 30 days) -- the
    remaining 8 therms stand in for other usage (heating, in a real
    period) that stays behind. This is the discriminating shape: with
    floor==total (an earlier version of this test used therms=12 to match
    the floor exactly), top-of-ladder and bottom-of-ladder pricing
    coincide by construction and the test cannot tell them apart. Here
    they must differ -- see the hand calc below -- so a regression back to
    the pre-Finding-1-fix bottom-of-ladder bug fails this test."""
    with tempfile.TemporaryDirectory() as td:
        tmp = pathlib.Path(td)
        with _GasWeatherFixture(tmp, floor=0.4, slope=0.15, days=365):
            iso = hpc.isolate_heating_therms()
            period = "Jun 1, 2025 - Jun 30, 2025"
            periods_df = pd.DataFrame([{
                "statement_date": "2025-06-30", "period": period,
                "period_end_month": "jun 2025", "therms": 20.0,
                "total_gas_service": 30.0, "billed_amount": 30.0,
                "baseline_rate": 2.0, "nonbaseline_rate": 2.4,
                "baseline_allowance_therms": 11.0, "gas_energy_charge_rate": 0.5,
                "other_fees_rate": 0.12,
            }])
            detail = _single_segment_detail(
                "2025-06-30", period, period_days=30, therms=20.0,
                baseline_rate=2.0, nonbaseline_rate=2.4, energy_rate=0.5,
                other_fees_rate=0.12)
            with _GasDetailFixture(periods_df, detail):
                rows, total_savings, total_therms = A.floor_savings_by_period(iso, n_trailing=1)
    # floor = 0.4/day * 30 days = 12.0 (uncapped: period total/days = 20/30
    # = 0.667/day > 0.4/day). Segment total (t_s) = 20 (day-proportion of
    # the period's own real total, whole period = whole segment here).
    # TOP-of-ladder: non_remaining = 20-12 = 8; baseline_ceiling = min(11,20)
    # = 11; overlap_baseline = min(max(0, 11-8), 12) = 3; overlap_nonbaseline
    # = 12-3 = 9. Gas Service = 3*2.0 + 9*2.4 = 27.6.
    # (the old, buggy bottom-of-ladder method would have given
    # min(12,11)*2.0 + max(0,12-11)*2.4 = 11*2.0+1*2.4 = 24.4 -- different,
    # proving this scenario discriminates the two.)
    expected_gs = 3.0 * 2.0 + 9.0 * 2.4
    expected_gs_old_buggy = 11.0 * 2.0 + 1.0 * 2.4
    assert abs(expected_gs - expected_gs_old_buggy) > 1.0  # sanity: scenario discriminates
    expected_ge = 12.0 * 0.5
    expected_of = 12.0 * 0.12
    expected = round(expected_gs + expected_ge + expected_of, 2)
    assert len(rows) == 1, rows
    assert abs(total_therms - 12.0) < 1e-6, total_therms
    assert abs(total_savings - expected) < 0.01, (total_savings, expected)
    return f"never-split-segment floor pricing matches the TOP-of-ladder hand calc: ${total_savings} (expected ${expected}, old buggy bottom-of-ladder would give ${round(expected_gs_old_buggy + expected_ge + expected_of, 2)})"


# ---------------------------------------------------------------------------
# AC4 -- build_wh_load_series / wh_electric_cost_scenarios (energy
# conservation, real-interval placement)
# ---------------------------------------------------------------------------
def _synthetic_frame(n_days=10):
    rows = []
    start = dt.datetime(2026, 1, 5)   # a Monday
    for day in range(n_days):
        for slot in range(96):
            ts = start + dt.timedelta(days=day, minutes=15 * slot)
            rows.append(ts)
    d = pd.DataFrame({"dt": rows})
    d["Consumption"] = 0.1
    d["Generation"] = 0.05
    d["p"] = [R.period_at(t) for t in d["dt"]]
    d["seas"] = np.where(d["dt"].dt.month.isin(sorted(R.SUMMER_MONTHS)), "S", "W")
    d["ym"] = d["dt"].dt.to_period("M")
    return d


@case
def case_build_wh_load_series_conserves_energy_across_distributions():
    d = _synthetic_frame()
    ann_kwh = 600.0
    added, fallback = A.build_wh_load_series(d, ann_kwh)
    for key, series in added.items():
        total = float(series.sum())
        assert abs(total - ann_kwh) < 0.01, (key, total)
    return "uniform/super_off_peak/on_peak water-heater load series each conserve the same annual kWh"


@case
def case_build_wh_load_series_scenario_key_is_super_off_peak_not_midday():
    """Finding 2 (Codex review pass, issue #20 round 3): this scenario
    concentrates load into rates.period()'s 'sop' intervals, which on this
    household's EV-TOU-5 tariff run 00:00-06:00 plus weekday 10:00-14:00 and
    weekend 00:00-14:00 -- mostly overnight/early-morning, not clock-time
    midday. The scenario key must say what the code actually does (targets
    the super-off-peak RATE period) rather than implying a daytime/solar-
    timer placement it does not compute. This also pins the sop-targeting
    behavior itself: on a day with sop intervals, the super_off_peak series
    must be zero everywhere else."""
    d = _synthetic_frame()
    added, _ = A.build_wh_load_series(d, 600.0)
    assert "midday" not in added, "a 'midday' key would mislabel the sop-targeting scenario"
    assert "super_off_peak" in added
    is_sop = (d["p"] == "sop")
    assert (added["super_off_peak"].loc[~is_sop] == 0).all(), (
        "super_off_peak placed load outside sop intervals on a day that has sop intervals")
    assert (added["super_off_peak"].loc[is_sop] > 0).any()
    return "the sop-targeting water-heater scenario is named super_off_peak, not midday, and only ever places load in 'sop' intervals"


@case
def case_build_wh_load_series_falls_back_when_a_day_has_no_sop_or_on_intervals():
    """A day with only 'off' period intervals (no super-off-peak, no
    on-peak -- e.g. certain weekend afternoons under some TOU rules) must
    fall back to a uniform placement for that one day, not silently drop
    its own share of the annual kWh."""
    rows = []
    start = dt.datetime(2026, 6, 1)   # a Monday, summer
    for slot in range(96):
        ts = start + dt.timedelta(minutes=15 * slot)
        rows.append(ts)
    d = pd.DataFrame({"dt": rows})
    d["Consumption"] = 0.1
    d["Generation"] = 0.05
    d["p"] = "off"   # force every interval to 'off' -- no sop, no on at all
    ann_kwh = 10.0
    added, fallback = A.build_wh_load_series(d, ann_kwh)
    assert fallback["super_off_peak"] == 1, fallback
    assert fallback["on_peak"] == 1, fallback
    assert abs(float(added["super_off_peak"].sum()) - ann_kwh) < 0.01
    assert abs(float(added["on_peak"].sum()) - ann_kwh) < 0.01
    return "a day with no sop/on-peak intervals falls back to uniform, energy still conserved"


@case
def case_build_wh_load_series_fails_closed_on_an_empty_frame():
    d = pd.DataFrame({"dt": pd.to_datetime([]), "p": []})
    try:
        A.build_wh_load_series(d, 100.0)
        raise AssertionError("an empty frame was silently accepted")
    except SystemExit:
        pass
    return "an empty frame with no dates to place load into fails closed"


@case
def case_service_headroom_check_fails_closed_on_missing_service_headroom_json():
    with tempfile.TemporaryDirectory() as td:
        real_data = A.DATA
        A.DATA = td
        try:
            A.service_headroom_check()
            raise AssertionError("a missing service_headroom.json was silently accepted")
        except SystemExit as e:
            assert "service_headroom.json" in str(e)
        finally:
            A.DATA = real_data
    return "a missing data/service_headroom.json fails closed rather than crashing obscurely"


@case
def case_build_fails_closed_on_missing_heat_pump_conversion_json():
    """build() cites heat_pump_conversion.json directly rather than
    recomputing it -- if it is missing, this must fail with a clear
    message pointing at issue #1/#109, not an opaque KeyError deep inside
    the function."""
    _require_archive()
    real_data_hpc, real_data_a = hpc.DATA, A.DATA
    with tempfile.TemporaryDirectory() as td:
        tmp = pathlib.Path(td)
        A.DATA = str(tmp)
        try:
            try:
                A.build()
                raise AssertionError("a missing heat_pump_conversion.json was silently accepted")
            except SystemExit as e:
                assert "heat_pump_conversion.json" in str(e), e
        finally:
            A.DATA = real_data_a
    return "build() fails closed when data/heat_pump_conversion.json is missing"


@case
def case_wh_electric_cost_scenarios_conserves_energy_and_bills():
    d = _synthetic_frame()
    electric, base_bill = A.wh_electric_cost_scenarios(d, floor_therms_yr=137.0)
    assert set(electric.keys()) == set(A.HPWH_UEF_SCENARIOS.keys())
    for uef_key, scen in electric.items():
        for dist_key in ("uniform", "super_off_peak", "on_peak"):
            assert "electric_cost_increase_usd" in scen[dist_key]
            assert scen[dist_key]["added_kwh"] > 0
    return "wh_electric_cost_scenarios runs energy-conserving netting across every UEF x distribution cell"


# ---------------------------------------------------------------------------
# AC5 -- service_headroom_check (reuses service_headroom.physical_fit()
# directly and a synthetic service_headroom.json)
# ---------------------------------------------------------------------------
def _write_synthetic_service_headroom_json(tmp, spaces_free, conservative_a, measured_a,
                                           hp_replaces_ac_verdict="pass"):
    data = {
        "cases": [
            {"case": "heat_pump_only", "fixed_added_load_a": 0.0,
             "spaces": {"spaces_free": spaces_free},
             "remaining_headroom_a": {
                 "conservative_basis": {"binding": conservative_a},
                 "measured_basis": {"binding": measured_a}}},
            {"case": "heat_pump_replaces_ac", "fixed_added_load_a": 0.0,
             "ampacity_verdict": hp_replaces_ac_verdict,
             "spaces": {"spaces_free": spaces_free},
             "remaining_headroom_a": {
                 "conservative_basis": {"binding": conservative_a},
                 "measured_basis": {"binding": measured_a}}},
        ],
    }
    path = tmp / "service_headroom.json"
    path.write_text(json.dumps(data))
    return path


@case
def case_service_headroom_check_flags_physical_space_hard_blocker():
    with tempfile.TemporaryDirectory() as td:
        tmp = pathlib.Path(td)
        _write_synthetic_service_headroom_json(tmp, spaces_free=1, conservative_a=40,
                                               measured_a=80)
        real_data = A.DATA
        A.DATA = str(tmp)
        try:
            result = A.service_headroom_check()
        finally:
            A.DATA = real_data
    assert result["physical_fit_verdict"] == "fail", result
    assert result["hard_blocker"] is True, result
    assert "1 free full-size space" in result["hard_blocker_note"]
    return "one free space with a new-240V-circuit need of two is flagged as a hard blocker"


@case
def case_service_headroom_check_not_determined_with_enough_spaces_but_no_adjacency_data():
    """Enough free spaces (4) is NOT itself a 'pass' -- service_headroom.
    physical_fit()'s own contract requires knowing the free spaces are
    ADJACENT, which this household's intake never records (schedule_
    confidence: 'position map partial'), so the honest verdict is
    'not_determined', not 'pass' -- this test would catch a reimplementation
    that conflated 'enough spaces' with 'a confirmed fit'. ampacity_verdict
    is ALSO 'not_determined' here, not 'pass' (Codex review, issue #20
    round 5, Finding 1): plenty of spare amperage remains after the water
    heater's own fixed code load, but no specific furnace heat-pump model
    is ever selected in this issue's own analysis (heat_pump_conversion.py
    prices a COP bracket, not one nameplate MCA), so the heat pump's own
    equipment ampacity is never actually checked against what is left --
    a real 'pass' is not knowable from this artifact."""
    with tempfile.TemporaryDirectory() as td:
        tmp = pathlib.Path(td)
        _write_synthetic_service_headroom_json(tmp, spaces_free=4, conservative_a=40,
                                               measured_a=80)
        real_data = A.DATA
        A.DATA = str(tmp)
        try:
            result = A.service_headroom_check()
        finally:
            A.DATA = real_data
    assert result["physical_fit_verdict"] == "not_determined", result
    assert result["hard_blocker"] is False, result
    assert result["ampacity_verdict"] == "not_determined", result
    return "enough free spaces without adjacency data reports not_determined, not a false pass"


@case
def case_service_headroom_check_ampacity_fails_when_code_load_exceeds_conservative_spare():
    with tempfile.TemporaryDirectory() as td:
        tmp = pathlib.Path(td)
        # conservative spare (5 A) is under the water heater's own 23.44 A
        # code load on BOTH bases -- must report a real 'fail', not 'pass'.
        _write_synthetic_service_headroom_json(tmp, spaces_free=4, conservative_a=5,
                                               measured_a=10)
        real_data = A.DATA
        A.DATA = str(tmp)
        try:
            result = A.service_headroom_check()
        finally:
            A.DATA = real_data
    assert result["ampacity_verdict"] == "fail", result
    return "insufficient spare amperage on both bases reports a real ampacity fail"


@case
def case_service_headroom_check_ampacity_never_passes_even_with_abundant_spare():
    """Codex `review` pass, issue #20 round 5, Finding 1: the cumulative
    service-headroom check never debited the furnace heat pump's OWN
    electrical demand -- it took heat_pump_only's remaining_headroom_a
    (itself a SOLVED-FOR 'largest MCA that fits with nothing else added'
    term, per that case's own service_headroom.json note) and subtracted
    only the water heater's fixed code load, treating any non-negative
    remainder as a 'pass'. That implicitly assumes the furnace heat pump
    itself draws ZERO amps of the panel's spare capacity. heat_pump_
    replaces_ac's own remaining_headroom_a is the SAME solved-for shape
    (its own 'remaining_is' field: "the largest heat-pump MCA that fits
    ..."), so swapping to it would not fix this either -- neither case
    gives a FIXED remaining number for an assumed real unit. With even
    enormous (1000 A) spare on both bases, ampacity_verdict must still be
    'not_determined', never 'pass', because no specific heat-pump MCA is
    ever selected anywhere in this issue's own furnace analysis to check
    against what is left. This test would have failed against the
    pre-fix code (which returned 'pass' here)."""
    with tempfile.TemporaryDirectory() as td:
        tmp = pathlib.Path(td)
        _write_synthetic_service_headroom_json(tmp, spaces_free=4, conservative_a=1000,
                                               measured_a=1000, hp_replaces_ac_verdict="pass")
        real_data = A.DATA
        A.DATA = str(tmp)
        try:
            result = A.service_headroom_check()
        finally:
            A.DATA = real_data
    assert result["ampacity_verdict"] == "not_determined", result
    assert result["spare_after_water_heater_a"]["conservative_basis"] > 900, result
    assert "no specific" in result["known_gap"].lower() or "not selected" in result["known_gap"].lower(), result
    return "abundant spare amperage still reports not_determined, never a false pass, because no heat-pump model is selected"


@case
def case_service_headroom_check_ampacity_not_determined_on_mixed_basis_signs():
    """Test-analyzer finding, issue #20 round 6 (correct by inspection, but
    previously untested): ampacity_verdict's own guard is `after_wh_
    conservative < 0 AND after_wh_measured < 0` -- a real `and`, not an
    `or`. When the two bases DISAGREE in sign (conservative basis negative,
    measured basis non-negative, the genuinely mixed case, not the
    both-negative or both-non-negative cases every other test here already
    covers), the correct verdict is 'not_determined', not 'fail': a 'fail'
    verdict is only earned when the water heater's own fixed code load
    exceeds spare capacity on BOTH bases regardless of which basis is
    later chosen. An `and` -> `or` regression would flip this specific case
    to 'fail' and this test would catch it (conservative_a=20 gives
    after_wh_conservative = 20 - 23.44 = -3.44 (negative); measured_a=30
    gives after_wh_measured = 30 - 23.44 = 6.56 (non-negative))."""
    with tempfile.TemporaryDirectory() as td:
        tmp = pathlib.Path(td)
        _write_synthetic_service_headroom_json(tmp, spaces_free=4, conservative_a=20,
                                               measured_a=30)
        real_data = A.DATA
        A.DATA = str(tmp)
        try:
            result = A.service_headroom_check()
        finally:
            A.DATA = real_data
    assert result["spare_after_water_heater_a"]["conservative_basis"] < 0, result
    assert result["spare_after_water_heater_a"]["measured_basis"] >= 0, result
    assert result["ampacity_verdict"] == "not_determined", result
    return "a mixed-sign result across the two bases (conservative negative, measured non-negative) reports not_determined, not a false fail"


# ---------------------------------------------------------------------------
# AC7 -- sequencing_and_paybacks
# ---------------------------------------------------------------------------
_ZERO_ELECTRIC_INTERACTION = {
    "overstatement_usd": 0.0, "wh_independent_electric_increase_usd": 0.0,
    "furnace_independent_electric_increase_usd": 0.0,
    "independent_sum_electric_increase_usd": 0.0, "joint_electric_increase_usd": 0.0,
    "note": "test fixture: zero electric interaction",
}


_ZERO_INTERACTION = {"overstatement_usd": 0.0, "gas_service_independent_sum_usd": 0.0,
                     "gas_service_joint_removal_usd": 0.0, "by_segment": [],
                     "note": "test fixture: zero interaction"}


@case
def case_sequencing_orders_by_shorter_payback_first():
    result = A.sequencing_and_paybacks(
        fixed_charge_verdict_is_zero=True,
        wh_install_usd=4000, wh_annual_net_savings_usd=200, wh_payback_years=20.0,
        furnace_install_usd=14000, furnace_annual_net_savings_usd=50,
        furnace_payback_years=280.0, tier_interaction=_ZERO_INTERACTION,
        electric_interaction=_ZERO_ELECTRIC_INTERACTION)
    assert result["order"] == ["water_heater", "furnace"], result["order"]
    assert result["last_step"] == "furnace"
    assert result["fixed_charge_release_usd"] == 0.0
    return "the shorter-payback step (water heater) sorts first"


@case
def case_sequencing_reorders_when_furnace_pays_back_faster():
    result = A.sequencing_and_paybacks(
        fixed_charge_verdict_is_zero=True,
        wh_install_usd=4000, wh_annual_net_savings_usd=5, wh_payback_years=800.0,
        furnace_install_usd=14000, furnace_annual_net_savings_usd=2000,
        furnace_payback_years=7.0, tier_interaction=_ZERO_INTERACTION,
        electric_interaction=_ZERO_ELECTRIC_INTERACTION)
    assert result["order"] == ["furnace", "water_heater"], result["order"]
    assert result["last_step"] == "water_heater"
    return "sequencing genuinely reorders on the input economics, not hardcoded to one order"


@case
def case_sequencing_final_step_identical_with_and_without_zero_credit():
    result = A.sequencing_and_paybacks(
        fixed_charge_verdict_is_zero=True,
        wh_install_usd=4000, wh_annual_net_savings_usd=200, wh_payback_years=20.0,
        furnace_install_usd=14000, furnace_annual_net_savings_usd=50,
        furnace_payback_years=280.0, tier_interaction=_ZERO_INTERACTION,
        electric_interaction=_ZERO_ELECTRIC_INTERACTION)
    fsa = result["final_step_alone_payback"]
    assert fsa["with_fixed_charge_credit"] == fsa["without_fixed_charge_credit"], fsa
    assert fsa["identical_because_credit_is_zero"] is True
    return "final-step-alone payback is identical with/without the (zero) fixed-charge credit"


@case
def case_sequencing_combined_payback_sums_install_and_savings():
    result = A.sequencing_and_paybacks(
        fixed_charge_verdict_is_zero=True,
        wh_install_usd=4000, wh_annual_net_savings_usd=200, wh_payback_years=20.0,
        furnace_install_usd=14000, furnace_annual_net_savings_usd=50,
        furnace_payback_years=280.0, tier_interaction=_ZERO_INTERACTION,
        electric_interaction=_ZERO_ELECTRIC_INTERACTION)
    ct = result["complete_transition_payback"]
    assert ct["combined_install_usd"] == 18000, ct
    assert abs(ct["combined_annual_net_savings_usd"] - 250) < 0.01, ct
    assert abs(ct["naive_summed_annual_net_savings_usd"] - 250) < 0.01, ct
    return "complete-transition payback combines both steps' install cost and net savings"


@case
def case_sequencing_applies_the_tier_interaction_correction():
    """Codex adversarial review, issue #20 round 1 (a direct consequence of
    the Finding-1 fix): complete_transition_payback's own combined savings
    must be the naive sum MINUS the tier-interaction overstatement, not the
    naive sum itself -- proves the correction is actually wired in, not
    just computed and discarded."""
    interaction = {"overstatement_usd": 15.0, "gas_service_independent_sum_usd": 0.0,
                   "gas_service_joint_removal_usd": 0.0, "by_segment": [],
                   "note": "test fixture: $15 interaction"}
    result = A.sequencing_and_paybacks(
        fixed_charge_verdict_is_zero=True,
        wh_install_usd=4000, wh_annual_net_savings_usd=200, wh_payback_years=20.0,
        furnace_install_usd=14000, furnace_annual_net_savings_usd=50,
        furnace_payback_years=280.0, tier_interaction=interaction,
        electric_interaction=_ZERO_ELECTRIC_INTERACTION)
    ct = result["complete_transition_payback"]
    assert abs(ct["naive_summed_annual_net_savings_usd"] - 250) < 0.01, ct
    assert abs(ct["combined_annual_net_savings_usd"] - 235) < 0.01, ct  # 250 - 15
    assert ct["tier_interaction_overstatement_usd"] == 15.0, ct
    return "a nonzero tier-interaction overstatement is subtracted from the naive summed savings"


@case
def case_sequencing_raises_if_fixed_charge_is_nonzero():
    """This function is deliberately written to assume AC1's own $0 finding
    -- calling it with fixed_charge_verdict_is_zero=False must fail loudly
    rather than silently apply zero-credit logic to a nonzero-charge rate."""
    try:
        A.sequencing_and_paybacks(
            fixed_charge_verdict_is_zero=False,
            wh_install_usd=1, wh_annual_net_savings_usd=1, wh_payback_years=1.0,
            furnace_install_usd=1, furnace_annual_net_savings_usd=1,
            furnace_payback_years=1.0, tier_interaction=_ZERO_INTERACTION,
            electric_interaction=_ZERO_ELECTRIC_INTERACTION)
        raise AssertionError("a nonzero fixed-charge verdict was silently accepted")
    except SystemExit:
        pass
    return "a nonzero fixed-charge verdict fails closed rather than silently reusing zero-credit logic"


# ---------------------------------------------------------------------------
# Finding 2 (Codex `review` pass, issue #20 round 4): sequencing_share_
# robustness / _crossover_water_heater_share -- fast, deterministic checks
# of the bisection/order-detection logic itself, decoupled from real
# archive data via monkeypatching _wh_net_savings_at_share() (and R.
# bill_nem(), which sequencing_share_robustness() calls once up front for
# base_bill regardless). Real-archive end-to-end coverage lives further
# below (case_sequencing_share_robustness_wired_into_build_on_real_archive).
# ---------------------------------------------------------------------------
@case
def case_crossover_water_heater_share_finds_the_bisection_root():
    """_crossover_water_heater_share() must converge to the algebraic root
    of payback(share) == target_payback_years. Monkeypatches _wh_net_
    savings_at_share() to a simple, controlled linear function of `share`
    alone (net = 200 x share, so central-install payback = 4200/(200 x
    share) years) so the true root is known exactly: target=30yr ->
    share = 4200/(200x30) = 0.7. Tolerance is 0.005, not the bisection's
    own 1e-4 share resolution: HPC.payback_and_npv() rounds payback_years
    to 1 decimal place, and near share=0.7 the payback-vs-share slope is
    steep enough (~43 years per unit share) that a 0.05-year rounding step
    alone shifts the FOUND root by about 0.0012 in share -- a real,
    understood artifact of reusing payback_and_npv()'s own rounding
    unmodified (CLAUDE.md section 8: reuse, don't reimplement a
    higher-precision parallel payback formula just for this search)."""
    real_net = A._wh_net_savings_at_share
    real_bill_nem = A.R.bill_nem
    real_load_series = A.build_wh_load_series
    try:
        A.R.bill_nem = lambda *a, **kw: 0.0
        A.build_wh_load_series = lambda *a, **kw: ({"uniform": 0.0}, {})
        A._wh_net_savings_at_share = (
            lambda iso, d, share, headline_uef, base_bill=None, **kw: 200.0 * share)
        target_years = 30.0
        crossover = A._crossover_water_heater_share(
            iso=None, d=None, headline_uef="central_3.88", target_payback_years=target_years)
        expected_share = A.WH_INSTALL_COST_CENTRAL_USD / (200.0 * target_years)
        assert crossover is not None
        assert abs(crossover - expected_share) < 0.005, (crossover, expected_share)
    finally:
        A._wh_net_savings_at_share = real_net
        A.R.bill_nem = real_bill_nem
        A.build_wh_load_series = real_load_series
    return f"bisection finds the algebraic crossover share ({expected_share:.4f}) to within 0.005"


@case
def case_crossover_water_heater_share_none_when_target_never_reached():
    """If the water heater's own payback never reaches the target even at
    a 100% share, there is no crossover in (0, 1] and the function must
    say so (None), not return a bogus share."""
    real_net = A._wh_net_savings_at_share
    real_bill_nem = A.R.bill_nem
    real_load_series = A.build_wh_load_series
    try:
        A.R.bill_nem = lambda *a, **kw: 0.0
        A.build_wh_load_series = lambda *a, **kw: ({"uniform": 0.0}, {})
        # net=1.0 at every share -> payback = 4200 years always, far worse
        # than any real target.
        A._wh_net_savings_at_share = (
            lambda iso, d, share, headline_uef, base_bill=None, **kw: 1.0)
        crossover = A._crossover_water_heater_share(
            iso=None, d=None, headline_uef="central_3.88", target_payback_years=30.0)
        assert crossover is None, crossover
    finally:
        A._wh_net_savings_at_share = real_net
        A.R.bill_nem = real_bill_nem
        A.build_wh_load_series = real_load_series
    return "no crossover is reported when the target payback is never reached at any share"


@case
def case_crossover_water_heater_share_none_when_never_pays_back_at_all():
    """Real bug (code-reviewer, issue #20 round 6): HPC.payback_and_npv()
    returns payback_years=None (not a large finite number) whenever net
    savings are <= 0 -- a genuinely DIFFERENT case from
    case_crossover_water_heater_share_none_when_target_never_reached above
    (net=1.0 there, a small but POSITIVE savings, giving a large but finite
    payback). Forcing net <= 0 at every share (net=-5.0) means pb_hi is
    None, not a finite number >= target -- the buggy guard
    (`pb_hi is not None and pb_hi >= target`) evaluates False on a None
    pb_hi via short-circuit, silently skips the "never beats target" return,
    falls into the bisection with hi=1.0 permanently pinned at a
    never-pays-back point, and drives toward `lo`, returning a bogus
    near-zero crossover share as if the water heater "wins" there. The
    correct behavior is the same as the always-positive-but-too-slow case:
    no crossover in (0, 1], i.e. None."""
    real_net = A._wh_net_savings_at_share
    real_bill_nem = A.R.bill_nem
    real_load_series = A.build_wh_load_series
    try:
        A.R.bill_nem = lambda *a, **kw: 0.0
        A.build_wh_load_series = lambda *a, **kw: ({"uniform": 0.0}, {})
        # net=-5.0 at every share -> payback_years is None at every trial
        # (HPC.payback_and_npv()'s own annual_net_savings <= 0 branch).
        A._wh_net_savings_at_share = (
            lambda iso, d, share, headline_uef, base_bill=None, **kw: -5.0)
        crossover = A._crossover_water_heater_share(
            iso=None, d=None, headline_uef="central_3.88", target_payback_years=30.0)
        assert crossover is None, crossover
    finally:
        A._wh_net_savings_at_share = real_net
        A.R.bill_nem = real_bill_nem
        A.build_wh_load_series = real_load_series
    return "no crossover is reported when net savings are negative (no payback at all) at every share"


def _fake_share_robustness(net_by_share, **kwargs):
    """sequencing_share_robustness() with the water heater's net saving at
    each share supplied by the test, so the ranking and the dominance test
    are checked by hand without a rebill."""
    real_net = A._wh_net_savings_at_share
    real_bill_nem = A.R.bill_nem
    real_load_series = A.build_wh_load_series
    try:
        A.R.bill_nem = lambda *a, **kw: 0.0
        A.build_wh_load_series = lambda *a, **kw: ({"uniform": 0.0}, {})
        A._wh_net_savings_at_share = (
            lambda iso, d, share, headline_uef, base_bill=None, **kw: net_by_share(share))
        return A.sequencing_share_robustness(
            iso=None, d=None, headline_uef="central_3.88",
            wh_share_scenarios={"hi": 1.0, "lo": 0.2}, **kwargs)
    finally:
        A._wh_net_savings_at_share = real_net
        A.R.bill_nem = real_bill_nem
        A.build_wh_load_series = real_load_series


@case
def case_share_robustness_separates_the_payback_ranking_from_the_order():
    """Water heater costs 4200 (the module's central install). Furnace:
    10000 for 100/yr, 100.0 yr.

    hi share: water heater saves 1000/yr -> 4200/1000 = 4.2 yr, ranked first.
      It costs less (4200 <= 10000) and saves more (1000 >= 100): the order
      is supported.
    lo share: water heater saves 0.01/yr -> 420000 yr, so the furnace ranks
      first. The furnace saves more (100 >= 0.01) but costs MORE (10000 >
      4200): the ranking exists, the order is not determined, and the three
      missing inputs are named."""
    result = _fake_share_robustness(
        lambda share: 1000.0 if share >= 0.5 else 0.01,
        furnace_install_usd=10000, furnace_annual_net_savings_usd=100,
        furnace_payback_years=100.0)
    hi, lo = result["named_scenarios"]["hi"], result["named_scenarios"]["lo"]
    assert hi["standalone_payback_ranking"] == ["water_heater", "furnace"], hi
    assert hi["order"] == ["water_heater", "furnace"] and hi["last_step"] == "furnace", hi
    assert hi["dominance_test"] == "holds" and hi["order_status"] == "supported", hi
    assert hi["not_determined_missing_inputs"] == [], hi
    assert lo["standalone_payback_ranking"] == ["furnace", "water_heater"], lo
    assert (lo["first_step_costs_no_more"], lo["first_step_saves_no_less"]) == (False, True), lo
    assert lo["dominance_test"] == "does_not_hold", lo
    assert lo["order"] == "not_determined" and lo["last_step"] == "not_determined", lo
    assert lo["not_determined_missing_inputs"] == A.ORDER_MISSING_INPUTS, lo
    assert len(A.ORDER_MISSING_INPUTS) == 3
    assert result["robust_across_named_scenarios"] is False, result
    assert result["standalone_payback_ranking_same_across_named_scenarios"] is False, result
    assert result["order_supported_across_named_scenarios"] is False, result
    assert result["crossover_water_heater_share"] is not None, result
    assert result["crossover_kind"] == "standalone_payback_crossover", result
    assert result["crossover_establishes_installation_order"] is False, result
    assert "does not establish" in result["crossover_note"], result
    return "the payback ranking flips at the low share, and the order there is not_determined, not reversed"


@case
def case_share_robustness_same_ranking_does_not_mean_a_supported_order():
    """The reviewer's shape (issue #321 round 3). Furnace 10000 for 100/yr,
    1000.0 yr standalone. Water heater 4200: 1000/yr at the hi share (4.2
    yr), 10/yr at the lo share (420.0 yr). The water heater ranks first at
    BOTH shares (420 < 1000), so the ranking is the same across scenarios.
    At the lo share it saves less than the furnace (10 < 100): with one year
    between installations and no discounting, furnace-first earns 100 - 10 =
    90 more in that year at the same total cost, so water-heater-first is
    not established. order_status there is not_determined.

    Marginal basis: furnace 3000 for 100/yr, 200.0 yr stated. hi: water
    heater ranks first (4.2 < 200) but costs more (4200 > 3000): not
    determined. lo: furnace ranks first (200 < 420), costs less and saves
    more: supported, furnace then water heater."""
    no_marginal = _fake_share_robustness(
        lambda share: 1000.0 if share >= 0.5 else 10.0,
        furnace_install_usd=10000, furnace_annual_net_savings_usd=100,
        furnace_payback_years=1000.0)
    assert no_marginal["marginal_basis"] is None, no_marginal
    assert no_marginal["robust_across_named_scenarios"] is True, no_marginal
    assert no_marginal["order_supported_across_named_scenarios"] is False, no_marginal
    lo = no_marginal["named_scenarios"]["lo"]
    assert lo["standalone_payback_ranking"] == ["water_heater", "furnace"], lo
    assert (lo["first_step_costs_no_more"], lo["first_step_saves_no_less"]) == (True, False), lo
    assert lo["order"] == "not_determined", lo
    assert no_marginal["named_scenarios"]["hi"]["order"] == ["water_heater", "furnace"]

    with_marginal = _fake_share_robustness(
        lambda share: 1000.0 if share >= 0.5 else 10.0,
        furnace_install_usd=10000, furnace_annual_net_savings_usd=100,
        furnace_payback_years=1000.0,
        furnace_payback_years_marginal=200.0, furnace_install_usd_marginal=3000)
    mb = with_marginal["marginal_basis"]
    assert mb["furnace_payback_years_basis"] == "marginal_over_ac_replacement"
    assert mb["furnace_payback_years"] == 200.0 and mb["furnace_install_usd"] == 3000, mb
    assert mb["named_scenarios"]["hi"]["standalone_payback_ranking"] == ["water_heater", "furnace"]
    assert mb["named_scenarios"]["hi"]["order"] == "not_determined", mb
    assert mb["named_scenarios"]["lo"]["standalone_payback_ranking"] == ["furnace", "water_heater"]
    assert mb["named_scenarios"]["lo"]["order"] == ["furnace", "water_heater"], mb
    assert mb["robust_across_named_scenarios"] is False, mb
    try:
        _fake_share_robustness(
            lambda share: 10.0, furnace_install_usd=10000,
            furnace_annual_net_savings_usd=100, furnace_payback_years=1000.0,
            furnace_payback_years_marginal=200.0)
    except SystemExit as exc:
        assert "marginal-over-AC install cost" in str(exc), exc
    else:
        raise AssertionError("a marginal payback was tested without its install cost")
    return ("an unchanged payback ranking is reported apart from the order: not_determined "
            "where the first step saves less or costs more")


@case
def case_first_step_dominance_on_the_reviewers_21pct_example():
    """Issue #321 round 3, finding 4. At the 21.2% share the water heater
    saves $32.25/yr for $4,200 (130.2 yr) and the furnace $86.66/yr for
    $14,529 (167.7 yr). The water heater has the shorter payback and costs
    less, but saves less: 86.66 - 32.25 = $54.41 a year. With the second
    installation one year later at zero interest both orders cost the same
    and end at the same joint state, and furnace-first is $54.41 ahead. The
    dominance test must not call water-heater-first supported."""
    wh = {"install_usd": 4200, "annual_net_savings_usd": 32.25}
    furnace = {"install_usd": 14529, "annual_net_savings_usd": 86.66}
    assert round(4200 / 32.25, 1) == 130.2 and round(14529 / 86.66, 1) == 167.7
    assert round(86.66 - 32.25, 2) == 54.41
    got = A.first_step_dominance(wh, furnace)
    assert got == {"first_step_costs_no_more": True, "first_step_saves_no_less": False,
                   "dominance_test": "does_not_hold", "order_status": "not_determined",
                   "not_determined_missing_inputs": A.ORDER_MISSING_INPUTS}, got
    other = A.first_step_dominance(furnace, wh)
    assert (other["first_step_costs_no_more"], other["first_step_saves_no_less"]) == (False, True)
    assert other["order_status"] == "not_determined", other
    level = A.first_step_dominance({"install_usd": 100, "annual_net_savings_usd": 5.0},
                                   {"install_usd": 100, "annual_net_savings_usd": 5.0})
    assert level["order_status"] == "supported" and level["not_determined_missing_inputs"] == []
    return "a shorter standalone payback with a smaller saving leaves the order not_determined either way"


# ---------------------------------------------------------------------------
# Finding 1 consequence: tier_interaction_overstatement
# ---------------------------------------------------------------------------
def _flat_hdd_iso(floor_per_day, ann_heat, start, days, hdd_by_day=None):
    """A minimal synthetic iso for tier_interaction_overstatement() (and
    the private helpers it reuses from heat_pump_conversion.py) --
    mirrors test_heat_pump_conversion.py's own hand-built-iso pattern for
    _capacity_capped_days(). `gas_daily` is deliberately omitted (the
    proxy-only day-proportional path, the same legitimate synthetic-test
    case _capacity_capped_days()'s own docstring documents). Uniform HDD
    (1.0/day) unless a caller supplies a specific `hdd_by_day` Series, so
    ann_heat's own daily demand is easy to hand-verify."""
    dates = [start + dt.timedelta(days=i) for i in range(days)]
    if hdd_by_day is None:
        hdd_by_day = pd.Series({d: 1.0 for d in dates})
    return {"hdd_by_day": hdd_by_day, "total_hdd": float(hdd_by_day.sum()),
           "annual_heating_therms": ann_heat, "floor_therms_per_day": floor_per_day}


@case
def case_tier_interaction_overstatement_matches_hand_calc():
    """One period, ONE Gas Service segment (the whole period), hand-
    computable: total=60, allowance=20, $2.00/$2.40. F=45 removed alone
    drops the remaining total (15) BELOW the allowance (its own removal
    region straddles the tier boundary); H=10 removed alone stays entirely
    in the nonbaseline region. Removed jointly (55), the remaining total
    (5) is also below the allowance. Because F's own individual removal
    already reaches into the baseline tier while H's does not, the two
    independent computations both claim credit for part of the SAME
    nonbaseline dollars -- a real, sizeable interaction, unlike a naive
    same-tier-only construction (tried first; when both individual removal
    regions land entirely within the SAME flat tier, sums and joint
    coincide exactly and the scenario doesn't discriminate at all). A
    single-segment period is the segment-level function's degenerate case
    -- it must reduce exactly to this period-level hand calc."""
    statement_date, period = "2025-06-30", "Jun 1, 2025 - Jun 30, 2025"
    baseline_rate, nonbaseline_rate, allowance = 2.0, 2.4, 20.0
    therms = 60.0

    def bill(t):
        base = min(t, allowance)
        nb = max(0.0, t - allowance)
        return base * baseline_rate + nb * nonbaseline_rate

    F, H = 45.0, 10.0
    savings_f = bill(therms) - bill(therms - F)
    savings_h = bill(therms) - bill(therms - H)
    savings_joint = bill(therms) - bill(therms - F - H)
    expected_overstatement = round((savings_f + savings_h) - savings_joint, 2)
    assert expected_overstatement > 0.01, "the fixture must produce a real, positive interaction"

    periods_df = _make_periods_df([(statement_date, period, therms, 999.0, allowance)])
    detail = _single_segment_detail(
        statement_date, period, period_days=30, therms=therms,
        baseline_rate=baseline_rate, nonbaseline_rate=nonbaseline_rate,
        energy_rate=0.5, other_fees_rate=0.12)
    # floor_per_day=1.5 x 30 days = F=45.0; ann_heat=10 spread uniformly
    # over the same 30 days = H=10.0 -- both well under their own daily
    # capacity ceilings (checked: floor cap 60/30=2.0 >= 1.5; heating cap
    # 60/30-1.5=0.5 >= 10/30=0.333), so neither is capped below target.
    iso = _flat_hdd_iso(floor_per_day=1.5, ann_heat=H, start=dt.date(2025, 6, 1), days=30)

    with _GasDetailFixture(periods_df, detail):
        result = A.tier_interaction_overstatement(iso, n_trailing=1)
    assert abs(result["overstatement_usd"] - expected_overstatement) < 0.01, (
        result["overstatement_usd"], expected_overstatement)
    return f"tier_interaction_overstatement (single-segment) matches a hand-computed interaction of ${expected_overstatement}"


@case
def case_tier_interaction_overstatement_zero_when_period_stays_in_baseline():
    """A period that never leaves the baseline tier even after both
    removals has NO interaction (the rate is flat there, so independent
    and joint savings coincide exactly) -- proves this function does not
    report a spurious nonzero gap when none exists."""
    statement_date, period = "2025-06-30", "Jun 1, 2025 - Jun 30, 2025"
    therms, allowance = 15.0, 20.0
    periods_df = _make_periods_df([(statement_date, period, therms, 999.0, allowance)])
    detail = _single_segment_detail(
        statement_date, period, period_days=30, therms=therms,
        baseline_rate=2.0, nonbaseline_rate=2.4, energy_rate=0.5, other_fees_rate=0.12)
    # floor_per_day=0.1 x 30 = F=3.0; ann_heat=4.0 uniform over 30 days = H=4.0.
    iso = _flat_hdd_iso(floor_per_day=0.1, ann_heat=4.0, start=dt.date(2025, 6, 1), days=30)
    with _GasDetailFixture(periods_df, detail):
        result = A.tier_interaction_overstatement(iso, n_trailing=1)
    assert abs(result["overstatement_usd"]) < 0.01, result
    return "no interaction is reported when a period never reaches the nonbaseline tier"


@case
def case_tier_interaction_overstatement_segment_level_diverges_from_period_level_hand_calc():
    """Finding 3 (Codex `review` pass, issue #20 round 4): a hand-worked,
    TWO-segment period (a real shape this household's own corpus has --
    e.g. 2025-01-29's real bill splits 5 days at one Gas Service rate, 27
    at another, bill_gas_detail.csv) where the segment-level answer and a
    period-blended-rate answer genuinely DIFFER, proving the granularity
    choice is not cosmetic.

    Segment 0 (5 days, cheap rate $1.00/$1.20): F=7.5, H=0 -- no
    interaction possible (H=0). Segment 1 (25 days, expensive rate
    $2.50/$3.00, allowance 40.0, own total 75.0): F=37.5 alone drops the
    remaining total (37.5) BELOW the allowance (interaction-triggering);
    H=20.0 alone leaves it (55.0) ABOVE the allowance; jointly (17.5) also
    below -- the same interaction SHAPE as the classic hand example above,
    reproduced here entirely within one segment. Total period: F=45.0,
    H=20.0, T=90.0, allowance=48.0 (matching the segment totals exactly by
    day-proportion). A NAIVE period-BLENDED computation (a single rate
    averaged across the two segments, the retired approach) computes a
    DIFFERENT overstatement on the SAME F/H/T/allowance -- checked below,
    not assumed."""
    statement_date, period = "2025-06-30", "Jun 1, 2025 - Jun 30, 2025"
    therms, allowance = 90.0, 48.0
    periods_df = _make_periods_df([(statement_date, period, therms, 999.0, allowance)])
    detail = _gas_detail_rows(
        statement_date, period,
        gas_service=[(5, 1.0, 1.2), (25, 2.5, 3.0)], gas_energy=[(30, 0.0)],
        other_fees=[(therms, 0.0)])
    # floor_per_day=1.5 x 30 = F=45.0 total (F_seg0=7.5, F_seg1=37.5).
    # Heating placed ONLY in segment 1's own 25 days (hdd=0 on segment 0's
    # own days) -- ann_heat=20 spread uniformly over those 25 days.
    dates = [dt.date(2025, 6, 1) + dt.timedelta(days=i) for i in range(30)]
    hdd_by_day = pd.Series({d: (0.0 if i < 5 else 1.0) for i, d in enumerate(dates)})
    iso = _flat_hdd_iso(floor_per_day=1.5, ann_heat=20.0, start=dt.date(2025, 6, 1),
                        days=30, hdd_by_day=hdd_by_day)

    with _GasDetailFixture(periods_df, detail):
        result = A.tier_interaction_overstatement(iso, n_trailing=1)

    # Segment-level hand calc on the day-count shares of the period's
    # billed therms and allowance.
    def bill(t, a, br, nbr):
        return min(t, a) * br + max(0.0, t - a) * nbr

    t_s0, a_s0, F_s0, H_s0 = 15.0, 8.0, 7.5, 0.0
    t_s1, a_s1, F_s1, H_s1 = 75.0, 40.0, 37.5, 20.0
    seg0_gap = ((bill(t_s0, a_s0, 1.0, 1.2) - bill(t_s0 - F_s0, a_s0, 1.0, 1.2))
               + (bill(t_s0, a_s0, 1.0, 1.2) - bill(t_s0 - H_s0, a_s0, 1.0, 1.2))
               - (bill(t_s0, a_s0, 1.0, 1.2) - bill(t_s0 - F_s0 - H_s0, a_s0, 1.0, 1.2)))
    seg1_gap = ((bill(t_s1, a_s1, 2.5, 3.0) - bill(t_s1 - F_s1, a_s1, 2.5, 3.0))
               + (bill(t_s1, a_s1, 2.5, 3.0) - bill(t_s1 - H_s1, a_s1, 2.5, 3.0))
               - (bill(t_s1, a_s1, 2.5, 3.0) - bill(t_s1 - F_s1 - H_s1, a_s1, 2.5, 3.0)))
    expected_segment_level = round(seg0_gap + seg1_gap, 2)
    assert abs(result["overstatement_usd"] - expected_segment_level) < 0.01, (
        result["overstatement_usd"], expected_segment_level)

    # The RETIRED period-blended computation: a single (day-weighted
    # average) rate for the whole period, applied to the SAME period
    # totals (F=45.0, H=20.0, T=90.0, allowance=48.0).
    br_blend = (5 * 1.0 + 25 * 2.5) / 30
    nbr_blend = (5 * 1.2 + 25 * 3.0) / 30
    F, H, T = 45.0, 20.0, 90.0
    naive_gap = ((bill(T, allowance, br_blend, nbr_blend) - bill(T - F, allowance, br_blend, nbr_blend))
                + (bill(T, allowance, br_blend, nbr_blend) - bill(T - H, allowance, br_blend, nbr_blend))
                - (bill(T, allowance, br_blend, nbr_blend) - bill(T - F - H, allowance, br_blend, nbr_blend)))
    naive_period_level = round(naive_gap, 2)

    assert abs(expected_segment_level - naive_period_level) > 0.5, (
        "the fixture must make segment-level and period-blended bases "
        "genuinely diverge, not agree by coincidence",
        expected_segment_level, naive_period_level)
    assert abs(result["overstatement_usd"] - naive_period_level) > 0.5, (
        result["overstatement_usd"], naive_period_level)
    return (f"segment-level overstatement (${expected_segment_level}) genuinely diverges "
           f"from the retired period-blended basis (${naive_period_level}) on a real "
           "mid-cycle-rate-change period shape")


@case
def case_tier_interaction_overstatement_segment_level_diverges_from_period_level_on_real_archive():
    """The same divergence check as above, but end to end on this
    household's OWN real gas corpus rather than a synthetic fixture:
    bill_gas_detail.csv records a genuine mid-cycle Gas Service rate
    change on 9 of this household's 25 real periods (e.g. 2025-01-29: 5
    days at $1.56901/$1.87417, 27 days at $1.61980/$1.91783 -- two
    different REAL billed rates inside one statement), several of which
    fall inside the trailing-12 window this script's headline figures use.
    Reconstructs the RETIRED period-level formula inline from the SAME
    per-period F/H figures (floor_savings_by_period()'s own rows,
    heat_pump_conversion.gas_savings_by_period()'s own rows) and confirms
    the two bases give genuinely different totals on the real archive --
    this was a live bug on this household's own data, not a hypothetical
    one."""
    _require_archive()
    iso = hpc.isolate_heating_therms()
    result = A.tier_interaction_overstatement(iso)

    floor_rows, _, _ = A.floor_savings_by_period(iso)
    hpc_rows, _, _, _ = hpc.gas_savings_by_period(iso)
    heat_by_date = {r["statement_date"]: r["heating_therms_attributed"] for r in hpc_rows}
    periods = pd.read_csv(hpc.GAS_PERIODS_CSV)
    by_date = periods.set_index(periods["statement_date"].astype(str))

    def bill(t, allowance, br, nbr):
        base = min(t, allowance)
        nb = max(0.0, t - allowance)
        nbr = br if (nbr is None or pd.isna(nbr)) else nbr
        return base * br + nb * nbr

    naive_independent_sum, naive_joint = 0.0, 0.0
    for r in floor_rows:
        dstr = r["statement_date"]
        if dstr not in by_date.index or dstr not in heat_by_date:
            continue
        prow = by_date.loc[dstr]
        T = float(prow["therms"])
        allowance = float(prow["baseline_allowance_therms"])
        br, nbr = float(prow["baseline_rate"]), prow["nonbaseline_rate"]
        F, H = r["floor_therms_attributed"], heat_by_date[dstr]
        b_T = bill(T, allowance, br, nbr)
        savings_f = b_T - bill(max(0.0, T - F), allowance, br, nbr)
        savings_h = b_T - bill(max(0.0, T - H), allowance, br, nbr)
        savings_joint = b_T - bill(max(0.0, T - F - H), allowance, br, nbr)
        naive_independent_sum += savings_f + savings_h
        naive_joint += savings_joint
    naive_period_level_overstatement = round(naive_independent_sum - naive_joint, 2)

    assert abs(result["overstatement_usd"] - naive_period_level_overstatement) > 0.01, (
        "segment-level and period-level bases must genuinely diverge on "
        "this household's real archive (it has real mid-cycle Gas Service "
        f"rate changes), not agree by coincidence: segment-level "
        f"${result['overstatement_usd']}, period-level "
        f"${naive_period_level_overstatement}")
    return (f"segment-level tier_interaction_overstatement (${result['overstatement_usd']}) "
           f"genuinely diverges from the retired period-blended basis "
           f"(${naive_period_level_overstatement}) on this household's own real archive")


@case
def case_tier_interaction_overstatement_fails_closed_on_missing_nonbaseline_rate():
    """Silent-failure-hunter finding, issue #20 round 6: a prior version of
    this function's own local bill(t) helper silently fell back to pricing
    EVERYTHING at baseline_rate whenever a segment's own nonbaseline_rate
    was missing, with NO tolerance check and no fail-closed guard at all --
    unlike _priced_at_top_of_ladder()/_gas_service_segment_tier_cost(),
    which this function is supposed to validate against, both of which fail
    closed on a large overflow. A single segment (baseline_allowance=5.0,
    nonbaseline_rate=None) with F=30 (floor_per_day=1.0 x 30 days) and H=20
    (ann_heat=20 uniform over 30 days) forces a real overflow of 30-ish
    therms into the nonbaseline tier with no rate to price it at -- far
    past FLOOR_ESTIMATION_TOLERANCE_THERMS (0.5). This must raise
    SystemExit, not silently return a near-zero/wrong correction for the
    segment. This test would NOT have PASSED against the pre-fix code
    (its own unconditional nbr_eff=baseline_rate fallback would have
    returned a real, silently-wrong dollar figure here instead of
    raising)."""
    statement_date, period = "2025-06-30", "Jun 1, 2025 - Jun 30, 2025"
    therms, allowance = 60.0, 5.0
    periods_df = _make_periods_df([(statement_date, period, therms, 999.0, allowance)])
    detail = _gas_detail_rows(
        statement_date, period, gas_service=[(30, 2.0, None)], gas_energy=[(30, 0.0)],
        other_fees=[(therms, 0.0)])
    # floor_per_day=1.0 x 30 = F=30.0; ann_heat=20 uniform over 30 days = H=20.0.
    iso = _flat_hdd_iso(floor_per_day=1.0, ann_heat=20.0, start=dt.date(2025, 6, 1), days=30)
    with _GasDetailFixture(periods_df, detail):
        try:
            A.tier_interaction_overstatement(iso, n_trailing=1)
            raise AssertionError(
                "a large overflow against a segment with no nonbaseline_rate "
                "was silently accepted instead of failing closed")
        except SystemExit as e:
            assert "nonbaseline" in str(e), e
    return ("tier_interaction_overstatement fails closed, rather than silently "
           "pricing at baseline_rate, when a real overflow exceeds the tolerance "
           "on a segment with no nonbaseline_rate")


# ---------------------------------------------------------------------------
# Finding 1 (round 2): joint_electric_cost_scenario / electric_interaction_
# overstatement -- the ELECTRIC-side counterpart to tier_interaction_
# overstatement above. A first version of the Finding-1 fix (issue #20
# round 1) corrected only the GAS side; Codex adversarial review round 2
# found the electric side was still summing two independently-rebilled
# scenarios, letting both conversions claim the same exported solar kWh.
# ---------------------------------------------------------------------------
def _rebill_with_added_series(d, series):
    """The SAME solar-absorb-first-then-grid-import netting and rates.
    bill_nem() re-bill pattern joint_electric_cost_scenario() and every
    other electric-cost-scenario function in this module use, run here by
    hand (not calling production code) so the hand-worked test below can
    independently derive the "naive sum of two independent rebills" side
    of the comparison without depending on the function being tested."""
    base = R.bill_nem(d, imp="Consumption", exp="Generation")
    absorbed = pd.concat([d["Generation"], series], axis=1).min(axis=1)
    remainder = series - absorbed
    f = d.copy()
    f["Generation"] = d["Generation"] - absorbed
    f["Consumption"] = d["Consumption"] + remainder
    new_bill = R.bill_nem(f, imp="Consumption", exp="Generation")
    return new_bill - base, float(absorbed.sum())


def _joint_interaction_inputs(export_kwh):
    """Ten winter days, with each added load exactly 0.5 kWh per interval."""
    d = _synthetic_frame(n_days=10)
    d["Generation"] = export_kwh
    cop = 3.5
    ann_target_kwh = 480.0
    dates = sorted(d["dt"].dt.date.unique())
    furnace_iso = {
        "hdd_by_day": {day: 1.0 for day in dates},
        "total_hdd": float(len(dates)),
        "annual_heating_therms": ann_target_kwh * cop / (hpc.KWH_PER_THERM * hpc.FURNACE_AFUE),
    }
    furnace_added, _, _ = hpc.build_hp_load_series(d, furnace_iso, cop)
    wh_added, _ = A.build_wh_load_series(d, ann_target_kwh)
    assert len(d) == 960
    assert np.allclose(furnace_added["uniform"], 0.5, atol=1e-12)
    assert np.allclose(wh_added["uniform"], 0.5, atol=1e-12)
    return d, furnace_iso, cop, ann_target_kwh, furnace_added["uniform"], wh_added["uniform"]


@case
def case_joint_electric_cost_is_additive_inside_the_linear_region():
    """Physical solar overlap alone does not imply a positive dollar gap.

    Import 0.1 exceeds export 0.05 before either load. All monthly buckets
    and physical intervals remain positive, so each added kWh costs allin().
    Independent cases each absorb the same 48 kWh, but joint billing is linear.
    """
    d, iso, cop, wh_kwh, furnace_added, wh_added = _joint_interaction_inputs(0.05)
    furnace_increase, furnace_absorbed = _rebill_with_added_series(d, furnace_added)
    wh_increase, wh_absorbed = _rebill_with_added_series(d, wh_added)
    joint = A.joint_electric_cost_scenario(d, iso, cop, wh_kwh)
    expected_joint = sum(R.allin(s, p) for s, p in zip(d["seas"], d["p"]))
    assert abs(furnace_increase + wh_increase - expected_joint) < 1e-9
    assert joint["electric_cost_increase_usd"] == round(expected_joint, 2), joint
    assert joint["solar_absorbed_kwh"] == 48, joint
    assert abs(furnace_absorbed + wh_absorbed - 96.0) < 1e-9
    assert joint["combined_added_kwh"] == 960, joint
    return "linear positive-net region has zero dollar interaction despite physical solar overlap"


@case
def case_joint_electric_cost_crosses_zero_with_a_hand_derived_gap():
    """Keep a strict regression guard where the bill is actually nonlinear.

    Each interval starts at -0.75 net kWh (0.1 import, 0.85 export). Either
    0.5-kWh load alone stays at -0.25; together they reach +0.25. Every row in
    a monthly TOU bucket shares that sign. The independent sum costs credit()
    per interval; joint costs 0.75*credit()+0.25*energy()+0.25*NBC. Their gap is
    0.25*(energy()-credit()+NBC), derived from both zero boundaries, not from
    the function under test or a copied dollar result.
    """
    d, iso, cop, wh_kwh, furnace_added, wh_added = _joint_interaction_inputs(0.85)
    furnace_increase, furnace_absorbed = _rebill_with_added_series(d, furnace_added)
    wh_increase, wh_absorbed = _rebill_with_added_series(d, wh_added)
    expected_naive = sum(R.credit(s, p) for s, p in zip(d["seas"], d["p"]))
    expected_gap = sum(0.25 * (R.energy(s, p) - R.credit(s, p) + R.NBC)
                       for s, p in zip(d["seas"], d["p"]))
    expected_joint = expected_naive + expected_gap
    assert expected_gap > 0.01
    assert abs(furnace_increase + wh_increase - expected_naive) < 1e-9
    joint = A.joint_electric_cost_scenario(d, iso, cop, wh_kwh)
    assert joint["electric_cost_increase_usd"] == round(expected_joint, 2), joint
    assert joint["electric_cost_increase_usd"] > round(expected_naive, 2) + 0.01
    assert joint["solar_absorbed_kwh"] == 816, joint
    assert abs(furnace_absorbed + wh_absorbed - 960.0) < 1e-9
    assert joint["combined_added_kwh"] == 960, joint
    return (f"boundary gap ${expected_gap:.4f} is derived from energy-credit+NBC; "
            f"joint ${joint['electric_cost_increase_usd']:.2f} exceeds independent "
            f"${expected_naive:.2f} while absorbing solar once")


@case
def case_electric_interaction_overstatement_matches_hand_calc():
    """Report zero in the linear region and the derived positive boundary gap."""
    for export_kwh in (0.05, 0.85):
        d, iso, cop, wh_kwh, furnace_added, wh_added = _joint_interaction_inputs(export_kwh)
        furnace_increase, _ = _rebill_with_added_series(d, furnace_added)
        wh_increase, _ = _rebill_with_added_series(d, wh_added)
        joint = A.joint_electric_cost_scenario(d, iso, cop, wh_kwh)
        result = A.electric_interaction_overstatement(
            wh_electric_increase_usd=round(wh_increase, 2),
            furnace_electric_increase_usd=round(furnace_increase, 2),
            joint_electric_increase_usd=joint["electric_cost_increase_usd"])
        hand_gap = (sum(0.25 * (R.energy(s, p) - R.credit(s, p) + R.NBC)
                        for s, p in zip(d["seas"], d["p"])) if export_kwh == 0.85 else 0.0)
        individual = 0.5 * sum(
            (R.credit(s, p) if export_kwh == 0.85 else R.allin(s, p))
            for s, p in zip(d["seas"], d["p"]))
        # This reporting helper receives separately rounded input costs.
        # Derive those cents from the tariff, not from the helper's result.
        expected = round(round(2 * individual + hand_gap, 2)
                         - 2 * round(individual, 2), 2)
        assert result["overstatement_usd"] == expected, (result, expected)
        if export_kwh == 0.85:
            assert result["overstatement_usd"] > 0, result
    return "interaction helper reports zero for the linear case and the hand-derived positive boundary gap"


@case
def case_joint_electric_cost_scenario_conserves_energy():
    d = _synthetic_frame(n_days=5)
    cop = 3.5
    dates = sorted(d["dt"].dt.date.unique())
    furnace_iso = {
        "hdd_by_day": {day: 1.0 for day in dates},
        "total_hdd": float(len(dates)),
        "annual_heating_therms": 50.0,
    }
    ann_wh_kwh = 200.0
    result = A.joint_electric_cost_scenario(d, furnace_iso, cop, ann_wh_kwh)
    expected_total = result["furnace_added_kwh"] + result["water_heater_added_kwh"]
    assert abs(result["combined_added_kwh"] - expected_total) <= 1, result
    assert result["solar_absorbed_kwh"] <= result["combined_added_kwh"]
    return "joint_electric_cost_scenario conserves energy across the combined furnace + water-heater series"


@case
def case_build_threads_the_capped_daily_shape_into_the_joint_furnace_rebill():
    """Issue #127: build()'s own furnace_iso must carry the SAME capacity-
    capped daily heating shape heat_pump_conversion.json's own payback
    figures were built from (issue #119) -- proven here by confirming the
    ACTUAL joint furnace-added-load placement build() produces on the real
    archive differs from what the pre-#127 (uncapped) formula would still
    give on the SAME furnace_iso, not merely that the key is present and
    unused.

    Also pins the cross-file reconciliation check build() now runs: the
    per-day shape recomputed here via HPC.gas_savings_by_period(iso) must
    reproduce heat_pump_conversion.json's own committed
    reconciled_heating_therms_yr, which build() itself already checks and
    would raise SystemExit on if the two artifacts were regenerated from
    different private data (see the two negative-test cases immediately
    below, which prove each of build()'s own two guards actually fires --
    Codex `review`, issue #127 round 2: neither guard had a test proving it
    could ever trip)."""
    _require_archive()
    out = A.build()
    joint = out["joint_electric_cost_scenario"]

    iso = hpc.isolate_heating_therms()
    hpc_data = json.load(open(os.path.join(A.DATA, "heat_pump_conversion.json")))
    day_gas_rows, _, _, day_heat_therms = hpc.gas_savings_by_period(iso)
    reconciled = round(sum(r["heating_therms_attributed"] for r in day_gas_rows), 2)
    # exact agreement expected -- both sides compute the identical
    # expression over what should be the same rows (issue #127 round 2: a
    # tolerance borrowed from issue #119's own, structurally different,
    # comparison let a real drift pass silently)
    assert reconciled == hpc_data["reconciled_heating_therms_yr"], (
        reconciled, hpc_data["reconciled_heating_therms_yr"])

    d = hpc.BR.load()
    furnace_cop = hpc.COP_SCENARIOS["central_3.5"]
    furnace_iso_capped = {**iso, "annual_heating_therms": reconciled,
                          "capped_heat_by_day": day_heat_therms}
    furnace_iso_uncapped = {**iso, "annual_heating_therms": reconciled}
    added_capped, _, _ = hpc.build_hp_load_series(d, furnace_iso_capped, furnace_cop)
    added_uncapped, _, _ = hpc.build_hp_load_series(d, furnace_iso_uncapped, furnace_cop)
    # the two placements must genuinely differ on this household's real
    # data (capping binds on real days -- confirmed by issue #119's own
    # review), not coincide -- otherwise this test could not tell a correct
    # fix from a silently-unused capped_heat_by_day key
    assert not added_capped["uniform"].equals(added_uncapped["uniform"]), (
        "capped and uncapped furnace placements are identical on the real "
        "archive -- this fixture can no longer prove capped_heat_by_day is "
        "actually taking effect")

    # the ACTUAL joint scenario build() produced must match the capped
    # placement's own bill, not the uncapped one -- replicate build()'s own
    # ann_wh_kwh_headline computation exactly (the SAME headline UEF, the
    # SAME floor_therms_annual source) so this is a like-for-like rebill,
    # not a different water-heater load.
    _, _, floor_therms_annual = A.floor_savings_by_period(iso)
    ann_wh_kwh_headline = (floor_therms_annual * hpc.KWH_PER_THERM * A.GAS_WH_UEF
                           / A.HPWH_UEF_SCENARIOS["central_3.88"])
    capped_joint = A.joint_electric_cost_scenario(
        d, furnace_iso_capped, furnace_cop, ann_wh_kwh_headline)
    uncapped_joint = A.joint_electric_cost_scenario(
        d, furnace_iso_uncapped, furnace_cop, ann_wh_kwh_headline)
    assert round(joint["electric_cost_increase_usd"], 2) == round(capped_joint["electric_cost_increase_usd"], 2), (
        joint, capped_joint)
    assert capped_joint["electric_cost_increase_usd"] != uncapped_joint["electric_cost_increase_usd"], (
        "capped and uncapped joint rebills cost identically -- capped_heat_by_day "
        "is not actually changing the billed outcome")
    return ("build()'s own joint furnace rebill matches the capacity-capped daily "
           "placement, confirmed to genuinely differ from the pre-#127 uncapped one "
           "on this household's real data")


def _hpc_json_path(dir_):
    return os.path.join(dir_, "heat_pump_conversion.json")


def _staged_hpc_json(td, mutate):
    """Copy the REAL committed heat_pump_conversion.json into a temp DATA
    dir, apply `mutate` to the loaded dict, and write it back -- used by
    both negative tests below so each can corrupt exactly one field without
    touching the real committed artifact."""
    real_path = os.path.join(A.DATA, "heat_pump_conversion.json")
    data = json.load(open(real_path))
    mutate(data)
    with open(_hpc_json_path(td), "w") as fh:
        json.dump(data, fh)


@case
def case_build_fails_closed_on_a_stale_reconciled_heating_therms():
    """Issue #127, Codex `review` round 2: the therms-total guard must
    actually fire on a real drift, not merely agree with itself on
    unmodified data (a tautology that proves nothing). Corrupts ONLY
    reconciled_heating_therms_yr in a staged copy of the real artifact by
    an amount well outside legitimate float noise, and confirms build()
    raises SystemExit naming the mismatch rather than silently proceeding
    with a hybrid furnace_iso (stale annual_heating_therms, fresh
    capped_heat_by_day)."""
    _require_archive()
    real_data_a = A.DATA
    with tempfile.TemporaryDirectory() as td:
        _staged_hpc_json(td, lambda d: d.__setitem__(
            "reconciled_heating_therms_yr", d["reconciled_heating_therms_yr"] + 0.5))
        A.DATA = td
        try:
            try:
                A.build()
                raise AssertionError(
                    "a 0.5-therm-stale reconciled_heating_therms_yr was silently accepted")
            except SystemExit as e:
                assert "disagrees with heat_pump_" in str(e), e
        finally:
            A.DATA = real_data_a
    return "build() fails closed on a stale reconciled_heating_therms_yr, not silently accepted"


@case
def case_build_fails_closed_on_a_stale_furnace_electric_cost_with_matching_therms_total():
    """Issue #127, Codex `review` round 2 (the harder case): a stale
    artifact whose reconciled_heating_therms_yr still happens to agree
    (redistributed across different days, same annual total) must still be
    caught -- this is exactly the gap the therms-only guard above cannot
    close, which is why build() also recomputes the furnace's own dollar
    figure directly. Corrupts ONLY annual_electric_cost_increase_usd,
    leaving reconciled_heating_therms_yr untouched so the first guard
    passes and only the second is exercised."""
    _require_archive()
    real_data_a = A.DATA
    with tempfile.TemporaryDirectory() as td:
        def mutate(d):
            central = d["payback"]["central_3.5"]
            central["annual_electric_cost_increase_usd"] = round(
                central["annual_electric_cost_increase_usd"] + 1.00, 2)
        _staged_hpc_json(td, mutate)
        A.DATA = td
        try:
            try:
                A.build()
                raise AssertionError(
                    "a $1.00-stale furnace annual_electric_cost_increase_usd was "
                    "silently accepted despite the therms total still reconciling")
            except SystemExit as e:
                assert "recomputed furnace electric cost increase" in str(e), e
        finally:
            A.DATA = real_data_a
    return ("build() fails closed on a stale furnace electric cost even when the "
           "therms total still reconciles, proving the second guard is load-bearing")


@case
def case_sequencing_applies_the_electric_interaction_correction():
    """The electric-side counterpart to case_sequencing_applies_the_tier_
    interaction_correction: complete_transition_payback's own combined
    savings must ALSO subtract electric_interaction_overstatement_usd, not
    just tier_interaction_overstatement_usd -- proves the Finding-1 round-2
    correction is actually wired into sequencing_and_paybacks, not just
    computed and discarded."""
    electric_interaction = {
        "overstatement_usd": 10.0, "wh_independent_electric_increase_usd": 0.0,
        "furnace_independent_electric_increase_usd": 0.0,
        "independent_sum_electric_increase_usd": 0.0, "joint_electric_increase_usd": 10.0,
        "note": "test fixture: $10 electric interaction",
    }
    result = A.sequencing_and_paybacks(
        fixed_charge_verdict_is_zero=True,
        wh_install_usd=4000, wh_annual_net_savings_usd=200, wh_payback_years=20.0,
        furnace_install_usd=14000, furnace_annual_net_savings_usd=50,
        furnace_payback_years=280.0, tier_interaction=_ZERO_INTERACTION,
        electric_interaction=electric_interaction)
    ct = result["complete_transition_payback"]
    assert abs(ct["naive_summed_annual_net_savings_usd"] - 250) < 0.01, ct
    assert abs(ct["combined_annual_net_savings_usd"] - 240) < 0.01, ct  # 250 - 10
    assert ct["electric_interaction_overstatement_usd"] == 10.0, ct
    return "a nonzero electric-interaction overstatement is subtracted from the naive summed savings"


@case
def case_sequencing_applies_both_interaction_corrections_together():
    """Both the gas-side and electric-side corrections must apply
    simultaneously, without double-applying or clobbering each other --
    proves the two corrections are genuinely independent subtractions."""
    tier_interaction = {"overstatement_usd": 15.0, "gas_service_independent_sum_usd": 0.0,
                        "gas_service_joint_removal_usd": 0.0, "by_period": [],
                        "note": "test fixture: $15 gas interaction"}
    electric_interaction = {
        "overstatement_usd": 10.0, "wh_independent_electric_increase_usd": 0.0,
        "furnace_independent_electric_increase_usd": 0.0,
        "independent_sum_electric_increase_usd": 0.0, "joint_electric_increase_usd": 10.0,
        "note": "test fixture: $10 electric interaction",
    }
    result = A.sequencing_and_paybacks(
        fixed_charge_verdict_is_zero=True,
        wh_install_usd=4000, wh_annual_net_savings_usd=200, wh_payback_years=20.0,
        furnace_install_usd=14000, furnace_annual_net_savings_usd=50,
        furnace_payback_years=280.0, tier_interaction=tier_interaction,
        electric_interaction=electric_interaction)
    ct = result["complete_transition_payback"]
    assert abs(ct["naive_summed_annual_net_savings_usd"] - 250) < 0.01, ct
    assert abs(ct["combined_annual_net_savings_usd"] - 225) < 0.01, ct  # 250 - 15 - 10
    return "gas-side and electric-side interaction corrections both apply together, additively"


# ---------------------------------------------------------------------------
# Finding 2: water_heater_share_sensitivity / floor_savings_by_period's own
# water_heater_share parameter
# ---------------------------------------------------------------------------
@case
def case_floor_savings_by_period_water_heater_share_scales_floor_per_day():
    """A share of 0.5 must roughly halve the floor's own attributed
    therms relative to share=1.0 on the SAME fixture (not exactly half,
    since the period-level real-total cap can bind differently, but close
    on an uncapped period) -- proves the parameter actually reaches
    _floor_capped_days's own floor_per_day, not silently ignored."""
    with tempfile.TemporaryDirectory() as td:
        tmp = pathlib.Path(td)
        with _GasWeatherFixture(tmp, floor=0.4, slope=0.15, days=365):
            iso = hpc.isolate_heating_therms()
            period = "Jun 1, 2025 - Jun 30, 2025"
            periods_df = pd.DataFrame([{
                "statement_date": "2025-06-30", "period": period,
                "period_end_month": "jun 2025", "therms": 60.0,
                "total_gas_service": 30.0, "billed_amount": 30.0,
                "baseline_rate": 2.0, "nonbaseline_rate": 2.4,
                "baseline_allowance_therms": 11.0, "gas_energy_charge_rate": 0.5,
                "other_fees_rate": 0.12,
            }])
            detail = _single_segment_detail(
                "2025-06-30", period, period_days=30, therms=60.0,
                baseline_rate=2.0, nonbaseline_rate=2.4, energy_rate=0.5,
                other_fees_rate=0.12)
            with _GasDetailFixture(periods_df, detail):
                _, _, full = A.floor_savings_by_period(iso, n_trailing=1, water_heater_share=1.0)
                _, _, half = A.floor_savings_by_period(iso, n_trailing=1, water_heater_share=0.5)
    assert abs(half - full * 0.5) < 0.01, (full, half)
    return f"water_heater_share=0.5 gives half the floor therms of share=1.0 ({half} vs {full})"


def _twelve_monthly_periods(therms=20.0, billed=50.0, allowance=11.0,
                            baseline_rate=2.0, nonbaseline_rate=2.4,
                            energy_rate=0.5, other_fees_rate=0.12, year=2025):
    """Twelve consecutive real-date-range monthly gas periods (calendar year
    `year`), one Gas Service segment each -- enough for floor_savings_by_
    period()'s own default n_trailing=12 to run archive-independently.
    Mirrors the hand-calc fixtures above but at fixture-building scale (a
    full trailing-12-period run, not one hand-worked period), needed
    because water_heater_share_sensitivity() calls floor_savings_by_period()
    three times, once per named share."""
    rows, detail = [], []
    for m in range(1, 13):
        start = dt.date(year, m, 1)
        end_day = calendar.monthrange(year, m)[1]
        end = dt.date(year, m, end_day)
        period_str = f"{start.strftime('%b %d, %Y')} - {end.strftime('%b %d, %Y')}"
        statement_date = (end + dt.timedelta(days=3)).isoformat()
        rows.append((statement_date, period_str, therms, billed, allowance))
        detail += _single_segment_detail(
            statement_date, period_str, period_days=end_day, therms=therms,
            baseline_rate=baseline_rate, nonbaseline_rate=nonbaseline_rate,
            energy_rate=energy_rate, other_fees_rate=other_fees_rate)
    return _make_periods_df(rows), detail


def _annual_window_fixture():
    old, detail = _twelve_monthly_periods()
    future, future_detail = _twelve_monthly_periods(
        therms=200.0, billed=900.0, year=2026)
    # Keep only the first new statement; even one append must not move the year.
    extra = future.iloc[:1]
    extra_date = extra.iloc[0]["statement_date"]
    dates = list(old["statement_date"])
    expanded = pd.concat([extra, old.iloc[::-1]], ignore_index=True)
    expanded_detail = detail + [r for r in future_detail
                                if r["statement_date"] == extra_date]
    hdd = pd.Series(1.0, index=[dt.date(2025, 1, 1) + dt.timedelta(days=i)
                                for i in range(365)])
    iso = {"annual_total_therms": 240.0,
           "hdd_regression": {"heating_therms_yr": 73.0, "floor_therms_yr": 167.0},
           "floor_therms_per_day": 0.4, "annual_heating_therms": 73.0,
           "total_hdd": 365.0, "hdd_by_day": hdd}
    return old, detail, expanded, expanded_detail, dates, iso


@case
def case_gas_bill_cross_check_does_not_roll_when_new_statements_arrive():
    old, detail, expanded, extra_detail, dates, iso = _annual_window_fixture()
    with _GasDetailFixture(expanded, extra_detail, statement_dates=dates):
        result = A.gas_end_use_enumeration(iso)["independent_bill_cross_check"]
    # Twelve selected statements each contain 20 therms; the new one has 200.
    assert result["trailing_12_statement_therms"] == 240.0, result
    assert result["pct_difference"] == 0.0, result
    return "a newer 200-therm bill cannot replace a selected 20-therm bill"


@case
def case_floor_savings_keep_the_pinned_year_after_append():
    old, detail, expanded, extra_detail, dates, iso = _annual_window_fixture()
    with _GasDetailFixture(old, detail, statement_dates=dates):
        before = A.floor_savings_by_period(iso)
    # Floor = .4 * 365 = 146 therms. Each month first removes 9 therms at
    # $2.40 and the rest at $2.00, plus $.62/therm in flat charges.
    assert before[1:] == (425.72, 146.0), before
    with _GasDetailFixture(expanded, extra_detail, statement_dates=dates):
        after = A.floor_savings_by_period(iso)
        last = A.floor_savings_by_period(iso, n_trailing=1)
    assert after == before, (before, after)
    assert [r["statement_date"] for r in last[0]] == ["2026-01-03"], last
    assert last[2] == 12.4, last
    return "annual floor dollars/therms and selected-year suffix survive append and row reorder"


@case
def case_tier_interaction_keeps_the_pinned_year_after_append():
    old, detail, expanded, extra_detail, dates, iso = _annual_window_fixture()
    with _GasDetailFixture(old, detail, statement_dates=dates):
        before = A.tier_interaction_overstatement(iso)
    # Both independent removals claim the same $.40 tier premium on all
    # 73 heating therms, so the combined correction is $29.20.
    assert before["overstatement_usd"] == 29.2, before
    with _GasDetailFixture(expanded, extra_detail, statement_dates=dates):
        after = A.tier_interaction_overstatement(iso)
    assert after == before, (before, after)
    return "the joint gas correction keeps all selected heating months after append"


def _expect_bad_annual_scope(periods, detail, dates, iso, diagnosis):
    with _GasDetailFixture(periods, detail, statement_dates=dates):
        for consumer in (A.gas_end_use_enumeration, A.floor_savings_by_period,
                         A.tier_interaction_overstatement):
            try:
                consumer(iso)
            except SystemExit as exc:
                assert diagnosis in str(exc).lower(), str(exc)
                assert "2025-02-03" in str(exc), str(exc)
            else:
                raise AssertionError(f"{consumer.__name__} accepted {diagnosis} annual statement")


@case
def case_missing_annual_gas_statement_is_not_replaced_by_a_newer_bill():
    old, detail, expanded, extra_detail, dates, iso = _annual_window_fixture()
    missing = expanded[expanded["statement_date"] != "2025-02-03"]
    _expect_bad_annual_scope(missing, extra_detail, dates, iso, "missing")
    return "every annual gas consumer rejects a missing selected statement even with 12 other rows"


@case
def case_duplicate_annual_gas_statement_is_not_double_counted():
    old, detail, expanded, extra_detail, dates, iso = _annual_window_fixture()
    duplicate = pd.concat([expanded, old.iloc[:1]], ignore_index=True)
    _expect_bad_annual_scope(duplicate, extra_detail, dates, iso, "duplicate")
    return "every annual gas consumer rejects duplicate selected statements"


@case
def case_water_heater_share_sensitivity_synthetic_never_reports_a_fourth_scenario():
    """Non-archive-gated counterpart to case_water_heater_share_sensitivity_
    reports_three_scenarios and case_benchmark_incompatibility_check_flags_
    implausible_on_real_archive below (test-analyzer finding, issue #20
    round 6): those real-archive cases both call _require_archive() and
    SILENTLY SKIP in CI, which runs on a bare runner with no private data
    staged (.github/workflows/tests.yml's own comment) -- so a regression
    that resurrected the retired impossible 0%-share scenario (round 4's own
    benchmark_incompatibility_check fix) would leave CI green. This builds a
    small synthetic 12-period gas fixture (no household archive needed) and
    a synthetic electric frame (_synthetic_frame), with dryer/cooking
    benchmark ranges deliberately set so their own high ends (70% + 50% =
    120%) exceed 100% of the floor -- the SAME implausible-combination shape
    the real archive happens to exhibit, reproduced here archive-
    independently so this regression is caught even when the private
    archive is absent."""
    periods_df, detail = _twelve_monthly_periods()
    with _GasDetailFixture(periods_df, detail):
        d = _synthetic_frame(n_days=10)
        iso = {"floor_therms_per_day": 0.4}
        result = A.water_heater_share_sensitivity(
            iso, d, dryer_pct_of_floor_range=[50.0, 70.0],
            cooking_pct_of_floor_range=[40.0, 50.0], headline_uef="central_3.88")
    assert set(result["scenarios"]) == {
        "100pct_full_floor", "72pct_if_dryer_present_at_benchmark_low",
        "21pct_if_dryer_present_at_benchmark_high"}, result["scenarios"]
    for key in result["scenarios"]:
        assert "residual" not in key, (
            "no impossible 0%-share/residual entry may appear among scenarios", key)
    check = result["benchmark_incompatibility_check"]
    assert check["not_a_scenario"] is True, check
    assert check["verdict"] == "implausible_for_this_household", check
    assert check["mechanical_residual_water_heater_share"] == 0.0, check
    assert "benchmark_incompatibility_check" not in result["scenarios"]
    priced_fields = {"floor_savings_annual_usd", "electric_cost_increase_usd",
                     "annual_net_savings_usd", "payback", "water_heater_share"}
    assert not (priced_fields & set(check)), (
        "benchmark_incompatibility_check must not carry any priced fields", check)
    return ("water_heater_share_sensitivity (synthetic fixture, archive-independent) "
           "reports exactly three named scenarios and flags the dryer+cooking high "
           "ends as jointly implausible via benchmark_incompatibility_check, never "
           "a fourth 0%-share scenario")


@case
def case_water_heater_share_sensitivity_reports_three_scenarios():
    """Finding 1 (Codex `review` pass, issue #20 round 4): exactly THREE
    live scenarios are reported -- 100%/72.3%/21.2% -- never a fourth
    "0%-share" scenario with its own $0.00/yr payback row. A prior version
    published such a scenario (the dryer's and cooking's own high-end
    benchmarks combined) as though a zero water-heater share were a live
    possible outcome; that is impossible for THIS household (known to run
    a gas water heater today), not merely unverified -- see the module-
    level comment directly above water_heater_share_sensitivity()."""
    _require_archive()
    d = br.load()
    iso = hpc.isolate_heating_therms()
    result = A.water_heater_share_sensitivity(
        iso, d, dryer_pct_of_floor_range=[27.7, 78.8],
        cooking_pct_of_floor_range=[29.2, 43.8], headline_uef="central_3.88")
    scenarios = result["scenarios"]
    assert set(scenarios) == {
        "100pct_full_floor", "72pct_if_dryer_present_at_benchmark_low",
        "21pct_if_dryer_present_at_benchmark_high"}, scenarios
    shares = {k: v["water_heater_share"] for k, v in scenarios.items()}
    assert shares["100pct_full_floor"] == 1.0
    assert abs(shares["72pct_if_dryer_present_at_benchmark_low"] - 0.723) < 0.001
    assert abs(shares["21pct_if_dryer_present_at_benchmark_high"] - 0.212) < 0.001
    assert "bound" not in result["basis"].lower() or "not a proven" in result["basis"].lower(), (
        "the basis text must not claim these scenarios are a proven bound")
    # a smaller share must give strictly smaller savings and a longer payback
    full = scenarios["100pct_full_floor"]
    low = scenarios["21pct_if_dryer_present_at_benchmark_high"]
    assert low["floor_savings_annual_usd"] < full["floor_savings_annual_usd"]
    assert low["annual_net_savings_usd"] < full["annual_net_savings_usd"]
    assert (low["payback"]["central_install"]["payback_years"]
           > full["payback"]["central_install"]["payback_years"])
    return ("water_heater_share_sensitivity reports exactly three "
           "illustrative, correctly-ordered scenarios on the real "
           "archive -- no impossible 0%-share scenario among them")


@case
def case_benchmark_incompatibility_check_flags_implausible_on_real_archive():
    """On this household's real 137-therm/yr floor, the dryer benchmark's
    own high end (78.8% of the floor) plus the cooking benchmark's own high
    end (43.8%, A.COOKING_THERMS_YR_RANGE = 40-60 therms/yr) together
    exceed 100% of the floor (122.6%) -- benchmark_incompatibility_check
    must flag this as implausible for THIS (known-gas-water-heater)
    household, report the mechanical residual share (0.0) for
    transparency, and must NOT appear among `scenarios` or carry any
    priced (floor_savings/electric_cost/net_savings/payback) fields."""
    _require_archive()
    d = br.load()
    iso = hpc.isolate_heating_therms()
    result = A.water_heater_share_sensitivity(
        iso, d, dryer_pct_of_floor_range=[27.7, 78.8],
        cooking_pct_of_floor_range=[29.2, 43.8], headline_uef="central_3.88")
    check = result["benchmark_incompatibility_check"]
    assert check["verdict"] == "implausible_for_this_household", check
    assert check["mechanical_residual_water_heater_share"] == 0.0, check
    assert check["not_a_scenario"] is True
    assert "water heater" in check["note"].lower() and "known" in check["note"].lower()
    priced_fields = {"floor_savings_annual_usd", "electric_cost_increase_usd",
                     "annual_net_savings_usd", "payback", "water_heater_share"}
    assert not (priced_fields & set(check)), (
        "benchmark_incompatibility_check must not carry any priced fields", check)
    assert "benchmark_incompatibility_check" not in result["scenarios"]
    for key in result["scenarios"]:
        assert "residual" not in key, (
            "no residual/0%-share entry may appear among scenarios", key)
    return ("benchmark_incompatibility_check correctly flags the dryer+cooking "
           "high ends as jointly implausible for this household, without "
           "publishing a fake 0%-share payback scenario")


@case
def case_benchmark_incompatibility_check_not_triggered_when_benchmarks_fit():
    """The mirror-image check: when the two high-end benchmarks together
    claim LESS than the whole floor, no incompatibility exists and the
    check must say so plainly (not flag every run as implausible
    regardless of the input benchmarks)."""
    _require_archive()
    d = br.load()
    iso = hpc.isolate_heating_therms()
    result = A.water_heater_share_sensitivity(
        iso, d, dryer_pct_of_floor_range=[10.0, 20.0],
        cooking_pct_of_floor_range=[5.0, 15.0], headline_uef="central_3.88")
    check = result["benchmark_incompatibility_check"]
    assert check["verdict"] == "not_triggered", check
    assert check["mechanical_residual_water_heater_share"] > 0.0, check
    assert "not mutually incompatible" in check["note"] or "no incompatibility" in check["note"], check
    return "benchmark_incompatibility_check reports not_triggered when the two high ends fit within the floor"


# ---------------------------------------------------------------------------
# Issue #321 finding 10 -- both fuels on one June 2026 vintage
# ---------------------------------------------------------------------------
_MATCHED_RATES = {"baseline_rate": 2.1, "nonbaseline_rate": 2.6,
                  "energy_rate": 0.3, "other_fees_rate": 0.2}


def _matched_basis_fixture():
    """_annual_window_fixture()'s twelve 20-therm months (printed 2.00 / 2.40 /
    0.50 / 0.12) plus detail rows for the 2026-06-30 reference statement,
    whose Gas Energy Charge splits 3 days at 0.90 then 26 days at 0.30 -- so
    the matched rates are 2.10 / 2.60 / 0.30 / 0.20."""
    old, detail, _, _, dates, iso = _annual_window_fixture()
    detail = detail + _gas_detail_rows(
        "2026-06-30", "May 29, 2026 - Jun 26, 2026",
        gas_service=[(29, 2.1, 2.6)], gas_energy=[(3, 0.9), (26, 0.3)],
        other_fees=[(12, 0.2)])
    return old, detail, dates, iso


_MATCHED_SELECTION = {
    "rule": hpc.MATCHED_STATEMENT_RULE,
    "electricity_rate_effective_date": "2026-06-01",
    "electricity_rate_date_source": hpc.ELECTRICITY_RATE_DATE_SOURCE,
    "statement_date": "2026-06-30",
    "matched_by": "service_period_contains_rate_date",
    "service_period_start": "2026-05-29",
    "service_period_end": "2026-06-26",
}


def _matched_hpc_data(rates=None, selection=None, furnace_gas=None):
    name = hpc.MATCHED_BASIS_NAME
    return {
        "price_basis": {name: {
            "status": "available",
            "gas_statement_selection": dict(selection or _MATCHED_SELECTION),
            "gas_rates_usd_per_therm": dict(rates or _MATCHED_RATES),
            "gas": "one set of rates, applied to the same heating therms",
            "limitation": "not a forecast"}},
        # Furnace gas saving at the matched rates, by hand: 73 heating therms a
        # year, 6.08 a month, all inside each month's 9 nonbaseline therms:
        # 73 x (2.60 + 0.30 + 0.20) = 226.30.
        f"payback_{name}": {"central_3.5": {
            "annual_gas_savings_usd": 226.3 if furnace_gas is None else furnace_gas,
            "annual_net_savings_usd": 50.0,
            "standalone": {"payback_years": 290.6}}},
    }


_PUBLISHED_SEQUENCING = {
    "order": ["water_heater", "furnace"],
    "complete_transition_payback": {"combined_annual_net_savings_usd": 200.0,
                                    "payback_years": 93.6}}


@case
def case_floor_and_tier_interaction_reprice_at_the_matched_rates_by_hand():
    """Floor = 0.4 x 365 = 146 therms. Each month the top 9 therms (20 billed
    - 11 allowance) are nonbaseline, so 108 nonbaseline and 38 baseline.
        printed:  108 x 2.40 + 38 x 2.00 + 146 x 0.62 = 425.72
        matched:  108 x 2.60 + 38 x 2.10 + 146 x 0.50
                  = 280.80 + 79.80 + 73.00 = 433.60
    Tier interaction: both removals claim the tier premium on the 73 heating
    therms: printed 73 x 0.40 = 29.20, matched 73 x 0.50 = 36.50."""
    old, detail, dates, iso = _matched_basis_fixture()
    with _GasDetailFixture(old, detail, statement_dates=dates):
        published = A.floor_savings_by_period(iso)
        matched = A.floor_savings_by_period(iso, rate_override=_MATCHED_RATES)
        tier_published = A.tier_interaction_overstatement(iso)
        tier_matched = A.tier_interaction_overstatement(iso, rate_override=_MATCHED_RATES)
    assert published[1:] == (425.72, 146.0), published[1:]
    assert matched[1:] == (433.6, 146.0), matched[1:]
    assert tier_published["overstatement_usd"] == 29.2, tier_published
    assert tier_matched["overstatement_usd"] == 36.5, tier_matched
    return "floor $433.60 and tier interaction $36.50 at the matched rates; therms unchanged"


@case
def case_matched_june2026_basis_combines_both_steps_by_hand():
    """Water heater: 433.60 gas - 300.00 electric = 133.60 net;
    4200 / 133.60 = 31.4 yr. Furnace net 50.00 (cited). Combined:
    133.60 + 50.00 - 36.50 tier - 1.00 electric = 146.10;
    (4200 + 14529) / 146.10 = 128.2 yr. Published combined 200.00, so the
    change is -53.90 and the sign holds."""
    old, detail, dates, iso = _matched_basis_fixture()
    with _GasDetailFixture(old, detail, statement_dates=dates):
        got = A.matched_june2026_basis(
            iso, _matched_hpc_data(),
            {"annual_electric_cost_increase_usd": 300.0, "annual_net_savings_usd": 125.72},
            14529, {"overstatement_usd": 1.0}, 146.0, _PUBLISHED_SEQUENCING)
    r = got["result"]
    assert r["water_heater"]["annual_gas_savings_usd"] == 433.6, r["water_heater"]
    assert r["water_heater"]["annual_net_savings_usd"] == 133.6, r["water_heater"]
    assert r["water_heater"]["central_install"]["payback_years"] == 31.4, r["water_heater"]
    assert r["water_heater"]["net_savings_change_vs_published_basis_usd"] == 7.88
    assert r["tier_interaction_overstatement_usd"] == 36.5, r
    c = r["complete_transition_payback"]
    assert c["combined_install_usd"] == 18729, c
    assert c["naive_summed_annual_net_savings_usd"] == 183.6, c
    assert c["combined_annual_net_savings_usd"] == 146.1, c
    assert c["payback_years"] == 128.2, c
    assert c["net_savings_change_vs_published_basis_usd"] == -53.9, c
    assert c["net_savings_sign_changes_vs_published_basis"] is False, c
    assert r["order"] == ["water_heater", "furnace"] and r["order_changes_vs_published_basis"] is False
    basis = got["price_basis"]
    assert basis["gas_rates_usd_per_therm"] == _MATCHED_RATES, basis
    assert basis["single_rate_vintage"] is True and basis["electricity"], basis
    assert basis["status"] == "available" and r["status"] == "available", (basis, r)
    assert basis["gas_statement_selection"] == _MATCHED_SELECTION, basis
    assert basis["quantity_basis"] == ("The matched case freezes prices and retains "
                                       "historical quantities and tier positions."), basis
    # Sequenced, water heater first: the furnace adds 146.10 - 133.60 = 12.50
    # (its standalone 50.00 less 36.50 tier and 1.00 electric interaction);
    # 14529 / 12.50 = 1162.3 yr, against 14529 / 50 = 290.6 yr standalone.
    q = r["sequenced_step_paybacks"]
    final = q["by_order"]["water_heater_then_furnace"]["final_step"]
    assert q["chosen_order"] == "water_heater_then_furnace", q
    assert final["annual_incremental_net_savings_usd"] == 12.5, final
    assert final["payback_years"] == 1162.3 and final["savings_basis"] == "incremental", final
    assert r["furnace_central_cop_3_5"]["savings_basis"] == "standalone"
    assert r["furnace_central_cop_3_5"]["standalone"]["payback_years"] == 290.6
    return ("matched combined saving $146.10/yr and 128.2 yr payback match the hand "
            "calculation; the furnace as final step adds $12.50/yr (1162.3 yr)")


@case
def case_matched_june2026_basis_reports_a_sign_change_and_a_reorder():
    """Electric 500.00 turns the water heater negative: 433.60 - 500.00 =
    -66.40. Combined -66.40 + 50.00 - 36.50 - 1.00 = -53.90: no payback, the
    sign differs from the published +200.00, and the furnace now sorts first."""
    old, detail, dates, iso = _matched_basis_fixture()
    with _GasDetailFixture(old, detail, statement_dates=dates):
        got = A.matched_june2026_basis(
            iso, _matched_hpc_data(),
            {"annual_electric_cost_increase_usd": 500.0, "annual_net_savings_usd": -74.28},
            14529, {"overstatement_usd": 1.0}, 146.0, _PUBLISHED_SEQUENCING)["result"]
    assert got["water_heater"]["annual_net_savings_usd"] == -66.4, got["water_heater"]
    assert got["water_heater"]["central_install"]["payback_years"] is None
    assert got["water_heater"]["net_savings_sign_changes_vs_published_basis"] is False
    c = got["complete_transition_payback"]
    assert c["combined_annual_net_savings_usd"] == -53.9, c
    assert c["payback_years"] is None and "note" in c and "npv" not in c, c
    assert c["net_savings_sign_changes_vs_published_basis"] is True, c
    assert got["order"] == ["furnace", "water_heater"], got["order"]
    assert got["order_changes_vs_published_basis"] is True
    # Furnace first earns its standalone 50.00. The water heater then adds
    # -53.90 - 50.00 = -103.90 (its standalone -66.40 less 37.50 interaction):
    # no payback. 50.00 + (-103.90) = -53.90, the joint result.
    q = got["sequenced_step_paybacks"]
    chosen = q["by_order"]["furnace_then_water_heater"]
    assert q["chosen_order"] == "furnace_then_water_heater", q
    assert chosen["final_step"]["annual_incremental_net_savings_usd"] == -103.9, chosen
    assert chosen["final_step"]["payback_years"] is None, chosen
    assert chosen["final_step"]["status"] == "no_payback", chosen
    assert chosen["step_savings_sum_usd"] == -53.9, chosen
    return "a negative matched result reports no payback, a sign change and the new order"


@case
def case_matched_june2026_basis_fails_closed_on_a_stale_furnace_artifact():
    """heat_pump_conversion.json priced at other gas rates than the CSV gives
    now must not be combined with a freshly priced water heater."""
    old, detail, dates, iso = _matched_basis_fixture()
    stale = _matched_hpc_data({**_MATCHED_RATES, "energy_rate": 0.9})
    other_statement = _matched_hpc_data(
        selection={**_MATCHED_SELECTION, "statement_date": "2026-06-12"})
    unavailable = {"price_basis": {hpc.MATCHED_BASIS_NAME: {
        "status": "unavailable", "reason": "x", "keys": []}}}
    for hpc_data in (stale, other_statement, unavailable, {}):
        with _GasDetailFixture(old, detail, statement_dates=dates):
            try:
                A.matched_june2026_basis(
                    iso, hpc_data,
                    {"annual_electric_cost_increase_usd": 300.0, "annual_net_savings_usd": 125.72},
                    14529, {"overstatement_usd": 1.0}, 146.0, _PUBLISHED_SEQUENCING)
            except SystemExit as exc:
                assert "stale" in str(exc), exc
            else:
                raise AssertionError("a stale or unlabelled furnace artifact was combined")
    # Same rates and statement, but a furnace gas saving priced on another
    # series of segment totals (230.00 against the 226.30 the states give).
    with _GasDetailFixture(old, detail, statement_dates=dates):
        try:
            A.matched_june2026_basis(
                iso, _matched_hpc_data(furnace_gas=230.0),
                {"annual_electric_cost_increase_usd": 300.0, "annual_net_savings_usd": 125.72},
                14529, {"overstatement_usd": 1.0}, 146.0, _PUBLISHED_SEQUENCING)
        except SystemExit as exc:
            assert "not on one segment-total series" in str(exc), exc
            assert "226.3" in str(exc) and "230.0" in str(exc), exc
        else:
            raise AssertionError("a furnace saving on another series was combined")
    return ("a furnace artifact at different gas rates, without the label, or priced on "
            "another segment-total series aborts")


@case
def case_matched_june2026_basis_mirrors_an_unavailable_furnace_basis():
    """No statement near June 2026: the twelve fixture months alone. Both the
    CSV and the furnace artifact say unavailable, so the endgame block carries
    that status and reason and no figure. A furnace artifact still saying
    available against that CSV is stale and aborts."""
    old, detail, _, _, dates, iso = _annual_window_fixture()
    args = ({"annual_electric_cost_increase_usd": 300.0, "annual_net_savings_usd": 125.72},
            14529, {"overstatement_usd": 1.0}, 146.0, _PUBLISHED_SEQUENCING)
    with _GasDetailFixture(old, detail, statement_dates=dates):
        now = hpc.matched_gas_rate_basis()
        assert now["status"] == "unavailable", now
        hpc_data = {"price_basis": {hpc.MATCHED_BASIS_NAME: {
            "status": "unavailable", "reason": now["reason"], "keys": []}}}
        got = A.matched_june2026_basis(iso, hpc_data, *args)
        try:
            A.matched_june2026_basis(iso, _matched_hpc_data(), *args)
        except SystemExit as exc:
            assert "stale" in str(exc), exc
        else:
            raise AssertionError("an available furnace artifact was accepted against an "
                                 "unavailable CSV")
    assert got["result"] == {"status": "unavailable", "reason": now["reason"]}, got["result"]
    basis = got["price_basis"]
    assert basis["status"] == "unavailable" and basis["keys"] == [], basis
    assert "single_rate_vintage" not in basis and "gas_rates_usd_per_therm" not in basis, basis
    return "an unavailable matched gas basis is mirrored with its reason and no figure"


@case
def case_not_applicable_matched_block_when_has_gas_is_false():
    real = A.HAS_GAS
    A.HAS_GAS = False
    try:
        out = A.build()
    finally:
        A.HAS_GAS = real
    na = {"status": "not_applicable", "reason": "household.has_gas is false"}
    assert out == {"applicable": False, "reason": "household.has_gas is false",
                   "price_basis": {"matched_june2026_basis": {**na, "keys": []}},
                   "matched_june2026_basis": na}, out
    return "a no-gas household gets a not_applicable matched block, not a missing key"


# ---------------------------------------------------------------------------
# Issue #321 round 2 -- each step priced in sequence
# ---------------------------------------------------------------------------
_SEQ_STEPS = {"water_heater": {"install_usd": 4000, "annual_net_savings_usd": 200.0},
              "furnace": {"install_usd": 14000, "annual_net_savings_usd": 50.0}}


@case
def case_sequenced_final_step_uses_incremental_not_standalone_saving():
    """Water heater 200.00 standalone at 4000; furnace 50.00 standalone at
    14000; interaction 15.00 + 5.00 = 20.00, so the joint saving is 230.00.

    Water heater first: 4000 / 200 = 20.0 yr. The furnace then adds
    230 - 200 = 30.00, not its standalone 50.00: 14000 / 30 = 466.7 yr
    (standalone 14000 / 50 = 280.0 yr). 200 + 30 = 230.
    Furnace first: 14000 / 50 = 280.0 yr. The water heater then adds
    230 - 50 = 180.00: 4000 / 180 = 22.2 yr. 50 + 180 = 230."""
    result = A.sequencing_and_paybacks(
        fixed_charge_verdict_is_zero=True,
        wh_install_usd=4000, wh_annual_net_savings_usd=200.0, wh_payback_years=20.0,
        furnace_install_usd=14000, furnace_annual_net_savings_usd=50.0,
        furnace_payback_years=280.0,
        tier_interaction={"overstatement_usd": 15.0},
        electric_interaction={"overstatement_usd": 5.0})
    assert result["complete_transition_payback"]["combined_annual_net_savings_usd"] == 230.0
    q = result["sequenced_step_paybacks"]
    assert q["chosen_order"] == "water_heater_then_furnace", q
    assert set(q["by_order"]) == {"water_heater_then_furnace", "furnace_then_water_heater"}
    wf = q["by_order"]["water_heater_then_furnace"]
    assert wf["first_step"]["step"] == "water_heater", wf
    assert wf["first_step"]["savings_basis"] == "standalone", wf
    assert wf["first_step"]["annual_net_savings_usd"] == 200.0, wf
    assert wf["first_step"]["payback_years"] == 20.0, wf
    assert wf["final_step"]["step"] == "furnace", wf
    assert wf["final_step"]["savings_basis"] == "incremental", wf
    assert wf["final_step"]["annual_incremental_net_savings_usd"] == 30.0, wf
    assert wf["final_step"]["standalone_annual_net_savings_usd"] == 50.0, wf
    assert wf["final_step"]["standalone_minus_incremental_usd"] == 20.0, wf
    assert wf["final_step"]["install_usd"] == 14000, wf
    assert wf["final_step"]["payback_years"] == 466.7, wf
    assert wf["final_step"]["status"] == "payback", wf
    assert wf["step_savings_sum_usd"] == 230.0 == wf["joint_annual_net_savings_usd"], wf
    fw = q["by_order"]["furnace_then_water_heater"]
    assert fw["first_step"]["payback_years"] == 280.0, fw
    assert fw["final_step"]["annual_incremental_net_savings_usd"] == 180.0, fw
    assert fw["final_step"]["payback_years"] == 22.2, fw
    assert fw["step_savings_sum_usd"] == 230.0, fw
    # The existing figure stays the standalone one and says so.
    alone = result["final_step_alone_payback"]
    assert alone["savings_basis"] == "standalone", alone
    assert alone["without_fixed_charge_credit"]["payback_years"] == 280.0, alone
    return ("the furnace as final step repays in 466.7 yr on its $30 incremental saving, "
            "not the 280.0 yr of its $50 standalone saving; both orders add back to $230")


@case
def case_sequenced_order_comparison_supports_the_cheaper_higher_saving_first_step():
    """Same fixture. The water heater first step costs 4000 against 14000 and
    saves 200 against 50: it costs no more and saves no less, so the order
    holds whatever the time between steps."""
    q = A.sequenced_step_paybacks(_SEQ_STEPS, ["water_heater", "furnace"], 230.0, 20.0, 0.0)
    c = q["order_comparison"]
    assert (c["chosen_order"], c["alternative_order"]) == (
        "water_heater_then_furnace", "furnace_then_water_heater"), c
    assert c["chosen_first_step_costs_no_more"] is True, c
    assert c["chosen_first_step_saves_no_less"] is True, c
    assert c["chosen_order_holds_under_incremental_accounting"] == "supported", c
    assert (c["chosen_first_step_payback_years"], c["alternative_first_step_payback_years"]) == (
        20.0, 280.0), c
    assert (c["chosen_final_step_incremental_payback_years"],
            c["alternative_final_step_incremental_payback_years"]) == (466.7, 22.2), c
    return "water heater first is supported: its first step is cheaper and saves more"


@case
def case_sequenced_order_comparison_is_not_determined_without_dominance():
    """Step a: 1000 for 100/yr (10.0 yr). Step b: 3000 for 240/yr (12.5 yr).
    No interaction, joint 340. a goes first by payback, but b's first step
    saves more (240 > 100) while costing more: which order is ahead depends
    on the time between steps. Final steps: b adds 340 - 100 = 240
    (3000 / 240 = 12.5 yr); a adds 340 - 240 = 100 (1000 / 100 = 10.0 yr)."""
    steps = {"a": {"install_usd": 1000, "annual_net_savings_usd": 100.0},
             "b": {"install_usd": 3000, "annual_net_savings_usd": 240.0}}
    q = A.sequenced_step_paybacks(steps, ["a", "b"], 340.0, 0.0, 0.0)
    c = q["order_comparison"]
    assert c["chosen_first_step_costs_no_more"] is True, c
    assert c["chosen_first_step_saves_no_less"] is False, c
    assert c["chosen_order_holds_under_incremental_accounting"] == "not_determined", c
    assert q["by_order"]["a_then_b"]["final_step"]["payback_years"] == 12.5
    assert q["by_order"]["b_then_a"]["final_step"]["payback_years"] == 10.0
    return "without a cheaper-and-higher-saving first step the order is not determined"


@case
def case_sequenced_final_step_with_no_positive_incremental_saving_has_no_payback():
    """Water heater 200.00, furnace 15.00 standalone, interaction 20.00:
    joint 195.00. The furnace as final step adds 195 - 200 = -5.00: no
    payback. With interaction exactly 15.00 the joint is 200.00 and the
    furnace adds 0.00: also no payback. Both still add back to the joint."""
    steps = {"water_heater": {"install_usd": 4000, "annual_net_savings_usd": 200.0},
             "furnace": {"install_usd": 14000, "annual_net_savings_usd": 15.0}}
    for interaction, joint, incremental in ((20.0, 195.0, -5.0), (15.0, 200.0, 0.0)):
        q = A.sequenced_step_paybacks(
            steps, ["water_heater", "furnace"], joint, interaction, 0.0)
        final = q["by_order"]["water_heater_then_furnace"]["final_step"]
        assert final["annual_incremental_net_savings_usd"] == incremental, final
        assert final["payback_years"] is None and final["status"] == "no_payback", final
        assert "npv" not in final and "no payback" in final["note"], final
        assert q["by_order"]["water_heater_then_furnace"]["step_savings_sum_usd"] == joint
        assert q["order_comparison"]["chosen_final_step_incremental_payback_years"] is None
    return "a final step adding -$5.00 or $0.00 a year reports payback null, status no_payback"


@case
def case_sequenced_steps_fail_closed_when_they_do_not_add_back_to_the_joint():
    """Standalone 200 + 50 with a stated 20.00 interaction is 230.00. A joint
    saving of 225.00 cannot be reconciled with that interaction: the furnace
    increment would be 25.00 from the joint but 30.00 from the corrections.
    The joint saving is priced directly while the standalone savings and the
    two corrections are each rounded to cents, so a difference of one or two
    cents (229.99, 229.98) is rounding and is accepted; three cents (229.97)
    is not."""
    for joint in (225.0, 229.97, 230.03):
        try:
            A.sequenced_step_paybacks(_SEQ_STEPS, ["water_heater", "furnace"], joint, 20.0, 0.0)
        except SystemExit as exc:
            assert "disagree by more than rounding" in str(exc), exc
        else:
            raise AssertionError(f"a joint saving of {joint} against 230.00 was published")
    assert A.sequenced_step_paybacks(
        _SEQ_STEPS, ["water_heater", "furnace"], 229.98, 20.0, 0.0)[
            "by_order"]["water_heater_then_furnace"]["final_step"][
                "annual_incremental_net_savings_usd"] == 29.98
    q = A.sequenced_step_paybacks(_SEQ_STEPS, ["water_heater", "furnace"], 229.99, 20.0, 0.0)
    wf = q["by_order"]["water_heater_then_furnace"]
    assert wf["final_step"]["annual_incremental_net_savings_usd"] == 29.99, wf
    assert wf["step_savings_sum_usd"] == 229.99, wf
    try:
        A.sequenced_step_paybacks(_SEQ_STEPS, ["water_heater", "dryer"], 230.0, 20.0, 0.0)
    except SystemExit as exc:
        assert "exactly two steps" in str(exc), exc
    else:
        raise AssertionError("an order naming an unknown step was accepted")
    return "a $5 or 3-cent gap between the joint saving and its corrections aborts; 1 or 2 cents pass"


@case
def case_real_archive_sequenced_final_step_on_both_price_bases():
    """Independent check from the artifact's own published figures: on each
    basis the furnace's final-step saving is the joint saving minus the water
    heater's, and its payback is the furnace install cost over that."""
    _require_archive()
    out = A.build()
    furnace_cost = out["furnace_conversion"]["install_cost_standalone_usd"]
    pub = out["sequencing_and_paybacks"]
    m = out["matched_june2026_basis"]
    cases = (
        (pub, out["water_heater_conversion"]["payback"]["central_3.88"]["annual_net_savings_usd"],
         out["furnace_conversion"]["payback_central_cop_3_5"]),
        (m, m["water_heater"]["annual_net_savings_usd"], m["furnace_central_cop_3_5"]),
    )
    seen = []
    for block, wh_net, furnace in cases:
        joint = block["complete_transition_payback"]["combined_annual_net_savings_usd"]
        q = block["sequenced_step_paybacks"]
        assert q["chosen_order"] == "water_heater_then_furnace", q["chosen_order"]
        final = q["by_order"]["water_heater_then_furnace"]["final_step"]
        want = round(joint - wh_net, 2)
        assert final["annual_incremental_net_savings_usd"] == want, (final, want)
        assert final["payback_years"] == round(furnace_cost / want, 1), final
        assert final["payback_years"] > furnace["standalone"]["payback_years"], final
        assert final["standalone_annual_net_savings_usd"] == furnace["annual_net_savings_usd"]
        assert q["order_comparison"]["chosen_order_holds_under_incremental_accounting"] == "supported"
        seen.append(f"${want}/yr -> {final['payback_years']} yr")
    assert pub["final_step_alone_payback"]["savings_basis"] == "standalone"
    return "furnace as final step: published " + seen[0] + "; matched " + seen[1]


@case
def case_real_archive_matched_basis_is_added_beside_the_published_keys():
    _require_archive()
    out = A.build()
    m = out["matched_june2026_basis"]
    c = m["complete_transition_payback"]
    pub = out["sequencing_and_paybacks"]["complete_transition_payback"]
    assert c["published_basis_combined_annual_net_savings_usd"] == pub["combined_annual_net_savings_usd"]
    assert c["published_basis_payback_years"] == pub["payback_years"]
    expected = round(m["water_heater"]["annual_net_savings_usd"]
                     + m["furnace_central_cop_3_5"]["annual_net_savings_usd"]
                     - m["tier_interaction_overstatement_usd"]
                     - m["electric_interaction_overstatement_usd"], 2)
    assert c["combined_annual_net_savings_usd"] == expected, (c, expected)
    assert out["price_basis"]["published_result"]["single_rate_vintage"] is False
    assert out["price_basis"]["matched_june2026_basis"]["single_rate_vintage"] is True
    assert out["price_basis"]["matched_june2026_basis"]["status"] == "available"
    assert m["status"] == "available"
    return (f"matched combined ${c['combined_annual_net_savings_usd']}/yr beside "
            f"published ${pub['combined_annual_net_savings_usd']}/yr")


# ---------------------------------------------------------------------------
# Issue #321 round 3 -- one segment-total series, directly priced states
# ---------------------------------------------------------------------------
def _ladder_fixture(heating_therms, energy_rate=0.0, billed_usd=12.0):
    """The reviewer's ladder as one 10-day statement: 11 therms billed, a
    10-therm allowance, Gas Service $1 baseline / $2 nonbaseline. The daily
    meter readings are 1.6 therms a day, 16 in all: a measured total five
    therms further up the ladder than the billed one. The water heater's
    floor is 0.3 a day (3 therms); heating is spread evenly."""
    statement_date, period = "2026-01-12", "Jan 1, 2026 - Jan 10, 2026"
    periods_df = pd.DataFrame([{
        "statement_date": statement_date, "period": period, "period_end_month": "x",
        "therms": 11.0, "total_gas_service": billed_usd, "billed_amount": billed_usd,
        "baseline_rate": 1.0, "nonbaseline_rate": 2.0, "baseline_allowance_therms": 10.0,
        "gas_energy_charge_rate": energy_rate, "other_fees_rate": 0.0}])
    detail = _single_segment_detail(statement_date, period, 10, 11.0, 1.0, 2.0, energy_rate, 0.0)
    days = [dt.date(2026, 1, d) for d in range(1, 11)]
    iso = {"hdd_by_day": pd.Series({d: 1.0 for d in days}), "total_hdd": 10.0,
           "annual_heating_therms": heating_therms, "floor_therms_per_day": 0.3,
           "gas_daily": pd.Series({d: 1.6 for d in days})}
    return periods_df, detail, iso


@case
def case_reviewers_ladder_joint_saving_is_priced_on_one_series():
    """Issue #321 round 3, finding 2, by hand. 11 therms billed against a
    10-therm allowance at $1 / $2; the meter read 16. Remove 3 (water heater)
    and 4 (furnace).

    All four states on the BILLED total:
        as billed          10 x 1 + 1 x 2 = 12
        water heater gone   8 x 1         =  8   -> saves 4
        furnace gone        7 x 1         =  7   -> saves 5
        both gone           4 x 1         =  4   -> saves 8
    interaction 4 + 5 - 8 = 1. Furnace as final step 8 - 4 = 4; water heater
    as final step 7 - 4 = 3.

    The defect priced the furnace alone on the measured 16 therms (4 x 2 = 8)
    and everything else on 11, giving 4 + 8 - 1 = 11: neither the 8 of the
    billed series nor the 13 of the measured one (top 7 of 16 = 6 x 2 + 1)."""
    periods_df, detail, iso = _ladder_fixture(heating_therms=4.0)
    with _GasDetailFixture(periods_df, detail):
        states = A.gas_removal_states(iso, n_trailing=1)
        floor = A.floor_savings_by_period(iso, n_trailing=1)
        furnace_rows, furnace_total, _, _ = hpc.gas_savings_by_period(iso)
        tier = A.tier_interaction_overstatement(iso, n_trailing=1)
    assert states["gas_charges_usd"] == {"as_billed": 12.0, "water_heater_removed": 8.0,
                                         "furnace_removed": 7.0, "both_removed": 4.0}, states
    assert states["gas_savings_usd"] == {"water_heater_alone": 4.0, "furnace_alone": 5.0,
                                         "both": 8.0}, states
    assert states["gas_savings_usd"]["both"] not in (11.0, 13.0)
    assert states["final_step_gas_savings_usd"] == {
        "furnace_after_water_heater": 4.0, "water_heater_after_furnace": 3.0}, states
    assert states["interaction_usd"] == 1.0 == tier["overstatement_usd"], states
    assert states["interaction_by_charge_type_usd"] == {
        "gas_service": 1.0, "gas_energy": 0.0, "other_fees": 0.0}, states
    # the two standalone figures published elsewhere are the same states
    assert floor[1] == 4.0 and furnace_total == 5.0, (floor, furnace_total)
    A.check_states_match_standalone_figures(states, floor[1], furnace_total, "fixture")
    assert states["marginal_slice_check"]["both_removed_saving_usd"] == {
        "water_heater_first": 8.0, "furnace_first": 8.0}, states
    assert states["as_billed_vs_printed_usd"]["difference_usd"] == 0.0, states
    assert states["therms_removed_beyond_billed"]["both_removed"] == {
        "gas_service": 0.0, "gas_energy": 0.0, "other_fees": 0.0}, states
    return ("11 billed / 16 measured therms: both removals save $8.00 on the billed series "
            "(4 + 5 - 1), not the mixed $11.00 or the measured $13.00")


@case
def case_states_on_two_series_cannot_be_combined():
    """The same ladder. A furnace figure priced on the measured 16 therms is
    $8.00; the states give $5.00. Combining them is the defect, and the check
    refuses it by name."""
    periods_df, detail, iso = _ladder_fixture(heating_therms=4.0)
    with _GasDetailFixture(periods_df, detail):
        states = A.gas_removal_states(iso, n_trailing=1)
    try:
        A.check_states_match_standalone_figures(states, 4.0, 8.0, "fixture")
    except SystemExit as exc:
        assert "furnace" in str(exc) and "not on one segment-total series" in str(exc), exc
        assert "5.0" in str(exc) and "8.0" in str(exc), exc
    else:
        raise AssertionError("a furnace saving on the measured series was accepted")
    try:
        A.check_states_match_standalone_figures(states, 4.01, 5.0, "fixture")
    except SystemExit as exc:
        assert "water heater" in str(exc), exc
    else:
        raise AssertionError("a one-cent water-heater difference was accepted")
    return "a standalone figure that differs from its priced state by a cent or more stops the build"


@case
def case_joint_removal_beyond_the_billed_therms_earns_nothing():
    """The ladder with 9 heating therms and a $0.50 Gas Energy Charge. Water
    heater 3 + furnace 9 = 12 therms, one more than the 11 billed.
        as billed       12.00 service + 11 x 0.5 = 5.50          -> 17.50
        water heater    top 3 of 11: 1 x 2 + 2 x 1 = 4.00; 1.50   ->  5.50
        furnace         top 9 of 11: 1 x 2 + 8 x 1 = 10.00; 4.50  -> 14.50
        both            the whole bill                            -> 17.50
    The two standalone savings sum to 20.00; the joint saving cannot exceed
    the 17.50 billed. Interaction 2.50: 2.00 on the tier ladder (4 + 10 -
    12) and 0.50 on the energy charge (1.50 + 4.50 - 5.50), the twelfth
    therm that was never billed. One therm is reported beyond billed."""
    periods_df, detail, iso = _ladder_fixture(heating_therms=9.0, energy_rate=0.5,
                                              billed_usd=17.5)
    with _GasDetailFixture(periods_df, detail):
        states = A.gas_removal_states(iso, n_trailing=1)
    assert states["gas_charges_usd"]["as_billed"] == 17.5, states
    assert states["gas_charges_usd"]["both_removed"] == 0.0, states
    assert states["gas_savings_usd"] == {"water_heater_alone": 5.5, "furnace_alone": 14.5,
                                         "both": 17.5}, states
    assert states["interaction_usd"] == 2.5, states
    assert states["interaction_by_charge_type_usd"] == {
        "gas_service": 2.0, "gas_energy": 0.5, "other_fees": 0.0}, states
    assert states["final_step_gas_savings_usd"] == {
        "furnace_after_water_heater": 12.0, "water_heater_after_furnace": 3.0}, states
    assert states["therms_removed_beyond_billed"]["both_removed"] == {
        "gas_service": 1.0, "gas_energy": 1.0, "other_fees": 1.0}, states
    assert states["therms_removed_beyond_billed"]["furnace_removed"]["gas_service"] == 0.0
    return "12 therms removed from an 11-therm bill save the $17.50 billed, not $20.00; 1 therm earns nothing"


@case
def case_direct_joint_saving_is_the_combined_figure_and_is_cross_checked():
    """Water heater 200.00 and furnace 50.00 standalone, corrections 15.00 +
    5.00: the standalone sum less corrections is 230.00. A directly priced
    joint of 229.99 is the combined figure (one cent of rounding); the
    furnace then adds 229.99 - 200.00 = 29.99, and 14000 / 29.99 = 466.8 yr.
    A direct joint of 228.00 disagrees with the corrections by $2 and stops."""
    kwargs = dict(
        fixed_charge_verdict_is_zero=True,
        wh_install_usd=4000, wh_annual_net_savings_usd=200.0, wh_payback_years=20.0,
        furnace_install_usd=14000, furnace_annual_net_savings_usd=50.0,
        furnace_payback_years=280.0,
        tier_interaction={"overstatement_usd": 15.0},
        electric_interaction={"overstatement_usd": 5.0})
    got = A.sequencing_and_paybacks(joint_annual_net_savings_usd=229.99, **kwargs)
    c = got["complete_transition_payback"]
    assert c["combined_annual_net_savings_usd"] == 229.99, c
    assert c["standalone_sum_less_corrections_usd"] == 230.0, c
    assert c["combined_savings_basis"].startswith("directly priced"), c
    final = got["sequenced_step_paybacks"]["by_order"]["water_heater_then_furnace"]["final_step"]
    assert final["annual_incremental_net_savings_usd"] == 29.99, final
    assert final["payback_years"] == 466.8, final
    legacy = A.sequencing_and_paybacks(**kwargs)["complete_transition_payback"]
    assert legacy["combined_annual_net_savings_usd"] == 230.0, legacy
    try:
        A.sequencing_and_paybacks(joint_annual_net_savings_usd=228.0, **kwargs)
    except SystemExit as exc:
        assert "disagree by more than rounding" in str(exc), exc
    else:
        raise AssertionError("a direct joint $2 away from the corrections was published")
    return "the directly priced joint ($229.99) is the combined saving; a $2 disagreement stops the build"


@case
def case_each_price_basis_carries_its_own_final_step_device_and_figures():
    """Issue #321 round 3, finding 7. Two price bases over the same two
    appliances, where repricing reverses the ranking.

    Basis 1: water heater 200/yr for 4000 (20.0 yr), furnace 50/yr for 14000
      (280.0 yr), joint 230. Ranking water heater, furnace. Final step:
      furnace, standalone 280.0 yr, adds 230 - 200 = 30, 14000 / 30 = 466.7.
    Basis 2: water heater 10/yr (400.0 yr), furnace 50/yr (280.0 yr), joint
      55. Ranking furnace, water heater. Final step: WATER HEATER, standalone
      400.0 yr, adds 55 - 50 = 5, 4000 / 5 = 800.0 yr.

    Each block names its own device beside that device's own figures, so a
    renderer never pairs basis 1's 'furnace' with basis 2's 800.0 yr."""
    one = A.sequenced_step_paybacks(_SEQ_STEPS, ["water_heater", "furnace"], 230.0, 20.0, 0.0)
    two = A.sequenced_step_paybacks(
        {"water_heater": {"install_usd": 4000, "annual_net_savings_usd": 10.0},
         "furnace": {"install_usd": 14000, "annual_net_savings_usd": 50.0}},
        ["furnace", "water_heater"], 55.0, 5.0, 0.0)
    assert one["chosen_order_final_step"] == {
        "order": ["water_heater", "furnace"], "order_status": "supported",
        "first_step": "water_heater", "first_step_standalone_payback_years": 20.0,
        "first_step_annual_net_savings_usd": 200.0,
        "step": "furnace", "install_usd": 14000,
        "standalone_annual_net_savings_usd": 50.0, "standalone_payback_years": 280.0,
        "standalone_status": "payback",
        "annual_incremental_net_savings_usd": 30.0, "final_step_payback_years": 466.7,
        "final_step_status": "payback"}, one["chosen_order_final_step"]
    assert two["chosen_order_final_step"] == {
        "order": ["furnace", "water_heater"], "order_status": "not_determined",
        "first_step": "furnace", "first_step_standalone_payback_years": 280.0,
        "first_step_annual_net_savings_usd": 50.0,
        "step": "water_heater", "install_usd": 4000,
        "standalone_annual_net_savings_usd": 10.0, "standalone_payback_years": 400.0,
        "standalone_status": "payback",
        "annual_incremental_net_savings_usd": 5.0, "final_step_payback_years": 800.0,
        "final_step_status": "payback"}, two["chosen_order_final_step"]
    assert one["chosen_order_final_step"]["step"] != two["chosen_order_final_step"]["step"]
    assert "not, by itself, a recommended installation order" in one["chosen_order_basis"]
    return ("each basis's block names its own final device: furnace (280.0 yr alone, 466.7 yr "
            "as final step) on one, water heater (400.0 yr alone, 800.0 yr) on the other")


@case
def case_fixed_charge_evidence_ranks_come_from_the_bill_csv():
    """Issue #321 round 3, finding 11. The committed corpus's highest-usage
    statement has 97 therms (2025-01-29), so the 61-therm 2025-12-30
    statement is not the corpus maximum. Its rank is counted here straight
    from data/bill_periods_gas.csv: one more than the number of statements
    with more therms. A typed fact that disagrees with the CSV stops the
    build."""
    periods = pd.read_csv(ROOT / "data" / "bill_periods_gas.csv")
    assert float(periods["therms"].max()) == 97.0
    assert periods.loc[periods["therms"].idxmax(), "statement_date"] == "2025-01-29"
    evidence = {e["statement_date"]: e for e in A.fixed_charge_evidence()}
    winter = evidence["2025-12-30"]
    rank = int((periods["therms"] > 61.0).sum()) + 1
    assert rank > 1, rank
    assert winter["usage_rank_in_corpus"] == rank, winter
    assert winter["corpus_statements"] == len(periods), winter
    assert f"usage rank {rank} of {len(periods)} parsed statements" in winter["note"], winter
    assert "to 97 therms" in winter["note"], winter
    for entry in evidence.values():
        assert "highest-usage statement in the corpus" not in entry["note"], entry
        assert "finding" not in entry, entry
    real = A.FIXED_CHARGE_EVIDENCE
    A.FIXED_CHARGE_EVIDENCE = [{**real[1], "therms": 62.0}]
    try:
        try:
            A.fixed_charge_evidence()
        except SystemExit as exc:
            assert "2025-12-30" in str(exc) and "62.0" in str(exc), exc
        else:
            raise AssertionError("typed therms that disagree with the bill CSV were published")
    finally:
        A.FIXED_CHARGE_EVIDENCE = real
    return (f"the 61-therm statement is rank {rank} of {len(periods)}, below the 97-therm "
            "maximum; a typed therm count that disagrees with the CSV aborts")


@case
def case_real_archive_final_step_is_the_difference_of_two_priced_states():
    """End to end. On each price basis the furnace's final-step NET saving
    equals its final-step GAS saving from the two priced states (water heater
    removed, both removed) less the electricity the joint rebill adds beyond
    the water heater's own: no standalone figure and no overlap enters. The
    standalone figures beside it are the same states, to the cent."""
    _require_archive()
    out = A.build()
    joint_electric = out["joint_electric_cost_scenario"]["electric_cost_increase_usd"]
    wh = out["water_heater_conversion"]["payback"]["central_3.88"]
    blocks = (
        ("published", out["sequencing_and_paybacks"], wh["annual_gas_savings_usd"],
         out["furnace_conversion"]["gas_savings_annual_usd"]),
        ("matched", out["matched_june2026_basis"],
         out["matched_june2026_basis"]["water_heater"]["annual_gas_savings_usd"],
         out["matched_june2026_basis"]["furnace_central_cop_3_5"]["annual_gas_savings_usd"]),
    )
    seen = []
    for label, block, wh_gas, furnace_gas in blocks:
        states = block["gas_states"]
        assert states["segment_total_series"] == hpc.SEGMENT_TOTAL_SERIES, states
        assert states["gas_savings_usd"]["water_heater_alone"] == wh_gas, (label, states)
        assert states["gas_savings_usd"]["furnace_alone"] == furnace_gas, (label, states)
        charges = states["gas_charges_usd"]
        final_gas = round(charges["water_heater_removed"] - charges["both_removed"], 2)
        assert abs(states["final_step_gas_savings_usd"]["furnace_after_water_heater"]
                   - final_gas) < 0.011, (label, states)
        final_net = round(final_gas - (joint_electric - wh["annual_electric_cost_increase_usd"]), 2)
        block_final = block["sequenced_step_paybacks"]["chosen_order_final_step"]
        assert block_final["step"] == "furnace", (label, block_final)
        assert abs(block_final["annual_incremental_net_savings_usd"] - final_net) < 0.021, (
            label, block_final, final_net)
        assert states["marginal_slice_check"]["agrees_with_state_difference"] is True
        seen.append(f"{label} ${block_final['annual_incremental_net_savings_usd']}/yr "
                    f"({block_final['final_step_payback_years']} yr)")
    printed = out["sequencing_and_paybacks"]["gas_states"]["as_billed_vs_printed_usd"]
    assert abs(printed["difference_usd"]) < 1.0, printed
    return "furnace final step from two priced states: " + "; ".join(seen)


# ---------------------------------------------------------------------------
# Archive-dependent: build() end to end, byte-identical regeneration.
# ---------------------------------------------------------------------------
@case
def case_build_end_to_end_on_the_real_archive():
    _require_archive()
    out = A.build()
    assert out["applicable"] is True
    assert out["fixed_charge_check"]["verdict"].startswith("confirmed")
    enum_ = out["gas_end_use_enumeration"]
    assert enum_["sum_check"]["pct_of_metered_total"] == 100.0
    assert enum_["independent_bill_cross_check"]["pct_difference"] < 5.0
    wh = out["water_heater_conversion"]
    assert wh["floor_savings_annual_usd"] > 0
    assert out["furnace_conversion"]["gas_savings_annual_usd"] > 0
    seq = out["sequencing_and_paybacks"]
    assert seq["fixed_charge_release_usd"] == 0.0
    hr = out["service_headroom_check"]
    # ampacity_verdict can never be 'pass' (Codex review, issue #20 round
    # 5, Finding 1) -- no specific furnace heat-pump model is selected
    # anywhere in this issue's own analysis, so a real fit is never
    # knowable from this artifact, only 'fail' or 'not_determined'.
    assert hr["ampacity_verdict"] in ("fail", "not_determined"), hr
    return "build() runs end to end on the real archive and every section is internally consistent"


@case
def case_sequencing_share_robustness_wired_into_build_on_real_archive():
    """Finding 2 (Codex `review` pass, issue #20 round 4), end to end:
    sequencing_and_paybacks()'s own share_robustness field must be present
    in build()'s real output, agree with the headline order at every named
    scenario on this household's real data (none of the three illustrative
    shares actually flips it), and report a numeric crossover share that
    sits BELOW the lowest illustrative scenario shown (21.2%) -- since that
    scenario's own order does not flip, the true reversal threshold must be
    lower still."""
    _require_archive()
    out = A.build()
    seq = out["sequencing_and_paybacks"]
    sr = seq["share_robustness"]
    assert set(sr["named_scenarios"]) == {
        "100pct_full_floor", "72pct_if_dryer_present_at_benchmark_low",
        "21pct_if_dryer_present_at_benchmark_high"}, sr
    assert sr["robust_across_named_scenarios"] is True, sr
    assert sr["standalone_payback_ranking_same_across_named_scenarios"] is True, sr
    furnace_net = out["furnace_conversion"]["payback_central_cop_3_5"]["annual_net_savings_usd"]
    for key, entry in sr["named_scenarios"].items():
        assert entry["standalone_payback_ranking"] == seq["order"], (key, entry, seq["order"])
        # recomputed here from the scenario's own two savings and two costs
        supported = (entry["water_heater_install_usd"] <= entry["furnace_install_usd"]
                     and entry["water_heater_annual_net_savings_usd"] >= furnace_net)
        assert entry["order"] == (seq["order"] if supported else "not_determined"), (key, entry)
        assert bool(entry["not_determined_missing_inputs"]) is (not supported), (key, entry)
    low = sr["named_scenarios"]["21pct_if_dryer_present_at_benchmark_high"]
    assert low["water_heater_annual_net_savings_usd"] < furnace_net, low
    assert low["order"] == "not_determined" and low["last_step"] == "not_determined", low
    assert sr["named_scenarios"]["100pct_full_floor"]["order"] == ["water_heater", "furnace"]
    assert sr["order_supported_across_named_scenarios"] is False, sr
    assert seq["order_status"] == "supported" and seq["recommended_order"] == seq["order"], seq
    assert sr["crossover_kind"] == "standalone_payback_crossover", sr
    assert sr["crossover_establishes_installation_order"] is False, sr
    cross = sr["crossover_water_heater_share"]
    assert cross is not None, sr
    lowest_named_share = sr["named_scenarios"][
        "21pct_if_dryer_present_at_benchmark_high"]["water_heater_share"]
    assert cross < lowest_named_share, (
        "the crossover share must sit BELOW the lowest illustrative "
        "scenario shown, since that scenario's own order does not flip", sr)
    return (f"share_robustness is wired into build(): the same payback ranking at all three "
           f"named shares, the order not_determined at the lowest, and a standalone payback "
           f"crossover at {cross:.4f} water-heater share, below the lowest illustrative "
           f"scenario ({lowest_named_share})")


@case
def case_sequencing_share_robustness_marginal_basis_wired_into_build_on_real_archive():
    """Finding 4 (code-reviewer, issue #20 round 6), end to end: on this
    household's real data, the published sequencing order is robust on the
    furnace's own STANDALONE install-cost basis (the prior test above) but
    genuinely does NOT survive on the furnace's own marginal-over-AC-
    replacement basis -- the 21.2%-share water-heater scenario's own 130.0
    year payback loses to a 48.6-year marginal-basis furnace, reversing the
    order at a scenario this report explicitly illustrates. This is the
    real, checked-in-this-round finding Fix 4 exists to surface rather than
    leave silently unqualified."""
    _require_archive()
    out = A.build()
    sr = out["sequencing_and_paybacks"]["share_robustness"]
    mb = sr["marginal_basis"]
    assert mb is not None, sr
    assert mb["furnace_payback_years_basis"] == "marginal_over_ac_replacement", mb
    assert mb["robust_across_named_scenarios"] is False, (
        "the marginal-basis order must genuinely diverge from the standalone-basis "
        "order on this household's real data -- if this now passes as True, either "
        "the underlying figures changed or the marginal-basis check regressed", mb)
    lo = mb["named_scenarios"]["21pct_if_dryer_present_at_benchmark_high"]
    assert lo["order"] == ["furnace", "water_heater"], (
        "the lowest illustrative share must flip order on the marginal basis", lo)
    assert lo["furnace_install_usd"] == out["furnace_conversion"]["install_cost_marginal_over_ac_usd"]
    # At the two higher shares the water heater has the shorter payback but
    # costs more than the furnace's marginal install: no order is established.
    for key in ("100pct_full_floor", "72pct_if_dryer_present_at_benchmark_low"):
        entry = mb["named_scenarios"][key]
        assert entry["standalone_payback_ranking"] == ["water_heater", "furnace"], entry
        assert entry["water_heater_install_usd"] > entry["furnace_install_usd"], entry
        assert entry["order"] == "not_determined", entry
    assert mb["crossover_water_heater_share"] is not None, mb
    assert mb["crossover_water_heater_share"] > sr["crossover_water_heater_share"], (
        "the marginal-basis crossover share (a weaker furnace target) must sit "
        "ABOVE the standalone-basis crossover share (a stronger furnace target)", sr, mb)
    return (f"marginal-basis share_robustness correctly reports a real order reversal "
           f"on this household's data (crossover at {mb['crossover_water_heater_share']:.4f} "
           f"share, vs {sr['crossover_water_heater_share']:.4f} on the standalone basis)")


@case
def case_reconcile_unattributed_usd_hand_calc():
    """Direct, non-archive-gated unit test for reconcile_unattributed_usd()
    (test-analyzer finding, issue #20 round 6): a trivial hand calc,
    900 - 300 - 400 + 25 == 225, run directly against the extracted pure
    function rather than only through build() end to end (whose only prior
    guard, case_reconciliation_unattributed_usd_corrects_for_tier_
    interaction below, calls _require_archive() and silently skips in CI).
    Also proves the tier-overstatement correction is genuinely ADDED, not
    subtracted -- a sign-flip regression (billed - floor - heating -
    tier_overstatement) would give 875, not 225, and is checked for
    explicitly below so that specific regression shape is caught."""
    result = A.reconcile_unattributed_usd(
        trailing12_billed_usd=900.0, floor_savings_usd=300.0,
        heating_savings_usd=400.0, tier_overstatement_usd=25.0)
    assert abs(result - 225.0) < 1e-9, result
    # Raising tier_overstatement_usd from 0 to 25 while holding every other
    # input fixed must RAISE the result by exactly 25 -- proves the
    # correction is genuinely ADDED, not subtracted or ignored. A
    # sign-flip regression (billed - floor - heating - tier_overstatement)
    # would instead LOWER the result from 200 to 175 here, which the
    # exact-match assertion below would catch.
    zero_correction = A.reconcile_unattributed_usd(
        trailing12_billed_usd=900.0, floor_savings_usd=300.0,
        heating_savings_usd=400.0, tier_overstatement_usd=0.0)
    assert abs(zero_correction - 200.0) < 1e-9, zero_correction
    assert abs(result - zero_correction - 25.0) < 1e-9, (
        "the tier-overstatement correction must be ADDED to the naive residual, "
        "not subtracted -- a sign-flip regression would fail this", result, zero_correction)
    return f"reconcile_unattributed_usd(900, 300, 400, 25) = ${result}, matching the hand calc exactly"


@case
def case_reconciliation_unattributed_usd_corrects_for_tier_interaction():
    """Finding 1 (Codex review pass, issue #20 round 3): unattributed_usd
    naively subtracted floor_savings_annual_usd and heating_savings_usd
    (each an INDEPENDENTLY-computed marginal gas saving) from the trailing-
    12 billed total, double-subtracting the tier_interaction_overstatement_
    usd dollars both independent savings figures claim credit for in the
    same nonbaseline tier -- the same overstatement complete_transition_
    payback already corrects for (sequencing_and_paybacks). This checks the
    corrected formula end to end against the real archive: unattributed_usd
    must equal billed - floor - heating + tier_interaction_overstatement_
    usd, not the naive billed - floor - heating."""
    _require_archive()
    out = A.build()
    signal = out["reconciliation"]["unattributed_heating_signal"]
    naive = round(signal["trailing_12_billed_total_usd"] - signal["floor_savings_usd"]
                 - signal["heating_savings_usd"], 2)
    overstatement = signal["tier_interaction_overstatement_usd"]
    assert overstatement > 0.01, "the fixture must exercise a real, positive tier interaction"
    expected = round(naive + overstatement, 2)
    assert abs(signal["unattributed_usd"] - expected) < 0.01, (
        signal["unattributed_usd"], expected, naive, overstatement)
    assert abs(signal["unattributed_usd"] - naive) > 0.01, (
        "the correction must actually change the naive figure on real data")
    return (f"unattributed_usd (${signal['unattributed_usd']}) is the naive residual "
           f"(${naive}) plus the ${overstatement} tier-interaction correction, not the "
           "naive figure alone")


@case
def case_byte_identical_regeneration():
    _require_archive()
    import all_electric_endgame as mod
    out1 = mod.build()
    out2 = mod.build()
    s1 = json.dumps(out1, indent=1, sort_keys=True)
    s2 = json.dumps(out2, indent=1, sort_keys=True)
    assert s1 == s2, "build() is not deterministic across two runs"
    return "build() produces byte-identical output across two runs on the real archive"


@case
def case_artifact_strings_carry_no_process_narrative():
    """Every key and string in data/all_electric_endgame.json states a current fact. None refers
    to an issue, a pull request, a review, an acceptance criterion, an earlier
    version of the work, or a named LLM tool."""
    import csv as _csv
    import json as _json
    import re as _re
    from pathlib import Path as _Path
    here = _Path(__file__).resolve().parent
    path = next((p / "data" / "all_electric_endgame.json" for p in (here, *here.parents)
                 if (p / "data" / "all_electric_endgame.json").exists()), None)
    assert path is not None, "data/all_electric_endgame.json not found above this test file"
    narrative = _re.compile(
        r"issues? #\d|\bPR #\d|\bcodex\b|\bclaude\b|\bgpt\b|adversarial review|"
        r"review (?:pass|round|finding|nitpick)|earlier (?:version|draft)|"
        r"\bretracted\b|this issue's|\bAC\d\b", _re.I)

    def strings(node):
        if isinstance(node, dict):
            for key, value in node.items():
                yield key
                yield from strings(value)
        elif isinstance(node, list):
            for value in node:
                yield from strings(value)
        elif isinstance(node, str):
            yield node

    if path.suffix == ".csv":
        with path.open(newline="") as fh:
            texts = [cell for row in _csv.reader(fh) for cell in row]
    else:
        texts = list(strings(_json.loads(path.read_text())))
    hits = sorted({m.group(0) + " :: " + t[:80] for t in texts
                   for m in [narrative.search(t)] if m})
    assert not hits, f"process narrative or tool credit in {path.name}: {hits[:5]}"
    return f"{len(texts)} keys and strings in {path.name} carry no process narrative"


def main():
    passed, skipped, failed = 0, 0, 0
    for fn in CASES:
        name = fn.__name__
        try:
            msg = fn()
            print(f"PASS  {name}: {msg}")
            passed += 1
        except SkipCase as e:
            print(f"SKIP  {name}: {e}")
            skipped += 1
        except suite_runner.CASE_FAILURES as e:  # noqa: BLE001
            print(f"FAIL  {name}: {e!r}")
            failed += 1
            # Stopping is this runner's choice; going quiet is not.
            print(f"\n{passed}/{len(CASES)} ran before this failure stopped the run")
            raise
    print(f"\n{passed} passed, {skipped} skipped, {failed} failed "
         f"(of {len(CASES)} cases)")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
