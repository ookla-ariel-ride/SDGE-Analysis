#!/usr/bin/env python3
"""Session-based behavior-savings rebuild (replaces the crude "cap at 2.5 kW" shift).

What the old approach did wrong: it clipped every 15-min import above 2.5 kW and repriced
the clipped energy at a year-average super-off-peak rate. >60% of what it moved was house
load (HVAC/cooking) that is not obviously movable, and it never physically placed the
energy, so destination-period costs and monthly NEM netting were ignored.

This model:
  1. Detects EV charging sessions explicitly:
       - baseline = centered rolling 24 h (96-interval) 20th-percentile of import power
         (tracks the always-on house floor, immune to multi-hour charge blocks);
       - candidate intervals: import power >= baseline + 2.5 kW;
       - a session = a contiguous candidate run lasting >= 30 min whose PEAK excess
         reaches the charger-derived gate min(8 kW, 0.7 * charger.kw) — derived from
         charger.kw in private/household.yaml (for this house's 11.5 kW charger the
         gate is 8 kW; nothing else in the house sustains that). The derivation
         fails closed: it REFUSES (SystemExit) unless 0.7 * charger.kw clears the
         2.5 kW candidate threshold by at least 1 kW, i.e. charger.kw >= 5 —
         below that the peak gate degenerates into the appliance-noise test and
         sustained HVAC/oven blocks would be classified as EV charging;
       - EV energy per interval = clip(excess, 0, charger.kw) * 0.25 h, capped at the
         interval's actual import.
  2. Scenario ladder: physically REMOVES shifted kWh from source intervals and ADDS them
     to super-off-peak intervals starting at the next midnight (overnight 0-6 window,
     spilling into later SOP windows if full), honoring the destination cap below.
     Added load in a destination interval first reduces the export the meter recorded
     in that interval and only the remainder raises import (physical_channels); the
     re-bill and every hardware model read those two channels.
  3. Re-bills the modified year with the bill-validated monthly per-TOU-period NEM netting
     model (rates read off actual bills, EV-TOU-5 + CEA Clean Impact Plus, 6/1/2026).
  4. Re-runs the battery simulation ON TOP of scenario (a) so behavior and battery savings
     are not double-counted (13.5 kWh usable, 11.5 kW, charge from would-be exports outside
     on-peak then overnight SOP top-up, discharge on-peak, 90% round-trip efficiency).

Households with no EV (household.has_ev false, the intake applicability flag):
this module is the pipeline's data loader as well as its EV model, and a house
with no EV still has a load profile, so it does NOT refuse — it drops the EV
domain and keeps the rest:
  - charger.kw is not read at all (a leftover one contradicts the flag and aborts);
  - detect_sessions() returns no sessions and zero EV energy by construction, so
    every consumer that re-detects through this module (battery_dispatch_policies,
    extended_findings, carbon_fullyear, report_data, battery_plan_matrix) sees an
    EV-free year instead of dying at import;
  - the artifact publishes the detection block and the EV-only scenarios (a) and
    (b) as explicit not_applicable stubs naming the flag — never a $0 that could
    be mistaken for a computed finding;
  - scenarios (c) and (d) still compute, as pure house-load shifts; their
    destination power cap comes from the largest 15-min import this house has
    actually drawn (there is no charger to cap them, and shifted load must not
    create a draw the house has never demonstrated);
  - the battery block reports its marginal on the baseline, which with no EV
    shift to sit on top of is the only figure there is.

WHAT THE SHIFT SCENARIOS DO NOT CHECK (issue #321 finding 5). The shift is a
COMPLIANCE scenario, not a schedule the vehicle is shown to tolerate:
  - no trip deadline, departure time or vehicle availability is modeled. A
    session's mistimed kWh go to the next super-off-peak intervals with room,
    however much later that is, and at the end of the data window the fill
    runs BACKWARD into earlier intervals. Only the per-interval power cap and
    energy conservation are enforced;
  - scenario (b) is ONE seeded draw (seed 42, each session kept with
    probability 0.80), not a distribution over draws;
  - scenarios (c)/(d) move an ASSUMED share (25% / 50%) of every on-peak
    interval's remaining non-EV import. No appliance is identified.
The artifact states these in `scenario_assumptions`, with diagnostics computed
from the placements the scenario actually made (shift_delay_diagnostics): how
many hours later each moved kWh lands, how many kWh land more than 12 h and
24 h later, and how many land EARLIER than their source interval. The
diagnostics only observe the placement; they never change it.

Absolute model dollars run high vs the audited bills. The audited actual and
its window are DERIVED at run time from the committed
data/electric_bill_summary.csv (actual_billed_from_summary): the sum of
current_charges over its bill periods, the first period's start and the last
period's end. For the committed file that is 12 periods summing to
$3,964.13 -> $3,964, over the SAME 365 days as this model's window
(model_window.START through model_window.END). baseline.actual_billed_window
records the audit's window and whether it equals the model's
(same_window_as_model), compared at run time and never assumed.
The run fails closed if the file is missing, malformed or not contiguous, or
if the derived amount is not ACTUAL_BILLED_EXPECTED.
Use the DELTAS, which are driven by correctly-priced on-peak arbitrage.

THE DESTINATION CAP. One figure per run, in kWh per 15-minute interval, checked
after every shift (check_destination_cap, SystemExit on a breach):
  - household with an EV: charger.kw * 0.25 h. It bounds the EV-charger
    occupancy of an interval: detected EV charging already there, plus the EV
    kWh the shift places there, plus (scenarios c/d) the house-load kWh placed
    there. The house shift receives the occupancy left by the EV shift, so the
    two shifts share one cap. For EV energy the cap is the charger's power.
    For house load it is an ASSUMED limit: nothing ties household appliances
    to the charger's rating. It does not bound the interval's whole import,
    because the house's own load in the destination interval is not counted;
  - household.has_ev false: the largest 15-minute import the meter recorded in
    the analysis year, applied to the interval's WHOLE import after the shift
    (existing import plus shifted house load). The figure is measured; using
    it as the limit on shifted load is an assumption.
The artifact states the cap per scenario in scenario_assumptions.*.destination_cap.

SESSION COUNTS IN SCENARIO (b). The seeded draw SELECTS sessions; a selected
session moves energy only if it holds on-peak or off-peak EV kWh. The two
counts are published separately: scenarios.b.sessions_selected (the draw) and
scenarios.b.sessions_moved (selected sessions with energy moved, equal to
scenario_assumptions.b.shift_delay.pools_moved).
"""
import csv
import json
import sys
import datetime as dt

import numpy as np
import pandas as pd

import household as hh
import model_window as MW

CSV = "usage.csv"  # SDG&E Green Button 15-min (skiprows=13)
# The model window is set in ONE place, analysis/model_window.py. This script
# writes the published authority, data/behavior_rebuild.json key `window`,
# from the frame that window selects.
WINDOW_START = MW.START_DT        # first interval of the analysis year
WINDOW_END = MW.END_EXCLUSIVE_DT  # exclusive: the analysis year is dt < this

# ---- rates: identical to billing_model_nem.py (actual bills, 6/1/2026) ----
import rates as R                                          # canonical module
from rates import UDC, CEA, NBC, PCIA, BSC, energy, credit  # canonical bill-derived rates
retail = energy  # netted energy rate (NBC applied on positive physical interval net in bill_monthly)

# The audited actual quoted beside the model baseline, and the window it covers.
# Neither is typed here: actual_billed_from_summary() derives both from the
# committed bill summary when main() runs. ACTUAL_BILLED_EXPECTED is only the
# pin the derived amount is checked against, so a changed summary stops the run
# instead of moving a figure the report quotes.
BILL_SUMMARY_CSV = "electric_bill_summary.csv"      # committed under data/
ACTUAL_BILLED_EXPECTED = 3964


def actual_billed_from_summary(path=None, expected=ACTUAL_BILLED_EXPECTED):
    """(rounded dollars, window dict) read from the bill summary at `path`.

    amount = round(sum of current_charges); window start = the first period's
    first day; end = the last period's last day; days = inclusive calendar
    span; bill_periods = the row count. Fails closed (SystemExit) when the file
    is missing or has no rows, a period or amount does not parse, a row's
    `days` is not its own inclusive span, two consecutive periods leave a gap
    or overlap, or the amount is not `expected` (None skips that one check).
    `same_window_as_model` is NOT set here: main() compares the window with
    the frame it loaded.
    """
    path = hh.ROOT / "data" / BILL_SUMMARY_CSV if path is None else path
    where = "data/" + BILL_SUMMARY_CSV
    try:
        with open(path, newline="") as fh:
            rows = list(csv.DictReader(fh))
    except OSError as e:
        raise SystemExit(
            "behavior_rebuild.py: cannot read %s (%s). The audited actual "
            "quoted beside the model baseline is derived from that file; this "
            "script will not fall back to a typed figure." % (path, e))
    if not rows:
        raise SystemExit("behavior_rebuild.py: %s has no bill periods" % path)

    def day(text):
        return dt.datetime.strptime(text.strip(), "%m/%d/%y").date()

    cents, spans = 0, []
    for n, row in enumerate(rows, start=2):
        try:
            first, last = (day(x) for x in row["period"].split(" - "))
            days = int(row["days"])
            cents += round(float(row["current_charges"]) * 100)
        except (KeyError, TypeError, ValueError) as e:
            raise SystemExit("behavior_rebuild.py: %s line %d does not parse "
                             "(%r)" % (path, n, e))
        if (last - first).days + 1 != days:
            raise SystemExit(
                "behavior_rebuild.py: %s line %d states %d days for a period "
                "spanning %d" % (path, n, days, (last - first).days + 1))
        if spans and (first - spans[-1][1]).days != 1:
            raise SystemExit(
                "behavior_rebuild.py: %s line %d starts %s, which is not the "
                "day after the previous period ends (%s): the periods leave a "
                "gap or overlap, so their sum is not one window's bill"
                % (path, n, first, spans[-1][1]))
        spans.append((first, last))
    amount = round(cents / 100)
    if expected is not None and amount != expected:
        raise SystemExit(
            "behavior_rebuild.py: %s sums to $%.2f, which rounds to $%d, not "
            "the expected $%d (ACTUAL_BILLED_EXPECTED). The summary changed; "
            "check it, then update the pin and every document that quotes the "
            "figure." % (path, cents / 100, amount, expected))
    start, end = spans[0][0], spans[-1][1]
    return amount, {
        "start": start.isoformat(), "end": end.isoformat(),
        "days": (end - start).days + 1,
        "bill_periods": len(rows),
        "source": where + " (sum of current_charges)",
    }


SEED_80 = 42           # scenario (b): the one seeded draw
P_80 = 0.80            # scenario (b): probability a session is kept

# ---- detection / shifting parameters ----
BASE_WIN = 96          # rolling-baseline window (24 h of 15-min intervals)
BASE_Q = 0.20          # baseline percentile
EXCESS_KW = 2.5        # candidate threshold above baseline
# EXCESS_KW deliberately does NOT scale with charger.kw: it screens house-load
# noise above the rolling baseline (HVAC compressors, ovens run 2-4 kW over it),
# which is a property of the house, not the charger — shrinking it for a small
# charger would readmit exactly that noise into candidate runs.
PEAK_MARGIN_KW = 1.0   # minimum clearance of the peak gate over EXCESS_KW
MIN_INTERVALS = 2      # >= 30 min sustained


def _flag(path):
    """Read an intake applicability flag. Present -> it must be a real YAML
    boolean; absent -> None, and the caller decides (failing closed)."""
    v = hh.get(path, required=False)
    if v is not None and v is not True and v is not False:
        raise SystemExit(
            "%s in private/household.yaml must be a YAML boolean (true/false), "
            "got %r — fix the intake before running" % (path, v))
    return v


# household.has_ev — the intake APPLICABILITY flag (DATA-SOURCES-CHEATSHEET.md,
# required_if: always). The FLAG is the authority on whether this household has
# an EV; the presence of data is never read as an inference (CLAUDE.md 0).
#   false  -> no charger.kw is read (a present one contradicts the flag), the EV
#             detector returns nothing, and the EV-domain outputs are published
#             as explicit not_applicable stubs;
#   true   -> charger.kw is required, as it always has been;
#   absent -> NOT read as "no EV". The flag postdates some intake files, so its
#             absence keeps the original hard requirement on charger.kw, which
#             is the fail-closed backstop: a household with no EV has no
#             charger.kw either, so such a run refuses (naming the flag) rather
#             than publishing EV findings for a house that has none.
HAS_EV = _flag("household.has_ev")
# Everything EV in this module keys off this one predicate:
EV_ANALYSIS = HAS_EV is not False
# charger power — per-house hardware, from private/household.yaml
# (analysis/household.py; fails closed — run the intake interview in
# DATA-SOURCES-CHEATSHEET.md). Used both as the destination cap when shifting
# EV energy and to derive the session-detection gate below.
_charger_kw = hh.get("charger.kw", required=False)
if not EV_ANALYSIS:
    if _charger_kw is not None:
        raise SystemExit(
            "behavior_rebuild: household.has_ev is false but charger.kw = %s is\n"
            "present in private/household.yaml — the flag and the data contradict\n"
            "each other. The flag is the authority, so the intake has to settle\n"
            "it: set household.has_ev: true, or remove the stale charger block."
            % (_charger_kw,))
    CHARGER_KW = CAP_KWH = PEAK_KW = None
elif _charger_kw is None:
    raise SystemExit(
        "behavior_rebuild: charger.kw is missing from private/household.yaml.\n"
        "It gates EV session detection and caps the destination power when\n"
        "shifted charging is re-placed, so it is required whenever the household\n"
        "has an EV — and a missing charger is NOT read as evidence of no EV.\n"
        "If this household HAS an EV: run the intake interview\n"
        "(DATA-SOURCES-CHEATSHEET.md, charger_kw).\n"
        "If it has NO EV: say so explicitly — set household.has_ev: false in\n"
        "private/household.yaml — and the EV scenarios publish as not_applicable\n"
        "instead of being guessed.")
else:
    CHARGER_KW = float(_charger_kw)
    CAP_KWH = CHARGER_KW * 0.25   # max EV kWh per 15-min interval
    # Session gate (EV signature): a session's peak excess over the house baseline
    # must reach ~70% of the charger's nameplate — a real charge block sustains near
    # nameplate, and the 30% margin absorbs voltage derating, ramp edges landing in
    # a 15-min average, and concurrent solar offset. Capped at 8 kW: no house load
    # here sustains 8 kW above baseline, so demanding more of a bigger charger adds
    # nothing. For this house's 11.5 kW charger: min(8.0, 0.7*11.5) = 8.0, the
    # original bill-validated signature, unchanged.
    # Fail-closed floor: the peak gate must sit a real margin ABOVE the candidate
    # threshold or it stops discriminating anything — once 0.7*charger.kw falls to
    # EXCESS_KW the "session peak" test collapses into the appliance-noise test and
    # every sustained HVAC/oven block reads as an EV session, silently corrupting
    # the behavior scenarios and every downstream consumer. Require at least
    # PEAK_MARGIN_KW of clearance (0.7*charger.kw >= EXCESS_KW + 1.0, i.e.
    # charger.kw >= 5.0); below that this power-signature detector cannot tell the
    # charger from the house, so it refuses rather than guesses.
    if 0.7 * CHARGER_KW < EXCESS_KW + PEAK_MARGIN_KW:
        raise SystemExit(
            "behavior_rebuild: cannot discriminate EV charging from house load with\n"
            "charger.kw = %g kW (private/household.yaml).\n"
            "The session-peak gate would be 0.7 * %g = %.2f kW above the rolling\n"
            "baseline, less than %g kW clear of the %g kW appliance-noise threshold.\n"
            "Household loads (HVAC compressors, ovens) run 2-4 kW above baseline, so\n"
            "at this level a power-signature detector classifies sustained house load\n"
            "as EV charging and silently corrupts the behavior-savings scenarios and\n"
            "every downstream consumer. This detector needs 0.7 * charger.kw >= %g kW\n"
            "(a charger of at least ~5 kW sustained output).\n"
            "EV-shift analysis is NOT DETERMINED for this hardware. To settle it,\n"
            "bring independent evidence of when the EV charged instead of inferring\n"
            "it from whole-house power: the vehicle's or EVSE vendor's charging\n"
            "records, or a sub-metered (CT-clamped) EVSE circuit."
            % (CHARGER_KW, CHARGER_KW, 0.7 * CHARGER_KW, PEAK_MARGIN_KW, EXCESS_KW,
               EXCESS_KW + PEAK_MARGIN_KW))
    PEAK_KW = min(8.0, 0.7 * CHARGER_KW)


def _not_applicable(what):
    """Explicit stub for an EV-domain output in a household the intake says has
    no EV. not_applicable, NOT not_determined: the intake DID determine the
    answer — the domain does not exist for this household. Same contract and
    wording as extended_findings.py's stubs, which govern the same flag."""
    return {
        "not_applicable": True,
        "reason": ("household.has_ev is false (intake applicability flag, "
                   "DATA-SOURCES-CHEATSHEET.md) — %s does not apply to this "
                   "household; set the flag true and complete the intake "
                   "(charger.kw) to compute it" % what),
    }

# ---- battery parameters (Powerwall 3 hardware spec, NOT household config) ----
BATT_KWH = 13.5        # usable
BATT_KW = 11.5         # continuous DISCHARGE power (Tesla datasheet, on-grid)
BATT_STEP = BATT_KW * 0.25
ETA = np.sqrt(0.90)    # one-way efficiency (90% round-trip)
# Continuous CHARGE power, single unit / no expansions (issue #40). Tesla's own
# official 2025 Powerwall 3 Datasheet gives this as a DIFFERENT, lower figure
# than BATT_KW's discharge rating. Canonical URL:
# https://energylibrary.tesla.com/docs/Public/EnergyStorage/Powerwall/3/Datasheet/en-us/Powerwall-3-Datasheet.pdf
# (retrieved 2026-08-03 via a third-party mirror; see research/battery-
# research-notes.md). Not applied by default anywhere in this module -- see
# battery_sim()'s charge_kw parameter.
BATT_CHARGE_KW = 5.0


def load():
    df = pd.read_csv(CSV, skiprows=13)
    df.columns = [c.strip() for c in df.columns]
    df["dt"] = pd.to_datetime(df["Date"] + " " + df["Start Time"],
                              format="%m/%d/%Y %I:%M %p")
    for c in ["Consumption", "Generation"]:
        df[c] = pd.to_numeric(df[c])
    end = WINDOW_END
    df = df[(df.dt >= WINDOW_START) & (df.dt < end)]
    df = df.sort_values("dt").reset_index(drop=True)
    # Fail closed before ANY consumer computes: this loader feeds the dispatch,
    # package, findings and carbon pipelines, and a wholly missing day silently
    # shrinks every figure they publish (the October-gap failure shape). The
    # expected calendar comes from the fixed window, not from the data.
    R.validate_interval_coverage(
        zip(df.dt.dt.date, df.dt.dt.hour + df.dt.dt.minute / 60),
        MW.START, MW.END)
    df["hour"] = df.dt.dt.hour + df.dt.dt.minute / 60
    # Weekend windows also apply on the eight tariff holidays; rates.off_peak_day
    # is the single source of that rule (confirmed against the bills, see
    # analysis/tou_audit.py). A bare weekday test silently drops it.
    df["wkend"] = df.dt.dt.date.map(R.off_peak_day)
    df["seas"] = np.where(df.dt.dt.month.isin(sorted(R.SUMMER_MONTHS)), "S", "W")
    df["ym"] = df.dt.dt.to_period("M")

    # TOU assignment comes from the canonical module, not a local copy of the rule.
    df["p"] = [R.period_at(t) for t in df.dt]
    return df


from rates import bill_nem_monthly as _bnm

def bill_monthly(frame, imp="imp", exp="exp"):
    """Monthly per-TOU-period NEM netting -> {month: $} (canonical engine)."""
    return _bnm(frame, imp, exp)


def bill(frame, imp="imp", exp="exp"):
    return sum(bill_monthly(frame, imp, exp).values())


# ------------------------------------------------------------------ detection
def detect_sessions(d):
    """(ev kWh per interval, [(start, end, kWh)]) — EV charge blocks in `d`.

    With household.has_ev false there is nothing to detect: the detector is a
    power-signature test that needs charger.kw to set its gate, and inventing a
    gate for a house the intake says has no EV would classify house load as
    charging. Every consumer re-detects through this function, so returning an
    EV-free year here is what keeps the whole pipeline runnable for such a
    household."""
    if not EV_ANALYSIS:
        return np.zeros(len(d)), []
    kW = d.Consumption.values * 4.0
    base = pd.Series(kW).rolling(BASE_WIN, center=True, min_periods=24) \
                        .quantile(BASE_Q).values
    exc = kW - base
    cand = exc >= EXCESS_KW
    ev = np.zeros(len(d))
    sessions = []
    i, n = 0, len(d)
    while i < n:
        if not cand[i]:
            i += 1
            continue
        j = i
        while j + 1 < n and cand[j + 1]:
            j += 1
        if (j - i + 1) >= MIN_INTERVALS and exc[i:j + 1].max() >= PEAK_KW:
            e = np.clip(exc[i:j + 1], 0, CHARGER_KW) * 0.25
            e = np.minimum(e, d.Consumption.values[i:j + 1])
            ev[i:j + 1] = e
            sessions.append((i, j, e.sum()))
        i = j + 1
    return ev, sessions


# ------------------------------------------------------------------ shifting
def build_sop_index(d):
    """Chronological array of SOP interval indices + their timestamps."""
    idx = np.where(d.p.values == "sop")[0]
    return idx, d.dt.values[idx]


def place_energy(add, amount, start_ts, sop_idx, sop_ts, headroom_base, cap,
                 log=None):
    """Pour `amount` kWh into SOP intervals at/after start_ts, respecting a
    destination cap of `cap` kWh per 15-min interval net of `headroom_base`,
    the kWh already counted against the cap in each interval before this
    shift (see THE DESTINATION CAP in the module docstring), and net of what
    this shift already added. Mutates `add`. Returns unplaced remainder (0
    unless we run off the end of the data; then we retry from the latest
    available overnight window).

    `log`, when a list, receives one (destination index, kWh, backward) tuple
    per pour, in the order poured. It only observes; placement is identical
    with or without it."""
    k = np.searchsorted(sop_ts, np.datetime64(start_ts))
    for q in range(k, len(sop_idx)):
        if amount <= 1e-9:
            return 0.0
        i = sop_idx[q]
        room = cap - headroom_base[i] - add[i]
        if room > 1e-9:
            put = min(room, amount)
            add[i] += put
            amount -= put
            if log is not None:
                log.append((int(i), float(put), False))
    if amount > 1e-9:  # sessions near the end of the data window: fill backward
        for q in range(len(sop_idx) - 1, -1, -1):
            if amount <= 1e-9:
                break
            i = sop_idx[q]
            room = cap - headroom_base[i] - add[i]
            if room > 1e-9:
                put = min(room, amount)
                add[i] += put
                amount -= put
                if log is not None:
                    log.append((int(i), float(put), True))
    return amount


def _pair_fifo(src_idx, src_kwh, placed):
    """Pair one pool's source kWh with its destination pours, first in first
    out: the earliest source kWh takes the first kWh poured. Returns
    [(source index, destination index, kWh, backward)]. place_energy pours a
    pool as one lump, so SOME pairing rule is needed to give each kWh a delay;
    FIFO is the one named in the artifact."""
    pairs = []
    j = 0
    rem = placed[0][1] if placed else 0.0
    for i, e in zip(src_idx, src_kwh):
        while e > 1e-12 and j < len(placed):
            take = min(e, rem)
            if take > 0:
                pairs.append((int(i), placed[j][0], float(take), placed[j][2]))
            e -= take
            rem -= take
            if rem <= 1e-12:
                j += 1
                rem = placed[j][1] if j < len(placed) else 0.0
    return pairs


def _weighted_quantile(values, weights, q):
    """Smallest value v such that the weight at or below v is >= q of the
    total weight (kWh-weighted, no interpolation)."""
    order = np.argsort(values, kind="stable")
    v = np.asarray(values, dtype=float)[order]
    cum = np.cumsum(np.asarray(weights, dtype=float)[order])
    return float(v[np.searchsorted(cum, q * cum[-1] - 1e-9)])


def shift_delay_diagnostics(ts, trace, pool_name):
    """How much LATER each moved kWh lands, from the placements a shift made.

    ts: the frame's interval start times. trace: one dict per pool the shift
    moved (an EV session, or one day's house load) with src_idx, src_kwh,
    placed (place_energy's log) and unplaced. Delay = destination interval
    start minus source interval start, in wall-clock hours, per kWh under the
    FIFO pairing. Completion delay = a pool's latest destination start minus
    its latest source start. Read-only: it never touches the placement.
    """
    ts = np.asarray(ts, dtype="datetime64[ns]")
    hour = np.timedelta64(1, "h")
    delays, kwh, backward, completion = [], [], [], []
    unplaced = 0.0
    for pool in trace:
        unplaced += pool["unplaced"]
        pairs = _pair_fifo(pool["src_idx"], pool["src_kwh"], pool["placed"])
        if not pairs:
            continue
        for si, di, e, back in pairs:
            delays.append(float((ts[di] - ts[si]) / hour))
            kwh.append(e)
            backward.append(back)
        last_src = max(si for si, _di, _e, _b in pairs)
        last_dst = max(di for _si, di, _e, _b in pairs)
        completion.append(float((ts[last_dst] - ts[last_src]) / hour))
    out = {
        "pool": pool_name,
        "pairing": ("first in, first out within each pool, in the order the "
                    "placement rule poured the energy"),
        "delay_is": ("destination interval start minus source interval start, "
                     "wall-clock hours"),
        "pools_moved": len(completion),
        "kwh_moved": round(float(sum(kwh)), 1),
        "kwh_unplaced": round(float(unplaced), 1),
    }
    if not kwh:
        return out
    dl = np.asarray(delays)
    kw = np.asarray(kwh)
    bk = np.asarray(backward, dtype=bool)
    comp = np.asarray(completion)
    out.update({
        "delay_hours_per_kwh": {
            "min": round(float(dl.min()), 2),
            "median": round(_weighted_quantile(dl, kw, 0.5), 2),
            "p90": round(_weighted_quantile(dl, kw, 0.9), 2),
            "max": round(float(dl.max()), 2)},
        "kwh_delayed_over_12h": round(float(kw[dl > 12].sum()), 1),
        "kwh_delayed_over_24h": round(float(kw[dl > 24].sum()), 1),
        "kwh_placed_earlier_than_source": round(float(kw[dl < 0].sum()), 1),
        "kwh_placed_by_backward_search": round(float(kw[bk].sum()), 1),
        "completion_delay_hours_per_pool": {
            "median": round(_weighted_quantile(comp, np.ones(len(comp)), 0.5), 2),
            "p90": round(_weighted_quantile(comp, np.ones(len(comp)), 0.9), 2),
            "max": round(float(comp.max()), 2)},
        "pools_completing_over_12h_later": int((comp > 12).sum()),
        "pools_completing_over_24h_later": int((comp > 24).sum()),
    })
    return out


# ------------------------------------------------------------------ band split
# Where a shift's kWh CAME FROM and WENT, by tariff band. Read off the
# placement trace; it observes the shift and never changes it.
SOURCE_BANDS = ("on_peak", "off_peak_9pm_to_midnight", "off_peak_other_hours",
                "super_off_peak")
DESTINATION_GROUPS = ("super_off_peak_midnight_to_6am", "super_off_peak_6am_to_2pm",
                      "not_super_off_peak")
BAND_DEFINITIONS = {
    "on_peak": "4pm to 9pm, every day",
    "off_peak_9pm_to_midnight": "off-peak intervals starting at or after 9pm",
    "off_peak_other_hours": ("every other off-peak interval: weekday 6am to 10am and "
                             "2pm to 4pm, and 2pm to 4pm on weekends and holidays"),
    "super_off_peak": "midnight to 6am every day, plus the daytime windows below",
    "super_off_peak_midnight_to_6am": "super-off-peak intervals starting before 6am",
    "super_off_peak_6am_to_2pm": ("super-off-peak intervals starting at or after 6am: "
                                  "weekday 10am to 2pm, and 6am to 2pm on weekends and "
                                  "holidays"),
    "not_super_off_peak": "any destination outside super-off-peak (none is expected)",
    "source": "the canonical assignment, rates.period_at, plus the interval's clock hour",
}

# Interval-mean import power at or above which battery_dispatch_policies.run_batt
# (household with an EV) withholds an interval outside on-peak from battery
# service. That test is NOT this module's session detector: it looks at one
# interval's total import, with no baseline, no minimum duration and no peak
# gate. high_power_census() measures the two side by side.
HIGH_POWER_KW = 2.5


def source_band(period, hour):
    if period == "on":
        return "on_peak"
    if period == "sop":
        return "super_off_peak"
    return "off_peak_9pm_to_midnight" if hour >= 21 else "off_peak_other_hours"


def destination_group(period, hour):
    if period != "sop":
        return "not_super_off_peak"
    return "super_off_peak_midnight_to_6am" if hour < 6 else "super_off_peak_6am_to_2pm"


def _r1(table):
    return {k: (_r1(v) if isinstance(v, dict) else round(float(v), 1))
            for k, v in table.items()}


def shift_band_split(periods, hours, ts, trace):
    """Source kWh by band, destination kWh by group, and the two crossed, for
    the pools in `trace` (shift_ev's / shift_house's record of what it moved).

    Source and destination totals need no pairing rule. The cross table and
    the kWh placed earlier than their source use the same first-in-first-out
    pairing as shift_delay_diagnostics. Read-only."""
    ts = np.asarray(ts, dtype="datetime64[ns]")
    src = {b: 0.0 for b in SOURCE_BANDS}
    dst = {g: 0.0 for g in DESTINATION_GROUPS}
    cross = {b: {g: 0.0 for g in DESTINATION_GROUPS} for b in SOURCE_BANDS}
    earlier = {b: 0.0 for b in SOURCE_BANDS}
    unplaced = 0.0
    for pool in trace:
        unplaced += pool["unplaced"]
        for i, e in zip(pool["src_idx"], pool["src_kwh"]):
            src[source_band(periods[i], hours[i])] += float(e)
        for di, put, _back in pool["placed"]:
            dst[destination_group(periods[di], hours[di])] += float(put)
        for si, di, e, _back in _pair_fifo(pool["src_idx"], pool["src_kwh"], pool["placed"]):
            band = source_band(periods[si], hours[si])
            cross[band][destination_group(periods[di], hours[di])] += e
            if ts[di] < ts[si]:
                earlier[band] += e
    return {
        "source_kwh_by_band": _r1(src),
        "source_kwh_total": round(sum(src.values()), 1),
        "destination_kwh_by_group": _r1(dst),
        "destination_kwh_total": round(sum(dst.values()), 1),
        "kwh_unplaced": round(float(unplaced), 1),
        "source_band_to_destination_group_kwh": _r1(cross),
        "kwh_placed_earlier_than_source_by_source_band": _r1(earlier),
        "kwh_placed_earlier_than_source": round(sum(earlier.values()), 1),
    }


def high_power_census(periods, hours, imp, ev):
    """Per band: the intervals whose mean import power is >= HIGH_POWER_KW, the
    import they hold, and how much of it the session detector calls EV.

    import_kwh_not_moved_by_scenario_a is what stays in those intervals after
    the full EV shift: scenario (a) moves detected EV kWh out of on-peak and
    off-peak intervals and nothing else."""
    out = {}
    hot = np.asarray(imp, dtype=float) * 4.0 >= HIGH_POWER_KW
    bands = np.array([source_band(p, h) for p, h in zip(periods, hours)])
    for band in SOURCE_BANDS:
        m = hot & (bands == band)
        no_ev = m & (np.asarray(ev) <= 0)
        moved = 0.0 if band == "super_off_peak" else float(np.asarray(ev)[m].sum())
        out[band] = {
            "intervals": int(m.sum()),
            "import_kwh": round(float(np.asarray(imp)[m].sum()), 1),
            "detected_ev_kwh": round(float(np.asarray(ev)[m].sum()), 1),
            "intervals_with_no_detected_ev": int(no_ev.sum()),
            "import_kwh_in_intervals_with_no_detected_ev":
                round(float(np.asarray(imp)[no_ev].sum()), 1),
            "import_kwh_not_moved_by_scenario_a":
                round(float(np.asarray(imp)[m].sum()) - moved, 1),
        }
    return out


def shift_channel_summary(periods, hours, imp_before, exp_before, load_after,
                          imp_after, exp_after, absorbed):
    """Published account of one scenario's channels (kWh, 0.1 resolution)."""
    added = added_load(imp_before, load_after)
    groups = np.array([destination_group(q, h) for q, h in zip(periods, hours)])
    by_group = {g: float(absorbed[groups == g].sum()) for g in DESTINATION_GROUPS}
    added_by_group = {g: float(added[groups == g].sum()) for g in DESTINATION_GROUPS}
    if abs((imp_after.sum() - exp_after.sum())
           - (np.sum(imp_before) - np.sum(exp_before))) > 1e-6:
        raise SystemExit("behavior_rebuild: a shift changed the year's net energy")
    return {
        "kwh_added_to_destination_intervals": round(float(added.sum()), 1),
        "kwh_added_by_destination_group": _r1(added_by_group),
        "kwh_met_by_recorded_export": round(float(absorbed.sum()), 1),
        "kwh_met_by_recorded_export_by_destination_group": _r1(by_group),
        "kwh_added_to_import": round(float(added.sum() - absorbed.sum()), 1),
        "destination_intervals_with_recorded_export":
            int(((added > 1e-9) & (np.asarray(exp_before) > 0)).sum()),
        "imports_kwh_after": round(float(imp_after.sum()), 1),
        "exports_kwh_after": round(float(exp_after.sum()), 1),
        "largest_interval_import_kwh_before": round(float(np.max(imp_before)), 3),
        "largest_interval_import_kwh_after": round(float(imp_after.max()), 3),
    }


def _conserve(imp_in, out, what):
    """CLAUDE.md 1b: shifted load is MOVED, never lost. place_energy hands back
    anything it could not place (every destination interval at the cap for the
    rest of the year); that energy has already been subtracted from the source
    intervals, so an unplaced remainder would silently delete load and make the
    shifted year look cheaper than the physics allows."""
    lost = float(imp_in.sum() - out.sum())
    if abs(lost) > 1e-6:
        raise SystemExit(
            "behavior_rebuild: %s lost %.3f kWh — the destination cap left no "
            "room for energy already taken out of the source intervals. The "
            "scenario is not a shift, so it is not published; check the "
            "destination cap (charger.kw, or the observed-import cap used when "
            "household.has_ev is false)." % (what, lost))
    return out


def added_load(imp_before, imp_after):
    """kWh a shift ADDED per interval: the positive part of the change in the
    load series. Exact for these shifts, whose source intervals (on-peak,
    off-peak) and destination intervals (super-off-peak) never coincide."""
    return np.clip(np.asarray(imp_after, dtype=float)
                   - np.asarray(imp_before, dtype=float), 0.0, None)


def check_destination_cap(occupancy, added, cap, what):
    """Fail closed unless every interval a shift added load to is at or below
    the destination cap. `occupancy` is the kWh counted against the cap in
    each interval AFTER every shift applied so far; `added` marks the
    destination intervals. Independent of place_energy's own room test."""
    occupancy = np.asarray(occupancy, dtype=float)
    over = (np.asarray(added, dtype=float) > 1e-9) & (occupancy > cap + 1e-9)
    if over.any():
        raise SystemExit(
            "behavior_rebuild: %s leaves %d destination interval(s) above the "
            "%.4f kWh destination cap (largest %.4f kWh). The scenario is not "
            "published." % (what, int(over.sum()), cap, float(occupancy[over].max())))


def physical_channels(imp_before, exp_before, imp_after):
    """(import, export, absorbed) per interval for a shifted load series.

    imp_before / exp_before are the meter's two channels. imp_after is the
    same year with load moved: imp_before minus the load removed from source
    intervals plus the load added to destination intervals. Added load in an
    interval first reduces the export recorded in that interval; only the
    remainder raises import. Removed load reduces import and leaves export
    as recorded. `absorbed` is the added kWh met by recorded export.

    The 15-minute record cannot show whether load and export coincide inside
    an interval; this rule assumes they do. The signed interval net
    (import - export) is the same as pairing imp_after with exp_before, so a
    consumer that reads only the net is unaffected; one that reads the two
    channels separately is not. Fails closed on a negative channel or a
    changed net."""
    before = np.asarray(imp_before, dtype=float)
    exp0 = np.asarray(exp_before, dtype=float)
    after = np.asarray(imp_after, dtype=float)
    absorbed = np.minimum(added_load(before, after), exp0)
    imp = after - absorbed
    exp = exp0 - absorbed
    if (imp < -1e-9).any() or (exp < -1e-9).any() or (absorbed < 0).any():
        raise SystemExit("behavior_rebuild: a shifted channel is negative")
    if (exp > exp0 + 1e-12).any():
        raise SystemExit("behavior_rebuild: a shift raised export above the "
                         "meter's record")
    if np.abs((imp - exp) - (after - exp0)).max(initial=0.0) > 1e-9:
        raise SystemExit("behavior_rebuild: routing shifted load through "
                         "recorded export changed an interval's net")
    return np.clip(imp, 0.0, None), np.clip(exp, 0.0, None), absorbed


def shift_ev(d, ev, sessions, session_mask, sop_idx, sop_ts, trace=None):
    """Move on-peak + off-peak EV energy of selected sessions to SOP starting
    at the next midnight. Returns (new_load, kwh_moved): new_load is the
    import series with the load moved and export untouched. Pass it to
    physical_channels() for the import and export channels after the shift.

    No trip deadline or vehicle availability is checked (see the module
    docstring). `trace`, when a list, receives one record per moved session
    for shift_delay_diagnostics; it does not change the shift."""
    imp = d.Consumption.values.astype(float).copy()
    add = np.zeros(len(d))
    p = d.p.values
    moved = 0.0
    for sel, (a, b, _tot) in zip(session_mask, sessions):
        if not sel:
            continue
        sl = slice(a, b + 1)
        movable = np.where(np.isin(p[sl], ["on", "off"]), ev[sl], 0.0)
        amt = movable.sum()
        if amt <= 0:
            continue
        imp[sl] -= movable
        start = (pd.Timestamp(d.dt.values[a]).normalize() + pd.Timedelta(days=1))
        log = None if trace is None else []
        left = place_energy(add, amt, start, sop_idx, sop_ts, ev, CAP_KWH, log)
        if trace is not None:
            nz = np.nonzero(movable)[0]
            trace.append({"src_idx": a + nz, "src_kwh": movable[nz],
                          "placed": log, "unplaced": float(left)})
        moved += amt - left
    # EV occupancy after the shift: charging the shift left in place (every
    # destination is super-off-peak, where no EV kWh is removed) plus the kWh
    # placed. Checked at the destination intervals.
    check_destination_cap(ev + add, add, CAP_KWH, "the EV shift")
    return _conserve(d.Consumption.values, imp + add, "the EV shift"), moved


def shift_house(d, imp_in, ev, frac, sop_idx, sop_ts, cap, trace=None, *,
                occupied=None):
    """Move `frac` of remaining (non-EV) on-peak import, per day, to the next
    overnight SOP window (spread by the same fill rule, capped at `cap` kWh per
    destination interval).

    `occupied` is the kWh already counted against `cap` in each interval
    BEFORE this shift: with an EV, the detected EV charging left in the
    interval plus the kWh an earlier EV shift placed there; with no EV, the
    interval's whole import. Left out, it is the interval's whole import
    (`imp_in`), the reading that counts the most against the cap. The shift
    fills only the room left, and the occupancy after it is checked against
    `cap` at every destination.

    `frac` is an ASSUMED movable share of every on-peak interval; no appliance
    is identified. `trace` is as in shift_ev, one record per day."""
    imp = imp_in.copy()
    add = np.zeros(len(d))
    occupied = np.asarray(imp_in if occupied is None else occupied, dtype=float)
    p = d.p.values
    onpk = (p == "on")
    take = np.where(onpk, np.clip(imp - ev, 0, None) * frac, 0.0)
    # note: imp_in already has EV session energy removed in scenarios c/d, and
    # `ev` is zeroed at moved intervals before calling (see below), so `take`
    # never double-taxes EV energy.
    moved = 0.0
    days = pd.Series(d.dt.dt.normalize())
    for day, grp in pd.DataFrame({"day": days, "i": np.arange(len(d))}).groupby("day"):
        ii = grp.i.values
        amt = take[ii].sum()
        if amt <= 1e-9:
            continue
        imp[ii] -= take[ii]
        log = None if trace is None else []
        left = place_energy(add, amt, day + pd.Timedelta(days=1), sop_idx, sop_ts,
                            occupied, cap, log)
        if trace is not None:
            nz = ii[np.nonzero(take[ii])[0]]
            trace.append({"src_idx": nz, "src_kwh": take[nz],
                          "placed": log, "unplaced": float(left)})
        moved += amt - left
    check_destination_cap(occupied + add, add, cap, "the house-load shift")
    return _conserve(imp_in, imp + add, "the house-load shift"), moved


# ------------------------------------------------------------------ battery
def battery_sim(d, imp_in, exp_in, charge_kw=None):
    """13.5 kWh, 11.5 kW discharge, 90% RTE. Charge from would-be exports
    outside on-peak, top up from grid during the overnight (0-6) SOP window,
    discharge on-peak.

    charge_kw (issue #40) is the CHARGE-direction power cap (both the exports
    branch and the grid-top-up branch use it), separate from BATT_KW's
    discharge cap; defaults to None, which reuses BATT_KW for both directions
    -- byte-for-byte the prior symmetric behavior."""
    imp = imp_in.copy(); exp = exp_in.copy()
    p = d.p.values; hour = d.hour.values
    soc = 0.0
    chg_step = (BATT_KW if charge_kw is None else charge_kw) * 0.25
    for i in range(len(d)):
        dis_step = BATT_STEP
        step = chg_step
        if p[i] == "on":
            out = min(imp[i], dis_step, soc * ETA)
            imp[i] -= out
            soc -= out / ETA
        else:
            if exp[i] > 0 and soc < BATT_KWH:
                ch = min(exp[i], step, (BATT_KWH - soc) / ETA)
                exp[i] -= ch
                soc += ch * ETA
                step -= ch
            if p[i] == "sop" and hour[i] < 6 and soc < BATT_KWH and step > 0:
                ch = min(step, (BATT_KWH - soc) / ETA)
                imp[i] += ch
                soc += ch * ETA
    return imp, exp


# ------------------------------------------------------------------ main
def main():
    d = load()
    d["imp"] = d.Consumption.astype(float)
    d["exp"] = d.Generation.astype(float)
    actual_billed, billed_window = actual_billed_from_summary()
    billed_window["same_window_as_model"] = bool(
        billed_window["start"] == str(d.dt.min().date())
        and billed_window["end"] == str(d.dt.max().date()))
    billed_phrase = "%d bill periods, %s through %s" % (
        billed_window["bill_periods"], billed_window["start"], billed_window["end"])
    if not billed_window["same_window_as_model"]:
        billed_phrase += ", not this model's window"
    base_monthly = bill_monthly(d)
    base_bill = sum(base_monthly.values())

    ev, sessions = detect_sessions(d)
    if EV_ANALYSIS and not sessions:
        # Loud but non-fatal: an export from a genuinely EV-free house is a
        # legitimate zero, but a mis-set charger.kw must never zero out the EV
        # scenarios silently.
        bang = "!" * 74
        print("\n".join([
            "", bang,
            "WARNING: ZERO EV charging sessions detected across the whole year.",
            bang,
            "Detection is tuned via charger.kw in private/household.yaml:",
            "  charger.kw = %g kW  ->  session peak gate %g kW above the house"
            % (CHARGER_KW, PEAK_KW),
            "  baseline (candidate threshold %g kW, >= %d contiguous 15-min"
            % (EXCESS_KW, MIN_INTERVALS),
            "  intervals).",
            "If this house HAS an EV, check before trusting these results:",
            "  - charger.kw matches the EVSE's real sustained output (circuit or",
            "    vehicle onboard-charger limited, not the wall unit's nameplate);",
            "  - the Green Button export actually covers charging days;",
            "  - a charger near the ~5 kW admission floor clears the %g kW peak"
            % (PEAK_KW,),
            "    gate only barely; 15-min averaging can smear its peaks below it.",
            "If the house genuinely has no EV, scenarios a/b correctly show $0.",
            bang, "",
        ]), file=sys.stderr)
    d["ev"] = ev
    p = d.p.values
    ev_tot = ev.sum()
    ev_on = ev[p == "on"].sum()
    ev_off = ev[p == "off"].sum()
    ev_sop = ev[p == "sop"].sum()
    sop_idx, sop_ts = build_sop_index(d)

    imp0 = d.imp.values.astype(float)
    exp0 = d.exp.values.astype(float)
    channels = {}

    def run(imp_new, label, key):
        # Bill the two channels the shift leaves: added load is met by the
        # export recorded in its interval before it raises import.
        imp_p, exp_p, absorbed = physical_channels(imp0, exp0, imp_new)
        f = d.copy()
        f["imp"], f["exp"] = imp_p, exp_p
        monthly = bill_monthly(f)
        tot = sum(monthly.values())
        # The engine reads period sums of (import - export) and the positive
        # interval net, both unchanged by the routing: the same year billed
        # with the load series against the recorded export gives the same
        # balance. Checked, not assumed.
        g = d.copy()
        g["imp"] = imp_new
        if abs(tot - bill(g)) > 1e-6:
            raise SystemExit("behavior_rebuild: scenario %s bills differently "
                             "on the routed channels and on the load series"
                             % key)
        channels[key] = shift_channel_summary(p, d.hour.values, imp0, exp0,
                                              imp_new, imp_p, exp_p, absorbed)
        return dict(label=label,
                    bill=round(tot, 2),
                    saved=round(base_bill - tot, 2),
                    month_min=round(min(monthly.values()), 2),
                    month_max=round(max(monthly.values()), 2))

    results = {"window": {"start": str(d.dt.min()), "end": str(d.dt.max()),
                          "days": int(d.dt.dt.date.nunique())},
               "baseline": {"model_bill": round(base_bill, 2),
                            "actual_billed": actual_billed,
                            "month_min": round(min(base_monthly.values()), 2),
                            "month_max": round(max(base_monthly.values()), 2),
                            "imports_kwh": round(float(d.imp.sum()), 1),
                            "exports_kwh": round(float(d.exp.sum()), 1),
                            "onpeak_import_kwh": round(float(d.imp[p == "on"].sum()), 1)},
               "detection": ({"rule": ("power >= rolling-24h-20th-pct baseline + %g kW, "
                                       ">=30 min contiguous, session peak excess >= %g kW; "
                                       "EV kWh = clip(excess,0,%gkW)*0.25h, <= interval import"
                                       % (EXCESS_KW, PEAK_KW, CHARGER_KW)),
                              "sessions": len(sessions),
                              "ev_kwh_total": round(float(ev_tot), 1),
                              "ev_kwh_expected": 13100,
                              "ev_kwh_onpeak": round(float(ev_on), 1),
                              "ev_kwh_offpeak": round(float(ev_off), 1),
                              "ev_kwh_sop_already": round(float(ev_sop), 1),
                              "avg_session_kwh": round(float(ev_tot) / max(len(sessions), 1), 1)}
                             if EV_ANALYSIS else
                             _not_applicable("EV charging detection")),
               "scenarios": {}}
    # Added AFTER the existing keys so every earlier key keeps its position.
    results["baseline"]["actual_billed_window"] = billed_window
    assumptions = {}
    ts = d.dt.values
    EV_CAP = None if not EV_ANALYSIS else {
        "kwh_per_15_minute_interval": round(CAP_KWH, 4),
        "kw": CHARGER_KW,
        "counts_against_cap": ("detected EV charging already in the interval "
                               "plus the EV kWh the shift places there"),
        "basis": "charger power (charger.kw, household intake)",
        "whole_interval_import_capped": False,
        "checked": "after the shift, at every destination interval",
    }
    EV_LIMITS = {
        "kind": "compliance scenario",
        "trip_deadline_enforced": False,
        "vehicle_availability_modeled": False,
        "constraints_enforced": ["destination power cap per 15-minute interval",
                                 "energy conservation"],
        "destination_rule": ("super-off-peak intervals with room, from the "
                             "midnight after the session starts, forward "
                             "without a time limit; backward from the end of "
                             "the data window when the forward search runs out"),
    }

    if EV_ANALYSIS:
        all_mask = [True] * len(sessions)
        rng = np.random.default_rng(SEED_80)
        mask80 = [bool(rng.random() < P_80) for _ in sessions]

        # (a) EV-only, 100 %
        traceA = []
        impA, movedA = shift_ev(d, ev, sessions, all_mask, sop_idx, sop_ts, traceA)
        assumptions["a"] = dict(
            EV_LIMITS, destination_cap=EV_CAP, selection="all detected sessions",
            sessions_detected=len(sessions),
            shift_delay=shift_delay_diagnostics(ts, traceA, "EV session"))
        a = run(impA, "a: EV-only, 100% compliance", "a"); a["kwh_moved"] = round(movedA, 1)
        results["scenarios"]["a"] = a

        # (b) EV-only, 80 %
        traceB = []
        impB, movedB = shift_ev(d, ev, sessions, mask80, sop_idx, sop_ts, traceB)
        assumptions["b"] = dict(
            EV_LIMITS, destination_cap=EV_CAP, selection="single seeded draw",
            selection_seed=SEED_80,
            selection_probability=P_80, selection_draws_run=1,
            sessions_detected=len(sessions),
            sessions_selected=int(sum(mask80)),
            shift_delay=shift_delay_diagnostics(ts, traceB, "EV session"))
        b = run(impB, "b: EV-only, 80% compliance (seeded)", "b")
        b["kwh_moved"] = round(movedB, 1)
        # Two different counts, published apart: the draw SELECTS sessions,
        # and only a selected session holding on-peak or off-peak EV energy
        # MOVES any. sessions_moved is the second, taken from the placement
        # trace, never from the draw.
        b["sessions_selected"] = int(sum(mask80))
        b["sessions_moved"] = assumptions["b"]["shift_delay"]["pools_moved"]
        results["scenarios"]["b"] = b

        # remaining-EV map after scenario (a) moves: EV left only in SOP intervals
        ev_left = np.where(np.isin(p, ["on", "off"]), 0.0, ev)
        house_cap = CAP_KWH          # destination cap: the charger's power
        # What the house shift finds already counted against that cap: the EV
        # charging left in each interval plus the kWh scenario (a) placed there.
        house_occupied = ev_left + added_load(imp0, impA)
        HOUSE_CAP = {
            "kwh_per_15_minute_interval": round(CAP_KWH, 4),
            "kw": CHARGER_KW,
            "counts_against_cap": ("detected EV charging already in the interval, "
                                   "the EV kWh scenario a places there, and the "
                                   "house-load kWh this scenario places there"),
            "basis_for_ev_energy": "charger power (charger.kw, household intake)",
            "basis_for_house_load": "assumed",
            "house_load_note": ("no evidence ties household load to the charger's "
                                "rating; the same figure is applied as an assumed "
                                "limit"),
            "whole_interval_import_capped": False,
            "checked": "after both shifts, at every destination interval",
        }
        base_moved = movedA          # (c)/(d) sit on top of scenario (a)
        c_label, d_label = ("c: EV + 25% flexible house load",
                            "d: stretch - EV + 50% house load")
    else:
        # No EV: the EV-only rungs of the ladder do not exist for this household.
        # Publish them as stubs rather than as a $0 that reads like a finding.
        results["scenarios"]["a"] = _not_applicable("the EV-only shift scenario")
        results["scenarios"]["b"] = _not_applicable("the EV-only shift scenario")
        assumptions["a"] = _not_applicable("the EV-only shift scenario")
        assumptions["b"] = _not_applicable("the EV-only shift scenario")
        impA = d.imp.values.astype(float).copy()   # nothing shifted yet
        ev_left = ev                               # zeros
        base_moved = 0.0
        # There is no charger, so no hardware cap on where shifted HOUSE load may
        # land. The data-derived cap is the largest 15-min import this house has
        # actually drawn in the analysis year: shifted load may fill the overnight
        # window, but it may not create an interval draw the house has never
        # demonstrated. (Measured off this household's own meter, not assumed.)
        house_cap = float(np.max(d.imp.values))
        # The cap is on the interval's whole import, so the house shift finds
        # the existing import already counted against it.
        house_occupied = impA
        HOUSE_CAP = {
            "kwh_per_15_minute_interval": round(house_cap, 4),
            "kw": round(house_cap * 4, 4),
            "counts_against_cap": ("the interval's whole import after the shift: "
                                   "existing import plus the house-load kWh placed "
                                   "there"),
            "basis": ("the largest 15-minute import the meter recorded in the "
                      "analysis year (measured)"),
            "basis_as_a_limit_on_shifted_load": "assumed",
            "whole_interval_import_capped": True,
            "checked": "after the shift, at every destination interval",
        }
        c_label, d_label = ("c: 25% flexible house load",
                            "d: stretch - 50% house load")

    # (c) 25 % of remaining on-peak non-EV load, on top of scenario (a) where
    #     there is one (no EV -> impA is the untouched baseline)
    def house_assumptions(frac, trace):
        out = {
            "kind": "compliance scenario",
            "includes_scenario": "a" if EV_ANALYSIS else None,
            "movable_share": frac,
            "movable_share_basis": "assumed",
            "appliances_identified": False,
            "house_load_source": ("the stated share of every on-peak "
                                  "interval's remaining non-EV import"),
            "deadline_enforced": False,
            "constraints_enforced": EV_LIMITS["constraints_enforced"],
            "destination_cap": HOUSE_CAP,
            "house_shift_delay": shift_delay_diagnostics(
                ts, trace, "one day of on-peak house load"),
        }
        if EV_ANALYSIS:
            out["trip_deadline_enforced"] = False
            out["vehicle_availability_modeled"] = False
        return out

    def final_cap_check(imp_new, what):
        """The cap after BOTH shifts, from the finished series alone: what the
        scenario added to each interval, on top of what was counted against
        the cap before any shift (EV charging left in place, or with no EV
        the interval's whole import)."""
        added = added_load(imp0, imp_new)
        before = ev_left if EV_ANALYSIS else imp0
        check_destination_cap(before + added, added, house_cap, what)

    traceC = []
    impC, movedC_house = shift_house(d, impA, ev_left, 0.25, sop_idx, sop_ts,
                                     house_cap, traceC, occupied=house_occupied)
    assumptions["c"] = house_assumptions(0.25, traceC)
    final_cap_check(impC, "scenario c")
    c = run(impC, c_label, "c")
    c["kwh_moved"] = round(base_moved + movedC_house, 1)
    c["house_kwh_moved"] = round(movedC_house, 1)
    results["scenarios"]["c"] = c

    # (d) stretch: the same at 50 %
    traceD = []
    impD, movedD_house = shift_house(d, impA, ev_left, 0.50, sop_idx, sop_ts,
                                     house_cap, traceD, occupied=house_occupied)
    assumptions["d"] = house_assumptions(0.50, traceD)
    final_cap_check(impD, "scenario d")
    sd = run(impD, d_label, "d")
    sd["kwh_moved"] = round(base_moved + movedD_house, 1)
    sd["house_kwh_moved"] = round(movedD_house, 1)
    results["scenarios"]["d"] = sd

    # battery marginal: on baseline (for reference) and after scenario (a). Both
    # calls are the bare 13.5 kWh unit (no expansion), so BATT_CHARGE_KW (5 kW)
    # applies -- issue #40 sweep: this section has no downstream reader
    # (behavior_rebuild.json's own committed "battery" block is not consumed
    # by any other script or cited in the report; package_results.py reads
    # battery_dispatch_policies.json's published pw3 save instead), but it is
    # fixed here anyway for the same reason every other bare-unit call is.
    bi, be = battery_sim(d, d.imp.values.copy(), d.exp.values.copy(), charge_kw=BATT_CHARGE_KW)
    f = d.copy(); f["imp"], f["exp"] = bi, be
    batt_alone = base_bill - bill(f)

    SPEC = ("13.5 kWh usable, 11.5 kW discharge / 5 kW charge (Tesla's own "
            "datasheet), 90% RTE, export-charge + overnight SOP "
            "top-up, on-peak discharge")
    if EV_ANALYSIS:
        impA_p, expA_p, _absorbedA = physical_channels(imp0, exp0, impA)
        bi2, be2 = battery_sim(d, impA_p, expA_p, charge_kw=BATT_CHARGE_KW)
        f2 = d.copy(); f2["imp"], f2["exp"] = bi2, be2
        batt_after_a = a["bill"] - bill(f2)

        results["battery"] = {
            "spec": SPEC,
            "marginal_on_baseline": round(batt_alone, 2),
            "marginal_after_scenario_a": round(batt_after_a, 2),
            "double_count_avoided": round(batt_alone - batt_after_a, 2)}

        results["note"] = ("Model absolute bills run high vs audited $%s/yr (%s; %s); report DELTAS. "
                           % (format(actual_billed, ","), billed_phrase,
                              billed_window["source"]) +
                           "See scenarios for the session-based range.")
    else:
        # Scenario (a) does not exist here, so neither does a post-EV-shift
        # marginal: with nothing shifted out of the on-peak window there is no
        # behavior/battery overlap to net out, and the baseline marginal is the
        # whole answer. The post-shift key is a stub, not a repeat of the
        # baseline number, so no consumer can read one as the other.
        results["battery"] = {
            "spec": SPEC,
            "marginal_on_baseline": round(batt_alone, 2),
            "marginal_after_ev_shift": _not_applicable("the post-EV-shift battery marginal"),
            "note": ("no EV shift to sit on top of, so there is no "
                     "behavior/battery double-count to avoid")}

        results["note"] = ("household.has_ev is false: the EV rungs (detection, "
                           "scenarios a/b) are not applicable and scenarios c/d "
                           "are pure house-load shifts. Report DELTAS between "
                           "scenarios, not the absolute model bill.")

    results["scenario_assumptions"] = assumptions
    # What every dollar figure in this artifact IS. bill_monthly is
    # rates.bill_nem_monthly: one signed balance per calendar month the window
    # touches, summed, with no annual settlement. The count is the frame's own.
    results["quantity_label"] = (
        "Every model bill here (baseline.model_bill, scenarios.*.bill) is a "
        "signed annual balance before settlement: the sum of the %d signed "
        "monthly balances rates.bill_nem returns for this window, one per "
        "calendar month it touches. Every saved / marginal figure is a change "
        "in that balance. None is a payable bill or a payable-bill reduction: "
        "no annual true-up, credit forfeiture or minimum charge is applied. "
        "baseline.actual_billed is the one billed amount, and it covers the "
        "window in baseline.actual_billed_window." % len(base_monthly))
    results["settlement_modeled"] = False

    # Added AFTER every existing key. Both blocks only observe: the split
    # reads the placement traces the scenarios already produced.
    if EV_ANALYSIS:
        hours = d.hour.values
        results["ev_shift_band_split"] = {
            "what": ("where the EV shift's kWh came from and where the placement "
                     "rule put them, by tariff band, read from the placement trace"),
            "band_definitions": BAND_DEFINITIONS,
            "pairing_for_cross_table": assumptions["a"]["shift_delay"]["pairing"],
            "rounding": ("every figure is rounded to 0.1 kWh on its own, so the "
                         "displayed components of a split can differ from the "
                         "displayed total by 0.1 kWh"),
            "dollar_attribution": {
                "per_band_dollar_share": "not_determined",
                "saving_is_computed_for": ("the combined shift only: scenarios.a.saved "
                                           "and scenarios.b.saved are each one re-billed "
                                           "year against the baseline year"),
                "reason": ("no run moves one band's kWh alone, and monthly "
                           "per-period netting does not make the saving additive "
                           "across bands; kWh shares are not dollar shares"),
                "would_settle_it": ("a matched re-bill per band: the baseline year with "
                                    "only that band's kWh moved, at the same rates"),
            },
            "a": shift_band_split(p, hours, ts, traceA),
            "b": shift_band_split(p, hours, ts, traceB),
        }
        results["high_power_intervals"] = {
            "what": ("15-minute intervals whose mean import power is at or above "
                     "the threshold, by band, beside the kWh the session detector "
                     "calls EV charging in the same intervals"),
            "threshold_kw": HIGH_POWER_KW,
            "threshold_applies_to": "the interval's whole import, not excess over a baseline",
            "not_the_session_detector": (
                "the session detector (detection.rule) needs a contiguous run of at "
                "least %d intervals each at least %g kW above the rolling baseline, "
                "with a peak excess of at least %g kW. An interval can pass this "
                "threshold and belong to no detected session; the EV shift moves "
                "detected session kWh only" % (MIN_INTERVALS, EXCESS_KW, PEAK_KW)),
            "used_by": ("battery_dispatch_policies.py withholds intervals at or above "
                        "this threshold outside on-peak from battery service on a "
                        "household with an EV"),
            "band_definitions": BAND_DEFINITIONS,
            "by_band": high_power_census(p, hours, d.imp.values, ev),
        }
    else:
        results["ev_shift_band_split"] = _not_applicable("the EV shift band split")
        results["high_power_intervals"] = _not_applicable(
            "the high-power interval census against detected EV charging")

    # Added AFTER every existing key: the import and export channels each
    # scenario leaves, which the re-bill above and the hardware models read.
    results["shifted_load_channels"] = {
        "what": ("the meter's import and export channels after each scenario's "
                 "shift, and the shifted kWh met by rooftop export recorded in "
                 "the destination interval"),
        "rule": ("load added to an interval first reduces the export recorded "
                 "in that interval; only the remainder raises import. Load "
                 "removed from a source interval reduces import and leaves "
                 "export as recorded"),
        "coincidence_within_interval": "assumed",
        "coincidence_note": ("a 15-minute record does not show whether load and "
                             "export coincide inside an interval; the rule treats "
                             "them as coincident"),
        "effect_on_scenario_bills": ("none: the billing engine reads period sums "
                                     "of import minus export and the positive "
                                     "interval net, and the routing changes "
                                     "neither. Each scenario is billed both ways "
                                     "and the run stops if they differ"),
        "read_by": ("battery and panel models that treat import and export "
                    "separately take both channels from this routing"),
        "band_definitions": {k: BAND_DEFINITIONS[k] for k in DESTINATION_GROUPS},
        "scenarios": {k: channels.get(k, _not_applicable("the EV-only shift scenario"))
                      for k in "abcd"},
    }

    with open("behavior_rebuild.json", "w") as fh:
        json.dump(results, fh, indent=1)

    print("model baseline: $%.0f/yr (actual billed $%s over %s; use deltas)"
          % (base_bill, format(actual_billed, ","), billed_phrase))
    if EV_ANALYSIS:
        print("EV sessions: %d, %.0f kWh/yr (expected ~13,100) | on-peak %.0f, off-peak %.0f, already-SOP %.0f"
              % (len(sessions), ev_tot, ev_on, ev_off, ev_sop))
        shown = "abcd"
    else:
        print("household.has_ev is false: no EV detection, no EV shift — "
              "scenarios a/b published as not_applicable stubs; c/d are "
              "house-load-only, capped at %.2f kWh per destination interval "
              "(this house's largest observed 15-min import)" % house_cap)
        shown = "cd"
    print("%-38s %10s %10s %12s %12s" % ("scenario", "kWh moved", "$ saved/yr", "mo bill min", "mo bill max"))
    for k in shown:
        s = results["scenarios"][k]
        print("%-38s %10.0f %10.0f %12.0f %12.0f"
              % (s["label"], s["kwh_moved"], s["saved"], s["month_min"], s["month_max"]))
    if EV_ANALYSIS:
        print("battery marginal: $%.0f/yr on baseline, $%.0f/yr after scenario (a) [double-count avoided: $%.0f]"
              % (batt_alone, batt_after_a, batt_alone - batt_after_a))
    else:
        print("battery marginal: $%.0f/yr on baseline (no EV shift, so no "
              "double-count to avoid)" % batt_alone)


if __name__ == "__main__":
    main()
