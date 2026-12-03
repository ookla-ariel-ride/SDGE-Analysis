#!/usr/bin/env python3
"""Corpus-consistency gate (issue #321, finding 7): a PARTIAL bill-corpus refresh
must fail loudly.

WHAT THIS EXISTS TO STOP. analysis/parse_bills.py rewrites seven bill artifacts
when new statements are staged. Everything downstream -- the rate timeline, the
CCA extraction, the decompositions, the gas studies, and the sentences in
README.md / TECHNICAL.md / index.html that state how large the corpus is -- is
regenerated or edited by other steps. Run only the first step and the tree says
two things at once: the bill artifacts describe N+2 statements and the rest of
the publication still describes N. Before this suite no single check compared
them: each downstream suite either needs the private archive (so CI skips its
regeneration half) or pins the corpus size as a literal that agrees with the
STALE artifact it sits next to.

THE AUTHORITY. data/bill_corpus_boundary.json is the corpus manifest: statements
published, statement-date span, service-period span, and the gas equivalents. It
records no electric PERIOD count, no day total and no provider split, so those
are taken from data/bill_periods_electric.csv after the CSV itself has been
checked against the manifest. Every expectation below is derived from those two,
never from a literal: a complete refresh needs no edit here.

THE MANIFEST IS CHECKED AGAINST ITSELF TOO (issue #321, round 2). Every count and
date the manifest records is tied to another committed file or to another
manifest field: the export record to the published set, the window-coverage block
to data/behavior_rebuild.json and the period CSV, the gas presence check to
SUMMARY_STATEMENTS_GAS in analysis/parse_bills.py. A manifest leaf that nothing
recomputes is a figure this gate would let drift, so a generated case mutates
EVERY numeric and date leaf, one at a time, and fails if the checker stays silent.

EVERY CORPUS CLAIM IS EITHER RULED OR EXEMPT, BY CENSUS. check_census() searches
README.md, TECHNICAL.md and index.html for every occurrence of a current corpus
count next to "statement/period/bill/PDF", of a corpus day total next to "day",
and of a manifest span date in five formats. Each hit must fall inside a
PROSE_RULES match or inside a CENSUS_EXEMPT match that says what the number is
and why it is not a corpus claim. LIMIT: the census finds a claim by its CURRENT
value. A new sentence that states a wrong corpus size from the start is found
only if its wording matches an existing rule.

PUBLIC INPUTS ONLY. Reads tracked, de-identified files; needs no private archive
and runs in CI. Every check is a function of a root path, so the negative cases
run the same code on a synthetic stale tree built in a tempdir from the committed
files (no private value is involved: the two appended statements are copies of
the last committed rows with shifted dates).

Run from the repo root:  ./.venv/bin/python analysis/test_corpus_consistency.py
"""
import ast
import csv
import datetime as dt
import json
import pathlib
import re
import shutil
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "analysis"))
import suite_runner  # noqa: E402

MANIFEST = "data/bill_corpus_boundary.json"
BILL_ARTIFACTS = ("bill_corpus_boundary.json", "bill_periods_electric.csv",
                  "bill_tou_detail.csv", "bill_periods_gas.csv",
                  "bill_gas_detail.csv")

# ---------------------------------------------------------------------------
# Classification of every generator that reads the bill corpus. The sweep case
# at the bottom fails when a script reads a bill artifact and is not named here,
# so a new consumer cannot join the corpus without being classified.
# ---------------------------------------------------------------------------

# (i) Artifacts that span the WHOLE corpus and record their own extent. Each id
# is checked against the manifest by check_downstream().
WHOLE_CORPUS = {
    "rates_history.py": ("rate_rebilling_residuals.csv:periods",
                         "rate_vintages.csv:span"),
    "cca_rate_extraction.py": ("cca_generation_rates.csv:periods",),
    "cca_bundled_counterfactual.py": ("cca_bundled_counterfactual.json:extent",),
    "bill_decomposition.py": ("bill_decomposition.json:statements",),
    "irreducible_bill.py": ("irreducible_bill.json:periods",),
    "tou_spread.py": ("tou_spread.json:rows",),
    "tou_audit.py": ("tou_audit_summary.json:coverage",),
    "nbc_bill_reconciliation.py": ("nbc_bill_reconciliation.json:periods",),
    "heat_pump_conversion.py": ("heat_pump_conversion.json:gas-statements",),
    "all_electric_endgame.py": ("all_electric_endgame.json:gas-regression",),
}

# (i-b) Whole-corpus outputs that record NO extent of their own. Listed so the
# gap is visible. Each is covered only indirectly, as stated.
NO_EXTENT_RECORDED = {
    "tou_spread.json:window": (
        "window.first/last are mid-dates of the first and last PRICED rate "
        "segment, not corpus ends, so they cannot be compared with the manifest. "
        "Covered indirectly by tou_spread.json:rows (inputs.rows_total)."),
    "rate_vintages.csv:statement-count": (
        "the timeline records vintage dates only, no statement or period count. "
        "Covered by rate_vintages.csv:span and by its sibling artifact "
        "rate_rebilling_residuals.csv:periods, written in the same run."),
    "tou_audit.csv": (
        "one row per audited bucket, limited to the periods the interval export "
        "covers; it names no skipped period. The whole-corpus accounting lives in "
        "tou_audit_summary.json:coverage."),
    "report_tokens.py (no artifact)": (
        "a library: it resolves report tokens from the artifacts at build time "
        "and writes nothing. Its rendered output is checked by the prose rules "
        "below (index.html:spread-count)."),
}

# (ii) Artifacts pinned to a FIXED audit window. They must NOT move with the
# corpus, so no extent equality is asserted; check_fixed_window() asserts only
# that each still sits inside the published corpus.
FIXED_WINDOW = {
    "parse_bills.py": (
        "writes the corpus itself, plus electric_bill_summary.csv and "
        "gas_bill_summary.csv: the 12-statement annual summaries, pinned by "
        "SUMMARY_STATEMENTS_* in parse_bills.py"),
    "reprice_by_vintage.py": "the 13-period annual bill audit (meta.bill_window)",
    "gross_import_decomposition.py": "two named statements, 2024 vs 2026",
    "nem3_grandfathering.py": "reads electric_bill_summary.csv as context only",
    "package_results.py": (
        "names electric_bill_summary.csv only in a comment that says where "
        "behavior_rebuild.json's audited actual comes from; reads no bill "
        "artifact at run time. Classified so the sweep below stays green whether "
        "or not that comment is present"),
    "behavior_rebuild.py": (
        "cites the 13-period annual summary (electric_bill_summary.csv) as a "
        "labeled constant; reads no bill artifact at run time. Classified so "
        "the sweep below stays green whether or not that citation is present"),
}

DATE = r"[A-Z][a-z]+ \d{1,2}, \d{4}"
ISO = r"\d{4}-\d\d-\d\d"

# Sentences that state the corpus size or span.
# (id, file, pattern, {group: fact}[, options]).
# A space in a pattern matches any whitespace run, so a re-wrapped line still
# matches; a sentence that no longer matches at all is itself a failure. A rule may
# match several sentences: every match is checked. Options:
#   optional  the rule may match nothing (a sentence the page need not carry);
#   example   a sentence with {group} slots, injected by the mutation case when an
#             optional rule has no match in the committed text.
_T, _I, _R = "TECHNICAL.md", "index.html", "README.md"
PROSE_RULES = (
    ("README.md:corpus-sentence", _R,
     rf"The broader bill corpus contains (?P<n>\d+) electric statements, dated "
     rf"(?P<s1>{DATE})[–-](?P<s2>{DATE}), covering service from "
     rf"(?P<p1>{DATE}) through (?P<p2>{DATE})\.",
     {"n": "e_statements", "s1": "e_stmt_first", "s2": "e_stmt_last",
      "p1": "e_period_first", "p2": "e_period_last"}),
    ("README.md:cca-statements", _R,
     r"(?:from all|from each of the) (?P<n>\d+) (?:CCA-era bill PDFs|statements →)",
     {"n": "cca_statements"}),
    ("TECHNICAL.md:corpus-sentence", _T,
     rf"The broader (?P<n>\d+)-statement electric corpus covers service from "
     rf"(?P<p1>{DATE}) through (?P<p2>{DATE})",
     {"n": "e_statements", "p1": "e_period_first", "p2": "e_period_last"}),
    ("TECHNICAL.md:periods-from-statements", _T,
     r"(?P<periods>\d+) electric periods come from (?P<n>\d+) statements",
     {"periods": "e_periods", "n": "e_statements"}),
    ("TECHNICAL.md:export-reconciliation", _T,
     r"all (?P<n>\d+) statements reconcile to \$0\.00",
     {"n": "e_statements"}),
    ("TECHNICAL.md:current-corpus", _T,
     r"\*\*Current corpus\.\*\* (?P<periods>\d+) electric periods spanning "
     r"(?P<days>[\d,]+) continuous days",
     {"periods": "e_periods", "days": "e_days"}),
    ("TECHNICAL.md:all-electric-periods", _T,
     r"(?:for all|in all|Every one of the|on every one of the) (?P<periods>\d+)"
     r"(?: electric)? periods(?:, so its systematic| in `data/bill_periods_electric"
     r"\.csv`|; the worst observed|\. \*\*Privacy)",
     {"periods": "e_periods"}),
    ("TECHNICAL.md:corpus-start", _T,
     rf"the bill corpus here only starts (?P<p1>{ISO})",
     {"p1": "e_period_first_iso"}),
    ("TECHNICAL.md:cca-heading", _T,
     r"\*\*The (?P<n>\d+) statements, the (?P<periods>\d+) periods\.\*\* "
     r"`data/bill_periods_electric\.csv` carries (?P<rows>\d+) rows with "
     r"`generation_provider == \"CCA\"`, spanning (?P<n2>\d+) distinct statement "
     r"dates",
     {"n": "cca_statements", "periods": "cca_periods", "rows": "cca_periods",
      "n2": "cca_statements"}),
    ("TECHNICAL.md:cca-statement-span", _T,
     r"across all (?P<n>\d+) statements \((?P<m1>[A-Z][a-z]{2} \d{4}) – "
     r"(?P<m2>[A-Z][a-z]{2} \d{4})\)",
     {"n": "cca_statements", "m1": "cca_stmt_first_my", "m2": "cca_stmt_last_my"}),
    ("TECHNICAL.md:cca-statements", _T,
     r"(?:across all|on every one of the|This is what the) (?P<n>\d+) "
     r"(?:CCA-era statement PDFs|statements\. `test_cca|statements on file show)",
     {"n": "cca_statements"}),
    ("TECHNICAL.md:cca-periods", _T,
     r"(?:on every one of the|Direction A — the|in the|of the|Averaged across all) "
     r"(?P<periods>\d+)(?: CCA-era billing periods| CCA periods repriced|"
     r"-period sample that reads| priced periods have| periods, including these)",
     {"periods": "cca_periods"}),
    ("TECHNICAL.md:cca-days", _T,
     r"(?:same-date bundled comparison over the|Direction A's own|same-date bill "
     r"rates,|the full) (?P<days>\d+)(?: days on file|-day sample| days spanning "
     r"two|-day average)",
     {"days": "cca_days"}),
    ("TECHNICAL.md:bundled-periods", _T,
     r"(?:0 of the|Direction B — the) (?P<periods>\d+) bundled(?:-era)? periods",
     {"periods": "bundled_periods"}),
    ("TECHNICAL.md:bundled-days", _T,
     r"(?:flat rate would have billed over the|vs Direction B's) (?P<days>\d+) "
     r"days (?:on file|of one summer)",
     {"days": "bundled_days"}),
    ("TECHNICAL.md:bundled-statement-span", _T,
     rf"bundled-era corpus \((?P<s1>{ISO}) – (?P<s2>{ISO})\)",
     {"s1": "bundled_stmt_first_iso", "s2": "bundled_stmt_last_iso"}),
    ("TECHNICAL.md:gas-periods", _T,
     r"all (?P<periods>\d+) real billed periods",
     {"periods": "gas_periods"}),
    ("index.html:spread-count", _I,
     r"priced cells across (?P<periods>\d+) (?:billing )?periods on "
     r"(?P<n>\d+) statements",
     {"periods": "e_periods", "n": "e_statements"}),
    # STRICT. A date pair that follows "on N statements," reads as the span of
    # those statements, so it must BE the statement-date span. Mid-dates of rate
    # segments belong under index.html:spread-midpoints, labeled as such.
    ("index.html:spread-statement-dates", _I,
     rf"periods on \d+ statements, (?P<s1>{DATE}) to (?P<s2>{DATE})",
     {"s1": "e_stmt_first", "s2": "e_stmt_last"},
     {"optional": True,
      "example": "<p>It has 1 priced cells across 2 periods on 3 statements, "
                 "{s1} to {s2}.</p>"}),
    ("index.html:spread-midpoints", _I,
     rf"[Rr]ate-segment midpoints (?:run|range|span) from (?P<m1>{DATE}) to "
     rf"(?P<m2>{DATE})",
     {"m1": "spread_mid_first", "m2": "spread_mid_last"},
     {"optional": True,
      "example": "<p>Rate-segment midpoints run from {m1} to {m2}.</p>"}),
    ("index.html:deferral-count", _I,
     r"Each of the other (?P<other>\d+) contains a deferral sentence",
     {"other": "e_statements_not_payable"}),
    ("index.html:export-reconciliation", _I,
     r"All (?P<n>\d+) statements reconcile to that export",
     {"n": "e_statements"}),
    ("index.html:corpus-start", _I,
     rf"Statements before (?P<p1>{DATE}) also permit",
     {"p1": "e_period_first"}),
    ("index.html:corpus-start-month", _I,
     r"Before (?P<m>[A-Z][a-z]+ \d{4}), the statement corpus supplies no bill "
     r"evidence",
     {"m": "e_period_first_month"}),
    ("index.html:day-split", _I,
     r"Of (?P<days>[\d,]+) days, (?P<cca>\d+) follow the December 27, 2024 provider "
     r"change and (?P<bundled>\d+) use bundled service",
     {"days": "e_days", "cca": "cca_days", "bundled": "bundled_days"}),
    ("index.html:cca-statements", _I,
     r"CEA's charged rate stayed flat across (?P<n>\d+) statements",
     {"n": "cca_statements"}),
    ("index.html:cca-periods", _I,
     r"(?:statement is one of its|averages|one of Direction A's|of the) "
     r"(?P<periods>\d+) (?:periods\.|CCA-era billing periods on file|<span|"
     r"priced periods)",
     {"periods": "cca_periods"}),
    ("index.html:cca-extent", _I,
     r"(?:<td>|It covers )(?P<periods>\d+) periods(?:,| and) (?P<days>\d+) days"
     r"(?: <span class=\"pill y\">modeled · same-date bill rates|\. Of)",
     {"periods": "cca_periods", "days": "cca_days"}),
    ("index.html:cca-days", _I,
     r"(?:same-date bill rates across|belongs to the) (?P<days>\d+)"
     r"(?: days\.|-day comparison above)",
     {"days": "cca_days"}),
    ("index.html:bundled-extent", _I,
     r"(?:<td>|Direction B prices )(?P<periods>\w+) (?:bundled-era )?periods, "
     r"(?P<days>\d+) days (?:<span class=\"pill y\">modeled</span>|in 2024)",
     {"periods": "bundled_periods", "days": "bundled_days"}),
    ("index.html:gas-regression", _I,
     r"A regression across (?P<periods>\d+) periods",
     {"periods": "gas_periods"}),
)


def _rule(r):
    """(id, file, pattern, groups, options) with options defaulted."""
    return r if len(r) == 5 else r + ({},)


# Census hits that are NOT corpus-size or corpus-span claims.
# (file, pattern, what the figure is and why no rule derives it from the manifest).
# A pattern that matches nothing fails the census: a stale exemption is removed,
# not left to excuse a later sentence.
_ANCHOR = ("names ONE statement, the bundled-era member of the fixed two-statement "
           "comparison (bill_decomposition.py); it is the corpus's first statement "
           "date by coincidence and is not offered as a span")
_TRUE_UP = ("names the two annual-settlement statements; the earlier one is also "
            "the last bundled-era statement date. Two named statements, not a span")
CENSUS_EXEMPT = (
    (_T, rf"exactly one bundled statement,? \(?{ISO}", _ANCHOR),
    (_T, rf"The {ISO} \(bundled\) statement's own", _ANCHOR),
    (_T, rf"\(bundled, {ISO}: \$", _ANCHOR),
    (_T, r"`\d+/\d+/\d+ - \d+/\d+/\d+` \(\d+ days, bundled",
     "the period label of that same anchor statement (section 10's fixed pair); "
     "its first day is the corpus's first service day by coincidence"),
    (_T, rf"the other two, {ISO} and {ISO}, are annual settlements", _TRUE_UP),
    (_I, rf"The single {ISO} vs {ISO} statement pair", _ANCHOR),
    (_I, rf"exactly two statements in this corpus, {DATE} and {DATE}", _TRUE_UP),
    (_I, rf"annual true-up statements dated {DATE} and {DATE}", _TRUE_UP),
)

FILES_READ = (tuple("data/" + n for n in BILL_ARTIFACTS) + (
    "data/rate_rebilling_residuals.csv", "data/rate_vintages.csv",
    "data/cca_generation_rates.csv", "data/cca_bundled_counterfactual.json",
    "data/bill_decomposition.json", "data/irreducible_bill.json",
    "data/tou_spread.json", "data/tou_audit_summary.json",
    "data/nbc_bill_reconciliation.json", "data/heat_pump_conversion.json",
    "data/all_electric_endgame.json", "data/electric_bill_summary.csv",
    "data/behavior_rebuild.json", "analysis/parse_bills.py",
    "README.md", "TECHNICAL.md", "index.html"))


# ---------------------------------------------------------------------------
# Readers
# ---------------------------------------------------------------------------
def _json(root, rel):
    return json.loads((pathlib.Path(root) / rel).read_text())


def _rows(root, rel):
    with open(pathlib.Path(root) / rel, newline="") as f:
        return list(csv.DictReader(f))


def _electric_bounds(label):
    """'5/25/24 - 6/25/24' -> (date, date)."""
    a, z = (dt.datetime.strptime(x.strip(), "%m/%d/%y").date()
            for x in label.split(" - "))
    return a, z


def _gas_bounds(label):
    """'May 25, 2024 - Jun 25, 2024' -> (date, date)."""
    a, z = (dt.datetime.strptime(x.strip(), "%b %d, %Y").date()
            for x in label.split(" - "))
    return a, z


def _prose_date(iso):
    d = dt.date.fromisoformat(iso)
    return f"{d:%B} {d.day}, {d.year}"


def _module_list(root, rel, name):
    """A module-level list of string literals, read without importing the module."""
    for node in ast.parse((pathlib.Path(root) / rel).read_text()).body:
        if isinstance(node, ast.Assign) and any(
                isinstance(x, ast.Name) and x.id == name for x in node.targets):
            return set(ast.literal_eval(node.value))
    raise KeyError(f"{rel} declares no module-level {name}")


_WORDS = {w: str(i) for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve".split())}


def _norm(value):
    """'1,200' -> '1200', 'seven' -> '7'; anything else unchanged."""
    v = value.strip()
    if re.fullmatch(r"\d{1,3}(?:,\d{3})+", v):
        return v.replace(",", "")
    return _WORDS.get(v.lower(), v)


def _pairs(rows):
    return {(r["statement_date"], r["period"]) for r in rows}


def _diff(want, got):
    """A short, bounded description of how two sets differ."""
    missing, extra = sorted(want - got), sorted(got - want)
    return (f"{len(missing)} missing (first: {missing[:2]}), "
            f"{len(extra)} unexpected (first: {extra[:2]})")


def corpus_facts(root):
    """The corpus extent every other check is compared against.

    Counts and spans come from the manifest. The electric period count and the
    provider split are not in the manifest, so they come from
    bill_periods_electric.csv -- which check_bill_artifacts() ties to the manifest.
    """
    m = _json(root, MANIFEST)
    electric = _rows(root, "data/bill_periods_electric.csv")
    gas = _rows(root, "data/bill_periods_gas.csv")
    cca = [r for r in electric if r["generation_provider"] == "CCA"]
    try:
        payable = _json(root, "data/bill_decomposition.json")[
            "billing_mode"]["finding"]["statements_payable"]
        not_payable = str(m["statements_published"] - payable)
    except (OSError, KeyError, TypeError):
        # Reported by check_downstream() under bill_decomposition.json:statements;
        # here it only means the deferral-count sentence cannot be confirmed.
        not_payable = "not determined (bill_decomposition.json unreadable)"
    bundled = [r for r in electric if r["generation_provider"] != "CCA"]
    cca_dates = sorted(r["statement_date"] for r in cca)
    bundled_dates = sorted(r["statement_date"] for r in bundled)
    first = dt.date.fromisoformat(m["published_period_span"][0])
    try:
        w = _json(root, "data/tou_spread.json")["window"]
        mid = (_prose_date(w["first"]), _prose_date(w["last"]))
    except (OSError, KeyError, TypeError, ValueError):
        mid = ("not determined (tou_spread.json window unreadable)",) * 2

    def days(rows):
        return str(sum(int(r["days"]) for r in rows))

    def month_abbr(iso):
        return f"{dt.date.fromisoformat(iso):%b %Y}"

    return {
        "manifest": m,
        "electric_rows": electric,
        "gas_rows": gas,
        "e_days": days(electric),
        "e_period_first_iso": m["published_period_span"][0],
        "e_period_first_month": f"{first:%B %Y}",
        "cca_days": days(cca),
        "cca_stmt_first_my": month_abbr(cca_dates[0]) if cca else "none",
        "cca_stmt_last_my": month_abbr(cca_dates[-1]) if cca else "none",
        "bundled_periods": str(len(bundled)),
        "bundled_days": days(bundled),
        "bundled_stmt_first_iso": bundled_dates[0] if bundled else "none",
        "bundled_stmt_last_iso": bundled_dates[-1] if bundled else "none",
        "gas_statements": str(len({r["statement_date"] for r in gas})),
        "spread_mid_first": mid[0],
        "spread_mid_last": mid[1],
        "e_statements": str(m["statements_published"]),
        "e_stmt_first": _prose_date(m["published_statement_span"][0]),
        "e_stmt_last": _prose_date(m["published_statement_span"][1]),
        "e_period_first": _prose_date(m["published_period_span"][0]),
        "e_period_last": _prose_date(m["published_period_span"][1]),
        "e_periods": str(len(electric)),
        "e_statements_not_payable": not_payable,
        "cca_statements": str(len({r["statement_date"] for r in cca})),
        "cca_periods": str(len(cca)),
        "gas_periods": str(len(gas)),
    }


def _guarded(found, ident, fn):
    """Run one check. A missing key or file is a mismatch, not a crash: an
    artifact that stopped recording its extent must be reported under its id."""
    try:
        for msg in fn() or ():
            found.append(f"[{ident}] {msg}")
    except (KeyError, IndexError, TypeError, ValueError, OSError) as e:
        found.append(f"[{ident}] extent not readable: {type(e).__name__}: {e}")


# ---------------------------------------------------------------------------
# Check 1: the bill artifacts against the manifest
# ---------------------------------------------------------------------------
def check_bill_artifacts(root):
    found = []
    m = _json(root, MANIFEST)

    def manifest_internal():
        want = m["statements_parsed"] - len(m["excluded_statements"])
        if m["statements_published"] != want:
            yield (f"statements_published {m['statements_published']} != "
                   f"statements_parsed {m['statements_parsed']} minus "
                   f"{len(m['excluded_statements'])} excluded")

    def export_record():
        # parse_bills.py publishes exactly the statements the export carries: a PDF
        # with no export row is excluded, an export row with no PDF stops the run.
        # So the export's count and span ARE the published count and span.
        ex = m["export"]
        if ex["statements"] != m["statements_published"]:
            yield (f"export.statements is {ex['statements']}, statements_published "
                   f"is {m['statements_published']}")
        if ex["span"] != m["published_statement_span"]:
            yield (f"export.span is {ex['span']}, published_statement_span is "
                   f"{m['published_statement_span']}")
        for rec in m["excluded_statements"]:
            if ex["span"][0] <= rec["statement_date"] <= ex["span"][1]:
                yield (f"excluded statement {rec['statement_date']} lies inside "
                       f"export.span {ex['span']}")

    def window_coverage():
        # The same pure function parse_bills._window_coverage() computes, from the
        # two committed files it names.
        cov = m["window_coverage"]
        w = _json(root, "data/behavior_rebuild.json")["window"]
        window = [w["start"].split(" ")[0], w["end"].split(" ")[0]]
        if cov["window"] != window:
            yield (f"window is {cov['window']}, data/behavior_rebuild.json says "
                   f"{window}")
        w0, w1 = (dt.date.fromisoformat(x) for x in cov["window"])
        c0, c1 = (dt.date.fromisoformat(x) for x in m["published_period_span"])
        all_days = [w0 + dt.timedelta(days=i) for i in range((w1 - w0).days + 1)]
        missing = [d for d in all_days if not c0 <= d <= c1]
        supplied = set()
        for rec in m["excluded_statements"]:
            a, z = (dt.date.fromisoformat(x) for x in rec["period_span"])
            supplied |= {d for d in missing if a <= d <= z}
        in_ranges = sum(
            (dt.date.fromisoformat(z) - dt.date.fromisoformat(a)).days + 1
            for a, z in cov["missing_ranges"])
        for key, want in (
                ("window_days", len(all_days)),
                ("days_covered", len(all_days) - len(missing)),
                ("days_missing", len(missing)),
                ("days_the_excluded_statements_would_supply", len(supplied))):
            if cov[key] != want:
                yield (f"{key} is {cov[key]}; the window and the published period "
                       f"span give {want}")
        if in_ranges != len(missing):
            yield (f"missing_ranges hold {in_ranges} day(s); the window and the "
                   f"published period span leave {len(missing)} missing")

    def gas_presence():
        g = m["gas_corpus"]
        chk = g["summary_statements_presence_check"]
        listed = _module_list(root, "analysis/parse_bills.py", chk["list"])
        have = {r["statement_date"] for r in _rows(root, "data/bill_periods_gas.csv")}
        for key, want in (
                ("statements_listed", len(listed)),
                ("statements_listed_and_present", len(have & listed)),
                ("statements_published_the_list_does_not_name", len(have - listed))):
            if chk[key] != want:
                yield (f"{key} is {chk[key]}; {chk['list']} and "
                       f"bill_periods_gas.csv give {want}")

    def gas_excluded_overlap():
        g = m["gas_corpus"]
        bounds = [_gas_bounds(r["period"])
                  for r in _rows(root, "data/bill_periods_gas.csv")]
        days = set()
        for rec in m["excluded_statements"]:
            a, z = (dt.date.fromisoformat(x) for x in rec["period_span"])
            for g0, g1 in bounds:
                lo, hi = max(a, g0), min(z, g1)
                days |= {lo + dt.timedelta(days=i)
                         for i in range((hi - lo).days + 1)}
        got = g["days_published_inside_an_excluded_electric_period"]
        if got != len(days):
            yield (f"days_published_inside_an_excluded_electric_period is {got}; "
                   f"the excluded statements and bill_periods_gas.csv give "
                   f"{len(days)}")
        listed = sum(o["days"] for o in g["periods_inside_an_excluded_electric_period"])
        if listed < len(days):
            yield (f"periods_inside_an_excluded_electric_period lists {listed} "
                   f"day(s), fewer than the {len(days)} distinct days it must cover")

    def electric_days():
        rows = _rows(root, "data/bill_periods_electric.csv")
        bounds = sorted(_electric_bounds(r["period"]) for r in rows)
        for r in rows:
            a, z = _electric_bounds(r["period"])
            if int(r["days"]) != (z - a).days + 1:
                yield (f"period {r['period']} states {r['days']} days; its dates "
                       f"span {(z - a).days + 1}")
        for (_, z), (a, _) in zip(bounds, bounds[1:]):
            if a != z + dt.timedelta(days=1):
                yield f"periods do not tile: {z} is followed by {a}"
        c0, c1 = (dt.date.fromisoformat(x) for x in m["published_period_span"])
        total = sum(int(r["days"]) for r in rows)
        if total != (c1 - c0).days + 1:
            yield (f"the periods total {total} days; published_period_span covers "
                   f"{(c1 - c0).days + 1}")

    def electric_periods():
        rows = _rows(root, "data/bill_periods_electric.csv")
        stmts = sorted({r["statement_date"] for r in rows})
        if len(stmts) != m["statements_published"]:
            yield (f"{len(stmts)} statements, manifest publishes "
                   f"{m['statements_published']}")
        if [stmts[0], stmts[-1]] != m["published_statement_span"]:
            yield (f"statement span {[stmts[0], stmts[-1]]}, manifest says "
                   f"{m['published_statement_span']}")
        bounds = [_electric_bounds(r["period"]) for r in rows]
        span = [min(a for a, _ in bounds).isoformat(),
                max(z for _, z in bounds).isoformat()]
        if span != m["published_period_span"]:
            yield f"period span {span}, manifest says {m['published_period_span']}"
        if len(_pairs(rows)) != len(rows):
            yield "duplicate (statement_date, period) rows"

    def tou_detail():
        want = _pairs(_rows(root, "data/bill_periods_electric.csv"))
        got = _pairs(_rows(root, "data/bill_tou_detail.csv"))
        if got != want:
            yield f"periods differ from bill_periods_electric.csv: {_diff(want, got)}"

    def gas_periods():
        g = m["gas_corpus"]
        rows = _rows(root, "data/bill_periods_gas.csv")
        stmts = {r["statement_date"] for r in rows}
        if len(stmts) != g["statements_published"]:
            yield (f"{len(stmts)} gas statements, manifest publishes "
                   f"{g['statements_published']}")
        bounds = [_gas_bounds(r["period"]) for r in rows]
        span = [min(a for a, _ in bounds).isoformat(),
                max(z for _, z in bounds).isoformat()]
        if span != g["published_period_span"]:
            yield f"gas period span {span}, manifest says {g['published_period_span']}"

    def gas_detail():
        want = _pairs(_rows(root, "data/bill_periods_gas.csv"))
        got = _pairs(_rows(root, "data/bill_gas_detail.csv"))
        if got != want:
            yield f"periods differ from bill_periods_gas.csv: {_diff(want, got)}"

    _guarded(found, "bill_corpus_boundary.json:internal", manifest_internal)
    _guarded(found, "bill_corpus_boundary.json:export", export_record)
    _guarded(found, "bill_corpus_boundary.json:window-coverage", window_coverage)
    _guarded(found, "bill_corpus_boundary.json:gas-presence", gas_presence)
    _guarded(found, "bill_corpus_boundary.json:gas-excluded-overlap",
             gas_excluded_overlap)
    _guarded(found, "bill_periods_electric.csv:days", electric_days)
    _guarded(found, "bill_periods_electric.csv:extent", electric_periods)
    _guarded(found, "bill_tou_detail.csv:periods", tou_detail)
    _guarded(found, "bill_periods_gas.csv:extent", gas_periods)
    _guarded(found, "bill_gas_detail.csv:periods", gas_detail)
    return found


# ---------------------------------------------------------------------------
# Check 2: every whole-corpus downstream artifact against the corpus
# ---------------------------------------------------------------------------
def check_downstream(root):
    found = []
    f = corpus_facts(root)
    m, electric, gas = f["manifest"], f["electric_rows"], f["gas_rows"]
    e_pairs = _pairs(electric)
    e_stmts = {r["statement_date"] for r in electric}
    cca = [r for r in electric if r["generation_provider"] == "CCA"]
    bundled = [r for r in electric if r["generation_provider"] != "CCA"]
    n_stmts = m["statements_published"]

    def residuals():
        got = _pairs(_rows(root, "data/rate_rebilling_residuals.csv"))
        if got != e_pairs:
            yield f"periods differ from the corpus: {_diff(e_pairs, got)}"

    def vintages():
        rows = _rows(root, "data/rate_vintages.csv")
        span = [min(r["vintage_start"] for r in rows),
                max(r["vintage_end"] for r in rows)]
        if span != m["published_period_span"]:
            yield (f"timeline spans {span}, corpus service span is "
                   f"{m['published_period_span']}")

    def cca_rates():
        got = _pairs(_rows(root, "data/cca_generation_rates.csv"))
        want = _pairs(cca)
        if got != want:
            yield f"CCA periods differ from the corpus: {_diff(want, got)}"

    def cca_counterfactual():
        d = _json(root, "data/cca_bundled_counterfactual.json")
        a = d["direction_a_cca_repriced_at_bundled"]
        b = d["direction_b_bundled_repriced_at_cca"]
        for label, got, want in (
                ("direction A n_periods", a["n_periods"], len(cca)),
                ("direction A n_statements", a["n_statements"],
                 len({r["statement_date"] for r in cca})),
                ("direction A days", a["days"], sum(int(r["days"]) for r in cca)),
                ("direction B n_periods", b["n_periods"], len(bundled)),
                ("direction B days", b["days"],
                 sum(int(r["days"]) for r in bundled))):
            if got != want:
                yield f"{label} is {got}, the corpus gives {want}"

    def decomposition():
        bm = _json(root, "data/bill_decomposition.json")["billing_mode"]
        fin = bm["finding"]
        if fin["statements_scanned"] != n_stmts:
            yield (f"statements_scanned is {fin['statements_scanned']}, manifest "
                   f"publishes {n_stmts}")
        if fin["statements_accruing"] + fin["statements_payable"] != \
                fin["statements_scanned"]:
            yield "statements_accruing + statements_payable != statements_scanned"
        got = {r["statement_date"] for r in bm["per_statement"]}
        if got != e_stmts:
            yield f"per_statement differs from the corpus: {_diff(e_stmts, got)}"
        n_rows = len(bm["billing_history_export_reconciliation"]["rows"])
        if n_rows != n_stmts:
            yield (f"export reconciliation has {n_rows} rows, manifest publishes "
                   f"{n_stmts} statements")

    def irreducible():
        d = _json(root, "data/irreducible_bill.json")
        if d["period_count"] != len(electric):
            yield f"period_count is {d['period_count']}, corpus has {len(electric)}"
        got = _pairs(d["periods"])
        if got != e_pairs:
            yield f"periods differ from the corpus: {_diff(e_pairs, got)}"
        prov = d["provenance"]
        if prov["electric_statements_scanned"] != n_stmts:
            yield (f"electric_statements_scanned is "
                   f"{prov['electric_statements_scanned']}, manifest publishes "
                   f"{n_stmts}")
        n_tou = len(_rows(root, "data/bill_tou_detail.csv"))
        if prov["bill_tou_detail_csv"]["rows"] != n_tou:
            yield (f"provenance records {prov['bill_tou_detail_csv']['rows']} TOU "
                   f"rows, bill_tou_detail.csv has {n_tou}")

    def spread():
        got = _json(root, "data/tou_spread.json")["inputs"]["rows_total"]
        n_tou = len(_rows(root, "data/bill_tou_detail.csv"))
        if got != n_tou:
            yield f"inputs.rows_total is {got}, bill_tou_detail.csv has {n_tou} rows"

    def audit():
        cov = _json(root, "data/tou_audit_summary.json")["coverage"]
        got = set(cov["audited"]) | {s["period"] for s in cov["skipped"]}
        want = {r["period"] for r in electric}
        if cov["periods_audited"] + cov["periods_skipped"] != len(electric):
            yield (f"audited {cov['periods_audited']} + skipped "
                   f"{cov['periods_skipped']} != {len(electric)} corpus periods")
        if got != want:
            yield f"audited + skipped periods differ from the corpus: {_diff(want, got)}"

    def nbc():
        d = _json(root, "data/nbc_bill_reconciliation.json")
        got = {(p["start"], p["end"]) for p in d["periods"] + d["excluded_periods"]}
        want = {tuple(x.isoformat() for x in _electric_bounds(r["period"]))
                for r in electric}
        if got != want:
            yield f"covered + excluded periods differ from the corpus: {_diff(want, got)}"

    def heat_pump():
        d = _json(root, "data/heat_pump_conversion.json")
        got = {p["statement_date"] for p in d["gas_savings_by_period"]}
        want = {r["statement_date"] for r in gas}
        if got != want:
            yield f"gas statements differ from the corpus: {_diff(want, got)}"

    def endgame():
        reg = _json(root, "data/all_electric_endgame.json")[
            "fixed_charge_check"]["regression"]
        if reg["n_periods"] != len(gas):
            yield f"regression n_periods is {reg['n_periods']}, gas corpus has {len(gas)}"
        stated = re.search(r"statement dates (\d{4}-\d\d-\d\d) through "
                           r"(\d{4}-\d\d-\d\d)", reg["note"])
        dates = sorted(r["statement_date"] for r in gas)
        if not stated:
            yield "regression note no longer states its statement-date range"
        elif list(stated.groups()) != [dates[0], dates[-1]]:
            yield (f"regression note says {list(stated.groups())}, gas corpus "
                   f"runs {[dates[0], dates[-1]]}")

    for ident, fn in (
            ("rate_rebilling_residuals.csv:periods", residuals),
            ("rate_vintages.csv:span", vintages),
            ("cca_generation_rates.csv:periods", cca_rates),
            ("cca_bundled_counterfactual.json:extent", cca_counterfactual),
            ("bill_decomposition.json:statements", decomposition),
            ("irreducible_bill.json:periods", irreducible),
            ("tou_spread.json:rows", spread),
            ("tou_audit_summary.json:coverage", audit),
            ("nbc_bill_reconciliation.json:periods", nbc),
            ("heat_pump_conversion.json:gas-statements", heat_pump),
            ("all_electric_endgame.json:gas-regression", endgame)):
        _guarded(found, ident, fn)
    return found


def check_fixed_window(root):
    """Fixed-window artifacts must stay INSIDE the corpus; they need not span it."""
    found = []

    def summary():
        corpus = {r["period"] for r in _rows(root, "data/bill_periods_electric.csv")}
        got = {r["period"] for r in _rows(root, "data/electric_bill_summary.csv")}
        if not got or not got <= corpus:
            yield (f"{len(got - corpus)} summary period(s) are not in the published "
                   f"corpus (first: {sorted(got - corpus)[:2]})")

    _guarded(found, "electric_bill_summary.csv:inside-corpus", summary)
    return found


# ---------------------------------------------------------------------------
# Check 3: the sentences that state the corpus size or span
# ---------------------------------------------------------------------------
def _compiled(pattern):
    return re.compile(pattern.replace(" ", r"\s+"))


def check_prose(root):
    found = []
    f = corpus_facts(root)
    for ident, rel, pattern, groups, opts in map(_rule, PROSE_RULES):
        def rule(rel=rel, pattern=pattern, groups=groups, opts=opts):
            text = (pathlib.Path(root) / rel).read_text()
            hits = list(_compiled(pattern).finditer(text))
            if not hits and not opts.get("optional"):
                yield (f"the sentence is no longer in {rel}, so nothing checks the "
                       f"figure it stated. Update this rule's pattern to the new "
                       f"wording; do not delete the rule")
            for h in hits:
                for group, fact in groups.items():
                    if _norm(h.group(group)) != f[fact]:
                        yield (f"{rel} line {text.count(chr(10), 0, h.start()) + 1} "
                               f"says {h.group(group)!r} for {fact}; the corpus "
                               f"manifest gives {f[fact]!r}")
        _guarded(found, ident, rule)
    return found


# ---------------------------------------------------------------------------
# Check 4: the census -- every corpus-valued figure is ruled or exempt
# ---------------------------------------------------------------------------
def _date_forms(iso):
    d = dt.date.fromisoformat(iso)
    return {iso, f"{d:%B} {d.day}, {d.year}", f"{d:%b} {d.day}, {d.year}",
            f"{d.month}/{d.day}/{d:%y}", f"{d.month}/{d.day}/{d.year}"}


def _alt(values):
    return "|".join(sorted(map(re.escape, values), key=len, reverse=True))


def census_patterns(f):
    """The search that finds corpus claims by their CURRENT values."""
    m = f["manifest"]
    counts = {f[k] for k in ("e_statements", "e_periods", "cca_statements",
                             "cca_periods", "bundled_periods", "gas_periods",
                             "gas_statements")}
    words = {w for w, n in _WORDS.items() if n in counts}
    days = {f[k] for k in ("e_days", "cca_days", "bundled_days")}
    days |= {f"{int(d):,}" for d in days}
    dates = set()
    for iso in (m["published_statement_span"] + m["published_period_span"]
                + m["gas_corpus"]["published_period_span"]
                + [f["bundled_stmt_first_iso"], f["bundled_stmt_last_iso"]]):
        dates |= _date_forms(iso)
    return (
        ("count", re.compile(
            rf"(?<![\w$.,/-])(?:{_alt(counts | words)})[- ](?:[\w-]+ ){{0,3}}?"
            rf"(?:statements?|periods?|bills?|PDFs?)\b", re.I)),
        ("days", re.compile(rf"(?<![\w$.,/-])(?:{_alt(days)})[- ]days?\b")),
        ("date", re.compile(rf"(?<![\w/-])(?:{_alt(dates)})(?![\w/-])")),
    )


def check_census(root):
    """Every census hit lies inside a PROSE_RULES match or a CENSUS_EXEMPT match."""
    found = []
    f = corpus_facts(root)
    texts = {rel: (pathlib.Path(root) / rel).read_text()
             for rel in ("README.md", "TECHNICAL.md", "index.html")}
    cover = {rel: [] for rel in texts}
    for _ident, rel, pattern, _groups, _opts in map(_rule, PROSE_RULES):
        cover[rel] += [h.span() for h in _compiled(pattern).finditer(texts[rel])]
    for rel, pattern, _why in CENSUS_EXEMPT:
        spans = [h.span() for h in _compiled(pattern).finditer(texts[rel])]
        if not spans:
            found.append(f"[census:stale-exemption] {rel}: exemption {pattern!r} "
                         f"matches nothing; remove it")
        cover[rel] += spans
    for rel, text in texts.items():
        for kind, rx in census_patterns(f):
            for h in rx.finditer(text):
                if any(a <= h.start() and h.end() <= z for a, z in cover[rel]):
                    continue
                line = text.count("\n", 0, h.start()) + 1
                ctx = " ".join(text[max(0, h.start() - 60):h.end() + 40].split())
                found.append(
                    f"[census:{kind}] {rel} line {line}: {h.group(0)!r} equals a "
                    f"corpus figure and no rule or exemption covers it: ...{ctx}...")
    return found


def check_tree(root):
    return (check_bill_artifacts(root) + check_downstream(root)
            + check_fixed_window(root) + check_prose(root))


def _ids(found):
    return {msg[1:msg.index("]")] for msg in found}


STALE_HELP = (
    "A bill-corpus refresh is incomplete, or a sentence was left behind. Rerun "
    "every generator that reads the bill corpus (WHOLE_CORPUS in this file names "
    "them), then correct the listed sentences. Do not edit an expectation here: "
    "all of them are derived from data/bill_corpus_boundary.json.")


# ---------------------------------------------------------------------------
# Synthetic trees for the negative cases
# ---------------------------------------------------------------------------
def _copy_tree(tmp):
    for rel in FILES_READ:
        dst = pathlib.Path(tmp) / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / rel, dst)
    return pathlib.Path(tmp)


def _write_rows(path, rows):
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def _extend_bill_artifacts(root, extra=2):
    """Do what a parse_bills.py run with `extra` new statements does to the five
    bill artifacts, and nothing else: the shape of the partial refresh.

    Each new statement is a copy of the last committed one with its dates moved
    on, so the bill artifacts stay consistent with each other and with the
    manifest. Only the downstream artifacts and the prose are left behind.
    """
    data = pathlib.Path(root) / "data"
    electric = _rows(root, "data/bill_periods_electric.csv")
    tou = _rows(root, "data/bill_tou_detail.csv")
    gas = _rows(root, "data/bill_periods_gas.csv")
    gas_detail = _rows(root, "data/bill_gas_detail.csv")
    last_e, last_g = dict(electric[-1]), dict(gas[-1])
    e_tpl = [r for r in tou if (r["statement_date"], r["period"]) ==
             (last_e["statement_date"], last_e["period"])]
    g_tpl = [r for r in gas_detail if (r["statement_date"], r["period"]) ==
             (last_g["statement_date"], last_g["period"])]
    e_end = _electric_bounds(last_e["period"])[1]
    g_end = _gas_bounds(last_g["period"])[1]
    e_stmt = dt.date.fromisoformat(last_e["statement_date"])
    g_stmt = dt.date.fromisoformat(last_g["statement_date"])
    for i in range(1, extra + 1):
        a = e_end + dt.timedelta(days=30 * (i - 1) + 1)
        z = e_end + dt.timedelta(days=30 * i)
        stmt = (e_stmt + dt.timedelta(days=30 * i)).isoformat()
        label = f"{a.month}/{a.day}/{a:%y} - {z.month}/{z.day}/{z:%y}"
        electric.append({**last_e, "statement_date": stmt, "period": label,
                         "days": "30"})
        tou += [{**r, "statement_date": stmt, "period": label} for r in e_tpl]
        ga = g_end + dt.timedelta(days=30 * (i - 1) + 1)
        gz = g_end + dt.timedelta(days=30 * i)
        gstmt = (g_stmt + dt.timedelta(days=30 * i)).isoformat()
        glabel = f"{ga:%b %d, %Y} - {gz:%b %d, %Y}"
        gas.append({**last_g, "statement_date": gstmt, "period": glabel})
        gas_detail += [{**r, "statement_date": gstmt, "period": glabel}
                       for r in g_tpl]
    _write_rows(data / "bill_periods_electric.csv", electric)
    _write_rows(data / "bill_tou_detail.csv", tou)
    _write_rows(data / "bill_periods_gas.csv", gas)
    _write_rows(data / "bill_gas_detail.csv", gas_detail)

    m = _json(root, MANIFEST)
    new_stmt = electric[-1]["statement_date"]
    new_end = _electric_bounds(electric[-1]["period"])[1].isoformat()
    m["statements_parsed"] += extra
    m["statements_published"] += extra
    m["export"]["statements"] += extra
    m["export"]["span"][1] = new_stmt
    m["published_statement_span"][1] = new_stmt
    m["published_period_span"][1] = new_end
    m["gas_corpus"]["statements_published"] += extra
    m["gas_corpus"]["summary_statements_presence_check"][
        "statements_published_the_list_does_not_name"] += extra
    m["gas_corpus"]["published_period_span"][1] = \
        _gas_bounds(gas[-1]["period"])[1].isoformat()
    (data / "bill_corpus_boundary.json").write_text(json.dumps(m, indent=1) + "\n")


DOWNSTREAM_IDS = {i for ids in WHOLE_CORPUS.values() for i in ids}
PROSE_IDS = {r[0] for r in PROSE_RULES}
MANIFEST_IDS = {"bill_corpus_boundary.json:internal",
                "bill_corpus_boundary.json:export",
                "bill_corpus_boundary.json:window-coverage",
                "bill_corpus_boundary.json:gas-presence",
                "bill_corpus_boundary.json:gas-excluded-overlap"}
BILL_CSV_IDS = {"bill_periods_electric.csv:extent", "bill_periods_electric.csv:days",
                "bill_tou_detail.csv:periods", "bill_periods_gas.csv:extent",
                "bill_gas_detail.csv:periods"}
BILL_IDS = MANIFEST_IDS | BILL_CSV_IDS


# ---------------------------------------------------------------------------
# Single-value mutations (issue #321 round 2). A check that cannot see its own
# figure move is not a check; these generate one mutated tree per figure.
# ---------------------------------------------------------------------------
def _leaves(node, path=()):
    """Every int and ISO-date leaf of a JSON value, as (path, value)."""
    if isinstance(node, dict):
        for k, v in node.items():
            yield from _leaves(v, path + (k,))
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from _leaves(v, path + (i,))
    elif isinstance(node, bool):
        return
    elif isinstance(node, int) or (
            isinstance(node, str) and re.fullmatch(ISO, node)):
        yield path, node


def _moved(value):
    """A different value of the same shape."""
    if isinstance(value, int):
        return value + 1
    if re.fullmatch(ISO, value):
        return (dt.date.fromisoformat(value) + dt.timedelta(days=1)).isoformat()
    if value.replace(",", "").isdigit():
        return str(int(value.replace(",", "")) + 2)
    if value.lower() in _WORDS:
        return "eleven" if value.lower() != "eleven" else "twelve"
    if re.fullmatch(DATE, value):
        return "January 1, 2001"
    if re.fullmatch(r"[A-Z][a-z]{2} \d{4}", value):
        return "Jan 2001"
    if re.fullmatch(r"[A-Z][a-z]+ \d{4}", value):
        return "January 2001"
    raise AssertionError(f"no mutation defined for a value shaped like {value!r}")


def _set_path(doc, path, value):
    for k in path[:-1]:
        doc = doc[k]
    doc[path[-1]] = value


def _get_path(doc, path):
    for k in path:
        doc = doc[k]
    return doc


def _bump(rel, *path):
    """Mutation: one JSON int or date leaf moves."""
    def apply(root):
        d = _json(root, rel)
        _set_path(d, path, _moved(_get_path(d, path)))
        (root / rel).write_text(json.dumps(d))
    return (f"{rel}:{'.'.join(map(str, path))}", apply)


def _drop(rel, *path):
    """Mutation: one JSON list loses its last element."""
    def apply(root):
        d = _json(root, rel)
        _get_path(d, path).pop()
        (root / rel).write_text(json.dumps(d))
    return (f"{rel}:{'.'.join(map(str, path))}[-1] removed", apply)


def _drop_last_statement(rel):
    """Mutation: one CSV loses every row of its last statement."""
    def apply(root):
        rows = _rows(root, rel)
        last = max(r["statement_date"] for r in rows)
        _write_rows(root / rel, [r for r in rows if r["statement_date"] != last])
    return (f"{rel}: last statement removed", apply)


def _edit_cell(rel, column, pick, step=1):
    """Mutation: one CSV cell moves by `step` days (a date) or units (a count)."""
    def apply(root):
        rows = _rows(root, rel)
        row = pick(rows)
        v = row[column]
        row[column] = ((dt.date.fromisoformat(v) + dt.timedelta(days=step)).isoformat()
                       if re.fullmatch(ISO, v) else str(int(v) + step))
        _write_rows(root / rel, rows)
    return (f"{rel}: one {column} cell moved by {step:+d}", apply)


def _edit_note(rel, *path):
    """Mutation: the first ISO date inside one JSON string moves by a day."""
    def apply(root):
        d = _json(root, rel)
        s = _get_path(d, path)
        _set_path(d, path, re.sub(ISO, lambda h: _moved(h.group(0)), s, count=1))
        (root / rel).write_text(json.dumps(d))
    return (f"{rel}:{'.'.join(map(str, path))} first date moved", apply)


_CF = "data/cca_bundled_counterfactual.json"
_BD = "data/bill_decomposition.json"
_IB = "data/irreducible_bill.json"
_TA = "data/tou_audit_summary.json"
_NBC = "data/nbc_bill_reconciliation.json"
_AE = "data/all_electric_endgame.json"
# check id -> every single-value mutation that id must report. Every extent a
# check reads appears here; case_every_artifact_extent_... fails when a check id
# has no entry, so a new extent cannot be added without its mutation.
EXTENT_MUTATIONS = {
    "bill_periods_electric.csv:extent": [
        _drop_last_statement("data/bill_periods_electric.csv")],
    "bill_periods_electric.csv:days": [
        _edit_cell("data/bill_periods_electric.csv", "days", lambda rows: rows[3])],
    "bill_tou_detail.csv:periods": [
        _drop_last_statement("data/bill_tou_detail.csv")],
    "bill_periods_gas.csv:extent": [
        _drop_last_statement("data/bill_periods_gas.csv")],
    "bill_gas_detail.csv:periods": [
        _drop_last_statement("data/bill_gas_detail.csv")],
    "rate_rebilling_residuals.csv:periods": [
        _drop_last_statement("data/rate_rebilling_residuals.csv")],
    "rate_vintages.csv:span": [
        _edit_cell("data/rate_vintages.csv", "vintage_end",
                   lambda rows: max(rows, key=lambda r: r["vintage_end"])),
        _edit_cell("data/rate_vintages.csv", "vintage_start",
                   lambda rows: min(rows, key=lambda r: r["vintage_start"]),
                   step=-1)],
    "cca_generation_rates.csv:periods": [
        _drop_last_statement("data/cca_generation_rates.csv")],
    "cca_bundled_counterfactual.json:extent": [
        _bump(_CF, "direction_a_cca_repriced_at_bundled", "n_periods"),
        _bump(_CF, "direction_a_cca_repriced_at_bundled", "n_statements"),
        _bump(_CF, "direction_a_cca_repriced_at_bundled", "days"),
        _bump(_CF, "direction_b_bundled_repriced_at_cca", "n_periods"),
        _bump(_CF, "direction_b_bundled_repriced_at_cca", "days")],
    "bill_decomposition.json:statements": [
        _bump(_BD, "billing_mode", "finding", "statements_scanned"),
        _bump(_BD, "billing_mode", "finding", "statements_accruing"),
        _bump(_BD, "billing_mode", "finding", "statements_payable"),
        _drop(_BD, "billing_mode", "per_statement"),
        _drop(_BD, "billing_mode", "billing_history_export_reconciliation", "rows")],
    "irreducible_bill.json:periods": [
        _bump(_IB, "period_count"),
        _drop(_IB, "periods"),
        _bump(_IB, "provenance", "electric_statements_scanned"),
        _bump(_IB, "provenance", "bill_tou_detail_csv", "rows")],
    "tou_spread.json:rows": [
        _bump("data/tou_spread.json", "inputs", "rows_total")],
    "tou_audit_summary.json:coverage": [
        _bump(_TA, "coverage", "periods_audited"),
        _bump(_TA, "coverage", "periods_skipped"),
        _drop(_TA, "coverage", "audited")],
    "nbc_bill_reconciliation.json:periods": [_drop(_NBC, "periods")],
    "heat_pump_conversion.json:gas-statements": [
        _drop("data/heat_pump_conversion.json", "gas_savings_by_period")],
    "all_electric_endgame.json:gas-regression": [
        _bump(_AE, "fixed_charge_check", "regression", "n_periods"),
        _edit_note(_AE, "fixed_charge_check", "regression", "note")],
}


# ---------------------------------------------------------------------------
# Cases: the real tree
# ---------------------------------------------------------------------------
def case_bill_artifacts_match_the_manifest():
    found = check_bill_artifacts(ROOT)
    assert not found, (f"{len(found)} bill artifact(s) disagree with the corpus "
                       f"manifest:\n  " + "\n  ".join(found) + "\n" + STALE_HELP)
    m = _json(ROOT, MANIFEST)
    return (f"the four bill CSVs carry the corpus {MANIFEST} declares "
            f"({m['statements_published']} electric statements, service "
            f"{m['published_period_span'][0]}..{m['published_period_span'][1]})")


def case_every_whole_corpus_artifact_spans_the_manifest_corpus():
    found = check_downstream(ROOT)
    assert not found, (f"{len(found)} downstream artifact(s) were built from a "
                       f"different corpus than the manifest publishes:\n  "
                       + "\n  ".join(found) + "\n" + STALE_HELP)
    return (f"all {len(DOWNSTREAM_IDS)} recorded corpus extents in "
            f"{len(WHOLE_CORPUS)} generators' artifacts equal the manifest corpus; "
            f"{len(NO_EXTENT_RECORDED)} output(s) record no extent and are listed "
            f"in NO_EXTENT_RECORDED")


def case_fixed_window_artifacts_stay_inside_the_corpus():
    found = check_fixed_window(ROOT)
    assert not found, "\n  ".join(found)
    return "the fixed-window annual summary names only periods the corpus publishes"


def case_corpus_sentences_match_the_manifest():
    found = check_prose(ROOT)
    assert not found, (f"{len(found)} statement(s) of the corpus size or span "
                       f"disagree with the manifest:\n  " + "\n  ".join(found)
                       + "\n" + STALE_HELP)
    return (f"all {len(PROSE_RULES)} corpus-size sentences in README.md, "
            f"TECHNICAL.md and index.html state the manifest corpus")


# ---------------------------------------------------------------------------
# Cases: the checker itself, on synthetic trees
# ---------------------------------------------------------------------------
def case_a_partial_refresh_is_reported_at_every_stale_site():
    """THE DEFECT. Two statements are added to the five bill artifacts and nothing
    else moves. Every downstream extent and every corpus sentence must be named;
    the bill artifacts, consistent with each other, must not be."""
    with tempfile.TemporaryDirectory() as tmp:
        root = _copy_tree(tmp)
        before = _ids(check_tree(root))
        facts_before = corpus_facts(root)
        _extend_bill_artifacts(root, extra=2)
        facts_after = corpus_facts(root)
        m = _json(root, MANIFEST)
        assert m["statements_published"] == \
            _json(ROOT, MANIFEST)["statements_published"] + 2, "fixture did not grow"
        assert not check_bill_artifacts(root), (
            "the fixture is meant to be a self-consistent bill refresh: "
            f"{check_bill_artifacts(root)}")
        found = check_tree(root)
        got = _ids(found)
    # A sentence is stale only if a figure it states moved. The fixture adds two
    # CCA-era statements at the end, so the corpus start and the bundled era stay.
    moved = {k for k, v in facts_after.items()
             if isinstance(v, str) and facts_before[k] != v}
    assert {"e_statements", "e_periods", "e_days", "e_stmt_last", "e_period_last",
            "cca_statements", "cca_periods", "cca_days", "gas_periods"} <= moved, moved
    stale_prose = {r[0] for r in PROSE_RULES
                   if set(r[3].values()) & moved
                   and _compiled(r[2]).search((ROOT / r[1]).read_text())}
    assert len(stale_prose) >= 20, sorted(stale_prose)
    silent = sorted((DOWNSTREAM_IDS | stale_prose) - got)
    assert not silent, (
        f"a +2-statement refresh of the bill artifacts alone left these sites "
        f"stale and the checker said nothing about them: {silent}")
    wrong = sorted(got & BILL_IDS)
    assert not wrong, f"the refreshed bill artifacts were blamed: {wrong}"
    new = sorted(got - before)
    assert set(new) >= DOWNSTREAM_IDS, (
        f"some downstream ids were already failing before the refresh, so this "
        f"case proves nothing about them: {sorted(DOWNSTREAM_IDS - set(new))}")
    return (f"a refresh of the bill artifacts alone (+2 statements) is reported "
            f"at all {len(DOWNSTREAM_IDS)} downstream extents and all "
            f"{len(stale_prose)} corpus-sentence rules whose figures moved, and at "
            f"no bill artifact")


def case_a_manifest_the_bill_csvs_do_not_match_is_reported():
    """The opposite split: the manifest moves and the CSVs do not."""
    with tempfile.TemporaryDirectory() as tmp:
        root = _copy_tree(tmp)
        p = root / MANIFEST
        m = json.loads(p.read_text())
        m["statements_parsed"] += 2
        m["statements_published"] += 2
        m["published_statement_span"][1] = "2099-01-01"
        m["published_period_span"][1] = "2098-12-25"
        m["gas_corpus"]["statements_published"] += 2
        m["gas_corpus"]["published_period_span"][1] = "2098-12-25"
        p.write_text(json.dumps(m))
        got = _ids(check_bill_artifacts(root))
        assert {"bill_periods_electric.csv:extent",
                "bill_periods_gas.csv:extent"} <= got, got

        # one CSV alone losing its last statement
        root2 = _copy_tree(pathlib.Path(tmp) / "second")
        rows = _rows(root2, "data/bill_tou_detail.csv")
        last = rows[-1]["statement_date"]
        _write_rows(root2 / "data/bill_tou_detail.csv",
                    [r for r in rows if r["statement_date"] != last])
        rows = _rows(root2, "data/bill_gas_detail.csv")
        last = rows[-1]["statement_date"]
        _write_rows(root2 / "data/bill_gas_detail.csv",
                    [r for r in rows if r["statement_date"] != last])
        got2 = _ids(check_bill_artifacts(root2))
        assert got2 == {"bill_tou_detail.csv:periods",
                        "bill_gas_detail.csv:periods"}, got2

        # a manifest whose own counts do not add up
        root3 = _copy_tree(pathlib.Path(tmp) / "third")
        m = _json(root3, MANIFEST)
        m["statements_parsed"] += 1
        (root3 / MANIFEST).write_text(json.dumps(m))
        got3 = _ids(check_bill_artifacts(root3))
        assert got3 == {"bill_corpus_boundary.json:internal"}, got3
    return ("a manifest ahead of the bill CSVs, a detail CSV missing a statement, "
            "and a manifest whose counts do not add up are each reported")


def _rewrite(text, hits, values):
    """`text` with hit k's captured groups replaced by values[k][group]."""
    for h, vals in sorted(zip(hits, values), key=lambda x: x[0].start(), reverse=True):
        s, base = h.group(0), h.start()
        for g in sorted(vals, key=h.start, reverse=True):
            s = s[:h.start(g) - base] + vals[g] + s[h.end(g) - base:]
        text = text[:h.start()] + s + text[h.end():]
    return text


def case_each_corpus_sentence_is_accepted_when_right_and_rejected_when_wrong():
    """MUTATION, GENERATED. Every prose rule, every sentence it matches, every
    figure it captures: one figure at one site is moved and the rule must report
    exactly that site. All matches are first rewritten to the manifest-derived
    values, so the result does not depend on whether the committed text is right
    today. An optional rule with no match in the committed text is probed on its
    own example sentence, so no rule escapes the loop."""
    probes = sites = 0
    with tempfile.TemporaryDirectory() as tmp:
        root = _copy_tree(tmp)
        facts = corpus_facts(root)
        originals = {rel: (root / rel).read_text()
                     for rel in {r[1] for r in PROSE_RULES}}
        for ident, rel, pattern, groups, opts in map(_rule, PROSE_RULES):
            text = originals[rel]
            rx = _compiled(pattern)
            right = {g: facts[fact] for g, fact in groups.items()}
            if not rx.search(text):
                assert opts.get("optional") and opts.get("example"), (
                    f"{ident}: sentence not found in {rel} and the rule carries "
                    f"no example to probe")
                text += "\n" + opts["example"].format(**right) + "\n"
            hits = list(rx.finditer(text))
            assert hits, f"{ident}: its own example does not match its pattern"

            def mine():
                return [x for x in check_prose(root) if x.startswith(f"[{ident}]")]

            (root / rel).write_text(_rewrite(text, hits, [right] * len(hits)))
            assert not mine(), f"{ident}: the correct sentence was rejected: {mine()}"
            for k, h in enumerate(hits):
                sites += 1
                for g in groups:
                    wrong = _moved(right[g])
                    assert _norm(wrong) != right[g], (ident, g, wrong)
                    values = [right] * len(hits)
                    values[k] = {**right, g: wrong}
                    (root / rel).write_text(_rewrite(text, hits, values))
                    got = mine()
                    assert len(got) == 1 and repr(wrong) in got[0], (
                        f"{ident}: {g}={wrong!r} (corpus: {right[g]!r}) at match "
                        f"{k + 1} of {len(hits)} was not reported exactly once: "
                        f"{got}")
                    probes += 1
            (root / rel).write_text(originals[rel])
    return (f"each of the {len(PROSE_RULES)} corpus-sentence rules passes at the "
            f"manifest value and reports a single moved figure at each of its "
            f"{sites} sentences ({probes} figures probed, one at a time)")


def case_every_manifest_extent_is_detected_when_mutated():
    """MUTATION, GENERATED. Every int and every date the manifest records is moved
    by one, alone, and the checker must say something it did not say before. A
    manifest figure nothing recomputes fails here."""
    m0 = _json(ROOT, MANIFEST)
    leaves = list(_leaves(m0))
    paths = {p for p, _ in leaves}
    for must in (("export", "statements"), ("export", "span", 1),
                 ("statements_published",), ("published_statement_span", 0),
                 ("published_period_span", 1), ("window_coverage", "days_covered"),
                 ("gas_corpus", "statements_published")):
        assert must in paths, f"the leaf walk no longer reaches {must}"
    silent = []
    with tempfile.TemporaryDirectory() as tmp:
        root = _copy_tree(tmp)
        baseline = set(check_tree(root))
        for path, value in leaves:
            m = json.loads(json.dumps(m0))
            _set_path(m, path, _moved(value))
            (root / MANIFEST).write_text(json.dumps(m))
            if not set(check_tree(root)) - baseline:
                silent.append(".".join(map(str, path)))
        (root / MANIFEST).write_text(json.dumps(m0))
        assert set(check_tree(root)) == baseline
    assert not silent, (
        f"{len(silent)} manifest figure(s) can move with no check noticing: {silent}")
    return (f"each of the {len(leaves)} counts and dates in {MANIFEST} is reported "
            f"when it alone moves by one")


def case_every_artifact_extent_is_detected_when_mutated():
    """MUTATION, GENERATED. Every extent an artifact check reads is moved, alone,
    and that check id must appear. Every check id must own at least one mutation."""
    owners = BILL_CSV_IDS | DOWNSTREAM_IDS
    assert set(EXTENT_MUTATIONS) == owners, (
        f"EXTENT_MUTATIONS and the artifact check ids disagree: "
        f"{sorted(set(EXTENT_MUTATIONS) ^ owners)}")
    ran, silent = 0, []
    with tempfile.TemporaryDirectory() as tmp:
        root = _copy_tree(tmp)
        baseline = _ids(check_tree(root))
        assert not baseline & owners, (
            f"already failing on the committed tree, so a mutation proves nothing: "
            f"{sorted(baseline & owners)}")
        for ident, mutations in EXTENT_MUTATIONS.items():
            assert mutations, f"{ident} has no mutation"
            for label, apply in mutations:
                rel = label.split(":")[0]
                original = (root / rel).read_bytes()
                apply(root)
                assert (root / rel).read_bytes() != original, f"{label}: no change"
                if ident not in _ids(check_tree(root)):
                    silent.append(f"{ident} <- {label}")
                (root / rel).write_bytes(original)
                ran += 1
    assert not silent, f"mutated and not reported: {silent}"
    return (f"all {len(owners)} artifact extent checks report each of their "
            f"{ran} single-value mutations")


def case_every_corpus_valued_figure_is_ruled_or_exempt():
    """CENSUS. See the module docstring. Also proves the census is not vacuous: it
    must reach the sites the rules cover, and an uncovered copy of a corpus figure
    in each file must be reported."""
    found = check_census(ROOT)
    assert not found, (
        f"{len(found)} corpus-valued figure(s) have no rule and no exemption. Add a "
        f"PROSE_RULES entry that derives the figure from the manifest, or a "
        f"CENSUS_EXEMPT entry that says what it is:\n  " + "\n  ".join(found))
    f = corpus_facts(ROOT)
    reached = 0
    with tempfile.TemporaryDirectory() as tmp:
        root = _copy_tree(tmp)
        for rel in ("README.md", "TECHNICAL.md", "index.html"):
            text = (root / rel).read_text()
            reached += sum(len(rx.findall(text)) for _, rx in census_patterns(f))
            probes = (f"A later note says {f['e_statements']} electric statements.",
                      f"A later note says {int(f['e_days']):,} days.",
                      f"A later note says {f['e_period_last']}.",
                      f"A later note says {f['manifest']['published_statement_span'][1]}.")
            for probe in probes:
                (root / rel).write_text(text + "\n" + probe + "\n")
                got = check_census(root)
                assert len(got) == 1 and rel in got[0], (rel, probe, got)
            (root / rel).write_text(text)
        (root / "README.md").write_text(
            (root / "README.md").read_text().replace("from all", "out of all", 1))
        got = check_census(root)
        assert any("README.md" in x and "census:count" in x for x in got), got
    assert reached >= 60, reached
    return (f"all {reached} occurrences of a current corpus count, day total or "
            f"span date in README.md, TECHNICAL.md and index.html sit inside one of "
            f"{len(PROSE_RULES)} rules or {len(CENSUS_EXEMPT)} documented exemptions")


def case_a_removed_sentence_or_extent_field_fails_closed():
    """A check that cannot find what it checks must fail, not pass empty."""
    with tempfile.TemporaryDirectory() as tmp:
        root = _copy_tree(tmp)
        readme = root / "README.md"
        readme.write_text(readme.read_text().replace(
            "The broader bill corpus contains", "The corpus holds"))
        got = [x for x in check_prose(root) if x.startswith("[README.md:corpus-sentence]")]
        assert len(got) == 1 and "no longer in README.md" in got[0], got

        p = root / "data/tou_spread.json"
        d = json.loads(p.read_text())
        del d["inputs"]
        p.write_text(json.dumps(d))
        (root / "data/rate_vintages.csv").unlink()
        got = check_downstream(root)
        ids = _ids(got)
        assert {"tou_spread.json:rows", "rate_vintages.csv:span"} <= ids, ids
        assert all("extent not readable" in x for x in got
                   if x.startswith(("[tou_spread.json:rows]",
                                    "[rate_vintages.csv:span]"))), got
    return ("a reworded corpus sentence, an artifact that dropped its extent "
            "field, and a missing artifact are each reported under their own id")


def case_every_bill_corpus_consumer_is_classified():
    """SWEEP. Any analysis script that names a bill artifact (or one of the two
    bill-derived CSVs other generators chain from) must be classified above as
    whole-corpus or fixed-window, and every whole-corpus id must be one that
    check_downstream() really evaluates."""
    names = ([n for n in BILL_ARTIFACTS]
             + ["electric_bill_summary.csv", "gas_bill_summary.csv",
                "rate_vintages.csv", "cca_generation_rates.csv"])
    library = {"report_tokens.py"}          # see NO_EXTENT_RECORDED
    classified = set(WHOLE_CORPUS) | set(FIXED_WINDOW) | library
    readers = set()
    for p in sorted((ROOT / "analysis").glob("*.py")):
        if p.name.startswith("test_"):
            continue
        src = p.read_text()
        if any(n in src for n in names):
            readers.add(p.name)
    unclassified = sorted(readers - classified)
    assert not unclassified, (
        f"{unclassified} read the bill corpus and are in neither WHOLE_CORPUS nor "
        f"FIXED_WINDOW, so a refresh that leaves their artifact behind is "
        f"invisible. Classify each one, and give a whole-corpus artifact an "
        f"extent check in check_downstream()")
    with tempfile.TemporaryDirectory() as tmp:
        root = _copy_tree(tmp)
        for rel in FILES_READ:
            if rel.startswith("data/") and rel.split("/")[1] not in BILL_ARTIFACTS:
                (root / rel).unlink()
        evaluated = _ids(check_downstream(root))
    assert evaluated == DOWNSTREAM_IDS, (
        f"WHOLE_CORPUS and check_downstream() disagree: "
        f"{sorted(evaluated ^ DOWNSTREAM_IDS)}")
    return (f"all {len(readers)} scripts that read the bill corpus are classified "
            f"({len(WHOLE_CORPUS)} whole-corpus, {len(FIXED_WINDOW)} fixed-window, "
            f"{len(library)} library) and every whole-corpus id is evaluated")


CASES = [
    case_bill_artifacts_match_the_manifest,
    case_every_whole_corpus_artifact_spans_the_manifest_corpus,
    case_fixed_window_artifacts_stay_inside_the_corpus,
    case_corpus_sentences_match_the_manifest,
    case_a_partial_refresh_is_reported_at_every_stale_site,
    case_a_manifest_the_bill_csvs_do_not_match_is_reported,
    case_each_corpus_sentence_is_accepted_when_right_and_rejected_when_wrong,
    case_every_manifest_extent_is_detected_when_mutated,
    case_every_artifact_extent_is_detected_when_mutated,
    case_every_corpus_valued_figure_is_ruled_or_exempt,
    case_a_removed_sentence_or_extent_field_fails_closed,
    case_every_bill_corpus_consumer_is_classified,
]


def main():
    ran = failures = 0
    for case in CASES:
        try:
            print(f"PASS  {case()}")
            ran += 1
        except suite_runner.CASE_FAILURES as e:  # noqa: BLE001
            suite_runner.report_case_failure(case, e)
            failures += 1
    print(f"\n{ran}/{len(CASES)} passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
