#!/usr/bin/env python3
"""Lifetime solar payback: cumulative value of actual production vs the install invoice.

Method:
  1. Blended $/kWh TODAY = (no-solar counterfactual bill - with-solar bill) / annual
     production, both computed with the canonical engine (rates.bill_nem: monthly
     per-period NEM netting, NBC on positive physical interval net) at current rates. The production
     denominator comes from the same rolling window as the two bills, by energy
     balance over the same series: whole-home load (samA/samB) - grid imports +
     grid exports (usage.csv). Computed under BOTH
     TOU structures: the windows in force before 2026-03-01 (super-off-peak
     midnight-6am on weekdays, plus 10am-2pm in Mar/Apr; midnight-2pm on weekends and
     the eight tariff holidays) for production before that date, and the current
     windows for production from that date on. The weekend and
     holiday window is the one analysis/tou_audit.py reproduces from the statements
     before 2026-03-01. The Mar/Apr weekday midday window has no interval-scored
     statement, so the artifact also carries the result without it.
     The no-solar load series is the hourly whole-home consumption (solar-monitoring
     consumption meter, two calendar-year files stitched to a rolling 365 days),
     re-billed as if all imported.
  2. Each year's value = that year's ACTUAL metered production x the blended $/kWh
     of the TOU structure in force when it was produced x (that year's utility
     average residential rate / the current average rate). Rate index from published
     SDG&E average-rate history. The structure changed on TOU_CHANGE_DATE, inside a
     calendar year, so that year is valued day by day from dated daily production
     (data/pvoutput_daily.csv): days before the change date at the old-structure
     value, days from it on at the current-structure value. The script fails closed
     if the dated series does not cover that year or does not sum to its PROD entry.
  3. Crossovers: cumulative value vs invoice gross, and vs invoice x 0.70 (30% federal
     ITC for 2019 systems). Each states its margin against the target. A crossing
     inside a year with dated daily production from January 1 carries the calendar
     day it falls on. A crossing in any other year carries the share of that year's
     production and no date; where part of that year is dated
     (data/cleaning_study_daily.csv), the dated part bounds the crossing day and the
     bound is stored.
  4. Change dates the bills cannot separate. The bill audit ties the changeover to a
     few days (data/tou_audit_summary.json midday_sop_changeover). A scenario whose
     earlier windows match the current windows for a stretch after that leaves every
     change date in the stretch with the same interval assignment, while the blended
     $/kWh still steps on the chosen date. The artifact therefore stores each
     scenario at the earliest and latest such date beside TOU_CHANGE_DATE, and
     `gross_recovery` states whether those cases agree on the gross-cost crossing.
     Every dollar figure is rounded once from its unrounded value.

If the raw inputs (usage.csv + samA.csv/samB.csv) are present in the working directory,
BLENDED_OLD / BLENDED_NEW are DERIVED by derive_blended(); otherwise the last derived
values are used as fallbacks (and labeled as such). Derived reference values:
no-solar counterfactual $9,405/yr, blended new-TOU 0.3006, old-TOU 0.4227.

When the values are derived (not fallback), the results are also written atomically
to data/lifetime_payback.json -- the committed artifact the report's lifetime-payback
section cites. Owning an artifact puts the block under the section-9 regeneration
gate like every other headline figure; a hand-recorded block drifts as the archive
moves.

Caveat: historical production uses the recent load/value profile and an approximate
rate index, not reconstructed historical household use. The model does not calculate
an uncertainty interval for crossover dates. Inputs: yearly production (monitoring
records), install invoice total + date.

Per-house inputs (invoice, install/PTO dates) come from private/household.yaml via
analysis/household.py (fails closed without it — run the intake interview in
DATA-SOURCES-CHEATSHEET.md). Whether the ITC was claimed is treated as a SCENARIO:
both crossovers (gross invoice, and invoice x 0.70) are always reported, so a null
solar.itc_claimed is fine. The production-per-year table below is measured DATA
(monitoring records), not household config — it stays in the script.
"""
import csv
import datetime as dt
import json
import os
import numpy as np
import pandas as pd
import household as hh
import model_window as MW   # the model window, set in ONE place

INVOICE = float(hh.get("solar.install_invoice_usd"))
PAID = str(hh.get("solar.install_paid_date"))       # month the invoice was paid
PTO = str(hh.get("household.pto_date"))             # permission-to-operate date
ITC = 0.30   # federal residential ITC rate for 2019-vintage systems (public constant)

# ---- REPLACE FOR YOUR HOUSE: per-year measured production, kWh -------------------
# Provenance: this house's solar-monitoring yearly production records. ALWAYS used
# (it is the value table the payback is computed over); the final partial year is
# production to date: 2026 = January 1 through the model window's last day
# (model_window.END). The run checks that entry against the dated daily series
# (year_days: the series must cover those days and sum to it within
# DATED_TOLERANCE_KWH), so a moved window stops the run until it is restated.
PROD = {2020: 17373, 2021: 17421, 2022: 17749, 2023: 15570, 2024: 16654,
        2025: 16509, 2026: 15890}

# ---- REPLACE FOR YOUR UTILITY: average residential rate index, cents/kWh ---------
# Provenance: published SDG&E average residential rate history (approximate).
# ALWAYS used, to deflate today's blended $/kWh back to each historical year.
# Must contain every year in PROD, including the window-end year it normalizes to.
RATE_IDX = {2020: 32, 2021: 34, 2022: 37, 2023: 41, 2024: 44, 2025: 46, 2026: 48}

# ---- REPLACE FOR YOUR HOUSE: fallback blended values, $/kWh ----------------------
# Provenance: the last derive_blended() run on this house's raw data. Used ONLY
# when usage.csv + samA.csv + samB.csv are absent; when they are present the
# blended values are derived from them and these constants are ignored.
FALLBACK_OLD = 0.4227   # TOU structure before TOU_CHANGE_DATE
FALLBACK_NEW = 0.3006   # current TOU structure

# ---- analysis-window end (exclusive), YYYY-MM-DD ---------------------------------
# Set in ONE place, analysis/model_window.py: the day after the model window's
# last day. ALWAYS used: it sets the rolling derivation window (the model
# window's own day count), and its year is the "current year" the rate index
# normalizes to.
WINDOW_END = MW.END_EXCLUSIVE_ISO
WINDOW_DAYS = MW.DAYS

# Day the current TOU windows took effect on this account's statements: the same
# date as tou_audit.MIDDAY_SOP_START, which data/tou_audit_summary.json records as
# midday_sop_changeover.configured. Production before this day is valued at the
# old-structure blended $/kWh, production from this day on at the current-structure
# value. The change falls inside a calendar year, so the valuation is by day.
TOU_CHANGE_DATE = dt.date(2026, 3, 1)

# Committed daily production (date, generated_kwh), read from the repo's data/
# directory. It supplies the dated split of the year containing TOU_CHANGE_DATE and
# the calendar day of any crossing that falls in a year it covers from January 1.
DATED_PRODUCTION = "pvoutput_daily.csv"
# Committed daily production for parts of other years (same columns). It dates part
# of a year the series above does not cover, which bounds a crossing in that year.
PARTIAL_DATED_PRODUCTION = "cleaning_study_daily.csv"
# The bill audit's record of the changeover: the days it leaves tied and the
# statements it reproduces.
AUDIT_SUMMARY = "tou_audit_summary.json"
# A margin smaller than the value of this many days of the latest production is
# thin: that little production either side of the target would change the answer.
THIN_MARGIN_DAYS = 7
# Stored cases may differ by this many days in their crossing date and still agree.
DATE_AGREEMENT_DAYS = 1
ROUNDING_NOTE = ("every dollar figure is rounded once, to the nearest dollar, from "
                 "its unrounded value; a margin is the unrounded cumulative value "
                 "minus the unrounded target, then rounded, so whole-dollar figures "
                 "need not add up exactly")
# PROD holds whole kWh, so a dated series for the same year agrees within rounding.
DATED_TOLERANCE_KWH = 1.0

def _per_old(hour, month, off_peak_day, march_april_midday=True):
    """TOU period under the pre-2026-03-01 window structure.

    `off_peak_day` is rates.off_peak_day(date): a weekend or one of the eight
    tariff holidays. On those days super-off-peak runs midnight-2pm; on weekdays
    it runs midnight-6am. analysis/tou_audit.py reproduces every printed bucket
    of the statements from 2025-06-27 to 2026-02-26 with exactly that rule (its
    `as_billed` rule before MIDDAY_SOP_START); the statements before 2025-06-27
    have no interval data to score, so applying it to 2020 to mid-2025 is an
    assumption. The weekday 10am-2pm super-off-peak hours in March and April are
    a second assumption: no audited statement before the 2026-03-01 change
    covers a March or April."""
    if 16 <= hour < 21: return "on"
    if off_peak_day: return "sop" if hour < 14 else "off"
    if hour < 6: return "sop"
    if march_april_midday and month in (3, 4) and 10 <= hour < 14: return "sop"
    return "off"

def derive_blended(usage_csv="usage.csv", sam_full_year="samB.csv",
                   sam_partial_year="samA.csv", window_end=WINDOW_END):
    """Compute (blended_old, blended_new, nosolar_bill, annual_production_kwh,
    blended_old_without_march_april_midday) from raw data via rates.bill_nem. Everything, including the production
    denominator, comes from the same rolling 365-day window ending window_end.

    Fails closed (SystemExit) unless BOTH input series fully cover that exact
    window and the energy-balance production is physically plausible, so a
    truncated-but-contiguous input can never shrink the basis silently."""
    import rates as R
    end = pd.Timestamp(window_end)
    win_start = end - pd.Timedelta(days=WINDOW_DAYS)
    # with-solar year (Green Button)
    df = pd.read_csv(usage_csv, skiprows=13); df.columns = [c.strip() for c in df.columns]
    # First pass, whole file against its OWN extent: the export spans eras rather
    # than the fixed pipeline year, and this catches interior gaps and malformed
    # days anywhere in the file, including outside the analysis window.
    _dts = pd.to_datetime(df["Date"] + " " + df["Start Time"], format="%m/%d/%Y %I:%M %p")
    R.validate_interval_coverage(zip(_dts.dt.date, _dts.dt.hour + _dts.dt.minute / 60),
                                 _dts.dt.date.min(), _dts.dt.date.max())
    df["dt"] = pd.to_datetime(df["Date"] + " " + df["Start Time"], format="%m/%d/%Y %I:%M %p")
    for c in ("Consumption", "Generation"): df[c] = pd.to_numeric(df[c])
    df = df[(df.dt >= win_start) & (df.dt < end)].copy()
    # Second pass, sliced frame against the CONFIGURED rolling-365-day calendar:
    # the whole-file check above accepts a truncated-but-contiguous export, which
    # would silently shrink the "rolling 365 days ending WINDOW_END" basis the
    # artifact claims. Validate against exactly that window, not the file extent.
    R.validate_interval_coverage(
        zip(df.dt.dt.date, df.dt.dt.hour + df.dt.dt.minute / 60),
        win_start.date(), (end - pd.Timedelta(days=1)).date())
    df["seas"] = np.where(df.dt.dt.month.isin(sorted(R.SUMMER_MONTHS)), "S", "W")
    df["ym"] = df.dt.dt.to_period("M")
    hh = df.dt.dt.hour + df.dt.dt.minute / 60
    df["p"] = [R.period_at(t) for t in df.dt]   # canonical: holiday rule included
    df["p_old"] = [_per_old(int(h), t.month, R.off_peak_day(t.date()))
                   for h, t in zip(hh, df.dt)]
    df["p_old_alt"] = [_per_old(int(h), t.month, R.off_peak_day(t.date()), False)
                       for h, t in zip(hh, df.dt)]
    # no-solar counterfactual (hourly whole-home load, all imported, zero exports)
    a = pd.read_csv(sam_full_year)["kWh"].values     # full prior calendar year
    b = pd.read_csv(sam_partial_year)["kWh"].values  # current partial year
    y0 = end.year - 1
    s = pd.concat([pd.Series(a, index=pd.date_range(f"{y0}-01-01", periods=len(a), freq="h")),
                   pd.Series(b, index=pd.date_range(f"{end.year}-01-01", periods=len(b), freq="h"))])
    s = s[(s.index >= win_start) & (s.index < end)]
    # The stitched SAM series must cover the window exactly. Each half is built
    # from a gap-free date_range starting Jan 1, so a truncated file cannot leave
    # an interior hole -- it leaves a SHORT slice (missing hours at the stitch
    # seam or at the window edges). Length plus both endpoints therefore pin the
    # coverage completely.
    exp_hours = int((end - win_start) / pd.Timedelta(hours=1))
    if (len(s) != exp_hours or s.index[0] != win_start
            or s.index[-1] != end - pd.Timedelta(hours=1)):
        jan1 = pd.Timestamp(f"{end.year}-01-01")
        want_b = int((jan1 - win_start) / pd.Timedelta(hours=1))
        want_a = exp_hours - want_b
        got_b = int((s.index < jan1).sum())
        got_a = len(s) - got_b
        short = []
        if got_b != want_b:
            short.append(f"{sam_full_year} supplies {got_b} of {want_b} window hours")
        if got_a != want_a:
            short.append(f"{sam_partial_year} supplies {got_a} of {want_a} window hours")
        raise SystemExit(
            f"SAM hourly series does not cover the rolling window "
            f"{win_start}..{end} (exclusive): got {len(s)} of {exp_hours} hours; "
            + ("; ".join(short) if short else "window endpoints do not match"))
    if s.isna().any():
        raise SystemExit(
            f"SAM hourly series has {int(s.isna().sum())} NaN hour(s) inside the "
            f"window -- blank kWh cells in {sam_full_year}/{sam_partial_year}")
    L = pd.DataFrame({"Consumption": s, "Generation": 0.0})
    L["dt"] = L.index
    L["seas"] = np.where(L.index.month.isin(sorted(R.SUMMER_MONTHS)), "S", "W")
    L["ym"] = L.index.to_period("M")
    L["p"] = [R.period_at(t) for t in L.index]   # canonical: holiday rule included
    L["p_old"] = [_per_old(t.hour, t.month, R.off_peak_day(t.date())) for t in L.index]
    L["p_old_alt"] = [_per_old(t.hour, t.month, R.off_peak_day(t.date()), False)
                      for t in L.index]
    # Production over the SAME window, derived from the same series the two bills
    # use, by energy balance: production = whole-home load - grid imports + grid
    # exports. (The numerator is the bill difference between importing the whole
    # load and the actual import/export year, so this is the production that
    # earned it.)
    load = float(s.sum())
    imports = float(df["Consumption"].sum())
    exports = float(df["Generation"].sum())
    annual_production = load - imports + exports
    # Sanity-gate the energy balance before any caller writes an artifact from it.
    # By construction production = load - imports + exports, so the checkable
    # physical invariants are: production positive; production <= load + exports
    # (violated only by negative total imports); production >= exports, i.e.
    # load >= imports (a home cannot consume less than it imported).
    if annual_production <= 0:
        raise SystemExit(
            f"energy balance gives non-positive annual production "
            f"({annual_production:,.0f} kWh = load {load:,.0f} - imports "
            f"{imports:,.0f} + exports {exports:,.0f}); check that usage.csv and "
            f"the SAM files describe the same house and window")
    if annual_production > load + exports or annual_production < exports:
        raise SystemExit(
            f"energy balance is physically impossible: production "
            f"{annual_production:,.0f} kWh vs load {load:,.0f}, imports "
            f"{imports:,.0f}, exports {exports:,.0f} (requires negative grid "
            f"import or load below imports); the inputs are inconsistent")
    new = (R.bill_nem(L), R.bill_nem(df))
    old_L, old_d = L.copy(), df.copy()
    old_L["p"], old_d["p"] = old_L["p_old"], old_d["p_old"]
    old = (R.bill_nem(old_L), R.bill_nem(old_d))
    alt_L, alt_d = L.copy(), df.copy()
    alt_L["p"], alt_d["p"] = alt_L["p_old_alt"], alt_d["p_old_alt"]
    alt = (R.bill_nem(alt_L), R.bill_nem(alt_d))
    return ((old[0] - old[1]) / annual_production,
            (new[0] - new[1]) / annual_production, new[0], annual_production,
            (alt[0] - alt[1]) / annual_production)


def blend_for(day, blended_old, blended_new, change_date=TOU_CHANGE_DATE):
    """Blended $/kWh for production on `day`: the old-structure value before the
    change date, the current-structure value on and after it."""
    return blended_old if day < change_date else blended_new


def load_dated_production(path):
    """{date: kWh} from a (date, generated_kwh) CSV. Fails closed (SystemExit) on
    a missing file, a duplicate day, or a value that is not a finite kWh >= 0."""
    if not os.path.exists(path):
        raise SystemExit(f"dated daily production not found: {path}")
    dated = {}
    with open(path, newline="") as fh:
        for row in csv.DictReader(fh):
            try:
                text = row["date"]
                day = (dt.datetime.strptime(text, "%Y%m%d").date()
                       if text.isdigit() else dt.date.fromisoformat(text))
                kwh = float(row["generated_kwh"])
            except (KeyError, TypeError, ValueError):
                raise SystemExit(f"{path}: unreadable daily production row {row}")
            if day in dated or not (kwh >= 0) or kwh == float("inf"):
                raise SystemExit(f"{path}: duplicate day or invalid kWh at {day}")
            dated[day] = kwh
    return dated


def merge_dated_production(full, partial):
    """One {date: kWh} from the two committed series. A day both carry must agree
    within rounding; a disagreement exits rather than pick one."""
    merged = dict(full)
    for day, kwh in partial.items():
        if day in merged and abs(merged[day] - kwh) > 0.001:
            raise SystemExit(f"daily production for {day} differs between "
                             f"{DATED_PRODUCTION} ({merged[day]}) and "
                             f"{PARTIAL_DATED_PRODUCTION} ({kwh})")
        merged.setdefault(day, kwh)
    return merged


def crossing_date_bounds(dated, year, through, annual_kwh, kwh_at_crossing):
    """Bound the day a crossing falls on in a year that is only partly dated.

    The year's undated production (annual total minus the dated days) could sit on
    any undated day. Placing all of it on the first undated day gives the earliest
    day cumulative production can reach `kwh_at_crossing`; placing all of it on the
    last undated day gives the latest. Returns a dict, with None for a bound that
    is no tighter than the year itself, or None when no day of the year is dated."""
    last = min(dt.date(year, 12, 31), through)
    days = [dt.date(year, 1, 1) + dt.timedelta(days=i)
            for i in range((last - dt.date(year, 1, 1)).days + 1)]
    have = [d for d in days if d in dated]
    if not have:
        return None
    dated_kwh = sum(dated[d] for d in have)
    undated_kwh = annual_kwh - dated_kwh
    if undated_kwh < -DATED_TOLERANCE_KWH:
        raise SystemExit(
            f"dated daily production for {year} sums to {dated_kwh:,.1f} kWh, more "
            f"than the annual production table's {annual_kwh:,} kWh")
    undated_kwh = max(undated_kwh, 0.0)
    missing = [d for d in days if d not in dated]

    def first_reach(lump_day):
        run = 0.0
        for d in days:
            run += dated.get(d, 0.0) + (undated_kwh if d == lump_day else 0.0)
            if run >= kwh_at_crossing - 1e-9:
                return d
        return days[-1]

    earliest, latest = first_reach(missing[0]), first_reach(missing[-1])
    return {"dated_from": str(have[0]), "dated_through": str(have[-1]),
            "dated_days": len(have), "dated_kwh": round(dated_kwh),
            "undated_kwh": round(undated_kwh),
            "kwh_at_crossing": round(kwh_at_crossing),
            "not_before": str(earliest) if earliest > days[0] else None,
            "not_after": str(latest) if latest < days[-1] else None}


def year_days(dated, year, through, expected_kwh):
    """[(day, kWh)] for every day of `year` up to `through`, or None when the
    dated series does not cover that span without a gap from January 1.

    A fully covered year must also sum to its annual production entry within
    rounding; a disagreement is two production records for one year that do not
    reconcile, so it exits rather than pick one."""
    last = min(dt.date(year, 12, 31), through)
    day, days = dt.date(year, 1, 1), []
    while day <= last:
        if day not in dated:
            return None
        days.append((day, dated[day]))
        day += dt.timedelta(days=1)
    total = sum(k for _, k in days)
    if abs(total - expected_kwh) > DATED_TOLERANCE_KWH:
        raise SystemExit(
            f"dated daily production for {year} sums to {total:,.1f} kWh through "
            f"{last}, but the annual production table holds {expected_kwh:,} kWh")
    return days


def cumulative_table(blended_old, blended_new, cur_year, data_through, dated,
                     prod=None, rate_idx=None, invoice=None,
                     change_date=TOU_CHANGE_DATE, exact_margins=None):
    """(years, crossover) for one pair of blended values.

    A year wholly before `change_date` is valued at blended_old and a year wholly
    from it on at blended_new. The year that contains the change date is valued
    day by day from `dated` ({date: kWh}); without full dated coverage of that
    year the function exits, because an annual total cannot be split at a date.

    Every target gets an explicit state, its margin against the target (positive
    above, negative below) and the last production date. A target the cumulative
    value reaches carries the year and the share of that year's production at the
    crossing; it carries a calendar date only when dated daily production covers
    that year. A target it does not reach inside the production table carries the
    shortfall, so a missing crossing cannot read as a date. `reached` is decided
    on the unrounded amounts, so an unreached target whose shortfall is under
    fifty cents carries shortfall_usd 0 and margin_usd 0 and stays unreached.

    `exact_margins`, when a dict is passed, receives {target name: unrounded
    cumulative value minus unrounded target}. It is not part of the result and
    is never written to the artifact; gross_recovery() decides on it."""
    prod = PROD if prod is None else prod
    rate_idx = RATE_IDX if rate_idx is None else rate_idx
    invoice = INVOICE if invoice is None else invoice
    through = dt.date.fromisoformat(data_through)
    targets = (("net_itc", invoice * (1 - ITC)), ("gross", invoice))
    cum, years, crossover = 0.0, [], {}
    for y in sorted(prod):
        last = min(dt.date(y, 12, 31), through)
        idx = rate_idx[y] / rate_idx[cur_year]
        days = year_days(dated, y, through, prod[y])
        split_year = dt.date(y, 1, 1) < change_date <= last
        if split_year and days is None:
            raise SystemExit(
                f"the TOU structure changed on {change_date}, inside {y}, and "
                f"{DATED_PRODUCTION} does not cover every day of {y} through "
                f"{last}; an annual total cannot be split at that date")
        if days is None:
            bl = blend_for(dt.date(y, 1, 1), blended_old, blended_new, change_date)
            partial = None
            v = prod[y] * bl * idx
        else:
            # running (value, kWh) after each day; the year's value is the last
            # entry, so a crossing found against it always falls on a listed day
            partial, run_v, run_k = [], 0.0, 0.0
            for day, kwh in days:
                run_v += kwh * blend_for(day, blended_old, blended_new, change_date) * idx
                run_k += kwh
                partial.append((day, run_v, run_k))
            v = run_v
        for name, target in targets:
            if cum < target <= cum + v:
                bounds = None
                if partial is None:
                    when, share = None, (target - cum) / v
                    basis = (f"not determined: the committed daily production does "
                             f"not cover {y} from January 1, so cumulative value "
                             f"cannot be followed to a calendar day")
                    bounds = crossing_date_bounds(dated, y, through, prod[y],
                                                  share * prod[y])
                    if bounds is None:
                        basis += f"; no day of {y} is dated"
                    else:
                        basis += (
                            f"; {bounds['dated_kwh']:,} kWh of {y} is dated, from "
                            f"{bounds['dated_from']} to {bounds['dated_through']}, "
                            f"and the other {bounds['undated_kwh']:,} kWh of the "
                            f"annual total has no dates; the crossing needs "
                            f"{bounds['kwh_at_crossing']:,} kWh of {y} production, "
                            + ("so the dated part does not bound its day within "
                               "the year"
                               if not (bounds["not_before"] or bounds["not_after"])
                               else "so it falls "
                               + " and ".join(
                                   t for t in (
                                       bounds["not_before"]
                                       and f"no earlier than {bounds['not_before']}",
                                       bounds["not_after"]
                                       and f"no later than {bounds['not_after']}")
                                   if t)))
                else:
                    when, _, kwh_at = next(p for p in partial if cum + p[1] >= target)
                    share = kwh_at / partial[-1][2]
                    basis = (f"first day on which cumulative value reaches the "
                             f"target, from daily production in data/{DATED_PRODUCTION}")
                crossover[name] = {"reached": True, "target_usd": round(target),
                                   "year": y,
                                   "fraction_through_year": round(share, 2),
                                   "date": None if when is None else str(when),
                                   "date_basis": basis}
                if partial is None:
                    crossover[name]["date_bounds"] = bounds
        cum += v
        years.append({"year": y, "production_kwh": prod[y], "value_usd": round(v),
                      "cumulative_usd": round(cum)})
    for name, target in targets:
        margin = round(cum - target)
        if exact_margins is not None:
            exact_margins[name] = cum - target
        state = crossover.setdefault(name, {"reached": False,
                                            "target_usd": round(target)})
        if not state["reached"]:
            state["shortfall_usd"] = -margin
        state.update(cumulative_usd=round(cum), margin_usd=margin,
                     data_through=data_through)
    return years, crossover

def windows_differ(day, march_april_midday):
    """True when the earlier windows of a scenario and the current windows put
    any hour of `day` in different TOU periods. Every window edge is a whole hour."""
    import rates as R
    off = R.off_peak_day(day)
    return any(_per_old(h, day.month, off, march_april_midday) != R.period(h, off)
               for h in range(24))


def _audit_day(text):
    month, day, year = (int(x) for x in text.strip().split("/"))
    return dt.date(2000 + year, month, day)


def unseparated_change_dates(audit, march_april_midday, differ=windows_differ):
    """(earliest, latest) change date the bill audit cannot separate for a scenario.

    Earliest: the first day the audit leaves tied for the changeover. An earlier
    change puts the weekday midday window on a February day whose printed
    quantities exclude it, in either scenario. Latest: the first day from there on
    whose hours the scenario's earlier windows and the current windows assign
    differently. Any change date up to and including that day gives every metered
    interval the same period, so the printed quantities are the same. With the
    March/April window, no later change date is scored against the statements, so
    that day is the last with identical assignments and not a bill-fit bound.
    Without the window, that day must equal the last day the audit ties for the
    best fit, and the audit scores every later date in the statement period.
    Exits when the audit does not support either end."""
    tied = sorted(dt.date.fromisoformat(d)
                  for d in audit["midday_sop_changeover"]["indistinguishable_days"])
    if audit["rules"]["as_billed"]["buckets_failing"]:
        raise SystemExit(f"data/{AUDIT_SUMMARY}: the as-billed windows do not "
                         f"reproduce every audited statement, so the statements "
                         f"do not support a range of change dates")
    periods = [tuple(_audit_day(x) for x in p.split(" - "))
               for p in audit["coverage"]["audited"]]
    day, end = tied[0], max(e for _, e in periods)
    while day <= end and not differ(day, march_april_midday):
        day += dt.timedelta(days=1)
    if not any(s <= day <= e for s, e in periods):
        raise SystemExit(f"data/{AUDIT_SUMMARY}: no audited statement covers "
                         f"{day}, the first day the earlier and current windows "
                         f"differ from {tied[0]}; the last change date with "
                         f"identical interval assignments is not determined")
    if not march_april_midday and day != tied[-1]:
        raise SystemExit(f"data/{AUDIT_SUMMARY} ties the changeover from "
                         f"{tied[0]} to {tied[-1]}, but the windows without the "
                         f"March/April weekday midday period first differ on {day}")
    return tied[0], day


def change_date_cases(blended_old, blended_new, cur_year, data_through, dated,
                      earliest, latest, central=TOU_CHANGE_DATE, exact=None,
                      **table_kw):
    """The gross-cost result at the earliest, configured and latest change date,
    each from cumulative_table: [{"role", "change_date", "production_before_kwh",
    "gross"}]. Exits when the configured date is outside the range. `exact`,
    when a list is passed, receives each case's unrounded gross margin in the
    same order."""
    if not earliest <= central <= latest:
        raise SystemExit(f"the configured change date {central} is outside the "
                         f"range the audit leaves open, {earliest} to {latest}")
    through = dt.date.fromisoformat(data_through)
    cases = []
    for role, day in (("earliest", earliest), ("configured", central),
                      ("latest", latest)):
        margins = {}
        _, crossover = cumulative_table(blended_old, blended_new, cur_year,
                                        data_through, dated, change_date=day,
                                        exact_margins=margins, **table_kw)
        if exact is not None:
            exact.append(margins["gross"])
        before = sum(k for d, k in dated.items()
                     if dt.date(day.year, 1, 1) <= d < day and d <= through)
        cases.append({"role": role, "change_date": str(day),
                      "production_before_kwh": round(before),
                      "gross": crossover["gross"]})
    return cases


RECOVERY_RULE = (
    "recovery_date_established is true only when every stored case reaches the "
    "gross cost on a dated day, those days lie within "
    f"{DATE_AGREEMENT_DAYS} day of each other, and the smallest margin is at "
    f"least the value of the last {THIN_MARGIN_DAYS} days of production at the "
    "current-structure blended $/kWh (smallest_margin_is_thin is false)")


def gross_recovery(cases, thin_margin_usd, exact=None):
    """Summary of the gross-cost result across stored cases.

    `cases` is {scenario: [case, ...]} from change_date_cases; `thin_margin_usd`
    is the whole-dollar value of THIN_MARGIN_DAYS days of the latest production.
    The published margins and dates are read from the stored cases, never
    recomputed.

    `exact` is {"margins_usd": {scenario: [unrounded margin, ...]},
    "thin_margin_usd": unrounded threshold}, parallel to `cases`. The generator
    always passes it, and the thin-margin decision is then made on the unrounded
    amounts: two whole-dollar figures can be equal while the amounts they round
    from are not (a $114.60 margin and a $115.40 threshold both print 115, and
    the margin is thin). Each exact amount must round to the stored figure, and
    a case is reached exactly when its unrounded margin is not negative, so a
    shortfall under fifty cents (stored as 0) is an unreached case and not a
    contradiction. Without `exact` the stored whole dollars are the only
    amounts there are, and the decision uses them."""
    gross = [c["gross"] for group in cases.values() for c in group]
    margins = [g["margin_usd"] for g in gross]
    dates = sorted(dt.date.fromisoformat(g["date"]) for g in gross
                   if g["reached"] and g.get("date"))
    every = all(g["reached"] for g in gross)
    dated_all = every and len(dates) == len(gross)
    spread = (dates[-1] - dates[0]).days if dates else None
    if exact is None:
        thin = min(margins) < thin_margin_usd
    else:
        if set(exact["margins_usd"]) != set(cases) or any(
                len(exact["margins_usd"][k]) != len(group) for k, group in cases.items()):
            raise SystemExit("gross_recovery: the unrounded margins do not match "
                             "the stored cases one for one")
        exact_margins = [m for k in cases for m in exact["margins_usd"][k]]
        for g, m in zip(gross, exact_margins):
            if round(m) != g["margin_usd"] or g["reached"] != (m >= 0):
                raise SystemExit(
                    f"gross_recovery: a stored case states margin_usd "
                    f"{g['margin_usd']} and reached {g['reached']}, and its "
                    f"unrounded margin is {m!r}")
        if round(exact["thin_margin_usd"]) != thin_margin_usd:
            raise SystemExit(
                f"gross_recovery: thin_margin_usd {thin_margin_usd} is not the "
                f"unrounded threshold {exact['thin_margin_usd']!r} rounded")
        thin = bool(min(exact_margins) < exact["thin_margin_usd"])
    return {
        "target_usd": gross[0]["target_usd"],
        "data_through": gross[0]["data_through"],
        "cases_compared": len(gross),
        "every_case_reaches_gross_cost": every,
        "margin_usd_min": min(margins),
        "margin_usd_max": max(margins),
        "crossing_date_earliest": str(dates[0]) if dates else None,
        "crossing_date_latest": str(dates[-1]) if dates else None,
        "crossing_date_spread_days": spread,
        "thin_margin_days": THIN_MARGIN_DAYS,
        "thin_margin_usd": thin_margin_usd,
        "smallest_margin_is_thin": thin,
        "recovery_date_established": bool(
            dated_all and not thin and spread <= DATE_AGREEMENT_DAYS),
        "rule": RECOVERY_RULE,
    }


def _repo_root():
    import pathlib
    for start in (pathlib.Path.cwd(), pathlib.Path(__file__).resolve().parent):
        p = start
        while True:
            if (p / "analysis").is_dir() and (p / "data").is_dir():
                return p
            if p.parent == p:
                break
            p = p.parent
    raise SystemExit("repo root not found: no ancestor contains analysis/ and data/")


if __name__ == "__main__":
    # Presence of the raw files only selects the derivation PATH; derived=True
    # holds beyond this point only because derive_blended() fails closed
    # (SystemExit) on any window-coverage or energy-balance violation, so an
    # invalid input set exits here -- before the artifact write below -- and can
    # neither rewrite nor truncate data/lifetime_payback.json.
    derived = all(os.path.exists(f) for f in ("usage.csv", "samA.csv", "samB.csv"))
    if derived:
        BLENDED_OLD, BLENDED_NEW, nosolar, ann_prod, BLENDED_OLD_ALT = derive_blended()
        print(f"derived from data: no-solar ${nosolar:,.0f}/yr | blended old-TOU "
              f"{BLENDED_OLD:.4f} new-TOU {BLENDED_NEW:.4f} "
              f"(production {ann_prod:,.0f} kWh over the window)")
    else:
        BLENDED_OLD, BLENDED_NEW = FALLBACK_OLD, FALLBACK_NEW
        print("raw inputs not present - using last-derived fallback blended values")
    cur_year = pd.Timestamp(WINDOW_END).year
    data_through = str((pd.Timestamp(WINDOW_END) - pd.Timedelta(days=1)).date())
    data_dir = _repo_root() / "data"
    dated = merge_dated_production(
        load_dated_production(data_dir / DATED_PRODUCTION),
        load_dated_production(data_dir / PARTIAL_DATED_PRODUCTION))
    years, crossings = cumulative_table(BLENDED_OLD, BLENDED_NEW, cur_year,
                                        data_through, dated)
    change_days = year_days(dated, TOU_CHANGE_DATE.year,
                            dt.date.fromisoformat(data_through),
                            PROD[TOU_CHANGE_DATE.year])
    kwh_before = sum(k for d, k in change_days if d < TOU_CHANGE_DATE)
    kwh_from = sum(k for d, k in change_days if d >= TOU_CHANGE_DATE)
    print(f"TOU structure change {TOU_CHANGE_DATE}: {TOU_CHANGE_DATE.year} production "
          f"{kwh_before:,.0f} kWh before it (old-structure value), {kwh_from:,.0f} kWh "
          f"from it on (current-structure value)")
    print(f"invoice ${INVOICE:,.0f} paid {PAID} | PTO {PTO} (private/household.yaml)")
    print(f"{'year':<6}{'prod kWh':>10}{'value $':>10}{'cum $':>10}")
    for row in years:
        marks = [f"<- crosses {name.replace('_', '-of-')} ${c['target_usd']:,.0f}"
                 + (f" on {c['date']}" if c["date"] else " (date not determined)")
                 for name, c in crossings.items()
                 if c["reached"] and c["year"] == row["year"]]
        print(f"{row['year']:<6}{row['production_kwh']:>10,}{row['value_usd']:>10,.0f}"
              f"{row['cumulative_usd']:>10,.0f}  {' '.join(marks)}")
    for name, c in crossings.items():
        if not c["reached"]:
            print(f"{name.replace('_', '-of-')} ${c['target_usd']:,.0f} not reached by "
                  f"{c['data_through']}: ${c['shortfall_usd']:,.0f} short")
        else:
            print(f"{name.replace('_', '-of-')} ${c['target_usd']:,.0f} reached: "
                  f"${c['margin_usd']:,.0f} above it by {c['data_through']}")

    if derived:
        # Committed artifact: only a genuinely derived run may write it -- a
        # fallback run would just launder the previous run's values through a
        # fresh timestamp. Written atomically, section-9 style.
        alt_years, alt_crossings = cumulative_table(BLENDED_OLD_ALT, BLENDED_NEW,
                                                    cur_year, data_through, dated)
        audit_path = data_dir / AUDIT_SUMMARY
        if not audit_path.exists():
            raise SystemExit(f"bill audit summary not found: {audit_path}")
        audit = json.loads(audit_path.read_text())
        scenarios, exact_margins = {}, {}
        for key, old_value, midday in (
                ("main", BLENDED_OLD, True),
                ("without_march_april_midday", BLENDED_OLD_ALT, False)):
            first, last_day = unseparated_change_dates(audit, midday)
            exact_margins[key] = []
            scenarios[key] = {
                "earliest": str(first), "latest": str(last_day),
                "cases": change_date_cases(old_value, BLENDED_NEW, cur_year,
                                           data_through, dated, first, last_day,
                                           exact=exact_margins[key])}
        through_day = dt.date.fromisoformat(data_through)
        # The decision uses the unrounded margins and threshold; the artifact
        # stores each rounded once (ROUNDING_NOTE).
        thin_exact = BLENDED_NEW * sum(
            dated[through_day - dt.timedelta(days=i)]
            for i in range(THIN_MARGIN_DAYS))
        thin_usd = round(thin_exact)
        summary = gross_recovery({k: v["cases"] for k, v in scenarios.items()},
                                 thin_usd, exact={"margins_usd": exact_margins,
                                                  "thin_margin_usd": thin_exact})
        summary["by_scenario"] = {
            k: {f: v for f, v in gross_recovery(
                {k: sc["cases"]}, thin_usd,
                exact={"margins_usd": {k: exact_margins[k]},
                       "thin_margin_usd": thin_exact}).items()
                if f not in ("rule", "target_usd", "data_through",
                             "thin_margin_days", "thin_margin_usd")}
            for k, sc in scenarios.items()}
        print(f"gross cost across {summary['cases_compared']} stored cases: margin "
              f"${summary['margin_usd_min']:,} to ${summary['margin_usd_max']:,}, "
              f"crossing {summary['crossing_date_earliest']} to "
              f"{summary['crossing_date_latest']}; recovery date established: "
              f"{summary['recovery_date_established']}")
        out = {
            "basis": ("blended $/kWh derived from usage.csv + samA/samB over the "
                      f"rolling {WINDOW_DAYS} days ending {MW.END_ISO}; historical years "
                      "deflated by the published average-rate index; production "
                      "table from monitoring records; production before "
                      f"{TOU_CHANGE_DATE} valued at the old-structure blended $/kWh "
                      "and production from that date on at the current-structure "
                      f"value, split by day from data/{DATED_PRODUCTION}"),
            "tou_change": {
                "date": str(TOU_CHANGE_DATE),
                "evidence": ("data/tou_audit_summary.json "
                             "midday_sop_changeover.configured"),
                "dated_production": f"data/{DATED_PRODUCTION}",
                "year": TOU_CHANGE_DATE.year,
                "production_before_kwh": round(kwh_before),
                "production_from_kwh": round(kwh_from),
                "unseparated_dates": {
                    "rule": (
                        "change dates the committed evidence cannot separate, per "
                        "scenario: from the earliest day the bill audit leaves "
                        f"tied for the changeover (data/{AUDIT_SUMMARY} "
                        "midday_sop_changeover.indistinguishable_days) to the "
                        "first later day on which the scenario's earlier windows "
                        "and the current windows put any hour in different TOU "
                        "periods; every change date in that range gives each "
                        "metered interval the same period. In the main "
                        "scenario the range is the set of dates with identical "
                        "interval assignments; no later change date is scored "
                        "against the statements, so its last day is not an "
                        "upper bound that the bills establish. In the scenario "
                        "without the March and April window the range equals "
                        "the days the bill audit ties for the best fit; the "
                        "audit scores every change date in the statement "
                        "period that spans the changeover, and each later date "
                        "fits worse"),
                    **{k: {"earliest": v["earliest"], "latest": v["latest"]}
                       for k, v in scenarios.items()},
                },
            },
            "rounding": ROUNDING_NOTE,
            "gross_recovery": summary,
            "change_date_cases": {k: v["cases"] for k, v in scenarios.items()},
            "old_tou_windows": {
                "on_peak": "16:00-21:00 every day",
                "super_off_peak_weekday": ("00:00-06:00, plus 10:00-14:00 in March "
                                           "and April"),
                "super_off_peak_weekend_or_holiday": "00:00-14:00",
                "weekend_or_holiday_evidence": (
                    "measured for the audited statements before 2026-03-01: "
                    "analysis/tou_audit.py reproduces their printed TOU quantities "
                    "with this window (data/tou_audit_summary.json); assumed for "
                    "earlier years, which have no interval data to score"),
                "march_april_midday_evidence": (
                    "assumed: no audited statement before 2026-03-01 covers a "
                    "March or April; sensitivity_without_march_april_midday "
                    "gives the result without this window"),
            },
            "blended_old_tou": round(BLENDED_OLD, 4),
            "blended_new_tou": round(BLENDED_NEW, 4),
            "nosolar_bill_usd": round(nosolar),
            "annual_production_kwh": round(ann_prod),
            "invoice_usd": round(INVOICE),
            "data_through": data_through,
            "years": years,
            "crossover": crossings,
            "sensitivity_without_march_april_midday": {
                "blended_old_tou": round(BLENDED_OLD_ALT, 4),
                "cumulative_usd": alt_years[-1]["cumulative_usd"],
                "crossover": alt_crossings,
            },
        }
        path = _repo_root() / "data" / "lifetime_payback.json"
        tmp = path.with_suffix(f".json.tmp{os.getpid()}")
        with open(tmp, "w") as fh:
            json.dump(out, fh, indent=1)
            fh.write("\n")
        os.replace(tmp, path)
        print(f"wrote {path}")
