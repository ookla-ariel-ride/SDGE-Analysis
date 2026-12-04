#!/usr/bin/env python3
"""Behavioral tests for quiet_night_floor.py (issue #17).

Same pattern as test_tou_structure_stress.py: synthetic-frame unit tests that
need no private archive at all (hand computations verified against the
module's own functions), plus a handful of real-archive cases gated with
SkipCase when the private Green Button export is absent.

Run from the repo root:  ./.venv/bin/python analysis/test_quiet_night_floor.py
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
    "household:\n  pto_date: 2019-12-01\nlocation:\n  lat: 33.0\n"
    "solar:\n  install_invoice_usd: 30000\n  install_paid_date: 2019-12-01\n"
    "charger:\n  kw: 11.5\ncleaning_history: []\n"
    "gas:\n  therm_allin_usd: 2.0\n"
    "misc:\n  miles_per_year: 12000\n  supercharge_kwh_yr: 500\n")
_hh._cache = None

import rates as R                          # noqa: E402
import behavior_rebuild as br              # noqa: E402
import battery_dispatch_policies as bdp    # noqa: E402
import quiet_night_floor as QNF            # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
USAGE_GLOB = str(ROOT / "private" / "1-raw-data" / "Electric_15_Minute_*.csv")
SANDBOX = ROOT / "private" / "verify"
ARTIFACT = ROOT / "data" / "quiet_night_floor.json"
EXTRA_RESULTS = ROOT / "data" / "extra_results.json"

CASES = []


def case(fn):
    CASES.append(fn)
    return fn


class SkipCase(Exception):
    """Raised by a case whose preconditions this checkout cannot meet (no
    private Green Button / SAM archive). Counted as neither pass nor fail."""


def _require_archive():
    files = sorted(glob.glob(USAGE_GLOB))
    if (not files or not (SANDBOX / "samA.csv").exists()
            or not (SANDBOX / "samB.csv").exists()):
        raise SkipCase(f"needs the private archive ({USAGE_GLOB}) and "
                       f"{SANDBOX}/samA.csv, samB.csv, none of which this "
                       "checkout has")
    return files[0]


# ---------------------------------------------------------------------------
# synthetic-frame builder -- no archive needed at all
# ---------------------------------------------------------------------------
def _toy_frame(start="2025-07-21", ndays=5, night_kw=1.0, day_kw=0.6,
              ev_night_offsets=(), solar_kw_midday=0.0):
    """ndays of 96-interval days starting on a real date, with a constant
    `night_kw` floor during the 1-5am window (quiet_night_floor's own night
    definition) and `day_kw` otherwise, an optional EV spike (>= 2 kW gate) on
    the night(s) at the given day offsets, and optional midday solar."""
    dtr = pd.date_range(start, periods=96 * ndays, freq="15min")
    d = pd.DataFrame({"dt": dtr})
    d["hour"] = d.dt.dt.hour + d.dt.dt.minute / 60
    d["wkend"] = d.dt.dt.date.map(R.off_peak_day)
    d["seas"] = np.where(d.dt.dt.month.isin(sorted(R.SUMMER_MONTHS)), "S", "W")
    d["ym"] = d.dt.dt.to_period("M")
    d["p"] = [R.period_at(ts) for ts in d.dt]

    night_mask = (d.hour >= QNF.NIGHT_START_H) & (d.hour < QNF.NIGHT_END_H)
    cons = np.where(night_mask, night_kw, day_kw) * 0.25
    date0 = d.dt.dt.date.iloc[0]
    for off in ev_night_offsets:
        day = date0 + pd.Timedelta(days=off)
        ev_mask = night_mask & (d.dt.dt.date == day)
        cons = np.where(ev_mask, 3.0 * 0.25, cons)   # 3 kW spike, above the 2 kW gate
    gen = np.zeros(len(d))
    if solar_kw_midday:
        midday = (d.hour >= 10) & (d.hour < 16)
        gen = np.where(midday, solar_kw_midday * 0.25, 0.0)
    d["Consumption"] = cons
    d["Generation"] = gen
    return d


# ---------------------------------------------------------------------------
# (a) _split_floor -- physical allocation, CLAMPED where no solar is metered
# (PR #77 review, finding 2: an earlier version claimed this was an
# unconditional identity; it is not -- leftover is zero-clamped wherever
# Generation == 0, and floor_assumption_violations quantifies the residual)
# ---------------------------------------------------------------------------
@case
def case_split_floor_matches_hand_computation():
    consumption = np.array([0.10, 0.30, 0.00])
    generation = np.array([0.00, 0.00, 0.05])
    reduce_i, leftover_i, new_c, new_g = QNF._split_floor(consumption, generation, 0.20)
    assert list(reduce_i) == [0.10, 0.20, 0.00]
    # interval 0: consumption (0.10) < floor (0.20) but generation == 0 -- no
    # solar exists to free, so leftover is clamped to 0, NOT 0.10
    assert list(leftover_i) == [0.00, 0.00, 0.20]
    assert np.allclose(new_c, [0.00, 0.10, 0.00])
    assert np.allclose(new_g, [0.00, 0.00, 0.25])
    return "hand-computed 3-interval split matches _split_floor's clamped behavior exactly"


@case
def case_split_floor_conserves_energy_only_where_generation_is_metered():
    rng = np.random.default_rng(7)
    consumption = rng.uniform(0, 2, 500)
    generation = rng.uniform(0, 2, 500)
    floor_kwh = 0.3
    reduce_i, leftover_i, new_c, new_g = QNF._split_floor(consumption, generation, floor_kwh)
    has_gen = generation > 0
    # the reduce+leftover==floor identity holds ONLY where generation is
    # actually metered in that interval
    assert np.allclose((reduce_i + leftover_i)[has_gen], floor_kwh)
    # elsewhere (no metered generation), leftover is clamped to zero -- the
    # split may fall SHORT of the floor, never over it
    assert np.all(leftover_i[~has_gen] == 0.0)
    assert np.all((reduce_i + leftover_i) <= floor_kwh + 1e-12)
    assert np.all(reduce_i <= consumption + 1e-12)
    assert np.all(new_c >= -1e-12)
    assert np.allclose(consumption - new_c, reduce_i)
    assert np.allclose(new_g - generation, leftover_i)
    return "500 random intervals: reduce+leftover==floor only where generation>0; clamped to <=floor elsewhere"


@case
def case_floor_assumption_violations_matches_hand_computation():
    """The diagnostic finding 2 asks for: how much energy the constant-floor
    assumption implies but cannot credit as freed export, quantified in kWh
    and dollars, not just silently dropped."""
    d = pd.DataFrame({"seas": ["S", "W"], "p": ["sop", "off"], "hour": [2.0, 20.0]})
    consumption = np.array([0.10, 0.30])   # both < floor (0.20)
    generation = np.array([0.00, 0.05])    # first has no metered solar, second does
    price_map = QNF.price_map_from_rates()
    v = QNF.floor_assumption_violations(d, consumption, generation, 0.20, price_map)
    assert v["intervals"] == 1
    assert v["kwh"] == 0.10
    # hour 2.0 < 6 -- physically impossible for solar
    assert v["intervals_physically_impossible_as_solar"] == 1
    assert v["kwh_physically_impossible_as_solar"] == 0.10
    want_usd = 0.10 * price_map["S_sop"]["export"]
    assert v["usd_dropped_at_export_rate"] == round(want_usd, 2)
    return f"1 violated interval (0.10 kWh, ${v['usd_dropped_at_export_rate']}) matches hand computation"


# ---------------------------------------------------------------------------
# (b) night_floor_series -- full per-night series, high-demand exclusion
# (issue AC1). Field renamed ev_night -> excluded_high_demand (PR #77 review,
# finding 4): the gate fires on any high-power interval, not only an EV.
# ---------------------------------------------------------------------------
@case
def case_night_floor_series_isolates_high_demand_nights_and_reports_every_night():
    d = _toy_frame(ndays=4, night_kw=1.2, day_kw=0.5, ev_night_offsets=(2,))
    daily, stats = QNF.night_floor_series(d)
    assert stats["nights_total"] == 4, "issue AC1: every night in the window must be reported"
    assert stats["excluded_nights"] == 1
    assert stats["quiet_nights"] == 3
    assert stats["median_kw"] == 1.2
    assert stats["excluded_night_fraction"] == round(1 / 4, 4)
    assert "selection_caveat" in stats and "excluded_high_demand" in stats["selection_caveat"]
    excluded_rows = [r for r in daily if r["excluded_high_demand"]]
    assert len(excluded_rows) == 1 and excluded_rows[0]["median_kw"] is None, \
        "an excluded night must be null, not zeroed or silently averaged in"
    quiet_rows = [r for r in daily if not r["excluded_high_demand"]]
    assert all(r["median_kw"] == 1.2 for r in quiet_rows)
    return "4-night toy frame: 1 high-demand night excluded, 3 quiet nights median 1.2 kW, full daily series returned"


@case
def case_excluded_high_demand_field_name_is_causally_neutral():
    """Finding 4's actual complaint: the field must not assert a CAUSE (an EV
    charged) when it only measures an EFFECT (a high-power interval occurred).
    A non-EV high-demand event (e.g. a dryer) must trip the identical gate,
    and the row's own keys must carry no EV-specific naming."""
    d = _toy_frame(ndays=2, night_kw=1.0, day_kw=0.5)
    # simulate a non-EV high-demand night by directly perturbing one interval,
    # not via the EV-shaped ev_night_offsets helper
    night_idx = d.index[(d.hour >= QNF.NIGHT_START_H) & (d.hour < QNF.NIGHT_END_H)]
    d.loc[night_idx[0], "Consumption"] = 2.5 * 0.25  # a dryer-shaped spike, not an EV
    daily, stats = QNF.night_floor_series(d)
    assert stats["excluded_nights"] == 1
    excluded = [r for r in daily if r["excluded_high_demand"]][0]
    # the row's OWN keys say WHAT was measured (a high-power interval), never WHY
    assert set(excluded) == {"date", "excluded_high_demand", "median_kw", "within_night_std_kw"}
    assert not any("ev" in key.lower() for key in excluded)
    return "a non-EV high-demand spike trips the same causally-neutral gate as an EV would"


@case
def case_night_floor_series_within_night_std_matches_numpy():
    d = _toy_frame(ndays=1, night_kw=1.0, day_kw=0.5)
    # perturb two of the sixteen 1-5am intervals so the within-night std is nonzero
    night_idx = d.index[(d.hour >= 1) & (d.hour < 5)]
    d.loc[night_idx[0], "Consumption"] = 1.5 * 0.25
    d.loc[night_idx[1], "Consumption"] = 0.5 * 0.25
    daily, stats = QNF.night_floor_series(d)
    kws = (d.loc[night_idx, "Consumption"] * 4.0).values
    want_std = round(float(np.std(kws, ddof=0)), 4)
    assert daily[0]["within_night_std_kw"] == want_std
    assert stats["cycling_within_night_std_kw_median"] == want_std
    return f"within-night std {want_std} kW matches numpy's ddof=0 std exactly"


# ---------------------------------------------------------------------------
# (c) method (a): hour-by-hour against the marginal price map
# ---------------------------------------------------------------------------
@case
def case_price_method_a_matches_hand_computation():
    d = pd.DataFrame({"seas": ["S", "S", "W"], "p": ["on", "sop", "off"],
                      "Consumption": [1., 2., 0.], "Generation": [0., 0., 0.]})
    reduce_i = np.array([1.0, 2.0, 0.0])
    leftover_i = np.array([0.0, 0.5, 3.0])
    price_map = QNF.price_map_from_rates()
    got = QNF.price_method_a(d, price_map, reduce_i, leftover_i)
    want_avoided = 1.0 * price_map["S_on"]["import"] + 2.0 * price_map["S_sop"]["import"]
    want_displaced = 0.5 * price_map["S_sop"]["export"] + 3.0 * price_map["W_off"]["export"]
    assert got["avoided_import_usd"] == round(want_avoided, 2)
    assert got["displaced_export_usd"] == round(want_displaced, 2)
    assert got["total_usd"] == round(want_avoided + want_displaced, 2)
    return "3-row hand computation matches price_method_a's bucketed sum exactly"


@case
def case_price_map_from_rates_matches_allin_and_credit():
    pm = QNF.price_map_from_rates()
    for s in QNF.SEASONS:
        for p in QNF.PERIODS:
            key = f"{s}_{p}"
            assert pm[key]["import"] == round(R.allin(s, p), 4)
            assert pm[key]["export"] == round(R.credit(s, p), 4)
    return "price_map_from_rates reproduces rates.allin()/rates.credit() for all 6 cells"


# ---------------------------------------------------------------------------
# (d) method (b): counterfactual re-bill, and the telescoping identity
# ---------------------------------------------------------------------------
@case
def case_price_method_b_telescopes_exactly():
    d = _toy_frame(ndays=10, night_kw=1.0, day_kw=1.5, solar_kw_midday=3.0)
    consumption = d.Consumption.values.astype(float)
    generation = d.Generation.values.astype(float)
    reduce_i, leftover_i, _, _ = QNF._split_floor(consumption, generation, 0.25)
    method_b, new_c, new_g = QNF.price_method_b(d, consumption, generation, reduce_i, leftover_i)
    assert round(method_b["avoided_import_usd"] + method_b["displaced_export_usd"], 2) == \
           method_b["total_usd"], "avoided_import + displaced_export must telescope to total"
    assert round(method_b["baseline_bill_usd"] - method_b["counterfactual_bill_usd"], 2) == \
           method_b["total_usd"]
    assert np.allclose(new_c, consumption - reduce_i)
    assert np.allclose(new_g, generation + leftover_i)
    return "10-day toy frame: method (b)'s three-bill telescoping identity holds exactly"


def _no_flip_leftover_fixture(ndays=20):
    """A fixture with metered solar (so leftover > 0 somewhere) where EVERY
    (month, season, period) bucket stays net-POSITIVE both before and after
    the floor is removed -- ZERO sign flips -- by keeping the 'off' bucket's
    morning hours (6-10am, no solar) heavily import-dominant so the bucket's
    MONTHLY TOTAL stays strongly positive even though its afternoon slice
    (14-16, where solar overlaps) goes locally negative in a few intervals.
    This is the PR #77 reviewer's own counterexample shape: leftover present,
    zero flips, and (per case_reconciliation_gap_is_explained_by_pcia_not_
    sign_flips below) a nonzero gap that only the PCIA mechanism predicts."""
    dtr = pd.date_range("2025-07-21", periods=96 * ndays, freq="15min")
    d = pd.DataFrame({"dt": dtr})
    d["hour"] = d.dt.dt.hour + d.dt.dt.minute / 60
    d["wkend"] = d.dt.dt.date.map(R.off_peak_day)
    d["seas"] = np.where(d.dt.dt.month.isin(sorted(R.SUMMER_MONTHS)), "S", "W")
    d["ym"] = d.dt.dt.to_period("M")
    d["p"] = [R.period_at(ts) for ts in d.dt]

    hour = d.hour.values
    night_mask = (hour >= QNF.NIGHT_START_H) & (hour < QNF.NIGHT_END_H)
    morning_off_mask = (hour >= 6) & (hour < 10)     # off period, no solar
    afternoon_off_mask = (hour >= 14) & (hour < 16)  # off period, overlaps solar

    cons_kw = np.full(len(d), 0.5)
    cons_kw = np.where(night_mask, 2.0, cons_kw)
    cons_kw = np.where(morning_off_mask, 4.0, cons_kw)
    cons_kw = np.where(afternoon_off_mask, 0.2, cons_kw)
    gen_kw = np.where(afternoon_off_mask, 1.5, 0.0)

    d["Consumption"] = cons_kw * 0.25
    d["Generation"] = gen_kw * 0.25
    return d


@case
def case_reconciliation_gap_is_explained_by_pcia_not_sign_flips():
    """THE discriminating test (PR #77 review, finding 1): falsifies the OLD
    (wrong) sign-flip-only explanation and confirms the CORRECTED (PCIA)
    mechanism, the same way a bug fix is proven by reverting and reproducing
    the original failure.

    Fixture: metered solar present (leftover > 0), but EVERY bucket stays
    net-positive throughout -- zero sign flips anywhere.

    Under the OLD explanation ("the entire reconciliation gap traces to
    buckets where the two sign conventions disagree"), zero flips implies the
    gap should be ~0. It is not: this assertion is the one that would have
    caught the bug, and it FAILS the old theory outright.

    Under the CORRECTED explanation (gap_decomposition's PCIA effect), the
    predicted pcia_effect_usd matches the actual gap_usd almost exactly (the
    sign-flip residual must be ~0 too, since there are no flips to produce
    one) -- this assertion PASSES."""
    d = _no_flip_leftover_fixture()
    consumption = d.Consumption.values.astype(float)
    generation = d.Generation.values.astype(float)
    reduce_i, leftover_i, _, _ = QNF._split_floor(consumption, generation, 0.25)  # 1 kW floor
    assert leftover_i.sum() > 0, "fixture must actually produce some leftover (displaced export)"

    price_map = QNF.price_map_from_rates()
    method_a = QNF.price_method_a(d, price_map, reduce_i, leftover_i)
    method_b, new_c, new_g = QNF.price_method_b(d, consumption, generation, reduce_i, leftover_i)
    flips, flipped_kwh = QNF.sign_flip_buckets(d, consumption, generation, new_c, new_g)
    assert flips == [], f"fixture must have zero sign flips to discriminate the two theories, got {flips}"

    gap_usd = method_a["total_usd"] - method_b["total_usd"]

    # --- proves the OLD (sign-flip-only) explanation FALSE on this fixture ---
    old_theory_predicted_gap = 0.0  # "the gap traces ENTIRELY to sign flips"; there are none
    assert abs(gap_usd - old_theory_predicted_gap) > 0.10, (
        f"the OLD sign-flip-only explanation predicts gap=0 with zero flips, but the "
        f"actual gap is ${gap_usd:.2f} -- if this assertion ever fails (gap collapses "
        "to ~0), the fixture has stopped discriminating between the two theories and "
        "must be revisited, not the code")

    # --- proves the CORRECTED (PCIA) explanation TRUE on the same fixture ---
    decomposition = QNF.gap_decomposition(d, consumption, generation, new_c, new_g,
                                          reduce_i, leftover_i)
    assert decomposition["leftover_in_still_net_positive_buckets_kwh"] > 0, \
        "the fixture's whole point is leftover sitting inside a still-net-positive bucket"
    assert abs(gap_usd - decomposition["pcia_effect_usd"]) < 0.01, (
        f"the CORRECTED PCIA-based explanation predicts gap=${decomposition['pcia_effect_usd']}, "
        f"actual gap is ${gap_usd:.2f} -- these must match closely since there are no "
        "sign flips to contribute a residual")
    sign_flip_residual = gap_usd - decomposition["pcia_effect_usd"]
    assert abs(sign_flip_residual) < 0.01, "zero flips must mean ~zero sign-flip residual"

    return (f"zero sign flips, leftover={leftover_i.sum():.1f} kWh, gap=${gap_usd:.2f}: "
           f"OLD theory predicted $0.00 (falsified), PCIA theory predicted "
           f"${decomposition['pcia_effect_usd']} (confirmed)")


@case
def case_sign_flip_residual_tracks_actual_flips():
    """Complements the discriminating test above: when a bucket's sign DOES
    flip, sign_flip_residual_usd (gap - pcia_effect) must become the larger,
    materially nonzero term it is documented to be -- not asserting merely
    that SOME gap exists (which the PCIA mechanism alone can already produce
    with zero flips, as the case above shows), but that the RESIDUAL
    specifically responds to the flip."""
    d = _toy_frame(ndays=10, night_kw=0.1, day_kw=0.3, solar_kw_midday=1.0)
    consumption = d.Consumption.values.astype(float)
    generation = d.Generation.values.astype(float)
    reduce_i, leftover_i, _, _ = QNF._split_floor(consumption, generation, 0.25)  # 1 kW floor
    price_map = QNF.price_map_from_rates()
    method_a = QNF.price_method_a(d, price_map, reduce_i, leftover_i)
    method_b, new_c, new_g = QNF.price_method_b(d, consumption, generation, reduce_i, leftover_i)
    flips, flipped_kwh = QNF.sign_flip_buckets(d, consumption, generation, new_c, new_g)
    assert len(flips) >= 1, "expected at least one bucket to flip sign in this fixture"
    assert flipped_kwh > 0

    gap_usd = method_a["total_usd"] - method_b["total_usd"]
    decomposition = QNF.gap_decomposition(d, consumption, generation, new_c, new_g,
                                          reduce_i, leftover_i)
    sign_flip_residual = gap_usd - decomposition["pcia_effect_usd"]
    assert abs(sign_flip_residual) > 0.01, (
        "a real sign flip should leave a nonzero residual after subtracting "
        "the PCIA effect")
    return (f"{len(flips)} bucket(s) flipped sign ({flipped_kwh} kWh): PCIA effect "
           f"${decomposition['pcia_effect_usd']}, sign-flip residual "
           f"${sign_flip_residual:.2f}, total gap ${gap_usd:.2f}")


# ---------------------------------------------------------------------------
# (e) sensitivity ($/yr per 100 W)
# ---------------------------------------------------------------------------
@case
def case_sensitivity_steps_are_internally_consistent():
    d = _toy_frame(ndays=15, night_kw=1.0, day_kw=1.5, solar_kw_midday=2.5)
    consumption = d.Consumption.values.astype(float)
    generation = d.Generation.values.astype(float)
    sens = QNF.sensitivity_per_100w(d, consumption, generation, floor_kw_measured=1.0)
    steps = sens["steps"]
    assert steps[0]["reduction_w"] == QNF.STEP_W
    assert steps[-1]["reduction_w"] == QNF.MAX_REDUCTION_W
    # marginal_usd_per_100w must equal the running difference of annual_savings_usd
    prev = 0.0
    for s in steps:
        # tolerance, not exact equality: the script computes each step's
        # marginal from FULL-PRECISION savings figures, while this
        # recomputation chains already-ROUNDED annual_savings_usd values, so
        # rounding can compound by a cent over many steps
        assert abs(s["marginal_usd_per_100w"] - round(s["annual_savings_usd"] - prev, 2)) <= 0.01
        prev = s["annual_savings_usd"]
    at_current = sens["usd_per_100w_at_current_floor"]
    # The published rate is the ladder's FIRST rung -- the first 100 W taken
    # off the floor as measured -- never a rung selected by the floor's level
    # (issue #173). The level itself is recorded on measured_floor_w, which
    # indexes nothing.
    assert "floor_w_used" not in at_current, (
        "`floor_w_used` is the retired key that indexed the ladder by floor LEVEL")
    assert at_current["reduction_w"] == steps[0]["reduction_w"] == QNF.STEP_W
    assert at_current["value_usd"] == steps[0]["marginal_usd_per_100w"]
    assert sens["measured_floor_w"] == 1000, "1.0 kW floor, recorded as a level in watts"
    return (f"{len(steps)} sensitivity steps, marginal figures reproduce the running "
           "difference exactly, and the at-floor rate is the first rung's marginal")


@case
def case_sensitivity_at_current_floor_is_the_first_rung_not_the_floor_level():
    """The ladder's axis is WATTS REMOVED, not a resulting floor LEVEL, so the
    rate a household standing at its measured floor faces is the ladder's FIRST
    rung -- steps[0], the first 100 W it strips.

    `steps[i].reduction_w` counts watts SUBTRACTED from the floor as measured.
    The 100 W rung is the first 100 W taken off that floor; the 1000 W rung is
    the tenth such slice, priced for a household that already stripped 900 W.
    Those are opposite ends of one curve. `usd_per_100w_at_current_floor`
    therefore reads steps[0], and the measured floor's own level lives on the
    separate `measured_floor_w` key, where it indexes no rung at all.

    This case replaces one that asserted the opposite: it required a 0.847 kW
    floor to resolve to the 800 W rung, mapping the LEVEL onto the removal
    axis, and so held issue #173's defect in place. The tell of that mapping is
    checked directly here -- under it a household with a DEEPER floor is handed
    a LOWER rate for its next 100 W, because the deeper level indexed a later,
    cheaper rung. Two different floors, one ladder, one first-rung rate."""
    d = _toy_frame(ndays=10, night_kw=1.0, day_kw=1.0)
    consumption = d.Consumption.values.astype(float)
    generation = d.Generation.values.astype(float)
    shallow = QNF.sensitivity_per_100w(d, consumption, generation, floor_kw_measured=0.847)
    deep = QNF.sensitivity_per_100w(d, consumption, generation, floor_kw_measured=1.03)
    for label, sens in (("0.847 kW floor", shallow), ("1.03 kW floor", deep)):
        at = sens["usd_per_100w_at_current_floor"]
        assert "floor_w_used" not in at, (
            f"{label}: `floor_w_used` is the retired key that indexed the ladder by "
            "floor LEVEL; the axis is watts REMOVED (issue #173)")
        first = min(sens["steps"], key=lambda s: s["reduction_w"])
        assert at["reduction_w"] == first["reduction_w"] == QNF.STEP_W, (
            f"{label}: the at-floor rate must come from the ladder's smallest rung "
            f"({first['reduction_w']} W), but it is published at {at['reduction_w']} W")
        assert at["value_usd"] == first["marginal_usd_per_100w"], (
            f"{label}: published ${at['value_usd']} is not the first rung's marginal "
            f"${first['marginal_usd_per_100w']}")
    # the floor LEVEL is recorded exactly, on its own key, and is not rounded
    # onto a rung of the removal ladder
    assert shallow["measured_floor_w"] == 847, shallow["measured_floor_w"]
    assert deep["measured_floor_w"] == 1030, deep["measured_floor_w"]
    # the defect's signature: a deeper floor must not buy a cheaper next 100 W
    shallow_rate = shallow["usd_per_100w_at_current_floor"]["value_usd"]
    deep_rate = deep["usd_per_100w_at_current_floor"]["value_usd"]
    assert shallow_rate == deep_rate, (
        f"a 0.847 kW floor is quoted ${shallow_rate}/100 W and a 1.03 kW floor "
        f"${deep_rate}/100 W on the same ladder; a deeper floor buying a different "
        "next-100 W rate is the level-onto-removal mapping issue #173 removed")
    return (f"both a 0.847 kW and a 1.03 kW floor draw the at-floor rate from the "
           f"{QNF.STEP_W} W rung (${shallow_rate}/100 W), and each floor's level is "
           "kept on measured_floor_w")


@case
def case_published_sensitivity_rate_is_pinned_to_the_step_it_is_drawn_from():
    """Issue #173 AC5: pin the relationship between the PUBLISHED $/100 W rate
    and the ladder step it is drawn from, in the committed artifact itself.

    The case above proves the generator computes the right rung; this proves
    the artifact the report quotes still carries it. The defect that made both
    necessary was not an arithmetic error -- every rung's marginal was correct
    -- it was the artifact naming the wrong rung as "the rate at the current
    floor", which no per-step check could see.

    Also pins the three fields that make that naming readable: which rungs the
    metered load can actually reach (`exceeds_measured_floor`), the marginal
    spread over the reachable rungs and over the whole ladder
    (`marginal_range`), and the measured floor level the flags are cut at
    (`measured_floor_w`, which must be the night floor's own median)."""
    if not ARTIFACT.exists():
        raise SkipCase(f"{ARTIFACT} not committed in this checkout")
    doc = json.loads(ARTIFACT.read_text())
    sens = doc["sensitivity_per_100w"]
    steps = sens["steps"]
    at = sens["usd_per_100w_at_current_floor"]
    by_reduction = {s["reduction_w"]: s for s in steps}
    assert len(by_reduction) == len(steps), "the ladder repeats a reduction_w"

    # (1) the published rate IS the marginal of the step it names
    assert "floor_w_used" not in at, (
        "`floor_w_used` indexed the ladder by floor LEVEL; the axis is watts "
        "REMOVED and the key is `reduction_w` (issue #173)")
    assert at["reduction_w"] in by_reduction, (
        f"the published rate names a {at['reduction_w']} W removal that is not a rung: "
        f"{sorted(by_reduction)}")
    drawn_from = by_reduction[at["reduction_w"]]
    assert at["value_usd"] == drawn_from["marginal_usd_per_100w"], (
        f"the published ${at['value_usd']}/100 W is not the "
        f"{at['reduction_w']} W rung's marginal ${drawn_from['marginal_usd_per_100w']}")

    # (2) and that step is the ladder's SMALLEST rung -- the first 100 W off
    # the floor as it stands, which is what a household at its own floor asks
    assert at["reduction_w"] == min(by_reduction), (
        f"the at-floor rate is published at the {at['reduction_w']} W rung, which prices "
        f"a household that already stripped {at['reduction_w'] - min(by_reduction)} W; the "
        f"rate at the measured floor is the {min(by_reduction)} W rung's")

    # (3) both marginal ranges reproduce from the rungs they claim to cover.
    # The reachable block is optional BY CONTRACT -- the generator publishes it
    # as null when no rung sits at or below the measured floor, rather than
    # naming a rung its own exceeds_measured_floor flag calls unreachable -- so
    # the pairing of block against rungs is checked in the sibling case below,
    # which covers both states. Here it is read only when it is there.
    reachable = [s for s in steps if not s["exceeds_measured_floor"]]
    rng = sens["marginal_range"]
    ranges = [("full_ladder", steps)]
    if rng.get("reachable") is not None:
        ranges.insert(0, ("reachable", reachable))
    for name, rungs in ranges:
        block = rng[name]
        lo = min(rungs, key=lambda s: s["marginal_usd_per_100w"])
        hi = max(rungs, key=lambda s: s["marginal_usd_per_100w"])
        assert block["min_usd"] == lo["marginal_usd_per_100w"], (name, block, lo)
        assert block["min_at_reduction_w"] == lo["reduction_w"], (name, block, lo)
        assert block["max_usd"] == hi["marginal_usd_per_100w"], (name, block, hi)
        assert block["max_at_reduction_w"] == hi["reduction_w"], (name, block, hi)
    if rng.get("reachable") is not None:
        assert rng["reachable"]["through_reduction_w"] == reachable[-1]["reduction_w"], rng
        # the reachable fit is published beside the full-ladder one, so a reader
        # is never left with only the figure the unreachable rungs pull down.
        # It is null when one rung cannot be fitted, which is a different fact
        # from "absent", so None is allowed and a string is not (issue #264:
        # usd_per_100w_general_average IS the reachable-only fit now; the
        # full-ladder fit moved to usd_per_100w_full_ladder_average).
        slope = sens["usd_per_100w_general_average"]["value_usd"]
        assert slope is None or isinstance(slope, (int, float)), slope

    # (4) the flag is exactly the arithmetic it stands for
    floor_w = sens["measured_floor_w"]
    flagged = {s["reduction_w"] for s in steps if s["exceeds_measured_floor"]}
    expected = {s["reduction_w"] for s in steps if s["reduction_w"] > floor_w}
    assert flagged == expected, (
        f"exceeds_measured_floor is set on {sorted(flagged)} W but the rungs above the "
        f"{floor_w} W measured floor are {sorted(expected)} W")

    # (5) that floor is the night floor's own measured median, in watts
    median_kw = doc["night_floor"]["median_kw"]
    assert floor_w == int(round(median_kw * 1000)), (
        f"sensitivity_per_100w.measured_floor_w is {floor_w} W but night_floor.median_kw "
        f"is {median_kw} kW; the ladder is being cut at a floor the measurement never gave")
    return (f"the published ${at['value_usd']}/100 W is the {at['reduction_w']} W rung's own "
           f"marginal and that rung is the ladder's smallest; both marginal ranges, all "
           f"{len(steps)} exceeds_measured_floor flags and the {floor_w} W floor reproduce")


@case
def case_every_rung_publishes_the_delivery_it_actually_achieved():
    """Issue #173, adversarial review: the ladder's marginal falls along the
    rungs, and the report reads that fall to the household. Most of it is not
    tariff curvature -- it is energy the re-bill never removed.

    `_split_floor` holds each interval's requested reduction to THAT
    INTERVAL's own metered import, and the measured floor is a MEDIAN, so
    every rung asks for more than some intervals hold and the shortfall is
    dropped rather than credited. Each step therefore publishes what it asked
    for, what it delivered, what it dropped, and its own slice's delivery
    ratio, so the fall can be read for what it is.

    Those four fields are what the artifact's own `marginal_range.note` and
    `linearity_note` now assert to the reader, and nothing else in this suite
    would notice if they were dropped, faked flat, or left as a copy of the
    request. This case pins them:

      (1) every step carries all four
      (2) dropped = requested - delivered on every step
      (3) delivered <= requested on every step -- the clamp can only remove
          energy, never invent it
      (4) the ratio is a real fraction that never RISES along the ladder, and
          reproduces from the successive `delivered_kwh` themselves
      (5) it starts effectively whole and is materially short by the deepest
          rung the floor can reach, which is the property that makes the
          reachable/full_ladder split mean anything
      (6) `marginal_range.reachable` is published exactly when some rung is
          reachable -- never a block naming a rung the flags call unreachable

    Tolerances, not equality, wherever the artifact rounds: the energies are
    stored at 2 dp and the ratios at 4 dp, so a recomputation off the stored
    figures lands within rounding of the generator's full-precision value and
    not on it."""
    if not ARTIFACT.exists():
        raise SkipCase(f"{ARTIFACT} not committed in this checkout")
    doc = json.loads(ARTIFACT.read_text())
    sens = doc["sensitivity_per_100w"]
    steps = sorted(sens["steps"], key=lambda s: s["reduction_w"])
    assert len(steps) >= 2, f"a one-rung ladder cannot show a fall: {steps}"

    # (1) every step carries the four delivery fields
    fields = ("requested_kwh", "delivered_kwh", "dropped_kwh",
              "marginal_delivery_ratio")
    for s in steps:
        missing = [f for f in fields if f not in s]
        assert not missing, (
            f"the {s['reduction_w']} W rung publishes no {missing}; without them the "
            "marginal's fall along the ladder reads as tariff curvature, which is what "
            "it mostly is not")

    prev_delivered = 0.0
    prev_requested = 0.0
    prev_ratio = None
    for s in steps:
        w = s["reduction_w"]
        req, dlv, drop = s["requested_kwh"], s["delivered_kwh"], s["dropped_kwh"]
        ratio = s["marginal_delivery_ratio"]

        # (2) the drop is the arithmetic it stands for, not an independent
        # figure that can drift from the pair it is differenced out of
        assert abs(drop - (req - dlv)) <= 0.02, (
            f"the {w} W rung drops {drop} kWh but requested {req} and delivered {dlv}, a "
            f"shortfall of {req - dlv:.2f} kWh")

        # (3) the clamp only ever removes energy. A rung delivering more than
        # it asked for would mean the re-bill credited energy the meter never
        # recorded, which is the error CLAUDE.md section 1b exists to stop.
        assert dlv <= req + 0.01, (
            f"the {w} W rung delivered {dlv} kWh against a {req} kWh request; the split "
            "clamps to metered import and cannot invent energy")
        assert drop >= -0.01, f"the {w} W rung drops {drop} kWh, a negative shortfall"

        # (4) the ratio is a real fraction of ITS OWN slice's request, and it
        # reproduces from the successive delivered_kwh. Recomputing it is what
        # makes a constant stand-in fail: a flat ratio cannot be differenced
        # back out of a delivered series that flattens.
        assert 0 < ratio <= 1.001, (
            f"the {w} W rung's marginal_delivery_ratio is {ratio}, not a fraction of the "
            "slice it asks for")
        slice_req = req - prev_requested
        assert slice_req > 0, (
            f"the {w} W rung asks for {req} kWh against the previous rung's "
            f"{prev_requested} kWh; the ladder must ask for more at each step")
        recomputed = (dlv - prev_delivered) / slice_req
        assert abs(recomputed - ratio) <= 2e-4, (
            f"the {w} W rung publishes marginal_delivery_ratio {ratio} but its own "
            f"delivered_kwh series gives {recomputed:.4f}; the ratio is measured off the "
            "split, not declared beside it")
        if prev_ratio is not None:
            assert ratio <= prev_ratio, (
                f"the {w} W slice delivers {ratio} of its request against the previous "
                f"slice's {prev_ratio}; each successive 100 W reaches further under the "
                "metered import, so its delivery cannot improve")
        prev_delivered, prev_requested, prev_ratio = dlv, req, ratio

    # (5) the ladder starts effectively whole and ends materially short over
    # the rungs this floor can reach. Bands, not the artifact's current 0.9999
    # and 0.9259, so ordinary data drift does not fail the case -- but wide
    # enough that removing the clamp (every ratio 1.0) or faking the field
    # constant (first == deepest) fails it.
    reachable = [s for s in steps if not s["exceeds_measured_floor"]]
    first = steps[0]
    assert first["marginal_delivery_ratio"] >= 0.99, (
        f"the first {first['reduction_w']} W off the floor delivers only "
        f"{first['marginal_delivery_ratio']} of its request; the published at-floor rate "
        "is quoted as the rate for that slice and would be a diluted figure")
    if len(reachable) >= 2:
        deepest = reachable[-1]
        assert deepest["marginal_delivery_ratio"] <= 0.96, (
            f"the deepest reachable rung ({deepest['reduction_w']} W) delivers "
            f"{deepest['marginal_delivery_ratio']} of its request, effectively all of it; "
            "either the clamp is no longer applied or the ratio is a stand-in, and the "
            "reachable range then reads as tariff curvature it is not")

    # (6) the reachable block is published exactly when a rung is reachable.
    # An earlier fallback published a one-rung block for a floor under the
    # smallest rung, naming a rung the same step's own exceeds_measured_floor
    # flag declared unreachable. Both directions are checked: a block with no
    # reachable rung, and reachable rungs with no block.
    rng = sens["marginal_range"]
    block = rng.get("reachable")
    if reachable:
        assert block is not None, (
            f"{len(reachable)} rungs sit at or below the {sens['measured_floor_w']} W "
            "measured floor but marginal_range publishes no reachable block")
        lo = min(reachable, key=lambda s: s["marginal_usd_per_100w"])
        hi = max(reachable, key=lambda s: s["marginal_usd_per_100w"])
        assert block["min_usd"] == lo["marginal_usd_per_100w"], (block, lo)
        assert block["min_at_reduction_w"] == lo["reduction_w"], (block, lo)
        assert block["max_usd"] == hi["marginal_usd_per_100w"], (block, hi)
        assert block["max_at_reduction_w"] == hi["reduction_w"], (block, hi)
        assert block["through_reduction_w"] == reachable[-1]["reduction_w"], block
        worst = min(reachable, key=lambda s: s["marginal_delivery_ratio"])
        assert block["min_marginal_delivery_ratio"] == worst["marginal_delivery_ratio"], (
            block, worst)
        assert block["min_marginal_delivery_ratio_at_reduction_w"] == worst["reduction_w"], (
            block, worst)
    else:
        assert block is None, (
            f"marginal_range publishes a reachable block {block} while every rung is "
            f"flagged above the {sens['measured_floor_w']} W measured floor; the block "
            "would name a rung its own exceeds_measured_floor flag calls unreachable")

    dropped_total = sum(s["dropped_kwh"] for s in steps)
    return (f"all {len(steps)} rungs publish requested/delivered/dropped kWh that add up, "
            f"a delivery ratio that reproduces off delivered_kwh and never rises "
            f"({steps[0]['marginal_delivery_ratio']} down to "
            f"{steps[-1]['marginal_delivery_ratio']}, {dropped_total:,.0f} kWh dropped "
            f"across the ladder), and marginal_range.reachable is "
            f"{'published for ' + str(len(reachable)) + ' reachable rungs' if reachable else 'null'}")


@case
def case_general_average_and_linearity_note_are_reachable_only_not_full_ladder():
    """Issue #264: MAX_REDUCTION_W (1,200 W) deliberately overshoots the
    measured floor (~1,030 W) with headroom, so two of the ladder's twelve
    rungs (1,100 W, 1,200 W) ask for more removal than the floor holds.
    Before this fix, `usd_per_100w_general_average` and `linearity_note` fit
    and reported deviation across ALL twelve rungs under names that did not
    say so -- a fit silently averaged in energy `_split_floor` cannot deliver.

    This case pins the fix as a RECOMPUTATION, not a name or prose check: it
    rebuilds the reachable-only fit and the full-ladder fit directly from
    `steps` and asserts each published field matches the rung set its own
    name promises. A regression that widens `usd_per_100w_general_average`
    back across the floor -- refitting it over all twelve rungs even if the
    note text is left untouched -- reproduces the full-ladder slope instead
    of the reachable one, and this case catches the mismatch because it does
    not trust the note's prose; it recomputes from the same `steps` the
    generator itself fit.

    Also pins that `usd_per_100w_full_ladder_average` and
    `linearity_note_full_ladder` exist, are fit over the WHOLE ladder, and
    that both full-ladder fields' own notes name how many rungs exceed the
    measured floor -- "no published field fits above-floor rungs without
    saying so in its own name or note" (issue #264 AC1)."""
    if not ARTIFACT.exists():
        raise SkipCase(f"{ARTIFACT} not committed in this checkout")
    doc = json.loads(ARTIFACT.read_text())
    sens = doc["sensitivity_per_100w"]
    steps = sorted(sens["steps"], key=lambda s: s["reduction_w"])
    floor_w = sens["measured_floor_w"]

    reachable = [s for s in steps if not s["exceeds_measured_floor"]]
    above = [s for s in steps if s["exceeds_measured_floor"]]
    assert reachable and all(s["reduction_w"] <= floor_w for s in reachable), (
        "the reachable fit's rung set must have max reduction_w <= the "
        f"measured floor ({floor_w} W): {[s['reduction_w'] for s in reachable]}")
    assert above, (
        "this fixture's ladder has no rung above the measured floor; the "
        "distinction this case exists to pin cannot be exercised on it")

    def _fit_slope(rungs):
        ws = np.array([s["reduction_w"] for s in rungs], dtype=float)
        sv = np.array([s["annual_savings_usd"] for s in rungs], dtype=float)
        slope, _ = np.polyfit(ws, sv, 1)
        return round(float(slope) * 100, 2)

    # (1) usd_per_100w_general_average is fit over the REACHABLE rungs only --
    # the regression this case exists to catch: a fit that silently widens
    # back to the full ladder reproduces f_slope below, not r_slope.
    r_slope = _fit_slope(reachable) if len(reachable) >= 2 else None
    f_slope = _fit_slope(steps)
    published_general = sens["usd_per_100w_general_average"]["value_usd"]
    assert published_general == r_slope, (
        f"usd_per_100w_general_average.value_usd is {published_general} but "
        f"refitting the reachable rungs alone "
        f"({[s['reduction_w'] for s in reachable]}) gives {r_slope}; the field "
        "has widened back across the measured floor")
    assert published_general != f_slope, (
        f"usd_per_100w_general_average.value_usd ({published_general}) equals "
        f"the full-ladder slope ({f_slope}); the reachable/full split this "
        "issue requires has collapsed back into one number")

    # (2) usd_per_100w_full_ladder_average is fit over EVERY rung, published
    # under a name that says so.
    full = sens.get("usd_per_100w_full_ladder_average")
    assert full is not None, (
        "usd_per_100w_full_ladder_average is missing; the full-ladder fit "
        "must be published under a name that says so (issue #264 AC1)")
    assert full["value_usd"] == f_slope, (
        f"usd_per_100w_full_ladder_average.value_usd is {full['value_usd']} but "
        f"refitting all {len(steps)} rungs gives {f_slope}")

    # (3) both full-ladder fields' own NOTES name the extent -- how many rungs
    # exceed the measured floor -- not just the field name.
    note = full["note"]
    assert str(len(above)) in note and "measured floor" in note, (
        f"usd_per_100w_full_ladder_average.note does not name the {len(above)} "
        f"rung(s) that exceed the measured floor: {note!r}")
    ll_full = sens.get("linearity_note_full_ladder")
    assert ll_full is not None, (
        "linearity_note_full_ladder is missing; the full-ladder deviation "
        "must be published under a name that says so (issue #264 AC1)")
    assert str(len(above)) in ll_full and "measured floor" in ll_full, (
        f"linearity_note_full_ladder does not name the {len(above)} rung(s) "
        f"above the measured floor: {ll_full!r}")

    return (f"usd_per_100w_general_average (${published_general}) matches a "
            f"recomputed fit over the {len(reachable)} reachable rungs alone "
            f"and differs from usd_per_100w_full_ladder_average "
            f"(${full['value_usd']}, all {len(steps)} rungs); both full-ladder "
            f"fields name the {len(above)} rungs that exceed the "
            f"{floor_w} W measured floor in their own note")


# ---------------------------------------------------------------------------
# (f) battery interaction -- computed, not asserted (issue AC5)
# ---------------------------------------------------------------------------
@case
def case_battery_interaction_delta_matches_its_own_two_marginals():
    d = _toy_frame(ndays=30, night_kw=1.0, day_kw=1.2, solar_kw_midday=2.0)
    consumption = d.Consumption.values.astype(float)
    generation = d.Generation.values.astype(float)
    reduce_i, leftover_i, new_c, new_g = QNF._split_floor(consumption, generation, 0.25)
    result = QNF.battery_interaction(d, consumption, generation, new_c, new_g)
    # tolerance, not exact equality: delta_usd is rounded from full-precision
    # marginals, while this recomputation differences the already-rounded
    # dollar figures, which can differ from the full-precision delta by a cent
    recomputed = result["reduced_floor_battery_marginal_usd"] - result["baseline_battery_marginal_usd"]
    assert abs(round(recomputed, 2) - result["delta_usd"]) <= 0.01
    if result["delta_usd"] < 0:
        assert "SHRINKS" in result["direction"]
    elif result["delta_usd"] > 0:
        assert "GROWS" in result["direction"]
    return (f"battery marginal ${result['baseline_battery_marginal_usd']} -> "
           f"${result['reduced_floor_battery_marginal_usd']} "
           f"(delta ${result['delta_usd']}), direction sentence matches the sign")


@case
def case_steady_state_battery_conserves_energy():
    """_steady_state_battery must return a series whose battery throughput
    satisfies run_batt's own energy-conservation identity (already enforced
    inside run_batt, but this confirms the iteration converges rather than
    raising SystemExit on ordinary data)."""
    d = _toy_frame(ndays=20, night_kw=1.0, day_kw=1.0, solar_kw_midday=2.0)
    consumption = d.Consumption.values.astype(float)
    generation = d.Generation.values.astype(float)
    imp2, exp2 = QNF._steady_state_battery(d, consumption, generation)
    assert len(imp2) == len(d) and len(exp2) == len(d)
    assert np.all(imp2 >= -1e-9) and np.all(exp2 >= -1e-9)
    return "steady-state battery iteration converges on a 20-day toy frame with no error"


# ---------------------------------------------------------------------------
# (g) confidence labels distinguish measured load from attested cause (AC6)
# ---------------------------------------------------------------------------
@case
def case_confidence_labels_distinguish_measured_from_attested():
    labels = QNF.confidence_labels()
    assert "measured" in labels["load_magnitude"].lower()
    assert "attested" in labels["load_cause"].lower()
    assert labels["load_magnitude"] != labels["load_cause"]
    assert "modeled" in labels["pricing"].lower()
    assert "modeled" in labels["battery_interaction"].lower()
    # the cause label must NOT claim the load's cause is measured
    assert "measured" not in labels["load_cause"].lower().split("not measured")[-1] \
        or "not measured" in labels["load_cause"].lower()
    return "load_magnitude labeled measured, load_cause labeled attested (distinct claims)"


# ---------------------------------------------------------------------------
# (h) real-archive cases: cross-checks against actual committed data
# ---------------------------------------------------------------------------
@case
def case_price_map_cross_check_passes_against_committed_extra_results():
    _require_archive()
    if not EXTRA_RESULTS.exists():
        raise SkipCase(f"{EXTRA_RESULTS} not committed in this checkout")
    computed = QNF.price_map_from_rates()
    QNF.check_price_map_against_extra_results(ROOT, computed)  # raises SystemExit on mismatch
    return "rates.py's price map agrees with the committed extra_results.json price_map"


@case
def case_night_floor_cross_checks_the_published_phantom_figure():
    _require_archive()
    files = sorted(glob.glob(USAGE_GLOB))
    br.CSV = files[0]
    d = br.load()
    _, stats = QNF.night_floor_series(d)
    check = QNF.cross_check_night_floor(ROOT, stats)
    if check is None:
        raise SkipCase("data/extra_results.json phantom key not present")
    assert abs(check["gap_kw"]) < 0.05, (
        f"fresh night-floor measurement ({stats['median_kw']} kW) should agree "
        f"closely with the published phantom figure ({check['published_median_kw']} "
        f"kW); gap {check['gap_kw']} kW is too large")
    return f"fresh measurement {stats['median_kw']} kW vs published {check['published_median_kw']} kW"


@case
def case_issue_114_investigation_matches_the_committed_artifact():
    """Issue #114: this module's own docstring and TECHNICAL.md 3.28 cite
    specific EV-absence counts, a July gate-sweep table, and two boundary
    nights' 1-5am max power -- a hand-computed version of these
    claims with no test can carry a factual error. Pins the real, executed
    values -- both against a fresh run AND against the committed artifact,
    so neither can silently drift from the other or from what the prose
    actually says."""
    _require_archive()
    files = sorted(glob.glob(USAGE_GLOB))
    br.CSV = files[0]
    d = br.load()
    fresh = QNF.issue_114_investigation(d)

    # the two specific dates a prior draft of the investigation wrongly
    # claimed were "12 kW or higher" -- pinned by exact value so that
    # specific error can never be silently reintroduced
    assert fresh["july_boundary_nights"]["2026-07-09"] == 4.4, fresh["july_boundary_nights"]
    # 2025-07-25 lies before the model window (it starts 2025-11-26), so the
    # frame holds no interval of that night and the generator records null.
    assert fresh["july_boundary_nights"]["2025-07-25"] is None, fresh["july_boundary_nights"]

    # the EV-absence window counts cited in prose (all computed independently
    # of this module's own HIGH_DEMAND_GATE_KW rule).
    expected_n = {"1-5h": 69, "0-5h": 49, "0-6h": 42, "1-6h": 59, "21-6h(+1d)": 40}
    got_n = {k: v["n"] for k, v in fresh["ev_absence_by_window"].items()}
    assert got_n == expected_n, got_n
    # The wrapped window's own archive-boundary
    # exclusion means its denominator is 364, not the 365 every other
    # window uses -- pin that explicitly so a reader (or future prose edit)
    # can't silently treat "40" as directly comparable to the 365-night
    # counts above it.
    expected_eligible = {"1-5h": 365, "0-5h": 365, "0-6h": 365, "1-6h": 365, "21-6h(+1d)": 364}
    got_eligible = {k: v["n_eligible_nights"] for k, v in fresh["ev_absence_by_window"].items()}
    assert got_eligible == expected_eligible, got_eligible
    # The DST-vs-archive-boundary handling is NOT independently
    # exercised by this pinning check on this household's real data: the two
    # DST-transition nights checked directly (2025-11-01/2026-03-07's own
    # wrapped 21-6h windows, spanning 2025-11-02's fall-back and 2026-03-08's
    # spring-forward) both have real EV energy present regardless, so they'd
    # be excluded from the "free" count either way and the buggy vs. fixed
    # completeness check happens to agree on this specific dataset. The fix
    # is correct by direct inspection (verified: the broken hours*4 check
    # would wrongly reject those two dates' real, complete windows as
    # "truncated"), not by this test's own mutation-sensitivity -- stated
    # honestly rather than claiming coverage this check doesn't actually have.

    # the July gate-sweep's own headline transition: the current 2.0 kW gate
    # gives the real 43/365 total with July still at 3; a 4th July quiet
    # night only appears at >=4.5 kW, where the total overshoots to 62
    by_gate = {row["gate_kw"]: row for row in fresh["july_gate_sweep"]}
    assert by_gate[2.0]["n_total"] == 43 and by_gate[2.0]["n_july"] == 3, by_gate[2.0]
    assert by_gate[4.4]["n_july"] == 3, by_gate[4.4]
    assert by_gate[4.5]["n_july"] == 4 and by_gate[4.5]["n_total"] == 62, by_gate[4.5]

    # the 2026-05-03 gate-boundary case (/review found this was still
    # hand-typed prose, not committed code -- exactly the defect class this
    # issue was filed over)
    may = fresh["may_boundary_night"]
    assert may["interval_04:45_kwh"] == 0.5, may
    assert may["night_max_kw"] == 2.0 and may["excluded_under_current_gte_gate"] is True, may
    assert may["may_median_kw_without_this_night"] == 0.845, may
    assert may["may_median_kw_with_this_night"] == 0.85, may
    # /review found the docstring's "this ONE night" phrasing was an
    # unasserted uniqueness claim -- pin it so a future archive adding a
    # second night at exactly the gate value elsewhere in the year fails
    # this test instead of silently falsifying the prose
    assert may["n_nights_at_exact_gate"] == 1, may

    if not ARTIFACT.exists():
        raise SkipCase(f"{ARTIFACT} not committed in this checkout")
    committed = json.loads(ARTIFACT.read_text())["night_floor"]["issue_114_investigation"]
    assert committed == fresh, "committed issue_114_investigation drifted from a fresh run"
    return "issue #114's EV-absence counts, July gate-sweep, and boundary-night values all match a fresh run and the committed artifact"


@case
def case_reconciliation_gap_is_small_on_the_real_measured_year():
    _require_archive()
    if not ARTIFACT.exists():
        raise SkipCase(f"{ARTIFACT} not committed in this checkout")
    committed = json.loads(ARTIFACT.read_text())
    gap_pct = committed["pricing"]["reconciliation"]["gap_pct"]
    assert abs(gap_pct) < 5, f"reconciliation gap {gap_pct}% is larger than expected on real data"
    return f"committed artifact's method (a)/(b) gap is {gap_pct}% on the real measured year"


@case
def case_battery_interaction_baseline_matches_battery_dispatch_policies():
    """Cross-checks the artifact's baseline battery marginal (steady-state,
    raw year, pw3 on the published policy) against the independently-generated committed
    battery_dispatch_policies.json's published pw3 save -- built by a DIFFERENT
    script (battery_dispatch_policies.py, one-shot soc0=cap/2, no steady-state
    iteration), so a tight but nonzero tolerance is expected."""
    _require_archive()
    dispatch_path = ROOT / "data" / "battery_dispatch_policies.json"
    if not ARTIFACT.exists() or not dispatch_path.exists():
        raise SkipCase("both data/quiet_night_floor.json and "
                       "data/battery_dispatch_policies.json must be committed")
    ours = json.loads(ARTIFACT.read_text())["battery_interaction"]["baseline_battery_marginal_usd"]
    _canon = json.loads(dispatch_path.read_text())
    theirs = _canon["pw3"][_canon["published_policy"]]["save"]
    assert abs(ours - theirs) < 10, (
        f"baseline battery marginal ${ours} should be close to the independently "
        f"published pw3 save ${theirs} (same config, different boundary "
        "condition handling) -- gap too large")
    return f"our baseline battery marginal ${ours} vs the published pw3 save ${theirs}"


@case
def case_artifact_regenerates_byte_identically():
    _require_archive()
    if not ARTIFACT.exists():
        raise SkipCase(f"{ARTIFACT} not committed in this checkout")
    before = ARTIFACT.read_bytes()
    import os as _os
    cwd = _os.getcwd()
    _os.chdir(str(SANDBOX))
    try:
        QNF.main()
    finally:
        _os.chdir(cwd)
    after = ARTIFACT.read_bytes()
    assert after == before, "data/quiet_night_floor.json is not reproducible"
    return "data/quiet_night_floor.json regenerates byte-identically from private/verify"


@case
def case_artifact_has_all_required_sections():
    if not ARTIFACT.exists():
        raise SkipCase(f"{ARTIFACT} not committed in this checkout")
    doc = json.loads(ARTIFACT.read_text())
    for key in ("night_floor", "hour_of_day", "pricing", "sensitivity_per_100w",
               "battery_interaction", "confidence_labels"):
        assert key in doc, f"missing required section: {key}"
    assert "daily_series" in doc["night_floor"], "issue AC1: full daily series required"
    assert len(doc["night_floor"]["daily_series"]) == doc["night_floor"]["nights_total"]
    assert "excluded_high_demand" in doc["night_floor"]["daily_series"][0], \
        "PR #77 review finding 4: field must be the causally-neutral name"
    assert "ev_night" not in doc["night_floor"]["daily_series"][0]
    assert "selection_caveat" in doc["night_floor"], "PR #77 review finding 4: exclusion rate must be surfaced"
    assert len(doc["hour_of_day"]["profile"]) == 24, "issue AC1: full 24-hour distribution required"
    assert "avoided_import_usd" in doc["pricing"]["method_a_price_map"], "issue AC3: daytime split required"
    assert "displaced_export_usd" in doc["pricing"]["method_a_price_map"]
    assert "reconciliation" in doc["pricing"], "issue AC2: methods must be reconciled"
    assert "gap_decomposition" in doc["pricing"]["reconciliation"], \
        "PR #77 review finding 1: the corrected PCIA mechanism must be reported"
    assert "sign_flip_residual_usd" in doc["pricing"]["reconciliation"]
    assert "scope_of_agreement" in doc["pricing"]["reconciliation"], \
        "PR #77 review finding 5: what the reconciliation does/does not prove"
    assert "floor_assumption_violations" in doc["pricing"], \
        "PR #77 review finding 2: the _split_floor clamp's residual must be quantified"
    assert "caveat" in doc["battery_interaction"], \
        "PR #77 review nitpick: the EV-spillover-gate confound must be noted"
    return "all 7 acceptance-criteria sections present, plus every PR #77 review fix, in the committed artifact"


# ---------------------------------------------------------------------------
# The EV-spillover exclusion is gated on the intake flag (issue #246). The
# battery section dispatches through battery_dispatch_policies.run_batt, whose
# >= 2.5 kW outside-on-peak rule only runs on a household with an EV, and its
# published caveat is a claim about that rule. br.EV_ANALYSIS is the flag,
# read at call time, so each case sets it, runs, and restores it.
# ---------------------------------------------------------------------------
SPIKE_KW = 4.0
SPIKE_KWH = SPIKE_KW * 0.25
SPIKE_IDX = 28   # 07:00 on the toy frame's first day (a summer Monday): off-peak


def _spike_toy():
    d = _toy_frame(ndays=3, night_kw=0.5, day_kw=0.3)
    assert d.p.values[SPIKE_IDX] == "off", d.p.values[SPIKE_IDX]
    imp0 = d.Consumption.values.astype(float).copy()
    imp0[SPIKE_IDX] = SPIKE_KWH
    d["Consumption"] = imp0
    return d, imp0, d.Generation.values.astype(float)


def _with_flag(has_ev, fn):
    was = br.EV_ANALYSIS
    br.EV_ANALYSIS = has_ev
    try:
        return fn()
    finally:
        br.EV_ANALYSIS = was


@case
def case_no_ev_household_battery_serves_a_high_power_offpeak_import():
    """Regression guard, not a #246 defect: this module dispatches through
    battery_dispatch_policies.run_batt, whose gate #147 already keyed off the
    intake flag, so this case passes on the pre-fix tree. It pins that gate
    as seen through _steady_state_battery: with household.has_ev false the
    4 kW off-peak import is house load and the steady-state dispatch this
    module prices the floor against serves it."""
    d, imp0, gen0 = _spike_toy()
    imp_no_ev, _ = _with_flag(False, lambda: QNF._steady_state_battery(d, imp0, gen0))
    imp_ev, _ = _with_flag(True, lambda: QNF._steady_state_battery(d, imp0, gen0))
    served_no_ev = float(imp0[SPIKE_IDX] - imp_no_ev[SPIKE_IDX])
    served_ev = float(imp0[SPIKE_IDX] - imp_ev[SPIKE_IDX])
    assert abs(served_no_ev - SPIKE_KWH) < 1e-9, (
        f"a no-EV household's {SPIKE_KW} kW off-peak import was not served: "
        f"{served_no_ev} kWh delivered, expected {SPIKE_KWH}")
    # positive control: an EV household still withholds that interval, so this
    # case cannot pass against a build that deleted the rule
    assert served_ev < 1e-9, (
        f"an EV household's {SPIKE_KW} kW off-peak import was served: {served_ev} kWh")
    return (f"household.has_ev false serves {served_no_ev:.3f} kWh of a {SPIKE_KW} kW "
            f"off-peak import; true serves {served_ev:.0f} kWh")


@case
def case_battery_caveat_states_which_exclusion_ran():
    """battery_interaction.caveat describes run_batt's EV-spillover gate. On a
    no-EV household no gate ran, so the caveat must say so instead of
    describing a confound that cannot arise; on an EV household it must keep
    the string the committed artifact carries."""
    ev = _with_flag(True, QNF.battery_caveat)
    no_ev = _with_flag(False, QNF.battery_caveat)
    if ARTIFACT.exists():
        committed = json.loads(ARTIFACT.read_text())["battery_interaction"]["caveat"]
        assert ev == committed, f"the EV household's caveat changed: {ev!r}"
    assert "2.5 kW" in ev and "$26/yr" in ev, ev
    assert no_ev != ev and "household.has_ev is false" in no_ev, no_ev
    assert "$26/yr" not in no_ev, "the no-EV caveat quotes the EV household's confound figure"
    # and the published block reads the same predicate
    d, imp0, gen0 = _spike_toy()
    block = _with_flag(False, lambda: QNF.battery_interaction(d, imp0, gen0, imp0 * 0.9, gen0))
    assert block["caveat"] == no_ev, block["caveat"]
    return "caveat is the EV string with an EV and names the absent gate without one"


# ---------------------------------------------------------------------------
@case
def case_flat_price_method_uses_finite_interval_nbc():
    d = pd.DataFrame({'seas': ['S'], 'p': ['sop'], 'Consumption': [1.], 'Generation': [.6]})
    got = QNF.price_method_a(d, QNF.price_map_from_rates(), np.array([.5]), np.array([0.]))
    expected = .5 * (QNF.price_map_from_rates()['S_sop']['import'] - QNF.R.NBC) + .4 * QNF.R.NBC
    assert got['avoided_import_usd'] == round(expected, 2)
    assert got['nbc_saved_usd'] == round(.4 * QNF.R.NBC, 2)
    return 'flat energy comparison shares the canonical finite NBC basis'


@case
def case_artifact_strings_carry_no_process_narrative():
    """Every key and string in data/quiet_night_floor.json states a current fact. None refers
    to an issue, a pull request, a review, an acceptance criterion, an earlier
    version of the work, or a named LLM tool."""
    import csv as _csv
    import json as _json
    import re as _re
    from pathlib import Path as _Path
    here = _Path(__file__).resolve().parent
    path = next((p / "data" / "quiet_night_floor.json" for p in (here, *here.parents)
                 if (p / "data" / "quiet_night_floor.json").exists()), None)
    assert path is not None, "data/quiet_night_floor.json not found above this test file"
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
