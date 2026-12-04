#!/usr/bin/env python3
"""Tests for uncertainty_propagation.py (issue #15).

uncertainty_propagation.py's own module-level imports are private-data-free
(json/pathlib/sys/numpy only) -- behavior_rebuild/battery_dispatch_policies
are imported LAZILY, inside dispatch_calibration(), so the module itself
imports cleanly on any checkout. The household.PATH stub below is still
applied first, matching the repo convention (test_battery_sizing_curve.py),
so this file behaves the same way on a checkout with no private data at all:
cases that need the real archive gate on its presence and SKIP rather than
fail. This checkout DOES have the private archive staged, so those cases run
for real, not just import-clean.

Run from the repo root:  ./.venv/bin/python analysis/test_uncertainty_propagation.py
"""
import glob
import json
import os
import pathlib
import re
import sys
import tempfile

import numpy as np

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import suite_runner  # noqa: E402

import household as _hh
_HH_DIR = tempfile.TemporaryDirectory()
_hh.PATH = pathlib.Path(_HH_DIR.name) / "household.yaml"
_hh.PATH.write_text(
    "household:\n  pto_date: 2019-12-01\nlocation:\n  lat: 33.0\n"
    "solar:\n  install_invoice_usd: 30000\n  install_paid_date: 2019-12-01\n"
    "charger:\n  kw: 11.5\ncleaning_history: []\n"
    "gas:\n  therm_allin_usd: 2.0\n"
    "misc:\n  miles_per_year: 12000\n  supercharge_kwh_yr: 500\n")
_hh._cache = None

import behavior_rebuild as br  # noqa: E402
import uncertainty_propagation as up  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
USAGE_GLOB = str(ROOT / "private" / "1-raw-data" / "Electric_15_Minute_*.csv")
HOUSEHOLD_YAML = ROOT / "private" / "household.yaml"
DATA = ROOT / "data"
# issue #60: samA.csv/samB.csv are read via BARE relative filenames inside
# uncertainty_propagation.py, matching threeway_production_validation.py's
# own load_sam_hourly() contract exactly (the private/verify sandbox's own
# documented run convention -- see this module's CALIBRATION docstring
# section) -- so any case that calls dispatch_calibration()/build() must
# os.chdir() into SANDBOX first, the SAME pattern test_threeway_production_
# validation.py's own archive-gated cases already use.
SANDBOX = ROOT / "private" / "verify"

CASES = []


def case(fn):
    CASES.append(fn)
    return fn


class SkipCase(Exception):
    """Raised by a case whose preconditions this checkout cannot meet (no
    private Green Button archive). Counted as neither pass nor fail."""


def _require_archive():
    files = sorted(glob.glob(USAGE_GLOB))
    if not files or not HOUSEHOLD_YAML.is_file():
        raise SkipCase(f"needs the private archive ({USAGE_GLOB}) and "
                       f"{HOUSEHOLD_YAML}, neither of which this checkout has")
    br.CSV = files[0]
    return files[0]


def _require_sam():
    """issue #60: samA.csv/samB.csv, staged at SANDBOX by stage-private-
    data.sh, needed by any case that calls dispatch_calibration()/build()."""
    if not (SANDBOX / "samA.csv").is_file() or not (SANDBOX / "samB.csv").is_file():
        raise SkipCase(f"needs {SANDBOX}/samA.csv and samB.csv, which this "
                       "checkout does not have")


def _in_sandbox(fn, *args, **kwargs):
    """Run fn(*args, **kwargs) with CWD temporarily at SANDBOX -- the
    os.chdir/finally dance dispatch_calibration()/build() need (issue #60),
    centralized here so every call site doesn't repeat it."""
    _require_sam()
    cwd = os.getcwd()
    os.chdir(str(SANDBOX))
    try:
        return fn(*args, **kwargs)
    finally:
        os.chdir(cwd)


EPS = 1e-9


def _committed(name):
    return json.loads((DATA / name).read_text())


# ---------------------------------------------------------------------------
# (a) pure-math unit tests -- no archive, no private data at all
# ---------------------------------------------------------------------------
@case
def case_payback_of_matches_hand_computation():
    # flat $1000/yr saving, no escalation, no fade, $3000 price -> exactly 3 yr
    pb = up.payback_of(1000.0, 0.0, 0.0, 3000.0)
    assert abs(pb - 3.0) < EPS, f"expected exactly 3.0 yr, got {pb}"
    # a price that is never reached within the horizon is NaN, not an error
    pb_never = up.payback_of(1.0, 0.0, 0.0, 1_000_000.0, horizon=5)
    assert np.isnan(pb_never), "a price never reached within the horizon must be NaN"
    return "payback_of reproduces a hand-computed flat-saving payback and returns NaN when unreached"


@case
def case_npv_of_matches_hand_computation():
    # flat $1000/yr for 2 years at 0% discount, minus $1500 price -> +$500
    npv = up.npv_of(1000.0, 0.0, 0.0, 1500.0, disc=0.0, horizon=2)
    assert abs(npv - 500.0) < EPS, f"expected exactly 500.0, got {npv}"
    return "npv_of matches a hand-computed zero-discount NPV"


@case
def case_esc_hi_matches_committed_tou_spread_ladder_ceiling():
    """AC1's escalation band cites data/tou_spread.json's own uniform_ladder
    ceiling; this pins the hardcoded ESC_HI to that artifact so a future
    regeneration of tou_spread.json cannot silently drift out of sync with
    this script's documented evidential basis."""
    ladder = _committed("tou_spread.json")["battery"]["uniform_ladder"]
    ladder_max_pct = max(float(k.rstrip("%")) for k in ladder)
    assert abs(ladder_max_pct / 100 - up.ESC_HI) < EPS, (
        f"ESC_HI={up.ESC_HI} no longer matches tou_spread.json's ladder "
        f"ceiling ({ladder_max_pct}%)")
    return f"ESC_HI ({up.ESC_HI}) matches tou_spread.json's uniform_ladder ceiling"


@case
def case_spread_trend_is_still_not_determined_so_esc_stays_a_blended_scalar():
    """Issue #87: `esc` scales save1 by ONE blended factor rather than each
    TOU period's own separately-measured rate path. Super-off-peak -- the
    charging leg, the other side of the arbitrage spread -- has a point
    estimate whose 95% interval includes zero in both seasons: not
    resolved. Combining an on-peak cell trend with an unresolved
    super-off-peak point estimate to build a per-period spread trend would
    manufacture a specific-looking number that is really just whichever
    central estimate the noisy leg landed on. The spread-level
    structural-break test -- which differences the two legs directly, so
    that uncertainty carries through instead of hiding inside an on-peak
    number (see the (b) docstring above payback_of/npv_of) -- currently
    returns "not determined" in both seasons, with an inadequate
    post-break fit in each. A per-period model built from the per-cell
    trends would inherit at least as much uncertainty as the direct spread
    test already found inadequate, so issue #87 resolved as "document the
    gap" rather than "build the model". If a longer bill corpus ever gives
    tou_spread.py's test enough power to determine the spread trend,
    THIS CHECK FAILS -- that is the signal to revisit #87 for real
    per-period modeling, not to update this assertion.

    No rate, interval or level count is pinned here: the module quotes none
    as fixed text. The on-peak wording is derived per season at run time
    (see the case_escalation_note_* cases), so an on-peak interval that
    includes zero is a state the note describes, not a failure."""
    tou_spread = _committed("tou_spread.json")
    spread = tou_spread["delivery_spread"]
    for season in ("summer", "winter"):
        s = spread[season]
        assert s["verdict"] == "not determined", (
            f"tou_spread.json's {season} spread trend is no longer "
            f"'not determined' (now {s['verdict']!r}) -- the bill corpus has "
            f"grown enough to resolve it; issue #87's per-period escalation "
            f"model should be revisited with this new evidence, not deferred "
            f"again")
        post_break = s.get("post_break") or {}
        assert post_break.get("adequate") is False, (
            f"tou_spread.json's {season} post-break spread estimate is now "
            f"'adequate' (or post_break's shape changed to {post_break!r}) -- "
            f"same signal as above, issue #87 should be revisited")

    cells = tou_spread["delivery_cell_escalation"]

    def _excludes_zero(ci):
        return ci is not None and not (ci[0] <= 0 <= ci[1])

    for season in ("summer", "winter"):
        sop_ci = cells[f"{season}_super_off_peak"]["escalation_ci95_pct_yr"]
        assert not _excludes_zero(sop_ci), (
            f"{season}_super_off_peak's CI {sop_ci} now excludes zero -- it "
            f"has become a RESOLVED trend, not the noisy one this docstring "
            f"describes; issue #87's per-period model should be revisited "
            f"with this new evidence")

    # The generator's own fail-closed text builders accept the committed
    # artifact: every state they refuse is a reason to revisit #87.
    up.escalation_two_sided_evidence_note(tou_spread)
    up.escalation_basis_text(tou_spread)

    return ("the spread trend remains 'not determined' in both seasons and "
            "super-off-peak stays unresolved, so deferring a per-TOU-period "
            "escalation model (issue #87) remains the evidence-based call -- "
            "esc's single blended scalar stays the explicitly-flagged, "
            "unproven INHERITED assumption it already was, not itself proven "
            "correct")


# Hand-built tou_spread.json-shaped inputs for the escalation text builders.
# Every figure is invented for the case and none is the committed artifact's;
# each expected fragment below is written by hand from these inputs.
def _fit(est, lo, hi, **extra):
    return {"escalation_pct_yr": est, "escalation_ci95_pct_yr": [lo, hi], **extra}


def _tou_spread_like(summer_on=(6.0, 2.0, 10.0), winter_on=(8.0, 3.0, 13.0),
                     summer_sop=(-20.0, -60.0, 60.0), winter_sop=(-22.0, -50.0, 21.0),
                     winter_off_rates=(0.25, 0.30)):
    def spread(est, lo, hi):
        return {"verdict": "not determined", "escalation_pct_yr": est,
                "escalation_ci95_pct_yr": [lo, hi],
                "post_break": {"adequate": False,
                               "escalation_ci95_pct_yr": [-5.0, 4.0],
                               "escalation_ci95_pct_yr_selection_adjusted": [-10.0, 10.0]}}
    return {
        "battery": {
            "uniform_ladder": {"3%": {}, "5%": {}, "8%": {}, "12%": {}},
            "per_period": {"summer": {"verdict": "not determined"},
                           "winter": {"verdict": "not determined"}},
        },
        "delivery_cell_escalation": {
            "summer_on_peak": _fit(*summer_on, rate_first=0.26, rate_last=0.30),
            "winter_on_peak": _fit(*winter_on, rate_first=0.25, rate_last=0.30),
            "winter_off_peak": _fit(7.0, 1.0, 14.0, rate_first=winter_off_rates[0],
                                    rate_last=winter_off_rates[1]),
            "summer_off_peak": {"escalation_pct_yr": None,
                                "verdict": "not determined -- fit undefined"},
            "summer_super_off_peak": _fit(*summer_sop),
            "winter_super_off_peak": _fit(*winter_sop),
        },
        "delivery_spread": {"summer": spread(10.0, 1.5, 20.0),
                            "winter": spread(9.0, -1.5, 22.0)},
    }


def _note_must_fail_closed(tou_spread, expected_fragment):
    try:
        note = up.escalation_two_sided_evidence_note(tou_spread)
    except SystemExit as e:
        assert expected_fragment in str(e), (
            f"failed closed, but not for the stated reason "
            f"({expected_fragment!r}): {e}")
        return
    raise AssertionError(
        f"expected SystemExit ({expected_fragment!r}); a note was published "
        f"instead: {note!r}")


@case
def case_escalation_note_both_on_peak_intervals_exclude_zero():
    note = up.escalation_two_sided_evidence_note(_tou_spread_like())
    assert ("the on-peak delivery trend is positive with a 95% interval that "
            "excludes zero in both seasons (summer 6.00%/yr, [2.00, 10.00]; "
            "winter 8.00%/yr, [3.00, 13.00])") in note, note
    assert "on-peak interval includes zero" not in note, note
    assert "on-peak delivery trend's 95% interval includes zero" not in note, note
    # the charging leg and the spread verdict, from the same hand-built input
    assert ("the super-off-peak point estimates are -20.00%/yr in summer and "
            "-22.00%/yr in winter, and each 95% interval includes zero: "
            "[-60.00, 60.00] and [-50.00, 21.00]") in note, note
    assert "'not determined' in BOTH seasons" in note, note
    assert ("winter on-peak and winter off-peak delivery rates carry the same "
            "first ($0.25000/kWh) and last ($0.30000/kWh) rate") in note, note
    # the decision and its labels survive every state
    assert "DECISION: the 0% floor is kept" in note and "INHERITED" in note, note
    return "both on-peak intervals above zero -> the note says so for both seasons, with each figure"


@case
def case_escalation_note_one_season_on_peak_interval_includes_zero():
    winter_in = up.escalation_two_sided_evidence_note(
        _tou_spread_like(winter_on=(5.0, -1.0, 11.0)))
    assert ("the on-peak delivery trend is positive with a 95% interval that "
            "excludes zero in summer only (summer 6.00%/yr, [2.00, 10.00]); "
            "the winter on-peak interval includes zero "
            "(winter 5.00%/yr, [-1.00, 11.00])") in winter_in, winter_in
    assert "excludes zero in both seasons" not in winter_in, winter_in
    summer_in = up.escalation_two_sided_evidence_note(
        _tou_spread_like(summer_on=(4.0, -0.5, 9.0)))
    assert ("the on-peak delivery trend is positive with a 95% interval that "
            "excludes zero in winter only (winter 8.00%/yr, [3.00, 13.00]); "
            "the summer on-peak interval includes zero "
            "(summer 4.00%/yr, [-0.50, 9.00])") in summer_in, summer_in
    assert "excludes zero in both seasons" not in summer_in, summer_in
    # a bound exactly at zero is not an interval that excludes zero
    at_zero = up.escalation_two_sided_evidence_note(
        _tou_spread_like(winter_on=(5.0, 0.0, 11.0)))
    assert ("the winter on-peak interval includes zero "
            "(winter 5.00%/yr, [0.00, 11.00])") in at_zero, at_zero
    for note in (winter_in, summer_in, at_zero):
        assert "DECISION: the 0% floor is kept" in note and "INHERITED" in note, note
        assert "unresolved in both seasons" in note, note
    return "one on-peak interval including zero -> named for that season only, in either season"


@case
def case_escalation_note_both_on_peak_intervals_include_zero():
    note = up.escalation_two_sided_evidence_note(
        _tou_spread_like(summer_on=(4.0, -0.5, 9.0), winter_on=(5.0, -1.0, 11.0)))
    assert ("the on-peak delivery trend's 95% interval includes zero in both "
            "seasons (summer 4.00%/yr, [-0.50, 9.00]; "
            "winter 5.00%/yr, [-1.00, 11.00])") in note, note
    assert "excludes zero" not in note, note
    assert "DECISION: the 0% floor is kept" in note and "INHERITED" in note, note
    return "both on-peak intervals including zero -> no positive-trend claim is published"


@case
def case_escalation_note_fails_closed_on_states_it_cannot_describe():
    # a falling on-peak rate
    _note_must_fail_closed(
        _tou_spread_like(winter_on=(-6.0, -11.0, -1.0)),
        "wholly below zero in winter")
    try:
        up._on_peak_trend_sentence(
            _tou_spread_like(winter_on=(-6.0, -11.0, -1.0))["delivery_cell_escalation"])
    except SystemExit as e:
        assert "wholly below zero in winter" in str(e), e
    else:
        raise AssertionError("a falling on-peak rate got an on-peak sentence")
    # a resolved charging leg, in either direction
    _note_must_fail_closed(_tou_spread_like(summer_sop=(-20.0, -30.0, -10.0)),
                           "summer super-off-peak delivery trend is resolved")
    _note_must_fail_closed(_tou_spread_like(winter_sop=(15.0, 5.0, 25.0)),
                           "winter super-off-peak delivery trend is resolved")
    # a resolved spread trend, in either place the artifact states the verdict
    resolved = _tou_spread_like()
    resolved["delivery_spread"]["winter"]["verdict"] = "measured"
    _note_must_fail_closed(resolved, "delivery_spread.winter.verdict")
    resolved = _tou_spread_like()
    resolved["battery"]["per_period"]["summer"]["verdict"] = "measured"
    _note_must_fail_closed(resolved, "battery.per_period.summer.verdict")
    # an on-peak cell with no fit
    unfitted = _tou_spread_like()
    unfitted["delivery_cell_escalation"]["summer_on_peak"] = {
        "escalation_pct_yr": None, "verdict": "not determined -- fit undefined"}
    _note_must_fail_closed(unfitted, "delivery_cell_escalation.summer_on_peak")
    # a spread-level interval wholly below zero, or a third cell with one
    falling = _tou_spread_like()
    falling["delivery_spread"]["summer"]["post_break"]["escalation_ci95_pct_yr"] = [-9.0, -2.0]
    _note_must_fail_closed(falling, "delivery_spread.summer.post_break")
    falling = _tou_spread_like()
    falling["delivery_cell_escalation"]["winter_off_peak"] = _fit(
        -7.0, -14.0, -1.0, rate_first=0.25, rate_last=0.30)
    _note_must_fail_closed(falling, "delivery_cell_escalation.winter_off_peak")
    # the short basis string fails closed on the same verdict
    resolved = _tou_spread_like()
    resolved["battery"]["per_period"]["winter"]["verdict"] = "measured"
    try:
        up.escalation_basis_text(resolved)
    except SystemExit as e:
        assert "battery.per_period.winter.verdict" in str(e), e
    else:
        raise AssertionError("escalation_basis_text published 'not determined' "
                             "for a resolved spread trend")
    return "a falling on-peak rate, a resolved charging leg, a resolved spread, an unfitted on-peak cell and a wholly-negative interval each abort the run"


@case
def case_escalation_note_level_example_and_ladder_follow_the_input():
    # winter on-peak and off-peak on different rate paths -> no example quoted
    note = up.escalation_two_sided_evidence_note(
        _tou_spread_like(winter_off_rates=(0.20, 0.30)))
    assert "carry the same" not in note and "$0.2" not in note, note
    assert ("a price level that rises in each period can leave the spread "
            "between periods flat") in note, note
    # same path but falling -> not "rising together"
    falling = _tou_spread_like(winter_off_rates=(0.25, 0.20))
    falling["delivery_cell_escalation"]["winter_on_peak"]["rate_last"] = 0.20
    assert "carry the same" not in up.escalation_two_sided_evidence_note(falling)
    # the ladder percentages are the input's own keys, in numeric order
    assert "bounding range (3/5/8/12%)" in up.escalation_basis_text(_tou_spread_like())
    other = _tou_spread_like()
    other["battery"]["uniform_ladder"] = {"10%": {}, "2%": {}, "4.5%": {}}
    assert "bounding range (2/4.5/10%)" in up.escalation_basis_text(other)
    return "the winter level example is quoted only while both cells share a rising rate path; the ladder text is the input's own keys"


@case
def case_committed_escalation_text_is_what_the_committed_tou_spread_derives():
    """Public-data sync guard: the two published strings are exactly what the
    builders derive from the committed data/tou_spread.json, so a
    regenerated tou_spread.json cannot leave a stale sentence in
    data/uncertainty_results.json."""
    tou_spread = _committed("tou_spread.json")
    result = _committed("uncertainty_results.json")
    assert (result["escalation_two_sided_evidence_note"]
            == up.escalation_two_sided_evidence_note(tou_spread)), (
        "data/uncertainty_results.json's escalation_two_sided_evidence_note "
        "is stale against data/tou_spread.json -- regenerate it")
    assert (result["inputs"]["escalation"]["evidential_basis"]
            == up.escalation_basis_text(tou_spread)), (
        "data/uncertainty_results.json's inputs.escalation.evidential_basis "
        "is stale against data/tou_spread.json -- regenerate it")
    return "the committed escalation note and basis equal what the committed tou_spread.json derives"


@case
def case_production_spread_stats_from_committed_csv():
    """AC1's production-measurement-spread input: sanity-check the empirical
    stats computed from the real, committed three-way validation CSV (no
    private archive needed -- this file is public data/)."""
    stats = up.production_spread_stats()
    assert stats["days"] == 365, f"expected 365 days, got {stats['days']}"
    assert 0.0 < stats["prod_sigma_used"] < 0.10, (
        f"production sigma {stats['prod_sigma_used']} outside a sane 0-10% band")
    assert stats["prod_sigma_used"] == abs(stats["annual_rel_diff"]), (
        "prod_sigma_used must be the ANNUAL relative gap, per the documented "
        "rationale, not the larger daily std")
    # issue #321 finding 12: one annual difference between two series whose
    # independence is not established is an ASSUMED sensitivity. The artifact
    # must say so and must not call the two series independent sensors.
    assert stats["prod_sigma_status"].startswith("assumed sensitivity"), stats
    assert stats["source_independence"] == "not determined", stats
    rationale = stats["prod_sigma_rationale"].lower()
    assert "assumed" in rationale and "not determined" in rationale, rationale
    assert "arithmetic check, not an independent sensor" in rationale, rationale
    for claim in ("two independent", "meter-to-meter", "evidence of"):
        assert claim not in rationale, (
            f"prod_sigma_rationale asserts {claim!r}; the production study "
            "does not establish it")
    return f"production spread stats from the real CSV: sigma={stats['prod_sigma_used']:.4f}"


@case
def case_full_monte_carlo_is_deterministic_given_seed():
    """Byte-identical regeneration (AC8) depends on the RNG stream being
    fully determined by the seed and nothing else -- checked directly here on
    synthetic calibration inputs (no archive needed)."""
    kwargs = dict(pre=2329.0, mid=2238.0,
                  rte_slope_mid=0.5, rte_slope_pre=0.5,
                  soil_slope_loss_mid=-1.0, soil_slope_loss_pre=-1.0,
                  soil_slope_surplus_mid=-1.2, soil_slope_surplus_pre=-1.2,
                  lossA=0.013, lossB=0.066, prod_sigma=0.02, N=500, seed=99)
    r1 = up.full_monte_carlo(**kwargs)
    r2 = up.full_monte_carlo(**kwargs)
    assert r1 == r2, "two full_monte_carlo() calls with the same seed must match exactly"
    return "full_monte_carlo is deterministic given a fixed seed"


@case
def case_full_monte_carlo_reports_required_probabilities_and_npv_shape():
    """AC3 (warranty/15yr/never probabilities) and AC4 (NPV at two discount
    rates) as a structural contract, on synthetic calibration inputs."""
    r = up.full_monte_carlo(pre=2329.0, mid=2238.0,
                            rte_slope_mid=0.5, rte_slope_pre=0.5,
                            soil_slope_loss_mid=-1.0, soil_slope_loss_pre=-1.0,
                            soil_slope_surplus_mid=-1.2, soil_slope_surplus_pre=-1.2,
                            lossA=0.013, lossB=0.066, prod_sigma=0.02, N=500, seed=7)
    for k in ("prob_within_warranty_10yr", "prob_within_15yr", "prob_never_within_25yr"):
        assert k in r, f"missing required probability field {k!r}"
        assert 0.0 <= r[k] <= 1.0, f"{k}={r[k]} not a probability"
    assert r["prob_within_warranty_10yr"] <= r["prob_within_15yr"], (
        "P(within 10yr) must not exceed P(within 15yr)")
    assert set(r["npv"].keys()) == {f"{int(dr*100)}pct" for dr in up.DISC_RATES}, (
        f"expected NPV at exactly {up.DISC_RATES}, got {list(r['npv'])}")
    for dr_key, block in r["npv"].items():
        for horizon_key in ("10yr", "15yr"):
            assert set(block[horizon_key]) == {"median", "p10", "p90"}, (
                f"npv[{dr_key}][{horizon_key}] missing median/p10/p90")
    return "full_monte_carlo reports the three required probabilities and NPV at two discount rates"


@case
def case_tornado_reconciles_against_extended_results_tornado_battery():
    """AC6: reconcile against data/extended_results.json's own tornado_battery
    ranking (a real, committed artifact -- no private archive needed)."""
    old_tb = _committed("extended_results.json")["tornado_battery"]
    tor = up.tornado(pre=2329.0, mid=2238.0,
                     rte_slope_mid=0.5, rte_slope_pre=0.5,
                     soil_slope_loss_mid=-1.0, soil_slope_loss_pre=-1.0,
                     soil_slope_surplus_mid=-1.2, soil_slope_surplus_pre=-1.2,
                     lossA=0.013, lossB=0.066, prod_sigma=0.02)
    rec = up.reconcile_tornado(tor, old_tb)
    assert rec["old_ranked_by_swing"] == old_tb["ranked_by_swing"]
    assert rec["new_ranked_by_swing"] == tor["ranked_by_swing"]
    assert len(rec["notes"]) >= 4, "reconciliation must discuss more than one lever"
    joined = " ".join(rec["notes"])
    assert "dispatch_policy" in joined, "must explain the excluded dispatch_policy lever"
    assert "install_cost" in joined, "must reconcile the one directly-shared lever"
    return "tornado reconciliation cites the old ranking and explains every divergence"


@case
def case_tornado_levers_cover_all_seven_ac1_inputs():
    tor = up.tornado(pre=2329.0, mid=2238.0,
                     rte_slope_mid=0.5, rte_slope_pre=0.5,
                     soil_slope_loss_mid=-1.0, soil_slope_loss_pre=-1.0,
                     soil_slope_surplus_mid=-1.2, soil_slope_surplus_pre=-1.2,
                     lossA=0.013, lossB=0.066, prod_sigma=0.02)
    expected = {"install_cost", "escalation", "degradation", "ev_persistence",
                "soiling", "round_trip_efficiency", "production_measurement_spread"}
    assert set(tor["levers"]) == expected, (
        f"tornado levers {set(tor['levers'])} != the seven AC1 inputs {expected}")
    for name, lever in tor["levers"].items():
        assert lever["swing_yr"] >= 0, f"{name}: negative swing"
    return "the tornado sweeps exactly the seven AC1-required inputs"


@case
def case_legacy_reproduction_matches_committed_deep_results_exactly():
    """AC5, the load-bearing test: restrict the new model's RNG stream to
    EXACTLY the old three inputs (no others drawn at all) and check it
    reproduces data/deep_results.json's committed monte_carlo block to
    float-equality, not merely 'close'. Uses only committed, public
    artifacts -- no private archive needed.

    Tolerance: 1e-9 (== bit-for-bit up to double-precision arithmetic order).
    This is appropriate, not brittle, for stochastic Monte Carlo output
    regenerated by a DIFFERENT but ALGORITHMICALLY IDENTICAL code path with a
    FIXED seed: a fixed-seed numpy.random.default_rng draws the exact same
    float64 stream every time on the same numpy version, and the arithmetic
    performed on that stream here is line-for-line identical to
    deep_analyses.py's own loop, so anything above float noise indicates a
    real algorithmic or base-input drift, not sampling variance.
    """
    old_deep = _committed("deep_results.json")
    old_mc = old_deep["monte_carlo"]
    dispatch = _committed("battery_dispatch_policies.json")
    base_save = float(dispatch["post_behavior"]["mid"]["battery_marginal"])
    legacy = up.legacy_reproduction(base_save, seed=42, N=5000)
    for k in old_mc:
        assert abs(legacy[k] - old_mc[k]) < EPS, (
            f"{k}: new={legacy[k]} old={old_mc[k]} -- legacy_reproduction() "
            "has drifted from deep_analyses.py's own monte_carlo block")
    return ("legacy_reproduction(), fed the committed post_behavior.mid."
            "battery_marginal, reproduces every field of data/deep_results."
            "json's monte_carlo block exactly")


@case
def case_legacy_reproduction_npv_is_the_median_of_per_draw_net_value():
    """issue #321 finding 9: legacy_reproduction()'s npv10_at_4pct_median is
    the median of each draw's OWN ten-year net value, not median(discounted
    saving) - median(price) -- the form it shared with deep_analyses.py, so
    the exact-match case above agreed with a wrong figure for as long as both
    carried it.

    The expectation is rebuilt per draw from npv_of(), whose arithmetic
    case_npv_of_matches_hand_computation pins by hand, over the same three
    seeded arrays. 25 draws rather than 5,000: on a small sample the two
    forms sit far apart, and the case asserts they DO differ here, so it
    cannot pass on a sample where the distinction is invisible. The
    statistic's own hand-calculated fixture is in test_deep_analyses.py
    (the generator this function must reproduce)."""
    base, seed, n = 2000.0, 7, 25
    rng = np.random.default_rng(seed)
    esc = rng.uniform(0.00, 0.10, n)
    fade = rng.uniform(0.005, 0.025, n)
    price = rng.uniform(12500, 17000, n)
    net = np.array([up.npv_of(base, esc[i], fade[i], price[i], disc=0.04, horizon=10)
                    for i in range(n)])
    per_draw = round(float(np.median(net)))
    retired = round(float(np.median(net + price) - np.median(price)))
    assert abs(per_draw - retired) >= 50, (
        f"fixture cannot tell the two forms apart ({per_draw} vs {retired})")
    got = up.legacy_reproduction(base, seed=seed, N=n)["npv10_at_4pct_median"]
    assert got == per_draw, (
        f"legacy_reproduction() NPV {got} is not the median of per-draw net "
        f"value {per_draw} (median saving minus median price is {retired})")
    return (f"legacy_reproduction()'s NPV is the median of per-draw net value "
            f"(${per_draw:,} on 25 seeded draws; median saving minus median "
            f"price gives ${retired:,})")


@case
def case_full_monte_carlo_rejects_a_non_positive_saving_draw():
    """A defensive fail-closed check: if a caller's calibration inputs are so
    extreme that a draw's year-1 saving would be non-positive, the model must
    refuse to publish a payback computed against it rather than silently
    emitting an infinite or nonsensical payback."""
    try:
        up.full_monte_carlo(pre=2329.0, mid=2238.0,
                            rte_slope_mid=-1000.0, rte_slope_pre=-1000.0,
                            soil_slope_loss_mid=-1000.0, soil_slope_loss_pre=-1000.0,
                            soil_slope_surplus_mid=-1000.0, soil_slope_surplus_pre=-1000.0,
                            lossA=0.013, lossB=0.066, prod_sigma=0.02, N=50, seed=1)
    except SystemExit as e:
        assert "non-positive" in str(e)
        return "an absurd calibration slope that drives savings negative is caught, not silently published"
    raise AssertionError("a non-positive year-1 saving draw was not caught")


@case
def case_production_spread_and_soiling_get_consistent_generation_sensitivity():
    """Adversarial review pass 2, finding 2: production-measurement uncertainty
    and soiling are both uncertainty about the same physical quantity (true
    generation level), so an x-fraction generation shortfall from either
    source must move save1_of() by the identical amount -- a prod_noise of
    (1-x) must equal a soiling loss of x, and a prod_noise of (1+x) must equal
    a loss of -x. This is a regression test against re-introducing the
    original bug (prod_noise multiplied 1:1 into the dollar saving,
    overstating this lever's impact relative to soiling's calibrated
    sensitivity by roughly 1/soil_slope).

    Issue #89 update: the model is now genuinely PIECEWISE (soil_slope_loss
    != soil_slope_surplus by physical design), so this test's original
    all-one-slope symmetry assumption no longer holds AS STATED -- the
    intent it actually needs to keep verifying is that soiling and
    prod_noise share the SAME routing mechanism (an x-fraction shortfall
    from either source hits soil_slope_loss; an x-fraction surplus from
    either source hits soil_slope_surplus), not that both directions use
    the identical NUMBER. Uses deliberately DIFFERENT soil_slope_loss/
    soil_slope_surplus values below so a bug that silently collapsed the
    two back into one slope, or that routed by the wrong sign, would be
    caught, not hidden by both slopes happening to match."""
    pre, mid, rte_slope = 2329.0, 2238.0, 0.55
    soil_slope_loss, soil_slope_surplus = 0.057, 0.091   # deliberately different
    # c=1.0 throughout this test (only the mid-side factor is exercised), so
    # rte_slope_pre/soil_slope_*_pre are set equal to their mid counterparts
    # -- this test is about loss/surplus routing, not mid/pre blending
    # (issue #107's own dedicated case covers that).
    rte_slope_mid = rte_slope_pre = rte_slope
    soil_slope_loss_mid = soil_slope_loss_pre = soil_slope_loss
    soil_slope_surplus_mid = soil_slope_surplus_pre = soil_slope_surplus
    for x in (0.0, 0.02, 0.0568, 0.10):
        via_soiling = up.save1_of(c=1.0, rte=0.90, loss=x, prod_noise=1.0,
                                  pre=pre, mid=mid,
                                  rte_slope_mid=rte_slope_mid, rte_slope_pre=rte_slope_pre,
                                  soil_slope_loss_mid=soil_slope_loss_mid,
                                  soil_slope_loss_pre=soil_slope_loss_pre,
                                  soil_slope_surplus_mid=soil_slope_surplus_mid,
                                  soil_slope_surplus_pre=soil_slope_surplus_pre)
        via_prod_shortfall = up.save1_of(c=1.0, rte=0.90, loss=0.0, prod_noise=1 - x,
                                         pre=pre, mid=mid,
                                         rte_slope_mid=rte_slope_mid, rte_slope_pre=rte_slope_pre,
                                         soil_slope_loss_mid=soil_slope_loss_mid,
                                         soil_slope_loss_pre=soil_slope_loss_pre,
                                         soil_slope_surplus_mid=soil_slope_surplus_mid,
                                         soil_slope_surplus_pre=soil_slope_surplus_pre)
        via_prod_surplus = up.save1_of(c=1.0, rte=0.90, loss=0.0, prod_noise=1 + x,
                                       pre=pre, mid=mid,
                                       rte_slope_mid=rte_slope_mid, rte_slope_pre=rte_slope_pre,
                                       soil_slope_loss_mid=soil_slope_loss_mid,
                                       soil_slope_loss_pre=soil_slope_loss_pre,
                                       soil_slope_surplus_mid=soil_slope_surplus_mid,
                                       soil_slope_surplus_pre=soil_slope_surplus_pre)
        assert abs(via_soiling - via_prod_shortfall) < 1e-9, (
            f"x={x}: soiling loss and an equal-fraction prod_noise shortfall "
            f"must produce the identical save1 ({via_soiling} vs {via_prod_shortfall}) "
            "-- both are loss-like (>= 0) inputs and must route to soil_slope_loss")
        via_soiling_negative = up.save1_of(c=1.0, rte=0.90, loss=-x, prod_noise=1.0,
                                           pre=pre, mid=mid,
                                           rte_slope_mid=rte_slope_mid, rte_slope_pre=rte_slope_pre,
                                           soil_slope_loss_mid=soil_slope_loss_mid,
                                           soil_slope_loss_pre=soil_slope_loss_pre,
                                           soil_slope_surplus_mid=soil_slope_surplus_mid,
                                           soil_slope_surplus_pre=soil_slope_surplus_pre)
        assert abs(via_soiling_negative - via_prod_surplus) < 1e-9, (
            f"x={x}: a negative loss (generation surplus) and an equal-fraction "
            f"prod_noise surplus must produce the identical save1 "
            f"({via_soiling_negative} vs {via_prod_surplus}) -- both are "
            "surplus-like (< 0) inputs and must route to soil_slope_surplus")
        if x > 0:
            # issue #89's whole point: with genuinely different loss/surplus
            # slopes, the loss-side and surplus-side results must actually
            # DIFFER -- a regression test against silently routing both
            # directions through the same slope again.
            assert via_soiling != via_soiling_negative, (
                f"x={x}: loss-side and surplus-side save1 must differ when "
                "soil_slope_loss != soil_slope_surplus, got identical "
                f"{via_soiling} for both -- the piecewise routing isn't "
                "actually piecewise")
    return ("soiling and production-measurement uncertainty share one "
           "calibrated routing mechanism, but now correctly apply GENUINELY "
           "different loss-side/surplus-side slopes (issue #89)")


@case
def case_save1_of_piecewise_routing_is_correct_on_vectorized_mixed_sign_arrays():
    """Round 3 adversarial review, issue #89: every existing correctness
    check above calls save1_of() with SCALAR loss/prod_noise. The actual
    production hot path (full_monte_carlo(), 5000 draws) calls it with
    numpy ARRAYS carrying a mix of loss-like and surplus-like values in the
    SAME vectorized call -- np.where()'s array-broadcasting behavior is not
    exercised by any scalar-only test. Builds a real mixed-sign array (loss
    values and prod_noise-derived x both spanning positive and negative)
    and checks the vectorized result against an elementwise scalar
    recomputation, not just that it runs without crashing."""
    pre, mid, rte_slope = 2329.0, 2238.0, 0.55
    soil_slope_loss, soil_slope_surplus = 0.057, 0.091   # deliberately different
    # c=1.0 throughout (see array below), so only the mid-side factor is
    # exercised -- rte_slope_pre/soil_slope_*_pre set equal to mid, matching
    # this test's own routing-not-blending purpose.
    rte_slope_mid = rte_slope_pre = rte_slope
    soil_slope_loss_mid = soil_slope_loss_pre = soil_slope_loss
    soil_slope_surplus_mid = soil_slope_surplus_pre = soil_slope_surplus
    rng = np.random.default_rng(0)
    N = 5000
    loss = rng.uniform(-0.10, 0.10, N)          # mixed sign, like a real draw
    prod_noise = rng.normal(1.0, 0.05, N)        # mixed sign via (1 - prod_noise)
    c = np.full(N, 1.0)
    rte = np.full(N, 0.90)

    vectorized = up.save1_of(c, rte, loss, prod_noise, pre, mid,
                             rte_slope_mid, rte_slope_pre,
                             soil_slope_loss_mid, soil_slope_loss_pre,
                             soil_slope_surplus_mid, soil_slope_surplus_pre)
    assert loss.min() < 0 < loss.max(), "fixture must span both signs of loss"
    assert (1 - prod_noise).min() < 0 < (1 - prod_noise).max(), (
        "fixture must span both signs of (1 - prod_noise)")

    scalar_recompute = np.array([
        up.save1_of(1.0, 0.90, float(loss[i]), float(prod_noise[i]), pre, mid,
                   rte_slope_mid, rte_slope_pre,
                   soil_slope_loss_mid, soil_slope_loss_pre,
                   soil_slope_surplus_mid, soil_slope_surplus_pre)
        for i in range(N)
    ])
    assert np.allclose(vectorized, scalar_recompute, atol=1e-9), (
        f"vectorized save1_of() disagrees with an elementwise scalar "
        f"recomputation -- max abs diff "
        f"{np.max(np.abs(vectorized - scalar_recompute))}")

    # And confirm the piecewise routing is REALLY happening inside the
    # vectorized call, not just that it happens to agree with itself: at
    # least some draws must differ from what the LOSS-side-only slope
    # would have produced (the pre-#89 bug's exact shape).
    all_loss_slope = up.save1_of(c, rte, loss, prod_noise, pre, mid,
                                 rte_slope_mid, rte_slope_pre,
                                 soil_slope_loss_mid, soil_slope_loss_pre,
                                 soil_slope_loss_mid, soil_slope_loss_pre)
    assert not np.allclose(vectorized, all_loss_slope), (
        "the vectorized result is indistinguishable from applying the "
        "loss-side slope to everything -- piecewise routing isn't actually "
        "differentiating surplus-like draws within the array")
    return ("save1_of()'s vectorized np.where piecewise routing matches an "
           "elementwise scalar recomputation on a 5000-element mixed-sign "
           "array, and is verifiably distinct from a single-slope fallback")


@case
def case_save1_of_combines_loss_and_prod_noise_before_selecting_a_slope_side():
    """Issue #89: loss and prod_noise both perturb the
    SAME physical quantity (true generation relative to nominal). A first
    draft applied them as two INDEPENDENT multiplicative factors, each
    separately selecting its own slope side by its own sign -- exact while
    both sides shared one slope (pre-#89), but with genuinely different
    loss/surplus slopes that introduces a first-order spurious bias
    whenever the two draws partially offset. This is the gap that let the
    bug through: every OTHER test above holds one of loss/prod_noise at
    its neutral value (0 or 1.0) while varying the other, so combined_x
    trivially degenerates to the single active driver and can't expose a
    combination bug -- this case is the one that actually varies BOTH
    simultaneously and checks the exact combined formula by hand."""
    pre, mid, rte_slope = 2329.0, 2238.0, 0.55
    soil_slope_loss, soil_slope_surplus = 0.057, 0.091   # deliberately different
    # c=1.0 throughout (see hand_computed's own base_marginal = mid), so
    # only the mid-side factor is exercised.
    rte_slope_mid = rte_slope_pre = rte_slope
    soil_slope_loss_mid = soil_slope_loss_pre = soil_slope_loss
    soil_slope_surplus_mid = soil_slope_surplus_pre = soil_slope_surplus

    def hand_computed(loss, prod_noise):
        base_marginal = mid   # c=1.0
        x = 1 - prod_noise
        combined_x = loss + x - loss * x   # exact, not a first-order approx
        slope = soil_slope_loss if combined_x >= 0 else soil_slope_surplus
        return base_marginal * (1 + slope * combined_x)

    # A near-canceling pair (a constructed example, scaled to a
    # realistic magnitude): a soiling loss and an opposing production
    # surplus of comparable size should net close to the UNPERTURBED
    # marginal, not show the spurious ~0.5-0.7% deviation the old two-
    # independent-factors design produced at this exact shape.
    loss, prod_noise = 0.03, 1 / (1 - 0.03)
    got = up.save1_of(1.0, up.RTE_NOM, loss, prod_noise, pre, mid,
                      rte_slope_mid, rte_slope_pre,
                      soil_slope_loss_mid, soil_slope_loss_pre,
                      soil_slope_surplus_mid, soil_slope_surplus_pre)
    want = hand_computed(loss, prod_noise)
    assert abs(got - want) < 1e-9, (
        f"save1_of()'s combined result ({got}) disagrees with the hand-"
        f"computed exact combination ({want}) for a near-canceling "
        f"loss/prod_noise pair")
    deviation_from_unperturbed = abs(got - mid) / mid
    assert deviation_from_unperturbed < 0.002, (
        f"a near-canceling loss/prod_noise pair should net close to the "
        f"unperturbed marginal, not the ~0.5-0.7% spurious deviation the "
        f"pre-fix two-independent-factors design produced -- got "
        f"{deviation_from_unperturbed:.4%}")

    # A second, non-canceling pair (both loss-like) to confirm the
    # combination isn't just coincidentally right at x=0.
    loss2, prod_noise2 = 0.02, 1.01   # x2 = -0.01, both loss-like once combined
    got2 = up.save1_of(1.0, up.RTE_NOM, loss2, prod_noise2, pre, mid,
                       rte_slope_mid, rte_slope_pre,
                       soil_slope_loss_mid, soil_slope_loss_pre,
                       soil_slope_surplus_mid, soil_slope_surplus_pre)
    want2 = hand_computed(loss2, prod_noise2)
    assert abs(got2 - want2) < 1e-9, (
        f"save1_of()'s combined result ({got2}) disagrees with the hand-"
        f"computed exact combination ({want2}) for a non-canceling pair")
    return ("save1_of() combines loss and prod_noise into one exact "
           "shortfall variable before selecting a slope side, matching a "
           "hand-computed reference and eliminating the near-canceling-"
           "pair bias two independent factors produced")


@case
def case_scale_production_reproduces_measured_flows_exactly_at_gen_scale_1():
    """issue #60: the identity scale_production() depends on for byte-
    identity at nominal (gen_scale=1.0) -- loss=0, so new_export=gen0 and
    import_delta=0 for EVERY interval, checked on a synthetic array that
    DELIBERATELY includes an interval with SIMULTANEOUS nonzero import AND
    export (index 3 below), a real ~6% case in this household's own
    measured data (2206 of 35040 intervals), not just a theoretical edge
    case this test shouldn't skip covering -- the new formula does not
    even need to treat that case specially (see scale_production()'s own
    docstring), which this proves rather than assumes."""
    gen0 = np.array([0.0, 0.0, 3.0, 0.5])   # index 3: simultaneous-flow interval
    P = np.array([1.0, 1.0, 3.0, 2.0])      # arbitrary gross production
    import_delta, new_export = up.scale_production(P, gen0, 1.0)
    assert np.allclose(import_delta, 0.0), import_delta
    assert np.allclose(new_export, gen0), (new_export, gen0)
    return "scale_production reproduces measured export exactly at gen_scale=1.0, including a simultaneous-flow interval"


@case
def case_scale_production_reallocates_a_loss_against_export_before_import():
    """issue #60 AC2: a production LOSS must first eat into EXPORT, and
    only start increasing IMPORT once export hits zero -- not scale export
    proportionally while import stays frozen (the original bug), and NOT
    decrease import under a loss either (issue #60: an
    earlier fix attempt let import shrink on a net-exporting overlap
    interval whenever export alone had margin to absorb the loss --
    physically backwards, since a production loss can only leave import
    the same or make it worse). Single synthetic interval: production P=5,
    nominal export=3. At gen_scale=0.8, loss=1 -> export drops to 2,
    import untouched (small loss, absorbed entirely by export). At
    gen_scale=0.2, loss=4 -> export must hit exactly 0 and the 1 kWh
    excess must spill into import."""
    P = np.array([5.0])
    gen0 = np.array([3.0])
    _, gen_at_1 = up.scale_production(P, gen0, 1.0)
    assert gen_at_1[0] == 3.0
    delta_08, gen_08 = up.scale_production(P, gen0, 0.8)
    assert gen_08[0] == 2.0 and delta_08[0] == 0.0, (
        "a small loss must be absorbed entirely by export, not spill into import yet")
    delta_02, gen_02 = up.scale_production(P, gen0, 0.2)
    assert gen_02[0] == 0.0 and delta_02[0] == 1.0, (
        "once the loss exceeds export, export must hit exactly 0 and the "
        "excess must spill into import")
    return "scale_production reallocates a loss against export first, spilling into import only once export is exhausted"


@case
def case_scale_production_never_decreases_import_under_a_loss():
    """issue #60: a production LOSS must never
    DECREASE import -- less production available can only require the
    same or MORE grid draw to meet a fixed load, never less. An earlier
    fix attempt (scaling a "simultaneous flow" component down with
    gen_scale) violated this on a net-EXPORTING interval with enough
    export margin to fully absorb the loss: a concrete example
    -- P=5, imp0=1, gen0=4, gen_scale=0.8 -- should reduce export from 4
    to 3 while leaving import at 1 exactly (the loss, 1 kWh, is smaller
    than gen0, 4 kWh, so it's fully absorbed by export alone); the earlier
    formula instead produced export=2.8, import=0.8 -- import going DOWN
    because of a production LOSS, which is not physically possible."""
    P = np.array([5.0])
    gen0 = np.array([4.0])
    imp0 = np.array([1.0])
    import_delta, new_export = up.scale_production(P, gen0, 0.8)
    assert new_export[0] == 3.0, new_export
    assert import_delta[0] == 0.0, (
        f"import must stay exactly at its baseline when export alone "
        f"absorbs the whole loss, got a delta of {import_delta[0]} "
        f"(new import would be {imp0[0] + import_delta[0]}, not {imp0[0]})")
    return "scale_production never decreases import under a production loss, matching the worked example"


@case
def case_scale_production_reallocates_a_surplus_against_import_before_export():
    """issue #89: gen_scale > 1.0 (a production SURPLUS) is now modeled,
    mirroring case_scale_production_reallocates_a_loss_against_export_
    before_import above -- a surplus first reduces the scenario's own
    IMPORT (self-consumption absorbs it), and only once import is fully
    exhausted does the remainder spill into MORE export -- the mirror
    image of the loss-side rule. Single synthetic interval: production
    P=5, nominal export=3, scenario import=2. At gen_scale=1.2, surplus=1
    -> import drops to 1 (absorbed_by_import=1), export untouched (small
    surplus, fully absorbed by import). At gen_scale=1.6, surplus=3 ->
    import must hit exactly 0 and the 1 kWh excess must spill into export
    (3 -> 4)."""
    P = np.array([5.0])
    gen0 = np.array([3.0])
    imp_base = np.array([2.0])
    delta_1, gen_1 = up.scale_production(P, gen0, 1.0, imp_base=imp_base)
    assert delta_1[0] == 0.0 and gen_1[0] == 3.0
    delta_small, gen_small = up.scale_production(P, gen0, 1.2, imp_base=imp_base)
    assert abs(delta_small[0] - -1.0) < 1e-9 and abs(gen_small[0] - 3.0) < 1e-9, (
        "a small surplus must be absorbed entirely by import, not spill "
        f"into export yet (got delta={delta_small[0]}, export={gen_small[0]})")
    delta_large, gen_large = up.scale_production(P, gen0, 1.6, imp_base=imp_base)
    assert abs(delta_large[0] - -2.0) < 1e-9 and abs(gen_large[0] - 4.0) < 1e-9, (
        "once the surplus exceeds available import, import must hit "
        f"exactly 0 (delta=-imp_base) and the excess must spill into "
        f"export (got delta={delta_large[0]}, export={gen_large[0]})")
    return "scale_production reallocates a surplus against import first, spilling into export only once import is exhausted"


@case
def case_production_is_scaled_on_the_routed_channels_and_the_order_does_not_matter():
    """Three hand-built intervals, each worked both ways on paper. "Routed
    first" is what dispatch_calibration() does: route the shifted load
    through the recorded export, then scale production on that pair. "Scaled
    first" scales the recorded pair, then routes the shifted load through the
    scaled export. Both leave the same import and export. The PAIRED reading
    (shifted load as import beside the recorded export, then scaled) does not.

    A, a loss at a destination. Recorded import 0.2, export 1.0; production
    2.0; the shift adds 0.6; gen_scale 0.75, so 0.5 kWh of production is lost.
      routed first: 0.6 met by export -> import 0.2, export 0.4; the loss
                    takes the 0.4 and 0.1 spills -> import 0.3, export 0.0
      scaled first: the loss takes 0.5 of the export -> import 0.2, export
                    0.5; of the 0.6 added, 0.5 is met -> import 0.3, export 0.0
      paired:       import 0.8, export 1.0; the loss takes 0.5 of the export
                    -> import 0.8, export 0.5

    B, a surplus at a destination. Recorded import 0.5, export 0.3;
    production 2.0; the shift adds 1.0; gen_scale 1.25, a 0.5 kWh surplus.
      routed first: 0.3 met by export -> import 1.2, export 0.0; the surplus
                    takes 0.5 of the import -> import 0.7, export 0.0
      scaled first: the surplus takes the 0.5 of import -> import 0.0,
                    export 0.3; of the 1.0 added, 0.3 is met -> import 0.7,
                    export 0.0
      paired:       import 1.5, export 0.3; the surplus takes 0.5 of the
                    import -> import 1.0, export 0.3

    C, a surplus at a source. Recorded import 1.0, export 0.0; production
    0.8; the shift removes 0.9; gen_scale 1.25, a 0.2 kWh surplus.
      routed first: import 0.1, export 0.0; the surplus takes the 0.1 and
                    0.1 spills -> import 0.0, export 0.1
      scaled first: the surplus takes 0.2 of the import -> import 0.8,
                    export 0.0; removing 0.9 of load takes the 0.8 and the
                    last 0.1 becomes export -> import 0.0, export 0.1"""
    def routed_then_scaled(imp0, exp0, load, P, gen_scale):
        imp, exp, _met = br.physical_channels(np.array([imp0]), np.array([exp0]),
                                              np.array([load]))
        delta, new_exp = up.scale_production(np.array([P]), exp, gen_scale, imp_base=imp)
        return float(max(imp[0] + delta[0], 0.0)), float(new_exp[0])

    def paired_then_scaled(exp0, load, P, gen_scale):
        delta, new_exp = up.scale_production(np.array([P]), np.array([exp0]), gen_scale,
                                             imp_base=np.array([load]))
        return float(max(load + delta[0], 0.0)), float(new_exp[0])

    a = routed_then_scaled(0.2, 1.0, 0.8, 2.0, 0.75)
    assert abs(a[0] - 0.3) < 1e-12 and abs(a[1] - 0.0) < 1e-12, a
    a_paired = paired_then_scaled(1.0, 0.8, 2.0, 0.75)
    assert abs(a_paired[0] - 0.8) < 1e-12 and abs(a_paired[1] - 0.5) < 1e-12, a_paired

    b = routed_then_scaled(0.5, 0.3, 1.5, 2.0, 1.25)
    assert abs(b[0] - 0.7) < 1e-12 and abs(b[1] - 0.0) < 1e-12, b
    b_paired = paired_then_scaled(0.3, 1.5, 2.0, 1.25)
    assert abs(b_paired[0] - 1.0) < 1e-12 and abs(b_paired[1] - 0.3) < 1e-12, b_paired

    c = routed_then_scaled(1.0, 0.0, 0.1, 0.8, 1.25)
    assert abs(c[0] - 0.0) < 1e-12 and abs(c[1] - 0.1) < 1e-12, c

    # the interval net is the same on every reading; only the split differs
    assert abs((a[0] - a[1]) - (a_paired[0] - a_paired[1])) < 1e-12
    assert abs((b[0] - b[1]) - (b_paired[0] - b_paired[1])) < 1e-12
    return ("scaling production after routing the shifted load gives import 0.3 / "
            "export 0.0 for the loss and import 0.7 / export 0.0 for the surplus, "
            "the same as scaling first; the paired reading gives 0.8 / 0.5 and "
            "1.0 / 0.3")


@case
def case_dispatch_calibration_scales_and_dispatches_the_routed_pair():
    """Every post-behavior run in dispatch_calibration() reads BOTH meter
    channels after the free fix. Checked on the real archive by recording the
    (import, export) pair each scale_production() call receives:
      * a call on the recorded import carries the recorded export;
      * a call on the post-fix import carries the post-fix export, which the
        reference routes with its own arithmetic (added = max(load - import,
        0); met = min(added, export));
      * no call carries the shifted LOAD series, and none pairs the post-fix
        import with the recorded export.
    The post-behavior single-pass marginal must also equal the reference's
    routed dispatch and differ from the paired one."""
    _require_archive()
    import battery_dispatch_policies as bp   # lazy: needs private/household.yaml

    def _reference():
        d = br.load()
        imp0 = d.Consumption.values.astype(float)
        gen0 = d.Generation.values.astype(float)
        load, _moved, _scen = bp.free_fix_shift(d, imp0)
        added = np.clip(load - imp0, 0.0, None)
        met = np.minimum(added, gen0)
        out = {"imp0": imp0, "gen0": gen0, "load": load,
               "imp_r": load - met, "exp_r": gen0 - met, "met": float(met.sum())}
        for name, (imp, exp) in (("routed", (out["imp_r"], out["exp_r"])),
                                 ("paired", (load, gen0))):
            i2, e2, _, _ = bp.run_batt(d, imp, exp, up.CAP_KWH, bp.PUBLISHED_POLICY,
                                       charge_kw=bp.CHARGE_KW)
            out[name] = float(bp.billed(d, imp, exp) - bp.billed(d, i2, e2))
        return out

    ref = _in_sandbox(_reference)
    assert ref["met"] > 1.0, (
        "no shifted load meets recorded export on this archive, so the routed "
        "and paired readings are the same series", ref["met"])

    calls = []
    real_scale = up.scale_production

    def spy(P, gen0, gen_scale, imp_base=None):
        calls.append((np.array(gen0, dtype=float), gen_scale,
                      None if imp_base is None else np.array(imp_base, dtype=float)))
        return real_scale(P, gen0, gen_scale, imp_base=imp_base)

    up.scale_production = spy
    try:
        calib = _in_sandbox(up.dispatch_calibration)
    finally:
        up.scale_production = real_scale

    seen = {"recorded": 0, "routed": 0}
    for gen, gen_scale, imp in calls:
        if imp is None:
            # the conservation check on the recorded year passes no import
            assert np.array_equal(gen, ref["gen0"]), "an import-less call left the recorded export"
            continue
        assert not np.array_equal(imp, ref["load"]), (
            "scale_production received the shifted load series as import", gen_scale)
        if np.array_equal(imp, ref["imp0"]):
            assert np.array_equal(gen, ref["gen0"]), gen_scale
            seen["recorded"] += 1
        else:
            assert np.allclose(imp, ref["imp_r"], atol=1e-12), (
                "scale_production received an import that is neither the "
                "recorded one nor the routed post-fix one", gen_scale)
            assert np.allclose(gen, ref["exp_r"], atol=1e-12), (
                "the post-fix import was paired with an export that is not "
                "the routed post-fix export", gen_scale)
            assert not np.array_equal(gen, ref["gen0"]), gen_scale
            seen["routed"] += 1
    # nominal, two RTE points, a loss point and a surplus point on each side
    assert seen == {"recorded": 5, "routed": 5}, seen
    assert abs(calib["mid_nominal_single_pass"] - ref["routed"]) < 1e-6, (
        calib["mid_nominal_single_pass"], ref["routed"], ref["paired"])
    assert abs(ref["routed"] - ref["paired"]) > 1e-3, (
        "the routed and paired marginals agree on this archive, so the "
        "comparison above cannot tell them apart", ref["routed"], ref["paired"])
    assert abs(calib["mid_nominal_single_pass"] - ref["paired"]) > 1e-3
    return (f"{ref['met']:.1f} kWh of shifted charging meets recorded export; all 5 "
            "post-behavior calibration runs scale and dispatch the routed pair, "
            f"and the single-pass marginal (${calib['mid_nominal_single_pass']:.2f}) "
            f"is the routed dispatch, not the paired one (${ref['paired']:.2f})")


@case
def case_scale_production_never_increases_import_under_a_surplus():
    """issue #89, mirroring case_scale_production_never_decreases_import_
    under_a_loss: a production SURPLUS must never INCREASE import -- more
    production available can only require the same or LESS grid draw,
    never more -- and must never drive import negative. Checked across
    random synthetic scenarios (including intervals where the scenario's
    own import is already 0, a net-exporting interval, where the entire
    surplus must spill straight to export with zero import effect), and
    that surplus == (import reduction) + (export increase) exactly, the
    surplus-side mirror of the loss-side energy-conservation identity."""
    rng = np.random.default_rng(0)
    P = rng.uniform(0, 10, 200)
    gen0 = rng.uniform(0, 8, 200)
    imp_base = rng.uniform(0, 5, 200)
    for gen_scale in (1.01, 1.1, 1.5, 2.0):
        import_delta, new_export = up.scale_production(P, gen0, gen_scale, imp_base=imp_base)
        assert np.all(import_delta <= 1e-9), (
            f"gen_scale={gen_scale}: a surplus must never increase import, "
            f"got a positive import_delta up to {import_delta.max()}")
        assert np.all(imp_base + import_delta >= -1e-9), (
            f"gen_scale={gen_scale}: import must never go negative after "
            "the surplus offset")
        surplus = P * (gen_scale - 1.0)
        conserved = -import_delta + (new_export - gen0)
        assert np.allclose(conserved, surplus, atol=1e-9), (
            f"gen_scale={gen_scale}: surplus must equal (import reduction) "
            "+ (export increase) exactly -- energy not conserved")
    return "a production surplus never increases import, never drives it negative, and conserves energy exactly"


@case
def case_scale_production_fails_closed_on_a_surplus_without_imp_base():
    """issue #89: gen_scale > 1.0 needs imp_base (a surplus reduces import
    first, mirroring the loss side's need for gen0), so a caller that
    forgets to pass it must fail closed, not silently mishandle the
    surplus as if it were export-only (the pre-#89 behavior this
    function's SystemExit guard used to apply unconditionally)."""
    P = np.array([5.0])
    gen0 = np.array([3.0])
    try:
        up.scale_production(P, gen0, 1.2)
        raise AssertionError("expected SystemExit for gen_scale > 1.0 without imp_base")
    except SystemExit as e:
        assert "imp_base" in str(e), str(e)
    return "scale_production fails closed on a production surplus with no imp_base supplied"


@case
def case_load_sam_hourly_fails_closed_on_a_wrong_row_count():
    """issue #60: _load_sam_hourly() must refuse a SAM export with the
    wrong number of hourly rows rather than silently misaligning every
    later timestamp against the wrong hour."""
    tmp_dir = tempfile.TemporaryDirectory()
    cwd = os.getcwd()
    os.chdir(tmp_dir.name)
    try:
        with open("samB.csv", "w") as f:
            f.write("kWh\n" + "\n".join(["1.0"] * 100))   # 2025 needs 8760
        with open("samA.csv", "w") as f:
            f.write("kWh\n" + "\n".join(["1.0"] * 8760))
        try:
            up._load_sam_hourly()
            raise AssertionError("expected SystemExit on a wrong SAM row count")
        except SystemExit as e:
            assert "8760" in str(e), str(e)
    finally:
        os.chdir(cwd)
        tmp_dir.cleanup()
    return "_load_sam_hourly fails closed on a wrong row count"


@case
def case_load_sam_hourly_fails_closed_on_a_missing_file():
    """issue #60: _load_sam_hourly() must name the missing file, not raise
    an opaque FileNotFoundError from deep inside open()."""
    tmp_dir = tempfile.TemporaryDirectory()
    cwd = os.getcwd()
    os.chdir(tmp_dir.name)
    try:
        with open("samB.csv", "w") as f:
            f.write("kWh\n" + "\n".join(["1.0"] * 8760))
        # samA.csv deliberately absent
        try:
            up._load_sam_hourly()
            raise AssertionError("expected SystemExit on a missing SAM file")
        except SystemExit as e:
            assert "samA.csv" in str(e), str(e)
    finally:
        os.chdir(cwd)
        tmp_dir.cleanup()
    return "_load_sam_hourly fails closed on a missing SAM file, naming it"


# ---------------------------------------------------------------------------
# (b) archive-gated: exercise the REAL dispatch engine and REAL household
# ---------------------------------------------------------------------------
@case
def case_reconstructed_production_matches_the_validated_meter_derived_total():
    """issue #60: an earlier draft
    assigned the SAM 8760 files' raw hourly value directly to P (gross
    production) -- but those files are whole-home GROSS-LOAD kWh (see
    _load_sam_hourly()'s own docstring, identical to threeway_production_
    validation.py's load_sam_hourly()), not production. That bug claimed
    ~29,866 kWh/yr of PV production against this repo's own VALIDATED
    meter_derived total (data/threeway_production_validation.csv, itself
    gated by a real correlation/ratio check against two independent
    references before publication) of 16,459.2 kWh/yr -- an ~82%
    overstatement the algebraic energy-conservation check alone could never
    catch, since that check only verifies P and D are mutually consistent,
    never that P means the right physical thing. This is the regression
    test for exactly that: reconstruct_gross_production()'s own annual
    total must land close to the independently-validated figure, not just
    be internally self-consistent."""
    _require_archive()
    import pandas as pd

    def _reconstruct():
        d = br.load()
        imp0 = d.Consumption.values.astype(float)
        gen0 = d.Generation.values.astype(float)
        P, D = up.reconstruct_gross_production(d, imp0, gen0)
        return float(P.sum())

    total_kwh = _in_sandbox(_reconstruct)
    validated_total = float(pd.read_csv(DATA / "threeway_production_validation.csv",
                                        index_col=0)["meter_derived"].sum())
    rel_diff = abs(total_kwh - validated_total) / validated_total
    # Generous tolerance: this script's own 365-day window differs from
    # threeway_production_validation.py's stricter 363-day (DST-excluded)
    # window by construction, so a few percent of genuine difference is
    # expected, not a bug -- but an order-of-magnitude miss (the actual
    # bug this test exists to catch) must fail loudly.
    assert rel_diff < 0.10, (
        f"reconstructed gross production ({total_kwh:.1f} kWh/yr) diverges "
        f"{rel_diff:.1%} from the validated meter_derived total "
        f"({validated_total:.1f} kWh/yr) -- if this is anywhere near the "
        "old ~82% miss, P is being computed from the wrong quantity again "
        "(SAM load treated as production, not derived via sam - import + "
        "export)")
    return (f"reconstructed production {total_kwh:.1f} kWh/yr is within "
           f"{rel_diff:.1%} of the validated meter_derived total "
           f"{validated_total:.1f} kWh/yr")


@case
def case_reconstructed_load_is_nonnegative_across_the_real_measured_year():
    """issue #60: a flat pv_hour/N
    disaggregation (an earlier draft) produced a physically-impossible
    NEGATIVE implied household load (D < 0) on 407 of this household's
    real 35,040 measured intervals. The fixed allocation (each net-
    exporting interval floored at its own net export first) is proven
    algebraically to guarantee D >= 0 whenever a hour's SAM-derived
    production covers that hour's own net-export peaks -- checked here
    against the REAL data, not just trusted from the proof, since the
    proof's own precondition (no "deficit hours") is an empirical fact
    about this household's data, not a mathematical certainty for all
    possible inputs."""
    _require_archive()

    def _reconstruct():
        d = br.load()
        imp0 = d.Consumption.values.astype(float)
        gen0 = d.Generation.values.astype(float)
        _, D = up.reconstruct_gross_production(d, imp0, gen0)
        return D
    D = _in_sandbox(_reconstruct)
    n_negative = int((D < 0).sum())
    assert n_negative == 0, (
        f"{n_negative} interval(s) have a negative implied household load "
        f"(min D = {D.min():.4f}) -- the nonnegative-load allocation "
        "guarantee has regressed")
    return f"reconstructed load is non-negative across all {len(D)} real measured intervals (min D = {D.min():.4f} kWh)"


@case
def case_dst_dates_are_excluded_from_the_sam_join_not_misaligned_against_it():
    """issue #60: the SAM 8760 export
    is a FLAT 24-hours-a-day grid (never adjusted for DST -- this repo's
    own documented fact, service_headroom.py's "DST" section and
    threeway_production_validation.py's own dst_dates_in() exclusion),
    while Green Button `d` is true wall clock (23 real hours on the
    spring-forward day, 25 on fall-back). An earlier draft joined SAM to
    Green Button by bare (date, hour) on BOTH transition dates too,
    silently pairing SAM's flat-clock hour against the wrong real
    wall-clock hour for ~48 of 35,040 intervals a year -- unnoticed by any
    energy-conservation or nonnegative-load check, since those only verify
    internal consistency, not which physical hour was actually joined.
    Fixed the same way this repo's own precedent handles it: DST dates are
    excluded from the SAM join entirely, taking a conservative fallback
    (P = max(net, 0), no self-consumption modeled) instead. Verified
    directly here: every interval on this household's two real DST
    transition dates must have P == max(net, 0) exactly (the fallback's
    own signature), not a value derived from a misaligned SAM lookup."""
    _require_archive()
    import rates as R

    def _reconstruct():
        d = br.load()
        imp0 = d.Consumption.values.astype(float)
        gen0 = d.Generation.values.astype(float)
        P, D = up.reconstruct_gross_production(d, imp0, gen0)
        dates = d.dt.dt.date.values
        net = gen0 - imp0
        dst_dates = set()
        for y in sorted({dt_.year for dt_ in d.dt.dt.date}):
            dst_dates |= set(R.dst_transition_sundays(y))
        mask = np.array([dd in dst_dates for dd in dates])
        return D[mask], P[mask], net[mask], int(mask.sum())
    D_dst, P_dst, net_dst, n_dst = _in_sandbox(_reconstruct)
    assert n_dst > 0, "fixture must actually contain a DST transition date"
    # The fallback's own defining signature: P = max(net, 0) exactly (never
    # a SAM-hourly-derived value). D = P - net follows from that -- D is
    # NOT always 0 (only when net >= 0; a net-importing interval correctly
    # gets D = -net = imp0-gen0, its own measured net import treated as
    # pure load since P=0 is assumed there) -- so P is the right thing to
    # check directly, not D.
    assert np.allclose(P_dst, np.maximum(net_dst, 0.0)), (
        "DST-date P must equal max(net, 0), the documented fallback, not "
        "a SAM-derived value")
    assert np.all(D_dst >= -1e-9), (
        f"DST-date D must still be non-negative under the fallback, got "
        f"min {D_dst.min()}")
    return f"{n_dst} DST-transition-date intervals correctly use the max(net,0) fallback, not a misaligned SAM join"


@case
def case_dispatch_calibration_matches_committed_battery_dispatch_policies():
    _require_archive()
    calib = _in_sandbox(up.dispatch_calibration)
    dispatch = _committed("battery_dispatch_policies.json")
    # the PUBLISHED policy's own block, named by the artifact (issue #240)
    committed_pre = float(dispatch["pw3"][dispatch["published_policy"]]["save"])
    committed_mid = float(dispatch["post_behavior"]["mid"]["battery_marginal"])
    # The tie-out against the committed artifact compares the SINGLE-PASS
    # recomputation (matching battery_dispatch_policies.py's own method
    # exactly), not the steady-state pre_nominal/mid_nominal used for
    # calibration -- the calibration
    # uses a converged SOC boundary, which legitimately differs from the
    # committed artifact's single-pass figure by ~$1-2 (see dispatch_
    # calibration()'s _single_pass_marginal docstring).
    assert abs(calib["pre_nominal_single_pass"] - committed_pre) < 1.0, (
        f"recomputed pre-behavior marginal {calib['pre_nominal_single_pass']:.2f} "
        f"disagrees with the committed published pw3 save {committed_pre} by >$1")
    assert abs(calib["mid_nominal_single_pass"] - committed_mid) < 1.0, (
        f"recomputed post-behavior marginal {calib['mid_nominal_single_pass']:.2f} "
        f"disagrees with committed post_behavior.mid.battery_marginal {committed_mid} by >$1")
    # The steady-state figures (used for calibration everywhere else) must
    # stay close to the single-pass ones -- a boundary-condition fix should
    # be a small correction, not a wholesale change to the marginal.
    assert abs(calib["pre_nominal"] - calib["pre_nominal_single_pass"]) < 5.0, (
        "steady-state pre_nominal diverges implausibly far from the single-pass "
        "figure -- investigate before trusting the convergence")
    assert abs(calib["mid_nominal"] - calib["mid_nominal_single_pass"]) < 5.0, (
        "steady-state mid_nominal diverges implausibly far from the single-pass "
        "figure -- investigate before trusting the convergence")
    # Higher round-trip efficiency must raise the marginal saving -- unambiguous:
    # less energy is lost per cycle, full stop.
    assert calib["rte_slope_mid"] > 0, "higher RTE must raise the battery marginal saving"
    # Soiling's sign is NOT asserted a priori. An earlier draft assumed "more
    # loss must lower the marginal saving" and hardcoded that as a test -- but
    # that draft's marginal() had the finding-1 bug (mismatched generation
    # baseline), and its "confirming" negative slope was an artifact of the
    # SAME bug, not independent verification. Less midday solar surplus means
    # some previously net-exporting intervals become small net importers that
    # the battery can now discharge into; whether that nets out above or below
    # the lost-solar-charging effect is genuinely ambiguous without running the
    # real engine -- exactly why this script calibrates from real reruns
    # instead of assuming a sign.
    #
    # issue #60: soil_slope's own MAGNITUDE grew roughly 4.4x once soiling
    # correctly hits GROSS production (reallocated against export first,
    # spilling into import) instead of scaling the smaller Generation/export
    # column alone -- expected and correct (some of a production loss at
    # this household turns out to have been self-consumed, not exported;
    # see production_reconstruction's own energy-conservation numbers), not
    # a regression of the "small effect" reasoning below. What that reasoning
    # was actually always about is the REALIZED swing at the household's own
    # real loss magnitude (soil_slope_loss * lossB), which the fix leaves
    # genuinely small (still "a few percent") even though the raw per-unit
    # slope no longer is -- so this checks the realized swing, not the raw
    # slope. Issue #89: checked on the LOSS-side slope specifically (the
    # direct descendant of the pre-#89 single soil_slope, still fit against
    # the same +lossB point) -- the new surplus-side slope is checked
    # separately in case_dispatch_calibration_fits_a_real_third_surplus_
    # point_distinct_from_loss below.
    realized_swing = abs(calib["soil_slope_loss_mid"] * calib["lossB"])
    assert realized_swing < 0.15, (
        f"soiling's REALIZED swing at this household's own lossB "
        f"({calib['lossB']:.4f}) is {realized_swing:.4f} ({realized_swing:.1%}) "
        "-- implausibly large for a small realistic loss fraction; "
        "investigate before trusting the calibration")
    same_sign = (calib["soil_slope_loss_mid"] > 0) == (calib["soil_slope_loss_pre"] > 0)
    assert same_sign, (
        f"pre- ({calib['soil_slope_loss_pre']}) and post-behavior "
        f"({calib['soil_slope_loss_mid']}) soiling loss-side slopes disagree "
        "in sign -- not internally consistent enough to average into one slope")
    surplus_same_sign = (calib["soil_slope_surplus_mid"] > 0) == (calib["soil_slope_surplus_pre"] > 0)
    assert surplus_same_sign, (
        f"pre- ({calib['soil_slope_surplus_pre']}) and post-behavior "
        f"({calib['soil_slope_surplus_mid']}) soiling surplus-side slopes "
        "disagree in sign -- not internally consistent enough to average "
        "into one slope")
    return (f"real dispatch calibration's single-pass figures match the committed "
            f"artifact within $1 (steady-state pre={calib['pre_nominal']:.2f}, "
            f"mid={calib['mid_nominal']:.2f}) "
            "with a correctly-signed RTE sensitivity and an internally-"
            f"consistent, small soiling sensitivity (loss={calib['soil_slope_loss_mid']:+.4f}, "
            f"surplus={calib['soil_slope_surplus_mid']:+.4f})")


@case
def case_dispatch_calibration_free_fix_follows_the_has_ev_flag():
    """issue #147: the "post-behavior" side of every band this module
    publishes must be the battery on top of THIS household's own free
    behavior fix, and which fix that is follows the intake flag
    household.has_ev -- scenario a (the EV charge reschedule) when true,
    scenario c (the flexible house-load shift) when false.

    dispatch_calibration() used to call behavior_rebuild.shift_ev()
    unconditionally. On a household with no EV that returns the baseline
    untouched, so mid_nominal collapsed onto pre_nominal, behavior_save was
    0, and the whole compliance lever described a world that household never
    enters. The module's own tie-out against battery_dispatch_policies.json
    then refused the run outright.

    BOTH branches are exercised here, on the real archive: the has_ev-true
    household as it actually is (the positive control), and the same
    household with behavior_rebuild's own EV_ANALYSIS predicate forced false,
    which is the one input free_fix_shift() branches on.

    The no-EV half checks ARITHMETIC, not a label: mid_nominal_single_pass
    must equal an INDEPENDENT transcription of "scenario c, then the greedy
    13.5 kWh dispatch, billed with the canonical engine", written out here
    rather than read back from the function under test. A shift that quietly
    moved nothing would still report scenario "c" and would still pass a
    label-only check; it cannot pass this one, because it would land on
    pre_nominal_single_pass instead."""
    _require_archive()
    import battery_dispatch_policies as bp  # lazy: needs private/household.yaml

    calib_ev = _in_sandbox(up.dispatch_calibration)
    assert calib_ev["free_fix_scenario"] == "a", (
        "this checkout's household has an EV, so the free fix behind the "
        "post-behavior side must be behavior scenario a", calib_ev["free_fix_scenario"])
    assert calib_ev["kwh_moved"] > 0, calib_ev["kwh_moved"]
    committed_mid = float(_committed("battery_dispatch_policies.json")
                          ["post_behavior"]["mid"]["battery_marginal"])
    assert abs(calib_ev["mid_nominal_single_pass"] - committed_mid) < 1.0, (
        "the EV branch no longer reproduces the committed post-behavior "
        "marginal", calib_ev["mid_nominal_single_pass"], committed_mid)

    real_flag = br.EV_ANALYSIS
    br.EV_ANALYSIS = False
    try:
        calib_noev = _in_sandbox(up.dispatch_calibration)

        # the independent transcription, run under the same forced flag
        def _reference():
            d = br.load()
            imp0 = d.Consumption.values.astype(float)
            gen0 = d.Generation.values.astype(float)
            sop_idx, sop_ts = br.build_sop_index(d)
            ev, _sessions = br.detect_sessions(d)
            # behavior_rebuild.main()'s own scenario-c arguments for a house
            # with no charger: a quarter of each day's remaining on-peak
            # non-EV import, capped at the largest 15-min import this meter
            # has actually recorded. The fraction is written out as a literal
            # so this reference does not simply follow whatever the generator
            # decides scenario c means; the assertion below pins the two
            # together.
            # The cap is on the interval's whole import, so the existing
            # import is what the shift finds already counted against it.
            load_c, moved_c = br.shift_house(d, imp0, ev, 0.25,
                                             sop_idx, sop_ts, float(np.max(imp0)),
                                             occupied=imp0)
            # the two meter channels after the shift, written out here: load
            # the shift adds to an interval is met by the export recorded
            # there first
            added_c = np.clip(load_c - imp0, 0.0, None)
            met_c = np.minimum(added_c, gen0)
            imp_c, exp_c = load_c - met_c, gen0 - met_c
            i2, e2, _, _ = bp.run_batt(d, imp_c, exp_c, up.CAP_KWH, bp.PUBLISHED_POLICY,
                                       charge_kw=bp.CHARGE_KW)
            return (float(bp.billed(d, imp_c, exp_c) - bp.billed(d, i2, e2)),
                    float(moved_c))

        ref_mid, ref_moved = _in_sandbox(_reference)
    finally:
        br.EV_ANALYSIS = real_flag

    assert bp.HOUSE_SHIFT_FRAC == 0.25, (
        "battery_dispatch_policies.HOUSE_SHIFT_FRAC changed; the literal in "
        "the reference above has to change with it", bp.HOUSE_SHIFT_FRAC)
    assert calib_noev["free_fix_scenario"] == "c", (
        "with household.has_ev false the free fix must be behavior scenario c",
        calib_noev["free_fix_scenario"])
    assert abs(calib_noev["kwh_moved"] - ref_moved) < 0.01, (
        "the no-EV free fix did not move what the scenario-c house shift moves",
        calib_noev["kwh_moved"], ref_moved)
    assert calib_noev["kwh_moved"] > 0, (
        "the no-EV free fix moved nothing, so this case could not tell a "
        "working shift from the unconditional-shift_ev defect", calib_noev)
    # THE arithmetic check: the post-behavior marginal is the scenario-c one,
    # not the untouched pre-behavior one.
    assert abs(calib_noev["mid_nominal_single_pass"] - ref_mid) < 1.0, (
        "the no-EV post-behavior marginal does not equal an independent "
        "scenario-c-then-battery transcription",
        calib_noev["mid_nominal_single_pass"], ref_mid)
    assert abs(calib_noev["mid_nominal_single_pass"]
               - calib_noev["pre_nominal_single_pass"]) > 1.0, (
        "the no-EV post-behavior marginal equals the pre-behavior one: the "
        "free fix moved nothing into the dispatch, which is exactly the "
        "defect this case exists to catch", calib_noev)
    assert calib_noev["behavior_save"] > 0, (
        "the no-EV free fix saved nothing", calib_noev["behavior_save"])
    return ("dispatch_calibration follows household.has_ev: this household "
            f"(flag true) runs behavior scenario a ({calib_ev['kwh_moved']:.0f} "
            "kWh) and reproduces the committed post-behavior marginal; with "
            "the flag forced false it runs behavior scenario c "
            f"({calib_noev['kwh_moved']:.0f} kWh) and its post-behavior "
            f"marginal (${calib_noev['mid_nominal_single_pass']:.2f}) equals an "
            f"independent scenario-c transcription (${ref_mid:.2f}), not the "
            f"pre-behavior figure (${calib_noev['pre_nominal_single_pass']:.2f})")


@case
def case_dispatch_calibration_fits_a_real_third_surplus_point_distinct_from_loss():
    """Issue #89 AC1/AC3: a real THIRD dispatch rerun at the mirrored surplus
    scenario (gen_scale=1+lossB) must now exist alongside the nominal and
    loss points -- soil_points_mid/soil_points_pre must have 3 entries,
    including a -lossB key (the sign convention save1_of()'s own
    (1 - prod_noise) already uses for a surplus-like input) -- and the
    fitted soil_slope_surplus_mid/pre must be a genuinely DIFFERENT real
    number from soil_slope_loss_mid/pre, not a placeholder or an accidental
    copy. The issue's OWN filing used an illustrative ~6% steeper ballpark
    (a rough pre-fix estimate, not a real dispatch rerun of the self-
    consumption-first surplus model this fix actually implements); this
    household's real regenerated numbers, from the real self-consumption-
    first dispatch rerun, land around 1.5-1.7x (55-70% steeper) instead --
    checked here against THIS run's own regenerated numbers, not the
    issue's frozen illustrative figures, per this issue's own explicit
    instruction not to assert the filing's ballpark verbatim."""
    _require_archive()
    calib = _in_sandbox(up.dispatch_calibration)
    lossB = calib["lossB"]
    for name, points in (("mid", calib["soil_points_mid"]), ("pre", calib["soil_points_pre"])):
        assert len(points) == 3, (
            f"soil_points_{name} must have exactly 3 real calibration points "
            f"(surplus/nominal/loss), got {len(points)}: {points}")
        assert -lossB in points, (
            f"soil_points_{name} is missing the surplus calibration point "
            f"at -lossB ({-lossB}): {points}")
        assert 0.0 in points and lossB in points, (
            f"soil_points_{name} is missing the nominal (0.0) or loss "
            f"(+lossB) point: {points}")
    for side in ("mid", "pre"):
        loss_slope = calib[f"soil_slope_loss_{side}"]
        surplus_slope = calib[f"soil_slope_surplus_{side}"]
        assert loss_slope != surplus_slope, (
            f"soil_slope_surplus_{side} must be a genuinely distinct real "
            f"number from soil_slope_loss_{side} (issue #89's whole point), "
            f"got identical {loss_slope}")
        ratio = abs(surplus_slope) / abs(loss_slope)
        assert 1.2 < ratio < 2.0, (
            f"soil_slope_surplus_{side}/soil_slope_loss_{side} magnitude "
            f"ratio {ratio:.4f} is outside a plausible band around this "
            "household's own regenerated ~1.5-1.7x finding -- investigate "
            "before trusting the calibration")
    fix = calib["production_reconstruction"]["surplus_slope_fix"]
    assert fix["real_surplus_marginal"] != fix["old_extrapolated_estimate"], (
        "the real surplus marginal must differ from the old one-sided "
        "extrapolated estimate, or this fix changed nothing")
    return (f"real 3rd surplus calibration point exists and fits a "
            f"genuinely distinct slope: loss_mid={calib['soil_slope_loss_mid']:+.4f} "
            f"vs surplus_mid={calib['soil_slope_surplus_mid']:+.4f} "
            f"(ratio {abs(calib['soil_slope_surplus_mid'])/abs(calib['soil_slope_loss_mid']):.3f})")


@case
def case_production_reconstruction_conserves_energy_and_shows_the_understated_direction():
    """issue #60 AC2/AC3, verified from the public committed artifact (no
    archive needed to check semantics already computed and committed):
    every lost kWh must show up as EITHER less export OR more import (the
    energy-conservation check itself, not just trusted from the generator's
    own arithmetic), and the corrected soil_slope must be LARGER in
    magnitude than the old export-only-scaling figure -- confirming the
    issue's own 'likely understates' hypothesis with committed numbers, not
    just asserting the direction was checked."""
    if not DATA.joinpath("uncertainty_results.json").is_file():
        raise SkipCase("needs the committed uncertainty_results.json")
    result = _committed("uncertainty_results.json")
    pr = result["calibration"]["production_reconstruction"]
    cc = pr["energy_conservation_check"]
    assert abs(cc["gap_kwh"]) < 0.01, (
        f"production_lost_kwh must equal export_reduction_kwh + "
        f"import_increase_kwh to within rounding, got gap {cc['gap_kwh']} kWh")
    assert abs(cc["export_reduction_kwh"] + cc["import_increase_kwh"] - cc["production_lost_kwh"]) < 0.02
    old = pr["old_vs_new_soil_slope"]["old_export_only_scaling"]
    new = pr["old_vs_new_soil_slope"]["new_gross_production_reallocation"]
    assert abs(new["soil_slope_mid"]) > abs(old["soil_slope_mid"]), (
        "the corrected soil_slope_mid must be LARGER in magnitude than "
        f"the old export-only figure ({new['soil_slope_mid']} vs "
        f"{old['soil_slope_mid']}) -- confirms understatement, not just "
        "asserts it")
    assert abs(new["soil_slope_pre"]) > abs(old["soil_slope_pre"])
    # Regression guard: old_export_only_scaling MUST be a frozen historical
    # constant, not read live from the committed artifact -- an earlier
    # draft of this fix read _committed("uncertainty_results.json") for
    # "old", which is self-referential and silently drifts the artifact on
    # every subsequent regeneration (caught by running the regeneration
    # twice before committing, not by any single-run check like this one --
    # but this at least pins the frozen value so a future edit can't
    # silently swap it back for a live lookup without this test noticing
    # the value stops matching the known historical constant).
    assert old["soil_slope_mid"] == 0.05605402062021063, (
        "old_export_only_scaling.soil_slope_mid must stay pinned to the "
        f"frozen pre-fix historical constant, got {old['soil_slope_mid']} -- "
        "if this changed, check it wasn't switched back to a live "
        "_committed() lookup (non-reproducible, see issue #60 history)")
    return (f"energy conservation holds (gap {cc['gap_kwh']} kWh) and the fix "
           f"confirms understatement: soil_slope_mid {old['soil_slope_mid']} "
           f"-> {new['soil_slope_mid']}")


@case
def case_soil_slope_two_sided_fix_is_disclosed_and_matches_the_live_check():
    """issue #89: the old one-sided-extrapolation LIMITATION note is retired
    now that the fix is in -- this checks the artifact discloses the
    RESOLUTION (a real third dispatch rerun + two genuinely separate
    slopes), citing the SAME live-computed discrepancy dispatch_
    calibration()'s own production_reconstruction.surplus_slope_fix block
    reports, not a stale hardcoded number left over from the old note."""
    if not DATA.joinpath("uncertainty_results.json").is_file():
        raise SkipCase("needs the committed uncertainty_results.json")
    result = _committed("uncertainty_results.json")
    calib = result["calibration"]
    note = calib["soil_slope_two_sided_fix"]
    assert "soil_slope_surplus" in note and "third dispatch rerun" in note.lower(), note
    fix = calib["production_reconstruction"]["surplus_slope_fix"]
    assert f"${fix['discrepancy_usd']:,.2f}" in note, (
        "the resolution note must cite the actual regenerated discrepancy "
        f"dollar figure ({fix['discrepancy_usd']}), not a stale or "
        f"invented one: {note!r}")
    assert fix["real_surplus_marginal"] != fix["old_extrapolated_estimate"], (
        "the real surplus marginal must differ from the retired one-sided "
        "extrapolated estimate, or nothing was actually fixed")
    assert calib["soil_slope_loss_mid"] != calib["soil_slope_surplus_mid"], (
        "the artifact's own loss/surplus slopes must be genuinely distinct "
        "-- the whole point of this fix")
    return "the two-sided soil-slope fix is disclosed in the artifact, citing the live regenerated discrepancy figure"


@case
def case_save1_of_exactly_reproduces_soil_calibration_points_at_c_endpoints():
    """Issue #107: save1_of() used to average each lever's slope across
    mid/pre BEFORE applying it to the already c-blended base_marginal, so
    at c=1 (pure mid) or c=0 (pure pre) it never exactly reproduced the
    real calibration point on that side -- a $3.53/0.16% gap at this
    household's real soil-surplus point (issue #89).
    Fixed by applying each side's OWN slope to that side's OWN nominal
    value first, then blending by c. soil_slope_loss/surplus are each fit
    from an EXACT 2-point line ({nominal, loss} or {surplus, nominal}), so
    this fix makes save1_of() reproduce those real calibration points to
    float precision at c=1/c=0 -- checked directly against the live
    calibration, not a frozen number, so a regression in EITHER the fix's
    architecture or the underlying calibration numbers fails this."""
    _require_archive()
    calib = _in_sandbox(up.dispatch_calibration)
    mid, pre = calib["mid_nominal"], calib["pre_nominal"]
    rte_slope_mid, rte_slope_pre = calib["rte_slope_mid"], calib["rte_slope_pre"]
    sl_mid, sl_pre = calib["soil_slope_loss_mid"], calib["soil_slope_loss_pre"]
    ss_mid, ss_pre = calib["soil_slope_surplus_mid"], calib["soil_slope_surplus_pre"]

    for c, nominal, points in ((1.0, mid, calib["soil_points_mid"]),
                               (0.0, pre, calib["soil_points_pre"])):
        for x, real in points.items():
            loss = 0.0 if x >= 0 else x
            prod_noise = 1.0 - (0.0 if x < 0 else x)
            got = up.save1_of(c, up.RTE_NOM, loss, prod_noise, pre, mid,
                              rte_slope_mid, rte_slope_pre, sl_mid, sl_pre, ss_mid, ss_pre)
            assert abs(got - real) < 1e-6, (
                f"c={c}, x={x}: save1_of() gave {got} but the real calibration "
                f"point is {real} -- expected exact reproduction (both from "
                f"an exact 2-point slope fit), not just close")

    # RTE_LO/RTE_HI are NOT exactly reproduced even by this fix (a separate,
    # unrelated least-squares-fit residual across 3 points -- see save1_of()'s
    # own docstring) -- confirm that residual EXISTS and is small, not that
    # it's zero, so a future change that claims to eliminate it too would
    # need its own evidence, not silently pass this test by coincidence.
    for rte, real in calib["rte_points_mid"].items():
        got = up.save1_of(1.0, rte, 0.0, 1.0, pre, mid,
                          rte_slope_mid, rte_slope_pre, sl_mid, sl_pre, ss_mid, ss_pre)
        if rte == up.RTE_NOM:
            assert abs(got - real) < 1e-6, "the nominal RTE point must still be exact"
        else:
            rel_gap = abs(got - real) / real
            assert 0 < rel_gap < 0.01, (
                f"rte={rte}: expected a small (<1%) but nonzero residual from "
                f"the inherent 3-point least-squares RTE fit, got {rel_gap:.4%}")
    return ("save1_of() exactly reproduces the real soil loss/surplus "
           "calibration points at c=1/c=0, and the separate RTE 3-point-fit "
           "residual remains small and nonzero as expected")


@case
def case_save1_of_blends_per_side_dollar_adjustments_not_per_side_factors():
    """The c=0/c=1 endpoint checks above can't tell the correct formula
    (each side's OWN slope applied to that side's OWN nominal FIRST, then
    the two dollar results blended by c) apart from a plausible-looking
    regression that blends the mid/pre NOMINALS and the mid/pre FACTORS
    separately before multiplying them together -- the two agree exactly
    at c=0 and c=1 (only one side's factor is used at either endpoint) but
    diverge at any interior c. Uses synthetic, deliberately distinct
    mid/pre nominals and slopes (not this household's real calibration --
    a pure arithmetic check of save1_of()'s blend order, so it needs no
    private archive) and an oracle computed independently of save1_of()'s
    own code, not by calling any of its internals."""
    mid, pre = 1000.0, 800.0
    rte_slope_mid, rte_slope_pre = 0.5, 0.3
    soil_slope_loss_mid, soil_slope_loss_pre = 0.2, 0.1
    soil_slope_surplus_mid, soil_slope_surplus_pre = 0.6, 0.4
    rte, loss, prod_noise = up.RTE_NOM, 0.02, 0.98  # combined_x > 0 -> loss-side slopes

    x = 1 - prod_noise
    combined_x = loss + x - loss * x
    rte_factor_mid = 1 + rte_slope_mid * (rte - up.RTE_NOM)
    rte_factor_pre = 1 + rte_slope_pre * (rte - up.RTE_NOM)
    soil_factor_mid = 1 + soil_slope_loss_mid * combined_x
    soil_factor_pre = 1 + soil_slope_loss_pre * combined_x
    mid_adjusted = mid * rte_factor_mid * soil_factor_mid
    pre_adjusted = pre * rte_factor_pre * soil_factor_pre

    for c in (0.0, 0.3, 0.5, 0.7, 1.0):
        correct = c * mid_adjusted + (1 - c) * pre_adjusted
        # the regression this test guards against: blend nominals and
        # factors separately, then multiply -- wrong at every interior c.
        blended_nominal = c * mid + (1 - c) * pre
        blended_rte_factor = c * rte_factor_mid + (1 - c) * rte_factor_pre
        blended_soil_factor = c * soil_factor_mid + (1 - c) * soil_factor_pre
        wrong = blended_nominal * blended_rte_factor * blended_soil_factor

        got = up.save1_of(c, rte, loss, prod_noise, pre, mid,
                          rte_slope_mid, rte_slope_pre,
                          soil_slope_loss_mid, soil_slope_loss_pre,
                          soil_slope_surplus_mid, soil_slope_surplus_pre)
        assert abs(got - correct) < 1e-9, (
            f"c={c}: save1_of() gave {got}, hand-computed per-side-then-blend "
            f"oracle gives {correct} -- these must match exactly")
        if 0 < c < 1:
            assert abs(correct - wrong) > 1e-6, (
                f"c={c}: the correct and blend-then-multiply-wrong values "
                f"({correct} vs {wrong}) must differ at an interior c, or "
                "this test can't actually distinguish the two formulas")
    return ("save1_of() matches an independently hand-computed oracle at "
           "interior c values, and is confirmed to genuinely diverge from "
           "the blend-then-multiply regression shape at those same points")


@case
def case_mid_pre_slope_unaveraging_fix_is_disclosed_in_the_artifact():
    """issue #107: the artifact must disclose the mid/pre-averaging fix the
    same way #89's own surplus_slope_fix disclosed ITS fix -- a live
    quantification, not a commit-message-only claim. Checks BOTH sides
    (mid AND pre, issue #107 review round 2): the prose claims exactness
    "symmetrically at c=0" too, so the pre-side quantification must
    actually exist and hold, not just be asserted."""
    if not DATA.joinpath("uncertainty_results.json").is_file():
        raise SkipCase("needs the committed uncertainty_results.json")
    result = _committed("uncertainty_results.json")
    fix = result["calibration"]["mid_pre_slope_unaveraging_fix"]
    for side in ("mid", "pre"):
        soil = fix[f"soil_surplus_point_{side}"]
        assert soil["new_own_side_slope_prediction"] == soil["real"], (
            f"{side}: the new own-side-slope prediction must match the real "
            f"surplus point exactly: {soil}")
        assert soil["old_averaged_slope_prediction"] != soil["real"], (
            f"{side}: the retired averaged-slope prediction must NOT match "
            f"the real point -- otherwise nothing here demonstrates a real "
            f"fix: {soil}")
        rte_points = fix[f"rte_points_{side}"]
        assert len(rte_points) == 3, (
            f"{side}: expected all 3 RTE calibration points, got {rte_points}")
        for rte_key, point in rte_points.items():
            if abs(float(rte_key) - up.RTE_NOM) < 1e-9:
                continue
            assert point["new_own_side_slope_prediction"] != point["real"], (
                f"{side}, rte={rte_key}: the RTE residual is expected to "
                f"remain (a separate least-squares-fit artifact, not this "
                f"fix's target) -- an exact match here would be suspicious: "
                f"{point}")
    method = fix["method"]
    assert "c*(mid*factor_mid) + (1-c)*(pre*factor_pre)" in method, (
        "the method note must state the own-side blend save1_of() applies")
    assert "old_averaged_slope_prediction" in method and "averaged" in method, (
        "the method note must say what the averaged-slope fields compare against")
    return "the mid/pre-averaging fix is disclosed in the artifact with a live, verified quantification on both sides"


@case
def case_rte_residual_direction_is_not_uniform_across_mid_and_pre_sides():
    """Issue #107: an earlier version of this fix's
    own documentation claimed the RTE residual "gets worse at RTE_LO,
    better at RTE_HI" -- checked and true ONLY on the mid side; the pre
    side is the OPPOSITE direction, and the docs stated this as if it were
    universal. This case pins the actual, asymmetric relationship
    mechanically, so a future regeneration that silently reverses one
    side's direction (a real drift, not just a mis-stated claim) is
    caught, not just re-described in prose after the fact."""
    if not DATA.joinpath("uncertainty_results.json").is_file():
        raise SkipCase("needs the committed uncertainty_results.json")
    result = _committed("uncertainty_results.json")
    fix = result["calibration"]["mid_pre_slope_unaveraging_fix"]

    def residual(point):
        return abs(point["real"] - point["old_averaged_slope_prediction"]), \
               abs(point["real"] - point["new_own_side_slope_prediction"])

    mid_lo_old, mid_lo_new = residual(fix["rte_points_mid"]["0.85"])
    mid_hi_old, mid_hi_new = residual(fix["rte_points_mid"]["0.95"])
    pre_lo_old, pre_lo_new = residual(fix["rte_points_pre"]["0.85"])
    pre_hi_old, pre_hi_new = residual(fix["rte_points_pre"]["0.95"])

    assert mid_lo_new > mid_lo_old, (
        f"mid RTE_LO: expected the fix to make this residual WORSE, "
        f"old={mid_lo_old} new={mid_lo_new}")
    assert mid_hi_new < mid_hi_old, (
        f"mid RTE_HI: expected the fix to make this residual BETTER, "
        f"old={mid_hi_old} new={mid_hi_new}")
    assert pre_lo_new < pre_lo_old, (
        f"pre RTE_LO: expected the fix to make this residual BETTER "
        f"(opposite of mid), old={pre_lo_old} new={pre_lo_new}")
    assert pre_hi_new > pre_hi_old, (
        f"pre RTE_HI: expected the fix to make this residual WORSE "
        f"(opposite of mid), old={pre_hi_old} new={pre_hi_new}")
    return "the RTE residual direction is confirmed asymmetric across mid/pre sides, matching the documented (corrected) claim exactly"


@case
def case_build_end_to_end_is_deterministic_and_self_consistent():
    _require_archive()
    out1 = _in_sandbox(up.build)
    out2 = _in_sandbox(up.build)
    s1 = json.dumps(out1, sort_keys=True, default=str)
    s2 = json.dumps(out2, sort_keys=True, default=str)
    assert s1 == s2, "build() must be byte-identical across repeated runs on the same inputs"
    assert out1["legacy_reproduction"]["matches"] is True, (
        "build()'s own legacy-reproduction cross-check failed")
    inputs = out1["inputs"]
    expected_inputs = {"escalation", "degradation_fade", "install_cost",
                       "ev_behavior_persistence", "soiling_loss_fraction",
                       "round_trip_efficiency", "production_measurement_spread"}
    assert set(inputs) == expected_inputs, (
        f"artifact inputs {set(inputs)} != the seven AC1 inputs {expected_inputs}")
    for name, spec in inputs.items():
        assert spec.get("evidential_basis"), f"{name}: no evidential_basis recorded"
    # issue #321 finding 12: the published input label, not just the helper
    prod_basis = inputs["production_measurement_spread"]["evidential_basis"].lower()
    assert prod_basis.startswith("assumed sensitivity"), prod_basis
    assert "not determined" in prod_basis, prod_basis
    assert "two independent" not in prod_basis and "empirical" not in prod_basis, prod_basis
    recon = out1["calibration"]["production_reconstruction"]["method"].lower()
    assert "arithmetic reconstruction, not an independently sensed" in recon, recon
    corr = out1["correlation_assumption"]
    assert "independ" in corr.lower() and "understate" in corr.lower(), (
        "correlation_assumption must state the independence assumption AND its bias direction")
    mc = out1["battery_marginal_only_full_model"]
    assert 0.0 <= mc["prob_within_warranty_10yr"] <= mc["prob_within_15yr"] <= 1.0
    return "build() is deterministic end-to-end and its artifact satisfies AC1-AC6's structural requirements"


@case
def case_fresh_build_matches_the_committed_artifact_exactly():
    """Issue #107 review round 1: every OTHER test of full_monte_carlo()/
    tornado() passes IDENTICAL mid/pre slope values by fixture design (e.g.
    rte_slope_mid=rte_slope_pre=0.5), so a caller-level argument-order swap
    (e.g. build() passing rte_slope_pre where rte_slope_mid belongs) is
    INVISIBLE to every other case in this file -- confirmed by actually
    making that exact one-line swap, rerunning the full suite, and
    observing all other cases still pass while the real dollar output
    silently shifted (NPV $7,497/$4,360 -> $7,495/$4,356 at this
    household's real, genuinely-different rte_slope_mid=0.5525/
    rte_slope_pre=0.5925). This case closes that gap: it rebuilds fresh
    against the REAL, distinct calibration values (not a symmetric
    fixture) and checks the result against the committed artifact exactly,
    not just for internal self-consistency."""
    _require_archive()
    fresh = _in_sandbox(up.build)
    committed = _committed("uncertainty_results.json")
    fresh_mc = fresh["battery_marginal_only_full_model"]
    committed_mc = committed["battery_marginal_only_full_model"]
    for key in ("payback_median", "payback_p10", "payback_p90"):
        assert fresh_mc[key] == committed_mc[key], (
            f"{key}: fresh build={fresh_mc[key]} vs committed={committed_mc[key]} "
            "-- data/uncertainty_results.json is stale relative to this "
            "checkout's real calibration, or a caller silently swapped/"
            "mis-routed a per-side slope argument")
    for dr in ("4pct", "7pct"):
        for h in ("10yr", "15yr"):
            for stat in ("median", "p10", "p90"):
                f, c = fresh_mc["npv"][dr][h][stat], committed_mc["npv"][dr][h][stat]
                assert f == c, f"npv.{dr}.{h}.{stat}: fresh={f} vs committed={c}"
    # issue #107 review, round 2: this case originally checked ONLY
    # battery_marginal_only_full_model (full_monte_carlo()'s output) --
    # confirmed by the reviewer to leave tornado()'s and escalation_
    # downside_sensitivity()'s own slope routing completely unchecked. A
    # mid/pre argument swap isolated to EITHER of those two call sites in
    # build() passed 36/36 with only the MC-block assertions above.
    # Extended to cover both.
    fresh_tor, committed_tor = fresh["tornado"], committed["tornado"]
    assert fresh_tor["nominal_payback_yr"] == committed_tor["nominal_payback_yr"], (
        f"tornado.nominal_payback_yr: fresh={fresh_tor['nominal_payback_yr']} "
        f"vs committed={committed_tor['nominal_payback_yr']}")
    assert fresh_tor["ranked_by_swing"] == committed_tor["ranked_by_swing"], (
        f"tornado.ranked_by_swing: fresh={fresh_tor['ranked_by_swing']} "
        f"vs committed={committed_tor['ranked_by_swing']}")
    for lever, committed_lever in committed_tor["levers"].items():
        fresh_lever = fresh_tor["levers"][lever]
        for field in ("payback_range_yr", "swing_yr", "swing_yr_precise"):
            f, c = fresh_lever[field], committed_lever[field]
            assert f == c, f"tornado.levers.{lever}.{field}: fresh={f} vs committed={c}"
    fresh_esc = fresh["escalation_downside_sensitivity"]
    committed_esc = committed["escalation_downside_sensitivity"]
    assert fresh_esc["grid"] == committed_esc["grid"], (
        f"escalation_downside_sensitivity.grid: fresh={fresh_esc['grid']} vs "
        f"committed={committed_esc['grid']}")
    # issue #107 review, round 2: grid's own payback_yr is rounded to 1dp,
    # which does NOT move for a real (confirmed directly: ~$0.61) but small
    # caller-level slope-argument swap at this household's own calibration
    # -- save1_nom_precise is the exact, unrounded quantity that shift
    # would actually move, so compare it too.
    assert fresh_esc["save1_nom_precise"] == committed_esc["save1_nom_precise"], (
        f"escalation_downside_sensitivity.save1_nom_precise: "
        f"fresh={fresh_esc['save1_nom_precise']} vs "
        f"committed={committed_esc['save1_nom_precise']}")
    return ("a fresh build() against this checkout's real calibration matches "
           "the committed artifact exactly, across the Monte Carlo, tornado, "
           "and escalation-downside blocks")


@case
def case_dispatch_adherence_and_escalation_sidedness_are_documented_not_modeled():
    """Issue #59: both scope questions from #15's review resolve to 'no new
    distribution, documented reasoning instead' -- checked here so the
    documentation can't silently vanish in a future edit. Calling
    _require_archive() before checking either note would make this case SKIP
    (not run) in any real public checkout/CI and never verify the committed
    artifact. Reads data/uncertainty_results.json directly instead -- no
    archive needed, matching case_esc_hi_matches_committed_tou_spread_ladder_
    ceiling's own public-data pattern above -- so this genuinely runs in CI.
    Guards the SPECIFIC claim each note makes, not just that a note exists:
    the dispatch note must say adherence is NOT modeled (not accidentally
    claim the opposite), and the escalation note must not silently drop the
    reasoning for why the floor stays at 0%, nor silently re-assert the
    retracted per-cell-alone claim a first adversarial-review pass caught."""
    result = _committed("uncertainty_results.json")
    dispatch_note = result["dispatch_policy_adherence_note"]
    assert "not modeled" in dispatch_note.lower(), (
        "the dispatch-adherence note must say this is NOT modeled -- if a "
        "future edit actually implements a distribution, this note (and "
        "this assertion) need to be updated together, not silently")
    esc_note = result["escalation_two_sided_evidence_note"]
    assert "0% floor" in esc_note and "kept" in esc_note.lower(), (
        "the escalation note must state the 0% floor decision explicitly")
    # Issue #59: an earlier draft
    # claimed per-TOU-cell absolute-level trends (on-peak rising) PROVED the
    # floor correct -- a category error, since `esc` scales the SPREAD-
    # driven saving uniformly, not any one period's own level, and the
    # repo's own dedicated spread-level tool (tou_spread.json) reports that
    # as "not determined". The note must tie the decision to the SPREAD
    # question specifically (evidence semantics, not just tone words) and
    # must NOT reassert the retracted claim that per-cell evidence alone
    # settles it.
    assert "spread" in esc_note.lower() and "not determined" in esc_note.lower(), (
        "the escalation note must tie the 0% floor decision to the SPREAD-"
        "level 'not determined' finding, not just individual TOU-cell "
        f"levels: {esc_note!r}")
    assert "inherited" in esc_note.lower(), (
        "the note must be honest that the floor is an INHERITED assumption, "
        f"not one this repo's evidence proves correct: {esc_note!r}")
    # The escalation input's own short evidential_basis must not contradict
    # the fuller note by implying the floor is proven/evidence-backed
    # outright (issue #59).
    esc_basis = result["inputs"]["escalation"]["evidential_basis"].lower()
    assert "inherited" in esc_basis and "unproven" in esc_basis, (
        "the escalation input's own evidential_basis must not contradict "
        f"the fuller note by implying the floor is proven: {esc_basis!r}")
    # ESC_LO/ESC_HI themselves must not have silently drifted while this
    # documentation was added -- the whole point of issue #59 is that the
    # floor choice was RE-JUSTIFIED, not changed.
    assert up.ESC_LO == 0.00 and up.ESC_HI == 0.12, (
        "issue #59 kept the existing escalation band; ESC_LO/ESC_HI must "
        f"not have drifted, got ({up.ESC_LO}, {up.ESC_HI})")
    return "dispatch-adherence and escalation-sidedness are both documented as checked-and-not-modeled, per issue #59, verified from the public committed artifact"


# Process narrative has no place in a published data artifact (CLAUDE.md
# section 9): a string field states the current fact and its evidence, never
# what an earlier version said, who reviewed it, or which issue changed it.
# Each pattern is a narrative SHAPE; none matches a present-tense use this
# artifact legitimately makes ("a fixed seed", "holds it fixed",
# "legacy_reproduction()", "No numeric correction is applied", the field
# names old_extrapolated_estimate / old_averaged_slope_prediction).
_NARRATIVE_SHAPES = re.compile(
    r"earlier (version|draft)|\bprevious(ly)?\b|\bold\b|\bretired\b|supersed"
    r"|\bcorrected\b|(?-i:\bFIXED\b)|\b(this|the) fix\b|\bnow (also )?fixed\b"
    r"|\breview\b|\bcodex\b|\bclaude\b|issue #|\bthis issue\b|issue's"
    r"|no longer|was labeled|re-labeled|originally|\breplaces\b|\bused to\b"
    r"|\bformerly\b|retract|\bcrude\b|\bwas wrong\b|wrongly",
    re.IGNORECASE)


def _string_leaves(obj, path=""):
    if isinstance(obj, dict):
        for key, value in obj.items():
            yield from _string_leaves(value, f"{path}.{key}")
    elif isinstance(obj, list):
        for i, value in enumerate(obj):
            yield from _string_leaves(value, f"{path}[{i}]")
    elif isinstance(obj, str):
        yield path, obj


def _narrative_hits(obj):
    return [(path, m.group(0), text[max(0, m.start() - 40):m.end() + 40])
            for path, text in _string_leaves(obj)
            for m in _NARRATIVE_SHAPES.finditer(text)]


@case
def case_artifact_strings_state_current_facts_without_process_narrative():
    """Every string the generator publishes describes the model as it is.
    Two layers: the committed artifact (public, no archive needed) and the
    generator's own evidence strings for BOTH has_ev branches, so the branch
    this household does not take cannot carry narrative unseen."""
    hits = _narrative_hits(_committed("uncertainty_results.json"))
    assert not hits, f"process narrative in data/uncertainty_results.json: {hits}"
    hits = _narrative_hits(dict(up._SKEW_BASIS))
    assert not hits, f"process narrative in _SKEW_BASIS: {hits}"
    # The detector itself must fire on each shape it exists to catch, and stay
    # silent on the present-tense uses the artifact makes.
    for bad in ("Codex review pass 2", "an earlier version labeled this",
                "issue #60: gross production", "the old approach undercounted",
                "previously a stated limitation", "-- FIXED.", "Before this fix,",
                "the retired one-sided approach", "RETRACTED", "is now ALSO fixed",
                "the convention rte_slope used to follow", "no longer averaged"):
        assert _NARRATIVE_SHAPES.search(bad), f"detector misses {bad!r}"
    for fine in ("a fixed seed has none", "holds it fixed at the published policy",
                 "legacy_reproduction() draws the SAME three inputs",
                 "No numeric correction is applied",
                 "old_extrapolated_estimate below is what a one-sided approach",
                 "the old_averaged_slope_prediction fields"):
        assert not _NARRATIVE_SHAPES.search(fine), f"detector flags {fine!r}"
    return "no string in uncertainty_results.json or _SKEW_BASIS carries review, issue or earlier-version narrative"


@case
def case_install_cost_basis_does_not_claim_a_site_quote():
    """The install-cost range is an assumed installed-price range. No installer
    has priced this site: data/package_results.json records
    site_constraints.connection_quote_present false. The basis string must say
    assumed, must point at that field, and must not call the range quoted."""
    basis = _committed("uncertainty_results.json")["inputs"]["install_cost"]["evidential_basis"]
    package = _committed("package_results.json")
    assert package["site_constraints"]["connection_quote_present"] is False, (
        "a site quote now exists: re-derive the install-cost basis from it")
    assert not re.search(r"\bquot(e|ed|es|ation)\b", basis, re.IGNORECASE), (
        f"the install-cost basis claims a quote that does not exist: {basis!r}")
    assert "assumed" in basis.lower(), basis
    assert "connection_quote_present is false" in basis, basis
    assert "research/battery-research-notes.md" in basis, basis
    spec = _committed("uncertainty_results.json")["inputs"]["install_cost"]
    assert (spec["low"], spec["high"]) == (12500.0, 17000.0), (
        "the install-cost bounds moved; this case pins wording only", spec)
    return "the install-cost basis is labeled assumed, cites connection_quote_present false, and claims no quote"


@case
def case_escalation_downside_sensitivity_is_labeled_not_a_probability_and_monotonic():
    """Issue #59: documenting the 0%
    floor as inherited/unproven while the Monte Carlo can never sample a
    negative escalation draw hides the downside's actual consequence from a
    reader. escalation_downside_sensitivity is a plain what-if grid, not a
    new probability-weighted input -- checked here for two things: (1) it
    is explicitly labeled as carrying no evidence-backed weight (so a
    reader can't mistake it for a Monte Carlo percentile), and (2) payback
    years actually get WORSE as the grid moves more negative (a sign/
    monotonicity sanity check -- if a more negative escalation scenario
    ever produced a SHORTER payback, that would mean payback_of()'s own
    compounding is broken, not that negative escalation somehow helps)."""
    result = _committed("uncertainty_results.json")
    sens = result["escalation_downside_sensitivity"]
    disclaimer = sens["not_a_probability_distribution"].lower()
    assert "no evidence-backed weight" in disclaimer and "probability" in disclaimer, (
        "the downside grid must explicitly disclaim being a probability "
        f"distribution: {sens['not_a_probability_distribution']!r}")
    grid = sens["grid"]
    assert set(grid) == {f"{p:+.0%}" for p in up.ESC_DOWNSIDE_GRID_PCT}
    paybacks = [grid[f"{p:+.0%}"]["payback_yr"] for p in sorted(up.ESC_DOWNSIDE_GRID_PCT)]
    assert paybacks == sorted(paybacks, reverse=True), (
        "payback years must be monotonically WORSE (longer) as the grid "
        f"moves more negative -- got {paybacks} for pcts "
        f"{sorted(up.ESC_DOWNSIDE_GRID_PCT)}")
    # This household's own real base case (show what
    # the downside actually costs, not just that one exists): at 0% this
    # must match warranty-repaying, and the grid must contain at least one
    # scenario that does NOT, or the grid is too narrow to show a real
    # consequence at all.
    assert grid["+0%"]["within_10yr_warranty"] is True
    assert any(not row["within_10yr_warranty"] for row in grid.values()), (
        "the downside grid must span far enough to show at least one "
        "scenario that misses the 10-yr warranty repay, or it doesn't "
        "actually demonstrate a consequence")
    # A first draft of this grid used the raw post-behavior `mid` marginal
    # instead of tornado()'s own Beta(2,1)-blended nominal save1, so its own
    # +0% point silently disagreed with the figure the code claimed it
    # matched -- caught in an independent review pass, not by any automated
    # one. Guard the fix directly: this grid's +0% point (esc=0, same as
    # ESC_LO) must equal tornado()'s escalation lever's own ESC_LO payback
    # endpoint (its range is sorted ascending, and ESC_LO gives the WORSE/
    # longer payback of the two, so it's the range's upper bound) exactly,
    # not just approximately.
    esc_lever_hi = result["tornado"]["levers"]["escalation"]["payback_range_yr"][1]
    assert grid["+0%"]["payback_yr"] == esc_lever_hi, (
        "escalation_downside_sensitivity's +0% point must equal tornado()'s "
        f"own escalation-lever ESC_LO payback exactly: {grid['+0%']['payback_yr']} "
        f"!= {esc_lever_hi}")
    return (f"escalation downside grid is labeled non-probabilistic and "
           f"monotonic across {sorted(grid)}")


@case
def case_build_output_is_json_serializable():
    _require_archive()
    out = _in_sandbox(up.build)
    # round-trips through json.dumps/loads with no numpy scalar leakage
    reparsed = json.loads(json.dumps(out, default=str))
    assert isinstance(reparsed, dict) and "battery_marginal_only_full_model" in reparsed
    return "build()'s output round-trips cleanly through JSON"


def main():
    listed = [fn.__name__ for fn in CASES]
    assert len(listed) == len(set(listed)), (
        f"CASES lists a case twice: {sorted(n for n in listed if listed.count(n) > 1)}")
    ran = 0
    skipped = 0
    for fn in CASES:
        try:
            msg = fn()
            print(f"PASS {fn.__name__}\n     {msg}")
            ran += 1
        except SkipCase as e:
            print(f"SKIP {fn.__name__}\n     {e}")
            skipped += 1
        except AssertionError as e:
            print(f"FAIL {fn.__name__}\n     AssertionError: {e}")
            # Stopping is this runner's choice; going quiet is not.
            print(f"\n{ran}/{len(CASES)} ran before this failure stopped the run")
            raise SystemExit(1)
        except suite_runner.CASE_FAILURES as exc:  # noqa: BLE001
            print(f"FAIL {fn.__name__}\n     {type(exc).__name__}: {exc}")
            # Stopping is this runner's choice; going quiet is not.
            print(f"\n{ran}/{len(CASES)} ran before this failure stopped the run")
            raise SystemExit(1)
    tail = f" ({skipped} skipped)" if skipped else ""
    print(f"\n{ran}/{len(CASES)} passed{tail}")


if __name__ == "__main__":
    main()
