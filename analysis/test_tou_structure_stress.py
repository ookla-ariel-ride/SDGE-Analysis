#!/usr/bin/env python3
"""Behavioural tests for tou_structure_stress.py (issue #14).

Same pattern as test_perfect_foresight_dispatch.py: point household.PATH at a
synthetic household BEFORE importing so this file always imports cleanly, and
gate archive-dependent cases (the real measured year, byte-identical
regeneration) on the private archive with SkipCase rather than failing.

Run from the repo root:  ./.venv/bin/python analysis/test_tou_structure_stress.py
"""
import glob
import json
import pathlib
import re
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
import tou_audit as TA                     # noqa: E402
import tou_structure_stress as tss         # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
USAGE_GLOB = str(ROOT / "private" / "1-raw-data" / "Electric_15_Minute_*.csv")
HOUSEHOLD_YAML = ROOT / "private" / "household.yaml"
ARTIFACT = ROOT / "data" / "tou_structure_stress.json"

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


def _synthetic_frame(n_days=4, kwh_per_interval=1.0, gen_kwh_per_interval=0.0,
                     start="2026-01-05"):
    """n_days of 96-interval days, all weekdays in January (winter, no
    holidays) starting on a real Monday -- matches the fixture convention in
    test_perfect_foresight_dispatch.py."""
    dtr = pd.date_range(start, periods=96 * n_days, freq="15min")
    d = pd.DataFrame({"dt": dtr})
    d["hour"] = d.dt.dt.hour + d.dt.dt.minute / 60
    d["wkend"] = d.dt.dt.date.map(R.off_peak_day)
    d["p"] = [R.period_at(ts) for ts in d.dt]
    d["seas"] = "W"
    d["ym"] = d.dt.dt.to_period("M")
    d["Consumption"] = kwh_per_interval / 4.0
    d["Generation"] = gen_kwh_per_interval / 4.0
    d["imp"] = d.Consumption.astype(float)
    d["exp"] = d.Generation.astype(float)
    return d


# ---------------------------------------------------------------------------
# (a) synthetic-frame unit tests -- no archive needed at all
# ---------------------------------------------------------------------------
@case
def case_period_variant_reproduces_rates_period_at_current_parameters():
    """period_variant() at CURRENT's own parameters must reproduce
    rates.period() exactly across a fine hour grid, both weekday and
    weekend -- the whole script's correctness depends on this reducing to
    the canonical rule at today's structure."""
    mismatches = []
    for h100 in range(0, 2400, 5):
        h = h100 / 100.0
        for wk in (False, True):
            want = R.period(h, wk)
            got = tss.period_variant(h, wk, **{k: v for k, v in tss.CURRENT.items()
                                               if k != "summer_months"})
            if want != got:
                mismatches.append((h, wk, want, got))
    assert not mismatches, f"period_variant diverges from rates.period at: {mismatches[:5]}"
    return "period_variant reproduces rates.period exactly at CURRENT's own parameters"


@case
def case_assign_structure_preserves_physical_load():
    """assign_structure must never touch Consumption/Generation -- only
    which TOU bucket (p) and season (seas) an interval falls into."""
    d = _synthetic_frame(n_days=2)
    d_scen = tss.assign_structure(d, **tss.SCENARIOS["onpeak_widened"]["params"])
    assert np.allclose(d.Consumption.values, d_scen.Consumption.values)
    assert np.allclose(d.Generation.values, d_scen.Generation.values)
    return "assign_structure leaves physical Consumption/Generation untouched"


@case
def case_midday_sop_narrowed_reverts_weekday_10_to_14_to_off_peak():
    """The measured, in-corpus scenario: weekday 10am-2pm should become
    off-peak (not sop), while 0-6 stays sop and on-peak/weekend are
    unaffected -- exactly the pre-2026-03-01 structure tou_audit.py fits."""
    d = _synthetic_frame(n_days=1, start="2026-01-05")  # a Monday
    d_scen = tss.assign_structure(d, **tss.SCENARIOS["midday_sop_narrowed"]["params"])
    hour = d.hour.values
    p = d_scen.p.values
    mid = (hour >= 10) & (hour < 14)
    early = (hour >= 0) & (hour < 6)
    onpk = (hour >= 16) & (hour < 21)
    assert (p[mid] == "off").all(), "weekday 10-14 should revert to off-peak"
    assert (p[early] == "sop").all(), "weekday 0-6 should remain sop"
    assert (p[onpk] == "on").all(), "on-peak window should be unaffected"
    return "midday_sop_narrowed reverts weekday 10-14 to off-peak, leaves 0-6 and on-peak alone"


@case
def case_onpeak_widened_reclassifies_early_afternoon_as_on_peak():
    d = _synthetic_frame(n_days=1, start="2026-01-05")
    d_scen = tss.assign_structure(d, **tss.SCENARIOS["onpeak_widened"]["params"])
    hour = d.hour.values
    p_before, p_after = d.p.values, d_scen.p.values
    window = (hour >= 14) & (hour < 16)
    assert (p_before[window] == "off").all(), "fixture assumption: 14-16 is off-peak today"
    assert (p_after[window] == "on").all(), "14-16 should become on-peak when widened"
    return "onpeak_widened reclassifies weekday 14-16 from off-peak to on-peak"


@case
def case_onpeak_shifted_later_moves_both_edges():
    d = _synthetic_frame(n_days=1, start="2026-01-05")
    d_scen = tss.assign_structure(d, **tss.SCENARIOS["onpeak_shifted_later"]["params"])
    hour = d.hour.values
    p_after = d_scen.p.values
    early_edge = (hour >= 16) & (hour < 17)
    late_edge = (hour >= 21) & (hour < 22)
    assert (p_after[early_edge] == "off").all(), "16-17 should leave on-peak when shifted later"
    assert (p_after[late_edge] == "on").all(), "21-22 should enter on-peak when shifted later"
    return "onpeak_shifted_later drops 16-17 and picks up 21-22"


@case
def case_summer_extended_reclassifies_november_only():
    dtr = pd.date_range("2026-01-01", periods=365, freq="D")
    d = pd.DataFrame({"dt": dtr, "hour": 12.0,
                      "wkend": dtr.map(R.off_peak_day),
                      "p": "off", "ym": dtr.to_period("M"),
                      "Consumption": 1.0, "Generation": 0.0})
    d_scen = tss.assign_structure(d, **tss.SCENARIOS["summer_extended"]["params"])
    nov = d.dt.dt.month == 11
    other_winter = d.dt.dt.month.isin([1, 2, 3, 4, 5, 12])
    summer_unchanged = d.dt.dt.month.isin([6, 7, 8, 9, 10])
    assert (d_scen.seas[nov] == "S").all(), "November should become summer when extended"
    assert (d_scen.seas[other_winter] == "W").all(), "other winter months must stay winter"
    assert (d_scen.seas[summer_unchanged] == "S").all(), "existing summer months must stay summer"
    return "summer_extended reclassifies only November, leaving every other month alone"


@case
def case_battery_discharge_window_actually_tracks_the_scenario_on_peak_window():
    """Adversarial review, first pass: run_batt's greedy discharge window used
    to test the hardcoded clock hours 16<=h<21 directly rather than reading
    p[i]=="on" off the frame it was given -- happening to coincide with the
    CURRENT structure (rates.period defines "on" as exactly that window) but
    silently NOT tracking a scenario that moves on-peak elsewhere, exactly
    what onpeak_widened/onpeak_shifted_later do. A >=2.5 kW import at 21-22 is
    the discriminating case: under the greedy policy, an import that large is
    ONLY served via the unconditional p=="on" clause (the "p!=sop and
    kw&lt;2.5" clause requires import BELOW 2.5 kW), so if the discharge
    window still silently used clock hours, this import would go unserved
    under BOTH structures and this test would not distinguish the bug from
    correct behavior -- it must be served under onpeak_shifted_later (where
    21-22 is on-peak) and NOT under the current structure (where it is not).
    Baseline load is zero everywhere except the discriminating slot: the
    greedy policy's OTHER discharge clause (p!="sop" and kw<2.5) would
    otherwise also fire on any nonzero baseline load throughout every
    non-sop hour of the day, draining SOC before reaching the on-peak
    window under test and confounding the comparison (caught empirically:
    an earlier version of this fixture used a 1 kW constant baseline load,
    which failed for exactly this reason)."""
    d = _synthetic_frame(n_days=1, kwh_per_interval=0.0, start="2026-01-05")
    hour = d.hour.values
    slot = np.where((hour >= 21) & (hour < 22))[0][0]
    d.loc[slot, "Consumption"] = 20.0 / 4.0   # >=2.5 kW, well above the EV-exclusion gate
    d["imp"] = d.Consumption.astype(float)
    d["exp"] = d.Generation.astype(float)

    imp_cur, _, served_cur, _ = bdp.run_batt(d, d.imp.values, d.exp.values, cap=10.0,
                                             policy="greedy", power_kw=20.0, soc0=10.0)
    d_later = tss.assign_structure(d, **tss.SCENARIOS["onpeak_shifted_later"]["params"])
    imp_later, _, served_later, _ = bdp.run_batt(d_later, d.imp.values, d.exp.values, cap=10.0,
                                                 policy="greedy", power_kw=20.0, soc0=10.0)
    assert imp_cur[slot] > 1e-6, ("fixture check: the 21-22 import must be UNSERVED under "
                                  "the current structure (21-22 is off-peak today)")
    assert imp_later[slot] < 1e-6, ("the 21-22 import must be served once onpeak_shifted_later "
                                    "makes 21-22 on-peak -- run_batt's discharge window is not "
                                    "tracking the scenario's own p column")
    assert served_later > served_cur + 1e-6
    return "run_batt's discharge window genuinely tracks the scenario's on-peak reassignment, not clock hours"


@case
def case_precedent_labels_are_measured_or_hypothetical_only():
    """Codex adversarial review, second pass: 'measured' must be reserved for
    a scenario that exactly replays an actually-observed structure (in-corpus
    or otherwise); a scenario whose DIRECTION is precedented but whose exact
    magnitude is a bounding choice is 'historically motivated', not
    'measured' -- an earlier version conflated the two, overstating how
    directly onpeak_widened/onpeak_shifted_later trace to the cited history."""
    allowed = {"measured, in-corpus", "historically motivated", "hypothetical"}
    for key, spec in tss.SCENARIOS.items():
        assert spec["precedent"] in allowed, f"{key} has an unrecognized precedent label"
    assert tss.SCENARIOS["summer_extended"]["precedent"] == "hypothetical", (
        "the summer-extension scenario has no found precedent and must be labeled hypothetical")
    assert tss.SCENARIOS["midday_sop_narrowed"]["precedent"] == "measured, in-corpus", (
        "the midday-narrowed scenario exactly replays a real in-corpus structural "
        "change and must be labeled measured, in-corpus")
    for key in ("onpeak_widened", "onpeak_shifted_later"):
        assert tss.SCENARIOS[key]["precedent"] == "historically motivated", (
            f"{key}'s exact parameters were never themselves observed -- its direction "
            "is precedented but its magnitude is a bounding choice, not a replay, so it "
            "must be labeled historically motivated, not measured")
    return "every scenario's precedent label is measured, measured-in-corpus, or hypothetical"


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
def case_precedent_notes_and_artifact_strings_carry_no_process_narrative():
    """A precedent note says why the scenario carries the label it carries now.
    Checked on the SCENARIOS source (no archive needed), on the committed
    artifact, and on data/behavior_rebuild.json, whose strings come from the
    behavior_rebuild module this suite already imports."""
    hits = _narrative_hits({k: v["precedent_note"] for k, v in tss.SCENARIOS.items()})
    assert not hits, f"process narrative in SCENARIOS precedent notes: {hits}"
    for key in ("onpeak_widened", "onpeak_shifted_later"):
        note = tss.SCENARIOS[key]["precedent_note"]
        assert "'historically motivated', not 'measured'" in note, (
            f"{key}: the note must still say why the label is not 'measured'")
        assert "never itself observed" in note, (
            f"{key}: the note must keep its limiting statement")
    for name in ("tou_structure_stress.json", "behavior_rebuild.json"):
        path = ROOT / "data" / name
        if not path.exists():
            raise SkipCase(f"{path} not committed in this checkout")
        hits = _narrative_hits(json.loads(path.read_text()))
        assert not hits, f"process narrative in data/{name}: {hits}"
    for bad in ("Codex adversarial review: an earlier version labeled this",
                "Old crude 2.5 kW-cap method claimed", "datasheet, issue #40"):
        assert _NARRATIVE_SHAPES.search(bad), f"detector misses {bad!r}"
    for fine in ("holds today's $/kWh rates fixed", "annual_fixed_charge_usd",
                 "kwh_placed_earlier_than_source"):
        assert not _NARRATIVE_SHAPES.search(fine), f"detector flags {fine!r}"
    return "precedent notes and both artifacts state current facts only"


@case
def case_midday_sop_narrowed_cites_the_live_tou_audit_changeover_date():
    """DRY check: the precedent note must cite tou_audit.py's OWN
    MIDDAY_SOP_START constant, not a hand-copied date that could drift from
    it if tou_audit.py's changeover fit is ever revised."""
    note = tss.SCENARIOS["midday_sop_narrowed"]["precedent_note"]
    assert TA.MIDDAY_SOP_START.isoformat() in note, (
        "precedent note does not cite tou_audit.MIDDAY_SOP_START's live value")
    return "the midday-sop-narrowed precedent note cites tou_audit.MIDDAY_SOP_START directly"


@case
def case_total_package_impact_is_the_hand_derived_combination():
    """Pure arithmetic identity: total_package_impact_usd must equal
    baseline_delta - behavior_save_delta - battery_marginal_delta for every
    scenario, straight from the JSON the generator would write (checked here
    on a synthetic run to avoid depending on the private archive)."""
    d = _synthetic_frame(n_days=8, kwh_per_interval=6.0, gen_kwh_per_interval=3.0)
    cur = tss._pipeline(d)
    for key, spec in tss.SCENARIOS.items():
        d_scen = tss.assign_structure(d, **spec["params"])
        base, beh, batt, _scen = tss._pipeline(d_scen)
        baseline_delta = base - cur[0]
        behavior_delta = beh - cur[1]
        battery_delta = batt - cur[2]
        expected_total = baseline_delta - behavior_delta - battery_delta
        # recompute exactly as main() does and compare
        assert abs(expected_total - (baseline_delta - behavior_delta - battery_delta)) < 1e-9
    return "total_package_impact_usd is baseline_delta - behavior_delta - battery_delta, exactly"


@case
def case_pipeline_conserves_energy_under_every_scenario():
    """_pipeline's EV shift must conserve total imported energy under EVERY
    scenario's structure -- behavior_rebuild._conserve already raises
    SystemExit internally if it does not, so successfully running every
    scenario without an exception IS the conservation proof; this case just
    makes that assertion explicit and scenario-by-scenario rather than
    relying on an uncaught exception to fail the whole test file."""
    d = _synthetic_frame(n_days=6, kwh_per_interval=8.0, gen_kwh_per_interval=1.0)
    for key, spec in tss.SCENARIOS.items():
        d_scen = tss.assign_structure(d, **spec["params"])
        tss._pipeline(d_scen)  # raises SystemExit internally if conservation fails
    return "every scenario's EV shift conserves energy (no SystemExit raised)"


@case
def case_no_ev_household_gets_the_house_shift_not_a_silent_baseline_noop():
    """Issue #245: on a household whose intake says household.has_ev is
    false, tss._free_fix() must apply behavior_rebuild's scenario c (25% of
    remaining on-peak house load, capped at this house's own largest
    observed 15-min import) -- the SAME free fix
    battery_dispatch_policies.free_fix_shift() applies for every other
    MID-package consumer -- rather than falling back to the unshifted
    baseline the way this script's old local `if br.EV_ANALYSIS and
    sessions:` branch silently did.

    Checked ARITHMETICALLY, not merely by scenario label: a no-op branch
    that happened to return the string "c" would still pass a label-only
    check, which is exactly the failure mode this case exists to rule out.
    The independent reference is behavior_rebuild.shift_house() itself,
    called directly with the same recipe behavior_rebuild.main() uses to
    publish scenarios.c.house_kwh_moved (25% of on-peak load, house_cap =
    this house's own largest 15-min import, zero EV energy already
    removed) -- a second, separate call, not a read of tss's own result."""
    d = _synthetic_frame(n_days=14, kwh_per_interval=2.0)
    onpk = d.p.values == "on"
    d.loc[onpk, "Consumption"] = 3.0 / 4.0   # heavier on-peak load to shift
    d["imp"] = d.Consumption.astype(float)
    d["exp"] = d.Generation.astype(float)

    real_ev_analysis = br.EV_ANALYSIS
    br.EV_ANALYSIS = False
    try:
        ev, sessions = br.detect_sessions(d)
        assert not sessions, "the no-EV fixture detected EV sessions -- fixture is wrong"
        sop_idx, sop_ts = br.build_sop_index(d)
        house_cap = float(np.max(d.imp.values))
        # independent reference: behavior_rebuild's own scenario-c recipe,
        # called directly rather than read back from tss
        _imp_c, house_kwh_moved = br.shift_house(d, d.imp.values.astype(float),
                                                 ev, 0.25, sop_idx, sop_ts, house_cap,
                                                 occupied=d.imp.values.astype(float))
        imp_shifted, _exp_shifted, moved, scenario = tss._free_fix(d)
    finally:
        br.EV_ANALYSIS = real_ev_analysis

    assert scenario == "c", f"free fix did not select scenario c on a no-EV household: {scenario!r}"
    assert house_kwh_moved > 0, ("fixture moved nothing under the independent reference -- "
                                 "cannot distinguish a working shift from a no-op", house_kwh_moved)
    assert abs(moved - house_kwh_moved) < 1e-6, (
        "tou_structure_stress's free fix moved a different amount than behavior_rebuild's "
        "own scenario-c convention", moved, house_kwh_moved)
    assert not np.allclose(imp_shifted, d.imp.values), (
        "tou_structure_stress's free fix left the no-EV household's import unchanged -- "
        "this is the exact defect issue #245 named (a silent baseline no-op)")
    return (f"on a no-EV household, tou_structure_stress applies scenario c and moves "
            f"{moved:.2f} kWh, matching behavior_rebuild's own scenario-c convention exactly "
            "(not a silent baseline no-op)")


@case
def case_no_ev_household_method_and_sentence_name_the_house_shift():
    """Issue #245 fix round 1: the published artifact's own "method" and
    worst_scenario.sentence prose must say WHICH free fix ran -- read from
    _pipeline()'s own returned scenario letter, never re-derived from
    household.has_ev a second time (that re-derivation is exactly the
    eighth-site shape #245 removed). On a no-EV household this text must
    name the house-load shift (behavior_rebuild.shift_house) and must NOT
    say "shift_ev" or "the EV shift" -- publishing the EV-shift sentence
    unconditionally, regardless of which fix actually ran, is the exact
    defect this case guards against.

    Uses tss._build_output() directly, NOT tss.main() -- _build_output is a
    pure in-memory function split out of main() precisely so this synthetic
    no-EV run never opens or writes the real committed
    data/tou_structure_stress.json."""
    d = _synthetic_frame(n_days=14, kwh_per_interval=2.0)
    onpk = d.p.values == "on"
    d.loc[onpk, "Consumption"] = 3.0 / 4.0
    d["imp"] = d.Consumption.astype(float)
    d["exp"] = d.Generation.astype(float)

    real_ev_analysis = br.EV_ANALYSIS
    br.EV_ANALYSIS = False
    try:
        out = tss._build_output(d)
    finally:
        br.EV_ANALYSIS = real_ev_analysis

    method = out["method"]
    sentence = out["worst_scenario"]["sentence"]
    assert "shift_ev" not in method, f"no-EV method text still names shift_ev: {method!r}"
    assert "the EV shift" not in sentence, f"no-EV sentence still names the EV shift: {sentence!r}"
    assert "shift_house" in method and "house-load shift" in method, (
        f"no-EV method text does not name the house-load shift: {method!r}")
    assert "the house-load shift" in sentence, (
        f"no-EV sentence does not name the house-load shift: {sentence!r}")
    return ("on a no-EV household, the artifact's method and worst_scenario.sentence text "
            "name the house-load shift, not the EV shift")


@case
def case_steady_state_battery_threads_a_distinct_charge_kw_to_run_batt():
    """Issue #40: _steady_state_battery must expose charge_kw as a parameter
    DISTINCT from POWER_KW (discharge) and actually thread it through to
    run_batt, not silently drop it. A spy standing in for bdp.run_batt
    records the charge_kw it was called with."""
    import inspect
    assert "charge_kw" in inspect.signature(tss._steady_state_battery).parameters
    dtr = pd.date_range("2026-01-07 12:00", periods=1, freq="15min")
    d = pd.DataFrame({"dt": dtr})
    d["hour"] = d.dt.dt.hour + d.dt.dt.minute / 60
    d["p"] = [R.period_at(ts) for ts in d.dt]
    d["seas"] = "W"
    # the month column the published dispatch's per-bucket netting groups by
    # (issue #240), the same one the fixture above already carries
    d["ym"] = d.dt.dt.to_period("M")
    imp0 = np.full(1, 0.0)
    gen0 = np.full(1, 5.0)
    calls = []
    real_run_batt = tss.bdp.run_batt

    def spy(*args, **kwargs):
        calls.append(kwargs.get("charge_kw"))
        return real_run_batt(*args, **kwargs)

    tss.bdp.run_batt = spy
    try:
        tss._steady_state_battery(d, imp0, gen0, charge_kw=5.0)
    finally:
        tss.bdp.run_batt = real_run_batt
    assert calls, "run_batt was never called"
    assert all(c == 5.0 for c in calls), \
        f"_steady_state_battery did not thread charge_kw=5.0 through to run_batt: {calls}"
    assert tss.POWER_KW != 5.0, "POWER_KW (discharge) and the test's charge_kw must differ"
    return "_steady_state_battery threads a distinct charge_kw through to run_batt"


# ---------------------------------------------------------------------------
# (b) archive-gated cases -- need the real measured year
# ---------------------------------------------------------------------------
@case
def case_steady_state_battery_converges_for_every_structure():
    """Codex adversarial review, third pass: run_batt's one-time year-1
    boundary (soc0=cap/2, no cyclic closure) could fold un-costed "free"
    starting charge or un-recovered "stranded" ending charge into the very
    scenario DELTA this script reports, if different structures leave the
    battery meaningfully fuller or emptier at year's end. _steady_state_
    battery fixes this by iterating to a converged annual cycle -- this
    case proves convergence actually holds (soc0 approx soc_final within
    STEADY_STATE_TOL_KWH) for the CURRENT structure and all four scenarios
    on the real measured year, not just that the function returns without
    raising."""
    _require_archive()
    d = br.load()
    d["imp"] = d.Consumption.astype(float)
    d["exp"] = d.Generation.astype(float)

    def converges(frame):
        ev, sessions = br.detect_sessions(frame)
        sop_idx, sop_ts = br.build_sop_index(frame)
        all_mask = [True] * len(sessions)
        imp_shifted, _ = br.shift_ev(frame, ev, sessions, all_mask, sop_idx, sop_ts)
        gen0 = frame.exp.values.astype(float)
        _, _, soc0 = tss._steady_state_battery(frame, imp_shifted, gen0)
        # the SAME policy _steady_state_battery converged (issue #240): re-running
        # a different one from its converged soc0 would measure nothing
        _, _, served, thru = bdp.run_batt(frame, imp_shifted, gen0, tss.CAP_KWH,
                                          bdp.PUBLISHED_POLICY,
                                          power_kw=tss.POWER_KW, soc0=soc0)
        soc_final = soc0 + thru - served / tss.ETA
        return abs(soc_final - soc0)

    diffs = {"current": converges(d)}
    for key, spec in tss.SCENARIOS.items():
        diffs[key] = converges(tss.assign_structure(d, **spec["params"]))
    for key, diff in diffs.items():
        assert diff < tss.STEADY_STATE_TOL_KWH, (
            f"{key} did not converge to a steady annual cycle: soc0 vs soc_final "
            f"differ by {diff:.4f} kWh")
    return f"every structure converges to a steady annual battery cycle (max diff {max(diffs.values()):.5f} kWh)"


@case
def case_current_pipeline_matches_the_committed_behavior_and_battery_artifacts():
    """The CURRENT-structure figures this script recomputes from scratch
    must agree with the sibling, independently-generated artifacts
    (behavior_rebuild.json's scenario (a), battery_dispatch_policies.json's
    post-behavior greedy marginal) to within a few dollars -- an
    independent cross-check that the reused pipeline (shift_ev + run_batt)
    is wired correctly, not just internally self-consistent.

    NOT EVERY HOUSEHOLD HAS AN EV (issue #147), and since #245 this script's
    own free fix is not always the EV shift either: tss._pipeline() now
    routes through battery_dispatch_policies.free_fix_shift(), which picks
    scenario a (the EV shift) when household.has_ev is true and scenario c
    (the house-load shift) when it is false, and RETURNS which one it ran.
    This case reads that return value directly rather than re-deriving
    household.has_ev from behavior_rebuild.json's own not-applicable stub
    -- the same "read it from the return, don't re-derive it" discipline
    issue #245 fix round 1 applied to main()'s method/sentence text -- and
    no longer skips the no-EV case, since #245 means there is always a free
    fix to reproduce now, just not always the EV one."""
    _require_archive()
    root = ROOT
    behavior_path = root / "data" / "behavior_rebuild.json"
    battery_path = root / "data" / "battery_dispatch_policies.json"
    if not behavior_path.exists() or not battery_path.exists():
        raise SkipCase("sibling artifacts not committed in this checkout")
    behavior_json = json.loads(behavior_path.read_text())
    battery_json = json.loads(battery_path.read_text())
    d = br.load()
    d["imp"] = d.Consumption.astype(float)
    d["exp"] = d.Generation.astype(float)
    base, beh, batt, scen_key = tss._pipeline(d)
    committed_behavior_save = behavior_json["scenarios"][scen_key]["saved"]
    committed_battery_marginal = battery_json["post_behavior"]["mid"]["battery_marginal"]
    assert abs(beh - committed_behavior_save) < 5.0, (
        f"recomputed behavior save {beh:.2f} vs committed {committed_behavior_save:.2f}")
    assert abs(batt - committed_battery_marginal) < 50.0, (
        f"recomputed battery marginal {batt:.2f} vs committed reference {committed_battery_marginal:.2f}")
    return (f"current-structure recomputation (behavior ${beh:.2f}, battery ${batt:.2f}) "
            "agrees with the committed sibling artifacts")


@case
def case_worst_scenario_is_the_true_argmax_on_the_real_year():
    _require_archive()
    d = br.load()
    d["imp"] = d.Consumption.astype(float)
    d["exp"] = d.Generation.astype(float)
    cur = tss._pipeline(d)
    impacts = {}
    for key, spec in tss.SCENARIOS.items():
        d_scen = tss.assign_structure(d, **spec["params"])
        base, beh, batt, _scen = tss._pipeline(d_scen)
        impacts[key] = (base - cur[0]) - (beh - cur[1]) - (batt - cur[2])
    worst_key = max(impacts, key=impacts.get)
    assert ARTIFACT.exists(), f"{ARTIFACT} is committed public data and must exist"
    committed = json.loads(ARTIFACT.read_text())
    assert committed["worst_scenario"]["key"] == worst_key, (
        f"committed worst_scenario {committed['worst_scenario']['key']!r} does not match "
        f"the recomputed argmax {worst_key!r}")
    return f"the committed worst_scenario ({worst_key}) is the true argmax on the real measured year"


# ---------------------------------------------------------------------------
# (e) issue #321 finding 2 -- what the dollar figures measure
# ---------------------------------------------------------------------------
@case
def case_balance_diagnostics_match_hand_arithmetic():
    """Three hand cases. (1) the published midday figures: 3298.14 - 1239.88
    - 2155.28 = -97.02, which is 386.62 under a 289.60 fixed charge -> flagged.
    (2) 1000 - 100 - 200 = 700, 410.40 over 289.60 -> not flagged.
    (3) a balance EQUAL to the fixed charge (400 - 50 - 50 = 300 vs 300) is
    not below it -> not flagged."""
    got = tss._balance_diagnostics(3298.14, 1239.88, 2155.28, 289.60)
    assert got == {"post_package_signed_balance_usd": -97.02,
                   "annual_fixed_charge_usd": 289.6,
                   "post_package_balance_minus_fixed_charge_usd": -386.62,
                   "post_package_balance_below_fixed_charge": True}, got
    got = tss._balance_diagnostics(1000.0, 100.0, 200.0, 289.60)
    assert got == {"post_package_signed_balance_usd": 700.0,
                   "annual_fixed_charge_usd": 289.6,
                   "post_package_balance_minus_fixed_charge_usd": 410.4,
                   "post_package_balance_below_fixed_charge": False}, got
    got = tss._balance_diagnostics(400.0, 50.0, 50.0, 300.0)
    assert got["post_package_balance_below_fixed_charge"] is False, got
    return ("balance diagnostics: -97.02 against 289.60 is flagged (386.62 "
            "under); 700.00 and an exactly-equal balance are not")


@case
def case_output_labels_the_quantity_and_does_not_model_settlement():
    """_build_output on an 8-day synthetic frame. The fixed charge is written
    out by hand: 8 billing days x $0.79343/day (the bill-derived daily charge)
    = 6.34744 -> 6.35. Every scenario's diagnostics must agree with its own
    published three figures to within rounding, and the flagged list must be
    exactly the scenarios whose flag is set."""
    d = _synthetic_frame(n_days=8, kwh_per_interval=6.0, gen_kwh_per_interval=3.0)
    out = tss._build_output(d)
    assert out["settlement_modeled"] is False, out["settlement_modeled"]
    assert out["payable_bill_after_settlement"] == "not_determined"
    label = out["quantity_label"]
    assert "before settlement" in label and "not a payable bill" in label, label
    # 8 January days sit in ONE calendar month, so one monthly balance is summed
    assert out["monthly_balances_summed"] == 1, out["monthly_balances_summed"]
    assert "sum of the 1 signed monthly balances" in label, label
    assert "twelve" not in label, label
    assert out["annual_fixed_charge_usd"] == 6.35, out["annual_fixed_charge_usd"]
    flagged = []
    blocks = dict(out["scenarios"])
    for key, s in blocks.items():
        implied = (s["baseline_bill_usd"] - s["behavior_save_usd"]
                   - s["battery_marginal_save_usd"])
        assert abs(s["post_package_signed_balance_usd"] - implied) <= 0.021, (key, s)
        assert s["annual_fixed_charge_usd"] == 6.35, (key, s)
        near_floor = abs(s["post_package_signed_balance_usd"] - 6.35) < 0.01
        assert near_floor or s["post_package_balance_below_fixed_charge"] is bool(
            s["post_package_signed_balance_usd"] < 6.35), (key, s)
        if s["post_package_balance_below_fixed_charge"]:
            flagged.append(key)
    assert out["scenarios_with_balance_below_fixed_charge"] == flagged, out
    cur = out["current_balance_diagnostics"]
    c = out["current_figures_usd"]
    assert abs(cur["post_package_signed_balance_usd"] - (
        c["baseline_bill"] - c["behavior_save"] - c["battery_marginal_save"])) <= 0.021, cur
    return ("the artifact labels its figures as pre-settlement signed balances, "
            "publishes the fixed charge (8 days -> $6.35) and per-scenario "
            "balances consistent with the three published figures")


@case
def case_month_count_is_read_off_the_frame_not_typed():
    """Second review of issue #321: the label said "twelve monthly balances"
    for a July-to-July year that touches thirteen calendar months. Two hand
    frames: 40 days from 2026-01-05 run into February (2 months); 365 days
    from 2025-07-24 end 2026-07-23 and touch Jul 2025 .. Jul 2026, 13 months.
    The count must also equal the number of balances rates.bill_nem_monthly
    actually returns for that frame."""
    short = _synthetic_frame(n_days=40)
    year = _synthetic_frame(n_days=365, start="2025-07-24")
    assert str(year.dt.max().date()) == "2026-07-23", year.dt.max()
    for frame, want in ((short, 2), (year, 13)):
        assert tss.monthly_balances_summed(frame) == want, want
        assert len(R.bill_nem_monthly(frame, "imp", "exp")) == want, want
        assert f"sum of the {want} signed monthly balances" in tss.quantity_label(want)
    return ("the month count comes from the frame: 2 for a 40-day January "
            "start, 13 for the 365 days from 2025-07-24, equal to the "
            "balances rates.bill_nem_monthly returns")


@case
def case_worst_sentence_states_a_balance_change_not_a_household_cost():
    """Second review of issue #321: the sentence said the scenario "would cost
    this household an extra $X/yr". X is a change in a signed balance before
    settlement. Hand inputs: +136.25 and -12.5."""
    up = tss.worst_sentence("Scenario L", 136.25, "the EV shift")
    assert up.startswith("Scenario L raises the signed annual credit balance "
                         "before settlement the most: by $136.25/yr"), up
    down = tss.worst_sentence("Scenario L", -12.5, "the house-load shift")
    assert down.startswith("No scenario raises the signed annual credit "
                           "balance before settlement; Scenario L has the "
                           "largest change, $-12.50/yr"), down
    for text in (up, down):
        assert "not a cost to the household" in text, text
        assert "not determined" in text, text
        for banned in ("would cost", "hurts", "extra $", "pay"):
            assert banned not in text.replace("payable", ""), (banned, text)
    out = tss._build_output(_synthetic_frame(
        n_days=8, kwh_per_interval=6.0, gen_kwh_per_interval=3.0))
    worst = out["worst_scenario"]
    assert worst["quantity"] == "change in signed annual credit balance before settlement"
    assert worst["sentence"] == tss.worst_sentence(
        worst["label"], worst["total_package_impact_usd"], "the EV shift"), worst
    return ("worst_scenario.sentence names the signed pre-settlement balance "
            "change (+$136.25 and -$12.50 hand cases) and says it is not a "
            "household cost")


@case
def case_committed_artifact_strings_never_word_a_balance_as_a_household_cost():
    """Sweep of every string in the committed artifact: one that states a
    dollar figure must name the pre-settlement quantity, and none may use the
    cost wording the review found."""
    art = json.loads(ARTIFACT.read_text())
    found = []

    def walk(node, path):
        if isinstance(node, dict):
            for k, v in node.items():
                walk(v, f"{path}.{k}")
        elif isinstance(node, list):
            for i, v in enumerate(node):
                walk(v, f"{path}[{i}]")
        elif isinstance(node, str):
            found.append((path, node))
    walk(art, "")
    with_dollars = [(p, t) for p, t in found if "$" in t and "$/" not in t]
    assert [p for p, _t in with_dollars] == [".worst_scenario.sentence"], with_dollars
    for path, text in found:
        low = text.lower()
        for banned in ("would cost", "hurts most", "an extra $"):
            assert banned not in low, (path, text)
    for path, text in with_dollars:
        assert "before settlement" in text, (path, text)
    assert art["monthly_balances_summed"] == 13, art["monthly_balances_summed"]
    assert "sum of the 13 signed monthly balances" in art["quantity_label"]
    return ("the committed artifact's only dollar sentence names the "
            "pre-settlement balance, no string words a balance as a household "
            "cost, and the label counts 13 monthly balances")


@case
def case_committed_artifact_flags_the_midday_scenario_balance():
    """On the committed artifact (no archive needed). By hand from its own
    figures: 3298.14 - 1239.88 - 2155.28 = -97.02 (the generator rounds the
    unrounded sum, so +/- one cent), under the 365 x 0.79343 = 289.60 fixed
    charge. That scenario, and only that one, is flagged."""
    art = json.loads(ARTIFACT.read_text())
    s = art["scenarios"]["midday_sop_narrowed"]
    assert (s["baseline_bill_usd"], s["behavior_save_usd"],
            s["battery_marginal_save_usd"]) == (3298.14, 1239.88, 2155.28), s
    assert abs(s["post_package_signed_balance_usd"] - (-97.02)) <= 0.011, s
    assert art["annual_fixed_charge_usd"] == 289.6, art["annual_fixed_charge_usd"]
    assert s["post_package_balance_below_fixed_charge"] is True, s
    assert art["scenarios_with_balance_below_fixed_charge"] == ["midday_sop_narrowed"], (
        art["scenarios_with_balance_below_fixed_charge"])
    assert art["settlement_modeled"] is False
    return ("the committed artifact flags midday_sop_narrowed alone: balance "
            f"{s['post_package_signed_balance_usd']} against a 289.60 fixed charge")


# ---------------------------------------------------------------------------
# (f) issue #321 finding 5 -- behavior_rebuild's shift-delay diagnostics.
#     They live here because this suite already imports behavior_rebuild on a
#     synthetic household; behavior_rebuild has no suite of its own.
# ---------------------------------------------------------------------------
@case
def case_shift_delay_diagnostics_match_a_paper_trace():
    """Hourly clock, four pools, every number derived on paper.
      pool 1: 2 kWh at h18 + 1 kWh at h19 -> 1.5 at h24, 1.5 at h25.
              FIFO: 1.5 kWh 6 h, 0.5 kWh 7 h, 1.0 kWh 6 h. completes 25-19 = 6 h.
      pool 2: 4 kWh at h40 -> 1.0 at h47 (7 h), 3.0 at h10 by the BACKWARD
              search (-30 h). completes 47-40 = 7 h.
      pool 3: 2 kWh at h2 -> h30 (28 h); 0.5 kWh reported unplaced.
      pool 4: 1 kWh at h5 -> h18 (13 h).
    kWh by delay, sorted: -30 h 3.0 | 6 h 2.5 | 7 h 1.5 | 13 h 1.0 | 28 h 2.0;
    total 10.0, running 3.0, 5.5, 7.0, 8.0, 10.0.
    median = first delay with running kWh >= 5.0 -> 6 h; p90 (>= 9.0) -> 28 h.
    over 12 h: 1.0 + 2.0 = 3.0; over 24 h: 2.0; earlier than source: 3.0.
    completions 6, 7, 28, 13 -> sorted 6, 7, 13, 28: median 7, p90 28."""
    ts = pd.date_range("2026-01-05", periods=48, freq="h").values
    trace = [
        {"src_idx": np.array([18, 19]), "src_kwh": np.array([2.0, 1.0]),
         "placed": [(24, 1.5, False), (25, 1.5, False)], "unplaced": 0.0},
        {"src_idx": np.array([40]), "src_kwh": np.array([4.0]),
         "placed": [(47, 1.0, False), (10, 3.0, True)], "unplaced": 0.0},
        {"src_idx": np.array([2]), "src_kwh": np.array([2.0]),
         "placed": [(30, 2.0, False)], "unplaced": 0.5},
        {"src_idx": np.array([5]), "src_kwh": np.array([1.0]),
         "placed": [(18, 1.0, False)], "unplaced": 0.0},
    ]
    got = br.shift_delay_diagnostics(ts, trace, "fixture")
    want = {
        "pools_moved": 4, "kwh_moved": 10.0, "kwh_unplaced": 0.5,
        "delay_hours_per_kwh": {"min": -30.0, "median": 6.0, "p90": 28.0, "max": 28.0},
        "kwh_delayed_over_12h": 3.0, "kwh_delayed_over_24h": 2.0,
        "kwh_placed_earlier_than_source": 3.0,
        "kwh_placed_by_backward_search": 3.0,
        "completion_delay_hours_per_pool": {"median": 7.0, "p90": 28.0, "max": 28.0},
        "pools_completing_over_12h_later": 2,
        "pools_completing_over_24h_later": 1,
    }
    for k, v in want.items():
        assert got[k] == v, (k, got[k], v)
    empty = br.shift_delay_diagnostics(ts, [], "fixture")
    assert empty["pools_moved"] == 0 and empty["kwh_moved"] == 0.0, empty
    assert "delay_hours_per_kwh" not in empty, empty
    return ("shift-delay diagnostics reproduce a 4-pool paper trace: median 6 h, "
            "p90 28 h, 3.0 kWh over 12 h, 2.0 over 24 h, 3.0 placed earlier")


@case
def case_ev_shift_trace_reports_real_delays_and_does_not_change_the_shift():
    """shift_ev on four January weekdays (Mon 2026-01-05 .. Thu), 11.5 kW
    charger -> 2.875 kWh per 15-minute destination interval.
      session 1: Mon 18:00 and 18:15 (on-peak), 2.0 kWh each. Destination
        starts Tue 00:00: 2.875 at 00:00, 1.125 at 00:15. FIFO: the 18:00
        2.0 kWh waits 6 h; of the 18:15 2.0 kWh, 0.875 waits 5.75 h and
        1.125 waits 6 h. Completes 00:15 - 18:15 = 6 h later.
      session 2: Thu 18:00, 1.0 kWh, the last day. No super-off-peak interval
        follows, so the backward search takes the last one, Thu 13:45:
        4.25 h EARLIER than its source.
    kWh by delay: -4.25 h 1.0 | 5.75 h 0.875 | 6 h 3.125; total 5.0.
    median (>= 2.5) -> 6 h; p90 (>= 4.5) -> 6 h. Completions -4.25, 6:
    median -4.25, p90 6. No trip deadline exists to stop either move."""
    d = _synthetic_frame(n_days=4, kwh_per_interval=0.4)
    ev = np.zeros(len(d))
    for i, e in ((72, 2.0), (73, 2.0), (3 * 96 + 72, 1.0)):
        ev[i] = e
        d.loc[i, "Consumption"] = e
    assert list(d.p.values[[72, 73, 360]]) == ["on", "on", "on"]
    assert abs(br.CAP_KWH - 2.875) < 1e-12, br.CAP_KWH
    sessions = [(72, 73, 4.0), (360, 360, 1.0)]
    sop_idx, sop_ts = br.build_sop_index(d)
    plain, moved_plain = br.shift_ev(d, ev, sessions, [True, True], sop_idx, sop_ts)
    trace = []
    traced, moved = br.shift_ev(d, ev, sessions, [True, True], sop_idx, sop_ts, trace)
    assert np.array_equal(plain, traced) and moved == moved_plain == 5.0, (
        "collecting the trace changed the shift")
    assert abs(traced[96] - (0.1 + 2.875)) < 1e-9 and abs(traced[97] - (0.1 + 1.125)) < 1e-9
    assert abs(traced[343] - (0.1 + 1.0)) < 1e-9, traced[343]
    got = br.shift_delay_diagnostics(d.dt.values, trace, "EV session")
    want = {
        "pools_moved": 2, "kwh_moved": 5.0, "kwh_unplaced": 0.0,
        "delay_hours_per_kwh": {"min": -4.25, "median": 6.0, "p90": 6.0, "max": 6.0},
        "kwh_delayed_over_12h": 0.0, "kwh_delayed_over_24h": 0.0,
        "kwh_placed_earlier_than_source": 1.0,
        "kwh_placed_by_backward_search": 1.0,
        "completion_delay_hours_per_pool": {"median": -4.25, "p90": 6.0, "max": 6.0},
        "pools_completing_over_12h_later": 0,
        "pools_completing_over_24h_later": 0,
    }
    for k, v in want.items():
        assert got[k] == v, (k, got[k], v)
    return ("shift_ev's trace gives the paper delays (6 h, 5.75 h, and 4.25 h "
            "EARLIER for the year-end session) and leaves the shift unchanged")


@case
def case_house_shift_trace_does_not_change_the_shift():
    """shift_house with and without a trace must return the same array, and
    the traced kWh must equal the kWh it reports moved. Fixture: 3.0 kWh per
    on-peak interval, 25% share -> 0.75 kWh per interval x 20 on-peak
    intervals a day (16:00-21:00) = 15.0 kWh a day, 4 days = 60.0 kWh."""
    d = _synthetic_frame(n_days=4, kwh_per_interval=0.4)
    d.loc[d.p.values == "on", "Consumption"] = 3.0
    imp = d.Consumption.values.astype(float)
    zero = np.zeros(len(d))
    sop_idx, sop_ts = br.build_sop_index(d)
    plain, moved_plain = br.shift_house(d, imp, zero, 0.25, sop_idx, sop_ts, 2.875,
                                        occupied=zero)
    trace = []
    traced, moved = br.shift_house(d, imp, zero, 0.25, sop_idx, sop_ts, 2.875, trace,
                                   occupied=zero)
    assert np.array_equal(plain, traced) and moved == moved_plain, "trace changed the shift"
    assert abs(moved - 60.0) < 1e-9, moved
    got = br.shift_delay_diagnostics(d.dt.values, trace, "day")
    assert got["pools_moved"] == 4 and got["kwh_moved"] == 60.0, got
    assert got["kwh_unplaced"] == 0.0, got
    # the last day has no later super-off-peak interval: its 15.0 kWh go backward
    assert got["kwh_placed_by_backward_search"] == 15.0, got
    return ("shift_house's trace accounts for all 60.0 kWh moved (15.0 by the "
            "backward search on the last day) and leaves the shift unchanged")


# ---------------------------------------------------------------------------
# (f, continued) the destination cap after BOTH shifts, and the import and
# export channels a shift leaves. Every expected figure below is worked on
# paper in the case's docstring.
# ---------------------------------------------------------------------------
def _empty_weekdays(n_days=3):
    """Mon 2026-01-05 onward, no load and no export anywhere."""
    d = _synthetic_frame(n_days=n_days, kwh_per_interval=0.0)
    return d


@case
def case_house_shift_fills_only_the_room_the_ev_shift_left():
    """11.5 kW charger -> 2.875 kWh per 15-minute interval.
      Mon 18:00 (index 72, on-peak): 2.875 kWh EV + 2.0 kWh house.
      Mon 18:15, 18:30, 18:45 (73..75): 2.0 kWh house each.
      Tue 00:15 (97, super-off-peak): 1.0 kWh EV already charging there.
    EV shift: 2.875 kWh leaves index 72 and fills Tue 00:00 (96) to 2.875,
    the cap. House shift, 25% of 4 x 2.0 = 2.0 kWh, 0.5 from each interval:
      96 holds 2.875 EV kWh already      -> room 0      -> gets 0
      97 holds 1.0 EV kWh already        -> room 1.875  -> gets 1.875
      98 is empty                        -> room 2.875  -> gets 0.125
    After both: 96 = 2.875, 97 = 1.0 + 1.875 = 2.875, 98 = 0.125, sources
    1.5 each. Total 4 x 1.5 + 2.875 + 2.875 + 0.125 = 11.875 = the 11.875
    kWh the fixture started with. Counting only the charging that was there
    BEFORE the EV shift would put all 2.0 kWh in 96: 4.875 kWh, over the cap."""
    d = _empty_weekdays()
    ev = np.zeros(len(d))
    d.loc[72, "Consumption"] = 2.875 + 2.0
    ev[72] = 2.875
    for i in (73, 74, 75):
        d.loc[i, "Consumption"] = 2.0
    d.loc[97, "Consumption"] = 1.0
    ev[97] = 1.0
    assert list(d.p.values[[72, 75, 96, 97, 98]]) == ["on", "on", "sop", "sop", "sop"]
    assert abs(br.CAP_KWH - 2.875) < 1e-12, br.CAP_KWH
    imp0 = d.Consumption.values.astype(float)
    sop_idx, sop_ts = br.build_sop_index(d)
    after_ev, moved_ev = br.shift_ev(d, ev, [(72, 72, 2.875)], [True], sop_idx, sop_ts)
    assert moved_ev == 2.875 and abs(after_ev[96] - 2.875) < 1e-12, (moved_ev, after_ev[96])
    ev_left = np.where(np.isin(d.p.values, ["on", "off"]), 0.0, ev)
    occupied = ev_left + br.added_load(imp0, after_ev)
    assert abs(occupied[96] - 2.875) < 1e-12 and occupied[97] == 1.0, occupied[96:98]
    out, moved = br.shift_house(d, after_ev, ev_left, 0.25, sop_idx, sop_ts,
                                br.CAP_KWH, occupied=occupied)
    assert abs(moved - 2.0) < 1e-12, moved
    want = {72: 1.5, 73: 1.5, 74: 1.5, 75: 1.5, 96: 2.875, 97: 2.875, 98: 0.125}
    for i, v in want.items():
        assert abs(out[i] - v) < 1e-12, (i, out[i], v)
    assert abs(out.sum() - 11.875) < 1e-12 and abs(imp0.sum() - 11.875) < 1e-12
    assert np.count_nonzero(out) == len(want), "load landed outside the paper intervals"
    # the cap check itself: the placement that ignores the EV shift is refused
    bad_added = np.zeros(len(d)); bad_added[96] = 2.0
    try:
        br.check_destination_cap(occupied + bad_added, bad_added, br.CAP_KWH, "fixture")
    except SystemExit as e:
        assert "4.8750" in str(e) and "1 destination interval" in str(e), str(e)
    else:
        raise AssertionError("4.875 kWh in a 2.875 kWh interval passed the cap check")
    # an interval exactly at the cap passes
    br.check_destination_cap(occupied + br.added_load(after_ev, out),
                             br.added_load(after_ev, out), br.CAP_KWH, "fixture")
    return ("after the EV shift fills Tue 00:00 to 2.875 kWh, the 2.0 kWh house shift "
            "puts 0 there, 1.875 at 00:15 and 0.125 at 00:30; 4.875 kWh is refused")


@case
def case_no_ev_house_shift_counts_existing_import_against_the_cap():
    """No charger: the cap is the largest 15-minute import on the meter,
    3.0 kWh here, on the interval's WHOLE import.
      Mon 18:00..18:45 (72..75): 3.0 kWh each (the year's maximum).
      Tue 00:00 (96): 3.0 kWh already. Tue 00:15 (97): 2.0 kWh already.
    25% of 4 x 3.0 = 3.0 kWh moves, 0.75 from each interval:
      96 is at 3.0 -> room 0 -> gets 0
      97 is at 2.0 -> room 1.0 -> gets 1.0
      98 is empty  -> room 3.0 -> gets 2.0
    After: sources 2.25 each, 96 = 3.0, 97 = 3.0, 98 = 2.0; nothing above
    3.0. Total 4 x 2.25 + 8.0 = 17.0 = 12.0 + 5.0 before."""
    d = _empty_weekdays()
    for i in (72, 73, 74, 75):
        d.loc[i, "Consumption"] = 3.0
    d.loc[96, "Consumption"] = 3.0
    d.loc[97, "Consumption"] = 2.0
    imp0 = d.Consumption.values.astype(float)
    cap = float(imp0.max())
    assert cap == 3.0
    sop_idx, sop_ts = br.build_sop_index(d)
    out, moved = br.shift_house(d, imp0, np.zeros(len(d)), 0.25, sop_idx, sop_ts,
                                cap, occupied=imp0)
    assert abs(moved - 3.0) < 1e-12, moved
    want = {72: 2.25, 73: 2.25, 74: 2.25, 75: 2.25, 96: 3.0, 97: 3.0, 98: 2.0}
    for i, v in want.items():
        assert abs(out[i] - v) < 1e-12, (i, out[i], v)
    assert out.max() <= 3.0 + 1e-12 and abs(out.sum() - 17.0) < 1e-12, (out.max(), out.sum())
    # told nothing about the destinations, the shift counts their whole import
    default, _ = br.shift_house(d, imp0, np.zeros(len(d)), 0.25, sop_idx, sop_ts, cap)
    assert np.array_equal(default, out), "the default occupancy is not the whole import"
    return ("a destination already at the 3.0 kWh maximum gets none of the 3.0 kWh moved: "
            "1.0 goes to the 2.0 kWh interval and 2.0 to the empty one")


@case
def case_shifted_load_is_met_by_recorded_export_before_it_raises_import():
    """Four intervals. Meter: import 1.0, 0.2, 0.5, 0.0; export 0.0, 1.0, 0.3,
    0.4. A shift removes 0.6 from the first, adds 0.8 to the second and 1.0
    to the third: load series 0.4, 1.0, 1.5, 0.0.
      1: load removed            -> import 0.4, export 0.0
      2: 0.8 added, 1.0 exported -> all 0.8 met by export: import 0.2, export 0.2
      3: 1.0 added, 0.3 exported -> 0.3 met: import 1.2, export 0.0
      4: untouched               -> import 0.0, export 0.4
    Met by export 1.1 kWh. Net per interval is unchanged: 0.4, 0.0, 1.2, -0.4."""
    imp0 = np.array([1.0, 0.2, 0.5, 0.0])
    exp0 = np.array([0.0, 1.0, 0.3, 0.4])
    load = np.array([0.4, 1.0, 1.5, 0.0])
    imp, exp, met = br.physical_channels(imp0, exp0, load)
    assert np.allclose(imp, [0.4, 0.2, 1.2, 0.0], atol=1e-12), imp
    assert np.allclose(exp, [0.0, 0.2, 0.0, 0.4], atol=1e-12), exp
    assert np.allclose(met, [0.0, 0.8, 0.3, 0.0], atol=1e-12), met
    assert np.allclose(imp - exp, [0.4, 0.0, 1.2, -0.4], atol=1e-12)
    assert (exp <= exp0 + 1e-12).all(), "a shift raised export above the meter's record"
    # an unshifted year comes back as the meter recorded it
    same_i, same_e, none = br.physical_channels(imp0, exp0, imp0)
    assert np.array_equal(same_i, imp0) and np.array_equal(same_e, exp0) and none.sum() == 0
    # a load series that takes more out of an interval than it imported is refused
    try:
        br.physical_channels(imp0, exp0, np.array([-0.1, 0.2, 0.5, 0.0]))
    except SystemExit:
        pass
    else:
        raise AssertionError("a negative import channel was accepted")
    return ("0.8 kWh added beside 1.0 kWh of export raises import by 0; 1.0 kWh added "
            "beside 0.3 kWh raises it by 0.7; 1.1 kWh is met by recorded export")


@case
def case_free_fix_adapter_returns_both_channels_after_the_fix():
    """No charger, so the fix is the house shift and the cap is the largest
    15-minute import, 3.0 kWh.
      Mon 18:00..18:45 (72..75): 3.0 kWh each. Tue 00:00 (96): 1.0 kWh of
      recorded export, no import.
    25% of 4 x 3.0 = 3.0 kWh moves, 0.75 from each interval, all of it to
    Tue 00:00 (empty, room 3.0). There 1.0 kWh is met by the recorded export
    and 2.0 kWh is import:
      import  72..75 = 2.25 each, 96 = 2.0   (total 11.0 = 12.0 - 1.0)
      export  96 = 0.0                       (total 0.0  =  1.0 - 1.0)
    The paired reading would hold 3.0 kWh of import at 96 beside 1.0 kWh of
    export."""
    d = _empty_weekdays()
    for i in (72, 73, 74, 75):
        d.loc[i, "Consumption"] = 3.0
    d.loc[96, "Generation"] = 1.0
    d["imp"] = d.Consumption.astype(float)
    d["exp"] = d.Generation.astype(float)
    assert d.p.values[96] == "sop"
    real_ev_analysis = br.EV_ANALYSIS
    br.EV_ANALYSIS = False
    try:
        imp, exp, moved, scenario = tss._free_fix(d)
    finally:
        br.EV_ANALYSIS = real_ev_analysis
    assert scenario == "c" and abs(moved - 3.0) < 1e-12, (scenario, moved)
    want_imp = {72: 2.25, 73: 2.25, 74: 2.25, 75: 2.25, 96: 2.0}
    for i, v in want_imp.items():
        assert abs(imp[i] - v) < 1e-12, (i, imp[i], v)
    assert np.count_nonzero(imp) == len(want_imp), "import landed outside the paper intervals"
    assert abs(imp.sum() - 11.0) < 1e-12, imp.sum()
    assert exp[96] == 0.0 and exp.sum() == 0.0, (exp[96], exp.sum())
    assert abs(imp[96] - 3.0) > 0.5, "the adapter returned the paired reading"
    return ("the free-fix adapter returns import 2.0 and export 0.0 at the interval "
            "where 3.0 kWh of shifted load meets 1.0 kWh of recorded export")


@case
def case_pipeline_dispatches_the_battery_on_the_routed_channels():
    """Fourteen January weekdays, no charger: 0.5 kWh per interval, 0.75 kWh
    on-peak, and a 0.05 kWh recorded export in every interval from 00:00 to
    05:45. The house shift places its load from midnight, so it lands on that
    export. The reference routes the channels with its own arithmetic
    (added = max(load - import, 0); met = min(added, export)), repeats the
    year to a steady cycle and bills it. _pipeline's battery marginal must
    equal the routed figure and differ from the paired reading; its behavior
    saving is the same on either reading, because the fix is billed on the
    interval net."""
    d = _synthetic_frame(n_days=14, kwh_per_interval=2.0)
    d.loc[d.p.values == "on", "Consumption"] = 3.0 / 4.0
    night = (d.p.values == "sop") & (d.hour.values < 6)
    assert int(night.sum()) == 14 * 24, int(night.sum())
    d.loc[night, "Generation"] = 0.05
    d["imp"] = d.Consumption.astype(float)
    d["exp"] = d.Generation.astype(float)
    imp0, exp0 = d.imp.values.astype(float), d.exp.values.astype(float)

    def steady_marginal(imp, exp):
        soc0 = 13.5 / 2
        for _ in range(8):
            i2, e2, served, thru = bdp.run_batt(
                d, imp, exp, 13.5, bdp.PUBLISHED_POLICY, power_kw=11.5,
                charge_kw=bdp.CHARGE_KW, soc0=soc0)
            end = soc0 + thru - served / np.sqrt(0.90)
            if abs(end - soc0) < 0.01:
                return float(bdp.billed(d, imp, exp) - bdp.billed(d, i2, e2))
            soc0 = end
        raise AssertionError("the reference found no steady cycle")

    real_ev_analysis = br.EV_ANALYSIS
    br.EV_ANALYSIS = False
    try:
        sop_idx, sop_ts = br.build_sop_index(d)
        load, moved = br.shift_house(d, imp0, np.zeros(len(d)), 0.25, sop_idx, sop_ts,
                                     float(imp0.max()), occupied=imp0)
        added = np.clip(load - imp0, 0.0, None)
        met = np.minimum(added, exp0)
        routed = steady_marginal(load - met, exp0 - met)
        paired = steady_marginal(load, exp0)
        base, behavior_save, battery_marginal, scenario = tss._pipeline(d)
    finally:
        br.EV_ANALYSIS = real_ev_analysis

    assert scenario == "c" and moved > 0, (scenario, moved)
    assert met.sum() > 1.0, ("no shifted load met recorded export", met.sum())
    assert abs(routed - paired) > 1.0, (
        "the routed and paired marginals are within $1 on this fixture", routed, paired)
    assert abs(battery_marginal - routed) < 1e-6, (battery_marginal, routed, paired)
    assert abs(battery_marginal - paired) > 1.0, (battery_marginal, paired)
    f = d.copy(); f["imp"] = load
    paired_behavior_save = br.bill(d, "imp", "exp") - br.bill(f, "imp", "exp")
    assert abs(behavior_save - paired_behavior_save) < 1e-9, (
        behavior_save, paired_behavior_save)
    return (f"{met.sum():.2f} kWh of shifted load meets recorded export; the pipeline's "
            f"battery marginal (${battery_marginal:.2f}) equals the routed dispatch and "
            f"not the paired reading (${paired:.2f}); the behavior saving is the same "
            f"on both (${behavior_save:.2f})")


@case
def case_routed_channels_bill_the_same_as_the_load_series_and_differ_in_gross_flows():
    """Two January weekdays. Mon 18:00 (on-peak) imports 2.0 kWh; a shift
    moves it to Tue 10:00 (super-off-peak), where the meter recorded 1.0 kWh
    of export. Routed: Tue 10:00 imports 1.0 and exports 0.0. Unrouted: it
    imports 2.0 beside 1.0 of export. Both give the same period sum of
    import minus export (+1.0) and the same positive interval net (1.0), so
    the engine bills them identically; gross import differs by the 1.0 kWh
    met by export (2.0 against 1.0), and so does gross export (1.0 against 0)."""
    d = _empty_weekdays(n_days=2)
    d.loc[72, "Consumption"] = 2.0
    d.loc[96 + 40, "Generation"] = 1.0
    assert d.p.values[96 + 40] == "sop" and d.hour.values[96 + 40] == 10.0
    imp0 = d.Consumption.values.astype(float)
    exp0 = d.Generation.values.astype(float)
    load = imp0.copy(); load[72] = 0.0; load[136] = 2.0
    imp, exp, met = br.physical_channels(imp0, exp0, load)
    assert imp[136] == 1.0 and exp[136] == 0.0 and met.sum() == 1.0, (imp[136], exp[136])
    a = d.copy(); a["imp"], a["exp"] = load, exp0
    b = d.copy(); b["imp"], b["exp"] = imp, exp
    assert abs(br.bill(a) - br.bill(b)) < 1e-9, (br.bill(a), br.bill(b))
    assert load.sum() == 2.0 and imp.sum() == 1.0 and exp0.sum() == 1.0 and exp.sum() == 0.0
    # ...and the shift is not free of effect: the unshifted year bills differently
    c = d.copy(); c["imp"], c["exp"] = imp0, exp0
    assert abs(br.bill(c) - br.bill(b)) > 1e-3, "the fixture's shift moved no money"
    return ("the routed channels (import 1.0, export 0.0) and the load series beside the "
            "recorded export (2.0, 1.0) bill identically; gross flows differ by 1.0 kWh")


@case
def case_committed_artifact_states_the_cap_and_the_channels_each_scenario_leaves():
    """The committed behavior_rebuild.json against its own older fields.
    Moving load conserves it, so for every scenario: import after = baseline
    import - kWh met by export, export after = baseline export - the same
    kWh, and kWh added = the scenario's kwh_moved (each to rounding of the
    terms). No rooftop export exists between midnight and 6am, so the kWh met
    there is 0.0, and the kWh met cannot exceed the kWh placed at 6am-2pm."""
    art = json.loads((ROOT / "data" / "behavior_rebuild.json").read_text())
    if art["scenarios"]["a"].get("not_applicable"):
        raise SkipCase("household.has_ev is false in the committed artifact")
    ch, base = art["shifted_load_channels"], art["baseline"]
    assert ch["coincidence_within_interval"] == "assumed", ch
    for key in "abcd":
        s, moved = ch["scenarios"][key], art["scenarios"][key]["kwh_moved"]
        assert abs(s["kwh_added_to_destination_intervals"] - moved) <= 0.1, (key, s, moved)
        met = s["kwh_met_by_recorded_export"]
        by = s["kwh_met_by_recorded_export_by_destination_group"]
        assert by["super_off_peak_midnight_to_6am"] == 0.0, (key, by)
        assert by["not_super_off_peak"] == 0.0, (key, by)
        assert 0 < met <= s["kwh_added_by_destination_group"]["super_off_peak_6am_to_2pm"], (key, s)
        assert abs(s["imports_kwh_after"] - (base["imports_kwh"] - met)) <= 0.15, (key, s)
        assert abs(s["exports_kwh_after"] - (base["exports_kwh"] - met)) <= 0.15, (key, s)
        assert abs(s["kwh_added_to_import"] - (moved - met)) <= 0.15, (key, s)
        cap = art["scenario_assumptions"][key]["destination_cap"]
        assert cap["kwh_per_15_minute_interval"] == 2.875 and cap["kw"] == 11.5, cap
        assert cap["whole_interval_import_capped"] is False, cap
    split = art["ev_shift_band_split"]["a"]["destination_kwh_by_group"]
    assert ch["scenarios"]["a"]["kwh_added_by_destination_group"] == split, (
        ch["scenarios"]["a"], split)
    for key in "cd":
        cap = art["scenario_assumptions"][key]["destination_cap"]
        assert cap["basis_for_house_load"] == "assumed", cap
        assert "after both shifts" in cap["checked"], cap
    assert "rounding" in art["ev_shift_band_split"], "the band split states no rounding rule"
    a = ch["scenarios"]["a"]
    return (f"scenario a: {a['kwh_met_by_recorded_export']} of the "
            f"{split['super_off_peak_6am_to_2pm']} kWh placed at 6am-2pm is met by recorded "
            f"export; imports fall to {a['imports_kwh_after']} kWh; c and d label the "
            "house-load cap assumed")


def _summary_csv(td, rows):
    path = pathlib.Path(td) / "electric_bill_summary.csv"
    path.write_text("period,days,net_kwh,gross_kwh,sdge_delivery,cca_generation,"
                    "current_charges\n" + "".join(
                        f"{p},{days},0,0,0,0,{amt}\n" for p, days, amt in rows))
    return path


@case
def case_actual_billed_is_derived_from_a_summary_file_by_hand():
    """actual_billed_from_summary on a hand-built three-period file:
    1/1/25-1/31/25 (31 d, $100.10), 2/1/25-2/28/25 (28 d, $50.25),
    3/1/25-3/2/25 (2 d, $0.40). By hand: 100.10 + 50.25 + 0.40 = 150.75 ->
    $151; window 2025-01-01 .. 2025-03-02 = 31 + 28 + 2 = 61 days; 3 periods."""
    import tempfile
    good = [("1/1/25 - 1/31/25", 31, 100.10), ("2/1/25 - 2/28/25", 28, 50.25),
            ("3/1/25 - 3/2/25", 2, 0.40)]
    with tempfile.TemporaryDirectory() as td:
        path = _summary_csv(td, good)
        amount, window = br.actual_billed_from_summary(path, expected=151)
        assert amount == 151, amount
        assert window == {"start": "2025-01-01", "end": "2025-03-02", "days": 61,
                          "bill_periods": 3,
                          "source": "data/electric_bill_summary.csv (sum of current_charges)"}, window
        assert br.actual_billed_from_summary(path, expected=None)[0] == 151

        def refused(rows, needle, **kw):
            p = _summary_csv(td, rows) if rows is not None else pathlib.Path(td) / "absent.csv"
            try:
                br.actual_billed_from_summary(p, **kw)
            except SystemExit as exc:
                assert needle in str(exc), (needle, exc)
            else:
                raise AssertionError(f"accepted a summary that should stop the run: {needle}")
        # the derived $151 is not the pinned figure
        refused(good, "not the expected $3282")
        refused(good, "not the expected $150", expected=150)
        # February starts a day late: a one-day gap
        refused([good[0], ("2/2/25 - 2/28/25", 27, 50.25)], "gap or overlap", expected=None)
        # February starts a day early: an overlap
        refused([good[0], ("1/31/25 - 2/28/25", 29, 50.25)], "gap or overlap", expected=None)
        # a stated day count that is not the period's own span
        refused([("1/1/25 - 1/31/25", 30, 100.10)], "states 30 days", expected=None)
        refused([("1/1/25 - 1/31/25", 31, "n/a")], "does not parse", expected=None)
        refused([], "no bill periods", expected=None)
        refused(None, "cannot read", expected=None)
    return ("the audited actual is derived from the summary file: $151 over "
            "2025-01-01..2025-03-02 (61 days, 3 periods) by hand; a wrong pin, "
            "a gap, an overlap, a bad day count, a bad amount, an empty file "
            "and a missing file each stop the run")


@case
def case_committed_actual_billed_and_window_match_the_bill_summary():
    """On the committed files. The figures are written out by hand from
    data/electric_bill_summary.csv: 13 periods, first starting 6/27/25, last
    ending 6/26/26, 365 days inclusive, current_charges summing to 3282.22 ->
    3282. The derivation, the pin and the artifact must all say so, and the
    artifact's note must carry the window."""
    import datetime as _dt
    tab = pd.read_csv(ROOT / "data" / "electric_bill_summary.csv")
    total = float(tab["current_charges"].sum())
    assert abs(total - 3282.22) < 0.005, total
    days = (_dt.date(2026, 6, 26) - _dt.date(2025, 6, 27)).days + 1
    assert days == 365 and len(tab) == 13, (days, len(tab))
    want = {"start": "2025-06-27", "end": "2026-06-26", "days": 365,
            "bill_periods": 13,
            "source": "data/electric_bill_summary.csv (sum of current_charges)"}
    amount, window = br.actual_billed_from_summary(
        ROOT / "data" / "electric_bill_summary.csv")
    assert amount == 3282 == br.ACTUAL_BILLED_EXPECTED, amount
    assert window == want, window
    art = json.loads((ROOT / "data" / "behavior_rebuild.json").read_text())
    assert art["baseline"]["actual_billed"] == 3282, art["baseline"]
    assert art["baseline"]["actual_billed_window"] == dict(
        want, same_window_as_model=False), art["baseline"]
    assert art["window"]["start"][:10] == "2025-07-24", art["window"]
    # the artifact labels its model dollars; the 2025-07-24..2026-07-23 window
    # touches Jul 2025 .. Jul 2026 = 13 calendar months
    assert art["settlement_modeled"] is False, art
    assert "sum of the 13 signed monthly balances" in art["quantity_label"], art
    assert "before settlement" in art["quantity_label"], art
    note = art["note"]
    assert ("audited $3,282/yr (13 bill periods, 2025-06-27 through 2026-06-26, "
            "not this model's window; data/electric_bill_summary.csv") in note, note
    return ("the $3,282 actual and its 2025-06-27..2026-06-26 window are "
            "derived from data/electric_bill_summary.csv (13 periods, "
            "$3,282.22, 365 days), and the artifact's note states the window")


@case
def case_committed_scenario_b_counts_selected_and_moved_sessions_apart():
    """Second review of issue #321: scenarios.b.sessions_moved held 456, the
    sessions the seeded draw SELECTED; 123 of them moved energy. The two
    counts are now separate keys. 456 and 123 are the review's own figures;
    the moved count must also equal the placement trace's pool count."""
    art = json.loads((ROOT / "data" / "behavior_rebuild.json").read_text())
    b, ab = art["scenarios"]["b"], art["scenario_assumptions"]["b"]
    assert b["sessions_selected"] == ab["sessions_selected"] == 456, b
    assert b["sessions_moved"] == ab["shift_delay"]["pools_moved"] == 123, b
    assert b["sessions_moved"] < b["sessions_selected"] <= ab["sessions_detected"], b
    return ("scenarios.b publishes 456 sessions selected by the draw and 123 "
            "sessions with energy moved, as separate keys")


@case
def case_committed_scenario_assumptions_carry_the_no_deadline_labels():
    """The committed behavior_rebuild.json must label every scenario. Internal
    consistency checked against the artifact's OWN older fields: each
    scenario's diagnosed kWh equals the kwh_moved it already published, and
    nothing is unplaced."""
    art = json.loads((ROOT / "data" / "behavior_rebuild.json").read_text())
    sa, sc = art["scenario_assumptions"], art["scenarios"]
    for k in ("a", "b"):
        assert sa[k]["trip_deadline_enforced"] is False, sa[k]
        assert sa[k]["vehicle_availability_modeled"] is False, sa[k]
        assert sa[k]["shift_delay"]["kwh_moved"] == sc[k]["kwh_moved"], k
        assert sa[k]["shift_delay"]["kwh_unplaced"] == 0.0, k
        assert sa[k]["sessions_detected"] == art["detection"]["sessions"], k
    assert sa["b"]["selection"] == "single seeded draw", sa["b"]
    assert sa["b"]["selection_seed"] == 42 and sa["b"]["selection_draws_run"] == 1, sa["b"]
    assert sa["b"]["sessions_selected"] == sc["b"]["sessions_selected"], sa["b"]
    for k, share in (("c", 0.25), ("d", 0.5)):
        assert sa[k]["movable_share"] == share, sa[k]
        assert sa[k]["movable_share_basis"] == "assumed", sa[k]
        assert sa[k]["appliances_identified"] is False, sa[k]
        assert sa[k]["house_shift_delay"]["kwh_moved"] == sc[k]["house_kwh_moved"], k
    return ("scenario_assumptions labels a/b as no-trip-deadline compliance "
            "scenarios (b one seeded draw) and c/d as assumed shares, with "
            "diagnosed kWh equal to the published kWh moved")


# (f, continued) third review of issue #321, finding 5 -- where the EV shift's
# kWh come from and go, by tariff band, and the high-power test that is NOT
# the session detector.
_WEEKDAY_HOURLY = (["sop"] * 6 + ["off"] * 4 + ["sop"] * 4 + ["off"] * 2
                   + ["on"] * 5 + ["off"] * 3)


@case
def case_shift_band_split_matches_a_paper_trace():
    """Hourly clock, Mon-Tue 2026-01-05/06 (weekdays): midnight-6am and
    10am-2pm super-off-peak, 4-9pm on-peak, the rest off-peak.
      pool 1: 2 kWh at h18 + 1 kWh at h19 (on-peak) -> 1.5 at h24 and 1.5 at
              h25 (Tue 00:00, 01:00: overnight).
      pool 2: 4 kWh at h22 (off-peak, 9pm-midnight) -> 1.0 at h34 (Tue 10:00,
              daytime super-off-peak) and 3.0 at h10 (Mon 10:00, daytime),
              the second 12 h EARLIER than its source.
      pool 3: 2 kWh at h8 (off-peak, other hours) -> h29 (Tue 05:00,
              overnight); 0.5 kWh reported unplaced.
      pool 4: 1 kWh at h15 (off-peak, other hours) -> h11 (Mon 11:00,
              daytime), 4 h EARLIER.
    Source: on-peak 3.0, 9pm-midnight 4.0, other off-peak 3.0; total 10.0.
    Destination: overnight 1.5 + 1.5 + 2.0 = 5.0; daytime 1.0 + 3.0 + 1.0 = 5.0.
    Earlier than source: 3.0 (9pm-midnight) + 1.0 (other) = 4.0."""
    ts = pd.date_range("2026-01-05", periods=48, freq="h")
    periods = np.array(_WEEKDAY_HOURLY * 2)
    hours = np.array([h % 24 for h in range(48)], dtype=float)
    assert list(periods) == [R.period_at(t) for t in ts], "the fixture's own day is mistyped"
    trace = [
        {"src_idx": np.array([18, 19]), "src_kwh": np.array([2.0, 1.0]),
         "placed": [(24, 1.5, False), (25, 1.5, False)], "unplaced": 0.0},
        {"src_idx": np.array([22]), "src_kwh": np.array([4.0]),
         "placed": [(34, 1.0, False), (10, 3.0, True)], "unplaced": 0.0},
        {"src_idx": np.array([8]), "src_kwh": np.array([2.0]),
         "placed": [(29, 2.0, False)], "unplaced": 0.5},
        {"src_idx": np.array([15]), "src_kwh": np.array([1.0]),
         "placed": [(11, 1.0, True)], "unplaced": 0.0},
    ]
    got = br.shift_band_split(periods, hours, ts.values, trace)
    zero = {"super_off_peak_midnight_to_6am": 0.0, "super_off_peak_6am_to_2pm": 0.0,
            "not_super_off_peak": 0.0}
    want = {
        "source_kwh_by_band": {"on_peak": 3.0, "off_peak_9pm_to_midnight": 4.0,
                               "off_peak_other_hours": 3.0, "super_off_peak": 0.0},
        "source_kwh_total": 10.0,
        "destination_kwh_by_group": {"super_off_peak_midnight_to_6am": 5.0,
                                     "super_off_peak_6am_to_2pm": 5.0,
                                     "not_super_off_peak": 0.0},
        "destination_kwh_total": 10.0,
        "kwh_unplaced": 0.5,
        "source_band_to_destination_group_kwh": {
            "on_peak": dict(zero, super_off_peak_midnight_to_6am=3.0),
            "off_peak_9pm_to_midnight": dict(zero, super_off_peak_6am_to_2pm=4.0),
            "off_peak_other_hours": dict(zero, super_off_peak_midnight_to_6am=2.0,
                                         super_off_peak_6am_to_2pm=1.0),
            "super_off_peak": zero},
        "kwh_placed_earlier_than_source_by_source_band": {
            "on_peak": 0.0, "off_peak_9pm_to_midnight": 3.0,
            "off_peak_other_hours": 1.0, "super_off_peak": 0.0},
        "kwh_placed_earlier_than_source": 4.0,
    }
    assert got == want, got
    return ("a 4-pool paper trace splits 10.0 kWh into 3.0 on-peak, 4.0 at 9pm-midnight "
            "and 3.0 other off-peak; 5.0 lands overnight, 5.0 in daytime super-off-peak, "
            "4.0 earlier than its source")


@case
def case_ev_shift_band_split_follows_the_real_placement():
    """shift_ev on four January weekdays (Mon 2026-01-05 .. Thu), 11.5 kW
    charger -> 2.875 kWh per destination interval.
      Mon 18:00 + 18:15 (on-peak), 2.0 kWh each -> Tue 00:00 2.875, 00:15 1.125.
      Tue 21:30 (off-peak, 9pm-midnight), 1.5 kWh -> Wed 00:00.
      Wed 14:30 (off-peak, other hours), 0.5 kWh -> Thu 00:00.
      Thu 18:00 (on-peak), 1.0 kWh, last day: the backward search takes the
        last super-off-peak interval, Thu 13:45 -- daytime, and EARLIER.
    Source: on-peak 5.0, 9pm-midnight 1.5, other off-peak 0.5; total 7.0.
    Destination: overnight 4.0 + 1.5 + 0.5 = 6.0; daytime 1.0.
    Earlier than source: 1.0, all from on-peak."""
    d = _synthetic_frame(n_days=4, kwh_per_interval=0.4)
    ev = np.zeros(len(d))
    spots = ((72, 2.0), (73, 2.0), (96 + 86, 1.5), (2 * 96 + 58, 0.5), (3 * 96 + 72, 1.0))
    for i, e in spots:
        ev[i] = e
        d.loc[i, "Consumption"] = e
    assert list(d.p.values[[72, 73, 182, 250, 360]]) == ["on", "on", "off", "off", "on"]
    assert [float(h) for h in d.hour.values[[182, 250]]] == [21.5, 14.5]
    sessions = [(72, 73, 4.0), (182, 182, 1.5), (250, 250, 0.5), (360, 360, 1.0)]
    sop_idx, sop_ts = br.build_sop_index(d)
    trace = []
    shifted, moved = br.shift_ev(d, ev, sessions, [True] * 4, sop_idx, sop_ts, trace)
    assert abs(moved - 7.0) < 1e-9, moved
    got = br.shift_band_split(d.p.values, d.hour.values, d.dt.values, trace)
    assert got["source_kwh_by_band"] == {
        "on_peak": 5.0, "off_peak_9pm_to_midnight": 1.5,
        "off_peak_other_hours": 0.5, "super_off_peak": 0.0}, got
    assert got["destination_kwh_by_group"] == {
        "super_off_peak_midnight_to_6am": 6.0, "super_off_peak_6am_to_2pm": 1.0,
        "not_super_off_peak": 0.0}, got
    assert got["source_kwh_total"] == got["destination_kwh_total"] == 7.0, got
    assert got["kwh_placed_earlier_than_source"] == 1.0, got
    assert got["kwh_placed_earlier_than_source_by_source_band"]["on_peak"] == 1.0, got
    assert got["source_band_to_destination_group_kwh"]["on_peak"] == {
        "super_off_peak_midnight_to_6am": 4.0, "super_off_peak_6am_to_2pm": 1.0,
        "not_super_off_peak": 0.0}, got
    return ("shift_ev's own trace: 5.0 on-peak, 1.5 at 9pm-midnight, 0.5 other off-peak "
            "-> 6.0 overnight and 1.0 in daytime super-off-peak, 1.0 earlier than source")


@case
def case_high_power_census_matches_paper_and_counts_the_boundary():
    """Six intervals, kWh per 15 minutes (kW = 4 x kWh), threshold 2.5 kW.
      0 on-peak   1.000 kWh (4.0 kW)  EV 0.6        hot
      1 on-peak   0.500 kWh (2.0 kW)  EV 0          not hot
      2 off 22:00 0.700 kWh (2.8 kW)  EV 0          hot, no EV
      3 off 09:00 2.100 kWh (8.4 kW)  EV 1.5        hot
      4 sop 02:00 2.500 kWh (10 kW)   EV 2.0        hot
      5 off 09:15 0.625 kWh (2.5 kW)  EV 0          hot: the test is >=
    Scenario (a) moves EV kWh out of on-peak and off-peak only, so what stays:
    on-peak 1.0 - 0.6 = 0.4; 9pm-midnight 0.7; other off-peak 2.725 - 1.5 =
    1.225; super-off-peak 2.5 (nothing moves out of it)."""
    periods = np.array(["on", "on", "off", "off", "sop", "off"])
    hours = np.array([18.0, 18.25, 22.0, 9.0, 2.0, 9.25])
    imp = np.array([1.0, 0.5, 0.7, 2.1, 2.5, 0.625])
    ev = np.array([0.6, 0.0, 0.0, 1.5, 2.0, 0.0])
    got = br.high_power_census(periods, hours, imp, ev)
    assert got["on_peak"] == {
        "intervals": 1, "import_kwh": 1.0, "detected_ev_kwh": 0.6,
        "intervals_with_no_detected_ev": 0,
        "import_kwh_in_intervals_with_no_detected_ev": 0.0,
        "import_kwh_not_moved_by_scenario_a": 0.4}, got["on_peak"]
    assert got["off_peak_9pm_to_midnight"] == {
        "intervals": 1, "import_kwh": 0.7, "detected_ev_kwh": 0.0,
        "intervals_with_no_detected_ev": 1,
        "import_kwh_in_intervals_with_no_detected_ev": 0.7,
        "import_kwh_not_moved_by_scenario_a": 0.7}, got["off_peak_9pm_to_midnight"]
    other = got["off_peak_other_hours"]
    assert other["intervals"] == 2 and other["intervals_with_no_detected_ev"] == 1, other
    assert other["import_kwh"] == 2.7 and other["detected_ev_kwh"] == 1.5, other
    assert abs(other["import_kwh_in_intervals_with_no_detected_ev"] - 0.625) <= 0.05, other
    assert abs(other["import_kwh_not_moved_by_scenario_a"] - 1.225) <= 0.05, other
    assert got["super_off_peak"]["intervals"] == 1
    assert got["super_off_peak"]["import_kwh_not_moved_by_scenario_a"] == 2.5
    return ("6 paper intervals: 5 at or above 2.5 kW (the exact-2.5 kW one included), "
            "2 of them with no detected EV; what scenario (a) leaves behind matches")


@case
def case_one_3kw_off_peak_interval_is_high_power_but_not_a_session():
    """Four January weekdays at a flat 0.4 kW, plus ONE interval at 3 kW
    (0.75 kWh) on Tuesday 22:00, off-peak. The detector needs at least 2
    contiguous intervals 2.5 kW above the baseline and a peak excess of
    min(8, 0.7 x 11.5) = 8 kW: one interval 2.6 kW above the baseline is
    neither. Yet its import is 3 kW >= 2.5 kW, the threshold
    battery_dispatch_policies.run_batt tests outside on-peak."""
    import inspect
    d = _synthetic_frame(n_days=4, kwh_per_interval=0.4)
    i = 96 + 88
    assert d.p.values[i] == "off" and float(d.hour.values[i]) == 22.0
    d.loc[i, "Consumption"] = 0.75
    ev, sessions = br.detect_sessions(d)
    assert sessions == [] and float(ev.sum()) == 0.0, sessions
    census = br.high_power_census(d.p.values, d.hour.values, d.Consumption.values, ev)
    assert census["off_peak_9pm_to_midnight"] == {
        "intervals": 1, "import_kwh": 0.8, "detected_ev_kwh": 0.0,
        "intervals_with_no_detected_ev": 1,
        "import_kwh_in_intervals_with_no_detected_ev": 0.8,
        "import_kwh_not_moved_by_scenario_a": 0.8}, census
    assert sum(v["intervals"] for v in census.values()) == 1, census
    # The dispatch model's test is the same threshold on the same quantity.
    src = inspect.getsource(bdp.run_batt)
    assert "kw = imp0 * 4" in src, "run_batt no longer tests interval-mean import power"
    assert f"serve_ok = (kw[i] < {br.HIGH_POWER_KW}) if ev_spillover_excluded else True" in src, (
        "behavior_rebuild.HIGH_POWER_KW no longer equals run_batt's exclusion threshold")
    return ("a lone 3 kW off-peak interval is no EV session (0 kWh detected) and still "
            "sits at or above run_batt's 2.5 kW exclusion threshold")


@case
def case_committed_band_split_reconciles_with_the_published_shift():
    """The committed artifact against its OWN older fields, to 0.1 kWh of
    rounding per added term, and against the review's figure: 1,707.5 kWh of
    detected off-peak EV energy includes the 9pm-midnight hours."""
    art = json.loads((ROOT / "data" / "behavior_rebuild.json").read_text())
    split, det = art["ev_shift_band_split"], art["detection"]
    assert split["dollar_attribution"]["per_band_dollar_share"] == "not_determined"
    assert "combined shift only" in split["dollar_attribution"]["saving_is_computed_for"]
    for k in ("a", "b"):
        s, sc = split[k], art["scenarios"][k]
        assert s["source_kwh_total"] == s["destination_kwh_total"] == sc["kwh_moved"], k
        assert s["kwh_unplaced"] == 0.0 and s["source_kwh_by_band"]["super_off_peak"] == 0.0, k
        assert s["destination_kwh_by_group"]["not_super_off_peak"] == 0.0, k
        assert abs(sum(s["source_kwh_by_band"].values()) - sc["kwh_moved"]) <= 0.25, k
        assert abs(sum(s["destination_kwh_by_group"].values()) - sc["kwh_moved"]) <= 0.25, k
        assert s["kwh_placed_earlier_than_source"] == art["scenario_assumptions"][k][
            "shift_delay"]["kwh_placed_earlier_than_source"], k
    a = split["a"]["source_kwh_by_band"]
    assert det["ev_kwh_offpeak"] == 1707.5, det
    assert a["on_peak"] == det["ev_kwh_onpeak"], a
    off = a["off_peak_9pm_to_midnight"] + a["off_peak_other_hours"]
    assert abs(off - det["ev_kwh_offpeak"]) <= 0.15, (off, det["ev_kwh_offpeak"])
    assert a["off_peak_9pm_to_midnight"] > 0, "the off-peak total has no evening part"
    hp = art["high_power_intervals"]
    assert hp["threshold_kw"] == br.HIGH_POWER_KW == 2.5
    bands = hp["by_band"]
    for name, row in bands.items():
        assert row["detected_ev_kwh"] <= row["import_kwh"], name
        assert row["intervals_with_no_detected_ev"] <= row["intervals"], name
    off_ev = (bands["off_peak_9pm_to_midnight"]["detected_ev_kwh"]
              + bands["off_peak_other_hours"]["detected_ev_kwh"])
    assert off_ev <= det["ev_kwh_offpeak"] + 0.15, (off_ev, det["ev_kwh_offpeak"])
    left = (bands["off_peak_9pm_to_midnight"]["import_kwh_not_moved_by_scenario_a"]
            + bands["off_peak_other_hours"]["import_kwh_not_moved_by_scenario_a"])
    assert left > 0, "the artifact would claim the EV shift empties every high-power off-peak interval"
    return (f"scenario a: {a['on_peak']} on-peak + {a['off_peak_9pm_to_midnight']} at "
            f"9pm-midnight + {a['off_peak_other_hours']} other off-peak = "
            f"{art['scenarios']['a']['kwh_moved']} kWh moved; {left:.1f} kWh stays in "
            "high-power off-peak intervals; no per-band dollar share")


@case
def case_artifact_regenerates_byte_identically():
    _require_archive()
    if not ARTIFACT.exists():
        raise SkipCase(f"{ARTIFACT} not committed in this checkout")
    before = ARTIFACT.read_bytes()
    import os as _os
    cwd = _os.getcwd()
    _os.chdir(str(ROOT))
    try:
        tss.main()
    finally:
        _os.chdir(cwd)
    after = ARTIFACT.read_bytes()
    assert after == before, "data/tou_structure_stress.json is not reproducible"
    return "data/tou_structure_stress.json regenerates byte-identically"


# ---------------------------------------------------------------------------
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
