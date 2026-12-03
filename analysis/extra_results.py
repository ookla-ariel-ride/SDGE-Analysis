#!/usr/bin/env python3
"""Keeps data/extra_results.json's `escalation` block from being an orphaned,
hand-typed figure with no committed generator (issue #34).

`data/extra_results.json` predates this repo's generator/OWNS convention --
most of its content is one-time, "in-session" computation (TECHNICAL.md 3.11
documents this for `phantom`; `ev_fleet` says so directly in its own `source`
field) with no other reproducible source anywhere in this repo. Six of its
seven top-level keys stay that way here: `phantom`, `price_map`, `nbt`,
`cleaning`, `trueup`, `ev_fleet` are copied through byte-for-byte from
whatever is already committed, since inventing a computation for them would
mean guessing at a methodology this repo has no record of (CLAUDE.md section
0). `price_map` in particular is independently, separately fail-closed
cross-checked against `rates.py` by `quiet_night_floor.py` -- that check
stays live and unaffected by this script.

`escalation` needed real investigation, not a quick patch. Issue #34's own
framing ("contradicts the live engine") assumed extra_results.json's ladder
and battery_dispatch_policies.json's own escalation_published_pw3_post_behavior
ladder were the SAME computation that had drifted apart. They are not:
running battery_dispatch_policies.escalation() (reimplemented below, see
_escalation_ladder) against each script's own base-saving figure reproduces
BOTH numbers exactly --
  escalation(1743) == extra_results.json's committed 7.8/7.3/6.8/6.2 yr
  escalation(2380) == battery_dispatch_policies.json's committed 5.8/5.6/5.3/4.9 yr
(the second seed is whatever post_behavior.mid.battery_marginal currently is --
_published_post_behavior_marginal() reads it rather than repeating it, so this
sentence cannot go stale the way it did when the published dispatch changed)
TECHNICAL.md section 3.11 already documents this precisely: extra_results.json's
ladder is a "RETIRED variant" seeded from the superseded $1,743/yr evening-only
base saving (section 3.8), while "the published ladder (report section 13)" is
battery_dispatch_policies.json's, rebased on the current post-behavior
marginal (read from that artifact, not restated here). These are two different dispatch scenarios' escalation curves, not
one figure that drifted -- overwriting the retired figure with the published
one would erase a real historical comparison point and make the two files
redundant, which is a worse outcome than the orphaned-generator problem this
issue actually names.

$1,743 is ITSELF now stale as a live quantity. TECHNICAL.md section 3.8 traces
it precisely: it is an earlier value of behavior_rebuild.py's own "evening-only
dispatch variant, retired as the published basis" -- a 13.5 kWh/11.5 kW/90%-RTE
battery re-simulated on TOP OF the EV-behavior shift (scenario a), currently
$1,753/yr "after behavior" ($135/yr of double-counting avoided from the raw
$1,887/yr marginal). It is NOT battery_dispatch_policies.json's own
pw3.evening.save ($1,720) -- that is a DIFFERENT scenario (evening-only
WITHOUT the EV-behavior shift applied first) that only coincidentally sits
close in value; conflating the two once already produced a wrong provenance
claim here (adversarial review, issue #34, round 3). Recomputing escalation() from
today's $1,753 would silently change the committed numbers AND contradict
TECHNICAL.md's own still-published 7.8/7.3/6.8/6.2 figures, trading one
undocumented disagreement for another. So $1,743 is frozen here as a DATED
historical constant (RETIRED_EVENING_BASE_SAVE_USD below) -- the same "hardcode a
superseded figure with an explicit provenance comment" pattern
nem3_grandfathering.py's own `old_bracket` already uses for the SAME reason.
This generator changes NOTHING about the published numbers; it converts them
from orphaned/hand-typed to reproducible from a documented, dated constant,
and adds a `basis` field directly in the JSON (not just in TECHNICAL.md) so a
reader of the raw file alone sees why it disagrees with
battery_dispatch_policies.json instead of assuming a bug.

PROVENANCE BLOCK (issue #321, finding 11). Copying six keys through means a
regeneration proves nothing about them: the byte-identical gate passes because
the script reads its own previous output. The file now says so itself. The
`provenance` key classifies EVERY top-level key as `archived_record` (copied
through, never recomputed here) or `calculated` (rebuilt each run), and carries
two calculated comparisons that show what the archived values are measured
against today:
  * `ev_fleet_detector_comparison` -- the detector session count and wall kWh
    the archived fleet cross-check was recorded against, beside the current
    data/behavior_rebuild.json detection figures, with the difference.
  * `trueup_arithmetic_check` -- whether the three archived ledger amounts
    satisfy charges - credits = net. That is arithmetic on three stored
    numbers; no committed bill artifact carries the ledger lines, so it is not
    a reconciliation against a bill.
The archived values themselves stay byte-for-byte as committed.

WHICH COPY OF A SIBLING ARTIFACT IS READ (issue #321, second review). Two
figures come from sibling artifacts: the current detector figures
(behavior_rebuild.json) and the published marginal
(battery_dispatch_policies.json). Their generators write into the WORKING
DIRECTORY (the private/verify sandbox); data/ holds only the last promoted
run. This script used to open data/ unconditionally, so a same-run chain could
label an older committed result "current". _resolve_artifact() now applies
package_results.py's own precedence, unchanged: this run's working-directory
copy when one is there, the committed data/ copy otherwise, and a
disagreement between the two announced loudly with this run's copy winning.
provenance.upstream_artifacts records, per artifact, which copy was read, its
sha256, and whether it matches the committed copy. A working-directory copy
byte-identical to the committed one is reported as the committed file, so the
artifact does not depend on which directory the script ran in.

A HOUSEHOLD WITH NO EV, OR NO DETECTED ENERGY. behavior_rebuild.json publishes
its detection block as an explicit not_applicable stub when household.has_ev is
false. That is a valid artifact: the detector comparison then reads
status "not_applicable", and nothing else in this file is affected. When a
detector figure used as a divisor is zero, the comparison reads
status "unavailable" with the reason, and no ratio is computed.

Run from the repo root:  ./.venv/bin/python analysis/extra_results.py
Writes data/extra_results.json atomically: a partial or failed run changes
nothing.
"""
import hashlib
import json
import os
import pathlib


def _repo_root():
    """Walk up for the repo root, so the script runs from any working
    directory (the private/verify sandbox pattern in CLAUDE.md relies on
    this) -- this script needs no private data, only committed data/*.json."""
    here = pathlib.Path(__file__).resolve()
    for parent in [here.parent] + list(here.parents):
        if (parent / "data").is_dir() and (parent / "analysis").is_dir():
            return parent
    raise SystemExit("extra_results.py: could not locate the repo root")


ROOT = _repo_root()
DATA = ROOT / "data"
OUT = DATA / "extra_results.json"

# The other six top-level keys, frozen: no other committed script or
# artifact reproduces them, so this generator copies them through unchanged
# rather than inventing a methodology this repo has no record of.
FROZEN_KEYS = ("phantom", "price_map", "nbt", "cleaning", "trueup", "ev_fleet")

# The RETIRED evening-only-dispatch base saving this ladder was seeded from
# (TECHNICAL.md section 3.11, section 3.8) -- an earlier value of
# behavior_rebuild.py's own evening-only-after-EV-behavior-shift marginal,
# now $1,753, NOT battery_dispatch_policies.json's own, different,
# pw3.evening.save scenario (see RETIRED_EVENING_BASE_SAVE_SOURCE below for
# the full distinction). No longer reproducible from the live pipeline, so
# this is a dated historical constant, not a live read, same as
# nem3_grandfathering.py's own old_bracket constant and for the same reason:
# recomputing from today's pipeline would silently change a number TECHNICAL.md
# still quotes verbatim, trading one undocumented disagreement for another.
RETIRED_EVENING_BASE_SAVE_USD = 1743
RETIRED_EVENING_BASE_SAVE_SOURCE = (
    "TECHNICAL.md section 3.8/3.11: an earlier value of behavior_rebuild.py's "
    "own evening-only-dispatch-after-EV-behavior-shift marginal (currently "
    "$1,753/yr, not $1,743 -- NOT battery_dispatch_policies.json's own, "
    "different, pw3.evening.save scenario, which has no EV-behavior shift "
    "applied first). This figure predates whatever later change moved "
    "$1,743 to $1,753 and is frozen, not re-derived, so the committed "
    "ladder below never silently moves)")


def _escalation_ladder(save1, cost=14500, fade=0.01, disc=0.05):
    """Reimplements battery_dispatch_policies.escalation() locally rather
    than importing it -- that module reads private/household.yaml at import
    time (via behavior_rebuild), which would make this script need the
    private archive for a small, self-contained, already-published formula
    it otherwise has no other dependency on (same reasoning tou_spread.py's
    own _season_blocks reimplementation uses for rates_history.py's
    version)."""
    out = {}
    for esc in (0.03, 0.05, 0.08, 0.12):
        cum = 0; pay = None; npv = -cost
        for y in range(1, 16):
            sv = save1 * ((1 + esc) ** (y - 1)) * ((1 - fade) ** (y - 1)); cum += sv
            if pay is None and cum >= cost: pay = y - 1 + (cost - (cum - sv)) / sv
            if y <= 10: npv += sv / ((1 + disc) ** y)
        out[f"{int(esc*100)}%"] = {"payback_yr": round(pay, 1), "npv10": round(npv)}
    return out


RESOLUTION_RULE = (
    "this run's working-directory copy when one exists, otherwise the "
    "committed data/ copy (the precedence analysis/package_results.py uses); "
    "a working-directory copy that differs from the committed one wins and is "
    "announced")
_RESOLVED = {}     # artifact name -> the provenance record of the copy read


def _resolve_artifact(name, generator, purpose):
    """Parse one sibling artifact from THIS run's copy when present, and record
    which copy that was. Same precedence as package_results._resolve_artifact;
    reimplemented because that module is a script that runs on import.

    A malformed copy is an error, never a licence to fall back to the other
    one. Returns (document, path read)."""
    run = pathlib.Path.cwd() / name
    committed = DATA / name
    use_run = run.exists() and not (committed.exists() and run.samefile(committed))
    path = run if use_run else committed
    if not path.exists():
        raise SystemExit(
            f"extra_results.py: {name} is missing (neither this run's {run} "
            f"nor the committed {committed} exists), so {purpose}. Run "
            f"{generator} first.")
    try:
        raw = path.read_bytes()
        doc = json.loads(raw)
    except (OSError, ValueError) as exc:
        raise SystemExit(
            f"extra_results.py: cannot parse {path} ({exc!r}). Regenerate it "
            f"with {generator}; this script will not fall back past a broken "
            "artifact.")
    matches = True
    if use_run and committed.exists():
        matches = committed.read_bytes() == raw
    elif use_run:
        matches = None
    if use_run and matches is not True:
        bar = "!" * 72
        print(bar)
        print(f"NOTICE -- extra_results.py: this run's {run} "
              + ("differs from" if matches is False else "has no")
              + f" committed {committed}.")
        print(f"  Using THIS RUN's copy. data/extra_results.json will record "
              "that, and will differ from a run that reads the committed copy.")
        print(bar)
        read_from = (f"working directory: this run's {name}, which "
                     + ("differs from the committed data/ copy"
                        if matches is False else
                        "has no committed data/ copy to compare with"))
    else:
        read_from = f"data/{name}"
    _RESOLVED[name] = {
        "read_from": read_from,
        "sha256": hashlib.sha256(raw).hexdigest(),
        "matches_committed_copy": matches,
        "written_by": generator,
    }
    return doc, path


def _published_post_behavior_marginal():
    """battery_dispatch_policies.json's own post_behavior.mid.battery_marginal.

    Read from the artifact rather than imported from the module: this script is
    CI_RUNNABLE against committed data alone, and importing the generator would
    pull in behavior_rebuild and the raw interval export with it. Fails closed
    and by name -- a basis sentence that silently fell back to a default would be
    the same defect in a new costume.
    """
    doc, path = _resolve_artifact(
        "battery_dispatch_policies.json", "battery_dispatch_policies.py",
        "the published ladder's own post-behavior marginal cannot be read and "
        "the escalation basis sentence cannot be written truthfully")
    try:
        return int(doc["post_behavior"]["mid"]["battery_marginal"])
    except (KeyError, TypeError, ValueError) as exc:
        raise SystemExit(
            f"extra_results.py: {path} has no usable "
            f"post_behavior.mid.battery_marginal ({exc!r}); regenerate it with "
            "battery_dispatch_policies.py before this script.")


PROVENANCE_KEY = "provenance"
ARCHIVED_STATEMENT = (
    "archived source record: analysis/extra_results.py copies this value "
    "through unchanged from the committed data/extra_results.json and does not "
    "recompute it. No committed script reproduces it, so a byte-identical "
    "regeneration is not evidence that it is still current.")


def _current_detector():
    """behavior_rebuild.json's own detection figures, from the copy
    _resolve_artifact() selects. Read from the artifact (this script stays
    runnable on committed data alone) and fail closed by name, like
    _published_post_behavior_marginal().

    Returns None when the artifact publishes its detection block as the
    explicit not_applicable stub of a household with no EV. Only that marker
    means "no detector"; a block that merely lacks a field is malformed and
    still aborts."""
    doc, path = _resolve_artifact(
        "behavior_rebuild.json", "behavior_rebuild.py",
        "the archived fleet cross-check cannot be compared with the current "
        "session detector")
    try:
        det = doc["detection"]
        if isinstance(det, dict) and det.get("not_applicable") is True:
            return None
        return {"sessions": int(det["sessions"]), "wall_kwh": float(det["ev_kwh_total"])}
    except (KeyError, TypeError, ValueError) as exc:
        raise SystemExit(
            f"extra_results.py: {path} has no usable detection.sessions / "
            f"detection.ev_kwh_total ({exc!r}); regenerate it with "
            "behavior_rebuild.py before this script.")


def _stored_detector(ev_fleet):
    """The detector figures the ARCHIVED cross-check was recorded against,
    read out of the archived record itself -- never typed here."""
    try:
        cross = ev_fleet["crosscheck"]
        return {"sessions": int(cross["sessions_app_vs_detector"][1]),
                "wall_kwh": float(cross["detector_wall_kwh"])}
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise SystemExit(
            "extra_results.py: the archived ev_fleet.crosscheck no longer holds "
            "sessions_app_vs_detector[1] / detector_wall_kwh "
            f"({exc!r}), so the detector comparison cannot be stated.")


def wall_to_battery_gap(crosscheck, stored, current):
    """The archived `implied_charging_loss`, restated against both detector
    figures: (wall kWh - app battery-side home kWh) / wall kWh. The formula is
    inferred, not recorded, so the result says whether it reproduces the
    archived value from the stored figures; the current-detector value means
    something only when it does."""
    try:
        battery = float(crosscheck["tesla_home_battery_kwh"])
        archived = float(crosscheck["implied_charging_loss"])
    except (KeyError, TypeError, ValueError) as exc:
        raise SystemExit(
            "extra_results.py: the archived ev_fleet.crosscheck no longer holds "
            f"tesla_home_battery_kwh / implied_charging_loss ({exc!r}).")
    zero = [name for name, det in (("stored", stored), ("current", current))
            if det["wall_kwh"] == 0]
    if zero:
        return {
            "status": "unavailable",
            "reason": ("the " + " and the ".join(zero) + " detector wall kWh "
                       "is 0, and the formula divides by it; no ratio is "
                       "computed"),
            "formula": "(detector wall kWh - tesla_home_battery_kwh) / detector wall kWh",
            "archived_implied_charging_loss": archived,
        }
    from_stored = round((stored["wall_kwh"] - battery) / stored["wall_kwh"], 3)
    from_current = round((current["wall_kwh"] - battery) / current["wall_kwh"], 3)
    return {
        "status": "available",
        "formula": "(detector wall kWh - tesla_home_battery_kwh) / detector wall kWh",
        "archived_implied_charging_loss": archived,
        "from_stored_detector": from_stored,
        "from_current_detector": from_current,
        "formula_reproduces_archived_value": from_stored == archived,
    }


def detector_comparison(stored, current, crosscheck):
    """stored vs current detector figures and their difference (current minus
    stored). A CALCULATED field: it changes when behavior_rebuild.json does,
    while the archived record it describes does not."""
    stored_source = ("data/extra_results.json ev_fleet.crosscheck."
                     "sessions_app_vs_detector[1] and detector_wall_kwh")
    if current is None:
        # A household with no EV: there is no current detector to compare with.
        return {
            "kind": "calculated",
            "status": "not_applicable",
            "reason": ("behavior_rebuild.json publishes its detection block "
                       "as not_applicable (household.has_ev is false), so "
                       "there are no current detector figures"),
            "stored": stored,
            "stored_source": stored_source,
        }
    d_sessions = current["sessions"] - stored["sessions"]
    d_kwh = round(current["wall_kwh"] - stored["wall_kwh"], 1)
    gap = wall_to_battery_gap(crosscheck, stored, current)
    out = {
        "kind": "calculated",
        "status": gap["status"],
    }
    if gap["status"] != "available":
        out["reason"] = gap["reason"]
    out.update({
        "stored": stored,
        "stored_source": stored_source,
        "current": current,
        "current_source": ("behavior_rebuild.json detection.sessions and "
                           "detection.ev_kwh_total; the copy read is recorded "
                           "in provenance.upstream_artifacts"),
        "difference_current_minus_stored": {"sessions": d_sessions, "wall_kwh": d_kwh},
        "archived_record_matches_current_detector": d_sessions == 0 and d_kwh == 0,
        "wall_to_battery_gap": gap,
        "note": ("every ratio in ev_fleet.crosscheck (the charging loss, the "
                 "peak shares, the verdict) was derived from the stored "
                 "figures and stays as archived; wall_to_battery_gap restates "
                 "one of them, the charging loss, against the current figures"),
    })
    return out


def trueup_arithmetic_check(trueup):
    """Whether the three archived ledger amounts satisfy charges - credits =
    net, to the cent. Nothing more: the amounts are not re-read from a bill."""
    try:
        cents = [round(float(trueup[k]) * 100) for k in ("charges", "credits", "net")]
    except (KeyError, TypeError, ValueError) as exc:
        raise SystemExit(
            "extra_results.py: the archived trueup record no longer holds "
            f"numeric charges / credits / net ({exc!r}).")
    return {
        "kind": "calculated",
        "charges_minus_credits_usd": (cents[0] - cents[1]) / 100,
        "equals_archived_net": cents[0] - cents[1] == cents[2],
        "scope": ("arithmetic on the three archived amounts only. No committed "
                  "bill artifact carries these ledger lines, so this does not "
                  "reconcile them against a statement; trueup.ok is itself "
                  "part of the archived record."),
    }


def build_provenance(existing, escalation_key="escalation"):
    """The `provenance` block: one classification per top-level key (this
    block included), plus the two calculated comparisons."""
    stored = _stored_detector(existing["ev_fleet"])
    keys = {}
    for key in existing:
        if key in FROZEN_KEYS:
            keys[key] = {"kind": "archived_record", "statement": ARCHIVED_STATEMENT}
    keys["ev_fleet"]["recorded_against_detector"] = stored
    keys[escalation_key] = {
        "kind": "calculated",
        "statement": ("recomputed each run by analysis/extra_results.py "
                      "_escalation_ladder(); its basis sentence reads the "
                      "current marginal from battery_dispatch_policies.json "
                      "(the copy read is recorded in "
                      "provenance.upstream_artifacts)"),
        "archived_inputs": [
            f"RETIRED_EVENING_BASE_SAVE_USD = {RETIRED_EVENING_BASE_SAVE_USD}, a dated "
            "constant in the script that the live pipeline no longer reproduces"],
    }
    keys[PROVENANCE_KEY] = {
        "kind": "calculated",
        "statement": "rebuilt each run by analysis/extra_results.py build_provenance()",
    }
    comparison = detector_comparison(
        stored, _current_detector(), existing["ev_fleet"]["crosscheck"])
    return {
        "keys": keys,
        "upstream_artifacts": {
            "resolution_rule": RESOLUTION_RULE,
            "files": {name: _RESOLVED[name] for name in sorted(_RESOLVED)},
        },
        "ev_fleet_detector_comparison": comparison,
        "trueup_arithmetic_check": trueup_arithmetic_check(existing["trueup"]),
    }


def build():
    if not OUT.exists():
        raise SystemExit(f"extra_results.py: {OUT} does not exist -- this "
                         "script patches an existing committed file, it "
                         "does not create one from scratch (see the module "
                         "docstring: most of the file has no other source)")
    existing = json.loads(OUT.read_text())
    _RESOLVED.clear()
    # `provenance` is this script's own calculated block: rebuilt below, never
    # carried over from the previous output, and absent from a file written
    # before issue #321.
    existing.pop(PROVENANCE_KEY, None)
    expected = set(FROZEN_KEYS) | {"escalation"}
    actual = set(existing)
    if actual != expected:
        missing = expected - actual
        extra = actual - expected
        raise SystemExit(
            f"extra_results.py: committed {OUT}'s top-level keys no longer "
            f"match what this script expects -- missing: {sorted(missing) or 'none'}, "
            f"unexpected new keys: {sorted(extra) or 'none'}. A NEW key must be "
            f"investigated and either added to FROZEN_KEYS (if it is another "
            f"one-time measurement with no other source, like the other six) "
            f"or given its own real generator -- it cannot be silently passed "
            f"through unvalidated (Codex review, issue #34, pass 2).")

    # THE CURRENT LADDER'S SEED IS READ, NOT TYPED (issue #240). This sentence
    # exists to tell a reader that the retired ladder below and the published one
    # differ BY DESIGN, which it can only do if it names the published ladder's
    # actual basis. A literal here went stale the moment the published dispatch
    # changed, and published a retired marginal as the current one from inside a
    # committed artifact -- exactly the drift the sentence claims there is none
    # of. The generator that owns that figure is the one asked for it.
    published_marginal = _published_post_behavior_marginal()
    escalation = _escalation_ladder(RETIRED_EVENING_BASE_SAVE_USD)
    escalation["basis"] = (
        f"RETIRED variant: $14,500 installed, the superseded "
        f"${RETIRED_EVENING_BASE_SAVE_USD:,}/yr evening-only base saving "
        f"({RETIRED_EVENING_BASE_SAVE_SOURCE}), 1%/yr capacity fade, 5% "
        f"discount. The CURRENT published ladder (report section 13) is "
        f"data/battery_dispatch_policies.json -> "
        f"escalation_published_pw3_post_behavior, rebased on the post-behavior "
        f"${published_marginal:,}/yr marginal -- the two ladders disagree by "
        f"design, not by drift; see TECHNICAL.md section 3.11.")

    out = {}
    for key in existing:
        out[key] = escalation if key == "escalation" else existing[key]
    out[PROVENANCE_KEY] = build_provenance(existing)
    unclassified = set(out) - set(out[PROVENANCE_KEY]["keys"])
    if unclassified:
        raise SystemExit(
            "extra_results.py: top-level keys without a provenance "
            f"classification: {sorted(unclassified)}")
    return out


def main():
    out = build()
    tmp = OUT.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(out, indent=1) + "\n")
    os.replace(tmp, OUT)
    print("wrote data/extra_results.json")
    esc = {k: v for k, v in out["escalation"].items() if k != "basis"}
    print("escalation (retired evening-only variant, dated historical basis): " +
         ", ".join(f"{k} {v['payback_yr']}yr" for k, v in esc.items()))


if __name__ == "__main__":
    main()
