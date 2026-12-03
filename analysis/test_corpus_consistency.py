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

EVERY PUBLICATION SITE IS CHECKED ON ITS OWN (issue #321, round 3). Round 2 used
shared rules: one pattern matched several sentences, and the census looked for
the CURRENT corpus values. Changing one sentence from "for all 29 periods" to
"for all 31 billing periods" then passed -- the edited sentence no longer matched
the rule, the rule's other sentences kept it satisfied, and a census that
searches for 29 does not see 31. Now:

  SITES             one entry per place in README.md, TECHNICAL.md or index.html
                    that states a corpus count or span date: a short anchor that
                    must be found EXACTLY ONCE, and the derived value each figure
                    at it must equal. A reworded or removed sentence loses its
                    anchor and fails under its own id. Entries are of three
                    kinds with separate derivations: the FULL corpus, the FIXED
                    13-period annual audit sample, and derived subsets.
  check_census()    finds corpus-SHAPED claims by wording, whatever value they
                    carry ("<N> statements", "<N> billing periods", "<N>-period",
                    "<N> days" near a corpus word, "<date> through <date>",
                    "highest-usage statement in the corpus"), and separately by
                    current value in any wording. Every hit must be a listed
                    site or an EXEMPT entry that says what the figure is.
  check_artifact_strings()  applies the same two steps to the note strings the
                    corpus artifacts carry, where a generator can hard-code a
                    count that no extent field records.

Generated cases mutate every listed site (value only, wording only, both, sentence
removed, anchor duplicated) and inject wrong claims into all three files and every
artifact; a mutation that is not reported fails the suite.

WHAT THIS STILL CANNOT CATCH. (1) A NEW sentence that states a wrong corpus size
in a wording outside CLAIM_SHAPES: a count with no statement/period/bill/PDF noun
("each of the other 26 contains ..."), a singular noun, a day total under 100 or
with no corpus word within 60 characters, a number written as a word above
twenty. Listed sites of those shapes ARE checked; only an unlisted new one is
invisible. (2) Whether an exempt figure is itself right: an exemption says the
figure is a different quantity, it does not derive it. (3) Whether an anchor is
attached to the right fact: that is a reading of the sentence, made once when
the entry is written. (4) Prose outside the three files, and strings in
artifacts outside ARTIFACT_STRING_FILES.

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

# ---------------------------------------------------------------------------
# THE SITE INVENTORY (issue #321, round 3). One entry per place where README.md,
# TECHNICAL.md or index.html states a corpus count or a corpus span date.
# (id, file, kind, anchor pattern, {group: fact}).
#
#   anchor   a short stretch of the sentence around the figure, with each figure
#            replaced by a named group. A space matches any whitespace run, so a
#            re-wrapped line still matches. The anchor must be found EXACTLY ONCE.
#            Not found = the sentence was reworded or removed = a failure that
#            names this entry: update the anchor to the new wording (or delete
#            the entry if the claim is gone). Found twice = the anchor no longer
#            identifies one site = also a failure.
#   kind     corpus  the FULL published corpus (manifest + bill_periods_*.csv);
#                    moves on every refresh.
#            audit   the FIXED annual audit sample (data/electric_bill_summary.csv,
#                    data/gas_bill_summary.csv): 13 periods on 12 statements. It
#                    must NOT move with the corpus and has its own derivation.
#            subset  a derived subset with its own artifact (the NBC periods the
#                    interval export covers, data/nbc_bill_reconciliation.json).
#   fact     a key of corpus_facts(): the value the group must equal.
#
# Every entry is checked on its own. No entry can be satisfied by another site.
# ---------------------------------------------------------------------------
_T, _I, _R = "TECHNICAL.md", "index.html", "README.md"
SITES = (
    ("README.md:audit_first:bill-audit-covers", _R, "audit+corpus",
     r"bill audit covers (?P<g1>[A-Z][a-z]+ \d{1,2}, "
     r"\d{4})–(?P<g2>[A-Z][a-z]+ \d{1,2}, \d{4})\. The broader bill corpus "
     r"contains (?P<g3>\d+) electric statements, dated (?P<g4>[A-Z][a-z]+ "
     r"\d{1,2}, \d{4})–(?P<g5>[A-Z][a-z]+ \d{1,2}, \d{4}), covering service "
     r"from (?P<g6>[A-Z][a-z]+ \d{1,2}, \d{4}) through (?P<g7>[A-Z][a-z]+ "
     r"\d{1,2}, \d{4})\. Production",
     {"g1": "audit_first", "g2": "audit_last", "g3": "e_statements", "g4":
      "e_stmt_first", "g5": "e_stmt_last", "g6": "e_period_first", "g7":
      "e_period_last"}),
    ("README.md:audit_statements:parsed-from-the", _R, "audit",
     r"parsed from the (?P<g1>\d+) detailed electric bills \| \|",
     {"g1": "audit_statements"}),
    ("README.md:cca_statements:directly-from-all", _R, "corpus",
     r"directly from all (?P<g1>\d+) CCA\-era bill PDFs; the",
     {"g1": "cca_statements"}),
    ("README.md:cca_statements:from-each-the", _R, "corpus",
     r"rate directly from each of the (?P<g1>\d+) statements →",
     {"g1": "cca_statements"}),
    ("README.md:audit_periods:within-the-fixed", _R, "audit",
     r"within the fixed (?P<g1>\d+)\-period audit,",
     {"g1": "audit_periods"}),
    ("TECHNICAL.md:nbc_periods:across", _T, "subset",
     r"Across (?P<g1>\d+) fully covered periods \((?P<g2>\d+) days,",
     {"g1": "nbc_periods", "g2": "nbc_days"}),
    ("TECHNICAL.md:e_statements:rates-the-broader", _T, "corpus",
     r"rates\. The broader (?P<g1>\d+)\-statement electric corpus covers "
     r"service from (?P<g2>[A-Z][a-z]+ \d{1,2}, \d{4}) through "
     r"(?P<g3>[A-Z][a-z]+ \d{1,2}, \d{4}); it does",
     {"g1": "e_statements", "g2": "e_period_first", "g3": "e_period_last"}),
    ("TECHNICAL.md:audit_statements:detailed-electric-bill", _T, "audit",
     r"(?P<g1>\d+) detailed electric bill PDFs ├──",
     {"g1": "audit_statements"}),
    ("TECHNICAL.md:gas_audit_statements:detailed-gas-bill", _T, "audit",
     r"(?P<g1>\d+) detailed gas bill PDFs └──",
     {"g1": "gas_audit_statements"}),
    ("TECHNICAL.md:audit_statements:against-the", _T, "audit",
     r"against the (?P<g1>\d+) actual bills\. On",
     {"g1": "audit_statements"}),
    ("TECHNICAL.md:audit_statements:against-the+", _T, "audit",
     r"against the (?P<g1>\d+) real bills\. The NBC",
     {"g1": "audit_statements"}),
    ("TECHNICAL.md:audit_days:day-audit-the", _T, "audit",
     r"\((?P<g1>\d+)\-day audit\); the",
     {"g1": "audit_days"}),
    ("TECHNICAL.md:audit_first_iso:its-own-window", _T, "audit",
     r"its own window: (?P<g1>\d{4}-\d\d-\d\d) to (?P<g2>\d{4}-\d\d-\d\d), "
     r"(?P<g3>\d+) days, (?P<g4>\d+) bill periods, source",
     {"g1": "audit_first_iso", "g2": "audit_last_iso", "g3": "audit_days", "g4":
      "audit_periods"}),
    ("TECHNICAL.md:cca_statements:gate-across-all", _T, "corpus",
     r"total\" gate\) across all (?P<g1>\d+) CCA\-era statement PDFs, so later",
     {"g1": "cca_statements"}),
    ("TECHNICAL.md:cca_statements:period-total-the", _T, "corpus",
     r"a period total\. \*\*The (?P<g1>\d+) statements, the (?P<g2>\d+) "
     r"periods\.\*\* `data/bill_periods_electric\.csv` carries (?P<g3>\d+) "
     r"rows with `generation_provider == \"CCA\"`, spanning (?P<g4>\d+) "
     r"distinct statement dates; one",
     {"g1": "cca_statements", "g2": "cca_periods", "g3": "cca_periods", "g4":
      "cca_statements"}),
    ("TECHNICAL.md:cca_statements:extracted-across-all", _T, "corpus",
     r"Extracted across all (?P<g1>\d+) statements \((?P<g2>[A-Z][a-z]+ "
     r"\d{4}) – (?P<g3>[A-Z][a-z]+ \d{4})\), CEA's",
     {"g1": "cca_statements", "g2": "cca_stmt_first_my", "g3": "cca_stmt_last_my"}),
    ("TECHNICAL.md:cca_statements:every-one-the", _T, "corpus",
     r"on every one of the (?P<g1>\d+) statements\. `test_cca",
     {"g1": "cca_statements"}),
    ("TECHNICAL.md:cca_statements:this-what-the", _T, "corpus",
     r"not move once\. This is what the (?P<g1>\d+) statements on file show, "
     r"not a",
     {"g1": "cca_statements"}),
    ("TECHNICAL.md:cca_periods:every-one-the", _T, "corpus",
     r"TOU\) cell, on every one of the (?P<g1>\d+) CCA\-era billing periods, "
     r"and found",
     {"g1": "cca_periods"}),
    ("TECHNICAL.md:cca_periods:fact-direction-the", _T, "corpus",
     r"either fact\. \*\*Direction A — the (?P<g1>\d+) CCA periods repriced "
     r"at bundled",
     {"g1": "cca_periods"}),
    ("TECHNICAL.md:cca_days:comparison-over-the", _T, "corpus",
     r"of same\-date bundled comparison over the (?P<g1>\d+) days on file:",
     {"g1": "cca_days"}),
    ("TECHNICAL.md:bundled_periods:ever-found-the", _T, "corpus",
     r"is ever found \(0 of the (?P<g1>\d+) bundled\-era periods' cells mix",
     {"g1": "bundled_periods"}),
    ("TECHNICAL.md:bundled_periods:scope-direction-the", _T, "corpus",
     r"this scope\. \*\*Direction B — the (?P<g1>\d+) bundled periods "
     r"repriced at",
     {"g1": "bundled_periods"}),
    ("TECHNICAL.md:bundled_days:billed-over-the", _T, "corpus",
     r"CEA's flat rate would have billed over the (?P<g1>\d+) days on file:",
     {"g1": "bundled_days"}),
    ("TECHNICAL.md:cca_days:from-direction-own", _T, "corpus",
     r"entirely from Direction A's own (?P<g1>\d+)\-day sample, its own",
     {"g1": "cca_days"}),
    ("TECHNICAL.md:cca_days:date-bill-rates", _T, "corpus",
     r"\(modeled · same\-date bill rates, (?P<g1>\d+) days spanning two "
     r"summers and",
     {"g1": "cca_days"}),
    ("TECHNICAL.md:bundled_days:two-winters-direction", _T, "corpus",
     r"and two winters, vs Direction B's (?P<g1>\d+) days of one summer and a",
     {"g1": "bundled_days"}),
    ("TECHNICAL.md:cca_periods:itself-one-direction", _T, "corpus",
     r"is itself one of Direction A's (?P<g1>\d+) sampled periods: summing",
     {"g1": "cca_periods"}),
    ("TECHNICAL.md:cca_periods:only-period-the", _T, "corpus",
     r"the only period in the (?P<g1>\d+)\-period sample that reads",
     {"g1": "cca_periods"}),
    ("TECHNICAL.md:cca_periods:the", _T, "corpus",
     r"of the (?P<g1>\d+) priced periods have a",
     {"g1": "cca_periods"}),
    ("TECHNICAL.md:cca_periods:averaged-across-all", _T, "corpus",
     r"Averaged across all (?P<g1>\d+) periods, including these",
     {"g1": "cca_periods"}),
    ("TECHNICAL.md:cca_days:have-the-full", _T, "corpus",
     r"would have; the full (?P<g1>\d+)\-day average is the",
     {"g1": "cca_days"}),
    ("TECHNICAL.md:bundled_stmt_first_iso:bundled-era-corpus", _T, "corpus",
     r"household's own bundled\-era corpus \((?P<g1>\d{4}-\d\d-\d\d) – "
     r"(?P<g2>\d{4}-\d\d-\d\d)\) ever went",
     {"g1": "bundled_stmt_first_iso", "g2": "bundled_stmt_last_iso"}),
    ("TECHNICAL.md:e_periods:line-for-all", _T, "corpus",
     r"this line for all (?P<g1>\d+) periods, so its systematic dollar",
     {"g1": "e_periods"}),
    ("TECHNICAL.md:e_period_first_iso:here-only-starts", _T, "corpus",
     r"a bill, and the bill corpus here only starts (?P<g1>\d{4}-\d\d-\d\d)\."
     r" It is",
     {"g1": "e_period_first_iso"}),
    ("TECHNICAL.md:audit_periods:the", _T, "audit",
     r"The (?P<g1>\d+) real billing periods",
     {"g1": "audit_periods"}),
    ("TECHNICAL.md:audit_first_iso:window", _T, "audit",
     r"window, (?P<g1>\d{4}-\d\d-\d\d)\.\.(?P<g2>\d{4}-\d\d-\d\d), and",
     {"g1": "audit_first_iso", "g2": "audit_last_iso"}),
    ("TECHNICAL.md:audit_periods:these-specific", _T, "audit",
     r"these specific (?P<g1>\d+) periods; what",
     {"g1": "audit_periods"}),
    ("TECHNICAL.md:audit_periods:exactly-these", _T, "audit",
     r"on exactly these (?P<g1>\d+) periods, and",
     {"g1": "audit_periods"}),
    ("TECHNICAL.md:audit_periods:exceptions-all", _T, "audit",
     r"exceptions, all (?P<g1>\d+) periods covered\.",
     {"g1": "audit_periods"}),
    ("TECHNICAL.md:audit_periods:across-all", _T, "audit",
     r"across all (?P<g1>\d+) periods \(the",
     {"g1": "audit_periods"}),
    ("TECHNICAL.md:audit_periods:the+", _T, "audit",
     r"of the (?P<g1>\d+) periods\. See the",
     {"g1": "audit_periods"}),
    ("TECHNICAL.md:audit_periods:across-the-fixed", _T, "audit",
     r"Across the fixed (?P<g1>\d+) audit periods, positive",
     {"g1": "audit_periods"}),
    ("TECHNICAL.md:audit_days:arithmetic", _T, "audit",
     r"arithmetic, (?P<g1>\d+)\-day sum, period contiguity\), a",
     {"g1": "audit_days"}),
    ("TECHNICAL.md:gas_periods:claim-fitting-all", _T, "corpus",
     r"claim: fitting all (?P<g1>\d+) real billed periods' own",
     {"g1": "gas_periods"}),
    ("TECHNICAL.md:gas_min_stmt_iso:statement-the-corpus", _T, "corpus",
     r"Across the whole corpus the minimum is the (?P<g2>\d+)\-therm "
     r"statement of (?P<g1>\d{4}-\d\d-\d\d), which",
     {"g1": "gas_min_stmt_iso", "g2": "gas_min_therms"}),
    ("TECHNICAL.md:gas_audit_statements:the-trailing", _T, "audit",
     r"to the trailing (?P<g1>\d+) real statements \(the same window "
     r"`heat_pump_",
     {"g1": "gas_audit_statements"}),
    ("TECHNICAL.md:audit_statements:validation-all", _T, "audit",
     r"validation\.\*\* All (?P<g1>\d+) detailed electric bills were",
     {"g1": "audit_statements"}),
    ("TECHNICAL.md:audit_days:giving-complete", _T, "audit",
     r"it, giving a complete (?P<g1>\d+)\-day actual of \*\*\$3,282/yr\*\* "
     r"\((?P<g2>\d+) statements, (?P<g3>\d+) billing periods; see",
     {"g1": "audit_days", "g2": "audit_statements", "g3": "audit_periods"}),
    ("TECHNICAL.md:audit_periods:over-all", _T, "audit",
     r"it over all (?P<g1>\d+) billing periods, against",
     {"g1": "audit_periods"}),
    ("TECHNICAL.md:audit_first_iso:window+", _T, "audit",
     r"window \((?P<g1>\d{4}-\d\d-\d\d)\.\.(?P<g2>\d{4}-\d\d-\d\d)\) are not",
     {"g1": "audit_first_iso", "g2": "audit_last_iso"}),
    ("TECHNICAL.md:audit_periods:one-these", _T, "audit",
     r"one of these (?P<g1>\d+) periods\. It is the",
     {"g1": "audit_periods"}),
    ("TECHNICAL.md:audit_periods:against-the-real", _T, "audit",
     r"against the real (?P<g1>\d+)\-period bill",
     {"g1": "audit_periods"}),
    ("TECHNICAL.md:e_periods:electric-periods-come", _T, "corpus",
     r"(?P<g1>\d+) electric periods come from (?P<g2>\d+) statements\. "
     r"Duplicate",
     {"g1": "e_periods", "g2": "e_statements"}),
    ("TECHNICAL.md:e_periods:pass-current-corpus", _T, "corpus",
     r"a sentence pass\. \*\*Current corpus\.\*\* (?P<g1>\d+) electric "
     r"periods spanning (?P<g2>\d+) continuous days with no",
     {"g1": "e_periods", "g2": "e_days"}),
    ("TECHNICAL.md:audit_periods:periods-the", _T, "audit",
     r"periods; the (?P<g1>\d+) periods of the report's audited year sum to "
     r"(?P<g2>\d+) days and",
     {"g1": "audit_periods", "g2": "audit_days"}),
    ("TECHNICAL.md:e_periods:net-kwh-all", _T, "corpus",
     r"ties to `net_kwh` in all (?P<g1>\d+) periods\. \*\*Privacy\.\*\* The "
     r"PDFs",
     {"g1": "e_periods"}),
    ("TECHNICAL.md:e_statements_not_payable:never-changed", _T, "corpus",
     r"never changed \((?P<g1>\d+) of the (?P<g2>\d+) statements accrue and "
     r"carry",
     {"g1": "e_statements_not_payable", "g2": "e_statements"}),
    ("TECHNICAL.md:e_statements:climate-credit-all", _T, "corpus",
     r"Climate Credit`; all (?P<g1>\d+) statements reconcile to \$0\.00\. ",
     {"g1": "e_statements"}),
    ("TECHNICAL.md:e_periods:every-one-the", _T, "corpus",
     r"classification\.\*\* Every one of the (?P<g1>\d+) electric periods in "
     r"`data/bill_periods_electric\.csv` is split",
     {"g1": "e_periods"}),
    ("TECHNICAL.md:e_periods:every-one-the+", _T, "corpus",
     r"never widened\) on every one of the (?P<g1>\d+) periods; the worst "
     r"observed residual is",
     {"g1": "e_periods"}),
    ("TECHNICAL.md:audit_statements:bills-reused", _T, "audit",
     r"bills,\" reused \((?P<g1>\d+) statements;",
     {"g1": "audit_statements"}),
    ("TECHNICAL.md:audit_periods:the-window-covers", _T, "audit",
     r"the window covers (?P<g1>\d+) periods\)\. \*\*One",
     {"g1": "audit_periods"}),
    ("TECHNICAL.md:audit_periods:periods-billed-the", _T, "audit",
     r"of (?P<g1>\d+) periods billed the flat Monthly",
     {"g1": "audit_periods"}),
    ("TECHNICAL.md:e_periods:statement-the", _T, "corpus",
     r"No statement in the (?P<g1>\d+)\-period corpus ever prints",
     {"g1": "e_periods"}),
    ("TECHNICAL.md:audit_periods:periods-straddle", _T, "audit",
     r"(?P<g1>\d+) periods straddle",
     {"g1": "audit_periods"}),
    ("TECHNICAL.md:audit_stmt_first_iso:own-window", _T, "audit",
     r"own window \((?P<g1>\d{4}-\d\d-\d\d) through "
     r"(?P<g2>\d{4}-\d\d-\d\d)\), which only",
     {"g1": "audit_stmt_first_iso", "g2": "audit_stmt_last_iso"}),
    ("index.html:audit_bill_pdfs:interval-data", _I, "audit",
     r"interval data · (?P<g1>\d+) detailed bill PDFs for the annual baseline"
     r" \((?P<g2>\d+) electric — (?P<g3>\d+) billing periods covering a full "
     r"(?P<g4>\d+) days — \+ (?P<g5>\d+) gas\) · SDG\&amp;E",
     {"g1": "audit_bill_pdfs", "g2": "audit_statements", "g3": "audit_periods",
      "g4": "audit_days", "g5": "gas_audit_statements"}),
    ("index.html:audit_days:across-complete", _I, "audit",
     r"across a complete (?P<g1>\d+)\-day audit of (?P<g2>\d+) statements "
     r"\((?P<g3>\d+) billing periods\)\. That",
     {"g1": "audit_days", "g2": "audit_statements", "g3": "audit_periods"}),
    ("index.html:audit_first:bill-audit-covers", _I, "audit",
     r"bill audit covers (?P<g1>[A-Z][a-z]+ \d{1,2}, "
     r"\d{4})–(?P<g2>[A-Z][a-z]+ \d{1,2}, \d{4}) and uses",
     {"g1": "audit_first", "g2": "audit_last"}),
    ("index.html:audit_days:from-complete", _I, "audit",
     r"from a complete (?P<g1>\d+)\-day bill audit, (?P<g2>[A-Z][a-z]+ "
     r"\d{1,2}, \d{4})–(?P<g3>[A-Z][a-z]+ \d{1,2}, \d{4})</div></div>",
     {"g1": "audit_days", "g2": "audit_first", "g3": "audit_last"}),
    ("index.html:audit_periods:billing-periods-kwh", _I, "audit",
     r"<tr><td>(?P<g1>\d+) billing periods, kWh per",
     {"g1": "audit_periods"}),
    ("index.html:cca_periods:estimate-averages", _I, "corpus",
     r"estimate averages (?P<g1>\d+) CCA\-era billing periods on file\. It "
     r"uses",
     {"g1": "cca_periods"}),
    ("index.html:audit_first:bill-for", _I, "audit",
     r"bill for (?P<g1>[A-Z][a-z]+ \d{1,2}, \d{4})–(?P<g2>[A-Z][a-z]+ "
     r"\d{1,2}, \d{4})\. The EV\-TOU\-5 total with a battery",
     {"g1": "audit_first", "g2": "audit_last"}),
    ("index.html:audit_days:complete", _I, "audit",
     r"complete (?P<g1>\d+)\-day audit, (?P<g2>[A-Z][a-z]+ \d{1,2}, "
     r"\d{4})–(?P<g3>[A-Z][a-z]+ \d{1,2}, \d{4})\.</b> The",
     {"g1": "audit_days", "g2": "audit_first", "g3": "audit_last"}),
    ("index.html:audit_first:actual-covers", _I, "audit",
     r"actual covers (?P<g1>[A-Z][a-z]+ \d{1,2}, \d{4})–(?P<g2>[A-Z][a-z]+ "
     r"\d{1,2}, \d{4}), a",
     {"g1": "audit_first", "g2": "audit_last"}),
    ("index.html:audit_first:different-window", _I, "audit",
     r"different window, (?P<g1>[A-Z][a-z]+ \d{1,2}, "
     r"\d{4})–(?P<g2>[A-Z][a-z]+ \d{1,2}, \d{4}), and is not",
     {"g1": "audit_first", "g2": "audit_last"}),
    ("index.html:cca_days:bill-rates-across", _I, "corpus",
     r"comparison uses same\-date bill rates across (?P<g1>\d+) days\. A",
     {"g1": "cca_days"}),
    ("index.html:audit_statements:baseline-uses", _I, "audit",
     r"baseline uses (?P<g1>\d+) detailed electric statements covering "
     r"(?P<g2>\d+) billing periods, (?P<g3>[A-Z][a-z]+ \d{1,2}, \d{4}) to "
     r"(?P<g4>[A-Z][a-z]+ \d{1,2}, \d{4})\. Those periods total exactly "
     r"(?P<g5>\d+) days\. The longer",
     {"g1": "audit_statements", "g2": "audit_periods", "g3": "audit_first", "g4":
      "audit_last", "g5": "audit_days"}),
    ("index.html:audit_first:for", _I, "audit",
     r"for (?P<g1>[A-Z][a-z]+ \d{1,2}, \d{4}) to (?P<g2>[A-Z][a-z]+ \d{1,2}, "
     r"\d{4}), or about",
     {"g1": "audit_first", "g2": "audit_last"}),
    ("index.html:audit_periods:rates-all", _I, "audit",
     r"rates in all (?P<g1>\d+) periods, matching",
     {"g1": "audit_periods"}),
    ("index.html:audit_periods:periods-span-two", _I, "audit",
     r"(?P<g1>\d+) periods</span></p> <p>Two",
     {"g1": "audit_periods"}),
    ("index.html:audit_periods:modeled-across", _I, "audit",
     r"modeled across (?P<g1>\d+) periods\. The <a",
     {"g1": "audit_periods"}),
    ("index.html:audit_periods:billing-model-nem", _I, "audit",
     r"· billing_model_nem\.py, (?P<g1>\d+) periods</span> <span",
     {"g1": "audit_periods"}),
    ("index.html:audit_periods:rates-history", _I, "audit",
     r"rates_history\.py, (?P<g1>\d+) periods</span></p>",
     {"g1": "audit_periods"}),
    ("index.html:cca_periods:cells-only", _I, "corpus",
     r"cells only</td><td>(?P<g1>\d+) periods, (?P<g2>\d+) days <span "
     r"class=\"pill y\">modeled · same\-date bill rates",
     {"g1": "cca_periods", "g2": "cca_days"}),
    ("index.html:bundled_periods:cells-only", _I, "corpus",
     r"cells only</td><td>(?P<g1>\d+) periods, (?P<g2>\d+) days <span "
     r"class=\"pill y\">modeled</span></td><td>CCA",
     {"g1": "bundled_periods", "g2": "bundled_days"}),
    ("index.html:cca_periods:period-one-direction", _I, "corpus",
     r"period, one of Direction A's (?P<g1>\d+) <span class=\"pill",
     {"g1": "cca_periods"}),
    ("index.html:cca_periods:the", _I, "corpus",
     r"of the (?P<g1>\d+) priced periods that read",
     {"g1": "cca_periods"}),
    ("index.html:cca_periods:comparison-rate-covers", _I, "corpus",
     r"comparison rate\. It covers (?P<g1>\d+) periods and (?P<g2>\d+) days\."
     r" Of",
     {"g1": "cca_periods", "g2": "cca_days"}),
    ("index.html:bundled_periods:excluded-direction-prices", _I, "corpus",
     r"excluded\.</p> <p>Direction B prices (?P<g1>\w+) bundled\-era periods,"
     r" (?P<g2>\d+) days in 2024, at CEA's",
     {"g1": "bundled_periods", "g2": "bundled_days"}),
    ("index.html:cca_statements:stayed-flat-across", _I, "corpus",
     r"difference\. CEA's charged rate stayed flat across (?P<g1>\d+) "
     r"statements\. Period",
     {"g1": "cca_statements"}),
    ("index.html:cca_periods:statement-one-its", _I, "corpus",
     r"statement is one of its (?P<g1>\d+) periods\. Its five",
     {"g1": "cca_periods"}),
    ("index.html:cca_periods:cent-ten-the", _I, "corpus",
     r"to the cent\. Ten of the (?P<g1>\d+) priced periods favor CEA,",
     {"g1": "cca_periods"}),
    ("index.html:cca_days:statement-belongs-the", _I, "corpus",
     r"<p>This statement belongs to the (?P<g1>\d+)\-day comparison above\. "
     r"Across",
     {"g1": "cca_days"}),
    ("index.html:e_statements_payable:required-exactly", _I, "corpus",
     r"is required on exactly (?P<g1>\w+) statements in this corpus, December",
     {"g1": "e_statements_payable"}),
    ("index.html:e_statements_not_payable:each-the-other", _I, "corpus",
     r"true\-up dates\. Each of the other (?P<g1>\d+) contains a deferral "
     r"sentence\. A payment",
     {"g1": "e_statements_not_payable"}),
    ("index.html:e_statements:the-export-all", _I, "corpus",
     r"by the export\. All (?P<g1>\d+) statements reconcile to that export "
     r"with a",
     {"g1": "e_statements"}),
    ("index.html:gas_periods:charges-regression-across", _I, "corpus",
     r"charges\. A regression across (?P<g1>\d+) periods gives a",
     {"g1": "gas_periods"}),
    ("index.html:e_period_first_month:crossover-dates-before", _I, "corpus",
     r"crossover dates\. Before (?P<g1>[A-Z][a-z]+ \d{4}), the statement "
     r"corpus supplies no bill evidence\. Source:",
     {"g1": "e_period_first_month"}),
    ("index.html:e_periods:priced-cells-across", _I, "corpus",
     r"priced cells across (?P<g1>\d+) periods on (?P<g2>\d+) statements\. "
     r"Rate\-segment midpoints run from (?P<g3>[A-Z][a-z]+ \d{1,2}, \d{4}) to"
     r" (?P<g4>[A-Z][a-z]+ \d{1,2}, \d{4})\. Another",
     {"g1": "e_periods", "g2": "e_statements", "g3": "spread_mid_first", "g4":
      "spread_mid_last"}),
    ("index.html:e_period_first:penalty-statements-before", _I, "corpus",
     r"penalty\. Statements before (?P<g1>[A-Z][a-z]+ \d{1,2}, \d{4}) also "
     r"permit a formal",
     {"g1": "e_period_first"}),
    ("index.html:e_days:delivery-only", _I, "corpus",
     r"delivery only\. Of (?P<g1>\d+) days, (?P<g2>\d+) follow the December "
     r"27, 2024 provider change and (?P<g3>\d+) use bundled service\. The",
     {"g1": "e_days", "g2": "cca_days", "g3": "bundled_days"}),
    ("index.html:audit_first:bill-total-for", _I, "audit",
     r"bill total for (?P<g1>[A-Z][a-z]+ \d{1,2}, \d{4})–(?P<g2>[A-Z][a-z]+ "
     r"\d{1,2}, \d{4}) in <a",
     {"g1": "audit_first", "g2": "audit_last"}),
    ("index.html:nbc_periods:across", _I, "subset",
     r"Across (?P<g1>\d+) fully covered periods, (?P<g2>\d+) days, the bills",
     {"g1": "nbc_periods", "g2": "nbc_days"}),
    ("index.html:audit_statements:reads", _I, "audit",
     r"reads (?P<g1>\d+) detailed electric statements covering (?P<g2>\d+) "
     r"billing periods and the full (?P<g3>\d+) days\. One",
     {"g1": "audit_statements", "g2": "audit_periods", "g3": "audit_days"}),
    ("index.html:audit_first:for+", _I, "audit",
     r"for (?P<g1>[A-Z][a-z]+ \d{1,2}, \d{4})–(?P<g2>[A-Z][a-z]+ \d{1,2}, "
     r"\d{4}) \(<a",
     {"g1": "audit_first", "g2": "audit_last"}),
    ("index.html:gas_audit_statements:gas-baseline-uses", _I, "audit",
     r"gas baseline uses (?P<g1>\d+) gas bill PDFs\. The longer",
     {"g1": "gas_audit_statements"}),
)

SITE_KINDS = {"corpus", "audit", "subset", "audit+corpus"}

# ---------------------------------------------------------------------------
# CLAIM SHAPES. The census finds a corpus-shaped claim by its WORDING, whatever
# number or date it carries. Each hit must be a listed site or a documented
# exemption. `v1`/`v2` mark the figures a site must own.
# ---------------------------------------------------------------------------
_NUMBER_WORDS = ("zero one two three four five six seven eight nine ten eleven "
                 "twelve thirteen fourteen fifteen sixteen seventeen eighteen "
                 "nineteen twenty").split()
_WORDS = {w: str(i) for i, w in enumerate(_NUMBER_WORDS)}
_NUM = rf"(?:\d{{1,3}}(?:,\d{{3}})+|\d+|{'|'.join(_NUMBER_WORDS)})"
_ANY_DATE = (rf"(?:{DATE}|{ISO}|[A-Z][a-z]{{2,8}}\.? \d{{4}})").replace(" ", r"\s+")
_NEAR_CORPUS = re.compile(
    r"statement|corpus|on file|audit|periods?\b|bundled|CCA", re.I)
CLAIM_SHAPES = (
    # "<N> statements", "<N> billing periods", "all <N> CCA-era bill PDFs",
    # "<N>-statement", "<N>-period". Plural nouns and hyphenated compounds only: a
    # singular ("the 2026 statement", "one period") names one item, not a size.
    # A bare year is not a count.
    ("count", re.compile(
        rf"(?<![\w$.,/–-])(?!(?:19|20)\d\d\b)(?P<v1>{_NUM})(?:[-\s]\s*"
        rf"(?:[A-Za-z][\w-]*\s+){{0,3}}?(?:statements|periods|bills|PDFs)\b"
        rf"|-(?:statement|period|bill)\b)", re.I), None),
    # "<N> days" / "<N>-day" with N >= 100, within 60 characters of a corpus word.
    # Shorter lengths are single billing periods; a year of meter data with no
    # bill word nearby is the analysis window, not the bill corpus.
    ("days", re.compile(
        r"(?<![\w$.,/–-])(?P<v1>\d{1,3}(?:,\d{3})+|\d{3,})[-\s]"
        r"(?:(?:corpus|calendar|continuous)\s+)?days?\b"),
     lambda text, h: bool(_NEAR_CORPUS.search(
         text[max(0, h.start() - 60):h.end() + 60]))),
    # "<date> to <date>", "<date>–<date>", "<date>..<date>", "<date> through <date>".
    ("span", re.compile(
        rf"(?P<v1>{_ANY_DATE})\s*(?:to|through|until|–|—|-|\.\.)\s*"
        rf"(?P<v2>{_ANY_DATE})"), None),
    # "the highest-usage statement in the corpus", "corpus maximum".
    ("extreme", re.compile(
        r"\b(?P<x>highest|lowest|largest|smallest|maximum|minimum)(?:-\w+)?\s+"
        r"(?:[\w-]+\s+){0,3}?(?:in|of|across)\s+the\s+(?:[\w-]+\s+)?corpus\b"
        r"|\bcorpus[-\s](?P<x2>maximum|minimum|max|min)\b", re.I), None),
)
_MAXIMUM = {"highest", "largest", "maximum", "max"}

# ---------------------------------------------------------------------------
# EXEMPTIONS. Census hits that are NOT corpus-size or corpus-span claims.
# (file, pattern, what the figure is and why no site derives it from the corpus).
# <<fact>> is replaced by that corpus_facts() value, so an exemption for the
# meter window follows data/behavior_rebuild.json instead of pinning a date.
# A pattern that matches nothing fails the census: a stale exemption is removed,
# not left to excuse a later sentence.
# ---------------------------------------------------------------------------
_ANCHOR = ("names ONE statement, the bundled-era member of the fixed two-statement "
           "comparison (bill_decomposition.py); it is the corpus's first statement "
           "date by coincidence and is not offered as a span")
_TRUE_UP = ("names the two annual-settlement statements; the earlier one is also "
            "the last bundled-era statement date. Two named statements, not a span")
_PAIR = ("the fixed two-statement / two-period comparison of bill_decomposition.py "
         "and gross_import_decomposition.py (FIXED_WINDOW): two named statements, "
         "not a corpus size")
_TOU = "the number of TOU periods in a tariff (2-period or 3-period plan), not bills"
_METER = ("the meter analysis window of data/behavior_rebuild.json (interval data), "
          "not the bill corpus")
_DSGS = "the observed DSGS partial season inside the meter window, not the bill corpus"
_STUB = ("one named statement that carries two billing periods (a stub cycle); a "
         "property of that statement, not a corpus size")
_SUBSET = ("a named subset of the fixed 13-period audit window, counted by the "
           "generator that the sentence cites; not the corpus size and not the "
           "audit size (the audit size beside it has its own site)")
_TRUEUP_YEAR = ("the utility's annual NEM true-up year (irreducible_bill.py), a "
                "third window that is neither the corpus nor the audit sample")
_MONTHS = "a count of MONTHS ('12 months of bills'), not of statements or periods"
EXEMPT = (
    # -- named statements that coincide with a corpus end -------------------
    (_T, rf"exactly one bundled statement,? \(?{ISO}", _ANCHOR),
    (_T, rf"The {ISO} \(bundled\) statement's own", _ANCHOR),
    (_T, rf"\(bundled, {ISO}: \$", _ANCHOR),
    (_T, r"`\d+/\d+/\d+ - \d+/\d+/\d+` \(\d+ days, bundled",
     "the period label of that same anchor statement (section 10's fixed pair); "
     "its first day is the corpus's first service day by coincidence"),
    (_T, rf"the other two, {ISO} and {ISO}, are annual settlements", _TRUE_UP),
    (_T, r"hard-coded \"the two annual settlement statements\"",
     "quotes a retired phrase to say it is gone; " + _TRUE_UP),
    (_I, rf"The single {ISO} vs {ISO} statement pair", _ANCHOR),
    (_I, rf"statements in this corpus, {DATE} and {DATE}", _TRUE_UP),
    (_I, rf"annual true-up statements dated {DATE} and {DATE}", _TRUE_UP),
    # -- the fixed two-statement comparison ----------------------------------
    (_R, r"between two matched periods", _PAIR),
    (_R, r"between two early-summer bill periods", _PAIR),
    (_T, r"one hand-picked pair of statements", _PAIR),
    (_T, r"two (?:real )?anchor (?:statements|PDFs)", _PAIR),
    (_T, r"two-statement identity", _PAIR),
    (_T, r"[Tt]wo comparable early-summer bill(?:ing)? periods", _PAIR),
    (_T, r"two-year-apart billing periods", _PAIR),
    (_T, r"on two matched periods", _PAIR),
    (_T, r"neither of the two statements", _PAIR),
    (_I, r"on the two anchor statements", _PAIR),
    (_T, r"Two real gas bill PDFs were read directly",
     "the two gas statements read line by line for the fixed-charge check "
     "(all_electric_endgame.json fixed_charge_check.bill_evidence)"),
    # -- one statement that carries two periods ------------------------------
    (_T, rf"one statement \({ISO}\) bills two periods", _STUB),
    (_T, r"One statement can hold two billing periods", _STUB),
    (_T, r"a two-period statement", _STUB),
    (_T, r"statement carries two billing periods", _STUB),
    (_T, r"totals across the two periods", _STUB),
    (_T, r"splits into two periods", _STUB),
    # -- other quantities -----------------------------------------------------
    (_T, r"(?:[23]|two|three)-period(?: plans?| TOU| tariff| windows|, for TOU-DR2)",
     _TOU),
    (_T, r"§5 periods chart", "a reference to report section 5, not a count"),
    (_T, r"two bills a few cents apart",
     "two hypothetical plan totals in an explanation of rounding"),
    (_R, r"\d+ months of detailed bills", _MONTHS),
    (_T, r"\d+ months of (?:actual )?bills", _MONTHS),
    (_T, rf"the \d+ periods ending before {ISO}, and the \d+ periods ending on or "
         r"after", _SUBSET),
    (_I, rf"the nine periods before the {DATE} window change", _SUBSET),
    (_T, r"real gas corpus has \d+ statements with a mid-cycle",
     "the number of gas statements with a mid-cycle Gas Service rate change "
     "(statements with more than one gas_service segment in "
     "data/bill_gas_detail.csv). NOT derived here: no committed artifact field "
     "records it, so this suite does not verify it"),
    (_T, r"an arbitrary 12-statement billing window",
     "a hypothetical window, named in order to reject it"),
    (_T, r"its first \d+ periods print true-up date", _TRUEUP_YEAR),
    (_T, rf"running {ISO} through {ISO} \(\d+ days, \d+ periods, spanning "
         rf"statements {ISO} through {ISO}\)", _TRUEUP_YEAR),
    (_T, rf"only \d+ of \d+ days covered since the corpus starts mid-cycle, and "
         rf"{ISO}, still accruing at \d+ days", _TRUEUP_YEAR),
    (_T, rf"service period {ISO} to {ISO}\. 2\.",
     "the service period of ONE statement in a worked lookup example"),
    (_I, r">10 Bills &amp; gas<", "a navigation label: section 10, 'Bills & gas'"),
    # -- dated history (TECHNICAL.md method lineage; CLAUDE.md section 9) ----
    (_T, r"extended from 12 to 25 statements per fuel",
     "a dated event in the corpus's history (2026-07-27), not its current size"),
    (_T, r"The audit initially covered 338 days",
     "a dated event in the audit's history, superseded in the same sentence"),
    # -- the meter window and other datasets ---------------------------------
    (_R, r"<<model_first>>–<<model_last>>", _METER),
    (_T, r"<<model_first_iso>>(?: through | to |\.\.| \.\. )<<model_last_iso>>",
     _METER),
    (_T, r"<<model_first>>(?:–| through )<<model_last>>", _METER),
    (_I, r"<<model_first>> to <<model_last>>", _METER),
    (_T, rf"The export used here covered {ISO} through <<model_last_iso>>",
     "the range of the raw interval export the meter window is cut from"),
    (_T, rf"<<model_first_iso>>(?:\.\.| through ){ISO}(?: only\)| window|, roughly)",
     _DSGS),
    (_I, rf"<<model_first_iso>>(?:–| through ){ISO}(?:\. During|\. The \d+ earlier"
         rf"| partial season|, depending on)", _DSGS),
    (_T, r"trailing 12 months, Aug 2025–Jul 2026",
     "the Tesla Charge Stats window (vehicle data), not bills"),
    (_I, r"Tesla Charge Stats covers August 2025 to July 2026",
     "the Tesla Charge Stats window (vehicle data), not bills"),
    (_R, r"\), Jul 2025–Jul 2026 \|",
     "the span of a solar-production dataset (PVOutput / Enphase), not bills"),
    (_I, r"Performance \(Jul 2025 – Jul 2026\)",
     "the solar-performance year in a section heading, not bills"),
)

# ---------------------------------------------------------------------------
# CORPUS CLAIMS INSIDE ARTIFACT STRINGS. A generator can write a corpus count
# into a note ("for all 29 periods") that no extent field carries. Every prose
# string of these artifacts is searched with CLAIM_SHAPES; each hit is an
# ARTIFACT_SITES entry (same form as SITES; the anchor must match in exactly one
# string of the artifact) or an ARTIFACT_EXEMPT entry
# (file, key-path pattern, text pattern, why).
# ---------------------------------------------------------------------------
_CF = "data/cca_bundled_counterfactual.json"
_BD = "data/bill_decomposition.json"
_IB = "data/irreducible_bill.json"
_TA = "data/tou_audit_summary.json"
_NBC = "data/nbc_bill_reconciliation.json"
_AE = "data/all_electric_endgame.json"
_TS = "data/tou_spread.json"
_BR = "data/behavior_rebuild.json"
ARTIFACT_STRING_FILES = (MANIFEST, _CF, _BD, _IB, _TS, _TA, _NBC,
                         "data/heat_pump_conversion.json", _AE, _BR)
ARTIFACT_SITES = (
    ("cca_bundled_counterfactual.json:string:direction-a-sample", _CF, "corpus",
     r"Direction A's own (?P<p>\d+)-period, (?P<d>\d+)-day sample",
     {"p": "cca_periods", "d": "cca_days"}),
    ("cca_bundled_counterfactual.json:string:direction-a-days", _CF, "corpus",
     r"same-date bill rates, (?P<d>\d+) days spanning two summers",
     {"d": "cca_days"}),
    ("cca_bundled_counterfactual.json:string:direction-b-days", _CF, "corpus",
     r"Direction B \(modeled, (?P<d>\d+) days, May-Dec",
     {"d": "bundled_days"}),
    ("cca_bundled_counterfactual.json:string:bundled-era-span", _CF, "corpus",
     rf"bundled-era corpus \((?P<a>{ISO}) \.\. (?P<b>{ISO})\) ever went",
     {"a": "bundled_stmt_first_iso", "b": "bundled_stmt_last_iso"}),
    ("cca_bundled_counterfactual.json:string:franchise-fee-all-periods", _CF,
     "corpus",
     r"extracts this line for all (?P<p>\d+) periods, so",
     {"p": "e_periods"}),
    ("cca_bundled_counterfactual.json:string:adders-all-cca-periods", _CF, "corpus",
     r"summed over all (?P<p>\d+) CCA periods --",
     {"p": "cca_periods"}),
    ("cca_bundled_counterfactual.json:string:credits-all-cca-periods", _CF,
     "corpus",
     r"credit values for all (?P<p>\d+) CCA periods \(",
     {"p": "cca_periods"}),
    ("cca_bundled_counterfactual.json:string:sample-days", _CF, "corpus",
     r"representative sample \((?P<a>\d+) days vs (?P<b>\d+)\)",
     {"a": "cca_days", "b": "bundled_days"}),
    ("bill_decomposition.json:string:accruing-statements", _BD, "corpus",
     r"(?P<a>\d+) of the (?P<b>\d+) statements in the corpus print",
     {"a": "e_statements_not_payable", "b": "e_statements"}),
    ("bill_decomposition.json:string:corpus-start", _BD, "corpus",
     r"the corpus starts (?P<a>\d+/\d+/\d+),",
     {"a": "e_period_first_mdy"}),
    ("irreducible_bill.json:string:window-periods", _IB, "audit",
     r"of (?P<a>\d+) periods in this window billed the",
     {"a": "audit_periods"}),
    ("tou_spread.json:string:corpus-days", _TS, "corpus",
     rf"(?P<a>\d+) of (?P<b>\d+) corpus days \((?P<c>{ISO})\.\.(?P<d>{ISO})\)",
     {"a": "cca_days", "b": "e_days", "c": "e_period_first_iso",
      "d": "e_period_last_iso"}),
    ("all_electric_endgame.json:string:regression-extent", _AE, "corpus",
     rf"all (?P<a>\d+) parsed periods, statement dates (?P<b>{ISO}) through "
     rf"(?P<c>{ISO});",
     {"a": "gas_periods", "b": "gas_stmt_first_iso", "c": "gas_stmt_last_iso"}),
    ("all_electric_endgame.json:string:gas-audit-window", _AE, "audit",
     rf"SUMMARY_STATEMENTS_GAS \((?P<a>{ISO}) through (?P<b>{ISO}); statement",
     {"a": "gas_audit_stmt_first_iso", "b": "gas_audit_stmt_last_iso"}),
    ("all_electric_endgame.json:string:gas-audit-statements", _AE, "audit",
     r"water heater over the (?P<a>\d+) statements in",
     {"a": "gas_audit_statements"}),
    ("behavior_rebuild.json:string:audit-window", _BR, "audit",
     rf"\((?P<a>\d+) bill periods, (?P<b>{ISO}) through (?P<c>{ISO}), not this",
     {"a": "audit_periods", "b": "audit_first_iso", "c": "audit_last_iso"}),
)


def _gas_usage_rank(record, f):
    """The figures a gas bill-evidence note states about ITS OWN statement,
    recomputed from data/bill_periods_gas.csv and SUMMARY_STATEMENTS_GAS: the
    statement's therms, its usage rank in the corpus and in the fixed annual
    window (1 = highest; a rank is one more than the number of statements that
    used more), and the therm range of each."""
    therms = {r["statement_date"]: float(r["therms"]) for r in f["gas_rows"]}
    own = therms[record["statement_date"]]
    window = [therms[d] for d in f["gas_audit_dates"]]

    def rank(values):
        return str(1 + sum(1 for v in values if v > own))
    return {"t": f"{own:g}", "r": rank(therms.values()), "n": str(len(therms)),
            "lo": f"{min(therms.values()):g}", "hi": f"{max(therms.values()):g}",
            "wr": rank(window), "wn": str(len(window)),
            "wlo": f"{min(window):g}", "whi": f"{max(window):g}"}


# A claim every RECORD of a list repeats about itself.
# (id, file, key-path pattern, anchor, fn(record, facts) -> {group: value}).
# The anchor must match exactly once in EVERY string the key path selects, and at
# least one string must be selected.
ARTIFACT_RECORD_SITES = (
    ("all_electric_endgame.json:string:bill-evidence-rank", _AE,
     r"fixed_charge_check\.bill_evidence\.\d+\.note",
     r"a (?P<t>\d+)-therm statement, usage rank (?P<r>\d+) of (?P<n>\d+) parsed "
     r"statements \(1 is the highest; the corpus runs from (?P<lo>\d+) to "
     r"(?P<hi>\d+) therms\) and rank (?P<wr>\d+) of the (?P<wn>\d+) in the fixed "
     r"annual window \((?P<wlo>\d+) to (?P<whi>\d+) therms\)",
     _gas_usage_rank),
)
ARTIFACT_EXEMPT = (
    (_CF, r".*", r"two anchor statements", _PAIR),
    (_BD, r".*", r"two-period index", _PAIR),
    (_BD, r".*", r"two (?:early-summer|compared) periods", _PAIR),
    (_IB, r"caveat", r"12 months of statements", _MONTHS),
    (_AE, r"fixed_charge_check\.resolution", r"two real bill PDFs",
     "the two gas statements read line by line for the fixed-charge check "
     "(fixed_charge_check.bill_evidence), not a corpus size"),
)

FILES_READ = (tuple("data/" + n for n in BILL_ARTIFACTS) + (
    "data/rate_rebilling_residuals.csv", "data/rate_vintages.csv",
    "data/cca_generation_rates.csv", "data/cca_bundled_counterfactual.json",
    "data/bill_decomposition.json", "data/irreducible_bill.json",
    "data/tou_spread.json", "data/tou_audit_summary.json",
    "data/nbc_bill_reconciliation.json", "data/heat_pump_conversion.json",
    "data/all_electric_endgame.json", "data/electric_bill_summary.csv",
    "data/gas_bill_summary.csv",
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


_AST_CACHE = {}


def _module_list(root, rel, name):
    """A module-level list of string literals, read without importing the module."""
    source = (pathlib.Path(root) / rel).read_text()
    if source not in _AST_CACHE:
        _AST_CACHE.clear()
        _AST_CACHE[source] = ast.parse(source).body
    for node in _AST_CACHE[source]:
        if isinstance(node, ast.Assign) and any(
                isinstance(x, ast.Name) and x.id == name for x in node.targets):
            return set(ast.literal_eval(node.value))
    raise KeyError(f"{rel} declares no module-level {name}")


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
    payable = None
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

    extra = {}

    def derive(keys, what, fn):
        """Facts from one further committed file. Unreadable = every site that
        cites them fails with this text; it never passes empty."""
        try:
            values = tuple(fn())
            if len(values) != len(keys):
                raise ValueError(f"{len(values)} values for {len(keys)} facts")
            extra.update(zip(keys, values))
        except (OSError, KeyError, TypeError, ValueError, IndexError) as e:
            for k in keys:
                extra[k] = f"not determined ({what}: {type(e).__name__})"

    def audit_sample():
        # THE FIXED AUDIT SAMPLE: the periods data/electric_bill_summary.csv
        # carries, and the statements those periods were printed on.
        rows = _rows(root, "data/electric_bill_summary.csv")
        bounds = [_electric_bounds(r["period"]) for r in rows]
        a, z = min(b[0] for b in bounds), max(b[1] for b in bounds)
        printed_on = {r["period"]: r["statement_date"] for r in electric}
        stmts = sorted({printed_on[r["period"]] for r in rows})
        return (str(len(rows)), str(sum(int(r["days"]) for r in rows)),
                _prose_date(a.isoformat()), _prose_date(z.isoformat()),
                a.isoformat(), z.isoformat(), str(len(stmts)), stmts[0], stmts[-1])

    def gas_audit_sample():
        listed = sorted(_module_list(root, "analysis/parse_bills.py",
                                     "SUMMARY_STATEMENTS_GAS"))
        return (str(len(_rows(root, "data/gas_bill_summary.csv"))),
                listed[0], listed[-1])

    def nbc_subset():
        periods = _json(root, "data/nbc_bill_reconciliation.json")["periods"]
        return str(len(periods)), str(sum(int(p["days"]) for p in periods))

    def gas_extremes():
        lo = min(gas, key=lambda r: float(r["therms"]))
        hi = max(gas, key=lambda r: float(r["therms"]))
        dates = sorted(r["statement_date"] for r in gas)
        return (lo["statement_date"], f"{float(lo['therms']):g}",
                hi["statement_date"], f"{float(hi['therms']):g}",
                dates[0], dates[-1])

    def meter_window():
        w = _json(root, "data/behavior_rebuild.json")["window"]
        a, z = w["start"].split(" ")[0], w["end"].split(" ")[0]
        return a, z, _prose_date(a), _prose_date(z)

    derive(("audit_periods", "audit_days", "audit_first", "audit_last",
            "audit_first_iso", "audit_last_iso", "audit_statements",
            "audit_stmt_first_iso", "audit_stmt_last_iso"),
           "data/electric_bill_summary.csv", audit_sample)
    derive(("gas_audit_statements", "gas_audit_stmt_first_iso",
            "gas_audit_stmt_last_iso"),
           "data/gas_bill_summary.csv / SUMMARY_STATEMENTS_GAS", gas_audit_sample)
    derive(("nbc_periods", "nbc_days"), "data/nbc_bill_reconciliation.json",
           nbc_subset)
    derive(("gas_min_stmt_iso", "gas_min_therms", "gas_max_stmt_iso",
            "gas_max_therms", "gas_stmt_first_iso", "gas_stmt_last_iso"),
           "data/bill_periods_gas.csv", gas_extremes)
    derive(("model_first_iso", "model_last_iso", "model_first", "model_last"),
           "data/behavior_rebuild.json window", meter_window)
    try:
        gas_audit_dates = sorted(_module_list(root, "analysis/parse_bills.py",
                                              "SUMMARY_STATEMENTS_GAS"))
    except (OSError, KeyError, ValueError, SyntaxError):
        gas_audit_dates = []
    both = (extra["audit_statements"], extra["gas_audit_statements"])
    extra["audit_bill_pdfs"] = (str(int(both[0]) + int(both[1]))
                                if all(x.isdigit() for x in both)
                                else "not determined (an audit summary is unreadable)")
    extra["e_statements_payable"] = (
        str(payable) if not_payable.isdigit()
        else "not determined (bill_decomposition.json unreadable)")

    return {
        **extra,
        "gas_audit_dates": gas_audit_dates,
        "e_period_first_mdy": f"{first.month}/{first.day}/{first:%y}",
        "e_period_last_iso": m["published_period_span"][1],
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
# Check 3: every listed site, on its own
# ---------------------------------------------------------------------------
_COMPILED = {}
_HIT_CACHE = {}
PROSE_FILES = ("README.md", "TECHNICAL.md", "index.html")


def _compiled(pattern):
    rx = _COMPILED.get(pattern)
    if rx is None:
        rx = _COMPILED[pattern] = re.compile(pattern.replace(" ", r"\s+"))
    return rx


def _site_hits(pattern, text):
    """Every match of one anchor in one text, as (span, {group: (span, value)}).
    Cached on the text's hash: the mutation loops re-check unchanged files."""
    key = (pattern, len(text), hash(text))
    hits = _HIT_CACHE.get(key)
    if hits is None:
        if len(_HIT_CACHE) > 20000:
            _HIT_CACHE.clear()
        hits = _HIT_CACHE[key] = tuple(
            (h.span(), {g: (h.span(g), h.group(g)) for g in h.groupdict()})
            for h in _compiled(pattern).finditer(text))
    return hits


def _line(text, pos):
    return text.count("\n", 0, pos) + 1


def site_findings(site, text, facts, where=None):
    """What is wrong with ONE listed site in `text`. Nothing else is consulted:
    a second site that states the same figure cannot stand in for this one."""
    _ident, rel, _kind, pattern, groups = site
    where = where or rel
    hits = _site_hits(pattern, text)
    if not hits:
        yield (f"ANCHOR NOT FOUND in {where}: the sentence was reworded or "
               f"removed, so nothing checks the {sorted(set(groups.values()))} it "
               f"stated. Update this entry's anchor to the new wording (or delete "
               f"the entry if the claim is gone); do not leave the claim unlisted")
        return
    if len(hits) > 1:
        lines = [_line(text, span[0]) for span, _ in hits]
        yield (f"ANCHOR AMBIGUOUS in {where}: it matches {len(hits)} places "
               f"(lines {lines}), so it no longer identifies one site. Lengthen "
               f"the anchor, or give the new sentence its own entry")
        return
    span, got = hits[0]
    for group, fact in groups.items():
        value = got[group][1]
        if _norm(value) != facts[fact]:
            yield (f"{where} line {_line(text, span[0])} says {value!r} for "
                   f"{fact}; the derived value is {facts[fact]!r}")


def _texts(root):
    return {rel: (pathlib.Path(root) / rel).read_text() for rel in PROSE_FILES}


def check_prose(root):
    found = []
    f = corpus_facts(root)
    texts = {}
    for site in SITES:
        def one(site=site):
            if site[1] not in texts:
                texts[site[1]] = (pathlib.Path(root) / site[1]).read_text()
            yield from site_findings(site, texts[site[1]], f)
        _guarded(found, site[0], one)
    return found


# ---------------------------------------------------------------------------
# Check 4: the census -- every corpus-shaped claim is a listed site or exempt
# ---------------------------------------------------------------------------
def _date_forms(iso):
    d = dt.date.fromisoformat(iso)
    return {iso, f"{d:%B} {d.day}, {d.year}", f"{d:%b} {d.day}, {d.year}",
            f"{d.month}/{d.day}/{d:%y}", f"{d.month}/{d.day}/{d.year}"}


def _alt(values):
    return "|".join(sorted(map(re.escape, values), key=len, reverse=True))


def census_patterns(f):
    """The second search: corpus claims found by their CURRENT values, in any
    wording. It catches a correct figure in a shape CLAIM_SHAPES does not know."""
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
        ("value:count", re.compile(
            rf"(?<![\w$.,/-])(?P<v1>{_alt(counts | words)})[- ](?:[\w-]+ ){{0,3}}?"
            rf"(?:statements?|periods?|bills?|PDFs?)\b", re.I), None),
        ("value:days", re.compile(
            rf"(?<![\w$.,/-])(?P<v1>{_alt(days)})[- ]days?\b"), None),
        ("value:date", re.compile(
            rf"(?<![\w/-])(?P<v1>{_alt(dates)})(?![\w/-])"), None),
    )


def _claims(text, f, by_value=True):
    """Every corpus-shaped claim in `text`: (kind, span, value spans, match)."""
    for kind, rx, keep in CLAIM_SHAPES + (census_patterns(f) if by_value else ()):
        for h in rx.finditer(text):
            if keep and not keep(text, h):
                continue
            values = [h.span(g) for g in ("v1", "v2")
                      if g in h.groupdict() and h.group(g) is not None]
            yield kind, h.span(), values, h


def _exempt_pattern(pattern, f):
    return re.sub(r"<<(\w+)>>", lambda x: _literal(f[x.group(1)]), pattern)


def _literal(text):
    """`text` as an anchor pattern: literal, with a space still any whitespace."""
    return re.escape(text).replace("\\ ", " ")


def _overlap(a, b):
    return a[0] < b[1] and b[0] < a[1]


def _inside(inner, outer):
    return outer[0] <= inner[0] and inner[1] <= outer[1]


def census_findings(rel, text, f, sites=None, exempt=None, where=None,
                    by_value=True):
    """(unlisted claims, exemptions that matched nothing) for one file.

    A claim is LISTED when a site owns each figure in it: the site's captured
    group overlaps that figure. A claim with no figure of its own (an "extreme")
    is listed when it lies inside a site's match. Sitting near a site is not
    enough -- the figure itself must be one a site compares."""
    sites = SITES if sites is None else sites
    exempt = EXEMPT if exempt is None else exempt
    groups, matches = [], []
    for site in sites:
        if site[1] != rel:
            continue
        for span, got in _site_hits(site[3], text):
            matches.append(span)
            groups += [s for s, _v in got.values()]
    spans, stale = [], []
    for e_rel, pattern, _why in exempt:
        if e_rel != rel:
            continue
        hits = _site_hits(_exempt_pattern(pattern, f), text)
        if not hits:
            stale.append(pattern)
        spans += [span for span, _ in hits]
    found, seen = [], set()
    for kind, span, values, h in _claims(text, f, by_value):
        if any(_inside(span, e) for e in spans):
            continue
        if values and all(any(_overlap(v, g) for g in groups) for v in values):
            continue
        if not values and any(_inside(span, m) for m in matches):
            continue
        key = values[0] if values else span
        if key in seen:
            continue
        seen.add(key)
        ctx = " ".join(text[max(0, span[0] - 60):span[1] + 40].split())
        found.append(
            f"[census:{kind}] {where or f'{rel} line {_line(text, span[0])}'}: "
            f"{' '.join(h.group(0).split())!r} is shaped like a corpus claim and "
            f"is neither a listed site nor exempt: ...{ctx}...")
    return found, stale


def check_census(root):
    """Every corpus-shaped claim in the three files is a SITES entry or an EXEMPT
    entry, whatever value it carries."""
    found = []
    f = corpus_facts(root)
    for rel, text in _texts(root).items():
        unlisted, stale = census_findings(rel, text, f)
        found += unlisted
        found += [f"[census:stale-exemption] {rel}: exemption {p!r} matches "
                  f"nothing; remove it" for p in stale]
    return found


# ---------------------------------------------------------------------------
# Check 5: corpus claims inside generated STRINGS of the corpus artifacts
# ---------------------------------------------------------------------------
_LABEL_ONLY = re.compile(
    rf"\s*(?:{ISO}|\d+/\d+/\d+ - \d+/\d+/\d+|[A-Z][a-z]{{2}} \d+, \d{{4}} - "
    rf"[A-Z][a-z]{{2}} \d+, \d{{4}}|\S+)\s*")


def _string_leaves(node, path=(), parent=None):
    """Every prose string in a JSON value: (dotted path, string, parent dict).
    A leaf that is ONLY a date, a period label or one token (a path, a key) is a
    data field, not a sentence; the extent checks above own those."""
    if isinstance(node, dict):
        for k, v in node.items():
            yield from _string_leaves(v, path + (str(k),), node)
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from _string_leaves(v, path + (str(i),), parent)
    elif isinstance(node, str) and not _LABEL_ONLY.fullmatch(node):
        yield ".".join(path), node, parent


def _record_sites(rel):
    return [x for x in ARTIFACT_RECORD_SITES if x[1] == rel]


def artifact_string_findings(rel, doc, f):
    """Site, census and extreme findings for the strings of one artifact."""
    leaves = list(_string_leaves(doc))
    name = rel.split("/")[-1]
    by_path = {}
    for site in ARTIFACT_SITES:
        if site[1] != rel:
            continue
        ident, _rel, kind, pattern, groups = site
        hits = [(path, s) for path, s, _p in leaves if _site_hits(pattern, s)]
        if len(hits) == 1:
            path, s = hits[0]
            by_path.setdefault(path, []).append(site)
            for msg in site_findings(site, s, f, where=f"{rel} key {path}"):
                yield f"[{ident}] {msg}"
        elif not hits:
            for msg in site_findings(site, "", f, where=f"{rel} (no string leaf)"):
                yield f"[{ident}] {msg}"
        else:
            yield (f"[{ident}] ANCHOR AMBIGUOUS in {rel}: it matches in "
                   f"{len(hits)} strings ({[p for p, _ in hits]}); lengthen it")
    for ident, _rel, key_rx, pattern, derive in _record_sites(rel):
        records = [x for x in leaves if re.fullmatch(key_rx, x[0])]
        if not records:
            yield (f"[{ident}] ANCHOR NOT FOUND in {rel}: no string at a key "
                   f"matching {key_rx!r}. Update this entry, or delete it if the "
                   f"generator no longer writes the claim")
        for path, s, parent in records:
            site = (ident, rel, "corpus", pattern,
                    {g: g for g in _compiled(pattern).groupindex})
            by_path.setdefault(path, []).append(site)
            try:
                own = derive(parent, f)
            except (KeyError, TypeError, ValueError) as e:
                yield (f"[{ident}] {rel} key {path}: the record's figures cannot "
                       f"be derived: {type(e).__name__}: {e}")
                continue
            for msg in site_findings(site, s, own, where=f"{rel} key {path}"):
                yield f"[{ident}] {msg}"
    live = set()
    for path, s, parent in leaves:
        exempt = [(rel, pat, why) for a_rel, key_rx, pat, why in ARTIFACT_EXEMPT
                  if a_rel == rel and re.fullmatch(key_rx, path)]
        sites = by_path.get(path, [])
        gas = f.get("gas_rows") or []
        if isinstance(parent, dict) and "therms" in parent and gas:
            # A string that calls its own record the corpus extreme is checked
            # against the corpus, not listed: the record carries the figure.
            for kind, span, _values, h in _claims(s, f, by_value=False):
                if kind != "extreme":
                    continue
                word = (h.group("x") or h.group("x2")).lower()
                pick = max if word in _MAXIMUM else min
                want = pick(float(r["therms"]) for r in gas)
                if float(parent["therms"]) != want:
                    yield (f"[{name}:string:extreme] {rel} key {path} says "
                           f"{' '.join(h.group(0).split())!r} of a record with "
                           f"{parent['therms']} therms; data/bill_periods_gas.csv "
                           f"gives {want} as the corpus "
                           f"{'maximum' if pick is max else 'minimum'}")
                exempt.append((rel, _literal(h.group(0)), ""))
        unlisted, stale = census_findings(
            rel, s, f, sites=sites, exempt=exempt, where=f"{rel} key {path}",
            by_value=False)
        live |= {p for _r, p, _w in exempt} - set(stale)
        for msg in unlisted:
            yield msg.replace("[census:", f"[{name}:string:unlisted-", 1)
    for a_rel, key_rx, pat, _why in ARTIFACT_EXEMPT:
        if a_rel == rel and pat not in live:
            yield (f"[{name}:string:stale-exemption] {rel}: exemption "
                   f"{(key_rx, pat)!r} matches nothing; remove it")


def check_artifact_strings(root):
    """Corpus counts and spans written into the artifacts' own note strings.

    A generator that hard-codes "all 29 periods" in a sentence, or calls a record
    "the highest-usage statement in the corpus", publishes a corpus claim that no
    extent field carries. Each such string is a listed ARTIFACT_SITES entry, an
    ARTIFACT_EXEMPT entry, or a failure."""
    found = []
    f = corpus_facts(root)
    for rel in ARTIFACT_STRING_FILES:
        name = rel.split("/")[-1]
        try:
            found += list(artifact_string_findings(rel, _json(root, rel), f))
        except (OSError, KeyError, TypeError, ValueError) as e:
            found.append(f"[{name}:string:unreadable] {rel}: {type(e).__name__}: {e}")
    return found


def check_tree(root):
    return (check_bill_artifacts(root) + check_downstream(root)
            + check_fixed_window(root) + check_prose(root)
            + check_artifact_strings(root))


def _ids(found):
    return {msg[1:msg.index("]")] for msg in found}


STALE_HELP = (
    "A bill-corpus refresh is incomplete, or a sentence was left behind. Rerun "
    "every generator that reads the bill corpus (WHOLE_CORPUS in this file names "
    "them), then correct the listed sentences. Do not edit an expected VALUE "
    "here: all of them are derived from data/bill_corpus_boundary.json and the "
    "bill CSVs. An ANCHOR NOT FOUND is different: the sentence was reworded, so "
    "update that entry's anchor in SITES to the new wording, in the same change.")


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
    if re.fullmatch(r"\d+/\d+/\d+", value):
        return "1/1/01"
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


def case_every_listed_site_states_its_derived_value():
    found = check_prose(ROOT)
    assert not found, (f"{len(found)} listed site(s) disagree with the corpus or "
                       f"have lost their anchor:\n  " + "\n  ".join(found)
                       + "\n" + STALE_HELP)
    kinds = sorted({s[2] for s in SITES})
    assert set(kinds) <= SITE_KINDS, kinds
    n = {k: sum(1 for s in SITES if k in s[2].split("+")) for k in
         ("corpus", "audit", "subset")}
    return (f"all {len(SITES)} listed sites in README.md, TECHNICAL.md and "
            f"index.html are found exactly once and state the derived value "
            f"({n['corpus']} full-corpus, {n['audit']} fixed-audit-sample, "
            f"{n['subset']} derived-subset)")


def case_artifact_strings_state_the_corpus():
    found = check_artifact_strings(ROOT)
    assert not found, (f"{len(found)} corpus claim(s) inside artifact strings "
                       f"disagree with the corpus, or are unlisted:\n  "
                       + "\n  ".join(found) + "\nFix the GENERATOR that writes "
                       "the string (derive the figure from its input rows), then "
                       "regenerate; do not edit the artifact or an expectation.")
    return (f"all {len(ARTIFACT_SITES)} corpus claims and "
            f"{len(ARTIFACT_RECORD_SITES)} per-record claim(s) inside the strings of "
            f"{len(ARTIFACT_STRING_FILES)} artifacts are found once and state the "
            f"derived value; every other corpus-shaped string is one of "
            f"{len(ARTIFACT_EXEMPT)} documented exemptions or a record checked "
            f"against the corpus extreme")


# ---------------------------------------------------------------------------
# Cases: the checker itself, on synthetic trees
# ---------------------------------------------------------------------------
def case_a_partial_refresh_is_reported_at_every_stale_site():
    """THE DEFECT. Two statements are added to the five bill artifacts and nothing
    else moves. Every downstream extent, every listed site and every listed
    artifact string whose figure moved must be named; the bill artifacts,
    consistent with each other, must not be; a fixed-audit site must not be."""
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
    # A site is stale only if a figure it states moved. The fixture adds two
    # CCA-era statements at the end, so the corpus start and the bundled era stay.
    moved = {k for k, v in facts_after.items()
             if isinstance(v, str) and facts_before[k] != v}
    assert {"e_statements", "e_periods", "e_days", "e_stmt_last", "e_period_last",
            "cca_statements", "cca_periods", "cca_days", "gas_periods"} <= moved, moved
    fixed = {k for k in facts_after if k.startswith(("audit_", "gas_audit_",
                                                     "nbc_", "model_"))}
    assert not fixed & moved, (
        f"a corpus refresh moved a fixed-sample fact: {sorted(fixed & moved)}")
    stale = {s[0] for s in SITES + ARTIFACT_SITES if set(s[4].values()) & moved}
    stale |= {s[0] for s in ARTIFACT_RECORD_SITES}    # every record names the size
    still = {s[0] for s in SITES + ARTIFACT_SITES if not set(s[4].values()) & moved}
    assert len(stale) >= 45, sorted(stale)
    silent = sorted((DOWNSTREAM_IDS | stale) - got)
    assert not silent, (
        f"a +2-statement refresh of the bill artifacts alone left these sites "
        f"stale and the checker said nothing about them: {silent}")
    wrong = sorted(got & BILL_IDS)
    assert not wrong, f"the refreshed bill artifacts were blamed: {wrong}"
    blamed = sorted((got & still) - before)
    assert not blamed, f"sites whose figures did not move were blamed: {blamed}"
    new = sorted(got - before)
    assert set(new) >= DOWNSTREAM_IDS, (
        f"some downstream ids were already failing before the refresh, so this "
        f"case proves nothing about them: {sorted(DOWNSTREAM_IDS - set(new))}")
    return (f"a refresh of the bill artifacts alone (+2 statements) is reported "
            f"at all {len(DOWNSTREAM_IDS)} downstream extents and all "
            f"{len(stale)} listed sites and artifact strings whose figures moved, "
            f"at none of the {len(still)} sites whose figures stayed (the fixed "
            f"audit sample among them), and at no bill artifact")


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


def _put(text, hit, values):
    """`text` with the named groups of one site hit replaced by `values`."""
    _span, got = hit
    for g in sorted(values, key=lambda g: got[g][0][0], reverse=True):
        (a, z), _old = got[g]
        text = text[:a] + values[g] + text[z:]
    return text


def _site_mutants(site, text, facts):
    """The generated mutants of ONE site in `text`, which must hold exactly one
    match of its anchor: (label, mutated text, a string its report must contain).

    First the site is set to its derived values, so the result does not depend on
    whether the committed text is right today. Then:
      value     each figure alone moves; the wording stays.
      wording   a word is inserted between the first figure and what follows it
                (before it, when the anchor ends on the figure); the value stays.
      both      the reviewer's counterexample: a new value AND a new wording.
      removed   every line the anchor touches is deleted.
      doubled   the sentence appears a second time, so the anchor is ambiguous."""
    pattern, groups = site[3], site[4]
    right = {g: facts[fact] for g, fact in groups.items()}
    base = _put(text, _site_hits(pattern, text)[0], right)
    hits = _site_hits(pattern, base)
    assert len(hits) == 1, f"{site[0]}: writing the derived values broke the anchor"
    hit = hits[0]
    yield "right", base, None
    for g in groups:
        wrong = _moved(right[g])
        assert _norm(wrong) != right[g], (site[0], g, wrong)
        yield f"value:{g}", _put(base, hit, {g: wrong}), repr(wrong)
    (m0, m1), got = hit
    first = min(got, key=lambda g: got[g][0][0])

    def reworded(t, shift=0):
        (a, z), _v = got[first]
        z += shift
        return (t[:z] + " billing" + t[z:] if z < m1 + shift
                else t[:a] + "billing " + t[a:])
    yield "wording", reworded(base), "ANCHOR NOT FOUND"
    wrong = _moved(right[first])
    yield ("both", reworded(_put(base, hit, {first: wrong}),
                            len(wrong) - len(got[first][1])), "ANCHOR NOT FOUND")
    a = base.rfind("\n", 0, m0) + 1
    z = base.find("\n", m1)
    z = len(base) if z < 0 else z + 1
    yield "removed", base[:a] + base[z:], "ANCHOR NOT FOUND"
    yield "doubled", base + "\n" + base[m0:m1] + "\n", "ANCHOR AMBIGUOUS"


def case_every_listed_site_reports_each_of_its_mutations():
    """MUTATION, GENERATED. Every listed site: its value alone, its wording alone,
    both, its removal and its duplication are each reported BY THAT SITE. No other
    site is consulted, so a second sentence that states the same figure cannot
    make a mutated one pass."""
    facts = corpus_facts(ROOT)
    texts = _texts(ROOT)
    probes, silent, unprobed = 0, [], []
    for site in SITES:
        text = texts[site[1]]
        if len(_site_hits(site[3], text)) != 1:
            unprobed.append(site[0])
            continue
        for label, mutant, needle in _site_mutants(site, text, facts):
            got = list(site_findings(site, mutant, facts))
            ok = (not got) if needle is None else (
                len(got) == 1 and needle in got[0])
            if not ok:
                silent.append(f"{site[0]} <- {label}: {got}")
            probes += 1
    assert not unprobed, (
        f"{len(unprobed)} site(s) do not match exactly once in the committed "
        f"text, so they cannot be mutated (see the listed-site case): {unprobed}")
    assert not silent, (
        f"{len(silent)} mutation(s) of a listed site were not reported as "
        f"expected:\n  " + "\n  ".join(silent))
    return (f"each of the {len(SITES)} listed sites passes at its derived value "
            f"and reports a moved value, a reworded sentence, both at once, a "
            f"removed sentence and a duplicated anchor ({probes} generated probes)")


def case_the_round_three_counterexample_is_reported():
    """The reviewer's edit, end to end through the public checks: one sentence of
    TECHNICAL.md gets a different count AND a different noun phrase. Round 2
    stayed silent; the listed site and the census must both speak."""
    rx = re.compile(r"for all (\d+) periods, so its systematic")
    with tempfile.TemporaryDirectory() as tmp:
        root = _copy_tree(tmp)
        p = root / "TECHNICAL.md"
        text = p.read_text()
        hits = rx.findall(text)
        assert len(hits) == 1, (
            f"the counterexample sentence is no longer in TECHNICAL.md "
            f"({len(hits)} matches); point this case at its new wording")
        before = set(check_tree(root)) | set(check_census(root))
        edited = f"for all {int(hits[0]) + 2} billing periods, so its systematic"
        p.write_text(rx.sub(edited, text))
        tree = set(check_tree(root)) - before
        census = set(check_census(root)) - before
    assert len(tree) == 1 and "ANCHOR NOT FOUND" in next(iter(tree)), tree
    assert len(census) == 1 and "census:count" in next(iter(census)), census
    return (f"'for all {hits[0]} periods' -> 'for all {int(hits[0]) + 2} billing "
            f"periods' in TECHNICAL.md is reported by its listed site (anchor not "
            f"found) and by the census (unlisted claim)")


def case_every_corpus_shaped_claim_is_listed_or_exempt():
    """CENSUS. A corpus-shaped claim is found by its WORDING, whatever value it
    carries, and must be a listed site or a documented exemption. Proves the
    census is not vacuous: a new sentence with a WRONG figure, and a current
    figure in a new wording, are each reported in each of the three files."""
    found = check_census(ROOT)
    assert not found, (
        f"{len(found)} corpus-shaped claim(s) are neither a listed site nor "
        f"exempt. Add a SITES entry that derives the figure, or an EXEMPT entry "
        f"that says what it is:\n  " + "\n  ".join(found))
    f = corpus_facts(ROOT)
    n_periods, n_stmts = int(f["e_periods"]) + 2, int(f["e_statements"]) + 3
    wrong = (
        f"A later note counts {n_periods} billing periods.",
        f"It reconciles all {n_stmts} statements.",
        f"The {n_stmts}-statement corpus is larger.",
        f"The statement corpus spans {int(f['e_days']) + 47:,} days.",
        "Statements on file run from March 3, 2021 through April 4, 2022.",
        "The record covers 2021-03-03..2022-04-04.",
        "That one is the highest-usage statement in the corpus.",
    )
    current = (
        f"A later note says {f['e_period_last']}.",
        f"A later note says {f['manifest']['published_statement_span'][1]}.",
        f"A later note says {f['e_statements']} electric statement.",
    )
    benign = ("The 2026 statement arrived late.", "One period ended early.",
              "The meter recorded 365 days of interval data.")
    pad = "filler " * 12            # keeps one probe out of the next one's reach
    reached = probes = 0
    for rel, text in _texts(ROOT).items():
        reached += sum(1 for _ in _claims(text, f))
        last = (text + "\n").count("\n")
        for batch, reported in ((wrong + current, True), (benign, False)):
            body = text + "\n" + "".join(pad + p + "\n" for p in batch)
            got, _stale = census_findings(rel, body, f)
            lines = sorted(int(re.search(r" line (\d+):", x).group(1)) for x in got)
            want = [last + 1 + k for k in range(len(batch))] if reported else []
            assert lines == want, (
                f"{rel}: each injected sentence must be reported exactly once "
                f"and no benign one at all; lines {want} expected, got {got}")
            probes += len(batch) if reported else 0
    assert reached >= 250, reached
    with tempfile.TemporaryDirectory() as tmp:
        root = _copy_tree(tmp)
        (root / "README.md").write_text(
            (root / "README.md").read_text() + "\nA note on 99 billing periods.\n")
        got = check_census(root)
        assert len(got) == 1 and "README.md" in got[0], got
    stale = EXEMPT + ((_R, r"no sentence says this about 7 statements", "probe"),)
    _got, unused = census_findings(_R, _texts(ROOT)[_R], f, exempt=stale)
    assert unused == [stale[-1][1]], unused
    return (f"all {reached} corpus-shaped claims in README.md, TECHNICAL.md and "
            f"index.html (found by wording, and by current value) are one of "
            f"{len(SITES)} listed sites or {len(EXEMPT)} documented exemptions; "
            f"{probes} injected sentences, {len(wrong)} of them with a wrong "
            f"figure, are each reported in each file")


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


def _dotted(doc, path, value=None, write=False):
    keys = path.split(".")
    for k in keys[:-1]:
        doc = doc[int(k)] if isinstance(doc, list) else doc[k]
    k = int(keys[-1]) if isinstance(doc, list) else keys[-1]
    if write:
        doc[k] = value
    return doc[k]


def case_every_artifact_string_claim_reports_each_of_its_mutations():
    """MUTATION, GENERATED. Every listed artifact string: value, wording, both,
    removal and duplication are reported under its id. A new wrong claim written
    into any artifact is reported. A record called the corpus extreme is checked
    against data/bill_periods_gas.csv."""
    facts = corpus_facts(ROOT)
    probes, silent, unprobed = 0, [], []
    docs = {rel: _json(ROOT, rel) for rel in ARTIFACT_STRING_FILES}
    for site in ARTIFACT_SITES:
        ident, rel, _kind, pattern, _groups = site
        where = [path for path, s, _p in _string_leaves(docs[rel])
                 if len(_site_hits(pattern, s)) == 1]
        if len(where) != 1:
            unprobed.append(ident)
            continue
        original = _dotted(docs[rel], where[0])
        for label, mutant, needle in _site_mutants(site, original, facts):
            _dotted(docs[rel], where[0], mutant, write=True)
            got = [x for x in artifact_string_findings(rel, docs[rel], facts)
                   if x.startswith(f"[{ident}]")]
            ok = (not got) if needle is None else (
                len(got) == 1 and needle in got[0])
            if not ok:
                silent.append(f"{ident} <- {label}: {got}")
            probes += 1
        _dotted(docs[rel], where[0], original, write=True)
    for ident, rel, key_rx, pattern, derive in ARTIFACT_RECORD_SITES:
        records = [(path, s, parent) for path, s, parent
                   in _string_leaves(docs[rel]) if re.fullmatch(key_rx, path)]
        if not records or any(len(_site_hits(pattern, s)) != 1
                              for _p, s, _d in records):
            unprobed.append(ident)
            continue
        for path, original, parent in records:
            own = derive(parent, facts)
            site = (ident, rel, "corpus", pattern, {g: g for g in own})
            for label, mutant, needle in _site_mutants(site, original, own):
                _dotted(docs[rel], path, mutant, write=True)
                got = [x for x in artifact_string_findings(rel, docs[rel], facts)
                       if x.startswith(f"[{ident}]") and f"key {path}" in x]
                ok = (not got) if needle is None else (
                    len(got) == 1 and needle in got[0])
                if not ok:
                    silent.append(f"{ident} at {path} <- {label}: {got}")
                probes += 1
            _dotted(docs[rel], path, original, write=True)
        gone = json.loads(json.dumps(docs[rel]))
        for path, _s, _d in records:
            _dotted(gone, path, "", write=True)
            gone_parent = _dotted(gone, path.rsplit(".", 1)[0])
            del gone_parent[path.rsplit(".", 1)[1]]
        got = [x for x in artifact_string_findings(rel, gone, facts)
               if x.startswith(f"[{ident}]")]
        assert len(got) == 1 and "ANCHOR NOT FOUND" in got[0], got
    site = ARTIFACT_SITES[0]
    doc = json.loads(json.dumps(docs[site[1]]))
    twin = next(s for _p, s, _d in _string_leaves(doc) if _site_hits(site[3], s))
    doc["zz_twin"] = twin
    got = [x for x in artifact_string_findings(site[1], doc, facts)
           if x.startswith(f"[{site[0]}]")]
    assert len(got) == 1 and "ANCHOR AMBIGUOUS" in got[0], got
    assert not unprobed, (
        f"{len(unprobed)} listed artifact string(s) do not match exactly once in "
        f"the committed artifact (see the artifact-string case): {unprobed}")
    assert not silent, "not reported as expected:\n  " + "\n  ".join(silent)
    injected = 0
    for rel, doc in docs.items():
        before = set(artifact_string_findings(rel, doc, facts))
        doc = json.loads(json.dumps(doc))
        doc["zz_probe"] = (f"a note that counts all {int(facts['e_periods']) + 2} "
                           f"billing periods on file")
        new = set(artifact_string_findings(rel, doc, facts)) - before
        assert len(new) == 1 and "unlisted-count" in next(iter(new)), (rel, new)
        injected += 1
    therms = [float(r["therms"]) for r in facts["gas_rows"]]
    for word, right, off in (("highest", max(therms), min(therms)),
                             ("lowest", min(therms), max(therms))):
        for value, want in ((right, 0), (off, 1)):
            doc = {"evidence": [{"note": f"the {word}-usage statement in the corpus",
                                 "therms": value}]}
            got = [x for x in artifact_string_findings(_AE, doc, facts)
                   if ":string:extreme]" in x or "unlisted-" in x]
            assert len(got) == want, (word, value, got)
    doc = {"note": "a statement well below the corpus maximum"}
    got = [x for x in artifact_string_findings(_AE, doc, facts) if "unlisted-" in x]
    assert len(got) == 1 and "unlisted-extreme" in got[0], got
    return (f"each of the {len(ARTIFACT_SITES)} listed artifact strings and "
            f"{len(ARTIFACT_RECORD_SITES)} per-record claim(s) reports "
            f"its mutations ({probes} generated probes); a wrong count injected "
            f"into each of {injected} artifacts is reported; a record called the "
            f"corpus extreme is accepted only at the corpus maximum or minimum")


def case_a_removed_sentence_or_extent_field_fails_closed():
    """A check that cannot find what it checks must fail, not pass empty."""
    site = next(s for s in SITES
                if s[1] == "README.md" and "e_stmt_first" in s[4].values())
    with tempfile.TemporaryDirectory() as tmp:
        root = _copy_tree(tmp)
        readme = root / "README.md"
        text = readme.read_text()
        assert "The broader bill corpus contains" in text
        readme.write_text(text.replace(
            "The broader bill corpus contains", "The corpus holds"))
        got = [x for x in check_prose(root) if x.startswith(f"[{site[0]}]")]
        assert len(got) == 1 and "ANCHOR NOT FOUND in README.md" in got[0], got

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

        (root / "data/electric_bill_summary.csv").unlink()
        audit = {s[0] for s in SITES if "audit_periods" in s[4].values()}
        got = _ids(check_prose(root))
        assert audit and audit <= got, sorted(audit - got)

        (root / "data/irreducible_bill.json").write_text("{not json")
        (root / "data/tou_audit_summary.json").write_text("[1, 2]")
        got = [x for x in check_artifact_strings(root) if ":string:unreadable]" in x]
        assert len(got) == 1 and "irreducible_bill.json" in got[0], got
    return ("a reworded corpus sentence, an artifact that dropped its extent "
            "field, a missing artifact, a missing audit summary (every "
            "fixed-audit site then fails, none passes empty) and an artifact "
            "that is no longer JSON are each reported under their own id")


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
    case_every_listed_site_states_its_derived_value,
    case_artifact_strings_state_the_corpus,
    case_every_corpus_shaped_claim_is_listed_or_exempt,
    case_a_partial_refresh_is_reported_at_every_stale_site,
    case_a_manifest_the_bill_csvs_do_not_match_is_reported,
    case_every_listed_site_reports_each_of_its_mutations,
    case_the_round_three_counterexample_is_reported,
    case_every_artifact_string_claim_reports_each_of_its_mutations,
    case_every_manifest_extent_is_detected_when_mutated,
    case_every_artifact_extent_is_detected_when_mutated,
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
