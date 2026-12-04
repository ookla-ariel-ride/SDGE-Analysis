#!/usr/bin/env python3
"""Tie the report's chart arrays to the committed artifacts.

index.html hard-codes its chart series in a `const D = {...}` block rather than
fetching them, which is right for a single self-contained file but means the
numbers can drift from the artifacts that justify them. They did: after the
2026-07-27 interval correction the periods chart carried corrected kWh beside
pre-correction dollars, and nothing failed.

These cases fail instead. They need no private data, only the two committed files.

Run from the repo root:  ./.venv/bin/python analysis/test_report_consistency.py
"""
import calendar
import csv
import datetime as dt
import hashlib
import html as htmlmod
import json
import pathlib
import re
import sys
import textwrap

import suite_runner

ROOT = pathlib.Path(__file__).resolve().parent.parent

HTML = (ROOT / "index.html").read_text()
RD = json.loads((ROOT / "data" / "report_data.json").read_text())
BEHAVIOR = json.loads((ROOT / "data" / "behavior_rebuild.json").read_text())
DISPATCH = json.loads((ROOT / "data" / "battery_dispatch_policies.json").read_text())

_MONTH_ABBR = {1: "Jan", 2: "Feb", 3: "Mar", 4: "Apr", 5: "May", 6: "Jun",
               7: "Jul", 8: "Aug", 9: "Sep", 10: "Oct", 11: "Nov", 12: "Dec"}


def _expected_month_labels():
    """Independently recomputes generate_report.py's own
    _month_labels_with_partial_marks() from the same two committed artifacts,
    without calling that function -- so a bug in its partial-month logic fails
    this check too, not just a stale index.html copy (review, issue #36)."""
    bw = BEHAVIOR["window"]
    start = dt.date.fromisoformat(bw["start"].split(" ")[0])
    end = dt.date.fromisoformat(bw["end"].split(" ")[0])
    labels = []
    for lab in RD["monthly"]["labels"]:
        year, month = (int(x) for x in lab.split("-"))
        last_day = calendar.monthrange(year, month)[1]
        month_start, month_end = dt.date(year, month, 1), dt.date(year, month, last_day)
        partial = month_start < start or month_end > end
        labels.append(f"{_MONTH_ABBR[month]}{str(year)[2:]}" + ("*" if partial else ""))
    return labels

# ---------------------------------------------------------------------------
# FORK NOTE: the two lists below pin RETIRED figures from THIS dataset's
# revision history -- values that once appeared in index.html, were superseded
# when an artifact was corrected, and must never resurface in a re-base. They
# mean nothing for any other house and would false-positive on a fork's
# legitimate numbers: when reproducing this analysis for your own data, delete
# the list ENTRIES (keep the empty lists -- the presence checks that pair with
# them still tie your report to your artifacts).
# ---------------------------------------------------------------------------

# Figures retired by artifact corrections; checked absent in
# case_headline_figures_present_and_stale_ones_absent alongside the presence
# of each figure's current artifact-derived form.
#
# TWO KINDS OF ENTRY LIVE HERE, and they are not equally permanent (issue #141
# review round 3, finding 5). Read the group comments before adding one, and
# say which kind the new entry is.
#
#   RETIRED BY METHOD. The first group below. A model changed -- a session
#   detector, a payback framing -- so the old figure is not something the
#   current pipeline can produce from any data. It cannot recur, and the
#   entry is permanent.
#
#   RETIRED BY REGENERATION. The second group. The method is unchanged; the
#   INPUTS were re-based, and every one of these figures is a value the
#   current script would print again given data that rounds there. So they
#   CAN recur, and this list is the one place in the suite where a correct
#   report can fail: `battery_alone_payback_evening_only_yr` has already
#   published 8.4, then 8.8, then 8.5, then 8.4 again (3ca0903, 298ad02,
#   58fb13c, 28daa97), so "8.5 yr" is one regeneration away from being both
#   the current figure and a banned string.
#
# WHAT TO DO IF THAT HAPPENS: the report is right and the list is wrong.
# Delete the entry -- it has stopped describing a stale figure -- rather than
# re-basing the prose to dodge it. What keeps the check honest in the
# meantime is not this list but the PRESENCE half of the same case, which
# derives each current figure from the artifact and requires it in the
# document; the absence half only catches the specific superseded string a
# sweep is known to have missed.
RETIRED_FIGURES = [
    # RETIRED BY METHOD (cannot recur).
    "560 charging sessions",   # pre-correction EV session count
    "$2,325",                  # pre-correction PW3 price-aware annual save
    "$3,438",                  # pre-correction MID package savings
    "$4,884",                  # pre-correction baseline bill at current rates
    "9.4-yr median",           # pre-correction Monte Carlo payback (now 6.0)
    "median 9.4 yr",           # same retired figure, its other prose form
    # RETIRED BY METHOD (issue #189). The stored-kWh cost priced the forgone
    # midday export at credit() (the surplus end) when every super-off-peak
    # bucket is net-import and so settles at energy(). The current pipeline
    # derives the figure from the run's own charging intervals and cannot
    # produce 8.4 again. The CENTS form only: "8.4 yr" is the CURRENT
    # evening-only battery payback and must stay in the document.
    "~8.4¢",                   # pre-correction stored-kWh cost from solar
    "8.4¢",                    # same figure, untilded form
    # RETIRED BY REGENERATION (can recur -- see the note above).
    # The §3 "vs. current" column and the §4 conclusion sentence, on the
    # plan_results.csv / battery_plan_matrix.json generation that preceded
    # 28daa97 ("regenerate on the corrected interval data and the confirmed
    # holiday rule"). Both files' LEVEL cells were re-based there; these
    # DIFFERENCES between them were not, so every one of them reconciled
    # perfectly against the superseded artifact and looked arbitrary against
    # the committed one. Listed as bare figures because that is the only form
    # they ever took, and none of these amounts is cited anywhere else.
    "$959",                    # EV-TOU-2 margin, no battery (now $961)
    "$1,472",                  # TOU-ELEC margin, no battery (now $1,474)
    "$1,516",                  # TOU-DR-P margin (now $1,518)
    "$1,982",                  # TOU-DR1 margin (now $1,990)
    "$2,329",                  # TOU-DR2 margin (now $2,338)
    "$1,609",                  # EV-TOU-2 margin, with battery (now $1,612)
    "8.5 yr",                  # evening-only battery payback (now 8.4 yr)
    # Issue #189. The grid top-up cost stopped being an asserted constant and
    # became a DERIVED figure, currently 14.023¢. It belongs in this group and
    # not the one above: the method that produces it is the current one, and it
    # sits one regeneration or one small rate change away from rounding back to
    # 13.9¢. If that happens the report is right and this entry is wrong --
    # delete it, per the group note above, rather than re-basing prose to dodge it.
    "13.9¢",                   # superseded grid top-up cost (now 14.0¢)
]

# THIS LIST IS SCOPED TO index.html ON PURPOSE, and the reason is measured
# rather than assumed (issue #141 review round 3, finding 3). TECHNICAL.md
# quotes the same three artifacts and was missed by an index.html-only sweep
# twice, so extending the absence check to it was tried against the file:
#
#   FALSE POSITIVES, 5 hits over 2 strings. "$2,329" appears four times in
#   sections 3.13/3.14 as the THEN-CURRENT greedy annual save -- a different
#   quantity from the retired TOU-DR2 plan margin that put the string on this
#   list -- inside sentences whose subject is the lineage itself ("moved to
#   $2,328/yr (from $2,329/yr)"), which cannot be edited away without
#   deleting the history TECHNICAL.md exists to hold. "8.5 yr" appears once
#   more as a rate-decline sensitivity endpoint. Naming superseded figures is
#   that document's job; index.html is forbidden it (CLAUDE.md section 9).
#
#   TRUE POSITIVES, 0, and 6 SILENT MISSES. Section 3.4 transcribes the
#   artifact's schema in BARE numbers -- 4884, 3438, 2325 -- so the "$4,884"
#   forms on this list test absent while the line is stale. Every stale
#   TECHNICAL.md figure this review found was either bare or a rounded
#   restatement ("~$4,880/yr"), which no exact-string blocklist reaches.
#
# So the gate is deliberately NOT extended: it would fire only falsely there.
# What that file needs is the POSITIVE check instead -- each current artifact
# value asserted present in the passage that claims to quote it -- which is
# what the presence half of case_headline_figures_present_and_stale_ones_absent
# does for index.html, and is a separate piece of work.
#
# WHAT THAT SCOPE DOES AND DOES NOT COVER (issue #216, settled). The
# measurement above is about ABSENCE checks only: asserting a retired string
# is gone from a document that may legitimately quote it. It says nothing
# against POSITIVE pins on a linked document, which assert that a figure the
# document states equals the artifact or token that derives it. A positive pin
# has no false-positive surface of that kind: a figure the document still
# states is either the artifact's value or it is not, and lineage prose can
# quote a retired figure beside the current one without tripping it. So
# GLOSSARY.md IS covered, by case_glossary_figures_match_the_artifacts_that_
# derive_them below: every figure it states with an artifact or token behind
# it is pinned there, and the figures with no artifact (external constants)
# are listed in that case's docstring with the reason. A figure added to
# GLOSSARY.md gets a pin in that case or a line in that list. TECHNICAL.md
# stays out of both mechanisms for the reasons above; positive pins there
# remain separate work.

# The retired holiday-convention explanation; checked absent in
# case_no_retired_holiday_discrepancy_note. Both pipelines now share the
# canonical day-type rule, so any surviving copy of this note is false.
RETIRED_HOLIDAY_PHRASES = [
    "8,467",
    "treats seven weekday holidays as weekends",
    "holiday convention",
]


class SkipCase(Exception):
    """Typed skip signal, matching the convention 40 sibling suites already
    use. This file RAISED it without defining or importing it (issue #146), so
    the one branch that skips -- a household with no gas, where
    heat_pump_conversion.json is not applicable -- raised NameError instead.
    Since #236 main() catches Exception through suite_runner.CASE_FAILURES, so
    that surfaced as a FAILING consistency suite rather than the crashed run
    the issue predicted: a checkout whose household legitimately has no gas
    could not get a green suite at all, which is exactly the reproducer this
    repo is written for.
    """


def _array(name):
    """The numeric array assigned to `name` in the report's const D block."""
    m = re.search(re.escape(name) + r":\s*(\[[-\d.,\s]*\])", HTML)
    assert m, f"{name} not found in index.html"
    return [float(x) for x in m.group(1).strip("[]").split(",") if x.strip()]


def _close(a, b, tol, what):
    assert len(a) == len(b), f"{what}: length {len(a)} vs {len(b)}"
    bad = [(i, x, y) for i, (x, y) in enumerate(zip(a, b)) if abs(x - y) > tol]
    assert not bad, f"{what}: {bad[:4]}"


def case_periods_chart_matches_its_artifact():
    pc = RD["periods_chart"]
    assert pc["order"] == ["sop", "off", "on"], (
        "periods_chart order changed; the positional indexing below and the "
        "chart labels both assume sop/off/on")
    chart = re.search(r"new Chart\(document.getElementById\('periods'\).*?(?=new Chart|// ---)", HTML, re.S)
    assert chart, "periods chart config not found"
    config = chart.group(0)
    series = re.findall(r"label:'([^']+)',xAxisID:'([^']+)',data:(\[[\d,.\s]*\])", config)
    assert len(series) == 2, "periods chart needs two independently labeled unit axes"
    assert [(label, axis) for label, axis, _ in series] == [
        ('Annual import kWh', 'xKwh'), ('Annual import cost $', 'xDollars')]
    for (_, _, values), key in zip(series, ('import_kwh', 'import_cost')):
        _close(json.loads(values), pc[key], 1, 'periods chart ' + key)
    assert "xKwh:" in config and "xDollars:" in config
    assert "text:'Annual grid imports (kWh)'" in config
    assert "text:'Gross import energy cost ($)'" in config
    return "the periods chart's kWh and dollar series both match report_data.json"


def case_monthly_series_match_their_artifact():
    mon = RD["monthly"]
    _close(_array("mImp"), [round(v) for v in mon["imp"]], 1, "mImp")
    _close(_array("mExp"), [round(v) for v in mon["exp"]], 1, "mExp")
    _close(_array("mCost"), mon["cost"], 1, "mCost")
    m = re.search(r'mLabels:(\[[^\]]*\])', HTML)
    assert m, "mLabels not found in index.html"
    drawn_labels = json.loads(m.group(1))
    assert drawn_labels == _expected_month_labels(), (
        "mLabels disagrees with an independent recomputation from "
        "report_data.json's monthly.labels and behavior_rebuild.json's window "
        "(not generate_report.py's own _month_labels_with_partial_marks -- a "
        "bug there must fail this check too, not just a stale html copy)")
    return "the monthly labels, import, export and cost series match report_data.json"


def case_hourly_profiles_match_their_artifact():
    for seas in ("S", "W"):
        for kind in ("imp", "exp"):
            _close(_array(f"hourly{seas}_{kind}"), RD[f"hourly_{seas}"][kind],
                   0.001, f"hourly{seas}_{kind}")
    return "both seasonal hour-of-day profiles match report_data.json"


def case_battery_chart_series_match_their_artifacts():
    """The three §5 battery series were the one chart family with no pin, and the
    'today' series survived a re-base carrying pre-correction data as a result.
    bat_now_S is hourly_S.imp rounded to 2 dp; the PW3 series come from the
    dispatch artifact's greedy profiles."""
    _close(_array("bat_now_S"), [round(v, 2) for v in RD["hourly_S"]["imp"]],
           0.01, "bat_now_S")
    _close(_array("bat_pw3_S"), DISPATCH["pw3"]["published_profile_S"], 0.01, "bat_pw3_S")
    _close(_array("bat_pw3x_S"), DISPATCH["pw3x"]["published_profile_S"], 0.01, "bat_pw3x_S")
    return "all three battery chart series match their committed artifacts"


def case_carb_chart_matches_its_artifact():
    """issue #36: carb was the one const D array with no pin -- every other
    array in that block is covered by a sibling case in this file. Both
    sides are already rounded to 1dp in their own committed form, so the
    tolerance only needs to absorb float-repr noise, not a real rounding
    gap -- matching hourly_profiles' own 0.001, not a looser value that
    could paper over a genuine last-digit drift."""
    carbon = json.loads((ROOT / "data" / "carbon_fullyear_results.json").read_text())
    _close(_array("carb"), carbon["intensity_kg_per_mwh"]["annual_avg_by_hour"],
          0.001, "carb")
    return "the §13 carbon chart's 24 hourly CO2-intensity values match carbon_fullyear_results.json"


def _sparse(name):
    """A `name:[...]` array from const D that may carry nulls (JSON-compatible)."""
    m = re.search(re.escape(name) + r":\s*(\[[-\d.,\s a-z\"]*\])", HTML)
    assert m, f"{name} not found in index.html"
    return json.loads(m.group(1))


def case_spread_chart_series_match_their_artifact():
    """The §13 spread chart is drawn from tou_spread.json, and its two series are
    interleaved on a merged date axis -- the shape most likely to drift silently if
    the artifact is regenerated and only one season's array is re-pasted."""
    sp = json.loads((ROOT / "data" / "tou_spread.json").read_text())["delivery_spread"]
    labels = _sparse("spLabels")
    for season, key in (("summer", "spSummer"), ("winter", "spWinter")):
        series = dict(sp[season]["series"])
        drawn = _sparse(key)
        assert len(drawn) == len(labels), f"{key}: {len(drawn)} values vs {len(labels)} labels"
        # Every label is a date in one season or the other; a season's array must
        # carry its own value there and null everywhere else.
        expected = [series.get("20" + lab) for lab in labels]
        bad = [(labels[i], d, e) for i, (d, e) in enumerate(zip(drawn, expected))
               if (d is None) != (e is None) or (d is not None and abs(d - e) > 1e-9)]
        assert not bad, f"{key} disagrees with tou_spread.json at {bad[:4]}"
        assert sum(v is not None for v in drawn) == sp[season]["n"], (
            f"{key}: plotted points != artifact n ({sp[season]['n']})")
    # The dashed pre-break span is a claim about which points the fit excludes.
    m = re.search(r"spBreak:\{summer:(\d+),winter:(\d+)\}", HTML)
    assert m, "spBreak indices not found in index.html"
    for season, idx in (("summer", int(m.group(1))), ("winter", int(m.group(2)))):
        want = sp[season]["post_break"]["break_date"]
        assert "20" + labels[idx] == want, (
            f"spBreak.{season} points at {labels[idx]}, artifact break is {want}")
    return "the §13 spread series and break indices match tou_spread.json"


def case_every_lazy_chart_id_resolves_to_a_unique_canvas():
    """getElementById returns the FIRST match, so a canvas sharing its id with a
    heading hands Chart.js an <h3> and the chart silently never renders -- while
    the registry still marks it built. Guards both halves: ids are unique, and
    every lazyChart target is a canvas.
    """
    for name in ("index.html", "report-template.html"):
        html = (ROOT / name).read_text()
        body = re.sub(r"<!--.*?-->", "", html, flags=re.S)   # section-map comments
        # ...and JS line comments, so the template's "how to add a chart"
        # instruction is not read as a real registration. `(?<!:)` keeps URLs.
        body = re.sub(r"(?<!:)//[^\n]*", "", body)
        ids = re.findall(r'\bid="([^"]+)"', body)
        dupes = sorted({i for i in ids if ids.count(i) > 1})
        assert not dupes, f"{name}: duplicate element ids {dupes}"
        for cid in re.findall(r"lazyChart\('([^']+)'", body):
            assert re.search(r'<canvas id="' + re.escape(cid) + r'"', body), (
                f"{name}: lazyChart('{cid}') has no matching <canvas id=\"{cid}\">")
    return "every lazyChart id is unique and resolves to a canvas in both files"


def case_the_policy_table_marks_the_published_row_and_prints_its_figures():
    """Section 6's policy table lists every dispatch the artifact ran, so exactly
    one row has to be marked as the published one AND carry that policy's own
    figures (issue #240).

    Both halves matter. If PUBLISHED_POLICY were changed without regenerating,
    the marked row would keep its label while the figures under it belonged to a
    sensitivity; if the table were re-based without moving the marker, the
    numbers would be right and the reader would be pointed at the wrong row. This
    checks the marked row against `pw3`/`pw3x`[`published_policy`] directly, and
    that no unmarked row carries those same figures."""
    art = json.loads((ROOT / "data" / "battery_dispatch_policies.json").read_text())
    pub = art["published_policy"]
    start = HTML.index("Dispatch policy: price-aware saves more in the billing model")
    end = HTML.index("Electrical caveat", start)
    rows = re.findall(r"<tr([^>]*)>(.*?)</tr>", HTML[start:end], re.S)
    marked = [(attrs, body) for attrs, body in rows if "published" in body.lower()]
    assert len(marked) == 1, (
        f"section 6's policy table marks {len(marked)} rows as the published dispatch; "
        "exactly one row must carry that marker")
    attrs, body = marked[0]
    assert 'class="win"' in attrs, (
        "the row marked as the published dispatch is not the table's win row, so the "
        "page's own emphasis points somewhere else")
    for cfg in ("pw3", "pw3x"):
        want = f"${art[cfg][pub]['save']:,}/yr"
        assert want in body, (
            f"section 6's published row does not print {cfg}'s published save {want}: "
            f"{re.sub(r'<[^>]+>', '', body).strip()!r}")
    # and no OTHER row may print the published figures, which is what a stale
    # marker after a policy change would look like
    others = [b for a, b in rows if b is not body]
    pub_pw3 = f"${art['pw3'][pub]['save']:,}/yr"
    for b in others:
        assert pub_pw3 not in b, (
            f"an unmarked policy row also prints the published saving {pub_pw3}; the "
            "marker and the figures have come apart")
    return (f"section 6's policy table marks exactly one row as published ({pub}) and it "
            f"prints ${art['pw3'][pub]['save']:,}/${art['pw3x'][pub]['save']:,}/yr")


def case_headline_figures_present_and_stale_ones_absent():
    """One pinned figure per artifact class, plus absence of the retired value:
    presence-anywhere alone cannot catch a partial re-base (the §3 failure), but
    new-present AND old-absent catches every drift this branch actually had.

    TWO OF THE SIX PINS ARE EV FIGURES, AND ONE HOUSEHOLD IN N HAS NO EV
    (issue #147). behavior_rebuild.py writes `detection` and `scenarios.a` as
    explicit not-applicable stubs when the intake says household.has_ev is
    false: neither carries the field this case subscripts, so it raised
    KeyError -- not a FAIL naming a stale figure, an ERROR in a case that is
    otherwise entirely about non-EV artifacts, taking its four sound pins down
    with it. Those two are now gated on the artifact's own applicability flag
    and the other four run everywhere.

    THE EV HOUSEHOLD'S PINS ARE UNCHANGED. Where the artifact carries a real
    detection block, both figures are asserted exactly as before: a checkout
    whose report drops the session count or re-bases scenario a still fails
    here. The gate reads the artifact, never the report, so it cannot be
    satisfied by an index.html that simply stopped printing them."""
    BR = json.loads((ROOT / "data" / "behavior_rebuild.json").read_text())
    PK = json.loads((ROOT / "data" / "package_results.json").read_text())
    DP = json.loads((ROOT / "data" / "deep_results.json").read_text())
    has_ev = not (BR["detection"].get("not_applicable")
                  or BR["scenarios"]["a"].get("not_applicable"))
    current = [
        f"${DISPATCH['pw3']['greedy']['save']:,}",
        f"${PK['packages']['MID']['savings_yr']:,}",
        f"${DISPATCH['baseline_bill_current_rates']:,}",
        f"Median payback is {DP['monte_carlo']['payback_median']:.1f} years",
    ]
    if has_ev:
        current += [
            f"{BR['detection']['sessions']} charging sessions",
            f"${BR['scenarios']['a']['saved']:,.0f}/yr",
        ]
    for new_form in current:
        assert new_form in HTML, f"current figure missing from the report: {new_form!r}"
    for old_form in RETIRED_FIGURES:
        assert old_form not in HTML, f"stale figure survives in the report: {old_form!r}"
    return (f"{len(current)} headline figures per artifact class are present and their "
            "stale forms absent"
            + ("" if has_ev else " (the two EV pins do not apply: "
                                 "household.has_ev is false)"))


def case_chart_and_dispatch_agree_on_non_super_off_peak():
    """The §6 prose quotes the dispatch artifact; the §5 chart draws report_data.

    These are two independent roundings of one quantity, so they may differ by a
    kWh, but not more: a real divergence means the two pipelines have drifted onto
    different period assignments again.
    """
    pc = RD["periods_chart"]
    chart = pc["import_kwh"][1] + pc["import_kwh"][2]      # off-peak + on-peak
    quoted = DISPATCH["inputs"]["nonsop_import_kwh"]
    assert abs(chart - quoted) <= 1, f"chart {chart} vs dispatch {quoted}"
    assert abs(pc["import_kwh"][2]
               - DISPATCH["inputs"]["onpeak_import_kwh"]) <= 1
    return "the periods chart and the dispatch inputs agree on non-super-off-peak kWh"


def case_no_retired_holiday_discrepancy_note():
    """The report used to explain a ~40 kWh gap between two period assignments.

    Both pipelines now use the canonical rule, so any surviving copy of that
    explanation is false.
    """
    for phrase in RETIRED_HOLIDAY_PHRASES:
        assert phrase not in HTML, f"retired explanation still present: {phrase!r}"
    return "the retired holiday-convention explanation is gone from the report"


def case_report_import_and_export_totals_match_the_artifact():
    """report_data.json's `totals` block holds five figures; this case covers
    the two meter flows the report actually prints, and says so in its name.

    Issue #131 review round 6: it was called case_report_totals_match_the_
    artifact and checked one of the five (`imp`), so its name claimed the
    whole block. `net`, `energy_cost` and `bsc` are not cited in index.html in
    any form this case could pin -- `bsc` would reduce to a bare "290"
    substring search -- so nothing here claims to cover them.

    The two that ARE cited sit in one §1 clause, and they are pinned as that
    ordered clause rather than as two document-wide substring searches: both
    numbers would still be present if the report swapped which one it called
    imported."""
    t = RD["totals"]
    clause = f"SDG&amp;E's meter ({t['imp']:,} kWh imported, {t['exp']:,} kWh exported)"
    assert clause in HTML, (
        f"the §1 meter-flow clause {clause!r} was not found in index.html -- the import "
        "and export totals may be stale, reversed, or the clause reworded")
    return "the report's annual import and export meter totals match report_data.json"


def case_cca_cheaper_period_count_matches_the_artifact():
    """A review pass caught the report claiming the 2026-07-02 statement was
    "the one period in the sample" where CEA read cheaper than bundled -- directly
    falsifiable: the committed artifact has 7 such periods, not 1, and one of the
    other 6 (-$14.31) is MORE extreme than the -$9.87 the report was built around.
    This locks the corrected count against the live artifact so a future
    regeneration can't silently drift back to an unverified claim."""
    ccj_path = ROOT / "data" / "cca_bundled_counterfactual.json"
    assert ccj_path.exists(), f"{ccj_path} is committed public data and must exist"
    ccj = json.loads(ccj_path.read_text())
    from collections import defaultdict
    by_period = defaultdict(float)
    for r in ccj["direction_a_cca_repriced_at_bundled"]["priced_detail"]:
        by_period[(r["statement_date"], r["period"])] += r["provider_delta_usd"]
    n_cheaper = sum(1 for v in by_period.values() if v < 0)
    assert f"{n_cheaper} of the {len(by_period)} priced periods" in HTML or f"{n_cheaper} of {len(by_period)}" in HTML, (
        f"the artifact shows {n_cheaper} CEA-cheaper periods, but the report's own "
        "count phrase doesn't match it")
    assert "the one period in the sample" not in HTML, (
        "the retracted false-uniqueness claim has resurfaced in the report")
    return f"the report's CEA-cheaper period count ({n_cheaper}) matches the live artifact"


def case_cca_verdict_annualized_figure_matches_the_artifact():
    """A third review pass caught the section-10 .verdict teaser stating
    "about $49/yr" after a later fix moved the artifact's own annualized delta to
    $50.10/yr -- the exact-figure grep sweep that updated every other occurrence
    missed this one because it was written as a rounded whole dollar, not the
    literal old figure being searched for. Checked directly against the live
    artifact and rounded the same way, so a future regeneration can't silently
    leave a rounded verdict figure one fix behind the exact one."""
    ccj_path = ROOT / "data" / "cca_bundled_counterfactual.json"
    assert ccj_path.exists(), f"{ccj_path} is committed public data and must exist"
    ccj = json.loads(ccj_path.read_text())
    per_year = ccj["direction_a_cca_repriced_at_bundled"]["delta_usd_per_year"]
    # The sentence states an amount AND a direction, and the artifact's sign
    # decides the direction (positive: the CCA costs more). Both are derived
    # here, so the case holds the page to the artifact at either sign and at an
    # exact tie, where S10_VERDICT prints no amount at all.
    if per_year == 0:
        want = "the same as"
    else:
        want = (f"${round(abs(per_year)):,}/yr "
                f"{'more' if per_year > 0 else 'less'} than")
    verdict_match = re.search(
        r'class="verdict">[^<]*?the CCA[^<]*? costs (the same as|\$[\d,]+/yr (?:more|less) than) bundled',
        HTML)
    assert verdict_match, "section-10 verdict sentence not found in the expected shape"
    assert verdict_match.group(1) == want, (
        f"verdict says the CCA costs {verdict_match.group(1)!r} bundled generation, but the "
        f"artifact's delta_usd_per_year ({per_year}) gives {want!r}")
    return f"the §10 verdict's '{want}' matches the live artifact's {per_year}/yr, sign included"


def _fmt_usd(x):
    return f"${round(x):,}"


def case_sizing_curve_table_matches_the_artifact_row_by_row():
    """The §6 sizing-curve table is hand-written, not templated. An earlier
    version of this case only spot-checked the knee capacity and the two
    shipping products' paybacks -- a regeneration that changed any OTHER row's
    Save/yr, Marginal $/kWh, or fitted-cost Payback would have desynced the
    table from data/battery_sizing_curve.json with nothing to catch it. This
    case parses every row of the actual HTML table and checks every numeric
    cell (both scenarios, both payback columns) against the artifact, the same
    rigor this file already applies to the chart-series cases above (issue
    #12, adversarial review finding 3)."""
    bsc_path = ROOT / "data" / "battery_sizing_curve.json"
    assert bsc_path.exists(), f"{bsc_path} is committed public data and must exist"
    bsc = json.loads(bsc_path.read_text())
    cur_rows = {r["kwh"]: r for r in bsc["current_behavior"]["energy_sweep_at_11.5kw"]}
    post_rows = {r["kwh"]: r for r in bsc["post_behavior"]["energy_sweep_at_11.5kw"]}
    assert cur_rows.keys() == post_rows.keys(), "current/post-behavior grids diverge"

    start = HTML.index("How storage capacity changes savings")
    end = HTML.index("</table>", start) + len("</table>")
    table_html = HTML[start:end]
    tr_re = re.compile(r"<tr[^>]*>(.*?)</tr>", re.S)
    td_re = re.compile(r"<td[^>]*>(.*?)</td>", re.S)
    tag_re = re.compile(r"<[^>]+>")
    kwh_re = re.compile(r"(\d+(?:\.\d+)?)\s*kWh")

    body_rows = [m.group(1) for m in tr_re.finditer(table_html)][1:]  # skip <thead> row
    assert len(body_rows) == len(cur_rows), (
        f"expected {len(cur_rows)} table rows (one per energy-grid point), "
        f"found {len(body_rows)}")

    checked = 0
    for row_html in body_rows:
        cells = [tag_re.sub("", c).strip() for c in td_re.findall(row_html)]
        assert len(cells) == 7, f"expected 7 cells, got {len(cells)}: {cells}"
        m = kwh_re.search(cells[0])
        assert m, f"could not find a kWh figure in the row's first cell: {cells[0]!r}"
        kwh = float(m.group(1))
        kwh = int(kwh) if kwh == int(kwh) else kwh
        assert kwh in cur_rows, f"table cites {kwh} kWh, which is not an artifact grid point"
        cur, post = cur_rows[kwh], post_rows[kwh]

        assert cells[1] == _fmt_usd(cur["save_usd"]), (
            f"{kwh} kWh: Save/yr (current) {cells[1]} != {_fmt_usd(cur['save_usd'])}")
        assert cells[2] == _fmt_usd(post["save_usd"]), (
            f"{kwh} kWh: Save/yr (post-EV-fix) {cells[2]} != {_fmt_usd(post['save_usd'])}")

        for cell, row, key in ((cells[3], cur, "marginal_save_usd_per_kwh"),
                               (cells[4], post, "marginal_save_usd_per_kwh")):
            m_val = row[key]
            if m_val is None:
                assert cell == "—", f"{kwh} kWh: expected no marginal at the first grid point, got {cell!r}"
            else:
                rounded = round(m_val)
                expected = "~$0" if rounded == 0 else f"${rounded}"
                assert cell == expected, f"{kwh} kWh: marginal cell {cell!r} != {expected!r} (raw {m_val})"

        for cell, row in ((cells[5], cur), (cells[6], post)):
            expected = f"{round(row['asset_alone_payback_years'], 1)} yr"
            assert cell == expected, (
                f"{kwh} kWh: payback cell {cell!r} != {expected!r} "
                f"(raw {row['asset_alone_payback_years']})")
        checked += 1

    assert checked == len(cur_rows), "not every artifact grid point was matched to a table row"

    # Issue #131 review round 6: these two messages named the §6 table while
    # searching the whole document, so a figure deleted from the table would
    # still have been found elsewhere in the report. Both are bounded to the
    # table block the loop above already parsed.
    knee_kwh = bsc["current_behavior"]["knee"]["kwh"]
    assert f"{knee_kwh} kWh — the knee" in table_html, (
        f"the artifact's knee ({knee_kwh} kWh) is not cited in the §6 table as expected")
    for scen_key in ("current_behavior", "post_behavior"):
        for prod in bsc[scen_key]["shipping_products_on_curve"]:
            payback = round(prod["payback_years"], 1)
            assert f"{payback} yr" in table_html, (
                f"{scen_key} {prod['name']} real-quote payback {payback} yr not found in "
                "the §6 sizing-curve table")

    return f"all {checked} rows of the §6 sizing-curve table match the live artifact exactly"


def case_sizing_curve_knee_direction_is_not_reversed():
    """adversarial review caught the §6 prose describing the knee's OWN
    marginal kWh as one that 'still pays back... within 10 years' when the
    artifact's knee is, by its own pre-declared rule, the first capacity whose
    marginal kWh FAILS that payback -- the exact opposite claim, which could
    steer a reader toward buying capacity the report's own rule rejects. This
    locks the corrected direction against the live artifact so a future
    regeneration can't silently reintroduce the reversal (issue #12).

    What it can establish is the reversal's ABSENCE plus the presence of the
    number that contradicts it, which is what the summary line now says. Issue
    #131 review round 6: that line used to read "the report correctly states
    the knee's marginal kWh FAILS the 10-yr bar", a claim about what the prose
    says that no assertion here makes -- the prose could describe the knee any
    way at all, so long as it avoided one retired phrasing."""
    bsc_path = ROOT / "data" / "battery_sizing_curve.json"
    bsc = json.loads(bsc_path.read_text())
    assert "still pays back the" not in HTML, (
        "the reversed knee-direction claim ('still pays back') has resurfaced in the report")
    for scen_key in ("current_behavior", "post_behavior"):
        knee = bsc[scen_key]["knee"]
        assert knee["marginal_payback_years"] > knee["threshold_years"], (
            f"{scen_key}: the artifact's own knee must be a FAILING point "
            "(marginal payback > threshold), or the prose fix's premise is wrong")
        payback_str = f"{round(knee['marginal_payback_years'], 1)} yr"
        assert payback_str in HTML, (
            f"{scen_key} knee's marginal payback ({payback_str}) -- the number "
            "that proves the knee fails the 10-yr bar -- is not cited in the report")
    return ("the reversed knee-direction claim is absent, and both scenarios' knee "
            "marginal paybacks -- which fail the artifact's own 10-yr bar -- are cited")


def case_optimality_gap_table_matches_the_artifact():
    """The §6 'How good is the controller?' table and its verdict figures are
    hand-written, not templated -- lock every cited number against the live
    artifact so a regeneration can't silently drift them (issue #13).

    Issue #131 review round 6: the checks searched the whole document, while
    the summary line said the §6 table matched. Several of these values recur
    elsewhere in the report ("$2,328" appears twelve times), so the table
    could have lost a figure entirely and the search would still have found
    it in another section. Scoped to the subsection that owns them."""
    pfd_path = ROOT / "data" / "perfect_foresight_dispatch.json"
    assert pfd_path.exists(), f"{pfd_path} is committed public data and must exist"
    pfd = json.loads(pfd_path.read_text())
    assert "published_comparison" in pfd, (
        "perfect_foresight_dispatch.json has no published_comparison: perfect_foresight_dispatch dropped the greedy comparison (see its NOTICE); run battery_dispatch_policies.py on this frame, then regenerate perfect_foresight_dispatch.py")
    gc = pfd["published_comparison"]
    da = pfd["day_ahead_forecast"]
    ps = pfd["purchasing_statement"]

    checks = [
        f"${gc['published_save_usd']:,}",
        f"${gc['perfect_foresight_save_usd']:,.2f}",
        f"${gc['optimality_gap_usd']:,.2f}",
        f"{gc['optimality_gap_pct_of_published']:.1f}%",
        f"${da['save_usd']:,.2f}",
        f"${ps['remaining_gap_day_ahead_to_perfect_usd']:,.2f}",
        f"${ps['gap_attributed_to_forecast_error_usd']:,.2f}",
        f"${ps['gap_attributed_to_myopic_horizon_usd']:,.2f}",
    ]
    start = HTML.index("<h3>How close is the modeled policy to the best result within the model?")
    end = HTML.index("<h3", start + 4)
    section = HTML[start:end]
    for value in checks:
        assert value in section, (
            f"§6 controller-quality subsection: {value!r} not found in it "
            "(present elsewhere in the report doesn't count)")

    assert gc["perfect_foresight_save_usd"] >= gc["published_save_usd"], (
        "the true optimum must never save less than the greedy policy")
    assert da["save_usd"] <= gc["perfect_foresight_save_usd"], (
        "the day-ahead case must never beat the true optimum")
    ph = pfd["day_ahead_perfect_horizon"]
    assert ph["save_usd"] <= gc["perfect_foresight_save_usd"], (
        "the perfect-horizon day-ahead case must never beat the true optimum")
    # day-ahead vs greedy is deliberately NOT constrained either way -- a
    # pre-committed schedule based on an imperfect forecast can genuinely
    # underperform a simpler real-time reactive heuristic (a real, disclosed
    # finding on this house's data: day-ahead $1,711.28 < greedy $2,329),
    # so asserting an ordering here would encode a false assumption.
    assert "$0.000001 bound" in section, "§6 must state the actual LP guard"
    residual = pfd["verification"]["agreement_usd"]
    assert f"${residual / 1e-12:.1f}×10<sup>−12</sup>" in section, (
        "§6 must state the current LP residual at its displayed precision")
    assert abs(pfd["verification"]["agreement_usd"]) <= 1e-6, (
        "the LP's own required $0.000001 agreement with rates.bill_nem is not met")
    return ("the §6 controller-quality subsection's own figures match the live "
            "perfect-foresight artifact")


def case_tou_structure_stress_table_matches_the_artifact():
    """The §7 tariff-structure-risk table and its worst-scenario sentence are
    hand-written, not templated -- lock every cited number, and the precedent
    label sitting beside it, against the live artifact so a regeneration can't
    silently drift them (issue #14).

    Issue #131 review round 6: the precedent half of this case claimed more
    than it checked. Its own comment said "the summer-extension scenario
    specifically must be labeled hypothetical", and the assertion under it was
    `"hypothetical" in HTML` -- a word that appears seven times in this report
    for unrelated reasons (a "hypothetical Powerwall 3", "a real structural
    change, not a hypothetical one"), so it would have passed with the label
    stripped off the table entirely, or moved onto the wrong scenario's row.
    Each scenario is now matched to its OWN table row by its four delta cells
    and its precedent cell read off that row, which binds the label to the
    scenario without pinning either one's prose. Those four deltas are read
    from the row rather than searched for document-wide for the same reason."""
    tss_path = ROOT / "data" / "tou_structure_stress.json"
    assert tss_path.exists(), f"{tss_path} is committed public data and must exist"
    tss = json.loads(tss_path.read_text())

    def fmt(v):
        sign = "&minus;$" if v < 0 else "+$"
        return f"{sign}{abs(v):,.2f}"

    m = re.search(r'<details id="s7-billing">.*?</details>', HTML, re.S)
    assert m, "the §7 tariff-structure-risk block was not found in index.html"
    note = m.group(0)
    rows = []
    for tr in re.finditer(r"<tr[^>]*>(.*?)</tr>", note, re.S):
        cells = [re.sub(r"<[^>]+>", "", c).strip()
                 for c in re.findall(r"<td[^>]*>(.*?)</td>", tr.group(1), re.S)]
        if len(cells) == 6:                    # scenario, precedent, 4 deltas
            rows.append(cells)
    assert len(rows) == len(tss["scenarios"]), (
        f"the §7 table has {len(rows)} scenario rows but the artifact has "
        f"{len(tss['scenarios'])} scenarios")

    # The precedent is observed; the scenario's dollar result is modeled.
    # Keep one explicit report label per artifact category, bound to its row.
    precedent_labels = {
        "measured, in-corpus": "earlier schedule observed in bills",
        "historically motivated": "historically motivated",
        "hypothetical": "hypothetical",
    }
    for key, spec in sorted(tss["scenarios"].items()):
        deltas = [fmt(spec["baseline_delta_usd"]), fmt(spec["behavior_save_delta_usd"]),
                  fmt(spec["battery_marginal_delta_usd"]),
                  fmt(spec["total_package_impact_usd"])]
        matched = [r for r in rows if r[2:] == deltas]
        assert len(matched) == 1, (
            f"§7 tariff-structure-risk table: the {key} scenario's four deltas {deltas} "
            f"match {len(matched)} rows of the table, not exactly one -- a cell has "
            "drifted from the artifact, or two scenarios' rows have been swapped")
        assert spec["precedent"] in precedent_labels, (
            f"{key} carries precedent {spec['precedent']!r}, which is not one of the "
            f"labels this analysis allows ({sorted(precedent_labels)}) -- a fabricated precedent")
        assert matched[0][1] == precedent_labels[spec["precedent"]], (
            f"§7 tariff-structure-risk table labels the {key} scenario "
            f"{matched[0][1]!r}, but the artifact's own precedent for it is "
            f"{spec['precedent']!r} -- the label and the scenario it sits beside "
            "must not drift apart")

    worst = tss["worst_scenario"]
    assert f"{worst['total_package_impact_usd']:.2f}" in note, (
        "the worst-scenario dollar figure is not cited in the §7 risk note's own prose")
    return ("the §7 tariff-structure-risk table matches the live tou_structure_stress "
            "artifact row by row, each scenario's precedent label included")


def _dsgs_prestaging_paragraph():
    """The consecutive <p>s holding the event-aware pre-staging disclosure
    (a lead paragraph plus its .small continuations, issue #255), isolated
    so every check below can only match INSIDE it -- several of its own
    figures ($139.95, $128.47, kWh totals) are also cited elsewhere in the
    report for the reactive baseline, and a match anywhere in the whole
    document would pass even if this specific paragraph never mentioned
    the figure at all."""
    m = re.search(r"<p><b>Event-aware pre-staging.*?</p>(?:\s*<p><span class=\"small\">.*?</p>)*", HTML, re.S)
    assert m, "the DSGS event-aware pre-staging paragraph was not found in index.html"
    return m.group(0)


def case_mid_card_dsgs_bullet_keeps_its_non_annual_qualifiers():
    """The MID package card cites DSGS VPP revenue ($97-$213) beside annual
    savings and a payback year. The bullet that carries the figure must say,
    in the same bullet, that it is not an annual figure and that a full-season
    or annual figure is not determined, and must link the full caveats in
    section 6 -- issue #252's dedup moved the long caveat to section 6 and
    adversarial review found the card then read like recurring annual value
    (review, PR #259, pass 1). Scoped to the bullet, not the page."""
    m = re.search(r"<li><b>\+ DSGS VPP revenue \$97–\$213</b>.*?</li>", HTML, re.S)
    assert m, "the MID card's DSGS VPP revenue bullet was not found in index.html"
    bullet = m.group(0)
    for phrase in ("not an annual figure",
                   "full-season or annual figure is not determined",
                   'href="#s6"'):
        assert phrase in bullet, (
            f"the MID card's DSGS bullet no longer carries {phrase!r} beside its "
            f"$97–$213 figure: {bullet[:160]!r}")
    return ("the MID card's $97–$213 DSGS bullet states non-annual and not-determined "
            "in the same bullet and links section 6")


# The definitional formula for the netted export rate, in every wording the
# report has used for it. Deliberately a SHAPE, not one literal sentence: the
# four sites #254 collapsed each phrased it slightly differently ("earns"/
# "saves", "its own"/"the same", "month and period"/"month and TOU period"/
# "period and month"), so pinning any one string would let the next paraphrase
# back in. Section 8's own bracket sentence ("every export cancelling an import
# inside its own month and TOU period") is NOT this shape -- it states which end
# of the bracket is which, and never says what the rate IS -- so it stays.
_NETTING_DEFINITION_RE = re.compile(
    r"(?:an export (?:earns|saves) by cancelling an import in |an export cancels an import in )"
    r"(?:its own|the same) (?:month and (?:TOU )?period|period and month)")

# The figure those sites publish, as index.html prints it.
_NETTING_FIGURE = "10.4¢"


def _enclosing_block(pos):
    """The innermost <li>/<p> around HTML[pos], so a check can be scoped to the
    passage that makes the claim rather than to the whole document."""
    start = max(HTML.rfind("<li", 0, pos), HTML.rfind("<p", 0, pos))
    ends = [e for e in (HTML.find("</li>", pos), HTML.find("</p>", pos)) if e != -1]
    return HTML[start:min(ends)]


# Comments, masked with spaces so character offsets survive. A definition,
# figure or link a reader cannot see must not satisfy a guard.
_COMMENT_RE = re.compile(r"<!--.*?-->", re.S)


def case_export_netting_definition_is_stated_once():
    """issue #254: the netted export rate is DEFINED once, in section 8, which
    derives it; everywhere else the report names it and links there.

    The definition was restated in full four times -- section 0's midday
    bullet, section 5's export bullet, the Monday appendix, and again inside
    section 8's own clipping paragraph -- which is the treadmill pattern the
    writing pass behind #252 flagged.

    Collapsing a caveat must not cost the reader anything, so this pins BOTH
    halves: the definition appears exactly once, AND every site that gave it up
    still carries the 10.4¢ figure and a link to section 8. Deleting the figure
    or the route to its derivation would satisfy a count-only check and is the
    failure this case exists to catch."""
    # Every scan in this case runs on comment-masked HTML, offsets preserved:
    # a definition, figure or link inside an HTML comment is invisible to a
    # reader and must not satisfy any assertion here. adversarial review
    # (PR #261) found this hole twice in one case -- first in the per-site
    # assertions, then in this count -- so the mask is applied once, for all of
    # them, rather than at each site that happened to be reported.
    # Count in READER-VISIBLE text, per section, not in markup. the review found the
    # same hole three times in this one case -- a definition hidden in a
    # comment, a figure and link hidden in a comment, then a definition moved
    # into a title attribute -- and inline markup inside a restatement made the
    # regex miss it outright. Visible text closes all four at once: comments,
    # attributes and tags are gone before anything is counted, so the guard
    # enforces what a reader sees and nothing else.
    s8, s9 = HTML.index('<h2 id="s8"'), HTML.index('<h2 id="s9"')
    in_s8 = _visible_text(HTML[s8:s9])
    elsewhere_text = _visible_text(HTML[:s8]) + "\n" + _visible_text(HTML[s9:])

    here = _NETTING_DEFINITION_RE.findall(in_s8)
    assert len(here) == 1, (
        f"section 8 states the netted-export-rate definition {len(here)} times in "
        "text a reader can see; it belongs there exactly once, since section 8 is "
        "what derives it (a definition inside a comment or an attribute is not "
        "stated)")

    strays = list(_NETTING_DEFINITION_RE.finditer(elsewhere_text))
    assert not strays, (
        f"the netted-export-rate definition is restated in full {len(strays)} times "
        "outside section 8; name the rate and link section 8 instead. Found at: "
        + "; ".join(repr(elsewhere_text[max(0, m.start() - 70):m.end()])
                    for m in strays))

    # Named passages, not a count: an occurrence count is satisfiable by
    # unrelated text while an intended site quietly loses its figure (review
    # adversarial review, PR #261, pass 1 -- proven by mutating one site's
    # 10.4 to 10.5 and appending an unrelated linked paragraph).
    collapsed = {
        "section 0's midday bullet": "Use the 10am–2pm weekday super-off-peak window",
        "section 5's export bullet": "Midday exports earn little",
        "the Monday appendix's midday habit": "Use midday charging when a car is home",
    }
    for where, lead in collapsed.items():
        i = HTML.find(lead)
        assert i != -1, (
            f"{where} was not found by its lead {lead!r}; if the lead was reworded, "
            "update this case rather than dropping the site from it")
        block = _enclosing_block(i)
        # Read the block the way a reader does: a figure or a link inside an
        # HTML comment is invisible on the page and must not satisfy either
        # assertion (adversarial review, PR #261, pass 2 -- proven by
        # hiding both in a comment inside the same list item). Same lesson as
        # the seam guard in issue #156.
        uncommented = re.sub(r"<!--.*?-->", "", block, flags=re.S)
        visible = _visible_text(block)
        assert _NETTING_FIGURE in visible, (
            f"{where} gave up the netted-rate definition but no longer shows "
            f"{_NETTING_FIGURE} to a reader: {visible[:200]!r}")
        assert re.search(r'<a\b[^>]*href="#s8"', uncommented), (
            f"{where} shows {_NETTING_FIGURE} with no live link to section 8, so a "
            f"reader who wants the derivation cannot reach it: {visible[:200]!r}")
    return ("the netted-export-rate definition is stated once, inside section 8; "
            f"all {len(collapsed)} collapsed sites keep {_NETTING_FIGURE} and link section 8")


def case_rate_source_inventory_keeps_every_source_across_its_split():
    """Section 14's rate-and-tariff inventory runs across two paragraphs since
    issue #253 split it under the 800-character prose cap. A split is the easy
    way to lose a line silently, so pin every source the single paragraph
    carried: the two paragraphs together must still name all of them, and the
    second must follow the first (adversarial review, PR #260, pass 1)."""
    paras = re.findall(
        r'<p class="small"><b>Rate &amp; tariff sources[^<]*</b>(.*?)</p>', HTML, re.S)
    assert len(paras) == 2, (
        f"expected the rate-and-tariff inventory in exactly 2 paragraphs, found {len(paras)}")
    combined = re.sub(r"<[^>]+>", " ", " ".join(paras))
    for source in ("Total Rates Tables", "Adopted Residential Rate Schedule",
                   "Joint Rate Comparison", "Schedule DR", "Pricing Plans TOU definitions",
                   "SolarReviews", "NuWatt", "SGIP program status", "State Auditor",
                   "solar.com", "CPUC D.24-05-028", "Resolution E-5355",
                   "CEC DSGS guidelines", "Tesla VPP program pages", "22-RENEW-01",
                   "TN 269155", "TN 266629", "Olivine DSGS Option 3 FAQ",
                   "Electric System Reliability Annual Report", "PSPS post-event reports",
                   "EIA California gasoline price series", "FHWA Highway Statistics VM-1"):
        assert source in combined, (
            f"the rate-and-tariff inventory no longer names {source!r} in either paragraph")
    first_end = HTML.index("</p>", HTML.index("<b>Rate &amp; tariff sources:</b>"))
    assert HTML.index("Rate &amp; tariff sources (continued):") > first_end, (
        "the continuation paragraph does not follow the first")
    return "both rate-and-tariff paragraphs together name all 22 pinned sources, in order"


def case_prestaging_paragraph_says_what_is_measured_and_what_is_assumed():
    """The event-aware pre-staging result is modeled, but two of its inputs
    are measured (this household's load, the real 2025 event calendar) and
    two are assumed (a battery the household does not own, same-day notice).
    The paragraph must say both halves; "nothing measured behind it" denied
    the measured inputs (adversarial review, PR #259, pass 2)."""
    para = _dsgs_prestaging_paragraph()
    for phrase in ("The load and event calendar are measured",
                   "the battery and same-day household notice are assumed"):
        assert phrase in para, f"the pre-staging paragraph no longer says {phrase!r}"
    return "the pre-staging paragraph names its measured inputs and its assumed ones"


def case_dsgs_prestaged_sensitivity_matches_the_artifact():
    """The §6 event-aware pre-staging disclosure is hand-written, not
    templated -- lock every cited number (and the direction of the
    opportunity-cost change) against the live artifact, scoped to this
    paragraph alone (review, issue #85, pass 2: several of these
    figures recur elsewhere for the reactive baseline, so an unscoped check
    would pass even on a paragraph that cited none of them), so a
    regeneration can't silently drift them and so a sign error like the one
    caught in adversarial review pass 1 ("opportunity cost falls to $0.14"
    had it backwards -- it actually WORSENS, from -$11.48 to +$0.14) can't
    recur silently."""
    dsgs_path = ROOT / "data" / "dsgs_vpp_backtest.json"
    assert dsgs_path.exists(), f"{dsgs_path} is committed public data and must exist"
    dsgs = json.loads(dsgs_path.read_text())
    reactive_rev = dsgs["revenue"]["reserve_20pct"]
    ps = dsgs["prestaged_sensitivity"]
    delta = ps["delta_vs_reactive"]
    para = _dsgs_prestaging_paragraph()

    opp_delta = ps["opportunity_cost_usd"] - reactive_rev["opportunity_cost_usd"]
    discharge_pct = delta["total_discharge_kwh"] / reactive_rev["total_discharge_kwh"] * 100

    checks = [
        f"${reactive_rev['net_usd']:,.2f}",
        f"${reactive_rev['gross_usd']:,.2f}",
        f"${ps['net_usd']:,.2f}",
        f"${ps['gross_usd']:,.2f}",
        f"+${delta['net_usd']:,.2f}",
        f"+{delta['net_usd_pct']:.1f}%",
        f"{reactive_rev['total_discharge_kwh']:,.2f} kWh",
        f"{ps['total_discharge_kwh']:,.2f} kWh",
        f"+{delta['total_discharge_kwh']:,.2f} kWh",
        f"+{discharge_pct:.1f}%",
        f"{ps['reserve_frac'] * 100:.0f}%",
        f"{ps['miss_rate']['misses']} of {ps['miss_rate']['total']}",
        f"versus {dsgs['miss_rate']['reserve_20pct']['misses']} without it",
        f"{ps['miss_rate']['rate'] * 100:.1f}%",
        f"−${abs(reactive_rev['opportunity_cost_usd']):,.2f}",
        f"${ps['opportunity_cost_usd']:,.2f}",
        f"${abs(delta['gross_usd']):,.2f}",
        f"${opp_delta:,.2f}",
    ]
    for value in checks:
        assert value in para, (
            f"§6 DSGS pre-staging paragraph: {value!r} not found in it "
            f"(present elsewhere in the report doesn't count)")

    # the sign-direction bug itself: opportunity cost WORSENS (a negative
    # "cost" -- itself a net gain -- shrinking toward, then past, zero), not
    # improves, so the report must say "moves from"/"rises", never "falls"
    assert reactive_rev["opportunity_cost_usd"] < 0 < ps["opportunity_cost_usd"], (
        "this test's own premise is wrong if the artifact's signs ever change -- "
        "re-derive the assertion below, don't just delete it")
    assert abs(delta["gross_usd"] - opp_delta - delta["net_usd"]) < 0.01, (
        "gross delta minus the opportunity-cost swing must equal the net delta")
    assert "opportunity cost falls" not in para, (
        "opportunity cost RISES under pre-staging (a smaller net gain than gross "
        "alone suggests) -- 'falls' has the direction backwards")
    return "the §6 DSGS pre-staging disclosure matches the live artifact, direction included, every figure scoped to its own paragraph"


def case_heat_pump_conversion_section_matches_the_artifact():
    """The §10 heat-pump-conversion subsection is hand-written, not
    templated -- lock its headline figures (annual gas savings, the
    electric-cost-increase bracket, all three COPs' central AND bracket
    net-savings figures, and the payback/NPV figures) against the live
    artifact so a regeneration can't silently drift them (issue #1)."""
    hpc_path = ROOT / "data" / "heat_pump_conversion.json"
    assert hpc_path.exists(), f"{hpc_path} is committed public data and must exist"
    hpc = json.loads(hpc_path.read_text())
    # SKIP, not assert (issue #146). The sibling case that reads this artifact
    # already skips when it is not applicable; this one asserted, so a household
    # with no gas -- for which "not applicable" is the correct and expected
    # answer -- got a FAILING consistency suite from the one document it cannot
    # produce. Two cases, one artifact, two different answers to the same
    # question was the actual reason a gasless checkout could not go green.
    if not hpc["applicable"]:
        raise SkipCase("household.has_gas is false")

    m = re.search(r"<h3>Furnace and AC replacement:.*?(?=<h3 id=)",
                  HTML, re.S)
    assert m, "the heat-pump-conversion subsection was not found in index.html"
    section = m.group(0)

    gas_savings = hpc["gas_savings_annual_usd"]
    e = hpc["electric_cost_by_scenario"]
    pb = hpc["payback"]

    def fmt_signed(v):
        sign = "−$" if v < 0 else "+$"
        return f"{sign}{abs(v):,.2f}"

    checks = [
        f"{hpc['isolation']['annual_heating_therms']} therms/yr",
        f"${gas_savings:,.2f}/yr",
        f"${e['central_3.5']['off_peak']['electric_cost_increase_usd']:,.0f}/yr",
        f"${e['central_3.5']['on_peak']['electric_cost_increase_usd']:,.0f}/yr",
        f"${e['central_3.5']['uniform']['electric_cost_increase_usd']:,.0f}/yr",
        fmt_signed(pb["central_3.5"]["annual_net_savings_usd"]) + "/yr",
        fmt_signed(pb["high_4.2"]["annual_net_savings_usd"]) + "/yr",
        fmt_signed(pb["low_2.8"]["annual_net_savings_usd"]) + "/yr",
        f"${hpc['install_cost']['standalone_usd']:,}",
        f"${hpc['install_cost']['ac_only_replacement_usd']:,}",
        f"${hpc['install_cost']['marginal_over_ac_replacement_usd']:,}",
    ]
    for value in checks:
        assert value in section, f"§10 heat-pump-conversion section: {value!r} not found in it"

    # Payback years, only for COP/basis combinations that actually pay back
    # (a None here means no positive annual net savings on that basis, and
    # the report must not cite a specific year count for it). At least one
    # combination must cite a real number, or this check would trivially
    # pass on an all-None artifact without the report actually naming
    # anything.
    cited_a_payback_year = False
    for cop_key in ("low_2.8", "central_3.5", "high_4.2"):
        for basis in ("standalone", "marginal_over_ac_replacement"):
            years = pb[cop_key][basis]["payback_years"]
            if years is not None:
                assert f"{years} years" in section, (cop_key, basis, years)
                cited_a_payback_year = True
    assert cited_a_payback_year, "no COP/basis pays back -- the report must cite at least one real payback figure"

    # the on-peak/off-peak NET-SAVINGS bracket for all three COPs (gas savings
    # minus each bracket's own electric cost) -- this is the report's own
    # central claim ("every one of the three flips sign across the bracket"),
    # so it must be independently re-derivable from the artifact, not merely
    # asserted in prose
    for cop_key in ("low_2.8", "central_3.5", "high_4.2"):
        off_net = gas_savings - e[cop_key]["off_peak"]["electric_cost_increase_usd"]
        on_net = gas_savings - e[cop_key]["on_peak"]["electric_cost_increase_usd"]
        assert off_net > 0 > on_net, (
            f"{cop_key}: the report's claim that every COP flips sign across the "
            f"bracket requires off_net>0>on_net; got off={off_net}, on={on_net}")
        assert fmt_signed(off_net) + "/yr" in section, (cop_key, off_net)
        assert fmt_signed(on_net) + "/yr" in section, (cop_key, on_net)

    # NPV figures cited on the marginal-over-AC basis, both discount rates,
    # only for COPs that actually have one (a COP with no payback reports no
    # npv key at all -- see payback_and_npv()'s own non-positive-savings path)
    cited_an_npv = False
    for cop_key in ("low_2.8", "central_3.5", "high_4.2"):
        npv = pb[cop_key]["marginal_over_ac_replacement"].get("npv")
        if npv is None:
            continue
        for rate_key in ("4pct", "5pct"):
            v = npv[rate_key]
            assert f"{'+' if v >= 0 else '−'}${abs(v):,}" in section, (cop_key, rate_key, v)
            cited_an_npv = True
    assert cited_an_npv, "no COP pays back -- the report must cite at least one real NPV figure"
    return "the §10 heat-pump-conversion section matches the live artifact, including the full sign-flip bracket"


def case_all_electric_endgame_section_matches_the_artifact():
    """The §10 water-heater / all-electric-endgame subsections are
    hand-written, not templated -- lock their headline figures against the
    live data/all_electric_endgame.json artifact (issue #20)."""
    aee_path = ROOT / "data" / "all_electric_endgame.json"
    assert aee_path.exists(), f"{aee_path} is committed public data and must exist"
    aee = json.loads(aee_path.read_text())
    # SKIP, not assert (issue #146). all_electric_endgame.json is gated on the
    # same household.has_gas as heat_pump_conversion.json, so a gasless checkout
    # gets BOTH marked not applicable. Fixing only the heat-pump pair left this
    # one failing and the suite still red -- the third site of the same defect,
    # found by driving the scenario rather than by reading for it.
    if not aee["applicable"]:
        raise SkipCase("household.has_gas is false")

    m = re.search(r'<h3 id="wh-real-interval">.*?<h2 id="s11">', HTML, re.S)
    assert m, "the water-heater-real-interval subsection was not found in index.html"
    section = m.group(0)

    wh = aee["water_heater_conversion"]
    fc = aee["fixed_charge_check"]["regression"]
    seq = aee["sequencing_and_paybacks"]
    hr = aee["service_headroom_check"]
    recon = aee["reconciliation"]
    headline = wh["payback"][wh["headline_uef"]]
    e = wh["electric_cost_by_scenario"][wh["headline_uef"]]
    mb = seq["share_robustness"]["marginal_basis"]
    # THE RESIDUAL IS NOT THE VALUE OF THE UNALLOCATED HEATING THERMS. It is
    # the statements' printed charges less the modeled joint gas saving, and
    # its two parts are checked here in whole cents with this file's own sum.
    residual = recon["printed_charges_less_modeled_joint_saving"]
    parts = residual["components_usd"]
    still_billed, printed_gap = (parts["gas_still_billed_in_the_both_removed_state"],
                                 parts["printed_charges_less_modeled_as_billed_state"])
    assert (round(residual["printed_charges_usd"] * 100)
            - round(residual["modeled_joint_gas_saving_usd"] * 100)
            == round(residual["residual_usd"] * 100)
            == round(still_billed * 100) + round(printed_gap * 100)), residual
    unplaced = recon["regression_heating_therms_not_allocated"]
    assert unplaced["usd"] == "not_determined", unplaced["usd"]
    assert round((unplaced["regression_heating_therms_yr"]
                  - unplaced["allocated_heating_therms_yr"]) * 100) == round(
        unplaced["not_allocated_therms_yr"] * 100), unplaced
    no_statement, clipped = (unplaced["of_which_placed_on_no_statement_therms_yr"],
                             unplaced["of_which_clipped_to_billed_therms_yr"])
    assert round(no_statement * 100) + round(clipped * 100) == round(
        unplaced["not_allocated_therms_yr"] * 100), unplaced
    clipped_dates = [_lifetime_long_date(d) for d in unplaced["clipped_statements"]]
    assert len(clipped_dates) > 1, clipped_dates
    clipped_on = (f"the statements dated {', '.join(clipped_dates[:-1])} and "
                  f"{clipped_dates[-1]},")
    residual_sentences = (
        f"The allocation places {unplaced['allocated_heating_therms_yr']:.2f} of the "
        f"regression's {unplaced['regression_heating_therms_yr']:g} heating therms/yr on "
        f"statements and leaves {unplaced['not_allocated_therms_yr']:.2f} with neither "
        f"conversion. Of those, {no_statement:.2f} reach no statement: a daily cap holds each "
        "day's heating to that day's metered therms less the floor. The other "
        f"{clipped:.2f} are clipped on {clipped_on} whose billed therms are all allocated "
        "already. No dollar value is determined for either part.</p>\n<p>Separately, the statements' printed charges of "
        f"${residual['printed_charges_usd']:,.2f} exceed the modeled joint gas saving of "
        f"${residual['modeled_joint_gas_saving_usd']:,.2f} by "
        f"${residual['residual_usd']:,.2f}/yr. That residual is the ${still_billed:,.2f} of "
        f"gas the both-converted state still bills, plus a ${printed_gap:,.2f} difference "
        "between the printed and modeled as-billed charges. It is not the value of the "
        "unallocated heating therms.")

    checks = [
        f"${wh['floor_savings_annual_usd']:,.2f}/yr",
        f"${e['uniform']['electric_cost_increase_usd']:,.2f}/yr",
        f"${headline['annual_net_savings_usd']:,.2f}/yr",
        f"${e['super_off_peak']['electric_cost_increase_usd']:,.2f}/yr",
        f"${e['on_peak']['electric_cost_increase_usd']:,.2f}/yr",
        f"{headline['low_install']['payback_years']} years",
        f"{headline['central_install']['payback_years']} years",
        f"{headline['high_install']['payback_years']} years",
        f"−${abs(fc['intercept_usd']):,.2f} ± ${fc['intercept_std_error_usd']:,.2f}",
        f"{hr['water_heater_code_load_a']} A",
        f"{seq['complete_transition_payback']['combined_install_usd']:,}",
        f"${seq['complete_transition_payback']['combined_annual_net_savings_usd']:,.2f}/yr",
        f"{seq['complete_transition_payback']['payback_years']}-year",
        f"${residual['residual_usd']:,.2f}/yr",
        f"{mb['furnace_payback_years']}-year",
        f"{mb['crossover_water_heater_share'] * 100:.1f}%",
    ]
    for value in checks:
        assert value in section, f"§10 all-electric-endgame section: {value!r} not found in it"

    assert hr["hard_blocker"] is True, (
        "the artifact's own hard_blocker must stay True for the report's "
        "panel-space-blocker claim to be honest -- if this ever flips, the "
        "report prose needs rewriting, not just this test")
    assert "only 1 free full-size space" in section or "1 free full-size space" in section, (
        "the report must state the panel-space hard blocker plainly")
    assert seq["fixed_charge_release_usd"] == 0.0, (
        "the report's own 'no fixed charge to release' framing depends on "
        "this artifact figure staying exactly zero")

    assert residual_sentences in section, (
        f"section 10 does not carry the residual statement {residual_sentences!r}")
    # Each appliance's STANDALONE payback (its saving as if it were the only
    # conversion). The report says meter release adds $0 to the furnace's, so
    # the artifact's with-credit and without-credit figures must agree.
    final = seq["final_step_alone_payback"]
    assert final["savings_basis"] == "standalone", final["savings_basis"]
    furnace_alone = final["by_final_step"]["furnace"]
    assert furnace_alone["with_fixed_charge_credit"]["payback_years"] == \
        furnace_alone["without_fixed_charge_credit"]["payback_years"], (
        "the report says meter release adds $0 to the standalone payback -- the "
        "artifact's with-credit and without-credit figures must agree")
    assert (f"a standalone payback of {furnace_alone['with_fixed_charge_credit']['payback_years']} "
            "years; meter release adds $0.") in section, (
        "section 10 no longer labels the furnace's standalone payback as standalone")
    # BOTH SEQUENCES, SYMMETRICALLY, AND NO ORDER. In each sequence the final
    # step is priced at its incremental saving; the two step savings must add
    # back to the joint saving, here by this file's own arithmetic in cents.
    ordered = seq["sequenced_step_paybacks"]
    assert seq["installation_order"] == ordered["installation_order"] == "not_determined"
    assert ordered["sequence_kind"] == "illustrative", ordered["sequence_kind"]
    joint_usd = seq["complete_transition_payback"]["combined_annual_net_savings_usd"]
    names = {"water_heater": "the water heater", "furnace": "the furnace"}
    assert sorted(ordered["by_order"]) == ["furnace_then_water_heater",
                                           "water_heater_then_furnace"]
    for record in ordered["by_order"].values():
        first_step, last_step = record["first_step"], record["final_step"]
        assert record["sequence"] == [first_step["step"], last_step["step"]]
        assert last_step["savings_basis"] == "incremental", last_step["savings_basis"]
        assert (round(first_step["annual_net_savings_usd"] * 100)
                + round(last_step["annual_incremental_net_savings_usd"] * 100)
                == round(joint_usd * 100)), "the two step savings do not add back to the joint saving"
        assert last_step["status"] == last_step["standalone_status"] == "payback", (
            "section 10 prints both paybacks in years; the artifact now records "
            f"{last_step['status']!r} and {last_step['standalone_status']!r}")
        assert abs(last_step["install_usd"] / last_step["annual_incremental_net_savings_usd"]
                   - last_step["payback_years"]) < 0.05 + 1e-9
        sentence = (f"If {names[last_step['step']]} follows {names[first_step['step']]}, its "
                    "incremental saving is "
                    f"${last_step['annual_incremental_net_savings_usd']:,.2f}/yr, for a "
                    f"final-step payback of {last_step['payback_years']} years; as the only "
                    "conversion, its standalone payback is "
                    f"{last_step['standalone_payback_years']} years.")
        assert sentence in section, f"section 10 does not carry the sequence sentence {sentence!r}"
        wrong = f"final-step payback of {last_step['standalone_payback_years']} years"
        assert wrong not in section, f"section 10 calls a standalone payback final-step: {wrong!r}"
    for wrong in ("final-step payback remains its standalone", "supports that installation order",
                  "The record supports"):
        assert wrong not in section, f"section 10 asserts an order or mislabels a payback: {wrong!r}"

    gap = round(headline["annual_net_savings_usd"]
               - aee["reconciliation"]["water_heater_vs_extended_results_gas_decomposition"]
               ["old_estimate_net_usd_yr"], 2)
    assert f"${abs(gap):,.2f}/yr" in section, (gap, "reconciliation gap not cited in prose")
    return ("the §10 water-heater / all-electric-endgame subsections match "
           "the live all_electric_endgame.json artifact")


def case_all_electric_paragraph_furnace_savings_matches_the_artifact():
    """Issue #109 round 3 (adversarial review, pass 3): the §10
    "Going all-electric" paragraph cites the furnace's own annual gas
    savings a SECOND time, independently of the main heat-pump-conversion
    subsection case above -- and that case's own regex deliberately stops
    right before this paragraph starts (it ends the section at "<p><b>Going
    all-electric"), so a re-based gas_savings_annual_usd drifted there
    silently: three rounds of fixes updated the main subsection's own
    citation but left this second one at the pre-#109 $483/yr for two
    commits before the third adversarial-review pass caught it. This
    pins the second citation independently so that gap can't reopen.
    Spans the lead paragraph plus the 1 consecutive <p> its split
    produced (issue #255)."""
    hpc = json.loads((ROOT / "data" / "heat_pump_conversion.json").read_text())
    if not hpc["applicable"]:
        raise SkipCase("household.has_gas is false")
    m = re.search(r"<p>The saved GR-Residential.*?</p>\s*<p>The modeled water-heater step.*?</p>", HTML, re.S)
    assert m, "the 'Going all-electric' paragraph was not found in index.html"
    rounded = round(hpc["gas_savings_annual_usd"])
    assert f"furnace step avoids about ${rounded}, before replacement electricity" in m.group(0), (
        f"the 'Going all-electric' paragraph's own furnace-savings citation "
        f"must match the live gas_savings_annual_usd ({rounded}), not a "
        f"stale copy from an earlier regeneration")
    return "the 'Going all-electric' paragraph's furnace gas-savings citation matches the live heat-pump artifact"


def case_monte_carlo_paragraph_matches_uncertainty_results():
    """issue #106: uncertainty_results.json had zero pinning cases despite
    the §6 Monte Carlo paragraph quoting its payback median/p10/p90 and
    10-yr NPV at two discount rates in running prose -- found only by an
    adversarial review pass re-deriving the numbers by hand during issue
    #89's own soil-slope fix, which shifted these exact figures and nothing
    caught it. Regex-extracts the prose's own numbers (not the other way
    around) so a stale hand-edit in either direction fails this."""
    ur = json.loads((ROOT / "data" / "uncertainty_results.json").read_text())
    m = ur["battery_marginal_only_full_model"]
    pb_re = re.search(
        r"battery-alone payback of ([\d.]+)-yr median \(p10–p90 "
        r"([\d.]+)–([\d.]+) yr\)", HTML)
    assert pb_re, "Monte Carlo payback median/p10/p90 sentence not found in index.html"
    median, p10, p90 = (float(x) for x in pb_re.groups())
    # round(..., 1) rather than exact ==: the artifact is written at 1dp
    # today, but this pin shouldn't start failing a legitimate regeneration
    # over unrelated float noise if that ever changes upstream (adversarial
    # review, issue #106).
    assert median == round(m["payback_median"], 1), (median, m["payback_median"])
    assert p10 == round(m["payback_p10"], 1), (p10, m["payback_p10"])
    assert p90 == round(m["payback_p90"], 1), (p90, m["payback_p90"])

    npv_re = re.search(
        r"10-yr NPV: \$([\d,]+) median at 4% discount, \$([\d,]+) at 7%", HTML)
    assert npv_re, "Monte Carlo 10-yr NPV sentence not found in index.html"
    npv_4pct, npv_7pct = (int(x.replace(",", "")) for x in npv_re.groups())
    assert npv_4pct == m["npv"]["4pct"]["10yr"]["median"], (
        npv_4pct, m["npv"]["4pct"]["10yr"]["median"])
    assert npv_7pct == m["npv"]["7pct"]["10yr"]["median"], (
        npv_7pct, m["npv"]["7pct"]["10yr"]["median"])
    return ("the §6 Monte Carlo paragraph's payback median/p10/p90 and "
            "10-yr NPV at 4%/7% all match uncertainty_results.json")


def _fmt_usd2(x):
    return f"${x:,.2f}"


def case_backup_endurance_table_matches_the_artifact():
    """issue #112: the §6 outage-endurance table is hand-written, not
    templated -- lock every cited hour/day figure against the live
    artifact so a regeneration can't silently drift them."""
    be_path = ROOT / "data" / "backup_endurance.json"
    assert be_path.exists(), f"{be_path} is committed public data and must exist"
    be = json.loads(be_path.read_text())

    heading = re.search(r'<h3(?: id="[^"]+")?>Outage endurance', HTML)
    assert heading, "missing outage-endurance heading"
    start = heading.start()
    end = HTML.index("</table>", start) + len("</table>")
    table_html = HTML[start:end]

    tr_re = re.compile(r"<tr[^>]*>(.*?)</tr>", re.S)
    td_re = re.compile(r"<td[^>]*>(.*?)</td>", re.S)
    tag_re = re.compile(r"<[^>]+>")

    def fmt_hours(h):
        h = int(h)
        if h % 24 == 0 and h >= 24:
            return f"{h // 24} d"
        return f"{h} h"

    rows = [m.group(1) for m in tr_re.finditer(table_html)][1:]  # skip <thead> row
    configs = [("IQ 5P", "IQ 5P"), ("IQ 10C", "IQ 10C"), ("PW3", "PW3"), ("PW3 + Exp", "PW3+Exp")]
    assert len(rows) == len(configs), f"expected {len(configs)} config rows, found {len(rows)}"

    for (label, key), row_html in zip(configs, rows):
        cells = [tag_re.sub("", c).strip() for c in td_re.findall(row_html)]
        assert len(cells) == 3, f"{label}: expected 3 cells, got {cells}"
        assert cells[0] == label, f"row order drifted: expected {label!r}, found {cells[0]!r}"
        t1, t2 = be[f"{key}|t1"], be[f"{key}|t2"]
        # issue #112 review: `in` is a bare substring check -- an
        # artifact median of "7 h" would also match a stale cell reading
        # "17 h". Require the duration at a word boundary so a stale digit
        # prefix/suffix can't slip through.
        median1 = re.escape(fmt_hours(t1["median_h"]))
        assert re.search(rf"(?<!\d){median1}(?!\d)", cells[1]), (
            f"{label} essentials cell {cells[1]!r} does not contain the artifact's "
            f"median ({fmt_hours(t1['median_h'])}) at a word boundary")
        assert cells[2] == fmt_hours(t2["median_h"]), (
            f"{label} house-minus-EV cell {cells[2]!r} != {fmt_hours(t2['median_h'])!r}")
        if key == "PW3":
            # issue #112 review: the percentile annotation was
            # searched across the whole table, so it could pass even if
            # moved onto a different config's row. Bind it to PW3's own
            # essentials cell specifically.
            pw3_p10 = be["PW3|t1"]["p10_h"]
            assert f"({pw3_p10} h at the 10th percentile)" in cells[1], (
                f"PW3's p10_h ({pw3_p10}) percentile annotation not found in PW3's own "
                f"essentials cell {cells[1]!r}")
    return "the §6 outage-endurance table's hour/day figures match the live backup_endurance artifact"


def case_battery_plan_matrix_table_matches_the_artifact():
    """issue #112: the §4 battery×plan matrix table and its canonical
    cross-check paragraph are hand-written, not templated -- lock every
    cited dollar figure against the live artifact."""
    bpm_path = ROOT / "data" / "battery_plan_matrix.json"
    assert bpm_path.exists(), f"{bpm_path} is committed public data and must exist"
    bpm = json.loads(bpm_path.read_text())
    plans = bpm["plans"]

    start = HTML.index('<h2 id="s4">')
    table_end = HTML.index("</table>", start) + len("</table>")
    table_html = HTML[start:table_end]
    tr_re = re.compile(r"<tr[^>]*>(.*?)</tr>", re.S)
    td_re = re.compile(r"<td[^>]*>(.*?)</td>", re.S)
    tag_re = re.compile(r"<[^>]+>")
    rows = [m.group(1) for m in tr_re.finditer(table_html)][1:]
    plan_order = ["EV-TOU-5", "EV-TOU-2", "TOU-ELEC"]
    assert len(rows) == len(plan_order), f"expected {len(plan_order)} plan rows, found {len(rows)}"
    for plan, row_html in zip(plan_order, rows):
        cells = [tag_re.sub("", c).strip() for c in td_re.findall(row_html)]
        assert cells[0] == plan, f"row order drifted: expected {plan!r}, found {cells[0]!r}"
        p = plans[plan]
        assert cells[1] == _fmt_usd(p["no_battery"]), (plan, "no_battery", cells[1])
        assert cells[2] == _fmt_usd(p["with_battery"]), (plan, "with_battery", cells[2])
        assert cells[3] == f"{_fmt_usd(p['battery_value'])}/yr", (plan, "battery_value", cells[3])

    # issue #112 adversarial review: the canonical-crosscheck prose
    # sentence lives in the <p class="small"> right AFTER the table, not
    # inside it -- searching the whole HTML document for these bare dollar
    # figures (as an earlier version of this case did) would still pass if
    # that entire crosscheck sentence were deleted, since $4,904/$2,328 are
    # also cited elsewhere in the report (e.g. §11's own baseline-bill
    # figure). Bound the search to the crosscheck paragraph specifically.
    crosscheck_start = HTML.index('<p class="small">', table_end)
    crosscheck_end = HTML.index("</p>", crosscheck_start) + len("</p>")
    crosscheck_html = HTML[crosscheck_start:crosscheck_end]
    cc = bpm["canonical_crosscheck_ev_tou_5"]
    assert f"${cc['no_battery']:,}" in crosscheck_html, (
        f"cross-check no_battery {cc['no_battery']} not cited in the §4 crosscheck paragraph")
    assert f"${cc['battery_value']:,}/yr" in crosscheck_html, (
        f"cross-check battery_value {cc['battery_value']} not cited in the §4 crosscheck paragraph")
    return "the §4 battery×plan matrix table and its canonical cross-check figures match battery_plan_matrix.json"


def _s3_plan_table_rows():
    """[(plan, [cell texts])] for §3's rate-plan table, header row dropped.

    The plan name is the leading run of tariff characters, so the first cell's
    reader-facing decoration comes off: "EV-TOU-5 ✓ current" and the footnoted
    "TOU-DR-P*" both name a plan the artifacts price."""
    start = HTML.index('<h2 id="s3">')
    table_end = HTML.index("</table>", start) + len("</table>")
    table_html = HTML[start:table_end]
    tag_re = re.compile(r"<[^>]+>")
    rows = []
    for m in re.finditer(r"<tr[^>]*>(.*?)</tr>", table_html, re.S):
        cells = [htmlmod.unescape(tag_re.sub("", c)).strip()
                 for c in re.findall(r"<td[^>]*>(.*?)</td>", m.group(1), re.S)]
        if cells:
            rows.append((re.match(r"[A-Za-z0-9-]+", cells[0]).group(0), cells))
    return rows


def case_plan_and_battery_margins_match_their_artifacts():
    """The report's plan MARGINS -- §3's "vs. current" column, §0's
    runner-up line and §4's conclusion sentence -- against the two artifacts
    that price them (issue #141).

    Every one of these is a DIFFERENCE the prose computes by hand between two
    artifact levels, and nothing checked them. The sibling cases above pin the
    LEVELS in both tables, so when 28daa97 re-based both artifacts the levels
    were updated and all seven differences were not: each still reconciled to
    the cent against the superseded generation, which is exactly why they read
    as deliberate rather than stale. Differences are what CLAUDE.md prefers to
    quote, so they are what this pins.

    Nothing here is hardcoded: the margins are computed from the artifacts and
    the base plan is read off the row the report itself marks class="win", so
    a household on another plan is measured against its own base.
    """
    plan_rows = list(csv.DictReader(
        (ROOT / "data" / "plan_results.csv").read_text().splitlines()))
    cea = {r["plan"]: float(r["total"]) for r in plan_rows if r["provider"] == "CEA"}
    bpm = json.loads((ROOT / "data" / "battery_plan_matrix.json").read_text())["plans"]

    # THE TWO ARTIFACTS' no-battery columns, cross-checked before either is
    # used to judge the prose. Case: SAME QUANTITY, INDEPENDENTLY COMPUTED --
    # not one derived from the other, and not two scenarios. Evidence:
    # analysis/battery_plan_matrix.py re-bills the year itself (bill_plan(),
    # its own published-rate-table engine) and then asserts its own result
    # against plan_results.csv at `abs(no_b - ref[plan]) < 1.0`, reading ref
    # from the provider == "CEA" rows; it stores round(no_b) for display AND
    # round(no_b * 100) as no_battery_cents (issue #177). This pin reads the
    # CENTS, so no whole-dollar rounding enters it: each cell may sit up to
    # $1.00 (the generator's own tie-out tolerance) plus half a cent (the
    # cents rounding) from the CSV, and a DIFFERENCE of two such cells up to
    # $2.00 plus one cent. It was $3.00 while the only stored copy was the
    # whole-dollar cell. Anything past that is the two generators actually
    # disagreeing, not float noise, so it fails here rather than being
    # averaged over.
    base_plan = None
    for plan, cells in _s3_plan_table_rows():
        assert plan in cea, f"§3 prices {plan!r}, which is not in plan_results.csv"
        assert cells[1] == _fmt_usd(cea[plan]), (
            f"§3's {plan} level cell {cells[1]} is not plan_results.csv's "
            f"{_fmt_usd(cea[plan])}")
        if cells[3] == "—":
            assert base_plan is None, "§3 marks more than one plan as the current one"
            base_plan = plan
    assert base_plan, '§3 has no "—" row naming the household\'s current plan'

    for plan in bpm:
        assert plan in cea, f"battery_plan_matrix.json prices {plan!r}, absent from the CSV"
        if plan == base_plan:
            continue
        csv_margin = cea[plan] - cea[base_plan]
        bpm_margin = (bpm[plan]["no_battery_cents"]
                      - bpm[base_plan]["no_battery_cents"]) / 100
        assert abs(csv_margin - bpm_margin) <= 2.0 + 0.01, (
            f"plan_results.csv and battery_plan_matrix.json disagree about {plan}'s "
            f"no-battery margin over {base_plan}: ${csv_margin:,.2f} vs "
            f"${bpm_margin:,.2f} -- past the $2.01 two of the generator's own $1.00 "
            "tie-outs and two cents roundings allow")

    # §3's "vs. current" column, every row. Tolerance $1.00 and not exact
    # equality because the column may legitimately be written either as
    # round(a - b) or as the difference of the two rounded cells beside it,
    # which differ by at most a dollar; every stale value this case exists to
    # catch was $2-$9 out, well clear of that.
    checked = 0
    for plan, cells in _s3_plan_table_rows():
        if plan == base_plan:
            continue
        printed = float(cells[3].lstrip("+$").replace(",", ""))
        exact = cea[plan] - cea[base_plan]
        assert abs(printed - exact) <= 1.0, (
            f"§3's 'vs. current' cell for {plan} prints +${printed:,.0f} against "
            f"plan_results.csv's ${exact:,.2f}")
        checked += 1
    assert checked >= 5, f"only {checked} margin cells found in §3's table"

    # §4's conclusion sentence, which quotes the same margin at BOTH battery
    # states for every rival in the matrix. Bounded to that paragraph: these
    # are bare dollar figures, and searching the whole document would let the
    # sentence be deleted outright and still pass.
    s4 = HTML.index('<h2 id="s4">')
    concl_start = HTML.index("<p><b>Conclusion:</b>", s4)
    conclusion = HTML[concl_start:HTML.index("</p>", concl_start)]
    quoted = []
    s4_printed = {}
    for plan in bpm:
        if plan == base_plan:
            continue
        for column in ("no_battery", "with_battery"):
            margin = bpm[plan][column] - bpm[base_plan][column]
            assert _fmt_usd(margin) in conclusion, (
                f"§4's conclusion does not quote {plan}'s {column} margin over "
                f"{base_plan}, {_fmt_usd(margin)}: {conclusion}")
            quoted.append(_fmt_usd(margin))
        # The FIGURE §4 actually prints for this plan's no-battery margin --
        # the first dollar amount after the plan's name, which is the "from
        # ~$X/yr" of "over TOU-ELEC from ~$1,474 to ~$2,785". Read separately
        # from the presence checks above because those ask whether the
        # artifact's number is somewhere in the sentence; the comparison below
        # asks what the READER is shown.
        m = re.search(re.escape(plan) + r"[^$]*\$([\d,]+)", conclusion)
        assert m, (f"§4's conclusion names {plan} with no dollar figure after it, so its "
                   f"no-battery margin cannot be compared with §3's: {conclusion}")
        s4_printed[plan] = float(m.group(1).replace(",", ""))

    # THE TWO PUBLISHED MARGINS AGAINST EACH OTHER (issue #141 review round 3,
    # finding 4). Everything above pins each section to its OWN artifact --
    # §3 to plan_results.csv within $1.00, §4 to battery_plan_matrix.json by
    # exact string -- and separately allows the two artifacts to sit $3.00
    # apart. Those three tolerances compose: §3 could print +$961 and §4
    # ~$963 for the same EV-TOU-2 no-battery margin, in adjacent sections,
    # and every assertion above would pass. What the reader compares is the
    # two PRINTED figures, so they are compared here directly.
    #
    # $1.00, not $3.00: the generators' own tie-out allowance is a licence for
    # the two ARTIFACTS to differ, never a licence to print two different
    # numbers at one reader for one quantity (CLAUDE.md section 3). All that
    # is allowed between the two published figures is the dollar their two
    # roundings can each be out by. If a regeneration ever pushes the
    # artifacts far enough apart to break this, the remedy is to source both
    # sections from one artifact, not to widen the bound.
    s3_printed = {plan: float(cells[3].lstrip("+$").replace(",", ""))
                  for plan, cells in _s3_plan_table_rows() if cells[3] != "—"}
    agreed = []
    for plan, printed4 in sorted(s4_printed.items()):
        assert plan in s3_printed, (
            f"§4's conclusion quotes a margin for {plan}, which §3's table does not price "
            f"-- the two sections' margins cannot be reconciled")
        assert abs(s3_printed[plan] - printed4) <= 1.0, (
            f"§3 prints {plan}'s margin over {base_plan} as ${s3_printed[plan]:,.0f} and "
            f"§4 prints the same margin as ${printed4:,.0f}: two adjacent sections showing "
            f"one reader two different figures for one quantity")
        agreed.append(f"{plan} ${printed4:,.0f}")

    # §0's runner-up line, the same no-battery margin one section earlier.
    # Picked on the cents (issue #177): two rivals rounding to the same dollar
    # would otherwise be settled by key order. The margin quoted is still the
    # difference of the whole-dollar cells, which is what section 0 prints.
    runner_up = min((p for p in bpm if p != base_plan),
                    key=lambda p: bpm[p]["no_battery_cents"])
    s0 = HTML[HTML.index('<h2 id="s0">'):HTML.index('<h2 id="s1">')]
    margin0 = _fmt_usd(bpm[runner_up]["no_battery"] - bpm[base_plan]["no_battery"])
    assert margin0 in s0, (
        f"§0 does not quote the {margin0}/yr margin over the runner-up {runner_up}")

    return (f"§3's {checked} 'vs. current' cells, §4's conclusion ({', '.join(quoted)}) "
            f"and §0's {margin0} runner-up margin are all the margins their artifacts "
            f"price over {base_plan}, the two artifacts agree on the no-battery ones, and "
            f"§3 and §4 print the reader the same figure for each ({', '.join(agreed)})")


def case_battery_hardware_sizing_table_matches_battery_sim_artifact():
    """issue #112: the §6 on-peak-only simulation table is
    hand-written, not templated -- lock its four cited configs' kWh/kW and
    savings-per-year figures against the live artifact."""
    bs_path = ROOT / "data" / "battery_sim.json"
    assert bs_path.exists(), f"{bs_path} is committed public data and must exist"
    bs = {row["config"]: row for row in json.loads(bs_path.read_text())}

    start = HTML.index("<h3>On-peak-only simulation (current behavior)")
    end = HTML.index("</table>", start) + len("</table>")
    table_html = HTML[start:end]
    tr_re = re.compile(r"<tr[^>]*>(.*?)</tr>", re.S)
    td_re = re.compile(r"<td[^>]*>(.*?)</td>", re.S)
    tag_re = re.compile(r"<[^>]+>")
    rows = [m.group(1) for m in tr_re.finditer(table_html)][1:]

    labels = [("1× Enphase IQ 5P", "1x Enphase IQ 5P"),
              ("1× Enphase IQ 10C", "1x Enphase IQ 10C"),
              ("1× Tesla PW3", "1x Tesla Powerwall 3"),
              ("PW3 + Expansion", "PW3 + 1 Expansion")]
    assert len(rows) == len(labels), f"expected {len(labels)} config rows, found {len(rows)}"

    def fmt_kwh(v):
        return str(int(v)) if v == int(v) else str(v)

    for (row_label, json_key), row_html in zip(labels, rows):
        cells = [tag_re.sub("", c).strip() for c in td_re.findall(row_html)]
        assert cells[0] == row_label, f"row order drifted: expected {row_label!r}, found {cells[0]!r}"
        row = bs[json_key]
        expected_kwh_kw = f"{fmt_kwh(row['usable_kwh'])} / {round(row['power_kw'], 1)}"
        assert cells[1] == expected_kwh_kw, (row_label, cells[1], expected_kwh_kw)
        assert cells[2] == _fmt_usd(row["net_annual_savings"]), (row_label, cells[2])
    return "the §6 on-peak-only table's kWh/kW and savings figures match battery_sim.json"


def case_bill_decomposition_finding_matches_the_artifact():
    """issue #112: the §10 '$48.25 became $398.56' finding is hand-written,
    not templated -- lock its two bill totals and the applied-NEM-credit
    swing that drives them against the live artifact.

    Issue #112 adversarial review (round 2): an earlier version of
    this case abs()'d both NEM-credit values and checked their presence
    anywhere in the whole finding block -- it could not tell base_usd from
    current_usd, or a credit from a charge, so REVERSING the row
    ("-128.39 -> -5.06" printed as "-5.06 -> -128.39") or flipping both
    signs positive still passed. Parses the actual table row -- the same
    "applied NEM generation credit" row -- and asserts its cells in their
    real signed, ordered form."""
    bd_path = ROOT / "data" / "bill_decomposition.json"
    assert bd_path.exists(), f"{bd_path} is committed public data and must exist"
    bd = json.loads(bd_path.read_text())
    base, current = bd["periods"]["base"], bd["periods"]["current"]
    nem = next(t for t in bd["non_energy_bridge"] if t["term"] == "applied_nem_generation_credit")

    start = HTML.index('<div class="finding" id="statement-pair">')
    end = HTML.index("</div>", start) + len("</div>")
    section = HTML[start:end]

    # issue #112 review: two separate presence checks don't enforce
    # DIRECTION -- "$398.56 became $48.25" would satisfy both equally.
    # Joined into the ordered "A $X ... became $Y" claim the report prints.
    assert (f"The early-summer bill rises from {_fmt_usd2(base['current_charges'])} to "
            f"{_fmt_usd2(current['current_charges'])}") in section, (
        "the ordered 'A $base became $current' claim not found -- bill totals may be "
        "reversed or stale")

    def fmt_signed_bare(v):
        return f"−{abs(v):.2f}" if v < 0 else f"{v:.2f}"

    tr_re = re.compile(r"<tr>\s*<td>applied NEM generation credit</td>\s*<td>([^<]+)</td>\s*<td>([^<]+)</td>\s*</tr>")
    m = tr_re.search(section)
    assert m, "the 'applied NEM generation credit' table row was not found in its expected form"
    quantity_cell, change_cell = m.group(1), m.group(2)
    expected_quantity = f"{fmt_signed_bare(nem['base_usd'])} → {fmt_signed_bare(nem['current_usd'])}"
    assert quantity_cell == expected_quantity, (
        f"applied NEM generation credit row: expected {expected_quantity!r}, found {quantity_cell!r} "
        "-- base_usd/current_usd may be reversed, sign-flipped, or stale")
    expected_change = f"+{nem['change_usd']:.2f}" if nem["change_usd"] >= 0 else fmt_signed_bare(nem["change_usd"])
    assert change_cell == expected_change, (
        f"applied NEM generation credit row: expected change {expected_change!r}, found {change_cell!r}")
    return "the §10 bill-decomposition finding's dollar figures, including the signed/ordered NEM-credit row, match bill_decomposition.json"


def case_carbon_dispatch_tradeoff_paragraph_matches_the_artifact():
    """issue #112: the §13 cost-vs-carbon dispatch tradeoff paragraph is
    hand-written, not templated -- lock every cited figure (thresholds,
    per-policy CO2/savings, the tradeoff penalties, and the union policy's
    comparison ratios) against the live artifact.
    Spans the lead paragraph plus the 5 consecutive <p>s its split
    produced (issue #255)."""
    cdt_path = ROOT / "data" / "carbon_dispatch_tradeoff.json"
    assert cdt_path.exists(), f"{cdt_path} is committed public data and must exist"
    cdt = json.loads(cdt_path.read_text())
    th = cdt["threshold"]
    base = cdt["baseline"]
    A, B, C = cdt["policies"]["A_cost_min"], cdt["policies"]["B_carbon_min"], cdt["policies"]["C_union"]
    tr = cdt["tradeoff"]
    rca = cdt["run_c_analysis"]

    m = re.search(r"<p>The price-aware battery policy used in.*?</p>(?:\s*<p>.*?</p>){5}", HTML, re.S)
    assert m, "§13 carbon-vs-cost dispatch paragraph not found in index.html"
    para = m.group(0)

    b_vs_c_gap_kg = round(B["co2_avoided_vs_baseline_kg"] - C["co2_avoided_vs_baseline_kg"], 1)
    ratio_c_vs_b = round(C["savings_vs_baseline_usd"] / B["savings_vs_baseline_usd"], 1)
    c_pct_of_a = round(C["savings_vs_baseline_usd"] / A["savings_vs_baseline_usd"] * 100)

    # issue #112 adversarial review, round 3: an earlier version of
    # this case checked each formatted value's presence ANYWHERE in the
    # paragraph -- five of these values share the identical "X kg/yr" shape
    # (policy A's/B's/C's own avoided-CO2 figures, the cost-penalty-of-clean
    # figure, and the B-vs-C gap), so swapping e.g. policy B's 244.1 with
    # policy C's 181.1 left every check satisfied despite publishing the
    # wrong figure against the wrong policy. Anchored to sequential,
    # document-ordered preceding phrases (as case_reprice_by_vintage_note_
    # matches_the_artifact does above) so each value is tied to its own
    # clause, not just present somewhere in a paragraph this dense.
    # issue #112 /review: abs() drops the sign, so the check below only
    # pinned the magnitude, not the "above"/"below" direction word that
    # carries this paragraph's actual conclusion (cost-dispatch EMITS MORE
    # than the no-battery baseline) -- a flipped direction word would still
    # pass. Bound to the direction the artifact's own sign implies.
    a_direction = "increase" if A["co2_avoided_vs_baseline_kg"] < 0 else "decrease"
    checks = [
        ("price-aware policy gives", f"{A['net_co2_kg']:,.1f} kg CO₂ per year net versus {base['net_co2_kg']:,.1f} without a battery"),
        ("full-precision", f"{a_direction} is {abs(A['co2_avoided_vs_baseline_kg']):.1f} kg"),
        ("clean/dirty split is", f"{round(th['target_clean_frac'] * 100, 1)}%/{round(th['target_dirty_frac'] * 100, 1)}%"),
        ("Its", f"{th['kg_per_mwh']:.1f} and {round(th['discharge_kg_per_mwh'], 1)} kg/MWh charge/discharge thresholds"),
        ("That policy avoids", f"{B['co2_avoided_vs_baseline_kg']:.1f} kg per year net but saves only {_fmt_usd2(B['savings_vs_baseline_usd'])}"),
        ("cost-focused policy's", _fmt_usd2(A['savings_vs_baseline_usd'])),
        ("saving given up is", f"{_fmt_usd2(tr['cost_penalty_of_clean_policy_usd'])}/yr"),
        ("or", f"{round(tr['cost_penalty_of_clean_policy_usd_per_kwh_cycled'] * 100, 1)}¢ per kWh cycled"),
        ("cost-focused policy adds", f"{tr['co2_penalty_of_cheap_policy_kg']:.1f} kg net"),
        ("carbon-focused policy, or", f"{round(tr['co2_penalty_of_cheap_policy_kg_per_kwh_cycled'], 3)} kg per kWh cycled"),
        ("It saves", f"{_fmt_usd2(C['savings_vs_baseline_usd'])}/yr, {c_pct_of_a}%"),
        ("while avoiding", f"{C['co2_avoided_vs_baseline_kg']:.1f} kg net"),
        ("stated", f"{round(rca['meaningful_threshold_pct'] * 100)}%-on-both-metrics"),
        ("within", f"{round(rca['pct_diff_co2_vs_b'] * 100, 1)}%"),
        ("It gives up", f"{b_vs_c_gap_kg:.1f} kg"),
        ("recover about", f"{ratio_c_vs_b} times"),
        ("runs cycle", f"{round(A['kwh_cycled_thru']):,} and {round(B['kwh_cycled_thru']):,} kWh/yr respectively"),
        ("agrees with the", f"{_fmt_usd2(A['savings_vs_baseline_usd'])}/${cdt['cross_check']['run_a_computed_save_usd']:,}"),
    ]
    cursor = 0
    for anchor, value in checks:
        anchor_idx = para.find(anchor, cursor)
        assert anchor_idx != -1, f"§13 carbon-dispatch-tradeoff paragraph: anchor phrase {anchor!r} not found (in order) after position {cursor}"
        window = para[anchor_idx:anchor_idx + 100]
        assert value in window, (
            f"§13 carbon-dispatch-tradeoff paragraph: {value!r} not found within 100 chars "
            f"after anchor {anchor!r} -- either drifted from its own artifact field or been "
            f"swapped with a same-shaped sibling figure")
        cursor = anchor_idx + len(anchor)
    return "the §13 carbon-vs-cost dispatch paragraph matches carbon_dispatch_tradeoff.json"


def case_tornado_battery_sensitivity_matches_extended_results():
    """issue #112: the §6 payback-sensitivity (tornado) sentence is
    hand-written, not templated -- lock its base payback and all four
    levers' swing years against the live artifact."""
    er_path = ROOT / "data" / "extended_results.json"
    assert er_path.exists(), f"{er_path} is committed public data and must exist"
    er = json.loads(er_path.read_text())
    tb = er["tornado_battery"]

    m = re.search(r"<p class=\"small\"><b>Payback sensitivity \(tornado\).*?</p>", HTML, re.S)
    assert m, "§6 tornado payback-sensitivity sentence not found in index.html"
    para = m.group(0)

    checks = [
        f"{tb['base_payback_yr']}-yr base",
        f"{tb['levers']['dispatch_policy']['swing_yr']}-yr swing",
        # issue #112 adversarial review, self-swept: three bare "(N)"/
        # "(N yr)" swing values with no lever name of their own baked in
        # would still pass if reordered among the three levers. Joined
        # into the one ordered "install cost (A yr), escalation (B), and
        # EV-fix (C)" clause the report actually prints.
        (f"the install cost ({tb['levers']['install_cost']['swing_yr']} yr), "
         f"rate escalation ({tb['levers']['escalation_5yr_avg']['swing_yr']}), and "
         f"the EV-fix interaction ({tb['levers']['post_behavior']['swing_yr']})"),
    ]
    for value in checks:
        assert value in para, f"§6 tornado sentence: {value!r} not found in it"
    return "the §6 tornado payback-sensitivity sentence matches extended_results.json's tornado_battery"


def case_ev_fleet_fuel_cost_matches_extended_results():
    """issue #112: the §9 EV-fleet fuel-cost paragraph and its supercharging
    upper-bound bullet are hand-written, not templated -- lock every cited
    dollar and kWh figure against the live artifact."""
    er_path = ROOT / "data" / "extended_results.json"
    assert er_path.exists(), f"{er_path} is committed public data and must exist"
    er = json.loads(er_path.read_text())
    ed = er["electrification_dividend"]
    sc = er["supercharge_delta"]

    m = re.search(r"<p>The gasoline comparison uses.*?</p>(?:\s*<p>.*?</p>){2}", HTML, re.S)
    assert m, "§9 electrification-dividend paragraph not found in index.html"
    para = m.group(0).replace("<code>", "").replace("</code>", "")
    checks = [
        f"costs an estimated {_fmt_usd(ed['total_ev_fuel_cost'])}/yr",
        f"Home charging contributes {_fmt_usd(ed['home_ev_cost_current_rates'])} for {ed['home_ev_kwh']:,} kWh at current rates",
        f"Supercharging contributes {_fmt_usd(ed['supercharge_cost_est'])} for {ed['supercharge_kwh']:,} kWh at about ${sc['sc_price_est']:.2f} per kWh",
        f"costs an estimated {_fmt_usd(ed['gas_counterfactual_cost'])}/yr",
        (f"about {_fmt_usd(ed['dividend_yr'])}/yr in fuel savings. With home charging fully in super-off-peak, "
         f"modeled home charging cost falls to {_fmt_usd(ed['home_ev_cost_if_all_sop'])} and estimated fuel savings rise to about "
         f"{_fmt_usd(ed['dividend_yr_post_fix'])}/yr"),
    ]
    for value in checks:
        assert value in para, f"§9 electrification-dividend paragraph: {value!r} not found in it"

    m2 = re.search(r"<li><b>Supercharging shift.*?</li>", HTML, re.S)
    assert m2, "§9 supercharging-shift bullet not found in index.html"
    bullet = m2.group(0)
    assert f"{sc['sc_kwh']:,} kWh/yr" in bullet, "supercharge_delta.sc_kwh not cited in the bullet"
    assert f"≤{_fmt_usd(sc['full_shift_value_yr'])}/yr" in bullet, (
        "supercharge_delta.full_shift_value_yr not cited in the bullet")
    return "the §9 EV-fleet fuel-cost paragraph and supercharging bullet match extended_results.json"


def case_gas_hdd_decomposition_matches_extended_results():
    """issue #112: the §9 HDD gas-decomposition paragraph is hand-written,
    not templated -- lock its floor/slope regression figures against the
    live artifact.
    Spans the lead paragraph plus the 1 consecutive <p> its split
    produced (issue #255)."""
    er_path = ROOT / "data" / "extended_results.json"
    assert er_path.exists(), f"{er_path} is committed public data and must exist"
    er = json.loads(er_path.read_text())
    gd = er["gas_decomposition"]
    # SKIP, not KeyError (issue #146). extended_findings.py publishes this
    # section as an explicit not_applicable stub when household.has_gas is
    # false, so a gasless checkout reaches here with no floor_therms_day to
    # index. Fourth case in this file gated on the same flag.
    if gd.get("not_applicable"):
        raise SkipCase("household.has_gas is false")

    m = re.search(r"<p>The gas regression uses.*?</p>(?:\s*<p>.*?</p>){1}", HTML, re.S)
    assert m, "§9 HDD gas-decomposition paragraph not found in index.html"
    para = m.group(0)
    # issue #112 adversarial review, self-swept: floor_therms_day/annual_
    # floor_therms, slope_therms_per_hdd/annual_heating_therms, and
    # heating_gas_cost_yr/hpwh_saving_yr are each a same-shaped pair (both
    # "N therms/yr", or both "~$N/yr") that would still pass if swapped
    # within their own pair. Joined into the ordered clauses the report
    # actually prints.
    checks = [
        f"floor of {gd['floor_therms_day']} therms per day, or {gd['annual_floor_therms']} per year",
        (f"heating slope is {gd['slope_therms_per_hdd']} therms per heating-degree-day, or {gd['annual_heating_therms']} therms/yr, "
         f"valued at about {_fmt_usd(gd['heating_gas_cost_yr'])}/yr"),
        f"midday-timer calculation gives about ${gd['hpwh_saving_yr']:,} annual water-heater savings",
    ]
    for value in checks:
        assert value in para, f"§9 HDD gas-decomposition paragraph: {value!r} not found in it"
    return "the §9 HDD gas-decomposition paragraph matches extended_results.json's gas_decomposition"


def case_nbt_flat_credit_sensitivity_matches_the_artifacts():
    """issue #112: the §13 NBT-2039 flat-credit-sensitivity paragraph is
    hand-written, not templated -- lock its real-hourly figure (from
    nem3_grandfathering.json) and its flat 3/5/8¢ bracket (from
    extended_results.json's nbt_2039) against the live artifacts.
    Spans the lead paragraph plus the 3 consecutive <p>s its split
    produced (issue #255)."""
    er_path = ROOT / "data" / "extended_results.json"
    n3_path = ROOT / "data" / "nem3_grandfathering.json"
    assert er_path.exists(), f"{er_path} is committed public data and must exist"
    assert n3_path.exists(), f"{n3_path} is committed public data and must exist"
    er = json.loads(er_path.read_text())
    n3 = json.loads(n3_path.read_text())
    nbt = er["nbt_2039"]
    real_hourly = n3["battery_marginal_reconciliation_vs_nbt_2039"]["battery_marginal_real_hourly_usd_yr"]["NBT26"]

    m = re.search(r"<p>The NBT battery comparison uses.*?</p>(?:\s*<p>.*?</p>){5}", HTML, re.S)
    assert m, "§13 NBT-2039 flat-credit-sensitivity paragraph not found in index.html"
    para = m.group(0)

    v3c = nbt["battery_marginal_under_nbt"]["3c"]["battery_marginal_yr"]
    v5c = nbt["battery_marginal_under_nbt"]["5c"]["battery_marginal_yr"]
    v8c = nbt["battery_marginal_under_nbt"]["8c"]["battery_marginal_yr"]
    checks = [
        (f"At 2026 NBT prices, the same dispatch adds {_fmt_usd2(real_hourly['battery_marginal_usd_yr'])} annual battery savings "
         f"versus ${nbt['battery_marginal_under_nem2']:,} under NEM 2.0"),
        f"${v8c:,} to ${v3c:,} range",
        f"${v3c:,} at 3¢",
        f"${v5c:,} at 5¢",
        f"${v8c:,} at 8¢",
    ]
    for value in checks:
        assert value in para, f"§13 NBT-2039 flat-credit-sensitivity paragraph: {value!r} not found in it"
    return "the §13 NBT-2039 flat-credit-sensitivity paragraph matches nem3_grandfathering.json and extended_results.json"


def case_extra_results_cleaning_cadence_matches_the_artifact():
    """The frozen cadence block cannot support an unqualified purchase verdict."""
    section = HTML[HTML.index('<h2 id="s12"'):HTML.index('<h2 id="s13"')]
    assert "extra_results.json" in section and "lack a reproduced calculation" in section
    assert "optimal date" in section and "establishes neither" in section
    for unsupported in ("$7–52", "350–450", "approximately paid for itself", "bi-annual is not justified"):
        assert unsupported not in section, unsupported
    return "the cleaning section labels the frozen estimate and excludes unsupported purchase conclusions"


def case_extra_results_trueup_ledger_matches_the_artifact():
    """issue #112: the §13 true-up ledger cross-check sentence is
    hand-written, not templated -- lock its charges/credits/net figures
    against the live artifact."""
    xr_path = ROOT / "data" / "extra_results.json"
    assert xr_path.exists(), f"{xr_path} is committed public data and must exist"
    xr = json.loads(xr_path.read_text())
    tu = xr["trueup"]

    m = re.search(r"The archived October 2025 year-to-date NEM ledger amounts are arithmetically "
                  r"consistent:.*?\.(?=\s|<)", HTML, re.S)
    assert m, "§13 true-up ledger cross-check sentence not found in index.html"
    sentence = m.group(0)
    assert f"{_fmt_usd2(tu['charges'])} charges" in sentence, "trueup.charges not cited"
    assert f"{_fmt_usd2(tu['credits'])} credits" in sentence, "trueup.credits not cited"
    assert f"equals {_fmt_usd2(tu['net'])}" in sentence, "trueup.net not cited"
    return "the §13 true-up ledger cross-check sentence matches extra_results.json's trueup"


# ---------------------------------------------------------------------------
# THE ALWAYS-ON FLOOR, ONE ARTIFACT, THREE SECTIONS (issue #140).
#
# This report prices the household's overnight always-on load in three places
# -- the §0 bottom-line item, the §9 honesty note and the §13 decomposition --
# and the archive holds THREE artifacts that each carry a figure for it. Only
# data/quiet_night_floor.json can back a published one: extra_results.json's
# phantom key has no generator anywhere in this repo's history, and
# deep_results.json's is generated but states that load's energy and no price
# at all -- it used to price it at a hardcoded flat $0.20/kWh against an
# hour-weighted all-in import rate of about $0.375/kWh, and issue #172 deleted
# the field rather than reprice it. Both are labelled superseded workpapers in
# TECHNICAL.md §3.5/§3.11.
#
# The pair of cases below is what stops that split from reopening. The first
# pins §13's own figures to the artifact; the second pins the three sections to
# EACH OTHER through it, which is the property that actually failed before --
# every individual figure was traceable to some artifact, and the report still
# published two different costs for one load two sections apart.
#
# EVERY EXPECTED STRING IS BUILT FROM THE ARTIFACT. The version of this case
# that issue #140 replaced carried "44" inside its own locating regex, so the
# night count it claimed to check was the one thing it could not fail on.
# Nothing here is a literal from the data.
# ---------------------------------------------------------------------------
def _night_floor_artifact():
    path = ROOT / "data" / "quiet_night_floor.json"
    assert path.exists(), f"{path} is committed public data and must exist"
    return json.loads(path.read_text())


def _night_floor_published_figures():
    """The figures every section that prices this load must agree on, exactly
    as report_tokens.py's NIGHT_FLOOR_* formulas render them.

    The energy is floor_kw_priced x hours, not median_kw x hours: the priced
    floor is what both dollar figures were computed from (it is round(median,
    4) in the generator), so building the kWh off the other field would let
    the energy and the cost drift apart on a re-run.

    The sensitivity rate is a bare dollar amount, deliberately. The three
    sections phrase it three ways ("the first 100 W ... is worth about $X/yr",
    "about $X/yr for the first 100 W removed", "priced as the first 100 W off
    the floor as measured"), and asserting one sentence shape across all three
    would fail on correct prose while catching no wrong figure. What must
    agree section to section is the VALUE."""
    doc = _night_floor_artifact()
    nf, pr = doc["night_floor"], doc["pricing"]
    sens = doc["sensitivity_per_100w"]
    return {
        "floor": f"{nf['median_kw']:,.2f} kW",
        "energy": f"{pr['floor_kw_priced'] * nf['nights_total'] * 24:,.0f} kWh/yr",
        "price map cost": f"${pr['method_a_price_map']['total_usd']:,.0f}",
        "re-bill cost": f"${pr['method_b_rebill']['total_usd']:,.0f}",
        "sensitivity rate": f"${sens['usd_per_100w_at_current_floor']['value_usd']:,.0f}",
    }


# --- recognising a per-100 W money claim -----------------------------------
#
# NAME THE TWO FAILURE MODES, because this guard has already been wrong once in
# exactly the shape it did not look at, and the temptation is always to narrow
# it back to the one sentence the report happens to carry today.
#
#   TOO NARROW -> a false FAILURE on correct prose. The first version was
#   `\$([\d,]+)(?:–([\d,]+))? per 100 W`: the compact en-dash form the
#   hand-written §9/§13 sentences use. report-template.html injects
#   {{NIGHT_FLOOR_SENSITIVITY_PER_100W}} into both sections, and that token
#   renders the spread as "... runs from $289 to $323 per 100 W ...", the
#   "X to Y" form. The pattern did not match it, so the guard saw a per-100 W
#   claim it could not read and failed a household reproducing this report from
#   the template on prose the repo itself generated. Reproduction is a product
#   here (README, "Reproduce this for your own home"), so accepting only one
#   author's wording is a defect, not strictness.
#
#   TOO LOOSE -> a MISSED wrong figure. The same version saw nothing written as
#   "per 100 watts", "per 100W", "for each 100 W", "for every additional 100 W"
#   or "$X per kW", so a stale or invented rate survived on phrasing alone:
#   "each further 100 W is worth about $450/yr" passed the guard untouched.
#
# So the claim is recognised in two independent halves -- find the RATE UNIT in
# every spelling, find the MONEY separately, and pair them when they sit close
# enough together to be one claim, in EITHER order. Adding a phrasing means
# adding a unit spelling, never a whole sentence shape.

# Whitespace as it can appear in the report's HTML.
_HTML_SPACE = r"(?:\s|&nbsp;|&#160;)"

# The unit half. Either an explicit 100 W quantity ("100 W", "100W",
# "100 watts", "100 Watts"), or a kW rate -- kW only counts behind a rate
# preposition, so the report's many plain "1.03 kW" load figures are not
# mistaken for prices. The lookbehind keeps "100" from matching inside a longer
# number such as "9,100".
_RATE_UNIT_RE = re.compile(
    r"(?<![\d,.])100" + _HTML_SPACE + r"*(?:W|watts?)\b"
    r"|(?:per|for" + _HTML_SPACE + r"+(?:each|every)(?:" + _HTML_SPACE
    + r"+additional)?)" + _HTML_SPACE + r"+(?:kW|kilowatts?)\b",
    re.I)

# The money half. Cents are consumed here so a trailing ".16" cannot read as a
# sentence break in the gap test below.
_RATE_MONEY_RE = re.compile(r"\$(\d[\d,]*)(?:\.(\d+))?")

# How far apart a money amount and its unit may sit and still be one claim.
# Sized off the longest legitimate form the repo produces -- the token's
# "$289 to $323 per 100 W" and the sections' "$323/yr for the first 100 W
# removed" -- with room to spare, not off a round number.
_RATE_PROXIMITY_CHARS = 80

# What ends a claim inside that window: a sentence break, or a block boundary.
# Without these an unrelated dollar figure one sentence away could be dragged
# into a claim and fail the report on correct prose -- the false-failure mode
# again, entering through the pairing rather than the pattern.
_RATE_GAP_BARRIER_RE = re.compile(
    r"\.(?:\s|<|$)|</?(?:p|h[1-6]|li|ul|ol|div|table|tr|td|th|section)\b", re.I)


def _per_100w_amounts_stated(span):
    """The set of per-100 W money amounts, as ints, that `span` states.

    A money amount counts when a rate unit sits within
    _RATE_PROXIMITY_CHARS of it, on either side, with no sentence or block
    break in between. Amounts are rounded to whole dollars so they compare
    against the artifact the way the prose writes them."""
    units = [m.span() for m in _RATE_UNIT_RE.finditer(span)]
    found = set()
    for m in _RATE_MONEY_RE.finditer(span):
        m_start, m_end = m.span()
        for u_start, u_end in units:
            if u_start >= m_end:                       # $X ... 100 W
                gap = span[m_end:u_start]
            elif m_start >= u_end:                     # 100 W ... $X
                gap = span[u_end:m_start]
            else:                                      # overlapping: one claim
                gap = ""
            if len(gap) > _RATE_PROXIMITY_CHARS or _RATE_GAP_BARRIER_RE.search(gap):
                continue
            found.add(round(float(m.group(1).replace(",", "")
                                  + "." + (m.group(2) or "0"))))
            break
    return found


def _report_span(what, start, end):
    """The document text from `start` up to `end`, or a named failure.

    Locating on the report's own headings means a renamed heading fails here
    rather than silently matching nothing -- a guard that cannot find its
    subject must say so, not pass."""
    m = re.search(start + r".*?(?=" + end + r")", HTML, re.S)
    assert m, f"{what} not found in index.html (looked for {start!r})"
    return m.group(0)


def case_night_floor_section_matches_the_artifact():
    """issue #112, re-based by issue #140: the §13 always-on-floor subsection
    is hand-written, not templated -- lock its sample, percentiles, cycling,
    seasonality and both pricings against data/quiet_night_floor.json."""
    doc = _night_floor_artifact()
    nf, pr = doc["night_floor"], doc["pricing"]
    section = _report_span("the §13 always-on-floor subsection",
                           r'<h3 id="quiet-night-floor">Quiet-night load: measurements and annual extrapolation', r"<h3")
    monthly = {int(m): v for m, v in nf["monthly_median_kw"].items()}
    lo_m = min(monthly, key=lambda m: (monthly[m], m))
    hi_m = max(monthly, key=lambda m: (monthly[m], -m))
    checks = [
        f"{nf['quiet_nights']} of {nf['nights_total']} nights",
        f"excludes {(1 - nf['quiet_nights'] / nf['nights_total']) * 100:.1f}% of nights",
        (f"floor is {nf['median_kw']:,.2f} kW median, with a 10th to 90th percentile range of "
         f"{nf['p10_kw']:,.2f} to {nf['p90_kw']:,.2f} kW"),
        f"median standard deviation {nf['cycling_within_night_std_kw_median']:,.2f} kW",
        f"{monthly[lo_m]:,.2f} kW in {calendar.month_name[lo_m]} to {monthly[hi_m]:,.2f} in {calendar.month_name[hi_m]}",
        f"price map values it at ${pr['method_a_price_map']['total_usd']:,.0f}/yr",
        f"complete NEM re-bill gives ${pr['method_b_rebill']['total_usd']:,.0f}",
        f"or {abs(pr['reconciliation']['gap_pct']):.1f}%, difference",
        "They are modeled annual quantities. No appliance meter supplies annual measurements.",
        f"conservative by about ${pr['floor_assumption_violations']['usd_dropped_at_export_rate']:,.0f}",
        (f"first 100 W removed at about "
         f"${doc['sensitivity_per_100w']['usd_per_100w_at_current_floor']['value_usd']:,.0f}/yr"),
    ]
    for value in checks:
        assert value in section, (
            f"§13 always-on-floor subsection: {value!r} not found in it")
    return ("the §13 always-on-floor subsection's sample, percentiles, cycling, "
            "seasonality, both pricings and their reconciliation match "
            "quiet_night_floor.json")


def case_all_three_sections_price_the_always_on_load_the_same_way():
    """issue #140, AC6. §0, §9 and §13 each state what the overnight always-on
    load is and what it costs. They must state the SAME figures, out of the
    same artifact -- the defect this replaces was not a wrong number in one
    place, it was three artifacts' worth of figures for one load spread across
    three sections, each individually traceable and collectively incoherent.

    Two halves, because either alone can pass while the split is open: every
    section carries the live figures, AND neither superseded workpaper's value
    survives anywhere in the document."""
    figures = _night_floor_published_figures()
    spans = {
        "§0": _report_span("the §0 always-on baseload item",
                           r"<li><b>Always-on baseload", r"</li>"),
        "§9": _report_span("the §9 always-on-load note",
                           r"<h3>Quiet-night load: its cost and evidence limits", r"</div>"),
        "§13": _report_span("the §13 always-on-floor subsection",
                            r'<h3 id="quiet-night-floor">Quiet-night load: measurements and annual extrapolation', r"<h3"),
    }
    # The floor, its energy, its price-map cost and the rate for the next
    # 100 W off it are the four figures all three sections state. The full
    # re-bill is a §0/§13 reconciliation, so it is required only where the two
    # methods are set against each other.
    #
    # The sensitivity rate joined this list with issue #173. Until then only
    # §13's own case pinned it, while §0 and §9 published it unasserted -- so
    # the artifact could be corrected and §13 updated with two stale figures
    # left standing and the whole suite green. That is how #173's wrong rung
    # survived. A figure any section publishes has to be pinned in EVERY
    # section that publishes it, not in the one that happens to own a case.
    shared = ("floor", "energy", "price map cost", "sensitivity rate")
    for sid, span in sorted(spans.items()):
        for name in shared:
            assert figures[name] in span, (
                f"{sid} does not state the {name} the artifact gives "
                f"({figures[name]!r}); one load may not carry different figures in "
                "different sections")
    for sid in ("§0", "§13"):
        assert figures["re-bill cost"] in spans[sid], (
            f"{sid} states one pricing of the load without the other "
            f"({figures['re-bill cost']!r}); two live methods are reconciled where they "
            "are published, not left to the reader (CLAUDE.md §0)")

    # The spread the rate is read against, in §9 and §13 only -- §0 states the
    # rate with no spread beside it, so requiring one there would fail on
    # correct prose.
    #
    # This was free prose asserted against NO artifact field: exactly the gap
    # issue #173 closed one field over. The rate was pinned in all three
    # sections while the spread beside it could drift, or go stale on a
    # re-run, with this whole suite green. Both ends come from
    # marginal_range.reachable, so both are checked -- the low end must be
    # stated (it is the end that carries the "not a multiplier" warning) and
    # NOTHING but those two ends may appear as a per-100 W amount, which is
    # what catches a stale figure as well as a missing one.
    sens = _night_floor_artifact()["sensitivity_per_100w"]
    reachable = (sens.get("marginal_range") or {}).get("reachable")
    for sid in ("§9", "§13"):
        stated = _per_100w_amounts_stated(spans[sid])
        if not reachable:
            # The generator publishes no `reachable` block when the measured
            # floor sits below the ladder's smallest rung. Prose still quoting
            # a reachable spread would be quoting nothing at all.
            assert not stated, (
                f"{sid} states the per-100 W amount(s) {sorted(stated)} but "
                "sensitivity_per_100w.marginal_range publishes no `reachable` block "
                "(the measured floor is below the ladder's smallest rung); there is no "
                "artifact figure behind them")
            continue
        ends = {round(reachable["min_usd"]), round(reachable["max_usd"])}
        assert round(reachable["min_usd"]) in stated, (
            f"{sid} states the per-100 W amount(s) {sorted(stated)} without the "
            f"${round(reachable['min_usd'])} low end that marginal_range.reachable gives; "
            "the rate is published as a rate near this floor and never as a multiplier, "
            "which is a claim only the far end of the spread supports")
        assert stated <= ends, (
            f"{sid} states the per-100 W amount(s) {sorted(stated - ends)}, which are "
            f"neither end of marginal_range.reachable ({sorted(ends)}); the spread the "
            "rate is read against is an artifact figure, not free prose")

    # The superseded workpapers, checked absent BY VALUE and read out of the
    # artifacts themselves, so the check tracks them rather than a literal.
    # A value that happens to equal a live one is skipped and named in the
    # summary: it cannot discriminate, and asserting it absent would fail on
    # the correct report.
    retired, indistinct = [], []
    xr = json.loads((ROOT / "data" / "extra_results.json").read_text())["phantom"]
    dp = json.loads((ROOT / "data" / "deep_results.json").read_text())["phantom"]
    for who, value in (("extra_results.json:phantom.annual_kwh_at_median",
                        f"{xr['annual_kwh_at_median']:,} kWh"),
                       ("extra_results.json:phantom.baseload_kw_median",
                        f"{xr['baseload_kw_median']:,} kW"),
                       ("deep_results.json:phantom.annual_kwh",
                        f"{dp['annual_kwh']:,} kWh"),
                       ("deep_results.json:phantom.baseload_kw",
                        f"{dp['baseload_kw']:,} kW")):
        if any(value in f for f in figures.values()) or any(
                f.startswith(value) for f in figures.values()):
            indistinct.append(who)
            continue
        retired.append((who, value))
    assert len(retired) >= 3, (
        "fewer than three superseded workpaper values are distinguishable from the live "
        f"ones, so this check can no longer tell them apart: {indistinct}")
    # deep_results.json:phantom's own COST is not on that list because issue
    # #172 removed it: it was the annual kWh times a hardcoded flat 0.20 $/kWh,
    # roughly half what rates.py implies for that energy, and it was deleted
    # rather than repriced so that one load keeps one published price. Checked
    # structurally instead -- a cost key back in that block is a fourth figure
    # for this load, whatever the report happens to say today.
    assert not [k for k in dp if re.search(r"cost|usd|price|blend", k, re.I)], (
        f"data/deep_results.json:phantom publishes a dollar figure again ({sorted(dp)}); "
        "this load is priced in data/quiet_night_floor.json, through rates.py, two ways")
    for who, value in retired:
        assert value not in HTML, (
            f"the report states {value!r}, which is {who} -- a superseded workpaper "
            "(TECHNICAL.md §3.5/§3.11), not the published figure for this load")
    return (f"§0, §9 and §13 all state the same {len(shared)} floor figures from "
            f"quiet_night_floor.json, §0 and §13 both reconcile the two pricings, §9 and "
            f"§13 both state the per-100 W spread marginal_range.reachable gives and no "
            f"amount outside it, and "
            f"{len(retired)} superseded workpaper values are absent from the report")


def case_away_days_finding_matches_the_artifact():
    """Pin low-import selections without treating them as occupancy evidence."""
    aw = json.loads((ROOT / "data/extended_results.json").read_text())["away_days"]
    m = re.search(r"<li><b>Low-import days.*?</li>", HTML, re.S)
    assert m, "low-import selection bullet missing"
    bullet = m.group(0)
    assert f"{aw['n_away']} days with little detected EV charging" in bullet
    assert f"median imports of <b>{aw['away_median_import_kwh_day']} kWh/day</b>" in bullet
    assert f"other days: {aw['occupied_median_import_kwh_day']} kWh/day" in bullet
    assert "Occupancy is not established" in bullet
    assert "does not measure unattended load" in bullet
    assert "strictly-away" not in bullet and "independent corroboration" not in bullet
    return "low-import count and medians match the artifact; occupancy remains undetermined"


def case_gross_import_decomposition_section_matches_the_artifact():
    """issue #112: the §9 load-shape decomposition subsection is
    hand-written, not templated -- lock its bill-ground-truth kWh figures
    and both shape-assumption decomposition splits against the live
    artifact.
    Spans the opening paragraph plus the 4 consecutive <p>s its split
    produced (issue #255)."""
    gd_path = ROOT / "data" / "gross_import_decomposition.json"
    assert gd_path.exists(), f"{gd_path} is committed public data and must exist"
    gd = json.loads(gd_path.read_text())
    bgt = gd["bill_ground_truth"]
    dec = gd["decomposition"]
    robust = gd["decomposition_identifiability_robustness_check"]

    m = re.search(r"<h3>Two modeled load shapes attribute most of the printed NBC-usage increase to consumption</h3>.*?</p>(?:\s*<p>.*?</p>){4}", HTML, re.S)
    assert m, "§9 load-shape decomposition subsection not found in index.html"
    section = m.group(0)

    def period_words(period):
        first, last = (dt.datetime.strptime(d, "%m/%d/%y").date()
                       for d in period.split(" - "))
        return (f"{calendar.month_name[first.month]} {first.day} to "
                f"{calendar.month_name[last.month]} {last.day}, {last.year}")

    checks = [
        (f"{bgt['period_2024']['gross_kwh']:,.0f} kWh for {period_words(bgt['period_2024']['period'])} ({bgt['period_2024']['days']} days), and "
         f"{bgt['period_2026']['gross_kwh']:,.0f} kWh for {period_words(bgt['period_2026']['period'])} ({bgt['period_2026']['days']} days)"),
        f"{bgt['period_2024']['net_kwh']:,.0f} to {bgt['period_2026']['net_kwh']:,.0f} kWh",
        f"{bgt['observed_delta_gross_kwh']:,.0f} kWh",
        f"+{dec['consumption_term_kwh']:,.0f} kWh to consumption and +{dec['production_term_kwh']:,.0f} kWh to production",
        (f"+{round(robust['consumption_term_kwh_this_scenario']):,} kWh consumption and "
         f"+{round(robust['production_term_kwh_this_scenario']):,} kWh production"),
    ]
    for value in checks:
        assert value in section, f"§9 gross-imports section: {value!r} not found in it"
    return "the §9 load-shape decomposition subsection matches gross_import_decomposition.json"


def case_irreducible_bill_figures_match_the_artifact():
    """issue #112: the §7 irreducible-bill-floor paragraphs are
    hand-written, not templated -- lock the baseline floor, the per-package
    fixed/non-bypassable dollar figures, and every package's own share
    fractions against the live artifact."""
    ib_path = ROOT / "data" / "irreducible_bill.json"
    assert ib_path.exists(), f"{ib_path} is committed public data and must exist"
    ib = json.loads(ib_path.read_text())
    base = ib["baseline_floor"]
    pf = ib["package_floor_fractions"]

    m = re.search(
        r'<p class="small"><b>The audited year\x27s fixed charge was \$264\.10.*?</p>\s*<p class="small">At June 1, 2026 rates.*?</p>\s*<p class="small">Together these charges.*?</p>',
        HTML, re.S)
    assert m, "§7 irreducible-bill-floor paragraphs not found in index.html"
    section = m.group(0)

    section = section.replace("<code>", "").replace("</code>", "")
    checks = [
        _fmt_usd2(base["strictly_irreducible_usd"]),
        f"{round(pf['LOW']['strictly_irreducible_fraction_of_projected_bill'] * 100, 1)}% of LOW's modeled balance before settlement",
        f"{round(pf['MID']['strictly_irreducible_fraction_of_projected_bill'] * 100, 1)}% of MID's",
        f"{round(pf['HIGH']['strictly_irreducible_fraction_of_projected_bill'] * 100, 1)}% of HIGH's",
        f"{_fmt_usd2(pf['LOW']['non_bypassable_usd'])} for LOW",
        f"{_fmt_usd2(pf['MID']['non_bypassable_usd'])} for MID",
        f"{_fmt_usd2(pf['HIGH']['non_bypassable_usd'])} for HIGH",
        # issue #112 adversarial review, self-swept (same pattern the review
        # found elsewhere in this file): these three bare percentages have
        # no LOW/MID/HIGH label of their own baked into the string, unlike
        # the checks above -- but the report always prints them together,
        # in this exact order, in one "X% / Y% / Z%" clause, so checking
        # the joined literal (not three separate substring checks) enforces
        # that order and catches a swap between any pair of them.
        (f"{round(pf['LOW']['combined_fraction_of_projected_bill'] * 100, 1)}% / "
         f"{round(pf['MID']['combined_fraction_of_projected_bill'] * 100, 1)}% / "
         f"{round(pf['HIGH']['combined_fraction_of_projected_bill'] * 100, 1)}%"),
    ]
    for value in checks:
        assert value in section, f"§7 irreducible-bill paragraphs: {value!r} not found in it"

    m2 = re.search(r'<p>The (\$[\d,]+) modeled annual balance before settlement already '
                   r'includes.*?</p>', HTML, re.S)
    assert m2, "§7 baseline-floor recap sentence not found in index.html"
    recap = m2.group(0)
    # The denominator is a balance before settlement, and the artifact says so.
    assert "before settlement" in ib["quantity_label"] and "not a payable bill" in ib[
        "quantity_label"], ib["quantity_label"]
    assert m2.group(1) == f"${base['projected_bill_current_rates_yr']:,}", m2.group(1)
    assert "It is not a payable bill, and the settled amount is not determined." in recap, (
        "the baseline-floor recap gives shares of a balance without saying it is not a bill")
    # issue #112 review round 2: each amount/percentage pair was
    # already internally ordered, but nothing tied the FIXED-charge pair
    # to its own "is the fixed daily charge" label vs the non-bypassable
    # pair's "is non-bypassable charges" label -- swapping which pair gets
    # which label would still pass. Each check now includes its own label.
    recap_checks = [
        (f"{_fmt_usd2(base['strictly_irreducible_usd'])} of fixed daily charges, "
         f"{round(base['strictly_irreducible_fraction_of_projected_bill'] * 100, 1)}%"),
        (f"{_fmt_usd2(base['non_bypassable_usd'])}, "
         f"{round(base['non_bypassable_fraction_of_projected_bill'] * 100, 1)}%, is NBC"),
        _fmt_usd2(base['combined_usd']),
        f"{round(base['combined_fraction_of_projected_bill'] * 100, 1)}%",
    ]
    for value in recap_checks:
        assert value in recap, f"§7 baseline-floor recap sentence: {value!r} not found in it"
    return "the §7 irreducible-bill-floor paragraphs match irreducible_bill.json"


def _lifetime_long_date(text):
    d = dt.date.fromisoformat(text)
    return f"{d.strftime('%b')} {d.day}, {d.year}"


_COUNT_WORDS_LP = {1: "one", 2: "two", 3: "three", 4: "four", 5: "five", 6: "six",
                   7: "seven", 8: "eight", 9: "nine"}
_LP_SCENARIOS = ("main", "without_march_april_midday")


def _lifetime_stored_cases(lp):
    """The gross-cost result of every stored case, read from change_date_cases
    itself, with gross_recovery checked against it. The page states ranges, so
    the ranges are rebuilt here from the cases and never taken on the summary's
    word. Returns {"flat", "by_scenario", "configured", "margins", "dates",
    "reaching", "every", "undated"}."""
    cases, r = lp["change_date_cases"], lp["gross_recovery"]
    assert tuple(cases) == _LP_SCENARIOS, list(cases)
    by_scenario = {name: [c["gross"] for c in group] for name, group in cases.items()}
    flat = [g for group in by_scenario.values() for g in group]
    configured, = [c for c in cases["main"] if c["role"] == "configured"]
    assert configured["gross"] == lp["crossover"]["gross"], (
        "data/lifetime_payback.json: the configured main case is not crossover.gross")
    margins = [g["margin_usd"] for g in flat]
    dates = sorted(g["date"] for g in flat if g["reached"] and g.get("date"))
    reaching = sum(g["reached"] for g in flat)
    assert (r["cases_compared"], r["every_case_reaches_gross_cost"], r["margin_usd_min"],
            r["margin_usd_max"], r["crossing_date_earliest"], r["crossing_date_latest"]) == (
        len(flat), reaching == len(flat), min(margins), max(margins),
        dates[0] if dates else None, dates[-1] if dates else None), (
        "data/lifetime_payback.json: gross_recovery does not summarize change_date_cases")
    return {"flat": flat, "by_scenario": by_scenario, "configured": configured,
            "margins": margins, "dates": dates, "reaching": reaching,
            "every": reaching == len(flat),
            "undated": any(g["reached"] and g.get("date") is None for g in flat)}


def _lifetime_usd_span(low, high):
    return f"${low:,}" if low == high else f"${low:,} to ${high:,}"


def _lifetime_scenario_result(group):
    """One scenario's stored cases as the page states them."""
    long_date = _lifetime_long_date
    reached = [g for g in group if g["reached"]]
    if len(reached) != len(group):
        return f"{len(reached)} of its {len(group)} stored cases reach the cost"
    margins = [g["margin_usd"] for g in group]
    if any(g["date"] is None for g in group):
        when = "during " + " or ".join(str(y) for y in sorted({g["year"] for g in group}))
    else:
        dates = sorted(g["date"] for g in group)
        when = (f"on {long_date(dates[0])}" if dates[0] == dates[-1]
                else f"between {long_date(dates[0])} and {long_date(dates[-1])}")
    return (f"the model reaches the cost {when}, with a margin of "
            f"{_lifetime_usd_span(min(margins), max(margins))}")


def _lifetime_gross_checks(lp, audit):
    """The gross-cost sentences the §11 box must carry, by the artifact's state.

    The configured case does not reach the cost: its cumulative value and
    shortfall. Some stored cases reach it: the count, and that the result is
    not established. Every stored case reaches it and gross_recovery
    establishes no date: the range of margins and of crossing dates over the
    stored cases, the two inputs behind them with each scenario's own range of
    change dates, and the configured case as one case. A recovery date is
    expected only where recovery_date_established is true.

    Any state of the configured case is handled: a crossing on the last day of
    the data, any number of days before it, or with no date at all."""
    long_date = _lifetime_long_date
    r, gross = lp["gross_recovery"], lp["crossover"]["gross"]
    stored = _lifetime_stored_cases(lp)
    through = long_date(r["data_through"])
    n = r["cases_compared"]
    if not gross["reached"]:
        # A shortfall under fifty cents is stored as 0 beside reached false. The
        # box then states no "$0 short" and no cumulative value equal to the cost.
        out = [f"does not reach recovery of the ${gross['target_usd']:,} gross cost",
               (f"reaches ${gross['cumulative_usd']:,} by {through}, "
                f"${gross['shortfall_usd']:,} short" if gross["shortfall_usd"] else
                f"On {through}, modeled value is below that cost by an amount that "
                "rounds to $0")]
        if stored["reaching"]:
            out.append(f"{stored['reaching']} of {n} stored cases reach the cost")
        return out
    if not stored["every"]:
        return [f"reaches the ${gross['target_usd']:,} gross cost by {through} in "
                f"{stored['reaching']} of {n} stored cases",
                "Whether the model reaches that cost is not established."]
    if r["recovery_date_established"]:
        assert gross["date"] is not None, (
            "data/lifetime_payback.json establishes a recovery date for an undated crossing")
        month = dt.date.fromisoformat(gross["date"]).month
        season = ("winter", "spring", "summer", "fall")[(month % 12) // 3]
        return [f"recovery of the ${gross['target_usd']:,} gross cost around {season} "
                f"{gross['year']}"]
    years = sorted({g["year"] for g in stored["flat"]})
    during = f" during {years[0]}" if len(years) == 1 else ""
    low, high = min(stored["margins"]), max(stored["margins"])
    out = [f"reaches the ${gross['target_usd']:,} gross cost{during} in "
           f"{'all' if n > 2 else 'both'} {_COUNT_WORDS_LP.get(n, n)} stored cases",
           (f"On {through}, the margin above that cost is ${low:,}" if low == high else
            f"On {through}, the margin above that cost ranges from ${low:,} to ${high:,}"),
           "No recovery date is established."]
    if stored["undated"]:
        out.append("The crossing date is not determined.")
    elif stored["dates"][0] == stored["dates"][-1]:
        out.append(f"every case crosses on {long_date(stored['dates'][0])}")
    else:
        out.append(f"the crossing date ranges from {long_date(stored['dates'][0])} to "
                   f"{long_date(stored['dates'][-1])}")
    if r["smallest_margin_is_thin"]:
        days = r["thin_margin_days"]
        last_days = (f"the last {_COUNT_WORDS_LP.get(days, days)} "
                     f"day{'' if days == 1 else 's'} of production")
        if low == r["thin_margin_usd"]:
            # The unrounded margin is below the unrounded threshold and both store
            # as one whole dollar: "below $N" beside a margin of $N would not read.
            out.append(f"The smallest margin is below the value of {last_days}; both round "
                       f"to ${low:,}.")
        else:
            out.append(f"The smallest margin is below ${r['thin_margin_usd']:,}, the value "
                       f"of {last_days}.")
    # Each scenario's own range of change dates. The bill audit's tie is the
    # range only for the scenario whose earlier windows differ from the current
    # ones on the next day: the one without the March/April window.
    spans = lp["tou_change"]["unseparated_dates"]
    fits = sorted(audit["midday_sop_changeover"]["indistinguishable_days"])
    alt = spans["without_march_april_midday"]
    assert (alt["earliest"], alt["latest"]) == (fits[0], fits[-1]), (
        "the scenario without the March/April window no longer leaves exactly the days "
        "the bill audit ties", alt, fits)
    assert lp["tou_change"]["date"] == audit["midday_sop_changeover"]["configured"]
    for name, span in spans.items():
        if name not in _LP_SCENARIOS:
            continue
        roles = {c["role"]: c["change_date"] for c in lp["change_date_cases"][name]}
        assert roles == {"earliest": span["earliest"], "configured": lp["tou_change"]["date"],
                         "latest": span["latest"]}, (name, roles, span)
    main = spans["main"]
    out.append(f"In the main scenario, every change date from {long_date(main['earliest'])} "
               f"to {long_date(main['latest'])} gives each metered interval the same TOU "
               "period, so the committed evidence cannot separate those dates. There, "
               + _lifetime_scenario_result(stored["by_scenario"]["main"]))
    configured = dt.date.fromisoformat(lp["tou_change"]["date"])
    sides = ((configured - dt.date.fromisoformat(alt["earliest"])).days,
             (dt.date.fromisoformat(alt["latest"]) - configured).days)
    out.append("Without it, the bill audit leaves the change date open only from "
               f"{long_date(alt['earliest'])} to {long_date(alt['latest'])}"
               + (", one day either side of the configured date" if sides == (1, 1) else "")
               + ", and "
               + _lifetime_scenario_result(stored["by_scenario"]["without_march_april_midday"]))
    when = (f"crosses on {long_date(gross['date'])}" if gross["date"] is not None
            else f"crosses during {gross['year']}")
    out.append(f"The configured case, a {long_date(lp['tou_change']['date'])} change with "
               f"that window, {when} and stands ${gross['margin_usd']:,} above the cost at "
               f"${gross['cumulative_usd']:,} on {through}.")
    out.append(f"It is one of the {_COUNT_WORDS_LP.get(n, n)} stored cases, not the result.")
    return out


def _lifetime_net_checks(lp):
    """The net-of-credit sentences: the state of the target, and, for a crossing
    with a null date, the reason and each scenario's bound from date_bounds."""
    long_date = _lifetime_long_date
    c = lp["crossover"]["net_itc"]
    if not c["reached"]:
        return [f"does not reach recovery of the ${c['target_usd']:,} net cost",
                f"reaches ${c['cumulative_usd']:,} by {long_date(c['data_through'])}, "
                f"${c['shortfall_usd']:,} short"]
    out = [f"${c['target_usd']:,} net cost"]
    if c["date"] is not None:
        return out + [f"on {long_date(c['date'])}"]
    out += [f"during {c['year']}, {round(c['fraction_through_year'] * 100)}% through "
            "that year's production", "the calendar date is not determined"]
    assert f"does not cover {c['year']} from January 1" in c["date_basis"], c["date_basis"]
    out.append(f"The committed daily production series do not cover {c['year']} from "
               "January 1")
    alt = lp["sensitivity_without_march_april_midday"]["crossover"]["net_itc"]
    for scenario, target in (("In the main scenario", c),
                             ("In the scenario without the March and April window", alt)):
        bounds = target.get("date_bounds") or {}
        if target.get("date") is not None or not target["reached"]:
            continue
        if bounds.get("not_before") and bounds.get("not_after"):
            out.append(f"{scenario}, the dated part of {target['year']} places the crossing "
                       f"between {long_date(bounds['not_before'])} and "
                       f"{long_date(bounds['not_after'])}")
        elif bounds.get("not_before"):
            assert f"no earlier than {bounds['not_before']}" in target["date_basis"]
            out.append(f"{scenario}, the dated part of {target['year']} places the crossing "
                       f"no earlier than {long_date(bounds['not_before'])}")
        elif bounds.get("not_after"):
            out.append(f"{scenario}, the dated part of {target['year']} places the crossing "
                       f"no later than {long_date(bounds['not_after'])}")
        else:
            assert "does not bound" in target["date_basis"], target["date_basis"]
            out.append(f"{scenario}, the dated part gives no bound")
    return out


def _lifetime_payback_box_checks(lp, audit):
    """The strings the §11 recommendation box must carry, from the artifacts:
    the invoice, the gross cost by the state of the stored cases
    (_lifetime_gross_checks), the net cost (_lifetime_net_checks), the
    no-solar counterfactual, the blended values, and the result without the
    assumed March/April midday window."""
    long_date = _lifetime_long_date
    gross = lp["crossover"]["gross"]
    sens = lp["sensitivity_without_march_april_midday"]
    gross_alt, net_alt = sens["crossover"]["gross"], sens["crossover"]["net_itc"]
    checks = [f"${lp['invoice_usd']:,}"]
    checks += _lifetime_gross_checks(lp, audit)
    checks += _lifetime_net_checks(lp)
    checks += [
        f"${lp['nosolar_bill_usd']:,} without solar",
        (f"or ${lp['blended_new_tou']:.2f} per kWh. Under the pre-2026 TOU structure, "
         f"blended value is about ${lp['blended_old_tou']:.2f} per kWh"),
        (f"the pre-2026 blended value is ${sens['blended_old_tou']:.2f} per kWh and "
         f"cumulative value reaches ${sens['cumulative_usd']:,} by "
         f"{long_date(lp['data_through'])}"),
    ]
    if gross_alt["reached"]:
        when = f", on {long_date(gross_alt['date'])}" if gross_alt.get("date") else ""
        checks.append(f"That case crosses the gross cost during {gross_alt['year']}{when}")
    else:
        checks.append("That case does not reach the gross cost either")
    if net_alt["reached"]:
        checks.append(f"crosses the net cost during {net_alt['year']}, "
                      f"{round(net_alt['fraction_through_year'] * 100)}% through that year's "
                      "production")
    if (gross_alt["reached"], gross_alt.get("date")) != (gross["reached"], gross.get("date")):
        checks.append("the gross break-even date is not determined")
    return checks


def _lifetime_payback_box(html):
    m = re.search(r'<h2 id="s11">.*?(<div class="rec">.*?</div>)', html, re.S)
    assert m, "§11 lifetime-payback recommendation box not found in index.html"
    return m.group(1)


def _lifetime_with_configured(lp, **gross_fields):
    """`lp` with the configured main case changed, and gross_recovery and
    crossover.gross rebuilt from the stored cases, as the generator writes them.
    The two decisions (recovery_date_established, smallest_margin_is_thin) are
    recomputed by the artifact's stated rule."""
    doc = json.loads(json.dumps(lp))
    case, = [c for c in doc["change_date_cases"]["main"] if c["role"] == "configured"]
    if gross_fields.get("reached") is False:
        case["gross"] = dict(gross_fields)
    else:
        case["gross"].update(gross_fields)
    doc["crossover"]["gross"] = json.loads(json.dumps(case["gross"]))
    flat = [c["gross"] for group in doc["change_date_cases"].values() for c in group]
    margins = [g["margin_usd"] for g in flat]
    dates = sorted(g["date"] for g in flat if g["reached"] and g.get("date"))
    every = all(g["reached"] for g in flat)
    r = doc["gross_recovery"]
    thin = min(margins) < r["thin_margin_usd"]
    spread = ((dt.date.fromisoformat(dates[-1]) - dt.date.fromisoformat(dates[0])).days
              if dates else None)
    r.update(every_case_reaches_gross_cost=every, margin_usd_min=min(margins),
             margin_usd_max=max(margins),
             crossing_date_earliest=dates[0] if dates else None,
             crossing_date_latest=dates[-1] if dates else None,
             crossing_date_spread_days=spread, smallest_margin_is_thin=thin,
             recovery_date_established=bool(every and len(dates) == len(flat)
                                            and not thin and spread <= 1))
    return doc


# What the page may not say about the gross cost while the artifact establishes
# no recovery date: a recovery on or near a date, a first crossing day stated as
# the result, one margin called a near-tie, or a one-day bound on the change day
# outside the scenario it holds in.
_LIFETIME_RESULT_CLAIM = re.compile(
    r"near-tie|first reaches the \$[\d,]+ gross cost|"
    r"(?:estimates|projects|reaches modeled) recovery|"
    r"recovery (?:on|around|near|~)\s?(?:[A-Z][a-z]{2} \d|spring|summer|fall|winter)|"
    r"known only to within|unrounded \$")


def _lifetime_page_failures(html, lp):
    """Every gross-cost statement on the page outside the §11 box: the summary
    item, the card, the heading and the table row, against the stored cases."""
    r, gross = lp["gross_recovery"], lp["crossover"]["gross"]
    stored = _lifetime_stored_cases(lp)
    long_date = _lifetime_long_date
    failures = []
    summary = re.search(r"<li><b>The lifetime model.*?</li>", html, re.S)
    card = re.search(r'<div class="card"><div class="big">[^<]*</div><div class="lbl">'
                     r'[^<]*gross cost[^<]*</div></div>', html)
    heading = re.search(r'<h2 id="s11">.*?</h2>', html, re.S)
    row = re.search(r"<tr[^>]*><td>[^<]*</td><td>[\d,]+</td><td>[^<]*</td><td>[^<]*"
                    r"<b>crosses the gross.*?</tr>", html, re.S)
    sites = {"summary item": summary, "card": card, "§11 heading": heading,
             "table row": row}
    if not gross["reached"]:
        # The row that says "crosses the gross" exists only where the
        # configured case crosses it.
        del sites["table row"]
    for name, m in sites.items():
        if m is None:
            failures.append(f"the {name} that states the gross-cost result was not found")
    if failures:
        return failures
    text = {name: m.group(0) for name, m in sites.items()}
    section = html[html.index('<h2 id="s11">'):html.index('<details class="sec" id="sec12"')]
    n = r["cases_compared"]
    if 0 < stored["reaching"] < n:
        # A MIXED RESULT (issue #324): some stored cases reach the gross cost
        # and some do not. Every site states the count, and none states the
        # result of one case, or of every case, as the result.
        count = f"{stored['reaching']} of {n} stored cases"
        need = {"summary item": [count], "card": [count], "§11 heading": [count]}
        for name, phrases in need.items():
            failures += [f"the {name} does not state {p!r}" for p in phrases
                         if p not in text[name]]
        for name, body in list(text.items()) + [("§11 section", section)]:
            m = _LIFETIME_RESULT_CLAIM.search(body) or re.search(
                r"Recovery not reached|in every stored case|"
                r"in (?:all|both) \w+ stored cases|Gross cost reached", body)
            if m:
                failures.append(f"the {name} states {m.group(0)!r} while {count} reach the "
                                "gross cost in data/lifetime_payback.json")
        return failures
    open_ = gross["reached"] and stored["every"] and not r["recovery_date_established"]
    if not open_:
        return failures
    low, high = min(stored["margins"]), max(stored["margins"])
    span = f"${low:,} to ${high:,}"
    through = long_date(r["data_through"])
    years = sorted({g["year"] for g in stored["flat"]})
    need = {
        "summary item": ["no recovery date established", f"${gross['target_usd']:,} gross cost",
                         f"range from {span}"],
        "card": [f"{span} above it by {through}", "no recovery date is established"],
        "§11 heading": ["in every stored case", "no recovery date established"],
        "table row": [f"${gross['cumulative_usd']:,} to the nearest dollar, "
                      f"${gross['margin_usd']:,} above it in the configured case"],
    }
    if len(years) == 1:
        need["summary item"].append(f"during {years[0]}")
        need["card"].append(f"during {years[0]}")
        need["§11 heading"].append(f"during {years[0]}")
    if not stored["undated"] and stored["dates"][0] != stored["dates"][-1]:
        need["summary item"].append(f"range from {long_date(stored['dates'][0])} to "
                                    f"{long_date(stored['dates'][-1])}")
    for name, phrases in need.items():
        failures += [f"the {name} does not state {p!r}" for p in phrases if p not in text[name]]
    for name, body in list(text.items()) + [("§11 section", section)]:
        m = _LIFETIME_RESULT_CLAIM.search(body)
        if m:
            failures.append(f"the {name} states {m.group(0)!r} while "
                            "data/lifetime_payback.json establishes no recovery date")
    # The configured case's margin is one case. Outside the table row and the
    # sentence that names the configured case it is not the result.
    alone = f"${gross['margin_usd']:,}"
    if low != high:
        for name in ("summary item", "card", "§11 heading"):
            if re.search(re.escape(alone) + r"(?![\d,])", text[name]):
                failures.append(f"the {name} states the configured case's {alone} margin "
                                "as the result")
    # A one-day bound on the change day belongs to the scenario without the window.
    for sentence in _SENTENCE_BREAK_321.split(re.sub(r"<[^>]+>", "", section)):
        if re.search(r"one day either side|within one day", sentence) and (
                "Without it" not in sentence):
            failures.append("a one-day bound on the change day is stated outside the "
                            f"scenario without the March/April window: {sentence!r}")
    return failures


def case_lifetime_payback_recovered_figures_match_the_artifact():
    """issue #112: the §11 lifetime-payback recommendation box is
    hand-written, not templated -- lock the invoice cost, each cost target's
    state, the no-solar counterfactual bill, the blended $/kWh figures and
    the sensitivity without the assumed window against the live artifact.

    issue #321: the gross cost is stated from every stored case
    (gross_recovery, change_date_cases), in the box, the summary, the card,
    the heading and the table row; a recovery date is stated only where the
    artifact establishes one."""
    lp_path = ROOT / "data" / "lifetime_payback.json"
    assert lp_path.exists(), f"{lp_path} is committed public data and must exist"
    lp = json.loads(lp_path.read_text())
    audit = json.loads((ROOT / "data" / "tou_audit_summary.json").read_text())

    box = _lifetime_payback_box(HTML)
    for value in _lifetime_payback_box_checks(lp, audit):
        assert value in box, f"§11 lifetime-payback box: {value!r} not found in it"
    # Two states the generator can write and this artifact is not in (issue #324),
    # built by hand. A $37,844.70 value against the $37,845 invoice: not reached,
    # stored as cumulative 37845, shortfall 0, margin 0. A smallest margin and a
    # threshold that store as the same whole dollar while the margin is thin.
    inv, thru = lp["invoice_usd"], _lifetime_long_date(lp["data_through"])
    zero = _lifetime_gross_checks(_lifetime_with_configured(
        lp, reached=False, target_usd=inv, cumulative_usd=inv, shortfall_usd=0, margin_usd=0,
        data_through=lp["data_through"]), audit)
    assert (f"On {thru}, modeled value is below that cost by an amount that rounds to $0"
            in zero), zero
    assert not any("$0 short" in v or f"reaches ${inv:,} by" in v for v in zero), zero
    assert any("short" in v for v in _lifetime_gross_checks(_lifetime_with_configured(
        lp, reached=False, target_usd=inv, cumulative_usd=inv - 1, shortfall_usd=1,
        margin_usd=-1, data_through=lp["data_through"]), audit))
    if lp["gross_recovery"]["every_case_reaches_gross_cost"] and not lp[
            "gross_recovery"]["recovery_date_established"]:
        equal = json.loads(json.dumps(lp))
        smallest = equal["gross_recovery"]["margin_usd_min"]
        equal["gross_recovery"].update(thin_margin_usd=smallest, smallest_margin_is_thin=True)
        got = _lifetime_gross_checks(equal, audit)
        assert ("The smallest margin is below the value of the last seven days of production; "
                f"both round to ${smallest:,}.") in got, got
        assert not any(f"is below ${smallest:,}," in v for v in got), got
        equal["gross_recovery"].update(smallest_margin_is_thin=False)
        assert not any("smallest margin" in v for v in _lifetime_gross_checks(equal, audit))
    page_failures = _lifetime_page_failures(HTML, lp)
    assert not page_failures, "\n  " + "\n  ".join(page_failures)

    # No season without a date (issue #321). A target the artifact does not
    # date may not be given a season anywhere in the box, the heading, the
    # summary or the card.
    undated = [name for name, c in lp["crossover"].items()
               if c["reached"] and c["date"] is None]
    def seasoned(text):
        return re.search(r"(?:break-even|recovery|crosses?[^.]{0,60}?) (?:in|around|near|~)\s?"
                         r"(?:spring|summer|fall|winter) \d{4}", text)

    if undated:
        m = seasoned(_figure_text_321(HTML))
        assert m is None, (
            "the page gives a season to a crossing the artifact does not date "
            f"({', '.join(undated)}): {m.group(0)!r}")

    # The guard follows the artifact's state. Each mutant is the artifact in
    # another state; the box as published must fail against it.
    def fails(doc):
        return any(v not in box for v in _lifetime_payback_box_checks(doc, audit))

    mutants = {}
    gross = lp["crossover"]["gross"]
    through = dt.date.fromisoformat(lp["data_through"])
    if gross["reached"]:
        mutants["a gross cost the configured case does not reach"] = _lifetime_with_configured(
            lp, reached=False, target_usd=lp["invoice_usd"],
            cumulative_usd=lp["invoice_usd"] - 232, shortfall_usd=232, margin_usd=-232,
            data_through=lp["data_through"])
        mutants["a different margin in the configured case"] = _lifetime_with_configured(
            lp, margin_usd=gross["margin_usd"] + 1, cumulative_usd=gross["cumulative_usd"] + 1)
        # Every state of the configured crossing day renders a check and none
        # raises: the last day of the data, any number of days before it, no date.
        for label, day in (("on the last day of the data", through),
                           ("four days before the data ends", through - dt.timedelta(4)),
                           ("forty days before the data ends", through - dt.timedelta(40)),
                           ("with no date", None)):
            if (None if day is None else str(day)) == gross["date"]:
                continue
            doc = _lifetime_with_configured(lp, date=None if day is None else str(day))
            _lifetime_payback_box_checks(doc, audit)      # must not raise
            mutants[f"a configured crossing {label}"] = doc
        other = json.loads(json.dumps(lp))
        edge = other["change_date_cases"]["main"][0]["gross"]
        edge.update(margin_usd=edge["margin_usd"] + 500,
                    cumulative_usd=edge["cumulative_usd"] + 500)
        mutants["a different margin in another stored case"] = _lifetime_with_configured(other)
        short = json.loads(json.dumps(lp))
        short["change_date_cases"]["main"][0]["gross"] = {
            "reached": False, "target_usd": lp["invoice_usd"],
            "cumulative_usd": lp["invoice_usd"] - 9, "shortfall_usd": 9, "margin_usd": -9,
            "data_through": lp["data_through"]}
        mutants["a stored case that does not reach the gross cost"] = (
            _lifetime_with_configured(short))
        span = json.loads(json.dumps(lp))
        span["tou_change"]["unseparated_dates"]["main"]["latest"] = "2026-04-30"
        span["change_date_cases"]["main"][-1]["change_date"] = "2026-04-30"
        mutants["a different range of unseparated change dates"] = span
        # The same cases with the date established: the box must then state it.
        settled = json.loads(json.dumps(lp))
        settled["gross_recovery"].update(recovery_date_established=True,
                                         smallest_margin_is_thin=False)
        if not lp["gross_recovery"]["recovery_date_established"]:
            mutants["an established recovery date"] = settled
    else:
        mutants["a gross cost the configured case reaches"] = _lifetime_with_configured(
            lp, reached=True, year=2025, fraction_through_year=0.73, date=None,
            cumulative_usd=lp["invoice_usd"] + 5000, margin_usd=5000, shortfall_usd=None)
    net = json.loads(json.dumps(lp))
    net["crossover"]["net_itc"]["fraction_through_year"] = round(
        1 - lp["crossover"]["net_itc"]["fraction_through_year"], 2)
    mutants["a different share of the net-cost year"] = net
    bounds = lp["crossover"]["net_itc"].get("date_bounds") or {}
    if lp["crossover"]["net_itc"]["date"] is None and bounds.get("not_before"):
        later = json.loads(json.dumps(lp))
        day = str(dt.date.fromisoformat(bounds["not_before"]) + dt.timedelta(31))
        target = later["crossover"]["net_itc"]
        target["date_bounds"]["not_before"] = day
        target["date_basis"] = target["date_basis"].replace(bounds["not_before"], day)
        mutants["a different bound on the net-cost crossing"] = later
        unbounded = json.loads(json.dumps(lp))
        target = unbounded["crossover"]["net_itc"]
        target["date_bounds"]["not_before"] = None
        target["date_basis"] = target["date_basis"].replace(
            f"so it falls no earlier than {bounds['not_before']}",
            "so the dated part does not bound its day within the year")
        mutants["no bound on the net-cost crossing"] = unbounded
    for why, doc in mutants.items():
        assert fails(doc), f"the §11 box passed against {why}"

    # The page outside the box. Each replacement is the defect this check exists
    # for: the configured case, or a bound from another scenario, stated as the
    # result.
    if gross["reached"] and not lp["gross_recovery"]["recovery_date_established"]:
        page_mutants = (
            ("with no recovery date established</h2>",
             f"with a ${gross['margin_usd']:,} margin, a near-tie</h2>"),
            ('<div class="big">Gross cost reached in',
             '<div class="big">Modeled recovery near summer'),
            ("; no recovery date is established; modeled value",
             "; modeled value"),
            ("to the nearest dollar,", "unrounded "),
            ("In the main scenario, every change date from",
             "The change day is known only to within one day. In the main scenario, every "
             "change date from"),
            ("gives each metered interval the same TOU period, so the committed evidence "
             "cannot separate those dates.",
             "gives each metered interval the same TOU period, one day either side of the "
             "configured date."),
            ("The model reaches the $37,845 gross cost during 2026 in all six stored cases. "
             "On",
             "The model first reaches the $37,845 gross cost on Jul 22, 2026. On"),
        )
        for old, new in page_mutants:
            assert HTML.count(old) == 1, f"mutation site is not unique on the page: {old!r}"
            assert _lifetime_page_failures(HTML.replace(old, new), lp), (
                f"the page check passed with {old!r} changed to {new!r}")
        low = min(g["margin_usd"] for g in _lifetime_stored_cases(lp)["flat"])
        moved = _lifetime_with_configured(lp, margin_usd=gross["margin_usd"] + 1,
                                          cumulative_usd=gross["cumulative_usd"] + 1)
        assert _lifetime_page_failures(HTML, moved), (
            "the page check passed against a different configured margin")
        assert low != gross["margin_usd"], "the configured case holds the smallest margin"
        # A MIXED RESULT is checked, not skipped (issue #324). The page as
        # published states every stored case; against an artifact in which one
        # stored case, or the configured case, falls short it must fail, at
        # every site that states the result.
        n = lp["gross_recovery"]["cases_compared"]
        for why, doc in (
                ("a stored case that does not reach the gross cost",
                 mutants["a stored case that does not reach the gross cost"]),
                ("a configured case that does not reach it while other cases do",
                 mutants["a gross cost the configured case does not reach"])):
            got = _lifetime_page_failures(HTML, doc)
            for site in ("summary item", "card", "§11 heading"):
                phrase = f"{n - 1} of {n} stored cases"
                assert f"the {site} does not state {phrase!r}" in got, (
                    f"the page check passed the {site} against {why}: {got}")
            assert any("states 'in every stored case'" in f for f in got), got
        # POSITIVE CONTROL: a page that states the mixed result passes it.
        split = mutants["a stored case that does not reach the gross cost"]
        count = f"{n - 1} of {n} stored cases"
        mixed_page = (
            f"<li><b>The lifetime model</b> reaches the gross cost in {count}.</li>"
            f'<div class="card"><div class="big">Gross cost not settled</div><div class="lbl">'
            f"The model reaches the gross cost in {count}</div></div>"
            f'<h2 id="s11">11 · Payback: the model reaches the gross cost in {count}</h2>'
            "<table><tr><td>2026</td><td>1</td><td>$1</td><td>$2 <b>crosses the gross "
            'cost</b></td></tr></table><details class="sec" id="sec12">')
        assert _lifetime_page_failures(mixed_page, split) == [], (
            _lifetime_page_failures(mixed_page, split))
        for old, new in ((f"Payback: the model reaches the gross cost in {count}",
                          "Payback: the model reaches the gross cost in every stored case"),
                         ("Gross cost not settled", "Recovery not reached"),
                         (f"<b>The lifetime model</b> reaches the gross cost in {count}",
                          "<b>The lifetime model</b> reaches the gross cost")):
            assert mixed_page.count(old) == 1, old
            assert _lifetime_page_failures(mixed_page.replace(old, new), split), (
                f"the mixed-result check passed with {old!r} changed to {new!r}")
    if undated:
        for old, new in (("places break-even during 2024", "places break-even in fall 2024"),
                         ("reaches modeled break-even during 2024",
                          "reaches modeled break-even in fall 2024")):
            assert HTML.count(old) == 1, f"mutation site is not unique on the page: {old!r}"
            assert seasoned(_figure_text_321(HTML.replace(old, new))), (
                f"the season guard passed with {old!r} changed to {new!r}")
    return ("the §11 lifetime-payback recommendation box matches lifetime_payback.json: the "
            "gross cost from every stored case, each target in its own state, no season for "
            f"an undated crossing, and {len(mutants)} other artifact states each fail it; the "
            "summary, card, heading and table row state the same result")


def case_nem3_grandfathering_section_matches_the_artifact():
    """issue #112: the §13 'What NEM 2.0 grandfathering is worth' subsection
    is hand-written, not templated -- lock its NEM-2.0/NBT bill totals, the
    grandfathering-value gap, and the Delivery-only alternative against the
    live artifact.
    Spans the opening paragraph plus the 3 consecutive <p>s its split
    produced (issue #255)."""
    n3_path = ROOT / "data" / "nem3_grandfathering.json"
    assert n3_path.exists(), f"{n3_path} is committed public data and must exist"
    n3 = json.loads(n3_path.read_text())
    nem2 = n3["nem2"]["annual_bill_usd_modeled"]
    nbt = n3["nbt_counterfactual"]["NBT26"]
    alt = n3["generation_component_sensitivity"]["alternative_bills"]["NBT26"]

    m = re.search(r'<h3 id="nem-value-answer">.*?</p>(?:\s*<p>.*?</p>){3}', HTML, re.S)
    assert m, "§13 NEM-2.0-grandfathering subsection not found in index.html"
    section = m.group(0)

    # issue #112 review round 3: the <h3> heading itself independently
    # cites this same primary-to-Delivery-only range ("What NEM 2.0
    # grandfathering is worth: $A-$B/yr") -- a stale/swapped HEADING would
    # go undetected by the paragraph-body checks below, since the body's
    # own correct copy of the same two numbers (found anywhere in the whole
    # `section`, heading included) would already satisfy them regardless of
    # what the heading itself said. Scoped explicitly to the heading text.
    heading_end = section.index("</h3>")
    heading = section[:heading_end]
    expected_heading_range = f"{_fmt_usd2(nbt['grandfathering_value_usd'])}–{_fmt_usd2(alt['grandfathering_value_usd'])}/yr"
    assert expected_heading_range in heading, (
        f"the <h3> heading's own '{expected_heading_range}' range not found -- it may have "
        f"drifted from, or been swapped independently of, the paragraph body's own figures")

    # issue #112 review: bare presence checks don't associate each
    # total with its own scenario (NEM 2.0 vs NBT) or the two grandfathering
    # values with their own basis (primary vs Delivery-only) -- reversing
    # either pair left every check satisfied. Anchored to the report's own
    # labels (the two bill totals) and sequential document order (the two
    # grandfathering values, which share no distinguishing label of their
    # own in the prose).
    assert f"cost rises from {_fmt_usd2(nem2)} (NEM 2.0) to {_fmt_usd2(nbt['annual_bill_usd'])} (NBT)" in section, (
        "the ordered 'from $X (NEM 2.0) to $Y (NBT)' bill-total claim not found -- "
        "the two scenarios' totals may be reversed or stale")
    cursor = section.index("Modeled annual cost")
    gap_idx = section.find("a full-precision difference of", cursor)
    assert gap_idx != -1, "'a gap of' clause not found after the NEM2/NBT bill totals"
    assert f"{_fmt_usd2(nbt['grandfathering_value_usd'])}/yr" in section[gap_idx:gap_idx + 60], (
        "the primary grandfathering-value gap not found within its own clause")
    alt_idx = section.find("and gives a", gap_idx)
    assert alt_idx != -1, "'prices the same measured year at' (Delivery-only) clause not found"
    assert f"{_fmt_usd2(alt['grandfathering_value_usd'])}/yr" in section[alt_idx:alt_idx + 60], (
        "the Delivery-only alternative grandfathering value not found within its own clause")
    return "the §13 NEM-2.0-grandfathering subsection matches nem3_grandfathering.json"


def case_reprice_by_vintage_note_matches_the_artifact():
    """issue #112: the §7 'Model vs. actual' note is hand-written, not
    templated -- lock every one of its six decomposition terms and the
    residual, plus the totals they reconcile against, to the live
    artifact.

    Issue #112 adversarial review: an earlier version of this case
    checked each formatted value's presence ANYWHERE in the note, with no
    link to its own label -- two same-shaped values (e.g. the fixed-charge
    and delivery-vintage effects, both small negative dollar figures) could
    be silently swapped in the prose and this case would still pass, since
    both formatted strings still appear somewhere in the note. Each check
    below is anchored to a short, unique phrase of its own surrounding
    prose (drawn from the report's own wording) immediately before the
    number, so a swap breaks the anchor-plus-value pairing even though
    both values remain present in the note somewhere."""
    rv_path = ROOT / "data" / "reprice_by_vintage.json"
    assert rv_path.exists(), f"{rv_path} is committed public data and must exist"
    rv = json.loads(rv_path.read_text())

    m = re.search(r'<div class="note" data-label="Model vs\. actual">.*?</div>', HTML, re.S)
    assert m, "§7 'Model vs. actual' note not found in index.html"
    note = m.group(0)

    checks = [
        ("Actual current charges total", _fmt_usd2(rv["actual_total_sum"])),
        ("The NEM model gives", _fmt_usd2(rv["native_window_total"])),
        ("changes modeled cost by", f"−{_fmt_usd2(abs(rv['window_effect']))}"),
        ("next term changes modeled cost by", f"−{_fmt_usd2(abs(rv['generation_tou_window_effect']))}"),
        ("Billed TOU-only generation dollars are", f"{_fmt_usd2(abs(rv['generation_clean_tou_effect']))} below"),
        ("A", f"+{_fmt_usd2(rv['delivery_pcia_restart_artifact_usd'])}"),
        ("Clean Impact Plus adds", _fmt_usd2(rv['cip_adder_usd'])),
        ("The state surcharge tax adds", _fmt_usd2(rv['state_surcharge_tax_usd'])),
        ("Historical fixed charges change modeled cost by", f"−{_fmt_usd2(abs(rv['fixed_charge_vintage_effect']))}"),
        ("read from the bills, change it by", f"−{_fmt_usd2(abs(rv['delivery_vintage_effect']))}"),
        ("changes explain", f"−{_fmt_usd2(abs(rv['total_vintage_effect']))}"),
        ("The remaining", f"−{_fmt_usd2(abs(rv['residual_total']))}"),
    ]
    # Each anchor is searched for STARTING right after the previous anchor's
    # own position (not from the top of the note each time), and its value
    # must appear within a short window after it -- this both disambiguates
    # anchor phrases that legitimately repeat (e.g. "accounts for only"
    # appears twice: once for window_effect, once for total_vintage_effect)
    # and, per the finding above, defeats a swap: a value printed next to
    # the WRONG anchor's own nearby text fails the windowed search even
    # though it's still present somewhere else in the note.
    cursor = 0
    for anchor, value in checks:
        anchor_idx = note.find(anchor, cursor)
        assert anchor_idx != -1, f"§7 'Model vs. actual' note: anchor phrase {anchor!r} not found (in order) after position {cursor}"
        window = note[anchor_idx:anchor_idx + 120]
        assert value in window, (
            f"§7 'Model vs. actual' note: {value!r} not found within 120 chars "
            f"after anchor {anchor!r} -- either drifted from its own artifact "
            f"field or been swapped with a neighboring figure")
        cursor = anchor_idx + len(anchor)
    # THE GENERATION TERM IS A MEASURED DIFFERENCE, NOT AN ISOLATED CAUSE
    # (issue #321, review 4 finding 10). The artifact says no run changes only
    # the TOU calendar; the note must say the same and must not name window
    # shape as the cause. The identity is checked here in whole cents.
    assert rv["generation_clean_tou_effect"] < 0 < rv["delivery_pcia_restart_artifact_usd"]
    assert (round(rv["generation_clean_tou_effect"] * 100)
            + round(rv["delivery_pcia_restart_artifact_usd"] * 100)
            == round(rv["generation_tou_window_effect"] * 100)), "the term's two parts do not add up"
    for field in ("generation_tou_window_effect_meaning", "generation_clean_tou_effect_meaning"):
        assert "no run changes only the tou calendar" in rv[field].lower(), rv[field]
    for limit in ("It is a measured difference between billed and modeled dollars; its cause "
                  "is not isolated.",
                  "No run changes only the TOU calendar, so the share that window shape "
                  "causes is not determined."):
        assert limit in note, f"§7 'Model vs. actual' note: {limit!r} not found in it"
    for claim in ("It reflects TOU window shape", "the same window-shape effect"):
        assert claim not in note, f"the note attributes the generation term to a cause: {claim!r}"
    return "the §7 'Model vs. actual' note's decomposition terms match reprice_by_vintage.json"


def case_soiling_annual_economics_matches_the_artifact():
    """issue #112: the §12 soiling-range paragraph is hand-written, not
    templated -- lock its $/yr loss bracket against the live artifact's
    two scenario estimates."""
    sr_path = ROOT / "data" / "soiling_results.json"
    assert sr_path.exists(), f"{sr_path} is committed public data and must exist"
    sr = json.loads(sr_path.read_text())
    lo = sr["annual_economics"]["scenario_A_this_years_evidence"]["annual_lost_usd_at_0.315"]
    hi = sr["annual_economics"]["scenario_B_2024_cleaning_evidence"]["annual_lost_usd_at_0.315"]

    m = _SOILING_PARAGRAPH_RE.search(HTML)
    assert m, "§12 soiling-range paragraph not found in index.html"
    para = m.group(0)
    assert f"${round(lo)}–{round(hi)}/yr" in para, (
        f"soiling loss bracket ${round(lo)}-{round(hi)}/yr not found in the §12 paragraph")
    return "the §12 soiling-range paragraph's $/yr loss bracket matches soiling_results.json"


# The §12 re-soiling paragraph. It OPENS on the bracket sentence, because that
# sentence is the template's fixed prose around {{SOILING_RATE_RANGE}} (issue
# #217): the evidence the bracket rests on is the TODO block that follows it.
_SOILING_PARAGRAPH_RE = re.compile(
    r"<p>The evidence supports a broad soiling estimate.*?</p>\s*<p>These estimates.*?</p>", re.S)
# The rate bracket that sentence states -- the figure SOILING_RATE_RANGE
# renders. Captured WITHOUT the leading "~", which is prose, not token output.
_SOILING_BRACKET_RE = re.compile(
    r"a broad soiling estimate of about <b>([\d.]+–[\d.]+%/month)</b>")


def case_soiling_rate_bracket_matches_the_token_that_renders_it():
    """issue #137 AC3: §12 states the soiling rate bracket as a hand-written
    figure, and report_tokens.SOILING_RATE_RANGE derives the same bracket from
    data/soiling_results.json's two scenarios. They drifted: the token rendered
    both ends at one decimal, so scenario A's 0.449 %/month printed as "0.4"
    while index.html published 0.45 -- a lower soiling rate in the token than
    on the page, with nothing failing.

    This pins one against the other, so neither end can move alone. Rewriting
    the paragraph's bracket without regenerating the token fails here, and so
    does changing the token's precision or its scenario inputs without
    rewriting the page."""
    rt = _report_tokens()
    m = _SOILING_PARAGRAPH_RE.search(HTML)
    assert m, "§12 soiling-range paragraph not found in index.html"
    para = m.group(0)
    b = _SOILING_BRACKET_RE.search(para)
    assert b, ("§12's 'the full bracket the evidence allows, <b>~...%/month</b>' figure "
               "was not found in the soiling paragraph -- that bracket is what this case "
               "pins SOILING_RATE_RANGE to, so it cannot be checked at all if the page "
               "stops publishing it")
    published = b.group(1)
    rendered = rt.resolve_token("SOILING_RATE_RANGE")
    assert rendered == published, (
        f"§12 publishes a soiling rate bracket of ~{published}, but "
        f"SOILING_RATE_RANGE renders {rendered!r} from data/soiling_results.json's own "
        "scenario rates -- the page and the token that is supposed to fill it state "
        "different rates of soiling")
    return (f"§12's soiling rate bracket (~{published}) is the value SOILING_RATE_RANGE "
            "renders from soiling_results.json's two scenario rates")


# The §12 cleaning heading, and the two figures it can be filled from.
_CLEANING_HEADING_RE = re.compile(
    r"<h3>[^<]*?cleaning: \$[\d,]+ cost and ([-+]?[\d.]+%) production gain")
# The section's own conclusion, three lines below that heading.
_CLEANING_DIFF_IN_DIFF_RE = re.compile(r"(?:Difference-in-differences: |difference-in-differences estimate is )([-+]?[\d.]+%)")
# The cleaned year's row in the per-year windows table -- the OTHER statistic,
# each year's own raw post ÷ pre ratio.
_CLEANING_RAW_RATIO_RE = re.compile(
    r'<tr class="win"><td>\d{4} — cleaned [^<]*</td>(?:<td>[^<]*</td>){2}'
    r"<td><b>([\d.]+)</b></td>")


def case_cleaning_effect_heading_matches_the_sections_own_conclusion():
    """issue #138: §12's h3 states the cleaning's effect and the paragraph
    below the windows table concludes with the difference-in-differences
    estimate against the control years. They are the same claim, so they must
    be the same figure -- and CLEANING_EFFECT_PCT, the token that fills that
    heading, must BE it.

    It was not. The token computed the cleaned year's naive post/pre window
    ratio (+5.1%), the statistic the windows table publishes per year as
    CLEANED_RATIO, so a mechanical fill printed one figure directly above a
    paragraph stating the other. Both statistics are legitimate and both are
    kept; what is pinned here is which one heads the section.

    The token half resolves through report_tokens (defined below, called at
    run time), and the ONLY survivable failure is a checkout without the
    private archive -- exactly as in the heading-verdict agreement case."""
    sr_path = ROOT / "data" / "soiling_results.json"
    assert sr_path.exists(), f"{sr_path} is committed public data and must exist"
    sc = json.loads(sr_path.read_text())["sanity_check_2024_cleaning"]
    expected = f"{sc['known_cleaning_gain_pct']:+.1f}%"

    m = _CLEANING_HEADING_RE.search(HTML)
    assert m, "§12's cleaning h3 not found in index.html"
    heading = m.group(1)
    assert heading == expected, (
        f"§12's cleaning heading states {heading!r}, but soiling_results.json's "
        f"sanity_check_2024_cleaning.known_cleaning_gain_pct is {expected!r}")

    m = _CLEANING_DIFF_IN_DIFF_RE.search(HTML)
    assert m, "§12's difference-in-differences conclusion not found in index.html"
    assert m.group(1) == expected, (
        f"§12 concludes with a difference-in-differences of {m.group(1)!r} while its "
        f"own heading states {heading!r} -- the heading and the conclusion it heads "
        "state one figure")

    # The statistic the heading must NOT be: the cleaned year's own raw
    # post ÷ pre ratio, published one table up. It counts the seasonal decline
    # every control year also shows, so it reads several points lower.
    m = _CLEANING_RAW_RATIO_RE.search(HTML)
    assert m, "the cleaned year's row in §12's windows table not found in index.html"
    raw = f"{(float(m.group(1)) - 1) * 100:+.1f}%"
    assert heading != raw, (
        f"§12's heading states {heading!r}, which is the windows table's raw post ÷ pre "
        "ratio for the cleaned year, not the difference-in-differences estimate the "
        "section concludes with")

    if str(ROOT / "analysis") not in sys.path:
        sys.path.insert(0, str(ROOT / "analysis"))
    import household
    archive, loader = household.PATH.is_file(), household.__file__
    try:
        import report_tokens as rt
        resolved = rt.resolve_token("CLEANING_EFFECT_PCT")
    except SystemExit as e:                       # pragma: no cover - archive-dependent
        assert _missing_archive_exit(e, archive, loader), (
            f"CLEANING_EFFECT_PCT could not be resolved, and NOT because this checkout "
            f"lacks the private archive (present: {archive}): {e}")
        return ("§12's cleaning heading and its difference-in-differences conclusion "
                f"both state {expected}, the artifact's own gain, and neither is the "
                f"raw window ratio {raw}; CLEANING_EFFECT_PCT not compared ({e})")
    assert resolved == expected, (
        f"CLEANING_EFFECT_PCT resolves to {resolved!r}, but the §12 heading it fills "
        f"states {heading!r} and the section concludes with the same figure -- the "
        f"token must state the artifact's difference-in-differences gain {expected!r}"
        + (f", not the raw window ratio {raw!r}" if resolved == raw else ""))
    return ("§12's cleaning heading, its difference-in-differences conclusion and "
            f"CLEANING_EFFECT_PCT all state {expected} (soiling_results.json's "
            f"known_cleaning_gain_pct), distinct from the windows table's raw "
            f"post ÷ pre ratio {raw}")


_EXAMPLE_HOUSEHOLD = ROOT / "household.example.yaml"


def _report_tokens():
    """report_tokens, importable with no private archive.

    The cases below never read private/household.yaml -- they stand a synthetic
    cleaning history in for it (see _cleaning_history) -- so unlike the
    agreement cases above there is no archive-absent outcome to pardon here."""
    if str(ROOT / "analysis") not in sys.path:
        sys.path.insert(0, str(ROOT / "analysis"))
    import report_tokens as rt
    return rt


class _cleaning_history:
    """The committed household.example.yaml standing in for private/
    household.yaml, with ONE cleaning_history written into it.

    §12's cleaning claim spans two files -- the dated event comes from
    cleaning_history, the measured gain from data/soiling_results.json -- and
    the defect these cases pin lives in how the two are matched. Driving it
    from the REAL history proves nothing: this household happens to record the
    measured cleaning first, so first-entry and measured-entry are the same
    record and every wrong rule passes. So the history is synthetic, the
    artifact is the committed one, and nothing is written to disk.

    Restores report_tokens' view of the household on the way out, including
    when the body raises -- the cases after these read the real archive."""

    def __init__(self, rt, entries):
        self.rt, self.entries = rt, entries

    def __enter__(self):
        import yaml
        node = yaml.safe_load(_EXAMPLE_HOUSEHOLD.read_text())
        node["cleaning_history"] = [dict(e) for e in self.entries]
        self.old_cache, self.old_path = self.rt.hh._cache, self.rt.hh.PATH
        self.rt.hh._cache, self.rt.hh.PATH = node, _EXAMPLE_HOUSEHOLD
        return node

    def __exit__(self, *exc):
        self.rt.hh._cache, self.rt.hh.PATH = self.old_cache, self.old_path
        return False


def _measured_cleaning_date():
    """The date soiling_analysis.py says it measured the gain for -- read off
    the artifact, never written here as a literal."""
    sc = json.loads((ROOT / "data" / "soiling_results.json").read_text())[
        "sanity_check_2024_cleaning"]
    return dt.date.fromisoformat(sc["cleaning_date"]), sc["known_cleaning_gain_pct"]


def _study_days():
    with open(ROOT / "data" / "cleaning_study_daily.csv", newline="") as f:
        return sorted((dt.datetime.strptime(r["date"], "%Y%m%d").date(),
                       float(r["generated_kwh"])) for r in csv.DictReader(f))


def _other_cleaning_date():
    """A date that is NOT the measured one but still has a 30-day window on
    both sides inside the cleaning study -- so a household whose history holds
    only this one still renders the windows table, and the only thing the
    mismatch can take away is the gain."""
    days = [d for d, _kwh in _study_days()]
    other = days[len(days) // 2]
    measured, _gain = _measured_cleaning_date()
    assert other != measured, (
        "the cleaning study's median day IS the measured cleaning date; pick another "
        "stand-in date for the non-matching cases")
    return other


def _window_ratio(clean_date):
    """The raw post ÷ pre median ratio around one date, recomputed here rather
    than through report_tokens' own helper."""
    parsed = _study_days()
    pre = sorted(kwh for d, kwh in parsed
                 if clean_date - dt.timedelta(days=30) <= d < clean_date)
    post = sorted(kwh for d, kwh in parsed
                  if clean_date < d <= clean_date + dt.timedelta(days=30))
    assert pre and post, f"the cleaning study does not bracket {clean_date}"

    def median(xs):
        n = len(xs)
        return xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2

    return median(pre), median(post)


def _resolution_failures(rt):
    """{token: what went wrong} for every non-gap token that will not render.

    Catches BaseException, not SystemExit: the point of the no-match case is
    that NOTHING escapes, and a token family that started raising KeyError or
    ValueError past resolve_token's own conversion would satisfy a
    SystemExit-only check while still taking the report down."""
    out = {}
    for name, spec in rt.TOKENS.items():
        if spec.get("kind") == "gap":
            continue
        try:
            rt.resolve_token(name, spec)
        except BaseException as e:                # noqa: BLE001 - that is the assertion
            out[name] = f"{type(e).__name__}: {e}"
    return out


def case_cleaning_heading_is_the_templates_h3_line_rendered():
    """issue #217: §12's h3 in index.html read "+11.8% production gain" while
    the template's h3 line rendered "+11.8% production gain, difference-in-
    differences vs the control years" (CLEANING_EFFECT_CLAIM, issue #168) and
    "August 12, 2024" where the page wrote "8/12/2024". The regex pin above
    accepted both, so a regeneration produced a different heading with nothing
    failing.

    The heading names the method because the token was designed to (the
    paragraph under the windows table is where the arithmetic lives, the
    heading is where the claim is), so the page follows the template: this
    renders the template's own h3 line, token by token, and requires that line
    verbatim in index.html. Either side moving alone fails here. The only
    survivable failure is a checkout without the private archive, exactly as
    in the heading-verdict agreement case."""
    lines = [ln for ln in TEMPLATE_HTML.splitlines() if "{{CLEANING_EFFECT_CLAIM}}" in ln]
    assert len(lines) == 1, (
        f"report-template.html carries {{{{CLEANING_EFFECT_CLAIM}}}} on {len(lines)} lines; "
        "this case renders the one §12 h3 line")
    line, = lines
    assert line.startswith("<h3>") and line.endswith("</h3>"), (
        f"the CLEANING_EFFECT_CLAIM line is no longer a one-line h3: {line!r}")
    if str(ROOT / "analysis") not in sys.path:
        sys.path.insert(0, str(ROOT / "analysis"))
    import household
    archive, loader = household.PATH.is_file(), household.__file__
    rt = _report_tokens()
    names = sorted(set(re.findall(r"\{\{([A-Z0-9_]+)\}\}", line)))
    try:
        rendered = re.sub(r"\{\{([A-Z0-9_]+)\}\}",
                          lambda m: rt.resolve_token(m.group(1)), line)
    except BaseException as e:                    # noqa: BLE001 - archive-gated
        assert _missing_archive_exit(e, archive, loader), (
            f"the §12 h3 line could not be rendered, and NOT because this checkout lacks "
            f"the private archive (present: {archive}): {type(e).__name__}: {e}")
        return (f"§12's h3 line ({len(names)} tokens) not rendered: this checkout has no "
                f"private archive ({e})")
    assert rendered in HTML, (
        f"index.html's §12 cleaning h3 is not the template's h3 line rendered:\n"
        f"  template renders: {rendered}\n"
        f"  page carries:     {(_CLEANING_HEADING_RE.search(HTML) or [''])[0]!r}\n"
        "the heading names the cleaning, its price, the gain, the method and the "
        "evidence pill from tokens; the page has to carry exactly what they render")
    return (f"index.html's §12 cleaning h3 is the template's h3 line rendered verbatim "
            f"({len(names)} tokens: {', '.join(names)})")


# The card's label starts with one of three fixed prefixes _free_win_card_label
# can return (Free win / No modeled saving / Costs money here -- see
# report_tokens.py's S0_FREE_WIN_CARD_LABEL); the rest of the line is the
# free-fix noun, which varies by household and is not pinned here.
_S0_FREE_WIN_CARD_RE = re.compile(
    r'<div class="card"><div class="big">[^<]*</div><div class="lbl">'
    r'(?:Free win|No modeled saving|Costs money here):[^<]*</div></div>')


def case_s0_free_win_card_is_the_templates_card_line_rendered():
    """issue #136 (fix round 1): index.html's committed §0 free-win card read
    "~$1,220/yr" against two separate defects, neither caught by any existing
    case -- this card had NO consistency pin at all before this one.

    First, the sigil: S0_FREE_WIN_CARD_FIGURE hedged with usd0_tilde_signed
    while EV_FIX_SAVINGS_100 and EV_FIX_SAVINGS_80, reading the very same
    behavior_rebuild.json scenario field at the same cents precision, were
    bare -- report_tokens.py's own "~" rule (above _usd0_tilde) says all
    three take the same sigil, and the token now renders bare.

    Second, and independently of the sigil, the DIGITS were stale: on the
    committed archive the token resolves to $1,221 (behavior_rebuild.json's
    scenarios.a.saved is 1220.85, and usd0's whole-dollar rounding is
    :,.0f, which rounds .85 up), not the $1,220 index.html carried. That
    one-dollar drift is the same class issue #276 pinned elsewhere: a live
    template token with no test reading its rendered card, so a stale
    figure or a stale sigil can sit in the shipped page indefinitely.

    Renders the template's own card line, token by token, and requires it
    verbatim in index.html -- both halves at once, the same way the §12
    heading case above does it, so a future edit to either token or to this
    card's markup is checked without a new case."""
    lines = [ln for ln in TEMPLATE_HTML.splitlines()
             if "{{S0_FREE_WIN_CARD_FIGURE}}" in ln and '<div class="card">' in ln]
    assert len(lines) == 1, (
        f"report-template.html carries {{{{S0_FREE_WIN_CARD_FIGURE}}}} inside "
        f'\'<div class="card">\' markup on {len(lines)} lines (the item-2 TODO '
        "comment also names the token, by design, and is excluded here); this case "
        "renders the one live §0 card line")
    line, = lines
    assert "{{S0_FREE_WIN_CARD_LABEL}}" in line, (
        f"the §0 free-win card line no longer pairs the figure with its label: {line!r}")
    if str(ROOT / "analysis") not in sys.path:
        sys.path.insert(0, str(ROOT / "analysis"))
    import household
    archive, loader = household.PATH.is_file(), household.__file__
    rt = _report_tokens()
    names = sorted(set(re.findall(r"\{\{([A-Z0-9_]+)\}\}", line)))
    try:
        rendered = re.sub(r"\{\{([A-Z0-9_]+)\}\}",
                          lambda m: rt.resolve_token(m.group(1)), line)
    except BaseException as e:                    # noqa: BLE001 - archive-gated
        assert _missing_archive_exit(e, archive, loader), (
            f"the §0 free-win card line could not be rendered, and NOT because this "
            f"checkout lacks the private archive (present: {archive}): "
            f"{type(e).__name__}: {e}")
        return (f"§0 free-win card line ({len(names)} tokens) not rendered: this "
                f"checkout has no private archive ({e})")
    assert rendered in HTML, (
        f"index.html's §0 free-win card is not the template's card line rendered:\n"
        f"  template renders: {rendered}\n"
        f"  page carries:     {(_S0_FREE_WIN_CARD_RE.search(HTML) or [''])[0]!r}\n"
        "the card states the free fix's own annual saving and its label from tokens; "
        "the page has to carry exactly what they render, sigil and digits both")
    return (f"index.html's §0 free-win card is the template's card line rendered "
            f"verbatim ({len(names)} tokens: {', '.join(names)})")


# The three prose sites carrying both EV_FIX_SAVINGS_100 and EV_FIX_SAVINGS_80
# together, as FIXED SURROUNDING PROSE with the two token renders substituted
# in -- report-template.html never carries this as one live {{TOKEN}} line
# (both figures are cited from an LLM-authored paragraph, per report-
# template.html:282/518's TODO instructions), so there is no template line to
# render the way the §0 card and §12 heading cases above do it. The fixed
# text is pinned by hand instead; a future rewording of any of these three
# sentences is expected to update its own entry here, the same way
# _EV_HOUSEHOLD_LITERALS documents its own fixed prose.
_EV_FIX_SAVINGS_PROSE_SITES = (
    ("§0's 'Fix EV charging timing' bullet",
     "Moving all of it to super-off-peak saves {ev100}/yr at 100% compliance, "
     "{ev80} at 80% (§9)."),
    ("§7's 'EV charging discipline' bullet",
     "<b>EV charging discipline: {ev100}/yr at 100% compliance, {ev80} at 80%</b>:"),
    ("§9's session-detection paragraph",
     "It estimates {ev100}/yr at full compliance, or {ev80} at 80%."),
)


def case_ev_fix_savings_100_and_80_render_bare_in_every_prose_site():
    """issue #136, fix round 2 (reviewer finding 1b). The #136 sigil fix
    itself had no page-level regression test: reintroducing index.html:212's
    hand-typed "~" left test_report_consistency.py fully green, verified
    directly by the round-2 review. This closes that gap for
    EV_FIX_SAVINGS_100/EV_FIX_SAVINGS_80's three prose sites (index.html's §0
    bullet, §7 bullet and §9 paragraph, all three stating both figures
    together), the same way case_s0_free_win_card_is_the_templates_card_line_
    rendered closes it for the §0 card.

    Renders both tokens LIVE and requires each site's fixed prose, with the
    live renders substituted in, verbatim in index.html. A tilde reintroduced
    at either token, or a digit drifting away from either artifact, breaks
    the substituted string and this fails at the specific site."""
    if str(ROOT / "analysis") not in sys.path:
        sys.path.insert(0, str(ROOT / "analysis"))
    import household
    archive, loader = household.PATH.is_file(), household.__file__
    rt = _report_tokens()
    try:
        ev100 = rt.resolve_token("EV_FIX_SAVINGS_100")
        ev80 = rt.resolve_token("EV_FIX_SAVINGS_80")
    except BaseException as e:                    # noqa: BLE001 - archive-gated
        assert _missing_archive_exit(e, archive, loader), (
            f"EV_FIX_SAVINGS_100/80 could not be rendered, and NOT because this "
            f"checkout lacks the private archive (present: {archive}): "
            f"{type(e).__name__}: {e}")
        return f"EV fix savings prose sites not checked: this checkout has no private archive ({e})"
    missing = []
    for label, template in _EV_FIX_SAVINGS_PROSE_SITES:
        expected = template.format(ev100=ev100, ev80=ev80)
        if expected not in HTML:
            missing.append((label, expected))
    assert not missing, (
        "index.html does not carry EV_FIX_SAVINGS_100/80's current render "
        f"({ev100!r}/{ev80!r}) verbatim at: "
        + "; ".join(f"{label} (expected {expected!r})" for label, expected in missing)
        + ". A hand-typed sigil or a stale digit at any of these sites is not caught "
          "by any other case")
    return (f"index.html carries EV_FIX_SAVINGS_100 ({ev100!r}) and EV_FIX_SAVINGS_80 "
            f"({ev80!r}) verbatim at all {len(_EV_FIX_SAVINGS_PROSE_SITES)} prose sites")


# The §0 bullet naming the battery's price-aware and post-EV-fix savings
# together -- fixed prose, not a literal {{TOKEN}} template line, for the
# same reason as the EV-fix sites above (report-template.html's item-4 and
# rec-box examples are TODO-comment prose, never live markup).
_S0_BATTERY_CLAUSE_TEMPLATE = (
    "a hypothetical Powerwall 3 saves a modeled <b>{price_aware}/yr at June 1, 2026 rates</b>. "
    "A single integrated shift-then-battery run gives <b>{marginal}/yr after the EV fix</b>.")


def case_s0_battery_clause_renders_both_battery_savings_bare():
    """issue #136, fix round 2 (reviewer finding 1b). Reintroducing
    index.html:212's hand-typed "~" in front of $2,328 (BATTERY_SAVINGS_
    PRICE_AWARE) left test_report_consistency.py fully green, verified
    directly by the round-2 review -- the BATTERY_MARGINAL_SAVINGS /
    BATTERY_SAVINGS_PRICE_AWARE pair named in issue #136's own table had no
    page-level pin at all.

    Renders both tokens LIVE and requires the §0 sentence naming them
    together, with both live renders substituted in, verbatim in index.html.
    A tilde reintroduced at either token breaks the substituted string."""
    if str(ROOT / "analysis") not in sys.path:
        sys.path.insert(0, str(ROOT / "analysis"))
    import household
    archive, loader = household.PATH.is_file(), household.__file__
    rt = _report_tokens()
    try:
        price_aware = rt.resolve_token("BATTERY_SAVINGS_PRICE_AWARE")
        marginal = rt.resolve_token("BATTERY_MARGINAL_SAVINGS")
    except BaseException as e:                    # noqa: BLE001 - archive-gated
        assert _missing_archive_exit(e, archive, loader), (
            f"BATTERY_SAVINGS_PRICE_AWARE/BATTERY_MARGINAL_SAVINGS could not be "
            f"rendered, and NOT because this checkout lacks the private archive "
            f"(present: {archive}): {type(e).__name__}: {e}")
        return ("§0 battery clause not checked: this checkout has no private "
                f"archive ({e})")
    expected = _S0_BATTERY_CLAUSE_TEMPLATE.format(price_aware=price_aware, marginal=marginal)
    assert expected in HTML, (
        "index.html's §0 battery clause does not carry BATTERY_SAVINGS_PRICE_AWARE "
        f"({price_aware!r}) and BATTERY_MARGINAL_SAVINGS ({marginal!r})'s current "
        f"renders verbatim: expected {expected!r} somewhere in the page. A hand-typed "
        "sigil in front of either figure is not caught by any other case")
    return (f"index.html's §0 battery clause carries BATTERY_SAVINGS_PRICE_AWARE "
            f"({price_aware!r}) and BATTERY_MARGINAL_SAVINGS ({marginal!r}) verbatim")


def case_cleaning_heading_and_gain_describe_the_same_event():
    """issue #138: the §12 h3 names a cleaning ({{CLEANING_DATE}},
    {{CLEANING_PRICE}}) and states a measured gain ({{CLEANING_EFFECT_PCT}}) in
    one sentence, so both halves must come off the SAME record.

    The gain is soiling_analysis.py's difference-in-differences estimate for
    one dated event -- that module pins its own block to that record and says
    the figure "must never be attributed to any other event". The heading's
    date and price used to come off cleaning_history's FIRST entry instead,
    which the intake file guarantees nothing about. A household that records
    its cleanings newest-first, or has more than one, published a heading
    naming one cleaning and measuring another.

    Driven with the measured cleaning SECOND in the list, where a first-entry
    rule and a matched-entry rule disagree."""
    rt = _report_tokens()
    measured, gain = _measured_cleaning_date()
    other = _other_cleaning_date()
    entries = [{"date": other, "cost_usd": 90},
               {"date": measured, "cost_usd": 250},
               {"date": measured + dt.timedelta(days=400), "cost_usd": 310}]
    with _cleaning_history(rt, entries):
        rendered = {t: rt.resolve_token(t) for t in
                    ("CLEANING_EFFECT_PCT", "CLEANING_DATE", "CLEANING_DATE_SHORT",
                     "CLEANING_YEAR", "CLEANING_PRICE", "CLEANED_PRE_MEDIAN",
                     "CLEANED_POST_MEDIAN", "CLEANED_RATIO")}

    assert rendered["CLEANING_EFFECT_PCT"] == f"{gain:+.1f}%", (
        f"CLEANING_EFFECT_PCT rendered {rendered['CLEANING_EFFECT_PCT']!r}, not the "
        f"artifact's measured gain {gain:+.1f}%")
    expected = {
        "CLEANING_DATE": f"{calendar.month_name[measured.month]} {measured.day}, "
                         f"{measured.year}",
        "CLEANING_DATE_SHORT": f"{_MONTH_ABBR[measured.month]} {measured.day}",
        "CLEANING_YEAR": str(measured.year),
        "CLEANING_PRICE": "$250",
    }
    for token, want in expected.items():
        assert rendered[token] == want, (
            f"§12's heading states {rendered['CLEANING_EFFECT_PCT']}, the gain measured "
            f"for the {measured} cleaning, but {token} rendered {rendered[token]!r} "
            f"instead of {want!r} -- the heading names one cleaning and states another "
            "one's figure")

    # The windows table under that heading is the same event's evidence, so it
    # moves with it: its medians must bracket the measured date, not entry #1's.
    pre, post = _window_ratio(measured)
    assert (rendered["CLEANED_PRE_MEDIAN"], rendered["CLEANED_POST_MEDIAN"]) == \
        (f"{pre:,.1f}", f"{post:,.1f}"), (
            f"§12's windows row rendered {rendered['CLEANED_PRE_MEDIAN']}/"
            f"{rendered['CLEANED_POST_MEDIAN']} kWh/day, but the 30-day medians around "
            f"the {measured} cleaning are {pre:,.1f}/{post:,.1f}")
    # :,.3f, matching CLEANED_RATIO's own fmt="num3" (issue #276): the value is
    # already round(post / pre, 3), and a two-decimal fmt here printed the same
    # windows-table ratio column at a different precision than the control-year
    # rows beside it (report_blocks._s12_control_year_rows, which prints three).
    assert rendered["CLEANED_RATIO"] == f"{round(post / pre, 3):,.3f}", (
        f"CLEANED_RATIO rendered {rendered['CLEANED_RATIO']!r} against a hand-computed "
        f"{round(post / pre, 3)} around the measured cleaning")
    return (f"with the measured cleaning second in cleaning_history, §12's heading names "
            f"{rendered['CLEANING_DATE']} ({rendered['CLEANING_PRICE']}) and states "
            f"{rendered['CLEANING_EFFECT_PCT']} -- one event")


def _report_blocks():
    """report_blocks, importable with no private archive -- the same pattern
    _report_tokens() uses one function up."""
    if str(ROOT / "analysis") not in sys.path:
        sys.path.insert(0, str(ROOT / "analysis"))
    import report_blocks as rb
    return rb


# The §12 windows-table row that names THIS household's own measured cleaning
# (as opposed to case_cleaning_heading_and_gain_describe_the_same_event's
# synthetic history above): the one template line with four {{CLEANED_*}}/
# {{CLEANING_*}} tokens in it, rendered against the real archive.
_CLEANED_RATIO_ROW_RE = re.compile(
    r"<tr class=\"win\"><td>\{\{CLEANING_YEAR\}\} — cleaned \{\{CLEANING_DATE_SHORT\}\}"
    r"</td><td>\{\{CLEANED_PRE_MEDIAN\}\}</td><td>\{\{CLEANED_POST_MEDIAN\}\}</td>"
    r"<td><b>\{\{CLEANED_RATIO\}\}</b></td></tr>")


def case_cleaned_ratio_row_is_the_templates_row_rendered():
    """issue #276: CLEANED_RATIO used to render at fmt="num2" (two decimals,
    "1.05") while the control-year rows beside it in the SAME column
    (report_blocks._s12_control_year_rows) print three ("0.922"), so one
    table column carried the same statistic at two precisions and the page's
    own "1.051" matched neither token render exactly. Fixed by giving
    CLEANED_RATIO fmt="num3" -- this pins the whole windows-table row (all
    four tokens) as the template renders it today, verbatim in index.html, so
    a precision regression on any one of them fails here instead of only in
    the synthetic-history case above. The only survivable failure is a
    checkout without the private archive."""
    m = _CLEANED_RATIO_ROW_RE.search(TEMPLATE_HTML)
    assert m, ("report-template.html's §12 windows-table row for the measured "
               "cleaning year was not found by this pin's regex -- the row's "
               "markup changed; re-anchor the pin")
    line = m.group(0)
    if str(ROOT / "analysis") not in sys.path:
        sys.path.insert(0, str(ROOT / "analysis"))
    import household
    archive, loader = household.PATH.is_file(), household.__file__
    rt = _report_tokens()
    try:
        rendered = re.sub(r"\{\{([A-Z0-9_]+)\}\}",
                          lambda mo: rt.resolve_token(mo.group(1)), line)
    except BaseException as e:                    # noqa: BLE001 - archive-gated
        assert _missing_archive_exit(e, archive, loader), (
            f"the §12 windows-table row could not be rendered, and NOT because this "
            f"checkout lacks the private archive (present: {archive}): "
            f"{type(e).__name__}: {e}")
        return ("§12's windows-table row not rendered: this checkout has no private "
                f"archive ({e})")
    assert rendered in HTML, (
        f"index.html's §12 windows-table row for the measured cleaning year is not the "
        f"template's row rendered:\n  template renders: {rendered}\n"
        "the row's four CLEANED_*/CLEANING_* tokens have to match the page exactly, "
        "precision included")
    return f"index.html's §12 measured-cleaning-year row is the template row rendered verbatim: {rendered}"


def case_control_year_rows_render_the_generators_no_cleaning_label():
    """issue #276: the page's control-year rows read "2021" while
    report_blocks._s12_control_year_rows -- the "data" builder s12#2 that
    actually fills them (a mechanical loop, not a {{TOKEN}}) -- has always
    labelled them "2021 (no cleaning)". The table's own header ("Year") never
    states that these rows exclude the cleaning year, so the generator's
    label is the more informative one and the page has to adopt it verbatim,
    rather than the generator dropping it. Also pins the ratio cell at three
    decimals (fixed alongside CLEANED_RATIO's own precision -- round(x, 3)
    prints a bare "0.94" for 2025's ratio unless the cell formats to :.3f).
    Archive-gated: s12#2 reads private/household.yaml's cleaning_history."""
    rb = _report_blocks()
    if str(ROOT / "analysis") not in sys.path:
        sys.path.insert(0, str(ROOT / "analysis"))
    import household
    archive, loader = household.PATH.is_file(), household.__file__
    try:
        rows = rb.DATA_BUILDERS["s12#2"]()
    except BaseException as e:                    # noqa: BLE001 - archive-gated
        assert _missing_archive_exit(e, archive, loader), (
            f"s12#2's control-year rows could not build, and NOT because this checkout "
            f"lacks the private archive (present: {archive}): {type(e).__name__}: {e}")
        return f"s12#2 not built: this checkout has no private archive ({e})"
    assert rows, "s12#2 (control-year rows) built no rows against the real archive"
    for row in rows.splitlines():
        assert row in HTML, (
            f"index.html is missing (or has drifted from) a §12 control-year row "
            f"s12#2 builds today: {row!r}")
    return f"index.html's §12 control-year rows are s12#2's builder output verbatim ({len(rows.splitlines())} rows)"


# The §12 <summary> teaser line: {{SEC12_TEASER}} followed immediately by the
# s12#1 TODO comment, which CLASSIFICATION marks vestigial (report_blocks.
# DATA_BUILDERS["s12#1"] always resolves it to "") because the token already
# states the section's full conclusion. Both holes have to be filled to get
# the line generate_report.py actually publishes.
_SEC12_TEASER_LINE_RE = re.compile(
    r'<span class="teaser">\{\{SEC12_TEASER\}\}<!--.*?--></span>', re.S)


def case_sec12_teaser_is_rendered_verbatim():
    """issue #276: SEC12_TEASER used to render only "the {date} cleaning
    measured a {gain}% production gain" -- half of section 12's own
    conclusion -- while index.html's <summary> teaser stated a full verdict
    sentence (the gain AND whether a routine cleaning still pays for itself).
    REPORT-REQUIREMENTS.md section 10 requires a <summary> teaser to carry the section's
    whole one-line conclusion, so the token was extended to state both halves
    (built from the same cadence-model figures CLEANING_SINGLE_VALUE_RANGE
    already publishes) and the page now has to carry exactly what it renders.
    Archive-gated like the other §12 template-line pins above."""
    m = _SEC12_TEASER_LINE_RE.search(TEMPLATE_HTML)
    assert m, ("report-template.html's §12 <summary> teaser line was not found by "
               "this pin's regex -- its markup changed; re-anchor the pin")
    line = m.group(0)
    if str(ROOT / "analysis") not in sys.path:
        sys.path.insert(0, str(ROOT / "analysis"))
    import household
    archive, loader = household.PATH.is_file(), household.__file__
    rt = _report_tokens()
    rb = _report_blocks()
    try:
        rendered = line.replace("{{SEC12_TEASER}}", rt.resolve_token("SEC12_TEASER"))
        rendered = re.sub(r"<!--.*?-->", rb.DATA_BUILDERS["s12#1"](), rendered, flags=re.S)
    except BaseException as e:                     # noqa: BLE001 - archive-gated
        assert _missing_archive_exit(e, archive, loader), (
            f"the §12 teaser line could not be rendered, and NOT because this checkout "
            f"lacks the private archive (present: {archive}): {type(e).__name__}: {e}")
        return f"§12's teaser line not rendered: this checkout has no private archive ({e})"
    assert rendered in HTML, (
        f"index.html's §12 <summary> teaser is not the template's teaser line rendered:\n"
        f"  template renders: {rendered}\n"
        "a <summary> teaser has to carry the section's whole conclusion, not a fragment")
    return f"index.html's §12 teaser is SEC12_TEASER rendered verbatim: {rendered}"


_CHART_PERIODS_CAPTION_RE = re.compile(
    r'<p class="small">Super off-peak accounts for .*?\{\{CHART_TITLE_PERIODS\}\}\.</p>')


def case_chart_title_periods_matches_its_token():
    """The chart keeps a terse title; its adjacent caption retains derived facts.

    The old long title compressed on mobile screens. Keep every import share
    and the artifact-derived cost-share finding pinned after moving them into
    the caption, rather than dropping their source check with the title.
    """
    m = _CHART_PERIODS_CAPTION_RE.search(TEMPLATE_HTML)
    assert m, "periods caption must retain its derived finding and import shares"
    short_title = "text:'Imports by TOU period',color:PAL.ink"
    assert short_title in TEMPLATE_HTML and short_title in HTML, (
        "periods chart must retain the terse title in report and template")
    if str(ROOT / "analysis") not in sys.path:
        sys.path.insert(0, str(ROOT / "analysis"))
    import household
    archive, loader = household.PATH.is_file(), household.__file__
    rt = _report_tokens()
    try:
        rendered = re.sub(r"\{\{([A-Z0-9_]+)\}\}",
                          lambda match: rt.resolve_token(match.group(1)), m.group(0))
    except BaseException as e:                    # noqa: BLE001 - archive-gated
        assert _missing_archive_exit(e, archive, loader), (
            f"periods caption could not render despite available inputs: {type(e).__name__}: {e}")
        return f"periods caption not rendered: this checkout has no private archive ({e})"
    start = HTML.index('<canvas id="periods"')
    caption = HTML[HTML.index('</div>', start) + len('</div>'):].split('</p>', 1)[0] + '</p>'
    assert rendered == caption.strip(), (
        f"adjacent periods caption must match its artifact-derived tokens: {rendered}")
    return "periods chart retains a short title and its adjacent artifact-derived shares/cost caption"


def case_cleaning_gain_is_not_determined_when_no_entry_matches():
    """issue #138: a household whose cleaning_history does not contain the
    measured event gets NO gain -- and still gets a report.

    Both halves matter. Stating the figure beside a cleaning it was not
    measured on is the misattribution above; refusing the whole run is the
    failure mode CLAUDE.md and this repo's own history warn about twice over --
    an ordinary household, whose cleanings simply differ from this one's,
    losing every other section over one clause. So this asserts the token says
    "not determined" with its reason, and that NOTHING ELSE stops resolving:
    the set of tokens that fail is compared against the same set with the
    measured cleaning present, so an unrelated placeholder in
    household.example.yaml cannot pass the case either."""
    rt = _report_tokens()
    measured, gain = _measured_cleaning_date()
    other = _other_cleaning_date()
    with _cleaning_history(rt, [{"date": measured, "cost_usd": 250}]):
        baseline = _resolution_failures(rt)
        matched = rt.resolve_token("CLEANING_EFFECT_PCT")
    with _cleaning_history(rt, [{"date": other, "cost_usd": 90}]):
        variant = _resolution_failures(rt)
        try:
            unmatched = rt.resolve_token("CLEANING_EFFECT_PCT")
        except BaseException as e:                # noqa: BLE001 - that is the assertion
            raise AssertionError(
                f"a cleaning_history without the measured {measured} cleaning made "
                f"CLEANING_EFFECT_PCT raise {type(e).__name__}: {e} -- a household whose "
                "cleanings differ from this one's must still be able to generate a "
                "report")

    assert matched == f"{gain:+.1f}%", (
        f"the control run (measured cleaning present) rendered {matched!r}, so this case "
        "is not comparing what it claims to")
    assert unmatched.lower().startswith("not determined"), (
        f"CLEANING_EFFECT_PCT rendered {unmatched!r} for a household that never had the "
        f"{measured} cleaning -- that figure was measured for that event alone")
    assert str(measured) in unmatched, (
        f"CLEANING_EFFECT_PCT's refusal {unmatched!r} does not name the date the artifact "
        "measured, so a reader cannot tell what is missing")
    assert f"{gain:+.1f}" not in unmatched and f"{gain}" not in unmatched, (
        f"CLEANING_EFFECT_PCT's refusal {unmatched!r} still carries the {gain}% figure")
    assert variant == baseline, (
        "swapping cleaning_history to a household without the measured cleaning changed "
        "which tokens resolve at all: "
        + "; ".join(f"{t}: {variant.get(t, 'now resolves')}"
                    for t in sorted(set(variant) ^ set(baseline))))
    return (f"a history without the {measured} cleaning renders "
            f"{unmatched.split(' — ')[0]!r} for the gain and leaves the other "
            f"{len(rt.TOKENS) - len(variant)} resolvable tokens untouched")


def case_cleaning_gain_follows_the_artifacts_own_not_determined_status():
    """issue #138: soiling_analysis.py writes a `status` block INSTEAD of a
    gain for a household it could not measure one for, and the token reports
    that block's own reason rather than reaching past it for a figure that is
    not there.

    This is the shape every household that has never had a measured cleaning
    gets, so it is the one that decides whether they can publish a report at
    all -- and the reason belongs to the generator that made the call, not to a
    paraphrase written on this side.

    Issue #170 AC3: and CLEANING_EFFECT_PCT is not the only token that reads
    that block. Seven others in §12 reach into sanity_check_2024_cleaning for a
    figure the status block does not carry, and checking one token would let
    any of them start raising unnoticed -- the whole report, not one heading,
    is what a household in this shape loses. So this sweeps the FULL token set
    the way its no-match sibling does: the set of tokens that fail with the
    status block in place is compared against the same set with the real
    artifact, and the run with the real artifact is the positive control that
    the instrument reports a gain when there is one to report."""
    rt = _report_tokens()
    measured, gain = _measured_cleaning_date()
    status = ("not determined — cleaning_history has no entry for 2024-08-12, the only "
              "event with a measured diff-in-diff effect")
    real = rt._json("soiling_results.json")
    stubbed = dict(real, sanity_check_2024_cleaning={"status": status})
    try:
        with _cleaning_history(rt, [{"date": measured, "cost_usd": 250}]):
            baseline = _resolution_failures(rt)
            measured_gain = rt.resolve_token("CLEANING_EFFECT_PCT")
            rt._json_cache["soiling_results.json"] = stubbed
            try:
                rendered = rt.resolve_token("CLEANING_EFFECT_PCT")
            except BaseException as e:            # noqa: BLE001 - that is the assertion
                raise AssertionError(
                    f"an artifact carrying soiling_analysis.py's own not-determined "
                    f"status made CLEANING_EFFECT_PCT raise {type(e).__name__}: {e} -- "
                    "that block is the ordinary outcome for a household with no measured "
                    "cleaning, not a broken artifact")
            variant = _resolution_failures(rt)
    finally:
        rt._json_cache["soiling_results.json"] = real
    assert measured_gain == f"{gain:+.1f}%", (
        f"the control run (the real artifact, with its measured gain) rendered "
        f"{measured_gain!r}, so this case is not comparing what it claims to")
    assert rendered == status, (
        f"CLEANING_EFFECT_PCT rendered {rendered!r} instead of the artifact's own "
        f"{status!r} -- soiling_analysis.py owns the reason it measured nothing")
    differing = sorted(set(variant) ^ set(baseline)) or sorted(
        t for t in variant if variant[t] != baseline.get(t))
    assert variant == baseline, (
        "swapping soiling_results.json for one carrying soiling_analysis.py's own "
        "not-determined status changed which tokens resolve at all: "
        + "; ".join(f"{t}: {variant.get(t, 'now resolves')}" for t in differing))
    return ("an artifact carrying soiling_analysis.py's not-determined status renders "
            "that status through CLEANING_EFFECT_PCT, unparaphrased, and leaves the other "
            f"{len(rt.TOKENS) - len(variant)} resolvable tokens untouched")


def case_cleaning_gain_is_not_determined_when_two_entries_share_the_date():
    """issue #138: two cleanings recorded on the measured date is an ambiguity,
    and picking one of them silently would republish the same misattribution
    with a coin toss behind it -- the prices differ, and nothing in either file
    says which record the study measured."""
    rt = _report_tokens()
    measured, gain = _measured_cleaning_date()
    entries = [{"date": measured, "cost_usd": 90}, {"date": measured, "cost_usd": 250}]
    with _cleaning_history(rt, entries):
        try:
            rendered = rt.resolve_token("CLEANING_EFFECT_PCT")
        except BaseException as e:                # noqa: BLE001 - that is the assertion
            raise AssertionError(
                f"two cleanings on {measured} made CLEANING_EFFECT_PCT raise "
                f"{type(e).__name__}: {e} -- a duplicated intake entry must not cost the "
                "household its report")
    assert rendered.lower().startswith("not determined"), (
        f"CLEANING_EFFECT_PCT rendered {rendered!r} with two cleaning_history entries on "
        f"{measured} -- it cannot know which of them the study measured")
    assert f"{gain:+.1f}" not in rendered and f"{gain}" not in rendered, (
        f"CLEANING_EFFECT_PCT's refusal {rendered!r} still carries the {gain}% figure")
    assert "2 cleanings" in rendered and str(measured) in rendered, (
        f"CLEANING_EFFECT_PCT's refusal {rendered!r} does not say what is ambiguous")
    return (f"two cleaning_history entries on {measured} render "
            f"{rendered.split(',')[0]!r} rather than one of the two at random")


def case_weather_regression_paragraph_matches_the_artifact():
    """Pin the retained archived estimate and its missing-owner limitation."""
    wr = json.loads((ROOT / "data/weather_results.json").read_text())
    m = re.search(r"<p><code>data/weather_results.json</code>.*?</p>", HTML, re.S)
    assert m, "archived weather estimate paragraph missing"
    para = m.group(0)
    value = int(round(wr['annual_cooling_kwh'] / 10)) * 10
    assert f"{value:,} kWh/yr" in para
    assert "does not contain a generator" in para and "not metered A/C consumption" in para
    assert "780" not in para and "is worth" not in para
    return "the retained weather estimate matches its archive and states the missing calculation"


# ---------------------------------------------------------------------------
# Issue #143: two hand-written paragraphs -- §2's "key architectural fact" line
# and §8's "more panels" verdict -- state WHEN this array's exports leave and
# WHEN the EV draws. Both timing figures are derived here from the artifacts
# that measure them, and each paragraph's export-share figure is held to its
# own referent, since the two are different quantities that round near each
# other and have been confused for one another.
#
# PROVENANCE OF EVERY FIELD PAIRED BELOW, read out of the generator that writes
# both sides before pairing them (CLAUDE.md section 8's guard rule). Which of
# the four relationships each pair is:
#
#   report_data.json hourly_S/hourly_W.exp  vs  report_data.json totals.exp --
#   ONE QUANTITY, ONE PARTITIONED FROM THE OTHER. analysis/report_data.py's
#   build() computes both from the same frame in the same call: totals.exp is
#   `d.Generation.sum()`, and hourly_{s}.exp is that same Generation summed by
#   (season, hour-of-day) and divided by that season's own distinct-date count
#   (`sub.dt.dt.date.nunique()`). Re-multiplying by those day counts and summing
#   therefore MUST return totals.exp. The check below is an arithmetic
#   self-check on the season day counts THIS file derives -- not corroboration
#   of the midday share -- and its residual is the 3-decimal rounding build()
#   applies to each hourly mean.
#
#   data/hourly_profile.csv  vs  report_data.json's hourly arrays -- THE SAME
#   QUANTITY, INDEPENDENTLY COMPUTED. analysis/analyze_norelief.py writes
#   hourly_profile.csv from the same raw export by a different route: a plain
#   hour-of-day mean over every interval, with no season split and no day-count
#   division at all. It is the real corroboration of the midday share, and it
#   needs none of the season bookkeeping above.
#
#   What it does need is the BUCKET SIZES. Those cells are per-interval MEANS
#   (analyze_norelief.py's `prof`: `d.groupby(d.dt.dt.hour).agg(...,
#   exp=("Generation","mean"), ...)`), so an hour's share of the year's exports
#   is its mean times the number of 15-minute intervals its bucket holds -- and
#   the buckets are NOT all the same size once a window spans a DST Sunday.
#   rates.expected_day_hours() is explicit about it: 96 slots ordinarily, 92 on
#   the spring-forward Sunday (no 02:00-02:45), 100 on the fall-back Sunday
#   (01:00-01:45 twice). Over this window that makes hour 1 four intervals
#   larger and hour 2 four smaller than every other hour, so summing the means
#   as if they were commensurate does not reconstruct the annual distribution.
#   The share below is weighted by those counts, taken from
#   expected_day_hours() so this file cannot disagree with the tariff clock.
#   MEASURED on the committed data the correction is worth 0.000000 pp,
#   because exports at 01:00 and 02:00 are identically 0.000 -- the two hours
#   a DST Sunday resizes are the two the sun is down for. The weighting is
#   here so that a regeneration whose profile carries any nonzero night export
#   (a battery exporting overnight, a fork's meter, a re-based window) is
#   scored by arithmetic that is right rather than by one that happened to be
#   harmless, and so that a wrong route can never reject a correct report.
#
#   report_data.json totals.exp  vs  enphase_daily_production.csv's Total
#   footer -- TWO INSTRUMENTS MEASURING DIFFERENT QUANTITIES, combined into one
#   ratio: utility-meter exports over inverter-platform production. That ratio
#   is the export share both paragraphs state, built here from the same two
#   fields report_tokens.py's EXPORTED_SHARE builds it from. Neither side is
#   derived from, clamped to, or tuned against the other.
#
#   quiet_night_floor.json's ev_absence_by_window  vs  behavior_rebuild.json's
#   window -- SAME WINDOW, SAME FRAME: quiet_night_floor.py's main() loads
#   through `behavior_rebuild.load()`, so its eligible-night count and
#   behavior_rebuild.json's window.days count the same days. Inside that
#   artifact, issue_114_investigation() classifies each night with
#   `behavior_rebuild.detect_sessions()` and counts the nights holding ZERO
#   detected EV kWh in the window -- so `n` is the ABSENCE count and the paired
#   `n_eligible_nights` is that window's own denominator (365 here, but 364 for
#   the wrapped 21-6h window). Nights WITH charging is the difference, and the
#   two fields may only ever be read as a pair.
#
# NOT behavior_rebuild.json's detection.ev_kwh_sop_already, which is the field
# one reaches for first when asking when the EV charges. Its bucket is the
# whole super-off-peak PERIOD, which on EV-TOU-5 is the overnight run and the
# 10am-2pm midday run at once, so a 3am charge and a noon charge are
# indistinguishable inside it. It cannot answer the question and is
# deliberately not read here. report_tokens.py's own
# _overnight_ev_night_counts() carries the same warning for the same reason.
#
# WHO OWNS THESE TWO FIGURES. report_tokens.py's _midday_export_share() and
# _overnight_ev_night_counts() are the canonical derivations -- they feed
# S2_VERDICT, the token-rendered conclusion line §2 opens with, and they take
# their windows off the tariff (rates.period()) instead of naming hours. The
# two paragraphs pinned below are hand-written prose restating those same two
# measurements, so each case checks them BOTH ways: against the artifacts,
# recomputed here rather than by calling that module (the convention this file
# already follows in _expected_month_labels, so that a bug in the generator
# fails a case instead of being reproduced by it), and against the figure
# §2's own verdict line publishes. That second comparison is SAME QUANTITY,
# ONE COMPUTED AND ONE TYPED: the verdict line's share is
# _midday_export_share()'s output rendered into the page, the paragraphs' is a
# human copy of it, which is exactly why they can drift apart.
# ---------------------------------------------------------------------------
# THE MIDDAY WINDOW COMES OFF THE TARIFF, NOT OFF THIS HOUSEHOLD. The share is
# taken over the daytime super-off-peak run rates.period() itself defines,
# recomputed here from rates.period() rather than imported from
# report_tokens._cheap_run() -- the same recompute convention
# _expected_month_labels follows, so a bug in the generator's window logic
# fails a case instead of being reproduced by it.
#
# The prose's stated window ("10am-2pm") is then DERIVED from those hours
# (_MIDDAY_WINDOW_WORDS, below) and required to appear in the paragraphs. That
# is the pin the hard-coded range(10, 14) used to make -- the words on the page
# must name the window the figure was taken over -- except that it now adapts
# to the tariff instead of asserting this household's.
#
# FORK NOTE: the hours and the window words above follow your tariff on their
# own. Three things in this block do NOT, and are pinned to THIS report's
# dataset and wording. When reproducing the analysis for your own house:
#
#   * _EV_NIGHT_WINDOW is a KEY into data/quiet_night_floor.json's own
#     classification buckets, not a window that can be derived from anything --
#     pick the bucket your overnight prose actually names.
#   * the English substrings case_s0/case_s2/case_s8 check ("... go out in the
#     10am-2pm window", "the EV charged between midnight and 6am on N of the
#     year's M nights") are these sentences, not any household's. Rewrite them
#     to match your own prose; the figure pinned to an artifact is the point,
#     the sentence around it is not.
#   * _TIME_OF_DAY_WORDS is an English blocklist. A different window needs no
#     edit there; a different language needs a new list.
#
# A fork that skips these gets a failure naming a missing SENTENCE, which reads
# like a report defect and is a fork-adaptation step. That is the same trap the
# retired hard-coded window set, and the same reason this note exists.
# ---------------------------------------------------------------------------


def _weekday_tou_runs():
    """Every consecutive TOU run in a weekday as (start hour, end hour, label),
    sampled off rates.period() every 15 minutes -- the finest grid any window
    in this tariff moves on."""
    if str(ROOT / "analysis") not in sys.path:
        sys.path.insert(0, str(ROOT / "analysis"))
    import rates as R
    slots = [R.period(i / 4, is_weekend=False) for i in range(96)]
    runs, start = [], 0
    for i in range(1, 97):
        if i == 96 or slots[i] != slots[start]:
            runs.append((start / 4, i / 4, slots[start]))
            start = i
    return runs


def _midday_export_hours():
    """The hour-of-day buckets the midday export share is taken over: the
    tariff's own DAYTIME super-off-peak run. The overnight super-off-peak run
    opens at midnight and is a different window -- that is the whole distinction
    the two paragraphs turn on, so it is made structurally here rather than by
    naming hours."""
    daytime = [r for r in _weekday_tou_runs() if r[2] == "sop" and r[0] > 0]
    assert len(daytime) == 1, (
        f"rates.period() gives a weekday {len(daytime)} daytime super-off-peak runs "
        f"({daytime}), so 'the midday window' is not one window on this tariff -- the "
        f"share these cases pin cannot be taken without first saying which run it means")
    lo, hi, _lab = daytime[0]
    assert lo == int(lo) and hi == int(hi), (
        f"the daytime super-off-peak run is {lo}-{hi}h, but data/hourly_profile.csv and "
        f"data/report_data.json carry WHOLE-HOUR buckets -- a share taken over them "
        f"would silently round the window and publish the result as this tariff's")
    return range(int(lo), int(hi))


_MIDDAY_EXPORT_HOURS = _midday_export_hours()
_EV_NIGHT_WINDOW = "0-6h"              # midnight-6am, the window they name


def _clock(hour):
    """`hour` written on the 12-hour clock the report states windows in."""
    return f"{hour % 12 or 12}{'am' if hour < 12 else 'pm'}"


# The WINDOW the measurement was actually taken over, in the words the
# paragraphs use. Only this names the midday figure's own provenance, so it is
# what the positive half of the guard demands -- "midday" alone would let the
# paragraph gesture at a time of day instead of stating the window the share
# was computed over.
#
# BUILT from _MIDDAY_EXPORT_HOURS rather than typed, so a fork whose daytime
# super-off-peak run is not 10-14 asks its own prose for its own window. Both
# dashes, because the report writes the en dash and a plain hyphen is the
# likelier typo, not a different claim.
_MIDDAY_WINDOW_WORDS = tuple(
    f"{_clock(_MIDDAY_EXPORT_HOURS[0])}{dash}{_clock(_MIDDAY_EXPORT_HOURS[-1] + 1)}"
    for dash in ("–", "-"))

# report_tokens._EXPORT_REBUILD_TOLERANCE's bound, and its reasoning: 3-decimal
# hourly profiles against whole-kWh totals can move the reconstruction ~0.05%
# on rounding alone, so the band is a publication-rounding allowance rather
# than a drift budget. Restating it here rather than tightening it -- a
# stricter private bound would fail a regeneration this repo's own generator
# considers sound.
_EXPORT_REBUILD_TOLERANCE = 0.01


def _dates_between(start, end):
    """Every calendar day in [start, end], both ends included."""
    return [start + dt.timedelta(days=i) for i in range((end - start).days + 1)]


def _analysis_window_dates():
    """Every calendar day in the analysis window.

    behavior_rebuild.json's `window` is where this file already reads the
    window from, and the sibling season-day derivation below reads it from the
    same place -- one source of truth, so the two cannot disagree about which
    year is being described."""
    window = BEHAVIOR["window"]
    return _dates_between(dt.date.fromisoformat(window["start"].split(" ")[0]),
                          dt.date.fromisoformat(window["end"].split(" ")[0]))


def _intervals_per_hour_of_day(days):
    """How many 15-minute intervals each hour-of-day bucket holds over `days`.

    Counted through rates.expected_day_hours(), which is the repo's canonical
    answer to "what slots does this calendar day carry" and the only place the
    two DST Sundays are written down. Deriving the weights from it rather than
    from `4 * len(days)` is what keeps this file from having its own opinion
    about the tariff clock."""
    if str(ROOT / "analysis") not in sys.path:
        sys.path.insert(0, str(ROOT / "analysis"))
    import rates as R
    counts = {}
    for day in days:
        for slot in R.expected_day_hours(day):
            counts[int(slot)] = counts.get(int(slot), 0) + 1
    return counts


def _midday_share_of(by_hour, counts):
    """The 10am-2pm share of an hour-of-day MEAN profile.

    Each hour's mean is multiplied by the number of intervals its bucket
    actually holds before the share is taken -- see the provenance block above
    for why the buckets differ and by how much."""
    missing = sorted(set(by_hour) - set(counts))
    assert not missing, (
        f"hours {missing} have a profile value but no interval count -- the "
        f"profile and the analysis window describe different days")
    weighted = {h: by_hour[h] * counts[h] for h in by_hour}
    return (sum(weighted[h] for h in _MIDDAY_EXPORT_HOURS)
            / sum(weighted.values()))


def _midday_export_share_from_hourly_profile():
    """The 10am-2pm share of exports, straight off data/hourly_profile.csv.

    The file stores one per-interval MEAN per hour-of-day, and the hours do
    NOT all carry the same number of 15-minute intervals once the window spans
    a DST Sunday, so each mean is weighted by its own bucket's interval count
    over behavior_rebuild.json's window before the share is taken."""
    with (ROOT / "data" / "hourly_profile.csv").open() as fh:
        by_hour = {int(r["dt"]): float(r["exp"]) for r in csv.DictReader(fh)}
    assert set(by_hour) == set(range(24)), (
        f"data/hourly_profile.csv covers hours {sorted(by_hour)}, not all 24 -- "
        "an hour-of-day share cannot be taken from it")
    return _midday_share_of(by_hour, _intervals_per_hour_of_day(
        _analysis_window_dates()))


def _season_day_counts():
    """(summer days, winter days) in the analysis window -- the divisors
    report_data.py's build() used on its hourly means, recovered from
    behavior_rebuild.json's window and the tariff's own season months."""
    if str(ROOT / "analysis") not in sys.path:
        sys.path.insert(0, str(ROOT / "analysis"))
    import rates as R          # SUMMER_MONTHS lives there and is never re-listed
    days = _analysis_window_dates()
    summer = sum(1 for d in days if d.month in R.SUMMER_MONTHS)
    return summer, len(days) - summer


def _midday_export_share_from_report_data():
    """The same share, rebuilt from report_data.json's two seasonal hour-of-day
    arrays weighted by their own season day counts.

    Returns (share, rebuild error vs totals.exp). The error is the self-check
    described in the provenance block above: the arrays are a partition of
    totals.exp, so a wrong season day count shows up here as a rebuilt total
    that misses the artifact's own, and the share it produced cannot be
    trusted."""
    n_summer, n_winter = _season_day_counts()
    weighted = {"S": (RD["hourly_S"]["exp"], n_summer),
                "W": (RD["hourly_W"]["exp"], n_winter)}
    total = sum(sum(exp) * n for exp, n in weighted.values())
    midday = sum(sum(exp[h] for h in _MIDDAY_EXPORT_HOURS) * n
                 for exp, n in weighted.values())
    return midday / total, abs(total - RD["totals"]["exp"]) / RD["totals"]["exp"]


# The span between "In one sentence: " and the percentage is read TAG AND ALL,
# stopping only at the paragraph's own close and never at a newline. A tag-free
# span ([^<]*?) was the first draft, and it made the locator a formatting
# detector: a <b>, an <a href="#s8"> or a <span class="pill"> written ahead of
# the figure -- all routine in this report -- broke the search, and the case
# then reported "§2's verdict line no longer states a 10am-2pm share of
# exports", which is a deleted CLAIM, not a rearranged one. The window words
# come from _MIDDAY_WINDOW_WORDS for the same reason the hours do.
_S2_VERDICT_MIDDAY_RE = re.compile(
    r'<p class="verdict">(?:In one sentence: |At age )(?:(?!</p>)[^\n])*?(\d+)% of its exports '
    r"leave in the " + re.escape(_MIDDAY_WINDOW_WORDS[0]) + r" window")


def _midday_export_share_pct():
    """The published integer percentage, with every route to it required to
    agree: two artifacts written by different generators, and the figure §2's
    own token-rendered verdict line already states."""
    from_profile = _midday_export_share_from_hourly_profile()
    from_report_data, rebuild_err = _midday_export_share_from_report_data()
    assert rebuild_err < _EXPORT_REBUILD_TOLERANCE, (
        f"report_data.json's seasonal hour-of-day exports rebuild to a total "
        f"{rebuild_err * 100:.4f}% off its own totals.exp, past the "
        f"{_EXPORT_REBUILD_TOLERANCE:.0%} rebuild bound -- the profiles do not "
        f"describe this window, or the season day counts derived here are not the "
        f"ones report_data.py divided by")
    assert round(from_profile * 100) == round(from_report_data * 100), (
        f"the two artifacts disagree on the 10am-2pm share of exports: "
        f"hourly_profile.csv says {from_profile * 100:.2f}%, report_data.json's "
        f"season-weighted hours say {from_report_data * 100:.2f}%")
    pct = round(from_profile * 100)

    m = _S2_VERDICT_MIDDAY_RE.search(HTML)
    assert m, ("§2's verdict line no longer states a 10am–2pm share of exports -- "
               "it is the token-rendered original of the figure the two hand-written "
               "paragraphs restate, and nothing pins them without it")
    assert int(m.group(1)) == pct, (
        f"§2's verdict line publishes {m.group(1)}% of exports in the 10am–2pm "
        f"window (report_tokens._midday_export_share, through S2_VERDICT) but the "
        f"artifacts derive {pct}% -- the token and the artifacts have parted, so "
        f"neither figure may be pinned into the hand-written prose until they agree")
    return pct


def _export_share_pct():
    """Exports as a share of production -- the OTHER percentage, and the one
    the two paragraphs must not attach to a time of day."""
    with (ROOT / "data" / "enphase_daily_production.csv").open() as fh:
        footer = [r for r in csv.DictReader(fh) if r["Date/Time"] == "Total"]
    assert footer, ("data/enphase_daily_production.csv has no 'Total' footer row -- "
                    "annual production cannot be read from it")
    production = float(footer[0]["Energy Delivered (kWh)"].replace(",", ""))
    return round(RD["totals"]["exp"] / production * 100)


def _nights_with_ev_charging():
    """(nights the EV drew, eligible nights) in the midnight-6am window."""
    entry = json.loads((ROOT / "data" / "quiet_night_floor.json").read_text())[
        "night_floor"]["issue_114_investigation"]["ev_absence_by_window"][_EV_NIGHT_WINDOW]
    eligible = entry["n_eligible_nights"]
    assert eligible == BEHAVIOR["window"]["days"], (
        f"the {_EV_NIGHT_WINDOW} window was classified over {eligible} eligible "
        f"nights but the analysis window is {BEHAVIOR['window']['days']} days -- "
        f"the two no longer describe the same year")
    return eligible - entry["n"], eligible


# Everything that PLACES A CLAIM IN THE DAYTIME, which is the wider question
# the negative half asks. The two halves need different vocabularies: naming
# the window is a provenance requirement on one figure, while attaching ANY
# time of day to the export-over-production share is the referent error, and
# it does not stop being one because the writer paraphrased. The first draft
# of this guard listed only ("10am–2pm", "midday") and passed a paragraph
# reading "60% ... leaves as exports, and it leaves in the middle of the day"
# -- the same defect in different words. Matched case-insensitively, so a
# phrase at the start of a sentence is not a hole.
_TIME_OF_DAY_WORDS = _MIDDAY_WINDOW_WORDS + (
    "midday", "mid-day", "middle of the day", "middle of the afternoon",
    "midafternoon", "mid-afternoon", "afternoon", "daytime", "daylight hours",
    "solar noon", "noon", "while the sun is up", "in the sun",
)

# What _TIME_OF_DAY_WORDS must still carry, committed separately from the
# constant itself -- the same two-place-edit discipline as
# test_report_tokens._SEAM_VOCABULARY_FLOOR, and for the same reason: the
# regression case below generates one probe per member, so a member deleted
# from the constant takes its own probe with it and the case goes green by
# having stopped asking. A SUPERSET needs no edit here; a phrase DISAPPEARING
# does, in the same commit, where a reviewer reads why.
#
# The window member is the one entry that is DERIVED rather than typed: it is
# whatever _MIDDAY_WINDOW_WORDS built for this tariff, so the floor keeps
# asking "is the measured window still in the vocabulary" on a fork instead of
# demanding this household's hours from it.
_TIME_OF_DAY_VOCABULARY_FLOOR = (
    _MIDDAY_WINDOW_WORDS[0], "midday", "middle of the day",
    "middle of the afternoon", "daytime", "noon",
)


def _time_of_day_words_in(clause):
    """Which of _TIME_OF_DAY_WORDS place `clause` in the daytime."""
    lowered = clause.casefold()
    return [w for w in _TIME_OF_DAY_WORDS if w.casefold() in lowered]


# Where a clause ENDS, read outward from the percentage in either direction:
# at the neighbouring percentage -- so a claim belonging to another figure is
# never read as describing this one -- or at the end of the sentence. A period
# glued to a digit ($2.50, ~10.4¢) is not a sentence end, which is why the
# sentence pattern demands whitespace or a tag after the period rather than
# matching a bare one.
#
# The two directions carry the same two rules on purpose: a phrase must be
# caught at the same distance BEFORE a percentage as after it. Reading only
# forward was the hole -- "At midday, 60% of what the array makes leaves as
# exports" states the retired defect with the timing moved one clause to the
# left, and a tail-only cutter sees an innocent clause. The forward pattern
# alone may end at the string's end ($); backwards, that position is a period
# sitting flush against the percentage's own digits (".60%"), which is the
# glued-to-a-digit case and not a sentence end.
#
# Neither direction stops at a TAG boundary, so a clause can run out of the
# element the figure sits in -- the leading side now does that as the trailing
# side always did. Left that way on purpose: cutting at markup would narrow the
# clause and hand back a hiding place ("<b>At midday,</b> 60% of what the array
# makes ..."). It costs nothing on the three GUARDED passages: §0, §2 and §8
# all pass with the wide cutter. The two conflations this cutter could not
# reach were both in text report_tokens.py owns rather than text written into
# index.html, and both are now closed at the generator: §8's heading no longer
# characterises the all-hours share's worth at all (S8_VERDICT_SHORT);
# EXPANSION_VERDICT_SHORT, the §8 body's own verdict slot, times the midday
# slice by its own share instead of putting the all-hours share "at the wrong
# time of day" (issue #183; both tokens are pinned by
# test_report_tokens.case_s8_verdict_tokens_render_exactly_their_helper_values);
# and what the year's exports are worth is the EXPORT_VALUE_SURPLUS_BOUND /
# EXPORT_VALUE_NETTING_BOUND range, the whole export profile priced through both
# NEM 2.0 settlement treatments instead of read off the midday cell. The
# paragraph that publishes it is pinned by
# case_s8_export_value_is_published_as_a_bounded_range below.
_CLAUSE_END_AFTER = (r"\d+(?:\.\d+)?%", r"\.(?:\s|<|$)")
_CLAUSE_END_BEFORE = (r"\d+(?:\.\d+)?%", r"\.(?:\s|<)")


def _clause_head(before):
    """The tail of `before` that still belongs to the percentage following it:
    everything after the LAST clause boundary in it, or all of it if the
    percentage opens its sentence."""
    start = 0
    for pattern in _CLAUSE_END_BEFORE:
        for m in re.finditer(pattern, before):
            start = max(start, m.end())
    return before[start:]


def _clause_tail(rest):
    """The head of `rest` that still belongs to the percentage preceding it:
    everything up to the FIRST clause boundary in it."""
    cut = len(rest)
    for pattern in _CLAUSE_END_AFTER:
        nxt = re.search(pattern, rest)
        if nxt:
            cut = min(cut, nxt.start())
    return rest[:cut]


# THE THIRD HOLE: a sentence end is where a CLAUSE stops, not where a REFERENT
# does. Both cutters above stop dead at a period, so the timing claim can move
# one sentence over and point back at the figure -- "60% ... leaves as exports.
# Nearly all of it leaves in the middle of the day." republishes the exact
# defect this guard retires, with a LISTED vocabulary member present, and
# passed. So did "It all goes out at midday." after it, and "Almost all of it
# at midday." written in front of it. A comma-to-period edit was the whole
# exploit.
#
# WHAT SEPARATES THAT FROM THE REPORT'S OWN PROSE, and it is not the pronoun:
# the offending sentence carries NO FIGURE OF ITS OWN. A sentence with a figure
# in it is making its own measured claim and is read on its own terms; a
# figure-free sentence sitting beside a measured one measures nothing, so a
# time of day in it can only be describing the measurement next to it. The
# clause therefore absorbs the RUN of figure-free sentences on either side of
# it, and stops at the first sentence that carries a digit.
#
# THE NARROWER RULE PROPOSED IN REVIEW WAS MEASURED FIRST AND DOES NOT HOLD.
# "Every sentence carrying a time-of-day phrase must also carry the midday
# window or the midday share" rejects §8's own "Since the 2026 TOU change those
# midday exports credit at only ~10.4¢/kWh." and its "it monetizes those midday
# kWh at 61-87¢ instead of 10¢" -- two correct sentences about the midday
# slice, neither of which restates the window or the share. The digit rule
# accepts both (each carries its own figures) and still rejects all four
# rewordings. case_the_referent_guard_reads_across_a_sentence_boundary pins
# both halves of that, including the counterexample, so the rule that was NOT
# adopted stays falsifiable instead of being remembered.
#
# The cost is stated: a figure-free sentence beside the export share may not
# carry a time of day at all, even innocently ("Solar is a daytime resource."
# next to it now fails). That is the ambiguity the guard exists to force out of
# the paragraph, and the fix is to put the figure in the sentence.
_SENTENCE_END_RE = re.compile(r"\.(?:\s|<|$)")
_FIGURE_RE = re.compile(r"\d")


def _carries_a_figure_of_its_own(sentence):
    """Whether `sentence` states a measurement rather than commenting on the
    one beside it.

    Two things are removed before the digits are counted, because neither is a
    measurement. MARKUP: a digit inside <a href="#s8"> is a link target.
    TIME-OF-DAY PHRASES: "10am-2pm" is the guard's own vocabulary, a window
    LABEL rather than a quantity taken over it, and counting its digits would
    hand the defect back its best hiding place -- "60% ... leaves as exports.
    Nearly all of it leaves in the 10am-2pm window." names the window and still
    predicates it of the whole share."""
    bare = re.sub(r"<[^>]*>", "", sentence)
    for word in _TIME_OF_DAY_WORDS:
        bare = re.sub(re.escape(word), "", bare, flags=re.I)
    return bool(_FIGURE_RE.search(bare))


def _sentence_spans(text):
    """(start, end) for every sentence in `text`, split on the same sentence
    end the clause cutters use so the two cannot disagree about where one
    stops. Text trailing the last period is a span too -- a paragraph does not
    have to end on one, and neither does the fragment handed in here."""
    spans, start = [], 0
    for m in _SENTENCE_END_RE.finditer(text):
        spans.append((start, m.start() + 1))
        start = m.start() + 1
    if text[start:].strip():
        spans.append((start, len(text)))
    return spans


def _figure_free_run_before(before):
    """The run of figure-free sentences `before` ENDS with.

    Self-limiting exactly where it must be: when the clause was cut at a
    neighbouring PERCENTAGE rather than at a sentence end, `before` ends on
    that percentage's own digits, its last span carries a figure, and nothing
    is absorbed -- another figure's clause is never read into this one."""
    cut = len(before)
    for start, end in reversed(_sentence_spans(before)):
        if _carries_a_figure_of_its_own(before[start:end]):
            break
        cut = start
    return before[cut:]


def _figure_free_run_after(rest):
    """The run of figure-free sentences `rest` BEGINS with -- the same rule as
    _figure_free_run_before, read the other way."""
    cut = 0
    for start, end in _sentence_spans(rest):
        if _carries_a_figure_of_its_own(rest[start:end]):
            break
        cut = end
    return rest[:cut]


def _clauses_about(para, pct):
    """Everything the paragraph says about one percentage: for each occurrence
    of that figure, the whole segment it sits in -- the text BEFORE it back to
    the previous clause boundary, the figure itself, and the text after it up
    to the next one -- plus the run of figure-free sentences on either side of
    that segment. Both sides are cut by the same rules (see _CLAUSE_END_AFTER
    and the figure-free run above), so a phrase reordered around the figure, or
    moved into a sentence of its own, is read the same way wherever the writer
    put it."""
    for m in re.finditer(rf"\b{pct}%", para):
        head = _clause_head(para[:m.start()])
        tail = _clause_tail(para[m.end():])
        yield (_figure_free_run_before(para[:m.start() - len(head)])
               + head + m.group(0) + tail
               + _figure_free_run_after(para[m.end() + len(tail):]))


def _assert_the_two_shares_stay_apart(para, where, export_pct, midday_pct):
    """The defect these cases exist to catch: the exports-over-production
    figure written as if it were the midday share.

    They are different quantities -- exports at ANY hour over production, and
    the 10am-2pm slice of those exports -- so the paragraph must state both,
    and only the time-of-day figure may carry the time-of-day words.

    Both halves read the whole segment a figure sits in, so either half can be
    satisfied -- or tripped -- by words on either side of the percentage. That
    cuts the way it should: "The exports concentrate in the 10am-2pm window:
    63% ..." names the measured window as squarely as the same words trailing
    the figure, and a time of day written ahead of the export share is the
    referent error written backwards.

    WHAT THIS GUARD CANNOT DO (issue #180). It is a blocklist over
    _TIME_OF_DAY_WORDS, not a structural test: a paraphrase built from words
    the list does not carry sails through untouched -- "During peak solar
    production, 60% ...", "... and it goes out when the sun is highest", "...
    and nearly all of it at lunchtime" all measured clean against the live
    guard when #180 was filed, each a referent error in different words.
    Widening the vocabulary only moves the boundary to the next unlisted
    phrase; it does not close it.

    TWO DIFFERENT EDITS TO §2's PARAGRAPH, TWO DIFFERENT GUARANTEES. Since
    #180, §2's paragraph is report_tokens.S2_EXPORT_TIMING_NOTE rendered
    verbatim. An edit to index.html's PAGE TEXT alone -- ANY
    wording, listed or not -- fails
    case_s2_key_architectural_fact_is_token_rendered, the exact-value pin,
    because the page would then disagree with the token. An edit to the
    TOKEN'S OWN FORMULA in report_tokens.py, with index.html regenerated to
    match, is a different attack: both sides move together, so that pin
    still passes, and this docstring used to claim "every other case in
    this file that reads report_tokens continues to guard [it] directly" --
    no such case existed. It does now:
    case_s2_export_timing_note_formula_is_blocklist_guarded calls
    resolve_token fresh (never index.html) and runs this guard against it,
    so a LISTED phrase written into the formula is caught even if
    index.html is regenerated to agree with it. An UNLISTED one -- "During
    peak solar production, 60% ..." itself, reproduced and confirmed still
    accepted by this guard as part of fix round 1 -- is not: that is this
    guard's limit stated two paragraphs up, and the formula is not exempt
    from it. This guard remains what stands between a referent error and
    every OTHER hand-written restatement of these two figures -- §8's 'more
    panels' paragraph today -- where a PAGE edit gets only this same
    blocklist-strength protection, with the same unlisted-paraphrase
    limit."""
    assert export_pct != midday_pct, (
        f"{where}: the export share and the 10am-2pm share of exports both round "
        f"to {export_pct}%, so this guard cannot tell which figure a percentage "
        f"in the paragraph means -- pin them by hand until they part again")
    # A PERCENTAGE IS READ AS A REFERENT HERE, and the guard has no notion of
    # what any given one measures: it finds every "60%" in the paragraph and
    # judges the clause around it as if it were the export share. §8 already
    # carries "61-87¢" in a sentence about battery arbitrage, one keystroke
    # from a second "60%" that this guard would reject as a referent error
    # while naming the wrong figure in the message. So require each of the two
    # to occur exactly once and say so plainly -- an ambiguous paragraph fails
    # for the reason it is actually failing, not for one that misdirects the
    # writer to a sentence that was never the problem.
    for pct, what in ((export_pct, "the export share"),
                      (midday_pct, f"the {_MIDDAY_WINDOW_WORDS[0]} share of exports")):
        found = re.findall(rf"\b{pct}%", para)
        assert len(found) == 1, (
            f"{where}: {pct}% is {what}, and it appears {len(found)} times in this "
            f"paragraph. This guard reads a percentage as a referent and cannot tell "
            f"two occurrences apart, so every one of them would be judged as {what} -- "
            f"whichever occurrence means something else needs a different form (a "
            f"range, a ratio, words), or this guard needs to be taught to locate the "
            f"figure by its own phrase rather than by its digits")
    assert any(any(w.casefold() in c.casefold() for w in _MIDDAY_WINDOW_WORDS)
               for c in _clauses_about(para, midday_pct)), (
        f"{where}: {midday_pct}% is the 10am-2pm share of exports, but no clause "
        f"stating it names that window -- the timing claim is asserted rather than "
        f"stated as the measurement it is")
    for clause in _clauses_about(para, export_pct):
        offenders = _time_of_day_words_in(clause)
        assert not offenders, (
            f"{where}: {export_pct}% is exports over PRODUCTION, exported at any "
            f"hour, but its own clause says {clause!r} -- {offenders} describes the "
            f"midday share, which is {midday_pct}%, a different quantity")
        # A PRICE IS A TIME OF DAY WRITTEN IN CENTS. §0's bottom line read
        # "(60% exported at ~10¢)", and the super-off-peak export credit is
        # what the MIDDAY slice earns -- the rest of the share leaves in
        # off-peak and on-peak hours and credits at UDC+CEA, several times
        # higher (rates.py: 46.2¢ and 81.9¢ summer, against 7.6¢). Naming one
        # cell of the credit map beside the all-hours share says the same
        # wrong thing "at midday" says, so it fails in the same place rather
        # than in a second guard that could be extended to two paragraphs and
        # not the third.
        assert "¢" not in clause, (
            f"{where}: {export_pct}% is exports over PRODUCTION, exported at any hour, "
            f"but its own clause prices them: {clause!r}. No single cell of the export "
            f"credit map is that share's value -- the {midday_pct}% leaving in the "
            f"{_MIDDAY_WINDOW_WORDS[0]} window credits super-off-peak and the rest does "
            f"not, so the price belongs to whichever figure it was measured on")


def case_s2_key_architectural_fact_matches_the_artifacts():
    """issue #143 (and #180's independent leg): §2's closing .small line is
    now report_tokens.S2_EXPORT_TIMING_NOTE rendered verbatim
    (case_s2_key_architectural_fact_is_token_rendered pins that), but this
    case still recomputes its three figures straight from the artifacts,
    NOT by calling report_tokens (the same convention _expected_month_labels
    and _midday_export_share_from_report_data already follow), so a bug
    inside report_tokens.py's own formula fails here instead of being
    reproduced by the pin that now checks against it."""
    m = re.search(r'<p class="small">The array exports'
                  r'.*?</p>', HTML, re.S)
    assert m, "§2's export-timing paragraph not found in index.html"
    para = m.group(0)

    export_pct = _export_share_pct()
    midday_pct = _midday_export_share_pct()
    nights, eligible = _nights_with_ev_charging()

    checks = [
        f"The array exports {export_pct}% of its production",
        f"Of those exported kWh, {midday_pct}% leave in the 10am–2pm window",
        f"the EV charged between midnight and 6am on {nights} of the year's {eligible} nights",
    ]
    for value in checks:
        assert value in para, (
            f"§2's export-timing paragraph: {value!r} not found in it")
    _assert_the_two_shares_stay_apart(para, "§2's export-timing paragraph",
                                      export_pct, midday_pct)
    return (f"§2's export-timing line states {export_pct}% exported, "
            f"{midday_pct}% of those exports in the 10am–2pm window (hourly_profile.csv, "
            f"report_data.json's seasonal hours and §2's own verdict line all agree), "
            f"and charging on {nights} of {eligible} nights (quiet_night_floor.json)")


def case_s2_key_architectural_fact_is_token_rendered():
    """issue #180: the referent-error rewrite an earlier draft of #143
    introduced ("During peak solar production, 60% of what the array makes
    leaves as exports.") passed every substring check in the case above AND
    _referent_guard_rejects, because the guard only screens wording drawn
    from _TIME_OF_DAY_WORDS and that sentence used none of it. Widening the
    vocabulary only moves the boundary to the next unlisted phrase -- so
    report-template.html's paragraph is no longer free-hand prose at all:
    it is the literal token {{S2_EXPORT_TIMING_NOTE}}, and
    report_tokens._s2_export_timing_note builds it from the exact same
    _exported_share / _midday_export_share calls S2_VERDICT itself reads
    (same function, same ctx -- not a second computation that happens to
    agree), so the paragraph and the verdict line cannot drift apart and
    a hand edit to index.html's WORDING, of any shape, breaks this
    exact-string pin. That is a structural difference from the blocklist
    below: _assert_the_two_shares_stay_apart only rejects a KNOWN shape of
    referent error, while this pin rejects ANY change to the sentence,
    known shape or not.

    Proven against three paraphrases #180 filed and the blocklist accepts
    (verified in the loop below by asserting _referent_guard_rejects is
    None on each, i.e. the guard alone would have republished the defect):
    the review's own example, and the issue's own two measured misses."""
    rt = _report_tokens_module()
    m = re.search(r'<p class="small">The array exports'
                  r'.*?</p>', HTML, re.S)
    assert m, "§2's export-timing paragraph not found in index.html"
    para = m.group(0)
    token_value = rt.resolve_token("S2_EXPORT_TIMING_NOTE")
    expected = f'<p class="small">{token_value}</p>'
    assert para == expected, (
        f"§2's published paragraph no longer equals report_tokens.S2_EXPORT_TIMING_NOTE "
        f"rendered verbatim -- published {para!r}, token says {expected!r}. If the "
        "wording needs to change, change the token's formula in report_tokens.py and "
        "let index.html follow it -- do not hand-edit the HTML")

    export_pct = _export_share_pct()
    lead = f"The array exports {export_pct}% of its production."
    assert lead in para, (
        f"the probe below rewrites {lead!r}, which is no longer in the published "
        "paragraph -- update the probe to the current lead sentence")
    unlisted_paraphrases = (
        ("the review's #143 example (prefixed referent error)",
         f"During peak solar production, {export_pct}% of what the array makes "
         "leaves as exports."),
        ("issue #180's first measured miss",
         f"{export_pct}% of what the array makes leaves as exports, and it goes "
         "out when the sun is highest."),
        ("issue #180's second measured miss",
         f"{export_pct}% of what the array makes leaves as exports, and nearly "
         "all of it at lunchtime."),
    )
    for label, replacement in unlisted_paraphrases:
        rewritten = para.replace(lead, replacement)
        # THE PIN'S PROOF: the paragraph this case requires (`expected`, above)
        # is `para` unchanged, so any real rewrite of the lead sentence is
        # automatically a paragraph the exact-match assertion above would
        # reject -- that IS the fix, checked here by construction rather than
        # by re-running the assertion a second time.
        assert rewritten != para, f"{label}: the probe did not change the paragraph"
        assert rewritten != expected, (
            f"{label}: the rewrite equals the token-rendered original -- the exact-match "
            "pin would NOT catch this, so it proves nothing about issue #180")
        # THE BLOCKLIST GUARD'S GAP: the same rewrite sails past
        # _referent_guard_rejects, which is the failure mode issue #180 records
        # and the reason the exact-match pin above exists.
        assert _referent_guard_rejects(rewritten) is None, (
            f"{label} was expected to be a referent error the blocklist guard misses "
            f"(that is the defect issue #180 records) -- it does not miss it: "
            f"{_referent_guard_rejects(rewritten)}")
    return (f"§2's paragraph equals report_tokens.S2_EXPORT_TIMING_NOTE verbatim, and "
            f"the exact-match pin (unlike the blocklist guard) rejects all "
            f"{len(unlisted_paraphrases)} of issue #180's unlisted paraphrases, which "
            "the guard alone accepts")


def case_s2_export_timing_note_formula_is_blocklist_guarded():
    """issue #180 fix round 1. The exact-value pin
    (case_s2_key_architectural_fact_is_token_rendered, above) only catches a
    PAGE edit that makes index.html disagree with
    report_tokens.S2_EXPORT_TIMING_NOTE. It says nothing about an edit to the
    TOKEN'S OWN FORMULA in report_tokens.py: change the f-string and
    regenerate index.html to match, and both sides move together, so that
    pin still passes. Reproduced directly for this fix -- editing
    _s2_export_timing_note to prepend "During peak solar production, " and
    regenerating index.html to match left every case in this file, in
    test_report_tokens.py and in test_report_blocks.py green (95/95 + 214/214
    + 30/30) -- a real gap an earlier version of this function's docstring
    and of _assert_the_two_shares_stay_apart's claimed was already covered by
    "every other case in this file that reads report_tokens".

    So the formula gets its own guard, independent of whatever index.html
    currently says: call resolve_token FRESH (never index.html) and run it
    through the same blocklist the page text is held to. Proven live, not
    vacuous, against a LISTED phrase spliced into that fresh value -- and
    proven, honestly, NOT to catch the specific unlisted phrase that
    motivated this fix. That is _assert_the_two_shares_stay_apart's own
    stated limit; the formula gets no exemption from it that index.html's
    page text doesn't also get, and this case's own assertions would fail
    (by design, on the second `assert _referent_guard_rejects(...) is None`
    below) the day someone widens the vocabulary to close it without
    updating what the two docstrings claim."""
    rt = _report_tokens_module()
    export_pct = _export_share_pct()
    midday_pct = _midday_export_share_pct()
    fresh = rt.resolve_token("S2_EXPORT_TIMING_NOTE")

    # THE GATE ITSELF: today's formula passes, at the blocklist's strength.
    _assert_the_two_shares_stay_apart(fresh, "S2_EXPORT_TIMING_NOTE's own fresh output",
                                      export_pct, midday_pct)

    lead = f"The array exports {export_pct}% of its production."
    assert lead in fresh, (
        "the probes below rewrite this lead sentence, which is no longer in "
        "S2_EXPORT_TIMING_NOTE's fresh output -- update them to the current lead")

    # PROOF THE GATE IS LIVE: a LISTED time-of-day phrase spliced into the
    # fresh value (index.html never touched) is caught here -- the mechanism
    # this case exists to add actually rejects something.
    listed_defect = fresh.replace(
        lead, f"{export_pct}% of what the array makes leaves as exports, and it "
        "leaves in the middle of the day.")
    assert listed_defect != fresh, "the listed-phrase probe did not change the value"
    assert _referent_guard_rejects(listed_defect), (
        "a LISTED time-of-day phrase spliced into S2_EXPORT_TIMING_NOTE's fresh "
        "output was expected to be caught at the blocklist's strength -- it was not, "
        "so this case is not exercising a live guard")

    # HONEST ABOUT THE LIMIT: the exact reviewer rewrite that motivated fix
    # round 1 is unlisted, by design, and is NOT caught here either. This is
    # not a gap this case introduces -- it is the same limit
    # _assert_the_two_shares_stay_apart's own docstring states two paragraphs
    # up, and the formula is not held to a standard index.html's page text
    # isn't also held to (case_s2_key_architectural_fact_is_token_rendered
    # shows the identical phrase slipping the same guard run against the
    # page). If this assertion ever fails, the vocabulary closed the gap --
    # update this case and both docstrings to say so, in the same change.
    unlisted_defect = fresh.replace(
        lead, f"During peak solar production, {export_pct}% of what the array "
        "makes leaves as exports.")
    assert unlisted_defect != fresh, "the unlisted-phrase probe did not change the value"
    assert _referent_guard_rejects(unlisted_defect) is None, (
        "the unlisted paraphrase that motivated issue #180 is now caught at the "
        "blocklist's strength -- if the vocabulary was widened to catch it, update "
        "this case and the two docstrings it backs (report_tokens._s2_export_timing_"
        "note, _assert_the_two_shares_stay_apart) to say so, rather than leaving them "
        "describing a limit that no longer holds")

    return (f"S2_EXPORT_TIMING_NOTE's fresh resolve_token() output (not index.html) "
            f"passes the blocklist guard at {export_pct}% exported / {midday_pct}% "
            "midday; the same guard, run against that fresh output, catches a listed "
            "phrase spliced into it and still misses the unlisted paraphrase that "
            "motivated this fix -- a documented limit, not a silent one")


def case_s8_more_panels_timing_matches_the_artifacts():
    """issue #143: §8's 'more panels' verdict rests on a timing claim -- that
    the exports leave while the EV is not drawing -- so pin the two figures
    that measure it, and the export share they sit beside, to their artifacts.

    §8 is advanced-tier prose and exempt from the basic tier's density cap, so
    this case checks only the figures and their referents, not the sentence
    shape."""
    m = re.search(r"<p>The existing array exports.*?</p>\s*<p>Those exports total.*?</p>", HTML, re.S)
    assert m, "§8's 'more panels' paragraph not found in index.html"
    para = m.group(0)

    export_pct = _export_share_pct()
    midday_pct = _midday_export_share_pct()
    nights, eligible = _nights_with_ev_charging()

    checks = [
        f"exports {export_pct}% of its production",
        f"Those exports total {RD['totals']['exp']:,} kWh/yr",
        f"Most of those exports, {midday_pct}%, leave in the 10am–2pm window",
        f"the EV charged between midnight and 6am on {nights} of {eligible} nights",
    ]
    for value in checks:
        assert value in para, f"§8's 'more panels' paragraph: {value!r} not found in it"
    _assert_the_two_shares_stay_apart(para, "§8's 'more panels' paragraph",
                                      export_pct, midday_pct)
    return (f"§8's 'more panels' paragraph states {export_pct}% of production exported "
            f"({RD['totals']['exp']:,} kWh/yr), {midday_pct}% of it in the 10am–2pm "
            f"window, against charging on {nights} of {eligible} nights")


# The two ends of what an exported kWh is worth, low first, each with the
# rates.py price map that produces it and the words §8 must use to name the
# settlement treatment behind it. rates.bill_nem_monthly() settles NEM 2.0 by
# MONTHLY PER-PERIOD NETTING: inside one month and period an export first
# cancels an import (rates.energy(), UDC+CEA+PCIA) and only the leftover is paid
# the surplus credit (rates.credit(), UDC+CEA). Two treatments, two prices, and
# no committed artifact resolves which one any individual month took -- so the
# report publishes both and neither is the value.
#
# THE HIGH END IS energy() AND NOT allin(). allin() = energy() + NBC is what a
# GROSS import costs in the current model; bill_nem_monthly() bills NBC on
# gross imports before energy netting. The export does not avoid it under this
# model convention; meter-interval tariff reconciliation remains open. The
# current engine is checked in
# test_report_tokens.case_the_two_export_bounds_are_the_two_settlement_
# treatments rather than argued from the constants here.
_EXPORT_BOUNDS = (
    ("EXPORT_VALUE_SURPLUS_BOUND", "credit", "surplus"),
    ("EXPORT_VALUE_NETTING_BOUND", "energy", "cancel"),
)


def _rates_module():
    if str(ROOT / "analysis") not in sys.path:
        sys.path.insert(0, str(ROOT / "analysis"))
    import rates as R
    return R


def _report_tokens_module():
    if str(ROOT / "analysis") not in sys.path:
        sys.path.insert(0, str(ROOT / "analysis"))
    import report_tokens as rt
    return rt


def _export_bound_from_report_data(rate_name):
    """One end of what an exported kWh is worth, $/kWh: a rates.py price map
    weighted by report_data.json's own hour-of-day export profiles.

    Neither end is what one more kW of panels would earn -- exports are the
    residual left after household load, not the shape of added production --
    and no case in this file may use either that way (issue #190).

    Rebuilt here rather than imported from report_tokens._export_value_bound
    -- the recompute convention this file already follows in
    _expected_month_labels and _midday_export_share_from_report_data, so a bug
    in the generator's weighting fails a case instead of being reproduced by
    it.

    The day counts are split by DAY TYPE as well as by season, through
    rates.off_peak_day(): the tariff bills a weekend or holiday morning
    super-off-peak and a weekday morning off-peak, and this window holds 111
    days of the former. The profiles are a mean day per SEASON, so that split
    is a modelled assumption both ends carry, and §8 says so.
    Returns (value, rebuild error against totals.exp)."""
    R = _rates_module()
    rate = getattr(R, rate_name)
    total = value = 0.0
    for d in _analysis_window_dates():
        seas = "S" if d.month in R.SUMMER_MONTHS else "W"
        off_day = R.off_peak_day(d)
        for hour, kwh in enumerate(RD[f"hourly_{seas}"]["exp"]):
            total += kwh
            value += kwh * rate(seas, R.period(hour, off_day))
    return value / total, abs(total - RD["totals"]["exp"]) / RD["totals"]["exp"]


def _price_map_cells(rate_name):
    R = _rates_module()
    rate = getattr(R, rate_name)
    return {(s, p): rate(s, p)
            for s in ("S", "W") for p in ("sop", "off", "on")}


def _s8_section():
    """§8's whole section, heading through the last paragraph before §9."""
    start = HTML.find('<h2 id="s8"')
    assert start > 0, "§8's heading not found in index.html"
    end = HTML.find('<details class="sec" id="sec9"', start)
    assert end > start, ("§9's <details> wrapper not found after §8, so §8's span "
                         "cannot be bounded -- every §8 pin below would silently "
                         "scan the rest of the document instead")
    return HTML[start:end]


# The published prices §8 may not attach to ADDED CAPACITY. Each pattern names
# a way of saying "one more kW/panel earns", and the case below rejects any
# sentence that carries one of them AND a price. Written as the shape of the
# claim rather than as the exact wording that shipped, so a paraphrase is
# caught too.
#
# EVERY ALTERNATIVE HERE NAMES ADDED CAPACITY, and that is the property that
# keeps the guard from refusing correct prose. A bare "to add" once sat in this
# list and did not: paired with _ANY_PRICE_RE, which matches any ¢ or $ figure
# anywhere in the sentence, it fails ordinary §8 sentences that price an
# installation rather than valuing a marginal kWh -- "≈$8,000 to add a second
# string", "the right time to add storage is after the panels are paid off, at
# ~$0.30/W". A guard that refuses correct input is worse than no guard here,
# because the remedy under pressure is to switch it off; so the infinitive has
# to carry the capacity noun with it. Both halves are pinned by
# case_the_added_capacity_guard_rejects_the_defect_and_accepts_a_priced_install.
_ADDED_CAPACITY_EARNS_RE = re.compile(
    r"marginal (?:new-)?panel|marginal kW|new-panel kWh|"
    r"added (?:panel|panels|capacity|kW|output)|an added kWh|one more kW|"
    r"per kW per year|kWh/kW/yr\s*[×x]|[\d.,]+ ?kW at |"
    r"to add (?:\d[\d.,]*\s*kW|(?:a |an |another |more |extra )?"
    r"(?:panels?|capacity|kW|array))\b|"
    r"expansion (?:earns|returns|pays|yields)", re.I)

# Any price at all: a cents figure, a dollar figure, or a $/W band.
_ANY_PRICE_RE = re.compile(r"[\d.,]+¢|\$[\d.,]+")

# A sentence SAYING WHAT AN EXPORTED kWh IS WORTH -- the claim that may never
# rest on one end of the range. Written as subject-plus-valuation-verb rather
# than as the shipped wording, so the point estimate cannot come back as a
# paraphrase. The subject is deliberately narrow: §8 also prices battery
# arbitrage and the midday cell, and neither of those is a claim about what the
# year's exports fetched.
_VALUATION_CLAIM_RE = re.compile(
    r"(?:an? exported kWh|the year's exports|those exports|its exports)"
    r"[^.]{0,120}?(?:is worth|are worth|earns?|fetch(?:es)?|settles? at)", re.I)

# The payback arithmetic that rested on pricing added capacity at the export
# credit. None of these forms may appear anywhere in §8.
_EXPANSION_PAYBACK_FORMS = (
    (r"kWh/kW/yr\s*[×x]", "the yield x export-credit multiplication"),
    (r"per kW per year", "a $/kW/yr expansion return"),
    (r"[\d.]+\s*–\s*[\d.]+ year payback", "an expansion payback band"),
    (r"[\d.]+\s*–\s*[\d.]+ yr payback", "an expansion payback band"),
    (r"retrofit pricing", "an assumed retrofit $/W price"),
    (r"\$[\d.]+\s*–\s*[\d.]+/W", "an assumed retrofit $/W band"),
)


def case_s8_export_value_is_published_as_a_bounded_range():
    """issue #182: §8 priced the year's exports at the MIDDAY cell of the price
    map, generalizing one cell of six to a whole year of exports; the
    profile-weighted figure that replaced it was then published as though the
    ALL-SURPLUS treatment were the settled answer. Both are the same failure --
    a derivation narrower than the sentence it is written into.

    WHAT THE ARTIFACTS SETTLE AND WHAT THEY DO NOT. rates.bill_nem_monthly()
    nets NEM 2.0 monthly and per period, so an exported kWh either cancels an
    import (rates.energy()) or is paid the surplus credit (rates.credit()).
    data/report_data.json:period_split shows imports above exports in all six
    season/period cells, so most exports net and the truth sits nearer the
    netting end -- but period_split is an ANNUAL total and the netting is
    MONTHLY, so nothing committed here says how any month settled. The range is
    therefore the answer, and a bound does not claim to be the value.

    WHAT ONE MORE kW WOULD EARN IS A DIFFERENT QUANTITY AGAIN, and keeping that
    apart is this case's other job. Exports are the residual left after
    household load, not the shape of added production: part of an added panel's
    output would displace an import rather than leave the meter. Pricing it
    needs a counterfactual re-billing at a larger array (issue #190), which
    nothing committed here runs, which is why EXPANSION_PAYBACK_YEARS is a
    report_tokens.KNOWN_GAPS token.

    Eight pins:

      1. BOTH bounds are published, each recomputed here from the artifacts;
      2. they appear in the valuation sentence low end first, as a range;
      3. neither is a single cell of its own price map -- the shape of the
         original defect, checked against rates.py rather than today's digits;
      4. NEITHER IS PUBLISHED AS THE VALUE. No sentence in §8 may make a
         valuation claim about an exported kWh while naming one bound and not
         the other. This is the pin that fails if the range is collapsed back
         to a point estimate, at either end;
      5. §8 states that the settlement falls between the two;
      6. §8 states the day-type assumption both bounds carry;
      7. exactly ONE sentence in §8 attaches a price to added capacity: the one
         that quotes data/marginal_capacity_value.json's bill delta (issue
         #190, the interval-level counterfactual re-billed through the NEM
         engine), with the modeled pill in the same sentence, the added kWh
         and the import-offset share beside it and the conditional comparison after it.
         Every other such sentence is refused, and §8 publishes none of the
         expansion payback arithmetic that rested on pricing added capacity at
         the export credit;
      8. §8 no longer says the marginal-kW value is not derived here: a
         committed script derives it, and the report may not say otherwise.

    §8's own verdict is checked separately by
    case_s8_expansion_verdict_rests_on_the_cap_and_the_grandfathering, which
    checks the original-capacity uncertainty and conditional grandfathering stake."""
    # SCOPED TO §8, not to the 'more panels' paragraph. The section's timing
    # figures and its export valuation are pinned by different cases and are
    # deliberately different paragraphs -- one paragraph carrying both would be
    # over this repo's own length rule. _s8_section() is bounded at §9's
    # wrapper, so "somewhere in §8" is still a bounded claim, and the
    # valuation sentence is located by its own words rather than by position.
    section = _s8_section()

    published = []
    for token, rate_name, treatment in _EXPORT_BOUNDS:
        value, rebuild_err = _export_bound_from_report_data(rate_name)
        assert rebuild_err < _EXPORT_REBUILD_TOLERANCE, (
            f"report_data.json's hour-of-day export profiles rebuild to a total "
            f"{rebuild_err * 100:.4f}% off its own totals.exp, past the "
            f"{_EXPORT_REBUILD_TOLERANCE:.0%} bound -- nothing priced off them "
            "describes this window")
        rendered = f"{value * 100:.1f}¢"
        assert rendered in section, (
            f"§8 does not state {rendered}, the "
            f"{token} end of what an exported kWh is worth (rates.{rate_name}() "
            "weighted by data/report_data.json's own hour-of-day export profiles). "
            "Both ends are published because the settlement lies between them; one "
            "of them alone reads as the value")
        for (seas, period), rate in _price_map_cells(rate_name).items():
            assert abs(value - rate) > 5e-4, (
                f"the {token} end is rates.{rate_name}({seas!r}, {period!r}) -- a "
                "single cell of a six-cell map, applied to a year of exports that do "
                "not all leave in one period")
        published.append((token, rendered, treatment))

    # THE SENTENCE THAT MAKES THE CLAIM, not merely the paragraph that contains
    # it. It must state a RANGE, low end first: that ordering is what tells a
    # reader the first figure is a floor rather than the answer.
    # The sentence end is a period followed by space, tag or end -- NOT any
    # period. "22.9¢" and "$2.50" carry periods glued to digits, and a bare
    # [^.]* locator cuts the clause at "22", which is how the first draft of
    # this pin reported "names no price at all" on a sentence that names two.
    # Same rule _CLAUSE_END_AFTER above uses, for the same reason.
    claim = re.search(r"[Aa]n exported kWh on this profile.*?\.(?=\s|<|$)", section, re.S)
    assert claim, (
        "§8 no longer contains a sentence saying what an "
        "exported kWh on this profile is worth -- the valuation claim this case pins "
        "has been reworded, and the case cannot tell a rewording from a deletion")
    claim_text = claim.group(0)
    assert re.search(r"\bbetween\b", claim_text), (
        f"§8's valuation sentence no longer states a range: {claim_text!r}. What an "
        "exported kWh is worth depends on whether it nets against an import or is "
        "settled as surplus, and the committed artifacts do not resolve that per "
        "month -- so the sentence must publish both ends, not one of them")
    prices = re.findall(r"[\d.]+¢", claim_text)
    assert prices[:2] == [published[0][1], published[1][1]], (
        f"§8's valuation sentence names {prices[:2]} where the two bounds are "
        f"{[p[1] for p in published]}, low end first. The low end leading is what "
        f"makes it read as a floor rather than as the answer: {claim_text!r}")
    for _token, rendered, treatment in published:
        head = claim_text[:claim_text.index(rendered)]
        rest = claim_text[claim_text.index(rendered) + len(rendered):]
        window = head[-90:] + rest[:90]
        assert treatment in window.casefold(), (
            f"§8's valuation sentence states {rendered} without naming the settlement "
            f"treatment that produces it (looked for {treatment!r} beside it). An "
            f"unnamed bound is indistinguishable from a point estimate: {claim_text!r}")

    # 4. NEITHER END STANDS ALONE AS THE VALUE. Every sentence in §8 that makes
    #    a valuation claim about an exported kWh must carry both bounds or
    #    neither -- a sentence naming one of them and saying what an exported
    #    kWh "is worth" or "earns" has republished the point estimate with the
    #    other end deleted, which is the exact failure this issue closes.
    text = htmlmod.unescape(re.sub(r"<[^>]+>", " ", section))
    lo_fig, hi_fig = published[0][1], published[1][1]
    for sentence in re.split(r"\.(?=\s|$)", text):
        if not _VALUATION_CLAIM_RE.search(sentence):
            continue
        has = [f for f in (lo_fig, hi_fig) if f in sentence]
        assert len(has) != 1, (
            f"§8 states what an exported kWh is worth as the single figure {has[0]}: "
            f"{sentence.strip()!r}. That is one END of the range -- "
            f"{'the all-surplus floor' if has[0] == lo_fig else 'the all-netting ceiling'}"
            f" -- and the settlement lies between {lo_fig} and {hi_fig}. Publish both")

    # 5. The range is named as a range, in the section's own words.
    assert re.search(r"(?:sits|falls|lies|land\w*)\s+between\b|between the two\b", text), (
        "§8 never says the real settlement falls between the two bounds. Without it "
        "the pair reads as two competing answers rather than as a bracket around one")

    # 6. The assumption both bounds carry, stated rather than hidden.
    assert re.search(r"season-wide mean", text) and re.search(r"day type", text), (
        "§8 no longer states that the hour-of-day export profile behind both bounds "
        "is a season-wide mean that has already discarded day type, so the "
        "weekday/off-peak-day split is a modeled assumption rather than a "
        "reconstruction")

    # 7. Exactly ONE sentence prices ADDED CAPACITY, and it is the artifact's.
    #    Sentence-split on the repo's own rule, on the raw HTML so the pill is
    #    visible, because the defect this catches lives in one sentence: the
    #    paragraph legitimately contains both prices and the words "one more kW
    #    of panels", and only their appearing TOGETHER is the claim. The one
    #    permitted pairing quotes per_added_kw.bill_delta_usd_yr, the bill
    #    delta of the year re-billed with the increment placed interval by
    #    interval (analysis/marginal_capacity_value.py), and says it is modeled.
    mcv = json.loads((ROOT / "data" / "marginal_capacity_value.json").read_text())
    per = mcv["per_added_kw"]
    assert per["added_kw_dc"] == 1.0, per["added_kw_dc"]
    value_fig = f"${per['bill_delta_usd_yr']:,.0f}"
    valued = []
    for raw_sentence in re.split(r"\.(?=\s|<|$)", section):
        sentence = htmlmod.unescape(re.sub(r"<[^>]+>", " ", raw_sentence))
        capacity = _ADDED_CAPACITY_EARNS_RE.search(sentence)
        priced = _ANY_PRICE_RE.search(sentence)
        if not (capacity and priced):
            continue
        assert value_fig in sentence, (
            f"§8 prices added capacity at a figure that is not the artifact's: "
            f"{sentence.strip()!r} carries {capacity.group(0)!r} and "
            f"{priced.group(0)!r}, but data/marginal_capacity_value.json's bill delta "
            f"is {value_fig}/yr. Exports are the residual left after household load, "
            f"not the shape of added production, and {lo_fig}-{hi_fig} brackets what an "
            "EXPORTED kWh is worth, not what an added one would be (issue #190)")
        assert 'class="pill y">modeled<' in raw_sentence, (
            f"§8's added-capacity sentence {sentence.strip()!r} quotes {value_fig}/yr "
            "without the modeled pill in the same sentence; the figure is a bill delta "
            "at constant current rates, not a measurement")
        valued.append(sentence.strip())
    assert len(valued) == 1, (
        f"§8 prices added capacity in {len(valued)} sentences {valued!r}; exactly one "
        "may, the one that quotes data/marginal_capacity_value.json")
    # The figures beside it, and the conditional comparison after it, are the artifact's too.
    kwh_fig = f"{per['added_production_kwh']:,.0f} kWh/yr"
    share_fig = f"{per['import_offset_pct']:.0f}% of that"
    for needle, what in ((kwh_fig, "the added production"),
                         (share_fig, "the import-offset share")):
        assert needle in text, (
            f"§8 does not state {what} as {needle!r}, data/marginal_capacity_value.json's "
            "own figure beside the value it explains")
    n3 = json.loads((ROOT / "data" / "nem3_grandfathering.json").read_text())
    bracket = n3["grandfathering_value_range_usd_per_yr"]
    vc = mcv["verdict_check"]["grandfathering_over_added_kw_value"]
    assert (vc["low"], vc["high"]) == (round(bracket["low"] / per["bill_delta_usd_yr"], 1),
                                       round(bracket["high"] / per["bill_delta_usd_yr"], 1)), (
        f"data/marginal_capacity_value.json's verdict_check ratio {vc} does not follow "
        "from data/nem3_grandfathering.json's bracket and its own bill delta")
    multiple = f"{vc['low']:.1f}–{vc['high']:.1f}×"
    assert re.search(r"If an option transfers the existing array to NBT, the grandfathering "
                     r"value is " + re.escape(multiple) + r" that", text), (
        f"§8's added-capacity sentence lacks a conditional NBT comparison naming the "
        f"grandfathering value as {multiple} the added kW's value; the value must "
        "not be published without what it is measured against (issue #190)")

    # And none of the arithmetic that rested on it survives anywhere in §8.
    for pattern, what in _EXPANSION_PAYBACK_FORMS:
        hit = re.search(pattern, text)
        assert not hit, (
            f"§8 publishes {what} ({hit.group(0)!r}) -- an expansion payback needs a "
            "marginal-kW value this repo does not derive (issue #190) and a retrofit "
            "$/W price it does not collect, which is why EXPANSION_PAYBACK_YEARS is a "
            "KNOWN_GAPS token")

    # 8. The report may not say the value is not derived once a committed
    #    script derives it (CLAUDE.md section 0: the report states what the
    #    data shows now).
    stale = re.search(r"one more kW of panels[^<]{0,80}?"
                      r"(does not answer|not derived|no answer here)", text)
    assert not stale, (
        f"§8 still says what one more kW of panels would earn is undetermined "
        f"({stale.group(0)!r}), but analysis/marginal_capacity_value.py derives it and "
        f"publishes {value_fig}/yr")

    return (f"§8 publishes what an exported kWh is worth as the range {lo_fig}-{hi_fig} "
            f"-- the two NEM 2.0 settlement treatments of data/report_data.json's own "
            f"hour-of-day profiles, neither on any cell of its own price map, neither "
            f"standing alone in any valuation sentence -- says the settlement falls "
            f"between them, states the season-wide-mean day-type assumption both carry, "
            f"prices added capacity in exactly one sentence, at the artifact's "
            f"{value_fig}/yr with the modeled pill, {kwh_fig} and {share_fig} beside it "
            f"and the {multiple} conditional grandfathering comparison after it, and in none of its "
            f"{len(_EXPANSION_PAYBACK_FORMS)} forbidden payback forms")


# The three TOU periods this window's exports leave in, each with a locator
# for the words §8 names it by. "off-peak" needs the lookbehind or it matches
# inside "super-off-peak" and reads the wrong share back.
_EXPORT_PERIOD_WORDS = (
    ("sop", "super-off-peak", r"super-off-peak"),
    ("off", "off-peak", r"(?<![-\w])off-peak"),
    ("on", "on-peak", r"(?<![-\w])on-peak"),
)

# The periods whose price band §8 must state. The sentence's whole point is
# that the cheapest cell is not the year, so the two dearer periods have to
# carry the prices that make that visible; super-off-peak is the cell being
# argued against and is priced elsewhere in the section.
_PERIODS_NEEDING_A_BAND = ("off", "on")


def _export_period_shares():
    """{period: share of the window's exported kWh that leaves in it}, and the
    profiles' rebuild error against totals.exp.

    Same reader, same weighting and same rebuild gate as
    _export_bound_from_report_data: report_data.json's per-season mean-day
    export profiles over the window's real days, with the period taken from
    rates.period() at each hour's own day type (rates.off_peak_day()). The day
    type is what moves the 6-10am band between off-peak and super-off-peak, so
    a share computed on a bare weekday schedule is a different number."""
    R = _rates_module()
    kwh = {"sop": 0.0, "off": 0.0, "on": 0.0}
    for d in _analysis_window_dates():
        seas = "S" if d.month in R.SUMMER_MONTHS else "W"
        off_day = R.off_peak_day(d)
        for hour, k in enumerate(RD[f"hourly_{seas}"]["exp"]):
            kwh[R.period(hour, off_day)] += k
    total = sum(kwh.values())
    return ({p: v / total for p, v in kwh.items()},
            abs(total - RD["totals"]["exp"]) / RD["totals"]["exp"])


def _export_period_price_band(period):
    """What an export leaving in `period` is credited, in whole cents, as the
    two ends the rest of §8 already publishes: the cheapest SURPLUS credit and
    the dearest NETTING value across the two seasons. Same pair of rates.py
    functions as the two published bounds, read cell by cell instead of
    profile-weighted, so the band a reader checks against the price map is
    derived from the map rather than typed beside it."""
    R = _rates_module()
    return (min(R.credit(s, period) for s in ("S", "W")),
            max(R.energy(s, period) for s in ("S", "W")))


def case_s8_export_period_split_matches_the_profiles():
    """issue #182 review: §8's "neither end rests on the cheapest cell"
    sentence carries five derived figures -- the three period shares of the
    year's exported kWh and the two price bands beside them -- typed into
    prose while the two bounds in the same sentence were pinned three ways.
    Re-run the pipeline on another window and the shares drift silently; they
    are shares OF A WINDOW, not constants of the tariff.

    WHY A CASE AND NOT FIVE TOKENS. Both were available, and the two export
    bounds in this same sentence went the other way, so the difference is worth
    stating. Those two are single self-formatting values ("22.9¢") that the
    TEMPLATE names in its own worked example, which is what makes a token pay:
    report_tokens.py resolves it, the seam guard renders it into its template
    line, and generate_report.py can write the sentence. These five are not one
    value each -- they are a partition and its price map, read only inside a
    human-authored paragraph of a block report_blocks.py classifies "human",
    which the generator never writes. A token for each would have to be given a
    live seam in a template that deliberately leaves this paragraph blank, and
    five self-formatting tokens strung through one sentence would render as
    five figures nothing checks the SUM of. Recomputing them here pins all five
    to the same artifact and the same weighting the bounds use, and pins the
    partition as a partition.

    RELATIONSHIP, these shares against the published bounds: SAME PROFILES,
    DIFFERENT QUESTION. The bounds are the profile weighted by a price; these
    are the profile weighted by nothing, split by the period rates.period()
    assigns each hour. A bound that moved without the split moving (or the
    reverse) means one of the two weightings stopped reading the artifact.

    Four pins:

      1. every share is the one the profiles produce, at the precision §8
         prints;
      2. the three of them partition the year -- a split whose parts do not sum
         to the whole is not a split;
      3. each price band §8 attaches to a period is that period's own two
         settlement treatments, derived from rates.py rather than typed;
      4. the split is published in ONE place. report_tokens.py's block comment
         above _export_value_bound used to re-type it, so drift had to be
         caught twice; it now points here instead."""
    section = _s8_section()
    shares, rebuild_err = _export_period_shares()
    assert rebuild_err < _EXPORT_REBUILD_TOLERANCE, (
        f"report_data.json's hour-of-day export profiles rebuild to a total "
        f"{rebuild_err * 100:.4f}% off its own totals.exp, past the "
        f"{_EXPORT_REBUILD_TOLERANCE:.0%} bound -- no share of them describes this "
        "window")

    text = htmlmod.unescape(re.sub(r"<[^>]+>", " ", section))
    # The sentence is located by naming all three periods, not by its own
    # wording, so a rewrite that keeps the claim keeps the pin. Split on the
    # repo's sentence rule: a bare [^.]* cuts inside "64.6" and "22.9¢".
    stated = [s for s in re.split(r"\.(?=\s|$)", text)
              if all(re.search(rx, s) for _p, _w, rx in _EXPORT_PERIOD_WORDS)
              and len(re.findall(r"[\d.]+%", s)) >= len(_EXPORT_PERIOD_WORDS)]
    assert len(stated) == 1, (
        f"§8 has {len(stated)} sentences putting a share of the year's exports in each "
        "of the three TOU periods, expected exactly one. With none, a reader has the "
        "two export bounds and no evidence that neither rests on the cheapest cell; "
        "with two, the split is published twice and the copies can drift")
    sentence = stated[0]

    published = []
    for period, words, rx in _EXPORT_PERIOD_WORDS:
        rendered = f"{shares[period] * 100:.1f}%"
        # The share BESIDE this period's name: [^%] cannot cross another
        # percentage, so the match is the nearest one ahead of the word.
        m = re.search(rf"([\d.]+)%[^%]{{0,80}}?{rx}", sentence)
        assert m, (
            f"§8's export-split sentence states no share for {words}: {sentence.strip()!r}")
        assert f"{m.group(1)}%" == rendered, (
            f"§8 puts {m.group(1)}% of the year's exports in {words} where "
            f"data/report_data.json's own hour-of-day profiles, weighted over the "
            f"window and split by rates.period() at each day's own day type, give "
            f"{rendered}")
        published.append((words, rendered))

        band = re.search(rf"{rx}(?: at ([\d.]+)\s*[–-]\s*([\d.]+)¢)?", sentence)
        lo, hi = _export_period_price_band(period)
        if band and band.group(1):
            assert (band.group(1), band.group(2)) == (f"{lo * 100:.0f}", f"{hi * 100:.0f}"), (
                f"§8 prices a {words} export at {band.group(1)}-{band.group(2)}¢ where "
                f"rates.py gives {lo * 100:.0f}-{hi * 100:.0f}¢ -- the cheapest surplus "
                f"credit and the dearest netting value across the two seasons, the same "
                f"two settlement treatments as the published bounds")
        else:
            assert period not in _PERIODS_NEEDING_A_BAND, (
                f"§8 states the {words} share without the price beside it, so the "
                "sentence no longer shows why the cheapest cell is not the year's "
                f"price: {sentence.strip()!r}")

    total = sum(shares.values())
    assert abs(total - 1) < 1e-9, (
        f"the three period shares sum to {total:.6f}, not 1 -- rates.period() is "
        "putting exported kWh somewhere this split does not name")
    printed = sum(float(r.rstrip('%')) for _w, r in published)
    assert abs(printed - 100) <= 0.15, (
        f"§8's three published shares sum to {printed}%, not 100% -- they are stated as "
        "a split of the year's exports and a split has to account for all of it")

    # 4. ONE COPY. report_tokens.py's block comment above _export_value_bound
    #    typed the same split; the drift it would cause is invisible from
    #    index.html, so the copy is gone and this keeps it gone.
    src = (ROOT / "analysis" / "report_tokens.py").read_text()
    head = src.find("# WHAT AN EXPORTED kWh IS WORTH IS A RANGE")
    tail = src.find("def _export_value_bound(", head)
    assert head > 0 and tail > head, (
        "report_tokens.py's export-value block comment was not found, so this pin "
        "cannot tell whether it re-types the split; re-point it at the renamed block")
    for _words, rendered in published:
        assert rendered not in src[head:tail], (
            f"report_tokens.py's export-value block comment types {rendered} again. "
            "That is a second copy of a figure that moves with the analysis window, "
            "and drift would then have to be caught in two places -- state it "
            "qualitatively there and let §8 publish the digits")

    return ("§8 splits the year's exports as "
            + ", ".join(f"{r} {w}" for w, r in published)
            + " -- recomputed from data/report_data.json's own hour-of-day profiles at "
              "each day's real day type, summing to the whole, with each stated price "
              "band derived from rates.py's credit/energy cells, and typed nowhere else")


def case_the_template_prices_no_added_capacity_and_needs_no_gap_token_in_s8():
    """issue #182 review, finding 1. index.html and report-template.html are
    two copies of §8's argument, and only one of them was corrected: the
    template's live paragraph went on saying "added capacity returns a
    {{EXPANSION_PAYBACK_YEARS}} payback" four lines under TODO text telling its
    author not to price added capacity at all.

    That is worse than a stale sentence. EXPANSION_PAYBACK_YEARS is a
    report_tokens.KNOWN_GAPS entry, and a gap token in LIVE markup is one
    generate_report.py demands a human-supplied override for -- so the
    documented reproduction route required the author to invent the single
    number this issue proved is not derivable here, and then printed the
    sentence.

    Two pins on the template's LIVE §8 markup (comments masked, since a TODO
    block naming the gap as a figure NOT to supply is exactly right and is
    where report_blocks.py's s8#1 scope now picks the token up):

      1. no KNOWN_GAPS token is referenced, so regenerating §8 asks nobody to
         invent a figure;
      2. exactly one sentence pairs an added-capacity phrase with a price OR a
         token -- a {{TOKEN}} is a figure that has not been substituted yet,
         and the retired sentence carried its valuation in one -- and that
         sentence is the artifact's: it carries {{MARGINAL_KW_VALUE_YR}} and the
         modeled pill (issue #190), with {{MARGINAL_KW_GRANDFATHERING_MULTIPLE}}
         somewhere after it as the conditional grandfathering comparison."""
    rt = _report_tokens_module()
    template = (ROOT / "report-template.html").read_text()
    live = re.sub(r"<!--.*?-->", " ", template, flags=re.S)
    start = live.find('<h2 id="s8"')
    end = live.find('<details class="sec" id="sec9"', start)
    assert start > 0 and end > start, (
        "§8's live span could not be bounded in report-template.html -- the heading or "
        "§9's wrapper has been renamed, and this pin would otherwise sweep the rest of "
        "the template")
    section = live[start:end]

    gaps = {n for n, spec in rt.TOKENS.items() if spec.get("kind") == "gap"}
    referenced = set(re.findall(r"\{\{([A-Z0-9_]+)\}\}", section))
    assert not (referenced & gaps), (
        f"report-template.html's live §8 markup references the KNOWN_GAPS token(s) "
        f"{sorted(referenced & gaps)}. A gap token in live markup makes "
        "generate_report.py demand a human-supplied override, so every regeneration of "
        "this section starts by asking someone to supply a figure this repo has "
        "declared it cannot derive")

    valued = []
    for raw_sentence in re.split(r"\.(?=\s|<|$)", section):
        sentence = htmlmod.unescape(re.sub(r"<[^>]+>", " ", raw_sentence))
        capacity = _ADDED_CAPACITY_EARNS_RE.search(sentence)
        priced = _ANY_PRICE_RE.search(sentence) or re.search(r"\{\{[A-Z0-9_]+\}\}",
                                                             sentence)
        if not (capacity and priced):
            continue
        assert "{{MARGINAL_KW_VALUE_YR}}" in sentence and 'class="pill y">modeled<' in raw_sentence, (
            f"report-template.html's live §8 markup prices added capacity: "
            f"{sentence.strip()!r} carries {capacity.group(0)!r} and "
            f"{priced.group(0)!r}, and is not the sentence that quotes "
            "{{MARGINAL_KW_VALUE_YR}} with the modeled pill. What one more kW would earn "
            "is data/marginal_capacity_value.json's bill delta (issue #190), published "
            "through that token and no other way; the template is the route by which "
            "a hand-typed valuation comes back")
        valued.append(sentence.strip())
    assert len(valued) == 1, (
        f"report-template.html's live §8 markup prices added capacity in {len(valued)} "
        f"sentences {valued!r}; exactly one may, through {{{{MARGINAL_KW_VALUE_YR}}}}")
    tail = section[section.index("{{MARGINAL_KW_VALUE_YR}}"):]
    assert "{{MARGINAL_KW_GRANDFATHERING_MULTIPLE}}" in tail, (
        "report-template.html's live §8 markup publishes {{MARGINAL_KW_VALUE_YR}} with no "
        "{{MARGINAL_KW_GRANDFATHERING_MULTIPLE}} conditional grandfathering comparison after it; the value must not "
        "be published without what it is measured against")
    return ("report-template.html's live §8 markup references no KNOWN_GAPS token, prices "
            "added capacity in exactly one sentence, through {{MARGINAL_KW_VALUE_YR}} with "
            "the modeled pill, and follows it with the grandfathering-multiple conditional grandfathering comparison")


def _assert_expansion_qualification(fragment, where, *, full_rule=False):
    """Check the tariff's meaning without pinning the writer's sentence.

    Current equipment is not original approved interconnected capacity. The
    threshold is a rule, not established household headroom; a larger addition
    does not establish automatic loss of the existing facility's legacy term.
    """
    text = re.sub(r"<[^>]*>", " ", fragment)
    text = " ".join(text.split())
    assert not re.search(r"(?:More solar\?|More panels:)\s*No\b|cap (?:alone |still )?decides|"
                         r"tariff decides|cap is what settles", text, re.I), (
        f"{where} gives a blanket expansion rejection from unresolved tariff inputs")
    assert not re.search(r"(?:caps? (?:the )?expansion (?:at|to)|"
                         r"expansion (?:limit|cap|allowance) (?:is|of|at)|"
                         r"(?:approved )?headroom (?:is|of)|that's)\s*~?[\d.]+\s*kW", text, re.I), (
        f"{where} asserts known numerical expansion headroom from current equipment")
    for sentence in re.split(r"(?<=[.!?])\s+", text):
        automatic = re.search(r"(?:exceed\w*|cross\w*)[^.]{0,100}"
                              r"(?:forfeit\w*|los\w*|remov\w*|puts all)", sentence, re.I)
        assert not automatic or re.search(r"does not automatically|not automatic|"
                                          r"does not itself", sentence, re.I), (
            f"{where} claims automatic existing-array grandfathering loss: {sentence}")
    assert re.search(r"(?:approved|original)[^.]{0,80}capacity[^.]{0,80}"
                     r"(?:not determined|unknown|not established)", text, re.I), (
        f"{where} must state original approved capacity is unknown")
    assert re.search(r"headroom[^.]{0,60}(?:not determined|unknown|not established)|"
                     r"(?:does not|cannot)[^.]{0,40}establish[^.]{0,40}headroom", text, re.I), (
        f"{where} must not infer approved headroom from current equipment")
    assert re.search(r"separate[^.]{0,90}(?:eligible tariff|authorized process)", text, re.I), (
        f"{where} omits the separate eligible path for a larger addition")
    if full_rule:
        assert re.search(r"NEM-ST Special Condition 9\(b\)|NEM-ST SC 9\(b\)", text), (
            f"{where} omits current NEM-ST SC 9(b)")
        assert 'tarfKey=871' in fragment, f"{where} omits the primary tariff citation"
        assert re.search(r"greater of 10%[^.]{0,100}original interconnected[^.]{0,60}"
                         r"capacity or 1 kW", text, re.I), (
            f"{where} omits the original-capacity 10%-or-1-kW rule")
        assert re.search(r"annual onsite (?:load|consumption)", text, re.I), (
            f"{where} omits the annual onsite consumption condition")
    return text


def case_s0_expansion_cap_matches_the_s8_one():
    """Both sections keep capacity unknown and a larger addition separate.

    The complete tariff rule belongs in §8; §0 links it. Neither section may
    turn the current DC inventory into known original-approved headroom.
    """
    m = re.search(r"<li><b>More solar\? [^<]*</b>.*?</li>", HTML, re.S)
    assert m, "§0's 'More solar?' bullet not found in index.html"
    s0 = _assert_expansion_qualification(m.group(0), "§0")
    assert re.search(r"[Dd]efer", s0), "§0 must defer expansion pending missing inputs"
    for evidence in ("connection", "settlement", "installed price"):
        assert evidence in s0, f"§0 must name missing {evidence}"
    _assert_expansion_qualification(_s8_section(), "§8", full_rule=True)
    assert '<a href="#s8">' in m.group(0), "§0 must link §8's complete tariff rule"
    return "§0 and §8 keep original capacity/headroom unknown and permit a separate eligible addition"



def case_the_added_capacity_guard_rejects_the_defect_and_accepts_a_priced_install():
    """_ADDED_CAPACITY_EARNS_RE has to fail on the sentences this issue retired
    and pass ordinary §8 prose. Only the first half was ever driven, and the
    second half is where the guard was wrong: a bare "to add" alternative,
    paired with _ANY_PRICE_RE matching any figure anywhere in the sentence,
    refuses an installed price for anything at all -- a string of panels, a
    battery -- while no marginal-capacity valuation is being made. A guard that
    fails on correct input gets switched off, so both directions are pinned.

    The rejected sentences are the ones index.html really published before
    issue #182, plus the paraphrase the narrowed infinitive still has to
    catch."""
    retired = (
        "A marginal new-panel kWh earns that 22.9¢, not the 10.4¢, because the "
        "daytime load is already covered.",
        "That gives 1,642 kWh/kW/yr × 22.9¢ = $376 per kW per year, and at retrofit "
        "pricing of ~$2.50–3.00/W, a 6.6–8.0 year payback.",
        "Set that against what the cap actually permits: 1.0 kW at the 22.9¢ derived "
        "above earns about $378/yr.",
        "At ~$2.50/W to add capacity, an exported kWh still only fetches 22.9¢.",
        "It costs about $3.00/W to add 1 kW, which earns 22.9¢ a kWh.",
    )
    benign = (
        "≈$8,000 to add a second string, and the roof has room for it.",
        "The right time to add storage is once the panels are paid off, at ~$0.30/W.",
        "Net recoverable value ≤ ~$35/yr against ~$8,000–11,000 to swap 30 "
        "microinverters: a non-starter.",
    )
    for sentence in retired:
        capacity = _ADDED_CAPACITY_EARNS_RE.search(sentence)
        assert capacity and _ANY_PRICE_RE.search(sentence), (
            "the added-capacity guard no longer rejects a sentence that prices a "
            f"marginal kW: {sentence!r}"
            + ("" if capacity else " -- no alternative in _ADDED_CAPACITY_EARNS_RE "
                                   "matches it any more"))
    for sentence in benign:
        capacity = _ADDED_CAPACITY_EARNS_RE.search(sentence)
        assert not (capacity and _ANY_PRICE_RE.search(sentence)), (
            f"the added-capacity guard refuses a correct sentence: {sentence!r} carries "
            f"{capacity.group(0)!r} and a price, but values no marginal kW. A guard "
            "that fails on correct input is worse than no guard: narrow the pattern so "
            "every alternative names added CAPACITY rather than an infinitive")
    return (f"the added-capacity guard rejects all {len(retired)} retired valuations "
            f"and accepts {len(benign)} priced sentences that value no marginal kW")


def case_s8_expansion_verdict_rests_on_the_cap_and_the_grandfathering():
    """Keep the tariff qualification and exact artifact-backed dollar range.

    The value compares legacy treatment with whole-facility NBT. A separate
    addition need not transfer the existing array, so it is a conditional
    stake, not an unavoidable cost of expansion.
    """
    section = _s8_section()
    _assert_expansion_qualification(section, "§8", full_rule=True)
    n3 = json.loads((ROOT / "data" / "nem3_grandfathering.json").read_text())
    low = n3["grandfathering_value_range_usd_per_yr"]["low"]
    high = n3["grandfathering_value_range_usd_per_yr"]["high"]
    published = f"{_fmt_usd2(low)}–{_fmt_usd2(high)}/yr"
    assert published in section, f"§8 must retain artifact-backed grandfathering {published}"
    s0 = re.search(r"<li><b>More solar\? [^<]*</b>.*?</li>", HTML, re.S)
    assert s0 and published in s0.group(0), (
        f"§0 must match §8 and the artifact-backed grandfathering {published}")
    text = re.sub(r"<[^>]*>", " ", section)
    for evidence in (r"[Dd]efer (?:(?:rooftop )?expansion|purchase)", r"connection",
                     r"settlement", r"installed price"):
        assert re.search(evidence, text), f"§8 must defer purchase pending {evidence}"
    return f"§8 qualifies expansion under SC 9(b) and retains {published} of grandfathering"


def case_expansion_qualification_rejects_known_headroom_and_automatic_loss():
    """Drive the meaning guard with the retired claims and valid paraphrases."""
    good = ('NEM-ST SC 9(b), <a href="https://tariffsprd.sdge.com/?tarfKey=871">tariff</a>. '
            'Growth uses the greater of 10% of original interconnected nameplate capacity or 1 kW, '
            'subject to annual onsite consumption. Original approved capacity is unknown. '
            'Approved headroom is not established. Larger additions can use a separate '
            'eligible tariff or authorized process. Exceeding the limit does not automatically '
            "remove the existing array's legacy treatment.")
    _assert_expansion_qualification(good, "qualified paraphrase", full_rule=True)
    claims = (
        "The tariff caps expansion at ~1.0 kW.",
        "Approved headroom is 1.005 kW.",
        "Exceeding the limit forfeits the existing array's NEM 2.0 status.",
        "Crossing the cap puts all grandfathering at risk.",
        "More panels: No, and the tariff decides it.",
    )
    for claim in claims:
        try:
            _assert_expansion_qualification(good + ' ' + claim, "mutant", full_rule=True)
        except AssertionError:
            pass
        else:
            raise AssertionError(f"qualification guard accepted {claim!r}")
    return f"expansion qualification accepts correct paraphrase and rejects {len(claims)} retired claims"



def case_numeric_expansion_limit_paraphrases_fail_both_publication_checks():
    """P2: uncertainty elsewhere cannot cancel a numeric household limit.

    Probe the actual section checks, not only the helper. The exact review
    sentence and its limit/cap/allowance forms remain contradictory when
    appended to otherwise correctly qualified prose.
    """
    global HTML
    original = HTML
    checks = (case_s0_expansion_cap_matches_the_s8_one,
              case_s8_expansion_verdict_rests_on_the_cap_and_the_grandfathering)
    for check in checks:
        check()
    claims = [f"For this home's 10.05 kW array, the expansion {noun} {link} ~1.0 kW."
              for noun in ("limit", "cap", "allowance")
              for link in ("is", "of", "at")]
    try:
        for claim in claims:
            for section in ("§0", "§8"):
                if section == "§0":
                    HTML, count = re.subn(
                        r"(<li><b>More solar\? [^<]*</b>.*?)(</li>)",
                        lambda m: m.group(1) + f"<p>{claim}</p>" + m.group(2),
                        original, flags=re.S)
                    assert count == 1, "§0 mutation must change exactly one bullet"
                else:
                    marker = '<details class="sec" id="sec9"'
                    assert original.count(marker) == 1, "§8 mutation needs one closing boundary"
                    HTML = original.replace(marker, f"<p>{claim}</p>\n" + marker)
                # §0's check also reads §8; §8's own check only reads its
                # grandfathering figure in §0, so do not expect it to judge
                # §0's separate numeric-limit prose.
                for check in checks if section == "§8" else checks[:1]:
                    try:
                        check()
                    except AssertionError as e:
                        assert "asserts known numerical expansion headroom" in str(e), (
                            f"{check.__name__} rejected {claim!r} for an unrelated reason: {e}")
                    else:
                        raise AssertionError(
                            f"{check.__name__} accepted unsupported {section} claim {claim!r}")
    finally:
        HTML = original
    for check in checks:
        check()
    return (f"both publication checks reject {len(claims)} numeric expansion-limit forms "
            "in §8; §0's check also rejects them in its bullet, and current qualified prose passes")



def case_s8_specific_yield_matches_the_token_rendered_one():
    """RELATIONSHIP, §8's repowering paragraph against §2's verdict line: SAME
    QUANTITY, ONE COMPUTED AND ONE TYPED. §2's is report_tokens' SPECIFIC_YIELD
    rendered into the page; §8's is a human copy of the same figure, which is
    exactly why they can drift apart. Neither is recomputed here, because the
    array nameplate it divides by lives in private/household.yaml and this file
    runs without the private archive."""
    m = re.search(r"<p>Repowering has no demonstrated economic case here\..*?</p>", HTML, re.S)
    assert m, "§8's repowering paragraph not found in index.html"
    typed = re.search(r"([\d,]+) kWh/kW/yr", m.group(0))
    assert typed, "§8's repowering paragraph no longer states the array's specific yield"
    verdict = re.search(r'<p class="verdict">(?:In one sentence: |At age )'
                        r'(?:(?!</p>)[^\n])*?([\d,]+) kWh/kW', HTML)
    assert verdict, "§2's verdict line no longer states a specific yield to compare against"
    assert typed.group(1) == verdict.group(1), (
        f"§8's repowering paragraph uses {typed.group(1)} kWh/kW/yr while §2's verdict "
        f"line publishes {verdict.group(1)} kWh/kW from SPECIFIC_YIELD -- the human copy "
        "has drifted from the token-rendered figure")
    return (f"§8's typed {typed.group(1)} kWh/kW/yr specific yield matches the "
            "SPECIFIC_YIELD figure §2's verdict line renders")


def case_s0_more_solar_bullet_keeps_the_two_shares_apart():
    """issue #143 review: the §2/§8 sweep left a live instance of the same
    referent conflation in the BOTTOM LINE, where the report's most-read
    sentence sat outside the guard because the guard reads two named
    paragraphs.

    §0's "more solar" item read "(60% exported at ~10¢)", attaching the
    super-off-peak export credit -- which is what the 10am-2pm slice earns --
    to the all-hours export share. Only the midday slice of those exports
    credits there; the rest leave in off-peak and on-peak hours, which under
    NEM 2.0 credit at UDC+CEA, several times higher (rates.py: 46.2¢ summer
    off-peak, 81.9¢ summer on-peak, against 7.6¢ super-off-peak).

    §0 is basic tier, so the item states the two shares and nothing about the
    export price: what it needs to settle the question is already in the clause
    beside it (the separate tariff path and conditional grandfathering value) and the
    derivation is §8's job. Same guard as §2 and §8, on the same two
    artifact-derived figures."""
    m = re.search(r"<li><b>More solar\? [^<]*</b>.*?</li>", HTML, re.S)
    assert m, "§0's 'More solar?' bullet not found in index.html"
    item = m.group(0)

    export_pct = _export_share_pct()
    midday_pct = _midday_export_share_pct()

    for value in (f"exports {export_pct}% of production",
                  f"{midday_pct}% of those exports leave in the {_MIDDAY_WINDOW_WORDS[0]} window"):
        assert value in item, f"§0's 'more solar' bullet: {value!r} not found in it"
    _assert_the_two_shares_stay_apart(item, "§0's 'more solar' bullet",
                                      export_pct, midday_pct)
    return (f"§0's 'more solar' bullet states {export_pct}% exported and "
            f"{midday_pct}% of that in the {_MIDDAY_WINDOW_WORDS[0]} window, with no "
            f"time of day and no export price attached to the all-hours share")


# Two-week windows CONSTRUCTED around a named DST Sunday, so the weighting
# guard below keeps testing the correction even if the committed analysis
# window is re-based onto a year that misses one, and a third with no
# transition in it as the control.
_SPRING_PROBE_WINDOW = (dt.date(2026, 3, 1), dt.date(2026, 3, 14))    # 2026-03-08
_FALL_PROBE_WINDOW = (dt.date(2025, 11, 1), dt.date(2025, 11, 14))    # 2025-11-02
_FLAT_PROBE_WINDOW = (dt.date(2026, 1, 1), dt.date(2026, 1, 14))      # no transition


def case_the_midday_share_weights_each_hour_by_its_real_interval_count():
    """issue #143 (review): data/hourly_profile.csv's cells are
    per-interval MEANS, and a window spanning a DST Sunday holds unequal
    hour-of-day buckets, so the 10am-2pm share has to weight each mean by the
    number of intervals its own bucket holds. Summing the means as if the
    buckets matched is arithmetic that is wrong by a little always and could,
    near an integer-rounding boundary, reject a correctly regenerated report.

    Runs on its own constructed windows rather than on the committed one for
    two reasons: the committed window's transitions are an accident of the
    year it covers, and the committed profile exports exactly 0.000 at 01:00
    and 02:00 -- the two hours a DST Sunday resizes -- so on this household's
    data the two routes agree to the last digit and could not tell a correct
    weighting from a wrong one."""
    spring = _dates_between(*_SPRING_PROBE_WINDOW)
    fall = _dates_between(*_FALL_PROBE_WINDOW)
    flat_days = _dates_between(*_FLAT_PROBE_WINDOW)

    # 1. The bucket sizes themselves, straight off rates.expected_day_hours().
    for days, hour, delta, what in ((spring, 2, -4, "spring-forward"),
                                    (fall, 1, +4, "fall-back")):
        counts = _intervals_per_hour_of_day(days)
        flat = 4 * len(days)
        odd = sorted(h for h, n in counts.items() if n != flat)
        assert odd == [hour], (
            f"over a window containing the {what} Sunday the hours whose interval "
            f"count differs from {flat} are {odd}, not [{hour}] -- the weights are "
            f"not being read off rates.expected_day_hours()")
        assert counts[hour] == flat + delta, (
            f"the {what} Sunday should leave hour {hour} with {flat + delta} "
            f"intervals over this window, not {counts[hour]}")
    counts = _intervals_per_hour_of_day(flat_days)
    assert set(counts.values()) == {4 * len(flat_days)}, (
        f"a window with no DST transition should give every hour "
        f"{4 * len(flat_days)} intervals, got {sorted(set(counts.values()))} -- "
        f"the weighting is inventing a difference where the clock has none")

    # 2. The share those sizes produce, against hand arithmetic an
    #    equal-weight route cannot reach. The probe profile is flat at 1.0
    #    everywhere except the ONE hour the transition resizes, which carries
    #    3.0, so the whole disagreement between the two routes is attributable.
    for days, hour, delta, what in ((spring, 2, -4, "spring-forward"),
                                    (fall, 1, +4, "fall-back")):
        profile = dict.fromkeys(range(24), 1.0)
        profile[hour] = 3.0
        flat = 4 * len(days)
        # 4 midday hours at 1.0; 19 more flat hours at 1.0; the odd hour at 3.0.
        by_hand = (4 * flat) / (23 * flat + 3.0 * (flat + delta))
        equal_weighted = 4 / (23 + 3.0)
        assert abs(by_hand - equal_weighted) > 1e-4, (
            f"the {what} probe cannot distinguish the two routes -- it is not "
            f"evidence about the weighting")
        got = _midday_share_of(profile, _intervals_per_hour_of_day(days))
        assert abs(got - by_hand) < 1e-12, (
            f"over a window containing the {what} Sunday the 10am-2pm share of a "
            f"profile carrying 3.0 at hour {hour} is {by_hand:.9f}; "
            f"_midday_share_of returned {got:.9f}. Summing the means unweighted "
            f"would return {equal_weighted:.9f} -- an hour is being counted at a "
            f"bucket size it does not have")

    # 3. What the correction is worth on the committed data, and how much room
    #    the published integer has. Both are reported rather than asserted: the
    #    figure is pinned by the two cases above, and a bound on the delta
    #    would be a bound on the household's night exports, not on this file.
    with (ROOT / "data" / "hourly_profile.csv").open() as fh:
        live = {int(r["dt"]): float(r["exp"]) for r in csv.DictReader(fh)}
    weighted = _midday_share_of(live, _intervals_per_hour_of_day(
        _analysis_window_dates()))
    unweighted = sum(live[h] for h in _MIDDAY_EXPORT_HOURS) / sum(live.values())
    published = _midday_export_share_pct()
    assert round(weighted * 100) == published, (
        f"the weighted 10am-2pm export share is {weighted * 100:.6f}%, which does "
        f"not round to the {published}% §2 publishes")
    to_boundary = 0.5 - abs(weighted * 100 - round(weighted * 100))
    return (f"the 10am-2pm export share weights each hour by its own interval "
            f"count from rates.expected_day_hours() (hour 1 +4 on the fall-back "
            f"Sunday, hour 2 -4 on the spring-forward one, both inside the "
            f"committed window), reproducing hand arithmetic no unweighted sum "
            f"can reach; on the committed profile the correction moves the share "
            f"by {abs(weighted - unweighted) * 100:.6f} pp to {weighted * 100:.4f}%, "
            f"{to_boundary:.4f} pp from the nearest rounding boundary, and §2 "
            f"still publishes {published}%")


# Synthetic shares for the probes below -- the two figures the referent guard
# has to keep apart, held apart by construction so the probes stay readable
# and keep working when the artifacts move. The live figures are pinned by the
# two cases above; what is under test here is the guard itself.
_REFERENT_PROBE_EXPORT_PCT = 60      # exports over production, at ANY hour
_REFERENT_PROBE_MIDDAY_PCT = 63      # the 10am-2pm slice of those exports


# The two sides of a percentage a phrase can be written on. Every probe below
# runs on both, because a guard that reads one side is exactly the guard this
# case shipped with: the defect survives being reordered around the figure.
_PROBE_POSITIONS = ("before", "after")


def _referent_probe_paragraph(timing, attached, position):
    """§2's paragraph with `timing` either ATTACHED to the export share (the
    defect: a time of day predicated of exports-over-production) or sitting in
    the sentence that introduces the measured window (how the report states
    it, and what must stay clean) -- and, either way, written on the side of
    the figure `position` names.

    Written as prose the report could plausibly carry, not as a minimal
    string, so a probe that passes is evidence about the real shape. Some
    members read awkwardly in the slot ("it leaves noon", "In the noon,") --
    detection is what is being probed, not grammar."""
    assert position in _PROBE_POSITIONS, position
    export, midday = _REFERENT_PROBE_EXPORT_PCT, _REFERENT_PROBE_MIDDAY_PCT
    opening = '<p class="small">That last split is the key architectural fact of this '
    if attached:
        # The defect, on each side of the export share: the reordering the
        # tail-only cutter could not see is the "before" arm.
        claim = (f"house: In the {timing}, {export}% of what the array makes leaves "
                 f"as exports."
                 if position == "before" else
                 f"house: {export}% of what the array makes leaves as exports, and "
                 f"it leaves in the {timing}.")
        concentration = "The exports concentrate:"
        window = f"{midday}% of those exported kWh go out in the 10am–2pm window"
    else:
        # Legitimate: the timing sits with the figure that MEASURES it, again
        # on each side of that figure.
        claim = f"house: {export}% of what the array makes leaves as exports."
        concentration = (f"The exports concentrate in the {timing}:"
                         if position == "before" else "The exports concentrate:")
        window = (f"{midday}% of those exported kWh go out in the 10am–2pm window"
                  + ("" if position == "before" else f", in the {timing}"))
    return (f"{opening}{claim} {concentration} {window}, while the EV charged between "
            f"midnight and 6am on 323 of the year's 365 nights.</p>")


def _referent_guard_rejects(para):
    """The offenders _assert_the_two_shares_stay_apart names for `para`, or
    None if it accepts the paragraph."""
    try:
        _assert_the_two_shares_stay_apart(
            para, "probe", _REFERENT_PROBE_EXPORT_PCT, _REFERENT_PROBE_MIDDAY_PCT)
    except AssertionError as e:
        return str(e)
    return None


def case_the_referent_guard_rejects_every_paraphrase_of_the_timing_claim():
    """issue #143 review: the referent guard can only see what its vocabulary
    carries, and its first draft carried two phrases.

    That was enough to catch the defect as originally written and not enough
    to catch it reworded: "60% of what the array makes leaves as exports, and
    it leaves in the middle of the day" attaches a time of day to the
    exports-over-production share exactly as the retired wording did -- and it
    contradicts the next sentence, which measures 63% in the window -- yet the
    guard passed it. A referent rule that a paraphrase walks through is not a
    referent rule.

    So probe MEMBER BY MEMBER, generated off _TIME_OF_DAY_WORDS so a phrase
    added tomorrow is probed tomorrow with no edit here. Each member is probed
    in four shapes -- attached to the export share and in the concentration
    sentence, each written BEFORE the figure and AFTER it. Both axes matter and
    for different reasons. Attached must be rejected while the concentration
    sentence -- where the report legitimately says WHEN the exports leave,
    backed by the measured window -- must be accepted, or a guard could pass
    the first half by flagging everything. And each of those must hold on both
    SIDES of the figure, because the second review of this case found that
    reading only the text after a percentage let the identical defect through
    reordered: "At midday, 60% of what the array makes leaves as exports" says
    what the retired wording said, keeps every substring the live paragraph
    checks look for, and was reported clean.

    Deletion is the one weakening these probes cannot see (a phrase removed
    from the constant removes its own probe), which is what
    _TIME_OF_DAY_VOCABULARY_FLOOR is for."""
    gone = [w for w in _TIME_OF_DAY_VOCABULARY_FLOOR if w not in _TIME_OF_DAY_WORDS]
    assert not gone, (
        f"_TIME_OF_DAY_WORDS no longer carries {gone}, so a paragraph placing the "
        f"export share {gone} is invisible to this guard. Narrowing the vocabulary is "
        "allowed and hiding it is not: say why in _TIME_OF_DAY_VOCABULARY_FLOOR and "
        "drop it there too, in the same commit, where a reviewer reads it")

    for timing in _TIME_OF_DAY_WORDS:
        for position in _PROBE_POSITIONS:
            broken = _referent_probe_paragraph(timing, attached=True, position=position)
            reported = _referent_guard_rejects(broken)
            assert reported, (
                f"the guard accepts {timing!r} written {position} the "
                f"{_REFERENT_PROBE_EXPORT_PCT}% export share: {broken!r}")
            assert timing in reported, (
                f"the guard rejects {timing!r} written {position} the export share but "
                f"does not name it, so the failure does not say which words to move: "
                f"{reported}")
            clean = _referent_probe_paragraph(timing, attached=False, position=position)
            assert _referent_guard_rejects(clean) is None, (
                f"the guard also rejects {timing!r} written {position} the "
                f"{_REFERENT_PROBE_MIDDAY_PCT}% figure in the concentration sentence, "
                f"where the report states it legitimately -- it is flagging the phrase "
                f"rather than its referent: {_referent_guard_rejects(clean)}")

    # The two shapes above, spelled out once each against the wording the
    # report actually retired and the wording it now carries -- the generated
    # probes share a builder with them, and a builder that drifted would take
    # every probe with it.
    retired = ('<p class="small">That last split is the key architectural fact of this '
               "house: 60% of what the array makes leaves as exports, and it leaves in "
               "the middle of the day. 63% of those exported kWh go out in the 10am–2pm "
               "window, while the EV charged between midnight and 6am on 323 of the "
               "year's 365 nights.</p>")
    assert _referent_guard_rejects(retired), (
        "the wording this case exists to reject is accepted again: a midday claim "
        "predicated of the whole export share, contradicted by the 63% beside it")

    # The same defect with the timing moved AHEAD of the figure -- the review
    # finding that widened the cutter. Nothing else about it is unusual: it
    # carries, word for word, every substring §2's live case demands, so the
    # substring checks cannot see it and the referent guard is the only thing
    # standing between this sentence and publication. Asserted against
    # _assert_the_two_shares_stay_apart itself (through _referent_guard_rejects),
    # which is the function case_s2 and case_s8 run on the published paragraphs.
    reordered = ('<p class="small">That last split is the key architectural fact of this '
                 "house: At midday, 60% of what the array makes leaves as exports. 63% "
                 "of those exported kWh go out in the 10am–2pm window, while the EV "
                 "charged between midnight and 6am on 323 of the year's 365 nights.</p>")
    for value in ("60% of what the array makes leaves as exports",
                  "63% of those exported kWh go out in the 10am–2pm window",
                  "the EV charged between midnight and 6am on 323 of the year's 365 "
                  "nights"):
        assert value in reordered, (
            f"this probe no longer states {value!r}, so it is no longer the shape §2's "
            "live case would wave through -- rewrite it to keep every substring that "
            "case demands, or it proves nothing about the gap it exists to hold shut")
    leading = _referent_guard_rejects(reordered)
    assert leading and "midday" in leading, (
        "a time of day written BEFORE the export share is accepted: 'At midday, 60% of "
        "what the array makes leaves as exports' predicates the midday timing of the "
        "whole export share exactly as the retired wording did, and it passes every "
        f"substring §2 checks -- the guard reports {leading!r}")

    published = re.search(r'<p class="small">The array exports.*?</p>', HTML, re.S)
    assert published, "§2's export-timing paragraph not found in index.html"
    assert _referent_guard_rejects(published.group(0)) is None, (
        "§2's published paragraph attaches a time of day to the export share: "
        f"{_referent_guard_rejects(published.group(0))}")
    return (f"the export-share referent guard rejects all {len(_TIME_OF_DAY_WORDS)} of "
            f"its time-of-day phrases attached to the export share on either side of it "
            f"({len(_TIME_OF_DAY_WORDS) * len(_PROBE_POSITIONS)} probes), names the "
            f"offender in each, accepts every one of them on either side of the "
            f"{_REFERENT_PROBE_MIDDAY_PCT}% figure in the concentration sentence, "
            f"rejects the reordered wording that keeps every substring §2 checks, and "
            f"still carries all {len(_TIME_OF_DAY_VOCABULARY_FLOOR)} committed "
            "vocabulary members")


# The four rewordings the sentence-bounded cutter accepted, verbatim from the
# review that found them. The first is the one the branch already rejected and
# is here as the control: the other three are it with the comma changed to a
# period, which is the whole edit that used to republish the defect.
_SENTENCE_SPLIT_REWORDINGS = (
    ("comma (already rejected)",
     "60% of what the array makes leaves as exports, and it leaves in the middle "
     "of the day."),
    ("next sentence, quantified back-reference",
     "60% of what the array makes leaves as exports. Nearly all of it leaves in "
     "the middle of the day."),
    ("next sentence, bare pronoun",
     "60% of what the array makes leaves as exports. It all goes out at midday."),
    ("previous sentence",
     "Almost all of it at midday. 60% of what the array makes leaves as exports."),
)


def _sentence_split_probe(claim):
    """§2's paragraph with its opening claim replaced by `claim`, and every
    other substring §2's live case demands left in place -- so a probe that the
    referent guard accepts is a sentence the report could publish today."""
    return ('<p class="small">That last split is the key architectural fact of this '
            f"house: {claim} The exports concentrate: "
            f"{_REFERENT_PROBE_MIDDAY_PCT}% of those exported kWh go out in the "
            "10am–2pm window, while the EV charged between midnight and 6am on 323 "
            "of the year's 365 nights.</p>")


def case_the_referent_guard_reads_across_a_sentence_boundary():
    """issue #143 review round 3: the clause cutters both stopped at a period,
    so the timing claim only had to move one sentence over and point back.

    Three of the four wordings below were measured against the shipped guard
    and ACCEPTED, each with a listed vocabulary member present -- this is not
    the unlisted-paraphrase limit deferred to #180, it is the guard passing a
    phrase it knows. A comma-to-period edit republished the defect the branch
    exists to retire.

    The rule is that a clause absorbs the RUN of FIGURE-FREE sentences beside
    it: a sentence with no digit in it measures nothing of its own, so a time
    of day in it can only be describing the measurement next door.

    THE RULE THAT WAS NOT ADOPTED is pinned here too, because it is the
    obvious one and someone will propose it again. "Every sentence carrying a
    time-of-day phrase must also carry the midday window or the midday share"
    is measured below against §8's published paragraph, which carries sentences
    that state neither and are correct -- so that rule would fail the live
    report, and the counterexample is asserted rather than remembered."""
    for label, claim in _SENTENCE_SPLIT_REWORDINGS:
        para = _sentence_split_probe(claim)
        assert f"{_REFERENT_PROBE_EXPORT_PCT}% of what the array makes leaves as " \
               "exports" in para, (
            f"the {label} probe no longer states the export share in the words §2's "
            f"live case demands, so it is not the sentence that walked through")
        reported = _referent_guard_rejects(para)
        assert reported, f"the guard accepts the {label} reworking: {para!r}"
        assert "middle of the day" in reported or "midday" in reported, (
            f"the guard rejects the {label} reworking without naming the words to "
            f"move: {reported}")

    # Both shapes, over the whole vocabulary rather than the two phrases the
    # four literals happen to use -- generated so a phrase added tomorrow is
    # probed tomorrow, the same discipline the sibling case follows.
    for timing in _TIME_OF_DAY_WORDS:
        for label, claim in (
                ("after", f"{_REFERENT_PROBE_EXPORT_PCT}% of what the array makes "
                          f"leaves as exports. Nearly all of it leaves in the {timing}."),
                ("before", f"Nearly all of it in the {timing}. "
                           f"{_REFERENT_PROBE_EXPORT_PCT}% of what the array makes "
                           f"leaves as exports.")):
            reported = _referent_guard_rejects(_sentence_split_probe(claim))
            assert reported and timing in reported, (
                f"a bare sentence carrying {timing!r} written {label} the export "
                f"share is accepted, or rejected without naming it: {reported}")

    # THE BOUNDARY, from the other side: a neighbouring sentence that carries
    # its OWN figures is making its own claim and must still be accepted, or
    # the rule is just "no time of day anywhere near the share" and §8 cannot
    # be written. This is §8's real next sentence.
    priced = _sentence_split_probe(
        f"{_REFERENT_PROBE_EXPORT_PCT}% of what the array makes leaves as exports. "
        "Since the 2026 TOU change those midday exports credit at only ~10.4¢/kWh.")
    assert _referent_guard_rejects(priced) is None, (
        "a neighbouring sentence that states its own measured figures is being read "
        "as a back-reference to the export share: "
        f"{_referent_guard_rejects(priced)}")

    # The rule that was NOT adopted, measured on the live §8 paragraph.
    live = re.search(r"<p>The existing array exports.*?</p>\s*<p>Those exports total.*?</p>", HTML, re.S)
    assert live, "§8's 'more panels' paragraph not found in index.html"
    s8 = live.group(0)
    midday_pct = _midday_export_share_pct()
    counterexamples = [
        s8[a:b] for a, b in _sentence_spans(s8)
        if _time_of_day_words_in(s8[a:b])
        and not any(w.casefold() in s8[a:b].casefold() for w in _MIDDAY_WINDOW_WORDS)
        and f"{midday_pct}%" not in s8[a:b]]
    assert counterexamples, (
        "§8 no longer carries a sentence that names a time of day without restating "
        "the window or the midday share, so the sentence-level rule this file "
        "rejected may now be available -- re-measure it before keeping the "
        "figure-free-run rule, and delete this assertion if it is adopted")

    for where, pattern in (("§2", r'<p class="small">The array exports.*?</p>'),
                           ("§8", r"<p>The existing array exports.*?</p>\s*<p>Those exports total.*?</p>"),
                           ("§0", r"<li><b>More solar\? [^<]*</b>.*?</li>")):
        m = re.search(pattern, HTML, re.S)
        assert m, f"{where}'s guarded passage not found in index.html"
        assert _assert_the_two_shares_stay_apart(
            m.group(0), where, _export_share_pct(), midday_pct) is None
    return (f"the referent guard now reads the run of figure-free sentences beside a "
            f"figure, rejecting all {len(_SENTENCE_SPLIT_REWORDINGS)} sentence-split "
            f"rewordings and every one of {len(_TIME_OF_DAY_WORDS)} vocabulary phrases "
            f"moved into a sentence of its own on either side "
            f"({len(_TIME_OF_DAY_WORDS) * 2} probes), while still accepting a "
            f"neighbouring sentence that carries its own figures and all three "
            f"published passages; §8 carries {len(counterexamples)} sentence(s) that "
            f"rule out the narrower sentence-level rule")


def case_the_referent_guard_reads_a_percentage_only_when_it_is_unambiguous():
    """issue #143 review round 3: the guard matches every occurrence of a
    figure and has no idea what any of them measures.

    §8 already carries "61-87¢" in a sentence about battery arbitrage, one
    keystroke from a second "60%" that this guard would have read as the export
    share and rejected as a referent error, with a message pointing the writer
    at the arbitrage sentence. Unrelated figures that collide are not the
    guard's to adjudicate; failing accurately is."""
    ambiguous = _sentence_split_probe(
        f"{_REFERENT_PROBE_EXPORT_PCT}% of what the array makes leaves as exports. A "
        f"battery would monetize {_REFERENT_PROBE_EXPORT_PCT}% of the midday surplus "
        "instead.")
    reported = _referent_guard_rejects(ambiguous)
    assert reported, (
        "two occurrences of the export share in one paragraph are accepted, so the "
        "guard is judging clauses it cannot attribute")
    assert "appears 2 times" in reported, (
        f"a paragraph carrying the export share twice fails for the wrong reason: "
        f"{reported}. It should say the figure is ambiguous, not name a referent "
        f"error in a sentence that may be about something else entirely")
    assert "a different quantity" not in reported, (
        f"the ambiguous paragraph is reported as a referent error: {reported}")

    # And the same paragraph with the second occurrence written any other way
    # is fine -- what is banned is the collision, not the sentence.
    fine = _sentence_split_probe(
        f"{_REFERENT_PROBE_EXPORT_PCT}% of what the array makes leaves as exports. A "
        "battery would monetize three fifths of that surplus instead.")
    assert _referent_guard_rejects(fine) is None, (
        f"the uniqueness rule is rejecting more than a digit collision: "
        f"{_referent_guard_rejects(fine)}")
    return (f"the referent guard refuses a paragraph carrying "
            f"{_REFERENT_PROBE_EXPORT_PCT}% twice, naming the collision rather than "
            f"reporting a referent error against whichever sentence it landed in, and "
            f"accepts the same paragraph once the second figure is written in words")


def case_the_s2_verdict_locator_tolerates_inline_markup():
    """issue #143 review round 3: _S2_VERDICT_MIDDAY_RE required the span
    between "In one sentence: " and the percentage to be TAG-FREE.

    S2_VERDICT is a token-rendered sentence in a report whose prose carries
    <b>, <i>, <a href="#sN"> and <span class="pill"> everywhere. Any one of
    them written ahead of the figure broke the search, and the case then
    reported "§2's verdict line no longer states a 10am-2pm share of exports"
    -- a formatting change misdiagnosed as a deleted claim, which sends the
    reader to look for prose that is still there."""
    live = _S2_VERDICT_MIDDAY_RE.search(HTML)
    assert live, ("§2's verdict line no longer states a "
                  f"{_MIDDAY_WINDOW_WORDS[0]} share of exports")

    window = _MIDDAY_WINDOW_WORDS[0]
    for label, marked in (
            ("bold", f'<p class="verdict">In one sentence: the array produced <b>16,502 '
                     f"kWh</b>, but {live.group(1)}% of its exports leave in the "
                     f"{window} window.</p>"),
            ("section link", f'<p class="verdict">In one sentence: see <a href="#s8">§8'
                             f"</a> -- {live.group(1)}% of its exports leave in the "
                             f"{window} window.</p>"),
            ("evidence pill", f'<p class="verdict">In one sentence: <span class="pill">'
                              f"MODELED</span> {live.group(1)}% of its exports leave in "
                              f"the {window} window.</p>")):
        m = _S2_VERDICT_MIDDAY_RE.search(marked)
        assert m, (f"a {label} tag written between 'In one sentence: ' and the figure "
                   f"hides §2's verdict line from the locator: {marked!r}")
        assert int(m.group(1)) == int(live.group(1)), (
            f"the {label} probe resolves to {m.group(1)}%, not {live.group(1)}%")

    # It must still stop at the paragraph it is reading. A verdict line with no
    # midday claim, followed by one that has it, must not be spliced into a
    # match that spans both -- that would let a deleted claim be satisfied by
    # the next section's.
    spliced = ('<p class="verdict">In one sentence: the rate plan is right.</p>\n'
               f'<p class="verdict">Not a lead-in: {live.group(1)}% of its exports '
               f"leave in the {window} window.</p>")
    assert _S2_VERDICT_MIDDAY_RE.search(spliced) is None, (
        "the locator matched across two verdict paragraphs, so a §2 line that lost "
        "its midday claim can be satisfied by a later one")
    return (f"§2's verdict locator finds the {window} share through inline <b>, <a> "
            f"and <span> markup and still refuses to match across a paragraph "
            f"boundary")


# ---------------------------------------------------------------------------
# Issue #131: REPORT-REQUIREMENTS.md section 10 requires every h2 to open with a one-line
# conclusion, and the report carries one three different ways. The structural
# half of these cases -- every conclusion PRESENT, none doubled, none over the
# density cap -- is pure HTML and runs everywhere, in CI exactly as the chart
# pins above do. One half of one case goes further and asks whether each
# in-heading verdict AGREES with the token that owns it; that resolves through
# report_tokens, and a token needing private/household.yaml (S4_VERDICT_SHORT
# does) is left uncompared and named in the summary line rather than failing
# or quietly passing. Nothing here is gated as a whole.
# ---------------------------------------------------------------------------
TEMPLATE_HTML = (ROOT / "report-template.html").read_text()
# Sections 10 to 12 (report design, provenance, README structure) live in
# REPORT-REQUIREMENTS.md; CLAUDE.md keeps only a pointer to them.
REPORT_REQUIREMENTS_MD = (ROOT / "REPORT-REQUIREMENTS.md").read_text()

_SECTION_H2_RE = re.compile(r'<h2 id="([^"]+)"[^>]*>(.*?)</h2>', re.S)
_TEMPLATE_VERDICT_TOKEN_RE = re.compile(r"\{\{[A-Z0-9_]*VERDICT[A-Z0-9_]*\}\}")


def _in_heading_verdict_scaffold():
    """{section id: (text before the slot, text after it, the slot's token
    name)} for every section whose conclusion sits INSIDE the <h2> itself,
    taken from the template's own {{..._VERDICT_SHORT}} slot.

    The template stays the source of truth for WHICH sections use the
    mechanism -- index.html is that template rendered, so it inherits the set
    by section id -- but it now also yields the literal scaffolding around the
    slot, which is what lets the rendered heading be inspected instead of
    assumed. The conclusion text itself is never pinned here: pinning it would
    make this test a second copy of the report, and it would then only ever
    fail when someone forgot to update the copy.

    The token NAME is carried alongside because the template is also the only
    place that records which token owns a given heading's conclusion; the
    agreement check below resolves it and compares.

    A slot must have literal scaffolding to be checkable, so a template that
    put another token BEFORE the verdict slot fails loudly rather than
    silently reverting to the trust-the-template behaviour this replaced."""
    out = {}
    for sid, inner in _SECTION_H2_RE.findall(TEMPLATE_HTML):
        m = _TEMPLATE_VERDICT_TOKEN_RE.search(inner)
        if not m:
            continue
        prefix, suffix = inner[:m.start()], inner[m.end():]
        assert "{{" not in prefix and "{{" not in suffix, (
            f"report-template.html's {sid} heading wraps its verdict slot in other "
            f"tokens ({inner!r}); the rendered heading can no longer be located by "
            "its literal scaffolding")
        out[sid] = (prefix, suffix, m.group(0).strip("{}"))
    return out


# A conclusion is a clause, not a word: two words is the floor, and it is the
# ONLY quantity pinned about the rendered text. Anything stricter would start
# pinning the sentences themselves.
#
# The floor is the same for all THREE mechanisms. An in-heading verdict, a
# <summary> .teaser and a <p class="verdict"> are interchangeable ways of
# carrying the one conclusion REPORT-REQUIREMENTS.md section 10 requires, so an emptied
# <p class="verdict"></p> has to fail exactly as a heading that lost its
# verdict text does. Crediting the opening TAG alone (which is what the
# paragraph and teaser mechanisms used to do) let a section keep its
# conclusion line in name only: index.html's section 2 line replaced by
# <p class="verdict"></p> left both of these cases green.
_MIN_CONCLUSION_WORDS = 2

_TOKEN_REF_RE = re.compile(r"\{\{[A-Z0-9_]+\}\}")


def _visible_text(fragment):
    """`fragment`'s reader-visible text: comments and tags removed, entities
    unescaped, whitespace-stripped."""
    fragment = re.sub(r"<!--.*?-->", "", fragment, flags=re.S)
    return htmlmod.unescape(re.sub(r"<[^>]+>", "", fragment)).strip()


def _element_text(rest, open_tag, close_tag):
    """The visible text of the element `rest` STARTS with, or None when `rest`
    does not open with `open_tag` or that element is never closed. Neither
    element this is used for (<p>, <span class="teaser">) nests in the report,
    so the first close tag is the right one."""
    if not rest.startswith(open_tag):
        return None
    end = rest.find(close_tag, len(open_tag))
    if end < 0:
        return None
    return _visible_text(rest[len(open_tag):end])


def _carries_conclusion(text, rendered):
    """Whether `text` is a conclusion rather than an empty or stub element.

    In report-template.html an unrendered {{TOKEN}} slot IS the conclusion --
    the same reason the in-heading mechanism is taken on trust there -- so a
    slot satisfies the floor. In the RENDERED report nothing is taken on
    trust: the words have to be there."""
    if text is None:
        return False
    if not rendered and _TOKEN_REF_RE.search(text):
        return True
    return len(text.split()) >= _MIN_CONCLUSION_WORDS


def _rendered_heading_verdict(inner, prefix, suffix):
    """The conclusion a rendered <h2> carries in its template slot's own
    position, or None if the heading is the bare section title.

    Everything before the slot is the section number and title -- literal text
    in the template -- so whatever sits in the slot is by construction the part
    of the heading that goes BEYOND the title. That is the claim this returns,
    which is also where the density cap's lead sentence starts."""
    if not inner.startswith(prefix) or not inner.endswith(suffix):
        return None
    end = len(inner) - len(suffix) if suffix else len(inner)
    text = _visible_text(inner[len(prefix):end])
    if len(text.split()) < _MIN_CONCLUSION_WORDS:
        return None
    return text


def _conclusion_mechanisms(doc, rendered):
    """{section id: set of the conclusion mechanisms a section OPENS with},
    parsed from the document rather than read off a hardcoded id list, so a
    section added later shows up here (with an empty set) instead of slipping
    through.

    This is a set of KINDS and it only ever looks at what immediately follows
    the <h2>, which is the "opens with" half of the invariant. It cannot count
    conclusion lines: three stacked <p class="verdict"> paragraphs collapse to
    {"verdict-line"} here, exactly like one. _conclusion_line_counts below is
    the half that counts.

    `rendered` says whether each mechanism has to be proved by its own
    CONTENT. For report-template.html it does not -- there the unrendered
    {{...}} slot IS the mechanism, in a heading or in a paragraph. For
    index.html it does: this case exists to check the rendered report, and
    crediting a rendered section because its TEMPLATE has a slot let the
    published heading lose its verdict text (leaving the bare '4 · Does a
    battery change which plan is best?') while this test still reported a
    conclusion present. The paragraph and teaser mechanisms had the same
    hole, one tag lower down: they were credited from the opening tag."""
    scaffold = _in_heading_verdict_scaffold()
    found = {}
    for m in _SECTION_H2_RE.finditer(doc):
        sid = m.group(1)
        rest = doc[m.end():].lstrip()
        mech = set()
        if sid in scaffold and (
                not rendered
                or _rendered_heading_verdict(m.group(2), *scaffold[sid][:2])):
            mech.add("in-heading")
        if (doc[:m.start()].rstrip().endswith("<summary>")
                and _carries_conclusion(
                    _element_text(rest, '<span class="teaser">', "</span>"), rendered)):
            mech.add("summary-teaser")
        if _carries_conclusion(
                _element_text(rest, '<p class="verdict">', "</p>"), rendered):
            mech.add("verdict-line")
        found[sid] = mech
    return found


# A conclusion LINE is an element, and "exactly one per section" is a count of
# ELEMENTS -- not a count of mechanism KINDS. Reading len() off the set
# _conclusion_mechanisms returns only ever caught a section MIXING two
# mechanisms: a section carrying the same mechanism twice, or carrying a
# second conclusion line further down where the opening-tag scan cannot see it
# at all, satisfied a guard whose own message said "exactly one per section".
# The two helpers below count the elements themselves over the whole span
# between one <h2> and the next.
#
# Matching is by CLASS rather than by the exact literal opening tag the
# mechanism helpers require, so a second conclusion line cannot duck the count
# by carrying an extra attribute.
_CONCLUSION_ELEMENT_RES = {
    "verdict-line": re.compile(r'<p\b[^>]*\bclass="[^"]*\bverdict\b[^"]*"'),
    "summary-teaser": re.compile(r'<span\b[^>]*\bclass="[^"]*\bteaser\b[^"]*"'),
}


def _conclusion_line_counts(doc):
    """{section id: {mechanism: how many conclusion-line ELEMENTS the section
    carries}}, counted over the whole span from each <h2> to the next.

    The in-heading mechanism contributes 1 to a section that uses it: a
    heading holds at most one verdict slot, which _in_heading_verdict_scaffold
    enforces against the template directly rather than assuming it."""
    scaffold = _in_heading_verdict_scaffold()
    heads = list(_SECTION_H2_RE.finditer(doc))
    counts = {}
    for i, m in enumerate(heads):
        end = heads[i + 1].start() if i + 1 < len(heads) else len(doc)
        span = doc[m.end():end]
        per_mech = {mech: len(rx.findall(span))
                    for mech, rx in _CONCLUSION_ELEMENT_RES.items()}
        per_mech["in-heading"] = 1 if m.group(1) in scaffold else 0
        counts[m.group(1)] = per_mech
    return counts


def _conclusion_lines_outside_sections(doc):
    """How many conclusion-line elements sit ahead of the first <h2>, where no
    section owns them -- the one region the per-section spans above cannot
    see, and so the one place a second conclusion line could be parked."""
    first = _SECTION_H2_RE.search(doc)
    head = doc if first is None else doc[:first.start()]
    return sum(len(rx.findall(head)) for rx in _CONCLUSION_ELEMENT_RES.values())


# Sections allowed to render an <h2> verdict that does NOT say what their own
# token says. EMPTY, and it stays empty: every in-heading verdict in the report
# now carries its token's text.
#
# It held s4 and s8 while issue #141 was open. The case asserts in BOTH
# directions, so an id parked here after its section starts agreeing fails just
# as loudly as a section drifting from its token -- which is how this set got
# emptied rather than forgotten.
_HEADING_VERDICT_TOKEN_DIVERGENCE = set()


def _normalized_verdict(text):
    """A heading verdict reduced to what it CLAIMS: whitespace collapsed and a
    terminating period dropped, since a token supplies the clause and the
    heading may end the sentence for it."""
    return re.sub(r"\s+", " ", text).strip().rstrip(".").strip()


def _heading_verdict_agreement(rendered_headings, resolved_tokens):
    """(agreeing, diverged, unresolved) section-id sets, comparing each
    rendered in-heading verdict against the token that owns it.

    A section whose token is absent from `resolved_tokens` is `unresolved`
    and is NOT compared -- token resolution can need private/household.yaml
    (S4_VERDICT_SHORT does), which CI does not have. Kept pure so the case
    below can be driven with synthetic inputs."""
    agreeing, diverged, unresolved = set(), set(), set()
    for sid, text in rendered_headings.items():
        if sid not in resolved_tokens:
            unresolved.add(sid)
        elif _normalized_verdict(text) == _normalized_verdict(resolved_tokens[sid]):
            agreeing.add(sid)
        else:
            diverged.add(sid)
    return agreeing, diverged, unresolved


# The one function whose except clause may rewrap the household loader's
# SystemExit and keep the pardon: resolve_token in this file (see _raised_in).
_TOKEN_WRAPPER = ROOT / "analysis" / "report_tokens.py"


def _raise_site(exc):
    """The frame `exc` was raised in: the innermost entry of its traceback."""
    tb = exc.__traceback__
    if tb is None:
        return None
    while tb.tb_next is not None:
        tb = tb.tb_next
    return tb.tb_frame


def _rewrapped_in(outer, wrapper):
    """Whether `outer` was raised by the except clause that caught its
    __context__, in that same frame, and that frame is `resolve_token` in the
    file `wrapper`. Any other except clause in that file, present or future,
    that rewraps in its own frame is not the wrapper and is not pardoned.

    The head of a caught exception's traceback is the frame that caught it, so
    a rewrap by the catching clause leaves the outer exception's raise site
    and the inner exception's head on one frame object. A handler that catches
    the inner exception and then fails in a call it makes raises from a frame
    the inner exception never passed through, and does not match."""
    inner, frame = outer.__context__, _raise_site(outer)
    return (frame is not None and inner is not None
            and inner.__traceback__ is not None
            and inner.__traceback__.tb_frame is frame
            and frame.f_code.co_name == "resolve_token"
            and pathlib.Path(frame.f_code.co_filename).resolve() == wrapper)


def _raised_in(exc, path, via=None):
    """Whether `exc` -- or an exception it is attributed to -- has a frame in
    the file `path`.

    Attribution by RAISE SITE, which is a fact about the stack, rather than by
    message text, which is prose the raising module is free to reword. The
    chain matters: report_tokens.resolve_token catches the household loader's
    SystemExit and re-raises its own ("failed to resolve token X: ..."), so
    the loader's frames sit on the chained __context__, not on the exception
    the caller catches.

    Where the walk stops (issue #225). Python sets __context__ on anything
    raised while another exception is being handled, so following it freely
    attributes a failure to whatever happened to be on the stack: a handler
    that caught the loader's exit and then broke for its own reasons would be
    read as the loader failing, and on a machine with no archive (CI) that
    failure would pardon itself. So a link is followed only when it is one of:
      * an explicit `raise ... from e` (__cause__): the raiser named its cause;
      * an implicit __context__ that is a direct rewrap -- raised by the
        except clause that caught it, in the same frame -- from the file
        `via`, which is the one module whose wrapper is the reason the chain
        is walked at all. `via=None` follows explicit causes only.
    A `raise ... from None` (__suppress_context__) is the raiser disclaiming
    its context and ends the walk; so does a rewrap from any other file, and a
    handler that fails in a call it makes rather than in its own clause.
    A self-referential chain terminates."""
    target = pathlib.Path(path).resolve()
    via = pathlib.Path(via).resolve() if via is not None else None
    seen, cur = set(), exc
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        tb = cur.__traceback__
        while tb is not None:
            if pathlib.Path(tb.tb_frame.f_code.co_filename).resolve() == target:
                return True
            tb = tb.tb_next
        if cur.__cause__ is not None:
            cur = cur.__cause__
        elif cur.__suppress_context__ or via is None or not _rewrapped_in(cur, via):
            break
        else:
            cur = cur.__context__
    return False


def _missing_archive_exit(exc, archive_present, loader_path):
    """Whether this SystemExit means "this checkout has no private archive" --
    the ONLY reason a token may be dropped from the agreement comparison.

    SystemExit is report_tokens' GENERAL fail-closed signal. A missing
    private/household.yaml raises it, but so does a broken artifact, a guard
    firing correctly, an unknown token name and a bad format spec. Reading
    every one of them as "needs the private archive" turned the agreement half
    of the case below into a no-op that still reported success -- the same
    defect class the case exists to catch.

    Two conditions, neither of them a message match:
      * the archive really is absent -- `household.PATH.is_file()` is the
        loader's OWN precondition, the one household._load() tests before it
        raises, so this tracks the loader rather than paraphrasing it;
      * the failure really came out of that loader -- a frame in household.py
        on the exception itself, on an explicit cause, or across
        report_tokens' own rewrap of it (_raised_in says where that walk
        stops, and why).
    Each condition alone is too weak. Frames alone would write off a missing
    household KEY, which raises from the same module while the archive is
    present and is a real defect. Absence alone would write off any unrelated
    breakage on a machine that happens to have no archive, which is CI."""
    return not archive_present and _raised_in(exc, loader_path, via=_TOKEN_WRAPPER)


def _resolve_heading_verdict_tokens(scaffold):
    """{section id: resolved token text} for as many in-heading verdict slots
    as this machine can resolve, plus a one-line note on what was skipped.

    Resolution goes through report_tokens, the module that owns these values.
    A token that fails to resolve raises SystemExit, and exactly one kind of
    SystemExit is survivable: the one a checkout without private/household.yaml
    produces (S4_VERDICT_SHORT needs the archive; CI has none). That one leaves
    its section uncompared and named in the summary line. Every other
    SystemExit is a real token failure and fails the case -- raised as an
    AssertionError, since a SystemExit escaping would end the whole run instead
    of being reported as this case failing."""
    if str(ROOT / "analysis") not in sys.path:
        sys.path.insert(0, str(ROOT / "analysis"))
    import household
    archive, loader = household.PATH.is_file(), household.__file__
    try:
        import report_tokens as rt
    except SystemExit as e:                       # pragma: no cover - archive-dependent
        assert _missing_archive_exit(e, archive, loader), (
            f"importing report_tokens failed, and NOT because this checkout lacks the "
            f"private archive (present: {archive}) -- that is a real failure, not "
            f"something to skip: {e}")
        return {}, f"no token resolved ({e})"
    resolved, skipped = {}, []
    for sid, (_, _, token) in sorted(scaffold.items()):
        spec = rt.TOKENS.get(token)
        assert spec is not None, (
            f"report-template.html's {sid} heading references {{{{{token}}}}}, which is "
            "not a report_tokens.TOKENS entry")
        try:
            resolved[sid] = rt.resolve_token(token, spec)
        except SystemExit as e:                   # pragma: no cover - archive-dependent
            assert _missing_archive_exit(e, archive, loader), (
                f"report_tokens could not resolve {token} (§{sid}), and NOT because this "
                f"checkout lacks the private archive (present: {archive}) -- the heading "
                f"cannot be compared against a token that is itself broken: {e}")
            skipped.append(sid)
    note = (f"{len(skipped)} unresolvable without the private archive ({sorted(skipped)})"
            if skipped else "all resolved")
    return resolved, note


def case_every_h2_section_opens_with_exactly_one_conclusion_line():
    index_mech = _conclusion_mechanisms(HTML, rendered=True)
    template_mech = _conclusion_mechanisms(TEMPLATE_HTML, rendered=False)
    assert len(index_mech) >= 16, (
        f"only {len(index_mech)} <h2 id=...> sections parsed out of index.html -- "
        "the parser probably broke")
    assert set(index_mech) == set(template_mech), (
        "index.html and report-template.html disagree about which sections exist: "
        f"index-only {sorted(set(index_mech) - set(template_mech))}, "
        f"template-only {sorted(set(template_mech) - set(index_mech))}")

    # Exactly one, in BOTH files, with no exceptions. Two assertions, because
    # the invariant is two claims: the section OPENS with a conclusion line
    # (the mechanism scan, which only reads what follows the <h2>), and the
    # section carries exactly ONE of them (the element count, over the whole
    # span to the next <h2>). Either alone is passable while the other is
    # violated -- a section whose only .verdict sits at the bottom counts 1
    # but opens with nothing, and a section opening with a .verdict followed
    # by two more opens correctly but carries three.
    for label, doc, mechanisms in (("index.html", HTML, index_mech),
                                   ("report-template.html", TEMPLATE_HTML, template_mech)):
        silent = sorted(sid for sid, m in mechanisms.items() if not m)
        assert not silent, (
            f"{label} sections with no conclusion line at all: {silent} -- every h2 needs "
            'an in-heading verdict, a <summary> .teaser, or a <p class="verdict">')
        line_counts = _conclusion_line_counts(doc)
        extra = {sid: {mech: n for mech, n in per_mech.items() if n}
                 for sid, per_mech in line_counts.items() if sum(per_mech.values()) > 1}
        assert not extra, (
            f"{label} sections carrying MORE than one conclusion line: {extra} -- exactly "
            "one per section (REPORT-REQUIREMENTS.md section 10). This counts ELEMENTS, not mechanism "
            'kinds: two <p class="verdict"> paragraphs in one section are two conclusion '
            "lines even though they share a mechanism")
        stray = _conclusion_lines_outside_sections(doc)
        assert stray == 0, (
            f"{label} carries {stray} conclusion-line element(s) ahead of its first <h2>, "
            "where no section owns them -- the per-section count above cannot see them, so "
            "a duplicate parked there would go unnoticed")

    drifted = {sid: (sorted(template_mech[sid]), sorted(index_mech[sid]))
               for sid in template_mech if template_mech[sid] != index_mech[sid]}
    assert not drifted, (
        f"the rendered report uses a different conclusion mechanism than its "
        f"template for: {drifted}")

    # PRESENCE is now proved; AGREEMENT is the other half. A heading carrying
    # two words at the slot's position satisfies the mechanism without saying
    # what the token that owns the slot says, so compare them. This half needs
    # report_tokens and, for some tokens, the private archive -- everything
    # above runs everywhere, and the ONLY comparison that may be skipped is one
    # a missing archive makes impossible (reported in the summary line, never
    # silently); a token that fails for any other reason fails the case.
    scaffold = _in_heading_verdict_scaffold()
    assert _HEADING_VERDICT_TOKEN_DIVERGENCE <= set(scaffold), (
        "the divergence allowance names sections that no longer use the "
        f"in-heading mechanism: {sorted(_HEADING_VERDICT_TOKEN_DIVERGENCE - set(scaffold))}")
    rendered_headings = {sid: _rendered_heading_verdict(inner, *scaffold[sid][:2])
                         for sid, inner in _SECTION_H2_RE.findall(HTML) if sid in scaffold}
    resolved, note = _resolve_heading_verdict_tokens(scaffold)
    agreeing, diverged, unresolved = _heading_verdict_agreement(rendered_headings, resolved)

    unexpected = sorted(diverged - _HEADING_VERDICT_TOKEN_DIVERGENCE)
    assert not unexpected, (
        "rendered <h2> verdict disagrees with the token that owns it for "
        + ", ".join(f"§{sid} (heading {rendered_headings[sid]!r} vs "
                    f"{scaffold[sid][2]} {resolved[sid]!r})" for sid in unexpected)
        + " -- the heading and its token must state the same conclusion")
    healed = sorted(_HEADING_VERDICT_TOKEN_DIVERGENCE & agreeing)
    assert not healed, (
        f"§{', §'.join(healed)} AGREES with its token, so delete the id from "
        "_HEADING_VERDICT_TOKEN_DIVERGENCE (the set holds only sections that do NOT, "
        "and is empty)")

    counts = {}
    for mech in index_mech.values():
        counts[next(iter(mech))] = counts.get(next(iter(mech)), 0) + 1
    return (f"all {len(index_mech)} h2 sections in both files OPEN with a conclusion line "
            f"and carry exactly one conclusion-line element anywhere in the section, by "
            f"the same mechanism ({counts}); {len(agreeing)} in-heading verdict(s) "
            f"match their token, {len(diverged)} diverge from it, "
            f"{len(unresolved)} not compared -- {note}")


# The density cap governs the BASIC tier only (REPORT-REQUIREMENTS.md section 10); the
# advanced tier is exempt because that audience reads for the derivation. The
# boundary is read off the document itself rather than listed, so a section
# moved across it is scoped correctly without editing this test.
#
# REPORT-REQUIREMENTS.md section 10 defines the break exactly: "35 words or fewer up to its
# first sentence-ending period (a period followed by a space or the tag's end;
# ignore periods glued to digits, as in `$264.10` or `91.5%` -- a human reader
# skips those too)". Glued means BETWEEN digits, which is why the "followed by
# a space or the end" lookahead is the whole rule: a period sitting between two
# digits is followed by a digit and can never match it. An added lookbehind for
# a preceding digit is NOT the rule and over-rejects -- it skips the real break
# in a compliant lead that ends on a figure ("...saves a modeled $1,221.") and
# runs the word count on into the next sentence.
_LEAD_SENTENCE_BREAK_RE = re.compile(r"\.(?=\s|$)")


def _lead_sentence(text):
    """Everything up to the first real sentence-ending period. A period glued
    to digits ($264.10, 91.5%, 6.2–6.5-yr) is not a break -- a human reader
    skips those too -- but a period that ENDS on a figure ($1,221.) is."""
    m = _LEAD_SENTENCE_BREAK_RE.search(text)
    return text[:m.end()] if m else text


def _over_the_density_cap(label, text):
    """A "Nw/Aa" complaint string when `text`'s lead sentence blows REPORT-REQUIREMENTS.md
    section 10's 35-word / 1-aside cap, else None."""
    lead = _lead_sentence(text)
    words = len(lead.split())
    asides = lead.count("(") + lead.count("—")
    if words > 35 or asides > 1:
        return f"{label} {words}w/{asides} asides: {lead[:70]}..."
    return None


def case_basic_tier_verdict_lines_stay_inside_the_density_cap():
    cut = HTML.find('<details id="advanced"')
    assert cut > 0, 'the advanced-tier <details id="advanced"> wrapper is missing'
    basic = HTML[:cut]
    # Issue #131 review round 6: the floor here used to be `len(lines) >= 8`, a
    # hardcoded count of ONE mechanism's elements. It fired first on any
    # rearrangement of the tier and so reported a .verdict shortfall for
    # defects that were nothing of the kind -- a section carrying its
    # conclusion a different legal way, or carrying none at all. The floor is
    # on the SECTIONS, which is what "the basic tier" means; the completeness
    # count below then ties one measured lead sentence to each of them.
    basic_sections = [sid for sid, _ in _SECTION_H2_RE.findall(basic)]
    assert len(basic_sections) >= 9, (
        f"only {len(basic_sections)} basic-tier <h2> sections parsed ({basic_sections}) -- "
        "sections 0-7 and the Monday appendix are all basic-tier, so either the parser or "
        "the advanced-tier boundary broke")
    lines = re.findall(r'<p class="verdict">(.*?)</p>', basic, re.S)
    over = []
    for raw in lines:
        text = htmlmod.unescape(re.sub(r"<[^>]+>", "", raw)).strip()
        over.append(_over_the_density_cap(".verdict", text))

    # A .verdict line is not the only way a basic-tier section states its
    # conclusion: section 4 carries its whole conclusion inside its <h2>, so
    # collecting <p class="verdict"> alone left an overlong or aside-heavy
    # heading verdict passing a gate that claims to cover the basic tier.
    # Sections 8 and 11 use the same mechanism but sit in the ADVANCED tier
    # and are exempt (that audience reads for the derivation), which is why
    # the split is the SAME `cut` the .verdict scan above uses -- read off the
    # document, so a section moved across the boundary is scoped correctly
    # without editing this test.
    #
    # What gets measured is the heading's own claim, not the section number
    # and title in front of it: the lead sentence starts where the template's
    # literal "N · Title" prefix ends, i.e. at the verdict slot's own text.
    scaffold = _in_heading_verdict_scaffold()
    headings = [(sid, _rendered_heading_verdict(inner, *scaffold[sid][:2]))
                for sid, inner in _SECTION_H2_RE.findall(basic) if sid in scaffold]
    # Headings may contain no verdicts; the completeness count below still
    # requires one conclusion for every basic section.
    for sid, text in headings:
        assert text, (
            f"basic-tier §{sid} uses the in-heading verdict mechanism but its rendered "
            "<h2> carries no conclusion after the section title")
        over.append(_over_the_density_cap(f"{sid} heading", text))

    # Issue #131 review round 6: the comment above says the tier boundary is
    # read off the document "so a section moved across it is scoped correctly
    # without editing this test", and this case measured only two of the three
    # conclusion mechanisms. A <summary> .teaser section moved into the basic
    # tier would have gone unmeasured while the summary line still reported the
    # tier covered. The third mechanism is measured too, and the count below
    # proves the coverage instead of assuming it: one lead sentence per
    # basic-tier <h2>, which the sibling case above has already established is
    # exactly one conclusion line per section.
    teasers = re.findall(r'<span class="teaser">(.*?)</span>', basic, re.S)
    for raw in teasers:
        text = htmlmod.unescape(re.sub(r"<[^>]+>", "", raw)).strip()
        over.append(_over_the_density_cap(".teaser", text))

    measured = len(lines) + len(headings) + len(teasers)
    assert measured == len(basic_sections), (
        f"the density cap measured {measured} lead sentences across {len(basic_sections)} "
        f"basic-tier sections ({basic_sections}) -- every basic-tier section must "
        "contribute exactly one, or a section's lead is going unchecked")

    over = [o for o in over if o]
    assert not over, (
        "basic-tier lead sentences over REPORT-REQUIREMENTS.md section 10's density cap "
        f"(35 words, 1 aside): {over}")
    return (f"every one of the {len(basic_sections)} basic-tier sections' lead sentences "
            f"({len(lines)} .verdict, {len(headings)} in-heading, {len(teasers)} .teaser) "
            "lead in 35 words or fewer with at most one aside")


def case_the_two_structural_guards_reject_the_defects_they_exist_to_catch():
    """The two cases above pass on today's report whether or not their logic
    actually checks anything -- that is exactly how every defect fixed in them
    survived review. This drives their helpers with inputs that HAVE the
    defect, so reintroducing one fails here on real output instead of waiting
    for a future report to be wrong in the right way.

    It covers the helpers, not the cases: an assertion the cases themselves
    make but no helper carries is invisible here, so it belongs in the case
    that makes it."""

    # 1. An empty or stub conclusion element is not a conclusion. Crediting the
    #    opening TAG made every one of these pass.
    empty_p = '<h2 id="sX">X · Title</h2>\n<p class="verdict"></p>'
    stub_p = '<h2 id="sX">X · Title</h2>\n<p class="verdict"> <b>Yes.</b></p>'
    real_p = '<h2 id="sX">X · Title</h2>\n<p class="verdict">In one sentence: it works.</p>'
    assert _conclusion_mechanisms(empty_p, rendered=True)["sX"] == set(), \
        'an empty <p class="verdict"></p> still counts as a conclusion line'
    assert _conclusion_mechanisms(stub_p, rendered=True)["sX"] == set(), \
        f'a one-word .verdict counts as a conclusion (floor is {_MIN_CONCLUSION_WORDS} words)'
    assert _conclusion_mechanisms(real_p, rendered=True)["sX"] == {"verdict-line"}, \
        "a real .verdict line stopped counting as a conclusion"
    empty_t = '<summary><h2 id="sY">Y · Title</h2>\n<span class="teaser"></span>'
    real_t = ('<summary><h2 id="sY">Y · Title</h2>\n'
              '<span class="teaser">Cleaning does not pay for itself.</span>')
    assert _conclusion_mechanisms(empty_t, rendered=True)["sY"] == set(), \
        'an empty <span class="teaser"></span> still counts as a conclusion line'
    assert _conclusion_mechanisms(real_t, rendered=True)["sY"] == {"summary-teaser"}, \
        "a real .teaser stopped counting as a conclusion"
    # ... while in the TEMPLATE the unrendered slot is the conclusion, and in
    # the rendered report an unrendered slot is not text.
    slot_p = '<h2 id="sX">X · Title</h2>\n<p class="verdict">{{SX_VERDICT}}</p>'
    assert _conclusion_mechanisms(slot_p, rendered=False)["sX"] == {"verdict-line"}, \
        "the template's own {{...}} verdict slot stopped counting"
    assert _conclusion_mechanisms(slot_p, rendered=True)["sX"] == set(), \
        "an unrendered {{...}} token passes for a conclusion in the rendered report"

    # 1b. "Exactly one conclusion line" is a count of ELEMENTS. Reading it off
    #     the mechanism SET only ever caught a section mixing two mechanisms:
    #     a section repeating one mechanism, or parking a second conclusion
    #     line further down where the opening-tag scan cannot see it, passed a
    #     guard whose message said "exactly one per section".
    one_line = '<h2 id="sX">X · Title</h2>\n<p class="verdict">In one sentence: it works.</p>'
    same_mech_twice = (one_line + '\n<p class="verdict">In one sentence: it also works.</p>')
    lower_down = (one_line + "\n<p>Body copy.</p>\n"
                  '<p class="verdict">In one sentence: a second conclusion.</p>')
    mixed_mechs = (one_line + '\n<span class="teaser">A second conclusion.</span>')
    attr_dodge = (one_line + '\n<p id="x" class="verdict small">A second conclusion.</p>')
    assert sum(_conclusion_line_counts(one_line)["sX"].values()) == 1, \
        "a section with one .verdict line no longer counts as carrying one conclusion line"
    for label, doc in (("the same mechanism twice", same_mech_twice),
                       ("a second .verdict lower down the section", lower_down),
                       ("two different mechanisms", mixed_mechs),
                       ("a second .verdict carrying extra attributes", attr_dodge)):
        assert _conclusion_mechanisms(doc, rendered=True)["sX"] == {"verdict-line"}, (
            f"{label}: the mechanism set is a set of KINDS and must stay one -- if it grew, "
            "the count assertion below is measuring something else")
        assert sum(_conclusion_line_counts(doc)["sX"].values()) == 2, (
            f"{label} is not counted as two conclusion lines, so the "
            '"exactly one per section" assertion cannot see it')
    # ... and a conclusion line parked ahead of every <h2> belongs to no
    # section's span, so it needs its own count or it is invisible.
    assert _conclusion_lines_outside_sections(
        '<p class="verdict">Orphan.</p>\n' + one_line) == 1, \
        "a conclusion line ahead of the first <h2> is not counted as unowned"
    assert _conclusion_lines_outside_sections(one_line) == 0, \
        "a section's own conclusion line is being counted as unowned"

    # 2. The lead sentence ends at a period followed by a space, including one
    #    that lands on a figure. A digit LOOKBEHIND skipped that break and ran
    #    the count into the next sentence, over-counting a compliant lead.
    tail = " " + " ".join(["overrun"] * 60) + "."
    ends_on_a_figure = "In one sentence: the charging fix saves a modeled $1,221." + tail
    assert _lead_sentence(ends_on_a_figure).endswith("$1,221."), \
        "a lead sentence ending on a figure is not being broken at its own period"
    assert _over_the_density_cap(".verdict", ends_on_a_figure) is None, \
        "a 9-word lead ending on a figure is reported over the 35-word density cap"
    # The glued-to-digits exemption REPORT-REQUIREMENTS.md section 10 actually names survives.
    glued = "It cost $264.10 over 91.5% of the days" + tail
    assert _lead_sentence("It cost $264.10 today.") == "It cost $264.10 today.", \
        "a period between two digits is being treated as a sentence break"
    assert _over_the_density_cap(".verdict", glued) is not None, \
        "an overlong lead whose only earlier periods are glued to digits went unreported"

    # 3. An in-heading verdict has to agree with the token that owns it, and a
    #    token this machine cannot resolve is reported as uncompared, never as
    #    agreement.
    agreeing, diverged, unresolved = _heading_verdict_agreement(
        {"sA": "No — it strengthens it.",
         "sB": "the solar array has already paid for itself ",
         "sC": "not compared"},
        {"sA": "Yes — the battery widens the lead",
         "sB": "the solar array has already paid for itself"})
    assert diverged == {"sA"}, f"heading/token divergence not detected: {diverged}"
    assert agreeing == {"sB"}, f"heading/token agreement not detected: {agreeing}"
    assert unresolved == {"sC"}, f"an unresolvable token was compared anyway: {unresolved}"

    # 4. ... and "cannot resolve" means ONE thing: this checkout has no private
    #    archive. Reading report_tokens' general fail-closed SystemExit as that
    #    single cause let a genuinely broken token quietly leave the agreement
    #    check with nothing to compare, and the case still reported success.
    #    The four inputs below are the four combinations that matter. The
    #    loader-side ones are compiled under household.py's own path so they
    #    carry a real frame in that file, which is what the classifier reads.
    loader = str(ROOT / "analysis" / "household.py")
    wrapper = str(_TOKEN_WRAPPER)
    raise_from_loader = compile("raise SystemExit('missing private/household.yaml')",
                                loader, "exec")

    def caught(src, filename):
        """The SystemExit that `src` raises when run as module code under `filename`
        (compile() takes the name on trust, so the frame carries it without the
        file being read), with `raise_from_loader` in scope."""
        try:
            exec(compile(src, filename, "exec"), {"raise_from_loader": raise_from_loader})
        except SystemExit as e:
            return e
        raise AssertionError(f"probe under {filename} did not raise")

    handling = "try:\n    exec(raise_from_loader, {})\nexcept SystemExit:\n"

    def in_function(name, body):
        """`handling` as the body of a function called `name`, then a call to it,
        so the rewrap's frame carries that function name."""
        return (f"def {name}():\n" + textwrap.indent(handling + body, "    ")
                + f"\n{name}()\n")

    direct = caught("exec(raise_from_loader, {})", wrapper)
    # resolve_token's own shape: the except clause that caught the loader's exit
    # raises the wrapper's SystemExit, in the same frame, in report_tokens.py's
    # resolve_token.
    wrapped = caught(in_function("resolve_token", "    raise SystemExit('report_tokens: "
                                 "failed to resolve token S4_VERDICT_SHORT')"), wrapper)
    # The same shape in report_tokens.py under any other name is a broken handler,
    # not the wrapper.
    rewrapped_elsewhere_in_wrapper = caught(
        in_function("_format_spec", "    raise SystemExit('report_tokens: unknown format "
                    "spec for S4_VERDICT_SHORT')"), wrapper)
    # Issue #225: the same shape raised anywhere else. Python sets __context__ on
    # whatever is raised while another exception is being handled, so a broken
    # handler carries the loader's frames on its chain without being the
    # wrapper. Both of these are built in this frame, so the file is this one.
    try:
        try:
            exec(raise_from_loader, {})
        except SystemExit:
            raise SystemExit("report_tokens: unknown format spec for S4_VERDICT_SHORT")
    except SystemExit as e:
        rewrapped_here = e
    try:
        try:
            exec(raise_from_loader, {})
        except SystemExit:
            raise SystemExit("report_tokens: unknown format spec for S4_VERDICT_SHORT") from None
    except SystemExit as e:
        disclaimed_here = e
    # ... and a handler inside report_tokens.py that disclaims its context, or
    # that catches the loader's exit and then fails in some other frame.
    disclaimed_in_wrapper = caught(
        in_function("resolve_token", "    raise SystemExit('report_tokens: bad format "
                    "spec') from None"), wrapper)
    failed_deeper_in_wrapper = caught(
        "def fallback():\n    raise SystemExit('report_tokens: fallback is broken')\n"
        + in_function("resolve_token", "    fallback()"), wrapper)
    # An explicit `from e` is the raiser saying what it failed because of, and
    # is followed from any file.
    try:
        try:
            exec(raise_from_loader, {})
        except SystemExit as inner:
            raise SystemExit("generate_report: could not resolve S4_VERDICT_SHORT") from inner
    except SystemExit as e:
        caused_here = e
    try:
        raise SystemExit("report_tokens: unknown format spec for S4_VERDICT_SHORT")
    except SystemExit as e:
        unrelated = e
    assert _missing_archive_exit(direct, False, loader), \
        "the loader's own missing-archive exit is no longer recognised, so an archive-less " \
        "checkout (CI) would fail this case instead of reporting the token uncompared"
    assert _missing_archive_exit(wrapped, False, loader), \
        "report_tokens' wrapper hides the loader failure it chains from -- the exception " \
        "chain has to be walked across that wrapper, not just the exception that was caught"
    assert not _missing_archive_exit(wrapped, True, loader), \
        "a token failure on a checkout that HAS the private archive is being written off " \
        "as 'needs the archive'"
    assert _missing_archive_exit(caused_here, False, loader), \
        "an explicit `raise ... from e` naming the loader's exit as its cause is not " \
        "followed, so a caller that attributes its failure honestly loses the pardon"
    for probe, what in ((rewrapped_here, "a SystemExit raised outside report_tokens' wrapper "
                                         "while the loader's exit was being handled"),
                        (disclaimed_here, "a `raise ... from None` outside the wrapper"),
                        (rewrapped_elsewhere_in_wrapper, "a same-frame rewrap in "
                                                         "report_tokens.py under a name "
                                                         "other than resolve_token"),
                        (disclaimed_in_wrapper, "a `raise ... from None` inside report_tokens.py"),
                        (failed_deeper_in_wrapper, "a handler in report_tokens.py that caught "
                                                   "the loader's exit and then failed in "
                                                   "another frame")):
        for present in (False, True):
            assert not _missing_archive_exit(probe, present, loader), (
                f"{what} is pardoned as 'this checkout has no private archive' (archive "
                f"present: {present}) -- the classifier follows a __context__ Python "
                f"attached to whatever was raised during handling, so on an archive-less "
                f"machine (CI) that failure drops its own pin and reports green (issue #225)")
    assert not _missing_archive_exit(unrelated, False, loader), \
        "a token failure with nothing to do with the private archive is still being " \
        "swallowed as one, which is what makes the agreement check a silent no-op"
    return ("the conclusion-presence, one-conclusion-line-per-section, density-cap and "
            "heading/token-agreement guards each reject the defect they exist to catch, "
            "and only a missing private archive can drop a token from the agreement check")


# ---------------------------------------------------------------------------
# Cross-document figure pins (issues #165, #166, #176).
#
# Each of these three ties a number index.html publishes to the artifact that
# derives it AND to the second document that restates it, so neither side can
# move alone. All three existed as live disagreements: a stale glossary ratio,
# two unnamed derivations of whole-home load, and a naive degradation band the
# report's own cited estimators fell outside of.
# ---------------------------------------------------------------------------

GLOSSARY = (ROOT / "GLOSSARY.md").read_text()

# "~2.5× cleaner" / "about 2.5× cleaner" -- the ratio, wherever it is stated.
_CARBON_RATIO_RE = re.compile(r"([\d.]+)× cleaner")
# The two whole-home-load figures §1 reconciles, and the gap it states.
_LOAD_BALANCE_RE = re.compile(r"Whole-home load is <b>([\d,]+) kWh/yr</b>")
_LOAD_CT_RE = re.compile(r"SAM8760 load series totals ([\d,]+) kWh, 57 kWh \(([\d.]+)%\) below")
# The naive degradation band appears in two separate report sentences.
_NAIVE_BAND_RES = (
    re.compile(r"decline of about ([\d.]+) to ([\d.]+)% per year"),
    re.compile(r"the ([\d.]+) to ([\d.]+)% range"),
)



def case_midday_vs_overnight_carbon_ratio_is_one_comparison_in_both_documents():
    """issue #176: GLOSSARY.md said midday grid power is ~2.2x cleaner than
    overnight while index.html §0 said ~2.5x, and nothing tied either to an
    artifact.

    They were the SAME comparison -- window mean against window mean -- on two
    generations of the carbon study: 279.0/125.1 = 2.2 on the retired 4-sample-
    day basis in data/carbon_results.json, 270.1/109.1 = 2.5 on the 364-day
    basis in data/carbon_fullyear_results.json. The glossary carried the stale
    one.

    The 2.5x figure also carried a wrong LABEL on the page: it was published as
    a point comparison ("cleaner at noon than at 3am"), which those same hourly
    means put at 2.6x (279.8 at 03h against 107.3 at 12h), not 2.5x. So this
    case pins three things at once -- the ratio in each document, the window
    means it comes from, and that each document names the two WINDOWS rather
    than two hours, since the number is a window average and the point
    comparison is a different (and differently-valued) statistic."""
    cf_path = ROOT / "data" / "carbon_fullyear_results.json"
    assert cf_path.exists(), f"{cf_path} is committed public data and must exist"
    wm = json.loads(cf_path.read_text())["intensity_kg_per_mwh"]["window_means_annual"]
    overnight, midday = wm["sop_overnight_00_06"], wm["solar_midday_10_14"]
    expected = f"{overnight / midday:.1f}"

    m = re.search(r"<li><b>Use the 10am–2pm weekday super-off-peak window.*?</li>", HTML, re.S)
    assert m, "§0's 10am-2pm window bullet not found in index.html"
    bullet = m.group(0)
    entry = next((ln for ln in GLOSSARY.splitlines()
                  if ln.startswith("**Grid carbon intensity**")), None)
    assert entry, "GLOSSARY.md has no 'Grid carbon intensity' entry to check"

    for where, text in (("index.html §0", bullet), ("GLOSSARY.md", entry)):
        hit = _CARBON_RATIO_RE.search(text)
        assert hit, (f"{where} no longer states a 'N× cleaner' midday/overnight ratio -- "
                     "that figure is what this case pins to "
                     "carbon_fullyear_results.json's window means, so it cannot be "
                     "checked at all if the document stops publishing it")
        assert hit.group(1) == expected, (
            f"{where} publishes {hit.group(1)}× cleaner, but "
            f"carbon_fullyear_results.json's window means give "
            f"{overnight}/{midday} = {expected}× -- the two documents and the artifact "
            "must state one ratio")
        for window in ("10am–2pm", "midnight–6am"):
            assert window in text or window.replace("–", "-") in text, (
                f"{where} states the ratio without naming the {window} window it "
                "averages over; the same artifact's hourly means make the noon-vs-3am "
                "POINT comparison a different number "
                f"({json.loads(cf_path.read_text())['intensity_kg_per_mwh']['annual_avg_by_hour'][3]}"
                " against "
                f"{json.loads(cf_path.read_text())['intensity_kg_per_mwh']['annual_avg_by_hour'][12]}"
                " kg/MWh), so which comparison this is has to be said")

    for value in (f"{midday}", f"{overnight}"):
        assert value in entry, (
            f"GLOSSARY.md's grid-carbon entry no longer cites the {value} kg CO₂/MWh "
            "window mean it takes the ratio from, so the ratio is back to hand arithmetic")
    return (f"index.html §0 and GLOSSARY.md both state the midday/overnight ratio as "
            f"{expected}×, over the named 10am–2pm and midnight–6am windows, from "
            f"carbon_fullyear_results.json's {overnight}/{midday} kg CO₂/MWh window means")


def case_whole_home_load_names_both_derivations_and_states_their_gap():
    """issue #166: ANNUAL_LOAD_KWH resolved to 29,914 while index.html §2
    published 29,857, and neither derivation was named.

    They are two compared calculations; acquisition independence remains unresolved. 29,914 is the
    utility-meter energy balance -- imports + (production − exports), every
    term from a committed artifact (data/report_data.json:totals and
    data/enphase_daily_production.csv). 29,857 is the saved SAM hourly-load series'
    annual total, which no committed artifact carries; it lives in the
    gitignored SAM 8760 export. Their 0.2% agreement checks arithmetic consistency
    without establishing independent sensing, so the report publishes the artifact-backed one and states the
    other as corroboration.

    This pins the published figure to the token that derives it, the balance's
    three terms to their artifacts, and the stated gap to the two figures it
    is the gap between -- so re-basing either meter without rewriting the
    reconciliation fails here."""
    rt = _report_tokens()
    rendered = rt.resolve_token("ANNUAL_LOAD_KWH")

    balance = _LOAD_BALANCE_RE.search(HTML)
    assert balance, ("§1 no longer states 'Whole-home load is <b>N kWh/yr</b>' -- that "
                     "figure is what this case pins ANNUAL_LOAD_KWH to")
    assert balance.group(1) == rendered, (
        f"§1 publishes a whole-home load of {balance.group(1)} kWh/yr but "
        f"ANNUAL_LOAD_KWH renders {rendered} from data/report_data.json:totals and "
        "data/enphase_daily_production.csv -- the page and the token that derives it "
        "state different loads")
    assert f"{rendered} kWh/yr use" in HTML, (
        f"§2's production-to-use ratio bullet does not carry "
        f"{rendered}, the figure §1 and ANNUAL_LOAD_KWH agree on -- the two sections "
        "would publish two different whole-home loads")

    imp, exp = RD["totals"]["imp"], RD["totals"]["exp"]
    production = rt.resolve_token("ANNUAL_PRODUCTION_KWH")
    terms = f"({imp:,} + {production} − {exp:,})"
    assert terms in HTML, (
        f"§1 does not show the energy balance as {terms}; those three terms are what "
        "makes the published load traceable rather than asserted")

    ct = _LOAD_CT_RE.search(HTML)
    assert ct, ("§1 no longer states the consumption CT's own total and how far it sits "
                "from the energy balance -- that reconciliation is the point of "
                "publishing two derivations")
    ct_kwh = float(ct.group(1).replace(",", ""))
    balance_kwh = float(rendered.replace(",", ""))
    expected_gap = f"{abs(balance_kwh - ct_kwh) / balance_kwh * 100:.1f}"
    assert ct.group(2) == expected_gap, (
        f"§1 says the consumption CT reads {ct.group(2)}% below the energy balance, but "
        f"{ct.group(1)} against {rendered} is {expected_gap}% -- the stated agreement "
        "does not match the two figures it is between")
    return (f"§1 and §2 publish one whole-home load ({rendered} kWh/yr, the "
            f"ANNUAL_LOAD_KWH energy balance {terms}), with the consumption CT's "
            f"{ct.group(1)} kWh named as corroboration {expected_gap}% away")


def case_degradation_naive_band_contains_every_estimator_it_is_built_from():
    """issue #165: DEGRADATION_NAIVE_RANGE resolved to 1.3-1.8%/yr while §9
    published ~1.3-1.7%/yr -- and then asserted that OLS −1.77%/yr "lands
    inside" that band, which it does not.

    The band IS the span of gross_import_decomposition.json's three
    estimators, so containment is a property of the artifact, not a claim the
    prose gets to make independently. This case checks it arithmetically: both
    printed copies of the band must be the token's own endpoints, and every
    estimator the artifact carries must fall inside them, to within the half
    printed digit the endpoints are rounded to. The published −1.77 failed
    that (1.765 > 1.7 + 0.05); the artifact's own −1.76 does not."""
    gd_path = ROOT / "data" / "gross_import_decomposition.json"
    assert gd_path.exists(), f"{gd_path} is committed public data and must exist"
    deg = json.loads(gd_path.read_text())["degradation"]
    estimators = {"OLS": deg["ols_pct_per_yr"], "CAGR": deg["cagr_pct_per_yr"],
                  "Theil-Sen": deg["theil_sen_pct_per_yr"]}

    rt = _report_tokens()
    rendered = rt.resolve_token("DEGRADATION_NAIVE_RANGE")
    token_band = re.search(r"([\d.]+)–([\d.]+)%/yr", rendered)
    assert token_band, (
        f"DEGRADATION_NAIVE_RANGE renders {rendered!r}, which states no numeric band -- "
        "the estimators no longer agree on a direction, and §9's prose has to say so "
        "instead of printing a range this case can check")
    lo, hi = (float(token_band.group(1)), float(token_band.group(2)))

    for pattern in _NAIVE_BAND_RES:
        hit = pattern.search(HTML)
        assert hit, (f"§9 no longer prints the naive band in the form {pattern.pattern!r} "
                     "-- both copies of that band are what this case pins to "
                     "DEGRADATION_NAIVE_RANGE")
        assert (hit.group(1), hit.group(2)) == (token_band.group(1), token_band.group(2)), (
            f"§9 publishes a naive band of {hit.group(1)}–{hit.group(2)}%/yr but "
            f"DEGRADATION_NAIVE_RANGE renders {rendered!r} from "
            "gross_import_decomposition.json's three estimators")

    for name, value in estimators.items():
        assert lo - 0.05 <= abs(value) <= hi + 0.05, (
            f"§9 states the naive band as {lo}–{hi}%/yr and calls it the span of its "
            f"three estimators, but {name} is {value}%/yr, outside that band -- the "
            "published containment claim is arithmetically false")
        printed = f"{abs(value):.2f}%/yr"
        assert printed in HTML, (
            f"§9 no longer prints {name} as {printed}; the three estimator figures the "
            "band is built from have to be the artifact's own, not restated by hand")
    return (f"§9's naive band ({lo}–{hi}%/yr, both copies) is DEGRADATION_NAIVE_RANGE's "
            "own span, and each of "
            + ", ".join(f"{n} {v}%/yr" for n, v in estimators.items())
            + " falls inside it")


# §9's clipping sentence, the basis of GLOSSARY.md's clipping entry.
_CLIPPING_SENTENCE_RE = re.compile(
    r"sampled peak power was ([\d.]+) kW against the ([\d.]+) kW AC ceiling on the cited high-production spring day")


def case_every_on_peak_bracket_on_the_page_is_the_rates_one():
    """issue #216 follow-up: index.html stated the all-in on-peak bracket as
    "60–87¢" in three prose sites (§3, §5, §8) while the day-band, §6 and
    GLOSSARY.md said 61–87¢ -- rates.allin('W', 'on') is 60.53¢, rounded down
    by hand in prose and rounded to nearest by DAYBAND_ONPEAK_PRICE. One
    bracket, one rounding: every "N–M¢" on the page whose high end is the
    summer on-peak price must carry the winter one at the low end, both
    rounded to the nearest cent from rates.py."""
    if str(ROOT / "analysis") not in sys.path:
        sys.path.insert(0, str(ROOT / "analysis"))
    import rates as R
    lo, hi = sorted(round(R.allin(s, "on") * 100) for s in ("S", "W"))
    expected = f"{lo}–{hi}¢"
    sites = HTML.count(expected)
    assert sites == 5, (
        f"index.html carries the on-peak bracket {expected} {sites} time(s), not the 5 "
        "it publishes (the day-band, §3, §5, §6 and §8); a site was lost or added")
    # The page also spans off-peak to on-peak ("51–87¢", the imports a battery
    # displaces); those low ends are rates.py's off-peak prices, so they pass.
    allowed = {str(lo)} | {str(round(R.allin(s, "off") * 100)) for s in ("S", "W")}
    strays = sorted(set(m.group(0) for m in re.finditer(rf"\b(\d{{2}})–{hi}¢", HTML)
                        if m.group(1) not in allowed))
    assert not strays, (
        f"index.html states a bracket ending at the on-peak {hi}¢ with a low end that is "
        f"no rates.py price ({sorted(allowed)}): {strays} -- one bracket, rounded once, "
        "everywhere")
    return f"index.html states the on-peak bracket as {expected} at {sites} sites, from rates.allin"


def case_glossary_figures_match_the_artifacts_that_derive_them():
    """issues #176 AC5/AC6 and #216: GLOSSARY.md is a public, linked document
    that no artifact-agreement case covered, so it is where stale figures
    accumulated -- #140 found a retired phantom figure surviving there after
    index.html, TECHNICAL.md and the tests had all been swept, and #176 found
    a carbon ratio two generations old.

    A one-off sweep only holds until the next regeneration, so this pins the
    glossary's artifact-derived figures the way the report's own are pinned:
    each entry names the artifact path or the token that derives it, and the
    string has to be present in that entry. Four were wrong when this was
    written -- the optimality gap ($217.24 against the artifact's $217.39),
    both electrification-dividend figures ($3,230/$4,440 against $3,191/
    $4,429), and the gas total (~342 against ~343 therms).

    Issue #216 swept the whole file for every figure (a number with a unit
    or a $) and pinned each one an artifact, rates.py or a token derives.
    Two were wrong at that sweep: the on-peak bracket (60-87 cents against
    rates.allin's 61-87) and the arbitrage stored-energy cost (~8-14 cents, the
    retired pre-#189 solar-surplus basis, against the dispatch artifact's
    11.7/14.0).

    The clipping entry is the one pin with no artifact behind its peak: §9's
    "sampled peak power was 8.52 kW against the 9.45 kW AC ceiling" is
    hand prose from a one-day PVOutput 5-minute sample that no data/ file
    carries (the committed peaks file, cleaning_study_peaks_2024.csv, is a
    2024 summer window, a different statistic). So the glossary's peak is
    pinned to §9's own sentence, its ceiling to AC_CEILING_KW (and §9's
    ceiling to the same token when the archive is present), and its "about
    N% below" is computed from those two figures rather than typed.

    Figures deliberately NOT pinned, because no committed artifact carries
    them; each is cited to a public source in its own entry, or is a
    definition, and would need a generator before a test could mean anything:
      * external program constants: the Climate Credit ($40-80), the Reduce-
        Your-Use surcharge (~$1.16/kWh), the ELRP rate (~$2/kWh), the ITC
        (30%), SGIP (~$200/kWh), the SAIDI/SAIFI outage-hours band;
      * vendor and code constants: EV pack sizes (60-100 kWh), Charge Stats'
        8-12% charging loss, rated-miles 80-90%, NEC's 120% and 125% rules;
      * definitions: 1 kW for one hour is 1 kWh, a therm is ~29 kWh of heat;
        nominal 120/240 V service values are external definitions, not measured
        voltage or values derived from service_voltage.json;
      * bill facts with no artifact field: the BSC's October 2025 start.

    The token-derived pins, some of whose tokens need private/household.yaml
    (which CI does not have), are resolved up front rather than inline in the
    pins list, for three reasons: an unresolvable token drops its pin WHOLE
    (several interpolate the rendered string into the figure, so a None would
    be asserted as the literal "None" -- a wrong figure rather than an absent
    one); every pin that does NOT need the archive still runs; and the dropped
    token names go into the summary line, so a reader can see coverage shrank
    and by what."""
    rt = _report_tokens()
    if str(ROOT / "analysis") not in sys.path:
        sys.path.insert(0, str(ROOT / "analysis"))
    import household
    import rates as R
    archive, loader = household.PATH.is_file(), household.__file__
    nem3 = json.loads((ROOT / "data" / "nem3_grandfathering.json").read_text())
    pfd = json.loads((ROOT / "data" / "perfect_foresight_dispatch.json").read_text())
    dsgs = json.loads((ROOT / "data" / "dsgs_vpp_backtest.json").read_text())
    curve = json.loads((ROOT / "data" / "battery_sizing_curve.json").read_text())
    ext = json.loads((ROOT / "data" / "extended_results.json").read_text())
    cca = json.loads((ROOT / "data" / "cca_bundled_counterfactual.json").read_text())
    soil = json.loads((ROOT / "data" / "soiling_results.json").read_text())
    carbon = json.loads((ROOT / "data" / "carbon_fullyear_results.json").read_text())
    voltage = json.loads((ROOT / "data" / "service_voltage.json").read_text())["voltage"]
    leg_range = voltage["leg1_v"]["range_a_v"]
    line_range = voltage["line_v"]["range_a_v"]
    assert leg_range == voltage["leg2_v"]["range_a_v"], (
        "service_voltage.json:voltage leg1_v and leg2_v disagree on the Range A "
        "limits the glossary states as one per-leg range")
    disp = DISPATCH
    assert "published_comparison" in pfd, (
        "perfect_foresight_dispatch.json has no published_comparison: perfect_foresight_dispatch dropped the greedy comparison (see its NOTICE); run battery_dispatch_policies.py on this frame, then regenerate perfect_foresight_dispatch.py")
    gap = pfd["published_comparison"]
    div = ext["electrification_dividend"]
    nbt_cents = sorted(int(k.rstrip("c")) for k in
                       ext["nbt_2039"]["battery_marginal_under_nbt"])
    pto = re.search(r"PTO (\d{4})-\d\d-\d\d \+ (\d+) yr", ext["nbt_2039"]["nem2_expiry"])
    assert pto, ("extended_results.json:nbt_2039.nem2_expiry no longer states the PTO "
                 "date and the grandfathering term in the form 'PTO YYYY-MM-DD + N yr'")
    cents = lambda usd_per_kwh: usd_per_kwh * 100          # noqa: E731
    sop_energy = sorted(cents(R.energy(s, "sop")) for s in ("S", "W"))
    on_allin = sorted(cents(R.allin(s, "on")) for s in ("S", "W"))
    pw3 = disp["stored_kwh_cost"]["config"]
    agg = dsgs["per_aggregation_sensitivity"]
    fee = cca["pcia_and_franchise_fee"]
    year_days = re.search(r"\((\d+) days\)", carbon["coverage"]["analysis_year"])
    assert year_days, "carbon_fullyear_results.json:coverage.analysis_year states no day count"
    therms = sum(float(row["therms"]) for row in
                 csv.DictReader((ROOT / "data" / "gas_monthly_therms.csv")
                                .read_text().splitlines()))

    # BaseException, not Exception: resolve_token's fail-closed signal is
    # SystemExit, which is NOT an Exception subclass. Building these inline in
    # the pins list let that SystemExit escape the runner -- which only catches
    # AssertionError -- and end the whole run at this case, with no FAIL line
    # and no tally, taking every later case with it. Catching Exception here
    # would reproduce exactly that. A skip is pardoned only when it is the
    # archive that is missing (_missing_archive_exit, same test the heading-
    # verdict resolver uses): with the archive present every token must still
    # resolve, so a genuinely broken token fails this case instead of quietly
    # deleting its own coverage.
    resolved, skipped = {}, set()
    for token in ("CAPACITY_FACTOR", "EXPORTED_SHARE", "SOILING_RATE_RANGE",
                  "SPECIFIC_YIELD", "DEGRADATION_NAIVE_RANGE",
                  "NIGHT_FLOOR_MEDIAN", "NIGHT_FLOOR_ANNUAL_COST",
                  "PEAK_WINDOW", "CHEAP_WINDOW", "STORED_KWH_COST_SOLAR_MIDDAY",
                  "STORED_KWH_COST_GRID", "SYSTEM_SIZE_KW_DC", "AC_CEILING_KW"):
        try:
            resolved[token] = rt.resolve_token(token)
        except BaseException as e:                # noqa: BLE001 - that is the point
            assert _missing_archive_exit(e, archive, loader), (
                f"report_tokens could not resolve {token}, and NOT because this checkout "
                f"lacks the private archive (present: {archive}) -- the glossary figure "
                f"cannot be checked against a token that is itself broken: "
                f"{type(e).__name__}: {e}")
            skipped.add(token)

    # (glossary entry, figure as it must appear, what derives it)
    pins = [
        ("ANSI C84.1 Range A", f"{leg_range[0]:g}–{leg_range[1]:g} V",
         "service_voltage.json:voltage.{leg1_v,leg2_v}.range_a_v"),
        ("ANSI C84.1 Range A", f"{line_range[0]:g}–{line_range[1]:g} V",
         "service_voltage.json:voltage.line_v.range_a_v"),
        ("Grandfathering",
         f"${nem3['grandfathering_value_range_usd_per_yr']['low']:,.2f}–"
         f"${nem3['grandfathering_value_range_usd_per_yr']['high']:,.2f} per year",
         "nem3_grandfathering.json:grandfathering_value_range_usd_per_yr"),
        ("Therm", f"~{therms:,.0f} therms/yr", "data/gas_monthly_therms.csv, summed"),
        # The PUBLISHED policy against the evening-only one, named by the
        # artifact's own published_policy key (issue #240) -- the glossary
        # entry is about what the dispatch settings are worth, so it has to
        # follow whichever policy the report actually publishes.
        ("Dispatch policy",
         f"~${round(disp['pw3'][disp['published_policy']]['save'] - disp['pw3']['evening']['save']):,}/yr more",
         "battery_dispatch_policies.json: <published_policy>.save − evening.save"),
        ("DSGS",
         f"**${dsgs['per_aggregation_sensitivity']['net_usd_min']:,.0f}–"
         f"${dsgs['per_aggregation_sensitivity']['net_usd_max']:,.0f}**",
         "dsgs_vpp_backtest.json:per_aggregation_sensitivity"),
        ("DSGS", f"${dsgs['revenue']['reserve_20pct']['net_usd']:,.2f}",
         "dsgs_vpp_backtest.json:revenue.reserve_20pct.net_usd"),
        ("Knee (sizing curve)", f"lands at {curve['current_behavior']['knee']['kwh']:,.0f} kWh",
         "battery_sizing_curve.json:current_behavior.knee.kwh"),
        ("Optimality gap", f"${gap['optimality_gap_usd']:,.2f}/yr gap",
         "perfect_foresight_dispatch.json:published_comparison.optimality_gap_usd"),
        ("Optimality gap", f"({gap['optimality_gap_pct_of_published']:,.1f}% of the simulated",
         "perfect_foresight_dispatch.json:published_comparison.optimality_gap_pct_of_published"),
        ("Electrification dividend", f"about ${div['dividend_yr']:,}/yr here today",
         "extended_results.json:electrification_dividend.dividend_yr"),
        ("Electrification dividend", f"~${div['dividend_yr_post_fix']:,}/yr",
         "extended_results.json:electrification_dividend.dividend_yr_post_fix"),
        # Issue #216's sweep, artifact- and rates.py-derived.
        ("AB 205 fixed charge", f"${R.BSC * 365.25 / 12:.2f}/month",
         "rates.py:BSC × 365.25/12 (TECHNICAL.md: $24.15/mo = $0.79343/day)"),
        ("Base Services Charge", f"about ${R.BSC:.2f} per day", "rates.py:BSC"),
        ("Avoided Cost Calculator", f"{nbt_cents[0]}–{nbt_cents[-1]}¢/kWh",
         "extended_results.json:nbt_2039.battery_marginal_under_nbt, its credit keys"),
        ("NBT", f"{nbt_cents[0]}–{nbt_cents[-1]}¢/kWh",
         "extended_results.json:nbt_2039.battery_marginal_under_nbt, its credit keys"),
        ("NEM 1.0 / NEM 2.0", f"~{cents(R.NBC):.1f}¢/kWh", "rates.py:NBC"),
        ("Netted export rate", f"{sop_energy[0]:.1f}–{sop_energy[1]:.1f}¢",
         "rates.py:energy(season, 'sop'), both seasons"),
        ("Netted export rate",
         f"{cents(R.credit('S', 'sop')):.1f}¢ summer, {cents(R.credit('W', 'sop')):.1f}¢ winter",
         "rates.py:credit(season, 'sop')"),
        ("On-peak / off-peak / super-off-peak",
         f"{round(on_allin[0])}–{round(on_allin[1])}¢/kWh all-in",
         "rates.py:allin(season, 'on'), both seasons (DAYBAND_ONPEAK_PRICE)"),
        ("On-peak / off-peak / super-off-peak", f"(~{cents(R.allin('S', 'sop')):.1f}¢)",
         "rates.py:allin('S', 'sop') (DAYBAND_SOP_PRICE)"),
        ("On-peak / off-peak / super-off-peak", f"(~{round(cents(R.allin('S', 'off')))}¢ here)",
         "rates.py:allin('S', 'off') (DAYBAND_OFFPEAK_PRICE)"),
        ("Arbitrage",
         f"displacing {round(cents(R.allin('S', 'off')))}–{round(cents(R.allin('S', 'on')))}¢ "
         "grid imports", "rates.py:allin('S', 'off') and allin('S', 'on')"),
        ("Dispatch policy",
         f"(${disp['pw3'][disp['published_policy']]['save']:,} against "
         f"${disp['pw3']['evening']['save']:,},",
         "battery_dispatch_policies.json:pw3.<published_policy>.save and pw3.evening.save"),
        ("DSGS", f"~{agg['n_aggregations']} anonymized VPP aggregations",
         "dsgs_vpp_backtest.json:per_aggregation_sensitivity.n_aggregations"),
        ("DSGS", f"the {agg['n_aggregations']} individual aggregation schedules",
         "dsgs_vpp_backtest.json:per_aggregation_sensitivity.n_aggregations"),
        ("DSGS",
         f"{dsgs['measured_window']['start']}–{dsgs['events_in_window']['dates'][-1]} "
         "partial season",
         "dsgs_vpp_backtest.json:measured_window.start and events_in_window.dates[-1]"),
        ("DSGS", f"{dsgs['prestaged_sensitivity']['reserve_frac'] * 100:.0f}% reserve assumption",
         "dsgs_vpp_backtest.json:prestaged_sensitivity.reserve_frac"),
        ("Knee (sizing curve)",
         f"from {curve['energy_grid_kwh'][0]:g} to {curve['energy_grid_kwh'][-1]:g} kWh",
         "battery_sizing_curve.json:energy_grid_kwh, first and last"),
        ("Knee (sizing curve)",
         f"({curve['cost_model']['anchors'][0]['kwh']:g} kWh undershoots it, "
         f"{curve['cost_model']['anchors'][1]['kwh']:g} kWh overshoots it)",
         "battery_sizing_curve.json:cost_model.anchors[].kwh"),
        ("Knee (sizing curve)",
         f"{curve['current_behavior']['knee']['threshold_years']}-year warranty term",
         "battery_sizing_curve.json:current_behavior.knee.threshold_years"),
        ("Optimality gap",
         f"captures {gap['published_save_usd'] / gap['perfect_foresight_save_usd'] * 100:.1f}% "
         "of the theoretical maximum",
         "perfect_foresight_dispatch.json:published_comparison, greedy ÷ perfect-foresight"),
        ("Powerwall 3", f"({pw3['capacity_kwh']:g} kWh storage, {pw3['power_kw']:g} kW output",
         "battery_dispatch_policies.json:stored_kwh_cost.config"),
        ("Round-trip efficiency", f"modeled here at {pw3['round_trip'] * 100:.0f}%",
         "battery_dispatch_policies.json:stored_kwh_cost.config.round_trip"),
        ("Round-trip efficiency", f"assumes {next(row for row in json.loads((ROOT / 'data/portable_solar_storage.json').read_text())['scenarios'] if row['id'] == 'battery_power_0.8kw')['batteries'][0]['rte'] * 100:.0f}%",
         "portable_solar_storage.json:scenarios.battery_power_0.8kw.batteries[0].rte"),
        ("Grid carbon intensity",
         f"across {carbon['coverage']['days_covered']} of the analysis year's "
         f"{year_days.group(1)} days",
         "carbon_fullyear_results.json:coverage.days_covered and analysis_year"),
        ("Degradation",
         f"swung production {soil['sanity_check_2024_cleaning']['known_cleaning_gain_pct']}%",
         "soiling_results.json:sanity_check_2024_cleaning.known_cleaning_gain_pct"),
        ("Franchise fee", f"({fee['franchise_fee']['bundled']['pct']:.2f}% of a base charge)",
         "cca_bundled_counterfactual.json:pcia_and_franchise_fee.franchise_fee.bundled.pct"),
        ("Franchise fee",
         f"(${fee['franchise_fee']['bundled']['base_usd']:,.2f} → "
         f"${fee['franchise_fee']['bundled']['result_usd']:.2f} on the "
         f"{fee['franchise_fee']['bundled']['statement']} statement)",
         "cca_bundled_counterfactual.json:pcia_and_franchise_fee.franchise_fee.bundled"),
        ("Franchise fee",
         f"(${fee['franchise_fee']['cca']['base_usd']:,.2f} → "
         f"${fee['franchise_fee']['cca']['result_usd']:.2f} on the "
         f"{fee['franchise_fee']['cca']['statement']} statement)",
         "cca_bundled_counterfactual.json:pcia_and_franchise_fee.franchise_fee.cca"),
        ("PCIA", f"${fee['pcia']['bundled_pcia_usd_this_statement']:.2f} of your Electricity "
         "Generation Charge",
         "cca_bundled_counterfactual.json:pcia_and_franchise_fee.pcia"),
        ("Grandfathering", f"about {pto.group(2)} years from its {pto.group(1)} turn-on date",
         "extended_results.json:nbt_2039.nem2_expiry"),
    ]
    # The token-derived pins, each appended only when its token resolved, and
    # each built from the RESOLVED string -- so a pin whose figure interpolates
    # an unavailable token is skipped whole rather than compared against text
    # containing "None".
    for term, figure_of, token in (
        ("Capacity factor", lambda v: v, "CAPACITY_FACTOR"),
        ("Self-consumption vs export", lambda v: f"exports {v} of its production",
         "EXPORTED_SHARE"),
        # The token renders "0.45-2.4%/month"; the glossary spells the unit out.
        # Only the numeric range is pinned, so the prose stays free.
        ("Soiling", lambda v: f"{v.replace('%/month', '')}% lost per dry month",
         "SOILING_RATE_RANGE"),
        ("Specific yield", lambda v: f"{v} kWh/kW/yr", "SPECIFIC_YIELD"),
        ("Degradation", lambda v: v, "DEGRADATION_NAIVE_RANGE"),
        ("Phantom load", lambda v: f"median {v}", "NIGHT_FLOOR_MEDIAN"),
        # Issue #216's sweep, token-derived.
        ("On-peak / off-peak / super-off-peak", lambda v: f"On-peak ({v} daily)",
         "PEAK_WINDOW"),
        ("Dispatch policy", lambda v: f"just the {v} peak", "PEAK_WINDOW"),
        ("On-peak / off-peak / super-off-peak", lambda v: f"weekday {v}", "CHEAP_WINDOW"),
        # The DC nameplate and the AC ceiling, in the watts the glossary uses.
        ("DC vs AC rating", lambda v: f"(here {float(v) * 1000:,.0f} W)", "SYSTEM_SIZE_KW_DC"),
        ("DC vs AC rating", lambda v: f"(here ~{float(v) * 1000:,.0f} W)", "AC_CEILING_KW"),
    ):
        if token in resolved:
            pins.append((term, figure_of(resolved[token]), token))
    # The self-consumption entry's timing claim sits on the MIDDAY slice, not on
    # the all-hours share pinned above (issue #183): the share of the year's
    # exports leaving in the tariff's daytime super-off-peak run, read through
    # the same helper S2_VERDICT and EXPANSION_VERDICT_SHORT read, with its
    # rebuild gate. Neither input needs the private archive, so a failure here
    # is the helper or the artifact, never a missing household.yaml.
    try:
        midday_share, cheap_window = rt._midday_export_share(rt.CTX), rt._cheap_window()
    except BaseException as e:                    # noqa: BLE001 - same reason as above
        assert _missing_archive_exit(e, archive, loader), (
            f"report_tokens could not derive the midday export share the glossary's "
            f"self-consumption entry states: {type(e).__name__}: {e}")
    else:
        pins.append(("Self-consumption vs export",
                     f"{round(midday_share * 100)}% of those exports leave in the "
                     f"{cheap_window} window",
                     "report_tokens._midday_export_share "
                     "(data/report_data.json:hourly_S.exp / hourly_W.exp)"))
    # The arbitrage entry's stored-energy cost spans the two stored-kWh costs
    # §6 publishes (midday solar surplus at the low end, a grid top-up at the
    # high end), in whole cents.
    if {"STORED_KWH_COST_SOLAR_MIDDAY", "STORED_KWH_COST_GRID"} <= set(resolved):
        lo, hi = (round(float(resolved[t].rstrip("¢")))
                  for t in ("STORED_KWH_COST_SOLAR_MIDDAY", "STORED_KWH_COST_GRID"))
        pins.append(("Arbitrage", f"storing ~{lo}–{hi}¢ energy",
                     "STORED_KWH_COST_SOLAR_MIDDAY and STORED_KWH_COST_GRID"))
    # The unarchived spring peak cannot be used as evidence. Pin the hardware ceiling only.
    if "AC_CEILING_KW" in resolved:
        pins.append(("Clipping", f"{resolved['AC_CEILING_KW']} kW AC ceiling",
                     "household.yaml:solar.kw_ac via AC_CEILING_KW"))
    assert "8.52 kW" not in GLOSSARY and "8,520 W" not in HTML
    # NIGHT_FLOOR_ANNUAL_COST renders both pricings in one sentence; the
    # glossary spreads them across its own. Pin the amounts, not the wording.
    if "NIGHT_FLOOR_ANNUAL_COST" in resolved:
        for amount in re.findall(r"\$[\d,]+", resolved["NIGHT_FLOOR_ANNUAL_COST"]):
            pins.append(("Phantom load", amount, "NIGHT_FLOOR_ANNUAL_COST"))

    entries = {}
    for line in GLOSSARY.splitlines():
        if line.startswith("**"):
            entries.setdefault(line.split("**")[1], []).append(line)

    for term, figure, source in pins:
        # Prefix match: several entries carry a parenthetical or an alias after
        # the term ("Dispatch policy (evening-only / ...)"), and renaming that
        # tail is a prose choice, not a figure moving.
        matched = [head for head in entries if head.startswith(term)]
        assert matched, (
            f"GLOSSARY.md no longer has a '{term}' entry, so the figure this case pins "
            f"to {source} cannot be checked at all")
        body = "\n".join(line for head in matched for line in entries[head])
        assert figure in body, (
            f"GLOSSARY.md's '{term}' entry does not carry {figure!r}, the value {source} "
            "derives -- the glossary and the artifact state different figures for the "
            "same quantity")
    note = (f"{len(skipped)} unresolvable without the private archive ({sorted(skipped)})"
            if skipped else "all resolved")
    return (f"{len(pins)} figures across {len(set(t for t, _, _ in pins))} GLOSSARY.md "
            f"entries match the artifacts and tokens that derive them ({note})")


# ---------------------------------------------------------------------------
# Issue #201: report-template.html's FIXED prose -- the live lines outside any
# {{TOKEN}} slot or <!-- TODO --> block -- is what a regeneration emits
# verbatim, so every substantial fixed-prose line in a template section must
# appear in the SAME section of index.html. Three divergences (#182, #196,
# #201) were each found by hand while proving byte-identity for something
# else; nothing compared the two files' fixed prose until this case.
#
# The check is ONE-directional: index.html legitimately carries more than the
# template (LLM-filled blocks, index-only paragraphs), so no index line is
# ever required to appear in the template. Comments never count as fixed
# prose: on the template side each <!-- ... --> becomes a wildcard hole (TODO
# blocks render as generated prose), on the index side they are dropped.
# {{TOKEN}} slots become non-greedy wildcards, which is what lets the same
# pattern also catch a token replaced by a WRONG literal: the fixed text
# around the hole still has to match, and a hand-edited
# <code>analysis/wrong.py</code> where index.html says
# <code>analysis/behavior_rebuild.py</code> is fixed text, not a hole.
#
# Only lines with at least _FIXED_PROSE_MIN_CHARS of real fixed content
# (tags, tokens and comment holes stripped) are checked -- below that the
# line is structural markup shared by construction. 30 was tuned on the fixed
# repo: 72 template lines qualify across 16 sections, and every known
# divergence line clears it comfortably. <script>/<style> bodies and the
# header/meta/day-band region ahead of the first <h2> are out of scope.
# ---------------------------------------------------------------------------
_FIXED_PROSE_MIN_CHARS = 30
_FIXED_PROSE_HOLE_SPLIT_RE = re.compile(r"\s*(?:\{\{[A-Z0-9_]+\}\}|\x00)\s*")
_FIXED_PROSE_TOKEN_RE = re.compile(r"\{\{[A-Z0-9_]+\}\}")
_FIXED_PROSE_TAG_RE = re.compile(r"<[^>]*>")
_FIXED_PROSE_SCRIPT_STYLE_RE = re.compile(r"<(script|style)\b.*?</\1>", re.S | re.I)
_FIXED_PROSE_COMMENT_RE = re.compile(r"<!--.*?-->", re.S)

# KNOWN drift, pinned line by line (issue #201). Each entry names one template
# line -- (section id, a substring unique among that section's checked lines)
# -- whose fixed prose does NOT appear in index.html today, and maps it to
# (digest, reason): the first 12 hex chars of sha256 over the NORMALIZED
# template line exactly as _template_fixed_prose_drift reports it (whitespace
# collapsed, comments already a \x00 hole -- _fixed_prose_line_digest), plus
# the reason the line was not resolved in #201's sweep: resolving it needs a
# new token, a new TODO block, or an index.html edit, all outside that fix's
# scope. The case fails the moment an entry HEALS (delete the entry), stops
# matching any checked template line (the line changed -- re-decide it), OR
# the line drifts FURTHER while keeping its substring (the digest no longer
# matches -- re-decide the entry), so this list can only shrink truthfully.
# NEW drift is never allowed in by this list, and neither is a new edit to a
# line it already covers.
_FIXED_PROSE_DRIFT_ALLOWED = {
    ("s2", "kW DC nameplate"): ("702b1ea21f42",
        "index adds module arithmetic and mount/orientation facts no token renders"),
    ("s2", "<b>In service since:</b>"): ("848ed58632f5",
        "index words the NEM grandfathering span (~20 years) with no token for it"),
    ("s2", "<b>Production:</b>"): ("b2b724534b3c",
        "index names the concrete sources (CT meter; PVOutput) the template keeps "
        "monitoring-agnostic per CLAUDE.md section 7"),
    ("s2", "<b>Where it goes:</b>"): ("112f5f2640fc",
        "both state production as a share of annual use; index adds the §1 energy-"
        "balance link, MWh splits, and share-of-production parentheticals without tokens"),
    ("s6", "Price-aware (all non-super-off-peak imports)"): ("c0c52fc7d519",
        "index's expansion cell adds cycles/day; no token for pw3x cycles exists"),
    ("s9", "Inverter clipping"): ("f861755778ff",
        "index's heading states the sampled-curve evidence and annual-loss limit"),
    ("s10", "detailed electric statements"): ("bb65e768a905",
        "both distinguish the annual baseline from longer comparisons; index adds "
        "the baseline date range without a token"),
    ("s10", "Generation billed at"): ("6d1752357deb",
        "index names the CCA (CEA) in fixed prose the template keeps provider-neutral"),
    ("s10", "Model vs. actual"): ("67147baaddde",
        "index's note lead is a decomposition claim (six measured terms plus a "
        "residual) that only the filled TODO can truthfully state"),
    ("s11", "The install invoice shows"): ("991dd0650f04",
        "both use the recent load/value profile and approximate index; index appends "
        "the blended-$/kWh derivation and CA State Auditor figures without tokens"),
    ("s13", "Annual rate escalation</th>"): ("be0c211b8e51",
        "index prefixes the utility name (SDG&E) the template keeps neutral"),
    ("s13", "Level escalation vs spread escalation"): ("1efba0ec105a",
        "index's heading text is the household's verdict, which no token renders; "
        "the pill agrees (estimated, with SPREAD_WINTER_EVIDENCE's count of distinct "
        "winter spread levels) and is pinned in "
        "case_review_323_claim_classes_follow_their_artifacts"),
    ("s14", "<b>Confidence labels:</b>"): ("83b30f3ba73a",
        "index uses shorter evidence definitions and links §10 for the unresolved "
        "bill gap; template names the bill section and retains the label pills"),
    ("s14", "not advice from any utility"): ("edec746468c0",
        "index names vendors (SDG&E, CEA, Enphase, Tesla) the template keeps generic"),
}


def _fixed_prose_line_digest(line):
    """The 12-hex-char pin an allowance carries for its covered line: sha256
    over the line EXACTLY as _template_fixed_prose_drift reports it -- already
    whitespace-collapsed by _fixed_prose_lines, comments already \\x00 holes.
    One normalization, the checker's own; nothing here re-normalizes."""
    return hashlib.sha256(line.encode()).hexdigest()[:12]


def _fixed_prose_sections(doc, comment_replacement):
    """{section id: that section's text} with <script>/<style> bodies removed
    and every HTML comment replaced (template: a \\x00 hole; index: a space).
    Comments go first through re.S so a multi-line TODO block collapses onto
    one line and its surrounding markup stays a single checkable line."""
    doc = _FIXED_PROSE_SCRIPT_STYLE_RE.sub("", doc)
    doc = _FIXED_PROSE_COMMENT_RE.sub(comment_replacement, doc)
    hits = list(_SECTION_H2_RE_OPEN.finditer(doc))
    out = {}
    for i, m in enumerate(hits):
        end = hits[i + 1].start() if i + 1 < len(hits) else len(doc)
        out[m.group(1)] = doc[m.start():end]
    return out


_SECTION_H2_RE_OPEN = re.compile(r'<h2 id="([^"]+)"')


def _fixed_prose_lines(section_text):
    return [re.sub(r"\s+", " ", ln).strip() for ln in section_text.splitlines()
            if ln.strip()]


def _fixed_prose_content(line):
    """The line's checkable fixed prose: comment holes, {{TOKEN}} slots, then
    tags removed. What is left is text a regeneration must carry verbatim."""
    return _FIXED_PROSE_TAG_RE.sub(
        "", _FIXED_PROSE_TOKEN_RE.sub("", line.replace("\x00", ""))).strip()


def _fixed_prose_pattern(line):
    """Regex a template line must fullmatch against some same-section index
    line: every hole ({{TOKEN}} or comment) becomes a non-greedy wildcard
    absorbing its neighboring spaces, every fixed fragment is escaped."""
    parts = _FIXED_PROSE_HOLE_SPLIT_RE.split(line)
    return re.compile(".*?".join(re.escape(p) for p in parts), re.S)


def _template_fixed_prose_drift(template_doc, index_doc):
    """(checked line count, [(section id, collapsed template line), ...]) --
    every checked template fixed-prose line that appears in NO line of the
    same index.html section. Pure function of the two documents so the guard
    case below can feed it mutated copies."""
    tmpl = _fixed_prose_sections(template_doc, "\x00")
    idx = _fixed_prose_sections(index_doc, " ")
    checked, drifted = 0, []
    for sid, ttext in tmpl.items():
        ilines = _fixed_prose_lines(idx.get(sid, ""))
        for line in _fixed_prose_lines(ttext):
            if len(_fixed_prose_content(line)) < _FIXED_PROSE_MIN_CHARS:
                continue
            checked += 1
            pat = _fixed_prose_pattern(line)
            if not any(pat.fullmatch(il) for il in ilines):
                drifted.append((sid, line))
    return checked, drifted


# THE ONE-PROSE-ELEMENT-PER-SOURCE-LINE CONVENTION, enforced (round-3 review).
# _template_fixed_prose_drift reads the template LINE BY LINE and skips any
# line under _FIXED_PROSE_MIN_CHARS of fixed content, so a prose element
# re-wrapped across short source lines becomes invisible to the whole gate: a
# duplicate of a covered paragraph split into 5-22-char lines passed with 72
# checked / 24 used. The line-by-line reading is only sound while the template
# keeps one prose element per source line, so that assumption is asserted
# structurally: a checked-prose element type OPENED on a source line without
# its matching closing tag on the same line fails, naming section, tag, line.
#
# THE TAG SET IS DERIVED FROM THE TEMPLATE AS IT IS, not aspirational. The 72
# checked lines open with b/div/h2/h3/li/p/span/thead/tr (plus one no-tag
# continuation of the exempted s14 paragraph below). Of those, div is also a
# structural container that legitimately spans lines (grid2/grid3/cards/pkg/
# rec wrappers), so divs are held to one-per-line only when a class token
# carries checked prose: card/note (checked lines open with them) and lbl/big
# (the prose cells nested inside card lines). <summary> spans lines by design
# (h2 + teaser inside) and no checked line opens with it, so it is NOT in the
# set -- its teaser prose rides in <span class="teaser">, and span IS held.
_FIXED_PROSE_ONE_LINE_TAGS = ("b", "h2", "h3", "li", "p", "span", "thead", "tr")
_FIXED_PROSE_ONE_LINE_DIV_CLASSES = frozenset({"card", "note", "lbl", "big"})

# The ONE deliberate multi-line prose element in today's template: the s14
# provenance paragraph (REPORT-REQUIREMENTS.md section 11) opens here and closes two source
# lines later. Its continuation lines each carry enough fixed prose to be
# checked individually, so nothing in it escapes the gate; anything else
# spanning lines must be listed here deliberately or fail.
_FIXED_PROSE_MULTILINE_ALLOWED = {
    # Empty since issue #255: the provenance paragraph's five <br> lines are
    # now five one-line <p class="small"> elements, checked like any other.
}


def _template_prose_multiline_violations(template_doc):
    """[(sid, tag, line)] for every checked-prose element type opened on a
    template source line without its closing tag on that line -- read through
    the same comment/script/style preprocessing the drift checker applies
    (_fixed_prose_sections/_fixed_prose_lines), so both see identical lines."""
    out = []
    for sid, ttext in _fixed_prose_sections(template_doc, "\x00").items():
        for line in _fixed_prose_lines(ttext):
            for tag in _FIXED_PROSE_ONE_LINE_TAGS:
                if (len(re.findall(rf"<{tag}(?=[\s>])", line))
                        > line.count(f"</{tag}>")):
                    out.append((sid, tag, line))
            div_opens = re.findall(r"<div\b([^>]*)>", line)
            if div_opens and len(div_opens) != line.count("</div>"):
                for attrs in div_opens:
                    m = re.search(r'class="([^"]*)"', attrs)
                    if m and (_FIXED_PROSE_ONE_LINE_DIV_CLASSES
                              & set(m.group(1).split())):
                        out.append((sid, "div", line))
                        break
    return out


def _fixed_prose_gate(template_doc, index_doc):
    """The WHOLE public gate as one reusable check: the one-element-per-line
    structural assumption first, then drift detection, the allowance routing
    (substring match AND digest pin, exactly one line each), the staleness
    sweeps. Returns the pass summary or raises AssertionError with the same
    messages the real case shows -- so the guard case below can prove, on a
    mutated template, that THIS logic (not a lookalike) rejects each shape."""
    unexempt, used_exemptions = [], set()
    for sid, tag, line in _template_prose_multiline_violations(template_doc):
        keys = [k for k in _FIXED_PROSE_MULTILINE_ALLOWED
                if k[0] == sid and k[1] in line]
        if keys:
            used_exemptions.update(keys)
        else:
            unexempt.append((sid, tag, line))
    assert not unexempt, (
        "template prose element OPENS on one source line without CLOSING on "
        "it -- the fixed-prose checker reads the template line by line and "
        f"skips lines under {_FIXED_PROSE_MIN_CHARS} fixed chars, so prose "
        "wrapped across short source lines silently leaves the gate's "
        "coverage entirely; keep one prose element per source line (or list "
        "a deliberate multi-line element in _FIXED_PROSE_MULTILINE_ALLOWED "
        "with its reason):\n" + "\n".join(
            f"  section {sid}: <{tag}> left open on: {line}"
            for sid, tag, line in unexempt))
    stale_ex = sorted(k for k in _FIXED_PROSE_MULTILINE_ALLOWED
                      if k not in used_exemptions)
    assert not stale_ex, (
        f"_FIXED_PROSE_MULTILINE_ALLOWED entries matching no open-without-"
        f"close template line: {stale_ex} -- the element was rejoined onto "
        "one line or edited away; delete or re-decide the exemption")

    checked, drifted = _template_fixed_prose_drift(template_doc, index_doc)
    assert checked >= 50, (
        f"only {checked} template fixed-prose lines qualified for checking -- the "
        "parser or the threshold probably broke (72 qualified when this was written)")

    # Route each drifted line through the allowance; an allowed line is known
    # drift, an unmatched one is NEW drift and fails with its own text.
    def _allowance_for(sid, line):
        keys = [k for k in _FIXED_PROSE_DRIFT_ALLOWED
                if k[0] == sid and k[1] in line]
        assert len(keys) <= 1, (
            f"ambiguous _FIXED_PROSE_DRIFT_ALLOWED entries for one section-{sid} "
            f"line: {keys} -- make each substring unique")
        return keys[0] if keys else None

    matched = {}
    new_drift = []
    drifted_further = []
    for sid, line in drifted:
        key = _allowance_for(sid, line)
        if key is None:
            new_drift.append((sid, line))
            continue
        pinned, _reason = _FIXED_PROSE_DRIFT_ALLOWED[key]
        if _fixed_prose_line_digest(line) != pinned:
            drifted_further.append((sid, line, key, pinned))
        else:
            matched.setdefault(key, []).append((sid, line))
    used = set(matched)
    # An allowance blesses EXACTLY ONE line. A second drifted line carrying
    # the same substring and digest -- a duplicate of the covered line -- is
    # NEW drift, not something the old allowance ever decided; without this
    # count a copy of a covered line rode in on the entry silently.
    multi = {k: v for k, v in matched.items() if len(v) > 1}
    assert not multi, (
        "one _FIXED_PROSE_DRIFT_ALLOWED entry matched MORE THAN ONE drifted "
        "line -- an allowance blesses exactly one line, so the extra copies "
        "are NEW drift (a duplicated template line) the entry cannot cover:\n"
        + "\n".join(
            f"  entry {k} matched {len(v)} lines:\n" + "\n".join(
                f"    section {sid}: {line}" for sid, line in v)
            for k, v in sorted(multi.items())))
    # An entry blesses ONE exact line, pinned by digest -- never future edits
    # that keep its substring. A covered line whose digest moved is NEW drift.
    assert not drifted_further, (
        "an ALLOWLISTED line drifted FURTHER: each line below still carries its "
        "_FIXED_PROSE_DRIFT_ALLOWED substring, but its content no longer matches "
        "the digest pinned when the allowance was decided, so the old reason no "
        "longer covers it -- re-decide the entry (and re-pin its digest via "
        "_fixed_prose_line_digest) rather than letting the allowance bless a new "
        "edit:\n" + "\n".join(
            f"  section {sid} (entry {key}, pinned {pinned}, line now "
            f"{_fixed_prose_line_digest(line)}): {line}"
            for sid, line, key, pinned in drifted_further))
    assert not new_drift, (
        "template fixed prose that appears nowhere in the same section of "
        "index.html -- the template is what a regeneration emits, so the published "
        "page cannot be reproduced from it (adopt the published wording, tokens "
        "preserved, per issue #201):\n" + "\n".join(
            f"  section {sid}: {line}" for sid, line in new_drift))

    stale = sorted(k for k in _FIXED_PROSE_DRIFT_ALLOWED if k not in used)
    # A stale entry is one of two lies: the line now MATCHES index.html
    # (healed -- delete the entry) or no checked template line carries the
    # substring any more (the line changed -- re-decide it). Either way the
    # allowance no longer describes real drift and must go.
    assert not stale, (
        f"_FIXED_PROSE_DRIFT_ALLOWED entries matching no drifted line: {stale} -- "
        "each names known drift; if the line healed or was edited, delete or "
        "re-decide the entry (the list only shrinks truthfully)")

    return (f"all {checked} substantial template fixed-prose lines appear in the "
            f"same section of index.html ({len(used)} known-drift lines allowed by "
            f"_FIXED_PROSE_DRIFT_ALLOWED, {len(_FIXED_PROSE_DRIFT_ALLOWED)} listed)")


def case_template_fixed_prose_lines_all_appear_in_the_published_page():
    return _fixed_prose_gate(TEMPLATE_HTML, HTML)


# ---------------------------------------------------------------------------
# ISSUE #199: THE TOU PALETTE'S RANKING-SCALE REUSE IS A NAMED, CLOSED LIST.
#
# REPORT-REQUIREMENTS.md section 10 sanctions the TOU tokens (--sop/--offpeak/--onpeak)
# doing double duty as a good/neutral/bad ranking scale, and names the exact
# selectors that use them that way. Naming a closed list is only worth
# anything if nothing can drift off it silently, so this pins the list both
# directions: every ranking-tinted selector in report-template.html must be
# named in REPORT-REQUIREMENTS.md, and every selector it names must still exist in
# report-template.html. A new ranking-tinted component (or a retired one) now
# has to update the rule in the same change instead of leaving the list stale.
_REQUIREMENTS_RANKING_BLOCK_RE = re.compile(
    r"Sanctioned second use.*?(?=\n- Signature element:)", re.S)


def _requirements_ranking_selectors():
    m = _REQUIREMENTS_RANKING_BLOCK_RE.search(REPORT_REQUIREMENTS_MD)
    assert m, (
        "REPORT-REQUIREMENTS.md section 10 no longer has the 'Sanctioned second use -- "
        "ranking scale' bullet issue #199 added (or its wording changed "
        "enough that this pin's anchor regex no longer finds it) -- "
        "re-anchor this pin, don't delete it")
    block = m.group(0)
    selectors = {tok.strip() for raw in re.findall(r"`([^`]+)`", block)
                 for tok in re.split(r"[,/]", raw)
                 if tok.strip().startswith(("tr.", ".pill."))}
    assert selectors, (
        "REPORT-REQUIREMENTS.md section 10's ranking-scale bullet named no tr./.pill. "
        "selectors -- the backtick list format changed; update this pin's "
        "parser to match")
    return selectors


_TR_RANKING_RULE_RE = re.compile(
    r"([.\w,\s-]+?)\s*td\{background:color-mix\(in srgb,var\(--(?:sop|offpeak|onpeak)\)")
_PILL_RANKING_RULE_RE = re.compile(
    r"(\.pill\.\w+)\{color:var\(--(?:sop|offpeak|onpeak)\)")


def _template_ranking_selectors():
    selectors = set()
    for sel_list in _TR_RANKING_RULE_RE.findall(TEMPLATE_HTML):
        for sel in sel_list.split(","):
            sel = sel.strip().split()[0] if sel.strip() else ""
            if sel:
                selectors.add(sel)
    selectors.update(_PILL_RANKING_RULE_RE.findall(TEMPLATE_HTML))
    assert selectors, (
        "report-template.html's tr.win/tr.tie/tr.trails/.pill ranking rules "
        "were not found by this pin's regex -- the CSS shape changed; "
        "update the pin, don't just widen it")
    return selectors


def case_ranking_scale_selectors_match_report_requirements():
    required_selectors = _requirements_ranking_selectors()
    template_selectors = _template_ranking_selectors()
    missing_from_requirements = template_selectors - required_selectors
    missing_from_template = required_selectors - template_selectors
    assert not missing_from_requirements, (
        f"report-template.html tints {sorted(missing_from_requirements)} with a "
        "ranking color (--sop/--offpeak/--onpeak reused as good/neutral/bad) "
        "but REPORT-REQUIREMENTS.md section 10's sanctioned list does not name them -- "
        "add the new component to the rule (issue #199)")
    assert not missing_from_template, (
        f"REPORT-REQUIREMENTS.md section 10 names {sorted(missing_from_template)} as "
        "ranking-scale selectors but report-template.html no longer has "
        "them -- update the rule to match the retired markup")
    return (f"{len(required_selectors)} ranking-scale selectors agree between "
            "REPORT-REQUIREMENTS.md section 10 and report-template.html")


# The section-7 one-pipeline sentence, read OUT of the template instead of
# typed into the mutation table below.
#
# The sentence names the free fix that runs before the battery, and issue #147
# made that name a token ({{FREE_FIX_SHORT_NAME}}: "EV" here, "house-load" for
# a household with no EV), because the literal "EV" asserted a vehicle the
# household may not own. A mutation anchored on the literal sentence therefore
# stopped matching the moment the template was tokenized -- and the mutation's
# uniqueness assert would have reported that as "re-anchor it", which is what
# this pattern does once and for all: the fix's NAME is a wildcard, the rest of
# the sentence -- the claim the guard is about -- is matched exactly. A rename
# of the token, or a second household name for the fix, keeps the anchor; an
# edit to the pipeline claim itself still breaks it loudly, which is correct,
# because the mutation below exists to prove that exact claim is guarded.
_S7_PIPELINE_SENTENCE_RE = re.compile(
    r"It applies the \{\{[A-Z0-9_]+\}\} shift before the battery and prices the whole year once\. "
    r"This sequence accounts for overlap between their savings\.")


def _s7_pipeline_sentence():
    """The live s7 one-pipeline sentence, exactly as the template spells it.
    Asserts it appears EXACTLY once, so the mutation built on it still edits
    one known line rather than silently zero or several."""
    hits = _S7_PIPELINE_SENTENCE_RE.findall(TEMPLATE_HTML)
    assert len(hits) == 1, (
        "the section-7 one-pipeline sentence no longer appears exactly once in "
        f"report-template.html ({len(hits)} matches for "
        f"{_S7_PIPELINE_SENTENCE_RE.pattern!r}) -- the fixed-prose guard's "
        "mutation is anchored on it; re-anchor the mutation, do not delete it")
    return hits[0]


# ---------------------------------------------------------------------------
# ISSUE #147: LIVE TEMPLATE MARKUP MAY NOT NAME A FREE FIX THIS HOUSEHOLD
# DOES NOT HAVE.
#
# Seven tokens were taught to render truthfully for a household whose intake
# says household.has_ev is false, and the page stayed false anyway, because the
# FIXED MARKUP around those tokens went on asserting an EV in its own voice: a
# <h3> reading "success metrics for the EV fix", a section-7 paragraph reading
# "EV shift first, then battery". A token cannot correct a sentence it does not
# appear in, so the property worth guarding is not the wording of any one
# sentence -- it is that live markup never spells a household-specific EV fact
# at all. Every such fact belongs to a token (resolved from the artifacts) or
# to a TODO block (written from the artifacts); neither is fixed markup.
#
# TWO HALVES, and they catch different defects:
#   (1) a VOCABULARY sweep over all live markup -- fixed prose may not contain
#       an EV-asserting word anywhere, so a new sentence added tomorrow is
#       covered without anyone adding a case for it;
#   (2) a SEMANTIC check on the one-pipeline claim -- the fix it names must be
#       token-owned AND the token's value must agree with what the committed
#       artifacts say the free fix moves. Half (1) alone would pass a template
#       that hard-codes "house-load shift first" over a household WITH an EV,
#       which is the same lie pointing the other way.
#
# WHAT IS DELIBERATELY NOT IN THE VOCABULARY: "charge", "recharge", "charge
# cap". Those are battery words in this report ("solar recharge", "continuous
# charge caps") and banning them would fire on prose that asserts nothing about
# a vehicle. "charger" and "plug-in" ARE banned -- in this report they name EV
# hardware and nothing else, so a live mention of either is the same claim as
# "EV" itself.
_EV_ASSERTING_LITERALS = (
    (re.compile(r"\bEVs?\b"), 'the abbreviation "EV"'),
    (re.compile(r"electric vehicles?", re.I), 'the phrase "electric vehicle"'),
    (re.compile(r"\bchargers?\b", re.I), 'EV hardware ("charger")'),
    (re.compile(r"\bplug-ins?\b", re.I), 'an EV habit ("plug-in")'),
)

# The one-pipeline claim with the FIX NAME left open, so the check reads what
# the template actually put there instead of assuming a token is there.
_S7_PIPELINE_FIX_RE = re.compile(
    r"It applies the ([^.]*?) shift before the battery")

_TOKEN_REF_ONLY_RE = re.compile(r"^\{\{([A-Z0-9_]+)\}\}$")


def _blank_keeping_lines(m):
    """Replacement that deletes a span but keeps the file's line numbering, so
    a violation can be reported at the line a maintainer will open."""
    return "\n" * m.group(0).count("\n")


def _live_template_markup():
    """report-template.html as the PUBLISHED page carries it: <script>/<style>
    bodies dropped, HTML comments (every TODO block) dropped, and {{TOKEN}}
    references dropped -- a token's NAME is a reference to a value, never a
    claim the markup makes, so {{EV_FIX_SAVINGS_100}} must not read as one.
    Line numbers are preserved."""
    doc = _FIXED_PROSE_SCRIPT_STYLE_RE.sub(_blank_keeping_lines, TEMPLATE_HTML)
    doc = _FIXED_PROSE_COMMENT_RE.sub(_blank_keeping_lines, doc)
    return _FIXED_PROSE_TOKEN_RE.sub("", doc)


def _free_fix_moves_ev():
    """Whether the committed artifacts say the free behavior fix moves EV
    charging at all -- recomputed here from the two artifacts rather than by
    calling report_tokens, so a bug in that module's naming branch fails this
    case too instead of being confirmed by it.

    behavior_rebuild.py's scenario ladder: a and b shift EV sessions; c and d
    shift flexible house load, and carry the EV shift as well wherever an EV
    exists. Which rung the LOW package IS comes from the generator's own
    statement of it (packages.LOW.free_fix_scenario), never re-derived; whether
    an EV exists comes from the detector block, which behavior_rebuild.py
    replaces with a {"not_applicable": true} stub for a household whose intake
    says it has none."""
    pk = json.loads((ROOT / "data" / "package_results.json").read_text())
    scenario = pk["packages"]["LOW"].get("free_fix_scenario")
    assert scenario in ("a", "b", "c", "d"), (
        "data/package_results.json:packages.LOW.free_fix_scenario is "
        f"{scenario!r}, which is not one of behavior_rebuild.py's four shift "
        "scenarios -- nothing here can say what the free fix moves")
    has_ev = BEHAVIOR["detection"].get("not_applicable") is not True
    return scenario, (True if scenario in ("a", "b") else has_ev)


def _live_markup_ev_assertions(doc):
    """[(line number, label, line)] for every EV-asserting literal in live
    markup. A pure function of the document so the guard case below can feed it
    a mutated copy."""
    out = []
    for n, line in enumerate(doc.splitlines(), 1):
        for rx, label in _EV_ASSERTING_LITERALS:
            if rx.search(line):
                out.append((n, label, line.strip()))
    return out


def case_live_template_markup_never_names_a_free_fix_the_household_lacks():
    """No fixed markup in report-template.html asserts an EV, and the
    section-7 one-pipeline sentence names the same free fix the committed
    artifacts do (issue #147)."""
    doc = _live_template_markup()
    assertions = _live_markup_ev_assertions(doc)
    assert not assertions, (
        "live report-template.html markup asserts an EV in its own voice -- a "
        "household whose intake says household.has_ev is false gets a page that "
        "is false no matter how its tokens render. Move the fact into a token "
        "(resolved from the artifacts) or into a TODO block:\n"
        + "\n".join(f"  line {n}: {label} in: {line[:160]}"
                    for n, label, line in assertions))

    # (2) The one-pipeline claim: token-owned, and the token agrees with the
    # artifacts about what the free fix actually moves.
    named = _S7_PIPELINE_FIX_RE.findall(doc)
    assert len(named) == 1, (
        "the section-7 one-pipeline sentence ('... integrated pipeline (X shift "
        f"first, then battery ...') appears {len(named)} times in live template "
        "markup, expected exactly once -- CLAUDE.md section 9's one-pipeline "
        "claim is stated there and this case checks WHICH fix it names")
    # {{TOKEN}} references were stripped from `doc`, so a token-owned name
    # leaves an empty slot here; anything else is fixed markup naming the fix.
    assert named[0] == "", (
        f"the section-7 one-pipeline sentence names its free fix as {named[0]!r}, "
        "which is fixed markup, not a token -- whichever household the artifacts "
        "describe, a literal there is a claim the template makes on its own. Use "
        "the token the Monday appendix's success-metrics heading already uses")
    m = _S7_PIPELINE_FIX_RE.search(
        _FIXED_PROSE_COMMENT_RE.sub(_blank_keeping_lines, TEMPLATE_HTML))
    token_ref = _TOKEN_REF_ONLY_RE.match(m.group(1).strip())
    assert token_ref, (
        "the section-7 one-pipeline sentence's free-fix slot is not a single "
        f"{{{{TOKEN}}}} reference: {m.group(1)!r}")
    token = token_ref.group(1)

    import report_tokens as rt
    assert token in rt.TOKENS, (
        f"the section-7 one-pipeline sentence names its free fix with "
        f"{{{{{token}}}}}, which report_tokens.py does not declare")
    rendered = rt.resolve_token(token, rt.TOKENS[token])
    scenario, moves_ev = _free_fix_moves_ev()
    says_ev = bool(re.search(r"\bEV\b", str(rendered)))
    assert says_ev == moves_ev, (
        f"section 7 says the integrated pipeline runs the {rendered!r} shift "
        f"first, but the artifacts say the free fix "
        f"{'does' if moves_ev else 'does NOT'} move EV charging "
        f"(data/package_results.json:packages.LOW.free_fix_scenario = "
        f"{scenario!r}; data/behavior_rebuild.json:detection is "
        f"{'a not-applicable stub' if BEHAVIOR['detection'].get('not_applicable') is True else 'a real detector run'})")
    return (f"live template markup asserts no EV ({len(doc.splitlines())} lines "
            f"swept for {len(_EV_ASSERTING_LITERALS)} EV-asserting literals) and "
            f"section 7's one-pipeline sentence names the free fix through "
            f"{{{{{token}}}}} = {rendered!r}, which agrees with scenario "
            f"{scenario!r}")


def case_the_free_fix_naming_guard_rejects_the_claims_it_exists_to_catch():
    """The guard above, fed the two defect shapes issue #147 is about, in
    memory: (1) the EV literal put back into live markup, (2) the fix named by
    fixed markup rather than a token. A guard trusted on plausibility has
    already shipped a silent no-op in this file (tests-must-fail memory)."""
    clean = _live_template_markup()
    assert not _live_markup_ev_assertions(clean), (
        "positive control: the unmutated template must be clean before this "
        "case can prove the guard catches anything")

    # (1) the literal EV assertion, in the exact site issue #147 found.
    ev_literal = clean.replace(
        "It applies the  shift before the battery",
        "It applies the EV shift before the battery")
    assert ev_literal != clean, "mutation 1 was a no-op -- re-anchor it"
    caught = _live_markup_ev_assertions(ev_literal)
    assert caught and any('the abbreviation "EV"' == label for _n, label, _l in caught), (
        "the vocabulary sweep did NOT catch a live 'EV shift first' in section 7")

    # (1b) the same defect worded differently, to prove the sweep is a
    # vocabulary check and not a second pin on one sentence.
    charger = clean.replace(
        "Record the criteria before the schedule change",
        "Reprogram the charger, then record the criteria before the schedule change")
    assert charger != clean, "mutation 1b was a no-op -- re-anchor it"
    caught_b = _live_markup_ev_assertions(charger)
    assert caught_b and any('charger' in label for _n, label, _l in caught_b), (
        "the vocabulary sweep did NOT catch live markup naming an EV charger")

    # (2) the fix named by fixed markup instead of a token -- worded so the
    # vocabulary sweep CANNOT see it, which is why half (2) exists.
    literal_fix = clean.replace(
        "It applies the  shift before the battery",
        "It applies the house-load shift before the battery")
    assert literal_fix != clean, "mutation 2 was a no-op -- re-anchor it"
    assert not _live_markup_ev_assertions(literal_fix), (
        "mutation 2 must be invisible to the vocabulary sweep, or it does not "
        "prove the semantic half catches anything")
    named = _S7_PIPELINE_FIX_RE.findall(literal_fix)
    assert named == ["house-load"], (
        "the semantic half did NOT see a fixed-markup free-fix name in the "
        f"section-7 one-pipeline sentence: {named!r}")
    return ("the free-fix naming guard catches an EV literal, an EV-charger "
            "literal, and a fixed-markup fix name the vocabulary sweep cannot see")


def case_the_fixed_prose_guard_rejects_the_drift_it_exists_to_catch():
    """The three defect shapes issue #201 names, plus a fourth (an edit to an
    ALLOWLISTED line that keeps the entry's substring), reintroduced one at a
    time into an in-memory copy of the template, must each be caught and NAMED
    (section id + the offending line) -- a guard trusted on plausibility
    alone has already shipped silent no-ops here (tests-must-fail memory)."""
    baseline_checked, baseline_drift = _template_fixed_prose_drift(TEMPLATE_HTML, HTML)
    mutations = [
        ("s7 overlap-deduction wording resurrected",
         _s7_pipeline_sentence(),
         "behavior/battery interaction is modeled so nothing is double-counted "
         "(overlap: {{OVERLAP_DEDUCTION}}/yr).",
         "s7", "double-counted"),
        ("s0 rebilling dropped from the model description",
         "The model moves energy between intervals and re-bills the result",
         "The model moves energy between intervals and estimates savings",
         "s0", "estimates savings"),
        ("s7 script token replaced by a wrong literal",
         "The NEM model retains its stated limits (<code>{{BEHAVIOR_MODEL_SCRIPT}}</code>)",
         "The NEM model retains its stated limits (<code>analysis/wrong.py</code>)",
         "s7", "analysis/wrong.py"),
    ]
    for name, old, new, want_sid, want_frag in mutations:
        assert TEMPLATE_HTML.count(old) == 1, (
            f"mutation {name!r} no longer has a unique anchor in the template "
            f"({TEMPLATE_HTML.count(old)} occurrences of {old!r}) -- re-anchor it")
        mutated = TEMPLATE_HTML.replace(old, new)
        assert mutated != TEMPLATE_HTML, f"mutation {name!r} was a no-op"
        checked, drifted = _template_fixed_prose_drift(mutated, HTML)
        introduced = [d for d in drifted if d not in baseline_drift]
        assert introduced, (
            f"the guard did NOT catch mutation {name!r}: no new drifted line "
            f"beyond the {len(baseline_drift)} baseline entries")
        assert all(sid == want_sid for sid, _ in introduced) and any(
            want_frag in line for _, line in introduced), (
            f"mutation {name!r} was caught but misattributed: expected section "
            f"{want_sid} with a line containing {want_frag!r}, got {introduced}")

    # FOURTH defect shape (the adversarial-review finding): an ALLOWLISTED
    # line edited while its _FIXED_PROSE_DRIFT_ALLOWED substring stays intact.
    # The three mutations above introduce drift a substring matches nothing
    # for; this one hides INSIDE a covered line, so only the digest pin can
    # see it -- and only the PUBLIC gate applies the pin, which is why this
    # shape runs _fixed_prose_gate (the exact logic the real case calls),
    # not the bare drift function.
    old = "annual production equals"
    new = "annual production exceeds"
    name = "s2 allowlisted line edited around its intact substring"
    assert TEMPLATE_HTML.count(old) == 1, (
        f"mutation {name!r} no longer has a unique anchor in the template "
        f"({TEMPLATE_HTML.count(old)} occurrences of {old!r}) -- re-anchor it")
    mutated = TEMPLATE_HTML.replace(old, new)
    assert mutated != TEMPLATE_HTML, f"mutation {name!r} was a no-op"
    assert ("s2", "<b>Where it goes:</b>") in _FIXED_PROSE_DRIFT_ALLOWED, (
        "the fourth mutation targets the s2 '<b>Where it goes:</b>' "
        "allowance, which no longer exists -- re-anchor the mutation")
    try:
        _fixed_prose_gate(mutated, HTML)
    except AssertionError as e:
        msg = str(e)
        assert "ALLOWLISTED line drifted FURTHER" in msg, (
            f"mutation {name!r} was rejected, but not AS an allowlisted line "
            f"drifting further -- the developer would hunt a new line instead "
            f"of re-deciding the entry: {msg}")
        assert "section s2" in msg and new in msg, (
            f"mutation {name!r} was caught but the message does not name "
            f"section s2 and the offending line: {msg}")
        assert "<b>Where it goes:</b>" in msg, (
            f"mutation {name!r} was caught but the message does not name the "
            f"allowlist entry to re-decide: {msg}")
    else:
        raise AssertionError(
            f"the gate did NOT catch mutation {name!r}: an edit to an "
            "allowlisted line that keeps the entry's substring passed the "
            "public gate -- the digest pin is not being enforced")

    # FIFTH defect shape (review-the-fix finding): the allowlisted line
    # DUPLICATED whole. Both copies carry the substring AND the pinned
    # digest, so neither the substring routing nor the digest pin objects --
    # only the exactly-one count can see that one allowance is now blessing
    # two lines, the second of which is NEW drift it never decided.
    dup = ("<li><b>Where it goes:</b> annual production equals {{SOLAR_COVERAGE_PCT}} "
           "of the home's {{ANNUAL_LOAD_KWH}} kWh/yr use. Of that production, "
           "{{SELF_CONSUMED_SHARE}} is self-consumed and {{EXPORTED_SHARE}} is exported</li>")
    name = "s2 allowlisted line duplicated whole"
    assert TEMPLATE_HTML.count(dup) == 1, (
        f"mutation {name!r} no longer has a unique anchor in the template "
        f"({TEMPLATE_HTML.count(dup)} occurrences of {dup!r}) -- re-anchor it")
    mutated = TEMPLATE_HTML.replace(dup, dup + "\n" + dup)
    assert mutated != TEMPLATE_HTML, f"mutation {name!r} was a no-op"
    assert ("s2", "<b>Where it goes:</b>") in _FIXED_PROSE_DRIFT_ALLOWED, (
        "the fifth mutation targets the s2 '<b>Where it goes:</b>' "
        "allowance, which no longer exists -- re-anchor the mutation")
    try:
        _fixed_prose_gate(mutated, HTML)
    except AssertionError as e:
        msg = str(e)
        assert "MORE THAN ONE drifted line" in msg, (
            f"mutation {name!r} was rejected, but not AS one allowance "
            f"blessing multiple lines: {msg}")
        assert ("('s2', '<b>Where it goes:</b>')" in msg
                and "matched 2 lines" in msg
                and msg.count("annual production equals") == 2), (
            f"mutation {name!r} was caught but the message does not name the "
            f"entry, the count, and both lines: {msg}")
    else:
        raise AssertionError(
            f"the gate did NOT catch mutation {name!r}: a duplicate of an "
            "allowlisted line passed the public gate -- the exactly-one "
            "count per allowance is not being enforced")

    # SIXTH defect shape (round-3 review): the allowlisted s2 item
    # duplicated WRAPPED, every source line under the 30-fixed-char
    # threshold. Each wrapped line is too short to be checked, so the drift
    # detector, the digest pin, and the exactly-one count are all blind to
    # it -- only the one-element-per-source-line structural assert can see
    # the <li> opened without closing on its line. The rejection must name
    # the multi-line ELEMENT, not any allowance.
    wrapped = ("<li><b>Where it goes:</b>\nannual production equals\n"
               "{{SOLAR_COVERAGE_PCT}} of\nthe home's {{ANNUAL_LOAD_KWH}}\n"
               "kWh/yr use.\nOf that production,\n{{SELF_CONSUMED_SHARE}} is\n"
               "self-consumed and\n{{EXPORTED_SHARE}} is exported</li>")
    name = "s2 allowlisted item duplicated wrapped across short lines"
    for wline in wrapped.splitlines():
        content = _fixed_prose_content(re.sub(r"\s+", " ", wline).strip())
        assert len(content) < _FIXED_PROSE_MIN_CHARS, (
            f"mutation {name!r} no longer exercises the under-threshold hole: "
            f"wrapped line {wline!r} has {len(content)} fixed chars, at or "
            f"over the {_FIXED_PROSE_MIN_CHARS}-char threshold -- re-wrap it")
    assert TEMPLATE_HTML.count(dup) == 1, (
        f"mutation {name!r} no longer has a unique anchor in the template "
        f"({TEMPLATE_HTML.count(dup)} occurrences of {dup!r}) -- re-anchor it")
    mutated = TEMPLATE_HTML.replace(dup, dup + "\n" + wrapped)
    assert mutated != TEMPLATE_HTML, f"mutation {name!r} was a no-op"
    try:
        _fixed_prose_gate(mutated, HTML)
    except AssertionError as e:
        msg = str(e)
        assert "OPENS on one source line without CLOSING" in msg, (
            f"mutation {name!r} was rejected, but not AS a multi-line prose "
            f"element -- the structural assert is not what fired: {msg}")
        assert ("section s2" in msg and "<li> left open on" in msg
                and "<li><b>Where it goes:</b>" in msg), (
            f"mutation {name!r} was caught but the message does not name the "
            f"section, the tag, and the opening line: {msg}")
        assert ("drifted FURTHER" not in msg
                and "MORE THAN ONE drifted line" not in msg), (
            f"mutation {name!r} must be attributed to the multi-line element, "
            f"not to an allowance: {msg}")
    else:
        raise AssertionError(
            f"the gate did NOT catch mutation {name!r}: a wrapped duplicate "
            "whose every source line is under the fixed-char threshold "
            "passed the public gate -- the one-element-per-line structural "
            "assert is not being enforced")

    return (f"all {len(mutations)} reintroduced #201 defects plus the "
            f"allowlisted-line-edited-further, allowlisted-line-duplicated "
            f"and wrapped-duplication shapes are caught and attributed "
            f"({baseline_checked} lines checked, {len(baseline_drift)} "
            f"known-drift baseline)")



# ---------------------------------------------------------------------------
# Issue #189. An exported kWh is worth a BRACKET, not a figure: rates.credit()
# if its (month, season, TOU period) bucket settles as surplus, rates.energy()
# if it cancels an import inside that bucket. Publishing one end as "the" value
# is the defect #182 closed at section 8 and #189 closed at sections 0/5/6/15.
# The two cases below are the guard against it coming back, and they are
# deliberately SHAPE-based rather than string-based: #189 recorded that three
# consecutive issues here missed a live instance by searching for the text they
# had just changed.
# ---------------------------------------------------------------------------

# Wording that tells a reader WHICH treatment a figure is. A published export
# figure must sit near one of these; that is what makes it readable as one end
# of the bracket rather than as the value.
_NETTING_WORDS = ("cancel", "netted rate", "month and period", "nets against")
# NOT the bare word "surplus": this report uses it for PHYSICAL surplus energy
# ("solar surplus", "midday surplus") far more often than for the settlement
# treatment, so accepting it lets "solar surplus that would otherwise export for
# 7.6c" -- the exact sentence #189 corrected -- pass as if it named its end of
# the bracket. Verified by mutation: with the bare word in this list, that
# sentence passes; without it, it fails.
_SURPLUS_WORDS = ("surplus export", "settles as surplus", "settled as surplus",
                  "net-negative", "credit()")
_TREATMENT_WINDOW = 260


def _cents(x):
    """rates.py rate (dollars/kWh) as the one-decimal cents string the report prints."""
    return f"{x * 100:.1f}¢"


def case_every_published_export_figure_names_its_treatment():
    """Every occurrence of an export-bracket END in index.html sits within
    reach of wording that says which end it is.

    The values are computed from rates.py, not hard-coded here, so a rate
    change moves the strings this case looks for and the case keeps meaning
    what it says. A new passage that quotes 7.6¢ or 10.4¢ as "the" export value
    fails this, which is the whole point -- the failure mode is a sentence that
    is arithmetically right and tells the reader the wrong thing."""
    sys.path.insert(0, str(ROOT / "analysis"))
    import rates as R

    checks = [
        (_cents(R.credit("S", "sop")), _SURPLUS_WORDS, "credit() -- the surplus end"),
        (_cents(R.energy("S", "sop")), _NETTING_WORDS, "energy() -- the netting end"),
    ]
    seen = 0
    for figure, words, label in checks:
        for m in re.finditer(re.escape(figure), HTML):
            seen += 1
            lo = max(0, m.start() - _TREATMENT_WINDOW)
            window = HTML[lo:m.end() + _TREATMENT_WINDOW].lower()
            assert any(w in window for w in words), (
                f"{figure} ({label}) appears at index.html char {m.start()} with none "
                f"of {words} within {_TREATMENT_WINDOW} characters, so the reader "
                "cannot tell which end of the export bracket it is. Name the "
                "treatment or state the bracket.")
    assert seen >= 4, (
        f"only {seen} export-bracket figures found in index.html -- the report is "
        "expected to publish both ends in several places, so this case is probably "
        "no longer looking at the right strings")
    return (f"all {seen} published export-bracket figures name their treatment "
            f"({checks[0][0]} surplus / {checks[1][0]} netting)")


def case_stored_kwh_costs_match_the_dispatch_artifact():
    """Section 6's stored-kWh costs are the artifact's, to the digit.

    These are the figures #189 corrected: the midday cost was published as the
    forgone SURPLUS credit when every super-off-peak bucket is net-import and
    so settles at the netted rate. Pinning them here means the prose cannot
    drift back to a rate-card guess without this failing."""
    art = json.loads((ROOT / "data" / "battery_dispatch_policies.json").read_text())
    cost = art["stored_kwh_cost"]
    sop = cost["solar_surplus"]["by_period"]["sop"]

    # Anchored to the SENTENCE that makes each claim, not to mere presence
    # anywhere in the document. Verified by mutation: a presence-only check
    # passes when section 6's lead is corrupted, because the same figure also
    # appears in the caveat below it.
    for value, pattern, what in (
        (sop["cost_per_kwh_delivered"],
         r"A stored kWh costs <b>([\d.]+)¢</b> from midday solar surplus",
         "midday solar stored-kWh cost (section 6 lead)"),
        (cost["grid_topup"]["cost_per_kwh_delivered"],
         r"or <b>([\d.]+)¢</b> from a super-off-peak grid top-up",
         "grid top-up stored-kWh cost (section 6 lead)"),
    ):
        m = re.search(pattern, HTML)
        assert m, (
            f"the sentence publishing the {what} is not in index.html in the form this "
            f"case pins ({pattern!r}) -- either the prose was reworded or the figure was "
            "dropped; re-anchor this case rather than deleting it")
        printed, expected = m.group(1) + "¢", f"{value * 100:.1f}¢"
        assert printed == expected, (
            f"the {what} reads {printed} in index.html but "
            f"data/battery_dispatch_policies.json derives {expected}")

    # Section 6 calls this cell "midday", but rates.period_at() puts every
    # WEEKEND hour before 14:00 in sop, so that label is a claim about this
    # household's charging, not about the TOU window. The generator measures it;
    # this refuses the wording if the measurement ever stops supporting it.
    if "midday solar surplus" in HTML:
        inside = sop["share_inside_midday_window"]
        assert inside == 1.0, (
            f"index.html calls the super-off-peak stored-kWh cost a MIDDAY figure, but "
            f"only {inside * 100:.1f}% of the surplus charged in that period falls "
            "inside 10:00-14:00 -- the rest is weekend morning charging, which sop "
            "also covers. Either say super-off-peak, or compute the figure from the "
            "10:00-14:00 mask")

    # WHERE THE SURPLUS-WEIGHTED AVERAGE LIVES, AND WHY IT HAS TWO SHAPES.
    # This case used to pin a separate "averaged over everything the dispatch
    # stores from the sun" sentence beside the midday cell, because the two
    # were different numbers: the unpriced charge rule stored half its surplus
    # from the off-peak shoulders. The published rule prices the charge side
    # (issue #240) and declines those, so on this household the two figures are
    # ONE figure and section 6 publishes it once. Both shapes are checked, and
    # the branch is taken from the artifact, not from what the prose happens to
    # say -- a household whose battery does store shoulder surplus still gets
    # the two-figure check its own artifact earns.
    blended = cost["solar_surplus"]["cost_per_kwh_delivered"]
    share = sop["share_of_surplus_kwh"]
    total_kwh = cost["solar_surplus"]["kwh"]
    if share >= 0.999:
        assert abs(blended - sop["cost_per_kwh_delivered"]) < 5e-5, (
            f"the artifact says {share * 100:.1f}% of stored surplus is super-off-peak, "
            f"but its blended cost {blended} and its midday cell "
            f"{sop['cost_per_kwh_delivered']} disagree -- one of the two is wrong")
        pattern = (r"All ([\d,.]+) kWh stored from solar comes from midday super-off-peak surplus: "
                   r"([\d.]+)%, at ([\d.]+)¢ delivered")
        m = re.search(pattern, HTML)
        assert m, (
            "the sentence publishing the stored-surplus quantity, share and cost "
            f"(section 6 caveat) is not in index.html in the form this case pins "
            f"({pattern!r}) -- either the prose was reworded or a figure was dropped; "
            "re-anchor this case rather than deleting it")
        got = (m.group(1), m.group(2) + "%", m.group(3) + "¢")
        want = (f"{total_kwh:,.1f}", f"{share * 100:.1f}%", f"{blended * 100:.1f}¢")
        assert got == want, (
            f"section 6's stored-surplus sentence reads {got} but "
            f"data/battery_dispatch_policies.json derives {want}")
        return ("section 6's stored-kWh costs match data/battery_dispatch_policies.json, "
                f"and its one solar figure covers {share * 100:.1f}% of stored surplus")

    m = re.search(r"averaged over everything the dispatch stores from the sun, a stored "
                  r"kWh costs <b>([\d.]+)¢</b>", HTML)
    assert m, (
        "the dispatch stores surplus outside super-off-peak, so section 6 must publish "
        "the surplus-weighted average separately from the midday cell; the sentence "
        "carrying it is not in index.html")
    assert m.group(1) + "¢" == f"{blended * 100:.1f}¢", (
        f"the blended solar stored-kWh cost reads {m.group(1)}¢ in index.html but "
        f"data/battery_dispatch_policies.json derives {blended * 100:.1f}¢")
    assert f"{share * 100:.1f}%" in HTML, (
        f"the midday share of stored surplus is {share * 100:.1f}% in the artifact but "
        "index.html does not print it -- section 6 quotes the midday cost, so it must "
        "also say how much of the stored surplus that cost covers")
    return ("section 6's three stored-kWh costs and the midday share all match "
            "data/battery_dispatch_policies.json")


# The HIGH package's claim, in each document that publishes it. SCOPED
# REGIONS, not whole files: TECHNICAL.md legitimately reports absent savings
# for panel cleaning, array upgrades and CCA repricing, so scanning it entire
# for "no savings" fails this case over prose that has nothing to do with the
# package, with a message blaming the package (/review, issue #142).
def _high_card_regions():
    """{document: the passage that makes the HIGH package's claim}."""
    out = {}
    card = re.search(r'<div class="pkg">\s*<h3>Home-storage expansion\b.*?</div>', HTML, re.S)
    assert card, ("the HIGH package card is not in index.html in the form this case "
                  "pins (<div class=\"pkg\"> then <h3>HIGH); re-anchor it rather "
                  "than deleting it")
    out["index.html"] = card.group(0).replace("<code>", "").replace("</code>", "")

    tech = (ROOT / "TECHNICAL.md").read_text()
    bullet = re.search(r"- `packages\.HIGH`.*?(?=\n- `)", tech, re.S)
    assert bullet, "TECHNICAL.md no longer carries a `packages.HIGH` schema bullet"
    out["TECHNICAL.md"] = bullet.group(0)

    tpl = (ROOT / "report-template.html").read_text()
    todo = re.search(r"<li><!-- TODO: what the expansion increment really buys.*?--></li>",
                     tpl, re.S)
    assert todo, "report-template.html no longer carries the expansion-increment TODO"
    out["report-template.html"] = todo.group(0)
    return out


# One vocabulary for "this saves nothing", shared with the sibling guard in
# test_report_tokens.py (_ABSENT_SAVING_RE). Keeping two lists let the half that
# sees hand-authored prose drift weaker than the half that sees tokens: this one
# was missing "nothing", "never repays" and "saves no" entirely.
_ABSENT_SAVING_RE = re.compile(
    r"not savings|no savings|nothing|never repays|saves? no\b|zero saving|"
    r"rather than savings|rather than dollars", re.I)

# Claims that a positive marginal exists, for the branch where it does not.
_POSITIVE_SAVING_RE = re.compile(
    r"more than MID|does save money|saves more than", re.I)


def case_the_high_card_never_denies_the_saving_its_own_bullet_states():
    """Issue #142. The HIGH package card asserted "$216/yr more than MID" and
    then, in the very next bullet, "this package buys outage endurance, not
    savings". `packages.HIGH.marginal_vs_mid_yr` is positive, so the first
    bullet was the artifact's and the second contradicted it.

    Not a wording preference. A reader deciding whether to buy the expansion
    needs "it saves too little to earn back $5,900", not "it saves nothing" --
    only the second rules the pack out on its own terms, and someone whose own
    numbers differ would be led the wrong way.

    Two artifact fields, two different claims, checked separately:
    `savings_yr` is what the PACKAGE saves against the baseline;
    `marginal_vs_mid_yr` is what the INCREMENT adds over MID. A denial of the
    first is false whatever the second does.

    #131 added the equivalent guard for the token-owned section 7 verdict;
    this is the half that sees hand-authored prose."""
    art = json.loads((ROOT / "data" / "package_results.json").read_text())
    marginal = art["packages"]["HIGH"]["marginal_vs_mid_yr"]
    savings = art["packages"]["HIGH"]["savings_yr"]
    regions = _high_card_regions()

    # UNCONDITIONAL, whatever the sign: TECHNICAL.md hard-codes the figure in
    # its schema note, so the two can drift apart silently. Bare integer, which
    # is that document's own convention for these values -- a comma-grouped
    # pattern would demand **1,216** from a file that writes **1216**.
    assert f"`marginal_vs_mid_yr` **{marginal:.0f}**" in regions["TECHNICAL.md"], (
        f"TECHNICAL.md's packages.HIGH bullet does not carry marginal_vs_mid_yr as "
        f"{marginal:.0f}; the schema note has drifted from data/package_results.json")

    # The PACKAGE claim, independent of the increment: while savings_yr is
    # positive, no region may say the package saves nothing.
    if savings > 0:
        for doc, text in regions.items():
            m = _ABSENT_SAVING_RE.search(text)
            assert not (m and "package" in text.lower()[:m.end()].rsplit(".", 1)[-1]), (
                f"{doc} says {m.group(0)!r} of the PACKAGE, whose artifact reports "
                f"savings_yr of ${savings:,.0f}/yr. Only a claim scoped to the "
                "expansion's marginal saving could be true here")

    if marginal <= 0:
        # Not a free pass: a stale positive claim left by an earlier
        # regeneration must not survive the artifact moving under it.
        for doc, text in regions.items():
            m = _POSITIVE_SAVING_RE.search(text)
            assert not m, (
                f"{doc} still says {m.group(0)!r}, but "
                f"packages.HIGH.marginal_vs_mid_yr is now {marginal}. The prose is "
                "stale: a regeneration moved the artifact and left the purchase "
                "advice behind")
        return (f"packages.HIGH.marginal_vs_mid_yr is {marginal}, not positive; no "
                f"region claims a positive marginal, and TECHNICAL.md carries "
                f"{marginal:.0f}")

    printed = f"~${marginal:,.0f}/yr more than MID"
    assert printed in regions["index.html"], (
        f"the HIGH card does not state its own artifact's marginal saving "
        f"({printed!r} from packages.HIGH.marginal_vs_mid_yr)")

    # The INCREMENT claim: with a positive marginal, no region may deny it.
    # report-template.html is included on purpose -- the defect this issue
    # exists to fix lived in its TODO, where it instructed every generated
    # report to write the contradiction.
    for doc, text in regions.items():
        m = _ABSENT_SAVING_RE.search(text)
        assert not m, (
            f"{doc} says {m.group(0)!r} about an increment whose artifact reports a "
            f"POSITIVE marginal saving of ${marginal:,.0f}/yr. Say it saves too "
            "little to earn back the increment; do not say it does not save")
    return (f"the HIGH card states its artifact's ${marginal:,.0f}/yr marginal saving, "
            f"TECHNICAL.md carries the same figure, and no region denies it")



def case_a_household_with_no_gas_skips_that_case_and_still_exits_zero():
    """Issue #146. A gasless household gets every has_gas-gated artifact marked
    not applicable, and every case reading one must skip. This file raised
    SkipCase without defining or importing it, and two other cases asserted
    `applicable` outright, so such a checkout could not get a green suite.

    Runs in a COPY of the tracked tree, never in this checkout. Rewriting two
    committed artifacts in place -- the first version of this case -- fails on a
    read-only checkout, races a concurrent run, and leaves the tree modified if
    the process is killed before `finally`.

    Asserts every target case BY NAME, in both directions. This case
    itself skips in the child run, so a generic "some line says SKIP" check is
    satisfied by its own skip and would pass even if every target wrongly
    reported PASS."""
    import shutil
    import subprocess
    import tempfile

    gated = ("data/heat_pump_conversion.json", "data/all_electric_endgame.json")
    targets = ("case_heat_pump_conversion_section_matches_the_artifact",
               "case_all_electric_paragraph_furnace_savings_matches_the_artifact",
               "case_all_electric_endgame_section_matches_the_artifact",
               "case_gas_hdd_decomposition_matches_extended_results")

    live = {rel: json.loads((ROOT / rel).read_text()).get("applicable", True)
            for rel in gated}
    # extended_results.json is gated on the same flag but signals it differently:
    # its gas section is replaced by a not_applicable stub rather than carrying
    # an `applicable` key. Leaving it out of this check let exactly the mixed
    # state the assert exists to report pass silently.
    live["data/extended_results.json:gas_decomposition"] = not json.loads(
        (ROOT / "data" / "extended_results.json").read_text()
    )["gas_decomposition"].get("not_applicable", False)
    # household.has_gas gates both of these, so they can only ever agree. A
    # checkout where they disagree was produced by regenerating one and not the
    # other, and reporting that is more useful than skipping past it.
    assert len(set(live.values())) == 1, (
        f"these artifacts are gated on the same household.has_gas but disagree: "
        f"{live}. One was regenerated without the other")
    if not all(live.values()):
        raise SkipCase("this checkout already has no gas, so the fixture has "
                       "nothing to change")

    # -z and core.quotePath=false: a tracked path with a space would otherwise
    # split into fragments, and a non-ASCII one would come back octal-quoted.
    # Either way the file is silently skipped and the child dies at import with
    # a message about the wrong thing.
    tracked = [t for t in subprocess.run(
        ["git", "-c", "core.quotePath=false", "ls-files", "-z"], cwd=str(ROOT),
        capture_output=True, text=True, check=True).stdout.split("\0") if t]
    with tempfile.TemporaryDirectory(prefix="sdge-nogas-") as td:
        sandbox = pathlib.Path(td)
        for rel in tracked:
            src, dst = ROOT / rel, sandbox / rel
            if not src.is_file():
                continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            # copyfile, NOT copy2: copy2 preserves permission bits, so a
            # read-only checkout yields 0444 copies and the two artifacts this
            # fixture rewrites below die with PermissionError -- the very
            # scenario the docstring above gives as the reason for sandboxing.
            shutil.copyfile(src, dst)
        # THE PRODUCERS' OWN STUB, not the full payload with one flag flipped.
        # heat_pump_conversion.build() and all_electric_endgame.build() both
        # return {"applicable": False, "reason": ...} and nothing else, so
        # keeping the gas-only fields would let a case that ignores the marker
        # read figures a real no-gas checkout does not have -- passing here and
        # failing for a reproducer, which is the failure this whole issue is.
        for rel, gen in ((gated[0], "heat_pump_conversion.py"),
                         (gated[1], "all_electric_endgame.py")):
            gen_src = (ROOT / "analysis" / gen).read_text()
            # Both generators build the stub from heat_pump_conversion.py's
            # not_applicable_artifact(); the joint generator adds its own
            # matched block. The three source lines below are that stub's
            # definition, so a changed stub fails here instead of leaving this
            # fixture describing a shape the pipeline no longer emits.
            hp_src = (ROOT / "analysis" / "heat_pump_conversion.py").read_text()
            for needle in ('NO_GAS_REASON = "household.has_gas is false"',
                           'MATCHED_BASIS_NAME = "matched_june2026_basis"',
                           'MATCHED_STATUS_NOT_APPLICABLE = "not_applicable"',
                           'return {"applicable": False, "reason": NO_GAS_REASON,\n'
                           '            "price_basis": {MATCHED_BASIS_NAME: '
                           'matched_basis_status_block(\n'
                           '                MATCHED_STATUS_NOT_APPLICABLE, NO_GAS_REASON)}}',
                           'return {"status": status, "reason": reason, "keys": []}'):
                assert needle in hp_src, (
                    f"heat_pump_conversion.py no longer defines the no-gas stub with "
                    f"{needle!r}; this fixture is out of date")
            assert "not_applicable_artifact()" in gen_src, (
                f"{gen} no longer emits that no-gas stub; this fixture is out of date")
            reason = "household.has_gas is false"
            stub = {"applicable": False, "reason": reason,
                    "price_basis": {"matched_june2026_basis": {
                        "status": "not_applicable", "reason": reason, "keys": []}}}
            if gen == "all_electric_endgame.py":
                assert ('HPC.MATCHED_BASIS_NAME: {"status": HPC.MATCHED_STATUS_NOT_APPLICABLE,'
                        in gen_src), (f"{gen} no longer adds its matched block to the "
                                      "no-gas stub; this fixture is out of date")
                stub["matched_june2026_basis"] = {"status": "not_applicable",
                                                  "reason": reason}
            (sandbox / rel).write_text(json.dumps(stub, indent=1))
        # extended_results.json carries no top-level `applicable`: its gas
        # section is replaced wholesale by extended_findings._not_applicable
        # when household.has_gas is false. The stub is written out here rather
        # than imported, because importing that generator executes module-level
        # code that reads usage.csv from the private archive. The KEY is pinned
        # against the generator's source instead, so renaming it there fails
        # this fixture rather than leaving it describing a stub the pipeline no
        # longer emits.
        gen_src = (ROOT / "analysis" / "extended_findings.py").read_text()
        assert '"not_applicable": True' in gen_src, (
            "extended_findings.py no longer publishes a `not_applicable` stub in "
            "that shape; this fixture's no-gas artifact is out of date")
        er_path = sandbox / "data" / "extended_results.json"
        er = json.loads(er_path.read_text())
        er["gas_decomposition"] = {
            "not_applicable": True,
            "reason": "household.has_gas is false (fixture, issue #146)"}
        er_path.write_text(json.dumps(er, indent=1))

        # timeout: the child is the whole 78-case suite, and capture_output
        # means a hang would print nothing and block the parent indefinitely.
        r = subprocess.run([sys.executable, "analysis/test_report_consistency.py"],
                           cwd=str(sandbox), capture_output=True, text=True,
                           timeout=900)
        out = r.stdout + r.stderr

    assert "NameError" not in out, (
        "the not-applicable branch still raises NameError -- SkipCase is not "
        f"defined or imported in this file:\n{out[-600:]}")
    for name in targets:
        assert f"SKIP  {name} " in out, (
            f"{name} did not skip with its artifact not applicable:\n{out[-900:]}")
        # main() prints `PASS  {case()}` -- the RETURN STRING, never the case
        # name -- so an f"PASS  {name}" check could never fire. FAIL lines do
        # carry the name, and a gated case that stopped skipping fails there.
        assert f"FAIL  {name}" not in out, (
            f"{name} failed instead of skipping on data it cannot check:\n{out[-900:]}")
    assert r.returncode == 0, (
        "a household with no gas cannot get a green consistency suite; the run "
        f"exited {r.returncode}:\n{out[-900:]}")
    # Not `"skipped" in out`: this case skips in the child run too, so that is
    # satisfied by its own skip. The tally must account for at least the target
    # cases plus this one.
    tally = re.search(r"(\d+) skipped", out)
    assert tally and int(tally.group(1)) >= len(targets) + 1, (
        f"the tally reports {tally.group(1) if tally else 'no'} skips, fewer than the "
        f"{len(targets)} gated cases plus this one:\n{out[-900:]}")
    return (f"a no-gas checkout skips all {len(targets)} has_gas-gated cases by name "
            "and the suite still exits 0, driven in a copy of the tracked tree")


# Original question coverage and the limits accepted in the whole-report audit.
_ORIGINAL_REPORT_QUESTIONS = (
    "Am I on the best electric rate plan?",
    "Does adding a battery change which plan is best?",
    "What behavior changes are worth real money?",
    "Does a home battery pay for itself: which one, dispatched how, at what payback?",
    "Should I add panels, install higher-capacity panels, or upgrade microinverters?",
    "Should I electrify gas appliances?",
    "Has the solar system paid for itself, and what is it worth per year now?",
    "Was paying for panel cleaning worth it, and what cadence and month are optimal?",
    "When is grid power cheapest and cleanest, and do those windows align?",
    "What is NEM 2.0 grandfathering actually worth per year?",
)


def case_original_questions_remain_visible_above_the_bottom_line():
    for filename, doc in (("index.html", HTML), ("report-template.html", TEMPLATE_HTML)):
        register = re.search(r'<div class="purpose" id="report-questions">(.*?)</div>', doc, re.S)
        assert register, f"{filename}: missing visible question register"
        assert register.start() < doc.index('<h2 id="s0">'), filename
        text = htmlmod.unescape(re.sub(r"<[^>]+>", "", register.group(1)))
        positions = [text.index(question) for question in _ORIGINAL_REPORT_QUESTIONS]
        assert positions == sorted(positions), f"{filename}: original questions changed order"
        assert "<details" not in register.group(1), f"{filename}: questions are collapsed"
        assert not re.search(r'<details\b[^>]*>(?:(?!</details>).)*$', doc[:register.start()], re.S), filename
        for target in ("s3", "s4", "s5", "s6", "s8", "s10", "s11", "s12", "s13",
                       "service-voltage-status"):
            assert f'href="#{target}"' in register.group(1), f"{filename}: no question link to {target}"
        assert "#issuecomment-6354504709" in register.group(1), filename
        assert "Accuracy remains untested" in text and "not determined" in text.lower(), filename
    return "ten original questions and study-status links remain visible before the bottom line"


def case_purchase_and_existing_studies_keep_their_evidence_limits():
    for filename, doc in (("index.html", HTML), ("report-template.html", TEMPLATE_HTML)):
        assert doc.count("The canonical price-aware purchase simulation holds no standing backup reserve.") >= 3, filename
        voltage = re.search(r'<h3 id="service-voltage-status">.*?(?=<h3)', doc, re.S)
        assert voltage and "more than sixty days" in voltage.group(0), filename
        assert "causal lost kWh and dollars remain undetermined" in voltage.group(0), filename
        assert "accuracy" in voltage.group(0) and "gaps" in voltage.group(0), filename
    s5 = HTML[HTML.index('<h2 id="s5">'):HTML.index('<h2 id="s6">')]
    # The stretch saving is the difference between two re-billed years of one
    # run (scenarios c and a), in whole cents, rounded to the dollar the page prints.
    scenarios = json.loads((ROOT / "data" / "behavior_rebuild.json").read_text())["scenarios"]
    if scenarios["a"].get("not_applicable"):
        stretch = None
    else:
        cents = round(scenarios["c"]["saved"] * 100) - round(scenarios["a"]["saved"] * 100)
        assert cents > 0, "the house-load shift adds nothing beyond the EV shift"
        stretch = f"${round(cents / 100):,}/yr"
        assert _report_tokens().resolve_token("HOUSE_SHIFT_STRETCH_SAVING") + "/yr" == stretch
        assert "Whole-home evening grid imports" in s5 and "25%" in s5 and stretch in s5, stretch
        assert HTML.count(f"<b>{stretch}</b>") == 2, (
            f"the stretch saving {stretch} is bold at two sites: the section 5 pattern and "
            "the free-change package")
        assert f"adds about {stretch} as a separate stretch case" in HTML
    assert not re.search(r"\$23[03]|Evening A/C through peak hours", s5), s5
    wildcard = HTML[HTML.index('<h3 id="plan-wildcard">'):HTML.index('<h2 id="s10">')]
    for phrase in ("interval-valued", "assumed event dates", "on-peak-only", "monthly NEM"):
        assert phrase in wildcard, f"wildcard lacks {phrase!r}"
    assert "dodge every event" not in HTML
    lifetime = HTML[HTML.index('<h2 id="s11">'):HTML.index('<details class="sec" id="sec12"')]
    assert "recent load/value profile" in lifetime
    assert "does not calculate an uncertainty interval" in lifetime
    assert not re.search(r"few months|several months|±10%", lifetime)
    for relative in ("analysis/lifetime_payback.py", "reusable-prompt.md"):
        text = (ROOT / relative).read_text()
        assert not re.search(r"crossover dates carry roughly|flag them ±10%", text), relative
    return "purchase reserve, sampled voltage, cooling, wildcard, and lifetime limits remain explicit"


class _BalconyTables:
    """Read rendered cells and source IDs independently of the row builders."""
    @staticmethod
    def read(doc):
        from html.parser import HTMLParser
        class Reader(HTMLParser):
            def __init__(self):
                super().__init__(); self.tables = {}; self.table = None; self.row = None; self.cell = None
                self.details = []; self.balcony_details = None
            def handle_starttag(self, tag, attrs):
                attrs = dict(attrs)
                if tag == "details": self.details.append("open" in attrs)
                if tag == "h2" and attrs.get("id") == "balcony-solar": self.balcony_details = list(self.details)
                if tag == "table":
                    self.table = attrs.get("id")
                    if self.table and self.table.startswith("balcony-"): self.tables[self.table] = []
                if tag == "tr" and self.table in self.tables: self.row = [attrs, []]
                if tag in ("td", "th") and self.row is not None: self.cell = []
            def handle_data(self, data):
                if self.cell is not None: self.cell.append(data)
            def handle_endtag(self, tag):
                if tag == "details": self.details.pop()
                if tag in ("td", "th") and self.cell is not None:
                    self.row[1].append(" ".join("".join(self.cell).split())); self.cell = None
                if tag == "tr" and self.row is not None:
                    self.tables[self.table].append(self.row); self.row = None
                if tag == "table": self.table = None
        reader = Reader(); reader.feed(doc)
        return reader


def _balcony_expected_money(value, decimals=0):
    return ("-" if value < 0 else "") + f"${abs(value):,.{decimals}f}"


def _balcony_expected_range(values):
    low, high = min(values), max(values)
    if round(low) == round(high): return _balcony_expected_money(low)
    return f"{_balcony_expected_money(low)} to {_balcony_expected_money(high)}"


def case_balcony_answer_is_basic_and_every_new_table_matches_complete_bills():
    artifact = json.loads((ROOT / "data/portable_solar_storage.json").read_text())
    scenarios = {row["id"]: row for row in artifact["scenarios"]}
    costs = {row["scenario_id"]: row for row in artifact["financial_sensitivities"]["incremental_complete_cost_sensitivities"]}
    def bill(sid): return artifact["baseline"]["post_behavior"] if sid in (None, "post_free_fix") else scenarios[sid]["bill"]
    def delta(before, after): return bill(before)["total_usd"] - bill(after)["total_usd"]
    def home_id(home): return None if home == "none" else f"large_{home}kwh_11.5kw"
    def full(home, cap, treatment, order):
        return f"combined_{cap}kw_{treatment}" if home == "none" else f"home_{home}kwh_combined_{cap}kw_{treatment}_{order}"
    reader = _BalconyTables.read(HTML)
    assert reader.balcony_details == [], "balcony answer must be visible outside details"
    position = HTML.index('<h2 id="balcony-solar">')
    assert HTML.index('<h2 id="s6">') < position < HTML.index('<h2 id="s7">')
    for filename, doc in (("index.html", HTML), ("report-template.html", TEMPLATE_HTML)):
        assert 'href="#balcony-solar"' in doc[doc.index('<nav'):doc.index('</nav>')], filename
        assert 'h2,h3[id],[id^="balcony-"]{scroll-margin-top:' in doc, filename
        assert _BalconyTables.read(doc).balcony_details == [], filename
    for table_id, cap in (("balcony-main-results", "0.8"), ("balcony-higher-cap-results", "1.2")):
        rows = [(attrs, cells) for attrs, cells in reader.tables[table_id] if "data-scenarios" in attrs]
        assert len(rows) == 6, table_id
        for (attrs, cells), (home, treatment) in zip(rows, ((h,t) for h in ("none","13.5","27") for t in ("credited","zero_credit"))):
            ids = [full(home, cap, treatment, order) for order in (("home_first",) if home == "none" else ("home_first","small_first"))]
            assert attrs["data-scenarios"].split(",") == ids
            assert cells[2] == _balcony_expected_range([delta(home_id(home), sid) for sid in ids]), (table_id, ids, cells)
            assert cells[3] == _balcony_expected_range([delta(None, sid) for sid in ids]), (table_id, ids, cells)
    higher_text = str(reader.tables["balcony-higher-cap-results"])
    assert "1.2 kW shared AC output; 1.5 kW DC panels" in higher_text
    component_rows = [(attrs, cells) for attrs,cells in reader.tables["balcony-component-results"] if "data-scenario" in attrs]
    assert len(component_rows) == 6
    for attrs, cells in component_rows:
        sid = attrs["data-scenario"]
        before = costs[sid]["baseline_id"]
        keys = ("delivery_usd","generation_usd","pcia_usd","nbc_usd","fixed_usd")
        expected = [bill(before)["components"][key] - bill(sid)["components"][key] for key in keys]
        assert cells[2:7] == [_balcony_expected_money(v,2) for v in expected], (sid,cells)
        assert cells[7] == _balcony_expected_money(delta(before,sid),2)
        assert abs(expected[-1]) < 0.00001
    for table_id in ("balcony-cost-results", "balcony-ladder-results"):
        rows = [(attrs,cells) for attrs,cells in reader.tables[table_id] if "data-scenario" in attrs]
        assert len(rows) == (6 if table_id == "balcony-cost-results" else 12), table_id
        for attrs,cells in rows:
            entry = costs[attrs["data-scenario"]]; saving = delta(entry["baseline_id"],entry["scenario_id"])
            economics = entry["economics"]
            for years,key,col in ((5,"five_year",2),(10,"ten_year",3)):
                a = economics["assumptions"]
                ceiling = sum(saving * (1-a["annual_savings_decline"])**(y-1)/(1+a["real_discount"])**y for y in range(1,years+1))
                assert abs(ceiling - economics[key]["break_even_installed_usd"]) < 0.00002
                assert cells[col] == _balcony_expected_money(ceiling), (table_id,cells)
            if table_id == "balcony-cost-results":
                rung=entry["cost_sensitivities"][1]
                assert cells[4] == f"{_balcony_expected_money(rung['installed_cost_usd'])} / {rung['installed_cost_usd']/saving:.1f} yr"
            else:
                assert cells[4:] == [f"{rung['installed_cost_usd']/saving:.1f} yr" for rung in entry["cost_sensitivities"]]
    options=[cells for attrs,cells in reader.tables["balcony-options-results"] if "data-scenarios" in attrs]
    pairs=(("pv_0.8kw_credited","pv_0.8kw_zero_credit"),("battery_power_0.8kw","battery_power_0.8kw"),("combined_0.8kw_credited","combined_0.8kw_zero_credit"))
    assert len(options)==3
    for cells, ids in zip(options,pairs): assert cells[1:] == [_balcony_expected_money(delta(None,sid)) for sid in ids]
    orders=[(attrs,cells) for attrs,cells in reader.tables["balcony-order-results"] if "data-scenarios" in attrs]
    assert len(orders)==8
    for attrs,cells in orders:
        ids=attrs["data-scenarios"].split(","); first=scenarios[ids[0]]
        home=str(first["batteries"][0]["capacity_kwh"]).removesuffix(".0")
        cap=f"{first['shared_new_pv_battery_ac_kw']:g}"; treatment=first["export_treatment"]
        pv=f"home_{home}kwh_pv_{cap}kw_{treatment}"
        standalone=f"combined_{cap}kw_{treatment}"
        control=([f"home_{home}kwh_small_{cap}kw_{order}" for order in ("home_first","small_first")]
                 if home=="27" or cap=="0.8" else ["powerwall_then_small","small_then_powerwall"])
        expected=([delta(standalone,sid) for sid in ids],[delta(pv,sid) for sid in ids],[delta(before,after) for before,after in zip(control,ids)])
        assert cells[3:]==[_balcony_expected_range(values) for values in expected], (ids,cells)
    capacities=[(attrs,cells) for attrs,cells in reader.tables["balcony-capacity-results"] if "data-scenario" in attrs]
    assert len(capacities)==4
    for attrs,cells in capacities:
        before,after=attrs["data-baseline"],attrs["data-scenario"]
        pair=next(m for m in artifact["marginal_comparisons"] if m["before"]==before and m["after"]==after)
        assert cells[1] == _balcony_expected_money(delta(before,after))
        assert cells[2:] == [_balcony_expected_money(pair["economics"][key]["break_even_installed_usd"]) for key in ("five_year","ten_year")]
    section=HTML[position:HTML.index('<h2 id="s7">')]
    for phrase in ("no added hardware", "20% reserve", "whole-meter load", "Charge power is 1.2 kW and discharge power is 1.2 kW.", "without home storage or new PV", "fixed daily", "Gas stays unchanged", "they do not bound model uncertainty", "Long simple-payback ratios", "no payable-bill saving", "future equipment and account treatment"):
        assert phrase.lower() in section.lower(), phrase
    return "basic balcony answer and all eight tables independently match selected artifact IDs, complete bills, components and cost math"


def case_decision_depth_views_keep_cost_basis_months_and_tracks():
    study = json.loads((ROOT / 'data/portable_solar_storage.json').read_text())
    d = study['decision_support']
    reader = _BalconyTables.read(HTML)
    rows = [(a,c) for a,c in reader.tables.get('balcony-decision-results',[]) if 'data-scenario' in a]
    assert len(rows) == 7, 'common-assumption decision comparison is missing'
    expected = [c for family in d['common_options'] for c in family['cases']]
    for (attrs,cells), case in zip(rows,expected):
        assert attrs['data-scenario'] == case['scenario_id'] and attrs['data-baseline'] == 'post_behavior'
        assert ('Home storage' in cells[0]) == case['scenario_id'].startswith('large_')
        assert cells[2:] == [_balcony_expected_money(case['annual_savings_usd'])] + [_balcony_expected_money(case[k]['total_affordable_initial_cost_usd']) for k in ('five_year','ten_year')]
    rows = [(a,c) for a,c in reader.tables['balcony-equipment-results'] if 'data-candidate' in a]
    assert len(rows) == 8
    for (attrs,cells), case in zip(rows,d['candidate_allowances']):
        assert attrs['data-candidate'] == case['id'] and attrs['data-scenario'] == case['scenario_id']
        assert cells[2:6] == [_balcony_expected_money(case['equipment_price_usd']),_balcony_expected_money(case['annual_savings_usd'])] + [_balcony_expected_money(case[k]['remaining_allowance_usd']) for k in ('five_year','ten_year')]
    assert any(c[4].startswith('-$') for _,c in rows)
    ownership = [c for _,c in reader.tables['balcony-ownership-results'] if c[0] != 'Bare equipment case']
    assert any(c[4].startswith('-$') for c in ownership)
    monthly = [c for _,c in reader.tables['balcony-monthly-results']][1:]
    assert len(monthly) == 14 and monthly[0][0] == '2025-07' and monthly[-2][0] == '2026-07'
    for cells,month in zip(monthly[:-1],d['operating_cases'][0]['monthly_savings_usd']):
        assert cells == [month] + [_balcony_expected_money(c['monthly_savings_usd'][month],2) for c in d['operating_cases']]
    assert monthly[-1][1:] == [_balcony_expected_money(c['annual_savings_usd'],2) for c in d['operating_cases']]
    evening = [c for _,c in reader.tables['balcony-evening-results']][1:]
    assert len(evening) == 2
    for cells,(season,case) in zip(evening,d['evening_output_example']['seasons'].items()):
        assert cells == [season.capitalize()] + [_balcony_expected_money(case[k],2) for k in (
            'gross_avoided_import_usd_per_day','grid_charge_cost_usd_per_day','net_before_standby_and_equipment_usd_per_day')]
    start = HTML.index('<h2 id="balcony-solar">'); end = HTML.index('<h2 id="s7">')
    section = HTML[start:end]
    for phrase in ('equipment-only', 'remaining allowance', 'five-year', 'inverter/batteries', 'continued operation',
                   'no prior utility approval', 'whole-meter load', 'before settlement', 'not an annual forecast',
                   'eligible grid imports', 'Monthly NEM netting', 'zero rooftop recharge', 'Charging power and duration feasibility'):
        assert phrase.lower() in section.lower(), phrase
    for phrase in ('separate storage alternatives', 'supported appliance, transfer or home-storage connection',
                   'neither SB 868 receptacle-PV qualification', 'Battery-only SB 868 qualification remains undetermined',
                   '1.2 kW aggregate AC limit applies per dwelling', 'More battery capacity extends duration',
                   '5% real discount, 1% annual savings decline'):
        assert phrase in section, phrase
    for text in ('index.html','report-template.html'):
        doc = (ROOT/text).read_text()
        assert doc.index('id="balcony-decision-results"') > doc.index('<h2 id="s6">')
        assert doc.index('id="balcony-decision-results"') < doc.index('<h2 id="s7">')
        assert 'data-key=' not in doc and 'data-id=' not in doc
        new_tables = {'balcony-decision-results','balcony-operating-results','balcony-equipment-results',
                      'balcony-ownership-results','balcony-monthly-results','balcony-evening-results'}
        assert new_tables <= set(_BalconyTables.read(doc).tables)
    return 'common tracks, equipment-only residuals, negative budgets, all months and decisive visible conditions stay explicit'


def case_balcony_charts_keep_source_profiles_matched_savings_and_access():
    """Check the shipped chart payload independently of its projection helper."""
    study = json.loads((ROOT / "data/portable_solar_storage.json").read_text())
    marker = HTML.index('balcony:', HTML.index('const D =')) + len('balcony:')
    drawn, _ = json.JSONDecoder().raw_decode(HTML[marker:])
    assert drawn['schema_version'] == 1
    assert drawn['profiles'] == study['chart_data']['profiles']
    assert len(drawn['profiles']) == 12
    assert drawn['basis'] == study['chart_data']['basis']
    costs = {r['scenario_id']: r for r in study['financial_sensitivities']['incremental_complete_cost_sensitivities']}
    bills = {r['id']: r['bill'] for r in study['scenarios']}
    bills['post_free_fix'] = study['baseline']['post_behavior']
    months = drawn['months']
    assert [m['id'] for m in months] == sorted(bills['post_free_fix']['monthly'])
    assert [m['partial'] for m in months] == [True] + [False] * 11 + [True]
    assert all(m['label'].endswith('*') == m['partial'] for m in months)
    expected_baselines = {'0':'post_free_fix', '13.5':'large_13.5kwh_11.5kw', '27':'large_27kwh_11.5kw'}
    for home, selected in drawn['home_storage'].items():
        baseline = expected_baselines[home]
        assert selected['baseline_id'] == selected['hourly']['baseline'] == baseline
        expected_hourly = ({'baseline':'post_free_fix', 'panels':'pv_0.8kw_zero_credit',
                            'portable':'battery_power_0.8kw', 'combined':'combined_0.8kw_zero_credit'}
                           if home == '0' else {'baseline':baseline,
                            'panels':f'home_{home}kwh_pv_0.8kw_zero_credit',
                            'portable':f'home_{home}kwh_small_0.8kw_home_first',
                            'combined':f'home_{home}kwh_combined_0.8kw_zero_credit_home_first'})
        assert selected['hourly'] == expected_hourly
        for purchase, treatments in selected['purchases'].items():
            for treatment, row in treatments.items():
                source = costs[row['scenario_id']]
                assert row['baseline_id'] == baseline
                for key in ('scenario_id','baseline_id','incremental_savings_usd','cost_basis','economics','cost_sensitivities'):
                    assert row[key] == source[key], (home,purchase,treatment,key)
                for i, month in enumerate(months):
                    before = bills[baseline]['monthly'][month['id']]['total_usd']
                    after = bills[row['scenario_id']]['monthly'][month['id']]['total_usd']
                    assert row['monthly_before_total_usd'][i] == before
                    assert row['monthly_after_total_usd'][i] == after
                    assert abs(row['monthly_savings_usd'][i] - (before - after)) < .000002
                if treatment == 'zero_credit':
                    assert selected['hourly'][purchase] == row['scenario_id']
    reader = _BalconyTables.read(HTML)
    default = drawn['home_storage']['0']
    rows = reader.tables['balcony-hourly-source'][1:]
    assert len(rows) == 24
    for hour, (_, cells) in enumerate(rows):
        expected = [f'{hour}:00'] + [f"{drawn['profiles'][default['hourly'][key]]['seasons']['S'][metric][hour]:.3f}"
                  for key in ('baseline','panels','portable','combined') for metric in ('imports_avg_kw','physical_exports_avg_kw')]
        assert cells == expected
    for i, (_, cells) in enumerate(reader.tables['balcony-monthly-source'][1:]):
        assert cells == [months[i]['label']] + [_balcony_expected_money(default['purchases']['combined'][t]['monthly_savings_usd'][i],2) for t in ('zero_credit','credited')]
    for i, (_, cells) in enumerate(reader.tables['balcony-payback-source'][1:]):
        points = [default['purchases']['combined'][t]['cost_sensitivities'][i] for t in ('zero_credit','credited')]
        assert cells == [_balcony_expected_money(points[0]['installed_cost_usd'],2)] + [f"{p['simple_payback_years']:.2f} yr" for p in points]
    for doc in (HTML,TEMPLATE_HTML):
        for chart in ('balcony-imports','balcony-exports','balcony-monthly-chart','balcony-payback'):
            assert len(re.findall(r'<canvas id="'+chart+r'"[^>]+role="img"[^>]+aria-describedby=',doc)) == 1
        for control in ('balcony-home','balcony-season','balcony-purchase'):
            assert f'<label for="{control}">' in doc and f'<select id="{control}">' in doc
        assert '<noscript>' in doc and 'balcony-chart-records' in doc
        assert '1.2 kW legal maximum' in doc and '0.8 kW shared output cap' in doc
        assert "document.getElementById(monthly),{type:'bar'" in doc
        assert "beginAtZero:true,grid:{color:c=>c.tick.value===0" in doc
        assert "y:p.simple_payback_years" in doc and "spanGaps:false" in doc
        question = 'Will balcony solar save additional money, is the complete purchase worthwhile, and how long is its payback?'
        assert '<ol class="hang" start="11">' in doc and question in doc
        assert doc.index('<h2 id="s3">') < doc.index('<h2 id="s4">') < doc.index('<h2 id="s5">')
        assert doc.index('id="balcony-decision-results"') < doc.index('<h2 id="s7">')
    assert 'balcony:/* matched balcony chart data */null' in TEMPLATE_HTML
    return 'all twelve hourly sources, twelve financial cases, default fallback tables, eleven questions and chart access agree'


CASES = [
    case_balcony_charts_keep_source_profiles_matched_savings_and_access,
    case_decision_depth_views_keep_cost_basis_months_and_tracks,
    case_balcony_answer_is_basic_and_every_new_table_matches_complete_bills,
    case_original_questions_remain_visible_above_the_bottom_line,
    case_purchase_and_existing_studies_keep_their_evidence_limits,
    case_rate_source_inventory_keeps_every_source_across_its_split,
    case_prestaging_paragraph_says_what_is_measured_and_what_is_assumed,
    case_mid_card_dsgs_bullet_keeps_its_non_annual_qualifiers,
    case_export_netting_definition_is_stated_once,
    case_periods_chart_matches_its_artifact,
    case_monthly_series_match_their_artifact,
    case_hourly_profiles_match_their_artifact,
    case_the_policy_table_marks_the_published_row_and_prints_its_figures,
    case_battery_chart_series_match_their_artifacts,
    case_carb_chart_matches_its_artifact,
    case_spread_chart_series_match_their_artifact,
    case_every_lazy_chart_id_resolves_to_a_unique_canvas,
    case_headline_figures_present_and_stale_ones_absent,
    case_chart_and_dispatch_agree_on_non_super_off_peak,
    case_no_retired_holiday_discrepancy_note,
    case_report_import_and_export_totals_match_the_artifact,
    case_cca_cheaper_period_count_matches_the_artifact,
    case_cca_verdict_annualized_figure_matches_the_artifact,
    case_sizing_curve_table_matches_the_artifact_row_by_row,
    case_sizing_curve_knee_direction_is_not_reversed,
    case_optimality_gap_table_matches_the_artifact,
    case_tou_structure_stress_table_matches_the_artifact,
    case_dsgs_prestaged_sensitivity_matches_the_artifact,
    case_heat_pump_conversion_section_matches_the_artifact,
    case_all_electric_paragraph_furnace_savings_matches_the_artifact,
    case_all_electric_endgame_section_matches_the_artifact,
    case_monte_carlo_paragraph_matches_uncertainty_results,
    case_backup_endurance_table_matches_the_artifact,
    case_battery_plan_matrix_table_matches_the_artifact,
    case_plan_and_battery_margins_match_their_artifacts,
    case_battery_hardware_sizing_table_matches_battery_sim_artifact,
    case_bill_decomposition_finding_matches_the_artifact,
    case_carbon_dispatch_tradeoff_paragraph_matches_the_artifact,
    case_tornado_battery_sensitivity_matches_extended_results,
    case_ev_fleet_fuel_cost_matches_extended_results,
    case_gas_hdd_decomposition_matches_extended_results,
    case_nbt_flat_credit_sensitivity_matches_the_artifacts,
    case_extra_results_cleaning_cadence_matches_the_artifact,
    case_extra_results_trueup_ledger_matches_the_artifact,
    case_night_floor_section_matches_the_artifact,
    case_all_three_sections_price_the_always_on_load_the_same_way,
    case_away_days_finding_matches_the_artifact,
    case_gross_import_decomposition_section_matches_the_artifact,
    case_irreducible_bill_figures_match_the_artifact,
    case_lifetime_payback_recovered_figures_match_the_artifact,
    case_nem3_grandfathering_section_matches_the_artifact,
    case_reprice_by_vintage_note_matches_the_artifact,
    case_soiling_annual_economics_matches_the_artifact,
    case_soiling_rate_bracket_matches_the_token_that_renders_it,
    case_cleaning_effect_heading_matches_the_sections_own_conclusion,
    case_cleaning_heading_is_the_templates_h3_line_rendered,
    case_s0_free_win_card_is_the_templates_card_line_rendered,
    case_ev_fix_savings_100_and_80_render_bare_in_every_prose_site,
    case_s0_battery_clause_renders_both_battery_savings_bare,
    case_cleaning_heading_and_gain_describe_the_same_event,
    case_cleaned_ratio_row_is_the_templates_row_rendered,
    case_control_year_rows_render_the_generators_no_cleaning_label,
    case_sec12_teaser_is_rendered_verbatim,
    case_chart_title_periods_matches_its_token,
    case_cleaning_gain_is_not_determined_when_no_entry_matches,
    case_cleaning_gain_follows_the_artifacts_own_not_determined_status,
    case_cleaning_gain_is_not_determined_when_two_entries_share_the_date,
    case_weather_regression_paragraph_matches_the_artifact,
    case_s2_key_architectural_fact_matches_the_artifacts,
    case_s2_key_architectural_fact_is_token_rendered,
    case_s2_export_timing_note_formula_is_blocklist_guarded,
    case_s8_more_panels_timing_matches_the_artifacts,
    case_s8_export_value_is_published_as_a_bounded_range,
    case_s8_export_period_split_matches_the_profiles,
    case_the_template_prices_no_added_capacity_and_needs_no_gap_token_in_s8,
    case_s0_expansion_cap_matches_the_s8_one,
    case_the_added_capacity_guard_rejects_the_defect_and_accepts_a_priced_install,
    case_s8_expansion_verdict_rests_on_the_cap_and_the_grandfathering,
    case_expansion_qualification_rejects_known_headroom_and_automatic_loss,
    case_numeric_expansion_limit_paraphrases_fail_both_publication_checks,
    case_s8_specific_yield_matches_the_token_rendered_one,
    case_s0_more_solar_bullet_keeps_the_two_shares_apart,
    case_the_midday_share_weights_each_hour_by_its_real_interval_count,
    case_the_referent_guard_rejects_every_paraphrase_of_the_timing_claim,
    case_the_referent_guard_reads_across_a_sentence_boundary,
    case_the_referent_guard_reads_a_percentage_only_when_it_is_unambiguous,
    case_the_s2_verdict_locator_tolerates_inline_markup,
    case_every_h2_section_opens_with_exactly_one_conclusion_line,
    case_basic_tier_verdict_lines_stay_inside_the_density_cap,
    case_the_two_structural_guards_reject_the_defects_they_exist_to_catch,
    case_midday_vs_overnight_carbon_ratio_is_one_comparison_in_both_documents,
    case_whole_home_load_names_both_derivations_and_states_their_gap,
    case_degradation_naive_band_contains_every_estimator_it_is_built_from,
    case_every_on_peak_bracket_on_the_page_is_the_rates_one,
    case_glossary_figures_match_the_artifacts_that_derive_them,
    case_template_fixed_prose_lines_all_appear_in_the_published_page,
    case_ranking_scale_selectors_match_report_requirements,
    case_live_template_markup_never_names_a_free_fix_the_household_lacks,
    case_the_free_fix_naming_guard_rejects_the_claims_it_exists_to_catch,
    case_the_fixed_prose_guard_rejects_the_drift_it_exists_to_catch,
    case_every_published_export_figure_names_its_treatment,
    case_stored_kwh_costs_match_the_dispatch_artifact,
    case_the_high_card_never_denies_the_saving_its_own_bullet_states,
    case_a_household_with_no_gas_skips_that_case_and_still_exits_zero,
]



def case_named_equipment_tables_match_their_cost_and_panel_denominators():
    data = json.loads((ROOT / 'data/portable_equipment.json').read_text())
    reader = _BalconyTables.read(HTML)
    rows = [(a,c) for a,c in reader.tables['balcony-named-results'] if 'data-equipment' in a]
    assert len(rows) == len(data['costs']['rows']) == 8
    for (attrs,cells), basket in zip(rows, data['costs']['rows']):
        assert attrs['data-equipment'] == basket['id']
        low, high = basket['cases']
        assert cells[:4] == [basket['name'], f"{basket['nominal_capacity_kwh']:g} kWh",
                            f"{low['pv_dc_kw']:g} kW DC",
                            _balcony_expected_money(low['price_sensitivities'][0]['equipment_panel_freight_subtotal_usd'])]
        for i, item in enumerate((low, high)):
            subtotal = item['price_sensitivities'][0]['equipment_panel_freight_subtotal_usd']
            assert cells[4 + i * 2:6 + i * 2] == [_balcony_expected_money(item['annual_savings_usd']),
                f"{subtotal / item['annual_savings_usd']:.2f} yr"]
    panel_rows = [(a,c) for a,c in reader.tables['balcony-panel-results'] if 'data-source-case' in a]
    source_cases = {row['id']: row for row in data['cases']}
    items = [(r,item) for r in data['costs']['rows'] for item in r['cases']]
    assert len(panel_rows) == len(items) == 16
    for (attrs,cells), (row,item) in zip(panel_rows,items):
        before = source_cases[attrs['data-baseline']]
        after = source_cases[attrs['data-source-case']]
        saving = after['summary']['annual_savings_usd'] - before['summary']['annual_savings_usd']
        assert before['pv_dc_kw'] == 0 and before['battery']['capacity_kwh'] == after['battery']['capacity_kwh']
        assert cells[2:] == [_balcony_expected_money(before['summary']['annual_savings_usd']),
                             _balcony_expected_money(saving), _balcony_expected_money(item['panel_increment_cost_usd']),
                             f"{item['panel_increment_cost_usd'] / saving:.2f} yr"]
        if row['id'] == 'balco_260_bundle':
            assert after['pv_dc_kw'] == 1.8
            assert item['price_sensitivities'][0]['common_us_panel_freight_usd'] == 0
    named = HTML[HTML.index('id="balcony-named-equipment"'):HTML.index('id="balcony-generic-heading"')]
    assert 'not measured balcony placement' in named and 'no separate NEM home battery' in named
    for doc in (HTML, TEMPLATE_HTML):
        assert 'charts explain joint operation; they do not plot the named product cases' in doc
        assert 'European products provide cost and design proxies for future US equivalents' in doc
    return 'all named costs and panel-only returns match their own cases; chart bases remain separate'


CASES.append(case_named_equipment_tables_match_their_cost_and_panel_denominators)


# ---------------------------------------------------------------------------
# ISSUE #321: FIGURES AND LIMITS THE PAGE STATES BESIDE ITS HEADLINES.
#
# Each expectation below is built here from the committed artifact, with this
# file's own formatting, and never through report_tokens.py. A page that
# drops a limit, or keeps a figure its artifact no longer holds, fails.
# ---------------------------------------------------------------------------
def _data(name):
    return json.loads((ROOT / "data" / name).read_text())


def _long_date(iso):
    d = dt.date.fromisoformat(iso.split(" ")[0])
    return f"{calendar.month_name[d.month]} {d.day}, {d.year}"


def _signed_cents(v):
    return f"+${v:,.2f}" if v > 0 else (f"−${-v:,.2f}" if v < 0 else "$0.00")


def _issue_321_expectations():
    """[(what, sentence fragment the page must carry)]."""
    out = []
    # -- battery NPV (finding 9)
    mc = _data("deep_results.json")["monte_carlo"]
    out.append(("Monte Carlo median NPV",
                f"Median ten-year NPV at a 4% discount is +${mc['npv10_at_4pct_median']:,}."))
    out.append(("Monte Carlo attribution",
                "The simulation varies only escalation, fade and installed price"))
    # -- Powerwall site limit (finding 1)
    pk = _data("package_results.json")
    site, mid = pk["site_constraints"], pk["packages"]["MID"]
    assert site["interconnection_verdict"].startswith("FAILS"), site["interconnection_verdict"]
    assert site["installed_payback_status"] == "not_determined"
    assert sorted(site["panel_tests_failed"]) == ["busbar_120_percent_ampacity_leg",
                                                  "sum_of_breakers_rule"]
    assert site["panel_tests_not_determined"] == ["busbar_120_percent_position_leg"]
    assert site["alternative_connections_priced"] is False
    count = {4: "four"}[len(site["alternative_connections"])]
    out.append(("site limit",
                "The modeled load-side connection fails this panel as it stands. Installed "
                "payback is not determined until a supported connection has a quote."))
    out.append(("site limit detail",
                f"The {site['backfeed_breaker_a']:g} A battery breaker is "
                f"{site['busbar_backfeed_shortfall_a']:g} A over the 120% busbar allowance of "
                "this panel, and the sum-of-breakers test also fails. The breaker-position "
                f"test is not determined. The record lists {count} alternative connections "
                "and prices none."))
    basis = mid["payback_load_basis"]
    assert basis["battery_alone_payback_evening_only_yr"] == "baseline_load_before_free_fix"
    assert mid["dispatch_policy_comparison"]["evening_only_payback_after_free_fix_yr"] is None
    out.append(("evening-only basis",
                f"Evening-only dispatch takes about {mid['battery_alone_payback_evening_only_yr']} "
                "years on the load before the free change, so it compares with "
                f"{mid['battery_alone_payback_yr']} years, not "
                f"{mid['battery_alone_payback_post_fix_yr']}. Its payback after the free change "
                "is not determined."))
    # -- tariff stress (finding 2)
    st = _data("tou_structure_stress.json")
    assert st["settlement_modeled"] is False
    assert st["scenarios_with_balance_below_fixed_charge"] == ["midday_sop_narrowed"]
    sc = st["scenarios"]
    mid_sc = sc["midday_sop_narrowed"]
    out.append(("stress column label",
                "<th>Change in signed annual credit balance before settlement (negative = lower)</th>"))
    out.append(("stress negative balance",
                "the implied post-package balance is "
                f"−${-mid_sc['post_package_signed_balance_usd']:,.2f}. That is "
                f"${-mid_sc['post_package_balance_minus_fixed_charge_usd']:,.2f} below the "
                f"${st['annual_fixed_charge_usd']:,.2f} annual fixed charge, so it is not a "
                "payable bill; the settled amount is not determined."))
    # Every scenario whose balance stays above the fixed charge, in artifact
    # order, under this file's own short names for them.
    names = {"onpeak_widened": "widened", "onpeak_shifted_later": "later",
             "summer_extended": "summer-extension"}
    above = [k for k in sc if not sc[k]["post_package_balance_below_fixed_charge"]]
    assert above == list(names), above
    amounts = [f"${sc[k]['post_package_signed_balance_usd']:,.2f}" for k in above]
    out.append(("stress other balances",
                f"The {names[above[0]]}, {names[above[1]]} and {names[above[2]]} cases leave "
                f"balances of {amounts[0]}, {amounts[1]} and {amounts[2]}, above that charge."))
    out.append(("stress quantity label",
                "<p>Each figure is a change in the signed annual credit balance before "
                "settlement. None is a payable bill or a payable-bill reduction. In the "
                "narrowed-midday case,"))
    assert st["monthly_balances_summed"] == 13
    out.append(("stress deltas",
                f"lowers the balance by ${-sc['onpeak_widened']['total_package_impact_usd']:,.2f}/yr; "
                "narrowing midday super-off-peak lowers it by "
                f"${-mid_sc['total_package_impact_usd']:,.2f}/yr."))
    # -- grandfathering (finding 3)
    nem = _data("nem3_grandfathering.json")
    rng = nem["grandfathering_value_range_usd_per_yr"]
    assert nem["settlement_modeled"] is False and nem["settled_value"] == "not_determined"
    assert rng["range_sources_count"] == 1
    bracket = f"${rng['low']:,.2f}–${rng['high']:,.2f}/yr"
    out.append(("grandfathering label, section 0", f"a pre-settlement scenario value of {bracket}"))
    out.append(("grandfathering label, section 8", f"at a pre-settlement {bracket}"))
    out.append(("grandfathering label, section 13 heading",
                f"grandfathering value before settlement: {bracket}"))
    out.append(("grandfathering range source",
                f"The ${rng['range_width_usd_per_yr']:,.2f} width of the range has one source"))
    out.append(("grandfathering settlement limit",
                "are not modeled, so the settled value is not determined."))
    cca = _data("cca_bundled_counterfactual.json")["direction_a_cca_repriced_at_bundled"]
    out.append(("CCA excluded credits",
                f"It excludes ${-cca['excluded_net_export_cca_credit_usd']:,.2f} of CEA export "
                f"credits in {cca['excluded_net_export_cells']} net-export cells and "
                f"${-cca['excluded_mixed_sign_cca_usd']:,.2f} in "
                f"{cca['excluded_mixed_sign_cells']} mixed-sign cells"))
    # -- EV shift (finding 5)
    br = _data("behavior_rebuild.json")
    if not br["detection"].get("not_applicable"):
        a, b, c = (br["scenario_assumptions"][k] for k in "abc")
        for s in (a, b):
            assert s["kind"] == "compliance scenario"
            assert s["trip_deadline_enforced"] is False
            assert s["vehicle_availability_modeled"] is False
        assert b["selection"] == "single seeded draw" and b["selection_draws_run"] == 1
        assert c["movable_share_basis"] == "assumed" and c["appliances_identified"] is False
        da, db = a["shift_delay"], b["shift_delay"]
        hours = da["delay_hours_per_kwh"]
        window = f"{_long_date(br['window']['start'])} to {_long_date(br['window']['end'])}"
        out += [
            ("EV compliance label",
             "Both figures are compliance scenarios. The model applies the charger power cap "
             "and conserves energy; it applies no trip deadline and no vehicle-availability check."),
            ("EV sessions moved",
             f"The full case moves {da['kwh_moved']:,.1f} kWh held by {da['pools_moved']} of the "
             f"{a['sessions_detected']} sessions."),
            ("EV delay distribution",
             f"has a median of {hours['median']:g} hours, a 90th percentile of {hours['p90']:g} "
             f"and a maximum of {hours['max']:g}."),
            ("EV long delays",
             f"It places {da['kwh_delayed_over_12h']:,.1f} kWh more than 12 hours later and "
             f"{da['kwh_delayed_over_24h']:,.1f} kWh more than 24 hours later."),
            ("EV backward placement",
             f"places {da['kwh_placed_earlier_than_source']:,.1f} kWh earlier than its source."),
            ("EV seeded draw",
             f"It selects {b['sessions_selected']} of the {b['sessions_detected']} sessions, and "
             f"{db['pools_moved']} of them hold the {db['kwh_moved']:,.1f} kWh it moves."),
            ("house-load assumed share",
             f"The {c['movable_share'] * 100:g}% house-load case moves "
             f"{c['house_shift_delay']['kwh_moved']:,.1f} kWh on an assumed share, with no "
             "appliance identified."),
            ("session-count window",
             f"{br['detection']['sessions']} charging sessions and "
             f"{br['detection']['ev_kwh_total']:,.0f} kWh across the model window, {window}."),
        ]
    billed = br["baseline"]["actual_billed_window"]
    assert billed["same_window_as_model"] is False
    bill_window = f"{_long_date(billed['start'])}–{_long_date(billed['end'])}"
    actual = f"${br['baseline']['actual_billed']:,}"
    out += [
        ("actual bill window, card", f"from a complete {billed['days']}-day bill audit, {bill_window}</div>"),
        ("actual bill window, section 4", f"the actual {actual}/yr bill for {bill_window}."),
        ("actual bill window, section 7", f"complete {billed['days']}-day audit, {bill_window}.</b>"),
        ("actual bill window, free package", f"The {actual} actual covers {bill_window}, a different window"),
        ("actual bill window, storage package",
         f"The {actual} actual covers a different window, {bill_window}, and is not directly comparable"),
        ("actual bill window, package math", f"the {actual} bill total for {bill_window} in"),
        ("actual bill window, bill validation", f"total {actual} for {bill_window} ("),
    ]
    # -- electrification on one price basis (finding 10)
    hp = _data("heat_pump_conversion.json")
    endgame = _data("all_electric_endgame.json")
    if hp.get("applicable") is False or endgame.get("applicable") is False:
        # household.has_gas is false: both generators publish a stub, and the
        # electrification section does not apply to this household.
        return out + _issue_321_ledger_production_and_plan_expectations()
    matched = hp["payback_matched_june2026_basis"]
    assert hp["price_basis"]["matched_june2026_basis"]["single_rate_vintage"] is True
    nets = [matched[k]["annual_net_savings_usd"] for k in ("central_3.5", "high_4.2", "low_2.8")]
    flips = [k for k in matched if matched[k]["net_savings_sign_changes_vs_published_basis"]]
    assert flips == ["low_2.8"], flips
    gas = hp["gas_savings_annual_usd_matched_june2026_basis"]
    eg = endgame["matched_june2026_basis"]
    joint = eg["complete_transition_payback"]
    out += [
        ("mixed price basis",
         "Electricity uses June 1, 2026 rates, so the published results mix rate dates."),
        ("matched gas saving", f"the same gas costs ${gas:,.2f}/yr."),
        ("matched furnace net savings",
         f"with ${gas:,.2f} of avoided gas, the same cases give {_signed_cents(nets[0])}/yr at "
         f"COP 3.5, {_signed_cents(nets[1])}/yr at COP 4.2, and {_signed_cents(nets[2])}/yr at "
         "COP 2.8. The COP 2.8 case changes sign."),
        ("matched basis limitation",
         "That basis applies one June 2026 gas price to therms burned mostly in winter. It is "
         "not a forecast"),
        ("matched furnace paybacks",
         "On the matched June 2026 basis they are "
         f"{matched['central_3.5']['standalone']['payback_years']} and "
         f"{matched['central_3.5']['marginal_over_ac_replacement']['payback_years']} years."),
        ("matched standalone payback of the last appliance",
         "meter release adds $0. On the matched June 2026 basis it is "
         f"{matched['central_3.5']['standalone']['payback_years']} years."),
        ("matched joint result",
         "On the matched June 2026 basis the joint saving is "
         f"${joint['combined_annual_net_savings_usd']:,.2f}/yr and the payback "
         f"{joint['payback_years']} years; the standalone payback ranking is unchanged."),
        ("matched naive sum",
         f"On the matched basis the sum is ${eg['water_heater']['annual_net_savings_usd']:,.2f} "
         f"plus ${eg['furnace_central_cop_3_5']['annual_net_savings_usd']:,.2f}, or "
         f"${joint['naive_summed_annual_net_savings_usd']:,.2f}/yr, and the overlap is "
         f"${eg['tier_interaction_overstatement_usd']:,.2f}/yr."),
    ]
    assert eg["standalone_payback_ranking_changes_vs_published_basis"] is False
    for basis in (endgame["sequencing_and_paybacks"], eg):
        assert basis["installation_order"] == "not_determined", basis["installation_order"]
        assert basis["sequenced_step_paybacks"]["installation_order"] == "not_determined"
    out += [(what, htmlmod.escape(text)) for what, text in
            _schedule_payback_expectations_321(hp) + _gas_period_expectations_321()]
    return out + _issue_321_ledger_production_and_plan_expectations()


_COP_LABELS_321 = (("central_3.5", "3.5"), ("high_4.2", "4.2"), ("low_2.8", "2.8"))
_SCHEDULE_LABELS_321 = (("uniform", "uniform"), ("off_peak", "super-off-peak"),
                        ("on_peak", "on-peak"))


def _schedule_payback_expectations_321(hp):
    """The furnace payback over EVERY published schedule case (issue #321,
    review 4 finding 1), rebuilt here from the avoided gas, each case's own
    electricity increase and the two install costs. Nothing is read from the
    generator's payback_by_schedule_case or its shortest-payback summary:

        net = avoided gas - added electricity      payback = install / net
        within the useful life when payback <= npv_horizon_years"""
    life = hp["npv_horizon_years"]
    electric = hp["electric_cost_by_scenario"]
    over_ac = hp["install_cost"]["marginal_over_ac_replacement_usd"]
    standalone = hp["install_cost"]["standalone_usd"]
    out = []
    for label, gas, lead in (
            ("published", hp["gas_savings_annual_usd"],
             "Simple payback depends on the heating schedule."),
            ("matched", hp["gas_savings_annual_usd_matched_june2026_basis"],
             "On the matched June 2026 basis the same cases give these paybacks.")):
        cases = []
        for cop, cop_label in _COP_LABELS_321:
            for schedule, schedule_label in _SCHEDULE_LABELS_321:
                cents = round(gas * 100) - round(
                    electric[cop][schedule]["electric_cost_increase_usd"] * 100)
                cases.append((cop_label, schedule, schedule_label, cents / 100))
        paying = [c for c in cases if c[3] > 0]
        within = [c for c in paying if over_ac / c[3] <= life]
        assert within, f"{label}: the page names within-life cases and the figures give none"
        assert all(c[1] == "off_peak" for c in within), (label, within)
        verb = "repays" if len(within) == 1 else "repay"
        named = _and_321([f"{c[0]} ({over_ac / c[3]:.1f} years)" for c in within])
        out.append((f"{label} schedule cases within the useful life",
                    f"Of the {len(cases)} published schedule cases, {len(within)} {verb} "
                    f"that cost within {life} years: the super-off-peak schedule at COP "
                    f"{named}."))
        uniform = min((c for c in paying if c[1] == "uniform"), key=lambda c: over_ac / c[3])
        assert over_ac / uniform[3] > life, (label, uniform)
        out.append((f"{label} uniform-schedule result",
                    f"{lead} On the ${over_ac:,} extra cost over an AC replacement, the "
                    f"shortest uniform-schedule payback is {over_ac / uniform[3]:.1f} years, "
                    f"at COP {uniform[0]}, longer than the study's {life}-year useful life."))
        assert not [c for c in paying if standalone / c[3] <= life], label
        best = min(paying, key=lambda c: standalone / c[3])
        out.append((f"{label} standalone cost",
                    f"No published schedule case repays that cost within {life} years; the "
                    f"shortest payback is {standalone / best[3]:.1f} years, on the "
                    f"{best[2]} schedule at COP {best[0]}."))
        none = [c for c in cases if c[3] <= 0]
        out.append((f"{label} cases with no payback",
                    f"With no positive saving, {len(none)} have no payback:"))
    # The net present values belong to the schedule they were computed on.
    by_case = hp["payback_by_schedule_case"]
    pairs = [(label, by_case[cop]["uniform"]["marginal_over_ac_replacement"]["npv"])
             for cop, label in _COP_LABELS_321]
    assert all(v < 0 for _l, npv in pairs for v in npv.values())
    out.append(("uniform-schedule NPV",
                f"Over the study's {life}-year useful life, the uniform-schedule net present "
                f"value of the ${over_ac:,} extra cost over an AC replacement is negative at "
                "every COP. At 4% and 5% discount rates it is "
                + _and_321([f"−${-npv['4pct']:,} and −${-npv['5pct']:,} at COP {label}"
                            for label, npv in pairs]) + "."))
    return out


def _gas_period_expectations_321():
    """Gas use under two period kinds (review 4 finding 16), read from the two
    public tables, never from the generator's summary of them: statement
    periods from data/gas_bill_summary.csv, calendar months from
    data/gas_monthly_therms.csv."""
    with open(ROOT / "data" / "gas_bill_summary.csv", newline="") as f:
        statements = sorted(((float(r["therms"]), float(r["total_gas_service"]))
                             for r in csv.DictReader(f)), reverse=True)
    with open(ROOT / "data" / "gas_monthly_therms.csv", newline="") as f:
        months = [(r["month"], float(r["therms"])) for r in csv.DictReader(f)]
    kinds = _data("all_electric_endgame.json")["gas_usage_by_period_kind"]
    partial = kinds["calendar_month_meter_therms"]["partial_months"]
    # The first and last rows of the monthly table are part months of readings.
    assert partial == [months[0][0], months[-1][0]], partial
    complete = sorted(months[1:-1], key=lambda m: -m[1])

    def month(iso):
        return f"{calendar.month_name[int(iso[5:7])]} {iso[:4]}"

    (hi, hi_usd), (second, second_usd), (lo, lo_usd) = statements[0], statements[1], statements[-1]
    return [
        ("gas statement periods",
         f"The {len(statements)} statements in the annual gas baseline bill "
         f"{sum(t for t, _u in statements):g} therms and "
         f"${sum(round(u * 100) for _t, u in statements) / 100:,.2f}. A statement period is "
         "the printed service period, which differs from a calendar month. The lowest "
         f"statement period bills {lo:g} therms (${lo_usd:,.2f}); the two highest bill "
         f"{hi:g} therms (${hi_usd:,.2f}) and {second:g} therms (${second_usd:,.2f})."),
        ("gas calendar months",
         "Summed by calendar month, the daily meter readings total "
         f"{sum(round(t * 10) for _m, t in months) / 10:,.1f} therms, including "
         f"{len(partial)} partial months. Across the {len(complete)} complete months they "
         f"run from {complete[-1][1]:.1f} therms in {month(complete[-1][0])} to "
         f"{complete[0][1]:.1f} in {month(complete[0][0])} and {complete[1][1]:.1f} in "
         f"{month(complete[1][0])}. Statement dollars belong with statement therms."),
    ]


def _issue_321_ledger_production_and_plan_expectations():
    out = []
    # -- bill corpus counts and the export's zero rows (finding 7)
    mode = _data("bill_decomposition.json")["billing_mode"]
    finding = mode["finding"]
    out.append(("deferral count",
                f"Each of the other {finding['statements_accruing']} contains a deferral sentence"))
    out.append(("export reconciliation count",
                f"All {finding['statements_scanned']} statements reconcile to that export with a "
                f"${mode['billing_history_export_reconciliation']['max_abs_residual_usd']:,.2f} difference"))
    changed = finding["what_changed_and_when"]["the_presentation_changed_on"]
    early = [r for r in mode["billing_history_export_reconciliation"]["rows"]
             if r["statement_date"] < changed]
    nonzero = [r for r in early if r["export_current_charges_usd"] != 0]
    assert len(nonzero) == 1, f"the page names one nonzero early export row; found {nonzero}"
    row = nonzero[0]
    assert row["export_current_charges_usd"] == row["california_climate_credit_usd"]
    out.append(("export zero rows",
                f"every statement through {_long_date(early[-1]['statement_date'])}, with one "
                f"exception. The {_long_date(row['statement_date'])} row shows "
                f"−${-row['export_current_charges_usd']:,.2f}, that statement's California "
                "Climate Credit."))
    # -- archived ledger (finding 11)
    tu = _data("extra_results.json")["provenance"]
    assert tu["keys"]["trueup"]["kind"] == "archived_record"
    assert tu["trueup_arithmetic_check"]["equals_archived_net"] is True
    out.append(("archived ledger",
                "ledger amounts are arithmetically consistent: $1,005.31 charges less $492.91 "
                f"credits equals ${tu['trueup_arithmetic_check']['charges_minus_credits_usd']:,.2f}. "
                "They are an archived record; no committed bill artifact reproduces them."))
    # -- production sources (finding 12)
    spread = _data("uncertainty_results.json")["inputs"]["production_measurement_spread"]
    assert spread["stats"]["source_independence"] == "not determined"
    assert spread["stats"]["prod_sigma_status"].startswith("assumed sensitivity")
    out.append(("assumed production sensitivity",
                "an assumed production sensitivity. That sensitivity uses a standard deviation of "
                f"{spread['sd'] * 100:.2f}%, the one annual difference between the PVOutput and "
                "Enphase totals; it is not a measured error distribution, and the independence "
                "of the two series is not determined."))
    # -- plan tool agreement (finding 6). The tool column is read off this
    # page's own section 3 table, the plan totals off the artifact.
    with open(ROOT / "data" / "plan_results.csv", newline="") as f:
        bundled = {r["plan"]: float(r["total"]) for r in csv.DictReader(f)
                   if r["provider"] == "SDGE"}
    tool = {}
    for plan, cell in re.findall(r"<tr[^>]*><td>([A-Z0-9-]+)[^<]*</td>(?:<td>[^<]*</td>){3}"
                                 r"<td>\$([\d,]+\.\d\d)",
                                 HTML[HTML.index('<h2 id="s3">'):HTML.index('<h2 id="s4">')]):
        tool[plan] = float(cell.replace(",", ""))
    assert len(tool) == 4, f"section 3 should print four tool totals, found {tool}"
    gaps = [bundled[p] / tool[p] - 1 for p in tool]
    assert min(gaps) > 0
    assert sorted(tool, key=tool.get) == sorted(tool, key=bundled.get), "tool and model rank differently"
    span = f"{min(gaps) * 100:.1f}% to {max(gaps) * 100:.1f}% above the tool totals on the four overlapping plans"
    out.append(("plan tool gap, section 3", f"The modeled bundled totals are {span}; the cause "
                                            "of that difference is not determined."))
    out.append(("plan tool gap, section 1", f"modeled bundled totals are {span} ("))
    # -- plan-table netting statement. The identity is checked here on one
    # cell with round numbers, never with the generator's code: I = 10 kWh
    # imported, E = 4 kWh exported, rate r = 0.50, NBC n = 0.02.
    #   table method     I*r - E*(r - n)       = 5.00 - 1.92 = 3.08
    #   stated reading   (I - E)*(r - n) + I*n = 2.88 + 0.20 = 3.08
    #   wrong reading    (I - E)*r + I*n       = 3.00 + 0.20 = 3.20
    imp, exp, rate, nbc = 10, 4, 0.50, 0.02
    table_cents = round((imp * rate - exp * (rate - nbc)) * 100)
    assert table_cents == round(((imp - exp) * (rate - nbc) + imp * nbc) * 100) == 308
    assert round(((imp - exp) * rate + imp * nbc) * 100) == 320 != table_cents
    out.append(("plan-table netting statement",
                "This table's pricing therefore equals netting within each month and period at "
                "the rate excluding NBC, with NBC charged on every imported kWh."))
    providers = {r_["provider"] for r_ in csv.DictReader(
        open(ROOT / "data" / "plan_results.csv", newline=""))}
    assert providers == {"CEA", "SDGE"}, providers
    out.append(("plan-table generation columns",
                "The CEA column adds CEA generation and the Power Charge Indifference "
                "Adjustment (PCIA). The bundled column uses SDG&amp;E's bundled generation "
                "rate and carries no PCIA."))
    # -- what the storage comparison ranks (round 2, finding 5)
    matrix = _data("battery_plan_matrix.json")["plans"]
    count = {3: "three"}[len(matrix)]
    out.append(("storage ranking scope, section 4",
                f"among the {count} table-rate plans tested, the battery widens EV-TOU-5's lead"))
    out.append(("storage ranking scope, bill-derived engine",
                "The bill-derived engine prices only EV-TOU-5: it checks that plan's battery "
                "value and ranks no plan."))
    out.append(("storage ranking scope, section 0",
                f"With a battery, it stays cheapest among the {count} leading plans tested."))
    # -- the gap decomposition's opposite-sign fees (criterion 4)
    rv = _data("reprice_by_vintage.json")
    gap = rv["actual_total_sum"] - rv["native_window_total"]
    fees = rv["cip_adder_usd"] + rv["state_surcharge_tax_usd"]
    assert gap < 0 < fees, "the fees no longer act against the gap"
    assert rv["window_effect"] < 0 and rv["generation_tou_window_effect"] < 0
    out.append(("pricing-window share of the gap",
                f"A different pricing window explains about {rv['window_effect'] / gap * 100:.0f}%."))
    out.append(("generation difference, cause not isolated",
                f"A further {rv['generation_tou_window_effect'] / gap * 100:.0f}% is a "
                "billed-versus-modeled generation difference, including a delivery and PCIA "
                "netting term. Its cause is not isolated, and the share that TOU window shape "
                "causes is not determined."))
    out.append(("opposite-sign generation fees",
                f"Two small generation fees, about {fees / -gap * 100:.0f}% of the gap, act in "
                "the opposite direction."))
    out.append(("unmodeled generation charges, bill fact",
                "The model's CEA column uses these no-relief rates; two small billed generation "
                "charges have no model counterpart (below)."))
    # -- the archived charger comparison names its detector (round 2, finding 6)
    extra = _data("extra_results.json")
    clean = extra["ev_fleet"]["wall_charger_daily"]["clean_window_jul1_20"]
    recorded = extra["provenance"]["keys"]["ev_fleet"]["recorded_against_detector"]
    compared = extra["provenance"]["ev_fleet_detector_comparison"]
    assert compared["archived_record_matches_current_detector"] is False
    assert recorded["sessions"] != compared["current"]["sessions"]
    out.append(("archived charger comparison",
                f"An archived record compares {clean['charger_kwh']} kWh from the wall charger "
                f"with {clean['detector_kwh']} kWh from an earlier detector run of "
                f"{recorded['sessions']} sessions: {clean['agreement'] * 100:.1f}% aggregate "
                f"agreement, with daily correlation r = {clean['daily_correlation_r']}. Its "
                f"daily errors average {clean['mean_abs_daily_diff_kwh']} kWh. The record "
                "limits this comparison to its clean window and excludes later rows."))
    assert extra["ev_fleet"]["wall_charger_daily"]["tail_note"].strip()
    out.append(("current detector agreement",
                f"Agreement for the current {compared['current']['sessions']}-session detector "
                "is not determined."))
    # -- evening-only saving and its load (criterion 1)
    policy = _data("package_results.json")["packages"]["MID"]["dispatch_policy_comparison"]
    assert policy["load_basis"] == "baseline_load_before_free_fix"
    assert policy["evening_only_payback_after_free_fix_status"] == "not_determined"
    out.append(("evening-only saving load basis",
                f"Evening-only operation supplies the lower-saving policy case at "
                f"${policy['evening_only_save_yr']:,}/yr. That figure uses the load before the "
                "free EV change; the $2,378 uses the load after it. The evening-only saving "
                "after the change is not determined."))
    # -- the grandfathering reference keeps its settlement limit (criterion 3)
    nem = _data("nem3_grandfathering.json")
    out.append(("grandfathering reference, local limit",
                f"behind the ${nem['grandfathering_value_range_usd_per_yr']['low']:,.2f} "
                "grandfathering case. That figure is a pre-settlement scenario value; the "
                "settled value is not determined."))
    return out


# THE LIMIT GUARDS. A limit sentence that appears somewhere on the page does
# not show that it sits beside the figure it limits. Each guard below names
# its sites, finds each site's own block by structure, and holds this rule:
#
#   the limit is inside the block that states the figure, or inside the
#   block that immediately follows it.
#
# "Immediately follows" is used at three sites only, where the figure sits in
# a block the limit cannot join: the two token-owned verdict lines (the block
# after them) and the sizing table (the paragraph after the table). Every
# other site carries the limit itself. Each guard returns the names of the
# sites that fail, so the negative cases can remove the limit from ONE site
# in a copy of the page and require that site's name back.
_SITE_LIMIT_321 = ("The modeled load-side connection fails this panel as it stands. Installed "
                   "payback is not determined until a supported connection has a quote.")
_FREE_LIMIT_321 = ("The free-change saving is an unrestricted compliance scenario: the model "
                   "applies no trip deadline and no vehicle-availability check. The saving from "
                   "a specific charging schedule with actual departures is not determined.")


def _span_321(html, pattern, group=0):
    m = re.search(pattern, html, re.S)
    return None if m is None else m.span(group)


def _verdict_and_next_321(html, section_id, next_block):
    """(verdict span, span of the block right after it) for one section."""
    m = re.search(rf'<h2 id="{section_id}">.*?</h2>\s*(<p class="verdict">.*?</p>)\s*({next_block})',
                  html, re.S)
    return (None, None) if m is None else (m.span(1), m.span(2))


def _card_span_321(html, big_text):
    for m in re.finditer(r'<div class="card"><div class="big[^"]*">(.*?)</div>'
                         r'<div class="lbl">.*?</div></div>', html, re.S):
        if m.group(1) == big_text:
            return m.span()
    return None


def _payback_site_spans_321(html):
    """{site: (span that must state the post-change payback, span that must
    carry the site limit)}; a value of None is a site that was not found."""
    mid = _data("package_results.json")["packages"]["MID"]
    pre, post = mid["battery_alone_payback_yr"], mid["battery_alone_payback_post_fix_yr"]
    sites = {}
    verdict, rec = _verdict_and_next_321(html, "s0", r'<div class="rec">.*?</div>')
    sites["headline"] = None if verdict is None else (verdict, (verdict[0], rec[1]))
    card = _card_span_321(html, f"{pre}–{post} yr")
    sites["payback card"] = None if card is None else (card, card)
    m = re.search(r"<h3>How storage capacity changes savings.*?</h3>.*?"
                  r'(<table class="evidence">.*?</table>)\s*(<p[^>]*>.*?</p>)', html, re.S)
    sites["sizing table"] = None if m is None else (m.span(1), m.span(2))
    verdict, nxt = _verdict_and_next_321(html, "s7", r"<p>.*?</p>")
    sites["package summary"] = None if verdict is None else (verdict, nxt)
    li = _span_321(html, r"<li><b>Battery-alone payback after the free change.*?</li>")
    sites["storage package"] = None if li is None else (li, li)
    rec = _span_321(html, r'<h2 id="s7">.*?(<div class="rec">.*?</div>)\s*<h2 id="s15">', 1)
    sites["recommendation"] = None if rec is None else (rec, rec)
    li = _span_321(html, r"<li><b>Battery comparisons use different starting cases\.</b>.*?</li>")
    sites["supporting finding"] = None if li is None else (li, li)
    return sites, post


def _site_limit_failures(html):
    """Sites whose post-change payback stands without the site limit, plus
    any other paragraph or list item that states that payback without it."""
    sites, post = _payback_site_spans_321(html)
    figure = re.compile(rf"(?<![\d.]){re.escape(str(post))}[ -]y(?:ea)?r")
    failures = []
    for name, spans in sites.items():
        if spans is None:
            failures.append(f"{name} (site not found)")
            continue
        (fa, fb), (la, lb) = spans
        if not figure.search(html[fa:fb]):
            failures.append(f"{name} (no {post}-year payback at this site)")
        elif _SITE_LIMIT_321 not in html[la:lb]:
            failures.append(name)
    for m in re.finditer(r"<(p|li)\b[^>]*>.*?</\1>", html, re.S):
        block = m.group(0)
        if ('class="verdict"' not in block and figure.search(re.sub(r"<td>.*?</td>", "", block))
                and _SITE_LIMIT_321 not in block):
            failures.append(f"unlisted block: {block[:80]}")
    return failures


def _free_change_site_spans_321(html):
    saved = f"${round(_data('behavior_rebuild.json')['scenarios']['a']['saved']):,}/yr"
    sites = {}
    verdict, rec = _verdict_and_next_321(html, "s0", r'<div class="rec">.*?</div>')
    sites["headline"] = None if verdict is None else (verdict, (verdict[0], rec[1]))
    card = _card_span_321(html, saved)
    sites["free-win card"] = None if card is None else (card, card)
    verdict, nxt = _verdict_and_next_321(html, "s7", r"<p>.*?</p>")
    sites["package summary"] = None if verdict is None else (verdict, (verdict[0], nxt[1]))
    rec = _span_321(html, r'<h2 id="s7">.*?(<div class="rec">.*?</div>)\s*<h2 id="s15">', 1)
    sites["recommendation"] = None if rec is None else (rec, rec)
    return sites, saved


def _free_change_limit_failures(html):
    """Sites that state the free-change saving without its scenario limit,
    and a Monday appendix that drops the limit or gives the saving to one
    charging schedule."""
    sites, saved = _free_change_site_spans_321(html)
    failures = []
    for name, spans in sites.items():
        if spans is None:
            failures.append(f"{name} (site not found)")
            continue
        (fa, fb), (la, lb) = spans
        if saved not in html[fa:fb]:
            failures.append(f"{name} (no {saved} at this site)")
        elif _FREE_LIMIT_321 not in html[la:lb]:
            failures.append(name)
    m = re.search(r'<h2 id="s15">.*?<h3>1 · [^<]*</h3>\s*(<ul>.*?</ul>)', html, re.S)
    if m is None:
        failures.append("Monday appendix (step 1 list not found)")
    else:
        steps = m.group(1)
        if _FREE_LIMIT_321 not in steps:
            failures.append("Monday appendix")
        setting = re.search(r"<li><b>Set weekday charging[^<]*</b>.*?</li>", steps, re.S)
        if setting is None:
            failures.append("Monday appendix (charging-schedule item not found)")
        elif (saved.split("/")[0] in setting.group(0)
              or "saving of this setting is not determined" not in setting.group(0)):
            failures.append("Monday appendix (the schedule item claims the modeled saving)")
    return failures


_MISSING_INPUTS_321 = "the installation dates, a discount rate and the decision objective"


def _sequence_expectations_321(endgame):
    """[(basis, sequence, sentence)]: for each price basis, the lead sentence
    and one sentence per illustrative sequence, built from that basis's own
    by_order records with this file's own formatting.

    Device, incremental saving, final-step payback and standalone payback of
    one sentence come from ONE record, so a page that joins one basis's device
    or sequence to another's figures carries no such sentence. Neither
    sequence is an installation order: the lead says the order is not
    determined, and the artifact must say the same."""
    names = {"water_heater": "the water heater", "furnace": "the furnace"}
    selection = endgame["price_basis"]["matched_june2026_basis"]["gas_statement_selection"]
    when = dt.date.fromisoformat(selection["electricity_rate_effective_date"])
    leads = (("published", endgame["sequencing_and_paybacks"],
              "With gas at each statement's own rates"),
             ("matched", endgame["matched_june2026_basis"],
              f"On the matched {calendar.month_name[when.month]} {when.year} basis"))
    out = []
    for label, block, lead in leads:
        ordered = block["sequenced_step_paybacks"]
        assert ordered["installation_order"] == "not_determined", label
        assert len(ordered["installation_order_missing_inputs"]) == 3, label
        assert ordered["sequence_kind"] == "illustrative", label
        out.append((label, "lead", htmlmod.escape(
            f"{lead}, the installation order is not determined, because the record lacks "
            f"{_MISSING_INPUTS_321}. Two illustrative sequences price each appliance as the "
            "final step.")))
        for key in ("water_heater_then_furnace", "furnace_then_water_heater"):
            record = ordered["by_order"][key]
            first, final = record["first_step"], record["final_step"]
            assert [first["step"], final["step"]] == record["sequence"] == key.split("_then_"), key
            assert final["status"] == final["standalone_status"] == "payback", (
                f"{label}/{key}: the page prints both paybacks in years; the artifact records "
                f"{final['status']!r} and {final['standalone_status']!r}")
            out.append((label, key, htmlmod.escape(
                f"If {names[final['step']]} follows {names[first['step']]}, its incremental "
                f"saving is ${final['annual_incremental_net_savings_usd']:,.2f}/yr, for a "
                f"final-step payback of {final['payback_years']} years; as the only "
                f"conversion, its standalone payback is {final['standalone_payback_years']} "
                "years.")))
    return out


def _final_step_failures(html):
    """Section 10 statements about a final conversion step that the artifact
    does not support: a missing lead or sequence sentence, step savings that
    do not add back, or any 'final-step payback' whose figure is not a
    sequenced one."""
    endgame = _data("all_electric_endgame.json")
    if endgame.get("applicable") is False:
        return []
    start = html.index('<h2 id="s10">')
    section = html[start:html.index('<h2 id="s11">', start)]
    failures, allowed = [], set()
    for label, block in (("published", endgame["sequencing_and_paybacks"]),
                         ("matched", endgame["matched_june2026_basis"])):
        for key, record in block["sequenced_step_paybacks"]["by_order"].items():
            first, last = record["first_step"], record["final_step"]
            # The two step savings add back to the joint saving, in whole cents.
            if (round(first["annual_net_savings_usd"] * 100)
                    + round(last["annual_incremental_net_savings_usd"] * 100)
                    != round(record["joint_annual_net_savings_usd"] * 100)):
                failures.append(f"{label}/{key}: step savings do not add back to the joint saving")
            if last["status"] != "payback" or last["savings_basis"] != "incremental":
                failures.append(f"{label}/{key}: the artifact no longer records an incremental payback")
                continue
            allowed.add(str(last["payback_years"]))
    for label, key, sentence in _sequence_expectations_321(endgame):
        if sentence not in section:
            failures.append(f"{label}/{key}: missing {sentence!r}")
    for m in re.finditer(r"final-step payback[^.]*?([\d,]+\.\d) years", section):
        if m.group(1) not in allowed:
            failures.append(f"a final-step payback of {m.group(1)} years is not a sequenced figure")
    return failures


def _without_first(html, text, span):
    """`html` with the first occurrence of `text` inside `span` removed."""
    at = html.index(text, span[0], span[1])
    return html[:at] + html[at + len(text):]


# ---------------------------------------------------------------------------
# ROUND 3 EXPECTATIONS (issue #321, third review). Each fragment is built
# here from its artifact with this file's own formatting.
# ---------------------------------------------------------------------------
def _share_321(share):
    pct = share * 100
    return f"{pct:.0f}%" if abs(pct - round(pct)) < 1e-9 else f"{pct:.1f}%"


def _and_321(items):
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} and {items[-1]}"


def _order_sentences_321(rob, furnace_years, also=""):
    """What the page must say about one cost basis: the payback crossover,
    that no installation order is determined at any illustrated share, and
    which step costs less and saves more per year at each share.

    The annual facts are recomputed here from each scenario's install costs
    and annual savings, in whole cents. The artifact's own labels
    (lower_install_cost_step and the rest) are not read."""
    assert rob["crossover_kind"] == "standalone_payback_crossover"
    assert rob["crossover_establishes_installation_order"] is False
    assert rob["crossover_outcome"] == "crossing_at_share", rob["crossover_outcome"]
    assert rob["installation_order"] == "not_determined"
    crossing = rob["crossover_water_heater_share"]
    out = [f"the two standalone paybacks are equal at a {_share_321(crossing)} water-heater "
           "share. That crossover ranks standalone paybacks; it does not establish an "
           "installation order.",
           f"The installation order is {also}not determined at any illustrated share, because "
           f"the record lacks {_MISSING_INPUTS_321}. The comparisons here use repeated "
           "whole-year figures."]
    names = {"water_heater": "the water heater", "furnace": "the furnace"}
    groups = {}
    for s in sorted(rob["named_scenarios"].values(), key=lambda s: -s["water_heater_share"]):
        assert s["installation_order"] == "not_determined", s
        cost = {"water_heater": s["water_heater_install_usd"], "furnace": s["furnace_install_usd"]}
        cents = {"water_heater": round(s["water_heater_annual_net_savings_usd"] * 100),
                 "furnace": round(s["furnace_annual_net_savings_usd"] * 100)}
        assert cost["water_heater"] != cost["furnace"] and cents["water_heater"] != cents["furnace"]
        cheaper = min(cost, key=cost.get)
        saver = max(cents, key=cents.get)
        # The crossing against this scenario's own two paybacks: above it the
        # water heater's payback is the shorter one, below it the furnace's.
        wh_years = cost["water_heater"] / (cents["water_heater"] / 100)
        assert (wh_years < furnace_years) == (s["water_heater_share"] > crossing), (
            f"the {_share_321(s['water_heater_share'])} scenario's paybacks ({wh_years:.1f} "
            f"and {furnace_years} years) sit on the wrong side of the {_share_321(crossing)} "
            "crossing")
        groups.setdefault((cheaper, saver), []).append(_share_321(s["water_heater_share"]))
    for (cheaper, saver), shares in groups.items():
        noun = "share" if len(shares) == 1 else "shares"
        saves = ("saves more per year" if saver == cheaper
                 else f"{names[saver]} saves more per year")
        out.append(f"At the illustrated {_and_321(shares)} {noun}, {names[cheaper]} costs less "
                   f"to install and {saves}.")
    return out


def _round_3_expectations_321():
    out = []
    # -- package balances are balances before settlement (finding 1)
    pk = _data("package_results.json")
    assert pk["settlement_modeled"] is False and "before settlement" in pk["quantity_label"]
    base = pk["model_baseline_current_rates"]
    # The rate date as analysis/rates.py declares it, read from the source text.
    y, m, d = map(int, re.search(r"^RATES_EFFECTIVE_DATE = _dt\.date\((\d+), (\d+), (\d+)\)",
                                 (ROOT / "analysis" / "rates.py").read_text(), re.M).groups())
    rate_date = dt.date(y, m, d).isoformat()
    for name in ("LOW", "MID"):
        balance = pk["packages"][name]["projected_bill_current_rates_yr"]
        assert abs(base - pk["packages"][name]["savings_yr"] - balance) <= 1
        out.append((f"{name} package balance",
                    f"<b>Modeled annual balance before settlement at constant {rate_date} "
                    f"rates: ${balance:,}/yr</b>, against ${base:,}/yr with no changes. Both "
                    "figures are signed annual balances before settlement. Neither is a "
                    "payable bill, and the settled amount is not determined."))
    # -- where the EV shift takes energy from and puts it (finding 5)
    br = _data("behavior_rebuild.json")
    if not br["detection"].get("not_applicable"):
        split = br["ev_shift_band_split"]
        assert split["dollar_attribution"]["per_band_dollar_share"] == "not_determined"
        src, dst = split["a"]["source_kwh_by_band"], split["a"]["destination_kwh_by_group"]
        on, late, other = (src["on_peak"], src["off_peak_9pm_to_midnight"],
                           src["off_peak_other_hours"])
        total = split["a"]["source_kwh_total"]
        assert src["super_off_peak"] == 0 and dst["not_super_off_peak"] == 0
        assert abs(on + late + other - total) < 0.16
        out += [
            ("EV shift source bands",
             f"The full case takes {on:,.1f} kWh from on-peak, {late:,.1f} kWh from off-peak "
             f"intervals between 9pm and midnight, and {other:,.1f} kWh from other off-peak "
             f"hours. Those are {on / total * 100:.1f}%, {late / total * 100:.1f}% and "
             f"{other / total * 100:.1f}% of the {total:,.1f} kWh it moves."),
            ("EV shift destinations",
             f"It places {dst['super_off_peak_midnight_to_6am']:,.1f} kWh in super-off-peak "
             "intervals between midnight and 6am and "
             f"{dst['super_off_peak_6am_to_2pm']:,.1f} kWh in super-off-peak intervals between "
             "6am and 2pm."),
            ("EV shift dollar share",
             "The dollar share of each time band is not determined, and kWh shares are not "
             "dollar shares."),
            ("EV shift summary, section 0",
             f"The full case moves {total:,.0f} kWh: {on:,.0f} kWh from on-peak and "
             f"{late + other:,.0f} kWh from off-peak hours. The dollar share of each time band "
             "is not determined."),
            ("EV shift summary, free package",
             f"The full case moves {total:,.0f} kWh: {on:,.0f} kWh from on-peak and "
             f"{late + other:,.0f} kWh from off-peak hours, {late:,.0f} kWh of that between 9pm "
             "and midnight. The dollar share of each time band is not determined."),
            ("EV report card off-peak hours",
             f"It finds {on:,.0f} kWh on-peak and {late + other:,.0f} kWh in off-peak hours, "
             f"{late:,.0f} kWh of that between 9pm and midnight."),
            ("EV charging past 6am",
             f"The detector finds {other:,.1f} kWh of EV charging in off-peak hours other than "
             "9pm to midnight. That band covers "
             + split["band_definitions"]["off_peak_other_hours"].partition(":")[2].strip()
             + ". It combines morning and afternoon hours, so it does not establish how "
             "much charging ran past 6am. The dollar share of this band is not determined."),
        ]
        hp = br["high_power_intervals"]
        bands = hp["by_band"]
        off = [bands["off_peak_9pm_to_midnight"], bands["off_peak_other_hours"]]
        imported = sum(b["import_kwh"] for b in off)
        detected = sum(b["detected_ev_kwh"] for b in off)
        stays = sum(b["import_kwh_not_moved_by_scenario_a"] for b in off)
        assert abs(imported - detected - stays) < 0.16
        peak = bands["on_peak"]
        out += [
            ("high-power exclusion",
             htmlmod.escape(
                 "The battery model withholds service from every interval that imports at "
                 f"{hp['threshold_kw']:g} kW or more outside on-peak. That test reads the "
                 "interval's whole import and is separate from the EV session detector. "
                 f"Off-peak intervals at or above the threshold import {imported:,.1f} kWh. "
                 f"The detector assigns {detected:,.1f} kWh of that to EV charging, which the "
                 f"full free change moves. The other {stays:,.1f} kWh is not detected EV "
                 "charging and stays in place.")),
            ("high-power on-peak load",
             f"Intervals that import at {hp['threshold_kw']:g} kW or more hold "
             f"{peak['import_kwh']:,.1f} kWh of on-peak import across the model year. The "
             f"session detector assigns {peak['detected_ev_kwh']:,.1f} kWh of that to EV "
             f"charging; the other {peak['import_kwh_not_moved_by_scenario_a']:,.1f} kWh is "
             "not detected EV charging. No matched re-bill prices moving this load."),
        ]
        # The destination rule has no day limit: the record holds energy placed
        # more than 24 hours later and energy placed by the backward search.
        delay = br["scenario_assumptions"]["a"]["shift_delay"]
        assert delay["kwh_delayed_over_24h"] > 0 and delay["kwh_placed_by_backward_search"] > 0
        out.append(("destination rule",
                    "forward from the midnight after the session starts, with no time limit, "
                    "then backward from the end of the data window."))
    # -- expansion headroom (finding 3)
    check = _data("marginal_capacity_value.json")["verdict_check"]
    for field in ("remaining_expansion_headroom", "added_kw_within_remaining_allowance",
                  "loss_of_existing_tariff_treatment_if_exceeded"):
        assert check[field] == "not_determined", (field, check[field])
    out.append(("expansion headroom", htmlmod.escape(
        "Remaining headroom under the tariff's expansion allowance is not determined, and "
        f"neither is whether the priced {check['priced_increment_kw']:g} kW fits within it. "
        "Whether exceeding the allowance ends the existing array's tariff treatment is also "
        "not determined.")))
    out.append(("grandfathering ratio is no amount at risk",
                "That ratio compares two modeled values; it is not an amount this addition "
                "puts at risk."))
    # -- the two billing methods (finding 10)
    matrix = _data("battery_plan_matrix.json")
    canonical = br["baseline"]["model_bill"]
    table = matrix["plans"]["EV-TOU-5"]["no_battery_cents"] / 100
    assert abs(canonical - matrix["canonical_crosscheck_ev_tou_5"]["no_battery"]) <= 0.5
    out.append(("engine difference", (
        f"Their no-battery EV-TOU-5 totals are ${canonical:,.2f} on the bill-derived engine "
        f"and ${table:,.2f} on the table-rate method, a difference of "
        f"${abs(round(canonical * 100) - round(table * 100)) / 100:,.2f}. No run changes one "
        "input or billing rule at a time, so the cause of that difference is not "
        "determined.")))
    actual = br["baseline"]["actual_billed"]
    assert all(p["no_battery"] > actual for p in matrix["plans"].values())
    below = {name: p["with_battery"] for name, p in matrix["plans"].items()
             if p["with_battery"] < actual}
    assert list(below) == ["EV-TOU-5"], f"the page names one with-battery cell below the bill: {below}"
    out.append(("section 4 levels against the actual bill",
                f"Its no-battery totals exceed the actual ${actual:,}/yr bill"))
    out.append(("section 4 cell below the actual bill",
                f"The EV-TOU-5 total with a battery, ${below['EV-TOU-5']:,}, is below it."))
    # -- appliance order (finding 4) and the overlap by charge type (finding 2)
    endgame = _data("all_electric_endgame.json")
    if endgame.get("applicable") is not False:
        seq = endgame["sequencing_and_paybacks"]
        rob = seq["share_robustness"]
        furnace = seq["sequenced_step_paybacks"]["annual_comparison"]["steps"]["furnace"]
        for what, basis, years, also in (
                ("standalone basis", rob, furnace["standalone_payback_years"], ""),
                ("over-AC basis", rob["marginal_basis"],
                 rob["marginal_basis"]["furnace_payback_years"], "also ")):
            for i, sentence in enumerate(_order_sentences_321(basis, years, also)):
                out.append((f"appliance order, {what} #{i + 1}", sentence))
        out.append(("appliance order, share not verified", "The actual share is not verified."))
        states = seq["gas_states"]
        by_type = states["interaction_by_charge_type_usd"]
        flat = round(by_type["gas_energy"] + by_type["other_fees"], 2)
        assert round(by_type["gas_service"] + flat, 2) == states["interaction_usd"]
        out.append(("gas overlap by charge type",
                    f"That overlap is ${states['interaction_usd']:,.2f}/yr: "
                    f"${by_type['gas_service']:,.2f} in the Gas Service tiers and ${flat:,.2f} "
                    "in the flat per-therm charges"))
    out += _round_4_expectations_321()
    # -- provenance: one neutral statement that names no tool (criterion 13)
    out.append(("provenance statement",
                '<p class="small"><b>How this report was produced:</b> the analysis, report, '
                "and supporting documents were produced "))
    return out


def _round_4_expectations_321():
    """Fourth review: sentences that were typed beside figures they
    contradicted, now derived from the records that decide them."""
    out = []
    # -- the purchase headline is a balance change, not bill savings (finding 8)
    pk = _data("package_results.json")
    assert pk["settlement_modeled"] is False
    marginal = pk["packages"]["MID"]["battery_alone_post_ev_fix_yr"]
    out.append(("purchase headline is a balance change",
                "one proposed Powerwall 3 lowers the modeled annual balance before settlement "
                f"by <b>${marginal:,}/yr</b>. The payable saving is not determined."))
    floor = _data("irreducible_bill.json")
    assert "before settlement" in floor["quantity_label"]
    base = floor["baseline_floor"]
    out.append(("baseline floor is a share of a balance",
                f"The ${base['projected_bill_current_rates_yr']:,} modeled annual balance "
                f"before settlement already includes ${base['strictly_irreducible_usd']:,.2f} "
                "of fixed daily charges, "
                f"{base['strictly_irreducible_fraction_of_projected_bill'] * 100:.1f}% of that "
                "balance. It is not a payable bill, and the settled amount is not determined."))
    # -- what the free change moves out of the excluded intervals (finding 9)
    br = _data("behavior_rebuild.json")
    if not br["detection"].get("not_applicable"):
        hp = br["high_power_intervals"]
        off = [hp["by_band"]["off_peak_9pm_to_midnight"], hp["by_band"]["off_peak_other_hours"]]
        assert sum(b["detected_ev_kwh"] for b in off) > 0
        assert sum(b["import_kwh_not_moved_by_scenario_a"] for b in off) > 0
        out.append(("controls summary: the free change moves only detected EV charging",
                    "The battery model withholds service from intervals that import at "
                    f"{hp['threshold_kw']:g} kW or more outside on-peak. The free schedule "
                    "change moves only the part of that off-peak load the session detector "
                    "assigns to EV charging; the rest stays in place."))
    # -- enrollment and the legacy tariff (finding 7)
    finding = _data("dsgs_vpp_backtest.json")["grandfathering_interaction_finding"]
    for phrase in ("found no provision that establishes an effect", "It is not an assurance",
                   "an effect is neither established nor ruled out"):
        assert phrase in finding, f"the DSGS record no longer says: {phrase!r}"
    check = _data("marginal_capacity_value.json")["verdict_check"]
    assert check["loss_of_existing_tariff_treatment_if_exceeded"] == "not_determined"
    out += [
        ("enrollment and grandfathering",
         "Whether DSGS enrollment affects NEM 2.0 grandfathering is not determined. A search "
         "of the CEC's 89-page guidelines found no provision that establishes an effect"),
        ("enrollment search is not an assurance",
         "That searched absence is not an assurance from the tariff or the utility."),
        ("exceeding the expansion limit",
         "Whether exceeding the limit ends the existing array's legacy treatment is not "
         "determined; it depends on the proposed connection."),
    ]
    # -- the per-aggregation range states its own limit (template_and_prose)
    sens = _data("dsgs_vpp_backtest.json")["per_aggregation_sensitivity"]
    assert sens["recomputed"] is False
    out.append(("per-aggregation range limit",
                "The range on the price-aware policy is not determined. The artifact records "
                "the range with its own policy and marks it as not recomputed"))
    # -- the full-period charger agreement is an archived figure (criterion 11)
    extra = _data("extra_results.json")
    assert extra["provenance"]["keys"]["ev_fleet"]["kind"] == "archived_record"
    note = extra["ev_fleet"]["wall_charger_daily"]["tail_note"]
    full = re.search(r"full aligned Jul 1-(\d+) agreement ([\d.]+)%", note)
    assert full, f"the archived record no longer states its full-period agreement: {note!r}"
    out.append(("archived full-period charger agreement",
                f"For the full aligned period, July 1 to {full.group(1)}, the archived record "
                f"gives {full.group(2)}% agreement with the same earlier detector run."))
    return out


# THE LIMIT TABLE (issue #321, third review, finding 12). One declared row
# per (site, limit): the block that states a figure or an instruction, and
# the limit sentence that block must carry. The guard walks the table, and
# the negative case removes each row's limit from that row's block alone and
# requires that row's name back. A limit the page relies on that has no row
# here is unguarded, and the row count is reported so a missing row shows.
#
# A row's block is found by structure or by its opening words, never by the
# limit text itself, so removing the limit cannot hide the site.
def _rx_321(pattern, group=0):
    return lambda html: _span_321(html, pattern, group)


def _payback_site_321(name):
    def locate(html):
        spans = _payback_site_spans_321(html)[0].get(name)
        return None if spans is None else spans[1]
    return locate


def _free_site_321(name):
    def locate(html):
        spans = _free_change_site_spans_321(html)[0].get(name)
        return None if spans is None else spans[1]
    return locate


def _limit_rows_321():
    """[(name, locate(html) -> span or None, limit text)]."""
    site_detail = dict(_issue_321_expectations())["site limit detail"]
    balance = ("Both figures are signed annual balances before settlement. Neither is a "
               "payable bill, and the settled amount is not determined.")
    label = "Modeled annual balance before settlement"
    band = "The dollar share of each time band is not determined"
    compliance = ("compliance scenarios with no trip deadline or vehicle-availability check; "
                  "the 80% figure is one seeded draw")
    low_li = r"<h3>Free schedule change[^<]*</h3>.*?(<li><b>[^<]* at constant [^<]*</b>.*?</li>)"
    mid_li = r"<h3>Home storage[^<]*</h3>.*?(<li><b>[^<]* at constant [^<]*</b>.*?</li>)"
    stress = r'<details id="s7-billing">.*?(<table class="evidence">.*?</table>)\s*(<p>.*?</p>)'
    nem_head = r'(<h3 id="nem-value-answer">.*?</h3>)\s*(<p>.*?</p>)'
    # The two charger paragraphs, found by position under their heading and
    # never by their own words: the fifth and sixth paragraphs of the section.
    fleet = r"<h3>The EV fleet[^<]*<span[^>]*>[^<]*</span></h3>\s*(?:<p>.*?</p>\s*)"
    charger_window = fleet + r"{4}(<p>.*?</p>)"
    charger = fleet + r"{5}(<p>.*?</p>)"
    sequences = r"<p>With gas at each statement(?:'|&#x27;)s own rates,.*?</p>"
    enrollment = (r"<p><b>The CEC(?:'|&#x27;)s 2026 restriction is on aggregators.*?</p>"
                  r"(?:<p>.*?</p>){2}")
    schedule_cases = r"<p>Simple payback depends on the heating schedule\..*?</p>"
    headroom = (r"(<p>This home(?:'|&#x27;)s original interconnected capacity.*?</p>)\s*"
                r"(<p>.*?</p>)")
    rows = [(f"site limit/{name}", _payback_site_321(name), _SITE_LIMIT_321)
            for name in ("headline", "payback card", "sizing table", "package summary",
                         "storage package", "recommendation", "supporting finding")]
    rows += [(f"free-change limit/{name}", _free_site_321(name), _FREE_LIMIT_321)
             for name in ("headline", "free-win card", "package summary", "recommendation")]
    rows += [
        ("free-change limit/Monday appendix",
         _rx_321(r'<h2 id="s15">.*?<h3>1 · [^<]*</h3>\s*(<ul>.*?</ul>)', 1), _FREE_LIMIT_321),
        ("Monday schedule item/saving not determined",
         _rx_321(r"<li><b>Set weekday charging[^<]*</b>.*?</li>"),
         "so the saving of this setting is not determined"),
        ("EV supporting finding/compliance",
         _rx_321(r"<li><b>Fix EV charging timing\.</b>.*?</li>"), compliance),
        ("EV supporting finding/band dollars",
         _rx_321(r"<li><b>Fix EV charging timing\.</b>.*?</li>"), band),
        ("free package/compliance",
         _rx_321(r"<li><b>EV charging discipline:.*?</li>"), compliance),
        ("free package/band dollars",
         _rx_321(r"<li><b>EV charging discipline:.*?</li>"), band),
        ("free package/balance label", _rx_321(low_li, 1), label),
        ("free package/settlement limit", _rx_321(low_li, 1), balance),
        ("storage package/balance label", _rx_321(mid_li, 1), label),
        ("storage package/settlement limit", _rx_321(mid_li, 1), balance),
        ("storage package/site detail", _rx_321(r"<li><b>Site limit\.</b>.*?</li>"), site_detail),
        ("storage package/evening-only payback",
         _rx_321(r"<li><b>Battery-alone payback after the free change.*?</li>"),
         "Its payback after the free change is not determined."),
        ("storage package/program revenue is not annual",
         _rx_321(r"<li><b>\+ DSGS VPP revenue.*?</li>"),
         "a full-season or annual figure is not determined"),
        ("storage package/program revenue outside payback",
         _rx_321(r"<li><b>\+ DSGS VPP revenue.*?</li>"), "It stays outside the payback above."),
        ("battery quote instruction/site limit",
         _rx_321(r"<li><b>Request a quote for a connection this panel supports\.</b>.*?</li>"),
         _SITE_LIMIT_321),
        ("battery quote instruction/site detail",
         _rx_321(r"<li><b>Request a quote for a connection this panel supports\.</b>.*?</li>"),
         site_detail),
        ("fixed-charge share/balance label",
         _rx_321(r'<p class="small">At June 1, 2026 rates, every package owes.*?</p>'),
         "modeled balance before settlement"),
        ("combined-charge share/not a payable bill",
         _rx_321(r'<p class="small">Together these charges.*?</p>'),
         "Those balances precede annual settlement, so these are not shares of a payable bill."),
        ("stress table/column label", _rx_321(stress, 1), "before settlement"),
        ("stress table/not a payable bill", _rx_321(stress, 2),
         "None is a payable bill or a payable-bill reduction."),
        ("stress table/no settlement applied", _rx_321(stress, 2),
         "The model applies no annual true-up, credit forfeiture or minimum charge."),
        ("stress headline/balance",
         _rx_321(r"<p><b>Moving on-peak one hour later.*?</p>"), "the modeled package balance"),
        ("grandfathering/section 0",
         _rx_321(r"<li><b>More solar\? Defer the purchase\.</b>.*?</li>"),
         "a pre-settlement scenario value of"),
        ("headroom/section 0",
         _rx_321(r"<li><b>More solar\? Defer the purchase\.</b>.*?</li>"),
         "remaining conventional rooftop headroom are <b>not determined</b>"),
        ("grandfathering/section 8",
         _rx_321(r"<p>At June 1, 2026 rates, the model values this home(?:'|&#x27;)s NEM 2\.0 "
                 r"status.*?</p>"), "pre-settlement"),
        ("grandfathering/section 13 heading", _rx_321(nem_head, 1), "before settlement"),
        ("grandfathering/section 13 value", _rx_321(nem_head, 2),
         "This is a pre-settlement scenario value"),
        ("grandfathering/range",
         _rx_321(r"<p>The alternative excludes SDG&amp;E(?:'|&#x27;)s Generation component.*?</p>"),
         "so the settled value is not determined"),
        ("grandfathering/NBT battery reference", _rx_321(r"<p>At 2026 NBT prices.*?</p>"),
         "That figure is a pre-settlement scenario value; the settled value is not determined."),
        ("headroom/current inventory", _rx_321(headroom, 1),
         "The current DC equipment inventory does not establish remaining headroom or unused "
         "allowance."),
        ("headroom/remaining allowance", _rx_321(headroom, 2),
         htmlmod.escape("Remaining headroom under the tariff's expansion allowance is not "
                        "determined")),
        ("headroom/existing treatment", _rx_321(headroom, 2),
         htmlmod.escape("Whether exceeding the allowance ends the existing array's tariff "
                        "treatment is also not determined.")),
        ("grandfathering ratio/not at risk",
         _rx_321(r"<p>One more kW of panels earns about.*?</p>"),
         "it is not an amount this addition puts at risk"),
        ("archived charger comparison/archived label", _rx_321(charger, 1),
         "An archived record compares"),
        ("archived charger comparison/detector identity", _rx_321(charger, 1),
         "from an earlier detector run of"),
        ("archived charger comparison/current detector", _rx_321(charger, 1),
         "detector is not determined."),
        ("EV report card/no trip or vehicle check",
         _rx_321(r"<h3>EV charging report card</h3>.*?<h3"),
         "it applies no trip deadline and no vehicle-availability check"),
        ("EV band split/dollar share", _rx_321(r"<p>The full case takes .*?</p>"),
         "The dollar share of each time band is not determined, and kWh shares are not dollar "
         "shares."),
        ("high-power on-peak/no matched re-bill", _rx_321(r"<li><b>Large loads run during.*?</li>"),
         "No matched re-bill prices moving this load."),
        ("high-power on-peak/not detected EV", _rx_321(r"<li><b>Large loads run during.*?</li>"),
         "is not detected EV charging"),
        ("high-power exclusion/separate from the detector",
         _rx_321(r"<p>The battery model withholds service from every interval.*?</p>"),
         "is separate from the EV session detector"),
        ("high-power exclusion/not detected EV",
         _rx_321(r"<p>The battery model withholds service from every interval.*?</p>"),
         "is not detected EV charging and stays in place"),
        ("billing methods/cause not determined",
         _rx_321(r'<p class="small">The two methods differ in more than their rates\..*?</p>'),
         "the cause of that difference is not determined"),
        ("plan-matrix scope/cause not determined",
         _rx_321(r"<li><b>Plan-matrix scope:</b>.*?</li>"),
         "the cause of that difference is not determined"),
        ("evening-only saving/after the change",
         _rx_321(r'<p class="small">The table starts with.*?</p>'),
         "The evening-only saving after the change is not determined."),
    ]
    # -- fourth review, finding 15: the three sites whose limit could be removed
    # with every earlier row still passing, and the sentences reworded with them.
    rows += [
        ("EV report card/the partial figure is one seeded draw",
         _rx_321(r"<p>The full case takes .*?</p>\s*(<p>.*?</p>)", 1),
         "The 80% figure is one seeded draw; it is not an average across draws."),
        ("enrollment check/acceptance not established",
         _rx_321(r"<li><b>Check manufacturer enrollment if DSGS revenue affects the "
                 r"purchase\.</b>.*?</li>"),
         "It does not establish whether an eligible aggregator accepts new households."),
        ("charger window/upload-lag qualification", _rx_321(charger_window, 1),
         "That window excludes final rows affected by the connector's batched-upload lag."),
        ("charger window/archived label", _rx_321(charger_window, 1),
         "An archived Wall Connector record"),
        ("charger full period/archived agreement", _rx_321(charger_window, 1),
         "the archived record gives"),
        ("charger full period/detector identity", _rx_321(charger_window, 1),
         "with the same earlier detector run"),
        ("purchase headline/payable saving",
         _rx_321(r"<p>After that free change, one proposed Powerwall 3.*?</p>"),
         "The payable saving is not determined."),
        ("purchase headline/balance label",
         _rx_321(r"<p>After that free change, one proposed Powerwall 3.*?</p>"),
         "the modeled annual balance before settlement"),
        ("baseline floor/not a payable bill",
         _rx_321(r"<p>The \$[\d,]+ modeled annual balance.*?</p>"),
         "It is not a payable bill, and the settled amount is not determined."),
        ("gap term/cause not isolated",
         _rx_321(r"<p>The next term changes modeled cost by.*?</p>"),
         "its cause is not isolated"),
        ("gap term/window-shape share",
         _rx_321(r"<p>The next term changes modeled cost by.*?</p>"),
         "so the share that window shape causes is not determined"),
        ("enrollment/grandfathering effect", _rx_321(enrollment),
         "Whether DSGS enrollment affects NEM 2.0 grandfathering is not determined."),
        ("enrollment/search is not an assurance", _rx_321(enrollment),
         "That searched absence is not an assurance from the tariff or the utility."),
        ("expansion limit/existing treatment",
         _rx_321(r"<p>For larger additions, SC 9\(b\).*?</p>"),
         "Whether exceeding the limit ends the existing array's legacy treatment is not "
         "determined"),
        ("per-aggregation range/price-aware policy",
         _rx_321(r"<p><b>The hypothetical battery models.*?</p><p>.*?</p>"
                 r'(<p class="small">.*?</p>)', 1),
         "The range on the price-aware policy is not determined."),
        ("other off-peak hours/past 6am", _rx_321(r"<li><b>Other off-peak hours:</b>.*?</li>"),
         "so it does not establish how much charging ran past 6am"),
        ("other off-peak hours/band dollars",
         _rx_321(r"<li><b>Other off-peak hours:</b>.*?</li>"),
         "The dollar share of this band is not determined."),
        ("controls summary/only detected EV charging",
         _rx_321(r'<h3 id="s6-controls">.*?</h3>\s*<p>.*?</p>\s*(<p>.*?</p>)', 1),
         "moves only the part of that off-peak load the session detector assigns to EV "
         "charging; the rest stays in place"),
    ]
    stress_doc = _data("tou_structure_stress.json")
    if stress_doc["scenarios_with_balance_below_fixed_charge"]:
        rows.append(("stress table/settled amount", _rx_321(stress, 2),
                     "so it is not a payable bill; the settled amount is not determined."))
    endgame = _data("all_electric_endgame.json")
    if endgame.get("applicable") is not False:
        for what, anchor, undetermined in (
                ("standalone",
                 r"<p>On the furnace(?:'|&#x27;)s standalone install-cost basis,.*?</p>",
                 "The installation order is not determined at any illustrated share"),
                ("over-AC", r"<p>If an AC replacement is already due,.*?</p>",
                 "The installation order is also not determined at any illustrated share")):
            rows.append((f"appliance order, {what}/crossover is no order", _rx_321(anchor),
                         "it does not establish an installation order"))
            rows.append((f"appliance order, {what}/order not determined", _rx_321(anchor),
                         undetermined))
            rows.append((f"appliance order, {what}/annual figures", _rx_321(anchor),
                         "The comparisons here use repeated whole-year figures."))
        rows += [
            ("appliance order, standalone/share not verified",
             _rx_321(r"<p>On the furnace(?:'|&#x27;)s standalone install-cost basis,.*?</p>"),
             "The actual share is not verified."),
            ("sequences, published/order not determined", _rx_321(sequences),
             "the installation order is not determined"),
            ("sequences, published/illustrative", _rx_321(sequences),
             "Two illustrative sequences price each appliance as the final step."),
            ("sequences, matched/order not determined",
             _rx_321(sequences + r"\s*(<p>.*?</p>)", 1), "the installation order is not determined"),
            ("sequences, matched/illustrative", _rx_321(sequences + r"\s*(<p>.*?</p>)", 1),
             "Two illustrative sequences price each appliance as the final step."),
            ("schedule cases/schedule not determined", _rx_321(schedule_cases),
             htmlmod.escape("The household's actual heating schedule is not determined.")),
            ("schedule cases/payback depends on the schedule", _rx_321(schedule_cases),
             "Simple payback depends on the heating schedule."),
            ("schedule NPV/names its schedule",
             _rx_321(schedule_cases + r"\s*<p>.*?</p>\s*(<p>.*?</p>)", 1),
             "the uniform-schedule net present value"),
            ("unallocated heating therms/dollar value",
             _rx_321(r"<p>The allocation places .*?</p>"),
             "No dollar value is determined for either part."),
            ("joint residual/not the unallocated therms",
             _rx_321(r"<p>Separately, the statements' printed charges .*?</p>"),
             "It is not the value of the unallocated heating therms."),
            ("gas summary/statement dollars", _rx_321(r"<p>The \d+ statements in the annual gas "
                                                      r"baseline.*?</p>"),
             "Statement dollars belong with statement therms."),
        ]
        rows.append(("matched basis/not a forecast",
                     _rx_321(r"<p>On the matched June 2026 basis, with .*?</p>"),
                     "It is not a forecast"))
    names = [name for name, _locate, _limit in rows]
    assert len(names) == len(set(names)), "the limit table names a row twice"
    return rows


def _limit_table_failures(html):
    """Names of the table rows whose block does not carry its limit."""
    failures = []
    for name, locate, limit in _limit_rows_321():
        span = locate(html)
        if span is None:
            failures.append(f"{name} (site not found)")
        elif limit not in html[span[0]:span[1]]:
            failures.append(name)
    return failures


# THE LIMIT INVENTORY (issue #321, fourth review, finding 15). The table above
# is a hand list: a limit sentence nobody listed could leave the page with
# every row still passing. The inventory closes that. Its rows come from a
# SCAN of the page: every sentence that contains one of the limit phrases
# below, in every block of the body. The scan result must equal the committed
# inventory, row for row and count for count:
#
#   a sentence on the page with no inventory row fails as "unlisted limit";
#   an inventory row with no sentence on the page fails as "missing limit".
#
# So a limit cannot be removed, reworded or added without this file changing
# in the same commit. A row is (the opening words of its block, the sentence).
# The opening words say where the sentence stands, so moving a limit away from
# its figure into another block also fails. To rewrite the inventory after a
# deliberate change to a limit sentence, run this file with --limit-inventory
# and paste the output over _LIMIT_INVENTORY_321.
_LIMIT_PHRASES_321 = (
    "not determined", "undetermined", "assumed", "assumption", "one seeded draw",
    "before settlement", "pre-settlement", "archived", "not a payable bill",
    "no trip deadline", "illustrative", "not an assurance", "not verified", "unverified",
    "not a forecast", "does not establish", "not established", "not isolated",
    "not measured", "not a measured", "hypothetical", "not confirmed")
# A PHRASE LIST MISSES THE LIMIT NOBODY THOUGHT TO LIST (issue #324): "The
# simulation stops at 14 days." holds none of the phrases above, so its removal
# passed. The scan therefore also takes every sentence that negates or
# restricts, by the closed class of words English does that with: the negators
# (not, no, never, cannot, neither, nor, none, n't), the restrictors (only,
# without, unless, except), and the words for a bound (stops at, limit, cap,
# ceiling, at most, up to, bound, exclude, omit, unknown, unresolved,
# unmeasured). Many of those sentences are not limits; the inventory holds
# them all the same, because the scan cannot tell which are, and a sentence
# that is in the inventory cannot leave the page unnoticed.
_LIMIT_WORDS_321 = re.compile(
    r"\b(?:not|no|cannot|never|only|without|neither|nor|none|unless|except)\b|n['’]t\b"
    r"|\bexclud|\bomit|\bstops? (?:at|after|before)\b|\blimit|\bat most\b|\bup to\b"
    r"|\bcap(?:s|ped)?\b|\bceiling\b|\bbound|\bunknown\b|\bunresolved\b|\bunmeasured\b",
    re.I)


def _is_limit_sentence_321(sentence):
    low = sentence.lower()
    return any(phrase in low for phrase in _LIMIT_PHRASES_321) or bool(
        _LIMIT_WORDS_321.search(sentence))


_LIMIT_BLOCK_OPENING_CHARS_321 = 48
_INLINE_TAGS_321 = "b|i|em|strong|code|a|span|sup|sub|u|small|br|wbr|abbr|mark"
_BLOCK_BREAK_321 = re.compile(rf"<(?!/?(?:{_INLINE_TAGS_321})\b)[^>]*>")
_NOT_TEXT_321 = re.compile(r"<script\b.*?</script>|<style\b.*?</style>|<!--.*?-->", re.S)
_SENTENCE_BREAK_321 = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(§$−+])")


def _limit_blocks_321(html):
    """The text of every block of the page body: tags removed, entities
    decoded, whitespace collapsed. A block ends at any tag that is not inline."""
    body = _NOT_TEXT_321.sub(" ", html[html.index("<body"):])
    blocks = []
    for chunk in _BLOCK_BREAK_321.split(body):
        text = re.sub(r"\s+", " ", htmlmod.unescape(re.sub(r"<[^>]+>", "", chunk))).strip()
        if text:
            blocks.append(text)
    return blocks


def _limit_sentences_321(blocks):
    """{(block opening, sentence): count} for every sentence that contains a
    limit phrase."""
    found = {}
    for block in blocks:
        for sentence in _SENTENCE_BREAK_321.split(block):
            if _is_limit_sentence_321(sentence):
                key = (block[:_LIMIT_BLOCK_OPENING_CHARS_321], sentence)
                found[key] = found.get(key, 0) + 1
    return found


def _limit_inventory_text_321(html):
    """The inventory as this file stores it: one "opening<TAB>sentence" line
    per occurrence, sorted."""
    lines = []
    for (opening, sentence), count in _limit_sentences_321(_limit_blocks_321(html)).items():
        lines += [f"{opening}\t{sentence}"] * count
    return "\n".join(sorted(lines))


def _limit_inventory_321():
    declared = {}
    for line in _LIMIT_INVENTORY_321.strip("\n").split("\n"):
        opening, tab, sentence = line.partition("\t")
        assert tab and sentence, f"a limit inventory line has no sentence: {line!r}"
        assert _is_limit_sentence_321(sentence), (
            f"a limit inventory row holds no limit phrase or word: {sentence!r}")
        declared[(opening, sentence)] = declared.get((opening, sentence), 0) + 1
    return declared


def _limit_inventory_failures(blocks):
    """["missing limit: ..." / "unlisted limit: ..."] between the page's
    scanned limit sentences and the committed inventory."""
    declared, found = _limit_inventory_321(), _limit_sentences_321(blocks)
    failures = []
    for key in sorted(set(declared) | set(found)):
        have, want = found.get(key, 0), declared.get(key, 0)
        if have < want:
            failures.append(f"missing limit: {key[1]!r} in the block that opens {key[0]!r} "
                            f"({have} of {want})")
        elif have > want:
            failures.append(f"unlisted limit: {key[1]!r} in the block that opens {key[0]!r} "
                            f"({have} on the page, {want} in the inventory)")
    return failures


_LIMIT_INVENTORY_321 = """
$1,000 assumed cost	$1,000 assumed cost
$2,500 assumed cost	$2,500 assumed cost
$5,000 assumed cost	$5,000 assumed cost
$7,500 assumed cost	$7,500 assumed cost
*2026 estimated installed prices; get quotes. Wh	Those averages do not establish outage coverage.
*TOU-DR-P excludes $1.16/kWh Reduce-Your-Use eve	*TOU-DR-P excludes $1.16/kWh Reduce-Your-Use event surcharges.
*TOU-DR-P excludes $1.16/kWh Reduce-Your-Use eve	The modeled bundled totals are 1.2% to 1.5% above the tool totals on the four overlapping plans; the cause of that difference is not determined.
*TOU-DR-P excludes $1.16/kWh Reduce-Your-Use eve	The tool uses bundled generation as a proxy; its disclaimer says results "do not reflect the actual CCA costs." It cannot model behavior changes or batteries.
*The cost estimate follows a straight line betwe	Both product rows match their assumed installed prices exactly.
*The cost estimate follows a straight line betwe	IQ 5P and IQ 10C use different power ratings, so they do not enter this fixed-power cost fit.
*The ~4% figure belongs to the modeled battery p	It is not an EV-only target.
+ DSGS VPP revenue $97–$213 across 14 aggregatio	Acceptance of a new household site for 2026 is not determined, and no SGIP incentive is assumed.
+ DSGS VPP revenue $97–$213 across 14 aggregatio	It is not an annual figure; a full-season or annual figure is not determined.
1.2 kW is instantaneous power. Held from 4pm to 	The table gives illustrative frozen June 2026 tariff arithmetic.
100% (whole floor, unverified — a live possibili	100% (whole floor, unverified — a live possibility if this household has neither a gas dryer nor gas cooking)
11 · Lifetime value: the model reaches the gross	11 · Lifetime value: the model reaches the gross solar installation cost during 2026 in every stored case, with no recovery date established
13.5 kWh home storage + panels + portable batter	13.5 kWh home storage + panels + portable battery; no extra credit
13.5 kWh home storage; Panels only	13.5 kWh home storage; Panels only
13.5 kWh home storage; Panels only	13.5 kWh home storage; Panels only
2021 (no cleaning)	2021 (no cleaning)
2022 (no cleaning)	2022 (no cleaning)
2023 (no cleaning)	2023 (no cleaning)
2025 (no cleaning)	2025 (no cleaning)
27 kWh home storage; Panels only	27 kWh home storage; Panels only
27 kWh home storage; Panels only	27 kWh home storage; Panels only
3 · Rate plan comparison (without a battery, Jun	3 · Rate plan comparison (without a battery, June 2026 rates)
8%/yr (assumed scenario)	8%/yr (assumed scenario)
A battery stores cheap energy for use when grid 	Its no-battery totals exceed the actual $3,282/yr bill for June 27, 2025–June 26, 2026.
A battery stores cheap energy for use when grid 	This table compares the top three plans, with and without the same price-aware Powerwall 3 policy, across 365 days at published June 1, 2026 rates.
A cost ceiling is the maximum upfront cost that 	A cost ceiling is the maximum upfront cost that modeled discounted savings support over the stated horizon.
A cost ceiling is the maximum upfront cost that 	It is not a simple-payback ceiling.
A cost ceiling is the maximum upfront cost that 	Unknown ownership costs reduce the amount available upfront.
A different increment can support more cost: the	This holds the same generic connection and power assumptions; it is not an installed expansion quote.
A hypothetical PW3 bought in 2026 reaches its te	A hypothetical PW3 bought in 2026 reaches its ten-year warranty end around 2036, three years before NEM expiry.
A qualifying SB 868 system needs no prior utilit	A qualifying SB 868 system needs no prior utility approval or interconnection agreement once its exemption takes effect.
A qualifying SB 868 system needs no prior utilit	Qualification alone establishes neither NEM retention nor export compensation.
A qualifying receptacle-PV system needs no prior	A qualifying receptacle-PV system needs no prior utility approval once the exemption takes effect.
A qualifying receptacle-PV system needs no prior	The legal evidence states the effective date and sunset; battery-only qualification and actual export treatment remain undetermined.
A seven-input Monte Carlo varies rate escalation	A seven-input Monte Carlo varies rate escalation, capacity fade, installed cost, EV behavior, soiling/production loss, round-trip efficiency, and an assumed production sensitivity.
A seven-input Monte Carlo varies rate escalation	All 5,000 modeled draws repay within the 10-yr warranty; none fails within 25 years.
A seven-input Monte Carlo varies rate escalation	That sensitivity uses a standard deviation of 2.05%, the one annual difference between the PVOutput and Enphase totals; it is not a measured error distribution, and the independence of the two series is not determined.
A super-off-peak timer lowers the modeled electr	Like the furnace assumption, this favors the heat pump.
A super-off-peak timer lowers the modeled electr	The conversion assumes the existing gas water heater's UEF is 0.60, DOE's federal-minimum assumption near the low end of the 0.59 to 0.64 band.
A water-heater conversion has no confirmed elect	A water-heater conversion has no confirmed electrical fit.
Across the full period, the CCA arrangement cost	Both comparisons remain partial; neither settles the full annual provider question.
Across the full period, the CCA arrangement cost	Riders and adders apply once to the period's kWh and cannot be assigned to the five-cell set.
Actual bills, unresolved model gap and provider 	Actual bills, unresolved model gap and provider comparison
Actual current charges total $3,282.22 for June 	Semiannual California Climate Credits of about $81 reduce out-of-pocket cost but are not usage charges.
Actual statements set bill spending; savings com	Actual statements set bill spending; savings compare model runs at 6/1/2026 rates, with evidence limits stated beside the findings.
Advanced analysis The full evidence 7 sections ·	Advanced analysis The full evidence 7 sections · methods, source records, and limits for the report's findings
After $406.87 of avoided gas, the uniform cases 	Coastal conditions favor higher efficiency without guaranteeing it.
After 27 kWh home storage plus credited PV, port	After 27 kWh home storage plus credited PV, portable storage adds only $13 to $44/yr.
After 27 kWh home storage plus credited PV, port	Controller priority sets this range; it is not uncertainty bounds.
After 27 kWh home storage plus credited PV, port	Its own ten-year extra-cost ceiling is $96 to $328.
After 27 kWh home storage plus credited PV, port	Price each addition separately; standalone savings cannot be added.
After that free change, one proposed Powerwall 3	After that free change, one proposed Powerwall 3 lowers the modeled annual balance before settlement by $2,378/yr.
After that free change, one proposed Powerwall 3	At an estimated installed cost of $14,500, its hardware-only simple payback is about 6.1 years.
After that free change, one proposed Powerwall 3	Installed payback is not determined until a supported connection has a quote.
After that free change, one proposed Powerwall 3	The expansion adds only $218/yr beyond one battery, for about 27 years of marginal payback.
After that free change, one proposed Powerwall 3	The payable saving is not determined.
All hardware vs. no added hardware: saving/yr	All hardware vs. no added hardware: saving/yr
All hardware vs. no added hardware: saving/yr	All hardware vs. no added hardware: saving/yr
All policies charge from eligible solar surplus 	Tesla's datasheet gives different charge caps: 5 kW for one PW3 and 8 kW with Expansion (§14).
All results use 2026-06-01 rates and exclude the	All results use 2026-06-01 rates and exclude the free behavior saving.
All results use 2026-06-01 rates and exclude the	Exact settlement and the historical bill residual remain unresolved.
All results use 2026-06-01 rates and exclude the	No-extra-credit removes compensation for incremental meter exports, including displaced rooftop exports.
All storage rows below use the portable study's 	A storage-only row does not establish SB 868 qualification.
All storage rows below use the portable study's 	Actual costs and product eligibility remain unknown.
Always-on baseload: identified, de-prioritized. 	The quiet-night sample covers 43 of 365 nights; 88.2% were excluded for a high-power interval.
An annual clipping-loss bound needs aligned powe	An annual clipping-loss bound needs aligned power records and a reproducible calculation.
An annual clipping-loss bound needs aligned powe	The sample gives no annual zero-plateau count, recoverable value, or upgrade payback.
An archived Wall Connector record provides a sho	An archived Wall Connector record provides a shorter check at the wall, across 20 days, July 1 to 20, 2026.
An archived Wall Connector record provides a sho	For the full aligned period, July 1 to 23, the archived record gives 94.6% agreement with the same earlier detector run.
An archived Wall Connector record provides a sho	That window excludes final rows affected by the connector's batched-upload lag.
An archived record compares 708.9 kWh from the w	Agreement for the current 563-session detector is not determined.
An archived record compares 708.9 kWh from the w	An archived record compares 708.9 kWh from the wall charger with 706.1 kWh from an earlier detector run of 560 sessions: 99.6% aggregate agreement, with daily correlation r = 0.985.
An archived record compares 708.9 kWh from the w	The record limits this comparison to its clean window and excludes later rows.
Annual saving with hypothetical extra-export cre	Annual saving with hypothetical extra-export credit
Annual saving without extra-export credit	Annual saving without extra-export credit
Another four cells, with actual CEA charges tota	It cannot reproduce a rate SDG&E printed.
Another four cells, with actual CEA charges tota	Their bundled value is not determined from a single bill line, so these cells are also excluded.
Answering household.appliance_fuels settles whic	A consumer source reports no meter-removal fee in most circumstances.
Answering household.appliance_fuels settles whic	Electric Rule 11.H names at least two business days' notice and no disconnection fee, but a working URL for the analogous gas rule was not found.
Answering household.appliance_fuels settles whic	Gas disconnection cost is therefore not independently confirmed.
Answering household.appliance_fuels settles whic	Re-establishing gas service is also not determined: a secondary $5.85 Schedule SE figure lacks a checked current tariff, and may not include a licensed plumber's line inspection.
Answering household.appliance_fuels settles whic	Their separate consumption remains unmeasured.
Appliance shares and heating hours determine ene	Electrical fit and the purchase comparator also remain unresolved.
Archived cadence estimates and evidence limits m	Archived cadence estimates and evidence limits modeled
As a sensitivity, each additional $12 per month 	That changes neither plan rankings nor the additional savings from behavior or a battery.
Ask the installer to check simultaneous EV and b	That schedule needs a check against required charging energy and a new dispatch run; identical savings are not established.
Assumed 1,200 W saving/yr	Assumed 1,200 W saving/yr
Assumed 1,200 W subtotal payback	Assumed 1,200 W subtotal payback
Assumed annual fee	Assumed annual fee
Assumed complete extra cost / simple payback	Assumed complete extra cost / simple payback
Assumed complete incremental cost	Assumed complete incremental cost
Assumed year-six service	Assumed year-six service
At 2026 NBT prices, the same dispatch adds $2,51	Stored energy displaces imports at 51 to 87¢ while giving up exports averaging only 4.7¢.
At 2026 NBT prices, the same dispatch adds $2,51	That figure is a pre-settlement scenario value; the settled value is not determined.
At 800 W, two Stream Ultra X units with panels s	Their battery-only case earns $897.54/yr; the added panels earn $92.46/yr.
At 800 W, two Stream Ultra X units with panels s	Their battery-only case earns $897.54/yr; the added panels earn $92.46/yr.
At 800 W, two Stream Ultra X units with panels s	Their battery-only case earns $897.54/yr; the added panels earn $92.46/yr.
At 800 W, two Stream Ultra X units with panels s	These future US equivalents use European cost proxies and exclude unquoted costs.
At 800 W, two Stream Ultra X units with panels s	These future US equivalents use European cost proxies and exclude unquoted costs.
At 800 W, two Stream Ultra X units with panels s	These future US equivalents use European cost proxies and exclude unquoted costs.
At 85% round-trip efficiency, grid recharge need	This is not an annual forecast.
At COP 3.5 under the illustrative uniform schedu	At COP 3.5 under the illustrative uniform schedule, simple payback is 167.0 years for a standalone heat-pump replacement.
At COP 3.5 under the illustrative uniform schedu	It is 47.1 years for the extra cost over an AC-only replacement that otherwise occurs.
At COP 3.5, the modeled electricity increase is 	The records do not establish which schedule is likeliest.
At June 1, 2026 rates, every package owes the sa	It equals 7.9% of LOW's modeled balance before settlement, 22.2% of MID's, and 26.7% of HIGH's.
At June 1, 2026 rates, the model values this hom	At June 1, 2026 rates, the model values this home's NEM 2.0 status at a pre-settlement $2,106.33–$2,458.39/yr (§13).
At June 1, 2026 rates, the same usage year costs	At June 1, 2026 rates, the same usage year costs a modeled $9,853 without solar and $4,901 with solar.
At June 1, 2026 rates, the same usage year costs	They do not reconstruct historical household use or establish a precise crossover date.
At an assumed $2,500 complete cost, the combined	At an assumed $2,500 complete cost, the combined purchase has 3.4 years simple payback without extra-export credit.
At an assumed $2,500 complete cost, the combined	Hypothetical extra-export credit gives 2.4 years.
At an assumed $2,500 complete cost, the combined	Neither establishes the actual complete cost, product eligibility or actual payback.
At an assumed $2,500 complete cost, the combined	These are separate settlement assumptions, not confidence bounds.
At least the water heater uses the non-heating g	Gas cooking, a clothes dryer, or both may share it; that composition is not determined from committed public data.
At least the water heater uses the non-heating g	Private equipment-photo detail does not establish a reportable answer under this project's privacy rules.
At the central installed-cost estimate, modeled 	Gas cooking alongside a dryer may leave still less water-heater use, with longer payback or no payback.
At the central installed-cost estimate, modeled 	These cases do not bound the true result.
At the separate high-output settings, the generi	Its advertised equipment-only cost is $6,199.
At the separate high-output settings, the generi	Its advertised equipment-only cost is $7,999.
At the unverified 100%-floor share and central U	At the unverified 100%-floor share and central UEF 3.88, a heat-pump water heater adds 608 kWh/yr.
Backup capability: none (grid-tied solar shuts o	Backup capability: none (grid-tied solar shuts off in outages).
Backup needs a separate supported connection and	No checked evidence establishes automatic outage recharge from this home's IQ7X rooftop array.
Backup needs a separate supported connection and	Ordinary home outlets lose Stream supply during an outage; directly connected appliances can transfer with up to three seconds of interruption.
Backup needs a separate supported connection and	The system is not an uninterruptible power supply.
Backup: sized for essentials + partial house. En	A result at that cap establishes only that the tested load reached the limit.
Backup: sized for essentials + partial house. En	The simulation stops at 14 days.
Battery comparisons use different starting cases	At an estimated $14,500 installed cost, the respective hardware-only simple paybacks are 5.9 and 6.1 years.
Battery comparisons use different starting cases	Before the free EV change, a hypothetical Powerwall 3 saves a modeled $2,464/yr at June 1, 2026 rates.
Battery comparisons use different starting cases	Do not add them together.
Battery comparisons use different starting cases	Installed payback is not determined until a supported connection has a quote.
Battery time-shifting supplies most of the model	Across the standard baskets, new panels add $84.43 to $130.91/yr beyond the same battery without new PV.
Battery time-shifting supplies most of the model	Their panel-and-freight allowance takes 12.2 to 18.9 years to recover before omitted costs.
Battery-alone payback after the free change is a	Battery-alone payback after the free change is about 6.1 years ($14,500 ÷ $2,378/yr), a hardware-only figure at an estimated price.
Battery-alone payback after the free change is a	Evening-only dispatch takes about 8.4 years on the load before the free change, so it compares with 5.9 years, not 6.1.
Battery-alone payback after the free change is a	Installed payback is not determined until a supported connection has a quote.
Battery-alone payback after the free change is a	Its payback after the free change is not determined.
Before the EV change, elasticity is 0.45 for ene	Power-sweep savings match to the penny across 10–15 kW, so no meaningful ratio exists there.
Best plan in every scenario tested (no-battery, 	Best plan in every scenario tested (no-battery, battery×plan matrix, TOU-DR-P wildcard) — the solid conclusion
Bill validation: analysis/parse_bills.py reads 1	The CCA product is "Clean Impact Plus" without a relief credit; the climate zone is Coastal.
Bill validation: analysis/parse_bills.py reads 1	The parser reads periods from statement text, never filenames.
Both comparison statements accrue charges. The J	A payment flag without that supporting text stops the analysis.
Both comparison statements accrue charges. The J	The July 2, 2026 statement says: “Payment is not required at this time.
Both configs serve house load only outside on-pe	Both configs serve house load only outside on-peak (EV excluded as above), priced at 6/1/2026 rates with the model's positive-interval-net NBC basis (§14).
Both figures are compliance scenarios. The model	The model applies the charger power cap and conserves energy; it applies no trip deadline and no vehicle-availability check.
CCA product = "Clean Impact Plus", only a +$0.00	CCA product = "Clean Impact Plus", only a +$0.001/kWh adder, no −3.871¢ relief credit line
CCA would have cost $80.25 more ($135.70/yr) — n	CCA would have cost $80.25 more ($135.70/yr) — not averaged with Direction A, see caveat
CEA vs SDG&E generation: the bills show the CEA 	CEA vs SDG&E generation: the bills show the CEA product "Clean Impact Plus," a +$0.001/kWh adder, and no −3.871¢ relief credit.
CEA's charged rate stayed flat across 23 stateme	The analysis does not separately measure those effects, so the share of the gap that rate vintage explains is not determined.
Carbon (§13): CAISO Today's Outlook provides fiv	It measures grid-average intensity; it does not measure marginal emissions. analysis/carbon_fullyear.py writes data/carbon_fullyear_results.json and data/caiso_hourly_intensity.csv.
Caveats: Check SDG&E rates in January and June, 	The main plan table excludes TOU-DR-P event surcharges.
Caveats: Check SDG&E rates in January and June, 	The separate interval-valued screen uses assumed event dates.
Ceilings discount savings at 5% per year, assume	Simple payback divides the assumed complete extra cost by its own extra annual saving.
Ceilings discount savings at 5% per year, assume	These discounted ceilings precede unknown maintenance, subscription, replacement, and transition costs.
Change in signed annual credit balance before se	Change in signed annual credit balance before settlement (negative = lower)
Charging uses solar surplus first, then super-of	Tesla's official datasheet gives continuous charge caps of 5 kW for one PW3 and 8 kW with Expansion; the expansion changes only the charge rating.
Charging uses solar surplus first, then super-of	That whole-interval test is separate from the EV session detector; the free schedule change moves only the detected EV energy in those intervals.
Charging uses solar surplus first, then super-of	The battery never serves intervals that import at 2.5 kW or more outside on-peak.
Cheap-hour charging can increase imports while s	Battery discharge is not a net energy saving: charging also incurs losses and standby use.
Cheap-hour charging does not cut the annual peak	Cheap-hour charging does not cut the annual peak.
Cheap-hour charging does not cut the annual peak	Summer and winter together cover the observation year, not weather uncertainty.
Cheap-hour charging does not cut the annual peak	The no-hardware peak is 20.16 kW.
Check export-capable Rule 21 interconnection bef	A storage-only addition keeps the remaining legacy term unless the NEM-ST SC 9(d) SGIP exception applies.
Check how the two cars share the installed charg	That illustration does not establish two chargers here.
Check manufacturer enrollment if DSGS revenue af	It does not establish whether an eligible aggregator accepts new households.
Check manufacturer enrollment if DSGS revenue af	The 2026 restriction permits only VPP aggregators active in October 2025.
Check the EV schedule first; request a battery q	Check the EV schedule first; request a battery quote only against the remaining bill.
Check the EV schedule first; request a battery q	The free-change saving is an unrestricted compliance scenario: the model applies no trip deadline and no vehicle-availability check.
Check the EV schedule first; request a battery q	The saving from a specific charging schedule with actual departures is not determined.
Climate Zone: Coastal (not Inland)	Climate Zone: Coastal (not Inland)
Collected production and weather history needs a	Clear-sky solar geometry alone, calculated with the cloud-free Haurwitz model, varies only about 0.15% per year across the span.
Collected production and weather history needs a	It cannot explain the production swing, but it does not isolate the remaining causes.
Collected production and weather history needs a	No narrower range or bound on true degradation follows from these checks.
Compare hardware after the free schedule change.	Before that change, one hypothetical Tesla Powerwall 3 models $2,464/yr with the published policy versus $1,718 with evening-only dispatch.
Compare the named equipment baskets before choos	The component subtotals exclude installation, tax and ownership costs.
Component health: undetermined from the saved da	Component health: undetermined from the saved daily series.
Component prices were checked on 2026-10-24. The	US sales tax remains excluded.
Confidence labels: Measured means read from mete	A modeled label does not establish complete bill reconciliation.
Confidence labels: Measured means read from mete	Estimated means approximate inputs or limited observations.
Confidence labels: Measured means read from mete	Modeled means calculated under stated assumptions.
Confidence labels: Measured means read from mete	The bill evidence states the unresolved gap.
Consider expansion later if outage experience ch	Compatible PW3 units support up to three expansions.
Coverage gaps and unknown sensing location and a	Coverage gaps and unknown sensing location and accuracy prevent a continuous-compliance conclusion.
Coverage gaps and unknown sensing location and a	The study does not establish zero production loss; causal lost kWh and dollars remain undetermined.
DSGS VPP backtest (§6): analysis/dsgs_vpp_backte	DSGS VPP backtest (§6): analysis/dsgs_vpp_backtest.py replays the real 2025 DSGS event calendar against measured household load and a hypothetical Powerwall 3.
DSGS VPP backtest (§6): analysis/dsgs_vpp_backte	The DSGS tornado calculation in extended_findings.py reads that artifact without recomputation.
Daily range: mean 45.2 kWh · best ~63 · worst 2.	Daily range: mean 45.2 kWh · best ~63 · worst 2.0; the daily total does not establish its cause
Data sources: SDG&E My Energy Center: Green Butt	Data sources: SDG&E My Energy Center: Green Button 15-minute interval export and plan-comparison tool capture · Enphase Enlighten: SAM 8760 hourly consumption reports (2025 & 2026), Site Energy Production daily report (CT meter), Devices inventory (30 × IQ7X, IQ Gateway, production records; SAM sensing point unresolved) · PVOutput: public daily generation records (10.05 kW DC system).
Day-ahead, perfect same-day information (same on	Day-ahead, perfect same-day information (same one-day-at-a-time planning, no forecast error)
Defer rooftop expansion pending connection, sett	The array exports 60% of production, with $2,106–2,458/yr of pre-settlement NEM 2.0 grandfathering
Delta Pro 3; equipment only	Delta Pro 3; equipment only
Delta Pro 3; equipment only	Delta Pro 3; equipment only
Delta Pro 3; equipment only	Delta Pro 3; equipment only
Delta Pro 3; equipment only	Delta Pro 3; equipment only
Delta Pro Ultra X; equipment only	Delta Pro Ultra X; equipment only
Delta Pro Ultra X; equipment only	Delta Pro Ultra X; equipment only
Delta Pro Ultra X; equipment only	Delta Pro Ultra X; equipment only
Delta Pro Ultra X; equipment only	Delta Pro Ultra X; equipment only
Delta Pro Ultra; equipment only	Delta Pro Ultra; equipment only
Delta Pro Ultra; equipment only	Delta Pro Ultra; equipment only
Delta Pro Ultra; equipment only	Delta Pro Ultra; equipment only
Delta Pro Ultra; equipment only	Delta Pro Ultra; equipment only
Delta Pro Ultra; two batteries, without Smart Ho	Delta Pro Ultra; two batteries, without Smart Home Panel
Direction A compares the same CCA-era usage at C	The comparison covers energy only.
Direction A prices each printed rate segment sep	The calculation excludes mixed-sign cells instead of blending their segments.
Direction A — this household's CCA-era kWh, pric	Direction A — this household's CCA-era kWh, priced once at what CEA charged and once at SDG&E's same-date bundled comparison, energy-only, net-import cells only
Direction B prices seven bundled-era periods, 21	CEA did not serve the household during the bundled periods, so no CCA rate from those dates anchors the comparison.
Direction B prices seven bundled-era periods, 21	Do not average the two cases.
Direction B prices seven bundled-era periods, 21	Ten more cells are excluded as net exports; their hypothetical CEA credit of −$472.80 is also one side alone.
Direction B — the 7 bundled-era periods on file 	Direction B — the 7 bundled-era periods on file (May 25 to December 26, 2024), repriced at the flat rate CEA charged later, net-import cells only
Does a home battery pay for itself: which one, d	Controller value, program revenue, and backup use separate assumptions.
EV charging discipline: $1,222/yr at 100% compli	EV charging discipline: $1,222/yr at 100% compliance, $1,010 at 80%: compliance scenarios with no trip deadline or vehicle-availability check; the 80% figure is one seeded draw (delays in §9).
EV charging discipline: $1,222/yr at 100% compli	The dollar share of each time band is not determined.
EV detection finds 1,253 kWh across 50 sessions 	Both vehicles were already owned in 2024; earlier EV charging cannot be assumed zero.
EV detection finds 1,253 kWh across 50 sessions 	The 2024 production and consumption inputs are estimates because aligned hourly production and SAM load do not cover that window.
EV detection finds 1,253 kWh across 50 sessions 	The private meter archive does not cover the 2024 window, so the EV share of the two-year increase is not determined.
EV-TOU-5 costs least in the comparison below. Ea	The bundled column uses SDG&E's bundled generation rate and carries no PCIA.
EV-TOU-5 wins this separate on-peak-only, interv	EV-TOU-5 wins this separate on-peak-only, interval-valued screen.
EV-TOU-5 wins this separate on-peak-only, interv	TOU-DR-P adds a ~$1.16/kWh surcharge on ~15 assumed event dates.
Each column below compares complete bills after 	Purchase sequence and controller priority answer different questions; neither proves that real controllers coordinate.
Each figure is a change in the signed annual cre	Each figure is a change in the signed annual credit balance before settlement.
Each figure is a change in the signed annual cre	None is a payable bill or a payable-bill reduction.
Each figure is a change in the signed annual cre	That is $386.62 below the $289.60 annual fixed charge, so it is not a payable bill; the settled amount is not determined.
Each figure is a change in the signed annual cre	The model applies no annual true-up, credit forfeiture or minimum charge.
Each hourly curve shows a seasonal average day. 	Exports are surplus after household use, not gross solar production.
Each payback divides the component subtotal by i	A long ratio does not establish equipment life.
Each payback divides the component subtotal by i	It excludes unquoted costs, savings decline, financing, maintenance and replacement.
Each payback divides the component subtotal by i	No federal credit, backup value or program revenue enters these returns.
Each payback in this table is a hardware-only fi	Each payback in this table is a hardware-only figure at an estimated price.
Each payback in this table is a hardware-only fi	Installed payback is not determined until a supported connection has a quote.
Each point divides an assumed complete purchase 	A long ratio does not establish service life.
Each point divides an assumed complete purchase 	Each point divides an assumed complete purchase cost by that purchase's own first-year bill saving.
Each point divides an assumed complete purchase 	Simple payback omits discounting, later savings decline and unknown ownership costs.
Each point divides an assumed complete purchase 	The cost excludes home storage already in the starting case.
Each point divides interval energy by elapsed ho	Physical exports show energy leaving the meter; export-credit assumptions change dollars, not these physical curves.
Each qualifying aggregator's 2026 payment is cap	Acceptance of a new site is not determined; check the manufacturer's program directly.
Each qualifying aggregator's 2026 payment is cap	Each qualifying aggregator's 2026 payment is capped at its October-2025 share of program funds.
Each qualifying aggregator's 2026 payment is cap	New sites do not increase that payment, which can discourage enrollment without prohibiting it.
Each qualifying aggregator's 2026 payment is cap	The anonymized data does not establish this household's aggregator.
Each row re-runs the tiered gas calculation and 	Answering household.appliance_fuels shows which uses exist; it does not measure each use.
Each row re-runs the tiered gas calculation and 	Each row re-runs the tiered gas calculation and real-interval electricity bill at its assumed share.
Each row re-runs the tiered gas calculation and 	Linear scaling cannot reproduce the tier effects.
Each row starts with the existing rooftop, the f	Each row starts with the existing rooftop, the free schedule change and no added hardware.
Each row starts with the existing rooftop, the f	The rows share the main balcony output cap.
Each row starts with the existing rooftop, the f	The storage-only row holds its output cap equal to the combined case.
Evening-only (4–9pm)	Evening-only (4–9pm)
Every 2025 event hour was a mandatory monthly te	Every 2025 event hour was a mandatory monthly test; none was a real grid emergency.
Every 2025 event hour was a mandatory monthly te	None of the season's "Capacity" (LMP-triggered) or "Energy-Only" event hours occurred, per the CEC's data dictionary and confirmed against all 361,008 rows of the underlying dispatch dataset.
Every case keeps the existing rooftop and starts	No battery is installed.
Every row uses a repeatable annual charge cycle.	Without this step, larger packs gain free starting energy before the EV change or strand unpaid ending energy afterward.
Evidence labels distinguish measured meter and b	The methodology states their limits.
Excluded from Direction A — 14 net-export cells,	Excluded from Direction A — 14 net-export cells, CEA's actual credit
Excluded from Direction A — 4 mixed-sign cells, 	Excluded from Direction A — 4 mixed-sign cells, CEA's actual charge
Expanding Stream storage from 7.68 to 11.52 kWh 	Expanding Stream storage from 7.68 to 11.52 kWh adds little at the lower output cap.
Expanding Stream storage from 7.68 to 11.52 kWh 	The output limit changes the return on added capacity.
Extended findings (§6 resilience + DSGS tornado-	The "What to do Monday" appendix is content-only; it introduces no new artifacts.
Extra saving is the bill with home storage alone	They describe controller priority; they do not bound model uncertainty.
Extra saving is the bill with home storage alone	Total saving compares all added hardware with the existing rooftop after the free schedule change, with no added hardware.
Five-/ten-year ceilings assume continued operati	Warranty duration does not prove equipment life.
Five-year ceiling	Five-year ceiling
Five-year extra-cost ceiling	Five-year extra-cost ceiling
Five-year extra-cost ceiling	Five-year extra-cost ceiling
Five-year total initial-cost ceiling	Five-year total initial-cost ceiling
Fix EV charging timing. Moving all of it to supe	Both are modeled compliance scenarios with no trip deadline or vehicle-availability check; the 80% figure is one seeded draw.
Fix EV charging timing. Moving all of it to supe	Shifting an assumed 25% of on-peak house load adds about $479/yr as a separate stretch case; the model identifies no appliance.
Fix EV charging timing. Moving all of it to supe	The dollar share of each time band is not determined.
For EV-TOU-5, it replaces the $16 monthly Basic 	No adopted escalation exists in the source evidence; the AB 23 repeal effort failed in February 2026.
For larger additions, SC 9(b) offers separate in	Whether exceeding the limit ends the existing array's legacy treatment is not determined; it depends on the proposed connection.
For qualifying receptacle PV, the statutory 1.2 	For qualifying receptacle PV, the statutory 1.2 kW aggregate AC limit applies per dwelling.
For qualifying receptacle PV, the statutory 1.2 	More battery capacity extends duration; it does not raise that limit.
For that same standalone case, reserve from 10% 	These are separate one-variable stresses; they do not describe combined downside or joint-system results.
For the separate generic 3.84 kWh/1.2 kW storage	For the separate generic 3.84 kWh/1.2 kW storage case, solar-only/grid-only/mixed charging saves $434/$764/$666/yr.
For the separate generic 3.84 kWh/1.2 kW storage	Grid-only beats this simple mixed policy because charging priorities and forgone export credits matter.
For the separate generic 3.84 kWh/1.2 kW storage	It does not prove that grid-only is best for every controller or connection.
For the three priced cells, the data supports tw	Their $34.16 difference is the price/quantity interaction; it is not assigned to either side.
Four policies simulate 15-minute operation for o	Evening-only dispatch saves $1,718/yr; adding 6am to 9am house load saves $1,952.
Fourteen net-export cells are excluded. Their ac	Comparing those cells needs a reconstruction of the bundled annual true-up, which this analysis does not attempt.
Fourteen net-export cells are excluded. Their ac	Fourteen net-export cells are excluded.
Fourteen net-export cells are excluded. Their ac	Its zero entry does not mean an export tariff of zero.
Fourteen net-export cells are excluded. Their ac	SDG&E prints no same-date bundled comparison for these cells because their NEM energy value defers to annual true-up.
Fourteen net-export cells are excluded. Their ac	That amount is CEA's side alone; it is not a provider difference.
Fourteen net-export cells are excluded. Their ac	The bundled credit for the same exports is not determined, and a bundled credit equal to CEA's gives a $0 provider difference on these cells.
Fourteen net-export cells are excluded. Their ac	The credit therefore establishes neither the size nor the direction of the export effect.
Free win: fully super-off-peak EV charging (sess	The free-change saving is an unrestricted compliance scenario: the model applies no trip deadline and no vehicle-availability check.
Free win: fully super-off-peak EV charging (sess	The saving from a specific charging schedule with actual departures is not determined.
Gas Energy Charge uses each segment's rate and c	Their boundaries borrow the Gas Energy Charge dates only where the printed fee therms equal the day-count proration of those dates.
Generic home storage alone saves $1,964/yr at 13	Do not add this table's increment to that canonical saving.
Generic home storage alone saves $1,964/yr at 13	Generic home storage alone saves $1,964/yr at 13.5 kWh or $2,490/yr at 27 kWh on this study's schedule and assumptions.
Generic home storage alone saves $1,964/yr at 13	The canonical price-aware purchase case above instead gives $2,378/yr after the free change, with no standing reserve.
Holding 1.03 kW across the entire year gives a m	Agreement does not independently check those shared inputs.
Holding 1.03 kW across the entire year gives a m	Both use the same meter series, constant-floor assumption, and analysis/rates.py rates.
Home 13.5 kWh + Panels + portable battery; no ex	Home 13.5 kWh + Panels + portable battery; no extra credit
Hypothetical credit	Hypothetical credit
Hypothetical credit	Hypothetical credit
Hypothetical credit	Hypothetical credit
Hypothetical credit	Hypothetical credit
Hypothetical credit	Hypothetical credit
Hypothetical credit	Hypothetical credit
Hypothetical credit	Hypothetical credit
Hypothetical credit	Hypothetical credit
Hypothetical credit	Hypothetical credit
Hypothetical credit	Hypothetical credit
Hypothetical credit	Hypothetical credit
Hypothetical credit	Hypothetical credit
Hypothetical credit	Hypothetical credit
Hypothetical credit	Hypothetical credit
Hypothetical credit	Hypothetical credit
Hypothetical credit	Hypothetical credit
Hypothetical credit	Hypothetical credit
Hypothetical credit	Hypothetical credit
Hypothetical credit	Hypothetical credit
Hypothetical credit	Hypothetical credit
Hypothetical credit	Hypothetical credit
Hypothetical credit	Hypothetical credit
Hypothetical extra-export credit	Hypothetical extra-export credit
Hypothetical extra-export credit	Hypothetical extra-export credit
If an AC replacement is already due, the furnace	That crossover ranks standalone paybacks; it does not establish an installation order.
If an AC replacement is already due, the furnace	The installation order is also not determined at any illustrated share, because the record lacks the installation dates, a discount rate and the decision objective.
If home storage is also proposed, use the joint 	Neither standalone savings nor advertised equipment prices establish the joint purchase payback.
If the 30% federal ITC was claimed, the $26,492 	In the main scenario, the dated part of 2024 places the crossing no earlier than Aug 1, 2024.
If the 30% federal ITC was claimed, the $26,492 	In the scenario without the March and April window, the dated part gives no bound.
If the 30% federal ITC was claimed, the $26,492 	Qualification of 2019 systems does not establish that the household claimed it.
If the 30% federal ITC was claimed, the $26,492 	The committed daily production series do not cover 2024 from January 1, so the calendar date is not determined.
If the battery will export for VPP revenue, ask 	This step does not describe the separate exemption for a qualifying SB 868 device.
Immaterial to the recommendation (EV-TOU-5 uses 	Immaterial to the recommendation (EV-TOU-5 uses no baseline); only nudges the already-losing TOU-DR plans.
Inverter clipping: sampled curves and annual-los	Inverter clipping: sampled curves and annual-loss limits
Inverters: 30 × Enphase IQ7X microinverters (IQ7	A peak below the nameplate ceiling does not establish annual clipping loss
Is the service voltage within specification, and	Formal compliance and causal energy or dollar loss remain not determined.
July has a test before the measured window, on J	July earns no modeled revenue because the month is incomplete.
Keep healthy equipment unless fault evidence sup	Keep healthy equipment unless fault evidence supports replacement.
Keep healthy panels and microinverters unless fa	A proposed addition also needs a clear tariff treatment: the model values the existing NEM 2.0 grandfathering at $2,106 to $2,458/yr before settlement.
Keep healthy panels and microinverters unless fa	Keep healthy panels and microinverters unless fault evidence supports replacement.
Large loads run during 4–9pm on-peak: Intervals 	No matched re-bill prices moving this load.
Large loads run during 4–9pm on-peak: Intervals 	The session detector assigns 911.0 kWh of that to EV charging; the other 1,695.9 kWh is not detected EV charging.
Larger additions can use a separate eligible tar	That status has a pre-settlement scenario value of $2,106.33–$2,458.39/yr (§13).
Larger additions can use a separate eligible tar	Whether exceeding the limit ends the existing array's NEM 2.0 status is not determined.
Lifetime payback (§11): The model multiplies eac	That value comes from a no-solar counterfactual using the recent SAM hourly load and NEM netting.
Lifetime payback (§11): The model multiplies eac	The model calculates no uncertainty interval for crossover dates.
Low-import days measured selection: 11 days with	Occupancy is not established.
Low-import days measured selection: 11 days with	This summarizes the same utility meter series; it does not measure unattended load.
March 8, 2026 uses the month's hour-of-day means	They do not estimate the marginal emissions caused or avoided by an added kWh; that method can give a different result.
Matched panel returns: each battery with and wit	Matched panel returns: each battery with and without new PV
Measure a selected appliance before applying who	Measure a selected appliance before applying whole-meter savings to an appliance-only connection.
Midday exports earn little. Since the 2026 TOU c	The lower surplus credit does not apply here (§8).
Modeled annual balance before settlement at cons	Both figures are signed annual balances before settlement.
Modeled annual balance before settlement at cons	Both figures are signed annual balances before settlement.
Modeled annual balance before settlement at cons	It is not directly comparable with these balances; §10 decomposes the gap.
Modeled annual balance before settlement at cons	Modeled annual balance before settlement at constant 2026-06-01 rates: $1,302/yr, against $4,901/yr with no changes.
Modeled annual balance before settlement at cons	Modeled annual balance before settlement at constant 2026-06-01 rates: $3,679/yr, against $4,901/yr with no changes.
Modeled annual balance before settlement at cons	Neither is a payable bill, and the settled amount is not determined.
Modeled annual balance before settlement at cons	Neither is a payable bill, and the settled amount is not determined.
Modeled annual balance before settlement at cons	The $3,282 actual covers a different window, June 27, 2025–June 26, 2026, and is not directly comparable (§10).
Modeled hardware-only battery payback before and	Installed payback is not determined until a supported connection has a quote.
Modeled hardware-only battery payback before and	Modeled hardware-only battery payback before and after the free change, at an estimated price.
Modeled hardware-only battery payback before and	Price-aware controls need checks (~8.4 yr evening-only on the load before the change)
Modeled pre-settlement NEM 2.0 value is $2,106–2	Modeled pre-settlement NEM 2.0 value is $2,106–2,458/yr; overnight grid power runs 416 kg CO₂/yr dirtier than midday for the same load
Monthly savings equal the starting equipment's m	Asterisks mark partial July buckets; neither bucket is annualized.
Monthly savings equal the starting equipment's m	The two bars show separate extra-export-credit assumptions.
More solar? Defer the purchase. The 10.05 kW arr	Original capacity and remaining conventional rooftop headroom are not determined.
Moving an assumed 25% of 4–9pm house load adds a	Moving an assumed 25% of 4–9pm house load adds a modeled $479/yr, for $1,701 total.
Moving an assumed 25% of 4–9pm house load adds a	The share is an assumption; the model identifies no appliance.
Moving on-peak one hour later raises the modeled	The added 9–10pm hour imports grid power with no solar offset.
NBC applies to the positive remainder of imports	§3 defines these charges; §14 gives the bill evidence and limits on the utility mechanics.
NBC are charges on eligible grid consumption. Ea	The bill-derived model instead charges NBC on each interval's positive net (§14); this table does not use that basis.
NBC are charges on eligible grid consumption. Ea	The credit stops at 130% of the Coastal allowance: 9.0 kWh/day in summer and 9.2 in winter.
NBC are charges on eligible grid consumption. Ea	This table's pricing therefore equals netting within each month and period at the rate excluding NBC, with NBC charged on every imported kWh.
NBT counterfactual & price map (§13): the princi	NBT counterfactual & price map (§13): the principal comparison uses the published hourly export schedule and the stated CEA component assumptions (data/nem3_grandfathering.json).
NEM-ST SC 1(f), sheet 6 specifies metered-interv	This supports the basis; it does not prove exact utility replication.
NEM-ST SC 1(f), sheet 6 specifies metered-interv	Utility interval mapping, precision, grouped rounding, rate segmentation, and midnight cutoffs remain unresolved.
New PV follows the existing rooftop production s	New PV follows the existing rooftop production shape, not measured balcony placement.
New PV follows the existing rooftop production s	The table assumes whole-meter load access and no separate NEM home battery.
No aligned 2024 hourly shape is available to che	Both cases assign under 30 kWh to the array and roughly 480 kWh to consumption, conditional on their assumed shapes and endpoint calibration.
No aligned 2024 hourly shape is available to che	No aligned 2024 hourly shape is available to check the assumption.
No battery (modeled)	No battery (modeled)
No battery is installed. Every battery result be	No battery is installed.
No battery is installed. Every battery result be	Projections use rates effective June 1, 2026, not a forecast of future rates.
No battery is installed. These cases estimate pu	No battery is installed.
No battery is installed. These cases estimate pu	Storage-only additions ordinarily retain NEM 2.0 through about late 2039, subject to the SGIP exception.
No documented sampled exceedance supports a util	A customer can request an SDG&E investigation of a suspected problem without prior calibrated measurements.
No documented sampled exceedance supports a util	No documented sampled exceedance supports a utility-violation claim.
No extra credit	No extra credit
No extra credit	No extra credit
No extra credit	No extra credit
No extra credit	No extra credit
No extra credit	No extra credit
No extra credit	No extra credit
No extra credit	No extra credit
No extra credit	No extra credit
No extra credit	No extra credit
No extra credit	No extra credit
No extra credit	No extra credit
No extra credit	No extra credit
No extra credit	No extra credit
No extra credit	No extra credit
No extra credit	No extra credit
No extra credit	No extra credit
No extra credit	No extra credit
No extra credit	No extra credit
No extra credit	No extra credit
No extra credit	No extra credit
No extra credit	No extra credit
No extra credit	No extra credit
No extra-export credit	No extra-export credit
No extra-export credit	No extra-export credit
No furnace heat-pump model or nameplate MCA is s	No furnace heat-pump model or nameplate MCA is selected, so that remaining capacity does not establish a pass.
No furnace heat-pump model or nameplate MCA is s	The summer-only measurement gap for winter heating demand also remains.
No hardware cost. Make this change before the ba	No hardware cost.
No home storage	No home storage
No home storage	No home storage
No home storage	No home storage
No home storage	No home storage
No home storage	No home storage
No home storage	No home storage
No home storage	No home storage
No home storage	No home storage
No home storage	No home storage
No home storage; Panels + portable battery	No home storage; Panels + portable battery
No home storage; Panels + portable battery	No home storage; Panels + portable battery
No home storage; Panels only	No home storage; Panels only
No home storage; Panels only	No home storage; Panels only
No incentive enters these calculations. The sour	It excludes space-heating HVAC.
No incentive enters these calculations. The sour	No incentive enters these calculations.
No incentive enters these calculations. The sour	SDG&E's electrification page names no dedicated HVAC heat-pump rebate.
No incentive is credited. Official SGIP announce	No incentive is credited.
No incentive is credited. Official SGIP announce	That establishes neither household eligibility nor available funding.
No new homeowner federal credit enters these cos	Federal credit guidance excludes property placed in service after December 31, 2025.
No new homeowner federal credit enters these cos	No new homeowner federal credit enters these costs.
No — the battery widens EV-TOU-5's lead over EV-	No — the battery widens EV-TOU-5's lead over EV-TOU-2 from $961/yr to $1,660/yr
On narrow screens, scroll the table sideways to 	On narrow screens, scroll the table sideways to see both output limits.
On priced net-import energy, the CCA (Clean Ener	The CCA credited $338.87 on 14 excluded net-export cells.
On priced net-import energy, the CCA (Clean Ener	The bundled credit for them is not determined, which leaves the whole-household answer unsettled.
On the furnace's standalone install-cost basis, 	That crossover ranks standalone paybacks; it does not establish an installation order.
On the furnace's standalone install-cost basis, 	The actual share is not verified.
On the furnace's standalone install-cost basis, 	The installation order is not determined at any illustrated share, because the record lacks the installation dates, a discount rate and the decision objective.
On the matched June 2026 basis the same cases gi	No published schedule case repays that cost within 15 years; the shortest payback is 50.5 years, on the super-off-peak schedule at COP 4.2.
On the matched June 2026 basis the same cases gi	With no positive saving, 4 have no payback: the on-peak schedule at COP 3.5, 4.2 and 2.8 and the uniform schedule at COP 2.8.
On the matched June 2026 basis, the installation	If the furnace follows the water heater, its incremental saving is $39.91/yr, for a final-step payback of 364.0 years; as the only conversion, its standalone payback is 242.1 years.
On the matched June 2026 basis, the installation	If the water heater follows the furnace, its incremental saving is $103.48/yr, for a final-step payback of 40.6 years; as the only conversion, its standalone payback is 34.0 years.
On the matched June 2026 basis, the installation	On the matched June 2026 basis, the installation order is not determined, because the record lacks the installation dates, a discount rate and the decision objective.
On the matched June 2026 basis, the installation	Two illustrative sequences price each appliance as the final step.
On the matched June 2026 basis, with $379.86 of 	It is not a forecast; the better predictor of a future year is not determined.
On the unverified 100%-water-heater-share basis,	It excludes any unpriced third gas use, so it is not a confirmed close-the-meter payback.
On the unverified 100%-water-heater-share basis,	On the unverified 100%-water-heater-share basis, both installations cost $18,729 and jointly save $203.91/yr, a 91.8-year simple payback.
On the unverified 100%-water-heater-share basis,	That basis applies one June 2026 gas price to winter therms and is not a forecast.
On-peak grid imports fall 78% with one Powerwall	The model excludes intervals that import at 2.5 kW or more outside on-peak from battery service, which leaves the remaining 6–9am imports.
On-peak share of grid imports (battery scenario 	On-peak share of grid imports (battery scenario only)
On-peak-only simulation (current behavior) model	On-peak-only simulation (current behavior) modeled
One Powerwall 3 then adds $2,378/yr, for about 6	Installed payback is not determined until a supported connection has a quote.
One Powerwall 3 then adds $2,378/yr, for about 6	One Powerwall 3 then adds $2,378/yr, for about 6.1 years hardware-only simple payback at the estimated price.
One Powerwall 3 then adds $2,378/yr, for about 6	The seven-input uncertainty model repays within the 10-year warranty on every tested draw, conditional on its stated assumptions.
One aggregate controller and total standby apply	Actual panel placement, electrical matching, circuit access and controller coordination remain unmeasured.
One aggregate controller and total standby apply	The AC-coupled PV proxy clips output before storage and excludes direct-DC clipping recovery.
One more kW of panels earns about $481/yr modele	That ratio compares two modeled values; it is not an amount this addition puts at risk.
Other off-peak hours: The detector finds 1,395.4	It combines morning and afternoon hours, so it does not establish how much charging ran past 6am.
Other off-peak hours: The detector finds 1,395.4	The dollar share of this band is not determined.
Package savings compare runs of analysis/behavio	No federal ITC enters the model because it expired after 2025.
Package savings compare runs of analysis/behavio	SGIP is not assumed.
Package savings compare runs of analysis/behavio	Simple paybacks exclude discounting and escalation, so an escalation assumption does not change them.
Package savings compare runs of analysis/behavio	The escalation scenarios in §13 grow annual savings instead, and each rate there is assumed.
Panel space is a separate blocker. The panel has	The furnace heat pump reuses the AC circuit and frees no space.
Panel space is a separate blocker. The panel has	The gas water heater has no existing 240 V circuit to reuse.
Panel-only subtotal payback	Panel-only subtotal payback
Panels + portable battery; hypothetical credit	Panels + portable battery; hypothetical credit
Panels + portable battery; hypothetical extra cr	Panels + portable battery; hypothetical extra credit
Panels + portable battery; hypothetical extra cr	Panels + portable battery; hypothetical extra credit
Panels + portable battery; no extra credit	Panels + portable battery; no extra credit
Panels + portable battery; no extra credit	Panels + portable battery; no extra credit
Panels + portable battery; no extra credit	Panels + portable battery; no extra credit
Panels add 1 kW DC beside the existing rooftop. 	Each addition uses a 0.8 kW AC output cap; the combined case shares that cap.
Panels add 1 kW DC beside the existing rooftop. 	The matched screen states the operating assumptions.
Panels and storage share some of the same opport	A panel added after portable storage earns only its own incremental saving.
Panels only	Panels only
Panels only	Panels only
Panels only, storage only, or both without home 	Panels only, storage only, or both without home storage
Panels only; hypothetical extra credit	Panels only; hypothetical extra credit
Panels only; no extra credit	Panels only; no extra credit
Past 27 kWh after the EV change, extra capacity 	Matching starting and ending charge removes a boundary effect that could otherwise distort this curve.
Past 27 kWh after the EV change, extra capacity 	The remaining expensive imports limit the result.
Payback sensitivity (tornado) modeled: around th	It appears only as an additional dollar amount above.
Perfect information separates forecast error fro	Each daily plan assigns no value to charge left after midnight, including energy for the next morning.
Perfect information separates forecast error fro	Perfect information separates forecast error from the one-day planning limit.
Perfect information separates forecast error fro	With no forecast error, the same daily scheduler saves $2,535.18/yr, only $8.29 below the annual optimum.
Plan-matrix scope: The §3 and §4 comparisons ran	Canonical bill-derived rates exist only for the billed plan, so a full ranking on those rates is not determined. analysis/battery_plan_matrix.py prices the §6 dispatch under each top-three plan's rates.
Plan-matrix scope: The §3 and §4 comparisons ran	It writes data/battery_plan_matrix.json and checks its no-battery column against data/plan_results.csv.
Plan-matrix scope: The §3 and §4 comparisons ran	The methods differ in rates, channel treatment and NBC basis; the cause of that difference is not determined.
Plan-matrix scope: The §3 and §4 comparisons ran	They price import and export channels separately and do not use the positive-interval NBC basis.
Plan: stay on EV-TOU-5. It is the cheapest table	It is the cheapest table-rate plan priced without a battery, about $961/yr ahead of the runner-up.
Portable battery only	Portable battery only
Portable battery only; 0.8 kW output	Portable battery only; 0.8 kW output
Portable battery only; 0.8 kW output	Portable battery only; 0.8 kW output
Portable battery only; matched output cap	Portable battery only; matched output cap
Pre-staging leaves 23 of 46 hours below the deli	Pre-staging leaves 23 of 46 hours below the delivery threshold, versus 24 without it.
Pre-staging leaves 23 of 46 hours below the deli	The load and event calendar are measured; the battery and same-day household notice are assumed.
Pre-staging leaves 23 of 46 hours below the deli	This combined calendar still represents no single household's realizable result.
Present-NBT repricing gives the matched portable	It does not optimize NBT dispatch or establish payable-bill savings, an NBT price ceiling, NPV or payback.
Present-NBT repricing gives the matched portable	NEM retained with no extra credit is a different case.
Present-NBT repricing gives the matched portable	Present-NBT repricing gives the matched portable-only row $752 to $778 and credited PV-only $122 to $171 in annual signed ledger deltas before settlement.
Present-NBT repricing stays separate from NEM re	Its signed ledgers precede settlement; they establish no payable-bill saving or payback.
Present-NBT repricing stays separate from NEM re	Ordinary Stream-fed home outlets lose supply during an outage; constant-load runtime arithmetic does not establish circuit coverage.
Present-NBT repricing stays separate from NEM re	Present-NBT repricing stays separate from NEM retained with no extra credit.
Price panels against their own saving. After mat	After matched 0.8 kW portable output, panels add $456/yr with hypothetical extra credit or $140/yr without it.
Price panels against their own saving. After mat	These budgets exclude direct-DC clipping recovery.
Production: 16,502 kWh/yr (CT meter; PVOutput an	Production: 16,502 kWh/yr (CT meter; PVOutput and derived series agree within ±2%, an arithmetic consistency check; their independence is not determined)
Published DSGS settlements supply the $/kW payme	DSGS permits revenue alongside bill savings, but this partial-season backtest is never annualized or folded into package payback (§7).
Published DSGS settlements supply the $/kW payme	Tesla's $150–350/season cap provides only a rough check on its scale.
Purchase dates and odometers imply about 34,000 	This checks the scale of the records; it does not measure efficiency for the analysis year or explain differences from rated efficiency.
Qualifying receptacle-connected PV systems have 	A component listing alone does not certify the complete system.
Qualifying receptacle-connected PV systems have 	Qualifying receptacle-connected PV systems have a 1,200 W aggregate AC limit per dwelling.
Qualifying receptacle-connected PV systems have 	The chaptered text grants approval relief and permits simple online notice; notice cannot require approval.
Question 10: modeled NEM 2.0 grandfathering valu	Question 10: modeled NEM 2.0 grandfathering value before settlement: $2,106.33–$2,458.39/yr modeled
Quiet-night floor method (usage evidence): analy	Any interval at or above 2 kW excludes that whole night.
Quiet-night floor method (usage evidence): analy	The gate records behavior without establishing its cause.
Quiet-night load: its cost and evidence limits	Quiet-night load: its cost and evidence limits
Quiet-night load: selection, annual cost and exc	Quiet-night load: selection, annual cost and excluded savings
Record the criteria before the schedule change. 	Dollar comparisons need matched usage, weather, and rate assumptions:
Refresh after a new tariff takes effect or new u	Refresh after a new tariff takes effect or new usage and bill evidence arrives; the dates above are check reminders, not an exhaustive schedule.
Remaining headroom under the tariff's expansion 	Remaining headroom under the tariff's expansion allowance is not determined, and neither is whether the priced 1 kW fits within it.
Remaining headroom under the tariff's expansion 	Whether exceeding the allowance ends the existing array's tariff treatment is also not determined.
Removing gas saves the highest remaining tier fi	The appliance assigned to those therms does not change that rule.
Removing gas saves the highest remaining tier fi	The furnace remains in the water-heater-only case, just as the floor remains in the furnace-only case.
Repowering has no demonstrated economic case her	It does not show that replacement panels recover their cost.
Repowering has no demonstrated economic case her	Repowering has no demonstrated economic case here.
Repowering has no demonstrated economic case her	The data does not isolate true degradation or establish a failed component.
Request PW3 and IQ 10C quotes that include panel	New-site acceptance remains undetermined, and no SGIP incentive enters the estimate.
Request PW3 and IQ 10C quotes that include panel	The bills show no CEA relief credit; see §10.
Request a panel and service capacity check with 	Ask the installer to check that combination and any needed schedule limits (§6).
Request a quote for a connection this panel supp	Installed payback is not determined until a supported connection has a quote.
Request a quote for a connection this panel supp	The breaker-position test is not determined.
Request a quote for a connection this panel supp	The record lists four alternative connections and prices none.
SB 868 was signed September 30, 2026 as Chapter 	This is an effective-date inference; the exemption is not effective on this report date.
SGIP ratepayer-budget closure does not mean ever	Household eligibility and available funding remain undetermined (checked October 22, 2026).
SGIP ratepayer-budget closure does not mean ever	SGIP ratepayer-budget closure does not mean every budget closed.
Same battery, no new panels: saving/yr	Same battery, no new panels: saving/yr
Saves ~$218/yr more than MID in the integrated p	Once the EV load moves to super-off-peak, there isn't enough expensive load left for the second pack to serve.
Seasonal totals cannot supply the missing hourly	ASHRAE's pickup-load convention supports overnight/pre-dawn concentration as physically plausible, without establishing this home's schedule.
Seasonal totals cannot supply the missing hourly	November to March has 8,708 kWh imported and 3,645 kWh exported, but those totals do not show solar available during heating intervals.
Seasonal totals cannot supply the missing hourly	Seasonal totals cannot supply the missing hourly schedule.
See §8: the archived power sample does not measu	See §8: the archived power sample does not measure full-year clipping loss or establish an upgrade payback.
Separately, the statements' printed charges of $	It is not the value of the unallocated heating therms.
Service voltage: sampled results do not establis	Service voltage: sampled results do not establish production loss
Set weekday charging in the Tesla app to midnigh	The §9 model moves charging to any later super-off-peak interval with room; it does not price this schedule, so the saving of this setting is not determined.
Shared AC cap	Shared AC cap
Should I add panels, install higher-capacity pan	Remaining headroom, component faults, and annual clipping loss remain not determined.
Should I electrify gas appliances? Appliance sha	Electrical fit and gas-account closure remain unresolved.
Simple payback depends on the heating schedule. 	No published schedule case repays that cost within 15 years; the shortest payback is 46.2 years, on the super-off-peak schedule at COP 4.2.
Simple payback depends on the heating schedule. 	The household's actual heating schedule is not determined.
Simple payback depends on the heating schedule. 	With no positive saving, 3 have no payback: the on-peak schedule at COP 3.5, 4.2 and 2.8.
Since the 2026 TOU change, a midday exported kWh	That cell alone cannot price the year's exports.
Site limit. The 60 A battery breaker is 45 A ove	Site limit.
Site limit. The 60 A battery breaker is 45 A ove	The breaker-position test is not determined.
Site limit. The 60 A battery breaker is 45 A ove	The record lists four alternative connections and prices none.
Solar/load data: The sources are Enphase SAM 876	That agreement is arithmetic consistency; the independence of the PVOutput and Enphase series is not determined.
Source: portable solar and storage artifact, cha	Actual cost and actual payback remain unknown.
Sources for the comparison, operating accounts a	The study states the connection and source limits.
Specific yield: 1,642 kWh/kW/yr · capacity facto	Specific yield: 1,642 kWh/kW/yr · capacity factor ~18.7%; component health remains undetermined
Standard baskets include 1.6 kW DC of Renogy pan	It excludes the separate US allowance; its freight remains unquoted and excluded.
Start with the free schedule change. Choose eith	Choose either purchase route only after its supported connection and complete cost are clear.
Stay on EV-TOU-5. Change the EV schedule first: 	At 80% compliance, the modeled saving is $1,010/yr in one seeded draw.
Stay on EV-TOU-5. Change the EV schedule first: 	Change the EV schedule first: moving charging into super-off-peak hours saves a modeled $1,222/yr at full compliance, with no new equipment.
Stay on EV-TOU-5. Change the EV schedule first: 	The free-change saving is an unrestricted compliance scenario: the model applies no trip deadline and no vehicle-availability check.
Stay on EV-TOU-5. Change the EV schedule first: 	The saving from a specific charging schedule with actual departures is not determined.
Storage-only additions retain the remaining lega	Storage-only additions retain the remaining legacy term under NEM-ST SC 9(d).
Stream needs its supported phase, circuit and co	Appliance-only access needs measured intervals and startup demand; it cannot claim these whole-meter savings.
Summer's full-window trend is driven by one $0.0	After allowing for the selected break, the interval is −10.01 to +10.05%, which also includes no growth.
Summer's full-window trend is driven by one $0.0	Its 95% interval is −4.73 to +3.95%, which includes no growth.
Summer's full-window trend is driven by one $0.0	Summer growth is also not determined.
Supercharging shift estimated: 1,300 kWh/yr supe	Supercharging shift estimated: 1,300 kWh/yr supercharged at ~$0.45/kWh vs 12.5¢ home super-off-peak is a 32.5¢/kWh spread worth ≤$423/yr, an upper bound since road-trip charging can't move home.
Supporting analysis: controller limits and batte	Supporting analysis: controller limits and battery sizing
Supporting comparison: hardware with on-peak-onl	Supporting comparison: hardware with on-peak-only operation
Supporting comparisons: joint savings, complete 	Supporting comparisons: joint savings, complete costs and component limits
Supporting costs: assumed complete prices and ad	Supporting costs: assumed complete prices and added battery capacity
Supporting decisions: charging policy, stresses,	Supporting decisions: charging policy, stresses, NBT and outage limits
Supporting legal and equipment limits: effective	Supporting legal and equipment limits: effective date, notification, sunset, and backup
Supporting operation: controls, output ratings a	Supporting operation: controls, output ratings and connection assumptions
Supporting prices: component sources and assumed	Supporting prices: component sources and assumed US premiums
Ten-year ceiling	Ten-year ceiling
Ten-year extra-cost ceiling	Ten-year extra-cost ceiling
Ten-year extra-cost ceiling	Ten-year extra-cost ceiling
Ten-year total initial-cost ceiling	Ten-year total initial-cost ceiling
Tesla Charge Stats covers August 2025 to July 20	This comparison cannot isolate charging losses.
Tesla Powerwall 3 (PW3): 11.5 kW discharge capac	It cannot be applied to the price-aware packages below without a matching simulation.
Tesla Powerwall 3 (PW3): 11.5 kW discharge capac	The assumed cost difference is roughly −$1,500; the −$270/yr savings difference belongs to the on-peak-only table above.
That policy avoids 244.1 kg per year net but sav	That policy avoids 244.1 kg per year net but saves only $144.58, against the cost-focused policy's $2,464.25.
The $10.85/yr estimate averages 24 CCA-era billi	It excludes $338.87 of CEA export credits in 14 net-export cells and $23.01 in 4 mixed-sign cells.
The $10.85/yr estimate averages 24 CCA-era billi	It uses each bill's same-date bundled comparison and only the net-import cells this analysis can price.
The $10.85/yr estimate averages 24 CCA-era billi	Neither comparison changes the plan ranking or package recommendation.
The $10.85/yr estimate averages 24 CCA-era billi	Those are CEA's amounts alone; the bundled amounts for the same cells are not determined (§10).
The $136.35 interval-based saving is $68.65/yr b	No matched calculation changes one input at a time between the two, so the split of the gap between those differences is not determined.
The $4,901 modeled annual balance before settlem	Another $488.15, 10.0%, is NBC on positive physical interval net for the no-purchase case.
The $4,901 modeled annual balance before settlem	It is not a payable bill, and the settled amount is not determined.
The $4,901 modeled annual balance before settlem	The $4,901 modeled annual balance before settlement already includes $289.60 of fixed daily charges, 5.9% of that balance.
The $4,901 modeled annual balance before settlem	The fixed charge is the only cost floor unchanged by a purchase.
The $5,900 increment mainly adds outage enduranc	Its ~$218/yr extra saving does not repay the increment within the pack's warranty.
The 2024 pre-cleaning median, 57.8 kWh per day, 	The 2024 pre-cleaning median, 57.8 kWh per day, is the lowest in the table; it does not measure dirt.
The 2024 statement applies $128.39 of NEM genera	Its cause is not established.
The 2024 statement applies $128.39 of NEM genera	That $123.33 change comes directly from the statement line; the analysis does not assign it to price or quantity.
The 2024-08-12 study estimates an 11.8% producti	Future cleaning payback and the best interval remain undetermined; the archived cadence calculation is not reproduced.
The 3%, 5%, 8%, and 12% table therefore stays an	The 3%, 5%, 8%, and 12% table therefore stays an assumed sensitivity.
The 3%, 5%, 8%, and 12% table therefore stays an	This corpus cannot distinguish sustained widening from one redesign followed by two years of variation.
The 3.84 kWh portable runtime example gives 9.14	It includes assumed standby and conversion loss with zero rooftop recharge.
The 3.84 kWh portable runtime example gives 9.14	These are arithmetic runtimes, not measured appliance or household outage coverage.
The 30% federal credit expired December 31, 2025	The DSGS backtest and current CEA program need separate eligibility checks, including the 2026 enrollment limit below.
The 30% federal credit expired December 31, 2025	This analysis assumes no SGIP incentive.
The 80% figure is one seeded draw; it is not an 	Source: data/behavior_rebuild.json → scenario_assumptions.
The 80% figure is one seeded draw; it is not an 	The 25% house-load case moves 777.9 kWh on an assumed share, with no appliance identified.
The 80% figure is one seeded draw; it is not an 	The 80% figure is one seeded draw; it is not an average across draws.
The AC-only comparator is Table 7's $10,431 case	Table 8's $13,808 AC-and-furnace baseline assumes simultaneous failure, which this analysis does not assume.
The AC-only comparator is Table 7's $10,431 case	The AC-only comparator is Table 7's $10,431 case: replace failed AC and retain the furnace.
The Balco Transfer Hub manual supports the Europ	A Smart Home Panel, Gateway or AT1 is a separate connection option, not a mandatory cost in this feed-in proxy.
The Balco Transfer Hub manual supports the Europ	The Delta Pro Ultra X pairing, future US voltage and meter compatibility remain assumptions.
The Balco bundle includes 1.8 kW DC from four 45	It is not a standalone panel quote and is not interchangeable with the standard panel allowance.
The CEC's 2026 restriction is on aggregators; ac	Tesla's own program) may participate in 2026 to those that participated in October 2025; that does not itself bar a new battery from joining an aggregator that already qualifies.
The CEC's 2026 restriction is on aggregators; ac	The CEC's 2026 restriction is on aggregators; acceptance of this household remains unknown.
The DSGS backtest models one revenue route; curr	CEA offers Battery Bonus for eligible homeowners with solar and no battery.
The DSGS backtest models one revenue route; curr	Household acceptance, net savings, NEM treatment, and dispatch terms remain undetermined (checked October 22, 2026).
The DSGS backtest models one revenue route; curr	Its stated fee is $50–115 per battery per month, with no upfront cost, subject to a site assessment and customer quote.
The Delta rows are separate storage alternatives	Battery-only SB 868 qualification remains undetermined.
The Delta rows are separate storage alternatives	They establish neither SB 868 receptacle-PV qualification nor an exception to the aggregate output cap.
The EV detector selects contiguous runs of at le	It moves that energy into super-off-peak intervals with room under an 11.5 kW charger cap: forward from the midnight after the session starts, with no time limit, then backward from the end of the data window.
The European basket includes panels only in the 	All other rows add the separate US panel allowance only in the complete basket.
The European basket includes panels only in the 	The European basket includes panels only in the Balco bundle row.
The NBC basis is max(Consumption − Generation, 0	Monthly export credits do not erase it.
The NBC basis is max(Consumption − Generation, 0	No net-negative audit month checks that PCIA case against a bill. analysis/rates.py owns this billing model.
The NBT battery comparison uses published 2026 p	The NBT battery comparison uses published 2026 prices; it does not forecast 2039.
The NBT battery comparison uses published 2026 p	Those future export prices do not yet exist.
The TOU-DR-P wildcard is a separate interval-val	The TOU-DR-P wildcard is a separate interval-valued screen with assumed event dates.
The actual baseline uses 12 detailed electric st	Its 31 billing periods cover 915 days of service, May 25, 2024 to November 25, 2026, with no gap between periods.
The actual electric bill was $3,282/yr (~$274/mo	That historical bill is not the baseline for subtracting modeled savings.
The actual electric bill was $3,282/yr (~$274/mo	The bill analysis accounts for part of the gap between the actual and modeled totals and leaves the rest unresolved.
The additional portable battery earns much less 	Each added purchase needs its own cost comparison; standalone savings cannot be added.
The allocation places 141.05 of the regression's	No dollar value is determined for either part.
The allocation places 141.05 of the regression's	Of those, 59.80 reach no statement: a daily cap holds each day's heating to that day's metered therms less the floor.
The allocation places 141.05 of the regression's	The allocation places 141.05 of the regression's 205 heating therms/yr on statements and leaves 63.95 with neither conversion.
The alternative excludes SDG&E's Generation comp	Credit banks, forfeiture of unused credits, bill floors and net surplus compensation are not modeled, so the settled value is not determined.
The alternative excludes SDG&E's Generation comp	The alternative excludes SDG&E's Generation component and gives a $2,458.39/yr grandfathering value.
The annual Enphase record shows 16,502 kWh of so	The three production series share 363 comparable days because the derived series excludes two daylight-saving dates (data/threeway_production_validation.csv).
The annual Enphase record shows 16,502 kWh of so	Their agreement does not prove independent measurement or establish component condition.
The annual cost is not an amount this analysis s	Each interval's reduction stops at its measured import, so later steps remove less energy than requested.
The annual cost is not an amount this analysis s	The annual cost is not an amount this analysis shows can be removed.
The annual cost is not an amount this analysis s	Use this sensitivity near the measured floor; do not scale it to any arbitrary reduction.
The approval-exemption section repeals January 1	Applicable future equipment and account treatment, and any compliance cost, remain unknown.
The approval-exemption section repeals January 1	The text establishes neither automatic shutdown nor permanent exemption.
The archive covers more than sixty days. Retaine	Retained voltage samples lie within the cited Range A limits.
The archive covers more than sixty days. Retaine	The tested models establish no inverse voltage-production association at their stated uncertainty.
The archived October 2025 year-to-date NEM ledge	The archived October 2025 year-to-date NEM ledger amounts are arithmetically consistent: $1,005.31 charges less $492.91 credits equals $512.40.
The archived October 2025 year-to-date NEM ledge	They are an archived record; no committed bill artifact reproduces them.
The archived October 2025 year-to-date NEM ledge	This report does not provide a complete annual true-up reconciliation.
The archived microinverter sample shows no susta	It establishes neither annual clipping loss nor the condition of every inverter.
The archived microinverter sample shows no susta	The IQ7X ceiling is about 315 VA per unit, or 9.45 kW AC across 30 units. data/pvoutput_5min_sample.csv supports only its sampled curve.
The archived microinverter sample shows no susta	The archived microinverter sample shows no sustained clipping plateau.
The assumed, uncited 20% reserve applies only du	It is not a continuously held backup reserve.
The assumed, uncited 20% reserve applies only du	The assumed, uncited 20% reserve applies only during declared event hours.
The audited year's fixed charge was $264.10/yr, 	Changing generation provider cannot avoid NBC, but changed physical imports and exports can change it.
The audited year's fixed charge was $264.10/yr, 	See the model and reconciliation limits in §14.
The available bills show the limitation of a sin	The available bills show the limitation of a single historical rate index.
The available inputs do not separate weather, so	That short-term result cannot correct the naïve four-year decline of 5.2% or bound annual weather and soiling effects.
The available inputs do not separate weather, so	The August 12, 2024 cleaning study estimates an 11.8% production gain after about 134 dry days, or 4.4 months without rain.
The available inputs do not separate weather, so	The available inputs do not separate weather, soiling, and aging across those years.
The backtest covers only a partial 2025 season. 	A full-season or annual figure is not determined.
The backtest covers only a partial 2025 season. 	The 22 earlier event hours in May–July receive zero attributed revenue because the load record does not cover them.
The backtest covers only a partial 2025 season. 	The backtest covers only a partial 2025 season.
The balcony solar and portable storage compariso	Do not add standalone savings.
The balcony solar and portable storage compariso	Its supporting study states the equipment and connection limits.
The balcony solar and portable storage compariso	SB 868 qualification alone does not switch tariffs or establish export compensation.
The battery model withholds service from every i	The other 840.7 kWh is not detected EV charging and stays in place.
The battery model withholds service from interva	The free schedule change moves only the part of that off-peak load the session detector assigns to EV charging; the rest stays in place.
The battery payback above excludes virtual power	The battery payback above excludes virtual power plant revenue.
The battery payback above excludes virtual power	This backtest covers a partial season, and household enrollment remains undetermined.
The battery study checks settlement for the inte	That result covers charging intervals only.
The battery study checks settlement for the inte	The weekday/off-peak-day split is therefore modeled; no day-typed record remains to reconstruct it.
The bill analysis assigns about 4.5% of the gap 	Its cause is not isolated, and the share that TOU window shape causes is not determined.
The bill analysis assigns about 4.5% of the gap 	The rest remains undetermined.
The bill analysis assigns about 4.5% of the gap 	These checks do not fully reconcile the model with actual bills.
The bill corpus has 198 priced cells across 31 p	The rates permit a gap calculation, but neither season has enough evidence to establish its growth.
The billing-history export shows $0.00 current c	A payment column does not measure cost.
The billing-history export shows $0.00 current c	The statement explains the deferral: “*Payment not required for NEM charges.
The billing-history export shows $0.00 current c	Your account will true up on Dec 26, 2024” and “Payment Required This Month: No”.
The bills do not establish growth in the battery	The bills do not establish growth in the battery's price gap estimated · 6 distinct winter spread levels
The cadence estimates in data/extra_results.json	Their archived dates and dollar values do not establish an optimum or purchase recommendation.
The cadence estimates in data/extra_results.json	This report establishes neither a future cleaning budget nor an optimal date.
The canonical Powerwall purchase result below us	Do not combine its saving with a portable-study increment.
The canonical Powerwall purchase result below us	Joint purchases need the matched component limits and controller-order results.
The canonical Powerwall purchase result below us	The canonical Powerwall purchase result below uses no standing reserve and a different control policy.
The canonical price-aware purchase simulation ho	A permanent reserve changes available energy; that purchase case's saving and payback with a reserve are not calculated here.
The canonical price-aware purchase simulation ho	A permanent reserve changes available energy; that purchase case's saving and payback with a reserve are not calculated here.
The canonical price-aware purchase simulation ho	A permanent reserve changes available energy; that purchase case's saving and payback with a reserve are not calculated here.
The canonical price-aware purchase simulation ho	The canonical price-aware purchase simulation holds no standing backup reserve.
The canonical price-aware purchase simulation ho	The canonical price-aware purchase simulation holds no standing backup reserve.
The canonical price-aware purchase simulation ho	The canonical price-aware purchase simulation holds no standing backup reserve.
The capacity sweep uses standalone generic stora	Compare its own extra saving with its own extra cost ceiling.
The capacity sweep uses standalone generic stora	The capacity sweep uses standalone generic storage without home storage or new PV.
The carbon-focused policy uses the same control 	Its 185.0 and 205.6 kg/MWh charge/discharge thresholds include the round-trip-efficiency margin, so an allowed pair cannot itself increase emissions.
The ceilings below price only the added balcony 	Actual complete quotes and ownership costs remain unknown.
The ceilings below price only the added balcony 	The ceilings below price only the added balcony system.
The ceilings below price only the added balcony 	They exclude the proposed home battery's cost.
The charging-source and stress cases use a separ	It applies no credit bank, relevant-period accounting, bill floor or net-surplus limit.
The charging-source and stress cases use a separ	No future tariff or adoption date follows from present repricing.
The charging-source and stress cases use a separ	The NBT sensitivity prices signed balances before settlement.
The charging-source and stress cases use a separ	The charging-source and stress cases use a separate generic output cap; they are not the primary matched comparison.
The charts need JavaScript. The source tables re	The source tables remain readable below for the default summer case, without home storage.
The check rebuilds the utility's billed energy t	It does not check every rate, fee, or dollar charge.
The cited 2025 California Statewide Codes & Stan	A 3-ton system likely costs less, but this analysis does not quantify that difference.
The cited 2025 California Statewide Codes & Stan	The study tabulates 2026 first costs only for a 4-ton example: Table 8 gives $14,529 for a heat pump and air handler.
The combined event calendar gives $138.52 net, b	It combines all 14 aggregations and sets an upper bound on event frequency, not revenue.
The combined event calendar gives $138.52 net, b	Its comparison run omits event-forcing in the month excluded from revenue.
The combined event calendar gives $138.52 net, b	The combined event calendar gives $138.52 net, but represents no single household.
The combined-install calculation continues to us	The combined-install calculation continues to use standalone costs, so the extra-cost basis does not change its $203.91 saving.
The comparison fixes capacity at 13.5 kWh, disch	It cannot create exports the house did not generate.
The component subtotals exclude US sales tax, mo	Installed quotes remain unknown.
The component subtotals exclude US sales tax, mo	The component subtotals exclude US sales tax, mounts, meter installation, site wiring, other accessories and labor.
The configured case, a Mar 1, 2026 change with t	It is one of the six stored cases, not the result.
The controller assumes access to whole-meter loa	Existing rooftop exports retain their modeled credit; added physical exports receive no credit.
The controller assumes access to whole-meter loa	It does not enforce zero export or physically separate energy behind one meter.
The controller assumes access to whole-meter loa	This accounting excludes existing rooftop surplus from the portable solar-charge allocation.
The conversion assumes an existing furnace effic	The 78% assumption therefore favors the heat pump.
The conversion assumes an existing furnace effic	The assumption matches the CZ7 study below and the historical federal minimum.
The conversion assumes an existing furnace effic	The household's furnace nameplate is not recorded.
The conversion model tests a heat-pump water hea	The detailed share and schedule cases follow the furnace study below, along with the unresolved electrical fit.
The cost-focused and carbon-focused runs cycle 4	It does not bound a jointly optimized tradeoff.
The cost-focused and carbon-focused runs cycle 4	They do not move equal energy, so their dollars-per-kg comparison applies to these implemented policies.
The curve shows mean grid-average carbon intensi	It does not show marginal emissions.
The curve shows mean grid-average carbon intensi	The shaded band marks on-peak; the dollar saving from a midday-only schedule remains uncomputed.
The daily electric charge stays unchanged. Gas s	NBC uses positive physical interval net; its utility-mechanics limits remain in the methodology.
The default charts compare additions with no hom	The default charts compare additions with no home storage, after the free schedule change.
The default source values describe summer with n	The default source values describe summer with no home storage and the panels-plus-portable-battery purchase.
The district-based exposure estimate is 1–2.5 ou	At an assumed $25–100/h household outage cost, expected resilience value is $25–250/yr: 1 hour at $25 to 2.5 hours at $100.
The district-based exposure estimate is 1–2.5 ou	These assumptions frame a preference purchase; they do not establish this home's future outages.
The documented European feed-in reference is 800	An inverter's larger appliance-output rating cannot raise this modeled feed-in cap.
The documented European feed-in reference is 800	Balco 260 has European 800, 1,000 and 1,200 VA variants at 230 V; that evidence establishes no US product rating.
The documented European feed-in reference is 800	The 1,200 W columns assume a future US adaptation and one aggregate output cap.
The dryer and cooking benchmark high ends total 	It does not supply a fourth $0.00-per-year payback case.
The dryer and cooking benchmark high ends total 	They do not establish that the known gas water heater uses zero gas.
The dryer and cooking benchmark high ends total 	Those assumptions conflict with each other.
The electric model also adds both loads before i	A positive difference needs an energy-netting or NBC zero boundary.
The electric model also adds both loads before i	Monthly energy charges and interval NBC are convex in added load: the full-precision joint increase cannot be lower than the separate sum.
The electric model also adds both loads before i	Physical overlap alone does not create it; within unchanged linear regions, the costs agree.
The endpoints are partial calendar months. Neith	Neither July bucket is annualized.
The equipment artifact supplies every case, cost	Do not add these standalone savings to a NEM home-battery result.
The equipment artifact supplies every case, cost	The supporting study gives source and model limits.
The equipment below is installed. Battery config	Battery configurations elsewhere in this report are hypothetical.
The evidence supports a broad soiling estimate o	Rain after long dry spells recovers only 0 to 3.4% in the past year.
The financial source table below gives assumed c	The financial source table below gives assumed complete costs and conditional simple paybacks.
The first group contains imports with printed pr	The second group includes exports without a comparable printed price.
The fit counts consecutive prints at the same sp	The study covers delivery only and does not join the separate generation-rate artifact.
The following sensitivity raises only EU-derived	Each payback uses the assumed 1,200 W case; the main table also shows the 800 W reference.
The following sensitivity raises only EU-derived	The following sensitivity raises only EU-derived prices.
The following sensitivity raises only EU-derived	The premiums are assumptions, not forecasts.
The free EV-charging fix is worth a modeled $1,2	After that change, a hypothetical Tesla Powerwall 3 models its own $2,378/yr (~6.1-yr payback).
The free schedule change is the starting point. 	Keeping the existing rooftop with no added hardware costs nothing and adds no battery backup.
The free schedule change is the starting point. 	The table compares hypothetical purchases with that same baseline; it excludes the free saving.
The free-change saving is an unrestricted compli	Installed payback is not determined until a supported connection has a quote.
The free-change saving is an unrestricted compli	The battery payback is a hardware-only figure at an estimated price.
The free-change saving is an unrestricted compli	The free-change saving is an unrestricted compliance scenario: the model applies no trip deadline and no vehicle-availability check.
The free-change saving is an unrestricted compli	The saving from a specific charging schedule with actual departures is not determined.
The full case takes 911.0 kWh from on-peak, 312.	The dollar share of each time band is not determined, and kWh shares are not dollar shares.
The gap between the actual and modeled totals is	The gap between the actual and modeled totals is $1,619.16, and $1,236.21 of it is unresolved.
The gas meter cannot separate the water heater f	The gas meter cannot separate the water heater from other non-heating appliances.
The gate selects nights by measured power. It do	EV charging is an obvious candidate for excluded nights, but a dryer or well pump triggers the same rule.
The gate selects nights by measured power. It do	It does not diagnose an appliance.
The gate selects nights by measured power. It do	It does not indicate one constant load.
The gate selects nights by measured power. It do	Those patterns do not identify the equipment.
The generic case adds 1 kW DC of panels and 3.84	Home-battery discharge keeps its separate power limit.
The generic case adds 1 kW DC of panels and 3.84	New PV and portable discharge share a 0.8 kW AC cap.
The heat-pump conversion can save or increase an	The model has daily gas and weather records, but no measured heating schedule within each day.
The heating-degree-day regression assigns up to 	Its actual share is not determined. modeled · HDD regression modeled
The heating-degree-day regression assigns up to 	The heating-degree-day regression assigns up to 137 therms/yr to that shared floor.
The high ends together exceed the entire floor, 	A dryer conversion, if needed, is not priced.
The high ends together exceed the entire floor, 	None is a measured share or a bound on the true share.
The high ends together exceed the entire floor, 	The high ends together exceed the entire floor, so both cannot apply here at once alongside the known gas water heater.
The high ends together exceed the entire floor, 	The table therefore gives three illustrative water-heater shares at central UEF 3.88 with uniform electricity timing.
The higher-cap case changes both panel size and 	It is not a panel-only increment.
The higher-cap case changes both panel size and 	The artifact records its AC cap, DC size, and complete flows.
The higher-cap case changes both panel size and 	The higher-cap case changes both panel size and available portable discharge.
The historical cleaning study supports a product	It does not reproduce an optimal cleaning schedule or establish future paid-cleaning value.
The household exports mostly at midday, when NBT	Credits reach about 1¢ per kWh on some spring days and $1.08 on some August evenings, but this export shape averages only about 4.7¢.
The household exports mostly at midday, when NBT	The current-year result is identical for the nine-year-locked and no-lock vintages.
The household uses two EVs and no internal-combu	The household uses two EVs and no internal-combustion vehicles.
The hypothetical battery models $97–$213 over th	No battery is installed, so these payments are modeled.
The hypothetical battery models $97–$213 over th	The hypothetical battery models $97–$213 over the covered partial season, depending on its aggregation schedule.
The hypothetical battery models $97–$213 over th	They are not household earnings.
The invoice records $37,845 paid in full in Dece	The model applies a no-solar bill comparison from the recent load profile to each year's actual metered production.
The joint model prices both conversions together	Each state prorates its own period read, so the flat charges add no overlap.
The joint model prices both conversions together	Together, they can remove those dollars only once.
The knee, the first capacity increment that no l	It does not depend on visual judgment.
The knee, the first capacity increment that no l	Neither shipping product sits there: 13.5 kWh leaves some value below 15 kWh unclaimed; 27 kWh exceeds the knee.
The knee, the first capacity increment that no l	The knee, the first capacity increment that no longer pays for itself within the Powerwall 3's 10-year warranty, lands at 20 kWh in both scenarios.
The left axis shows measured imports and physica	It is not a settled bill.
The left axis shows measured imports and physica	The series excludes the $289.60/yr daily fixed charge and $488.15/yr of non-bypassable charges.
The legal evidence explains the qualifying PV ex	Export compensation and future account treatment remain undetermined.
The lifetime model applies the recent load/value	The model does not calculate an uncertainty interval for these dates.
The lifetime model reaches the gross solar cost 	Future cleaning payback and cadence remain undetermined (§12).
The lifetime model reaches the gross solar cost 	If the 30% ITC was claimed, the model places break-even during 2024; the calendar date is not determined.
The lifetime model reaches the gross solar cost 	The lifetime model reaches the gross solar cost during 2026, with no recovery date established.
The lifetime model reaches the gross solar cost 	Two inputs that the evidence does not settle set those ranges: the tariff change date and an assumed March and April midday window.
The lower axis measures imported kWh; the upper 	Gross import cost excludes export settlement and other bill components, so it is neither the annual bill nor an available saving.
The manufacturer advertised one EcoFlow Stream U	The main generic storage configuration is not an exact certified Stream package.
The manufacturer advertised one EcoFlow Stream U	This equipment price excludes panels, connection work, tax, and other costs.
The matched portable-only case buys 1,278 kWh of	Delivered energy is not dollar saving.
The matched portable-only case buys 1,278 kWh of	The matched portable-only case buys 1,278 kWh of grid charging and diverts 533 kWh of existing solar.
The meter shows when the home buys power and exp	The home has no installed battery.
The meter's 1am to 5am import floor has a median	The full quiet-night account prices the same assumption a second way and explains the difference.
The meter's 1am to 5am import floor has a median	The selection excludes every night with a high-power interval.
The mixed policy discharges when electricity is 	The mixed policy discharges when electricity is expensive or dirty, and grid-charges only when it is both cheap and clean.
The model allocates each statement's billed ther	Only 141.05 of the regression's 205 heating therms fit.
The model assumes access to whole-meter load. Ac	A refrigerator-only connection cannot claim these savings.
The model assumes access to whole-meter load. Ac	Actual circuits, phase coverage, sensing, and controller coordination remain unknown.
The model assumes access to whole-meter load. Ac	New exports receiving NEM credit remain a hypothetical pricing case.
The model keeps charging sources, losses, standb	Added PV follows the existing production shape; it is not a measured balcony placement.
The model nets energy within each month and TOU 	For NBC, it subtracts exports from imports within each 15-minute interval and charges only a positive result.
The model nets energy within each month and TOU 	Storage-only additions retain the remaining term subject to the NEM-ST SC 9(d) SGIP exception.
The model nets energy within each month and TOU 	The NBC comparison below supports that basis but leaves utility mechanics unresolved.
The model physically moves energy into destinati	The NEM model retains its stated limits (analysis/behavior_rebuild.py).
The model reaches the $37,845 gross cost during 	It is an estimated crossover, not an observed recovery of cash. modeled · 2020–2026
The model reaches the $37,845 gross cost during 	No recovery date is established.
The model reaches the $37,845 gross cost during 	The model reaches the $37,845 gross cost during 2026 in all six stored cases, $16 to $2,353 above it by Jul 23, 2026; no recovery date is established; modeled value ~$5,000/yr
The model reaches the $37,845 gross cost during 	This is simple break-even in nominal dollars, without discounting or capital opportunity cost.
The model records a delivered cost for each stor	It discharges a batch only when the avoided import costs more at that decision.
The model records a delivered cost for each stor	Later actions can change monthly settlement, so this does not guarantee a final profit on each batch.
The model stores solar surplus only when its lat	The model stores solar surplus only when its later value exceeds the export credit given up.
The model treats cooling cost as roughly equal t	The model treats cooling cost as roughly equal to a comparable AC replacement and does not re-bill it separately.
The model uses saved SAM load and derived produc	It does not stretch 29 days into 32.
The model values NEM 2.0 grandfathering at $2,10	This is a pre-settlement scenario value: the difference between two modeled annual totals.
The modeled policy captures 96.9% of the maximum	The modeled policy captures 96.9% of the maximum under these assumptions.
The modeled policy leaves little value unclaimed	A day-ahead schedule alone does not establish that result.
The modeled water-heater step avoids up to $360/	The modeled water-heater step avoids up to $360/yr of gas, with its share unverified.
The modeled water-heater step avoids up to $360/	Their presence and conversion costs are not determined, so this is not a confirmed plan to close the gas account.
The next term changes modeled cost by −$273.12, 	Billed TOU-only generation dollars are $290.53 below a continuous-window model of the same bill-aligned window.
The next term changes modeled cost by −$273.12, 	It is a measured difference between billed and modeled dollars; its cause is not isolated.
The next term changes modeled cost by −$273.12, 	No run changes only the TOU calendar, so the share that window shape causes is not determined.
The nine-year-locked schedule rises between year	That future import effect is not modeled here, so the net direction by 2039 is not determined.
The official text endpoint returned an access er	Existing hardwired rooftop PV appears separate from the defined qualifying devices; that reading does not establish a battery-only exemption or new-export credit.
The optimizer excludes the daily fixed charge be	After that charge is added, rates.bill_nem reproduces its bill to $5.9×10−12, within the $0.000001 bound.
The optimizer excludes the daily fixed charge be	The optimizer excludes the daily fixed charge because dispatch cannot change it.
The owner excludes the intentional home-lab load	The owner excludes the intentional home-lab load from recommended savings.
The owner identifies the load as home-lab comput	The owner identifies the load as home-lab computer systems and does not plan to reduce it.
The owner identifies the load as home-lab comput	This report excludes it from recommended savings.
The owner identifies the main floor as intention	This attribution is not separately metered, and the household gives it low savings priority.
The owner identifies the main floor as intention	This local sensitivity does not scale to arbitrary load removal.
The owner identifies the main use as home-lab co	The household treats it as intentional and does not count it as a savings opportunity or plan a plug-meter search.
The owner identifies the main use as home-lab co	The owner attests that attribution; no separate meter checks it.
The owner's Delta Pro Ultra X proposal starts at	The ordinary Delta Pro Ultra uses the same modeled capacity and output cap for $1,800 less.
The per-aggregation range uses unconditional cha	The artifact records the range with its own policy and marks it as not recomputed (per_aggregation_sensitivity.dispatch_policy, recomputed).
The per-aggregation range uses unconditional cha	The range on the price-aware policy is not determined.
The power sweep's cost and payback are separatel	The power sweep's cost and payback are separately not determined (no real quote isolates power-only cost).
The pre-fit adequacy rule needs at least three d	A spread-growth claim needs both cells to pass that rule and the full-window 95% interval to exclude zero.
The pre-fit adequacy rule needs at least three d	Its interval must exclude zero after adjustment for that selection.
The price map values that load at about $3,155/y	These are two modeled calculations with shared rates and assumptions; their agreement does not establish independent measurement.
The price-aware battery policy used in §6 and §7	It grid-charges only in super-off-peak, including overnight when average intensity is 270.1 kg/MWh versus 158.4 on-peak.
The price-aware policy gives 4,930.2 kg CO₂ per 	The price-aware policy gives 4,930.2 kg CO₂ per year net versus 4,487.2 without a battery.
The price-aware policy gives 4,930.2 kg CO₂ per 	Under this accounting, the no-battery baseline has lower attributed emissions.
The price-aware policy tests both charging and d	Average solar surplus of ~27 kWh/day does not establish the midday energy available; timing, price, and charge limits still matter.
The price-aware policy tests both charging and d	It accepts a charge only when a conservative estimate of delivered cost passes the price test.
The primary simulation uses a 0.8 kW shared outp	Neither number establishes a particular product's supported output.
The primary simulation uses a 0.8 kW shared outp	The 4pm-to-midnight example is tariff arithmetic, not an annual forecast.
The primary simulation uses a 0.8 kW shared outp	The primary simulation uses a 0.8 kW shared output cap.
The principal case combines SDG&E Delivery and G	SDG&E describes its published Generation component as applying to bundled customers, and the source search found no CEA document specifying its generation-credit component.
The principal case combines SDG&E Delivery and G	This assumption has sources, but those sources do not demonstrate CEA settlement.
The quiet-night floor is 1.03 kW median, with a 	It uses only 43 of 365 nights whose 1am to 5am maximum stays below 2 kW.
The quiet-night floor is 1.03 kW median, with a 	The gate excludes 88.2% of nights.
The quiet-night floor is 1.03 kW median, with a 	These quiet nights form a minority of the year and do not describe the typical night.
The range reflects when this array exports: 64.6	It excludes changes in non-bypassable charges (NBC).
The range reflects when this array exports: 64.6	Those charges depend separately on each interval's physical flows; monthly energy credits do not erase them.
The rate-escalation sensitivity keeps TOU window	The bills show a separate structural change: weekday 10am–2pm became super-off-peak at the start of March 2026. tou_audit.py leaves the same 0.54 kWh residual on the enclosing statement with a changeover on 2026-02-28, 2026-03-01 or 2026-03-02, so it cannot separate those three days.
The remaining −$1,236.21, about 76.3% of the gap	That alignment does not establish its cause.
The remaining −$1,236.21, about 76.3% of the gap	The remaining −$1,236.21, about 76.3% of the gap, is not determined.
The saved GR-Residential gas statements show var	Direct checks of a 9-therm summer bill and a 61-therm winter bill find only per-therm charges or percentages of them.
The saved SAM8760 load series totals 29,857 kWh,	The export does not establish where its sensor sits or whether it uses an independent instrument.
The schedule also forecasts the excluded high-po	The schedule also forecasts the excluded high-power intervals from yesterday's pattern; a controller does not know tomorrow's loads.
The schedule ranges are +$296.33/yr to −$154.61/	These plausible concentrated schedules do not set mathematical extremes.
The separate flat-price midday-timer calculation	No matched calculation moves from one estimate to the other one input at a time, so the split of the gap is not determined.
The separate flat-price midday-timer calculation	Space heating needs its own hourly cases because a thermostat cannot follow a discretionary water-heater timer.
The separate flat-price midday-timer calculation	Within the interval model, the schedule cases change only the schedule: a super-off-peak timer raises net savings from $136.35 to $288.00/yr.
The shared-cap comparison uses the same post-fre	A monthly saving is a complete modeled bill difference, not the retail value of battery output.
The shared-cap comparison uses the same post-fre	A quoted product must support its assumed load access and schedule.
The shared-cap comparison uses the same post-fre	The shared-cap comparison uses the same post-free-fix baseline and frozen June 2026 rates.
The simulation in data/deep_results.json uses th	Its escalation range is an assumption, as each row of the table is; no artifact derives either from this household's bills.
The simulation in data/deep_results.json uses th	The simulation varies only escalation, fade and installed price; dispatch stays fixed at the $2,378 baseline.
The simulation in data/deep_results.json uses th	These sensitivities do not measure future growth.
The single 2024-06-27 vs 2026-07-02 statement pa	The single 2024-06-27 vs 2026-07-02 statement pair, energy-only (5 cells) — the same comparison bill_decomposition.py runs alone
The spread study uses printed bill rates from da	Settlement-zero rows are excluded only if kWh is nonpositive.
The spread study uses printed bill rates from da	The script stops on a positive-kWh zero rate so it cannot silently remove a true zero price.
The standard baskets add $1,593.99 for four 400 	Its freight remains unquoted and excluded.
The standard baskets add $1,593.99 for four 400 	The Balco bundle uses its own included panels and excludes that separate US allowance.
The standard baskets add $1,593.99 for four 400 	The totals below are component subtotals, not installed quotes.
The study also prices unchanged physical flows u	Future tariffs, equipment, and the best adoption date remain unknown.
The study also prices unchanged physical flows u	Present NBT sensitivity and limits.
The study also prices unchanged physical flows u	The study also prices unchanged physical flows under current NBT assumptions.
The study also prices unchanged physical flows u	They establish no payable-bill saving, mandatory tariff migration, or future economics around NEM expiry.
The study also prices unchanged physical flows u	Those signed ledgers omit settlement-credit limits and relevant-period accounting.
The study compares production in the 30 days bef	It compares that change with the same calendar windows in years without cleaning, to account for normal seasonal decline.
The summer battery chart combines a hypothetical	The summer battery chart combines a hypothetical price-aware battery with the measured grid profile.
The summer-extension case is hypothetical. No ad	Evidence of a longer fire/heat season motivates the case, but does not establish a tariff change.
The summer-extension case is hypothetical. No ad	No adopted or proposed rate change is cited; SDG&E's June–October season is already the longest among the three major investor-owned utilities.
The summer-extension case is hypothetical. No ad	The escalation sensitivity does not cover this window-timing risk.
The summer-extension case is hypothetical. No ad	The summer-extension case is hypothetical.
The table grows first-year savings by assumed pe	Battery savings depend on their price gap: prices can rise together without increasing that gap.
The table grows first-year savings by assumed pe	It does not price charging and discharging separately in each future year.
The table grows first-year savings by assumed pe	The table grows first-year savings by assumed percentages and applies fade.
The table starts with $2,378/yr of additional ba	Evening-only operation supplies the lower-saving policy case at $1,718/yr.
The table starts with $2,378/yr of additional ba	The evening-only saving after the change is not determined.
The threshold is an assumption about the load. A	A $14,500 battery should not receive credit for a saving available through the free schedule change (§7, LOW).
The threshold is an assumption about the load. A	The threshold is an assumption about the load.
The true panel degradation rate is not determine	Lower output in 2023 does not establish its cause or diagnose a failed panel or inverter.
The true panel degradation rate is not determine	The true panel degradation rate is not determined.
The two directions disagree in sign: Direction A	A percent difference between them has no meaningful base, so none is stated.
The two directions disagree in sign: Direction A	Those two amounts also have opposite signs, so no ratio is stated.
The two methods differ in more than their rates.	No run changes one input or billing rule at a time, so the cause of that difference is not determined.
The two methods differ in more than their rates.	Their no-battery EV-TOU-5 totals are $4,901.38 on the bill-derived engine and $4,881.73 on the table-rate method, a difference of $19.65.
The unanswered household.appliance_fuels field l	Private panel-schedule detail does not supply the permitted public answer.
The unanswered household.appliance_fuels field l	The unanswered household.appliance_fuels field leaves gas cooking and dryer use unresolved.
The unanswered household.appliance_fuels field l	These are not measurements of this household.
The vertical axis shows the delivery-only on-pea	The vertical axis shows the delivery-only on-peak minus super-off-peak price gap, in dollars per kWh.
The water heater can avoid at most $360.38/yr of	The meter does not establish its share.
The water heater can avoid at most $360.38/yr of	The water heater can avoid at most $360.38/yr of gas cost if it uses the entire non-heating floor.
The widened and later on-peak cases are historic	This supports the direction and scale of the scenarios, not their exact clock hours.
These 22 cases start after the free EV change, r	Charging uses new PV or super-off-peak grid energy through a common 1.2 kW limit.
These 22 cases start after the free EV change, r	These 22 cases start after the free EV change, retain the rooftop and add no separate NEM home battery.
These annual fees and year-six service costs are	Actual installed cost, payback and NPV remain unknown.
These annual fees and year-six service costs are	The table subtracts their discounted cost and advertised equipment from the five-/ten-year ceiling.
These annual fees and year-six service costs are	These annual fees and year-six service costs are assumptions, not quotations or failure forecasts.
These annual values extrapolate four overnight h	No appliance meter supplies annual measurements.
These are total hardware ceilings before ownersh	Neither case establishes a qualifying system's actual settlement.
These are total hardware ceilings before ownersh	The NEM case retains rooftop treatment; extra-export credit for new PV is hypothetical.
These are total hardware ceilings before ownersh	The no-extra-credit case removes compensation for incremental meter exports.
These budgets use five percent real discount, on	Annual fees apply at each year end; service applies only inside the horizon.
These cases start after the free EV change, reta	Added physical exports earn no credit; the model does not enforce zero export.
These cases start after the free EV change, reta	New PV follows the existing rooftop shape; actual balcony placement remains unmeasured.
These cases start after the free EV change, reta	These cases start after the free EV change, retain the rooftop and add no separate NEM home battery.
These charts use the generic study's wider disch	The charts explain joint operation; they do not plot the named product cases.
These charts use the generic study's wider disch	The named equipment table uses evening discharge and excludes that surplus from its solar-charge allocation.
These comparisons use June 1, 2026 rates. No bat	No battery is installed.
These complete incremental costs are assumptions	Actual quotes remain unknown.
These complete incremental costs are assumptions	Each payback excludes the home battery's cost and the free behavior saving.
These complete incremental costs are assumptions	Long simple-payback ratios do not establish equipment life.
These complete incremental costs are assumptions	PV-only cases provide a separate panels-before-storage comparison.
These complete incremental costs are assumptions	These complete incremental costs are assumptions.
These equipment-only observations date to Octobe	The remaining allowance covers every omitted cost: connection, tax, freight, labor and ownership.
These equipment-only observations date to Octobe	These are generic model hypotheses, not certified product simulations or installed quotes.
These equipment-only observations date to Octobe	These equipment-only observations date to October 23, 2026.
These estimates do not describe one steady proce	An unusually dusty 2024, partial cleaning by rain, or saturation may explain the difference; the data does not determine which.
These estimates do not describe one steady proce	These estimates do not describe one steady process.
These four load patterns overlap. Use the integr	Use the integrated package results in §7 for savings; do not add the examples below together:
These high-output storage cases use different ou	If only a selected appliance is accessible, measure that appliance first.
These high-output storage cases use different ou	These high-output storage cases use different output limits and charging and discharge settings from the named feed-in comparison.
These high-output storage cases use different ou	They do not describe the European Stream Ultra X proxy.
These percentages are assumptions. The bills do 	The bills do not establish growth in the battery's charging-to-discharge price gap.
These percentages are assumptions. The bills do 	The price-gap study explains that limit.
These percentages are assumptions. The bills do 	These percentages are assumptions.
These results depend on the model and input rang	Several inputs are estimates, so the finite-sample bound of at least 99.94% is not an unconditional guarantee.
These simulations start with a full battery and 	A 14 d result reaches the simulation limit.
These simulations start with a full battery and 	The model caps demand at each battery's discharge rating, so it does not establish that every peak load receives power. analysis/battery_backup_sims.py → data/backup_endurance.json.
These studies explain carbon timing, grandfather	Their assumptions differ; the dollar and carbon comparisons do not share one charging schedule automatically.
These values need the full output to replace eli	These values need the full output to replace eligible grid imports in every quarter-hour, a full starting battery, and no outage.
These values need the full output to replace eli	This example excludes standby and all equipment/ownership costs; it proves no product eligibility.
This analysis covers delivery only. Of 915 days,	The script excludes 60 export-settlement rows priced at $0.00000 and stops if any such row has positive kWh.
This analysis covers delivery only. Of 915 days,	This analysis covers delivery only.
This array's production chiefly offsets super-of	Before May 2024, the statement corpus supplies no bill evidence.
This array's production chiefly offsets super-of	No calculated uncertainty interval bounds the crossover dates.
This array's production chiefly offsets super-of	One average escalator cannot track both.
This canonical Powerwall comparison uses current	This canonical Powerwall comparison uses current behavior before the free schedule change, price-aware controls and no standing reserve.
This home's original interconnected capacity is 	The current DC equipment inventory does not establish remaining headroom or unused allowance.
This home's original interconnected capacity is 	This home's original interconnected capacity is not determined.
This screen charges outside on-peak, tops up to 	Available charge and power limit event avoidance.
This screen charges outside on-peak, tops up to 	It values interval flows directly; it does not use monthly NEM billing.
This screen charges outside on-peak, tops up to 	This screen charges outside on-peak, tops up to a partial charge, and discharges only on-peak.
This statement belongs to the 699-day comparison	The excluded export scope remains material.
Those fitted production levels belong to billing	Those fitted production levels belong to billing periods of different lengths, so they do not support a clean year-over-year production percentage.
Together these charges equal 21.1% / 59.4% / 71.	The charges do not form a second fixed floor: larger batteries or more solar can change the NBC portion.
Together these charges equal 21.1% / 59.4% / 71.	Those balances precede annual settlement, so these are not shares of a payable bill.
Together, the sourced delivery and fixed-charge 	Any such difference remains inside the unresolved amount.
Together, the sourced delivery and fixed-charge 	It can offset or add to the −$72.89, and the missing rates prevent a bound on the total vintage effect.
Together, the sourced delivery and fixed-charge 	That is only the portion this analysis can price.
Together, the sourced delivery and fixed-charge 	The calculation prices those kWh at the current rate on both sides, so their rate difference is omitted.
Two generation-side charges have no counterpart 	Neither is a rate-vintage or window-shape effect.
Two generation-side charges have no counterpart 	Two generation-side charges have no counterpart in the current model.
Two inputs that the evidence does not settle set	In the main scenario, every change date from Feb 28, 2026 to May 1, 2026 gives each metered interval the same TOU period, so the committed evidence cannot separate those dates.
Two inputs that the evidence does not settle set	The second is the assumed March and April weekday midday window.
Two inputs that the evidence does not settle set	Two inputs that the evidence does not settle set those results.
Two inputs that the evidence does not settle set	Without it, the bill audit leaves the change date open only from Feb 28, 2026 to Mar 2, 2026, one day either side of the configured date, and the model reaches the cost on Mar 1, 2026, with a margin of $2,338 to $2,353.
Two modeled load shapes assign most of the print	It does not measure growth in physical gross imports.
Two provider effects sit outside this energy-onl	Bundled generation includes a PCIA-equivalent component that it does not itemize per kWh.
Two provider effects sit outside this energy-onl	That cost sits outside the −$10.85/yr, and its total across the corpus is not determined.
Two provider effects sit outside this energy-onl	Two provider effects sit outside this energy-only comparison, with full-corpus effects not determined.
Two provider effects sit outside this energy-onl	Whether it offsets the priced-cell result is therefore not determined.
Unchanged monthly reprints add statements withou	Both checks can reject an unsupported growth claim; neither supplies evidence for one.
Unchanged monthly reprints add statements withou	Unchanged monthly reprints add statements without adding distinct spread levels.
Unchanged monthly reprints add statements withou	Winter's post-break series has 16 printed segments but only five distinct spreads.
Under the uniform schedule at COP 4.2, standalon	Those figures do not represent recovery within a real equipment lifetime.
Use bills for actual spending. The model explain	The model explains only part of the dollar gap.
Use the actual bills for absolute spending. Savi	They remain conditional estimates at current rates; the unresolved bill gap also limits confidence in those differences.
Use the actual bills for absolute spending. Savi	§14 states the separate limits on reproducing utility NBC mechanics.
VPP revenue: hypothetical battery on the 2025 ev	VPP revenue: hypothetical battery on the 2025 event calendar modeled
Was paying for panel cleaning worth it, and what	Dollar recovery and the best cleaning schedule remain undetermined.
Weekday 10am to 2pm has the same super-off-peak 	But this carbon study does not re-bill a midday-only schedule.
Weekday 10am to 2pm has the same super-off-peak 	The $1,222 saving belongs to the separate EV-shift model; midday-only dollar savings need a separate interval calculation.
Weekday 10am to 2pm has the same super-off-peak 	The fleet has no internal-combustion vehicles; its roughly 34,000 annualized ownership-period miles use this solar and grid mix.
What behavior changes are worth real money? The 	Charging, cooling, and other load studies have separate limits; overlapping savings cannot be added.
What is NEM 2.0 grandfathering actually worth pe	The best purchase date around NEM expiry remains not determined.
What is NEM 2.0 grandfathering actually worth pe	The comparison uses frozen rates and stated settlement assumptions.
What the modeled saving covers. The free-change 	The free-change saving is an unrestricted compliance scenario: the model applies no trip deadline and no vehicle-availability check.
What the modeled saving covers. The free-change 	The saving from a specific charging schedule with actual departures is not determined.
Whether DSGS enrollment affects NEM 2.0 grandfat	A search of the CEC's 89-page guidelines found no provision that establishes an effect; its only "NEM" matches concerned VNEM.
Whether DSGS enrollment affects NEM 2.0 grandfat	Program enrollment does not establish interconnection or tariff eligibility.
Whether DSGS enrollment affects NEM 2.0 grandfat	That searched absence is not an assurance from the tariff or the utility.
Whether DSGS enrollment affects NEM 2.0 grandfat	The NEM-ST tariff governs legacy treatment, under separate rules for added generation, a separately interconnected system, and storage-only additions with the SC 9(d) SGIP exception.
Whether DSGS enrollment affects NEM 2.0 grandfat	Whether DSGS enrollment affects NEM 2.0 grandfathering is not determined.
Whole-home evening grid imports: summer evenings	The study does not establish the achievable A/C share (§9).
Why EV-TOU-5 wins: Most imports use its cheapest	The compared residential plans share the same $0.79/day fixed charge at the stated rates, so there's no penalty for being on the EV plan.
Why do modeled bills differ from actual bills? T	The report explains part of the gap; the remainder stays unresolved.
Winter's full-window fit does not establish grow	Across six distinct spread levels, the fitted gap grows 9.55% per year, with a 95% interval of −1.39 to +21.70% that includes no growth.
Winter's full-window fit does not establish grow	After allowing for the selected break among five possible choices, the interval is −15.26 to +28.19%, which also includes no growth.
Winter's full-window fit does not establish grow	Its 95% interval is −6.89 to +16.66%, which includes no growth.
Winter's full-window fit does not establish grow	Winter growth is not determined.
Winter's full-window fit does not establish grow	Winter's full-window fit does not establish growth.
With 20% reserve, the combined calendar misses 2	It predates the load record and has no published payment rate here, so it contributes no revenue.
With gas at each statement's own rates, the inst	If the furnace follows the water heater, its incremental saving is $67.56/yr, for a final-step payback of 215.1 years; as the only conversion, its standalone payback is 167.0 years.
With gas at each statement's own rates, the inst	If the water heater follows the furnace, its incremental saving is $116.89/yr, for a final-step payback of 35.9 years; as the only conversion, its standalone payback is 30.8 years.
With gas at each statement's own rates, the inst	Two illustrative sequences price each appliance as the final step.
With gas at each statement's own rates, the inst	With gas at each statement's own rates, the installation order is not determined, because the record lacks the installation dates, a discount rate and the decision objective.
With no recurring fixed charge to release, that 	As the only conversion, the furnace has a standalone payback of 167.0 years; meter release adds $0.
With no recurring fixed charge to release, that 	With no recurring fixed charge to release, that charge supplies no reason to choose a conversion order.
With panels and no extra credit, the battery cha	Imports are 22,879 kWh; physical exports are 10,743 kWh, but only 9,560 kWh receive modeled credit.
With panels and no extra credit, the battery cha	With panels and no extra credit, the battery charges from 1,267 grid, 333 existing-solar and 170 new-solar kWh.
Without extra-export credit, panels alone change	Panels plus portable storage give $742/yr against the same no-storage starting case.
Without extra-export credit, panels alone change	The cost ceilings and high-output equipment cases use this generic study's assumptions.
Without extra-export credit, panels alone change	Without extra-export credit, panels alone change the modeled bill by $103/yr in savings.
Without the March and April weekday midday windo	No audited statement tests the window, so the gross break-even date is not determined.
Without the March and April weekday midday windo	Without the March and April weekday midday window, the pre-2026 blended value is $0.45 per kWh and cumulative value reaches $40,191 by Jul 23, 2026 at the configured change date.
Years before 2026 use the earlier TOU windows. S	Earlier years have no interval data to score, so the model assumes the same windows for them.
Years before 2026 use the earlier TOU windows. S	No audited statement before March 2026 covers those months.
data/weather_results.json records archived daily	It is not metered A/C consumption, and it does not establish on-peak cooling energy, hot-year costs, or achievable pre-cooling savings.
data/weather_results.json records archived daily	The repository does not contain a generator that reproduces this calculation.
data/weather_results.json records archived daily	data/weather_results.json records archived daily-temperature regression estimates, including about 1,740 kWh/yr attributed to cooling.
hypothetical	hypothetical
modeled The cost calculation accounts for monthl	Each counterfactual re-bill agrees to the penny, without block-pricing error.
modeled The cost calculation accounts for monthl	None of these buckets crosses zero on this run, so their separate values sum exactly to the billed saving.
modeled estimated costs European designs provide	The comparison can price those assumptions now; US release, electrical ratings and complete-system certification remain purchase checks.
modeled · table rates · cross-plan ranking analy	The bill-derived EV-TOU-5 engine instead prices the year at $4,901 without a battery and values the battery at $2,464/yr (data/battery_dispatch_policies.json).
modeled · table rates · cross-plan ranking analy	The bill-derived engine prices only EV-TOU-5: it checks that plan's battery value and ranks no plan.
modeled · table rates · cross-plan ranking analy	The no-battery column matches data/plan_results.csv.
not priced → 0.461	not priced → 0.461
not priced → 0.559	not priced → 0.559
not priced → not priced	not priced → not priced
“Not priced” means the statement prints Rate/kWh	This settlement outcome does not establish a zero tariff.
“Not priced” means the statement prints Rate/kWh	“Not priced” means the statement prints Rate/kWh $.00000 for a net-export bucket.
−$23.01 — each cell's printed comparison segment	−$23.01 — each cell's printed comparison segments carry BOTH signs within one billing period (part net-exported, part net-imported), so pricing the whole cell as one blended figure would average a real rate with a non-price (not determined)
−$338.87 — CEA's credit alone. No same-date bund	No same-date bundled comparison is printed for these cells, so the bundled credit and the provider difference on them are not determined
🔑 The relief credit does NOT apply. There's no ~	The model's CEA column uses these no-relief rates; two small billed generation charges have no model counterpart (below).
🔑 The relief credit does NOT apply. There's no ~	There's no ~$210/yr CEA advantage to chase.
🔑 The relief credit does NOT apply. There's no ~	🔑 The relief credit does NOT apply.
"""


_FIGURE_ORDER_INVENTORY_321 = """
balcony-solar	$0	$0
balcony-solar	$0	$0
balcony-solar	$0	$0
balcony-solar	$0	$0
balcony-solar	$0	$0
balcony-solar	$0	$0
balcony-solar	$0	$0
balcony-solar	$0	$0
balcony-solar	$0.00	$0.00
balcony-solar	$0.00	$0.00
balcony-solar	$0.00	$0.00
balcony-solar	$0.00	$0.00
balcony-solar	$0.00	$0.00
balcony-solar	$0.00	$0.00
balcony-solar	$0.00	$0.00
balcony-solar	$0.00	$0.00
balcony-solar	$0.00	$0.00
balcony-solar	$0.00	$0.00
balcony-solar	$0.00	$0.00
balcony-solar	$1,000 assumed cost	$1,000
balcony-solar	$1,000.00	$1,000.00
balcony-solar	$1,016	$1,016
balcony-solar	$1,017	$1,017
balcony-solar	$1,017	$1,017
balcony-solar	$1,017	$1,017
balcony-solar	$1,017	$1,017
balcony-solar	$1,017	$1,017
balcony-solar	$1,017	$1,017
balcony-solar	$1,023	$1,023
balcony-solar	$1,033	$1,033
balcony-solar	$1,057	$1,057
balcony-solar	$1,057	$1,057
balcony-solar	$1,057	$1,057
balcony-solar	$1,057	$1,057
balcony-solar	$1,057.02	$1,057.02
balcony-solar	$1,057.02	$1,057.02
balcony-solar	$1,059	$1,059
balcony-solar	$1,070	$1,070
balcony-solar	$1,070	$1,070
balcony-solar	$1,159	$1,159
balcony-solar	$1,164	$1,164
balcony-solar	$1,256	$1,256
balcony-solar	$1,305	$1,305
balcony-solar	$1,305	$1,305
balcony-solar	$1,313	$1,313
balcony-solar	$1,313	$1,313
balcony-solar	$1,335	$1,335
balcony-solar	$1,335	$1,335
balcony-solar	$1,340	$1,340
balcony-solar	$1,340	$1,340
balcony-solar	$1,341	$1,341
balcony-solar	$1,357	$1,357
balcony-solar	$1,357	$1,357
balcony-solar	$1,399	$1,399
balcony-solar	$1,399	$1,399
balcony-solar	$1,437	$1,437
balcony-solar	$1,437	$1,437
balcony-solar	$1,455	$1,455
balcony-solar	$1,455	$1,455
balcony-solar	$1,460	$1,460
balcony-solar	$1,461	$1,461
balcony-solar	$1,467 to $1,547	$1,467 $1,547
balcony-solar	$1,469	$1,469
balcony-solar	$1,470 to $1,532	$1,470 $1,532
balcony-solar	$1,500	$1,500
balcony-solar	$1,500	$1,500
balcony-solar	$1,500	$1,500
balcony-solar	$1,500	$1,500
balcony-solar	$1,520 to $1,598	$1,520 $1,598
balcony-solar	$1,530 to $1,612	$1,530 $1,612
balcony-solar	$1,536	$1,536
balcony-solar	$1,594	$1,594
balcony-solar	$1,594	$1,594
balcony-solar	$1,594	$1,594
balcony-solar	$1,594	$1,594
balcony-solar	$1,594	$1,594
balcony-solar	$1,594	$1,594
balcony-solar	$1,594	$1,594
balcony-solar	$1,594	$1,594
balcony-solar	$1,594	$1,594
balcony-solar	$1,594	$1,594
balcony-solar	$1,594	$1,594
balcony-solar	$1,594	$1,594
balcony-solar	$1,594	$1,594
balcony-solar	$1,594	$1,594
balcony-solar	$1,605	$1,605
balcony-solar	$1,694	$1,694
balcony-solar	$1,716	$1,716
balcony-solar	$1,761	$1,761
balcony-solar	$1,764	$1,764
balcony-solar	$1,771 to $1,830	$1,771 $1,830
balcony-solar	$1,776 to $1,815	$1,776 $1,815
balcony-solar	$1,819	$1,819
balcony-solar	$1,819	$1,819
balcony-solar	$1,845	$1,845
balcony-solar	$1,852	$1,852
balcony-solar	$1,862 to $1,893	$1,862 $1,893
balcony-solar	$1,869 to $1,907	$1,869 $1,907
balcony-solar	$1,874	$1,874
balcony-solar	$1,874	$1,874
balcony-solar	$1,874	$1,874
balcony-solar	$1,964	$1,964
balcony-solar	$1,964.18	$1,964.18
balcony-solar	$1.41	$1.41
balcony-solar	$1.44	$1.44
balcony-solar	$10,142	$10,142
balcony-solar	$10,155	$10,155
balcony-solar	$10,342	$10,342
balcony-solar	$10,999	$10,999
balcony-solar	$100	$100
balcony-solar	$100	$100
balcony-solar	$100	$100
balcony-solar	$100	$100
balcony-solar	$103	$103
balcony-solar	$107.79	$107.79
balcony-solar	$107.79	$107.79
balcony-solar	$108.86	$108.86
balcony-solar	$108.86	$108.86
balcony-solar	$109.28	$109.28
balcony-solar	$109.28	$109.28
balcony-solar	$110.67	$110.67
balcony-solar	$113 to $121	$113 $121
balcony-solar	$116.86	$116.86
balcony-solar	$116.86	$116.86
balcony-solar	$118.09	$118.09
balcony-solar	$118.35	$118.35
balcony-solar	$120	$120
balcony-solar	$120	$120
balcony-solar	$120	$120
balcony-solar	$120	$120
balcony-solar	$120.66	$120.66
balcony-solar	$120.67	$120.67
balcony-solar	$121 to $158	$121 $158
balcony-solar	$124	$124
balcony-solar	$124	$124
balcony-solar	$124 to $152	$124 $152
balcony-solar	$125.58	$125.58
balcony-solar	$126.82	$126.82
balcony-solar	$127.91	$127.91
balcony-solar	$129	$129
balcony-solar	$13 to $44	$13 $44
balcony-solar	$13.70	$13.70
balcony-solar	$131	$131
balcony-solar	$132	$132
balcony-solar	$132.63	$132.63
balcony-solar	$136.04	$136.04
balcony-solar	$141.33	$141.33
balcony-solar	$141.96	$141.96
balcony-solar	$142.43	$142.43
balcony-solar	$144.33	$144.33
balcony-solar	$144.38	$144.38
balcony-solar	$154.98	$154.98
balcony-solar	$156.21	$156.21
balcony-solar	$157 to $184	$157 $184
balcony-solar	$16.42	$16.42
balcony-solar	$166 to $226	$166 $226
balcony-solar	$166.04	$166.04
balcony-solar	$177 to $255	$177 $255
balcony-solar	$179.66	$179.66
balcony-solar	$182.68	$182.68
balcony-solar	$184 to $267	$184 $267
balcony-solar	$184.80	$184.80
balcony-solar	$2,012	$2,012
balcony-solar	$2,023	$2,023
balcony-solar	$2,271	$2,271
balcony-solar	$2,271 to $2,354	$2,271 $2,354
balcony-solar	$2,271.36	$2,271.36
balcony-solar	$2,277	$2,277
balcony-solar	$2,277	$2,277
balcony-solar	$2,313.48	$2,313.48
balcony-solar	$2,313.48	$2,313.48
balcony-solar	$2,353 to $2,433	$2,353 $2,433
balcony-solar	$2,436	$2,436
balcony-solar	$2,454	$2,454
balcony-solar	$2,454	$2,454
balcony-solar	$2,500 / 2.4 yr	$2,500 2.4yr
balcony-solar	$2,500 / 20.7 yr	$2,500 20.7yr
balcony-solar	$2,500 / 3.4 yr	$2,500 3.4yr
balcony-solar	$2,500 / 4.1 yr	$2,500 4.1yr
balcony-solar	$2,500 / 5.8 yr	$2,500 5.8yr
balcony-solar	$2,500 / 8.1 yr	$2,500 8.1yr
balcony-solar	$2,500 assumed cost	$2,500
balcony-solar	$2,500.00	$2,500.00
balcony-solar	$2,577 to $2,655	$2,577 $2,655
balcony-solar	$2,603	$2,603
balcony-solar	$2,603	$2,603
balcony-solar	$2,611 to $2,649	$2,611 $2,649
balcony-solar	$2,657 to $2,716	$2,657 $2,716
balcony-solar	$2,799	$2,799
balcony-solar	$2,801	$2,801
balcony-solar	$2,827 to $2,889	$2,827 $2,889
balcony-solar	$2,893	$2,893
balcony-solar	$2,919 to $2,950	$2,919 $2,950
balcony-solar	$2,977	$2,977
balcony-solar	$2.29	$2.29
balcony-solar	$2.29	$2.29
balcony-solar	$20 to $58	$20 $58
balcony-solar	$20 to $58	$20 $58
balcony-solar	$20.25	$20.25
balcony-solar	$20.25	$20.25
balcony-solar	$207	$207
balcony-solar	$208 to $270	$208 $270
balcony-solar	$211	$211
balcony-solar	$211	$211
balcony-solar	$211.66	$211.66
balcony-solar	$215.81	$215.81
balcony-solar	$216 to $296	$216 $296
balcony-solar	$22.21	$22.21
balcony-solar	$231	$231
balcony-solar	$232.67	$232.67
balcony-solar	$233.87	$233.87
balcony-solar	$234.04	$234.04
balcony-solar	$25.68	$25.68
balcony-solar	$255	$255
balcony-solar	$255	$255
balcony-solar	$255	$255
balcony-solar	$257.40	$257.40
balcony-solar	$266.85	$266.85
balcony-solar	$27 to $87	$27 $87
balcony-solar	$273	$273
balcony-solar	$280.20	$280.20
balcony-solar	$283.20	$283.20
balcony-solar	$292	$292
balcony-solar	$295	$295
balcony-solar	$3,079	$3,079
balcony-solar	$3,092.63	$3,092.63
balcony-solar	$3,092.63	$3,092.63
balcony-solar	$3,133 to $3,172	$3,133 $3,172
balcony-solar	$3,150	$3,150
balcony-solar	$3,150	$3,150
balcony-solar	$3,174	$3,174
balcony-solar	$3,174	$3,174
balcony-solar	$3,232	$3,232
balcony-solar	$3,397.97	$3,397.97
balcony-solar	$3,397.97	$3,397.97
balcony-solar	$3,512	$3,512
balcony-solar	$3,736	$3,736
balcony-solar	$3,736	$3,736
balcony-solar	$3,907	$3,907
balcony-solar	$3,907	$3,907
balcony-solar	$3.86	$3.86
balcony-solar	$307 to $390	$307 $390
balcony-solar	$307.18	$307.18
balcony-solar	$309	$309
balcony-solar	$32.03	$32.03
balcony-solar	$32.03	$32.03
balcony-solar	$339.41	$339.41
balcony-solar	$345.59	$345.59
balcony-solar	$348	$348
balcony-solar	$348	$348
balcony-solar	$354	$354
balcony-solar	$37.71	$37.71
balcony-solar	$37.80	$37.80
balcony-solar	$374.35	$374.35
balcony-solar	$374.35	$374.35
balcony-solar	$374.35	$374.35
balcony-solar	$378	$378
balcony-solar	$38.84	$38.84
balcony-solar	$388	$388
balcony-solar	$389 to $469	$389 $469
balcony-solar	$39.30	$39.30
balcony-solar	$392.88	$392.88
balcony-solar	$399 to $402	$399 $402
balcony-solar	$4,002	$4,002
balcony-solar	$4,199	$4,199
balcony-solar	$4,274.03	$4,274.03
balcony-solar	$4,274.03	$4,274.03
balcony-solar	$4,274.03	$4,274.03
balcony-solar	$4,490	$4,490
balcony-solar	$4,490	$4,490
balcony-solar	$4,528.93	$4,528.93
balcony-solar	$4,529	$4,529
balcony-solar	$4,529	$4,529
balcony-solar	$4,543	$4,543
balcony-solar	$4,543	$4,543
balcony-solar	$4,687	$4,687
balcony-solar	$4,687	$4,687
balcony-solar	$4,992	$4,992
balcony-solar	$4,992	$4,992
balcony-solar	$4.05	$4.05
balcony-solar	$4.05	$4.05
balcony-solar	$4.06	$4.06
balcony-solar	$41.33	$41.33
balcony-solar	$419 to $423	$419 $423
balcony-solar	$428	$428
balcony-solar	$428 to $460	$428 $460
balcony-solar	$428.22	$428.22
balcony-solar	$43.70	$43.70
balcony-solar	$437	$437
balcony-solar	$45.30	$45.30
balcony-solar	$45.30	$45.30
balcony-solar	$45.42	$45.42
balcony-solar	$45.42	$45.42
balcony-solar	$45.83	$45.83
balcony-solar	$47.11	$47.11
balcony-solar	$474	$474
balcony-solar	$477.04	$477.04
balcony-solar	$494	$494
balcony-solar	$494	$494
balcony-solar	$5,000 assumed cost	$5,000
balcony-solar	$5,000.00	$5,000.00
balcony-solar	$5,064	$5,064
balcony-solar	$5,077.00	$5,077.00
balcony-solar	$5,134	$5,134
balcony-solar	$5,451.35	$5,451.35
balcony-solar	$5,498	$5,498
balcony-solar	$5,498	$5,498
balcony-solar	$5,499	$5,499
balcony-solar	$5,868	$5,868
balcony-solar	$5,868	$5,868
balcony-solar	$5,893	$5,893
balcony-solar	$5,893	$5,893
balcony-solar	$5.50	$5.50
balcony-solar	$5.64	$5.64
balcony-solar	$50	$50
balcony-solar	$50	$50
balcony-solar	$50	$50
balcony-solar	$50	$50
balcony-solar	$50.10	$50.10
balcony-solar	$50.10	$50.10
balcony-solar	$50.40	$50.40
balcony-solar	$50.40	$50.40
balcony-solar	$500	$500
balcony-solar	$500	$500
balcony-solar	$500	$500
balcony-solar	$500	$500
balcony-solar	$502	$502
balcony-solar	$51.09	$51.09
balcony-solar	$51.09	$51.09
balcony-solar	$513	$513
balcony-solar	$513	$513
balcony-solar	$52.12	$52.12
balcony-solar	$52.40	$52.40
balcony-solar	$52.40	$52.40
balcony-solar	$52.93	$52.93
balcony-solar	$52.93	$52.93
balcony-solar	$522	$522
balcony-solar	$54.14	$54.14
balcony-solar	$550.49	$550.49
balcony-solar	$555	$555
balcony-solar	$562	$562
balcony-solar	$57.26	$57.26
balcony-solar	$57.26	$57.26
balcony-solar	$57.48	$57.48
balcony-solar	$57.48	$57.48
balcony-solar	$6,199	$6,199
balcony-solar	$6,199.00	$6,199.00
balcony-solar	$6,221	$6,221
balcony-solar	$6,233	$6,233
balcony-solar	$6,573.35	$6,573.35
balcony-solar	$6,691	$6,691
balcony-solar	$6,793	$6,793
balcony-solar	$60.55	$60.55
balcony-solar	$60.55	$60.55
balcony-solar	$60.55	$60.55
balcony-solar	$60.62	$60.62
balcony-solar	$600 to $607	$600 $607
balcony-solar	$601	$601
balcony-solar	$601	$601
balcony-solar	$601	$601
balcony-solar	$601.20	$601.20
balcony-solar	$612.81	$612.81
balcony-solar	$613 to $691	$613 $691
balcony-solar	$62.21	$62.21
balcony-solar	$62.21	$62.21
balcony-solar	$62.50	$62.50
balcony-solar	$631 to $640	$631 $640
balcony-solar	$64.06	$64.06
balcony-solar	$642 to $681	$642 $681
balcony-solar	$65.61	$65.61
balcony-solar	$65.61	$65.61
balcony-solar	$7,045	$7,045
balcony-solar	$7,045	$7,045
balcony-solar	$7,233	$7,233
balcony-solar	$7,420	$7,420
balcony-solar	$7,500 assumed cost	$7,500
balcony-solar	$7,500.00	$7,500.00
balcony-solar	$7,692	$7,692
balcony-solar	$7,779	$7,779
balcony-solar	$7,836	$7,836
balcony-solar	$7,836	$7,836
balcony-solar	$7,999	$7,999
balcony-solar	$7,999.00	$7,999.00
balcony-solar	$7.05	$7.05
balcony-solar	$7.28	$7.28
balcony-solar	$7.28	$7.28
balcony-solar	$70.96	$70.96
balcony-solar	$70.96	$70.96
balcony-solar	$709	$709
balcony-solar	$72.30	$72.30
balcony-solar	$72.46	$72.46
balcony-solar	$741.66	$741.66
balcony-solar	$741.66	$741.66
balcony-solar	$742	$742
balcony-solar	$742	$742
balcony-solar	$742	$742
balcony-solar	$742	$742
balcony-solar	$746	$746
balcony-solar	$762	$762
balcony-solar	$787	$787
balcony-solar	$79.85	$79.85
balcony-solar	$79.85	$79.85
balcony-solar	$8,005	$8,005
balcony-solar	$8,167	$8,167
balcony-solar	$8,167	$8,167
balcony-solar	$8,355	$8,355
balcony-solar	$8,373.35	$8,373.35
balcony-solar	$8,390	$8,390
balcony-solar	$8,542	$8,542
balcony-solar	$80.09	$80.09
balcony-solar	$80.09	$80.09
balcony-solar	$81.07	$81.07
balcony-solar	$81.07	$81.07
balcony-solar	$84	$84
balcony-solar	$84	$84
balcony-solar	$84	$84
balcony-solar	$84	$84
balcony-solar	$84	$84
balcony-solar	$84	$84
balcony-solar	$84.10	$84.10
balcony-solar	$84.10	$84.10
balcony-solar	$84.41	$84.41
balcony-solar	$84.41	$84.41
balcony-solar	$85.01	$85.01
balcony-solar	$85.01	$85.01
balcony-solar	$863 to $924	$863 $924
balcony-solar	$87.38	$87.38
balcony-solar	$87.38	$87.38
balcony-solar	$880	$880
balcony-solar	$886	$886
balcony-solar	$886	$886
balcony-solar	$894	$894
balcony-solar	$894	$894
balcony-solar	$898	$898
balcony-solar	$9,058	$9,058
balcony-solar	$9,967	$9,967
balcony-solar	$9,967	$9,967
balcony-solar	$90	$90
balcony-solar	$905	$905
balcony-solar	$911	$911
balcony-solar	$92	$92
balcony-solar	$92 to $100	$92 $100
balcony-solar	$932	$932
balcony-solar	$932	$932
balcony-solar	$932	$932
balcony-solar	$932	$932
balcony-solar	$932	$932
balcony-solar	$932	$932
balcony-solar	$932	$932
balcony-solar	$983	$983
balcony-solar	$990	$990
balcony-solar	-$1,398	$1,398
balcony-solar	-$146	$146
balcony-solar	-$222	$222
balcony-solar	-$255	$255
balcony-solar	-$265	$265
balcony-solar	-$3,038	$3,038
balcony-solar	-$314	$314
balcony-solar	-$314	$314
balcony-solar	-$38	$38
balcony-solar	-$38	$38
balcony-solar	-$4.09	$4.09
balcony-solar	-$471	$471
balcony-solar	-$531	$531
balcony-solar	-$6	$6
balcony-solar	-$7.83	$7.83
balcony-solar	-$747	$747
balcony-solar	-$85	$85
balcony-solar	-$952	$952
balcony-solar	0.8 kW	0.8kW
balcony-solar	0.8 kW	0.8kW
balcony-solar	0.8 kW	0.8kW
balcony-solar	0.8 kW	0.8kW
balcony-solar	0.9 yr	0.9yr
balcony-solar	0.95 yr	0.95yr
balcony-solar	1.2 kW	1.2kW
balcony-solar	1.2 kW	1.2kW
balcony-solar	1.2 kW	1.2kW
balcony-solar	1.2 kW	1.2kW
balcony-solar	1.2 kW is instantaneous power. Held from 4pm to 	1.2kW 8hours 9.6kWh 6kWh 3.6kWh
balcony-solar	1.3 yr	1.3yr
balcony-solar	1.35 yr	1.35yr
balcony-solar	1.6 kW DC	1.6kW
balcony-solar	1.6 kW DC	1.6kW
balcony-solar	1.6 kW DC	1.6kW
balcony-solar	1.6 kW DC	1.6kW
balcony-solar	1.6 kW DC	1.6kW
balcony-solar	1.6 kW DC	1.6kW
balcony-solar	1.6 kW DC	1.6kW
balcony-solar	1.6 yr	1.6yr
balcony-solar	1.8 kW DC	1.8kW
balcony-solar	1.92 kWh; 0.36/1.05 kW	1.92kWh 1.05kW
balcony-solar	1.92 kWh; 0.8/1.05 kW	1.92kWh 1.05kW
balcony-solar	1.92 to 3.84 kWh	1.92kWh 3.84kWh
balcony-solar	1.98 yr	1.98yr
balcony-solar	10 yr unit	10yr
balcony-solar	10 yr unit	10yr
balcony-solar	10.1 yr	10.1yr
balcony-solar	10.11 yr	10.11yr
balcony-solar	10.6 yr	10.6yr
balcony-solar	11.5 yr	11.5yr
balcony-solar	11.52 kWh	11.52kWh
balcony-solar	11.52 kWh	11.52kWh
balcony-solar	11.7 yr	11.7yr
balcony-solar	12.0 yr	12.0yr
balcony-solar	12.18 yr	12.18yr
balcony-solar	12.2 yr	12.2yr
balcony-solar	12.288 kWh	12.288kWh
balcony-solar	12.288 kWh	12.288kWh
balcony-solar	12.288 kWh; 12/1.8 kW	12.288kWh 1.8kW
balcony-solar	12.288 kWh; 12/1.8 kW	12.288kWh 1.8kW
balcony-solar	12.288 kWh; 7.2/1.8 kW	12.288kWh 1.8kW
balcony-solar	12.8 kWh	12.8kWh
balcony-solar	12.8 kWh	12.8kWh
balcony-solar	12.86 yr	12.86yr
balcony-solar	12.86 yr	12.86yr
balcony-solar	13.0048 kWh	13.0048kWh
balcony-solar	13.25 yr	13.25yr
balcony-solar	13.25 yr	13.25yr
balcony-solar	13.30 yr	13.30yr
balcony-solar	13.31 yr	13.31yr
balcony-solar	13.5 kWh generic home storage	13.5kWh
balcony-solar	13.5 kWh home storage	13.5kWh
balcony-solar	13.5 kWh home storage	13.5kWh
balcony-solar	13.5 kWh home storage	13.5kWh
balcony-solar	13.5 kWh home storage	13.5kWh
balcony-solar	13.5 kWh home storage	13.5kWh
balcony-solar	13.5 kWh home storage	13.5kWh
balcony-solar	13.5 kWh home storage	13.5kWh
balcony-solar	13.5 kWh home storage	13.5kWh
balcony-solar	13.5 kWh home storage	13.5kWh
balcony-solar	13.5 kWh home storage	13.5kWh
balcony-solar	13.5 kWh home storage	13.5kWh
balcony-solar	13.5 kWh home storage	13.5kWh
balcony-solar	13.5 kWh home storage	13.5kWh
balcony-solar	13.5 kWh home storage + panels + portable batter	13.5kWh
balcony-solar	13.5 kWh home storage; Panels + portable battery	13.5kWh
balcony-solar	13.5 kWh home storage; Panels + portable battery	13.5kWh
balcony-solar	13.5 kWh home storage; Panels only	13.5kWh
balcony-solar	13.5 kWh home storage; Panels only	13.5kWh
balcony-solar	15.8 yr	15.8yr
balcony-solar	16.3 yr	16.3yr
balcony-solar	17.2 yr	17.2yr
balcony-solar	17.24 yr	17.24yr
balcony-solar	17.5 yr	17.5yr
balcony-solar	18.1 yr	18.1yr
balcony-solar	18.88 yr	18.88yr
balcony-solar	18.88 yr	18.88yr
balcony-solar	18.88 yr	18.88yr
balcony-solar	18.88 yr	18.88yr
balcony-solar	18.88 yr	18.88yr
balcony-solar	18.88 yr	18.88yr
balcony-solar	2.1 yr	2.1yr
balcony-solar	2.3 yr	2.3yr
balcony-solar	2.3 yr	2.3yr
balcony-solar	2.37 yr	2.37yr
balcony-solar	2.4 yr	2.4yr
balcony-solar	2.4 yr	2.4yr
balcony-solar	2.82 yr	2.82yr
balcony-solar	20.17 kW	20.17kW
balcony-solar	20.17 kW	20.17kW
balcony-solar	20.17 kW	20.17kW
balcony-solar	20.3 yr	20.3yr
balcony-solar	20.7 yr	20.7yr
balcony-solar	22.83 kW	22.83kW
balcony-solar	24.04 kW	24.04kW
balcony-solar	24.3 yr	24.3yr
balcony-solar	24.4 yr	24.4yr
balcony-solar	24.8 yr	24.8yr
balcony-solar	27 kWh generic home storage	27kWh
balcony-solar	27 kWh home storage	27kWh
balcony-solar	27 kWh home storage	27kWh
balcony-solar	27 kWh home storage	27kWh
balcony-solar	27 kWh home storage	27kWh
balcony-solar	27 kWh home storage	27kWh
balcony-solar	27 kWh home storage	27kWh
balcony-solar	27 kWh home storage	27kWh
balcony-solar	27 kWh home storage	27kWh
balcony-solar	27 kWh home storage	27kWh
balcony-solar	27 kWh home storage	27kWh
balcony-solar	27 kWh home storage	27kWh
balcony-solar	27 kWh home storage	27kWh
balcony-solar	27 kWh home storage; Panels + portable battery	27kWh
balcony-solar	27 kWh home storage; Panels + portable battery	27kWh
balcony-solar	27 kWh home storage; Panels only	27kWh
balcony-solar	27 kWh home storage; Panels only	27kWh
balcony-solar	3.08 yr	3.08yr
balcony-solar	3.08 yr	3.08yr
balcony-solar	3.26 yr	3.26yr
balcony-solar	3.26 yr	3.26yr
balcony-solar	3.3 yr	3.3yr
balcony-solar	3.36 yr	3.36yr
balcony-solar	3.36 yr	3.36yr
balcony-solar	3.37 yr	3.37yr
balcony-solar	3.4 yr	3.4yr
balcony-solar	3.47 yr	3.47yr
balcony-solar	3.47 yr	3.47yr
balcony-solar	3.84 to 5.76 kWh	3.84kWh 5.76kWh
balcony-solar	3.95 yr	3.95yr
balcony-solar	4.02 yr	4.02yr
balcony-solar	4.02 yr	4.02yr
balcony-solar	4.096 kWh; 4/1.8 kW	4.096kWh 1.8kW
balcony-solar	4.1 yr	4.1yr
balcony-solar	4.34 yr	4.34yr
balcony-solar	4.35 yr	4.35yr
balcony-solar	4.43 yr	4.43yr
balcony-solar	4.61 yr	4.61yr
balcony-solar	4.63 yr	4.63yr
balcony-solar	4.66 yr	4.66yr
balcony-solar	4.7 yr	4.7yr
balcony-solar	4.73 yr	4.73yr
balcony-solar	4.82 yr	4.82yr
balcony-solar	4.82 yr	4.82yr
balcony-solar	4.91 yr	4.91yr
balcony-solar	4.95 yr	4.95yr
balcony-solar	40.7 yr	40.7yr
balcony-solar	41.4 yr	41.4yr
balcony-solar	48.6 yr	48.6yr
balcony-solar	49.7 yr	49.7yr
balcony-solar	5 yr inverter/batteries	5yr
balcony-solar	5 yr inverter/batteries	5yr
balcony-solar	5 yr inverter/batteries	5yr
balcony-solar	5 yr inverter/batteries	5yr
balcony-solar	5 yr inverter/batteries	5yr
balcony-solar	5 yr inverter/batteries	5yr
balcony-solar	5.08 yr	5.08yr
balcony-solar	5.3 yr	5.3yr
balcony-solar	5.35 yr	5.35yr
balcony-solar	5.41 yr	5.41yr
balcony-solar	5.48 yr	5.48yr
balcony-solar	5.61 yr	5.61yr
balcony-solar	5.61 yr	5.61yr
balcony-solar	5.7 yr	5.7yr
balcony-solar	5.74 yr	5.74yr
balcony-solar	5.76 to 7.68 kWh	5.76kWh 7.68kWh
balcony-solar	5.77 yr	5.77yr
balcony-solar	5.8 yr	5.8yr
balcony-solar	5.84 yr	5.84yr
balcony-solar	5.87 yr	5.87yr
balcony-solar	6.0 yr	6.0yr
balcony-solar	6.144 kWh; 7.2/1.8 kW	6.144kWh 1.8kW
balcony-solar	6.144 kWh; 7.2/1.8 kW	6.144kWh 1.8kW
balcony-solar	6.17 yr	6.17yr
balcony-solar	6.7 yr	6.7yr
balcony-solar	6.74 yr	6.74yr
balcony-solar	6.85 yr	6.85yr
balcony-solar	6.85 yr	6.85yr
balcony-solar	6.93 yr	6.93yr
balcony-solar	6.95 yr	6.95yr
balcony-solar	6.98 yr	6.98yr
balcony-solar	61.0 yr	61.0yr
balcony-solar	62.2 yr	62.2yr
balcony-solar	7.1 yr	7.1yr
balcony-solar	7.10 yr	7.10yr
balcony-solar	7.11 yr	7.11yr
balcony-solar	7.68 kWh	7.68kWh
balcony-solar	7.68 to 11.52 kWh	7.68kWh 11.52kWh
balcony-solar	72.9 yr	72.9yr
balcony-solar	74.5 yr	74.5yr
balcony-solar	8.03 yr	8.03yr
balcony-solar	8.1 yr	8.1yr
balcony-solar	8.1 yr	8.1yr
balcony-solar	8.2 yr	8.2yr
balcony-solar	8.3 yr	8.3yr
balcony-solar	9.7 yr	9.7yr
balcony-solar	9.80 yr	9.80yr
balcony-solar	9.9 yr	9.9yr
balcony-solar	A cost ceiling is the maximum upfront cost that 	5% 1%
balcony-solar	A different increment can support more cost: the	$803 $2,000 $1,413 $3,956
balcony-solar	After 27 kWh home storage plus credited PV, port	27kWh $13 $44 $96 $328
balcony-solar	At 800 W, two Stream Ultra X units with panels s	$990.01 $3,907 $897.54 $92.46
balcony-solar	At 85% round-trip efficiency, grid recharge need	85% 11.29kWh 13.02kWh 20% $169.13 $121.89
balcony-solar	At an assumed $2,500 complete cost, the combined	$2,500 3.4yr 2.4yr
balcony-solar	At the separate high-output settings, the generi	$1,874 $6,199 $1,874 $7,999
balcony-solar	Balco 260 12.8 kWh + 1.8 kW panel bundle + meter	12.8kWh 1.8kW
balcony-solar	Balco 260 12.8 kWh + 1.8 kW panel bundle + meter	12.8kWh 1.8kW
balcony-solar	Balco 260 12.8 kWh + 1.8 kW panel bundle + meter	12.8kWh 1.8kW
balcony-solar	Balco 260 12.8 kWh + 1.8 kW panel bundle + meter	12.8kWh 1.8kW
balcony-solar	Balco 260 12.8 kWh + 1.8 kW panel bundle + meter	12.8kWh 1.8kW
balcony-solar	Balco 260 and 1.8 kW panel bundle ; BC260 expans	1.8kW
balcony-solar	Balco 260 and 1.8 kW panel bundle ; BC260 expans	1.8kW
balcony-solar	Battery time-shifting supplies most of the model	$84.43 $130.91 12.2yr 18.9yr
balcony-solar	Bluetti Apex 300 plus two B500K batteries starts	$5,077
balcony-solar	Ceilings discount savings at 5% per year, assume	5% 1% 0%
balcony-solar	Cheap-hour charging does not cut the annual peak	20.16kW
balcony-solar	Component prices were checked on 2026-10-24. The	$1.1193
balcony-solar	Expanding Stream storage from 7.68 to 11.52 kWh 	7.68kWh 11.52kWh $26.67 $1,084 40.66yr $273.72 $1,084 3.96yr
balcony-solar	For qualifying receptacle PV, the statutory 1.2 	1.2kW
balcony-solar	For that same standalone case, reserve from 10% 	10% 30% $742 $581 $696 $603
balcony-solar	For the separate generic 3.84 kWh/1.2 kW storage	3.84kWh 1.2kW $434 $764 $666
balcony-solar	Generic home storage alone saves $1,964/yr at 13	$1,964 13.5kWh $2,490 27kWh $2,378
balcony-solar	Home 13.5 kWh + Panels + portable battery; no ex	13.5kWh
balcony-solar	Home storage; 13.5 kWh	13.5kWh
balcony-solar	Panels add 1 kW DC beside the existing rooftop. 	1kW 3.84kWh 0.8kW
balcony-solar	Portable battery only; 0.8 kW output	0.8kW
balcony-solar	Present-NBT repricing gives the matched portable	$752 $778 $122 $171
balcony-solar	Price panels against their own saving. After mat	0.8kW $456 $140 $1,936 $3,379 $597 $1,041
balcony-solar	Sensitivity: 1.2 kW shared AC output; 1.5 kW DC 	1.2kW 1.5kW
balcony-solar	Standard baskets include 1.6 kW DC of Renogy pan	1.6kW $1,593.99 1.8kW
balcony-solar	Stream needs its supported phase, circuit and co	1.8kW
balcony-solar	The 3.84 kWh portable runtime example gives 9.14	3.84kWh 9.14hours 2.28hours
balcony-solar	The Balco bundle includes 1.8 kW DC from four 45	1.8kW $254.90
balcony-solar	The capacity sweep uses standalone generic stora	1.2kW 1.2kW
balcony-solar	The generic case adds 1 kW DC of panels and 3.84	1kW 3.84kWh 0.8kW 20% 85%
balcony-solar	The manufacturer advertised one EcoFlow Stream U	$1,399 1.92kWh $255 $295
balcony-solar	The matched portable-only case buys 1,278 kWh of	1,278kWh 533kWh 1,540kWh 272kWh 87.6kWh 23,132kWh 9,360kWh
balcony-solar	The owner's Delta Pro Ultra X proposal starts at	$7,999 $8,373 $1,800
balcony-solar	The primary simulation uses a 0.8 kW shared outp	0.8kW 1.2kW
balcony-solar	The standard baskets add $1,593.99 for four 400 	$1,593.99
balcony-solar	These 22 cases start after the free EV change, r	20% 85% 1.2kW
balcony-solar	With panels and no extra credit, the battery cha	1,505kWh 266kWh 87.6kWh 22,879kWh 10,743kWh 9,560kWh
balcony-solar	Without extra-export credit, panels alone change	$103 $742
pre	Household Single-family home · SDG&E Coastal cli	10.05kW
pre	SDG&E Green Button 15-min electric + daily gas i	365days 365days
pre	super-off-peak 12.5¢ off-peak ~51¢ super-off 12.	12.5¢ 51¢ 12.5¢ 61¢ 87¢
s0	$1,222/yr	$1,222
s0	5.9–6.1 yr	5.9yr 6.1yr
s0	Across 10am–2pm, grid power averages ~2.5× clean	365days 416kg
s0	Actual electric bill: $3,282/yr from a complete 	$3,282 365days
s0	After that free change, one proposed Powerwall 3	$2,378 $14,500 6.1yr $218 27yr
s0	Always-on baseload: identified, de-prioritized. 	88.2% 1.03kW 8,760hours 9,023kWh
s0	At 800 W, two Stream Ultra X units with panels s	$990.01 $3,907 $897.54 $92.46
s0	Battery comparisons use different starting cases	$2,464 $2,378 $14,500 6.1yr
s0	Fix EV charging timing. Moving all of it to supe	$1,222 100% $1,010 80% 80% 2,618kWh 911kWh 1,708kWh 13,806kWh 25% $479
s0	Free win: fully super-off-peak EV charging (sess	100%
s0	Larger additions can use a separate eligible tar	$2,106.33 $2,458.39
s0	Modeled hardware-only battery payback before and	8.4yr
s0	More solar? Defer the purchase. The 10.05 kW arr	10.05kW 60% 63%
s0	Plan: stay on EV-TOU-5. It is the cheapest table	$961
s0	Stay on EV-TOU-5. Change the EV schedule first: 	$1,222 80% $1,010
s0	The actual electric bill was $3,282/yr (~$274/mo	$3,282 $274 365days
s0	The free EV-charging fix saves a modeled $1,222/	$1,222 6.1yr
s0	The gap between the actual and modeled totals is	$1,619.16 $1,236.21
s0	The lifetime model reaches the gross solar cost 	$37,845 $16 $2,353 30% $5,000 11.8%
s0	The model reaches the $37,845 gross cost during 	$37,845 $16 $2,353 $5,000
s0	The owner identifies the load as home-lab comput	$323
s0	The price map values that load at about $3,155/y	$3,155 $3,194 1.2%
s0	Use the 10am–2pm weekday super-off-peak window. 	12.5¢ 10.4¢
s0	Weekday super-off-peak: 12.5¢ midday power, year	12.5¢
s0	~$274/mo	$274
s1	0 of 45 buckets differ; max residual 0.50 kWh (=	0.50kWh 0.132%
s1	Grid flows come from SDG&E's meter (23,376 kWh i	23,376kWh 9,964kWh 365days 29,914kWh 13,800kWh
s1	The annual Enphase record shows 16,502 kWh of so	16,502kWh 1,642kWh 1.2% 1.5%
s1	The saved SAM8760 load series totals 29,857 kWh,	29,857kWh 57kWh 0.2%
s10	$136.35/yr	$136.35
s10	$160.58/yr	$160.58
s10	$224.03/yr	$224.03
s10	$259.71/yr	$259.71
s10	$29.35/yr	$29.35
s10	$360.38/yr	$360.38
s10	$43.73/yr	$43.73
s10	$73.08/yr	$73.08
s10	$99.13/yr	$99.13
s10	+350.31 , components +350.31, residual $0.00	$0.00
s10	100% (whole floor, unverified — a live possibili	100%
s10	143.1 yr	143.1yr
s10	19.5% (if a dryer is present at the external ben	19.5% 108therms
s10	24 periods, 699 days modeled · same-date bill ra	699days
s10	30.8 yr	30.8yr
s10	42.4 yr	42.4yr
s10	7 periods, 216 days modeled	216days
s10	71.7% (if a dryer is present at the external ben	71.7% 38therms
s10	A super-off-peak timer lowers the modeled electr	$72.38 $288.00 $431.14
s10	A water-heater conversion has no confirmed elect	125%
s10	Across the full period, the CCA arrangement cost	$197.97 $180.46 $17.51 9.7% $2.25
s10	Actual current charges total $3,282.22 for June 	$3,282.22 $274 $81 $4,901.38
s10	After $406.87 of avoided gas, the uniform cases 	$406.87 $87.02 $140.35 $7.00 $7.00
s10	Another four cells, with actual CEA charges tota	$23.01
s10	Answering household.appliance_fuels settles whic	$5.85
s10	As a sensitivity, each additional $12 per month 	$12 $144
s10	At COP 3.5 under the illustrative uniform schedu	167.0yr 47.1yr 68.3yr
s10	At COP 3.5, the modeled electricity increase is 	$111 $320 $561
s10	At central UEF and the 100%-floor share, the uni	100% 20.5yr $2,800 30.8yr $4,200 58.7yr $8,000
s10	At the central installed-cost estimate, modeled 	30.8yr 100% 143.1yr
s10	At the unverified 100%-floor share and central U	100% 608kWh 193kWh $224.03 $136.35
s10	CCA cost $20.77 less ($10.85/yr less) — the pric	$20.77 $10.85
s10	CCA product = "Clean Impact Plus", only a +$0.00	$0.001 3.871¢
s10	CCA would have cost $80.25 more ($135.70/yr) — n	$80.25 $135.70
s10	CEA would have been $9.87 cheaper (−5.5%) — one 	$9.87 5.5%
s10	Daily meter readings total about 343 therms/yr. 	343therms 143therms $922 $2.70 $4,204 $3,282 $922
s10	Direction A compares the same CCA-era usage at C	699days $20.77 $10.85
s10	Direction A remains the comparison basis because	$9.87 $1.36 $27.87 $10.85
s10	Direction B prices seven bundled-era periods, 21	216days $80.25 $135.70 $472.80
s10	For EV-TOU-5, it replaces the $16 monthly Basic 	$16 $8.15
s10	For the three priced cells, the data supports tw	$84.47 $18.68 $103.15 $15.48 $68.99 $84.47 $34.16 $20.77 $89.76
s10	Fourteen net-export cells are excluded. Their ac	$338.87 $0
s10	Generation billed at $0.51684 on-peak / $0.15975	$0.51684 $0.15975 $0.04961
s10	Historical fixed charges change modeled cost by 	$25.50 1.6% $47.39 2.9%
s10	If an AC replacement is already due, the furnace	$4,098 47.1yr 64.0% 100% 71.7% 19.5%
s10	On net-import energy that this analysis can pric	$10.85
s10	On priced net-import energy, the CCA (Clean Ener	$11 699days $338.87
s10	On the furnace's standalone install-cost basis, 	16.6% 100% 71.7% 19.5%
s10	On the matched June 2026 basis the same cases gi	$4,098 36.2yr 15yr 15yr 14.2yr $14,529 128.2yr 15yr 15yr 50.5yr
s10	On the matched June 2026 basis, the installation	$39.91 364.0yr 242.1yr $103.48 40.6yr 34.0yr
s10	On the matched June 2026 basis, with $379.86 of 	$379.86 $60.01 $113.34 $20.01
s10	On the unverified 100%-water-heater-share basis,	100% $18,729 $203.91 91.8yr $163.49 114.6yr
s10	Over the study's 15-year useful life, the unifor	15yr $4,098 4% 5% $3,130 $3,195 $2,538 $2,641 $4,020 $4,025 15yr $803 $1,022 $598 $831
s10	Price timing changes more than the fixed-weight 	14.6% 7.8% 4.0% 2.01yr 35.1% 14.2% 20.6% 21.1% 97.8%
s10	Seasonal totals cannot supply the missing hourly	8,708kWh 3,645kWh
s10	Separately, the statements' printed charges of $	$922.34 $747.86 $174.48 $174.22 $0.26
s10	Simple payback depends on the heating schedule. 	$4,098 29.2yr 15yr 15yr 13.8yr 13.0yr $14,529 103.5yr 15yr 15yr 46.2yr
s10	The $136.35 interval-based saving is $68.65/yr b	$136.35 $68.65 $205
s10	The $178.93 TOU energy increase contains two sep	$178.93 $84.47 $94.46
s10	The 12 statements in the annual gas baseline bil	341therms $922.34 9therms $22.94 72therms $203.25 61therms $170.88 342.6therms 12.2therms
s10	The 2024 statement applies $128.39 of NEM genera	$128.39 $48.25 $5.06 $123.33
s10	The AB 205 fixed charge already appears in these	$24.15 $0.79343
s10	The AC-only comparator is Table 7's $10,431 case	$10,431 $4,098 $13,808
s10	The actual and modeled totals cover different 36	365days $1,619.16 $53.96 3.3%
s10	The actual baseline uses 12 detailed electric st	365days 915days
s10	The billing-history export shows $0.00 current c	$0.00 $78.22
s10	The cited 2025 California Statewide Codes & Stan	$14,529
s10	The combined-install calculation continues to us	$203.91
s10	The conversion assumes an existing furnace effic	78% 78%
s10	The dryer and cooking benchmark high ends total 	122.6% 78.8% 43.8% 168therms $0.00
s10	The early-summer bill rises from $48.25 to $398.	$48.25 $398.56
s10	The electric model also adds both loads before i	$0.07 $203.91
s10	The gas regression uses 364 days of daily readin	364days 0.376therms 0.1812therms 206therms $557
s10	The heating-degree-day regression assigns up to 	137therms $360.38
s10	The joint model prices both conversions together	$136.35 $87.02 $223.37 $19.39 $19.39 $0.00 $123.58 $60.01 $183.59 $20.04
s10	The model allocates each statement's billed ther	$406.87 $379.86
s10	The modeled water-heater step avoids up to $360/	$360 $407
s10	The next term changes modeled cost by −$273.12, 	$273.12 16.9% $290.53 $17.41 $273.12
s10	The payment mode stays the same. On May 2, 2025,	$0.00
s10	The remaining −$1,236.21, about 76.3% of the gap	$1,236.21 76.3% 99.0%
s10	The same 2026 statement prints both providers' r	$170.59 $180.46 $9.87 5.5%
s10	The saved GR-Residential gas statements show var	$2.25 $2.81 $0
s10	The schedule ranges are +$296.33/yr to −$154.61/	$296.33 $154.61 $314.78 $61.01 $268.64 $295.03
s10	The separate flat-price midday-timer calculation	$205 $136.35 100% $68.65 $136.35 $288.00
s10	The two directions disagree in sign: Direction A	$10.85 $135.70 $377.60 $18.16 $20.77
s10	The unanswered household.appliance_fuels field l	38therms 108therms 27.7% 78.8% 40therms 60therms 29.2% 43.8%
s10	The water heater can avoid at most $360.38/yr of	$360.38 137therms
s10	This statement belongs to the 699-day comparison	699days $10.85
s10	This study's regression finds 205 therms/yr of s	205therms 4.3% 6.4%
s10	Together, the sourced delivery and fixed-charge 	$72.89 4.5% 1,168.3kWh 247days $72.89
s10	Two generation-side charges have no counterpart 	$13.09 0.8% $3.94 0.2%
s10	Two provider effects sit outside this energy-onl	$8.07 $189.93 $2.09 $0.09 $2.00 $10.85
s10	Under the uniform schedule at COP 4.2, standalon	103.5yr 29.2yr 2075.6yr 585.4yr $7.00
s10	With gas at each statement's own rates, the inst	$67.56 215.1yr 167.0yr $116.89 35.9yr 30.8yr
s10	With no recurring fixed charge to release, that 	167.0yr $0 242.1yr
s10	Within the same three priced cells, the price ef	$0.63 $25.11 $9.00 $10.81 $16.49 $24.36
s10	fixed charge ($16.00/mo → $0.79343/day)	$16.00 $0.79343
s10	observed change (32 days → 29 days)	32days 29days
s10	−$23.01 — each cell's printed comparison segment	$23.01
s10	−$338.87 — CEA's credit alone. No same-date bund	$338.87
s10	🔑 The relief credit does NOT apply. There's no ~	$210
s11	$10,100	$10,100
s11	$15,900	$15,900
s11	$21,500	$21,500
s11	$28,000 — crosses the ITC-net $26,492	$28,000 $26,492
s11	$34,600	$34,600
s11	$37,900 — crosses the gross $37,845; $37,868 to 	$37,900 $37,845 $37,868 $23
s11	$4,900	$4,900
s11	At June 1, 2026 rates, the same usage year costs	$9,853 $4,901 $4,950 $0.30 $0.42
s11	If the 30% federal ITC was claimed, the $26,492 	30% $26,492 77%
s11	The $4,901 modeled annual balance before settlem	$4,901 $289.60 5.9% $488.15 10.0% $777.75 15.9%
s11	The available bills show the limitation of a sin	4.0% 2.01yr 14.2% 35.1% 20.6% 21.1%
s11	The configured case, a Mar 1, 2026 change with t	$23 $37,868
s11	The invoice records $37,845 paid in full in Dece	$37,845 10%
s11	The model reaches the $37,845 gross cost during 	$37,845 $16 $2,353 $115
s11	The table shows the configured case. The cumulat	$100 $100
s11	Two inputs that the evidence does not settle set	$16 $409 $2,338 $2,353
s11	Without the March and April weekday midday windo	$0.45 $40,191 52%
s11	~$3,200	$3,200
s11	~$4,900	$4,900
s11	~$5,200	$5,200
s11	~$5,600	$5,600
s11	~$5,800	$5,800
s11	~$6,400	$6,400
s11	~$6,700	$6,700
s12	August 12, 2024 cleaning: $200 cost and +11.8% p	$200 11.8%
s12	The 2024 pre-cleaning median, 57.8 kWh per day, 	57.8kWh 11.8% 0kWh 8.6% 19days
s12	The 2024-08-12 study estimates an 11.8% producti	11.8%
s12	The evidence supports a broad soiling estimate o	0.45% 2.4% 0% 3.4% 0.45% 0.64% 10.6% 2.4%
s12	The study compares production in the 30 days bef	30days
s12	These estimates do not describe one steady proce	$68 $348 $0.315 $0.30
s13	$0.076	$0.076
s13	$0.078	$0.078
s13	$0.125	$0.125
s13	$0.127	$0.127
s13	$0.462	$0.462
s13	$0.470	$0.470
s13	$0.511	$0.511
s13	$0.519	$0.519
s13	$0.556	$0.556
s13	$0.605	$0.605
s13	$0.819	$0.819
s13	$0.868	$0.868
s13	+$10,105	$10,105
s13	+$14,797	$14,797
s13	+$5,422	$5,422
s13	+$7,155	$7,155
s13	10-yr NPV (5% discount)	10yr 5%
s13	12%/yr	12%
s13	3%/yr	3%
s13	4.9 yr	4.9yr
s13	5%/yr	5%
s13	5.3 yr	5.3yr
s13	5.6 yr	5.6yr
s13	5.8 yr	5.8yr
s13	8%/yr (assumed scenario)	8%
s13	A separate flat-credit sensitivity gives $2,534 	$2,534 3¢ $2,520 5¢ $2,500 8¢ $2,500 $2,534 $2.75 5¢
s13	A summer weekday kWh from 10am to 2pm costs 12.5	12.5¢
s13	At 2026 NBT prices, the same dispatch adds $2,51	$2,517.25 $2,464 51¢ 87¢ 4.7¢ $2,106.33
s13	CAISO records cover 364 of the analysis year's 3	365days 270.1kg 5,402.4kg
s13	March 8, 2026 uses the month's hour-of-day means	364days
s13	Modeled pre-settlement NEM 2.0 value is $2,106–2	$2,106 $2,458 416kg
s13	Moving the 2,618 mistimed EV kWh to overnight in	232.8kg 182.8kg 416kg
s13	Question 10: modeled NEM 2.0 grandfathering valu	$2,106.33 $2,458.39
s13	Summer's full-window trend is driven by one $0.0	$0.0484 21.4% 0.48% 95% 4.73% 3.95% 10.01% 10.05%
s13	That policy avoids 244.1 kg per year net but sav	244.1kg $144.58 $2,464.25 $2,319.67 63.1¢ 687.0kg 0.187kg
s13	The 3%, 5%, 8%, and 12% table therefore stays an	3% 5% 8% 12%
s13	The NBT battery comparison uses published 2026 p	20yr
s13	The alternative excludes SDG&E's Generation comp	$2,458.39 $352.06
s13	The archived October 2025 year-to-date NEM ledge	$1,005.31 $492.91 $512.40
s13	The carbon-focused policy uses the same control 	46.7% 53.3% 205.6kg
s13	The cost-focused and carbon-focused runs cycle 4	2,394kWh $2,464.25 $2,464 $5
s13	The household exports mostly at midday, when NBT	1¢ $1.08 4.7¢
s13	The mixed policy discharges when electricity is 	$1,934.79 79% 172.7kg 2% 1.7% 71.4kg
s13	The model values NEM 2.0 grandfathering at $2,10	$2,106.33 $2,458.39 $4,901.38 $7,007.70 $2,106.33
s13	The nine-year-locked schedule rises between year	$0.087 $0.090
s13	The price-aware battery policy used in §6 and §7	270.1kg
s13	The price-aware policy gives 4,930.2 kg CO₂ per 	4,930.2kg 442.9kg
s13	The principal case combines SDG&E Delivery and G	$0.01
s13	The simulation in data/deep_results.json uses th	$2,378 0% 10% 0.5% 2.5% $12,500 $17,000 5.7yr 5.0yr 6.6yr 4% $7,548 $2,378
s13	The table starts with $2,378/yr of additional ba	$2,378 $14,500 1% 5% $1,718 $2,378
s13	This analysis covers delivery only. Of 915 days,	915days $0.00000
s13	Weekday 10am to 2pm has the same super-off-peak 	$1,222 915.1kg
s13	Winter's full-window fit does not establish grow	9.55% 95% 1.39% 21.70% $0.0286 12.6% 4.22% 95% 6.89% 16.66% 15.26% 28.19%
s14	Bill validation: analysis/parse_bills.py reads 1	365days $3,282
s14	Carbon ( §13 ): CAISO Today's Outlook provides f	365days
s14	Charging uses solar surplus first, then super-of	90% 11.5kW 5kW 8kW 2.5kW
s14	Cleaning diff-in-diff ( §12 ): 30-day pre/post w	30days
s14	Data sources: SDG&E My Energy Center: Green Butt	10.05kW
s14	Environmental sources: NOAA/RCC ACIS daily preci	365days
s14	Four policies simulate 15-minute operation for o	$1,718 $1,952 $2,327 $2,464 6.3%
s14	Grid data: SDG&E Green Button 15-min export (37,	365days
s14	NBT counterfactual & price map ( §13 ): the prin	8¢
s14	NEM-ST SC 1(f), sheet 6 specifies metered-interv	456days 0.995kWh 0.520kWh 1.56kWh
s14	Package savings compare runs of analysis/behavio	$3,282
s14	Plan-matrix scope: The §3 and §4 comparisons ran	$2,458 $2,464
s14	Quiet-night floor method ( usage evidence ): ana	2kW 8,760hours 1.2%
s14	Rates: SDG&E Total Rates Tables eff. 6/1/2026 (E	$0.02828 $0.00591 $0.79343 9.2kWh
s14	Solar/load data: The sources are Enphase SAM 876	2%
s14	The EV detector selects contiguous runs of at le	2.5kW 24hours 8kW 11.5kW
s14	The battery changes the physical import/export s	$2,378
s14	The pre-fit adequacy rule needs at least three d	365days 95%
s15	$1,222/yr reference	$1,222
s15	*The ~4% figure belongs to the modeled battery p	4% 874kWh
s15	1 · Check EV charging ($0)	$0
s15	17%	17%
s15	81%	81%
s15	Check how the two cars share the installed charg	11.5kW 23kW 12.5¢
s15	Check manufacturer enrollment if DSGS revenue af	$97 $213
s15	Request a panel and service capacity check with 	16.5kW 11.5kW 5kW 11.5kW
s15	Request a quote for a connection this panel supp	120%
s15	Use midday charging when a car is home. Plug in 	10.4¢
s15	~4%*	4%
s15	≥95%	95%
s2	Array: The registration records 30 × Panasonic 3	10.05kW
s2	At age 6, the 10.05 kW array produced 16,502 kWh	10.05kW 16,502kWh 1,642kWh 63%
s2	Daily range: mean 45.2 kWh · best ~63 · worst 2.	45.2kWh
s2	In service since: permission to operate (PTO) De	20yr
s2	Inverters: 30 × Enphase IQ7X microinverters (IQ7	9.45kW
s2	Production: 16,502 kWh/yr (CT meter; PVOutput an	16,502kWh 2%
s2	Specific yield: 1,642 kWh/kW/yr · capacity facto	1,642kWh 18.7%
s2	The array exports 60% of its production. Of thos	60% 63%
s2	Where it goes: annual production equals 55% of t	55% 29,914kWh 6.5MWh 40% 10.0MWh 60%
s3	$4,519.65 — "Your Best Plan" ✓	$4,519.65
s3	$4,576	$4,576
s3	$4,882	$4,882
s3	$5,464.92	$5,464.92
s3	$5,537	$5,537
s3	$5,843	$5,843
s3	$6,081	$6,081
s3	$6,297	$6,297
s3	$6,356	$6,356
s3	$6,373.78	$6,373.78
s3	$6,441	$6,441
s3	$6,466	$6,466
s3	$6,621.44	$6,621.44
s3	$6,720	$6,720
s3	$6,913	$6,913
s3	$7,261	$7,261
s3	*TOU-DR-P excludes $1.16/kWh Reduce-Your-Use eve	$1.16 1.2% 1.5% $6,098 $6,491
s3	+$1,474	$1,474
s3	+$1,560	$1,560
s3	+$2,031	$2,031
s3	+$2,379	$2,379
s3	+$961	$961
s3	CEA vs SDG&E generation: the bills show the CEA 	$0.001 3.871¢ $300 $4,882 $4,576 $10.85
s3	EV-TOU-5 costs least in the comparison below. Ea	2.1¢ $0.79343
s3	EV-TOU-5 is still the cheapest plan for this hou	$4,882
s3	NBC are charges on eligible grid consumption. Ea	$0.10663 130% 9.0kWh
s3	The $10.85/yr estimate averages 24 CCA-era billi	$10.85 $338.87 $23.01
s3	Why EV-TOU-5 wins: Most imports use its cheapest	64% 4.1¢ 16.3¢ 32.9¢ 12.5¢ 61¢ 87¢ $0.79
s4	$1,048/yr	$1,048
s4	$1,759/yr	$1,759
s4	$2,424	$2,424
s4	$2,458/yr	$2,458
s4	$4,084	$4,084
s4	$4,882	$4,882
s4	$5,308	$5,308
s4	$5,843	$5,843
s4	$6,356	$6,356
s4	A battery stores cheap energy for use when grid 	365days $3,282 $2,424
s4	Conclusion: among the three table-rate plans tes	$961 $1,660 $1,474 $2,884
s4	No — the battery widens EV-TOU-5's lead over EV-	$961 $1,660
s4	The bill analysis assigns about 4.5% of the gap 	4.5% 3% 17% 1%
s4	The two methods differ in more than their rates.	$4,901.38 $4,881.73 $19.65
s4	modeled · table rates · cross-plan ranking analy	13.5kWh 11.5kW $4,901 $2,464
s5	Holding 1.03 kW across the entire year gives a m	1.03kW 9,023kWh $3,155 $3,194 $39 1.2%
s5	Large loads run during 4–9pm on-peak: Intervals 	2.5kW 2,606.8kWh 911.0kWh 1,695.9kWh 61¢ 87¢
s5	Midday exports earn little. Since the 2026 TOU c	10.4¢ 51¢ 87¢
s5	On-peak grid imports fall 78% with one Powerwall	78% 874kWh 92% 330kWh 2.5kW
s5	Other off-peak hours: The detector finds 1,395.4	1,395.4kWh
s5	Super off-peak accounts for 64% of imports, off-	64% 19% 17% 17% 42%
s5	The 4–9pm on-peak window takes 17% of imported k	17% 42%
s5	The annual cost is not an amount this analysis s	$323 $289
s5	The gate selects nights by measured power. It do	0.14kW 0.84kW
s5	The left axis shows measured imports and physica	$289.60 $488.15
s5	The meter's 1am to 5am import floor has a median	1.03kW 8,760hours 9,023kWh $3,155
s5	The owner identifies the main floor as intention	$323 $289
s5	The quiet-night floor is 1.03 kW median, with a 	1.03kW 0.82kW 1.36kW 2kW 88.2%
s5	The summer battery chart combines a hypothetical	12.5¢ 51¢
s5	These annual values extrapolate four overnight h	8,760hours $86
s5	Whole-home evening grid imports: summer evenings	3kW 4kW 25% $479
s6	$1,057	$1,057
s6	$1,233	$1,233
s6	$1,248	$1,248
s6	$1,410	$1,410
s6	$1,680	$1,680
s6	$1,714.12	$1,714.12
s6	$1,718/yr · 3,156 kWh served	$1,718 3,156kWh
s6	$1,952/yr · 3,778 kWh	$1,952 3,778kWh
s6	$1,964	$1,964
s6	$10,579	$10,579
s6	$103	$103
s6	$108	$108
s6	$13	$13
s6	$14,561	$14,561
s6	$162	$162
s6	$17	$17
s6	$170	$170
s6	$18,462	$18,462
s6	$2	$2
s6	$2,012	$2,012
s6	$2,054	$2,054
s6	$2,056	$2,056
s6	$2,064/yr · 3,695 kWh	$2,064 3,695kWh
s6	$2,084	$2,084
s6	$2,296/yr · 4,336 kWh	$2,296 4,336kWh
s6	$2,327/yr · 4,720 kWh · 1.01 cycles/day	$2,327 4,720kWh
s6	$2,378	$2,378
s6	$2,457	$2,457
s6	$2,463	$2,463
s6	$2,464	$2,464
s6	$2,464/yr · 4,710 kWh · 1.01 cycles/day	$2,464 4,710kWh
s6	$2,490	$2,490
s6	$2,535.18	$2,535.18
s6	$2,543.47	$2,543.47
s6	$2,554	$2,554
s6	$2,570	$2,570
s6	$2,570	$2,570
s6	$2,594	$2,594
s6	$2,598	$2,598
s6	$2,599	$2,599
s6	$2,599	$2,599
s6	$2,599	$2,599
s6	$2,782	$2,782
s6	$2,793/yr · 5,580 kWh · 0.60 cycles/day	$2,793 5,580kWh
s6	$2,897	$2,897
s6	$2,931	$2,931
s6	$2,933/yr · 5,579 kWh · 0.60 cycles/day	$2,933 5,579kWh
s6	$2,971	$2,971
s6	$23	$23
s6	$23	$23
s6	$3,018	$3,018
s6	$3,044	$3,044
s6	$3,150	$3,150
s6	$3,512	$3,512
s6	$4,457	$4,457
s6	$4,490	$4,490
s6	$42	$42
s6	$437	$437
s6	$474	$474
s6	$5	$5
s6	$5	$5
s6	$5,498	$5,498
s6	$53	$53
s6	$601	$601
s6	$7,836	$7,836
s6	$71	$71
s6	$742	$742
s6	$762	$762
s6	$785	$785
s6	$79.47 (3.2% of its own saving)	$79.47 3.2%
s6	$8,344	$8,344
s6	$8.29 (0.3% of its own saving)	$8.29 0.3%
s6	$829.35 (48.4% of its own saving)	$829.35 48.4%
s6	$9	$9
s6	$92	$92
s6	*2026 estimated installed prices; get quotes. Wh	82kWh 45kWh
s6	*The cost estimate follows a straight line betwe	$14,500 13.5kWh $20,400 27kWh 11.5kW $437 $8,600
s6	1 × PW3 (13.5 kWh)	13.5kWh
s6	10 kWh	10kWh
s6	10.0 yr	10.0yr
s6	13.5 kWh — 1× Powerwall 3 (modeled)	13.5kWh
s6	15 kWh	15kWh
s6	20 kWh — the knee	20kWh
s6	25 kWh	25kWh
s6	27 kWh — PW3 + Expansion (modeled)	27kWh
s6	30 kWh	30kWh
s6	35 kWh	35kWh
s6	40 kWh	40kWh
s6	5 kWh	5kWh
s6	5.9 yr	5.9yr
s6	5.9 yr	5.9yr
s6	6.1 yr	6.1yr
s6	6.2 yr	6.2yr
s6	6.2 yr	6.2yr
s6	6.2 yr	6.2yr
s6	6.3 yr	6.3yr
s6	6.7 yr	6.7yr
s6	6.8 yr	6.8yr
s6	7.0 yr	7.0yr
s6	7.3 yr	7.3yr
s6	7.5 yr	7.5yr
s6	7.8 yr	7.8yr
s6	7.9 yr	7.9yr
s6	8.3 yr	8.3yr
s6	8.6 yr	8.6yr
s6	8.6 yr	8.6yr
s6	8.7 yr	8.7yr
s6	9.2 yr	9.2yr
s6	A household enrolls through one of the roughly 1	$97 $213 50.0% 60.0%
s6	A stored kWh costs 11.7¢ from midday solar surpl	11.7¢ 14.0¢ 61¢ 87¢ 51¢
s6	All 674.2 kWh stored from solar comes from midda	674.2kWh 100.0% 11.7¢ 46.2¢ 49.8¢ 51.3¢ 55.3¢ 51.1¢ 51.9¢
s6	All policies charge from eligible solar surplus 	11.5kW 90% 5kW 8kW
s6	Ask the installer to check simultaneous EV and b	16.5kW 11.5kW 5kW 11.5kW
s6	Before the EV change, elasticity is 0.45 for ene	10kW 15kW
s6	Compare hardware after the free schedule change.	$2,464 $1,718
s6	Elasticity measures the percent change in saving	13.5kWh 11.5kW
s6	Essentials (~17 kWh/d)	17kWh
s6	Event-aware pre-staging raises net VPP revenue t	$169.79 50.0% 20% $138.52 $31.27 22.6% $127.26 $176.96 181.12kWh 235.65kWh 54.53kWh 30.1% $11.26 $7.17 $18.43 $49.70
s6	Every row uses a repeatable annual charge cycle.	90%
s6	Five of 365 days lack a matching prior day: day 	365days $28.22 $829.35
s6	Home storage; 13.5 kWh	13.5kWh
s6	Home storage; 27 kWh	27kWh
s6	House minus EV (~46 kWh/d)	46kWh
s6	No battery is installed. These cases estimate pu	10.05kW 9.45kW
s6	PW3 + Expansion (27 kWh)	27kWh
s6	Past 27 kWh after the EV change, extra capacity 	27kWh 40kWh 5,176.55kWh $2,599.10
s6	Payback sensitivity (tornado) modeled : around t	5.9yr 2.5yr 2.0yr
s6	Perfect information separates forecast error fro	$2,535.18 $8.29 $821.06 $8.29
s6	Portable battery only; 0.8 kW output	0.8kW
s6	Pre-staging leaves 23 of 46 hours below the deli	46hours
s6	Published DSGS settlements supply the $/kW payme	$150 $350
s6	Summer off-peak buckets settle as net exports an	3.1%
s6	Tesla Powerwall 3 (PW3) : 11.5 kW discharge capa	11.5kW 10yr 15yr $1,500 $270
s6	The 30% federal credit expired December 31, 2025	30%
s6	The DSGS backtest models one revenue route; curr	$50 $115
s6	The assumed, uncited 20% reserve applies only du	20% 0%
s6	The battery model withholds service from every i	2.5kW 2,548.2kWh 1,707.5kWh 840.7kWh
s6	The battery model withholds service from interva	2.5kW
s6	The combined event calendar gives $138.52 net, b	$138.52 $127.26 $138.52 181.12kWh $11.26 0% $197.70 240.04kWh
s6	The comparison fixes capacity at 13.5 kWh, disch	13.5kWh 11.5kW 5kW 90%
s6	The district-based exposure estimate is 1–2.5 ou	$25 $100 $25 $250 1hours $25 2.5hours $100
s6	The home imports 8,521 kWh/yr outside super-off-	8,521kWh 5,972kWh 1,950kWh 4,022kWh 13.5kWh 4,710kWh 27kWh 5,579kWh
s6	The hypothetical battery models $97–$213 over th	$97 $213
s6	The knee, the first capacity increment that no l	10yr 20kWh $437 10yr 20kWh 10.3yr 19.3yr 15kWh 13.5kWh 15kWh 27kWh
s6	The model records a delivered cost for each stor	12.5¢ 14.0¢
s6	The modeled policy captures 96.9% of the maximum	96.9% $79.47 3.2% $2,464
s6	The optimizer excludes the daily fixed charge be	$5.9 $0.000001
s6	The price-aware policy tests both charging and d	$138 27kWh
s6	The purchase comparison uses the battery added a	$2,378 $14,500
s6	The sizing sweep tests capacity from 5–40 kWh at	5kWh 40kWh 11.5kW 5kW 15kW 13.5kWh
s6	The tested day-ahead forecast schedule saves les	0.67kWh 1.18kWh
s6	The threshold is an assumption about the load. A	$14,500
s6	With 20% reserve, the combined calendar misses 2	20% 52.2% 0% 37.0% 1kWh 2hours 16days
s6	analysis/rates.py prices the energy given up dur	10.6¢ 7.6¢ 90% 11.7¢
s6	~$0	$0
s6	~$0	$0
s6	~$0	$0
s6	~$13,000	$13,000
s6	~$14,500	$14,500
s6	~$20,400	$20,400
s6	~$8,500	$8,500
s7	+ DSGS VPP revenue $97–$213 across 14 aggregatio	$97 $213
s7	+$0.61	$0.61
s7	+$136.25	$136.25
s7	+$16.49	$16.49
s7	+$17.62	$17.62
s7	+$208.55	$208.55
s7	+$21.84	$21.84
s7	+$60.31	$60.31
s7	+$75.99	$75.99
s7	+$79.27	$79.27
s7	A separate Monte Carlo over escalation, fade and	5.7yr $750
s7	A seven-input Monte Carlo varies rate escalation	2.05% 5.5yr 4.8yr 6.5yr 10yr 25yr
s7	At 800 W, two Stream Ultra X units with panels s	$990.01 $3,907 $897.54 $92.46
s7	At June 1, 2026 rates, every package owes the sa	$289.60 7.9% 22.2% 26.7% $486.74 $484.12 $485.66
s7	Backup: sized for essentials + partial house. En	14days
s7	Battery-alone payback after the free change is a	6.1yr $14,500 $2,378 $2,464 5.9yr 8.4yr 5.9yr
s7	Check the EV schedule first; request a battery q	$1,222
s7	EV charging discipline: $1,222/yr at 100% compli	$1,222 100% $1,010 80% 80% 2,618kWh 911kWh 1,708kWh 312kWh
s7	Each figure is a change in the signed annual cre	$97.01 $386.62 $289.60 $777.89 $1,437.06 $1,300.00
s7	Free schedule change · $0	$0
s7	Home storage · one Powerwall 3 · estimated $14,5	$14,500
s7	Home-storage expansion · 27 kWh total · estimate	27kWh $20,400
s7	Modeled annual balance before settlement at cons	$1,302 $4,901 $3,282
s7	Modeled annual balance before settlement at cons	$3,679 $4,901 $3,282
s7	Moving an assumed 25% of 4–9pm house load adds a	25% $479 $1,701 50% $2,181
s7	Moving on-peak one hour later raises the modeled	$136.25 $522.93 $1,397.83
s7	One Powerwall 3 then adds $2,378/yr, for about 6	$2,378 6.1yr 10yr $218 27yr
s7	Saves ~$218/yr more than MID in the integrated p	$218 $3,818 $3,600 27yr $5,900
s7	Site limit. The 60 A battery breaker is 45 A ove	120%
s7	The $5,900 increment mainly adds outage enduranc	$5,900 $218
s7	The audited year's fixed charge was $264.10/yr, 	$264.10 8.05% $3,282 $50.67 $213.43 $479.76 14.62%
s7	The free EV-charging fix is worth a modeled $1,2	$1,222 $2,378 6.1yr
s7	The free-change and home-storage cases below ret	$3,282 $274 365days
s7	The integrated simulation saves about $3,600/yr 	$3,600 $1,222 $2,378
s7	The rate-escalation sensitivity keeps TOU window	0.54kWh
s7	These results depend on the model and input rang	99.94% 10yr $8,853 4% $5,494 7%
s7	Together these charges equal 21.1% / 59.4% / 71.	21.1% 59.4% 71.6%
s7	−$0.81	$0.81
s7	−$1,397.83	$1,397.83
s7	−$1,603.23	$1,603.23
s7	−$223.02	$223.02
s7	−$500.48	$500.48
s7	−$522.93	$522.93
s7	−$6.97	$6.97
s8	Added production differs from existing exports. 	61¢ 87¢
s8	At June 1, 2026 rates, the model values this hom	$2,106.33 $2,458.39
s8	Both export-value endpoints use the hour-of-day 	7.6¢ 10.4¢ 10.6¢
s8	Defer rooftop expansion pending connection, sett	60% $2,106 $2,458
s8	Expansion may become useful if overnight demand 	60kWh 100kWh 10¢
s8	For larger additions, SC 9(b) offers separate in	4.7¢
s8	Keep healthy panels and microinverters unless fa	$2,106 $2,458
s8	More panels: Defer purchase pending connection, 	63%
s8	One more kW of panels earns about $481/yr modele	$481 1,638kWh 16%
s8	Remaining headroom under the tariff's expansion 	1kW
s8	Repowering has no demonstrated economic case her	1,642kWh
s8	Screen conventional rooftop additions against th	1kW 10% 1kW
s8	Since the 2026 TOU change, a midday exported kWh	7.6¢ 10.6¢
s8	The archived microinverter sample shows no susta	9.45kW
s8	The existing array exports 60% of its production	60%
s8	The model prices exports hour by hour. An export	22.9¢ 25.7¢
s8	The range reflects when this array exports: 64.6	64.6% 29.5% 46¢ 50¢ 5.9% 56¢ 85¢
s8	This home's original interconnected capacity is 	1kW
s8	Those exports total 9,964 kWh/yr. Most of those 	9,964kWh 63%
s9	563 EV charging sessions detected; a quiet-night	9,023kWh $3,155
s9	An archived Wall Connector record provides a sho	20days 94.6% 7%
s9	An archived record compares 708.9 kWh from the w	708.9kWh 706.1kWh 99.6% 2.4kWh
s9	Both figures are compliance scenarios. The model	2,618.4kWh 16.5hours 1,433.6kWh 12hours 33.6kWh 24hours 50.9kWh
s9	Collected production and weather history needs a	0.15%
s9	Driving those miles at the US on-road fleet aver	$4.65 $6,756 $3,191 $1,742 $4,429
s9	EV detection finds 1,253 kWh across 50 sessions 	1,253kWh
s9	EV-TOU-5 wins this separate on-peak-only, interv	$1.16 $6,757 $3,202
s9	Low-import days measured selection : 11 days wit	11days 19.5kWh 63.5kWh
s9	No aligned 2024 hourly shape is available to che	470kWh 26kWh 30kWh 480kWh
s9	Representative-year caveat measured : Jan–Jun wh	10.8% 12,534kWh
s9	Supercharging shift estimated : 1,300 kWh/yr sup	1,300kWh $0.45 12.5¢ 32.5¢ $423
s9	Tesla Charge Stats covers August 2025 to July 20	12,828kWh 13,806kWh
s9	The 80% figure is one seeded draw; it is not an 	80% 2,116.0kWh 25% 777.9kWh
s9	The app records 612 home sessions in its own win	5.8% 14,298kWh 1,300kWh 9%
s9	The available inputs do not separate weather, so	11.8% 5.2%
s9	The detector finds 563 charging sessions and 13,	13,806kWh 81% 11,188kWh 911kWh 1,708kWh 312kWh
s9	The full case takes 911.0 kWh from on-peak, 312.	911.0kWh 312.1kWh 1,395.4kWh 34.8% 11.9% 53.3% 2,618.4kWh 2,453.4kWh 165.0kWh
s9	The gasoline comparison uses about 34,000 miles 	$3,566 $2,981 13,806kWh $585 1,300kWh $0.45
s9	The household uses two EVs and no internal-combu	99% 81%
s9	The model moves that energy into actual super-of	$1,222 $1,010 80%
s9	The model uses saved SAM load and derived produc	32days 29days 491kWh 5kWh
s9	The reproducible refit gives three estimates: OL	1.76% 1.33% 1.48% 1.3% 1.8%
s9	The true panel degradation rate is not determine	4.501kWh 1.3% 1.8%
s9	Those fitted production levels belong to billing	5kWh
s9	Two modeled load shapes assign most of the print	1,438kWh 32days 1,934kWh 29days 346kWh 987kWh 496kWh
s9	Weekend timing offers modeled savings modeled : 	1,532kWh $415 $829
s9	data/weather_results.json records archived daily	1,740kWh
"""


# Wording that credits a named tool, vendor or model for producing or
# reviewing the analysis. The page carries one neutral provenance statement
# and names none of these anywhere.
_TOOL_CREDIT_321 = re.compile(r"codex|claude|gpt-|fable|cowork|astra|anthropic|openai", re.I)


def case_issue_321_limits_and_figures_match_their_artifacts():
    expectations = _issue_321_expectations() + _round_3_expectations_321()
    missing = [(what, text) for what, text in expectations if text not in HTML]
    assert not missing, (
        "the report does not carry these artifact-derived statements:\n"
        + "\n".join(f"  {what}: {text!r}" for what, text in missing))
    for what, failures in (("site limit", _site_limit_failures(HTML)),
                           ("free-change limit", _free_change_limit_failures(HTML)),
                           ("final-step payback", _final_step_failures(HTML)),
                           ("limit table", _limit_table_failures(HTML)),
                           ("limit inventory",
                            _limit_inventory_failures(_limit_blocks_321(HTML)))):
        assert not failures, f"{what}: {failures}"
    # Retired wording must not return.
    for old in ("within 1% on every overlapping plan", "reconciles exactly",
                "the measured PVOutput–Enphase production spread",
                "Escalation and dispatch policy drive the result",
                "Annual bill change (negative = lower)",
                "at the full rate, with NBC charged on every imported kWh",
                "Both favor EV-TOU-5", "final-step payback remains its standalone",
                "This is the free change behind the", "the install quote",
                "Projected bill", "projected bill", "package bills", "/mo)</b>, vs", "daytime off-peak", "off-peak daytime",
                "Most of the saving therefore", "Over half the money", "More than half the modeled",
                "same-day or next-day", "EV spillover", "EV-spillover", "EV-charging spillover",
                "moves it before 6am", "explain this remaining difference",
                "The rate basis explains that difference", "It reverses below",
                "order holds at the illustrated", "the water heater goes first only above",
                "goes first", "Original analysis", "This revision", "generated with",
                "reviewed with", "charging on 335 of 365 days", "fits under", "forfeits",
                "Even the shortest payback", "supports that installation order",
                "The record supports", "Charging spills past 6am", "It reflects TOU window shape",
                "does not change NEM 2.0 grandfathering", "which this checkout lacks",
                "does not automatically remove", "modeled bill savings", "modeled bill already",
                "treated as EV charging in this model"):
        assert old not in HTML, f"wording the artifacts do not support is in the report: {old!r}"
    credit = _TOOL_CREDIT_321.search(HTML)
    assert credit is None, (
        "the report names a tool, vendor or model; its provenance statement is neutral and "
        f"no other passage may credit one: {HTML[max(0, credit.start() - 60):credit.end() + 40]!r}")
    assert HTML.count("How this report was produced:") == 1, "the provenance note must appear once"
    rows = len(_limit_rows_321())
    inventory = sum(_limit_inventory_321().values())
    return (f"{len(expectations)} artifact-derived statements are present; all {rows} rows of "
            f"the limit table hold; the page's {inventory} scanned limit sentences (for "
            f"{len(_LIMIT_PHRASES_321)} limit phrases) equal the committed inventory; every site of the post-change payback carries the site "
            "limit, every site of the free-change saving carries its scenario limit, each "
            "final-step payback is the sequenced figure of its own price basis, and the page "
            "names no tool or model")


def case_issue_321_limit_guards_fail_when_one_site_loses_its_limit():
    """Each guard, on a copy of the page with the limit removed from one site
    only. Every other copy of the sentence stays, so a guard that counted
    copies, or looked anywhere on the page, would still pass."""
    checked = []
    # Every row of the limit table: remove that row's limit from that row's
    # block, and require that row's name back.
    rows = _limit_rows_321()
    for name, locate, limit in rows:
        span = locate(HTML)
        assert span is not None, f"limit table row {name!r} does not find its site"
        mutant = _without_first(HTML, limit, span)
        assert mutant.count(limit) == HTML.count(limit) - 1
        failures = _limit_table_failures(mutant)
        assert name in failures or f"{name} (site not found)" in failures, (
            f"the limit table passed with {limit!r} removed from {name}: {failures}")
        checked.append(f"table/{name}")
    sites, _post = _payback_site_spans_321(HTML)
    for name, spans in sites.items():
        mutant = _without_first(HTML, _SITE_LIMIT_321, spans[1])
        assert mutant.count(_SITE_LIMIT_321) == HTML.count(_SITE_LIMIT_321) - 1
        failures = _site_limit_failures(mutant)
        assert name in failures, (
            f"the site-limit guard passed with the limit removed from the {name}: {failures}")
        checked.append(f"site limit/{name}")
    sites, saved = _free_change_site_spans_321(HTML)
    for name, spans in sites.items():
        failures = _free_change_limit_failures(_without_first(HTML, _FREE_LIMIT_321, spans[1]))
        assert name in failures, (
            f"the free-change guard passed with the limit removed from the {name}: {failures}")
        checked.append(f"free-change limit/{name}")
    monday = _span_321(HTML, r'<h2 id="s15">.*?<h3>1 · [^<]*</h3>\s*(<ul>.*?</ul>)', 1)
    failures = _free_change_limit_failures(_without_first(HTML, _FREE_LIMIT_321, monday))
    assert "Monday appendix" in failures, failures
    claimed = HTML.replace("The setting is free and reversible.",
                           f"This is the free change behind the {saved}.", 1)
    assert claimed != HTML
    assert any("schedule item claims" in f for f in _free_change_limit_failures(claimed))
    checked += ["free-change limit/Monday appendix", "Monday schedule claim"]
    # THE INVENTORY: every scanned limit sentence, removed from its own block
    # in a copy of the page, must come back as a missing limit that names it.
    # Where the sentence stands in the page source as plain text, the copy is
    # the page source with that text cut out; where inline markup runs through
    # it, the copy is the page's block list with the sentence cut out.
    blocks = _limit_blocks_321(HTML)
    assert not _limit_inventory_failures(blocks)
    in_source = in_blocks = 0
    for (opening, sentence), count in _limit_inventory_321().items():
        raw = htmlmod.escape(sentence, quote=False)
        at = -1
        for form in (raw, raw.replace("'", "&#x27;")):
            # Only where the text stands once in the source, so the cut is in
            # this row's own block and nowhere else.
            if count == 1 and HTML.count(form) == 1:
                at = HTML.find(form)
                mutant_blocks = _limit_blocks_321(HTML[:at] + HTML[at + len(form):])
                in_source += 1
                break
        if at == -1:
            index = next(i for i, block in enumerate(blocks)
                         if block[:_LIMIT_BLOCK_OPENING_CHARS_321] == opening
                         and sentence in block)
            mutant_blocks = list(blocks)
            mutant_blocks[index] = blocks[index].replace(sentence, "", 1)
            in_blocks += 1
        failures = _limit_inventory_failures(mutant_blocks)
        assert any(f.startswith(f"missing limit: {sentence!r}") for f in failures), (
            f"the limit inventory passed with {sentence!r} removed: {failures[:3]}")
    checked.append(f"inventory ({in_source} cut from the page source, {in_blocks} from a block)")
    # THE REVIEW'S PROBE (issue #324): a limit with none of the listed phrases.
    stop = "The simulation stops at 14 days."
    assert HTML.count(stop) == 1 and not any(
        phrase in stop.lower() for phrase in _LIMIT_PHRASES_321), stop
    assert any(f.startswith(f"missing limit: {stop!r}") for f in _limit_inventory_failures(
        _limit_blocks_321(HTML.replace(stop, "")))), (
        f"the limit inventory passed with {stop!r} removed")
    for added in ("The model never checks the charger.", "Only weekdays are simulated.",
                  "The run is capped at one year."):
        blocks_added = _limit_blocks_321(HTML.replace("</body>", f"<p>{added}</p></body>"))
        assert any(f.startswith(f"unlisted limit: {added!r}")
                   for f in _limit_inventory_failures(blocks_added)), (
            f"an unlisted limit sentence passed: {added!r}")
    checked.append("limits outside the phrase list")
    # A new limit sentence nobody listed fails too.
    added = _limit_blocks_321(HTML.replace("</body>", "<p>This new figure is assumed.</p></body>"))
    assert any(f.startswith("unlisted limit: 'This new figure is assumed.'")
               for f in _limit_inventory_failures(added)), "an unlisted limit sentence passed"
    checked.append("unlisted limit")
    # Sequence pins: each basis's lead and each sequence sentence removed, a
    # standalone figure printed as a final-step payback, and one sequence's
    # final-step figure moved into another sequence's sentence.
    endgame = _data("all_electric_endgame.json")
    if endgame.get("applicable") is not False:
        finals = {}
        for label, block in (("published", endgame["sequencing_and_paybacks"]),
                             ("matched", endgame["matched_june2026_basis"])):
            for key, record in block["sequenced_step_paybacks"]["by_order"].items():
                finals[(label, key)] = record["final_step"]
        figures = {f[k] for f in finals.values()
                   for k in ("standalone_payback_years", "payback_years")}
        assert len(figures) == 8, f"the eight paybacks must differ for these mutations: {figures}"
        for label, key, sentence in _sequence_expectations_321(endgame):
            assert HTML.count(sentence) == 1, sentence
            assert any(f.startswith(f"{label}/{key}: missing")
                       for f in _final_step_failures(HTML.replace(sentence, ""))), (label, key)
            checked.append(f"sequence sentence removed/{label}/{key}")
        keys = list(finals)
        for i, (label, key) in enumerate(keys):
            final = finals[(label, key)]
            own = f"for a final-step payback of {final['payback_years']} years;"
            assert HTML.count(own) == 1, own
            other = finals[keys[(i + 1) % len(keys)]]
            for new in (f"for a final-step payback of {final['standalone_payback_years']} years;",
                        f"for a final-step payback of {other['payback_years']} years;"):
                failures = _final_step_failures(HTML.replace(own, new))
                assert any(f.startswith(f"{label}/{key}: missing") for f in failures), (
                    f"the final-step guard passed with {own!r} changed to {new!r}")
                checked.append(f"final-step figure swapped/{label}/{key}")
    # A named tool in the provenance note fails the credit check.
    assert _TOOL_CREDIT_321.search(HTML.replace(
        "were produced with AI assistance", "were produced with Codex assistance")) is not None
    checked.append("tool credit")
    return (f"{len(checked)} single-site mutation groups each fail their own guard, including "
            f"all {len(rows)} rows of the limit table and all "
            f"{sum(_limit_inventory_321().values())} rows of the scanned limit inventory")


CASES.append(case_issue_321_limits_and_figures_match_their_artifacts)
CASES.append(case_issue_321_limit_guards_fail_when_one_site_loses_its_limit)


# ---------------------------------------------------------------------------
# Every figure in page prose is accounted for (issue #321).
#
# The rule: a dollar, cent, kWh/MWh, percent or year figure in the page's
# prose has a source that a machine can name. Two hand-typed figures drifted
# from their artifacts with every pin in this file green, because the pins
# are a hand list and nobody had listed those sentences. This check takes
# its inventory from a SCAN of the page instead: every figure the scan finds
# must be accounted for, in this order:
#
#   pin       _FIGURE_PINS_321 computes the expected figure from artifacts
#             for that section, and the page must print exactly that;
#   token     a report_tokens token renders the same figure;
#   block     a report_blocks data builder renders the same figure;
#   artifact  an artifact the figure's own section cites (or one named for
#             that section in _FIGURE_SECTION_SOURCES_321, with a reason)
#             carries a number that rounds to the figure as printed;
#   repeat    in a summary section, the same figure is accounted for in a
#             detail section;
#   allowed   _FIGURE_ALLOW_321 names the figure for that section and says
#             why no artifact carries it.
#
# What each class proves. A pin proves the figure. Token, block, artifact and
# repeat prove that the value exists where the section says it comes from;
# they do not prove that the sentence quotes the right key. A figure with no
# such value anywhere it could come from fails, which is the drift this check
# exists for. An entry in the pin or allow tables that the scan no longer
# finds, or that another class already covers, fails too, so the tables
# cannot outlive the sentences they describe.
#
# The units scanned: dollars, cents, percent, kWh/MWh, kW, therms, kg, years,
# hours and days (the last five since issue #324).
#
# Out of scope, by construction: figures in scripts and chart data (token and
# chart checks own those), watts, amps, volts and bare numbers.
# ---------------------------------------------------------------------------
_FIGURE_UNIT_321 = (r"(?:%|¢| ?(?:kWh|MWh|kW|therms?|kg)\b"
                    r"|[ -]?(?:yr|years?|hours?|days?)\b)")
_FIGURE_UNIT_NAMES_321 = {"year": "yr", "years": "yr", "therm": "therms", "hour": "hours",
                          "day": "days"}
_FIGURE_NUM_321 = r"\d[\d,]*(?:\.\d+)?"
_FIGURE_RANGE_321 = r"(?:[–-]|\s+to\s+[+−-]?)"
# Two shapes are a number beside a unit word and not a quantity in that unit:
# a calendar year before "year(s)" ("October 2025 year-to-date", "Pre-2026
# years") and the minutes of a clock time before "hour(s)" ("the 02:00 hour").
_FIGURE_CALENDAR_YEAR_321 = r"(?!(?:19|20)\d\d[ -]?years?\b)"
_FIGURE_CLOCK_TIME_321 = r"(?<!\d:)"
_FIGURE_RX_321 = re.compile(
    rf"(?<![\w.,$])(?:\$(?P<usd>{_FIGURE_NUM_321})(?:[–-](?P<usd2>{_FIGURE_NUM_321})(?![\d%¢]))?"
    rf"|{_FIGURE_CLOCK_TIME_321}{_FIGURE_CALENDAR_YEAR_321}"
    rf"(?P<num>{_FIGURE_NUM_321})(?:{_FIGURE_RANGE_321}(?:{_FIGURE_NUM_321}))?"
    rf"(?P<unit>{_FIGURE_UNIT_321}))")
_FIGURE_SUMMARY_SECTIONS_321 = ("pre", "s0", "s15", "s14")


def _figures_in_321(text):
    """The figures in one block of text, each normalised to "$1,234.56",
    "12.5¢", "78%", "874kWh", "6.6MWh", "6.1yr", "1.2kW", "342.6therms",
    "4,930.2kg", "14days" or "4hours". Both ends of a range that
    shares one unit ("5.0–6.6 yr", "1.68 to 21.00%", "$68–348") are figures."""
    found = []
    for m in _FIGURE_RX_321.finditer(text):
        if m.group("usd"):
            found.append("$" + m.group("usd").rstrip(","))
            if m.group("usd2"):
                found.append("$" + m.group("usd2").rstrip(","))
            continue
        unit = m.group("unit").strip(" -")
        unit = _FIGURE_UNIT_NAMES_321.get(unit, unit)
        numbers = re.findall(_FIGURE_NUM_321, m.group(0))
        for number in numbers:
            found.append(number.rstrip(",") + unit)
    return found


def _figure_text_321(fragment):
    """Tags to spaces (so adjacent table cells do not run together), entities
    decoded, whitespace collapsed."""
    return re.sub(r"\s+", " ", htmlmod.unescape(re.sub(r"<[^>]+>", " ", fragment))).strip()


def _page_figures_321(html):
    """[(section id, figure, block opening)] for every figure in page prose."""
    body = _NOT_TEXT_321.sub(" ", html[html.index("<body"):])
    found = []
    for part in re.split(r'(?=<h2 id=")', body):
        head = re.match(r'<h2 id="([^"]+)"', part)
        section = head.group(1) if head else "pre"
        for chunk in _BLOCK_BREAK_321.split(part):
            text = _figure_text_321(chunk)
            for figure in _figures_in_321(text):
                found.append((section, figure, text[:_LIMIT_BLOCK_OPENING_CHARS_321]))
    return found


def _section_citations_321(html):
    """{section id: {artifact file names its own text cites}}."""
    body = _NOT_TEXT_321.sub(" ", html[html.index("<body"):])
    cited = {}
    for part in re.split(r'(?=<h2 id=")', body):
        head = re.match(r'<h2 id="([^"]+)"', part)
        cited[head.group(1) if head else "pre"] = set(
            re.findall(r"data/([\w.-]+\.(?:json|csv))", part))
    return cited


_FIGURE_ARTIFACT_NUMBERS_321 = {}


def _artifact_numbers_321(name):
    """Every number an artifact carries, as sorted absolute values: JSON
    numbers, numbers inside JSON strings, and numeric CSV cells."""
    if name in _FIGURE_ARTIFACT_NUMBERS_321:
        return _FIGURE_ARTIFACT_NUMBERS_321[name]
    path = ROOT / "data" / name
    assert path.is_file(), f"the page cites data/{name}, which is not committed"
    values = []

    def add(value):
        if isinstance(value, bool):
            return
        if isinstance(value, (int, float)) and value == value and abs(value) != float("inf"):
            values.append(abs(float(value)))

    def walk(node):
        if isinstance(node, dict):
            for child in node.values():
                walk(child)
        elif isinstance(node, list):
            for child in node:
                walk(child)
        elif isinstance(node, str):
            for m in re.finditer(r"(?<![\w.])\d[\d,]*(?:\.\d+)?", node):
                add(float(m.group(0).replace(",", "").rstrip(".")))
        else:
            add(node)

    if name.endswith(".json"):
        walk(json.loads(path.read_text()))
    else:
        with open(path, newline="") as fh:
            for row in csv.reader(fh):
                for cell in row:
                    try:
                        add(float(cell))
                    except ValueError:
                        pass
    values.sort()
    _FIGURE_ARTIFACT_NUMBERS_321[name] = values
    return values


def _figure_value_321(figure):
    """(value, half a unit in the last printed place, unit) for a figure."""
    m = re.fullmatch(r"(\$?)([\d,]+(?:\.(\d+))?)(%|¢|kWh|MWh|kW|therms|kg|yr|hours|days)?",
                     figure)
    assert m, f"not a figure: {figure!r}"
    value = float(m.group(2).replace(",", ""))
    return value, 0.5 * 10 ** -len(m.group(3) or ""), m.group(4) or "$"


def _artifact_carries_321(figure, names):
    """The first artifact in `names` with a number that rounds to the figure
    as printed. A percent or a cent figure also matches the same quantity
    stored as a fraction or in dollars; an MWh figure matches kWh."""
    import bisect
    value, half, unit = _figure_value_321(figure)
    places = max(0, round(-__import__("math").log10(2 * half)))
    scales = {"%": (1, 100), "¢": (1, 100), "MWh": (1, 0.001)}.get(unit, (1,))
    for name in sorted(names):
        numbers = _artifact_numbers_321(name)
        for scale in scales:
            lo, hi = (value - half) / scale, (value + half) / scale
            at = bisect.bisect_left(numbers, lo - 1e-9)
            while at < len(numbers) and numbers[at] <= hi + 1e-9:
                # inside the half-unit band, or at its edge and printing as the
                # figure does (7.85 prints as 7.8: the float sits below the tie)
                if (lo <= numbers[at] < hi
                        or f"{numbers[at] * scale:.{places}f}" == f"{value:.{places}f}"):
                    return name
                at += 1
    return None


def _rendered_figures_321():
    """({figure rendered by a token}, {figure rendered by a data block}).

    Needs private/household.yaml, which some tokens read: without it the
    token class cannot be built and the case is skipped, named, never passed."""
    import report_tokens as rt
    import report_blocks as rb
    if not rt.hh.PATH.is_file():
        raise SkipCase("needs private/household.yaml to resolve the household tokens")
    tokens = rt.resolve_all()
    by_token = set()
    for value in tokens.values():
        by_token.update(_figures_in_321(_figure_text_321(str(value))))
    by_block = set()
    for build in rb.DATA_BUILDERS.values():
        rendered = re.sub(r"\{\{(\w+)\}\}", lambda m: str(tokens.get(m.group(1), "")), build())
        by_block.update(_figures_in_321(_figure_text_321(rendered)))
    return by_token, by_block


def _data_321(name):
    return json.loads((ROOT / "data" / name).read_text())


# Artifacts a section draws on without citing them in its own text. Each entry
# says why the section reads that artifact.
_FIGURE_SECTION_SOURCES_321 = {
    "s1": {"report_data.json": "the meter's import and export totals for the window",
           "tou_audit_summary.json": "the audit totals behind the cited tou_audit.csv"},
    "s3": {"cca_bundled_counterfactual.json": "the same-date CCA comparison the section quotes"},
    "s7": {"package_results.json": "the package savings, costs and marginal figures",
           "behavior_rebuild.json": "the free-change scenarios the packages start from",
           "battery_dispatch_policies.json": "the integrated shift-then-battery runs",
           "perfect_foresight_dispatch.json": "the dispatch-policy difference",
           "dsgs_vpp_backtest.json": "the program-revenue range"},
    "s8": {"marginal_capacity_value.json": "the per-added-kW production and value",
           "nem3_grandfathering.json": "the NEM 2.0 status value range"},
    "s12": {"lifetime_payback.json": "the current blended value per kWh"},
    "s13": {"uncertainty_results.json": "the Monte Carlo's installed-price range",
            "extra_results.json": "the archived true-up ledger and price map"},
}


def _rates_321():
    import rates
    return rates


def _cents_321(value, places=1):
    return f"{value * 100:.{places}f}¢"


def _flow_share_321(key, period):
    split = _data_321("report_data.json")["period_split"]
    return 100 * sum(c[key] for c in split if c["p"] == period) / sum(c[key] for c in split)


def _onpeak_cut_321(config):
    dp = _data_321("battery_dispatch_policies.json")
    before = dp["inputs"]["onpeak_import_kwh"]
    return f"{round((before - dp[config]['onpeak_after_published']) / before * 100)}%"


def _production_kwh_321():
    import report_tokens as rt
    return int(rt.resolve_token("ANNUAL_PRODUCTION_KWH").replace(",", ""))


def _vintage_share_321(key):
    rp = _data_321("reprice_by_vintage.json")
    gap = rp["native_window_total"] - rp["actual_total_sum"]
    return abs(rp[key]) / gap * 100


def _months_321(key, months):
    monthly = _data_321("report_data.json")["monthly"]
    return sum(v for label, v in zip(monthly["labels"], monthly[key]) if label in months)


def _cca_period_deltas_321():
    """Provider delta per priced billing period in the same-date CCA comparison."""
    detail = _data_321("cca_bundled_counterfactual.json")[
        "direction_a_cca_repriced_at_bundled"]["priced_detail"]
    periods = {}
    for cell in detail:
        key = (cell["statement_date"], cell["period"])
        periods[key] = periods.get(key, 0.0) + cell["provider_delta_usd"]
    return [round(v, 2) for v in periods.values()]


_NOV_TO_MAR_321 = ("2025-11", "2025-12", "2026-01", "2026-02", "2026-03")


def _spread_post_break_321(season):
    return _data_321("tou_spread.json")["delivery_spread"][season]["post_break"]


def _resilience_range_321():
    """(lowest outage cost, highest outage cost, highest resilience value) as
    printed, from the exposure and outage-cost ranges that
    research/extended-research-notes.md records. The lowest resilience value
    is the lowest exposure at the lowest cost; the page states it as the
    product, and the case below checks both products against the page."""
    note = (ROOT / "research" / "extended-research-notes.md").read_text()
    hours = re.search(r"~(\d+(?:\.\d+)?)–(\d+(?:\.\d+)?) outage-hours/yr", note)
    cost = re.search(r"\(\$(\d+)–(\d+)/h\)", note)
    assert hours and cost, "the research note no longer states the exposure and outage-cost ranges"
    h_lo, h_hi = (float(v) for v in hours.groups())
    c_lo, c_hi = (float(v) for v in cost.groups())
    assert f"<b>{h_lo:g}–{h_hi:g} outage-hours/yr</b>" in HTML, "the page's exposure range"
    assert f"${c_lo:g}–{c_hi:g}/h" in HTML, "the page's outage-cost range"
    assert (f"<b>${h_lo * c_lo:g}–{h_hi * c_hi:g}/yr</b>: {h_lo:g} hour at ${c_lo:g} to "
            f"{h_hi:g} hours at ${c_hi:g}.") in HTML, (
        "the page's resilience-value range is not the product of its two stated input ranges")
    assert h_lo * c_lo == c_lo, "the range's lower end and the cost's lower end share one pin"
    return f"${c_lo:g}", f"${c_hi:g}", f"${h_hi * c_hi:g}"


# (section, figure) -> (what it is, expected figure computed from artifacts).
_FIGURE_PINS_321 = {
    # §5 and the Monday appendix: on-peak imports with a battery
    ("s5", "874kWh"): ("on-peak imports with one battery", lambda: (
        f"{_data_321('battery_dispatch_policies.json')['pw3']['onpeak_after_published']:,}kWh")),
    ("s5", "330kWh"): ("on-peak imports with the expansion", lambda: (
        f"{_data_321('battery_dispatch_policies.json')['pw3x']['onpeak_after_published']:,}kWh")),
    ("s5", "78%"): ("the on-peak import cut with one battery", lambda: _onpeak_cut_321("pw3")),
    ("s5", "92%"): ("the on-peak import cut with the expansion", lambda: _onpeak_cut_321("pw3x")),
    ("s15", "874kWh"): ("on-peak imports with one battery", lambda: (
        f"{_data_321('battery_dispatch_policies.json')['pw3']['onpeak_after_published']:,}kWh")),
    # §9: the weekend shift
    ("s9", "$415"): ("the half-shift weekend saving", lambda: (
        f"${_data_321('extended_results.json')['weekend_sop']['value_if_half_shifts_yr']:,}")),
    ("s9", "$829"): ("the full-shift weekend saving", lambda: (
        f"${_data_321('extended_results.json')['weekend_sop']['value_if_all_shifts_yr']:,}")),
    ("s9", "1,532kWh"): ("weekend house load outside super-off-peak", lambda: (
        f"{_data_321('extended_results.json')['weekend_sop']['weekend_house_kwh_outside_sop']:,}kWh")),
    ("s9", "1,740kWh"): ("the archived cooling estimate, to the nearest 10 kWh", lambda: (
        f"{round(_data_321('weather_results.json')['annual_cooling_kwh'], -1):,}kWh")),
    ("s9", "480kWh"): ("the mean of the two cases' consumption terms, to the nearest 10 kWh",
                       lambda: (lambda g: f"{round((g['decomposition']['consumption_term_kwh'] + g['decomposition_identifiability_robustness_check']['consumption_term_kwh_this_scenario']) / 2, -1):.0f}kWh")(
                           _data_321("gross_import_decomposition.json"))),
    # shares of the measured flows (report_data.json period_split)
    ("s3", "64%"): ("super-off-peak share of imports", lambda: f"{_flow_share_321('imp', 'sop'):.0f}%"),
    ("s5", "64%"): ("super-off-peak share of imports", lambda: f"{_flow_share_321('imp', 'sop'):.0f}%"),
    # §8's export split is the hour-of-day profiles split by rates.period(),
    # the derivation case_s8_export_period_split_matches_the_profiles owns
    ("s8", "64.6%"): ("super-off-peak share of exports",
                      lambda: f"{_export_period_shares()[0]['sop'] * 100:.1f}%"),
    ("s8", "29.5%"): ("off-peak share of exports",
                      lambda: f"{_export_period_shares()[0]['off'] * 100:.1f}%"),
    ("s8", "5.9%"): ("on-peak share of exports",
                     lambda: f"{_export_period_shares()[0]['on'] * 100:.1f}%"),
    # rates.py, the canonical rate module
    ("s3", "2.1¢"): ("the non-bypassable charge", lambda: _cents_321(_rates_321().NBC)),
    ("s0", "10.4¢"): ("the summer super-off-peak netted rate",
                      lambda: _cents_321(_rates_321().energy("S", "sop"))),
    ("s5", "10.4¢"): ("the summer super-off-peak netted rate",
                      lambda: _cents_321(_rates_321().energy("S", "sop"))),
    ("s15", "10.4¢"): ("the summer super-off-peak netted rate",
                       lambda: _cents_321(_rates_321().energy("S", "sop"))),
    ("s8", "10.4¢"): ("the summer super-off-peak netted rate",
                      lambda: _cents_321(_rates_321().energy("S", "sop"))),
    ("s8", "10.6¢"): ("the winter super-off-peak netted rate",
                      lambda: _cents_321(_rates_321().energy("W", "sop"))),
    ("s8", "46¢"): ("the lowest off-peak export value (summer credit)",
                    lambda: _cents_321(_rates_321().credit("S", "off"), 0)),
    ("s8", "50¢"): ("the highest off-peak export value (winter netted rate)",
                    lambda: _cents_321(_rates_321().energy("W", "off"), 0)),
    ("s8", "56¢"): ("the lowest on-peak export value (winter credit)",
                    lambda: _cents_321(_rates_321().credit("W", "on"), 0)),
    ("s8", "85¢"): ("the highest on-peak export value (summer netted rate)",
                    lambda: _cents_321(_rates_321().energy("S", "on"), 0)),
    ("s6", "10.6¢"): ("the forgone export value per stored solar kWh", lambda: _cents_321(
        _data_321("battery_dispatch_policies.json")["stored_kwh_cost"]["solar_surplus"][
            "cost_per_kwh_ac_input"])),
    ("s6", "46.2¢"): ("the lowest off-peak export value (summer credit)",
                      lambda: _cents_321(_rates_321().credit("S", "off"))),
    ("s6", "49.8¢"): ("the highest off-peak export value (winter netted rate)",
                      lambda: _cents_321(_rates_321().energy("W", "off"))),
    ("s6", "51.3¢"): ("the lowest off-peak export value after round-trip loss",
                      lambda: _cents_321(_rates_321().credit("S", "off") / _data_321(
                          "battery_dispatch_policies.json")["stored_kwh_cost"]["config"][
                              "round_trip"])),
    ("s6", "55.3¢"): ("the highest off-peak export value after round-trip loss",
                      lambda: _cents_321(_rates_321().energy("W", "off") / _data_321(
                          "battery_dispatch_policies.json")["stored_kwh_cost"]["config"][
                              "round_trip"])),
    ("s6", "51.1¢"): ("the summer off-peak all-in import rate",
                      lambda: _cents_321(_rates_321().allin("S", "off"))),
    ("s6", "51.9¢"): ("the winter off-peak all-in import rate",
                      lambda: _cents_321(_rates_321().allin("W", "off"))),
    # §6: dispatch comparisons
    ("s6", "48.4%"): ("the day-ahead shortfall as a share of its own saving", lambda: (
        lambda ps: f"{ps['remaining_gap_day_ahead_to_perfect_usd'] / ps['day_ahead_save_usd'] * 100:.1f}%")(
            _data_321("perfect_foresight_dispatch.json")["purchasing_statement"])),
    ("s6", "96.9%"): ("the published policy's share of the optimum", lambda: (
        lambda ps: f"{ps['published_save_usd'] / ps['perfect_foresight_save_usd'] * 100:.1f}%")(
            _data_321("perfect_foresight_dispatch.json")["purchasing_statement"])),
    ("s6", "$18.43"): ("the opportunity-cost change with pre-staging", lambda: (
        lambda d: f"${d['prestaged_sensitivity']['opportunity_cost_usd'] - d['revenue']['reserve_20pct']['opportunity_cost_usd']:.2f}")(
            _data_321("dsgs_vpp_backtest.json"))),
    # §6: the resilience-value range is the product of the two stated input
    # ranges, read from the research note that records them
    ("s6", "$25"): ("the outage cost's lower end, and the range's lower end at the exposure's "
                    "lower end", lambda: _resilience_range_321()[0]),
    ("s6", "$100"): ("the outage cost's upper end", lambda: _resilience_range_321()[1]),
    ("s6", "$250"): ("the range's upper end: the exposure's upper end at the outage cost's "
                     "upper end", lambda: _resilience_range_321()[2]),
    # packages
    ("s7", "$5,900"): ("the expansion's added cost", lambda: (
        lambda pk: f"${pk['HIGH']['cost'] - pk['MID']['cost']:,}")(
            _data_321("package_results.json")["packages"])),
    ("s7", "27yr"): ("the expansion's marginal payback", lambda: (
        lambda pk: f"{(pk['HIGH']['cost'] - pk['MID']['cost']) / pk['HIGH']['marginal_vs_mid_yr']:.0f}yr")(
            _data_321("package_results.json")["packages"])),
    ("s0", "27yr"): ("the expansion's marginal payback", lambda: (
        lambda pk: f"{(pk['HIGH']['cost'] - pk['MID']['cost']) / pk['HIGH']['marginal_vs_mid_yr']:.0f}yr")(
            _data_321("package_results.json")["packages"])),
    # §1 and §2: the energy balance
    ("s1", "29,914kWh"): ("imports plus production minus exports", lambda: (
        lambda t: f"{t['imp'] + _production_kwh_321() - t['exp']:,}kWh")(
            _data_321("report_data.json")["totals"])),
    ("s2", "29,914kWh"): ("imports plus production minus exports", lambda: (
        lambda t: f"{t['imp'] + _production_kwh_321() - t['exp']:,}kWh")(
            _data_321("report_data.json")["totals"])),
    ("s1", "13,800kWh"): ("detected EV charging, to the nearest 100 kWh", lambda: (
        f"{round(_data_321('behavior_rebuild.json')['detection']['ev_kwh_total'], -2):,.0f}kWh")),
    ("s2", "6.5MWh"): ("production less exports", lambda: (
        f"{(_production_kwh_321() - _data_321('report_data.json')['totals']['exp']) / 1000:.1f}MWh")),
    ("s2", "10.0MWh"): ("exports", lambda: (
        f"{_data_321('report_data.json')['totals']['exp'] / 1000:.1f}MWh")),
    # §3 and §4: plan comparison
    ("s3", "$300"): ("the bundled-generation difference, to the nearest $100", lambda: (
        lambda rt: f"${round(int(rt.resolve_token('BEST_PLAN_ANNUAL_CCA').strip('$').replace(',', '')) - int(rt.resolve_token('BEST_PLAN_ANNUAL_BUNDLED').strip('$').replace(',', '')), -2):,}")(
            __import__("report_tokens"))),
    ("s4", "$2,884"): ("EV-TOU-5's lead over TOU-ELEC with the battery", lambda: (
        lambda pl: f"${pl['TOU-ELEC']['with_battery'] - pl['EV-TOU-5']['with_battery']:,}")(
            _data_321("battery_plan_matrix.json")["plans"])),
    ("s4", "4.5%"): ("the rate-date share of the model gap",
                     lambda: f"{_vintage_share_321('total_vintage_effect'):.1f}%"),
    ("s4", "17%"): ("the billed-versus-modeled generation difference, with its delivery and "
                    "PCIA netting term, as a share of the model gap; a measured difference "
                    "whose cause the artifact does not isolate",
                    lambda: f"{_vintage_share_321('generation_tou_window_effect'):.0f}%"),
    ("s4", "3%"): ("the pricing-window share of the model gap",
                   lambda: f"{_vintage_share_321('window_effect'):.0f}%"),
    # §10: each term of the model-to-bill difference as a share of it
    ("s10", "3.3%"): ("the pricing-window share of the model gap",
                      lambda: f"{_vintage_share_321('window_effect'):.1f}%"),
    ("s10", "16.9%"): ("the billed-versus-modeled generation difference, with its delivery "
                       "and PCIA netting term, as a share of the model gap",
                       lambda: f"{_vintage_share_321('generation_tou_window_effect'):.1f}%"),
    ("s10", "0.8%"): ("the Clean Impact Plus adder as a share of the model gap",
                      lambda: f"{_vintage_share_321('cip_adder_usd'):.1f}%"),
    ("s10", "0.2%"): ("the state surcharge tax as a share of the model gap",
                      lambda: f"{_vintage_share_321('state_surcharge_tax_usd'):.1f}%"),
    ("s10", "1.6%"): ("the fixed-charge vintage share of the model gap",
                      lambda: f"{_vintage_share_321('fixed_charge_vintage_effect'):.1f}%"),
    ("s10", "2.9%"): ("the delivery-rate vintage share of the model gap",
                      lambda: f"{_vintage_share_321('delivery_vintage_effect'):.1f}%"),
    ("s10", "76.3%"): ("the undetermined remainder as a share of the model gap",
                       lambda: f"{_vintage_share_321('residual_total'):.1f}%"),
    # §10
    ("s10", "$1,619.16"): ("the modeled total less the billed total", lambda: (
        lambda rp: f"${rp['native_window_total'] - rp['actual_total_sum']:,.2f}")(
            _data_321("reprice_by_vintage.json"))),
    ("s10", "$4,204"): ("the rounded electric and gas totals added", lambda: (
        f"${round(_data_321('reprice_by_vintage.json')['actual_total_sum']) + round(_data_321('all_electric_endgame.json')['reconciliation']['printed_charges_less_modeled_joint_saving']['printed_charges_usd']):,}")),
    ("s10", "$2.70"): ("printed gas charges per statement therm", lambda: (
        lambda e: f"${e['reconciliation']['printed_charges_less_modeled_joint_saving']['printed_charges_usd'] / e['gas_end_use_enumeration']['independent_bill_cross_check']['trailing_12_statement_therms']:.2f}")(
            _data_321("all_electric_endgame.json"))),
    ("s10", "$8.15"): ("the adopted monthly fixed charge less the $16 fee it replaces", lambda: (
        f"${_data_321('extended_results.json')['ab205']['bsc_adopted_monthly'] - 16:.2f}")),
    ("s10", "8,708kWh"): ("November to March imports",
                          lambda: f"{_months_321('imp', _NOV_TO_MAR_321):,.0f}kWh"),
    ("s10", "3,645kWh"): ("November to March exports",
                          lambda: f"{_months_321('exp', _NOV_TO_MAR_321):,.0f}kWh"),
    ("s10", "$288.00"): ("the water-heater gas saving less the timed electricity increase", lambda: (
        lambda w: f"${w['floor_savings_annual_usd'] - w['electric_cost_by_scenario']['central_3.88']['super_off_peak']['electric_cost_increase_usd']:.2f}")(
            _data_321("all_electric_endgame.json")["water_heater_conversion"])),
    ("s10", "$68.65"): ("the interval saving's gap to the flat estimate", lambda: (
        f"${abs(_data_321('all_electric_endgame.json')['reconciliation']['water_heater_vs_extended_results_gas_decomposition']['gap_usd']):.2f}")),
    ("s10", "$205"): ("the flat midday-timer water-heater estimate", lambda: (
        f"${_data_321('extended_results.json')['gas_decomposition']['hpwh_saving_yr']:,}")),
    ("s10", "$27.87"): ("the largest per-period CEA advantage", lambda: (
        f"${max(-v for v in _cca_period_deltas_321() if v < 0):.2f}")),
    ("s10", "$1.36"): ("the smallest per-period CEA advantage", lambda: (
        f"${min(-v for v in _cca_period_deltas_321() if v < 0):.2f}")),
    # §11 and §12
    ("s11", "$4,950"): ("the no-solar balance less the baseline, to the nearest $50", lambda: (
        f"${round((_data_321('lifetime_payback.json')['nosolar_bill_usd'] - _data_321('package_results.json')['model_baseline_current_rates']) / 50) * 50:,}")),
    ("s11", "$0.42"): ("the pre-2026 blended value per kWh",
                       lambda: f"${_data_321('lifetime_payback.json')['blended_old_tou']:.2f}"),
    ("s11", "$0.45"): ("the pre-2026 blended value without the March/April window", lambda: (
        f"${_data_321('lifetime_payback.json')['sensitivity_without_march_april_midday']['blended_old_tou']:.2f}")),
    ("s11", "$23"): ("the margin above the gross cost when the data ends", lambda: (
        f"${_data_321('lifetime_payback.json')['crossover']['gross']['margin_usd']:,}")),
    ("s11", "$37,868"): ("cumulative value at the end of the data", lambda: (
        f"${_data_321('lifetime_payback.json')['crossover']['gross']['cumulative_usd']:,}")),
    ("s11", "$40,191"): ("cumulative value without the March/April window", lambda: (
        f"${_data_321('lifetime_payback.json')['sensitivity_without_march_april_midday']['cumulative_usd']:,}")),
    ("s11", "$26,492"): ("the cost net of the 30% credit", lambda: (
        f"${_data_321('lifetime_payback.json')['crossover']['net_itc']['target_usd']:,}")),
    ("s11", "77%"): ("how far through the year the net cost is crossed", lambda: (
        f"{_data_321('lifetime_payback.json')['crossover']['net_itc']['fraction_through_year'] * 100:.0f}%")),
    ("s11", "52%"): ("how far through the year the net cost is crossed without the "
                     "March/April window", lambda: (
        f"{_data_321('lifetime_payback.json')['sensitivity_without_march_april_midday']['crossover']['net_itc']['fraction_through_year'] * 100:.0f}%")),
    ("s12", "$0.315"): ("the blended value the soiling study prices lost kWh at", lambda: (
        "$0.315" if "annual_lost_usd_at_0.315" in json.dumps(_data_321("soiling_results.json"))
        else "a different value")),
    # §13: the post-break summer and winter spread fits
    ("s13", "0.48%"): ("summer's post-break growth rate",
                       lambda: f"{abs(_spread_post_break_321('summer')['escalation_pct_yr']):.2f}%"),
    ("s13", "4.73%"): ("summer's post-break interval, lower end", lambda: (
        f"{abs(_spread_post_break_321('summer')['escalation_ci95_pct_yr'][0]):.2f}%")),
    ("s13", "3.95%"): ("summer's post-break interval, upper end", lambda: (
        f"{abs(_spread_post_break_321('summer')['escalation_ci95_pct_yr'][1]):.2f}%")),
    ("s13", "10.01%"): ("summer's selection-adjusted interval, lower end", lambda: (
        f"{abs(_spread_post_break_321('summer')['escalation_ci95_pct_yr_selection_adjusted'][0]):.2f}%")),
    ("s13", "10.05%"): ("summer's selection-adjusted interval, upper end", lambda: (
        f"{abs(_spread_post_break_321('summer')['escalation_ci95_pct_yr_selection_adjusted'][1]):.2f}%")),
    ("s13", "4.22%"): ("winter's post-break growth rate",
                        lambda: f"{abs(_spread_post_break_321('winter')['escalation_pct_yr']):.2f}%"),
    ("s13", "6.89%"): ("winter's post-break interval, lower end", lambda: (
        f"{abs(_spread_post_break_321('winter')['escalation_ci95_pct_yr'][0]):.2f}%")),
    ("s13", "16.66%"): ("winter's post-break interval, upper end", lambda: (
        f"{abs(_spread_post_break_321('winter')['escalation_ci95_pct_yr'][1]):.2f}%")),
    ("s13", "15.26%"): ("winter's selection-adjusted interval, lower end", lambda: (
        f"{abs(_spread_post_break_321('winter')['escalation_ci95_pct_yr_selection_adjusted'][0]):.2f}%")),
    ("s13", "28.19%"): ("winter's selection-adjusted interval, upper end", lambda: (
        f"{abs(_spread_post_break_321('winter')['escalation_ci95_pct_yr_selection_adjusted'][1]):.2f}%")),
    ("s13", "9.55%"): ("winter's full-window growth rate", lambda: (
        f"{abs(_data_321('tou_spread.json')['delivery_spread']['winter']['escalation_pct_yr']):.2f}%")),
    ("s13", "1.39%"): ("winter's full-window interval, lower end", lambda: (
        f"{abs(_data_321('tou_spread.json')['delivery_spread']['winter']['escalation_ci95_pct_yr'][0]):.2f}%")),
    ("s13", "21.70%"): ("winter's full-window interval, upper end", lambda: (
        f"{abs(_data_321('tou_spread.json')['delivery_spread']['winter']['escalation_ci95_pct_yr'][1]):.2f}%")),
    ("s13", "12.6%"): ("winter's break as a share of the prior level", lambda: (
        f"{_spread_post_break_321('winter')['break_jump_pct_of_prior_level']:.1f}%")),
    ("s13", "21.4%"): ("summer's break as a share of the prior level", lambda: (
        f"{_spread_post_break_321('summer')['break_jump_pct_of_prior_level']:.1f}%")),
}

def _ev_charger_kw_321():
    """The EV charger's power: the destination cap of the free-change scenario."""
    return _data_321("behavior_rebuild.json")["scenario_assumptions"]["a"]["destination_cap"]["kw"]


def _battery_charge_kw_321():
    return _data_321("battery_dispatch_policies.json")["pw3"]["charge_kw"]


def _corpus_days_321():
    with open(ROOT / "data" / "bill_periods_electric.csv", newline="") as fh:
        return sum(int(row["days"]) for row in csv.DictReader(fh))


def _blended_rise_321():
    """The rise in dollars per kWh over the paired statements' priced cells:
    each statement's dollars over its own net kWh, 2026 against 2024."""
    cells = [c for c in _data_321("bill_decomposition.json")["decomposition"]["per_cell"]
             if c["priced"]]
    base = sum(c["base_usd"] for c in cells) / sum(c["base_kwh"] for c in cells)
    current = sum(c["current_usd"] for c in cells) / sum(c["current_kwh"] for c in cells)
    return (current / base - 1) * 100


# The pins for the units issue #324 added to the scan (kW, kg, days), and for
# the one figure that had no named source before it.
_FIGURE_PINS_321.update({
    ("s10", "97.8%"): ("the rise in blended dollars per kWh over the paired statements' "
                       "priced cells", lambda: f"{_blended_rise_321():.1f}%"),
    ("s10", "915days"): ("the days of service in the electric bill corpus",
                         lambda: f"{_corpus_days_321():,}days"),
    ("s13", "71.4kg"): ("avoided carbon the mixed policy gives up against the "
                        "carbon-focused policy", lambda: (lambda pol: (
        f"{pol['B_carbon_min']['co2_avoided_vs_baseline_kg'] - pol['C_union']['co2_avoided_vs_baseline_kg']:.1f}kg"))(
            _data_321("carbon_dispatch_tradeoff.json")["policies"])),
    ("s6", "16.5kW"): ("EV charging plus battery charging at the same time",
                       lambda: f"{_ev_charger_kw_321() + _battery_charge_kw_321():g}kW"),
    ("s15", "16.5kW"): ("EV charging plus battery charging at the same time",
                        lambda: f"{_ev_charger_kw_321() + _battery_charge_kw_321():g}kW"),
    ("s15", "23kW"): ("two EV charger draws at full power",
                      lambda: f"{2 * _ev_charger_kw_321():g}kW"),
    ("s2", "9.45kW"): ("the array's AC ceiling", lambda: (
        f"{__import__('report_tokens').resolve_token('AC_CEILING_KW')}kW")),
    ("s6", "9.45kW"): ("the array's AC ceiling", lambda: (
        f"{__import__('report_tokens').resolve_token('AC_CEILING_KW')}kW")),
})

# (section, figure) -> the text research/rates-reference.md must carry for it.
# The reference file is the committed record of the published tariff sheets.
_FIGURE_REFERENCE_321 = {
    ("s3", "$0.10663"): "−$0.10663/kWh",
    ("s3", "130%"): "130% baseline credit",
    ("s3", "9.0kWh"): "| **Coastal (this home)** | **9.0** | **9.2** |",
    ("s3", "$1.16"): "$1.16/kWh",
    ("s9", "$1.16"): "$1.16/kWh",
    ("s3", "4.1¢"): "| EV-TOU-5 | both | 0.31711 | 0.31711 | 0.04114 |",
    ("s3", "16.3¢"): "| EV-TOU-2 | both | 0.30372 | 0.30372 | 0.16275 |",
    ("s3", "32.9¢"): "| TOU-DR1 / TOU-DR-P | both | 0.32948 | 0.32948 | 0.32948 |",
    ("s3", "$0.79"): "$0.79343/day",
    ("s14", "$0.00591"): "WF-NBC + DWR-BC: 0.00591",
}

# (section, figure) -> why no committed artifact carries it.
_FIGURE_ALLOW_321 = {
    ("s3", "$4,519.65"): "read from the utility's own plan-comparison tool; an external capture",
    ("s3", "$5,464.92"): "read from the utility's own plan-comparison tool; an external capture",
    ("s3", "$6,373.78"): "read from the utility's own plan-comparison tool; an external capture",
    ("s3", "$6,621.44"): "read from the utility's own plan-comparison tool; an external capture",
    ("s3", "$6,098"): "read from the utility's own plan-comparison tool; an external capture",
    ("s3", "$6,491"): "read from the utility's own plan-comparison tool; an external capture",
    ("s3", "$0.001"): "the CCA product's adder as printed on the bills; a tariff fact, not a result",
    ("s3", "3.871¢"): "a relief-credit rate named as absent from the bills; a tariff fact",
    ("s10", "3.871¢"): "a relief-credit rate named as absent from the bills; a tariff fact",
    ("s10", "$13,808"): "a figure quoted from the cited external cost table",
    ("s8", "100kWh"): "an EV pack size; a product fact, not a result",
    ("s8", "60kWh"): "an EV pack size; a product fact, not a result",
    ("s6", "$115"): "a program's stated monthly fee; an external quote, not a result",
    ("s2", "20yr"): "the NEM 2.0 grandfathering term; a tariff rule",
    ("s6", "$0.000001"): "the reproduction tolerance the optimizer check states",
    ("s1", "29,857kWh"): ("the saved private load series total; the committed artifacts carry "
                          "it only to within 1 kWh (lifetime_payback.json's production plus "
                          "report_data.json's imports less exports gives 29,856)"),
}

# (section, figure) -> what is known. These have NO source this check can
# name: no token, block, cited artifact or computation reproduces them. They
# are listed, not excused: each is an open item until a script owns it.
_FIGURE_UNTRACED_321 = {
}


def _figure_accounting_321(html, rendered=None):
    """({(section, figure): class}, [failure]) for the page."""
    by_token, by_block = rendered or _rendered_figures_321()
    cited = _section_citations_321(html)
    for section, extra in _FIGURE_SECTION_SOURCES_321.items():
        assert section in cited, f"_FIGURE_SECTION_SOURCES_321 names no page section: {section}"
        for name, reason in extra.items():
            assert reason.strip(), f"no reason for reading data/{name} in §{section}"
            cited[section].add(name)
    page = sorted({(section, figure) for section, figure, _ in _page_figures_321(html)})
    where = {}
    for section, figure, opening in _page_figures_321(html):
        where.setdefault((section, figure), opening)
    classes, failures = {}, []
    for key in page:
        section, figure = key
        if key in _FIGURE_PINS_321:
            what, expected = _FIGURE_PINS_321[key]
            want = expected()
            if want == figure:
                classes[key] = "pin"
            else:
                failures.append(f"§{section}: the page prints {figure} for {what}; "
                                f"the artifacts give {want}")
        elif key in _FIGURE_REFERENCE_321:
            needle = _FIGURE_REFERENCE_321[key]
            if needle in (ROOT / "research" / "rates-reference.md").read_text():
                classes[key] = "reference"
            else:
                failures.append(f"§{section}: the page prints {figure} from the rate "
                                f"reference, which no longer carries {needle!r}")
        elif figure in by_token:
            classes[key] = "token"
        elif figure in by_block:
            classes[key] = "block"
        elif _artifact_carries_321(figure, cited[section]):
            classes[key] = "artifact"
    detail = {figure for (section, figure), _ in classes.items()
              if section not in _FIGURE_SUMMARY_SECTIONS_321}
    for key in page:
        section, figure = key
        if key in classes or any(f.startswith(f"§{section}: the page prints {figure} ")
                                 for f in failures):
            continue
        if section in _FIGURE_SUMMARY_SECTIONS_321 and figure in detail:
            classes[key] = "repeat"
        elif key in _FIGURE_ALLOW_321:
            assert _FIGURE_ALLOW_321[key].strip(), f"no reason for allowing {key}"
            classes[key] = "allowed"
        elif key in _FIGURE_UNTRACED_321:
            classes[key] = "untraced"
        else:
            failures.append(f"§{section}: no token, block, cited artifact, pin or allow-list "
                            f"entry accounts for {figure} in the block that opens "
                            f"{where[key]!r}")
    for key in sorted((set(_FIGURE_PINS_321) | set(_FIGURE_REFERENCE_321)) - set(page)):
        failures.append(f"pinned figure is no longer on the page: {key}")
    for table, cls in ((_FIGURE_ALLOW_321, "allowed"), (_FIGURE_UNTRACED_321, "untraced")):
        for key in sorted(table):
            if key not in page:
                failures.append(f"{cls} figure is no longer on the page: {key}")
            elif classes.get(key) != cls:
                failures.append(f"{cls} figure {key} is already accounted for as "
                                f"{classes.get(key)}; remove the entry")
    return classes, failures


# ---------------------------------------------------------------------------
# A figure belongs to its claim (issue #324).
#
# The accounting above keys a figure by (section, value). Two correct figures
# swapped between two claims of one section keep both keys, so the swap
# passed. The order inventory closes that: for every block of page prose that
# prints a figure, the figures in the order they are printed. The scan result
# must equal the committed inventory, line for line. A swap inside a block
# changes that block's line; a swap between blocks changes two lines.
#
# What this proves: no figure has moved since the inventory was committed. It
# does not prove that the committed placement is right; the pins, the token
# and block renderings, and the per-claim cases in this file do that. To
# rewrite the inventory after a deliberate change, run this file with
# --figure-order and paste the output over _FIGURE_ORDER_INVENTORY_321.
# ---------------------------------------------------------------------------
def _figure_order_lines_321(html):
    """["section<TAB>block opening<TAB>figure figure ..."], sorted, one line
    per block of page prose that prints at least one figure."""
    body = _NOT_TEXT_321.sub(" ", html[html.index("<body"):])
    lines = []
    for part in re.split(r'(?=<h2 id=")', body):
        head = re.match(r'<h2 id="([^"]+)"', part)
        section = head.group(1) if head else "pre"
        for chunk in _BLOCK_BREAK_321.split(part):
            text = _figure_text_321(chunk)
            figures = _figures_in_321(text)
            if figures:
                lines.append(f"{section}\t{text[:_LIMIT_BLOCK_OPENING_CHARS_321]}\t"
                             + " ".join(figures))
    return sorted(lines)


def _figure_order_failures_321(html):
    """["moved or changed: ..." / "unlisted: ..."] between the page's blocks of
    figures and the committed order inventory."""
    declared, found = {}, {}
    for line in _FIGURE_ORDER_INVENTORY_321.strip("\n").split("\n"):
        assert line.count("\t") == 2, f"a figure-order line has no three fields: {line!r}"
        declared[line] = declared.get(line, 0) + 1
    for line in _figure_order_lines_321(html):
        found[line] = found.get(line, 0) + 1
    failures = []
    for line in sorted(set(declared) | set(found)):
        have, want = found.get(line, 0), declared.get(line, 0)
        section, opening, figures = line.split("\t")
        if have < want:
            failures.append(f"moved or changed: §{section} no longer prints [{figures}] in "
                            f"that order in the block that opens {opening!r}")
        elif have > want:
            failures.append(f"unlisted: §{section} prints [{figures}] in the block that "
                            f"opens {opening!r}, and the order inventory has no such line")
    return failures


def _figure_inventory_text_321(html):
    classes, failures = _figure_accounting_321(html)
    lines = [f"{cls}\t§{section}\t{figure}" for (section, figure), cls in sorted(classes.items())]
    return "\n".join(lines + [f"FAIL\t{f}" for f in failures])


def case_every_prose_figure_has_a_named_source():
    rendered = _rendered_figures_321()
    classes, failures = _figure_accounting_321(HTML, rendered)
    assert not failures, "\n  " + "\n  ".join(failures)

    # The check fails on the drift it exists for. Each mutant changes one
    # hand-typed figure to a value its artifacts do not carry.
    mutants = (
        ("874 kWh/yr) and", "870 kWh/yr) and", "870kWh"),
        ("moving all saves $829.", "moving all saves $821.", "$821"),
        ("<b>about $415/yr</b>", "<b>about $411/yr</b>", "$411"),
        ("(→ 330 kWh/yr)", "(→ 329 kWh/yr)", "329kWh"),
        ("fall <b>78% with one Powerwall 3</b>", "fall <b>79% with one Powerwall 3</b>", "79%"),
    )
    for old, new, figure in mutants:
        assert HTML.count(old) == 1, f"mutation site is not unique on the page: {old!r}"
        _, mutant_failures = _figure_accounting_321(HTML.replace(old, new), rendered)
        assert any(f" {figure} " in f for f in mutant_failures), (
            f"the figure scan passed with {old!r} changed to {new!r}")
    # The units issue #324 added: a stale kW, kg or day figure, and the blended
    # rise that had no named source.
    more = (
        ("draws about 16.5 kW, or", "draws about 17.5 kW, or", "17.5kW"),
        ("cover 915 days of service", "cover 914 days of service", "914days"),
        ("It gives up 71.4 kg of avoided carbon", "It gives up 71.9 kg of avoided carbon",
         "71.9kg"),
        ("comparison instead rises 97.8%,", "comparison instead rises 96.8%,", "96.8%"),
    )
    for old, new, figure in more:
        assert HTML.count(old) == 1, f"mutation site is not unique on the page: {old!r}"
        _, mutant_failures = _figure_accounting_321(HTML.replace(old, new), rendered)
        # The stale value fails by name, or (where a cited artifact happens to
        # carry a number that rounds to it) the pinned value fails as missing.
        assert any(f" {figure} " in f or f.startswith("pinned figure is no longer on the page")
                   for f in mutant_failures), (
            f"the figure scan passed with {old!r} changed to {new!r}")
    for unit in ("therms", "kW", "kg", "days", "hours"):
        probe = HTML.replace("<h2 id=\"s9\">", f"<p>It reaches 98,765 {unit}.</p><h2 id=\"s9\">", 1)
        assert any(f"98,765{unit}" in f for f in _figure_accounting_321(probe, rendered)[1]), (
            f"the figure scan does not read {unit}")

    # A FIGURE BELONGS TO ITS CLAIM. Two correct figures swapped between two
    # claims of one section: every (section, value) key is unchanged, so the
    # accounting above still passes, and the order inventory fails.
    order_failures = _figure_order_failures_321(HTML)
    assert not order_failures, "\n  " + "\n  ".join(order_failures[:20])
    swaps = ((("→ 874 kWh/yr) and", "→ 330 kWh/yr) and"),
              ("(→ 330 kWh/yr)", "(→ 874 kWh/yr)")),
             (("fall <b>78% with one Powerwall 3</b>", "fall <b>92% with one Powerwall 3</b>"),
              ("<b>92% with the expansion</b>", "<b>78% with the expansion</b>")))
    for (old_a, new_a), (old_b, new_b) in swaps:
        assert HTML.count(old_a) == 1 and HTML.count(old_b) == 1, (old_a, old_b)
        mutant = HTML.replace(old_a, new_a).replace(old_b, new_b)
        assert not _figure_accounting_321(mutant, rendered)[1], (
            "the swap changed a (section, value) key; it does not show the gap")
        assert any(f.startswith("moved or changed") for f in _figure_order_failures_321(mutant)), (
            f"the order inventory passed with {old_a!r} and {old_b!r} swapped")
    swapped_pairs = len(swaps)
    # One figure moved to another block of the same section fails as well.
    moved = HTML.replace("<h2 id=\"s9\">", "<p>It saves $829.</p><h2 id=\"s9\">", 1)
    assert moved != HTML and any(f.startswith("unlisted")
                                 for f in _figure_order_failures_321(moved))
    # A figure nothing accounts for fails, wherever it is typed.
    probe = HTML.replace("<h2 id=\"s9\">", "<p>It saves $98,765.43 a year.</p><h2 id=\"s9\">", 1)
    assert any("$98,765.43" in f for f in _figure_accounting_321(probe, rendered)[1])

    counts = {}
    for cls in classes.values():
        counts[cls] = counts.get(cls, 0) + 1
    order = ("pin", "reference", "token", "block", "artifact", "repeat", "allowed", "untraced")
    return (f"{len(classes)} distinct section figures scanned from the page prose are each "
            "accounted for: " + ", ".join(f"{counts.get(c, 0)} {c}" for c in order)
            + f"; {len(mutants) + len(more)} stale-figure mutants and six unsourced figures "
            f"fail; {len(_figure_order_lines_321(HTML))} blocks print their figures in the "
            f"committed order, and {swapped_pairs} swaps of two correct figures fail")


CASES.append(case_every_prose_figure_has_a_named_source)


def case_a_calendar_year_and_a_clock_time_are_not_figures():
    """Hand-written sentences. A calendar year before "year(s)" and the minutes of
    a clock time before "hour(s)" are not quantities; every other form beside
    them still is."""
    expected = {
        "The archived October 2025 year-to-date ledger shows $1,005.31.": ["$1,005.31"],
        "Pre-2026 years carry no interval data.": [],
        "The 02:00 hour is absent on that day.": [],
        "It runs 23:30 hours later and 4 hours long.": ["4hours"],
        # Still figures: a duration, a year count, a range, a short year unit.
        "The fit covers 2 hours, 6.1 years and 5.0–6.6 yr.": ["2hours", "6.1yr", "5.0yr", "6.6yr"],
        "It pays back in 2,026 years or in 2026 yr.": ["2,026yr", "2026yr"],
        "A 25-year horizon and 365 days.": ["25yr", "365days"],
        "It lasts 1900 hours and 2025 days.": ["1900hours", "2025days"],
        "At 12:00 the load is 3 kW for 14 days.": ["3kW", "14days"],
    }
    for text, want in expected.items():
        got = _figures_in_321(text)
        assert got == want, f"{text!r}: read {got}, expected {want}"
    # The page prints each shape, and the scan reads none of them as a figure.
    for shape in ("October 2025 year-to-date", "Pre-2026 years", "02:00 hour"):
        assert shape in _figure_text_321(_NOT_TEXT_321.sub(" ", HTML)), (
            f"the page no longer prints {shape!r}; this case names a shape that is gone")
    page = {figure for _, figure, _ in _page_figures_321(HTML)}
    for wrong in ("2025yr", "2026yr", "00hours"):
        assert wrong not in page, f"the scan reads {wrong} from the page as a figure"
    return (f"{len(expected)} hand-written sentences give the expected figures: a calendar "
            "year before 'year(s)' and a clock time before 'hour(s)' are not figures, and "
            "durations, year counts and ranges still are")


CASES.append(case_a_calendar_year_and_a_clock_time_are_not_figures)


# ---------------------------------------------------------------------------
# A "measured" pill may not label modeled figures (issue #321).
#
# The inventory is a SCAN: every pill on the page whose label starts with
# "measured", with the block it sits in. A block fails when one of its figures
# is carried only by modeled artifacts among those its section draws on,
# unless the pill names a committed data file that the block itself cites and
# that is not a modeled artifact (a scoped pill: "measured · data/x.csv").
#
# What "modeled artifact" means here, mechanically: a data/<name>.json whose
# generator analysis/<name>.py calls the billing engine or a dispatch
# simulation. What this does NOT prove: an artifact with no same-named
# generator is not classified, and a figure no cited artifact carries (a
# figure only a token renders) is not judged. The §11 payback box is pinned
# directly below as well, because it is the site this rule was found at.
# ---------------------------------------------------------------------------
_MODEL_CALL_321 = re.compile(r"\bbill_nem\(|\.bill\(|\bbill_nbt\(|\bsimulate\(|\brun_batt")
_MEASURED_PILL_321 = re.compile(r'<span class="pill[^"]*">\s*(measured[^<]*)</span>')
_ANY_PILL_321 = re.compile(r'<span class="pill[^"]*">[^<]*</span>')


def _modeled_artifacts_321():
    found = set()
    for path in sorted((ROOT / "data").glob("*.json")):
        script = ROOT / "analysis" / f"{path.stem}.py"
        if script.is_file() and _MODEL_CALL_321.search(script.read_text()):
            found.add(path.name)
    return found


def _measured_pill_blocks_321(html):
    """[(section id, pill label, block html)] for every measured pill."""
    body = _NOT_TEXT_321.sub(" ", html[html.index("<body"):])
    found = []
    for part in re.split(r'(?=<h2 id=")', body):
        head = re.match(r'<h2 id="([^"]+)"', part)
        section = head.group(1) if head else "pre"
        for chunk in _BLOCK_BREAK_321.split(part):
            for m in _MEASURED_PILL_321.finditer(chunk):
                found.append((section, htmlmod.unescape(m.group(1)).strip(), chunk))
    return found


def _measured_pill_failures_321(html):
    modeled = _modeled_artifacts_321()
    cited = _section_citations_321(html)
    for section, extra in _FIGURE_SECTION_SOURCES_321.items():
        cited.setdefault(section, set()).update(extra)
    failures = []
    for section, label, chunk in _measured_pill_blocks_321(html):
        prose = _ANY_PILL_321.sub(" ", chunk)
        named = set(re.findall(r"data/([\w.-]+\.(?:json|csv))", label))
        scoped = {name for name in named
                  if name not in modeled and f"data/{name}" in prose
                  and (ROOT / "data" / name).is_file()}
        if scoped:
            continue
        for figure in _figures_in_321(_figure_text_321(prose)):
            carriers = {name for name in cited.get(section, ())
                        if _artifact_carries_321(figure, [name])}
            if carriers and carriers <= modeled:
                failures.append(
                    f"§{section}: the pill {label!r} labels {figure}, which only modeled "
                    f"artifacts carry ({', '.join(sorted(carriers))}), in the block that "
                    f"opens {_figure_text_321(prose)[:_LIMIT_BLOCK_OPENING_CHARS_321]!r}")
                break
    return failures


def case_no_measured_pill_labels_modeled_figures():
    blocks = _measured_pill_blocks_321(HTML)
    assert blocks, "the scan finds no measured pill on the page"
    modeled = _modeled_artifacts_321()
    assert {"lifetime_payback.json", "reprice_by_vintage.json"} <= modeled, modeled
    failures = _measured_pill_failures_321(HTML)
    assert not failures, "\n  " + "\n  ".join(failures)
    # The §11 payback box, pinned: its figures come from the lifetime model,
    # so it carries a modeled pill and no measured one.
    box = re.match(r'<div class="rec"><p>.*?</p>', _lifetime_payback_box(HTML), re.S).group(0)
    assert '<span class="pill y">modeled' in box, "the §11 payback paragraph has no modeled pill"
    assert not _MEASURED_PILL_321.search(box), "the §11 payback paragraph carries a measured pill"
    # The defect this check exists for: a measured pill in the payback box.
    pill = '<span class="pill y">modeled · 2020–2026</span>'
    assert box.count(pill) == 1 and HTML.count(box) == 1
    for bad in ('<span class="pill g">measured · 5/2024–6/2026</span>',
                '<span class="pill g">measured</span>'):
        mutant = HTML.replace(box, box.replace(pill, bad))
        assert any("§s11" in f for f in _measured_pill_failures_321(mutant)), (
            f"the scan passed with {bad!r} in the §11 payback box")
    # A scoped pill is accepted only for a file the block cites.
    scoped = [b for b in blocks if "data/" in b[1]]
    for section, label, chunk in scoped:
        name = re.search(r"data/([\w.-]+)", label).group(1)
        stripped = HTML.replace(chunk, chunk.replace(f"<code>data/{name}</code>", "the rates"))
        if stripped != HTML and _measured_pill_failures_321(HTML.replace(
                chunk, chunk.replace(label, "measured"))):
            assert _measured_pill_failures_321(stripped), (
                f"a pill scoped to data/{name} passed in a block that no longer cites it")
    return (f"{len(blocks)} measured pills scanned from the page; none labels a figure that "
            f"only modeled artifacts carry ({len(modeled)} artifacts classified as modeled by "
            "their generators); a measured pill in the §11 payback box fails")


CASES.append(case_no_measured_pill_labels_modeled_figures)


# ---------------------------------------------------------------------------
# A share of the model-to-bill gap may be assigned to a cause only where the
# reprice artifact isolates that cause (issue #321).
#
# The inventory is a SCAN: every sentence, in a block that speaks of the gap,
# that prints the share of a term the artifact marks as NOT isolated. Those
# terms are read from the artifact: a term whose own `<key>_meaning` says its
# cause is not established, and the undetermined remainder. Such a sentence
# may state the share. It may not assign it to a cause, and its block must
# say that the cause is not isolated or not determined.
# ---------------------------------------------------------------------------
_GAP_ATTRIBUTION_321 = re.compile(
    r"\b(?:assigns?|assigned|explains?|explained|reflects?|attribut\w+|due to|because of|"
    r"caused by|driven by|comes? from|traces? to)\b", re.I)
_GAP_LIMIT_321 = re.compile(r"not isolated|not determined|undetermined", re.I)
_GAP_BLOCK_321 = re.compile(r"\bthe gap\b|\bthat difference\b|\bmodel-to-bill\b", re.I)
# A sentence that opens with one of these continues the sentence before it: "It
# reflects ..." after a sentence that prints a share assigns that share.
_GAP_CONTINUATION_321 = re.compile(r"(?:It|This|That|These|Those|They|Which|Its)\b")


def _gap_terms_not_isolated_321():
    """{artifact key: {the share as printed, to 0 and 1 decimals}}."""
    rv = _data_321("reprice_by_vintage.json")
    keys = {key[:-len("_meaning")] for key, text in rv.items()
            if key.endswith("_meaning") and isinstance(text, str)
            and re.search(r"not an isolated|does not establish a cause|is not established", text)}
    keys.add("residual_total")
    return {key: {f"{_vintage_share_321(key):.0f}%", f"{_vintage_share_321(key):.1f}%"}
            for key in sorted(keys)}


def _gap_share_failures_321(html, blocks=None):
    terms = _gap_terms_not_isolated_321()
    failures, sites = [], 0
    for block in (_limit_blocks_321(html) if blocks is None else blocks):
        if not _GAP_BLOCK_321.search(block):
            continue
        sentences = _SENTENCE_BREAK_321.split(block)
        for at, sentence in enumerate(sentences):
            # The claim about a share runs on through every following sentence
            # that opens with a word referring back to it.
            claim, nxt = sentence, at + 1
            while nxt < len(sentences) and _GAP_CONTINUATION_321.match(sentences[nxt]):
                claim += " " + sentences[nxt]
                nxt += 1
            for key, forms in terms.items():
                if not any(re.search(rf"(?<![\d.]){re.escape(form)}", sentence) for form in forms):
                    continue
                sites += 1
                if _GAP_ATTRIBUTION_321.search(claim):
                    failures.append(f"assigns the share of {key}, a term the artifact does not "
                                    f"isolate, to a cause: {claim!r}")
                elif not _GAP_LIMIT_321.search(block):
                    failures.append(f"states the share of {key} with no statement that its "
                                    f"cause is not isolated or not determined: {sentence!r}")
    return failures, sites


# THE GAP-EXPLAINED CLASS (issue #321). A sentence says that an analysis
# explains, accounts for or reconciles the model-to-bill gap. The reprice
# artifact leaves residual_total of that gap with no cause, so the block that
# holds such a sentence must say that part of the gap is unresolved, not
# determined or unexplained. The printed amount alone does not say that: a
# sentence that prints the unresolved amount and assigns it to a cause fails.
# The sites come from a scan of the page, the template and TECHNICAL.md.
# The verb takes the gap as its object ("explains part of the gap"), or the gap
# is its passive subject ("the gap is fully explained"). A sentence that only
# holds both words ("the price-gap study explains that limit") is not a claim.
_GAP_EXPLAINS_321 = re.compile(
    r"\b(?:explains?|explained|accounts? for|accounted for|accounting for|reconciles?|"
    r"reconciled)(?:\s+\S+){0,6}?\s+gap\b|"
    r"(?<![\w-])gap(?:\s+\S+){0,3}?\s+(?:explained|accounted for|reconciled)\b", re.I)
_GAP_PARTIAL_321 = re.compile(
    r"unresolved|not determined|undetermined|unexplained|not isolated|undecomposed|"
    r"\bonly part\b|\bpart of (?:the|that|this) (?:\S+ ){0,3}?(?:gap|difference)\b|"
    r"\blittle of the gap\b|not fully|not a complete|not established", re.I)
_GAP_DOC_TOPIC_321 = re.compile(
    r"model-to-bill|model-vs-bill|model-vs-actual|bill analysis|actual bills?\b|billed year|"
    r"rate[- ]vintage|reprice_by_vintage", re.I)
_DOC_SENTENCE_BREAK_321 = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(§$−+*`])")


def _gap_amount_forms_321():
    """(forms of the whole gap, forms of the unresolved amount), as printed."""
    rv = _data_321("reprice_by_vintage.json")
    gap = rv["native_window_total"] - rv["actual_total_sum"]
    rest = abs(rv["residual_total"])
    return ({f"${gap:,.2f}", f"${gap:,.0f}"}, {f"${rest:,.2f}", f"${rest:,.0f}"})


def _doc_paragraphs_321(text):
    return [" ".join(p.split()) for p in re.split(r"\n\s*\n", text) if p.strip()]


def _gap_explained_failures_321(index_html, template_html, technical):
    """(failures, sites). A site is a sentence in which an explaining verb takes
    the gap as its object. Its block must state that part of the gap is
    unresolved, and no sentence in it may assign the unresolved amount to a
    cause."""
    gap_forms, rest_forms = _gap_amount_forms_321()
    topic = re.compile(_GAP_DOC_TOPIC_321.pattern + "|"
                       + "|".join(re.escape(f) for f in sorted(gap_forms)), re.I)
    blocks = [("index.html", b) for b in _limit_blocks_321(index_html)]
    blocks += [("report-template.html", b) for b in _limit_blocks_321(template_html)]
    blocks += [("TECHNICAL.md", b) for b in _doc_paragraphs_321(technical) if topic.search(b)]
    failures, sites = [], []
    for where, block in blocks:
        sentences = _DOC_SENTENCE_BREAK_321.split(block)
        block_sites = [x for x in sentences if _GAP_EXPLAINS_321.search(x)]
        for sentence in block_sites:
            sites.append((where, sentence))
            if _GAP_PARTIAL_321.search(block):
                continue
            failures.append(f"{where}: says an analysis explains the gap, and the block does "
                            f"not say that part of it ({sorted(rest_forms)[0]}) is unresolved "
                            f"or not determined: {sentence!r}")
        if not block_sites:
            continue
        # The unresolved amount is identified as unresolved where it is printed.
        for at, sentence in enumerate(sentences):
            if not any(form in sentence for form in rest_forms):
                continue
            claim, nxt = sentence, at + 1
            while nxt < len(sentences) and _GAP_CONTINUATION_321.match(sentences[nxt]):
                claim += " " + sentences[nxt]
                nxt += 1
            # The attribution is judged in its own sentence first (issue #324).
            # A later sentence that opens with "That" joins the claim, and its
            # limit word would otherwise clear an attribution it follows.
            if ((_GAP_ATTRIBUTION_321.search(sentence)
                 and not _GAP_PARTIAL_321.search(sentence))
                    or (_GAP_ATTRIBUTION_321.search(claim)
                        and not _GAP_PARTIAL_321.search(claim))):
                failures.append(f"{where}: assigns the unresolved amount to a cause: {claim!r}")
    # A printed gap or unresolved amount is the artifact's.
    for where, text in (("index.html", " ".join(_limit_blocks_321(index_html))),
                        ("TECHNICAL.md", " ".join(_doc_paragraphs_321(technical)))):
        for m in re.finditer(r"(\$[\d,]+(?:\.\d\d)?) of (?:it|the gap) is unresolved", text):
            if m.group(1) not in rest_forms:
                failures.append(f"{where}: {m.group(0)!r}; data/reprice_by_vintage.json "
                                f"leaves {sorted(rest_forms)}")
        for m in re.finditer(r"\b[Gg]ap between the actual and modeled totals is "
                             r"(\$[\d,]+(?:\.\d\d)?)", text):
            if m.group(1) not in gap_forms:
                failures.append(f"{where}: {m.group(0)!r}; data/reprice_by_vintage.json "
                                f"gives a gap of {sorted(gap_forms)}")
    return failures, sites


def case_gap_shares_are_assigned_only_to_isolated_causes():
    terms = _gap_terms_not_isolated_321()
    assert {"generation_tou_window_effect", "generation_clean_tou_effect",
            "residual_total"} <= set(terms), sorted(terms)
    failures, sites = _gap_share_failures_321(HTML)
    assert not failures, "\n  " + "\n  ".join(failures)
    assert sites >= 3, f"the scan finds only {sites} sentences that print such a share"
    # The defect this check exists for, at both sites that print the share.
    share = sorted(terms["generation_tou_window_effect"])
    mutants = (
        ("A further 17% is a billed-versus-modeled generation difference",
         "The analysis assigns a further 17% to the generation time-window structure"),
        ("about 16.9% of the gap. It is a measured difference between billed and modeled "
         "dollars; its cause is not isolated.",
         "about 16.9% of the gap. It reflects TOU window shape."),
    )
    # EVERY declared replacement is run through the scan, in the form declared.
    # The second is two sentences: the share, then "It reflects ...".
    assert "of the gap. It reflects" in mutants[1][1], mutants[1][1]
    for old, new in mutants:
        assert HTML.count(old) == 1, f"mutation site is not unique on the page: {old!r}"
        assert any(form in old for form in share), (old, share)
        found = _gap_share_failures_321(HTML.replace(old, new))[0]
        assert any("to a cause" in f for f in found), (
            f"the scan passed with {old!r} changed to {new!r}")
    # The one-sentence form of the same attribution fails too.
    reflected = HTML.replace("about 16.9% of the gap.",
                             "about 16.9% of the gap, which reflects TOU window shape.")
    assert reflected != HTML and _gap_share_failures_321(reflected)[0]
    # A following sentence that does not refer back is not part of the claim.
    apart = HTML.replace(mutants[1][0], "about 16.9% of the gap. Its cause is not isolated. "
                         "Section 3 explains the plan ranking.")
    assert apart != HTML and not _gap_share_failures_321(apart)[0], (
        _gap_share_failures_321(apart)[0])
    # The limit removed from the block fails too.
    blocks = _limit_blocks_321(HTML)
    at, = [i for i, b in enumerate(blocks) if "A further 17% is" in b]
    bare = list(blocks)
    bare[at] = _GAP_LIMIT_321.sub("settled", blocks[at])
    assert any("with no statement" in f for f in _gap_share_failures_321(HTML, bare)[0]), (
        "the scan passed with the limit removed from the block")
    # THE GAP-EXPLAINED CLASS: a sentence that says an analysis explains the gap.
    technical = (ROOT / "TECHNICAL.md").read_text()
    explained, gap_sites = _gap_explained_failures_321(HTML, TEMPLATE_HTML, technical)
    assert not explained, "\n  " + "\n  ".join(explained)
    by_file = {name: sum(1 for where, _ in gap_sites if where == name)
               for name in ("index.html", "report-template.html", "TECHNICAL.md")}
    assert by_file["index.html"] >= 4 and by_file["report-template.html"] >= 3, by_file
    gap_forms, rest_forms = _gap_amount_forms_321()
    gap_cents, = [f for f in gap_forms if "." in f]
    rest_cents, = [f for f in rest_forms if "." in f]
    opening = (f"The gap between the actual and modeled totals is {gap_cents}, and "
               f"{rest_cents} of it is unresolved.")
    assert HTML.count(opening) == 1, (
        f"the opening no longer states the gap and the unresolved amount: {opening!r}")
    # The defect this check exists for, at both sites it stood at.
    new = ("accounts for part of the gap between the actual and modeled totals and leaves "
           "the rest unresolved.")
    for name, text in (("index.html", HTML), ("report-template.html", TEMPLATE_HTML)):
        assert text.count(new) == 1, (name, new)
        old = text.replace(new, "explains the remaining gap.")
        args = (old, TEMPLATE_HTML) if name == "index.html" else (HTML, old)
        found = _gap_explained_failures_321(*args, technical)[0]
        assert any(f.startswith(name) and "explains the gap" in f for f in found), (
            f"the scan passed with the opening of {name} saying the analysis explains the gap")
    # A changed amount fails, and so does the same claim in TECHNICAL.md.
    for form in (gap_cents, rest_cents):
        moved = form[:-1] + ("0" if form[-1] != "0" else "5")
        assert _gap_explained_failures_321(HTML.replace(opening, opening.replace(form, moved)),
                                           TEMPLATE_HTML, technical)[0], (
            f"the scan passed with {form} changed to {moved} in the opening")
    claim = technical + "\n\nThe bill analysis reconciles the model-to-bill gap.\n"
    assert any(f.startswith("TECHNICAL.md")
               for f in _gap_explained_failures_321(HTML, TEMPLATE_HTML, claim)[0])
    limited = technical + ("\n\nThe bill analysis accounts for part of the model-to-bill gap; "
                           "the rest is not determined.\n")
    assert not _gap_explained_failures_321(HTML, TEMPLATE_HTML, limited)[0]
    # The printed amount alone is no limit: the two-sentence form that explains
    # the whole gap and assigns the unresolved amount to a cause fails. It fails
    # also when another sentence of the block states an unrelated limit.
    assigned = ("The bill analysis fully explains the model-to-bill gap. The analysis "
                f"attributes the last {rest_cents} to rate vintage.")
    found = _gap_explained_failures_321(HTML, TEMPLATE_HTML, technical + f"\n\n{assigned}\n")[0]
    assert any(f.startswith("TECHNICAL.md") and "explains the gap" in f for f in found), (
        f"the scan passed with {assigned!r}")
    found = _gap_explained_failures_321(
        HTML, TEMPLATE_HTML,
        technical + f"\n\n{assigned} The settled amount is not determined.\n")[0]
    assert any(f.startswith("TECHNICAL.md") and "assigns the unresolved amount" in f
               for f in found), f"the scan passed with {assigned!r} beside an unrelated limit"
    # A following sentence that opens with "That" and states a limit does not
    # clear the attribution before it.
    joined = f"{assigned} That amount is not determined."
    found = _gap_explained_failures_321(HTML, TEMPLATE_HTML, technical + f"\n\n{joined}\n")[0]
    assert any(f.startswith("TECHNICAL.md") and "assigns the unresolved amount" in f
               for f in found), f"the scan passed with {joined!r}"
    stated = ("The bill analysis explains part of the model-to-bill gap. "
              f"The last {rest_cents} is unresolved; the analysis attributes it to no cause.")
    assert not _gap_explained_failures_321(HTML, TEMPLATE_HTML, technical + f"\n\n{stated}\n")[0]
    return (f"{sites} page sentences print the share of a term the reprice artifact does not "
            f"isolate ({len(terms)} such terms); none assigns it to a cause and each block "
            "states the limit; an attribution at either site fails. "
            f"{len(gap_sites)} sentences say an analysis explains or accounts for the gap "
            f"({by_file['index.html']} on the page, {by_file['report-template.html']} in the "
            f"template, {by_file['TECHNICAL.md']} in TECHNICAL.md); each block says that "
            f"part of the gap is unresolved and none assigns the unresolved {rest_cents} to a "
            f"cause; the opening prints the {gap_cents} gap and that amount; the earlier "
            "opening fails in both files, and so does a block that assigns that amount "
            "to rate vintage")


CASES.append(case_gap_shares_are_assigned_only_to_isolated_causes)


# ---------------------------------------------------------------------------
# THE CHANGE-DATE CLASS (issue #321). A sentence states an evidence bound that
# holds under a different assumption than the model it describes: the bill
# audit ties the midday changeover to three days, and that tie bounds the
# change date only for windows with no weekday midday period in March. The
# sites come from a scan of index.html and TECHNICAL.md, not from a list.
# ---------------------------------------------------------------------------
_CHANGE_EVENT_321 = (r"\b(?:changed|took effect|became|came into effect|switched|moved|"
                     r"effective)\b[^.;]{{0,80}}?(?:{dates})")
_CHANGE_BOUND_321 = re.compile(
    r"within one day|one day either side|to within (?:one|a|\d+) days?|known to the day|"
    r"exact changeover day", re.I)


def _change_date_forms_321(day):
    d = dt.date.fromisoformat(day)
    return {day, f"{d.strftime('%b')} {d.day}, {d.year}", f"{d.strftime('%B')} {d.day}, {d.year}",
            f"{d.month:02d}-{d.day:02d}"}


def _change_date_failures_321(index_html, technical):
    """(failures, sites) over every paragraph of the page and of TECHNICAL.md.

    A paragraph that says the windows changed on the configured day must name
    the other days the audit ties with it, or say that the day is configured. A
    sentence that bounds the change day must name the scenario without the
    March/April window, the only one the audit's tie bounds."""
    audit = _data_321("tou_audit_summary.json")["midday_sop_changeover"]
    configured = audit["configured"]
    others = [d for d in audit["indistinguishable_days"] if d != configured]
    assert others, "the bill audit now selects one changeover day; this scan has no class left"
    event = re.compile(_CHANGE_EVENT_321.format(
        dates="|".join(re.escape(f) for f in sorted(_change_date_forms_321(configured)
                                                   - {configured[5:]}))))
    blocks = [("index.html", b) for b in _limit_blocks_321(index_html)]
    blocks += [("TECHNICAL.md", " ".join(p.split()))
               for p in re.split(r"\n\s*\n", technical) if p.strip()]
    failures, sites = [], 0
    for where, block in blocks:
        m = event.search(block)
        if m:
            sites += 1
            tied = all(any(form in block for form in _change_date_forms_321(day))
                       for day in others)
            if not tied and "configured" not in block:
                failures.append(f"{where} states the change on the configured day as a fact "
                                f"the audit does not select: ...{m.group(0)}...")
        for sentence in _SENTENCE_BREAK_321.split(block):
            bound = _CHANGE_BOUND_321.search(sentence)
            if bound and re.search(r"change|changeover", sentence, re.I):
                sites += 1
                if not re.search(r"without", sentence, re.I):
                    failures.append(f"{where} bounds the change day ({bound.group(0)!r}) outside "
                                    f"the scenario without the March/April window: {sentence!r}")
    return failures, sites


def case_change_date_bounds_hold_under_the_model_they_describe():
    technical = (ROOT / "TECHNICAL.md").read_text()
    failures, sites = _change_date_failures_321(HTML, technical)
    assert not failures, "\n  " + "\n  ".join(failures)
    assert sites >= 3, f"the scan finds only {sites} change-date statements"
    # The defects this check exists for, at the sites they stood at.
    page_mutants = (
        ("became super-off-peak at the start of March 2026.",
         "became super-off-peak on 2026-03-01."),
    )
    for old, new in page_mutants:
        assert HTML.count(old) == 1, f"mutation site is not unique on the page: {old!r}"
        cut = HTML.replace(old, new)
        cut = cut.replace("with a changeover on 2026-02-28, 2026-03-01 or 2026-03-02, so it "
                          "cannot separate those three days", "at that changeover")
        assert _change_date_failures_321(cut, technical)[0], (
            f"the scan passed with {old!r} changed to {new!r}")
    bound = ("In the main scenario, every change date from Feb 28, 2026 to May 1, 2026 gives "
             "each metered interval the same TOU period")
    assert HTML.count(bound) == 1
    for new in ("The audit places the change day to within one day",
                "The change day is known only to within one day in the main scenario"):
        assert _change_date_failures_321(HTML.replace(bound, new), technical)[0], (
            f"the scan passed with the bound stated as {new!r}")
    doc_mutants = (
        ("The model steps the TOU structure on a configured date, 2026-03-01, so 2026 is",
         "The TOU windows changed on a date, 2026-03-01, so 2026 is"),
        ("independently fits the changeover day for the weekday 10am-2pm window",
         "independently fits the exact changeover day for the weekday 10am-2pm window"),
    )
    for old, new in doc_mutants:
        flat = " ".join(technical.split())
        assert flat.count(old) == 1, f"mutation site is not unique in TECHNICAL.md: {old!r}"
        mutant = re.sub(r"\s+".join(re.escape(w) for w in old.split()), new, technical)
        if "configured" in old:
            # Remove the qualifier from that paragraph only.
            at = mutant.index(new)
            start = mutant.rfind("\n\n", 0, at)
            end = mutant.index("\n\n", at)
            paragraph = mutant[start:end].replace("configured", "central")
            for day in ("2026-02-28",):
                paragraph = paragraph.replace(day, "late February")
            mutant = mutant[:start] + paragraph + mutant[end:]
        assert mutant != technical and _change_date_failures_321(HTML, mutant)[0], (
            f"the scan passed with {old!r} changed to {new!r} in TECHNICAL.md")
    return (f"{sites} statements of the tariff change day or of a bound on it, scanned from "
            "index.html and TECHNICAL.md, each name the tied days or the configured day, and "
            "each bound names the scenario it holds in; the earlier wording fails at 5 sites")


CASES.append(case_change_date_bounds_hold_under_the_model_they_describe)


# ---------------------------------------------------------------------------
# THE RECENCY CLASS (issue #321). An actual-bill amount belongs to the FIXED
# audit (a listed set of statements with stated service dates). The corpus
# holds later statements, so the latest 12 statements give other totals. A
# sentence that describes a fixed-audit amount with a recency word ("most
# recent", "latest", "trailing") states the wrong year. Both sets of totals
# are derived from the bill CSVs; the sites come from a scan of four files.
# ---------------------------------------------------------------------------
_RECENCY_321 = re.compile(
    r"\bmost recent\b|\blatest\b|\blast (?:12|twelve)\b|\bpast (?:12|twelve|year)\b|"
    r"\btrailing\b|\bthis year\b|\bcurrent (?:year|window)\b|\brolling (?:12|twelve)\b",
    re.I)
_RECENCY_DOCS_321 = ("README.md", "TECHNICAL.md", "GLOSSARY.md")


def _csv_rows_321(name):
    with open(ROOT / "data" / name, newline="") as fh:
        return list(csv.DictReader(fh))


def _audit_and_latest_321():
    """{amount: (fixed-audit value, latest-12-statements value)} and the two
    service windows, from the bill CSVs. The audit's dates and totals are
    checked against the artifacts that carry them."""
    def money(rows, column):
        return round(sum(float(r[column]) for r in rows), 2)

    def span(rows, fmt):
        ends = [[dt.datetime.strptime(x.strip(), fmt).date() for x in r["period"].split(" - ")]
                for r in rows]
        return min(e[0] for e in ends).isoformat(), max(e[1] for e in ends).isoformat()

    periods = _csv_rows_321("bill_periods_electric.csv")
    by_period = {r["period"]: r for r in periods}
    audit = [by_period[r["period"]] for r in _csv_rows_321("electric_bill_summary.csv")]
    newest = sorted({r["statement_date"] for r in periods})[-12:]
    latest = [r for r in periods if r["statement_date"] in newest]
    e_window = span(audit, "%m/%d/%y")
    floor = _data_321("irreducible_bill.json")["twelve_month_floor"]
    assert list(e_window) == _data_321("reprice_by_vintage.json")["meta"]["bill_window"], e_window
    assert sorted({r["statement_date"] for r in audit}) == floor["window_statements"]
    assert money(audit, "current_charges") == floor["total_current_charges_usd"]
    assert money(audit, "fixed_charge_total") == floor["strictly_irreducible_usd"]

    amounts = {
        "electric charges": (money(audit, "current_charges"), money(latest, "current_charges")),
        "electric fixed charges": (money(audit, "fixed_charge_total"),
                                   money(latest, "fixed_charge_total")),
    }
    windows = {"electric": (e_window, span(latest, "%m/%d/%y"))}
    endgame = _data_321("all_electric_endgame.json")
    if not endgame.get("applicable", True):
        return amounts, windows          # household.has_gas is false: no gas audit
    gas = _csv_rows_321("bill_periods_gas.csv")
    by_month = {r["period_end_month"]: r for r in gas}
    assert len(by_month) == len(gas), "two gas statements end in one month"
    summary = _csv_rows_321("gas_bill_summary.csv")
    gas_audit = [by_month[r["file_month"]] for r in summary]
    gas_latest = sorted(gas, key=lambda r: r["statement_date"])[-12:]
    assert money(gas_audit, "therms") == money(summary, "therms")
    assert money(gas_audit, "therms") == endgame["gas_end_use_enumeration"][
        "independent_bill_cross_check"]["trailing_12_statement_therms"]
    amounts["gas therms"] = (money(gas_audit, "therms"), money(gas_latest, "therms"))
    amounts["gas charges"] = (money(gas_audit, "total_gas_service"),
                              money(gas_latest, "total_gas_service"))
    windows["gas"] = (span(gas_audit, "%b %d, %Y"), span(gas_latest, "%b %d, %Y"))
    return amounts, windows


def _audit_amount_patterns_321(amounts):
    """One pattern per amount whose fixed-audit value differs from the
    latest-12 value. Where the two agree, a recency word is true."""
    found = {}
    for name, (fixed, newest) in amounts.items():
        if fixed == newest:
            continue
        if name == "gas therms":
            n = rf"(?<![\d.,$]){fixed:,.0f}(?:\.0)?"
            found[name] = re.compile(
                rf"{n} therms\b|\btherms\b[^.]{{0,40}}?{n}(?!\d|,\d|\.\d)")
        else:
            whole = re.escape("$" + f"{fixed:,.2f}".split(".")[0])
            found[name] = re.compile(rf"{whole}(?![\d]|,\d)")
    return found


def _recency_failures_321(texts, amounts=None):
    """(failures, sites) over {file: [block, ...]}. A site is a sentence that
    prints a fixed-audit amount."""
    if amounts is None:
        amounts = _audit_and_latest_321()[0]
    failures, sites = [], 0
    for where, blocks in texts.items():
        for block in blocks:
            for sentence in _DOC_SENTENCE_BREAK_321.split(block):
                for name, pattern in _audit_amount_patterns_321(amounts).items():
                    m = pattern.search(sentence)
                    if not m:
                        continue
                    sites += 1
                    word = _RECENCY_321.search(sentence)
                    if word:
                        failures.append(
                            f"{where}: {m.group(0)!r} is the fixed audit's {name}; the latest "
                            f"12 statements give {amounts[name][1]:,.2f}. The sentence calls it "
                            f"{word.group(0)!r}: {sentence[:260]!r}")
    return failures, sites


def _recency_texts_321():
    texts = {"index.html": _limit_blocks_321(HTML)}
    for name in _RECENCY_DOCS_321:
        texts[name] = _doc_paragraphs_321((ROOT / name).read_text())
    return texts


def case_no_fixed_audit_amount_is_described_as_the_latest_year():
    amounts, windows = _audit_and_latest_321()
    differing = sorted(n for n, (a, b) in amounts.items() if a != b)
    if not differing:
        raise SkipCase("the fixed audit is the latest 12 statements; a recency word is true")
    texts = _recency_texts_321()
    failures, sites = _recency_failures_321(texts, amounts)
    assert not failures, "\n  " + "\n  ".join(failures)
    assert sites >= 20, f"the scan finds only {sites} sentences that print a fixed-audit amount"
    # The defects this check exists for, at the sites they stood at.
    technical = " ".join((ROOT / "TECHNICAL.md").read_text().split())
    mutants = (
        ("Over the audit window (service 2025-06-27 to 2026-06-26) the strict floor is",
         "On the most recent 12-month window the strict floor is", "electric"),
        ("the printed therms of the 12 gas *statements* in the fixed audit (service "
         "2025-06-27 to 2026-06-26) sum to",
         "the trailing 12 real gas *statements'* own printed therms sum to", "gas therms"),
    )
    for old, new, name in mutants:
        if not any(n.startswith(name) for n in differing):
            continue                     # that fuel's audit is its latest 12 statements
        assert technical.count(old) == 1, f"mutation site is not unique in TECHNICAL.md: {old!r}"
        found = _recency_failures_321({"TECHNICAL.md": [technical.replace(old, new)]}, amounts)[0]
        assert any(name in f for f in found), f"the scan passed with {old!r} changed to {new!r}"
        # The service dates in the sentence are the audit's own.
        first, last = windows["gas" if name.startswith("gas") else "electric"][0]
        assert f"{first} to {last}" in old, (old, first, last)
    # A page sentence fails too; a latest-12 total called "latest" does not.
    whole = "$" + f"{amounts['electric charges'][0]:,.2f}".split(".")[0]
    page = [b for b in texts["index.html"] if whole in b]
    assert page, f"the page no longer prints {whole}"
    if "electric charges" in differing:
        late = [page[0].replace(whole, f"{whole} over the latest 12 statements", 1)]
        assert _recency_failures_321({"index.html": late}, amounts)[0]
    newest = f"The latest 12 statements total ${amounts['electric charges'][1]:,.2f}."
    assert not _recency_failures_321({"TECHNICAL.md": [newest]}, amounts)[0]
    # With the audit equal to the latest 12, no amount is audit-only.
    same = {name: (a, a) for name, (a, _b) in amounts.items()}
    assert not _audit_amount_patterns_321(same)
    gas = [f"{v:,.0f}" for v in amounts.get("gas therms", ())] or ["no gas", "no gas"]
    return (f"{sites} sentences in index.html, README.md, TECHNICAL.md and GLOSSARY.md print a "
            f"fixed-audit amount; none carries a recency word. Fixed audit (service "
            f"{windows['electric'][0][0]} to {windows['electric'][0][1]}): "
            f"${amounts['electric charges'][0]:,.2f} electric, "
            f"${amounts['electric fixed charges'][0]:,.2f} fixed charges, "
            f"{gas[0]} therms. Latest 12 statements (service to "
            f"{windows['electric'][1][1]}): ${amounts['electric charges'][1]:,.2f}, "
            f"${amounts['electric fixed charges'][1]:,.2f}, {gas[1]} therms")


CASES.append(case_no_fixed_audit_amount_is_described_as_the_latest_year)


def _signed_interval_323(pair):
    """'−1.39 to +21.70%' -- a fitted interval as §13 prints it, each end with
    its sign. An end at exactly zero carries none."""
    def end(v):
        return f"{'−' if v < 0 else '+' if v > 0 else ''}{abs(v):.2f}"
    return f"{end(pair[0])} to {end(pair[1])}%"


_INTERVAL_323 = re.compile(r"([−+]?\d+\.\d+) to ([−+]?\d+\.\d+)%")
_BLANKET_ZERO_323 = re.compile(
    r"\b(?:both|all|all three|the two|these|neither|either)\b[^.]*\bintervals?\b[^.]*"
    r"\b(?:includes?|excludes?|rules? out|contains?)\b", re.I)
_SAYS_INCLUDES_323 = re.compile(r"\bincludes? (?:no growth|zero)\b", re.I)
_SAYS_EXCLUDES_323 = re.compile(
    r"\b(?:excludes?|rules? out|does not include|do not include) (?:no growth|zero)\b", re.I)
# Each fitted interval §13 prints, and the words that open ITS OWN clause.
_INTERVAL_ROLES_323 = (
    ("full-window interval", re.compile(r"with a 95% interval of\b"),
     lambda fit: (fit["escalation_ci95_pct_yr"], fit["excludes_zero"])),
    ("post-break interval", re.compile(r"^Its 95% interval is\b"),
     lambda fit: (fit["post_break"]["escalation_ci95_pct_yr"],
                  fit["post_break"]["excludes_zero"])),
    ("selection-adjusted interval", re.compile(r"^After allowing for the selected break\b"),
     lambda fit: (fit["post_break"]["escalation_ci95_pct_yr_selection_adjusted"],
                  fit["post_break"]["excludes_zero_selection_adjusted"])),
)


def _spread_paragraphs_323(html):
    section = html[html.index('<h3 id="spreadesc">'):]
    section = section[:section.index("<h3", 10)]
    return [htmlmod.unescape(re.sub(r"<[^>]+>", "", p))
            for p in re.findall(r"<p\b[^>]*>(.*?)</p>", section, re.S)]


def _spread_sign_failures_323(html):
    """Where §13's spread paragraphs disagree with data/tou_spread.json about an
    interval, its signs, or whether it includes zero.

    THE PROPERTY, per interval and per clause. Each season prints up to three
    fitted intervals: the full window, the refit after the largest step, and
    that refit widened for having chosen the step from the data. Each has its
    own sentence, opened by its own words. In that sentence:

      * exactly one interval is printed, and it is that role's interval from
        the artifact, each end with its sign;
      * the sentence says the interval includes no growth exactly when the
        artifact's flag for THAT fit says it does not exclude zero, and says it
        excludes zero exactly when the flag says it does.

    Nothing is checked at paragraph level, so the right numbers in the wrong
    clauses fail (the raw and the adjusted interval swapped), and so does one
    statement about several intervals at once ("Both intervals exclude zero."):
    a blanket statement belongs to no clause and is refused whatever it says.
    An interval printed outside the three clauses is refused as well."""
    spread = json.loads((ROOT / "data" / "tou_spread.json").read_text())["delivery_spread"]
    failures = []
    paragraphs = _spread_paragraphs_323(html)
    for season, opening, roles in (
            ("winter", "Winter's full-window fit", _INTERVAL_ROLES_323),
            ("summer", "Summer's full-window trend", _INTERVAL_ROLES_323[1:])):
        para = [p for p in paragraphs if p.startswith(opening)]
        if len(para) != 1:
            failures.append(f"{season}: {len(para)} paragraphs open with {opening!r}")
            continue
        para, fit = para[0], spread[season]
        sentences = _SENTENCE_BREAK_321.split(para)
        claimed = set()
        for label, opens, read in roles:
            pair, free = read(fit)
            assert free == (pair[0] > 0 or pair[1] < 0), (
                f"{season} {label}: the artifact's excludes_zero flag disagrees with its interval")
            own = [i for i, sentence in enumerate(sentences) if opens.search(sentence)]
            if len(own) != 1:
                failures.append(f"{season}: {len(own)} sentences open the {label}'s clause")
                continue
            claimed.add(own[0])
            sentence = sentences[own[0]]
            printed = [m.group(0) for m in _INTERVAL_323.finditer(sentence)]
            if printed != [_signed_interval_323(pair)]:
                failures.append(
                    f"{season}: the {label} is {_signed_interval_323(pair)} in the artifact, "
                    f"and its own clause prints {printed}")
            includes = bool(_SAYS_INCLUDES_323.search(sentence))
            excludes = bool(_SAYS_EXCLUDES_323.search(sentence))
            if includes != (not free) or excludes != free:
                failures.append(
                    f"{season}: the {label} {'excludes' if free else 'includes'} zero in the "
                    f"artifact, and its own clause "
                    f"{'says it includes no growth' if includes else ''}"
                    f"{' and ' if includes and excludes else ''}"
                    f"{'says it excludes zero' if excludes else ''}"
                    f"{'makes no zero statement' if not (includes or excludes) else ''}")
        for i, sentence in enumerate(sentences):
            if i not in claimed and _INTERVAL_323.search(sentence):
                failures.append(f"{season}: an interval stands outside the three clauses: "
                                f"{sentence!r}")
            if _BLANKET_ZERO_323.search(sentence):
                failures.append(f"{season}: one statement covers several intervals: {sentence!r}")
        if "not determined" not in para and fit["verdict"] == "not determined":
            failures.append(f"{season}: the artifact's verdict is 'not determined' and the "
                            "paragraph does not say so")
    return failures


def case_spread_intervals_carry_the_artifacts_signs():
    """§13 prints each fitted interval in its own clause with the signs
    data/tou_spread.json gives, and each clause states whether ITS interval
    includes zero as the artifact's flag for that fit says (issues #323)."""
    failures = _spread_sign_failures_323(HTML)
    assert not failures, "§13 spread intervals:\n  " + "\n  ".join(failures)
    spread = json.loads((ROOT / "data" / "tou_spread.json").read_text())["delivery_spread"]

    def must_fail(mutant, what, needle):
        assert mutant != HTML, f"the mutation did not change the page: {what}"
        got = _spread_sign_failures_323(mutant)
        assert any(needle in f for f in got), f"the guard passed with {what}: {got}"

    checked = 0
    for season in ("winter", "summer"):
        post = spread[season]["post_break"]
        raw = _signed_interval_323(post["escalation_ci95_pct_yr"])
        adj = _signed_interval_323(post["escalation_ci95_pct_yr_selection_adjusted"])
        for pair in (post["escalation_ci95_pct_yr"],
                     post["escalation_ci95_pct_yr_selection_adjusted"]):
            printed = _signed_interval_323(pair)
            flipped = _signed_interval_323([-pair[0], pair[1]])
            assert HTML.count(printed) == 1, f"{printed!r} is not on the page exactly once"
            must_fail(HTML.replace(printed, flipped), f"{printed!r} printed as {flipped!r}",
                      f"{season}: the ")
            checked += 1
        # The two intervals in each other's clauses: every number is on the page.
        swapped = HTML.replace(raw, "\0").replace(adj, raw).replace("\0", adj)
        must_fail(swapped, f"{season}'s raw and adjusted intervals swapped",
                  f"{season}: the post-break interval is {raw}")
        assert any(f"{season}: the selection-adjusted interval is {adj}" in f
                   for f in _spread_sign_failures_323(swapped))
        # One clause loses its zero statement; the other keeps its own.
        for clause, tail in ((f"Its 95% interval is {raw}", ", which includes no growth"),
                             (f"the interval is {adj}", ", which also includes no growth")):
            assert HTML.count(clause + tail) == 1, f"{clause + tail!r} is not on the page once"
            must_fail(HTML.replace(clause + tail, clause),
                      f"{season}: {clause!r} without its zero statement",
                      "makes no zero statement")
            must_fail(HTML.replace(clause + tail, clause + ", which excludes zero"),
                      f"{season}: {clause!r} said to exclude zero", "says it excludes zero")
            checked += 2
        checked += 1
    # A blanket statement, true or false, after the last clause.
    for blanket in ("Both intervals exclude zero.", "Both intervals include no growth.",
                    "All three intervals rule out no growth."):
        must_fail(HTML.replace("Winter growth is not determined.",
                               f"{blanket} Winter growth is not determined.", 1),
                  f"the blanket statement {blanket!r}", "one statement covers several intervals")
        checked += 1
    full_pair = spread["winter"]["escalation_ci95_pct_yr"]
    full = _signed_interval_323(full_pair)
    assert HTML.count(full) == 1, f"{full!r} is not on the page exactly once"
    for flipped in (_signed_interval_323([-full_pair[0], full_pair[1]]),
                    _signed_interval_323([full_pair[0], -full_pair[1]])):
        must_fail(HTML.replace(full, flipped), f"winter's full-window {full!r} printed as "
                  f"{flipped!r}", f"winter: the full-window interval is {full}")
        checked += 1
    raw = _signed_interval_323(spread["winter"]["post_break"]["escalation_ci95_pct_yr"])
    must_fail(HTML.replace(full, "\0").replace(raw, full).replace("\0", raw),
              "winter's full-window and post-break intervals swapped",
              f"winter: the full-window interval is {full}")
    if not spread["winter"]["excludes_zero"]:
        phrase = " that includes no growth"
        assert HTML.count(phrase) == 1, f"{phrase!r} is not on the page exactly once"
        must_fail(HTML.replace(phrase, ""), "winter's full-window zero statement removed",
                  "winter: the full-window interval includes zero")
        checked += 1
    return (f"§13 prints the winter full-window, post-break and selection-adjusted intervals and "
            f"the summer post-break and selection-adjusted intervals each in its own clause, "
            f"with the artifact's signs and that fit's own zero statement; {checked + 1} "
            f"mutations (flipped signs, swapped intervals, dropped, inverted and blanket zero "
            f"statements) each fail")


CASES.append(case_spread_intervals_carry_the_artifacts_signs)


# ---------------------------------------------------------------------------
# Issue #323 review: eight classes of claim, each scan-built over the page, the
# template and the documents, each held to the artifact that derives it.
# ---------------------------------------------------------------------------
_DOCS_323 = ("index.html", "report-template.html", "README.md", "TECHNICAL.md",
             "GLOSSARY.md", "reusable-prompt.md")
_SENTENCE_BREAK_323 = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(§$−+*`\[])")
_WORD_323 = {1: "one", 2: "two", 3: "three", 4: "four", 5: "five", 6: "six", 7: "seven",
             8: "eight", 9: "nine", 10: "ten"}


def _doc_texts_323():
    texts = {name: (ROOT / name).read_text() for name in _DOCS_323}
    for path in sorted((ROOT / "research").glob("*.md")):
        texts[f"research/{path.name}"] = path.read_text()
    return texts


def _doc_sentences_323(name, text):
    """Every sentence of a document, block by block. HTML: scripts and styles
    dropped, comment text KEPT (the template's instructions live in comments),
    tags removed. Markdown: a blank line or a table row ends a block."""
    if name.endswith(".html"):
        text = re.sub(r"<script\b.*?</script>|<style\b.*?</style>", "\n\n", text, flags=re.S)
        text = text.replace("<!--", "\n\n").replace("-->", "\n\n")
        text = re.sub(r"</?(?:p|li|tr|td|th|h\d|div|ul|ol|table|summary|details)\b[^>]*>",
                      "\n\n", text)
        text = htmlmod.unescape(re.sub(r"<[^>]+>", "", text))
    else:
        text = re.sub(r"(?m)^(\|.*)$", r"\n\1\n", text)
    out = []
    for block in re.split(r"\n\s*\n", text):
        block = re.sub(r"\s+", " ", block).strip()
        if block:
            out += _SENTENCE_BREAK_323.split(block)
    return out


def _season_days_323():
    """{provider: {(season, start year): billed days}} counted from the period
    bounds in data/bill_periods_electric.csv: June-October is summer, any other
    day is winter, and a winter is named by the year it starts in."""
    counts, bounds = {}, {}
    with open(ROOT / "data" / "bill_periods_electric.csv", newline="") as fh:
        for row in csv.DictReader(fh):
            first, last = (dt.datetime.strptime(x, "%m/%d/%y").date()
                           for x in row["period"].split(" - "))
            prov = row["generation_provider"]
            bounds.setdefault(prov, []).extend([first, last])
            day = first
            while day <= last:
                key = ("summer", day.year) if 6 <= day.month <= 10 else (
                    "winter", day.year if day.month > 10 else day.year - 1)
                counts.setdefault(prov, {})[key] = counts.setdefault(prov, {}).get(key, 0) + 1
                day += dt.timedelta(days=1)
    return counts, bounds


def _season_phrase_323(counts):
    """'two summers of 153 and 153 days and three winters of 156, 212 and 25 days'."""
    parts = []
    for season in ("summer", "winter"):
        days = [n for (s, _y), n in sorted(counts.items()) if s == season]
        listed = (str(days[0]) if len(days) == 1 else
                  ", ".join(map(str, days[:-1])) + f" and {days[-1]}")
        parts.append(f"{_WORD_323[len(days)]} {season}{'' if len(days) == 1 else 's'} "
                     f"of {listed} days")
    return " and ".join(parts)


_EXPORT_SUBJECT_323 = re.compile(
    r"net-export|export credit|export effect|export-side|excluded (?:\w+ )?cells"
    r"|CEA(?:'s)?(?: actual| own| real)? credit|hypothetical CEA", re.I)
_SIZE_WORD_323 = re.compile(
    r"\b(?:materially |much |far )?(?:larger|smaller|bigger|greater)\b|\bdwarfs?\b"
    r"|\boutweighs?\b|\btimes the\b|\d(?:\.\d+)?\s*[x×](?:\s|$)|\d(?:\.\d+)? times\b", re.I)
_PRICED_OBJECT_323 = re.compile(
    r"priced|delta|provider (?:difference|effect)|unpriced|headline", re.I)
_HISTORY_WORD_323 = re.compile(
    r"\brecent(?:ly)?\b|\bhistor\w*|\btrajectory\b|\bhas run\b|\bcited\b|\bpast (?:decade|years)\b",
    re.I)
_ESCALATION_323 = re.compile(r"escalat|rate growth|rates? (?:have|has) (?:risen|grown)", re.I)
_SAME_DATE_323 = re.compile(r"\bsame[- ]dates?\b", re.I)
_B_SCOPE_323 = re.compile(
    r"Direction B|both directions|two-directional|bidirectional|other provider"
    r"|bundled-era (?:billing )?periods?", re.I)
# What clears a sentence that names Direction B beside a same-date price: the
# sentence itself denies that Direction B has one. Naming Direction A does not
# (issue #324): "Direction A and Direction B each use same-date rates" names it
# and makes the claim.
_NO_SAME_DATE_323 = re.compile(
    r"\bno\b[^.]*\bsame[- ]date|\bno CCA rate of the same date|not of the same date"
    r"|Direction B has no CCA rate", re.I)
# What clears a sentence that puts escalation beside recent or historical
# experience (issue #324). A negation counts only where it governs the history
# word ("do not label a row as recent"), not anywhere in the sentence. A file
# path counts only in a script-inventory table row, which documents one
# script and names that script's own artifact; a path in running prose does
# not make the rate derived.
_HISTORY_DENIED_323 = re.compile(
    r"\b(?:do not|does not|never|not|no)\b[^.;:]{0,60}?\b(?:recent(?:ly)?|histor\w*)", re.I)
_SCRIPT_ROW_323 = re.compile(r"\|\s*`analysis/(\w+)\.py`\s*\|")


def _escalation_history_cleared_323(sentence):
    row = _SCRIPT_ROW_323.match(sentence)
    if row and f"data/{row.group(1)}.json" in sentence:
        return True
    return bool(_HISTORY_DENIED_323.search(sentence))
_NO_CEA_323 = re.compile(
    r"did not serve|never served|never charged|charged nothing|charged none|had CEA served"
    r"|no 2024 CCA rate|CEA's 2024", re.I)
_STALE_SEASONS_323 = re.compile(
    r"\w+ summers? and \w+ winters?(?! of \d| \()|a partial winter|spanning \w+ summers?", re.I)
_COUNTED_CHANGES_323 = re.compile(
    r"\b(?:\d+|two|three|four|five|six|seven|eight|nine|ten)\s+(?:[\w-]+\s+){0,3}changes\b", re.I)
_CELL_COUNT_323 = re.compile(
    r"\b(\d+) of (?:the )?(\d+) (?:\(period, cell\) rows|cells)\b")
_RATE_CHAIN_323 = re.compile(r"(\d?\.\d{5})(?:\s*(?:→|->)\s*\d?\.\d{5})+")


def _claim_class_failures_323(texts):
    """Every sentence in the page, the template and the documents that makes one
    of eight kinds of claim, checked against the artifact that derives it. The
    property of each class is stated where it is checked."""
    cf = json.loads((ROOT / "data" / "cca_bundled_counterfactual.json").read_text())
    a, b = cf["direction_a_cca_repriced_at_bundled"], cf["direction_b_bundled_repriced_at_cca"]
    spread = json.loads((ROOT / "data" / "tou_spread.json").read_text())["delivery_spread"]
    counts, bounds = _season_days_323()
    with open(ROOT / "data" / "rate_vintages.csv", newline="") as fh:
        vintages = list(csv.DictReader(fh))
    failures = []
    sentences = {name: _doc_sentences_323(name, text) for name, text in texts.items()}

    def flag(cls, name, sentence):
        failures.append(f"{cls}: {name}: {sentence[:220]!r}")

    for name, sents in sentences.items():
        for sentence in sents:
            # (1) THE EXCLUDED CREDIT IS ONE SIDE. The priced delta is CEA minus
            # bundled; the excluded amount is CEA alone and the bundled amount is
            # not determined, so the provider difference there is (credit - B),
            # zero at B = credit. No sentence may size the credit against the
            # priced delta or call the export effect larger or smaller.
            if (_EXPORT_SUBJECT_323.search(sentence) and _SIZE_WORD_323.search(sentence)
                    and _PRICED_OBJECT_323.search(sentence)
                    and "undertaking" not in sentence):
                flag("one-sided credit sized against the priced delta", name, sentence)
            # (2) NO ARTIFACT DERIVES AN ESCALATION RATE FROM HISTORY. A sentence
            # about escalation may not lean on recent or historical experience
            # unless it names the artifact that computes it or denies the link.
            if (_ESCALATION_323.search(sentence) and _HISTORY_WORD_323.search(sentence)
                    and not _escalation_history_cleared_323(sentence)):
                flag("escalation presented as recent or historical", name, sentence)
            # (3) DIRECTION B HAS NO SAME-DATE PRICE. Its CEA rate is the one
            # charged after every bundled period ends.
            if (_SAME_DATE_323.search(sentence) and _B_SCOPE_323.search(sentence)
                    and not _NO_SAME_DATE_323.search(sentence)):
                flag("same-date pricing claimed for Direction B", name, sentence)
            # (7) CEA SERVICE STARTS IN 2024. No sentence may deny CEA service or
            # charges for the whole of 2024, and seasonal coverage is billed days.
            if _NO_CEA_323.search(sentence) and re.search(
                    r"\bin 2024\b|\b2024 CCA rate\b|CEA's 2024", sentence):
                flag("CEA service denied for all of 2024", name, sentence)
            if name != "report-template.html" and _STALE_SEASONS_323.search(sentence) \
                    and re.search(r"Direction|days|sample", sentence):
                flag("seasons counted without their billed days", name, sentence)
    if min(bounds["CCA"]).year != 2024:
        failures = [f for f in failures if not f.startswith("CEA service denied")]
    if not all(e < min(bounds["CCA"]) for e in bounds["bundled"]):
        failures.append("same-date: a bundled period does not end before CEA service starts")

    index, technical, readme = texts["index.html"], texts["TECHNICAL.md"], texts["README.md"]
    flat = lambda text: re.sub(r"\s+", " ", htmlmod.unescape(re.sub(r"<[^>]+>", "", text)))
    index_flat, technical_flat = flat(index), re.sub(r"\s+", " ", technical)

    # (1) positive: the page states the measured credit and the unknown bundled one.
    credit = f"−${abs(a['excluded_net_export_cca_credit_usd']):,.2f}"
    for needle in (f"Their actual CEA credit is {credit}. That amount is CEA's side alone",
                   "The bundled credit for the same exports is not determined",
                   f"The CCA credited ${abs(a['excluded_net_export_cca_credit_usd']):,.2f} on "
                   f"{a['excluded_net_export_cells']} excluded net-export cells. The bundled "
                   "credit for them is not determined"):
        if needle not in index_flat:
            failures.append(f"one-sided credit: index.html does not state {needle!r}")

    # (2) positive: the marked ladder row is an assumed scenario with the rung's figures.
    rung = DISPATCH["escalation_published_pw3_post_behavior"]["8%"]
    row = (f'<tr class="win"><td>8%/yr (assumed scenario)</td><td>{rung["payback"]:.1f} yr</td>'
           f'<td>+${rung["npv10"]:,.0f}</td></tr>')
    if row not in index:
        failures.append(f"escalation: index.html does not carry the ladder row {row!r}")
    if "{{ESCALATION_HISTORICAL}}/yr (assumed scenario)</td>" not in texts["report-template.html"]:
        failures.append("escalation: the template's ladder row is not labelled an assumed scenario")
    for name in ("index.html", "report-template.html"):
        for label in re.findall(r"<td>[^<]*%/yr \(([^)]*)\)</td>", texts[name]):
            if label != "assumed scenario":
                failures.append(f"escalation: {name} labels a ladder row {label!r}")

    # (3) positive: the README row names both price sources.
    row = [ln for ln in readme.splitlines() if ln.startswith("| `data/cca_bundled_counterfactual.json`")]
    if len(row) != 1 or "printed on the same statement" not in row[0] \
            or "the flat rate CEA charged later" not in row[0]:
        failures.append("same-date: README's artifact row does not name Direction A's "
                        "same-statement comparison and Direction B's later CEA rate")

    # (4) THE METHODOLOGY SENTENCE FOLLOWS THE ARTIFACT. It says which checks
    # winter passes and how many of its three growth intervals include zero.
    winter = spread["winter"]
    zero_in = [not winter["excludes_zero"], not winter["post_break"]["excludes_zero"],
               not winter["post_break"]["excludes_zero_selection_adjusted"]]
    para = [p for p in re.findall(r"<p\b[^>]*>(.*?)</p>", index, re.S)
            if p.startswith("The pre-fit adequacy rule")]
    if len(para) != 1:
        failures.append(f"adequacy: {len(para)} paragraphs open 'The pre-fit adequacy rule'")
    else:
        para = flat(para[0])
        cells_ok = all(winter["cells_adequate"].values())
        if ("In winter, both cells pass the adequacy rule." in para) != cells_ok:
            failures.append(f"adequacy: winter's cells adequate = {winter['cells_adequate']}, "
                            "and the methodology paragraph does not say that")
        all_three = ("All three winter growth intervals include zero: the full window, the "
                     "fit after the step, and that fit after the selection adjustment.")
        if (all_three in para) != all(zero_in):
            failures.append(f"adequacy: winter's intervals include zero = {zero_in} (full, "
                            "post-break, selection-adjusted), and the paragraph does not say that")
        for wrong in ("passes the first checks", "fails the last", "fails only"):
            if wrong in para:
                failures.append(f"adequacy: the paragraph says winter {wrong!r}")
        if not all(zero_in) and re.search(r"winter growth intervals include zero", para):
            failures.append("adequacy: the paragraph says intervals include zero that exclude it")
        # EVERY zero statement in the paragraph is one this check owns (issue
        # #324): the two sentences of the rule, and the result sentence the
        # artifact supports. A further one ("Both intervals exclude zero.")
        # after the correct result is refused whatever it says.
        owned = {"A spread-growth claim needs both cells to pass that rule and the "
                 "full-window 95% interval to exclude zero.",
                 "Its interval must exclude zero after adjustment for that selection."}
        if all(zero_in):
            owned.add(all_three)
        for sentence in _SENTENCE_BREAK_321.split(para):
            if sentence not in owned and (_BLANKET_ZERO_323.search(sentence) or re.search(
                    r"\b(?:includ\w+|exclud\w+|rul\w+ out|contain\w*)\b[^.]*"
                    r"\b(?:zero|no growth)\b", sentence, re.I)):
                failures.append("adequacy: the methodology paragraph makes a zero statement "
                                f"that no artifact check owns: {sentence!r}")
    template = texts["report-template.html"]
    for field in ("excludes_zero", "post_break.excludes_zero",
                  "post_break.excludes_zero_selection_adjusted"):
        if f"({field})" not in template:
            failures.append(f"adequacy: the template does not ask for {field}")
    if re.search(r"that one correction|apparently solid winter trend", template):
        failures.append("adequacy: the template attributes the result to the selection "
                        "adjustment alone")

    # (5) CELL COUNTS ARE (part, whole) PAIRS OF ONE DIRECTION. Direction A:
    # priced + absent + carried + mixed. Direction B: priced + excluded.
    a_total = (a["priced_cells"] + a["excluded_absent_cells"]
               + a["excluded_carried_export_cells"] + a["excluded_mixed_sign_cells"])
    b_total = b["priced_cells"] + b["excluded_net_export_cells"]
    allowed = {(n, a_total) for n in (a["priced_cells"], a["excluded_absent_cells"],
                                       a["excluded_carried_export_cells"],
                                       a["excluded_mixed_sign_cells"],
                                       a["excluded_net_export_cells"])}
    allowed |= {(b["priced_cells"], b_total), (b["excluded_net_export_cells"], b_total)}
    section = technical_flat[technical_flat.index("### 3.21 "):technical_flat.index("### 3.22 ")]
    s10 = index_flat[index_flat.index("10 · Actual bills"):index_flat.index("11 · ")]
    for name, text in (("TECHNICAL.md §3.21", section), ("index.html §10", s10)):
        for m in _CELL_COUNT_323.finditer(text):
            if (int(m.group(1)), int(m.group(2))) not in allowed:
                failures.append(f"cell counts: {name}: {m.group(0)!r} is not a count of a "
                                f"direction's cells over that direction's total "
                                f"(A {a_total}, B {b_total})")
    needle = (f"of {b_total} cells, {b['priced_cells']} are priced and "
              f"{b['excluded_net_export_cells']} are excluded as net exports")
    if needle not in section:
        failures.append(f"cell counts: TECHNICAL.md §3.21 does not state {needle!r}")
    if f"on {b['priced_cells']} priced cells" not in s10:
        failures.append(f"cell counts: index.html §10 does not state Direction B's "
                        f"{b['priced_cells']} priced cells")

    # (6) A RATE BELONGS TO THE STATEMENTS THAT EVIDENCE IT. A summer on-peak
    # generation rate that only bundled statements charged is not part of the
    # CCA statements' printed-comparison series.
    direct = [r for r in vintages if r["season"] == "summer" and r["tou_period"] == "on_peak"
              and r["evidence"] == "direct" and r["section"].startswith("generation")]
    charged = {r["rate_per_kwh"] for r in direct if r["section"] == "generation"}
    printed = [r["comparison_rate_per_kwh"]
               for r in sorted(direct, key=lambda r: r["vintage_start"])
               if r["section"] == "generation_printed_comparison"]
    charged_only = charged - set(printed)
    for name, sents in sentences.items():
        for sentence in sents:
            for rate in charged_only:
                if rate in sentence or rate.lstrip("0") in sentence.replace("0.", "."):
                    if not ("bundled" in sentence and "charged" in sentence):
                        flag("a bundled-charged rate without its source", name, sentence)
            for m in _RATE_CHAIN_323.finditer(sentence):
                if m.group(1) in charged_only or ("0" + m.group(1)) in charged_only:
                    flag("a CCA-era rate series headed by a bundled-charged rate", name, sentence)
    series = " → ".join(dict.fromkeys(printed))
    if f"(summer on-peak {series})" not in technical_flat:
        failures.append(f"rate series: TECHNICAL.md does not give the CCA statements' printed "
                        f"comparison series {series}")

    # (7) positive: TECHNICAL.md gives both directions' billed days per season.
    for prov in ("CCA", "bundled"):
        if _season_phrase_323(counts[prov]) not in technical_flat:
            failures.append(f"seasons: TECHNICAL.md does not state "
                            f"{_season_phrase_323(counts[prov])!r}")

    # (8) N DISTINCT LEVELS HOLD N - 1 CHANGES, AND A BREAK DATE IS A MIDPOINT.
    # The artifact counts distinct spread levels and dates a step at the
    # midpoint of the first segment at the new level.
    start = index.index('<h3 id="spreadesc">')
    spread_html = index[start:index.index("<h3", start + 10)]
    spread_text = flat(spread_html)
    for m in _COUNTED_CHANGES_323.finditer(spread_text):
        failures.append(f"spread levels: §13 counts {m.group(0)!r}; the artifact counts "
                        "distinct levels")
    # The methodology paragraph names the unit of the fit; it must be the level.
    for m in re.finditer(r"counts (?:each )?distinct (?:rate )?changes?\b", flat(index), re.I):
        failures.append(f"spread levels: the page says the fit {m.group(0)!r}; the "
                        "artifact counts distinct spread levels")
    # The unit statement must stand in the sentence that describes the fit, not
    # anywhere on the page: the same sentence names the logarithm of the spread.
    # It is looked for in the methodology item that states the adequacy rule,
    # where it opens the paragraph after that rule (issue #324). The same words
    # anywhere else on the page do not describe the fit.
    unit = "The fit counts consecutive prints at the same spread level once and uses the logarithm"
    item = re.search(r"<li>(?:(?!</li>).)*?<p>The pre-fit adequacy rule(?:(?!</li>).)*</li>",
                     index, re.S)
    if item is None or not re.search(r"<p>" + re.escape(unit), item.group(0)):
        failures.append("spread levels: the methodology sentence about the fit no longer "
                        f"reads {unit!r} in the item that states the adequacy rule")
    pill = f"estimated · {spread['winter']['n_independent']} distinct winter spread levels"
    if pill not in spread_text:
        failures.append(f"spread levels: §13's pill is not {pill!r}")
    # The template's heading carries the same pill class and label (issue
    # #324): "estimated", through the token that counts the winter levels.
    template_pill = ('<span class="pill r">estimated · {{SPREAD_WINTER_EVIDENCE}}</span></h3>')
    heading = re.search(r'<h3 id="spreadesc">.*?</h3>', texts["report-template.html"], re.S)
    if heading is None or template_pill not in heading.group(0) \
            or heading.group(0).count('class="pill') != 1:
        failures.append("spread levels: the template's §13 heading does not carry the one "
                        f"pill {template_pill!r}")
    if f'<span class="pill r">{pill}</span></h3>' not in spread_html:
        failures.append(f"spread levels: §13's heading pill is not the estimated pill {pill!r}")
    for season, opening in (("winter", "Winter's full-window fit"),
                            ("summer", "Summer's full-window trend")):
        fit = spread[season]
        para = [p for p in _spread_paragraphs_323(index) if p.startswith(opening)]
        if len(para) != 1:
            failures.append(f"spread levels: {season} paragraph not found")
            continue
        para = para[0]
        want = [f"over {_WORD_323[fit['post_break']['distinct_levels']]} distinct levels"]
        if season == "winter":
            want.append(f"Across {_WORD_323[fit['n_independent']]} distinct spread levels")
        for needle in want:
            if needle not in para:
                failures.append(f"spread levels: {season} paragraph does not say {needle!r}")
        day = dt.date.fromisoformat(fit["post_break"]["break_date"])
        printed_day = f"{day:%B} {day.day}, {day.year}"
        cited = [s for s in _SENTENCE_BREAK_321.split(para) if printed_day in s]
        if not cited:
            failures.append(f"break date: {season} paragraph does not give {printed_day}")
        for sentence in cited:
            if "midpoint" not in sentence:
                failures.append(f"break date: {printed_day} is a segment midpoint, and this "
                                f"sentence does not say so: {sentence!r}")
        starts = {r["vintage_start"] for r in vintages
                  if r["section"] == "delivery" and r["season"] == season}
        assert fit["post_break"]["break_date"] not in starts, (
            f"{season}: the break date is a tariff vintage start; 'midpoint' no longer fits")
    if '("n_independent", "distinct spread levels")' not in (
            ROOT / "analysis" / "report_tokens.py").read_text():
        failures.append("spread levels: the spread-trend token does not call n_independent "
                        "distinct spread levels")
    return failures


def case_review_323_claim_classes_follow_their_artifacts():
    """Eight classes of claim from the issue #323 review, each scanned across
    index.html, report-template.html, README.md, TECHNICAL.md, GLOSSARY.md,
    reusable-prompt.md and research/*.md, and each mutated back to the reviewed
    wording to prove that the scan fails on it."""
    texts = _doc_texts_323()
    failures = _claim_class_failures_323(texts)
    assert not failures, "issue #323 claim classes:\n  " + "\n  ".join(failures)

    def must_fail(name, old, new, needle):
        assert texts[name].count(old) >= 1, f"{name} no longer carries {old[:60]!r}"
        mutant = dict(texts, **{name: texts[name].replace(old, new, 1)})
        got = _claim_class_failures_323(mutant)
        assert any(needle in f for f in got), (
            f"the scan passed with {new[:80]!r} in {name}: {got}")

    mutations = (
        ("index.html", "The CCA credited $338.87 on 14 excluded net-export cells.",
         "A materially larger, unpriced net-export effect leaves the answer open.",
         "one-sided credit sized"),
        ("index.html", "Their actual CEA credit is −$338.87.",
         "Their actual CEA credit is −$338.87, 16.3 times the absolute size of the "
         "priced-cell difference.", "one-sided credit sized"),
        ("TECHNICAL.md", "a real CEA credit of −$338.87 on the household's own bills.",
         "a real CEA credit of −$338.87 on the household's own bills, 16.3× the absolute "
         "size of the −$20.77 priced-cell delta.", "one-sided credit sized"),
        ("index.html", "8%/yr (assumed scenario)", "8%/yr (historical index illustration)",
         "escalation: index.html"),
        ("report-template.html", "/yr (assumed scenario)", "/yr (≈ recent history)",
         "escalation: the template"),
        ("index.html", "Its escalation range is an assumption, as each row of the table is;",
         "At the cited recent 8 to 10% escalation trajectory, every tested variant has "
         "positive NPV;", "escalation presented as recent or historical"),
        ("index.html", "The fit counts consecutive prints at the same spread level once and",
         "The fit counts each level once per billing statement and",
         "spread levels: the methodology sentence"),
        # The same claim beside a file path, and beside an unrelated negation.
        ("index.html", "Its escalation range is an assumption, as each row of the table is;",
         "At the cited recent 8 to 10% escalation trajectory "
         "(<code>data/battery_dispatch_policies.json</code>), every tested variant has "
         "positive NPV;", "escalation presented as recent or historical"),
        ("index.html", "Its escalation range is an assumption, as each row of the table is;",
         "At the cited recent 8 to 10% escalation trajectory, every tested variant has "
         "positive NPV and the fixed charge is not included;",
         "escalation presented as recent or historical"),
        # A sentence that names Direction A and still claims a same-date price
        # for Direction B.
        ("README.md", "Two repricings that test whether switching to the CCA was a net win",
         "Direction A and Direction B each reprice a period at the other provider's "
         "same-date printed rate. They test whether switching to the CCA was a net win",
         "same-date pricing claimed for Direction B"),
        # A zero statement added after the correct methodology sentence.
        ("index.html", "and that fit after the selection adjustment.</p>",
         "and that fit after the selection adjustment. Both intervals exclude zero.</p>",
         "adequacy: the methodology paragraph makes a zero statement"),
        ("index.html", "and that fit after the selection adjustment.</p>",
         "and that fit after the selection adjustment. The adjusted interval rules out no "
         "growth.</p>", "adequacy: the methodology paragraph makes a zero statement"),
        ("GLOSSARY.md", "Each escalation rate that a payback scenario in this report applies is assumed;",
         "SDG&E's recent escalation has run in the high single digits per year;",
         "escalation presented as recent or historical"),
        ("README.md", "Two repricings that test whether switching to the CCA was a net win",
         "Two-directional repricing of every CCA-era and bundled-era billing period against "
         "the other provider's own same-date printed rate. It tests the switch",
         "same-date pricing claimed for Direction B"),
        ("TECHNICAL.md", "This script reprices in two directions, and the two do not share",
         "This script pairs that with what the other provider would have cost on the same "
         "dates and the same usage, in both directions. They do not share",
         "same-date pricing claimed for Direction B"),
        ("index.html", "In winter, both cells pass the adequacy rule. All three winter growth "
         "intervals include zero: the full window, the fit after the step, and that fit after "
         "the selection adjustment.", "Winter passes the first checks but fails the last.",
         "adequacy:"),
        ("index.html", "All three winter growth intervals include zero: the full window, the "
         "fit after the step, and that fit after the selection adjustment.",
         "Only the selection-adjusted winter interval includes zero.", "adequacy:"),
        ("index.html", "In winter, both cells pass the adequacy rule. ", "", "adequacy:"),
        ("report-template.html", "Attribute a \"not determined\" result to the",
         "On this household's corpus that one correction is what turns an apparently solid "
         "winter trend into \"not determined\". Attribute a result to the", "adequacy: the template"),
        ("TECHNICAL.md", "of 27 cells, 17 are priced and 10 are excluded as net exports",
         "10 of 17 cells excluded as net exports", "cell counts:"),
        ("TECHNICAL.md", "(summer on-peak 0.40592 → 0.47019 → 0.48396)",
         "(summer on-peak 0.38826 → 0.40592 → 0.47019 → 0.48396)", "rate series"),
        ("TECHNICAL.md", "0.38826 is the summer on-peak rate SDG&E charged on the 2024 "
         "bundled statements", "0.38826 is the first summer on-peak rate on the 23 CCA "
         "statements", "a bundled-charged rate without its source"),
        ("TECHNICAL.md", "CEA did not serve this household during the bundled periods "
         "(its service", "CEA did not serve this household in 2024 (its service",
         "CEA service denied for all of 2024"),
        ("index.html", "CEA did not serve the household during the bundled periods, so",
         "It has no 2024 CCA rate to anchor the comparison, so",
         "CEA service denied for all of 2024"),
        ("TECHNICAL.md", "(billed days: two summers of 153 and 153 days and three winters of "
         "156, 212 and 25 days, vs", "(two summers and two winters of days, vs", "seasons"),
        ("index.html", "estimated · 6 distinct winter spread levels",
         "estimated · 6 winter rate changes", "spread levels"),
        ("index.html", '<span class="pill r">estimated · 6 distinct winter spread levels',
         '<span class="pill g">measured · 6 distinct winter spread levels',
         "spread levels: §13's heading pill"),
        ("report-template.html", '<span class="pill r">estimated · {{SPREAD_WINTER_EVIDENCE}}',
         '<span class="pill g">measured · {{SPREAD_OBSERVATION_COUNT}}',
         "spread levels: the template's §13 heading"),
        ("index.html", "Across six distinct spread levels", "Across six independent rate changes",
         "spread levels"),
        ("index.html", "over four distinct levels", "over three remaining changes",
         "spread levels"),
        ("index.html", "The study dates the step at February 14, 2025, the midpoint of the "
         "first rate segment at the new level.", "The step fell on February 14, 2025.",
         "break date"),
    )
    for mutation in mutations:
        must_fail(*mutation)
    # The fit's unit sentence moved out of the methodology item to another part
    # of the page: the words are still on the page, and the item no longer
    # states the unit.
    unit = ("The fit counts consecutive prints at the same spread level once and uses the "
            "logarithm of the spread, so estimated growth matches compounded growth. ")
    index = texts["index.html"]
    assert index.count("<p>" + unit) == 1, "the fit's unit sentence does not open its paragraph"
    moved = index.replace("<p>" + unit, "<p>").replace("</body>", f"<p>{unit}</p></body>")
    assert unit in moved
    got = _claim_class_failures_323(dict(texts, **{"index.html": moved}))
    assert any("spread levels: the methodology sentence" in f for f in got), (
        f"the scan passed with the fit's unit sentence moved out of its item: {got}")
    return (f"8 claim classes scanned over {len(texts)} files hold: the excluded credit is one "
            "side, no escalation rate is called recent or historical, Direction B claims no "
            "same-date price, the winter adequacy sentence and Direction B's cell counts and "
            "the rate series follow their artifacts, seasons carry billed days, and spread "
            f"levels and break midpoints are named as such; {len(mutations) + 1} reviewed "
            "wordings each fail")


CASES.append(case_review_323_claim_classes_follow_their_artifacts)


# THE VINTAGE EFFECT IS COMPARED ON ITS OWN CELLS (issue #324). The provider/vintage
# split exists only for the priced cells that have a vintage baseline, so a sentence
# that sets the vintage effect against a provider effect "on the same" cells or sample
# must print the provider effect of those cells
# (identity_check.shared_subset_provider_usd) and name them. The provider effect over
# all priced cells (provider_effect_usd) follows in its own sentence, named as all
# cells. The two differ in calculation as well as in cell set: the first is kWh times
# a rate difference and the second is billed CCA dollars less bundled comparison
# dollars. Each sentence must carry its label ("rate-based", "billed"), so the text
# cannot present the second as the first on more cells.
_SAME_CELLS_324 = re.compile(
    r"(?P<mid>[^$]{0,200}?)(?P<provider>[−-]?\$[\d,]+\.\d\d)(?P<tail>[^$]{0,40}?)\bsame\s+"
    r"(?P<noun>\w+)", re.S)
_ALL_CELLS_324 = re.compile(
    r"\b[Aa]ll\s+(?:priced\s+)?Direction[- ]A\s+(?:priced\s+)?cells\b[^$]{0,90}?"
    r"(?P<provider>[−-]?\$[\d,]+\.\d\d)", re.S)


def _signed_money_324(value):
    return f"{'−' if value < 0 else ''}${abs(value):,.2f}"


def _vintage_comparison_failures_324(texts):
    """(failures, sites) for every place a document sets the vintage effect against
    a provider effect on "the same" sample."""
    pv = json.loads((ROOT / "data" / "cca_bundled_counterfactual.json").read_text())[
        "provider_vs_vintage_split"]
    vintage = _signed_money_324(pv["vintage_effect_usd"])
    shared = _signed_money_324(pv["identity_check"]["shared_subset_provider_usd"])
    every = _signed_money_324(pv["provider_effect_usd"])
    assert shared != every, "the two provider figures are equal; this check cannot tell them apart"
    failures, sites = [], 0
    for name, text in texts.items():
        for hit in re.finditer(re.escape(vintage), text):
            m = _SAME_CELLS_324.match(text, hit.end())
            if not m:
                continue
            sites += 1
            where = f"{name}: {' '.join(text[hit.start():m.end()].split())!r}"
            if m["provider"] != shared:
                failures.append(f"prints {m['provider']} as the provider effect on the cells "
                                f"the vintage effect covers; the artifact gives {shared}: {where}")
            if m["noun"] != "cells" or "vintage baseline" not in m["mid"]:
                failures.append("does not name the cells that have a vintage baseline as "
                                f"the sample both figures cover: {where}")
            if not re.search(r"\brate-based\s+provider\b", m["mid"]):
                failures.append("does not label the provider effect on those cells as "
                                f"rate-based: {where}")
            after = _ALL_CELLS_324.search(text, m.end(), m.end() + 500)
            if not after or after["provider"] != every:
                failures.append(f"is not followed by the provider effect over all priced "
                                f"cells ({every}), named as all cells: {where}")
            elif not re.search(r"\bbilled\b", after[0]):
                failures.append("does not label the provider effect over all priced cells "
                                f"as a billed-dollar figure: {where}")
    return failures, sites


def case_vintage_effect_is_compared_with_the_provider_effect_on_its_own_cells():
    names = ("index.html", "report-template.html", "TECHNICAL.md", "README.md", "GLOSSARY.md")
    texts = {n: (ROOT / n).read_text() for n in names}
    failures, sites = _vintage_comparison_failures_324(texts)
    assert not failures, "\n  " + "\n  ".join(failures)
    per_file = {n: _vintage_comparison_failures_324({n: texts[n]})[1] for n in names}
    assert per_file["index.html"] == 1 and per_file["TECHNICAL.md"] == 1, per_file

    # Hand figures from the artifact as committed: vintage $377.60 and provider
    # -$18.16 on the cells with a vintage baseline; provider -$20.77 on all cells.
    mutants = (
        ("index.html", "provider difference of −$18.16 on the same cells",
         "provider difference of −$20.77 on the same cells"),
        ("index.html", "provider difference of −$18.16 on the same cells",
         "provider difference of −$18.16 on the same sample"),
        ("index.html", "across the Direction A cells that have a vintage baseline, against",
         "across Direction A, against"),
        ("index.html", "the provider difference in billed CCA dollars is −$20.77.",
         "the provider difference in billed CCA dollars is −$18.16."),
        ("index.html", " Across all priced Direction A cells, the provider difference in "
         "billed CCA dollars is −$20.77.", ""),
        # The labels: without them the second figure reads as the first on more cells.
        ("index.html", "against a rate-based provider difference of",
         "against a provider difference of"),
        ("index.html", "the provider difference in billed CCA dollars is −$20.77.",
         "the provider difference is −$20.77."),
        ("TECHNICAL.md", "a rate-based provider effect of −$18.16 over the same\ncells",
         "a rate-based provider effect of −$20.77 over the same\ncells"),
        ("TECHNICAL.md", "a rate-based provider effect of −$18.16 over the same\ncells",
         "a rate-based provider effect of −$20.77 over the same sample (−$18.16 on the "
         "cells that\nhave a vintage baseline)"),
        ("TECHNICAL.md", "the billed-dollar provider effect is −$20.77 (",
         "the billed-dollar provider effect is −$21.77 ("),
        ("TECHNICAL.md", "against a rate-based provider effect of −$18.16",
         "against a provider effect of −$18.16"),
        ("TECHNICAL.md", "the billed-dollar provider effect is −$20.77 (",
         "the provider effect is −$20.77 ("),
    )
    for name, old, new in mutants:
        assert texts[name].count(old) == 1, f"mutation site is not unique in {name}: {old!r}"
        got, _ = _vintage_comparison_failures_324({name: texts[name].replace(old, new)})
        assert got, f"{name} passed with {old!r} changed to {new!r}"
    return (f"{sites} sentences set the vintage effect against a provider effect on the same "
            "cells; each prints the artifact's shared-subset figure, names the cells that "
            "have a vintage baseline, and is followed by the all-cells figure; "
            f"{len(mutants)} mutants fail")


CASES.append(case_vintage_effect_is_compared_with_the_provider_effect_on_its_own_cells)


def main():
    if "--limit-inventory" in sys.argv[1:]:
        print(_limit_inventory_text_321(HTML))
        return 0
    if "--figure-order" in sys.argv[1:]:
        print("\n".join(_figure_order_lines_321(HTML)))
        return 0
    if "--figure-inventory" in sys.argv[1:]:
        print(_figure_inventory_text_321(HTML))
        return 0
    ran = skipped = failures = 0
    skipped_names = []
    for case in CASES:
        try:
            print(f"PASS  {case()}")
            ran += 1
        # BEFORE suite_runner.CASE_FAILURES, which catches Exception: a skip is
        # not a failure, and this ordering is the whole fix.
        except SkipCase as e:
            print(f"SKIP  {case.__name__} ({e})")
            skipped_names.append(case.__name__)
            skipped += 1
        except suite_runner.CASE_FAILURES as e:  # noqa: BLE001
            suite_runner.report_case_failure(case, e)
            failures += 1
    tail = f", {skipped} skipped" if skipped else ""
    print(f"\n{ran}/{len(CASES)} passed{tail}")
    # NAME WHAT WENT UNPROVEN. This suite turns content checks into skips when
    # the artifact they read does not apply, so a green line alone no longer
    # means the report was fully checked: a tree carrying the not-applicable
    # stubs -- a fork's regeneration, an older branch, a run against the wrong
    # household.yaml -- would silently stop checking those sections and still
    # exit 0. test_private_egress.py hit exactly that (#186) and answered it
    # with a banner; this is the same answer.
    if skipped_names:
        print(f"\nNOT CHECKED ({len(skipped_names)}), because the artifacts they "
              "read do not apply to this household:")
        for name in skipped_names:
            print(f"  - {name}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
