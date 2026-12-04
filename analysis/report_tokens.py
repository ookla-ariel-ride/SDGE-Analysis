#!/usr/bin/env python3
"""The mechanical half of report generation (issue #39, part 1): resolve every
{{TOKEN}} in report-template.html to a real value, with no model involved.

WHAT THIS DOES
  1. Parses report-template.html itself (never a hand-transcribed list) to find
     every token, split into LIVE (outside any <!-- --> comment) and
     COMMENT-ONLY (appears only inside a <!-- TODO ... --> block, as a worked
     example of a value a later LLM prose pass may reference). Two comment-only
     strings are generic instructional text, not real tokens, and are excluded:
     TOKEN and DOUBLE_BRACE_TOKENS.
  2. Declares TOKENS: a committed, explicit map of token name -> source record
     (which of data_json / data_csv / rates_module / household_yaml /
     cited_constant / derived, the exact path/key/column, and a format spec).
  3. Resolves the whole map against the real committed archive: data/*.json,
     data/*.csv, analysis/rates.py, and private/household.yaml (public-ok
     fields only, enforced at every resolution -- see _hh_value below).

FAIL-CLOSED, WITH ONE NAMED EXCEPTION CLASS
  Every token that CAN be sourced from something committed in this repo IS
  sourced, and resolve_token() raises SystemExit naming the token and what was
  tried if its source ever goes missing. A small number of live template
  tokens have NO committed source anywhere in this repo today (not in data/,
  not in household.yaml, not in analysis/*.py, not in TECHNICAL.md) -- these
  are listed in KNOWN_GAPS with the reason, kept deliberately small, and their
  TOKENS entries have kind="gap": calling resolve_token on one of them raises
  SystemExit naming the gap and the reason, which IS the fail-closed behavior
  (it never silently returns an empty or invented string). resolve_all(...)
  defaults to raising if the gap set ever changes shape unexpectedly, and
  omits them from its returned map unless include_gaps=True is passed.

PRIVACY
  Every household_yaml-sourced token is checked against
  analysis/privacy_tiers.py's cheatsheet-derived tier map at RESOLUTION TIME,
  not just at authoring time: a path with no tier at all, or a tier other than
  public-ok, raises SystemExit rather than returning the value. This is the
  runtime assertion CLAUDE.md section 4 requires -- it protects a future
  token addition from silently reaching a private-only or secret field.

Run standalone to print every resolved token:
  ./.venv/bin/python analysis/report_tokens.py
"""
import csv
import datetime as dt
import json
import pathlib
import re
import sys


def _repo_root():
    """Locate the repo root: the nearest ancestor directory containing BOTH an
    analysis/ and a data/ subdirectory. Walk up from the CWD first (so the
    documented private/verify copy-and-run sandbox works unchanged), then from
    this file's own location (running in place from analysis/)."""
    for start in (pathlib.Path.cwd(), pathlib.Path(__file__).resolve().parent):
        p = start
        while True:
            if (p / "analysis").is_dir() and (p / "data").is_dir():
                return p
            if p.parent == p:  # pragma: no cover - reachable only outside a checkout
                break
            p = p.parent
    raise SystemExit(  # pragma: no cover - the module's own path always resolves in-repo
        "repo root not found: no ancestor of the CWD or of this "
        "script contains both analysis/ and data/")


ROOT = _repo_root()
DATA = ROOT / "data"
TEMPLATE = ROOT / "report-template.html"
sys.path.insert(0, str(ROOT / "analysis"))
import household as hh          # noqa: E402
import privacy_tiers as pt      # noqa: E402
import rates as R               # noqa: E402
# Constants only (its two committed correlation bounds), never its generator
# entry points -- see MIN_AGREEMENT_CORRELATION below. Importing beats
# copying the numbers here, which would silently drift from the gate they
# are supposed to mirror.
import threeway_production_validation as tpv   # noqa: E402
# Constants only, same reason: tou_audit.ROUNDING_PER_BUCKET is the whole-kWh
# rounding bound S1_VERDICT's sentence quotes, and importing it beats copying
# the number here where it would drift from the artifact it describes.
import tou_audit as ta                          # noqa: E402


# ---------------------------------------------------------------------------
# 1. Parse the template for its own token inventory (never hand-transcribed).
# ---------------------------------------------------------------------------
_TOKEN_RE = re.compile(r"\{\{([A-Z0-9_]*)\}\}")
_COMMENT_RE = re.compile(r"<!--.*?-->", re.S)
GENERIC_META_TOKENS = {"TOKEN", "DOUBLE_BRACE_TOKENS"}


def template_tokens(html=None):
    """(live, comment_only) token-name sets from report-template.html.

    live = appears at least once OUTSIDE any <!-- --> span (static markup,
    table cells, JS chart config -- resolved and rendered directly).
    comment_only = appears ONLY inside <!-- --> spans (worked examples inside
    TODO blocks for a later prose-generation pass to reference), minus the two
    generic instructional strings TOKEN and DOUBLE_BRACE_TOKENS.
    """
    text = TEMPLATE.read_text() if html is None else html
    comment_spans = [m.span() for m in _COMMENT_RE.finditer(text)]

    def in_comment(pos):
        return any(s <= pos < e for s, e in comment_spans)

    live, comment_only = set(), set()
    for m in _TOKEN_RE.finditer(text):
        name = m.group(1)
        if not name:
            continue
        (comment_only if in_comment(m.start()) else live).add(name)
    comment_only -= live
    comment_only -= GENERIC_META_TOKENS
    return live, comment_only


# ---------------------------------------------------------------------------
# Cached loaders for the committed archive.
# ---------------------------------------------------------------------------
_json_cache = {}

# WHICH ARTIFACTS THE TOKEN CURRENTLY RESOLVING HAS ACTUALLY READ.
#
# Recorded at the loader, never declared. TOKENS' `sources` list is prose:
# nothing consumes it and nothing checks it, which is why the poison sweep in
# test_report_tokens.py discovers a token's artifacts by wrapping this loader
# instead of reading that list. A guard that trusted the declaration would be
# defeated by the same omission it exists to catch -- a new token that reads
# an artifact and forgets to name it.
#
# resolve_token() opens and closes the window (one clear per resolution), and
# _forbid_unearned_annual_unit() reads it. The set is recorded BEFORE the
# cache test on purpose: a second reader of an already-loaded artifact is
# still a reader of it.
_reads = set()


def _json(name):
    _reads.add(name)
    if name not in _json_cache:
        path = DATA / name
        if not path.is_file():
            raise SystemExit(f"report_tokens: missing committed data file data/{name}")
        _json_cache[name] = json.loads(path.read_text())
    return _json_cache[name]


_csv_cache = {}


def _csv_rows(name):
    if name not in _csv_cache:
        path = DATA / name
        if not path.is_file():
            raise SystemExit(f"report_tokens: missing committed data file data/{name}")
        with open(path, newline="") as f:
            _csv_cache[name] = list(csv.DictReader(f))
    return _csv_cache[name]


def _dig(obj, path):
    node = obj
    for key in path:
        try:
            node = node[key]
        except (KeyError, IndexError, TypeError):
            raise SystemExit(f"report_tokens: path {path!r} not found in the source "
                              f"data (stuck at {key!r})")
    return node


def _rates_src():
    return pathlib.Path(R.__file__).read_text()


# ---------------------------------------------------------------------------
# household.yaml access, gated on the public-ok tier at every call.
# ---------------------------------------------------------------------------
_TIERS_CACHE = None


def _hh_tiers():
    global _TIERS_CACHE
    if _TIERS_CACHE is None:
        _TIERS_CACHE = pt.path_tiers()
    return _TIERS_CACHE


def _hh_node():
    """The raw parsed private/household.yaml dict, via household.py's own
    fail-closed loader (so a missing file/key fails exactly the way every
    other analysis script's household access fails)."""
    hh.get("household.utility")  # forces the load / the standard fail-closed message
    return hh._load()


def _hh_value(path):
    """[values] at a cheatsheet-contract path (privacy_tiers.resolve's `[]`
    list notation), after asserting the path is tiered public-ok.

    This is the runtime privacy gate CLAUDE.md section 4 requires: a token
    whose spec ever names a path this cheatsheet has not tiered, or has tiered
    private-only/secret, fails closed here -- it is never silently read.
    """
    tiers = _hh_tiers()
    tier = tiers.get(path)
    if tier is None:
        raise SystemExit(
            f"report_tokens: refusing to read household.yaml path {path!r}: it is "
            "not a field DATA-SOURCES-CHEATSHEET.md tiers at all (privacy_tiers."
            "path_tiers() has no entry for it) -- an untiered household key must "
            "never be published")
    if tier != "public-ok":
        raise SystemExit(
            f"report_tokens: refusing to read household.yaml path {path!r}: its "
            f"cheatsheet tier is {tier!r}, not public-ok -- CLAUDE.md section 4 "
            "forbids putting a private-only or secret household answer into any "
            "committed artifact, and a rendered report token is one")
    values, found = pt.resolve(_hh_node(), path)
    if not found:
        raise SystemExit(f"report_tokens: household.yaml has no value at path {path!r} "
                          "(private/household.yaml is missing this key)")
    return values


def hh1(path):
    """The single scalar value at a household.yaml path (asserts exactly one)."""
    values = _hh_value(path)
    if len(values) != 1:
        raise SystemExit(f"report_tokens: household.yaml path {path!r} resolved to "
                          f"{len(values)} values, expected exactly 1")
    return values[0]


# ---------------------------------------------------------------------------
# Format specs. Numeric leaf tokens (data_json/data_csv/rates_module/
# household_yaml) go through one of these by name. "derived" and
# "cited_constant" tokens usually build their own final string and pass
# fmt=None (str() passthrough).
# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# TWO PRECONDITIONS EVERY FORMATTER BELOW ENFORCES ITSELF (issue #131, review
# round 5, part B).
#
# A formatter is the last code a figure passes through before a reader sees
# it, and it is the one place that cannot be reached by a route that skips the
# check. Four review rounds of adding a guard at whichever call site that
# round's reader happened to open left "$nan", "$inf", "-$nan", "$-0" and
# "$-1,234" all still reachable, each from a different token. So the two
# preconditions are stated once, here:
#
#   FINITE. Every formatter is a number-to-prose function and none of them has
#   a rendering for a non-number. `f"${nan:,.0f}"` does not fail -- it
#   cheerfully produces "$nan" -- so the check has to be explicit.
#
#   NON-NEGATIVE, for the CURRENCY formatters that carry no sign. _usd0 and
#   its relatives are the formatters a value uses when its sign is fixed by
#   CONSTRUCTION: a purchase price, a billed total, a published rate. Handed a
#   negative they print the minus INSIDE the sigil ("$-1,234"), which is the
#   defect this module has now corrected at seven exits over four rounds. A
#   figure whose sign the artifact decides belongs in _usd0_signed below --
#   which renders every non-negative value identically, so moving a token
#   across costs nothing -- and a structurally non-negative figure that
#   arrives negative is a broken artifact, which is a refusal.
#
# -0.0 is NOT negative for either purpose: it is zero, it prints "$0", and the
# `abs()` below is what stops `f"{-0.0:,.0f}"` rendering "-0".
# ---------------------------------------------------------------------------
def _unsigned_currency(fmt, v):
    """The shared precondition for the sign-free currency formatters."""
    if not _finite(v):
        raise SystemExit(f"report_tokens: {fmt} cannot render {v!r} -- it is not a "
                          "finite number")
    if v < 0:
        raise SystemExit(
            f"report_tokens: {fmt} refuses to render {v!r}, a NEGATIVE amount, because "
            "it would print the minus inside the dollar sigil. A figure whose sign the "
            "artifact decides belongs in usd0_signed; a figure that is non-negative by "
            "construction and arrived negative means the artifact behind it is wrong")
    return abs(v)


def _numeric(fmt, v):
    """The shared precondition for the sign-free NON-currency formatters. No
    sign test: a negative count, share or delta prints its own minus with
    nothing to sit inside, so only finiteness is at stake."""
    if not _finite(v):
        raise SystemExit(f"report_tokens: {fmt} cannot render {v!r} -- it is not a "
                          "finite number")
    return v


def _usd0(v):
    return f"${_unsigned_currency('usd0', v):,.0f}"


# WHAT "~" MEANS, STATED ONCE SO THE NEXT TOKEN ADDED FOLLOWS IT (issue #136).
#
# "~" signals that THIS FIGURE'S OWN DISPLAY ROUNDS IT TO A COARSER PRECISION
# THAN THE MODEL BEHIND IT CARRIES -- a real information loss at the point of
# formatting, not a comment on where the number came from. It is NEVER a
# marker for "this dollar figure is modeled": every dollar figure in this
# report is modeled, the evidence pill already says so, and a sigil that
# meant "modeled" would belong on all of them or none, not on some.
#
# Rounding a cents-precision artifact value to the nearest whole dollar --
# what plain usd0/usd0_signed does to every currency figure in this report,
# EV_FIX_SAVINGS_100, EV_FIX_SAVINGS_80 and S0_FREE_WIN_CARD_FIGURE included
# -- is NOT that coarser rounding. Whole-dollar is the report's baseline
# currency precision, applied uniformly; it carries no more information loss
# for one figure than for its neighbor, so it earns no hedge.
#
# TWO CASES ARE GENUINE, and both are coarser than that baseline -- they
# differ only in WHERE the coarser rounding happens:
#
#   1. IN THE TOKEN'S OWN CODE, rounding PAST the baseline on purpose.
#      FIRST_YEAR_VALUE and SOLAR_ANNUAL_VALUE both do this: each rounds an
#      exact-to-the-cent artifact value (value_usd; nosolar_bill_usd minus
#      model_baseline_current_rates) to the nearest HUNDRED, in Python,
#      before usd0_tilde ever sees it -- `round(x / 100) * 100`. That second
#      rounding is real information loss past what usd0 alone would have
#      lost, and "~" is what discloses it.
#   2. IN THE CONSTANT'S OWN PROVENANCE, before it ever reached this file.
#      BATTERY_COST and BATTERY_EXPANDED_COST format
#      package_results.json:packages.{MID,HIGH}.cost, which are
#      analysis/package_results.py's PW3_COST=14500 and
#      HIGH_COST=PW3_COST+EXPANSION_COST -- hardcoded, cited to research/
#      battery-research-notes.md's own pre-quote MARKET table ("Tesla
#      Powerwall 3 | ... | Est. installed: ~$13,000-16,500 (unit
#      ~$9.3-10.5k)", a range explicitly labeled "typical installed prices
#      (2026, pre-quote estimates)"), not a modeled computation. The
#      formatter performs no additional rounding on 14500 -- it is already
#      whole-hundreds -- so case 1's test does not fit them. What "~" marks
#      here is that the NUMBER ITSELF is a rounded point estimate pulled
#      from a market range, something a real installer quote would not
#      reproduce to the dollar; the coarseness lives one step upstream of
#      the formatter, in the constant, and is disclosed at the point where
#      that constant is finally printed. See the comment beside those two
#      tokens for the citation.
#
# THE TEST: two tokens rendering the SAME artifact quantity at the SAME
# precision, in the same sentence or not, carry the SAME sigil -- one cannot
# be hedged while the other is bare with no rounding difference (of either
# case above) between them. EV_FIX_SAVINGS_100, EV_FIX_SAVINGS_80 and
# S0_FREE_WIN_CARD_FIGURE are all this shape: all three read
# behavior_rebuild.json's `scenarios.<key>.saved` at the same cents precision
# (S0_FREE_WIN_CARD_FIGURE's key varies by household, but is always one of
# that same artifact's scenario `saved` fields), so all three are bare (#136
# -- S0_FREE_WIN_CARD_FIGURE used to hedge alone, justified in its own
# docstring as "the underlying figure is modeled", the exact reasoning this
# rule rejects). Two DIFFERENT quantities that merely happen to share a value
# on one household's data (BATTERY_MARGINAL_SAVINGS vs
# BATTERY_SAVINGS_PRICE_AWARE) are judged on this same rule independently,
# since a coincidence in the numbers is not a reason to render them alike.
#
# THE FULL POPULATION, so the next token added has nowhere to hide: every
# live usd0_tilde/usd0_tilde_signed user in this file, as of fix round 2, is
# FIRST_YEAR_VALUE and SOLAR_ANNUAL_VALUE (case 1) and BATTERY_COST and
# BATTERY_EXPANDED_COST (case 2). Every other dollar token in this report is
# bare.
def _usd0_tilde(v):
    return f"~${_unsigned_currency('usd0_tilde', v):,.0f}"


def _usd2(v):
    return f"${_unsigned_currency('usd2', v):,.2f}"


def _usd3(v):
    return f"${_unsigned_currency('usd3', v):,.3f}"


def _num0(v):
    return f"{_numeric('num0', v):,.0f}"


def _num1(v):
    return f"{_numeric('num1', v):,.1f}"


def _num2(v):
    return f"{_numeric('num2', v):,.2f}"


def _num3(v):
    return f"{_numeric('num3', v):,.3f}"


def _pct0(v):
    return f"{round(_numeric('pct0', v))}%"


def _pct1(v):
    return f"{_numeric('pct1', v):.1f}%"


def _yr1(v):
    return f"{_numeric('yr1', v):.1f} yr"


def _cents1(v):
    return f"{_numeric('cents1', v) * 100:.1f}¢"


def _no_sign_for_a_non_number(fmt, v):
    """Refuse to put a SIGN on something that is not a number.

    The three formatters below exist to decide where a minus goes. A nan has
    no sign to place and an infinity has no magnitude to place it in front of,
    so every one of them fell through its own sign tests and rendered the
    Python repr with a sigil glued to it: `_usd0_signed(nan)` read "-$nan"
    (the `v >= 0` test is False for nan, so the NEGATIVE branch ran and
    MANUFACTURED a minus on a non-number), and `_usd0_plus(nan)` fell past
    both `>` and `<` and published "$0" -- a nan NPV rendered as an exact zero
    gain (issue #131 review round 5, findings 1, 2 and 8).

    Raised as SystemExit, not returned as a string, because resolve_token
    formats inside its own try and re-raises with the token's name attached:
    the refusal names the token whichever of the two ways the formatter was
    reached (declared as a token's `fmt`, or called inline by a derived
    formula, as NPV_AT_HISTORICAL_ESCALATION calls _usd0_plus)."""
    raise SystemExit(
        f"report_tokens: {fmt} cannot render {v!r} -- a sign belongs to a finite "
        "number, and this is not one")


def _usd0_signed(v):
    """Whole dollars with the sign OUTSIDE the sigil: "-$500", never "$-500".

    THE RULE THIS FORMATTER ENFORCES, and which every currency site in this
    module is now held to: a value whose sign is not fixed by CONSTRUCTION --
    a difference, a modeled saving, a margin, an NPV -- formats through one of
    the *_signed formatters. A value that is structurally non-negative -- a
    purchase price, a billed total, a kWh count -- keeps the plain one, and
    where such a value can still reach a REFUSAL MESSAGE with the wrong sign
    (a cost difference the refusal fires on precisely because it went
    non-positive) that message formats through here too.

    This defect has now been fixed at five exits across three review rounds
    -- two verdict clauses (round 2, finding 5), the section 7 expansion-cost
    refusal and the battery's own marginal-saving token (round 4, findings 8
    and 10) -- which is why the rule is written down here rather than left as
    a habit at each site.

    NEGATIVE ZERO IS NOT NEGATIVE. The test used to be `v >= 0`, which is True
    for -0.0, so a difference that lands on the negative side of an exact zero
    -- `0.0 - 0.0` under a subtraction whose left operand was itself -0.0, or
    any `round()` of a tiny loss -- took the non-negative branch and printed
    `_usd0(-0.0)`, which Python renders "$-0": the minus back inside the
    sigil, in the one formatter written to keep it out (issue #131 review
    round 5, finding 7). Only a value that is STRICTLY below zero gets the
    leading minus, and every other finite value formats its own magnitude, so
    -0.0 and +0.0 both read "$0"."""
    if not _finite(v):
        _no_sign_for_a_non_number("usd0_signed", v)
    return f"-{_usd0(-v)}" if v < 0 else _usd0(abs(v))


def _usd0_tilde_signed(v):
    """_usd0_tilde for a signed quantity: "~$4,900", "~-$500". Identical
    output at every non-negative value, so an approximate SAVING or VALUE can
    use it without changing what a positive one renders as."""
    if not _finite(v):
        _no_sign_for_a_non_number("usd0_tilde_signed", v)
    return f"~{_usd0_signed(v)}"


def _usd0_plus(v):
    """Whole dollars with an EXPLICIT sign on both directions: "+$8,656",
    "-$8,656", "$0". For a figure the report presents as a signed gain (an
    NPV), where the leading "+" is part of the reading rather than
    decoration -- it used to be a hardcoded "+" in front of an unsigned
    format, which rendered a negative NPV as "+$-3,000".

    The trailing case is `v == 0` and NOT a bare else. Written as an else it
    was the branch a nan reached -- `nan > 0` and `nan < 0` are both False --
    and it published an indeterminate net present value as the exact,
    confident figure "$0" (issue #131 review round 5, finding 8). A zero gain
    and an unknown one are opposite readings for someone deciding whether to
    buy, so the third state fails closed instead. Checked up front as well as
    in the trailing branch, so an INFINITY -- which does pass `v > 0` -- is
    refused by this formatter's own name rather than by _usd0's."""
    if not _finite(v):
        _no_sign_for_a_non_number("usd0_plus", v)
    if v > 0:
        return f"+{_usd0(v)}"
    if v < 0:
        return f"-{_usd0(-v)}"
    return _usd0(0)


def _raw(v):
    return str(v)


def _year(v):
    return f"{int(_numeric('year', v)):d}"


FORMATTERS = {
    None: _raw, "raw": _raw,
    "usd0": _usd0, "usd0_tilde": _usd0_tilde, "usd0_signed": _usd0_signed,
    "usd0_tilde_signed": _usd0_tilde_signed, "usd0_plus": _usd0_plus,
    "usd2": _usd2, "usd3": _usd3,
    "num0": _num0, "num1": _num1, "num2": _num2, "num3": _num3, "year": _year,
    "pct0": _pct0, "pct1": _pct1, "yr1": _yr1, "cents1": _cents1,
}

# Every format spec above that means "this value is a NUMBER, render it as
# one". A token declared with any of them is asserting the artifact field
# behind it is a finite quantity, and resolve_token holds it to that before
# the formatter ever sees the value -- see _NON_NUMERIC_FMTS' use there.
# Maintained by SUBTRACTION from FORMATTERS, so a format spec added later is
# numeric until someone says otherwise: the failure mode this closes is a new
# leaf token quietly publishing "$nan", and the safe default for an unknown
# formatter is to be checked rather than skipped.
_NON_NUMERIC_FMTS = frozenset({None, "raw"})


# ---------------------------------------------------------------------------
# THE THREE STATES A DERIVED CLAUSE CAN REACH (issue #131, review round 2).
#
# Every clause in this module that makes a QUALITATIVE claim about this
# household -- "the rate plan is right", "the EV charges overnight", "the
# battery repays its own cost", "the CCA costs more" -- resolves to exactly
# ONE of three states, and the state is NAMED at the call site rather than
# left implicit in a chain of nested conditionals:
#
#   SUPPORTED           the artifacts establish the claim. Render it.
#
#   SUPPORTED_OPPOSITE  the artifacts establish the CONTRARY claim. Render
#                       that. A household whose answer merely differs is an
#                       ordinary household with an ordinary report to
#                       generate; refusing there withholds fourteen other
#                       sections over one clause that simply reads the other
#                       way. (Review round one's defect was using refusal
#                       for this state.)
#
#   NOT_DETERMINED      the artifacts do not settle it: zero or missing
#                       observations, a degenerate/zero magnitude the claim's
#                       own wording presupposes, mixed or contradictory signs
#                       across artifacts that have to agree, or a non-finite
#                       quotient. Fail closed with a SystemExit naming the
#                       token AND the quantity that was indeterminate.
#                       CLAUDE.md section 0 is explicit that "not determined"
#                       is a legitimate and required answer -- this is the
#                       state that carries it. It is NOT a return to round
#                       one's defect: round one refused where the artifacts
#                       DID settle the question and merely settled it the
#                       other way.
#
# Making a clause binary -- render the confident claim or render the
# confident opposite -- is what let degenerate inputs select a confident
# branch: zero observations published a habit, a modeled loss published as
# "no saving", a zero excluded effect published as "a smaller effect". The
# discipline, not any one of those patches, is the fix.
#
# _claim() collapses the two RENDERABLE states to the boolean a caller
# branches on, and raises on the third, so each call site reads as one line
# naming its own subject.
# ---------------------------------------------------------------------------
class _ClaimState:
    """One of the three answers a derived clause can reach. The three
    instances below are singletons, compared with `is`; the name is what the
    code and the failure message read as."""

    __slots__ = ("name",)

    def __init__(self, name):
        self.name = name

    def __repr__(self):            # pragma: no cover - debugging aid only
        return f"<{self.name}>"


SUPPORTED = _ClaimState("SUPPORTED")
SUPPORTED_OPPOSITE = _ClaimState("SUPPORTED-OPPOSITE")
NOT_DETERMINED = _ClaimState("NOT-DETERMINED")


def _finite(*values):
    """True only when every value is a real, finite number.

    Non-finite quotients are one of NOT_DETERMINED's named triggers, and a
    payback of inf/nan compares as an ordinary float in every `>` and `min()`
    a branch might use -- so it is tested for by name rather than left to
    arithmetic. bool is excluded deliberately: True is not a magnitude."""
    for v in values:
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            return False
        if v != v or v in (float("inf"), float("-inf")):
            return False
    return True


# There is deliberately NO _sign() helper here. Its only two callers were the
# two cross-artifact comparisons issue #131's round four corrected -- a
# rounding pair and a two-scenario pair, neither of which a sign test could
# ever have settled -- and a bare three-way sign sitting in this module is an
# invitation to write that comparison a third time. A clause that branches on
# ONE magnitude goes through _sign_claim below; a pair of fields is compared
# only after its relationship has been traced to the generator.


def _claim(token, subject, state, detail,
           unsettled="the committed artifacts do not settle it"):
    """The boolean a two-way clause renders on, or a named refusal.

    Returns True for SUPPORTED and False for SUPPORTED_OPPOSITE. On
    NOT_DETERMINED it raises SystemExit naming `token` and `subject` -- the
    exact quantity left indeterminate -- with `detail` carrying the artifact
    values that made it so, and `unsettled` saying why they do not settle it
    (overridden only where the obstacle is not the artifacts themselves; see
    _best_plan)."""
    if state is NOT_DETERMINED:
        raise SystemExit(
            f"report_tokens: {token} cannot say {subject} -- {unsettled}: {detail}")
    if state is SUPPORTED:
        return True
    if state is SUPPORTED_OPPOSITE:
        return False
    raise SystemExit(   # pragma: no cover - unreachable while the three are the only states
        f"report_tokens: {token} reached an unknown claim state {state!r}")


def _require_finite(token, subject, **values):
    """NOT_DETERMINED for any non-finite input to a COMPARISON.

    Every branch below a comparison is written for real numbers, and a nan
    satisfies none of them: `nan > 0`, `nan < 0` and `nan == x` are all
    False, so it falls through every test and lands in whichever branch
    happens to be written last -- a CONFIDENT clause selected by a degenerate
    input, which is the shape this whole review round is about. An infinity
    is the same problem one step along: it wins every `>` it meets.

    Named per keyword so the refusal says which quantity was the bad one."""
    bad = {k: v for k, v in values.items() if not _finite(v)}
    _claim(token, subject, SUPPORTED if not bad else NOT_DETERMINED,
           ", ".join(f"{k} is {v!r}" for k, v in (bad or values).items()))


def _refuse_if_zero(token, subject, name, value, why):
    """Refuse, naming `name` and `why`, before `value` becomes a divisor.

    ZeroDivisionError is an ArithmeticError, so resolve_token's caught tuple
    already turns an unguarded zero denominator into a named SystemExit --
    the module's fail-closed contract holds even without this helper (issue
    #145 AC 1). But that wrapper's message is only "ZeroDivisionError: float
    division by zero": it does not say WHICH quantity was zero or why the
    sentence cannot be written without it, which is the diagnostic a
    reproducer actually needs (issue #145 AC 2). Same shape as
    _cleaning_window_medians and _assert_profiles_rebuild_the_year's own
    named zero-guards below, factored once here for the nine leaf tokens
    issue #145 found dividing with no guard at all -- a legitimate household
    (no export, an empty production window, a zero-day study range) can hit
    any one of these zeros without anything being broken."""
    if value == 0:
        raise SystemExit(f"report_tokens: {token} cannot say {subject} -- "
                          f"{name} is {value!r}, so {why}")
    return value


# ---------------------------------------------------------------------------
# THE SAME TWO PRECONDITIONS, FOR A FORMULA THAT WRITES ITS OWN PROSE
# (issue #131, review round 5, part B).
#
# The formatters above hold every LEAF token to "finite, and not negative
# behind a sigil". A `derived` formula that builds its own sentence with an
# f-string never reaches them -- `f"{peak_kw:.1f} kW"` and `f"${low:,.0f}"`
# format the value themselves -- and that is exactly the population round
# four's structural probe could not see, because it inspected declarations
# (issue #131 review round 5, finding 9). Twenty-one tokens in this module
# were in it, every one able to publish "nan kW", "inf kg CO2/MWh" or
# "$-1,234" out of a single bad artifact field.
#
# So a formula that interpolates a number states it here first. Two helpers
# rather than one, because a figure behind a DOLLAR SIGIL has the extra
# precondition and a kWh count does not, and collapsing them would either
# forbid a legitimate negative delta or wave a negative dollar figure through.
# Both RETURN their values in declaration order, so the check reads as part of
# the formula rather than as a line that can be deleted without the formula
# noticing.
# ---------------------------------------------------------------------------
def _figures(token, subject, **values):
    """The numbers a prose formula is about to interpolate: finite, in order."""
    _require_finite(token, subject, **values)
    return tuple(values.values())


def _amounts(token, subject, **values):
    """_figures for numbers a sentence prints behind a "$" it writes itself.

    Also NOT NEGATIVE, for _usd0's reason one level up: `f"${-1234:,.0f}"`
    puts the minus inside the sigil. A formula whose figure really can go
    either way calls _usd0_signed on it and passes it through _figures
    instead; this is for the ones whose own wording ("worth $X", "risks the
    $X-$Y grandfathering") presupposes an amount at or above zero, where a
    negative means the artifact behind the sentence is wrong.

    Returned through abs(), for _usd0_signed's negative-zero reason (issue
    #131 review round 5, finding 7, one level up): -0.0 passes the `< 0` test
    below because it IS zero, and then `f"${-0.0:,.2f}"` renders "$-0.00" --
    the minus back inside the sigil, from a value the check correctly let
    through. abs() is the identity on every other value the check permits."""
    return _not_below_zero(
        token, subject,
        "this sentence prints it behind a dollar sigil, where a negative renders "
        "the minus inside the sigil",
        **values)


def _quantities(token, subject, **values):
    """_amounts' test, for a figure that carries no sigil but cannot be negative.

    A daily production total, an inverter's measured peak power, a
    cooling-degree-day coefficient's annual kWh: each is a magnitude whose
    sign is fixed by what it MEASURES, not by a formatter's punctuation. A
    negative one renders perfectly well ("-1,234.5 kW") and is exactly the
    reading the poison sweep's output contract cannot catch, because nothing
    about the string is malformed -- only the physics is. So the refusal is
    stated here rather than left to the formatter.

    Shares its ladder with _amounts rather than copying it, for the reason
    _sign_claim gives one section up: two byte-identical copies of a check is
    how the two of them drift. What is NOT shared is the REASON, which is the
    half a maintainer reads in the failure message -- _amounts refuses because
    of where the minus lands, this refuses because the quantity has no negative
    reading at all."""
    return _not_below_zero(
        token, subject,
        "this is a magnitude with no negative reading, so a value below zero "
        "means the artifact behind it is wrong",
        **values)


def _not_below_zero(token, subject, why, **values):
    """The shared finite-and-not-negative ladder behind _amounts/_quantities."""
    _figures(token, subject, **values)
    bad = {k: v for k, v in values.items() if v < 0}
    _claim(token, subject, SUPPORTED if not bad else NOT_DETERMINED,
           ", ".join(f"{k} is {v!r}" for k, v in bad.items()) + " -- " + why)
    return tuple(abs(v) for v in values.values())


# ---------------------------------------------------------------------------
# BEFORE COMPARING TWO ARTIFACT FIELDS, ESTABLISH THEIR RELATIONSHIP
# (issue #131, review round 4).
#
# Two of round three's ten findings were guards that compared a pair of
# committed fields as though a disagreement between them were a contradiction,
# when the generators say it is nothing of the kind. Both aborted the WHOLE
# report for an ordinary household. So no comparison in this module may be
# written until its two fields have been traced to the generator that writes
# them, and the relationship recorded at the comparison site as exactly one
# of three:
#
#   SAME QUANTITY, INDEPENDENTLY COMPUTED
#       Two engines, two instruments, or a constant and the prose an artifact
#       states it in. A disagreement IS a contradiction and NOT_DETERMINED is
#       the right answer. Compare directly.
#       (e.g. _whole_kwh_rounding_bound: analysis/tou_audit.py's
#       ROUNDING_PER_BUCKET against the bound tou_audit_summary.json's
#       tolerance.basis states in words.)
#
#   ONE DERIVED FROM THE OTHER
#       Rounded, summed, rescaled, divided into a cost. Only a discrepancy
#       BEYOND the derivation's own tolerance means anything, so the
#       comparison carries that tolerance and is never exact and never a
#       bare sign test. _require_derived below is this case.
#       (e.g. packages.LOW.savings_yr is literally round() of
#       behavior_rebuild's scenarios.a.saved -- so a $0.37 saving gave sign
#       +1 against sign 0 and no household saving under fifty cents got a
#       report at all.)
#
#   DIFFERENT SCENARIOS OR DIFFERENT BASES
#       Two runs of the same engine over different inputs, or two engines on
#       different rate bases. A difference is EXPECTED and is not a
#       contradiction, so nothing may gate on their agreement -- at most, a
#       clause naming one of them names which.
#       (e.g. packages.MID's battery_alone_yr is the battery on the
#       UNSHIFTED baseline and battery_alone_post_ev_fix_yr is the battery
#       after the EV shift; CLAUDE.md section 1b describes exactly that
#       behavior/hardware overlap as the expected result.)
# ---------------------------------------------------------------------------
def _sign_claim(token, subject, magnitude, detail):
    """The three-state ladder every "is this worth doing" clause reaches for.

    SUPPORTED above zero, SUPPORTED_OPPOSITE at or below it -- an exact zero
    and a loss are both renderable answers, and the caller words them apart --
    and NOT_DETERMINED only when the magnitude is not a finite number at all.

    ONE ladder, because _free_fix_saving and _battery_alone carried
    byte-identical copies of it (issue #131 review round 4, finding 9). What
    is NOT shared is the relationship check that precedes it: those two sites
    read differently-related pairs, and folding their checks together is what
    put a rounding pair and a two-scenario pair through the same sign test in
    the first place."""
    state = (NOT_DETERMINED if not _finite(magnitude)
             else SUPPORTED if magnitude > 0
             else SUPPORTED_OPPOSITE)
    return _claim(token, subject, state, detail)


def _require_derived(token, subject, source, derived, tolerance, detail):
    """NOT_DETERMINED when a DERIVED field misses its source by more than the
    derivation's own tolerance.

    `source` is the value the generator computed FROM (already put through
    the derivation -- the quotient, the sum), `derived` the field it wrote,
    and `tolerance` the slack the derivation itself introduces: 0.5 for a
    round() to whole dollars, 0.05 for a round(_, 1) to a tenth of a year.
    Sign tests and equality tests are both wrong here; the first calls a
    rounding boundary a contradiction, the second calls the rounding one."""
    ok = _finite(source, derived) and abs(source - derived) <= tolerance
    _claim(token, subject, SUPPORTED if ok else NOT_DETERMINED, detail)


# round() to whole dollars moves a figure by at most half a dollar; round(_, 1)
# to a tenth of a year by at most a twentieth. The epsilon is for the binary
# representation of the boundary itself, not for extra slack.
_WHOLE_DOLLAR_ROUNDING = 0.5 + 1e-9
_TENTH_YEAR_ROUNDING = 0.05 + 1e-9


# ---------------------------------------------------------------------------
# Small TOU-boundary oracle: derives clock-hour windows by CALLING
# rates.period(), never by re-declaring the hours. This is what lets
# PEAK_WINDOW / CHEAP_WINDOW / the day-band prices stay correct if rates.py's
# windows ever change, and keeps this module out of
# test_scripts_runnable.py's TOU_EXEMPT concern (it reads the canonical
# module's own output, it does not re-implement TOU assignment).
# ---------------------------------------------------------------------------
def _weekday_runs():
    """[(start_hour, end_hour, period_label), ...] for a canonical (non-
    holiday) weekday, derived by sampling rates.period() every 15 minutes."""
    runs = []
    start, cur = 0.0, R.period(0.0, False)
    h = 0.25
    while h <= 24.0:
        lab = R.period(h, False) if h < 24.0 else None
        if lab != cur:
            runs.append((start, h, cur))
            start, cur = h, lab
        h += 0.25
    return runs


def _hour_label(h):
    """A clock label for a tariff window bound, at MINUTE resolution.

    This used to open `h = int(h)`, which TRUNCATED. The bounds come from
    _weekday_runs() sampling rates.period() every 15 minutes, so a tariff
    whose overnight super-off-peak run ends at 06:30 produced "6am" and
    sections 2, 5 and 15 named a "12am–6am" window half an hour shorter than
    the one the report tells the reader to charge inside (issue #131 review
    round 2, finding 9 -- the site the earlier int() sweep missed).

    The bound is SUPPORTED at minute resolution, so it is rendered to the
    minute rather than refused: refusing a window this module can name
    exactly would be the round-one defect again. A bound that is not a whole
    number of minutes has no clock label at all, and that IS state 3.

    THE MIDNIGHT END BOUND. _weekday_runs() closes its last run at h = 24.0,
    which is the SAME instant as h = 0.0 and reads "12am" on a clock. The
    meridiem test used to be a bare `hour < 12`, so 24 -- being neither less
    than 12 nor a value the `hour % 12 or 12` body ever showed as 24 --
    printed "12pm": a tariff whose last run ends at midnight named a window
    ending at NOON, twelve hours wrong, in the sentence telling the reader
    when the cheap window closes (issue #131 review round 4, finding 7). Both
    halves of the label now read the same clock, modulo the day."""
    minutes = h * 60
    if abs(minutes - round(minutes)) > 1e-9:
        raise SystemExit(
            f"report_tokens: cannot name the tariff window bound {h}h -- it is not a "
            "whole number of minutes, so there is no clock label to print for it")
    hour, minute = divmod(int(round(minutes)), 60)
    hour %= 24
    body = f"{hour % 12 or 12}" if minute == 0 else f"{hour % 12 or 12}:{minute:02d}"
    return f"{body}{'am' if hour < 12 else 'pm'}"


def _fmt_hour_range(h1, h2):
    # The am/pm elision is suppressed at the two hours whose label carries a
    # 12 -- "12–1am" would read as a window an hour long starting at noon --
    # and h1 is taken modulo the day for the same reason _hour_label is: a run
    # starting at h = 24.0 is a run starting at midnight.
    l1, l2 = _hour_label(h1), _hour_label(h2)
    if l1[-2:] == l2[-2:] and h1 % 24 not in (0, 12):
        return f"{l1[:-2]}–{l2}"
    return f"{l1}–{l2}"


def _peak_window():
    runs = [r for r in _weekday_runs() if r[2] == "on"]
    if len(runs) != 1:
        raise SystemExit(f"report_tokens: expected exactly one on-peak run in "
                          f"rates.period()'s weekday schedule, found {runs}")
    return _fmt_hour_range(runs[0][0], runs[0][1])


def _cheap_run():
    """The daytime (not overnight) weekday super-off-peak run -- the
    'structural gift' window highlighted in the Bottom line / Monday appendix.

    Returned as the raw (start_hour, end_hour, label) run rather than only as
    the formatted string, because section 2 needs the BOUNDS to ask which
    exports land inside the window, not just its printed name. The window is
    the tariff's own, from rates.period(); nothing here picks a 'midday'."""
    runs = [r for r in _weekday_runs() if r[2] == "sop" and r[0] > 0]
    if len(runs) != 1:
        raise SystemExit(f"report_tokens: expected exactly one daytime weekday "
                          f"super-off-peak run, found {runs}")
    return runs[0]


def _cheap_window():
    lo, hi, _lab = _cheap_run()
    return _fmt_hour_range(lo, hi)


def _overnight_cheap_run():
    """The OVERNIGHT weekday super-off-peak run (the one starting at
    midnight), as distinct from _cheap_run()'s daytime run."""
    runs = [r for r in _weekday_runs() if r[2] == "sop" and r[0] == 0]
    if len(runs) != 1:
        raise SystemExit(f"report_tokens: expected exactly one overnight weekday "
                          f"super-off-peak run starting at midnight, found {runs}")
    return runs[0]


_MONTH_ABBR = ["", "Jan", "Feb", "Mar", "Apr", "May", "Jun",
               "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
_MONTH_FULL = ["", "January", "February", "March", "April", "May", "June",
               "July", "August", "September", "October", "November", "December"]


def _season_label():
    months = sorted(R.SUMMER_MONTHS)
    if months != list(range(months[0], months[-1] + 1)):
        raise SystemExit(f"report_tokens: rates.SUMMER_MONTHS {sorted(R.SUMMER_MONTHS)} "
                          "is not a contiguous range; the season-label formatter "
                          "assumes a single contiguous summer season")
    return f"{_MONTH_ABBR[months[0]]}–{_MONTH_ABBR[months[-1]]}"


def _rates_effective_date():
    m = re.search(r"effective (\d{1,2})/(\d{1,2})/(\d{4})", _rates_src())
    if not m:
        raise SystemExit("report_tokens: could not find an 'effective M/D/YYYY' date "
                          "in analysis/rates.py's module docstring")
    mo, day, yr = map(int, m.groups())
    return dt.date(yr, mo, day)


def _season_for_month(month):
    return {12: "winter", 1: "winter", 2: "winter",
            3: "spring", 4: "spring", 5: "spring",
            6: "summer", 7: "summer", 8: "summer",
            9: "fall", 10: "fall", 11: "fall"}[month]


# ---------------------------------------------------------------------------
# KNOWN GAPS: live template tokens with no committed source anywhere in this
# repo today (checked: data/*.json, data/*.csv, private/household.yaml,
# analysis/*.py constants, TECHNICAL.md). Kept small and named, per the brief:
# resolving these mechanically would require inventing a figure, which
# CLAUDE.md section 0 forbids. A later human/LLM pass can fill them once a
# script exists; until then resolve_token() raises SystemExit naming them.
# ---------------------------------------------------------------------------
KNOWN_GAPS = {
    "UTILITY_TOOL_BEST_PLAN_FIGURE": (
        "the utility plan-comparison tool's own dollar figure comes only from "
        "DATA-SOURCES-CHEATSHEET.md's plan_comparison_capture field, which is "
        "private-only (a screenshot of an account-specific page); no committed "
        "data/*.json or *.csv extracts the dollar figure from it, so there is no "
        "public-ok source for the exact number the tool quoted"),
    # THE OTHER HALF OF THE SAME CELL, and the reason it is a token at all.
    #
    # Section 3's fifth column is headed "<utility>'s own tool says", and its
    # household row used to answer it in FIXED MARKUP:
    #
    #     <td>{{UTILITY_TOOL_BEST_PLAN_FIGURE}} — "Your Best Plan" ✓</td>
    #
    # The figure was a token; the verdict beside it was not. So the page
    # asserted that the utility's tool had named THIS household's plan its
    # best one, for every household, with nothing able to make that false --
    # the same shape as the three assertions issue #196 removed from this row,
    # the card above it and the lead-in below it. It is worse than a stale
    # sentence: the two rankings can legitimately disagree, and the
    # disagreement is exactly what a reader of that column wants to see.
    #
    # WHY THE LABEL ITSELF STAYS LITERAL IN THE TEMPLATE. The tidier shape is
    # one token owning the whole cell, and it cannot work here.
    # generate_report.render() HTML-escapes every substituted token value with
    # quote=True (its own adversarial-review finding 4), so a human answer
    # carrying `"Your Best Plan"` publishes as `&quot;Your Best Plan&quot;`.
    # The straight quotes in the published cell can therefore only come from
    # the template. So the template keeps the LABEL -- the tool's own words,
    # the thing being asked about -- and this token carries the ANSWER that
    # follows it. Nothing in the fixed half says the label applies.
    #
    # WHY IT IS A GAP AND NOT SOURCED, even though this checkout's
    # research/sdge-plan-comparison-capture.md writes the tool's verdict down.
    # That note is prose a person typed after reading a screenshot -- the same
    # attestation this token asks for, one file over -- and nothing here reads
    # a token out of research/. Same standing as the FIGURE above, which has
    # sat in this dict with that note already committed. Making research/ a
    # token source is a real proposal and a different one: it needs a parse
    # contract every household's own capture note has to meet.
    "UTILITY_TOOL_BEST_PLAN_VERDICT": (
        "whether the utility's plan-comparison tool applied the \"Your Best Plan\" "
        "label in section 3's fifth column to THIS household's plan, and which plan "
        "it named if not. Same capture as UTILITY_TOOL_BEST_PLAN_FIGURE above and "
        "uncommitted for the same reason: DATA-SOURCES-CHEATSHEET.md's "
        "plan_comparison_capture is a private-only screenshot of an account-specific "
        "page, and no committed data/*.json or *.csv reads a verdict out of it. It "
        "cannot be derived either -- data/plan_results.csv ranks THIS repo's modeled "
        "annual totals, and where a third party's tool puts the same plans is a fact "
        "about that tool, not an arithmetic result. Answer with the mark that follows "
        "the label: a bare check where the tool named this plan, or a short phrase "
        "naming the plan it named instead. Answer nothing and the run refuses, which "
        "is the point: this repo cannot state either verdict on the human's behalf"),
    "EXPANSION_PAYBACK_YEARS": (
        "a payback needs a YIELD PRICED THE RIGHT WAY and a COST, and only the "
        "yield half is committed here. What one more kW of panels would earn is "
        "NOT the EXPORT_VALUE_SURPLUS_BOUND / EXPORT_VALUE_NETTING_BOUND range: "
        "exports are the residual left after household load, not the shape of "
        "added production. It IS data/marginal_capacity_value.json (issue #190, "
        "analysis/marginal_capacity_value.py): the derived hourly production "
        "scaled by one more kW, placed into each real 15-minute interval, and "
        "the year re-billed through rates.bill_nem_monthly(), published by "
        "MARGINAL_KW_VALUE_YR. On the cost side, retrofit dollars per watt is a "
        "fact about a local installer market on a date, which this repo does not "
        "collect; that artifact's payback_sensitivity block carries a $/W ladder "
        "labelled as an assumption, and a token would state one rung's years as "
        "though the price were measured"),
    "ELECTRIFICATION_VERDICT_SHORT": (
        "data/heat_pump_conversion.json now prices the space-heating side "
        "(install cost, three COP scenarios, real per-interval-billed "
        "midpoint net savings positive at every COP tested -- from barely "
        "so at COP 2.8 (within this model's own precision) to modestly so "
        "at COP 3.5/4.2 -- not the flat gas_decomposition:"
        "hp_heating_saving_yr figure the pre-issue-#1 comparison used), but "
        "hpwh_saving_yr (205) still has no committed install-cost source -- "
        "'which appliance pencils' needs BOTH sides costed the same way, "
        "and only one is, so the comparison still cannot be made honestly "
        "from what is committed"),
    "INCENTIVE_STATUS": (
        "DATA-SOURCES-CHEATSHEET.md's incentive_status field is an explicit "
        "'research task' (current federal ITC / CA SGIP status, deliberately not "
        "assumed to still exist) with no household.yaml storage location and no "
        "data/*.json artifact; nothing in this repo's committed archive records "
        "today's program status"),
}


# ---------------------------------------------------------------------------
# WHAT AN ANSWER TO A GAP HAS TO CARRY.
#
# A gap token refuses to resolve, and the operator answers it by hand
# (generate_report.py's --human-answers file, keyed "TOKEN:<name>"). That
# answer is spliced straight into the published page. Nothing checked it, and
# for one of these tokens the surrounding markup is a sentence the answer
# COMPLETES rather than a slot it fills, so a non-answer does not render as a
# blank -- it renders as an assertion:
#
#     <td>{{UTILITY_TOOL_BEST_PLAN_FIGURE}} — "Your Best Plan" {{..._VERDICT}}</td>
#
# The label is fixed markup (see the token's own note: render() escapes every
# substituted value, so the straight quotes can only come from the template),
# and only the mark after it is a token. Answer the verdict "" and the cell
# publishes `$4,519.65 — "Your Best Plan" `, which reads exactly as the tool
# having applied that label to this plan -- the fixed win-claim issue #196
# removed, restored by an empty string. A bare plan name reads the same way:
# `... "Your Best Plan" TOU-DR-P` says the tool named this plan and mentions
# another one. Neither is a verdict, and both publish silently.
#
# So the contract lives here, beside the gap it constrains, and it is the
# token's -- not the operator's, and not the renderer's. Two rules:
#
#   * every gap: an answer that is blank or only whitespace is not an answer.
#     A gap exists because this repo will not state something on the human's
#     behalf, and an empty attestation states it just as loudly as a wrong one.
#   * named gaps: the shape the sentence around the slot requires. The verdict
#     has to LEAD with a mark, which is what KNOWN_GAPS' own reason text asks
#     for ("a bare check where the tool named this plan, or a short phrase
#     naming the plan it named instead"), and it is the only part checkable
#     without reading the screenshot: a mark negates or affirms the label
#     beside it, and English after the mark can say whatever the capture shows.
#     The figure has to carry a digit, for the same reason one slot along -- an
#     empty figure publishes a verdict attached to a quotation that is not
#     there.
#
# WHAT THIS MODULE CANNOT DO. generate_report.run() splices the operator's
# answer with `resolved[name] = human_answers[override_key]` and never asks
# this module whether the answer is one; that call site has to pass it through
# validate_gap_answer() for a refusal to reach the page. The contract is
# declared and enforced here, so the check is one call away and cannot be
# reinvented differently at the splice; whether it is CALLED is that file's.
# ---------------------------------------------------------------------------
# Marks that state a verdict by themselves. Written out rather than derived
# because this is a vocabulary, not a rule: a check, a cross, and the shapes of
# each a capture note is likely to be typed with.
GAP_VERDICT_MARKS = ("✓", "✔", "✅", "✗", "✘", "❌", "×")


def _answer_leads_with_a_verdict_mark(answer):
    return answer.strip().startswith(GAP_VERDICT_MARKS)


def _answer_quotes_a_figure(answer):
    return any(ch.isdigit() for ch in answer)


GAP_ANSWER_CONTRACTS = {
    "UTILITY_TOOL_BEST_PLAN_VERDICT": (
        _answer_leads_with_a_verdict_mark,
        "the answer completes a cell whose fixed half is the tool's own label "
        "(<figure> — \"Your Best Plan\" <answer>), so it has to open with the mark "
        "that answers it -- one of " + " ".join(GAP_VERDICT_MARKS) + " -- optionally "
        "followed by the plan the tool named instead. An answer that states no "
        "verdict leaves the label standing as this report's own claim about a third "
        "party's tool"),
    "UTILITY_TOOL_BEST_PLAN_FIGURE": (
        _answer_quotes_a_figure,
        "the answer is the dollar figure the utility's tool quoted, so it has to "
        "carry a digit. Without one the cell publishes a verdict beside a quotation "
        "that is not there"),
}


def validate_gap_answer(name, answer):
    """The operator's answer to gap token `name`, or SystemExit saying what the
    answer has to carry and why.

    Returns the answer unchanged when it meets the contract -- callers can
    substitute the return value and keep the check on the same line.
    """
    spec = TOKENS.get(name)
    if spec is None or spec.get("kind") != "gap":
        raise SystemExit(f"report_tokens: {name!r} is not a gap token, so there is no "
                          "hand-written answer for it to carry -- it either resolves "
                          "from a committed source or is not declared at all")
    if not isinstance(answer, str) or not answer.strip():
        raise SystemExit(
            f"report_tokens: the answer given for gap token {name} is blank, and a "
            "blank attestation is not an answer -- the slot publishes into a sentence "
            f"that reads without it. What this gap needs: {spec['reason']}")
    check = spec.get("answer_contract")
    if check is not None and not check[0](answer):
        raise SystemExit(
            f"report_tokens: the answer given for gap token {name} ({answer!r}) does "
            f"not carry what that slot has to state -- {check[1]}")
    return answer


# ---------------------------------------------------------------------------
# 2. THE TOKEN MAP. One entry per sourceable token: the ones live in static
#    markup AND the legitimate comment-only examples inside <!-- TODO -->
#    blocks, which the brief for this module is explicit about ("legitimate
#    tokens... the map must source them too"). No count is written here on
#    purpose -- it went stale twice while the template grew, and
#    test_report_tokens.case_token_map_key_set_equals_the_templates_full_token_set
#    checks the key set against a fresh template parse, both ways, which is
#    the claim a number here was only approximating.
# ---------------------------------------------------------------------------
TOKENS = {}


def _tok(name, **spec):
    if name in TOKENS:
        raise SystemExit(f"report_tokens: token {name!r} declared twice in TOKENS")
    dim, phrase = spec.get("dim"), spec.get("phrase")
    if dim is not None and dim not in DIMENSION_SIGILS:
        raise SystemExit(f"report_tokens: token {name!r} declares dim={dim!r}, which is "
                          f"not one of the dimensions a figure can be measured in "
                          f"{DIMENSION_SIGILS}")
    if dim is not None and phrase:
        raise SystemExit(f"report_tokens: token {name!r} declares BOTH dim={dim!r} and "
                          "phrase=True. A value is one figure or it is language; it "
                          "cannot be both, and the seam guard would have to pick one")
    if dim is not None and spec.get("fmt") is not None:
        raise SystemExit(f"report_tokens: token {name!r} declares dim={dim!r} alongside "
                          f"fmt={spec['fmt']!r}. The format spec already says what "
                          "dimension the figure carries; a second answer here can only "
                          "disagree with it. Drop the dim")
    if phrase and spec.get("fmt") is not None:
        raise SystemExit(f"report_tokens: token {name!r} declares phrase=True alongside "
                          f"fmt={spec['fmt']!r}. A value a numeric format spec renders is "
                          "a figure, not language")
    TOKENS[name] = spec


# ---------------------------------------------------------------------------
# WHAT DIMENSION A TOKEN'S FIGURE IS MEASURED IN, AND WHICH TOKENS ARE NOT
# FIGURES AT ALL (issue #163).
#
# The seam guard in test_report_tokens.py catches a formatter regression --
# a money figure that loses its "$", a share that loses its "%" -- by asking
# what dimension the token DECLARES and checking the rendered value still
# carries it. It learns that from the token's `fmt`, by probing
# FORMATTERS, which works for every token the registry formats and for no
# token that formats itself. Before this, a token building its own string
# (fmt=None, calling _usd3 or _cents1 inside its own lambda) declared nothing
# for the guard to read, and 18 single-figure tokens in the live template were
# in exactly that state: a slip inside one of those lambdas was caught by
# nothing.
#
# The fix is two declarations, and the split between them is the whole point.
#
#   `fmt="usd0"` (etc.) -- THE REGISTRY FORMATS THE VALUE. The token's `get`
#   returns the number and FORMATTERS renders it, so the sigil is not typed
#   at the token site at all and cannot be dropped there. This is the
#   preferred answer and every token that can take it now does.
#
#   `dim="$"` -- THE TOKEN FORMATS ITSELF, and says which dimension the
#   figure it publishes is measured in. It exists for the values no single
#   formatter call can produce, of which this template has four shapes:
#     * a decorated figure -- "~18.7%", "+11.8%", "~51.1¢", "~4%";
#     * a figure carrying a period the formatter does not own -- "$233/yr";
#     * a RANGE, two numbers in one dimension -- "61–87¢",
#       "$2,103.58–2,455.64", "0.45–2.4%/month";
#     * a figure with a tolerance sign -- "±2%";
#   and, decisively, for the tokens that publish a figure on one branch and a
#   SENTENCE on another (EV_FIX_SAVINGS_100 renders "not applicable to this
#   household -- household.has_ev is false ..." where there is no car). A
#   numeric `fmt` cannot serve those at all: resolve_token's finiteness gate
#   sits in front of every formatter, and no numeric format spec has anything
#   honest to render for a sentence. See states_no_figure.
#
#   NO NEW FORMATTER WAS ADDED for the decorations. A "~" or a "+" or a "/yr"
#   is presentation the token owns, not a new measurement: spelling each as
#   its own format spec would grow the registry by pct0_tilde, pct1_tilde,
#   pct1_plus, cents1_tilde, usd0_yr, usd0_tilde_yr and pct0_plus_minus to
#   make three tokens' dimensions readable, and would still leave the
#   conditionally-prose tokens and the ranges undeclared.
#
#   `phrase=True` -- THIS VALUE IS LANGUAGE. A verdict sentence, a teaser, a
#   caveat, a heading, a multi-figure clause. It carries figures and it is not
#   one, so "which dimension is it measured in" has no answer, and the guard
#   must be able to tell that from "nobody has declared one yet" -- which is
#   the state this whole block exists to make impossible. Declared at the
#   token, never inferred from the value: inferring is what fails on
#   BILLED_GENERATION_RATES (three "$" figures in one clause, indistinguishable
#   by shape from one) and on DAYBAND_ONPEAK_PRICE (a range that writes its
#   "¢" by hand and is a single figure all the same).
#
# SCOPE. `dim` and `phrase` answer the seam guard's question, so they are
# required exactly where it asks one: a token whose rendered value carries a
# dimension sigil. A token whose value carries none -- a date, a script path,
# a kWh figure -- declares neither, and
# test_report_tokens.case_every_sigil_carrying_token_declares_what_it_is
# holds the population to that rule by name rather than by count.
# ---------------------------------------------------------------------------
DIMENSION_SIGILS = ("$", "%", "¢")


def declared_dimension(name):
    """The dimension sigil `name` declares its own figure is measured in, or
    None.

    Only for tokens that FORMAT THEMSELVES. A token whose `fmt` names a
    registry formatter declares its dimension through that format spec
    instead, and _tok refuses a token that tries to say it twice -- so the
    caller reads the format first and falls through to here, and the two can
    never disagree."""
    return TOKENS.get(name, {}).get("dim")


def is_phrase(name):
    """True for a token whose value is LANGUAGE rather than one figure.

    A flag, not a value scan, for the reason is_attribute_only is a flag: the
    property is about what the token is for, and every rule that tried to read
    it off the string got a clause carrying three dollar figures wrong in one
    direction or a hand-written range wrong in the other."""
    return bool(TOKENS.get(name, {}).get("phrase"))


def states_no_figure(value):
    """True when `value` is one of THIS MODULE'S OWN renderings for a figure
    it cannot state: an inapplicable section (_does_not_apply) or an
    unsettled question (_NOT_DETERMINED_VERDICT).

    A `dim` token declares the dimension of the figure it publishes, and
    several of them publish a figure only on the branch where the household
    has the thing being priced. This is how a reader of that declaration --
    the seam guard above all -- tells "the figure lost its dollar sign" from
    "there is no figure on this branch, and the token said so in words".

    It reads the module's own two literals, so it is report_tokens answering
    for its own output rather than a caller guessing from the shape of a
    string; a third refusal wording added later is added here."""
    if not isinstance(value, str):
        return False
    stripped = value.lstrip()
    return (stripped.startswith(_does_not_apply(""))
            or stripped.startswith(_NOT_DETERMINED_VERDICT))


def is_attribute_only(name):
    """True for a token whose value is MARKUP, not language: it lands inside
    an HTML tag (a class, an id, an href) and never in text a reader reads.

    WHY THIS EXISTS. generate_report.py hands a prose block's LLM the values
    of every token live in that block's <h2> section, under the heading
    "Values you may cite by writing their {{TOKEN}} name", and accepts a
    returned fragment citing any of them. That is right for a figure and
    wrong for an attribute value: S4_ROW_CLASS resolves to a bare CSS class
    name ("win", "trails-tie"), carries no digit for the numeral guard to
    object to, and is a real in-scope token -- so a sentence reading "the
    matrix rates this plan {{S4_ROW_CLASS}}" clears every guard there is and
    publishes as "the matrix rates this plan win." The same value also feeds
    the block's cache key, so a row that changes standing re-authors two
    §4 prose blocks that never mentioned it. Neither is about the render:
    the token still resolves and still fills its attribute exactly as before.

    A FLAG, NOT A TEMPLATE SCAN, and the reason is measurable in this very
    template. Deriving "attribute-only" at runtime from the token's own
    position means deciding, in regex, whether an offset sits inside a tag.
    A plain "is it between < and >" scan answers YES for CHART_TITLE_SPREAD,
    which sits in a JS string in the chart config -- the `<=` in
    `c.p1DataIndex<=D.spBreak.summer` a few lines above opens a tag that
    never closes until the next `>`. Getting it right needs comment masking,
    <script>/<style> masking and a real tag scan, i.e. a small HTML parser
    on the path that decides what the model is allowed to see, where its
    next false positive is silent: a token quietly leaves a block's scope
    and the only symptom is prose that no longer cites a figure it should.

    So the declaration is the runtime rule (a dict lookup, which cannot
    misfire), and that parser lives in the TEST instead, where it is checked
    BOTH ways and a disagreement is a named failure:
    test_report_tokens.case_attribute_only_flags_match_where_the_template_
    puts_each_token asserts every flagged token occurs only inside a tag and
    every unflagged one never does. Move this token into running text, or
    flag one that already lives there, and that case fails.
    """
    return bool(TOKENS.get(name, {}).get("attribute_only"))


for _gap_name, _gap_reason in KNOWN_GAPS.items():
    # The contract rides on the token, so validate_gap_answer needs the name
    # and nothing else, and a gap with no shape rule still gets the blank floor.
    _tok(_gap_name, kind="gap", reason=_gap_reason,
         answer_contract=GAP_ANSWER_CONTRACTS.get(_gap_name))


# ---- household / plan / utility identity -----------------------------------
_tok("CLIMATE_ZONE", kind="household_yaml", path="household.climate_zone")
_tok("UTILITY_NAME", kind="household_yaml", path="household.utility")
# NOT a bare household.plan passthrough any more -- see _best_plan(), declared
# with the rest of the plan ranking further down (Python binds the lambda's
# name at call time, so the forward reference is fine and the helper stays
# beside the ranking it gates on).
_tok("BEST_PLAN", kind="derived", get=lambda ctx: _best_plan(ctx, "BEST_PLAN"),
     sources=["private/household.yaml:household.plan",
              "private/household.yaml:household.cca (which provider column ranks)",
              "data/plan_results.csv (the ranking report-template.html asserts)"])
_tok("NEM_STATUS", kind="household_yaml", path="household.nem_version")
_tok("PTO_DATE", kind="household_yaml", path="household.pto_date", fmt="raw")
_tok("SYSTEM_SIZE_KW_DC", kind="household_yaml", path="solar.kw_dc", fmt="num2")
_tok("AC_CEILING_KW", kind="household_yaml", path="solar.kw_ac", fmt="num2")
_tok("PANEL_COUNT", kind="household_yaml", path="solar.module_count", fmt="num0")
_tok("SYSTEM_GROSS_COST", kind="household_yaml", path="solar.install_invoice_usd", fmt="usd0")


def _install_payment_date(ctx):
    raw = hh1("solar.install_paid_date")           # e.g. "2019-12" or a date
    s = str(raw)
    m = re.match(r"^(\d{4})-(\d{1,2})$", s)
    if m:
        yr, mo = int(m.group(1)), int(m.group(2))
        return f"{_MONTH_FULL[mo]} {yr}"
    d = dt.date.fromisoformat(s)
    return f"{_MONTH_FULL[d.month]} {d.day}, {d.year}"


_tok("INSTALL_PAYMENT_DATE", kind="derived", get=_install_payment_date,
     sources=["private/household.yaml:solar.install_paid_date"])


def _generation_provider_short(ctx):
    cca = hh1("household.cca")
    head = re.split(r"\s+[—–-]\s+|\(", cca)[0].strip()
    initials = "".join(w[0] for w in head.split() if w[:1].isupper())
    if not initials:
        raise SystemExit(f"report_tokens: could not derive an acronym from "
                          f"household.cca {cca!r}")
    return initials


_tok("GENERATION_PROVIDER_SHORT", kind="derived", get=_generation_provider_short,
     sources=["private/household.yaml:household.cca"])
_tok("GENERATION_PROVIDER", kind="derived",
     get=lambda ctx: f"{hh1('household.cca')} ({_generation_provider_short(ctx)})",
     sources=["private/household.yaml:household.cca"])


def _other_major_loads(ctx):
    # "vehicles" has no trailing "[]" in its cheatsheet contract path, so it
    # resolves (like cleaning_history) to [the whole list] -- one found node
    # holding every entry, not one node per vehicle.
    lists = _hh_value("vehicles")
    if len(lists) != 1 or not isinstance(lists[0], list):
        raise SystemExit("report_tokens: private/household.yaml:vehicles did not "
                          "resolve to a single list")
    n = len(lists[0])
    return f"{n} EV{'s' if n != 1 else ''}"


_tok("OTHER_MAJOR_LOADS", kind="derived", get=_other_major_loads,
     sources=["private/household.yaml:vehicles"])

_tok("HOME_DESCRIPTION", kind="cited_constant", value="Single-family home",
     source="TECHNICAL.md's stated subject system ('a single-family home in the "
            "SDG&E Coastal climate zone')")

def _as_date(v):
    """household.yaml date fields parse as datetime.date via PyYAML's implicit
    date resolver, but a fabricated/synthetic archive may hand this a plain
    'YYYY-MM-DD' string instead -- accept either."""
    return v if isinstance(v, dt.date) else dt.date.fromisoformat(str(v))


_tok("NEM_EXPIRY_YEAR", kind="derived",
     get=lambda ctx: _as_date(hh1("household.pto_date")).year + 20,
     sources=["private/household.yaml:household.pto_date (+20 yr NEM 2.0 term)"], fmt="year")

def _inverter_description(ctx):
    count, kw_ac = _figures(
        "INVERTER_DESCRIPTION", "what each microinverter is rated at",
        **{"solar.inverter_count": hh1("solar.inverter_count"),
           "solar.kw_ac": hh1("solar.kw_ac")})
    _refuse_if_zero(
        "INVERTER_DESCRIPTION", "what each microinverter is rated at",
        "private/household.yaml:solar.inverter_count", count,
        "there is no inverter count to divide the array's AC rating by")
    return f"{int(count)} × {hh1('solar.inverter_model')}, ~{kw_ac * 1000 / count:.0f} VA each"


_tok("INVERTER_DESCRIPTION", kind="derived", get=_inverter_description,
     sources=["private/household.yaml:solar.inverter_count/inverter_model/kw_ac"])


def _panel_model_watts(ctx):
    kw_dc, modules = _figures(
        "PANEL_MODEL_WATTS", "what each module is rated at",
        **{"solar.kw_dc": hh1("solar.kw_dc"),
           "solar.module_count": hh1("solar.module_count")})
    _refuse_if_zero(
        "PANEL_MODEL_WATTS", "what each module is rated at",
        "private/household.yaml:solar.module_count", modules,
        "there is no module count to divide the array's DC rating by")
    return f"{kw_dc * 1000 / modules:.0f} W"


_tok("PANEL_MODEL_WATTS", kind="derived", get=_panel_model_watts,
     sources=["private/household.yaml:solar.kw_dc/module_count"])


def _size_verification_source(ctx):
    sources = _hh_value("monitoring[].source")
    measures = _hh_value("monitoring[].measures")
    for s, m in zip(sources, measures):
        if "production" in m.lower():
            return f"the {s} device registration"
    raise SystemExit("report_tokens: no monitoring[] entry measures production")


_tok("SIZE_VERIFICATION_SOURCE", kind="derived", get=_size_verification_source,
     sources=["private/household.yaml:monitoring[].source/measures"])


# ---- day-band / TOU-derived tokens -----------------------------------------
_tok("PEAK_WINDOW", kind="derived", get=lambda ctx: _peak_window(),
     sources=["analysis/rates.py:period() (sampled)"])
_tok("CHEAP_WINDOW", kind="derived", get=lambda ctx: _cheap_window(),
     sources=["analysis/rates.py:period() (sampled)"])
_tok("DAYBAND_SEASON_LABEL", kind="derived", get=lambda ctx: _season_label(),
     sources=["analysis/rates.py:SUMMER_MONTHS"])
_tok("DAYBAND_SOP_PRICE", kind="derived", get=lambda ctx: R.allin("S", "sop"),
     sources=["analysis/rates.py:allin('S','sop')"], fmt="cents1")
_tok("DAYBAND_OFFPEAK_PRICE", kind="derived",
     get=lambda ctx: "~" + _cents1(R.allin("S", "off")),
     sources=["analysis/rates.py:allin('S','off')"], dim="¢")
_tok("DAYBAND_ONPEAK_PRICE", kind="derived",
     get=lambda ctx: (lambda lo, hi: f"{round(lo * 100)}–{round(hi * 100)}¢")(
         min(R.allin("S", "on"), R.allin("W", "on")),
         max(R.allin("S", "on"), R.allin("W", "on"))),
     sources=["analysis/rates.py:allin('S'/'W','on')"], dim="¢")
_tok("SUPER_OFF_PEAK_RATE", kind="derived", get=lambda ctx: R.allin("S", "sop"),
     sources=["analysis/rates.py:allin('S','sop')"], fmt="cents1")
_tok("SUMMER_ONPEAK_IMPORT_RATE", kind="derived",
     get=lambda ctx: R.allin("S", "on"),
     sources=["analysis/rates.py:allin('S','on')"], fmt="usd3")
_tok("SUMMER_ONPEAK_EXPORT_RATE", kind="derived",
     get=lambda ctx: R.credit("S", "on"),
     sources=["analysis/rates.py:credit('S','on')"], fmt="usd3")
_tok("RATES_EFFECTIVE_DATE", kind="derived",
     get=lambda ctx: _rates_effective_date().isoformat(),
     sources=["analysis/rates.py module docstring ('effective M/D/YYYY')"])
_tok("BILLED_GENERATION_RATES", kind="derived",
     get=lambda ctx: (f"${R.CEA['S']['on']} on-peak / ${R.CEA['S']['off']} off-peak / "
                       f"${R.CEA['S']['sop']} super-off-peak (summer)"),
     sources=["analysis/rates.py:CEA['S']"], phrase=True)


# ---- report_data.json -------------------------------------------------------
_tok("ANNUAL_IMPORT_KWH", kind="data_json", file="report_data.json",
     path=("totals", "imp"), fmt="num0")
_tok("ANNUAL_EXPORT_KWH", kind="data_json", file="report_data.json",
     path=("totals", "exp"), fmt="num0")


def _annual_production_kwh(ctx):
    rows = _csv_rows("enphase_daily_production.csv")
    for r in rows:
        if r["Date/Time"] == "Total":
            return float(r["Energy Delivered (kWh)"].replace(",", ""))
    raise SystemExit("report_tokens: enphase_daily_production.csv has no 'Total' footer row")


_tok("ANNUAL_PRODUCTION_KWH", kind="derived", get=_annual_production_kwh,
     sources=["data/enphase_daily_production.csv (Total footer row)"], fmt="num0")


def _pvoutput_annual_kwh(ctx):
    return sum(float(r["generated_kwh"]) for r in _csv_rows("pvoutput_daily.csv"))


def _production_agreement_pct(ctx):
    a, b = _annual_production_kwh(ctx), _pvoutput_annual_kwh(ctx)
    avg = (a + b) / 2
    _refuse_if_zero(
        "PRODUCTION_AGREEMENT_PCT", "how closely the two production totals agree",
        "the two production totals' average, (Enphase + PVOutput) / 2", avg,
        "there is no combined production for the two measurements to agree "
        "against")
    return abs(a - b) / avg * 100


_tok("PRODUCTION_SOURCE_COUNT", kind="cited_constant", value=2, fmt="num0",
     source="two production totals are backed by committed artifacts (Enphase CT "
            "meter via data/enphase_daily_production.csv's Total row, PVOutput via "
            "data/pvoutput_daily.csv summed); a third independently-derived series "
            "the hand-authored report also cites is disclosed there as an "
            "unarchived workpaper, not artifact-backed, so it is not counted here")
_tok("PRODUCTION_AGREEMENT_PCT", dim="%", kind="derived",
     get=lambda ctx: f"±{round(_production_agreement_pct(ctx))}%",
     sources=["data/enphase_daily_production.csv", "data/pvoutput_daily.csv"])


def _annual_load_kwh(ctx):
    rd = _json("report_data.json")
    return rd["totals"]["imp"] + (_annual_production_kwh(ctx) - rd["totals"]["exp"])


_tok("ANNUAL_LOAD_KWH", kind="derived", get=lambda ctx: round(_annual_load_kwh(ctx)),
     sources=["data/report_data.json:totals", "data/enphase_daily_production.csv"], fmt="num0")
def _solar_coverage_pct(ctx):
    load = _annual_load_kwh(ctx)
    _refuse_if_zero(
        "SOLAR_COVERAGE_PCT", "what share of the home's load solar covers",
        "this window's annual load, data/report_data.json:totals.imp plus "
        "production minus totals.exp", load,
        "there is no load for solar's production to cover")
    return round(_annual_production_kwh(ctx) / load * 100)


_tok("SOLAR_COVERAGE_PCT", kind="derived", get=_solar_coverage_pct,
     sources=["data/report_data.json:totals", "data/enphase_daily_production.csv"], fmt="pct0")


def _self_consumed_share(ctx):
    p = _annual_production_kwh(ctx)
    e = _json("report_data.json")["totals"]["exp"]
    _refuse_if_zero(
        "SELF_CONSUMED_SHARE", "what share of production was self-consumed",
        "data/enphase_daily_production.csv's Total footer", p,
        "there is no production to divide the self-consumed kWh by")
    return round((p - e) / p * 100)


_tok("SELF_CONSUMED_SHARE", kind="derived", get=_self_consumed_share,
     sources=["data/report_data.json:totals", "data/enphase_daily_production.csv"], fmt="pct0")


def _exported_share(ctx):
    p = _annual_production_kwh(ctx)
    e = _json("report_data.json")["totals"]["exp"]
    _refuse_if_zero(
        "EXPORTED_SHARE", "what share of production was exported",
        "data/enphase_daily_production.csv's Total footer", p,
        "there is no production to divide the exported kWh by")
    return round(e / p * 100)


_tok("EXPORTED_SHARE", kind="derived", get=_exported_share,
     sources=["data/report_data.json:totals", "data/enphase_daily_production.csv"], fmt="pct0")
def _capacity_factor(ctx):
    """The array's output as a share of running at nameplate all year.

    BOTH figures through the gate, S2_VERDICT's reason (issue #131 review
    round 6, finding 2): this f-string checked the nameplate and interpolated
    the production quotient unchecked, so a non-finite Total footer in
    data/enphase_daily_production.csv published "~nan%" -- while
    ANNUAL_PRODUCTION_KWH, the leaf token over that same cell, refused it."""
    production, kw_dc = _figures(
        "CAPACITY_FACTOR", "what fraction of nameplate the array delivers",
        **{"data/enphase_daily_production.csv's annual production":
           _annual_production_kwh(ctx),
           "solar.kw_dc": hh1("solar.kw_dc")})
    _refuse_if_zero(
        "CAPACITY_FACTOR", "what fraction of nameplate the array delivers",
        "private/household.yaml:solar.kw_dc", kw_dc,
        "there is no nameplate capacity to divide the year's production by")
    return f"~{production / (kw_dc * 8760) * 100:.1f}%"


_tok("CAPACITY_FACTOR", kind="derived", get=_capacity_factor,
     sources=["data/enphase_daily_production.csv", "private/household.yaml:solar.kw_dc"],
     dim="%")
def _specific_yield(ctx):
    kw_dc = hh1("solar.kw_dc")
    _refuse_if_zero(
        "SPECIFIC_YIELD", "how many kWh per kW of nameplate the array yielded",
        "private/household.yaml:solar.kw_dc", kw_dc,
        "there is no nameplate capacity to divide the year's production by")
    return round(_annual_production_kwh(ctx) / kw_dc)


_tok("SPECIFIC_YIELD", kind="derived", get=_specific_yield,
     sources=["data/enphase_daily_production.csv", "private/household.yaml:solar.kw_dc"], fmt="num0")

_tok("ONPEAK_IMPORT_SHARE_PCT", kind="derived",
     get=lambda ctx: round(_json("report_data.json")["periods_chart"]["import_share"][
         _json("report_data.json")["periods_chart"]["order"].index("on")] * 100),
     sources=["data/report_data.json:periods_chart"], fmt="num0")
_tok("OFFPEAK_IMPORT_SHARE_PCT", kind="derived",
     get=lambda ctx: round(_json("report_data.json")["periods_chart"]["import_share"][
         _json("report_data.json")["periods_chart"]["order"].index("off")] * 100),
     sources=["data/report_data.json:periods_chart"], fmt="num0")
_tok("SOP_IMPORT_SHARE_PCT", kind="derived",
     get=lambda ctx: round(_json("report_data.json")["periods_chart"]["import_share"][
         _json("report_data.json")["periods_chart"]["order"].index("sop")] * 100),
     sources=["data/report_data.json:periods_chart"], fmt="num0")

def _chart_title_periods(ctx):
    pc = _json("report_data.json")["periods_chart"]
    i = pc["order"].index("on")
    total_cost = sum(pc["import_cost"])
    _refuse_if_zero(
        "CHART_TITLE_PERIODS", "what share of gross import cost happens on-peak",
        "data/report_data.json:periods_chart.import_cost, summed across periods",
        total_cost, "there is no gross import cost to divide the on-peak share by")
    return (f"{round(pc['import_share'][i] * 100)}% of imports happen on-peak, driving "
            f"{round(pc['import_cost'][i] / total_cost * 100)}% of gross import cost")


_tok("CHART_TITLE_PERIODS", phrase=True, kind="derived", get=_chart_title_periods,
     sources=["data/report_data.json:periods_chart"])


def _chart_title_hourly(ctx):
    kws = _json("report_data.json")["onpeak_kw_S"]
    # Every hour, not just the winner: max() over a series containing a nan
    # returns whichever element the comparison chain happens to leave standing,
    # so the WINNER can be finite while the series it was picked out of is not.
    _require_finite("CHART_TITLE_HOURLY", "which hour carries the summer on-peak peak",
                    **{f"onpeak_kw_S_{h}": v for h, v in sorted(kws.items())})
    peak_h, peak_kw = max(kws.items(), key=lambda kv: kv[1])
    return (f"Average demand by hour of day — on-peak ({_peak_window()}) reaches "
            f"{peak_kw:.1f} kW average summer draw at {_hour_label(int(peak_h))}")


_tok("CHART_TITLE_HOURLY", kind="derived", get=_chart_title_hourly,
     sources=["data/report_data.json:onpeak_kw_S"])


def _chart_title_battery(ctx):
    dp = _json("battery_dispatch_policies.json")
    before, after = _figures(
        "CHART_TITLE_BATTERY", "how far a battery moves on-peak imports",
        onpeak_import_kwh=dp["inputs"]["onpeak_import_kwh"],
        onpeak_after_published=dp["pw3"]["onpeak_after_published"])
    return (f"Projected grid import with a battery — on-peak imports fall from "
            f"{before:,} to {after:,} "
            "kWh/yr with one battery")


_tok("CHART_TITLE_BATTERY", kind="derived", get=_chart_title_battery,
     sources=["data/battery_dispatch_policies.json:inputs, pw3"])


def _chart_title_carbon(ctx):
    wm = _json("carbon_fullyear_results.json")["intensity_kg_per_mwh"]["window_means_annual"]
    overnight, midday = _figures(
        "CHART_TITLE_CARBON", "how the two windows' measured carbon intensities compare",
        sop_overnight_00_06=wm["sop_overnight_00_06"],
        solar_midday_10_14=wm["solar_midday_10_14"])
    return (f"Grid carbon by hour (measured) — overnight super-off-peak averages "
            f"{overnight:.0f} kg CO₂/MWh vs {midday:.0f} "
            "at solar midday")


_tok("CHART_TITLE_CARBON", kind="derived", get=_chart_title_carbon,
     sources=["data/carbon_fullyear_results.json:intensity_kg_per_mwh.window_means_annual"])


def _chart_title_spread(ctx):
    ds = _json("tou_spread.json")["delivery_spread"]
    summer, winter = _figures(
        "CHART_TITLE_SPREAD", "how many priced segments the spread rests on",
        summer_n=ds["summer"]["n"], winter_n=ds["winter"]["n"])
    return (f"On-peak minus super-off-peak delivery spread by rate segment — "
            f"{summer} summer and {winter} winter priced segments")


_tok("CHART_TITLE_SPREAD", kind="derived", get=_chart_title_spread,
     sources=["data/tou_spread.json:delivery_spread"])


def _sec9_teaser(ctx):
    # Sessions come from behavior_rebuild.json, NOT deep_results.json (issue
    # #130). Both detectors are committed and they disagree -- 563 vs 573 --
    # because they detect differently: deep_analyses.py gates on a flat
    # kw > 6.5 and drops blocks under 3 kWh, while behavior_rebuild.py
    # subtracts a rolling-percentile baseline and additionally gates on
    # minimum duration AND peak excess. (Stated as the mechanism only to the
    # extent the two sources show it; which detector is closer to truth is
    # not settled here.) Section 9's own body, and every dollar figure
    # downstream of it, use behavior_rebuild's 563, so a teaser sourced from
    # deep_results contradicted the section it introduces.
    #
    # THE ALWAYS-ON FLOOR COMES FROM quiet_night_floor.json, and from nothing
    # else (issue #140). Three artifacts have carried a figure for this one
    # load, and only one of them can back a published number:
    #   - data/extra_results.json:phantom has NO generator, in this repo or in
    #     its history -- extra_results.py lists it in FROZEN_KEYS and copies it
    #     through, saying in its own comment that the methodology has no
    #     record here. A figure that cannot be reproduced cannot be published
    #     (CLAUDE.md section 0).
    #   - data/deep_results.json:phantom does have a live generator, but it
    #     states that load's ENERGY and no price at all. It used to carry one:
    #     its annual kWh times a hardcoded flat $0.20/kWh, against a
    #     $0.375/kWh hour-weighted all-in import rate across the analysis
    #     year, so roughly half the real price of the energy. Issue #172
    #     deleted the field rather than repricing it -- a reprice would have
    #     put a third number on one load. See TECHNICAL.md section 3.5 item 2.
    #   - data/quiet_night_floor.json takes every rate from rates.py and
    #     prices the same load two independent ways that agree to 1.2%.
    # So the floor figures here are that artifact's, resolved through the SAME
    # token formulas sections 0 and 13 render, which is what stops one load
    # from carrying three numbers across three sections again.
    #
    # AND THE COST WEARS THE SAME COVERAGE GATE AS THE ENERGY (issue #140,
    # adversarial pass 2, finding 2). The price-map total is a sum over the
    # interval series the run was given, so its "/yr" is earned through
    # _night_floor_coverage exactly as NIGHT_FLOOR_ANNUAL_KWH's and
    # NIGHT_FLOOR_ANNUAL_COST's are. Half a coverage-aware sentence is worse
    # than none: the first version appended "/yr" unconditionally, so a
    # regenerated partial corpus rendered "4,944 kWh across the 200 nights
    # measured, less than a full year, about $1,730/yr" -- a window-qualified
    # energy figure and a falsely annualized dollar figure in one clause. The
    # window itself is not restated here because the kWh half already states
    # it, immediately before, for the same nights.
    # AND THE SECTION STILL HAS TO STATE A CONCLUSION when the household has
    # no EV (issue #147). This <summary> teaser is section 9's ONLY permitted
    # one-line conclusion -- the section carries no <p class="verdict"> -- and
    # REPORT-REQUIREMENTS.md section 10 calls a section with none a bug. So the EV clause
    # is DROPPED rather than degraded to "not applicable", and the second
    # clause carries the sentence on its own: the overnight floor is measured
    # for every household, from an artifact that knows nothing about EVs, and
    # it is a finding rather than a disclaimer. Six words say the EV rung is
    # empty, in the voice of a result; the floor says what section 9 found.
    covers, _nights, _why = _night_floor_coverage()
    det, _reason = _ev_detection()
    if det is None:
        lead = "no EV charging to shift here"
    else:
        sessions, = _figures(
            "SEC9_TEASER", "how many charging sessions section 9 found",
            ev_sessions=det["sessions"])
        lead = f"{sessions} EV charging sessions detected"
    cost, = _amounts("SEC9_TEASER", "what the always-on overnight floor costs",
                     price_map_usd=_night_floor_pricing()["method_a_price_map"]["total_usd"])
    return (f"{lead}; a quiet-night floor implies a modeled "
            f"{_night_floor_annual_kwh(ctx)}, about ${cost:,.0f}"
            f"{'/yr' if covers else ''}")


_tok("SEC9_TEASER", phrase=True, kind="derived", get=_sec9_teaser,
     sources=["data/behavior_rebuild.json:detection.sessions (or the "
              "not-applicable stub, which drops the clause)",
              "data/quiet_night_floor.json:night_floor (median_kw, nights_total)",
              "data/quiet_night_floor.json:pricing.method_a_price_map.total_usd"])


# The tariff structure this whole report prices "current rates" against. Not
# read from any JSON artifact -- rates.py's own module docstring states it,
# sourced from the actual bills ("EV-TOU-5 delivery + CEA ... generation,
# effective 6/1/2026"), the same bill-verified fact every other "2026 TOU"
# mention already published in this report cites (index.html's own §0 finding
# bullet, §8's more-panels paragraph, and §12's own fixed cadence-caveat
# paragraph all say it in fixed prose). A cited constant, not a derived one,
# for the same reason BATTERY_CHARGE_KW is one: a real number this repo has
# no artifact JSON for, only a citation to an official source (the bills).
_CURRENT_TARIFF_YEAR = 2026


def _a_or_an(n):
    """"a" or "an" before the English word a number like 11.8 is read as
    ("eleven point eight", so "an"). Covers every 0-99 range a percentage
    figure in this report lands in: the only leading number-words that open
    on a vowel SOUND are eight, eleven, eighteen, and eighty through
    eighty-nine -- everything else (including compounds like twenty-eight,
    where "twenty" leads) opens on a consonant."""
    i = int(abs(n))
    return "an" if i == 8 or i in (11, 18) or 80 <= i <= 89 else "a"


def _sec12_teaser(ctx):
    """Report the reproducible event estimate and the archived cadence limit."""
    entry, why = _measured_cleaning()
    if entry is None:
        return (f"What a cleaning recovers on this array is "
                f"{_NOT_DETERMINED_VERDICT}. {why}")
    sc = _cleaning_sanity_check()
    gain, = _figures("SEC12_TEASER", "how much production the cleaning recovered",
                     known_cleaning_gain_pct=sc["known_cleaning_gain_pct"])
    return (f"The {sc['cleaning_date']} study estimates {_a_or_an(gain)} {gain}% "
            "production gain relative to control years. Future cleaning payback "
            "and the best interval remain undetermined; the archived cadence "
            "calculation is not reproduced.")


_tok("SEC12_TEASER", phrase=True, kind="derived", get=_sec12_teaser,
     sources=["data/soiling_results.json:sanity_check_2024_cleaning",
              "private/household.yaml:cleaning_history"])


def _sec13_teaser(ctx):
    """Section 13's <summary> teaser, and the same lesson _sec12_teaser records
    one function above: a teaser that RAISES costs the household every other
    section, because generate_report.run() blocks the write on any non-gap
    token failure.

    The carbon swing this used to state is EV-SCALED -- it prices THIS
    household's mistimed charging at the midday-vs-overnight intensity gap --
    so carbon_fullyear.py publishes it as an explicit not-applicable stub when
    household.has_ev is false (issue #147). Subscripting it there handed
    _figures a dict, which refused, which took the whole report down.

    The GRID-side comparison underneath it is measured for EVERY household:
    intensity_kg_per_mwh.window_means_annual states what a MWh drawn overnight
    costs against one drawn at midday, whoever draws it. So the no-EV teaser
    states that instead -- a real measured finding in kg CO2/MWh rather than
    the kg CO2/yr an absent EV would have saved, and a conclusion rather than
    a disclaimer, which is what REPORT-REQUIREMENTS.md section 10 requires of a <summary>.
    The NEM clause never depended on an EV and is unchanged for everyone."""
    nem = _json("nem3_grandfathering.json")["grandfathering_value_range_usd_per_yr"]
    carbon = _json("carbon_fullyear_results.json")
    swing = carbon["footprints_kg_co2_per_yr"]["detail"][
        "midday_cleaner_than_overnight_by"]
    low, high = _amounts("SEC13_TEASER", "what NEM 2.0 grandfathering is worth",
                         grandfathering_low=nem["low"], grandfathering_high=nem["high"])
    applies, _reason = _applicability(swing)
    if not applies:
        windows = carbon["intensity_kg_per_mwh"]["window_means_annual"]
        night, midday = _quantities(
            "SEC13_TEASER", "how much dirtier overnight grid power is than midday",
            sop_overnight_00_06=windows["sop_overnight_00_06"],
            solar_midday_10_14=windows["solar_midday_10_14"])
        return (f"Modeled {_settlement_label()}NEM 2.0 value is ${low:,.0f}–{high:,.0f}/yr; overnight grid power "
                f"runs {night - midday:,.0f} kg CO₂/MWh dirtier than midday")
    swing, = _figures("SEC13_TEASER", "how much dirtier overnight grid power is",
                      midday_cleaner_than_overnight_by=swing)
    return (f"Modeled {_settlement_label()}NEM 2.0 value is ${low:,.0f}–{high:,.0f}/yr; overnight grid "
            f"power runs {swing:.0f} kg CO₂/yr dirtier than midday for the same load")


_tok("SEC13_TEASER", phrase=True, kind="derived", get=_sec13_teaser,
     sources=["data/nem3_grandfathering.json",
              "data/carbon_fullyear_results.json:footprints_kg_co2_per_yr.detail."
              "midday_cleaner_than_overnight_by (EV-scaled; a not-applicable stub "
              "with no EV)",
              "data/carbon_fullyear_results.json:intensity_kg_per_mwh."
              "window_means_annual (grid-measured, every household)"])


# ---- bottom line / bills ----------------------------------------------------
# A YEAR'S ELECTRIC BILL IS NOT A STRUCTURALLY NON-NEGATIVE QUANTITY, so both
# of these take the signed formatter (issue #131 review round 5, part B's
# sweep). The round-4 rule read "a purchase price, a billed total, a kWh
# count" as the unsigned class, and a billed total does not belong in that
# list: under NEM a heavily over-producing household settles a year in CREDIT,
# and `f"${-412:,.0f}"` puts the minus inside the sigil. usd0_signed renders
# every non-negative value identically, so this house's own figures do not
# move. The same reasoning moves the four plan totals and the modeled annual
# below -- every one of them is a net-of-export bill, not a price.
_tok("ACTUAL_ANNUAL_BILL", kind="data_json", file="behavior_rebuild.json",
     path=("baseline", "actual_billed"), fmt="usd0_signed")
_tok("ACTUAL_MONTHLY_BILL", kind="derived",
     get=lambda ctx: _json("behavior_rebuild.json")["baseline"]["actual_billed"] / 12,
     sources=["data/behavior_rebuild.json:baseline.actual_billed"], fmt="usd0_signed")
_tok("ANALYSIS_DAYS", kind="data_json", file="behavior_rebuild.json",
     path=("window", "days"), fmt="num0")
_tok("ANALYSIS_START_DATE", kind="derived",
     get=lambda ctx: _json("behavior_rebuild.json")["window"]["start"].split(" ")[0],
     sources=["data/behavior_rebuild.json:window.start"])
_tok("ANALYSIS_END_DATE", kind="derived",
     get=lambda ctx: _json("behavior_rebuild.json")["window"]["end"].split(" ")[0],
     sources=["data/behavior_rebuild.json:window.end"])


def _analysis_window_short(ctx):
    w = _json("behavior_rebuild.json")["window"]
    s = dt.date.fromisoformat(w["start"].split(" ")[0])
    e = dt.date.fromisoformat(w["end"].split(" ")[0])
    return f"{_MONTH_ABBR[s.month]} {s.year} – {_MONTH_ABBR[e.month]} {e.year}"


_tok("ANALYSIS_WINDOW_SHORT", kind="derived", get=_analysis_window_short,
     sources=["data/behavior_rebuild.json:window"])
# The date is the day the page was generated; the build is filled in AFTER the
# page is written, by analysis/stamp_report_version.py (issue #251) -- a
# fingerprint of the finished page cannot be known while the page is still
# being filled, so the token deliberately renders the "unstamped" placeholder
# that the stamper replaces.
_tok("REPORT_VERSION", kind="derived",
     get=lambda ctx: f"{dt.date.today().isoformat()} · build unstamped",
     sources=["system clock at generation time",
              "content fingerprint applied by analysis/stamp_report_version.py"])

_tok("BEHAVIOR_MODEL_SCRIPT", kind="cited_constant", value="analysis/behavior_rebuild.py",
     source="the generator that writes data/behavior_rebuild.json")
_tok("DISPATCH_SCRIPT", kind="cited_constant", value="analysis/battery_dispatch_policies.py",
     source="the generator that writes data/battery_dispatch_policies.json")
_tok("CARBON_SCRIPT", kind="cited_constant", value="analysis/carbon_fullyear.py",
     source="the generator that writes data/carbon_fullyear_results.json")
_tok("LIFETIME_SCRIPT", kind="cited_constant", value="analysis/lifetime_payback.py",
     source="the generator that writes data/lifetime_payback.json")
_tok("SOILING_SCRIPT", kind="cited_constant", value="analysis/soiling_analysis.py",
     source="the generator that writes data/soiling_results.json")
_tok("BILLING_MODEL_SCRIPT", kind="cited_constant", value="analysis/rates.py",
     source="the canonical bill_nem netting engine every absolute dollar in this "
            "report is validated against")


def _bill_count_and_period_count(ctx):
    rows = _csv_rows("electric_bill_summary.csv")
    periods = len(rows)
    # A PDF statement occasionally splits into two billing periods at a
    # mid-cycle rate change (CLAUDE.md 1: "one PDF can contain multiple billing
    # periods"); the split leaves a short stub period behind. A normal SDG&E
    # monthly cycle runs ~28-32 days, so any period under 15 days is treated as
    # a stub half of a statement rather than a statement of its own.
    stubs = sum(1 for r in rows if float(r["days"]) < 15)
    return periods, periods - stubs


_tok("BILLING_PERIOD_COUNT", kind="derived",
     get=lambda ctx: _bill_count_and_period_count(ctx)[0],
     sources=["data/electric_bill_summary.csv"], fmt="num0")
_tok("BILL_COUNT", kind="derived",
     get=lambda ctx: _bill_count_and_period_count(ctx)[1],
     sources=["data/electric_bill_summary.csv"], fmt="num0")


# ---- the free behavior fix's two compliance rungs -------------------------
def _shift_scenario(key):
    """(node, reason) for one of behavior_rebuild.json's shift scenarios.

    Scenarios a and b are the EV-ONLY rungs of the ladder, and
    behavior_rebuild.py replaces both of them with the same explicit
    not-applicable stub it writes over the detection block when the intake
    says household.has_ev is false (see _ev_detection, and the generator's own
    "the EV rungs ... are not applicable" note). The stub carries a `reason`
    and no `saved` field at all, so every reader of one has to branch.
    Scenarios c and d always carry real figures: they are house-load shifts,
    sitting on top of the EV shift where there is one and standing alone where
    there is not."""
    node = _json("behavior_rebuild.json")["scenarios"][key]
    applies, reason = _applicability(node)
    return (node if applies else None), reason


def _shift_scenario_saving(key, fmt):
    """One scenario's `saved` figure, or the artifact's own "no EV here".

    A LEAF TOKEN CANNOT BRANCH (issue #147), which is why these two stopped
    being kind="data_json". Declared as leaves they dug scenarios.<key>.saved
    out of a stub that has no such field; resolve_all() failed, and
    generate_report.py -- which blocks the whole write on any non-gap token
    failure -- gave a household with no EV no index.html at all. Same
    treatment the six section-9 EV tokens got: render behavior_rebuild.py's
    OWN stated reason rather than withholding fifteen unrelated sections over
    a rung this household does not have.

    THE FORMATTER IS CALLED, NOT DECLARED as the token's `fmt`. Declaring it
    would put resolve_token's finiteness gate in front of a value that is now
    sometimes a sentence, and no numeric format spec has anything honest to
    render for one. Calling it here keeps the figure's own refusal
    (_no_sign_for_a_non_number) exactly where it was, on exactly the branch
    that produces a figure."""
    node, reason = _shift_scenario(key)
    return _does_not_apply(reason) if node is None else fmt(node["saved"])


# BARE, NOT TILDE (issue #136): both scenarios read behavior_rebuild.json's
# `saved` at the same cents precision and round to the same whole-dollar
# baseline every other currency figure in this report uses -- see the "~"
# rule above _usd0_tilde. EV_FIX_SAVINGS_100 used to carry usd0_tilde_signed
# while its sibling below carried plain usd0_signed, hedging one half of one
# sentence ("(~$1,221 / $1,009)") with no rounding difference behind it.
_tok("EV_FIX_SAVINGS_100", kind="derived",
     get=lambda ctx: _shift_scenario_saving("a", _usd0_signed),
     sources=["data/behavior_rebuild.json:scenarios.a (saved, or the "
              "not-applicable stub's reason)"], dim="$")
_tok("EV_FIX_SAVINGS_80", kind="derived",
     get=lambda ctx: _shift_scenario_saving("b", _usd0_signed),
     sources=["data/behavior_rebuild.json:scenarios.b (saved, or the "
              "not-applicable stub's reason)"], dim="$")

# BARE (issue #136): the published policy's pw3 save is already a whole-dollar figure in the
# artifact, so usd0_signed's display rounding loses nothing beyond this
# report's baseline currency precision -- see the "~" rule above
# _usd0_tilde. index.html once hand-typed a "~" beside this token's render in
# one prose site while every other occurrence rendered it bare; the token
# itself was never the source of that "~" and stays bare here.
# DERIVED RATHER THAN LEAF READS, FOR ONE REASON: THE POLICY NAME IS DATA
# (issue #240). battery_dispatch_policies.json carries a block per dispatch
# policy it ran and a `published_policy` key naming the one the report's figures
# come from. These five tokens read that key and then the block it names, so
# adopting a different dispatch moves every one of them together, from the
# generator's own constant, with no token here to forget. A hardcoded "greedy"
# in each path is what this repo had before, and it is exactly the shape that
# publishes a sensitivity as a headline the day the published policy changes.
def _published_policy():
    """The policy key every published battery figure is drawn from."""
    return _dig(_json("battery_dispatch_policies.json"), ("published_policy",))


def _published_dispatch(config, field):
    return _dig(_json("battery_dispatch_policies.json"),
                (config, _published_policy(), field))


_tok("BATTERY_SAVINGS_PRICE_AWARE", kind="derived", fmt="usd0_signed",
     get=lambda ctx: _published_dispatch("pw3", "save"),
     sources=["data/battery_dispatch_policies.json:pw3.<published_policy>.save"])
_tok("BATTERY_SAVINGS_EVENING_ONLY", kind="data_json", file="battery_dispatch_policies.json",
     path=("pw3", "evening", "save"), fmt="usd0_signed")
_tok("BATTERY_EXP_SAVINGS_PRICE_AWARE", kind="derived", fmt="usd0_signed",
     get=lambda ctx: _published_dispatch("pw3x", "save"),
     sources=["data/battery_dispatch_policies.json:pw3x.<published_policy>.save"])
_tok("KWH_SERVED_PRICE_AWARE", kind="derived", fmt="num0",
     get=lambda ctx: _published_dispatch("pw3", "kwh_served"),
     sources=["data/battery_dispatch_policies.json:pw3.<published_policy>.kwh_served"])
_tok("KWH_SERVED_EXP", kind="derived", fmt="num0",
     get=lambda ctx: _published_dispatch("pw3x", "kwh_served"),
     sources=["data/battery_dispatch_policies.json:pw3x.<published_policy>.kwh_served"])
_tok("CYCLES_PER_DAY", kind="derived", fmt="num2",
     get=lambda ctx: _published_dispatch("pw3", "cycles_per_day"),
     sources=["data/battery_dispatch_policies.json:pw3.<published_policy>.cycles_per_day"])
# WHAT A STORED kWh COSTS IS MEASURED OFF THE DISPATCH, NOT CITED (issue #189).
#
# These three read battery_dispatch_policies.py's stored_kwh_cost block, which
# prices the price-aware run's OWN charging intervals -- the reduction in its
# export series and the rise in its import series -- through the settlement test
# rates.bill_nem_monthly() applies. They were cited constants until #189, and the
# constant was wrong in the way this repo keeps getting wrong: it priced a forgone
# export at rates.credit(), the SURPLUS end of the export bracket, when every one
# of this window's super-off-peak buckets is net-IMPORT and a super-off-peak export
# therefore cancels an import and settles at rates.energy(), the NETTING end. Same
# bracket as EXPORT_VALUE_SURPLUS_BOUND / EXPORT_VALUE_NETTING_BOUND above, and the
# netting end is energy() and NOT allin() under the current model convention:
# an export does not reduce the gross-import channel used for NBC. The tariff
# uses consumption net of exports within each metered interval; reconciling
# that requirement with the meter channels remains open.
#
# WHAT STORED_KWH_COST_SOLAR IS AVERAGED OVER, because the name invites a narrower
# reading than the figure. Solar surplus on this tariff is not a super-off-peak
# phenomenon: the run charges 335 kWh from midday super-off-peak surplus at 11.7c
# and another 369 kWh from OFF-PEAK and ON-PEAK surplus -- the 6-10h and 14-16h
# shoulders, and summer evenings when the sun is still up inside the 16-21h window
# -- whose forgone exports are worth 53.5c and 79.5c delivered. This token is the
# surplus-WEIGHTED average over every kWh the run charged from solar, which is the
# only figure entitled to be called the price of stored solar; quoting the midday
# cell for it would be the same one-end-of-the-range error one level up. A sentence
# that means the midday cell alone must say so and cite it, and the cell is
# published at stored_kwh_cost.solar_surplus.by_period.sop.cost_per_kwh_delivered.
_tok("STORED_KWH_COST_SOLAR", kind="data_json", file="battery_dispatch_policies.json",
     path=("stored_kwh_cost", "solar_surplus", "cost_per_kwh_delivered"), fmt="cents1")
_tok("STORED_KWH_COST_GRID", kind="data_json", file="battery_dispatch_policies.json",
     path=("stored_kwh_cost", "grid_topup", "cost_per_kwh_delivered"), fmt="cents1")
# The MIDDAY cell alone, which is what section 6's own sentence is about ("when it
# comes from midday solar surplus"). It is 47.6% of the surplus this dispatch
# stores, so it is NOT interchangeable with STORED_KWH_COST_SOLAR above: quoting
# this one as the cost of stored solar is the same one-end-of-the-range error
# issue #189 exists to close, one level up. Section 6 uses both, and says which
# is which.
_tok("STORED_KWH_COST_SOLAR_MIDDAY", kind="data_json", file="battery_dispatch_policies.json",
     path=("stored_kwh_cost", "solar_surplus", "by_period", "sop",
           "cost_per_kwh_delivered"), fmt="cents1")
# Derived rather than data_json because the artifact stores the share as a
# FRACTION (0.4758) and pct1 formats a number already in percent -- pointing the
# formatter straight at the fraction would publish "0.5%".
_tok("STORED_KWH_MIDDAY_SHARE", kind="derived", fmt="pct1",
     # Through _dig(), not raw subscripts: solar_surplus.by_period deliberately
     # omits any period the dispatch never charged in, so a household whose
     # battery stores no super-off-peak surplus would get a bare KeyError here
     # while the two sibling tokens on this same path get _dig()'s named refusal.
     get=lambda ctx: 100 * _dig(
         _json("battery_dispatch_policies.json"),
         ("stored_kwh_cost", "solar_surplus", "by_period", "sop",
          "share_of_surplus_kwh")),
     sources=["data/battery_dispatch_policies.json:stored_kwh_cost.solar_surplus."
              "by_period.sop.share_of_surplus_kwh (a fraction; rendered as percent)"])

# TILDE KEPT, DECIDED UNDER THE #136 RULE (fix round 2, reviewer finding 2):
# packages.MID/HIGH.cost are analysis/package_results.py's PW3_COST=14500 and
# HIGH_COST=PW3_COST+EXPANSION_COST, both cited to research/battery-research-
# notes.md's own pre-quote market table -- "Tesla Powerwall 3 | ... | Est.
# installed: ~$13,000-16,500 (unit ~$9.3-10.5k)", explicitly labeled "typical
# installed prices (2026, pre-quote estimates)", not this repo's own
# computation. usd0_tilde performs no ADDITIONAL rounding here (14500 is
# already whole-hundreds; formatting it loses nothing past the report's
# baseline) -- unlike FIRST_YEAR_VALUE/SOLAR_ANNUAL_VALUE, whose rounding
# happens in the token's own code. The coarseness these two tokens disclose
# lives one step further upstream, in the CONSTANT'S OWN PROVENANCE: a
# quoted-price estimate research pulled from a market range and rounded to a
# round number before it ever reached this file, not something a real quote
# would reproduce to the dollar. The "~" rule above _usd0_tilde covers this
# as a second legitimate case for exactly that reason -- see its own text.
_tok("BATTERY_COST", kind="data_json", file="package_results.json",
     path=("packages", "MID", "cost"), fmt="usd0_tilde")
_tok("BATTERY_EXPANDED_COST", kind="data_json", file="package_results.json",
     path=("packages", "HIGH", "cost"), fmt="usd0_tilde")


def _battery_sim_row(name):
    for row in _json("battery_sim.json"):
        if row["config"] == name:
            return row
    raise SystemExit(f"report_tokens: no battery_sim.json row named {name!r}")


_tok("BATTERY_MODEL", kind="cited_constant", value="Tesla Powerwall 3 (PW3)",
     source="analysis/battery_dispatch_policies.py module docstring / TECHNICAL.md "
            "section 6 (the shipping 13.5 kWh / 11.5 kW config); matches "
            "data/battery_sim.json's '1x Tesla Powerwall 3' row")
_tok("BATTERY_EXPANDED_MODEL", kind="cited_constant", value="PW3 + Expansion",
     source="analysis/battery_dispatch_policies.py module docstring / TECHNICAL.md "
            "section 6 (the shipping 27 kWh / 11.5 kW config); matches "
            "data/battery_sim.json's 'PW3 + 1 Expansion' row")
_tok("BATTERY_KWH", kind="derived",
     get=lambda ctx: _battery_sim_row("1x Tesla Powerwall 3")["usable_kwh"],
     sources=["data/battery_sim.json"], fmt="num1")
_tok("BATTERY_KW", kind="derived",
     get=lambda ctx: _battery_sim_row("1x Tesla Powerwall 3")["power_kw"],
     sources=["data/battery_sim.json"], fmt="num1")
_tok("BATTERY_EXPANDED_KWH", kind="derived",
     get=lambda ctx: _battery_sim_row("PW3 + 1 Expansion")["usable_kwh"],
     sources=["data/battery_sim.json"], fmt="num0")
_tok("BATTERY_CHARGE_KW", kind="cited_constant", value=5.0, fmt="num1",
     source="analysis/battery_dispatch_policies.py's CHARGE_KW constant (issue #40: "
            "the bare PW3 unit's nameplate CHARGE power, distinct from its 11.5 kW "
            "DISCHARGE rating in BATTERY_KW); data/battery_sim.json has no charge_kw "
            "field to derive this from, so it is cited directly from the source module")
_tok("BATTERY_EXPANDED_CHARGE_KW", kind="cited_constant", value=8.0, fmt="num1",
     source="analysis/battery_dispatch_policies.py's CHARGE_KW_WITH_EXPANSION constant "
            "(issue #40: the PW3 + Expansion config's nameplate CHARGE power; discharge "
            "stays 11.5 kW same as the bare unit, see BATTERY_EXPANDED_MODEL)")
_tok("BATTERY_SAVINGS_BASE", kind="derived",
     get=lambda ctx: _battery_sim_row("1x Tesla Powerwall 3")["net_annual_savings"],
     sources=["data/battery_sim.json"], fmt="usd0_signed")


def _payback_range(ctx):
    """The section 0 card's battery-alone payback span.

    Through _battery_alone -- the SHARED resolver, not a second reading of the
    same package. This token read packages.MID's two payback fields directly
    and sorted them, so it bypassed every consistency check the verdict beside
    it goes through: with a negative battery-alone saving the card printed the
    cost divided by that loss as though it were a length of time, and a card
    reading "~-290.0–6.2 yr" sat a few pixels above a verdict saying the
    battery does not repay (issue #131 review round 4, finding 6).

    It spans the paybacks that EXIST. The two scenarios behind them are the
    battery before and after the free EV-charging fix (see _battery_alone),
    which is what the card's own label describes and why a difference between
    them is the point of printing a span rather than a figure -- but a
    scenario whose saving is not positive contributes no payback at all, and
    the card falls back to naming the one that does.

    IT ALSO READS THE VERDICT'S OWN FLAG, not just the surviving quotients.
    Gating on `quotable` alone put the card back in the state finding 6
    described, one household along: the pair (+$2,328 before the free EV fix,
    -$50 after it) leaves the PRE-fix payback quotable, so the card printed
    "6.2 yr" while the verdict a few pixels above it -- correctly, off the
    post-fix scenario every package is built on -- read "does not repay its
    own cost" (issue #131 review round 5, finding 3). A payback the battery
    does not have is a payback the card must not assert, and whether it has
    one is _battery_alone's decision, made once, on the post-fix scenario.
    `quotable` stays in the test beside it, not because a household can fail
    only that half -- _battery_alone refuses a repaying battery with no
    quotable payback before it ever returns -- but so the emptiness cannot
    reach _payback_span's min() as a ValueError if that ever stops holding.

    The refusal left is a battery the report does not say repays. report-
    template.html's card asserts a payback in fixed markup this module cannot
    reach ("Battery-alone payback with price-aware dispatch"), so there is no
    string to render into it that makes the page true -- the same shape as
    _best_plan's chrome gate, and it goes away the same day that card is made
    conditional."""
    repays, post, _pb_post, quotable = _battery_alone("BATTERY_PAYBACK_RANGE")
    mid = _json("package_results.json")["packages"]["MID"]
    _claim("BATTERY_PAYBACK_RANGE", "how long the battery takes to repay its own cost",
           SUPPORTED if repays and quotable else NOT_DETERMINED,
           "data/package_results.json:packages.MID reports battery-alone savings of " +
           ", ".join(f"{k}={mid[k]!r}/yr" for k, _pb, _lab in _MID_BATTERY_SCENARIOS) +
           f", and the scenario the report's verdicts are written on -- "
           f"battery_alone_post_ev_fix_yr, at {post!r}/yr -- does not repay the battery",
           unsettled="report-template.html's section 0 card asserts a battery-alone "
                     "payback as fixed markup no token can reach, so no value rendered "
                     "into this slot makes the page true")
    return f"{_payback_span(quotable)} yr"


_tok("BATTERY_PAYBACK_RANGE", kind="derived", get=_payback_range,
     sources=["data/package_results.json:packages.MID"])


def _payback_evening_only(ctx):
    """The OTHER half of section 0's payback card: the same battery on an
    evening-only dispatch schedule.

    report-template.html renders the two into one label -- "Battery-alone
    payback with price-aware dispatch ({{BATTERY_PAYBACK_EVENING_ONLY}}
    evening-only)" -- so they are one card making one claim, and round four
    guarded exactly one of them. This one stayed a bare data_json read with
    no check of any kind, which is how "8.4 yr" and "nan yr" were the same
    code path (issue #131 review round 5, finding 5).

    RELATIONSHIP: ONE DERIVED FROM THE OTHER, and traceable the same way
    _battery_alone's paybacks are. analysis/package_results.py writes this
    field as `round(packages.MID.cost / evening, 1)` where `evening` is
    data/battery_dispatch_policies.json's pw3.evening.save -- so all three
    numbers are committed and the division is checkable to the twentieth of a
    year its own rounding moves it.

    It is REFUSED rather than inverted at a non-positive saving for the same
    reason BATTERY_PAYBACK_RANGE is: the card's label asserts a payback in
    fixed markup no token can reach, and a cost divided by a loss is not a
    length of time.
    """
    mid = _json("package_results.json")["packages"]["MID"]
    cost, pb = mid["cost"], mid["battery_alone_payback_evening_only_yr"]
    save = _json("battery_dispatch_policies.json")["pw3"]["evening"]["save"]
    token = "BATTERY_PAYBACK_EVENING_ONLY"
    subject = "how long the battery takes to repay on an evening-only schedule"
    _claim(token, subject,
           SUPPORTED if _finite(cost, save, pb) and cost > 0 and save > 0 and pb > 0
           else NOT_DETERMINED,
           f"data/package_results.json:packages.MID pairs a cost of {cost!r} with an "
           f"evening-only payback of {pb!r} yr, against a pw3.evening.save of {save!r}"
           "/yr in data/battery_dispatch_policies.json -- a payback needs a positive, "
           "finite cost and a positive, finite saving to be a length of time",
           unsettled="report-template.html's section 0 card names an evening-only "
                     "payback in fixed markup no token can reach, so no value rendered "
                     "into this slot makes the page true")
    _require_derived(
        token, subject, cost / save, pb, _TENTH_YEAR_ROUNDING,
        f"data/package_results.json:packages.MID divides its {cost!r} cost by the "
        f"{save!r}/yr evening-only saving in data/battery_dispatch_policies.json:"
        f"pw3.evening.save to {cost / save:.4f} yr, but reports "
        f"battery_alone_payback_evening_only_yr as {pb!r} -- more than rounding apart, "
        "so the two artifacts were composed from different runs")
    return pb


_tok("BATTERY_PAYBACK_EVENING_ONLY", kind="derived", get=_payback_evening_only,
     sources=["data/package_results.json:packages.MID",
              "data/battery_dispatch_policies.json:pw3.evening.save"], fmt="yr1")


def _battery_marginal_savings(ctx):
    """The battery's OWN annual saving, as the report states it.

    THE POST-EV-FIX SCENARIO, through _battery_alone -- not a second read of
    packages.MID. This token used to read battery_alone_yr, the battery on the
    UNSHIFTED baseline, while section 7's verdict had been re-based onto
    battery_alone_post_ev_fix_yr, the battery after the free fix. Two figures
    for one purchase, in one document: on the committed archive they read
    $2,328 and $2,238, and on a household whose battery value is mostly EV
    arbitrage the free fix already captures (+$2,328 before, -$50 after) they
    read a healthy saving and a loss. Round four's sign gate used to catch
    that pair by aborting; removing the gate -- correctly, since the two are
    DIFFERENT SCENARIOS and neither constrains the other -- left the mismatch
    with nothing behind it (issue #131 review round 5, finding 10).

    The fix is not another gate. Two scenarios cannot be made to agree, so the
    report quotes ONE of them, and it is the one every package, every payback
    and both battery verdicts are already built on: the saving that coexists
    with the behavior fix section 7 recommends first. CLAUDE.md section 3 is
    the rule -- when a figure is re-based, every instance moves -- and this
    was the instance left behind.

    Going through _battery_alone rather than re-reading the field is what
    makes that structural: the sentence and the figure now come out of one
    call, so a future re-basing cannot move one without the other.
    """
    _repays, post, _pb_post, _quotable = _battery_alone("BATTERY_MARGINAL_SAVINGS")
    return post


# A MODELED SAVING, so usd0_signed: the battery-alone figure is
# `b_sh - b2`, the battery billed against the EV-shifted year, and comes back
# negative on any household the battery costs money, which fmt="usd0"
# rendered as "$-120" (issue #131 review round 4, finding 8). Identical
# output at every non-negative value. Every sibling below is the same class of
# figure and takes the same formatter -- a modeled saving, a value, an NPV, an
# overlap deduction: quantities whose sign the artifact decides, not the
# schema.
#
# BARE, NOT TILDE (issue #136): no rounding here goes past this report's
# whole-dollar baseline -- see the "~" rule above _usd0_tilde. Its value
# coincides with BATTERY_SAVINGS_PRICE_AWARE's on this household's data, but
# the two price DIFFERENT scenarios (this one is post-EV-fix, that one is
# not) and are judged on the rule independently rather than made to match
# because their numbers happen to agree here. report-template.html's item-4
# reference-voice example once hand-typed a "~" in front of this token; moved
# out (dropped, since bare is what the rule calls for) rather than into the
# token.
_tok("BATTERY_MARGINAL_SAVINGS", kind="derived", get=_battery_marginal_savings,
     sources=["data/package_results.json:packages.MID.battery_alone_post_ev_fix_yr"],
     fmt="usd0_signed")

def _endurance(token, config):
    """A backup-endurance token's "336 h (p10 90 h)" pair, both hours checked.

    The pair used to be interpolated straight out of the artifact, so a nan
    median published "nan h (p10 90 h)" as an outage-endurance figure a reader
    would plan around (issue #131 review round 5, part B's sweep)."""
    e = _json("backup_endurance.json")[config]
    median, p10 = _figures(token, f"how long the battery runs {config} loads",
                           **{f"{config}_median_h": e["median_h"],
                              f"{config}_p10_h": e["p10_h"]})
    return f"{median} h (p10 {p10} h)"


_tok("ENDURANCE_ESSENTIALS", kind="derived",
     get=lambda ctx: _endurance("ENDURANCE_ESSENTIALS", "PW3|t1"),
     sources=["data/backup_endurance.json:'PW3|t1'"])
_tok("ENDURANCE_HOUSE", kind="derived",
     get=lambda ctx: _endurance("ENDURANCE_HOUSE", "PW3|t2"),
     sources=["data/backup_endurance.json:'PW3|t2'"])
_tok("ESSENTIALS_KWH_DAY", kind="cited_constant", value=17, fmt="num0",
     source="analysis/battery_backup_sims.py's essentials tier cap (t1 = "
            "min(load, 0.7 kW) -> 0.7 x 24h = 16.8 kWh/day, rounds to 17); "
            "data/backup_endurance.json stores the resulting endurance HOURS per "
            "config but not this input cap as its own field")


def _house_kwh_day(ctx):
    # A lighter-weight, fully committed-artifact derivation than re-running
    # battery_backup_sims.py's own SAM-8760 "nonev" heuristic (which needs the
    # private hourly archive and isn't packaged as an importable function):
    # whole-home load minus the year's total detected EV energy, per day.
    # This runs ~2 kWh/day (~4%) below the hand-authored report's own
    # SAM-8760-hourly-heuristic figure (44 vs 46) -- both are legitimate,
    # differently-scoped measurements of the same quantity; the gap is the
    # daily-average-vs-hourly-heuristic methodology difference, not an error.
    #
    # A HOUSEHOLD WITH NO EV HAS A CORRECT ANSWER HERE, and it is this same
    # arithmetic with the subtraction at zero (issue #147): whole-home load
    # per day. behavior_rebuild.py's not-applicable stub carries no
    # ev_kwh_total to subtract, so the figure used to fail rather than render
    # the number that was always available. What the column is CALLED changes
    # with it -- "House minus EV" asserts an EV -- and that is
    # HOUSE_LOAD_COLUMN_HEADER's job below, so this token stays a number and
    # never a not-applicable sentence: it lands in a <thead> cell, where
    # prose has nowhere to go.
    load = _annual_load_kwh(ctx)
    det, _reason = _ev_detection()
    ev = 0.0 if det is None else det["ev_kwh_total"]
    days = _json("behavior_rebuild.json")["window"]["days"]
    _refuse_if_zero(
        "HOUSE_KWH_DAY", "what the whole-home load averages per day",
        "data/behavior_rebuild.json:window.days", days,
        "there is no window length to divide the load by")
    return round((load - ev) / days)


_tok("HOUSE_KWH_DAY", kind="derived", get=_house_kwh_day,
     sources=["data/report_data.json", "data/enphase_daily_production.csv",
              "data/behavior_rebuild.json:detection.ev_kwh_total (zero where the "
              "detection block is a not-applicable stub)"], fmt="num0")


def _house_load_column_header(ctx):
    """The whole second load column heading of the outage-endurance table --
    the label AND the figure, because the two cannot be separated honestly.

    THE TEMPLATE USED TO OWN THE LABEL: it hardcoded "House minus EV
    (~{{HOUSE_KWH_DAY}} kWh/d)". On a household with no EV that heading is a
    false claim standing over a correct number -- there is nothing being
    subtracted and no EV to subtract -- and no value HOUSE_KWH_DAY could
    render would fix it, because the falsehood is in the words beside it
    (issue #147). This is issue #129's rule applied to a heading: the token
    owns every word and every sigil of what it states, and the template
    contributes none of them.

    Both readings name the same tier battery_backup_sims.py simulates -- the
    whole house less whatever the EV drew -- so the EV household's heading is
    unchanged, to the character."""
    kwh = _num0(_house_kwh_day(ctx))
    det, _reason = _ev_detection()
    label = "Whole-home load" if det is None else "House minus EV"
    return f"{label} (~{kwh} kWh/d)"


_tok("HOUSE_LOAD_COLUMN_HEADER", kind="derived", get=_house_load_column_header,
     sources=["data/report_data.json", "data/enphase_daily_production.csv",
              "data/behavior_rebuild.json:detection (ev_kwh_total, or the "
              "not-applicable stub that renames the column)"])

_tok("DISCOUNT_RATE", kind="data_json", file="tou_spread.json",
     path=("battery", "discount"), fmt="pct0")


def _pct0_from_fraction(v):
    return f"{round(_numeric('pct0_frac', v) * 100)}%"


FORMATTERS["pct0_frac"] = _pct0_from_fraction
TOKENS["DISCOUNT_RATE"]["fmt"] = "pct0_frac"

_tok("ESCALATION_HISTORICAL", kind="cited_constant", value=8, fmt="pct0",
     source="one of the four escalation rungs battery_dispatch_policies.json's "
            "escalation_published_pw3_post_behavior tests (3/5/8/12%). It is an "
            "ASSUMED rung, not a measured rate, and no artifact derives it: "
            "data/tou_spread.json's delivery_cell_escalation records the "
            "household's own per-cell delivery trends, and its delivery_spread "
            "verdicts say whether the bills establish growth in the price gap "
            "this rung scales")


def _escalation_rung(key):
    rungs = _json("battery_dispatch_policies.json")["escalation_published_pw3_post_behavior"]
    if key not in rungs:
        raise SystemExit(f"report_tokens: escalation rung {key!r} not present in "
                          "battery_dispatch_policies.json:escalation_published_pw3_post_behavior")
    return rungs[key]


_tok("PAYBACK_AT_HISTORICAL_ESCALATION", kind="derived",
     get=lambda ctx: _escalation_rung("8%")["payback"],
     sources=["data/battery_dispatch_policies.json:escalation_published_pw3_post_behavior['8%']"],
     fmt="yr1")
_tok("NPV_AT_HISTORICAL_ESCALATION", kind="derived",
     # usd0_plus, not an inline "+$": npv10 is a discounted net present
     # value and goes negative on any escalation rung that does not carry the
     # pack, which the hardcoded plus rendered as "+$-3,000".
     get=lambda ctx: _escalation_rung('8%')['npv10'], fmt="usd0_plus",
     sources=["data/battery_dispatch_policies.json:escalation_published_pw3_post_behavior['8%']"])


def _spread_observation_count(ctx):
    ts = _json("tou_spread.json")
    rows = _csv_rows("bill_tou_detail.csv")
    n_periods = len({r["period"] for r in rows})
    n_statements = len({r["statement_date"] for r in rows})
    priced, = _figures("SPREAD_OBSERVATION_COUNT",
                       "how many priced cells the spread rests on",
                       rows_priced=ts["inputs"]["rows_priced"])
    return (f"{priced} priced cells across {n_periods} "
            f"billing periods on {n_statements} statements")


_tok("SPREAD_OBSERVATION_COUNT", kind="derived", get=_spread_observation_count,
     sources=["data/tou_spread.json:inputs", "data/bill_tou_detail.csv"])


def _spread_winter_evidence(ctx):
    """What the section 13 spread heading's "estimated" pill counts: the
    distinct winter spread levels the growth fit rests on. A season with too
    few paired observations for a fit carries no level count (tou_spread's
    degenerate exit writes only `n`), and the pill then counts those."""
    winter = _json("tou_spread.json")["delivery_spread"].get("winter")
    if not isinstance(winter, dict):
        raise SystemExit("report_tokens: SPREAD_WINTER_EVIDENCE has no winter season in "
                         "data/tou_spread.json:delivery_spread to count")
    key, unit = (("n_independent", "distinct winter spread level")
                 if winter.get("n_independent") is not None
                 else ("n", "paired winter observation"))
    count, = _quantities("SPREAD_WINTER_EVIDENCE",
                         "how much rate history the winter spread rests on",
                         **{key: winter.get(key)})
    return f"{count:,.0f} {unit}{'' if count == 1 else 's'}"


_tok("SPREAD_WINTER_EVIDENCE", kind="derived", get=_spread_winter_evidence,
     sources=["data/tou_spread.json:delivery_spread.winter"])

_tok("CARBON_SAMPLE_DESCRIPTION", kind="derived",
     get=lambda ctx: (lambda cov, covered: f"{covered} of the analysis year's "
                       f"{covered + len(cov['missing_dates'])} days")(
         _json("carbon_fullyear_results.json")["coverage"],
         *_figures("CARBON_SAMPLE_DESCRIPTION", "how much of the year CAISO data covers",
                   days_covered=_json("carbon_fullyear_results.json")
                   ["coverage"]["days_covered"])),
     sources=["data/carbon_fullyear_results.json:coverage"])


# ---- plans -------------------------------------------------------------
def _plan_row(provider):
    for r in _csv_rows("plan_results.csv"):
        if r["plan"] == hh1("household.plan") and r["provider"] == provider:
            return r
    raise SystemExit(f"report_tokens: no plan_results.csv row for "
                      f"{hh1('household.plan')!r}/{provider!r}")


def _join_plan_names(names):
    """"A", "A and B", "A, B and C" -- plan names read as prose."""
    names = list(names)
    if len(names) == 1:
        return names[0]
    return ", ".join(names[:-1]) + " and " + names[-1]


def _plan_ranking(ctx, token):
    """(plan, provider, plan_total, cheapest_total, winners): the household's
    own plan, the generation provider whose column ranks, what that column
    charges for the household's plan, the cheapest total in it, and every plan
    tying for that cheapest total -- all off data/plan_results.csv.

    ONE helper, every caller: sections 0 and 3 both tell the reader something
    about this house's tariff, and two independent rankings of the same CSV
    can drift apart over what "cheapest" means -- which provider column ranks,
    whether a tie counts as a win, whether the household's plan even appears.

    It RANKS; it does not refuse. This helper used to raise SystemExit unless
    the household's plan was the unique cheapest, which took the WHOLE report
    down for a household on a non-optimal tariff -- exactly the household
    section 3 exists to help, and exactly the reader who most needs the
    section. Both sentences now invert on the ranking instead. The two
    SystemExits left are the cases where there is no ranking to report at all:
    no priced rows for the household's provider, and no priced row for the
    household's own plan. Neither sentence can quote a figure that does not
    exist, which is the one thing failing closed is still for.
    """
    plan = hh1("household.plan")
    provider = _generation_provider_short(ctx)
    rows = [r for r in _csv_rows("plan_results.csv") if r["provider"] == provider]
    if not rows:
        raise SystemExit(f"report_tokens: {token} cannot rank plans -- "
                          f"data/plan_results.csv has no rows for the household's "
                          f"generation provider {provider!r}")
    totals = {r["plan"]: float(r["total"]) for r in rows}
    if plan not in totals:
        raise SystemExit(
            f"report_tokens: {token} cannot price the household's own plan -- "
            f"data/plan_results.csv's {provider} column prices {sorted(totals)}, "
            f"which does not include {plan!r}")
    # RELATIONSHIP: SAME QUANTITY, per plan, from ONE engine (analyze_norelief.py
    # writes every row of this column), so a difference between plans is the
    # ranking itself and nothing here gates on their agreement. What DOES have
    # to hold is that they are numbers: a nan total makes `t == cheapest` False
    # for EVERY row -- including its own -- so `winners` came back EMPTY, S0
    # published "a cheaper rate plan exists" off a non-finite input, and
    # BEST_PLAN died several tokens later with a bare IndexError instead of this
    # module's named refusal (issue #131 review round 4, finding 4). An infinity
    # is the mirror image: it never wins, but it makes min() meaningless the
    # moment two of them are present. Checked here, once, for every caller --
    # the non-finite sweep reached this module's other comparisons and skipped
    # the ranking that feeds three of its sentences.
    #
    # Not _require_finite: plan names carry hyphens, so they cannot be keyword
    # arguments, and naming the plan is the whole value of the message.
    bad = {p: t for p, t in totals.items() if not _finite(t)}
    _claim(token, "which rate plan is cheapest",
           SUPPORTED if not bad else NOT_DETERMINED,
           f"data/plan_results.csv's {provider} column prices " +
           ", ".join(f"{p} at {t!r}/yr" for p, t in sorted((bad or totals).items())))
    cheapest = min(totals.values())
    winners = sorted(p for p, t in totals.items() if t == cheapest)
    return plan, provider, totals[plan], cheapest, winners


# The three states this household's plan can be in, in the ranking section 3
# publishes. Named once because FIVE things branch on it -- section 0's
# verdict and its plan card, section 3's verdict, section 3's household row
# and the lead-in over the paragraph explaining that row -- and a reader meets
# all five on one page. Two of them disagreeing is not cosmetic drift: it is a
# card calling this plan the best a few hundred pixels above a sentence saying
# it is not, which is the contradiction issue #196 exists to remove.
_PLAN_STANDINGS = ("win", "tie", "trails")


def _plan_standing(ctx, token):
    """(standing, plan, plan_total, cheapest, winners): _plan_ranking with its
    three-way outcome NAMED here instead of re-derived at each caller.

    Every caller used to write `winners == [plan]` / `plan in winners` out for
    itself. That is one comparison, but it is also the whole of what section
    0's card, section 3's row, section 3's lead-in and both verdict sentences
    claim, and five copies of a rule are five chances for one of them to
    answer a tie differently from its neighbour. One helper, one answer.
    """
    plan, _provider, plan_total, cheapest, winners = _plan_ranking(ctx, token)
    standing = "win" if winners == [plan] else "tie" if plan in winners else "trails"
    return standing, plan, plan_total, cheapest, winners


def _best_plan(ctx, token):
    """The household's own plan -- at every standing, since issue #196.

    WHAT THIS USED TO REFUSE, AND WHY IT NO LONGER HAS TO. report-template.html
    did not ASK whether this plan wins; it ASSERTED it, in fixed markup no
    token could reach: a section 0 card reading "Best plan in every scenario",
    the `<tr class="win">` row carrying {{BEST_PLAN}} in section 3, and the
    running line "Why {{BEST_PLAN}} wins:". So this token failed closed for a
    household whose plan is not cheapest -- naming the chrome as the reason --
    and since generate_report.py folds any refusal into `failures`, that
    household got NO REPORT AT ALL over its own plan's name and two of its own
    modeled bills. Section 4's row was the same defect and issue #178 gave it
    a token; these three slots were the rest of it.

    All three are conditional now, and each takes its state from
    _plan_standing, the same helper both verdict sentences branch on:
    S3_ROW_CLASS paints the row (and badges it where the plan is not alone
    cheapest), S3_WHY_LEAD writes the lead-in over the paragraph that explains
    the ranking, and S0_BEST_PLAN_CARD writes the card's own label. There is
    no sentence left for a value here to contradict, so there is nothing left
    to gate: the answer to "is this the best plan" is written beside the name,
    in the chrome, at whatever the ranking says.

    THE RANKING CALL STAYS, and it is not vestigial. _plan_ranking is what
    establishes that data/plan_results.csv prices this household's plan at all
    and that the column it prices it in is made of numbers -- the two cases
    where BEST_PLAN_ANNUAL_* would quote a figure off a ranking that does not
    exist, and where a nan would otherwise reach this row as a bare
    IndexError several tokens later.
    """
    return _plan_ranking(ctx, token)[0]


def _best_plan_annual(token, provider):
    """A BEST_PLAN_ANNUAL_* total: the two money cells of section 3's
    household row.

    Still routed through _best_plan, which is now the ranking's own
    validity check rather than a chrome gate (see its docstring): these cells
    may not quote a figure out of a column that cannot be ranked."""
    _best_plan(CTX, token)
    return float(_plan_row(provider)["total"])


# usd0_signed for the reason ACTUAL_ANNUAL_BILL takes it: a plan's annual
# total is a bill net of exports, not a price, and nothing in
# data/plan_results.csv holds it above zero.
_tok("BEST_PLAN_ANNUAL_CCA", kind="derived",
     get=lambda ctx: _best_plan_annual("BEST_PLAN_ANNUAL_CCA", "CEA"),
     sources=["data/plan_results.csv"], fmt="usd0_signed")
_tok("BEST_PLAN_ANNUAL_BUNDLED", kind="derived",
     get=lambda ctx: _best_plan_annual("BEST_PLAN_ANNUAL_BUNDLED", "SDGE"),
     sources=["data/plan_results.csv"], fmt="usd0_signed")


# ---- section 3's household row, and section 0's plan card (issue #196) -----
#
# ONE CLASS PER STANDING, and the sole-cheapest state IS "win" -- the class
# section 3's row has always carried, painted by the same `tr.win td` rule.
# The other two need names of their own because report-template.html's `tie`
# and `trails` badges are SECTION 4's: they count the battery matrix's two
# columns ("tied for cheapest in both columns"), and section 3's table has no
# battery columns to count. Reusing them would put a false badge on the row --
# the exact defect issue #178's pair-of-standings class was written to avoid,
# one table over.
#
# WHAT SECTION 3's BADGES SAY INSTEAD names the column this ranking is over:
# the household's own generation provider, which is the column _plan_ranking
# ranks and the one this house actually pays. The bundled column beside it is
# priced but not ranked, and no badge here claims anything about it.
_S3_ROW_CLASS_BY_STANDING = {"win": "win", "tie": "s3-tie", "trails": "s3-trails"}
_S3_ROW_CLASSES = tuple(_S3_ROW_CLASS_BY_STANDING[s] for s in _PLAN_STANDINGS)

# What separates a plan name from its badge in a row's plan-name cell, in
# section 3 and section 4 alike: the middle dot the report's other multi-part
# cells already use ("$2,328/yr · 4,720 kWh"). Not an em dash -- that is
# running prose's design language here, and prose_rhythm.py counts it.
_ROW_BADGE_SEPARATOR = "·"
# The mark section 3's row puts after the household's own plan. It qualifies
# the PLAN (this is the plan the house is on), so it sits between the name
# and any badge, and the cell token carries it rather than the template.
_S3_CURRENT_MARK = "✓ current"

# WHAT EACH ROW STATE SAYS BESIDE THE PLAN NAME (issue #198). Keyed by the
# class _s3_row_state resolves, so the badge and the paint come off one
# decision. Each badge names the one column this table ranks -- the
# generation rates this house pays -- and claims nothing about the bundled
# column beside it. "win" carries None: a sole cheapest plan has nothing to
# qualify, and the published cell is the bare plan name.
#
# TEXT IN THE DOCUMENT, NOT CSS: these were `tr.s3-tie td:first-child::after
# {content:"..."}` rules in report-template.html's <style> block, and
# generated ::after content never enters the DOM -- see _S4_ROW_BADGE_TEXT
# for the whole of that reasoning. No apostrophe in either badge: render()
# escapes with quote=True, and "house's" would publish as "house&#x27;s".
_S3_ROW_BADGE_TEXT = {
    "win":       None,
    "s3-tie":    "tied for cheapest at the generation rates this house pays",
    "s3-trails": "not the cheapest at the generation rates this house pays",
}
if set(_S3_ROW_BADGE_TEXT) != set(_S3_ROW_CLASSES):
    raise SystemExit(
        "report_tokens: _S3_ROW_BADGE_TEXT names the states "
        f"{sorted(_S3_ROW_BADGE_TEXT)} while S3_ROW_CLASS can reach "
        f"{list(_S3_ROW_CLASSES)}; a state with no badge is a row whose class "
        "the page paints and whose standing it does not say")


def _s3_row_state(ctx, token):
    """The row's state as its class name, off _plan_standing.

    ONE FUNCTION FOR THE CLASS AND THE BADGE: S3_ROW_CLASS paints the row and
    S3_ROW_PLAN_CELL writes the badge beside the plan name, and both read the
    state here, so the two cannot disagree. `token` names the caller in the
    refusals underneath."""
    return _S3_ROW_CLASS_BY_STANDING[_plan_standing(ctx, token)[0]]


def _s3_row_class(ctx):
    """The CSS class on section 3's household row: one of _S3_ROW_CLASSES.

    The row opened as a fixed `<tr class="win">` until issue #196, so the
    three cells inside it -- this plan's name and its two annual totals --
    refused rather than render figures the row around them contradicted, and
    a household the CSV ranks second got no report at all. The claim has a
    token now, so it comes out true, false or tied, and the report is written
    either way.

    Identity on the STORED totals, through _plan_ranking's `==`/min(): a
    stored total above the minimum is a strictly dearer bill, and equal
    totals are a tie. No band -- widening "cheapest" by a dollar is what puts
    a runner-up into the winners' set and paints it as the winner (issue #141;
    see the rounding derivation further down).
    """
    return _s3_row_state(ctx, "S3_ROW_CLASS")


def _s3_row_plan_cell(ctx):
    """Section 3's plan-name cell: the household's plan, its current-plan
    mark and, after them, the badge the row's class implies -- as text
    (issue #198). The mark comes before the badge because it qualifies the
    plan, not the badge.

    THE WIN STATE IS THE PLAN NAME AND ITS MARK, so the published row does not move
    (test_report_tokens.case_section_3s_published_chrome_round_trips_into_
    index_html). Every other state appends its badge after
    _ROW_BADGE_SEPARATOR. One cell token rather than a badge token after
    {{BEST_PLAN}}, for the two reasons _s4_row_plan_cell gives: render()
    escapes every value, and an empty win-state value is refused."""
    cell = f"{_best_plan(ctx, 'S3_ROW_PLAN_CELL')} {_S3_CURRENT_MARK}"
    badge = _S3_ROW_BADGE_TEXT[_s3_row_state(ctx, "S3_ROW_PLAN_CELL")]
    return cell if badge is None else f"{cell} {_ROW_BADGE_SEPARATOR} {badge}"


_tok("S3_ROW_PLAN_CELL", kind="derived", get=_s3_row_plan_cell,
     sources=["private/household.yaml:household.plan",
              "private/household.yaml:household.cca (which provider column ranks)",
              "data/plan_results.csv (the household provider's total column)"])


# fmt="raw", attribute_only=True: this value is markup, not language -- the
# same declaration S4_ROW_CLASS carries, for the same two reasons. See
# is_attribute_only() for what the flag does, and
# test_report_tokens.case_section_3s_row_class_is_a_state_the_stylesheet_can_paint
# for the guard an attribute value actually needs: that every state it can
# reach is a class report-template.html's own <style> block paints, and badges
# with a claim the ranking supports.
_tok("S3_ROW_CLASS", kind="derived", get=_s3_row_class, fmt="raw",
     attribute_only=True,
     sources=["data/plan_results.csv (the household provider's total column)",
              "private/household.yaml:household.plan",
              "private/household.yaml:household.cca (which provider column ranks)"])


def _s3_why_lead(ctx):
    """The bold lead-in over section 3's explanatory paragraph.

    It read "Why {{BEST_PLAN}} wins:" as fixed text, which is a claim -- and
    for a household whose plan does not win, a claim contradicted by the
    verdict line at the top of the same section. The lead-in now says which
    question the paragraph under it answers, which for a beaten household is
    "why the other plan wins", not "why yours does".
    """
    standing, plan, _plan_total, _cheapest, winners = _plan_standing(ctx, "S3_WHY_LEAD")
    if standing == "win":
        return f"Why {plan} wins:"
    if standing == "tie":
        return f"Why {plan} ties {_join_plan_names([p for p in winners if p != plan])}:"
    return (f"Why {_join_plan_names(winners)} "
            f"{'wins' if len(winners) == 1 else 'win'} instead:")


_tok("S3_WHY_LEAD", kind="derived", get=_s3_why_lead,
     sources=["data/plan_results.csv (the household provider's total column)",
              "private/household.yaml:household.plan",
              "private/household.yaml:household.cca (which provider column ranks)"])


# ---- section 7's package footing (issue #196) ------------------------------
#
# THE LAST SENTENCE IN THIS FAMILY THAT STATED NO STANDING. Section 7 opens the
# decision with "All packages keep <plan>", and that clause is TRUE of every
# household: data/package_results.json models all three packages with the house
# on the plan it is already on, and nothing committed prices any of them on a
# different tariff. What it does not say is that this is a MODELLING BASIS. In
# a section headed "The decision", under three package cards and a
# recommendation, "keep" reads as advice -- and for a household the ranking
# beats, the reader has just been told in section 0 that a cheaper plan exists
# and in section 3 by how much, and is then handed three packages priced on the
# losing tariff with nothing saying the two are on different footings.
#
# WHAT THIS TOKEN SAYS. It states the footing: whose plan the packages hold,
# whether the ranking beats it, and -- when it does -- that switching is not
# inside any saving below, followed by what the switch IS worth now that an
# artifact prices it. Issue #200 settled the baseline question this comment
# used to defer: data/battery_plan_matrix.json:mid_package_on_plans re-bills
# the MID package (EV shift scenario a first, then the PW3 dispatch, the whole
# modified year end-to-end) under each matrix plan's own published-table
# rates, against that same plan's modeled no-package year -- one pipeline, one
# rate vintage, never a sum of separately modeled deltas. So the beaten branch
# now quotes that block's package_save for a sole cheapest plan the block
# prices, naming the basis, and states why the switch is not modeled when the
# block or the plan row is absent (an older artifact, or a winner outside the
# matrix's plans) or when several plans tie ahead. Absence is a stated limit,
# never a refusal: a household whose winner is unpriced still gets a report.
# The gap between the PLANS themselves stays section 3's to state, and
# S3_VERDICT states it.
#
# WHY A SLOT AFTER THE PLAN NAME RATHER THAN A REWRITTEN CLAUSE IN FRONT OF IT.
# generate_report.render() HTML-escapes every token value, so no token can emit
# the <b> around {{BEST_PLAN}}; the bold plan name is fixed markup and pins the
# sentence's shape. A token in front of it could swap the verb and nothing
# else -- it could carry neither the pointer to section 3 nor the
# not-included-here clause, which is the whole substance. A token after it
# carries both AND qualifies the verb in the same breath, in one slot instead
# of two.
#
# WHY IT NAMES SECTION 3 BY ITS HEADING INSTEAD OF WRITING THE SIGIL. The same
# escaping: REPORT-REQUIREMENTS.md section 10 requires every "section N" reference in report
# prose to be a real <a href="#sN"> link, and an escaped token value cannot
# carry one. The sentence points at section 3 by that section's own heading
# ("Rate plan comparison"), which needs no sigil and no link.
#
# NO APOSTROPHE IN ANY BRANCH, for the third consequence of the same escaping:
# render() escapes with quote=True, so a possessive would reach the published
# HTML as "house&#x27;s". It displays correctly and reads as a defect in the
# source of a page whose whole point is that a reader can check it.
#
# THE PERIOD IS THE TOKEN'S, and that is what keeps the winning household's
# published page character-for-character what it was: at "win" this value IS
# ".", so the rendered sentence is the "All packages keep <plan>." index.html
# already carries. See
# test_report_tokens.case_section_7s_package_footing_states_the_plan_it_prices_on.
def _s7_plan_footing(ctx):
    """The clause closing section 7's "All packages keep <plan>" sentence: the
    footing the three packages below are priced on.

    Three states, off _plan_standing -- the same helper section 0's verdict and
    its card, section 3's verdict, section 3's row and section 3's lead-in all
    branch on, so this sentence cannot tell the reader a different story from
    the four statements above it. A household whose plan is beaten reads "not
    the cheapest one" here and "a cheaper rate plan exists" in section 0,
    followed by what the switch is worth (_s7_switch_pricing); a household
    whose plan wins reads neither, because there is nothing to disclose.
    """
    standing, plan, _plan_total, _cheapest, winners = _plan_standing(
        ctx, "S7_PLAN_FOOTING")
    if standing == "win":
        return "."
    if standing == "tie":
        others = _join_plan_names([p for p in winners if p != plan])
        return (f" — the plan this house is on, level with {others} at the cheapest "
                "modeled total in the rate plan comparison above.")
    # AGREEMENT ON THE WINNERS' SET, in BOTH halves of the sentence. The verb
    # takes it the same way S3_VERDICT does -- two plans tied ahead of this one
    # are "each price lower", not "prices lower" -- and so does the pronoun the
    # closing clause points back at them with. It said "switching to it" in
    # every branch, so a household beaten by two tied plans read "TOU-DR-P and
    # TOU-DR-1 each price lower ..., and none of the savings below includes
    # switching to it": a singular referent for a subject the same sentence has
    # just made plural, leaving the reader to guess which of the two it means.
    plural = len(winners) > 1
    verb = "each price" if plural else "prices"
    switch_to = "any of them" if plural else "it"
    return (" — the plan this house is on, not the cheapest one. "
            f"{_join_plan_names(winners)} {verb} lower in the rate plan comparison "
            f"above, and none of the savings below includes switching to {switch_to}."
            + _s7_switch_pricing(winners))


def _s7_switch_pricing(winners):
    """The clause after the beaten branch's disclosure: what switching to the
    winning plan is worth, off mid_package_on_plans, or why it is not modeled.

    Quotes a figure only when ONE plan is cheapest and the block prices it --
    package_save is a per-plan number, so a tied set has no single re-based
    figure to quote, and naming one of a tie would pick a winner the ranking
    did not. Every other shape (no block in an older artifact, a winner the
    matrix does not price, a row without a finite package_save) gets the
    stated-why-not clause, never a refusal: this module twice shipped guards
    that took a whole report down over its own chrome, and a household whose
    winner is unpriced is still owed every other figure on the page. Same
    escaping constraints as the caller: no apostrophe, no markup, section
    references by prose name only.

    WHAT THE MID PACKAGE CONTAINS IS NOT A LITERAL HERE EITHER (issue #147).
    The priced clause named it "the EV fix plus one battery" in fixed text, so
    a household whose intake says household.has_ev is false read a live
    section-7 sentence about a car it does not own -- the same falsehood
    HOUSE_LOAD_COLUMN_HEADER carries out of the section 6 table, one section
    down. The name comes off _free_fix_move's short form, the SAME reading
    {{FREE_FIX_SHORT_NAME}} publishes into the Monday appendix's heading, so
    the two cannot disagree about which move the package includes."""
    if len(winners) > 1:
        return (" The battery×plan matrix above prices the home-storage package one plan "
                "at a time, so no switch to a set of tied plans is modeled here.")
    best = winners[0]
    mid = _json("battery_plan_matrix.json").get("mid_package_on_plans")
    row = (mid or {}).get("plans", {}).get(best)
    save = row.get("package_save") if isinstance(row, dict) else None
    if isinstance(save, (int, float)) and _finite(save):
        # Read INSIDE the priced branch: the two stated-why-not branches name
        # no package contents, so neither owes the free fix a reading, and
        # neither may acquire _free_fix_saving's refusals as a side effect of
        # this one sentence gaining a variable.
        _saved, _low, _saves, (_fix_name, _move_noun, _ev, short_name) = \
            _free_fix_saving("S7_PLAN_FOOTING")
        return (f" Re-billed end-to-end on {best}, the home-storage package (the "
                f"{short_name} fix "
                f"plus one battery) saves ${save:,.0f}/yr. "
                "The baseline is the no-package year modeled for that same plan. "
                "Both cases use published-table rates in the battery×plan matrix above, "
                "with one rate vintage throughout.")
    return (f" The battery×plan matrix above does not price the home-storage package on "
            f"{best}, so that switch is not modeled here.")


_tok("S7_PLAN_FOOTING", kind="derived", get=_s7_plan_footing,
     sources=["data/plan_results.csv (the household provider's total column)",
              "data/battery_plan_matrix.json:mid_package_on_plans (what the MID "
              "package saves re-billed on the winning plan, beaten branch only)",
              "data/package_results.json:packages.LOW.free_fix_scenario (what the "
              "MID package's free fix moves, priced beaten branch only)",
              "data/behavior_rebuild.json:detection (the not-applicable stub that "
              "renames that move)",
              "private/household.yaml:household.plan",
              "private/household.yaml:household.cca (which provider column ranks)"])


# data/deep_results.json:wildcard's keys are PROSE ("TOU-DR-P + PW3 (15 events
# dodged)", "EV-TOU-5 no battery"), and the plan name, the CONFIGURATION and
# the note are all read out of them here and nowhere else. The convention,
# stated beside the keys where deep_analyses.py writes them:
#
#     "<plan> + <battery>"     the plan priced with that battery
#     "<plan> no battery"      the plan priced without one
#
# where <plan> is a plan data/plan_results.csv prices, <battery> is one token
# with no spaces, and either form may end in one parenthetical note. The note
# says something about the run ("15 events dodged", "events hit") and NOTHING
# about the configuration: "PW3 (15 events dodged)" and "PW3" are the same
# battery. The note is parsed so that it stays OUT of the configuration, and
# it is never compared across plans: runs differ per plan by design ("(no
# events)" beside "(15 events dodged)"), so two notes that disagree are two
# runs, not two configurations. _wildcard_totals refuses, naming the key, on
# anything outside that shape rather than reading it as something plausible:
# a plan the CSV does not price, a configuration that is not one token ("CEA
# + PW3", "PW3 15 events"), two keys naming one (plan, configuration), more
# than one battery across the block, or a plan priced without the battery.
#
# ONE regex, because the plan name used to be split off twice and the two
# copies drifted: here without the battery's name and in _wildcard_plan as
# r"\s*\+\s*PW3|\s+no battery", with this household's battery hardcoded
# into the second. Both agreed on the keys THIS checkout happens to carry and
# parted company on any other battery: a workup labelled "Powerwall-3" rather
# than "PW3" left the card saying "TOU-DR-P wildcard" while WILDCARD_PLAN
# resolved to the whole prose key, so section 9's heading read "can TOU-DR-P +
# Powerwall-3 (15 events dodged) + a battery beat EV-TOU-5?" beside a section 0
# card naming something else. A hardcoded product name is not a parse rule;
# the battery is whatever one token follows the "+".
#
# AND THE CONFIGURATION IS READ FOR A REASON (issue #202). _wildcard_scenario
# used to rank min() over every total on each side, so a plan priced in
# several configurations was represented by its cheapest one, whichever that
# was. The rival's cheapest entry HAPPENED to be its battery entry, which is
# the only reason the published comparison was like for like; a no-battery
# total that came in cheaper would have been ranked against this plan with a
# battery, and nothing would have said so. The ranking is on the battery
# configuration alone now (see _wildcard_scenario), so the parse hands it over.
_WILDCARD_KEY_RE = re.compile(
    r"^(?P<plan>[^+()]+?)\s*(?:\+\s*(?P<battery>[^\s()+]+)|(?P<none>no battery))"
    r"\s*(?:\((?P<note>[^()]*)\))?\s*$")
_WILDCARD_NO_BATTERY = "no battery"
_WILDCARD_SOURCE = "report_tokens: deep_results.json:wildcard"


def _known_plans():
    """The plan names the report ranks: data/plan_results.csv's plan column,
    which section 3's table and section 0's card already read."""
    return {r["plan"] for r in _csv_rows("plan_results.csv")}


def _wildcard_key(key):
    """(plan, configuration, note) one data/deep_results.json:wildcard key
    names, or None when the key is outside the shape above. The plan is not
    checked against data/plan_results.csv here -- that is an artifact read,
    and _wildcard_totals does it with its own message."""
    m = _WILDCARD_KEY_RE.match(key)
    if not m:
        return None
    battery, note = m.group("battery"), m.group("note")
    return (m.group("plan").strip(),
            battery if battery else _WILDCARD_NO_BATTERY,
            note.strip() if note is not None else None)


def _wildcard_totals():
    """{plan: {configuration: modeled annual total}} off
    data/deep_results.json:wildcard, through _wildcard_key -- the one parse
    every reader of that artifact takes (section 0's card, section 9's
    heading), so the two cannot disagree about which plans the block prices
    or which of their totals answers to which.

    VALIDATED HERE, ONCE, for both readers: every key parses, names a plan
    data/plan_results.csv prices and a configuration that plan has not been
    given before; exactly one battery is named across the whole block; and
    every plan carries an entry for it. Any of those failing is a SystemExit
    that names the key, because the block is not in the shape
    deep_analyses.py promised and a reading that guesses past that publishes
    a comparison the artifact does not support. The parenthetical note is
    not validated and not compared: it describes the run, and it is parsed
    only so that it cannot leak into the configuration.
    """
    known = _known_plans()
    totals = {}
    for key, value in _json("deep_results.json")["wildcard"].items():
        parsed = _wildcard_key(key)
        if parsed is None:
            raise SystemExit(
                f"{_WILDCARD_SOURCE} key {key!r} is outside the naming convention "
                "'<plan> + <battery>' / '<plan> no battery' (one-token battery, optional "
                "parenthetical note); see deep_analyses.py's wildcard block")
        plan, configuration, _note = parsed
        if plan not in known:
            raise SystemExit(
                f"{_WILDCARD_SOURCE} key {key!r} names {plan!r}, a plan "
                f"data/plan_results.csv does not price ({', '.join(sorted(known))})")
        if configuration in totals.setdefault(plan, {}):
            raise SystemExit(
                f"{_WILDCARD_SOURCE} key {key!r} prices {plan} {configuration!r} a "
                "second time; a configuration is named once per plan, and a "
                "parenthetical note does not make a new one")
        totals[plan][configuration] = value
    batteries = sorted({c for priced in totals.values() for c in priced
                        if c != _WILDCARD_NO_BATTERY})
    if len(batteries) != 1:
        raise SystemExit(
            f"{_WILDCARD_SOURCE} names {len(batteries)} batteries ({batteries}); "
            "section 9's heading asks about one battery, so the block prices exactly one")
    battery = batteries[0]
    missing = sorted(plan for plan, priced in totals.items() if battery not in priced)
    if missing:
        raise SystemExit(
            f"{_WILDCARD_SOURCE} prices {', '.join(missing)} without a "
            f"'+ {battery}' entry; the ranking is on that configuration, so every plan "
            "in the block carries it")
    return totals


def _wildcard_battery():
    """The one battery data/deep_results.json:wildcard prices -- the
    configuration section 9's heading asks about, and the one the ranking is
    on. _wildcard_totals has already refused a block naming zero or two."""
    return next(c for priced in _wildcard_totals().values() for c in priced
                if c != _WILDCARD_NO_BATTERY)


def _wildcard_rivals(plan):
    """Every plan the wildcard workup prices OTHER than `plan`, sorted.

    THE SHARED FACT behind both sentences that name the wildcard: section 0's
    card names all of these plans in its parenthetical, slash-joined in this
    order. Section 9's heading names only one of them -- the cheapest, off
    _wildcard_cheapest_rival, which calls this for the same list -- so the
    card's parenthetical and the heading's single name are never built from
    two different readings of the artifact.
    """
    return sorted(name for name in _wildcard_totals() if name != plan)


def _wildcard_cheapest_rival(plan):
    """(name, total) for the rival deep_results.json:wildcard prices cheapest
    against `plan`, in the one battery configuration the block carries.

    ONE MIN, taken here and nowhere else, because it used to be taken twice:
    _wildcard_scenario's standing compared this plan's battery total against
    `min(totals[name][battery] for name in rivals)`, and _wildcard_plan named
    `_wildcard_rivals(plan)[0]` -- the alphabetically-first rival, from a bare
    sorted() with no cost in it. The two agreed only when there was exactly
    one rival to name (this household's own report). A TOU-DR-P household
    with two or more rivals could get a heading naming a plan the standing
    beside it was never computed against: issue #278's review built a
    synthetic 3-rival block where the standing correctly ranked against a
    $6,000 rival but the heading named a $9,000 one, alphabetically first and
    nothing else. Both readers now call through here, so the heading cannot
    name a rival other than the one the standing is a min() over.
    """
    totals = _wildcard_totals()
    battery = _wildcard_battery()
    rivals = _wildcard_rivals(plan)
    return min(((name, totals[name][battery]) for name in rivals),
               key=lambda pair: pair[1])


def _wildcard_scenario(ctx):
    """(phrase, standing) for the section 9 wildcard, or None when that
    artifact cannot rank this household's plan against another.

    None reaches the two readers of this artifact differently, on purpose.
    Section 0's card DROPS the scenario from its list: the card's claim is
    "in every scenario tested", a scenario that cannot be ranked was not
    tested, and one scenario fewer is a true sentence. Section 9's heading
    (WILDCARD_PLAN, _wildcard_plan) REFUSES on the same None: it asks "can
    <rival> + a battery beat <plan>?", and there is no true form of that
    question about a rival the artifact did not rank against this plan, so
    there is nothing shorter for it to say. The trade-off chosen is that a
    workup which ranks nothing withholds the report rather than publishing a
    heading beside a card that does not count it (issue #202's round-two
    finding); the card keeps its absent state because that state IS a claim
    the data supports, and the heading has none.

    A NON-FINITE TOTAL DROPS THE WHOLE SCENARIO, and it used to be filtered
    out of the ranking instead -- `[t for t in ... if _finite(t)]` on our side
    and `any(_finite(t) ...)` on the rivals'. A plan with a nan beside a
    finite figure kept its finite figure, the min() was taken over what was
    left, and the card went on counting the wildcard as a scenario it scored:
    "Best plan in every scenario tested (..., TOU-DR-P wildcard)" over a
    comparison one of whose sides the artifact never priced. The value that
    was discarded is exactly the one that could have beaten this plan, so the
    filter does not merely lose precision -- it can invert the standing, and
    it does so silently, which is the same shape as the mixed-matrix finding
    one input along.

    EVERY total in the artifact is required, not just the ones the pair lands
    on: `theirs` is a minimum over every rival's battery total, so any one of
    them can move the answer, and a rival whose totals are ALL non-finite was
    dropped out of `rivals` entirely -- the same partial ranking, one step
    further along, and it also decides whether there is a rival to name at
    all. The no-battery totals decide nothing, but a block that is not made
    of numbers is not one this reader vouches for either. One rule instead of
    three: an artifact that is not made of numbers ranks nothing here.

    AND THE PAIR IS LIKE FOR LIKE (issue #202): this plan's battery total
    against the rivals' battery totals, never each side's cheapest entry
    against the other's. A block where some plan lacks the battery entry is
    refused by _wildcard_totals, not dropped here: deep_analyses.py always
    emits it, so its absence is an artifact-shape violation, which is not the
    same thing as a workup that ranks nothing.

    DROP RATHER THAN REFUSE, which is the opposite of what _bpm_cheapest and
    _plan_ranking do with a non-finite cell, and for a reason that is about
    the SENTENCE rather than about the number. Those two rank the CSV and the
    matrix, and section 3's verdict, section 3's row, section 4's row class
    and section 7's footing all have to say something about that ranking --
    there is no "this ranking is absent" state for them to land in, so the
    only honest answer is _claim's NOT_DETERMINED and a named SystemExit. The
    wildcard has that state already, and this function returns it three lines
    up for a household whose workup prices one plan. Nothing else reads these
    totals either: WILDCARD_PLAN parses the artifact's KEYS, and section 9's
    wildcard paragraph is a <!-- TODO --> block in report-template.html, so no
    token publishes a figure off them. A wildcard the artifact cannot rank is
    "this scenario is not determined", not "the report cannot be written" --
    CLAUDE.md section 0's two different answers -- and the card is already
    built to say the first by naming one scenario fewer.
    """
    plan = hh1("household.plan")
    totals = _wildcard_totals()
    if not _finite(*(t for priced in totals.values() for t in priced.values())):
        return None
    ours = totals.get(plan)
    rivals = _wildcard_rivals(plan)
    if not ours or not rivals:
        return None
    # ON THE BATTERY CONFIGURATION ALONE (issue #202). Section 9's heading asks
    # "can <rival> + a battery beat <plan>?", so that is the question the card
    # scores: this plan's battery total against the cheapest rival's battery
    # total, one configuration on both sides. The no-battery totals stay in
    # the artifact as context and never decide the standing -- a half-won
    # comparison across configurations would put "beaten" on the card beside
    # a heading whose question the household wins. It used to be min() over
    # everything on each side, which compared whichever configuration each
    # plan was cheapest in, and those need not be the same one.
    battery = _wildcard_battery()
    mine = ours[battery]
    _cheapest_name, theirs = _wildcard_cheapest_rival(plan)
    standing = "win" if mine < theirs else "tie" if mine == theirs else "trails"
    # SLASH-JOINED, never _join_plan_names, and this is about the CARD's
    # punctuation rather than about prose. _plan_card_label lists the scenarios
    # it scored in a parenthetical joined with ", ", and _join_plan_names emits
    # ", " itself from three names up. Three rivals therefore published
    # "Cheapest in 2 of the 3 scenarios tested (no-battery, battery×plan
    # matrix, TOU-DR-1, TOU-DR-2 and TOU-DR-P wildcard)" -- a parenthetical
    # reading as five items beside a sentence counting three, and the count is
    # the claim. A scenario phrase has to be ONE item, so the rivals are joined
    # with a separator the list cannot mistake for its own. One name renders
    # exactly as before.
    return f"{'/'.join(rivals)} wildcard", standing


# The one clause that keeps section 0's card honest about a SPLIT battery
# matrix, and the reason it is a clause rather than a fourth scenario.
#
# THE DEFECT IT EXISTS TO REMOVE. The card scored the matrix as ONE scenario
# taken at the WORSE of its two columns, and three different households came
# out as one sentence:
#
#     loses no-batt, WINS with-batt   ->  "Cheapest in 2 of the 3 ... beaten in the rest"
#     WINS no-batt, loses with-batt   ->  the same sentence
#     loses BOTH columns              ->  the same sentence again
#
# So a household the matrix ranks cheapest in one of its two columns was
# published as having lost that scenario outright, indistinguishable from one
# that lost both. That is issue #178's finding one section along: the weaker of
# two columns is RIGHT for a row's CSS class, whose badge may say only what
# BOTH columns support, and WRONG for a sentence, which is all this card is.
#
# WHY NOT SCORE THE TWO COLUMNS AS TWO SCENARIOS (a count out of four). It is
# the tidier shape and it was written first, but the card's label is pinned
# CHARACTER FOR CHARACTER to the one index.html publishes
# (test_report_tokens.case_section_3s_published_chrome_round_trips_into_index
# _html), and naming two matrix columns in the parenthetical rewrites that
# label for the winning household too -- a silent rewrite of a published page,
# on the one path this issue is not about. Counting rankings the parenthetical
# does not name would be worse: the card would claim tests it does not list.
# So the matrix stays ONE named scenario, scored at the standing the matrix as
# a whole supports (cheapest in one of two columns is not cheapest in the
# matrix -- the same rule section 4's row applies), and the label carves the
# won column out of its own absolutes with this clause. The winning path never
# reaches it: a split pair needs a trailing column, and every branch above the
# clause requires none.
def _matrix_split_clause(worst, strongest):
    """The exception clause for a matrix whose two columns disagree, or "".

    Only a pair that TRAILS in one column and is cheapest in the other needs
    it. A win/tie pair is counted as "tie" and the tie branches already say
    "level with a rival", which is true of the column that ties and understates
    nothing the reader is owed; a pair that agrees has no exception to carve.
    """
    if worst != "trails" or strongest == "trails":
        return ""
    return (", except in one of the battery×plan matrix's two columns, where it "
            + ("is the cheapest plan" if strongest == "win" else "ties for cheapest"))


def _plan_card_label(csv_standing, matrix_pair, wildcard):
    """Section 0's card label, FROM STANDINGS ALONE -- no artifact reads, so
    the whole product of standings that can reach it is enumerable against the
    English it produces (test_report_tokens.case_section_0s_card_is_true_of_
    every_ranking_it_can_be_handed walks all 108 of them).

    csv_standing:  data/plan_results.csv's ranking of this household's plan.
    matrix_pair:   data/battery_plan_matrix.json's two columns, (worst,
                   strongest), sorted by _bpm_standing_pair.
    wildcard:      (phrase, standing), or None when deep_results.json cannot
                   rank this plan against another -- it prices one plan, or
                   it carries a total that is not a finite number -- in which
                   case the scenario is DROPPED rather than counted, since a
                   ranking that could not be taken was not a test.

    The label states the strongest true summary and nothing above it: sole
    cheapest everywhere is "Best plan in every scenario tested"; a tie
    somewhere drops "best" for "cheapest ... level with a rival"; anything
    beaten counts instead of quantifying, and section 3's plan table has the
    ranking that produced the count. Every branch is a claim about HOW MANY of
    the scenarios NAMED in the parenthetical price this plan cheapest AND how
    many of those are ties, plus _matrix_split_clause's exception where the
    matrix is half won.

    A TIE IS NEVER LET READ AS A SOLE WIN, in any branch. The every-scenario
    branch refuses to say "Best plan" once anything ties and quantifies the
    ties instead; the partial branch used to print a bare count and did not,
    so a plan tying in two scenarios and beaten in a third published "Cheapest
    in 2 of the 3 scenarios tested (...) — beaten in the rest", asserting sole
    cheapest in two scenarios it only drew. The same silence made two
    different households one sentence: cheapest outright in two scenarios, and
    cheapest in one with a tie in another, were byte-identical labels. The tie
    count is stated wherever there is one to state. It cannot arise in the
    last branch -- a tie IS a cheapest standing, so nothing counted cheapest
    means nothing tied -- and the guard checks that rather than assuming it
    (test_report_tokens.case_section_0s_card_is_true_of_every_ranking_it_can_
    be_handed reads a tie count out of all four branches).
    """
    worst, strongest = matrix_pair
    scenarios = [("no-battery", csv_standing), ("battery×plan matrix", worst)]
    if wildcard:
        scenarios.append(wildcard)
    split = _matrix_split_clause(worst, strongest)
    tested = ", ".join(phrase for phrase, _standing in scenarios)
    standings = [standing for _phrase, standing in scenarios]
    total, cheapest_in = len(standings), sum(s != "trails" for s in standings)
    tied_in = sum(s == "tie" for s in standings)
    if cheapest_in == total and not tied_in:
        return f"Best plan in every scenario tested ({tested}) — the solid conclusion"
    if cheapest_in == total:
        return (f"Cheapest plan in every scenario tested ({tested}), level with a rival "
                f"in {tied_in} of the {total} — nothing priced beats it")
    if cheapest_in:
        level = (f", level with a rival in {tied_in} of those" if tied_in else "")
        return (f"Cheapest in {cheapest_in} of the {total} scenarios tested ({tested})"
                f"{level} — beaten in the rest{split}")
    return (f"Not the cheapest in any of the {total} scenarios tested ({tested}) "
            f"— a cheaper plan exists in each{split}")


def _s0_best_plan_card(ctx):
    """Section 0's plan card label -- the card whose fixed text read "Best plan
    in every scenario — the solid conclusion".

    "IN EVERY SCENARIO" IS A QUANTIFIER, and it was written as fixed markup
    over three rankings nothing checked. They are read now: the no-battery
    ranking (data/plan_results.csv, the same one both verdict sentences use),
    the battery×plan matrix (data/battery_plan_matrix.json -- BOTH of its
    columns, through _bpm_standing_pair, with a half-won matrix carved out of
    the label's absolutes rather than collapsed into a loss; see
    _matrix_split_clause), and section 9's wildcard workup
    (data/deep_results.json:wildcard). The scenarios NAMED in the label are
    exactly the ones scored, so the parenthetical cannot claim a test that did
    not happen.

    It adds no failure mode of its own. The two refusals it can inherit --
    a matrix that does not price this plan, a column that is not made of
    numbers -- belong to _bpm_best/_bpm_cheapest and _plan_ranking, all of
    which report-template.html already resolves for section 3 and section 4.
    """
    return _plan_card_label(_plan_standing(ctx, "S0_BEST_PLAN_CARD")[0],
                            _bpm_standing_pair("S0_BEST_PLAN_CARD"),
                            _wildcard_scenario(ctx))


_tok("S0_BEST_PLAN_CARD", kind="derived", get=_s0_best_plan_card,
     sources=["data/plan_results.csv (the household provider's total column)",
              "data/battery_plan_matrix.json:plans (both columns, via "
              "_bpm_standing_pair)",
              "data/deep_results.json:wildcard",
              "private/household.yaml:household.plan",
              "private/household.yaml:household.cca (which provider column ranks)"])


def _bpm_plans():
    return _json("battery_plan_matrix.json")["plans"]


def _bpm_best():
    plans = _bpm_plans()
    plan = hh1("household.plan")
    if plan not in plans:
        raise SystemExit(f"report_tokens: household plan {plan!r} not present in "
                          "battery_plan_matrix.json:plans")
    return plan, plans[plan]


_BPM_COLUMNS = (("no_battery", "without a battery"),
                ("with_battery", "with one battery"))


# ---------------------------------------------------------------------------
# TWO FIELDS PER CELL: THE CENTS RANK, THE DOLLARS DISPLAY
# (issue #141 adversarial review; re-based on issue #177).
#
# THE GENERATOR FIRST, per the rule this module keeps re-learning: never
# compare two artifact fields without opening the script that writes both and
# recording WHICH relationship they are in. analysis/battery_plan_matrix.py
# bills one year, from one 15-minute trace, through one function (`bill_plan`)
# for every plan it prices. Two cells of the same column differ only in the
# plan's rate table; the two columns differ only in whether the dispatched
# battery trace or the raw one was billed.
#
#   RELATIONSHIP: the SAME QUANTITY, INDEPENDENTLY COMPUTED per plan. Neither
#   cell is derived from the other, neither is clamped, tuned or fitted to
#   this household, and no cell is a scenario the others are measured against.
#   So a difference between two cells in one column is a real difference of
#   two modeled bills.
#
# Each modeled bill is written TWICE, in the last lines of the generator's
# loop:
#
#       plans[plan] = {"no_battery": round(no_b), "with_battery": round(with_b),
#                      "battery_value": round(no_b - with_b),
#                      "no_battery_cents": cents(no_b),
#                      "with_battery_cents": cents(with_b),
#                      "battery_value_cents": cents(no_b) - cents(with_b)}
#
# The bare field is the bill rounded to WHOLE DOLLARS: what section 4's table
# prints, and what every SIZE below is quoted from. Its _cents twin is the
# same bill in integer cents: what every RANKING below is taken on. The two
# jobs sat on one field until issue #177, and one field could not do both.
#
# IDENTITY -- who is cheapest, which plans tie for it, whether that set
# changes with a battery -- is decided on the cents (_bpm_cheapest and
# _bpm_rivals, through _bpm_column_cents). The whole-dollar cells settle an
# order only when they differ: round() is non-decreasing, so 101 against 100
# is a real order, but 100 against 100 covers two bills up to a dollar apart
# in either direction, and ranking on the cells called that a tie. Two bills
# a few cents apart round to the same dollar; a battery that flips two plans
# by cents leaves every dollar cell where it was; and the heading reported a
# tie where there was an order, or an unchanged order where the winner had
# changed. On the cents a tie is two totals equal to the cent, which is
# _BPM_MATERIAL_USD: a bill is settled in cents, so two totals that agree to
# the cent are one bill and two that differ by one are not. That is a fact
# about what a bill can carry, not a rounding this artifact applied, and
# nothing wider was derived from evidence. A band on "cheapest" was tried
# under #141 and admitted a plan the column ranks second into the winners'
# set; the cents make a band unnecessary rather than merely wrong.
#
# SIZE is still quoted from the whole-dollar cells, on purpose. They are the
# figures the table under the heading prints; section 3's table prints the
# same margins off plan_results.csv to the dollar; section 0 quotes the
# runner-up margin again. One quantity, one figure, everywhere the reader
# meets it (CLAUDE.md section 3). A size taken from the cents and rounded on
# its own can sit a dollar from the difference of the two cells beside it
# (this household's with-battery margin is $1,611.47 by the cents and $1,612
# by the cells), which would be two figures for one quantity in one section.
# So the sizes keep the whole-dollar cells, and the hedges those cells need:
# |stored - modeled| <= $0.50 per cell, so a DIFFERENCE of two cells carries
# twice that:
#
#       |(c_b - c_a) - (t_b - t_a)|  <=  $0.50 + $0.50  =  $1.00
#
# A stored $1 gap is a real gap of about a cent to just under $2, and a
# stored $0 gap -- which the cents may well rank -- a real gap of under $1
# either way. So "B is cheaper than A" is exact (the cents say so) and "B is
# $1/yr cheaper than A" is not, and a sentence that SIZES a lead has to
# hedge where a sentence that merely names its holder does not.
#
# PER COLUMN, never across columns. The bound above is for two cells rounded
# the same way inside one column; the no-battery and with-battery columns are
# different bills and nothing here compares one against the other.

# A tie is two totals equal to the cent: the unit the artifact's _cents
# fields carry and the resolution a bill is settled in. Not a rounding band.
_BPM_MATERIAL_USD = 0.01
_BPM_MATERIAL_CENTS = round(_BPM_MATERIAL_USD * 100)

# The most a stored DIFFERENCE of two whole-dollar cells can be out by:
# $0.50 + $0.50. A SIZE bound, never a tie-break -- which bill is smaller is
# settled by the cents, so nothing that decides WHO leads may test against
# this.
_BPM_TIE_USD = 1.0

# The same arithmetic one level up, for a claim about a GAP BETWEEN GAPS: the
# widens/narrows verb compares (runner-up - this plan) without a battery
# against the same difference with one, so four rounded cells, four times the
# per-cell error. The two gaps it is printed between are whole-dollar
# figures, and a verb saying one grew has to be true of the figures beside
# it, so this bound gates the verb on the cells it quotes.
_BPM_GAP_TIE_USD = 4 * 0.5   # == 2 * _BPM_TIE_USD


def _bpm_column_cents(token, column, rows, subject):
    """{plan: integer cents} for the plans in `rows`, one ranked column of
    battery_plan_matrix.json, checked before anything is ranked on it.

    THE CELLS CHECKED ARE THE CELLS RANKED, and both fields of each: the
    cents because they are what min() and the tie filter read, and the
    whole-dollar cell because it is what the caller then quotes and what
    section 4's table prints beside the standing. A nan in either is refused
    here, naming `token` and `subject`, for the reason _bpm_rivals records: a
    nan does not lose a ranking, it makes the winner depend on dict order.

    THE TWO FIELDS DESCRIBE ONE BILL, and a pair that does not is refused
    too. battery_plan_matrix.py writes the dollar cell as round(x) and the
    cents as round(x * 100), so |cents / 100 - dollars| <= $0.50 for every
    cell it has ever written. A pair further apart was not written by the
    generator -- a hand edit, or an artifact with one field updated and the
    other left behind -- and ranking it would publish a standing off the
    field the reader is not looking at."""
    key = f"{column}_cents"
    # A matrix written before issue #177 has no _cents fields at all. That is
    # not a bad cell, it is an artifact of the wrong shape, and the refusal
    # has to name the remedy rather than report a None it cannot settle.
    missing = [p for p, row in rows.items() if key not in row]
    if missing:
        raise SystemExit(
            f"report_tokens: {token} cannot rank data/battery_plan_matrix.json's "
            f"{column} column: plans.{missing[0]} has no {key} field (missing for "
            f"{', '.join(missing)}): missing its cents field (an artifact from "
            "before issue #177, which added the integer-cents fields the ranking "
            "reads, or a hand edit). Regenerate it with battery_plan_matrix.py "
            "(the private/verify sandbox pattern in CLAUDE.md's Commands section)")
    _require_finite(token, subject,
                    **{f"{p}_{column}": row.get(column) for p, row in rows.items()},
                    **{f"{p}_{key}": row.get(key) for p, row in rows.items()})
    out = {}
    for p, row in rows.items():
        c, d = row[key], row[column]
        if isinstance(c, bool) or not isinstance(c, int) or abs(c / 100 - d) > 0.5 + 1e-9:
            raise SystemExit(
                f"report_tokens: {token} cannot rank data/battery_plan_matrix.json's "
                f"{column} column: plans.{p}.{key} is {c!r} against plans.{p}.{column} "
                f"{d!r}, and the whole-dollar cell is not the rounding of its cents "
                "twin. battery_plan_matrix.py writes both from one bill, so this matrix "
                "was hand-edited or half-updated; regenerate it")
        out[p] = c
    return out


def _best_plan_matrix_cell(token, key):
    """A BEST_PLAN_*_MODELED / BATTERY_VALUE_BEST_PLAN figure: one cell of the
    household's own row in data/battery_plan_matrix.json.

    THE CHROME GATE THAT USED TO STAND HERE IS GONE (issue #178), because the
    chrome it was compensating for is gone. These three tokens are the cells
    of section 4's household row, and report-template.html used to open that
    row as a fixed `<tr class="win">` -- markup ASSERTING this household is
    on the plan the matrix prices cheapest, in a form no token could reach.
    No figure rendered into a cell could make that assertion true, so the
    three tokens refused whenever the matrix ranked this household second,
    PER COLUMN. A refusal is a token-resolution failure, which stops
    generate_report.py before it writes any index.html at all, so a household
    second in EITHER column got no report -- precisely the household section
    4 exists to help, and the trade the old docstring here recorded as
    deliberate while naming the template as the place to fix it.

    The row now opens `<tr class="{{S4_ROW_CLASS}}">`, and that token states
    both columns' standings off the same two columns (see _s4_row_class).
    There is no false sentence left for these figures to be rendered into: a
    runner-up's modeled bills are as real as a winner's, and showing them
    beside its standing is what the row is for. So they render.

    WHAT STILL REFUSES, because each of these is still true and none of them
    is about the chrome:

      * a household plan the matrix does not price, and a matrix with no
        plans in it at all -- both from _bpm_best(), which cannot return a
        row that is not there;
      * THIS TOKEN'S OWN CELL being non-finite, checked below by name.

    What is NOT checked here any more is the rest of the COLUMN. Ranking the
    columns is now S4_ROW_CLASS's work and it refuses a column that is not
    made of numbers (through _bpm_cheapest), so a matrix with a nan in a
    rival's cell still fails the report closed -- at the token that reads
    that cell, rather than at three tokens that do not. Each token guards
    what it prints.
    """
    plan, row = _bpm_best()
    # THE CELL THIS TOKEN ACTUALLY PRINTS, checked by name.
    #
    # This check used to sit after a loop that verified six OTHER numbers,
    # and BATTERY_VALUE_BEST_PLAN went out past it unchecked: `battery_value`
    # is a third field, in neither ranked column, so the loop's finiteness
    # test never covered it (issue #131 review round 5, finding 2). A guard
    # that checks its neighbours and not its own return value is the shape
    # that review kept finding, which is why this one is anchored on `key` --
    # the field the token returns -- and not on a column that happens to
    # contain it.
    cell = row[key]
    _claim(token, f"what data/battery_plan_matrix.json prices {plan}'s {key} at",
           SUPPORTED if _finite(cell) else NOT_DETERMINED,
           f"data/battery_plan_matrix.json:plans.{plan}.{key} is {cell!r}")
    return cell


# usd0_signed, same reason again: both cells are modeled annual BILLS under
# a plan, and a battery-plus-solar house on the right tariff can model below
# zero.
_tok("BEST_PLAN_NOBATT_MODELED", kind="derived",
     get=lambda ctx: _best_plan_matrix_cell("BEST_PLAN_NOBATT_MODELED", "no_battery"),
     sources=["data/battery_plan_matrix.json:plans"], fmt="usd0_signed")
_tok("BEST_PLAN_BATT_MODELED", kind="derived",
     get=lambda ctx: _best_plan_matrix_cell("BEST_PLAN_BATT_MODELED", "with_battery"),
     sources=["data/battery_plan_matrix.json:plans"], fmt="usd0_signed")
_tok("BATTERY_VALUE_BEST_PLAN", kind="derived",
     get=lambda ctx: _best_plan_matrix_cell("BATTERY_VALUE_BEST_PLAN", "battery_value"),
     sources=["data/battery_plan_matrix.json:plans"], fmt="usd0_signed")


def _bpm_rivals(token, column):
    """The SET of OTHER plans battery_plan_matrix.json prices cheapest in
    `column` -- the runner-up, or all of them where the column ties.

    A SET, for _bpm_cheapest's reason one rank down: at a tie there is more
    than one cheapest rival, and collapsing that to a single name lets the
    caller's choice of name -- not the artifact -- decide things. Since issue
    #141's per-column fix that matters twice over, because S4_VERDICT_SHORT
    now asks whether the runner-up is THE SAME PLAN in both columns, and two
    rivals storing the same cell must not be able to answer that by which key
    happened to sort or hash first.

    "Cheapest" is taken on the CENTS, exactly as in _bpm_cheapest and for
    the same reason (issue #177): the whole-dollar cells cannot separate two
    bills that round the same, and the cents can. A rival within a cent of
    the minimum ties for it; one a cent or more above it came from a dearer
    bill. SIZE is still quoted from the whole-dollar cells by both callers,
    hedged separately.

    The one refusal is a matrix with no other plan in it at all: there is then
    no runner-up to name and no gap to take.

    Ranked on the matrix's OWN columns, not plan_results.csv's
    (battery_plan_matrix.py ties the two out in-script), because these columns
    are what the sentences downstream quote.

    NON-FINITE CELLS ARE REFUSED HERE, before the ranking runs, and `token`
    exists so that refusal can name the caller (issue #141 review round 3).
    This function's whole output is an ordering -- min() over the rival cells,
    then an `==` filter for ties -- and every comparison a nan takes part in
    is False, so a nan does not lose the min(), it makes the WINNER depend on
    dict order. The old note here said the callers guarded it; they did not.
    PLAN_MARGIN_VS_RUNNER_UP _require_finite's its MARGIN, which stays finite
    when a nan cell hands the runner-up slot to some other plan, so it
    published a real margin against a plan that is not the runner-up. A
    guarantee has to live where the ordering is taken.

    THE CELLS CHECKED ARE THE CELLS RANKED: `others` in `column`, both
    fields of each (_bpm_column_cents), which is exactly what min() and the
    tie filter read. The household's OWN cell is not ranked here at all -- it
    is subtracted from the return value by both callers, each of which
    _require_finite's that difference immediately and by name
    (S4_VERDICT_SHORT its two gaps, PLAN_MARGIN_VS_RUNNER_UP its margin), so
    a nan there still refuses naming the gap it broke rather than a column it
    never entered.

    With the column finite the filter cannot come back empty: the minimum is
    within a cent of itself.
    """
    plan, _best = _bpm_best()
    others = {k: v for k, v in _bpm_plans().items() if k != plan}
    if not others:
        raise SystemExit(f"report_tokens: battery_plan_matrix.json prices only {plan!r}, "
                          "so there is no runner-up plan to measure a margin against")
    cents = _bpm_column_cents(
        token, column, others,
        f"which other plan the matrix prices cheapest in its {column} column")
    cheapest = min(cents.values())
    return {p for p, c in cents.items() if c - cheapest < _BPM_MATERIAL_CENTS}


def _runner_up(token, column="no_battery"):
    """ONE cheapest other plan in `column`, whether or not the household's own
    plan leads it.

    `token` is the caller's own name, passed straight through to _bpm_rivals
    so its finiteness refusal says which token was being resolved.

    Both callers -- S4_VERDICT_SHORT and PLAN_MARGIN_VS_RUNNER_UP -- describe
    the difference as this plan's "lead" / "margin", words that are false if
    the runner-up prices at or below it. That used to be refused here, which
    took the whole report down for a household on a plan the matrix does not
    put first. The gap is a real, quotable figure at every sign, so both
    callers now word themselves off its sign instead (issue #131 review).

    PER COLUMN, and the default is no_battery only because
    PLAN_MARGIN_VS_RUNNER_UP is declared as a no-battery margin. It used to be
    hardcoded to that column and S4_VERDICT_SHORT reused the answer for BOTH
    of its clauses, which is the defect issue #141's review found: with
    rivals at 200/200 and 300/150 against a household at 100/100, the runner-up
    is the first plan without a battery and the SECOND with one, and quoting
    the first for both published "leaves the lead at $100/yr against $100/yr"
    while the real margin against the with-battery runner-up had halved to $50.

    WHICH of several tied rivals gets named is settled by sorted() rather than
    by dict insertion order. That is a real, if small, improvement -- insertion
    order is the JSON's key order, which is not a fact about the household --
    and it is all that is needed here, because tied rivals are equal to the
    cent, so the figure this returns is the same bill whichever tied name is
    picked (two bills within a cent can still round to different dollars
    across a half-dollar, which is the same dollar the size hedges already
    cover). The decision that a tie could actually corrupt, "is the runner-up
    the same plan in both columns", is not taken on this function's return
    value at all: it is taken on _bpm_rivals' sets.
    """
    name = sorted(_bpm_rivals(token, column))[0]
    return name, _bpm_plans()[name]


def _bpm_cheapest(token, column):
    """The SET of plans battery_plan_matrix.json prices cheapest in `column`.

    A set and not a name: at a tie there is more than one cheapest plan, and
    collapsing that to whichever key sorted first would invent a ranking
    change out of a tie (or hide one behind it). Callers compare the sets.

    `token` names the caller in the refusal rather than being hardcoded here:
    a nan in the column is a real fail-closed condition, and the message has
    to name the token that was being resolved, not the first one that ever
    used this helper.

    "Cheapest" is taken on the artifact's CENTS fields, not its whole-dollar
    cells (issue #177), and a plan is in the set when its total is within
    _BPM_MATERIAL_USD -- one cent, the resolution a bill is settled in -- of
    the column's minimum. On integer cents that is equality. It is a
    materiality threshold and not a rounding band: two totals that agree to
    the cent are one bill, and two that differ by a cent are not, so nothing
    the artifact can express sits between "tied" and "ordered". Widening it
    to a band -- every plan within $1.00 of the minimum -- was tried under
    issue #141 and is wrong: it puts a plan the column ranks second into a
    set the callers read as "the cheapest plans", which is a claim about
    ORDER. The whole-dollar cells were the reason a band was ever tempting
    (two bills that round the same read as a tie there) and the cents remove
    the reason; the SIZE of a gap is still quoted off the dollar cells, and
    the callers hedge that separately (the derivation above).
    """
    cents = _bpm_column_cents(
        token, column, _bpm_plans(),
        f"which plan the matrix prices cheapest in its {column} column")
    cheapest = min(cents.values())
    return {p for p, c in cents.items() if c - cheapest < _BPM_MATERIAL_CENTS}


# The three standings ONE COLUMN of the matrix can put the household's plan
# in, ORDERED WORST FIRST. A column settles three things and only two of them
# are a win or a loss:
#
#   trails  some rival stores less. The plan is not cheapest in this column.
#   tie     the plan stores this column's minimum and at least one rival
#           stores it too. A tied plan IS a cheapest plan -- which is why it
#           is not "trails" -- but it is not the only one.
#   win     the plan stores the minimum and no other plan does.
_S4_COLUMN_STANDINGS = ("trails", "tie", "win")

# The same three words section 3 ranks the CSV in, ordered the other way round.
# Section 0's card scores a matrix COLUMN against a CSV standing and a wildcard
# standing in one count, so the two vocabularies have to be the same set or the
# card is counting a state it cannot read. Checked at import rather than at each
# caller: this is a fact about two tuples, and the runtime guard it replaces
# (_matrix_standing's, which parsed a standing back out of a CSS class name)
# only existed because the card used to read this ranking through S4_ROW_CLASS.
#
# AN `if ... raise`, NOT AN `assert`, and the difference is the whole point of
# a guard whose job is to stop a card scoring a standing it cannot read.
# `python -O` compiles an assert statement out of the bytecode entirely, so the
# check would be absent in exactly the run where nothing else is watching --
# the card would go on counting a vocabulary that no longer matches and publish
# a label off it. A raise survives -O. SystemExit and not AssertionError
# because this module answers a condition it cannot honestly work around with
# SystemExit everywhere else (resolve_token, _plan_ranking, _bpm_best,
# _bpm_standing_pair), and it names itself in the message the way they do: an
# import-time refusal is what stops report_blocks, generate_report and the
# suites, so the message has to say which module refused and why.
if set(_S4_COLUMN_STANDINGS) != set(_PLAN_STANDINGS):
    raise SystemExit(
        "report_tokens: the matrix's per-column standings "
        f"{_S4_COLUMN_STANDINGS} and the CSV's {_PLAN_STANDINGS} are no longer the same "
        "vocabulary, so S0_BEST_PLAN_CARD cannot score them in one count")


def _bpm_column_standings(token):
    """[(column, phrase, standing)] -- where battery_plan_matrix.json puts the
    household's plan in EACH of its columns, in _BPM_COLUMNS order.

    ONE RANKING OF THE MATRIX, READ BY BOTH SENTENCES THAT QUOTE IT. Section
    4's row class needs the PAIR (sorted worst first and joined, so a badge
    says only what both columns support) and section 0's card needs each
    column ON ITS OWN (so a count is a count of rankings, not of artifacts).
    Those are two views of one three-way test, so the test is taken here,
    once. Two independent rankings of the same two columns drift over exactly
    the cases that matter -- whether a tie counts as cheapest, which column
    decides -- which is the rule _s4_row_class's docstring already keeps
    against the heading directly above it.

    Ranked through _bpm_cheapest, so its refusals stand for both callers: a
    column that is not made of numbers, and (through _bpm_best) a household
    plan the matrix does not price at all. `token` names the caller in those
    refusals.

    Identity on the CENTS (issue #177): a plan above the column's minimum by
    a cent or more came from a dearer bill, and plans equal to the cent are a
    tie. _BPM_TIE_USD bounds a SIZE quoted off the whole-dollar cells and has
    no business here.
    """
    plan, _row = _bpm_best()
    out = []
    for column, phrase in _BPM_COLUMNS:
        winners = _bpm_cheapest(token, column)
        out.append((column, phrase,
                    "trails" if plan not in winners
                    else "tie" if len(winners) > 1 else "win"))
    return out


def _bpm_standing_pair(token):
    """(worst, strongest) -- the two columns' standings, sorted worst first.

    A LIST SORTED, never a set: the two columns agreeing is a state of its own
    ("win", "tie", "trails") and not a duplicate to be collapsed away.

    THE PAIR IS THE SHARED FACT. Section 4's row class is the pair joined, and
    section 0's card counts the WORSE of it while carving out the stronger
    column when they disagree -- two readings of one ranking, both taken here
    so a tie cannot be answered one way by the card and another by the row a
    screen below it.

    Exactly two, checked rather than assumed: min() used to catch the empty
    case by raising ValueError and nothing at all caught a third column, which
    would have silently produced "trails-tie" from three standings and a card
    clause that says "two columns" over a table with more.
    """
    standings = sorted((s for _column, _phrase, s in _bpm_column_standings(token)),
                       key=_S4_COLUMN_STANDINGS.index)
    if len(standings) != 2:
        raise SystemExit(
            f"report_tokens: {token} states one standing per battery column and "
            f"report_tokens._BPM_COLUMNS now names {len(standings)} of them "
            f"({[c for c, _p in _BPM_COLUMNS]}); section 4's row class is a pair and "
            "section 0's card's split clause counts two columns in as many words, so "
            "the vocabulary in _S4_ROW_CLASSES, the clause in _matrix_split_clause and "
            "the rules in report-template.html's <style> block all have to be "
            "re-derived before either can name a state")
    return tuple(standings)


# The states section 4's household ROW can be in, as the CSS class names
# report-template.html styles: ONE PER UNORDERED PAIR of the two columns'
# standings, each named worst-standing-first, the pairs ordered worst first.
#
# NOT THE WEAKEST OF THE TWO COLUMNS, which is what this was and why it had
# to change. The row spans both columns, so a class carrying only the weaker
# standing states something FALSE about the stronger one, and the stylesheet
# prints that falsehood: a household alone cheapest without a battery and
# beaten with one resolved "trails", and the "trails" badge stamped the
# plan-name cell "not the cheapest" -- beside a no-battery cell that IS the
# cheapest in its column. That is issue #178's own defect (markup
# asserting a standing this household's cells do not carry) one state along.
# The mirror is the same thing pointing the other way: a plan alone cheapest
# in one column and tied in the other took "tie", badging the whole row "ties
# for cheapest" over a column it wins outright.
#
# So the class carries BOTH standings and every badge states only what both
# columns support. SIX, because two columns drawn from three standings make
# six unordered pairs, and the row is symmetric in them: WHICH column is
# which is already on the page twice -- in the two cells the badge sits
# beside, and in S4_VERDICT_SHORT's own clauses ("... without a battery, and
# ... with one") -- so naming it here would buy nine classes and three more
# badges to repeat what the reader is already looking at.
#
# DERIVED from the standings rather than written out, so no state can enter
# this vocabulary without a pair of column standings that reaches it, and
# none can leave it while a pair still does. The 9-way product of the two
# columns is driven against it in
# case_section_4s_row_class_is_a_state_the_stylesheet_can_paint, which also
# holds every member to a paint rule in report-template.html's own <style>
# block and to the badge text S4_ROW_PLAN_CELL renders beside the plan name.
_S4_ROW_CLASSES = tuple(
    worst if worst == strongest else f"{worst}-{strongest}"
    for i, worst in enumerate(_S4_COLUMN_STANDINGS)
    for strongest in _S4_COLUMN_STANDINGS[i:])


def _s4_row_class(ctx):
    """The CSS class on section 4's household row: one of _S4_ROW_CLASSES.

    WHAT THIS TOKEN IS FOR (issue #178). The row used to open as a fixed
    `<tr class="win">`, and `tr.win td` paints it as the winner. That is a
    CLAIM about this household -- the matrix prices its plan cheapest -- made
    in markup no token could reach, so the three cells inside it refused
    rather than render figures the row around them contradicted, and a
    household the matrix ranks second in either column got no report at all.
    The claim now has a token, so it can come out true, false, or a tie, and
    the report is written either way.

    THE CLASS IS THE PAIR OF STANDINGS, not the weaker of them. One row spans
    two battery columns, and a class reporting one standing for both prints a
    badge that is false about the other -- "not the cheapest" beside a cell
    that is the cheapest in its column, or "ties for cheapest" beside one the
    plan wins outright. So the two columns' standings (_S4_COLUMN_STANDINGS:
    trails / tie / win) are both carried, sorted worst first and joined, and
    the badge S4_ROW_PLAN_CELL prints for each state (_S4_ROW_BADGE_TEXT,
    keyed by this class) says only what BOTH columns support. The nine
    combinations, and the class each resolves to:

        no battery   with battery   class         what its badge asserts
        ----------   ------------   -----------   -----------------------------
        win          win            win           cheapest, alone, both columns
        win          tie            tie-win       cheapest in both, tied in one
        tie          win            tie-win       "
        tie          tie            tie           tied for cheapest in both
        win          trails         trails-win    cheapest in one column only
        trails       win            trails-win    "
        tie          trails         trails-tie    tied cheapest in one only
        trails       tie            trails-tie    "
        trails       trails         trails        cheapest in neither column

    Every badge is a statement about HOW MANY of the two columns price this
    plan cheapest, and in how many of those it is the only one -- which is
    exactly what the pair records, so it is true of both members of every
    pair that has two. WHICH column is which is deliberately not in the
    badge: the reader is looking at both cells, and S4_VERDICT_SHORT names
    the columns in as many words directly above the table.

    RANKED THROUGH _bpm_cheapest, the helper S4_VERDICT_SHORT decides its
    Yes/No on, and never through a second ranking of the same columns. The
    heading and the row directly beneath it are read together or not at all
    (issue #141 review round 3), and two independent rankings of one artifact
    drift over exactly the cases that matter: whether a tie counts as
    cheapest, which column decides. One helper, one tie test on the cents,
    one answer for both.

    Identity on the CENTS, with min() and a one-cent tie (issue #177): the
    whole-dollar cells the table prints cannot separate two bills that round
    the same, and the artifact's _cents twins can (the derivation above).
    _BPM_TIE_USD bounds a SIZE and has no business here -- reading it into
    "cheapest" is what once admitted a runner-up into a winners' set.

    The refusals are the ones underneath it: a column that is not made of
    numbers (_bpm_cheapest -- a nan equals nothing, so it would not lose the
    ranking, it would empty it), and a household plan the matrix does not
    price at all (_bpm_best). Neither leaves a standing this token could
    state honestly.
    """
    # Off _bpm_standing_pair, which section 0's card reads the same two columns
    # through: the pair this class is built from and the standing that card
    # counts are one ranking seen twice, and a second ranking here would
    # eventually answer a tie differently from the card a screen above it.
    # That helper also owns the "exactly two columns" refusal, for both.
    return _s4_row_state("S4_ROW_CLASS")


def _s4_row_state(token):
    """The row's state as its class name, off _bpm_standing_pair.

    ONE FUNCTION FOR THE CLASS AND THE BADGE. S4_ROW_CLASS paints the row and
    S4_ROW_PLAN_CELL writes the badge beside the plan name, and the badge is
    what the class stands for; both read the state here, so the two cannot
    disagree about which of the six states this household is in. `token`
    names the caller in the refusals underneath."""
    worst, strongest = _bpm_standing_pair(token)
    return worst if worst == strongest else f"{worst}-{strongest}"


# fmt="raw", and THE SEAM GUARD HAS NOTHING TO READ FOR IT -- said here
# rather than left for whoever next wonders why this token is not in the
# tables. This value lands inside an HTML attribute, and the three seam
# classes test_report_tokens.py checks at every token seam (a doubled sigil,
# a lost dimension, a figure echoed beside itself) are all anchored on a
# FIGURE: a CSS class name has no digits, no unit, and no dimension a
# declared format could say it lost, so all three are inert on it and
# _SEAM_FMT_DIMENSIONS -- derived by running the numeric formatters -- has no
# entry for "raw" by construction. The format spec is a statement that there
# is nothing numeric here, not a dimension the guards can use.
#
# What an attribute token DOES need guarding is that its value is a class the
# stylesheet paints: an unstyled class name is not a broken render, it is a
# runner-up's row drawn exactly like every other row, which is the silent
# half of the defect this token exists to fix.
# case_section_4s_row_class_is_a_state_the_stylesheet_can_paint holds the
# whole vocabulary to report-template.html's own <style> block.
#
# attribute_only=True: this value is markup, not language. See
# is_attribute_only() below for what the flag does and what checks it.
_tok("S4_ROW_CLASS", kind="derived", get=_s4_row_class, fmt="raw",
     attribute_only=True,
     sources=["data/battery_plan_matrix.json:plans (both columns)",
              "private/household.yaml:household.plan"])


# WHAT EACH ROW STATE SAYS BESIDE THE PLAN NAME (issue #198). Keyed by the
# class _s4_row_state resolves, so the badge and the paint come off one
# decision. Every badge states how many of the matrix's two columns price
# this plan cheapest and in how many of those it is the only one -- which is
# exactly what the pair of standings records, so each is true of both members
# of every pair that reaches it (the table in _s4_row_class's docstring).
# "win" carries None: a sole cheapest plan in both columns has nothing to
# qualify, and the published row is the bare plan name.
#
# TEXT IN THE DOCUMENT, NOT CSS. These used to be `tr.<state>
# td:first-child::after{content:"..."}` rules in report-template.html's
# <style> block. Generated ::after content never enters the DOM: it is not
# selectable, not copied, dropped by text extraction and reader modes, and --
# the reason it moved -- outside every guard in this repo that reads markup
# text (the verdict and heading cases, the density cap, the figure sweeps,
# the humanizer pass). A substantive claim about this household's rate plan
# was being made where nothing could check it. It is a token now, rendered
# as text in the row's own cell, and
# test_report_tokens.case_section_4s_row_class_is_a_state_the_stylesheet_
# can_paint reads it back out of the rendered row against the nine-way
# matrix standings.
_S4_ROW_BADGE_TEXT = {
    "win":        None,
    "tie-win":    "cheapest in both columns, tied in one",
    "tie":        "tied for cheapest in both columns",
    "trails-win": "cheapest in one column only",
    "trails-tie": "tied for cheapest in one column only",
    "trails":     "not the cheapest in either column",
}
# `if ... raise`, not `assert`, for the reason the standings check above
# gives: -O would compile an assert out, and a state with no badge entry
# would then reach a reader as a KeyError inside resolve_token instead of a
# named refusal at import.
if set(_S4_ROW_BADGE_TEXT) != set(_S4_ROW_CLASSES):
    raise SystemExit(
        "report_tokens: _S4_ROW_BADGE_TEXT names the states "
        f"{sorted(_S4_ROW_BADGE_TEXT)} while S4_ROW_CLASS can reach "
        f"{list(_S4_ROW_CLASSES)}; a state with no badge is a row whose class "
        "the page paints and whose standing it does not say")


def _s4_row_plan_cell(ctx):
    """Section 4's plan-name cell: the household's plan, and after it the
    badge the row's class implies -- as text (issue #198).

    THE WIN STATE IS THE BARE PLAN NAME. A sole cheapest plan in both columns
    has nothing to qualify, so the cell is exactly what {{BEST_PLAN}} used to
    render there and the published row does not move
    (test_report_tokens.case_section_4s_published_row_round_trips_into_
    index_html). Every other state appends its badge after
    _ROW_BADGE_SEPARATOR.

    ONE CELL TOKEN RATHER THAN A SEPARATE BADGE TOKEN AFTER {{BEST_PLAN}},
    for two reasons that are both guards. generate_report.render() escapes
    every token value, so no token can emit the <span> a badge element would
    need; and a badge token would resolve to "" in the win state, which
    test_report_tokens.case_every_non_gap_token_resolves_to_a_non_empty_
    string_on_the_real_archive refuses -- rightly, since an empty value that
    publishes silently is the shape issue #196 removed from section 3's tool
    verdict. The plan name is the non-empty part, so the cell is one value.

    Reads the state through _s4_row_state, the function S4_ROW_CLASS reads
    it through, so the badge is the claim the class stands for and cannot
    say otherwise.
    """
    plan = _best_plan(ctx, "S4_ROW_PLAN_CELL")
    badge = _S4_ROW_BADGE_TEXT[_s4_row_state("S4_ROW_PLAN_CELL")]
    return plan if badge is None else f"{plan} {_ROW_BADGE_SEPARATOR} {badge}"


_tok("S4_ROW_PLAN_CELL", kind="derived", get=_s4_row_plan_cell,
     sources=["private/household.yaml:household.plan",
              "private/household.yaml:household.cca (which provider column ranks)",
              "data/plan_results.csv (the ranking that establishes the plan is priced)",
              "data/battery_plan_matrix.json:plans (both columns, for the badge)"])


def _s4_verdict_short(ctx):
    """Section 4's in-heading verdict.

    THE PREFIX ANSWERS THE HEADING'S OWN QUESTION (issue #141). The template
    reads "Does a battery change which plan is best? {{S4_VERDICT_SHORT}}", so
    Yes/No has to answer THAT -- whether the plan the matrix prices cheapest
    differs between its two columns. It used to be spelled `widened`, the same
    test as the widens/narrows verb below, which answers a different question
    (does the battery grow the gap): with this household's artifact both gaps
    grow, so the heading published "Yes" directly above a section concluding
    that the plan choice does not change. The two decisions are now taken
    separately, off _bpm_cheapest (a ranking, at both battery states) and off
    the gaps respectively.

    EACH DECISION IS TAKEN ON THE FIELD THAT CAN CARRY IT (issue #141
    adversarial review, re-based on issue #177). WHICH plan is cheapest, and
    whether this plan leads, trails or ties its rival in a column, are read
    off the artifact's integer-cents fields (_bpm_cheapest, _bpm_rivals, and
    the cents difference stands() takes its verb from), where a tie is two
    bills equal to the cent. HOW BIG a lead is, and whether a lead grew, are
    quoted off the whole-dollar cells the table under this heading prints,
    so the heading and the table cannot show the reader two figures for one
    margin -- and those cells need hedging: a stored $1 lead is a real lead
    of a cent to just under $2, a stored $0 lead the cents rank is a real
    lead of under $1, and a stored $1 change in a lead is four roundings deep
    and may not have happened at all. So the sizes are bounded against
    _BPM_TIE_USD (two cells) and the widens/narrows verb against
    _BPM_GAP_TIE_USD (four).

    THE RUNNER-UP IS PER COLUMN (issue #141 adversarial review). The rival
    this sentence measures against is selected inside each column separately,
    and the plan is compared against the rival that column actually ranks
    second. One rival ranked on no_battery used to be reused for both clauses,
    which quoted a with-battery figure against a plan that was not the
    with-battery runner-up; see the worked example in the body. When the two
    columns disagree about who the runner-up is, the sentence says so and
    names both, and it drops the widens/narrows/leaves verbs entirely --
    those are claims about ONE comparison priced twice, and a number that
    moved because the opponent changed is not that claim.

    THE NOUN AND THE SIGIL are a separate, earlier fix. "lead" and "widens
    ... lead" are false unless this plan leads at BOTH battery states, and the
    previous version tested only the no-battery gap -- so a plan leading by $200 without
    a battery and TRAILING by $500 with one still published "narrows EV-TOU-5's
    lead over EV-TOU-2 from $200/yr to $-500/yr": a lead that is not one, and a
    minus sign inside the dollar sigil (issue #131 review round 2, finding 5;
    the same commit fixed exactly this in _plan_margin_vs_runner_up and in the
    branch beside this one). Unless both gaps are positive it now states where
    the plan actually stands at each battery state, and every signed figure in
    this module goes through _usd0 / _usd0_signed rather than an inline
    f"${...}".
    """
    plan, best = _bpm_best()
    # THE RUNNER-UP IS TAKEN PER COLUMN (issue #141 adversarial review). One
    # _runner_up() call, ranked on no_battery, used to supply the rival for
    # BOTH clauses. But the cheapest rival can differ between the columns --
    # that is the whole point of a matrix that prices a battery under three
    # plans -- and when it does, quoting the no-battery rival with the
    # with-battery gap compares this plan against a plan that is not the one
    # the second figure was taken from. Worked example, all three plans valid:
    # us 100/100, B 200/200, C 300/150. The old code published "leaves
    # EV-TOU-5's lead over B at $100/yr against $100/yr" while the real
    # with-battery margin -- against C, the with-battery runner-up -- was $50,
    # half of it, and a lower C hides a near-tie entirely. The matrix rendered
    # directly below the heading shows all six cells, so the sentence was also
    # contradicting the table under it.
    #
    # GUARD DISCIPLINE, which case is this: DIFFERENT SCENARIOS. The two
    # columns are two different bills of the same year (battery / no battery)
    # under the same plan set, written by one run of battery_plan_matrix.py.
    # Neither column is derived from the other, neither is clamped, and no
    # cross-column arithmetic happens below -- each gap is a difference of two
    # cells INSIDE one column, and the only cross-column comparison left is
    # the widens/narrows verb, which is gated separately and only ever fires
    # when both columns measure against the SAME rival.
    #
    # SAME RIVAL OR NOT is decided on the two SETS, never on the two names.
    # A shared plan means one rival is a cheapest rival in both columns, so
    # there is a single comparison to talk about and the pre-existing wording
    # holds. Disjoint sets mean no plan is: the comparison genuinely changes
    # identity between the columns. Taking this off _runner_up()'s names
    # instead would let a tie between two rivals in one column invent an
    # identity change out of whichever name sorted first.
    rivals_no = _bpm_rivals("S4_VERDICT_SHORT", "no_battery")
    rivals_with = _bpm_rivals("S4_VERDICT_SHORT", "with_battery")
    shared = rivals_no & rivals_with
    if shared:
        name_no = name_with = sorted(shared)[0]
    else:
        name_no, name_with = sorted(rivals_no)[0], sorted(rivals_with)[0]
    plans = _bpm_plans()
    gap_no = plans[name_no]["no_battery"] - best["no_battery"]
    gap_with = plans[name_with]["with_battery"] - best["with_battery"]
    _require_finite("S4_VERDICT_SHORT", "how this plan stands against the runner-up",
                    no_battery_gap=gap_no, with_battery_gap=gap_with)
    # DOES THE BATTERY CHANGE WHICH PLAN IS BEST? Asked of SETS, built on the
    # cents fields exactly (_bpm_cheapest): each set is the plans that column
    # prices lowest, and a plan is in it only if no other plan stores lower.
    # Three answers, because the sets admit three shapes and only two of them
    # are a Yes/No:
    #
    # THE ANSWER IS TAKEN ON THE INTERSECTION, and on nothing else (issue
    # #141 review round 3). The question is whether ONE plan survives the
    # battery, so the quantity that answers it is the set of plans that are
    # cheapest-or-joint-cheapest in BOTH columns -- joint-cheapest being
    # cheapest, exactly as the win row's own gate reads it in
    # _best_plan_matrix_cell. Three answers, by the SIZE of that intersection:
    #
    #   empty      -> "Yes". Nothing cheapest without a battery is cheapest
    #      with one. The winner really does change, and the cells settle that
    #      they do.
    #   one plan   -> "No". Exactly one plan is cheapest-or-joint-cheapest at
    #      both battery states, so staying on it is the answer whatever the
    #      battery does -- this household's case, EV-TOU-5 by $961 and $1,612.
    #      It is STILL "No" when that plan only TIES for cheapest in one of
    #      the columns: a plan the artifact cannot separate from a rival in
    #      one column and prices strictly below every rival in the other is
    #      the single plan that is never beaten, which is the whole of what
    #      the heading asks.
    #   two or more-> "Too close to call". Every plan in the intersection is
    #      the minimum of both columns, so two of them means two plans priced
    #      IDENTICALLY in BOTH columns: there is no ranking change, so this is
    #      not "Yes", and there is no single plan to name either, so it is not
    #      a "No" that hands the reader a plan choice the artifact never made.
    #      That is a real tie in the artifact, not a rounding hedge -- which is
    #      why it survives the identity comparison going back to `==`.
    #
    # THE PREMISE THIS REPLACES, and why it was false: the third state used to
    # be "either set names more than one plan", justified as "no single plan is
    # the answer at both states". A tie in ONE column does not make that true.
    # us 100/100, B 100/200, C 300/300 ties B without a battery and beats it
    # outright with one, so the household's plan IS the answer at both states
    # -- and section 4's row says so, reading "tie" off this same helper
    # (joint-cheapest is cheapest), so the old branch put a heading saying the
    # question could not be settled directly above a row settling it. The
    # mirror, us 100/100 against B 200/100, is the same shape.
    # A heading and the row beneath it are read together or not at all.
    no_batt = _bpm_cheapest("S4_VERDICT_SHORT", "no_battery")
    with_batt = _bpm_cheapest("S4_VERDICT_SHORT", "with_battery")
    best_at_both = no_batt & with_batt
    if not best_at_both:
        answer = "Yes"
    elif len(best_at_both) == 1:
        answer = "No"
    else:
        answer = "Too close to call"

    def stands(gap, who_name, lead_cents):
        """Where this plan stands against `who_name` in one column, naming it
        when who_name is given.

        THE VERB OFF THE CENTS, THE FIGURE OFF THE CELLS. `lead_cents` is the
        rival's cents minus this plan's, so its sign is the ordering the
        artifact actually carries: "leads"/"trails" at a cent or more either
        way, "ties" when the two bills agree to the cent (_BPM_MATERIAL_USD).
        `gap` is the same difference taken on the whole-dollar cells, the
        figure the table prints, and it is what gets quoted -- but only
        where the cells support the size. Above the band the stored figure
        is quoted; inside it the clause states the direction the cents
        settled and BOUNDS the size at |gap| + $1.00 instead of quoting it,
        which covers a stored $1 that could be a cent and a stored $0 that
        the cents nevertheless rank (issue #177).

        _BPM_TIE_USD and not _BPM_GAP_TIE_USD, deliberately: a clause built
        here compares TWO cells of ONE column, which is the two roundings that
        constant is derived from. Four-cell error belongs to the verb below,
        which compares two of these gaps against each other.
        """
        who = f" {who_name}" if who_name else ""
        if abs(lead_cents) < _BPM_MATERIAL_CENTS:
            return f"ties{who}"
        verb = "leads" if lead_cents > 0 else "trails"
        size = abs(gap)
        if size > _BPM_TIE_USD:
            return f"{verb}{who} by {_usd0(size)}/yr"
        return f"{verb}{who} by under {_usd0(size + _BPM_TIE_USD)}/yr"

    # The orderings stands() takes its verbs from, on the cents. Read AFTER
    # _bpm_cheapest above has checked every cell of both columns, so a bad
    # cell is refused naming the column it is in, not the arithmetic here.
    lead_no = plans[name_no]["no_battery_cents"] - best["no_battery_cents"]
    lead_with = plans[name_with]["with_battery_cents"] - best["with_battery_cents"]

    # A RIVAL CHANGE IS NOT A GAP CHANGE (issue #141 adversarial review).
    # "widens" / "narrows" / "leaves ... at" all assert something about ONE
    # comparison at two battery states: the same two plans, priced twice. When
    # the columns' runner-ups are different plans the sentence has four plans
    # in it, and a figure that moved from $100 to $50 may have moved because
    # the battery changed the bills, because the rival changed identity, or
    # any mixture -- so none of those three verbs is a claim the cells
    # support, and the size band cannot rescue them either (_BPM_GAP_TIE_USD
    # bounds the ERROR in a gap change, not the attribution of one).
    #
    # So this branch makes no cross-column claim at all. It says the rival
    # changed, which is the fact the reader needs and the one thing four cells
    # settle exactly -- the sets are disjoint on `==`, and round() is
    # non-decreasing -- and then states each column's standing against its own
    # runner-up, each clause hedged against its own two cells by stands().
    # Both rivals are NAMED, because a reader shown two figures and one name
    # would read a moving margin against a fixed opponent, which is the false
    # reading this whole fix exists to stop.
    if name_no != name_with:
        return (f"{answer} — the cheapest rival changes with the battery: "
                f"{plan} {stands(gap_no, name_no, lead_no)} without one, and "
                f"{stands(gap_with, name_with, lead_with)} with one")

    # ONE rival, both columns, so the two gaps are the same comparison priced
    # twice and the verbs above become available. The clauses below QUOTE the
    # two gaps as figures and compare them, which is the part of this sentence
    # the rounding does reach. Both gaps have to be large enough for the
    # quoted size to mean something ($1.00, two cells) before this branch
    # prints them; a smaller lead is still a real lead and falls through to
    # stands(), which names its holder and bounds its size instead of quoting
    # one. "widens"/"narrows" is a claim about the gap BETWEEN the two gaps,
    # four cells deep and not helped by monotonicity, hence _BPM_GAP_TIE_USD.
    if gap_no > _BPM_TIE_USD and gap_with > _BPM_TIE_USD:
        if abs(gap_with - gap_no) <= _BPM_GAP_TIE_USD:
            return (f"{answer} — the battery leaves {plan}'s lead over {name_no} at "
                    f"{_usd0(gap_no)}/yr against {_usd0(gap_with)}/yr, a change "
                    f"smaller than the rounding can resolve")
        return (f"{answer} — the battery "
                f"{'widens' if gap_with > gap_no else 'narrows'} {plan}'s lead over "
                f"{name_no} from {_usd0(gap_no)}/yr to {_usd0(gap_with)}/yr")

    return (f"{answer} — {plan} {stands(gap_no, name_no, lead_no)} without a "
            f"battery, and {stands(gap_with, None, lead_with)} with one")


_tok("S4_VERDICT_SHORT", phrase=True, kind="derived", get=_s4_verdict_short,
     sources=["data/battery_plan_matrix.json:plans"])


def _wildcard_plan(ctx):
    """The plan section 9's wildcard heading asks about: the cheapest of
    _wildcard_rivals, off _wildcard_cheapest_rival -- the SAME min() that
    decides _wildcard_scenario's standing, from the same _wildcard_totals
    section 0's card ranks, so the heading cannot name a rival other than the
    one the win/trail standing beside it was computed against.

    THIS USED TO NAME _wildcard_rivals(plan)[0], the alphabetically-first
    rival, independent of price. With exactly one rival (this household's own
    report) that is also the cheapest one, so the two never disagreed here;
    a TOU-DR-P household with two or more rivals could get a heading naming a
    plan the adjoining standing was not ranked against (issue #278's review).
    Both readers now share one min(), so they cannot diverge again.

    AND A DROP REACHES BOTH (issue #202). The card has an absent state -- a
    wildcard _wildcard_scenario returns None for is one scenario fewer in its
    list -- but the heading has none: it asks "can <rival> + a battery beat
    <plan>?" and cannot ask it about a rival the artifact did not rank. So
    this token refuses exactly when the card drops, instead of naming a rival
    beside a card that does not count it. This function used to carry its own
    split of the keys, with this household's battery ("PW3") written into it;
    see _WILDCARD_KEY_RE for what the two disagreed about.

    WHAT LANDS HERE. deep_analyses.py builds that block FROM household.plan:
    it prices this household's own plan against the rival(s), and a plan its
    PLAN_RATES table cannot price is refused in the generator, by name, rather
    than published as some other plan's workup. So a block carrying no entry
    for this run's plan is a block from another run -- a stale artifact, one
    written before household.plan changed, or a hand edit -- and the remedy is
    to run deep_analyses.py in this working directory, not to loosen the
    reading here. A non-finite total reaches this refusal by the same drop.
    The message below says both.
    """
    if _wildcard_scenario(ctx) is None:
        raise SystemExit(f"{_WILDCARD_SOURCE} does not rank this household's plan "
                         f"({hh1('household.plan')!r}) against another in its battery "
                         "configuration, so section 9's heading has no wildcard plan to "
                         "name; section 0's card drops the scenario for the same reason. "
                         "deep_analyses.py prices household.plan against the rival(s), so "
                         "a block with no entry for this plan is one another run wrote: "
                         "run deep_analyses.py in this working directory. A plan its "
                         "PLAN_RATES table cannot price is refused there, by name, with "
                         "the plans it does price. Otherwise a total in the block is not "
                         "a number")
    return _wildcard_cheapest_rival(hh1("household.plan"))[0]


_tok("WILDCARD_PLAN", kind="derived", get=_wildcard_plan,
     sources=["data/deep_results.json:wildcard"])
def _plan_margin_vs_runner_up(ctx):
    """The household plan's margin over the cheapest other plan in
    battery_plan_matrix.json's no-battery column, SIGNED.

    A margin is a real figure at every sign, so this token no longer inherits
    a refusal from _runner_up() when the sign goes the other way -- a house
    priced above the runner-up has a negative margin, and the minus sign IS
    the conclusion. Formatted through the SHARED _usd0_signed rather than
    fmt="usd0", so the negative reads "-$500" and not "$-500" -- shared,
    because building that string inline here is exactly what left the
    identical defect standing next door in _s4_verdict_short."""
    plan, own = _bpm_best()
    gap = _runner_up("PLAN_MARGIN_VS_RUNNER_UP")[1]["no_battery"] - own["no_battery"]
    _require_finite("PLAN_MARGIN_VS_RUNNER_UP", "what this plan's margin is", margin=gap)
    # The household's OWN cell, checked the way the rivals' were (issue #177
    # review): _runner_up ranks the rivals through _bpm_column_cents, which
    # refuses a dollar cell that disagrees with its cents twin, but the cell
    # subtracted above is this plan's and was never ranked. A hand-moved own
    # cell therefore priced a margin here while S4_VERDICT_SHORT refused the
    # same matrix. After the margin's own finiteness check, so a nan own cell
    # is still refused naming the margin it broke.
    _bpm_column_cents("PLAN_MARGIN_VS_RUNNER_UP", "no_battery", {plan: own},
                      "what this plan's own no_battery cell is")
    return gap


_tok("PLAN_MARGIN_VS_RUNNER_UP", kind="derived", get=_plan_margin_vs_runner_up,
     sources=["data/battery_plan_matrix.json:plans (no-battery column; ties out to "
              "data/plan_results.csv, asserted in-script)"], fmt="usd0_signed")

_tok("NEM_GRANDFATHER_VALUE_RANGE", kind="derived", dim="$",
     get=lambda ctx: (lambda low, high: f"${low:,.2f}–{high:,.2f}")(
         *_amounts("NEM_GRANDFATHER_VALUE_RANGE",
                   "what NEM 2.0 grandfathering is worth",
                   **{k: _json("nem3_grandfathering.json")
                      ["grandfathering_value_range_usd_per_yr"][k]
                      for k in ("low", "high")})),
     sources=["data/nem3_grandfathering.json:grandfathering_value_range_usd_per_yr"])


def _grandfathering_bracket(token):
    """What NEM 2.0 grandfathering is worth, as the "$low–high/yr" bracket the
    section 8 heading prints. The exact range remains in the expansion
    discussion; both read data/nem3_grandfathering.json (issue #183 review)."""
    nem = _json("nem3_grandfathering.json")["grandfathering_value_range_usd_per_yr"]
    low, high = _amounts(token, "what NEM 2.0 grandfathering is worth",
                         grandfathering_low=nem["low"], grandfathering_high=nem["high"])
    return f"${low:,.0f}–{high:,.0f}/yr"


def _all_hours_export_pct(ctx):
    """Exports over production at every hour of the year, in whole percent:
    the same figure EXPORTED_SHARE publishes, and a number that says nothing
    about WHEN the exports leave."""
    return round(_json("report_data.json")["totals"]["exp"] /
                 _annual_production_kwh(ctx) * 100)


def _s8_verdict_short(ctx):
    bracket = _grandfathering_bracket("S8_VERDICT_SHORT")
    exp_pct = _all_hours_export_pct(ctx)
    # Current DC inventory does not establish remaining rooftop headroom.
    # Keep export fraction separate from timing and defer the purchase until
    # the proposed tariff path and installed price can settle its economics.
    return ("Defer rooftop expansion pending connection, settlement, and installed "
            f"price; keep healthy hardware. The array exports {exp_pct}% of production, with "
            f"{bracket} of {_settlement_label()}NEM 2.0 grandfathering")


_tok("S8_VERDICT_SHORT", phrase=True, kind="derived", get=_s8_verdict_short,
     sources=["data/report_data.json:totals", "data/enphase_daily_production.csv",
              "data/nem3_grandfathering.json"])


def _expansion_verdict_short(ctx):
    # SC 9(b) permits a separate eligible path for larger additions; neither
    # unknown headroom nor assumed whole-array forfeiture supports a blanket
    # no. Only the midday slice, not exports/production, describes timing.
    share = _midday_export_share(ctx, "EXPANSION_VERDICT_SHORT")
    return ("Defer purchase pending connection, settlement, and installed "
            f"price. About {round(share * 100)}% of the year's exports leave in the "
            f"{_cheap_window()} window")


_tok("EXPANSION_VERDICT_SHORT", phrase=True, kind="derived",
     get=_expansion_verdict_short,
     sources=["data/report_data.json:hourly_S.exp / hourly_W.exp",
              "data/report_data.json:totals.exp (rebuild check)",
              "analysis/rates.py:period() (the daytime super-off-peak window)"])

def _marginal_kw_block(token):
    """data/marginal_capacity_value.json:per_added_kw, the one-more-kW
    counterfactual (issue #190): the derived hourly production scaled by one
    added kW, placed interval by interval, and the year re-billed through
    rates.bill_nem_monthly(). The sentence names ONE more kW, so an artifact
    that priced a different increment is refused rather than rescaled -- the
    value is a bill delta with monthly netting inside it, and it does not
    scale linearly with the increment."""
    per = _json("marginal_capacity_value.json")["per_added_kw"]
    added = per.get("added_kw_dc")
    if added != 1.0:
        raise SystemExit(
            f"report_tokens: {token} cannot state what one more kW of panels would earn "
            f"-- data/marginal_capacity_value.json:per_added_kw.added_kw_dc is {added!r}, "
            "not 1.0, so the artifact prices a different increment than the sentence "
            "names, and a bill delta under monthly netting cannot be rescaled to one kW")
    return per


def _marginal_kw_value_yr(ctx):
    per = _marginal_kw_block("MARGINAL_KW_VALUE_YR")
    (value,) = _amounts("MARGINAL_KW_VALUE_YR",
                        "what one more kW of panels would earn per year",
                        bill_delta_usd_yr=per["bill_delta_usd_yr"])
    return value


_tok("MARGINAL_KW_VALUE_YR", kind="derived", get=_marginal_kw_value_yr, fmt="usd0",
     sources=["data/marginal_capacity_value.json:per_added_kw.bill_delta_usd_yr (the "
              "bill delta of the re-billed year, constant current rates, modeled)"])


def _marginal_kw_import_offset_pct(ctx):
    per = _marginal_kw_block("MARGINAL_KW_IMPORT_OFFSET_PCT")
    (pct,) = _quantities("MARGINAL_KW_IMPORT_OFFSET_PCT",
                         "what share of an added kW's output displaces an import",
                         import_offset_pct=per["import_offset_pct"])
    if pct > 100.0:
        raise SystemExit(
            "report_tokens: MARGINAL_KW_IMPORT_OFFSET_PCT cannot state what share of an "
            "added kW's output displaces an import -- "
            f"data/marginal_capacity_value.json:per_added_kw.import_offset_pct is {pct!r}, "
            "above 100, which no split of one quantity can be")
    return pct


_tok("MARGINAL_KW_IMPORT_OFFSET_PCT", kind="derived", get=_marginal_kw_import_offset_pct,
     fmt="pct0",
     sources=["data/marginal_capacity_value.json:per_added_kw.import_offset_pct (the "
              "share of the added kWh that reduced an import in its own interval; the "
              "rest left the meter)"])


def _marginal_kw_added_kwh(ctx):
    per = _marginal_kw_block("MARGINAL_KW_ADDED_KWH")
    (kwh,) = _quantities("MARGINAL_KW_ADDED_KWH",
                         "how much one more kW of panels would add in a year",
                         added_production_kwh=per["added_production_kwh"])
    return kwh


_tok("MARGINAL_KW_ADDED_KWH", kind="derived", get=_marginal_kw_added_kwh, fmt="num0",
     sources=["data/marginal_capacity_value.json:per_added_kw.added_production_kwh (the "
              "derived hourly production scaled by one added kW, over the non-DST days)"])


def _marginal_kw_grandfathering_multiple(ctx):
    """How many times the added kW's value the grandfathering bracket is worth,
    recomputed here from data/nem3_grandfathering.json and the bill delta and
    checked against the artifact's own verdict_check copy, so the two cannot
    drift apart and the ratio cannot be typed by hand."""
    token = "MARGINAL_KW_GRANDFATHERING_MULTIPLE"
    doc = _json("marginal_capacity_value.json")
    per = _marginal_kw_block(token)
    (delta,) = _amounts(token, "what one more kW of panels would earn per year",
                        bill_delta_usd_yr=per["bill_delta_usd_yr"])
    if delta <= 0.0:
        raise SystemExit(f"report_tokens: {token} cannot divide the grandfathering bracket "
                         f"by a ${delta:,.2f}/yr added-kW value; the ratio has no reading")
    nem = _json("nem3_grandfathering.json")["grandfathering_value_range_usd_per_yr"]
    low, high = _amounts(token, "the modeled NEM 2.0 status value",
                         low=nem["low"], high=nem["high"])
    if low > high:
        raise SystemExit(f"report_tokens: {token}: data/nem3_grandfathering.json's bracket "
                         f"runs {low} to {high}, high end first")
    lo, hi = round(low / delta, 1), round(high / delta, 1)
    own = doc.get("verdict_check", {}).get("grandfathering_over_added_kw_value", {})
    if (own.get("low"), own.get("high")) != (lo, hi):
        raise SystemExit(f"report_tokens: {token}: data/marginal_capacity_value.json's own "
                         f"verdict_check says the bracket is {own.get('low')}-"
                         f"{own.get('high')}x the added kW's value, but "
                         f"data/nem3_grandfathering.json and the bill delta give {lo}-{hi}x; "
                         "one artifact is stale")
    return f"{lo:.1f}–{hi:.1f}×"


_tok("MARGINAL_KW_GRANDFATHERING_MULTIPLE", kind="derived",
     get=_marginal_kw_grandfathering_multiple,
     sources=["data/nem3_grandfathering.json:grandfathering_value_range_usd_per_yr",
              "data/marginal_capacity_value.json:per_added_kw.bill_delta_usd_yr",
              "data/marginal_capacity_value.json:verdict_check (cross-check only)"])

_tok("RECOMMENDED_PACKAGE_SUMMARY", kind="derived",
     get=lambda ctx: (
         f"compare changes to {_free_fix_move('RECOMMENDED_PACKAGE_SUMMARY', _free_fix_scenario_key('RECOMMENDED_PACKAGE_SUMMARY'))[1]} "
         f"with a hypothetical {_battery_model_short()} quote; check cost and controller support"),
     sources=["data/package_results.json:packages.LOW.free_fix_scenario",
              "data/behavior_rebuild.json:detection (EV applicability)",
              "analysis/battery_dispatch_policies.py"])


# ---- lifetime payback --------------------------------------------------
_tok("FIRST_FULL_YEAR", kind="data_json", file="lifetime_payback.json",
     path=("years", 0, "year"), fmt="year")
_tok("FIRST_YEAR_PRODUCTION_KWH", kind="data_json", file="lifetime_payback.json",
     path=("years", 0, "production_kwh"), fmt="num0")
_tok("FIRST_YEAR_VALUE", kind="derived",
     get=lambda ctx: round(_json("lifetime_payback.json")["years"][0]["value_usd"] / 100) * 100,
     sources=["data/lifetime_payback.json:years[0].value_usd"], fmt="usd0_tilde")


def _crossover_state(which):
    """lifetime_payback.json's crossover[which], with its state checked.

    The generator writes every target with an explicit state: reached (a year,
    the share of that year's production at the crossing, the margin above the
    target at the end of the data, and a calendar date only where dated daily
    production covers that year) or not reached inside the production table
    (the cumulative value, the shortfall and the last production date).
    Anything else is refused here, so a missing or half-written crossing
    cannot print as a date."""
    token = f"crossover.{which}"
    c = _json("lifetime_payback.json")["crossover"].get(which)
    if not isinstance(c, dict) or not isinstance(c.get("reached"), bool):
        raise SystemExit(f"report_tokens: {token} in data/lifetime_payback.json "
                         "does not state whether the target was reached")
    return c


def _crossover_date(which):
    """The calendar date of a REACHED crossover[which], or None where the
    artifact records an explicit null: a year's annual total places a crossing
    in that year and establishes no day, month or season. A reached target
    with no `date` field at all, a date outside the crossing year or a date
    after the data ends is refused."""
    c = _crossover_state(which)
    token = f"crossover.{which}"
    if not c["reached"]:
        raise SystemExit(f"report_tokens: {token} is not reached in "
                         "data/lifetime_payback.json, so it has no date")
    if "date" not in c:
        raise SystemExit(f"report_tokens: {token} in data/lifetime_payback.json is reached "
                         "and states no date field. A crossing carries its date, or an "
                         "explicit null where no dated production covers its year")
    if c["date"] is None:
        return None
    try:
        date = _as_date(c["date"])
        through = _as_date(c["data_through"])
    except (KeyError, TypeError, ValueError):
        raise SystemExit(f"report_tokens: {token} in data/lifetime_payback.json has a date "
                         f"{c.get('date')!r} or data_through {c.get('data_through')!r} that "
                         "is not a calendar date")
    if date.year != c.get("year") or date > through:
        raise SystemExit(f"report_tokens: {token} is dated {date}, with year "
                         f"{c.get('year')!r} and data through {through}; the three disagree")
    return date


def _crossover_season_year(which):
    """(season_label, year, month) for a REACHED crossover[which].

    The season and the month come from the crossing's own calendar date. A
    crossing the artifact does not date has neither: both are None, and no
    caller may print a season for it. The share of a year's production at a
    crossing is not a share of the calendar year, so it is never turned into a
    month here. month is numeric (1-12) so callers that compare the crossing
    against "today" do it chronologically instead of by season NAME, which
    sorts alphabetically, not by calendar order (see _paid_off).

    A target the model does not reach has no season and no year: this refuses
    it, and every caller branches on _crossover_state first."""
    c = _crossover_state(which)
    token = f"crossover.{which}"
    date = _crossover_date(which)
    # Checked HERE, once, because every payback token reads this one helper
    # and prints the year into a sentence about when the array pays for
    # itself. A nan year published "on pace to pay for itself by fall nan";
    # _paid_off also COMPARES it against today, and a nan loses every
    # comparison silently.
    year, _fraction = _figures(
        token, "when the array's cumulative value crosses its cost",
        **{f"crossover_{which}_year": c["year"],
           f"crossover_{which}_fraction_through_year": c["fraction_through_year"]})
    if date is None:
        return None, year, None
    return _season_for_month(date.month), year, date.month


# What a sentence says of an unreached target whose whole-dollar shortfall is 0.
# The generator decides `reached` on the unrounded amounts, so a shortfall under
# fifty cents is stored as shortfall_usd 0 beside reached false. The whole-dollar
# cumulative value can then equal the cost, so "reaches $X of the $X cost" and
# "$0 short" would each read as a reached target. These sentences print neither.
_SHORTFALL_ROUNDS_TO_ZERO = "by an amount that rounds to $0"


def _crossover_shortfall(which):
    """(cumulative_usd, shortfall_usd, long date) for an UNREACHED target.

    shortfall_usd is 0 where the unrounded shortfall is under fifty cents; every
    caller that prints the shortfall words that state with
    _SHORTFALL_ROUNDS_TO_ZERO. _gross_recovery checks each stored case's
    shortfall against its margin."""
    c = _crossover_state(which)
    token = f"crossover.{which}"
    if c["reached"]:
        raise SystemExit(f"report_tokens: {token} is reached; it has no shortfall")
    cumulative, shortfall, target = _amounts(
        token, "how far the array's cumulative value is from its cost",
        **{f"crossover_{which}_cumulative_usd": c["cumulative_usd"],
           f"crossover_{which}_shortfall_usd": c["shortfall_usd"],
           f"crossover_{which}_target_usd": c["target_usd"]})
    if abs(target - cumulative - shortfall) > 1:
        raise SystemExit(f"report_tokens: {token} states a shortfall of {shortfall} "
                         f"with {cumulative} against {target}")
    return cumulative, shortfall, _long_date(_as_date(c["data_through"]))


def _crossover_margin(which):
    """(cumulative_usd, margin_usd, data_through date) for a REACHED target:
    how far the cumulative value stands above the target when the data ends."""
    c = _crossover_state(which)
    token = f"crossover.{which}"
    if not c["reached"]:
        raise SystemExit(f"report_tokens: {token} is not reached; it has no margin")
    for key in ("cumulative_usd", "margin_usd", "target_usd", "data_through"):
        if key not in c:
            raise SystemExit(f"report_tokens: {token} in data/lifetime_payback.json is "
                             f"reached and states no {key}")
    cumulative, margin, target = _amounts(
        token, "how far the array's cumulative value stands above its cost",
        **{f"crossover_{which}_cumulative_usd": c["cumulative_usd"],
           f"crossover_{which}_margin_usd": c["margin_usd"],
           f"crossover_{which}_target_usd": c["target_usd"]})
    if margin < 0 or abs(cumulative - target - margin) > 1:
        raise SystemExit(f"report_tokens: {token} states a margin of {margin} "
                         f"with {cumulative} against {target}")
    return cumulative, margin, _as_date(c["data_through"])


def _days_words(count):
    words = {0: "no", 1: "one", 2: "two", 3: "three", 4: "four", 5: "five", 6: "six",
             7: "seven", 8: "eight", 9: "nine"}
    return f"{words.get(count, count)} day{'' if count == 1 else 's'}"


# The gross-cost result is read from the artifact's own comparison of its
# stored cases (gross_recovery, change_date_cases). The page states a recovery
# date only where the artifact's recovery_date_established is true; this
# module applies no margin rule of its own.
_RECOVERY_SCENARIOS = ("main", "without_march_april_midday")
_COUNT_WORDS = {1: "one", 2: "two", 3: "three", 4: "four", 5: "five", 6: "six",
                7: "seven", 8: "eight", 9: "nine"}


def _count_word(count):
    return _COUNT_WORDS.get(count, str(count))


def _gross_recovery():
    """data/lifetime_payback.json's gross_recovery, checked against the stored
    cases it summarizes (change_date_cases) and against crossover.gross.

    Returns the block with `cases` ({scenario: [case, ...]}), `configured`
    ({scenario: its configured case}), `reaching` (how many stored cases reach
    the gross cost), `years` (the crossing years of the cases that reach it)
    and the two crossing dates as dates. A block that is missing, or that
    disagrees with the cases it was computed from, is refused: the page never
    states a range or a recovery date the stored cases do not carry."""
    lp = _json("lifetime_payback.json")
    token = "gross_recovery"

    def refuse(why):
        raise SystemExit(f"report_tokens: {token} in data/lifetime_payback.json {why}")

    r, cases = lp.get("gross_recovery"), lp.get("change_date_cases")
    if not isinstance(r, dict) or not isinstance(cases, dict):
        refuse("or change_date_cases is missing, so the gross-cost result has no "
               "comparison of its stored cases")
    if tuple(cases) != _RECOVERY_SCENARIOS:
        refuse(f"summarizes scenarios {list(cases)}; this module states "
               f"{list(_RECOVERY_SCENARIOS)}")
    for key in ("every_case_reaches_gross_cost", "recovery_date_established",
                "smallest_margin_is_thin"):
        if not isinstance(r.get(key), bool):
            refuse(f"does not state {key} as true or false")
    flat, configured = [], {}
    for scenario, group in cases.items():
        roles = [c.get("role") for c in group] if isinstance(group, list) else []
        if roles.count("configured") != 1:
            refuse(f"has no single configured case in scenario {scenario}")
        for c in group:
            g = c.get("gross")
            if not isinstance(g, dict) or not isinstance(g.get("reached"), bool):
                refuse(f"has a {scenario} case that does not state whether the gross cost "
                       "was reached")
            flat.append(g)
            if c["role"] == "configured":
                configured[scenario] = c
    try:
        # A case that does not reach the cost carries a negative margin, so the
        # margins are checked as figures; the sentences that print one behind a
        # "$" are reached only where every stored case reaches the cost.
        margins = _figures(token, "the margins of the stored gross-cost cases",
                           **{f"case_{i}_margin_usd": g["margin_usd"]
                              for i, g in enumerate(flat)})
        stated = _figures(token, "the range of the stored gross-cost margins",
                          margin_usd_min=r["margin_usd_min"],
                          margin_usd_max=r["margin_usd_max"]) + _amounts(
            token, "the gross cost and the thin-margin threshold",
            target_usd=r["target_usd"], thin_margin_usd=r["thin_margin_usd"])
        dates = sorted(_as_date(g["date"]) for g in flat if g["reached"] and g.get("date"))
        earliest, latest = (None if r[k] is None else _as_date(r[k])
                            for k in ("crossing_date_earliest", "crossing_date_latest"))
        through = _as_date(r["data_through"])
        thin_days = r["thin_margin_days"]
        off_target = [g for g in flat if g["target_usd"] != r["target_usd"]
                      or g["data_through"] != r["data_through"]]
        off_sum = [g for g in flat
                   if abs(g["cumulative_usd"] - g["target_usd"] - g["margin_usd"]) > 1]
        years = sorted({g["year"] for g in flat if g["reached"]})
    except (KeyError, TypeError, ValueError) as e:
        refuse(f"or a stored case lacks a field or carries a value that is not usable: {e!r}")
    reaching = sum(g["reached"] for g in flat)
    every = reaching == len(flat)
    if (r.get("cases_compared") != len(flat) or r["every_case_reaches_gross_cost"] != every
            or (stated[0], stated[1]) != (min(margins), max(margins))
            or (earliest, latest) != ((dates[0], dates[-1]) if dates else (None, None))
            or off_target):
        refuse("does not match the stored cases in change_date_cases")
    # The generator decides `reached` on the unrounded margin and stores the margin
    # in whole dollars, so a stored margin of 0 goes with either state: a shortfall
    # under fifty cents is an unreached case with margin_usd 0. Only a margin on the
    # wrong side of zero contradicts its state.
    if any((g["reached"] and g["margin_usd"] < 0) or (not g["reached"] and g["margin_usd"] > 0)
           for g in flat):
        refuse("has a stored case whose margin contradicts its reached state")
    if any(not g["reached"] and g.get("shortfall_usd") != -g["margin_usd"] for g in flat):
        refuse("has an unreached stored case whose shortfall is not its margin below zero")
    if off_sum:
        refuse("has a stored case whose margin is not its cumulative value less the target")
    # The generator decides thinness on the unrounded amounts as well. Where the
    # two whole-dollar figures differ, they fix the decision and the stored flag
    # must agree. Where they are equal, the unrounded amounts decide and the whole
    # dollars cannot: the stored flag is the only record, and both values are read.
    if min(margins) != stated[3] and r["smallest_margin_is_thin"] != (min(margins) < stated[3]):
        refuse("states smallest_margin_is_thin against its own margins and thin_margin_usd")
    if not isinstance(thin_days, int) or isinstance(thin_days, bool) or thin_days < 1:
        refuse(f"states thin_margin_days {thin_days!r}")
    # The spread of the crossing days is the artifact's own figure, and an
    # established date needs the days to lie within one day of each other
    # (gross_recovery.rule). Both are rebuilt here from the stored cases.
    spread = (dates[-1] - dates[0]).days if dates else None
    if r.get("crossing_date_spread_days") != spread:
        refuse(f"states crossing_date_spread_days {r.get('crossing_date_spread_days')!r}; "
               f"the stored cases' crossing days span {spread!r}")
    if r["recovery_date_established"] and (not every or len(dates) != len(flat)
                                           or r["smallest_margin_is_thin"] or spread > 1):
        refuse("states an established recovery date while a stored case does not reach "
               "the gross cost, has no dated crossing, has a thin margin, or crosses more "
               "than one day from another stored case")
    if configured["main"]["gross"] != lp["crossover"].get("gross"):
        refuse("has a configured main case that differs from crossover.gross")
    if lp["data_through"] != r["data_through"]:
        refuse("ends on a different day from the production table")
    return dict(r, cases=cases, configured=configured, reaching=reaching,
                years=years, spread_days=spread,
                thin_at_equal_dollars=bool(r["smallest_margin_is_thin"]
                                           and min(margins) == stated[3]),
                earliest=earliest, latest=latest, through=through,
                margin_min=stated[0], margin_max=stated[1], thin_usd=stated[3])


def _gross_reached():
    return _crossover_state("gross")["reached"]


def _gross_state():
    """One of four states, each read from the artifact:
    "not_reached"  the configured case does not reach the gross cost;
    "split"        the configured case reaches it and another stored case does not;
    "open"         every stored case reaches it and no recovery date is established;
    "established"  every stored case reaches it and the artifact establishes the date."""
    r = _gross_recovery()
    if not _gross_reached():
        return "not_reached"
    if not r["every_case_reaches_gross_cost"]:
        return "split"
    return "established" if r["recovery_date_established"] else "open"


def _paid_off(ctx):
    """Whether the crossover has already happened as of the system clock.
    A target the model does not reach has not happened. For a dated one,
    compares (year, MONTH) -- both numeric -- never (year, season-name):
    a review caught the previous version comparing season NAMES as
    strings when years were equal ("fall" < "summer" is alphabetically TRUE,
    f < s, even though fall comes AFTER summer in the same calendar year),
    which could report a same-year crossover as already paid off before it
    had actually happened. Strict '<': a crossover landing in the CURRENT
    month is reported as NOT YET paid off -- this module's own resolution is
    monthly, not daily, so within the current month there is no way to know
    whether the crossover fell before or after "today", and CLAUDE.md
    section 0 records an event only after it has definitely happened, never
    on the strength of "sometime this month, probably." A crossing with no
    date has only a year: it has happened once that year is over."""
    if not _gross_reached():
        return False
    season, year, month = _crossover_season_year("gross")
    today = dt.date.today()
    if month is None:
        return year < today.year
    return (year, month) < (today.year, today.month)


def _gross_cost(token):
    return _amounts(token, "what the array cost to install",
                    **{"solar.install_invoice_usd": hh1("solar.install_invoice_usd")})[0]


def _usd_span(low, high):
    return f"${low:,.0f}" if low == high else f"${low:,.0f} to ${high:,.0f}"


def _date_span(first, last):
    """"on D" for one day, "between D1 and D2" for two."""
    if first == last:
        return f"on {_long_date(first)}"
    return f"between {_long_date(first)} and {_long_date(last)}"


def _during(years):
    return f" during {years[0]}" if len(years) == 1 else ""


def _stored_cases(r):
    n = r["cases_compared"]
    return f"{'all' if n > 2 else 'both'} {_count_word(n)} stored cases" if n > 1 else \
        "the one stored case"


def _established_season(token):
    """(season, year) of an ESTABLISHED gross crossing. The artifact establishes
    a date only for a dated crossing, so a null date here is a contradiction."""
    season, year, _ = _crossover_season_year("gross")
    if season is None:
        raise SystemExit(f"report_tokens: {token}: data/lifetime_payback.json establishes a "
                         "recovery date for a gross crossing that carries no date")
    return season, year


def _payback_status_short(ctx):
    state = _gross_state()
    # "Not settled" wherever the stored cases disagree: the configured case
    # falling short does not make the result "not reached" while another
    # stored case reaches the cost.
    if state == "not_reached":
        return "Gross cost not settled" if _gross_recovery()["reaching"] else \
            "Recovery not reached"
    if state == "split":
        return "Gross cost not settled"
    if state == "open":
        years = _gross_recovery()["years"]
        return f"Gross cost reached in {years[0]}" if len(years) == 1 else "Gross cost reached"
    season, year = _established_season("PAYBACK_STATUS_SHORT")
    if _paid_off(ctx):
        return "Modeled recovery"
    return f"Modeled recovery near {season} {year}"


def _payback_card_label(ctx):
    cost = _gross_cost("PAYBACK_CARD_LABEL")
    state, r = _gross_state(), _gross_recovery()
    if state == "not_reached":
        cumulative, shortfall, through = _crossover_shortfall("gross")
        if shortfall:
            text = (f"Cumulative value reaches ${cumulative:,.0f} of the ${cost:,.0f} gross "
                    f"cost by {through}")
        else:
            text = (f"Cumulative value is below the ${cost:,.0f} gross cost on {through} "
                    f"{_SHORTFALL_ROUNDS_TO_ZERO}")
        if r["reaching"]:
            text += (f" in the configured case; {r['reaching']} of {r['cases_compared']} "
                     "stored cases reach it")
        return text
    through = _long_date(r["through"])
    if state == "split":
        return (f"The model reaches the ${cost:,.0f} gross cost by {through} in "
                f"{r['reaching']} of {r['cases_compared']} stored cases; whether it is "
                "reached is not established")
    if state == "open":
        return (f"The model reaches the ${cost:,.0f} gross cost{_during(r['years'])} in "
                f"{_stored_cases(r)}, {_usd_span(r['margin_min'], r['margin_max'])} above it "
                f"by {through}; no recovery date is established")
    season, _year = _established_season("PAYBACK_CARD_LABEL")
    return f"${cost:,.0f} gross cost reaches modeled recovery ~{season} {_year}"


def _s11_verdict_short(ctx):
    state, r = _gross_state(), _gross_recovery()
    if state == "not_reached":
        _, _, through = _crossover_shortfall("gross")
        text = ("the model does not reach recovery of the gross solar installation "
                f"cost by {through}")
        if r["reaching"]:
            # One case falling short is not the result while others reach it.
            text += (f" in the configured case; {r['reaching']} of {r['cases_compared']} "
                     "stored cases reach it")
        return text
    if state == "split":
        return ("the model reaches the gross solar installation cost in "
                f"{r['reaching']} of {r['cases_compared']} stored cases")
    if state == "open":
        return (f"the model reaches the gross solar installation cost{_during(r['years'])} "
                "in every stored case, with no recovery date established")
    season, year = _established_season("S11_VERDICT_SHORT")
    verb = "estimates" if _paid_off(ctx) else "projects"
    return f"the model {verb} recovery of the solar installation cost around {season} {year}"


def _payback_headline(ctx):
    cost = _gross_cost("PAYBACK_HEADLINE")
    state, r = _gross_state(), _gross_recovery()
    if state == "not_reached":
        cumulative, shortfall, through = _crossover_shortfall("gross")
        text = f"The model does not reach recovery of the ${cost:,.0f} gross cost in the data."
        if shortfall:
            text += (f" Modeled value reaches ${cumulative:,.0f} by {through}, "
                     f"${shortfall:,.0f} short.")
        else:
            text += (f" On {through}, modeled value is below that cost "
                     f"{_SHORTFALL_ROUNDS_TO_ZERO}.")
        if r["reaching"]:
            text += (f" That is the configured case; {r['reaching']} of "
                     f"{r['cases_compared']} stored cases reach the cost.")
        return text
    through = _long_date(r["through"])
    if state == "split":
        return (f"The model reaches the ${cost:,.0f} gross cost by {through} in "
                f"{r['reaching']} of {r['cases_compared']} stored cases. Whether the model "
                "reaches that cost is not established.")
    if state == "open":
        if r["margin_min"] == r["margin_max"]:
            margin = f"the margin above that cost is ${r['margin_min']:,.0f}"
        else:
            margin = ("the margin above that cost ranges from "
                      f"${r['margin_min']:,.0f} to ${r['margin_max']:,.0f}")
        if r["earliest"] is None or any(
                c["gross"]["date"] is None for g in r["cases"].values() for c in g):
            dates = ". The crossing date is not determined"
        elif r["earliest"] == r["latest"]:
            dates = f", and every case crosses on {_long_date(r['earliest'])}"
        else:
            dates = (", and the crossing date ranges from "
                     f"{_long_date(r['earliest'])} to {_long_date(r['latest'])}")
        text = (f"The model reaches the ${cost:,.0f} gross cost{_during(r['years'])} in "
                f"{_stored_cases(r)}. On {through}, {margin}{dates}. No recovery date is "
                "established.")
        if r["smallest_margin_is_thin"]:
            # No dollar figure here: the threshold is the artifact's
            # thin_margin_usd, which the page states beside this sentence.
            text += (" The smallest margin is below the value of the last "
                     f"{_days_words(r['thin_margin_days'])} of production")
            # Equal whole-dollar figures: the page prints one number for both, so
            # the sentence says that the comparison is of the unrounded amounts.
            text += ("; the two round to the same whole dollar." if r["thin_at_equal_dollars"]
                     else ".")
        return text
    season, year = _established_season("PAYBACK_HEADLINE")
    verb = "estimates" if _paid_off(ctx) else "projects"
    return f"The model {verb} recovery of the ${cost:,.0f} gross cost around {season} {year}."


def _unseparated_dates(scenario):
    """(earliest, latest) change date the committed evidence cannot separate in
    one scenario, from tou_change.unseparated_dates, checked against the change
    dates of that scenario's stored cases."""
    lp = _json("lifetime_payback.json")
    r = _gross_recovery()
    try:
        span = lp["tou_change"]["unseparated_dates"][scenario]
        first, last = _as_date(span["earliest"]), _as_date(span["latest"])
        configured = _as_date(lp["tou_change"]["date"])
        stored = {c["role"]: _as_date(c["change_date"]) for c in r["cases"][scenario]}
    except (KeyError, TypeError, ValueError) as e:
        raise SystemExit("report_tokens: tou_change.unseparated_dates in "
                         f"data/lifetime_payback.json is not usable for {scenario}: {e!r}")
    if stored != {"earliest": first, "configured": configured, "latest": last} or not (
            first <= configured <= last):
        raise SystemExit("report_tokens: the stored cases of data/lifetime_payback.json do "
                         f"not sit on the unseparated change dates of {scenario}")
    return first, last, configured


def _scenario_result(r, scenario):
    """How one scenario's stored cases reach the gross cost: "the model reaches
    the cost <when>, with a margin of <margins>", or its count where some do not."""
    group = [c["gross"] for c in r["cases"][scenario]]
    reached = [g for g in group if g["reached"]]
    if len(reached) != len(group):
        return f"{len(reached)} of its {len(group)} stored cases reach the cost"
    margins = [g["margin_usd"] for g in group]
    if any(g["date"] is None for g in group):
        when = f"during {' or '.join(str(y) for y in sorted({g['year'] for g in group}))}"
    else:
        dates = sorted(_as_date(g["date"]) for g in group)
        when = _date_span(dates[0], dates[-1])
    return (f"the model reaches the cost {when}, with a margin of "
            f"{_usd_span(min(margins), max(margins))}")


def _payback_unsettled_inputs(ctx):
    """The two inputs the stored cases vary, with what each scenario gives."""
    r = _gross_recovery()
    main_first, main_last, configured = _unseparated_dates("main")
    alt_first, alt_last, _ = _unseparated_dates("without_march_april_midday")
    if (configured - alt_first).days == (alt_last - configured).days == 1:
        alt_span = (f"only from {_long_date(alt_first)} to {_long_date(alt_last)}, one day "
                    "either side of the configured date")
    elif alt_first == alt_last:
        alt_span = f"only on {_long_date(alt_first)}"
    else:
        alt_span = f"only from {_long_date(alt_first)} to {_long_date(alt_last)}"
    if main_first == main_last:
        main_span = (f"The bill audit leaves only {_long_date(main_first)} for the change "
                     "date in the main scenario")
    else:
        main_span = (f"In the main scenario, every change date from {_long_date(main_first)} "
                     f"to {_long_date(main_last)} gives each metered interval the same TOU "
                     "period, so the committed evidence cannot separate those dates")
    # An established date allows the stored crossing days to differ by one
    # day, so exact agreement is stated only where they are the same day.
    if not r["recovery_date_established"]:
        lead = "Two inputs that the evidence does not settle set those results."
    elif r["spread_days"] == 0:
        lead = "The stored cases vary two inputs and agree on the recovery date."
    else:
        lead = ("The stored cases vary two inputs and agree on the recovery date to within "
                f"{_days_words(r['spread_days'])}.")
    return (f"{lead} The first is the tariff change date. {main_span}. There, "
            f"{_scenario_result(r, 'main')}. The second is the assumed March and April "
            f"weekday midday window. Without it, the bill audit leaves the change date open "
            f"{alt_span}, and {_scenario_result(r, 'without_march_april_midday')}.")


def _payback_configured_case(ctx):
    """The configured case, stated as one case among the stored ones."""
    r = _gross_recovery()
    case = r["configured"]["main"]
    g = case["gross"]
    lead = (f"The configured case, a {_long_date(_as_date(case['change_date']))} change with "
            "that window,")
    through = _long_date(r["through"])
    if not g["reached"]:
        cumulative, shortfall, _through = _crossover_shortfall("gross")
        if not shortfall:
            return f"{lead} is below the cost on {through} {_SHORTFALL_ROUNDS_TO_ZERO}."
        return f"{lead} reaches ${cumulative:,.0f} by {through}, ${shortfall:,.0f} short."
    cumulative, margin, _through = _crossover_margin("gross")
    date = _crossover_date("gross")
    when = f"crosses on {_long_date(date)}" if date else f"crosses during {g['year']}"
    return (f"{lead} {when} and stands ${margin:,.0f} above the cost at "
            f"${cumulative:,.0f} on {through}.")


# The charges the monthly chart's netted energy cost leaves out (report_data.py:
# the monthly series excludes the daily fixed charge and the non-bypassable
# charges), from the no-purchase floor on the same year and rates.
_tok("MONTHLY_COST_EXCLUDED_FIXED", kind="data_json", file="irreducible_bill.json",
     path=("baseline_floor", "strictly_irreducible_usd"), fmt="usd2")
_tok("MONTHLY_COST_EXCLUDED_NBC", kind="data_json", file="irreducible_bill.json",
     path=("baseline_floor", "non_bypassable_usd"), fmt="usd2")

# The fixed charge and the non-bypassable charges of the section 7 supporting
# analysis (issue #324): the audited statement year, split into the Monthly
# Service Fee and the Base Services Charge that replaced it, and each package
# at current rates. A share stored as a fraction is printed as a percent.
for _name, _key, _fmt in (
        ("FLOOR_AUDIT_FIXED_USD", "strictly_irreducible_usd", "usd2"),
        ("FLOOR_AUDIT_FIXED_PCT", "strictly_irreducible_pct_of_total", "num2"),
        ("FLOOR_AUDIT_MONTHLY_FEE_USD", "strictly_irreducible_monthly_service_fee_usd", "usd2"),
        ("FLOOR_AUDIT_BASE_SERVICES_USD", "strictly_irreducible_base_services_charge_usd",
         "usd2"),
        ("FLOOR_AUDIT_NBC_USD", "non_bypassable_usd_historical", "usd2"),
        ("FLOOR_AUDIT_NBC_PCT", "non_bypassable_pct_of_total_historical", "num2")):
    _tok(_name, kind="data_json", file="irreducible_bill.json",
         path=("twelve_month_floor", _key), fmt=_fmt)


def _package_floor_pct(package, key):
    """One package's share of its modeled balance, stored as a fraction."""
    value, = _figures(f"package_floor_fractions.{package}.{key}",
                      "a charge as a share of a package's modeled balance",
                      **{key: _json("irreducible_bill.json")["package_floor_fractions"][
                          package][key]})
    return value * 100


for _package in ("LOW", "MID", "HIGH"):
    _tok(f"FLOOR_FIXED_PCT_{_package}", kind="derived", fmt="pct1",
         get=lambda ctx, p=_package: _package_floor_pct(
             p, "strictly_irreducible_fraction_of_projected_bill"),
         sources=[f"data/irreducible_bill.json:package_floor_fractions.{_package}."
                  "strictly_irreducible_fraction_of_projected_bill"])
    _tok(f"FLOOR_NBC_USD_{_package}", kind="data_json", file="irreducible_bill.json",
         path=("package_floor_fractions", _package, "non_bypassable_usd"), fmt="usd2")
    _tok(f"FLOOR_COMBINED_PCT_{_package}", kind="derived", fmt="pct1",
         get=lambda ctx, p=_package: _package_floor_pct(
             p, "combined_fraction_of_projected_bill"),
         sources=[f"data/irreducible_bill.json:package_floor_fractions.{_package}."
                  "combined_fraction_of_projected_bill"])

_PAYBACK_SOURCES = ["data/lifetime_payback.json:crossover.gross",
                    "data/lifetime_payback.json:gross_recovery",
                    "data/lifetime_payback.json:change_date_cases",
                    "system clock"]
_tok("PAYBACK_STATUS_SHORT", kind="derived", get=_payback_status_short,
     sources=_PAYBACK_SOURCES)
_tok("PAYBACK_CARD_LABEL", phrase=True, kind="derived", get=_payback_card_label,
     sources=_PAYBACK_SOURCES + ["private/household.yaml:solar.install_invoice_usd"])
_tok("S11_VERDICT_SHORT", phrase=True, kind="derived", get=_s11_verdict_short,
     sources=_PAYBACK_SOURCES)
_tok("PAYBACK_HEADLINE", phrase=True, kind="derived", get=_payback_headline,
     sources=_PAYBACK_SOURCES + ["private/household.yaml:solar.install_invoice_usd"])
_tok("PAYBACK_UNSETTLED_INPUTS", phrase=True, kind="derived", get=_payback_unsettled_inputs,
     sources=["data/lifetime_payback.json:gross_recovery",
              "data/lifetime_payback.json:change_date_cases",
              "data/lifetime_payback.json:tou_change.unseparated_dates"])
_tok("PAYBACK_CONFIGURED_CASE", phrase=True, kind="derived", get=_payback_configured_case,
     sources=["data/lifetime_payback.json:crossover.gross",
              "data/lifetime_payback.json:change_date_cases"])


def _solar_annual_value(ctx):
    nosolar = _json("lifetime_payback.json")["nosolar_bill_usd"]
    baseline = _json("package_results.json")["model_baseline_current_rates"]
    return round((nosolar - baseline) / 100) * 100


_tok("SOLAR_ANNUAL_VALUE", kind="derived", get=_solar_annual_value,
     sources=["data/lifetime_payback.json:nosolar_bill_usd",
              "data/package_results.json:model_baseline_current_rates"],
     fmt="usd0_tilde_signed")


# ---- cleaning / soiling -------------------------------------------------
_MEASURED_CLEANING_BLOCK = "sanity_check_2024_cleaning"


def _strip_not_determined(status):
    """A generator's own `status` string with its "not determined" prefix
    taken off, ready to be used as the REASON half of a refusal this module
    writes the prefix for.

    One copy, because two are how they drift: soiling_analysis.py writes
    "not determined — <reason>" into two different blocks (the cleaning
    sanity check and scenario B), and three tokens here render a refusal
    around whichever one they read. A caller that keeps the prefix publishes
    "not determined — not determined — ...".

    Returns "" for a missing/blank status, so a caller can fall back to a
    reason of its own naming the artifact and the field."""
    text = str(status or "").strip()
    if text.lower().startswith(_NOT_DETERMINED_VERDICT):
        text = text[len(_NOT_DETERMINED_VERDICT):].lstrip(" -–—:").strip()
    return text


def _trimmed(value, places=2):
    """A figure at `places` decimals with trailing zeros trimmed off.

    ISSUE #137. SOILING_RATE_RANGE rendered both bracket ends at ONE decimal,
    and the low end is data/soiling_results.json's scenario-A rate of 0.449
    %/month, which one decimal states as "0.4" -- a lower soiling rate than
    the artifact measured, published against a report and a TECHNICAL.md that
    both state the bracket as 0.45. Fixed precision cannot serve both ends of
    a bracket that spans an order of magnitude: two decimals states the low
    end honestly, and trimming keeps the high end from acquiring a
    significant figure it does not have ("2.40")."""
    text = f"{value:.{places}f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def _cleaning_entries():
    # cleaning_history resolves (via privacy_tiers.resolve, no trailing "[]" in
    # its contract path) to [the whole list] -- one found node holding the
    # entire list, since the tier belongs to the container as a whole.
    lists = _hh_value("cleaning_history")
    if len(lists) != 1 or not isinstance(lists[0], list):
        raise SystemExit("report_tokens: private/household.yaml:cleaning_history did "
                          "not resolve to a single list")
    entries = lists[0]
    if not entries:
        raise SystemExit("report_tokens: private/household.yaml:cleaning_history is empty")
    return entries


def _cleaning_sanity_check():
    # _dig, not a bare subscript: _cleaning_entry() reaches this, so seven §12
    # tokens that used to need only household.yaml and cleaning_study_daily.csv
    # now fail if the block is absent. A named refusal says which artifact and
    # which key, instead of a KeyError from inside a token getter.
    return _dig(_json("soiling_results.json"), (_MEASURED_CLEANING_BLOCK,))


def _measured_cleaning():
    """The cleaning_history record the published gain was measured ON, as
    (entry, None) -- or (None, reason) when the artifact and the history do not
    between them name one event.

    THE FIGURE AND THE EVENT BESIDE IT ARE ONE CLAIM. §12's h3 reads "The
    {{CLEANING_DATE}} cleaning ({{CLEANING_PRICE}}): {{CLEANING_EFFECT_PCT}}
    production gain", and the gain is soiling_analysis.py's
    difference-in-differences estimate for ONE dated event -- that module says
    so in its own words ("they must never be attributed to any other event")
    and pins its block to that exact record. Nothing tied the token half to the
    same record: the date, price and year came off cleaning_history's FIRST
    entry, which the intake file guarantees nothing about -- not its order, not
    its length, not that it contains the measured cleaning at all. A household
    that records its cleanings newest-first, or adds a second one, or is the
    committed household.example.yaml (2023-01-01), renders a heading naming one
    cleaning and stating another's measurement.

    So the match is made HERE, once, and every §12 token that names or measures
    the cleaning reads through it. THE DATE IS THE ARTIFACT'S OWN
    (sanity_check_2024_cleaning.cleaning_date), never a literal repeated on this
    side: soiling_analysis.py owns which event it measured, and a second copy of
    that date in this module is a second thing to keep in step.

    A history that does not contain that date is an ORDINARY HOUSEHOLD, not a
    broken one -- soiling_analysis.py writes its own "not determined" block for
    exactly that case -- so this returns a reason rather than raising, and the
    report still generates. Two entries sharing the date is the third answer:
    they are two records with two prices and nothing in either file says which
    one the study measured, so the gain is refused rather than settled by
    taking whichever was listed first."""
    sc = _cleaning_sanity_check()
    when = sc.get("cleaning_date")
    if when is None or sc.get("known_cleaning_gain_pct") is None:
        # soiling_analysis.py's own not-determined shape: a `status` string and
        # no gain. Its reason is better than one written here, so it is passed
        # through when present -- with its own "not determined" prefix taken
        # off, exactly as _spread_trend takes it off tou_spread's verdicts,
        # because the caller writes that prefix and a status carrying one too
        # renders it twice.
        status = _strip_not_determined(sc.get("status"))
        return None, (status or
                      f"data/soiling_results.json:{_MEASURED_CLEANING_BLOCK} states no "
                      "measured cleaning gain")
    try:
        target = _as_date(when)
    except (TypeError, ValueError):
        return None, (f"data/soiling_results.json:{_MEASURED_CLEANING_BLOCK}"
                      f".cleaning_date is {when!r}, which is not a date")
    matched = []
    for entry in _cleaning_entries():
        if not isinstance(entry, dict) or "date" not in entry:
            continue
        try:
            if _as_date(entry["date"]) == target:
                matched.append(entry)
        except (TypeError, ValueError):
            continue
    if len(matched) == 1:
        return matched[0], None
    if not matched:
        return None, (f"no recorded cleaning on {target}, the date the measured gain "
                      "belongs to")
    return None, (f"{len(matched)} cleanings are recorded on {target}, so which one "
                  "the measured gain belongs to is ambiguous")


def _cleaning_entry():
    """The cleaning §12 describes: the measured one whenever the artifact and
    the history agree on which that is.

    The fallback to the first recorded cleaning is what keeps a household
    WITHOUT the measured event reporting its cleaning history at all -- and it
    cannot misattribute, because the only path that reaches it is the one on
    which CLEANING_EFFECT_PCT states no figure to misattribute."""
    entry, _reason = _measured_cleaning()
    return entry if entry is not None else _cleaning_entries()[0]


_tok("CLEANING_PRICE", kind="derived",
     get=lambda ctx: _cleaning_entry()["cost_usd"], fmt="usd0",
     sources=["private/household.yaml:cleaning_history",
              "data/soiling_results.json:sanity_check_2024_cleaning"])
_tok("CLEANING_YEAR", kind="derived",
     get=lambda ctx: _as_date(_cleaning_entry()["date"]).year,
     sources=["private/household.yaml:cleaning_history",
              "data/soiling_results.json:sanity_check_2024_cleaning"], fmt="year")
_tok("CLEANING_DATE", kind="derived",
     get=lambda ctx: (lambda d: f"{_MONTH_FULL[d.month]} {d.day}, {d.year}")(
         _as_date(_cleaning_entry()["date"])),
     sources=["private/household.yaml:cleaning_history",
              "data/soiling_results.json:sanity_check_2024_cleaning"])
_tok("CLEANING_DATE_SHORT", kind="derived",
     get=lambda ctx: (lambda d: f"{_MONTH_ABBR[d.month]} {d.day}")(
         _as_date(_cleaning_entry()["date"])),
     sources=["private/household.yaml:cleaning_history",
              "data/soiling_results.json:sanity_check_2024_cleaning"])


def _cleaning_window_medians(ctx, token):
    """The 30-day pre- and post-cleaning median daily production, in kWh/day.

    THE NAMED REFUSAL BELOW IS THE ONE ISSUE #131's ROUND 5 ADDED AND #138
    CARRIED AWAY WITH THE QUOTIENT IT GUARDED (ISSUE #171). Three tokens read
    these two medians -- CLEANED_PRE_MEDIAN and CLEANED_POST_MEDIAN publish
    them directly, CLEANED_RATIO divides one by the other -- and every one of
    them is labelled `measured` in section 12's windows table. A zero pre-
    window median makes the ratio a bare ZeroDivisionError and a non-finite
    median in EITHER window publishes "nan" under that label, so the check
    belongs here, once, where all three consumers pass through it, rather than
    on the one that happens to divide.

    It is a refusal and not a fallback on purpose: a 30-day window of daily
    production whose median is zero or not a number is a broken study CSV, not
    a household that merely differs -- unlike the cleaning-history mismatches
    one function up, which are ordinary and are rendered. `token` names which
    of the three asked, so the message says which figure could not be
    produced."""
    d0 = _as_date(_cleaning_entry()["date"])
    clean_date = dt.datetime(d0.year, d0.month, d0.day)
    rows = _csv_rows("cleaning_study_daily.csv")
    parsed = [(dt.datetime.strptime(r["date"], "%Y%m%d"), float(r["generated_kwh"]))
              for r in rows]
    pre = sorted(v for d, v in parsed
                 if clean_date - dt.timedelta(days=30) <= d < clean_date)
    post = sorted(v for d, v in parsed
                  if clean_date < d <= clean_date + dt.timedelta(days=30))
    if not pre or not post:
        raise SystemExit("report_tokens: data/cleaning_study_daily.csv does not cover "
                          "a full 30-day window on both sides of the cleaning date")

    def median(xs):
        n = len(xs)
        return xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2

    pre_median, post_median = median(pre), median(post)
    _claim(token, "what the cleaning's production windows were",
           SUPPORTED if _finite(pre_median, post_median) and pre_median > 0
           else NOT_DETERMINED,
           f"data/cleaning_study_daily.csv's 30-day windows around {d0} have medians "
           f"of {pre_median!r} kWh/day before and {post_median!r} kWh/day after; a "
           "pre-cleaning median of zero, and a median in either window that is not a "
           "finite production level, are not levels a gain, a ratio or a published "
           "median can be measured against")
    return pre_median, post_median


_tok("CLEANED_PRE_MEDIAN", kind="derived",
     get=lambda ctx: _cleaning_window_medians(ctx, "CLEANED_PRE_MEDIAN")[0],
     sources=["data/cleaning_study_daily.csv", "private/household.yaml:cleaning_history",
              "data/soiling_results.json:sanity_check_2024_cleaning"],
     fmt="num1")
_tok("CLEANED_POST_MEDIAN", kind="derived",
     get=lambda ctx: _cleaning_window_medians(ctx, "CLEANED_POST_MEDIAN")[1],
     sources=["data/cleaning_study_daily.csv", "private/household.yaml:cleaning_history",
              "data/soiling_results.json:sanity_check_2024_cleaning"],
     fmt="num1")
_tok("CLEANED_RATIO", kind="derived",
     get=lambda ctx: (lambda pre, post: round(post / pre, 3))(
         *_cleaning_window_medians(ctx, "CLEANED_RATIO")),
     sources=["data/cleaning_study_daily.csv", "private/household.yaml:cleaning_history",
              "data/soiling_results.json:sanity_check_2024_cleaning"],
     # num3, matching the value's own round(..., 3): the per-year control-year
     # rows beside this one (report_blocks._s12_control_year_rows) publish the
     # SAME statistic to three decimals (e.g. 0.922), so a two-decimal fmt here
     # printed one column at two different precisions (issue #276).
     fmt="num3")
def _cleaning_effect_pct(ctx):
    """The cleaning's measured production gain: the DIFFERENCE-IN-DIFFERENCES
    estimate, read off the soiling study's own artifact.

    NOT the cleaned year's naive post/pre window ratio, which is what this
    token used to compute and which CLEANED_RATIO already publishes one row
    down, in the per-year windows table (issue #138). The two are different
    statistics, not two roundings of one: the raw ratio counts the seasonal
    decline that every control year shows as if the cleaning had caused it,
    so it lands near +5% while the estimate the section concludes with -- the
    cleaned year's ratio measured AGAINST the control years' -- is +11.8%.
    Filling the heading from the raw ratio printed one figure above a
    paragraph stating the other. Both statistics stay; each is now named
    where it appears.

    Same artifact and field as SEC12_TEASER, which states this figure in the
    section's own <summary>.

    The SIGN is carried by this token. The heading reads "+11.8% production
    gain" and report-template.html supplies no sigil in front of the slot, so
    a household whose cleaning measured a LOSS renders its own minus rather
    than having a "+" glued on beside it.

    STATED ONLY FOR THE EVENT IT WAS MEASURED ON. The figure belongs to one
    dated cleaning and the heading around it names a date and a price, so the
    two are bound together in _measured_cleaning() -- see its docstring for the
    misattribution this prevents. When that binding cannot be made the answer
    is NOT_DETERMINED, and it is rendered rather than raised: the state is
    named at the call site the way this module's three-state discipline
    requires, but _claim() is deliberately not the exit taken with it, because
    _claim's NOT_DETERMINED is a SystemExit and a household whose cleanings
    simply differ from ours would then generate no report at all. It is
    rendered as the words "not determined" followed by the reason, which
    CLAUDE.md section 0 makes a legitimate published answer.

    SPREAD_TREND_SUMMER/WINTER and BATTERY_ON_MEASURED_SPREAD render an
    undetermined answer the same way, but they are NOT a precedent for this
    slot and should not be read as one: each of those sits inside a TODO block,
    where a writer phrases the sentence around whatever the value turns out to
    be. This one is static fill. The reason text is therefore kept short and
    names no file path, since it is published prose here rather than a note to
    a writer.

    THE HEADING AROUND IT no longer belongs to this token. Section 12's h3 is
    filled by CLEANING_EFFECT_CLAIM and the CLEANING_EFFECT pill pair below,
    which move the noun phrase and the evidence label with the state (issue
    #168); this token stays the bare figure, and the section's own windows
    table and body still cite it."""
    sc = _cleaning_sanity_check()
    entry, why = _measured_cleaning()
    state = SUPPORTED if entry is not None else NOT_DETERMINED
    if state is NOT_DETERMINED:
        return f"{_NOT_DETERMINED_VERDICT} — {why}"
    gain, = _figures("CLEANING_EFFECT_PCT", "what the cleaning recovered",
                     known_cleaning_gain_pct=sc["known_cleaning_gain_pct"])
    _claim("CLEANING_EFFECT_PCT", "what the cleaning recovered", state,
           f"data/soiling_results.json:{_MEASURED_CLEANING_BLOCK}."
           f"known_cleaning_gain_pct is {gain!r}%, the difference-in-differences "
           f"gain analysis/soiling_analysis.py measured for the "
           f"{sc['cleaning_date']} cleaning private/household.yaml:cleaning_history "
           f"records at cost_usd {entry.get('cost_usd')!r}")
    return f"{gain:+.1f}%"


_tok("CLEANING_EFFECT_PCT", kind="derived", get=_cleaning_effect_pct, dim="%",
     sources=["data/soiling_results.json:sanity_check_2024_cleaning"
              ".known_cleaning_gain_pct",
              "private/household.yaml:cleaning_history"])


# ---------------------------------------------------------------------------
# AN EVIDENCE PILL THAT FOLLOWS THE DETERMINATION STATE (ISSUE #168).
#
# report-template.html labels each claim with a pill -- <span class="pill g">
# measured</span> and its modeled/estimated siblings. Section 12's h3 carried
# a FIXED green `measured` pill beside a figure that is allowed to come back
# "not determined", so the household that gets the refusal also got a green
# stamp asserting the absent value was measured. That is CLAUDE.md section 9's
# "precision must match evidence density" broken by the markup rather than by
# the number, and section 0's "not determined" papered over.
#
# WHY IT IS A PAIR OF TOKENS AND NOT MARKUP IN A TOKEN VALUE.
# generate_report.render() HTML-escapes every substituted value with
# quote=True, so a token cannot emit <span class="pill g">measured</span> --
# it would publish as visible entity soup. So the SPAN stays fixed in the
# template and the two things that vary become tokens:
#
#     <span class="pill {{X_PILL_CLASS}}">{{X_PILL_LABEL}}</span>
#
# The template already had the label half of this shape (§13's
# `modeled · {{CARBON_SAMPLE_DESCRIPTION}}`); what is new is the class moving
# with it, so the COLOUR cannot disagree with the word.
#
# GENERAL, NOT A SECTION-12 SPECIAL CASE. _evidence_pill_tokens declares the
# pair for any claim that can come back undetermined, from one predicate --
# the same predicate the claim's own token branches on, passed in rather than
# re-derived, so the pill and the sentence cannot disagree about the state.
# SPREAD_TREND_SUMMER, SPREAD_TREND_WINTER and BATTERY_ON_MEASURED_SPREAD are
# the other three tokens in this module that can render "not determined"; they
# sit inside <!-- TODO --> blocks today, where a writer phrases the label along
# with the sentence, and they adopt this by calling it once each if any of them
# is ever moved into static markup.
#
# The class is looked up from the LABEL rather than passed separately, so a
# label and a colour cannot be set to disagree at the call site either, and an
# unknown label fails closed instead of publishing an unstyled pill.
# ---------------------------------------------------------------------------
def _pill_class(label):
    """The CSS class report-template.html's legend gives an evidence label.

    Matched on the label's FIRST segment so the qualified forms the template
    already uses ("estimated · single event", "modeled · 364 days") style as
    what they are. Returns None for anything the legend does not define."""
    legend = {"measured": "g", "modeled": "y", "estimated": "r",
              _NOT_DETERMINED_VERDICT: "r"}
    return legend.get(label.split("·", 1)[0].strip().lower())


def _evidence_pill_tokens(prefix, *, determined, on, sources, off=None):
    """Declare {prefix}_PILL_CLASS and {prefix}_PILL_LABEL for one claim.

    `determined` is a zero-argument predicate -- True when the claim beside
    the pill states a figure, False when it states a refusal. `on` is the
    evidence label the determined claim earns; `off` defaults to the words
    "not determined", which is what the claim itself renders."""
    def label(ctx):
        return on if determined() else (off or _NOT_DETERMINED_VERDICT)

    def css(ctx):
        text = label(ctx)
        cls = _pill_class(text)
        if cls is None:
            raise SystemExit(
                f"report_tokens: {prefix}_PILL_CLASS has no class for the evidence "
                f"label {text!r} -- report-template.html's §14 legend defines "
                "measured / modeled / estimated")
        return cls

    # fmt="raw", attribute_only=True on the CLASS half: that value is markup,
    # not language -- the same declaration S3_ROW_CLASS and S4_ROW_CLASS carry,
    # for the same reason (see is_attribute_only()). The LABEL half is the
    # opposite: it is the word a reader reads, so it stays citable prose.
    _tok(f"{prefix}_PILL_CLASS", kind="derived", get=css, fmt="raw",
         attribute_only=True, sources=sources)
    _tok(f"{prefix}_PILL_LABEL", kind="derived", get=label, sources=sources)


def _cleaning_effect_claim(ctx):
    """Section 12's h3 claim, whole: the figure AND the noun phrase and method
    clause around it, so both follow the determination state (ISSUE #168).

    The template used to read "{{CLEANING_EFFECT_PCT}} production gain,
    difference-in-differences vs the control years", which is fixed wording
    wrapped around a value that can be a refusal. A household without the
    measured event published:

        ... ($150): not determined — <reason> production gain,
        difference-in-differences vs the control years  [measured]

    -- the reason mid-sentence, the sentence still asserting a
    difference-in-differences estimate, and a green pill on top. So the claim
    is one token: determined, it leads with the figure and names the method;
    undetermined, it leads with the quantity, says it is not determined, and
    claims no method for a value that was never computed."""
    entry, why = _measured_cleaning()
    if entry is None:
        return f"production gain {_NOT_DETERMINED_VERDICT} — {why}"
    return (f"{_cleaning_effect_pct(ctx)} production gain, "
            "difference-in-differences vs the control years")


_tok("CLEANING_EFFECT_CLAIM", phrase=True, kind="derived", get=_cleaning_effect_claim,
     sources=["data/soiling_results.json:sanity_check_2024_cleaning"
              ".known_cleaning_gain_pct",
              "private/household.yaml:cleaning_history"])
_evidence_pill_tokens(
    "CLEANING_EFFECT",
    determined=lambda: _measured_cleaning()[0] is not None,
    # The meter readings support an attributed effect from one event; the
    # difference-in-differences result is an estimate, not a direct measurement.
    on="estimated · single event",
    sources=["data/soiling_results.json:sanity_check_2024_cleaning"
             ".known_cleaning_gain_pct",
             "private/household.yaml:cleaning_history"])
_SOILING_SCENARIOS = (
    ("A", "scenario_A_this_years_evidence", "the rain-recovery end"),
    ("B", "scenario_B_2024_cleaning_evidence", "the cleaning-implied end"),
)


def _soiling_rate_range(ctx):
    """The bracket §12 reconciles: how fast the array soils, per dry month.

    TWO SCENARIOS, AND EITHER CAN BE ABSENT. soiling_analysis.py writes
    scenario B from the measured cleaning, and for a household whose
    cleaning_history does not contain that event it writes a `status` string
    in place of every field -- the same second shape SEC12_TEASER reads
    (issue #167). This token subscripted rate_pct_per_month unconditionally
    and raised KeyError on it, so resolve_all() failed and no report was
    generated at all (ISSUE #170). It is the second half of that pair: with
    both fixed, a status-shaped artifact leaves every token resolving.

    The refusal is RENDERED, not raised, for the reason CLEANING_EFFECT_PCT's
    docstring gives at length: _claim(..., NOT_DETERMINED, ...) is a
    SystemExit, and a household whose cleanings simply differ from this one's
    must still get its report. Each scenario carries its own reason, so a
    bracket with one live end still states that end rather than collapsing
    to a bare refusal -- what IS measured is published, and only what is not
    is refused (CLAUDE.md section 0).

    Precision: see _trimmed (ISSUE #137)."""
    econ = _json("soiling_results.json")["annual_economics"]
    rates, missing = {}, []
    for label, key, subject in _SOILING_SCENARIOS:
        block = econ.get(key) or {}
        rate = block.get("rate_pct_per_month")
        if rate is None:
            missing.append((subject, _strip_not_determined(block.get("status")) or
                            f"data/soiling_results.json:annual_economics.{key} states "
                            "no rate"))
        else:
            rates[label] = rate
    if rates:
        _figures("SOILING_RATE_RANGE", "how fast the array soils",
                 **{f"scenario_{label}_rate_pct_per_month": rate
                    for label, rate in rates.items()})
    if len(rates) == len(_SOILING_SCENARIOS):
        lo, hi = min(rates.values()), max(rates.values())
        return f"{_trimmed(lo)}–{_trimmed(hi)}%/month"
    reasons = "; ".join(f"{subject}: {why}" for subject, why in missing)
    if not rates:
        return f"{_NOT_DETERMINED_VERDICT} — {reasons}"
    only = _trimmed(next(iter(rates.values())))
    return (f"{only}%/month on the one scenario the artifacts settle; the rest of "
            f"the bracket is {_NOT_DETERMINED_VERDICT} — {reasons}")


_tok("SOILING_RATE_RANGE", kind="derived", get=_soiling_rate_range, dim="%",
     sources=["data/soiling_results.json:annual_economics"])


# ---- Monday appendix ----------------------------------------------------
def _metric_now(ctx):
    return TOKENS["ONPEAK_IMPORT_SHARE_PCT"]["get"](ctx)


_tok("METRIC_NOW", kind="derived",
     get=_metric_now, fmt="pct0",
     sources=["data/report_data.json:periods_chart (on-peak import share)"])
def _metric_target(ctx):
    dp = _json("battery_dispatch_policies.json")
    tot = _json("report_data.json")["totals"]["imp"]
    _refuse_if_zero(
        "METRIC_TARGET", "what on-peak import share a battery leaves after "
        "its published dispatch", "data/report_data.json:totals.imp", tot,
        "there is no imported energy to divide the after-dispatch on-peak "
        "import by")
    return f"~{round(dp['pw3']['onpeak_after_published'] / tot * 100)}%"


_tok("METRIC_TARGET", kind="derived", dim="%", get=_metric_target,
     sources=["data/battery_dispatch_policies.json:pw3.onpeak_after_published",
              "data/report_data.json:totals.imp"])


# ---- per-section one-line verdicts (issue #131) --------------------------
# REPORT-REQUIREMENTS.md section 10 requires every h2 to open with its own one-line
# conclusion. Three mechanisms carry one, and every h2 uses exactly one of
# them: an in-heading verdict ({{S4_VERDICT_SHORT}}, {{S8_VERDICT_SHORT}},
# {{S11_VERDICT_SHORT}}), a <summary> .teaser ({{SEC9_TEASER}},
# {{SEC12_TEASER}}, {{SEC13_TEASER}}), or the <p class="verdict"> line the
# tokens below fill. Rules every sentence here obeys:
#   * it opens with the same "In one sentence: " stem the hand-authored
#     section 10 verdict already uses, and it reads correctly standing alone
#     -- the token owns every sigil and unit, the template contributes none
#     (issue #129);
#   * it is PLAIN TEXT. Token values are HTML-escaped at render
#     (generate_report.py), so a tag, an entity, or a bare "&" would ship as
#     "&amp;" rather than as markup;
#   * the basic-tier ones (sections 0-7 and the Monday appendix) stay inside
#     REPORT-REQUIREMENTS.md section 10's density cap -- 35 words to the first sentence
#     break, at most one parenthetical or em-dash aside before it;
#   * a qualitative COMPARISON in the sentence is computed, not asserted, so
#     it inverts rather than lies if the artifacts move.
VERDICT_STEM = ""


def _battery_model_short():
    """BATTERY_MODEL without its parenthetical acronym gloss -- these
    sentences already spend their one allowed aside elsewhere."""
    return re.sub(r"\s*\([^)]*\)", "", TOKENS["BATTERY_MODEL"]["value"]).strip()


# WHAT THE FREE FIX ACTUALLY MOVES, per behavior_rebuild.py's own ladder.
#
# Scenarios a and b shift EV SESSIONS and nothing else. Scenarios c and d
# shift flexible HOUSE load -- on top of the EV shift where the household has
# an EV, and on their own where it does not, which is why the generator gives
# them two labels ("c: EV + 25% flexible house load" against "c: 25% flexible
# house load"). So naming the move takes the scenario key AND whether the EV
# rungs exist at all, and the three answers are three different true
# sentences rather than one hedged one.
#
# Each entry is (the adjective naming the fix, the noun naming what it
# shifts, whether that includes EV charging, the short name a HEADING can
# carry). The adjective for key "a" is load-bearing beyond prose: it is also
# the SUBJECT of the derived-from-one-another refusal below, which
# test_report_tokens pins by string.
#
# THE FOURTH ENTRY IS FOR MARKUP, NOT PROSE (issue #147, adversarial
# review). Seven tokens were made to render truthfully for a household with
# no EV while the template AROUND them went on asserting one, so the page
# stayed false with every token correct -- a <h3> reading "success metrics
# for the EV fix" over figures that say there is no EV. A heading has room
# for two or three words and no room for a clause, so the fix's name comes in
# a heading-sized form as well as a sentence-sized one, out of the same
# branch: one reading of the artifacts, three renderings of it, and no site
# left free to name the fix its own way.
def _free_fix_move(token, key):
    """(fix_name, move_noun, moves_ev, short_name) for the scenario
    packages.LOW prices."""
    if key in ("a", "b"):
        return "EV-charging", "EV charging", True, "EV"
    if key in ("c", "d"):
        det, _reason = _ev_detection()
        if det is None:
            return "load-shift", "flexible house load", False, "house-load"
        return ("EV-and-house-load", "EV charging and flexible house load", True,
                "EV-and-house-load")
    raise SystemExit(
        f"report_tokens: {token} cannot name the free behavior fix -- "
        f"data/package_results.json:packages.LOW.free_fix_scenario is {key!r}, which is "
        f"not one of analysis/behavior_rebuild.py's four shift scenarios (a, b, c, d), "
        f"so nothing here knows what the move actually shifts")


def _free_fix_scenario_key(token):
    """packages.LOW.free_fix_scenario: analysis/package_results.py's OWN
    statement of which behavior_rebuild.py shift scenario the free fix is.

    ONE READER, because every consumer that re-derives this branch is free to
    disagree with the generator about which rung the LOW package IS -- the
    failure the field was added to make impossible (see _free_fix_saving).
    _free_fix_saving reads it here, and so does section 0's free-win card,
    which needs the key itself to name the compliance rung its label states.

    FAILS CLOSED ON AN ARTIFACT THAT PREDATES THE FIELD rather than falling
    back to "a": on a household with no EV that fallback points the
    whole-dollar rounding guard at a not-applicable stub with no `saved`
    field at all."""
    package = _json("package_results.json")["packages"]["LOW"]
    if "free_fix_scenario" not in package:
        raise SystemExit(
            f"report_tokens: {token} cannot check what the free behavior fix is worth -- "
            "data/package_results.json:packages.LOW carries no free_fix_scenario, so "
            "nothing states which of behavior_rebuild.json's scenarios its savings_yr is "
            "the rounding of. Regenerate it with analysis/package_results.py, which "
            "writes that field beside savings_yr")
    return package["free_fix_scenario"]


def _free_fix_saving(token):
    """(behavior_saving, package_saving, saves_money, move) for the free
    behavior fix: data/behavior_rebuild.json:scenarios.<k>.saved,
    data/package_results.json:packages.LOW.savings_yr, whether the artifacts
    say the move is worth making, and _free_fix_move's naming of it.

    Three sentences pass through here, which is the point of it being one
    place: section 0 ("the free EV-charging fix saves a modeled $X/yr
    whatever you buy"), section 7 ("the free EV-charging fix is worth a
    modeled $X/yr") and the Monday appendix ("reprogramming the chargers this
    week ... captures the free savings").

    WHICH SCENARIO IS READ OFF THE GENERATOR'S OWN STATEMENT OF IT, never
    re-derived here (issue #147). analysis/package_results.py writes
    `free_fix_scenario` beside `savings_yr` naming the scenario that figure is
    the rounding of: "a" for a household with an EV, and "c" -- the pure
    house-load shift, still free, still the LOW package -- for one whose
    intake says household.has_ev is false, where scenarios a and b are
    not-applicable stubs with no `saved` field at all. Re-deriving that branch
    here (say, from whether scenario a is stubbed) would be a second
    implementation of the generator's choice, free to disagree with it: the
    guard below would then check a scenario that did not feed savings_yr and
    either pass vacuously or fire on a household it was never about. Reading
    the field is what makes the check impossible to point at the wrong
    scenario.

    RELATIONSHIP: ONE DERIVED FROM THE OTHER. analysis/package_results.py
    reads behavior_rebuild.json and writes `savings_yr` as literally
    `round(scenarios[free_fix_scenario].saved)` -- one figure and its
    whole-dollar rounding,
    not two measurements to be cross-checked. The previous guard compared
    their SIGNS, so a household saving $0.37/yr had sign +1 against a rounded
    sign of 0, the pair read as "two committed artifacts contradicting each
    other", and every household saving under fifty cents a year got no report
    at all (issue #131 review round 4, finding 2). What a derivation permits
    is checked instead: they may differ by up to the half-dollar the rounding
    itself moves them, and no more. Past that the artifacts really have come
    apart -- packages.LOW.savings_yr was composed from a DIFFERENT run of
    behavior_rebuild.py than the one committed beside it -- and that is a real
    contradiction, because the two are supposed to be one number.

    THE SIGN IS TAKEN ON THE ROUNDED FIGURE, which is the figure all three
    sentences PRINT: every one of them formats through _usd0, so a $0.37
    saving reads "$0/yr" on the page whichever field it came from. Deciding
    "worth doing" off the unrounded value would have sold a move the same
    sentence prices at $0, and sent a -$0.37 loss into the loss branch to
    print "costs a modeled $-0/yr".

    Three states, and ZERO IS NOT THE SAME STATE AS A LOSS:

      SUPPORTED           the rounded figure is above zero. The three
                          sentences sell it and quote it.
      SUPPORTED_OPPOSITE  it is exactly zero, or below it. Those are
                          DIFFERENT sentences, so every caller reads the sign
                          as well as the boolean: "adds no modeled saving"
                          and "costs a modeled $800/yr" are not
                          interchangeable. Rendering a modeled loss as a
                          neutral non-event is what sent the Monday appendix
                          after an afternoon's work the model prices at
                          -$800/yr (issue #131 review round 2, finding 4).
      NOT_DETERMINED      either figure is non-finite, or the pair has
                          drifted past what the rounding explains.

    A LOSS IS STATED, NOT REFUSED, and the reason is the tri-state rule
    itself: state 3 is for questions the artifacts do not settle, and a loss
    they agree on is settled. CLAUDE.md section 0 requires publishing what the
    data shows rather than withholding an unwelcome finding, and the
    reader-harm here (an appendix recommending a move the model prices as a
    loss) is cured by SAYING it loses money -- strictly more informative than
    withholding fifteen sections.
    """
    package = _json("package_results.json")["packages"]["LOW"]
    # FAIL CLOSED ON AN ARTIFACT THAT PREDATES THE FIELD rather than falling
    # back to "a" -- _free_fix_scenario_key carries that refusal, and it is
    # the ONE reader of the field, so the card in section 0 and the three
    # verdict sentences cannot end up pointing at different scenarios.
    key = _free_fix_scenario_key(token)
    fix_name, move_noun, moves_ev, short_name = _free_fix_move(token, key)
    node, reason = _shift_scenario(key)
    # The generator named a scenario it also published as a not-applicable
    # stub. That is not this household having no EV -- it is the two artifacts
    # contradicting each other about which rung the LOW package IS -- so it
    # refuses rather than rendering either figure.
    if node is None:
        raise SystemExit(
            f"report_tokens: {token} cannot say what the free behavior fix is worth -- "
            f"data/package_results.json:packages.LOW.free_fix_scenario names scenario "
            f"{key!r}, which data/behavior_rebuild.json publishes as not applicable "
            f"({reason}), so the package prices a move its own source says does not "
            "exist here. Regenerate both with analysis/behavior_rebuild.py then "
            "analysis/package_results.py, in that order, from one run")
    saved = node["saved"]
    low = package["savings_yr"]
    _require_derived(
        token, f"what the free {fix_name} fix is worth", saved, low,
        _WHOLE_DOLLAR_ROUNDING,
        f"data/package_results.json:packages.LOW.savings_yr is {low!r}/yr, which is "
        f"not the whole-dollar rounding of the {saved!r}/yr its own generator reads "
        f"out of data/behavior_rebuild.json:scenarios.{key}.saved -- the two artifacts "
        "were composed from different runs")
    saves = _sign_claim(
        token, f"whether shifting {move_noun} is worth doing", low,
        f"data/package_results.json:packages.LOW.savings_yr is {low!r}/yr")
    return saved, low, saves, (fix_name, move_noun, moves_ev, short_name)


def _free_fix_clause(saving, saves, move_noun, sell):
    """One free-fix clause, in the sentence the state calls for.

    `move_noun` names what the move actually shifts -- _free_fix_move's
    reading of the scenario packages.LOW prices, so a household with no EV
    reads "shifting flexible house load" rather than being told about a
    charger it does not own (issue #147).

    `sell` is a CALLABLE returning the SUPPORTED wording (each section sells
    the move in its own words); the two SUPPORTED_OPPOSITE wordings are
    shared, because a zero and a loss mean the same thing in all three
    sections and only the selling sentence differs between them.

    A callable and not a string, because both selling sentences interpolate
    the saving behind a dollar sigil -- "saves a modeled $X/yr" -- and passing
    them by value built that string on the loss branch too, where the figure
    is negative and _usd0 has nothing honest to render (issue #131 review
    round 5, part B). The sentence that cannot be true is now never composed,
    rather than composed as "$-800" and then thrown away.

    `saving` is the WHOLE-DOLLAR figure the caller also prints, never the
    unrounded one -- see _free_fix_saving -- so the zero branch is reached by
    exactly the values that render as "$0"."""
    if saves:
        return sell()
    if saving == 0:
        return f"shifting {move_noun} adds no modeled saving"
    return f"shifting {move_noun} costs a modeled {_usd0(-saving)}/yr"


# ---- section 0's free-win card, both cells -------------------------------
#
# THE TEMPLATE USED TO OWN BOTH, and on a household with no EV both were
# false while the token between them was correct (issue #147, the review
# adversarial review). The markup read:
#
#   <div class="big">{{EV_FIX_SAVINGS_100}}/yr</div>
#   <div class="lbl">Free win: fully super-off-peak EV charging
#                    (session-level, 100% compliance)</div>
#
# EV_FIX_SAVINGS_100 renders behavior_rebuild.py's own "not applicable --
# household.has_ev is false ..." on such a household, so the card published
# that SENTENCE in its headline cell with "/yr" welded onto the end of it,
# under a label announcing a free EV-charging win to a house with no EV. Both
# halves of the card had to move into tokens, and for two different reasons:
#
#   THE UNIT BELONGS TO THE FIGURE. A cell that renders either a dollar
#   amount or a sentence cannot have "/yr" appended by the template, because
#   the template cannot know which one it got. The token owns its own unit,
#   the way issue #129 made every token own every sigil it states.
#
#   THE LABEL IS A CLAIM. No value the figure could render would fix
#   "fully super-off-peak EV charging" over a household with no EV -- the
#   falsehood is in the words beside the number. Same rule
#   HOUSE_LOAD_COLUMN_HEADER applies to the outage table's column heading.
#
# Both cells read the scenario packages.LOW ACTUALLY PRICES rather than
# hardcoding scenario a, so the card, section 0's verdict, section 7 and the
# Monday appendix are four renderings of one reading.
def _free_win_card_figure(ctx):
    """The card's headline cell: the free fix's own annual saving, with its
    unit. BARE, NOT TILDE (issue #136): `saved` is behavior_rebuild.json's
    same cents-precision `scenarios.<key>.saved` field EV_FIX_SAVINGS_100 and
    EV_FIX_SAVINGS_80 read, rounded to the same whole-dollar baseline every
    currency figure in this report uses -- see the "~" rule above
    _usd0_tilde. This token used to hedge that rounding while its two
    siblings did not, on the same artifact at the same precision. Signed
    because the shift comes back negative on a household it costs money --
    _usd0_signed renders every non-negative value exactly as the unsigned
    formatter does, so the EV household's cell is unchanged to the
    character."""
    saved, _low, _saves, _move = _free_fix_saving("S0_FREE_WIN_CARD_FIGURE")
    return f"{_usd0_signed(saved)}/yr"


_tok("S0_FREE_WIN_CARD_FIGURE", dim="$", kind="derived", get=_free_win_card_figure,
     sources=["data/package_results.json:packages.LOW.free_fix_scenario (which "
              "behavior_rebuild.json scenario the free fix is)",
              "data/behavior_rebuild.json:scenarios.<that scenario>.saved",
              "data/package_results.json:packages.LOW.savings_yr (rounding guard)"])


def _free_win_card_label(ctx):
    """The card's label cell: what the figure beside it is a saving ON, and
    whether it is a win at all.

    THE COMPLIANCE RUNG IS NAMEABLE ONLY FOR SCENARIO a, whose definition
    behavior_rebuild.py fixes ("a: EV-only, 100% compliance", off the
    session-level detector whose rule detection.rule publishes). Every other
    rung gets the general form built on _free_fix_move's noun, which states
    what moves without asserting a compliance share no artifact pins for it.

    THREE STATES, the same three _free_fix_clause carries: the word "Free
    win" is a claim about the sign of the figure printed directly above it,
    and a card headed "Free win" over a modeled loss is the same class of
    falsehood this token exists to remove. A zero and a loss are different
    readings for someone deciding what to do on Monday, so they get different
    labels."""
    token = "S0_FREE_WIN_CARD_LABEL"
    _saved, low, saves, (_fix_name, move_noun, _ev, _short) = _free_fix_saving(token)
    key = _free_fix_scenario_key(token)
    if key == "a":
        what = "fully super-off-peak EV charging (session-level, 100% compliance)"
    else:
        what = f"shifting {move_noun} into the super-off-peak window"
    if saves:
        return f"Free win: {what}"
    if low == 0:
        return f"No modeled saving: {what}"
    return f"Costs money here: {what}"


_tok("S0_FREE_WIN_CARD_LABEL", phrase=True, kind="derived", get=_free_win_card_label,
     sources=["data/package_results.json:packages.LOW.free_fix_scenario (which "
              "behavior_rebuild.json scenario the free fix is, and so what the "
              "label says the figure is a saving on)",
              "data/behavior_rebuild.json:detection (the not-applicable stub that "
              "renames the move)",
              "data/package_results.json:packages.LOW.savings_yr (sign)"])


def _free_fix_short_name(ctx):
    """The free fix's name in HEADING size -- "EV", "house-load",
    "EV-and-house-load".

    The Monday appendix's third heading reads "Pre-registered success metrics
    for the {{FREE_FIX_SHORT_NAME}} fix", and before issue #147 that "EV" was
    a template literal: a heading asserting an EV over a table of metrics for
    a household that has none. A heading has no room for the clause
    _free_fix_move's `fix_name` spends, so the same branch answers in two
    lengths rather than the markup picking a name of its own."""
    _saved, _low, _saves, (_fix_name, _move_noun, _ev, short) = \
        _free_fix_saving("FREE_FIX_SHORT_NAME")
    return short


_tok("FREE_FIX_SHORT_NAME", kind="derived", get=_free_fix_short_name,
     sources=["data/package_results.json:packages.LOW.free_fix_scenario (which "
              "behavior_rebuild.json scenario the free fix is)",
              "data/behavior_rebuild.json:detection (the not-applicable stub that "
              "renames the move)"])


# The MID package's two battery-alone scenarios, in the order section 0's
# payback range reads them: (saving field, payback field, the phrase naming
# the scenario). analysis/package_results.py sources the first from
# battery_dispatch_policies.json's published pw3 policy block -- the battery
# billed against the UNSHIFTED baseline -- and the second from that artifact's
# post_behavior.mid.battery_marginal, the same battery billed against the year
# AFTER the EV shift.
_MID_BATTERY_SCENARIOS = (
    ("battery_alone_yr", "battery_alone_payback_yr",
     "on the unshifted baseline"),
    ("battery_alone_post_ev_fix_yr", "battery_alone_payback_post_fix_yr",
     "after the free EV-charging fix"),
)
_POST_FIX = 1     # the scenario index sections 0 and 7 word themselves off


def _battery_alone(token):
    """(repays, post_fix_saving, post_fix_payback, quotable_paybacks) for the
    MID package's battery -- ONE verdict, shared by sections 0 and 7 and by
    the section 0 payback card.

    Sections 0 and 7 describe the SAME purchase out of the SAME package and
    used to judge it off two different fields, so a mixed pair could publish
    "a Tesla Powerwall 3 does not repay its own cost" in the report's most
    prominent sentence and "adds its own $2,238/yr" in section 7, in the same
    document (issue #131 review round 2, finding 1). One decision, here.

    RELATIONSHIP, battery_alone_yr against battery_alone_post_ev_fix_yr:
    DIFFERENT SCENARIOS. Trace them through analysis/package_results.py into
    analysis/battery_dispatch_policies.py and the first is `base - billed(the
    year with a battery)` while the second is `b_sh - b2`, the same battery
    against the EV-SHIFTED year. They are not two measurements of one
    quantity; they are the battery's value before and after the free fix, and
    CLAUDE.md section 1b describes exactly that overlap as the expected
    result of modelling behavior and hardware together. A household whose
    battery value is mostly EV arbitrage the free fix already captures gets
    +$2,328 against -$50 -- an ordinary, correct answer -- and the previous
    guard, which required the two to agree in SIGN, aborted the entire report
    over it (issue #131 review round 4, finding 1). Nothing gates on their
    agreement now.

    The verdict is the POST-FIX scenario's, and only its. It is the saving
    that coexists with the behavior fix every package recommends first, it is
    what the payback quoted beside it is computed from, and it is what the
    HIGH package's expansion marginal is measured against.

    RELATIONSHIP, each saving against ITS OWN payback: ONE DERIVED FROM THE
    OTHER. package_results.py writes `round(packages.MID.cost / saving, 1)`,
    and all three of those fields are in the artifact, so the derivation is
    checkable exactly -- to the twentieth of a year its own rounding moves it.
    Past that the artifact contradicts itself about one quantity and neither
    the "sound optional buy" clause nor the "does not repay" one can be
    written on top of it. This subsumes the old "positive savings against
    non-positive paybacks" guard and is strictly tighter, while comparing
    only fields that really are two forms of one number.

    `quotable_paybacks` are the paybacks that EXIST: a scenario has one only
    where its own saving is positive, because cost divided by a loss is not a
    length of time. Section 0's card publishes them and must never print one
    of the negatives (see _payback_range).
    """
    mid = _json("package_results.json")["packages"]["MID"]
    cost = mid["cost"]
    # The cost is the numerator of every payback below, so without a usable
    # one no payback can be CHECKED -- each would be quoted on the artifact's
    # own say-so.
    #
    # But that is a reason to refuse a PAYBACK, not a reason to refuse the
    # report. Round four checked it unconditionally, up front, and so aborted
    # every household whose package_results.json carries an unusable MID cost
    # even where nothing downstream quotes a payback at all: the battery does
    # not repay, both callers render "never repays its own cost", section 0's
    # card fails closed on its own, and fifteen sections went with it anyway
    # (issue #131 review round 5, finding 4). So it is a condition on the
    # value being USED, checked below once it is known whether any payback
    # survives to be printed. The derivation check is skipped rather than
    # silently passed while the cost is unusable -- skipping it cannot leak a
    # payback, because the same unusable cost makes the refusal below fire on
    # every path that would have printed one.
    cost_ok = _finite(cost) and cost > 0
    savings, paybacks, quotable = [], [], []
    for save_key, pb_key, label in _MID_BATTERY_SCENARIOS:
        save, pb = mid[save_key], mid[pb_key]
        # The quotient has to EXIST to be compared against: a non-finite or
        # zero saving has none. A non-finite PAYBACK is not excused the same
        # way -- an infinity is exactly what a broken artifact reports beside
        # a real saving, and _require_derived refuses it by name.
        if cost_ok and _finite(save) and save != 0:
            _require_derived(
                token, f"how long the battery takes to repay its own cost {label}",
                cost / save, pb, _TENTH_YEAR_ROUNDING,
                f"data/package_results.json:packages.MID divides its {cost!r} cost by "
                f"a {save!r}/yr {save_key} to {cost / save:.4f} yr, but reports "
                f"{pb_key} as {pb!r} -- more than rounding apart, so the artifact "
                "contradicts itself about one quantity")
        savings.append(save)
        paybacks.append(pb)
        if _finite(save, pb) and save > 0 and pb > 0:
            quotable.append(pb)
    post, pb_post = savings[_POST_FIX], paybacks[_POST_FIX]
    repays = _sign_claim(
        token, "whether the battery repays its own cost", post,
        f"data/package_results.json:packages.MID reports a "
        f"battery_alone_post_ev_fix_yr of {post!r}/yr")
    # NOW the cost matters, and only now: a payback is about to be quoted --
    # by section 7's "(~6.5-yr payback)" clause, which renders whenever the
    # battery repays, or by section 0's card, which prints every quotable
    # payback -- and there is no verified numerator behind it.
    _claim(token, "how long the battery takes to repay its own cost",
           SUPPORTED if cost_ok or not (repays or quotable) else NOT_DETERMINED,
           f"data/package_results.json:packages.MID reports a cost of {cost!r}, which "
           "is not a positive, finite amount to divide by a saving")
    # A battery that repays has a payback, and both callers go on to print
    # one. The derivation check above already rules this out through every
    # path a real artifact can take -- it is here so that the emptiness can
    # never reach _payback_span as a bare min() on an empty sequence, which
    # would surface as a ValueError instead of this module's named refusal.
    _claim(token, "how long the battery takes to repay its own cost",
           SUPPORTED if quotable or not repays else NOT_DETERMINED,
           f"data/package_results.json:packages.MID reports a positive "
           f"battery_alone_post_ev_fix_yr of {post!r}/yr against a cost of {cost!r} "
           f"and paybacks of {paybacks!r}, none of which is a usable quotient")
    return repays, post, pb_post, quotable


def _payback_span(paybacks):
    """"6.2–6.5" over a spread of real paybacks, "6.5" over one -- or over
    several that print the same, since "6.5–6.5" is not a range."""
    lo, hi = f"{min(paybacks):.1f}", f"{max(paybacks):.1f}"
    return lo if lo == hi else f"{lo}–{hi}"


def _battery_warranty_years(token):
    """How many years the battery is warranted for, off the artifact whose own
    decision rule is already written in those terms.

    data/uncertainty_results.json:meta.warranty_yr is what
    analysis/uncertainty_propagation.py's WARRANTY_YR writes out, and the
    figure the rest of this analysis already decides by: that module reports
    prob_within_warranty_10yr as the battery's headline probability, and
    data/battery_sizing_curve.json stops sizing at "the first grid point whose
    own marginal kWh ... pays back ... in more than 10 years (the Powerwall 3
    warranty term)". So the threshold below is READ, not invented -- which is
    the only reason this module is allowed to have one at all (CLAUDE.md
    section 0)."""
    years = _json("uncertainty_results.json")["meta"]["warranty_yr"]
    _claim(token, "how long the battery is warranted for",
           SUPPORTED if _finite(years) and years > 0 else NOT_DETERMINED,
           f"data/uncertainty_results.json:meta.warranty_yr is {years!r}, which is not "
           "a positive, finite number of years")
    return years


def _s0_verdict(ctx):
    # "the rate plan is right" is section 3's claim, made here in the
    # report's most prominent sentence -- so it goes through section 3's own
    # ranking rather than being asserted on the strength of the plan the
    # household happens to be on. Shared helper, not a second implementation:
    # the two must never disagree about which plan wins.
    #
    # Three-way, because the ranking has three outcomes and each of them is a
    # true sentence about some household: sole cheapest, tied for cheapest,
    # beaten. Each claim has its own sentence, so the conclusion stays plain
    # without packing plan choice and purchase evidence into one lead.
    standing, plan, _plan_total, _cheapest, winners = _plan_standing(ctx, "S0_VERDICT")
    if standing == "win":
        plan_clause = "the rate plan is right"
    elif standing == "tie":
        plan_clause = "the rate plan ties for cheapest"
    else:
        plan_clause = "a cheaper rate plan exists"
    # Same shape, second claim, three states: "saves a modeled $X/yr" is false
    # at X <= 0, and an exact zero and a modeled LOSS are not the same
    # sentence either (see _free_fix_saving, shared with sections 7 and 15).
    # The WHOLE-DOLLAR figure, in the branch test and in the sentence: it is
    # what _usd0 prints either way, and passing the unrounded one sent a
    # -$0.37 saving into the loss branch to render "costs a modeled $-0/yr".
    # The fix is NAMED from the scenario packages.LOW actually prices, not
    # asserted: "the free EV-charging fix" over a house with no EV is a claim
    # about hardware it does not own (issue #147).
    _saved, low, free_fix_saves, (fix_name, move_noun, _ev, _short) = \
        _free_fix_saving("S0_VERDICT")
    fix_clause = _free_fix_clause(
        low, free_fix_saves, move_noun,
        lambda: f"the free {fix_name} fix saves a modeled {_usd0(low)}/yr")
    # Whether the battery repays its own cost is decided in ONE place, off ONE
    # scenario, shared with section 7 and with the payback card -- the three
    # used to read the package independently and could publish opposite
    # verdicts on the same battery in the same report. _battery_alone carries
    # the artifact-consistency refusals. S0 compares the purchase AFTER the
    # free change; its saving, displayed payback and warranty judgment must
    # all use that scenario. The separate card retains the labeled range.
    repays, _post, pb_post, _quotable = _battery_alone("S0_VERDICT")
    # "SOUND OPTIONAL BUY" IS A MAGNITUDE CLAIM, NOT A SIGN CLAIM.
    #
    # It used to be selected by `repays` alone -- battery_alone_post_ev_fix_yr
    # > 0 -- so a battery saving a few dollars a year against a ~$14,500
    # purchase read as a sound buy in the report's most prominent sentence,
    # with the payback beside it running to three figures. Nothing weighed the
    # saving or the payback against the cost (issue #131 review round 6,
    # finding 6). A sign test answers "does this repay at all"; the word
    # "sound" answers "does it repay inside the life of the thing you are
    # buying", and only the second is a purchase recommendation.
    #
    # The horizon is the battery's own warranted life, read off
    # data/uncertainty_results.json -- the same term the Monte Carlo already
    # reports its headline probability against and the sizing curve already
    # stops at. So the branch turns on a committed figure, and a household
    # whose battery repays only past that term gets the true sentence (its
    # payback, and that it lands past the warranty) rather than either a
    # confident "sound" or a withheld report. Compare the post-change
    # payback the sentence prints, never the pre-change alternative.
    if repays:
        warranty = _battery_warranty_years("S0_VERDICT")
        if pb_post <= warranty:
            battery_clause = (f"a {_battery_model_short()} has a conditional "
                              f"{pb_post:.1f}-year modeled hardware-alone payback after that free change")
        else:
            battery_clause = (f"a {_battery_model_short()} repays in {pb_post:.1f} years "
                              f"after that free change, past its {warranty:g}-year warranty")
    else:
        # A non-positive post-change saving has no purchase payback, even
        # when the battery would repay against the unshifted baseline.
        battery_clause = (f"a {_battery_model_short()} does not repay its own cost "
                          "after that free change")
    # "hardware-alone" is deliberate: CLAUDE.md section 2 forbids crediting
    # the free behavior saving to the hardware. Both warranty branches and
    # the no-payback branch state the same post-change purchase basis.
    #
    # This clause used to read "the biggest win costs nothing". On the plain
    # reading -- the largest saving available is the free one -- that is
    # false on this household's own artifacts: the EV fix is worth
    # scenarios.a.saved and the battery's own post-fix saving
    # (packages.MID.battery_alone_post_ev_fix_yr) is larger. Only a
    # net-of-cost or per-dollar reading rescued it, and a reader does not
    # silently apply one to the word "biggest". What is TRUE, and what the
    # section actually needs, is that the free move is large and does not
    # depend on buying anything -- so the sentence says exactly that and
    # ranks nothing. No guard can fix a superlative that no artifact
    # supports; the honest fix is to stop claiming it.
    return (f"{fix_clause[0].upper() + fix_clause[1:]}. "
            f"For this house, {plan_clause}. "
            f"{battery_clause[0].upper() + battery_clause[1:]}. "
            "The named portable-storage comparison separates battery returns from panel returns.")


_tok("S0_VERDICT", phrase=True, kind="derived", get=_s0_verdict,
     sources=["data/package_results.json:packages.LOW.free_fix_scenario (which "
              "behavior_rebuild.json scenario the free fix is)",
              "data/behavior_rebuild.json:scenarios.<that scenario>.saved",
              "data/package_results.json:packages.LOW.savings_yr (sign guard)",
              "data/package_results.json:packages.MID.battery_alone_payback_yr",
              "data/package_results.json:packages.MID.battery_alone_payback_post_fix_yr",
              "data/uncertainty_results.json:meta.warranty_yr",
              "data/plan_results.csv (the household provider's total column)",
              "private/household.yaml:household.plan", "private/household.yaml:household.cca"])


def _daily_production_series():
    """{column: {date: kWh}} for every numeric column of
    data/threeway_production_validation.csv (its first column is the date)."""
    rows = _csv_rows("threeway_production_validation.csv")
    if not rows:
        raise SystemExit("report_tokens: data/threeway_production_validation.csv is empty")
    date_key = list(rows[0])[0]
    series = {}
    for col in list(rows[0])[1:]:
        vals = {r[date_key]: float(r[col]) for r in rows if r[col] not in (None, "")}
        if vals:
            series[col] = vals
    if len(series) < 2:
        raise SystemExit("report_tokens: data/threeway_production_validation.csv has "
                          "fewer than two usable production series to correlate")
    return series


def _min_pairwise_daily_correlation():
    """The WEAKEST pairwise daily Pearson correlation among the committed
    production series, over the dates each pair shares. Weakest, not mean:
    the claim it backs is 'they all agree at least this well', which a mean
    could satisfy while one pair drifted."""
    series = _daily_production_series()
    names = sorted(series)
    worst = None
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            shared = sorted(set(series[a]) & set(series[b]))
            if len(shared) < 30:
                raise SystemExit(f"report_tokens: production series {a!r} and {b!r} "
                                  f"share only {len(shared)} dated observations -- too "
                                  "few to quote a daily correlation from")
            xs = [series[a][d] for d in shared]
            ys = [series[b][d] for d in shared]
            mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
            cx = [x - mx for x in xs]
            cy = [y - my for y in ys]
            den = (sum(v * v for v in cx) * sum(v * v for v in cy)) ** 0.5
            if den == 0:
                raise SystemExit(f"report_tokens: production series {a!r}/{b!r} has zero "
                                  "variance; a correlation is undefined")
            r = sum(u * v for u, v in zip(cx, cy)) / den
            worst = r if worst is None else min(worst, r)
    return worst


# A GUARD BOUND, not a measured or published quantity: no artifact in this
# repo reports a "minimum correlation at which two production series agree",
# and inventing a round one would be the kind of unsourced figure CLAUDE.md
# section 0 forbids. So it is composed from the two FIXED constants already
# committed in analysis/threeway_production_validation.py -- the generator
# that WRITES the file this token correlates. That script refuses to publish
# unless (a) the two reference instruments correlate at least
# REF_CORRELATION_SANITY_MIN with each other, and (b) the third, derived
# series sits no more than CORRELATION_FLOOR_BELOW_REF beneath that observed
# reference correlation. Their difference is therefore the weakest pairwise
# correlation a passing run of that generator can put into the artifact:
# below it, the file did not come from a run its own validator would have
# published, and the word "agree" has nothing left to stand on. Never
# rendered -- it gates the sentence, it does not appear in it.
MIN_AGREEMENT_CORRELATION = (tpv.REF_CORRELATION_SANITY_MIN
                             - tpv.CORRELATION_FLOOR_BELOW_REF)


def _whole_kwh_rounding_bound():
    """The +/-N kWh a printed whole-kWh bucket can hide.

    DERIVED from analysis/tou_audit.py's ROUNDING_PER_BUCKET -- the constant
    the generator itself used -- and then CROSS-CHECKED against the sentence
    data/tou_audit_summary.json's tolerance.basis prints.

    The direction is the fix (issue #131 review round 2, finding 8). The
    previous version regex-parsed that prose and returned the parsed number as
    the bound, so the digit S1_VERDICT's sentence is held to came out of a
    hand-typed string, while the docstring claimed the constant was its
    source. Now the constant IS the source and the prose is corroboration.
    Both refusals are kept, and both are real: an artifact stating a
    DIFFERENT bound was written by a different vintage of the generator and is
    not one this sentence may quote, and a tolerance.basis that no longer
    states a bound at all has stopped corroborating the digit -- neither is
    silently ignored in favour of the constant."""
    bound = ta.ROUNDING_PER_BUCKET
    basis = _json("tou_audit_summary.json")["tolerance"]["basis"]
    m = re.search(r"per-bucket rounding bound is ([\d.]+) kWh", basis)
    if not m:
        raise SystemExit(
            "report_tokens: S1_VERDICT cannot check the rounding digit it claims -- "
            "data/tou_audit_summary.json:tolerance.basis no longer states a per-bucket "
            f"rounding bound to corroborate analysis/tou_audit.py's {bound} kWh "
            f"ROUNDING_PER_BUCKET: {basis!r}")
    stated = float(m.group(1))
    if stated != bound:
        raise SystemExit(
            f"report_tokens: data/tou_audit_summary.json states a {stated} kWh per-bucket "
            f"rounding bound while analysis/tou_audit.py's ROUNDING_PER_BUCKET is "
            f"{bound}; the artifact and its generator disagree about "
            "the digit S1_VERDICT's sentence quotes")
    return bound


def _s1_verdict(ctx):
    ab = _json("tou_audit_summary.json")["rules"]["as_billed"]
    # Fail closed rather than publish a false claim: the sentence says every
    # billed bucket rebuilds, so a single failing bucket must stop the render.
    if ab["buckets_failing"]:
        raise SystemExit(
            f"report_tokens: S1_VERDICT refuses to claim all {ab['buckets']} billed TOU "
            f"buckets rebuild -- data/tou_audit_summary.json:rules.as_billed reports "
            f"{ab['buckets_failing']} failing bucket(s): {ab.get('failing_buckets')}")
    # buckets_failing alone does not prove what this sentence says. A bucket
    # PASSES the audit within max(1.0 kWh, 0.5% of billed), which on the
    # largest committed bucket (1,379 kWh) is a +/-6.9 kWh band -- while the
    # sentence claims agreement "to the whole-kWh rounding digit the
    # statements print", a +/-0.5 kWh claim. So zero failing buckets can hold
    # with the real residual ten times what the words assert. Guard the
    # quantity the sentence actually asserts: the worst residual in the file,
    # against the artifact's own stated whole-kWh rounding bound.
    bound = _whole_kwh_rounding_bound()
    residual = ab["max_abs_residual_kwh"]
    # Finiteness before the two comparisons and before the sentence prints the
    # bucket count: `nan > bound` and `nan < MIN_AGREEMENT_CORRELATION` are
    # both False, so a nan walked past BOTH refusals below and published
    # "all nan billed TOU buckets rebuild ... at nan daily correlation" as a
    # measured claim (issue #131 review round 5, part B's sweep).
    _require_finite("S1_VERDICT", "whether the billed TOU buckets rebuild",
                    buckets=ab["buckets"], max_abs_residual_kwh=residual,
                    whole_kwh_rounding_bound=bound)
    if residual > bound:
        raise SystemExit(
            f"report_tokens: S1_VERDICT refuses to claim the billed TOU buckets rebuild "
            f"to the whole-kWh rounding digit -- data/tou_audit_summary.json:rules."
            f"as_billed.max_abs_residual_kwh is {residual} kWh against the {bound} kWh "
            f"bound its own tolerance.basis states for a printed whole-kWh bucket "
            f"(the audit's own pass rule is looser, so {ab['buckets_failing']} failing "
            "bucket(s) does not establish this)")
    # Same reason, second claim. A correlation coefficient is a signed ratio,
    # so r <= 0 makes the printed number contradict the word beside it
    # ("agree at -0.1300 daily correlation") -- but a merely POSITIVE r does
    # not earn the word either: "agree at 0.0010 daily correlation" describes
    # three series that share almost no day-to-day shape. The sentence claims
    # agreement, so it has to clear the weakest agreement the artifact's own
    # generator would ever publish (MIN_AGREEMENT_CORRELATION above).
    r = _min_pairwise_daily_correlation()
    _require_finite("S1_VERDICT", "whether the production series agree",
                    weakest_pairwise_daily_correlation=r)
    if r < MIN_AGREEMENT_CORRELATION:
        raise SystemExit(
            f"report_tokens: S1_VERDICT refuses to say the compared production series "
            f"agree -- data/threeway_production_validation.csv's weakest pair correlates "
            f"at {r:.4f} daily, under the {MIN_AGREEMENT_CORRELATION:.4f} floor "
            f"analysis/threeway_production_validation.py's own publication gate implies")
    # No apostrophe, no ampersand, no tag anywhere in these sentences: token
    # values are HTML-escaped at render (an apostrophe would ship as &#x27;),
    # so the plain text is also the rendered text.
    return (f"{VERDICT_STEM}All {ab['buckets']} billed TOU energy buckets match within "
            "statement rounding, and the compared production series agree at "
            f"{r:.4f} daily correlation.")


_tok("S1_VERDICT", phrase=True, kind="derived", get=_s1_verdict,
     sources=["data/tou_audit_summary.json:rules.as_billed.buckets",
              "data/tou_audit_summary.json:rules.as_billed.buckets_failing",
              "data/tou_audit_summary.json:rules.as_billed.max_abs_residual_kwh",
              "data/tou_audit_summary.json:tolerance.basis (the whole-kWh rounding "
              "bound the sentence quotes; cross-checked against "
              "analysis/tou_audit.py:ROUNDING_PER_BUCKET)",
              "data/threeway_production_validation.csv (pairwise daily correlation)"])


def _analysis_window_dates():
    """(start, end) of the analysis year, off behavior_rebuild.json's own
    window -- the same window every other annual figure in this file uses."""
    w = _json("behavior_rebuild.json")["window"]
    return (dt.date.fromisoformat(w["start"].split(" ")[0]),
            dt.date.fromisoformat(w["end"].split(" ")[0]))


# The weighted hour-of-day profiles rebuild the year's exports to well inside
# this band today (0.001%). The bound is a publication-rounding allowance, not
# a judgment about how much drift is acceptable: report_data.json prints the
# profiles to 3 decimals and its totals to whole kWh, which alone can move the
# reconstruction by ~0.05%. 1% leaves room for that and nothing else -- a
# profile that no longer describes this window misses by far more.
_EXPORT_REBUILD_TOLERANCE = 0.01


def _midday_export_share(ctx, token="S2_VERDICT"):
    """Share of the year's exported kWh that leaves inside the tariff's own
    daytime super-off-peak run -- "midday", defined by rates.period()'s
    weekday schedule (_cheap_run()) rather than by a window picked here.

    report_data.json carries two hour-of-day export profiles, one per tariff
    season, each a mean day for its own season. Weighting them by the real
    number of summer and winter days in the analysis window (season
    membership from rates.SUMMER_MONTHS) turns them back into the year's
    exported kWh by hour, which is what a claim about WHEN exports happen
    needs; the annual totals alone say nothing about timing.

    The reconstruction is checked against report_data.json's own export total
    before any share is taken. If the weighted profiles no longer rebuild the
    artifact's own annual exports, they are not describing this window and
    nothing derived from them may be published (CLAUDE.md section 0).

    `token` names the caller in every refusal: section 2's verdict and the
    expansion verdict (issue #183) both read this share, and a refusal that
    named the wrong token would send the reader to a sentence that was not
    the one that failed."""
    days = _season_day_counts()
    profiles = _hourly_export_profiles()
    lo, hi, _lab = _cheap_run()
    # The profiles are hour-of-day buckets, so a window that starts or ends
    # mid-hour cannot be summed out of them -- slicing at int(lo):int(hi)
    # would silently drop or add a whole hour of exports and publish the
    # result as this tariff's midday share. Fail closed instead.
    if lo != int(lo) or hi != int(hi):
        raise SystemExit(
            f"report_tokens: {token} cannot time exports against a {lo}-{hi}h daytime "
            "super-off-peak run -- data/report_data.json's export profiles are hourly "
            "buckets and cannot resolve a window boundary inside an hour")
    total = midday = 0.0
    for seas, n in days.items():
        exp = profiles[seas]
        total += sum(exp) * n
        midday += sum(exp[int(lo):int(hi)]) * n
    _assert_profiles_rebuild_the_year(token, "when exports happen", total)
    return midday / total


# ---------------------------------------------------------------------------
# THE ONE READER BEHIND EVERY CLAIM THIS MODULE MAKES ABOUT EXPORT HOURS.
# Four tokens ask report_data.json's hour-of-day export profiles a question --
# S2_VERDICT and EXPANSION_VERDICT_SHORT ask WHEN the exports leave (through
# _midday_export_share), EXPORT_VALUE_SURPLUS_BOUND and
# EXPORT_VALUE_NETTING_BOUND ask WHAT THEY ARE WORTH under each of the two NEM
# 2.0 settlement treatments -- and every answer is only this window's if the
# profiles still rebuild the artifact's own annual export total. Split out
# rather than copied so they cannot end up validating the same artifact to
# different standards, or reading a differently-shaped one without noticing.
# ---------------------------------------------------------------------------
def _hourly_export_profiles():
    """report_data.json's two hour-of-day export profiles, shape-checked.

    Returned as committed: {"S": [24 floats], "W": [24 floats]}, each a MEAN
    DAY for its own tariff season. Callers scale them by their own day counts,
    because the two questions need different splits of the window -- the midday
    SHARE needs only the season (its window is super-off-peak on every day
    type), the export VALUE needs the day type too."""
    rd = _json("report_data.json")
    out = {}
    for seas in ("S", "W"):
        exp = rd[f"hourly_{seas}"]["exp"]
        if len(exp) != 24:
            raise SystemExit(f"report_tokens: data/report_data.json hourly_{seas}.exp has "
                             f"{len(exp)} hours, not 24 -- it is not an hour-of-day profile")
        out[seas] = exp
    return out


def _season_day_counts():
    """Days of the analysis window per tariff season."""
    start, end = _analysis_window_dates()
    days = {"S": 0, "W": 0}
    d = start
    while d <= end:
        days["S" if d.month in R.SUMMER_MONTHS else "W"] += 1
        d += dt.timedelta(days=1)
    return days


def _assert_profiles_rebuild_the_year(token, subject, total):
    """Refuse to publish anything off the profiles unless they still describe
    this window.

    RELATIONSHIP, `total` against data/report_data.json:totals.exp: SAME
    QUANTITY, INDEPENDENTLY COMPUTED. Both are the analysis window's exported
    kWh -- one summed by analysis/build_report_data.py straight off the meter
    intervals into totals.exp, the other rebuilt here by weighting that same
    generator's per-season MEAN-DAY profiles by the window's real day counts.
    Neither is derived from the other, so they are entitled to agree, and a
    disagreement past the rounding allowance means the profiles are describing
    a different year than the totals are. Evidence: they rebuild to 0.001% on
    the committed artifact (see _EXPORT_REBUILD_TOLERANCE above for why the
    allowance is publication rounding and nothing more)."""
    published = _json("report_data.json")["totals"]["exp"]
    if total <= 0:
        raise SystemExit("report_tokens: data/report_data.json's hour-of-day export "
                         "profiles carry no exported kWh; there is no timing to report")
    # Checked BEFORE it becomes a divisor. resolve_token catches KeyError,
    # IndexError, TypeError and ValueError, so a ZeroDivisionError here would
    # escape the named-SystemExit contract this module documents and surface
    # as a raw traceback -- and a household that exported nothing all year is
    # an ordinary reason for totals.exp to be zero.
    if published <= 0:
        raise SystemExit(
            f"report_tokens: {token} cannot say {subject} -- "
            f"data/report_data.json:totals.exp is {published:,.0f} kWh, so this window "
            "has no exports to describe")
    if abs(total - published) / published > _EXPORT_REBUILD_TOLERANCE:
        raise SystemExit(
            f"report_tokens: {token} refuses to say {subject} -- "
            f"data/report_data.json's season-weighted hour-of-day profiles rebuild "
            f"{total:,.0f} kWh of exports against its own totals.exp of {published:,.0f} "
            f"kWh, past the {_EXPORT_REBUILD_TOLERANCE:.0%} rebuild bound, so the profiles "
            f"do not describe this window")


# ---------------------------------------------------------------------------
# WHAT AN EXPORTED kWh IS WORTH IS A RANGE, AND THE TWO ENDS ARE TWO TOKENS.
#
# THE QUANTITY. One figure for the whole window: the price the year's exported
# kWh fetched, averaged over the hours the array actually exports in. It is not
# any single cell of the price map -- most of this profile's exports leave in
# the daytime super-off-peak run, but the rest leave in off-peak and on-peak
# hours priced several times higher, so quoting the super-off-peak cell prices
# that remainder at the wrong end of the map. The split itself is not typed
# here: section 8 publishes it, and case_s8_export_period_split_matches_the_
# profiles in test_report_consistency.py recomputes it from the same profiles,
# so there is one copy of those figures rather than two to keep in step.
#
# WHY IT IS A RANGE AND NOT A NUMBER. rates.bill_nem_monthly(), the engine
# behind every other published figure in this report, settles NEM 2.0 by
# MONTHLY PER-PERIOD NETTING. Inside one month and one TOU period an exported
# kWh first cancels an imported one, and only what is left over after the whole
# period has been netted is paid the export credit. The two treatments price
# the same kWh differently, and each is a real end of the answer:
#
#   SURPLUS  rates.credit()  = UDC + CEA         -- a kWh that nets nothing and
#                                                   is settled as surplus
#   NETTING  rates.energy()  = UDC + CEA + PCIA  -- a kWh that cancels an import
#                                                   in its own month and period
#
# THE NETTING END IS energy(), NOT allin(), because these bounds describe
# MONTHLY ENERGY settlement only. For changes that do not cross zero, the
# monthly TOU bucket's net sign determines energy() versus credit(); the
# physical interval's net sign independently determines the NBC effect.
# Varying credited exports with physical flows fixed changes only energy
# settlement. Increasing physical exports also reduces NBC while that interval
# remains net-importing, regardless of its monthly bucket's sign. The test's
# one-row probes align those two signs; they do not establish a general link.
# See case_the_two_export_bounds_are_the_two_settlement_treatments.
#
# WHICH END DOMINATES, and why neither may be published alone. Imports exceed
# exports in all six season/period cells of data/report_data.json:period_split,
# so most of this window's exports net rather than reaching surplus and the
# truth sits nearer the netting end. "Nearer" is as far as the committed
# artifacts go: period_split is an ANNUAL total and the netting is MONTHLY, so
# nothing here resolves how any individual month settled. A bound does not
# claim to be the value, and both bounds are published so that no reader takes
# one for it.
#
# NEITHER END IS WHAT ONE MORE kW OF PANELS WOULD EARN, and section 8 must not
# be written as though it were. Exports are the RESIDUAL left after household
# load, not the shape of added production: some of an added panel's output
# would displace an import at that hour's own import rate instead of leaving
# the meter at all. Answering that needs a counterfactual re-billing of the
# year at a larger array (issue #190), which nothing committed here runs.
#
# NEITHER IS AN IMPORT RATE, and neither is an average of an import rate and an
# export price: that would be a different question (self-consumption), and
# section 8 states the import side separately as SUPER_OFF_PEAK_RATE.
# ---------------------------------------------------------------------------
def _export_value_bound(token, subject, rate, rate_name):
    """The year's monthly energy export value through `rate`, in $/kWh.

    `rate_name` is the rates.py function's own name, carried in rather than
    read off `rate.__name__`: the rate map entries are lambdas, so the
    attribute says "<lambda>" and a refusal message would name nothing.

    HOW IT IS WEIGHTED. report_data.json's per-season mean-day export profiles,
    scaled to the window's real day counts (the same reader and the same
    rebuild gate as _midday_export_share), then priced at the period
    rates.period() assigns each hour. The day counts are split by DAY TYPE as
    well as by season, and the day type comes from rates.off_peak_day() -- the
    holiday-aware rule rates.py insists every caller use. A bare weekday
    schedule applied to all 365 days would price the window's weekend and
    holiday mornings, 111 days of it here, on a schedule the tariff does not
    bill them under.

    WHAT THE DAY-TYPE RULE IS WORTH, so nobody re-derives it as a rounding
    argument: pricing all 365 days on the weekday schedule adds 0.75 cents at
    either end (23.64 against 22.89 surplus, 26.47 against 25.72 netting) --
    two decimals because at one the same delta prints as 0.7 on one end and
    0.8 on the other, and a reader checking the subtraction is owed digits
    that agree with the claim above them. That is
    not precision, it is the 6-10am band, which the tariff bills off-peak on a
    weekday and super-off-peak on a weekend and holiday. Getting it wrong
    misprices 111 of this window's days, not a rounding digit's worth of any of
    them.

    THE ONE ASSUMPTION, stated because it is not artifact-backed and because
    both published bounds carry it: the profiles are a mean day per SEASON, not
    per season and day type, so the day-type split assumes a weekend's export
    SHAPE matches a weekday's. The season-wide mean has already discarded the
    day type; applying it to weekday and off-peak-day counts is a modelled
    assumption rather than a reconstruction of what those days did. Solar
    production does not know what day it is; household load does, so weekend
    exports are somewhat differently shaped. No committed artifact in this repo
    splits the export profile finely enough to remove the assumption, and the
    report says so where it publishes the figures."""
    start, end = _analysis_window_dates()
    profiles = _hourly_export_profiles()
    days = {}
    d = start
    while d <= end:
        key = ("S" if d.month in R.SUMMER_MONTHS else "W", R.off_peak_day(d))
        days[key] = days.get(key, 0) + 1
        d += dt.timedelta(days=1)
    total = value = 0.0
    for (seas, is_off_peak_day), n in days.items():
        for hour, kwh in enumerate(profiles[seas]):
            total += kwh * n
            value += kwh * n * rate(seas, R.period(hour, is_off_peak_day))
    _assert_profiles_rebuild_the_year(token, subject, total)
    exported, paid = _quantities(
        token, subject,
        **{"the kWh data/report_data.json's export profiles rebuild": total,
           f"what analysis/rates.py:{rate_name}() pays for them": value})
    return paid / exported


_EXPORT_BOUND_SOURCES = [
    "data/report_data.json:hourly_S.exp / hourly_W.exp (the hour-of-day "
    "export profiles the weighting runs over)",
    "data/report_data.json:totals.exp (the annual export total the "
    "reconstruction is gated against)",
    "data/behavior_rebuild.json:window (the days the profiles are scaled by)",
    "analysis/rates.py:period() and off_peak_day() (which price each hour "
    "of each day type earns)",
    "analysis/rates.py:SUMMER_MONTHS (which season each day belongs to)",
]

_tok("EXPORT_VALUE_SURPLUS_BOUND", kind="derived", fmt="cents1",
     get=lambda ctx: _export_value_bound(
         "EXPORT_VALUE_SURPLUS_BOUND",
         "the surplus end of monthly energy export value", R.credit, "credit"),
     sources=["analysis/rates.py:credit() (UDC+CEA, what NEM 2.0 pays a surplus "
              "export -- the LOW end, every exported kWh settled as surplus)"]
             + _EXPORT_BOUND_SOURCES)

_tok("EXPORT_VALUE_NETTING_BOUND", kind="derived", fmt="cents1",
     get=lambda ctx: _export_value_bound(
         "EXPORT_VALUE_NETTING_BOUND",
         "the netting end of monthly energy export value", R.energy, "energy"),
     sources=["analysis/rates.py:energy() (UDC+CEA+PCIA, the netted energy rate an "
              "export cancels inside its own month and period -- the HIGH end, "
              "every exported kWh netted against an import; NOT allin(), because "
              "rates.bill_nem_monthly() prices NBC on positive physical interval net; "
              "monthly credited exports do not automatically avoid that separate charge)"]
             + _EXPORT_BOUND_SOURCES)


def _overnight_ev_night_counts(ctx):
    """(nights with EV charging, nights without, nights observed) inside the
    tariff's overnight super-off-peak run.

    quiet_night_floor.json censuses every night of the analysis window for
    EV-session kWh in a handful of named windows, classifying each night with
    behavior_rebuild.detect_sessions() -- the same detector behind every other
    EV figure in this report. The window is looked up by the tariff's own
    overnight super-off-peak bounds, so a tariff whose overnight window the
    census never counted fails closed instead of borrowing a neighbouring
    window's answer.

    behavior_rebuild.json's own ev_kwh_sop_already cannot answer this: its
    super-off-peak bucket pools the overnight run WITH the midday one, so a
    household that charges at noon and one that charges at 3am are
    indistinguishable inside it."""
    lo, hi, _lab = _overnight_cheap_run()
    census = (_json("quiet_night_floor.json")["night_floor"]
              ["issue_114_investigation"]["ev_absence_by_window"])
    # The census is keyed by whole clock hours. int() would truncate a tariff
    # whose overnight run ends at 06:30 down to the "0-6h" key and hand back a
    # count of a window nobody measured for it -- borrowing a neighbouring
    # window's answer, which is precisely what this lookup's fail-closed
    # promise is against. A fractional bound has no key, so say so.
    if lo != int(lo) or hi != int(hi):
        raise SystemExit(
            f"report_tokens: S2_VERDICT cannot say when the EV charges -- the tariff's "
            f"overnight super-off-peak window runs {lo}-{hi}h, and "
            f"data/quiet_night_floor.json's ev_absence_by_window is keyed by whole "
            f"clock hours ({sorted(census)}), so none of its counts covers this window")
    label = f"{int(lo)}-{int(hi)}h"
    if label not in census:
        raise SystemExit(
            f"report_tokens: S2_VERDICT cannot say when the EV charges -- the tariff's "
            f"overnight super-off-peak window is {label}, which data/quiet_night_floor.json's "
            f"ev_absence_by_window never counted (it has {sorted(census)})")
    entry = census[label]
    absent, observed = entry["n"], entry["n_eligible_nights"]
    return observed - absent, absent, observed


def _s2_verdict(ctx):
    # BOTH interpolated figures go through the gate, not just the household
    # one. This sentence prints the production total AND divides it by the
    # nameplate for the specific yield, so a non-finite production published
    # "produced nan kWh at nan kWh/kW" -- while ANNUAL_PRODUCTION_KWH, the
    # LEAF token over the very same cell of the very same CSV, failed closed
    # on it (issue #131 review round 6, finding 2). Which side of the report a
    # figure arrives from is not a reason to check it or skip it: a formula
    # that interpolates a number states it here first, wherever it came from.
    production, kw_dc = _figures(
        "S2_VERDICT", "how big the array is and what it produced",
        **{"data/enphase_daily_production.csv's annual production":
           _annual_production_kwh(ctx),
           "solar.kw_dc": hh1("solar.kw_dc")})
    # The specific yield below divides by this. Same exposure as totals.exp in
    # _midday_export_share: ZeroDivisionError is not in resolve_token's caught
    # set, so a household.yaml with no array size (or a zero one) would crash
    # out of the named-SystemExit contract with a raw traceback.
    if kw_dc <= 0:
        raise SystemExit(
            f"report_tokens: S2_VERDICT cannot quote a specific yield -- "
            f"private/household.yaml:solar.kw_dc is {kw_dc}, so there is no array "
            "size to divide the year's production by")
    _start, end = _analysis_window_dates()
    pto = _as_date(hh1("household.pto_date"))
    age = end.year - pto.year - ((end.month, end.day) < (pto.month, pto.day))
    # "is healthy" was a judgment no artifact in this repo makes. Nothing
    # committed here carries a specific-yield expectation or a degradation
    # trend for this array, so the word rendered identically whatever the
    # meter said -- a claim with no computation behind it, which is what
    # CLAUDE.md section 0 forbids. Guarding it would mean inventing a
    # kWh/kW floor, and unlike S1's correlation bound there is no committed
    # gate to anchor one to. So the judgment is dropped rather than
    # threshold-guarded: the yield and the production total are measured and
    # stand on their own.
    #
    # The closing clause is this section's real conclusion, and both halves of
    # it are claims about TIMING. Annual production and export TOTALS -- all
    # this sentence used to read -- cannot support either half: the same
    # totals arise whether the array exports at noon or at dusk, and whether
    # the car charges at 3am or at 3pm. So each half now comes off an
    # hour-resolved artifact, and the one that stays qualitative is gated on
    # its own count rather than asserted.
    midday_share = _midday_export_share(ctx)
    # "charges overnight" is a habitual claim, so the census has to show the
    # habit: the EV must charge inside the overnight window on more nights
    # than it skips. Majority is the whole content of the word, not a cutoff
    # chosen to clear today's data -- on a house that charges during the day
    # the two counts swap and the clause says so instead.
    #
    # THREE states, because "does not usually charge overnight" is a claim
    # about an observed habit just as much as its opposite is. A bare
    # `charging > absent` sent a census entry of 0 charging / 0 absent across
    # 0 eligible nights straight into that second sentence, publishing a habit
    # claim with NO OBSERVATION BEHIND IT (issue #131 review round 2, finding
    # 3). Nights counted is what separates the two renderable states from the
    # unmeasured one; a census reporting more absences than nights it watched
    # is incoherent about the same quantity and goes the same way.
    #
    # RELATIONSHIP, charging against absent: ONE DERIVED FROM THE OTHER --
    # _overnight_ev_night_counts returns `observed - absent` as the charging
    # count off ONE census entry, so `charging < 0` IS the "more absences than
    # nights watched" incoherence and no separate cross-check is owed.
    # Finiteness is owed, though, and was missing: Python's json parser accepts
    # a bare NaN, and a nan census satisfies none of `observed <= 0`,
    # `absent < 0`, `charging < 0` or `charging > absent`, so it fell straight
    # through this three-state gate into the confident "does not usually charge
    # overnight" branch -- a habit claim selected by a non-number (issue #131
    # review round 4, finding 5). Every three-state gate in this module tests
    # finiteness FIRST for exactly this reason.
    #
    # A FOURTH PATH, AHEAD OF THE THREE (issue #147). All three renderable
    # states above assert an EV: the SUPPORTED one says it charges overnight,
    # and the state written for the opposite reading says it "does not usually
    # charge overnight" -- still a claim about a car. On a household whose
    # intake says household.has_ev is false the census cannot select anything
    # else: behavior_rebuild.detect_sessions() returns no sessions there, so
    # quiet_night_floor.py counts EVERY night EV-free, absent == observed, and
    # the clause lands in the confident second sentence. The three-state gate
    # is not wrong -- it is being asked a question this household does not
    # have, so the question is dropped rather than answered, and section 2's
    # remaining claim (where the exports leave) is measured for every house.
    det, _reason = _ev_detection()
    if det is None:
        ev_clause = ""
    else:
        lo, hi, _lab = _overnight_cheap_run()
        charging, absent, observed = _overnight_ev_night_counts(ctx)
        if not _finite(charging, absent, observed):
            ev_state = NOT_DETERMINED
        elif observed <= 0 or absent < 0 or charging < 0:
            ev_state = NOT_DETERMINED
        elif charging > absent:
            ev_state = SUPPORTED
        else:
            ev_state = SUPPORTED_OPPOSITE
        charges_overnight = _claim(
            "S2_VERDICT", "whether the EV usually charges overnight", ev_state,
            f"data/quiet_night_floor.json's ev_absence_by_window counted {charging} "
            f"charging and {absent} absent night(s) across {observed} eligible night(s) "
            f"in the tariff's {int(lo)}-{int(hi)}h overnight super-off-peak window")
        ev_clause = (" while the EV charges overnight" if charges_overnight
                     else " while the EV does not usually charge overnight")
    return (f"At age {age}, the {kw_dc:,.2f} kW array produced "
            f"{production:,.0f} kWh at {production / kw_dc:,.0f} kWh/kW. "
            f"{round(midday_share * 100)}% of its exports leave in the "
            f"{_cheap_window()} window{ev_clause}.")


_tok("S2_VERDICT", phrase=True, kind="derived", get=_s2_verdict,
     sources=["data/enphase_daily_production.csv (Total footer row)",
              "data/report_data.json:hourly_S.exp / hourly_W.exp",
              "data/report_data.json:totals.exp (rebuild check)",
              "data/quiet_night_floor.json:night_floor.issue_114_investigation."
              "ev_absence_by_window (EV household only)",
              "data/behavior_rebuild.json:detection (the not-applicable stub that "
              "drops the overnight-charging clause)",
              "data/behavior_rebuild.json:window.start/end",
              "analysis/rates.py:SUMMER_MONTHS", "analysis/rates.py:period() (sampled)",
              "private/household.yaml:solar.kw_dc", "private/household.yaml:household.pto_date"])


def _s2_export_timing_note(ctx):
    """§2's closing .small paragraph (issue #180): the export share, the
    midday export share, and the overnight-charging night count it states in
    prose are the SAME THREE FIGURES S2_VERDICT already renders, called here
    rather than retyped so the paragraph cannot drift from the verdict line
    the way #143's hand-written copy did -- that copy passed a referent-error
    rewrite ("During peak solar production, 60% ...") the blocklist guard in
    test_report_consistency.py could not see, because the guard can only
    screen wording it has been told to look for.

    TWO DIFFERENT EDITS, TWO DIFFERENT GUARANTEES. A hand edit to
    index.html's PAGE TEXT alone -- any wording, listed or not -- fails
    test_report_consistency.case_s2_key_architectural_fact_is_token_rendered,
    the exact-value pin, because the page would then disagree with this
    function's own output. That pin proves nothing about an edit made HERE,
    to the formula itself, with index.html regenerated to match: both sides
    move together, so the pin still passes. That path is guarded only at
    the blocklist's strength, by
    case_s2_export_timing_note_formula_is_blocklist_guarded, which calls
    resolve_token fresh (never index.html) and runs it through the same
    _assert_the_two_shares_stay_apart the page text is held to -- so a
    LISTED time-of-day phrase written into this f-string is caught here
    even if index.html is regenerated to agree with it, but an unlisted
    paraphrase (this docstring's own opening example) is not: that is
    _assert_the_two_shares_stay_apart's own stated limit, issue #180
    documents it, and this function's formula is not exempt from it.

    RELATIONSHIP, this paragraph against S2_VERDICT: not just "same
    quantity, independently checked" -- literally the same function calls,
    so the two cannot even round differently. EXPORTED_SHARE's own helper
    supplies the first figure rather than a second read of report_data.json,
    for the same reason.

    The overnight window's start is named "midnight" here, not the
    12am/6am clock-range wording _cheap_window() prints for the daytime
    window -- that is this paragraph's own wording, reproduced exactly, not
    a fact _overnight_cheap_run() states. A tariff whose overnight
    super-off-peak run does not start at hour 0 has no "midnight" to print;
    fail closed rather than mislabel a different start hour.

    NO-EV HOUSEHOLDS get every non-EV sentence: like S2_VERDICT's own
    overnight-charging clause, only the clause that names the EV drops
    (issue #147's shape -- a household whose intake says it has no EV must
    still get a full report, and case_every_token_in_the_report_resolves_
    on_a_complete_no_ev_artifact_set in test_report_tokens.py holds every
    non-gap token, this one included, to that). The export-share and
    midday-timing sentences are measured for every house and stand on
    their own without it."""
    export_pct = _exported_share(ctx)
    midday_pct = round(_midday_export_share(ctx, "S2_EXPORT_TIMING_NOTE") * 100)
    det, _reason = _ev_detection()
    if det is None:
        ev_clause = ""
    else:
        lo, hi, _lab = _overnight_cheap_run()
        if lo != 0:
            raise SystemExit(
                f"report_tokens: S2_EXPORT_TIMING_NOTE cannot call the overnight "
                f"super-off-peak window's start 'midnight' -- it runs from {lo}h, "
                "not hour 0, on this tariff")
        charging, absent, observed = _overnight_ev_night_counts(ctx)
        if (not _finite(charging, absent, observed)
                or observed <= 0 or absent < 0 or charging < 0):
            raise SystemExit(
                f"report_tokens: S2_EXPORT_TIMING_NOTE cannot say when the EV "
                f"charges -- data/quiet_night_floor.json's ev_absence_by_window "
                f"counted {charging} charging and {absent} absent night(s) across "
                f"{observed} eligible night(s), which is not a real census")
        overnight_end = _hour_label(hi)
        ev_clause = (f", while the EV charged between midnight and {overnight_end} "
                     f"on {charging} of the year's {observed} nights")
    return (
        f"The array exports {export_pct}% of its production. Of those exported kWh, "
        f"{midday_pct}% leave in the {_cheap_window()} window{ev_clause}. "
        "This timing helps explain the plan, behavior, battery, and §8 expansion "
        "results.")


_tok("S2_EXPORT_TIMING_NOTE", phrase=True, kind="derived", get=_s2_export_timing_note,
     sources=["data/report_data.json:totals", "data/enphase_daily_production.csv "
              "(Total footer row)", "data/report_data.json:hourly_S.exp / hourly_W.exp",
              "data/report_data.json:totals.exp (rebuild check)",
              "data/quiet_night_floor.json:night_floor.issue_114_investigation."
              "ev_absence_by_window", "data/behavior_rebuild.json:detection (the "
              "not-applicable stub that refuses this paragraph)",
              "analysis/rates.py:period() (sampled)"])


def _s3_verdict(ctx):
    # Computed, never asserted, and INVERTED rather than refused: a household
    # whose plan no longer wins is the one this section is written for, and
    # "you are on the wrong tariff, here is the one that wins and by how
    # much" is the most useful sentence section 3 can carry. The ranking
    # itself lives in _plan_ranking, shared with S0_VERDICT, which reports the
    # same three outcomes in the report's headline.
    standing, plan, plan_total, cheapest, winners = _plan_standing(ctx, "S3_VERDICT")
    # EVERY plan TOTAL in this sentence formats through _usd0_signed, in all
    # three branches. These are annual bills net of exports off
    # data/plan_results.csv -- the same field BEST_PLAN_ANNUAL_CCA is declared
    # signed for -- so a household whose modeled bill goes negative got a
    # REFUSAL instead of section 3 once _usd0 started rejecting a negative
    # amount (issue #131 review round 6, finding 5). Identical output at every
    # non-negative total, so nothing published changes.
    #
    # The DIFFERENCE on the last line keeps plain _usd0, and that is the
    # distinction the sweep is drawing rather than an oversight: this branch
    # is reached only when `plan` is not among the cheapest, so plan_total is
    # strictly above cheapest and the gap is positive by construction. A
    # negative one would mean the ranking above contradicted itself, and
    # _usd0's refusal is the right answer to that.
    if standing == "win":
        claim = (f"{plan} is still the cheapest plan for this house at a modeled "
                 f"{_usd0_signed(cheapest)}/yr, and every alternative priced costs more.")
    elif standing == "tie":
        others = [p for p in winners if p != plan]
        claim = (f"{plan} ties {_join_plan_names(others)} as the cheapest plan for this "
                 f"house at a modeled {_usd0_signed(cheapest)}/yr, and nothing priced "
                 "costs less.")
    else:
        verb = "prices" if len(winners) == 1 else "each price"
        claim = (f"{plan} is not the cheapest plan for this house at a modeled "
                 f"{_usd0_signed(plan_total)}/yr, because {_join_plan_names(winners)} "
                 f"{verb} {_usd0(plan_total - cheapest)}/yr lower.")
    return VERDICT_STEM + claim


_tok("S3_VERDICT", phrase=True, kind="derived", get=_s3_verdict,
     sources=["data/plan_results.csv (the household provider's total column)",
              "private/household.yaml:household.plan", "private/household.yaml:household.cca"])


def _s5_verdict(ctx):
    rd = _json("report_data.json")
    pc = rd["periods_chart"]
    on = pc["order"].index("on")
    kwh_share = pc["import_share"][on]
    cost_share = rd["onpeak"]["share_of_energy_cost"]
    # The "but ... so timing sets this bill" conclusion rests on a comparison
    # the sentence never states: it holds only while the on-peak window takes
    # a LARGER share of cost than of kWh. Check it rather than assume it --
    # and check it ON THE ROUNDED FIGURES THE SENTENCE PRINTS. Guarding the
    # unrounded shares passes at kwh 0.1720 / cost 0.1740, where the published
    # words read "takes 17% of imported kWh but 17% of the import energy cost,
    # so timing sets this bill" and the reader can see the two printed figures
    # contradict the conclusion drawn from them. The reader gets whole
    # percents, so whole percents are what has to diverge.
    #
    # And it INVERTS rather than refusing. A house whose on-peak window costs
    # no more than its share of kWh is a house where timing does not drive the
    # bill -- an ordinary result, and the one its section 5 needs to be told.
    #
    # Finiteness FIRST, before the rounding: round(float('inf')) does not
    # return an infinity, it raises OverflowError, and OverflowError was not in
    # resolve_token's caught tuple -- so a non-finite share in either artifact
    # crashed the generator with a bare traceback instead of a named refusal,
    # in the one non-finite sweep of round four that skipped this comparison
    # because its branches read as a rounding, not a division (issue #131
    # review round 5, finding 6). The tuple has ArithmeticError in it now too,
    # but that is a floor: this says WHICH share was not a number.
    _require_finite("S5_VERDICT",
                    "whether the on-peak window costs more than its share of kWh",
                    onpeak_import_share=kwh_share, onpeak_share_of_energy_cost=cost_share)
    kwh_pct, cost_pct = round(kwh_share * 100), round(cost_share * 100)
    if cost_pct > kwh_pct:
        claim = (f"{kwh_pct}% of imported kWh and {cost_pct}% of import energy cost, "
                 "so moving flexible loads can reduce costs.")
    elif cost_pct == kwh_pct:
        claim = (f"{kwh_pct}% of imported kWh and the same share of import energy "
                 "cost, so this comparison shows no extra cost concentration.")
    else:
        claim = (f"{kwh_pct}% of imported kWh and only {cost_pct}% of import energy "
                 "cost, so its cost share is lower than its energy share.")
    return f"{VERDICT_STEM}The {_peak_window()} on-peak window takes {claim}"


_tok("S5_VERDICT", phrase=True, kind="derived", get=_s5_verdict,
     sources=["data/report_data.json:periods_chart.import_share",
              "data/report_data.json:onpeak.share_of_energy_cost",
              "analysis/rates.py:period() (sampled)"])


def _s6_verdict(ctx):
    dp = _json("battery_dispatch_policies.json")
    # The published dispatch, whichever it is (issue #240): the comparison this
    # verdict makes is "the published policy against the evening-only one", not
    # "one named policy against another".
    pub = _published_policy()
    published, evening = dp["pw3"][pub]["save"], dp["pw3"]["evening"]["save"]
    expanded = dp["pw3x"][pub]["save"]
    _require_finite("S6_VERDICT", "which of the two upgrades is worth more",
                    published_save=published, evening_save=evening,
                    expanded_save=expanded)
    policy_gap = published - evening
    capacity_gap = expanded - published
    # The closing clause is a comparison, not a conclusion pasted in: on
    # another household's artifacts the second pack could well win. But a
    # bare > splits three cases into two and mislabels the other two.
    #   * At an exact tie neither side is worth more, and ">" quietly hands
    #     the win to the pack.
    #   * When the WINNING gap is itself <= 0, "worth more than" is
    #     comparatively true and reads as purchase guidance for an option
    #     that lowers the modeled saving -- the same reader-harm the S7
    #     guard exists to prevent. Both gaps non-positive is exactly that
    #     case (whichever is larger is still a loss or a wash), and the
    #     clause has to say so instead of ranking them.
    # Each branch is held to REPORT-REQUIREMENTS.md section 10's 35-word density cap on
    # the whole sentence, including the branches today's data never takes:
    # the lead spends 18, leaving 17 for the tail.
    if policy_gap <= 0 and capacity_gap <= 0:
        tail = "neither modeled dispatch changes nor a bigger pack adds any saving"
    elif policy_gap == capacity_gap:
        tail = "modeled dispatch changes and a bigger pack are worth the same"
    elif policy_gap > capacity_gap:
        tail = "modeled dispatch changes are worth more than a bigger pack"
    else:
        tail = "a bigger pack is worth more than the modeled dispatch changes"
    # _usd0_signed, not _usd0: both figures are modeled savings and either can
    # come back negative on another household's dispatch run, which _usd0
    # would print as "$-120/yr" (issue #131 review round 2, finding 5's
    # sweep). Identical output at every non-negative value.
    return ("Compare hardware after the free schedule change. "
            f"Before that change, one hypothetical {_battery_model_short()} models "
            f"{_usd0_signed(published)}/yr with the published policy versus "
            f"{_usd0_signed(evening)} with evening-only dispatch. "
            f"{tail[0].upper() + tail[1:]}. Check controller support.")


_tok("S6_VERDICT", phrase=True, kind="derived", get=_s6_verdict,
     sources=["data/battery_dispatch_policies.json:pw3.<published_policy>.save",
              "data/battery_dispatch_policies.json:pw3.evening.save",
              "data/battery_dispatch_policies.json:pw3x.<published_policy>.save"])


def _s7_verdict(ctx):
    pk = _json("package_results.json")["packages"]
    low, mid, high = pk["LOW"], pk["MID"], pk["HIGH"]
    # "is worth a modeled $X/yr" has no honest rendering at X <= 0, so the
    # clause reads the other way there; shared with sections 0 and 15, which
    # make the same claim about the same move, and three-state, so a modeled
    # LOSS reads as a loss rather than as a neutral non-event. Both inverted
    # clauses are SHORTER than the published one, so neither can push this
    # sentence -- already at section 10's 35-word cap -- over it.
    _saved, low_savings, free_fix_saves, (fix_name, move_noun, _ev, _short) = \
        _free_fix_saving("S7_VERDICT")
    fix_clause = _free_fix_clause(
        low_savings, free_fix_saves, move_noun,
        lambda: f"the free {fix_name} fix is worth a modeled "
                f"{_usd0(low_savings)}/yr")
    if low["cost"]:
        raise SystemExit(f"report_tokens: S7_VERDICT refuses to call the behavior package "
                          f"free -- data/package_results.json:packages.LOW.cost is "
                          f"{_usd0_signed(low['cost'])}")
    # Whether the battery repays is _battery_alone's ONE decision, on ONE
    # field, shared with section 0 -- not a second reading of the same
    # package. battery_alone_post_ev_fix_yr, not battery_alone_yr: the payback
    # quoted beside it is the POST-fix one, and pairing the pre-fix saving
    # with the post-fix payback would mix two runs of the integrated pipeline.
    # A battery that never repays is an ordinary household's answer rather
    # than a reason to withhold the section, so that state renders too.
    repays, mid_saving, mid_payback, _quotable = _battery_alone("S7_VERDICT")
    if repays:
        battery_clause = (f"a hypothetical {_battery_model_short()} models its own "
                          f"{_usd0(mid_saving)}/yr (~{mid_payback:.1f}-yr payback)")
    else:
        battery_clause = f"a hypothetical {_battery_model_short()} never repays its own cost"
    # _usd0_signed, not an inline f"${...}": this refusal fires PRECISELY when
    # the difference is non-positive, so the one branch that ever prints it is
    # the one that printed "$-500" -- the same minus-inside-the-sigil defect
    # the round-2 sweep took out of the verdict clauses, still standing in the
    # refusal beside them (issue #131 review round 4, finding 10).
    exp_cost = high["cost"] - mid["cost"]
    if exp_cost <= 0:
        raise SystemExit(
            f"report_tokens: S7_VERDICT refuses to call the HIGH package an expansion -- "
            f"data/package_results.json prices it {_usd0_signed(exp_cost)} against MID, "
            f"so there is no extra cost for the extra pack to pay back")
    marginal = high["marginal_vs_mid_yr"]
    _require_finite("S7_VERDICT", "whether the expansion pack repays its extra cost",
                    expansion_cost=exp_cost, expansion_marginal_saving=marginal)
    # Sign first, arithmetic second. At marginal <= 0 the second pack saves
    # nothing extra and no payback exists; dividing anyway returns a NEGATIVE
    # "payback" that sorts below mid_payback and publishes the opposite
    # purchase advice. Only two positive, finite paybacks are comparable.
    # The middle branch is a SLOWER payback, not an absent saving. At
    # marginal > 0 the expansion does save money (today $216/yr), so wording
    # it as "not savings" would state the opposite of
    # packages.HIGH.marginal_vs_mid_yr. It also has to stay readable as a
    # different claim from the marginal <= 0 branch: "saves too little to
    # match that payback" and "never repays" are not the same purchase
    # advice, and a reader deciding what to buy needs to know which one holds.
    # The clause is comparative because its CONDITION is comparative -- it
    # turns on the expansion's payback exceeding the first unit's, so it may
    # not assert more than that at the boundary where the two nearly tie.
    # The comparison also needs its own equality branch, for the reason the
    # section 6 tie and the section 10 zero-delta case both needed one: with
    # two branches, an expansion repaying at EXACTLY the first unit's rate
    # falls through to "faster than that", which is false. Three-way, so a tie
    # is a tie. `ratio` is compared, never re-divided, so the tie branch is
    # reachable on exactly the floats the > test rejected.
    # Each branch is also held to REPORT-REQUIREMENTS.md section 10's 35-word density cap
    # on the whole sentence, not just the one that renders today: 25 words of
    # lead leave 10 for the tail. "faster than the first unit" spent 11.
    #
    # The three comparative branches all measure against the first unit's
    # payback, so they are only available while there IS one. Where the first
    # unit never repays, "that" refers to nothing and the tail states the
    # expansion's own payback outright instead.
    if marginal <= 0:
        tail = "and the expansion pack never repays its extra cost"
    elif not repays:
        # Printed at one decimal, with the plural agreed to the printed
        # string: ":.0f" plus a hardcoded "years" published "in 1 years" for
        # anything from 0.5 to 1.5 yr and "in 0 years" for anything under
        # half a year (issue #131 review round 2, finding 7).
        years = exp_cost / marginal
        tail = (f"while the expansion pack repays its extra cost in {years:.1f} "
                f"{'year' if f'{years:.1f}' == '1.0' else 'years'}")
    # BOTH SIDES OF THE COMPARISON ON ONE BASIS. "that" refers to the payback
    # this very sentence printed six words earlier -- "(~6.5-yr payback)", the
    # artifact's own tenth-year figure -- and the tail used to compare an
    # EXACT quotient against it. Near the boundary the two are not the same
    # quantity: an expansion repaying in 6.54 yr beside a printed 6.5 read
    # "saves too little to match that" while both figures on the page said
    # 6.5, and the reverse mis-ordering is available at 6.46 (issue #131
    # review round 6, finding 7). Rounding both to the tenth of a year the
    # sentence publishes makes the comparison the one the reader can check,
    # and makes the tie branch reachable on the pairs that actually tie ON THE
    # PAGE rather than only on exactly-equal floats.
    elif (ratio := round(exp_cost / marginal, 1)) > (printed := round(mid_payback, 1)):
        tail = "and the expansion pack saves too little to match that"
    elif ratio == printed:
        tail = "and the expansion pack pays back at the same rate"
    else:
        tail = "and the expansion pack pays back faster than that"
    return (f"{fix_clause[0].upper() + fix_clause[1:]}. After that change, {battery_clause}. "
            f"{tail.removeprefix('and ').removeprefix('while ').capitalize()}. "
            "Compare named portable-storage systems by component cost and their own modeled saving.")


_tok("S7_VERDICT", phrase=True, kind="derived", get=_s7_verdict,
     sources=["data/package_results.json:packages.LOW.savings_yr",
              "data/package_results.json:packages.LOW.free_fix_scenario (which "
              "behavior_rebuild.json scenario the free fix is)",
              "data/behavior_rebuild.json:scenarios.<that scenario>.saved (sign guard)",
              "data/package_results.json:packages.LOW.cost",
              "data/package_results.json:packages.MID.battery_alone_post_ev_fix_yr",
              "data/package_results.json:packages.MID.battery_alone_payback_post_fix_yr",
              "data/package_results.json:packages.HIGH.marginal_vs_mid_yr",
              "data/package_results.json:packages.HIGH.cost"])


def _s10_verdict(ctx):
    a = _json("cca_bundled_counterfactual.json")["direction_a_cca_repriced_at_bundled"]
    utility = hh1("household.utility")
    # The provider's own name, taken off household.cca's head exactly the way
    # GENERATION_PROVIDER_SHORT takes its acronym off the same field.
    cca_name = re.split(r"\s+[—–-]\s+|\(", hh1("household.cca"))[0].strip()
    delta = a["delta_usd_per_year"]
    # `days` is in the same check because the sentence prints it as its own
    # evidence ("same-date bill rates, 335 days"), and a non-finite day count
    # published "nan days" as the window the comparison rests on.
    _require_finite("S10_VERDICT", "which generation arrangement cost this household more",
                    delta_usd_per_year=delta, days=a["days"])
    # This clause reports a DIRECTION, and at an exact tie there is no
    # direction to report. A two-way ternary has to send delta == 0 somewhere,
    # and "less than" is where it went: "$0/yr less than bundled generation"
    # reads as the CCA being cheaper while the two cost exactly the same.
    # Same shape as section 6's tie, and worded the same way -- the equality
    # case says the two cost the same and quotes no direction at all.
    if delta == 0:
        comparison = f"the same as bundled {utility} generation"
    else:
        direction = "more than" if delta > 0 else "less than"
        comparison = f"{_usd0(abs(delta))}/yr {direction} bundled {utility} generation"
    # The excluded net-export credit is CEA's side ALONE. The priced delta this
    # sentence quotes is CEA minus bundled, and for the excluded cells the
    # bundled credit is not determined: a bundled credit equal to CEA's leaves
    # a provider difference of zero there. So the sentence states the measured
    # credit and the unknown bundled one side by side, and never sizes the
    # credit against the priced delta -- no "larger", no ratio. The caveat
    # ("unsettled") rests on the artifact's own excluded_net_export_note, which
    # says the priced delta is not the full answer.
    #
    # Whether anything is excluded is its own three-state question, asked
    # first, and the COUNT of excluded cells answers it (issue #324). The
    # caveat rests on the existence of excluded cells, whose bundled credit is
    # not determined. Their CEA credits can sum to exactly $0 while the cells
    # exist, so a zero credit does not show that nothing is excluded; a credit
    # with no cell to carry it is a contradiction and is refused.
    #
    # TWO categories of cell are excluded, and both can hold a net-export
    # credit: the whole-cell net exports (excluded_net_export_cells) and the
    # mixed-sign cells (excluded_mixed_sign_cells), each of which holds an
    # export segment beside an import segment. "No net-export credit is
    # excluded" is true only when BOTH counts are zero. Each count must be a
    # non-negative integer: -1 is not "none", and a count that is not a count
    # settles nothing.
    unpriced = abs(a["excluded_net_export_cca_credit_usd"])
    priced = abs(a["delta_usd"])
    n_excluded = a["excluded_net_export_cells"]
    n_mixed = a["excluded_mixed_sign_cells"]
    counts_ok = all(isinstance(n, int) and not isinstance(n, bool) and n >= 0
                    for n in (n_excluded, n_mixed))
    if not _finite(unpriced, priced) or not counts_ok:
        excl_state = NOT_DETERMINED
    elif n_excluded > 0 or n_mixed > 0:
        excl_state = SUPPORTED
    else:
        excl_state = SUPPORTED_OPPOSITE
    if excl_state is not NOT_DETERMINED and n_excluded == 0:
        if unpriced != 0:
            raise SystemExit(
                "report_tokens: S10_VERDICT reads excluded_net_export_cells "
                f"{n_excluded!r} beside an excluded_net_export_cca_credit_usd of "
                f"{a['excluded_net_export_cca_credit_usd']!r} in "
                "data/cca_bundled_counterfactual.json: a credit needs a cell that carries it")
    has_unpriced = _claim(
        "S10_VERDICT", "whether any net-export credit is excluded from this comparison",
        excl_state,
        f"data/cca_bundled_counterfactual.json reports an "
        f"excluded_net_export_cca_credit_usd of "
        f"{a['excluded_net_export_cca_credit_usd']!r} on "
        f"{a['excluded_net_export_cells']!r} excluded net-export cells and "
        f"{a['excluded_mixed_sign_cells']!r} excluded mixed-sign cells (each count must be "
        f"a non-negative integer), against a priced delta_usd of {a['delta_usd']!r}")
    if has_unpriced and n_excluded == 0:
        # Only mixed-sign cells are excluded. Their CEA charge is one whole-cell
        # figure that no bill line splits by segment, so no export credit is
        # quoted for them; the sentence states the exclusion and its limit.
        noun = ("mixed-sign cell, which holds an export segment" if n_mixed == 1
                else "mixed-sign cells, which hold export segments")
        tail = (f" The comparison excludes {n_mixed:,} {noun}. The bundled credit for "
                f"{'that segment' if n_mixed == 1 else 'those segments'} is not "
                "determined, which leaves the whole-household answer unsettled.")
    elif has_unpriced:
        credit = a["excluded_net_export_cca_credit_usd"]
        if credit > 0:
            raise SystemExit(
                "report_tokens: S10_VERDICT calls the excluded net-export amount a CEA "
                f"credit, and data/cca_bundled_counterfactual.json reports {credit!r}, "
                "a net charge")
        cells, = _quantities("S10_VERDICT", "how many net-export cells are excluded",
                             excluded_net_export_cells=a["excluded_net_export_cells"])
        tail = (f" The CCA credited {_usd2(unpriced)} on {cells:,.0f} excluded net-export "
                "cells. The bundled credit for them is not determined, which leaves the "
                "whole-household answer unsettled.")
    else:
        tail = " No net-export credit is excluded from this comparison."
    return (f"On priced net-import energy, the CCA ({cca_name}) costs {comparison}. "
            f"This {a['confidence']} comparison uses same-date bill rates across {a['days']} days.{tail}")


_tok("S10_VERDICT", phrase=True, kind="derived", get=_s10_verdict,
     sources=["data/cca_bundled_counterfactual.json:direction_a_cca_repriced_at_bundled",
              "private/household.yaml:household.utility",
              "private/household.yaml:household.cca"])


def _s14_verdict(ctx):
    d = _rates_effective_date()
    # Deliberately NOT "every figure traces to a script and an artifact":
    # section 14 itself names figures that do not (unarchived workpapers),
    # so that phrasing would overclaim under CLAUDE.md section 0.
    # "absolute BILLS", not "absolute dollars", for the same reason: the
    # report also carries absolute dollars that no statement produced (the
    # ~$14,500 battery, the package prices). CLAUDE.md sections 0 and 1
    # anchor the BILL figures to the statements and use the model only for
    # deltas, which is what section 14's own package-math paragraph says
    # ("absolute bills anchored to the ... actual"); the verdict summarises
    # that methodology rather than widening it to every dollar on the page.
    return (f"{VERDICT_STEM}Actual statements set bill spending; savings compare model runs "
            f"at {d.month}/{d.day}/{d.year} rates, with evidence limits stated beside the findings.")


_tok("S14_VERDICT", phrase=True, kind="derived", get=_s14_verdict,
     sources=["analysis/rates.py module docstring ('effective M/D/YYYY')"])


def _overnight_cheap_window():
    lo, hi, _lab = _overnight_cheap_run()
    return _fmt_hour_range(lo, hi)


def _s15_verdict(ctx):
    # This sentence names no figure, which is exactly why it needs the check:
    # "captures the free savings" reads as instruction, and at a non-positive
    # saving it would send the reader after a loss. Same helper sections 0 and
    # 7 use, so the three cannot disagree about whether the move is worth
    # making -- and, like them, the clause inverts. A Monday list that opens
    # "there is nothing left to capture here" is a useful thing to be told;
    # withholding the whole appendix over it is not.
    # Three states here too, and this is the section where the distinction
    # earns its keep: a Monday list is an INSTRUCTION list, so wording a
    # modeled loss as "adds no modeled saving" leaves the reader with no
    # reason not to spend the afternoon on it anyway. The loss branch tells
    # them to leave the schedules alone and quotes what moving them costs.
    # AND IT NAMES THE MOVE, which is the one instruction on the page (issue
    # #147). "Reprogram the chargers" is not a softer version of the truth for
    # a household with no charger -- it is an instruction that cannot be
    # carried out, at the top of a list of things to do on Monday. The scenario
    # packages.LOW actually prices says what there is to move, so the lead says
    # that instead: the EV-only rungs keep the charger wording, and every other
    # rung moves the load _free_fix_move names. Each branch is composed only on
    # the state that renders it -- the loss wording interpolates a figure that
    # exists only when the move loses money (issue #131 review round 5, part B).
    _saved, low, free_fix_saves, (fix_name, move_noun, _ev, _short) = \
        _free_fix_saving("S15_VERDICT")
    chargers = fix_name == "EV-charging"
    window = _overnight_cheap_window()
    if free_fix_saves:
        lead = ((f"check EV charging first and use the {window} super-off-peak "
                 "window where feasible")
                if chargers else
                (f"check {move_noun} timing and use the {window} super-off-peak "
                 "window where feasible"))
    elif low == 0:
        lead = ((f"reprogramming the chargers into the {window} "
                 "super-off-peak window adds no modeled saving here")
                if chargers else
                (f"moving {move_noun} into the {window} super-off-peak window "
                 "adds no modeled saving here"))
    else:
        # "leave the load where it runs" rather than a second copy of
        # move_noun: the longest name the map returns would put this branch at
        # 36 words, over REPORT-REQUIREMENTS.md section 10's cap, and the cap governs every
        # branch rather than the one that renders today.
        lead = ((f"leave the charger schedules alone; moving them into the "
                 f"{window} super-off-peak window costs a modeled {_usd0(-low)}/yr here")
                if chargers else
                (f"leave the load where it runs; moving it into the {window} "
                 f"super-off-peak window costs a modeled {_usd0(-low)}/yr here"))
    return (f"{lead[0].upper() + lead[1:]}. Check electrical capacity and controller support for either storage route. "
            "Compare each purchase with its own additional saving and complete cost.")


_tok("S15_VERDICT", phrase=True, kind="derived", get=_s15_verdict,
     sources=["analysis/rates.py:period() (sampled)",
              "data/package_results.json:packages.LOW.free_fix_scenario (which "
              "behavior_rebuild.json scenario the free fix is, and so what the "
              "lead tells the reader to move)",
              "data/behavior_rebuild.json:scenarios.<that scenario>.saved (sign guard)",
              "data/package_results.json:packages.LOW.savings_yr (sign guard)"])


def _s15_step1_heading(ctx):
    """The Monday appendix's FIRST heading, whole.

    "1 · Reprogram charging (this week, $0)" was a template literal, and on a
    household with no charger it is an instruction that cannot be carried out
    -- at the top of a list of things to do on Monday, directly above an
    S15_VERDICT that issue #147 had already fixed to say "moving flexible
    house load into the ... window". The heading contradicted the verdict
    under it, and no value any token rendered could reach it, because the
    words were in the markup (adversarial review).

    So the heading names the move the same way the verdict below it does, off
    the scenario packages.LOW actually prices. It states no saving, so it
    does not branch on the sign: the verdict directly beneath it carries the
    three-state reading, and a heading that inverted separately would be a
    second place for the two to disagree. "$0" is the COST of the move, which
    is zero in every state -- that is what makes it the free fix."""
    _saved, _low, _saves, (fix_name, _noun, _ev, _short) = \
        _free_fix_saving("S15_STEP1_HEADING")
    # Keyed on _free_fix_move's OWN three names rather than re-reading the
    # scenario, so a fourth branch there cannot silently pick one of these
    # imperatives -- the lookup raises instead.
    imperatives = {
        "EV-charging": "Check EV charging",
        "EV-and-house-load": "Check EV charging and flexible house load",
        "load-shift": "Check flexible house load",
    }
    if fix_name not in imperatives:
        raise SystemExit(
            f"report_tokens: S15_STEP1_HEADING cannot tell the reader what to do on "
            f"Monday -- _free_fix_move named the free fix {fix_name!r}, which has no "
            f"imperative here (known: {', '.join(sorted(imperatives))}). A new fix name "
            "needs the instruction that goes with it, not one of the existing ones")
    return f"1 · {imperatives[fix_name]} ($0)"


_tok("S15_STEP1_HEADING", phrase=True, kind="derived", get=_s15_step1_heading,
     sources=["data/package_results.json:packages.LOW.free_fix_scenario (which "
              "behavior_rebuild.json scenario the free fix is, and so what the "
              "heading tells the reader to move)",
              "data/behavior_rebuild.json:detection (the not-applicable stub that "
              "renames the move)"])


# ---- data / rate / env source inventories -------------------------------
def _monitoring_fields():
    sources = _hh_value("monitoring[].source")
    measures = _hh_value("monitoring[].measures")
    resolutions = _hh_value("monitoring[].resolution")
    return list(zip(sources, measures, resolutions))


def _data_sources_summary(ctx):
    parts = [f"utility {hh1('household.utility')} Green Button 15-minute interval data"]
    for source, measures, resolution in _monitoring_fields():
        parts.append(f"{source} ({measures}, {resolution})")
    return "; ".join(parts)


_tok("DATA_SOURCES_SUMMARY", kind="derived", get=_data_sources_summary,
     sources=["private/household.yaml:household.utility, monitoring[]"])


def _data_sources_detail(ctx):
    parts = [f"{hh1('household.utility')} Green Button 15-minute interval export "
             "and plan-comparison tool capture"]
    for source, measures, resolution in _monitoring_fields():
        parts.append(f"{source} — {measures}, {resolution}")
    return "; ".join(parts) + "."


_tok("DATA_SOURCES_DETAIL", kind="derived", get=_data_sources_detail,
     sources=["private/household.yaml:household.utility, monitoring[]"])
_tok("RATE_SOURCES_DETAIL", phrase=True, kind="derived",
     get=lambda ctx: (
         f"{hh1('household.utility')} Total Rates Tables and {hh1('household.cca')} "
         f"Adopted Residential Rates, both effective {_rates_effective_date().isoformat()}; "
         f"PCIA ${R.PCIA}; NBC ${R.NBC}; BSC ${R.BSC}/day (analysis/rates.py)."),
     sources=["private/household.yaml:household.utility/cca", "analysis/rates.py"])


def _env_sources_detail(ctx):
    precip = _json("soiling_results.json")["meta"]["precip_source"]
    carbon = _json("carbon_fullyear_results.json")["source"]
    return f"{precip}; {carbon['name']} (fetched {carbon['fetched']})."


_tok("ENV_SOURCES_DETAIL", kind="derived", get=_env_sources_detail,
     sources=["data/soiling_results.json:meta.precip_source",
              "data/carbon_fullyear_results.json:source"])


# ---- provenance (REPORT-REQUIREMENTS.md section 11) ---------------------------
# FACTS ABOUT WHAT HAPPENED, NOT NAMES (issue #321). The provenance note is one
# neutral statement. It names no tool, vendor, product or model: the page does
# not credit software for the work. What it must still never do is claim a
# review that did not happen, and section 0 forbids that as squarely as an
# unsupported figure.
#
# So private/household.yaml's `provenance` block holds four true-or-false
# answers (public-ok: no personal data), and the sentence is built from them:
#
#   ai_assisted                    whether AI assistance produced the work
#   independent_review_performed   whether an independent review happened
#   adversarial_review_performed   whether an adversarial review happened
#   reworked_after_review          whether the analysis was re-worked to
#                                  incorporate review findings
#
# A review clause is written only when its answer is true, and a household
# with no review publishes "No independent or adversarial review of this
# report has been performed." All four are required. Anything that is not a
# YAML boolean is refused: the placeholder household.example.yaml ships, a
# quoted "true", a tool name left over from the earlier schema, null. A
# re-work claimed with no review to re-work after is a contradiction and is
# refused too.
#
# EACH ANSWER ESTABLISHES EXACTLY THE SCOPE ITS CLAUSE ASSERTS (issue #321,
# review 4 finding 13). The cheatsheet asks whether the analysis, the report
# AND the supporting documents were all produced with AI assistance, and
# whether a review of the data, the methods AND the conclusions happened. A
# household that can truthfully answer only a narrower scope has two optional
# answers, and gets a narrower sentence:
#
#   ai_assisted_in_part        AI assistance produced some of the three, not
#                              all: "parts of the analysis, report, and
#                              supporting documents were produced with ..."
#   review_covered_part_only   a review covered some of the data, methods and
#                              conclusions: "Part of the data, methods, and
#                              conclusions went through ..."
#
# Both are booleans when present, and false when absent. Each is refused
# beside the answer it contradicts: "in part" beside ai_assisted true, and a
# part-scope review beside two review answers that are false.
#
# A reproducer who runs analysis/generate_report.py never reaches this: that
# script replaces the statement with its own, which says that no review of the
# run has been performed.
_PROVENANCE_FIELDS = ("ai_assisted", "independent_review_performed",
                      "adversarial_review_performed", "reworked_after_review")
_PROVENANCE_SCOPE_FIELDS = ("ai_assisted_in_part", "review_covered_part_only")


def _provenance_fact(field):
    """One true-or-false provenance answer, through the tiered accessor.

    Going through _hh_value keeps the runtime privacy gate in the loop: these
    paths are tiered public-ok in DATA-SOURCES-CHEATSHEET.md, and a token that
    read them any other way would bypass that check."""
    path = f"provenance.{field}"
    values = _hh_value(path)
    if len(values) != 1 or not isinstance(values[0], bool):
        raise SystemExit(
            f"report_tokens: PROVENANCE_STATEMENT needs true or false at {path!r} in "
            f"private/household.yaml, and the file has {values!r}. The answer decides "
            "whether the published note claims AI assistance, a review or a re-work, so a "
            "placeholder, a quoted word, a name or null is not an answer. Write the YAML "
            "boolean that states what happened -- see the provenance block in "
            "household.example.yaml.")
    return values[0]


def _provenance_scope_fact(field):
    """One optional scope answer: false when the key is absent, and a YAML
    boolean when it is present. Read through the same tier gate as every
    other household value."""
    path = f"provenance.{field}"
    tier = _hh_tiers().get(path)
    if tier != "public-ok":
        raise SystemExit(
            f"report_tokens: PROVENANCE_STATEMENT refuses to read household.yaml path "
            f"{path!r}: DATA-SOURCES-CHEATSHEET.md tiers it {tier!r}, not public-ok")
    values, found = pt.resolve(_hh_node(), path)
    if not found:
        return False
    if len(values) != 1 or not isinstance(values[0], bool):
        raise SystemExit(
            f"report_tokens: PROVENANCE_STATEMENT needs true or false at {path!r} in "
            f"private/household.yaml when the key is present, and the file has {values!r}. "
            "The answer narrows what the published note claims, so a placeholder, a quoted "
            "word or null is not an answer. Write the YAML boolean, or remove the key.")
    return values[0]


def _provenance_statement(ctx):
    ai, independent, adversarial, reworked = (_provenance_fact(f) for f in _PROVENANCE_FIELDS)
    ai_part, review_part = (_provenance_scope_fact(f) for f in _PROVENANCE_SCOPE_FIELDS)
    if ai and ai_part:
        raise SystemExit(
            "report_tokens: PROVENANCE_STATEMENT reads provenance.ai_assisted true beside "
            "provenance.ai_assisted_in_part true. The first says all three outputs were "
            "produced with AI assistance and the second says only some were; correct "
            "private/household.yaml so one of them is false.")
    if review_part and not (independent or adversarial):
        raise SystemExit(
            "report_tokens: PROVENANCE_STATEMENT reads provenance.review_covered_part_only "
            "true beside two review answers that are false. A review of part of the work "
            "is still a review; correct private/household.yaml so the answers describe "
            "what happened.")
    if reworked and not (independent or adversarial):
        raise SystemExit(
            "report_tokens: PROVENANCE_STATEMENT reads provenance.reworked_after_review "
            "true beside two review answers that are false. A re-work that incorporates "
            "review findings needs a review; correct private/household.yaml so the three "
            "answers describe what happened.")
    made = ("the analysis, report, and supporting documents were produced with AI "
            "assistance under the owner's direction." if ai else
            "parts of the analysis, report, and supporting documents were produced with AI "
            "assistance under the owner's direction." if ai_part else
            "the analysis, report, and supporting documents were produced under the "
            "owner's direction, without AI assistance.")
    if not (independent or adversarial):
        return f"{made} No independent or adversarial review of this report has been performed."
    subject = ("Part of the data, methods, and conclusions went through" if review_part else
               "The data, methods, and conclusions went through")
    if independent and adversarial:
        review = f"{subject} independent and adversarial review"
        if reworked:
            return f"{made} {review}, and the analysis was re-worked to incorporate the findings."
        return f"{made} {review}. The analysis has not been re-worked to incorporate the findings."
    done, missing = (("independent", "adversarial") if independent
                     else ("adversarial", "independent"))
    review = f"{subject} {done} review; no {missing} review has been performed."
    rework = ("The analysis was re-worked to incorporate the findings." if reworked else
              "The analysis has not been re-worked to incorporate the findings.")
    return f"{made} {review} {rework}"


_tok("PROVENANCE_STATEMENT", phrase=True, kind="derived", get=_provenance_statement,
     sources=[f"private/household.yaml:provenance.{f}"
              for f in _PROVENANCE_FIELDS + _PROVENANCE_SCOPE_FIELDS])


# ---- gas / electrification ------------------------------------------------
# usd0_signed on both, for ACTUAL_ANNUAL_BILL's reason: a summed year of gas
# service and a modeled annual electric baseline are bills, and a bill can
# settle in credit.
_tok("ACTUAL_ANNUAL_GAS_BILL", kind="derived",
     get=lambda ctx: sum(float(r["total_gas_service"]) for r in _csv_rows("gas_bill_summary.csv")),
     sources=["data/gas_bill_summary.csv"], fmt="usd0_signed")
_tok("MODELED_ANNUAL_AT_CURRENT_RATES", kind="data_json", file="package_results.json",
     path=("model_baseline_current_rates",), fmt="usd0_signed")
# ELECTRIFICATION_VERDICT_SHORT is declared in KNOWN_GAPS above (heat-pump
# space heating has a committed install-cost basis since issue #1; HPWH
# still does not, so a "which pencils" verdict needing both still isn't).


# ===========================================================================
# ISSUE #132. THE FIGURES A COMMITTED ARTIFACT ALREADY ANSWERS, BUT NO TOKEN
# EXPOSED.
#
# report_blocks.CLASSIFICATION marked fourteen TODO blocks "human". For eleven
# of them the fact the block asks for is sitting in a committed data/*.json or
# data/*.csv file; what was missing was a TOKENS entry, so the pipeline could
# not hand the value to a prose pass and the block stayed blocked. Eight of the
# fourteen HUMAN_REASONS entries said so in as many words -- "no
# report_tokens.py entry" -- which is a test of THIS MODULE's inventory, not of
# the evidence. That is the wrong test, and it is why the map rotted: every
# artifact added after the map was written left a stale "human" behind it.
#
# So the tokens below exist to move the test back onto the evidence. Each one
# names the artifact and field it reads, and each is written to the same three
# rules the rest of this module follows:
#
#   * a formula that interpolates a number states its preconditions first
#     (_figures / _amounts / _quantities), so a poisoned artifact field
#     produces a refusal naming the token rather than "nan kW";
#   * a clause that makes a QUALITATIVE claim resolves to one of the three
#     states above, and a household whose artifacts read the other way gets
#     the other sentence rather than a refusal;
#   * "not determined" is rendered, not papered over. Two of these blocks
#     (the per-season spread trend, the battery re-run on the measured spread)
#     have artifacts whose own published verdict IS "not determined", and the
#     tokens carry that verdict and its stated reason verbatim from the
#     artifact's own machine-readable fields.
#
# NO CROSS-ARTIFACT COMPARISON IS MADE HERE WITHOUT ITS RELATIONSHIP TRACED
# FIRST (the rule three sections up). Three pairs were considered and the
# reasoning is recorded at the site: the enphase daily mean vs
# soiling_results' own mean (different day sets by construction -- not
# compared), the EV window buckets vs the EV total (one derived from the
# other, a partition of the same series -- compared, with the rounding
# tolerance), and the tou_spread uniform ladder vs
# battery_dispatch_policies' ladder (the same quantity independently
# recomputed -- but nothing here renders both, so nothing gates on it).
# ===========================================================================

# ---------------------------------------------------------------------------
# A LEGITIMATE EMISSION IS DATA, NOT AN ERROR (issue #132, adversarial pass 2).
#
# _figures / _amounts / _quantities refuse on sight, which is what makes them
# worth having -- and which makes them the wrong thing to point at a field
# whose generator deliberately emits None, an empty list, or an explicit
# "does not apply" marker as a REAL RESULT. Guarding against the value the
# artifact happens to hold today is not guarding; the rule is to open the
# generator and establish what it can legitimately write.
#
# The instance that proved it: tou_spread.py returns payback_yr None when a
# narrowing spread leaves the battery unrecovered inside its horizon, and says
# in a comment above the emission that this is "a real result, not an error ...
# the one verdict it most needs to be able to report". Refusing it aborted the
# WHOLE report for exactly the household whose battery does not pay back.
# Treating a determinate answer as NOT_DETERMINED is the mirror image of the
# defect class this module already carries three sections of commentary about.
#
# Two shapes recur across this repo's generators, so they get one reader each:
# the applicability marker below, and the null-payback branch in
# _battery_on_measured_spread.
# ---------------------------------------------------------------------------
def _applicability(node):
    """(applies, reason) for a committed section that may say the domain does
    not exist for this household.

    Two markers, because two generator families write them and both are
    deliberate: behavior_rebuild.py / extended_findings.py emit
    {"not_applicable": True, "reason": ...} for a household whose intake flag
    is false, and heat_pump_conversion.py / all_electric_endgame.py collapse
    their whole artifact to {"applicable": False, "reason": ...}. Both
    docstrings are explicit that this is not_applicable and NOT not_determined
    -- the intake DID determine the answer, the domain simply does not exist
    here -- so the honest render is the artifact's own reason, and a refusal
    would withhold fifteen unrelated sections over a question this household
    does not have."""
    if not isinstance(node, dict):
        return True, ""
    if node.get("not_applicable") is True or node.get("applicable") is False:
        return False, str(node.get("reason", "")).strip()
    return True, ""


def _does_not_apply(reason):
    """The rendered form of an inapplicable section."""
    return "not applicable to this household" + (f" — {reason}" if reason else "")


def _measured(token, subject, unit, spec, **values):
    """ONE non-negative artifact figure, rendered with the unit the token owns.

    Issue #129's rule is that a sentence-building token carries its own sigils
    and units, which turns a one-field token into three lines of boilerplate --
    the precondition, the format, the unit. Written out at each site those
    three lines were a lambda long enough that the precondition was the easiest
    part to leave out, which is the whole failure mode _quantities exists to
    close. So they are one call."""
    value, = _quantities(token, subject, **values)
    return f"{value:{spec}} {unit}"


# ---- daily production range (section 2) -----------------------------------
_ENPHASE_DAILY = "enphase_daily_production.csv"
_ENPHASE_TOTAL_ROW = "Total"


def _enphase_daily_rows():
    """[(date, kWh)] for data/enphase_daily_production.csv's DAILY rows.

    The file ends in a "Total" footer row whose energy cell carries a
    thousands separator ("16,501.77"); _annual_production_kwh reads exactly
    that cell, and every per-day statistic must exclude exactly that row or
    the maximum is the year and the mean is off by a factor of a day."""
    rows = _csv_rows(_ENPHASE_DAILY)
    if not rows:
        raise SystemExit(f"report_tokens: data/{_ENPHASE_DAILY} is empty")
    date_key, energy_key = list(rows[0])[0], list(rows[0])[1]
    out = []
    for r in rows:
        label = (r[date_key] or "").strip()
        if label == _ENPHASE_TOTAL_ROW or not label:
            continue
        cell = (r[energy_key] or "").strip().replace(",", "")
        if not cell:
            continue
        out.append((dt.datetime.strptime(label, "%m/%d/%Y").date(), float(cell)))
    if not out:
        raise SystemExit(f"report_tokens: data/{_ENPHASE_DAILY} holds no dated daily "
                          "production rows, only its Total footer")
    return out


def _long_date(d):
    return f"{_MONTH_ABBR[d.month]} {d.day}, {d.year}"


def _daily_production_mean(ctx):
    days = _enphase_daily_rows()
    # NOT cross-checked against soiling_results.json's own
    # production_crosscheck.enphase_mean_kwh, and the relationship is why:
    # soiling_analysis.py averages the SAME file over the days it shares with
    # data/pvoutput_daily.csv (its `common` intersection), so the two means are
    # equal only while the two instruments cover identical calendars. A day
    # PVOutput missed is a legitimate divergence, not a contradiction, and
    # gating on their agreement would abort the report over an ordinary gap in
    # a second monitoring feed.
    total, = _quantities("DAILY_PRODUCTION_MEAN", "the array's mean daily output",
                         year_total_kwh=sum(v for _d, v in days))
    return f"{total / len(days):,.1f} kWh/day"


def _daily_production_extreme(token, best):
    days = _enphase_daily_rows()
    date, kwh = (max if best else min)(days, key=lambda dv: (dv[1], dv[0]))
    kwh, = _quantities(token, "the array's best or worst measured day",
                       day_kwh=kwh)
    return f"{kwh:,.1f} kWh on {_long_date(date)}"


_tok("DAILY_PRODUCTION_MEAN", kind="derived", get=_daily_production_mean,
     sources=[f"data/{_ENPHASE_DAILY} (daily rows, Total footer excluded)"])
_tok("DAILY_PRODUCTION_BEST", kind="derived",
     get=lambda ctx: _daily_production_extreme("DAILY_PRODUCTION_BEST", True),
     sources=[f"data/{_ENPHASE_DAILY} (daily rows, Total footer excluded)"])
_tok("DAILY_PRODUCTION_WORST", kind="derived",
     get=lambda ctx: _daily_production_extreme("DAILY_PRODUCTION_WORST", False),
     sources=[f"data/{_ENPHASE_DAILY} (daily rows, Total footer excluded)"])


# ---- array degradation (sections 2 and 9) ---------------------------------
def _degradation():
    return _json("gross_import_decomposition.json")["degradation"]


def _degradation_naive_range(ctx):
    """The naive multi-year trend, as the SPAN of the three estimators
    gross_import_decomposition.py fits to the same annual series.

    Three estimators of one quantity, computed by one script from one series:
    they are MEANT to differ (OLS is pulled by the endpoints, CAGR uses only
    them, Theil-Sen uses neither), so their spread is the answer and not a
    contradiction -- nothing here gates on their agreement.

    Direction is read off the span rather than assumed. An array that gained
    over the window is an ordinary array with an ordinary sentence to print,
    and a span that straddles zero is neither claim -- the third branch says
    the estimators disagree instead of picking whichever one is written last.
    """
    deg = _degradation()
    ols, cagr, theil = _figures(
        "DEGRADATION_NAIVE_RANGE", "how fast the array's output is trending",
        ols_pct_per_yr=deg["ols_pct_per_yr"], cagr_pct_per_yr=deg["cagr_pct_per_yr"],
        theil_sen_pct_per_yr=deg["theil_sen_pct_per_yr"])
    lo, hi = min(ols, cagr, theil), max(ols, cagr, theil)
    # NO CHANGE IS ITS OWN ANSWER, tested FIRST and tested on the DIGITS THIS
    # SENTENCE PRINTS (issue #132, review pass 1, finding 2). `hi <= 0` was the
    # first branch, so an array whose three estimators all sat at zero -- a
    # stable array, the outcome an owner most wants to hear -- published as
    # "0.0–0.0%/yr of decline", a direction word attached to a magnitude of
    # nothing. Rounding makes the same sentence reachable without an exact
    # zero: a -0.04%/yr trend also prints "0.0–0.0". So the test is on the
    # rendered tenths rather than on the raw floats, which is the only version
    # that can promise the printed figure and the printed word agree.
    if f"{abs(lo):,.1f}" == "0.0" and f"{abs(hi):,.1f}" == "0.0":
        return "no measurable change — all three estimators round to 0.0%/yr"
    if hi <= 0:
        return f"{abs(hi):,.1f}–{abs(lo):,.1f}%/yr of decline"
    if lo >= 0:
        return f"{lo:,.1f}–{hi:,.1f}%/yr of gain"
    return (f"between {lo:+,.1f}%/yr and {hi:+,.1f}%/yr — the three estimators "
            "disagree on the direction")


def _array_efficiency_series(ctx):
    eff = _degradation()["annual_efficiency_kwh_per_kw_day"]
    if not eff:
        raise SystemExit("report_tokens: ARRAY_EFFICIENCY_SERIES has no years to print -- "
                          "data/gross_import_decomposition.json:degradation."
                          "annual_efficiency_kwh_per_kw_day is empty")
    years = sorted(eff, key=str)
    values = _quantities("ARRAY_EFFICIENCY_SERIES", "the array's yearly size-normalized output",
                         **{f"year_{y}": eff[y] for y in years})
    body = " · ".join(f"{y} {v:,.2f}" for y, v in zip(years, values))
    return f"{body} kWh/kW/day"


def _degradation_weather_caveat(ctx):
    """Why the naive trend is not a degradation rate: the two confounders,
    sized against the trend itself.

    THE ONE COMPARISON HERE, and its relationship. single_event_soiling_swing_
    pct is a VALIDATED before/after gain measured across one 2024 cleaning
    (soiling_analysis.py's own figure, re-used read-only by
    gross_import_decomposition.py); total_change_pct_2021_2025 is that same
    script's multi-year change in annual size-normalized output. They are
    DIFFERENT QUANTITIES on the same array -- a single event against a
    multi-year trend -- so their sizes carry no agreement obligation at all,
    and the comparison is a magnitude reading, not a consistency gate. Both
    orderings are renderable; neither refuses."""
    deg = _degradation()
    clearsky, spread, change = _quantities(
        "DEGRADATION_WEATHER_CAVEAT", "how large the confounders are next to the trend",
        clearsky_annual_spread_pct=deg["clearsky_annual_spread_pct"],
        peak_to_trough_pct=deg["peak_to_trough_pct_2021_2025"],
        total_change_pct=abs(deg["total_change_pct_2021_2025"]))
    # gross_import_decomposition.py reads this straight off
    # soiling_results.json's sanity_check with .get(), so it is None whenever no
    # cleaning gain was ever measured -- an ordinary household that has not had
    # its panels cleaned (issue #132, /review finding 2). The geometry half of
    # this sentence stands on its own; the soiling half is simply not available.
    swing_raw = deg.get("single_event_soiling_swing_pct")
    # THE GEOMETRY CONCLUSION IS COMPUTED, NOT ASSERTED (issue #132, review pass
    # 1, finding 3). "varies only X%, so geometry cannot explain the Y% spread"
    # was fixed text sitting beside two numbers it never compared, so an
    # artifact whose clear-sky spread equalled or exceeded the observed one
    # published a sentence contradicting its own figures -- "varies only
    # 99.00% ... so geometry cannot explain the 14.0% spread". Both readings
    # are real and both are renderable, so the comparison selects the clause
    # rather than decorating it.
    _require_finite("DEGRADATION_WEATHER_CAVEAT",
                    "whether array geometry could account for the observed spread",
                    clearsky_annual_spread_pct=clearsky, peak_to_trough_pct=spread)
    if clearsky < spread:
        head = (f"clear-sky insolation varies only {clearsky:,.2f}% between years, so "
                f"array geometry cannot explain the {spread:,.1f}% peak-to-trough spread")
    else:
        head = (f"clear-sky insolation varies by {clearsky:,.2f}% between years, as much "
                f"as the {spread:,.1f}% peak-to-trough spread itself, so array geometry "
                "alone could account for it")
    # The same treatment for the soiling clause's own boundary: _sign_claim
    # returns SUPPORTED_OPPOSITE at EXACTLY zero, so an event precisely the
    # size of the whole change read "smaller than" it. Equality gets its own
    # words.
    if swing_raw is None:
        return (f"{head}; no cleaning gain has been measured on this array, so the size "
                "of the soiling confounder is not determined")
    swing, = _quantities("DEGRADATION_WEATHER_CAVEAT",
                         "how large the measured soiling event is",
                         single_event_soiling_swing_pct=swing_raw)
    _sign_claim(
        "DEGRADATION_WEATHER_CAVEAT",
        "whether one measured soiling event is larger than the whole multi-year change",
        swing - change,
        f"a validated single-event soiling swing of {swing}% against a "
        f"{change}% total change across the record")
    if swing > change:
        tail = f"larger than the {change:,.1f}% total change across the record"
    elif swing < change:
        tail = f"smaller than the {change:,.1f}% total change across the record"
    else:
        tail = f"exactly the size of the {change:,.1f}% total change across the record"
    return (f"{head}; one validated cleaning measured an {swing:,.1f}% single-event "
            f"soiling swing, {tail}")


_tok("DEGRADATION_NAIVE_RANGE", phrase=True, kind="derived", get=_degradation_naive_range,
     sources=["data/gross_import_decomposition.json:degradation "
              "(ols/cagr/theil_sen_pct_per_yr)"])
_tok("ARRAY_EFFICIENCY_SERIES", kind="derived", get=_array_efficiency_series,
     sources=["data/gross_import_decomposition.json:degradation."
              "annual_efficiency_kwh_per_kw_day"])
_tok("DEGRADATION_WEATHER_CAVEAT", phrase=True, kind="derived", get=_degradation_weather_caveat,
     sources=["data/gross_import_decomposition.json:degradation "
              "(clearsky_annual_spread_pct, peak_to_trough_pct_2021_2025, "
              "single_event_soiling_swing_pct, total_change_pct_2021_2025)"])


# ---- measured PV peak power vs the AC ceiling (section 9) -------------------
def _pv_ac_ceiling():
    """(ceiling, reason) -- (None, why) when the run had no PV to reconstruct.

    service_headroom.py OMITS pv_ac_ceiling entirely on a household with no
    on-site generation, and says why in its own words: "a computation that does
    not apply is not the same as one that ran and found nothing". Reading
    straight through the missing key turned that into a resolve failure that
    took the whole report with it (issue #132, /review finding 3)."""
    gr = _json("service_headroom.json").get("gross_reconstruction") or {}
    ceiling = gr.get("pv_ac_ceiling")
    if ceiling is None:
        return None, str(gr.get("identity", "")).strip()
    return ceiling, ""


def _pv_peak_or_not_applicable(fn):
    def get(ctx):
        ceiling, identity = _pv_ac_ceiling()
        if ceiling is None:
            return _does_not_apply(
                "data/service_headroom.json reconstructs no PV for this household"
                + (f" ({identity})" if identity else ""))
        return fn(ceiling)
    return get


def _pv_peak_observed(ceiling):
    corr = ceiling["corroboration"]
    if not corr:
        raise SystemExit("report_tokens: PV_PEAK_OBSERVED has no instruments to quote -- "
                          "data/service_headroom.json:gross_reconstruction.pv_ac_ceiling."
                          "corroboration is empty")
    observed = _quantities(
        "PV_PEAK_OBSERVED", "the largest output each instrument recorded",
        **{f"instrument_{i}_kw": c["observed_kw"] for i, c in enumerate(corr)})
    parts = [f"{kw:,.2f} kW ({c['instrument']})" for kw, c in zip(observed, corr)]
    return " · ".join(parts)


def _pv_peak_headroom(ceiling):
    """How close the closest instrument got to the inverter nameplate.

    Read from the artifact's own below_nameplate_by_kw rather than recomputed
    as (ceiling - observed): service_headroom.py writes both, so recomputing
    it here would be a second implementation of one subtraction with nothing
    to check it against. The SMALLEST gap is the one the clipping question
    turns on -- 'nothing got closer than this'."""
    corr = ceiling["corroboration"]
    if not corr:
        raise SystemExit("report_tokens: PV_PEAK_HEADROOM has no instruments to quote -- "
                          "data/service_headroom.json:gross_reconstruction.pv_ac_ceiling."
                          "corroboration is empty")
    gaps = _figures(
        "PV_PEAK_HEADROOM", "how far the measured peaks sit below the inverter nameplate",
        **{f"instrument_{i}_gap_kw": c["below_nameplate_by_kw"] for i, c in enumerate(corr)})
    closest = min(gaps)
    if closest < 0:
        return (f"{abs(closest):,.2f} kW ABOVE the inverter nameplate — an instrument "
                "recorded more than the array can deliver")
    return f"{closest:,.2f} kW below the inverter nameplate"


_CLEANING_PEAKS = "cleaning_study_peaks_2024.csv"


def _multiyear_peak(ctx):
    """The largest instantaneous power in data/cleaning_study_peaks_2024.csv,
    as a share of the inverter AC ceiling.

    A DIFFERENT WINDOW from the corroboration maxima above -- that file covers
    the 2024 cleaning study, this report's analysis year is later -- so a
    larger value here is not a contradiction of them and nothing gates on the
    two agreeing. What it IS is the closest approach to the ceiling anywhere in
    the committed record, which is the number the clipping question needs.

    The ceiling comes from household.yaml's solar.kw_ac, the same intake field
    service_headroom.py's own pv_ac_ceiling.basis names as its source, so the
    percentage is measurement-over-nameplate and not one artifact checked
    against another."""
    rows = _csv_rows(_CLEANING_PEAKS)
    if not rows:
        raise SystemExit(f"report_tokens: data/{_CLEANING_PEAKS} is empty")
    date_key, watt_key = list(rows[0])[0], list(rows[0])[1]
    peaks = [(r[date_key], float(r[watt_key])) for r in rows if (r[watt_key] or "").strip()]
    if not peaks:
        raise SystemExit(f"report_tokens: data/{_CLEANING_PEAKS} holds no peak-power values")
    date, watts = max(peaks, key=lambda dw: (dw[1], dw[0]))
    watts, ceiling_kw = _quantities(
        "PEAK_POWER_MULTIYEAR", "the largest measured instantaneous PV output",
        peak_w=watts, inverter_ac_ceiling_kw=float(hh1("solar.kw_ac")))
    _claim("PEAK_POWER_MULTIYEAR", "what share of the inverter ceiling the peak reached",
           SUPPORTED if ceiling_kw > 0 else NOT_DETERMINED,
           f"private/household.yaml:solar.kw_ac is {ceiling_kw!r}, which is not an "
           "inverter rating a measured peak can be expressed as a share of")
    when = dt.datetime.strptime(date.strip(), "%Y%m%d").date()
    # The FILE'S OWN SPAN, named in the sentence. This reads one 60-row
    # cleaning-study export covering part of one summer, and section 9 framed
    # it as the closest approach "anywhere in the committed record" -- a
    # superlative over a record this token never opens (issue #132, /review
    # finding 7). It says what it covers instead.
    days = sorted(dt.datetime.strptime(d.strip(), "%Y%m%d").date() for d, _w in peaks)
    window = f"{_long_date(days[0])} – {_long_date(days[-1])}"
    share = watts / 1000 / ceiling_kw * 100
    # And an instrument reading ABOVE the nameplate is a contradiction of the
    # stated ceiling, not a percentage to print as fact (finding 8).
    if watts / 1000 > ceiling_kw:
        return (f"{watts / 1000:,.2f} kW on {_long_date(when)}, ABOVE the inverter AC "
                f"ceiling — the {window} sample contradicts the stated nameplate")
    return (f"{watts / 1000:,.2f} kW on {_long_date(when)}, {share:.0f}% of the inverter "
            f"AC ceiling, across the {window} sample")


def _pv_peak_basis(ceiling):
    """What each of those maxima actually measures, and why the largest of
    them is not a ceiling.

    The three figures PV_PEAK_OBSERVED prints are not comparable readings of
    one quantity: service_headroom's own `measures` fields say one is a mean
    over an hour, one is a lower bound on production in a quarter-hour, and one
    is a five-minute AC sample. Its corroboration_reading adds that they
    corroborate the nameplate rather than establish it, and
    why_not_the_observed_maximum warns that a quarter-hour can legitimately
    carry more than a quarter of the best full hour. Without those, a reader
    cannot tell whether the numbers rule clipping in or out -- which is the
    only question section 9 asks of them."""
    corr = ceiling["corroboration"]
    if not corr:
        raise SystemExit("report_tokens: PV_PEAK_BASIS has no instruments to describe -- "
                          "data/service_headroom.json:gross_reconstruction.pv_ac_ceiling."
                          "corroboration is empty")
    missing = [c.get("instrument") for c in corr if not str(c.get("measures", "")).strip()]
    if missing:
        raise SystemExit(
            f"report_tokens: PV_PEAK_BASIS cannot say what {missing} measure -- "
            "data/service_headroom.json's corroboration entries have no `measures` text, "
            "and the peaks are not comparable without it")
    if not str(ceiling.get("corroboration_reading", "")).strip():
        raise SystemExit(
            "report_tokens: PV_PEAK_BASIS will not describe the measured peaks without "
            "data/service_headroom.json:gross_reconstruction.pv_ac_ceiling."
            "corroboration_reading, the condition that artifact states for reading them")
    parts = [f"{c['instrument']} is {c['measures']}" for c in corr]
    return (" · ".join(parts) + " — these corroborate the inverter nameplate rather than "
            "establish it, and the largest is not a per-interval ceiling: a quarter-hour "
            "can carry more than a quarter of the best full hour")


_tok("PV_PEAK_OBSERVED", kind="derived", get=_pv_peak_or_not_applicable(_pv_peak_observed),
     sources=["data/service_headroom.json:gross_reconstruction.pv_ac_ceiling.corroboration"])
_tok("PV_PEAK_BASIS", kind="derived", get=_pv_peak_or_not_applicable(_pv_peak_basis),
     sources=["data/service_headroom.json:gross_reconstruction.pv_ac_ceiling "
              "(corroboration[].measures, corroboration_reading, "
              "why_not_the_observed_maximum)"])
_tok("PV_PEAK_HEADROOM", kind="derived", get=_pv_peak_or_not_applicable(_pv_peak_headroom),
     sources=["data/service_headroom.json:gross_reconstruction.pv_ac_ceiling.corroboration"])
_tok("PEAK_POWER_MULTIYEAR", phrase=True, kind="derived", get=_multiyear_peak,
     sources=[f"data/{_CLEANING_PEAKS}", "private/household.yaml:solar.kw_ac"])


# ---- weather-normalized cooling regression (section 9) ---------------------
def _weather():
    return _json("weather_results.json")


def _cooling_regression_r2(ctx):
    r2, = _figures("COOLING_REGRESSION_R2", "how much of the daily load temperature explains",
                   r2=_weather()["r2"])
    _claim("COOLING_REGRESSION_R2", "how much of the daily load temperature explains",
           SUPPORTED if 0.0 <= r2 <= 1.0 else NOT_DETERMINED,
           f"data/weather_results.json:r2 is {r2!r}, which is outside the [0, 1] range a "
           "coefficient of determination can take")
    return f"{r2:.2f}"


def _cooling_sensitivity_per_100_cdd(ctx):
    """The load the fitted slope implies for 100 extra cooling-degree-days.

    Energy, not dollars: nothing committed prices a marginal cooling kWh at the
    hours a hot spell actually puts it in, and multiplying by a blended rate
    here would be exactly the year-end-lump-sum shortcut CLAUDE.md section 1b
    forbids. The slope is SIGNED (a house can draw less on hotter days) and
    prints its own minus, so this one takes _figures rather than
    _quantities."""
    slope, = _figures("COOLING_SENSITIVITY_PER_100_CDD",
                      "how much load 100 extra cooling-degree-days add",
                      kwh_per_cdd65=_weather()["kwh_per_cdd65"])
    return f"{slope * 100:,.0f} kWh"


_tok("COOLING_BASE_LOAD", kind="derived",
     get=lambda ctx: _measured("COOLING_BASE_LOAD",
                               "the temperature-independent daily load",
                               "kWh/day", ",.1f", base_kwh_day=_weather()["base_kwh_day"]),
     sources=["data/weather_results.json:base_kwh_day"])
# _figures, not _quantities: a fitted slope's sign is the fit's to decide (a
# household can draw LESS on hotter days), and a leading minus outside a sigil
# is a reading, not a malformed render.
_tok("COOLING_KWH_PER_CDD", kind="derived",
     get=lambda ctx: "%s kWh per cooling-degree-day" % f"""{_figures(
         "COOLING_KWH_PER_CDD", "the fitted cooling slope",
         kwh_per_cdd65=_weather()["kwh_per_cdd65"])[0]:,.1f}""",
     sources=["data/weather_results.json:kwh_per_cdd65"])
_tok("COOLING_REGRESSION_R2", kind="derived", get=_cooling_regression_r2,
     sources=["data/weather_results.json:r2"])
# _figures, not _quantities, for COOLING_KWH_PER_CDD's reason one line up:
# annual_cooling_kwh is that same fitted slope multiplied out over the year, so
# a fit that runs the other way produces a negative here too. Refusing it while
# publishing the slope it came from made one regression simultaneously
# publishable and not (issue #132, /review finding 4).
_tok("ANNUAL_COOLING_KWH", kind="derived",
     get=lambda ctx: "%s kWh/yr" % f"""{_figures(
         "ANNUAL_COOLING_KWH", "the year of cooling load the fit attributes",
         annual_cooling_kwh=_weather()["annual_cooling_kwh"])[0]:,.0f}""",
     sources=["data/weather_results.json:annual_cooling_kwh"])
_tok("COOLING_SENSITIVITY_PER_100_CDD", kind="derived",
     get=_cooling_sensitivity_per_100_cdd,
     sources=["data/weather_results.json:kwh_per_cdd65"])
# usd0_signed on both: these are modeled savings, whose sign the artifact
# decides -- a pre-cooling shift that costs money on this tariff is a real
# answer and belongs outside the sigil, not inside it.
_tok("PRECOOL_SHIFT_VALUE", dim="$", kind="derived",
     get=lambda ctx: _usd0_signed(_weather()["precool_shift_value"]) + "/yr",
     sources=["data/weather_results.json:precool_shift_value"])
_tok("SETPOINT_VALUE", dim="$", kind="derived",
     get=lambda ctx: _usd0_signed(_weather()["setpoint_value"]) + "/yr",
     sources=["data/weather_results.json:setpoint_value"])


# ---- EV charging report card (section 9) -----------------------------------
def _ev_detection():
    """behavior_rebuild.json's detector, NOT deep_results.json's.

    The two are committed and they disagree (563 sessions vs 573) because they
    detect differently -- SEC9_TEASER's own comment traces the mechanism, and
    issue #130 settled that section 9's body and every dollar figure downstream
    of it read behavior_rebuild's. Two DIFFERENT DETECTORS on the same series
    are the third relationship case: a difference is expected, nothing gates on
    their agreement, and the report cites one of them by name.

    Returns (detection, reason): behavior_rebuild.py replaces this whole block
    with its _not_applicable stub on a household whose intake says it has no
    EV, so every caller below renders that answer instead of reading fields the
    stub does not carry."""
    det = _json("behavior_rebuild.json")["detection"]
    applies, reason = _applicability(det)
    return (det if applies else None), reason


def _ev_or_not_applicable(fn):
    """A token get() that answers the artifact's own 'no EV here' when the
    detector block is a not-applicable stub, and runs `fn(detection)`
    otherwise."""
    def get(ctx):
        det, reason = _ev_detection()
        return _does_not_apply(reason) if det is None else fn(det)
    return get


# Four figures each rounded to a tenth of a kWh move a sum by at most a
# twentieth each; the epsilon is for the binary representation of the boundary,
# the same way _WHOLE_DOLLAR_ROUNDING's is.
_TENTH_KWH_ROUNDING = 0.05 + 1e-9


def _ev_window_kwh(token):
    """(total, sop, off, on), after checking the three windows really do
    partition the total.

    ONE DERIVED FROM THE OTHER, not two independent measurements:
    behavior_rebuild.py sums one EV series into rates.period()'s three labels
    ("on"/"off"/"sop" -- there is no fourth) and writes the total alongside,
    each rounded to a tenth of a kWh. So the only honest test is the sum
    against the total WITHIN four roundings' worth of slack; an equality test
    would call the rounding a contradiction, and a sign test could not see a
    missing window at all. A real failure here means the buckets no longer
    partition the series, which is precisely what makes the compliance share
    below meaningless."""
    det, reason = _ev_detection()
    # BOTH callers today reach here through _ev_or_not_applicable, so a stub is
    # already answered before this runs and this branch is unreachable from
    # them. It is here for the caller that does not exist yet: this is the one
    # place left that indexes the detector block directly, and issue #147 was
    # exactly a set of direct reads that were fine until they weren't. A named
    # refusal beats the TypeError a bare det["ev_kwh_total"] would raise.
    if det is None:
        raise SystemExit(
            f"report_tokens: {token} cannot split the year's EV charging across the "
            f"tariff windows -- data/behavior_rebuild.json publishes the whole detection "
            f"block as not applicable ({reason}). A caller that needs the windows has to "
            "go through _ev_or_not_applicable, which answers that state instead of "
            "reading fields the stub does not carry")
    total, sop, off, on = _quantities(
        token, "how the year's EV charging splits across the tariff windows",
        ev_kwh_total=det["ev_kwh_total"], ev_kwh_sop_already=det["ev_kwh_sop_already"],
        ev_kwh_offpeak=det["ev_kwh_offpeak"], ev_kwh_onpeak=det["ev_kwh_onpeak"])
    _require_derived(
        token, "how the year's EV charging splits across the tariff windows",
        sop + off + on, total, _TENTH_KWH_ROUNDING * 4,
        f"the three TOU windows sum to {sop + off + on:,.1f} kWh while "
        f"data/behavior_rebuild.json:detection.ev_kwh_total states {total:,.1f} kWh -- "
        "they no longer partition the same series")
    return total, sop, off, on


def _ev_window_decomposition(_det):
    _total, sop, off, on = _ev_window_kwh("EV_WINDOW_DECOMPOSITION")
    return (f"{sop:,.0f} kWh already super-off-peak · {off:,.0f} kWh off-peak · "
            f"{on:,.0f} kWh on-peak")


def _ev_sop_compliance_pct(_det):
    total, sop, _off, _on = _ev_window_kwh("EV_SOP_COMPLIANCE_PCT")
    _claim("EV_SOP_COMPLIANCE_PCT", "what share of EV charging already lands super-off-peak",
           SUPPORTED if total > 0 else NOT_DETERMINED,
           f"data/behavior_rebuild.json:detection.ev_kwh_total is {total!r} kWh, which is "
           "not a year of charging a share can be taken of")
    return f"{sop / total * 100:.0f}%"


def _ev_detection_basis(det):
    """What counts as a charging session, in the detector's own words.

    "563 sessions" is not an observation, it is the output of a rule with three
    thresholds in it, and behavior_rebuild.py publishes that rule beside the
    count precisely so the count can be read. A second committed detector
    (deep_results.json) applies a different rule to the same series and reaches
    a different number; naming the rule is what lets the report say which one
    it is quoting.

    detection.ev_kwh_expected is deliberately NOT rendered here: it is a bare
    literal in the generator with no committed provenance anywhere in this
    repo, so publishing it as a cross-check would give a figure an authority
    nothing supports (CLAUDE.md section 0)."""
    rule = str(det.get("rule", "")).strip()
    if not rule:
        raise SystemExit(
            "report_tokens: EV_DETECTION_BASIS will not publish a session count without "
            "data/behavior_rebuild.json:detection.rule, the definition that count is the "
            "output of")
    return rule


# Every one of these six goes through _ev_or_not_applicable, so a household
# whose intake says it has no EV renders behavior_rebuild.py's own stated
# reason instead of aborting the report on a field its _not_applicable stub
# does not carry. EV_SESSION_COUNT loses its data_json declaration for the
# same reason: a leaf token cannot branch.
_tok("EV_SESSION_COUNT", kind="derived",
     get=_ev_or_not_applicable(lambda det: _num0(
         _quantities("EV_SESSION_COUNT", "how many charging sessions the detector found",
                     sessions=det["sessions"])[0])),
     sources=["data/behavior_rebuild.json:detection.sessions"])
_tok("EV_DETECTION_BASIS", kind="derived",
     get=_ev_or_not_applicable(_ev_detection_basis),
     sources=["data/behavior_rebuild.json:detection.rule"])
_tok("EV_ANNUAL_KWH", kind="derived",
     get=_ev_or_not_applicable(lambda det: _measured(
         "EV_ANNUAL_KWH", "the year of EV charging the detector found",
         "kWh/yr", ",.0f", ev_kwh_total=det["ev_kwh_total"])),
     sources=["data/behavior_rebuild.json:detection.ev_kwh_total"])
_tok("EV_AVG_SESSION_KWH", kind="derived",
     get=_ev_or_not_applicable(lambda det: _measured(
         "EV_AVG_SESSION_KWH", "the average charging session",
         "kWh", ",.1f", avg_session_kwh=det["avg_session_kwh"])),
     sources=["data/behavior_rebuild.json:detection.avg_session_kwh"])
_tok("EV_WINDOW_DECOMPOSITION", kind="derived",
     get=_ev_or_not_applicable(_ev_window_decomposition),
     sources=["data/behavior_rebuild.json:detection (ev_kwh_total and the three windows)"])
_tok("EV_SOP_COMPLIANCE_PCT", dim="%", kind="derived",
     get=_ev_or_not_applicable(_ev_sop_compliance_pct),
     sources=["data/behavior_rebuild.json:detection (ev_kwh_total, ev_kwh_sop_already)"])


def _sec9_ev_heading(ctx):
    """Section 9's EV subsection heading.

    The six tokens above all render behavior_rebuild.py's own "not
    applicable" on a household with no EV, and the heading over them stayed
    the template literal "EV charging report card" -- a report card announced
    for a car that is not there (issue #147, adversarial review). The
    heading is the one line a reader skimming section 9 actually reads, so it
    says which of the two things this subsection is."""
    det, _reason = _ev_detection()
    if det is None:
        return "EV charging — not applicable to this household"
    return "EV charging report card"


_tok("SEC9_EV_HEADING", kind="derived", get=_sec9_ev_heading,
     sources=["data/behavior_rebuild.json:detection (present, or the "
              "not-applicable stub that renames the heading)"])


# ---- electrification: what each appliance costs and repays (section 10) ----
#
# BOTH artifacts collapse to {"applicable": False, "reason": ...} on a
# household whose intake says it has no gas service -- heat_pump_conversion.py
# and all_electric_endgame.py each return exactly that dict instead of every
# section below it. These were the first tokens in this module to read either
# file, so before issue #132's second pass a no-gas household went from getting
# a report (its gas tokens summing an empty bill corpus to zero) to getting
# none at all. Each token now answers with the artifact's own reason.
def _endgame():
    return _json("all_electric_endgame.json")


def _gas_section(file, *path):
    """(node, reason) for a gas-conversion artifact's section, or (None,
    reason) when the artifact says this household has no gas."""
    doc = _json(file)
    applies, reason = _applicability(doc)
    if not applies:
        return None, reason
    node = doc
    for key in path:
        node = node[key]
    return node, reason


def _gas_or_not_applicable(file, fn, *path):
    def get(ctx):
        node, reason = _gas_section(file, *path)
        return _does_not_apply(reason) if node is None else fn(node)
    return get


def _wh_conversion():
    return _endgame()["water_heater_conversion"]


def _payback_or_never(token, subject, node, saving):
    """A payback_years that may legitimately be null.

    heat_pump_conversion.payback_and_npv() returns {"payback_years": None,
    "note": "no positive annual savings on this basis -- no payback"} whenever
    the conversion does not save money, and every payback in
    all_electric_endgame comes through that same function. That is the answer
    for a household the conversion does not pay off on -- and the four tokens
    reading it pushed the null through _quantities, which refuses it, aborting
    the WHOLE report for exactly that household (issue #132, /review finding
    1). It is the tou_spread null-payback defect again, at four sites the
    pass-2 sweep did not open.

    Returns None for "never repays" and a checked float otherwise, so each
    caller writes the sentence its own reader needs.

    THE NULL IS READ WITH ITS SAVING (issue #321, review 3 finding 8). "Never
    repays" is a claim that the saving is not positive, and a record whose
    payback_years key was removed is not that claim: it is a corrupt record
    beside a saving that may well be positive. So the key must be PRESENT,
    and the caller passes the annual saving the payback divides:

      explicit null and saving <= 0   never repays (None)
      a positive number, saving > 0   the payback
      anything else                   a contradiction, refused by name"""
    if not isinstance(node, dict):
        raise SystemExit(f"report_tokens: {token} has no payback record to read for "
                          f"{subject}")
    if not _finite(saving):
        raise SystemExit(f"report_tokens: {token} reads {subject} beside the annual saving "
                          f"it divides, and the artifact records a saving of {saving!r}")
    if "payback_years" not in node:
        raise SystemExit(
            f"report_tokens: {token} needs payback_years for {subject}, and the record has "
            f"no such field beside an annual saving of {saving!r}. A missing field is not "
            "a 'no payback' result; regenerate the artifact with its generator")
    years = node["payback_years"]
    if years is None:
        if saving > 0:
            raise SystemExit(
                f"report_tokens: {token} reads a null payback for {subject} beside a "
                f"positive annual saving of {saving!r}; the two contradict each other")
        return None
    years = _quantities(token, subject, payback_years=years)[0]
    if saving <= 0 or years <= 0:
        raise SystemExit(
            f"report_tokens: {token} reads a payback of {years!r} years for {subject} "
            f"beside an annual saving of {saving!r}; a payback needs a positive saving")
    return years


def _wh_headline_payback():
    """The water heater's own payback at the artifact's OWN headline scenario.

    headline_uef names the COP scenario rather than this module picking one,
    so a regenerated artifact that moves its headline moves this token with
    it instead of silently quoting a scenario the generator no longer leads
    with."""
    wh = _wh_conversion()
    key = wh["headline_uef"]
    scenarios = wh["payback"]
    if key not in scenarios:
        raise SystemExit(
            f"report_tokens: data/all_electric_endgame.json's water heater names "
            f"{key!r} as its headline scenario, but water_heater_conversion.payback has "
            f"only {sorted(scenarios)}")
    return scenarios[key]


# ---------------------------------------------------------------------------
# THE QUALIFIER TRAVELS WITH THE FIGURE (issue #132, adversarial review pass 1).
#
# The first version of these tokens exposed all_electric_endgame.json's
# headline electrification economics -- a 30.8-year water-heater payback, a
# 96.4-year combined payback, a "cost-effective" order -- and left behind the
# caveat sitting in the SAME object saying every one of them is the pure
# 100%-water-heater computation, NOT VERIFIED against this household's actual
# appliance fuel mix. A prose block is handed its scoped token VALUES and
# nothing else, so withholding the caveat does not make the block cautious; it
# makes the block unable to be cautious. The figures would have published as
# household fact.
#
# So the rule this section follows, and which the audit behind it applied to
# all forty-three of issue #132's tokens: where the artifact itself states a
# condition for reading a number, that condition is exposed too -- INLINE with
# the value when it is short (a range, a share, a date), as its own token when
# the artifact wrote a sentence. Nothing is paraphrased into something softer,
# and no bound is invented where the artifact declines to give one: this
# household's water-heater share sensitivity is explicit that its scenarios are
# ILLUSTRATIVE and "NOT a proven bound -- the true share could be lower still",
# and the tokens below say exactly that.
# ---------------------------------------------------------------------------
def _wh_share_sensitivity():
    return _wh_conversion()["water_heater_share_sensitivity"]


def _hpwh_share_caveat(ctx):
    """What the water-heater figures rest on, in the artifact's own terms.

    Reads the two caveat strings water_heater_conversion publishes beside the
    payback -- not_verified_caveat and the sensitivity's own basis -- and
    states the two facts they turn on: the fuel-mix assumption is unverified,
    and the scenarios that propagate it are illustrative rather than a bound.
    The artifact's wording is condensed, never softened; a reader who wants the
    full paragraph has the artifact named in this token's sources."""
    wh = _wh_conversion()
    for field in ("not_verified_caveat", "upper_bound_caveat"):
        if not str(wh.get(field, "")).strip():
            raise SystemExit(
                f"report_tokens: HPWH_SHARE_CAVEAT will not publish a water-heater "
                f"payback without data/all_electric_endgame.json:water_heater_conversion."
                f"{field}, the condition that artifact states for reading it")
    share, = _figures("HPWH_SHARE_CAVEAT", "what share of the gas floor the water heater uses",
                      headline_water_heater_share=_wh_share_sensitivity()
                      ["scenarios"]["100pct_full_floor"]["water_heater_share"])
    return (f"the pure {share * 100:.0f}%-water-heater computation, NOT VERIFIED against this "
            "household's own appliance fuel mix, which is not determined — the share "
            "scenarios below are illustrative, not a proven bound, and the true share "
            "could be lower still")


def _hpwh_payback_sensitivity(ctx):
    """The same payback across the artifact's own illustrative share scenarios.

    Every scenario is named with its own share, rather than reduced to a span:
    a span reads as a bracket, and the artifact is explicit that these are NOT
    a bracket -- the true share could sit below all of them."""
    scenarios = _wh_share_sensitivity()["scenarios"]
    if not scenarios:
        raise SystemExit("report_tokens: data/all_electric_endgame.json:"
                          "water_heater_conversion.water_heater_share_sensitivity.scenarios "
                          "is empty -- there is no sensitivity to state")
    rows = []
    for key in sorted(scenarios, key=lambda k: -scenarios[k]["water_heater_share"]):
        s = scenarios[key]
        share, = _quantities("HPWH_PAYBACK_SENSITIVITY", f"the {key} scenario's share",
                             water_heater_share=s["water_heater_share"])
        years = _payback_or_never("HPWH_PAYBACK_SENSITIVITY",
                                  f"the {key} scenario's payback",
                                  s["payback"]["central_install"],
                                  s.get("annual_net_savings_usd"))
        rows.append(f"{share * 100:.0f}% share → "
                    + (f"{years:,.1f} yr" if years is not None else "never repays"))
    return " · ".join(rows) + " (illustrative scenarios, not a bound)"


def _hpwh_savings_bound(ctx):
    """Why the gas saving behind the payback is an upper bound.

    all_electric_endgame prices the WHOLE non-heating gas floor, which its own
    upper_bound_caveat says may contain end uses a heat-pump water heater does
    not replace and which this household's single unsplit gas meter cannot
    separate."""
    wh = _wh_conversion()
    if not str(wh.get("upper_bound_caveat", "")).strip():
        raise SystemExit(
            "report_tokens: HPWH_SAVINGS_BOUND has no upper_bound_caveat to state in "
            "data/all_electric_endgame.json:water_heater_conversion")
    saving, = _amounts("HPWH_SAVINGS_BOUND", "the gas saving the payback is built on",
                       floor_savings_annual_usd=wh["floor_savings_annual_usd"])
    return (f"${saving:,.0f}/yr prices the WHOLE non-heating gas floor, which one unsplit "
            "gas meter cannot separate into end uses — an upper bound on the water "
            "heater's own gas saving, not a water-heater-only figure")


def _hpwh_cost_basis(ctx):
    """What the water-heater install cost IS -- the companion to
    HEAT_PUMP_COST_BASIS, and the artifact wrote its note to draw exactly that
    contrast.

    all_electric_endgame's install_cost.note says the water-heater figure comes
    from general contractor-pricing guides and is explicitly "not a CA-specific
    engineering study the way heat_pump_conversion.py's furnace figure is". A
    reader handed "$4,200 installed" with no note reads household-specific
    pricing; the two costs in this block do not have the same standing, and
    only the furnace one could be qualified (issue #132, review pass 3).

    The note is RENDERED, not restated, for HEAT_PUMP_COST_BASIS's reason: the
    comparison between the two sources is one the artifact makes and this
    module cannot."""
    note = str(_wh_conversion()["install_cost"].get("note", "")).strip()
    if not note:
        raise SystemExit(
            "report_tokens: HPWH_COST_BASIS will not describe an install cost without "
            "data/all_electric_endgame.json:water_heater_conversion.install_cost.note, "
            "which is where that figure's source and its standing are stated")
    return note


def _hpwh_install_cost(ctx):
    cost = _wh_conversion()["install_cost"]
    central, low, high = _amounts(
        "HPWH_INSTALL_COST", "what a heat-pump water heater costs installed",
        central_usd=cost["central_usd"], low_usd=cost["low_usd"], high_usd=cost["high_usd"])
    return f"${central:,.0f} installed (quoted range ${low:,.0f}–{high:,.0f})"


def _heat_pump_central_payback():
    """The furnace conversion at the CENTRAL COP scenario, selected by the
    generator's own "central_" key prefix rather than by this module hardcoding
    a COP -- data/heat_pump_conversion.json's COP_SCENARIOS have moved before
    and the key would go stale silently."""
    paybacks = _json("heat_pump_conversion.json")["payback"]
    central = sorted(k for k in paybacks if str(k).startswith("central"))
    if len(central) != 1:
        raise SystemExit(
            "report_tokens: data/heat_pump_conversion.json:payback needs exactly one "
            f"'central_*' COP scenario to quote; found {central}")
    return paybacks[central[0]]


def _heat_pump_cost_basis(ctx):
    """What the furnace install cost is, and is not.

    THE QUALIFYING CLAUSE IS THE ARTIFACT'S OWN, VERBATIM. An earlier version
    paraphrased install_cost.note as "priced on an example system larger than
    this household's own sizing" -- a comparison between the study's example
    and this house that this module never made and cannot make (issue #132,
    review pass 1's sweep: a conclusion asserted without checking the condition
    that makes it true). heat_pump_conversion.py states that comparison itself,
    with the tonnages and the "not quantified" it belongs with, so the note is
    rendered rather than restated."""
    cost = _json("heat_pump_conversion.json")["install_cost"]
    span = cost.get("sensitivity_range_usd") or []
    if len(span) < 2:
        raise SystemExit(
            "report_tokens: HEAT_PUMP_COST_BASIS needs data/heat_pump_conversion.json:"
            f"install_cost.sensitivity_range_usd to span at least two values, got {span!r}")
    note = str(cost.get("note", "")).strip()
    if not note:
        raise SystemExit(
            "report_tokens: HEAT_PUMP_COST_BASIS will not describe an install cost without "
            "data/heat_pump_conversion.json:install_cost.note, which is where the study, "
            "its example system and its own caveats are stated")
    values = _amounts("HEAT_PUMP_COST_BASIS", "the install-cost range the study supports",
                      **{f"bound_{i}_usd": v for i, v in enumerate(span)})
    return f"${min(values):,.0f}–{max(values):,.0f} across the study's own range; {note}"


def _heat_pump_payback(ctx):
    """The furnace payback at the central efficiency scenario, WITH the span
    the other committed scenarios produce.

    The efficiency assumption dominates this figure -- the committed scenarios
    run from about a century to millennia -- so a bare central number reads as
    a precision the model does not have. Both are rendered together, and the
    scenario keys are the generator's own."""
    paybacks = _json("heat_pump_conversion.json")["payback"]
    central = _payback_or_never(
        "HEAT_PUMP_PAYBACK", "the furnace payback at the central efficiency assumption",
        _heat_pump_central_payback()["standalone"],
        _heat_pump_central_payback().get("annual_net_savings_usd"))
    span = [_payback_or_never("HEAT_PUMP_PAYBACK", f"the {k} scenario's furnace payback",
                              paybacks[k]["standalone"],
                              paybacks[k].get("annual_net_savings_usd"))
            for k in sorted(paybacks)]
    repaying = [y for y in span if y is not None]
    never = len(span) - len(repaying)
    head = (f"{central:,.1f} yr at the central efficiency assumption" if central is not None
            else "never repays at the central efficiency assumption")
    if not repaying:
        return f"{head} — and on none of the {len(span)} scenarios modelled"
    tail = (f"{min(repaying):,.1f}–{max(repaying):,.1f} yr across the scenarios modelled"
            if len(repaying) > 1 else f"{repaying[0]:,.1f} yr on the only scenario that repays")
    return f"{head} ({tail}" + (f"; {never} never repay)" if never else ")")


_tok("HPWH_INSTALL_COST", phrase=True, kind="derived",
     get=_gas_or_not_applicable("all_electric_endgame.json",
                                lambda _n: _hpwh_install_cost(None)),
     sources=["data/all_electric_endgame.json:water_heater_conversion.install_cost"])
_tok("HPWH_COST_BASIS", phrase=True, kind="derived",
     get=_gas_or_not_applicable("all_electric_endgame.json",
                                lambda _n: _hpwh_cost_basis(None)),
     sources=["data/all_electric_endgame.json:water_heater_conversion.install_cost.note"])
_tok("HPWH_SHARE_CAVEAT", phrase=True, kind="derived",
     get=_gas_or_not_applicable("all_electric_endgame.json",
                                lambda _n: _hpwh_share_caveat(None)),
     sources=["data/all_electric_endgame.json:water_heater_conversion.not_verified_caveat",
              "data/all_electric_endgame.json:water_heater_conversion."
              "water_heater_share_sensitivity.basis"])
_tok("HPWH_PAYBACK_SENSITIVITY", phrase=True, kind="derived",
     get=_gas_or_not_applicable("all_electric_endgame.json",
                                lambda _n: _hpwh_payback_sensitivity(None)),
     sources=["data/all_electric_endgame.json:water_heater_conversion."
              "water_heater_share_sensitivity.scenarios"])
_tok("HPWH_SAVINGS_BOUND", phrase=True, kind="derived",
     get=_gas_or_not_applicable("all_electric_endgame.json",
                                lambda _n: _hpwh_savings_bound(None)),
     sources=["data/all_electric_endgame.json:water_heater_conversion.upper_bound_caveat",
              "data/all_electric_endgame.json:water_heater_conversion."
              "floor_savings_annual_usd"])
_tok("HEAT_PUMP_COST_BASIS", phrase=True, kind="derived",
     get=_gas_or_not_applicable("heat_pump_conversion.json",
                                lambda _n: _heat_pump_cost_basis(None)),
     sources=["data/heat_pump_conversion.json:install_cost (note, sensitivity_range_usd)"])
_tok("HPWH_PAYBACK", kind="derived",
     get=_gas_or_not_applicable(
         "all_electric_endgame.json",
         lambda _n: (lambda y: _yr1(y) if y is not None
                     else "never repays on this basis — no positive annual saving")(
             _payback_or_never("HPWH_PAYBACK",
                               "how long the water heater takes to repay itself",
                               _wh_headline_payback()["central_install"],
                               _wh_headline_payback().get("annual_net_savings_usd")))),
     sources=["data/all_electric_endgame.json:water_heater_conversion.payback"
              "[headline_uef].central_install.payback_years"])
_tok("HPWH_NET_SAVINGS", dim="$", kind="derived",
     get=_gas_or_not_applicable(
         "all_electric_endgame.json",
         lambda _n: _usd0_signed(_wh_headline_payback()["annual_net_savings_usd"]) + "/yr"),
     sources=["data/all_electric_endgame.json:water_heater_conversion.payback"
              "[headline_uef].annual_net_savings_usd"])
_tok("HEAT_PUMP_INSTALL_COST", dim="$", kind="derived",
     get=_gas_or_not_applicable("heat_pump_conversion.json",
                                lambda node: _usd0(node["standalone_usd"]),
                                "install_cost"),
     sources=["data/heat_pump_conversion.json:install_cost.standalone_usd"])
def _heat_pump_marginal(field):
    """The furnace conversion priced as an UPGRADE AT REPLACEMENT TIME.

    heat_pump_conversion.py carries two install-cost bases and two paybacks:
    `standalone`, which charges the whole system to the decision, and
    `marginal_over_ac_replacement`, which charges only the difference over the
    air-conditioner replacement that was happening anyway. Section 10's own
    recommendation is replace-on-failure -- the second basis is the one that
    prices that recommendation, and only the first was tokenized, so the
    instruction concluded "wait for it to die" while showing the number for
    not waiting (issue #132, /review finding 6)."""
    doc = _json("heat_pump_conversion.json")
    if field == "cost":
        return _usd0(doc["install_cost"]["marginal_over_ac_replacement_usd"])
    node = _heat_pump_central_payback()["marginal_over_ac_replacement"]
    years = _payback_or_never("HEAT_PUMP_MARGINAL_PAYBACK",
                              "the furnace payback as an upgrade at replacement time", node,
                              _heat_pump_central_payback().get("annual_net_savings_usd"))
    return (f"{years:,.1f} yr" if years is not None
            else "never repays even as an upgrade at replacement time")


_tok("HEAT_PUMP_MARGINAL_INSTALL_COST", dim="$", kind="derived",
     get=_gas_or_not_applicable("heat_pump_conversion.json",
                                lambda _n: _heat_pump_marginal("cost")),
     sources=["data/heat_pump_conversion.json:install_cost."
              "marginal_over_ac_replacement_usd"])
_tok("HEAT_PUMP_MARGINAL_PAYBACK", kind="derived",
     get=_gas_or_not_applicable("heat_pump_conversion.json",
                                lambda _n: _heat_pump_marginal("payback")),
     sources=["data/heat_pump_conversion.json:payback[central_*]."
              "marginal_over_ac_replacement.payback_years"])
_tok("HEAT_PUMP_PAYBACK", kind="derived",
     get=_gas_or_not_applicable("heat_pump_conversion.json",
                                lambda _n: _heat_pump_payback(None)),
     sources=["data/heat_pump_conversion.json:payback[*].standalone.payback_years"])


_ENDGAME_STEP_LABEL = {"water_heater": "the water heater", "furnace": "the furnace"}


def _electrification_sequence(ctx):
    """What the record says about the order of the two conversions: the
    installation order is not determined, and which appliance ranks first by
    standalone simple payback.

    The savings are repeated whole-year figures. Which appliance to install
    first depends on the installation dates, a discount rate and an
    objective, and the artifact holds none of them. So this phrase leads with
    the missing order, gives the payback ranking as an annual fact, and
    carries the crossover of that ranking with it."""
    token = "ELECTRIFICATION_SEQUENCE"
    seq = _endgame()["sequencing_and_paybacks"]
    missing = _order_not_determined(token, seq, "sequencing_and_paybacks")
    rob = seq.get("share_robustness")
    if not isinstance(rob, dict):
        raise SystemExit(
            f"report_tokens: {token} will not publish a payback ranking without "
            "data/all_electric_endgame.json:sequencing_and_paybacks.share_robustness, the "
            "check that artifact runs on whether the ranking survives its own unverified "
            "water-heater-share assumption")
    steps = _annual_steps(token, seq)
    scenarios, furnace_pb = _share_scenarios(token, rob, steps["furnace"]["recorded"])
    cross = _crossover_sentences(token, rob, scenarios, furnace_pb)
    ranking = seq.get("standalone_payback_ranking")
    inf = float("inf")
    if all(steps[s]["years"] == inf for s in steps):
        ranked = "Neither appliance has a standalone payback on this basis"
    else:
        if not (isinstance(ranking, list) and sorted(ranking) == sorted(_ENDGAME_STEP_LABEL)
                # The step listed first has the shorter standalone payback.
                and steps[ranking[0]]["years"] <= steps[ranking[1]]["years"]):
            raise SystemExit(
                f"report_tokens: {token} states which appliance has the shorter standalone "
                "payback. data/all_electric_endgame.json:sequencing_and_paybacks records the "
                f"ranking {ranking!r} beside standalone paybacks "
                f"{ {s: steps[s]['recorded'] for s in steps} }, which contradict each other")
        first, last = (_ENDGAME_STEP_LABEL[s] for s in ranking)
        ranked = f"By standalone simple payback {first} ranks ahead of {last}"
    return (f"the preferred installation order is not determined, because the record lacks "
            f"{missing}. {ranked}, on an unverified water-heater-share assumption; that is "
            f"an annual comparison. On that ranking, {cross}")


def _electrification_combined_payback(ctx):
    combined = _endgame()["sequencing_and_paybacks"]["complete_transition_payback"]
    years = _payback_or_never("ELECTRIFICATION_COMBINED_PAYBACK",
                              "how long the whole transition takes to repay itself",
                              combined, combined.get("combined_annual_net_savings_usd"))
    cost, = _amounts("ELECTRIFICATION_COMBINED_PAYBACK",
                     "what the whole transition costs to install",
                     combined_install_usd=combined["combined_install_usd"])
    if years is None:
        return (f"never repays the ${cost:,.0f} of installed cost — no positive annual "
                "saving on this basis")
    return f"{years:,.1f} yr on ${cost:,.0f} of installed cost"


def _electrification_incentives(ctx):
    """What the committed incentive research found for the ELECTRIFICATION
    appliances, with the date it was verified attached.

    Deliberately NOT the same fact as {{INCENTIVE_STATUS}}, which is still a
    KNOWN_GAPS token: that one is about STORAGE, and no committed artifact
    records today's federal residential storage-credit status. This one reads
    heat_pump_conversion.json's own incentives block, which does carry a
    dollar figure, a verified_date and its sources."""
    inc = _json("heat_pump_conversion.json")["incentives"]
    usd, = _amounts("ELECTRIFICATION_INCENTIVES",
                    "what electrification incentives this household can claim",
                    incentive_usd=inc["usd"])
    when = inc.get("verified_date")
    if not when:
        raise SystemExit(
            "report_tokens: data/heat_pump_conversion.json:incentives has no "
            "verified_date -- an incentive figure with no as-of date is not something "
            "this report may publish (CLAUDE.md section 0)")
    return f"${usd:,.0f} (verified {when})"


_tok("ELECTRIFICATION_SEQUENCE", phrase=True, kind="derived",
     get=_gas_or_not_applicable("all_electric_endgame.json",
                                lambda _n: _electrification_sequence(None)),
     sources=["data/all_electric_endgame.json:sequencing_and_paybacks.installation_order",
              "data/all_electric_endgame.json:sequencing_and_paybacks."
              "standalone_payback_ranking",
              "data/all_electric_endgame.json:sequencing_and_paybacks.share_robustness"])
_tok("ELECTRIFICATION_COMBINED_PAYBACK", phrase=True, kind="derived",
     get=_gas_or_not_applicable("all_electric_endgame.json",
                                lambda _n: _electrification_combined_payback(None)),
     sources=["data/all_electric_endgame.json:sequencing_and_paybacks."
              "complete_transition_payback"])
def _electrification_meter_removal_caveat(ctx):
    """Why "the whole transition" is not a confirmed gas-meter removal.

    all_electric_endgame states, beside the combined payback, that neither
    payback represents a confirmed meter removal while a possible third gas end
    use remains unpriced. s10#4 publishes that payback as the cost of going
    all-electric, so the caveat has to travel with it (issue #132, /review
    finding 9's ancestor walk). Rendered verbatim, for HEAT_PUMP_COST_BASIS's
    reason: the artifact states the gap and this module cannot."""
    caveat = str(_endgame()["sequencing_and_paybacks"].get(
        "third_end_use_caveat", "")).strip()
    if not caveat:
        raise SystemExit(
            "report_tokens: ELECTRIFICATION_METER_REMOVAL_CAVEAT will not publish a "
            "whole-transition payback without data/all_electric_endgame.json:"
            "sequencing_and_paybacks.third_end_use_caveat, which states what that "
            "payback does and does not establish")
    return caveat


_tok("ELECTRIFICATION_METER_REMOVAL_CAVEAT", kind="derived",
     get=_gas_or_not_applicable("all_electric_endgame.json",
                                lambda _n: _electrification_meter_removal_caveat(None)),
     sources=["data/all_electric_endgame.json:sequencing_and_paybacks."
              "third_end_use_caveat"])
_tok("ELECTRIFICATION_INCENTIVES", phrase=True, kind="derived",
     get=_gas_or_not_applicable("heat_pump_conversion.json",
                                lambda _n: _electrification_incentives(None)),
     sources=["data/heat_pump_conversion.json:incentives"])


# ---- cleaning cadence (section 12) -----------------------------------------
def _cleaning_cadence():
    """data/extra_results.json's optimal-cadence model, keyed by soiling rate.

    The keys ARE the modeled soiling rates in %/month (TECHNICAL.md section
    3.11), so the bracket this token names is read off the artifact's own keys
    rather than assumed to match SOILING_RATE_RANGE's -- that token brackets
    two scenarios in data/soiling_results.json, a different pair of estimates,
    and asserting the two brackets are the same would be a cross-artifact claim
    nothing here checks."""
    cad = _json("extra_results.json")["cleaning"]
    if not cad:
        raise SystemExit("report_tokens: data/extra_results.json:cleaning is empty -- "
                          "there is no cadence model to quote")
    return cad, sorted(cad, key=lambda k: float(k))


def _cleaning_best_month(ctx):
    """When one cleaning a year should happen.

    The three soiling rates are DIFFERENT SCENARIOS of the same model, so
    disagreement between them is an expected outcome and not a contradiction:
    when they agree the answer is one date, and when they do not, every
    scenario's own answer is named. Nothing refuses on their disagreement."""
    cad, keys = _cleaning_cadence()
    picks = [str(cad[k]["best1"]) for k in keys]
    if len(set(picks)) == 1:
        return f"{picks[0]}, at every soiling rate modelled"
    return " · ".join(f"{k}%/month: {p}" for k, p in zip(keys, picks))


def _cleaning_value_range(token, field, tail):
    cad, keys = _cleaning_cadence()
    values = _amounts(token, "what a cleaning is worth at each modelled soiling rate",
                      **{f"soiling_{k.replace('.', '_')}_pct_per_month": cad[k][field]
                         for k in keys})
    lo, hi = min(values), max(values)
    return (f"${lo:,.0f}–{hi:,.0f}/yr across the {float(keys[0]):g}–{float(keys[-1]):g}"
            f"%/month soiling bracket{tail}")


_SOP_SEASON_LABEL = {"S": "summer", "W": "winter"}


def _midday_marginal_value_range(ctx):
    """What a marginal midday kWh is actually worth, as the RANGE it is.

    s12#5's caveat used to compare the cadence model's pricing against
    {{SUPER_OFF_PEAK_RATE}} -- rates.allin("S", "sop"), the SUMMER SUPER-OFF-PEAK
    IMPORT rate -- and called it "what a marginal midday kWh earns" (issue #132,
    review pass 2). Three things are wrong with that comparator and only the
    direction of the conclusion survives them:

      * recovered midday production that is EXPORTED earns the export credit,
        not an import rate it never offsets;
      * the token is summer-only, and the winter cells differ;
      * self-consumed and exported energy are two different readings, so the
        answer is a span, not a point.

    So all four super-off-peak cells are read from the canonical rates module
    -- both seasons, both sides -- and the span between them is the answer.
    WHICH END IS WHICH IS COMPUTED, not assumed: nothing here asserts that the
    export credit is the lower one, because that is exactly the shape of
    assertion the previous pass spent its findings on. rates.py rather than
    extra_results.json's frozen price_map copy, for CLAUDE.md section 9's
    single-rates-module rule -- the copy is itself cross-checked against these
    same calls by quiet_night_floor.py."""
    readings = []
    for season in sorted(_SOP_SEASON_LABEL):
        label = _SOP_SEASON_LABEL[season]
        readings.append((f"{label} export credit", R.credit(season, "sop")))
        readings.append((f"{label} super-off-peak import", R.allin(season, "sop")))
    values = _quantities(
        "MIDDAY_MARGINAL_VALUE_RANGE", "what a marginal midday kWh is worth",
        **{f"cell_{i}": v for i, (_lab, v) in enumerate(readings)})
    priced = sorted(zip(values, (lab for lab, _v in readings)))
    (lo, lo_label), (hi, hi_label) = priced[0], priced[-1]
    if lo == hi:
        return (f"{_cents1(lo)}/kWh — every super-off-peak cell, import-offset and "
                "export-credit, prices the same in both seasons")
    return (f"{_cents1(lo)}–{_cents1(hi)}/kWh — {lo_label} at the low end, "
            f"{hi_label} at the high end")


_tok("MIDDAY_MARGINAL_VALUE_RANGE", phrase=True, kind="derived", get=_midday_marginal_value_range,
     sources=["analysis/rates.py: allin(season, 'sop') and credit(season, 'sop') "
              "for both seasons -- the four super-off-peak price-map cells"])
_tok("CLEANING_BEST_MONTH", kind="derived", get=_cleaning_best_month,
     sources=["data/extra_results.json:cleaning[*].best1"])
_tok("CLEANING_SINGLE_VALUE_RANGE", phrase=True, kind="derived",
     get=lambda ctx: _cleaning_value_range("CLEANING_SINGLE_VALUE_RANGE", "save1", ""),
     sources=["data/extra_results.json:cleaning[*].save1"])
_tok("CLEANING_SECOND_MARGINAL_RANGE", phrase=True, kind="derived",
     get=lambda ctx: _cleaning_value_range("CLEANING_SECOND_MARGINAL_RANGE", "marginal2nd",
                                           ", for the second cleaning of the year"),
     sources=["data/extra_results.json:cleaning[*].marginal2nd"])


# ---- the measured TOU spread, per season (section 13) ----------------------
_NOT_DETERMINED_VERDICT = "not determined"


def _spread_season(token, season):
    ds = _json("tou_spread.json")["delivery_spread"]
    if season not in ds:
        raise SystemExit(f"report_tokens: data/tou_spread.json:delivery_spread has no "
                          f"{season!r} season for {token} to report")
    return ds[season]


def _spread_corpus(token, season, s):
    """As much of the corpus line as the artifact actually carries.

    tou_spread._fit_spread has THREE exits and only the last one is fully
    populated: a season with fewer than three paired observations returns
    {"n", "verdict"} alone, and one whose fit is undefined returns {"n",
    "n_independent", "verdict"}. Both are ordinary outcomes on a short bill
    corpus -- exactly the household most likely to be reading this report for
    the first time -- so the fields are reported when present and skipped when
    not, rather than being read unconditionally and aborting the whole run on a
    KeyError."""
    parts = []
    for key, unit in (("n", "priced observations"),
                      ("n_independent", "distinct spread levels"),
                      ("span_days", "days")):
        if s.get(key) is None:
            continue
        value, = _quantities(token, f"how much rate history the {season} spread rests on",
                             **{key: s[key]})
        parts.append(f"{value:,.0f} {unit}")
    return ", ".join(parts)


def _spread_trend(token, season):
    """Either the surviving trend or the artifact's own "not determined", with
    the reason it publishes for it.

    tou_spread.py writes `verdict` as a machine-readable field precisely so a
    consumer does not have to re-derive the adequacy rules, and CLAUDE.md
    section 0 makes "not determined" a required answer rather than a hole to
    fill -- so this token renders it, reason and corpus and all.

    THE VERDICT IS MATCHED BY PREFIX, NOT BY EQUALITY. _fit_spread's two
    degenerate exits write "not determined -- fewer than 3 paired observations"
    and "not determined -- fit undefined on N independent level(s)": both ARE
    the not-determined answer and carry their reason inside the verdict string,
    and an equality test sent them down the branch that reads
    escalation_pct_yr, which those exits do not write (issue #132, adversarial
    pass 2's sweep). Likewise not_determined_because can legitimately come back
    empty -- tou_spread's own battery block defaults it -- so an absent reason
    is reported as absent rather than raised on."""
    s = _spread_season(token, season)
    verdict = str(s.get("verdict", "")).strip()
    if not verdict:
        raise SystemExit(
            f"report_tokens: {token} has no verdict to report -- "
            f"data/tou_spread.json:delivery_spread.{season} states none, and this "
            "sentence is that verdict")
    corpus = _spread_corpus(token, season, s)
    if verdict.lower().startswith(_NOT_DETERMINED_VERDICT):
        # The reason lives in not_determined_because when the fit ran, and
        # inside the verdict string itself on the degenerate exits.
        because = [str(b) for b in (s.get("not_determined_because") or [])]
        inline = verdict[len(_NOT_DETERMINED_VERDICT):].lstrip(" -–—:").strip()
        if inline:
            because.insert(0, inline)
        head = f"not determined ({corpus})" if corpus else "not determined"
        return f"{head} — {'; '.join(because)}" if because else head
    pct, = _figures(token, f"the {season} spread trend",
                    escalation_pct_yr=s["escalation_pct_yr"])
    lo, hi = _figures(token, f"the {season} spread trend's interval",
                      ci_low_pct_yr=s["escalation_ci95_pct_yr"][0],
                      ci_high_pct_yr=s["escalation_ci95_pct_yr"][1])
    # r2 is None when the ln-fit has no variance to explain -- tou_spread
    # writes the null itself. That is a missing statistic, not a broken one, so
    # the clause naming it is dropped rather than the whole trend refused.
    r2 = s.get("r2")
    fit = f", r² {_figures(token, f'the {season} fit quality', r2=r2)[0]:.3f}" \
        if r2 is not None else ""
    tail = f"; {corpus}" if corpus else ""
    return f"{pct:+,.2f}%/yr (95% CI {lo:+,.2f} to {hi:+,.2f}%/yr{fit}{tail})"


_tok("SPREAD_TREND_SUMMER", phrase=True, kind="derived",
     get=lambda ctx: _spread_trend("SPREAD_TREND_SUMMER", "summer"),
     sources=["data/tou_spread.json:delivery_spread.summer"])
_tok("SPREAD_TREND_WINTER", phrase=True, kind="derived",
     get=lambda ctx: _spread_trend("SPREAD_TREND_WINTER", "winter"),
     sources=["data/tou_spread.json:delivery_spread.winter"])


def _battery_on_measured_spread(ctx):
    """The battery re-run on the MEASURED spread, per season.

    The uniform ladder section 13's own table prints is
    battery_dispatch_policies.json's; tou_spread.py recomputes the same ladder
    from the same seed saving, which makes those two the SAME QUANTITY
    INDEPENDENTLY COMPUTED -- but nothing in this token renders both, so there
    is no comparison to gate on. What it renders is the per-season re-run,
    which on a corpus whose spread trend is not determined is itself not
    determined, and says so with the artifact's own reason."""
    batt = _json("tou_spread.json")["battery"]
    per = batt.get("per_period") or {}
    if not per:
        raise SystemExit("report_tokens: data/tou_spread.json:battery.per_period is "
                          "empty -- there is no per-season re-run to report")
    parts = []
    for season in sorted(per):
        block = per[season]
        verdict = str(block.get("verdict", "")).strip()
        if verdict.lower().startswith(_NOT_DETERMINED_VERDICT):
            # `because` can legitimately arrive empty: tou_spread builds it
            # from a list of suppression reasons that can all be suppressed in
            # turn, and its own reader defaults it rather than requiring it.
            because = [str(b) for b in (block.get("because") or [])]
            parts.append(f"{season}: not determined"
                         + (f" — {'; '.join(because)}" if because else ""))
            continue
        npv, = _figures("BATTERY_ON_MEASURED_SPREAD",
                        f"the {season} re-run's net present value", npv10=block["npv10"])
        # A NULL PAYBACK IS THE ANSWER, NOT A MISSING ONE. tou_spread._payback
        # returns payback_yr None when a narrowing spread leaves the battery
        # unrecovered inside its fifteen-year horizon, and the generator's own
        # comment calls that "a real result, not an error ... the one verdict it
        # most needs to be able to report". Refusing it withheld the entire
        # report from the household whose battery does not pay back -- the
        # household the answer matters most to (issue #132, adversarial pass 2).
        # The ten-year NPV is present and meaningful in that case and is still
        # reported; only a payback that is neither null nor a finite number is
        # a refusal, and that one comes from _figures below.
        # The null must be WRITTEN: a record with the field removed is not the
        # "does not repay" result (issue #321, review 3 finding 8).
        if "payback_yr" not in block:
            raise SystemExit(
                "report_tokens: BATTERY_ON_MEASURED_SPREAD needs payback_yr for the "
                f"{season} re-run in data/tou_spread.json:battery.per_period, and the "
                "record has no such field. A missing field is not a 'does not repay' "
                "result; regenerate it with analysis/tou_spread.py")
        years = block["payback_yr"]
        if years is None:
            parts.append(f"{season}: does not repay within the model horizon, "
                         f"{_usd0_plus(npv)} over ten years")
            continue
        years, = _figures("BATTERY_ON_MEASURED_SPREAD",
                          f"the {season} re-run's payback", payback_yr=years)
        parts.append(f"{season}: {years:,.1f} yr payback, {_usd0_plus(npv)} over ten years")
    return " · ".join(parts)


_tok("BATTERY_ON_MEASURED_SPREAD", phrase=True, kind="derived", get=_battery_on_measured_spread,
     sources=["data/tou_spread.json:battery.per_period"])
_tok("SPREAD_BATTERY_SEED_SAVING", dim="$", kind="derived",
     get=lambda ctx: _usd0_signed(_json("tou_spread.json")["battery"]
                                  ["seed_year1_saving_usd"]) + "/yr",
     sources=["data/tou_spread.json:battery.seed_year1_saving_usd"])


# ---- the quiet-night floor, decomposed (section 13) ------------------------
# A year of nights. A leap year's 366 clears it too, which is right: the gate
# asks whether the corpus covers a year, not whether it is exactly 365 long.
# BOTH ENDS, and this is the whole point of the pair (issue #132, review pass 1,
# finding 1): the first version tested only `nights >= 365`, so a two-year
# corpus rendered 730 nights of energy as "18,046 kWh/yr" -- an annual unit on
# roughly double a year, which is a worse error than the short-corpus case it
# was written to catch, because the number is inflated rather than reduced.
# A gate on a range tests the range.
_FULL_YEAR_NIGHTS = (365, 366)
# floor_kw_priced is round(median_kw, 4) in quiet_night_floor.py; half of the
# last retained decimal is the whole slack that derivation introduces.
_FOUR_DECIMAL_ROUNDING = 0.00005 + 1e-12

# THE SIZE THE ASSURANCE CLAUSE IS SOLD ON (issue #140, adversarial pass 2,
# finding 1). "Close enough to say the monthly-netting treatment is not where
# a material error would be hiding" is a claim about MAGNITUDE, so it needs a
# magnitude to be checked against -- stated here, once, rather than implied by
# an f-string that renders the assurance whatever the two totals turn out to
# be. Below the threshold the sentence is earned; at or above it the same
# formula prints the divergence and says the report does not settle it.
#
# 2% of the re-bill total, because the artifact already quantifies the one
# limitation this sentence implicitly ranks itself below:
# pricing.floor_assumption_violations.usd_dropped_at_export_rate is the energy
# the constant-floor split cannot account for and DROPS ($85.52 against a
# $3,196/yr re-bill on this household -- 2.7%). Netting is "not where a
# material error would be hiding" exactly while the netting gap stays under
# the limitation the artifact does own up to; past that, netting would be the
# LARGER of the two and the sentence would be false. 2 is the round figure
# below 2.7. Today's gap is 1.2%.
_NETTING_MATERIALITY_PCT = 2.0

# quiet_night_floor.py writes gap_usd as round(a - b, 2) and gap_pct as
# round(100 * gap_usd / b, 2). Half of the last retained place is the slack in
# each. gap_pct carries a second term as well -- it is built on the ALREADY
# ROUNDED gap_usd, so a recomputation straight from the two totals can differ
# by what half a cent is worth as a percentage of b (about 0.0002 points on
# this household, and smaller as b grows). The caller adds that term rather
# than padding this one, so neither tolerance hides the other's arithmetic.
_CENT_ROUNDING = 0.005 + 1e-9
_PERCENTAGE_POINT_ROUNDING = 0.005 + 1e-9


def _night_floor_coverage():
    """(covers_a_year, nights, why) for the quiet-night corpus.

    A COUNT IS NOT A WINDOW. nights_total is only how many dated rows the run
    produced, so on its own it cannot tell one complete year from 365 dates
    scattered across three (review pass 1's second half of finding 1). The
    artifact does carry the window: night_floor.daily_series is one row per
    date, so its first and last give a real span, and comparing that span to
    the row count says whether the record is also gapless.

    Complete therefore means all three: the span is one calendar year, the
    count matches the span (no holes), and the count is itself a year.

    AND WHERE THERE ARE NO DATES, THE ANSWER IS NO (issue #174). The first
    version fell back to the bare count when daily_series was absent, empty,
    null, or carried nothing parseable, accepting 365 as a year on its own --
    which is the inference the paragraph above says is unavailable, made in
    the one situation where nothing else is left to check it against. A
    fallback to a count is the span check not running, not a weaker span
    check. So a corpus with no dated record fails closed: it is reported at
    the size it really is, and it does not get to call that size a year.

    NOT A REFUSAL, per the design constraint issue #140 recorded. All six
    callers were written with a window branch, so each has an honest sentence
    for a corpus that is not a year, and the `why` returned here is written to
    read inside it: "... across the 365 nights measured, with no dated record
    of which nights they were". The report still ships; only the annual unit
    goes.

    AND IT COSTS NO ORDINARY HOUSEHOLD ITS YEAR, checked against the generator
    rather than assumed. quiet_night_floor.night_floor_series() builds
    daily_series by grouping the export on calendar date and writes every
    group as a row carrying an ISO `date`, then sets nights_total to len() of
    that same list -- so the count and the dated record are the SAME LIST
    counted two ways, unique by construction, and a household whose meter
    really did run a contiguous year always clears this. Losing the dates
    while keeping the count takes an artifact this generator did not write."""
    nf = _night_floor()
    nights, = _quantities("NIGHT_FLOOR_COVERAGE", "how many nights the corpus holds",
                          nights_total=nf["nights_total"])
    nights = int(nights)
    lo, hi = _FULL_YEAR_NIGHTS
    dates = []
    for row in (nf.get("daily_series") or []):
        try:
            dates.append(dt.date.fromisoformat(str(row["date"])))
        except (KeyError, TypeError, ValueError):
            continue
    if not dates:
        return False, nights, "with no dated record of which nights they were"
    span = (max(dates) - min(dates)).days + 1
    if not lo <= span <= hi:
        return False, nights, ("spanning more than a full year" if span > hi
                               else "spanning less than a full year")
    if nights != span or len(set(dates)) != span:
        return False, nights, f"with gaps across a {span}-day window"
    if not lo <= nights <= hi:
        return False, nights, ("more than a full year" if nights > hi
                               else "less than a full year")
    return True, nights, ""


_NIGHT_FLOOR_ARTIFACT = "quiet_night_floor.json"

# THE UNIT AND THE ADJECTIVE, NOT THE NOUN. "/yr", "/year", "per year" and
# every word starting "annual" are how a figure claims a year. The bare word
# "year" is not on this list and must not be: _night_floor_coverage's own
# `why` strings say "less than a full year" and "more than a full year", and
# a sentence that reports the window it actually measured is the CORRECT
# rendering -- the thing this guard exists to leave alone.
_ANNUAL_CLAIM = re.compile(r"/yr\b|/year\b|\bper year\b|\bannual", re.IGNORECASE)


def _forbid_unearned_annual_unit(name, rendered):
    """No token may publish an annual claim off quiet_night_floor.json without
    passing _night_floor_coverage. Structural, not per-call.

    WHY THIS EXISTS AT ALL (issue #140, adversarial pass 3). Four tokens were
    taught the coverage gate one review finding at a time -- NIGHT_FLOOR_
    ANNUAL_KWH, then NIGHT_FLOOR_ANNUAL_COST, then SEC9_TEASER and PHANTOM_
    METHOD_DISCREPANCY -- and each round's sweep missed the next one, because
    every one of them is an INDEPENDENT f-string that happens to type "/yr".
    A fifth (NIGHT_FLOOR_SENSITIVITY_PER_100W) and a sixth (NIGHT_FLOOR_
    PRICING_BASIS, which claims the year in a word rather than a unit) were
    still bypassing it when this was written. The pattern is not "these
    tokens were careless"; it is that nothing in the module could tell a
    correct annual unit from an unearned one, so correctness had to be
    retyped at every exit and could only ever be checked by eye.
    So the check moved to the one place every token leaves through.

    IT GATES ON THE READ, NOT THE DECLARATION -- see _reads. A token added
    later that reads this artifact and writes "/yr" is caught whether or not
    it names the artifact in `sources` and whether or not anyone remembers
    this gate exists, which is the whole point.

    AND IT REFUSES, where the six tokens above render their own window. That
    difference is deliberate. A token whose author wrote the window branch
    has an honest sentence to fall back on and must never be withheld over a
    label (the correction issue #132 made). A token that has NOT been written
    for a partial corpus has no honest rendering available at all: the only
    two options are a false annual figure or a named stop, and the stop names
    the token, the corpus and the gate to route it through. It cannot fire on
    a household whose corpus really is a year, which is every household this
    check is not about.

    THE COST OF ITS BREADTH, STATED. It tests the whole rendered string, so a
    future token that reads this artifact for one fact and prints an annual
    figure from a DIFFERENT artifact would be refused on a partial night-floor
    corpus even though its own figure was sound. That is the trade taken
    knowingly: the false positive costs one named refusal and one line of
    routing, and the false negative it prevents is a published number that is
    wrong by however far the corpus falls short of a year."""
    if _NIGHT_FLOOR_ARTIFACT not in _reads:
        return
    if not isinstance(rendered, str) or not _ANNUAL_CLAIM.search(rendered):
        return
    covers, nights, why = _night_floor_coverage()
    if covers:
        return
    raise SystemExit(
        f"report_tokens: {name} renders an annual claim from "
        f"data/{_NIGHT_FLOOR_ARTIFACT}, whose corpus holds {nights:,.0f} nights, "
        f"{why} -- every figure this module takes off that artifact is summed or "
        f"scaled over the interval series the run was given, so its annual unit has "
        f"to be earned through _night_floor_coverage() the way NIGHT_FLOOR_ANNUAL_KWH "
        f"and NIGHT_FLOOR_ANNUAL_COST earn theirs, and this sentence has not earned "
        f"it: {rendered}")


def _night_floor():
    return _json(_NIGHT_FLOOR_ARTIFACT)["night_floor"]


def _night_floor_pricing():
    return _json("quiet_night_floor.json")["pricing"]


def _night_floor_sample(ctx):
    nf = _night_floor()
    quiet, total = _quantities(
        "NIGHT_FLOOR_SAMPLE", "how many nights the floor is measured on",
        quiet_nights=nf["quiet_nights"], nights_total=nf["nights_total"])
    _claim("NIGHT_FLOOR_SAMPLE", "what share of nights were excluded",
           SUPPORTED if total > 0 else NOT_DETERMINED,
           f"data/quiet_night_floor.json:night_floor.nights_total is {total!r}, which is "
           "not a year of nights a sample can be taken from")
    return (f"{quiet:,.0f} of {total:,.0f} nights "
            f"({(total - quiet) / total * 100:.1f}% excluded for a high-power interval)")


def _night_floor_annual_kwh(ctx):
    """The floor's implied annual energy, on the artifact's OWN stated method.

    quiet_night_floor.py prices the measured floor as a CONSTANT across every
    hour of the year (pricing.floor_kw_basis says so in as many words), so the
    implied energy is that constant times the hours it was applied to.

    THE RATE IS THE ONE THE PRICING USED, NOT A PARALLEL READ OF THE SAME
    FIELD. pricing.floor_kw_priced is literally round(night_floor.median_kw, 4)
    in the generator -- ONE DERIVED FROM THE OTHER, so they are compared within
    that rounding and the priced value is what this figure is built on. Reading
    median_kw instead would have let the kWh figure and the $ figure beside it
    drift apart silently if the generator ever priced something else.

    AND THE /yr LABEL IS EARNED, NOT ASSUMED (issue #132, adversarial pass 3).
    The previous version annualized as nights_total x 24 and called the result
    "/yr". nights_total is only the count of dates present in the series, so a
    partial or gappy corpus produced a SMALLER number still wearing an annual
    unit -- understating the load and contradicting the 8,760-hour basis the
    artifact declares. The arithmetic is unchanged where the corpus really does
    cover a year (365 x 24 = 8,760, which is exactly the artifact's stated
    basis); where it does not, the figure is reported over the window it
    actually measures and says so, rather than being refused. A refusal here
    would withhold the whole report over a label, which is the failure the
    previous pass corrected."""
    nf = _night_floor()
    priced = _json("quiet_night_floor.json")["pricing"]["floor_kw_priced"]
    covers, nights, why = _night_floor_coverage()
    kw, median = _quantities(
        "NIGHT_FLOOR_ANNUAL_KWH", "how much energy the always-on floor draws",
        floor_kw_priced=priced, median_kw=nf["median_kw"])
    _require_derived(
        "NIGHT_FLOOR_ANNUAL_KWH", "which floor the annual energy is built on",
        median, kw, _FOUR_DECIMAL_ROUNDING,
        f"data/quiet_night_floor.json prices {kw!r} kW while night_floor.median_kw is "
        f"{median!r} kW -- the energy figure and the cost figure beside it would be "
        "built on different floors")
    kwh = kw * nights * 24
    return (f"{kwh:,.0f} kWh/yr" if covers
            else f"{kwh:,.0f} kWh across the {nights:,.0f} nights measured, {why}")


def _night_floor_annual_cost(ctx):
    """Both committed pricings of the same floor, side by side.

    They are the SAME QUANTITY INDEPENDENTLY COMPUTED -- a price-map
    multiplication and a full re-bill of a counterfactual load series -- and
    the artifact's own `reconciliation` block already explains the gap between
    them (a PCIA effect on kWh left in still-net-positive buckets). So both are
    printed and NEITHER gates the other: an artifact that has already
    reconciled its two methods to a stated cause is not evidence of a
    contradiction, and refusing on their difference would withhold the section
    over the very disagreement the generator documents.

    EVERY SECTION THAT PRICES THIS LOAD NOW RESOLVES THROUGH HERE (issue
    #140). Two other figures for this same physical load exist --
    extra_results.json:phantom, which has no generator at all, and
    deep_results.json:phantom, which states that load's energy but no longer
    prices it at all (issue #172 deleted a hardcoded flat $0.20/kWh field
    rather than reprice it: what this artifact prices is its OWN estimate of
    that load, read off an independently designed per-NIGHT rule rather than
    deep_results' per-INTERVAL one -- two closely matching but separate
    measurements of one physical load, the same phenomenon, not one load
    priced twice -- so a reprice there would put a third number on one load)
    -- and neither backs a published number any
    more; SEC9_TEASER's own comment states the evidence for that. They are
    labelled as superseded workpapers in TECHNICAL.md sections 3.5 and 3.11,
    which is where CLAUDE.md puts method lineage, so a reader who finds one in
    the archive can see it is not the live figure.

    THE SAME COVERAGE GATE AS THE kWh FIGURE, for the same reason: both
    pricing methods sum over the interval series the run was given, so on a
    short corpus their totals are window totals and "/yr" would be a claim
    neither of them makes."""
    pricing = _json("quiet_night_floor.json")["pricing"]
    covers, nights, why = _night_floor_coverage()
    a, b = _amounts("NIGHT_FLOOR_ANNUAL_COST", "what the always-on floor costs",
                    price_map_usd=pricing["method_a_price_map"]["total_usd"],
                    rebill_usd=pricing["method_b_rebill"]["total_usd"])
    if covers:
        return f"${a:,.0f}/yr by the price map · ${b:,.0f}/yr by a full re-bill"
    return (f"${a:,.0f} by the price map · ${b:,.0f} by a full re-bill, across the "
            f"{nights:,.0f} nights measured, {why}")


# ---------------------------------------------------------------------------
# EACH CLAUSE OF THE PUBLISHED SCOPE SENTENCE, BESIDE THE TERM IN THE
# ARTIFACT'S OWN STATEMENT THAT CARRIES IT (issue #140, /review finding 3).
#
# PHANTOM_METHOD_DISCREPANCY publishes a compression of
# pricing.reconciliation.scope_of_agreement, and the check in front of it
# asked only whether that field was non-blank. Deletion was therefore guarded
# and DRIFT was not -- and drift is the likelier failure: if the two methods
# stop sharing rates.py, or stop starting from the identical _split_floor
# allocation, or the agreement stops being limited to the netting treatment,
# the presence check still passes and the report keeps publishing a scope
# claim the artifact no longer makes.
#
# The relationship, in the terms _require_derived's preamble requires before
# any two artifact facts are set against each other, is SAME QUANTITY,
# INDEPENDENTLY WRITTEN -- one statement about scope, rendered twice: once by
# quiet_night_floor.py into the artifact, once by the f-string below into the
# report. A disagreement IS a contradiction, so it refuses.
#
# TRACED TO THE GENERATOR, per that same preamble, and this is what keeps
# finding 1's failure from repeating here: quiet_night_floor.py writes
# scope_of_agreement as a FIXED LITERAL in its reconciliation block, not as
# anything computed from a household's meter. No household can fail this
# check by having different data; only an edit to the generator can, which is
# exactly the drift it exists to catch.
#
# WHAT IT DOES NOT COVER, stated rather than implied. It tests the terms each
# published clause rests on, not the whole statement, so a rewrite that keeps
# all three terms while adding a fourth limitation around them passes. The
# docstring claims no more than that.
_SCOPE_CLAUSES = (
    ("both methods split the floor out of the meter the same way", "_split_floor"),
    ("take every rate from the same module", "rates.py"),
    ("neither one checks the other's rates or its constant-floor model", "netting"),
)


def _phantom_method_discrepancy(ctx):
    """The two live pricings of this one load, and how far apart they land.

    WHAT THIS TOKEN NOW COMPARES, AND WHY THAT CHANGED (issue #140). It used
    to set section 9's figure against section 13's, because the two sections
    priced the same overnight load out of two different artifacts. They no
    longer do: every section resolves the floor through the NIGHT_FLOOR_*
    formulas above, all of them reading quiet_night_floor.json. The name still
    describes what is measured here -- the discrepancy between the two METHODS
    that price the phantom floor -- but the two methods are now method (a),
    per-interval multiplication against the price map, and method (b), a full
    monthly NEM re-bill of the counterfactual year.

    CLAUDE.md section 0 requires exactly this and nothing less: two live
    methods run on the same data, reconciled explicitly and quantified, which
    is also the one thing section 9 forbids being read as process narrative
    (both figures are current; neither supersedes the other).

    IT REPORTS THE SCOPE OF THE AGREEMENT, NOT JUST ITS SIZE. Both methods
    start from the identical _split_floor allocation and take every rate
    constant from the same rates.py, so their closeness says the netting and
    aggregation treatment is not where a material error lives -- and says
    nothing about the rate constants (an error there is inherited by both) or
    about the constant-floor allocation itself, whose own limitation
    quiet_night_floor.py quantifies separately. The artifact states that scope
    in pricing.reconciliation.scope_of_agreement, and this token refuses to
    render an agreement claim at all if that statement is dropped OR if it
    stops making the claims the sentence below compresses -- see
    _SCOPE_CLAUSES, which pins each published clause to the term in the
    artifact's own statement that carries it, and which states exactly what
    that check does and does not cover.

    THE GAP IS RECOMPUTED FROM THE TWO TOTALS, NOT READ (issue #140,
    adversarial pass 2, finding 1). The first version of this formula read
    method (a)'s total, method (b)'s total and the artifact's precomputed
    gap_usd/gap_pct as three INDEPENDENT facts, and then rendered assurance
    about their closeness unconditionally. A stale or half-regenerated
    artifact would therefore print two materially divergent totals beside an
    obsolete "1.2% apart" and an explicit promise to the reader that no
    material netting error exists -- the published assurance and the published
    figures disagreeing inside one sentence. So the gap this token prints is
    the difference between the two totals it also prints, and the artifact's
    own fields are demoted to a CHECK on that arithmetic: they are compared to
    the recomputation within the rounding quiet_night_floor.py applies to
    each, and an artifact whose stated gap does not match its own totals is
    refused by name rather than resolved in either field's favour.

    THE ASSURANCE IS CONDITIONAL, THE FIGURES ARE NOT. The "not where a
    material error would be hiding" clause renders only while the recomputed
    gap is inside _NETTING_MATERIALITY_PCT, which states the threshold and why
    that number. Past it, the same formula publishes both totals and the
    distance between them and says the report does not settle which is right.
    A refusal would be wrong here: a household regenerating this artifact can
    legitimately land on a wider gap, and it must still get a report -- what
    it must not get is a sentence promising the gap is small while printing
    one that is not. Nothing gates on the two agreeing for the reason the
    artifact gives: it has already decomposed the gap to its cause (PCIA
    priced differently inside buckets whose net sign does not change).

    THE ANNUAL UNIT IS THE COVERAGE GATE'S, NOT THIS FORMULA'S (finding 2 of
    the same pass). Both totals are sums over the interval series the run was
    given, exactly as in NIGHT_FLOOR_ANNUAL_COST, so "/yr" is earned through
    _night_floor_coverage or it is not written at all -- otherwise a
    regenerated partial corpus published a correctly window-qualified kWh
    figure beside falsely annualized dollars in the same sentence."""
    pricing = _night_floor_pricing()
    rec = pricing.get("reconciliation") or {}
    scope = str(rec.get("scope_of_agreement", "")).strip()
    if not scope:
        raise SystemExit(
            "report_tokens: PHANTOM_METHOD_DISCREPANCY will not state that two pricing "
            "methods agree without data/quiet_night_floor.json:pricing.reconciliation."
            "scope_of_agreement, the artifact's own statement of what their agreement "
            "does and does not validate")
    unsupported = [(clause, term) for clause, term in _SCOPE_CLAUSES
                   if term.lower() not in scope.lower()]
    if unsupported:
        raise SystemExit(
            "report_tokens: PHANTOM_METHOD_DISCREPANCY will not publish a scope claim "
            "data/quiet_night_floor.json:pricing.reconciliation.scope_of_agreement no "
            "longer makes -- this sentence's clause(s) "
            + "; ".join(f"{clause!r} (rests on {term!r})" for clause, term in unsupported)
            + f" have lost their support in that statement: {scope}")
    covers, nights, why = _night_floor_coverage()
    a, b = _amounts("PHANTOM_METHOD_DISCREPANCY", "what each method prices the floor at",
                    price_map_usd=pricing["method_a_price_map"]["total_usd"],
                    rebill_usd=pricing["method_b_rebill"]["total_usd"])
    _claim("PHANTOM_METHOD_DISCREPANCY", "how far apart the two methods are",
           SUPPORTED if b > 0 else NOT_DETERMINED,
           f"the re-bill total is ${b!r}, which cannot be a base for a percentage")
    gap_usd = a - b
    gap_pct = 100.0 * gap_usd / b
    stated_usd, stated_pct = _figures(
        "PHANTOM_METHOD_DISCREPANCY", "how far apart the two pricings land",
        gap_usd=rec.get("gap_usd"), gap_pct=rec.get("gap_pct"))
    _require_derived(
        "PHANTOM_METHOD_DISCREPANCY", "how far apart the two pricings land",
        gap_usd, stated_usd, _CENT_ROUNDING,
        f"data/quiet_night_floor.json:pricing.reconciliation.gap_usd states "
        f"{stated_usd!r} while the same artifact's two totals (${a!r} and ${b!r}) are "
        f"{gap_usd:,.2f} apart -- the reconciliation does not describe the figures "
        "beside it, so neither reading of the gap can be published")
    _require_derived(
        "PHANTOM_METHOD_DISCREPANCY", "how far apart the two pricings land",
        gap_pct, stated_pct, _PERCENTAGE_POINT_ROUNDING + 100.0 * _CENT_ROUNDING / b,
        f"data/quiet_night_floor.json:pricing.reconciliation.gap_pct states "
        f"{stated_pct!r}% while the same artifact's two totals (${a!r} and ${b!r}) are "
        f"{gap_pct:.2f}% apart -- the reconciliation does not describe the figures "
        "beside it, so neither reading of the gap can be published")
    per_year = "/yr" if covers else ""
    totals = (f"the price map makes it ${a:,.0f}/yr and a full NEM re-bill ${b:,.0f}/yr"
              if covers else
              f"across the {nights:,.0f} nights measured, {why}, the price map makes it "
              f"${a:,.0f} and a full NEM re-bill ${b:,.0f}")
    verdict = (" — close enough to say the monthly-netting treatment is not where a "
               "material error would be hiding, and no more than that: "
               if abs(gap_pct) < _NETTING_MATERIALITY_PCT else
               f" — past the {_NETTING_MATERIALITY_PCT:.0f}% this reconciliation treats "
               "as small, so this report does not settle which of the two is right: ")
    return (f"{totals}, ${abs(gap_usd):,.0f}{per_year} or {abs(gap_pct):.1f}% apart"
            f"{verdict}both methods split the floor out of the meter "
            "the same way and take every rate from the same module, so neither one checks "
            "the other's rates or its constant-floor model")


_tok("PHANTOM_METHOD_DISCREPANCY", phrase=True, kind="derived", get=_phantom_method_discrepancy,
     sources=["data/quiet_night_floor.json:pricing.method_a_price_map.total_usd",
              "data/quiet_night_floor.json:pricing.method_b_rebill.total_usd",
              "data/quiet_night_floor.json:pricing.reconciliation "
              "(gap_usd, gap_pct, scope_of_agreement)"])


def _night_floor_seasonality(ctx):
    nf = _night_floor()
    monthly = nf.get("monthly_median_kw") or {}
    if not monthly:
        raise SystemExit("report_tokens: data/quiet_night_floor.json:night_floor."
                          "monthly_median_kw is empty -- there is no seasonality to state")
    values = _quantities("NIGHT_FLOOR_SEASONALITY", "how the floor moves through the year",
                         **{f"month_{m}_kw": v for m, v in sorted(monthly.items(), key=str)})
    keys = [m for m, _v in sorted(monthly.items(), key=str)]
    pairs = sorted(zip(values, keys), key=lambda vk: (vk[0], str(vk[1])))
    lo_kw, lo_m = pairs[0]
    hi_kw, hi_m = pairs[-1]
    return (f"{lo_kw:,.2f} kW in {_MONTH_ABBR[int(lo_m)]} to "
            f"{hi_kw:,.2f} kW in {_MONTH_ABBR[int(hi_m)]}")


def _night_floor_pricing_basis(ctx):
    """The assumption both annual figures rest on, and its own label.

    NIGHT_FLOOR_ANNUAL_KWH and NIGHT_FLOOR_ANNUAL_COST extend a floor MEASURED
    in a four-hour overnight window across every hour of the year.
    quiet_night_floor.py labels that step "modeled", not measured, in
    confidence_labels.pricing -- and section 13's own heading pill for this
    subsection reads `measured`, which is true of the floor and not of the
    year built from it. Its floor_assumption_violations block adds the
    direction of the resulting error, which is the part a reader needs: the
    shortfall is DROPPED rather than credited, so the annual figures are
    conservative by roughly that amount rather than inflated by it.

    AND THE WORD "ANNUAL" IS A FIGURE HERE, NOT A FRAME (issue #140,
    adversarial pass 3). usd_dropped_at_export_rate is summed over the
    interval series the run was given, exactly as both pricing methods are,
    so on a partial corpus it is a window total -- and this sentence's job is
    to say what the figures BESIDE it rest on, which on that corpus is no
    longer a year. There is no "/yr" to drop, so the unqualified claim was
    the word itself: "leaving the annual figures conservative by about $86"
    beside two window-qualified figures describes a report that does not
    exist. The gate is _night_floor_coverage, the same one those figures
    pass through; the method clause moves with it, because "applied as a
    constant across every hour of the year" is what the pricing did only
    where the run really held a year of hours."""
    doc = _json("quiet_night_floor.json")
    label = str(doc.get("confidence_labels", {}).get("pricing", "")).strip()
    if not label:
        raise SystemExit(
            "report_tokens: NIGHT_FLOOR_PRICING_BASIS will not publish an annual figure "
            "without data/quiet_night_floor.json:confidence_labels.pricing, the label that "
            "artifact puts on extending a four-hour measurement across the year")
    violations = doc["pricing"]["floor_assumption_violations"]
    dropped, = _amounts("NIGHT_FLOOR_PRICING_BASIS",
                        "how much the constant-floor assumption drops rather than credits",
                        usd_dropped_at_export_rate=violations["usd_dropped_at_export_rate"])
    kind = label.split("--")[0].strip().rstrip(":").strip() or "modeled"
    covers, nights, why = _night_floor_coverage()
    if covers:
        return (f"{kind}, not measured: the floor is measured in a four-hour overnight window "
                "and then applied as a constant across every hour of the year — where that "
                f"assumption exceeds what the meter can account for, the shortfall is dropped "
                f"rather than credited, leaving the annual figures conservative by about "
                f"${dropped:,.0f}")
    return (f"{kind}, not measured: the floor is measured in a four-hour overnight window "
            "and then applied as a constant across every hour the run priced — where that "
            f"assumption exceeds what the meter can account for, the shortfall is dropped "
            f"rather than credited, leaving those figures conservative by about "
            f"${dropped:,.0f} across the {nights:,.0f} nights measured, {why}")


_tok("NIGHT_FLOOR_PRICING_BASIS", phrase=True, kind="derived", get=_night_floor_pricing_basis,
     sources=["data/quiet_night_floor.json:confidence_labels.pricing",
              "data/quiet_night_floor.json:pricing.floor_assumption_violations"])
_tok("NIGHT_FLOOR_MEDIAN", kind="derived",
     get=lambda ctx: _measured("NIGHT_FLOOR_MEDIAN", "the quiet-night floor",
                               "kW", ",.2f", median_kw=_night_floor()["median_kw"]),
     sources=["data/quiet_night_floor.json:night_floor.median_kw"])
_tok("NIGHT_FLOOR_SPREAD", kind="derived",
     get=lambda ctx: "%s kW (p10) to %s kW (p90)" % tuple(
         f"{v:,.2f}" for v in _quantities(
             "NIGHT_FLOOR_SPREAD", "how much the quiet-night floor varies",
             p10_kw=_night_floor()["p10_kw"], p90_kw=_night_floor()["p90_kw"])),
     sources=["data/quiet_night_floor.json:night_floor (p10_kw, p90_kw)"])
_tok("NIGHT_FLOOR_SAMPLE", phrase=True, kind="derived", get=_night_floor_sample,
     sources=["data/quiet_night_floor.json:night_floor (quiet_nights, nights_total)"])
_tok("NIGHT_FLOOR_ANNUAL_KWH", kind="derived", get=_night_floor_annual_kwh,
     sources=["data/quiet_night_floor.json:night_floor (median_kw, nights_total)",
              "data/quiet_night_floor.json:pricing.floor_kw_basis (the constant-load method)"])
_tok("NIGHT_FLOOR_ANNUAL_COST", phrase=True, kind="derived", get=_night_floor_annual_cost,
     sources=["data/quiet_night_floor.json:pricing.method_a_price_map.total_usd",
              "data/quiet_night_floor.json:pricing.method_b_rebill.total_usd"])
_tok("NIGHT_FLOOR_CYCLING", kind="derived",
     get=lambda ctx: _measured(
         "NIGHT_FLOOR_CYCLING", "how much the floor cycles within a night", "kW", ",.2f",
         cycling_within_night_std_kw_median=_night_floor()
         ["cycling_within_night_std_kw_median"]),
     sources=["data/quiet_night_floor.json:night_floor."
              "cycling_within_night_std_kw_median"])
_tok("NIGHT_FLOOR_SEASONALITY", kind="derived", get=_night_floor_seasonality,
     sources=["data/quiet_night_floor.json:night_floor.monthly_median_kw"])


# The slack in reproducing night_floor.median_kw from night_floor.daily_series.
# quiet_night_floor.night_floor_series() rounds each NIGHT's median to four
# decimals on its way into the series, but takes the summary median over the
# UNROUNDED values and rounds that once at the end. So the reproduction below
# can miss by one four-decimal rounding on the summary, one on each of the two
# values an even-length sample averages, and one more where two nights that
# differ by less than a rounding step change places in the sort. Three of them,
# and no more; the forgeries this guards against move the floor by thousands of
# times as much.
_NIGHTLY_MEDIAN_ROUNDING = 3 * _FOUR_DECIMAL_ROUNDING


def _night_floor_sensitivity(ctx):
    """What a watt off the floor is worth -- the one recoverable figure this
    repo can actually measure.

    HOW MUCH OF A FLOOR IS REMOVABLE IS NOT A METERED QUANTITY. Nothing in
    this archive can say which appliance behind the floor could be switched
    off, so a "realistic recoverable $/yr" is an opinion wearing a figure's
    clothes (CLAUDE.md section 0). What IS computed, by re-billing the whole
    year at 100 W steps, is the RATE: what each 100 W removed returns. A
    reader can multiply that by whatever they find on a plug meter; the report
    does not do the multiplication for them.

    THE RATE AT THIS FLOOR IS THE FIRST RUNG (issue #173). The ladder's axis
    is reduction_w, WATTS REMOVED from the measured floor, and every rung is
    the whole year re-billed with that many watts taken out. The rate a
    household at this floor gets back for its next 100 W is therefore the
    SMALLEST rung, the first 100 W off the floor as it stands -- not a rung
    chosen by how big the floor happens to be. The artifact publishes that
    rung in usd_per_100w_at_current_floor as a reduction_w plus its value.

    THE GUARD THIS REPLACED COMPARED TWO DIFFERENT AXES (issue #140, /review
    finding 1; corrected by issue #173). It read floor_w_used off the artifact
    and tested it against night_floor.median_kw with a half-step tolerance,
    with an extra branch for a floor "outside the ladder" that degraded the
    wording to name the ladder's bottom or top end. Every line of that is a
    REMOVAL measured against a LEVEL. The two quantities are both watts and
    neither one is the other: 1,030 W of measured floor does not mean the
    household should be quoted the rung that removes 1,030 W, and a floor
    "above the top of the ladder" is not a reading at the ladder's top end,
    it is a floor with more rungs available than were re-billed. The guard
    made the wrong figure the passing one, so a corrected artifact quoting the
    100 W rung failed the nearness test and refused the whole report -- the
    third instance of the shape _require_derived's preamble names, a guard
    asserting a relationship between two artifact fields without reading the
    generator that writes both.

    SO THE CHECKS BELOW STAY ON ONE AXIS. Four of them, three on the ladder's
    own axis and one comparing a removal to a level on purpose:
      * the published value_usd IS the marginal of the step at the published
        reduction_w (issue #173, acceptance criterion 5) -- the sentence
        quotes the ladder's own number rather than a second copy of it;
      * the published reduction_w IS the ladder's smallest rung, which is
        what "at the current floor" means;
      * every step's exceeds_measured_floor flag agrees with the arithmetic
        comparison the flag names, reduction_w > measured_floor_w. That is
        the deliberate removal-against-level test, and it is the only honest
        version of that comparison: it asks whether the floor holds the watts
        the rung wants to remove, which is a real physical question;
      * the ladder's TWO COLUMNS agree with each other -- each step's
        marginal_usd_per_100w is the difference between successive
        annual_savings_usd values, which is how sensitivity_per_100w computes
        it (`marginal = savings - prev_savings`, both columns then rounded to
        the cent). Without this the columns were independent text: an
        adversarial artifact tripled every annual_savings_usd and left the
        marginals alone, and every check above still reported SUPPORTED. The
        tolerance is one cent because each column is rounded separately, so
        two rungs of the measured ladder (400 W and 900 W) differ from the
        unrounded delta by exactly that -- the same slack
        test_quiet_night_floor.py applies to the same pair of columns.

    A RUNG ABOVE THE FLOOR DEGRADES THE WORDING, IT DOES NOT REFUSE. Where
    the smallest rung already asks for more watts than the floor holds -- a
    30 W floor on a 100 W ladder -- the rate is still real, the ladder was
    genuinely re-billed there, but quiet_night_floor._split_floor clamps each
    interval's reduction to metered import and drops the remainder, so the
    rung delivers less than it asks. The sentence says so and the report still
    ships, for the reason issue #140 recorded: an ordinary household must not
    be refused a report by a check about the shape of its own floor.

    SUCH A FLOOR REACHES NO RUNG, so the generator writes no
    marginal_range.reachable block for it at all rather than one its own
    exceeds_measured_floor flags contradict. This formula reads that block
    only inside the branch where the steps themselves say a rung is reachable,
    so an absent or null reachable is never dereferenced, and the wording
    degrades from the same test either way -- the steps, not the range. Where
    the steps DO report a reachable rung the block is mandatory: its two ends
    and its through_reduction_w go through _amounts and _quantities, which
    refuse a missing one instead of printing it.

    AND measured_floor_w IS CHECKED AGAINST night_floor.median_kw (issue
    #173, adversarial pass). This comparison used to be left out, on the
    preamble's rule that a relationship between two artifact fields may not be
    asserted until the generator that writes both has been read. THE GENERATOR
    HAS NOW BEEN READ, and it establishes the relationship in a single line at
    the top of quiet_night_floor.sensitivity_per_100w:

        measured_floor_w = int(round(floor_kw_measured * 1000))

    with main() passing night_floor.median_kw (already rounded to four
    decimals) as floor_kw_measured. The two fields are therefore one number
    written twice at two scales, and the derivation between them is exact, so
    the check is _require_derived at zero tolerance rather than a nearness
    test. The preamble's rule is satisfied here, not waived.

    LEAVING IT UNCHECKED WAS THE HOLE, not caution. measured_floor_w is what
    decides which rungs count as reachable, and every other check above reads
    it rather than testing it. An adversarial artifact moved the floor from
    1,030 W to 1,200 W and rebuilt the exceeds_measured_floor flags and
    marginal_range.reachable to agree with the new value: every guard reported
    SUPPORTED, and the sentence published the FULL ladder's minimum -- the
    figure depressed by _split_floor's clamping, which the reachable spread
    exists to keep out of the prose -- as the rate this household can reach. A
    forged floor of 50 W was the same hole pointing the other way, degrading
    the wording of a household whose floor is fine. Both are refusals now.

    AND CHECKING measured_floor_w ALONE WAS STILL NOT ENOUGH, because the
    field it was checked against was itself forgeable (issue #173, adversarial
    pass 2). night_floor.median_kw is a summary the same artifact carries, so
    an artifact that moved BOTH -- median_kw to 1.2 kW and measured_floor_w to
    1,200 W, with the exceeds_measured_floor flags and marginal_range.reachable
    rebuilt to agree -- satisfied every check above and published the full
    ladder's clamping-diluted minimum as this household's reachable rate: the
    exact outcome the guard was added to stop. A chain of checks is only as
    good as its last link, and the last link was a summary a forger can move in
    lockstep with everything derived from it. Two other tokens read the same
    summary and were bypassed the same way -- NIGHT_FLOOR_ANNUAL_KWH ties
    pricing.floor_kw_priced to median_kw (main() line
    `"floor_kw_priced": round(floor_kw, 4)` over line
    `floor_kw = night_stats["median_kw"]`, so that pair is exact and is
    already asserted there, which is why this formula does not assert it a
    second time), and the forged artifact moved floor_kw_priced too.

    SO THE CHAIN NOW TERMINATES AT THE PER-NIGHT SERIES, which is data rather
    than a summary. night_floor_series() walks the 1-5am group of every
    calendar date, writes `median_kw: None` on the nights the high-demand gate
    excludes and `round(that night's median import power, 4)` on the rest, and
    collects the UNROUNDED value of each kept night; the summary is the median
    of exactly that collection. Reading the generator (this module's standing
    rule, not waived) gives three checks with no summary between them and the
    nights:
      * daily_series carries at least one usable per-night median_kw, and every
        one of them is a finite number;
      * the count of non-null nightly medians IS night_floor.quiet_nights --
        the same loop writes the null and increments the count, so a series
        with nights added or removed contradicts its own sample size;
      * night_floor.median_kw IS the median of those non-null values, within
        _NIGHTLY_MEDIAN_ROUNDING. The three published summaries all reproduce
        this way on the measured artifact (median 1.03, p10 0.822, p90 1.36);
        only the median is checked here, because only the median is what
        measured_floor_w is derived from.
    The three-field forgery now refuses at the median: 1.2 kW against 1.03 kW
    reproduced from 43 nights.

    THE THREE RUN ONLY WHERE THERE IS A SERIES TO RUN THEM AGAINST, and that
    is a boundary rather than a hole. Issue #174 records the design constraint
    that an artifact whose daily_series is absent, empty or null must still
    render this sentence: the six figures that read this artifact each have a
    window branch written for exactly that state, and refusing here would take
    the whole report away over a container. The compensating control is
    already in place and is not optional -- _night_floor_coverage reads the
    window off the same series, so the same three shapes strip every annual
    unit from every one of those six figures and force each to state the
    corpus it really has and why it is not a year. An artifact with no series
    therefore cannot carry an unanchored floor quietly; it announces its own
    state in six places. What it CANNOT do is keep the dates (and so the
    annual unit) while emptying the medians: a series with rows and no usable
    median_kw is refused above, and the generator never writes one, because a
    corpus with no quiet night has no median to summarise in the first place.

    WHAT THIS STILL DOES NOT PROVE, stated rather than chased. An artifact
    whose daily_series is itself rewritten -- every night's median_kw moved so
    that their median really is the forged summary -- passes all three checks,
    because at that point the artifact is internally consistent and nothing in
    this repo re-derives the series from the interval data. That is the
    boundary of a consistency guard: it can insist the published summaries
    follow from the published data, and it cannot insist the published data
    came from the meter. Re-deriving the series belongs to the regeneration
    gate (CLAUDE.md section 9, which rebuilds the artifact from usage.csv and
    diffs it byte for byte), not to a prose formula.

    THE SENTENCE ALSO STOPPED CLAIMING THE RANGE IS FULLY SUPPLIED (issue
    #173). The reachable branch used to close "across the first N W, which is
    all an M W floor has to give up" -- a delivery claim, and a wrong one: the
    artifact's own per-rung marginal_delivery_ratio runs from 0.9999 at the
    first rung down to 0.9259 at the 1,000 W rung on the measured year, so
    every rung of that range delivers less energy than it asks for and the
    marginal falls mainly for that reason. The extent clause now names how deep
    the floor reaches and says what each successive 100 W delivers. The clause
    is EARNED, not asserted: it is read off the reachable rungs' own
    marginal_delivery_ratio values, which go through _quantities first, and it
    appears only where the LARGEST of them is under one -- the clause says
    EVERY successive slice falls short, so the test is the best rung, not the
    worst. A household whose reachable rungs are delivered in full gets the
    extent without the caveat, which is the true sentence for that artifact.
    marginal_range.reachable's own min_marginal_delivery_ratio is deliberately
    NOT tested here: this sentence does not print it, and a check on a field a
    formula does not read is a refusal a maintainer cannot act on from the
    sentence in front of them. quiet_night_floor's own suite owns that field.

    AND THE LADDER IS NOT A STRAIGHT LINE, which is the difference between a
    rate and a multiplier. The artifact says so in linearity_note; this token
    does not quote that note, it recomputes the same argument from the
    ladder's own marginal_usd_per_100w column and checks marginal_range
    against the recomputation before printing it. The spread it prints is the
    REACHABLE one -- the rungs at or below the measured floor -- because the
    rungs above it are clamped, so the bottom of the full ladder is a
    clamping artifact and not tariff curvature, and quoting it would blame the
    tariff for the model's own truncation. Same shape as
    DEGRADATION_WEATHER_CAVEAT rebuilding clearsky_note's argument out of the
    numbers beside it.

    AND THE LADDER HAS TO BE A LADDER (issue #140, /review findings 4). Two
    degenerate shapes reached prose through arithmetic rather than through a
    refusal: an empty steps list raised ValueError out of min()/max(), which
    resolve_token's catch-all turns into a generic "failed to resolve", and
    two steps sharing a reduction_w collapsed to ONE key in the comprehension
    below, so the published spread silently narrowed instead of reporting the
    collision. Both are named refusals now, in this module's own style, for
    _forbid_unearned_annual_unit's reason one level up: a guard that reports
    a generic exception is a guard a maintainer cannot route.

    AND THE RATE IS A RATE PER YEAR ONLY WHERE THERE IS A YEAR (issue #140,
    adversarial pass 3). Every figure in this sentence -- the rate at the
    floor and both ends of the ladder it is read off -- comes from
    sensitivity_per_100w.steps, and quiet_night_floor.sensitivity_per_100w()
    builds each step by re-billing the interval series THE RUN WAS GIVEN
    (br.bill(f0) - br.bill(f2)) and writing the difference as
    annual_savings_usd. On a corpus that is not a year that difference is a
    window saving, and the field's own name is the trap: this formula used to
    append "/yr" unconditionally, so a partial corpus published a
    part-year saving as a per-year rate in sections 9 and 13 -- the same
    defect the same pass fixed in SEC9_TEASER, PHANTOM_METHOD_DISCREPANCY,
    NIGHT_FLOOR_ANNUAL_KWH and NIGHT_FLOOR_ANNUAL_COST, at the one exit that
    sweep missed. So the unit comes from _night_floor_coverage, like theirs.

    AND THE SPREAD'S TWO ENDS CARRY THE WINDOW THEMSELVES (issue #140,
    /review finding 5). They used to be left bare on the argument that the
    window was stated "immediately before them" -- it was not: on a partial
    corpus the window clause sits about forty words and a full clause earlier,
    with the step and the multiplier caveat between, and a bare dollar range
    carries no "/yr" for _ANNUAL_CLAIM to catch. That is exactly the defect
    class the structural guard exists for, at the one exit the regex cannot
    see, so the endpoints are qualified where they appear rather than
    justified from a distance."""
    sens = _json("quiet_night_floor.json")["sensitivity_per_100w"]
    steps = sens.get("steps") or []
    _claim("NIGHT_FLOOR_SENSITIVITY_PER_100W",
           "how far the rate moves along the ladder",
           SUPPORTED if steps else NOT_DETERMINED,
           "data/quiet_night_floor.json:sensitivity_per_100w.steps is empty -- there is no "
           "re-billed ladder to read a rate off, no range for that rate to move across, and "
           "no first rung to price the next 100 W at")
    rungs = [s["reduction_w"] for s in steps]
    repeated = sorted({w for w in rungs if rungs.count(w) > 1})
    _claim("NIGHT_FLOOR_SENSITIVITY_PER_100W",
           "how far the rate moves along the ladder",
           SUPPORTED if not repeated else NOT_DETERMINED,
           f"data/quiet_night_floor.json:sensitivity_per_100w.steps repeats reduction_w "
           f"{repeated} -- two marginals at one reduction cannot both be the marginal there, "
           "and collapsing them would narrow the published spread instead of saying so")
    ladder = sorted(rungs)
    gaps = [b - a for a, b in zip(ladder, ladder[1:])]
    spacing = min(gaps) if gaps else ladder[0]
    _claim("NIGHT_FLOOR_SENSITIVITY_PER_100W",
           "how far apart the ladder's rungs sit",
           SUPPORTED if spacing > 0 else NOT_DETERMINED,
           f"data/quiet_night_floor.json:sensitivity_per_100w.steps gives a rung spacing of "
           f"{spacing!r} W, which is no ladder at all -- there is no step for the first 100 W "
           "off the floor to be read from")
    at_floor = sens.get("usd_per_100w_at_current_floor") or {}
    per_100w, = _amounts("NIGHT_FLOOR_SENSITIVITY_PER_100W",
                         "what removing 100 W of the floor returns",
                         value_usd=at_floor.get("value_usd"))
    published_w, floor_w = _quantities(
        "NIGHT_FLOOR_SENSITIVITY_PER_100W", "which removal the published rate prices",
        reduction_w=at_floor.get("reduction_w"),
        measured_floor_w=sens.get("measured_floor_w"))
    median_kw, = _quantities(
        "NIGHT_FLOOR_SENSITIVITY_PER_100W", "which floor the ladder was measured against",
        night_floor_median_kw=_night_floor().get("median_kw"))
    series = _night_floor().get("daily_series")
    if isinstance(series, list) and series:
        nightly = [r.get("median_kw") for r in series
                   if isinstance(r, dict) and r.get("median_kw") is not None]
        _claim("NIGHT_FLOOR_SENSITIVITY_PER_100W",
               "which nights the floor was measured on",
               SUPPORTED if nightly and _finite(*nightly) else NOT_DETERMINED,
               f"data/quiet_night_floor.json:night_floor.daily_series carries "
               f"{len(series):,.0f} nights and {len(nightly):,.0f} usable median_kw readings "
               "between them -- night_floor_series nulls the excluded nights and takes the "
               "floor over the rest, so a series of nothing but nulls is a floor no night "
               "of this corpus measured")
        quiet_nights, = _quantities(
            "NIGHT_FLOOR_SENSITIVITY_PER_100W", "which nights the floor was measured on",
            night_floor_quiet_nights=_night_floor().get("quiet_nights"))
        _claim("NIGHT_FLOOR_SENSITIVITY_PER_100W",
               "which nights the floor was measured on",
               SUPPORTED if len(nightly) == quiet_nights else NOT_DETERMINED,
               f"night_floor.quiet_nights says {quiet_nights:,.0f} while daily_series "
               f"carries {len(nightly):,.0f} nights with a median_kw -- one loop writes the "
               "null and counts the rest, so a series and a count that disagree cannot both "
               "describe the sample the floor was taken over")
        ordered = sorted(nightly)
        mid = len(ordered) // 2
        from_series = (ordered[mid] if len(ordered) % 2
                       else (ordered[mid - 1] + ordered[mid]) / 2.0)
        _require_derived(
            "NIGHT_FLOOR_SENSITIVITY_PER_100W",
            "which floor the ladder was measured against",
            from_series, median_kw, _NIGHTLY_MEDIAN_ROUNDING,
            f"data/quiet_night_floor.json:night_floor.median_kw publishes {median_kw!r} kW "
            f"while the median of the {len(nightly):,.0f} non-null daily_series median_kw "
            f"values is {from_series!r} kW -- night_floor_series takes that median over "
            "exactly those nights, so a summary its own per-night series does not reproduce "
            "is a floor no night of this corpus measured")
    from_median_w = int(round(median_kw * 1000))
    _require_derived(
        "NIGHT_FLOOR_SENSITIVITY_PER_100W", "which floor the ladder was measured against",
        from_median_w, floor_w, 0,
        f"data/quiet_night_floor.json:sensitivity_per_100w.measured_floor_w says "
        f"{floor_w:,.0f} W while night_floor.median_kw is {median_kw!r} kW, which "
        f"quiet_night_floor.sensitivity_per_100w writes as int(round(median_kw * 1000)) = "
        f"{from_median_w:,.0f} W -- the floor decides which rungs are reachable, so a floor "
        "the run did not measure would publish a spread this household cannot reach")
    marginal_at = {s["reduction_w"]: s["marginal_usd_per_100w"] for s in steps}
    priced = marginal_at.get(published_w)
    _claim("NIGHT_FLOOR_SENSITIVITY_PER_100W",
           "what a household at THIS floor gets back per 100 W",
           SUPPORTED if _finite(priced) and abs(priced - per_100w) <= 0.005
           else NOT_DETERMINED,
           (f"usd_per_100w_at_current_floor prices a {published_w:,.0f} W removal, but the "
            f"ladder has no {published_w:,.0f} W rung whose marginal that could be"
            if priced is None else
            f"usd_per_100w_at_current_floor publishes ${per_100w:,.2f} at a "
            f"{published_w:,.0f} W removal while the ladder's own marginal there is "
            f"{priced!r} -- the sentence must quote the ladder, not a second copy of it"))
    smallest = ladder[0]
    _claim("NIGHT_FLOOR_SENSITIVITY_PER_100W",
           "that the published rate is the first 100 W off the floor",
           SUPPORTED if published_w == smallest else NOT_DETERMINED,
           f"usd_per_100w_at_current_floor prices a {published_w:,.0f} W removal while the "
           f"ladder's smallest rung is {smallest:,.0f} W -- the rate at the floor as it "
           "stands is the first step off it, and a bigger removal prices watts that are only "
           "there until the earlier rungs have taken them")
    mismatched = []
    for s in steps:
        want = float(s["reduction_w"]) > floor_w
        got = s.get("exceeds_measured_floor")
        if not isinstance(got, bool) or got != want:
            mismatched.append((s["reduction_w"], got))
    _claim("NIGHT_FLOOR_SENSITIVITY_PER_100W",
           "which rungs ask for more watts than the floor holds",
           SUPPORTED if not mismatched else NOT_DETERMINED,
           f"against a measured floor of {floor_w:,.0f} W the steps flag "
           f"{[(f'{w:,.0f} W', g) for w, g in mismatched]} -- a rung above the floor is "
           "clamped by _split_floor and delivers less than it asks, so the flag decides "
           "which part of the ladder may be quoted as a spread at all")
    all_marginals = _quantities(
        "NIGHT_FLOOR_SENSITIVITY_PER_100W", "how far the rate moves along the ladder",
        **{f"step_{s['reduction_w']}_w": s["marginal_usd_per_100w"] for s in steps})
    # A cumulative saving can legitimately sit either side of zero, so the
    # column is only required to be FINITE here; the marginals above already
    # carry _quantities' non-negative test.
    cumulative = _figures(
        "NIGHT_FLOOR_SENSITIVITY_PER_100W", "how the ladder's two columns agree",
        **{f"step_{s['reduction_w']}_w_savings": s.get("annual_savings_usd") for s in steps})
    cent = 0.01 + 1e-9   # each column is rounded to the cent separately
    drift, running = [], 0.0
    for step, marginal, total in zip(steps, all_marginals, cumulative):
        delta = round(total - running, 2)
        if abs(marginal - delta) > cent:
            drift.append((step["reduction_w"], marginal, delta))
        running = total
    _claim("NIGHT_FLOOR_SENSITIVITY_PER_100W", "how the ladder's two columns agree",
           SUPPORTED if not drift else NOT_DETERMINED,
           "data/quiet_night_floor.json:sensitivity_per_100w.steps contradict themselves at "
           + "; ".join(f"{w:,.0f} W, where marginal_usd_per_100w is ${m:,.2f} but the step in "
                       f"annual_savings_usd is ${d:,.2f}" for w, m, d in drift)
           + " -- the marginal column IS the difference between successive annual_savings_usd "
             "values in the generator, so one column edited on its own leaves the other one "
             "saying otherwise, and the sentence quotes both")
    rng = sens.get("marginal_range") or {}
    full = rng.get("full_ladder") or {}
    full_lo, full_hi = _amounts(
        "NIGHT_FLOOR_SENSITIVITY_PER_100W", "the ladder's full spread",
        full_ladder_min_usd=full.get("min_usd"), full_ladder_max_usd=full.get("max_usd"))
    _claim("NIGHT_FLOOR_SENSITIVITY_PER_100W", "the ladder's full spread",
           SUPPORTED if abs(min(all_marginals) - full_lo) <= 0.005
           and abs(max(all_marginals) - full_hi) <= 0.005 else NOT_DETERMINED,
           f"marginal_range.full_ladder publishes ${full_lo:,.2f} to ${full_hi:,.2f} while "
           f"the steps themselves run ${min(all_marginals):,.2f} to "
           f"${max(all_marginals):,.2f}")
    reachable = [s for s in steps if not s["exceeds_measured_floor"]]
    if reachable:
        rch = rng.get("reachable") or {}
        lo, hi = _amounts(
            "NIGHT_FLOOR_SENSITIVITY_PER_100W",
            "how far the rate moves across the part of the ladder this floor can reach",
            reachable_min_usd=rch.get("min_usd"), reachable_max_usd=rch.get("max_usd"))
        through, = _quantities(
            "NIGHT_FLOOR_SENSITIVITY_PER_100W",
            "how far up the ladder this floor can reach",
            through_reduction_w=rch.get("through_reduction_w"))
        seen = [s["marginal_usd_per_100w"] for s in reachable]
        top = max(s["reduction_w"] for s in reachable)
        _claim("NIGHT_FLOOR_SENSITIVITY_PER_100W",
               "how far the rate moves across the part of the ladder this floor can reach",
               SUPPORTED if abs(min(seen) - lo) <= 0.005 and abs(max(seen) - hi) <= 0.005
               and through == top else NOT_DETERMINED,
               f"marginal_range.reachable publishes ${lo:,.2f} to ${hi:,.2f} through "
               f"{through:,.0f} W while the rungs at or below the {floor_w:,.0f} W floor run "
               f"${min(seen):,.2f} to ${max(seen):,.2f} through {top:,.0f} W")
        ratios = _quantities(
            "NIGHT_FLOOR_SENSITIVITY_PER_100W",
            "how much of each 100 W the re-billing took off the meter",
            **{f"step_{s['reduction_w']}_w_delivery": s.get("marginal_delivery_ratio")
               for s in reachable})
        short_delivery = max(ratios) < 1.0
    covers, nights, why = _night_floor_coverage()
    rate = (f"about ${per_100w:,.0f}/yr" if covers else
            f"about ${per_100w:,.0f} across the {nights:,.0f} nights measured, {why},")
    if reachable:
        span_lo, span_hi = lo, hi
        read_off = (f"the first {published_w:,.0f} W off the {floor_w:,.0f} W floor as "
                    "measured")
        near = "a rate at this floor"
        extent = (f"across the first {through:,.0f} W, as deep as a {floor_w:,.0f} W floor "
                  "reaches")
        if short_delivery:
            extent += (", with each successive 100 W delivering less measured energy than "
                       "it asks for")
    else:
        span_lo, span_hi = full_lo, full_hi
        read_off = (f"the ladder's smallest step, {published_w:,.0f} W, which already asks "
                    f"for more than the {floor_w:,.0f} W this floor holds, so the re-billing "
                    "gave back only what was there")
        near = "a rate at the ladder's smallest step"
        extent = "across the whole re-billed ladder, every rung of it above this floor"
    spread = (f"the same ladder's marginal runs from ${span_lo:,.0f} to ${span_hi:,.0f} per "
              f"100 W {extent}" if covers else
              f"the same ladder's marginal runs from ${span_lo:,.0f} to ${span_hi:,.0f} per "
              f"100 W over those same {nights:,.0f} nights, {extent}")
    # "for every 100 W taken off it" used to open this sentence. That is
    # multiplier phrasing welded to the ladder's HIGHEST rung: the first 100 W
    # is the best 100 W, so quoting its rate per every 100 W overstates every
    # slice after it, and the sentence's own later clause said the opposite.
    # The lead now names the rung it prices, the way section 9 words it.
    return (f"{rate} for {read_off} — and it is {near} rather than a multiplier for any "
            f"amount removed, since {spread}")


_tok("NIGHT_FLOOR_SENSITIVITY_PER_100W", phrase=True, kind="derived", get=_night_floor_sensitivity,
     sources=["data/quiet_night_floor.json:sensitivity_per_100w."
              "usd_per_100w_at_current_floor (its reduction_w and value_usd)",
              "data/quiet_night_floor.json:sensitivity_per_100w.steps "
              "(the re-billed ladder: its rungs, their marginals, their cumulative "
              "annual_savings_usd, their rung spacing, each rung's "
              "exceeds_measured_floor flag and each rung's "
              "marginal_delivery_ratio)",
              "data/quiet_night_floor.json:sensitivity_per_100w.measured_floor_w",
              "data/quiet_night_floor.json:night_floor.median_kw (the floor "
              "measured_floor_w is derived from, checked against it)",
              "data/quiet_night_floor.json:night_floor.daily_series and "
              "night_floor.quiet_nights (the per-night data median_kw is "
              "itself the median of, checked against it)",
              "data/quiet_night_floor.json:sensitivity_per_100w.marginal_range "
              "(reachable and full_ladder)"])


# Portable/joint report interface. Dispatch remains owned by portable_solar_storage.py.
_BALCONY_ARTIFACT = "portable_solar_storage.json"
_BALCONY_COMPONENTS = ("delivery_usd", "generation_usd", "pcia_usd", "nbc_usd", "fixed_usd")


def _balcony_number(value, label):
    if not _finite(value):
        raise SystemExit(f"report_tokens: balcony {label} must be a finite number")
    return value


def _balcony_row(scenario_id):
    rows = [r for r in _json(_BALCONY_ARTIFACT)["scenarios"] if r["id"] == scenario_id]
    if len(rows) != 1:
        raise SystemExit(f"report_tokens: balcony scenario {scenario_id!r} needs exactly one artifact row")
    row = rows[0]
    if row["behavior"] != "post_free_fix":
        raise SystemExit(f"report_tokens: balcony scenario {scenario_id!r} has a different behavior baseline")
    annual = _balcony_number(row["annual_savings_usd"], scenario_id + " annual saving")
    total = _balcony_number(row["bill"]["total_usd"], scenario_id + " bill")
    baseline = _balcony_number(_json(_BALCONY_ARTIFACT)["baseline"]["post_behavior"]["total_usd"], "post-behavior bill")
    components = [_balcony_number(row["bill"]["components"][k], scenario_id + " " + k)
                  for k in _BALCONY_COMPONENTS]
    if abs(sum(components) - total) > 0.00001 or abs(baseline - total - annual) > 0.00001:
        raise SystemExit(f"report_tokens: balcony scenario {scenario_id!r} disagrees with its complete bill")
    return row


def _balcony_decision_support():
    """Check the small derived interface against its source rows before rendering.

    This is a report boundary check, not a dispatch or financial generator.
    Keep it outside TOKENS: artifact-wide poison sweeps must not multiply.
    """
    def fail(message):
        raise SystemExit("report_tokens: balcony decision support " + message)

    def close(actual, expected, label):
        _balcony_number(actual, label)
        _balcony_number(expected, label)
        if abs(actual - expected) > 0.00002:
            fail(label + " disagrees with source arithmetic")

    def finite_tree(value):
        if isinstance(value, dict):
            for child in value.values(): finite_tree(child)
        elif isinstance(value, list):
            for child in value: finite_tree(child)
        elif isinstance(value, (int, float)) and not isinstance(value, bool):
            _balcony_number(value, "decision source")

    def unique(rows, field):
        keys = [r[field] for r in rows]
        if len(keys) != len(set(keys)): fail("duplicate " + field)

    def finance(row, annual, price, years):
        a = row["assumptions"]
        if isinstance(years, bool) or not isinstance(years, int) or years not in (5, 10) or price < 0:
            fail("invalid horizon or equipment price")
        for key in ("annual_cost_usd", "service_cost_usd", "real_discount", "annual_savings_decline"):
            value = _balcony_number(a[key], key)
            if value < 0: fail("negative financial assumption")
        if (a["real_discount"], a["annual_savings_decline"], a["real_tariff_escalation"], a["service_year"]) != (.05, .01, 0, 6):
            fail("unsupported financial assumption")
        if row["years"] != years or not isinstance(a["service_year"], int) or isinstance(a["service_year"], bool) or a["service_year"] <= 0:
            fail("invalid financial horizon")
        for key in ("installed_cost_usd", "actual_installed_payback_years", "actual_installed_npv_usd"):
            if row[key] is not None: fail("actual installed economics must remain unknown")
        close(row["annual_savings_usd"], annual, "financial saving")
        close(row["equipment_price_usd"], price, "equipment price")
        savings = sum(annual * (1-a["annual_savings_decline"])**(y-1) / (1+a["real_discount"])**y for y in range(1, years+1))
        costs = sum(a["annual_cost_usd"] / (1+a["real_discount"])**y for y in range(1, years+1))
        service = a["service_cost_usd"] / (1+a["real_discount"])**a["service_year"] if a["service_year"] <= years else 0
        for key, expected in (("discounted_savings_usd", savings), ("discounted_annual_costs_usd", costs),
                              ("discounted_service_cost_usd", service), ("discounted_ownership_costs_usd", costs+service),
                              ("total_affordable_initial_cost_usd", savings-costs-service),
                              ("remaining_allowance_usd", savings-costs-service-price)):
            close(row[key], expected, key)

    try:
        study = _json(_BALCONY_ARTIFACT)
        d = study["decision_support"]
        if d["schema_version"] != 1: fail("needs schema 1")
        finite_tree(d)
        basis = d["basis"]
        if (basis["reserve_fraction"], basis["round_trip_efficiency"], basis["standby_w_per_controller"]) != (.2, .85, 10):
            fail("operating basis needs separately stated assumptions")
        if basis["summer_months"] != sorted(R.SUMMER_MONTHS): fail("tariff seasons disagree")
        expected = (("pv_0.8kw", ("pv_0.8kw_credited", "pv_0.8kw_zero_credit")),
                    ("portable_3.84kwh_0.8kw", ("battery_power_0.8kw",)),
                    ("combined_0.8kw", ("combined_0.8kw_credited", "combined_0.8kw_zero_credit")),
                    ("home_13.5kwh", ("large_13.5kwh_11.5kw",)), ("home_27kwh", ("large_27kwh_11.5kw",)))
        if [(r["family"], tuple(c["scenario_id"] for c in r["cases"])) for r in d["common_options"]] != list(expected):
            fail("common comparison must retain both home capacities and distinct tracks")
        for family in d["common_options"]:
            for case in family["cases"]:
                source = _balcony_row(case["scenario_id"])
                close(case["annual_savings_usd"], source["annual_savings_usd"], "common saving")
                if case["export_treatment"] != source["export_treatment"]: fail("export treatment disagrees")
                close(family["battery_capacity_kwh"], sum(b["capacity_kwh"] for b in source["batteries"]), "common capacity")
                if not family['family'].startswith('home_') and source['shared_new_pv_battery_ac_kw'] != .8:
                    fail("common comparison changes the shared output cap")
                for battery in source["batteries"]:
                    if (battery["reserve"], battery["rte"], battery["standby_w"]) != (.2, .85, 10): fail("common operating assumptions disagree")
                for years, key in ((5, "five_year"), (10, "ten_year")):
                    finance(case[key], source["annual_savings_usd"], 0, years)
        unique(d["operating_cases"], "scenario_id")
        if len(d["operating_cases"]) != 5: fail("operating comparison needs five cases")
        baseline = study["baseline"]["post_behavior"]["monthly"]
        for case in d["operating_cases"]:
            source = _balcony_row(case["scenario_id"])
            months = case["monthly_savings_usd"]
            if set(months) != set(baseline) or set(months) != set(source["bill"]["monthly"]): fail("monthly coverage disagrees")
            for month, amount in months.items():
                close(amount, baseline[month]["total_usd"]-source["bill"]["monthly"][month]["total_usd"], "monthly saving")
            close(sum(months.values()), source["annual_savings_usd"], "monthly sum")
            close(case["annual_savings_usd"], source["annual_savings_usd"], "operating saving")
            for season, record in case["seasons"].items():
                selected = [m for m in months if (int(m[5:]) in R.SUMMER_MONTHS) == (season == "summer")]
                if record["months"] != selected: fail("season month coverage disagrees")
                close(record["annual_savings_usd"], sum(months[m] for m in selected), "season sum")
            for group in ("physical", "battery"):
                for key, value in case[group].items(): close(value, source[group][key], group + " " + key)
        unique(d["candidate_allowances"], "id")
        if len(d["candidate_allowances"]) != 8: fail("equipment catalog needs eight variants")
        candidates = {c["id"]: c for c in d["candidate_allowances"]}
        if set(candidates) != {'stream_default', 'stream_conditional', 'dp3_base', 'dpu_base', 'dpu_shp2_bundle', 'dpu_two_battery', 'ultrax_base', 'ultrax_shp3_bundle'}:
            fail("equipment catalog changes the selected variants")
        for c in candidates.values():
            source = _balcony_row(c["scenario_id"])
            if c["price_basis"] != "advertised equipment floor; not full installation or a quote": fail("equipment allowance needs equipment-only labeling")
            if c["modeled_batteries"] != source["batteries"]: fail("equipment model hypothesis disagrees")
            close(c["annual_savings_usd"], source["annual_savings_usd"], "candidate saving")
            if not isinstance(c["available"], bool) or c["equipment_price_usd"] < 0: fail("invalid equipment observation")
            if c['warranty_years'] != (10 if c['id'].startswith('stream_') else 5): fail("warranty needs separately stated scope")
            for years, key in ((5,"five_year"),(10,"ten_year")): finance(c[key], source["annual_savings_usd"], c["equipment_price_usd"], years)
        for row in d["ownership_stresses"]["cases"]:
            c = candidates[row["candidate_id"]]
            if row["scenario_id"] != c["scenario_id"]: fail("ownership case changes equipment hypothesis")
            finance(row, c["annual_savings_usd"], c["equipment_price_usd"], row["years"])
        for row in d["purchase_increments"] + [d["ownership_stresses"]["dpu_battery_increment"]]:
            annual, _ = _balcony_delta(row["before"], row["after"])
            close(row["annual_savings_usd"], annual, "purchase increment")
            for years, key in ((5,"five_year"),(10,"ten_year")): finance(row[key], annual, row.get("equipment_price_usd", 0), years)
        e = d["evening_output_example"]
        if e["physical_dispatch_run"] is not False or e["annual_forecast_usd"] is not None: fail("evening example must remain illustrative")
        close(e["delivered_kwh"], e["output_kw"] * (e["end_hour"]-e["start_hour"]), "evening delivered energy")
        close(sum(e["period_delivered_kwh"].values()), e["delivered_kwh"], "evening period sum")
        close(e["grid_charge_kwh"], e["delivered_kwh"]/e["round_trip_efficiency"], "evening grid input")
        close(e["nominal_capacity_kwh"], e["delivered_kwh"] / ((1-e["reserve_fraction"])*e["round_trip_efficiency"]**.5), "evening capacity")
        for season in e["seasons"].values():
            gross = sum(e["period_delivered_kwh"][p]*season["allin_import_rates_usd_per_kwh"][p] for p in ("on","off","sop"))
            charge = e["grid_charge_kwh"]*season["sop_charge_rate_usd_per_kwh"]
            close(season["gross_avoided_import_usd_per_day"], gross, "evening gross")
            close(season["grid_charge_cost_usd_per_day"], charge, "evening recharge")
            close(season["net_before_standby_and_equipment_usd_per_day"], gross-charge, "evening net")
            close(season["thirty_day_repeat"]["net_before_standby_and_equipment_usd"], (gross-charge)*30, "evening thirty days")
        return d
    except (KeyError, TypeError, ValueError, OverflowError) as error:
        fail("has a missing or malformed source: " + str(error))


def _balcony_baseline_id(home):
    return {"none": None, "13.5": "large_13.5kwh_11.5kw", "27": "large_27kwh_11.5kw"}[home]


def _balcony_full_id(home, cap, treatment, order="home_first"):
    if home == "none":
        return f"combined_{cap}kw_{treatment}"
    return f"home_{home}kwh_combined_{cap}kw_{treatment}_{order}"


def _balcony_pv_id(home, cap, treatment):
    return f"pv_{cap}kw_{treatment}" if home == "none" else f"home_{home}kwh_pv_{cap}kw_{treatment}"


def _balcony_delta(before_id, after_id):
    after = _balcony_row(after_id)
    before = (_balcony_row(before_id)["bill"] if before_id not in (None, "post_free_fix", "post_behavior") else
              _json(_BALCONY_ARTIFACT)["baseline"]["post_behavior"])
    delta = (_balcony_number(before["total_usd"], "before bill") - after["bill"]["total_usd"])
    components = {key: _balcony_number(before["components"][key], "before " + key)
                  - after["bill"]["components"][key] for key in _BALCONY_COMPONENTS}
    if abs(sum(components.values()) - delta) > 0.00001:
        raise SystemExit("report_tokens: balcony incremental components do not sum to the complete-bill difference")
    return delta, components


def _balcony_cost(scenario_id):
    rows = [r for r in _json(_BALCONY_ARTIFACT)["financial_sensitivities"]
            ["incremental_complete_cost_sensitivities"] if r["scenario_id"] == scenario_id]
    if len(rows) != 1:
        raise SystemExit(f"report_tokens: balcony complete-cost package {scenario_id!r} needs exactly one row")
    row = rows[0]
    expected_baseline = ("large_13.5kwh_11.5kw" if scenario_id.startswith("home_13.5kwh_") else
                         "large_27kwh_11.5kw" if scenario_id.startswith("home_27kwh_") else "post_free_fix")
    if row["baseline_id"] != expected_baseline:
        raise SystemExit("report_tokens: balcony complete-cost package has a mismatched home baseline")
    increment, _ = _balcony_delta(row["baseline_id"], scenario_id)
    stored = _balcony_number(row["incremental_savings_usd"], "cost-package increment")
    if abs(increment - stored) > 0.00001:
        raise SystemExit(f"report_tokens: balcony complete-cost package {scenario_id!r} has a different increment")
    economics = row["economics"]
    if economics["installed_cost_usd"] is not None or economics["simple_payback_years"] is not None:
        raise SystemExit("report_tokens: balcony actual complete quote and actual payback remain unknown")
    assumptions = economics["assumptions"]
    discount = _balcony_number(assumptions["real_discount"], "real discount")
    decline = _balcony_number(assumptions["annual_savings_decline"], "annual decline")
    escalation = _balcony_number(assumptions["real_tariff_escalation"], "tariff escalation")
    if discount <= -1 or not 0 <= decline <= 1 or escalation != 0:
        raise SystemExit("report_tokens: balcony economics need the stated discount/decline and zero real escalation")
    for years, key in ((5, "five_year"), (10, "ten_year")):
        ceiling = _balcony_number(economics[key]["break_even_installed_usd"], key + " ceiling")
        calculated = sum(increment * (1 - decline) ** (y - 1) / (1 + discount) ** y
                         for y in range(1, years + 1))
        if abs(ceiling - calculated) > 0.00002:
            raise SystemExit(f"report_tokens: balcony {key} ceiling disagrees with its matched increment")
    return row


def _balcony_configuration(ctx):
    row = _balcony_row("combined_0.8kw_credited")
    battery = row["batteries"][0]
    values = {"PV DC size": row["pv_dc_kw"], "shared AC cap": row["shared_new_pv_battery_ac_kw"],
              "battery capacity": battery["capacity_kwh"], "reserve": battery["reserve"],
              "efficiency": battery["rte"], "standby": battery["standby_w"]}
    for label, value in values.items():
        _balcony_number(value, label)
    if not (row["pv_dc_kw"] >= 0 and row["shared_new_pv_battery_ac_kw"] > 0
            and battery["capacity_kwh"] > 0 and 0 <= battery["reserve"] < 1
            and 0 < battery["rte"] <= 1 and battery["standby_w"] >= 0):
        raise SystemExit("report_tokens: balcony configuration has invalid physical assumptions")
    for home in ("13.5", "27"):
        for treatment in ("credited", "zero_credit"):
            for order in ("home_first", "small_first"):
                joint = _balcony_row(_balcony_full_id(home, "0.8", treatment, order))
                for pack in joint["batteries"]:
                    for key in ("reserve", "rte", "standby_w"):
                        value = _balcony_number(pack[key], "joint " + key)
                        if value != battery[key]:
                            raise SystemExit("report_tokens: balcony joint batteries need separately stated operating assumptions")
    return (f"The generic case adds {row['pv_dc_kw']:g} kW DC of panels and {battery['capacity_kwh']:g} kWh of portable storage. "
            f"New PV and portable discharge share a {row['shared_new_pv_battery_ac_kw']:g} kW AC cap. "
            f"Each modeled battery holds {battery['reserve'] * 100:g}% reserve, uses {battery['rte'] * 100:g}% round-trip efficiency, "
            f"and draws {battery['standby_w']:g} W continuously.")


def _balcony_generic_baselines(ctx):
    rows = [_balcony_row(_balcony_baseline_id(home)) for home in ("13.5", "27")]
    capacities = [_balcony_number(row['batteries'][0]['capacity_kwh'], "home capacity") for row in rows]
    return (f"Generic home storage alone saves {_usd0_signed(rows[0]['annual_savings_usd'])}/yr at {capacities[0]:g} kWh "
            f"or {_usd0_signed(rows[1]['annual_savings_usd'])}/yr at {capacities[1]:g} kWh on this study's schedule and assumptions.")


def _balcony_economic_assumptions(ctx):
    a = _balcony_cost("combined_0.8kw_credited")["economics"]["assumptions"]
    return (f"Ceilings discount savings at {a['real_discount'] * 100:g}% per year, assume "
            f"{a['annual_savings_decline'] * 100:g}% annual savings decline, and use "
            f"{a['real_tariff_escalation'] * 100:g}% real tariff escalation.")


def _balcony_stream_cases(ctx):
    low, high = [_balcony_row(key) for key in ("stream_single_default_360w", "stream_single_conditional_800w")]
    powers = [_balcony_number(row['batteries'][0]['discharge_kw'], "STREAM-shaped output") * 1000 for row in (low, high)]
    capacity = _balcony_number(low['batteries'][0]['capacity_kwh'], "STREAM-shaped capacity")
    return (f"The separate {capacity:g} kWh Stream-shaped cases save {_usd0_signed(low['annual_savings_usd'])}/yr "
            f"at the default {powers[0]:g} W feed-in or {_usd0_signed(high['annual_savings_usd'])}/yr "
            f"at the conditional {powers[1]:g} W feed-in.")


def _balcony_chart_equipment(ctx):
    row = _balcony_row('combined_0.8kw_zero_credit')
    panels = _balcony_number(row['pv_dc_kw'], 'chart added panels')
    capacity = _balcony_number(row['batteries'][0]['capacity_kwh'], 'chart portable capacity')
    cap = _balcony_number(row['shared_new_pv_battery_ac_kw'], 'chart shared output')
    if min(panels, capacity, cap) <= 0:
        raise SystemExit('report_tokens: balcony chart equipment needs positive sizes')
    return (f"Panels add {panels:g} kW DC beside the existing rooftop. "
            f"Portable storage adds a {capacity:g} kWh battery. "
            f"Each addition uses a {cap:g} kW AC output cap; the combined case shares that cap.")


def _balcony_generic_verdict(ctx):
    """The panel and combined purchase answer, with signed source values."""
    panels = _balcony_row("pv_0.8kw_zero_credit")["annual_savings_usd"]
    combined = _balcony_cost("combined_0.8kw_zero_credit")
    return (f"Without extra-export credit, panels alone change the modeled bill by "
            f"{_usd0_signed(panels)}/yr in savings. "
            f"Panels plus portable storage give {_usd0_signed(combined['incremental_savings_usd'])}/yr against the same no-storage starting case. "
            "Actual payback needs a complete quote and a supported connection.")


_EQUIPMENT_ARTIFACT = "portable_equipment.json"


def _equipment_data():
    """Check the report's cost/saving joins against the source case bills."""
    data = _json(_EQUIPMENT_ARTIFACT)
    try:
        cases = {row["id"]: row for row in data["cases"]}
        if len(cases) != len(data["cases"]):
            raise ValueError("duplicate case IDs")
        costs = data["costs"]
        ids = [row["id"] for row in costs["rows"]]
        if len(ids) != len(set(ids)):
            raise ValueError("duplicate equipment IDs")

        def number(value):
            return _balcony_number(value, "named equipment value")

        def equal(left, right):
            if abs(number(left) - number(right)) > 0.00001:
                raise ValueError("cost or saving differs from its matched source")

        def payback(value, cost, saving):
            if saving > 0:
                equal(value, cost / saving)
            elif value is not None:
                raise ValueError("nonpositive saving needs null payback")

        for row in costs["rows"]:
            equal(row["converted_eu_proxy_usd"],
                  row["eu_ex_vat_eur"] * costs["eur_usd_reference"])
            for item in row["cases"]:
                source = cases[item["source_case"]]
                before = cases[item["battery_only_source_case"]]
                equal(source["battery"]["capacity_kwh"], row["nominal_capacity_kwh"])
                equal(source["shared_ac_kw"], item["aggregate_output_kw"])
                equal(source["pv_dc_kw"], item["pv_dc_kw"])
                equal(before["pv_dc_kw"], 0)
                equal(before["shared_ac_kw"], source["shared_ac_kw"])
                equal(before["battery"]["capacity_kwh"], source["battery"]["capacity_kwh"])
                saving = number(source["summary"]["annual_savings_usd"])
                base = number(before["summary"]["annual_savings_usd"])
                equal(item["annual_savings_usd"], saving)
                equal(item["battery_only_annual_savings_usd"], base)
                equal(item["panel_increment_annual_savings_usd"], saving - base)
                payback(item["panel_only_simple_payback_years"],
                        number(item["panel_increment_cost_usd"]), saving - base)
                for point in item["price_sensitivities"]:
                    total = (number(row["known_us_equipment_usd"])
                             + number(row["converted_eu_proxy_usd"]) * number(point["eu_price_multiplier"])
                             + number(point["common_us_panel_freight_usd"]))
                    equal(point["equipment_panel_freight_subtotal_usd"], total)
                    payback(point["simple_payback_before_unquoted_costs_years"], total, saving)
        return data
    except (KeyError, TypeError, ValueError, ZeroDivisionError) as exc:
        raise SystemExit(f"report_tokens: named equipment source mismatch: {exc}") from exc


def _equipment_cost_row(name):
    rows = [row for row in _equipment_data()["costs"]["rows"] if row["id"] == name]
    if len(rows) != 1:
        raise SystemExit(f"report_tokens: named equipment {name!r} needs exactly one row")
    return rows[0]


def _equipment_cost_case(row, output):
    cases = [item for item in row["cases"] if item["aggregate_output_kw"] == output]
    if len(cases) != 1:
        raise SystemExit("report_tokens: named equipment needs one case per output cap")
    return cases[0]


def _balcony_verdict(ctx):
    row = _equipment_cost_row("stream_x2")
    item = _equipment_cost_case(row, 0.8)
    point = item["price_sensitivities"][0]
    return (f"At {item['aggregate_output_kw'] * 1000:g} W, two Stream Ultra X units with panels save "
            f"a modeled {_usd2(item['annual_savings_usd'])}/yr on a "
            f"{_usd0(point['equipment_panel_freight_subtotal_usd'])} component subtotal. "
            f"Their battery-only case earns {_usd2(item['battery_only_annual_savings_usd'])}/yr; "
            f"the added panels earn {_usd2(item['panel_increment_annual_savings_usd'])}/yr. "
            "These future US equivalents use European cost proxies and exclude unquoted costs.")


def _balcony_purchase_example(ctx):
    rows = [_balcony_cost("combined_0.8kw_" + treatment) for treatment in ("zero_credit", "credited")]
    points = [row["cost_sensitivities"][1] for row in rows]
    costs = [_balcony_number(point["installed_cost_usd"], "illustrated complete cost") for point in points]
    if costs[0] != costs[1]:
        raise SystemExit("report_tokens: balcony illustrated credit cases need the same complete cost")
    values = []
    for row, point in zip(rows, points):
        saving = row["incremental_savings_usd"]
        payback = point["simple_payback_years"]
        if saving > 0:
            _balcony_number(payback, "illustrated payback")
            if abs(payback - costs[0] / saving) > 0.000002:
                raise SystemExit("report_tokens: balcony illustrated payback differs from its own saving")
            values.append(f"{payback:.1f} years")
        elif payback is None:
            values.append("no simple payback")
        else:
            raise SystemExit("report_tokens: balcony nonpositive saving cannot have a payback")
    return (f"At an assumed {_usd0(costs[0])} complete cost, the combined purchase has {values[0]} simple payback without extra-export credit. "
            f"Hypothetical extra-export credit gives {values[1]}. "
            "These are separate settlement assumptions, not confidence bounds. "
            "Neither establishes the actual complete cost, product eligibility or actual payback.")


_tok("BALCONY_CHART_EQUIPMENT", phrase=True, kind="derived", get=_balcony_chart_equipment,
     sources=["data/portable_solar_storage.json:scenarios.combined_0.8kw_zero_credit"])
_tok("BALCONY_VERDICT", phrase=True, kind="derived", get=_balcony_verdict,
     sources=["data/portable_equipment.json:costs.rows.stream_x2 and matched cases"])
_tok("BALCONY_GENERIC_VERDICT", phrase=True, kind="derived", get=_balcony_generic_verdict,
     sources=["data/portable_solar_storage.json:scenarios and financial_sensitivities.incremental_complete_cost_sensitivities"])
_tok("BALCONY_CONFIGURATION", phrase=True, kind="derived", get=_balcony_configuration,
     sources=["data/portable_solar_storage.json:scenarios.combined_0.8kw_credited"])
_tok("BALCONY_PURCHASE_EXAMPLE", phrase=True, kind="derived", get=_balcony_purchase_example,
     sources=["data/portable_solar_storage.json:financial_sensitivities.incremental_complete_cost_sensitivities"])


_tok("BALCONY_STREAM_PRICE", kind="cited_constant", value=1399, fmt="usd0",
     sources=["EcoFlow U.S. STREAM Ultra variant 54376072413257; us.ecoflow.com/products/stream-ultra.js; checked 2026-10-23; equipment advertisement only"])


# ---------------------------------------------------------------------------
# Issue #321: limits the page states beside its figures.
#
# Each token below reads one committed artifact field and fails closed when
# the field has a shape its sentence was not written for. None of them reads
# an EV-only field, so each resolves for a household with no EV.
# ---------------------------------------------------------------------------
def _settlement_label():
    """"pre-settlement " while data/nem3_grandfathering.json records that annual
    settlement is not applied to its grandfathering value; empty once it is."""
    return ("pre-settlement "
            if _json("nem3_grandfathering.json").get("settlement_modeled") is False else "")


_COUNT_WORDS = {1: "one", 2: "two", 3: "three", 4: "four", 5: "five", 6: "six"}


def _signed_usd2(token, value):
    """Cents with an explicit sign on both directions, as the report prints a
    net saving that can fall either side of zero: "+$59.52", "−$22.93"."""
    if not _finite(value):
        raise SystemExit(f"report_tokens: {token} cannot render {value!r} -- a signed "
                          "saving needs a finite number")
    if value > 0:
        return f"+{_usd2(value)}"
    if value < 0:
        return f"−{_usd2(-value)}"
    return _usd2(0)


def _usd2_signed(v):
    """Cents with the sign outside the sigil: "-$12.34", never "$-12.34".
    The cents counterpart of _usd0_signed, for a saving whose sign the
    artifact decides."""
    if not _finite(v):
        _no_sign_for_a_non_number("usd2_signed", v)
    return f"-{_usd2(-v)}" if v < 0 else _usd2(abs(v))


FORMATTERS["usd2_signed"] = _usd2_signed


_tok("MC_NPV10_MEDIAN", kind="data_json", file="deep_results.json",
     path=("monte_carlo", "npv10_at_4pct_median"), fmt="usd0_plus")


# The utility tool's own annual totals (bundled generation), as captured on
# 2026-07-24 and recorded in research/sdge-plan-comparison-capture.md's
# "SDG&E tool" column. No data/ artifact carries them: the capture is a
# screenshot of an account page. test_report_tokens.py holds this table to
# that research file, so the two cannot drift apart silently.
UTILITY_TOOL_CAPTURE = "research/sdge-plan-comparison-capture.md"
UTILITY_TOOL_BUNDLED_USD = {
    "EV-TOU-5": 4519.65,
    "EV-TOU-2": 5464.92,
    "TOU-DR1": 6373.78,
    "TOU-DR2": 6621.44,
}


def _plan_tool_gaps():
    """{plan: modeled bundled total / tool total - 1} for each plan both price."""
    model = {r["plan"]: float(r["total"]) for r in _csv_rows("plan_results.csv")
             if r["provider"] == "SDGE"}
    missing = sorted(set(UTILITY_TOOL_BUNDLED_USD) - set(model))
    if missing:
        raise SystemExit("report_tokens: PLAN_TOOL_GAP_RANGE compares plans the utility "
                          f"tool priced, and data/plan_results.csv has no SDGE row for {missing}")
    gaps = {plan: model[plan] / tool - 1 for plan, tool in UTILITY_TOOL_BUNDLED_USD.items()}
    if not all(_finite(g) for g in gaps.values()):
        raise SystemExit("report_tokens: PLAN_TOOL_GAP_RANGE needs finite plan totals")
    model_order = sorted(gaps, key=lambda p: model[p])
    tool_order = sorted(gaps, key=lambda p: UTILITY_TOOL_BUNDLED_USD[p])
    if model_order != tool_order:
        raise SystemExit("report_tokens: PLAN_TOOL_GAP_RANGE sits in a sentence that says the "
                          f"tool gives the same ranking, but the model orders {model_order} "
                          f"and the tool orders {tool_order}")
    return gaps


def _plan_tool_gap_range(ctx):
    gaps = _plan_tool_gaps()
    low, high = min(gaps.values()), max(gaps.values())
    if low <= 0:
        raise SystemExit("report_tokens: PLAN_TOOL_GAP_RANGE sits in a sentence that says the "
                          "modeled totals are above the tool's, and at least one is not "
                          f"({ {p: round(g * 100, 2) for p, g in gaps.items()} })")
    count = _COUNT_WORDS.get(len(gaps))
    if count is None:
        raise SystemExit("report_tokens: PLAN_TOOL_GAP_RANGE has no count word for "
                          f"{len(gaps)} overlapping plans")
    return (f"{low * 100:.1f}% to {high * 100:.1f}% above the tool totals on the "
            f"{count} overlapping plans")


_tok("PLAN_TOOL_GAP_RANGE", phrase=True, kind="derived", get=_plan_tool_gap_range,
     sources=["data/plan_results.csv (SDGE total column)",
              "research/sdge-plan-comparison-capture.md (SDG&E tool column)"])


def _site_constraints(token):
    site = _json("package_results.json").get("site_constraints")
    if not isinstance(site, dict):
        raise SystemExit(f"report_tokens: {token} needs data/package_results.json:"
                          "site_constraints, and the artifact has none")
    return site


_SITE_STATUSES = ("pass", "fail", "not_determined")
# The three panel tests analysis/package_results.py copies from
# data/service_headroom.json. A name outside this set is a record this
# module has no sentence for.
_SITE_AMPACITY = "busbar_120_percent_ampacity_leg"
_SITE_POSITION = "busbar_120_percent_position_leg"
_SITE_SUM_RULE = "sum_of_breakers_rule"
_SITE_TESTS = (_SITE_AMPACITY, _SITE_POSITION, _SITE_SUM_RULE)
_SITE_VERB = {"pass": "passes", "fail": "fails", "not_determined": "is not determined"}


def _site_panel_tests(token, site):
    """{test: "pass" | "fail" | "not_determined"} from the two published
    lists, checked against load_side_connection_status.

    ONE DERIVED FROM THE OTHER: package_results.py computes the status from
    the two busbar legs ("fail" if either fails, "pass" only if both pass).
    A record whose status disagrees with its own lists contradicts itself, and
    no sentence here describes it."""
    failed, undecided = site.get("panel_tests_failed"), site.get("panel_tests_not_determined")
    status = site.get("load_side_connection_status")
    if not isinstance(failed, list) or not isinstance(undecided, list):
        raise SystemExit(
            f"report_tokens: {token} needs data/package_results.json:site_constraints."
            "panel_tests_failed and panel_tests_not_determined as lists, and the artifact "
            f"records {failed!r} and {undecided!r}")
    unknown = sorted((set(failed) | set(undecided)) - set(_SITE_TESTS))
    both = sorted(set(failed) & set(undecided))
    if unknown or both:
        raise SystemExit(
            f"report_tokens: {token} reads three panel tests ({', '.join(_SITE_TESTS)}). "
            f"data/package_results.json:site_constraints names {unknown} outside them and "
            f"lists {both} as both failed and not determined")
    tests = {name: ("fail" if name in failed else
                    "not_determined" if name in undecided else "pass")
             for name in _SITE_TESTS}
    legs = (tests[_SITE_AMPACITY], tests[_SITE_POSITION])
    derived = ("fail" if "fail" in legs else
               "pass" if legs == ("pass", "pass") else "not_determined")
    if status not in _SITE_STATUSES or status != derived:
        raise SystemExit(
            f"report_tokens: {token} needs data/package_results.json:site_constraints."
            f"load_side_connection_status to be one of {list(_SITE_STATUSES)} and to follow "
            f"from the two busbar legs. The artifact records {status!r}, and its legs "
            f"({legs[0]}, {legs[1]}) give {derived!r}. Regenerate it with "
            "analysis/package_results.py")
    return tests, status


def _battery_site_limit(ctx):
    """The site limit beside each hardware-only payback.

    Panel suitability and the connection quote are two separate records
    (data/package_results.json:site_constraints.load_side_connection_status
    and connection_quote_present), and an installed payback needs both. Each
    combination the generator can write has its own sentence, so a household
    whose panel passes still gets a report, and still does not get an
    installed payback without a quote."""
    token = "BATTERY_SITE_LIMIT"
    site = _site_constraints(token)
    _tests, status = _site_panel_tests(token, site)
    quote, determined = site.get("connection_quote_present"), site.get("installed_payback_determined")
    payback_status = site.get("installed_payback_status")
    if not isinstance(quote, bool) or not isinstance(determined, bool):
        raise SystemExit(
            f"report_tokens: {token} needs data/package_results.json:site_constraints."
            "connection_quote_present and installed_payback_determined as true or false, "
            f"and the artifact records {quote!r} and {determined!r}")
    expected = status == "pass" and quote
    if determined != expected or payback_status != ("determined" if expected
                                                    else "not_determined"):
        raise SystemExit(
            f"report_tokens: {token} states an installed payback as determined only with "
            "a passing load-side connection and a quote for it. data/package_results.json:"
            f"site_constraints records load_side_connection_status {status!r}, "
            f"connection_quote_present {quote!r}, installed_payback_determined "
            f"{determined!r} and installed_payback_status {payback_status!r}, which "
            "contradict each other")
    if status == "fail":
        return ("The modeled load-side connection fails this panel as it stands. Installed "
                "payback is not determined until a supported connection has a quote.")
    if status == "not_determined":
        return ("Whether the modeled load-side connection fits this panel is not determined. "
                "Installed payback is not determined until a supported connection has a "
                "quote.")
    if not quote:
        return ("The modeled load-side connection passes both busbar tests for this panel. "
                "Installed payback is not determined until that connection has a quote.")
    return ("The modeled load-side connection passes both busbar tests for this panel, and "
            "the record holds a quote for that connection.")


_tok("BATTERY_SITE_LIMIT", phrase=True, kind="derived", get=_battery_site_limit,
     sources=["data/package_results.json:site_constraints.load_side_connection_status",
              "data/package_results.json:site_constraints.connection_quote_present",
              "data/package_results.json:site_constraints.installed_payback_status"])


def _battery_site_limit_detail(ctx):
    """Each panel test's result, the size of a busbar shortfall, and what
    stays unpriced. Built from the published lists, so it states whichever
    combination of passed, failed and undetermined tests the record holds."""
    token = "BATTERY_SITE_LIMIT_DETAIL"
    site = _site_constraints(token)
    tests, _status = _site_panel_tests(token, site)
    routes = site.get("alternative_connections")
    breaker, short = site.get("backfeed_breaker_a"), site.get("busbar_backfeed_shortfall_a")
    if (not isinstance(routes, list) or not _finite(breaker) or breaker <= 0
            or site.get("alternative_connections_priced") is not False
            or site.get("connection_cost_usd") is not None):
        raise SystemExit(
            f"report_tokens: {token} names the battery breaker and says that no alternative "
            "connection is priced. data/package_results.json:site_constraints records "
            f"breaker={breaker!r} A, alternatives={routes!r}, priced="
            f"{site.get('alternative_connections_priced')!r} and connection_cost_usd="
            f"{site.get('connection_cost_usd')!r}, which that sentence does not describe")
    ampacity, position, sum_rule = (tests[_SITE_AMPACITY], tests[_SITE_POSITION],
                                    tests[_SITE_SUM_RULE])
    if ampacity == "fail":
        # A failed allowance has a size, and the sentence prints it.
        if not _finite(short) or short <= 0:
            raise SystemExit(
                f"report_tokens: {token} states by how many amperes the breaker exceeds the "
                "120% busbar allowance. data/package_results.json:site_constraints lists "
                f"that test as failed with busbar_backfeed_shortfall_a {short!r}, which is "
                "not a positive amount")
        first = (f"The {breaker:g} A battery breaker is {short:g} A over the 120% busbar "
                 "allowance of this panel")
    elif ampacity == "pass":
        first = (f"The {breaker:g} A battery breaker is within the 120% busbar allowance of "
                 "this panel")
    else:
        first = (f"Whether the {breaker:g} A battery breaker fits the 120% busbar allowance "
                 "of this panel is not determined")
    also = "also " if sum_rule == ampacity else ""
    verb = (f"{also}{_SITE_VERB[sum_rule]}" if sum_rule != "not_determined"
            else f"is {also}not determined")
    if not routes:
        listed = "The record lists no alternative connection."
    else:
        count = _COUNT_WORDS.get(len(routes), str(len(routes)))
        noun = "connection" if len(routes) == 1 else "connections"
        listed = f"The record lists {count} alternative {noun} and prices none."
    return (f"{first}, and the sum-of-breakers test {verb}. The breaker-position test "
            f"{_SITE_VERB[position]}. {listed}")


_tok("BATTERY_SITE_LIMIT_DETAIL", phrase=True, kind="derived",
     get=_battery_site_limit_detail,
     sources=["data/package_results.json:site_constraints.panel_tests_failed",
              "data/package_results.json:site_constraints.panel_tests_not_determined",
              "data/package_results.json:site_constraints.busbar_backfeed_shortfall_a",
              "data/package_results.json:site_constraints.alternative_connections"])


def _battery_evening_only_basis(ctx):
    """Which load the evening-only payback uses, and what it compares with."""
    token = "BATTERY_EVENING_ONLY_BASIS"
    mid = _json("package_results.json")["packages"]["MID"]
    basis = mid.get("payback_load_basis") or {}
    comparison = mid.get("dispatch_policy_comparison") or {}
    before, after = "baseline_load_before_free_fix", "load_after_free_fix"
    evening, pre, post = (mid.get("battery_alone_payback_evening_only_yr"),
                          mid.get("battery_alone_payback_yr"),
                          mid.get("battery_alone_payback_post_fix_yr"))
    shape_ok = (basis.get("battery_alone_payback_evening_only_yr") == before
                and basis.get("battery_alone_payback_yr") == before
                and basis.get("battery_alone_payback_post_fix_yr") == after
                and comparison.get("evening_only_payback_after_free_fix_yr") is None
                and comparison.get("evening_only_payback_after_free_fix_status")
                == "not_determined"
                and _finite(evening, pre, post) and min(evening, pre, post) > 0)
    if not shape_ok:
        raise SystemExit(
            f"report_tokens: {token} states that the evening-only payback uses the load "
            "before the free change and has no post-change value. data/package_results.json:"
            f"packages.MID records payback_load_basis={basis!r} and "
            "evening_only_payback_after_free_fix_status="
            f"{comparison.get('evening_only_payback_after_free_fix_status')!r}, which that "
            "sentence does not describe")
    return (f"Evening-only dispatch takes about {evening:.1f} years on the load before the "
            f"free change, so it compares with {pre:.1f} years, not {post:.1f}. Its payback "
            "after the free change is not determined.")


_tok("BATTERY_EVENING_ONLY_BASIS", phrase=True, kind="derived",
     get=_battery_evening_only_basis,
     sources=["data/package_results.json:packages.MID.payback_load_basis",
              "data/package_results.json:packages.MID.dispatch_policy_comparison"])


def _actual_bill_window(ctx):
    """The service dates the actual annual bill covers, which differ from the
    model window: "June 27, 2025–June 26, 2026"."""
    window = _json("behavior_rebuild.json")["baseline"].get("actual_billed_window")
    if not isinstance(window, dict):
        raise SystemExit("report_tokens: ACTUAL_BILL_WINDOW needs data/behavior_rebuild.json:"
                          "baseline.actual_billed_window, and the artifact has none")
    start = dt.date.fromisoformat(window["start"])
    end = dt.date.fromisoformat(window["end"])
    if (end - start).days + 1 != window["days"]:
        raise SystemExit("report_tokens: ACTUAL_BILL_WINDOW reads a window of "
                          f"{(end - start).days + 1} days whose record says {window['days']!r}")
    return f"{start:%B} {start.day}, {start.year}–{end:%B} {end.day}, {end.year}"


_tok("ACTUAL_BILL_WINDOW", phrase=True, kind="derived", get=_actual_bill_window,
     sources=["data/behavior_rebuild.json:baseline.actual_billed_window"])


# ---- electrification on one June 2026 price basis ---------------------------
#
# The matched comparison has three recorded states, and each has a rendering:
#   available       the figures exist and every token below prints its own;
#   unavailable     a gas household with no gas statement that covers the
#                   electricity rate date: the token says "not determined"
#                   and gives the artifact's reason;
#   not_applicable  no gas service: the artifact's own reason, as every other
#                   gas token renders it.
#
# THREE RECORDS DECIDE THE STATE, AND THEY MUST AGREE (issue #321, review 3
# finding 8): the household's applicability marker, the price-basis status,
# and whether the result fields exist. One of them alone can be corrupt. A
# gas household whose nested status reads not_applicable beside real matched
# figures is a contradiction, and "not applicable to this household" would be
# a false sentence for it. Every combination outside the three rows below is
# refused by name:
#
#   household      price-basis status   result fields      rendering
#   no gas         not_applicable/none  absent/not_appl.   does not apply
#   gas            available            present            the figures
#   gas            unavailable          absent/unavail.    not determined
_MATCHED_BASIS = "matched_june2026_basis"
_NO_PAYBACK = "no payback (no positive annual saving)"
_HP_FILE, _ENDGAME_FILE = "heat_pump_conversion.json", "all_electric_endgame.json"
_HP_MATCHED_RESULT_KEYS = (f"gas_savings_annual_usd_{_MATCHED_BASIS}",
                           f"payback_{_MATCHED_BASIS}")


def _matched_result_state(file, doc):
    """What the artifact's RESULT fields say, read apart from its label:
    "available", "unavailable", "not_applicable", "absent" or "corrupt"."""
    if file == _ENDGAME_FILE:
        block = doc.get(_MATCHED_BASIS)
        if block is None:
            return "absent"
        status = block.get("status") if isinstance(block, dict) else None
        return status if status in ("available", "unavailable", "not_applicable") else "corrupt"
    held = [doc.get(key) is not None for key in _HP_MATCHED_RESULT_KEYS]
    return "available" if all(held) else "corrupt" if any(held) else "absent"


def _matched_state(token, file):
    """(document, None) when `file` carries matched figures, or (None,
    phrase) when its matched comparison is unavailable or does not apply."""
    doc = _json(file)
    applies, reason = _applicability(doc)
    basis = (doc.get("price_basis") or {}).get(_MATCHED_BASIS)
    status = basis.get("status") if isinstance(basis, dict) else None
    result = _matched_result_state(file, doc)
    if not applies and status in (None, "not_applicable") \
            and result in ("absent", "not_applicable"):
        return None, _does_not_apply(reason)
    if applies and status == "unavailable" and result in ("absent", "unavailable"):
        why = str(basis.get("reason", "")).strip()
        return None, "not determined on the matched basis" + (f" — {why}" if why else "")
    if applies and status == "available" and result == "available":
        if basis.get("single_rate_vintage") is not True:
            raise SystemExit(f"report_tokens: {token} is labeled a one-vintage result, and "
                              f"data/{file}:price_basis.{_MATCHED_BASIS} does not record "
                              "single_rate_vintage true")
        return doc, None
    raise SystemExit(
        f"report_tokens: {token} reads three records of data/{file} that must agree: the "
        f"household applies ({applies!r}), price_basis.{_MATCHED_BASIS}.status "
        f"({status!r}) and the matched result fields ({result}). They contradict each "
        "other, and no sentence describes that record. Regenerate it with its generator")


def _matched_token(file, fn):
    """A token get() that prints `fn(token, document)` on an available matched
    basis and the state's own phrase otherwise."""
    def bind(token):
        def get(ctx):
            doc, phrase = _matched_state(token, file)
            return phrase if doc is None else fn(token, doc)
        return get
    return bind


def _matched_money(token, value, unit=""):
    if not _finite(value):
        raise SystemExit(f"report_tokens: {token} needs a finite amount, and the artifact "
                          f"records {value!r}")
    return f"{_usd2_signed(value)}{unit}"


def _matched_payback(token, node, saving):
    """"244.1 years", or the no-payback phrase when the record holds an
    explicit null payback beside a saving that is not positive."""
    years = _payback_or_never(token, "the matched-basis payback", node, saving)
    return _NO_PAYBACK if years is None else f"{years:.1f} years"


def _hp_matched_case(token, doc, cop):
    cases = doc.get(f"payback_{_MATCHED_BASIS}") or {}
    if not isinstance(cases.get(cop), dict):
        raise SystemExit(f"report_tokens: {token} needs payback_{_MATCHED_BASIS}."
                          f"{cop} in data/heat_pump_conversion.json")
    return cases[cop]


_HP_COPS = (("central_3.5", "3.5"), ("high_4.2", "4.2"), ("low_2.8", "2.8"))


def _hp_matched_net_savings(token, doc):
    parts = [f"{_signed_usd2(token, _hp_matched_case(token, doc, key).get('annual_net_savings_usd'))}"
             f"/yr at COP {label}" for key, label in _HP_COPS]
    return f"{parts[0]}, {parts[1]}, and {parts[2]}"


def _hp_matched_sign_change(token, doc):
    """Which tested COP cases change sign between the two price bases: none,
    one, or several. A whole sentence, because its verb follows the count."""
    flags = [(label, _hp_matched_case(token, doc, key).get(
        "net_savings_sign_changes_vs_published_basis")) for key, label in _HP_COPS]
    if any(not isinstance(flag, bool) for _label, flag in flags):
        raise SystemExit(f"report_tokens: {token} needs a true or false sign-change record "
                          f"for every tested COP, and the artifact records {flags}")
    # EACH FLAG IS CHECKED AGAINST THE TWO SAVINGS IT COMPARES (issue #321,
    # review 4 finding 11). A flag is a label; the matched saving, and the
    # published saving in both places the artifact holds it, are the operands.
    published = doc.get("payback") or {}
    for (key, label), (_label, flag) in zip(_HP_COPS, flags):
        case = _hp_matched_case(token, doc, key)
        matched_net = case.get("annual_net_savings_usd")
        copied = case.get("published_basis_annual_net_savings_usd")
        own = (published.get(key) or {}).get("annual_net_savings_usd")
        if (not _finite(matched_net, copied, own) or copied != own
                or flag is not ((matched_net > 0) != (own > 0))):
            raise SystemExit(
                f"report_tokens: {token} states which COP cases change sign between the two "
                f"price bases. data/{_HP_FILE} records a sign-change flag of {flag!r} for "
                f"COP {label} beside a matched saving of {matched_net!r} and a published "
                f"saving of {own!r} (copied into the matched block as {copied!r}), which "
                "contradict each other")
    flipped = [f"COP {label}" for label, flag in flags if flag]
    if not flipped:
        return "No tested case changes sign."
    if len(flipped) == 1:
        return f"The {flipped[0]} case changes sign."
    return f"The {', '.join(flipped[:-1])} and {flipped[-1]} cases change sign."


def _hp_matched_payback(basis_key):
    def fn(token, doc):
        case = _hp_matched_case(token, doc, "central_3.5")
        return _matched_payback(token, case.get(basis_key), case.get("annual_net_savings_usd"))
    return fn


for _name, _fn, _source in (
        ("HP_MATCHED_GAS_SAVINGS",
         lambda token, doc: _matched_money(
             token, doc.get(f"gas_savings_annual_usd_{_MATCHED_BASIS}"), "/yr"),
         "gas_savings_annual_usd_matched_june2026_basis"),
        ("HP_MATCHED_NET_SAVINGS", _hp_matched_net_savings,
         "payback_matched_june2026_basis.<cop>.annual_net_savings_usd"),
        ("HP_MATCHED_SIGN_CHANGE", _hp_matched_sign_change,
         "payback_matched_june2026_basis.<cop>.net_savings_sign_changes_vs_published_basis"),
        ("HP_MATCHED_PAYBACK_STANDALONE", _hp_matched_payback("standalone"),
         "payback_matched_june2026_basis.central_3.5.standalone.payback_years"),
        ("HP_MATCHED_PAYBACK_OVER_AC", _hp_matched_payback("marginal_over_ac_replacement"),
         "payback_matched_june2026_basis.central_3.5.marginal_over_ac_replacement."
         "payback_years")):
    # A money token declares its dimension; a sentence or a duration is a phrase.
    _tok(_name, kind="derived", get=_matched_token(_HP_FILE, _fn)(_name),
         **({"dim": "$"} if _name == "HP_MATCHED_GAS_SAVINGS" else {"phrase": True}),
         sources=[f"data/{_HP_FILE}:price_basis.matched_june2026_basis.status",
                  f"data/{_HP_FILE}:{_source}"])


def _endgame_matched(token, doc):
    """The joint artifact's matched block, whose own status must agree with
    the price-basis label _matched_state already read."""
    block = doc.get(_MATCHED_BASIS)
    if not isinstance(block, dict) or block.get("status") != "available":
        raise SystemExit(
            f"report_tokens: {token} needs data/{_ENDGAME_FILE}:{_MATCHED_BASIS} with "
            "status available, because its price_basis label says the matched figures "
            f"exist. The artifact records {block.get('status') if isinstance(block, dict) else block!r}")
    return block


def _endgame_matched_money(unit, *path):
    return lambda token, doc: _matched_money(
        token, _dig(_endgame_matched(token, doc), path), unit)


def _endgame_matched_payback(token, doc):
    joint = _endgame_matched(token, doc).get("complete_transition_payback")
    if not isinstance(joint, dict):
        raise SystemExit(f"report_tokens: {token} needs data/{_ENDGAME_FILE}:"
                          f"{_MATCHED_BASIS}.complete_transition_payback")
    return _matched_payback(token, joint, joint.get("combined_annual_net_savings_usd"))


for _name, _fn, _path in (
        ("ENDGAME_MATCHED_SAVINGS", _endgame_matched_money(
            "/yr", "complete_transition_payback", "combined_annual_net_savings_usd"),
         "complete_transition_payback.combined_annual_net_savings_usd"),
        ("ENDGAME_MATCHED_PAYBACK", _endgame_matched_payback,
         "complete_transition_payback.payback_years"),
        ("ENDGAME_MATCHED_NAIVE_SUM", _endgame_matched_money(
            "/yr", "complete_transition_payback", "naive_summed_annual_net_savings_usd"),
         "complete_transition_payback.naive_summed_annual_net_savings_usd"),
        ("ENDGAME_MATCHED_TIER_OVERLAP", _endgame_matched_money(
            "/yr", "tier_interaction_overstatement_usd"),
         "tier_interaction_overstatement_usd"),
        ("ENDGAME_MATCHED_WH_NET", _endgame_matched_money(
            "", "water_heater", "annual_net_savings_usd"),
         "water_heater.annual_net_savings_usd"),
        ("ENDGAME_MATCHED_FURNACE_NET", _endgame_matched_money(
            "", "furnace_central_cop_3_5", "annual_net_savings_usd"),
         "furnace_central_cop_3_5.annual_net_savings_usd")):
    _tok(_name, kind="derived", get=_matched_token(_ENDGAME_FILE, _fn)(_name),
         **({"phrase": True} if _name == "ENDGAME_MATCHED_PAYBACK" else {"dim": "$"}),
         sources=[f"data/{_ENDGAME_FILE}:price_basis.matched_june2026_basis.status",
                  f"data/{_ENDGAME_FILE}:matched_june2026_basis.{_path}"])


# ---- the two conversion steps: annual figures, and no installation order -----
#
# The artifact prices each appliance alone and in both possible sequences.
# Every saving is a repeated whole-year figure. Which appliance to install
# first also depends on the installation dates (the furnace saves in the
# heating months, the water heater all year), a discount rate and an
# objective. The artifact holds none of them, so it records the installation
# order as not_determined at every share, on both cost bases and both price
# bases (issue #321, review 4 finding 2). These tokens say so, and state the
# annual figures as annual figures.
#
# EVERY CLAIM IS CHECKED AGAINST ITS OPERANDS (review 4 finding 11). A label
# in the record ("the furnace costs less", "this case changes sign", "the
# paybacks cross at a stated share", "within the useful life") is printed only after
# this module recomputes it from the numbers the same record holds: install
# cost, annual saving, payback years. A label its operands contradict is
# refused by name, so one corrupt field cannot reverse a sentence.
#
# ONE SENTENCE GROUP PER PRICE BASIS, AND EACH READS ONE BLOCK (review 3
# finding 7). Both sequences are rendered from one basis's own
# sequenced_step_paybacks.by_order, symmetrically. Neither is a chosen order.
_STEP_STATUSES = ("payback", "no_payback")
# analysis/all_electric_endgame.py:ORDER_MISSING_INPUTS, word for word. A
# record that lists these three gets the short wording below; any other list
# is counted, never paraphrased.
_ORDER_MISSING_INPUTS = [
    "the installation dates of the two appliances (the length and season of the interval "
    "between them)",
    "a discount rate for that interval",
    "the decision objective (for example least cost outstanding, or most saving while "
    "only one step is done)",
]
_ORDER_MISSING_WORDS = "the installation dates, a discount rate and the decision objective"
_SEQUENCES = (("water_heater", "furnace"), ("furnace", "water_heater"))
_INF = float("inf")


def _order_not_determined(token, node, where):
    """The words for the inputs the record lacks. Refuses every record that
    does not say "not_determined" beside a list of what is missing: this
    module has no sentence for a determined installation order."""
    order = node.get("installation_order") if isinstance(node, dict) else None
    missing = node.get("installation_order_missing_inputs") if isinstance(node, dict) else None
    if (order != "not_determined" or not isinstance(missing, list) or not missing
            or not all(isinstance(m, str) and m.strip() for m in missing)):
        raise SystemExit(
            f"report_tokens: {token} states that the installation order is not determined "
            f"and names the missing inputs. data/{_ENDGAME_FILE}:{where} records "
            f"installation_order {order!r} and installation_order_missing_inputs "
            f"{missing!r}, which that sentence does not describe")
    return (_ORDER_MISSING_WORDS if missing == _ORDER_MISSING_INPUTS
            else "inputs the record lists as missing")


def _payback_agrees(install, saving, years):
    """Whether a published simple payback is the install cost over the annual
    saving. The saving is published in cents and the payback in tenths of a
    year, so the test allows half a cent and half a tenth. A saving that is
    not positive agrees only with an explicit null."""
    if not _finite(install, saving) or install <= 0:
        return False
    if saving <= 0:
        return years is None
    if not _finite(years) or years <= 0:
        return False
    low = install / (saving + 0.005) - 0.05
    high = install / (saving - 0.005) + 0.05 if saving > 0.005 else _INF
    return low - 1e-9 <= years <= high + 1e-9


def _step_payback(token, what, record, status_key, years_key, saving, install):
    """A step's payback years, or None for an explicit no-payback record.
    Status, payback, saving and install cost are read together and must
    agree."""
    status = record.get(status_key)
    if (status not in _STEP_STATUSES or years_key not in record
            or not _finite(saving)):
        raise SystemExit(
            f"report_tokens: {token} needs {what} as a status (payback or no_payback), an "
            f"explicit {years_key} and a finite saving. The artifact records "
            f"status {status!r}, {years_key} "
            f"{record.get(years_key, 'no such field')!r} and a saving of {saving!r}")
    years = record[years_key]
    agree = ((status == "payback" and _finite(years) and years > 0 and saving > 0)
             or (status == "no_payback" and years is None and saving <= 0))
    if not agree or not _payback_agrees(install, saving, years):
        raise SystemExit(
            f"report_tokens: {token} reads {what}: status {status!r}, {years_key} "
            f"{years!r}, a saving of {saving!r} and an install cost of {install!r}. A "
            "payback is the install cost over a positive saving, and no payback needs an "
            "explicit null beside a saving that is not positive; this record contradicts "
            "itself")
    return years


def _sequence_records(token, sequenced):
    """(missing-input words, [one row per illustrative sequence]) for ONE
    price basis, each row checked against its own operands and the two rows
    against each other."""
    if not isinstance(sequenced, dict):
        raise SystemExit(f"report_tokens: {token} needs sequenced_step_paybacks in "
                          f"data/{_ENDGAME_FILE}, and the artifact has none. Regenerate it "
                          "with analysis/all_electric_endgame.py")
    missing = _order_not_determined(token, sequenced, "sequenced_step_paybacks")
    by_order = sequenced.get("by_order")
    if (sequenced.get("sequence_kind") != "illustrative" or not isinstance(by_order, dict)
            or set(by_order) != {f"{a}_then_{b}" for a, b in _SEQUENCES}
            or sequenced.get("same_joint_saving_and_combined_install_in_both_sequences")
            is not True):
        raise SystemExit(
            f"report_tokens: {token} states two illustrative sequences that end at one "
            f"joint saving. data/{_ENDGAME_FILE}:sequenced_step_paybacks records "
            f"sequence_kind {sequenced.get('sequence_kind')!r}, sequences "
            f"{sorted(by_order) if isinstance(by_order, dict) else by_order!r} and "
            "same_joint_saving_and_combined_install_in_both_sequences "
            f"{sequenced.get('same_joint_saving_and_combined_install_in_both_sequences')!r}, "
            "which that sentence does not describe")
    rows = []
    for first, last in _SEQUENCES:
        rec = by_order[f"{first}_then_{last}"]
        first_rec = rec.get("first_step") if isinstance(rec, dict) else None
        final = rec.get("final_step") if isinstance(rec, dict) else None
        if not isinstance(first_rec, dict) or not isinstance(final, dict):
            raise SystemExit(f"report_tokens: {token} needs both steps of the sequence "
                              f"{first} then {last} in data/{_ENDGAME_FILE}")
        saving = final.get("annual_incremental_net_savings_usd")
        first_saving = first_rec.get("annual_net_savings_usd")
        joint = rec.get("joint_annual_net_savings_usd")
        alone = final.get("standalone_annual_net_savings_usd")
        same = (rec.get("sequence") == [first, last]
                and rec.get("sequence_kind") == "illustrative"
                and first_rec.get("step") == first and final.get("step") == last
                and first_rec.get("savings_basis") == "standalone"
                and final.get("savings_basis") == "incremental"
                and rec.get("step_savings_add_back_to_joint") is True
                and _finite(saving, joint, first_saving, alone)
                # The two step savings add back to the joint saving, to the cent.
                and round(first_saving * 100) + round(saving * 100) == round(joint * 100))
        if not same:
            raise SystemExit(
                f"report_tokens: {token} states the final step's incremental saving in the "
                f"sequence {first} then {last}, which adds back to the joint saving. "
                f"data/{_ENDGAME_FILE}:sequenced_step_paybacks.by_order records sequence "
                f"{rec.get('sequence')!r}, first step {first_rec.get('step')!r} saving "
                f"{first_saving!r}, final step {final!r} and joint saving {joint!r}, which "
                "do not describe that sequence")
        install = final.get("install_usd")
        rows.append({
            "step": last, "first": first, "saving": saving, "joint": joint,
            "first_saving": first_saving, "alone": alone,
            "final_years": _step_payback(token, "the final-step payback", final, "status",
                                         "payback_years", saving, install),
            "standalone_years": _step_payback(
                token, "the final appliance's standalone payback", final,
                "standalone_status", "standalone_payback_years", alone, install)})
    a, b = rows
    # One joint saving for both sequences, and one standalone saving per
    # appliance whether it goes first or last.
    if not (round(a["joint"] * 100) == round(b["joint"] * 100)
            and round(a["alone"] * 100) == round(b["first_saving"] * 100)
            and round(b["alone"] * 100) == round(a["first_saving"] * 100)):
        raise SystemExit(
            f"report_tokens: {token} states two sequences of the same two conversions. "
            f"data/{_ENDGAME_FILE}:sequenced_step_paybacks.by_order records joint savings "
            f"{a['joint']!r} and {b['joint']!r}, and standalone savings {a['alone']!r} and "
            f"{b['alone']!r} beside first-step savings {b['first_saving']!r} and "
            f"{a['first_saving']!r}, which do not describe one pair of appliances")
    return missing, rows


def _sequence_sentences(token, sequenced, lead):
    missing, rows = _sequence_records(token, sequenced)
    out = [f"{lead}, the installation order is not determined, because the record lacks "
           f"{missing}.",
           "Two illustrative sequences price each appliance as the final step."]
    for r in rows:
        step, first = _ENDGAME_STEP_LABEL[r["step"]], _ENDGAME_STEP_LABEL[r["first"]]
        money = _matched_money(token, r["saving"], "/yr").replace("-", "−")
        final = (f"for a final-step payback of {r['final_years']:.1f} years"
                 if r["final_years"] is not None else "so it has no final-step payback")
        alone = (f"its standalone payback is {r['standalone_years']:.1f} years"
                 if r["standalone_years"] is not None else f"it has {_NO_PAYBACK}")
        out.append(f"If {step} follows {first}, its incremental saving is {money}, {final}; "
                   f"as the only conversion, {alone}.")
    return " ".join(out)


def _endgame_final_step_statement(ctx):
    token = "ENDGAME_FINAL_STEP_STATEMENT"
    node, reason = _gas_section(_ENDGAME_FILE, "sequencing_and_paybacks")
    if node is None:
        return ("The final conversion step is not applicable to this household"
                + (f" — {reason.rstrip('.')}." if reason else "."))
    return _sequence_sentences(token, node.get("sequenced_step_paybacks"),
                               "With gas at each statement's own rates")


def _matched_basis_date(token, doc):
    """"June 2026": the month of the electricity rate date the matched gas
    rates were selected for, from the artifact's own selection record."""
    selection = (doc["price_basis"][_MATCHED_BASIS].get("gas_statement_selection") or {})
    iso = selection.get("electricity_rate_effective_date")
    try:
        when = dt.date.fromisoformat(iso)
    except (TypeError, ValueError):
        raise SystemExit(
            f"report_tokens: {token} names the matched basis by its rate date, and data/"
            f"{_ENDGAME_FILE}:price_basis.{_MATCHED_BASIS}.gas_statement_selection."
            f"electricity_rate_effective_date is {iso!r}") from None
    return f"{when:%B} {when.year}"


def _endgame_matched_final_step_statement(ctx):
    token = "ENDGAME_MATCHED_FINAL_STEP_STATEMENT"
    doc, phrase = _matched_state(token, _ENDGAME_FILE)
    if doc is None:
        state = phrase.replace("not determined on the matched basis", "not determined", 1)
        return f"The matched-basis final step is {state.rstrip('.')}."
    return _sequence_sentences(
        token, _endgame_matched(token, doc).get("sequenced_step_paybacks"),
        f"On the matched {_matched_basis_date(token, doc)} basis")


_SEQUENCED_PATH = "sequenced_step_paybacks.by_order"

_tok("ENDGAME_FINAL_STEP_STATEMENT", phrase=True, kind="derived",
     get=_endgame_final_step_statement,
     sources=[f"data/{_ENDGAME_FILE}:sequencing_and_paybacks.{_SEQUENCED_PATH}",
              f"data/{_ENDGAME_FILE}:sequencing_and_paybacks.sequenced_step_paybacks."
              "installation_order"])
_tok("ENDGAME_MATCHED_FINAL_STEP_STATEMENT", phrase=True, kind="derived",
     get=_endgame_matched_final_step_statement,
     sources=[f"data/{_ENDGAME_FILE}:price_basis.matched_june2026_basis.status",
              f"data/{_ENDGAME_FILE}:matched_june2026_basis.{_SEQUENCED_PATH}",
              f"data/{_ENDGAME_FILE}:matched_june2026_basis.sequenced_step_paybacks."
              "installation_order"])


# ---- the standalone payback crossover, and the annual figures per share ------
#
# The share at which the two standalone paybacks are equal RANKS two
# paybacks. It does not say which appliance to install first. The artifact
# records what the comparison found as one of five outcomes, and each has its
# own sentence here: a null crossover share never stands for one of them.
_CROSSOVER_CROSSING = "crossing_at_share"
_CROSSOVER_WATER_HEATER_ALWAYS = "no_crossing_water_heater_shorter_at_every_share"
_CROSSOVER_FURNACE_ALWAYS = "no_crossing_furnace_shorter_at_every_share"
_CROSSOVER_ENDPOINT_TIE = "endpoint_tie"
_CROSSOVER_NO_FINITE_PAYBACK = "no_finite_payback"
_NOT_AN_ORDER = ("That comparison ranks standalone paybacks; it does not establish an "
                 "installation order.")
_SHARE_SLACK = 0.005   # half a displayed tenth of a percent of share


def _share_text(share):
    """A share as a percentage to one decimal ("64.0%"). Only a share that is a
    whole percentage in the record itself prints without the decimal ("100%"),
    so a rounded 64.04% cannot read as an exact 64%."""
    pct = share * 100
    return f"{pct:.0f}%" if abs(pct - round(pct)) < 1e-9 else f"{pct:.1f}%"


def _join_and(items):
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} and {items[-1]}"


def _lower_or_tie(a, a_value, b, b_value, larger):
    if a_value == b_value:
        return "tie"
    return a if (a_value > b_value) == larger else b


def _annual_comparison(costs, savings):
    """(lower-cost step, larger-saving step, dominant step or None), computed
    here from install costs and annual savings in whole cents."""
    (a, b) = ("water_heater", "furnace")
    cents = {s: round(savings[s] * 100) for s in (a, b)}
    lower = _lower_or_tie(a, costs[a], b, costs[b], larger=False)
    larger = _lower_or_tie(a, cents[a], b, cents[b], larger=True)
    dominant = None
    for one, other in ((a, b), (b, a)):
        if (costs[one] <= costs[other] and cents[one] >= cents[other]
                and (costs[one] < costs[other] or cents[one] > cents[other])):
            dominant = one
    return lower, larger, dominant


def _annual_steps(token, seq):
    """{step: {"years": payback or inf, "recorded": the recorded payback}} for
    the two standalone steps of one price basis, each payback checked against
    its install cost and saving, and the recorded annual comparison checked
    against those operands."""
    block = (seq.get("sequenced_step_paybacks") or {}).get("annual_comparison")
    steps = block.get("steps") if isinstance(block, dict) else None
    if not isinstance(steps, dict) or sorted(steps) != sorted(_ENDGAME_STEP_LABEL):
        raise SystemExit(f"report_tokens: {token} needs sequenced_step_paybacks."
                          f"annual_comparison.steps for both appliances in "
                          f"data/{_ENDGAME_FILE}")
    out, costs, savings = {}, {}, {}
    for name, s in steps.items():
        install, saving = s.get("install_usd"), s.get("standalone_annual_net_savings_usd")
        years = s.get("standalone_payback_years", "absent")
        if not _payback_agrees(install, saving, years):
            raise SystemExit(
                f"report_tokens: {token} reads {name}'s standalone payback, which is its "
                f"install cost over its annual saving. data/{_ENDGAME_FILE} records install "
                f"{install!r}, saving {saving!r} and payback {years!r}, which do not agree")
        costs[name], savings[name] = install, saving
        out[name] = {"years": _INF if years is None else years, "recorded": years}
    lower, larger, dominant = _annual_comparison(costs, savings)
    recorded = (block.get("lower_install_cost_step"), block.get("larger_annual_net_saving_step"),
                block.get("step_with_lower_cost_and_larger_annual_saving"))
    if (recorded != (lower, larger, dominant)
            or block.get("annual_dominance") != ("holds" if dominant else "does_not_hold")):
        raise SystemExit(
            f"report_tokens: {token} reads the annual comparison of the two steps. "
            f"data/{_ENDGAME_FILE}:sequenced_step_paybacks.annual_comparison records "
            f"lower-cost, larger-saving and dominant steps {recorded!r} with "
            f"annual_dominance {block.get('annual_dominance')!r}; install costs {costs!r} "
            f"and savings {savings!r} give {(lower, larger, dominant)!r}")
    return out


def _share_scenarios(token, rob, furnace_years):
    """([one row per illustrated share, largest share first], furnace payback
    or inf). `furnace_years` is the recorded furnace payback on this cost
    basis. Every recorded label is recomputed from the scenario's own install
    costs, savings and paybacks, and a label they contradict is refused."""
    scenarios = rob.get("named_scenarios") if isinstance(rob, dict) else None
    if not isinstance(scenarios, dict) or not scenarios:
        raise SystemExit(f"report_tokens: {token} needs share_robustness.named_scenarios in "
                          f"data/{_ENDGAME_FILE}")
    furnace_pb = _INF if furnace_years is None else furnace_years
    rows, generic = [], True
    for key, s in sorted(scenarios.items(),
                         key=lambda kv: -(kv[1].get("water_heater_share") or 0)):
        share = s.get("water_heater_share")
        costs = {"water_heater": s.get("water_heater_install_usd"),
                 "furnace": s.get("furnace_install_usd")}
        savings = {"water_heater": s.get("water_heater_annual_net_savings_usd"),
                   "furnace": s.get("furnace_annual_net_savings_usd")}
        wh_years = s.get("water_heater_payback_years", "absent")
        ok = (_finite(share, *costs.values(), *savings.values()) and 0 < share <= 1
              and _payback_agrees(costs["water_heater"], savings["water_heater"], wh_years)
              and _payback_agrees(costs["furnace"], savings["furnace"], furnace_years))
        if ok:
            wh_pb = _INF if wh_years is None else wh_years
            lower, larger, dominant = _annual_comparison(costs, savings)
            if wh_pb == _INF and furnace_pb == _INF:
                ranking = _CROSSOVER_NO_FINITE_PAYBACK
            else:   # the shorter standalone payback first; a tie lists the water heater
                ranking = (["water_heater", "furnace"] if wh_pb <= furnace_pb
                           else ["furnace", "water_heater"])
            ok = ((s.get("lower_install_cost_step"), s.get("larger_annual_net_saving_step"),
                   s.get("step_with_lower_cost_and_larger_annual_saving"))
                  == (lower, larger, dominant)
                  and s.get("annual_dominance") == ("holds" if dominant else "does_not_hold")
                  and s.get("standalone_payback_ranking") == ranking)
        if not ok:
            raise SystemExit(
                f"report_tokens: {token} states, per illustrated share, which step costs "
                "less to install and which saves more per year, after checking each label "
                f"against its operands. data/{_ENDGAME_FILE}:share_robustness."
                f"named_scenarios.{key} records {s!r} beside a furnace payback of "
                f"{furnace_years!r}; its labels and its figures contradict each other")
        words = _order_not_determined(token, s, f"share_robustness.named_scenarios.{key}")
        generic = generic and words == _ORDER_MISSING_WORDS
        rows.append({"share": share, "wh_pb": wh_pb, "lower": lower, "larger": larger})
    words = _order_not_determined(token, rob, "share_robustness")
    missing = words if generic and words == _ORDER_MISSING_WORDS else (
        "inputs the record lists as missing")
    for row in rows:
        row["missing"] = missing
    return rows, furnace_pb


def _crossover_sentences(token, rob, scenarios, furnace_pb):
    """The standalone payback comparison of one cost basis, by its recorded
    outcome, after the outcome is checked against the illustrated shares. The
    text starts in lower case, to follow a basis lead."""
    outcome = rob.get("crossover_outcome")
    share = rob.get("crossover_water_heater_share", "absent")
    none_for = rob.get("crossover_no_finite_payback_for")

    def refuse(why):
        raise SystemExit(
            f"report_tokens: {token} states how the two standalone paybacks compare across "
            f"water-heater shares. data/{_ENDGAME_FILE}:share_robustness records "
            f"crossover_outcome {outcome!r}, crossover_water_heater_share {share!r}, "
            f"crossover_no_finite_payback_for {none_for!r} and a furnace payback of "
            f"{None if furnace_pb == _INF else furnace_pb!r}: {why}")

    if (rob.get("crossover_kind") != "standalone_payback_crossover"
            or rob.get("crossover_establishes_installation_order") is not False):
        refuse(f"crossover_kind {rob.get('crossover_kind')!r} and "
               "crossover_establishes_installation_order "
               f"{rob.get('crossover_establishes_installation_order')!r} are not a "
               "standalone payback crossover that establishes no installation order")
    if not isinstance(none_for, list):
        refuse("crossover_no_finite_payback_for is not a list")
    if outcome == _CROSSOVER_NO_FINITE_PAYBACK:
        full = [s for s in scenarios if s["share"] == 1.0]
        expected = (["furnace"] if furnace_pb == _INF else []) + (
            ["water_heater_at_100pct_share"] if full and full[0]["wh_pb"] == _INF else [])
        known = set(none_for) <= {"furnace", "water_heater_at_100pct_share"}
        if share is not None or not none_for or not known or (
                full and sorted(none_for) != sorted(expected)) or (
                not full and ("furnace" in none_for) != (furnace_pb == _INF)):
            refuse("no finite payback needs a null share and the appliance whose saving is "
                   "not positive, and the figures name a different set")
        who = _join_and([{"furnace": "the furnace",
                          "water_heater_at_100pct_share": "the water heater at a 100% share"}[n]
                         for n in ("furnace", "water_heater_at_100pct_share") if n in none_for])
        verb = "has" if len(none_for) == 1 else "have"
        return (f"{who} {verb} no positive annual saving, so there is no pair of standalone "
                "paybacks to compare and no crossover.")
    if furnace_pb == _INF or none_for:
        refuse("this outcome needs a finite furnace payback and an empty "
               "crossover_no_finite_payback_for")
    if outcome == _CROSSOVER_CROSSING:
        if not _finite(share) or not 0 < share <= 1:
            refuse("a crossing needs a share above 0 and at most 1")
        for s in scenarios:
            if ((s["share"] > share + _SHARE_SLACK and s["wh_pb"] > furnace_pb)
                    or (s["share"] < share - _SHARE_SLACK and s["wh_pb"] < furnace_pb)):
                refuse(f"at the illustrated {_share_text(s['share'])} share the water "
                       f"heater's payback is {s['wh_pb']!r}, on the wrong side of that crossing")
        return (f"the two standalone paybacks are equal at a {_share_text(share)} water-heater "
                "share. That crossover ranks standalone paybacks; it does not establish an "
                "installation order.")
    if outcome == _CROSSOVER_ENDPOINT_TIE:
        searched = rob.get("crossover_searched_shares")
        at_end = [s for s in scenarios if _finite(share) and s["share"] == share]
        if (not isinstance(searched, list) or len(searched) != 2 or not _finite(share)
                or share not in searched or any(s["wh_pb"] != furnace_pb for s in at_end)):
            refuse("an endpoint tie needs a share at one end of crossover_searched_shares, "
                   "with equal paybacks there")
        return (f"the two standalone paybacks are equal at the {share * 100:g}% end of the "
                f"searched water-heater shares and do not cross inside them. {_NOT_AN_ORDER}")
    if share is not None:
        refuse("an outcome with no crossing needs an explicit null share")
    if outcome == _CROSSOVER_WATER_HEATER_ALWAYS:
        if any(s["wh_pb"] >= furnace_pb for s in scenarios):
            refuse("the water heater's payback is not shorter at every illustrated share")
        return ("the water heater's standalone payback is shorter than the furnace's payback "
                f"at every share searched, so the two do not cross. {_NOT_AN_ORDER}")
    if outcome == _CROSSOVER_FURNACE_ALWAYS:
        if any(s["wh_pb"] <= furnace_pb for s in scenarios):
            refuse("the furnace's payback is not shorter at every illustrated share")
        return ("the furnace's payback is shorter than the water heater's standalone payback "
                "at every share searched, the 100% share included, so the two do not cross. "
                f"{_NOT_AN_ORDER}")
    refuse("that outcome is not one of the five this sentence can describe")


def _annual_facts_sentences(scenarios):
    """Which step costs less to install and which saves more per year at each
    illustrated share, grouped by answer, as annual facts."""
    groups = {}
    for s in scenarios:
        groups.setdefault((s["lower"], s["larger"]), []).append(_share_text(s["share"]))
    out = []
    for (lower, larger), shares in groups.items():
        noun = "share" if len(shares) == 1 else "shares"
        cost = ("the two steps cost the same to install" if lower == "tie"
                else f"{_ENDGAME_STEP_LABEL[lower]} costs less to install")
        if larger == "tie":
            save = "the two save the same per year"
        elif larger == lower:
            save = "saves more per year"
        else:
            save = f"{_ENDGAME_STEP_LABEL[larger]} saves more per year"
        out.append(f"At the illustrated {_join_and(shares)} {noun}, {cost} and {save}.")
    return " ".join(out)


def _order_paragraph(token, rob, furnace_years, lead, adverb):
    scenarios, furnace_pb = _share_scenarios(token, rob, furnace_years)
    cross = _crossover_sentences(token, rob, scenarios, furnace_pb)
    return (f"{lead}, {cross} The installation order is {adverb}not determined at any "
            f"illustrated share, because the record lacks {scenarios[0]['missing']}. The "
            "comparisons here use repeated whole-year figures. "
            f"{_annual_facts_sentences(scenarios)}")


def _electrification_order_standalone(ctx):
    token = "ELECTRIFICATION_ORDER_STANDALONE"
    node, reason = _gas_section(_ENDGAME_FILE, "sequencing_and_paybacks")
    if node is None:
        return ("The conversion order is not applicable to this household"
                + (f" — {reason.rstrip('.')}." if reason else "."))
    furnace_years = _annual_steps(token, node)["furnace"]["recorded"]
    if not str(node.get("not_verified_caveat", "")).strip():
        raise SystemExit(f"report_tokens: {token} states that the water-heater share is not "
                          f"verified, and data/{_ENDGAME_FILE}:sequencing_and_paybacks has "
                          "no not_verified_caveat")
    return (_order_paragraph(token, node.get("share_robustness"), furnace_years,
                             "On the furnace's standalone install-cost basis", "")
            + " The actual share is not verified.")


def _electrification_order_over_ac(ctx):
    token = "ELECTRIFICATION_ORDER_OVER_AC"
    node, reason = _gas_section(_ENDGAME_FILE, "sequencing_and_paybacks")
    if node is None:
        return ("The conversion order is not applicable to this household"
                + (f" — {reason.rstrip('.')}." if reason else "."))
    rob = (node.get("share_robustness") or {}).get("marginal_basis")
    if not isinstance(rob, dict):
        raise SystemExit(f"report_tokens: {token} needs share_robustness.marginal_basis in "
                          f"data/{_ENDGAME_FILE}")
    install, years = rob.get("furnace_install_usd"), rob.get("furnace_payback_years", "absent")
    installs = {s.get("furnace_install_usd") for s in (rob.get("named_scenarios") or {}).values()}
    if (rob.get("furnace_payback_years_basis") != "marginal_over_ac_replacement"
            or not _finite(install) or install <= 0 or installs != {install}
            or not (years is None or (_finite(years) and years > 0))):
        raise SystemExit(
            f"report_tokens: {token} states the furnace's extra cost over an AC replacement "
            f"and its payback. data/{_ENDGAME_FILE}:share_robustness.marginal_basis records "
            f"basis {rob.get('furnace_payback_years_basis')!r}, install {install!r} "
            f"(scenarios: {sorted(installs, key=str)!r}) and payback {years!r}, which that "
            "sentence does not describe")
    payback = (f"a {years:.1f}-year payback" if years is not None
               else _NO_PAYBACK)
    return ("If an AC replacement is already due, the furnace costs its "
            f"${install:,.0f} extra over that replacement, with {payback} on that cost. "
            + _order_paragraph(token, rob, years, "On that basis", "also "))


_tok("ELECTRIFICATION_ORDER_STANDALONE", phrase=True, kind="derived",
     get=_electrification_order_standalone,
     sources=[f"data/{_ENDGAME_FILE}:sequencing_and_paybacks.share_robustness",
              f"data/{_ENDGAME_FILE}:sequencing_and_paybacks.sequenced_step_paybacks."
              "annual_comparison"])
_tok("ELECTRIFICATION_ORDER_OVER_AC", phrase=True, kind="derived",
     get=_electrification_order_over_ac,
     sources=[f"data/{_ENDGAME_FILE}:sequencing_and_paybacks.share_robustness."
              "marginal_basis"])


# ---- what the shift scenarios assume, and how late they place energy ---------
#
# data/behavior_rebuild.json:scenario_assumptions states, per scenario, which
# limits the model enforces and how far it moves each kWh. These tokens carry
# those records into fixed template markup, so a regenerated page states them
# without a prose block having to retype a figure. A household with no EV has
# stubs at scenarios a and b, and each EV token renders the stub's own reason.
_SHIFT_CONSTRAINTS = ["destination power cap per 15-minute interval", "energy conservation"]


def _shift_assumptions(token, key):
    """(node, None) for a scenario's assumptions, or (None, phrase) when the
    artifact publishes that scenario as not applicable."""
    assumptions = _json("behavior_rebuild.json").get("scenario_assumptions")
    node = assumptions.get(key) if isinstance(assumptions, dict) else None
    if not isinstance(node, dict):
        raise SystemExit(
            f"report_tokens: {token} needs data/behavior_rebuild.json:scenario_assumptions."
            f"{key}, and the artifact has none. Regenerate it with "
            "analysis/behavior_rebuild.py")
    applies, reason = _applicability(node)
    return (node, None) if applies else (None, _does_not_apply(reason))


def _ev_scenario_is_unrestricted(node):
    return (node.get("kind") == "compliance scenario"
            and node.get("trip_deadline_enforced") is False
            and node.get("vehicle_availability_modeled") is False)


def _ev_shift_compliance_basis(ctx):
    token = "EV_SHIFT_COMPLIANCE_BASIS"
    nodes = []
    for key in ("a", "b"):
        node, phrase = _shift_assumptions(token, key)
        if node is None:
            return phrase
        nodes.append(node)
    if not all(_ev_scenario_is_unrestricted(n)
               and n.get("constraints_enforced") == _SHIFT_CONSTRAINTS for n in nodes):
        raise SystemExit(
            f"report_tokens: {token} states that both EV scenarios enforce the power cap "
            "and energy conservation, and no trip deadline or vehicle-availability check. "
            "data/behavior_rebuild.json:scenario_assumptions records "
            f"{[{k: n.get(k) for k in ('kind', 'trip_deadline_enforced', 'vehicle_availability_modeled', 'constraints_enforced')} for n in nodes]}, "
            "which that sentence does not describe")
    return ("Both figures are compliance scenarios. The model applies the charger power cap "
            "and conserves energy; it applies no trip deadline and no vehicle-availability "
            "check.")


def _shift_delay_sentences(token, delay, subject):
    """The delay sentences for one scenario's shift_delay record. A scenario
    that moved no energy has no delay distribution, and says so."""
    moved = delay.get("kwh_moved")
    if not _finite(moved) or moved < 0:
        raise SystemExit(f"report_tokens: {token} needs a non-negative kwh_moved, and "
                          f"data/behavior_rebuild.json records {moved!r}")
    if moved == 0:
        return f"{subject} moves no energy, so it has no delay to report."
    hours = delay.get("delay_hours_per_kwh") or {}
    figures = (hours.get("median"), hours.get("p90"), hours.get("max"),
               delay.get("kwh_delayed_over_12h"), delay.get("kwh_delayed_over_24h"),
               delay.get("kwh_placed_earlier_than_source"),
               delay.get("kwh_placed_by_backward_search"))
    if not _finite(*figures):
        raise SystemExit(f"report_tokens: {token} needs the delay distribution of a "
                          "scenario that moved energy, and data/behavior_rebuild.json "
                          f"records {figures}")
    median, p90, longest, over12, over24, earlier, backward = figures
    if earlier == 0:
        early = "It places no energy earlier than its source."
    elif earlier == backward:
        early = ("A backward search from the end of the window places "
                 f"{earlier:,.1f} kWh earlier than its source.")
    else:
        early = (f"It places {earlier:,.1f} kWh earlier than its source; a backward search "
                 f"from the end of the window places {backward:,.1f} kWh.")
    return (f"Per moved kWh, the delay from source to destination interval has a median of "
            f"{median:g} hours, a 90th percentile of {p90:g} and a maximum of {longest:g}. "
            f"It places {over12:,.1f} kWh more than 12 hours later and {over24:,.1f} kWh "
            f"more than 24 hours later. {early}")


def _ev_shift_delay_full(ctx):
    token = "EV_SHIFT_DELAY_FULL"
    node, phrase = _shift_assumptions(token, "a")
    if node is None:
        return phrase
    delay = node.get("shift_delay") or {}
    pools, detected, moved = (delay.get("pools_moved"), node.get("sessions_detected"),
                              delay.get("kwh_moved"))
    if not _finite(pools, detected, moved) or not 0 <= pools <= detected:
        raise SystemExit(f"report_tokens: {token} needs the sessions that hold moved energy "
                          "to be a count within the detected sessions, and "
                          f"data/behavior_rebuild.json records {pools!r} of {detected!r}")
    if moved == 0:
        return _shift_delay_sentences(token, delay, "The full case")
    return (f"The full case moves {moved:,.1f} kWh held by {pools:,} of the {detected:,} "
            f"sessions. {_shift_delay_sentences(token, delay, 'The full case')}")


def _ev_shift_partial_draw(ctx):
    token = "EV_SHIFT_PARTIAL_DRAW"
    node, phrase = _shift_assumptions(token, "b")
    if node is None:
        return phrase
    delay = node.get("shift_delay") or {}
    scenario = _json("behavior_rebuild.json")["scenarios"]["b"]
    # The scenario block is a stub wherever the assumptions block is; an
    # artifact that stubs only one of the two still gets the stub's answer.
    applies, reason = _applicability(scenario)
    if not applies:
        return _does_not_apply(reason)
    share, selected, detected, pools, moved = (
        node.get("selection_probability"), node.get("sessions_selected"),
        node.get("sessions_detected"), delay.get("pools_moved"), delay.get("kwh_moved"))
    shape_ok = (node.get("selection") == "single seeded draw"
                and node.get("selection_draws_run") == 1
                and _finite(share, selected, detected, pools, moved)
                and 0 <= pools <= selected <= detected
                # One derived from the other: the scenario block repeats both counts.
                and scenario.get("sessions_selected") == selected
                and scenario.get("sessions_moved") == pools)
    if not shape_ok:
        raise SystemExit(
            f"report_tokens: {token} states one seeded draw, the sessions it selects and "
            "the selected sessions that hold moved energy. data/behavior_rebuild.json "
            f"records selection {node.get('selection')!r}, draws "
            f"{node.get('selection_draws_run')!r}, selected {selected!r} of {detected!r}, "
            f"moved pools {pools!r}, and scenarios.b counts "
            f"{scenario.get('sessions_selected')!r} and {scenario.get('sessions_moved')!r}, "
            "which that sentence does not describe")
    return (f"The {share * 100:g}% figure is one seeded draw; it is not an average across "
            f"draws. It selects {selected:,} of the {detected:,} sessions, and {pools:,} of "
            f"them hold the {moved:,.1f} kWh it moves.")


def _house_shift_basis(ctx):
    token = "HOUSE_SHIFT_BASIS"
    node, phrase = _shift_assumptions(token, "c")
    if node is None:
        return phrase
    share = node.get("movable_share")
    moved = (node.get("house_shift_delay") or {}).get("kwh_moved")
    if (node.get("movable_share_basis") != "assumed"
            or node.get("appliances_identified") is not False
            or not _finite(share, moved)):
        raise SystemExit(
            f"report_tokens: {token} states an assumed house-load share with no appliance "
            "identified. data/behavior_rebuild.json:scenario_assumptions.c records basis "
            f"{node.get('movable_share_basis')!r}, appliances_identified "
            f"{node.get('appliances_identified')!r}, share {share!r} and kWh {moved!r}, "
            "which that sentence does not describe")
    return (f"The {share * 100:g}% house-load case moves {moved:,.1f} kWh on an assumed "
            "share, with no appliance identified.")


def _free_fix_scenario_limit(ctx):
    """What the free-change saving is, beside each place the page states it.

    The saving belongs to the scenario packages.LOW prices. That scenario
    moves energy to any later cheap interval with room. It is not the saving
    of one charging schedule or one appliance timer, and the sentence says
    so. Three renderings, by what the scenario moves."""
    token = "FREE_FIX_SCENARIO_LIMIT"
    key = _free_fix_scenario_key(token)
    _fix_name, _noun, moves_ev, _short = _free_fix_move(token, key)
    node, _phrase = _shift_assumptions(token, key)
    if node is None or node.get("kind") != "compliance scenario":
        raise SystemExit(
            f"report_tokens: {token} calls the free change a compliance scenario, and "
            f"data/behavior_rebuild.json:scenario_assumptions.{key} does not record one")
    house = key in ("c", "d")
    if moves_ev and not _ev_scenario_is_unrestricted(node):
        raise SystemExit(
            f"report_tokens: {token} states that the model applies no trip deadline and no "
            f"vehicle-availability check. data/behavior_rebuild.json:scenario_assumptions."
            f"{key} records trip_deadline_enforced {node.get('trip_deadline_enforced')!r} "
            f"and vehicle_availability_modeled {node.get('vehicle_availability_modeled')!r}")
    if house and not (node.get("movable_share_basis") == "assumed"
                      and node.get("appliances_identified") is False
                      and node.get("deadline_enforced") is False):
        raise SystemExit(
            f"report_tokens: {token} states an assumed house-load share with no appliance "
            f"and no deadline. data/behavior_rebuild.json:scenario_assumptions.{key} "
            f"records basis {node.get('movable_share_basis')!r}, appliances_identified "
            f"{node.get('appliances_identified')!r} and deadline_enforced "
            f"{node.get('deadline_enforced')!r}")
    if not house:
        return ("The free-change saving is an unrestricted compliance scenario: the model "
                "applies no trip deadline and no vehicle-availability check. The saving "
                "from a specific charging schedule with actual departures is not "
                "determined.")
    if moves_ev:
        return ("The free-change saving is an unrestricted compliance scenario: the model "
                "applies no trip deadline and no vehicle-availability check, and it moves "
                "an assumed share of house load with no appliance identified. The saving "
                "from a specific schedule is not determined.")
    return ("The free-change saving is a compliance scenario on an assumed share of house "
            "load: the model identifies no appliance and applies no deadline. The saving "
            "from a specific appliance schedule is not determined.")


_tok("EV_SHIFT_COMPLIANCE_BASIS", phrase=True, kind="derived", get=_ev_shift_compliance_basis,
     sources=["data/behavior_rebuild.json:scenario_assumptions.a",
              "data/behavior_rebuild.json:scenario_assumptions.b"])
_tok("EV_SHIFT_DELAY_FULL", phrase=True, kind="derived", get=_ev_shift_delay_full,
     sources=["data/behavior_rebuild.json:scenario_assumptions.a.shift_delay",
              "data/behavior_rebuild.json:scenario_assumptions.a.sessions_detected"])
_tok("EV_SHIFT_PARTIAL_DRAW", phrase=True, kind="derived", get=_ev_shift_partial_draw,
     sources=["data/behavior_rebuild.json:scenario_assumptions.b",
              "data/behavior_rebuild.json:scenarios.b.sessions_selected",
              "data/behavior_rebuild.json:scenarios.b.sessions_moved"])
_tok("HOUSE_SHIFT_BASIS", phrase=True, kind="derived", get=_house_shift_basis,
     sources=["data/behavior_rebuild.json:scenario_assumptions.c"])
_tok("FREE_FIX_SCENARIO_LIMIT", phrase=True, kind="derived", get=_free_fix_scenario_limit,
     sources=["data/package_results.json:packages.LOW.free_fix_scenario",
              "data/behavior_rebuild.json:scenario_assumptions.<that scenario>"])


# ---------------------------------------------------------------------------
# Issue #321, review 3: balances before settlement, where the shifted energy
# comes from, the high-power exclusion, expansion headroom, the archived
# charger comparison and the difference between the two billing methods.
#
# Each token reads one committed record, checks the fields its sentence
# depends on against each other, and refuses a record its sentence does not
# describe. A household with no EV gets the artifact's own stub reason.
# ---------------------------------------------------------------------------
def _package_record(token):
    """data/package_results.json, with the label that makes every bill figure
    in it a balance before settlement."""
    doc = _json("package_results.json")
    label = doc.get("quantity_label")
    labeled = isinstance(label, str) and bool(label.strip())
    if doc.get("settlement_modeled") is not False or not labeled:
        raise SystemExit(
            f"report_tokens: {token} labels the package totals as modeled balances before "
            "settlement. data/package_results.json records settlement_modeled "
            f"{doc.get('settlement_modeled')!r} and {'a' if labeled else 'no'} "
            "quantity_label, which that label does not describe. Regenerate it with "
            "analysis/package_results.py")
    return doc


def _package_balance(name):
    """A package's balance, checked against the baseline less its saving."""
    def get(ctx):
        token = f"PACKAGE_{name}_BALANCE"
        doc = _package_record(token)
        package = (doc.get("packages") or {}).get(name) or {}
        baseline, saving, balance = (doc.get("model_baseline_current_rates"),
                                     package.get("savings_yr"),
                                     package.get("projected_bill_current_rates_yr"))
        # One derived from the other: three whole-dollar roundings of one run.
        if not _finite(baseline, saving, balance) or abs(baseline - saving - balance) > 1.5:
            raise SystemExit(
                f"report_tokens: {token} states the {name} package balance, which is the "
                "no-change balance less the package saving. data/package_results.json "
                f"records baseline {baseline!r}, saving {saving!r} and balance {balance!r}, "
                "which do not agree")
        return _usd0_signed(balance)
    return get


def _package_baseline_balance(ctx):
    doc = _package_record("PACKAGE_BASELINE_BALANCE")
    baseline = doc.get("model_baseline_current_rates")
    if not _finite(baseline):
        raise SystemExit("report_tokens: PACKAGE_BASELINE_BALANCE needs data/"
                          "package_results.json:model_baseline_current_rates, and the "
                          f"artifact records {baseline!r}")
    return _usd0_signed(baseline)


def _package_balance_label(ctx):
    _package_record("PACKAGE_BALANCE_LABEL")
    return "Modeled annual balance before settlement"


def _package_settlement_limit(ctx):
    _package_record("PACKAGE_SETTLEMENT_LIMIT")
    return ("Both figures are signed annual balances before settlement. Neither is a "
            "payable bill, and the settled amount is not determined.")


_tok("PACKAGE_BALANCE_LABEL", phrase=True, kind="derived", get=_package_balance_label,
     sources=["data/package_results.json:settlement_modeled",
              "data/package_results.json:quantity_label"])
_tok("PACKAGE_SETTLEMENT_LIMIT", phrase=True, kind="derived", get=_package_settlement_limit,
     sources=["data/package_results.json:settlement_modeled",
              "data/package_results.json:quantity_label"])
_tok("PACKAGE_BASELINE_BALANCE", dim="$", kind="derived", get=_package_baseline_balance,
     sources=["data/package_results.json:model_baseline_current_rates"])
for _name in ("LOW", "MID"):
    _tok(f"PACKAGE_{_name}_BALANCE", dim="$", kind="derived", get=_package_balance(_name),
         sources=[f"data/package_results.json:packages.{_name}."
                  "projected_bill_current_rates_yr",
                  "data/package_results.json:settlement_modeled"])


# ---- where the shifted EV energy comes from, and where it lands --------------
_SOURCE_BANDS = ("on_peak", "off_peak_9pm_to_midnight", "off_peak_other_hours",
                 "super_off_peak")
_DESTINATION_GROUPS = ("super_off_peak_midnight_to_6am", "super_off_peak_6am_to_2pm",
                       "not_super_off_peak")
_TENTH_KWH_SUM = 0.15 + 1e-9   # three figures, each rounded to a tenth of a kWh


def _stub_sentence(reason):
    """A whole sentence for a record the artifact publishes as not
    applicable. It names no subject: on a household with no EV the sentence
    must not mention one, and the artifact's reason says what is absent."""
    return "This record is not applicable to this household" + (
        f" — {reason.rstrip('.')}." if reason else ".")


def _ev_shift_band_split(ctx):
    """The full case's kWh by source band and by destination group, and the
    statement that no dollar share per band exists."""
    token = "EV_SHIFT_BAND_SPLIT"
    split = _json("behavior_rebuild.json").get("ev_shift_band_split")
    if not isinstance(split, dict):
        raise SystemExit(f"report_tokens: {token} needs data/behavior_rebuild.json:"
                          "ev_shift_band_split, and the artifact has none. Regenerate it "
                          "with analysis/behavior_rebuild.py")
    applies, reason = _applicability(split)
    if not applies:
        return _stub_sentence(reason)
    case = split.get("a")
    dollars = (split.get("dollar_attribution") or {}).get("per_band_dollar_share")
    source = case.get("source_kwh_by_band") if isinstance(case, dict) else None
    placed = case.get("destination_kwh_by_group") if isinstance(case, dict) else None
    ok = (dollars == "not_determined" and isinstance(source, dict)
          and isinstance(placed, dict) and tuple(source) == _SOURCE_BANDS
          and tuple(placed) == _DESTINATION_GROUPS)
    if ok:
        total, placed_total = case.get("source_kwh_total"), case.get("destination_kwh_total")
        figures = (*source.values(), *placed.values(), total, placed_total,
                   case.get("kwh_unplaced"))
        ok = (_finite(*figures) and min(figures) >= 0
              # The shift moves energy INTO super-off-peak, conserving it.
              and source["super_off_peak"] == 0 and placed["not_super_off_peak"] == 0
              and case["kwh_unplaced"] == 0
              and abs(sum(source.values()) - total) <= _TENTH_KWH_SUM
              and abs(sum(placed.values()) - placed_total) <= _TENTH_KWH_SUM
              and total == placed_total)
    if ok:
        delay, _phrase = _shift_assumptions(token, "a")
        moved = ((delay or {}).get("shift_delay") or {}).get("kwh_moved")
        ok = moved == total
    if not ok:
        raise SystemExit(
            f"report_tokens: {token} states the full case's kWh by source band and by "
            "destination group, all placed in super-off-peak, with no dollar share per "
            "band. data/behavior_rebuild.json:ev_shift_band_split records "
            f"a={case!r} and per_band_dollar_share {dollars!r}, which that sentence does "
            "not describe")
    priced = ("The model re-bills the combined shift once. The dollar share of each time "
              "band is not determined, and kWh shares are not dollar shares.")
    if total == 0:
        return f"The full case moves no energy, so it has no band split. {priced}"
    on, late, other = (source["on_peak"], source["off_peak_9pm_to_midnight"],
                       source["off_peak_other_hours"])
    night, day = (placed["super_off_peak_midnight_to_6am"],
                  placed["super_off_peak_6am_to_2pm"])
    return (f"The full case takes {on:,.1f} kWh from on-peak, {late:,.1f} kWh from off-peak "
            f"intervals between 9pm and midnight, and {other:,.1f} kWh from other off-peak "
            f"hours. Those are {on / total * 100:.1f}%, {late / total * 100:.1f}% and "
            f"{other / total * 100:.1f}% of the {total:,.1f} kWh it moves. It places "
            f"{night:,.1f} kWh in super-off-peak intervals between midnight and 6am and "
            f"{day:,.1f} kWh in super-off-peak intervals between 6am and 2pm. {priced}")


_tok("EV_SHIFT_BAND_SPLIT", phrase=True, kind="derived", get=_ev_shift_band_split,
     sources=["data/behavior_rebuild.json:ev_shift_band_split.a",
              "data/behavior_rebuild.json:ev_shift_band_split.dollar_attribution",
              "data/behavior_rebuild.json:scenario_assumptions.a.shift_delay.kwh_moved"])


# ---- the battery's high-power exclusion is not the EV session detector -------
_HIGH_POWER_BANDS = ("on_peak", "off_peak_9pm_to_midnight", "off_peak_other_hours",
                     "super_off_peak")


def _high_power(token):
    """(threshold kW, {band: record}) or (None, stub sentence)."""
    block = _json("behavior_rebuild.json").get("high_power_intervals")
    if not isinstance(block, dict):
        raise SystemExit(f"report_tokens: {token} needs data/behavior_rebuild.json:"
                          "high_power_intervals, and the artifact has none. Regenerate it "
                          "with analysis/behavior_rebuild.py")
    applies, reason = _applicability(block)
    if not applies:
        return None, _stub_sentence(reason)
    threshold, bands = block.get("threshold_kw"), block.get("by_band")
    ok = (_finite(threshold) and threshold > 0 and isinstance(bands, dict)
          and tuple(bands) == _HIGH_POWER_BANDS)
    for band in (bands.values() if ok else ()):
        figures = (band.get("import_kwh"), band.get("detected_ev_kwh"),
                   band.get("import_kwh_not_moved_by_scenario_a"))
        ok = ok and _finite(*figures) and min(figures) >= 0 and figures[1] <= figures[0] + 0.05
    if ok:
        # One derived from the other: outside super-off-peak the full case
        # moves every detected EV kWh, so what stays is import less detected.
        for name in _HIGH_POWER_BANDS[:3]:
            band = bands[name]
            ok = ok and abs(band["import_kwh"] - band["detected_ev_kwh"]
                            - band["import_kwh_not_moved_by_scenario_a"]) <= _TENTH_KWH_SUM
    if not ok:
        raise SystemExit(
            f"report_tokens: {token} states, per tariff band, the import in intervals at or "
            "above the threshold, the part the session detector calls EV charging and the "
            "part the full case leaves. data/behavior_rebuild.json:high_power_intervals "
            f"records threshold {threshold!r} and by_band {bands!r}, which that sentence "
            "does not describe")
    return threshold, bands


def _high_power_exclusion(ctx):
    token = "HIGH_POWER_EXCLUSION"
    threshold, bands = _high_power(token)
    if threshold is None:
        return bands
    off = [bands["off_peak_9pm_to_midnight"], bands["off_peak_other_hours"]]
    total = sum(b["import_kwh"] for b in off)
    detected = sum(b["detected_ev_kwh"] for b in off)
    stays = sum(b["import_kwh_not_moved_by_scenario_a"] for b in off)
    return (f"The battery model withholds service from every interval that imports at "
            f"{threshold:g} kW or more outside on-peak. That test reads the interval's "
            "whole import and is separate from the EV session detector. Off-peak intervals "
            f"at or above the threshold import {total:,.1f} kWh. The detector assigns "
            f"{detected:,.1f} kWh of that to EV charging, which the full free change moves. "
            f"The other {stays:,.1f} kWh is not detected EV charging and stays in place.")


def _high_power_onpeak(ctx):
    token = "HIGH_POWER_ONPEAK"
    threshold, bands = _high_power(token)
    if threshold is None:
        return bands
    on = bands["on_peak"]
    return (f"Intervals that import at {threshold:g} kW or more hold "
            f"{on['import_kwh']:,.1f} kWh of on-peak import across the model year. The "
            f"session detector assigns {on['detected_ev_kwh']:,.1f} kWh of that to EV "
            f"charging; the other {on['import_kwh_not_moved_by_scenario_a']:,.1f} kWh is not "
            "detected EV charging. No matched re-bill prices moving this load.")


_tok("HIGH_POWER_EXCLUSION", phrase=True, kind="derived", get=_high_power_exclusion,
     sources=["data/behavior_rebuild.json:high_power_intervals.threshold_kw",
              "data/behavior_rebuild.json:high_power_intervals.by_band"])
_tok("HIGH_POWER_ONPEAK", phrase=True, kind="derived", get=_high_power_onpeak,
     sources=["data/behavior_rebuild.json:high_power_intervals.threshold_kw",
              "data/behavior_rebuild.json:high_power_intervals.by_band.on_peak"])


# ---- remaining rooftop expansion headroom ------------------------------------
def _expansion_headroom_limit(ctx):
    token = "EXPANSION_HEADROOM_LIMIT"
    check = _json("marginal_capacity_value.json").get("verdict_check") or {}
    fields = ("remaining_expansion_headroom", "added_kw_within_remaining_allowance",
              "loss_of_existing_tariff_treatment_if_exceeded")
    kw = check.get("priced_increment_kw")
    if any(check.get(f) != "not_determined" for f in fields) or not _finite(kw) or kw <= 0:
        raise SystemExit(
            f"report_tokens: {token} states that remaining expansion headroom, the fit of "
            "the priced increment and the effect of exceeding the allowance are not "
            "determined. data/marginal_capacity_value.json:verdict_check records "
            f"{ {f: check.get(f) for f in fields} } and priced_increment_kw {kw!r}, which "
            "that sentence does not describe")
    return ("Remaining headroom under the tariff's expansion allowance is not determined, "
            f"and neither is whether the priced {kw:g} kW fits within it. Whether exceeding "
            "the allowance ends the existing array's tariff treatment is also not "
            "determined.")


_tok("EXPANSION_HEADROOM_LIMIT", phrase=True, kind="derived", get=_expansion_headroom_limit,
     sources=["data/marginal_capacity_value.json:verdict_check.remaining_expansion_headroom",
              "data/marginal_capacity_value.json:verdict_check."
              "added_kw_within_remaining_allowance",
              "data/marginal_capacity_value.json:verdict_check."
              "loss_of_existing_tariff_treatment_if_exceeded"])


# ---- the archived charger comparison, with the detector it was recorded on ---
def _ev_charger_comparison(ctx):
    """The wall-charger check, labeled with the detector run that produced it.

    The comparison is an archived record. extra_results.py states which
    detector run it was recorded against and whether that run equals the
    current detector, and this sentence follows that record: it never gives
    the archived agreement to the current detector."""
    token = "EV_CHARGER_COMPARISON"
    doc = _json("extra_results.json")
    prov = doc.get("provenance") or {}
    compared = prov.get("ev_fleet_detector_comparison") or {}
    status = compared.get("status")
    if status == "not_applicable":
        return _stub_sentence(str(compared.get("reason", "")).strip())
    recorded = ((prov.get("keys") or {}).get("ev_fleet") or {}).get("recorded_against_detector")
    clean = (((doc.get("ev_fleet") or {}).get("wall_charger_daily") or {})
             .get("clean_window_jul1_20") or {})
    stored, current = compared.get("stored"), compared.get("current")
    matches = compared.get("archived_record_matches_current_detector")
    figures = (clean.get("charger_kwh"), clean.get("detector_kwh"), clean.get("agreement"),
               clean.get("daily_correlation_r"), clean.get("mean_abs_daily_diff_kwh"))
    ok = (status in ("available", "unavailable") and isinstance(matches, bool)
          and isinstance(stored, dict) and isinstance(current, dict) and recorded == stored
          and _finite(*figures, stored.get("sessions"), current.get("sessions"))
          and min(figures) > 0
          # One derived from the other: the record matches only on equal figures.
          and matches == (stored == current))
    if not ok:
        raise SystemExit(
            f"report_tokens: {token} states the archived charger comparison and the "
            "detector run it was recorded against. data/extra_results.json records the "
            f"clean window {clean!r}, recorded_against_detector {recorded!r} and "
            f"ev_fleet_detector_comparison {compared!r}, which that sentence does not "
            "describe")
    charger, detector, agreement, corr, daily = figures
    head = (f"An archived record compares {charger:,.1f} kWh from the wall charger with "
            f"{detector:,.1f} kWh from ")
    tail = (f"{agreement * 100:.1f}% aggregate agreement, with daily correlation r = "
            f"{corr:g}. Its daily errors average {daily:g} kWh.")
    # The record's own note on the rows after its clean window. Its presence
    # is what this sentence reports; its wording stays in the artifact.
    wall = (doc.get("ev_fleet") or {}).get("wall_charger_daily") or {}
    if str(wall.get("tail_note", "")).strip():
        tail += " The record limits this comparison to its clean window and excludes later rows."
    if matches:
        return (f"{head}a detector run of {stored['sessions']:,} sessions, the same session "
                f"count and energy as the current detector: {tail}")
    return (f"{head}an earlier detector run of {stored['sessions']:,} sessions: {tail} "
            f"Agreement for the current {current['sessions']:,}-session detector is not "
            "determined.")


_tok("EV_CHARGER_COMPARISON", phrase=True, kind="derived", get=_ev_charger_comparison,
     sources=["data/extra_results.json:ev_fleet.wall_charger_daily.clean_window_jul1_20",
              "data/extra_results.json:ev_fleet.wall_charger_daily.tail_note",
              "data/extra_results.json:provenance.keys.ev_fleet.recorded_against_detector",
              "data/extra_results.json:provenance.ev_fleet_detector_comparison"])


# ---------------------------------------------------------------------------
# Issue #321, review 4: the furnace payback over EVERY published schedule
# case, the gas summary by period kind, the stretch saving, and three
# sentences that used to be typed beside figures they contradicted.
# ---------------------------------------------------------------------------
_HP_SCHEDULES = (("uniform", "uniform"), ("off_peak", "super-off-peak"),
                 ("on_peak", "on-peak"))
_HP_COST_BASES = (("marginal_over_ac_replacement", "extra cost over an AC replacement"),
                  ("standalone", "standalone cost"))


def _hp_schedule_cases(token, doc, cases_key, shortest_key):
    """{cost basis: {"install", "life", "rows", "best", "best_uniform"}} for
    one price basis. Every case's payback is recomputed from its install cost
    and saving, every within-life flag from its payback and the useful life,
    and the artifact's own summary (the shortest payback, the cases inside
    the life, the cases with no payback) from the cases. A summary the cases
    contradict is refused, so the "shortest payback" sentence can never
    describe a subset of the published schedules."""
    cases, shortest, life = doc.get(cases_key), doc.get(shortest_key), doc.get("npv_horizon_years")

    def refuse(why):
        raise SystemExit(
            f"report_tokens: {token} states the furnace payback on every published "
            f"schedule case and which cases fall within the equipment's useful life. "
            f"data/{_HP_FILE}:{cases_key} and {shortest_key} do not describe that: {why}")

    if not isinstance(cases, dict) or not isinstance(shortest, dict) \
            or not _finite(life) or life <= 0:
        refuse(f"the cases, their summary or npv_horizon_years ({life!r}) is missing")
    out = {}
    for basis, _label in _HP_COST_BASES:
        rec = shortest.get(basis)
        if not isinstance(rec, dict):
            refuse(f"no summary for the {basis} cost basis")
        install = rec.get("install_cost_usd")
        if rec.get("useful_life_years") != life or not _finite(install) or install <= 0:
            refuse(f"{basis} records useful life {rec.get('useful_life_years')!r} beside "
                   f"npv_horizon_years {life!r}, and install cost {install!r}")
        rows = []
        for cop_key, cop_label in _HP_COPS:
            for sched_key, sched_label in _HP_SCHEDULES:
                entry = (cases.get(cop_key) or {}).get(sched_key)
                node = entry.get(basis) if isinstance(entry, dict) else None
                if not isinstance(node, dict):
                    refuse(f"no {basis} record for {cop_key}/{sched_key}")
                gas, increase, net = (entry.get("annual_gas_savings_usd"),
                                      entry.get("annual_electric_cost_increase_usd"),
                                      entry.get("annual_net_savings_usd"))
                if not _finite(gas, increase, net) or round((gas - increase) * 100) != round(net * 100):
                    refuse(f"{cop_key}/{sched_key}: avoided gas {gas!r} less added "
                           f"electricity {increase!r} is not the net saving {net!r}")
                years = _step_payback(token, f"the {cop_key}/{sched_key} {basis} payback",
                                      node, "status", "payback_years", net, install)
                within = bool(net > 0 and install / net <= life)
                if node.get("within_useful_life") is not within:
                    refuse(f"{cop_key}/{sched_key}/{basis}: within_useful_life is "
                           f"{node.get('within_useful_life')!r}, and ${install:,.0f} over "
                           f"${net:,.2f}/yr against {life} years gives {within}")
                rows.append({"cop": cop_key, "cop_label": cop_label, "schedule": sched_key,
                             "schedule_label": sched_label, "net": net, "years": years,
                             "within": within, "npv": node.get("npv")})
        by_case = {(r["cop"], r["schedule"]): r for r in rows}

        def listed(key):
            items = rec.get(key)
            if not isinstance(items, list):
                refuse(f"{basis}.{key} is not a list")
            return sorted((c.get("cop"), c.get("schedule")) for c in items)

        paying = [r for r in rows if r["net"] > 0]
        if (rec.get("cases_published") != len(rows)
                or listed("cases_within_useful_life") != sorted(k for k, r in by_case.items()
                                                                if r["within"])
                or listed("cases_with_no_payback") != sorted(k for k, r in by_case.items()
                                                             if r["net"] <= 0)):
            refuse(f"the {basis} summary lists cases the nine schedule cases do not give")

        def summary_row(summary, pool, what):
            """The row a summary names, after checking it is the shortest of `pool`."""
            if not pool:
                if not isinstance(summary, dict) or summary.get("payback_years", "absent") is not None \
                        or summary.get("within_useful_life") is not False:
                    refuse(f"{basis}: {what} records {summary!r} with no paying case")
                return None
            schedule = summary.get("schedule", "uniform") if isinstance(summary, dict) else None
            row = by_case.get((summary.get("cop"), schedule)) if isinstance(summary, dict) else None
            best = min(install / r["net"] for r in pool)
            if (row is None or row not in pool or install / row["net"] > best + 1e-9
                    or summary.get("payback_years") != row["years"]
                    or summary.get("within_useful_life") is not row["within"]):
                refuse(f"{basis}: {what} records {summary!r}, which is not the shortest "
                       "payback among its cases")
            return row

        out[basis] = {
            "install": install, "life": life, "rows": rows,
            "best": summary_row(rec, paying, "the shortest payback over all cases"),
            "best_uniform": summary_row(rec.get("shortest_uniform_schedule"),
                                        [r for r in paying if r["schedule"] == "uniform"],
                                        "shortest_uniform_schedule")}
    return out


def _hp_case_name(r):
    return f"the {r['schedule_label']} schedule at COP {r['cop_label']}"


def _hp_cases_by_schedule(rows, with_years=False):
    """"the on-peak schedule at COP 3.5, 4.2 and 2.8": cases grouped by
    schedule, in the order the schedules are published."""
    groups = {}
    for r in rows:
        cop = f"{r['cop_label']} ({r['years']:.1f} years)" if with_years else r["cop_label"]
        groups.setdefault(r["schedule_label"], []).append(cop)
    return _join_and([f"the {schedule} schedule at COP {_join_and(cops)}"
                      for schedule, cops in groups.items()])


def _hp_schedule_sentences(token, data, lead, close=""):
    parts = [lead]
    for i, (basis, label) in enumerate(_HP_COST_BASES):
        d = data[basis]
        life, n = d["life"], len(d["rows"])
        cost = f"the ${d['install']:,.0f} {label}"
        u = d["best_uniform"]
        if u is None:
            uniform = "no uniform-schedule case has a payback"
        else:
            side = "within" if u["within"] else "longer than"
            uniform = (f"the shortest uniform-schedule payback is {u['years']:.1f} years, at "
                       f"COP {u['cop_label']}, {side} the study's {life:g}-year useful life")
        parts.append(f"On {cost}, {uniform}.")
        within = [r for r in d["rows"] if r["within"]]
        if within:
            verb = "repays" if len(within) == 1 else "repay"
            parts.append(f"Of the {n} published schedule cases, {len(within)} {verb} that "
                         f"cost within {life:g} years: "
                         f"{_hp_cases_by_schedule(within, with_years=True)}.")
        elif d["best"] is not None:
            b = d["best"]
            parts.append(f"No published schedule case repays that cost within {life:g} "
                         f"years; the shortest payback is {b['years']:.1f} years, on "
                         f"{_hp_case_name(b)}.")
        else:
            parts.append("No published schedule case has a payback on that cost.")
        none = [r for r in d["rows"] if r["years"] is None]
        if i == 0 and none:   # a saving that is not positive is the same on both costs
            verb = "has" if len(none) == 1 else "have"
            parts.append(f"With no positive saving, {len(none)} {verb} no payback: "
                         f"{_hp_cases_by_schedule(none)}.")
    return " ".join(parts + ([close] if close else []))


def _hp_schedule_payback_statement(ctx):
    token = "HP_SCHEDULE_PAYBACK_STATEMENT"
    doc = _json(_HP_FILE)
    applies, reason = _applicability(doc)
    if not applies:
        return _stub_sentence(reason)
    data = _hp_schedule_cases(token, doc, "payback_by_schedule_case",
                              "shortest_payback_over_all_published_cases")
    return _hp_schedule_sentences(
        token, data, "Simple payback depends on the heating schedule.",
        "The household's actual heating schedule is not determined.")


def _hp_matched_schedule_payback_statement(token, doc):
    data = _hp_schedule_cases(
        token, doc, f"payback_by_schedule_case_{_MATCHED_BASIS}",
        f"shortest_payback_over_all_published_cases_{_MATCHED_BASIS}")
    return _hp_schedule_sentences(
        token, data, f"On the matched {_matched_basis_date(token, doc)} basis the same "
                     "cases give these paybacks.")


def _npv_pair(token, npv, keys):
    values = [npv.get(k) if isinstance(npv, dict) else None for k in keys]
    if not _finite(*values):
        raise SystemExit(f"report_tokens: {token} needs a net present value at each discount "
                          f"rate ({keys}), and data/{_HP_FILE} records {npv!r}")
    return values


def _whole_dollars_signed(v):
    return f"−${-v:,.0f}" if v < 0 else f"+${v:,.0f}" if v > 0 else "$0"


def _hp_npv_statement(ctx):
    """The net present value of the furnace's extra cost over an AC
    replacement, schedule by schedule: the uniform schedule at each COP, and
    every case whose simple payback falls within the useful life. Each figure
    belongs to the schedule it was computed on, and the sentence names it."""
    token = "HP_NPV_STATEMENT"
    doc = _json(_HP_FILE)
    applies, reason = _applicability(doc)
    if not applies:
        return _stub_sentence(reason)
    data = _hp_schedule_cases(token, doc, "payback_by_schedule_case",
                              "shortest_payback_over_all_published_cases")
    d = data[_HP_COST_BASES[0][0]]
    rates = doc.get("discount_rates")
    if not isinstance(rates, list) or not rates or not _finite(*rates):
        raise SystemExit(f"report_tokens: {token} needs data/{_HP_FILE}:discount_rates, "
                          f"and the artifact records {rates!r}")
    keys = [f"{round(r * 100):g}pct" for r in rates]
    rate_text = _join_and([f"{round(r * 100):g}%" for r in rates])
    life = d["life"]

    def figures(r):
        return _join_and([_whole_dollars_signed(v) for v in _npv_pair(token, r["npv"], keys)])

    uniform = [r for r in d["rows"] if r["schedule"] == "uniform"]
    priced = [r for r in uniform if r["years"] is not None]
    if not priced:
        first = (f"No uniform-schedule case has a positive saving, so none has a net present "
                 f"value on the ${d['install']:,.0f} {_HP_COST_BASES[0][1]}.")
    else:
        negative = all(v < 0 for r in priced for v in _npv_pair(token, r["npv"], keys))
        every = len(priced) == len(uniform)
        claim = ("is negative at every COP" if negative and every
                 else "is negative at each COP that has a saving" if negative
                 else "takes these values")
        first = (f"Over the study's {life:g}-year useful life, the uniform-schedule net "
                 f"present value of the ${d['install']:,.0f} {_HP_COST_BASES[0][1]} {claim}. "
                 f"At {rate_text} discount rates it is "
                 + _join_and([f"{figures(r)} at COP {r['cop_label']}" for r in priced]) + ".")
    within = [r for r in d["rows"] if r["within"]]
    if not within:
        return first
    negative = all(v < 0 for r in within for v in _npv_pair(token, r["npv"], keys))
    noun = "case that repays" if len(within) == 1 else "cases that repay"
    verb = ("also has" if len(within) == 1 else "also have") if negative else (
        "has" if len(within) == 1 else "have")
    kind = "a negative net present value" if negative else "these net present values"
    if negative and len(within) > 1:
        kind = "negative net present values"
    second = (f"The {len(within)} {noun} within {life:g} years on simple payback {verb} "
              f"{kind} at those rates: "
              + _join_and([f"{figures(r)} for {_hp_case_name(r)}" for r in within]) + ".")
    return f"{first} {second}"


_tok("HP_SCHEDULE_PAYBACK_STATEMENT", phrase=True, kind="derived",
     get=_hp_schedule_payback_statement,
     sources=[f"data/{_HP_FILE}:payback_by_schedule_case",
              f"data/{_HP_FILE}:shortest_payback_over_all_published_cases"])
_tok("HP_MATCHED_SCHEDULE_PAYBACK_STATEMENT", phrase=True, kind="derived",
     get=_matched_token(_HP_FILE, _hp_matched_schedule_payback_statement)(
         "HP_MATCHED_SCHEDULE_PAYBACK_STATEMENT"),
     sources=[f"data/{_HP_FILE}:price_basis.matched_june2026_basis.status",
              f"data/{_HP_FILE}:payback_by_schedule_case_matched_june2026_basis",
              f"data/{_HP_FILE}:shortest_payback_over_all_published_cases_"
              "matched_june2026_basis"])
_tok("HP_NPV_STATEMENT", phrase=True, kind="derived", get=_hp_npv_statement,
     sources=[f"data/{_HP_FILE}:payback_by_schedule_case.<cop>.<schedule>."
              "marginal_over_ac_replacement.npv",
              f"data/{_HP_FILE}:discount_rates", f"data/{_HP_FILE}:npv_horizon_years"])


# ---- gas use by period kind ---------------------------------------------------
def _month_name(token, iso_month):
    try:
        when = dt.date.fromisoformat(f"{iso_month}-01")
    except (TypeError, ValueError):
        raise SystemExit(f"report_tokens: {token} needs a calendar month as YYYY-MM, and "
                          f"data/{_ENDGAME_FILE} records {iso_month!r}") from None
    return f"{when:%B} {when.year}"


def _gas_usage_by_period_kind(ctx):
    """Statement periods and calendar months, each under its own label.

    A statement period is the printed service period a statement billed. A
    calendar month is the daily meter readings summed by month. The two give
    different therms for "January", and statement dollars belong with
    statement therms. Each extreme the sentence names is recomputed here from
    the artifact's own lists."""
    token = "GAS_USAGE_BY_PERIOD_KIND"
    node, reason = _gas_section(_ENDGAME_FILE, "gas_usage_by_period_kind")
    if node is None:
        return _stub_sentence(reason)
    st, cal = node.get("statement_period_therms"), node.get("calendar_month_meter_therms")

    def refuse(why):
        raise SystemExit(
            f"report_tokens: {token} states gas use by statement period and by calendar "
            f"month. data/{_ENDGAME_FILE}:gas_usage_by_period_kind does not describe that: "
            f"{why}")

    if not isinstance(st, dict) or not isinstance(cal, dict):
        refuse("statement_period_therms or calendar_month_meter_therms is missing")
    rows, months = st.get("statements"), cal.get("months")
    if not isinstance(rows, list) or len(rows) < 3 or not isinstance(months, list):
        refuse("the statement list or the month list is missing")
    therms = [r.get("therms") for r in rows]
    usd = [r.get("billed_usd") for r in rows]
    if not _finite(*therms, *usd, st.get("annual_therms"), st.get("annual_billed_usd")):
        refuse("a statement has no therms or no billed amount")
    ranked = sorted(rows, key=lambda r: -r["therms"])
    if (st.get("agrees_with_gas_bill_summary_csv") is not True
            or round(sum(therms) * 10) != round(st["annual_therms"] * 10)
            or round(sum(usd) * 100) != round(st["annual_billed_usd"] * 100)
            or ranked[0]["therms"] == ranked[1]["therms"]
            or ranked[1]["therms"] == ranked[2]["therms"]
            or ranked[-1]["therms"] == ranked[-2]["therms"]
            or [st.get(k) for k in ("highest", "second_highest", "lowest")]
            != [ranked[0], ranked[1], ranked[-1]]):
        refuse("the statement totals or its highest, second-highest and lowest periods do "
               "not follow from the statements it lists")
    complete = [m for m in months if m.get("complete_month") is True]
    partial = [m for m in months if m.get("complete_month") is not True]
    month_therms = [m.get("therms") for m in months]
    if not _finite(*month_therms, cal.get("total_therms")) or len(complete) < 3:
        refuse("a calendar month has no therms, or fewer than three months are complete")
    by_use = sorted(complete, key=lambda m: -m["therms"])
    if (cal.get("complete_months") != len(complete)
            or sorted(cal.get("partial_months") or []) != sorted(m.get("month") for m in partial)
            or round(sum(month_therms) * 10) != round(cal["total_therms"] * 10)
            or by_use[0]["therms"] == by_use[1]["therms"]
            or by_use[1]["therms"] == by_use[2]["therms"]
            or by_use[-1]["therms"] == by_use[-2]["therms"]
            or [cal.get(k) for k in ("highest_complete_month", "second_highest_complete_month",
                                     "lowest_complete_month")]
            != [by_use[0], by_use[1], by_use[-1]]):
        refuse("the calendar-month total or its highest, second-highest and lowest complete "
               "months do not follow from the months it lists")
    hi, second, lo = ranked[0], ranked[1], ranked[-1]
    tail = ""
    if partial:
        noun = "month" if len(partial) == 1 else "months"
        tail = f", including {len(partial)} partial {noun}"
    return (f"The {len(rows)} statements in the annual gas baseline bill "
            f"{st['annual_therms']:g} therms and ${st['annual_billed_usd']:,.2f}. A "
            "statement period is the printed service period, which differs from a calendar "
            f"month. The lowest statement period bills {lo['therms']:g} therms "
            f"(${lo['billed_usd']:,.2f}); the two highest bill {hi['therms']:g} therms "
            f"(${hi['billed_usd']:,.2f}) and {second['therms']:g} therms "
            f"(${second['billed_usd']:,.2f}). Summed by calendar month, the daily meter "
            f"readings total {cal['total_therms']:,.1f} therms{tail}. Across the "
            f"{len(complete)} complete months they run from {by_use[-1]['therms']:.1f} "
            f"therms in {_month_name(token, by_use[-1]['month'])} to "
            f"{by_use[0]['therms']:.1f} in {_month_name(token, by_use[0]['month'])} and "
            f"{by_use[1]['therms']:.1f} in {_month_name(token, by_use[1]['month'])}. "
            "Statement dollars belong with statement therms.")


_tok("GAS_USAGE_BY_PERIOD_KIND", phrase=True, kind="derived", get=_gas_usage_by_period_kind,
     sources=[f"data/{_ENDGAME_FILE}:gas_usage_by_period_kind.statement_period_therms",
              f"data/{_ENDGAME_FILE}:gas_usage_by_period_kind.calendar_month_meter_therms"])


# ---- the stretch saving: the house-load shift on top of the EV shift ---------
def _house_shift_stretch_saving(ctx):
    """What the assumed house-load shift adds beyond the full EV shift:
    scenarios.c.saved less scenarios.a.saved, two re-billed years of one run.
    A household with no EV has no EV shift to add to, and gets the stub's own
    reason."""
    token = "HOUSE_SHIFT_STRETCH_SAVING"
    ev, reason = _shift_scenario("a")
    if ev is None:
        return _does_not_apply(reason)
    house, reason = _shift_scenario("c")
    if house is None:
        return _does_not_apply(reason)
    a, c = ev.get("saved"), house.get("saved")
    if not _finite(a, c):
        raise SystemExit(f"report_tokens: {token} needs data/behavior_rebuild.json:"
                          f"scenarios.a.saved and scenarios.c.saved, and the artifact "
                          f"records {a!r} and {c!r}")
    return _usd0_signed(round(c * 100 - a * 100) / 100)


_tok("HOUSE_SHIFT_STRETCH_SAVING", dim="$", kind="derived", get=_house_shift_stretch_saving,
     sources=["data/behavior_rebuild.json:scenarios.c.saved",
              "data/behavior_rebuild.json:scenarios.a.saved"])


# ---- three sentences about the free change and the load it moves -------------
def _s5_free_change_lead(ctx):
    """Section 5's second lead sentence. It names charging only for a
    household whose free change moves EV charging; for any other household it
    names the load the change does move, and no vehicle."""
    token = "S5_FREE_CHANGE_LEAD"
    _name, _noun, moves_ev, _short = _free_fix_move(token, _free_fix_scenario_key(token))
    if moves_ev:
        return ("The free schedule change addresses mistimed charging before either storage "
                "purchase.")
    return "The free schedule change moves flexible house load before either storage purchase."


def _ev_offpeak_other_band(ctx):
    """The detected EV charging in off-peak hours other than 9pm to midnight.

    That band mixes morning and afternoon hours, so it does not show how much
    charging ran past the end of the overnight super-off-peak window, and no
    run prices it alone."""
    token = "EV_OFFPEAK_OTHER_BAND"
    split = _json("behavior_rebuild.json").get("ev_shift_band_split")
    if not isinstance(split, dict):
        raise SystemExit(f"report_tokens: {token} needs data/behavior_rebuild.json:"
                          "ev_shift_band_split, and the artifact has none")
    applies, reason = _applicability(split)
    if not applies:
        return _stub_sentence(reason)
    source = (split.get("a") or {}).get("source_kwh_by_band") or {}
    kwh = source.get("off_peak_other_hours")
    definition = str((split.get("band_definitions") or {}).get("off_peak_other_hours", ""))
    dollars = (split.get("dollar_attribution") or {}).get("per_band_dollar_share")
    hours = definition.partition(":")[2].strip()
    if not _finite(kwh) or kwh < 0 or not hours or dollars != "not_determined":
        raise SystemExit(
            f"report_tokens: {token} states the EV kWh in the off-peak hours outside 9pm to "
            "midnight, the hours that band covers, and that its dollar share is not "
            "determined. data/behavior_rebuild.json:ev_shift_band_split records "
            f"{kwh!r} kWh, the definition {definition!r} and per_band_dollar_share "
            f"{dollars!r}, which that sentence does not describe")
    return (f"The detector finds {kwh:,.1f} kWh of EV charging in off-peak hours other than "
            f"9pm to midnight. That band covers {hours}. It combines morning and afternoon "
            "hours, so it does not establish how much charging ran past 6am. The dollar "
            "share of this band is not determined.")


def _high_power_control_summary(ctx):
    """What the free change moves out of the intervals the battery model
    excludes: the detected EV charging, and nothing else."""
    token = "HIGH_POWER_CONTROL_SUMMARY"
    threshold, bands = _high_power(token)
    if threshold is None:
        return bands
    off = [bands["off_peak_9pm_to_midnight"], bands["off_peak_other_hours"]]
    detected = sum(b["detected_ev_kwh"] for b in off)
    stays = sum(b["import_kwh_not_moved_by_scenario_a"] for b in off)
    lead = (f"The battery model withholds service from intervals that import at "
            f"{threshold:g} kW or more outside on-peak.")
    if detected > 0 and stays > 0:
        moved = ("The free schedule change moves only the part of that off-peak load the "
                 "session detector assigns to EV charging; the rest stays in place.")
    elif detected > 0:
        moved = ("The session detector assigns all of that off-peak load to EV charging, "
                 "which the free schedule change moves.")
    else:
        moved = ("The session detector assigns none of that off-peak load to EV charging, "
                 "so the free schedule change leaves it in place.")
    return (f"{lead} {moved} The supporting calculation gives the quantities. The battery "
            "controls need to preserve this exclusion; otherwise the purchase estimate needs "
            "a new simulation.")


_tok("S5_FREE_CHANGE_LEAD", phrase=True, kind="derived", get=_s5_free_change_lead,
     sources=["data/package_results.json:packages.LOW.free_fix_scenario",
              "data/behavior_rebuild.json:detection"])
_tok("EV_OFFPEAK_OTHER_BAND", phrase=True, kind="derived", get=_ev_offpeak_other_band,
     sources=["data/behavior_rebuild.json:ev_shift_band_split.a.source_kwh_by_band."
              "off_peak_other_hours",
              "data/behavior_rebuild.json:ev_shift_band_split.band_definitions",
              "data/behavior_rebuild.json:ev_shift_band_split.dollar_attribution"])
_tok("HIGH_POWER_CONTROL_SUMMARY", phrase=True, kind="derived",
     get=_high_power_control_summary,
     sources=["data/behavior_rebuild.json:high_power_intervals.threshold_kw",
              "data/behavior_rebuild.json:high_power_intervals.by_band"])


# ---- the two billing methods differ in more than their rates -----------------
_CROSSCHECK_PREFIX = "canonical_crosscheck_"


def _engine_difference(ctx):
    """The no-battery difference between the table-rate matrix and the
    bill-derived engine on the one plan both price, with no cause assigned.

    The two methods differ in their rates, in how they treat the import and
    export channels, and in their NBC basis. No run changes one of those at a
    time, so the difference has no attributed cause (issue #321, review 3
    finding 10)."""
    token = "ENGINE_DIFFERENCE_STATEMENT"
    matrix = _json("battery_plan_matrix.json")
    keys = [k for k in matrix if k.startswith(_CROSSCHECK_PREFIX)]
    plans = matrix.get("plans") or {}
    slug = keys[0][len(_CROSSCHECK_PREFIX):] if len(keys) == 1 else None
    plan = [p for p in plans if re.sub(r"[^a-z0-9]+", "_", p.lower()).strip("_") == slug]
    canonical = _json("behavior_rebuild.json")["baseline"].get("model_bill")
    cents = plans[plan[0]].get("no_battery_cents") if len(plan) == 1 else None
    check = matrix[keys[0]].get("no_battery") if len(keys) == 1 else None
    if (not _finite(canonical, cents, check) or isinstance(cents, bool)
            # One derived from the other: the cross-check is the same engine's
            # baseline, rounded to whole dollars.
            or abs(canonical - check) > 0.5 + 1e-9):
        raise SystemExit(
            f"report_tokens: {token} compares the no-battery total of the one plan both "
            "methods price. data/battery_plan_matrix.json records cross-check keys "
            f"{keys}, matching plans {plan}, table total {cents!r} cents and cross-check "
            f"{check!r}; data/behavior_rebuild.json records baseline.model_bill "
            f"{canonical!r}. Those do not describe one comparison")
    table = cents / 100
    methods = ("The two methods differ in more than their rates. The matrix prices import "
               "and export channels separately at published table rates. The bill-derived "
               "engine nets energy within each month and TOU period and charges NBC on "
               "each interval's positive net import.")
    gap = round(abs(canonical - table), 2)
    if gap == 0:
        return (f"{methods} Their no-battery {plan[0]} totals agree to the cent, at "
                f"{_usd2(table)}.")
    return (f"{methods} Their no-battery {plan[0]} totals are {_usd2(canonical)} on the "
            f"bill-derived engine and {_usd2(table)} on the table-rate method, a difference "
            f"of {_usd2(gap)}. No run changes one input or billing rule at a time, so the "
            "cause of that difference is not determined.")


_tok("ENGINE_DIFFERENCE_STATEMENT", phrase=True, kind="derived", get=_engine_difference,
     sources=["data/battery_plan_matrix.json:plans.<billed plan>.no_battery_cents",
              "data/battery_plan_matrix.json:canonical_crosscheck_<billed plan>.no_battery",
              "data/behavior_rebuild.json:baseline.model_bill"])


# ---------------------------------------------------------------------------
# 3. The resolver.
# ---------------------------------------------------------------------------
class _Ctx:
    """Passed to every 'derived' formula. Present mainly so formulas read as
    ctx.something() and stay easy to extend without changing every lambda's
    signature; today it carries no state of its own."""


CTX = _Ctx()


def resolve_token(name, spec=None):
    """The rendered string for one token. Raises SystemExit naming `name` and
    what failed if it cannot be produced."""
    if spec is None:
        if name not in TOKENS:
            raise SystemExit(f"report_tokens: unknown token {name!r} -- not in TOKENS")
        spec = TOKENS[name]
    kind = spec["kind"]
    # One read-window per resolution; _forbid_unearned_annual_unit closes it.
    _reads.clear()
    try:
        if kind == "gap":
            raise SystemExit(f"report_tokens: token {name} has no committed source "
                              f"in this repo -- {spec['reason']}")
        elif kind == "data_json":
            raw = _dig(_json(spec["file"]), spec["path"])
        elif kind == "data_csv":
            raw = spec["get"](_csv_rows(spec["file"]))
        elif kind == "rates_module":
            raw = spec["get"](R)
        elif kind == "household_yaml":
            values = _hh_value(spec["path"])
            if spec.get("multi"):
                raw = values
            else:
                if len(values) != 1:
                    raise SystemExit(
                        f"household.yaml path {spec['path']!r} resolved to "
                        f"{len(values)} values, expected exactly 1")
                raw = values[0]
        elif kind == "cited_constant":
            raw = spec["value"]
        elif kind == "derived":
            raw = spec["get"](CTX)
        else:
            raise SystemExit(f"unknown token kind {kind!r}")

        # FORMATTING HAPPENS INSIDE THE TRY, and the finiteness of a numeric
        # value is checked before a formatter is handed it (issue #131 review
        # round 5, findings 1, 2 and 5). Both halves of that sentence were
        # defects:
        #
        #   * A leaf token declared with a numeric format spec is ASSERTING
        #     its artifact field is a number. Nothing checked it, so a nan in
        #     packages.MID.battery_alone_yr published "-$nan" and an infinity
        #     published "$inf" -- and the per-token guards that did exist were
        #     added one review finding at a time, at whichever exit that
        #     round's reader happened to reach. This is the guard the class
        #     needed: EVERY leaf token, of every kind, checked once, here.
        #   * The formatter used to run outside the try, so a refusal raised
        #     inside one (the three signed formatters now raise on a
        #     non-number) reached the caller WITHOUT the token's name on it,
        #     and no ValueError or ArithmeticError from a formatter was
        #     converted into this module's named failure either.
        #
        # It does not replace the named per-site guards -- "S5_VERDICT cannot
        # say which share is larger" tells a maintainer what broke and this
        # says only that something did -- it is the floor beneath them.
        fmt = spec.get("fmt")
        if fmt is not None and fmt not in FORMATTERS:
            raise SystemExit(f"report_tokens: token {name} has unknown format spec {fmt!r}")
        if fmt not in _NON_NUMERIC_FMTS and not _finite(raw):
            raise SystemExit(
                f"report_tokens: token {name} resolved to {raw!r}, which is not a "
                f"finite number -- its format spec {fmt!r} has nothing honest to "
                "render for it")
        # The last gate every token passes through, and the only one that can
        # see the finished sentence. See _forbid_unearned_annual_unit.
        rendered = FORMATTERS.get(fmt, _raw)(raw)
        _forbid_unearned_annual_unit(name, rendered)
        return rendered
    except SystemExit as e:
        msg = str(e)
        if name in msg or kind == "gap":
            raise
        raise SystemExit(f"report_tokens: failed to resolve token {name} ({kind}): {msg}")
    # ArithmeticError, not just ValueError: round(float('inf')) and
    # int(float('inf')) raise OverflowError, and a per-interval quotient can
    # raise ZeroDivisionError. Neither was in this tuple, so an infinity in a
    # share field left section 5's verdict crashing out of the generator with
    # a bare OverflowError instead of this module's named refusal (issue #131
    # review round 5, finding 6).
    except (KeyError, IndexError, TypeError, ValueError, ArithmeticError) as e:
        raise SystemExit(f"report_tokens: failed to resolve token {name} ({kind}): "
                          f"{type(e).__name__}: {e}")


def resolve_all(include_gaps=False):
    """{TOKEN: rendered_string} for every token in TOKENS.

    Gap tokens (kind='gap') are omitted by default -- they are a documented,
    named exception, not silently-produced empty strings. Pass
    include_gaps=True to get resolve_token's SystemExit behavior surfaced as
    part of a bulk run (used by the "everything really resolves" test to prove
    the gap set is exactly KNOWN_GAPS and nothing else silently fails).
    """
    out = {}
    failures = []
    for name, spec in TOKENS.items():
        if spec.get("kind") == "gap" and not include_gaps:
            continue
        try:
            out[name] = resolve_token(name, spec)
        except SystemExit as e:
            failures.append(str(e))
    if failures:
        raise SystemExit("report_tokens: " + str(len(failures)) +
                          " token(s) failed to resolve:\n" + "\n".join(failures))
    return out


def main():
    live, comment_only = template_tokens()
    total = live | comment_only
    missing = total - set(TOKENS)
    extra_gaps = {n for n, s in TOKENS.items() if s.get("kind") == "gap"}
    if missing:
        raise SystemExit(f"report_tokens: {len(missing)} template token(s) have no "
                          f"TOKENS entry at all: {sorted(missing)}")
    resolved = resolve_all(include_gaps=False)
    print(f"{len(TOKENS)} tokens declared ({len(live)} live, {len(comment_only)} "
          f"comment-only); {len(resolved)} resolved, {len(extra_gaps)} named gap(s):")
    for name in sorted(extra_gaps):
        print(f"  GAP  {name}")
    for name in sorted(resolved):
        val = resolved[name]
        shown = val if len(val) <= 80 else val[:77] + "..."
        print(f"  {name} = {shown}")


if __name__ == "__main__":
    main()
