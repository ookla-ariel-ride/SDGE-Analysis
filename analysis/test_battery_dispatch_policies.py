#!/usr/bin/env python3
"""Behavioural tests for battery_dispatch_policies.py's discharge-eligibility rule.

ISSUE #147. run_batt() refuses to serve an import of 2.5 kW or more outside
on-peak, on the ground that such an import is EV charging spilling out of its
window and the free schedule fix is about to move it. That is a claim about a
household WITH an EV. On a household whose intake says household.has_ev is
false there is no spillover, and the same rule withheld ordinary house load --
a heat pump, an oven, a well pump -- from a battery that should have served it.

These cases pin BOTH halves of the fixed rule, because a build that simply
deleted the exclusion passes the no-EV half on its own:

  no EV   an off-peak import above 2.5 kW IS served, by the named kWh
  has EV  the SAME interval is still excluded

and they pin that the artifact's notes.ev_exclusion says something true on each
household rather than asserting an exclusion that did not run.

battery_dispatch_policies.py imports behavior_rebuild.py, which reads
private/household.yaml at its own module top level and fails closed (SystemExit)
when it is absent. So, as test_battery_sizing_curve.py already does, point
household.PATH at a synthetic invented household BEFORE importing: this file
then imports cleanly on any checkout, private/ or not. Every dispatch case runs
on a hand-built 96-interval frame and needs no archive at all; the one case that
reads the committed artifact SKIPS when it is absent.

Run from the repo root:  ./.venv/bin/python analysis/test_battery_dispatch_policies.py
"""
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
_hh.PATH.write_text(
    "household:\n  pto_date: 2019-12-01\n  has_ev: true\nlocation:\n  lat: 33.0\n"
    "solar:\n  install_invoice_usd: 30000\n  install_paid_date: 2019-12-01\n"
    "charger:\n  kw: 11.5\ncleaning_history: []\n"
    "gas:\n  therm_allin_usd: 2.0\n"
    "misc:\n  miles_per_year: 12000\n  supercharge_kwh_yr: 500\n")
_hh._cache = None

import behavior_rebuild as br                  # noqa: E402
import battery_dispatch_policies as B          # noqa: E402
import rates as R                              # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
ARTIFACT = ROOT / "data" / "battery_dispatch_policies.json"
USAGE_GLOB = str(ROOT / "private" / "1-raw-data" / "Electric_15_Minute_*.csv")
HOUSEHOLD_YAML = ROOT / "private" / "household.yaml"

CASES = []


def case(fn):
    CASES.append(fn)
    return fn


class SkipCase(Exception):
    """Raised by a case whose preconditions this checkout cannot meet.
    Counted as neither pass nor fail."""


EPS = 1e-9

# One 15-minute interval drawing 4 kW. Above the 2.5 kW spillover threshold, so
# it is exactly the interval the rule decides about, and 1.0 kWh so the assertion
# can name the energy rather than a ratio.
SPILL_KW = 4.0
SPILL_KWH = SPILL_KW * 0.25


def _frame():
    """A 96-interval day with an explicit TOU column, built here rather than
    read off rates.period_at().

    run_batt() reads only d.p, d.hour and len(d), and the point of these cases
    is the eligibility rule, not this household's tariff -- so the periods are
    stated outright: super-off-peak before 06:00, on-peak 16:00-21:00, off-peak
    everywhere else.
    """
    dtr = pd.date_range("2026-01-07", periods=96, freq="15min")
    d = pd.DataFrame({"dt": dtr})
    d["hour"] = d.dt.dt.hour + d.dt.dt.minute / 60
    d["p"] = ["sop" if h < 6 else ("on" if 16 <= h < 21 else "off") for h in d.hour]
    # The "value" policy (issue #240) prices each interval's bucket, so the
    # frame also names its season and month; the original policies read
    # neither. Winter, like the date.
    d["seas"] = "W"
    d["ym"] = "2026-01"
    return d


def _one_import(hour):
    """A baseline that imports SPILL_KW for the single interval starting at
    `hour`, and nothing anywhere else. No generation, so the battery never
    charges from surplus and the only thing it can do is discharge."""
    d = _frame()
    idx = int(round(hour * 4))
    imp0 = np.zeros(96)
    imp0[idx] = SPILL_KWH
    return d, imp0, np.zeros(96), idx


def _served(policy, hour, has_ev, cap=13.5):
    """Run one dispatch on a full pack with the EV gate forced either way.

    br.EV_ANALYSIS is the intake flag household.has_ev; run_batt() reads it at
    call time, so a case sets it, runs, and puts it back.
    """
    d, imp0, gen0, idx = _one_import(hour)
    was = br.EV_ANALYSIS
    br.EV_ANALYSIS = has_ev
    try:
        imp, exp, served, thru = B.run_batt(d, imp0, gen0, cap, policy,
                                            charge_kw=B.CHARGE_KW, soc0=cap)
    finally:
        br.EV_ANALYSIS = was
    return served, imp[idx]


# ---------------------------------------------------------------------------
# (a) the rule itself, both halves, both policies that carry it
# ---------------------------------------------------------------------------
@case
def case_no_ev_household_serves_a_high_power_offpeak_import():
    """The case this issue exists for: with household.has_ev false there is no
    EV spillover, so a 4 kW off-peak import is ordinary house load and the
    battery must serve it."""
    served, left = _served("greedy", 12.0, has_ev=False)
    assert abs(served - SPILL_KWH) < EPS, (
        f"a no-EV household's {SPILL_KW} kW off-peak import was not served: "
        f"the battery delivered {served} kWh, expected {SPILL_KWH} kWh")
    assert abs(left) < EPS, (
        f"the served interval still imports {left} kWh from the grid")
    return (f"no EV: the {SPILL_KW} kW off-peak interval is served in full "
            f"({SPILL_KWH} kWh) and its grid import falls to 0")


@case
def case_ev_household_still_excludes_the_same_offpeak_import():
    """The positive control. Without it, a build that simply deleted the
    exclusion would pass the case above. With an EV declared, the SAME interval
    is spillover the free schedule fix moves, and the battery must not serve
    it."""
    served, left = _served("greedy", 12.0, has_ev=True)
    assert abs(served) < EPS, (
        f"an EV household's {SPILL_KW} kW off-peak import was served anyway: "
        f"the battery delivered {served} kWh, expected 0 -- the EV-spillover "
        "exclusion is not being applied")
    assert abs(left - SPILL_KWH) < EPS, (
        f"the excluded interval's grid import moved to {left} kWh, expected "
        f"{SPILL_KWH} kWh untouched")
    return (f"has EV: the same {SPILL_KW} kW off-peak interval is excluded "
            f"(0 kWh served, all {SPILL_KWH} kWh still imported)")


@case
def case_twowin_carries_the_same_gate_as_greedy():
    """Both policies carry the 2.5 kW term, so both had the defect. twowin's
    second window is 06:00-09:00, so the interval is placed at 07:00."""
    no_ev, no_ev_left = _served("twowin", 7.0, has_ev=False)
    has_ev, has_ev_left = _served("twowin", 7.0, has_ev=True)
    assert abs(no_ev - SPILL_KWH) < EPS, (
        f"twowin on a no-EV household did not serve its 07:00 {SPILL_KW} kW "
        f"import: {no_ev} kWh served, expected {SPILL_KWH} kWh")
    assert abs(has_ev) < EPS, (
        f"twowin on an EV household served a {SPILL_KW} kW 07:00 import it "
        f"should have excluded: {has_ev} kWh")
    return (f"twowin: {SPILL_KWH} kWh served at 07:00 with no EV, 0 kWh with "
            "one -- the same gate greedy applies")


@case
def case_an_ordinary_sub_threshold_import_is_served_on_both_households():
    """A control on the control: the gate must move ONLY intervals at or above
    2.5 kW. A 1 kW off-peak import is servable whatever the intake flag says,
    so a case that reported a difference here would be reading some other
    change."""
    d = _frame()
    idx = 48
    imp0 = np.zeros(96)
    imp0[idx] = 0.25          # 1.0 kW, below the 2.5 kW threshold
    out = {}
    for has_ev in (True, False):
        was = br.EV_ANALYSIS
        br.EV_ANALYSIS = has_ev
        try:
            _, _, served, _ = B.run_batt(d, imp0, np.zeros(96), 13.5, "greedy",
                                         charge_kw=B.CHARGE_KW, soc0=13.5)
        finally:
            br.EV_ANALYSIS = was
        out[has_ev] = served
    assert abs(out[True] - 0.25) < EPS and abs(out[False] - 0.25) < EPS, out
    return ("a 1.0 kW off-peak import is served on both households "
            f"({out[True]} kWh each) -- the gate touches only >= 2.5 kW")


@case
def case_super_off_peak_charges_from_surplus_and_never_discharges():
    """The gate must not widen the discharge window into super-off-peak, on
    either household: a 12.5c import is never worth a stored kWh.

    Asserted on the CHARGE side as well as the discharge side, because the
    discharge side alone cannot see the defect. run_batt()'s super-off-peak
    branch `continue`s before the discharge branch is reached, so dropping the
    `p[i] != "sop"` term leaves `served` at zero anyway -- what it actually
    breaks is the charge test one line above it, which stops the interval's own
    solar surplus being stored. The interval therefore carries BOTH flows and
    the case checks both."""
    d = _frame()
    idx = 8                                  # 02:00, super-off-peak
    imp0 = np.zeros(96)
    exp0 = np.zeros(96)
    imp0[idx] = SPILL_KWH                    # 4 kW import
    exp0[idx] = 0.5                          # and 2 kW of export to store
    out = {}
    for has_ev in (True, False):
        was = br.EV_ANALYSIS
        br.EV_ANALYSIS = has_ev
        try:
            imp, exp, served, _ = B.run_batt(d, imp0, exp0, 13.5, "greedy",
                                             charge_kw=B.CHARGE_KW, soc0=0.0)
        finally:
            br.EV_ANALYSIS = was
        out[has_ev] = (served, float(exp[idx]), float(imp[idx]))
    for has_ev, (served, left_exp, imp_at) in out.items():
        assert abs(served) < EPS, (
            f"has_ev={has_ev}: a super-off-peak import was discharged against "
            f"({served} kWh served)", out)
        assert left_exp < exp0[idx] - EPS, (
            f"has_ev={has_ev}: the super-off-peak interval's surplus was not "
            f"stored ({left_exp} kWh still exported of {exp0[idx]}) -- the "
            "discharge window has widened into super-off-peak", out)
        assert imp_at >= SPILL_KWH - EPS, (
            f"has_ev={has_ev}: the super-off-peak import shrank to {imp_at} kWh",
            out)
    return ("super-off-peak on both households: 0 kWh served, its own surplus "
            f"stored ({exp0[idx] - out[True][1]:.2f} kWh) and its import intact")


# ---------------------------------------------------------------------------
# (b) the artifact must describe the rule that actually ran
# ---------------------------------------------------------------------------
@case
def case_ev_exclusion_note_states_what_each_household_did():
    """notes.ev_exclusion is a claim about this run. On a no-EV household it
    must not claim an EV exclusion, and on an EV household it must state the
    rule as a 2.5 kW whole-interval threshold, without calling the load EV."""
    was = br.EV_ANALYSIS
    try:
        br.EV_ANALYSIS = True
        with_ev = B.ev_exclusion_note()
        br.EV_ANALYSIS = False
        without = B.ev_exclusion_note()
    finally:
        br.EV_ANALYSIS = was
    assert (">=2.5 kW" in with_ev and "outside on-peak" in with_ev
            and "never battery-served" in with_ev), (
        f"the EV household's note no longer states the rule: {with_ev!r}")
    assert "ev spillover" not in with_ev.lower() and "not an EV detection" in with_ev, (
        "the note must state the rule as a power threshold; it must not call "
        f"the excluded load EV: {with_ev!r}")
    assert without != with_ev, (
        "a no-EV household publishes the EV household's exclusion note, which "
        f"describes a filter that did not run: {without!r}")
    low = without.lower()
    assert "no ev-spillover exclusion applied" in low, (
        f"the no-EV note does not say the exclusion was not applied: {without!r}")
    assert "has_ev is false" in low, (
        f"the no-EV note does not name the intake flag it keyed off: {without!r}")
    return ("the note is the EV string with an EV and states that no exclusion "
            "was applied without one")


@case
def case_committed_artifact_note_agrees_with_its_own_free_fix_scenario():
    """The committed artifact is checked against ITSELF, not against this
    household: post_behavior.free_fix_scenario already records which branch of
    household.has_ev the run took, so the note has to be that branch's note."""
    if not ARTIFACT.is_file():
        raise SkipCase(f"{ARTIFACT} is not present in this checkout")
    art = json.loads(ARTIFACT.read_text())
    scen = art["post_behavior"]["free_fix_scenario"]
    note = art["notes"]["ev_exclusion"]
    expect = (B.EV_EXCLUSION_NOTE_EV if scen == B.FREE_FIX_SCENARIO_EV
              else B.EV_EXCLUSION_NOTE_NO_EV)
    assert note == expect, (
        f"the committed artifact ran free fix scenario {scen!r} but publishes "
        f"ev_exclusion {note!r}; that scenario's note is {expect!r}")
    return (f"the committed artifact's scenario {scen!r} and its ev_exclusion "
            "note describe the same rule")


@case
def case_the_gate_reads_the_intake_flag_not_the_detector():
    """A detector that found no sessions is not the same fact as a household
    with no EV -- an EV that charged away from home for the whole window
    detects as nothing. The frames these cases build contain no EV session at
    all, and with the flag set the exclusion must still fire, so the gate
    cannot be reading the detector."""
    import inspect
    src = inspect.getsource(B.run_batt)
    # CODE only. run_batt's own comment explains why the detector is the wrong
    # predicate, and naming it there must not read as calling it.
    code = "\n".join(ln for ln in src.splitlines()
                     if not ln.lstrip().startswith("#"))
    assert "br.EV_ANALYSIS" in code, (
        "run_batt no longer gates the exclusion on br.EV_ANALYSIS")
    assert "detect_sessions" not in code, (
        "run_batt reads the EV DETECTOR; the gate must be the intake flag")
    served, _ = _served("greedy", 12.0, has_ev=True)
    assert abs(served) < EPS, (
        "with the intake flag set and no detectable session anywhere in the "
        f"frame, the exclusion did not fire: {served} kWh served")
    return ("the gate is br.EV_ANALYSIS: the exclusion fires on a frame with no "
            "detectable EV session at all")


# ---------------------------------------------------------------------------
# (c) issue #240: the "value" policy prices both sides of the charge decision
# ---------------------------------------------------------------------------
RTE = float(B.ETA * B.ETA)


def _summer_frame():
    """A summer weekday (2026-07-08) with the same stated TOU layout as
    _frame(), plus a midday super-off-peak window 10:00-14:00, so a day can
    carry both a morning shoulder surplus and a cheaper midday one.

    The 96 intervals run from 06:00 to 06:00, not midnight to midnight: both
    policies top the pack up toward full in every super-off-peak gap, and a
    day that opened with six such hours would hand every case a full pack
    before the first decision it wants to watch."""
    dtr = pd.date_range("2026-07-08 06:00", periods=96, freq="15min")
    d = pd.DataFrame({"dt": dtr})
    d["hour"] = d.dt.dt.hour + d.dt.dt.minute / 60
    d["p"] = ["sop" if (h < 6 or 10 <= h < 14) else ("on" if 16 <= h < 21 else "off")
              for h in d.hour]
    d["seas"] = "S"
    d["ym"] = "2026-07"
    return d


def _fill(arr, h0, h1, kwh_per_interval):
    """Set the intervals [h0, h1) of a 06:00-based day."""
    arr[int((h0 - 6) * 4):int((h1 - 6) * 4)] = kwh_per_interval


# The shoulder day. 8 kWh of off-peak surplus at 08:00-10:00, then 12 kWh of
# super-off-peak surplus at 10:00-14:00, a 1 kWh off-peak import at 15:00, a
# 12 kWh on-peak import at 17:00-20:00 and a 10 kWh off-peak import at
# 06:00-08:00 (so the day's off-peak bucket is net-import by 3 kWh, the sign
# every off-peak bucket of the measured year but one has). The pack starts
# empty and nothing can serve the 06:00 import, so what the pack holds at
# 14:00 is what the two policies chose.
SHOULDER_KWH = 8.0
MIDDAY_KWH = 12.0
OFFPEAK_IMPORT_KWH = 1.0
MORNING_IMPORT_KWH = 10.0
# What a midday kWh costs delivered on this day: its bucket is net-export, so
# the surplus end of the bracket applies (see the case that stores it).
MIDDAY_COST = R.credit("S", "sop") / RTE


def _shoulder_day(morning_import_kwh=MORNING_IMPORT_KWH):
    d = _summer_frame()
    imp0 = np.zeros(96); gen0 = np.zeros(96)
    _fill(gen0, 8, 10, SHOULDER_KWH / 8)
    _fill(gen0, 10, 14, MIDDAY_KWH / 16)
    _fill(imp0, 6, 8, morning_import_kwh / 8)
    _fill(imp0, 15, 16, OFFPEAK_IMPORT_KWH / 4)
    _fill(imp0, 17, 20, 12.0 / 12)
    return d, imp0, gen0


def _run(d, imp0, gen0, policy, **kw):
    was = br.EV_ANALYSIS
    br.EV_ANALYSIS = False
    try:
        return B.run_batt(d, imp0, gen0, 13.5, policy, charge_kw=B.CHARGE_KW,
                          soc0=0.0, **kw)
    finally:
        br.EV_ANALYSIS = was


def _stored_by_period(d, gen0, exp):
    p = d.p.values
    return {q: float((gen0 - exp)[p == q].sum()) for q in ("off", "sop", "on")}


@case
def case_greedy_stores_shoulder_surplus_that_crowds_out_the_cheaper_midday_surplus():
    """The defect issue #240 names, on one day. Greedy stores every kWh it has
    room for, in time order, so the 8 kWh morning shoulder surplus (a forgone
    off-peak export worth energy(S, off), 54.5c per kWh delivered) goes in
    first and the 12 kWh of midday surplus that follows (8.4c delivered here,
    its bucket being net-export on this one day) finds only the room that is
    left. The pack holds 13.5 / ETA = 14.23 kWh of
    AC input, so 8 kWh of shoulder and 6.23 kWh of midday are stored and 5.77
    kWh of midday surplus is exported at 10.4c while 8 kWh of 49c exports were
    given up in its place."""
    d, imp0, gen0 = _shoulder_day()
    imp, exp, served, _ = _run(d, imp0, gen0, "greedy")
    got = _stored_by_period(d, gen0, exp)
    room = 13.5 / B.ETA
    assert abs(got["off"] - SHOULDER_KWH) < 1e-6, (
        f"greedy stored {got['off']:.3f} kWh of shoulder surplus, expected all "
        f"{SHOULDER_KWH} kWh; if it now declines shoulder surplus this case is "
        "no longer the positive control for the value policy")
    assert abs(got["sop"] - (room - SHOULDER_KWH)) < 1e-6, (
        f"greedy stored {got['sop']:.3f} kWh of midday surplus, expected the "
        f"{room - SHOULDER_KWH:.3f} kWh of room the shoulder left")
    shoulder_cost = R.energy("S", "off") / RTE
    offpeak_value = R.allin("S", "off")
    assert shoulder_cost > offpeak_value, (shoulder_cost, offpeak_value)
    p = d.p.values
    off_served = float((imp0 - imp)[p == "off"].sum())
    assert abs(off_served - OFFPEAK_IMPORT_KWH) < 1e-6, off_served
    return (f"greedy stores all {SHOULDER_KWH:.0f} kWh of shoulder surplus "
            f"({shoulder_cost*100:.1f}c/kWh delivered) and only "
            f"{got['sop']:.2f} of the {MIDDAY_KWH:.0f} kWh of midday surplus; "
            f"it then serves the {OFFPEAK_IMPORT_KWH:.0f} kWh off-peak import "
            f"({offpeak_value*100:.1f}c) from that one untagged pool")


@case
def case_value_policy_stores_no_shoulder_surplus_and_all_the_midday_surplus():
    """Same day, the "value" policy. Its charge test prices the shoulder kWh at
    energy(S, off) / RTE = 54.5c delivered against the smallest import value
    over the season's discharge-window intervals, allin(S, off) = 51.1c, and
    declines it; the
    whole 12 kWh of midday surplus then fits. The trace names the kWh it
    declined and the two figures it compared, so the comparison is checked
    off the run rather than off this docstring."""
    d, imp0, gen0 = _shoulder_day()
    tr = []
    imp, exp, served, _ = _run(d, imp0, gen0, "value", trace=tr)
    got = _stored_by_period(d, gen0, exp)
    assert abs(got["off"]) < 1e-9, (
        f"the value policy stored {got['off']:.3f} kWh of shoulder surplus that "
        "costs more delivered than the off-peak import it would serve")
    assert abs(got["sop"] - MIDDAY_KWH) < 1e-6, (
        f"the value policy stored {got['sop']:.3f} kWh of midday surplus, "
        f"expected all {MIDDAY_KWH} kWh once the shoulder no longer takes the room")
    skips = [r for r in tr if r["kind"] == "skip_surplus"]
    skipped = sum(r["kwh"] for r in skips)
    assert abs(skipped - SHOULDER_KWH) < 1e-6, skipped
    for r in skips:
        assert abs(r["cost"] - R.allin("S", "off") / RTE) < 1e-9, r
        assert abs(r["value"] - R.credit("S", "off")) < 1e-9, r
        assert r["cost"] >= r["value"], r
    # This day's super-off-peak bucket is net-export (12 kWh out, nothing in),
    # so its stored kWh is priced at the surplus end, credit(S, sop) / RTE =
    # 8.4c; the measured year's super-off-peak buckets are all net-import and
    # price at energy(), 11.7c. Same test, other side of zero.
    stores = [r for r in tr if r["kind"] == "charge_surplus"]
    for r in stores:
        assert abs(r["cost"] - MIDDAY_COST) < 1e-9, r
        assert r["cost"] < r["value"], r
    # and the day bills better for it, through the same engine that publishes
    # every battery figure
    d2 = d.copy()
    g_imp, g_exp, _, _ = _run(d, imp0, gen0, "greedy")
    greedy_bill = B.billed(d2, g_imp, g_exp)
    value_bill = B.billed(d2, imp, exp)
    assert value_bill < greedy_bill, (value_bill, greedy_bill)
    return (f"value: 0 of {SHOULDER_KWH:.0f} kWh shoulder surplus stored (each "
            f"kWh priced {skips[0]['cost']*100:.1f}c delivered against a "
            f"{skips[0]['value']*100:.1f}c import), all {MIDDAY_KWH:.0f} kWh "
            f"midday surplus stored; the day bills ${greedy_bill - value_bill:.2f} "
            "less than greedy")


@case
def case_value_gate_bounds_charge_across_monthly_signs():
    costs = []
    for morning in (MORNING_IMPORT_KWH, 0.0):
        d, imp0, gen0 = _shoulder_day(morning_import_kwh=morning)
        gate = B.value_charge_gate(d, imp0, gen0)
        costs.append(gate['surplus_cost'][d.p.values == 'off'])
        assert np.allclose(costs[-1], R.allin('S', 'off') / RTE)
        assert np.all(gate['ref'] == R.credit('S', 'off'))
    # The upper bound must cover a charge large enough to turn a monthly
    # export bucket into import, regardless of its initial sign.
    for net in (-.1, .1):
        value, _ = B._span_value(1., net, 'S', 'off')
        assert (value + R.NBC) / RTE <= costs[0][0] + 1e-12
    return 'charge bounds cover monthly sign transitions and physical NBC'


def _assert_no_import_served_below_its_energy_cost(trace):
    dis = [r for r in trace if r["kind"] == "discharge"]
    assert dis, "the run discharged nothing, so the invariant was never exercised"
    bad = [r for r in dis if r["cost"] >= r["value"]]
    assert not bad, (
        f"{len(bad)} of {len(dis)} discharge decisions served an import worth "
        f"less than the delivered cost of the energy serving it; first: {bad[0]}")
    return dis


@case
def case_value_policy_never_serves_an_import_below_the_cost_of_the_energy_serving_it():
    """Acceptance criterion, on the synthetic day, plus its positive control:
    the same day under greedy DOES serve the 51.1c off-peak import from a
    pool that holds 54.5c shoulder energy. Greedy carries no lot ledger, so
    the exception is documented here rather than traced: its pool is untagged,
    which is the reason the published section 6 prose says which import a
    shoulder kWh serves is not determined.

    Run with charge_ref="best" on purpose: under the default "floor" no 54.5c
    lot is ever stored, so the discharge gate would have nothing to refuse and
    a build that dropped the gate would still pass. Under "best" the 8 kWh
    shoulder lot IS in the pack at 15:00, most-expensive-first would reach for
    it, and the gate is the only thing that sends the 51.1c import to the
    midday lots instead."""
    d, imp0, gen0 = _shoulder_day()
    tr = []
    imp, exp, served, _ = _run(d, imp0, gen0, "value", charge_ref="best", trace=tr)
    assert abs(_stored_by_period(d, gen0, exp)["off"] - SHOULDER_KWH) < 1e-6, (
        "under charge_ref='best' the shoulder lot was not stored, so this case "
        "no longer exercises the discharge gate")
    dis = _assert_no_import_served_below_its_energy_cost(tr)
    p = d.p.values
    off_served = float((imp0 - imp)[p == "off"].sum())
    assert abs(off_served - OFFPEAK_IMPORT_KWH) < 1e-6, off_served
    # every kWh that served the off-peak import came from a midday lot, none
    # from the 54.5c shoulder lot sitting in the same pack
    off_rows = [r for r in dis if p[r["i"]] == "off"]
    assert off_rows and all(abs(r["cost"] - MIDDAY_COST) < 1e-9
                            for r in off_rows), off_rows
    shoulder_cost = R.energy("S", "off") / RTE
    on_rows = [r for r in dis if p[r["i"]] == "on"]
    assert any(abs(r["cost"] - shoulder_cost) < 1e-9 for r in on_rows), (
        "the shoulder lot was never discharged on-peak either", on_rows[:3])
    g_imp, g_exp, _, _ = _run(d, imp0, gen0, "greedy")
    g_stored_off = _stored_by_period(d, gen0, g_exp)["off"]
    g_off_served = float((imp0 - g_imp)[p == "off"].sum())
    assert g_stored_off > 0 and g_off_served > 0, (g_stored_off, g_off_served)
    return (f"value/best: {len(dis)} discharge decisions, none below cost; with an "
            f"8 kWh {shoulder_cost*100:.1f}c lot in the pack the off-peak import is "
            f"served from {MIDDAY_COST*100:.1f}c midday lots and the shoulder lot "
            f"waits for on-peak. Greedy on "
            f"the same day serves it from a pool holding {g_stored_off:.0f} kWh of "
            f"{R.energy('S', 'off') / RTE * 100:.1f}c energy")


@case
def case_the_three_original_policies_ignore_the_value_arguments():
    """charge_ref and trace belong to the value policy alone. A trace handed to
    greedy must come back empty and the result must not depend on charge_ref,
    or the committed artifact (which cmp proves byte-identical) could move on
    a caller that passes them."""
    d, imp0, gen0 = _shoulder_day()
    for pol in ("evening", "twowin", "greedy"):
        outs = []
        for ref in ("floor", "best"):
            tr = []
            imp, exp, served, thru = _run(d, imp0, gen0, pol, charge_ref=ref, trace=tr)
            assert tr == [], (pol, ref, tr[:2])
            outs.append((imp.tobytes(), exp.tobytes(), served, thru))
        assert outs[0] == outs[1], pol
    return "evening, twowin and greedy write no trace and do not read charge_ref"


@case
def case_value_policy_on_the_measured_year():
    """Acceptance criterion: the saving re-billed end to end through
    rates.bill_nem() against the unconditional-charge ("greedy") figure, and
    the no-import-below-cost invariant on every discharge of the real year. Reports both
    charge references (VALUE_CHARGE_REF's comment says why "floor" is the
    default), both configurations, and the post-free-fix marginal the report's
    package figures are built on. These are the figures TECHNICAL.md section
    3.13 quotes for the value policy. SKIPS without the private archive."""
    files = sorted(glob.glob(USAGE_GLOB))
    if not files or not HOUSEHOLD_YAML.is_file():
        raise SkipCase(f"needs the private archive ({USAGE_GLOB}) and {HOUSEHOLD_YAML}")
    br.CSV = files[0]
    d = br.load()
    imp0 = d.Consumption.values.astype(float); gen0 = d.Generation.values.astype(float)
    base = B.billed(d, imp0, gen0)
    imp_sh, _, _ = B.free_fix_shift(d, imp0)
    b_sh = B.billed(d, imp_sh, gen0)
    out = {}
    for name, cap, chg in (("pw3", 13.5, B.CHARGE_KW),
                           ("pw3x", 27.0, B.CHARGE_KW_WITH_EXPANSION)):
        i2, e2, _, _ = B.run_batt(d, imp0, gen0, cap, "greedy", charge_kw=chg)
        out[name, "greedy"] = base - B.billed(d, i2, e2)
        i2, e2, _, _ = B.run_batt(d, imp_sh, gen0, cap, "greedy", charge_kw=chg)
        out[name, "greedy", "post"] = b_sh - B.billed(d, i2, e2)
        for ref in ("floor", "best"):
            tr = []
            i3, e3, _, _ = B.run_batt(d, imp0, gen0, cap, "value", charge_kw=chg,
                                      charge_ref=ref, trace=tr)
            _assert_no_import_served_below_its_energy_cost(tr)
            out[name, ref] = base - B.billed(d, i3, e3)
            i3, e3, _, _ = B.run_batt(d, imp_sh, gen0, cap, "value", charge_kw=chg,
                                      charge_ref=ref)
            out[name, ref, "post"] = b_sh - B.billed(d, i3, e3)
    if ARTIFACT.is_file():
        art = json.loads(ARTIFACT.read_text())
        # Both policies are pinned against the artifact, each against the block
        # that is really its own (issue #240): the per-config policy blocks
        # carry every policy run, and post_behavior carries the PUBLISHED one,
        # named by the artifact's own published_policy key. Pinning the post-
        # behavior marginal to "greedy" would fail the moment the published
        # policy changed -- which is exactly how this case caught the switch.
        pub = art["published_policy"]
        assert pub == B.PUBLISHED_POLICY, (pub, B.PUBLISHED_POLICY)
        ref_for_pub = {"value": "floor"}.get(pub, pub)
        for name, key in (("pw3", "mid"), ("pw3x", "high")):
            assert abs(out[name, "greedy"] - art[name]["greedy"]["save"]) < 1.0, name
            assert abs(out[name, ref_for_pub] - art[name][pub]["save"]) < 1.0, name
            assert abs(out[name, ref_for_pub, "post"]
                       - art["post_behavior"][key]["battery_marginal"]) < 1.0, name
    for name in ("pw3", "pw3x"):
        assert out[name, "floor"] >= out[name, "greedy"], (name, out)
        assert out[name, "floor"] >= out[name, "best"], (name, out)
    lines = []
    for name in ("pw3", "pw3x"):
        lines.append("{}: greedy ${:,.2f} / value-floor ${:,.2f} ({:+.2f}) / value-best "
                     "${:,.2f} ({:+.2f}); after the free fix, greedy ${:,.2f} / "
                     "value-floor ${:,.2f} ({:+.2f})".format(
                         name, out[name, "greedy"], out[name, "floor"],
                         out[name, "floor"] - out[name, "greedy"], out[name, "best"],
                         out[name, "best"] - out[name, "greedy"],
                         out[name, "greedy", "post"], out[name, "floor", "post"],
                         out[name, "floor", "post"] - out[name, "greedy", "post"]))
    return ("measured year, rates.bill_nem(), $/yr; no discharge below cost in any "
            "value run. " + "; ".join(lines))


@case
def case_the_shared_charge_gate_alone_reproduces_the_published_dispatch():
    """The claim two OTHER scripts now rely on, checked on the real year.

    dsgs_vpp_backtest.run_batt_vpp and carbon_dispatch_tradeoff's Run C carry
    their own dispatch loops, for a VPP-event question and a carbon question
    respectively. Since issue #240 both gate their charging on
    value_charge_gate()'s masks -- the published policy's own priced charge
    rule -- but neither carries its lot ledger. That is only sound if the
    ledger's discharge filter ("serve an import only from a lot cheaper than
    it") refuses nothing the gate admitted.

    Under the default "floor" reference it cannot, by construction: the gate
    admits a kWh only when its delivered cost is below the CHEAPEST import the
    season's discharge window offers. This case is the behavioural proof of
    that argument on the measured year -- the unpriced "greedy" loop with only
    the gate's two masks bolted on must reproduce run_batt("value")'s import
    and export series interval for interval. If a future change to the charge
    rule, the reference, or the discharge filter broke the equivalence, the two
    other scripts would silently diverge from the published dispatch and this
    case is what says so. SKIPS without the private archive."""
    files = sorted(glob.glob(USAGE_GLOB))
    if not files or not HOUSEHOLD_YAML.is_file():
        raise SkipCase(f"needs the private archive ({USAGE_GLOB}) and {HOUSEHOLD_YAML}")
    br.CSV = files[0]
    d = br.load()
    imp0 = d.Consumption.values.astype(float); gen0 = d.Generation.values.astype(float)
    gate = B.value_charge_gate(d, imp0, gen0)
    assert B.VALUE_CHARGE_REF == "floor", (
        "this equivalence is the 'floor' reference's own guarantee; under "
        "'best' a stored kWh may cost more than some import in its season and "
        "the lot filter stops being a no-op", B.VALUE_CHARGE_REF)

    worst = 0.0
    for cap, chg in ((13.5, B.CHARGE_KW), (27.0, B.CHARGE_KW_WITH_EXPANSION)):
        want_imp, want_exp, _, _ = B.run_batt(d, imp0, gen0, cap, "value", charge_kw=chg)
        got_imp, got_exp = _greedy_loop_with_gate(d, imp0, gen0, cap, chg, gate)
        for label, a, b in (("imp", want_imp, got_imp), ("exp", want_exp, got_exp)):
            gap = float(np.max(np.abs(np.asarray(a) - np.asarray(b))))
            worst = max(worst, gap)
            assert gap < 1e-9, (
                f"{cap} kWh: the gate alone does not reproduce the published "
                f"dispatch's {label} series (max gap {gap:.3e} kWh) -- the lot "
                "ledger's discharge filter is no longer a no-op, and the two "
                "scripts that use only the gate have silently diverged", cap, label)
    return (f"the shared charge gate alone reproduces the published dispatch at both "
            f"configurations on the measured year (max gap {worst:.1e} kWh)")


def _greedy_loop_with_gate(d, imp0, gen0, cap, charge_kw, gate):
    """run_batt's unpriced loop, verbatim, with the gate's masks bolted on.

    Deliberately a TRANSCRIPTION rather than a call into the module: an
    independent loop is what makes the equivalence above evidence rather than
    a tautology.

    IT MIRRORS ALL THREE ADAPTATIONS, in the shape all three now share:
    `surplus_ok` and `topup_ok` are read INSIDE their own charge branch, and a
    refused charge ends the interval rather than falling through to the next
    branch. `_run_batt_value()` does that with a lot ledger,
    `dsgs_vpp_backtest.run_batt_vpp()` with the VPP event rules on top, and
    `carbon_dispatch_tradeoff.run_batt_union()` with the carbon gate beside it
    (issue #240 review: run_batt_union used to put the mask in the branch's own
    CONDITION and gate only the solar branch, so a refused surplus fell through
    to a grid top-up and the grid branch was never priced at all -- two
    divergences this docstring would have gone on certifying).
    """
    eta = B.ETA
    imp = imp0.copy(); exp = gen0.copy()
    pwrq_dis = 11.5 / 4; pwrq_chg = charge_kw / 4
    soc = cap / 2
    p = d.p.values
    disch_win = gate["disch_win"]
    surplus_ok, topup_ok = gate["surplus_ok"], gate["topup_ok"]
    for i in range(len(d)):
        if exp[i] > 0 and not (disch_win[i] and imp[i] > 0):
            if surplus_ok[i]:
                c = min(exp[i], (cap - soc) / eta, pwrq_chg)
                if c > 0:
                    soc += c * eta; exp[i] -= c
            continue
        if p[i] == "sop":
            take = min(max((cap - soc) / eta, 0), pwrq_chg) if topup_ok[i] else 0
            if take > 0:
                soc += take * eta; imp[i] += take
            continue
        if disch_win[i]:
            dd = min(imp[i], soc * eta, pwrq_dis)
            if dd > 0:
                soc -= dd / eta; imp[i] -= dd
    return imp, exp


# ---------------------------------------------------------------------------
@case
def case_nbc_charge_and_discharge_cross_physical_zero():
    d = _frame().iloc[:3].copy()
    d['p'] = ['sop', 'on', 'on']
    i = np.array([1., 1., 0.]); e = np.array([.6, .6, 0.])
    tr = []
    B.run_batt(d, i, e, 2., 'value', soc0=0., trace=tr)
    charge = [x for x in tr if x['kind'] == 'charge_surplus']
    assert charge and abs(charge[0]['cost'] - (R.energy('W', 'sop') + R.NBC) / .9) < 1e-10
    discharge = [x for x in tr if x['kind'] == 'discharge']
    assert len(discharge) == 2, discharge
    assert abs(discharge[0]['kwh'] - .4) < 1e-10
    assert abs(discharge[0]['value'] - R.energy('W', 'on') - R.NBC) < 1e-10
    assert abs(discharge[1]['value'] - R.credit('W', 'on')) < 1e-10
    return 'solar capture incurs NBC and discharge splits at both physical and monthly zero'


@case
def case_artifact_strings_carry_no_process_narrative():
    """Every key and string in data/battery_dispatch_policies.json states a current fact. None refers
    to an issue, a pull request, a review, an acceptance criterion, an earlier
    version of the work, or a named LLM tool."""
    import csv as _csv
    import json as _json
    import re as _re
    from pathlib import Path as _Path
    here = _Path(__file__).resolve().parent
    path = next((p / "data" / "battery_dispatch_policies.json" for p in (here, *here.parents)
                 if (p / "data" / "battery_dispatch_policies.json").exists()), None)
    assert path is not None, "data/battery_dispatch_policies.json not found above this test file"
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


# ---------------------------------------------------------------------------
# The free fix as the two channels a dispatch model reads. Expected figures
# are worked on paper in each docstring.
# ---------------------------------------------------------------------------
def _weekdays(n_days):
    """Mon 2026-01-05 onward on the canonical TOU assignment, no load, no export."""
    dtr = pd.date_range("2026-01-05", periods=96 * n_days, freq="15min")
    d = pd.DataFrame({"dt": dtr})
    d["hour"] = d.dt.dt.hour + d.dt.dt.minute / 60
    d["p"] = [R.period_at(t) for t in d.dt]
    d["seas"] = "W"
    d["ym"] = d.dt.dt.to_period("M")
    d["Consumption"] = 0.0
    d["Generation"] = 0.0
    return d


@case
def case_free_fix_channels_do_not_offer_the_battery_surplus_the_shifted_charging_used():
    """Two weekdays, 11.5 kW charger (2.875 kWh per interval).
      Mon 18:00 (index 72, on-peak): one 2.0 kWh EV session.
      Tue 00:00-05:45 (96..119): 2.875 kWh of EV charging in every interval,
        so the overnight window has no room and the 2.0 kWh lands in the next
        super-off-peak interval, Tue 10:00 (index 136).
      Tue 10:00 and 10:15 (136, 137): the meter recorded 1.0 kWh of export each.
    Channels after the fix: at 136 the 2.0 kWh of charging uses the 1.0 kWh
    of export, so import 1.0 and export 0.0; at 137 import 0.0, export 1.0.
    1.0 kWh is met by recorded export; 1.0 kWh of export is left in the day.

    "evening" battery, 13.5 kWh, 5 kW charge (1.25 kWh per interval), empty at
    the start: Monday before 06:00 it tops up from the grid to 60% (8.1 kWh)
    and holds it; Monday on-peak has no import left to serve. Tuesday it can
    store surplus only where export remains: nothing at 136, 1.0 kWh at 137.
    Stored from surplus: 1.0 kWh. Read against the RECORDED export instead,
    the same load series offers 1.0 kWh at 136 as well, and the battery stores
    2.0 kWh, twice the export the day has left."""
    d = _weekdays(2)
    ev = np.zeros(len(d))
    d.loc[72, "Consumption"] = 2.0
    ev[72] = 2.0
    for i in range(96, 120):
        d.loc[i, "Consumption"] = 2.875
        ev[i] = 2.875
    d.loc[136, "Generation"] = 1.0
    d.loc[137, "Generation"] = 1.0
    assert d.p.values[72] == "on" and set(d.p.values[96:120]) == {"sop"}
    assert d.p.values[136] == "sop" and d.hour.values[136] == 10.0
    imp0 = d.Consumption.values.astype(float)
    gen0 = d.Generation.values.astype(float)
    was, was_detect = br.EV_ANALYSIS, br.detect_sessions
    br.EV_ANALYSIS = True
    br.detect_sessions = lambda frame: (ev.copy(), [(72, 72, 2.0)])
    try:
        assert abs(br.CAP_KWH - 2.875) < 1e-12, br.CAP_KWH
        load, moved_load, scen_load = B.free_fix_shift(d, imp0)
        imp, exp, moved, scenario, met = B.free_fix_channels(d, imp0, gen0)
        _i, e_routed, _s, _t = B.run_batt(d, imp, exp, 13.5, "evening",
                                          charge_kw=B.CHARGE_KW, soc0=0.0)
        _i, e_paired, _s, _t = B.run_batt(d, load, gen0, 13.5, "evening",
                                          charge_kw=B.CHARGE_KW, soc0=0.0)
        bill_routed, bill_paired = B.billed(d, imp, exp), B.billed(d, load, gen0)
    finally:
        br.EV_ANALYSIS, br.detect_sessions = was, was_detect
    assert scenario == scen_load == "a" and moved == moved_load == 2.0, (scenario, moved)
    assert load[72] == 0.0 and load[136] == 2.0, (load[72], load[136])
    assert (imp[136], exp[136], imp[137], exp[137]) == (1.0, 0.0, 0.0, 1.0), (
        imp[136:138], exp[136:138])
    assert met == 1.0 and exp.sum() == 1.0 and gen0.sum() == 2.0, (met, exp.sum())
    assert np.allclose(imp - exp, load - gen0, atol=1e-12), "the routing changed an interval's net"
    assert abs(bill_routed - bill_paired) < 1e-9, (bill_routed, bill_paired)
    stored_routed = float((exp - e_routed).sum())
    stored_paired = float((gen0 - e_paired).sum())
    assert abs(stored_routed - 1.0) < 1e-12, stored_routed
    assert abs(stored_paired - 2.0) < 1e-12, stored_paired
    assert stored_routed <= exp.sum() + 1e-12 < stored_paired, (
        "the paired reading no longer stores more surplus than the day has left")
    return ("2.0 kWh of shifted charging beside 1.0 kWh of export: the channels give "
            "import 1.0 / export 0.0, the battery stores 1.0 kWh of surplus (2.0 kWh "
            "when the load series is read against the recorded export), same bill")


@case
def case_no_ev_free_fix_counts_existing_import_against_the_observed_cap():
    """household.has_ev false: the free fix is 25% of on-peak house load, and
    the cap is the largest 15-minute import on the meter, on the interval's
    whole import. Mon 18:00..18:45 (72..75) 3.0 kWh each; Tue 00:00 (96) 3.0
    already, Tue 00:15 (97) 2.0 already. 3.0 kWh moves: 0 to 96 (full), 1.0
    to 97, 2.0 to 98. Nothing ends above 3.0 kWh."""
    d = _weekdays(3)
    for i in (72, 73, 74, 75):
        d.loc[i, "Consumption"] = 3.0
    d.loc[96, "Consumption"] = 3.0
    d.loc[97, "Consumption"] = 2.0
    imp0 = d.Consumption.values.astype(float)
    was = br.EV_ANALYSIS
    br.EV_ANALYSIS = False
    try:
        load, moved, scenario = B.free_fix_shift(d, imp0)
        imp, exp, _m, _s, met = B.free_fix_channels(d, imp0, np.zeros(len(d)))
    finally:
        br.EV_ANALYSIS = was
    assert scenario == "c" and abs(moved - 3.0) < 1e-12, (scenario, moved)
    want = {72: 2.25, 73: 2.25, 74: 2.25, 75: 2.25, 96: 3.0, 97: 3.0, 98: 2.0}
    for i, v in want.items():
        assert abs(load[i] - v) < 1e-12, (i, load[i], v)
    assert load.max() <= 3.0 + 1e-12, load.max()
    assert met == 0.0 and np.array_equal(imp, load) and exp.sum() == 0.0
    return ("the no-EV free fix leaves the 3.0 kWh interval at 3.0 and spreads the 3.0 kWh "
            "moved as 1.0 + 2.0 over the next two; no interval exceeds the observed maximum")


@case
def case_committed_post_behavior_channels_agree_with_the_behavior_artifact():
    """battery_dispatch_policies.json's post_behavior_channels against
    behavior_rebuild.json: the same free fix, so the same kWh met by recorded
    export and the same channel totals; and import after the fix = baseline
    import - the kWh met by export (moving load conserves it)."""
    import json as _json
    from pathlib import Path as _Path
    here = _Path(__file__).resolve().parent
    root = next(p for p in (here, *here.parents) if (p / "data" / "behavior_rebuild.json").exists())
    disp = _json.loads((root / "data" / "battery_dispatch_policies.json").read_text())
    beh = _json.loads((root / "data" / "behavior_rebuild.json").read_text())
    ch = disp["post_behavior_channels"]
    scen = beh["shifted_load_channels"]["scenarios"][disp["post_behavior"]["free_fix_scenario"]]
    assert ch["kwh_met_by_recorded_export"] == scen["kwh_met_by_recorded_export"], (ch, scen)
    assert ch["imports_kwh"] == scen["imports_kwh_after"], (ch, scen)
    assert ch["exports_kwh"] == scen["exports_kwh_after"], (ch, scen)
    assert round(ch["kwh_moved"]) == disp["post_behavior"]["kwh_moved"], ch
    base = beh["baseline"]
    assert abs(ch["imports_kwh"] - (base["imports_kwh"] - ch["kwh_met_by_recorded_export"])) <= 0.15
    assert abs(ch["exports_kwh"] - (base["exports_kwh"] - ch["kwh_met_by_recorded_export"])) <= 0.15
    return (f"{ch['kwh_met_by_recorded_export']} kWh of the {ch['kwh_moved']} kWh moved is met by "
            f"recorded export in both artifacts; imports {ch['imports_kwh']} kWh after the fix")


def main():
    listed = [fn.__name__ for fn in CASES]
    assert len(listed) == len(set(listed)), \
        f"CASES lists a case twice: {sorted(n for n in listed if listed.count(n) > 1)}"
    ran = skipped = failures = 0
    for fn in CASES:
        try:
            detail = fn()
        except SkipCase as e:
            print(f"SKIP {fn.__name__} ({e})")
            skipped += 1
        except AssertionError as e:
            print(f"FAIL {fn.__name__}\n     AssertionError: {e}")
            failures += 1
        except suite_runner.CASE_FAILURES as exc:  # noqa: BLE001
            print(f"FAIL {fn.__name__}\n     {type(exc).__name__}: {exc}")
            failures += 1
        else:
            print(f"ok   {fn.__name__} -- {detail}")
            ran += 1
    tail = f", {skipped} skipped" if skipped else ""
    print(f"\n{ran}/{len(CASES)} passed{tail}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
