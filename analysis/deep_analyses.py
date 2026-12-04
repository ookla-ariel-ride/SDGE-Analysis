#!/usr/bin/env python3
"""Deep-dive analyses: TOU-DR-P+battery, phantom load, EV sessions, vacations, Monte Carlo.

ORDERING CONTRACT (this script runs SECOND):
  battery_dispatch_policies.py  ->  deep_analyses.py, in the SAME working directory.
  The Monte Carlo's base case is the post-behavior marginal battery saving, which
  battery_dispatch_policies.py writes into battery_dispatch_policies.json in the
  WORKING DIRECTORY; data/battery_dispatch_policies.json is only the last PROMOTED
  run. The figure is therefore read from this run's copy when one is there, from
  the committed copy otherwise, and a disagreement between the two is announced
  loudly rather than resolved in silence (see _base_save). CLAUDE.md's section 9
  regeneration gate already runs the pair in this order.
  Whichever copy is used, its EV APPLICABILITY must match this run's intake flag
  (household.has_ev) or the run refuses -- an artifact from a household with a
  different answer to that question is a different household's artifact, and the
  Monte Carlo would seed its whole payback distribution from another household's
  post-free-fix battery marginal (see _check_ev_applicability).

Inputs beside it in the CWD: usage.csv, samA.csv, samB.csv, rates.py,
behavior_rebuild.py (imported for the intake flag only, not for its models), and
this run's battery_dispatch_policies.json. From the intake it reads
household.has_ev and household.plan, the plan the wildcard block prices against
TOU-DR-P.  Output: deep_results.json in the CWD.

It also reads the repo's committed data/quiet_night_floor.json (issue #267,
_read_night_floor_kw) for the EV-session block's house-base kW. Unlike
battery_dispatch_policies.json above, this is a "data"-owned artifact (see
test_scripts_runnable.py's OWNS map), written in place by quiet_night_floor.py
rather than produced fresh in the working directory each run, so no
current-run-vs-committed-copy resolution and no run-to-run ordering
requirement applies to it -- there is only the one committed copy, and it is
tracked in git.
"""
import pandas as pd, numpy as np, json, datetime as dt
import sys, pathlib as _pl
sys.path.insert(0, str(_pl.Path(__file__).resolve().parent))
import rates as R   # canonical TOU assignment (holiday rule included)
import behavior_rebuild as br   # THIS run's intake flag (household.has_ev)
import model_window as MW       # the model window, set in ONE place
import household as HH          # THIS run's intake answer household.plan (issue #278)

def _repo_root():
    for start in (_pl.Path.cwd(), _pl.Path(__file__).resolve().parent):
        p = start
        while True:
            if (p/"analysis").is_dir() and (p/"data").is_dir(): return p
            if p.parent == p: break
            p = p.parent
    raise SystemExit("repo root not found: no ancestor contains analysis/ and data/")
DATA=_repo_root()/"data"
DISPATCH_JSON="battery_dispatch_policies.json"  # written to the CWD by its generator

def _read_marginal(path):
    """post_behavior.mid.battery_marginal out of one battery_dispatch_policies.json.
    Fail-closed: a malformed or unreadable copy is an ERROR, not a reason to fall
    back to the other one -- falling back past a broken artifact is exactly how a
    stale number gets published under a citation that looks current."""
    try:
        with open(path) as fh: doc=json.load(fh)
        return float(doc["post_behavior"]["mid"]["battery_marginal"])
    except (OSError,ValueError,TypeError,KeyError) as e:
        raise SystemExit(f"{path}: cannot read post_behavior.mid.battery_marginal "
                         f"({type(e).__name__}: {e}). Regenerate it with "
                         "battery_dispatch_policies.py; this script will not fall "
                         "back past a broken artifact.")

def _read_night_floor_kw(path):
    """night_floor.median_kw out of the committed data/quiet_night_floor.json
    (issue #267). This is a MEASURED quantity -- quiet_night_floor.py's own
    per-night rule (1-5am median import power, whole night dropped once any
    interval reaches its 2 kW exclusion gate, 43 of 365 nights kept) -- not a
    literal typed into this file. It stands in for the EV-session house base
    below because it is the closest measured analogue available, not because
    it settles the question: no instrument on this house can separate the
    house's own draw from the charger's while both run, so whether the house
    draws its quiet-night floor DURING a session, more, or less, is not
    determined by anything measured here. Using it says "assume the house
    keeps drawing what it measurably draws on a quiet night," which is a
    stated, defensible assumption grounded in a real measurement, in place of
    a number with no source at all.

    Ordering note: quiet_night_floor.json is a "data"-owned artifact (see
    test_scripts_runnable.py's OWNS map: ("data", "quiet_night_floor.json")),
    written in place to the repo's committed data/ directory by
    quiet_night_floor.py rather than produced per run in the working
    directory the way battery_dispatch_policies.json is (see _base_save
    above). Reading it via DATA (this script's existing repo-root discovery,
    already used for the committed battery_dispatch_policies.json fallback)
    therefore creates NO run-to-run generator-order dependency inside the
    private/verify sandbox: there is no current-run copy to prefer, only the
    one committed artifact, and it is tracked in git so it is always present.
    A stale value only follows from someone editing quiet_night_floor.py's
    measurement rule without re-running it to update data/ -- the same
    staleness risk every other "data"-owned artifact this pipeline reads
    already carries, not a new one.

    Fail-closed like _read_marginal: a missing or malformed artifact is an
    ERROR, not a reason to fall back to a hardcoded literal -- that is exactly
    the shape issue #267 is closing."""
    try:
        with open(path) as fh: doc=json.load(fh)
        return float(doc["night_floor"]["median_kw"])
    except (OSError,ValueError,TypeError,KeyError) as e:
        raise SystemExit(f"{path}: cannot read night_floor.median_kw "
                         f"({type(e).__name__}: {e}). Regenerate it with "
                         "quiet_night_floor.py; this script will not fall back to "
                         "a hardcoded EV-session house-base literal (issue #267).")

FREE_FIX_SCENARIO_EV="a"      # EV-only charge reschedule (battery_dispatch_policies.py)
FREE_FIX_SCENARIO_NO_EV="c"   # 25% of flexible on-peak house load, moved to SOP

def _check_ev_applicability(path):
    """Fail closed when the dispatch artifact just read belongs to a household
    with a DIFFERENT EV applicability than this run's intake declares.

    The two sides of the comparison are two independent facts:
      * br.EV_ANALYSIS -- behavior_rebuild's household.has_ev predicate, read
        from THIS run's private/household.yaml. The intake FLAG is the authority
        on whether this household has an EV (CLAUDE.md section 0); this module
        imports behavior_rebuild for that one predicate and nothing else;
      * the artifact's post_behavior.free_fix_scenario -- "a" (the EV charge
        reschedule) on an EV household's artifact, "c" (the flexible house-load
        shift) on a no-EV household's. battery_dispatch_policies.py publishes it
        for exactly this purpose.

    post_behavior.mid.battery_marginal -- the ONLY figure this script takes from
    that artifact -- is the battery's saving measured ON TOP OF whichever free
    fix that household ran, so it is not transferable between the two. A
    disagreement means the artifact was written for a DIFFERENT household (or
    before the intake flag changed), and neither direction may be resolved
    silently:
      * intake says no EV, artifact ran the EV fix -> the Monte Carlo seeds its
        whole payback/NPV distribution from ANOTHER household's post-EV-fix
        battery marginal, and publishes it as this household's battery ROI;
      * intake says EV, artifact ran the house-load fix -> the same block prices
        this household's battery against a free fix it never ran.

    A missing or unrecognised free_fix_scenario is refused too: an artifact that
    cannot say which household it belongs to cannot be checked against this
    one's intake flag. An artifact with no post_behavior block at all already
    fails in _read_marginal, with its own message.

    The remedy is the same in every direction and is this script's own ordering
    contract: run battery_dispatch_policies.py in this working directory first,
    so the dispatch artifact is THIS household's."""
    try:
        with open(path) as fh: doc=json.load(fh)
        pb=doc["post_behavior"]
    except (OSError,ValueError,TypeError,KeyError):
        return   # _read_marginal already reports this shape, with its own message
    if not isinstance(pb,dict): return
    scen=pb.get("free_fix_scenario")
    if scen not in (FREE_FIX_SCENARIO_EV,FREE_FIX_SCENARIO_NO_EV):
        raise SystemExit(
            f"{path}: has a post_behavior block but no usable "
            f"post_behavior.free_fix_scenario (got {scen!r}; expected "
            f"{FREE_FIX_SCENARIO_EV!r} on a household with an EV or "
            f"{FREE_FIX_SCENARIO_NO_EV!r} on one without). Without it the "
            "artifact cannot say which household it belongs to, so this run "
            "cannot check post_behavior.mid.battery_marginal against its own "
            "intake flag household.has_ev (CLAUDE.md section 0: every figure "
            "must be this household's). Regenerate it with "
            "battery_dispatch_policies.py in this working directory (see the "
            "ordering contract above).")
    artifact_has_ev = scen==FREE_FIX_SCENARIO_EV
    ev_applies = br.EV_ANALYSIS       # read at call time; tests rebind it
    if artifact_has_ev==ev_applies: return
    if ev_applies:
        flag_says=("household.has_ev is NOT false (the intake applicability flag "
                   "in private/household.yaml says this household HAS an EV)")
        harm=("Seeding the Monte Carlo from that artifact would price this "
              "household's battery against a free fix it never ran")
    else:
        flag_says=("household.has_ev is false (the intake applicability flag in "
                   "private/household.yaml says this household has NO EV)")
        harm=("Seeding the Monte Carlo from that artifact would build this "
              "household's whole battery payback and NPV distribution out of "
              "ANOTHER household's post-EV-fix battery marginal")
    raise SystemExit(
        f"EV APPLICABILITY MISMATCH between this run and its dispatch artifact: "
        f"this run's intake says {flag_says}, but the dispatch artifact {path} "
        f"records post_behavior.free_fix_scenario {scen!r}, the free fix of a "
        f"household with {'an EV' if artifact_has_ev else 'NO EV'}. {harm} "
        "(CLAUDE.md section 0: every figure must be this household's). Run "
        "battery_dispatch_policies.py in this working directory "
        f"({_pl.Path.cwd()}) first so the dispatch artifact belongs to THIS "
        "household; this script will not seed one household's Monte Carlo from "
        "another household's dispatch artifact.")

def _base_save():
    """Marginal battery saving after behavior, from THIS run's dispatch artifact.

    Read rather than hardcoded (a stale copy of this input once survived two
    pipeline reruns and understated the Monte Carlo's base case) -- but read from
    the CURRENT RUN's copy, not unconditionally from data/. Resolution order:
      1. current-run copy in the CWD (battery_dispatch_policies.py's product);
      2. committed data/ copy, only when no current-run copy exists, with a NOTICE;
      3. both present and DISAGREEING -- this run's copy wins and the mismatch is
         announced loudly: the committed copy is stale relative to this run, and
         the section 9 regeneration gate will fail until it is promoted."""
    run=_pl.Path.cwd()/DISPATCH_JSON; committed=DATA/DISPATCH_JSON
    if not run.exists():
        if not committed.exists():
            raise SystemExit(f"no dispatch artifact: neither a current-run {run} nor "
                             f"the committed {committed} exists. Run "
                             "battery_dispatch_policies.py in this working directory "
                             "first (see the ordering contract above).")
        v=_read_marginal(committed)
        _check_ev_applicability(committed)
        print(f"NOTICE: no current-run {DISPATCH_JSON} in {_pl.Path.cwd()}; Monte "
              f"Carlo base saving ${v:,.2f}/yr read from the committed {committed}. "
              "If this run's dispatch inputs changed, run "
              "battery_dispatch_policies.py here FIRST.")
        return v
    v=_read_marginal(run)
    # the CURRENT-RUN copy is guarded too, not just the committed fallback: a
    # stale battery_dispatch_policies.json left in this working directory by
    # another household's run is the same defect one directory across, and it
    # WINS the resolution below
    _check_ev_applicability(run)
    if committed.exists() and run.samefile(committed):
        print(f"NOTICE: Monte Carlo base saving ${v:,.2f}/yr from {run} "
              "(the working directory IS the committed data/ directory).")
        return v
    if not committed.exists():
        print(f"NOTICE: Monte Carlo base saving ${v:,.2f}/yr from this run's {run} "
              f"(no committed {committed} to compare against).")
        return v
    c=_read_marginal(committed)
    if c==v:
        print(f"NOTICE: Monte Carlo base saving ${v:,.2f}/yr from this run's {run} "
              f"(agrees with the committed {committed}).")
        return v
    bar="!"*72
    print(bar)
    print(f"NOTICE -- STALE COMMITTED ARTIFACT: this run's {DISPATCH_JSON} says the "
          f"post-behavior marginal battery saving is ${v:,.2f}/yr, but the committed "
          f"{committed} still says ${c:,.2f}/yr.")
    print(f"  Using THIS RUN's ${v:,.2f}/yr. The committed copy has not been "
          "promoted; CLAUDE.md's section 9 gate will fail until it is.")
    print(bar)
    return v

def _monte_carlo_stats(base_save,esc,fade,price):
    """Summary of the battery-ROI Monte Carlo over the draws (esc, fade, price).

    Every statistic is a statistic of a PER-DRAW quantity. Draw i has its own
    simple payback year and its own ten-year net present value
        net10[i] = sum over yr 1..10 of s_yr/1.04**yr  -  price[i],
    and npv10_at_4pct_median is the median of net10. It is NOT the median
    discounted saving minus the median price: a median is not additive, so
    that difference is the net value of no draw and is not the median of the
    net values (issue #321 finding 9; on the published draws the two differ
    by $51). test_deep_analyses.py holds a hand-calculated asymmetric fixture
    on which the two differ by $2,000.

    A draw whose cumulative saving never reaches its price within 25 years
    has payback NaN: the payback percentiles skip it, and it counts as NOT
    repaid within the 10-year warranty."""
    N=len(price)
    payback=np.full(N,np.nan); net10=np.zeros(N)
    for i in range(N):
        cum=0
        for yr in range(1,26):
            s_yr=base_save*((1+esc[i])**(yr-1))*((1-fade[i])**(yr-1))
            cum+=s_yr
            if np.isnan(payback[i]) and cum>=price[i]: payback[i]=yr-1+(price[i]-(cum-s_yr))/s_yr
            if yr<=10: net10[i]+=s_yr/(1.04**yr)
        net10[i]-=price[i]
    return {"payback_median":round(float(np.nanmedian(payback)),1),
      "payback_p10":round(float(np.nanpercentile(payback,10)),1),
      "payback_p90":round(float(np.nanpercentile(payback,90)),1),
      "prob_payback_within_warranty10yr":round(float(np.mean(payback<=10)),3),
      "npv10_at_4pct_median":round(float(np.median(net10)))}

df=pd.read_csv("usage.csv",skiprows=13); df.columns=[c.strip() for c in df.columns]
df["dt"]=pd.to_datetime(df["Date"]+" "+df["Start Time"],format="%m/%d/%Y %I:%M %p")
for c in["Consumption","Generation"]: df[c]=pd.to_numeric(df[c])
end=MW.END_EXCLUSIVE_DT; d=df[(df.dt>=MW.START_DT)&(df.dt<end)].copy().reset_index(drop=True)
R.validate_interval_coverage(zip(d.dt.dt.date, d.dt.dt.hour + d.dt.dt.minute / 60), MW.START, MW.END)
d["hour"]=d.dt.dt.hour+d.dt.dt.minute/60
d["seas"]=np.where(d.dt.dt.month.isin(sorted(R.SUMMER_MONTHS)),"S","W")
# canonical date-aware assignment: derives the holiday rule itself
d["p"]=[R.period_at(t) for t in d.dt]; d["date"]=d.dt.dt.date
WFNBC=0.00591;PCIA=0.02828;NBC=0.01515-0.00007+WFNBC;BSC=0.79343
out={}

# ---------- 1. <this household's plan> vs TOU-DR-P + battery wildcard ----------
# TOU-DR-P rates (CEA TOU-DR-PK gen + SDGE UDC), RYU events: assume 15 events/yr, 4-9pm,
# hottest summer days, +$1.16/kWh adder. Battery dodges by discharging through events.
# The other side of that comparison is HOUSE_PLAN, read from the intake (issue
# #278) -- this block used to price EV-TOU-5 whatever household.plan said, so
# on any other plan section 0's card and section 9's heading were handed a
# workup that never priced the household's plan and refused by name.
UDCP={"S":{"on":0.32948,"off":0.32948,"sop":0.32948},"W":{"on":0.32948,"off":0.32948,"sop":0.32948}}
CEAP={"S":{"on":0.38778,"off":0.15609,"sop":0.04914},"W":{"on":0.13854,"off":0.05903,"sop":0.05138}}
UDC5={"S":{"on":0.31711,"off":0.31711,"sop":0.04114},"W":{"on":0.31711,"off":0.31711,"sop":0.04114}}
CEA5={"S":{"on":0.51684,"off":0.15975,"sop":0.04961},"W":{"on":0.24430,"off":0.15782,"sop":0.05187}}
UDC2={"S":{"on":0.30372,"off":0.30372,"sop":0.16275},"W":{"on":0.30372,"off":0.30372,"sop":0.16275}}
UDCE={"S":{"on":0.25317,"off":0.25317,"sop":0.25317},"W":{"on":0.25317,"off":0.25317,"sop":0.25317}}
# THE PLANS THIS BLOCK CAN PRICE, published SDG&E UDC totals and CEA (the CCA)
# generation, both effective 6/1/2026. Every row declared above is the row
# analyze.py declares for the cross-plan ranking, value for value: UDCP, UDC5,
# UDC2 and UDCE are its UDC[plan] rows, CEAP and CEA5 its CEA[plan] rows. Pinned
# in test_deep_analyses.py, which reads both files' literals, so the two copies
# cannot drift apart in silence. NOT analyze.py's EECC table, which is SDG&E's
# own BUNDLED generation, carried there for the bundled-vs-CCA comparison and
# holding different numbers (EV-TOU-5 summer on-peak 0.47019 against 0.51684
# here); this household buys its generation from the CCA.
# CLAUDE.md section 9's one labelled exception to rates.py, since rates.py
# carries this household's own bill-derived plan and nothing else. CEA maps
# EV-TOU-2 and TOU-ELEC onto its EV-TOU generation row, so those two share
# CEA5. The set is the three plans battery_plan_matrix.py ranks plus the event
# plan: TOU-DR1 and TOU-DR2 are left out on purpose, the first because its
# baseline credit is a structural term this block does not model and the
# second because it is a two-period tariff with no super-off-peak rate to read.
PLAN_RATES={"TOU-DR-P":(UDCP,CEAP),"EV-TOU-5":(UDC5,CEA5),
            "EV-TOU-2":(UDC2,CEA5),"TOU-ELEC":(UDCE,CEA5)}
WILDCARD_EVENT_PLAN="TOU-DR-P"   # the plan whose RYU events a battery can dodge
WILDCARD_BATTERY="PW3"           # the key convention's <battery>: one token, no spaces
HOUSE_PLAN=HH.get("household.plan")
if HOUSE_PLAN not in PLAN_RATES:
    raise SystemExit(
        f"household.plan is {HOUSE_PLAN!r}, which this script's wildcard rate table "
        f"does not price ({', '.join(PLAN_RATES)}). The block compares this "
        f"household's own plan against {WILDCARD_EVENT_PLAN}, so it cannot be run for a "
        "plan it has no published UDC/CEA row for. Add that plan's row to PLAN_RATES "
        "with its source, or correct household.plan in private/household.yaml "
        "(CLAUDE.md section 0: read the plan off the detailed bill).")
# THE RIVAL(S) section 9's heading names. Normally the event plan, the whole
# point of the wildcard: can peak-day pricing plus a battery that discharges
# through the events beat the plan you are on? A household ALREADY on the event
# plan gets the question the other way round -- there is no fact in the intake
# saying which plan it would otherwise be on, so the block prices it against
# every other plan its table carries and the ranking takes the cheapest.
RIVAL_PLANS=([WILDCARD_EVENT_PLAN] if HOUSE_PLAN!=WILDCARD_EVENT_PLAN
             else [p for p in PLAN_RATES if p!=HOUSE_PLAN])
def rates(U,C): return np.array([U[s][p]+WFNBC+PCIA+C[s][p] for s,p in zip(d.seas,d.p)])
# pick 15 event days = highest on-peak import summer days
onp=d[(d.p=="on")&(d.seas=="S")].groupby("date").Consumption.sum().sort_values(ascending=False)
events=set(onp.head(15).index)
d["event"]=d["date"].isin(events)&(d.p=="on")
def cost_with_batt(U,C,adder_on_events, cap=13.5,pwr=11.5,eff=0.90,charge_pwr=None):
    # pwr is the DISCHARGE cap; charge_pwr (issue #40) is the CHARGE cap (both
    # the solar-surplus and grid-top-up branches use it), defaulting to None
    # (reuse pwr) so every existing call below is byte-for-byte unchanged.
    cpwr = pwr if charge_pwr is None else charge_pwr
    r=rates(U,C)+np.where(d.event & adder_on_events,1.16,0)
    soc=0;offv=np.zeros(len(d));forg=np.zeros(len(d));grid=np.zeros(len(d))
    P=d.p.values;H=d.hour.values;G=d.Generation.values;Cn=d.Consumption.values
    for i in range(len(d)):
        if P[i]!="on" and G[i]>0 and soc<cap:
            ch=min(G[i],cpwr*.25,cap-soc);soc+=ch;forg[i]=ch*max(r[i]-NBC,0)
        elif P[i]=="sop" and H[i]<6 and soc<cap*.6:
            ch=min(cpwr*.25,cap*.6-soc);soc+=ch;grid[i]=ch*r[i]
        if P[i]=="on" and Cn[i]>0 and soc>0:
            di=min(Cn[i],pwr*.25,soc*eff);soc-=di/eff;offv[i]=di*r[i]
    energy=(Cn*r).sum()-(G*np.clip(r-NBC,0,None)).sum()-offv.sum()+forg.sum()+grid.sum()
    return energy+365*BSC
# CHARGE_KW_PW3: Tesla's own official 2025 Powerwall 3 Datasheet continuous
# CHARGE rating (issue #40) -- 5 kW, vs. the 11.5 kW continuous discharge
# `pwr` default above. Both wildcard scenarios below model this household's
# real Powerwall 3 (cap=13.5, pwr=11.5 defaults), so both get the cited
# charge cap. See research/battery-research-notes.md.
CHARGE_KW_PW3=5.0
# KEY CONVENTION (issue #202), enforced where report_tokens.py reads this
# block (_wildcard_totals): "<plan> + <battery>" or "<plan> no battery", each
# with an optional trailing parenthetical note. <plan> is a plan
# plan_results.csv prices; <battery> is one token with no spaces, the same
# token on every plan, and every plan in the block carries its "+ <battery>"
# entry, because section 9's heading asks about that configuration and the
# section 0 card ranks on it alone (the no-battery entry is context). The note
# describes the run and never the configuration: "PW3 (15 events dodged)" and
# "PW3" are the same battery, so a configuration appears once per plan, and
# the note is neither validated nor compared across plans. A block outside
# this shape refuses there by name.
#
# The rival(s) come first and this household's plan last, which is the order
# the block has always emitted; the event plan's note says what its run
# assumed, and only its run has one.
wildcard={}
for wc_plan in RIVAL_PLANS+[HOUSE_PLAN]:
    wc_U,wc_C=PLAN_RATES[wc_plan]
    wc_events=wc_plan==WILDCARD_EVENT_PLAN
    wc_note=" (15 events dodged)" if wc_events else ""
    wildcard[f"{wc_plan} + {WILDCARD_BATTERY}{wc_note}"]=round(
        cost_with_batt(wc_U,wc_C,wc_events,charge_pwr=CHARGE_KW_PW3))
# ...and the event plan without a battery, the context entry: what the 15
# events cost a household that cannot discharge through them.
wc_UE,wc_CE=PLAN_RATES[WILDCARD_EVENT_PLAN]
event_nobatt_energy=(d.Consumption.values*(rates(wc_UE,wc_CE)+np.where(d.event,1.16,0))).sum() - (d.Generation.values*np.clip(rates(wc_UE,wc_CE)-NBC,0,None)).sum()
wildcard[f"{WILDCARD_EVENT_PLAN} no battery (events hit)"]=round(event_nobatt_energy+365*BSC)
out["wildcard"]=wildcard

# ---------- 2. Phantom / baseload ----------
# non-EV floor: 3-5am intervals excluding EV charging (kW>2) days-hours.
#
# ENERGY ONLY -- THIS BLOCK PUBLISHES NO DOLLAR FIGURE (issue #172). It used to
# emit "annual_cost_at_blend": the annual kWh times a hardcoded flat 0.20
# $/kWh, with rates(UDC5,CEA5) computed on the line above and never read by
# this block (it belongs to the EV-session block, and now sits there).
# Over this same year rates.py's own period weights give an hour-weighted
# all-in import rate of $0.375/kWh, so that literal priced the energy 47% low.
# The field is DELETED rather than repriced, for two reasons:
#   * analysis/quiet_night_floor.py already prices the always-on load twice
#     through rates.py -- a per-interval price map and a full monthly NEM
#     re-bill -- and those two agree to 1.2%. They are what the report
#     publishes. What that script prices is its OWN estimate of the load, not
#     this block's: it applies an independently designed per-NIGHT rule (the
#     1-5am median import power, a night dropped whole once any interval
#     reaches its 2 kW gate, 43 of 365 nights kept) and reads 1.03 kW, against
#     the 1.02 kW this per-INTERVAL rule reads (3-5am, Consumption <= 0.5 kWh
#     per interval, 25th percentile). Two closely matching but SEPARATE
#     measurements of one physical load -- not one load priced twice.
#     Repricing here would mint a third, competing number for that load,
#     which is the split CLAUDE.md section 3 and issue #140 closed.
#   * a flat all-import blend is the wrong SHAPE for a solar house anyway:
#     part of a constant floor displaces EXPORTS, valued at rates.credit (no
#     NBC), rather than avoiding imports at rates.allin. quiet_night_floor.py
#     splits the floor on that boundary; a single blended rate cannot.
# See TECHNICAL.md section 3.5 item 2.
night=d[(d.hour>=3)&(d.hour<5)]
clean=night[night.Consumption<=0.5]  # exclude EV-charging intervals
base_kw=clean.Consumption.quantile(0.25)*4
out["phantom"]={"baseload_kw":round(float(base_kw),2),
  "annual_kwh":round(float(base_kw*8760)),
  "note":"25th-pct 3-5am non-EV draw (per-INTERVAL rule: Consumption <= 0.5 kWh "
         "per interval), ENERGY ONLY. The report prices the always-on load from "
         "data/quiet_night_floor.json (rates.py, two methods) -- a SEPARATE, "
         "closely matching estimate of the same physical load under its own "
         "per-NIGHT rule (1-5am median, whole night dropped at a 2 kW gate, 43 of "
         "365 nights kept, 1.03 kW), not this block's baseload_kw priced"}

# ---------- 3. EV sessions ----------
# Priced on THIS HOUSEHOLD'S plan, from the same PLAN_RATES table the wildcard
# block reads (issue #278). It used to price every household's sessions off the
# hardcoded EV-TOU-5 table, which is the plan this house is on and no reason for
# a house on another one to be billed at it.
HOUSE_UDC,HOUSE_CEA=PLAN_RATES[HOUSE_PLAN]
r_house=rates(HOUSE_UDC,HOUSE_CEA)
# Super-off-peak price for the "if every session had charged super-off-peak"
# counterfactual, per season, built from THAT SAME plan row -- the same vintage
# r_house prices the actual sessions with. That is the point:
# wasted_vs_perfect is the difference between those two, so both sides must be
# on one rate vintage (CLAUDE.md section 9). It replaces a hardcoded 0.1257,
# which was the second flat $/kWh literal issue #172 found in this file.
SOP_HOUSE={s:HOUSE_UDC[s]["sop"]+WFNBC+PCIA+HOUSE_CEA[s]["sop"] for s in ("S","W")}
# House draw ASSUMED to run underneath the charger during a session, in kW,
# now DERIVED from a measured quantity rather than a hardcoded literal (issue
# #267). A single whole-house meter cannot separate the house from the
# charger while both run, so no interval inside a session can directly
# measure this: the derivation below is a stated assumption grounded in a
# real measurement, not a settled fact. The repo carries two measured floors,
# both read on EV-free nights, and whether the house draws the same while the
# charger runs is not determined by either: this script's own 3-5am
# per-interval rule (base_kw above, 1.02 kW) and quiet_night_floor.json's
# per-night rule (1.03 kW). This block uses the LATTER -- read via
# _read_night_floor_kw, never hardcoded -- because it is the more carefully
# designed of the two (a whole-night gate against a fixed exclusion
# threshold, cross-priced two independent ways in quiet_night_floor.py and
# agreeing to 1.2%) and because reading a committed artifact, rather than
# retyping a number this script could instead compute itself from usage.csv,
# is the same discipline _base_save applies to the battery marginal above:
# one published measurement, read, not two independently maintained copies
# of the same fact drifting apart. See TECHNICAL.md section 3.5 item 3 for
# the sensitivity this choice carries (roughly -$102/yr in wasted_vs_perfect
# per additional kW of assumed base, session set held fixed) and the fields
# below for exactly how the base enters:
#   * kwh_total / avg_kwh / cost_if_all_sop (and the 3 kWh session cutoff,
#     hence count) scale with it directly;
#   * wasted_vs_perfect feels it ONLY through session intervals outside
#     super-off-peak: with the base allocated per interval the figure is
#     sum_i ev_i*(r_i - sop_s), and the base's share of that is
#     -base*0.25*sum_i (r_i - sop_s), zero wherever r_i == sop_s. A larger
#     base lowers the figure.
EV_SESSION_HOUSE_BASE_KW=_read_night_floor_kw(DATA/"quiet_night_floor.json")
d["kw"]=d.Consumption*4
ev=d.kw>6.5   # EV charger signature ~7-11.5 kW
d["evblk"]=(ev!=ev.shift()).cumsum()
sess=[]
for k,g in d[ev].groupby(d.evblk[ev]):
    # EV-only energy per INTERVAL: the house base comes off each 15-minute
    # reading before anything is priced, so the same kWh meets its own
    # interval's rate below and its season's sop rate in sop_ref. Summing a
    # scalar session total and then pricing the raw draw put the house base
    # (priced at whatever period it fell in) inside wasted_vs_perfect (issue
    # #229).
    ev_kwh=g.Consumption.values-EV_SESSION_HOUSE_BASE_KW*0.25
    kwh=float(ev_kwh.sum())
    if kwh<3: continue
    r=r_house[g.index]
    cost=float((ev_kwh*r).sum())   # EV-only kWh at actual timing and rates
    sess.append({"start":g.dt.iloc[0],"h":len(g)*0.25,"kwh":kwh,"cost":cost,
                 "seas":g.seas.iloc[0],
                 # gross session imports by period, house base INCLUDED: these
                 # two fields describe where the sessions sat, not EV-only energy
                 "on_kwh":g[g.p=="on"].Consumption.sum(),"off_kwh":g[g.p=="off"].Consumption.sum()})
S=pd.DataFrame(sess)
# each session's EV-only energy at ITS OWN season's super-off-peak rate, not
# a calendar-weighted scalar: the counterfactual moves a session in time of
# day, never across seasons. S.kwh is the same per-interval EV-only energy
# S.cost priced, so cost_total and cost_if_all_sop price ONE quantity and
# their difference is the timing cost alone.
sop_ref=float((S.kwh*S.seas.map(SOP_HOUSE)).sum())
out["ev_sessions"]={"count":len(S),"kwh_total":round(S.kwh.sum()),"cost_total":round(S.cost.sum()),
  "avg_kwh":round(S.kwh.mean(),1),"sessions_touching_onpeak":int((S.on_kwh>1).sum()),
  "onpeak_kwh_in_sessions":round(S.on_kwh.sum()),"offpeak_kwh_in_sessions":round(S.off_kwh.sum()),
  "cost_if_all_sop":round(sop_ref),
  # EV-only energy at actual timing minus the same energy at sop: what the
  # mistiming of the sessions cost, with the house base on neither side
  "wasted_vs_perfect":round(float(S.cost.sum())-sop_ref)}

# ---------- 4. Vacation detection ----------
daily=d.groupby("date").agg(load_proxy=("Consumption","sum"),ev_kwh=("Consumption",lambda x:0))
# better: use SAM load
b=pd.read_csv("samB.csv").iloc[:,0].values; a=pd.read_csv("samA.csv").iloc[:,0].values
idx25=pd.date_range("2025-01-01",periods=8760,freq="h"); idx26=pd.date_range("2026-01-01",periods=8760,freq="h")
load=pd.concat([pd.Series(b,index=idx25),pd.Series(a,index=idx26)])[MW.HOURLY_SLICE_START:MW.HOURLY_SLICE_END]
dl=load.groupby(load.index.date).sum()
nonev_dl=load[load<7].groupby(load[load<7].index.date).sum()  # crude non-EV daily
thresh=nonev_dl.quantile(0.10)
away=nonev_dl[nonev_dl<max(thresh,20)]
out["vacation"]={"non_ev_daily_median":round(float(nonev_dl.median()),1),
  "away_day_threshold":round(float(max(thresh,20)),1),"away_days_detected":int(len(away)),
  "note":"days with non-EV load in bottom decile; away-mode savings depend on what stays on"}

# ---------- 5. Monte Carlo battery ROI (MID package marginal battery) ----------
rng=np.random.default_rng(42)
N=5000
esc=rng.uniform(0.00,0.10,N)          # annual rate escalation
fade=rng.uniform(0.005,0.025,N)       # battery capacity fade/yr
price=rng.uniform(12500,17000,N)      # installed cost
# Marginal battery savings after behavior, year 1: from THIS run's dispatch
# artifact (see _base_save and the ordering contract in the module docstring).
base_save=_base_save()
out["monte_carlo"]=_monte_carlo_stats(base_save,esc,fade,price)
json.dump(out,open("deep_results.json","w"),indent=1,default=str)
print(json.dumps(out,indent=1,default=str))
