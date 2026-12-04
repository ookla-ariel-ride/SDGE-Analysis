#!/usr/bin/env python3
"""Behavioural tests for cca_bundled_counterfactual.py (issue #11, Phase 2).

Three kinds of case, matching test_cca_rate_extraction.py's own convention:
  * cases that read only the COMMITTED, PUBLIC artifacts (data/cca_generation_rates.csv,
    data/bill_periods_electric.csv, data/bill_tou_detail.csv) and the rates_history engine
    run unconditionally, no private archive required -- these exercise the numeric core
    (Direction A, Direction B, the provider/vintage split, the reconciliation) and are the
    primary correctness checks this phase asked for.
  * cases that need the REAL statement PDFs (the PCIA/franchise-fee bill-line citations, and
    byte-identical regeneration of the full artifact, which includes those citations) gate on
    _require_archive() and SKIP rather than fail when this checkout lacks private/.
  * fail-closed cases that inject synthetic data (a monkeypatched DATA directory, or injected
    statement text under CX._TEXT_CACHE) to exercise refusal paths without needing the real
    corpus or the private archive at all.

Run from the repo root:  ./.venv/bin/python analysis/test_cca_bundled_counterfactual.py
"""
import csv
import glob
import json
import pathlib
import shutil
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import suite_runner  # noqa: E402

import cca_bundled_counterfactual as CX  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
ELEC_GLOB = str(ROOT / "private" / "1-raw-data" / "electric-bills" / "sdge_electric_*.pdf")

CASES = []


def case(fn):
    CASES.append(fn)
    return fn


class SkipCase(Exception):
    """Raised by a case whose preconditions this checkout cannot meet (no private
    statement-PDF archive). Counted as neither pass nor fail."""


def _require_archive():
    files = [p for p in glob.glob(ELEC_GLOB) if pathlib.Path(p).is_file()]
    if not files:
        raise SkipCase(f"needs the private statement-PDF archive ({ELEC_GLOB}), "
                       "which this checkout does not have")
    return files


EPS = 0.02


# ---------------------------------------------------------------------------
# (a) numeric core -- committed artifacts + rates_history engine only, no PDFs
# ---------------------------------------------------------------------------
@case
def case_direction_a_priced_cells_are_exactly_the_net_import_cells():
    """Every row Direction A prices must be a net import (kWh > 0) with single-sign segments;
    every row it excludes as absent/carried-export (the whole-cell net-export dispositions)
    must be a net export. A row on the wrong side of this line would mean a Settlement-shaped
    bug -- pricing a deferred true-up bucket, or dropping a real charge. The mixed-sign
    disposition is EXEMPT from the export-only rule -- by definition a mixed-sign cell's own
    period-total kWh can net to either sign (one of the 3 on file nets to a net IMPORT), which
    is exactly why it needs its own disposition rather than folding into absent/carried-export
    (see case_mixed_sign_cells_are_excluded_regardless_of_aggregate_sign below)."""
    a = CX.direction_a(CX.cca_period_cells())
    bad_priced = [r for r in a["priced_detail"] if r["kwh"] <= 0]
    bad_absent = [r for r in a["excluded_absent_detail"] if r["kwh"] > 0]
    bad_carried = [r for r in a["excluded_carried_export_detail"] if r["kwh"] > 0]
    assert not bad_priced, f"priced a net-export cell: {bad_priced}"
    assert not bad_absent, f"excluded-absent a net-import cell: {bad_absent}"
    assert not bad_carried, f"excluded-carried-export a net-import cell: {bad_carried}"
    total = (a["priced_cells"] + a["excluded_absent_cells"]
             + a["excluded_carried_export_cells"] + a["excluded_mixed_sign_cells"])
    return (f"{a['priced_cells']} priced, {a['excluded_absent_cells']} excluded-absent, "
           f"{a['excluded_carried_export_cells']} excluded-carried-export, "
           f"{a['excluded_mixed_sign_cells']} excluded-mixed-sign, {total} total, "
           "every non-mixed-sign row on the correct side of the kWh>0 line")


@case
def case_direction_b_priced_cells_are_exactly_the_net_import_cells():
    b = CX.direction_b(CX.cca_flat_rate())
    bad_priced = [r for r in b["priced_detail"] if r["kwh"] <= 0]
    bad_excl = [r for r in b["excluded_detail"] if r["kwh"] > 0]
    assert not bad_priced, f"priced a net-export bundled cell: {bad_priced}"
    assert not bad_excl, f"excluded a net-import bundled cell: {bad_excl}"
    return f"{b['priced_cells']} priced, {b['excluded_net_export_cells']} excluded, all correctly gated"


@case
def case_direction_a_cca_charged_equals_the_sum_of_its_own_priced_rows():
    """The headline cca_charged_usd / bundled_comparison_usd totals must equal the sum of
    the per-row detail this same function returns -- catches a future refactor that changes
    the aggregate without keeping the detail in sync."""
    a = CX.direction_a(CX.cca_period_cells())
    cca_sum = round(sum(r["cca_usd"] for r in a["priced_detail"]), 2)
    bundled_sum = round(sum(r["bundled_comparison_usd"] for r in a["priced_detail"]), 2)
    assert abs(cca_sum - a["cca_charged_usd"]) < EPS, (cca_sum, a["cca_charged_usd"])
    assert abs(bundled_sum - a["bundled_comparison_usd"]) < EPS, (bundled_sum, a["bundled_comparison_usd"])
    assert abs((cca_sum - bundled_sum) - a["delta_usd"]) < EPS
    return f"cca={cca_sum} bundled={bundled_sum} delta={a['delta_usd']}, all reconcile"


@case
def case_direction_b_actual_equals_the_sum_of_its_own_priced_rows():
    b = CX.direction_b(CX.cca_flat_rate())
    actual_sum = round(sum(r["actual_bundled_usd"] for r in b["priced_detail"]), 2)
    hyp_sum = round(sum(r["hypothetical_cca_usd"] for r in b["priced_detail"]), 2)
    assert abs(actual_sum - b["actual_bundled_usd"]) < EPS
    assert abs(hyp_sum - b["hypothetical_cca_usd"]) < EPS
    return f"actual={actual_sum} hypothetical={hyp_sum}"


@case
def case_cca_flat_rate_matches_phase1s_committed_six_values():
    """Cross-checks Phase 1's own headline finding (case_cca_rate_is_flat_across_the_whole_corpus
    in test_cca_rate_extraction.py) rather than assuming it: the six season x TOU rates this
    script reads must equal the values that module's docstring and test both record."""
    flat = CX.cca_flat_rate()
    expected = {
        ("winter", "on_peak"): 0.2443, ("winter", "off_peak"): 0.15782,
        ("winter", "super_off_peak"): 0.05187, ("summer", "on_peak"): 0.51684,
        ("summer", "off_peak"): 0.15975, ("summer", "super_off_peak"): 0.04961,
    }
    assert flat == expected, f"{flat} != {expected}"
    return f"all 6 cells match Phase 1: {flat}"


@case
def case_provider_plus_vintage_equals_total_change_over_the_shared_subset():
    """The algebraic identity provider_vs_vintage() itself enforces (and would raise on):
    re-asserted here as an independent check so a future refactor that quietly loosens the
    tolerance inside that function still gets caught."""
    a = CX.direction_a(CX.cca_period_cells())
    pv = CX.provider_vs_vintage(a)
    ic = pv["identity_check"]
    residual = ic["shared_subset_total_change_usd"] - (
        ic["shared_subset_vintage_usd"] + ic["shared_subset_provider_usd"])
    assert abs(residual) < EPS, f"identity residual {residual} too large"
    assert pv["cca_side_vintage_effect_usd"] == 0.0
    return (f"provider {ic['shared_subset_provider_usd']} + vintage "
           f"{ic['shared_subset_vintage_usd']} = total {ic['shared_subset_total_change_usd']}")


@case
def case_two_cells_have_no_vintage_baseline_and_are_named():
    """summer/off_peak and winter/off_peak have no bundled-charged observation anywhere in
    the bundled era (a real, disclosed data gap, not a bug) -- every affected row must be
    exactly one of those two cells."""
    a = CX.direction_a(CX.cca_period_cells())
    pv = CX.provider_vs_vintage(a)
    cells = {(r["season"], r["tou_period"]) for r in pv["cells_with_no_vintage_baseline"]}
    assert cells == {("summer", "off_peak"), ("winter", "off_peak")}, cells
    assert pv["g0_bundled_charged_rate"]["summer/off_peak"] is None
    assert pv["g0_bundled_charged_rate"]["winter/off_peak"] is None
    return f"{len(pv['cells_with_no_vintage_baseline'])} rows, both cells named, no others"


@case
def case_annualization_is_365_25_days_over_the_whole_sample():
    delta, days = 100.0, 200
    got = CX._annualize(delta, days)
    want = round(delta / days * 365.25, 2)
    assert got == want, (got, want)
    return f"$100 over 200 days annualizes to ${got}/yr"


@case
def case_reconciliation_disagrees_by_well_over_20pct_and_does_not_average():
    """The real finding this phase exists to report: Direction A and Direction B disagree by
    a wide margin, and reconciliation() must name the reason rather than average the two."""
    a = CX.direction_a(CX.cca_period_cells())
    b = CX.direction_b(CX.cca_flat_rate())
    pv = CX.provider_vs_vintage(a)
    recon = CX.reconciliation(a, b, pv)
    assert recon["agree_within_20pct"] is False, recon
    if recon["pct_difference_b_vs_a"] is None:
        # No percent is published when the base cannot carry one; the reason must be.
        assert recon["pct_difference_not_stated_reason"], recon
    else:
        assert abs(recon["pct_difference_b_vs_a"]) > 20.0
        assert recon["pct_difference_not_stated_reason"] is None, recon
    assert recon["explanation_if_disagreeing"] is not None
    assert "vintage" in recon["explanation_if_disagreeing"].lower()
    assert "average" not in recon["explanation_if_disagreeing"].lower() or \
        "not averaged" in recon["explanation_if_disagreeing"].lower()
    return (f"disagree by {recon['pct_difference_b_vs_a']}%, explanation names the vintage "
           "effect and states the two figures are not averaged")


@case
def case_reconciliation_does_not_overclaim_full_vintage_attribution():
    """Issue #11: an earlier version of this text asserted, as a
    flat unqualified fact, "The gap is a rate-vintage effect, not a disagreement about the
    provider comparison." That overclaimed a causal attribution the script never actually
    proved -- the $177.09 vintage-effect figure is computed exclusively from Direction A's
    own sample/weights, and Direction A and Direction B also differ in period count, season
    composition, usage weights, and included cells, none of which has been separately
    decomposed from the vintage effect. This asserts the CURRENT text: (a) never states the
    unqualified old claim, (b) explicitly names that sample composition differs and has not
    been separately decomposed, and (c) still says plainly that the vintage effect itself is
    real/verified and the likely major driver -- hedged, not hand-waved."""
    a = CX.direction_a(CX.cca_period_cells())
    b = CX.direction_b(CX.cca_flat_rate())
    pv = CX.provider_vs_vintage(a)
    recon = CX.reconciliation(a, b, pv)
    text = recon["explanation_if_disagreeing"]
    assert text is not None
    assert "The gap is a rate-vintage effect, not a disagreement" not in text, (
        "the old unqualified causal claim must not reappear")
    assert "NOT RULED OUT" in text or "not ruled out" in text.lower()
    assert "none of this has been separately decomposed" in text.lower(), (
        "the text must acknowledge the A-vs-B sample-composition differences have not been "
        "separately decomposed from the vintage effect")
    assert "has not been performed" in text.lower(), (
        "the text must state plainly that a rigorous A-vs-B decomposition has not been done")
    assert "different periods" in text.lower() and "different seasonal composition" in text.lower()
    assert "NOT PROVEN to be fully attributable" in text or \
        "not proven to be fully attributable" in text.lower()
    # Still says plainly what IS known -- this is a hedge, not a retraction.
    assert "REAL" in text
    # No branch claims dominance: a ratio between two components of Direction A's own
    # sample does not decompose the gap between the directions.
    assert "LIKELY MAJOR" not in text and "most plausible dominant driver" not in text
    if pv["identity_check"]["shared_subset_provider_usd"] > 0:
        assert "it does not decompose the gap between the two directions" in text
        assert "the share of the gap rate vintage accounts for is not established" in text
        how = "names it as verified and states the ratio without a dominance claim"
    else:
        # A zero or negative provider effect supports no ratio.
        assert "no ratio between" in text
        assert "the share of the gap it accounts for is not established" in text
        how = "names it as verified and positive, with its share of the gap not established"
    return f"reconciliation text hedges full vintage attribution and {how}"


@case
def case_reconciliation_reports_the_sign_relation_of_the_two_directions():
    """The two directions' signs are read, never assumed. When they share a sign a
    percent difference is published; when they do not, the percent is null, the reason
    names the opposite signs, and the text says the directions disagree in sign."""
    a = CX.direction_a(CX.cca_period_cells())
    b = CX.direction_b(CX.cca_flat_rate())
    recon = CX.reconciliation(a, b, CX.provider_vs_vintage(a))
    text = recon["explanation_if_disagreeing"] or ""
    if a["delta_usd"] * b["delta_usd"] < 0:
        assert recon["pct_difference_b_vs_a"] is None, recon
        assert "opposite signs" in recon["pct_difference_not_stated_reason"]
        assert recon["agree_within_20pct"] is False
        assert "disagree in sign" in text and "% different" not in text
        return f"opposite signs (A=${a['delta_usd']}, B=${b['delta_usd']}): no percent published"
    assert "disagree in sign" not in text
    return f"same sign (A=${a['delta_usd']}, B=${b['delta_usd']})"


@case
def case_rep_date_picks_the_matching_season_half_of_a_split_period():
    """A period spanning the May/June season boundary (5/29/25 - 6/26/25): the WINTER cell's
    representative date must be the period START (winter still in force on 5/29), the SUMMER
    cell's must be the period END (summer took over by the end of the period)."""
    import datetime as dt
    start, end = dt.date(2025, 5, 29), dt.date(2025, 6, 26)
    assert CX._rep_date("winter", start, end) == start
    assert CX._rep_date("summer", start, end) == end
    return "winter->period start, summer->period end, across a May/June boundary period"


@case
def case_not_determined_is_populated_and_committed_json_agrees():
    out = json.loads((CX.DATA / "cca_bundled_counterfactual.json").read_text())
    assert len(out["not_determined"]) >= 3, out["not_determined"]
    assert any("189.93" in s or "franchise" in s.lower() for s in out["not_determined"])
    return f"{len(out['not_determined'])} disclosed ambiguities in the committed artifact"


@case
def case_recommendation_headline_is_direction_a_not_an_average():
    out = json.loads((CX.DATA / "cca_bundled_counterfactual.json").read_text())
    rec = out["recommendation"]
    assert rec["headline_basis"] == "direction_a (modeled -- same-date bill rates)"
    assert rec["confidence"] == "modeled"
    assert rec["annual_dollar_result_usd"] == out["direction_a_cca_repriced_at_bundled"]["delta_usd_per_year"]
    return f"headline ${rec['annual_dollar_result_usd']}/yr, confidence={rec['confidence']}"


@case
def case_direction_a_confidence_is_modeled_not_measured():
    """Regression guard (issue #11). Direction A combines
    this household's own MEASURED per-cell kWh with SDG&E's own real, same-date PRINTED
    bundled-generation comparison rate -- both inputs are genuine bill-sourced figures -- but
    multiplying them produces a COMPUTED dollar total for a bundled arrangement the household
    never actually had here. Nobody ever billed this household this number; it is this
    script's own reconstruction. CLAUDE.md's `measured` tier means an observed fact (a meter
    reading, an actual bill line), not a computed counterfactual built from real inputs, so
    this must be labeled `modeled` -- never the literal string `measured` -- no matter how
    strong the inputs are (an earlier version of this script mislabeled it `measured`; this
    case, and the byte-identity gate on the committed JSON, are what would catch that
    regression recurring). Checked positively (matches the specific new label) rather than
    only negatively (isn't the old one), and checked against BOTH the live function output
    and the committed artifact, plus the recommendation that inherits the same basis, so a
    future edit that fixes one and not the others still fails this case."""
    a = CX.direction_a(CX.cca_period_cells())
    assert a["confidence"] == "modeled", a["confidence"]
    assert a["confidence"] != "measured"
    assert "confidence_detail" in a and a["confidence_detail"], \
        "expected a confidence_detail explaining the measured-inputs vs modeled-output nuance"
    detail_upper = a["confidence_detail"].upper()
    assert "MEASURED" in detail_upper and "MODELED" in detail_upper, (
        "the detail should explain the measured-INPUTS vs modeled-OUTPUT distinction, not "
        "just assert a bare label")
    # Direction B is untouched by this fix -- still modeled, for its own, different reason
    # (CEA did not serve this household during the bundled periods).
    b = CX.direction_b(CX.cca_flat_rate())
    assert b["confidence"] == "modeled"

    out = json.loads((CX.DATA / "cca_bundled_counterfactual.json").read_text())
    da = out["direction_a_cca_repriced_at_bundled"]
    rec = out["recommendation"]
    assert da["confidence"] == "modeled"
    assert out["direction_b_bundled_repriced_at_cca"]["confidence"] == "modeled"
    assert rec["confidence"] == "modeled"
    assert rec["headline_basis"] != "direction_a (measured)"
    assert "modeled" in rec["headline_basis"].lower()
    # This case's job is the CONFIDENCE LABEL, not the dollar figures -- a later, separate
    # fix (the mixed-sign-cell fix, issue #11) legitimately changed the
    # headline number, so asserting a fixed literal here would go stale every time a real
    # computational fix lands, for a reason unrelated to labeling. Checked for internal
    # consistency (the annualization is still derived correctly from delta_usd/days) instead
    # of pinning a value that belongs to case_direction_a_cca_charged_equals_the_sum_of_its_
    # own_priced_rows and the mixed-sign regression cases below.
    assert da["delta_usd_per_year"] == CX._annualize(da["delta_usd"], da["days"])
    assert rec["annual_dollar_result_usd"] == da["delta_usd_per_year"]
    return (f"direction_a confidence={a['confidence']!r} (was 'measured'), "
           f"recommendation confidence={rec['confidence']!r}, headline_basis="
           f"{rec['headline_basis']!r}, dollar figures internally consistent")


# ---------------------------------------------------------------------------
# (a2) Issue #11 regression cases -- defect 1 (excluded net-export scope)
# and defect 2 (segment-level bundled-comparison pricing)
# ---------------------------------------------------------------------------
@case
def case_direction_a_excluded_net_export_credit_is_live_and_is_one_side_only():
    """Defect 1: the excluded net-export CCA credit must be a LIVE sum over the same
    committed CSV every other Direction-A figure reads (never a hardcoded literal) and
    must equal the sum of cca_usd across BOTH excluded categories.

    It is CEA's credit alone. The priced delta is CEA minus bundled, so the two are not
    the same kind of quantity: with a bundled credit B on the same cells the provider
    difference there is credit - B, which is 0.00 at B = credit and takes either sign
    around it. The note must therefore say the credit is one side, and must not size it
    against the priced delta."""
    a = CX.direction_a(CX.cca_period_cells())
    expected = round(sum(r["cca_usd"] for r in
                          a["excluded_absent_detail"] + a["excluded_carried_export_detail"]), 2)
    assert abs(a["excluded_net_export_cca_credit_usd"] - expected) < EPS, \
        (a["excluded_net_export_cca_credit_usd"], expected)
    assert a["excluded_net_export_cells"] == \
        a["excluded_absent_cells"] + a["excluded_carried_export_cells"]
    assert a["excluded_net_export_cca_credit_usd"] < 0, "a net-export bucket is a credit"
    note = a["excluded_net_export_note"]
    assert "NOT DETERMINED" in note
    assert "That is CEA's credit alone, one side of the comparison, not a provider " \
        "difference" in note, note
    assert "A bundled credit equal to CEA's would make the provider difference on these " \
        "cells $0.00" in note, note
    assert "establishes neither the size nor the direction of the export-side provider " \
        "effect" in note, note
    sized = [(k, m) for k in ("excluded_net_export_note", "scope")
             for m in _sizes_credit(a[k])]
    assert not sized, sized
    return (f"excluded net-export credit ${a['excluded_net_export_cca_credit_usd']} over "
           f"{a['excluded_net_export_cells']} cells, live-summed, stated as CEA's side "
           "alone and not sized against the priced-cell delta")


@case
def case_direction_b_excluded_net_export_hypothetical_is_live():
    """The Direction B analogue: a live-summed, modeled (not measured) hypothetical
    credit over the excluded net-export cells, disclosed the same way."""
    b = CX.direction_b(CX.cca_flat_rate())
    expected = round(sum(r["hypothetical_cca_usd"] for r in b["excluded_detail"]), 2)
    assert abs(b["excluded_net_export_hypothetical_cca_credit_usd"] - expected) < EPS, \
        (b["excluded_net_export_hypothetical_cca_credit_usd"], expected)
    assert b["excluded_net_export_hypothetical_cca_credit_usd"] < 0
    assert "excluded_net_export_note" in b and "MODELED" in b["excluded_net_export_note"]
    assert "it is the CEA side alone" in b["excluded_net_export_note"]
    assert not _sizes_credit(b["excluded_net_export_note"]), b["excluded_net_export_note"]
    return (f"Direction B excluded hypothetical credit "
           f"${b['excluded_net_export_hypothetical_cca_credit_usd']}, live-summed and "
           "labeled modeled")


@case
def case_recommendation_discloses_excluded_scope_and_does_not_overclaim():
    """Defect 1's actual fix: the recommendation must (a) name the excluded cell count
    and dollar magnitude, (b) say the whole-household answer is NOT FULLY DETERMINED, and
    (c) no longer contain the old unqualified whole-household assertion this defect
    report flagged ("does not by itself justify [opting out]") -- that phrasing implied
    the priced-cell figure settled a question it does not, on its own, settle."""
    out = json.loads((CX.DATA / "cca_bundled_counterfactual.json").read_text())
    rec = out["recommendation"]
    a = out["direction_a_cca_repriced_at_bundled"]
    text = rec["text"]
    assert "NOT FULLY DETERMINED" in text
    assert str(a["excluded_net_export_cells"]) in text, \
        "the excluded cell count must be named in the recommendation, not just the artifact"
    # Live-derived from the artifact (never a hardcoded literal): the whole-dollar magnitude
    # of the excluded net-export credit, formatted the same way CX._money() renders it.
    excl_whole = int(abs(a["excluded_net_export_cca_credit_usd"]))
    assert f"-${excl_whole}" in text, (
        f"the excluded dollar magnitude (-${excl_whole}...) must be named in the "
        "recommendation text", text)
    assert "ONLY on the net-import cells" in text
    assert "does not by itself justify" not in text, \
        "the old overclaiming phrase must not reappear"
    assert "scope_caveat" in rec and "NOT FULLY DETERMINED" in rec["scope_caveat"]
    return "recommendation names the excluded scope/magnitude and drops the old overclaiming phrase"


@case
def case_segment_level_pricing_matches_naive_for_every_single_segment_priced_row():
    """Defect 2, the no-regression half: for the overwhelming majority of priced cells,
    whose printed bundled-comparison table did NOT change mid-cycle, the new segment-level
    pricing must reproduce the OLD one-representative-date product exactly -- the fix must
    be a no-op wherever there was nothing to fix."""
    cca_cells = CX.cca_period_cells()
    a = CX.direction_a(cca_cells)
    periods = {p["period"]: p for p in CX.periods_by_provider()["CCA"]}
    checked = 0
    for row in a["priced_detail"]:
        if row["bundled_comparison_n_segments"] != 1:
            continue
        p = periods[row["period"]]
        rep_date = CX._rep_date(row["season"], p["start"], p["end"])
        naive_rate = CX.RH.rates_on(rep_date).generation_comparison_table(
            row["season"], row["tou_period"])
        naive_usd = round(row["kwh"] * naive_rate, 2)
        assert abs(naive_usd - row["bundled_comparison_usd"]) < EPS, (row, naive_usd)
        checked += 1
    assert checked > 40, (
        f"expected most of the (currently 49) priced rows to be single-segment, got {checked}")
    return (f"{checked} single-segment priced rows: segment-level pricing == the old "
           "representative-date pricing, to the cent")


@case
def case_segment_level_pricing_fixes_the_real_mid_period_rate_change_period():
    """Defect 2, the real regression: 1/28/25 - 2/26/25 is a real CCA period on file whose
    printed bundled-generation comparison table changed mid-cycle (data/bill_tou_detail.csv
    prints segment 0 at 4 days and segment 1 at 26 days for this period's generation
    section, at two different rates for winter/on_peak). The old approach (one
    representative date's rate times the whole period's kWh) and the fixed approach
    (each segment's own kWh at its own rate) must give DIFFERENT numbers here -- if they
    ever agreed, the fix would not be exercised by this period at all."""
    period = "1/28/25 - 2/26/25"
    season, tou = "winter", "on_peak"
    p = next(pp for pp in CX.periods_by_provider()["CCA"] if pp["period"] == period)
    cca_cells = CX.cca_period_cells()
    c = cca_cells[(p["statement_date"], p["period"])][(season, tou)]
    assert c["kwh"] > 0, "this cell must be a priced (net-import) cell"

    rep_date = CX._rep_date(season, p["start"], p["end"])
    naive_rate = CX.RH.rates_on(rep_date).generation_comparison_table(season, tou)
    naive_usd = round(c["kwh"] * naive_rate, 2)

    a = CX.direction_a(cca_cells)
    row = next(r for r in a["priced_detail"] if r["period"] == period
               and r["season"] == season and r["tou_period"] == tou)
    assert row["bundled_comparison_n_segments"] == 2, (
        f"expected this real period to carry 2 printed rate segments, got "
        f"{row['bundled_comparison_n_segments']}")
    fixed_usd = row["bundled_comparison_usd"]
    assert abs(fixed_usd - naive_usd) > 0.10, (
        f"expected the segment-level fix to change this period's priced value; naive="
        f"{naive_usd} fixed={fixed_usd}")
    return (f"{period} {season}/{tou}: naive representative-date pricing = ${naive_usd}, "
           f"segment-level pricing = ${fixed_usd} (${round(fixed_usd - naive_usd, 2)} "
           "different) on a real, on-file mid-period rate change")


# ---------------------------------------------------------------------------
# (a2b) Issue #11 -- the mixed-sign-segment defect: a (period,
# season, TOU) cell whose printed generation-comparison segments carry BOTH signs must
# never be summed into one blended dollar/rate, whichever way its own period-total kWh
# happens to net.
# ---------------------------------------------------------------------------
_MIXED_SIGN_CELLS = [
    # (statement_date, period, season, tou_period, [(kwh, rate), ...], period_total_kwh)
    ("2025-01-31", "12/27/24 - 1/27/25", "winter", "off_peak",
     [(34.0, 0.1185), (-253.0, 0.0)], -219.0),
    ("2026-02-02", "12/27/25 - 1/27/26", "winter", "off_peak",
     [(64.0, 0.12379), (-93.0, 0.0)], -29.0),
    ("2026-05-04", "3/28/26 - 4/28/26", "winter", "off_peak",
     [(-9.0, 0.0), (27.0, 0.14337)], 18.0),
    ("2026-09-01", "7/29/26 - 8/26/26", "summer", "off_peak",
     [(-4.0, 0.0), (87.0, 0.17818)], 83.0),
]


@case
def case_mixed_sign_cells_are_found_directly_in_the_raw_corpus():
    """An independent verification method: scans every
    generation-section row of data/bill_tou_detail.csv directly (not through direction_a's
    disposition logic) and confirms there are EXACTLY 4 (statement, period, season, TOU)
    cells whose segments carry both signs, and that they are the three original cells plus the September 2026 cell -- not a hardcoded count, an independent re-derivation of it."""
    import csv as _csv
    from collections import defaultdict
    rows = list(_csv.DictReader(open(CX.DATA / "bill_tou_detail.csv")))
    segs = defaultdict(list)
    for r in rows:
        if r["section"] != "generation":
            continue
        key = (r["statement_date"], r["period"], r["season"], r["tou_period"])
        segs[key].append((float(r["kwh"]), float(r["rate_per_kwh"])))
    mixed = {key: s for key, s in segs.items()
             if any(k > 0 for k, _ in s) and any(k <= 0 for k, _ in s)}
    expected = {(sd, p, se, tp) for sd, p, se, tp, _segs, _tot in _MIXED_SIGN_CELLS}
    assert set(mixed) == expected, (set(mixed), expected)
    return f"exactly {len(mixed)} mixed-sign cells found directly in bill_tou_detail.csv, matching the defect report"


@case
def case_mixed_sign_cells_are_excluded_from_direction_a_regardless_of_aggregate_sign():
    """The bug this fix targets: an EARLIER version of direction_a() only checked segment
    signs for cells whose PERIOD-TOTAL kWh was positive (the kWh > 0 branch), so a
    mixed-sign cell whose aggregate happened to net NEGATIVE (2 of the 4 real cells here)
    would never even reach the segment-summing code, while the 2 whose aggregate happened
    to net POSITIVE (3/28/26 - 4/28/26) would be priced as one blended figure. This
    asserts the fix catches all 4 regardless: none of the 4 real mixed-sign cells appear
    in priced_detail, and all 4 appear in excluded_mixed_sign_detail -- proving the
    exclusion is NOT gated on the aggregate's own sign (the corpus already gives us one
    of each: 2 net-export aggregates and 2 net-import aggregates)."""
    a = CX.direction_a(CX.cca_period_cells())
    priced_keys = {(r["statement_date"], r["period"], r["season"], r["tou_period"])
                   for r in a["priced_detail"]}
    mixed_keys = {(r["statement_date"], r["period"], r["season"], r["tou_period"])
                  for r in a["excluded_mixed_sign_detail"]}
    expected = {(sd, p, se, tp) for sd, p, se, tp, _segs, _tot in _MIXED_SIGN_CELLS}
    assert expected.isdisjoint(priced_keys), (
        f"a mixed-sign cell leaked into priced_detail: {expected & priced_keys}")
    assert expected == mixed_keys, (expected, mixed_keys)
    aggregate_signs = {tot > 0 for _sd, _p, _se, _tp, _segs, tot in _MIXED_SIGN_CELLS}
    assert aggregate_signs == {True, False}, (
        "the 4 real cells must include both a net-import and a net-export aggregate, or "
        "this case would not actually prove the exclusion is sign-independent")
    return (f"all 4 mixed-sign cells excluded (excluded_mixed_sign_cells="
           f"{a['excluded_mixed_sign_cells']}), none priced, regardless of the period's "
           "own net-kWh sign (2 net-export aggregates + 2 net-import aggregates)")


@case
def case_no_priced_cell_ever_has_mixed_sign_segments():
    """The general regression guard the fix requires: for EVERY row direction_a() prices,
    independently re-fetch its own raw segments from bill_tou_detail.csv and confirm they
    do NOT carry mixed signs. If this ever failed, a future change would have let a
    blended-rate cell back into the priced total -- exactly the defect this fix closes."""
    a = CX.direction_a(CX.cca_period_cells())
    gen_segments = CX._generation_comparison_segments()
    offenders = []
    for row in a["priced_detail"]:
        segs = gen_segments.get((row["period"], row["season"], row["tou_period"]))
        if CX._mixed_sign(segs):
            offenders.append(row)
    assert not offenders, f"priced a mixed-sign cell as one blended figure: {offenders}"
    return f"all {len(a['priced_detail'])} priced rows have single-sign segments only"


@case
def case_the_named_mixed_sign_period_no_longer_produces_a_blended_effective_rate():
    """One specific mixed-sign cell (3/28/26 - 4/28/26, winter/off_peak):
    its segments are [-9.0 kWh @ $0.00000 (export, deferred), +27.0 kWh @ $0.14337 (real
    import rate)]. The OLD code priced this as one blended cell: kwh=18 (the period-total),
    bundled_comparison_usd=$3.87 (correct in isolation, since the $0 export segment
    contributes nothing), but bundled_comparison_rate = 3.87/18 = $0.21505/kWh -- a rate
    that does not match ANY printed tariff (the real printed rate for the import segment is
    $0.14337). This asserts the cell is now excluded entirely (never split, never
    prorated) and its real segments are disclosed as-is."""
    a = CX.direction_a(CX.cca_period_cells())
    period, season, tou = "3/28/26 - 4/28/26", "winter", "off_peak"
    priced_hit = [r for r in a["priced_detail"]
                  if r["period"] == period and r["season"] == season and r["tou_period"] == tou]
    assert not priced_hit, f"the named mixed-sign cell must not be priced: {priced_hit}"
    mixed_hit = [r for r in a["excluded_mixed_sign_detail"]
                 if r["period"] == period and r["season"] == season and r["tou_period"] == tou]
    assert len(mixed_hit) == 1, mixed_hit
    row = mixed_hit[0]
    assert row["kwh"] == 18.0, row
    assert row["import_segment_kwh"] == 27.0, row
    assert row["export_segment_kwh"] == -9.0, row
    assert row["cca_usd"] == 2.91, row
    # The old fictitious blended rate ($0.21505/kWh) must not appear anywhere on this row;
    # only the real per-segment rates (0.0 and 0.14337) are disclosed, never averaged.
    seg_rates = {s["rate"] for s in row["segments"]}
    assert seg_rates == {0.0, 0.14337}, seg_rates
    assert "bundled_comparison_rate" not in row, (
        "a mixed-sign cell must never carry a computed effective rate")
    return (f"{period} {season}/{tou}: excluded as mixed-sign (import={row['import_segment_kwh']} "
           f"kWh @ real rate, export={row['export_segment_kwh']} kWh @ deferred $0), no "
           "blended $0.21505/kWh effective rate computed")


@case
def case_bundled_generation_cells_has_no_mixed_sign_cells_today():
    """Direction B / bundled_generation_cells() sweep (issue #11):
    the real 7-period bundled-era corpus must not trip the new mixed-sign guard --
    confirms the guard is dormant today (0 mixed-sign bundled cells), matching the
    function's own docstring claim, re-verified here rather than assumed."""
    agg = CX.bundled_generation_cells()
    assert agg, "bundled_generation_cells() returned nothing"
    return f"{len(agg)} bundled-era cells, none mixed-sign (the guard did not raise)"


@case
def case_bundled_generation_cells_fails_closed_on_a_synthetic_mixed_sign_cell():
    """Injects a synthetic bundled-era cell whose two generation-section segments carry
    BOTH signs (a real-rate import segment and a real-$0 export segment) -- the new
    defensive guard in bundled_generation_cells() must refuse rather than silently sum
    them into one aggregate, mirroring Direction A's own mixed-sign protection."""
    tmp = tempfile.mkdtemp()
    try:
        pdir = pathlib.Path(tmp)
        with open(pdir / "bill_periods_electric.csv", "w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["statement_date", "period", "days", "generation_provider", "net_kwh",
                       "gross_kwh", "sdge_delivery", "cca_generation", "current_charges",
                       "base_services_charge", "monthly_service_fee", "fixed_charge_total"])
            w.writerow(["2099-01-01", "1/1/99 - 1/31/99", "31", "bundled", "10", "10",
                       "5.00", "0.0", "5.00", "", "16.0", "16.0"])
            w.writerow(["2099-03-01", "2/1/99 - 2/28/99", "28", "CCA", "10", "10",
                       "5.00", "3.00", "8.00", "16.0", "", "16.0"])
        with open(pdir / "bill_tou_detail.csv", "w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["statement_date", "period", "section", "season", "segment",
                       "segment_days", "tou_period", "kwh", "rate_per_kwh"])
            # winter/off_peak carries two segments of opposite sign for the same cell.
            w.writerow(["2099-01-01", "1/1/99 - 1/31/99", "generation", "winter", "0",
                       "5", "off_peak", "20.0", "0.20000"])
            w.writerow(["2099-01-01", "1/1/99 - 1/31/99", "generation", "winter", "1",
                       "26", "off_peak", "-15.0", "0.0"])
            # winter/on_peak and winter/super_off_peak present and single-sign, so the
            # coverage gate (a different check) does not mask this case.
            w.writerow(["2099-01-01", "1/1/99 - 1/31/99", "generation", "winter", "0",
                       "31", "on_peak", "5.0", "0.30000"])
            w.writerow(["2099-01-01", "1/1/99 - 1/31/99", "generation", "winter", "0",
                       "31", "super_off_peak", "5.0", "0.10000"])
        orig = CX.DATA
        CX.DATA = pdir
        try:
            CX.bundled_generation_cells()
        except SystemExit as e:
            assert "mixed" in str(e).lower() or "both a net-import" in str(e).lower(), e
            assert "off_peak" in str(e), e
            return "bundled_generation_cells refuses a synthetic mixed-sign cell"
        else:
            raise AssertionError(
                "bundled_generation_cells silently summed a mixed-sign cell's segments")
        finally:
            CX.DATA = orig
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------------------
# (a3) Issue #11 regression cases -- defect 2 (a period or cell silently
# missing from the CCA/bundled cell mapping must fail closed, never price as zero rows)
# ---------------------------------------------------------------------------
@case
def case_direction_a_refuses_a_period_missing_entirely_from_cca_cells():
    """Defect 2: if data/cca_generation_rates.csv were ever partially regenerated and
    silently dropped an entire CCA period, direction_a's own cca_cells.get(key, {}) used to
    swallow it as zero rows with no error, while n_periods/days (read from
    bill_periods_electric.csv, untouched here) would still report full coverage. Deletes one
    real period's entry from the live cca_cells mapping and confirms direction_a() now
    refuses, naming the missing period."""
    cca_cells = CX.cca_period_cells()
    missing_key = next(iter(cca_cells))
    del cca_cells[missing_key]
    try:
        CX.direction_a(cca_cells)
    except SystemExit as e:
        msg = str(e)
        assert "no rows at all" in msg, msg
        assert missing_key[1] in msg, (missing_key, msg)
        return (f"direction_a refuses a wholly missing CCA period ({missing_key[1]!r}), "
               "named in the error")
    else:
        raise AssertionError("direction_a silently priced a period missing from cca_cells")


@case
def case_direction_a_refuses_a_period_missing_one_expected_cell():
    """Defect 2, the narrower case: a period IS present in cca_cells but is missing one of
    its structurally-expected (season, TOU) cells (a hand-edited or corrupted CSV row
    dropped). Removes exactly one cell from one real period's entry and confirms
    direction_a() names that specific missing cell rather than silently pricing the rest."""
    cca_cells = CX.cca_period_cells()
    key = next(k for k, cells in cca_cells.items() if len(cells) >= 3)
    modified = dict(cca_cells)
    inner = dict(cca_cells[key])
    removed_cell = next(iter(inner))
    del inner[removed_cell]
    modified[key] = inner
    try:
        CX.direction_a(modified)
    except SystemExit as e:
        msg = str(e)
        assert "missing" in msg.lower(), msg
        assert str(removed_cell) in msg, (removed_cell, msg)
        return f"direction_a refuses a period missing {removed_cell}, named in the error"
    else:
        raise AssertionError("direction_a silently priced a period missing one expected cell")


# Hand-built inputs for recommendation(): a positive vintage effect, and the two anchor
# franchise-fee lines ($0.09 bundled, $2.09 CCA: a $2.00 difference).
_PV_UP = {"vintage_effect_usd": 300.0, "provider_effect_usd": 20.0}
_FEE = {"franchise_fee": {"bundled": {"result_usd": 0.09}, "cca": {"result_usd": 2.09}}}


@case
def case_recommendation_uses_both_actual_sample_day_counts():
    a = dict(delta_usd_per_year=1.0, delta_usd=1.75, days=638,
             excluded_net_export_cca_credit_usd=-1.0, excluded_net_export_cells=1,
             excluded_mixed_sign_cca_usd=-1.0, excluded_mixed_sign_cells=1)
    result = CX.recommendation(a, {"days": 216}, {}, _PV_UP, _FEE)
    assert "638 days vs 216" in result["why_not_direction_b"], result
    changed = CX.recommendation(dict(a, days=700), {"days": 300}, {}, _PV_UP, _FEE)
    assert "700 days vs 300" in changed["why_not_direction_b"], changed
    return "recommendation states each supplied sample's actual days"


@case
def case_direction_a_real_corpus_passes_the_coverage_gate_cleanly():
    """No false positives: the real, complete data/cca_generation_rates.csv must pass the
    new coverage gate without raising, and must still dispose of every CCA period and
    every per-TOU cell the two committed CSVs carry -- counted here from the CSVs."""
    a = CX.direction_a(CX.cca_period_cells())
    with open(CX.DATA / "bill_periods_electric.csv", newline="") as fh:
        n_cca = sum(r["generation_provider"] == "CCA" for r in csv.DictReader(fh))
    with open(CX.DATA / "cca_generation_rates.csv", newline="") as fh:
        n_cells = sum(r["tou_period"] in CX.TOU for r in csv.DictReader(fh))
    assert a["n_periods"] == n_cca, (a["n_periods"], n_cca)
    total = (a["priced_cells"] + a["excluded_absent_cells"]
             + a["excluded_carried_export_cells"] + a["excluded_mixed_sign_cells"])
    assert total == n_cells, (total, n_cells)
    return f"real corpus passes the coverage gate cleanly: {a['n_periods']} periods, {total} cells"


@case
def case_bundled_generation_cells_refuses_a_period_missing_entirely():
    """Defect 2 sweep -- Direction B's analogous check: a bundled period
    bill_periods_electric.csv defines, but with zero generation-section rows in
    bill_tou_detail.csv, must refuse rather than silently contribute zero dollars while its
    days still count toward full coverage."""
    tmp = tempfile.mkdtemp()
    try:
        pdir = pathlib.Path(tmp)
        with open(pdir / "bill_periods_electric.csv", "w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["statement_date", "period", "days", "generation_provider", "net_kwh",
                       "gross_kwh", "sdge_delivery", "cca_generation", "current_charges",
                       "base_services_charge", "monthly_service_fee", "fixed_charge_total"])
            w.writerow(["2099-01-01", "1/1/99 - 1/31/99", "31", "bundled", "10", "10",
                       "5.00", "0.0", "5.00", "", "16.0", "16.0"])
            w.writerow(["2099-03-01", "2/1/99 - 2/28/99", "28", "CCA", "10", "10",
                       "5.00", "3.00", "8.00", "16.0", "", "16.0"])
        with open(pdir / "bill_tou_detail.csv", "w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["statement_date", "period", "section", "season", "segment",
                       "segment_days", "tou_period", "kwh", "rate_per_kwh"])
            # No generation-section rows at all for the bundled period above.
        orig = CX.DATA
        CX.DATA = pdir
        try:
            CX.bundled_generation_cells()
        except SystemExit as e:
            assert "no rows at all" in str(e), e
            assert "1/1/99 - 1/31/99" in str(e), e
            return "bundled_generation_cells refuses a bundled period with no generation rows at all"
        else:
            raise AssertionError("bundled_generation_cells silently accepted a wholly missing period")
        finally:
            CX.DATA = orig
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


@case
def case_bundled_generation_cells_refuses_a_period_missing_one_cell():
    """Defect 2 sweep, narrower case: the bundled period has SOME generation rows but is
    missing one of its three expected TOU cells for the season it spans."""
    tmp = tempfile.mkdtemp()
    try:
        pdir = pathlib.Path(tmp)
        with open(pdir / "bill_periods_electric.csv", "w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["statement_date", "period", "days", "generation_provider", "net_kwh",
                       "gross_kwh", "sdge_delivery", "cca_generation", "current_charges",
                       "base_services_charge", "monthly_service_fee", "fixed_charge_total"])
            w.writerow(["2099-01-01", "1/1/99 - 1/31/99", "31", "bundled", "10", "10",
                       "5.00", "0.0", "5.00", "", "16.0", "16.0"])
            w.writerow(["2099-03-01", "2/1/99 - 2/28/99", "28", "CCA", "10", "10",
                       "5.00", "3.00", "8.00", "16.0", "", "16.0"])
        with open(pdir / "bill_tou_detail.csv", "w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["statement_date", "period", "section", "season", "segment",
                       "segment_days", "tou_period", "kwh", "rate_per_kwh"])
            # winter/on_peak and winter/off_peak present, winter/super_off_peak missing.
            w.writerow(["2099-01-01", "1/1/99 - 1/31/99", "generation", "winter", "0",
                       "31", "on_peak", "5.0", "0.30000"])
            w.writerow(["2099-01-01", "1/1/99 - 1/31/99", "generation", "winter", "0",
                       "31", "off_peak", "5.0", "0.20000"])
        orig = CX.DATA
        CX.DATA = pdir
        try:
            CX.bundled_generation_cells()
        except SystemExit as e:
            assert "missing" in str(e).lower(), e
            assert "super_off_peak" in str(e), e
            return "bundled_generation_cells refuses a period missing one expected TOU cell"
        else:
            raise AssertionError("bundled_generation_cells silently accepted a partial cell set")
        finally:
            CX.DATA = orig
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------------------
# (b) fail-closed: synthetic data, no archive needed
# ---------------------------------------------------------------------------
@case
def case_annualize_refuses_a_non_positive_day_count():
    try:
        CX._annualize(10.0, 0)
    except SystemExit as e:
        assert "annualize" in str(e)
        return "_annualize refuses a zero-day sample"
    else:
        raise AssertionError("_annualize accepted a zero-day sample")


@case
def case_cca_flat_rate_refuses_a_non_flat_corpus():
    """Injects a synthetic data/cca_generation_rates.csv with two different rates for the
    same (season, TOU) cell -- Direction B's single-rate assumption must refuse rather than
    silently pick one or average them."""
    tmp = tempfile.mkdtemp()
    try:
        header = ["statement_date", "period", "season", "tou_period", "kwh",
                  "rate_usd_per_kwh", "usd", "provider", "authority", "evidence",
                  "source_pdf", "note"]
        rows = []
        for season in ("winter", "summer"):
            for tou in ("on_peak", "off_peak", "super_off_peak"):
                rate = "0.20000" if not (season == "summer" and tou == "on_peak") else "0.20000"
                rows.append(["2099-01-01", "p1", season, tou, "10.0", rate, "2.00",
                            "CCA", "charged_tariff", "direct", "x.pdf", ""])
        # break flatness on exactly one cell
        rows.append(["2099-02-01", "p2", "summer", "on_peak", "10.0", "0.30000", "3.00",
                    "CCA", "charged_tariff", "direct", "x.pdf", ""])
        with open(pathlib.Path(tmp) / "cca_generation_rates.csv", "w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(header)
            w.writerows(rows)
        orig = CX.DATA
        CX.DATA = pathlib.Path(tmp)
        try:
            CX.cca_flat_rate()
        except SystemExit as e:
            assert "not flat" in str(e), e
            return "cca_flat_rate refuses a corpus where a cell's rate is not flat"
        else:
            raise AssertionError("cca_flat_rate accepted a non-flat corpus")
        finally:
            CX.DATA = orig
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


@case
def case_bundled_generation_cells_refuses_a_nonzero_rate_on_a_net_export_row():
    """Injects a synthetic bill_tou_detail.csv where a net-export (kWh<=0) generation row
    carries a nonzero printed rate -- the credit-lines-print-zero invariant this script
    relies on (and re-checks rather than assumes) must refuse."""
    tmp = tempfile.mkdtemp()
    try:
        pdir = pathlib.Path(tmp)
        with open(pdir / "bill_periods_electric.csv", "w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["statement_date", "period", "days", "generation_provider", "net_kwh",
                       "gross_kwh", "sdge_delivery", "cca_generation", "current_charges",
                       "base_services_charge", "monthly_service_fee", "fixed_charge_total"])
            w.writerow(["2099-01-01", "1/1/99 - 1/31/99", "31", "bundled", "10", "10",
                       "5.00", "0.0", "5.00", "", "16.0", "16.0"])
            # periods_by_provider() requires both providers present -- a CCA row is
            # irrelevant to the invariant under test but required for that gate to pass.
            w.writerow(["2099-03-01", "2/1/99 - 2/28/99", "28", "CCA", "10", "10",
                       "5.00", "3.00", "8.00", "16.0", "", "16.0"])
        with open(pdir / "bill_tou_detail.csv", "w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["statement_date", "period", "section", "season", "segment",
                       "segment_days", "tou_period", "kwh", "rate_per_kwh"])
            w.writerow(["2099-01-01", "1/1/99 - 1/31/99", "generation", "winter", "0",
                       "31", "off_peak", "-5.0", "0.05000"])
        orig = CX.DATA
        CX.DATA = pdir
        try:
            CX.bundled_generation_cells()
        except SystemExit as e:
            assert "nonzero printed rate" in str(e), e
            return "bundled_generation_cells refuses a net-export row with a nonzero rate"
        else:
            raise AssertionError("bundled_generation_cells accepted a broken invariant")
        finally:
            CX.DATA = orig
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


@case
def case_missing_bundled_pcia_sentence_raises_systemexit():
    """Injects synthetic text under BASE_STMT's cache key with no PCIA sentence -- the AC3
    claim must refuse rather than publish on an assumption. Restores whatever the real cache
    held (or clears it) so later cases see the real statement again."""
    had_real = CX.BASE_STMT in CX._TEXT_CACHE
    saved = CX._TEXT_CACHE.get(CX.BASE_STMT)
    CX._TEXT_CACHE[CX.BASE_STMT] = "This statement has no PCIA sentence anywhere on it."
    try:
        CX.pcia_and_franchise_evidence()
    except SystemExit as e:
        assert "bundled-PCIA sentence" in str(e), e
        return "pcia_and_franchise_evidence refuses a base statement with no PCIA sentence"
    else:
        raise AssertionError("pcia_and_franchise_evidence accepted a statement with no PCIA sentence")
    finally:
        if had_real:
            CX._TEXT_CACHE[CX.BASE_STMT] = saved
        else:
            CX._TEXT_CACHE.pop(CX.BASE_STMT, None)


@case
def case_missing_franchise_line_raises_systemexit():
    had_real = CX.BASE_STMT in CX._TEXT_CACHE
    saved = CX._TEXT_CACHE.get(CX.BASE_STMT)
    CX._TEXT_CACHE[CX.BASE_STMT] = (
        "$1.97 of your Electricity Generation Charge is your bundled PCIA charge. "
        "No franchise fee line appears anywhere on this synthetic statement.")
    try:
        CX._franchise_line(CX.BASE_STMT)
    except SystemExit as e:
        assert "franchise-fee line" in str(e), e
        return "_franchise_line refuses a statement with no franchise-fee line"
    else:
        raise AssertionError("_franchise_line accepted a statement with no franchise-fee line")
    finally:
        if had_real:
            CX._TEXT_CACHE[CX.BASE_STMT] = saved
        else:
            CX._TEXT_CACHE.pop(CX.BASE_STMT, None)


# ---------------------------------------------------------------------------
# (c) needs the real PDF archive
# ---------------------------------------------------------------------------
@case
def case_bundled_pcia_sentence_matches_the_real_base_statement():
    _require_archive()
    CX._TEXT_CACHE.pop(CX.BASE_STMT, None)
    CX._TEXT_CACHE.pop(CX.CURRENT_STMT, None)
    ev = CX.pcia_and_franchise_evidence()
    quoted = ev["pcia"]["bundled_pcia_sentence_quoted"]
    assert "bundled PCIA charge" in quoted, quoted
    assert ev["pcia"]["bundled_pcia_usd_this_statement"] == 1.97, ev["pcia"]
    return f"real base statement quotes: {quoted!r}"


@case
def case_franchise_fee_bases_differ_between_the_two_eras_on_real_statements():
    _require_archive()
    CX._TEXT_CACHE.pop(CX.BASE_STMT, None)
    CX._TEXT_CACHE.pop(CX.CURRENT_STMT, None)
    ev = CX.pcia_and_franchise_evidence()
    ff = ev["franchise_fee"]
    assert ff["bundled"]["base_usd"] < ff["cca"]["base_usd"], ff
    assert ff["bundled"]["label"] != ff["cca"]["label"]
    return (f"bundled base ${ff['bundled']['base_usd']} ({ff['bundled']['label']!r}) vs "
           f"CCA base ${ff['cca']['base_usd']} ({ff['cca']['label']!r})")


@case
def case_full_artifact_regenerates_byte_identically():
    _require_archive()
    committed = (CX.DATA / "cca_bundled_counterfactual.json").read_bytes()
    with tempfile.TemporaryDirectory() as tmp:
        path, _ = CX.write(dest_dir=tmp)
        regenerated = path.read_bytes()
    assert regenerated == committed, "data/cca_bundled_counterfactual.json is not reproducible"
    return "data/cca_bundled_counterfactual.json regenerates byte-identically"


# ---------------------------------------------------------------------------
# (d) corpus counts, dates and season composition in generated strings are
#     derived from the period universe -- paper fixtures, no real corpus
# ---------------------------------------------------------------------------
import datetime as _dt  # noqa: E402
import re as _re        # noqa: E402

NARRATIVE = _re.compile(
    r"Codex|Claude|CLAUDE\.md|\bissue #?\d+|\(#\d+\)|adversarial|\breview(?:s|ed|er)?\b|"
    r"\b(?:first|second|third|fourth) pass\b|\bPhase \d|"
    r"\bearlier (?:version|estimate|draft)|\b[Ll]egacy field\b|\bnow measures\b|"
    r"\bsupersed|\bpreviously\b|\boriginally\b|\bcorrected\b|\bcorrection\b|shortcut")


def _strings(node, path=""):
    if isinstance(node, dict):
        for k, v in node.items():
            yield f"{path}.{k}", k
            yield from _strings(v, f"{path}.{k}")
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from _strings(v, f"{path}[{i}]")
    elif isinstance(node, str):
        yield path, node


def _p(a, b, stmt="2000-01-01"):
    a, b = _dt.date(*a), _dt.date(*b)
    return {"statement_date": stmt, "period": "x", "start": a, "end": b,
            "days": (b - a).days + 1}


@case
def case_sample_calendar_counts_seasons_by_whole_calendar_months():
    """Paper, with the tariff's June-October summer.
    (1) May 20 - Jul 10 2023: only June is wholly covered -> one summer (2023),
        no winter (12 May days are not a whole month); no day in Jan-Apr or Aug-Dec.
    (2) Nov 1 2022 - May 31 2023: all seven winter months whole -> one winter,
        the one starting 2022, NOT partial; no summer; no day in Jun-Oct.
    (3) May 25 - Dec 26 2024: Jun-Oct whole -> summer 2024; November whole ->
        the winter starting 2024, partial (December is cut at the 26th, Jan-May
        absent); the 7 May days do not make a second winter; Jan-Apr missing.
    (4) Dec 27 2024 - Sep 25 2026: winters starting 2024 and 2025, summers 2025
        and 2026; every calendar month has a day.
    Billed days per season instance, no whole-month rule (May is a winter month):
    (1) 12 May days are winter service; June 30 + July 10 = 40 summer days.
    (3) May 25-31 = 7 winter days in the winter that starts in 2023; Jun-Oct =
        30+31+31+30+31 = 153 summer days; Nov 30 + Dec 26 = 56 winter days.
    (4) Dec 27-31 = 5, Jan-May 2025 = 31+28+31+30+31 = 151: 156; summer 2025 = 153;
        Nov-Dec 2025 = 61, Jan-May 2026 = 151: 212; Jun 1-Sep 25 2026 = 30+31+31+25 = 117.
        156 + 153 + 212 + 117 = 638."""
    c1 = CX.sample_calendar([_p((2023, 5, 20), (2023, 7, 10))])
    assert c1["summers"] == [2023] and c1["winters"] == [], c1
    assert c1["missing_months"] == [1, 2, 3, 4, 8, 9, 10, 11, 12], c1
    assert c1["days"] == 12 + 30 + 10
    assert CX._seasons_phrase(c1, " and ") == "one summer (40 days) and one winter (12 days)"
    c2 = CX.sample_calendar([_p((2022, 11, 1), (2023, 5, 31))])
    assert c2["summers"] == [] and c2["winters"] == [2022], c2
    assert c2["partial"][("winter", 2022)] is False
    assert CX._month_runs(c2["missing_months"]) == "Jun-Oct"
    c3 = CX.sample_calendar([_p((2024, 5, 25), (2024, 8, 26)), _p((2024, 8, 27), (2024, 12, 26))])
    assert c3["summers"] == [2024] and c3["winters"] == [2024], c3
    assert c3["partial"][("winter", 2024)] is True and c3["partial"][("summer", 2024)] is False
    assert c3["season_days"] == {("winter", 2023): 7, ("summer", 2024): 153,
                                 ("winter", 2024): 56}, c3
    assert CX._seasons_phrase(c3, " and ") == \
        "one summer (153 days) and two winters (7 and 56 days)"
    assert CX._month_runs(c3["missing_months"]) == "Jan-Apr"
    assert CX._month_span(c3) == "May-Dec 2024"
    assert c3["days"] == 216
    c4 = CX.sample_calendar([_p((2024, 12, 27), (2026, 9, 25))])
    assert c4["summers"] == [2025, 2026] and c4["winters"] == [2024, 2025], c4
    assert CX._seasons_phrase(c4, " and ") == \
        "two summers (153 and 117 days) and two winters (156 and 212 days)"
    assert CX._day_list([156, 212, 25]) == "156, 212 and 25 days"
    assert CX._day_list([1]) == "1 day"
    assert c4["missing_months"] == [] and c4["days"] == 638
    assert CX._month_span(c4) == "Dec 2024-Sep 2026"
    assert CX._month_runs([1, 2, 3, 4, 7]) == "Jan-Apr, Jul"
    return ("four paper samples: whole-month season counts, the partial flag, billed days "
            "per season, missing-month runs and month spans all match")


@case
def case_corpus_counts_in_strings_follow_the_period_universe():
    """A 3 + 2 period universe must be described as 5 periods, with ITS switch
    date and ITS statement range -- never the 29 / 12/27/24 of today's corpus."""
    fake = {"CCA": [_p((2031, 3, 5), (2031, 4, 4), "2031-04-08"),
                    _p((2031, 4, 5), (2031, 5, 4), "2031-05-08"),
                    _p((2031, 5, 5), (2031, 6, 4), "2031-06-08")],
            "bundled": [_p((2031, 1, 5), (2031, 2, 4), "2031-02-08"),
                        _p((2031, 2, 5), (2031, 3, 4), "2031-03-08")]}
    keep = CX.periods_by_provider
    CX.periods_by_provider = lambda: fake
    try:
        facts = CX.corpus_facts()
    finally:
        CX.periods_by_provider = keep
    assert facts["n_periods_total"] == 5, facts
    assert facts["cca_switch_mdy"] == "3/5/31", facts
    assert (facts["bundled_first_statement"], facts["bundled_last_statement"]) == (
        "2031-02-08", "2031-03-08")
    # Today's corpus, counted independently of the generator: the CSV's own rows.
    with open(CX.DATA / "bill_periods_electric.csv", newline="") as fh:
        rows = list(csv.DictReader(fh))
    assert CX.corpus_facts()["n_periods_total"] == len(rows)
    # No typed total-period count survives in the generator's source.
    assert "all 29 periods" not in pathlib.Path(CX.__file__).read_text()
    return f"a 3 + 2 fixture reads as 5 periods switching 3/5/31; today's CSV has {len(rows)} rows"


@case
def case_committed_strings_quote_the_derived_corpus_and_no_process_narrative():
    doc = json.loads((CX.DATA / "cca_bundled_counterfactual.json").read_text())
    with open(CX.DATA / "bill_periods_electric.csv", newline="") as fh:
        rows = list(csv.DictReader(fh))
    n_cca = sum(r["generation_provider"] == "CCA" for r in rows)
    need = doc["pcia_and_franchise_fee"]["franchise_fee"][
        "does_franchise_fee_need_its_own_provider_term"]
    assert f"for all {len(rows)} periods" in need, need
    assert f"all {n_cca} CCA periods" in doc["cca_product_adders_over_the_whole_corpus"]["note"]
    # Every summer on-peak bundled generation rate rate_vintages.csv evidences
    # directly appears, in order, in the reconciliation text -- and each is attributed
    # to the statements that evidence it. A rate from a `generation` row was CHARGED in
    # the bundled era; one from a `generation_printed_comparison` row was PRINTED on a
    # CCA statement. The first is not a CCA-statement observation.
    with open(CX.DATA / "rate_vintages.csv", newline="") as fh:
        direct = [r for r in csv.DictReader(fh)
                  if r["section"].startswith("generation") and r["season"] == "summer"
                  and r["tou_period"] == "on_peak" and r["evidence"] == "direct"]
    charged, printed = [], []
    for r in sorted(direct, key=lambda r: r["vintage_start"]):
        if r["section"] == "generation":
            assert r["provider"] == "bundled" and not printed, r
            if r["rate_per_kwh"] not in charged:
                charged.append(r["rate_per_kwh"])
        else:
            assert r["provider"] == "CCA", r
            if r["comparison_rate_per_kwh"] not in printed:
                printed.append(r["comparison_rate_per_kwh"])
    rates = charged + printed
    assert charged and printed, (charged, printed)
    recon_text = doc["reconciliation"]["explanation_if_disagreeing"]
    assert (f"moved {' -> '.join(charged)} (charged on the bundled statements) -> "
            f"{' -> '.join(printed)} (printed as the bundled comparison on the CCA "
            "statements)") in recon_text, (charged, printed)
    assert CX._rate_path_phrase([("1", "generation"), ("2", "generation_printed_comparison"),
                                 ("3", "generation_printed_comparison")]) == (
        "1 (charged on the bundled statements) -> 2 -> 3 (printed as the bundled "
        "comparison on the CCA statements)")
    hits = [(p, NARRATIVE.search(s).group(0)) for p, s in _strings(doc) if NARRATIVE.search(s)]
    assert not hits, hits
    assert NARRATIVE.search("the CLAUDE.md-suggested shortcut") and NARRATIVE.search("(issue #11 Phase 1)")
    typed = [p for p, s in _strings(doc) if _re.search(r"189_93|phase_1", s)]
    assert not typed, typed
    return (f"{len(rows)} periods, {n_cca} CCA periods and {len(rates)} summer on-peak rates "
            "are quoted as the data has them; no key or string narrates process")


@case
def case_vintage_to_provider_comparison_is_worded_from_the_numbers():
    """299.53 vs 16.69 is more than double; 30 vs 20 is larger but not double;
    10 vs 20 would misstate the order and must stop the run."""
    assert CX._times_phrase(299.53, 16.69) == "more than double"
    assert CX._times_phrase(30.0, 20.0) == "larger than"
    for big, small in ((10.0, 20.0), (5.0, 0.0)):
        try:
            CX._times_phrase(big, small)
        except SystemExit:
            continue
        raise AssertionError(f"_times_phrase accepted {big} vs {small}")
    return "double, larger-than and refused cases behave as the arithmetic says"


# ---------------------------------------------------------------------------
# Sign cases for the generated text. Inputs are hand-built; every expected value
# below is worked on paper in the case's docstring, not read from the code.
# ---------------------------------------------------------------------------
def _dir(per_year, days, n_periods):
    return {"delta_usd_per_year": per_year, "days": days, "n_periods": n_periods}


def _recon(ann_a, ann_b, vintage, provider, all_cells=None, no_baseline=2):
    """`provider` is the rate-based provider effect over the cells that have a vintage
    baseline -- the figure the comparison wording reads. `all_cells` is the billed-dollar
    provider effect over every priced cell; it defaults to `provider` MINUS $7.00, a
    different amount, so no case passes by reading one field where the text needs the
    other. `no_baseline` is how many priced cells lack a vintage baseline (two unless a
    case says otherwise)."""
    if all_cells is None:
        all_cells = round(provider - 7.0, 2)
    cells = no_baseline if not isinstance(no_baseline, int) else [{}] * no_baseline
    return CX.reconciliation(_dir(ann_a, 700, 24), _dir(ann_b, 200, 7),
                             {"vintage_effect_usd": vintage, "provider_effect_usd": all_cells,
                              "cells_with_no_vintage_baseline": cells,
                              "identity_check": {"shared_subset_provider_usd": provider}})


_SHARED = "effect at {} over the Direction-A priced cells that have a vintage baseline -- "
_RATE_BASED = ". That provider figure is rate-based: each cell's kWh times CEA's rate less " \
    "the bundled comparison rate. Over all Direction-A priced cells"
_BILLED = " the billed-dollar provider effect (CEA's printed charges less the bundled " \
    "comparison dollars) is {}; it differs from the rate-based figure "
_ALL = _RATE_BASED + ", including those with no vintage baseline," + _BILLED \
    + "in calculation as well as in cell set. Direction A nets"
_ALL_NO_GAP = _RATE_BASED + " (every one has a vintage baseline)" + _BILLED \
    + "in calculation only. Direction A nets"


def _refuses(fn, *needles):
    try:
        fn()
    except SystemExit as e:
        for needle in needles:
            assert needle in str(e), (needle, str(e))
        return
    raise AssertionError(f"accepted a case it has no sentences for: {needles}")


@case
def case_positive_provider_effect_under_half_the_vintage_effect():
    """(a) A = +$10/yr, B = +$25/yr: (25 - 10) / 10 = +150.0%, outside 20%.
    Vintage $300 against provider $20 on the cells with a vintage baseline:
    300 > 2 x 20 = 40, so 'more than double'. All priced cells: 20 - 7 = $13."""
    r = _recon(10.0, 25.0, 300.0, 20.0)
    text = r["explanation_if_disagreeing"]
    assert r["pct_difference_b_vs_a"] == 150.0, r
    assert r["pct_difference_not_stated_reason"] is None and r["agree_within_20pct"] is False
    assert "finds $10.00/yr" in text and "finds $25.00/yr, +150.0% different." in text
    assert _SHARED.format("$300.00") + "more than double the $20.00 rate-based provider " \
        "effect over the same cells" + _ALL.format("$13.00") in text, text
    assert "same sample" not in text
    assert "LIKELY MAJOR" not in text and "dominant driver" not in text
    assert "it is more than double the provider effect over the same cells. That ratio " \
        "compares two components of Direction A's own sample; it does not decompose the " \
        "gap between the two directions, so the share of the gap rate vintage accounts " \
        "for is not established" in text, text
    assert "NOT PROVEN to be fully attributable" in text
    assert "+150.0% gap" in text
    # B = +$25.00 is above A = +$10.00 and |25| > |10|: higher and larger.
    assert "Direction B's figure ($25.00/yr) is the higher of the two as signed amounts " \
        "(Direction A's is $10.00/yr), and in absolute size it is larger than Direction " \
        "A's. It is not averaged with Direction A's." in text, text[-400:]
    assert "no ratio" not in text and "disagree in sign" not in text
    return "+150.0%, 'more than double the $20.00 provider effect', ratio wording kept"


@case
def case_positive_provider_effect_between_half_and_all_of_the_vintage_effect():
    """(b) A = +$10/yr, B = +$13/yr: (13 - 10) / 10 = +30.0%, outside 20%.
    Vintage $300 against provider $200: 300 > 200 but 300 < 2 x 200 = 400, so
    'larger than', never 'more than double'."""
    r = _recon(10.0, 13.0, 300.0, 200.0)
    text = r["explanation_if_disagreeing"]
    assert r["pct_difference_b_vs_a"] == 30.0 and r["agree_within_20pct"] is False, r
    # All priced cells: 200 - 7 = $193.
    assert "-- larger than the $200.00 rate-based provider effect over the same cells" \
        + _ALL.format("$193.00") in text, text
    assert "more than double" not in text
    assert "NOT PROVEN to be fully attributable" in text
    return "+30.0%, 'larger than the $200.00 provider effect', no 'double'"


@case
def case_zero_provider_effect_states_no_ratio_and_no_percent():
    """(c) A = $0/yr, B = +$40/yr, provider effect $0, vintage $300. A zero base
    carries no percent ((40 - 0) / 0 is undefined) and a zero provider effect carries
    no ratio (300 / 0 is undefined). Both amounts are still stated."""
    r = _recon(0.0, 40.0, 300.0, 0.0)
    text = r["explanation_if_disagreeing"]
    assert r["pct_difference_b_vs_a"] is None and r["agree_within_20pct"] is False, r
    assert "$1.00/yr floor" in r["pct_difference_not_stated_reason"], r
    assert "finds $0.00/yr" in text and "finds $40.00/yr, and Direction A's figure is too " \
        "close to zero to be the base of a percent difference, so none is stated." in text
    # All priced cells: 0 - 7 = -$7, a NEGATIVE figure beside the zero the wording reads.
    assert _SHARED.format("$300.00") + "against a rate-based provider effect of $0.00 over " \
        "the same cells; the provider effect is zero, so no ratio between the two is stated" \
        + _ALL.format("-$7.00") in text, text
    for banned in ("more than double", "larger than the", "% different", "% gap",
                   "LIKELY MAJOR", "most plausible dominant driver", "opposite signs"):
        assert banned not in text, banned
    assert "the provider effect over the same cells is zero" in text
    assert "NOT PROVEN to be fully attributable" in text
    return "zero provider effect: both amounts stated, no ratio, no percent"


@case
def case_negative_provider_effect_states_both_signed_amounts_and_no_ratio():
    """(d) Provider effect -$20, vintage +$300: opposite signs, so no ratio;
    |300| > |-20|, so the vintage effect is the larger in absolute size. Both
    directions negative, A = -$10/yr and B = -$4/yr: B - A = +6, over |A| = 10,
    is +60.0% (B sits above A), outside 20%.
    Second input, vintage +$15 against provider -$20: |15| < |-20|, the smaller."""
    r = _recon(-10.0, -4.0, 300.0, -20.0)
    text = r["explanation_if_disagreeing"]
    assert r["pct_difference_b_vs_a"] == 60.0 and r["agree_within_20pct"] is False, r
    assert "finds -$10.00/yr" in text and "finds -$4.00/yr, +60.0% different." in text
    # All priced cells: -20 - 7 = -$27.
    assert _SHARED.format("$300.00") + "against a rate-based provider effect of -$20.00 over " \
        "the same cells; the two have opposite signs, so no ratio between them is stated, " \
        "and in absolute size the vintage effect is the larger of the two" \
        + _ALL.format("-$27.00") in text, text
    for banned in ("more than double", "larger than the", "LIKELY MAJOR",
                   "most plausible dominant driver", "disagree in sign"):
        assert banned not in text, banned
    assert "the provider effect over the same cells is negative" in text
    assert "the share of the gap it accounts for is not established" in text
    # B = -$4.00 is above A = -$10.00 as a signed amount, and |-4| < |-10|: the
    # higher figure is the SMALLER one, so the text may not call it the larger figure.
    assert "Direction B's larger figure" not in text
    assert "Direction B's figure (-$4.00/yr) is the higher of the two as signed amounts " \
        "(Direction A's is -$10.00/yr), and in absolute size it is smaller than Direction " \
        "A's. It is not averaged with Direction A's." in text, text[-400:]
    # B = +$10.00 against A = -$10.00: higher, and |10| = |-10|.
    even = _recon(-10.0, 10.0, 300.0, -20.0)["explanation_if_disagreeing"]
    assert "and in absolute size it is equal to Direction A's." in even, even[-300:]
    assert "NOT PROVEN to be fully attributable" in text
    small = _recon(-10.0, -4.0, 15.0, -20.0)["explanation_if_disagreeing"]
    assert "in absolute size the vintage effect is the smaller of the two." in small, small
    return "negative provider effect: -$20.00 and $300.00 stated, opposite signs, no ratio"


@case
def case_opposite_direction_signs_publish_no_percent_difference():
    """(e) A = -$10.85/yr, B = +$135.70/yr: the product is negative, so the two
    disagree in sign. A percent of a negative base toward a positive figure
    measures nothing, so the field is null with a reason and the flag is false."""
    r = _recon(-10.85, 135.7, 377.6, -18.16, -20.77)
    text = r["explanation_if_disagreeing"]
    assert r["pct_difference_b_vs_a"] is None, r
    assert r["agree_within_20pct"] is False
    assert r["pct_difference_not_stated_reason"] == (
        "Direction A (-$10.85/yr) and Direction B ($135.70/yr) have opposite signs, so a "
        "percent difference between them has no meaningful base"), r
    assert "finds -$10.85/yr" in text and "finds $135.70/yr, and the two directions " \
        "disagree in sign, so no percent difference is stated." in text, text
    assert "a contributor to the gap between the two directions." in text
    assert "% different" not in text and "% gap" not in text and "None" not in text
    assert _SHARED.format("$377.60") + "against a rate-based provider effect of -$18.16 " \
        "over the same cells;" in text, text
    assert _ALL.format("-$20.77") in text and "provider effect of -$20.77" not in text
    return "opposite signs: percent null with its reason, flag false, text says so"


@case
def case_vintage_is_compared_with_the_provider_effect_on_its_own_cells():
    """The vintage effect exists only for the priced cells that have a vintage
    baseline, so the comparison reads the provider effect over those cells and states
    the all-cells figure apart from it. Two inputs where the two provider figures have
    DIFFERENT signs show which one words the text:
    shared +$20, all cells -$5, vintage $300: 300 > 2 x 20, so 'more than double'
    the $20.00, and no 'opposite signs';
    shared -$20, all cells +$50, vintage $300: opposite signs, |300| > |-20|, so the
    larger of the two, and no ratio.
    A third input the all-cells figure would pass and the shared figure refuses:
    shared +$400 against vintage $300 (not larger), all cells +$20.
    The committed artifact: the text carries the two figures of its own split, one in
    each role, and the count of cells that lack a baseline is below the priced count."""
    pos = _recon(10.0, 25.0, 300.0, 20.0, -5.0)["explanation_if_disagreeing"]
    assert "-- more than double the $20.00 rate-based provider effect over the same " \
        "cells" + _ALL.format("-$5.00") in pos, pos
    assert "opposite signs" not in pos and "it is more than double the provider" in pos
    neg = _recon(10.0, 25.0, 300.0, -20.0, 50.0)["explanation_if_disagreeing"]
    assert "against a rate-based provider effect of -$20.00 over the same cells; the " \
        "two have opposite signs" in neg and _ALL.format("$50.00") in neg, neg
    assert "the provider effect over the same cells is negative" in neg
    assert "more than double" not in neg and "larger than the" not in neg
    _refuses(lambda: _recon(10.0, 25.0, 300.0, 400.0, 20.0),
             "vintage effect 300.0 is not larger than provider effect 400.0")
    art = json.loads((ROOT / "data" / "cca_bundled_counterfactual.json").read_text())
    pv = art["provider_vs_vintage_split"]
    shared = pv["identity_check"]["shared_subset_provider_usd"]
    text = art["reconciliation"]["explanation_if_disagreeing"]
    assert pv["identity_check"]["shared_subset_vintage_usd"] == pv["vintage_effect_usd"]
    assert 0 < len(pv["cells_with_no_vintage_baseline"]) \
        < art["direction_a_cca_repriced_at_bundled"]["priced_cells"], pv
    assert shared != pv["provider_effect_usd"], "the two samples must differ to be told apart"
    assert _SHARED.format(CX._money(pv["vintage_effect_usd"])) in text, text
    assert f"rate-based provider effect of {CX._money(shared)} over the same cells" in text, text
    assert _ALL.format(CX._money(pv["provider_effect_usd"])) in text, text
    assert "same sample" not in text
    return ("comparison reads the shared-subset provider effect; the all-cells figure is "
            "stated apart from it")


@case
def case_reconciliation_still_fails_closed_where_it_has_no_sentences():
    """(f) Four inputs the text cannot state, each refused:
    vintage $10 against a positive provider $20 (the ratio wording would invert);
    vintage -$5 (the text says the bundled rate rose);
    A = +$50/yr above B = +$10/yr, -80.0% (the text explains a larger Direction B);
    A = +$10/yr against B = -$40/yr (opposite signs with B below A, same reason)."""
    _refuses(lambda: _recon(10.0, 25.0, 10.0, 20.0), "is not larger than provider effect")
    _refuses(lambda: _recon(10.0, 25.0, 20.0, 20.0), "is not larger than provider effect")
    _refuses(lambda: _recon(10.0, 25.0, -5.0, 20.0), "vintage effect -5.0 is not positive")
    _refuses(lambda: _recon(-10.0, 25.0, 0.0, -20.0), "is not positive")
    _refuses(lambda: _recon(50.0, 10.0, 300.0, 20.0), "is not above Direction A")
    _refuses(lambda: _recon(10.0, -40.0, 300.0, 20.0), "is not above Direction A")
    return "six unsupported inputs across four shapes all stop the run"


@case
def case_a_ratio_claims_no_dominance_and_the_cell_scope_follows_the_count():
    """Two hand-built inputs.
    (1) Vintage $0.03 against a positive rate-based provider effect of $0.01, with
    A = +$10/yr and B = +$25/yr: 0.03 > 2 x 0.01 = 0.02, so the ratio is 'more than
    double'. Over 700 days $0.03 is 0.03 x 365 / 700 = $0.016/yr against a gap of
    25 - 10 = $15/yr, so the ratio supports no statement about the gap: the text
    gives the ratio and says the share is not established.
    (2) No priced cell lacks a vintage baseline: the all-cells sentence covers the
    same cells, so it does not name cells with no baseline and says the two provider
    figures differ in calculation only. All priced cells: 20 - 7 = $13.
    A count that is not a non-negative integer is refused."""
    tiny = _recon(10.0, 25.0, 0.03, 0.01)["explanation_if_disagreeing"]
    assert _SHARED.format("$0.03") + "more than double the $0.01 rate-based provider " \
        "effect over the same cells" + _ALL.format("-$6.99") in tiny, tiny
    for banned in ("dominant", "LIKELY MAJOR", "LARGE", "large enough"):
        assert banned not in tiny, banned
    assert "Rate vintage is a REAL contributor to this gap, and it acts in the gap's " \
        "direction:" in tiny, tiny
    assert "the share of the gap rate vintage accounts for is not established" in tiny
    assert "NOT PROVEN to be fully attributable" in tiny
    none = _recon(10.0, 25.0, 300.0, 20.0, no_baseline=0)["explanation_if_disagreeing"]
    assert "more than double the $20.00 rate-based provider effect over the same cells" \
        + _ALL_NO_GAP.format("$13.00") in none, none
    assert "including those with no vintage baseline" not in none
    assert "as well as in cell set" not in none
    some = _recon(10.0, 25.0, 300.0, 20.0, no_baseline=1)["explanation_if_disagreeing"]
    assert _ALL.format("$13.00") in some and "every one has a vintage baseline" not in some
    for bad in (-1, True, 1.0, None, "2"):
        _refuses(lambda bad=bad: CX._vintage_vs_provider(300.0, 20.0, 13.0, bad),
                 "not a non-negative integer")
    return ("$0.03 against $0.01 states 'more than double' and no dominance; zero cells "
            "without a baseline drops the scope words; five bad counts are refused")


@case
def case_percent_difference_is_signed_by_b_minus_a_and_agreement_needs_a_percent():
    """A = +$100, B = +$110: +10.0%, within 20%, so the directions agree and no
    explanation is written. A = -$100, B = -$110: B - A = -10 over |A| = 100 is
    -10.0%, also agreeing. A = +$0.50 (under the $1.00 floor), B = +$40: no percent.
    A = B = $0: 0.0%, agreeing."""
    r = _recon(100.0, 110.0, 300.0, 20.0)
    assert (r["pct_difference_b_vs_a"], r["agree_within_20pct"]) == (10.0, True), r
    assert r["explanation_if_disagreeing"] is None
    assert r["pct_difference_not_stated_reason"] is None
    r = _recon(-100.0, -110.0, 300.0, -20.0)
    assert (r["pct_difference_b_vs_a"], r["agree_within_20pct"]) == (-10.0, True), r
    pct, reason = CX._pct_difference(0.5, 40.0)
    assert pct is None and "($0.50/yr)" in reason and "$1.00/yr floor" in reason, reason
    assert CX._pct_difference(0.0, 0.0) == (0.0, None)
    assert CX._pct_difference(-10.0, 25.0)[0] is None
    assert CX._pct_difference(10.0, -25.0)[0] is None
    return "+10.0% and -10.0% agree; a $0.50 base and opposite signs publish no percent"


def _rec_a(per_year, delta, excl, mixed):
    return dict(delta_usd_per_year=per_year, delta_usd=delta, days=700,
                excluded_net_export_cca_credit_usd=excl, excluded_net_export_cells=14,
                excluded_mixed_sign_cca_usd=mixed, excluded_mixed_sign_cells=4)


@case
def case_recommendation_words_the_priced_answer_from_its_sign():
    """Three hand-built priced deltas against a -$100.00 excluded credit and a
    -$10.00 mixed-sign amount; the anchor franchise fee differs by 2.09 - 0.09 = $2.00.
    Negative, -$20.00 total and -$10.00/yr: 'less'.
    Positive, +$40.00 total and +$20.00/yr: 'more'.
    Zero: 'the same'.
    Large, +$400.00 total against the -$100.00 credit: 'more'.
    In all four the -$100.00 is CEA's credit alone: a bundled credit of -$100.00 on the
    same cells gives -100 - (-100) = $0.00 of provider difference, -$150.00 gives +$50.00
    and -$50.00 gives -$50.00. So the text never sizes the credit against the priced
    delta, whatever their order (5x, 2.5x, against zero, 0.25x here), and never calls the
    priced answer 'small' or 'slight' on that comparison.
    The fee: $2.00 higher on the CCA side for every sign, total not determined; no sign
    gets 'marginally' or 'too small to change this reading'."""
    neg = CX.recommendation(_rec_a(-10.0, -20.0, -100.0, -10.0), {"days": 200}, {},
                            _PV_UP, _FEE)["text"]
    assert "cost this household about $10.00/yr less than bundled SDG&E generation" in neg
    assert "(-$10.00/yr, CCA costs less)" in neg, neg
    assert "the current CCA discount on the priced cells would likely widen" in neg
    assert "the CCA-era fee is $2.00 higher than the bundled-era fee" in neg
    assert "its total across the corpus is not determined, so whether it offsets the " \
        "priced-cell CCA discount is not determined either" in neg, neg
    assert "/yr more than" not in neg and "premium" not in neg and "$-" not in neg

    pos = CX.recommendation(_rec_a(20.0, 40.0, -100.0, -10.0), {"days": 200}, {},
                            _PV_UP, _FEE)["text"]
    assert "cost this household about $20.00/yr more than bundled SDG&E generation" in pos
    assert "($20.00/yr, CCA costs more)" in pos, pos
    assert "the current CCA premium on the priced cells would likely shrink" in pos
    assert "discount" not in pos
    assert "its total across the corpus is not determined, so its effect on the " \
        "priced-cell CCA premium is not determined either" in pos, pos
    # Two anchor statements do not establish the fee's direction across the corpus.
    assert "adds to" not in pos.split("(2) the franchise-fee")[1]

    zero = CX.recommendation(_rec_a(0.0, 0.0, -100.0, -10.0), {"days": 200}, {},
                             _PV_UP, _FEE)["text"]
    assert "would have cost this household the same as bundled SDG&E generation" in zero
    assert "($0.00/yr, CCA and bundled cost the same)" in zero, zero
    assert "/yr more than" not in zero and "/yr less than" not in zero
    assert "so its effect on the priced-cell tie is not determined either" in zero, zero
    # There is no discount for the fee to offset at a tie, and no direction is established.
    tail = zero.split("(2) the franchise-fee")[1]
    assert "offsets" not in zero and "discount" not in tail and "toward" not in tail

    big = CX.recommendation(_rec_a(200.0, 400.0, -100.0, -10.0), {"days": 200}, {},
                            _PV_UP, _FEE)["text"]
    assert "($200.00/yr, CCA costs more)" in big, big
    for name, text in (("neg", neg), ("pos", pos), ("zero", zero), ("big", big)):
        assert "well-evidenced; direction_a" in text, name
        assert "carry a real CEA credit of -$100.00, and SDG&E's bill prints" in text, name
        assert "That credit is CEA's side alone." in text, name
        assert "a bundled credit equal to CEA's would make the provider difference on " \
            "these cells $0.00" in text, name
        assert "the unresolved net-export effect, whose size and direction are not " \
            "determined (and the unpriceable mixed-sign cells)" in text, name
        assert "the CCA-era fee is $2.00 higher than the bundled-era fee" in text, name
        assert "its total across the corpus is not determined" in text, name
        assert not _sizes_credit(text), (name, _sizes_credit(text))
        assert not _FEE_DISMISSED.search(text), (name, _FEE_DISMISSED.search(text).group(0))
    return ("less / more / the same; the credit is CEA's side alone and the $2.00 fee "
            "difference is stated, with its corpus total not determined, for every sign")


@case
def case_recommendation_fails_closed_on_the_orders_it_cannot_state():
    """A 200-day Direction A against a 200-day Direction B is not the longer sample;
    a -$5.00 vintage effect is not a rise in the bundled rate; a $2.09 bundled fee
    against a $0.09 CCA fee (-$2.00) is not a cost on the CCA side."""
    a = _rec_a(-10.0, -20.0, -100.0, -10.0)
    _refuses(lambda: CX.recommendation(dict(a, days=200), {"days": 200}, {}, _PV_UP, _FEE),
             "is not longer than Direction B's")
    _refuses(lambda: CX.recommendation(
        a, {"days": 200}, {}, {"vintage_effect_usd": -5.0, "provider_effect_usd": 20.0},
        _FEE), "is not positive")
    flipped = {"franchise_fee": {"bundled": {"result_usd": 2.09}, "cca": {"result_usd": 0.09}}}
    _refuses(lambda: CX.recommendation(a, {"days": 200}, {}, _PV_UP, flipped),
             "is not higher than the bundled-era one")
    return "an equal-length sample, a negative vintage effect and a lower CCA fee all stop"


@case
def case_absolute_size_and_direction_words_follow_the_arithmetic():
    """|300| > |-20|; |5| = |-5|; |3| < |-4|. _abs_size is used only where both sides
    are effects over one sample (the vintage effect against the provider effect)."""
    assert CX._abs_size(300.0, -20.0) == "larger"
    assert CX._abs_size(5.0, -5.0) == "equally large"
    assert CX._abs_size(3.0, -4.0) == "smaller"
    assert [CX._cost_direction(x) for x in (2.0, -2.0, 0.0)] == ["more", "less", "the same"]
    return "larger / equally large / smaller and more / less / the same"


# ---------------------------------------------------------------------------
# Scan-built class checks over EVERY string the generator publishes.
# ---------------------------------------------------------------------------
# A CEA-side amount on excluded cells (a credit, or a hypothetical credit) set against
# the priced-cell delta as a size, an order or a ratio. The credit is one side of a
# provider comparison and the delta is a difference of two sides.
_CREDIT_SIZED = _re.compile(
    r"\d(?:\.\d+)?\s*(?:x|×|times) the (?:absolute )?size"
    r"|(?:several|many|\w+) times the (?:absolute )?size"
    r"|(?:larger|smaller|greater|bigger) in (?:absolute size|magnitude) than the "
    r"(?:-?\$[\d,.]+ )?(?:priced|net-export)"
    r"|equal in absolute size to the (?:-?\$[\d,.]+ )?(?:priced|net-export)"
    r"|(?:materially |much |far )?(?:larger|smaller|bigger)(?:,| and)? (?:genuinely )?"
    r"(?:unpriced|unpriceable|unresolved)? ?net-export (?:effect|scope|credit)"
    r"|net-export (?:effect|credit|scope),? (?:is |are )?(?:materially |much |far )?"
    r"(?:larger|smaller|bigger)"
    r"|excluded scope is (?:materially )?(?:larger|smaller)"
    r"|well-evidenced and it is small|the small(?:er)? (?:answer|current CCA)|costs slightly"
    r"|dwarfs|outweighs the priced", _re.I)


def _sizes_credit(text):
    return [m.group(0) for m in _CREDIT_SIZED.finditer(text)]


# The omitted franchise fee called negligible. Its corpus-wide amount is not determined.
_FEE_DISMISSED = _re.compile(
    r"marginal(?:ly)?|too small|negligible|immaterial|cannot change this reading"
    r"|does not change this reading|dollar difference is small", _re.I)

# "CEA did not serve / charged nothing ... in 2024": CEA service starts 12/27/24.
_NO_CEA_IN_2024 = _re.compile(
    r"[^.;]*\b(?:did not serve|never served|never charged|charged nothing|charged none|"
    r"had CEA served|no 2024 CCA rate|CEA's 2024)\b[^.;]*", _re.I)


@case
def case_no_published_string_sizes_a_one_sided_credit_against_the_priced_delta():
    """Every string in the committed artifact, scanned. The three patterns must each
    still match the sentence they were written against, so a pattern that has rotted
    cannot pass by matching nothing."""
    assert _sizes_credit("-$338.87 total, 16.3x the absolute size of the -$20.77 "
                         "priced-cell delta above")
    assert _sizes_credit("carry a real CEA credit of -$100.00 -- several times the "
                         "absolute size of the priced-cell delta --")
    assert _sizes_credit("excluding both a net-export effect larger in absolute size "
                         "than the priced-cell delta")
    assert _sizes_credit("-$472.80 total, larger in absolute size than the $80.25 "
                         "priced-cell delta above")
    assert _sizes_credit("A materially larger, unpriced net-export effect")
    assert _sizes_credit("That priced-cell answer is well-evidenced and it is small; x")
    assert _sizes_credit("the small current CCA premium on the priced cells")
    assert _sizes_credit("(-$10.85/yr, CCA costs slightly less)")
    assert _FEE_DISMISSED.search("so the priced-cell gap could be marginally larger than "
                                 "stated, by an amount too small on the evidence")
    assert _FEE_DISMISSED.search("the dollar difference is small on these two anchor")
    doc = json.loads((CX.DATA / "cca_bundled_counterfactual.json").read_text())
    strings = list(_strings(doc))
    sized = [(p, m) for p, s in strings for m in _sizes_credit(s)]
    assert not sized, sized
    fee = doc["pcia_and_franchise_fee"]["franchise_fee"]
    diff = round(fee["cca"]["result_usd"] - fee["bundled"]["result_usd"], 2)
    assert diff == 2.00, (fee["cca"]["result_usd"], fee["bundled"]["result_usd"])
    fee_strings = [(p, s) for p, s in strings if "franchise" in s.lower()]
    dismissed = [(p, _FEE_DISMISSED.search(s).group(0)) for p, s in fee_strings
                 if _FEE_DISMISSED.search(s)]
    assert not dismissed, dismissed
    assert "the dollar difference on these two anchor statements is $2.00 ($0.09 bundled " \
        "vs $2.09 CCA)" in fee["does_franchise_fee_need_its_own_provider_term"]
    assert "is not determined" in fee["does_franchise_fee_need_its_own_provider_term"]
    rec = doc["recommendation"]["text"]
    assert "the CCA-era fee is $2.00 higher than the bundled-era fee" in rec
    assert "its total across the corpus is not determined" in rec
    return (f"{len(strings)} artifact strings: none sizes a one-sided credit against the "
            f"priced delta, and none of the {len(fee_strings)} franchise-fee strings calls "
            "the $2.00 anchor difference negligible")


@case
def case_seasonal_coverage_and_cea_service_dates_follow_the_period_file():
    """Billed days per season, counted here from data/bill_periods_electric.csv's own
    period bounds and not through the generator: a day in June-October is summer, any
    other day is winter, and a winter is named by the year it starts in.
    The artifact's text must quote those counts for both directions, and no string may
    say CEA did not serve or charge 'in 2024': its first period starts on the CCA rows'
    earliest start date, which the same file gives."""
    with open(CX.DATA / "bill_periods_electric.csv", newline="") as fh:
        rows = list(csv.DictReader(fh))
    counts = {"CCA": {}, "bundled": {}}
    bounds = {"CCA": [], "bundled": []}
    for r in rows:
        a, b = (_dt.datetime.strptime(x, "%m/%d/%y").date() for x in r["period"].split(" - "))
        bounds[r["generation_provider"]] += [a, b]
        d = a
        while d <= b:
            key = ("summer", d.year) if 6 <= d.month <= 10 else (
                "winter", d.year if d.month > 10 else d.year - 1)
            c = counts[r["generation_provider"]]
            c[key] = c.get(key, 0) + 1
            d += _dt.timedelta(days=1)

    def days(prov, season):
        return [n for (s, _y), n in sorted(counts[prov].items()) if s == season]
    doc = json.loads((CX.DATA / "cca_bundled_counterfactual.json").read_text())
    a = doc["direction_a_cca_repriced_at_bundled"]
    b = doc["direction_b_bundled_repriced_at_cca"]
    assert sum(counts["CCA"].values()) == a["days"], (counts["CCA"], a["days"])
    assert sum(counts["bundled"].values()) == b["days"], (counts["bundled"], b["days"])

    def phrase(prov):
        out = []
        for season in ("summer", "winter"):
            ds = days(prov, season)
            word = {1: "one", 2: "two", 3: "three", 4: "four"}[len(ds)]
            listed = (f"{ds[0]} days" if len(ds) == 1 else
                      ", ".join(map(str, ds[:-1])) + f" and {ds[-1]} days")
            out.append(f"{word} {season}{'' if len(ds) == 1 else 's'} ({listed})")
        return " and ".join(out)
    text = doc["reconciliation"]["explanation_if_disagreeing"]
    assert f"{a['days']} billed days in {phrase('CCA')})" in text, (phrase("CCA"), text[:300])
    assert f"{b['days']} billed days" in text and phrase("bundled") in text, phrase("bundled")
    stale = [(p, m.group(0)) for p, s in _strings(doc)
             for m in _re.finditer(r"spanning \w+ summers?|a partial winter|"
                                   r"\w+ summers? and \w+ winters?(?! \()", s)]
    assert not stale, stale

    cca_first, bundled_last = min(bounds["CCA"]), max(bounds["bundled"])
    assert (cca_first - bundled_last).days == 1, (bundled_last, cca_first)
    wrong = [(p, m.group(0).strip()) for p, s in _strings(doc)
             for m in _NO_CEA_IN_2024.finditer(s)
             if _re.search(r"\bin 2024\b|\b2024 CCA rate\b|CEA's 2024", m.group(0))]
    assert _NO_CEA_IN_2024.search("CEA did not serve this household in 2024, so")
    if cca_first.year == 2024:
        assert not wrong, wrong
    mdy = lambda d: f"{d.month}/{d.day}/{d:%y}"
    span = f"{mdy(min(bounds['bundled']))} - {mdy(bundled_last)}"
    assert span in b["what"] and span in b["excluded_net_export_note"], span
    assert f"{mdy(cca_first)} - {mdy(max(bounds['CCA']))}" in b["what"], b["what"]
    assert "from two sources that are not of the same date" in b["what"], b["what"]
    return (f"Direction A: {phrase('CCA')}; Direction B: {phrase('bundled')}; CEA service "
            f"starts {mdy(cca_first)}, the day after the bundled periods end, and no "
            "string denies CEA service for the whole of 2024")


def main():
    listed = [c.__name__ for c in CASES]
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
