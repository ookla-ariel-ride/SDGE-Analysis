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
import json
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
    """Points er.DATA / er.OUT at a temp directory holding `archive` as
    extra_results.json plus the two sibling artifacts build() reads."""

    def __init__(self, archive, detector=(104, 2012.5), marginal=2380):
        self.archive, self.detector, self.marginal = archive, detector, marginal

    def __enter__(self):
        self._td = tempfile.TemporaryDirectory()
        tmp = pathlib.Path(self._td.name)
        _write(tmp / "extra_results.json", self.archive)
        if self.detector is not None:
            _write(tmp / "behavior_rebuild.json", {"detection": {
                "sessions": self.detector[0], "ev_kwh_total": self.detector[1]}})
        _write(tmp / "battery_dispatch_policies.json",
               {"post_behavior": {"mid": {"battery_marginal": self.marginal}}})
        self._real = (er.DATA, er.OUT)
        er.DATA, er.OUT = tmp, tmp / "extra_results.json"
        return tmp

    def __exit__(self, *exc):
        er.DATA, er.OUT = self._real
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


if __name__ == "__main__":
    sys.exit(run())
