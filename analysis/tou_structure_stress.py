#!/usr/bin/env python3
"""Tariff STRUCTURE stress test, not price level (issue #14).

TECHNICAL.md's escalation sensitivity (analysis/battery_dispatch_policies.py's
`escalation()`, reported in index.html §13) varies how fast $/kWh RATES rise
while holding the TOU window SHAPES fixed. This script holds today's prices
fixed and instead varies the window SHAPES: on-peak start/end, the weekday
midday super-off-peak window, and the summer-season month set. For a battery
with a 10-15 year horizon, a redrawn window boundary is a real, precedented
risk that the escalation-only sensitivity cannot see.

Corpus check (the issue's first acceptance criterion): this household's own
bill corpus ALREADY contains a real, bill-measured TOU-window structural
change, not merely a price change. `analysis/tou_audit.py` fits the exact
changeover day for the weekday 10am-2pm window from 2026 statement residuals
(35.4 kWh unexplained with no changeover, 0.5 kWh with one) and pins it to
`tou_audit.MIDDAY_SOP_START` (2026-03-01, ambiguous only within the enclosing
weekend 2026-02-28..2026-03-02): before that date those hours were off-peak;
after, they are super-off-peak. That measured change is exactly the shape of
the "midday super-off-peak narrowed or removed" scenario below, so that
scenario reverts to the pre-2026-03-01 structure directly rather than
inventing a hypothetical window. `analysis/lifetime_payback.py` separately
hardcodes a THIRD, older window shape for 2020-2025 (`_per_old`: midday SOP
only in March/April) for its multi-year valuation, but that shape is not
independently bill-confirmed the way the 2026-03-01 change is (no
`tou_audit.py` function scores it, and the bill corpus used here only starts
2024-05-25) -- noted, not relied on, as a lead for a future audit rather than
treated as measured precedent in this script.

The other three scenarios have no in-corpus precedent, so each cites external,
verifiable grounding instead, per the issue's own instruction to label an
ungrounded scenario hypothetical:

  on-peak widened / on-peak shifted later -- BOTH draw on the same real,
  well-documented history of THIS utility's own default TOU window: SDG&E's
  on-peak period was 11am-6pm (7 hours) for roughly 30 years before the CPUC's
  March 2019 mandated default-TOU transition moved it to today's 4-9pm
  (5 hours), explicitly to track the evening "duck curve" net-demand peak as
  rooftop solar grew (KPBS "SDG&E's New Time-Of-Use Plan Explained", July
  2019; Utility Dive "California utilities prep nation's biggest time-of-use
  rate roll-out"). "On-peak widened" tests a partial reversion toward that
  historical WIDTH (7h, at 14-21 rather than the historical clock hours);
  "on-peak shifted later" tests a further, smaller move in the SAME direction
  the 2019 transition already moved (16-21 -> 17-22) -- a real, precedented
  lever, not an invented one, even though the specific magnitude modeled here
  is a bounding choice, not a re-enactment of the 2019 change itself. Labeled
  "historically motivated" rather than "measured" for exactly that reason
  (Codex adversarial review, second pass): the DIRECTION and mechanism trace
  to real history, but neither exact scenario was itself ever observed, so
  claiming "measured" would overstate the evidentiary basis of the dollar
  figures that follow from it.

  summer season extended -- NO precedent was found: SDG&E's summer (Jun-Oct,
  5 months) is already longer than PG&E's or SCE's (Jun-Sep, 4 months each),
  and no CPUC proceeding defining a longer season turned up. Modeled as a
  bounding hypothetical (extend one month, through November) motivated by
  real (if not yet regulatorily acted-on) evidence that California's fire/
  heat season is measurably lengthening into the traditionally cooler months
  (NOAA/Yale Climate Connections coverage of the Jan 2025 LA fires; Scripps
  Institution of Oceanography Santa Ana wind-timing research). Labeled
  hypothetical in both this artifact and the report prose, per the issue's
  own explicit instruction.

Mechanics: `rates.py`'s canonical `period()`/`period_at()` and `SUMMER_MONTHS`
are NOT modified (they are the single source of truth for the CURRENT
tariff). Instead `period_variant()` here is a parametrized generalization
(verified to reproduce `rates.period` exactly at today's parameters) used
only to build a scenario's OWN `p`/`seas` columns on a COPY of the real
measured year -- the physical Consumption/Generation never change, only
which TOU bucket each interval falls into. `behavior_rebuild.build_sop_index/
shift_ev/shift_house` and `battery_dispatch_policies.run_batt/free_fix_shift`
all read `p`/`hour`/`seas` off the frame they are given, not off `rates.py`
directly, so re-running them against a scenario frame naturally re-derives
the household's own free-fix shift target (scenario a's EV shift or
scenario c's house-load shift, whichever `battery_dispatch_policies.
free_fix_shift` selects for this household -- see `_pipeline()` below) and
the battery's discharge windows under that scenario's own structure, with
zero changes to either module.

Each scenario reports three deltas against the CURRENT-structure figures
(recomputed fresh here, not read from a sibling artifact, so the comparison
is apples-to-apples on identical code and identical physical data):
  baseline_delta_usd          -- change to the no-behavior, no-battery bill
  behavior_save_delta_usd     -- change to the household's own free-fix
    saving (scenario a's EV shift, or scenario c's house-load shift when
    household.has_ev is false), selected by battery_dispatch_policies.
    free_fix_shift() -- the same MID-package convention every other
    consumer of that function uses, not a locally re-derived branch
  battery_marginal_delta_usd  -- change to the battery's own marginal saving
    (the published price-aware policy, on top of the shifted load -- the same
    integrated, decision-relevant convention battery_dispatch_policies.py and
    the report's MID package use)
and a combined `total_package_impact_usd` = baseline_delta_usd -
behavior_save_delta_usd - battery_marginal_delta_usd: the change in the
signed annual credit balance before settlement of a household with the
free-fix shift and the price-aware battery both applied, under that scenario,
holding physical usage fixed. Positive = a higher balance. It ranks the
scenarios; it is NOT what the household would pay or save (see below).

WHAT THE DOLLAR FIGURES MEASURE (issue #321 finding 2). rates.bill_nem sums
one SIGNED balance per calendar month the modeled year touches (a 365-day year
that starts mid-month touches thirteen; the count is read off the frame and
published as `monthly_balances_summed`, never typed): a month in which export
credits exceed charges contributes a negative amount, and no annual true-up,
credit forfeiture or minimum-charge settlement is applied. Every *_usd figure here is therefore a
signed annual credit balance BEFORE annual settlement, or a change in one. It
is not a payable bill. A scenario's own implied post-package balance
(baseline_bill_usd - behavior_save_usd - battery_marginal_save_usd) can fall
below the year's fixed charges (rates.BSC x billing days), and can go negative:
that is a balance no customer is billed. The artifact states this in
`quantity_label`, publishes each scenario's `post_package_signed_balance_usd`
beside `annual_fixed_charge_usd`, and flags
`post_package_balance_below_fixed_charge`. The settled payable amount is NOT
computed (the settlement mechanics are not modeled): it reads not_determined.
Every generated string that states a dollar figure names this quantity:
worst_scenario.sentence states a change in the signed balance before
settlement, never a cost to the household.

Output: tou_structure_stress.json. This script fully regenerates the
committed artifact.
"""
import json
import os

import numpy as np

import behavior_rebuild as br
import battery_dispatch_policies as bdp
import rates as R
import tou_audit as TA

CAP_KWH = 13.5
POWER_KW = 11.5   # continuous DISCHARGE, Tesla's own datasheet
CHARGE_KW = bdp.CHARGE_KW  # continuous CHARGE (5 kW), issue #40 -- imported from
                           # battery_dispatch_policies.py so this script cannot
                           # drift onto a different figure than the canonical engine

CURRENT = dict(on_start=16, on_end=21, weekday_sop_windows=((0, 6), (10, 14)),
              weekend_sop_end=14, summer_months=frozenset(R.SUMMER_MONTHS))


def repo_root():
    for base in (os.getcwd(), os.path.dirname(os.path.abspath(__file__))):
        p = base
        for _ in range(8):
            if os.path.exists(os.path.join(p, "data", "plan_results.csv")):
                return p
            p = os.path.dirname(p)
    raise SystemExit("repo root not found (data/plan_results.csv)")


def period_variant(hour_frac, is_weekend, on_start, on_end, weekday_sop_windows,
                    weekend_sop_end):
    """Parametrized generalization of rates.period(). At CURRENT's parameters
    this reproduces rates.period exactly (verified directly in
    test_tou_structure_stress.py, not merely assumed from the algebra)."""
    if on_start <= hour_frac < on_end:
        return "on"
    if is_weekend:
        return "sop" if hour_frac < weekend_sop_end else "off"
    for a, b in weekday_sop_windows:
        if a <= hour_frac < b:
            return "sop"
    return "off"


def assign_structure(d, on_start, on_end, weekday_sop_windows, weekend_sop_end,
                     summer_months):
    """A COPY of d with p/seas rebuilt under the given window structure.
    Consumption/Generation (physical reality) are untouched -- only which
    TOU bucket each interval is billed under changes. `wkend` (holiday-aware
    weekend flag) and `ym` (calendar month) are structure-invariant and
    carried over unchanged."""
    d2 = d.copy()
    hour = d.hour.values
    wkend = d.wkend.values
    d2["p"] = [period_variant(h, w, on_start, on_end, weekday_sop_windows, weekend_sop_end)
               for h, w in zip(hour, wkend)]
    d2["seas"] = np.where(d.dt.dt.month.isin(sorted(summer_months)), "S", "W")
    return d2


SCENARIOS = {
    "onpeak_widened": dict(
        label="On-peak widened (16-21 -> 14-21, 5h -> 7h)",
        params=dict(on_start=14, on_end=21,
                    weekday_sop_windows=CURRENT["weekday_sop_windows"],
                    weekend_sop_end=CURRENT["weekend_sop_end"],
                    summer_months=CURRENT["summer_months"]),
        precedent="historically motivated",
        precedent_note=(
            "SDG&E's own on-peak window was 11am-6pm (7 hours) for roughly 30 "
            "years before the CPUC's March 2019 mandated default-TOU transition "
            "moved it to today's 4-9pm (5 hours). Widening today's window to "
            "7 hours (14-21) matches that historical WIDTH, not its exact "
            "clock hours (11-18) -- the DIRECTION and rough magnitude are real "
            "precedent, but this specific scenario was never itself observed, "
            "so it is labeled 'historically motivated', not 'measured': the "
            "cited history supports the direction and the width, not this "
            "exact window. Sources: KPBS \"SDG&E's New Time-Of-Use Plan "
            "Explained\" (Jul 2019), Utility Dive \"California utilities prep "
            "nation's biggest time-of-use rate roll-out\"."),
    ),
    "onpeak_shifted_later": dict(
        label="On-peak shifted later (16-21 -> 17-22)",
        params=dict(on_start=17, on_end=22,
                    weekday_sop_windows=CURRENT["weekday_sop_windows"],
                    weekend_sop_end=CURRENT["weekend_sop_end"],
                    summer_months=CURRENT["summer_months"]),
        precedent="historically motivated",
        precedent_note=(
            "The same March 2019 CPUC-mandated transition moved the on-peak "
            "window LATER (11am-6pm -> 4pm-9pm) by regulatory design, "
            "explicitly to track the evening 'duck curve' net-demand peak as "
            "rooftop solar grew. A further 1-hour later shift (17-22) tests "
            "continuation of that same, real regulatory trend -- a real "
            "lever, not an invented one -- but this exact magnitude (17-22) "
            "was never itself observed (the 2019 transition landed at 16-21 "
            "and stopped there), so it is labeled 'historically motivated', "
            "not 'measured': the cited history supports the direction of the "
            "shift, not this exact window."),
    ),
    "midday_sop_narrowed": dict(
        label="Midday super-off-peak narrowed (weekday 10-14 reverts to off-peak)",
        params=dict(on_start=CURRENT["on_start"], on_end=CURRENT["on_end"],
                    weekday_sop_windows=((0, 6),),
                    weekend_sop_end=CURRENT["weekend_sop_end"],
                    summer_months=CURRENT["summer_months"]),
        precedent="measured, in-corpus",
        precedent_note=(
            f"Reverts the weekday 10am-2pm super-off-peak window (added "
            f"{TA.MIDDAY_SOP_START.isoformat()}, per tou_audit.py's own "
            "changeover-day fit against statement residuals: 35.4 kWh "
            "unexplained with no changeover, 0.5 kWh with one) back to its "
            "pre-change state (off-peak) -- an actual structural change "
            "already observed in this household's own bill corpus, not a "
            "hypothetical one."),
    ),
    "summer_extended": dict(
        label="Summer season extended one month (Jun-Oct -> Jun-Nov)",
        params=dict(on_start=CURRENT["on_start"], on_end=CURRENT["on_end"],
                    weekday_sop_windows=CURRENT["weekday_sop_windows"],
                    weekend_sop_end=CURRENT["weekend_sop_end"],
                    summer_months=frozenset({6, 7, 8, 9, 10, 11})),
        precedent="hypothetical",
        precedent_note=(
            "No precedent found: SDG&E's summer (Jun-Oct, 5 months) is "
            "already longer than PG&E's or SCE's (Jun-Sep, 4 months each), "
            "and no CPUC proceeding defining a longer season was found. "
            "Modeled as a bounding hypothetical, motivated by real (if not "
            "yet regulatorily acted-on) evidence that California's fire/heat "
            "season is measurably lengthening into the traditionally cooler "
            "months (NOAA/Yale Climate Connections coverage of the Jan 2025 "
            "LA fires; Scripps Institution of Oceanography Santa Ana "
            "wind-timing research). Labeled hypothetical, not measured."),
    ),
}


ETA = np.sqrt(0.90)
STEADY_STATE_TOL_KWH = 0.01
STEADY_STATE_MAX_ITERS = 8


def _steady_state_battery(d, imp_shifted, gen0, charge_kw=None):
    """run_batt always starts at soc0=cap/2 and runs the year once -- a
    one-time year-1 boundary condition, not a steady annual cycle. Left
    uncorrected, a scenario whose altered window shape happens to leave the
    battery meaningfully more or less full at year's end than another
    scenario would fold un-costed "free" starting charge or un-recovered
    "stranded" ending charge into the very DELTA this script exists to
    report (Codex adversarial review, third pass -- the identical class of
    boundary-condition issue battery_sizing_curve.py's `_steady_state_run`
    fixed for issue #12's capacity sweep, reimplemented locally here rather
    than importing that module's underscore-prefixed internal helper
    across a script boundary). Iterates run_batt, feeding each pass's
    ending SOC forward as the next pass's starting SOC, until they converge
    to within STEADY_STATE_TOL_KWH kWh -- a steady annual charge/discharge
    cycle, not an arbitrary one-time boundary.

    charge_kw (issue #40) is threaded straight through to run_batt's own
    charge-direction parameter; default None preserves the prior symmetric
    (POWER_KW both ways) behavior exactly."""
    soc0 = CAP_KWH / 2
    for it in range(STEADY_STATE_MAX_ITERS):
        imp2, exp2, served, thru = bdp.run_batt(
            d, imp_shifted, gen0, CAP_KWH, bdp.PUBLISHED_POLICY, power_kw=POWER_KW,
            charge_kw=charge_kw, soc0=soc0)
        soc_final = soc0 + thru - served / ETA
        if abs(soc_final - soc0) < STEADY_STATE_TOL_KWH:
            return imp2, exp2, soc0
        soc0 = soc_final
    raise SystemExit(
        "tou_structure_stress: SOC did not converge to a steady annual cycle "
        f"within {STEADY_STATE_MAX_ITERS} iterations -- last diff "
        f"{soc_final - soc0:.4f} kWh")


def _free_fix(d):
    """Frame adapter for battery_dispatch_policies.free_fix_channels().

    free_fix_shift() -- and behavior_rebuild.detect_sessions/shift_ev/
    shift_house underneath it -- read d.Consumption/d.Generation directly.
    Every frame this script builds (main()'s `d` and every
    assign_structure() scenario copy of it) already carries those columns
    UNCHANGED alongside imp/exp: assign_structure()'s own contract is that
    physical Consumption/Generation never change, only p/seas do, so
    d.imp.values is always numerically identical to d.Consumption.values
    here. This wrapper makes that an explicit, local contract instead of an
    implicit fact _pipeline() would otherwise have to already know, and is
    the one place this script calls the shared function rather than
    re-deriving household.has_ev itself (issue #245).

    Returns (imp, exp, kwh_moved, scenario): the two meter channels after
    the fix, from battery_dispatch_policies.free_fix_channels(). Load the
    fix adds to an interval reduces the export recorded there before it
    raises import, so the battery below never sees shifted load as import
    beside the surplus that load consumes."""
    imp0 = d.imp.values.astype(float)
    exp0 = d.exp.values.astype(float)
    imp, exp, moved, scenario, _met = bdp.free_fix_channels(d, imp0, exp0)
    return imp, exp, moved, scenario


def _pipeline(d):
    """(baseline_bill, behavior_save, battery_marginal_save, scenario) for
    one structure's frame -- THIS household's own free behavior fix, via
    battery_dispatch_policies.free_fix_shift() (scenario a, the EV charge
    reschedule at 100% compliance, when household.has_ev is true; scenario
    c, 25% of flexible on-peak house load, when it is false), then the
    published price-aware battery marginal on top of the shifted load --
    the SAME MID-package convention every other consumer of free_fix_shift()
    uses (battery_dispatch_policies.py, battery_plan_matrix.py,
    battery_sizing_curve.py, extended_findings.py, irreducible_bill.py,
    uncertainty_propagation.py), via the one shared implementation rather
    than a locally re-derived branch (issue #245).

    `scenario` (free_fix_shift's own "a"/"c" letter) is returned, not just
    the dollar figures, so main() can describe which fix actually ran
    (issue #245 fix round 1) by reading THIS return value -- never by
    re-deriving household.has_ev a second time."""
    baseline_bill = br.bill(d, "imp", "exp")

    imp_shifted, exp_shifted, _moved, scenario = _free_fix(d)

    f = d.copy(); f["imp"] = imp_shifted; f["exp"] = exp_shifted
    behavior_bill = br.bill(f, "imp", "exp")
    behavior_save = baseline_bill - behavior_bill

    imp_batt, exp_batt, _soc0 = _steady_state_battery(
        d, imp_shifted, exp_shifted, charge_kw=CHARGE_KW)
    battery_bill = bdp.billed(d, imp_batt, exp_batt)
    battery_marginal = behavior_bill - battery_bill

    return baseline_bill, behavior_save, battery_marginal, scenario


# Text describing THIS household's own free fix, keyed by the scenario
# _pipeline()/free_fix_shift() actually selected -- read from that return
# value in main(), never re-derived from household.has_ev a second time
# (issue #245 fix round 1: that re-derivation is exactly the eighth-site
# shape the original fix removed). Scenario a's two phrases are the exact
# words main() always published before this dict existed, so an EV
# household's data/tou_structure_stress.json stays byte-identical.
_FIX_METHOD_PHRASE = {
    bdp.FREE_FIX_SCENARIO_EV: "the same EV-shift (behavior_rebuild.shift_ev, 100% compliance)",
    bdp.FREE_FIX_SCENARIO_NO_EV: ("the same house-load shift (behavior_rebuild.shift_house, "
                                  "25% of flexible on-peak house load)"),
}
_FIX_SENTENCE_PHRASE = {
    bdp.FREE_FIX_SCENARIO_EV: "the EV shift",
    bdp.FREE_FIX_SCENARIO_NO_EV: "the house-load shift",
}


QUANTITY_NAME = "signed annual credit balance before settlement"


def monthly_balances_summed(d):
    """How many monthly balances rates.bill_nem sums for frame `d`: one per
    distinct `ym`, the column rates.bill_nem_monthly groups by."""
    return int(d.ym.nunique())


def quantity_label(n_months):
    """The artifact's statement of what every *_usd figure is. The month count
    is the frame's own (monthly_balances_summed), never a typed "twelve"."""
    return (
        f"Every *_usd figure is a {QUANTITY_NAME} (the sum of the {n_months} "
        "signed monthly balances from rates.bill_nem, one per calendar month "
        "the modeled year touches), or a change in one. It is not a payable "
        "bill and not a payable-bill reduction: no annual true-up, credit "
        "forfeiture or minimum charge is applied.")


def worst_sentence(label, impact, fix_phrase):
    """worst_scenario.sentence. States the figure as what it is -- a change in
    the signed balance before settlement -- and says in the same sentence pair
    that it is not a household cost."""
    if impact > 0:
        lead = (f"{label} raises the {QUANTITY_NAME} the most: by "
                f"${impact:.2f}/yr against the current structure")
    else:
        lead = (f"No scenario raises the {QUANTITY_NAME}; {label} has the "
                f"largest change, ${impact:.2f}/yr against the current "
                "structure")
    return (f"{lead}, with {fix_phrase} and the price-aware battery applied "
            "and physical usage held at the measured year. This is a change "
            "in a signed balance before annual settlement, not a cost to the "
            "household; the change in the settled payable amount is not "
            "determined.")


def _balance_diagnostics(baseline_bill, behavior_save, battery_marginal,
                         fixed_charge):
    """The signed balance a structure's own three figures imply once the free
    fix and the battery are both applied, set beside the year's fixed charges.

    Pure arithmetic on figures this script already computes; no settlement is
    modeled. A balance under the fixed charges means the signed energy and NBC
    terms net to a credit over the year -- an amount annual settlement would
    change, which is why the flag exists."""
    balance = baseline_bill - behavior_save - battery_marginal
    return {
        "post_package_signed_balance_usd": round(balance, 2),
        "annual_fixed_charge_usd": round(fixed_charge, 2),
        "post_package_balance_minus_fixed_charge_usd": round(balance - fixed_charge, 2),
        "post_package_balance_below_fixed_charge": bool(balance < fixed_charge),
    }


def _jsonify_structure(params):
    """Plain-JSON rendering of a scenario's window-structure params."""
    return {
        "on_start": params["on_start"],
        "on_end": params["on_end"],
        "weekday_sop_windows": [list(w) for w in params["weekday_sop_windows"]],
        "weekend_sop_end": params["weekend_sop_end"],
        "summer_months": sorted(params["summer_months"]),
    }


def _build_output(d):
    """Pure, in-memory build of the artifact dict from an already-loaded
    frame `d` -- everything main() does EXCEPT reading usage.csv and
    writing to disk, split out so a test can exercise the method/sentence
    text (issue #245 fix round 1) against a synthetic no-EV frame without
    ever touching the real committed data/tou_structure_stress.json."""
    cur_baseline, cur_behavior_save, cur_battery_marginal, cur_scenario = _pipeline(d)
    # The year's fixed charges exactly as rates.bill_nem_monthly bills them:
    # BSC per billing day. Structure-invariant (no scenario changes the days).
    fixed_charge = int(d.dt.dt.date.nunique()) * R.BSC
    n_months = monthly_balances_summed(d)

    out = {
        "method": (
            "holds today's $/kWh rates fixed and varies the TOU WINDOW "
            "SHAPES instead (on-peak start/end, weekday midday "
            "super-off-peak window, summer-season months), re-running "
            f"{_FIX_METHOD_PHRASE[cur_scenario]} and "
            "price-aware battery dispatch (battery_dispatch_policies."
            "run_batt, the published policy) pipelines against each scenario's own "
            "p/seas assignment -- both already read p/hour/seas off the "
            "frame they are given, so no changes to either module were "
            "needed."),
        "quantity_label": quantity_label(n_months),
        "monthly_balances_summed": n_months,
        "settlement_modeled": False,
        "payable_bill_after_settlement": "not_determined",
        "annual_fixed_charge_usd": round(fixed_charge, 2),
        "annual_fixed_charge_basis": (
            "rates.BSC ($/day) x the billing days in the modeled year; the "
            "floor a signed balance is compared with"),
        "current_structure": _jsonify_structure(CURRENT),
        "current_figures_usd": {
            "baseline_bill": round(cur_baseline, 2),
            "behavior_save": round(cur_behavior_save, 2),
            "battery_marginal_save": round(cur_battery_marginal, 2),
        },
        "current_balance_diagnostics": _balance_diagnostics(
            cur_baseline, cur_behavior_save, cur_battery_marginal, fixed_charge),
        "scenarios": {},
    }

    for key, spec in SCENARIOS.items():
        d_scen = assign_structure(d, **spec["params"])
        base, beh, batt, _scen = _pipeline(d_scen)
        baseline_delta = base - cur_baseline
        behavior_delta = beh - cur_behavior_save
        battery_delta = batt - cur_battery_marginal
        total_impact = baseline_delta - behavior_delta - battery_delta
        out["scenarios"][key] = {
            "label": spec["label"],
            "precedent": spec["precedent"],
            "precedent_note": spec["precedent_note"],
            "structure": _jsonify_structure(spec["params"]),
            "baseline_bill_usd": round(base, 2),
            "behavior_save_usd": round(beh, 2),
            "battery_marginal_save_usd": round(batt, 2),
            "baseline_delta_usd": round(baseline_delta, 2),
            "behavior_save_delta_usd": round(behavior_delta, 2),
            "battery_marginal_delta_usd": round(battery_delta, 2),
            "total_package_impact_usd": round(total_impact, 2),
        }
        out["scenarios"][key].update(
            _balance_diagnostics(base, beh, batt, fixed_charge))

    out["scenarios_with_balance_below_fixed_charge"] = [
        k for k, v in out["scenarios"].items()
        if v["post_package_balance_below_fixed_charge"]]

    worst_key = max(out["scenarios"], key=lambda k: out["scenarios"][k]["total_package_impact_usd"])
    worst = out["scenarios"][worst_key]
    out["worst_scenario"] = {
        "key": worst_key,
        "label": worst["label"],
        "total_package_impact_usd": worst["total_package_impact_usd"],
        "quantity": f"change in {QUANTITY_NAME}",
        "sentence": worst_sentence(
            worst["label"], worst["total_package_impact_usd"],
            _FIX_SENTENCE_PHRASE[cur_scenario]),
    }
    return out


def main():
    d = br.load()
    d["imp"] = d.Consumption.astype(float)
    d["exp"] = d.Generation.astype(float)

    out = _build_output(d)

    root = repo_root()
    tmp = os.path.join(root, "data", "tou_structure_stress.json.tmp")
    with open(tmp, "w") as fh:
        json.dump(out, fh, indent=1)
    os.replace(tmp, os.path.join(root, "data", "tou_structure_stress.json"))
    print("wrote data/tou_structure_stress.json")
    print("worst scenario:", out["worst_scenario"]["sentence"])


if __name__ == "__main__":
    main()
