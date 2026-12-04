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
                    anchor and fails under its own id. Entries have separate
                    derivations by kind: the FULL corpus, the FIXED 13-period
                    annual audit sample, derived subsets, the fixed statement
                    pair, the true-up years, and other datasets.
  check_census()    finds corpus-SHAPED claims by wording, whatever value they
                    carry ("<N> statements", "<N> billing periods", "<N>-period",
                    "<N> days" near a corpus word, "<date> through <date>",
                    "highest-usage statement in the corpus"), and separately by
                    current value in any wording. Every hit must be a listed
                    site or an EXEMPT entry: exact text, with the
                    reason no site derives it.
  check_artifact_strings()  applies the same two steps to the note strings the
                    corpus artifacts carry, where a generator can hard-code a
                    count that no extent field records.

Generated cases mutate every listed site (value only, wording only, both, sentence
removed, anchor duplicated) and inject wrong claims into every scanned prose file and every
artifact; a mutation that is not reported fails the suite.

NO EXEMPTION ACCEPTS A NUMBER IT DOES NOT SPELL OUT (issue #321, round 4). Round 3
left a digit wildcard inside EXEMPT patterns: "real gas corpus has <any digits>
statements with a mid-cycle" passed at 31 where data/bill_gas_detail.csv gives 12.
Every exemption was re-read and is now one of:

  derived at a site   the figure has a tracked source, so the sentence became a
                      SITES entry: split-rate gas statements, the fixed statement
                      pair, the two settlement statements, the two-period stub
                      statement, the periods on each side of the TOU window
                      change, the true-up years, the gas evidence statements, the
                      matched gas statement, the Charge Stats and solar dataset
                      windows.
  exact text          EXEMPT entries are literal: wording whose number names a
                      structure, a pinned figure no tracked file records, or
                      dated history. Each pins the number of places it matches.
  derived exemption   every number in the pattern is a <<fact>>.

_loose_wildcards() rejects, in every anchor and exemption, any construct that
matches a character the pattern neither spells out nor captures in a compared
group. A generated case changes every number inside every exempted text, one at
a time, and fails when the checker stays silent. A figure a site cannot derive is
pinned with "=<value>" and a SITE_PINS reason.

WHAT THIS STILL CANNOT CATCH. (1) A NEW sentence that states a wrong corpus size
in a wording outside CLAIM_SHAPES: a count with no statement/period/bill/PDF noun
("each of the other 26 contains ..."), a singular noun, a day total under 100 or
with no corpus word within 60 characters, a number written as a word above
twenty, a four-digit number from 1900 to 2099 before the noun (read as a year).
Listed sites of those shapes ARE checked; only an unlisted new one is
invisible. (2) Whether a PINNED figure is right: a pin (an EXEMPT entry of class
wording, pinned or history, or a "=<value>" site fact) fails when its text
changes and names the source to read, but it derives nothing, so a figure that
was wrong when it was pinned stays wrong. (3) Whether a derived figure's SOURCE
is right where the source is itself an artifact value and not a bill row: the
true-up-year sites trust the statement lists in data/irreducible_bill.json, the
Charge Stats sites trust the window string in data/extra_results.json (a
transcription of app data), the window-change sites trust the date in
data/reprice_by_vintage.json. The regeneration gate owns those. (4) Figures in a
listed or exempt sentence that are not corpus-shaped and that no group captures
(a dollar amount, a rate, a kWh total). (5) An exempt wording removed in one
place and added in another: the pinned count is unchanged. (6) Whether an anchor
is attached to the right fact: that is a reading of the sentence, made once when
the entry is written. (7) Strings in artifacts outside ARTIFACT_STRING_FILES,
and an artifact string that is one bare token or one bare date (a data field;
the extent checks own those they name). Every tracked .md and .html file is
in PROSE_FILES (issue #324: the root documents by name, research/ by a scan);
case_every_tracked_document_is_scanned fails when one is added and not read.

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
import subprocess
import sys
import tempfile

try:                                    # the regex parser moved in Python 3.11
    from re import _parser as _sre_parse
except ImportError:                     # pragma: no cover - Python <= 3.10
    import sre_parse as _sre_parse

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
#            pair    the two statements bill_decomposition.py compares.
#            trueup  the utility's annual NEM true-up years
#                    (data/irreducible_bill.json true_up_years).
#            other   another dataset's window (Charge Stats, solar production).
#   fact     a key of corpus_facts(): the value the group must equal. "=<value>"
#            pins a literal instead and needs a SITE_PINS reason.
#
# EVERY figure in an anchor sits in a named group that is compared. A `\d+`
# outside a group would accept any value; _loose_wildcards() rejects it.
#
# Every entry is checked on its own. No entry can be satisfied by another site.
# ---------------------------------------------------------------------------
_T, _I, _R = "TECHNICAL.md", "index.html", "README.md"
_P = "research/privacy-linkage-review.md"
_G, _RP, _TP = "GLOSSARY.md", "reusable-prompt.md", "report-template.html"
_SB = "research/sb868-portable-solar-storage.md"
_SV = "research/service-voltage.md"
_XN = "research/extended-research-notes.md"
_RR = "research/rates-reference.md"
_PC = "research/sdge-plan-comparison-capture.md"
_DC = "DATA-SOURCES-CHEATSHEET.md"

# THE PROSE FILES (issue #324). Every tracked document that can state a corpus
# count or span is scanned: the root documents by name, research/ by a SCAN of
# the directory, so a new research note is covered when it is added.
# case_every_tracked_document_is_scanned compares this with `git ls-files`.
RESEARCH_FILES = tuple(sorted(
    "research/" + x.name for x in (ROOT / "research").glob("*.md")))
PROSE_FILES = (_R, _T, _I, _G, "CLAUDE.md", _RP, _TP, "AGENTS.md", _DC,
               "REPORT-REQUIREMENTS.md",
               "private/README.md") + RESEARCH_FILES
SITES = (
    ("README.md:audit_first:bill-audit-covers", _R, "audit+corpus",
     r"bill audit covers (?P<g1>[A-Z][a-z]+ \d{1,2}, "
     r"\d{4})–(?P<g2>[A-Z][a-z]+ \d{1,2}, \d{4})\. The broader bill corpus "
     r"contains (?P<g3>\d+) electric statements, dated (?P<g4>[A-Z][a-z]+ "
     r"\d{1,2}, \d{4})–(?P<g5>[A-Z][a-z]+ \d{1,2}, \d{4}), covering service "
     r"from (?P<g6>[A-Z][a-z]+ \d{1,2}, \d{4}) through (?P<g7>[A-Z][a-z]+ "
     r"\d{1,2}, \d{4})\. Its (?P<g8>\d+) billing periods cover "
     r"(?P<g9>\d+) days with no gap",
     {"g1": "audit_first", "g2": "audit_last", "g3": "e_statements", "g4":
      "e_stmt_first", "g5": "e_stmt_last", "g6": "e_period_first", "g7":
      "e_period_last", "g8": "e_periods", "g9": "e_days"}),
    ("README.md:audit_statements:parsed-from-the", _R, "audit",
     r"parsed from the (?P<g1>\d+) detailed electric bills \| \|",
     {"g1": "audit_statements"}),
    ("README.md:audit_statements:audit-figures", _R, "audit",
     r"the fixed (?P<g1>\d+)\-statement audit figures \(service "
     r"(?P<g2>\d{4}-\d\d-\d\d) to (?P<g3>\d{4}-\d\d-\d\d)\), each",
     {"g1": "audit_statements", "g2": "audit_first_iso", "g3": "audit_last_iso"}),
    ("README.md:audit_statements:audit-window", _R, "audit",
     r"over the fixed (?P<g1>\d+)\-statement audit window \(service "
     r"(?P<g2>\d{4}-\d\d-\d\d) to (?P<g3>\d{4}-\d\d-\d\d)\) \(non",
     {"g1": "audit_statements", "g2": "audit_first_iso", "g3": "audit_last_iso"}),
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
     r"not a figure from the (?P<g1>\d+) CCA statements\. This is what the "
     r"(?P<g2>\d+) statements on file show, not a",
     {"g1": "cca_statements", "g2": "cca_statements"}),
    ("TECHNICAL.md:cca_statements:moving-the-same", _T, "corpus",
     r"comparison table moving on the same (?P<g1>\d+) statements \(summer",
     {"g1": "cca_statements"}),
    ("TECHNICAL.md:bundled_periods:direction-b-two-sources", _T, "corpus",
     r"Direction B prices the (?P<g1>\d+) bundled periods' usage \((?P<g2>\d+) "
     r"days, (?P<g3>\d+/\d+/\d+)–(?P<g4>\d+/\d+/\d+)\) at the flat rate CEA "
     r"charged later \((?P<g5>\d+/\d+/\d+)–(?P<g6>\d+/\d+/\d+)\); no CCA rate of "
     r"the same date exists for any of those (?P<g7>\d+) days\.",
     {"g1": "bundled_periods", "g2": "bundled_days", "g3": "e_period_first_mdy",
      "g4": "bundled_period_last_mdy", "g5": "cca_period_first_mdy",
      "g6": "e_period_last_mdy", "g7": "bundled_days"}),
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
     r"\(modeled · same\-date bill rates, (?P<g1>\d+) billed days against "
     r"Direction B's (?P<g2>\d+), with",
     {"g1": "cca_days", "g2": "bundled_days"}),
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
    ("TECHNICAL.md:gas_audit_statements:restricted-throughout", _T, "audit",
     r"throughout to the (?P<g1>\d+) gas statements of the fixed audit "
     r"\(service (?P<g2>\d{4}-\d\d-\d\d) to (?P<g3>\d{4}-\d\d-\d\d), the same "
     r"window `heat_pump_",
     {"g1": "gas_audit_statements", "g2": "gas_audit_first_iso", "g3":
      "gas_audit_last_iso"}),
    ("TECHNICAL.md:gas_audit_statements:printed-therms", _T, "audit",
     r"printed therms of the (?P<g1>\d+) gas \*statements\* in the fixed audit "
     r"\(service (?P<g2>\d{4}-\d\d-\d\d) to (?P<g3>\d{4}-\d\d-\d\d)\) sum to",
     {"g1": "gas_audit_statements", "g2": "gas_audit_first_iso", "g3":
      "gas_audit_last_iso"}),
    ("TECHNICAL.md:audit_first_iso:package-basis", _T, "audit",
     r"billed baseline \$3,282 for service (?P<g1>\d{4}-\d\d-\d\d) through "
     r"(?P<g2>\d{4}-\d\d-\d\d), a different window",
     {"g1": "audit_first_iso", "g2": "audit_last_iso"}),
    ("TECHNICAL.md:audit_first_iso:non-comparable-actual", _T, "audit",
     r"\$3,282 actual \(service (?P<g1>\d{4}-\d\d-\d\d) to "
     r"(?P<g2>\d{4}-\d\d-\d\d), billed at each",
     {"g1": "audit_first_iso", "g2": "audit_last_iso"}),
    ("TECHNICAL.md:audit_statements:fixed-statement-audit", _T, "audit",
     r"share of the fixed (?P<g1>\d+)\-statement audit of actual bills \(service "
     r"(?P<g2>\d{4}-\d\d-\d\d) to (?P<g3>\d{4}-\d\d-\d\d)\) and of",
     {"g1": "audit_statements", "g2": "audit_first_iso", "g3": "audit_last_iso"}),
    ("TECHNICAL.md:audit_statements:not-the-latest", _T, "audit",
     r"so it is not the latest (?P<g1>\d+) statements in "
     r"`data/bill_periods_electric\.csv`",
     {"g1": "audit_statements"}),
    ("TECHNICAL.md:audit_first_iso:over-the-audit-window", _T, "audit",
     r"Over the audit window \(service (?P<g1>\d{4}-\d\d-\d\d) to "
     r"(?P<g2>\d{4}-\d\d-\d\d)\) the strict floor",
     {"g1": "audit_first_iso", "g2": "audit_last_iso"}),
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
    ("TECHNICAL.md:audit_first_iso:actual-covers-service", _T, "audit",
     r"actual covers service (?P<g1>\d{4}-\d\d-\d\d) to (?P<g2>\d{4}-\d\d-\d\d), "
     r"billed at each period's own rates, which",
     {"g1": "audit_first_iso", "g2": "audit_last_iso"}),
    ("TECHNICAL.md:audit_periods:one-these", _T, "audit",
     r"one of these (?P<g1>\d+) periods\. The term is a measured",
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
    ("TECHNICAL.md:audit_statements:summaries-already-use", _T, "audit",
     r"already use: service (?P<g1>\d{4}-\d\d-\d\d) to (?P<g2>\d{4}-\d\d-\d\d) "
     r"\((?P<g3>\d+) statements;",
     {"g1": "audit_first_iso", "g2": "audit_last_iso", "g3": "audit_statements"}),
    ("TECHNICAL.md:audit_periods:the-window-covers", _T, "audit",
     r"the window covers (?P<g1>\d+) periods\)\. The window is",
     {"g1": "audit_periods"}),
    ("README.md:audit_fee_periods:fixed-charges-billed", _R, "audit",
     r"Monthly Service Fee in (?P<g1>\d+) periods, then \$213\.43 of the per\-day Base "
     r"Services Charge that replaced it in (?P<g2>\d+) periods\)",
     {"g1": "audit_fee_periods", "g2": "audit_bsc_periods"}),
    ("TECHNICAL.md:audit_fee_periods:fee-and-daily-charge", _T, "audit",
     r"audit window, (?P<g1>\d+) of (?P<g0>\d+) periods billed the flat Monthly Service Fee "
     r"\(`strictly_irreducible_monthly_service_fee_usd` = \$50\.67\) and (?P<g2>\d+) "
     r"billed the per\-day",
     {"g0": "audit_periods", "g1": "audit_fee_periods", "g2": "audit_bsc_periods"}),
    ("TECHNICAL.md:audit_first_iso:month-level-detail", _T, "audit",
     r"fixed bill audit's periods \(service (?P<g1>\d{4}-\d\d-\d\d) to "
     r"(?P<g2>\d{4}-\d\d-\d\d)\) and are not the trigger",
     {"g1": "audit_first_iso", "g2": "audit_last_iso"}),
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
     r"\d{4})–(?P<g2>[A-Z][a-z]+ \d{1,2}, \d{4}); each period",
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
     r"comparison uses same\-date bill rates across (?P<g1>\d+) days\. The CCA",
     {"g1": "cca_days"}),
    ("index.html:audit_statements:baseline-uses", _I, "audit",
     r"baseline uses (?P<g1>\d+) detailed electric statements covering "
     r"(?P<g2>\d+) billing periods, (?P<g3>[A-Z][a-z]+ \d{1,2}, \d{4}) to "
     r"(?P<g4>[A-Z][a-z]+ \d{1,2}, \d{4})\. Those periods total exactly "
     r"(?P<g5>\d+) days\. The longer",
     {"g1": "audit_statements", "g2": "audit_periods", "g3": "audit_first", "g4":
      "audit_last", "g5": "audit_days"}),
    ("index.html:e_statements:full-corpus-of", _I, "corpus",
     r"below use the full corpus of (?P<g1>\d+) statements\. Its (?P<g2>\d+) "
     r"billing periods cover (?P<g3>\d+) days of service, "
     r"(?P<g4>[A-Z][a-z]+ \d{1,2}, \d{4}) to (?P<g5>[A-Z][a-z]+ \d{1,2}, "
     r"\d{4}), with no gap",
     {"g1": "e_statements", "g2": "e_periods", "g3": "e_days", "g4":
      "e_period_first", "g5": "e_period_last"}),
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
    ("index.html:bundled_periods:direction-b-row", _I, "corpus",
     r"Direction B — the (?P<g1>\d+) bundled\-era periods on file \(May",
     {"g1": "bundled_periods"}),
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
     r" (?P<g2>\d+) days from May",
     {"g1": "bundled_periods", "g2": "bundled_days"}),
    ("index.html:cca_statements:stayed-flat-across", _I, "corpus",
     r"in cell coverage\.</p> <p>CEA's charged rate stayed flat across (?P<g1>\d+) "
     r"statements\. Period",
     {"g1": "cca_statements"}),
    ("index.html:cca_periods:statement-one-its", _I, "corpus",
     r"statement is one of its (?P<g1>\d+) periods\. Its five",
     {"g1": "cca_periods"}),
    ("index.html:cca_periods:cent-twelve-the", _I, "corpus",
     r"to the cent\. Twelve of the (?P<g1>\d+) priced periods favor CEA,",
     {"g1": "cca_periods"}),
    ("index.html:cca_days:statement-belongs-the", _I, "corpus",
     r"<p>This statement belongs to the (?P<g1>\d+)\-day comparison above\. "
     r"Across",
     {"g1": "cca_days"}),
    ("index.html:e_statements_payable:required-exactly", _I, "corpus",
     r"is required on exactly (?P<g1>\w+) statements in this corpus, "
     r"(?P<g2>[A-Z][a-z]+ \d{1,2}, \d{4}) and (?P<g3>[A-Z][a-z]+ \d{1,2}, "
     r"\d{4})\. Both",
     {"g1": "e_statements_payable", "g2": "settle_first", "g3": "settle_last"}),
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
    ("index.html:gas_audit_statements:annual-gas-baseline-bill", _I, "audit",
     r"The (?P<g1>\d+) statements in the annual gas baseline bill",
     {"g1": "gas_audit_statements"}),
    # -- round 4: figures the round-3 EXEMPT list accepted at any value ------
    ("TECHNICAL.md:gas_split_statements:mid-cycle", _T, "corpus",
     r"real gas corpus has (?P<g1>\d+) statements with a mid\-cycle Gas Service "
     r"rate change",
     {"g1": "gas_split_statements"}),
    ("TECHNICAL.md:pair_current_stmt_iso:exactly-one-comma", _T, "pair",
     r"for exactly one CCA statement, (?P<g1>\d{4}-\d\d-\d\d), against exactly one "
     r"bundled statement, (?P<g2>\d{4}-\d\d-\d\d); read",
     {"g1": "pair_current_stmt_iso", "g2": "pair_base_stmt_iso"}),
    ("TECHNICAL.md:pair_current_stmt_iso:exactly-one-paren", _T, "pair",
     r"for exactly one CCA statement \((?P<g1>\d{4}-\d\d-\d\d)\) against exactly "
     r"one bundled statement \((?P<g2>\d{4}-\d\d-\d\d)\), publishing",
     {"g1": "pair_current_stmt_iso", "g2": "pair_base_stmt_iso"}),
    ("TECHNICAL.md:pair_base_stmt_iso:statements-own", _T, "pair",
     r"The (?P<g1>\d{4}-\d\d-\d\d) \(bundled\) statement's own",
     {"g1": "pair_base_stmt_iso"}),
    ("TECHNICAL.md:pair_base_stmt_iso:franchise-fee", _T, "pair",
     r"\(bundled, (?P<g1>\d{4}-\d\d-\d\d): \$",
     {"g1": "pair_base_stmt_iso"}),
    ("TECHNICAL.md:pair_base_label:bundled-period", _T, "pair",
     r"billing periods, `(?P<g1>\d+/\d+/\d+ - \d+/\d+/\d+)` \((?P<g2>\d+) days, "
     r"bundled, net",
     {"g1": "pair_base_label", "g2": "pair_base_days"}),
    ("TECHNICAL.md:pair_current_label:cca-period", _T, "pair",
     r"and `(?P<g1>\d+/\d+/\d+ - \d+/\d+/\d+)` \((?P<g2>\d+) days, CCA, net",
     {"g1": "pair_current_label", "g2": "pair_current_days"}),
    ("TECHNICAL.md:settle_first_iso:the-other-two", _T, "corpus",
     r"and the other (?P<g1>\w+), (?P<g2>\d{4}-\d\d-\d\d) and "
     r"(?P<g3>\d{4}-\d\d-\d\d), are annual settlements",
     {"g1": "e_statements_payable", "g2": "settle_first_iso", "g3": "settle_last_iso"}),
    ("TECHNICAL.md:stub_stmt_iso:bills-two-periods", _T, "corpus",
     r"one statement \((?P<g1>\d{4}-\d\d-\d\d)\) bills (?P<g2>\w+) periods",
     {"g1": "stub_stmt_iso", "g2": "stub_periods"}),
    ("TECHNICAL.md:stub_periods:can-hold", _T, "corpus",
     r"One statement can hold (?P<g1>\w+) billing periods when a rate change splits "
     r"it: the (?P<g2>[A-Z][a-z]{2} \d{4}) statement yields `(?P<g3>\d+/\d+/\d+ - "
     r"\d+/\d+/\d+)` and `(?P<g4>\d+/\d+/\d+ - \d+/\d+/\d+)`\.",
     {"g1": "stub_periods", "g2": "stub_stmt_my", "g3": "stub_label_1", "g4":
      "stub_label_2"}),
    ("TECHNICAL.md:stub_stmt_iso:carries", _T, "corpus",
     r"The (?P<g1>\d{4}-\d\d-\d\d) statement carries (?P<g2>\w+) billing periods "
     r"\(a (?P<g3>\d+)\-day stub then a (?P<g4>\d+)\-day remainder\)",
     {"g1": "stub_stmt_iso", "g2": "stub_periods", "g3": "stub_days_1", "g4":
      "stub_days_2"}),
    ("TECHNICAL.md:stub_stmt_iso:splits-into", _T, "corpus",
     r"statements; (?P<g1>\d{4}-\d\d-\d\d) splits into (?P<g2>\w+) periods, both",
     {"g1": "stub_stmt_iso", "g2": "stub_periods"}),
    ("TECHNICAL.md:rc_before:residual-concentration", _T, "audit",
     r"falls in the (?P<g1>\d+) periods ending before (?P<g2>\d{4}-\d\d-\d\d), and "
     r"the (?P<g3>\d+) periods ending on or after",
     {"g1": "rc_before", "g2": "rc_date_iso", "g3": "rc_after"}),
    ("TECHNICAL.md:gas_evidence_n:read-directly", _T, "subset",
     r"charges\.\*\* (?P<g1>\w+) real gas bill PDFs were read directly \(a "
     r"(?P<g2>\d+)\-therm summer statement and a (?P<g3>\d+)\-therm winter "
     r"statement,",
     {"g1": "gas_evidence_n", "g2": "gas_evidence_therms_1", "g3":
      "gas_evidence_therms_2"}),
    ("TECHNICAL.md:gas_match_stmt_iso:worked-lookup", _T, "subset",
     r"Here that is the (?P<g1>\d{4}-\d\d-\d\d) statement, service period "
     r"(?P<g2>\d{4}-\d\d-\d\d) to (?P<g3>\d{4}-\d\d-\d\d)\.",
     {"g1": "gas_match_stmt_iso", "g2": "gas_match_first_iso", "g3":
      "gas_match_last_iso"}),
    ("TECHNICAL.md:tu_audit_first_n:straddle", _T, "trueup",
     r"\(its first (?P<g1>\d+) periods print true\-up date (?P<g2>\d+/\d+/\d+), its "
     r"last (?P<g3>\d+) print (?P<g4>\d+/\d+/\d+)\)",
     {"g1": "tu_audit_first_n", "g2": "tu_audit_first_mdy", "g3": "tu_audit_last_n",
      "g4": "tu_audit_last_mdy"}),
    ("TECHNICAL.md:tu_done_n:complete-year", _T, "trueup",
     r"exactly (?P<g1>\w+) true\-up year is complete: \*\*(?P<g2>\d+/\d+/\d+)\*\*, "
     r"running (?P<g3>\d{4}-\d\d-\d\d) through (?P<g4>\d{4}-\d\d-\d\d) "
     r"\((?P<g5>\d+) days, (?P<g6>\d+) periods, spanning statements "
     r"(?P<g7>\d{4}-\d\d-\d\d) through (?P<g8>\d{4}-\d\d-\d\d)\)",
     {"g1": "tu_done_n", "g2": "tu_done_mdy", "g3": "tu_done_first_iso", "g4":
      "tu_done_last_iso", "g5": "tu_done_days", "g6": "tu_done_periods", "g7":
      "tu_done_stmt_first_iso", "g8": "tu_done_stmt_last_iso"}),
    ("TECHNICAL.md:tu_open_n:incomplete-years", _T, "trueup",
     r"the (?P<g1>\w+) incomplete years: (?P<g2>\d{4}-\d\d-\d\d), only (?P<g3>\d+) "
     r"of at least (?P<g4>\d+) days covered since the corpus starts mid\-cycle, and "
     r"(?P<g5>\d{4}-\d\d-\d\d), still accruing at (?P<g6>\d+) days\)",
     {"g1": "tu_open_n", "g2": "tu_open_1_iso", "g3": "tu_open_1_days", "g4": "=365",
      "g5": "tu_open_2_iso", "g6": "tu_open_2_days"}),
    ("TECHNICAL.md:tesla_months:charge-stats", _T, "other",
     r"trailing (?P<g1>\d+) months, (?P<g2>[A-Z][a-z]{2} "
     r"\d{4})–(?P<g3>[A-Z][a-z]{2} \d{4}), battery\-side",
     {"g1": "tesla_months", "g2": "tesla_first_my", "g3": "tesla_last_my"}),
    ("research/privacy-linkage-review.md:gas_audit_statements:fixed-annual", _P,
     "audit",
     r"service periods for the (?P<g1>\d+) fixed annual statements "
     r"\(`bill_periods_gas\.csv`",
     {"g1": "gas_audit_statements"}),
    ("research/privacy-linkage-review.md:e_statements:kwh-per-period-across", _P,
     "corpus",
     r"kWh per period, across (?P<g1>\d+) statements \|",
     {"g1": "e_statements"}),
    # One sentence, both fuels: both_fuel_statements is the shared count, and
    # no number when the electric and gas counts differ.
    ("research/privacy-linkage-review.md:both_fuel_statements:spending", _P, "corpus",
     r"Every electric and gas bill amount for (?P<g1>\d+) statements, with dates",
     {"g1": "both_fuel_statements"}),
    ("index.html:pair_base_stmt_iso:statement-pair", _I, "pair",
     r"The single (?P<g1>\d{4}-\d\d-\d\d) vs (?P<g2>\d{4}-\d\d-\d\d) statement pair",
     {"g1": "pair_base_stmt_iso", "g2": "pair_current_stmt_iso"}),
    ("index.html:settle_first:true-up-statements-dated", _I, "corpus",
     r"annual true\-up statements dated (?P<g1>[A-Z][a-z]+ \d{1,2}, \d{4}) and "
     r"(?P<g2>[A-Z][a-z]+ \d{1,2}, \d{4})\.",
     {"g1": "settle_first", "g2": "settle_last"}),
    ("index.html:rc_before:before-window-change", _I, "audit",
     r"falls in the (?P<g1>\w+) periods before the (?P<g2>[A-Z][a-z]+ \d{1,2}, "
     r"\d{4}) window change",
     {"g1": "rc_before", "g2": "rc_date"}),
    ("index.html:tesla_first_month:charge-stats-covers", _I, "other",
     r"Tesla Charge Stats covers (?P<g1>[A-Z][a-z]+ \d{4}) to (?P<g2>[A-Z][a-z]+ "
     r"\d{4}) and",
     {"g1": "tesla_first_month", "g2": "tesla_last_month"}),
    ("index.html:enphase_first_my:performance-heading", _I, "other",
     r"<h3>Performance \((?P<g1>[A-Z][a-z]{2} \d{4}) – (?P<g2>[A-Z][a-z]{2} "
     r"\d{4})\)</h3>",
     {"g1": "enphase_first_my", "g2": "enphase_last_my"}),
    ("README.md:pv_first_my:pvoutput-daily", _R, "other",
     r"PVOutput daily generation \(public record\), (?P<g1>[A-Z][a-z]{2} "
     r"\d{4})–(?P<g2>[A-Z][a-z]{2} \d{4}) \|",
     {"g1": "pv_first_my", "g2": "pv_last_my"}),
    ("README.md:enphase_first_my:enphase-daily", _R, "other",
     r"Enphase daily production \(CT meter\), (?P<g1>[A-Z][a-z]{2} "
     r"\d{4})–(?P<g2>[A-Z][a-z]{2} \d{4}) \|",
     {"g1": "enphase_first_my", "g2": "enphase_last_my"}),
    # -- issue #324: the documents outside the report and its two companions --
    ("GLOSSARY.md:nbc_periods:across", _G, "subset",
     r"Across (?P<g1>\d+) covered bill periods, reconstructed NBC",
     {"g1": "nbc_periods"}),
    ("GLOSSARY.md:pair_base_stmt_iso:franchise-fee", _G, "pair",
     rf"on the (?P<g1>{ISO}) statement\); on CCA service",
     {"g1": "pair_base_stmt_iso"}),
    ("sb868-portable-solar-storage.md:nbc_periods:basis-across", _SB, "subset",
     r"numerical basis across (?P<g1>\d+) covered bill periods\.",
     {"g1": "nbc_periods"}),
    ("sb868-portable-solar-storage.md:e_period_first_iso:boundary", _SB, "corpus",
     rf"covers service dates from (?P<g1>{ISO}) through (?P<g2>{ISO}), including",
     {"g1": "e_period_first_iso", "g2": "e_period_last_iso"}),
    ("sb868-portable-solar-storage.md:nbc_first_iso:comparison", _SB, "subset",
     rf"separate NBC comparison covers (?P<g1>{ISO}) through (?P<g2>{ISO})\.",
     {"g1": "nbc_first_iso", "g2": "nbc_last_iso"}),
    ("service-voltage.md:voltage_first_iso:frozen-study", _SV, "other",
     rf"The frozen study covers (?P<g1>{ISO}) through (?P<g2>{ISO}) in America",
     {"g1": "voltage_first_iso", "g2": "voltage_last_iso"}),
)

SITE_KINDS = {"corpus", "audit", "subset", "audit+corpus", "pair", "trueup",
              "other"}

# PINNED FIGURES INSIDE A SITE. A fact written "=<value>" is not derived: the
# site pins that exact text. Each one needs a reason here: why no tracked file
# can derive it, and what the editor must read before changing it. A changed
# figure fails with this reason in the message.
SITE_PINS = {
    "TECHNICAL.md:tu_open_n:incomplete-years": (
        "the length in days of a COMPLETE true-up cycle ending on the first "
        "incomplete year's date. data/irreducible_bill.json records the days the "
        "corpus covers (total_days) and no cycle length; the previous true-up "
        "date, which fixes that length, is before the corpus starts. Source to "
        "read: group_periods_by_true_up_year() in analysis/irreducible_bill.py"),
}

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
# (file, pattern, count, what the text is and why no site derives it).
#
# AN EXEMPTION EXCUSES EXACT TEXT, NEVER A SHAPE (issue #321, round 4). Round 3
# wrote `\d+` into exemptions; "has \d+ statements with a mid-cycle" then
# accepted 31 where data/bill_gas_detail.csv gives 12. Now:
#
#   pattern  literal text. No `\d`, `\w`, `.`, character class or interpolated
#            date shape: _loose_wildcards() rejects every construct that can
#            match a character the entry does not spell out. Alternation between
#            spelled-out wordings is allowed. <<fact>> is replaced by that
#            corpus_facts() value, so an exemption for the meter window follows
#            data/behavior_rebuild.json instead of pinning a date.
#   count    how many places the pattern must match. Required for EVERY entry
#            (issue #324), a derived one too: with an open count a derived span
#            could be dropped in one place or written into a new sentence that
#            calls it the bill corpus. A figure that changes, a sentence that
#            is reworded, removed or repeated, moves the count and fails under
#            [census:exemption-count] or [census:stale-exemption], with the
#            reason below in the message. A match may not start or end inside
#            a number (_exempt_pattern): "12 months" is not "0.12 months".
#
# Classes of entry, stated in each reason:
#   wording  the number is part of a name or a structure, not a measurement
#            (a two-statement comparison, a 3-period tariff, section 5).
#   pinned   a measured figure no tracked file records. The text is pinned; the
#            reason names the source an editor must read before changing it.
#   history  a dated event in TECHNICAL.md's method lineage. Pinned.
#   derived  every number is a <<fact>>; the place count is still pinned.
#
# case_every_exempted_number_is_reported_when_it_changes changes each number in
# each exempted text, one at a time, and fails when the checker stays silent.
# ---------------------------------------------------------------------------
_PAIR = ("wording: the fixed two-statement / two-period comparison of "
         "bill_decomposition.py and gross_import_decomposition.py (FIXED_WINDOW). "
         "'two' names the comparison's structure; the statements themselves are "
         "derived at the 'pair' sites")
_TRUE_UP = ("wording: quotes a retired phrase to say it is gone. The two "
            "settlement statements are derived at the settle_* sites")
_TOU = ("wording: the number of TOU periods in a tariff (a 2-period or 3-period "
        "plan), a property of the rate schedule, not a count of bills")
_METER = ("derived: the meter analysis window of data/behavior_rebuild.json "
          "(interval data), not the bill corpus")
_DSGS = ("derived: the observed DSGS partial season, from the meter window's "
         "first day to the last event date in data/dsgs_vpp_backtest.json "
         "(events_in_window.dates); not the bill corpus")
_STUB = ("wording: refers to the one statement that carries two billing periods "
         "(a stub cycle). The statement, its period count and its day counts are "
         "derived at the stub_* sites")
_MONTHS = ("wording: a count of MONTHS ('12 months of bills'), the length of "
           "the annual window by definition, not a count of statements or "
           "periods. The statement and period counts beside it have their own "
           "audit sites")
_LIFETIME_CROSSING = (
    "pinned: the earliest and latest gross-cost crossing date over the stored "
    "cases of the lifetime model, gross_recovery.crossing_date_earliest and "
    "crossing_date_latest in data/lifetime_payback.json. A range of model "
    "results, not the bill corpus. Source to read: those two fields; "
    "test_technical_figures.py and test_report_consistency.py bind the text to "
    "them")
_LIFETIME_CHANGE = (
    "pinned: the tariff-change dates the committed evidence cannot separate in "
    "one scenario of the lifetime model, tou_change.unseparated_dates in "
    "data/lifetime_payback.json. A range of candidate dates, not the bill "
    "corpus. Source to read: that block; test_report_consistency.py binds the "
    "page text to it and test_technical_figures.py the document text")
_PORTAL = ("pinned: the number of statements the utility portal retains per "
           "account, observed 2026-07-27 and stated as approximate. A property "
           "of the portal, not the size of this household's corpus; no tracked "
           "file records it. Source to read: the portal's Billing History list")
EXEMPT = (
    (_T, r"hard-coded \"the two annual settlement statements\"", 1, _TRUE_UP),
    # -- the fixed two-statement comparison ----------------------------------
    (_R, r"between two matched periods", 1, _PAIR),
    (_R, r"between two early-summer bill periods", 1, _PAIR),
    (_T, r"one hand-picked pair of statements", 1, _PAIR),
    (_T, r"two (?:real )?anchor (?:statements|PDFs)", 4, _PAIR),
    (_T, r"two-statement identity", 1, _PAIR),
    (_T, r"(?:Two|two) comparable early-summer bill(?:ing)? periods", 2, _PAIR),
    (_T, r"two-year-apart billing periods", 1, _PAIR),
    (_T, r"on two matched periods", 2, _PAIR),
    (_T, r"neither of the two statements", 1, _PAIR),
    (_I, r"on the two anchor statements", 1, _PAIR),
    (_P, r"\| Two bill periods; annual \| Two statement dates, window dates \|", 1,
     _PAIR),
    (_P, r"Consumption change between two periods, EV share", 1, _PAIR),
    # -- one statement that carries two periods ------------------------------
    (_T, r"a two-period statement", 1, _STUB),
    (_T, r"totals across the two periods", 1, _STUB),
    # -- other quantities -----------------------------------------------------
    (_T, r"3-period (?:plans|TOU)", 2, _TOU),
    (_T, r"2-period(?: plan|, for TOU-DR2)", 2, _TOU),
    (_T, r"two-period tariff", 1, _TOU),
    (_T, r"three-period (?:TOU|windows)", 2, _TOU),
    (_T, r"§5 periods chart", 1,
     "wording: a reference to report section 5, not a count"),
    (_T, r"two bills a few cents apart", 1,
     "wording: two hypothetical plan totals in an explanation of rounding"),
    (_R, r"12 months of detailed bills", 1, _MONTHS),
    (_T, r"an arbitrary 12-statement billing window", 1,
     "wording: a hypothetical window, named in order to reject it"),
    (_I, r">10 Bills &amp; gas<", 1,
     "wording: a navigation label, section 10, 'Bills & gas'"),
    (_TP, r">10 Bills &amp; gas<", 1,
     "wording: a navigation label, section 10, 'Bills & gas'"),
    # -- issue #324: the documents outside the report and its two companions --
    (_G, r"On these two statements the CCA-era fee", 1, _PAIR),
    (_G, r"recorded over a minimum 30-day period at 15-minute intervals", 1,
     "wording: the minimum recording length an Exception to NEC 220.87 allows, "
     "a term of the electrical code, not a count of bills"),
    (_RP, r"one statement can hold two periods when", 1, _STUB),
    (_RR, r"all 3-period plans", 1, _TOU),
    (_RR, r"TOU-DR2: two periods only", 1, _TOU),
    (_SB, r"The 14-day periods are protocol minimums", 1,
     "wording: the minimum length of each measurement phase in a proposed "
     "field protocol, not a billing period"),
    (_DC, r"2 years of statements in section D", 1,
     "wording: intake guidance on how far back to pull bills, not a statement "
     "of this household's corpus"),
    (_DC, r"12 months of gas statements", 1,
     "wording: intake guidance, the length of the gas pull an interview field "
     "asks for (a count of months), not this household's corpus"),
    (_DC, r"25 statements per account\*\*", 1, _PORTAL),
    (_DC, r"about 25 statements per", 1, _PORTAL),
    (_DC, r"across the 12 detailed bills", 1,
     "wording: an interview question's example of an annual gas total, not a "
     "count read from this household's corpus"),
    (_XN, r"Jun 2025–May 2026 published 12-mo mean", 1,
     "pinned: the twelve months of the EIA California gasoline price series "
     "behind the fuel constant. No tracked file records the months; it is not "
     "the bill corpus. Source to read: the EIA series the line names"),
    # -- dated history (TECHNICAL.md method lineage; CLAUDE.md section 9) ----
    (_T, r"Added 2026-07-27, when the bill corpus was extended from 12 to 25 "
         r"statements per fuel", 1,
     "history: the size of the corpus before and after the extension of "
     "2026-07-27. No tracked file records a past corpus size (the manifest "
     "holds the current one only). Source to read: the commit of that date"),
    (_T, r"The audit initially covered 338 days \(\$3,004\) with a 27-day gap", 1,
     "history: the first audit's day coverage, superseded in the same sentence "
     "by the current figure (which has its own audit sites). No tracked file "
     "records the superseded audit. Source to read: the commit that closed the "
     "gap"),
    # -- the meter window and other datasets ---------------------------------
    (_R, r"<<model_first>>–<<model_last>>", 1, _METER),
    (_T, r"<<model_first_iso>>(?: through | to |\.\.| \.\. )<<model_last_iso>>",
     10, _METER),
    (_T, r"<<model_first>>(?:–| through )<<model_last>>", 2, _METER),
    (_I, r"<<model_first>> to <<model_last>>", 3, _METER),
    (_SB, r"<<model_first_iso>> through <<model_last_iso>>", 2, _METER),
    (_PC, r"<<model_first_iso>> to <<model_last_iso>>", 1, _METER),
    (_T, r"The export used here covers 2025-06-27 through 2026-07-26", 1,
     "pinned: the extent of the raw interval export the meter window was cut "
     "from. The export is private; data/gross_import_decomposition.json "
     "meta.data_sources records this extent as text. Source to read: that "
     "field, and the Green Button export under private/1-raw-data/"),
    (_T, r"<<model_first_iso>>(?:\.\.| through )<<dsgs_last_iso>>", 6, _DSGS),
    (_I, r"<<model_first_iso>>(?:–| through )<<dsgs_last_iso>>", 4, _DSGS),
    (_G, r"<<model_first_iso>>–<<dsgs_last_iso>>", 1, _DSGS),
    (_RP, r"<<model_first_iso>> to <<dsgs_last_iso>>", 1, _DSGS),
    # -- the lifetime model's stored cases (data/lifetime_payback.json) -------
    (_T, r"2026-03-01 to 2026-07-23", 2, _LIFETIME_CROSSING),
    (_I, r"Mar 1, 2026 to Jul 23, 2026", 2, _LIFETIME_CROSSING),
    (_T, r"2026-02-28 to 2026-05-01", 3, _LIFETIME_CHANGE),
    (_I, r"Feb 28, 2026 to May 1, 2026", 1, _LIFETIME_CHANGE),
    (_T, r"2026-02-28 to 2026-03-02", 1, _LIFETIME_CHANGE),
    (_I, r"Feb 28, 2026 to Mar 2, 2026", 1, _LIFETIME_CHANGE),
    (_T, r"2026-02-28 through 2026-04-30", 1,
     "pinned: the days on which the lifetime model's earlier and current TOU "
     "windows assign every hour alike in its main scenario; it ends the day "
     "before tou_change.unseparated_dates.main.latest in "
     "data/lifetime_payback.json. A range of tariff-change dates, not the bill "
     "corpus. Source to read: that field and lifetime_payback.windows_differ()"),
    (_T, r"2024-07-03 to 2024-10-10", 1,
     "pinned: the dated part of 2024 production, crossover.net_itc.date_bounds "
     "(dated_from, dated_through) in data/lifetime_payback.json. A span of "
     "production days, not the bill corpus. Source to read: those two fields, "
     "which test_technical_figures.py pins"),
)

# ---------------------------------------------------------------------------
# CORPUS CLAIMS INSIDE ARTIFACT STRINGS. A generator can write a corpus count
# into a note ("for all 29 periods") that no extent field carries. Every prose
# string of these artifacts is searched with CLAIM_SHAPES; each hit is an
# ARTIFACT_SITES entry (same form as SITES; the anchor must match in exactly one
# string of the artifact) or an ARTIFACT_EXEMPT entry
# (file, key-path pattern, text pattern, why). The text pattern obeys the EXEMPT
# rule: literal wording only, no construct that matches an unspelled character.
# ---------------------------------------------------------------------------
_CF = "data/cca_bundled_counterfactual.json"
_BD = "data/bill_decomposition.json"
_IB = "data/irreducible_bill.json"
_TA = "data/tou_audit_summary.json"
_NBC = "data/nbc_bill_reconciliation.json"
_AE = "data/all_electric_endgame.json"
_TS = "data/tou_spread.json"
_BR = "data/behavior_rebuild.json"
_RV = "data/reprice_by_vintage.json"
_DS = "data/dsgs_vpp_backtest.json"
_XR = "data/extra_results.json"
ARTIFACT_STRING_FILES = (MANIFEST, _CF, _BD, _IB, _TS, _TA, _NBC,
                         "data/heat_pump_conversion.json", _AE, _BR, _RV)
ARTIFACT_SITES = (
    ("cca_bundled_counterfactual.json:string:direction-a-sample", _CF, "corpus",
     r"Direction A's own (?P<p>\d+)-period, (?P<d>\d+)-day sample",
     {"p": "cca_periods", "d": "cca_days"}),
    ("cca_bundled_counterfactual.json:string:direction-a-days", _CF, "corpus",
     r"same-date bill rates, (?P<d>\d+) billed days in two summers \(",
     {"d": "cca_days"}),
    ("cca_bundled_counterfactual.json:string:direction-b-days", _CF, "corpus",
     r"Direction B \(modeled, (?P<d>\d+) billed days, May-Dec",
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
    ("irreducible_bill.json:string:audit-service-window", _IB, "audit",
     rf"months of statements, service (?P<a>{ISO}) through (?P<b>{ISO}): every",
     {"a": "audit_first_iso", "b": "audit_last_iso"}),
    ("irreducible_bill.json:string:audit-fee-periods", _IB, "audit",
     r"Monthly Service Fee in (?P<a>\d+) periods plus",
     {"a": "audit_fee_periods"}),
    ("irreducible_bill.json:string:audit-daily-charge-periods", _IB, "audit",
     r"which replaced that fee, in (?P<a>\d+) periods\. In",
     {"a": "audit_bsc_periods"}),
    ("irreducible_bill.json:string:audit-straddles-true-up-years", _IB, "audit",
     rf"fixed bill audit, service (?P<a>{ISO}) through (?P<b>{ISO}), which straddles",
     {"a": "audit_first_iso", "b": "audit_last_iso"}),
    ("behavior_rebuild.json:string:audit-window", _BR, "audit",
     rf"\((?P<a>\d+) bill periods, (?P<b>{ISO}) through (?P<c>{ISO}), not this",
     {"a": "audit_periods", "b": "audit_first_iso", "c": "audit_last_iso"}),
    ("reprice_by_vintage.json:string:source-periods", _RV, "audit",
     r"\((?P<a>\d+)-period corpus, cross-checked against",
     {"a": "audit_periods"}),
    ("reprice_by_vintage.json:string:generation-flat-periods", _RV, "audit",
     r"flat across all (?P<a>\d+) selected audit periods AND",
     {"a": "audit_periods"}),
    ("reprice_by_vintage.json:string:adder-flat-periods", _RV, "audit",
     r"across all (?P<a>\d+) periods, which is the evidence",
     {"a": "audit_periods"}),
    ("reprice_by_vintage.json:string:unpriced-periods", _RV, "audit",
     r"across the (?P<a>\d+)-period corpus \(totaling",
     {"a": "audit_periods"}),
    ("all_electric_endgame.json:string:bill-evidence-count", _AE, "subset",
     r"reading (?P<n>\w+) real bill PDFs directly \(a (?P<a>\d+)-therm statement "
     r"and a (?P<b>\d+)-therm statement\)",
     {"n": "gas_evidence_n", "a": "gas_evidence_therms_1",
      "b": "gas_evidence_therms_2"}),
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
# AN ARTIFACT EXEMPTION IS BOUNDED (issue #324). It used to be checked for
# presence only, under a key pattern that could be `.*`: the excused wording
# could be copied into any other string of the artifact, or repeated, and pass.
# Each entry now names the EXACT key path of every string it excuses and the
# number of places it matches over those strings together:
# (file, (key path, ...), text pattern, count, why). The wording at another key
# is an unlisted claim; a key that no longer carries it, or a different number
# of places, fails under [<artifact>:string:stale-exemption] or
# [<artifact>:string:exemption-count].
ARTIFACT_EXEMPT = (
    (_CF, ("pcia_and_franchise_fee.franchise_fee."
           "does_franchise_fee_need_its_own_provider_term",
           "recommendation.text"), r"two anchor statements", 3, _PAIR),
    (_BD, ("decomposition.aggregate.provider_comparison.per_cell_term_scope",),
     r"two-period index", 1, _PAIR),
    (_BD, ("like_for_like.price_index.no_annual_rate_path",
           "confidence.not_measured"),
     r"two (?:early-summer|compared) periods", 2, _PAIR),
    (_IB, ("caveat",), r"12 months of statements", 1, _MONTHS),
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
    # round 4: the files the formerly exempt figures are derived from
    "data/reprice_by_vintage.json", "data/dsgs_vpp_backtest.json",
    "data/extra_results.json", "data/pvoutput_daily.csv",
    "data/enphase_daily_production.csv", "analysis/rates.py",
    "data/service_voltage.json") + PROSE_FILES)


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


def _split_gas_statements(detail_rows):
    """Statement dates that print more than one Gas Service rate segment: a
    mid-cycle Gas Service rate change. Other charge types do not count."""
    n = {}
    for r in detail_rows:
        if r["charge_type"] == "gas_service":
            n[r["statement_date"]] = n.get(r["statement_date"], 0) + 1
    return sorted(d for d, k in n.items() if k > 1)


def _multi_period_statements(electric_rows):
    """{statement date: its period rows in service order} for every electric
    statement that carries more than one billing period."""
    by = {}
    for r in electric_rows:
        by.setdefault(r["statement_date"], []).append(r)
    return {d: sorted(rows, key=lambda r: _electric_bounds(r["period"]))
            for d, rows in by.items() if len(rows) > 1}


def _extent_of(statements, electric_rows):
    """What a list of statement dates covers in the period CSV: (first service
    day, last service day, days, periods, first statement, last statement)."""
    rows = [r for r in electric_rows if r["statement_date"] in set(statements)]
    bounds = [_electric_bounds(r["period"]) for r in rows]
    return (min(a for a, _ in bounds).isoformat(),
            max(z for _, z in bounds).isoformat(),
            str(sum(int(r["days"]) for r in rows)), str(len(rows)),
            min(statements), max(statements))


def _months_inclusive(first, last):
    """'Aug 2025', 'Jul 2026' -> 12."""
    a, z = (dt.datetime.strptime(x, "%b %Y") for x in (first, last))
    return (z.year - a.year) * 12 + z.month - a.month + 1


def _mdy(iso):
    d = dt.date.fromisoformat(iso)
    return f"{d.month}/{d.day}/{d.year}"


def _one(items, what):
    items = list(items)
    if len(items) != 1:
        raise ValueError(f"{len(items)} {what}, exactly one expected")
    return items[0]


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

    def period_start(row):
        return dt.datetime.strptime(row["period"].split(" - ")[0], "%m/%d/%y").date()

    def period_end(row):
        return dt.datetime.strptime(row["period"].split(" - ")[1], "%m/%d/%y").date()

    def mdy(day):
        return f"{day.month}/{day.day}/{day:%y}"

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

    def audit_fixed_charge_split():
        # Which fixed charge each period of the audit sample billed: the flat
        # Monthly Service Fee or the per-day Base Services Charge.
        sample = {r["period"] for r in _rows(root, "data/electric_bill_summary.csv")}
        rows = [r for r in electric if r["period"] in sample]
        fee = [r for r in rows if r["monthly_service_fee"].strip()]
        bsc = [r for r in rows if r["base_services_charge"].strip()]
        if len(rows) != len(sample) or len(fee) + len(bsc) != len(rows):
            raise ValueError(f"{len(fee)} fee and {len(bsc)} daily-charge periods "
                             f"for {len(sample)} audit periods")
        return str(len(fee)), str(len(bsc))

    def gas_audit_sample():
        listed = sorted(_module_list(root, "analysis/parse_bills.py",
                                     "SUMMARY_STATEMENTS_GAS"))
        # The service dates of the fixed gas audit: the printed periods of the
        # listed statements, read from the gas period rows.
        bounds = [_gas_bounds(r["period"]) for r in gas
                  if r["statement_date"] in listed]
        if len(bounds) != len(listed):
            raise ValueError(f"{len(bounds)} gas period rows for {len(listed)} "
                             "listed statements")
        return (str(len(_rows(root, "data/gas_bill_summary.csv"))),
                listed[0], listed[-1],
                min(b[0] for b in bounds).isoformat(),
                max(b[1] for b in bounds).isoformat())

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
    derive(("audit_fee_periods", "audit_bsc_periods"),
           "data/bill_periods_electric.csv fixed-charge columns",
           audit_fixed_charge_split)
    derive(("gas_audit_statements", "gas_audit_stmt_first_iso",
            "gas_audit_stmt_last_iso", "gas_audit_first_iso",
            "gas_audit_last_iso"),
           "data/gas_bill_summary.csv / SUMMARY_STATEMENTS_GAS / "
           "data/bill_periods_gas.csv", gas_audit_sample)
    derive(("nbc_periods", "nbc_days"), "data/nbc_bill_reconciliation.json",
           nbc_subset)

    def nbc_span():
        periods = _json(root, "data/nbc_bill_reconciliation.json")["periods"]
        return (min(x["start"] for x in periods), max(x["end"] for x in periods))

    def voltage_span():
        days = [x["date"] for x in _json(root, "data/service_voltage.json")[
            "coverage"]["combined_voltage"]["daily"]]
        return min(days), max(days)

    derive(("nbc_first_iso", "nbc_last_iso"),
           "data/nbc_bill_reconciliation.json periods", nbc_span)
    derive(("voltage_first_iso", "voltage_last_iso"),
           "data/service_voltage.json coverage.combined_voltage.daily",
           voltage_span)
    derive(("gas_min_stmt_iso", "gas_min_therms", "gas_max_stmt_iso",
            "gas_max_therms", "gas_stmt_first_iso", "gas_stmt_last_iso"),
           "data/bill_periods_gas.csv", gas_extremes)
    derive(("model_first_iso", "model_last_iso", "model_first", "model_last"),
           "data/behavior_rebuild.json window", meter_window)

    # -- round 4: figures that were exempt at any value until they were derived --
    def gas_split():
        return (str(len(_split_gas_statements(
            _rows(root, "data/bill_gas_detail.csv")))),)

    def fixed_pair():
        # The two statements bill_decomposition.py compares. The artifact names
        # them; the period CSV supplies each one's label and day count.
        pair = _json(root, _BD)["periods"]
        out = []
        for side in ("base", "current"):
            stmt = pair[side]["statement_date"]
            row = _one((r for r in electric if r["statement_date"] == stmt
                        and r["period"] == pair[side]["period"]),
                       f"period CSV rows for the {side} statement {stmt}")
            out += [stmt, row["period"], row["days"]]
        return out

    def settlements():
        per = _json(root, _BD)["billing_mode"]["per_statement"]
        dates = sorted(r["statement_date"] for r in per if r["annual_settlement"])
        if len(dates) != 2:
            raise ValueError(f"{len(dates)} settlement statements; the sentences "
                             f"name two")
        return dates + [_prose_date(d) for d in dates]

    def stub_statement():
        stmt, rows = _one(_multi_period_statements(electric).items(),
                          "electric statements with more than one period")
        return ([stmt, month_abbr(stmt), str(len(rows))]
                + [r["period"] for r in rows] + [r["days"] for r in rows])

    def residual_concentration():
        # The audit periods on each side of the TOU window-change date. The date
        # is the artifact's; the periods are counted from the audit summary.
        change = _json(root, _RV)["notes"]["residual_concentration"][
            "window_change_date"]
        ends = [_electric_bounds(r["period"])[1].isoformat()
                for r in _rows(root, "data/electric_bill_summary.csv")]
        return (change, _prose_date(change), str(sum(1 for z in ends if z < change)),
                str(sum(1 for z in ends if z >= change)))

    def gas_evidence():
        ev = _json(root, _AE)["fixed_charge_check"]["bill_evidence"]
        therms = {r["statement_date"]: f"{float(r['therms']):g}" for r in gas}
        if len(ev) != 2:
            raise ValueError(f"{len(ev)} evidence statements; the sentences "
                             f"describe two")
        return [str(len(ev))] + [therms[e["statement_date"]] for e in ev]

    def gas_rate_match():
        # The gas statement whose service period contains the electricity rate
        # effective date (heat_pump_conversion.py's matched-basis rule).
        src = (pathlib.Path(root) / "analysis/rates.py").read_text()
        hit = re.search(r"^RATES_EFFECTIVE_DATE = _dt\.date\((\d+), (\d+), (\d+)\)",
                        src, re.M)
        if not hit:
            raise ValueError("analysis/rates.py states no RATES_EFFECTIVE_DATE")
        day = dt.date(*map(int, hit.groups()))
        row = _one((r for r in gas if _gas_bounds(r["period"])[0] <= day
                    <= _gas_bounds(r["period"])[1]),
                   f"gas statements whose service period contains {day}")
        a, z = _gas_bounds(row["period"])
        return row["statement_date"], a.isoformat(), z.isoformat()

    def true_up_years():
        years = _json(root, _IB)["minimum_bill_provision"]["true_up_years"]
        done = [y for y in years if y["complete_true_up_cycle"]]
        rest = sorted((y for y in years if not y["complete_true_up_cycle"]),
                      key=lambda y: y["true_up_date"])
        if (len(done), len(rest)) != (1, 2):
            raise ValueError(f"{len(done)} complete and {len(rest)} incomplete "
                             f"true-up years; the sentences describe 1 and 2")
        out = ["1", _mdy(done[0]["true_up_date"])]
        out += _extent_of(done[0]["statements"], electric)
        out.append("2")
        for y in rest:
            out += [y["true_up_date"], _extent_of(y["statements"], electric)[2]]
        return out

    def true_up_audit_split():
        # Which true-up year each period of the fixed audit window accrues to.
        years = _json(root, _IB)["minimum_bill_provision"]["true_up_years"]
        year_of = {s: y["true_up_date"] for y in years for s in y["statements"]}
        printed_on = {r["period"]: r["statement_date"] for r in electric}
        n = {}
        for r in _rows(root, "data/electric_bill_summary.csv"):
            year = year_of[printed_on[r["period"]]]
            n[year] = n.get(year, 0) + 1
        if len(n) != 2:
            raise ValueError(f"the audit window touches {len(n)} true-up years; "
                             f"the sentence describes two")
        (d1, n1), (d2, n2) = sorted(n.items())
        return str(n1), _mdy(d1), str(n2), _mdy(d2)

    def dsgs_season():
        return (max(_json(root, _DS)["events_in_window"]["dates"]),)

    def tesla_window():
        source = _json(root, _XR)["ev_fleet"]["tesla_app_stats_12mo"]["source"]
        hit = re.search(r"trailing (\d+) months \(([A-Z][a-z]{2} \d{4}) - "
                        r"([A-Z][a-z]{2} \d{4})\)", source)
        if not hit:
            raise ValueError("the Charge Stats source string states no window")
        stated, a, z = hit.groups()
        if int(stated) != _months_inclusive(a, z):
            raise ValueError(f"the source says {stated} months; {a} to {z} is "
                             f"{_months_inclusive(a, z)}")
        return [stated, a, z] + [
            f"{dt.datetime.strptime(x, '%b %Y'):%B %Y}" for x in (a, z)]

    def solar_datasets():
        pv = sorted(r["date"] for r in _rows(root, "data/pvoutput_daily.csv"))
        en = sorted(dt.datetime.strptime(r["Date/Time"], "%m/%d/%Y").date()
                    for r in _rows(root, "data/enphase_daily_production.csv")
                    if r["Date/Time"] != "Total")
        return (month_abbr(pv[0]), month_abbr(pv[-1]),
                f"{en[0]:%b %Y}", f"{en[-1]:%b %Y}")

    derive(("gas_split_statements",), "data/bill_gas_detail.csv", gas_split)
    derive(("pair_base_stmt_iso", "pair_base_label", "pair_base_days",
            "pair_current_stmt_iso", "pair_current_label", "pair_current_days"),
           "data/bill_decomposition.json periods", fixed_pair)
    derive(("settle_first_iso", "settle_last_iso", "settle_first", "settle_last"),
           "data/bill_decomposition.json per_statement", settlements)
    derive(("stub_stmt_iso", "stub_stmt_my", "stub_periods", "stub_label_1",
            "stub_label_2", "stub_days_1", "stub_days_2"),
           "data/bill_periods_electric.csv", stub_statement)
    derive(("rc_date_iso", "rc_date", "rc_before", "rc_after"),
           "data/reprice_by_vintage.json notes.residual_concentration",
           residual_concentration)
    derive(("gas_evidence_n", "gas_evidence_therms_1", "gas_evidence_therms_2"),
           "data/all_electric_endgame.json bill_evidence", gas_evidence)
    derive(("gas_match_stmt_iso", "gas_match_first_iso", "gas_match_last_iso"),
           "analysis/rates.py RATES_EFFECTIVE_DATE", gas_rate_match)
    derive(("tu_done_n", "tu_done_mdy", "tu_done_first_iso", "tu_done_last_iso",
            "tu_done_days", "tu_done_periods", "tu_done_stmt_first_iso",
            "tu_done_stmt_last_iso", "tu_open_n", "tu_open_1_iso",
            "tu_open_1_days", "tu_open_2_iso", "tu_open_2_days"),
           "data/irreducible_bill.json true_up_years", true_up_years)
    derive(("tu_audit_first_n", "tu_audit_first_mdy", "tu_audit_last_n",
            "tu_audit_last_mdy"),
           "data/irreducible_bill.json true_up_years", true_up_audit_split)
    derive(("dsgs_last_iso",), "data/dsgs_vpp_backtest.json events_in_window",
           dsgs_season)
    derive(("tesla_months", "tesla_first_my", "tesla_last_my",
            "tesla_first_month", "tesla_last_month"),
           "data/extra_results.json ev_fleet.tesla_app_stats_12mo", tesla_window)
    derive(("pv_first_my", "pv_last_my", "enphase_first_my", "enphase_last_my"),
           "data/pvoutput_daily.csv / data/enphase_daily_production.csv",
           solar_datasets)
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
    n_electric = str(m["statements_published"])
    n_gas = str(len({r["statement_date"] for r in gas}))
    extra["both_fuel_statements"] = (
        n_electric if n_electric == n_gas
        else f"not determined (electric has {n_electric} statements, gas has "
             f"{n_gas}: one count cannot state both fuels)")

    return {
        **extra,
        "gas_audit_dates": gas_audit_dates,
        "e_period_first_mdy": f"{first.month}/{first.day}/{first:%y}",
        "e_period_last_mdy": mdy(max(period_end(r) for r in electric)),
        "bundled_period_last_mdy": (mdy(max(period_end(r) for r in bundled))
                                    if bundled else "none"),
        "cca_period_first_mdy": (mdy(min(period_start(r) for r in cca))
                                 if cca else "none"),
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


def _want(facts, fact):
    """The value a site group must state: a derived fact, or the literal a
    "=<value>" pin spells out (SITE_PINS says why it is not derived)."""
    return fact[1:] if fact.startswith("=") else facts[fact]


def site_findings(site, text, facts, where=None):
    """What is wrong with ONE listed site in `text`. Nothing else is consulted:
    a second site that states the same figure cannot stand in for this one."""
    ident, rel, _kind, pattern, groups = site
    where = where or rel
    hits = _site_hits(pattern, text)
    if not hits:
        yield (f"ANCHOR NOT FOUND in {where}: the sentence was reworded or "
               f"removed, so nothing checks the {sorted(set(groups.values()))} it "
               f"stated. Update this entry's anchor to the new wording (or delete "
               f"the entry if the claim is gone); do not leave the claim unlisted, "
               f"and do not replace a figure in the anchor with a pattern that "
               f"accepts any value")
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
        if _norm(value) == _want(facts, fact):
            continue
        if fact.startswith("="):
            yield (f"{where} line {_line(text, span[0])} says {value!r} where "
                   f"{fact[1:]!r} is PINNED. No tracked file derives this figure: "
                   f"{SITE_PINS.get(ident, 'no reason recorded')}. If the new "
                   f"value is right, check it against that source, then update "
                   f"the pin and its reason in the same change")
        else:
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


# AN EXEMPTION MATCHES WHOLE NUMBERS ONLY (issue #324). "12 months of detailed
# bills" used to match inside "0.12 months of detailed bills" and "112 months
# ...": the exempt text was a SUFFIX of a different number, the place count
# stayed right and the changed figure passed. The text an exemption matches may
# not start or end inside a number: no digit, and no decimal point or thousands
# comma with a digit beyond it, directly before or after; and no letter or
# letter-hyphen directly before, so "twenty-two statements" is not "two
# statements".
_NUMBER_START = r"(?<!\d)(?<!\d[.,])(?<![A-Za-z])(?<![A-Za-z]-)"
_NUMBER_END = r"(?!\d)(?![.,]\d)"


def _exempt_pattern(pattern, f):
    body = re.sub(r"<<(\w+)>>", lambda x: _literal(f[x.group(1)]), pattern)
    return f"{_NUMBER_START}(?:{body}){_NUMBER_END}"


_NUMBER_TOKEN = re.compile(rf"\d+|\b(?:{'|'.join(_NUMBER_WORDS)})\b", re.I)
_WILD_OPS = {"ANY", "IN", "CATEGORY", "NOT_LITERAL", "RANGE", "GROUPREF"}


def _loose_wildcards(pattern):
    """Every construct in an anchor or exemption pattern that can match text the
    pattern does not spell out, and that no named group captures: `\\d+`, `\\w`,
    `.`, a character class, a back-reference. A named group is compared with a
    derived or pinned value, so what it matches is checked; anything else that
    matches a digit is a figure accepted at any value. A space (which stands
    for any whitespace run) and <<fact>> placeholders are not wildcards."""
    found = []

    def walk(items):
        for op, arg in items:
            name = str(op)
            if name == "SUBPATTERN":
                if arg[0] is None:
                    walk(arg[-1])       # (?:...) -- look inside
                continue                # a capturing group is compared
            if name in _WILD_OPS:
                found.append(name)
            elif name == "BRANCH":
                for branch in arg[1]:
                    walk(branch)
            elif name in ("MAX_REPEAT", "MIN_REPEAT", "POSSESSIVE_REPEAT"):
                walk(arg[2])
            elif name in ("ASSERT", "ASSERT_NOT", "ATOMIC_GROUP"):
                walk(arg[-1] if name != "ATOMIC_GROUP" else arg)
    walk(_sre_parse.parse(re.sub(r"<<\w+>>", "FACT", pattern)))
    return found


def _own_numbers(pattern):
    """The numbers an exemption pattern spells out itself (not its <<fact>>s)."""
    return _NUMBER_TOKEN.findall(re.sub(r"<<\w+>>", "", pattern))


def exemption_findings(rel, text, f, exempt=None):
    """Exemptions of one file that do not match the text they were written for.

    An exemption excuses exact text. Matching nothing, or matching a different
    number of places than it pins, means a sentence was reworded, removed or
    repeated, or a figure in it changed."""
    for e_rel, pattern, count, why in (EXEMPT if exempt is None else exempt):
        if e_rel != rel:
            continue
        n = len(_site_hits(_exempt_pattern(pattern, f), text))
        if n == count:
            continue
        ident = "stale-exemption" if not n else "exemption-count"
        yield (f"[census:{ident}] {rel}: exemption {pattern!r} is pinned to "
               f"{count} place(s) and matches {n}. An exemption excuses exact "
               f"text only: the sentence was reworded, removed or repeated, or a "
               f"figure in it changed. Why it is exempt -- {why}. If a figure "
               f"changed, justify the new value: check it against the source "
               f"named there, then update this entry's text and count in the "
               f"same change. If a tracked file can derive it, make it a SITES "
               f"entry instead. Never widen the pattern to accept any value")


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
    found, stale = [], []
    for kind, span, h in _unlisted_claims(rel, text, f, sites, exempt, by_value,
                                          stale):
        ctx = " ".join(text[max(0, span[0] - 60):span[1] + 40].split())
        found.append(
            f"[census:{kind}] {where or f'{rel} line {_line(text, span[0])}'}: "
            f"{' '.join(h.group(0).split())!r} is shaped like a corpus claim and "
            f"is neither a listed site nor exempt: ...{ctx}...")
    return found, stale


def _unlisted_claims(rel, text, f, sites=None, exempt=None, by_value=True,
                     stale=None):
    """(kind, span, match) of every corpus-shaped claim in `text` that no site
    owns and no exemption covers. `exempt` entries are (file, pattern, ...);
    patterns that match nothing are appended to `stale`."""
    sites = SITES if sites is None else sites
    exempt = EXEMPT if exempt is None else exempt
    stale = [] if stale is None else stale
    groups, matches = [], []
    for site in sites:
        if site[1] != rel:
            continue
        for span, got in _site_hits(site[3], text):
            matches.append(span)
            groups += [s for s, _v in got.values()]
    spans = []
    for e_rel, pattern, *_rest in exempt:
        if e_rel != rel:
            continue
        hits = _site_hits(_exempt_pattern(pattern, f), text)
        if not hits:
            stale.append(pattern)
        spans += [span for span, _ in hits]
    seen = set()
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
        yield kind, span, h


def check_census(root):
    """Every corpus-shaped claim in the PROSE_FILES is a SITES entry or an EXEMPT
    entry, whatever value it carries; every EXEMPT entry matches the exact text,
    in the exact number of places, it was written for."""
    found = []
    f = corpus_facts(root)
    for rel, text in _texts(root).items():
        unlisted, _stale = census_findings(rel, text, f)
        found += unlisted
        found += list(exemption_findings(rel, text, f))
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
    places = {}
    for path, s, parent in leaves:
        exempt = []
        for index, (a_rel, keys, pat, _count, why) in enumerate(ARTIFACT_EXEMPT):
            if a_rel == rel and path in keys:
                exempt.append((rel, pat, why))
                places.setdefault(index, {})[path] = len(
                    _site_hits(_exempt_pattern(pat, f), s))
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
        unlisted, _stale = census_findings(
            rel, s, f, sites=sites, exempt=exempt, where=f"{rel} key {path}",
            by_value=False)
        for msg in unlisted:
            yield msg.replace("[census:", f"[{name}:string:unlisted-", 1)
    for index, (a_rel, keys, pat, count, why) in enumerate(ARTIFACT_EXEMPT):
        if a_rel != rel:
            continue
        got = places.get(index, {})
        empty = [k for k in keys if not got.get(k)]
        if empty:
            yield (f"[{name}:string:stale-exemption] {rel}: exemption {pat!r} "
                   f"matches nothing at key(s) {empty}: the string is gone, was "
                   f"reworded, or a figure in it changed ({why}). Fix the "
                   f"generator, or remove the key from the entry if the claim is "
                   f"gone")
        elif sum(got.values()) != count:
            yield (f"[{name}:string:exemption-count] {rel}: exemption {pat!r} is "
                   f"pinned to {count} place(s) over {list(keys)} and matches "
                   f"{sum(got.values())}. An exemption excuses exact text in a "
                   f"counted number of places ({why})")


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
    if re.fullmatch(r"\d+/\d+/\d+ - \d+/\d+/\d+", value):
        return "1/1/01 - 1/31/01"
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
    n = {k: sum(1 for s in SITES if k in s[2].split("+")) for k in SITE_KINDS}
    pins = sum(1 for s in SITES for v in s[4].values() if v.startswith("="))
    return (f"all {len(SITES)} listed sites in {len(PROSE_FILES)} prose files "
            f"({', '.join(PROSE_FILES)}) are found exactly once and state the derived value "
            f"({n['corpus']} full-corpus, {n['audit']} fixed-audit-sample, "
            f"{n['subset']} derived-subset, {n['pair']} fixed-pair, "
            f"{n['trueup']} true-up-year, {n['other']} other-dataset; {pins} "
            f"figure(s) pinned with a recorded reason)")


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
    right = {g: _want(facts, fact) for g, fact in groups.items()}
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
    figure in a new wording, are each reported in each of the PROSE_FILES."""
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
    stale = EXEMPT + ((_R, r"no sentence says this about 7 statements", 1,
                       "probe"),)
    _got, unused = census_findings(_R, _texts(ROOT)[_R], f, exempt=stale)
    assert unused == [stale[-1][1]], unused
    got = list(exemption_findings(_R, _texts(ROOT)[_R], f, exempt=stale))
    assert len(got) == 1 and "census:stale-exemption" in got[0], got
    return (f"all {reached} corpus-shaped claims in {len(PROSE_FILES)} prose files "
            f"({', '.join(PROSE_FILES)}; found by wording, and by current value) are one of "
            f"{len(SITES)} listed sites or {len(EXEMPT)} documented exemptions; "
            f"{probes} injected sentences, {len(wrong)} of them with a wrong "
            f"figure, are each reported in each file")


def _pattern_rules():
    """Static rule violations in every anchor and exemption pattern."""
    for ident, _rel, _kind, pattern, groups in SITES + ARTIFACT_SITES:
        rx = re.compile(pattern)
        if _loose_wildcards(pattern):
            yield (f"site {ident}: {_loose_wildcards(pattern)} outside a named "
                   f"group matches text nothing compares")
        if rx.groups != len(rx.groupindex) or set(rx.groupindex) != set(groups):
            yield (f"site {ident}: groups {sorted(rx.groupindex)} (of {rx.groups} "
                   f"capturing) are not exactly the compared {sorted(groups)}")
        pinned = any(v.startswith("=") for v in groups.values())
        if pinned != (ident in SITE_PINS):
            yield (f"site {ident}: a '=' pin needs a SITE_PINS reason, and a "
                   f"SITE_PINS reason needs a pin")
    for ident, _rel, _key, pattern, _derive in ARTIFACT_RECORD_SITES:
        rx = re.compile(pattern)
        if _loose_wildcards(pattern) or rx.groups != len(rx.groupindex):
            yield f"record site {ident}: a wildcard or group nothing compares"
    for rel, pattern, count, why in EXEMPT:
        if _loose_wildcards(pattern) or re.compile(
                re.sub(r"<<\w+>>", "F", pattern)).groups:
            yield (f"exemption {(rel, pattern)!r} can match text it does not "
                   f"spell out: {_loose_wildcards(pattern) or 'a capturing group'}")
        if not isinstance(count, int) or isinstance(count, bool):
            yield (f"exemption {(rel, pattern)!r} has no count: every exemption "
                   f"pins the number of places it matches, a derived one too "
                   f"(an open count lets the sentence be removed in one place "
                   f"or repeated in a corpus claim)")
        elif count < 1:
            yield f"exemption {(rel, pattern)!r} pins {count} places"
        if not why.split(":")[0] in ("wording", "pinned", "history", "derived"):
            yield f"exemption {(rel, pattern)!r} states no class in its reason"
        if why.startswith("derived") != (
                "<<" in pattern and not _own_numbers(pattern)):
            yield (f"exemption {(rel, pattern)!r}: class 'derived' means every "
                   f"number in the pattern is a <<fact>>, and only that")
        if rel not in PROSE_FILES:
            yield f"exemption {(rel, pattern)!r} names a file that is not scanned"
    for ident, rel, *_rest in SITES:
        if rel not in PROSE_FILES:
            yield f"site {ident} names {rel}, a file that is not scanned"
    for rel, keys, pattern, count, _why in ARTIFACT_EXEMPT:
        if _loose_wildcards(pattern) or re.compile(pattern).groups:
            yield (f"artifact exemption {(rel, pattern)!r} can match text it "
                   f"does not spell out")
        if rel not in ARTIFACT_STRING_FILES:
            yield f"artifact exemption {(rel, pattern)!r} names an unscanned file"
        if (not isinstance(keys, tuple) or not keys
                or not all(isinstance(k, str) and k for k in keys)
                or len(set(keys)) != len(keys)):
            yield (f"artifact exemption {(rel, pattern)!r} must name the exact "
                   f"key path of every string it excuses, once each")
        if not isinstance(count, int) or isinstance(count, bool) or count < 1:
            yield (f"artifact exemption {(rel, pattern)!r} pins no place count")


def case_no_anchor_or_exemption_accepts_an_unchecked_number():
    """STATIC RULE (issue #321, round 4). The round-3 hole was a digit wildcard
    in an exemption: any count passed. No pattern in this file may match a character
    it neither spells out nor captures in a group that is compared."""
    wild = (r"real gas corpus has \d+ statements with a mid-cycle",   # the hole
            r"(?:[23]|two|three)-period plans", r"its first .+ periods",
            r"service period \w+ to", r"[A-Z][a-z]+ \d{1,2}, \d{4}",
            r"covered <<model_first_iso>> through \d{4}", r"it is not [^x]")
    tame = (r"3-period (?:plans|TOU)", r"two (?:real )?anchor (?:statements|PDFs)",
            r"hard-coded \"the two annual settlement statements\"",
            r"<<model_first_iso>>(?: through | to |\.\.| \.\. )<<model_last_iso>>",
            r"has (?P<g1>\d+) statements", r">10 Bills &amp; gas<",
            r"covered 338 days \(\$3,004\) with a 27-day gap")
    for pattern in wild:
        assert _loose_wildcards(pattern), f"not seen as a wildcard: {pattern!r}"
    for pattern in tame:
        assert not _loose_wildcards(pattern), (pattern, _loose_wildcards(pattern))
    assert _own_numbers(r"12 months of <<model_first_iso>> and two") == \
        ["12", "two"]
    found = list(_pattern_rules())
    assert not found, (f"{len(found)} pattern(s) accept a figure nothing "
                       f"checks:\n  " + "\n  ".join(found))
    # the rule is not vacuous: the round-3 entry, restored, is rejected
    global EXEMPT
    kept = EXEMPT
    try:
        EXEMPT = kept + ((_T, wild[0], 1, "wording: probe"),
                         (_T, r"12 months of bills", None, "wording: probe"),
                         (_T, r"<<model_first>>–<<model_last>>", None, _METER),
                         (_T, r"<<model_first>> and two", 1, _METER),
                         ("NOTES.md", r"two probe statements", 1, _PAIR))
        got = list(_pattern_rules())
    finally:
        EXEMPT = kept
    assert len(got) == 5 and "can match text" in got[0] and all(
        "has no count" in x for x in got[1:3]) and "only that" in got[3] \
        and "not scanned" in got[4], got
    global ARTIFACT_EXEMPT
    kept_artifact = ARTIFACT_EXEMPT
    try:
        ARTIFACT_EXEMPT = kept_artifact + (
            (_CF, (), r"two probe statements", 1, _PAIR),
            (_CF, ("recommendation.text",), r"two probe statements", None, _PAIR),
            (_XR, ("a.b",), r"two probe statements", 1, _PAIR))
        got = list(_pattern_rules())
    finally:
        ARTIFACT_EXEMPT = kept_artifact
    assert len(got) == 3 and "exact key path" in got[0] and \
        "no place count" in got[1] and "unscanned file" in got[2], got
    counted = sum(1 for e in EXEMPT if not e[3].startswith("derived"))
    return (f"none of the {len(SITES) + len(ARTIFACT_SITES)} anchors, "
            f"{len(ARTIFACT_RECORD_SITES)} record anchor(s), {len(EXEMPT)} "
            f"exemptions and {len(ARTIFACT_EXEMPT)} artifact exemptions contains "
            f"a wildcard outside a compared group; {counted} exemptions pin "
            f"their exact text and place count, {len(EXEMPT) - counted} carry "
            f"only derived values and a place count; the round-3 `\\d+` exemption is rejected")


def _bumped(token):
    """A different number of the same kind: '12' -> '13', '07' -> '08',
    'two' -> 'eleven'."""
    if token.isdigit():
        return str(int(token) + 1).zfill(len(token))
    return "twelve" if token.lower() == "eleven" else "eleven"


_WINDOW = 4000


def _local_report(rel, window, f):
    """What the census and the exemption counts say about a stretch of one
    file. Every pattern is local (the widest look-around is 60 characters), so
    a change in the middle of the window changes this exactly when it changes
    the whole-file report."""
    claims = sorted((kind, " ".join(h.group(0).split()))
                    for kind, _span, h in _unlisted_claims(rel, window, f))
    counts = tuple(len(_site_hits(_exempt_pattern(pattern, f), window))
                   for e_rel, pattern, _count, _why in EXEMPT if e_rel == rel)
    return claims, counts


def _whole_report(rel, text, f):
    return set(census_findings(rel, text, f)[0]) | set(
        exemption_findings(rel, text, f))


def case_every_exempted_number_is_reported_when_it_changes():
    """MUTATION, GENERATED (issue #321, round 4). Every number inside every text
    an exemption excuses -- each digit run, each number word, in each place the
    exemption matches -- is changed, alone, and the checker must report it. An
    exemption that still passes with a different number fails here."""
    f = corpus_facts(ROOT)
    texts = _texts(ROOT)
    probes, silent, confirmed = 0, [], 0
    whole = {}
    for index, (rel, pattern, _count, _why) in enumerate(EXEMPT):
        text = texts[rel]
        hits = _site_hits(_exempt_pattern(pattern, f), text)
        tokens = 0
        for (a, z), _groups in hits:
            lo, hi = max(0, a - _WINDOW), min(len(text), z + _WINDOW)
            before = _local_report(rel, text[lo:hi], f)
            for tok in _NUMBER_TOKEN.finditer(text, a, z):
                new = _bumped(tok.group(0))
                mutant = text[lo:tok.start()] + new + text[tok.end():hi]
                tokens += 1
                probes += 1
                if _local_report(rel, mutant, f) == before:
                    silent.append(f"{rel} line {_line(text, a)}: "
                                  f"{text[a:z]!r} with {tok.group(0)!r} -> {new!r}")
                elif index % 4 == 0 and tok.start() == _NUMBER_TOKEN.search(
                        text, a, z).start() and (a, z) == hits[0][0]:
                    # The windowed verdict is confirmed on the whole file for
                    # every fourth entry (the whole file is slow to re-read).
                    if rel not in whole:
                        whole[rel] = _whole_report(rel, text, f)
                    full = text[:tok.start()] + new + text[tok.end():]
                    if not _whole_report(rel, full, f) - whole[rel]:
                        silent.append(f"{rel}: {text[a:z]!r} -> {new!r} is seen "
                                      f"in a window and not in the whole file")
                    confirmed += 1
        assert not hits or tokens, (
            f"exemption {(rel, pattern)!r} matches text with no number in it, so "
            f"this case cannot probe it; say why it is needed")
    docs = {rel: _json(ROOT, rel) for rel in ARTIFACT_STRING_FILES}
    for rel, keys, pattern, _count, _why in ARTIFACT_EXEMPT:
        before = set(artifact_string_findings(rel, docs[rel], f))
        for path, string, _parent in list(_string_leaves(docs[rel])):
            if path not in keys:
                continue
            for (a, z), _groups in _site_hits(_exempt_pattern(pattern, f), string):
                for tok in _NUMBER_TOKEN.finditer(string, a, z):
                    new = _bumped(tok.group(0))
                    _dotted(docs[rel], path,
                            string[:tok.start()] + new + string[tok.end():],
                            write=True)
                    if not set(artifact_string_findings(rel, docs[rel], f)) - before:
                        silent.append(f"{rel} key {path}: {string[a:z]!r} with "
                                      f"{tok.group(0)!r} -> {new!r}")
                    _dotted(docs[rel], path, string, write=True)
                    probes += 1
    assert not silent, (
        f"{len(silent)} exempted number(s) can change with no check noticing. "
        f"Derive the figure at a SITES entry, or pin its exact text:\n  "
        + "\n  ".join(silent))
    assert probes >= 80 and confirmed >= 6, (probes, confirmed)
    return (f"each of the {probes} numbers inside the text of {len(EXEMPT)} "
            f"exemptions and {len(ARTIFACT_EXEMPT)} artifact exemptions is "
            f"reported when it alone changes ({confirmed} windowed verdicts "
            f"confirmed against the whole file)")


def _new_reports(rel, old, new, f, count=1):
    """What the census and the exemption counts say after `old` -> `new` in one
    committed file, beyond what they say about the file as committed."""
    text = _texts(ROOT)[rel]
    rx = _compiled(_literal(old))       # a space matches a line break too
    assert rx.search(text), (
        f"{rel} no longer contains {old!r}; point this case at the new wording")
    return _whole_report(rel, rx.sub(lambda _h: new, text, count=count),
                         f) - _whole_report(rel, text, f)


def case_an_exemption_matches_whole_numbers_only():
    """MUTATION (issue #324). An exemption used to match a SUFFIX of a different
    number: '0.12 months of detailed bills' passed where '12 months of detailed
    bills' is exempt, at the same place count. Each edit below turns the number
    an exemption spells out into a different number that still ends, or starts,
    with the exempt text; each must be reported."""
    f = corpus_facts(ROOT)
    crossing = "2026-03-01 to 2026-07-23"
    edits = (
        (_R, "12 months of detailed bills", "0.12 months of detailed bills"),
        (_R, "12 months of detailed bills", "112 months of detailed bills"),
        (_R, "12 months of detailed bills", "1,12 months of detailed bills"),
        (_T, "two-statement identity", "twenty-two-statement identity"),
        (_T, "3-period plans", "13-period plans"),
        (_T, crossing, crossing + "1"),
        (_T, crossing, crossing + ".5"),
        (_T, f"{f['model_first_iso']} through {f['model_last_iso']}",
         f"{f['model_first_iso']} through {f['model_last_iso']}9"),
    )
    silent = [f"{rel}: {old!r} -> {new!r}" for rel, old, new in edits
              if not any("exemption" in x for x in _new_reports(rel, old, new, f))]
    assert not silent, (
        "an exemption still matches part of a different number:\n  "
        + "\n  ".join(silent))
    # the boundary does not reject the exempt text itself next to punctuation
    for tail in (".", ",", ". Next", ", then", ")", " 4"):
        rx = _compiled(_exempt_pattern(r"12 months of 2", f))
        assert rx.search("for 12 months of 2" + tail), tail
    for head in ("(", "**", "$", "- "):
        assert _compiled(_exempt_pattern(r"12 months", f)).search(head + "12 months")
    return (f"{len(edits)} edits that put an exempt number inside a different "
            f"number (a decimal, a longer integer, a comma group, a compound "
            f"number word, a trailing digit or decimal) are each reported by the "
            f"exemption's place count")


def case_a_derived_exemption_pins_its_place_count():
    """MUTATION (issue #324). A derived exemption (every number a <<fact>>) had
    an open count: the sentence could be dropped in one place, or the same span
    written into a second sentence that calls it the bill corpus, and pass. Every
    exemption now pins its place count."""
    f = corpus_facts(ROOT)
    derived = [e for e in EXEMPT if e[3].startswith("derived")]
    assert len(derived) >= 10, len(derived)
    texts = _texts(ROOT)
    silent = []
    for rel, pattern, count, _why in derived:
        assert isinstance(count, int) and count >= 1, (rel, pattern, count)
        text = texts[rel]
        hits = _site_hits(_exempt_pattern(pattern, f), text)
        assert len(hits) == count, (rel, pattern, count, len(hits))
        (a, z), _groups = hits[0]
        before = set(exemption_findings(rel, text, f))
        repeated = text + "\nThe bill corpus on file covers " + text[a:z] + ".\n"
        removed = text[:a] + "the analysis window" + text[z:]
        for label, mutant in (("repeated", repeated), ("removed", removed)):
            new = set(exemption_findings(rel, mutant, f)) - before
            if not any(repr(pattern) in x and (
                    "exemption-count" in x or "stale-exemption" in x)
                       for x in new):
                silent.append(f"{rel}: {pattern!r} {label}")
    assert not silent, ("a derived exemption does not notice a changed place "
                        "count:\n  " + "\n  ".join(silent))
    return (f"each of the {len(derived)} derived exemptions pins its place "
            f"count: the exempt span repeated in a new sentence, and removed "
            f"from one place, are each reported ({2 * len(derived)} probes)")


def case_an_artifact_exemption_is_bounded():
    """MUTATION (issue #324). An artifact exemption was checked for presence
    only, under a key pattern that could be `.*`. Each entry now names its exact
    keys and a place count: the excused wording copied to another key, repeated
    at a listed key, or gone from one listed key, is reported."""
    f = corpus_facts(ROOT)
    probes, silent = 0, []
    for rel, keys, pattern, count, _why in ARTIFACT_EXEMPT:
        committed = _json(ROOT, rel)
        before = set(artifact_string_findings(rel, committed, f))
        found = {}
        for key in keys:
            string = _dotted(committed, key)
            found[key] = _site_hits(_exempt_pattern(pattern, f), string)
        assert all(found.values()) and \
            sum(len(h) for h in found.values()) == count, (rel, pattern, found)
        key = keys[0]
        string = _dotted(committed, key)
        (a, z), _groups = found[key][0]
        phrase = string[a:z]
        mutants = (
            ("copied to another key", ("unlisted-",),
             lambda d: d.update(zz_probe=f"a note about the {phrase} on file")),
            ("repeated at a listed key", ("exemption-count",),
             lambda d: _dotted(d, key, f"{string} Again: the {phrase}.",
                               write=True)),
            ("gone from a listed key", ("stale-exemption", "exemption-count"),
             lambda d: _dotted(d, key, string[:a] + "the comparison" + string[z:],
                               write=True)),
        )
        for label, needles, edit in mutants:
            doc = json.loads(json.dumps(committed))
            edit(doc)
            new = set(artifact_string_findings(rel, doc, f)) - before
            if not any(f":string:{needle}" in x and (
                    needle == "unlisted-" or repr(pattern) in x)
                       for x in new for needle in needles):
                silent.append(f"{rel} {pattern!r} {label}: {sorted(new)}")
            probes += 1
    assert not silent, ("an artifact exemption is not bounded:\n  "
                        + "\n  ".join(silent))
    return (f"each of the {len(ARTIFACT_EXEMPT)} artifact exemptions names its "
            f"exact keys and a place count; its wording copied to another key, "
            f"repeated, or removed is reported ({probes} probes)")


# Tracked documents that are deliberately NOT scanned, each with its reason.
NOT_SCANNED = {}


def _tracked_documents(root):
    """Every tracked .md and .html file, from git; from the directory listing
    when the tree is not a git checkout (a source archive)."""
    try:
        out = subprocess.run(
            ["git", "-C", str(root), "ls-files", "-z", "--", "*.md", "*.html"],
            capture_output=True, check=True).stdout.decode()
        names = [x for x in out.split("\0") if x]
    except (OSError, subprocess.CalledProcessError):
        names = []
    if not names:
        root = pathlib.Path(root)
        names = [x.relative_to(root).as_posix()
                 for pat in ("*.md", "*.html", "research/*.md", "private/README.md")
                 for x in root.glob(pat) if " " not in x.name
                 and not x.name.startswith(".")]
    return sorted(set(names))


def _unscanned(tracked):
    return sorted(x for x in tracked
                  if x not in PROSE_FILES and x not in NOT_SCANNED)


def case_every_tracked_document_is_scanned():
    """INVENTORY BY SCAN (issue #324). The census covered four files; GLOSSARY.md,
    CLAUDE.md, reusable-prompt.md, report-template.html and the other research
    notes could state any corpus size. Every tracked .md and .html file is now a
    PROSE_FILES entry or a NOT_SCANNED entry with its reason, so a new document
    cannot join the tree unscanned."""
    tracked = _tracked_documents(ROOT)
    assert len(tracked) >= 15, tracked
    missing = _unscanned(tracked)
    assert not missing, (
        f"tracked document(s) the census does not read: {missing}. Add each to "
        f"PROSE_FILES (research/*.md joins by itself), or to NOT_SCANNED with "
        f"the reason")
    gone = sorted(x for x in PROSE_FILES if not (ROOT / x).is_file())
    assert not gone, f"PROSE_FILES names missing file(s): {gone}"
    assert not set(NOT_SCANNED) & set(PROSE_FILES), "scanned and excused at once"
    for name in ("GLOSSARY.md", "CLAUDE.md", "reusable-prompt.md",
                 "report-template.html"):
        assert name in PROSE_FILES, name
    assert set(RESEARCH_FILES) <= set(PROSE_FILES) and len(RESEARCH_FILES) >= 8
    assert _RV in ARTIFACT_STRING_FILES
    # not vacuous: a new document, at the root or under research/, is named
    assert _unscanned(tracked + ["NOTES.md", "docs/new-study.html"]) == \
        ["NOTES.md", "docs/new-study.html"]
    return (f"all {len(tracked)} tracked .md and .html files are scanned for "
            f"corpus claims ({len(RESEARCH_FILES)} research notes found by a "
            f"scan of research/), {len(NOT_SCANNED)} excused; an added document "
            f"is reported")


def case_the_round_four_counterexample_is_reported():
    """The reviewer's edit, end to end: TECHNICAL.md says 31 gas statements have
    a mid-cycle Gas Service rate change where data/bill_gas_detail.csv gives the
    derived count. Round 3 exempted the sentence at any value."""
    rx = re.compile(r"real gas corpus has (\d+) statements with a mid-cycle")
    with tempfile.TemporaryDirectory() as tmp:
        root = _copy_tree(tmp)
        derived = len(_split_gas_statements(_rows(root, "data/bill_gas_detail.csv")))
        p = root / "TECHNICAL.md"
        text = p.read_text()
        hits = rx.findall(text)
        assert len(hits) == 1, (
            f"the counterexample sentence is no longer in TECHNICAL.md "
            f"({len(hits)} matches); point this case at its new wording")
        wrong = str(derived + 19)
        before = set(check_tree(root)) | set(check_census(root))
        p.write_text(rx.sub(f"real gas corpus has {wrong} statements with a "
                            f"mid-cycle", text))
        new = (set(check_tree(root)) | set(check_census(root))) - before
    assert len(new) == 1, new
    msg = next(iter(new))
    assert msg.startswith("[TECHNICAL.md:gas_split_statements:mid-cycle]") and \
        repr(wrong) in msg and repr(str(derived)) in msg, msg
    return (f"'{hits[0]} statements with a mid-cycle Gas Service rate change' -> "
            f"'{wrong} statements' in TECHNICAL.md is reported by its listed "
            f"site against the {derived} that data/bill_gas_detail.csv gives")


def case_a_two_fuel_count_is_checked_against_each_fuel():
    """One sentence in research/privacy-linkage-review.md gives a single
    statement count for electric and gas together. A change in either fuel's
    count alone must report it. The gas mutation adds one gas statement and
    touches no electric file; the electric mutation moves the manifest count."""
    ident = "research/privacy-linkage-review.md:both_fuel_statements:spending"
    site = _one([s for s in SITES if s[0] == ident], "two-fuel site")
    with tempfile.TemporaryDirectory() as tmp:
        root = _copy_tree(tmp)
        text = (root / site[1]).read_text()
        f = corpus_facts(root)
        n_e, n_g = f["e_statements"], f["gas_statements"]
        assert n_e == n_g == f["both_fuel_statements"], (n_e, n_g)
        assert not list(site_findings(site, text, f))
        electric_before = (root / "data/bill_periods_electric.csv").read_bytes()
        gas_csv = root / "data/bill_periods_gas.csv"
        rows = _rows(root, "data/bill_periods_gas.csv")
        last = dt.date.fromisoformat(max(r["statement_date"] for r in rows))
        _write_rows(gas_csv, rows + [dict(
            rows[-1], statement_date=(last + dt.timedelta(days=30)).isoformat())])
        g = corpus_facts(root)
        assert g["e_statements"] == n_e and g["gas_statements"] == str(int(n_g) + 1)
        assert (root / "data/bill_periods_electric.csv").read_bytes() == electric_before
        gas_only = list(site_findings(site, text, g))
        in_tree = [x for x in check_prose(root) if x.startswith(f"[{ident}]")]
        _write_rows(gas_csv, rows)
        mp = root / MANIFEST
        doc = json.loads(mp.read_text())
        doc["statements_published"] += 1
        mp.write_text(json.dumps(doc))
        e = corpus_facts(root)
        assert e["gas_statements"] == n_g and e["e_statements"] == str(int(n_e) + 1)
        electric_only = list(site_findings(site, text, e))
    for label, got in (("gas-only", gas_only), ("electric-only", electric_only)):
        assert len(got) == 1 and repr(n_e) in got[0] and "not determined" in got[0], (
            label, got)
    assert f"gas has {int(n_g) + 1}" in gas_only[0], gas_only
    assert f"electric has {int(n_e) + 1}" in electric_only[0], electric_only
    assert len(in_tree) == 1, in_tree
    return (f"'{n_e} statements' for both fuels is reported when gas alone has "
            f"{int(n_g) + 1} statements and when electric alone has {int(n_e) + 1}")


def case_the_round_four_derivations_match_hand_built_fixtures():
    """The derivations added in round 4, on rows written by hand with the answer
    worked out beside them (no committed file is read)."""
    def gas(stmt, kind, n):
        return [{"statement_date": stmt, "charge_type": kind}] * n
    detail = (gas("2025-01-29", "gas_service", 2) + gas("2025-01-29", "gas_energy", 2)
              + gas("2025-02-28", "gas_service", 1) + gas("2025-02-28", "gas_energy", 2)
              + gas("2025-02-28", "other_fees", 2)
              + gas("2025-03-31", "gas_service", 3))
    # one Gas Service segment plus two of another charge is NOT a split statement
    assert _split_gas_statements(detail) == ["2025-01-29", "2025-03-31"]
    electric = [
        {"statement_date": "2025-10-01", "period": "8/27/25 - 9/25/25", "days": "30"},
        {"statement_date": "2025-10-31", "period": "10/1/25 - 10/27/25", "days": "27"},
        {"statement_date": "2025-10-31", "period": "9/26/25 - 9/30/25", "days": "5"},
        {"statement_date": "2025-12-03", "period": "10/28/25 - 11/25/25", "days": "29"},
    ]
    multi = _multi_period_statements(electric)
    assert list(multi) == ["2025-10-31"] and [r["days"] for r in
                                              multi["2025-10-31"]] == ["5", "27"]
    # 9/26 through 11/25 is 5 + 27 + 29 = 61 days in three periods
    assert _extent_of(["2025-10-31", "2025-12-03"], electric) == (
        "2025-09-26", "2025-11-25", "61", "3", "2025-10-31", "2025-12-03")
    assert _months_inclusive("Aug 2025", "Jul 2026") == 12
    assert _months_inclusive("Dec 2025", "Jan 2026") == 2
    assert _months_inclusive("Jan 2026", "Jan 2026") == 1
    assert _mdy("2025-12-26") == "12/26/2025" and _mdy("2026-01-06") == "1/6/2026"
    try:
        _one([], "things")
        raise AssertionError("an empty selection must not pass")
    except ValueError:
        pass
    # an exemption excuses exact text in an exact number of places
    rule = (("f", r"covered 338 days", 1, "history: probe"),)
    assert not list(exemption_findings("f", "It covered 338 days then.", {}, rule))
    got = list(exemption_findings("f", "It covered 365 days then.", {}, rule))
    assert len(got) == 1 and "stale-exemption" in got[0] and \
        "justify the new value" in got[0], got
    got = list(exemption_findings(
        "f", "It covered 338 days. It covered 338 days.", {}, rule))
    assert len(got) == 1 and "exemption-count" in got[0], got
    # a pinned site figure reports its reason
    site = ("TECHNICAL.md:tu_open_n:incomplete-years", "f", "trueup",
            r"only (?P<a>\d+) of (?P<b>\d+) days", {"a": "n", "b": "=365"})
    assert not list(site_findings(site, "only 216 of 365 days", {"n": "216"}))
    got = list(site_findings(site, "only 216 of 366 days", {"n": "216"}))
    assert len(got) == 1 and "PINNED" in got[0] and "'366'" in got[0], got
    return ("split gas statements, multi-period statements, a statement list's "
            "extent, inclusive months and the exemption and pin rules each give "
            "the hand-worked answer on hand-built rows")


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
    case_a_two_fuel_count_is_checked_against_each_fuel,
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
    case_no_anchor_or_exemption_accepts_an_unchecked_number,
    case_every_exempted_number_is_reported_when_it_changes,
    case_the_round_four_counterexample_is_reported,
    case_an_exemption_matches_whole_numbers_only,
    case_a_derived_exemption_pins_its_place_count,
    case_an_artifact_exemption_is_bounded,
    case_every_tracked_document_is_scanned,
    case_the_round_four_derivations_match_hand_built_fixtures,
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
