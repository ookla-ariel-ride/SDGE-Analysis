#!/usr/bin/env python3
"""Guard suite for package_results.py's upstream-artifact resolution (issue #29).

package_results.py computes nothing new -- every figure it writes is read out
of two upstream artifacts, data/behavior_rebuild.json and
data/battery_dispatch_policies.json (see its module docstring). Both are
written by their own generators into the WORKING DIRECTORY under the
documented private/verify sandbox flow, and data/ holds only the last
PROMOTED run, so package_results.py must prefer a current-run copy in the CWD
over the committed data/ copy -- the exact pattern PR #26 established for
carbon_fullyear.py's _scenario_a_saved and deep_analyses.py's _base_save,
generalized here to a whole-document read (see _resolve_artifact's own
docstring for why: this script cites many fields out of each artifact, not
one scalar).

These cases build tiny, fully synthetic behavior_rebuild.json /
battery_dispatch_policies.json fixtures (just the fields package_results.py
actually reads) and run the REAL script end to end via subprocess against a
throwaway repo-shaped root, covering the three resolution outcomes CLAUDE.md
9 and issue #29's acceptance criteria require: (1) no current-run copy ->
fall back to the committed copy, with a NOTICE; (2) both present and
DISAGREEING -> the current run wins, announced loudly; (3) a malformed
current-run copy -> fail closed, never silently falling back to the
committed copy.

A second group of cases covers the no-EV branch (issue #147): a household whose
intake says household.has_ev is false gets scenarios a and b as explicit
not-applicable STUBS, so the LOW package is read out of scenario c instead, and
the new free_fix_scenario field must name whichever scenario actually fed
savings_yr -- report_tokens._free_fix_saving cross-checks the two artifacts
through that field, so a wrong name silently checks the wrong number.

A THIRD group covers the one free fix that has to run through all three packages.
packages.LOW is one behavior scenario alone; packages.MID/HIGH are that scenario
plus the battery, composed out of battery_dispatch_policies.json's post_behavior
block. Which scenario it is depends on household.has_ev (a with an EV, c
without), and battery_dispatch_policies.py used to apply the EV shift
unconditionally -- a NO-OP on a household with no EV, so MID meant "free fix +
battery" for one household and "battery only" for another, which is the
composite-from-two-pipelines blend CLAUDE.md 9 forbids. Both generators now
publish the scenario they applied and package_results.py refuses a disagreement.
Two of these cases run the REAL generator chain (behavior_rebuild.py ->
battery_dispatch_policies.py -> package_results.py) on test_scripts_runnable.py's
synthetic year, once with an EV and once without, because that is the only way to
check what the generators actually compose rather than what a fixture asserts.

SkipCase matches test_parse_bills.py's typed-exception convention (issue #44
AC4); there is no skip path in this file since the fixture is fully synthetic.
"""
import json
import pathlib
import subprocess
import sys

import suite_runner
import tempfile

ANALYSIS = pathlib.Path(__file__).resolve().parent


def _published_policy():
    """The dispatch policy the report publishes, read from the COMMITTED
    artifact rather than by importing battery_dispatch_policies (issue #240).

    The module is the source of truth, and main() writes that constant into
    the artifact's `published_policy` key -- but importing it here would pull
    in behavior_rebuild and household.py at module scope, which fails in an
    archive-free checkout, and this file is one of the suites CI runs there.
    The artifact is committed, so it is available in every checkout."""
    art = ANALYSIS.parent / "data" / "battery_dispatch_policies.json"
    return json.loads(art.read_text())["published_policy"]
sys.path.insert(0, str(ANALYSIS))
import test_scripts_runnable as TSR   # the proven synthetic-fixture machinery
PACKAGE_RESULTS = ANALYSIS / "package_results.py"
CHAIN = ("behavior_rebuild.py", "battery_dispatch_policies.py",
         "package_results.py")


class SkipCase(Exception):
    pass


FIXTURE_ACTUAL = {"actual_billed": 2750,
                  "actual_billed_window": {"start": "2023-01-05",
                                           "end": "2024-01-03", "days": 364}}
"""The audited actual package_results.py quotes in `basis`. INVENTED for the
fixture ($2,750 over 364 days, 2023-01-05 through 2024-01-03) and deliberately
not the committed artifact's, so a case that finds these in `basis` cannot be
reading a typed literal."""

FIXTURE_WINDOW = {"start": "2023-02-01 00:00:00", "end": "2024-01-31 23:45:00"}
"""The modeled interval window, in behavior_rebuild.json's own timestamp form.
INVENTED, and deliberately a different window from FIXTURE_ACTUAL's."""


def _behavior_json(model_bill, a, b, c, d):
    return json.dumps({
        "window": dict(FIXTURE_WINDOW),
        "baseline": dict(FIXTURE_ACTUAL, model_bill=model_bill),
        "scenarios": {
            "a": {"saved": a}, "b": {"saved": b},
            "c": {"saved": c}, "d": {"saved": d}},
    })


_OMIT = object()
"""Sentinel for _dispatch_json(free_fix_scenario=...): leave the key OUT of the
artifact entirely, which is what a dispatch artifact written before the field
existed looks like -- a different shape from a key holding the wrong value, and
package_results.py has to refuse both."""


def _dispatch_json(published_save, evening_save, mid_marginal, mid_combined,
                    mid_bill, high_combined, high_bill, free_fix_scenario="a"):
    """battery_dispatch_policies.json as package_results.py reads it.

    free_fix_scenario is post_behavior's record of WHICH behavior scenario the
    dispatch ran on top of. It has to match packages.LOW's, so every fixture
    that feeds a no-EV behavior artifact must pair it with "c" here; pass _OMIT
    to model an artifact that predates the field.
    """
    post = {"mid": {"battery_marginal": mid_marginal, "combined_save": mid_combined,
                    "bill": mid_bill},
            "high": {"combined_save": high_combined, "bill": high_bill}}
    if free_fix_scenario is not _OMIT:
        post = dict({"free_fix_scenario": free_fix_scenario}, **post)
    return json.dumps({
        "published_policy": _published_policy(),
        "pw3": {_published_policy(): {"save": published_save},
                "evening": {"save": evening_save}},
        "post_behavior": post,
    })


# The explicit not-applicable STUB behavior_rebuild.py publishes for an EV-only
# section when the intake flag household.has_ev is false (issue #147). Copied
# from a genuinely generated no-EV behavior_rebuild.json rather than invented:
# same two keys, same marker value True, same reason wording, and -- the part
# that matters to package_results.py -- NO "saved" key at all.
NA_REASON = ("household.has_ev is false (intake applicability flag, "
             "DATA-SOURCES-CHEATSHEET.md) — the EV-only shift scenario does "
             "not apply to this household; set the flag true and complete the "
             "intake (charger.kw) to compute it")


def _behavior_json_no_ev(model_bill, c, d):
    """behavior_rebuild.json as the generator writes it for a household whose
    intake says household.has_ev is false: scenarios a and b are explicit
    not-applicable stubs carrying no figure, while c and d (pure house-load
    shifts, which exist for every household) hold real savings."""
    stub = {"not_applicable": True, "reason": NA_REASON}
    return json.dumps({
        "window": dict(FIXTURE_WINDOW),
        "baseline": dict(FIXTURE_ACTUAL, model_bill=model_bill),
        "scenarios": {"a": dict(stub), "b": dict(stub),
                      "c": {"saved": c}, "d": {"saved": d}},
    })


def _behavior_json_scenario_a(model_bill, a_node, b, c, d):
    """Like _behavior_json but with scenarios.a set to an ARBITRARY node, so a
    case can hand the script a malformed a (not a stub) and check that it still
    fails loudly."""
    return json.dumps({
        "window": dict(FIXTURE_WINDOW),
        "baseline": dict(FIXTURE_ACTUAL, model_bill=model_bill),
        "scenarios": {"a": a_node, "b": {"saved": b},
                      "c": {"saved": c}, "d": {"saved": d}},
    })


# One canonical fixture pair, reused (with deliberate variants) across cases
# so the expected package_results.json fields are hand-computable from these
# same numbers in every case.
BASE_BEHAVIOR = dict(model_bill=4904, a=1221, b=1009, c=1700, d=2179)
BASE_DISPATCH = dict(published_save=2328, evening_save=1720, mid_marginal=2238,
                     mid_combined=3459, mid_bill=1445, high_combined=3675,
                     high_bill=1229)


_HEADROOM_OMIT = object()


def _headroom_json(ampacity_leg="fail", position_leg="not_determined",
                   sum_rule="fail", shortfall_a=30.0, drop=_HEADROOM_OMIT):
    """data/service_headroom.json as package_results.py reads it: only the
    battery_inverter fields. The values are INVENTED for the fixture (a 30 A
    shortfall, two alternatives) and deliberately differ from the committed
    artifact's, so a case that passes cannot be reading the real file. `drop`
    names one battery_inverter key to leave out."""
    bi = {
        "unit": "Fixture Battery",
        "backfeed_breaker_a": 50.0,
        "verdict": "FIXTURE VERDICT",
        "ampacity_leg": ampacity_leg,
        "position_leg": position_leg,
        "shortfall_a": shortfall_a,
        "sum_rule": {"verdict": sum_rule},
        "alternatives_not_evaluated_here": ["fixture route one",
                                            "fixture route two"],
        "alternatives_note": "fixture note: none priced",
    }
    if drop is not _HEADROOM_OMIT:
        del bi[drop]
    return json.dumps({"battery_inverter": bi})


def _household_yaml(has_ev):
    """test_scripts_runnable.SYNTH_HOUSEHOLD as an EV or a genuinely EV-FREE
    intake.

    has_ev False sets household.has_ev false AND removes the charger block:
    behavior_rebuild.py refuses a declared charger beside a false flag, since
    the two contradict each other. Every edit asserts it took -- a string
    surgery that silently matched nothing would leave the EV household in place
    and make the no-EV cases below pass for the wrong reason."""
    hh = TSR.SYNTH_HOUSEHOLD
    assert "household:\n  pto_date: 2019-12-01\n" in hh, \
        "SYNTH_HOUSEHOLD's household block no longer has the shape this edit expects"
    assert "charger:\n  kw: 11.5\n" in hh, "SYNTH_HOUSEHOLD no longer declares a charger"
    if has_ev:
        return hh
    hh = hh.replace("household:\n  pto_date: 2019-12-01\n",
                    "household:\n  pto_date: 2019-12-01\n  has_ev: false\n")
    hh = hh.replace("charger:\n  kw: 11.5\n", "")
    assert "has_ev: false" in hh and "charger:" not in hh, hh
    return hh


def _build_root(tmp, has_ev=True):
    """A minimal repo-shaped root: package_results.py's _repo_root() only
    requires an 'analysis' and a 'data' subdirectory to exist (their contents
    are never inspected by that function).

    It also needs private/household.yaml now: package_results.py imports
    behavior_rebuild for the intake flag household.has_ev, which is the
    AUTHORITY on whether this household has an EV (issue #147). has_ev says
    which household this root is, and every case has to say -- an EV root under
    a no-EV artifact pair (or the reverse) is exactly what the applicability
    guard refuses."""
    (tmp / "analysis").mkdir()
    (tmp / "data").mkdir()
    (tmp / "private").mkdir()
    (tmp / "private" / "household.yaml").write_text(_household_yaml(has_ev))
    # package_results.py reads the battery's interconnection verdict from the
    # committed data/service_headroom.json and fails closed without it (issue
    # #321 finding 1), so every root carries one.
    (tmp / "data" / "service_headroom.json").write_text(_headroom_json())
    return tmp


BASE_NOEV_BEHAVIOR = dict(model_bill=3173.79, c=428.83, d=857.66)
"""The baseline/scenario figures a genuinely generated no-EV run produced.
Deliberately un-rounded: round(428.83) = 429, so a case that asserts
savings_yr == 429 fails against truncation as well as against the wrong
scenario."""

BASE_NOEV_DISPATCH = dict(published_save=1517, evening_save=1078, mid_marginal=1304,
                          mid_combined=1733, mid_bill=1441, high_combined=2016,
                          high_bill=1158, free_fix_scenario="c")
"""The dispatch figures the SAME genuinely generated no-EV run produced, so a
no-EV fixture pair is internally consistent the way a real cohort is: the
dispatch names scenario c, and its mid.combined_save is round(c.saved) plus
mid.battery_marginal (429 + 1304 = 1733). Read off the artifact, not invented."""


def _run(tmp):
    return subprocess.run([sys.executable, str(PACKAGE_RESULTS)], cwd=tmp,
                          capture_output=True, text=True, timeout=120)


def _committed_only_root(td, behavior_text, dispatch_text=None, has_ev=True):
    """A repo-shaped root holding ONLY the committed copy of both upstream
    artifacts -- the "operator already promoted" resolution path, which the
    cases below use so artifact RESOLUTION (covered by its own cases above)
    stays out of the way of what they are actually about."""
    tmp = _build_root(pathlib.Path(td), has_ev=has_ev)
    (tmp / "data" / "behavior_rebuild.json").write_text(behavior_text)
    (tmp / "data" / "battery_dispatch_policies.json").write_text(
        dispatch_text if dispatch_text is not None else _dispatch_json(**BASE_DISPATCH))
    return tmp


def case_no_current_run_copy_falls_back_to_committed_with_a_notice():
    """Neither behavior_rebuild.json nor battery_dispatch_policies.json has a
    current-run copy in the CWD -- only the committed data/ copies exist, the
    documented "operator already promoted" case. package_results.py must
    still run, reading both committed copies, and must say so out loud."""
    with tempfile.TemporaryDirectory() as td:
        tmp = _build_root(pathlib.Path(td))
        (tmp / "data" / "behavior_rebuild.json").write_text(
            _behavior_json(**BASE_BEHAVIOR))
        (tmp / "data" / "battery_dispatch_policies.json").write_text(
            _dispatch_json(**BASE_DISPATCH))

        r = _run(tmp)
        assert r.returncode == 0, f"package_results.py failed: {r.stderr[-2000:]}"
        assert "NOTICE: no current-run behavior_rebuild.json" in r.stdout, r.stdout
        assert "NOTICE: no current-run battery_dispatch_policies.json" in r.stdout, r.stdout
        assert "reading the committed" in r.stdout, r.stdout

        out = json.loads((tmp / "data" / "package_results.json").read_text())
        assert out["model_baseline_current_rates"] == BASE_BEHAVIOR["model_bill"], out
        assert out["packages"]["LOW"]["savings_yr"] == BASE_BEHAVIOR["a"], out
        assert out["packages"]["MID"]["battery_alone_yr"] == BASE_DISPATCH["published_save"], out
    return ("package_results.py falls back to the committed copy of both "
            "upstream artifacts when no current-run copy exists, and prints "
            "a NOTICE naming each fallback")


def case_disagreeing_current_run_copy_wins_and_is_announced_loudly():
    """A current-run copy exists in the CWD and DISAGREES with the committed
    data/ copy (the reproduction-with-new-inputs case issue #29 is about).
    The current run must win -- its figures, not the stale committed ones --
    and the mismatch must be announced loudly, not silently resolved."""
    with tempfile.TemporaryDirectory() as td:
        tmp = _build_root(pathlib.Path(td))
        # committed copies: the OLD, stale run
        (tmp / "data" / "behavior_rebuild.json").write_text(
            _behavior_json(**BASE_BEHAVIOR))
        (tmp / "data" / "battery_dispatch_policies.json").write_text(
            _dispatch_json(**BASE_DISPATCH))
        # current-run copies: a NEW run with different household inputs
        new_behavior = dict(BASE_BEHAVIOR, model_bill=5200, a=1500)
        new_dispatch = dict(BASE_DISPATCH, published_save=2600, mid_combined=3800)
        (tmp / "behavior_rebuild.json").write_text(_behavior_json(**new_behavior))
        (tmp / "battery_dispatch_policies.json").write_text(_dispatch_json(**new_dispatch))

        r = _run(tmp)
        assert r.returncode == 0, f"package_results.py failed: {r.stderr[-2000:]}"
        assert r.stdout.count("STALE COMMITTED ARTIFACT") == 2, (
            "expected one loud disagreement notice per artifact", r.stdout)
        assert "this run's behavior_rebuild.json differs" in r.stdout, r.stdout
        assert "this run's battery_dispatch_policies.json differs" in r.stdout, r.stdout

        out = json.loads((tmp / "data" / "package_results.json").read_text())
        # the CURRENT RUN's figures win, not the stale committed ones
        assert out["model_baseline_current_rates"] == new_behavior["model_bill"], out
        assert out["packages"]["LOW"]["savings_yr"] == new_behavior["a"], out
        assert out["packages"]["MID"]["battery_alone_yr"] == new_dispatch["published_save"], out
    return ("package_results.py prefers a disagreeing current-run copy over "
            "the committed one for both artifacts, and announces each "
            "mismatch loudly rather than resolving it in silence")


def case_malformed_current_run_copy_fails_closed():
    """A current-run copy that exists but is not valid JSON must ABORT the
    run -- never silently fall back to the committed copy, which is exactly
    how a stale figure would get published under a citation that looks
    current."""
    with tempfile.TemporaryDirectory() as td:
        tmp = _build_root(pathlib.Path(td))
        (tmp / "data" / "behavior_rebuild.json").write_text(
            _behavior_json(**BASE_BEHAVIOR))
        (tmp / "data" / "battery_dispatch_policies.json").write_text(
            _dispatch_json(**BASE_DISPATCH))
        # a present-but-broken current-run copy, paired with a VALID current-run
        # copy of the other artifact so the cohort check (issue #29 review) does
        # not itself abort first -- this case targets the malformed-JSON path.
        (tmp / "behavior_rebuild.json").write_text("{not valid json")
        (tmp / "battery_dispatch_policies.json").write_text(_dispatch_json(**BASE_DISPATCH))

        r = _run(tmp)
        assert r.returncode != 0, "package_results.py did not fail on a malformed artifact"
        assert "cannot parse artifact" in r.stderr, r.stderr
        assert "will not fall back past a broken artifact" in r.stderr, r.stderr
        assert not (tmp / "data" / "package_results.json").exists(), (
            "package_results.json was written despite the fail-closed abort")
    return ("package_results.py fails closed on a malformed current-run "
            "copy instead of silently falling back to the committed one")


def case_mixed_source_cohort_fails_closed():
    """A current-run copy of ONE upstream artifact exists but not the other --
    composing it with the OTHER's committed (possibly stale, possibly from an
    unrelated earlier session) copy would silently blend two different runs
    into one package figure while still exiting 0. Must fail closed naming
    which artifact is missing, for BOTH directions (behavior-only,
    dispatch-only)."""
    with tempfile.TemporaryDirectory() as td:
        tmp = _build_root(pathlib.Path(td))
        (tmp / "data" / "behavior_rebuild.json").write_text(
            _behavior_json(**BASE_BEHAVIOR))
        (tmp / "data" / "battery_dispatch_policies.json").write_text(
            _dispatch_json(**BASE_DISPATCH))
        # only a current-run behavior_rebuild.json -- no current-run dispatch copy
        (tmp / "behavior_rebuild.json").write_text(
            _behavior_json(**dict(BASE_BEHAVIOR, model_bill=5200)))

        r = _run(tmp)
        assert r.returncode != 0, "package_results.py accepted a mixed-source cohort"
        assert "mixed-source upstream artifacts" in r.stderr, r.stderr
        assert "battery_dispatch_policies.json does not" in r.stderr, r.stderr
        assert not (tmp / "data" / "package_results.json").exists(), (
            "package_results.json was written despite the mixed-source abort")

    with tempfile.TemporaryDirectory() as td:
        tmp = _build_root(pathlib.Path(td))
        (tmp / "data" / "behavior_rebuild.json").write_text(
            _behavior_json(**BASE_BEHAVIOR))
        (tmp / "data" / "battery_dispatch_policies.json").write_text(
            _dispatch_json(**BASE_DISPATCH))
        # only a current-run dispatch copy -- no current-run behavior copy
        (tmp / "battery_dispatch_policies.json").write_text(
            _dispatch_json(**dict(BASE_DISPATCH, published_save=2600)))

        r = _run(tmp)
        assert r.returncode != 0, "package_results.py accepted a mixed-source cohort"
        assert "mixed-source upstream artifacts" in r.stderr, r.stderr
        assert "behavior_rebuild.json does not" in r.stderr, r.stderr
        assert not (tmp / "data" / "package_results.json").exists(), (
            "package_results.json was written despite the mixed-source abort")
    return ("package_results.py refuses a mixed-source cohort (a current-run "
            "copy of only ONE upstream artifact) in both directions, naming "
            "the missing artifact, rather than silently blending a current "
            "run with the other artifact's committed copy")


def case_neither_copy_exists_fails_closed_with_a_clear_message():
    """Neither a current-run nor a committed copy exists at all -- the
    ordering contract was simply not followed (upstream generator never
    ran). This must name which artifact is missing and how to fix it, not
    crash with a bare traceback."""
    with tempfile.TemporaryDirectory() as td:
        tmp = _build_root(pathlib.Path(td))
        r = _run(tmp)
        assert r.returncode != 0, "package_results.py did not fail with no artifacts at all"
        assert "no behavior_rebuild.json artifact" in r.stderr, r.stderr
        assert "behavior_rebuild.py" in r.stderr, r.stderr
    return ("package_results.py fails closed with a clear message naming "
            "the missing artifact and its generator when neither copy exists")


def case_no_ev_household_low_package_is_scenario_c():
    """Issue #147: on a household whose intake says household.has_ev is false,
    behavior_rebuild.py publishes scenarios a and b as explicit not-applicable
    stubs with no figure at all. The LOW package must NOT vanish and must not
    be read out of a stub -- it becomes scenario c, the pure 25% flexible
    house-load shift, which is a real free fix for every household. Its range
    becomes [c, d] and its note names the flag that decided it."""
    with tempfile.TemporaryDirectory() as td:
        # the no-EV behavior artifact PAIRED with the no-EV dispatch artifact
        # from the same run: the two must name the same free fix, and issue
        # #147's own guard refuses the pair if they do not.
        tmp = _committed_only_root(td, _behavior_json_no_ev(**BASE_NOEV_BEHAVIOR),
                                   _dispatch_json(**BASE_NOEV_DISPATCH),
                                   has_ev=False)

        r = _run(tmp)
        assert r.returncode == 0, (
            "package_results.py failed on a valid no-EV artifact -- a "
            f"not-applicable stub is a VALID artifact, not a broken one: {r.stderr[-2000:]}")

        out = json.loads((tmp / "data" / "package_results.json").read_text())
        low = out["packages"]["LOW"]
        c, d = (round(BASE_NOEV_BEHAVIOR["c"]), round(BASE_NOEV_BEHAVIOR["d"]))
        assert low["free_fix_scenario"] == "c", low
        assert low["savings_yr"] == c, (low["savings_yr"], c)
        assert low["savings_range"] == [c, d], low["savings_range"]
        assert low["cost"] == 0, low["cost"]          # the free fix is still free
        assert "household.has_ev" in low["note"], low["note"]
        base = round(BASE_NOEV_BEHAVIOR["model_bill"])
        assert low["projected_bill_current_rates_yr"] == base - c, low
        # and nothing anywhere may quote a figure off the stubs
        assert "not_applicable" not in json.dumps(out), out
    return ("a no-EV household's LOW package is scenario c (savings_yr, "
            "savings_range and projected bill all derived from c/d), is still "
            "free, and names household.has_ev in its note")


def case_ev_household_low_package_is_still_scenario_a():
    """Positive control for the case above. An ordinary EV household still
    gets the EV-only rung: LOW = scenario a, range [b, c], free_fix_scenario
    "a". Without this, the no-EV case would pass just as happily against a
    script that had been broken into always choosing c."""
    with tempfile.TemporaryDirectory() as td:
        tmp = _committed_only_root(td, _behavior_json(**BASE_BEHAVIOR))

        r = _run(tmp)
        assert r.returncode == 0, f"package_results.py failed: {r.stderr[-2000:]}"

        out = json.loads((tmp / "data" / "package_results.json").read_text())
        low = out["packages"]["LOW"]
        assert low["free_fix_scenario"] == "a", low
        assert low["savings_yr"] == BASE_BEHAVIOR["a"], low
        assert low["savings_range"] == [BASE_BEHAVIOR["b"], BASE_BEHAVIOR["c"]], low
        assert low["cost"] == 0, low["cost"]
        assert "EV-only" in low["note"], low["note"]
        assert "household.has_ev" not in low["note"], low["note"]
    return ("an EV household's LOW package is still scenario a with range "
            "[b, c] and free_fix_scenario \"a\" -- the no-EV branch does not "
            "capture the ordinary household")


def case_low_savings_is_always_the_named_scenarios_rounded_saving():
    """The load-bearing invariant behind the new free_fix_scenario field:

        savings_yr == round(scenarios[free_fix_scenario].saved)

    report_tokens._free_fix_saving cross-checks package_results.json against
    behavior_rebuild.json by reading WHICH scenario fed savings_yr out of this
    field. If the field ever names a scenario that did not feed savings_yr, that
    consumer silently checks the wrong number -- it does not fail, it just stops
    guarding anything. Assert it generically (look the value up by the name the
    artifact itself gives) for BOTH households, off fractional savings so the
    rounding is real work rather than an identity."""
    ev = dict(model_bill=4903.61, a=1220.85, b=1008.72, c=1699.50, d=2178.83)
    fixtures = [
        ("EV", _behavior_json(**ev), _dispatch_json(**BASE_DISPATCH), "a", True),
        ("no-EV", _behavior_json_no_ev(**BASE_NOEV_BEHAVIOR),
         _dispatch_json(**BASE_NOEV_DISPATCH), "c", False),
    ]
    for label, behavior_text, dispatch_text, expected_key, has_ev in fixtures:
        with tempfile.TemporaryDirectory() as td:
            tmp = _committed_only_root(td, behavior_text, dispatch_text,
                                       has_ev=has_ev)
            r = _run(tmp)
            assert r.returncode == 0, f"{label}: {r.stderr[-2000:]}"

            low = json.loads((tmp / "data" / "package_results.json").read_text()
                             )["packages"]["LOW"]
            named = low["free_fix_scenario"]
            assert named == expected_key, (label, named, expected_key)
            sc = json.loads(behavior_text)["scenarios"][named]
            assert "saved" in sc, (
                f"{label}: free_fix_scenario names {named!r}, which the behavior "
                f"artifact publishes with no saved figure at all: {sc}")
            assert low["savings_yr"] == round(sc["saved"]), (
                f"{label}: savings_yr {low['savings_yr']} is not "
                f"round(scenarios[{named!r}].saved) = {round(sc['saved'])} -- "
                "free_fix_scenario names a scenario that did not feed it, so "
                "report_tokens._free_fix_saving would cross-check the wrong number")
    return ("savings_yr is round(scenarios[free_fix_scenario].saved) on both an "
            "EV and a no-EV household, so the report-side cross-check reads the "
            "scenario that actually fed the figure")


def case_malformed_scenario_a_still_fails_loudly():
    """A not-applicable STUB is a valid artifact; a MALFORMED scenarios.a is
    not, and must keep failing. The distinction is the explicit marker, not
    "a that cannot be read": if the branch ever widened to any unreadable a,
    a genuinely broken behavior artifact would be published as a no-EV
    household and the EV rung would silently disappear from the report.

    Three shapes that are NOT the marker, all of which must abort before
    package_results.json is written."""
    variants = [
        ("a dict with no saved figure and no marker", {"label": "a: EV only"}),
        ("a that is not a dict at all", 1221),
        ("an explicit not_applicable FALSE with no figure", {"not_applicable": False}),
    ]
    for label, a_node in variants:
        with tempfile.TemporaryDirectory() as td:
            tmp = _committed_only_root(td, _behavior_json_scenario_a(
                model_bill=BASE_BEHAVIOR["model_bill"], a_node=a_node,
                b=BASE_BEHAVIOR["b"], c=BASE_BEHAVIOR["c"], d=BASE_BEHAVIOR["d"]))

            r = _run(tmp)
            assert r.returncode != 0, (
                f"{label}: package_results.py accepted a malformed scenarios.a "
                "-- a broken artifact was treated as a no-EV household")
            assert not (tmp / "data" / "package_results.json").exists(), (
                f"{label}: package_results.json was written from a malformed "
                "behavior artifact")
    return ("a malformed scenarios.a (no saved figure, not a dict, or "
            "not_applicable false) still aborts the run -- only the explicit "
            "not_applicable:true marker is read as a no-EV household")


def case_free_fix_scenario_mismatch_between_the_artifacts_fails_closed():
    """The two upstream artifacts must be composing the SAME free fix.

    packages.MID/HIGH come out of post_behavior, which is one behavior scenario
    plus the battery, re-billed end to end. packages.LOW is that same scenario
    alone. If the two generators picked different scenarios, MID stops being
    "LOW plus the battery" and becomes a figure spliced from two pipelines --
    CLAUDE.md 9's one-pipeline-per-package-figure rule, in the same shape the
    cohort check already guards across RUNS. Three ways the pair can disagree,
    all of which must abort before package_results.json is written.

    WHICH guard catches each shape is checked too, because issue #147 moved the
    boundary. packages.LOW's scenario now comes from the intake flag
    household.has_ev rather than from the behavior artifact, so on a household
    whose intake settles the question a dispatch artifact naming the OTHER
    scenario is a different household's artifact, and the applicability guard
    reports it at resolution -- earlier, and with the flag named. The free-fix
    cross-check keeps the shape the flag CANNOT settle: a dispatch artifact
    that names no scenario at all, which the applicability guard has nothing to
    compare and deliberately passes through.
    """
    noev = _behavior_json_no_ev(**BASE_NOEV_BEHAVIOR)
    ev = _behavior_json(**BASE_BEHAVIOR)
    APPLIC = "EV APPLICABILITY MISMATCH"
    FREEFIX = "free-fix scenario mismatch"
    variants = [
        ("a no-EV behavior artifact under an EV dispatch block", False, noev,
         _dispatch_json(**dict(BASE_NOEV_DISPATCH, free_fix_scenario="a")),
         APPLIC, ("household.has_ev", "'a'", "battery_dispatch_policies.json",
                  "battery_dispatch_policies.py")),
        ("an EV behavior artifact under a no-EV dispatch block", True, ev,
         _dispatch_json(**dict(BASE_DISPATCH, free_fix_scenario="c")),
         APPLIC, ("household.has_ev", "'c'", "battery_dispatch_policies.json",
                  "battery_dispatch_policies.py")),
        # An artifact written before the field existed is a mismatch too: its
        # generator could not have made this choice deliberately, so the pair
        # is unverifiable rather than merely unlabelled.
        ("a dispatch artifact written before free_fix_scenario existed", False,
         noev, _dispatch_json(**dict(BASE_NOEV_DISPATCH, free_fix_scenario=_OMIT)),
         FREEFIX, ("battery_dispatch_policies.json",
                   "battery_dispatch_policies.py", "behavior_rebuild.json",
                   "behavior_rebuild.py", "package_results.py", "None", "'c'")),
    ]
    for label, has_ev, behavior_text, dispatch_text, expected, tokens in variants:
        with tempfile.TemporaryDirectory() as td:
            tmp = _committed_only_root(td, behavior_text, dispatch_text,
                                       has_ev=has_ev)

            r = _run(tmp)
            assert r.returncode != 0, (
                f"{label}: package_results.py composed packages.MID from a "
                "DIFFERENT behavior scenario than packages.LOW")
            assert expected in r.stderr, (label, expected, r.stderr)
            # the artifacts and generators named, so the operator knows which
            # files disagree and which scripts wrote them
            for token in tokens:
                assert token in r.stderr, (label, token, r.stderr)
            assert not (tmp / "data" / "package_results.json").exists(), (
                f"{label}: package_results.json was written despite the "
                "mismatch abort")
    return ("package_results.py refuses a free-fix disagreement between "
            "behavior_rebuild.json and battery_dispatch_policies.json in both "
            "directions (as an EV-applicability mismatch against the intake "
            "flag) and when the dispatch artifact predates the field (as a "
            "free-fix scenario mismatch), naming the artifacts and generators")


def case_upstream_artifact_from_the_other_household_is_refused():
    """Issue #147, the defect itself, in the shape that shipped: a household
    whose intake says household.has_ev is false, running with NO current-run
    upstream copies, composed its packages out of the committed EV household's
    artifacts and exited 0. packages.LOW came back as a $1,221/yr EV
    charge-reschedule package -- and packages.LOW feeds S0_VERDICT, S7_VERDICT
    and S15_VERDICT, so the published report told a household with no EV to
    reprogram a charger it does not own.

    package_results.py used to derive that branch from the ARTIFACT
    (_is_not_applicable on scenarios a/b), which let the artifact declare which
    household the run was about. Its two existing guards cannot catch this:
    _check_cohort compares file CO-PRESENCE, and the free-fix cross-check
    compares the two artifacts to EACH OTHER -- and two artifacts from the same
    (other) household agree with each other perfectly.

    Every direction and both resolution paths, since guarding only the
    committed fallback would leave the identical defect for a stale current-run
    file another household's run left in the working directory:

      household  | artifacts  | which artifact carries the mismatch
      no EV      | EV         | behavior_rebuild.json (scenarios a/b)
      no EV      | EV         | battery_dispatch_policies.json (free_fix_scenario)
      EV         | no EV      | behavior_rebuild.json  (the mirror)
      EV         | no EV      | battery_dispatch_policies.json (the mirror)
    """
    ev_pair = (_behavior_json(**BASE_BEHAVIOR), _dispatch_json(**BASE_DISPATCH))
    noev_pair = (_behavior_json_no_ev(**BASE_NOEV_BEHAVIOR),
                 _dispatch_json(**BASE_NOEV_DISPATCH))
    variants = [
        # (label, this run's intake, behavior text, dispatch text,
        #  the artifact the message must name, the phrase it must carry)
        #
        # FIRST TWO: the shipped reproduction and its mirror -- BOTH artifacts
        # from the other household, which is what a clean checkout with no
        # current-run copies actually hands you. This is the pair the two
        # existing guards cannot see: the artifacts are co-present (so
        # _check_cohort passes) and they agree with EACH OTHER on the free fix
        # (so the free-fix cross-check passes). Only a comparison against the
        # INTAKE FLAG can tell that neither of them is this household's.
        ("no-EV household handed the EV household's whole cohort",
         False, ev_pair[0], ev_pair[1], "behavior_rebuild.json",
         "real EV-shift savings"),
        ("EV household handed the no-EV household's whole cohort",
         True, noev_pair[0], noev_pair[1], "behavior_rebuild.json",
         "not-applicable"),
        ("no-EV household handed the EV household's behavior artifact",
         False, ev_pair[0], noev_pair[1], "behavior_rebuild.json",
         "real EV-shift savings"),
        ("no-EV household handed the EV household's dispatch artifact",
         False, noev_pair[0], ev_pair[1], "battery_dispatch_policies.json",
         "free_fix_scenario 'a'"),
        ("EV household handed the no-EV household's behavior artifact",
         True, noev_pair[0], ev_pair[1], "behavior_rebuild.json",
         "not-applicable"),
        ("EV household handed the no-EV household's dispatch artifact",
         True, ev_pair[0], noev_pair[1], "battery_dispatch_policies.json",
         "free_fix_scenario 'c'"),
    ]
    for where in ("committed", "current-run"):
        for label, has_ev, behavior_text, dispatch_text, named, phrase in variants:
            with tempfile.TemporaryDirectory() as td:
                tmp = _build_root(pathlib.Path(td), has_ev=has_ev)
                if where == "committed":
                    # the committed data/ copies only -- the resolution path the
                    # reproduction used (no current-run copy in the CWD at all)
                    (tmp / "data" / "behavior_rebuild.json").write_text(behavior_text)
                    (tmp / "data" / "battery_dispatch_policies.json").write_text(
                        dispatch_text)
                else:
                    # a current-run copy of BOTH (so the cohort check passes),
                    # left behind by another household's run in this very
                    # working directory. This copy WINS the resolution, so a
                    # guard placed only on the fallback path would never see it.
                    (tmp / "behavior_rebuild.json").write_text(behavior_text)
                    (tmp / "battery_dispatch_policies.json").write_text(dispatch_text)
                    (tmp / "data" / "behavior_rebuild.json").write_text(behavior_text)
                    (tmp / "data" / "battery_dispatch_policies.json").write_text(
                        dispatch_text)

                r = _run(tmp)
                ctx = f"{where}/{label}"
                assert r.returncode != 0, (
                    f"{ctx}: package_results.py composed this household's "
                    f"packages out of another household's artifacts:\n{r.stdout}")
                assert "EV APPLICABILITY MISMATCH" in r.stderr, (ctx, r.stderr)
                # the message must name the intake FLAG (what settled it), the
                # ARTIFACT that disagrees, what each says, the harm, and the
                # remedy -- an operator has to be able to act on it
                assert "household.has_ev" in r.stderr, (ctx, r.stderr)
                assert named in r.stderr, (ctx, named, r.stderr)
                assert phrase in r.stderr, (ctx, phrase, r.stderr)
                assert "CLAUDE.md" in r.stderr, (ctx, r.stderr)
                assert not (tmp / "data" / "package_results.json").exists(), (
                    f"{ctx}: package_results.json was written despite the "
                    "applicability abort")

    # POSITIVE CONTROL, in the same case: without it a script that refused
    # EVERY pair would pass all eight assertions above. Both matched
    # households, both resolution paths.
    for has_ev, (behavior_text, dispatch_text), scenario in (
            (True, ev_pair, "a"), (False, noev_pair, "c")):
        for where in ("committed", "current-run"):
            with tempfile.TemporaryDirectory() as td:
                tmp = _build_root(pathlib.Path(td), has_ev=has_ev)
                (tmp / "data" / "behavior_rebuild.json").write_text(behavior_text)
                (tmp / "data" / "battery_dispatch_policies.json").write_text(
                    dispatch_text)
                if where == "current-run":
                    (tmp / "behavior_rebuild.json").write_text(behavior_text)
                    (tmp / "battery_dispatch_policies.json").write_text(dispatch_text)

                r = _run(tmp)
                ctx = f"{where}/has_ev={has_ev}"
                assert r.returncode == 0, (
                    f"{ctx}: package_results.py refused a MATCHING household "
                    f"and artifact pair: {r.stderr[-2000:]}")
                low = json.loads((tmp / "data" / "package_results.json").read_text()
                                 )["packages"]["LOW"]
                assert low["free_fix_scenario"] == scenario, (ctx, low)
    return ("package_results.py refuses an upstream artifact whose EV "
            "applicability disagrees with this run's household.has_ev -- both "
            "artifacts, both directions, and on the current-run copy as well "
            "as the committed fallback -- naming the flag, the artifact and "
            "the harm, writing nothing; and still composes packages for a "
            "household whose artifacts match it")


def _generated_cohort(tmp, has_ev):
    """Run the REAL generator chain on a synthetic year and return its cohort.

    Fixtures can only check what package_results.py does with numbers handed to
    it. What issue #147 is actually about is what battery_dispatch_policies.py
    COMPUTES for a household with no EV, so these two cases build a repo-shaped
    root with test_scripts_runnable.py's synthetic export and run all three
    generators in order, exactly as CLAUDE.md's section 9 gate does.

    has_ev False rewrites private/household.yaml the way a no-EV intake reads:
    household.has_ev false AND no charger block at all -- behavior_rebuild.py
    refuses a charger.kw sitting beside a false flag, since the two contradict
    each other. Returns the three parsed artifacts.
    """
    TSR._build_throwaway_root(tmp, synthetic=True)
    if not has_ev:
        hh = tmp / "private" / "household.yaml"
        text = hh.read_text().replace(
            "household:\n  pto_date: 2019-12-01\n",
            "household:\n  pto_date: 2019-12-01\n  has_ev: false\n")
        text = text.replace("charger:\n  kw: 11.5\n", "")
        assert "has_ev: false" in text and "charger:" not in text, (
            "the no-EV intake edit did not take -- test_scripts_runnable."
            f"SYNTH_HOUSEHOLD changed shape:\n{text}")
        hh.write_text(text)
    who = "an EV" if has_ev else "a no-EV"
    for script in CHAIN:
        r = subprocess.run([sys.executable, script], cwd=tmp,
                           capture_output=True, text=True, timeout=1800)
        assert r.returncode == 0, (
            f"{script} failed on {who} synthetic household: {r.stderr[-3000:]}")
    return (json.loads((tmp / "behavior_rebuild.json").read_text()),
            json.loads((tmp / "battery_dispatch_policies.json").read_text()),
            json.loads((tmp / "data" / "package_results.json").read_text()))


def _assert_one_free_fix_across_the_packages(behavior, dispatch, packages,
                                             scenario, moved_key):
    """The invariant both households must satisfy: ONE free fix, in all three
    packages, from one integrated run.

      post_behavior.free_fix_scenario == packages.LOW.free_fix_scenario
      post_behavior.behavior_save     == round(scenarios[that].saved)
      packages.MID.savings_yr         == LOW.savings_yr + mid.battery_marginal
      packages.MID.savings_yr          > MID.battery_alone_yr

    The last line is the one the defect broke: with the EV shift applied
    unconditionally, a no-EV run's post_behavior was the battery on the bare
    baseline, so MID.savings_yr EQUALLED battery_alone_yr and the free fix
    LOW reports was simply missing from MID.

    The two dollar identities carry a 1-dollar tolerance because each side is
    rounded independently -- behavior_save and battery_marginal are each
    round()ed before they are added, while combined_save rounds the sum -- so an
    exact test would be a rounding test, not a composition test. A missing free
    fix is hundreds of dollars, far outside it.
    """
    pb = dispatch["post_behavior"]
    low, mid = packages["LOW"], packages["MID"]
    sc = behavior["scenarios"][scenario]
    assert pb["free_fix_scenario"] == scenario, pb
    assert low["free_fix_scenario"] == scenario, low
    assert abs(pb["behavior_save"] - round(sc["saved"])) <= 1, (
        f"post_behavior.behavior_save {pb['behavior_save']} is not scenario "
        f"{scenario}'s own saving {round(sc['saved'])} -- the dispatch ran on "
        "top of a different shift than the one packages.LOW reports")
    assert pb["kwh_moved"] == round(sc[moved_key]), (
        f"post_behavior.kwh_moved {pb['kwh_moved']} is not scenario "
        f"{scenario}'s {moved_key} {round(sc[moved_key])}")
    assert pb["kwh_moved"] > 0, (
        f"the free fix moved no energy at all, so scenario {scenario} was a "
        "no-op and the battery was dispatched on the bare baseline")
    assert abs(mid["savings_yr"]
               - (low["savings_yr"] + pb["mid"]["battery_marginal"])) <= 1, (
        f"MID.savings_yr {mid['savings_yr']} is not LOW's free fix "
        f"{low['savings_yr']} plus the battery's own post-fix marginal "
        f"{pb['mid']['battery_marginal']}")
    assert mid["savings_yr"] > mid["battery_alone_yr"], (
        f"MID.savings_yr {mid['savings_yr']} does not exceed the battery's "
        f"stand-alone saving {mid['battery_alone_yr']}, so the free fix "
        f"packages.LOW reports (${low['savings_yr']}) is not in MID at all")


def case_no_ev_mid_package_includes_the_scenario_c_free_fix():
    """Issue #147, the defect itself. battery_dispatch_policies.py applied the
    EV shift unconditionally before dispatching. On a household with no EV that
    shift is a NO-OP -- there are no sessions to move -- so post_behavior was
    the battery on the untouched baseline while packages.LOW was scenario c,
    and packages.MID/HIGH silently dropped the free fix that LOW reports.

    Run the real chain on a synthetic no-EV household and require the fix to be
    in all three packages: the dispatch must name scenario c, must have moved
    scenario c's own kWh, and MID must exceed the battery's stand-alone saving.
    """
    with tempfile.TemporaryDirectory() as td:
        behavior, dispatch, packages = _generated_cohort(
            pathlib.Path(td), has_ev=False)
    _assert_one_free_fix_across_the_packages(
        behavior, dispatch, packages["packages"], "c", "house_kwh_moved")
    mid = packages["packages"]["MID"]
    assert "house-load shift" in mid["note"], (
        f"MID's note still describes an EV shift on a household with no EV: "
        f"{mid['note']}")
    assert "EV shift" not in mid["note"], mid["note"]
    assert "house-load shift" in packages["packages"]["HIGH"]["note"], (
        packages["packages"]["HIGH"]["note"])
    return ("a no-EV household's MID package carries scenario c's free fix: "
            "battery_dispatch_policies.py shifts flexible house load before "
            "dispatching, names scenario c in post_behavior, and MID exceeds "
            "the battery's stand-alone saving by that fix's own value")


def case_ev_mid_package_still_includes_the_scenario_a_free_fix():
    """Positive control for the case above, on the same synthetic year with the
    intake left as an EV household. Without it, the no-EV case would pass just
    as happily against a generator broken into ALWAYS shifting house load --
    which would silently replace the EV reschedule this report is built on."""
    with tempfile.TemporaryDirectory() as td:
        behavior, dispatch, packages = _generated_cohort(
            pathlib.Path(td), has_ev=True)
    _assert_one_free_fix_across_the_packages(
        behavior, dispatch, packages["packages"], "a", "kwh_moved")
    mid = packages["packages"]["MID"]
    assert "EV shift" in mid["note"], mid["note"]
    assert "house-load shift" not in mid["note"], mid["note"]
    assert not _is_stub(behavior["scenarios"]["a"]), (
        "the EV control household published scenario a as a not-applicable "
        "stub, so this case was never exercising the EV path")
    return ("an EV household's MID package still carries scenario a's EV "
            "shift -- the no-EV branch does not capture the ordinary "
            "household, and post_behavior still names scenario a")


def _ev_root(td, headroom_text=None):
    tmp = _committed_only_root(td, _behavior_json(**BASE_BEHAVIOR))
    if headroom_text is None:
        (tmp / "data" / "service_headroom.json").unlink()
    else:
        (tmp / "data" / "service_headroom.json").write_text(headroom_text)
    return tmp


def case_site_constraints_are_read_from_the_headroom_artifact():
    """Issue #321 finding 1: the payback is published beside the panel
    constraint, and every constraint value is the headroom artifact's own.
    Fixture: ampacity leg fail, position leg not_determined, sum rule fail,
    30 A shortfall, two unpriced alternatives. Expected values are written out
    by hand from that fixture."""
    with tempfile.TemporaryDirectory() as td:
        tmp = _ev_root(td, _headroom_json())
        r = _run(tmp)
        assert r.returncode == 0, r.stderr[-2000:]
        sc = json.loads((tmp / "data" / "package_results.json").read_text()
                        )["site_constraints"]
    assert sc["source"] == "data/service_headroom.json:battery_inverter", sc
    assert sc["unit"] == "Fixture Battery" and sc["backfeed_breaker_a"] == 50.0, sc
    assert sc["interconnection_verdict"] == "FIXTURE VERDICT", sc
    assert sc["busbar_backfeed_shortfall_a"] == 30.0, sc
    assert sc["panel_tests"] == {
        "busbar_120_percent_ampacity_leg": "fail",
        "busbar_120_percent_position_leg": "not_determined",
        "sum_of_breakers_rule": "fail"}, sc
    assert sc["panel_tests_failed"] == ["busbar_120_percent_ampacity_leg",
                                        "sum_of_breakers_rule"], sc
    assert sc["panel_tests_not_determined"] == [
        "busbar_120_percent_position_leg"], sc
    assert sc["alternative_connections"] == ["fixture route one",
                                             "fixture route two"], sc
    assert sc["alternative_connections_note"] == "fixture note: none priced", sc
    assert sc["alternative_connections_priced"] is False, sc
    assert sc["connection_cost_usd"] is None, sc
    assert sc["connection_cost_status"] == "not_determined", sc
    assert sc["installed_payback_determined"] is False, sc
    assert sc["installed_payback_status"] == "not_determined", sc
    assert "FIXTURE VERDICT" in sc["installed_payback_reason"], sc
    assert "not priced" in sc["installed_payback_reason"], sc
    # ampacity leg fail + position leg not_determined -> the connection FAILS
    assert sc["load_side_connection_status"] == "fail", sc
    assert sc["panel_supports_load_side_connection"] is False, sc
    assert sc["connection_quote_present"] is False, sc
    assert sc["installed_payback_blockers"] == [
        "load_side_connection_failed", "connection_quote_absent"], sc
    return ("site_constraints carries the headroom artifact's failed tests, "
            "30 A shortfall and unpriced alternatives, and the installed "
            "payback reads not_determined")


def _site(amp, pos, sum_rule="fail"):
    """site_constraints from one run on a hand-built headroom fixture."""
    with tempfile.TemporaryDirectory() as td:
        tmp = _ev_root(td, _headroom_json(ampacity_leg=amp, position_leg=pos,
                                          sum_rule=sum_rule))
        r = _run(tmp)
        assert r.returncode == 0, r.stderr[-2000:]
        return json.loads((tmp / "data" / "package_results.json").read_text()
                          )["site_constraints"]


def _assert_no_quote_no_payback(sc, label):
    """What holds in EVERY fixture: no intake field carries a quote, so none is
    present, no cost is invented and the installed payback is not determined."""
    assert sc["connection_quote_present"] is False, (label, sc)
    assert sc["connection_quote_status"] == "absent", (label, sc)
    assert "household.yaml" in sc["connection_quote_source"], (label, sc)
    assert sc["connection_cost_usd"] is None, (label, sc)
    assert sc["connection_cost_status"] == "not_determined", (label, sc)
    assert sc["installed_payback_determined"] is False, (label, sc)
    assert sc["installed_payback_status"] == "not_determined", (label, sc)
    assert "connection_quote_absent" in sc["installed_payback_blockers"], (label, sc)


def case_passing_panel_without_a_quote_is_not_a_determined_payback():
    """Second review of issue #321: a panel passing BOTH busbar legs was
    published as a determined installed payback although no quote exists.
    Fixture: ampacity leg pass, position leg pass (sum rule fail and pass both
    tried: it is an alternative path and must not change the answer). Expected
    by hand: the panel supports the connection, the ONLY blocker is the absent
    quote, and the payback stays not determined."""
    for sum_rule in ("fail", "pass"):
        sc = _site("pass", "pass", sum_rule)
        assert sc["load_side_connection_status"] == "pass", sc
        assert sc["panel_supports_load_side_connection"] is True, sc
        assert sc["installed_payback_blockers"] == ["connection_quote_absent"], sc
        assert "no quote" in sc["installed_payback_reason"], sc
        assert "passes both legs" in sc["installed_payback_reason"], sc
        _assert_no_quote_no_payback(sc, sum_rule)
    return ("a panel passing both busbar legs supports the load-side "
            "connection, yet with no quote present the installed payback is "
            "not determined and the only blocker is connection_quote_absent")


def case_failing_panel_is_reported_as_fail_not_as_unresolved():
    """Either conjunctive leg failing rules the load-side connection out,
    whatever the other leg says. Three hand-built pairings, each expected to
    read fail / False with both blockers."""
    for amp, pos in (("fail", "pass"), ("pass", "fail"),
                     ("fail", "not_determined")):
        sc = _site(amp, pos)
        assert sc["load_side_connection_status"] == "fail", (amp, pos, sc)
        assert sc["panel_supports_load_side_connection"] is False, (amp, pos, sc)
        assert sc["installed_payback_blockers"] == [
            "load_side_connection_failed", "connection_quote_absent"], (amp, pos, sc)
        _assert_no_quote_no_payback(sc, (amp, pos))
    return ("a failed busbar leg reads load_side_connection_status fail and "
            "panel_supports_load_side_connection false (3 pairings), with the "
            "failed connection and the absent quote both listed as blockers")


def case_unresolved_panel_test_is_reported_as_not_determined():
    """No leg fails but at least one is not determined: the panel is neither
    shown to support the connection nor shown to rule it out. Expected by
    hand: the string "not_determined", never false and never true."""
    for amp, pos in (("pass", "not_determined"), ("not_determined", "pass"),
                     ("not_determined", "not_determined")):
        sc = _site(amp, pos)
        assert sc["load_side_connection_status"] == "not_determined", (amp, pos, sc)
        assert sc["panel_supports_load_side_connection"] == "not_determined", (
            amp, pos, sc)
        assert sc["installed_payback_blockers"] == [
            "load_side_connection_not_determined",
            "connection_quote_absent"], (amp, pos, sc)
        _assert_no_quote_no_payback(sc, (amp, pos))
    return ("an unresolved busbar leg with none failed reads "
            "load_side_connection_status not_determined (3 pairings), distinct "
            "from both pass and fail")


def case_basis_quotes_the_behavior_artifacts_own_audited_actual():
    """`basis` reads the audited actual and both service-date ranges from the
    behavior artifact. Fixture actual: $2,750 over 364 days, 2023-01-05 through
    2024-01-03 (FIXTURE_ACTUAL, invented). Fixture modeled window: 2023-02-01
    through 2024-01-31 (FIXTURE_WINDOW, invented). The sentence must carry
    each amount beside its own window, must call the bill window different
    only when its service dates differ from the modeled window's, must not date
    the tariffs the actual was billed on by one year, and an artifact without
    any of those fields must stop the run."""
    with tempfile.TemporaryDirectory() as td:
        tmp = _ev_root(td, _headroom_json())
        r = _run(tmp)
        assert r.returncode == 0, r.stderr[-2000:]
        doc = json.loads((tmp / "data" / "package_results.json").read_text())
        basis = doc["basis"]
    # every dollar figure is labelled as a pre-settlement balance or a change
    # in one, never as a payable bill
    assert doc["settlement_modeled"] is False, doc
    for needle in ("signed annual balance before settlement", "savings_yr",
                   "not determined", "payable"):
        assert needle in doc["quantity_label"], (needle, doc["quantity_label"])
    assert "actual 364-day billed baseline $2,750 " in basis, basis
    assert "3,282" not in basis and "365-day" not in basis, basis
    # each amount sits beside its own service dates, from the fixture
    assert ("baseline $4,904 modeled for 2023-02-01 through 2024-01-31 at "
            "6/1/2026 rates") in basis, basis
    assert ("billed baseline $2,750 for 2023-01-05 through 2024-01-03, a "
            "different window, billed at each period's own rates") in basis, basis
    for stale in ("vintage tariffs", "2025-07-24", "2026-07-23", "2025-06-27",
                  "2026-06-26"):
        assert stale not in basis, (stale, basis)
    # equal service dates: both ranges are printed and the bill window is not
    # called different
    with tempfile.TemporaryDirectory() as td:
        tmp = _ev_root(td, _headroom_json())
        same = json.loads(_behavior_json(**BASE_BEHAVIOR))
        same["window"] = {"start": FIXTURE_ACTUAL["actual_billed_window"]["start"] + " 00:00:00",
                          "end": FIXTURE_ACTUAL["actual_billed_window"]["end"] + " 23:45:00"}
        (tmp / "data" / "behavior_rebuild.json").write_text(json.dumps(same))
        r = _run(tmp)
        assert r.returncode == 0, r.stderr[-2000:]
        same_basis = json.loads(
            (tmp / "data" / "package_results.json").read_text())["basis"]
    assert ("baseline $4,904 modeled for 2023-01-05 through 2024-01-03 at "
            "6/1/2026 rates") in same_basis, same_basis
    assert ("billed baseline $2,750 for 2023-01-05 through 2024-01-03, billed "
            "at each period's own rates") in same_basis, same_basis
    assert "different window" not in same_basis, same_basis
    # one differing endpoint is enough for the phrase
    with tempfile.TemporaryDirectory() as td:
        tmp = _ev_root(td, _headroom_json())
        same["window"]["end"] = "2024-01-04 23:45:00"
        (tmp / "data" / "behavior_rebuild.json").write_text(json.dumps(same))
        r = _run(tmp)
        assert r.returncode == 0, r.stderr[-2000:]
        assert "2024-01-03, a different window, billed at" in json.loads(
            (tmp / "data" / "package_results.json").read_text())["basis"]
    # the committed artifact carries the committed behavior artifact's dates
    committed = json.loads((ANALYSIS.parent / "data" / "package_results.json").read_text())
    behavior = json.loads((ANALYSIS.parent / "data" / "behavior_rebuild.json").read_text())
    billed = behavior["baseline"]["actual_billed_window"]
    # "a different window" is expected exactly when the two committed date pairs
    # differ: equal service dates must not carry the phrase, and one differing
    # endpoint is enough for it
    modeled_pair = (behavior["window"]["start"][:10], behavior["window"]["end"][:10])
    billed_pair = (billed["start"], billed["end"])
    for pair in (modeled_pair, billed_pair):
        for day in pair:
            assert len(day) == 10 and day[4] == day[7] == "-" and \
                day.replace("-", "").isdigit(), day
    windows_differ = modeled_pair != billed_pair
    for needle in (
            f"modeled for {modeled_pair[0]} through {modeled_pair[1]} at 6/1/2026 rates",
            f"for {billed_pair[0]} through {billed_pair[1]}"
            + (", a different window, billed at" if windows_differ else ", billed at")):
        assert needle in committed["basis"], (needle, committed["basis"])
    assert ("different window" in committed["basis"]) == windows_differ, (
        modeled_pair, billed_pair, committed["basis"])
    assert "vintage tariffs" not in committed["basis"], committed["basis"]
    for field, drop in (("window.start", lambda d: d["window"].pop("start")),
                        ("window", lambda d: d.pop("window")),
                        ("actual_billed_window.end",
                         lambda d: d["baseline"]["actual_billed_window"].pop("end"))):
        with tempfile.TemporaryDirectory() as td:
            tmp = _ev_root(td, _headroom_json())
            doc = json.loads(_behavior_json(**BASE_BEHAVIOR))
            drop(doc)
            (tmp / "data" / "behavior_rebuild.json").write_text(json.dumps(doc))
            r = _run(tmp)
            assert r.returncode != 0, f"ran without {field}"
            assert "service-date range" in r.stderr, (field, r.stderr[-800:])
            assert not (tmp / "data" / "package_results.json").exists(), field
    with tempfile.TemporaryDirectory() as td:
        tmp = _ev_root(td, _headroom_json())
        doc = json.loads(_behavior_json(**BASE_BEHAVIOR))
        del doc["baseline"]["actual_billed"]
        (tmp / "data" / "behavior_rebuild.json").write_text(json.dumps(doc))
        r = _run(tmp)
        assert r.returncode != 0, "ran without baseline.actual_billed"
        assert "baseline.actual_billed" in r.stderr, r.stderr[-800:]
        assert not (tmp / "data" / "package_results.json").exists()
    return ("basis quotes the behavior artifact's own audited actual ($2,750 "
            "over 364 days in the fixture) and both service-date ranges, and "
            "the run fails closed without them")


def case_missing_or_malformed_headroom_artifact_fails_closed():
    """No service_headroom.json, one with a field missing, and one with an
    unknown verdict word each stop the run and leave NO package artifact."""
    shapes = {
        "missing file": (None, "no service_headroom.json artifact"),
        "missing shortfall_a": (_headroom_json(drop="shortfall_a"), "shortfall_a"),
        "missing sum_rule": (_headroom_json(drop="sum_rule"), "sum_rule"),
        "no battery_inverter block": (json.dumps({}), "battery_inverter"),
        "unknown verdict word": (_headroom_json(ampacity_leg="maybe"),
                                 "unrecognised verdict"),
    }
    for label, (text, needle) in shapes.items():
        with tempfile.TemporaryDirectory() as td:
            tmp = _ev_root(td, text)
            r = _run(tmp)
            assert r.returncode != 0, f"{label}: exited 0"
            assert needle in r.stderr, f"{label}: {r.stderr[-800:]}"
            assert not (tmp / "data" / "package_results.json").exists(), label
    return (f"{len(shapes)} missing/malformed headroom shapes each fail closed "
            "and publish no package artifact")


def case_each_payback_names_its_load_basis_and_the_comparison_is_same_basis():
    """Issue #321 finding 1(c). Fixture saves: published 2328 and evening-only
    1720 on the baseline load, published 2238 after the free fix; cost 14,500.
    By hand: 14500/2328 = 6.23 -> 6.2; 14500/1720 = 8.43 -> 8.4;
    14500/2238 = 6.48 -> 6.5. The evening-only figure shares a load with the
    6.2, not with the 6.5, and no after-free-fix evening figure exists."""
    with tempfile.TemporaryDirectory() as td:
        tmp = _ev_root(td, _headroom_json())
        r = _run(tmp)
        assert r.returncode == 0, r.stderr[-2000:]
        mid = json.loads((tmp / "data" / "package_results.json").read_text()
                         )["packages"]["MID"]
    assert (mid["battery_alone_payback_yr"], mid["battery_alone_payback_post_fix_yr"],
            mid["battery_alone_payback_evening_only_yr"]) == (6.2, 6.5, 8.4), mid
    assert mid["payback_load_basis"] == {
        "battery_alone_payback_yr": "baseline_load_before_free_fix",
        "battery_alone_payback_post_fix_yr": "load_after_free_fix",
        "battery_alone_payback_evening_only_yr": "baseline_load_before_free_fix",
    }, mid
    cmp_ = mid["dispatch_policy_comparison"]
    assert cmp_["load_basis"] == "baseline_load_before_free_fix", cmp_
    assert cmp_["published_policy"] == _published_policy(), cmp_
    assert (cmp_["published_policy_save_yr"], cmp_["evening_only_save_yr"]) == (
        2328, 1720), cmp_
    assert (cmp_["published_policy_payback_yr"], cmp_["evening_only_payback_yr"]
            ) == (6.2, 8.4), cmp_
    assert cmp_["evening_only_payback_after_free_fix_yr"] is None, cmp_
    assert cmp_["evening_only_payback_after_free_fix_status"] == "not_determined", cmp_
    assert "battery_dispatch_policies.py" in cmp_[
        "evening_only_payback_after_free_fix_reason"], cmp_
    return ("each MID payback names its load basis; the policy comparison "
            "pairs 6.2 yr with 8.4 yr on the baseline load, and the "
            "after-free-fix evening-only payback is not_determined")


def _is_stub(node):
    return isinstance(node, dict) and node.get("not_applicable") is True


def case_artifact_strings_carry_no_process_narrative():
    """Every key and string in data/package_results.json states a current fact. None refers
    to an issue, a pull request, a review, an acceptance criterion, an earlier
    version of the work, or a named LLM tool."""
    import csv as _csv
    import json as _json
    import re as _re
    from pathlib import Path as _Path
    here = _Path(__file__).resolve().parent
    path = next((p / "data" / "package_results.json" for p in (here, *here.parents)
                 if (p / "data" / "package_results.json").exists()), None)
    assert path is not None, "data/package_results.json not found above this test file"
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


CASES = [case_artifact_strings_carry_no_process_narrative,
    case_no_current_run_copy_falls_back_to_committed_with_a_notice,
    case_disagreeing_current_run_copy_wins_and_is_announced_loudly,
    case_malformed_current_run_copy_fails_closed,
    case_mixed_source_cohort_fails_closed,
    case_neither_copy_exists_fails_closed_with_a_clear_message,
    case_no_ev_household_low_package_is_scenario_c,
    case_ev_household_low_package_is_still_scenario_a,
    case_low_savings_is_always_the_named_scenarios_rounded_saving,
    case_malformed_scenario_a_still_fails_loudly,
    case_free_fix_scenario_mismatch_between_the_artifacts_fails_closed,
    case_upstream_artifact_from_the_other_household_is_refused,
    case_no_ev_mid_package_includes_the_scenario_c_free_fix,
    case_ev_mid_package_still_includes_the_scenario_a_free_fix,
    case_site_constraints_are_read_from_the_headroom_artifact,
    case_passing_panel_without_a_quote_is_not_a_determined_payback,
    case_failing_panel_is_reported_as_fail_not_as_unresolved,
    case_unresolved_panel_test_is_reported_as_not_determined,
    case_basis_quotes_the_behavior_artifacts_own_audited_actual,
    case_missing_or_malformed_headroom_artifact_fails_closed,
    case_each_payback_names_its_load_basis_and_the_comparison_is_same_basis,
]


def main():
    ran = skipped = failures = 0
    for case in CASES:
        try:
            msg = case()
            print(f"PASS  {msg}")
            ran += 1
        except SkipCase as e:
            print(f"SKIP  {case.__name__} ({e})")
            skipped += 1
        except suite_runner.CASE_FAILURES as e:  # noqa: BLE001
            suite_runner.report_case_failure(case, e)
            failures += 1
    tail = f", {skipped} skipped" if skipped else ""
    print(f"\n{ran}/{len(CASES)} passed{tail}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
