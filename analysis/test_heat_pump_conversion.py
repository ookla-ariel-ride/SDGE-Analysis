#!/usr/bin/env python3
"""Tests for heat_pump_conversion.py (issue #1).

Same pattern as test_dsgs_vpp_backtest.py / test_tou_structure_stress.py:
point household.PATH at a synthetic household BEFORE importing so this file
always imports cleanly (has_gas: true, since this whole module is gas-only),
and gate archive-dependent cases (the real measured year, the real gas
export, byte-identical regeneration) behind SkipCase rather than failing.

Run from the repo root:  ./.venv/bin/python analysis/test_heat_pump_conversion.py
"""
import datetime as dt
import glob
import json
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
_HH_YAML = (
    "household:\n  pto_date: 2019-12-01\n  has_ev: true\n  has_gas: true\n"
    "location:\n  lat: 33.0\n"
    "solar:\n  install_invoice_usd: 30000\n  install_paid_date: 2019-12-01\n"
    "charger:\n  kw: 11.5\ncleaning_history: []\n"
    "misc:\n  miles_per_year: 12000\n  supercharge_kwh_yr: 500\n")
_hh.PATH.write_text(_HH_YAML)
_hh._cache = None

import rates as R                        # noqa: E402
import behavior_rebuild as br            # noqa: E402
import heat_pump_conversion as hpc       # noqa: E402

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
# Synthetic gas/weather fixtures for the pure isolation-method unit tests --
# no private archive needed for these.
# ---------------------------------------------------------------------------
def _synthetic_gas_and_weather(tmp_path, floor=0.4, slope=0.15, days=365,
                               start=dt.date(2025, 1, 1)):
    """A year of gas.csv + weather_daily_tmean.csv whose HDD regression and
    summer-baseline floor are hand-computable: constant floor plus a slope
    times a triangular seasonal HDD wave, so both isolation methods can be
    checked against a known answer, not just against each other."""
    dates = [start + dt.timedelta(days=i) for i in range(days)]
    rows_gas = ["Name,Test\nAddress,Test\nAccount Number,0\nDisclaimer,x\n"
               "Title,x\nResource,Gas\nMeter Number,1\nInterval UOM,Day\n"
               "Reading Start,x\nReading End,x\nTotal Duration,x\n"
               "Total Usage,x\nUOM,Therms\n"
               "Meter Number,Date,Start Time,Duration,Consumption\n"]
    rows_w = ["header\n"]
    therms_by_date = {}
    tf_by_date = {}
    for i, d in enumerate(dates):
        # a triangular HDD wave: 0 at day 0/364 (mid-summer-ish), peaking mid-year
        frac = abs((i - days / 2) / (days / 2))   # 0 at center, 1 at the ends
        hdd = 30 * frac                            # 0..30 HDD/day
        tf = 65 - hdd
        therms = floor + slope * hdd
        therms_by_date[d] = therms
        tf_by_date[d] = tf
        rows_gas.append(f'"1","{d.month}/{d.day}/{d.year}","6:59 AM","Day","{therms:.4f}"\n')
        rows_w.append(f"{d.isoformat()},{tf:.2f}\n")
    (tmp_path / "gas.csv").write_text("".join(rows_gas))
    (tmp_path / "weather_daily_tmean.csv").write_text("".join(rows_w))
    return therms_by_date, tf_by_date


def _months_of(dates_map, months):
    return [d for d in dates_map if d.month in months]


# ---------------------------------------------------------------------------
# bill_gas_detail.csv fixtures (issue #109) -- gas_savings_by_period() now
# requires a companion segment-detail file alongside bill_periods_gas.csv;
# every case below builds both together so a period that never split (the
# common case) reproduces the old period-level numbers exactly (one segment
# covering the whole period, per charge type).
# ---------------------------------------------------------------------------
def _gas_detail_rows(statement_date, period, gas_service, gas_energy, other_fees):
    """gas_service: [(segment_days, baseline_rate, nonbaseline_rate), ...]
    gas_energy:  [(segment_days, energy_rate), ...]
    other_fees:  [(segment_therms, other_fees_rate), ...]
    -- one dict per row, matching bill_gas_detail.csv's real schema."""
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
    """The trivial, never-split case: one segment per charge type, covering
    the whole period -- algebraically identical to the old period-level
    computation (this is the regression-safety fixture shape)."""
    return _gas_detail_rows(
        statement_date, period,
        gas_service=[(period_days, baseline_rate, nonbaseline_rate)],
        gas_energy=[(period_days, energy_rate)],
        other_fees=[(therms, other_fees_rate)])


def _write_gas_fixture(tmp, periods_df, detail_rows):
    periods_csv = tmp / "bill_periods_gas.csv"
    detail_csv = tmp / "bill_gas_detail.csv"
    periods_df.to_csv(periods_csv, index=False)
    pd.DataFrame(detail_rows).to_csv(detail_csv, index=False)
    return periods_csv, detail_csv


class _GasFixture:
    """Context manager: points hpc.GAS_PERIODS_CSV/GAS_DETAIL_CSV at a
    temporary fixture pair for the duration of the `with` block, restoring
    the real paths afterward -- used by every gas_savings_by_period() case
    below instead of hand-rolling the same try/finally each time."""

    def __init__(self, periods_df, detail_rows):
        self.periods_df = periods_df
        self.detail_rows = detail_rows

    def __enter__(self):
        self._td = tempfile.TemporaryDirectory()
        tmp = pathlib.Path(self._td.name)
        periods_csv, detail_csv = _write_gas_fixture(tmp, self.periods_df, self.detail_rows)
        self._real = (hpc.GAS_PERIODS_CSV, hpc.GAS_DETAIL_CSV)
        hpc.GAS_PERIODS_CSV, hpc.GAS_DETAIL_CSV = str(periods_csv), str(detail_csv)
        return self

    def __exit__(self, *exc):
        hpc.GAS_PERIODS_CSV, hpc.GAS_DETAIL_CSV = self._real
        self._td.cleanup()
        return False


@case
def case_summer_baseline_recovers_the_known_floor():
    with tempfile.TemporaryDirectory() as td:
        tmp = pathlib.Path(td)
        _synthetic_gas_and_weather(tmp, floor=0.4, slope=0.15)
        real_gas_csv, real_weather = hpc.GAS_CSV, hpc.WEATHER_CSV
        hpc.GAS_CSV, hpc.WEATHER_CSV = str(tmp / "gas.csv"), str(tmp / "weather_daily_tmean.csv")
        try:
            gas_daily = hpc.load_gas_daily()
            daily_floor, ann_floor = hpc.summer_baseline_floor(gas_daily)
        finally:
            hpc.GAS_CSV, hpc.WEATHER_CSV = real_gas_csv, real_weather
    # SUMMER_MONTHS sits near the low-HDD (near-zero-heating) end of the
    # triangular wave by construction (frac near 1 at day 0/364, i.e.
    # January -- summer months 6-10 sit mid-wave instead); just check the
    # recovered floor is close to the TRUE floor at those months' own HDD,
    # not exactly 0.4 (summer isn't the exact zero-HDD point in this fixture)
    assert 0.35 < daily_floor < 3.0, daily_floor
    return f"summer-baseline floor recovered as {daily_floor:.3f} therms/day"


@case
def case_hdd_regression_recovers_the_known_floor_and_slope():
    with tempfile.TemporaryDirectory() as td:
        tmp = pathlib.Path(td)
        _synthetic_gas_and_weather(tmp, floor=0.4, slope=0.15)
        real_gas_csv, real_weather = hpc.GAS_CSV, hpc.WEATHER_CSV
        hpc.GAS_CSV, hpc.WEATHER_CSV = str(tmp / "gas.csv"), str(tmp / "weather_daily_tmean.csv")
        try:
            gas_daily = hpc.load_gas_daily()
            weather_daily = hpc.load_weather_daily()
            floor, slope, hdd_by_day = hpc.hdd_regression(gas_daily, weather_daily)
        finally:
            hpc.GAS_CSV, hpc.WEATHER_CSV = real_gas_csv, real_weather
    assert abs(floor - 0.4) < 0.01, floor
    assert abs(slope - 0.15) < 0.001, slope
    assert len(hdd_by_day) == 365, len(hdd_by_day)
    return f"HDD regression recovered floor={floor:.3f} (true 0.4), slope={slope:.4f} (true 0.15)"


@case
def case_isolate_heating_therms_fails_closed_on_a_flat_no_heating_house():
    """A house with NO seasonal variation at all (floor only, slope=0) has no
    positive heating slope to find -- isolate_heating_therms must refuse
    rather than publish a zero or negative heating estimate as if it were a
    real finding."""
    with tempfile.TemporaryDirectory() as td:
        tmp = pathlib.Path(td)
        _synthetic_gas_and_weather(tmp, floor=0.4, slope=0.0)
        real_gas_csv, real_weather = hpc.GAS_CSV, hpc.WEATHER_CSV
        hpc.GAS_CSV, hpc.WEATHER_CSV = str(tmp / "gas.csv"), str(tmp / "weather_daily_tmean.csv")
        try:
            try:
                hpc.isolate_heating_therms()
                raise AssertionError("a flat, no-heating house was accepted as having heating")
            except SystemExit as e:
                assert "positive floor AND a positive heating slope" in str(e), e
        finally:
            hpc.GAS_CSV, hpc.WEATHER_CSV = real_gas_csv, real_weather
    return "a house with no heating slope fails closed instead of publishing a zero/negative estimate"


# ---------------------------------------------------------------------------
# Energy conservation across the three electric-distribution scenarios --
# needs a real Green Button frame shape (dt/p/hour columns) but not the real
# archive itself; a short synthetic frame is enough.
# ---------------------------------------------------------------------------
def _synthetic_frame(n_days=10):
    rows = []
    start = dt.datetime(2026, 1, 5)   # a Monday, so weekday TOU applies cleanly
    for day in range(n_days):
        for slot in range(96):
            ts = start + dt.timedelta(days=day, minutes=15 * slot)
            rows.append(ts)
    d = pd.DataFrame({"dt": rows})
    d["Consumption"] = 0.1
    d["Generation"] = 0.05
    d["hour"] = d["dt"].dt.hour + d["dt"].dt.minute / 60
    d["wkend"] = d["dt"].dt.date.map(R.off_peak_day)
    d["seas"] = np.where(d["dt"].dt.month.isin(sorted(R.SUMMER_MONTHS)), "S", "W")
    d["ym"] = d["dt"].dt.to_period("M")
    d["p"] = [R.period_at(t) for t in d["dt"]]
    return d


@case
def case_hp_load_series_conserve_energy_across_all_three_distributions():
    d = _synthetic_frame(n_days=10)
    hdd_by_day = pd.Series({(dt.date(2026, 1, 5) + dt.timedelta(days=i)): 10.0
                            for i in range(10)})
    iso = {"hdd_by_day": hdd_by_day, "total_hdd": float(hdd_by_day.sum()),
          "annual_heating_therms": 100.0}
    for cop in (2.8, 3.5, 4.2):
        added, ann_heat_kwh, fallback = hpc.build_hp_load_series(d, iso, cop)
        for dist_key, series in added.items():
            total = float(series.sum())
            assert abs(total - ann_heat_kwh) / ann_heat_kwh < 0.001, \
                (cop, dist_key, total, ann_heat_kwh)
    return "uniform/on_peak/off_peak distributions each conserve total heating kWh, at every COP"


@case
def case_afue_below_one_reduces_required_heat_pump_kwh():
    """Codex adversarial review, issue #1, pass 1: metered gas THERMS are
    furnace fuel INPUT, not delivered heat -- treating them as 100%
    delivered (AFUE=1.0) overstates the heat pump's required kWh by
    1/FURNACE_AFUE. This proves the module's real constant (0.78) actually
    reduces the computed load below what an (incorrect) AFUE=1.0 assumption
    would give, by exactly the expected ratio."""
    d = _synthetic_frame(n_days=10)
    hdd_by_day = pd.Series({(dt.date(2026, 1, 5) + dt.timedelta(days=i)): 10.0
                            for i in range(10)})
    iso = {"hdd_by_day": hdd_by_day, "total_hdd": float(hdd_by_day.sum()),
          "annual_heating_therms": 100.0}
    real_afue = hpc.FURNACE_AFUE
    try:
        hpc.FURNACE_AFUE = 1.0
        _, ann_heat_kwh_at_100pct, _ = hpc.build_hp_load_series(d, iso, 3.5)
        hpc.FURNACE_AFUE = real_afue
        _, ann_heat_kwh_at_real_afue, _ = hpc.build_hp_load_series(d, iso, 3.5)
    finally:
        hpc.FURNACE_AFUE = real_afue
    assert abs(ann_heat_kwh_at_real_afue / ann_heat_kwh_at_100pct - real_afue) < 1e-9, \
        (ann_heat_kwh_at_real_afue, ann_heat_kwh_at_100pct, real_afue)
    assert ann_heat_kwh_at_real_afue < ann_heat_kwh_at_100pct, \
        "a sub-1.0 AFUE must reduce the computed heat pump load, not leave it unchanged"
    return (f"AFUE={real_afue} reduces required heat-pump kWh to "
           f"{real_afue:.0%} of the (incorrect) 100%-delivered-heat assumption, exactly")


@case
def case_gas_savings_price_heating_slice_at_true_marginal_tier():
    """Issue #98: heating therms are now priced at the TRUE marginal tier(s)
    they actually occupy -- baseline_rate + gas_energy_charge_rate below the
    period's own baseline_allowance_therms, nonbaseline_rate +
    gas_energy_charge_rate above it -- not the period's blended average
    $/therm (total_gas_service / therms) the predecessor of this function
    used before parse_bills.py started extracting baseline_allowance_therms
    and gas_energy_charge_rate into data/bill_periods_gas.csv.

    A period bills 60 therms against a 40-therm baseline allowance; with a
    zero non-heating floor the HDD share attributes 50 heating therms (the
    MARGINAL, i.e. TOP, 50 of the 60 billed) -- so the 10 non-heating therms
    occupy the bottom of the baseline tier, leaving 30 baseline-tier therms
    and all 20 nonbaseline-tier therms in the heating slice:
        30 x (1.8 baseline + 0.5 energy) + 20 x (2.3 nonbaseline + 0.5 energy)
        = 30 x 2.3 + 20 x 2.8 = 69 + 56 = 125.00
    hand-computed and cross-checked against the function's own output. This
    period's own bill_gas_detail.csv fixture is the trivial never-split case
    (one segment per charge type, spanning the whole period) -- segment-level
    pricing (issue #109) is algebraically identical to the old period-level
    computation here, so the hand computation is unaffected."""
    periods = pd.DataFrame({
        "statement_date": ["2026-01-31"],
        "period": ["Jan 1, 2026 - Jan 31, 2026"],
        "therms": [60.0],
        "total_gas_service": [999.0],  # not read by the marginal-tier pricing path
        "baseline_rate": [1.8],
        "nonbaseline_rate": [2.3],
        "baseline_allowance_therms": [40.0],
        "gas_energy_charge_rate": [0.5],
        "other_fees_rate": [0.0],
    })
    detail = _single_segment_detail("2026-01-31", "Jan 1, 2026 - Jan 31, 2026", 31,
                                    60.0, 1.8, 2.3, 0.5, 0.0)
    with _GasFixture(periods, detail):
        hdd_by_day = pd.Series({dt.date(2026, 1, d): 10.0 for d in range(1, 32)})
        iso = {"hdd_by_day": hdd_by_day, "total_hdd": float(hdd_by_day.sum()),
              "annual_heating_therms": 50.0, "floor_therms_per_day": 0.0}
        rows, total_savings, _, _ = hpc.gas_savings_by_period(iso)
    row = rows[0]
    assert row["heating_therms_attributed"] == 50.0, row
    expect_savings = 30 * (1.8 + 0.5) + 20 * (2.3 + 0.5)
    assert abs(row["gas_savings_usd"] - expect_savings) < 1e-6, (row, expect_savings)
    assert abs(row["realized_rate_usd_per_therm"] - expect_savings / 50.0) < 1e-6, row
    # the whole point: the true marginal rate here (2.5/therm) sits ABOVE the
    # period's blended total_gas_service/therms would have been on the old
    # (predecessor) basis for this same fixture (172.8/60 = 2.88 was the old
    # fixture's own illustrative blended figure) -- tiered pricing and blended
    # averaging are genuinely different numbers, not the same value relabeled
    assert abs(total_savings - expect_savings) < 1e-6, total_savings
    return ("heating slice priced at its true marginal tier(s) plus the flat "
            "Gas Energy Charge, matching a hand computation exactly")


@case
def case_gas_savings_heating_slice_entirely_within_baseline_tier():
    """A period whose Gas Service never crossed its baseline allowance
    prints no nonbaseline rate at all (bill_periods_gas.csv leaves
    nonbaseline_rate blank/NaN for that period -- issue #98's parse_bills.py
    fix leaves it genuinely blank rather than inventing a value). The
    heating slice here must price entirely at baseline_rate + energy_rate
    without ever touching the missing nonbaseline_rate."""
    periods = pd.DataFrame({
        "statement_date": ["2026-07-31"],
        "period": ["Jul 1, 2026 - Jul 31, 2026"],
        "therms": [9.0],
        "total_gas_service": [22.94],
        "baseline_rate": [2.03477],
        "nonbaseline_rate": [np.nan],
        "baseline_allowance_therms": [11.0],
        "gas_energy_charge_rate": [0.39416],
        "other_fees_rate": [0.0],
    })
    detail = _single_segment_detail("2026-07-31", "Jul 1, 2026 - Jul 31, 2026", 31,
                                    9.0, 2.03477, np.nan, 0.39416, 0.0)
    with _GasFixture(periods, detail):
        hdd_by_day = pd.Series({dt.date(2026, 7, d): 10.0 for d in range(1, 32)})
        iso = {"hdd_by_day": hdd_by_day, "total_hdd": float(hdd_by_day.sum()),
              "annual_heating_therms": 4.0, "floor_therms_per_day": 0.0}
        rows, _, _, _ = hpc.gas_savings_by_period(iso)
    row = rows[0]
    assert row["heating_therms_attributed"] == 4.0, row
    expect = 4.0 * (2.03477 + 0.39416)
    # gas_savings_usd is rounded to the cent by gas_savings_by_period() itself
    assert abs(row["gas_savings_usd"] - expect) < 0.005, (row, expect)
    return ("a period that never crossed its baseline allowance prices its "
            "whole heating slice at baseline_rate + energy_rate, never "
            "touching a missing nonbaseline_rate")


@case
def case_gas_savings_fails_closed_when_nonbaseline_rate_missing_but_needed():
    """Issue #98's marginal-tier pricing must fail closed, not silently treat
    a missing nonbaseline_rate as zero, when the heating slice actually needs
    it: a period billing more therms than its own baseline_allowance_therms,
    with an inconsistent (blank) nonbaseline_rate -- upstream data that
    disagrees with itself rather than a real single-tier bill."""
    periods = pd.DataFrame({
        "statement_date": ["2026-01-31"],
        "period": ["Jan 1, 2026 - Jan 31, 2026"],
        "therms": [60.0],
        "total_gas_service": [999.0],
        "baseline_rate": [1.8],
        "nonbaseline_rate": [np.nan],   # inconsistent: usage crosses the allowance below
        "baseline_allowance_therms": [40.0],
        "gas_energy_charge_rate": [0.5],
        "other_fees_rate": [0.0],
    })
    detail = _single_segment_detail("2026-01-31", "Jan 1, 2026 - Jan 31, 2026", 31,
                                    60.0, 1.8, np.nan, 0.5, 0.0)
    with _GasFixture(periods, detail):
        hdd_by_day = pd.Series({dt.date(2026, 1, d): 10.0 for d in range(1, 32)})
        iso = {"hdd_by_day": hdd_by_day, "total_hdd": float(hdd_by_day.sum()),
              "annual_heating_therms": 50.0, "floor_therms_per_day": 0.0}
        try:
            hpc.gas_savings_by_period(iso)
        except SystemExit as e:
            msg = str(e)
        else:
            raise AssertionError(
                "a period needing a nonbaseline rate it does not have was "
                "silently priced instead of failing closed")
    assert "nonbaseline_rate" in msg, msg
    return "missing nonbaseline_rate needed by the heating slice -> fails closed, not silently zero"


@case
def case_sensitivity_table_gas_prices_are_monotonically_ordered_and_vary_payback():
    """Codex adversarial review, issue #1, pass 1: low/central/high gas
    prices must share the same rate basis (all marginal/nonbaseline), so
    low <= central <= high always holds -- and changing install cost must
    actually change the reported payback, not just be echoed unused."""
    _require_archive()
    out = hpc.build()
    assert out["applicable"], out
    rows = out["sensitivity_table"]
    by_cop = {}
    for r in rows:
        by_cop.setdefault(r["cop"], {})[(r["install_cost"], r["gas_price"])] = r
    for cop_key, table in by_cop.items():
        lo = table[("central", "low")]["gas_price_usd_per_therm"]
        ce = table[("central", "central")]["gas_price_usd_per_therm"]
        hi = table[("central", "high")]["gas_price_usd_per_therm"]
        assert lo <= ce <= hi, (cop_key, lo, ce, hi)
        # the same COP/gas-price cell at low vs high install cost must give a
        # DIFFERENT payback (or one/both None) -- proves the sensitivity table
        # actually recomputes payback per install-cost scenario, not just
        # echoing the cost value back unused
        low_cost_pb = table[("low", "central")]["payback_years"]
        high_cost_pb = table[("high", "central")]["payback_years"]
        if low_cost_pb is not None and high_cost_pb is not None:
            assert low_cost_pb != high_cost_pb, (cop_key, low_cost_pb, high_cost_pb)
    return "sensitivity table gas prices are monotonically ordered and payback varies with install cost"


@case
def case_on_peak_distribution_costs_at_least_as_much_as_off_peak():
    """A structural property that must hold regardless of the specific
    numbers on any given year: concentrating the SAME kWh into the priciest
    TOU period can never cost less than concentrating it into the cheapest
    one, for a rate schedule where on-peak >= off-peak/super-off-peak $/kWh
    (true of every SDG&E TOU plan this repo models)."""
    d = _synthetic_frame(n_days=30)
    hdd_by_day = pd.Series({(dt.date(2026, 1, 5) + dt.timedelta(days=i)): 10.0
                            for i in range(30)})
    iso = {"hdd_by_day": hdd_by_day, "total_hdd": float(hdd_by_day.sum()),
          "annual_heating_therms": 50.0}
    electric, base_bill = hpc.electric_cost_scenarios(d, iso)
    for cop_key, scen in electric.items():
        on = scen["on_peak"]["electric_cost_increase_usd"]
        off = scen["off_peak"]["electric_cost_increase_usd"]
        uni = scen["uniform"]["electric_cost_increase_usd"]
        assert on >= off, (cop_key, on, off)
        assert off <= uni <= on, (cop_key, off, uni, on)
    return "on-peak-concentrated heating load costs at least as much as off-peak-concentrated, uniform sits between"


@case
def case_added_load_absorbs_contemporaneous_solar_before_creating_new_import():
    """Physical solar-first allocation preserves the same interval net as
    an added-import allocation; corrected NBC bills both representations alike.
    """
    d = _synthetic_frame(n_days=30)
    hdd_by_day = pd.Series({(dt.date(2026, 1, 5) + dt.timedelta(days=i)): 10.0
                            for i in range(30)})
    iso = {"hdd_by_day": hdd_by_day, "total_hdd": float(hdd_by_day.sum()),
          "annual_heating_therms": 50.0}
    electric, base_bill = hpc.electric_cost_scenarios(d, iso)
    for cop_key, scen in electric.items():
        for dist_key in ("uniform", "on_peak", "off_peak"):
            assert scen[dist_key]["solar_absorbed_kwh"] > 0, (
                cop_key, dist_key, "every interval in this fixture has real "
                "Generation (0.05 kWh/interval) to absorb into")

    # naive (wrong) comparison: add the SAME series straight into Consumption
    # with Generation left untouched, and confirm it never bills CHEAPER than
    # the netted version -- if netting were a no-op or backwards, this would fail
    cop = hpc.COP_SCENARIOS["central_3.5"]
    added, _, _ = hpc.build_hp_load_series(d, iso, cop)
    series = added["uniform"]
    naive = d.copy()
    naive["Consumption"] = d["Consumption"] + series
    naive_bill = R.bill_nem(naive, imp="Consumption", exp="Generation")
    netted_increase = electric["central_3.5"]["uniform"]["electric_cost_increase_usd"]
    naive_increase = round(naive_bill - R.bill_nem(d), 2)
    assert netted_increase == naive_increase, (
        "identical signed interval net must produce identical NBC and energy "
        f"approach: netted={netted_increase}, naive={naive_increase}")
    return (f"solar-first and added-import representations have the same "
            f"modeled cost increase ({netted_increase} = {naive_increase})")


@case
def case_gas_savings_period_allocation_sums_to_the_annual_estimate():
    """A synthetic bill_periods_gas.csv covering the same window as a
    synthetic hdd_by_day: the sum of each period's own allocated heating
    therms must reproduce the annual heating estimate (the same
    reconciliation check build() itself runs), not merely look plausible."""
    periods = pd.DataFrame({
        # billed therms comfortably exceed each period's own attributed
        # heating share (computed below) so the "never credit more than
        # was billed" cap never binds -- this fixture checks the
        # allocation arithmetic itself, not the separate capping rule
        "statement_date": ["2026-01-31", "2026-02-28", "2026-03-31"],
        "period": ["Jan 1, 2026 - Jan 31, 2026", "Feb 1, 2026 - Feb 28, 2026",
                  "Mar 1, 2026 - Mar 31, 2026"],
        "therms": [50.0, 50.0, 50.0],
        "total_gas_service": [135.0, 135.0, 135.0],   # not read by the marginal-tier path
        # baseline_allowance_therms set well above any period's own therms so
        # the heating slice never crosses into the nonbaseline tier -- this
        # fixture is about the ALLOCATION arithmetic (does the sum of period
        # shares reproduce the annual estimate), not the tier-pricing logic,
        # which has its own dedicated tests above.
        "baseline_rate": [2.70, 2.70, 2.70],
        "nonbaseline_rate": [np.nan, np.nan, np.nan],
        "baseline_allowance_therms": [999.0, 999.0, 999.0],
        "gas_energy_charge_rate": [0.0, 0.0, 0.0],
        "other_fees_rate": [0.0, 0.0, 0.0],
    })
    detail = (
        _single_segment_detail("2026-01-31", "Jan 1, 2026 - Jan 31, 2026", 31, 50.0,
                               2.70, np.nan, 0.0, 0.0)
        + _single_segment_detail("2026-02-28", "Feb 1, 2026 - Feb 28, 2026", 28, 50.0,
                                 2.70, np.nan, 0.0, 0.0)
        + _single_segment_detail("2026-03-31", "Mar 1, 2026 - Mar 31, 2026", 31, 50.0,
                                 2.70, np.nan, 0.0, 0.0))
    with _GasFixture(periods, detail):
        hdd_by_day = pd.Series({
            dt.date(2026, 1, d): 10.0 for d in range(1, 32)})
        hdd_by_day = pd.concat([hdd_by_day, pd.Series({
            dt.date(2026, 2, d): 10.0 for d in range(1, 29)})])
        hdd_by_day = pd.concat([hdd_by_day, pd.Series({
            dt.date(2026, 3, d): 10.0 for d in range(1, 32)})])
        iso = {"hdd_by_day": hdd_by_day, "total_hdd": float(hdd_by_day.sum()),
              "annual_heating_therms": 95.0, "floor_therms_per_day": 0.0}
        rows, total_savings, total_allocated, _ = hpc.gas_savings_by_period(iso)
    assert abs(total_allocated - 95) <= 1, total_allocated
    assert abs(total_savings - 95 * 2.70) < 5, total_savings
    for r in rows:
        assert abs(r["realized_rate_usd_per_therm"] - 2.70) < 0.01, r
    return f"gas savings allocated across 3 synthetic periods sum to {total_allocated} therms (target 95)"


@case
def case_gas_savings_never_credits_more_than_a_period_actually_billed():
    """A period whose HDD-proportional heat share would EXCEED its own real
    billed therms (a short, low-usage statement during an otherwise heavy
    heating stretch) must be capped at that period's own therms, not
    publish a heating share the household never actually paid for."""
    periods = pd.DataFrame({
        "statement_date": ["2026-01-31", "2026-02-28", "2026-03-31"],
        "period": ["Jan 1, 2026 - Jan 31, 2026", "Feb 1, 2026 - Feb 28, 2026",
                  "Mar 1, 2026 - Mar 31, 2026"],
        "therms": [40.0, 35.0, 20.0],   # March's 20 is less than its own HDD share would imply
        "total_gas_service": [108.0, 94.5, 54.0],   # not read by the marginal-tier path
        "baseline_rate": [2.70, 2.70, 2.70],
        "nonbaseline_rate": [np.nan, np.nan, np.nan],
        "baseline_allowance_therms": [999.0, 999.0, 999.0],
        "gas_energy_charge_rate": [0.0, 0.0, 0.0],
        "other_fees_rate": [0.0, 0.0, 0.0],
    })
    detail = (
        _single_segment_detail("2026-01-31", "Jan 1, 2026 - Jan 31, 2026", 31, 40.0,
                               2.70, np.nan, 0.0, 0.0)
        + _single_segment_detail("2026-02-28", "Feb 1, 2026 - Feb 28, 2026", 28, 35.0,
                                 2.70, np.nan, 0.0, 0.0)
        + _single_segment_detail("2026-03-31", "Mar 1, 2026 - Mar 31, 2026", 31, 20.0,
                                 2.70, np.nan, 0.0, 0.0))
    with _GasFixture(periods, detail):
        hdd_by_day = pd.Series({dt.date(2026, 1, d): 10.0 for d in range(1, 32)})
        hdd_by_day = pd.concat([hdd_by_day, pd.Series({
            dt.date(2026, 2, d): 10.0 for d in range(1, 29)})])
        hdd_by_day = pd.concat([hdd_by_day, pd.Series({
            dt.date(2026, 3, d): 10.0 for d in range(1, 32)})])
        iso = {"hdd_by_day": hdd_by_day, "total_hdd": float(hdd_by_day.sum()),
              "annual_heating_therms": 95.0, "floor_therms_per_day": 0.0}
        rows, total_savings, total_allocated, _ = hpc.gas_savings_by_period(iso)
    march = next(r for r in rows if r["statement_date"] == "2026-03-31")
    assert march["heating_therms_attributed"] == 20.0, march   # capped at its own billed therms
    # total_allocated is the RAW (uncapped) share, still ~95 -- the cap only
    # affects what's CREDITED as savings, not the reported allocation total
    assert abs(total_allocated - 95) <= 1, total_allocated
    assert total_savings < 95 * 2.70, (total_savings, "capping must reduce total savings below the uncapped figure")
    return "a period's attributed heating is capped at its own billed therms, never exceeding what was paid"


@case
def case_gas_savings_reserves_the_non_heating_floor_before_capping():
    """Codex review, issue #1, pass 2: capping heating attribution at a
    period's own billed therms alone still lets a shoulder-season statement
    have nearly ALL of its usage counted as furnace load, when this same
    model's own non-heating floor (water heating/cooking) had to run every
    one of those days too. A 28-day period billing 15 therms with a
    0.3 therm/day floor can credit at most 15 - (0.3*28) = 6.6 therms to
    heating, never the full 15 even if the HDD-weighted share implies more."""
    periods = pd.DataFrame({
        "statement_date": ["2026-04-28"],
        "period": ["Apr 1, 2026 - Apr 28, 2026"],
        "therms": [15.0],
        "total_gas_service": [40.5],   # not read by the marginal-tier path
        "baseline_rate": [2.70],
        "nonbaseline_rate": [np.nan],
        "baseline_allowance_therms": [999.0],
        "gas_energy_charge_rate": [0.0],
        "other_fees_rate": [0.0],
    })
    detail = _single_segment_detail("2026-04-28", "Apr 1, 2026 - Apr 28, 2026", 28, 15.0,
                                    2.70, np.nan, 0.0, 0.0)
    with _GasFixture(periods, detail):
        hdd_by_day = pd.Series({dt.date(2026, 4, d): 10.0 for d in range(1, 29)})
        # HDD share alone would credit the full 15 therms to heating
        # (annual_heating_therms == total_hdd's sum means 100% share)
        iso = {"hdd_by_day": hdd_by_day, "total_hdd": float(hdd_by_day.sum()),
              "annual_heating_therms": float(hdd_by_day.sum()),
              "floor_therms_per_day": 0.3}
        rows, total_savings, _, _ = hpc.gas_savings_by_period(iso)
    row = rows[0]
    expected_cap = 15.0 - 0.3 * 28
    assert abs(row["heating_therms_attributed"] - expected_cap) < 1e-9, (row, expected_cap)
    return (f"a 28-day, 15-therm period with a 0.3 therm/day floor caps "
           f"heating attribution at {expected_cap} therms, not the full 15")


@case
def case_gas_savings_use_the_real_printed_period_dates_not_a_reconstruction():
    """Codex adversarial review, issue #1, pass 3, using the exact real
    example it named: the 2025-11-28 statement's own printed period is
    "Oct 28, 2025 - Nov 25, 2025". Reconstructing periods from adjacent
    statement_dates instead (an earlier version of this function did this)
    would have bounded that period as roughly Oct 30-Nov 28 -- several real
    days off, pulling in some of December's colder HDD and excluding some
    of late October's. This proves the real printed dates are what the
    period_hdd sum is actually computed from."""
    periods = pd.DataFrame({
        "statement_date": ["2025-10-29", "2025-11-28"],
        "period": ["Sep 26, 2025 - Oct 27, 2025", "Oct 28, 2025 - Nov 25, 2025"],
        "therms": [14.0, 34.0],
        "total_gas_service": [35.61, 93.57],   # not read; this test only checks period_hdd
        "baseline_rate": [2.02361, 2.02136],
        "nonbaseline_rate": [2.37552, 2.37552],
        "baseline_allowance_therms": [11.0, 19.0],
        "gas_energy_charge_rate": [0.32597, 0.45779],
        "other_fees_rate": [0.0, 0.0],
    })
    detail = (
        _single_segment_detail("2025-10-29", "Sep 26, 2025 - Oct 27, 2025", 32, 14.0,
                               2.02361, 2.37552, 0.32597, 0.0)
        + _single_segment_detail("2025-11-28", "Oct 28, 2025 - Nov 25, 2025", 29, 34.0,
                                 2.02136, 2.37552, 0.45779, 0.0))
    with _GasFixture(periods, detail):
        # 1 HDD/day everywhere EXCEPT a spike (100) on Oct 26-28 and Nov
        # 26-30 -- days that straddle the REAL Nov period's boundary
        # (Oct 28 - Nov 25) closely enough that a same-statement-date
        # reconstruction (which would have bounded it roughly Oct 30 -
        # Nov 28 instead, per Codex's own named example) misattributes
        # some of them. Built as one dict (last write wins per date),
        # never pd.concat of overlapping Series, which would duplicate
        # rather than overwrite an index label.
        values = {dt.date(2025, 9, d): 1.0 for d in range(26, 31)}
        values.update({dt.date(2025, 10, d): 1.0 for d in range(1, 32)})
        values.update({dt.date(2025, 11, d): 1.0 for d in range(1, 26)})
        values.update({dt.date(2025, 10, d): 100.0 for d in (26, 27, 28)})
        values.update({dt.date(2025, 11, d): 100.0 for d in (26, 27, 28, 29, 30)})
        hdd_by_day = pd.Series(values)
        iso = {"hdd_by_day": hdd_by_day, "total_hdd": float(hdd_by_day.sum()),
              "annual_heating_therms": 30.0, "floor_therms_per_day": 0.0}
        rows, _, _, _ = hpc.gas_savings_by_period(iso)
    nov = next(r for r in rows if r["statement_date"] == "2025-11-28")
    oct_ = next(r for r in rows if r["statement_date"] == "2025-10-29")
    # the real Nov period (Oct 28 - Nov 25, inclusive) contains one spike day
    # (Oct 28, value 100), three ordinary Oct days (29-31, value 1 each),
    # and 25 ordinary Nov days (1-25, value 1 each) = 100+3+25 = 128; it
    # must NOT include the Oct 26-27 spike (belongs to the real Oct period)
    # or the Nov 26-30 spike (belongs to the NEXT period, not in this
    # fixture at all) -- either leaking in would move this off 128
    assert nov["period_hdd"] == 128.0, nov
    # the real Oct period (Sep 26 - Oct 27, inclusive): 5 Sep days + 25
    # ordinary Oct days (1-25) at value 1, plus the Oct 26-27 spike (2 days
    # x100) -- must NOT include Oct 28 (belongs to the Nov period, not this one)
    assert oct_["period_hdd"] == 230.0, oct_
    return "gas savings correctly use the real printed period dates, not a statement-date reconstruction"


@case
def case_gas_service_segment_tiering_differs_from_period_level_blend():
    """Issue #109: when Gas Service splits mid-cycle into two day-segments
    with different rates, and ALL of a period's heating HDD falls in one
    segment, a segment-respecting allocation prices the heating slice
    differently from the retired period-level blend -- hand-computed here
    so the direction and magnitude of the shift is independently
    verifiable, not just internally self-consistent.

    Period: 30 days, 39 total therms, baseline_allowance_therms=18 (period-
    level, unsegmented -- parse_bills.py doesn't segment this figure).
    Gas Service splits 10/20 days: segment 0 (10 days) never crosses its
    own share of the allowance (single-column, no nonbaseline_rate
    printed); segment 1 (20 days) does (baseline_rate=1.60,
    nonbaseline_rate=2.00). ALL 24 heating-attributed therms fall in
    segment 1 (its HDD share is 100% of the period's, by construction).
    Gas Energy Charge splits on the identical 10/20 days (0.30, 0.45);
    other_fees never splits (flat 0.20/therm).

    Segment-level (this function): segment 1's own day-proportional totals
    are T_s=39x20/30=26, A_s=18x20/30=12; its 24 heating therms leave 2
    non-heating, so baseline_ceiling=min(12,26)=12, overlap_baseline=
    12-2=10, overlap_nonbaseline=24-10=14:
        Gas Service: 10 x 1.60 + 14 x 2.00 = 16.00 + 28.00 = 44.00
        Gas Energy:  0 x 0.30 + 24 x 0.45 =            10.80
        other_fees:  24 x 0.20 =                        4.80
        total = 59.60
    Period-level (the retired computation, shown for contrast only -- NOT
    asserted, since that code path no longer exists): day-weighted
    baseline_rate=(10x1.50+20x1.60)/30=1.56667, nonbaseline_rate=2.00 (only
    segment 1 ever prints one), energy_rate=(10x0.30+20x0.45)/30=0.40:
    non_heat=39-24=15; baseline_ceiling=min(18,39)=18; overlap_baseline=
    18-15=3; overlap_nonbaseline=24-3=21:
        3 x 1.56667 + 21 x 2.00 = 4.70 + 42.00 = 46.70, plus
        24 x (0.40 + 0.20) = 14.40 -> 61.10 total -- $1.50 MORE than the
        segment-level result, because the period blend spreads segment 0's
        unused (by heating) baseline headroom thin across the whole period
        instead of crediting it, correctly, to the segment that actually
        used it."""
    period = "Jan 1, 2026 - Jan 30, 2026"
    periods = pd.DataFrame({
        "statement_date": ["2026-01-30"], "period": [period], "therms": [39.0],
        "total_gas_service": [999.0],
        # period-level blend columns are no longer read by this function's
        # own pricing path (issue #109) -- present only for schema shape
        "baseline_rate": [(10 * 1.50 + 20 * 1.60) / 30],
        "nonbaseline_rate": [2.00],
        "baseline_allowance_therms": [18.0],
        "gas_energy_charge_rate": [(10 * 0.30 + 20 * 0.45) / 30],
        "other_fees_rate": [0.20],
    })
    detail = _gas_detail_rows(
        "2026-01-30", period,
        gas_service=[(10, 1.50, np.nan), (20, 1.60, 2.00)],
        gas_energy=[(10, 0.30), (20, 0.45)],
        other_fees=[(39.0, 0.20)])
    with _GasFixture(periods, detail):
        hdd = {dt.date(2026, 1, d): 0.0 for d in range(1, 11)}
        hdd.update({dt.date(2026, 1, d): 10.0 for d in range(11, 31)})
        hdd_by_day = pd.Series(hdd)
        iso = {"hdd_by_day": hdd_by_day, "total_hdd": float(hdd_by_day.sum()),
              "annual_heating_therms": 24.0, "floor_therms_per_day": 0.0}
        rows, total_savings, _, _ = hpc.gas_savings_by_period(iso)
    row = rows[0]
    assert row["heating_therms_attributed"] == 24.0, row
    assert abs(row["gas_savings_usd"] - 59.60) < 0.01, row
    assert abs(total_savings - 59.60) < 0.01, total_savings
    return (f"segment-level Gas Service tiering prices this period's heating "
           f"slice at ${row['gas_savings_usd']}, $1.50 below the $61.10 a "
           f"period-blended computation would give on the same fixture -- "
           f"hand-verified direction and size")


@case
def case_non_heating_floor_is_reserved_per_segment_not_once_per_period():
    """Issue #109, round 2 (adversarial re-review). The first version of
    this fix allocated an already period-level-capped heating total across
    segments by HDD share, but the non-heating-floor reservation that
    produces that cap was still computed ONCE for the whole period -- so a
    period whose heating HDD concentrates almost entirely in one segment
    could still borrow spare capacity from a DIFFERENT segment with no
    heating demand to justify it. This household's real 2026-03-31 period
    does exactly this: a 2-day Gas Service segment with zero HDD, a 27-day
    segment with all of it -- the period-level-only cap credited 11.10
    heating therms; a segment-respecting floor reservation caps the real
    27-day segment's own capacity at 10.33 (hand-verified independently
    against the committed real-archive artifact).

    This fixture reproduces the same SHAPE with clean numbers so the cap is
    hand-computable: a 30-day period, 30 total therms, split 3/27 days (the
    first 3 days carry zero HDD, the last 27 carry all of it), floor
    0.6 therms/day.
        heating_capable_per_day = 30/30 - 0.6 = 0.4
        segment 1's own capacity = 0.4 x 27 = 10.8
        raw HDD-proportional demand (all in segment 1) = 20 (> capacity)
        -> heating_therms_attributed = min(20, 10.8) = 10.8
    The OLD period-level-only cap would have allowed
    max(0, 30 - 0.6x30) = 12.0 -- 1.2 therms MORE than the segment-
    respecting figure, because it let segment 0's unused (zero-HDD)
    capacity paper over segment 1's own shortfall. 10.8 < 12.0 is the
    regression this case guards: reverting to a period-level-only floor
    reservation would silently pass 12.0 again.

    Deliberately supplies no `gas_daily` (issue #109 round 4): this fixture
    has no real daily meter data to give, so it exercises the day-
    proportional PROXY capacity path on purpose (`iso.get("gas_daily")`
    is None), not the real-metered-day path -- see
    case_real_daily_data_overrides_the_uniform_proxy_when_available for a
    fixture that supplies synthetic daily data and proves the real path is
    actually used when it's available."""
    period = "Jan 1, 2026 - Jan 30, 2026"
    periods = pd.DataFrame({
        "statement_date": ["2026-01-30"], "period": [period], "therms": [30.0],
        "total_gas_service": [999.0], "baseline_rate": [1.0], "nonbaseline_rate": [np.nan],
        "baseline_allowance_therms": [999.0], "gas_energy_charge_rate": [0.0],
        "other_fees_rate": [0.0],
    })
    detail = _gas_detail_rows(
        "2026-01-30", period,
        gas_service=[(3, 1.0, np.nan), (27, 1.0, np.nan)],
        gas_energy=[(3, 0.0), (27, 0.0)],
        other_fees=[(30.0, 0.0)])
    with _GasFixture(periods, detail):
        hdd = {dt.date(2026, 1, d): 0.0 for d in range(1, 4)}
        hdd.update({dt.date(2026, 1, d): 10.0 for d in range(4, 31)})
        hdd_by_day = pd.Series(hdd)
        iso = {"hdd_by_day": hdd_by_day, "total_hdd": float(hdd_by_day.sum()),
              "annual_heating_therms": 20.0, "floor_therms_per_day": 0.6}
        rows, _, _, _ = hpc.gas_savings_by_period(iso)
    row = rows[0]
    old_period_level_cap = max(0.0, 30.0 - 0.6 * 30)
    assert abs(old_period_level_cap - 12.0) < 1e-9, old_period_level_cap   # sanity on the fixture itself
    assert abs(row["heating_therms_attributed"] - 10.8) < 0.01, row
    assert row["heating_therms_attributed"] < old_period_level_cap, (
        row, old_period_level_cap, "segment-level floor reservation must cap below "
        "the old period-level-only figure on a fixture built to make it bind")
    return (f"non-heating floor reserved per segment caps this period's heating "
           f"attribution at {row['heating_therms_attributed']} therms, not the "
           f"{old_period_level_cap} a period-level-only reservation would allow")


@case
def case_cold_day_cannot_borrow_a_hot_days_unused_capacity_within_one_segment():
    """Issue #109, round 3 (two independent Codex adversarial-review passes
    on round 2; closes issue #118). Round 2 reserved the non-heating floor
    once per charge-type SEGMENT, which can still be several real days
    wide -- so a cold day inside an otherwise-unsplit (single-segment)
    period could still silently borrow a hot day's unused capacity, the
    identical bug round 2 fixed ACROSS segments, one granularity down
    WITHIN a segment. This fixture is built so NO charge type splits at
    all (a single 2-day segment for every charge type), isolating the
    within-segment gap specifically -- the round-2 fixture above
    (case_non_heating_floor_is_reserved_per_segment_not_once_per_period)
    cannot catch this, since its own cold segment spreads HDD uniformly
    across its days and so cannot distinguish day-level from segment-level
    capping.

    A 2-day period, 10 total therms, floor 3 therms/day:
        heating_capable_per_day = 10/2 - 3 = 2.0 therms
    Day 1 is HOT (zero HDD, zero heating demand). Day 2 is COLD, with a
    raw HDD-proportional demand of 8 therms (deliberately far above its
    own 2.0-therm capacity, so the cap binds hard).
        day-level (correct): day 1 contributes 0 (no demand to cap, and
            its own unused 2.0-therm capacity heads nowhere); day 2 caps at
            min(8, 2.0) = 2.0 -> period total = 2.0
        segment-level (round 2, the bug this case guards against
            reverting to): the WHOLE segment's own capacity is
            max(0, 10 - 3x2) = 4.0, letting day 2 draw on day 1's own
            2.0 therms of never-needed capacity -> min(8, 4.0) = 4.0,
            DOUBLE the correct figure.

    Deliberately supplies no `gas_daily` (issue #109 round 4): this fixture
    tests the day-proportional PROXY ceiling's own within-segment
    granularity specifically (`heating_capable_per_day` computed from
    `therms / period_days`), not real metered data -- see
    case_real_daily_data_overrides_the_uniform_proxy_when_available for the
    real-data path's own equivalent test."""
    period = "Jan 1, 2026 - Jan 2, 2026"
    periods = pd.DataFrame({
        "statement_date": ["2026-01-02"], "period": [period], "therms": [10.0],
        "total_gas_service": [999.0], "baseline_rate": [1.0], "nonbaseline_rate": [np.nan],
        "baseline_allowance_therms": [999.0], "gas_energy_charge_rate": [0.0],
        "other_fees_rate": [0.0],
    })
    detail = _single_segment_detail("2026-01-02", period, 2, 10.0, 1.0, np.nan, 0.0, 0.0)
    with _GasFixture(periods, detail):
        hdd_by_day = pd.Series({dt.date(2026, 1, 1): 0.0, dt.date(2026, 1, 2): 50.0})
        iso = {"hdd_by_day": hdd_by_day, "total_hdd": float(hdd_by_day.sum()),
              "annual_heating_therms": 8.0, "floor_therms_per_day": 3.0}
        rows, _, _, _ = hpc.gas_savings_by_period(iso)
    row = rows[0]
    segment_level_cap = max(0.0, 10.0 - 3.0 * 2)
    assert abs(segment_level_cap - 4.0) < 1e-9, segment_level_cap   # sanity on the fixture itself
    assert abs(row["heating_therms_attributed"] - 2.0) < 0.01, row
    assert row["heating_therms_attributed"] < segment_level_cap, (
        row, segment_level_cap, "day-level floor reservation must cap below what a "
        "segment-level-only reservation would allow when one day in the segment is "
        "hot and unused capacity could otherwise be silently loaned to a cold day")
    return (f"a cold day's heating attribution ({row['heating_therms_attributed']} "
           f"therms) cannot borrow a hot day's unused capacity within the same "
           f"unsplit segment -- {segment_level_cap} is what a segment-level-only "
           f"reservation would have wrongly allowed")


@case
def case_real_daily_data_overrides_the_uniform_proxy_when_available():
    """Issue #109, round 4 (plain Codex `review` pass, not adversarial-
    review). Round 3's per-day capacity ceiling was itself a fabricated
    uniform proxy -- the period's printed total therms divided evenly
    across its own real days -- even though this module already has real
    per-day meter readings (load_gas_daily()) available elsewhere. This
    fixture supplies a synthetic `gas_daily` (via `iso["gas_daily"]`,
    exactly what isolate_heating_therms() populates in a real run) whose
    real per-day therms are FAR from uniform, and proves the day-level cap
    is built from that real data, not the period average, by running the
    SAME period fixture with and without it and checking the results
    genuinely differ in the expected direction.

    A 3-day period, real daily therms 5 / 1 / 5 (11 total, average
    3.667/day), floor 0.5 therms/day. All the HDD (hence all the raw
    heating demand) falls on day 2 -- the LOW-usage real day:
        proxy ceiling (no gas_daily): 11/3 - 0.5 = 3.1667/day, uniform ->
            day 2 caps at min(50, 3.1667) = 3.1667
        real ceiling (gas_daily supplied): day 2's own real 1.0 therms -
            0.5 = 0.5 -> day 2 caps at min(50, 0.5) = 0.5
    0.5 << 3.1667: the real day's own actual low usage caps it far below
    what the period-wide average would have allowed, because day 2's real
    metered therms are well below the period's own mean."""
    period = "Jan 1, 2026 - Jan 3, 2026"
    periods = pd.DataFrame({
        "statement_date": ["2026-01-03"], "period": [period], "therms": [11.0],
        "total_gas_service": [999.0], "baseline_rate": [1.0], "nonbaseline_rate": [np.nan],
        "baseline_allowance_therms": [999.0], "gas_energy_charge_rate": [0.0],
        "other_fees_rate": [0.0],
    })
    detail = _single_segment_detail("2026-01-03", period, 3, 11.0, 1.0, np.nan, 0.0, 0.0)
    hdd_by_day = pd.Series({dt.date(2026, 1, 1): 0.0, dt.date(2026, 1, 2): 100.0,
                            dt.date(2026, 1, 3): 0.0})
    gas_daily = pd.Series({dt.date(2026, 1, 1): 5.0, dt.date(2026, 1, 2): 1.0,
                           dt.date(2026, 1, 3): 5.0})
    with _GasFixture(periods, detail):
        iso_proxy = {"hdd_by_day": hdd_by_day, "total_hdd": float(hdd_by_day.sum()),
                    "annual_heating_therms": 50.0, "floor_therms_per_day": 0.5}
        rows_proxy, _, _, _ = hpc.gas_savings_by_period(iso_proxy)
        iso_real = {**iso_proxy, "gas_daily": gas_daily}
        rows_real, _, _, _ = hpc.gas_savings_by_period(iso_real)
    proxy_therms = rows_proxy[0]["heating_therms_attributed"]
    real_therms = rows_real[0]["heating_therms_attributed"]
    assert abs(proxy_therms - 3.17) < 0.01, proxy_therms
    assert abs(real_therms - 0.5) < 0.01, real_therms
    assert real_therms < proxy_therms, (
        real_therms, proxy_therms, "the real day's own low metered usage must cap "
        "heating attribution below what the period-wide proxy average would allow")
    return (f"supplying real daily gas data caps this period's heating attribution "
           f"at {real_therms} therms (that cold day's own real usage), not the "
           f"{proxy_therms} therms the period-average proxy would have allowed")


@case
def case_hp_load_series_places_kwh_using_the_capped_shape_not_raw_hdd_proportion():
    """Issue #119: build_hp_load_series() must place each day's heating kWh
    using the SAME capacity-capped per-day shape gas_savings_by_period()
    already priced (returned as its 4th value, `day_heat_therms`, threaded
    through `iso["capped_heat_by_day"]`) -- not an independently-derived
    raw hdd_by_day/total_hdd proportion of the (already-shrunk) reconciled
    annual total, which has no way to know that a specific day's own real
    usage left it little room for heating regardless of its HDD share.

    A 2-day period with EQUAL HDD (10 each, so the raw proportion would
    split any total 50/50) but very unequal real gas_daily usage -- day 1
    real 2.0 therms (its own capacity, floor=0), day 2 real 20.0 (never
    binds). Demand of 5.0 therms/day (10 total heating x 10/20 HDD share)
    caps to (2.0, 5.0), not (5.0, 5.0) -- the capped shape genuinely
    disagrees with the raw proportion on day 1, unlike a fixture where
    capping happens not to bind anywhere.

    Checked three ways: (1) day-by-day, the actual defect this issue
    names, not just an annual-total match; (2) the fixture is confirmed to
    actually exercise a capping gap, so this test could not pass by
    accident on a fixture where the two shapes coincide; (3) a caller that
    never populates `capped_heat_by_day` (e.g. all_electric_endgame.py's
    own direct build_hp_load_series() call, issue #119's own stated
    out-of-scope boundary) still gets the pre-#119 raw-proportional
    result, unchanged."""
    period = "Jan 5, 2026 - Jan 6, 2026"
    periods = pd.DataFrame({
        "statement_date": ["2026-01-06"], "period": [period], "therms": [22.0],
        "total_gas_service": [999.0], "baseline_rate": [1.0], "nonbaseline_rate": [np.nan],
        "baseline_allowance_therms": [999.0], "gas_energy_charge_rate": [0.0],
        "other_fees_rate": [0.0],
    })
    detail = _single_segment_detail("2026-01-06", period, 2, 22.0, 1.0, np.nan, 0.0, 0.0)
    hdd_by_day = pd.Series({dt.date(2026, 1, 5): 10.0, dt.date(2026, 1, 6): 10.0})
    gas_daily = pd.Series({dt.date(2026, 1, 5): 2.0, dt.date(2026, 1, 6): 20.0})
    iso = {"hdd_by_day": hdd_by_day, "total_hdd": float(hdd_by_day.sum()),
          "annual_heating_therms": 10.0, "floor_therms_per_day": 0.0,
          "gas_daily": gas_daily}
    with _GasFixture(periods, detail):
        rows, _, _, day_heat_therms = hpc.gas_savings_by_period(iso)
    assert day_heat_therms == {dt.date(2026, 1, 5): 2.0, dt.date(2026, 1, 6): 5.0}, day_heat_therms
    reconciled = round(sum(r["heating_therms_attributed"] for r in rows), 2)
    assert reconciled == 7.0, reconciled

    # (2) confirm this fixture actually exercises a capping gap: the raw
    # hdd_by_day proportion of the reconciled total would put 3.5 therms on
    # EACH day (equal HDD shares), well above day 1's real 2.0-therm cap.
    raw_proportional_day1 = reconciled * (10.0 / 20.0)
    assert abs(raw_proportional_day1 - 2.0) > 1.0, (
        "fixture does not actually exercise a capping gap -- old and new "
        "shapes would coincide, so this test could not catch a regression")

    cop = hpc.COP_SCENARIOS["central_3.5"]
    kwh_per_therm = hpc.KWH_PER_THERM * hpc.FURNACE_AFUE / cop
    d = _synthetic_frame(n_days=2)

    # (1) the fix: with capped_heat_by_day supplied, each day's placed kWh
    # matches gas_savings_by_period()'s own capped shape exactly.
    iso_capped = {**iso, "annual_heating_therms": reconciled,
                 "capped_heat_by_day": day_heat_therms}
    added_capped, ann_heat_kwh, _ = hpc.build_hp_load_series(d, iso_capped, cop)
    assert abs(ann_heat_kwh - reconciled * kwh_per_therm) < 1e-9, ann_heat_kwh
    for day, capped_therms in day_heat_therms.items():
        mask = d["dt"].dt.date == day
        expect_kwh = capped_therms * kwh_per_therm
        actual_kwh = float(added_capped["uniform"].loc[mask].sum())
        assert abs(actual_kwh - expect_kwh) < 1e-6, (day, expect_kwh, actual_kwh, capped_therms)

    # (3) a caller that never populates capped_heat_by_day (all_electric_
    # endgame.py's own direct call, out of this issue's own scope box) still
    # gets the OLD raw-proportional placement, unchanged: 3.5 therms on
    # EACH day, including day 1 despite its real 2.0-therm capacity limit.
    iso_uncapped = {**iso, "annual_heating_therms": reconciled}
    added_uncapped, _, _ = hpc.build_hp_load_series(d, iso_uncapped, cop)
    day1_mask = d["dt"].dt.date == dt.date(2026, 1, 5)
    old_day1_kwh = float(added_uncapped["uniform"].loc[day1_mask].sum())
    assert abs(old_day1_kwh - 3.5 * kwh_per_therm) < 1e-6, old_day1_kwh
    new_day1_kwh = float(added_capped["uniform"].loc[day1_mask].sum())
    assert new_day1_kwh < old_day1_kwh, (
        new_day1_kwh, old_day1_kwh, "the capped shape must place LESS kWh on "
        "day 1 than the raw proportion did, since day 1's real capacity is "
        "well below its raw HDD share")
    return (f"build_hp_load_series places 2.0/5.0 therms on day 1/2 from "
           f"gas_savings_by_period()'s own capped shape, not the 3.5/3.5 raw-"
           f"HDD-proportional split a caller without capped_heat_by_day still gets")


@case
def case_hp_load_series_places_zero_on_a_positive_hdd_day_outside_capped_shape_coverage():
    """Issue #119 (opus bug-scan review): hdd_by_day (from isolate_heating_
    therms()'s gas/weather inner join) and capped_heat_by_day (from
    gas_savings_by_period(), scoped to real gas BILLING periods) do not
    always cover the identical date range -- this household's own real
    archive has exactly one such day (2026-06-28: nonzero HDD, but past the
    last real billing period's own end date). capped_heat_by_day.get(day,
    0.0) is the CORRECT value there, not a missing-data default standing in
    for a real number: that day was never summed into reconciled_heat_
    therms either (build()'s own day_heat_therms IS reconciled_heat_therms's
    per-day breakdown by construction), so 0.0 kWh is the exact complement
    that keeps total placed kWh equal to ann_heat_kwh -- pinned here so a
    future refactor doesn't "fix" it into a fail-closed SystemExit (which
    _capacity_capped_days() correctly does for the DIFFERENT case of a real
    gas.csv coverage gap INSIDE a billing period, where 0.0 would misprice
    real, reconciled dollars)."""
    period = "Jan 5, 2026 - Jan 6, 2026"
    periods = pd.DataFrame({
        "statement_date": ["2026-01-06"], "period": [period], "therms": [22.0],
        "total_gas_service": [999.0], "baseline_rate": [1.0], "nonbaseline_rate": [np.nan],
        "baseline_allowance_therms": [999.0], "gas_energy_charge_rate": [0.0],
        "other_fees_rate": [0.0],
    })
    detail = _single_segment_detail("2026-01-06", period, 2, 22.0, 1.0, np.nan, 0.0, 0.0)
    # day 3 has real, nonzero HDD but sits OUTSIDE the one real billing
    # period above -- gas_savings_by_period() never visits it, so it is
    # absent from day_heat_therms even though hdd_by_day carries it. Its HDD
    # still counts toward total_hdd (the ANNUAL total, shared by every day
    # regardless of billing-period membership), so annual_heating_therms is
    # raised to 15.0 here (vs. the sibling fixture's 10.0) to keep each of
    # the three now-equal-HDD days' own raw demand at 5.0 therms -- the same
    # per-day demand the sibling fixture uses, just re-derived for a 3-day
    # total_hdd instead of a 2-day one.
    hdd_by_day = pd.Series({dt.date(2026, 1, 5): 10.0, dt.date(2026, 1, 6): 10.0,
                            dt.date(2026, 1, 7): 10.0})
    gas_daily = pd.Series({dt.date(2026, 1, 5): 2.0, dt.date(2026, 1, 6): 20.0})
    iso = {"hdd_by_day": hdd_by_day, "total_hdd": float(hdd_by_day.sum()),
          "annual_heating_therms": 15.0, "floor_therms_per_day": 0.0,
          "gas_daily": gas_daily}
    with _GasFixture(periods, detail):
        rows, _, _, day_heat_therms = hpc.gas_savings_by_period(iso)
    assert dt.date(2026, 1, 7) not in day_heat_therms, day_heat_therms
    reconciled = round(sum(r["heating_therms_attributed"] for r in rows), 2)
    assert reconciled == 7.0, reconciled   # day 3's HDD never entered the sum

    cop = hpc.COP_SCENARIOS["central_3.5"]
    kwh_per_therm = hpc.KWH_PER_THERM * hpc.FURNACE_AFUE / cop
    d = _synthetic_frame(n_days=3)
    iso_capped = {**iso, "annual_heating_therms": reconciled,
                 "capped_heat_by_day": day_heat_therms}
    added, ann_heat_kwh, _ = hpc.build_hp_load_series(d, iso_capped, cop)
    day3_mask = d["dt"].dt.date == dt.date(2026, 1, 7)
    day3_kwh = float(added["uniform"].loc[day3_mask].sum())
    assert day3_kwh == 0.0, day3_kwh
    total_placed = float(added["uniform"].sum())
    assert abs(total_placed - ann_heat_kwh) < 1e-6, (total_placed, ann_heat_kwh)
    return ("a positive-HDD day outside gas_savings_by_period()'s own billing-period "
           "coverage correctly places 0.0 kWh (it was never in the reconciled total "
           "either), and total placed kWh still conserves exactly")


@case
def case_capacity_cap_fails_closed_when_gas_daily_missing_a_needed_day():
    """Issue #109, round 4. When `gas_daily` IS supplied (a real run, or a
    test deliberately exercising this path) but has no reading for a real
    day that actually has nonzero heating demand, silently falling back to
    the period-wide proxy for just that one day would misprice a real
    dollar figure without any signal that it happened -- mirrors
    _gas_service_segment_tier_cost()'s own missing-nonbaseline-rate
    convention (a value actually NEEDED for a nonzero computation must be
    real, never silently defaulted). This must fail closed rather than
    quietly use the proxy for the gapped day.

    Same 3-day/11-therm/0.5-floor-per-day shape as the override case above,
    but `gas_daily` is missing day 2 specifically -- the SAME day that
    carries all of this fixture's own HDD (and so has nonzero demand)."""
    period = "Jan 1, 2026 - Jan 3, 2026"
    periods = pd.DataFrame({
        "statement_date": ["2026-01-03"], "period": [period], "therms": [11.0],
        "total_gas_service": [999.0], "baseline_rate": [1.0], "nonbaseline_rate": [np.nan],
        "baseline_allowance_therms": [999.0], "gas_energy_charge_rate": [0.0],
        "other_fees_rate": [0.0],
    })
    detail = _single_segment_detail("2026-01-03", period, 3, 11.0, 1.0, np.nan, 0.0, 0.0)
    hdd_by_day = pd.Series({dt.date(2026, 1, 1): 0.0, dt.date(2026, 1, 2): 100.0,
                            dt.date(2026, 1, 3): 0.0})
    # day 2 (the only day with any HDD/demand) is missing from gas_daily --
    # a real coverage gap on the exact day that would need it
    gas_daily = pd.Series({dt.date(2026, 1, 1): 5.0, dt.date(2026, 1, 3): 5.0})
    with _GasFixture(periods, detail):
        iso = {"hdd_by_day": hdd_by_day, "total_hdd": float(hdd_by_day.sum()),
              "annual_heating_therms": 50.0, "floor_therms_per_day": 0.5,
              "gas_daily": gas_daily}
        try:
            hpc.gas_savings_by_period(iso)
        except SystemExit as e:
            msg = str(e)
        else:
            raise AssertionError(
                "a real calendar day with nonzero heating demand and no gas_daily "
                "coverage was silently priced via the proxy instead of failing closed")
    assert "gas.csv" in msg and "2026-01-02" in msg, msg
    return "a real day with nonzero heating demand and no gas_daily coverage fails closed, not silently priced via the proxy"


@case
def case_capacity_cap_does_not_fail_closed_on_a_zero_demand_day_missing_from_gas_daily():
    """Issue #109 round 5 (test-coverage gap found in /review, PR #120):
    the fail-closed check above is gated on `demand > 1e-9`. This must NOT
    raise: a day with no demand can't be mispriced by which capacity
    ceiling would have applied to it (min(0, anything) = 0), so falling
    through to the period-wide proxy for that one irrelevant day is
    correct, not a silent misprice. Mirrors _segment_real_or_proxy_therms()'s
    own "a value only needs to be real when it actually changes the
    output" convention from the other direction.

    TWO Gas Service segments (day 1 alone; days 2-3 together) so the
    missing day sits in a segment whose own heat_s is ALSO zero -- with
    only one segment, round 5's own t_s fail-closed check would fire first
    (that segment's heat_s is nonzero, aggregating the whole period) before
    this exemption could be isolated at all."""
    period = "Jan 1, 2026 - Jan 3, 2026"
    periods = pd.DataFrame({
        "statement_date": ["2026-01-03"], "period": [period], "therms": [11.0],
        "total_gas_service": [999.0], "baseline_rate": [1.0], "nonbaseline_rate": [np.nan],
        "baseline_allowance_therms": [999.0], "gas_energy_charge_rate": [0.0],
        "other_fees_rate": [0.0],
    })
    detail = _gas_detail_rows(
        "2026-01-03", period,
        gas_service=[(1, 1.0, np.nan), (2, 1.0, np.nan)],
        gas_energy=[(3, 0.0)],
        other_fees=[(11.0, 0.0)])
    hdd_by_day = pd.Series({dt.date(2026, 1, 1): 0.0, dt.date(2026, 1, 2): 100.0,
                            dt.date(2026, 1, 3): 0.0})
    # day 1 (zero HDD, zero demand, its own whole segment) is missing from
    # gas_daily -- days 2/3 (the second segment, carrying all the real
    # demand) are fully covered
    gas_daily = pd.Series({dt.date(2026, 1, 2): 5.0, dt.date(2026, 1, 3): 5.0})
    with _GasFixture(periods, detail):
        iso = {"hdd_by_day": hdd_by_day, "total_hdd": float(hdd_by_day.sum()),
              "annual_heating_therms": 50.0, "floor_therms_per_day": 0.5,
              "gas_daily": gas_daily}
        rows, _, _, _ = hpc.gas_savings_by_period(iso)
    # day 2's own real capacity: 5.0 - 0.5 = 4.5, capping the 50-therm
    # demand there; day 1/3 contribute 0 regardless of which capacity
    # source applied, since their own demand is 0.
    assert abs(rows[0]["heating_therms_attributed"] - 4.5) < 0.01, rows[0]
    return "a zero-demand day missing from gas_daily falls through to the proxy without raising, since no demand exists there to misprice"


@case
def case_segment_total_therms_does_not_fail_closed_on_a_zero_heat_segment_missing_coverage():
    """Issue #109 round 5 (test-coverage gap found in /review, PR #120):
    a Gas Service segment whose own attributed heating share is zero (the
    SAME shape as the capacity-cap case above, one level up) is the same in
    both priced states, so a gas_daily coverage gap on that one zero-heat
    segment must not raise. Segment totals come from the statement's day-count
    proration and never from gas_daily.

    Two Gas Service segments (5 days, 25 days); all heating HDD
    concentrated in the SECOND segment via hdd_by_day construction, so the
    FIRST segment's own heat_s is exactly 0. gas_daily is missing a day
    inside that first (zero-heat) segment only."""
    period = "Jan 1, 2026 - Jan 30, 2026"
    periods = pd.DataFrame({
        "statement_date": ["2026-01-30"], "period": [period], "therms": [30.0],
        "total_gas_service": [999.0], "baseline_rate": [1.0], "nonbaseline_rate": [np.nan],
        "baseline_allowance_therms": [999.0], "gas_energy_charge_rate": [0.0],
        "other_fees_rate": [0.0],
    })
    detail = _gas_detail_rows(
        "2026-01-30", period,
        gas_service=[(5, 1.0, np.nan), (25, 1.0, np.nan)],
        gas_energy=[(30, 0.0)],
        other_fees=[(30.0, 0.0)])
    hdd = {dt.date(2026, 1, d): 0.0 for d in range(1, 6)}         # segment 0: zero HDD
    hdd.update({dt.date(2026, 1, d): 10.0 for d in range(6, 31)})  # segment 1: all HDD
    hdd_by_day = pd.Series(hdd)
    # day 3 (inside the zero-heat first segment) missing from gas_daily;
    # every day of the second (heating) segment is fully covered
    gas_daily = pd.Series({d: 1.0 for d in hdd_by_day.index if d != dt.date(2026, 1, 3)})
    with _GasFixture(periods, detail):
        iso = {"hdd_by_day": hdd_by_day, "total_hdd": float(hdd_by_day.sum()),
              "annual_heating_therms": 25.0, "floor_therms_per_day": 0.0,
              "gas_daily": gas_daily}
        rows, _, _, _ = hpc.gas_savings_by_period(iso)
    assert rows[0]["heating_therms_attributed"] == 25.0, rows[0]
    return "a gas_daily coverage gap inside a zero-heat segment does not raise: the segment is identical in both priced states"


@case
def case_other_fees_borrows_gas_service_day_ranges_when_only_that_count_matches():
    """Issue #109 (test-coverage gap found in /review, PR #120): the
    existing borrowing test above only exercises the Gas-Energy-preferred
    path. This proves the Gas-Service fallback branch
    (`len(gs_ranges) == len(of_segs)`) actually returns gs_ranges, not just
    that it's unreachable dead code -- Gas Energy Charge here splits into a
    DIFFERENT segment count (3) than other_fees (2), so it cannot match;
    Gas Service's own segment count (2) does.

    30-day period, all 20 heating-attributed therms concentrated in the
    LAST 20 days (Gas Service's own second segment). other_fees's second
    segment (0.30/therm) must price the whole heating slice, not its first
    (0.05/therm): other_fees cost = 20 x 0.30 = 6.00, not 20 x 0.05 = 1.00."""
    period = "Jan 1, 2026 - Jan 30, 2026"
    periods = pd.DataFrame({
        "statement_date": ["2026-01-30"], "period": [period], "therms": [30.0],
        "total_gas_service": [999.0], "baseline_rate": [0.0], "nonbaseline_rate": [np.nan],
        "baseline_allowance_therms": [999.0], "gas_energy_charge_rate": [0.0],
        "other_fees_rate": [0.0],
    })
    detail = _gas_detail_rows(
        "2026-01-30", period,
        gas_service=[(10, 0.0, np.nan), (20, 0.0, np.nan)],   # 2 segments
        gas_energy=[(10, 0.0), (10, 0.0), (10, 0.0)],         # 3 segments -- won't match other_fees
        other_fees=[(10.0, 0.05), (20.0, 0.30)])              # 2 segments -- matches Gas Service
    hdd = {dt.date(2026, 1, d): 0.0 for d in range(1, 11)}
    hdd.update({dt.date(2026, 1, d): 10.0 for d in range(11, 31)})
    hdd_by_day = pd.Series(hdd)
    with _GasFixture(periods, detail):
        iso = {"hdd_by_day": hdd_by_day, "total_hdd": float(hdd_by_day.sum()),
              "annual_heating_therms": 20.0, "floor_therms_per_day": 0.0}
        rows, _, _, _ = hpc.gas_savings_by_period(iso)
    assert rows[0]["heating_therms_attributed"] == 20.0, rows[0]
    assert abs(rows[0]["gas_savings_usd"] - 20.0 * 0.30) < 0.01, rows[0]
    return "other_fees borrows Gas Service's own day ranges when only Gas Service's segment count matches, not Gas Energy Charge's"


@case
def case_segment_totals_are_the_statement_proration_not_the_daily_meter_sum():
    """Issue #321 round 3. The 2026-01-29 statement bills 72 therms over 32
    days and changes rate after 5 days. Day-count share of the first segment:
    72 x 5/32 = 11.25 therms. The committed bill detail prints the same
    statement's Public Purpose Programs split as 11 and 61 therms (whole
    therms), so the statement itself prorates by days. The daily meter
    readings of those five days sum to 3.045 + 4.060 + 4.060 + 3.045 + 2.030
    = 16.24 therms, five therms off what was billed. The one series every
    state is priced on is the proration."""
    billed = hpc._segment_billed_therms(5, 72.0, 32)
    assert abs(billed - 11.25) < 1e-9, billed
    assert abs(hpc._segment_billed_therms(27, 72.0, 32) - 60.75) < 1e-9
    detail = pd.read_csv(ROOT / "data" / "bill_gas_detail.csv")
    printed = detail[(detail.statement_date == "2026-01-29")
                     & (detail.charge_type == "other_fees")].sort_values("segment")
    assert [int(x) for x in printed.segment_therms] == [11, 61], printed
    assert abs(billed - 11) <= 0.5 and abs(60.75 - 61) <= 0.5
    _require_archive()
    measured = float(sum(hpc.load_gas_daily().loc[dt.date(2025, 12, d)] for d in range(27, 32)))
    assert abs(measured - 16.24) < 0.005, measured
    assert abs(measured - 11) > 5, measured
    return ("the 5-day segment is priced at its 11.25-therm day-count share (the "
            "statement prints 11), not the 16.24 therms the daily readings sum to")


@case
def case_tier_position_follows_the_billed_segment_total_not_the_daily_readings():
    """Issue #321 round 3, the reviewer's ladder by hand. One 10-day period
    bills 11 therms against a 10-therm allowance at $1 baseline / $2
    nonbaseline; no other charge. The daily readings are 1.6 therms a day,
    16 in all, so the measured total sits five therms further up the ladder
    than the billed one. Heating is 4 therms (0.4 a day, well under each
    day's 1.6-therm capacity).

    On the BILLED total the top 4 of 11 therms are 1 nonbaseline + 3
    baseline: 1 x 2 + 3 x 1 = $5.00. On the measured total the top 4 of 16
    would all be nonbaseline: 4 x 2 = $8.00. The bill charged 10 x 1 + 1 x 2
    = $12; with heating removed it charges 7 x 1 = $7; the saving is $5."""
    period = "Jan 1, 2026 - Jan 10, 2026"
    periods = pd.DataFrame({
        "statement_date": ["2026-01-12"], "period": [period], "therms": [11.0],
        "total_gas_service": [12.0], "baseline_rate": [1.0], "nonbaseline_rate": [2.0],
        "baseline_allowance_therms": [10.0], "gas_energy_charge_rate": [0.0],
        "other_fees_rate": [0.0],
    })
    detail = _single_segment_detail("2026-01-12", period, 10, 11.0, 1.0, 2.0, 0.0, 0.0)
    days = [dt.date(2026, 1, d) for d in range(1, 11)]
    hdd_by_day = pd.Series({d: 10.0 for d in days})
    iso = {"hdd_by_day": hdd_by_day, "total_hdd": 100.0, "annual_heating_therms": 4.0,
           "floor_therms_per_day": 0.0, "gas_daily": pd.Series({d: 1.6 for d in days})}
    with _GasFixture(periods, detail):
        rows, total, _, _ = hpc.gas_savings_by_period(iso)
    assert abs(rows[0]["heating_therms_attributed"] - 4.0) < 1e-9, rows[0]
    assert total == 5.0, total
    assert total != 8.0
    return "4 heating therms off an 11-therm bill save $5.00 (1 x $2 + 3 x $1), not the $8.00 a 16-therm measured total implies"


@case
def case_period_gas_charges_price_a_state_and_floor_it_at_zero_therms():
    """Hand calculation on one 10-day period, 20 therms billed, 12-therm
    allowance, Gas Service 1.00 / 2.00 in two 5-day segments (so each segment
    bills 10 therms against a 6-therm allowance), energy 0.50, fees 0.10.
      as billed:    each segment 6 x 1 + 4 x 2 = 14 -> 28.00
                    energy 20 x 0.5 = 10.00; fees 20 x 0.1 = 2.00 -> 40.00
      remove 12 therms on day 1 (segment 0 holds only 10):
                    segment 0 left 0 -> 0.00, 2 therms beyond what it billed
                    segment 1 untouched -> 14.00
                    energy (one 10-day segment, 20 billed) 8 x 0.5 = 4.00
                    fees 8 x 0.1 = 0.80 -> 18.80"""
    start, end = dt.date(2026, 1, 1), dt.date(2026, 1, 10)
    gs = [dict(segment=0, segment_days=5, baseline_rate=1.0, nonbaseline_rate=2.0),
          dict(segment=1, segment_days=5, baseline_rate=1.0, nonbaseline_rate=2.0)]
    ge = [dict(segment=0, segment_days=10, energy_rate=0.5)]
    of = [dict(segment=0, segment_therms=20.0, other_fees_rate=0.1)]
    state = (start, end, 20.0, 12.0, gs, ge, of)
    billed = hpc.period_gas_charges(*state, [], "t")
    assert abs(billed["gas_service_usd"] - 28.0) < 1e-9, billed
    assert abs(billed["total_usd"] - 40.0) < 1e-9, billed
    removed = hpc.period_gas_charges(*state, [(start, 12.0)], "t")
    assert abs(removed["gas_service_usd"] - 14.0) < 1e-9, removed
    assert abs(removed["total_usd"] - 18.8) < 1e-9, removed
    assert removed["removed_beyond_billed_therms"] == {
        "gas_service": 2.0, "gas_energy": 0.0, "other_fees": 0.0}, removed
    assert abs(hpc.period_gas_saving(state, [], [(start, 12.0)], "t") - 21.2) < 1e-9
    return "a state is priced on billed day-count shares; 12 therms off a 10-therm segment leave it at zero, not below"


@case
def case_a_missing_nonbaseline_rate_blocks_only_the_saving_that_needs_it():
    """A segment that prints no nonbaseline rate. Half a therm over the
    allowance share is whole-therm rounding and is priced at the baseline
    rate (2.5 billed, 2.0 allowed, $2: 2.5 x 2 = $5.00, nothing unpriced). At
    2.6 billed the 0.6 therms above the allowance have no rate: 2.0 x 2 =
    $4.00 priced and 0.6 therms returned unpriced, never priced at zero.
    A removal that reaches those therms fails closed; one that does not touch
    the segment is unaffected."""
    assert hpc._gas_service_charge(2.5, 2.5, 2.0, 2.0, np.nan) == (5.0, 0.0)
    usd, unpriced = hpc._gas_service_charge(2.6, 2.6, 2.0, 2.0, np.nan)
    assert abs(usd - 4.0) < 1e-9 and abs(unpriced - 0.6) < 1e-9, (usd, unpriced)
    usd, unpriced = hpc._gas_service_charge(2.6, 2.6, 2.0, 2.0, 3.0)
    assert abs(usd - 5.8) < 1e-9 and unpriced == 0.0, (usd, unpriced)   # 2 x 2 + 0.6 x 3
    start, end = dt.date(2026, 1, 1), dt.date(2026, 1, 10)
    gs = [dict(segment=0, segment_days=5, baseline_rate=2.0, nonbaseline_rate=np.nan),
          dict(segment=1, segment_days=5, baseline_rate=2.0, nonbaseline_rate=3.0)]
    ge = [dict(segment=0, segment_days=10, energy_rate=0.0)]
    of = [dict(segment=0, segment_therms=5.2, other_fees_rate=0.0)]
    state = (start, end, 5.2, 4.0, gs, ge, of)   # each segment: 2.6 billed, 2.0 allowed
    # one therm off segment 1 (day 6): top therm is 0.6 at $3 + 0.4 at $2 = 2.60
    assert abs(hpc.period_gas_saving(state, [], [(dt.date(2026, 1, 6), 1.0)], "t") - 2.6) < 1e-9
    try:
        hpc.period_gas_saving(state, [], [(start, 1.0)], "t")
    except SystemExit as exc:
        assert "no nonbaseline_rate" in str(exc) and "segment 0" in str(exc), exc
    else:
        raise AssertionError("a removal reaching unrated nonbaseline therms was priced")
    return "an exact half-therm overflow prices at baseline; larger unrated therms block only a saving that reaches them"


@case
def case_other_fees_borrows_gas_energy_day_ranges_when_segment_counts_match():
    """Issue #109: other_fees splits by THERM COUNT, not days, so it has no
    day-range of its own -- when it splits into the SAME number of segments
    as Gas Energy Charge (which this household's real 25-bill corpus shows
    is the only pattern that ever occurs, see _other_fees_day_ranges()'s own
    docstring), it borrows Gas Energy Charge's day boundaries to allocate
    heating HDD-share across its own segments. Gas Service here never splits
    (1 segment), so this also proves Gas Energy Charge is preferred over Gas
    Service as the day-range source when both could theoretically match.

    20-day period, all 15 heating-attributed therms concentrated (by HDD
    construction) in the SECOND 10 days. Gas Energy Charge/other_fees both
    split 10/10 days; other_fees's second segment (0.25/therm) must be what
    prices the whole heating slice, not its first (0.10/therm):
        other_fees cost = 15 x 0.25 = 3.75, not 15 x 0.10 = 1.50."""
    period = "Jan 1, 2026 - Jan 20, 2026"
    periods = pd.DataFrame({
        "statement_date": ["2026-01-20"], "period": [period], "therms": [30.0],
        "total_gas_service": [999.0], "baseline_rate": [0.0], "nonbaseline_rate": [np.nan],
        "baseline_allowance_therms": [999.0], "gas_energy_charge_rate": [0.0],
        "other_fees_rate": [0.175],
    })
    detail = _gas_detail_rows(
        "2026-01-20", period,
        gas_service=[(20, 0.0, np.nan)],
        gas_energy=[(10, 0.0), (10, 0.0)],
        other_fees=[(15.0, 0.10), (15.0, 0.25)])
    with _GasFixture(periods, detail):
        hdd = {dt.date(2026, 1, d): 0.0 for d in range(1, 11)}
        hdd.update({dt.date(2026, 1, d): 10.0 for d in range(11, 21)})
        hdd_by_day = pd.Series(hdd)
        iso = {"hdd_by_day": hdd_by_day, "total_hdd": float(hdd_by_day.sum()),
              "annual_heating_therms": 15.0, "floor_therms_per_day": 0.0}
        rows, _, _, _ = hpc.gas_savings_by_period(iso)
    row = rows[0]
    assert row["heating_therms_attributed"] == 15.0, row
    # Gas Service contributes 0 (baseline_rate x 15, nonbaseline never
    # touched since baseline_allowance is huge); Gas Energy contributes 0
    # (rate 0.0 both segments); only other_fees's own second-segment rate
    # (0.25, not 0.10) should show up in the total.
    assert abs(row["gas_savings_usd"] - 15.0 * 0.25) < 0.01, row
    return ("other_fees's second segment (0.25/therm), borrowed from Gas "
           "Energy Charge's own day boundaries, prices the whole heating "
           "slice -- not its first segment's 0.10/therm")


@case
def case_other_fees_fails_closed_when_no_segment_count_matches():
    """Issue #109: if other_fees ever split into a segment count matching
    NEITHER Gas Energy Charge's nor Gas Service's own segment count for the
    same period, there is no reliable day-boundary basis to allocate heating
    HDD-share across its segments -- this must fail closed (CLAUDE.md
    section 0) rather than silently guess a mapping. Not observed in this
    household's real 25-bill corpus (see _other_fees_day_ranges()'s own
    docstring), but the function must still refuse rather than mis-price."""
    period = "Jan 1, 2026 - Jan 30, 2026"
    periods = pd.DataFrame({
        "statement_date": ["2026-01-30"], "period": [period], "therms": [30.0],
        "total_gas_service": [999.0], "baseline_rate": [2.00], "nonbaseline_rate": [np.nan],
        "baseline_allowance_therms": [999.0], "gas_energy_charge_rate": [0.0],
        "other_fees_rate": [0.15],
    })
    detail = _gas_detail_rows(
        "2026-01-30", period,
        gas_service=[(30, 2.00, np.nan)],                       # 1 segment
        gas_energy=[(15, 0.0), (15, 0.0)],                       # 2 segments
        other_fees=[(10.0, 0.1), (10.0, 0.2), (10.0, 0.3)])      # 3 segments -- matches neither
    with _GasFixture(periods, detail):
        hdd_by_day = pd.Series({dt.date(2026, 1, d): 10.0 for d in range(1, 31)})
        iso = {"hdd_by_day": hdd_by_day, "total_hdd": float(hdd_by_day.sum()),
              "annual_heating_therms": 15.0, "floor_therms_per_day": 0.0}
        try:
            hpc.gas_savings_by_period(iso)
        except SystemExit as e:
            msg = str(e)
        else:
            raise AssertionError(
                "other_fees split into a segment count matching neither "
                "day-based charge type, but was priced anyway instead of "
                "failing closed")
    assert "other_fees" in msg and "3 segments" in msg, msg
    return "other_fees segment count matching neither day-based charge type -> fails closed"


@case
def case_payback_and_npv_matches_a_hand_computation():
    result = hpc.payback_and_npv(1000, 5000, (0.05,), 10)
    assert result["payback_years"] == 5.0, result
    hand_npv = sum(1000 / (1.05 ** y) for y in range(1, 11)) - 5000
    assert abs(result["npv"]["5pct"] - round(hand_npv)) <= 1, (result, hand_npv)
    return "payback and NPV at 5% match a hand computation exactly"


@case
def case_payback_and_npv_reports_none_on_non_positive_savings():
    result = hpc.payback_and_npv(-50, 5000, (0.05,), 10)
    assert result["payback_years"] is None, result
    return "non-positive annual savings reports no payback rather than a negative/nonsensical year count"


@case
def case_no_incentive_is_credited():
    """Protects the module's own headline decision (every incentive checked
    and found closed/expired, issue #1's own AC item 5) against a silent
    reintroduction of a stale incentive assumption."""
    assert hpc.INCENTIVE_USD == 0, hpc.INCENTIVE_USD
    return "INCENTIVE_USD is 0, matching the verified all-programs-closed finding"


@case
def case_not_applicable_when_has_gas_is_false():
    real = hpc.HAS_GAS
    hpc.HAS_GAS = False
    try:
        out = hpc.build()
    finally:
        hpc.HAS_GAS = real
    assert out == {
        "applicable": False, "reason": "household.has_gas is false",
        "price_basis": {"matched_june2026_basis": {
            "status": "not_applicable", "reason": "household.has_gas is false",
            "keys": []}}}, out
    assert not [k for k in out if k.endswith("matched_june2026_basis")], out
    return ("build() reports not-applicable, with the matched basis labeled "
            "not_applicable and no matched figure, when household.has_gas is false")


# ---------------------------------------------------------------------------
# Issue #321 finding 10 -- the matched June 2026 gas basis
# ---------------------------------------------------------------------------
_MATCHED_RATES = {"baseline_rate": 2.0, "nonbaseline_rate": 2.4,
                  "energy_rate": 0.27, "other_fees_rate": 0.15}


def _january_tier_fixture():
    """The 125.00 fixture of case_gas_savings_price_heating_slice_at_true_
    marginal_tier: 60 therms billed, 40-therm allowance, 50 heating therms,
    so the heating slice holds 30 baseline-tier and 20 nonbaseline-tier
    therms, printed at 1.8 / 2.3 / 0.5 / 0.0."""
    period = "Jan 1, 2026 - Jan 31, 2026"
    periods = pd.DataFrame({
        "statement_date": ["2026-01-31"], "period": [period], "therms": [60.0],
        "total_gas_service": [999.0], "baseline_rate": [1.8], "nonbaseline_rate": [2.3],
        "baseline_allowance_therms": [40.0], "gas_energy_charge_rate": [0.5],
        "other_fees_rate": [0.0],
    })
    detail = _single_segment_detail("2026-01-31", period, 31, 60.0, 1.8, 2.3, 0.5, 0.0)
    hdd_by_day = pd.Series({dt.date(2026, 1, d): 10.0 for d in range(1, 32)})
    iso = {"hdd_by_day": hdd_by_day, "total_hdd": float(hdd_by_day.sum()),
           "annual_heating_therms": 50.0, "floor_therms_per_day": 0.0}
    return periods, detail, iso


_JUNE_1 = dt.date(2026, 6, 1)


def _d(text):
    return dt.date.fromisoformat(text)


@case
def case_electricity_rate_date_is_the_typed_rates_constant():
    """The date is rates.RATES_EFFECTIVE_DATE, a datetime.date, June 1 2026.
    A string, a datetime or a missing value is not a date and aborts."""
    assert hpc.ELECTRICITY_RATE_EFFECTIVE_DATE == _JUNE_1, hpc.ELECTRICITY_RATE_EFFECTIVE_DATE
    assert hpc.electricity_rate_effective_date() == _JUNE_1
    assert hpc.electricity_rate_effective_date(dt.date(2027, 11, 15)) == dt.date(2027, 11, 15)
    assert "effective 2026-06-01" in hpc.ELECTRICITY_PRICE_BASIS
    assert "docstring" not in hpc.ELECTRICITY_RATE_DATE_SOURCE, hpc.ELECTRICITY_RATE_DATE_SOURCE
    for bad in ("2026-06-01", "effective 6/1/2026", dt.datetime(2026, 6, 1), 20260601):
        try:
            hpc.electricity_rate_effective_date(bad)
        except SystemExit as exc:
            assert "not a datetime.date" in str(exc), exc
        else:
            raise AssertionError(f"{bad!r} was accepted as a rate date")
    real = R.RATES_EFFECTIVE_DATE
    del R.RATES_EFFECTIVE_DATE
    try:
        try:
            hpc.electricity_rate_effective_date()
        except SystemExit as exc:
            assert "RATES_EFFECTIVE_DATE" in str(exc), exc
        else:
            raise AssertionError("a missing constant yielded a rate date")
    finally:
        R.RATES_EFFECTIVE_DATE = real
    return "the rate date is the typed rates constant; a string, a datetime or no value aborts"


@case
def case_matched_selection_runs_with_docstrings_stripped():
    """`python -OO` removes every docstring. The module must still import and
    select: June 1 2026 lies in May 29 - Jun 26 (issued 2026-06-30), not in
    Apr 29 - May 28 (issued 2026-06-01)."""
    import subprocess
    code = (
        "import pathlib, sys, tempfile\n"
        f"sys.path.insert(0, {str(pathlib.Path(__file__).resolve().parent)!r})\n"
        "import household as hh\n"
        "td = tempfile.TemporaryDirectory()\n"
        "hh.PATH = pathlib.Path(td.name) / 'household.yaml'\n"
        f"hh.PATH.write_text({_HH_YAML!r})\n"
        "hh._cache = None\n"
        "import datetime as dt, rates, heat_pump_conversion as h\n"
        "assert rates.__doc__ is None and h.__doc__ is None\n"
        "d = dt.date.fromisoformat\n"
        "got = h.select_matched_gas_statement({\n"
        "    '2026-06-01': (d('2026-04-29'), d('2026-05-28')),\n"
        "    '2026-06-30': (d('2026-05-29'), d('2026-06-26'))}, h.ELECTRICITY_RATE_EFFECTIVE_DATE)\n"
        "print(h.ELECTRICITY_RATE_EFFECTIVE_DATE.isoformat(), got['statement_date'])\n")
    done = subprocess.run([sys.executable, "-OO", "-c", code], capture_output=True, text=True,
                          cwd=str(ROOT))
    assert done.returncode == 0, done.stderr[-800:]
    assert done.stdout.split() == ["2026-06-01", "2026-06-30"], done.stdout
    return "under python -OO the rate date is 2026-06-01 and the selection still returns 2026-06-30"


@case
def case_matched_statement_is_selected_by_service_coverage_not_issue_date():
    """Three cycles shaped like this household's. One statement is ISSUED on
    the rate date (2026-06-01) but its service ended May 28; the statement
    whose service period (May 29 - Jun 26) contains June 1 is the one issued
    2026-06-30."""
    periods = {"2026-06-01": (_d("2026-04-29"), _d("2026-05-28")),
               "2026-06-30": (_d("2026-05-29"), _d("2026-06-26")),
               "2026-07-30": (_d("2026-06-27"), _d("2026-07-28"))}
    got = hpc.select_matched_gas_statement(periods, _JUNE_1)
    assert got["statement_date"] == "2026-06-30", got
    assert got["matched_by"] == "service_period_contains_rate_date", got
    assert (got["service_period_start"], got["service_period_end"]) == (
        "2026-05-29", "2026-06-26"), got
    assert got["electricity_rate_effective_date"] == "2026-06-01" and "reason" not in got, got
    return "June 1 selects the statement serving May 29 - Jun 26, not the one issued June 1"


@case
def case_matched_statement_selection_follows_a_shifted_billing_cycle():
    """Another household: cycles May 10 - Jun 9 (issued Jun 12) and Jun 10 -
    Jul 9 (issued Jul 13). No statement is dated 2026-06-30. June 1 lies in
    the first cycle. On the period's first and last day the rule still holds:
    May 10 and Jun 9 select it, Jun 10 selects the next."""
    periods = {"2026-06-12": (_d("2026-05-10"), _d("2026-06-09")),
               "2026-07-13": (_d("2026-06-10"), _d("2026-07-09"))}
    got = hpc.select_matched_gas_statement(periods, _JUNE_1)
    assert got["statement_date"] == "2026-06-12", got
    assert got["matched_by"] == "service_period_contains_rate_date", got
    assert hpc.select_matched_gas_statement(periods, _d("2026-05-10"))["statement_date"] == "2026-06-12"
    assert hpc.select_matched_gas_statement(periods, _d("2026-06-09"))["statement_date"] == "2026-06-12"
    assert hpc.select_matched_gas_statement(periods, _d("2026-06-10"))["statement_date"] == "2026-07-13"
    return "a May 10 - Jun 9 cycle issued June 12 is selected; no fixed issue date is needed"


@case
def case_matched_statement_never_falls_back_to_an_earlier_cycle():
    """Issue #321 round 3. The corpus ends with Apr 21 - May 20. June 1 is 12
    days after May 20, inside no service period. The May statement's rates
    are May's: nothing is selected, and the reason names the statement it
    refused. The household's own shape is the same defect: a corpus cut at
    the statement ISSUED June 1 (service Apr 29 - May 28) has no period
    containing June 1."""
    near = {"2026-04-22": (_d("2026-03-22"), _d("2026-04-20")),
            "2026-05-22": (_d("2026-04-21"), _d("2026-05-20"))}
    got = hpc.select_matched_gas_statement(near, _JUNE_1)
    assert got["statement_date"] is None and "matched_by" not in got, got
    assert "2026-05-22" in got["reason"] and "2026-05-20" in got["reason"], got
    assert "not used" in got["reason"], got
    cut = hpc.select_matched_gas_statement(
        {"2026-04-30": (_d("2026-03-31"), _d("2026-04-28")),
         "2026-06-01": (_d("2026-04-29"), _d("2026-05-28"))}, _JUNE_1)
    assert cut["statement_date"] is None and "2026-05-28" in cut["reason"], cut
    return "a statement that ended May 20 or May 28 is not selected for June 1, however close"


@case
def case_matched_statement_selection_reports_no_qualifying_statement():
    """Every service period starts after June 1, or two periods both contain
    it: neither case yields a statement."""
    later = hpc.select_matched_gas_statement(
        {"2026-07-08": (_d("2026-06-05"), _d("2026-07-04"))}, _JUNE_1)
    assert later["statement_date"] is None, later
    assert later["reason"] == ("no gas statement's service period contains the "
                               "electricity rate effective date 2026-06-01"), later
    none = hpc.select_matched_gas_statement({}, _JUNE_1)
    assert none["statement_date"] is None and none["reason"], none
    overlap = hpc.select_matched_gas_statement(
        {"2026-06-05": (_d("2026-05-05"), _d("2026-06-03")),
         "2026-06-30": (_d("2026-05-29"), _d("2026-06-26"))}, _JUNE_1)
    assert overlap["statement_date"] is None and "2 gas statements" in overlap["reason"], overlap
    return "a corpus starting after the rate date, an empty one, and an overlap each select nothing"


@case
def case_matched_gas_rate_basis_takes_the_segment_covering_the_rate_date():
    """Issue #321 round 3. A statement for May 20 - Jun 18 (30 days) whose
    Gas Energy Charge is 0.15 for its first 15 days (May 20 - Jun 3) and 0.99
    for its last 15 (Jun 4 - Jun 18). June 1 is day 13: the rate in force is
    the FIRST segment's 0.15. The last segment's 0.99 took effect June 4.
    Gas Service changes after 5 days (May 20 - 24 at 9.0/9.9, then 2.0/2.4
    from May 25): June 1 is in its SECOND segment."""
    periods, detail, _ = _january_tier_fixture()
    detail = detail + _gas_detail_rows(
        "2026-06-20", "May 20, 2026 - Jun 18, 2026",
        gas_service=[(5, 9.0, 9.9), (25, 2.0, 2.4)],
        gas_energy=[(15, 0.15), (15, 0.99)],
        other_fees=[(12, 0.15)])
    with _GasFixture(periods, detail):
        got = hpc.matched_gas_rate_basis()
    assert got["status"] == "available", got
    assert got["rates_usd_per_therm"] == {"baseline_rate": 2.0, "nonbaseline_rate": 2.4,
                                          "energy_rate": 0.15, "other_fees_rate": 0.15}, got
    rows = {r["charge_type"]: r for r in got["source_rows"]}
    assert rows["gas_energy"]["segment"] == 0, rows
    assert (rows["gas_energy"]["segment_service_start"],
            rows["gas_energy"]["segment_service_end"]) == ("2026-05-20", "2026-06-03"), rows
    assert rows["gas_service"]["segment"] == 1, rows
    assert (rows["gas_service"]["segment_service_start"],
            rows["gas_service"]["segment_service_end"]) == ("2026-05-25", "2026-06-18"), rows
    assert (rows["other_fees"]["segment_service_start"],
            rows["other_fees"]["segment_service_end"]) == ("2026-05-20", "2026-06-18"), rows
    return "June 1 takes the energy rate of the May 20 - Jun 3 segment (0.15), not the last segment's 0.99"


@case
def case_matched_gas_rate_basis_is_unavailable_when_day_counts_do_not_locate_the_date():
    """The selected statement's Gas Energy Charge day counts sum to 20, not
    the period's 29 days, so which segment holds June 1 is not determined.
    The matched block is unavailable; the generator does not abort."""
    periods, detail, _ = _january_tier_fixture()
    detail = detail + _gas_detail_rows(
        "2026-06-30", "May 29, 2026 - Jun 26, 2026",
        gas_service=[(29, 2.0, 2.4)], gas_energy=[(3, 0.15), (17, 0.27)],
        other_fees=[(12, 0.15)])
    with _GasFixture(periods, detail):
        got = hpc.matched_gas_rate_basis()
    assert got["status"] == "unavailable" and "rates_usd_per_therm" not in got, got
    assert "do not locate 2026-06-01" in got["reason"], got
    return "segment day counts that do not sum to the period leave the matched basis unavailable"


@case
def case_matched_gas_rate_basis_reads_the_household_shaped_statement():
    """The selected statement's Gas Energy Charge splits 3 days at 0.15 (May
    29 - 31) then 26 days at 0.27 (Jun 1 - 26). June 1 is the first day of
    the SECOND segment, and an earlier statement's rates must not leak in."""
    periods, detail, _ = _january_tier_fixture()
    detail = detail + _gas_detail_rows(
        "2026-06-30", "May 29, 2026 - Jun 26, 2026",
        gas_service=[(29, 2.0, 2.4)],
        gas_energy=[(3, 0.15), (26, 0.27)],
        other_fees=[(12, 0.15)])
    with _GasFixture(periods, detail):
        got = hpc.matched_gas_rate_basis()
    assert got["status"] == "available", got
    assert got["rates_usd_per_therm"] == _MATCHED_RATES, got
    segments = {r["charge_type"]: r["segment"] for r in got["source_rows"]}
    assert segments == {"gas_service": 0, "gas_energy": 1, "other_fees": 0}, got
    assert {r["statement_date"] for r in got["source_rows"]} == {"2026-06-30"}, got
    assert got["statement_selection"]["statement_date"] == "2026-06-30", got
    assert got["statement_selection"]["matched_by"] == "service_period_contains_rate_date", got
    energy = [r for r in got["source_rows"] if r["charge_type"] == "gas_energy"][0]
    assert (energy["segment_service_start"], energy["segment_service_end"]) == (
        "2026-06-01", "2026-06-26"), energy
    return "the matched basis takes the Jun 1 - 26 energy segment of the 2026-06-30 statement"


@case
def case_matched_gas_rate_basis_prices_a_shifted_cycle_statement():
    """The same rates printed on a statement issued 2026-06-12 for May 10 -
    Jun 9. The old fixed 2026-06-30 lookup would have aborted here."""
    periods, detail, _ = _january_tier_fixture()
    detail = detail + _gas_detail_rows(
        "2026-06-12", "May 10, 2026 - Jun 9, 2026",
        gas_service=[(31, 2.0, 2.4)],
        gas_energy=[(22, 0.15), (9, 0.27)],
        other_fees=[(12, 0.15)])
    with _GasFixture(periods, detail):
        got = hpc.matched_gas_rate_basis()
    assert got["status"] == "available" and got["rates_usd_per_therm"] == _MATCHED_RATES, got
    assert {r["statement_date"] for r in got["source_rows"]} == {"2026-06-12"}, got
    assert got["statement_selection"]["service_period_end"] == "2026-06-09", got
    return "a statement issued 2026-06-12 covering June 1 supplies the matched rates"


@case
def case_matched_gas_rate_basis_is_unavailable_without_a_qualifying_statement():
    """Only a January statement exists (service Jan 1 - 31). Its rates (1.8 /
    2.3 / 0.5 / 0.0) are four months older than the electric rates and must
    not be used."""
    periods, detail, _ = _january_tier_fixture()
    with _GasFixture(periods, detail):
        got = hpc.matched_gas_rate_basis()
    assert got["status"] == "unavailable", got
    assert "rates_usd_per_therm" not in got and "source_rows" not in got, got
    assert "2026-01-31" in got["reason"] and "not used" in got["reason"], got
    assert got["statement_selection"]["statement_date"] is None, got
    return "no qualifying statement means status unavailable, not another statement's rates"


@case
def case_matched_gas_rate_basis_is_unavailable_on_a_blank_nonbaseline_rate():
    """A selected statement that never crossed its allowance prints no
    nonbaseline rate. Pricing nonbaseline therms at zero would be invented,
    and the January statement's 2.3 must not be borrowed."""
    periods, detail, _ = _january_tier_fixture()
    detail = detail + _gas_detail_rows(
        "2026-06-30", "May 29, 2026 - Jun 26, 2026",
        gas_service=[(29, 2.0, np.nan)], gas_energy=[(29, 0.27)], other_fees=[(12, 0.15)])
    with _GasFixture(periods, detail):
        got = hpc.matched_gas_rate_basis()
    assert got["status"] == "unavailable" and "rates_usd_per_therm" not in got, got
    assert "nonbaseline_rate" in got["reason"] and "2026-06-30" in got["reason"], got
    assert got["statement_selection"]["statement_date"] == "2026-06-30", got
    return "a selected statement with a blank nonbaseline rate yields unavailable, never a zero"


@case
def case_build_writes_the_matched_block_as_unavailable_and_keeps_the_published_result():
    """With no qualifying statement the generator still writes the published
    result, unchanged, and carries no matched figure."""
    _require_archive()
    normal = hpc.build()
    real = hpc.matched_gas_rate_basis
    hpc.matched_gas_rate_basis = lambda: {
        "status": "unavailable", "reason": "fixture: no qualifying statement",
        "statement_selection": {"statement_date": None}}
    try:
        out = hpc.build()
    finally:
        hpc.matched_gas_rate_basis = real
    block = out["price_basis"]["matched_june2026_basis"]
    assert block == {"status": "unavailable", "reason": "fixture: no qualifying statement",
                     "keys": [], "gas_statement_selection": {"statement_date": None}}, block
    assert not [k for k in out if k.endswith("matched_june2026_basis")], sorted(out)
    assert out["payback"] == normal["payback"], "the published payback moved"
    assert out["gas_savings_annual_usd"] == normal["gas_savings_annual_usd"]
    nb = normal["price_basis"]["matched_june2026_basis"]
    assert nb["status"] == "available" and nb["single_rate_vintage"] is True, nb
    assert nb["quantity_basis"] == ("The matched case freezes prices and retains "
                                    "historical quantities and tier positions."), nb
    assert nb["gas_statement_selection"]["matched_by"] == "service_period_contains_rate_date", nb
    assert nb["gas_statement_selection"]["statement_date"] in nb["gas"], nb
    return "an unavailable matched basis leaves the published result intact and adds no figure"


@case
def case_rate_override_reprices_the_same_therms_at_one_vintage():
    """Hand calculation. Printed rates give 30 x (1.8 + 0.5 + 0.0) +
    20 x (2.3 + 0.5 + 0.0) = 69.00 + 56.00 = 125.00. The override keeps the
    30 / 20 tier split and changes only the prices:
        30 x (2.0 + 0.27 + 0.15) + 20 x (2.4 + 0.27 + 0.15)
        = 30 x 2.42 + 20 x 2.82 = 72.60 + 56.40 = 129.00"""
    periods, detail, iso = _january_tier_fixture()
    with _GasFixture(periods, detail):
        pub_rows, pub_total, _, pub_days = hpc.gas_savings_by_period(iso)
        rows, total, _, days = hpc.gas_savings_by_period(iso, rate_override=_MATCHED_RATES)
    assert pub_total == 125.0, pub_total
    assert total == 129.0, total
    assert rows[0]["heating_therms_attributed"] == pub_rows[0]["heating_therms_attributed"] == 50.0
    assert days == pub_days, "a rate override changed the attributed therms"
    assert rows[0]["realized_rate_usd_per_therm"] == 2.58, rows[0]  # 129.00 / 50
    return "the override re-prices the 30/20 tier split to $129.00 and leaves the therms alone"


@case
def case_matched_basis_paybacks_show_a_sign_change_by_hand():
    """Gas saving 100.00 on the matched basis.
    'thin': electric 120.00, published net +5.00 -> matched net -20.00:
            no payback, change -25.00, sign changes.
    'wide': electric 60.00, published net +65.00 -> matched net +40.00:
            1000 / 40 = 25.0 yr standalone, 400 / 40 = 10.0 yr marginal,
            change -25.00, sign does not change."""
    published = {
        "thin": {"annual_electric_cost_increase_usd": 120.0, "annual_net_savings_usd": 5.0},
        "wide": {"annual_electric_cost_increase_usd": 60.0, "annual_net_savings_usd": 65.0},
    }
    got = hpc.matched_basis_paybacks(published, 100.0, 1000, 400, (0.05,), 10)
    thin, wide = got["thin"], got["wide"]
    assert thin["annual_net_savings_usd"] == -20.0, thin
    assert thin["standalone"]["payback_years"] is None, thin
    assert thin["marginal_over_ac_replacement"]["payback_years"] is None, thin
    assert thin["net_savings_sign_changes_vs_published_basis"] is True, thin
    assert thin["net_savings_change_vs_published_basis_usd"] == -25.0, thin
    assert wide["annual_net_savings_usd"] == 40.0, wide
    assert wide["standalone"]["payback_years"] == 25.0, wide
    assert wide["marginal_over_ac_replacement"]["payback_years"] == 10.0, wide
    assert wide["net_savings_sign_changes_vs_published_basis"] is False, wide
    assert wide["published_basis_annual_net_savings_usd"] == 65.0, wide
    return "matched-basis paybacks, deltas and the sign flag match the hand calculation"


@case
def case_real_archive_matched_basis_sits_beside_the_published_result():
    """The matched rates must equal the 2026-06-30 rows of the committed CSV,
    read here with the csv module, and every label must name both fuels."""
    _require_archive()
    import csv
    last = {}
    with open(hpc.GAS_DETAIL_CSV, newline="") as fh:
        for row in csv.DictReader(fh):
            if row["statement_date"] == "2026-06-30":
                prev = last.get(row["charge_type"])
                if prev is None or int(row["segment"]) > int(prev["segment"]):
                    last[row["charge_type"]] = row
    expected = {"baseline_rate": float(last["gas_service"]["baseline_rate"]),
                "nonbaseline_rate": float(last["gas_service"]["nonbaseline_rate"]),
                "energy_rate": float(last["gas_energy"]["energy_rate"]),
                "other_fees_rate": float(last["other_fees"]["other_fees_rate"])}
    out = hpc.build()
    basis = out["price_basis"]
    assert basis["matched_june2026_basis"]["gas_rates_usd_per_therm"] == expected, basis
    assert basis["published_result"]["single_rate_vintage"] is False
    assert basis["matched_june2026_basis"]["single_rate_vintage"] is True
    for label in basis.values():
        assert label["electricity"] and label["gas"], label
    gas = out["gas_savings_annual_usd_matched_june2026_basis"]
    for cop_key, pub in out["payback"].items():
        m = out["payback_matched_june2026_basis"][cop_key]
        assert m["annual_electric_cost_increase_usd"] == pub["annual_electric_cost_increase_usd"]
        assert abs(m["annual_net_savings_usd"]
                   - (gas - pub["annual_electric_cost_increase_usd"])) < 0.006, (cop_key, m)
        assert m["published_basis_annual_net_savings_usd"] == pub["annual_net_savings_usd"]
    return (f"matched gas ${gas}/yr beside published ${out['gas_savings_annual_usd']}/yr; "
            "rates equal the committed 2026-06-30 rows")


# ---------------------------------------------------------------------------
# Archive-gated: the real measured year
# ---------------------------------------------------------------------------
@case
def case_real_archive_baseline_bill_matches_the_canonical_figure():
    """The real household's baseline electric bill, computed inside this
    script via BR.load() + R.bill_nem(), must match the SAME $4,901.38
    fixed-window model baseline as rates.bill_nem. This is a regression
    check on the model result, not an independent utility-bill reconciliation."""
    _require_archive()
    out = hpc.build()
    assert out["applicable"], out
    assert abs(out["baseline_electric_bill_usd"] - 4901.38) < 0.01, out["baseline_electric_bill_usd"]
    return f"real baseline bill {out['baseline_electric_bill_usd']} matches the canonical $4,901.38"


@case
def case_real_archive_two_isolation_methods_agree_within_ten_percent():
    _require_archive()
    out = hpc.build()
    disagreement = out["isolation"]["cross_check"]["floor_disagreement_pct"]
    assert disagreement < 10, disagreement
    return f"summer-baseline and HDD-regression floors agree within {disagreement}%"


@case
def case_real_archive_electric_load_and_gas_savings_use_the_same_reconciled_therms():
    """Codex review, issue #1, pass 3 (P1): the raw HDD-regression annual
    estimate (isolation.annual_heating_therms) is unconstrained, but not all
    of it can be attributed to a specific billed period once each period's
    own non-heating floor is reserved -- sizing the heat pump's electric
    load on the raw (larger) figure while crediting gas savings on the
    capped (smaller) figure would silently model and pay for two different
    amounts of heat. build() must size the electric load on the SAME
    reconciled total it credits as gas savings, not the raw regression
    figure."""
    _require_archive()
    out = hpc.build()
    raw = out["isolation"]["annual_heating_therms"]
    reconciled = out["reconciled_heating_therms_yr"]
    # on this household's own real data, capping actually binds -- a fixture
    # where raw == reconciled would let this test pass without proving the
    # reconciliation logic does anything
    assert reconciled < raw, (reconciled, raw, "capping does not appear to "
        "bind on this archive -- this test needs a case where it does")
    for cop_key, cop in hpc.COP_SCENARIOS.items():
        expected_kwh = reconciled * hpc.KWH_PER_THERM * hpc.FURNACE_AFUE / cop
        actual_kwh = out["electric_cost_by_scenario"][cop_key]["uniform"]["added_kwh"]
        assert abs(actual_kwh - expected_kwh) < 1, (cop_key, actual_kwh, expected_kwh)
        raw_kwh = raw * hpc.KWH_PER_THERM * hpc.FURNACE_AFUE / cop
        assert abs(actual_kwh - raw_kwh) > 1, (cop_key, "electric load must NOT "
            "still be sized on the raw unreconciled figure")
    return (f"electric load is sized on the reconciled {reconciled} therms/yr, "
           f"not the raw {raw} therms/yr regression estimate")


@case
def case_real_archive_regenerates_byte_identically():
    _require_archive()
    committed = pathlib.Path(hpc.DATA) / "heat_pump_conversion.json"
    if not committed.exists():
        raise SkipCase("no committed data/heat_pump_conversion.json to compare against yet")
    before = committed.read_text()
    hpc.main()
    after = committed.read_text()
    assert before == after, "regeneration is not byte-identical"
    return "data/heat_pump_conversion.json regenerates byte-identically from the real archive"


def run():
    passed = failed = skipped = 0
    for fn in CASES:
        try:
            msg = fn()
            print(f"PASS  {fn.__name__}: {msg}")
            passed += 1
        except SkipCase as e:
            print(f"SKIP  {fn.__name__}: {e}")
            skipped += 1
        except suite_runner.CASE_FAILURES as e:  # noqa: BLE001
            suite_runner.report_case_failure(fn, e)
            failed += 1
    print(f"\n{passed}/{len(CASES)} passed, {skipped} skipped, {failed} failed")
    return failed == 0


@case
def case_artifact_strings_carry_no_process_narrative():
    """Every key and string in data/heat_pump_conversion.json states a current fact. None refers
    to an issue, a pull request, a review, an acceptance criterion, an earlier
    version of the work, or a named LLM tool."""
    import csv as _csv
    import json as _json
    import re as _re
    from pathlib import Path as _Path
    here = _Path(__file__).resolve().parent
    path = next((p / "data" / "heat_pump_conversion.json" for p in (here, *here.parents)
                 if (p / "data" / "heat_pump_conversion.json").exists()), None)
    assert path is not None, "data/heat_pump_conversion.json not found above this test file"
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


if __name__ == "__main__":
    sys.exit(0 if run() else 1)
