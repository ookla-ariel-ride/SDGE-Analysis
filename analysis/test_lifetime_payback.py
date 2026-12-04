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
reads _per_old's period for hand-picked hours, months and day types. The
dated-change cases check that production is valued by the TOU structure in
force on its own day: hand-computed tables on either side of the change date,
a table where the dated split decides whether the cost is recovered, the
refusal to split a year the daily series does not cover, and the change date
against the audit that confirms it.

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


# The script's production table holds 9,893 kWh for 2026-01-01 .. 2026-07-23.
# Days in that span, counted by month: 31 + 28 + 31 + 30 + 31 + 30 + 23 = 204,
# of which 31 + 28 = 59 fall before 2026-03-01 and 145 on or after it.
PROD_2026_KWH = 9893
DAYS_2026, DAYS_2026_BEFORE_CHANGE = 204, 59


def _write_daily_production(path, drop=None):
    """Flat synthetic daily production over the fixture window: every 2026 day
    carries 9893/204 kWh, so the 2026 days sum to the script's table entry. The
    2025 days cover only the back half of that year, as a rolling export does."""
    rows, d = ["date,generated_kwh"], WINDOW_START
    while d < WINDOW_END:
        if d != drop:
            rows.append(f"{d.isoformat()},{PROD_2026_KWH / DAYS_2026:.6f}")
        d += dt.timedelta(days=1)
    path.write_text("\n".join(rows) + "\n")


# A bill-audit summary written by hand: the changeover statement ties three days,
# and every audited statement reproduces. 2026-02-28 is a Saturday, 2026-03-01 a
# Sunday, 2026-03-02 a Monday.
SYNTH_AUDIT = {
    "midday_sop_changeover": {
        "configured": "2026-03-01",
        "indistinguishable_days": ["2026-02-28", "2026-03-01", "2026-03-02"]},
    "rules": {"as_billed": {"buckets_failing": 0}},
    "coverage": {"audited": ["1/28/26 - 2/26/26", "2/27/26 - 3/27/26",
                             "3/28/26 - 4/28/26", "4/29/26 - 5/28/26"]},
}


def _stage(tmp, household=SYNTH_HOUSEHOLD):
    (tmp / "analysis").mkdir()
    (tmp / "data").mkdir()
    (tmp / "private").mkdir()
    for name in ("lifetime_payback.py", "rates.py", "household.py",
                 "model_window.py"):
        shutil.copy(ANALYSIS / name, tmp / name)
        shutil.copy(ANALYSIS / name, tmp / "analysis" / name)
    (tmp / "private" / "household.yaml").write_text(household)
    (tmp / "data" / "tou_audit_summary.json").write_text(json.dumps(SYNTH_AUDIT))
    (tmp / "data" / "cleaning_study_daily.csv").write_text(
        "date,generated_kwh\n20240701,40.0\n20240702,40.0\n")


def _probe(code):
    """Run `code` against the real module in a staged synthetic household."""
    with tempfile.TemporaryDirectory() as td:
        tmp = pathlib.Path(td)
        _stage(tmp)
        r = subprocess.run([sys.executable, "-c", code], cwd=tmp,
                           capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr[-1500:]
    return r.stdout


def _run_script(tmp, shape, household=SYNTH_HOUSEHOLD):
    _stage(tmp, household)
    _write_daily_production(tmp / "data" / "pvoutput_daily.csv")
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
                       "shortfall_usd": target - last, "margin_usd": last - target,
                       "data_through": "2026-07-23"}, got
        assert sens["crossover"][name]["reached"] is False, sens
    assert "gross $10,000,000 not reached by 2026-07-23" in stdout, stdout[-600:]

    # 2026 is valued by day: 59 of its 204 flat days at the old-structure value,
    # 145 at the current one (RATE_IDX[2026] / RATE_IDX[2026] = 1). The blended
    # values are read back at 4 decimals, so the hand value holds within $1.
    per_day = PROD_2026_KWH / DAYS_2026
    days_from = DAYS_2026 - DAYS_2026_BEFORE_CHANGE
    for label, block, old_blend in (("main", out, out["blended_old_tou"]),
                                    ("sensitivity", sens, sens["blended_old_tou"])):
        hand = per_day * (DAYS_2026_BEFORE_CHANGE * old_blend
                          + days_from * out["blended_new_tou"])
        year_level = PROD_2026_KWH * out["blended_new_tou"]
        assert hand - year_level > 5, (label, hand, year_level)   # discriminates
        if label == "main":
            got_value = out["years"][-1]["value_usd"]
        else:
            # the sensitivity publishes its cumulative total; the years before
            # 2026 scale with the old-structure value alone
            before = sum(y["value_usd"] for y in out["years"][:-1])
            got_value = (sens["cumulative_usd"]
                         - before * sens["blended_old_tou"] / out["blended_old_tou"])
        tolerance = 1.5 if label == "main" else 0.002 * sens["cumulative_usd"]
        assert abs(got_value - hand) <= tolerance, (label, got_value, hand)
    assert {k: v for k, v in out["tou_change"].items()
            if k != "unseparated_dates"} == {
        "date": "2026-03-01",
        "evidence": "data/tou_audit_summary.json midday_sop_changeover.configured",
        "dated_production": "data/pvoutput_daily.csv", "year": 2026,
        "production_before_kwh": round(per_day * DAYS_2026_BEFORE_CHANGE),
        "production_from_kwh": round(per_day * days_from)}, out["tou_change"]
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
    with_window, without_window = _probe(PER_OLD_PROBE).strip().splitlines()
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
        assert got["margin_usd"] == out["years"][-1]["cumulative_usd"] - target, got
        assert got["cumulative_usd"] == out["years"][-1]["cumulative_usd"], got
        # the fixture's daily series starts in mid-2025, so only a 2026 crossing
        # can carry a calendar day
        assert (got["date"] is not None) == (got["year"] == 2026), got
    assert json.dumps(out), "lifetime_payback.json is not JSON-serializable"
    # the staged audit ties 2026-02-28..03-02; the main scenario's earlier windows
    # match the current ones through April, and 2026-05-01 is a Friday
    assert out["tou_change"]["unseparated_dates"]["main"] == {
        "earliest": "2026-02-28", "latest": "2026-05-01"}, out["tou_change"]
    assert out["tou_change"]["unseparated_dates"]["without_march_april_midday"] == {
        "earliest": "2026-02-28", "latest": "2026-03-02"}, out["tou_change"]
    for key, block in (("main", out["crossover"]),
                       ("without_march_april_midday",
                        out["sensitivity_without_march_april_midday"]["crossover"])):
        roles = {c["role"]: c for c in out["change_date_cases"][key]}
        assert sorted(roles) == ["configured", "earliest", "latest"], roles
        assert roles["configured"]["gross"] == block["gross"], (key, roles)
    assert out["gross_recovery"]["cases_compared"] == 6, out["gross_recovery"]
    assert "nearest dollar" in out["rounding"], out
    return ("lifetime_payback.py's derive_blended() runs end to end on a "
            "synthetic house and its production/netting/blended-rate figures "
            "match the hand computation against rates.py's own energy()")


DATED_BLEND_PROBE = """
import datetime as dt, json
import lifetime_payback as lp
D = dt.date
print(json.dumps([lp.blend_for(D(2026, 2, 28), 0.5, 0.25),
                  lp.blend_for(D(2026, 3, 1), 0.5, 0.25),
                  lp.blend_for(D(2025, 12, 31), 0.5, 0.25),
                  lp.blend_for(D(2026, 7, 23), 0.5, 0.25)]))
dated = {D(2026, 1, 1) + dt.timedelta(days=i): 0.0 for i in range(60)}
dated[D(2026, 2, 28)] = 10.0
dated[D(2026, 3, 1)] = 20.0
print(json.dumps(lp.cumulative_table(0.5, 0.25, 2026, "2026-03-01", dated,
                                     prod={2026: 30}, rate_idx={2026: 7},
                                     invoice=1000.0)))
"""


def case_production_is_valued_by_the_structure_in_force_on_its_day():
    blends, table = (json.loads(line) for line in
                     _probe(DATED_BLEND_PROBE).strip().splitlines())
    # old blend up to and including 2026-02-28, new blend from 2026-03-01
    assert blends == [0.5, 0.25, 0.5, 0.25], blends
    years, crossover = table
    # 10 kWh on 2026-02-28 at 0.50 + 20 kWh on 2026-03-01 at 0.25 = $10; a
    # year-level switch would give 30 x 0.25 = $7.50 (rounds to 8)
    assert years == [{"year": 2026, "production_kwh": 30, "value_usd": 10,
                      "cumulative_usd": 10}], years
    assert crossover["gross"] == {"reached": False, "target_usd": 1000,
                                  "cumulative_usd": 10, "shortfall_usd": 990,
                                  "margin_usd": -990,
                                  "data_through": "2026-03-01"}, crossover
    assert crossover["net_itc"]["margin_usd"] == 10 - 700, crossover
    return ("production on 2026-02-28 takes the old-structure value and production "
            "on 2026-03-01 the current one, in the blend and in the year's value")


SPLIT_DECIDES_PROBE = """
import datetime as dt, json
import lifetime_payback as lp
D = dt.date
dated = {D(2026, 1, 1) + dt.timedelta(days=i): 5.0 for i in range(61)}
kw = dict(prod={2025: 1000, 2026: 305}, rate_idx={2025: 10, 2026: 10}, invoice=501.0)
print(json.dumps(lp.cumulative_table(0.40, 0.20, 2026, "2026-03-02", dated, **kw)))
print(json.dumps(lp.cumulative_table(0.40, 0.20, 2026, "2026-03-02", dated,
                                     change_date=D(2026, 1, 1), **kw)))
for label, series in (("gap", {d: k for d, k in dated.items() if d != D(2026, 2, 10)}),
                      ("sum", {d: k + 1.0 for d, k in dated.items()})):
    try:
        lp.cumulative_table(0.40, 0.20, 2026, "2026-03-02", series, **kw)
        print(json.dumps([label, "accepted"]))
    except SystemExit as e:
        print(json.dumps([label, str(e)]))
"""


def case_dated_split_decides_whether_the_cost_is_recovered():
    lines = [json.loads(line) for line in _probe(SPLIT_DECIDES_PROBE).strip().splitlines()]
    (years, crossover), (flat_years, flat_crossover), gap, bad_sum = lines
    # 2025: 1,000 kWh x 0.40 = $400, no daily series. 2026: 61 days of 5 kWh from
    # January 1 = 305 kWh; 59 days fall before 2026-03-01 (295 kWh x 0.40 = $118)
    # and 2 on or after it (10 kWh x 0.20 = $2), so $120 and a $520 total against
    # a $501 cost: recovered, $19 above. Each day before the change adds $2, so
    # the $101 still owed after 2025 is reached on the 51st day, 2026-02-20, when
    # 255 of the year's 305 kWh are produced (0.84).
    assert [y["value_usd"] for y in years] == [400, 120], years
    assert crossover["gross"] == {
        "reached": True, "target_usd": 501, "year": 2026,
        "fraction_through_year": 0.84, "date": "2026-02-20",
        "date_basis": ("first day on which cumulative value reaches the target, "
                       "from daily production in data/pvoutput_daily.csv"),
        "cumulative_usd": 520, "margin_usd": 19,
        "data_through": "2026-03-02"}, crossover
    # net of the 30% credit: $350.70, crossed 350.7 / 400 = 0.88 of the way
    # through 2025's production. 2025 has no daily series, so no date.
    net = crossover["net_itc"]
    assert (net["reached"], net["year"], net["fraction_through_year"], net["date"],
            net["margin_usd"]) == (True, 2025, 0.88, None, 520 - 351), net
    assert net["date_basis"] == (
        "not determined: the committed daily production does not cover 2025 from "
        "January 1, so cumulative value cannot be followed to a calendar day; no "
        "day of 2025 is dated"), net
    assert net["date_bounds"] is None, net
    # the same table with every 2026 day on the current structure:
    # 305 x 0.20 = $61, a $461 total, $40 short of the same cost
    assert [y["value_usd"] for y in flat_years] == [400, 61], flat_years
    assert flat_crossover["gross"] == {
        "reached": False, "target_usd": 501, "cumulative_usd": 461,
        "shortfall_usd": 40, "margin_usd": -40,
        "data_through": "2026-03-02"}, flat_crossover
    # a year that contains the change date is never split from an annual total,
    # and a daily series that disagrees with the annual entry is refused
    assert gap[0] == "gap" and "cannot be split" in gap[1], gap
    assert bad_sum[0] == "sum" and "sums to 366.0 kWh" in bad_sum[1], bad_sum
    return ("a hand-computed table is recovered ($19 above cost, on 2026-02-20) "
            "only because its 2026 production is split at the change date, and a "
            "daily series with a gap or a wrong total is refused")


def case_generator_refuses_a_daily_series_with_a_missing_day():
    with tempfile.TemporaryDirectory() as td:
        tmp = pathlib.Path(td)
        _stage(tmp)
        _write_daily_production(tmp / "data" / "pvoutput_daily.csv",
                                drop=dt.date(2026, 2, 14))
        # no raw inputs staged: the fallback path must refuse too
        r = subprocess.run([sys.executable, "lifetime_payback.py"], cwd=tmp,
                           capture_output=True, text=True, timeout=120)
        written = (tmp / "data" / "lifetime_payback.json").exists()
        (tmp / "data" / "pvoutput_daily.csv").unlink()
        r2 = subprocess.run([sys.executable, "lifetime_payback.py"], cwd=tmp,
                            capture_output=True, text=True, timeout=120)
    assert r.returncode != 0 and "cannot be split" in r.stderr, (r.returncode, r.stderr[-500:])
    assert not written, "an artifact was written from an uncovered change year"
    assert r2.returncode != 0 and "not found" in r2.stderr, (r2.returncode, r2.stderr[-500:])
    return ("the generator exits without an artifact when the daily series misses "
            "a day of the change year or is absent")


UNSEPARATED_PROBE = """
import datetime as dt, json
import lifetime_payback as lp
D = dt.date
audit = json.loads(%r)
print(json.dumps([[str(d) for d in lp.unseparated_change_dates(audit, flag)]
                  for flag in (True, False)]))
dated = {D(2026, 1, 1) + dt.timedelta(days=i): 5.0 for i in range(130)}
kw = dict(prod={2025: 1000, 2026: 650}, rate_idx={2025: 10, 2026: 10}, invoice=560.0)
cases = lp.change_date_cases(0.40, 0.20, 2026, "2026-05-10", dated,
                             D(2026, 2, 28), D(2026, 5, 1), **kw)
print(json.dumps(cases))
print(json.dumps(lp.gross_recovery({"main": cases}, 10)))
for label, change in (("failing", {"rules": {"as_billed": {"buckets_failing": 1}}}),
                      ("uncovered", {"coverage": {"audited": ["2/27/26 - 3/27/26"]}})):
    try:
        lp.unseparated_change_dates(dict(audit, **change), True)
        print(json.dumps([label, "accepted"]))
    except SystemExit as e:
        print(json.dumps([label, str(e)]))
try:
    lp.change_date_cases(0.40, 0.20, 2026, "2026-05-10", dated,
                         D(2026, 3, 2), D(2026, 5, 1), **kw)
    print(json.dumps(["outside", "accepted"]))
except SystemExit as e:
    print(json.dumps(["outside", str(e)]))
"""


def case_window_identical_change_dates_are_both_stored_and_summarised():
    # Hand computation. 5 kWh a day for 130 days (2026-01-01 .. 2026-05-10 =
    # 31 + 28 + 31 + 30 + 10), $0.40/kWh before the change and $0.20 from it on;
    # 2025 is worth 1000 x 0.40 = $400, so $160 of 2026 value reaches the $560 cost.
    #   change 2026-02-28: 58 days x $2 = $116, then 72 days x $1 = $72 -> $588;
    #     the 44th $1 day from 02-28 is 2026-04-12 (1 + 31 + 12)
    #   change 2026-03-01: 59 x $2 = $118, then 71 x $1 -> $589; 42nd day = 04-11
    #   change 2026-05-01: 120 x $2 = $240, then 10 x $1 -> $650; 80th $2 day =
    #     2026-03-21 (31 + 28 + 21)
    lines = [json.loads(line) for line in
             _probe(UNSEPARATED_PROBE % json.dumps(SYNTH_AUDIT)).strip().splitlines()]
    (main_range, alt_range), cases, summary, failing, uncovered, outside = lines
    assert main_range == ["2026-02-28", "2026-05-01"], main_range
    assert alt_range == ["2026-02-28", "2026-03-02"], alt_range
    got = [(c["role"], c["change_date"], c["production_before_kwh"],
            c["gross"]["cumulative_usd"], c["gross"]["margin_usd"],
            c["gross"]["reached"], c["gross"]["date"]) for c in cases]
    assert got == [("earliest", "2026-02-28", 290, 588, 28, True, "2026-04-12"),
                   ("configured", "2026-03-01", 295, 589, 29, True, "2026-04-11"),
                   ("latest", "2026-05-01", 600, 650, 90, True, "2026-03-21")], got
    assert {k: summary[k] for k in (
        "cases_compared", "every_case_reaches_gross_cost", "margin_usd_min",
        "margin_usd_max", "crossing_date_earliest", "crossing_date_latest",
        "crossing_date_spread_days", "smallest_margin_is_thin",
        "recovery_date_established")} == {
        "cases_compared": 3, "every_case_reaches_gross_cost": True,
        "margin_usd_min": 28, "margin_usd_max": 90,
        "crossing_date_earliest": "2026-03-21", "crossing_date_latest": "2026-04-12",
        "crossing_date_spread_days": 22, "smallest_margin_is_thin": False,
        "recovery_date_established": False}, summary
    assert "within 1 day" in summary["rule"], summary
    # Neither refusal calls the range a bound: the function's own rule is that
    # the main scenario's last tied date is the last with identical interval
    # assignments, which no statement scores against a later date.
    assert failing[0] == "failing" and "do not support a range of change dates" in failing[1], failing
    assert uncovered[0] == "uncovered" and (
        "last change date with identical interval assignments is not determined"
        in uncovered[1]), uncovered
    for _, message in (failing, uncovered):
        assert "bound" not in message, message
    assert outside[0] == "outside" and "outside the range" in outside[1], outside
    return ("change dates 2026-02-28 and 2026-05-01 assign every interval alike "
            "under the March/April window, both are valued ($28 and $90 above "
            "cost, 22 days apart) and the summary reports no established date")


SUMMARY_PROBE = """
import json
import lifetime_payback as lp
def g(margin, date, reached=True):
    return {"gross": {"reached": reached, "target_usd": 1000, "margin_usd": margin,
                      "date": date, "data_through": "2026-07-23"}}
for cases, thin in (
        ({"a": [g(500, "2026-03-01"), g(510, "2026-03-02")], "b": [g(505, "2026-03-01")]}, 100),
        ({"a": [g(500, "2026-03-01"), g(50, "2026-03-02")]}, 100),
        ({"a": [g(500, "2026-03-01"), g(510, "2026-03-03")]}, 100),
        ({"a": [g(500, "2026-03-01"), g(-20, None, False)]}, 100)):
    print(json.dumps(lp.gross_recovery(cases, thin)))
"""


def case_recovery_date_is_established_only_when_stored_cases_agree():
    agree, thin, apart, short = (json.loads(line) for line in
                                 _probe(SUMMARY_PROBE).strip().splitlines())
    assert (agree["recovery_date_established"], agree["crossing_date_spread_days"],
            agree["margin_usd_min"], agree["margin_usd_max"], agree["cases_compared"],
            agree["smallest_margin_is_thin"]) == (True, 1, 500, 510, 3, False), agree
    assert (thin["recovery_date_established"], thin["smallest_margin_is_thin"],
            thin["every_case_reaches_gross_cost"]) == (False, True, True), thin
    assert (apart["recovery_date_established"],
            apart["crossing_date_spread_days"]) == (False, 2), apart
    assert (short["recovery_date_established"], short["every_case_reaches_gross_cost"],
            short["margin_usd_min"], short["crossing_date_latest"]) == (
        False, False, -20, "2026-03-01"), short
    return ("three cases one day apart with $500 or more of margin establish a "
            "date; a $50 margin, a two-day spread or an unreached case does not")


BOUNDS_PROBE = """
import datetime as dt, json
import lifetime_payback as lp
D = dt.date
dated = {D(2024, 7, 1) + dt.timedelta(days=i): 40.0 for i in range(10)}
end = D(2024, 12, 31)
print(json.dumps([lp.crossing_date_bounds(dated, 2024, end, 1000, 700.0),
                  lp.crossing_date_bounds(dated, 2024, end, 1000, 250.0),
                  lp.crossing_date_bounds(dated, 2023, D(2023, 12, 31), 1000, 250.0)]))
print(json.dumps(lp.cumulative_table(0.5, 0.25, 2024, "2024-12-31", dated,
                                     prod={2024: 1000}, rate_idx={2024: 10},
                                     invoice=500.0)[1]))
print(json.dumps(lp.cumulative_table(0.4, 0.2, 2025, "2025-12-31", {},
                                     prod={2025: 251}, rate_idx={2025: 10},
                                     invoice=99.6)[1]))
"""


EXACT_PROBE = """
import json
import lifetime_payback as lp
def g(margin, date, reached=True):
    return {"gross": {"reached": reached, "target_usd": 1000, "margin_usd": margin,
                      "date": date, "data_through": "2026-07-23"}}
def run(cases, thin, exact):
    try:
        out = lp.gross_recovery(cases, thin, exact=exact)
        return [out["smallest_margin_is_thin"], out["recovery_date_established"],
                out["every_case_reaches_gross_cost"], out["margin_usd_min"],
                out["thin_margin_usd"]]
    except SystemExit as e:
        return ["refused", str(e)]
two = {"a": [g(500, "2026-03-01"), g(115, "2026-03-02")]}
print(json.dumps([
    run(two, 115, None),
    run(two, 115, {"margins_usd": {"a": [500.2, 114.6]}, "thin_margin_usd": 115.4}),
    run(two, 115, {"margins_usd": {"a": [500.2, 115.4]}, "thin_margin_usd": 114.6}),
    run(two, 115, {"margins_usd": {"a": [500.2, 113.0]}, "thin_margin_usd": 115.4}),
    run(two, 115, {"margins_usd": {"a": [500.2, 114.6]}, "thin_margin_usd": 117.0}),
    run(two, 115, {"margins_usd": {"a": [500.2]}, "thin_margin_usd": 115.4}),
    run({"a": [g(500, "2026-03-01"), g(0, None, False)]}, 115,
        {"margins_usd": {"a": [500.2, -0.3]}, "thin_margin_usd": 115.4}),
    run({"a": [g(500, "2026-03-01"), g(0, "2026-03-02", True)]}, 115,
        {"margins_usd": {"a": [500.2, -0.3]}, "thin_margin_usd": 115.4}),
    run({"a": [g(500, "2026-03-01"), g(0, None, False)]}, 115,
        {"margins_usd": {"a": [500.2, 0.3]}, "thin_margin_usd": 115.4})]))
kw = dict(prod={2025: 251}, rate_idx={2025: 10})
exact = {}
table = lp.cumulative_table(0.4, 0.2, 2025, "2025-12-31", {}, invoice=100.7,
                            exact_margins=exact, **kw)[1]
print(json.dumps([table["gross"], exact["gross"]]))
D = __import__("datetime").date
dated = {D(2026, 1, 1) + __import__("datetime").timedelta(days=i): 5.0 for i in range(130)}
collected = []
cases = lp.change_date_cases(0.40, 0.20, 2026, "2026-05-10", dated, D(2026, 2, 28),
                             D(2026, 5, 1), exact=collected,
                             prod={2025: 1000, 2026: 650}, rate_idx={2025: 10, 2026: 10},
                             invoice=560.0)
print(json.dumps([collected, [c["gross"]["margin_usd"] for c in cases]]))
"""


def case_recovery_decision_uses_unrounded_amounts():
    # Hand values. Stored whole dollars: margins 500 and 115, threshold 115.
    #   no unrounded amounts: 115 < 115 is false -> not thin, dates one day apart
    #     -> established (the stored figures are all there is)
    #   margin 114.60, threshold 115.40 (both print 115): 114.60 < 115.40 -> thin,
    #     not established. Whole dollars alone give the opposite answer.
    #   margin 115.40, threshold 114.60 (both print 115): not thin, established.
    #   an unrounded margin of 113.00 does not round to the stored 115: refused.
    #   an unrounded threshold of 117.00 does not round to the stored 115: refused.
    #   one unrounded margin for two stored cases: refused.
    #   unreached case, shortfall 0.30: stored margin 0 and reached false agree
    #     with -0.30; not every case reaches the cost, nothing is refused.
    #   the same -0.30 stored as reached, or +0.30 stored as unreached: refused.
    lines = [json.loads(line) for line in _probe(EXACT_PROBE).strip().splitlines()]
    (stored, thin, clear, bad_margin, bad_thin, short_list, zero_short,
     reached_wrong, unreached_wrong), (table_gross, table_exact), (collected, stored_margins) = lines
    assert stored == [False, True, True, 115, 115], stored
    assert thin == [True, False, True, 115, 115], thin
    assert clear == [False, True, True, 115, 115], clear
    for refused, words in ((bad_margin, "unrounded margin is 113.0"),
                           (bad_thin, "is not the unrounded threshold 117.0 rounded"),
                           (short_list, "one for one"),
                           (reached_wrong, "reached True"),
                           (unreached_wrong, "reached False")):
        assert refused[0] == "refused" and words in refused[1], (refused, words)
    assert zero_short == [True, False, False, 0, 115], zero_short
    # cumulative_table: 251 kWh x $0.40 = $100.40 against a $100.70 cost is 30
    # cents short. The target is not reached; the whole-dollar shortfall and
    # margin are both 0.
    assert (table_gross["reached"], table_gross["shortfall_usd"], table_gross["margin_usd"],
            table_gross["cumulative_usd"], table_gross["target_usd"]) == (
        False, 0, 0, 100, 101), table_gross
    assert abs(table_exact - (-0.3)) < 1e-9, table_exact
    # change_date_cases hands back one unrounded margin per case, in order:
    # $588, $589 and $650 of value against $560 (the case above this one).
    assert [round(m, 6) for m in collected] == [28.0, 29.0, 90.0], collected
    assert stored_margins == [28, 29, 90], stored_margins
    return ("a $114.60 margin against a $115.40 threshold is thin although both "
            "print 115; a 30-cent shortfall stays unreached with shortfall 0; "
            "unrounded amounts that contradict the stored figures are refused")


def case_partly_dated_year_bounds_the_crossing_and_margins_round_once():
    # 2024 holds 1000 kWh; ten days from 07-01 are dated at 40 kWh (400), so 600
    # kWh has no dates. Needing 700 kWh: with all 600 before July the third dated
    # day (680 -> 720) is the earliest crossing; with all 600 at year end the
    # dated days alone never reach 700, so there is no upper bound. Needing 250:
    # the undated 600 could already cover it on January 1 (no lower bound); the
    # dated days alone reach it on the seventh (240 -> 280), 2024-07-07.
    (late, early, none), crossover, rounding = (
        json.loads(line) for line in _probe(BOUNDS_PROBE).strip().splitlines())
    assert late == {"dated_from": "2024-07-01", "dated_through": "2024-07-10",
                    "dated_days": 10, "dated_kwh": 400, "undated_kwh": 600,
                    "kwh_at_crossing": 700, "not_before": "2024-07-03",
                    "not_after": None}, late
    assert (early["not_before"], early["not_after"]) == (None, "2024-07-07"), early
    assert none is None, none
    # value 1000 x 0.5 = $500; the net target is $350, 70% of the year = 700 kWh
    net = crossover["net_itc"]
    assert net["date"] is None and net["date_bounds"] == late, net
    assert net["date_basis"] == (
        "not determined: the committed daily production does not cover 2024 from "
        "January 1, so cumulative value cannot be followed to a calendar day; 400 "
        "kWh of 2024 is dated, from 2024-07-01 to 2024-07-10, and the other 600 kWh "
        "of the annual total has no dates; the crossing needs 700 kWh of 2024 "
        "production, so it falls no earlier than 2024-07-03"), net
    # 251 kWh x $0.40 = $100.40 against $99.60: the margin is $0.80, which rounds
    # to $1; the two rounded figures (100 and 100) differ by 0. Net of the credit
    # the target is $69.72 and the margin $30.68 -> $31 (rounded figures: 30).
    assert (rounding["gross"]["cumulative_usd"], rounding["gross"]["target_usd"],
            rounding["gross"]["margin_usd"]) == (100, 100, 1), rounding
    assert rounding["net_itc"]["margin_usd"] == 31, rounding

    artifact = json.loads((ANALYSIS.parent / "data" / "lifetime_payback.json").read_text())
    rows = (ANALYSIS.parent / "data" / "cleaning_study_daily.csv").read_text().split()
    kwh_2024 = sum(float(r.split(",")[1]) for r in rows[1:] if r.startswith("2024"))
    for block in (artifact["crossover"],
                  artifact["sensitivity_without_march_april_midday"]["crossover"]):
        basis = block["net_itc"]["date_basis"]
        assert block["net_itc"]["date"] is None, block
        assert "no dated daily production covers" not in basis, basis
        assert f"{round(kwh_2024):,} kWh of 2024 is dated" in basis, basis
        assert block["net_itc"]["date_bounds"]["dated_kwh"] == round(kwh_2024), block
    assert "nearest dollar" in artifact["rounding"], artifact
    return ("a partly dated year bounds its crossing day (no earlier than "
            "2024-07-03 in the fixture) without naming one, the committed "
            "artifact states the dated 2024 kWh, and a $0.80 margin rounds to $1")


YEAR_SWITCH = __import__("re").compile(
    r"\b\w*(CHANGE|SWITCH|CUTOVER|EFFECTIVE)\w*_YEAR\b")


def case_change_date_matches_the_audit_and_no_year_level_switch_remains():
    import tou_audit
    constant = _probe("import lifetime_payback as lp; print(lp.TOU_CHANGE_DATE)").strip()
    assert constant == tou_audit.MIDDAY_SOP_START.isoformat() == "2026-03-01", constant
    summary = json.loads((ANALYSIS.parent / "data" / "tou_audit_summary.json").read_text())
    assert summary["midday_sop_changeover"]["configured"] == constant, summary[
        "midday_sop_changeover"]
    # inventory by scan: no non-test script under analysis/ names a year in which
    # a tariff change, switch, cutover or effective date applies
    hits = [f"{p.name}:{n}: {line.strip()}"
            for p in sorted(ANALYSIS.glob("*.py")) if not p.name.startswith("test_")
            for n, line in enumerate(p.read_text().splitlines(), 1)
            if YEAR_SWITCH.search(line)]
    assert not hits, hits
    return ("the change date equals tou_audit.MIDDAY_SOP_START and the audit "
            "summary, and no script under analysis/ switches a tariff by year")


CASES = [case_derive_blended_matches_hand_computation,
         case_old_structure_uses_weekend_and_holiday_windows,
         case_per_old_truth_table,
         case_production_is_valued_by_the_structure_in_force_on_its_day,
         case_dated_split_decides_whether_the_cost_is_recovered,
         case_generator_refuses_a_daily_series_with_a_missing_day,
         case_window_identical_change_dates_are_both_stored_and_summarised,
         case_recovery_date_is_established_only_when_stored_cases_agree,
         case_recovery_decision_uses_unrounded_amounts,
    case_partly_dated_year_bounds_the_crossing_and_margins_round_once,
         case_change_date_matches_the_audit_and_no_year_level_switch_remains]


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
