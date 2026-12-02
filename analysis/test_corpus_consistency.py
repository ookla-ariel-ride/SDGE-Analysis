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
records no electric PERIOD count, so that one figure is taken from
data/bill_periods_electric.csv after the CSV itself has been checked against the
manifest. Every expectation below is derived from those two, never from a
literal: a complete refresh needs no edit here.

PUBLIC INPUTS ONLY. Reads tracked, de-identified files; needs no private archive
and runs in CI. Every check is a function of a root path, so the negative cases
run the same code on a synthetic stale tree built in a tempdir from the committed
files (no private value is involved: the two appended statements are copies of
the last committed rows with shifted dates).

Run from the repo root:  ./.venv/bin/python analysis/test_corpus_consistency.py
"""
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
    "behavior_rebuild.py": (
        "cites the 13-period annual summary (electric_bill_summary.csv) as a "
        "labeled constant; reads no bill artifact at run time. Classified so "
        "the sweep below stays green whether or not that citation is present"),
}

DATE = r"[A-Z][a-z]+ \d{1,2}, \d{4}"

# Sentences that state the corpus size or span. (id, file, pattern, {group: fact}).
# A space in a pattern matches any whitespace run, so a re-wrapped line still
# matches; a sentence that no longer matches at all is itself a failure.
PROSE_RULES = (
    ("README.md:corpus-sentence", "README.md",
     rf"The broader bill corpus contains (?P<n>\d+) electric statements, dated "
     rf"(?P<s1>{DATE})[–-](?P<s2>{DATE}), covering service from "
     rf"(?P<p1>{DATE}) through (?P<p2>{DATE})\.",
     {"n": "e_statements", "s1": "e_stmt_first", "s2": "e_stmt_last",
      "p1": "e_period_first", "p2": "e_period_last"}),
    ("TECHNICAL.md:corpus-sentence", "TECHNICAL.md",
     rf"The broader (?P<n>\d+)-statement electric corpus covers service from "
     rf"(?P<p1>{DATE}) through (?P<p2>{DATE})",
     {"n": "e_statements", "p1": "e_period_first", "p2": "e_period_last"}),
    ("TECHNICAL.md:periods-from-statements", "TECHNICAL.md",
     r"(?P<periods>\d+) electric periods come from (?P<n>\d+) statements",
     {"periods": "e_periods", "n": "e_statements"}),
    ("TECHNICAL.md:export-reconciliation", "TECHNICAL.md",
     r"all (?P<n>\d+) statements reconcile to \$0\.00",
     {"n": "e_statements"}),
    ("index.html:spread-count", "index.html",
     r"priced cells across (?P<periods>\d+) (?:billing )?periods on "
     r"(?P<n>\d+) statements",
     {"periods": "e_periods", "n": "e_statements"}),
    ("index.html:deferral-count", "index.html",
     r"Each of the other (?P<other>\d+) contains a deferral sentence",
     {"other": "e_statements_not_payable"}),
    ("index.html:export-reconciliation", "index.html",
     r"All (?P<n>\d+) statements reconcile to that export",
     {"n": "e_statements"}),
    ("index.html:cca-statements", "index.html",
     r"CEA's charged rate stayed flat across (?P<n>\d+) statements",
     {"n": "cca_statements"}),
    ("index.html:cca-periods", "index.html",
     r"statement is one of its (?P<periods>\d+) periods",
     {"periods": "cca_periods"}),
    ("index.html:gas-regression", "index.html",
     r"A regression across (?P<periods>\d+) periods",
     {"periods": "gas_periods"}),
)

FILES_READ = (tuple("data/" + n for n in BILL_ARTIFACTS) + (
    "data/rate_rebilling_residuals.csv", "data/rate_vintages.csv",
    "data/cca_generation_rates.csv", "data/cca_bundled_counterfactual.json",
    "data/bill_decomposition.json", "data/irreducible_bill.json",
    "data/tou_spread.json", "data/tou_audit_summary.json",
    "data/nbc_bill_reconciliation.json", "data/heat_pump_conversion.json",
    "data/all_electric_endgame.json", "data/electric_bill_summary.csv",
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
    return {
        "manifest": m,
        "electric_rows": electric,
        "gas_rows": gas,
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
    for ident, rel, pattern, groups in PROSE_RULES:
        def rule(rel=rel, pattern=pattern, groups=groups):
            text = (pathlib.Path(root) / rel).read_text()
            hits = list(_compiled(pattern).finditer(text))
            if not hits:
                yield (f"the sentence is no longer in {rel}, so nothing checks the "
                       f"figure it stated. Update this rule's pattern to the new "
                       f"wording; do not delete the rule")
            for h in hits:
                for group, fact in groups.items():
                    if h.group(group) != f[fact]:
                        yield (f"{rel} line {text.count(chr(10), 0, h.start()) + 1} "
                               f"says {h.group(group)!r} for {fact}; the corpus "
                               f"manifest gives {f[fact]!r}")
        _guarded(found, ident, rule)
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
    m["gas_corpus"]["published_period_span"][1] = \
        _gas_bounds(gas[-1]["period"])[1].isoformat()
    (data / "bill_corpus_boundary.json").write_text(json.dumps(m, indent=1) + "\n")


DOWNSTREAM_IDS = {i for ids in WHOLE_CORPUS.values() for i in ids}
PROSE_IDS = {r[0] for r in PROSE_RULES}
BILL_IDS = {"bill_corpus_boundary.json:internal", "bill_periods_electric.csv:extent",
            "bill_tou_detail.csv:periods", "bill_periods_gas.csv:extent",
            "bill_gas_detail.csv:periods"}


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
        _extend_bill_artifacts(root, extra=2)
        m = _json(root, MANIFEST)
        assert m["statements_published"] == \
            _json(ROOT, MANIFEST)["statements_published"] + 2, "fixture did not grow"
        assert not check_bill_artifacts(root), (
            "the fixture is meant to be a self-consistent bill refresh: "
            f"{check_bill_artifacts(root)}")
        found = check_tree(root)
        got = _ids(found)
    silent = sorted((DOWNSTREAM_IDS | PROSE_IDS) - got)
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
            f"{len(PROSE_IDS)} corpus sentences, and at no bill artifact")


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


def case_each_corpus_sentence_is_accepted_when_right_and_rejected_when_wrong():
    """Every prose rule, both directions, one captured figure at a time. The
    sentence is first rewritten to the manifest-derived value (so the result does
    not depend on whether the committed text is right today), then to a wrong
    value. Counts move by 2; dates move to a date the corpus does not hold."""
    probes = 0
    with tempfile.TemporaryDirectory() as tmp:
        root = _copy_tree(tmp)
        facts = corpus_facts(root)
        originals = {rel: (root / rel).read_text()
                     for rel in {r[1] for r in PROSE_RULES}}
        for ident, rel, pattern, groups in PROSE_RULES:
            text = originals[rel]
            rx = _compiled(pattern)
            assert rx.search(text), f"{ident}: sentence not found in {rel}"

            def rewrite(values, text=text, rx=rx):
                def sub(h):
                    s, base = h.group(0), h.start()
                    for g in sorted(values, key=h.start, reverse=True):
                        s = s[:h.start(g) - base] + values[g] + s[h.end(g) - base:]
                    return s
                return rx.sub(sub, text)

            right = {g: facts[fact] for g, fact in groups.items()}
            (root / rel).write_text(rewrite(right))
            mine = [x for x in check_prose(root) if x.startswith(f"[{ident}]")]
            assert not mine, f"{ident}: the correct sentence was rejected: {mine}"
            for g in groups:
                v = right[g]
                wrong = str(int(v) + 2) if v.isdigit() else "January 1, 2001"
                (root / rel).write_text(rewrite({**right, g: wrong}))
                mine = [x for x in check_prose(root) if x.startswith(f"[{ident}]")]
                assert len(mine) == 1 and repr(wrong) in mine[0], (
                    f"{ident}: {g}={wrong!r} (corpus: {v!r}) was not reported "
                    f"exactly once: {mine}")
                probes += 1
            (root / rel).write_text(text)
    return (f"each of the {len(PROSE_RULES)} corpus sentences passes at the "
            f"manifest value and fails at a wrong one ({probes} figures probed)")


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
