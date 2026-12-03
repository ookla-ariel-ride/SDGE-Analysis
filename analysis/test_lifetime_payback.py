#!/usr/bin/env python3
"""Guard suite for lifetime_payback.py -- run derive_blended() END TO END on a
synthetic house.

lifetime_payback.py sits in NEEDS_PRIVATE_ARCHIVE (test_scripts_runnable.py):
CI has no usage.csv/samA.csv/samB.csv, so before this file existed
derive_blended() -- the energy-balance production derivation and the two full
NEM billing runs it depends on -- ran only on the machine holding the private
archive (issue #44). The case below runs the real script end to end (as a
subprocess, since importing the module requires a private/household.yaml at
import time) against a small, fully hand-computable synthetic house.

Design: the first case confines all import to the two windows where the OLD
and NEW TOU structures agree (0-6 "sop", 16-21 "on"), so blended_old and
blended_new are expected to come out equal there; it covers the shared
production/netting/energy-balance machinery. The second case puts all import
at 08:00-12:00, where the three structures (old, old without the March/April
weekday midday window, current) disagree by day type and month, and checks
each blended value against day counts written out by hand. The third case
reads _per_old's period for hand-picked hours, months and day types.

SkipCase matches test_parse_bills.py's typed-exception convention (issue #44
AC4); there is no skip path in this file since the fixture is fully synthetic.
"""
import datetime as dt
import json
import pathlib
import shutil
import subprocess
import sys
import tempfile

ANALYSIS = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(ANALYSIS))
import suite_runner  # noqa: E402
import rates as R


class SkipCase(Exception):
    pass


WINDOW_END = dt.date(2026, 7, 24)
WINDOW_START = WINDOW_END - dt.timedelta(days=365)

C_SOP = 1.0   # kWh per 15-min slot, hours [0, 6)  -- always "sop", both structures
C_ON = 1.0    # kWh per 15-min slot, hours [16, 21) -- always "on", both structures


def _season(month):
    return "S" if month in R.SUMMER_MONTHS else "W"


def _shape(h):
    if h < 6.0:
        return C_SOP
    if 16.0 <= h < 21.0:
        return C_ON
    return 0.0


def _write_meter_csv(path, shape=None):
    shape = shape or _shape
    head = ["Name,SYNTHETIC FIXTURE", "Address,SYNTHETIC", "Account Number,000000000",
            "Disclaimer,synthetic test fixture - no real data", "Title,CSV Export Electric Meter(s)",
            "Resource,Electric", "Meter Number,09999999", "Interval UOM,Minute(s)",
            f"Reading Start,{WINDOW_START.month}/{WINDOW_START.day}/{WINDOW_START.year} 00:00",
            f"Reading End,{WINDOW_END.month}/{WINDOW_END.day}/{WINDOW_END.year} 23:45",
            "Total Duration,365 Days", "Total Usage,0", "UOM,kWh",
            "Meter Number,Date,Start Time,Duration,Consumption,Generation,Net"]
    rows = []
    d = WINDOW_START
    while d < WINDOW_END:
        for h in R.expected_day_hours(d):
            imp = shape(h)
            hh, mm = int(h), int(round((h % 1) * 60))
            ampm = "AM" if hh < 12 else "PM"
            hh12 = hh % 12 or 12
            rows.append(f'"09999999","{d.month}/{d.day}/{d.year}",'
                        f'"{hh12}:{mm:02d} {ampm}","15",'
                        f'"{imp:.6f}","0.000000","{imp:.6f}"')
        d += dt.timedelta(days=1)
    path.write_text("\n".join(head + rows) + "\n")


def _write_flat_sam_double(usage_hourly_by_hour, path, year):
    """One flat-shaped 8760-row SAM export: 2x the corresponding meter import
    at every hour of the fixture's daily cycle (0 outside the window's own
    year isn't needed here -- SAM covers the WHOLE calendar year, and only
    the [WINDOW_START, WINDOW_END) slice is read, so hours outside the window
    but inside this calendar year get the same repeating daily shape; it is
    never read outside the window)."""
    n = 8784 if (year % 4 == 0 and (year % 100 or year % 400 == 0)) else 8760
    base = dt.datetime(year, 1, 1)
    vals = []
    for i in range(n):
        ts = base + dt.timedelta(hours=i)
        hourly_imp = usage_hourly_by_hour(ts.hour)
        vals.append(2.0 * hourly_imp)
    path.write_text("kWh\n" + "".join(f"{v:.6f}\n" for v in vals))


def _hourly_import(hour):
    """Hourly (4-slot) import total for a given clock hour, matching _shape."""
    return sum(_shape(hour + q * 0.25) for q in range(4))


SYNTH_HOUSEHOLD = """solar:
  install_invoice_usd: 20000
  install_paid_date: "2020-01-01"
household:
  pto_date: "2020-01-01"
"""


def _run_script(tmp, shape, household=SYNTH_HOUSEHOLD):
    (tmp / "analysis").mkdir()
    (tmp / "data").mkdir()
    (tmp / "private").mkdir()
    for name in ("lifetime_payback.py", "rates.py", "household.py"):
        shutil.copy(ANALYSIS / name, tmp / name)
        shutil.copy(ANALYSIS / name, tmp / "analysis" / name)
    (tmp / "private" / "household.yaml").write_text(household)
    _write_meter_csv(tmp / "usage.csv", shape)
    hourly = lambda hour: sum(shape(hour + q * 0.25) for q in range(4))
    _write_flat_sam_double(hourly, tmp / "samB.csv", 2025)
    _write_flat_sam_double(hourly, tmp / "samA.csv", 2026)
    r = subprocess.run([sys.executable, "lifetime_payback.py"], cwd=tmp,
                       capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, f"lifetime_payback.py failed: {r.stderr[-2000:]}"
    assert "derived from data" in r.stdout, r.stdout[-500:]
    return json.loads((tmp / "data" / "lifetime_payback.json").read_text()), r.stdout


# The eight tariff holidays inside the fixture window, written out by hand from
# research/rates-reference.md (not read from rates.holidays, which is the code
# under test here). 2026-07-04 is a Saturday: a weekend day either way.
HOLIDAYS_IN_WINDOW = {dt.date(2025, 9, 1), dt.date(2025, 11, 11), dt.date(2025, 11, 27),
                      dt.date(2025, 12, 25), dt.date(2026, 1, 1), dt.date(2026, 2, 16),
                      dt.date(2026, 5, 25), dt.date(2026, 7, 4)}
# Day counts for 2025-07-24 .. 2026-07-23, counted month by month on a calendar
# (Saturdays + Sundays per month, then weekday holidays added):
#   summer (Jun-Oct): 153 days. Weekend days: Jul 24-31 2025: 2, Aug: 10, Sep: 8,
#     Oct: 8, Jun 2026: 8, Jul 1-23 2026: 6 = 42, plus Labor Day (Monday) = 43;
#     2026-07-04 is already a Saturday. Weekdays: 153 - 43 = 110.
#   winter (Nov-May): 212 days. Weekend days: Nov: 10, Dec: 8, Jan: 9, Feb: 8,
#     Mar: 9, Apr: 8, May: 10 = 62, plus Veterans Day, Thanksgiving, Christmas,
#     New Year's, Presidents' Day and Memorial Day (all weekdays) = 68.
#     Weekdays: 212 - 68 = 144.
#   March + April 2026 weekdays: (31 - 9) + (30 - 8) = 44 of the 144.
HAND_DAYS = {"S_weekday": 110, "S_offpeak": 43, "W_weekday": 144, "W_offpeak": 68,
             "W_weekday_mar_apr": 44}


def _midday_shape(h):
    return 1.0 if 8.0 <= h < 12.0 else 0.0     # 1 kWh per slot, 16 kWh a day


BIG_INVOICE_HOUSEHOLD = SYNTH_HOUSEHOLD.replace("20000", "10000000")


def case_old_structure_uses_weekend_and_holiday_windows():
    counted = {k: 0 for k in HAND_DAYS}
    d = WINDOW_START
    while d < WINDOW_END:
        off = d.weekday() >= 5 or d in HOLIDAYS_IN_WINDOW
        counted[f"{_season(d.month)}_{'offpeak' if off else 'weekday'}"] += 1
        if not off and d.month in (3, 4):
            counted["W_weekday_mar_apr"] += 1
        d += dt.timedelta(days=1)
    assert counted == HAND_DAYS, (counted, HAND_DAYS)

    with tempfile.TemporaryDirectory() as td:
        out, stdout = _run_script(pathlib.Path(td), _midday_shape, BIG_INVOICE_HOUSEHOLD)

    e = R.energy
    D = HAND_DAYS
    total = 16.0 * 365
    weekend = 16.0 * (D["S_offpeak"] * e("S", "sop") + D["W_offpeak"] * e("W", "sop"))
    wd_other = D["W_weekday"] - D["W_weekday_mar_apr"]
    # old structure: weekday 08-12 is off-peak, except 10-12 in March and April
    old = (weekend + 16.0 * (D["S_weekday"] * e("S", "off") + wd_other * e("W", "off"))
           + D["W_weekday_mar_apr"] * (8.0 * e("W", "off") + 8.0 * e("W", "sop")))
    # old structure without the March/April midday window: every weekday off-peak
    alt = weekend + 16.0 * (D["S_weekday"] * e("S", "off") + D["W_weekday"] * e("W", "off"))
    # current structure: weekday 08-10 off-peak, 10-12 super-off-peak
    new = (weekend + D["S_weekday"] * 8.0 * (e("S", "off") + e("S", "sop"))
           + D["W_weekday"] * 8.0 * (e("W", "off") + e("W", "sop")))
    # the rule this case exists to reject: no weekend or holiday window at all
    no_weekend = (16.0 * ((D["S_weekday"] + D["S_offpeak"]) * e("S", "off")
                          + (wd_other + D["W_offpeak"]) * e("W", "off"))
                  + D["W_weekday_mar_apr"] * (8.0 * e("W", "off") + 8.0 * e("W", "sop")))
    exp = {k: v / total + R.NBC for k, v in
           (("old", old), ("alt", alt), ("new", new), ("no_weekend", no_weekend))}
    assert abs(exp["no_weekend"] - exp["old"]) > 0.005, exp   # the fixture discriminates
    assert abs(exp["alt"] - exp["old"]) > 0.001, exp

    sens = out["sensitivity_without_march_april_midday"]
    assert out["annual_production_kwh"] == round(total), out
    assert abs(out["blended_old_tou"] - exp["old"]) < 0.0002, (out, exp)
    assert abs(sens["blended_old_tou"] - exp["alt"]) < 0.0002, (sens, exp)
    assert abs(out["blended_new_tou"] - exp["new"]) < 0.0002, (out, exp)

    # A target the table never reaches states that, with the shortfall, for both
    # targets and in the sensitivity: never a missing key that reads as a date.
    last = out["years"][-1]["cumulative_usd"]
    assert out["data_through"] == "2026-07-23", out
    for name, target in (("gross", 10000000), ("net_itc", 7000000)):
        got = out["crossover"][name]
        assert got == {"reached": False, "target_usd": target, "cumulative_usd": last,
                       "shortfall_usd": target - last,
                       "data_through": "2026-07-23"}, got
        assert sens["crossover"][name]["reached"] is False, sens
    assert "gross $10,000,000 not reached by 2026-07-23" in stdout, stdout[-600:]
    return ("the pre-2026 structure prices weekend and holiday 08:00-12:00 import as "
            "super-off-peak, the blended values match hand day counts under all three "
            "structures, and an unreached cost target is stated as unreached")


PER_OLD_PROBE = """
import lifetime_payback as lp
rows = [(5, 1, False), (6, 1, False), (13, 1, False), (13, 3, False), (9, 4, False),
        (14, 4, False), (6, 1, True), (13, 7, True), (14, 7, True), (16, 7, True),
        (20, 3, False), (21, 3, True), (13, 3, True)]
print(" ".join(lp._per_old(*r) for r in rows))
print(" ".join(lp._per_old(h, m, o, False) for h, m, o in rows))
"""


def case_per_old_truth_table():
    with tempfile.TemporaryDirectory() as td:
        tmp = pathlib.Path(td)
        (tmp / "private").mkdir()
        (tmp / "analysis").mkdir()
        (tmp / "data").mkdir()
        for name in ("lifetime_payback.py", "rates.py", "household.py"):
            shutil.copy(ANALYSIS / name, tmp / name)
            shutil.copy(ANALYSIS / name, tmp / "analysis" / name)
        (tmp / "private" / "household.yaml").write_text(SYNTH_HOUSEHOLD)
        r = subprocess.run([sys.executable, "-c", PER_OLD_PROBE], cwd=tmp,
                           capture_output=True, text=True, timeout=120)
        assert r.returncode == 0, r.stderr[-1500:]
    with_window, without_window = r.stdout.strip().splitlines()
    # weekday: sop before 06:00, off after, 10-14 sop only in March/April;
    # weekend or holiday: sop until 14:00; on-peak 16-21 on every day
    assert with_window.split() == ["sop", "off", "off", "sop", "off", "off", "sop",
                                   "sop", "off", "on", "on", "off", "sop"], with_window
    assert without_window.split() == ["sop", "off", "off", "off", "off", "off", "sop",
                                      "sop", "off", "on", "on", "off", "sop"], without_window
    return ("_per_old gives weekends and holidays super-off-peak until 14:00 and "
            "weekdays until 06:00, with the March/April midday window switchable")


def case_derive_blended_matches_hand_computation():
    n_summer = sum(1 for i in range((WINDOW_END - WINDOW_START).days)
                   if _season((WINDOW_START + dt.timedelta(days=i)).month) == "S")
    n_winter = (WINDOW_END - WINDOW_START).days - n_summer
    assert n_summer == 153 and n_winter == 212, (n_summer, n_winter)

    with tempfile.TemporaryDirectory() as td:
        out, _ = _run_script(pathlib.Path(td), _shape)

    # ---- hand computation, using rates.py's OWN canonical energy() as the --
    # ---- single source of truth for $/kWh (not re-declared here) ----------
    imp_sop_S, imp_sop_W = n_summer * 24 * C_SOP, n_winter * 24 * C_SOP
    imp_on_S, imp_on_W = n_summer * 20 * C_ON, n_winter * 20 * C_ON
    total_imp = imp_sop_S + imp_sop_W + imp_on_S + imp_on_W
    bill_var = (imp_sop_S * R.energy("S", "sop") + imp_sop_W * R.energy("W", "sop")
               + imp_on_S * R.energy("S", "on") + imp_on_W * R.energy("W", "on")
               + total_imp * R.NBC)
    bsc_total = 365 * R.BSC
    bill_df = bsc_total + bill_var             # actual (with-solar) bill
    bill_L = bsc_total + 2 * bill_var           # no-solar counterfactual (2x import)
    exp_production = total_imp                  # load(=2x imp) - imp + 0 = imp
    exp_blended = bill_var / exp_production      # (bill_L - bill_df) / production

    assert abs(out["annual_production_kwh"] - round(exp_production)) <= 1, out
    assert abs(out["nosolar_bill_usd"] - round(bill_L)) <= 1, out
    # both structures agree everywhere this fixture puts import, by design
    assert abs(out["blended_old_tou"] - round(exp_blended, 4)) < 0.0015, out
    assert abs(out["blended_new_tou"] - round(exp_blended, 4)) < 0.0015, out
    assert out["invoice_usd"] == 20000, out
    # $20,000 and its $14,000 net-of-credit target are both crossed inside the
    # table: each crossing names the first year whose cumulative value reaches it.
    for name, target in (("gross", 20000), ("net_itc", 14000)):
        got = out["crossover"][name]
        first = next(y for y in out["years"] if y["cumulative_usd"] >= target)
        assert got["reached"] is True and got["target_usd"] == target, got
        assert got["year"] == first["year"], (got, first)
        assert 0 < got["fraction_through_year"] <= 1, got
    assert json.dumps(out), "lifetime_payback.json is not JSON-serializable"
    return ("lifetime_payback.py's derive_blended() runs end to end on a "
            "synthetic house and its production/netting/blended-rate figures "
            "match the hand computation against rates.py's own energy()")


CASES = [case_derive_blended_matches_hand_computation,
         case_old_structure_uses_weekend_and_holiday_windows,
         case_per_old_truth_table]


def main():
    ran = skipped = failures = 0
    for case in CASES:
        try:
            msg = case()
            print(f"PASS  {msg}")
            ran += 1
        except SkipCase as e:
            print(f"SKIP  {case.__name__} ({e})")
            skipped += 1
        except suite_runner.CASE_FAILURES as e:  # noqa: BLE001
            suite_runner.report_case_failure(case, e)
            failures += 1
    tail = f", {skipped} skipped" if skipped else ""
    print(f"\n{ran}/{len(CASES)} passed{tail}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
