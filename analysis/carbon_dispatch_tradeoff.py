#!/usr/bin/env python3
"""Carbon-vs-cost battery dispatch tradeoff (issue #8, second half).

Issue #8's first half replaced 28 sampled CAISO days with a measured year
(carbon_fullyear.py -> data/caiso_hourly_intensity.csv, 364/365 real days plus
one month-hour-mean interpolated day, data/carbon_fullyear_results.json). This
script asks the second half's question: does dispatching the household battery
to minimize the BILL fight dispatching it to minimize grid CO2, and by how much?

Three dispatch runs, all at 13.5 kWh usable (Powerwall 3), 11.5 kW continuous
discharge / 5 kW continuous charge (Tesla's own datasheet -- issue #40, see
research/battery-research-notes.md), ETA = sqrt(0.90) round-trip split per
direction -- the exact constants battery_dispatch_policies.py already uses,
imported from there rather than re-declared:

  Run A -- cost-minimizing. battery_dispatch_policies.run_batt(d, imp0, gen0,
    13.5, bp.PUBLISHED_POLICY) is called DIRECTLY, unmodified: this is the
    existing, already-tested, price-aware policy (discharge whenever the TOU
    period is not super-off-peak and house load is under the 2.5 kW EV-
    spillover gate; grid-charge only during super-off-peak; charge from solar
    surplus only where the export that surplus forgoes is worth less than the
    import the stored kWh can serve -- issue #240's priced charge rule).

  Run B -- carbon-minimizing (new). Same control structure as run_batt's
    published branch, but EVERY price-based decision is replaced by an
    intensity-based one: discharge when the measured per-interval grid
    intensity is ABOVE a threshold ("dirty"), grid-charge only when it is
    BELOW that threshold ("clean"). The EV-spillover exclusion (>=2.5 kW never
    battery-served outside the discharge window) is kept, gating discharge the
    same way run_batt gates its non-sop discharge clause.

    One deliberate simplification vs. run_batt, stated here rather than left
    implicit: run_batt's published disch_win is actually the OR of two clauses
    -- an unconditional 16-21h on-peak window (no kW gate at all) and a
    non-sop-with-low-kW clause. That on-peak carve-out has no analogue in a
    pure two-way "dirty vs. clean" intensity split (there is no third,
    always-serve intensity tier), so Run B's discharge condition is the plain
    binary one the issue asks for: dirty AND kW < 2.5. This is the one place
    Run B is not a mechanical find-and-replace of Run A; it is called out
    explicitly rather than silently narrowed.

    RUN B DOES NOT CARRY ISSUE #240's PRICED CHARGE GATE, and that is the
    policy, not an oversight. Run B answers "what would a battery do if it
    minimized CO2 and nothing else"; a rule that declines a charge because the
    kWh is worth more as an EXPORT IN DOLLARS would make it a hybrid and
    destroy the very comparison this script exists to draw. Run B's charge
    decision is already priced -- in carbon, the currency it optimizes: it
    stores only clean-hour surplus, and the "unless the hour is itself dirty"
    gate below is the carbon-side analogue of the priced gate. Run C, which
    has a price axis by construction, DOES carry it.

  Run C -- the union/efficient policy (new). Discharges whenever EITHER Run
    A's actual condition (its full disch_win: on-peak-unconditional OR
    non-sop-with-low-kW) OR Run B's condition (dirty AND low-kW) holds; and it
    CHARGES only where both axes agree -- grid-charge when BOTH cheap and clean
    hold (sop AND intensity <= threshold), solar-surplus charge when the hour is
    clean AND the priced charge gate Run A now applies (issue #240) admits the
    kWh. Both charge rules are intersections, for the same reason: a policy
    claiming to serve both objectives cannot take a charge that one of them
    refuses. This isolates the genuinely conflicting hours (cheap-but-dirty,
    clean-but-expensive) from the win-win hours served either way.

THRESHOLD DERIVATION (not an invented kg/MWh cutoff): Run B's CHARGE window
must be sized to the SAME fraction of the year as Run A's non-sop discharge
window, so the comparison isolates WHICH hours get served rather than how MANY
hours get served. The non-sop fraction is measured directly from this
household's own TOU assignment (rates.period_at via behavior_rebuild.load()),
not hardcoded: charge threshold = the intensity value at the sop-fraction
quantile of the year's per-interval intensity array. Ties at 0.1 kg/MWh
resolution mean the achieved split is close to, not exactly, the target; both
are reported. DISCHARGE uses a separate, higher threshold (charge threshold /
ETA**2, the round-trip-efficiency margin) so no allowed charge/discharge
combination can be net carbon-negative -- see carbon_threshold()'s docstring
for the arithmetic an adversarial review's finding required.

INTENSITY SOURCE: the committed, already-verified data/caiso_hourly_intensity.csv
(364/365 real CAISO days) is read directly via carbon_fullyear.build_covered_from_
committed_csv() (imported, not re-implemented) -- the raw CAISO day-cache under
private/1-raw-data/caiso_raw/ is NOT touched by this script. The one uncovered
day (2026-03-08, the spring-forward DST day whose 02:00 hour is blank in
CAISO's own files -- see carbon_fullyear.py's caveats) is filled by the month-
hour mean of the covered days in the same calendar month, mirroring the
identical construction in carbon_fullyear.py's main(). That construction is not
exposed there as a standalone function, so it is mirrored here (build_intensity_
map() below) rather than imported; the underlying reader
(build_covered_from_committed_csv) IS imported and reused so the CSV-parsing
and schema-validation logic exists in exactly one place.

AVERAGE VS. MARGINAL (issue AC7): every CO2 figure here, like carbon_fullyear.py's,
values energy at grid-AVERAGE intensity (kg CO2 / MWh delivered, all in-state
sources plus imports, per CAISO's public "Today's Outlook" history endpoints),
never a marginal emissions rate. CAISO's public history endpoints do not publish
a marginal rate or a per-hour marginal-fuel identification -- that is a different,
more complex data product this repo does not fetch. Direction, stated rather
than quantified: marginal generation is disproportionately gas overnight (when
average intensity is already gas-heavy, so the marginal-vs-average gap there may
be small) and increasingly displaces cleaner marginal resources at solar-heavy
midday (so a marginal accounting would likely show an even LARGER clean-midday-
vs-dirty-overnight gap than the average-based figures below already show) --
the same directional caveat carbon_fullyear.py's own artifact states; this
script does not contradict it. Exports (from all three policies, including the
export reduction a policy's own solar-charging causes) are valued at the SAME
average intensity at the export hour, the identical "avoided emissions"
convention carbon_fullyear.py already uses for its own export-avoided figure --
so a marginal-based export credit would likely differ in the same direction.

NET VS. GROSS CO2 (why this matters here specifically, unlike carbon_fullyear.py's
single-scenario report): the three policies consume different amounts of
exportable solar via battery charging, so their export-avoided credits differ
from each other (Run A 829.4 kg/yr vs Run C's 623.7 on the real committed year --
Run C's own battery-charging behavior displaces less would-be-exported solar).
Ranking policies on GROSS import CO2 alone silently drops that difference and
can invert which policy is actually cleaner for the atmosphere. Every
comparison/ranking figure here (co2_avoided_vs_baseline_kg, the tradeoff's
co2_penalty_of_cheap_policy_kg, run_c_analysis's co2 percentage diffs) is
therefore computed on NET CO2 (import minus that policy's own export-avoided),
never on gross import alone. Gross import and gross export-avoided are still
reported per policy as a breakdown (import_co2_kg, export_co2_avoided_kg), never
silently discarded -- an adversarial review caught the earlier gross-only
version inverting the B-vs-C ranking by hand-computing this net figure from the
published artifact.

Run from private/verify with usage.csv, behavior_rebuild.py, battery_dispatch_
policies.py, carbon_fullyear.py and rates.py beside it (repo paths resolve
automatically, same convention as the sibling generators):
  data/carbon_dispatch_tradeoff.json
"""
import json
import os
import pathlib
import tempfile

import numpy as np
import pandas as pd

import behavior_rebuild as br
import battery_dispatch_policies as bp
import carbon_fullyear as CF
import model_window as MW   # the model window, set in ONE place
import rates as R  # noqa: F401  -- imported for parity with sibling scripts; bp.billed() is the actual call site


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


ROOT = _repo_root()
DATA = ROOT / "data"
OUT_JSON = DATA / "carbon_dispatch_tradeoff.json"

ETA = bp.ETA
PWRQ = bp.PWRQ
CHARGE_KW = bp.CHARGE_KW  # Powerwall 3 continuous CHARGE rating, 5 kW (issue #40) --
                          # imported, not re-declared, so this script cannot drift
                          # onto a different figure than the canonical dispatch engine
KG = 1e-3          # kWh * kg/MWh -> kg, identical to carbon_fullyear.py
CAP = 13.5         # Powerwall 3 usable capacity, matching battery_dispatch_policies.py's "pw3"
MEANINGFUL_PCT = 0.02   # Run C is judged "distinct" if it clears this vs BOTH A and B


# --------------------------------------------------------------- intensity map
def build_intensity_map():
    """{pd.Timestamp date: np.array(24) kg/MWh} for the full 365-day analysis
    year, covered days as measured (from the committed CSV), the one uncovered
    day filled by the month-hour mean of covered days in the same calendar
    month -- identical method to carbon_fullyear.py's main(), mirrored here
    because that construction is inline in main() rather than a standalone
    function. The reader that does the CSV parsing/schema validation
    (build_covered_from_committed_csv) is imported and reused, not
    reimplemented, so that logic exists in exactly one place in the repo.

    Fails closed if the committed CSV is missing/malformed (the imported
    reader raises SystemExit itself) or has fewer than carbon_fullyear.py's
    own COVERAGE_MIN covered days.
    """
    covered = CF.build_covered_from_committed_csv()
    if len(covered) < CF.COVERAGE_MIN:
        raise SystemExit(
            f"only {len(covered)}/{MW.DAYS} covered days in the committed "
            f"{CF.HOURLY_CSV} (need >= {CF.COVERAGE_MIN}, carbon_fullyear.py's "
            "own bar); rerun carbon_fullyear.py before this script")

    days = pd.date_range(CF.YEAR_START, CF.YEAR_END, freq="D")
    cov = pd.DataFrame({
        "date": [dt_ for dt_ in covered for _ in range(24)],
        "hour": list(range(24)) * len(covered),
        "kg": np.concatenate([covered[dt_] for dt_ in covered]),
    })
    cov["month"] = cov.date.dt.month
    mh_mean = cov.groupby(["month", "hour"]).kg.mean()

    inten_map = {}
    missing = []
    for dt_ in days:
        if dt_ in covered:
            inten_map[dt_] = covered[dt_]
        else:
            inten_map[dt_] = mh_mean.loc[dt_.month].sort_index().values
            missing.append(dt_.strftime("%Y-%m-%d"))
    return inten_map, len(covered), missing


def household_intensity(d, inten_map):
    """Per-15-min-interval kg/MWh, aligned to the household's own calendar
    date and integer hour -- identical alignment to carbon_fullyear.py's
    `inten = np.array([inten_map[day_][hr] for day_, hr in zip(d.day, d.hr)])`."""
    day = d.dt.dt.normalize()
    hr = d.dt.dt.hour
    try:
        inten = np.array([inten_map[dy][h] for dy, h in zip(day, hr)], dtype=float)
    except KeyError as e:
        raise SystemExit(f"household interval date {e} has no intensity map entry "
                         "-- the intensity map does not cover the household's "
                         "analysis window") from e
    if len(inten) != len(d):
        raise SystemExit(f"intensity array length {len(inten)} does not match "
                         f"household data length {len(d)}")
    if not np.isfinite(inten).all():
        raise SystemExit("non-finite intensity value(s) aligned to household data "
                         "-- refusing to dispatch or bill against garbage input")
    return inten


# --------------------------------------------------------------- threshold
def carbon_threshold(d, inten):
    """The Run-B charge threshold, sized to match Run A's non-sop discharge-
    window FRACTION of the year exactly (not an invented kg/MWh cutoff) -- see
    the module docstring for why. Returns (info dict, charge threshold float,
    dirty-for-charge-exclusion bool array).

    Also derives the DISCHARGE threshold, a separate (higher) cutoff: charging
    c kWh at intensity I_c and later discharging it delivers only c*ETA**2
    (round-trip efficiency ~0.9, not 1), so a charge/discharge pair is net-
    carbon-negative unless I_discharge > I_charge / ETA**2. Using ONE threshold
    for both directions (an adversarial review finding) lets a near-threshold
    pair straddle that inequality -- e.g. charging at 184 kg/MWh and
    discharging at 186 with a 185 threshold and 0.9 RTE (186 < 184/0.9=204.4)
    increases net emissions even though each side individually passed its own
    "dirty"/"clean" test. The discharge threshold (charge threshold / ETA**2)
    guarantees the opposite: any charge (<=threshold) paired with any allowed
    discharge (>=discharge threshold) satisfies I_discharge >= threshold/ETA**2
    >= I_charge/ETA**2, so no allowed pair can be net-negative, regardless of
    which specific charged kWh a pooled, non-FIFO state of charge later
    delivers at which specific discharge.
    """
    counts = d.p.value_counts()
    total = len(d)
    sop_frac = float(counts.get("sop", 0)) / total
    nonsop_frac = 1.0 - sop_frac
    threshold = float(np.quantile(inten, sop_frac))
    discharge_threshold = threshold / (ETA ** 2)
    dirty = inten > threshold
    achieved_dirty_frac = float(dirty.mean())
    achieved_discharge_frac = float((inten > discharge_threshold).mean())
    info = {
        "kg_per_mwh": round(threshold, 2),
        "discharge_kg_per_mwh": round(discharge_threshold, 2),
        "target_clean_frac": round(sop_frac, 4),
        "target_dirty_frac": round(nonsop_frac, 4),
        "achieved_clean_frac": round(1.0 - achieved_dirty_frac, 4),
        "achieved_dirty_frac": round(achieved_dirty_frac, 4),
        "achieved_discharge_eligible_frac": round(achieved_discharge_frac, 4),
        "tou_interval_counts": {
            "sop": int(counts.get("sop", 0)),
            "off": int(counts.get("off", 0)),
            "on": int(counts.get("on", 0)),
            "total": int(total),
        },
        "method": ("charge threshold = intensity value at the "
                   "np.quantile(inten, sop_frac) of the year's per-interval "
                   "intensity array, where sop_frac is measured from this "
                   "household's own rates.period_at TOU assignment "
                   "(behavior_rebuild.load()), not hardcoded. discharge "
                   "threshold = charge threshold / ETA**2 (the round-trip "
                   "efficiency margin -- see this function's docstring)."),
    }
    return info, threshold, dirty


# --------------------------------------------------------------- dispatch runs
def run_batt_carbon(d, imp0, gen0, cap, inten, threshold, charge_kw=None):
    """Carbon-minimizing dispatch -- see module docstring "Run B" for the full
    reasoning, including why this run deliberately carries NO price-based
    charge gate. Mirrors battery_dispatch_policies.run_batt's published control
    structure (charge from solar surplus first unless this interval both wants
    to discharge AND has import, AND unless the hour is itself dirty; otherwise
    grid-charge in clean hours, up to full capacity; otherwise discharge in
    dirty hours under the EV-spillover gate), with the TOU-period test replaced
    by an intensity-threshold test.

    The "AND unless dirty" surplus-charging gate (Run A has no analogue, since
    price has no equivalent risk -- see below) exists because storing a dirty-
    hour kWh instead of exporting it can be net-CARBON-NEGATIVE: exporting it
    immediately credits the FULL, high dirty-hour intensity; storing it instead
    forgoes that credit and, after round-trip losses (ETA**2 ~= 0.9 delivered
    per kWh charged), only avoids an import later at whatever that later hour's
    intensity happens to be. Measured directly on the real committed year:
    14.6% of solar-surplus intervals are themselves above the charge
    threshold, so this is not a rare edge case. Gating the surplus-charge on
    `not dirty` (the charge threshold) lets that surplus export at its full
    (large) credit instead; the battery still charges to capacity during
    clean hours via the branch below, so this does not starve the battery of
    charge.

    DISCHARGE uses a SEPARATE, higher threshold (carbon_threshold()'s
    discharge_threshold = charge threshold / ETA**2), not the charge
    threshold -- see that function's docstring for the round-trip-efficiency
    reasoning an adversarial review's finding required. Charge only happens
    at intensity <= threshold; discharge only at intensity > threshold/ETA**2;
    that gap guarantees every allowed charge/discharge combination is net
    carbon-non-negative, regardless of which specific charged kWh a pooled
    (non-FIFO) state of charge later delivers at which specific discharge.

    charge_kw (issue #40) is the CHARGE-direction power cap, separate from
    PWRQ's discharge-direction cap below; defaults to None, which reuses PWRQ
    for both directions -- byte-for-byte the prior symmetric behavior.
    """
    disch_threshold = threshold / (ETA ** 2)
    imp = imp0.copy()
    exp = gen0.copy()
    soc = cap / 2
    served = 0.0
    thru = 0.0
    kw = imp0 * 4
    pwrq_chg = PWRQ if charge_kw is None else charge_kw / 4
    # The >= 2.5 kW EV-spillover exclusion runs only on a household whose
    # intake says it has an EV (issue #246), keyed off br.EV_ANALYSIS exactly
    # as battery_dispatch_policies.run_batt gates its own copy of the rule:
    # with household.has_ev false there is no spillover, and the test would
    # withhold ordinary house load from the battery. The flag, never the
    # detector: a detector that found nothing is not a household with no EV.
    ev_spillover_excluded = br.EV_ANALYSIS
    for i in range(len(d)):
        chargeable = inten[i] <= threshold
        serve_ok = (kw[i] < 2.5) if ev_spillover_excluded else True
        disch_win = (inten[i] > disch_threshold) and serve_ok
        if exp[i] > 0 and chargeable:
            c = min(exp[i], (cap - soc) / ETA, pwrq_chg)
            if c > 0:
                soc += c * ETA
                exp[i] -= c
                thru += c * ETA
            continue
        if chargeable:
            take = min(max((cap - soc) / ETA, 0), pwrq_chg)
            if take > 0:
                soc += take * ETA
                imp[i] += take
                thru += take * ETA
            continue
        if disch_win:
            dd = min(imp[i], soc * ETA, PWRQ)
            if dd > 0:
                soc -= dd / ETA
                imp[i] -= dd
                served += dd
    return imp, exp, served, thru


def run_batt_union(d, imp0, gen0, cap, inten, threshold, charge_kw=None):
    """The union/efficient policy -- see module docstring "Run C". Discharges
    whenever EITHER Run A's actual disch_win (on-peak-unconditional OR
    non-sop-with-low-kW, exactly as battery_dispatch_policies.run_batt computes
    it for its published policy) OR Run B's condition (dirty AND low-kW) holds;
    grid-charges only when BOTH cheap (sop) and clean (intensity <= threshold)
    hold.

    Same "unless the hour is itself dirty" surplus-charging gate as Run B, for
    the identical reason (see run_batt_carbon's docstring): storing a dirty-
    hour kWh instead of exporting it forgoes that hour's own large export
    credit for an uncertain future one. Unlike Run B, Run C's disch_win can
    also be true for a NON-dirty reason (cond_a, Run A's price-based window),
    so this gate is a genuinely separate condition here, not implied by
    disch_win the way it is in run_batt_carbon.

    AND, since issue #240, the PRICED charge gate too, on BOTH charge branches:
    battery_dispatch_policies.value_charge_gate() -- the published policy's own
    rule, called rather than copied -- supplies `surplus_ok` for the solar branch
    and `topup_ok` for the super-off-peak grid branch, so neither takes a charge
    the price axis refuses. Run A applies both; a Run C that applied only one
    would be charging on hours Run A refuses and could not be called the
    efficient union of the two. Run B is exempt and says why.

    cond_b (the carbon-driven discharge trigger, as opposed to cond_a's
    price-driven one) uses the SAME higher discharge threshold as Run B
    (charge threshold / ETA**2), for the identical round-trip-efficiency
    reason -- see carbon_threshold()'s and run_batt_carbon's docstrings.

    charge_kw (issue #40) is the CHARGE-direction power cap, separate from
    PWRQ's discharge-direction cap below; defaults to None, which reuses PWRQ
    for both directions -- byte-for-byte the prior symmetric behavior.
    """
    disch_threshold = threshold / (ETA ** 2)
    imp = imp0.copy()
    exp = gen0.copy()
    soc = cap / 2
    served = 0.0
    thru = 0.0
    p = d.p.values
    h = d.hour.values
    kw = imp0 * 4
    pwrq_chg = PWRQ if charge_kw is None else charge_kw / 4
    # Same intake-flag gate on the EV-spillover exclusion as run_batt_carbon
    # above and battery_dispatch_policies.run_batt (issue #246); both of this
    # policy's discharge conditions carry the rule, so both read the gate.
    ev_spillover_excluded = br.EV_ANALYSIS
    # Run A's priced charge rule, from its own implementation rather than a
    # fourth copy of it (issue #240). Run C charges only where BOTH axes agree,
    # so BOTH charge branches below read it alongside their carbon gate: the
    # surplus branch takes `surplus_ok`, the grid top-up takes `topup_ok`. An
    # earlier version read only `surplus_ok`, which left the grid branch able to
    # take a top-up the price axis refuses -- a real gap in the "both axes agree"
    # claim even though `topup_ok` is true on every super-off-peak interval of
    # this household's year, so no published figure moved when it was closed.
    _gate = bp.value_charge_gate(d, imp0, gen0)
    priced_surplus_ok, priced_topup_ok = _gate["surplus_ok"], _gate["topup_ok"]
    for i in range(len(d)):
        chargeable = inten[i] <= threshold
        serve_ok = (kw[i] < 2.5) if ev_spillover_excluded else True
        cond_a = (16 <= h[i] < 21) or (p[i] != "sop" and serve_ok)
        cond_b = (inten[i] > disch_threshold) and serve_ok
        disch_win = cond_a or cond_b
        cheap_clean = (p[i] == "sop") and chargeable and priced_topup_ok[i]
        # THE PRICE MASK SITS INSIDE THE BRANCH, NOT IN ITS CONDITION, matching
        # _run_batt_value() and run_batt_vpp() exactly. With it in the condition,
        # a surplus interval the price axis DECLINED fell through to the grid
        # top-up below and imported while it was exporting; every other
        # adaptation of this rule stops for the interval instead. Unreachable on
        # this household (no super-off-peak interval has surplus_ok false), but
        # the three adaptations have to be the same shape or the equivalence
        # test in test_battery_dispatch_policies.py is certifying something else.
        if exp[i] > 0 and chargeable and not (disch_win and imp[i] > 0):
            if priced_surplus_ok[i]:
                c = min(exp[i], (cap - soc) / ETA, pwrq_chg)
                if c > 0:
                    soc += c * ETA
                    exp[i] -= c
                    thru += c * ETA
            continue
        if cheap_clean:
            take = min(max((cap - soc) / ETA, 0), pwrq_chg)
            if take > 0:
                soc += take * ETA
                imp[i] += take
                thru += take * ETA
            continue
        if disch_win:
            dd = min(imp[i], soc * ETA, PWRQ)
            if dd > 0:
                soc -= dd / ETA
                imp[i] -= dd
                served += dd
    return imp, exp, served, thru


# --------------------------------------------------------------- computation
def compute():
    """Run all three dispatch policies and assemble the results dict. Raises
    (never swallows) on any failure -- an unreadable intensity source, a
    length/schema mismatch, or a rates.bill_nem failure all abort before any
    output is assembled, so main() never has a partial result to write."""
    d = br.load()
    imp0 = d.Consumption.values.astype(float)
    gen0 = d.Generation.values.astype(float)
    if len(d) == 0:
        raise SystemExit("empty household dataset from behavior_rebuild.load()")

    base = bp.billed(d, imp0, gen0)
    if not (base == base) or base <= 0:  # NaN-safe: base != base iff NaN
        raise SystemExit(f"baseline bill ${base} is not a finite positive number")

    inten_map, n_covered, interpolated_dates = build_intensity_map()
    inten = household_intensity(d, inten_map)

    thresh_info, threshold, _dirty = carbon_threshold(d, inten)

    base_co2 = float((imp0 * inten).sum() * KG)
    base_export_avoided = float((gen0 * inten).sum() * KG)
    base_net_co2 = base_co2 - base_export_avoided
    if base_co2 <= 0:
        raise SystemExit(f"baseline CO2 footprint {base_co2} kg is not positive")

    # ---------------- Run A: cost-minimizing (reuse, do not reimplement) ----
    iA, eA, servedA, thruA = bp.run_batt(d, imp0, gen0, CAP, bp.PUBLISHED_POLICY,
                                         charge_kw=CHARGE_KW)
    billA = bp.billed(d, iA, eA)
    co2A = float((iA * inten).sum() * KG)
    expA = float((eA * inten).sum() * KG)

    committed_path = DATA / "battery_dispatch_policies.json"
    committed = json.loads(committed_path.read_text())
    committed_save_a = committed["pw3"][committed["published_policy"]]["save"]
    computed_save_a = round(base - billA)
    if abs(computed_save_a - committed_save_a) > 5:
        raise SystemExit(
            f"Run A's computed saving ${computed_save_a} does not match the "
            f"committed {committed_path.name}'s published pw3 save "
            f"${committed_save_a} (tolerance $5) -- battery_dispatch_policies.py "
            "and this script have diverged; regenerate/investigate before "
            "trusting either")

    # ---------------- Run B: carbon-minimizing (new) ------------------------
    iB, eB, servedB, thruB = run_batt_carbon(d, imp0, gen0, CAP, inten, threshold,
                                             charge_kw=CHARGE_KW)
    billB = bp.billed(d, iB, eB)
    co2B = float((iB * inten).sum() * KG)
    expB = float((eB * inten).sum() * KG)

    # ---------------- Run C: union/efficient policy (new) --------------------
    iC, eC, servedC, thruC = run_batt_union(d, imp0, gen0, CAP, inten, threshold,
                                            charge_kw=CHARGE_KW)
    billC = bp.billed(d, iC, eC)
    co2C = float((iC * inten).sum() * KG)
    expC = float((eC * inten).sum() * KG)

    def policy_block(bill, co2, export_avoided, served, thru):
        # NET CO2 (import minus the export this policy's own solar-charging
        # displaced) is the atmospherically meaningful figure and the one
        # every comparison/ranking below uses. The three policies consume
        # different amounts of exportable solar via battery charging (Run A
        # 829.4 kg export-avoided vs Run C's 623.7, on the real committed
        # year), so ranking on gross import CO2 alone silently drops that
        # difference and can invert which policy is actually cleaner -- a
        # ranking-reversal an adversarial review caught by computing this net
        # figure by hand from the previously-published import-only artifact.
        # Gross import and gross export-avoided are still reported below as a
        # breakdown, never silently discarded.
        net_co2 = co2 - export_avoided
        return {
            "bill_usd": round(bill, 2),
            "savings_vs_baseline_usd": round(base - bill, 2),
            "import_co2_kg": round(co2, 1),
            "export_co2_avoided_kg": round(export_avoided, 1),
            "net_co2_kg": round(net_co2, 1),
            "co2_avoided_vs_baseline_kg": round(base_net_co2 - net_co2, 1),
            "kwh_served": round(served, 1),
            "kwh_cycled_thru": round(thru, 1),
            "usd_saved_per_kwh_cycled": round((base - bill) / thru, 4) if thru else None,
            "co2_avoided_per_kwh_cycled_kg": (
                round((base_net_co2 - net_co2) / thru, 4) if thru else None),
        }

    policies = {
        "A_cost_min": policy_block(billA, co2A, expA, servedA, thruA),
        "B_carbon_min": policy_block(billB, co2B, expB, servedB, thruB),
        "C_union": policy_block(billC, co2C, expC, servedC, thruC),
    }

    net_co2A = co2A - expA
    net_co2B = co2B - expB
    net_co2C = co2C - expC

    cost_penalty = billB - billA
    co2_penalty = net_co2A - net_co2B
    mean_thru_ab = (thruA + thruB) / 2.0

    tradeoff = {
        "cost_penalty_of_clean_policy_usd": round(cost_penalty, 2),
        "cost_penalty_of_clean_policy_usd_per_kwh_cycled": (
            round(cost_penalty / mean_thru_ab, 4) if mean_thru_ab else None),
        "co2_penalty_of_cheap_policy_kg": round(co2_penalty, 1),
        "co2_penalty_of_cheap_policy_kg_per_kwh_cycled": (
            round(co2_penalty / mean_thru_ab, 4) if mean_thru_ab else None),
        "normalization_note": (
            "both penalty figures are normalized by the MEAN kWh cycled of "
            "runs A and B: they are two different dispatch schedules with "
            "different total throughput, so there is no single denominator "
            "that is 'the' right one; the mean is used and stated explicitly "
            "here rather than silently picking one run's throughput. CO2 "
            "figures are NET (import minus this policy's own export-avoided), "
            "not gross import -- see policies.*.net_co2_kg."),
        "cost_penalty_meaning": ("Run B's $ cost minus Run A's $ cost -- how "
                                 "much MORE it costs to dispatch for carbon "
                                 "than to dispatch for money"),
        "co2_penalty_meaning": ("Run A's NET CO2 minus Run B's NET CO2 -- how "
                                "much MORE carbon (imports less the export "
                                "each policy's own solar-charging displaced) "
                                "the money-optimal dispatch emits than the "
                                "carbon-optimal one"),
    }

    def pct_diff(x, y):
        return abs(x - y) / abs(y) if y else float("inf")

    c_vs_a = {"bill": pct_diff(billC, billA), "co2": pct_diff(net_co2C, net_co2A)}
    c_vs_b = {"bill": pct_diff(billC, billB), "co2": pct_diff(net_co2C, net_co2B)}
    close_to_a = c_vs_a["bill"] < MEANINGFUL_PCT and c_vs_a["co2"] < MEANINGFUL_PCT
    close_to_b = c_vs_b["bill"] < MEANINGFUL_PCT and c_vs_b["co2"] < MEANINGFUL_PCT
    run_c_analysis = {
        "meaningfully_differs_from_a_and_b": not (close_to_a or close_to_b),
        "meaningful_threshold_pct": MEANINGFUL_PCT,
        "pct_diff_bill_vs_a": round(c_vs_a["bill"], 4),
        "pct_diff_co2_vs_a": round(c_vs_a["co2"], 4),
        "pct_diff_bill_vs_b": round(c_vs_b["bill"], 4),
        "pct_diff_co2_vs_b": round(c_vs_b["co2"], 4),
        "note": ("Run C is judged to NOT meaningfully differ from A (or B) "
                 f"when BOTH its $ and its CO2 are within {MEANINGFUL_PCT:.0%} "
                 "of that policy's own figures; otherwise it is reported as a "
                 "genuinely distinct outcome."),
    }

    result = {
        "baseline": {
            "bill_usd": round(base, 2),
            "import_co2_kg": round(base_co2, 1),
            "export_co2_avoided_kg": round(base_export_avoided, 1),
            "net_co2_kg": round(base_net_co2, 1),
        },
        "cross_check": {
            "battery_dispatch_policies_json_pw3_published_save_usd": committed_save_a,
            "run_a_computed_save_usd": computed_save_a,
            "tolerance_usd": 5,
            "note": ("Run A calls battery_dispatch_policies.run_batt() directly "
                     "(the same function/policy/capacity the committed "
                     "battery_dispatch_policies.json's published pw3 figure "
                     "comes "
                     "from), so the two savings figures must agree within "
                     "rounding -- a real cross-check, not a coincidence."),
        },
        "coverage": {
            "days_covered": n_covered,
            "days_interpolated_month_hour_mean": interpolated_dates,
            "source": "data/caiso_hourly_intensity.csv (committed, verified aggregate)",
        },
        "threshold": thresh_info,
        "policies": policies,
        "tradeoff": tradeoff,
        "run_c_analysis": run_c_analysis,
        "average_vs_marginal_basis": (
            "All CO2 figures value energy at grid-AVERAGE intensity (kg CO2/MWh "
            "delivered, all sources incl. imports, per CAISO's public 'Today's "
            "Outlook' history endpoints), never a marginal emissions rate. "
            "CAISO's public history endpoints do not publish a marginal rate or "
            "per-hour marginal-fuel identification -- a different, more complex "
            "data product this repo does not fetch. Direction (not quantified): "
            "marginal generation is disproportionately gas overnight (average "
            "intensity there is already gas-heavy, so the gap may be small) and "
            "increasingly displaces cleaner marginal resources at solar-heavy "
            "midday (so a marginal accounting would likely show an even LARGER "
            "clean-midday-vs-dirty-overnight gap than these average-based "
            "figures already show) -- consistent with carbon_fullyear.py's own "
            "stated caveat, not a contradiction of it. Exports (including the "
            "export reduction each policy's own solar-charging causes) are "
            "valued at the SAME average intensity at the export hour -- the "
            "identical 'avoided emissions' convention carbon_fullyear.py uses "
            "for its own export-avoided figure -- so a marginal-based export "
            "credit would likely differ in the same direction."),
        "caveat": [
            "Grid-AVERAGE intensity, not marginal (see average_vs_marginal_basis).",
            # WHICH RUNS PRICE THE CHARGE SIDE, in the artifact rather than only
            # in the module docstring (issue #240 review). A consumer reading
            # this file alone could not otherwise tell that Run B's charge
            # decision is deliberately blind to price -- the same gap the DSGS
            # dispatch_policy stamp closed for its carried-forward block.
            f"Runs A and C price the CHARGE side as well as the discharge side: "
                f"both gate charging on battery_dispatch_policies."
                f"value_charge_gate() (Run A through run_batt's "
                f"{bp.PUBLISHED_POLICY!r} policy, Run C through both of its own "
                "charge branches), so neither stores a kWh whose forgone export "
                "is worth more than the import it could serve. RUN B DOES NOT, "
                "AND THAT IS THE POLICY: it answers what a battery would do if "
                "it minimized CO2 and nothing else, so a rule that declined a "
                "charge on DOLLAR grounds would make it a hybrid and destroy "
                "the comparison this artifact exists to draw. Run B's charge "
                "decision is priced in the currency it optimizes instead -- it "
                "charges only in clean hours, and declines dirty-hour surplus "
                "for the carbon-side version of the same reason.",
            "Run B's threshold is sized to match Run A's measured non-sop TOU "
                "fraction of the year, not an invented kg/MWh cutoff; ties at "
                "0.1 kg/MWh resolution mean the achieved split is close to, not "
                "exactly, that target (see threshold.achieved_* vs target_*).",
            "Run B deliberately drops run_batt's on-peak-unconditional discharge "
                "carve-out (there is no third, always-serve tier in a binary "
                "intensity split); see the module docstring for why.",
            f"Run A and Run B are NOT throughput-matched: Run A cycles "
                f"{thruA:,.0f} kWh/yr, Run B only {thruB:,.0f} kWh/yr (Run C "
                f"{thruC:,.0f}) -- Run B's own design (the missing on-peak "
                "carve-out above, plus a different discharge window) serves "
                "less load, not just a different schedule of the SAME load. "
                "The $/kWh-cycled and kg/kWh-cycled figures normalize for "
                "this, but the absolute $/kg penalty figures reflect these "
                "SPECIFIC heuristic policies as implemented, not a bound on "
                "what a jointly re-optimized, throughput-matched carbon-vs-"
                "cost tradeoff would show -- this script runs a second policy and a "
                "union of the two, not a joint re-optimization, and does not claim "
                "to be one.",
            f"Intensity measured on {n_covered}/{MW.DAYS} real CAISO days; "
                f"{len(interpolated_dates)} day(s) ({', '.join(interpolated_dates)}) "
                "use the month-hour mean of covered days in the same calendar "
                "month, identical to carbon_fullyear.py's own treatment.",
            "All three runs share one battery model (13.5 kWh usable, 11.5 kW "
                "discharge / 5 kW charge -- Tesla's own datasheet -- 90% round-trip efficiency) and one billing engine "
                "(rates.bill_nem); the discharge/charge DECISION differs "
                "between them by design, but (see the throughput caveat above) "
                "that decision difference also changes how much load each "
                "policy serves, so this does not isolate a pure objective "
                "effect at matched utilization.",
        ],
        "provenance": {
            "inputs": [
                "private Green Button 15-min interval data, via "
                    "behavior_rebuild.load() (gitignored, not committed)",
                f"data/caiso_hourly_intensity.csv (committed, 364/{MW.DAYS} real CAISO days)",
                "data/battery_dispatch_policies.json (committed, cross-check only)",
                "analysis/rates.py (canonical bill-derived billing engine)",
            ],
            "generator": "analysis/carbon_dispatch_tradeoff.py",
            "engine": "rates.bill_nem via battery_dispatch_policies.billed()",
            "battery": {"cap_kwh": CAP, "power_kw": 11.5, "charge_kw": CHARGE_KW, "rte": 0.9},
        },
    }
    return result


def main(out_path=None):
    out_path = pathlib.Path(out_path) if out_path is not None else OUT_JSON
    result = compute()
    # validate before writing -- a partial/failed run must change nothing on disk
    for k in ("baseline", "cross_check", "coverage", "threshold", "policies",
              "tradeoff", "run_c_analysis", "average_vs_marginal_basis",
              "caveat", "provenance"):
        assert k in result, f"result missing required section: {k}"
    for name in ("A_cost_min", "B_carbon_min", "C_union"):
        assert name in result["policies"], f"policies missing {name}"

    fd, tmp = tempfile.mkstemp(dir=str(out_path.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as fh:
            json.dump(result, fh, indent=1)
        os.replace(tmp, out_path)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise
    print(f"wrote {out_path}")
    print(f"baseline bill ${result['baseline']['bill_usd']:,.2f} | "
          f"net CO2 {result['baseline']['net_co2_kg']:,.0f} kg")
    for name in ("A_cost_min", "B_carbon_min", "C_union"):
        p = result["policies"][name]
        print(f"  {name}: bill ${p['bill_usd']:,.2f} (save ${p['savings_vs_baseline_usd']:,.2f}) | "
              f"net CO2 {p['net_co2_kg']:,.0f} kg (avoided {p['co2_avoided_vs_baseline_kg']:,.0f}) | "
              f"cycled {p['kwh_cycled_thru']:,.0f} kWh")
    t = result["tradeoff"]
    print(f"cost penalty of the clean policy: ${t['cost_penalty_of_clean_policy_usd']:,.2f}/yr "
          f"({t['cost_penalty_of_clean_policy_usd_per_kwh_cycled']:.4f} $/kWh cycled)")
    print(f"CO2 penalty of the cheap policy: {t['co2_penalty_of_cheap_policy_kg']:,.1f} kg/yr "
          f"({t['co2_penalty_of_cheap_policy_kg_per_kwh_cycled']:.4f} kg/kWh cycled)")
    print(f"Run C meaningfully differs from A and B: "
          f"{result['run_c_analysis']['meaningfully_differs_from_a_and_b']}")
    return result


if __name__ == "__main__":
    main()
