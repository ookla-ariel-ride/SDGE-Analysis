#!/usr/bin/env python3
"""The orchestrator for issue #39 part 5: fills report-template.html from the
committed artifacts and a reader's own paid LLM key, and writes
index.generated.html -- never index.html.

PIPELINE
  1. Parse the template (report_blocks.parse_todo_blocks) and validate the
     classification map covers it exactly (report_blocks.validate_classification).
  2. Resolve every token in report_tokens.TOKENS, separating real values from
     KNOWN_GAPS "gap" tokens report_tokens.py cannot source at all.
  3. Override the one token in REPORT-REQUIREMENTS.md section 11's provenance
     note -- see PROVENANCE OVERRIDE below. This is the one deliberate
     departure from a literal reading of report_tokens.py's own values, and
     it is load-bearing for this module's privacy/honesty guarantees.
  4. For every TODO block, by its report_blocks.CLASSIFICATION:
       - "data": call its report_blocks.DATA_BUILDERS function. No model
         call, no numeral guard (the digits are read straight from a
         committed artifact by report_blocks.py's own code, the same trust
         boundary report_tokens.py's "derived" tokens already carry).
       - "human": splice a caller-supplied answer if one was given (via
         --human-answers), a literal string this script never invents;
         otherwise the block is left unresolved and reported.
       - "prose": build a per-block request (that block's own TODO text plus
         ONLY the token values in its report_blocks.scope_tokens_for_block
         scope, less gaps and less any token whose value is markup rather
         than language -- see build_scope_values -- and never the
         surrounding HTML), run it through
         llm_providers.preflight(), then llm_providers.call(). The returned
         fragment is checked by the numeral guard (find_fragment_violations);
         a violation gets ONE corrective retry, then the block hard-fails.
         Successful fragments are cached under private/report_cache/ keyed by
         a hash of the block id, PROMPT_VERSION, its exact scoped token
         values, its own TODO text, the provider and the model -- so a
         second run with nothing changed makes zero new calls, and changing
         one artifact value invalidates only the blocks whose scope included
         the token that moved.
  5. If any block, or any LIVE KNOWN_GAPS token (report_blocks.LIVE_GAP_TOKENS)
     with no --human-answers override, is left unresolved, NOTHING is
     written: every failure is collected and reported, and the run exits
     non-zero. Never a partial file.
  6. Otherwise: fill the <script> block's `const D` chart-data placeholders
     (see CHART DATA below) with the same literal-substring-and-assert
     technique the rest of this module uses, splice every TODO block's
     fragment into the template at its exact comment span, then run ONE
     global {{TOKEN}} substitution pass over the whole document (this also
     resolves any {{TOKEN}} a data-builder's own output referenced, e.g.
     {{PEAK_WINDOW}} inside the price-map table). Stage the result to a temp
     file, stamp it (issue #251), then run the whole-page prose-rhythm gate
     on the staged page (issue #263, see rhythm_failures() below): the same
     `prose_rhythm.py --strict` check the committed index.html is held to,
     over the same three tiers. prose_lint guards each fragment on its own;
     the em-dash and tail limits are rates over a tier, which no fragment
     can see, so a model can clear every fragment check and still hand back
     a page the committed one would fail. A page that breaks a limit is
     reported with the gate's own offender list and not promoted, so the
     previous index.generated.html survives intact. Otherwise hand the
     staged file to analysis.publish.
     promote_set() as "index.generated.html" -- the same crash-consistent,
     single-writer promotion battery_plan_matrix.py and friends use for
     data/*.json. index.html is never touched.

PROVENANCE OVERRIDE (REPORT-REQUIREMENTS.md section 11 / issue #39's own explicit design)
  report_tokens.py's PROVENANCE_STATEMENT is built from four required
  true-or-false answers in private/household.yaml's `provenance` block (AI
  assistance, two reviews, a re-work) and two optional scope answers. They are household data, not repository literals --
  which matters for the egress trust model below, where the token is
  deliberately NOT labelled household_token.

  This module does not use those answers at all. resolve_tokens_with_gaps()
  SKIPS the token rather than resolving it: a run of this script is a new
  page, and no household answer about an earlier page can describe it. The
  statement is then written unconditionally, for this module's output only
  (report_tokens.py itself is untouched, so index.html's own provenance note
  is unaffected), as GENERATED_PROVENANCE_STATEMENT: a fixed, digit-free
  sentence that names no provider and no model and says that no independent
  or adversarial review of this specific run has been performed. It is
  intentionally NEVER overridable, by --human-answers or anything else: the
  issue's own text names "the script never emits any review-claim text under
  any circumstance, full stop" as the simplest correct design, and that is
  what test_generate_report.py asserts. THE WHOLE PAGE IS HELD TO IT, not
  only the slot: find_provenance_claims() refuses, in every prose fragment and
  again over the finished page, any other sentence that claims a review, says
  what produced the work or names a tool, vendor or model (see the comment
  above _REVIEW_CLAIM_RE). A human who has had the generated
  page reviewed records that in household.yaml and fills the template by the
  manual route. The provider and model of the run stay in the private run
  manifest, which is not published.

CHART DATA
  report-template.html's <script> block declares `const D = {...}`, whose
  chart-series fields are placeholder JS comments (e.g.
  `hourlyS_imp:[/* 24 hourly values -- summer avg-kW grid import */]`), plus
  two similarly-commented array literals inline in the §5 periods chart's own
  config. These are not {{TOKEN}} references or <!-- TODO --> blocks -- a
  different fill-in shape report_blocks.py's 105-block classification does
  not cover -- but they are exactly the "data" class the issue describes
  ("table rows... chart series, the const D block... day-band stamps"), and
  a generated report with empty charts would not be a usable deliverable.
  fill_chart_data() replaces each placeholder with real values from
  data/report_data.json, data/battery_dispatch_policies.json,
  data/carbon_fullyear_results.json and data/tou_spread.json, using the
  SAME derivations test_report_consistency.py's existing cases already
  check index.html's hand-written arrays against (bat_now_S = hourly_S.imp
  rounded to 2dp, spLabels/spSummer/spWinter/spBreak built by merging both
  seasons' series exactly as case_spread_chart_series_match_their_artifact
  reads them back) -- so the same test file's existing idioms apply
  unchanged to the generated output. Every replacement is an EXACT literal
  substring match, asserted present before replacing, so a template edit
  that changes the placeholder wording fails closed instead of silently
  leaving an empty array.

  data/portable_solar_storage.json supplies the additional matched balcony
  charts through balcony_chart_projection(). Its chart_data schema 1 holds
  twelve seasonal hourly profiles with interval counts and elapsed hours.
  The projection also copies the existing complete incremental cost rows and
  subtracts matched monthly before/after bills for both credit treatments.
  It preserves the source IDs, cost scope, negative savings, and null economics.
  The exact object placeholder is `balcony:/* matched balcony chart data */null`.
  This path performs no dispatch and estimates no equipment-only payback.

NUMERAL GUARD
  A prose fragment is rejected if it contains a digit that is not inside
  EITHER a {{TOKEN}} reference naming a real report_tokens.TOKENS entry, OR
  a "§N" section reference. NUMERAL_LITERAL_ALLOWLIST is an additional,
  committed set of exact literal substrings exempted from the digit scan; it
  starts EMPTY and stays that way unless a genuinely unavoidable case turns
  up (none has) -- CLAUDE.md section 0 requires every figure trace to a
  script, and a token is that trace, so this repo does not pre-populate the
  allowlist "just in case."
"""
import argparse
import datetime as dt
import hashlib
import json
import pathlib
import re
import sys
import tempfile
import time
from html import escape as _html_escape  # `html` is already this module's own
                                          # convention for "the document text"
                                          # (render(html, ...), fill_chart_data(html),
                                          # run(..., html=None)) -- imported this way
                                          # to avoid shadowing every one of those.
from html.parser import HTMLParser as _HTMLParser

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import llm_providers as lp   # noqa: E402
import prose_lint             # noqa: E402
import prose_rhythm           # noqa: E402
import publish               # noqa: E402
import report_blocks as rb   # noqa: E402
import report_tokens as rt   # noqa: E402
import stamp_report_version as srv  # noqa: E402

ROOT = rt.ROOT
DEFAULT_CACHE_DIR = ROOT / "private" / "report_cache"
DEFAULT_MANIFEST_PATH = ROOT / "private" / "report_generation_manifest.json"

PROMPT_VERSION = "generate_report/v1"
MAX_TOKENS = 700

# The whole published provenance statement of a generated page. It names no
# provider and no model (issue #321: the page credits no tool), and it never
# claims a review.
GENERATED_PROVENANCE_STATEMENT = (
    "the analysis, report, and supporting documents were produced with AI assistance, by "
    "filling this template from the committed data artifacts with "
    "<code>analysis/generate_report.py</code>. No independent or adversarial review of "
    "this specific run has been performed.")

# Normal (non-truncated, non-error) finish reasons per vendor's own vocabulary
# -- anything else is treated the same as a numeral-guard failure: one retry,
# then a hard fail for that block. Never spliced in as a partial fragment.
NORMAL_FINISH = {
    "anthropic": {"end_turn", "stop_sequence"},
    "openai": {"stop"},
    "google": {"STOP"},
}

SYSTEM_PROMPT = (
    "You are filling in exactly ONE numbered slot of a pre-built energy analysis "
    "report template. You will be given that slot's own original authoring "
    "instruction and a list of ALREADY-COMPUTED values you may cite. Rules, "
    "enforced mechanically after you answer:\n"
    "1. Write ONLY the replacement HTML fragment for this one slot -- no "
    "surrounding HTML, no other slot's content. The ONLY HTML tags you may "
    "use are <b> <i> <em> <strong> <code> <sup> <sub>, and <a href=\"#sN\"> "
    "for an internal section link -- no other tag, no attribute other than "
    "that one href, no style attribute, no event-handler attribute. Every "
    "tag you open must be closed.\n"
    "2. Never write a bare digit, and never spell a quantity out in words "
    "either (no 'roughly two-thirds', no 'about forty percent', no 'the "
    "majority', no 'several'). Every quantity must be written as "
    "{{TOKEN_NAME}} using one of the token names you were given verbatim -- "
    "never invent a token name, never paraphrase a number into words. A "
    "reference to a report section is written as §N (e.g. §3), which is "
    "allowed and is not a token.\n"
    "3. If the instruction asks for a fact you were not given a token for, "
    "write around it in qualitative language rather than inventing a figure.\n"
    "4. Avoid rule-of-three padding, negative parallelism ('not just X, but "
    "Y'), filler transitions, and promotional adjectives -- write like a "
    "careful engineering notebook, not marketing copy.\n"
    "This system prompt itself is drawn from CLAUDE.md sections 0 and 10's "
    "reporting rules (a public, committed file in this repository).")


class BlockFailure(Exception):
    def __init__(self, block_id, reason):
        self.block_id = block_id
        self.reason = reason
        super().__init__(f"{block_id}: {reason}")


# ---------------------------------------------------------------------------
# Token resolution, with gaps kept visible rather than raising.
# ---------------------------------------------------------------------------
# The token apply_provenance_overrides ALWAYS replaces. Named once so the
# override and the egress label below cannot drift apart.
PROVENANCE_OVERRIDDEN = ("PROVENANCE_STATEMENT",)


def resolve_tokens_with_gaps():
    """{name: rendered_string} for every resolvable token; the set of names
    whose kind is LITERALLY 'gap' (report_tokens.KNOWN_GAPS) and so never
    resolve BY DESIGN; and resolve_failures, a list of (name, message) for
    any OTHER token whose resolution raised SystemExit for a REAL reason --
    a missing or malformed data/*.json or *.csv, a broken household.yaml
    path, a future report_tokens.py regression. Only kind == "gap" gets
    silently folded into `gaps` -- adversarial review found an earlier
    version of this function caught every SystemExit and treated it as an
    expected gap regardless of the token's actual kind, which would let a
    real artifact failure disappear silently instead of blocking the run.
    Never raises itself: the caller (run()) folds resolve_failures into its
    own failures list, so a broken token is reported and blocks the write
    exactly like a failed block, with the run never claiming success while
    quietly missing required data."""
    resolved, gaps, resolve_failures = {}, set(), []
    for name, spec in rt.TOKENS.items():
        # The provenance statement is NOT resolved here, because this module
        # replaces it a moment later and the household's answers describe
        # another page. Resolving it anyway made an unanswered provenance
        # block abort the run: report_tokens.py refuses anything but four
        # booleans, and that refusal landed in resolve_failures -- which
        # run() folds into its own failures, so the report never wrote.
        # Skipping is the fix rather than swallowing the error: an override
        # is coming, so there is no question to answer here (issue #135,
        # found by adversarial review).
        if name in PROVENANCE_OVERRIDDEN:
            continue
        try:
            resolved[name] = rt.resolve_token(name, spec)
        except SystemExit as e:
            if spec.get("kind") == "gap":
                gaps.add(name)
            else:
                resolve_failures.append((name, str(e)))
    return resolved, gaps, resolve_failures


def apply_provenance_overrides(resolved, provider, model):
    """`resolved` with the provenance statement of a generated page. The
    provider and model are accepted and deliberately not published: the
    statement names no tool, and the private run manifest records them."""
    out = dict(resolved)
    out["PROVENANCE_STATEMENT"] = GENERATED_PROVENANCE_STATEMENT
    return out


# ---------------------------------------------------------------------------
# Chart data (`const D`): mechanical, artifact-sourced, no LLM/numeral guard.
# ---------------------------------------------------------------------------
def _month_labels_with_partial_marks():
    bw = rt._json("behavior_rebuild.json")["window"]
    start = dt.date.fromisoformat(bw["start"].split(" ")[0])
    end = dt.date.fromisoformat(bw["end"].split(" ")[0])
    rd = rt._json("report_data.json")
    labels = []
    for lab in rd["monthly"]["labels"]:
        year, month = (int(x) for x in lab.split("-"))
        import calendar
        last_day = calendar.monthrange(year, month)[1]
        month_start, month_end = dt.date(year, month, 1), dt.date(year, month, last_day)
        partial = month_start < start or month_end > end
        labels.append(f"{rt._MONTH_ABBR[month]}{str(year)[2:]}" + ("*" if partial else ""))
    return labels


def _spread_series():
    sp = rt._json("tou_spread.json")["delivery_spread"]
    summer = dict(sp["summer"]["series"])
    winter = dict(sp["winter"]["series"])
    dates = sorted(set(summer) | set(winter))
    labels = [d[2:] for d in dates]     # "20YY-MM-DD" -> "YY-MM-DD"
    spSummer = [summer.get(d) for d in dates]
    spWinter = [winter.get(d) for d in dates]
    spBreak = {"summer": dates.index(sp["summer"]["post_break"]["break_date"]),
              "winter": dates.index(sp["winter"]["post_break"]["break_date"])}
    return labels, spSummer, spWinter, spBreak


def _js_array(values):
    return json.dumps(values, allow_nan=False)



def balcony_chart_projection(study=None):
    """Project matched chart sources without dispatch or new financial estimates."""
    import calendar
    import copy
    if study is None:
        study = rt._json('portable_solar_storage.json')
    chart = study['chart_data']
    rows = {row['id']: row for row in study['scenarios']}
    financial = {row['scenario_id']: row for row in
                 study['financial_sensitivities']['incremental_complete_cost_sensitivities']}
    start = dt.date.fromisoformat(study['provenance']['window_start'].split(' ')[0])
    end = dt.date.fromisoformat(study['provenance']['window_end'].split(' ')[0])
    months = []
    for ym in sorted(study['baseline']['post_behavior']['monthly']):
        year, month = map(int, ym.split('-'))
        partial = dt.date(year, month, 1) < start or dt.date(year, month, calendar.monthrange(year, month)[1]) > end
        months.append({'id': ym, 'partial': partial,
                       'label': f'{rt._MONTH_ABBR[month]} {year}' + ('*' if partial else '')})
    homes = {}
    for capacity in ('0', '13.5', '27'):
        prefix = '' if capacity == '0' else f'home_{capacity}kwh_'
        baseline_id = 'post_free_fix' if capacity == '0' else f'large_{capacity}kwh_11.5kw'
        before = study['baseline']['post_behavior'] if capacity == '0' else rows[baseline_id]['bill']
        combined_suffix = '' if capacity == '0' else '_home_first'
        group = {'baseline_id': baseline_id,
                 'hourly': {'baseline': baseline_id, 'panels': f'{prefix}pv_0.8kw_zero_credit',
                            'portable': 'battery_power_0.8kw' if capacity == '0' else f'{prefix}small_0.8kw_home_first',
                            'combined': f'{prefix}combined_0.8kw_zero_credit{combined_suffix}'},
                 'purchases': {}}
        for package, source_package in (('panels', 'pv'), ('combined', 'combined')):
            treatments = {}
            for treatment in ('credited', 'zero_credit'):
                suffix = combined_suffix if package == 'combined' else ''
                identifier = f'{prefix}{source_package}_0.8kw_{treatment}{suffix}'
                row = copy.deepcopy(financial[identifier])
                if row['baseline_id'] != baseline_id:
                    raise ValueError(f'{identifier}: chart financial baseline does not match')
                after = rows[identifier]['bill']
                row['monthly_before_total_usd'] = [before['monthly'][m['id']]['total_usd'] for m in months]
                row['monthly_after_total_usd'] = [after['monthly'][m['id']]['total_usd'] for m in months]
                row['monthly_savings_usd'] = [a - b for a, b in zip(row['monthly_before_total_usd'], row['monthly_after_total_usd'])]
                treatments[treatment] = row
            group['purchases'][package] = treatments
        homes[capacity] = group
    return {'schema_version': 1, 'basis': copy.deepcopy(chart['basis']),
            'profiles': copy.deepcopy(chart['profiles']), 'months': months, 'home_storage': homes}


def chart_data_replacements():
    """{exact_placeholder_substring: replacement_substring} for every const D
    field and the two inline periods-chart arrays."""
    rd = rt._json("report_data.json")
    dp = rt._json("battery_dispatch_policies.json")
    carbon = rt._json("carbon_fullyear_results.json")
    pc = rd["periods_chart"]
    if pc["order"] != ["sop", "off", "on"]:
        raise SystemExit("generate_report: report_data.json periods_chart.order changed; "
                         "the periods-chart fill-in below assumes sop/off/on")
    spLabels, spSummer, spWinter, spBreak = _spread_series()
    bat_now_S = [round(v, 2) for v in rd["hourly_S"]["imp"]]

    repl = {
        "balcony:/* matched balcony chart data */null":
            f"balcony:{json.dumps(balcony_chart_projection(), allow_nan=False)}",
        "hourlyS_imp:[/* 24 hourly values — summer avg-kW grid import */]":
            f"hourlyS_imp:{_js_array(rd['hourly_S']['imp'])}",
        "hourlyS_exp:[/* 24 hourly values — summer avg-kW solar export */]":
            f"hourlyS_exp:{_js_array(rd['hourly_S']['exp'])}",
        "hourlyW_imp:[/* 24 hourly values — winter avg-kW grid import */]":
            f"hourlyW_imp:{_js_array(rd['hourly_W']['imp'])}",
        "hourlyW_exp:[/* 24 hourly values — winter avg-kW solar export */]":
            f"hourlyW_exp:{_js_array(rd['hourly_W']['exp'])}",
        'mLabels:[/* month labels, e.g. "Jul25*","Aug25",... */]':
            f"mLabels:{_js_array(_month_labels_with_partial_marks())}",
        "mImp:[/* monthly grid-import kWh totals (same length as mLabels) */]":
            f"mImp:{_js_array([round(v) for v in rd['monthly']['imp']])}",
        "mExp:[/* monthly solar-export kWh totals (same length as mLabels) */]":
            f"mExp:{_js_array([round(v) for v in rd['monthly']['exp']])}",
        "mCost:[/* monthly modeled energy cost in $ (same length as mLabels) */]":
            f"mCost:{_js_array(rd['monthly']['cost'])}",
        "bat_now_S:[/* 24 hourly values — current grid import (no battery) */]":
            f"bat_now_S:{_js_array(bat_now_S)}",
        "bat_pw3_S:[/* 24 hourly values — with one battery */]":
            f"bat_pw3_S:{_js_array(dp['pw3']['published_profile_S'])}",
        "bat_pw3x_S:[/* 24 hourly values — with expanded battery */]":
            f"bat_pw3x_S:{_js_array(dp['pw3x']['published_profile_S'])}",
        "carb:[/* 24 hourly values */]":
            f"carb:{_js_array(carbon['intensity_kg_per_mwh']['annual_avg_by_hour'])}",
        'spLabels:[/* "YY-MM-DD" segment-midpoint labels, both seasons merged and sorted */]':
            f"spLabels:{_js_array(spLabels)}",
        "spSummer:[/* summer spread $/kWh, null where the label belongs to winter */]":
            f"spSummer:{_js_array(spSummer)}",
        "spWinter:[/* winter spread $/kWh, null where the label belongs to summer */]":
            f"spWinter:{_js_array(spWinter)}",
        "spBreak:{summer:/* index */0,winter:/* index */0}":
            f"spBreak:{{summer:{spBreak['summer']},winter:{spBreak['winter']}}}",
        "data:[/* 3 values: kWh by TOU period */]":
            f"data:{_js_array([round(v) for v in pc['import_kwh']])}",
        "data:[/* 3 values: gross import $ by TOU period */]":
            f"data:{_js_array([round(v) for v in pc['import_cost']])}",
    }
    return repl


def fill_chart_data(html):
    for placeholder, replacement in chart_data_replacements().items():
        if placeholder not in html:
            raise SystemExit("generate_report: chart-data placeholder not found (template "
                             f"wording changed?): {placeholder!r}")
        html = html.replace(placeholder, replacement, 1)
    return html


# ---------------------------------------------------------------------------
# The numeral guard.
# ---------------------------------------------------------------------------
_TOKEN_REF_RE = re.compile(r"\{\{([A-Z0-9_]*)\}\}")
_SECTION_REF_RE = re.compile(r"§\d+")
_DIGIT_RE = re.compile(r"\d")

# Committed literal allowlist for the numeral guard. Deliberately empty: see
# this module's docstring. Entries, if any is ever justified, are EXACT
# substrings (not regexes) that are exempted from the digit scan wherever
# they appear verbatim in a fragment.
NUMERAL_LITERAL_ALLOWLIST = frozenset()

# ---------------------------------------------------------------------------
# Word-number / fraction / vague-quantifier detection (adversarial review
# finding 2): a decimal-digit scan alone misses an invented quantity spelled
# out in words ("roughly two-thirds of imports", "about forty percent") --
# an LLM told "never write a bare digit" can trivially comply while still
# stating an unbacked number. These patterns are additional, INDEPENDENT
# violations (not a replacement for the digit scan above); {{TOKEN}}/§N spans
# do not exempt them, since a token's rendered STRING is never itself matched
# against these word patterns (find_fragment_violations only scans the raw
# fragment text a model wrote, not resolved token values).
#
# Design choices, spelled out because both are judgment calls:
#   - "one" is DELIBERATELY EXCLUDED from the cardinal-word list. It is
#     overwhelmingly an indefinite pronoun/article in this report's own
#     reference voice ("one option", "no one", "someone", "one of the three
#     packages") rather than a quantity, and including it produced far more
#     false positives than caught fabrications. This is an accepted residual
#     gap: "saves one hundred dollars" is still caught (via "hundred"), a
#     bare "saves one dollar" would not be. "two" and up stay in the list --
#     they are overwhelmingly real quantities when they appear in this
#     report's prose ("two EVs" is exactly the kind of invented countable
#     fact OTHER_MAJOR_LOADS should back instead).
#   - Fraction words that double as ordinals ("third", "quarter", "fourth", ...)
#     are flagged only in a QUANTITY-shaped context (preceded by an article/
#     number word, or followed by "of"/"the") -- "the third package option"
#     (an ordinal referring to LOW/MID/HIGH) is not flagged; "roughly a third
#     of imports" and "two-thirds of production" are. "half" has no common
#     non-quantity reading in this report's prose, so it is flagged bare.
#   - Vague quantifiers ("roughly", "majority", "several", "a few", "most",
#     "many", "much", "handful", "fraction", "bulk", "countless", ...) are
#     treated as HARD violations, not soft warnings, matching this repo's
#     consistent fail-closed bias elsewhere (KNOWN_GAPS, human-block
#     blocking, egress preflight's fail-safe-on-no-gitleaks) -- "most of the
#     on-peak imports" is exactly the kind of claim ONPEAK_IMPORT_SHARE_PCT
#     should express as a token instead. This trades a higher false-positive/
#     retry rate for never silently publishing an unbacked quantity claim.
#     "most"/"many" match STANDALONE, not gated on a following "of" -- a
#     second adversarial review pass found that dropping "of" ("most on-peak
#     imports happen in the evening") defeated the original of-gated pattern
#     entirely, and that construction is at least as natural as the gated
#     one, not just an adversarial trick.
#   - Multiplier words ("doubles", "triples", "twice") are their own class:
#     "the battery doubles the savings" and "twice as much power is
#     exported" state an invented multiplicative fact exactly like a
#     spelled-out number would.
_CARDINAL_WORDS = ("two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|"
                   "thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|"
                   "twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|"
                   "hundred|thousand|million|billion")
_FRACTION_ORDINAL_WORDS = "third|quarter|fourth|fifth|sixth|seventh|eighth|ninth|tenth"
_VAGUE_QUANTIFIER_WORDS = ("roughly|approximately|nearly|majority|several|dozens|numerous|"
                          "many|much|handful|fraction|bulk|countless")
_MULTIPLIER_WORDS = "quadruple(?:s|d)?|triple(?:s|d)?|double(?:s|d)?|twice"
# "most" is graded ("most" is the superlative of "many"/adjectives), so it has
# a genuine second reading this list's other words don't: "the most efficient
# dispatch policy" / "the most affordable package" state an ordinary
# superlative comparison, not an invented quantity -- a third adversarial
# review pass found "most"'s standalone match false-positiving on exactly
# this construction. "the most ADJECTIVE" is that comparison; bare "most"
# with no preceding "the" (or "most" followed directly by "of") is
# overwhelmingly the "majority of" quantifier sense this guard exists to
# catch ("most on-peak imports happen...", "most of the savings"). Excluding
# "most" only when immediately preceded by "the" keeps both real cases
# working: "the most efficient..." is exempt, "most imports..." still flags.
_MOST_QUANTIFIER_RE = re.compile(r"(?<!\bthe )\bmost\b", re.I)

_WORD_NUMBER_PATTERNS = [
    (re.compile(r"\b(" + _CARDINAL_WORDS + r")\b", re.I), "spelled-out cardinal number"),
    (re.compile(r"\bhalf\b", re.I), "spelled-out fraction ('half')"),
    (re.compile(r"\b(a|an|one|" + _CARDINAL_WORDS + r")[\s-]+(" + _FRACTION_ORDINAL_WORDS
               + r")s?\b", re.I), "spelled-out fraction"),
    (re.compile(r"\b(" + _FRACTION_ORDINAL_WORDS + r")s?\s+(of|the)\b", re.I),
     "spelled-out fraction"),
    (re.compile(r"\b(" + _VAGUE_QUANTIFIER_WORDS + r")\b", re.I), "vague quantifier"),
    (_MOST_QUANTIFIER_RE, "vague quantifier ('most', not the superlative 'the most ADJ')"),
    (re.compile(r"\ba\s+few\b", re.I), "vague quantifier ('a few')"),
    (re.compile(r"\b(" + _MULTIPLIER_WORDS + r")\b", re.I), "multiplier word"),
]


def _word_number_violations(fragment):
    violations = []
    for pattern, label in _WORD_NUMBER_PATTERNS:
        m = pattern.search(fragment)
        if m:
            violations.append(f"{label}: {m.group(0)!r}")
    return violations


# ---------------------------------------------------------------------------
# HTML-structure validation (review, finding 2): the numeral guard and
# prose_lint.py check invented QUANTITIES and WRITING STYLE only -- neither
# looks at HTML structure at all, so "<script>alert(1)</script>" or a tag
# with an onerror= attribute has zero digits and no banned phrase, passes
# both checks cleanly, and would be spliced straight into a page meant to be
# published on GitHub Pages. This is the mechanical gate for that: stdlib
# html.parser.HTMLParser only (this repo's zero-new-dependencies rule
# applies here too -- no bleach, no new package), a small allowlist of the
# INERT INLINE tags this report's own prose actually uses (checked directly
# against index.html/report-template.html's real usage: <b>, <i>, <em>,
# <code> appear throughout prose; <strong>/<sup>/<sub> do not appear today
# but are the same trust class and cost nothing to allow; <a> is used only
# for internal #sN section links in prose, never an external URL or a
# javascript:/data: scheme), a narrow per-tag attribute allowlist (nothing
# but href, and only on <a>), and a same-document-anchor-only rule for that
# href. Anything else -- <script>, <style>, <iframe>, <object>, <embed>,
# <form>, <img>, <svg>, <div>, <span>, any on* event-handler attribute on
# ANY tag, any style attribute, any non-#sN href, or an unbalanced/
# improperly-nested tag -- is rejected.
# ---------------------------------------------------------------------------
ALLOWED_INLINE_TAGS = {
    "b": frozenset(), "i": frozenset(), "em": frozenset(), "strong": frozenset(),
    "code": frozenset(), "sup": frozenset(), "sub": frozenset(),
    "a": frozenset({"href"}),
}
_INTERNAL_ANCHOR_HREF_RE = re.compile(r"^#s\d+$")
# Same shape, NOT anchored -- used by find_fragment_violations to exempt an
# internal anchor's digit(s) from the numeral guard wherever the substring
# appears (e.g. inside href="#s3"). Digits INSIDE the section id are not an
# invented quantity, and find_html_structure_violations already constrains
# where the anchored, whole-value form may legally appear at all.
_INTERNAL_ANCHOR_HREF_RE_LOOSE = re.compile(r"#s\d+")
_URL_SCHEME_RE = re.compile(r"^\s*([a-zA-Z][a-zA-Z0-9+.\-]*):")


class _StructureViolation(Exception):
    def __init__(self, message):
        self.message = message
        super().__init__(message)


class _FragmentHTMLValidator(_HTMLParser):
    """Raises _StructureViolation from within a handler on the FIRST problem
    found -- this is a validator, not an enumerator of every issue, so it
    short-circuits like a parser error would. `stack` tracks open tags so
    find_html_structure_violations can additionally check it is EMPTY once
    parsing finishes (an unclosed <b> at the end of a fragment raises
    nothing DURING parsing -- HTMLParser is lenient about missing close
    tags -- so the emptiness check after the fact is what actually catches
    it)."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []

    def _check_tag(self, tag, attrs):
        if tag not in ALLOWED_INLINE_TAGS:
            raise _StructureViolation(f"disallowed HTML tag <{tag}>")
        allowed_attrs = ALLOWED_INLINE_TAGS[tag]
        for name, value in attrs:
            lname = (name or "").lower()
            if lname.startswith("on"):
                raise _StructureViolation(
                    f"<{tag}> carries an event-handler attribute {name!r}")
            if lname == "style":
                raise _StructureViolation(f"<{tag}> carries a style attribute")
            if lname not in allowed_attrs:
                raise _StructureViolation(f"<{tag}> carries a disallowed attribute {name!r}")
            if lname == "href":
                v = value or ""
                if not _INTERNAL_ANCHOR_HREF_RE.match(v):
                    raise _StructureViolation(
                        f"<a href={value!r}> is not a bare internal section anchor "
                        "(must match ^#s\\d+$)")
                if _URL_SCHEME_RE.match(v):
                    raise _StructureViolation(
                        f"<a href={value!r}> carries a URL scheme, not a bare anchor")

    def handle_starttag(self, tag, attrs):
        self._check_tag(tag, attrs)
        self.stack.append(tag)

    def handle_startendtag(self, tag, attrs):
        self._check_tag(tag, attrs)
        # self-closed (e.g. <a href="#s3"/>) -- nothing left to balance later.

    def handle_endtag(self, tag):
        if not self.stack or self.stack[-1] != tag:
            raise _StructureViolation(
                f"unbalanced or improperly nested </{tag}> (open tag stack: {self.stack})")
        self.stack.pop()


def find_html_structure_violations(fragment):
    """List of human-readable violation strings; empty means the fragment's
    HTML structure is clean. See the module-level comment above
    ALLOWED_INLINE_TAGS for exactly what is and is not allowed."""
    validator = _FragmentHTMLValidator()
    try:
        validator.feed(fragment)
        validator.close()
    except _StructureViolation as e:
        return [f"HTML structure violation: {e.message}"]
    if validator.stack:
        return [f"HTML structure violation: unclosed tag(s) at end of fragment: "
               f"{validator.stack}"]
    return []


def find_fragment_violations(fragment, allowed_tokens=None):
    """List of human-readable violation strings; empty means the fragment is
    clean. Checks, all independent: an unrecognized {{TOKEN}} reference
    (whether or not its name contains digits); a reference to a token that
    IS real but outside `allowed_tokens` (see below); any digit character
    outside a valid {{TOKEN}}, a §N reference, or a literal allowlist entry;
    any spelled-out number, fraction, or vague quantifier word (see
    _WORD_NUMBER_PATTERNS above) -- a decimal-digit scan alone cannot catch
    "roughly two-thirds" or "about forty percent"; and any HTML-structure
    violation (see find_html_structure_violations) -- a disallowed tag, a
    disallowed attribute, an event-handler or style attribute, a non-#sN
    href, or an unbalanced/improperly-nested tag.

    allowed_tokens: an optional iterable of token names the ORIGINATING
    BLOCK was actually shown (its own report_blocks.scope_tokens_for_block
    scope) -- when given, a {{TOKEN}} reference to a real report_tokens.
    TOKENS name that is NOT in this set is rejected exactly like a reference
    to a nonexistent token. This is what keeps the per-block sandbox
    (adversarial review: "the model is handed one TODO block's own scope and
    nothing else") true of the OUTPUT, not just the prompt -- without it, a
    fragment could cite any of the 143 tokens in the whole system, not just
    the ones its own block was given, and it would still resolve in the
    final render. None (the default) accepts any real token -- used by
    generic/standalone callers (tests, prose_lint-adjacent tooling) that
    aren't validating one specific block's own scoped output."""
    violations = []
    safe_spans = []
    allowed = set(allowed_tokens) if allowed_tokens is not None else None
    for m in _TOKEN_REF_RE.finditer(fragment):
        name = m.group(1)
        if name not in rt.TOKENS:
            violations.append(f"references unknown token {{{{{name}}}}}, not in report_tokens.TOKENS")
        elif allowed is not None and name not in allowed:
            violations.append(f"references token {{{{{name}}}}}, a real token but outside "
                              "this block's own scope")
        else:
            safe_spans.append(m.span())
    for m in _SECTION_REF_RE.finditer(fragment):
        safe_spans.append(m.span())
    for m in _INTERNAL_ANCHOR_HREF_RE_LOOSE.finditer(fragment):
        # the digit(s) inside an internal section anchor like #s3 are not an
        # invented quantity -- they're a section id, and find_html_structure_
        # violations() already independently constrains WHERE this exact
        # substring may legally appear (only inside <a href="#sN">, nothing
        # else) via _INTERNAL_ANCHOR_HREF_RE's anchored, whole-value match.
        safe_spans.append(m.span())
    for literal in NUMERAL_LITERAL_ALLOWLIST:
        start = 0
        while True:
            idx = fragment.find(literal, start)
            if idx == -1:
                break
            safe_spans.append((idx, idx + len(literal)))
            start = idx + len(literal)
    bad_positions = [m.start() for m in _DIGIT_RE.finditer(fragment)
                     if not any(s <= m.start() < e for s, e in safe_spans)]
    if bad_positions:
        ctx = []
        for pos in bad_positions[:5]:
            ctx.append(fragment[max(0, pos - 12):pos + 3])
        violations.append(f"{len(bad_positions)} bare digit(s) outside any {{{{TOKEN}}}} or "
                          f"§N reference, e.g. near: {ctx}")
    violations.extend(_word_number_violations(fragment))
    violations.extend(find_html_structure_violations(fragment))
    violations.extend(f"{kind}: {sentence!r}"
                      for kind, sentence in find_provenance_claims(_claim_text(fragment)))
    return violations


# ---------------------------------------------------------------------------
# PRODUCTION AND REVIEW CLAIMS BELONG TO ONE SLOT (issue #321, review 4
# finding 13). A generated page states how it was produced in one controlled
# sentence, which this module writes itself and which says that no review of
# the run has been performed. A model, a token value, a data row or a human
# answer that says anywhere else that the work was reviewed, or says what
# produced it, contradicts that sentence or adds a claim nobody checked.
#
# So three shapes are refused everywhere outside the slot, in each prose
# fragment (where the one retry can still correct it) and again over the whole
# finished page (where a token value, a table cell or a human answer is
# caught too):
#
#   a review claim       "reviewed", "reviewers checked", "independently
#                        reviewed", "audited by", "verified by an independent"
#   a production claim   "generated by", "generated with", "written by a
#                        model", "AI-assisted", "with AI assistance"
#
# Each of the first two is refused in the ACTIVE voice as well as the passive
# (issue #324): "A second analyst audited this report." and "An assistant
# drafted this page." make the same claim as "audited by" and "drafted by an
# assistant". The active shapes are a checking verb with the report, its
# data, methods or conclusions as the object; a named kind of checker
# (analyst, auditor, engineer, expert, firm ...) followed by a checking verb;
# and a kind of software followed by a writing verb and the page as object.
#   a named tool         an assistant, vendor or model family, or the words
#                        "AI", "LLM" and "language model"
#
# The lists are shapes of a CLAIM. "The audited year" and "cross-checked by
# charger telemetry" describe the data and stay; the tests hold both.
# ---------------------------------------------------------------------------
_REVIEW_CLAIM_RE = re.compile(
    r"\breviewed\b|\breviewers?\b"
    r"|\b(?:peer|independent|independently|adversarial|adversarially|external|externally|"
    r"third[- ]party)[- ]review(?:s|ed|ing)?\b"
    r"|\b(?:independent|adversarial|external|third[- ]party) (?:audit|check|verification)\b"
    r"|\baudited by\b"
    r"|\b(?<!cross-)(?:checked|verified|validated|vetted|approved|confirmed|signed off) by "
    r"(?:an? |the )?(?:independent|external|second|third|human|expert|outside|reviewer)"
    r"|\breview (?:of|by) (?:this|the) (?:report|analysis|page|run|data|methods|conclusions)"
    r"|\b(?:audited|vetted|examined|inspected|checked|verified|validated|approved|confirmed|"
    r"signed off on|proofread|critiqued|scrutini[sz]ed) (?:this|the|each|every) "
    r"(?:report|analysis|page|run|documents?|methods?|conclusions?|findings|results|work|"
    r"figures|numbers|data|calculations?)\b"
    r"|\b(?:analyst|auditor|engineer|expert|consultant|colleague|professional|specialist|"
    r"accountant|firm|party|person|someone|human|team|panel) (?:\w+ ){0,2}"
    r"(?:audited|vetted|examined|inspected|checked|verified|validated|approved|confirmed|"
    r"critiqued|signed off)\b",
    re.I)
_PRODUCTION_CLAIM_RE = re.compile(
    r"\bgenerated (?:by|with)\b|\bmachine[- ]generated\b"
    r"|\b(?:produced|written|drafted|authored|composed|prepared|compiled|created|built) "
    r"(?:entirely |partly |largely |in part )?(?:by|with|using) (?:an? |the )?"
    r"(?:AI|model|LLM|assistant|chatbot|agent|tool|software|program|script|automation|"
    r"machine|algorithm)"
    r"|\bAI[- ](?:assisted|generated|written|drafted|produced)\b"
    r"|\bwith AI (?:assistance|help|support)\b"
    r"|\b(?:assistant|chatbot|agent|model|tool|software|program|script|automation|machine|"
    r"algorithm|generator|pipeline) (?:\w+ )?"
    r"(?:wrote|drafted|authored|composed|generated|produced|prepared|compiled|created) "
    r"(?:this|the) (?:report|page|documents?|text|prose|summary|section|paragraph|"
    r"sentence|narrative|write-up)\b",
    re.I)
_NAMED_TOOL_RE = re.compile(
    r"codex|claude|chatgpt|\bgpt\b|gpt-|\bfable\b|cowork|\bastra\b|anthropic|openai|"
    r"gemini|copilot|\bllama\b|mistral|deepmind|\bLLMs?\b|language models?|chatbot|"
    r"artificial intelligence|\bAI\b", re.I)
_CLAIM_SHAPES = (("review claim outside the provenance slot", _REVIEW_CLAIM_RE),
                 ("production claim outside the provenance slot", _PRODUCTION_CLAIM_RE),
                 ("named tool, vendor or model", _NAMED_TOOL_RE))
_CLAIM_NOT_TEXT_RE = re.compile(r"<script\b.*?</script>|<style\b.*?</style>|<!--.*?-->", re.S)
_CLAIM_SENTENCE_RE = re.compile(r"(?<=[.!?])\s+")


def _claim_text(markup):
    """The words a reader sees in `markup`: comments, scripts, styles, tags
    and {{TOKEN}} references removed, entities decoded, whitespace collapsed."""
    from html import unescape
    text = _CLAIM_NOT_TEXT_RE.sub(" ", markup)
    text = _TOKEN_REF_RE.sub(" ", re.sub(r"<[^>]+>", " ", text))
    return re.sub(r"\s+", " ", unescape(text)).strip()


def find_provenance_claims(text):
    """[(kind, sentence)] for every sentence of `text` (plain words, see
    _claim_text) that makes a review claim, makes a production claim or names
    a tool, vendor or model. Empty means the text makes none."""
    found = []
    for sentence in _CLAIM_SENTENCE_RE.split(text):
        for kind, pattern in _CLAIM_SHAPES:
            if pattern.search(sentence):
                found.append((kind, sentence.strip()))
    return found


def provenance_claim_failures(page):
    """The whole-page check, as (id, kind, reason) failures: the controlled
    slot must stand on the page exactly once, and nothing outside it may make
    a production or review claim or name a tool. Run on the finished page, so
    it sees every prose fragment, token value, data row and human answer."""
    body = page[page.index("<body"):] if "<body" in page else page
    text, slot = _claim_text(body), _claim_text(PROVENANCE_SENTENCE_REPLACEMENT)
    if text.count(slot) != 1:
        return [("index.generated.html", "provenance-claim",
                 "the controlled provenance sentence stands on the page "
                 f"{text.count(slot)} times; it must stand exactly once, so the page makes "
                 "its production statement there and nowhere else")]
    outside = text.replace(slot, " ", 1)
    return [("index.generated.html", "provenance-claim",
             f"{kind}: {sentence!r}. A generated page states how it was produced in one "
             "controlled sentence, which says that no review of the run has been performed; "
             "no other sentence may claim a review, say what produced the work or name a "
             "tool. Remove the sentence from the fragment, token value or answer it came "
             "from (a cached fragment lives under private/report_cache/)")
            for kind, sentence in find_provenance_claims(outside)]


# ---------------------------------------------------------------------------
# Per-block scope, request assembly, caching.
# ---------------------------------------------------------------------------
def _is_household_sourced(name):
    """Which egress label build_preflight_items puts on one scoped value.
    Only ever asked about a name build_scope_values already kept, so a token
    excluded there (a gap, or an attribute-only one) is never labelled at
    all rather than being labelled and then withheld -- the question "is this
    household-sourced" stays a fact about the token, and whether it travels
    stays one decision, made upstream."""
    # The provenance statement is household-sourced in report_tokens.py, but
    # this module overrides it before anything leaves it. Labelling it
    # household_token would send the egress guard to re-resolve it against
    # household.yaml and refuse the override as a tampered value -- checking
    # the wrong claim. Its in-run value is this run's own fixed sentence, so
    # it travels as caller-asserted literal text, which is what it is.
    if name in PROVENANCE_OVERRIDDEN:
        return False
    spec = rt.TOKENS.get(name, {})
    if spec.get("kind") == "household_yaml":
        return True
    return any("household.yaml" in s for s in spec.get("sources", []) or [])


def build_scope_values(html, block, resolved, gap_names):
    """{token_name: rendered_value} for a block's scope, EXCLUDING two kinds
    of token: a gap (no real value exists to hand over), and one declared
    report_tokens.is_attribute_only (a value that is markup rather than
    language -- a CSS class, an id -- which report_blocks.scope_tokens_for_block
    picks up like any other token live in the section, because it reads the
    section's token inventory and nothing about where in the markup each one
    lands).

    THIS IS THE ONE CHOKE POINT, which is why the exclusion is here and not
    in scope_tokens_for_block. Everything downstream that decides what an
    LLM sees, keeps, or may cite is fed from this one dict: build_user_prompt
    lists it under "Values you may cite", build_preflight_items labels each
    entry for the egress gate, cache_key hashes it, and both
    find_fragment_violations calls take `scope_values.keys()` as the set of
    token names a returned fragment is allowed to name. Drop a token here
    and it is out of all five at once; drop it in report_blocks and every
    other reader of that function inherits a decision about prose it has no
    stake in.

    See report_tokens.is_attribute_only for what the flag promises and the
    test that holds it to the template."""
    names = rb.scope_tokens_for_block(html, block)
    return {n: resolved[n] for n in sorted(names)
           if n in rt.TOKENS and n not in gap_names and n in resolved
           and not rt.is_attribute_only(n)}


def build_preflight_items(block, scope_values):
    items = [("todo_text", block.text), ("claude_excerpt", SYSTEM_PROMPT)]
    for name, value in scope_values.items():
        if _is_household_sourced(name):
            items.append(("household_token", (name, value)))
        else:
            items.append(("claude_excerpt", f"{name} = {value}"))
    return items


def build_user_prompt(block, scope_values, correction=None):
    lines = [f"Section: {block.section}",
            f"Original instruction for this ONE slot:\n{block.text}", "",
            "Values you may cite by writing their {{TOKEN}} name (never the "
            "number itself):"]
    for name, value in sorted(scope_values.items()):
        lines.append(f"  {name} = {value}")
    lines.append("")
    lines.append("Write ONLY the replacement HTML fragment for this slot.")
    if correction:
        lines.append("")
        lines.append(f"CORRECTION NEEDED: {correction}")
    return "\n".join(lines)


def cache_key(block_id, scope_values, block_text, provider, model, humanize=False):
    h = hashlib.sha256()
    for part in (PROMPT_VERSION, block_id, block_text, provider, model,
                "humanize" if humanize else "plain"):
        h.update(part.encode("utf-8"))
        h.update(b"\x00")
    for name in sorted(scope_values):
        h.update(f"{name}={scope_values[name]}".encode("utf-8"))
        h.update(b"\x00")
    return h.hexdigest()


def cache_path(cache_dir, block_id, key):
    safe_id = block_id.replace("#", "_")
    return pathlib.Path(cache_dir) / f"{safe_id}-{key[:20]}.json"


def load_cache(cache_dir, block_id, key):
    p = cache_path(cache_dir, block_id, key)
    if p.is_file():
        return json.loads(p.read_text())["fragment"]
    return None


def load_and_validate_cache(cache_dir, block_id, key, allowed_tokens):
    """load_cache(), but REVALIDATED against today's rules before being
    trusted (review, finding 2): a cache entry written before the
    HTML-structure validator, the word-number patterns, or the per-block
    scope restriction existed -- or one corrupted on disk -- must never be
    spliced into the document just because its hash key still happens to
    match. Runs the exact same checks a fresh fragment has to pass
    (find_fragment_violations against THIS block's own current scope, plus
    prose_lint.lint); a fragment that fails either is treated as a cache
    MISS (returns None) rather than a crash -- the caller regenerates it
    fresh, exactly like a cold cache, so a stale entry costs one extra call
    rather than corrupting the output or aborting the run."""
    fragment = load_cache(cache_dir, block_id, key)
    if fragment is None:
        return None
    problems = (find_fragment_violations(fragment, allowed_tokens=allowed_tokens)
               + prose_lint.lint(fragment))
    if problems:
        return None
    return fragment


def save_cache(cache_dir, block_id, key, fragment):
    d = pathlib.Path(cache_dir)
    d.mkdir(parents=True, exist_ok=True)
    p = cache_path(cache_dir, block_id, key)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps({"block_id": block_id, "fragment": fragment}))
    tmp.replace(p)


# ---------------------------------------------------------------------------
# The LLM call, with bounded backoff on 429/5xx and the numeral-guard retry.
# ---------------------------------------------------------------------------
def call_with_backoff(llm_call, provider, model, system, user, env,
                      max_attempts=4, base_delay=1.0, sleep=time.sleep):
    delay = base_delay
    last_err = None
    for attempt in range(max_attempts):
        try:
            return llm_call(provider, model, system, user, MAX_TOKENS, env=env)
        except lp.ProviderError as e:
            retryable = e.status == 429 or (e.status is not None and e.status >= 500)
            if not retryable or attempt == max_attempts - 1:
                raise
            last_err = e
            sleep(delay)
            delay *= 2
    raise last_err  # pragma: no cover - unreachable, loop always returns or raises


def preflighted_call(llm_call, provider, model, system, user, env, items):
    """THE single chokepoint for every real call that sends a REQUEST BODY --
    i.e. every prose-generation attempt (first try and corrective retry) and
    every --humanize rewrite: always runs llm_providers.preflight() against
    the EXACT body about to be sent, then (only if that succeeds) makes the
    call via call_with_backoff(). No other function building a request body
    may call llm_call or call_with_backoff -- test_generate_report.py's AST
    guard (case_preflighted_call_is_the_only_real_call_site) enforces this
    the same way llm_providers.py's own _post_json chokepoint is enforced,
    after an adversarial review found the corrective-retry and --humanize
    call sites bypassing preflight() entirely.

    NOT covered, intentionally: --list-models (main()'s own branch calls
    llm_providers.list_models() directly). That is a bodyless GET against a
    vendor's model-list endpoint -- there is no request body for preflight()
    to scan or allowlist-check, so routing it through this chokepoint would
    be a no-op wrapper, not a safety property. This function's guarantee is
    "every real call that sends a body is preflighted," not "every network
    call this module ever makes.\""""
    body_text = json.dumps({"system": system, "user": user})
    lp.preflight(items, body_text, dry_run=False)
    return call_with_backoff(llm_call, provider, model, system, user, env)


HUMANIZE_INSTRUCTION = (
    "Rewrite the fragment below to remove signs of AI-generated writing (Wikipedia's "
    "'Signs of AI writing' checklist): no inflated symbolism, no promotional language, "
    "no rule-of-three padding, no negative parallelisms ('not just X, but Y'), no filler "
    "transitions, no em-dash overuse. Keep every {{TOKEN}} reference and every §N "
    "reference EXACTLY as written -- do not add, remove, or rename any of them, and do "
    "not introduce any new digit. Preserve the meaning. Output ONLY the rewritten "
    "fragment, nothing else.")


def humanize_fragment(block, scope_values, fragment, provider, model, env, llm_call):
    """The optional --humanize second pass. NEVER fails the run: a rejected or
    errored rewrite falls back to the original, already-accepted fragment,
    per the issue's own design ('a second model call does not [fail closed],
    so it cannot be the gate') -- prose_lint.py and the numeral guard are the
    gate, and this function still runs both against the rewrite before ever
    using it. Egress: this is a REAL call, so it goes through
    preflighted_call() like any other -- the instruction text is a fixed
    claude_excerpt, the fragment being rewritten (this run's own already-
    accepted, already-scanned output) is sent as todo_text, and the same
    scope_values that justified the fragment travel with it so preflight can
    re-verify any household_token still present."""
    user = f"{HUMANIZE_INSTRUCTION}\n\nFragment:\n{fragment}"
    items = build_preflight_items(block, scope_values) + [
        ("claude_excerpt", HUMANIZE_INSTRUCTION), ("todo_text", fragment)]
    try:
        resp = preflighted_call(llm_call, provider, model, SYSTEM_PROMPT, user, env, items)
    except (lp.ProviderError, lp.EgressRefused):
        return fragment
    normal = NORMAL_FINISH.get(provider, {resp.get("finish_reason")})
    if resp["finish_reason"] not in normal:
        return fragment
    problems = (find_fragment_violations(resp["text"], allowed_tokens=scope_values.keys())
               + prose_lint.lint(resp["text"]))
    if problems:
        return fragment
    return resp["text"]


def generate_prose_fragment(block, scope_values, provider, model, env, llm_call):
    """Returns the checked fragment, or raises BlockFailure. Never returns a
    fragment that failed the numeral guard or ended on an abnormal finish
    reason -- the one retry either fixes it or the block hard-fails. BOTH
    attempts are real calls and go through preflighted_call(); the retry's
    correction text (which can embed excerpts of the model's own rejected
    prior output, via `problems`) is sent as its own todo_text item so it is
    gitleaks-scanned and allowlist-checked exactly like the first attempt's
    body, never assumed safe because it is "just a correction"."""
    system = SYSTEM_PROMPT
    user = build_user_prompt(block, scope_values)
    items = build_preflight_items(block, scope_values)
    resp = preflighted_call(llm_call, provider, model, system, user, env, items)
    problems = (find_fragment_violations(resp["text"], allowed_tokens=scope_values.keys())
               + prose_lint.lint(resp["text"]))
    normal = NORMAL_FINISH.get(provider, {resp.get("finish_reason")})
    if resp["finish_reason"] not in normal:
        problems.append(f"abnormal finish_reason {resp['finish_reason']!r} (expected one of "
                        f"{sorted(normal)})")
    if problems:
        correction = ("your previous answer used a bare number or a spelled-out number/"
                     "fraction/vague quantifier outside a {{TOKEN}} reference, an unknown "
                     "or out-of-scope token, disallowed HTML markup, a banned prose "
                     f"construction, or was truncated: {problems}. Rewrite using ONLY "
                     "{{TOKEN}} syntax for any quantity, only the allowed HTML tags, and "
                     "avoid the flagged construction(s).")
        user2 = build_user_prompt(block, scope_values, correction=correction)
        items2 = build_preflight_items(block, scope_values) + [("todo_text", correction)]
        resp2 = preflighted_call(llm_call, provider, model, system, user2, env, items2)
        problems2 = (find_fragment_violations(resp2["text"], allowed_tokens=scope_values.keys())
                    + prose_lint.lint(resp2["text"]))
        if resp2["finish_reason"] not in normal:
            problems2.append(f"abnormal finish_reason {resp2['finish_reason']!r} on retry")
        if problems2:
            raise BlockFailure(block.id, f"numeral guard / prose lint / finish-reason failed "
                               f"twice: first={problems}, retry={problems2}")
        return resp2["text"]
    return resp["text"]


# ---------------------------------------------------------------------------
# Rendering: splice every block's fragment, then one global token pass.
# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# The provenance slot. report-template.html carries one fixed slot,
# "How this report was produced: {{PROVENANCE_STATEMENT}}". For a generated
# page the whole slot is replaced HERE, by literal find-and-replace before the
# token pass runs, with this module's own statement. Two reasons it is not
# left to token substitution: the statement carries markup (token values are
# HTML-escaped), and no placeholder then survives for a sneaked-in answer to
# fill. The slot is matched verbatim first, so a template edit that moves or
# rewords it fails closed here instead of publishing whatever the template
# now says -- the same technique fill_chart_data() uses for const D.
# ---------------------------------------------------------------------------
PROVENANCE_SENTENCE_LITERAL = (
    "<b>How this report was produced:</b> {{PROVENANCE_STATEMENT}}")
PROVENANCE_SENTENCE_REPLACEMENT = (
    "<b>How this report was produced:</b> " + GENERATED_PROVENANCE_STATEMENT)


def rewrite_provenance_sentence(html):
    """Replace report-template.html's REPORT-REQUIREMENTS.md section 11 provenance
    slot with the statement of a generated report -- see the module
    comment above PROVENANCE_SENTENCE_LITERAL. Fails closed (SystemExit,
    naming the problem) if the slot is not found verbatim, rather than
    leaving a household's review answers to describe this run or guessing
    at a replacement in the wrong spot."""
    if PROVENANCE_SENTENCE_LITERAL not in html:
        raise SystemExit(
            "generate_report: the REPORT-REQUIREMENTS.md section 11 provenance sentence was not found "
            "verbatim in the template (report-template.html's wording changed?) -- refusing "
            "to guess at a replacement that might leave a false review claim in the output")
    return html.replace(PROVENANCE_SENTENCE_LITERAL, PROVENANCE_SENTENCE_REPLACEMENT, 1)


RHYTHM_GATE_NAME = "analysis/prose_rhythm.py --strict"


def rhythm_failures(page_text):
    """The whole-page prose-rhythm gate (issue #263), as (id, kind, reason) failures.

    Runs prose_rhythm.check() over every tier `prose_rhythm.py --strict`
    measures (basic, advanced, all), so the page this module publishes meets
    the gate the committed index.html is held to. One failure per tier that
    breaks a limit; its reason is the gate's own report for that tier, the
    violations and then the offender sites. The `L<line>` numbers in those
    sites index the staged page, which is discarded with the refusal, so what
    the operator can search for is each site's 60-character snippet, in the
    template's fixed text, a token value or a cached fragment under
    private/report_cache/. A page whose advanced-tier boundary is not exactly one element
    cannot be measured per tier at all; that is reported once as a failure of
    the same kind, because a gate that could not run has not been passed.

    Empty list means the page is clean and may be promoted.
    """
    failures = []
    boundary_errors = set()
    for tier in prose_rhythm.TIERS:
        try:
            m = prose_rhythm.measure(page_text, tier)
        except prose_rhythm.TierBoundaryError as e:
            boundary_errors.add(str(e))
            continue
        found = prose_rhythm.check(page_text, tier)
        if not found:
            continue
        reason = f"{RHYTHM_GATE_NAME} refuses the page: " + "; ".join(found)
        for metric, sites in prose_rhythm.offenders(m).items():
            reason += f"\n      {metric}:" + "".join(f"\n        {site}" for site in sites)
        failures.append((f"index.generated.html ({tier} tier)", "prose-rhythm", reason))
    for message in sorted(boundary_errors):
        failures.append(("index.generated.html", "prose-rhythm",
                         f"{RHYTHM_GATE_NAME} could not measure the page: {message}"))
    return failures


def render(html, fragments, resolved):
    """fragments: {block_id: html_fragment}. Splices every classified block's
    fragment into its exact comment span (blocks missing from `fragments`
    are left as their original comment -- callers must have already
    refused to proceed in that case), rewrites the fixed provenance sentence
    to an honest one (rewrite_provenance_sentence), then substitutes every
    remaining {{TOKEN}}. Returns (rendered_html, missing_tokens)."""
    blocks = rb.parse_todo_blocks(html)
    out = []
    last = 0
    for b in blocks:
        out.append(html[last:b.start])
        out.append(fragments.get(b.id, b.full_comment))
        last = b.end
    out.append(html[last:])
    spliced = fill_chart_data("".join(out))
    spliced = rewrite_provenance_sentence(spliced)

    # The top-of-file authoring-instructions comment (report_blocks.py's own
    # "not a fill-in site" exclusion) is internal guidance for whoever fills
    # the template, not report content -- and it contains the two literal
    # example placeholders {{TOKEN}} / {{DOUBLE_BRACE_TOKENS}}
    # (report_tokens.GENERIC_META_TOKENS) that are never meant to resolve.
    # It is dropped from the published output entirely, the same way it is
    # excluded from report_blocks.parse_todo_blocks's actionable block scan.
    first_comment = re.search(r"<!--.*?-->", spliced, re.S)
    if first_comment:
        spliced = spliced[:first_comment.start()] + spliced[first_comment.end():]

    missing_tokens = []

    def _sub(m):
        name = m.group(1)
        if name in resolved:
            # HTML-escaped (adversarial review finding 4): a resolved token
            # value is substituted directly into the document with no prior
            # sanitization otherwise, so a value containing <, >, &, ', or "
            # would corrupt the markup of a page meant to be published on
            # GitHub Pages. Verified no currently-declared report_tokens.TOKENS
            # value intentionally carries raw HTML (none does today -- they
            # are all short formatted numbers/dates/names). A handful of
            # {{TOKEN}} references sit inside single-quoted JS STRING
            # literals rather than HTML text (the five chart-title tokens,
            # the periods-chart labels, a couple of dataset labels) -- for
            # those, escaping is still the safer default: an unescaped quote
            # or ampersand in a future token value would corrupt the JS
            # syntax outright (prematurely closing the string), whereas an
            # escaped one only shows as a literal entity, which is a display
            # quirk, not a syntax break. `fill_chart_data()` runs BEFORE this
            # substitution and writes its own `const D` array values via
            # `json.dumps` from raw artifact data (never through `resolved`
            # or this `_sub` pass), so the two never double-process the same
            # value -- proven by case_generated_chart_arrays_match_their_
            # committed_artifacts in test_generate_report.py, which is
            # unaffected by this change.
            return _html_escape(resolved[name], quote=True)
        missing_tokens.append(name)
        return m.group(0)

    rendered = _TOKEN_REF_RE.sub(_sub, spliced)
    return rendered, missing_tokens


# ---------------------------------------------------------------------------
# The orchestrator entry point. A plain function (not just a CLI) so tests
# can call it directly with fakes for llm_call / cache_dir / dest_dir /
# manifest_path, without touching the real private/ tree or network.
# ---------------------------------------------------------------------------
def run(*, provider=None, model=None, only=None, resume=False, dry_run=False,
        humanize=False, human_answers=None, env=None, cache_dir=None,
        dest_dir=None, manifest_path=None, llm_call=None, html=None):
    del resume   # accepted for CLI compatibility; caching is unconditional regardless
    human_answers = dict(human_answers or {})
    cache_dir = pathlib.Path(cache_dir) if cache_dir is not None else DEFAULT_CACHE_DIR
    dest_dir = pathlib.Path(dest_dir) if dest_dir is not None else ROOT
    manifest_path = pathlib.Path(manifest_path) if manifest_path is not None \
        else DEFAULT_MANIFEST_PATH
    llm_call = llm_call or lp.call

    if not dry_run:
        if not model or model == lp.DEFAULT_MODEL_SENTINEL:
            raise SystemExit("generate_report: --model is required (and must not be the "
                             f"{lp.DEFAULT_MODEL_SENTINEL!r} sentinel) for a real run -- "
                             "run --list-models to pick a current id from the vendor, or "
                             "pass --dry-run to only write request bodies")
        if not provider:
            raise SystemExit("generate_report: --provider is required for a real run")
        if only:
            # review (also filed as issue #66): a --only run leaves
            # every OTHER block's raw <!-- TODO --> comment untouched in the
            # template, and render() splices fragments.get(b.id, b.full_
            # comment) for every block in the FULL document -- an out-of-
            # scope block's literal comment lands in the output. Today that
            # is always caught anyway, but only because two KNOWN_GAPS
            # tokens happen to sit in two different sections and no single
            # --only value spans both, which is an accident of the current
            # template, not a designed guarantee. --only is for previewing
            # or debugging ONE section's prompts and cache behavior; it must
            # never be combined with a real (non-dry-run) write, so this
            # fails closed rather than depending on that accident holding.
            raise SystemExit(
                f"generate_report: --only {only!r} may only be combined with --dry-run -- "
                "a section-scoped run leaves every OTHER section's TODO blocks unfilled, "
                "and a real run must never publish a file with unrendered TODO comments "
                "left in it (see issue #66). Drop --only for a real run, or add --dry-run "
                "to preview just this section's request bodies.")
    provider = provider or "anthropic"
    model = model or "(dry-run, no model configured)"

    text = rt.TEMPLATE.read_text(encoding="utf-8") if html is None else html
    blocks = rb.validate_classification(text)
    if only:
        blocks = [b for b in blocks if b.section == only]

    resolved, gap_names, resolve_failures = resolve_tokens_with_gaps()
    resolved = apply_provenance_overrides(resolved, provider, model)

    failures = []      # list of (id, kind, reason)
    fragments = {}

    # A token that failed to resolve for a REAL reason (not a documented
    # KNOWN_GAPS entry) blocks the run exactly like a failed block -- it is
    # reported by name up front, before any LLM call is made, since it may
    # be the root cause of several blocks' content being wrong or missing.
    for name, message in resolve_failures:
        failures.append((name, "token-resolution-failed", message))

    for b in blocks:
        cls = rb.CLASSIFICATION[b.id]
        try:
            if cls == "data":
                fragments[b.id] = rb.DATA_BUILDERS[b.id]()
            elif cls == "human":
                if b.id in human_answers:
                    answer = human_answers[b.id]
                    # review (pass 2), finding 2: a human-supplied
                    # answer is expected and allowed to state real,
                    # researched figures (unlike LLM prose, which is
                    # distrusted specifically for INVENTING numbers) -- so it
                    # is never run through the numeral guard or the
                    # word-number guard. But it is still spliced verbatim
                    # into a document meant to be published, so it MUST
                    # still pass the same mechanical HTML-structure gate an
                    # LLM fragment does: a typo'd, copy-pasted, or genuinely
                    # untrusted --human-answers file could otherwise inject
                    # <script>, an event-handler attribute, an external
                    # link, or unbalanced markup with nothing to catch it.
                    structure_problems = find_html_structure_violations(answer)
                    if structure_problems:
                        failures.append((b.id, "human-answer-invalid-html",
                                        "; ".join(structure_problems)))
                    else:
                        fragments[b.id] = answer
                else:
                    failures.append((b.id, "human", rb.HUMAN_REASONS[b.id]))
            else:  # prose
                scope_values = build_scope_values(text, b, resolved, gap_names)
                key = cache_key(b.id, scope_values, b.text, provider, model)
                cached = load_and_validate_cache(cache_dir, b.id, key, scope_values.keys())
                if cached is None:
                    if dry_run:
                        # dry-run previews the FIRST attempt's body only (there is
                        # no retry to simulate without a real response to react
                        # to); still goes through the same preflight() gate.
                        items = build_preflight_items(b, scope_values)
                        user = build_user_prompt(b, scope_values)
                        body_text = json.dumps({"system": SYSTEM_PROMPT, "user": user})
                        lp.preflight(items, body_text, dry_run=True)
                        continue
                    fragment = generate_prose_fragment(b, scope_values, provider, model,
                                                       env, llm_call)
                    save_cache(cache_dir, b.id, key, fragment)
                else:
                    fragment = cached
                if humanize and not dry_run:
                    hkey = cache_key(b.id, scope_values, b.text, provider, model,
                                    humanize=True)
                    hcached = load_and_validate_cache(cache_dir, b.id, hkey, scope_values.keys())
                    if hcached is None:
                        fragment = humanize_fragment(b, scope_values, fragment, provider,
                                                     model, env, llm_call)
                        save_cache(cache_dir, b.id, hkey, fragment)
                    else:
                        fragment = hcached
                fragments[b.id] = fragment
        except BlockFailure as e:
            failures.append((b.id, "prose-failed", str(e)))
        except lp.EgressRefused as e:
            failures.append((b.id, "egress-refused", str(e)))
        except lp.ProviderError as e:
            failures.append((b.id, "provider-error", str(e)))

    for name in sorted(gap_names & rb.LIVE_GAP_TOKENS):
        override_key = f"TOKEN:{name}"
        if override_key in human_answers:
            # THROUGH THE CONTRACT, never straight into `resolved`. A human answer
            # lands in fixed markup that already carries half the sentence -- section
            # 3's cell reads `{{FIGURE}} - "Your Best Plan" {{VERDICT}}` -- so an empty
            # or shapeless answer does not render as "unanswered", it renders as the
            # surrounding words asserting themselves. That is the assertion issue #196
            # removed, restored by a blank line in an answers file. Block answers have
            # been validated all along (find_html_structure_violations); token answers
            # were spliced unasked.
            try:
                resolved[name] = rt.validate_gap_answer(name, human_answers[override_key])
            except SystemExit as e:
                failures.append((name, "gap-token", str(e)))
        else:
            failures.append((name, "gap-token", rt.TOKENS[name].get("reason", "")))

    manifest = {
        "generated_at": dt.datetime.now().isoformat(timespec="seconds"),
        "provider": provider, "model": model, "dry_run": dry_run, "only": only,
        "blocks_total": len(blocks),
        "failures": [{"id": i, "kind": k, "reason": r} for i, k, r in failures],
    }
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(manifest, indent=2))

    if dry_run:
        return {"wrote": False, "dry_run": True, "failures": failures}

    if failures:
        return {"wrote": False, "dry_run": False, "failures": failures}

    rendered, missing_tokens = render(text, fragments, resolved)
    if missing_tokens:
        failures = [(t, "unresolved-token", "no resolved value and not in fragments")
                   for t in sorted(set(missing_tokens))]
        manifest["failures"] = [{"id": i, "kind": k, "reason": r} for i, k, r in failures]
        manifest_path.write_text(json.dumps(manifest, indent=2))
        return {"wrote": False, "dry_run": False, "failures": failures}

    with tempfile.TemporaryDirectory() as td:
        staged = pathlib.Path(td) / "index.generated.html"
        staged.write_text(rendered, encoding="utf-8")
        # Issue #251: the Version row's build is a fingerprint of the finished
        # page, so it is applied to the staged file (before promotion, so the
        # promoted page is stamped in the same crash-consistent step) and never
        # to a token value. A template with no Version row is refused here.
        srv.stamp(staged)
        # Issue #263: the whole-page rhythm gate runs on the exact bytes that
        # would be promoted (rendered and stamped), after the stamp because
        # that is what `prose_rhythm.py --strict index.html` measures on the
        # committed page. A refusal here promotes nothing: the staged file
        # is discarded with the temp directory, and dest_dir is untouched.
        # UTF-8 explicitly: prose_rhythm.main reads the committed page as UTF-8,
        # and under a non-UTF-8 locale the default codec would read every em
        # dash as something the gate does not count.
        # Issue #321, review 4 finding 13: production and review claims stand
        # in the controlled slot only. Checked on the same staged bytes, so a
        # token value, a data row or a human answer is held to it as well as
        # every prose fragment.
        failures = (provenance_claim_failures(staged.read_text(encoding="utf-8"))
                    + rhythm_failures(staged.read_text(encoding="utf-8")))
        if failures:
            manifest["failures"] = [{"id": i, "kind": k, "reason": r} for i, k, r in failures]
            manifest_path.write_text(json.dumps(manifest, indent=2))
            return {"wrote": False, "dry_run": False, "failures": failures}
        publish.promote_set({"index.generated.html": str(staged)}, str(dest_dir))

    return {"wrote": True, "dry_run": False, "failures": []}


def _load_human_answers(path):
    if path is None:
        return {}
    return json.loads(pathlib.Path(path).read_text())


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--provider", choices=sorted(lp.PROVIDERS))
    p.add_argument("--model")
    p.add_argument("--only", help="process only this section id's blocks, e.g. s7 -- for "
                   "previewing/debugging one section's prompts only; must be combined "
                   "with --dry-run (see issue #66: a real run must never publish a file "
                   "with every OTHER section's TODO blocks left unrendered)")
    p.add_argument("--resume", action="store_true",
                   help="accepted for CLI compatibility; caching is unconditional "
                        "regardless of this flag (see module docstring)")
    p.add_argument("--dry-run", action="store_true",
                   help="write every LLM request body under private/, make zero real calls")
    p.add_argument("--humanize", action="store_true",
                   help="optional second de-AI-writing rewrite pass per prose block; the "
                        "rewrite still has to clear prose_lint.py and the numeral guard, "
                        "and a rejected or errored rewrite silently falls back to the "
                        "already-accepted original rather than failing the run")
    p.add_argument("--human-answers", help="path to a JSON file of "
                   "{block_id_or_'TOKEN:NAME': literal_answer_text} the OPERATOR has "
                   "already researched and typed -- never invented by this script")
    p.add_argument("--list-models", action="store_true")
    args = p.parse_args(argv)

    if args.list_models:
        if not args.provider:
            raise SystemExit("generate_report: --list-models needs --provider")
        for m in lp.list_models(args.provider):
            print(m)
        return 0

    result = run(provider=args.provider, model=args.model, only=args.only,
                resume=args.resume, dry_run=args.dry_run, humanize=args.humanize,
                human_answers=_load_human_answers(args.human_answers))

    if result["dry_run"]:
        print(f"dry run complete; request bodies (if any) under "
              f"{DEFAULT_CACHE_DIR.parent / 'llm_dry_run'}/")
        if result["failures"]:
            print(f"{len(result['failures'])} block(s) could not even be staged for dry-run:")
            for i, k, r in result["failures"]:
                print(f"  {i} ({k}): {r}")
        return 0

    if not result["wrote"]:
        print(f"{len(result['failures'])} failure(s) -- unresolved block(s)/token(s), or "
              "the whole-page prose-rhythm gate -- index.generated.html was NOT written:")
        for i, k, r in result["failures"]:
            print(f"  {i} ({k}): {r}")
        return 1

    print(f"wrote {DEFAULT_MANIFEST_PATH.parent.parent / 'index.generated.html'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
