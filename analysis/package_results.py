#!/usr/bin/env python3
"""Compose data/package_results.json from the integrated-pipeline artifacts.

This script makes the packages artifact reproducible (CLAUDE.md §9: every committed
artifact regenerable by a committed script). It computes nothing new: every figure is
read from the two upstream artifacts that the integrated pipeline writes —

  data/behavior_rebuild.json            (behavior scenarios a–d, baseline bill)
                                        — on a household whose intake says
                                        household.has_ev is false, scenarios a
                                        and b are explicit not-applicable stubs
                                        with no figure, and the LOW package is
                                        scenario c instead (see below)
  data/battery_dispatch_policies.json   (price-aware battery, post_behavior block)

— and package costs, which are purchase-price constants from the battery research
(research/battery-research-notes.md: PW3 installed ~$14,500; +$5,900 expansion).

ORDERING CONTRACT (this script runs THIRD):
  behavior_rebuild.py, battery_dispatch_policies.py  ->  package_results.py, in
  the SAME working directory. Both upstream generators write their JSON into the
  WORKING DIRECTORY; data/behavior_rebuild.json and data/battery_dispatch_policies.json
  are only the last PROMOTED run. Since this script composes every figure it
  reports from those two artifacts (see above) rather than computing anything
  itself, each one is read whole from this run's copy when one is there, from
  the committed copy otherwise, and a disagreement between the two is announced
  loudly rather than resolved in silence (see _resolve_artifact). Both artifacts
  must come from the SAME cohort, though: a current-run copy of only ONE of the
  two is refused rather than silently paired with the OTHER'S possibly-stale
  committed copy (see _check_cohort) — resolving each artifact's OWN staleness
  independently is not the same question as whether the two artifacts agree on
  which run they represent. KNOWN LIMITATION: _check_cohort only checks file
  CO-PRESENCE, not true provenance -- a private/verify/ sandbox reused across
  sessions (CLAUDE.md's own documented pattern) could hold a current-run
  battery_dispatch_policies.json from THIS session alongside a leftover
  behavior_rebuild.json from an EARLIER one; both would read as "present" and
  the cohort check would pass despite representing different runs. Closing
  that gap needs a shared run identifier written by behavior_rebuild.py and
  battery_dispatch_policies.py themselves (both outside this script's own
  file boundary) -- filed as a follow-up rather than expanded into here.
  CLAUDE.md's section 9 regeneration gate already runs behavior_rebuild.py
  and battery_dispatch_policies.py before this script.

ONE FREE FIX ACROSS ALL THREE PACKAGES. packages.LOW is one behavior scenario on
its own; packages.MID/HIGH are that scenario PLUS the battery, from
battery_dispatch_policies.py's post_behavior block. Which scenario depends on the
intake flag household.has_ev (a with an EV, c without), and both generators now
publish the one they used -- packages.LOW.free_fix_scenario here,
post_behavior.free_fix_scenario there. A disagreement is refused, not composed:
see the check beside `pb` below.

WHOSE HOUSEHOLD THE RESOLVED ARTIFACTS BELONG TO. Whichever copy of each artifact
_resolve_artifact returns, its EV APPLICABILITY must match this run's intake flag
(household.has_ev, read through behavior_rebuild.EV_ANALYSIS) or the run refuses
-- an artifact from a household with a different answer to that question is a
different household's artifact, and composing packages out of it publishes
figures that are not this one's (_check_ev_applicability). The FLAG is the
authority and the artifact is the thing being checked, never the other way
round: this script used to read the artifact's own scenario stubs as the answer
to "does this household have an EV", which let a committed EV artifact hand a
household with no EV a $1,221/yr EV charge-reschedule package, in the packages
block that feeds the report's own §0/§7/§15 verdicts.

LOAD BASIS OF EACH PAYBACK (issue #321 finding 1). The MID block carries three
battery-alone paybacks, and they are not on one load:
  battery_alone_payback_yr              published policy, baseline load BEFORE the free fix
  battery_alone_payback_post_fix_yr     published policy, load AFTER the free fix
  battery_alone_payback_evening_only_yr evening-only policy, baseline load BEFORE the free fix
battery_dispatch_policies.json publishes the evening-only policy only in its pw3
block (baseline load); its post_behavior block carries the published policy
alone. So the evening-only figure may be compared with the first payback (same
load), never with the second. packages.MID.payback_load_basis labels each
figure and packages.MID.dispatch_policy_comparison holds the one same-basis
pair; the after-free-fix evening-only payback is published as not_determined,
because no committed artifact carries that saving and this script computes
nothing new.

SITE CONSTRAINTS (issue #321 finding 1). PW3_COST is a research installed-price
estimate, not a quote for a connection this panel supports. site_constraints is READ from
data/service_headroom.json (battery_inverter block, written by
service_headroom.py) and carries its interconnection verdict beside the
paybacks: which panel tests fail, the backfeed shortfall, and the alternative
connections that artifact lists and does not price. This script invents no
connection cost. Fails closed if the artifact, or any field read from it, is
missing.

PANEL SUITABILITY AND QUOTED COST ARE TWO SEPARATE FACTS (issue #321, second
review). A panel that passes both busbar legs supports the load-side breaker
connection; that says nothing about what the connection costs on this site.
site_constraints therefore carries them apart:
  load_side_connection_status          "pass" | "fail" | "not_determined"
  panel_supports_load_side_connection  true | false | "not_determined"
  connection_quote_present             false (see below)
  installed_payback_blockers           which of the two is missing, as codes
installed_payback_determined is true ONLY with a supported connection AND a
quote present. No intake field and no committed artifact carries a site quote
(CONNECTION_QUOTE_PRESENT), so the flag is false for every household today,
passing panel included; connection_quote_source says where a quote would have
to come from.

Run AFTER behavior_rebuild.py and battery_dispatch_policies.py.
"""
import datetime as _dt
import json, pathlib

import behavior_rebuild   # THIS run's intake flag (household.has_ev) — the authority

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
            if p.parent == p:
                break
            p = p.parent
    raise SystemExit("repo root not found: no ancestor of the CWD or of this "
                     "script contains both analysis/ and data/")

DATA = _repo_root() / "data"
PW3_COST = 14500          # installed, research/battery-research-notes.md
EXPANSION_COST = 5900     # PW3 expansion increment
HIGH_COST = PW3_COST + EXPANSION_COST

HEADROOM_JSON = "service_headroom.json"            # committed data/ artifact of service_headroom.py
BEHAVIOR_JSON = "behavior_rebuild.json"            # written to the CWD by behavior_rebuild.py
DISPATCH_JSON = "battery_dispatch_policies.json"   # written to the CWD by battery_dispatch_policies.py


def _read_json(path):
    """Parse one artifact whole.

    Fail-closed: a malformed or unreadable copy is an ERROR, never a licence
    to fall back to the other one — falling back past a broken artifact is
    how a stale figure gets published under a citation that looks current.
    """
    try:
        with open(path) as fh:
            return json.load(fh)
    except (OSError, ValueError) as e:
        raise SystemExit(
            f"{path}: cannot parse artifact ({type(e).__name__}: {e}). "
            "Regenerate it with its own generator; this script will not "
            "fall back past a broken artifact.")


def _resolve_artifact(name, generator, check=None):
    """Read one upstream JSON artifact whole, from THIS run's copy when present.

    package_results.py composes EVERY figure it reports out of its two
    upstream artifacts (see module docstring) rather than citing one number,
    so unlike carbon_fullyear.py's _scenario_a_saved / deep_analyses.py's
    _base_save (each resolving a single scalar) this resolves the WHOLE
    document; "disagreement" means the two parsed documents are not equal.
    Which copy, though? generator writes NAME into the WORKING DIRECTORY (the
    documented private/verify sandbox); data/NAME changes only when the
    operator promotes that run. Reading data/ unconditionally would quote the
    PREVIOUS run's figures while claiming to cite the artifact this run just
    produced — the same drift carbon_fullyear.py and deep_analyses.py were
    fixed for (PR #26), one level down.

    Resolution order:
      1. current-run copy in the CWD (the upstream generator's product) —
         used when present;
      2. committed data/ copy — used only when there is no current-run copy,
         with a NOTICE saying so;
      3. both present and DISAGREEING — this run's copy wins, and the
         mismatch is announced loudly: the committed copy is stale relative
         to this run, and the section 9 regeneration gate will fail until it
         is promoted.

    `check` (a callable taking (document, path)) is applied to WHICHEVER copy
    this function actually returns, before any NOTICE quotes it. It is the
    hook _check_ev_applicability hangs on, and it deliberately runs on the
    current-run copy as well as on the committed fallback: a stale
    current-run file left in this working directory by ANOTHER household's
    run is the same defect as a committed artifact from another household,
    one directory across, and a guard placed only on the fallback path would
    miss it.
    """
    run = pathlib.Path.cwd() / name
    committed = DATA / name
    if not run.exists():
        if not committed.exists():
            raise SystemExit(
                f"no {name} artifact: neither a current-run {run} nor the "
                f"committed {committed} exists. Run {generator} in this "
                "working directory first (see the ordering contract above).")
        v = _read_json(committed)
        if check is not None:
            check(v, committed)
        print(f"NOTICE: no current-run {name} in {pathlib.Path.cwd()}; reading "
              f"the committed {committed}. If this run's household inputs or "
              f"upstream inputs changed, run {generator} here FIRST.")
        return v
    v = _read_json(run)
    if check is not None:
        check(v, run)
    if committed.exists() and run.samefile(committed):
        print(f"NOTICE: {name} read from {run} (the working directory IS the "
              "committed data/ directory).")
        return v
    if not committed.exists():
        print(f"NOTICE: {name} read from this run's {run} (no committed "
              f"{committed} to compare against).")
        return v
    c = _read_json(committed)
    if c == v:
        print(f"NOTICE: {name} read from this run's {run} (agrees with the "
              f"committed {committed}).")
        return v
    bar = "!" * 72
    print(bar)
    print(f"NOTICE -- STALE COMMITTED ARTIFACT: this run's {name} differs "
          f"from the committed {committed}.")
    print(f"  Using THIS RUN's {run}. The committed copy has not been "
          "promoted; CLAUDE.md's section 9 gate will fail until it is.")
    print(bar)
    return v


def _check_cohort(specs):
    """Both upstream artifacts must come from the SAME run, never one current-run
    copy blended with the OTHER's stale, committed copy.

    _resolve_artifact() picks a source per artifact independently. That is
    correct for staleness (this run's copy vs. the promoted one, same
    artifact), but composing a current-run behavior_rebuild.json with a
    committed battery_dispatch_policies.json left over from an EARLIER
    session (or vice versa) would silently blend two different runs into one
    package figure and still exit 0 — the disagreement notice in
    _resolve_artifact only ever compares an artifact against its OWN prior
    copy, never against the other artifact's provenance. Fail closed instead:
    if exactly one of the two has a current-run copy in the CWD, the cohort
    is mixed and this script refuses rather than guessing which run to
    trust.

    KNOWN LIMITATION: this checks CO-PRESENCE, not provenance. Two files
    that are both present could still be from different sessions in a
    persistent private/verify/ sandbox (one just regenerated, the other a
    leftover). Closing that fully needs a shared run identifier the two
    upstream generators don't currently write -- out of this script's own
    file boundary; see the module docstring."""
    cwd = pathlib.Path.cwd()
    present = {name: (cwd / name).exists() for name, _ in specs}
    if len(set(present.values())) > 1:
        have = [n for n, p in present.items() if p]
        missing = [n for n, p in present.items() if not p]
        gens = dict(specs)
        raise SystemExit(
            f"mixed-source upstream artifacts: a current-run copy of "
            f"{', '.join(have)} exists in {cwd}, but {', '.join(missing)} "
            "does not. Composing one current-run artifact with the OTHER's "
            "committed (possibly stale) copy would silently blend two "
            "different runs into one package figure. Run "
            f"{', '.join(gens[n] for n in missing)} in this working "
            "directory too before package_results.py (see the ordering "
            "contract above), or remove the stray current-run copy if it's "
            "left over from an unrelated session.")


def _is_not_applicable(node):
    """True when an upstream section is an explicit not-applicable STUB.

    behavior_rebuild.py publishes {"not_applicable": True, "reason": ...} for a
    section whose governing intake flag is false (its own _not_applicable()).
    That is not_applicable, NOT not_determined: the intake DID determine the
    answer, so the stub is a VALID artifact, never a broken one.

    This reads the ARTIFACT's own state -- never charger.kw, and never a merely
    MISSING key. A missing key is a malformed artifact and must keep failing
    loudly; only this explicit marker means "the domain does not exist for the
    household this artifact came from".

    That is a statement about the ARTIFACT, not about THIS run's household. The
    two are compared, and the intake flag wins: see _check_ev_applicability.
    """
    return isinstance(node, dict) and node.get("not_applicable") is True


# The behavior scenario each household's free fix is, keyed by household.has_ev.
# Same two letters battery_dispatch_policies.FREE_FIX_SCENARIO_EV/_NO_EV name;
# spelled locally here because this script deliberately depends on the two
# ARTIFACTS rather than on the dispatch engine module.
EV_FREE_FIX = "a"       # EV-only charge reschedule, 100% compliance
NO_EV_FREE_FIX = "c"    # 25% of flexible on-peak house load, moved to SOP


def _check_ev_applicability(artifact_has_ev, path, generator,
                            ev_form, no_ev_form):
    """Fail closed when a resolved upstream artifact belongs to a household with
    a DIFFERENT EV applicability than THIS run's intake declares.

    The two sides of the comparison are two independent facts:
      * behavior_rebuild.EV_ANALYSIS — the household.has_ev predicate, read from
        THIS run's private/household.yaml. The intake FLAG is the authority on
        whether this household has an EV (CLAUDE.md §0). The artifact never gets
        to declare which household it is, and neither does a detector that
        happened to find sessions;
      * `artifact_has_ev` — the artifact's OWN applicability, read out of
        whichever copy _resolve_artifact returned. The two readers below call
        this only when the artifact states one of the two shapes; an artifact
        that states NEITHER is malformed, and they leave it to the loud failure
        its own reader already raises rather than reporting it as the wrong
        household.

    Neither direction may be resolved silently:
      * intake says no EV, artifact carries EV figures -> packages.LOW becomes
        an EV charge-reschedule package priced in ANOTHER household's dollars.
        packages.LOW feeds the report's §0, §7 and §15 verdicts, so the
        published report tells a household with no EV to reprogram a charger it
        does not own;
      * intake says EV, artifact carries the no-EV form -> packages.LOW drops
        this household's real EV-shift saving and publishes the flexible
        house-load shift in its place, silently deleting a real saving.

    The remedy is the same in both directions and is this script's own ordering
    contract: run the upstream generator in this working directory first, so the
    artifact is THIS household's."""
    ev_applies = behavior_rebuild.EV_ANALYSIS   # read at call time; tests rebind it
    if artifact_has_ev == ev_applies:
        return
    if ev_applies:
        flag_says = ("household.has_ev is NOT false (the intake applicability "
                     "flag in private/household.yaml says this household HAS "
                     "an EV)")
        harm = ("Composing packages from that artifact would drop this "
                "household's real EV-shift saving and publish the flexible "
                "house-load shift in its place, deleting a real saving")
    else:
        flag_says = ("household.has_ev is false (the intake applicability flag "
                     "in private/household.yaml says this household has NO EV)")
        harm = ("Composing packages from that artifact would publish ANOTHER "
                "household's EV charge-reschedule saving as packages.LOW — the "
                "block that feeds the report's §0, §7 and §15 verdicts — and "
                "tell a household with no EV to reprogram a charger it does "
                "not own")
    artifact_says = ev_form if artifact_has_ev else no_ev_form
    raise SystemExit(
        f"EV APPLICABILITY MISMATCH between this run and an upstream artifact: "
        f"this run's intake says {flag_says}, but the artifact {path} "
        f"{artifact_says}. {harm} (CLAUDE.md §0: every figure must be this "
        f"household's). Run {generator} in this working directory "
        f"({pathlib.Path.cwd()}) first so the artifact belongs to THIS "
        "household; this script will not compose one household's packages out "
        "of another household's artifact.")


def _behavior_artifact_has_ev(doc, path):
    """_check_ev_applicability for behavior_rebuild.json.

    That artifact states its applicability through scenarios a and b: real
    savings on a household with an EV, behavior_rebuild.py's explicit
    not-applicable STUBS on one without. Any OTHER shape (a missing key, an a
    with neither "saved" nor the marker) is not an applicability answer at all
    — it is a malformed artifact, and it must keep failing where it is read
    rather than being reported here as the wrong household."""
    sc = doc.get("scenarios")
    if not isinstance(sc, dict):
        return
    a, b = sc.get("a"), sc.get("b")
    if _is_not_applicable(a) and _is_not_applicable(b):
        has_ev = False
    elif (isinstance(a, dict) and "saved" in a
          and isinstance(b, dict) and "saved" in b):
        has_ev = True
    else:
        return
    _check_ev_applicability(
        has_ev, path, "behavior_rebuild.py",
        "publishes behavior scenarios a and b as real EV-shift savings, which "
        "only a household WITH an EV has",
        "publishes behavior scenarios a and b as the explicit not-applicable "
        "stubs of a household with NO EV")


def _dispatch_artifact_has_ev(doc, path):
    """_check_ev_applicability for battery_dispatch_policies.json.

    That artifact states its applicability through the free fix its
    post_behavior block sat on top of: scenario a (the EV charge reschedule) on
    a household with an EV, scenario c (the flexible house-load shift) on one
    without. A missing or unrecognised key is not an applicability answer; the
    free-fix cross-check further down reports that shape with its own
    message."""
    pb = doc.get("post_behavior")
    if not isinstance(pb, dict):
        return
    scen = pb.get("free_fix_scenario")
    if scen == EV_FREE_FIX:
        has_ev = True
    elif scen == NO_EV_FREE_FIX:
        has_ev = False
    else:
        return
    _check_ev_applicability(
        has_ev, path, "battery_dispatch_policies.py",
        f"records post_behavior.free_fix_scenario {EV_FREE_FIX!r}, the EV "
        "charge reschedule, which only a household WITH an EV can run",
        f"records post_behavior.free_fix_scenario {NO_EV_FREE_FIX!r}, the "
        "flexible house-load shift a household with NO EV gets instead of the "
        "EV charge reschedule")


# No quote for a connection is read anywhere: private/household.yaml's schema
# (household.example.yaml, DATA-SOURCES-CHEATSHEET.md) has no field for one, and
# no committed artifact carries one. This is a statement about the inputs this
# script has, not a household finding. When the intake gains such a field, read
# it here; until then installed_payback_determined cannot be true.
CONNECTION_QUOTE_PRESENT = False
CONNECTION_QUOTE_SOURCE = (
    "none: neither the intake schema (household.example.yaml, "
    "DATA-SOURCES-CHEATSHEET.md) nor any committed artifact has a field for an "
    "installer quote for a connection this panel supports. A quote would have "
    "to enter through a new intake field in private/household.yaml and be read "
    "by analysis/package_results.py")


def _load_side_status(ampacity_leg, position_leg):
    """One word for the two CONJUNCTIVE busbar legs: "fail" if either leg
    fails (the connection is ruled out whatever the other leg says), "pass"
    only if both pass, "not_determined" otherwise."""
    legs = (ampacity_leg, position_leg)
    if "fail" in legs:
        return "fail"
    if legs == ("pass", "pass"):
        return "pass"
    return "not_determined"


QUANTITY_LABEL = (
    "Every bill figure here (model_baseline_current_rates, "
    "projected_bill_current_rates_yr) is a modeled signed annual balance "
    "before settlement: the sum of the signed monthly balances rates.bill_nem "
    "returns at the stated rates. Every savings figure (savings_yr, "
    "savings_range, battery_alone_*_yr, marginal_vs_mid_yr and each dollar "
    "figure in a note) is a modeled change in that balance, and each payback "
    "divides a cost estimate by such a change. None is a payable bill or a "
    "payable-bill reduction: no annual true-up, credit forfeiture or minimum "
    "charge is applied, and the settled amount is not determined. `cost` "
    "figures are purchase-price estimates.")

# Load-basis labels for the battery-alone paybacks (see the module docstring).
BASIS_BASELINE = "baseline_load_before_free_fix"
BASIS_POST_FIX = "load_after_free_fix"


def _site_constraints():
    """The battery's interconnection verdict, READ from data/service_headroom.json.

    Nothing here is computed about the panel: every value is copied from the
    battery_inverter block service_headroom.py wrote, plus two facts about this
    repository's own artifacts (no artifact prices an alternative connection,
    so none is priced here). Fail closed: a missing artifact or a missing field
    stops the run, so a package never publishes a payback with the constraint
    silently dropped."""
    path = DATA / HEADROOM_JSON
    if not path.exists():
        raise SystemExit(
            f"no {HEADROOM_JSON} artifact at {path}: package_results.py reads "
            "the battery's interconnection verdict from it so that the "
            "payback is published beside the panel constraint. Run "
            "service_headroom.py first; this script will not publish the "
            "battery paybacks without the site constraint.")
    doc = _read_json(path)
    bi = doc.get("battery_inverter") if isinstance(doc, dict) else None
    need = ("unit", "backfeed_breaker_a", "verdict", "ampacity_leg",
            "position_leg", "shortfall_a", "sum_rule",
            "alternatives_not_evaluated_here", "alternatives_note")
    if not isinstance(bi, dict) or any(k not in bi for k in need) \
            or not isinstance(bi["sum_rule"], dict) \
            or "verdict" not in bi["sum_rule"]:
        missing = ("battery_inverter" if not isinstance(bi, dict) else
                   ", ".join(k for k in need if k not in bi) or "sum_rule.verdict")
        raise SystemExit(
            f"{path}: battery_inverter block is missing {missing}. Regenerate "
            "it with service_headroom.py; this script will not guess a site "
            "constraint.")
    tests = {
        "busbar_120_percent_ampacity_leg": bi["ampacity_leg"],
        "busbar_120_percent_position_leg": bi["position_leg"],
        "sum_of_breakers_rule": bi["sum_rule"]["verdict"],
    }
    allowed = {"pass", "fail", "not_determined"}
    bad = {k: v for k, v in tests.items() if v not in allowed}
    if bad:
        raise SystemExit(
            f"{path}: battery_inverter carries an unrecognised verdict {bad}; "
            f"expected one of {sorted(allowed)}.")
    # The load-side breaker connection is the one the busbar rule tests. It is
    # supported only when BOTH conjunctive legs pass (service_headroom.py's
    # battery_verdict). Otherwise the battery needs one of the alternative
    # connections, and no committed artifact prices any of them.
    #
    # Suitability is ONE of two things an installed payback needs. The other is
    # a quoted cost for the supported connection, tracked separately below: a
    # passing panel with no quote still has no determined installed payback.
    status = _load_side_status(tests["busbar_120_percent_ampacity_leg"],
                               tests["busbar_120_percent_position_leg"])
    supports = {"pass": True, "fail": False,
                "not_determined": "not_determined"}[status]
    quote_present = CONNECTION_QUOTE_PRESENT
    blockers = []
    if status == "fail":
        blockers.append("load_side_connection_failed")
    elif status == "not_determined":
        blockers.append("load_side_connection_not_determined")
    if not quote_present:
        blockers.append("connection_quote_absent")
    determined = supports is True and quote_present
    failed = sorted(k for k, v in tests.items() if v == "fail")
    undecided = sorted(k for k, v in tests.items() if v == "not_determined")
    if determined:
        reason = ("the load-side breaker connection passes both legs of the "
                  "busbar rule in data/service_headroom.json, and a quote for "
                  "that connection is present")
    elif supports is True:
        reason = (
            "the load-side breaker connection passes both legs of the busbar "
            "rule in data/service_headroom.json, but no quote for that "
            "connection is present. The cost used for the paybacks is an "
            "installed-price estimate from research, not a quote for this "
            "site, so the installed payback is not determined until such a "
            "quote exists")
    else:
        reason = (
            "the load-side breaker connection is not shown to fit this panel "
            f"(interconnection verdict: {bi['verdict']}; failed: "
            f"{', '.join(failed) or 'none'}; not determined: "
            f"{', '.join(undecided) or 'none'}), and the alternative "
            "connections listed in data/service_headroom.json are not priced "
            "in any artifact. The cost used for the paybacks is an installed-"
            "price estimate from research, not a quote for a connection this panel "
            "supports, so the installed payback is not determined until such "
            "a quote exists")
    return {
        "source": f"data/{HEADROOM_JSON}:battery_inverter",
        "unit": bi["unit"],
        "backfeed_breaker_a": bi["backfeed_breaker_a"],
        "interconnection_verdict": bi["verdict"],
        "panel_tests": tests,
        "panel_tests_failed": failed,
        "panel_tests_not_determined": undecided,
        "busbar_backfeed_shortfall_a": bi["shortfall_a"],
        "alternative_connections": list(bi["alternatives_not_evaluated_here"]),
        "alternative_connections_note": bi["alternatives_note"],
        "alternative_connections_priced": False,
        "connection_cost_usd": None,
        "connection_cost_status": "not_determined",
        "payback_cost_basis": ("installed-price estimate from research "
                               "(research/battery-research-notes.md), not a "
                               "quote for a connection this panel supports"),
        "installed_payback_determined": determined,
        "installed_payback_status": ("determined" if determined
                                     else "not_determined"),
        "installed_payback_reason": reason,
        # Panel suitability and quoted cost, each stated on its own.
        "load_side_connection_status": status,
        "panel_supports_load_side_connection": supports,
        "connection_quote_present": quote_present,
        "connection_quote_status": "present" if quote_present else "absent",
        "connection_quote_source": CONNECTION_QUOTE_SOURCE,
        "installed_payback_requires": ["a load-side connection this panel "
                                       "supports (load_side_connection_status "
                                       "pass)",
                                       "a quote for that connection "
                                       "(connection_quote_present true)"],
        "installed_payback_blockers": blockers,
    }


_check_cohort([(BEHAVIOR_JSON, "behavior_rebuild.py"), (DISPATCH_JSON, "battery_dispatch_policies.py")])
br = _resolve_artifact(BEHAVIOR_JSON, "behavior_rebuild.py",
                       check=_behavior_artifact_has_ev)
bp = _resolve_artifact(DISPATCH_JSON, "battery_dispatch_policies.py",
                       check=_dispatch_artifact_has_ev)

base = round(br["baseline"]["model_bill"])           # modelled baseline at 6/1/2026 rates (see behavior_rebuild.json)
# The audited actual quoted in `basis` is behavior_rebuild.json's own figure and
# window (derived there from data/electric_bill_summary.csv), never a literal.
try:
    actual_billed = int(br["baseline"]["actual_billed"])
    actual_days = int(br["baseline"]["actual_billed_window"]["days"])
    # Both service-date ranges in `basis` are the behavior artifact's own:
    # the modeled interval window and the audited bill window differ.
    actual_start, actual_end = (
        _dt.date.fromisoformat(str(br["baseline"]["actual_billed_window"][k])).isoformat()
        for k in ("start", "end"))
    model_start, model_end = (
        _dt.datetime.fromisoformat(str(br["window"][k])).date().isoformat()
        for k in ("start", "end"))
except (KeyError, TypeError, ValueError) as _e:
    raise SystemExit(
        f"{BEHAVIOR_JSON} has no usable baseline.actual_billed / "
        f"baseline.actual_billed_window.days / .start / .end or window.start / "
        f"window.end ({_e!r}). Regenerate it with "
        "behavior_rebuild.py; this script will not type the audited actual "
        "or either service-date range itself.")
# `basis` calls the bill window different only when its service dates differ
# from the modeled window's; behavior_rebuild.py supports equal windows.
ACTUAL_WINDOW_NOTE = ("" if (actual_start, actual_end) == (model_start, model_end)
                      else ", a different window")
sc = br["scenarios"]
# Scenarios c and d (flexible house-load shifts) exist for EVERY household.
c, d = (round(sc[k]["saved"]) for k in ("c", "d"))
# Scenarios a and b are the EV-only rungs. On a household whose intake says
# household.has_ev is false, behavior_rebuild.py publishes them as explicit
# not-applicable stubs with no "saved" figure at all -- so they must not be
# computed here either. The LOW package is still a real, free behavior fix on
# such a household: it becomes scenario c, the pure 25% flexible house-load
# shift, so section 7 keeps its LOW/MID/HIGH structure.
#
# WHICH BRANCH IS THE INTAKE FLAG'S ANSWER, NOT THE ARTIFACT'S. This line used
# to read `not (_is_not_applicable(sc["a"]) or _is_not_applicable(sc["b"]))` --
# the resolved artifact declaring which household this run is about. A
# household with no EV, running with no current-run upstream copies, then
# composed its packages out of the committed EV household's artifact and was
# handed that household's EV charge-reschedule package with no complaint. The
# flag is the authority; the artifact is checked against it at resolution
# (_check_ev_applicability), so by the time this line runs the two agree.
ev_shift_applies = behavior_rebuild.EV_ANALYSIS
if ev_shift_applies:
    a, b = (round(sc[k]["saved"]) for k in ("a", "b"))
    low_scenario = EV_FREE_FIX
    low_savings = a
    low_range = [b, c]
    low_note = (f"EV-only 100% compliance; 80% = ${b:,}; +25% flexible house "
                f"load = ${c:,}; stretch (50%) = ${d:,}")
else:
    low_scenario = NO_EV_FREE_FIX
    low_savings = c
    low_range = [c, d]
    low_note = ("household.has_ev is false (intake applicability flag), so there "
                "is no EV charging to reschedule; the free fix here is moving "
                "flexible on-peak house load off peak, into the super-off-peak "
                f"window: 25% of it = ${c:,}; stretch (50%) = ${d:,}")
pb = bp["post_behavior"]

# The two artifacts must be composing the SAME free fix.
#
# packages.MID and packages.HIGH are read out of post_behavior, which
# battery_dispatch_policies.py produces by applying one behavior scenario and
# THEN dispatching the battery, re-billed end to end. packages.LOW is that same
# behavior scenario on its own. If the two generators picked different scenarios,
# MID stops being "LOW plus the battery" and becomes a composite spliced from two
# different pipelines -- the failure CLAUDE.md §9's one-pipeline-per-package-
# figure rule exists to prevent, and the one the cohort check above already
# guards in its cross-RUN form. Both generators now publish the scenario they used, so this
# is a comparison of two recorded facts, never a re-derivation of the branch.
#
# A missing key on either side is a mismatch too: it means one artifact predates
# the field, so it was written by a generator that could not have made this
# choice deliberately.
_dispatch_scenario = pb.get("free_fix_scenario")
if _dispatch_scenario != low_scenario:
    raise SystemExit(
        "free-fix scenario mismatch between the two upstream artifacts: "
        f"{DISPATCH_JSON} (written by battery_dispatch_policies.py) says its "
        f"post_behavior block sits on top of behavior scenario "
        f"{_dispatch_scenario!r}, while {BEHAVIOR_JSON} (written by "
        f"behavior_rebuild.py) makes packages.LOW behavior scenario "
        f"{low_scenario!r}. Composing packages.MID/HIGH from a different "
        "behavior scenario than packages.LOW splices one package figure out of "
        "two pipelines (CLAUDE.md §9: one integrated simulation, re-billed "
        "end-to-end). Regenerate both from ONE run, in order: behavior_rebuild.py "
        "-> battery_dispatch_policies.py -> package_results.py, in the same "
        "working directory.")

# Which free fix precedes the battery in the MID/HIGH runs. Named in the artifact's
# own `basis` line and in the MID/HIGH notes, so each is true for an EV household
# and a no-EV one alike -- "EV shift" is a false description of a run that shifted
# flexible house load instead. EVERY place this artifact names the first stage of
# the integrated pipeline reads this one value; none of them spells the phrase out.
FREE_FIX_PHRASE = {EV_FREE_FIX: "EV shift",
                   NO_EV_FREE_FIX: "flexible house-load shift"}[low_scenario]

# The PUBLISHED dispatch, named by the artifact itself rather than by a literal
# here (issue #240): battery_dispatch_policies.json carries every policy it ran,
# and published_policy says which of them the report's figures come from.
batt_alone = bp["pw3"][bp["published_policy"]]["save"]   # baseline battery marginal
batt_post = pb["mid"]["battery_marginal"]            # battery marginal after the free fix
evening = bp["pw3"]["evening"]["save"]               # evening-only variant
site_constraints = _site_constraints()               # read, never computed

out = {
    "basis": (f"integrated pipeline: behavior_rebuild.py {FREE_FIX_PHRASE} -> "
              "battery_dispatch_policies.py price-aware dispatch -> rates.bill_nem "
              "(canonical bill-derived rates, NBC on positive physical interval net); baseline "
              f"${base:,} modeled for {model_start} through {model_end} at 6/1/2026 rates; "
              f"actual {actual_days}-day billed baseline ${actual_billed:,} for "
              f"{actual_start} through {actual_end}{ACTUAL_WINDOW_NOTE}, billed at "
              "each period's own rates"),
    # What every dollar figure below IS (issue #321, second review). The two
    # upstream generators bill with rates.bill_nem, which sums signed monthly
    # balances and applies no annual settlement.
    "quantity_label": QUANTITY_LABEL,
    "settlement_modeled": False,
    "model_baseline_current_rates": base,
    "packages": {
        "LOW": {
            "cost": 0,
            "savings_yr": low_savings,
            "savings_range": low_range,
            "note": low_note,
            # Which behavior scenario this LOW is: savings_yr IS
            # round(scenarios[free_fix_scenario].saved). Consumers
            # (report_tokens._free_fix_saving) run a derived-from-one-another
            # guard asserting exactly that, and they must read WHICH scenario
            # fed it from the artifact rather than re-deriving the branch --
            # otherwise the guard can check the wrong scenario and either pass
            # vacuously or fire on a household it was never about.
            "free_fix_scenario": low_scenario,
            "projected_bill_current_rates_yr": base - low_savings,
        },
        "MID": {
            "cost": PW3_COST,
            "savings_yr": pb["mid"]["combined_save"],
            "battery_alone_yr": batt_alone,
            "battery_alone_post_ev_fix_yr": batt_post,
            "battery_alone_payback_yr": round(PW3_COST / batt_alone, 1),
            "battery_alone_payback_post_fix_yr": round(PW3_COST / batt_post, 1),
            "battery_alone_payback_evening_only_yr": round(PW3_COST / evening, 1),
            # Which LOAD each payback above was computed on. The evening-only
            # figure is on the baseline load, so it shares a basis with
            # battery_alone_payback_yr and NOT with ..._post_fix_yr.
            "payback_load_basis": {
                "battery_alone_payback_yr": BASIS_BASELINE,
                "battery_alone_payback_post_fix_yr": BASIS_POST_FIX,
                "battery_alone_payback_evening_only_yr": BASIS_BASELINE,
            },
            # The one dispatch-policy comparison the committed artifacts
            # support on a single load. Arithmetic on pw3 saves only.
            "dispatch_policy_comparison": {
                "load_basis": BASIS_BASELINE,
                "published_policy": bp["published_policy"],
                "published_policy_save_yr": batt_alone,
                "evening_only_save_yr": evening,
                "published_policy_payback_yr": round(PW3_COST / batt_alone, 1),
                "evening_only_payback_yr": round(PW3_COST / evening, 1),
                "evening_only_payback_after_free_fix_yr": None,
                "evening_only_payback_after_free_fix_status": "not_determined",
                "evening_only_payback_after_free_fix_reason": (
                    f"{DISPATCH_JSON} publishes the evening-only policy on the "
                    "baseline load only (pw3.evening); its post_behavior block "
                    "carries the published policy alone. "
                    "battery_dispatch_policies.py would have to run the "
                    "evening-only policy on the load after the free fix to "
                    "settle it"),
            },
            "projected_bill_current_rates_yr": pb["mid"]["bill"],
            "note": (f"single integrated run: {FREE_FIX_PHRASE} then price-aware "
                     "PW3 dispatch, re-billed end-to-end"),
        },
        "HIGH": {
            "cost": HIGH_COST,
            "savings_yr": pb["high"]["combined_save"],
            "marginal_vs_mid_yr": pb["high"]["combined_save"] - pb["mid"]["combined_save"],
            "projected_bill_current_rates_yr": pb["high"]["bill"],
            # The free fix is named here for the same reason it is named in MID:
            # "post-behavior" alone does not say WHICH behavior, and the two
            # households' answers differ.
            "note": (f"post-behavior ({FREE_FIX_PHRASE}) expansion marginal "
                     f"${pb['high']['combined_save'] - pb['mid']['combined_save']}/yr "
                     f"(~{round(EXPANSION_COST / (pb['high']['combined_save'] - pb['mid']['combined_save']))}"
                     f"-yr marginal payback on ${EXPANSION_COST:,}) — outage "
                     "endurance is the reason to buy it"),
        },
    },
    "site_constraints": site_constraints,
    "method_constraints": ("package figures come from the integrated pipeline (behavior "
                           "+ battery in one simulation, re-billed end to end), not "
                           "from additive cross-model splicing of different "
                           "engines; package payback framings that credit free "
                           "behavior to hardware are invalid"),
}

with open(DATA / "package_results.json", "w") as f:
    json.dump(out, f, indent=1)
print("wrote", DATA / "package_results.json")
