#!/usr/bin/env python3
"""Behavioural tests for extra_results.py (issue #34).

The generator's own job is narrow: data/extra_results.json's `escalation`
block was an orphaned, hand-typed figure with no committed generator. It is
NOT the same computation as battery_dispatch_policies.json's own escalation
ladder that "drifted" -- they are two different dispatch scenarios' curves,
confirmed by reproducing both exactly from battery_dispatch_policies.py's own
escalation() formula at two different base-saving inputs (see the module's
own docstring for the full investigation). These tests check: the RETIRED
ladder reproduces from its own documented historical constant, the other six
keys survive untouched, and the file fails closed if its own assumed shape
ever changes. Issue #321 adds: every top-level key is classified as an archived
record or a calculated output, and the fleet detector comparison is recomputed
from data/behavior_rebuild.json rather than carried through.

Run from the repo root:  ./.venv/bin/python analysis/test_extra_results.py
"""
import hashlib
import json
import os
import pathlib
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import suite_runner  # noqa: E402
import extra_results as er  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
CASES = []


def case(fn):
    CASES.append(fn)
    return fn


class SkipCase(Exception):
    """Raised by a case whose preconditions this checkout cannot meet."""


def _write(path, obj):
    path.write_text(json.dumps(obj, indent=1) + "\n")


# The smallest archived shapes the provenance block reads (issue #321): the
# fleet cross-check's stored detector figures and the three ledger amounts.
_EV_FLEET = {"crosscheck": {"sessions_app_vs_detector": [120, 100],
                            "detector_wall_kwh": 2000,
                            "tesla_home_battery_kwh": 1800,
                            "implied_charging_loss": 0.1}}
_TRUEUP = {"charges": 10.10, "credits": 3.05, "net": 7.05, "ok": True}


class _SyntheticData:
    """Points er.DATA / er.OUT at a temp `data` directory holding `archive` as
    extra_results.json plus the two sibling artifacts build() reads, and makes
    an EMPTY sibling `run` directory the working directory -- so no case reads
    a stray current-run copy from wherever the suite was started. `detector`
    is (sessions, kWh), a whole detection block (dict), or None for no file.
    `run_detector` / `run_marginal` plant THIS RUN's copy in the working
    directory."""

    def __init__(self, archive, detector=(104, 2012.5), marginal=2380,
                 run_detector=None, run_marginal=None):
        self.archive, self.detector, self.marginal = archive, detector, marginal
        self.run_detector, self.run_marginal = run_detector, run_marginal

    @staticmethod
    def _detection(detector):
        if isinstance(detector, dict):
            return {"detection": detector}
        return {"detection": {"sessions": detector[0], "ev_kwh_total": detector[1]}}

    def __enter__(self):
        self._td = tempfile.TemporaryDirectory()
        root = pathlib.Path(self._td.name)
        tmp, run = root / "data", root / "run"
        tmp.mkdir()
        run.mkdir()
        _write(tmp / "extra_results.json", self.archive)
        if self.detector is not None:
            _write(tmp / "behavior_rebuild.json", self._detection(self.detector))
        _write(tmp / "battery_dispatch_policies.json",
               {"post_behavior": {"mid": {"battery_marginal": self.marginal}}})
        if self.run_detector is not None:
            _write(run / "behavior_rebuild.json", self._detection(self.run_detector))
        if self.run_marginal is not None:
            _write(run / "battery_dispatch_policies.json",
                   {"post_behavior": {"mid": {"battery_marginal": self.run_marginal}}})
        self._real = (er.DATA, er.OUT, os.getcwd())
        er.DATA, er.OUT = tmp, tmp / "extra_results.json"
        os.chdir(run)
        self.run = run
        return tmp

    def __exit__(self, *exc):
        er.DATA, er.OUT = self._real[:2]
        os.chdir(self._real[2])
        self._td.cleanup()
        return False


@case
def case_escalation_ladder_matches_a_hand_computation():
    """The core arithmetic, checked independently against a hand-derived
    single point: at 3% escalation, 1% fade, 5% discount, $14,500 install,
    save1=$1,743, payback should land just under 8 years (verified against
    the formula's own definition, not against a copy of the code)."""
    ladder = er._escalation_ladder(1743)
    assert ladder["3%"] == {"payback_yr": 7.8, "npv10": 102}, ladder["3%"]
    assert ladder["12%"] == {"payback_yr": 6.2, "npv10": 6973}, ladder["12%"]
    # a materially larger base saving must pay back materially faster
    faster = er._escalation_ladder(2238)
    assert faster["3%"]["payback_yr"] < ladder["3%"]["payback_yr"]
    return "the reimplemented escalation formula matches the documented committed figures"


@case
def case_build_reproduces_the_retired_ladder_from_the_documented_constant():
    """build() must reproduce the EXACT figures already committed (the
    retired evening-only variant), not the live/published dispatch ladder --
    that would silently change the committed numbers and contradict
    TECHNICAL.md's own still-published 7.8/7.3/6.8/6.2 figures."""
    real_out = er.OUT
    with tempfile.TemporaryDirectory() as td:
        tmp_out = pathlib.Path(td) / "extra_results.json"
        _write(tmp_out, {
            "phantom": {"a": 1}, "escalation": {"stale": True},
            "price_map": {"b": 2}, "nbt": {"c": 3}, "cleaning": {"d": 4},
            "trueup": dict(_TRUEUP), "ev_fleet": dict(_EV_FLEET),
        })
        er.OUT = tmp_out
        try:
            out = er.build()
        finally:
            er.OUT = real_out
    numeric = {k: v for k, v in out["escalation"].items() if k != "basis"}
    assert numeric == {
        "3%": {"payback_yr": 7.8, "npv10": 102},
        "5%": {"payback_yr": 7.3, "npv10": 1373},
        "8%": {"payback_yr": 6.8, "npv10": 3535},
        "12%": {"payback_yr": 6.2, "npv10": 6973},
    }, numeric
    assert "basis" in out["escalation"], "must self-document why this disagrees with the published ladder"
    return "build() reproduces the retired ladder's exact committed figures, plus a basis note"


@case
def case_the_other_six_keys_survive_unchanged():
    """A generator whose only job is patching ONE key must not touch the
    other six -- proven with distinctive sentinel values that would fail
    loudly if silently mutated, dropped, or reordered."""
    real_out = er.OUT
    with tempfile.TemporaryDirectory() as td:
        tmp_out = pathlib.Path(td) / "extra_results.json"
        frozen = {
            "phantom": {"quiet_nights": 44, "sentinel": "phantom-sentinel"},
            "escalation": {"stale": True},
            "price_map": {"sentinel": "price_map-sentinel"},
            "nbt": {"sentinel": "nbt-sentinel"},
            "cleaning": {"sentinel": "cleaning-sentinel"},
            "trueup": {**_TRUEUP, "sentinel": "trueup-sentinel"},
            "ev_fleet": {**_EV_FLEET, "sentinel": "ev_fleet-sentinel"},
        }
        _write(tmp_out, frozen)
        er.OUT = tmp_out
        try:
            out = er.build()
        finally:
            er.OUT = real_out
    for key in er.FROZEN_KEYS:
        assert out[key] == frozen[key], (key, out[key], frozen[key])
    assert list(out.keys()) == list(frozen.keys()) + [er.PROVENANCE_KEY], (
        "key order must be preserved, with the calculated provenance block "
        "appended last, so the file regenerates byte-identically")
    return "the six frozen keys survive a run byte-for-byte, in their original order"


@case
def case_missing_frozen_key_aborts():
    """If the committed file's own shape ever changes (a key renamed or
    removed), fail loudly rather than silently publishing a file missing
    content this generator has no other source for."""
    real_out = er.OUT
    with tempfile.TemporaryDirectory() as td:
        tmp_out = pathlib.Path(td) / "extra_results.json"
        _write(tmp_out, {"phantom": {}, "escalation": {}})  # missing 5 frozen keys
        er.OUT = tmp_out
        try:
            er.build()
        except SystemExit as exc:
            assert "price_map" in str(exc), f"wrong refusal: {exc}"
            return "a committed file missing an expected frozen key aborts the run"
        else:
            raise AssertionError("a file missing frozen keys was silently accepted")
        finally:
            er.OUT = real_out


@case
def case_missing_escalation_key_aborts():
    """If a future edit strips the escalation key entirely rather than
    leaving a placeholder, fail loudly rather than silently inventing one."""
    real_out = er.OUT
    with tempfile.TemporaryDirectory() as td:
        tmp_out = pathlib.Path(td) / "extra_results.json"
        _write(tmp_out, {k: {} for k in er.FROZEN_KEYS})  # no escalation key
        er.OUT = tmp_out
        try:
            er.build()
        except SystemExit as exc:
            assert "escalation" in str(exc), f"wrong refusal: {exc}"
            return "a committed file missing the escalation key entirely aborts the run"
        else:
            raise AssertionError("a file missing the escalation key was silently accepted")
        finally:
            er.OUT = real_out


@case
def case_unexpected_new_top_level_key_aborts():
    """Codex review, issue #34, pass 2: a NEW, unrecognized top-level key
    must not be silently passed through unvalidated -- that would let a
    future addition become an effectively-owned-but-never-investigated
    field, exactly the kind of unowned content this issue was opened to
    stop. A new key must be deliberately added to FROZEN_KEYS (if it is
    another one-time measurement) or given its own generator, never
    accepted by default."""
    real_out = er.OUT
    with tempfile.TemporaryDirectory() as td:
        tmp_out = pathlib.Path(td) / "extra_results.json"
        content = {k: {} for k in er.FROZEN_KEYS}
        content.update(trueup=dict(_TRUEUP), ev_fleet=dict(_EV_FLEET))
        content["escalation"] = {}
        content["brand_new_unvetted_key"] = {"surprise": True}
        _write(tmp_out, content)
        er.OUT = tmp_out
        try:
            er.build()
        except SystemExit as exc:
            assert "brand_new_unvetted_key" in str(exc), f"wrong refusal: {exc}"
            return "an unexpected new top-level key aborts the run rather than passing through silently"
        else:
            raise AssertionError("a file with an unrecognized new key was silently accepted")
        finally:
            er.OUT = real_out


def _archive(**overrides):
    base = {"phantom": {"p": 1}, "escalation": {"stale": True}, "price_map": {"m": 2},
            "nbt": {"n": 3}, "cleaning": {"c": 4}, "trueup": dict(_TRUEUP),
            "ev_fleet": json.loads(json.dumps(_EV_FLEET))}
    base.update(overrides)
    return base


@case
def case_every_top_level_key_is_classified_archived_or_calculated():
    """The six copied keys are archived records, the two rebuilt ones are
    calculated, and nothing is left unclassified -- stated as an explicit
    expected mapping, not derived from the generator's own constant."""
    with _SyntheticData(_archive()):
        out = er.build()
    kinds = {k: v["kind"] for k, v in out["provenance"]["keys"].items()}
    assert kinds == {
        "phantom": "archived_record", "price_map": "archived_record",
        "nbt": "archived_record", "cleaning": "archived_record",
        "trueup": "archived_record", "ev_fleet": "archived_record",
        "escalation": "calculated", "provenance": "calculated",
    }, kinds
    assert set(kinds) == set(out), (set(out) ^ set(kinds))
    for key, entry in out["provenance"]["keys"].items():
        if entry["kind"] == "archived_record":
            assert "does not recompute" in entry["statement"], (key, entry)
    assert out["provenance"]["keys"]["ev_fleet"]["recorded_against_detector"] == {
        "sessions": 100, "wall_kwh": 2000.0}
    return "all eight top-level keys carry a kind; six archived, two calculated"


@case
def case_archived_keys_are_byte_preserved_through_two_runs():
    """Serialized bytes of each archived key before a run equal the bytes
    after it, and a second run over the first run's output (which now holds a
    provenance block) changes nothing at all."""
    archive = _archive()
    with _SyntheticData(archive) as tmp:
        er.main()
        first = (tmp / "extra_results.json").read_text()
        er.main()
        second = (tmp / "extra_results.json").read_text()
    out = json.loads(first)
    for key in ("phantom", "price_map", "nbt", "cleaning", "trueup", "ev_fleet"):
        assert json.dumps(out[key], indent=1) == json.dumps(archive[key], indent=1), key
    assert first == second, "a second run changed the file"
    assert list(out)[-1] == "provenance" and list(out)[:-1] == list(archive), list(out)
    return "six archived keys byte-identical after a run; second run is a no-op"


@case
def case_detector_comparison_is_recomputed_from_behavior_rebuild_by_hand():
    """Archived cross-check: 100 detected sessions, 2,000 kWh. Current
    detector artifact: 104 sessions, 2,012.5 kWh. Difference 4 sessions and
    12.5 kWh, so the record does not match. Changing ONLY behavior_rebuild.json
    to 100 / 2,000.0 flips the comparison while the archived record stays put."""
    archive = _archive()
    with _SyntheticData(archive, detector=(104, 2012.5)):
        drifted = er.build()
    cmp_ = drifted["provenance"]["ev_fleet_detector_comparison"]
    assert cmp_["kind"] == "calculated", cmp_
    assert cmp_["stored"] == {"sessions": 100, "wall_kwh": 2000.0}, cmp_
    assert cmp_["current"] == {"sessions": 104, "wall_kwh": 2012.5}, cmp_
    assert cmp_["difference_current_minus_stored"] == {"sessions": 4, "wall_kwh": 12.5}, cmp_
    assert cmp_["archived_record_matches_current_detector"] is False, cmp_
    # App battery-side 1,800 kWh. Stored: (2000 - 1800) / 2000 = 0.100, the
    # archived 0.1. Current: (2012.5 - 1800) / 2012.5 = 0.10559 -> 0.106.
    gap = cmp_["wall_to_battery_gap"]
    assert gap["from_stored_detector"] == 0.1 and gap["from_current_detector"] == 0.106, gap
    assert gap["formula_reproduces_archived_value"] is True, gap
    with _SyntheticData(archive, detector=(100, 2000.0)):
        matching = er.build()
    cmp2 = matching["provenance"]["ev_fleet_detector_comparison"]
    assert cmp2["difference_current_minus_stored"] == {"sessions": 0, "wall_kwh": 0.0}, cmp2
    assert cmp2["archived_record_matches_current_detector"] is True, cmp2
    assert matching["ev_fleet"] == drifted["ev_fleet"] == archive["ev_fleet"]
    # An archived loss the formula does not reproduce must be flagged, not hidden.
    odd = _archive()
    odd["ev_fleet"]["crosscheck"]["implied_charging_loss"] = 0.25
    with _SyntheticData(odd):
        flagged = er.build()["provenance"]["ev_fleet_detector_comparison"]["wall_to_battery_gap"]
    assert flagged["formula_reproduces_archived_value"] is False, flagged
    return "stored 100/2000 vs current 104/2012.5 gives +4 sessions, +12.5 kWh; archive untouched"


@case
def case_a_stale_provenance_block_is_rebuilt_not_carried_through():
    """A previous output's provenance must never be copied forward: that
    would be the pass-through defect inside the block that reports it."""
    archive = _archive()
    archive["provenance"] = {"keys": {}, "ev_fleet_detector_comparison": {
        "current": {"sessions": 1, "wall_kwh": 1.0},
        "archived_record_matches_current_detector": True}}
    with _SyntheticData(archive, detector=(104, 2012.5)):
        out = er.build()
    cmp_ = out["provenance"]["ev_fleet_detector_comparison"]
    assert cmp_["current"] == {"sessions": 104, "wall_kwh": 2012.5}, cmp_
    assert cmp_["archived_record_matches_current_detector"] is False, cmp_
    return "a planted stale provenance block is replaced by a fresh one"


@case
def case_trueup_arithmetic_check_is_only_arithmetic():
    """10.10 - 3.05 = 7.05 to the cent (binary floats give 7.0499999...);
    against an archived net of 7.06 the check must say False."""
    good = er.trueup_arithmetic_check({"charges": 10.10, "credits": 3.05, "net": 7.05})
    assert good["charges_minus_credits_usd"] == 7.05 and good["equals_archived_net"] is True, good
    bad = er.trueup_arithmetic_check({"charges": 10.10, "credits": 3.05, "net": 7.06})
    assert bad["equals_archived_net"] is False, bad
    assert "does not reconcile" in good["scope"], good
    return "the ledger check compares three stored amounts and says that is all it does"


@case
def case_missing_detector_artifact_or_crosscheck_fields_abort():
    with _SyntheticData(_archive(), detector=None):
        try:
            er.build()
        except SystemExit as exc:
            assert "behavior_rebuild.json" in str(exc), exc
        else:
            raise AssertionError("ran without the current detector artifact")
    with _SyntheticData(_archive(ev_fleet={"crosscheck": {
            "sessions_app_vs_detector": [120, 100], "detector_wall_kwh": 2000}})):
        try:
            er.build()
        except SystemExit as exc:
            assert "tesla_home_battery_kwh" in str(exc), exc
        else:
            raise AssertionError("ran without the archived battery-side kWh")
    with _SyntheticData(_archive(ev_fleet={"crosscheck": {}})):
        try:
            er.build()
        except SystemExit as exc:
            assert "sessions_app_vs_detector" in str(exc), exc
        else:
            raise AssertionError("ran without the archived detector figures")
    return "no detector artifact, or no stored detector figures, aborts by name"


@case
def case_this_runs_copy_wins_over_a_conflicting_committed_copy():
    """Second review of issue #321: the script read only data/, so a same-run
    chain labelled the OLDER committed result "current". Fixture: committed
    detector 104 sessions / 2012.5 kWh and marginal $2,380; this run's
    working-directory copies say 110 / 2100.0 and $2,500. By hand, against the
    stored 100 / 2000: +10 sessions, +100.0 kWh, and the basis sentence names
    $2,500."""
    with _SyntheticData(_archive(), run_detector=(110, 2100.0),
                        run_marginal=2500) as tmp:
        out = er.build()
        run_dir = pathlib.Path.cwd()
        want_sha = {n: hashlib.sha256((run_dir / n).read_bytes()).hexdigest()
                    for n in ("behavior_rebuild.json",
                              "battery_dispatch_policies.json")}
        stale_sha = hashlib.sha256(
            (tmp / "behavior_rebuild.json").read_bytes()).hexdigest()
    cmp_ = out["provenance"]["ev_fleet_detector_comparison"]
    assert cmp_["current"] == {"sessions": 110, "wall_kwh": 2100.0}, cmp_
    assert cmp_["difference_current_minus_stored"] == {
        "sessions": 10, "wall_kwh": 100.0}, cmp_
    assert "$2,500/yr" in out["escalation"]["basis"], out["escalation"]["basis"]
    assert "$2,380/yr" not in out["escalation"]["basis"], out["escalation"]["basis"]
    up = out["provenance"]["upstream_artifacts"]
    assert "working-directory copy" in up["resolution_rule"], up
    for name, sha in want_sha.items():
        rec = up["files"][name]
        assert rec["read_from"].startswith("working directory"), rec
        assert "differs from the committed" in rec["read_from"], rec
        assert rec["matches_committed_copy"] is False, rec
        assert rec["sha256"] == sha, rec
    assert up["files"]["behavior_rebuild.json"]["sha256"] != stale_sha
    return ("a working-directory detector copy (110 / 2100.0) and marginal "
            "($2,500) win over conflicting committed copies, and provenance "
            "names the copy read with its sha256")


@case
def case_an_identical_run_copy_reads_as_the_committed_file():
    """The gate runs in a sandbox whose copies equal the committed ones. The
    artifact must not depend on that: same output as with no run copy at all,
    and the record names data/."""
    with _SyntheticData(_archive()) as tmp:
        plain = er.build()
        sha = hashlib.sha256((tmp / "behavior_rebuild.json").read_bytes()).hexdigest()
    with _SyntheticData(_archive(), run_detector=(104, 2012.5), run_marginal=2380):
        same = er.build()
    assert plain == same, "an identical working-directory copy changed the output"
    rec = same["provenance"]["upstream_artifacts"]["files"]["behavior_rebuild.json"]
    assert rec == {"read_from": "data/behavior_rebuild.json", "sha256": sha,
                   "matches_committed_copy": True,
                   "written_by": "behavior_rebuild.py"}, rec
    return ("a working-directory copy byte-identical to the committed one "
            "gives the same artifact as no copy, recorded as data/")


@case
def case_malformed_run_copy_fails_closed_instead_of_falling_back():
    with _SyntheticData(_archive()) as tmp:
        (pathlib.Path.cwd() / "behavior_rebuild.json").write_text("{not json")
        try:
            er.build()
        except SystemExit as exc:
            assert "cannot parse" in str(exc) and "fall back" in str(exc), exc
        else:
            raise AssertionError("fell back past a broken working-directory copy")
    return "a broken working-directory copy stops the run; the committed copy is not used"


@case
def case_no_ev_detection_stub_gives_a_not_applicable_comparison():
    """A valid no-EV behavior artifact publishes detection as a
    not_applicable stub with neither field. The run must finish, the
    comparison must say not_applicable, and nothing else may change."""
    stub = {"not_applicable": True, "reason": "household.has_ev is false"}
    with _SyntheticData(_archive(), detector=stub):
        out = er.build()
    with _SyntheticData(_archive()):
        ev = er.build()
    cmp_ = out["provenance"]["ev_fleet_detector_comparison"]
    assert cmp_["status"] == "not_applicable", cmp_
    assert cmp_["kind"] == "calculated" and "has_ev" in cmp_["reason"], cmp_
    assert cmp_["stored"] == {"sessions": 100, "wall_kwh": 2000.0}, cmp_
    for absent in ("current", "difference_current_minus_stored",
                   "wall_to_battery_gap", "archived_record_matches_current_detector"):
        assert absent not in cmp_, (absent, cmp_)
    for key in er.FROZEN_KEYS + ("escalation",):
        assert out[key] == ev[key], key
    assert out["provenance"]["trueup_arithmetic_check"] == \
        ev["provenance"]["trueup_arithmetic_check"]
    # a block that merely LACKS a field is malformed, not a no-EV household
    with _SyntheticData(_archive(), detector={"sessions": 5}):
        try:
            er.build()
        except SystemExit as exc:
            assert "ev_kwh_total" in str(exc), exc
        else:
            raise AssertionError("accepted a detection block with a field missing")
    return ("a no-EV detection stub gives status not_applicable and leaves "
            "every other key as it was; a block missing a field still aborts")


@case
def case_zero_detected_energy_gives_an_unavailable_comparison_without_dividing():
    """An EV household with zero detected sessions has wall kWh 0, and the
    charging-loss formula divides by it (ZeroDivisionError before this fix).
    Fixture: current 0 / 0.0 against stored 100 / 2000. By hand: -100
    sessions, -2000.0 kWh, and no ratio."""
    with _SyntheticData(_archive(), detector=(0, 0.0)):
        cmp_ = er.build()["provenance"]["ev_fleet_detector_comparison"]
    assert cmp_["status"] == "unavailable", cmp_
    assert "current detector wall kWh is 0" in cmp_["reason"], cmp_
    assert cmp_["current"] == {"sessions": 0, "wall_kwh": 0.0}, cmp_
    assert cmp_["difference_current_minus_stored"] == {
        "sessions": -100, "wall_kwh": -2000.0}, cmp_
    gap = cmp_["wall_to_battery_gap"]
    assert gap["status"] == "unavailable", gap
    assert "from_current_detector" not in gap and "from_stored_detector" not in gap, gap
    # the stored figure can be the zero one too
    zero_stored = _archive()
    zero_stored["ev_fleet"]["crosscheck"]["detector_wall_kwh"] = 0
    with _SyntheticData(zero_stored):
        cmp2 = er.build()["provenance"]["ev_fleet_detector_comparison"]
    assert cmp2["status"] == "unavailable", cmp2
    assert "stored detector wall kWh is 0" in cmp2["reason"], cmp2
    # the ordinary case says so
    with _SyntheticData(_archive()):
        ok = er.build()["provenance"]["ev_fleet_detector_comparison"]
    assert ok["status"] == "available" and "reason" not in ok, ok
    assert ok["wall_to_battery_gap"]["status"] == "available", ok
    return ("zero detected energy (current or stored) gives status unavailable "
            "with the reason and no ratio; differences are still stated")


@case
def case_real_archive_records_the_detector_drift():
    """On the committed files the comparison must equal an independent read
    of both artifacts."""
    br_path = ROOT / "data" / "behavior_rebuild.json"
    if not er.OUT.exists() or not br_path.exists():
        raise SkipCase("needs the committed extra_results.json and behavior_rebuild.json")
    out = json.loads(er.OUT.read_text())
    det = json.loads(br_path.read_text())["detection"]
    cross = out["ev_fleet"]["crosscheck"]
    cmp_ = out["provenance"]["ev_fleet_detector_comparison"]
    assert cmp_["stored"]["sessions"] == cross["sessions_app_vs_detector"][1]
    assert cmp_["stored"]["wall_kwh"] == cross["detector_wall_kwh"]
    assert cmp_["current"] == {"sessions": det["sessions"], "wall_kwh": det["ev_kwh_total"]}
    diff = cmp_["difference_current_minus_stored"]
    assert diff["sessions"] == det["sessions"] - cross["sessions_app_vs_detector"][1], diff
    assert abs(diff["wall_kwh"] - (det["ev_kwh_total"] - cross["detector_wall_kwh"])) < 0.051, diff
    return (f"stored {cmp_['stored']['sessions']} sessions / {cmp_['stored']['wall_kwh']:g} kWh, "
            f"current {det['sessions']} / {det['ev_kwh_total']:g}")


@case
def case_real_archive_regenerates_byte_identically():
    """No private data needed -- the only real input (data/extra_results.json)
    is a committed, public artifact."""
    if not er.OUT.exists():
        raise SkipCase(f"needs {er.OUT}, which this checkout does not have")
    before = er.OUT.read_text()
    er.main()
    after = er.OUT.read_text()
    assert before == after, "data/extra_results.json regeneration is not byte-identical"
    return "data/extra_results.json regenerates byte-identically"


@case
def case_real_archive_escalation_still_disagrees_with_battery_dispatch_policies_by_design():
    """The two ladders must NOT be forced to agree -- they are different
    scenarios. This is the opposite assertion of a naive "fix the
    contradiction" test, and is exactly the point of the investigation this
    generator's own docstring documents."""
    dispatch_path = ROOT / "data" / "battery_dispatch_policies.json"
    if not er.OUT.exists() or not dispatch_path.exists():
        raise SkipCase(f"needs {er.OUT} and {dispatch_path}, which this "
                       "checkout does not have")
    published = json.loads(er.OUT.read_text())["escalation"]
    ladder = json.loads(dispatch_path.read_text())["escalation_published_pw3_post_behavior"]
    assert published["3%"]["payback_yr"] != ladder["3%"]["payback"], (
        "the retired variant and the published ladder are different scenarios "
        "and should not coincidentally show the same payback")
    assert "basis" in published, "the disagreement must be self-documented in the JSON itself"
    return "the retired variant still (correctly) disagrees with the published ladder, and says why"


def run():
    passed = failed = skipped = 0
    for fn in CASES:
        try:
            msg = fn()
            print(f"PASS  {fn.__name__}: {msg}")
            passed += 1
        except SkipCase as e:
            print(f"SKIP  {fn.__name__}: {e}")
            skipped += 1
        except suite_runner.CASE_FAILURES as e:  # noqa: BLE001
            suite_runner.report_case_failure(fn, e)
            failed += 1
    print(f"\n{passed}/{len(CASES)} passed, {skipped} skipped, {failed} failed")
    return 1 if failed else 0


@case
def case_artifact_strings_carry_no_process_narrative():
    """Every key and string in data/extra_results.json states a current fact. None refers
    to an issue, a pull request, a review, an acceptance criterion, an earlier
    version of the work, or a named LLM tool."""
    import csv as _csv
    import json as _json
    import re as _re
    from pathlib import Path as _Path
    here = _Path(__file__).resolve().parent
    path = next((p / "data" / "extra_results.json" for p in (here, *here.parents)
                 if (p / "data" / "extra_results.json").exists()), None)
    assert path is not None, "data/extra_results.json not found above this test file"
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


if __name__ == "__main__":
    sys.exit(run())
