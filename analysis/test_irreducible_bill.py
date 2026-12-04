#!/usr/bin/env python3
"""Behavioural tests for irreducible_bill.py (issue #7).

What runs where, stated exactly (the lesson test_service_headroom.py's own
docstring names: say what needs the private archive rather than let a test
silently skip and still read green).

  * WITHOUT the private archive (CI on a fork with no bill PDFs): the fake-
    text cases (case_pcia_negative_rate_sign_is_handled,
    case_nbc_gross_reverification_is_not_hardcoded, the settlement-zero
    guard's synthetic half, the fail-closed cases that write their own
    throwaway CSVs) run against synthetic input and do not touch a PDF.
  * ONLY with the private archive (this repo, and any fork with its own bill
    PDFs staged): every case that calls build() or reads statement text for
    the real corpus -- the four-bucket reconciliation, the netted-energy
    cross-check, the dual-period-statement scoping proof, the floor/package
    fraction consistency checks, and the byte-identical regeneration case.
    These raise SkipCase when analysis.bill_decomposition.ELEC_DIR does not
    exist, matching test_bill_decomposition.py's own guard.

Run from the repo root:  ./.venv/bin/python analysis/test_irreducible_bill.py
"""
import csv
import datetime as dt
import json
import pathlib
import re
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import suite_runner  # noqa: E402
import bill_decomposition as bd    # noqa: E402
import irreducible_bill as irr     # noqa: E402

# build_package_floor_fractions() imports behavior_rebuild lazily to read the
# household's EV applicability flag (issue #247), and behavior_rebuild reads
# private/household.yaml at its own import and fails closed without it. The
# corpus-free cases below call that function, so a checkout with no private/
# (CI) needs an intake file to read. Unlike the sibling suites this one does
# NOT point the loader at a synthetic household unconditionally: the corpus
# cases regenerate the committed artifact in-process, and that artifact was
# built from the real intake (charger.kw caps the EV shift). The synthetic
# household is used only when the real one is absent.
import household as _hh            # noqa: E402
if not _hh.PATH.is_file():
    _HH_DIR = tempfile.TemporaryDirectory()
    _hh.PATH = pathlib.Path(_HH_DIR.name) / "household.yaml"
    _hh.PATH.write_text(
        "household:\n  pto_date: 2019-12-01\nlocation:\n  lat: 33.0\n"
        "solar:\n  install_invoice_usd: 30000\n  install_paid_date: 2019-12-01\n"
        "charger:\n  kw: 11.5\ncleaning_history: []\n"
        "gas:\n  therm_allin_usd: 2.0\n"
        "misc:\n  miles_per_year: 12000\n  supercharge_kwh_yr: 500\n")
    _hh._cache = None
# behavior_rebuild is NOT imported here at module top level: it reads
# private/household.yaml at import time and fails closed (SystemExit) if
# absent, same reason irreducible_bill.py itself no longer imports it (or
# battery_dispatch_policies) at module top level (issue #7 CI fix). This
# module's own top-level import must succeed with no private/ directory at
# all so the corpus-independent cases below can run and the corpus-
# dependent ones can SkipCase gracefully instead of crashing the whole
# file. The one case that needs behavior_rebuild
# (case_low_conservation_guard_fires_on_a_poisoned_shift) imports it
# lazily, and only after _require_corpus() has confirmed the private
# archive is present.

ROOT = irr.ROOT
EPS = 1e-9

CASES = []


def case(fn):
    CASES.append(fn)
    return fn


class SkipCase(Exception):
    """Raised by a case whose preconditions this checkout cannot meet (no
    private bill-PDF archive staged). Counted as neither pass nor fail."""


def _require_corpus():
    if not bd.ELEC_DIR.exists():
        raise SkipCase(f"needs the private archive at {bd.ELEC_DIR}")


def _with_ev_flag(has_ev, fn):
    """Run fn() with behavior_rebuild.EV_ANALYSIS (household.has_ev) forced,
    then restore it. behavior_rebuild is imported lazily here for the reason
    the module note above gives; the intake preamble guarantees a file."""
    import behavior_rebuild as br             # lazy, per the module note above
    was = br.EV_ANALYSIS
    br.EV_ANALYSIS = has_ev
    try:
        return fn()
    finally:
        br.EV_ANALYSIS = was


def _close(a, b, eps=EPS):
    return abs(float(a) - float(b)) <= eps


# ---------------------------------------------------------------------------
# The core reconciliation (AC1): four buckets sum to current_charges (a
# TAUTOLOGICAL arithmetic check -- see below), AND the residual bucket
# agrees with an independently sourced computation (the REAL verification;
# case_netted_energy_cross_check_agrees_every_period, next).
# ---------------------------------------------------------------------------
@case
def case_four_bucket_arithmetic_check_passes_every_period():
    """NOT independent verification -- netted_energy_usd is DEFINED as the
    residual current_charges - fixed_charge - non_bypassable_gross -
    taxes_and_fees, so summing all four back together is algebraically
    guaranteed to equal current_charges regardless of whether the first
    three buckets were extracted from the bill correctly; it can only ever
    miss by _c()'s own cent-rounding, far below RECON_TOLERANCE_USD. This
    case exists only to prove the arithmetic itself (and _assert_periods_
    reconcile()'s gate on it) has no coding error -- the actual proof that
    the bucket CLASSIFICATION is correct is
    case_netted_energy_cross_check_agrees_every_period, which compares
    against a computation that does not reuse these same three buckets."""
    _require_corpus()
    result = irr.build()
    bad = [r for r in result["periods"] if not r["four_bucket_arithmetic_check_pass"]]
    assert not bad, f"{len(bad)} period(s) failed the four-bucket arithmetic check: " \
        f"{[(r['statement_date'], r['period'], r['four_bucket_arithmetic_diff_usd']) for r in bad]}"
    # The expected count is read from two committed outputs of the bill parser,
    # not stored here: one period per row of data/bill_periods_electric.csv, which
    # must hold bill_corpus_boundary.json's statements_published statements, and
    # the 2025-10-31 statement is the only one that carries two periods.
    with open(ROOT / "data" / "bill_periods_electric.csv", newline="") as fh:
        committed = [(r["statement_date"], r["period"]) for r in csv.DictReader(fh)]
    boundary = json.loads((ROOT / "data" / "bill_corpus_boundary.json").read_text())
    statements = sorted({s for s, _ in committed})
    assert len(statements) == boundary["statements_published"], \
        (len(statements), boundary["statements_published"])
    two_period = [s for s in statements if sum(1 for x, _ in committed if x == s) > 1]
    assert two_period == ["2025-10-31"], two_period
    want = boundary["statements_published"] + 1
    assert len(committed) == len(set(committed)) == want, (len(committed), want)
    assert result["period_count"] == want, \
        f"expected {want} periods ({want - 2} single-period statements + 1 " \
        f"two-period), got {result['period_count']}"
    assert sorted((r["statement_date"], r["period"]) for r in result["periods"]) \
        == sorted(committed), "the built periods are not the committed period table"
    return f"all {result['period_count']} periods pass the tautological four-bucket " \
        f"arithmetic check (a coding-error guard, not independent verification) " \
        f"within ${irr.RECON_TOLERANCE_USD}"


@case
def case_netted_energy_cross_check_agrees_every_period():
    """AC1's REAL verification: bucket 4 (a residual) agrees with an
    independently-sourced second computation from the printed TOU tables and
    adjustment lines, not merely with itself."""
    _require_corpus()
    result = irr.build()
    bad = [r for r in result["periods"] if not r["netted_energy_cross_check_pass"]]
    assert not bad, f"{len(bad)} period(s) failed the cross-check: " \
        f"{[(r['statement_date'], r['period'], r['netted_energy_cross_check_diff_usd']) for r in bad]}"
    worst = max(result["periods"],
               key=lambda r: abs(r["netted_energy_cross_check_diff_usd"]))
    assert abs(worst["netted_energy_cross_check_diff_usd"]) <= irr.RECON_TOLERANCE_USD
    return (f"worst cross-check residual ${worst['netted_energy_cross_check_diff_usd']:+.2f} "
           f"({worst['statement_date']}/{worst['period']}), tolerance never widened "
           f"from the issue's own ${irr.RECON_TOLERANCE_USD}")


@case
def case_generation_credit_cancels_on_every_cca_period():
    """The bundled-comparison generation table plus its cancelling credit
    must net to ~0 on every CCA period -- this is what licenses excluding
    both from the independent supply term rather than including-and-
    subtracting them."""
    _require_corpus()
    result = irr.build()
    cca_rows = [r for r in result["periods"] if r["generation_provider"] == "CCA"]
    assert cca_rows, "expected at least one CCA period in this corpus"
    bad = [r for r in cca_rows if abs(r["generation_credit_cancel_usd"]) > 0.05]
    assert not bad, f"generation credit did not cancel on: " \
        f"{[(r['statement_date'], r['period'], r['generation_credit_cancel_usd']) for r in bad]}"
    return f"{len(cca_rows)} CCA periods: bundled-comparison + credit cancels to " \
        "within $0.05 on every one"


# ---------------------------------------------------------------------------
# Step 1: the dual-period statement is scoped, not allocated
# ---------------------------------------------------------------------------
@case
def case_dual_period_statement_is_scoped_not_allocated():
    """2025-10-31 carries two periods. Prove the extraction reads each
    period's OWN printed Non-Bypassable Charges / Wildfire Fund Charge /
    Total Taxes & Fees, not a single whole-statement value split by a
    formula."""
    _require_corpus()
    stmt = "2025-10-31"
    periods = ["9/26/25 - 9/30/25", "10/1/25 - 10/27/25"]
    chunks = irr.period_text_chunks(stmt, periods)
    assert set(chunks) == set(periods)
    lines1 = irr.charge_lines_for_period(chunks[periods[0]], f"{stmt}/{periods[0]}")
    lines2 = irr.charge_lines_for_period(chunks[periods[1]], f"{stmt}/{periods[1]}")
    # Each period's own printed values (read directly off the PDF while
    # building this): period 1 is the short 5-day stub, period 2 the 27-day
    # remainder. They must differ from each other -- proof the two chunks are
    # not the same text twice -- and match what was actually printed.
    assert _close(lines1["non_bypassable_charges"], 6.57), lines1
    assert _close(lines1["wildfire_fund_charge"], 1.83), lines1
    assert _close(lines1["total_taxes_and_fees"], 0.57), lines1
    assert _close(lines2["non_bypassable_charges"], 13.21), lines2
    assert _close(lines2["wildfire_fund_charge"], 11.33), lines2
    assert _close(lines2["total_taxes_and_fees"], 3.04), lines2
    assert lines1["non_bypassable_charges"] != lines2["non_bypassable_charges"]
    return ("period 1 (5 days) and period 2 (27 days) of 2025-10-31 each yield "
           "their OWN printed NBC/wildfire/tax values -- no allocation formula "
           "was applied")


@case
def case_dual_period_chunk_count_is_fail_closed():
    """period_text_chunks() must refuse a statement whose anchor count does
    not match what bill_periods_electric.csv says it carries -- a layout
    change or a new multi-period statement must not be silently mis-scoped."""
    _require_corpus()
    try:
        irr.period_text_chunks("2025-10-31", ["9/26/25 - 9/30/25"])  # only 1 expected
    except SystemExit as e:
        assert "anchor" in str(e).lower()
    else:
        raise AssertionError("expected SystemExit on a period-count mismatch")
    return "a wrong expected-period-count is refused with SystemExit"


# ---------------------------------------------------------------------------
# The PCIA sign-before-$ gap found while building this (synthetic; no PDF)
# ---------------------------------------------------------------------------
@case
def case_pcia_negative_rate_sign_is_handled():
    """PCIA is often printed with the sign BEFORE the dollar sign ('kWh x
    -$.03161'). Before issue #46's fix, bd._LINE_PATTERNS' own pcia pattern
    could not match that at all; irr._OWN_PATTERNS has always fixed it locally,
    independently of bd. Now that #46 is fixed, both patterns agree on this
    single-segment line -- proven against this exact real line, run purely as
    a unit check against a string, no PDF needed. What irr still does that
    bd.charge_lines() does not is sum MULTIPLE PCIA segments within one period
    (bd raises on a repeated line with conflicting values instead, by design
    for the single-period statements it compares); that multi-segment summing
    is proven below."""
    line = "PCIA 2023 802 kWh x -$.03161 -25.35"
    raw_pcia_pattern = dict(bd._LINE_PATTERNS)["pcia"]
    m_raw = re.search(raw_pcia_pattern, line)
    assert m_raw, \
        "bd's own pcia pattern no longer matches a negative-rate line -- " \
        "issue #46's fix regressed"
    assert float(m_raw.group(1).split()[-1]) == -25.35, m_raw
    fixed = irr._OWN_PATTERNS["pcia"]
    m = re.search(fixed, line)
    assert m and float(m.group(1)) == -25.35, m

    two_segment_text = ("PCIA 2023 186 kWh x $.00207 .39\n"
                        "PCIA 2023 802 kWh x -$.03161 -25.35\n"
                        "Non-Bypassable Charges 31.43\n"
                        "Wildfire Fund Charge 244 kWh x $.00561 1.37\n"
                        "Total Taxes & Fees on Electric Charges $1.34\n")
    lines = irr.charge_lines_for_period(two_segment_text, "synthetic")
    assert _close(lines["pcia"], 0.39 + -25.35), lines
    return (f"bd's raw pcia pattern and irr's own pattern now agree on a negative-"
           f"rate line (-25.35); irr's own pattern additionally sums two segments "
           f"to {lines['pcia']:.2f}")


@case
def case_wildfire_segments_within_one_period_are_summed():
    """A mid-cycle NBC rate change reprints Wildfire Fund Charge once per
    segment within a SINGLE period (2025-03-04, 2026-02-02 in this corpus).
    Both must be summed, not just the first kept."""
    text = ("Non-Bypassable Charges 31.43\n"
           "Wildfire Fund Charge 244 kWh x $.00561 1.37\n"
           "Wildfire Fund Charge 1,278 kWh x $.00595 7.60\n"
           "Total Taxes & Fees on Electric Charges $1.34\n")
    lines = irr.charge_lines_for_period(text, "synthetic")
    assert _close(lines["wildfire_fund_charge"], 1.37 + 7.60), lines
    return f"two wildfire segments sum to {lines['wildfire_fund_charge']:.2f}, not " \
        "just the first"


@case
def case_conflicting_non_bypassable_charges_within_one_period_raises():
    """Unlike the per-kWh-rate lines, 'Non-Bypassable Charges' is a
    once-per-period subtotal (confirmed across this whole corpus): if it
    ever printed twice with DIFFERENT values inside one period's own scoped
    text, that is a genuine conflict, not a segment split, and must raise."""
    text = ("Non-Bypassable Charges 31.43\n"
           "Non-Bypassable Charges 99.99\n"
           "Wildfire Fund Charge 244 kWh x $.00561 1.37\n"
           "Total Taxes & Fees on Electric Charges $1.34\n")
    try:
        irr.charge_lines_for_period(text, "synthetic")
    except SystemExit as e:
        assert "conflicting" in str(e).lower()
    else:
        raise AssertionError("expected SystemExit on conflicting non_bypassable_charges")
    return "a genuine same-period conflict in non_bypassable_charges raises, unlike " \
        "the segment-split lines"


# ---------------------------------------------------------------------------
# Settlement zero is not a price
# ---------------------------------------------------------------------------
@case
def case_settlement_zero_rows_are_not_priced_as_free_energy():
    """A rate_per_kwh == 0 row in bill_tou_detail.csv is a NEM export
    settlement (kwh <= 0, deferred to true-up), and irr.tou_sums() must
    include its $0 contribution as the correctly-billed-this-period amount,
    never mistake it for a genuine zero-priced positive import."""
    _require_corpus()
    rows = list(csv.DictReader(irr.TOU_CSV.open()))
    zero_rows = [r for r in rows if float(r["rate_per_kwh"]) == 0.0]
    assert zero_rows, "expected settlement-zero rows in this corpus"
    assert all(float(r["kwh"]) <= 0 for r in zero_rows), \
        "found a rate-zero row with positive kwh already in the committed CSV -- " \
        "that would not be a settlement zero"
    return f"{len(zero_rows)} settlement-zero rows in the corpus, all on non-positive kwh"


@case
def case_positive_kwh_at_zero_rate_is_refused():
    """Drive irr.tou_sums()'s own guard with a poisoned temp copy of
    bill_tou_detail.csv (a positive-kwh row at rate 0.00000) -- the real
    predicate, not a re-implementation of it. irr.tou_sums() reads through
    bd.tou_detail(), which reads bd.DATA / "bill_tou_detail.csv" -- that is
    the path that must be monkeypatched, not irr.TOU_CSV (which only the
    provenance row-count uses)."""
    _require_corpus()
    real_csv = irr.TOU_CSV.read_text()
    header, *_ = real_csv.splitlines()
    poisoned_row = "9999-01-01,POISON - POISON,delivery,summer,0,1,on_peak,50.0,0.0"
    with tempfile.TemporaryDirectory() as d:
        tmp_dir = pathlib.Path(d)
        (tmp_dir / "bill_tou_detail.csv").write_text(
            header + "\n" + poisoned_row + "\n")
        saved = bd.DATA
        bd.DATA = tmp_dir
        try:
            try:
                irr.tou_sums("9999-01-01", "POISON - POISON")
            except SystemExit as e:
                assert "settlement" in str(e).lower()
            else:
                raise AssertionError("expected SystemExit on positive kwh at rate 0")
        finally:
            bd.DATA = saved
    return "a positive-kwh row at rate 0.00000 is refused, not priced as free energy"


# ---------------------------------------------------------------------------
# The 12-month floor: internal consistency
# ---------------------------------------------------------------------------
@case
def case_floor_is_internally_consistent():
    """strictly_irreducible_usd (fixed charge alone) is the only figure
    this section calls a floor; non_bypassable_usd_historical and
    combined_usd_historical are reported alongside it, not summed into
    it -- all three must still each not exceed the window total, and each
    percentage must match an independent recomputation."""
    _require_corpus()
    result = irr.build()
    floor = result["twelve_month_floor"]
    assert floor["strictly_irreducible_usd"] <= floor["total_current_charges_usd"] + EPS, \
        "strict floor exceeds the window total"
    assert floor["combined_usd_historical"] <= floor["total_current_charges_usd"] + EPS, \
        "combined total exceeds the window total"
    assert _close(
        floor["combined_usd_historical"],
        round(floor["strictly_irreducible_usd"] + floor["non_bypassable_usd_historical"], 2),
        eps=0.01)
    expected_strict_pct = round(
        100.0 * floor["strictly_irreducible_usd"] / floor["total_current_charges_usd"], 2)
    assert _close(floor["strictly_irreducible_pct_of_total"], expected_strict_pct, eps=0.01), \
        (floor["strictly_irreducible_pct_of_total"], expected_strict_pct)
    expected_combined_pct = round(
        100.0 * floor["combined_usd_historical"] / floor["total_current_charges_usd"], 2)
    assert _close(floor["combined_pct_of_total_historical"], expected_combined_pct, eps=0.01), \
        (floor["combined_pct_of_total_historical"], expected_combined_pct)
    assert floor["window_period_count"] == 13, \
        f"expected 13 periods in the window (12 statements, one splitting into " \
        f"two), got {floor['window_period_count']}"
    assert (len(floor["periods_on_monthly_service_fee"])
           + len(floor["periods_on_base_services_charge"])
           == floor["window_period_count"])
    return (f"strict floor ${floor['strictly_irreducible_usd']} "
           f"({floor['strictly_irreducible_pct_of_total']}%) <= total "
           f"${floor['total_current_charges_usd']}; combined "
           f"${floor['combined_usd_historical']} "
           f"({floor['combined_pct_of_total_historical']}%) matches an "
           "independent recomputation")


@case
def case_floor_recomputed_independently_from_the_artifact_rows():
    """Recompute strictly_irreducible_usd, non_bypassable_usd_historical and
    their percentages DIRECTLY from result['periods'], independent of
    build_floor()'s own internal arithmetic, using the same window
    definition (parse_bills.SUMMARY_STATEMENTS_ELEC)."""
    _require_corpus()
    result = irr.build()
    window = set(irr.SUMMARY_STATEMENTS_ELEC)
    window_rows = [r for r in result["periods"] if r["statement_date"] in window]
    recomputed_strict = round(sum(r["fixed_charge_usd"] for r in window_rows), 2)
    recomputed_nbc = round(sum(r["non_bypassable_gross_usd"] for r in window_rows), 2)
    recomputed_total = round(sum(r["current_charges_usd"] for r in window_rows), 2)
    recomputed_strict_pct = round(100.0 * recomputed_strict / recomputed_total, 2)
    floor = result["twelve_month_floor"]
    assert _close(recomputed_strict, floor["strictly_irreducible_usd"], eps=0.02), \
        (recomputed_strict, floor["strictly_irreducible_usd"])
    assert _close(recomputed_nbc, floor["non_bypassable_usd_historical"], eps=0.02), \
        (recomputed_nbc, floor["non_bypassable_usd_historical"])
    assert _close(recomputed_strict_pct, floor["strictly_irreducible_pct_of_total"], eps=0.02), \
        (recomputed_strict_pct, floor["strictly_irreducible_pct_of_total"])
    return (f"independently recomputed strict floor ${recomputed_strict} matches "
           f"the artifact's ${floor['strictly_irreducible_usd']}; non-bypassable "
           f"${recomputed_nbc} matches ${floor['non_bypassable_usd_historical']}")


@case
def case_build_floor_accepts_a_net_export_window():
    """THIRD adversarial review, issue #7. build_floor() used to raise
    SystemExit if combined_usd_historical (fixed_charge + non_bypassable_gross
    alone) exceeded total_current_charges_usd, treating that as impossible.
    It is not impossible: netted_energy is a signed NEM settlement bucket,
    and a window where the household is a net EXPORTER can legitimately
    price netted_energy negative enough that current_charges falls BELOW
    fixed_charge + non_bypassable_gross alone, even though every period still
    reconciles exactly (fixed_charge + non_bypassable_gross + taxes_and_fees +
    netted_energy == current_charges). This household's real corpus is a
    net importer throughout (net_kwh > 0 in every period), so this state
    can't be driven from real data -- construct it synthetically instead,
    and prove build_floor() now handles it: no SystemExit, and a
    combined_pct_of_total_historical over 100%, the correct (if unusual)
    reflection of a net-export window's economics."""
    real_window = irr.SUMMARY_STATEMENTS_ELEC
    synthetic_rows = [
        {
            # An ordinary net-import period -- included so the window isn't
            # a single degenerate row.
            "statement_date": "2099-01-31",
            "period": "2099-01-31",
            "fixed_charge_usd": 20.00,
            "non_bypassable_gross_usd": 15.00,
            "taxes_and_fees_usd": 5.00,
            "netted_energy_usd": 10.00,
            "current_charges_usd": 50.00,   # 20 + 15 + 5 + 10 = 50
            "gross_kwh": 300.0, "nbc_kwh": 300.0,
            "fixed_charge_kind": "base_services_charge",
        },
        {
            # The net-EXPORT period: export credits make netted_energy
            # negative enough that current_charges (15.00) falls below
            # fixed_charge + non_bypassable_gross alone (20 + 30 = 50) --
            # exactly the condition the old guard refused.
            "statement_date": "2099-02-28",
            "period": "2099-02-28",
            "fixed_charge_usd": 20.00,
            "non_bypassable_gross_usd": 30.00,
            "taxes_and_fees_usd": 5.00,
            "netted_energy_usd": -40.00,
            "current_charges_usd": 15.00,   # 20 + 30 + 5 - 40 = 15
            "gross_kwh": 50.0, "nbc_kwh": 50.0,
            "fixed_charge_kind": "base_services_charge",
        },
    ]
    irr.SUMMARY_STATEMENTS_ELEC = ["2099-01-31", "2099-02-28"]
    try:
        floor = irr.build_floor(synthetic_rows)
    finally:
        irr.SUMMARY_STATEMENTS_ELEC = real_window
    assert floor["window_period_count"] == 2, floor["window_period_count"]
    total = floor["total_current_charges_usd"]
    combined = floor["combined_usd_historical"]
    assert _close(total, 65.00, eps=0.01), total
    assert _close(combined, 85.00, eps=0.01), combined
    # THE POINT: combined legitimately exceeds total -- the exact condition
    # the removed guard treated as an error -- and build_floor() must not
    # raise on it.
    assert combined > total, \
        "test fixture doesn't actually exceed the total -- fix the fixture"
    assert floor["combined_pct_of_total_historical"] > 100.0, \
        floor["combined_pct_of_total_historical"]
    assert _close(floor["strictly_irreducible_usd"], 40.00, eps=0.01)
    return (f"build_floor() accepts a net-export window where combined "
           f"${combined} exceeds total ${total} "
           f"({floor['combined_pct_of_total_historical']}%) instead of "
           "raising the old (mathematically false) guard")


@case
def case_package_floor_fractions_are_consistent():
    """Post-third-review shape: strictly_irreducible_usd IS constant across
    packages (a per-day charge cannot be package-specific), priced at the
    SAME current rate vintage as everything else in the computation
    (annual_days x rates.BSC), not the household's historical mixed-vintage
    fixed-charge total. non_bypassable_usd and combined_usd are NOT
    constant across packages -- each package gets its own recomputation
    from compute_package_gross_imports(). combined_usd is kept for
    reference only; it is strictly_irreducible_usd, not combined_usd, that
    this artifact calls a floor."""
    _require_corpus()
    result = irr.build()
    pf = result["package_floor_fractions"]
    assert set(pf) == {"LOW", "MID", "HIGH"}, sorted(pf)
    expected_fixed = round(pf["LOW"]["annual_days"] * irr.R.BSC, 2)
    for name, row in pf.items():
        assert _close(row["strictly_irreducible_usd"], expected_fixed, eps=0.01)
        assert row["strictly_irreducible_usd"] == \
            pf["LOW"]["strictly_irreducible_usd"], \
            "strictly_irreducible_usd must still be constant across packages"
        expected_combined = round(row["strictly_irreducible_usd"]
                                  + row["non_bypassable_usd"], 2)
        assert _close(row["combined_usd"], expected_combined, eps=0.01), (name, row)
        expected_strict_frac = round(
            row["strictly_irreducible_usd"] / row["projected_bill_current_rates_yr"], 4)
        assert _close(row["strictly_irreducible_fraction_of_projected_bill"],
                     expected_strict_frac, eps=1e-6)
        expected_nbc_frac = round(
            row["non_bypassable_usd"] / row["projected_bill_current_rates_yr"], 4)
        assert _close(row["non_bypassable_fraction_of_projected_bill"],
                     expected_nbc_frac, eps=1e-6)
        expected_combined_frac = round(
            row["combined_usd"] / row["projected_bill_current_rates_yr"], 4)
        assert _close(row["combined_fraction_of_projected_bill"],
                     expected_combined_frac, eps=1e-6)
    # The three combined_usd values are NOT required to be equal -- that was
    # exactly the bug (Finding 1). Assert they actually differ, so a
    # regression back to "held constant" would be caught here.
    combined = {pf[n]["combined_usd"] for n in ("LOW", "MID", "HIGH")}
    assert len(combined) > 1, \
        f"all three packages report the same combined_usd {combined} -- looks like " \
        "the constant-floor bug is back"
    # strictly_irreducible_usd, by contrast, MUST be identical across all
    # three -- that invariance is exactly what makes it (and only it) a
    # genuine floor.
    strict = {pf[n]["strictly_irreducible_usd"] for n in ("LOW", "MID", "HIGH")}
    assert len(strict) == 1, \
        f"strictly_irreducible_usd differs across packages {strict} -- a per-day " \
        "fixed charge must not depend on usage"
    # On this real corpus HIGH has the smallest modeled balance of the three,
    # and its combined_usd is close to LOW/MID's, so it comes out with the
    # largest fraction -- observed on this data, not guaranteed by
    # construction now that the numerators differ too.
    assert pf["HIGH"]["combined_fraction_of_projected_bill"] >= \
        pf["MID"]["combined_fraction_of_projected_bill"] >= \
        pf["LOW"]["combined_fraction_of_projected_bill"]
    return (f"strict floor {pf['LOW']['strictly_irreducible_fraction_of_projected_bill']*100:.1f}% "
           "(identical across packages) / non-bypassable LOW "
           f"{pf['LOW']['non_bypassable_fraction_of_projected_bill']*100:.1f}% / MID "
           f"{pf['MID']['non_bypassable_fraction_of_projected_bill']*100:.1f}% / HIGH "
           f"{pf['HIGH']['non_bypassable_fraction_of_projected_bill']*100:.1f}% "
           "of each package's modeled balance before settlement -- non-bypassable varies by package, "
           "the strict floor does not")


# ---------------------------------------------------------------------------
# Finding 1 (issue #7 fourth adversarial review): baseline_floor prices the
# no-package scenario's fixed/non-bypassable split at the SAME current rate
# vintage as model_baseline_current_rates ($4,904/yr), instead of §12's
# retired comparison against twelve_month_floor's historical split.
# ---------------------------------------------------------------------------
@case
def case_baseline_floor_matches_current_rate_split():
    """baseline_floor's fixed + non-bypassable terms must (a) be internally
    consistent (combined_usd = the sum, fractions = usd / the current-rate
    bill), (b) be priced at the SAME current rate vintage as every package
    (strictly_irreducible_usd = annual_days x rates.BSC, identical to
    package_floor_fractions' LOW/MID/HIGH), and (c) be divided into
    model_baseline_current_rates -- the SAME fully current-rate figure the
    report's $4,904/yr headline actually is, not a historical bill total."""
    _require_corpus()
    result = irr.build()
    bf = result["baseline_floor"]
    pkg_doc = json.loads(irr.PACKAGE_JSON.read_text())
    assert bf["projected_bill_current_rates_yr"] == pkg_doc["model_baseline_current_rates"]
    expected_fixed = round(bf["annual_days"] * irr.R.BSC, 2)
    assert _close(bf["strictly_irreducible_usd"], expected_fixed, eps=0.01)
    pf = result["package_floor_fractions"]
    assert bf["strictly_irreducible_usd"] == pf["LOW"]["strictly_irreducible_usd"], \
        "the baseline's fixed term must be priced identically to every package's " \
        "(same 365-day frame, same current BSC) -- it is the same construction, " \
        "just against a different (no-package) denominator"
    expected_nbc = round(bf["nbc_positive_interval_kwh"] * irr.R.NBC, 2)
    assert _close(bf["non_bypassable_usd"], expected_nbc, eps=0.01)
    expected_combined = round(bf["strictly_irreducible_usd"] + bf["non_bypassable_usd"], 2)
    assert _close(bf["combined_usd"], expected_combined, eps=0.01)
    bill = bf["projected_bill_current_rates_yr"]
    assert _close(bf["strictly_irreducible_fraction_of_projected_bill"],
                 round(bf["strictly_irreducible_usd"] / bill, 4), eps=1e-6)
    assert _close(bf["non_bypassable_fraction_of_projected_bill"],
                 round(bf["non_bypassable_usd"] / bill, 4), eps=1e-6)
    assert _close(bf["combined_fraction_of_projected_bill"],
                 round(bf["combined_usd"] / bill, 4), eps=1e-6)
    return (f"baseline_floor: ${bf['strictly_irreducible_usd']} fixed "
           f"({bf['strictly_irreducible_fraction_of_projected_bill']*100:.1f}%) + "
           f"${bf['non_bypassable_usd']} non-bypassable "
           f"({bf['non_bypassable_fraction_of_projected_bill']*100:.1f}%) of the "
           f"current-rate ${bill}/yr baseline bill -- same vintage throughout")


@case
def case_baseline_floor_differs_from_historical_split():
    """The whole point of Finding 1: baseline_floor's current-rate split
    must NOT equal twelve_month_floor's historical 12-month split -- if it
    did, either the fix is a no-op or the two vintages coincidentally
    matched, and either way the vintage-mixing bug this fix targets (the
    $4,904 current-rate total was being compared against the $264.10/$479.76
    historical split in the same paragraph) would not be caught by this
    test. On this corpus they differ because 4 of the historical window's
    13 periods billed the pre-2025-10-01 flat Monthly Service Fee rather
    than today's per-day BSC, and the historical NBC total reflects
    whatever gross kWh was actually imported that year, not today's rate
    applied to compute_package_gross_imports()'s baseline figure."""
    _require_corpus()
    result = irr.build()
    bf = result["baseline_floor"]
    floor = result["twelve_month_floor"]
    assert not _close(bf["strictly_irreducible_usd"],
                      floor["strictly_irreducible_usd"], eps=0.01), \
        (bf["strictly_irreducible_usd"], floor["strictly_irreducible_usd"])
    assert not _close(bf["non_bypassable_usd"],
                      floor["non_bypassable_usd_historical"], eps=0.01), \
        (bf["non_bypassable_usd"], floor["non_bypassable_usd_historical"])
    return (f"baseline_floor current-rate split (${bf['strictly_irreducible_usd']} / "
           f"${bf['non_bypassable_usd']}) differs from twelve_month_floor's historical "
           f"split (${floor['strictly_irreducible_usd']} / "
           f"${floor['non_bypassable_usd_historical']}) -- the fix changes the "
           "comparison, not just the label")


# ---------------------------------------------------------------------------
# The conceptual fix (issue #7, third adversarial review): NBC is real but
# usage-dependent; only the fixed charge is a genuine, unconditional floor.
# These two cases pin exactly that distinction on the REAL household corpus,
# as explicit, named assertions -- not something a reader has to infer from
# the raw numbers.
# ---------------------------------------------------------------------------
@case
def case_reducing_gross_imports_reduces_non_bypassable_usd():
    """Direct proof, on the real corpus, that non_bypassable_usd is NOT a
    fixed dollar floor: it is billed on gross imported kWh, and a package
    that reduces gross imports relative to the baseline reduces this dollar
    figure too. MID and HIGH (the two grid-charged battery packages) both
    reduce gross imports relative to LOW (which equals the baseline exactly,
    by construction -- an EV shift only moves timing) -- so both must report
    a LOWER non_bypassable_usd than LOW, not the same or a higher one. This
    is the artifact's own evidence that 'non-bypassable' (cannot be avoided
    by switching generation provider) is a different claim from 'the dollar
    amount cannot be reduced' -- a purchase demonstrably reduces it here."""
    _require_corpus()
    result = irr.build()
    pf = result["package_floor_fractions"]
    gross = irr.compute_package_gross_imports()
    assert gross["MID"]["gross_kwh"] < gross["baseline_gross_kwh"], \
        "expected MID to import less gross kWh than the baseline on this corpus"
    assert gross["HIGH"]["gross_kwh"] < gross["baseline_gross_kwh"], \
        "expected HIGH to import less gross kWh than the baseline on this corpus"
    assert pf["MID"]["non_bypassable_usd"] < pf["LOW"]["non_bypassable_usd"], \
        (pf["MID"]["non_bypassable_usd"], pf["LOW"]["non_bypassable_usd"])
    assert pf["HIGH"]["non_bypassable_usd"] < pf["LOW"]["non_bypassable_usd"], \
        (pf["HIGH"]["non_bypassable_usd"], pf["LOW"]["non_bypassable_usd"])
    return (f"MID's gross imports ({gross['MID']['gross_kwh']} kWh) and HIGH's "
           f"({gross['HIGH']['gross_kwh']} kWh) both sit below the baseline "
           f"({gross['baseline_gross_kwh']} kWh); their non_bypassable_usd "
           f"(${pf['MID']['non_bypassable_usd']}, ${pf['HIGH']['non_bypassable_usd']}) "
           f"are both below LOW's (${pf['LOW']['non_bypassable_usd']}) as a direct "
           "result -- non_bypassable_usd is not a fixed floor")


@case
def case_strictly_irreducible_usd_is_identical_across_packages_on_real_data():
    """Pin the one property that actually makes strictly_irreducible_usd a
    floor: it must be IDENTICAL across LOW/MID/HIGH despite their different
    gross-import totals (LOW at the baseline, MID and HIGH lower, per
    case_reducing_gross_imports_reduces_non_bypassable_usd above) -- a
    per-day charge cannot depend on how much energy is imported. This is
    already true by construction (strictly_irreducible_usd is computed from
    annual_days x rates.BSC alone, never from gross_kwh), but pinned here
    as an explicit assertion on the real artifact so a future change that
    accidentally makes it usage-dependent is caught immediately."""
    _require_corpus()
    result = irr.build()
    pf = result["package_floor_fractions"]
    gross_kwh = {name: pf[name]["gross_import_kwh"] for name in ("LOW", "MID", "HIGH")}
    assert len(set(gross_kwh.values())) == 3, \
        f"expected LOW/MID/HIGH to have three DIFFERENT gross-import totals on " \
        f"this corpus (otherwise this test cannot prove the fixed charge is " \
        f"invariant despite usage differing): {gross_kwh}"
    strict = {pf[name]["strictly_irreducible_usd"] for name in ("LOW", "MID", "HIGH")}
    assert len(strict) == 1, \
        f"strictly_irreducible_usd differs across packages despite differing " \
        f"gross imports {gross_kwh}: {strict}"
    return (f"gross imports differ across all three packages {gross_kwh}, but "
           f"strictly_irreducible_usd is identical (${strict.pop()}) for all "
           "three -- the fixed charge does not move with usage")


@case
def case_low_package_load_total_equals_baseline_exactly():
    """Finding 1's directional proof #1: the EV-shift-only package (LOW) can
    only move WHEN energy is drawn, never the annual total. The shifted load
    series must sum EXACTLY to the baseline (behavior_rebuild's own
    _conserve() guard already refuses a shift that drops or invents energy).
    LOW's gross IMPORT is that total minus the shifted kWh met by the export
    recorded in the destination interval, which the reference below works out
    with its own arithmetic from the load series."""
    _require_corpus()
    import numpy as np                        # lazy: only this case needs it
    import behavior_rebuild as br             # lazy, per the module note above
    import battery_dispatch_policies as bdp   # lazy, same reason
    gross = irr.compute_package_gross_imports()
    real_csv = br.CSV
    br.CSV = str(irr._raw_interval_csv())
    try:
        d = br.load()
    finally:
        br.CSV = real_csv
    imp0 = d.Consumption.values.astype(float)
    gen0 = d.Generation.values.astype(float)
    load, _moved, _scen = bdp.free_fix_shift(d, imp0)
    assert abs(float(load.sum()) - float(imp0.sum())) < 1e-6, (load.sum(), imp0.sum())
    added = np.clip(load - imp0, 0.0, None)
    met = np.minimum(added, gen0)
    assert float(met.sum()) > 1.0, (
        "no shifted load meets recorded export on this archive", float(met.sum()))
    assert gross["LOW"]["kwh_met_by_export"] == round(float(met.sum()), 1), (
        gross["LOW"], float(met.sum()))
    assert gross["LOW"]["gross_kwh"] == round(float((load - met).sum()), 1), (
        gross["LOW"], float((load - met).sum()))
    assert gross["LOW"]["gross_kwh"] < gross["baseline_gross_kwh"], gross["LOW"]
    assert gross["baseline_gross_kwh"] == round(float(load.sum()), 1), gross
    # the positive interval net is the same on the routed and the paired reading
    assert gross["LOW"]["nbc_kwh"] == round(float(irr.R.nbc_kwh(load, gen0).sum()), 6), (
        gross["LOW"], float(irr.R.nbc_kwh(load, gen0).sum()))
    return (f"the shifted load sums to the baseline ({gross['baseline_gross_kwh']} kWh); "
            f"{gross['LOW']['kwh_met_by_export']} kWh of it meets recorded export, so "
            f"LOW gross imports are {gross['LOW']['gross_kwh']} kWh")


@case
def case_mid_and_high_package_gross_imports_are_not_held_constant():
    """Finding 1's directional proof #2: MID and HIGH (grid-charged battery
    packages) must NOT come back equal to the baseline -- the retired
    docstring asserted they could only be equal or higher (round-trip loss);
    prove here that they actually differ from the baseline (in EITHER
    direction -- the point of this fix is that the direction is computed,
    not assumed) and that MID and HIGH differ from each other (13.5 kWh vs
    27 kWh usable capacity must dispatch differently)."""
    _require_corpus()
    gross = irr.compute_package_gross_imports()
    base = gross["baseline_gross_kwh"]
    mid, high = gross["MID"]["gross_kwh"], gross["HIGH"]["gross_kwh"]
    assert mid != base, f"MID gross imports ({mid}) exactly equal the baseline " \
        f"({base}) -- expected the battery dispatch to change the annual total"
    assert high != base, f"HIGH gross imports ({high}) exactly equal the baseline"
    assert mid != high, "MID and HIGH came back identical despite different capacity"
    assert gross["MID"]["kwh_served"] > 0 and gross["HIGH"]["kwh_served"] > 0
    return (f"MID {mid} kWh, HIGH {high} kWh, both != baseline {base} kWh and != "
           "each other -- the direction is computed, not asserted")


@case
def case_package_gross_imports_sanity_check_against_historical_bills():
    """Verification the issue asked for explicitly: the computed baseline
    (package-free) gross-import total, from the raw interval export, must
    resemble the household's actual historical gross-import total from the
    bills (data/bill_periods_electric.csv, the same 12-month window
    build_floor() sums) -- different data sources, same household, same
    rough magnitude."""
    _require_corpus()
    result = irr.build()
    gross = irr.compute_package_gross_imports()
    hist = result["twelve_month_floor"]["historical_gross_kwh_window"]
    rel_diff = abs(gross["baseline_nbc_kwh"] - hist) / hist
    assert rel_diff <= irr.GROSS_IMPORT_SANITY_FRACTION, (gross["baseline_gross_kwh"], hist)
    return (f"interval-export baseline {gross['baseline_gross_kwh']} kWh vs "
           f"historical bill total {hist} kWh: {rel_diff*100:.1f}% apart, within "
           f"the {irr.GROSS_IMPORT_SANITY_FRACTION*100:.0f}% sanity margin")


@case
def case_package_gross_imports_consistent_with_committed_dispatch_artifact():
    """Cross-check against data/battery_dispatch_policies.json: that artifact's
    top-level pw3/pw3x published policy blocks report kwh_served for the BASELINE
    (no EV shift) import series, a different scenario than this script's
    post-EV-shift MID/HIGH -- but the same household, same battery hardware,
    same dispatch rule, so the two kwh_served figures must sit in the same
    ballpark, not differ by an order of magnitude (which would mean the
    reused pipeline calls are wrong, not just differently scoped)."""
    _require_corpus()
    gross = irr.compute_package_gross_imports()
    committed = json.loads((irr.ROOT / "data" / "battery_dispatch_policies.json").read_text())
    _pub = committed["published_policy"]
    pw3_served = committed["pw3"][_pub]["kwh_served"]
    pw3x_served = committed["pw3x"][_pub]["kwh_served"]
    mid_served = gross["MID"]["kwh_served"]
    high_served = gross["HIGH"]["kwh_served"]
    assert abs(mid_served - pw3_served) / pw3_served <= 0.15, (mid_served, pw3_served)
    assert abs(high_served - pw3x_served) / pw3x_served <= 0.15, (high_served, pw3x_served)
    return (f"post-EV-shift kwh_served MID {mid_served} vs committed baseline "
           f"pw3 {pw3_served}, HIGH {high_served} vs pw3x {pw3x_served} -- "
           "same ballpark")


@case
def case_build_package_floor_fractions_direction_matches_a_synthetic_case():
    """A pure, corpus-free proof of the ARITHMETIC (not the real household's
    data): feed build_package_floor_fractions() a synthetic gross-import dict
    where MID/HIGH are known to sit below and above the baseline
    respectively, and assert the resulting non_bypassable_usd and combined_usd
    move in the SAME direction as the synthetic input -- i.e. the function
    actually computes the direction from its argument rather than asserting
    one. strictly_irreducible_usd must NOT move at all -- it depends only on
    annual_days x rates.BSC, never on gross_kwh."""
    # Only historical_gross_kwh_window is actually read by
    # build_package_floor_fractions()/_sanity_check_gross_imports() -- the
    # fixed-charge term now comes from gross["annual_days"] x rates.BSC, not
    # from this floor dict (Finding 1, second adversarial review).
    floor = {"historical_gross_kwh_window": 20000.0}
    # Both sides state the same household (issue #247): the numerator's
    # free_fix_scenario and the artifact's packages.LOW.free_fix_scenario are
    # scenario a, and the intake flag is forced to agree for the call.
    packages_json = {"packages": {
        "LOW": {"projected_bill_current_rates_yr": 3000.0, "free_fix_scenario": "a"},
        "MID": {"projected_bill_current_rates_yr": 1400.0},
        "HIGH": {"projected_bill_current_rates_yr": 1200.0},
    }}
    gross = {
        "baseline_gross_kwh": 20000.0, "baseline_nbc_kwh": 20000.0,
        "annual_days": 365,
        "free_fix_scenario": "a",
        "LOW": {"gross_kwh": 20000.0, "nbc_kwh": 20000.0},
        "MID": {"gross_kwh": 19000.0, "nbc_kwh": 19000.0, "kwh_served": 100.0},   # DOWN vs baseline
        "HIGH": {"gross_kwh": 21000.0, "nbc_kwh": 21000.0, "kwh_served": 100.0},  # UP vs baseline
    }

    class _FakePackageJson:
        def read_text(self):
            return json.dumps(packages_json)

    real_package_json = irr.PACKAGE_JSON
    irr.PACKAGE_JSON = _FakePackageJson()
    try:
        pf = _with_ev_flag(True, lambda: irr.build_package_floor_fractions(floor, gross))
    finally:
        irr.PACKAGE_JSON = real_package_json
    assert pf["LOW"]["non_bypassable_usd"] == round(20000.0 * irr.R.NBC, 2), pf
    assert pf["MID"]["non_bypassable_usd"] < pf["LOW"]["non_bypassable_usd"], pf
    assert pf["HIGH"]["non_bypassable_usd"] > pf["LOW"]["non_bypassable_usd"], pf
    assert pf["MID"]["combined_usd"] < pf["LOW"]["combined_usd"] < pf["HIGH"]["combined_usd"], pf
    assert pf["LOW"]["strictly_irreducible_usd"] == pf["MID"]["strictly_irreducible_usd"] \
        == pf["HIGH"]["strictly_irreducible_usd"], \
        "strictly_irreducible_usd moved with a synthetic gross-import change -- " \
        "it must depend only on annual_days x rates.BSC"
    assert irr.PACKAGE_JSON is real_package_json  # restored, real path untouched
    return ("a synthetic gross-import dict with MID below and HIGH above the "
           "baseline produces non_bypassable_usd/combined_usd that move in "
           "the SAME direction, while strictly_irreducible_usd stays fixed -- "
           "proves the direction is computed from the argument, not hardcoded, "
           "and that only the fixed-charge term is invariant")


@case
def case_gross_import_sanity_check_rejects_a_wild_mismatch():
    """_sanity_check_gross_imports() must refuse (not silently publish) a
    baseline gross-import figure that does not resemble the historical bill
    total -- pure-function test, no corpus needed."""
    floor = {"historical_gross_kwh_window": 20000.0}
    gross_ok = {"baseline_gross_kwh": 21000.0, "baseline_nbc_kwh": 21000.0}          # 5% apart: fine
    gross_bad = {"baseline_gross_kwh": 30000.0, "baseline_nbc_kwh": 30000.0}         # 50% apart: refuse
    irr._sanity_check_gross_imports(gross_ok, floor)    # must not raise
    try:
        irr._sanity_check_gross_imports(gross_bad, floor)
    except SystemExit as e:
        assert "%" in str(e)
    else:
        raise AssertionError("expected SystemExit on a wildly mismatched baseline")
    return "a >15% mismatch between the interval baseline and the historical " \
        "bill total is refused; a <=15% mismatch is accepted"


@case
def case_low_conservation_guard_fires_on_a_poisoned_shift():
    """compute_package_gross_imports() must refuse to publish if
    behavior_rebuild.shift_ev() ever comes back with a gross-import total
    that differs from the baseline -- LOW is supposed to be an exact
    conservation (timing-only shift). Poison shift_ev() to return a series
    missing 100 kWh and prove the guard fires rather than silently
    publishing a wrong LOW figure."""
    _require_corpus()
    import numpy as np             # lazy: only this case needs it
    import behavior_rebuild as br  # lazy: only safe once the corpus guard above has passed

    real_shift_ev = br.shift_ev

    def poisoned(d, ev, sessions, mask, sop_idx, sop_ts):
        imp, moved = real_shift_ev(d, ev, sessions, mask, sop_idx, sop_ts)
        imp = imp.copy()
        # silently drop 100 kWh -- must be caught. 1 kWh comes out of each of
        # the 100 largest intervals, so no interval goes negative and the only
        # guard left to fire is the annual-total one under test.
        top = np.argsort(imp)[-100:]
        assert imp[top].min() > 1.0, imp[top].min()
        imp[top] -= 1.0
        return imp, moved

    # Patch the shared behavior_rebuild module object directly (not via an
    # irr.br attribute -- irreducible_bill.py now imports behavior_rebuild
    # lazily inside compute_package_gross_imports() itself, so there is no
    # module-level irr.br to patch until that function runs; sys.modules
    # caching means this br IS the same object that import will bind to).
    br.shift_ev = poisoned
    try:
        try:
            irr.compute_package_gross_imports()
        except SystemExit as e:
            assert "differ from the baseline" in str(e), str(e)
        else:
            raise AssertionError("expected SystemExit on a broken LOW conservation")
    finally:
        br.shift_ev = real_shift_ev
    return "a poisoned shift_ev() that drops 100 kWh is caught by the LOW " \
        "conservation guard, not silently published"


@case
def case_low_package_free_fix_follows_the_has_ev_flag():
    """issue #147: LOW is THIS household's free behavior fix, and which fix
    that is follows the intake flag household.has_ev -- behavior scenario a
    (the EV charge reschedule) when true, behavior scenario c (the flexible
    house-load shift) when false. MID and HIGH dispatch the battery on top of
    whichever one ran.

    compute_package_gross_imports() used to call behavior_rebuild.shift_ev()
    unconditionally. On a household with no EV that moves nothing and raises
    nothing: LOW came back equal to the baseline (which it must anyway, since
    both shifts conserve energy), so the existing conservation guard could not
    see the problem, and MID/HIGH silently dispatched the battery on an
    UNSHIFTED year while package_results.json's own MID/HIGH sat on scenario c.
    Two pipelines under one set of package names, published without a murmur.

    Both branches run here, on the real archive. The no-EV half is checked on
    ARITHMETIC: MID and HIGH must equal an INDEPENDENT transcription of
    "scenario c, then the published dispatch at each capacity", and must NOT equal
    the same dispatch on the unshifted baseline. A shift that moved nothing
    would still report scenario "c"; it would land on the baseline figures, so
    the label alone cannot carry this case."""
    _require_corpus()
    import numpy as np                        # lazy: only this case needs it
    import behavior_rebuild as br             # lazy, per the module note above
    import battery_dispatch_policies as bdp   # lazy, same reason

    gross_ev = irr.compute_package_gross_imports()
    assert gross_ev["free_fix_scenario"] == "a", (
        "this checkout's household has an EV, so LOW must be behavior "
        "scenario a", gross_ev["free_fix_scenario"])
    assert gross_ev["kwh_moved_free_fix"] > 0, gross_ev["kwh_moved_free_fix"]

    real_flag = br.EV_ANALYSIS
    br.EV_ANALYSIS = False
    try:
        gross = irr.compute_package_gross_imports()

        # --- the independent transcription, under the same forced flag -----
        real_csv = br.CSV
        br.CSV = str(irr._raw_interval_csv())
        try:
            d = br.load()
        finally:
            br.CSV = real_csv
        imp0 = d.Consumption.values.astype(float)
        gen0 = d.Generation.values.astype(float)
        sop_idx, sop_ts = br.build_sop_index(d)
        ev, _sessions = br.detect_sessions(d)
        # behavior_rebuild.main()'s own scenario-c arguments for a house with
        # no charger: a quarter of each day's remaining on-peak non-EV import,
        # capped at the largest 15-min import this meter has recorded. The
        # fraction is a literal here so the reference does not simply follow
        # whatever the generator decides scenario c means; the assertion below
        # pins the two together.
        # The cap is on the interval's whole import, so the existing import
        # is what the shift finds already counted against it.
        load_c, moved_c = br.shift_house(d, imp0, ev, 0.25,
                                         sop_idx, sop_ts, float(np.max(imp0)),
                                         occupied=imp0)
        # the two meter channels after the shift, written out here: load the
        # shift adds to an interval is met by the export recorded there first
        added_c = np.clip(load_c - imp0, 0.0, None)
        met_c = np.minimum(added_c, gen0)
        imp_c, exp_c = load_c - met_c, gen0 - met_c
        ref_mid_imp, _, ref_mid_served, _ = bdp.run_batt(
            d, imp_c, exp_c, 13.5, bdp.PUBLISHED_POLICY, charge_kw=bdp.CHARGE_KW)
        ref_high_imp, _, ref_high_served, _ = bdp.run_batt(
            d, imp_c, exp_c, 27.0, bdp.PUBLISHED_POLICY,
            charge_kw=bdp.CHARGE_KW_WITH_EXPANSION)
        # what MID would have been with NO free fix at all -- the figure the
        # unconditional-shift_ev defect actually produced here
        _, _, unshifted_served, _ = bdp.run_batt(
            d, imp0, gen0, 13.5, bdp.PUBLISHED_POLICY, charge_kw=bdp.CHARGE_KW)
    finally:
        br.EV_ANALYSIS = real_flag

    assert bdp.HOUSE_SHIFT_FRAC == 0.25, (
        "battery_dispatch_policies.HOUSE_SHIFT_FRAC changed; the literal in "
        "the reference above has to change with it", bdp.HOUSE_SHIFT_FRAC)
    assert gross["free_fix_scenario"] == "c", (
        "with household.has_ev false LOW must be behavior scenario c",
        gross["free_fix_scenario"])
    assert "behavior scenario c" in gross["method"], gross["method"]
    assert gross["kwh_moved_free_fix"] == round(moved_c, 1), (
        "LOW did not move what the scenario-c house shift moves",
        gross["kwh_moved_free_fix"], moved_c)
    assert gross["kwh_moved_free_fix"] > 0, (
        "the no-EV free fix moved nothing, so this case could not tell a "
        "working shift from the unconditional-shift_ev defect", gross)
    # LOW still conserves energy exactly -- true of scenario c as well: its
    # gross import is the baseline's minus the shifted kWh met by export
    assert gross["LOW"]["kwh_met_by_export"] == round(float(met_c.sum()), 1), (
        gross["LOW"], float(met_c.sum()))
    assert gross["LOW"]["gross_kwh"] == round(float(imp_c.sum()), 1), (
        gross["LOW"], float(imp_c.sum()))
    assert abs(float(imp_c.sum()) + float(met_c.sum())
               - gross["baseline_gross_kwh"]) < 0.05, (
        float(imp_c.sum()), float(met_c.sum()), gross["baseline_gross_kwh"])
    # the arithmetic: MID and HIGH dispatched the SHIFTED year
    assert gross["MID"]["gross_kwh"] == round(float(ref_mid_imp.sum()), 1), (
        gross["MID"], round(float(ref_mid_imp.sum()), 1))
    assert gross["MID"]["kwh_served"] == round(ref_mid_served, 1), (
        gross["MID"], ref_mid_served)
    assert gross["HIGH"]["gross_kwh"] == round(float(ref_high_imp.sum()), 1), (
        gross["HIGH"], round(float(ref_high_imp.sum()), 1))
    assert gross["HIGH"]["kwh_served"] == round(ref_high_served, 1), (
        gross["HIGH"], ref_high_served)
    # ... and NOT the unshifted one
    assert abs(gross["MID"]["kwh_served"] - round(unshifted_served, 1)) > 1.0, (
        "MID serves exactly what the battery serves on the UNSHIFTED baseline: "
        "the free fix contributed nothing, which is the defect this case "
        "exists to catch", gross["MID"]["kwh_served"], unshifted_served)
    return ("compute_package_gross_imports follows household.has_ev: this "
            f"household (flag true) runs behavior scenario a "
            f"({gross_ev['kwh_moved_free_fix']} kWh); with the flag forced "
            f"false it runs behavior scenario c ({gross['kwh_moved_free_fix']} "
            f"kWh), LOW plus the kWh met by export still equals the baseline, "
            f"and MID/HIGH match "
            f"an independent scenario-c transcription ({gross['MID']['kwh_served']} "
            f"/ {gross['HIGH']['kwh_served']} kWh served) rather than the "
            f"unshifted dispatch ({round(unshifted_served, 1)} kWh)")


def _hand_built_meter(n_days):
    """n_days of January weekdays from Mon 2026-01-05 with the columns
    behavior_rebuild.load() returns, no load and no export anywhere."""
    import pandas as pd                       # lazy: only these cases need it
    d = pd.DataFrame({"dt": pd.date_range("2026-01-05", periods=96 * n_days,
                                          freq="15min")})
    d["hour"] = d.dt.dt.hour + d.dt.dt.minute / 60
    d["wkend"] = d.dt.dt.date.map(irr.R.off_peak_day)
    d["p"] = [irr.R.period_at(ts) for ts in d.dt]
    d["seas"] = "W"
    d["ym"] = d.dt.dt.to_period("M")
    d["Consumption"] = 0.0
    d["Generation"] = 0.0
    return d


def _gross_imports_on(d):
    """compute_package_gross_imports() on a hand-built meter frame, for a
    household with no EV (the house shift needs no charger signature)."""
    import behavior_rebuild as br             # lazy, per the module note above
    real = (br.load, irr._raw_interval_csv)
    br.load = lambda: d.copy()
    irr._raw_interval_csv = lambda: "not read: br.load is replaced"
    try:
        return _with_ev_flag(False, irr.compute_package_gross_imports)
    finally:
        br.load, irr._raw_interval_csv = real


@case
def case_low_gross_import_is_the_baseline_minus_the_shifted_load_met_by_export():
    """Three January weekdays, no charger. The cap is the largest 15-minute
    import, 3.0 kWh.
      Mon 18:00..18:45 (72..75): 3.0 kWh of import each. Tue 00:00 (96):
      1.0 kWh of recorded export, no import.
    25% of 4 x 3.0 = 3.0 kWh moves, all of it to Tue 00:00. 1.0 kWh of it is
    met by the recorded export; 2.0 kWh is import.
      baseline gross import 12.0; positive interval net 12.0
      LOW gross import 4 x 2.25 + 2.0 = 11.0 = 12.0 - 1.0 met by export
      LOW positive interval net 4 x 2.25 + 2.0 = 11.0
    The paired reading (3.0 kWh of import at Tue 00:00 beside 1.0 kWh of
    export) has gross import 12.0 and the same positive interval net,
    4 x 2.25 + (3.0 - 1.0) = 11.0: the net does not depend on the routing,
    the gross import does."""
    _require_corpus()
    d = _hand_built_meter(3)
    for i in (72, 73, 74, 75):
        d.loc[i, "Consumption"] = 3.0
    d.loc[96, "Generation"] = 1.0
    assert d.p.values[72] == "on" and d.p.values[96] == "sop"
    gross = _gross_imports_on(d)
    assert gross["free_fix_scenario"] == "c", gross["free_fix_scenario"]
    assert gross["kwh_moved_free_fix"] == 3.0, gross["kwh_moved_free_fix"]
    assert gross["baseline_gross_kwh"] == 12.0, gross["baseline_gross_kwh"]
    assert gross["baseline_nbc_kwh"] == 12.0, gross["baseline_nbc_kwh"]
    assert gross["LOW"] == {"gross_kwh": 11.0, "nbc_kwh": 11.0,
                            "kwh_met_by_export": 1.0}, gross["LOW"]
    # the paired reading's positive interval net, by hand: 4 x 2.25 + (3.0 - 1.0)
    assert 4 * 2.25 + (3.0 - 1.0) == gross["LOW"]["nbc_kwh"]
    return ("3.0 kWh of shifted load lands on 1.0 kWh of recorded export: LOW "
            "gross import is 11.0 kWh against a 12.0 kWh baseline, and the "
            "positive interval net is 11.0 kWh on the routed and the paired reading")


@case
def case_mid_and_high_dispatch_on_the_routed_channels():
    """Fourteen January weekdays, no charger: 0.5 kWh of import per interval,
    0.75 kWh on-peak, and 0.05 kWh of recorded export in every interval from
    00:00 to 05:45. The house shift places its load from midnight, on that
    export. MID and HIGH must equal the published dispatch on the routed
    channels (the reference routes them with its own arithmetic) and must
    differ from the dispatch on the paired reading, where the 0.05 kWh still
    shows as export beside the shifted load."""
    _require_corpus()
    import numpy as np                        # lazy: only this case needs it
    import behavior_rebuild as br             # lazy, per the module note above
    import battery_dispatch_policies as bdp   # lazy, same reason

    d = _hand_built_meter(14)
    d["Consumption"] = 0.5
    d.loc[d.p.values == "on", "Consumption"] = 0.75
    night = (d.p.values == "sop") & (d.hour.values < 6)
    assert int(night.sum()) == 14 * 24, int(night.sum())
    d.loc[night, "Generation"] = 0.05
    # 14 days x (96 x 0.5 + 20 on-peak intervals x 0.25 more) = 742.0 kWh
    assert abs(float(d.Consumption.sum()) - 742.0) < 1e-9

    gross = _gross_imports_on(d)

    def _reference():
        imp0 = d.Consumption.values.astype(float)
        exp0 = d.Generation.values.astype(float)
        sop_idx, sop_ts = br.build_sop_index(d)
        load, moved = br.shift_house(d, imp0, np.zeros(len(d)), 0.25, sop_idx,
                                     sop_ts, float(imp0.max()), occupied=imp0)
        added = np.clip(load - imp0, 0.0, None)
        met = np.minimum(added, exp0)
        out = {"moved": float(moved), "met": float(met.sum())}
        for name, (imp, exp) in (("routed", (load - met, exp0 - met)),
                                 ("paired", (load, exp0))):
            mid = bdp.run_batt(d, imp, exp, 13.5, bdp.PUBLISHED_POLICY,
                               charge_kw=bdp.CHARGE_KW)
            high = bdp.run_batt(d, imp, exp, 27.0, bdp.PUBLISHED_POLICY,
                                charge_kw=bdp.CHARGE_KW_WITH_EXPANSION)
            out[name] = {"mid_gross": float(mid[0].sum()), "mid_served": float(mid[2]),
                         "high_gross": float(high[0].sum()), "high_served": float(high[2]),
                         "low_nbc": float(irr.R.nbc_kwh(imp, exp).sum())}
        return out

    ref = _with_ev_flag(False, _reference)
    routed, paired = ref["routed"], ref["paired"]
    # 14 days x 20 on-peak intervals x 0.75 kWh x 25% = 52.5 kWh moved
    assert abs(ref["moved"] - 52.5) < 1e-9, ref["moved"]
    assert gross["kwh_moved_free_fix"] == 52.5, gross["kwh_moved_free_fix"]
    assert ref["met"] > 1.0, ref["met"]
    assert gross["baseline_gross_kwh"] == 742.0, gross["baseline_gross_kwh"]
    assert gross["LOW"]["gross_kwh"] == round(742.0 - ref["met"], 1), (gross["LOW"], ref)
    for key in ("mid_gross", "mid_served", "high_gross", "high_served"):
        assert abs(routed[key] - paired[key]) > 1.0, (
            "the routed and paired readings agree on this figure, so the case "
            "cannot tell them apart", key, routed[key], paired[key])
    for name, pre in (("MID", "mid"), ("HIGH", "high")):
        assert gross[name]["gross_kwh"] == round(routed[pre + "_gross"], 1), (
            name, gross[name], routed)
        assert gross[name]["kwh_served"] == round(routed[pre + "_served"], 1), (
            name, gross[name], routed)
    # the positive interval net after the fix is the same on both readings
    assert abs(routed["low_nbc"] - paired["low_nbc"]) < 1e-9, (routed, paired)
    assert gross["LOW"]["nbc_kwh"] == round(routed["low_nbc"], 6), (gross["LOW"], routed)
    return (f"{ref['met']:.2f} kWh of shifted load meets recorded export; MID and "
            f"HIGH equal the routed dispatch ({gross['MID']['gross_kwh']} / "
            f"{gross['HIGH']['gross_kwh']} kWh gross import) and not the paired "
            f"reading ({paired['mid_gross']:.1f} / {paired['high_gross']:.1f} kWh)")


@case
def case_raw_interval_csv_is_fail_closed_on_wrong_match_count():
    """_raw_interval_csv() must refuse anything but exactly one match under
    private/1-raw-data/ -- zero (missing export) or two-or-more (a stale
    leftover copy from a previous refresh) must both stop the run rather
    than silently pick one."""
    with tempfile.TemporaryDirectory() as td:
        tmp = pathlib.Path(td)
        (tmp / "private" / "1-raw-data").mkdir(parents=True)
        real_root = irr.ROOT
        irr.ROOT = tmp
        try:
            try:
                irr._raw_interval_csv()
            except SystemExit as e:
                assert "found 0" in str(e)
            else:
                raise AssertionError("expected SystemExit with zero matches")
            (tmp / "private" / "1-raw-data" / "Electric_15_Minute_a.csv").write_text("x")
            (tmp / "private" / "1-raw-data" / "Electric_15_Minute_b.csv").write_text("x")
            try:
                irr._raw_interval_csv()
            except SystemExit as e:
                assert "found 2" in str(e)
            else:
                raise AssertionError("expected SystemExit with two matches")
        finally:
            irr.ROOT = real_root
    return "zero or two-or-more raw interval CSVs under private/1-raw-data/ both " \
        "refuse, rather than picking one silently"


# ---------------------------------------------------------------------------
# Minimum-bill provision
# ---------------------------------------------------------------------------
@case
def case_minimum_bill_provision_never_triggered_in_this_data():
    _require_corpus()
    result = irr.build()
    mb = result["minimum_bill_provision"]
    assert mb["sentence_found_in_statements"], \
        "expected the Minimum Charge Adjustment glossary sentence somewhere in the corpus"
    assert mb["dollar_line_item_ever_printed"] == [], \
        "found an actual Minimum Charge Adjustment dollar line -- the artifact's " \
        "'never triggered' claim needs updating, not this test relaxed"
    assert mb["legacy_figure_applicable_to_this_household"] is False
    window_periods = mb["monthly_net_position_window"]
    assert len(window_periods) == 13
    assert all(p["net_kwh"] > 0 for p in window_periods), \
        "expected every period in the window to show a positive (net-import) net_kwh"
    assert mb["any_period_net_generator_in_window"] is False
    # Finding 2 (fourth adversarial review): the annual trigger is now
    # evaluated per true-up year, not per SUMMARY_STATEMENTS_ELEC's fixed
    # bill audit -- these assertions are on the true-up-year figure.
    assert mb["annual_trigger_basis"] == "complete_true_up_cycle", mb["annual_trigger_basis"]
    assert mb["annual_trigger_limitation"] is None
    assert mb["annual_trigger_true_up_date"] == "2025-12-26"
    assert mb["complete_true_up_years"] == ["2025-12-26"]
    assert mb["annual_net_generator"] is False
    assert mb["annual_net_kwh_sum"] > 0
    assert mb["provision_triggered_in_this_data"] is False
    # Finding 2 (issue #7 SECOND adversarial review): this corpus has
    # exactly ONE complete true-up cycle today, so annual_trigger_years
    # must carry exactly that one year's full detail (not a bare list of
    # dates), and most_recent_true_up_year must be that SAME year -- proving
    # the fix reproduces today's real answer exactly, only changing what
    # happens once a second complete cycle appears.
    assert len(mb["annual_trigger_years"]) == 1, mb["annual_trigger_years"]
    assert mb["annual_trigger_years"][0]["true_up_date"] == "2025-12-26"
    assert mb["most_recent_true_up_year"] is not None
    assert mb["most_recent_true_up_year"]["true_up_date"] == "2025-12-26"
    assert mb["most_recent_true_up_year"] == mb["annual_trigger_years"][0]
    assert mb["most_recent_true_up_year"]["annual_net_kwh_sum"] == mb["annual_net_kwh_sum"]
    assert mb["most_recent_true_up_year"]["annual_net_generator"] == mb["annual_net_generator"]
    return (f"{len(window_periods)} fixed-audit periods checked, all net_kwh > 0; "
           f"the complete true-up year (2025-12-26) sums to "
           f"{mb['annual_net_kwh_sum']} kWh > 0 -- the provision's own annual "
           "trigger condition never held in this data")


@case
def case_minimum_bill_annual_trigger_is_the_sum_not_any_single_month():
    """Finding 2 (issue #7 second adversarial review): a mixed-sign true-up
    year -- one net-negative period, several larger net-positive periods,
    annual sum still positive -- must report annual_net_generator False even
    though a month-level any() check would say True for that one period. This
    is exactly the scenario silently mishandled by the
    retired ever_net_generator_in_window == any(...) logic.

    Uses group_periods_by_true_up_year() directly with a synthetic
    true_up_date_by_stmt mapping (Finding 2, fourth adversarial review: the
    grouping itself is a pure function over rows + an already-resolved
    true-up date per statement, so this needs no backing PDF -- unlike
    statement_true_up_date(), which reads bd.statement_text())."""
    rows = [
        {"statement_date": "2099-01-01", "period": "1/1/99 - 1/31/99",
         "days": 31, "net_kwh": -50.0},
        {"statement_date": "2099-02-01", "period": "2/1/99 - 3/2/99",
         "days": 30, "net_kwh": 300.0},
        {"statement_date": "2099-03-01", "period": "3/3/99 - 4/1/99",
         "days": 30, "net_kwh": 300.0},
    ]
    true_up = {r["statement_date"]: dt.date(2099, 4, 1) for r in rows}
    groups = irr.group_periods_by_true_up_year(rows, true_up)
    assert len(groups) == 1, groups
    g = groups[0]
    assert _close(g["annual_net_kwh_sum"], 550.0), g["annual_net_kwh_sum"]
    assert g["annual_net_generator"] is False, \
        "the annual SUM is positive (550 kWh) even though one period was " \
        "net-negative -- annual_net_generator must follow the sum, not any()"
    return ("one net-negative period (-50 kWh) among two larger net-positive "
           "periods (+300 each), grouped into one true-up year: "
           "annual_net_generator=False (sum +550 kWh) even though a lone-period "
           "any() check would say True -- the annual trigger follows the sum, "
           "not any single month")


@case
def case_true_up_years_group_by_printed_true_up_date():
    """On the real corpus.
    Every statement prints its own 'True-Up Date:' field, and this
    household's true-up date is 12/26 (2024, 2025) then 12/28 (2026) -- the
    true-up YEAR the printed field anchors to. parse_bills.
    SUMMARY_STATEMENTS_ELEC (Aug 2025 - Jul 2026) straddles TWO of these:
    of its 13 periods the first 7 end on or before 12/26/2025 and print that
    date (6/27-7/28, 7/29-8/26, 8/27-9/25, 9/26-9/30, 10/1-10/27,
    10/28-11/25, 11/26-12/26), and the last 6 print 12/28/2026. This
    test proves group_periods_by_true_up_year() actually separates them
    (rather than, say, collapsing everything into one group by accident),
    and that exactly one true-up year in this corpus is a COMPLETE cycle:
    12/26/2025, running contiguously from the day after the 12/26/2024
    settlement (2024-12-27) through a period ending exactly on 12/26/2025,
    365 days -- the year SUMMARY_STATEMENTS_ELEC's own window does NOT
    fully contain (it starts mid-way through that year, at 2025-08-01)."""
    _require_corpus()
    result = irr.build()
    mb = result["minimum_bill_provision"]
    tuy = {g["true_up_date"]: g for g in mb["true_up_years"]}
    assert set(tuy) == {"2024-12-26", "2025-12-26", "2026-12-28"}, sorted(tuy)
    assert tuy["2024-12-26"]["complete_true_up_cycle"] is False, \
        "2024-12-26's group starts mid-corpus (statements begin 2024-06-27), " \
        "not the day after a prior true-up date -- must not read as complete"
    assert tuy["2025-12-26"]["complete_true_up_cycle"] is True
    assert tuy["2025-12-26"]["total_days"] == 365
    assert tuy["2025-12-26"]["coverage_start"] == "2024-12-27"
    assert tuy["2025-12-26"]["coverage_end"] == "2025-12-26"
    assert tuy["2026-12-28"]["complete_true_up_cycle"] is False, \
        "2026-12-28 has not been reached yet in this corpus -- still accruing"
    # The fixed SUMMARY_STATEMENTS_ELEC audit straddles the two most
    # recent groups -- neither is wholly inside it nor wholly outside it.
    window = set(irr.SUMMARY_STATEMENTS_ELEC)
    straddled = [tud for tud, g in tuy.items()
                if set(g["statements"]) & window and set(g["statements"]) - window]
    assert "2025-12-26" in straddled, \
        "expected SUMMARY_STATEMENTS_ELEC to only partially cover the complete " \
        "true-up year -- if it fully contained it, the bug this fix targets " \
        "would not actually be observable on this corpus"
    # How the audit's periods split between the two true-up years, counted
    # from the bill rows' own printed service-end dates (data/
    # bill_periods_electric.csv), which the true-up grouping does not read: a
    # period ending on or before 2025-12-26 accrues to that settlement.
    with irr.PERIODS_CSV.open(newline="") as fh:
        audit_ends = [dt.datetime.strptime(r["period"].split(" - ")[1].strip(), "%m/%d/%y").date()
                      for r in csv.DictReader(fh) if r["statement_date"] in window]
    first = sum(1 for end in audit_ends if end <= dt.date(2025, 12, 26))
    assert (first, len(audit_ends) - first) == (7, 6), (first, len(audit_ends) - first)
    grouped = {tud: sum(1 for r in result["periods"] if r["statement_date"] in window
                        and r["statement_date"] in g["statements"])
               for tud, g in tuy.items()}
    assert grouped == {"2024-12-26": 0, "2025-12-26": 7, "2026-12-28": 6}, grouped
    # the generator's own description of the split carries the same counts
    for fn in (irr.group_periods_by_true_up_year, irr.build_minimum_bill_provision):
        doc_text = " ".join(fn.__doc__.split())
        assert "first 7" in doc_text and "last 6" in doc_text and "first 6" not in doc_text, fn.__name__
    return (f"true-up years found: {sorted(tuy)}; 2025-12-26 is the one COMPLETE "
           f"cycle ({tuy['2025-12-26']['total_days']} days, "
           f"{tuy['2025-12-26']['period_count']} periods), straddled (not "
           "contained) by the SUMMARY_STATEMENTS_ELEC fixed bill audit")


@case
def case_true_up_year_annual_sum_differs_from_naive_window_sum():
    """Finding 2's actual consequence, on the real corpus: the per-true-up-
    year annual sum (12124 kWh, the complete 2025-12-26 cycle) must differ
    from the naive sum over parse_bills.SUMMARY_STATEMENTS_ELEC's fixed
    audit (13102 kWh, mixing 6 periods of true-up year 2025-12-26 with 6
    of the still-accruing 2026-12-28) -- proving the fix is not a no-op
    that happens to reproduce the old (wrong) window-based figure."""
    _require_corpus()
    result = irr.build()
    mb = result["minimum_bill_provision"]
    window_rows = mb["monthly_net_position_window"]
    naive_window_sum = round(sum(p["net_kwh"] for p in window_rows), 2)
    true_up_sum = mb["annual_net_kwh_sum"]
    assert not _close(true_up_sum, naive_window_sum, eps=1.0), \
        (true_up_sum, naive_window_sum)
    return (f"true-up-year annual sum {true_up_sum} kWh differs from the naive "
           f"SUMMARY_STATEMENTS_ELEC window sum {naive_window_sum} kWh -- the fix "
           "changes the actual number, not just its label")


@case
def case_two_complete_true_up_cycles_are_both_reported():
    """Finding 2 (issue #7 SECOND adversarial review). Today's real corpus
    has exactly one complete true-up cycle, so the retired
    'chosen_years[0] if len(chosen_years) == 1 else None' collapse happened
    to work -- but the moment a SECOND complete cycle appears (a near-future
    certainty, not a hypothetical, as this repo's own bills accumulate),
    that collapse would null out annual_trigger_true_up_date/
    annual_net_kwh_sum/annual_net_generator even though
    provision_triggered_in_this_data (aggregated via any() over the full
    chosen-years list) would still report a real answer.

    Constructs a SYNTHETIC two-complete-cycle scenario directly (no PDF, no
    private archive needed -- group_periods_by_true_up_year() and
    _select_true_up_years() are both pure functions over plain dicts) and
    proves: both years are reported in full (nothing collapsed to a single
    nullable slot), neither year's detail is null, and
    most_recent_true_up_year correctly picks the LATER of the two."""
    rows = [
        # Older complete cycle: single period spanning all of synthetic
        # year 2097 (365 days, not a leap year), ending exactly on its own
        # true-up date -- net importer (positive net_kwh), not a net
        # generator.
        {"statement_date": "2097-12-31", "period": "1/1/97 - 12/31/97",
         "days": 365, "net_kwh": 500.0},
        # More recent complete cycle: single period spanning all of
        # synthetic year 2098 (also 365 days), ending on ITS OWN true-up
        # date -- net generator (negative net_kwh sum).
        {"statement_date": "2098-12-31", "period": "1/1/98 - 12/31/98",
         "days": 365, "net_kwh": -300.0},
    ]
    true_up_date_by_stmt = {
        "2097-12-31": dt.date(2097, 12, 31),
        "2098-12-31": dt.date(2098, 12, 31),
    }
    true_up_years = irr.group_periods_by_true_up_year(rows, true_up_date_by_stmt)
    assert len(true_up_years) == 2, true_up_years
    assert all(g["complete_true_up_cycle"] for g in true_up_years), \
        f"expected both synthetic years to be complete cycles: {true_up_years}"

    (basis, chosen_years, limitation, most_recent) = irr._select_true_up_years(true_up_years)
    assert basis == "complete_true_up_cycle", basis
    assert limitation is None, limitation

    # THE property this finding is about: BOTH years must come back, full
    # detail, nothing nulled just because there are two of them.
    assert len(chosen_years) == 2, \
        f"expected both complete cycles to be chosen, not collapsed: {chosen_years}"
    by_date = {g["true_up_date"]: g for g in chosen_years}
    assert set(by_date) == {"2097-12-31", "2098-12-31"}, sorted(by_date)
    for tud, g in by_date.items():
        assert g["annual_net_kwh_sum"] is not None, \
            f"{tud}: annual_net_kwh_sum spuriously null"
        assert g["annual_net_generator"] is not None, \
            f"{tud}: annual_net_generator spuriously null"
    assert _close(by_date["2097-12-31"]["annual_net_kwh_sum"], 500.0)
    assert by_date["2097-12-31"]["annual_net_generator"] is False
    assert _close(by_date["2098-12-31"]["annual_net_kwh_sum"], -300.0)
    assert by_date["2098-12-31"]["annual_net_generator"] is True

    # most_recent_true_up_year must be populated (not None just because
    # there are two chosen years) and must be the LATER of the two.
    assert most_recent is not None, \
        "most_recent_true_up_year came back None despite two chosen years"
    assert most_recent["true_up_date"] == "2098-12-31", most_recent
    assert most_recent["annual_net_generator"] is True

    # The aggregate trigger (mirroring what build_minimum_bill_provision()
    # itself computes) still sees the real answer from BOTH years, exactly
    # as it did before this fix -- only the singular/collapsed fields were
    # ever wrong.
    provision_triggered = any(g["annual_net_generator"] for g in chosen_years)
    assert provision_triggered is True
    return (f"two complete true-up cycles (2097-12-31 net_kwh=500, "
           f"2098-12-31 net_kwh=-300) both reported in full via "
           f"annual_trigger_years; most_recent_true_up_year picks the later "
           f"one (2098-12-31) rather than nulling out")


@case
def case_closest_available_approximation_when_no_complete_true_up_cycle_exists():
    """Finding 2 (issue #7 review, follow-up pass after six prior review
    rounds). _select_true_up_years() has three branches:
    'complete_true_up_cycle' (exercised above and by every real-corpus
    minimum-bill-provision case), 'closest_available_approximation' (zero
    complete cycles found), and 'no_true_up_date_found' (the next case).
    The middle branch had zero test coverage despite being real,
    financially-meaningful logic (the actual NEM minimum-bill trigger).

    Constructs two INCOMPLETE synthetic true-up-year groups directly, in the
    same shape group_periods_by_true_up_year() itself returns --
    _select_true_up_years() is a pure function that only reads
    complete_true_up_cycle / total_days / true_up_date off whatever dicts
    it's given, so no PDF or even group_periods_by_true_up_year() call is
    needed. Neither group is a complete cycle (one, or both, of
    contiguous / ends_on_true_up_date / a real year's total_days is false),
    so complete_years is empty and the function must fall back to the
    'closest available' branch: the group covering the MOST days, a
    non-null annual_trigger_limitation explaining why, and
    most_recent_true_up_year still populated (never null just because no
    complete cycle exists)."""
    true_up_years = [
        # A short stub slice: only 120 of a real year's days covered, and
        # does not end on its own true-up date either -- clearly
        # incomplete on both grounds.
        {"true_up_date": "2095-12-31", "statements": ["2095-08-01"],
         "period_count": 1, "total_days": 120,
         "coverage_start": "2095-08-01", "coverage_end": "2095-11-28",
         "contiguous": True, "ends_on_true_up_date": False,
         "complete_true_up_cycle": False,
         "annual_net_kwh_sum": 200.0, "annual_net_generator": False},
        # A closer, but still incomplete, slice -- 300 of a real year's
        # days -- this is the one "closest available" should pick.
        {"true_up_date": "2096-12-31", "statements": ["2096-03-01"],
         "period_count": 1, "total_days": 300,
         "coverage_start": "2096-03-01", "coverage_end": "2096-12-25",
         "contiguous": True, "ends_on_true_up_date": False,
         "complete_true_up_cycle": False,
         "annual_net_kwh_sum": -50.0, "annual_net_generator": True},
    ]
    (basis, chosen_years, limitation,
     most_recent) = irr._select_true_up_years(true_up_years)
    assert basis == "closest_available_approximation", basis
    assert limitation is not None and "closest available" in limitation, limitation
    assert len(chosen_years) == 1, \
        f"expected exactly one 'closest available' year chosen, got {chosen_years}"
    assert chosen_years[0]["true_up_date"] == "2096-12-31", chosen_years[0]
    assert chosen_years[0]["total_days"] == 300, chosen_years[0]
    assert most_recent is not None, \
        "most_recent_true_up_year came back None despite a non-empty fallback"
    assert most_recent["true_up_date"] == "2096-12-31", most_recent
    return (f"zero complete true-up cycles -> basis={basis}; closest available "
           f"is {chosen_years[0]['true_up_date']} ({chosen_years[0]['total_days']} "
           "of a real year's days covered), a non-null limitation is stated, and "
           "most_recent_true_up_year is still populated")


@case
def case_no_true_up_date_found_when_no_true_up_years_exist():
    """The third, previously-untested branch of _select_true_up_years():
    zero true-up-year groups at all -- group_periods_by_true_up_year()
    returns [] when it is given no periods (e.g. a corpus where every
    statement's printed True-Up Date field failed to parse upstream, or
    simply no periods at all). Assert the basis names this condition
    explicitly, a non-null limitation is stated, chosen_years is empty, and
    most_recent_true_up_year is None (there is nothing to pick a 'most
    recent' from) -- a sensible, non-crashing answer, not a null field that
    reads as if something went uncaught."""
    (basis, chosen_years, limitation,
     most_recent) = irr._select_true_up_years([])
    assert basis == "no_true_up_date_found", basis
    assert limitation is not None and "no true-up date" in limitation.lower(), limitation
    assert chosen_years == [], chosen_years
    assert most_recent is None, most_recent
    return (f"empty true_up_years -> basis={basis}, most_recent_true_up_year=None, "
           "a non-null limitation is stated instead of crashing or silently "
           "reporting a real-looking-but-empty answer")


# ---------------------------------------------------------------------------
# NBC-on-gross re-verification: dynamically derived, not hardcoded
# ---------------------------------------------------------------------------
@case
def case_nbc_gross_reverification_matches_the_real_statement():
    _require_corpus()
    result = irr.build()
    chk = result["nbc_gross_reverification"]
    assert chk["statement"] == "2025-10-31"
    assert chk["period"] == "9/26/25 - 9/30/25"
    assert _close(chk["printed_kwh"], 308.0)
    assert _close(chk["csv_gross_kwh"], 308.0)
    assert _close(chk["csv_net_kwh"], 224.0)
    assert chk["printed_kwh_matches_gross_kwh"] is True
    assert chk["printed_kwh_matches_net_kwh"] is False
    assert chk["confirmation"].startswith("CONFIRMED")
    return f"re-derived printed_kwh={chk['printed_kwh']} matches gross_kwh, not net_kwh"


@case
def case_nbc_gross_reverification_is_not_hardcoded():
    """Feed a FABRICATED statement text (via monkeypatching bd.statement_text)
    with a DIFFERENT wildfire kWh figure than the real corpus (999 instead of
    308) and prove build_nbc_gross_check() reports 999 -- i.e. it re-parses
    the text on every call rather than returning a constant."""
    _require_corpus()
    fake_text = (
        "Billing Period: 9/26/25 - 9/30/25 Total Days: 5\n"
        "Non-Bypassable Charges 6.57\n"
        "Wildfire Fund Charge 999 kWh x $.00595 5.95\n"
        "Total Taxes & Fees on Electric Charges $.57\n"
        "Total Electric Service $24.09\n"
        "Billing Period: 10/1/25 - 10/27/25 Total Days: 27\n"
        "Non-Bypassable Charges 13.21\n"
        "Wildfire Fund Charge 1,904 kWh x $.00595 11.33\n"
        "Total Taxes & Fees on Electric Charges $3.04\n"
        "Total Electric Service $83.71\n")

    def fake_statement_text(stmt):
        assert stmt == "2025-10-31"
        return fake_text

    real_fn = bd.statement_text
    real_cache = dict(bd._TEXT_CACHE)
    bd.statement_text = fake_statement_text
    bd._TEXT_CACHE.clear()
    try:
        fake_rows = [{"statement_date": "2025-10-31", "period": "9/26/25 - 9/30/25",
                     "gross_kwh": 308.0, "nbc_kwh": 308.0, "net_kwh": 224.0}]
        chk = irr.build_nbc_gross_check(fake_rows)
    finally:
        bd.statement_text = real_fn
        bd._TEXT_CACHE.clear()
        bd._TEXT_CACHE.update(real_cache)

    assert _close(chk["printed_kwh"], 999.0), \
        f"expected the fabricated 999 kWh to surface, got {chk['printed_kwh']} -- " \
        "this function is not re-deriving from statement text"
    assert chk["printed_kwh_matches_gross_kwh"] is False
    assert chk["confirmation"].startswith("NOT CONFIRMED")
    return "fabricated statement text changes the reported kWh -- proves this is a " \
        "live re-derivation, not a hardcoded constant"


# ---------------------------------------------------------------------------
# Fail-closed
# ---------------------------------------------------------------------------
@case
def case_missing_required_csv_field_stops_the_run():
    """A period missing current_charges, fixed_charge_total, net_kwh, or
    gross_kwh in bill_periods_electric.csv must stop load_periods() rather
    than silently treat the field as zero."""
    real_csv = irr.PERIODS_CSV.read_text()
    rows = real_csv.splitlines()
    header = rows[0].split(",")
    idx = header.index("current_charges")
    broken = rows[0] + "\n"
    first_data_row = rows[1].split(",")
    first_data_row[idx] = ""
    broken += ",".join(first_data_row) + "\n" + "\n".join(rows[2:])
    with tempfile.TemporaryDirectory() as d:
        tmp_csv = pathlib.Path(d) / "bill_periods_electric.csv"
        tmp_csv.write_text(broken)
        saved = irr.PERIODS_CSV
        irr.PERIODS_CSV = tmp_csv
        try:
            try:
                irr.load_periods()
            except SystemExit as e:
                assert "current_charges" in str(e)
            else:
                raise AssertionError("expected SystemExit on a missing current_charges")
        finally:
            irr.PERIODS_CSV = saved
    return "a period missing current_charges stops load_periods() with SystemExit"


@case
def case_missing_required_charge_line_stops_the_run():
    """charge_lines_for_period() must refuse text with no Non-Bypassable
    Charges / Wildfire Fund Charge / Total Taxes & Fees line, rather than
    returning a dict silently missing that key (which would later read as a
    zero-dollar bucket)."""
    text_missing_wildfire = ("Non-Bypassable Charges 31.43\n"
                             "Total Taxes & Fees on Electric Charges $1.34\n")
    try:
        irr.charge_lines_for_period(text_missing_wildfire, "synthetic")
    except SystemExit as e:
        assert "wildfire_fund_charge" in str(e)
    else:
        raise AssertionError("expected SystemExit on a missing wildfire_fund_charge line")
    return "text missing a required charge line stops with SystemExit, not a silent zero"


@case
def case_build_stops_on_a_period_that_fails_its_own_reconciliation():
    """Finding 2 (issue #7 adversarial review): classify_periods() computes
    netted_energy_cross_check_pass / four_bucket_arithmetic_check_pass per
    period, but nothing used to check them before build() returned -- main()
    would write whatever came back. Poison one real period's cross-check
    flag to False and prove build() (and therefore main(), which never gets
    that far) refuses, naming the failing period, and that the committed
    artifact is left untouched."""
    _require_corpus()
    real_classify_periods = irr.classify_periods
    label_holder = {}

    def poisoned(periods):
        rows = real_classify_periods(periods)
        target = dict(rows[0])
        target["netted_energy_cross_check_pass"] = False
        target["netted_energy_cross_check_diff_usd"] = 999.99
        rows[0] = target
        label_holder["label"] = f"{target['statement_date']}/{target['period']}"
        return rows

    irr.classify_periods = poisoned
    before = irr.OUT.read_bytes() if irr.OUT.exists() else None
    try:
        try:
            irr.main()
        except SystemExit as e:
            assert label_holder["label"] in str(e), str(e)
        else:
            raise AssertionError("expected SystemExit on a failed reconciliation")
    finally:
        irr.classify_periods = real_classify_periods
    after = irr.OUT.read_bytes() if irr.OUT.exists() else None
    assert after == before, "the artifact changed despite build() raising"
    return (f"a poisoned netted_energy_cross_check_pass=False on "
           f"{label_holder['label']} stops main() with SystemExit naming that "
           "period, and the committed artifact is untouched")


@case
def case_build_stops_on_a_period_that_fails_the_four_bucket_arithmetic_check():
    """Same guard, the other flag: four_bucket_arithmetic_check_pass=False
    must also stop the run, not just netted_energy_cross_check_pass. (This
    field is a tautological arithmetic check, not independent verification
    -- see its own comment in classify_periods() -- but _assert_periods_
    reconcile() still gates on it as a coding-error guard, so a poisoned
    value here must still stop the run.)"""
    _require_corpus()
    real_classify_periods = irr.classify_periods
    label_holder = {}

    def poisoned(periods):
        rows = real_classify_periods(periods)
        target = dict(rows[-1])
        target["four_bucket_arithmetic_check_pass"] = False
        target["four_bucket_arithmetic_diff_usd"] = -12.34
        rows[-1] = target
        label_holder["label"] = f"{target['statement_date']}/{target['period']}"
        return rows

    irr.classify_periods = poisoned
    before = irr.OUT.read_bytes() if irr.OUT.exists() else None
    try:
        try:
            irr.main()
        except SystemExit as e:
            assert label_holder["label"] in str(e), str(e)
        else:
            raise AssertionError("expected SystemExit on a failed four-bucket arithmetic check")
    finally:
        irr.classify_periods = real_classify_periods
    after = irr.OUT.read_bytes() if irr.OUT.exists() else None
    assert after == before, "the artifact changed despite build() raising"
    return (f"a poisoned four_bucket_arithmetic_check_pass=False on "
           f"{label_holder['label']} stops main() with SystemExit naming that period")


@case
def case_build_stops_on_a_cca_period_with_a_generation_credit_mismatch():
    """Finding 1 (issue #7 SECOND adversarial review). independent_netted_
    energy()'s docstring calls the CCA generation-charge / generation-credit
    pair "nets to zero by construction," and generation_credit_cancel_usd was
    computed and stored per period specifically to prove that -- but nothing
    ever CHECKED it before build() returned, the same "computed a check,
    never asked it anything" gap the FIRST adversarial review already fixed
    for netted_energy_cross_check_pass and four_bucket_arithmetic_check_pass.
    If the generation-credit regex ever silently stopped matching a real
    credit line (a bill template change, a corrupted PDF, a future statement
    with different wording), gen_credit would fall back to a 0.0 default,
    cancel would come out nonzero, and -- before this fix -- nothing would
    catch it.

    Poison one real CCA period's generation_credit_cancel_pass/_usd (same
    technique as
    case_build_stops_on_a_period_that_fails_the_four_bucket_arithmetic_check)
    and prove build()/main() now refuses, naming both the period and
    the cancellation residual, with the committed artifact left untouched."""
    _require_corpus()
    real_classify_periods = irr.classify_periods
    label_holder = {}

    def poisoned(periods):
        rows = real_classify_periods(periods)
        cca_idx = next(i for i, r in enumerate(rows) if r["generation_provider"] == "CCA")
        target = dict(rows[cca_idx])
        target["generation_credit_cancel_usd"] = 12.34
        target["generation_credit_cancel_pass"] = False
        rows[cca_idx] = target
        label_holder["label"] = f"{target['statement_date']}/{target['period']}"
        return rows

    irr.classify_periods = poisoned
    before = irr.OUT.read_bytes() if irr.OUT.exists() else None
    try:
        try:
            irr.main()
        except SystemExit as e:
            msg = str(e)
            assert label_holder["label"] in msg, msg
            assert "12.34" in msg, msg
        else:
            raise AssertionError(
                "expected SystemExit on a failed generation-credit cancellation")
    finally:
        irr.classify_periods = real_classify_periods
    after = irr.OUT.read_bytes() if irr.OUT.exists() else None
    assert after == before, "the artifact changed despite build() raising"
    return (f"a poisoned generation_credit_cancel_pass=False (residual $12.34) on "
           f"{label_holder['label']} stops main() with SystemExit naming both the "
           "period and the residual, and the committed artifact is untouched")


@case
def case_build_stops_on_an_unconfirmed_nbc_gross_check():
    """If build_nbc_gross_check()
    ever comes back NOT CONFIRMED, build()/main() must refuse rather than
    publish an artifact whose NBC-on-gross proof did not check out."""
    _require_corpus()
    real_nbc_check = irr.build_nbc_gross_check

    def poisoned(rows):
        chk = dict(real_nbc_check(rows))
        chk["confirmation"] = "NOT CONFIRMED -- synthetic test poison"
        return chk

    irr.build_nbc_gross_check = poisoned
    before = irr.OUT.read_bytes() if irr.OUT.exists() else None
    try:
        try:
            irr.main()
        except SystemExit as e:
            assert "NOT CONFIRMED" in str(e) or "did not confirm" in str(e).lower()
        else:
            raise AssertionError("expected SystemExit on an unconfirmed NBC-gross check")
    finally:
        irr.build_nbc_gross_check = real_nbc_check
    after = irr.OUT.read_bytes() if irr.OUT.exists() else None
    assert after == before, "the artifact changed despite the unconfirmed NBC-gross check"
    return "a NOT-CONFIRMED nbc_gross_reverification stops main() with SystemExit " \
        "before anything is written"


# ---------------------------------------------------------------------------
# Reproducibility
# ---------------------------------------------------------------------------
@case
def case_artifact_regenerates_byte_identically():
    """Always regenerate first, rather than trusting whatever bytes happen to
    already be on disk -- a stale committed artifact from before the last
    code edit would otherwise be compared against a fresh run and fail for
    the wrong reason."""
    _require_corpus()
    path = irr.OUT
    irr.main()
    before = path.read_bytes()
    irr.main()
    after = path.read_bytes()
    assert after == before, "data/irreducible_bill.json is not reproducible"
    irr.main()
    assert path.read_bytes() == before, "second regeneration diverged"
    return "data/irreducible_bill.json regenerates byte-identically across two runs"


@case
def case_artifact_has_no_pii():
    """The artifact legitimately DESCRIBES its own privacy policy using the
    words "account"/"meter" (the provenance.no_pii field), so this checks for
    the SHAPES those leaks actually take -- a 9+ digit run (account/meter/RIN-
    style numbers) and the RIN's own literal prefix -- not the English words
    that describe avoiding them."""
    _require_corpus()
    if not irr.OUT.exists():
        irr.main()
    text = irr.OUT.read_text()
    long_digit_runs = re.findall(r"\b\d{9,}\b", text)
    assert not long_digit_runs, f"found account/meter-shaped digit run(s): {long_digit_runs}"
    assert "USCA-SD" not in text, "found a RIN-shaped token"
    # A 4+4-digit pair separated by whitespace is the account-number print shape
    # ("NNNN NNNN"); checked by shape only -- the real value must never appear
    # literally in this committed test file.
    assert not re.search(r"\b\d{4}\s\d{4}\b", text), "found an account-number-shaped token"
    return "no account/meter/RIN-shaped digit run in the committed artifact"


# ---------------------------------------------------------------------------
# Which EV applicability was the package artifact built under? (issue #247)
# A flag match: a different household with the same flag passes it.
#
# build_package_floor_fractions() divides a numerator this run built
# (compute_package_gross_imports(), which follows the intake flag through
# battery_dispatch_policies.free_fix_shift() and records the scenario it ran
# as free_fix_scenario) by a denominator read from data/package_results.json
# (packages[*].projected_bill_current_rates_yr, an artifact that states its
# own household as packages.LOW.free_fix_scenario). The intake flag is the
# authority; both sides must agree with it, in both directions, or the run
# refuses before any figure is assembled.
# ---------------------------------------------------------------------------
def _floor_fractions_under(has_ev, numerator, artifact, drop_key=False):
    floor = {"historical_gross_kwh_window": 20000.0}
    low = {"projected_bill_current_rates_yr": 3000.0, "free_fix_scenario": artifact}
    if drop_key:
        del low["free_fix_scenario"]
    packages_json = {"packages": {
        "LOW": low,
        "MID": {"projected_bill_current_rates_yr": 1400.0},
        "HIGH": {"projected_bill_current_rates_yr": 1200.0},
    }}
    gross = {
        "baseline_gross_kwh": 20000.0, "baseline_nbc_kwh": 20000.0, "annual_days": 365,
        "free_fix_scenario": numerator,
        "LOW": {"gross_kwh": 20000.0, "nbc_kwh": 20000.0},
        "MID": {"gross_kwh": 19000.0, "nbc_kwh": 19000.0, "kwh_served": 100.0},
        "HIGH": {"gross_kwh": 21000.0, "nbc_kwh": 21000.0, "kwh_served": 100.0},
    }

    class _FakePackageJson:
        """Stands in for the pathlib.Path PACKAGE_JSON: read_text() serves the
        fixture and str() names it, the way the refusal message names a path."""
        def read_text(self):
            return json.dumps(packages_json)

        def __str__(self):
            return "data/package_results.json"

    real = irr.PACKAGE_JSON
    irr.PACKAGE_JSON = _FakePackageJson()
    try:
        return "ok", _with_ev_flag(
            has_ev, lambda: irr.build_package_floor_fractions(floor, gross))
    except SystemExit as exc:
        return "refused", str(exc)
    finally:
        irr.PACKAGE_JSON = real


def _assert_package_refusal(msg):
    assert "EV APPLICABILITY MISMATCH" in msg, msg
    assert "package_results.json" in msg, f"the refusal does not name the artifact: {msg}"
    assert "household.has_ev" in msg, f"the refusal does not name the flag: {msg}"
    assert "package_results.py" in msg, f"the refusal does not name the remedy: {msg}"


@case
def case_package_floor_refuses_an_ev_artifact_on_a_no_ev_household():
    """household.has_ev false, numerator built as scenario c, artifact from an
    EV household (scenario a): the denominator is another household's bill."""
    outcome, msg = _floor_fractions_under(False, numerator="c", artifact="a")
    assert outcome == "refused", f"another household's denominator was accepted: {msg}"
    _assert_package_refusal(msg)
    assert "NO EV" in msg, msg
    return "no-EV intake + EV package artifact is refused, naming artifact, flag and remedy"


@case
def case_package_floor_refuses_a_no_ev_artifact_on_an_ev_household():
    """The mirror. A one-directional guard passes this; it must not."""
    outcome, msg = _floor_fractions_under(True, numerator="a", artifact="c")
    assert outcome == "refused", f"a no-EV household's denominator was accepted: {msg}"
    _assert_package_refusal(msg)
    assert "HAS an EV" in msg, msg
    return "EV intake + no-EV package artifact is refused, naming artifact, flag and remedy"


@case
def case_package_floor_accepts_a_matching_household_both_ways():
    """Positive control: a build that refuses everything passes the two cases
    above. Matching households must compute the fractions, both ways."""
    for has_ev, scen in ((True, "a"), (False, "c")):
        outcome, pf = _floor_fractions_under(has_ev, numerator=scen, artifact=scen)
        assert outcome == "ok", (has_ev, scen, pf)
        assert pf["LOW"]["non_bypassable_usd"] == round(20000.0 * irr.R.NBC, 2), pf
    return "EV+EV and no-EV+no-EV both compute the package fractions"


@case
def case_package_floor_refuses_a_numerator_built_under_the_other_flag():
    """The numerator is this run's own product, but it is checked against the
    flag too: a numerator that ran the other household's free fix must not be
    divided by anything."""
    outcome, msg = _floor_fractions_under(True, numerator="c", artifact="a")
    assert outcome == "refused", f"a numerator from the other free fix was accepted: {msg}"
    assert "free_fix_scenario" in msg and "household.has_ev" in msg, msg
    return "a scenario-c numerator on an EV intake is refused before any division"


@case
def case_package_floor_refuses_an_artifact_that_does_not_state_its_household():
    """A package artifact with no packages.LOW.free_fix_scenario predates the
    shape that states its household. Silence is not agreement."""
    outcome, msg = _floor_fractions_under(True, numerator="a", artifact=None, drop_key=True)
    assert outcome == "refused", f"an artifact with no applicability was accepted: {msg}"
    assert "free_fix_scenario" in msg and "package_results.json" in msg, msg
    assert "package_results.py" in msg, msg
    return "an artifact without packages.LOW.free_fix_scenario is refused, naming the remedy"


@case
def case_a_refused_package_floor_writes_nothing():
    """On the real corpus: force household.has_ev false so this run's numerator
    is scenario c while the committed package artifact is scenario a. main()
    must refuse and leave data/irreducible_bill.json byte-for-byte as it was."""
    _require_corpus()
    import hashlib
    out = irr.OUT
    before = hashlib.sha256(out.read_bytes()).hexdigest()
    tmps_before = set(out.parent.glob("*.tmp"))
    try:
        _with_ev_flag(False, irr.main)
    except SystemExit as exc:
        _assert_package_refusal(str(exc))
    else:
        raise AssertionError("main() ran to completion on a mismatched household")
    after = hashlib.sha256(out.read_bytes()).hexdigest()
    assert after == before, "a refused run changed data/irreducible_bill.json"
    assert set(out.parent.glob("*.tmp")) == tmps_before, "a refused run left a temp file"
    return "a refused run leaves data/irreducible_bill.json unchanged (sha256 equal), no temp file"


@case
def case_package_nbc_uses_separate_positive_interval_quantity():
    floor = {'historical_gross_kwh_window': 20000.}
    gross = {'baseline_gross_kwh': 20000., 'baseline_nbc_kwh': 19000.,
             'annual_days': 365, 'free_fix_scenario': 'a',
             'LOW': {'gross_kwh': 20000., 'nbc_kwh': 18000.},
             'MID': {'gross_kwh': 20000., 'nbc_kwh': 17000.},
             'HIGH': {'gross_kwh': 20000., 'nbc_kwh': 16000.}}
    old = irr._load_packages_doc
    irr._load_packages_doc = lambda g: {'packages': {k: {'projected_bill_current_rates_yr': 2000.}
                                                  for k in ('LOW', 'MID', 'HIGH')}}
    try:
        out = irr.build_package_floor_fractions(floor, gross)
    finally:
        irr._load_packages_doc = old
    assert out['LOW']['non_bypassable_usd'] == 378.
    assert out['MID']['non_bypassable_usd'] == 357.
    assert out['HIGH']['non_bypassable_usd'] == 336.
    assert all(row['gross_import_kwh'] == 20000. for row in out.values())
    return 'NBC changes independently of conserved gross-import totals'


@case
def case_package_denominator_is_labeled_a_balance_before_settlement():
    """The package totals and the baseline total that the fractions divide by
    are modeled signed annual balances before settlement. No string may call
    one a projected, modeled, annual or monthly bill, and the actual billed
    total stays labeled actual. The label must agree with the label that
    data/package_results.json carries for the same quantity."""
    import re as _re
    texts = {"QUANTITY_LABEL": irr.QUANTITY_LABEL, "CAVEAT": irr.CAVEAT_TEMPLATE}
    if irr.OUT.exists():
        doc = json.loads(irr.OUT.read_text())
        assert doc["quantity_label"] == irr.QUANTITY_LABEL, (
            "committed quantity_label differs from the generator's")
        texts["artifact caveat"] = doc["caveat"]
        texts["artifact baseline method"] = doc["baseline_floor"]["method"]
        for name, row in doc["package_floor_fractions"].items():
            for key, value in row.items():
                if isinstance(value, str):
                    texts[f"artifact {name}.{key}"] = value
    label = " ".join(irr.QUANTITY_LABEL.split())
    for phrase in ("modeled signed annual balance before settlement",
                   "not a payable bill",
                   "settled amount is not determined",
                   "total_current_charges_usd is ACTUAL"):
        assert phrase in label, f"quantity_label: missing {phrase!r}"
    pkg = json.loads(irr.PACKAGE_JSON.read_text())
    assert "modeled signed annual balance before settlement" in pkg["quantity_label"], (
        "data/package_results.json no longer labels the quantity this way")
    # A bill label on the modeled quantity. Key names that readers depend on
    # (projected_bill_current_rates_yr, *_fraction_of_projected_bill) are
    # identifiers, so the pattern matches words, not identifiers.
    bill_label = _re.compile(
        r"(?<![\w_])(?:projected|modeled|monthly)\s+(?:annual\s+)?bills?(?![\w_])",
        _re.I)
    for where, text in texts.items():
        flat = " ".join(text.split())
        flat = flat.replace("not a payable bill, a projected bill or a monthly bill", "")
        hit = bill_label.search(flat)
        assert not hit, f"{where}: {hit.group(0)!r} labels a modeled balance as a bill"
    for bad in ("a fully CURRENT-rate projected bill", "the modeled bill",
                "a projected annual bill", "its monthly bill"):
        assert bill_label.search(bad), f"guard misses {bad!r}"
    assert not bill_label.search("projected_bill_current_rates_yr")
    return f"{len(texts)} strings label the denominator as a balance before settlement"


@case
def case_caveat_names_the_fixed_audits_own_service_dates():
    """The caveat describes twelve_month_floor's window by the service dates of
    the periods that the floor sums, and never as the latest statements.

    Expected dates are derived here, separately from the generator: the first
    start and last end among the printed period labels on the
    SUMMARY_STATEMENTS_ELEC statements in data/bill_periods_electric.csv. The
    committed caveat must carry exactly those, and they must equal the audit
    window that data/reprice_by_vintage.json and data/behavior_rebuild.json
    record for the same 13 periods. A synthetic audit with other dates must
    produce those dates, and an audit whose periods leave a gap must stop."""
    window = set(irr.SUMMARY_STATEMENTS_ELEC)
    with irr.PERIODS_CSV.open(newline="") as fh:
        labels = [r["period"] for r in csv.DictReader(fh)
                  if r["statement_date"] in window]
    bounds = [tuple(dt.datetime.strptime(x.strip(), "%m/%d/%y").date()
                    for x in label.split(" - ")) for label in labels]
    start, end = min(a for a, _ in bounds), max(b for _, b in bounds)
    assert sum((b - a).days + 1 for a, b in bounds) == (end - start).days + 1, (
        "the audit's periods do not tile its first-to-last date range")
    assert irr.audit_service_window(irr.load_periods()) == (start, end)
    needle = (f"the fixed bill audit's 12 months of statements, service "
              f"{start.isoformat()} through {end.isoformat()}:")
    doc = json.loads(irr.OUT.read_text())
    generated = irr.caveat_text(start, end, doc["twelve_month_floor"])
    assert needle in generated, generated
    assert "{" not in generated and "}" not in generated, "unfilled placeholder"
    stale = re.compile(r"most recent|latest|last 12|past year", re.I)
    assert not stale.search(generated), stale.search(generated).group(0)
    assert doc["caveat"] == generated, "committed caveat differs from the generator's"
    floor = doc["twelve_month_floor"]
    assert floor["window_period_count"] == len(bounds), floor["window_period_count"]
    assert floor["window_statements"] == sorted(window)
    # the same audit, as two other artifacts record it
    reprice = json.loads((ROOT / "data" / "reprice_by_vintage.json").read_text())
    assert reprice["meta"]["bill_window"] == [start.isoformat(), end.isoformat()], (
        reprice["meta"]["bill_window"])
    assert round(reprice["actual_total_sum"], 2) == floor["total_current_charges_usd"]
    billed = json.loads((ROOT / "data" / "behavior_rebuild.json").read_text())[
        "baseline"]["actual_billed_window"]
    assert (billed["start"], billed["end"]) == (start.isoformat(), end.isoformat()), billed

    # synthetic audits: invented statements and dates
    real_window = irr.SUMMARY_STATEMENTS_ELEC
    rows = [{"statement_date": "2099-01-31", "period": "12/30/98 - 1/28/99"},
            {"statement_date": "2099-02-28", "period": "1/29/99 - 2/26/99"},
            {"statement_date": "2099-03-31", "period": "2/27/99 - 3/29/99"}]
    try:
        irr.SUMMARY_STATEMENTS_ELEC = ["2099-01-31", "2099-02-28"]
        got = irr.audit_service_window(rows)
        assert got == (dt.date(2098, 12, 30), dt.date(2099, 2, 26)), got
        text = irr.caveat_text(*got, {
            "strictly_irreducible_monthly_service_fee_usd": 1234.5,
            "periods_on_monthly_service_fee": ["a"],
            "strictly_irreducible_base_services_charge_usd": 67.89,
            "periods_on_base_services_charge": ["b", "c"]})
        assert ("$1,234.50 of the flat Monthly Service Fee in 1 periods plus $67.89 "
                "of the per-day Base Services Charge") in text, text
        assert "service 2098-12-30 through 2099-02-26:" in text, text
        assert start.isoformat() not in text and end.isoformat() not in text
        irr.SUMMARY_STATEMENTS_ELEC = ["2099-01-31", "2099-03-31"]
        try:
            irr.audit_service_window(rows)
        except SystemExit as exc:
            assert "not contiguous" in str(exc), exc
        else:
            raise AssertionError("an audit with a 29-day gap was given a date range")
        irr.SUMMARY_STATEMENTS_ELEC = ["2098-06-30"]
        try:
            irr.audit_service_window(rows)
        except SystemExit as exc:
            assert "window is empty" in str(exc), exc
        else:
            raise AssertionError("an audit with no periods was given a date range")
    finally:
        irr.SUMMARY_STATEMENTS_ELEC = real_window
    return (f"caveat carries the audit's own service dates, {start} through {end} "
            f"({len(bounds)} periods), and never calls the audit the latest statements")


@case
def case_caveat_ties_the_nbc_dollars_to_interval_net_not_gross_imports():
    """The caveat says a purchase moves non_bypassable_usd. The quantity that
    moves it is the positive physical interval net NBC is priced on, not gross
    imports, and the caveat's own earlier sentence says so. The published rows
    (committed artifact):

                 nbc_positive_interval_kwh   non_bypassable_usd
      baseline          23,245.385                 488.15
      LOW               23,178.16                  486.74
      MID               23,053.205987              484.12
      HIGH              23,126.768955              485.66

    MID and HIGH sit below both LOW and the baseline on each column, which is
    what the sentence states. The sentence must name that quantity and must
    not derive the NBC dollars from gross imports."""
    doc = json.loads(irr.OUT.read_text())
    pk, base = doc["package_floor_fractions"], doc["baseline_floor"]
    for column in ("nbc_positive_interval_kwh", "non_bypassable_usd"):
        for package in ("MID", "HIGH"):
            for reference, row in (("LOW", pk["LOW"]), ("baseline", base)):
                assert pk[package][column] < row[column], (column, package, reference)
    caveat = doc["caveat"]
    assert caveat == irr.caveat_text(
        *[dt.date.fromisoformat(v) for v in re.search(
            r"service (\d{4}-\d\d-\d\d) through (\d{4}-\d\d-\d\d)", caveat).groups()],
        doc["twelve_month_floor"]), "committed caveat differs from the generator's"
    wanted = ("on this corpus MID and HIGH's own modeled positive physical interval net "
              "(nbc_positive_interval_kwh, the kWh that non_bypassable_usd prices) comes out "
              "LOWER than LOW's and the baseline's, and their non_bypassable_usd is lower "
              "with it: a purchase moves this component. gross_import_kwh is published "
              "beside it and is not the quantity NBC is priced on.")
    assert wanted in caveat, caveat[caveat.find("on this corpus"):][:500]
    for loose in ("gross imports (and therefore", "and therefore their non_bypassable_usd",
                  "proving a purchase"):
        assert loose not in caveat, loose
    return ("MID and HIGH sit below LOW and the baseline on nbc_positive_interval_kwh and on "
            "non_bypassable_usd; the caveat names interval net, not gross imports, as the basis")


@case
def case_audit_floor_names_both_fixed_charges_and_is_never_called_rolling():
    """The audit floor is the fixed charges actually billed: the flat Monthly
    Service Fee on some periods and the per-day Base Services Charge on the
    rest. The artifact publishes each component and the caveat states both.

    Expected amounts are derived here from data/bill_periods_electric.csv's
    monthly_service_fee and base_services_charge columns, which the generator's
    floor does not read (it sums fixed_charge_usd by fixed_charge_kind). The
    audit is a pinned statement list, so no string in the artifact may call it
    rolling, and the caveat must not give the per-day charge alone as the
    audit floor."""
    window = set(irr.SUMMARY_STATEMENTS_ELEC)
    with irr.PERIODS_CSV.open(newline="") as fh:
        rows = [r for r in csv.DictReader(fh) if r["statement_date"] in window]
    fee_rows = [r for r in rows if r["monthly_service_fee"].strip()]
    bsc_rows = [r for r in rows if r["base_services_charge"].strip()]
    assert fee_rows and bsc_rows, "this audit no longer holds both fixed charges"
    assert len(fee_rows) + len(bsc_rows) == len(rows) and not any(
        r["monthly_service_fee"].strip() and r["base_services_charge"].strip()
        for r in rows), "a period carries both fixed charges or neither"
    fee = round(sum(float(r["monthly_service_fee"]) for r in fee_rows), 2)
    bsc = round(sum(float(r["base_services_charge"]) for r in bsc_rows), 2)
    total = round(sum(float(r["fixed_charge_total"]) for r in rows), 2)
    assert round(fee + bsc, 2) == total, (fee, bsc, total)
    # every Monthly Service Fee period ends before every Base Services period
    ends = lambda rs: [dt.datetime.strptime(r["period"].split(" - ")[1].strip(),
                                            "%m/%d/%y").date() for r in rs]
    assert max(ends(fee_rows)) < min(ends(bsc_rows))

    doc = json.loads(irr.OUT.read_text())
    floor = doc["twelve_month_floor"]
    assert floor["strictly_irreducible_monthly_service_fee_usd"] == fee, (
        floor["strictly_irreducible_monthly_service_fee_usd"], fee)
    assert floor["strictly_irreducible_base_services_charge_usd"] == bsc, (
        floor["strictly_irreducible_base_services_charge_usd"], bsc)
    assert floor["strictly_irreducible_usd"] == total, (floor["strictly_irreducible_usd"], total)
    assert len(floor["periods_on_monthly_service_fee"]) == len(fee_rows)
    assert len(floor["periods_on_base_services_charge"]) == len(bsc_rows)
    sentence = (f"In twelve_month_floor it is the fixed charges actually billed over the "
                f"fixed bill audit: ${fee:,.2f} of the flat Monthly Service Fee in "
                f"{len(fee_rows)} periods plus ${bsc:,.2f} of the per-day Base Services "
                f"Charge, which replaced that fee, in {len(bsc_rows)} periods.")
    assert sentence in doc["caveat"], doc["caveat"][:900]
    assert "the per-day fixed charge, billed no matter" not in doc["caveat"]

    def leaves(node, path=""):
        if isinstance(node, dict):
            for key, value in node.items():
                assert "rolling" not in key.lower(), f"{path}/{key}"
                yield from leaves(value, f"{path}/{key}")
        elif isinstance(node, list):
            for i, value in enumerate(node):
                yield from leaves(value, f"{path}/{i}")
        elif isinstance(node, str):
            yield path, node
    strings = list(leaves(doc))
    for path, text in strings + [("CAVEAT_TEMPLATE", irr.CAVEAT_TEMPLATE)]:
        assert "rolling" not in text.lower(), f"{path} calls a window rolling"
    assert doc["caveat"].count("fixed bill audit") >= 4, doc["caveat"].count("fixed bill audit")

    # a floor whose components do not add up to its total stops the run
    synthetic = [dict(r) for r in doc["periods"] if r["statement_date"] in window]
    rebuilt = irr.build_floor(synthetic)
    assert (rebuilt["strictly_irreducible_monthly_service_fee_usd"],
            rebuilt["strictly_irreducible_base_services_charge_usd"]) == (fee, bsc), rebuilt
    synthetic[0]["fixed_charge_kind"] = "another_charge"
    try:
        irr.build_floor(synthetic)
    except SystemExit as exc:
        assert "does not split into" in str(exc), exc
    else:
        raise AssertionError("a fixed charge of a third kind was summed into the floor")
    return (f"audit floor ${total:,.2f} = ${fee:,.2f} Monthly Service Fee ({len(fee_rows)} "
            f"periods) + ${bsc:,.2f} Base Services Charge ({len(bsc_rows)} periods), "
            f"derived from the bill CSV; {len(strings)} artifact strings, none says rolling")


@case
def case_artifact_strings_carry_no_process_narrative():
    """Every key and string in data/irreducible_bill.json states a current fact. None refers
    to an issue, a pull request, a review, an acceptance criterion, an earlier
    version of the work, or a named LLM tool."""
    import csv as _csv
    import json as _json
    import re as _re
    from pathlib import Path as _Path
    here = _Path(__file__).resolve().parent
    path = next((p / "data" / "irreducible_bill.json" for p in (here, *here.parents)
                 if (p / "data" / "irreducible_bill.json").exists()), None)
    assert path is not None, "data/irreducible_bill.json not found above this test file"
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
