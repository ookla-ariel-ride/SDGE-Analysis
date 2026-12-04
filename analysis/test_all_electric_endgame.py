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
                               start=None):
    # The loader keeps the model window's own gas reads (hpc.GAS_READ_FIRST
    # through hpc.GAS_READ_LAST), so the default fixture year starts there.
    start = hpc.GAS_READ_FIRST if start is None else start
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
    parse (issue #20 -- presence alone must not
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
    # Issue #20: the same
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
    """Issue #20 (all_electric_endgame.py):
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
# Issue #20: floor removal must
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
    """A hand-worked counterexample (issue #20): proves floor removal is priced at the marginal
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
    """Issue #20: this scenario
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
    is ALSO 'not_determined' here, not 'pass' (issue #20): plenty of spare amperage
    remains after the water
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
    """Issue #20: the cumulative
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
    """Water heater 4000 / 200 = 20.0 yr, furnace 14000 / 50 = 280.0 yr: the
    water heater ranks first on standalone payback. The ranking is an annual
    comparison. The installation order is not determined, and no key names a
    recommended, chosen or last step."""
    result = A.sequencing_and_paybacks(
        fixed_charge_verdict_is_zero=True,
        wh_install_usd=4000, wh_annual_net_savings_usd=200, wh_payback_years=20.0,
        furnace_install_usd=14000, furnace_annual_net_savings_usd=50,
        furnace_payback_years=280.0, tier_interaction=_ZERO_INTERACTION,
        electric_interaction=_ZERO_ELECTRIC_INTERACTION)
    assert result["standalone_payback_ranking"] == ["water_heater", "furnace"], result
    assert result["installation_order"] == "not_determined", result
    assert result["installation_order_missing_inputs"] == A.ORDER_MISSING_INPUTS, result
    assert "installation dates" in A.ORDER_MISSING_INPUTS[0]
    for retired in ("order", "last_step", "recommended_order", "order_status", "order_basis"):
        assert retired not in result, retired
    assert result["fixed_charge_release_usd"] == 0.0
    return "the shorter-payback step ranks first; the installation order stays not_determined"


@case
def case_sequencing_reorders_when_furnace_pays_back_faster():
    result = A.sequencing_and_paybacks(
        fixed_charge_verdict_is_zero=True,
        wh_install_usd=4000, wh_annual_net_savings_usd=5, wh_payback_years=800.0,
        furnace_install_usd=14000, furnace_annual_net_savings_usd=2000,
        furnace_payback_years=7.0, tier_interaction=_ZERO_INTERACTION,
        electric_interaction=_ZERO_ELECTRIC_INTERACTION)
    assert result["standalone_payback_ranking"] == ["furnace", "water_heater"], result
    assert result["installation_order"] == "not_determined", result
    none = A.sequencing_and_paybacks(
        fixed_charge_verdict_is_zero=True,
        wh_install_usd=4000, wh_annual_net_savings_usd=-5, wh_payback_years=None,
        furnace_install_usd=14000, furnace_annual_net_savings_usd=-1,
        furnace_payback_years=None, tier_interaction=_ZERO_INTERACTION,
        electric_interaction=_ZERO_ELECTRIC_INTERACTION)
    assert none["standalone_payback_ranking"] == "no_finite_payback", none
    return "the payback ranking follows the input economics; two steps with no payback are not ranked"


@case
def case_sequencing_final_step_identical_with_and_without_zero_credit():
    """Each step's standalone payback as the final step is published for both
    steps, since neither is established as the final one: 14000 / 50 = 280.0
    yr and 4000 / 200 = 20.0 yr, each identical with and without the zero
    fixed-charge credit."""
    result = A.sequencing_and_paybacks(
        fixed_charge_verdict_is_zero=True,
        wh_install_usd=4000, wh_annual_net_savings_usd=200, wh_payback_years=20.0,
        furnace_install_usd=14000, furnace_annual_net_savings_usd=50,
        furnace_payback_years=280.0, tier_interaction=_ZERO_INTERACTION,
        electric_interaction=_ZERO_ELECTRIC_INTERACTION)
    fsa = result["final_step_alone_payback"]
    assert fsa["savings_basis"] == "standalone" and "step" not in fsa, fsa
    assert set(fsa["by_final_step"]) == {"water_heater", "furnace"}, fsa
    for name, years in (("furnace", 280.0), ("water_heater", 20.0)):
        entry = fsa["by_final_step"][name]
        assert entry["with_fixed_charge_credit"] == entry["without_fixed_charge_credit"], entry
        assert entry["identical_because_credit_is_zero"] is True, entry
        assert entry["without_fixed_charge_credit"]["payback_years"] == years, entry
    return "each step's final-step-alone payback is identical with and without the (zero) fixed-charge credit"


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
    """complete_transition_payback's combined savings must be the naive sum
    MINUS the tier-interaction overstatement, not the naive sum itself --
    proves the correction is actually wired in, not just computed and
    discarded."""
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
# sequencing_share_robustness / _crossover_water_heater_share -- fast,
# deterministic checks of the payback comparison itself, decoupled from real
# archive data by replacing _wh_net_savings_at_share() (and R.bill_nem(),
# which sequencing_share_robustness() calls once up front for base_bill).
# Real-archive end-to-end coverage lives further below
# (case_sequencing_share_robustness_wired_into_build_on_real_archive).
# ---------------------------------------------------------------------------
def _crossover_with_net(net_by_share, target_payback_years):
    """_crossover_water_heater_share() with the water heater's net saving at
    each share supplied by the test. The central install cost is 4200."""
    real_net = A._wh_net_savings_at_share
    real_bill_nem = A.R.bill_nem
    real_load_series = A.build_wh_load_series
    try:
        A.R.bill_nem = lambda *a, **kw: 0.0
        A.build_wh_load_series = lambda *a, **kw: ({"uniform": 0.0}, {})
        A._wh_net_savings_at_share = (
            lambda iso, d, share, headline_uef, base_bill=None, **kw: net_by_share(share))
        return A._crossover_water_heater_share(
            iso=None, d=None, headline_uef="central_3.88",
            target_payback_years=target_payback_years)
    finally:
        A._wh_net_savings_at_share = real_net
        A.R.bill_nem = real_bill_nem
        A.build_wh_load_series = real_load_series


@case
def case_crossover_water_heater_share_finds_the_bisection_root():
    """Net = 200 x share, so the central-install payback is 4200 / (200 x
    share) years and equals a 30-year target at share = 4200 / 6000 = 0.7.
    Tolerance is 0.005, not the bisection's 1e-4: payback_and_npv() rounds
    payback_years to one decimal, and near share 0.7 the payback-vs-share
    slope (~43 years per unit share) turns a 0.05-year rounding step into
    about 0.0012 of share."""
    assert A.WH_INSTALL_COST_CENTRAL_USD == 4200
    got = _crossover_with_net(lambda share: 200.0 * share, 30.0)
    assert got["outcome"] == "crossing_at_share", got
    assert abs(got["share"] - 0.7) < 0.005, got
    assert got["searched_shares"] == [0.0001, 1.0], got
    return "bisection finds the algebraic crossover share (0.7000) to within 0.005"


@case
def case_crossover_outcome_names_the_furnace_when_the_heater_never_beats_it():
    """Net = 1.00 a year at every share: the water heater's payback is 4200
    years at every share against the furnace's 30. There is no crossing, and
    the outcome says which appliance is shorter. It is not a null that reads
    as the water heater being shorter everywhere."""
    got = _crossover_with_net(lambda share: 1.0, 30.0)
    assert round(4200 / 1.0, 1) == 4200.0 and 4200.0 > 30.0
    assert got == {"outcome": "no_crossing_furnace_shorter_at_every_share", "share": None,
                   "searched_shares": [0.0001, 1.0]}, got
    note = A._crossover_note(got, 30.0, "standalone")
    assert "furnace's 30-year standalone simple payback is shorter than the water" in note, note
    assert "water heater has the shorter" not in note, note
    return "4,200 years against 30 at every share: no crossing, furnace shorter at every share"


@case
def case_crossover_outcome_names_the_heater_when_it_is_always_shorter():
    """Net = 2,100 a year at every share: the water heater repays in 2.0
    years at every share against the furnace's 30. No crossing, water heater
    shorter at every share searched."""
    got = _crossover_with_net(lambda share: 2100.0, 30.0)
    assert round(4200 / 2100.0, 1) == 2.0
    assert got["outcome"] == "no_crossing_water_heater_shorter_at_every_share", got
    assert got["share"] is None, got
    note = A._crossover_note(got, 30.0, "standalone")
    assert "is shorter than the furnace's 30-year standalone simple payback at every" in note
    return "2.0 years against 30 at every share: no crossing, water heater shorter at every share"


@case
def case_crossover_outcome_is_an_endpoint_tie_when_paybacks_meet_at_an_end():
    """Net = 140 x share: at the 100% share the water heater repays in
    4200 / 140 = 30.0 years, exactly the furnace's 30.0, and it is longer at
    every lower share. The paybacks meet at the top end and do not cross
    inside the interval. A constant net of 140 ties at both ends; the top end
    is reported."""
    assert round(4200 / 140.0, 1) == 30.0
    got = _crossover_with_net(lambda share: 140.0 * share, 30.0)
    assert got["outcome"] == "endpoint_tie" and got["share"] == 1.0, got
    low = _crossover_with_net(lambda share: 140.0 if share < 0.5 else 2100.0, 30.0)
    assert low["outcome"] == "endpoint_tie" and low["share"] == 0.0001, low
    assert "equal" in A._crossover_note(got, 30.0, "standalone")
    return "paybacks equal at 30.0 years at the 100% share: an endpoint tie, not a crossing and not a null"


@case
def case_crossover_outcome_is_no_finite_payback_and_does_not_raise():
    """A payback that does not exist cannot be compared.
      water heater net -5.00 at every share: no payback at the 100% share
      furnace payback None, water heater 4200 / 200 = 21.0 yr: comparing a
        finite payback with a missing one must not raise
      both missing
    Each returns no_finite_payback and names what is missing."""
    heater = _crossover_with_net(lambda share: -5.0, 30.0)
    assert heater == {"outcome": "no_finite_payback", "share": None,
                      "searched_shares": [0.0001, 1.0],
                      "no_finite_payback_for": ["water_heater_at_100pct_share"]}, heater
    furnace = _crossover_with_net(lambda share: 200.0, None)
    assert furnace["outcome"] == "no_finite_payback", furnace
    assert furnace["no_finite_payback_for"] == ["furnace"], furnace
    both = _crossover_with_net(lambda share: -5.0, None)
    assert both["no_finite_payback_for"] == ["furnace", "water_heater_at_100pct_share"], both
    note = A._crossover_note(furnace, None, "standalone")
    assert "furnace has no positive annual saving" in note and "no crossover is defined" in note
    assert set(A.CROSSOVER_OUTCOMES) == {
        "crossing_at_share", "no_crossing_water_heater_shorter_at_every_share",
        "no_crossing_furnace_shorter_at_every_share", "endpoint_tie", "no_finite_payback"}
    return "a missing furnace or water-heater payback is its own outcome and raises nothing"


@case
def case_crossover_stops_when_the_heater_pays_at_the_low_end_and_not_at_100pct():
    """Install 4200. Net 1,050 below a 0.5 share (4200 / 1050 = 4.0 yr) and
    -5.00 at and above it (no payback), against a 30-year furnace. The water
    heater repays in 4.0 years at the low end and never at the 100% end, the
    reverse of the order the search assumes, so "no finite payback" would be a
    statement about the whole range that the low end contradicts. The search
    stops. A water heater with no payback at either end (-5.00 at every share)
    is still its own outcome, and the low end is evaluated before it is
    returned."""
    assert round(4200 / 1050.0, 1) == 4.0 and 4.0 < 30.0
    try:
        got = _crossover_with_net(lambda share: 1050.0 if share < 0.5 else -5.0, 30.0)
    except SystemExit as exc:
        assert "4.0 yr at a 0.0001 share" in str(exc), exc
        assert "no finite payback at 100%" in str(exc), exc
        assert "not decreasing in the share" in str(exc), exc
    else:
        raise AssertionError(f"a payback at the low end only returned {got}")
    seen = []

    def never(share):
        seen.append(share)
        return -5.0

    none = _crossover_with_net(never, 30.0)
    assert none == {"outcome": "no_finite_payback", "share": None,
                    "searched_shares": [0.0001, 1.0],
                    "no_finite_payback_for": ["water_heater_at_100pct_share"]}, none
    assert sorted(seen) == [0.0001, 1.0], (
        f"both ends are evaluated before the outcome is returned; evaluated {seen}")
    return ("4.0 years at the low end with no payback at 100% stops the search; no "
            "payback at either end returns no_finite_payback after both ends are read")


@case
def case_crossover_stops_when_payback_is_not_decreasing_in_share():
    """Net 2,100 at low shares (2.0 yr) and 1.00 at high shares (4,200 yr)
    against a 30-year furnace: the water heater is shorter at the low end and
    longer at the high end, the reverse of what the bisection assumes. The
    search stops instead of reporting a crossing it cannot locate."""
    try:
        _crossover_with_net(lambda share: 2100.0 if share < 0.5 else 1.0, 30.0)
    except SystemExit as exc:
        assert "not decreasing in the share" in str(exc), exc
    else:
        raise AssertionError("a non-monotone payback was bisected")
    # The same order check guards the outcomes that return without a
    # bisection. Install 4200 throughout.
    #   tie at the 100% end: net 2,100 below a 0.5 share (4200 / 2100 = 2.0 yr)
    #     and 140 at and above it (4200 / 140 = 30.0 yr, the furnace's 30.0).
    #     2.0 < 30.0, so the heater is shorter at the low end and only level
    #     at the top: an "endpoint tie that does not cross inside" is false.
    #   heater shorter at both ends: net 2,100 low (2.0 yr), 420 high
    #     (4200 / 420 = 10.0 yr) against 30: payback rises with the share, so
    #     the ends do not show the heater shorter at every share between them.
    assert round(4200 / 140.0, 1) == 30.0 and round(4200 / 420.0, 1) == 10.0
    for label, high_net in (("tie at the 100% end", 140.0), ("heater shorter at both ends", 420.0)):
        try:
            got = _crossover_with_net(
                lambda share, high_net=high_net: 2100.0 if share < 0.5 else high_net, 30.0)
        except SystemExit as exc:
            assert "not decreasing in the share" in str(exc), exc
        else:
            raise AssertionError(f"{label}: a payback rising with the share returned {got}")
    # a tie at the low end with a shorter payback at 100% is in order (30.0
    # then 2.0), as is a payback that is the same at both ends: neither stops
    assert _crossover_with_net(
        lambda share: 140.0 if share < 0.5 else 2100.0, 30.0)["outcome"] == "endpoint_tie"
    assert _crossover_with_net(lambda share: 140.0, 30.0) == {
        "outcome": "endpoint_tie", "share": 1.0, "searched_shares": [0.0001, 1.0]}
    return "a payback that rises with the share stops the search, the endpoint-tie and no-crossing outcomes included"


def _fake_share_robustness(net_by_share, **kwargs):
    """sequencing_share_robustness() with the water heater's net saving at
    each share supplied by the test, so the ranking and the annual comparison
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


_RETIRED_ORDER_KEYS = ("order", "last_step", "order_status", "recommended_order",
                       "dominance_test", "not_determined_missing_inputs")


@case
def case_share_robustness_separates_the_payback_ranking_from_the_order():
    """Water heater costs 4200 (the module's central install). Furnace:
    10000 for 100/yr, 100.0 yr.

    hi share: water heater saves 1000/yr -> 4200/1000 = 4.2 yr, ranked first.
      It costs less (4200 < 10000) and saves more per year (1000 > 100): it
      dominates on the annual figures. The installation order is still not
      determined: those are whole-year totals, not what each saves between
      two installation dates.
    lo share: water heater saves 0.01/yr -> 420000 yr, so the furnace ranks
      first. The furnace saves more (100 > 0.01) but costs more (10000 >
      4200): neither dominates."""
    result = _fake_share_robustness(
        lambda share: 1000.0 if share >= 0.5 else 0.01,
        furnace_install_usd=10000, furnace_annual_net_savings_usd=100,
        furnace_payback_years=100.0)
    hi, lo = result["named_scenarios"]["hi"], result["named_scenarios"]["lo"]
    assert hi["standalone_payback_ranking"] == ["water_heater", "furnace"], hi
    assert hi["lower_install_cost_step"] == "water_heater", hi
    assert hi["larger_annual_net_saving_step"] == "water_heater", hi
    assert hi["annual_dominance"] == "holds", hi
    assert hi["step_with_lower_cost_and_larger_annual_saving"] == "water_heater", hi
    assert lo["standalone_payback_ranking"] == ["furnace", "water_heater"], lo
    assert lo["lower_install_cost_step"] == "water_heater", lo
    assert lo["larger_annual_net_saving_step"] == "furnace", lo
    assert lo["annual_dominance"] == "does_not_hold", lo
    assert lo["step_with_lower_cost_and_larger_annual_saving"] is None, lo
    for entry in (hi, lo):
        assert entry["installation_order"] == "not_determined", entry
        assert entry["installation_order_missing_inputs"] == A.ORDER_MISSING_INPUTS, entry
        for retired in _RETIRED_ORDER_KEYS:
            assert retired not in entry, (retired, entry)
    assert len(A.ORDER_MISSING_INPUTS) == 3
    assert result["standalone_payback_ranking_same_across_named_scenarios"] is False, result
    assert result["installation_order"] == "not_determined", result
    for retired in ("robust_across_named_scenarios", "order_supported_across_named_scenarios"):
        assert retired not in result, retired
    assert result["crossover_outcome"] == "crossing_at_share", result
    assert result["crossover_water_heater_share"] is not None, result
    assert result["crossover_kind"] == "standalone_payback_crossover", result
    assert result["crossover_establishes_installation_order"] is False, result
    assert "does not establish" in result["crossover_note"], result
    return ("the payback ranking flips at the low share; the installation order is "
            "not_determined at both shares, the dominated one included")


@case
def case_share_robustness_same_ranking_does_not_mean_a_supported_order():
    """Furnace 10000 for 100/yr, 1000.0 yr standalone. Water heater 4200:
    1000/yr at the hi share (4.2 yr), 10/yr at the lo share (420.0 yr). The
    water heater ranks first at BOTH shares (420 < 1000). At the lo share it
    saves less per year than the furnace (10 < 100), so it does not dominate.

    Marginal basis: furnace 3000 for 100/yr, 200.0 yr stated. hi: the water
    heater ranks first (4.2 < 200) but costs more (4200 > 3000): no
    dominance. lo: the furnace ranks first (200 < 420), costs less and saves
    more per year: it dominates on the annual figures, and the installation
    order is still not determined."""
    no_marginal = _fake_share_robustness(
        lambda share: 1000.0 if share >= 0.5 else 10.0,
        furnace_install_usd=10000, furnace_annual_net_savings_usd=100,
        furnace_payback_years=1000.0)
    assert no_marginal["marginal_basis"] is None, no_marginal
    assert no_marginal["standalone_payback_ranking_same_across_named_scenarios"] is True
    lo = no_marginal["named_scenarios"]["lo"]
    assert lo["standalone_payback_ranking"] == ["water_heater", "furnace"], lo
    assert (lo["lower_install_cost_step"], lo["larger_annual_net_saving_step"]) == (
        "water_heater", "furnace"), lo
    assert lo["annual_dominance"] == "does_not_hold", lo
    assert lo["installation_order"] == "not_determined", lo
    assert no_marginal["named_scenarios"]["hi"]["installation_order"] == "not_determined"

    with_marginal = _fake_share_robustness(
        lambda share: 1000.0 if share >= 0.5 else 10.0,
        furnace_install_usd=10000, furnace_annual_net_savings_usd=100,
        furnace_payback_years=1000.0,
        furnace_payback_years_marginal=200.0, furnace_install_usd_marginal=3000)
    mb = with_marginal["marginal_basis"]
    assert mb["furnace_payback_years_basis"] == "marginal_over_ac_replacement"
    assert mb["furnace_payback_years"] == 200.0 and mb["furnace_install_usd"] == 3000, mb
    hi_m, lo_m = mb["named_scenarios"]["hi"], mb["named_scenarios"]["lo"]
    assert hi_m["standalone_payback_ranking"] == ["water_heater", "furnace"], hi_m
    assert hi_m["lower_install_cost_step"] == "furnace", hi_m
    assert hi_m["annual_dominance"] == "does_not_hold", hi_m
    assert lo_m["standalone_payback_ranking"] == ["furnace", "water_heater"], lo_m
    assert lo_m["annual_dominance"] == "holds", lo_m
    assert lo_m["step_with_lower_cost_and_larger_annual_saving"] == "furnace", lo_m
    assert lo_m["installation_order"] == "not_determined", lo_m
    assert hi_m["installation_order"] == "not_determined", hi_m
    assert mb["installation_order"] == "not_determined", mb
    assert mb["standalone_payback_ranking_same_across_named_scenarios"] is False, mb
    try:
        _fake_share_robustness(
            lambda share: 10.0, furnace_install_usd=10000,
            furnace_annual_net_savings_usd=100, furnace_payback_years=1000.0,
            furnace_payback_years_marginal=200.0)
    except SystemExit as exc:
        assert "marginal-over-AC install cost" in str(exc), exc
    else:
        raise AssertionError("a marginal payback was tested without its install cost")
    return ("an unchanged payback ranking, a dominated step and an undominated one all "
            "leave the installation order not_determined")


@case
def case_share_robustness_compares_a_finite_payback_with_a_missing_one():
    """A furnace with no positive saving has no payback (None). The water
    heater saves 200/yr: 4200 / 200 = 21.0 yr. The comparison must not raise:
    the water heater ranks first, the crossover outcome is no_finite_payback,
    and the note says so."""
    result = _fake_share_robustness(
        lambda share: 200.0, furnace_install_usd=10000,
        furnace_annual_net_savings_usd=-3.0, furnace_payback_years=None,
        furnace_install_usd_marginal=3000)
    hi = result["named_scenarios"]["hi"]
    assert hi["water_heater_payback_years"] == 21.0, hi
    assert hi["standalone_payback_ranking"] == ["water_heater", "furnace"], hi
    assert result["crossover_outcome"] == "no_finite_payback", result
    assert result["crossover_water_heater_share"] is None, result
    assert result["crossover_no_finite_payback_for"] == ["furnace"], result
    assert "no crossover is defined" in result["crossover_note"], result
    assert result["marginal_basis"]["crossover_outcome"] == "no_finite_payback"
    neither = _fake_share_robustness(
        lambda share: -1.0, furnace_install_usd=10000,
        furnace_annual_net_savings_usd=-3.0, furnace_payback_years=None)
    assert neither["named_scenarios"]["hi"]["standalone_payback_ranking"] == "no_finite_payback"
    return "a 21.0-year water heater beside a furnace with no payback ranks first and raises nothing"


@case
def case_annual_comparison_on_the_21pct_example():
    """At the 21.2% share on the furnace's STANDALONE cost the water heater
    saves $32.25/yr for $4,200 (130.2 yr) and the furnace $86.66/yr for
    $14,529 (167.7 yr). The water heater has the shorter payback and costs
    less, but saves $54.41 a year less: neither dominates.

    On the furnace's MARGINAL cost ($4,098) the furnace costs less AND saves
    more per year: it dominates on the annual figures. That is still not an
    installation order. Take two installations a summer month apart: the
    furnace saves nothing in a month with no heating, and the water heater
    saves a month of gas, so water heater first is ahead over that interval
    whatever the annual totals say."""
    wh = {"install_usd": 4200, "annual_net_savings_usd": 32.25}
    furnace = {"install_usd": 14529, "annual_net_savings_usd": 86.66}
    assert round(4200 / 32.25, 1) == 130.2 and round(14529 / 86.66, 1) == 167.7
    assert round(86.66 - 32.25, 2) == 54.41
    got = A.annual_comparison({"water_heater": wh, "furnace": furnace})
    assert got["lower_install_cost_step"] == "water_heater", got
    assert got["larger_annual_net_saving_step"] == "furnace", got
    assert got["annual_dominance"] == "does_not_hold", got
    assert got["step_with_lower_cost_and_larger_annual_saving"] is None, got
    assert got["installation_order"] == "not_determined", got
    marginal = A.annual_comparison(
        {"water_heater": wh, "furnace": {"install_usd": 4098, "annual_net_savings_usd": 86.66}})
    assert marginal["annual_dominance"] == "holds", marginal
    assert marginal["step_with_lower_cost_and_larger_annual_saving"] == "furnace", marginal
    assert marginal["installation_order"] == "not_determined", marginal
    assert marginal["installation_order_missing_inputs"] == A.ORDER_MISSING_INPUTS, marginal
    level = A.annual_comparison({"a": {"install_usd": 100, "annual_net_savings_usd": 5.0},
                                 "b": {"install_usd": 100, "annual_net_savings_usd": 5.0}})
    assert (level["lower_install_cost_step"], level["larger_annual_net_saving_step"]) == (
        "tie", "tie"), level
    assert level["annual_dominance"] == "does_not_hold", level
    assert "order_status" not in got and "dominance_test" not in got
    return "annual dominance is reported as an annual fact; the installation order is not_determined with or without it"


@case
def case_summer_interval_reverses_an_annually_dominant_step():
    """Why an annual comparison is not a dated order, by hand on one
    statement. A 29-day summer statement bills 13 therms against a 10-therm
    allowance at 2.00 / 2.40 with a 0.40 energy charge and 0.10 of fees. No
    heating day (HDD 0): the furnace removes 0 therms and saves $0.00. The
    water heater at a 21.2% share of a 0.376-therm/day floor removes
    0.212 x 0.376 x 29 = 2.3116 therms, all above the allowance (13 - 10 = 3
    nonbaseline therms): 2.3116 x (2.40 + 0.40 + 0.10) = $6.70.

    Over an interval that is this statement, water heater first avoids $6.70
    of gas and furnace first avoids none, although on annual figures the
    furnace can cost less and save more. The annual comparison cannot see
    that, so it must not name an order."""
    statement_date, period = "2025-08-28", "Jul 29, 2025 - Aug 26, 2025"
    periods_df = _make_periods_df([(statement_date, period, 13.0, 34.0, 10.0)])
    detail = _single_segment_detail(
        statement_date, period, period_days=29, therms=13.0,
        baseline_rate=2.0, nonbaseline_rate=2.4, energy_rate=0.4, other_fees_rate=0.1)
    days = [dt.date(2025, 7, 29) + dt.timedelta(days=i) for i in range(29)]
    iso = {"hdd_by_day": pd.Series({d: 0.0 for d in days}), "total_hdd": 1000.0,
           "annual_heating_therms": 141.0, "floor_therms_per_day": 0.376}
    with _GasDetailFixture(periods_df, detail):
        states = A.gas_removal_states(iso, n_trailing=1, water_heater_share=0.212)
    assert states["gas_savings_usd"]["furnace_alone"] == 0.0, states
    assert abs(0.212 * 0.376 * 29 - 2.3116) < 1e-4
    assert states["appliance_therms"]["water_heater"] == 2.31, states
    assert states["gas_savings_usd"]["water_heater_alone"] == 6.7, states
    annual = A.annual_comparison(
        {"water_heater": {"install_usd": 4200, "annual_net_savings_usd": 31.68},
         "furnace": {"install_usd": 4098, "annual_net_savings_usd": 87.02}})
    assert annual["step_with_lower_cost_and_larger_annual_saving"] == "furnace", annual
    assert annual["installation_order"] == "not_determined", annual
    return ("in a summer statement the annually dominated water heater avoids $6.70 of gas and "
            "the furnace $0.00; the annual comparison names no order")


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
    """A TWO-segment period (a shape this household's corpus has: the
    2025-01-29 statement splits 5 days at one Gas Service rate and 27 at
    another), priced by hand state by state on the prorated read.

    30 days, 90 therms billed, 48-therm allowance; Gas Service 1.00 / 1.20
    for 5 days then 2.50 / 3.00 for 25. Floor F = 1.5 x 30 = 45, heating
    H = 20 (burned in the last 25 days only, which does not matter to the
    price). Each state's read prorates 5/30 and 25/30; the allowance shares
    are 8 and 40.

      state        read   seg 0 therms / charge       seg 1 therms / charge
      as billed     90    15      8 + 7 x 1.2 = 16.40  75      100 + 35 x 3 = 205.00
      F removed     45     7.5                  7.50   37.5    37.5 x 2.5   =  93.75
      H removed     70    11.667  8 + 3.667x1.2=12.40  58.333  100 + 18.333x3=155.00
      both removed  25     4.167                4.1667 20.833  20.833 x 2.5 =  52.0833

    F alone saves 221.40 - 101.25 = 120.15; H alone 221.40 - 167.40 = 54.00;
    both 221.40 - 56.25 = 165.15. Overstatement 120.15 + 54.00 - 165.15 = 9.00.

    A second route to the same number: because every segment holds the same
    share of the read and of the allowance, all segments cross the allowance
    at the same read, so the period can be priced once at the day-weighted
    rates (2.25 / 2.70). bill(90) = 48 x 2.25 + 42 x 2.70 = 221.40,
    bill(45) = 101.25, bill(70) = 108 + 22 x 2.70 = 167.40, bill(25) = 56.25:
    the same four state charges."""
    statement_date, period = "2025-06-30", "Jun 1, 2025 - Jun 30, 2025"
    therms, allowance = 90.0, 48.0
    periods_df = _make_periods_df([(statement_date, period, therms, 221.4, allowance)])
    detail = _gas_detail_rows(
        statement_date, period,
        gas_service=[(5, 1.0, 1.2), (25, 2.5, 3.0)], gas_energy=[(30, 0.0)],
        other_fees=[(therms, 0.0)])
    dates = [dt.date(2025, 6, 1) + dt.timedelta(days=i) for i in range(30)]
    hdd_by_day = pd.Series({d: (0.0 if i < 5 else 1.0) for i, d in enumerate(dates)})
    iso = _flat_hdd_iso(floor_per_day=1.5, ann_heat=20.0, start=dt.date(2025, 6, 1),
                        days=30, hdd_by_day=hdd_by_day)

    with _GasDetailFixture(periods_df, detail):
        result = A.tier_interaction_overstatement(iso, n_trailing=1)
    states = result["states"]
    assert states["gas_charges_usd"] == {"as_billed": 221.4, "water_heater_removed": 101.25,
                                         "furnace_removed": 167.4, "both_removed": 56.25}, states
    assert states["gas_savings_usd"] == {"water_heater_alone": 120.15, "furnace_alone": 54.0,
                                         "both": 165.15}, states
    assert result["overstatement_usd"] == 9.0, result["overstatement_usd"]
    assert states["state_therms"] == {"as_billed": 90.0, "water_heater_removed": 45.0,
                                      "furnace_removed": 70.0, "both_removed": 25.0}, states

    # the day-weighted route, written out
    br_blend = (5 * 1.0 + 25 * 2.5) / 30
    nbr_blend = (5 * 1.2 + 25 * 3.0) / 30
    assert abs(br_blend - 2.25) < 1e-12 and abs(nbr_blend - 2.70) < 1e-12

    def bill(t):
        return min(t, allowance) * br_blend + max(0.0, t - allowance) * nbr_blend

    blended = [round(bill(t), 2) for t in (90.0, 45.0, 70.0, 25.0)]
    assert blended == [221.4, 101.25, 167.4, 56.25], blended
    # Placing all 20 heating therms on the 25-day segment they were burned in
    # would price H alone at 20 x 3.00 = 60.00, not 54.00.
    assert states["gas_savings_usd"]["furnace_alone"] != 60.0
    return ("a two-segment period prices its four states at 221.40 / 101.25 / 167.40 / 56.25 "
            "by hand, segment by segment and at the day-weighted rates alike; overstatement $9.00")


@case
def case_real_archive_state_charges_match_the_day_weighted_route():
    """The four published state charges of every statement in the fixed
    annual window, recomputed here by a route that never splits a read into
    segments: each statement's rates are day-weighted from
    data/bill_gas_detail.csv first, then applied once to the state's whole
    read (the published billed therms less the published appliance therms).
    For the two flat charges that is read x blended rate. For Gas Service it
    is the two-tier bill at the blended rates, valid because every segment
    holds the same share of read and allowance; statements with a segment
    that prints no nonbaseline rate are compared on the flat charges plus a
    baseline-only Gas Service when the read stays within the allowance, and
    otherwise skipped and counted."""
    _require_archive()
    iso = hpc.isolate_heating_therms()
    states = A.gas_removal_states(iso)
    detail = pd.read_csv(hpc.GAS_DETAIL_CSV)
    periods = pd.read_csv(hpc.GAS_PERIODS_CSV).set_index("statement_date")
    checked = skipped = 0
    for row in states["by_statement"]:
        stmt = row["statement_date"]
        seg = detail[detail.statement_date == stmt]
        gs = seg[seg.charge_type == "gas_service"]
        ge = seg[seg.charge_type == "gas_energy"]
        of = seg[seg.charge_type == "other_fees"]
        days = float(gs.segment_days.sum())
        assert days == float(ge.segment_days.sum()), stmt
        base = float((gs.baseline_rate * gs.segment_days).sum()) / days
        energy = float((ge.energy_rate * ge.segment_days).sum()) / days
        billed = float(periods.loc[stmt, "therms"])
        if len(of) == 1:
            fees = float(of.other_fees_rate.iloc[0])
        else:   # the fee line prints therm counts; they are the day-count proration
            fees = float((of.other_fees_rate * of.segment_therms).sum()) / float(of.segment_therms.sum())
        allowance = float(periods.loc[stmt, "baseline_allowance_therms"])
        has_nonbaseline = bool(gs.nonbaseline_rate.notna().all())
        nonbase = (float((gs.nonbaseline_rate * gs.segment_days).sum()) / days
                   if has_nonbaseline else None)
        assert row["billed_therms"] == billed, row
        reads = {
            "as_billed_usd": billed,
            "water_heater_alone_saving_usd": billed - row["water_heater_therms"],
            "furnace_alone_saving_usd": billed - row["furnace_therms"],
            "both_saving_usd": billed - row["water_heater_therms"] - row["furnace_therms"],
        }
        if not has_nonbaseline and max(reads.values()) > allowance:
            skipped += 1
            continue

        def bill(t):
            over = max(0.0, t - allowance)
            return (min(t, allowance) * base + (over * nonbase if over else 0.0)
                    + t * (energy + fees))

        as_billed = bill(billed)
        # appliance therms are published to 0.01; allow their rounding at the
        # top rate (about three dollars a therm), plus a cent
        slack = 0.011 + 0.01 * 3.2
        fee_slack = 0.0 if len(of) == 1 else 0.5 * 0.05   # whole-therm fee split
        assert abs(row["as_billed_usd"] - as_billed) < 0.011 + fee_slack, (stmt, row, as_billed)
        for key, read in reads.items():
            if key == "as_billed_usd":
                continue
            assert abs(row[key] - (as_billed - bill(read))) < slack + fee_slack, (
                stmt, key, row[key], as_billed - bill(read))
        checked += 1
    assert checked >= 6, (checked, skipped)
    assert abs(sum(r["billed_therms"] for r in states["by_statement"])
               - states["appliance_therms"]["billed"]) < 1e-9
    return (f"{checked} statements' four state charges match the day-weighted route; "
            f"{skipped} with an unrated nonbaseline segment above the allowance not compared")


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
# joint_electric_cost_scenario / electric_interaction_
# overstatement -- the ELECTRIC-side counterpart to tier_interaction_
# overstatement above (issue #20). Correcting only the GAS side leaves the
# electric side summing two independently-rebilled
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
    Issue #127: neither guard had a test proving it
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
    # ... and the SAME statement schedule for the water heater's load.
    wh_day_therms = A.water_heater_electric_schedule(
        d, A.water_heater_statement_days(iso))["therms_by_electric_day"]
    capped_joint = A.joint_electric_cost_scenario(
        d, furnace_iso_capped, furnace_cop, ann_wh_kwh_headline, wh_day_therms)
    uncapped_joint = A.joint_electric_cost_scenario(
        d, furnace_iso_uncapped, furnace_cop, ann_wh_kwh_headline, wh_day_therms)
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
    """Issue #127: the therms-total guard must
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
    """Issue #127 (the harder case): a stale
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
    benchmark ranges deliberately set so their own high ends (102.2 + 73 =
    175.2 therms/yr) exceed the 146-therm floor (0.4 therms/day x 365 days,
    none of it capped by a 20-therm statement) -- the SAME implausible-combination shape
    the real archive happens to exhibit, reproduced here archive-
    independently so this regression is caught even when the private
    archive is absent."""
    periods_df, detail = _twelve_monthly_periods()
    with _GasDetailFixture(periods_df, detail):
        d = _synthetic_frame(n_days=10)
        iso = {"floor_therms_per_day": 0.4}
        result = A.water_heater_share_sensitivity(
            iso, d, dryer_therms_yr_range=[73.0, 102.2],
            cooking_therms_yr_range=[58.4, 73.0], headline_uef="central_3.88",
            regression_floor_therms_yr=146.0)
    assert set(result["scenarios"]) == {
        "100pct_full_floor", "if_dryer_present_at_benchmark_low",
        "if_dryer_present_at_benchmark_high"}, result["scenarios"]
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
    """Issue #20: exactly THREE
    live scenarios are reported -- the whole 134.20-therm allocated floor,
    and that floor less a 38-therm and a 108-therm dryer (96.20 and 26.20
    therms: 71.68% and 19.52% of it) -- never a fourth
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
        iso, d, dryer_therms_yr_range=[38, 108],
        cooking_therms_yr_range=[40, 60], headline_uef="central_3.88",
        regression_floor_therms_yr=137)
    scenarios = result["scenarios"]
    assert set(scenarios) == {
        "100pct_full_floor", "if_dryer_present_at_benchmark_low",
        "if_dryer_present_at_benchmark_high"}, scenarios
    shares = {k: v["water_heater_share"] for k, v in scenarios.items()}
    assert shares["100pct_full_floor"] == 1.0
    assert shares["if_dryer_present_at_benchmark_low"] == 0.7168, shares    # 96.20 / 134.20
    assert shares["if_dryer_present_at_benchmark_high"] == 0.1952, shares   # 26.20 / 134.20
    therms = {k: (v["dryer_therms_yr"], v["floor_therms_annual"]) for k, v in scenarios.items()}
    assert therms == {"100pct_full_floor": (0.0, 134.2),
                      "if_dryer_present_at_benchmark_low": (38.0, 96.2),
                      "if_dryer_present_at_benchmark_high": (108.0, 26.2)}, therms
    assert "bound" not in result["basis"].lower() or "not a proven" in result["basis"].lower(), (
        "the basis text must not claim these scenarios are a proven bound")
    # a smaller share must give strictly smaller savings and a longer payback
    full = scenarios["100pct_full_floor"]
    low = scenarios["if_dryer_present_at_benchmark_high"]
    assert low["floor_savings_annual_usd"] < full["floor_savings_annual_usd"]
    assert low["annual_net_savings_usd"] < full["annual_net_savings_usd"]
    assert (low["payback"]["central_install"]["payback_years"]
           > full["payback"]["central_install"]["payback_years"])
    return ("water_heater_share_sensitivity reports exactly three "
           "illustrative, correctly-ordered scenarios on the real "
           "archive -- no impossible 0%-share scenario among them")


@case
def case_benchmark_incompatibility_check_flags_implausible_on_real_archive():
    """The dryer benchmark's own high end (108 therms/yr) plus the cooking
    benchmark's own high end (60, A.COOKING_THERMS_YR_RANGE = 40-60
    therms/yr) total 168 therms/yr: more than the 134.20 floor therms the
    statements hold and more than the regression's 137-therm floor (78.8% +
    43.8% = 122.6% of it) -- benchmark_incompatibility_check
    must flag this as implausible for THIS (known-gas-water-heater)
    household, report the mechanical residual share (0.0) for
    transparency, and must NOT appear among `scenarios` or carry any
    priced (floor_savings/electric_cost/net_savings/payback) fields."""
    _require_archive()
    d = br.load()
    iso = hpc.isolate_heating_therms()
    result = A.water_heater_share_sensitivity(
        iso, d, dryer_therms_yr_range=[38, 108],
        cooking_therms_yr_range=[40, 60], headline_uef="central_3.88",
        regression_floor_therms_yr=137)
    check = result["benchmark_incompatibility_check"]
    assert check["verdict"] == "implausible_for_this_household", check
    assert check["mechanical_residual_water_heater_share"] == 0.0, check
    assert check["not_a_scenario"] is True
    assert "water heater" in check["note"].lower() and "known" in check["note"].lower()
    assert (check["combined_therms_yr"], check["allocated_floor_therms_yr"],
            check["regression_floor_therms_yr"]) == (168.0, 134.2, 137), check
    assert (check["dryer_benchmark_high_pct_of_floor"], check["cooking_benchmark_high_pct_of_floor"],
            check["combined_pct_of_floor"]) == (78.8, 43.8, 122.6), check
    assert check["pct_of_floor_denominator"] == "regression_floor_therms_yr", check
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
        iso, d, dryer_therms_yr_range=[13.7, 27.4],
        cooking_therms_yr_range=[6.85, 20.55], headline_uef="central_3.88",
        regression_floor_therms_yr=137)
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
    "standalone_payback_ranking": ["water_heater", "furnace"],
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
    assert r["standalone_payback_ranking"] == ["water_heater", "furnace"], r
    assert r["standalone_payback_ranking_changes_vs_published_basis"] is False, r
    assert r["installation_order"] == "not_determined", r
    for retired in ("order", "last_step", "recommended_order", "order_status"):
        assert retired not in r, retired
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
    assert "chosen_order" not in q and q["sequence_kind"] == "illustrative", q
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
    sign differs from the published +200.00, and the furnace now ranks first on
    standalone payback (the water heater has none)."""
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
    assert got["standalone_payback_ranking"] == ["furnace", "water_heater"], got
    assert got["standalone_payback_ranking_changes_vs_published_basis"] is True
    assert got["installation_order"] == "not_determined", got
    # Furnace first earns its standalone 50.00. The water heater then adds
    # -53.90 - 50.00 = -103.90 (its standalone -66.40 less 37.50 interaction):
    # no payback. 50.00 + (-103.90) = -53.90, the joint result.
    q = got["sequenced_step_paybacks"]
    chosen = q["by_order"]["furnace_then_water_heater"]
    assert set(q["by_order"]) == {"furnace_then_water_heater", "water_heater_then_furnace"}, q
    assert chosen["final_step"]["annual_incremental_net_savings_usd"] == -103.9, chosen
    assert chosen["final_step"]["payback_years"] is None, chosen
    assert chosen["final_step"]["status"] == "no_payback", chosen
    assert chosen["step_savings_sum_usd"] == -53.9, chosen
    return "a negative matched result reports no payback, a sign change and the new payback ranking"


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
    assert "chosen_order" not in q and "order_comparison" not in q, q
    assert q["installation_order"] == "not_determined", q
    assert q["sequence_kind"] == "illustrative", q
    assert set(q["by_order"]) == {"water_heater_then_furnace", "furnace_then_water_heater"}
    wf = q["by_order"]["water_heater_then_furnace"]
    assert wf["sequence"] == ["water_heater", "furnace"] and "order" not in wf, wf
    assert wf["sequence_kind"] == "illustrative", wf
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
    assert alone["by_final_step"]["furnace"]["without_fixed_charge_credit"][
        "payback_years"] == 280.0, alone
    assert alone["by_final_step"]["water_heater"]["without_fixed_charge_credit"][
        "payback_years"] == 20.0, alone
    return ("the furnace as final step repays in 466.7 yr on its $30 incremental saving, "
            "not the 280.0 yr of its $50 standalone saving; both orders add back to $230")


@case
def case_sequenced_order_comparison_supports_the_cheaper_higher_saving_first_step():
    """Same fixture. The water heater costs 4000 against 14000 and saves 200
    a year against 50: on the annual figures it costs less and saves more.
    That is published as an annual comparison. Both sequences are published
    with the same keys and neither is marked as chosen; the installation
    order is not determined."""
    q = A.sequenced_step_paybacks(_SEQ_STEPS, 230.0, 20.0, 0.0)
    c = q["annual_comparison"]
    assert c["steps"] == {
        "water_heater": {"install_usd": 4000, "standalone_annual_net_savings_usd": 200.0,
                         "standalone_payback_years": 20.0},
        "furnace": {"install_usd": 14000, "standalone_annual_net_savings_usd": 50.0,
                    "standalone_payback_years": 280.0}}, c
    assert c["lower_install_cost_step"] == "water_heater", c
    assert c["larger_annual_net_saving_step"] == "water_heater", c
    assert c["annual_dominance"] == "holds", c
    assert c["step_with_lower_cost_and_larger_annual_saving"] == "water_heater", c
    assert c["installation_order"] == "not_determined", c
    assert q["installation_order"] == "not_determined", q
    assert q["installation_order_missing_inputs"] == A.ORDER_MISSING_INPUTS, q
    assert "not determined" in q["installation_order_note"], q
    wf, fw = q["by_order"]["water_heater_then_furnace"], q["by_order"]["furnace_then_water_heater"]
    assert set(wf) == set(fw), (set(wf) ^ set(fw))
    assert set(wf["first_step"]) == set(fw["first_step"])
    assert set(wf["final_step"]) == set(fw["final_step"])
    assert (wf["first_step"]["payback_years"], fw["first_step"]["payback_years"]) == (20.0, 280.0)
    assert (wf["final_step"]["payback_years"], fw["final_step"]["payback_years"]) == (466.7, 22.2)
    assert q["same_joint_saving_and_combined_install_in_both_sequences"] is True
    for retired in ("chosen_order", "chosen_order_basis", "chosen_order_final_step",
                    "order_comparison"):
        assert retired not in q, retired
    return "an annually dominant water heater is an annual fact; both sequences are published alike and no order is named"


@case
def case_sequenced_order_comparison_is_not_determined_without_dominance():
    """Step a: 1000 for 100/yr (10.0 yr). Step b: 3000 for 240/yr (12.5 yr).
    No interaction, joint 340. a costs less, b saves more per year: neither
    dominates. Final steps: b adds 340 - 100 = 240 (3000 / 240 = 12.5 yr); a
    adds 340 - 240 = 100 (1000 / 100 = 10.0 yr)."""
    steps = {"a": {"install_usd": 1000, "annual_net_savings_usd": 100.0},
             "b": {"install_usd": 3000, "annual_net_savings_usd": 240.0}}
    q = A.sequenced_step_paybacks(steps, 340.0, 0.0, 0.0)
    c = q["annual_comparison"]
    assert (c["lower_install_cost_step"], c["larger_annual_net_saving_step"]) == ("a", "b"), c
    assert c["annual_dominance"] == "does_not_hold", c
    assert c["step_with_lower_cost_and_larger_annual_saving"] is None, c
    assert q["installation_order"] == "not_determined", q
    assert q["by_order"]["a_then_b"]["final_step"]["payback_years"] == 12.5
    assert q["by_order"]["b_then_a"]["final_step"]["payback_years"] == 10.0
    return "a cheaper step and a higher-saving step: no annual dominance, and no installation order"


@case
def case_sequenced_final_step_with_no_positive_incremental_saving_has_no_payback():
    """Water heater 200.00, furnace 15.00 standalone, interaction 20.00:
    joint 195.00. The furnace as final step adds 195 - 200 = -5.00: no
    payback. With interaction exactly 15.00 the joint is 200.00 and the
    furnace adds 0.00: also no payback. Both still add back to the joint."""
    steps = {"water_heater": {"install_usd": 4000, "annual_net_savings_usd": 200.0},
             "furnace": {"install_usd": 14000, "annual_net_savings_usd": 15.0}}
    for interaction, joint, incremental in ((20.0, 195.0, -5.0), (15.0, 200.0, 0.0)):
        q = A.sequenced_step_paybacks(steps, joint, interaction, 0.0)
        final = q["by_order"]["water_heater_then_furnace"]["final_step"]
        assert final["annual_incremental_net_savings_usd"] == incremental, final
        assert final["payback_years"] is None and final["status"] == "no_payback", final
        assert "npv" not in final and "no payback" in final["note"], final
        assert q["by_order"]["water_heater_then_furnace"]["step_savings_sum_usd"] == joint
        assert q["by_order"]["furnace_then_water_heater"]["final_step"]["payback_years"] is not None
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
            A.sequenced_step_paybacks(_SEQ_STEPS, joint, 20.0, 0.0)
        except SystemExit as exc:
            assert "disagree by more than rounding" in str(exc), exc
        else:
            raise AssertionError(f"a joint saving of {joint} against 230.00 was published")
    assert A.sequenced_step_paybacks(
        _SEQ_STEPS, 229.98, 20.0, 0.0)[
            "by_order"]["water_heater_then_furnace"]["final_step"][
                "annual_incremental_net_savings_usd"] == 29.98
    q = A.sequenced_step_paybacks(_SEQ_STEPS, 229.99, 20.0, 0.0)
    wf = q["by_order"]["water_heater_then_furnace"]
    assert wf["final_step"]["annual_incremental_net_savings_usd"] == 29.99, wf
    assert wf["step_savings_sum_usd"] == 229.99, wf
    try:
        A.sequenced_step_paybacks(
            {**_SEQ_STEPS, "dryer": {"install_usd": 900, "annual_net_savings_usd": 9.0}},
            230.0, 20.0, 0.0)
    except SystemExit as exc:
        assert "exactly two steps" in str(exc), exc
    else:
        raise AssertionError("three steps were sequenced as two")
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
        assert "chosen_order" not in q and q["installation_order"] == "not_determined", q
        final = q["by_order"]["water_heater_then_furnace"]["final_step"]
        want = round(joint - wh_net, 2)
        assert final["annual_incremental_net_savings_usd"] == want, (final, want)
        assert final["payback_years"] == round(furnace_cost / want, 1), final
        assert final["payback_years"] > furnace["standalone"]["payback_years"], final
        assert final["standalone_annual_net_savings_usd"] == furnace["annual_net_savings_usd"]
        other = q["by_order"]["furnace_then_water_heater"]["final_step"]
        assert other["annual_incremental_net_savings_usd"] == round(
            joint - furnace["annual_net_savings_usd"], 2), (other, joint)
        seen.append(f"${want}/yr -> {final['payback_years']} yr")
    assert pub["final_step_alone_payback"]["savings_basis"] == "standalone"
    assert set(pub["final_step_alone_payback"]["by_final_step"]) == {"water_heater", "furnace"}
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
    # the joint saving is priced directly; the standalone savings and the two
    # corrections are each rounded to cents, so the routes may differ by the
    # two cents sequenced_step_paybacks() allows and no more
    assert abs(c["combined_annual_net_savings_usd"] - expected) < 0.021, (c, expected)
    assert c["standalone_sum_less_corrections_usd"] == expected, (c, expected)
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
    assert states["therms_removed_beyond_billed"] == 0.0, states
    assert states["appliance_therms"] == {
        "billed": 11.0, "water_heater": 3.0, "other_floor_uses": 0.0, "furnace": 4.0,
        "rest": 4.0, "furnace_clipped_to_billed": 0.0}, states
    assert states["state_therms"] == {"as_billed": 11.0, "water_heater_removed": 8.0,
                                      "furnace_removed": 7.0, "both_removed": 4.0}, states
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
    """The ladder with 9 heating therms and a $0.50 Gas Energy Charge. The
    floor takes 3 of the 11 billed therms, so heating can take at most 8: one
    of the 9 heating therms is clipped and never removed from any state.
        as billed       12.00 service + 11 x 0.5 = 5.50              -> 17.50
        water heater    read 8: 8 x 1 = 8.00; 8 x 0.5 = 4.00           -> 12.00
        furnace         read 3: 3 x 1 = 3.00; 3 x 0.5 = 1.50           ->  4.50
        both            read 0                                        ->  0.00
    Savings 5.50, 13.00 and 17.50. Interaction 5.50 + 13.00 - 17.50 = 1.00,
    all on the tier ladder (4 + 9 - 12); the flat energy charge adds nothing
    (1.50 + 4.00 - 5.50 = 0). No state removes more than the 11 therms
    billed, and the replacement electricity is sized on the same 8 therms."""
    periods_df, detail, iso = _ladder_fixture(heating_therms=9.0, energy_rate=0.5,
                                              billed_usd=17.5)
    with _GasDetailFixture(periods_df, detail):
        states = A.gas_removal_states(iso, n_trailing=1)
        _, furnace_total, _, day_heat = hpc.gas_savings_by_period(iso)
    assert states["gas_charges_usd"] == {"as_billed": 17.5, "water_heater_removed": 12.0,
                                         "furnace_removed": 4.5, "both_removed": 0.0}, states
    assert states["gas_savings_usd"] == {"water_heater_alone": 5.5, "furnace_alone": 13.0,
                                         "both": 17.5}, states
    assert states["interaction_usd"] == 1.0, states
    assert states["interaction_by_charge_type_usd"] == {
        "gas_service": 1.0, "gas_energy": 0.0, "other_fees": 0.0}, states
    assert states["final_step_gas_savings_usd"] == {
        "furnace_after_water_heater": 12.0, "water_heater_after_furnace": 4.5}, states
    assert states["appliance_therms"] == {
        "billed": 11.0, "water_heater": 3.0, "other_floor_uses": 0.0, "furnace": 8.0,
        "rest": 0.0, "furnace_clipped_to_billed": 1.0}, states
    assert states["state_therms"] == {"as_billed": 11.0, "water_heater_removed": 8.0,
                                      "furnace_removed": 3.0, "both_removed": 0.0}, states
    assert states["therms_removed_beyond_billed"] == 0.0, states
    assert states["therm_conservation_check"]["agrees"] is True
    # three dollars a therm at one dollar per charge: 33, 24, 9, 0
    assert states["flat_rate_check"]["state_charges_usd"] == {
        "as_billed": 33.0, "water_heater_removed": 24.0, "furnace_removed": 9.0,
        "both_removed": 0.0}, states
    assert states["flat_rate_check"]["state_therms_times_rate_usd"] == states[
        "flat_rate_check"]["state_charges_usd"]
    # the standalone furnace figure and the electric load use the same 8 therms
    assert furnace_total == 13.0, furnace_total
    assert abs(sum(day_heat.values()) - 8.0) < 1e-9, sum(day_heat.values())
    return "9 heating therms beside a 3-therm floor on an 11-therm bill: 8 are placed, 1 is clipped, and both fuels use the 8"


@case
def case_water_heater_share_applies_to_the_floor_a_statement_can_hold():
    """A 30-day statement bills 9 therms; the floor asks for 0.4 x 30 = 12.
    The statement can hold 9 of floor. A water heater that is half the floor
    takes half of what was placed: 4.5 therms, and the floor's other uses the
    other 4.5. Half of the 12 asked for would be 6, leaving the other uses
    only 3 of a 9-therm floor."""
    start, end = dt.date(2025, 6, 1), dt.date(2025, 6, 30)
    full = A._floor_capped_days(start, end, 0.4, 9.0)
    half = A._floor_capped_days(start, end, 0.4, 9.0, 0.5)
    assert abs(sum(t for _, t in full) - 9.0) < 1e-9, sum(t for _, t in full)
    assert abs(sum(t for _, t in half) - 4.5) < 1e-9, sum(t for _, t in half)
    roomy = A._floor_capped_days(start, end, 0.4, 20.0, 0.5)
    assert abs(sum(t for _, t in roomy) - 6.0) < 1e-9, sum(t for _, t in roomy)
    statement_date, period = "2025-06-30", "Jun 1, 2025 - Jun 30, 2025"
    periods_df = _make_periods_df([(statement_date, period, 9.0, 23.58, 20.0)])
    detail = _single_segment_detail(
        statement_date, period, period_days=30, therms=9.0,
        baseline_rate=2.0, nonbaseline_rate=2.4, energy_rate=0.5, other_fees_rate=0.12)
    iso = _flat_hdd_iso(floor_per_day=0.4, ann_heat=5.0, start=start, days=30)
    with _GasDetailFixture(periods_df, detail):
        states = A.gas_removal_states(iso, n_trailing=1, water_heater_share=0.5)
    # heating has no capacity on any day (9/30 a day is below the 0.4 floor): 0 placed
    assert states["appliance_therms"] == {
        "billed": 9.0, "water_heater": 4.5, "other_floor_uses": 4.5, "furnace": 0.0,
        "rest": 0.0, "furnace_clipped_to_billed": 0.0}, states
    # 4.5 therms at 2.00 + 0.50 + 0.12 = 2.62 -> 11.79
    assert states["gas_savings_usd"]["water_heater_alone"] == 11.79, states
    assert states["gas_savings_usd"]["furnace_alone"] == 0.0, states
    return "half of a 9-therm placed floor is 4.5 therms for the water heater and 4.5 for the floor's other uses"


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
    """Two price bases over the same two appliances, where repricing reverses
    the payback ranking.

    Basis 1: water heater 200/yr for 4000 (20.0 yr), furnace 50/yr for 14000
      (280.0 yr), joint 230.
        water heater then furnace: furnace adds 230 - 200 = 30 -> 466.7 yr
        furnace then water heater: water heater adds 230 - 50 = 180 -> 22.2 yr
    Basis 2: water heater 10/yr (400.0 yr), furnace 50/yr (280.0 yr), joint 55.
        water heater then furnace: furnace adds 55 - 10 = 45 -> 311.1 yr
        furnace then water heater: water heater adds 55 - 50 = 5 -> 800.0 yr

    Each basis publishes BOTH sequences under the same keys, each final step
    beside its own device and figures. Neither basis marks a sequence as
    chosen, so a renderer cannot take one basis's device with another's
    figure, or present either sequence as the order."""
    one = A.sequenced_step_paybacks(_SEQ_STEPS, 230.0, 20.0, 0.0)
    two = A.sequenced_step_paybacks(
        {"water_heater": {"install_usd": 4000, "annual_net_savings_usd": 10.0},
         "furnace": {"install_usd": 14000, "annual_net_savings_usd": 50.0}},
        55.0, 5.0, 0.0)

    def finals(q):
        return {key: (o["final_step"]["step"], o["final_step"]["standalone_payback_years"],
                      o["final_step"]["annual_incremental_net_savings_usd"],
                      o["final_step"]["payback_years"]) for key, o in q["by_order"].items()}

    assert finals(one) == {
        "water_heater_then_furnace": ("furnace", 280.0, 30.0, 466.7),
        "furnace_then_water_heater": ("water_heater", 20.0, 180.0, 22.2)}, finals(one)
    assert finals(two) == {
        "water_heater_then_furnace": ("furnace", 280.0, 45.0, 311.1),
        "furnace_then_water_heater": ("water_heater", 400.0, 5.0, 800.0)}, finals(two)
    for q in (one, two):
        assert q["sequence_kind"] == "illustrative", q
        assert "neither is a chosen or preferred sequence" in q["sequence_note"], q
        assert q["installation_order"] == "not_determined", q
        assert "chosen_order_final_step" not in q and "chosen_order" not in q, q
    assert one["annual_comparison"]["step_with_lower_cost_and_larger_annual_saving"] == "water_heater"
    assert two["annual_comparison"]["step_with_lower_cost_and_larger_annual_saving"] is None
    return ("both sequences on both bases: the furnace as final step adds $30 (466.7 yr) or $45 "
            "(311.1 yr), the water heater $180 (22.2 yr) or $5 (800.0 yr); none is a chosen order")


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
    """End to end. On each price basis, for BOTH sequences, the final step's
    NET saving equals its final-step GAS saving from the two priced states
    (first appliance removed, both removed) less the electricity the joint
    rebill adds beyond the first appliance's own: no standalone figure and no
    overlap enters. The standalone figures beside it are the same states, to
    the cent."""
    _require_archive()
    out = A.build()
    joint_electric = out["joint_electric_cost_scenario"]["electric_cost_increase_usd"]
    wh = out["water_heater_conversion"]["payback"]["central_3.88"]
    furnace_electric = out["furnace_conversion"]["payback_central_cop_3_5"][
        "annual_electric_cost_increase_usd"]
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
        q = block["sequenced_step_paybacks"]
        assert q["sequence_kind"] == "illustrative" and "chosen_order" not in q, (label, q)
        for sequence, first_removed, first_electric, final_step in (
                ("water_heater_then_furnace", "water_heater_removed",
                 wh["annual_electric_cost_increase_usd"], "furnace"),
                ("furnace_then_water_heater", "furnace_removed", furnace_electric,
                 "water_heater")):
            final_gas = round(charges[first_removed] - charges["both_removed"], 2)
            final_net = round(final_gas - (joint_electric - first_electric), 2)
            block_final = q["by_order"][sequence]["final_step"]
            assert block_final["step"] == final_step, (label, sequence, block_final)
            assert abs(block_final["annual_incremental_net_savings_usd"] - final_net) < 0.021, (
                label, sequence, block_final, final_net)
            seen.append(f"{label} {final_step} ${block_final['annual_incremental_net_savings_usd']}/yr "
                        f"({block_final['payback_years']} yr)")
        assert states["marginal_slice_check"]["agrees_with_state_difference"] is True
        assert states["flat_rate_check"]["agrees"] is True
        assert states["therms_removed_beyond_billed"] == 0.0, (label, states)
    printed = out["sequencing_and_paybacks"]["gas_states"]["as_billed_vs_printed_usd"]
    assert abs(printed["difference_usd"]) < 1.0, printed
    return "each final step from two priced states: " + "; ".join(seen)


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
    # ampacity_verdict can never be 'pass' (issue #20) -- no specific furnace heat-pump
    # model is selected
    # anywhere in this issue's own analysis, so a real fit is never
    # knowable from this artifact, only 'fail' or 'not_determined'.
    assert hr["ampacity_verdict"] in ("fail", "not_determined"), hr
    return "build() runs end to end on the real archive and every section is internally consistent"


@case
def case_sequencing_share_robustness_wired_into_build_on_real_archive():
    """End to end on the furnace's standalone cost. The water heater has the
    shorter standalone payback at all three named shares. At the lowest it
    saves less per year than the furnace, so it does not dominate. The
    installation order is not_determined at EVERY share, the 100% share
    included, and the crossover sits below the lowest named share. Each
    scenario's annual comparison is recomputed here from its own two savings
    and two costs."""
    _require_archive()
    out = A.build()
    seq = out["sequencing_and_paybacks"]
    sr = seq["share_robustness"]
    assert set(sr["named_scenarios"]) == {
        "100pct_full_floor", "if_dryer_present_at_benchmark_low",
        "if_dryer_present_at_benchmark_high"}, sr
    assert sr["standalone_payback_ranking_same_across_named_scenarios"] is True, sr
    assert seq["standalone_payback_ranking"] == ["water_heater", "furnace"], seq
    assert seq["installation_order"] == "not_determined", seq
    assert sr["installation_order"] == "not_determined", sr
    furnace_net = out["furnace_conversion"]["payback_central_cop_3_5"]["annual_net_savings_usd"]
    for key, entry in sr["named_scenarios"].items():
        assert entry["standalone_payback_ranking"] == ["water_heater", "furnace"], (key, entry)
        assert entry["installation_order"] == "not_determined", (key, entry)
        assert entry["installation_order_missing_inputs"] == A.ORDER_MISSING_INPUTS, (key, entry)
        wh_dominates = (entry["water_heater_install_usd"] < entry["furnace_install_usd"]
                        and entry["water_heater_annual_net_savings_usd"] >= furnace_net)
        assert entry["step_with_lower_cost_and_larger_annual_saving"] == (
            "water_heater" if wh_dominates else None), (key, entry)
        for retired in ("order", "last_step", "order_status"):
            assert retired not in entry, (key, retired)
    low = sr["named_scenarios"]["if_dryer_present_at_benchmark_high"]
    assert low["water_heater_annual_net_savings_usd"] < furnace_net, low
    assert low["annual_dominance"] == "does_not_hold", low
    assert sr["named_scenarios"]["100pct_full_floor"]["annual_dominance"] == "holds"
    for retired in ("order", "last_step", "order_status", "recommended_order"):
        assert retired not in seq, retired
    assert sr["crossover_kind"] == "standalone_payback_crossover", sr
    assert sr["crossover_establishes_installation_order"] is False, sr
    assert sr["crossover_outcome"] == "crossing_at_share", sr
    cross = sr["crossover_water_heater_share"]
    lowest_named_share = low["water_heater_share"]
    assert cross < lowest_named_share, sr
    return (f"the same payback ranking at all three named shares, the installation order "
            f"not_determined at each, and a standalone payback crossover at {cross:.4f} "
            f"water-heater share, below the lowest illustrative scenario ({lowest_named_share})")


@case
def case_sequencing_share_robustness_marginal_basis_wired_into_build_on_real_archive():
    """End to end on the furnace's marginal-over-AC-replacement cost. At the
    high-dryer share the furnace has the shorter payback, costs less ($4,098
    against $4,200) and saves more per year: it dominates on the annual
    figures. The installation order there is still not_determined, as at the
    two higher shares, where the water heater has the shorter payback but
    costs more."""
    _require_archive()
    out = A.build()
    sr = out["sequencing_and_paybacks"]["share_robustness"]
    mb = sr["marginal_basis"]
    assert mb is not None, sr
    assert mb["furnace_payback_years_basis"] == "marginal_over_ac_replacement", mb
    assert mb["standalone_payback_ranking_same_across_named_scenarios"] is False, mb
    lo = mb["named_scenarios"]["if_dryer_present_at_benchmark_high"]
    assert lo["standalone_payback_ranking"] == ["furnace", "water_heater"], lo
    assert lo["furnace_install_usd"] == out["furnace_conversion"]["install_cost_marginal_over_ac_usd"]
    assert lo["furnace_install_usd"] == 4098 and lo["water_heater_install_usd"] == 4200, lo
    assert lo["furnace_annual_net_savings_usd"] > lo["water_heater_annual_net_savings_usd"], lo
    assert lo["step_with_lower_cost_and_larger_annual_saving"] == "furnace", lo
    assert lo["installation_order"] == "not_determined", lo
    for key in ("100pct_full_floor", "if_dryer_present_at_benchmark_low"):
        entry = mb["named_scenarios"][key]
        assert entry["standalone_payback_ranking"] == ["water_heater", "furnace"], entry
        assert entry["water_heater_install_usd"] > entry["furnace_install_usd"], entry
        assert entry["annual_dominance"] == "does_not_hold", entry
        assert entry["installation_order"] == "not_determined", entry
    assert mb["crossover_outcome"] == "crossing_at_share", mb
    assert mb["crossover_water_heater_share"] > sr["crossover_water_heater_share"], (
        "the marginal-basis crossover share (a shorter furnace payback) must sit "
        "ABOVE the standalone-basis crossover share", sr, mb)
    return (f"marginal basis: the furnace dominates annually at the high-dryer share and the order "
            f"is still not_determined (crossover at {mb['crossover_water_heater_share']:.4f} "
            f"share, vs {sr['crossover_water_heater_share']:.4f} on the standalone basis)")


@case
def case_printed_less_modeled_residual_hand_calc():
    """Printed charges 900.00. The modeled as-billed state is 899.50 and the
    both-removed state 199.50, so the modeled joint gas saving is 700.00.
        residual = 900.00 - 700.00 = 200.00
                 = 199.50 still billed + (900.00 - 899.50) printed vs modeled
    A joint saving that is not the difference of those two states (650.00)
    stops the build."""
    got = A.printed_less_modeled_residual(900.0, 700.0, 899.5, 199.5)
    assert got["residual_usd"] == 200.0, got
    assert got["components_usd"] == {
        "gas_still_billed_in_the_both_removed_state": 199.5,
        "printed_charges_less_modeled_as_billed_state": 0.5}, got
    assert got["label"] == ("residual between the statements' printed charges and the "
                            "modeled joint gas saving"), got
    assert "not the value of the regression's heating therms" in got["note"], got
    try:
        A.printed_less_modeled_residual(900.0, 650.0, 899.5, 199.5)
    except SystemExit as exc:
        assert "components sum to" in str(exc), exc
    else:
        raise AssertionError("a residual that does not match its components was published")
    return "900.00 printed less a 700.00 joint saving leaves 200.00: 199.50 still billed plus 0.50 printed-vs-modeled"


@case
def case_real_archive_residual_allocation_and_period_kinds():
    """End to end, each figure recomputed here from other published figures
    or from the public CSVs.
      residual: printed charges (sum of the twelve statements' billed_amount
        in data/bill_periods_gas.csv) less the joint gas saving; it is not
        labeled as the value of unplaced heating therms.
      allocation: per statement, water heater + other floor uses + furnace +
        rest = billed therms, and no statement removes more than it billed.
      period kinds: statement therms from data/gas_bill_summary.csv, calendar
        month therms from data/gas_monthly_therms.csv, kept apart."""
    _require_archive()
    out = A.build()
    rec = out["reconciliation"]
    assert "unattributed_heating_signal" not in rec, sorted(rec)
    residual = rec["printed_charges_less_modeled_joint_saving"]
    states = out["sequencing_and_paybacks"]["gas_states"]
    summary = pd.read_csv(ROOT / "data" / "gas_bill_summary.csv")
    printed = round(float(summary["total_gas_service"].sum()), 2)
    assert residual["printed_charges_usd"] == printed, (residual, printed)
    assert residual["residual_usd"] == round(printed - states["gas_savings_usd"]["both"], 2)
    assert residual["label"].startswith("residual between"), residual
    not_placed = rec["regression_heating_therms_not_allocated"]
    assert not_placed["usd"] == "not_determined", not_placed
    assert not_placed["not_allocated_therms_yr"] == round(
        not_placed["regression_heating_therms_yr"] - not_placed["allocated_heating_therms_yr"], 2)
    for row in states["by_statement"]:
        placed = (row["water_heater_therms"] + row["other_floor_uses_therms"]
                  + row["furnace_therms"] + row["rest_therms"])
        assert abs(placed - row["billed_therms"]) < 0.021, row
        assert row["water_heater_therms"] + row["furnace_therms"] <= row["billed_therms"] + 0.011, row
    june = next(r for r in states["by_statement"] if r["statement_date"] == "2026-06-01")
    assert (june["billed_therms"], june["water_heater_therms"], june["furnace_therms"]) == (
        15.0, 11.28, 3.72), june
    assert june["furnace_therms_clipped_to_billed"] == 2.12 and june["rest_therms"] == 0.0, june
    alloc = out["therm_allocation"]
    assert alloc["gas_and_electricity_use_the_same_therms"] is True, alloc
    furnace = alloc["by_appliance"]["furnace"]
    assert abs(furnace["gas_state_therms_removed"] - furnace["electric_load_therms"]) < 0.011
    assert abs(furnace["electric_load_therms"] * 29.3 * 0.78 / 3.5
               - out["joint_electric_cost_scenario"]["furnace_added_kwh"]) < 0.6, furnace
    kinds = out["gas_usage_by_period_kind"]
    stmts = kinds["statement_period_therms"]
    assert sorted(s["therms"] for s in stmts["statements"]) == sorted(
        float(t) for t in summary["therms"]), stmts
    assert stmts["annual_therms"] == float(summary["therms"].sum()), stmts
    months = pd.read_csv(ROOT / "data" / "gas_monthly_therms.csv", dtype={"month": str})
    cal = kinds["calendar_month_meter_therms"]
    assert [(m["month"], m["therms"]) for m in cal["months"]] == [
        (r["month"], float(r["therms"])) for _, r in months.iterrows()], cal
    by_month = {m["month"]: m for m in cal["months"]}
    assert (by_month["2025-12"]["therms"], by_month["2026-01"]["therms"]) == (67.0, 65.9), by_month
    by_stmt = {s["statement_date"]: s["therms"] for s in stmts["statements"]}
    assert (by_stmt["2025-12-30"], by_stmt["2026-01-29"]) == (61.0, 72.0), by_stmt
    assert stmts["highest"]["therms"] == 72.0 and cal["highest_complete_month"]["therms"] == 67.0
    assert cal["partial_months"] == ["2025-07", "2026-07"], cal
    return (f"residual ${residual['residual_usd']} = printed less the joint saving; every statement's "
            "therms add back; December and January are 67.0 and 65.9 meter therms but 61 and 72 "
            "statement therms, under separate keys")


def _two_statement_floor_fixture():
    """Two 30-day statements, one flat price per therm (the 100-therm
    allowance is never reached): April bills 20 therms, June bills 9.
    At a 0.5-therm/day floor the regression wants 15 therms in each (30 a
    year); April holds 15 and June only the 9 it billed, so the ALLOCATED
    floor is 24 therms."""
    rows, detail = [], []
    for statement_date, period, therms in (
            ("2025-05-02", "Apr 01, 2025 - Apr 30, 2025", 20.0),
            ("2025-07-02", "Jun 01, 2025 - Jun 30, 2025", 9.0)):
        rows.append((statement_date, period, therms, 50.0, 100.0))
        detail += _single_segment_detail(
            statement_date, period, period_days=30, therms=therms,
            baseline_rate=2.0, nonbaseline_rate=2.4, energy_rate=0.5, other_fees_rate=0.12)
    return _make_periods_df(rows), detail


@case
def case_named_dryer_therms_leave_the_allocated_floor_less_that_quantity():
    """Hand calculation on _two_statement_floor_fixture(): the regression
    floor is 30 therms, the allocated floor 24 (April 15 + June 9).
      a 6-therm dryer leaves 24 - 6 = 18 therms: share 18/24 = 0.75,
        April 15 x 0.75 = 11.25 and June 9 x 0.75 = 6.75
      a 12-therm dryer leaves 24 - 12 = 12 therms: share 0.5
    Every therm costs 2.00 + 0.50 + 0.12 = 2.62, so the three scenarios avoid
    24 x 2.62 = 62.88, 18 x 2.62 = 47.16 and 12 x 2.62 = 31.44.
    A percentage taken from the 30-therm regression floor (6/30 = 20%) and
    applied to the 24 allocated therms would leave 19.2 and price a 4.8-therm
    dryer. A dryer that takes the whole allocated floor stops the build."""
    periods_df, detail = _two_statement_floor_fixture()
    iso = {"floor_therms_per_day": 0.5}
    with _GasDetailFixture(periods_df, detail):
        assert abs(A.allocated_floor_therms(iso) - 24.0) < 1e-9
        shares = A.water_heater_share_scenarios(iso, [6.0, 12.0])
        assert shares == {
            "100pct_full_floor": {"water_heater_share": 1.0, "dryer_therms_yr": 0.0},
            "if_dryer_present_at_benchmark_low": {"water_heater_share": 0.75, "dryer_therms_yr": 6.0},
            "if_dryer_present_at_benchmark_high": {"water_heater_share": 0.5, "dryer_therms_yr": 12.0},
        }, shares
        rows, usd, therms = A.floor_savings_by_period(iso, water_heater_share=0.75)
        assert [r["floor_therms_attributed"] for r in rows] == [11.25, 6.75], rows
        assert (therms, usd) == (18.0, 47.16), (therms, usd)
        result = A.water_heater_share_sensitivity(
            iso, _synthetic_frame(n_days=10), dryer_therms_yr_range=[6.0, 12.0],
            cooking_therms_yr_range=[3.0, 5.0], headline_uef="central_3.88",
            regression_floor_therms_yr=30.0)
        for bad in (24.0, 25.0):
            try:
                A.water_heater_share_scenarios(iso, [6.0, bad])
            except SystemExit as exc:
                assert "zero-or-negative" in str(exc), exc
            else:
                raise AssertionError(f"a {bad}-therm dryer on a 24-therm floor was priced")
    got = {k: (v["dryer_therms_yr"], v["allocated_floor_therms_yr"], v["floor_therms_annual"],
               v["water_heater_share"], v["floor_savings_annual_usd"])
           for k, v in result["scenarios"].items()}
    assert got == {
        "100pct_full_floor": (0.0, 24.0, 24.0, 1.0, 62.88),
        "if_dryer_present_at_benchmark_low": (6.0, 24.0, 18.0, 0.75, 47.16),
        "if_dryer_present_at_benchmark_high": (12.0, 24.0, 12.0, 0.5, 31.44),
    }, got
    check = result["benchmark_incompatibility_check"]
    # 12 + 5 = 17 therms fit in the 24 allocated: residual share 1 - 17/24 = 0.292
    assert (check["verdict"], check["mechanical_residual_water_heater_share"],
            check["combined_therms_yr"]) == ("not_triggered", 0.292, 17.0), check
    # the percentages are of the 30-therm regression floor, and are labeled so
    assert (check["dryer_benchmark_high_pct_of_floor"], check["cooking_benchmark_high_pct_of_floor"],
            check["pct_of_floor_denominator"]) == (40.0, 16.7, "regression_floor_therms_yr"), check
    return ("a 6-therm dryer leaves 18 of 24 allocated floor therms ($47.16) and a 12-therm "
            "dryer 12 ($31.44); the 30-therm regression floor sets no priced quantity")


def _two_statement_schedule():
    """Electric window 2026-01-05 to 2026-01-14 (_synthetic_frame). Statement
    S1 holds 3 therms on each of 2025-01-05 and 2025-01-06, a year before the
    window; S2 holds 1 therm on each of 2026-01-07 to 2026-01-10."""
    s1 = [(dt.date(2025, 1, 5), 3.0), (dt.date(2025, 1, 6), 3.0)]
    s2 = [(dt.date(2026, 1, 7) + dt.timedelta(days=i), 1.0) for i in range(4)]
    return [("S1", s1), ("S2", s2)]


@case
def case_statement_therms_are_carried_into_the_electric_schedule():
    """Hand calculation on _two_statement_schedule(), 10 therms in all,
    converted at 10 kWh a therm (100 kWh):
      S1's 6 therms land on 2026-01-05 and 2026-01-06, the window's days with
        the same calendar date: 30 kWh each, 60 kWh for the statement
      S2's 4 therms stay on their own dates: 10 kWh a day, 40 kWh
      2026-01-11 to 2026-01-14 hold no statement day and get nothing
    Read back from the series, S1 converts 60 / 10 = 6 therms and S2 4.
    A load spread evenly over the ten days instead puts 10 kWh on every day:
    S1's two days would convert 2 therms against the 6 its gas state removes,
    and the per-statement check stops the build. A statement day with no
    matching calendar date in the window stops it too."""
    d = _synthetic_frame(n_days=10)
    schedule = A.water_heater_electric_schedule(d, _two_statement_schedule())
    by_day = schedule["therms_by_electric_day"]
    assert {str(k): v for k, v in by_day.items() if v} == {
        "2026-01-05": 3.0, "2026-01-06": 3.0, "2026-01-07": 1.0, "2026-01-08": 1.0,
        "2026-01-09": 1.0, "2026-01-10": 1.0}, by_day
    counts = [(s["statement_date"], s["therms"], s["days_on_the_same_date"],
               s["days_on_the_same_calendar_date_of_the_electric_window"])
              for s in schedule["by_statement"]]
    assert counts == [("S1", 6.0, 0, 2), ("S2", 4.0, 4, 0)], counts

    added, _ = A.build_wh_load_series(d, 100.0, by_day)
    dates = d["dt"].dt.date
    for key, series in added.items():
        day_kwh = series.groupby(dates).sum()
        got = [round(float(day_kwh[dt.date(2026, 1, 5) + dt.timedelta(days=i)]), 9) for i in range(10)]
        assert got == [30.0, 30.0, 10.0, 10.0, 10.0, 10.0, 0.0, 0.0, 0.0, 0.0], (key, got)
    jan5 = added["uniform"][dates == dt.date(2026, 1, 5)]
    assert len(jan5) == 96 and abs(float(jan5.max()) - 30.0 / 96) < 1e-12 \
        and abs(float(jan5.min()) - 30.0 / 96) < 1e-12, jan5.describe()

    gas = [("S1", 6.0), ("S2", 4.0)]
    state_rows = [{"statement_date": "S1", "water_heater_therms": 6.0},
                  {"statement_date": "S2", "water_heater_therms": 4.0}]
    electric = A.statement_electric_therms(d, added["uniform"], schedule, 10.0)
    rows = A.statement_therms_comparison("water heater", gas, electric, 10.0, 10.0,
                                         state_rows, "water_heater_therms")
    assert [(r["gas_state_therms_removed"], r["electric_load_therms"], r["electric_load_kwh"],
             r["difference_therms"]) for r in rows] == [(6.0, 6.0, 60.0, 0.0), (4.0, 4.0, 40.0, 0.0)], rows

    even, _ = A.build_wh_load_series(d, 100.0)
    spread = A.statement_electric_therms(d, even["uniform"], schedule, 10.0)
    assert [round(e["electric_load_therms"], 9) for e in spread] == [2.0, 4.0], spread
    try:
        A.statement_therms_comparison("water heater", gas, spread, 10.0, 10.0,
                                      state_rows, "water_heater_therms")
    except SystemExit as exc:
        assert "S1" in str(exc) and "not on one statement allocation" in str(exc), exc
    else:
        raise AssertionError("an evenly spread load passed the per-statement therm check")
    # a gas state row that disagrees with the allocation stops the build as well
    try:
        A.statement_therms_comparison(
            "water heater", gas, electric, 10.0, 10.0,
            [{"statement_date": "S1", "water_heater_therms": 5.75}, state_rows[1]],
            "water_heater_therms")
    except SystemExit as exc:
        assert "S1" in str(exc), exc
    else:
        raise AssertionError("a gas state row unlike the allocation passed the check")
    try:
        A.water_heater_electric_schedule(d, [("S3", [(dt.date(2025, 3, 1), 1.0)])])
    except SystemExit as exc:
        assert "no day with the same calendar date" in str(exc), exc
    else:
        raise AssertionError("a statement day with no destination in the electric window was placed")
    try:
        A.build_wh_load_series(d, 100.0, {dt.date(2025, 1, 5): 1.0})
    except SystemExit as exc:
        assert "days of the" in str(exc) and "electric window only" in str(exc), exc
    else:
        raise AssertionError("a schedule day outside the electric window was accepted")
    return ("S1's 6 therms convert as 60 kWh on the two window days with its calendar dates and "
            "S2's 4 as 40 kWh on its own; an even spread converts 2 therms for S1 and is refused")


def _june_statement_schedule():
    """Electric window 2026-01-05 to 2026-01-14 (_synthetic_frame). Two
    statements carry the labels of real ones; their days sit inside the
    synthetic window. "2026-06-01" holds 1.5 therms on each of the first four
    days (6 therms); "2026-06-30" holds 4 therms over the last six days."""
    start = dt.date(2026, 1, 5)
    june_1 = [(start + dt.timedelta(days=i), 1.5) for i in range(4)]
    june_30 = [(start + dt.timedelta(days=4 + i), 4.0 / 6) for i in range(6)]
    return [("2026-06-01", june_1), ("2026-06-30", june_30)]


@case
def case_statement_check_reads_the_series_the_billing_calls_priced():
    """The per-statement check must fail when a billing call prices the flat
    schedule, so it has to read the billed series, not one built again.

    _june_statement_schedule(): 10 therms on ten days. The dated schedule
    puts 6 therms on the 2026-06-01 statement's four days; a flat schedule
    puts 1 therm on every day, 4 on those four days. Each billing call hands
    back the series it priced (billed_series). Read back per statement:
      dated schedule at the billing call -> 6 therms against 6: passes
      flat schedule at the billing call  -> 4 therms against 6: the check
        stops on the 2026-06-01 comparison
    for the standalone re-bill (every UEF and schedule case) and for the
    joint re-bill. The joint figure is reproduced by re-billing the sum of
    the two series handed back, so they are the series that were priced."""
    d = _synthetic_frame(n_days=10)
    schedule = A.water_heater_electric_schedule(d, _june_statement_schedule())
    by_day = schedule["therms_by_electric_day"]
    gas = [(st["statement_date"], st["therms"]) for st in schedule["by_statement"]]
    assert [(s, round(t, 9)) for s, t in gas] == [("2026-06-01", 6.0), ("2026-06-30", 4.0)], gas
    state_rows = [{"statement_date": "2026-06-01", "water_heater_therms": 6.0},
                  {"statement_date": "2026-06-30", "water_heater_therms": 4.0}]

    def check(series, kwh_per_therm):
        electric = A.statement_electric_therms(d, series, schedule, kwh_per_therm)
        return electric, A.statement_therms_comparison(
            "water heater", gas, electric, 10.0, 10.0, state_rows, "water_heater_therms")

    def refused_on_june_1(series, kwh_per_therm, label):
        electric = A.statement_electric_therms(d, series, schedule, kwh_per_therm)
        assert round(electric[0]["electric_load_therms"], 9) == 4.0, (label, electric)
        try:
            A.statement_therms_comparison(
                "water heater", gas, electric, 10.0, 10.0, state_rows, "water_heater_therms")
        except SystemExit as exc:
            assert "on the 2026-06-01 statement" in str(exc) and "removes 6.0 therms" in str(exc) \
                and "converts 4.0000" in str(exc), (label, exc)
        else:
            raise AssertionError(f"{label}: a flat schedule at the billing call passed the check")

    def kwh_per_therm_of(uef_key):
        return hpc.KWH_PER_THERM * A.GAS_WH_UEF / A.HPWH_UEF_SCENARIOS[uef_key]

    dated, flat = {}, {}
    A.wh_electric_cost_scenarios(d, 10.0, by_day, billed_series=dated)
    A.wh_electric_cost_scenarios(d, 10.0, None, billed_series=flat)
    assert set(dated) == set(flat) == {(u, k) for u in A.HPWH_UEF_SCENARIOS
                                       for k in ("uniform", "super_off_peak", "on_peak")}
    for (uef_key, dist_key), series in dated.items():
        _, rows = check(series, kwh_per_therm_of(uef_key))
        assert [r["electric_load_therms"] for r in rows] == [6.0, 4.0], (uef_key, dist_key, rows)
    for (uef_key, dist_key), series in flat.items():
        refused_on_june_1(series, kwh_per_therm_of(uef_key), f"standalone {uef_key}/{dist_key}")

    _, furnace_iso, cop, _, _, _ = _joint_interaction_inputs(0.05)
    kwh_per_therm = kwh_per_therm_of("central_3.88")
    wh_kwh = 10.0 * kwh_per_therm
    joint_dated, joint_flat = {}, {}
    priced = A.joint_electric_cost_scenario(d, furnace_iso, cop, wh_kwh, by_day,
                                            billed_series=joint_dated)
    A.joint_electric_cost_scenario(d, furnace_iso, cop, wh_kwh, None, billed_series=joint_flat)
    assert set(joint_dated) == set(joint_flat) == {"furnace", "water_heater"}
    increase, _ = _rebill_with_added_series(d, joint_dated["furnace"] + joint_dated["water_heater"])
    assert round(increase, 2) == priced["electric_cost_increase_usd"], (increase, priced)
    _, rows = check(joint_dated["water_heater"], kwh_per_therm)
    assert [r["electric_load_therms"] for r in rows] == [6.0, 4.0], rows
    refused_on_june_1(joint_flat["water_heater"], kwh_per_therm, "joint")
    return ("billed on the dated schedule, the 2026-06-01 statement reads back 6 therms and passes; "
            "billed flat it reads back 4 and the check stops, standalone and joint")


@case
def case_real_archive_flat_schedule_at_the_joint_billing_call_stops_the_build():
    """build() with the joint billing call given no dated schedule (an
    in-memory substitution) must stop at the per-statement check. The series
    that call priced reads back 30 x 134.20 / 365 = 11.03 therms on the
    2026-06-01 statement, against the 11.28 its gas state removes."""
    _require_archive()
    real = A.joint_electric_cost_scenario
    captured = {}

    def flat_joint(d, furnace_iso, furnace_cop, ann_wh_kwh, wh_day_therms=None, billed_series=None):
        out = real(d, furnace_iso, furnace_cop, ann_wh_kwh, None, billed_series=billed_series)
        captured.update(billed_series or {})
        return out

    A.joint_electric_cost_scenario = flat_joint
    try:
        try:
            A.build()
        except SystemExit as exc:
            message = str(exc)
        else:
            raise AssertionError("build() accepted a flat schedule at the joint billing call")
    finally:
        A.joint_electric_cost_scenario = real
    assert "water heater" in message and "not on one statement allocation" in message, message
    d = br.load()
    schedule = A.water_heater_electric_schedule(
        d, A.water_heater_statement_days(hpc.isolate_heating_therms()))
    read_back = {e["statement_date"]: e["electric_load_therms"] for e in A.statement_electric_therms(
        d, captured["water_heater"], schedule, 29.3 * 0.60 / 3.88)}
    assert round(read_back["2026-06-01"], 2) == 11.03 == round(30 * 134.20 / 365, 2), read_back
    return ("a flat schedule at the joint billing call stops the build; that series reads back "
            "11.03 therms on the 2026-06-01 statement against 11.28 removed")


@case
def case_flat_and_interval_estimates_are_described_as_different_conversions():
    """The flat estimate's published kWh must be what its description says:
    0.376 therms/day x 365 = 137.24 therms; x 0.8 = 109.792; x 29.3 kWh/therm
    = 3,216.9; / COP 3.5 = 919.1 kWh, against 919 published. A 0.60 gas
    efficiency would give 551 kWh and a whole floor 1,149: either stops the
    build, as does a decomposition without the two inputs."""
    A.check_flat_estimate_assumptions({"floor_therms_day": 0.376, "hpwh_kwh": 919})
    for bad in ({"floor_therms_day": 0.376, "hpwh_kwh": 551},
                {"floor_therms_day": 0.376, "hpwh_kwh": 1149},
                {"hpwh_saving_yr": 205}):
        try:
            A.check_flat_estimate_assumptions(bad)
        except SystemExit as exc:
            assert "flat estimate" in str(exc), exc
        else:
            raise AssertionError(f"a flat estimate unlike its description passed: {bad}")
    note = A.flat_vs_interval_gap_note(134.2, "central_3.88", -69.03)
    for needed in ("price different conversions", "80% of the regression's non-heating floor",
                   "efficiency 1)", "whole floor the statements hold (134.20 therms)",
                   "efficiency of 0.6", "UEF of 3.88", "the $69.03 difference is not decomposed",
                   "electric_cost_by_scenario.central_3.88 is the schedule-only comparison",
                   "share one UEF (3.88)", "other UEF keys change the efficiency as well"):
        assert needed in note, (needed, note)
    assert "electric_cost_by_scenario changes only the schedule" not in note, note
    assert "SAME conversion" not in note and "same conversion" not in note, note
    return "the gap note states each estimate's floor share and efficiency and that $69.03 is not decomposed"


@case
def case_real_archive_dryer_rows_statement_electricity_and_rounding_labels():
    """End to end, against figures worked outside the generator.
      dryer rows: the statements hold 134.20 floor therms, so a 38-therm
        dryer leaves 96.20 and a 108-therm dryer 26.20, on the sensitivity
        and the share robustness alike (both cost bases).
      statement electricity: the 2026-06-01 statement's gas state removes
        11.28 water-heater therms. Its 30 days, 2026-04-29 to 2026-05-28,
        are re-read here from a freshly built uniform series: the kWh on
        those days / (29.3 x 0.60 / 3.88 kWh per therm) must be 11.28, where
        an even spread of 134.20 therms over 365 days gives 30 x 134.20 / 365
        = 11.03. The 2025-07-30 statement's 32 days start 27 days before the
        electric window; those 27 are placed on the window's same calendar
        dates, and 365 - 27 = 338 statement days keep their date.
      rounding: heating therms are quoted on the heat_pump_conversion.json
        basis (141.05 allocated, 4.15 clipped on four statements, 205 -
        141.05 - 4.15 = 59.80 on no statement)."""
    _require_archive()
    out = A.build()
    wh = out["water_heater_conversion"]
    scenarios = wh["water_heater_share_sensitivity"]["scenarios"]
    assert wh["floor_therms_annual"] == 134.2, wh["floor_therms_annual"]
    expected = {"100pct_full_floor": (0.0, 134.2, 1.0),
                "if_dryer_present_at_benchmark_low": (38.0, 96.2, 0.7168),
                "if_dryer_present_at_benchmark_high": (108.0, 26.2, 0.1952)}
    for key, (dryer, left, share) in expected.items():
        s = scenarios[key]
        assert (s["dryer_therms_yr"], s["floor_therms_annual"], s["water_heater_share"],
                s["allocated_floor_therms_yr"]) == (dryer, left, share, 134.2), (key, s)
        assert round(s["allocated_floor_therms_yr"] - s["dryer_therms_yr"], 2) == s["floor_therms_annual"]
        sr = out["sequencing_and_paybacks"]["share_robustness"]
        for basis in (sr, sr["marginal_basis"]):
            named = basis["named_scenarios"][key]
            assert named["water_heater_share"] == share, (key, named)
            assert named["water_heater_annual_net_savings_usd"] == s["annual_net_savings_usd"], (key, named, s)
            assert named["water_heater_payback_years"] == s["payback"]["central_install"]["payback_years"]

    alloc = out["therm_allocation"]
    assert alloc["gas_and_electricity_use_the_same_therms_on_every_statement"] is True, alloc
    wh_rows = alloc["by_appliance"]["water_heater"]["by_statement"]
    state_rows = out["sequencing_and_paybacks"]["gas_states"]["by_statement"]
    assert len(wh_rows) == len(state_rows) == 12
    for row, state in zip(wh_rows, state_rows):
        assert row["statement_date"] == state["statement_date"], (row, state)
        assert row["gas_state_therms_removed"] == state["water_heater_therms"], (row, state)
        assert abs(row["electric_load_therms"] - state["water_heater_therms"]) <= 0.01, (row, state)
    for row, state in zip(alloc["by_appliance"]["furnace"]["by_statement"], state_rows):
        assert row["gas_state_therms_removed"] == state["furnace_therms"], (row, state)
        assert abs(row["electric_load_therms"] - state["furnace_therms"]) <= 0.01, (row, state)
    june = next(r for r in wh_rows if r["statement_date"] == "2026-06-01")
    assert (june["gas_state_therms_removed"], june["electric_load_therms"]) == (11.28, 11.28), june
    assert round(30 * 134.20 / 365, 2) == 11.03
    first = next(r for r in wh_rows if r["statement_date"] == "2025-07-30")
    assert (first["statement_days"], first["days_on_the_same_date"],
            first["days_on_the_same_calendar_date_of_the_electric_window"]) == (32, 5, 27), first
    sched = alloc["water_heater_electric_schedule"]
    assert (sched["statement_days"], sched["days_on_the_same_date"],
            sched["days_on_the_same_calendar_date_of_the_electric_window"],
            sched["electric_days_with_no_water_heater_load"]) == (365, 338, 27, 0), sched
    # 27 of the first statement's 32 days at 9 therms / 32 days = 7.59375
    assert sched["therms_on_the_same_calendar_date_of_the_electric_window"] == 7.59375 == 27 * 9 / 32, sched
    assert abs(sched["therms_on_the_same_date"] + 7.59375
               - A.allocated_floor_therms(hpc.isolate_heating_therms())) < 1e-4, sched
    assert (sched["statement_days_outside_the_electric_window"], sched["placed_on_electric_days"],
            sched["placement_is_modeled"]) == (["2025-06-27", "2025-07-23"],
                                               ["2026-06-27", "2026-07-23"], True), sched
    first_sentence = sched["rule"].split(". ")[0]
    assert "except a statement day outside the electric window" in first_sentence \
        and "modeled placement" in first_sentence, first_sentence
    # rounded statement rows against the annual figures: 134.18 - 134.20, 141.05 - 141.04
    for states in (out["sequencing_and_paybacks"]["gas_states"],
                   out["matched_june2026_basis"]["gas_states"]):
        columns = {"billed": "billed_therms", "water_heater": "water_heater_therms",
                   "other_floor_uses": "other_floor_uses_therms", "furnace": "furnace_therms",
                   "rest": "rest_therms",
                   "furnace_clipped_to_billed": "furnace_therms_clipped_to_billed"}
        differences = states["by_statement_sum_less_annual_therms"]
        assert set(differences) == set(columns), differences
        for key, column in columns.items():
            assert differences[key] == round(
                sum(r[column] for r in states["by_statement"]) - states["appliance_therms"][key], 2), key
        assert (differences["water_heater"], differences["furnace"]) == (-0.02, 0.01), differences
        assert "accumulates" in states["appliance_therms_rounding"] \
            and "can sum to a hundredth more or less" not in states["appliance_therms_rounding"], states

    d = br.load()
    iso = hpc.isolate_heating_therms()
    schedule = A.water_heater_electric_schedule(d, A.water_heater_statement_days(iso))
    kwh_per_therm = 29.3 * 0.60 / 3.88
    series, _ = A.build_wh_load_series(d, 134.20 * kwh_per_therm, schedule["therms_by_electric_day"])
    dates = d["dt"].dt.date
    for key, one in series.items():
        in_june_statement = (dates >= dt.date(2026, 4, 29)) & (dates <= dt.date(2026, 5, 28))
        assert round(float(one[in_june_statement].sum()) / kwh_per_therm, 2) == 11.28, key
        assert abs(float(one.sum()) / kwh_per_therm - 134.20) < 1e-6, key
    moved = (dates >= dt.date(2026, 6, 27)) & (dates <= dt.date(2026, 7, 23))
    # 27 of the first statement's 32 days at 9 therms / 32 days
    assert abs(float(series["uniform"][moved].sum()) / kwh_per_therm - 27 * 9.0 / 32) < 1e-3

    rec = out["reconciliation"]
    not_placed = rec["regression_heating_therms_not_allocated"]
    assert (not_placed["allocated_heating_therms_yr"], not_placed["of_which_clipped_to_billed_therms_yr"],
            not_placed["of_which_placed_on_no_statement_therms_yr"],
            not_placed["not_allocated_therms_yr"]) == (141.05, 4.15, 59.8, 63.95), not_placed
    assert not_placed["clipped_statements"] == [
        "2025-10-29", "2026-04-30", "2026-06-01", "2026-06-30"], not_placed
    assert "no statement and no rate" not in json.dumps(out), "clipped therms sit on dated statements"
    assert "heat_pump_conversion.json" in not_placed["rounding"], not_placed
    for states in (out["sequencing_and_paybacks"]["gas_states"],
                   out["matched_june2026_basis"]["gas_states"]):
        assert "rounded to a hundredth" in states["appliance_therms_rounding"], states
    gap = rec["water_heater_vs_extended_results_gas_decomposition"]
    assert gap["difference_decomposed"] is False and "different conversions" in gap["gap_note"], gap
    assert (gap["old_estimate_assumptions"]["floor_share_converted"],
            gap["old_estimate_assumptions"]["gas_water_heater_efficiency"],
            gap["new_estimate_assumptions"]["floor_share_converted"],
            gap["new_estimate_assumptions"]["gas_water_heater_efficiency"]) == (0.8, 1.0, 1.0, 0.6), gap
    high = scenarios["if_dryer_present_at_benchmark_high"]
    return (f"a 108-therm dryer leaves 26.20 therms (${high['floor_savings_annual_usd']} gas, "
            f"{high['payback']['central_install']['payback_years']} yr); the 2026-06-01 statement "
            "converts the 11.28 therms its gas state removes; heating therms quote one rounding basis")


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
