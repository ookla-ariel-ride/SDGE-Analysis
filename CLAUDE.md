# CLAUDE.md — operating rules for the home-energy analysis

This file is the shared canonical project guidance for every agent, including Claude Cowork,
Claude Code, and Codex. Root AGENTS.md directs agents here. It focuses the work and encodes
the mistakes we already made so they aren't repeated. Read it before touching this project.
Current user instructions take precedence.

## Commands

```bash
# Start from the repository root. Only the private/verify block below changes directory.

# One-time setup on any fresh clone — enable the secret/PII pre-commit gate:
git config core.hooksPath .githooks       # requires: brew install gitleaks

# Python environment (scripts need pandas/numpy/pyyaml; parse_bills.py also pdfplumber;
# perfect_foresight_dispatch.py also scipy, for its LP solver):
python3 -m venv .venv && ./.venv/bin/pip install -r requirements.txt

# Data intake (Phase A) — create private/household.yaml BEFORE running analysis:
# walk the interview spec in DATA-SOURCES-CHEATSHEET.md (per-field yaml blocks:
# id/question/type/required_if/where/privacy) and fill the schema template
# household.example.yaml into gitignored private/household.yaml; log progress in
# private/intake-status.md. Analysis scripts fail closed (SystemExit via
# analysis/household.py) without it. Secrets (PVOutput API key, monitoring
# tokens) go ONLY to a gitignored .env — never household.yaml.
cp household.example.yaml private/household.yaml   # then replace every placeholder

# Running analysis scripts: each expects usage.csv (the raw Green Button 15-min
# export) in its working directory. The raw file lives in private/1-raw-data/ —
# NEVER copy it outside private/. Standard pattern (the private/verify/ sandbox):
mkdir -p private/verify && cd private/verify
cp ../../analysis/*.py .
cp ../1-raw-data/Electric_15_Minute_*.csv usage.csv
../../.venv/bin/python behavior_rebuild.py            # regenerates behavior_rebuild.json
../../.venv/bin/python battery_dispatch_policies.py   # regenerates battery_dispatch_policies.json
../../.venv/bin/python battery_plan_matrix.py         # regenerates data/battery_plan_matrix.json in place

# The §9 regeneration gate — run after ANY script or artifact change (still inside
# private/verify; extended_findings.py, package_results.py, carbon_fullyear.py and
# battery_plan_matrix.py find the repo root themselves by walking up from the CWD,
# so no path edits are needed):
cmp behavior_rebuild.json ../../data/behavior_rebuild.json
cmp battery_dispatch_policies.json ../../data/battery_dispatch_policies.json
git diff --exit-code ../../data/battery_plan_matrix.json
../../.venv/bin/python package_results.py && git diff --exit-code ../../data/package_results.json
../../.venv/bin/python extended_findings.py && git diff --exit-code ../../data/extended_results.json
# (must be byte-identical; a diff means a stale artifact or an unreproducible script.
#  extended_findings.py fails closed: it computes all battery figures from the dispatch
#  engine, asserts them against battery_dispatch_policies.json, validates every required
#  section, and writes the artifact atomically — a partial/failed run changes nothing.
#  package_results.py also reads the committed data/service_headroom.json (the battery's
#  interconnection verdict) and fails closed without it: run service_headroom.py first
#  when that artifact is absent or its inputs changed. extra_results.py reads
#  behavior_rebuild.json and battery_dispatch_policies.json: this run's working-directory
#  copy when one exists, otherwise the committed data/ copy. It records the sha256 of each
#  in provenance.upstream_artifacts, so run it after both, and regenerate
#  data/extra_results.json whenever either one changes.)
cd ../..                                            # return to the repository root

# Dry run — ask "what would this generator change?" without changing it. It copies the
# tracked tree into a temp sandbox outside the repo and COPIES private/ in (never a
# symlink — a link would be a writable path from the sandbox back into the raw archive,
# and a stray write there is unrecoverable), runs the generator's REAL write path
# (no --dry-run flag inside any script: a flag that branches around the write exercises a
# different path and can lie), then diffs the sandbox's data/ against the repo's — JSON by
# changed top-level key, CSV by changed rows. It writes nothing into the repo, and a crash,
# a no-op, a rootless sandbox or a sandbox that cannot be deleted afterwards is reported
# as a FAILURE (exit 2), never as "no changes". Run these commands from the repo root:
./.venv/bin/python analysis/dry_run.py analysis/parse_bills.py            # report only
./.venv/bin/python analysis/dry_run.py analysis/parse_bills.py --check    # exit 1 if stale
./.venv/bin/python analysis/test_dry_run.py                               # its guard suite
# --check is the NON-MUTATING equivalent of the §9 gate above: use it to learn whether an
# artifact is stale without regenerating it. The gate stays the authority when you intend
# to commit the regeneration — it leaves the rebuilt artifact in the tree, which --check
# deliberately does not. Two cases where they can disagree, both real: (1) --check diffs
# against data/ as it is ON DISK by default, `git diff` against the INDEX, so uncommitted
# edits under data/ split them — pass --baseline index to match the gate exactly (it runs
# `git write-tree` and diffs against that; `--baseline head` does NOT match, since HEAD
# diverges from the index the moment something is staged but not committed); (2) --check
# gives each generator its own sandbox seeded from the working-tree copies of tracked
# files (plus non-ignored untracked data/ files for the default worktree baseline).
# Outputs from one sandbox do not feed the next generator's sandbox — for a chain,
# run the gate.

# Bill artifacts (rerun after adding statements to private/1-raw-data/*-bills/):
# parse_bills.py finds the repo root itself. From the repo root, it regenerates the
# two legacy summaries as its own reproduction gate — they must not change:
./.venv/bin/python analysis/parse_bills.py && git diff --exit-code data/electric_bill_summary.csv \
    data/gas_bill_summary.csv data/bill_periods_electric.csv \
    data/bill_periods_gas.csv data/bill_tou_detail.csv \
    data/bill_gas_detail.csv data/bill_corpus_boundary.json
# The seventh artifact, data/bill_corpus_boundary.json, states which statements the six
# above actually contain. The published corpus is DERIVED, not declared: a statement PDF
# with no row in the billing-history export is outside it and appears in no artifact,
# with the exclusion printed by the run and recorded (reason, remedy, day-coverage
# shortfall) in that file. Stage an export that covers the statement and the next run
# publishes it on its own — there is no date to delete. WHICH export depends on which end
# of the export's range the statement falls outside: a re-pull recovers a statement newer
# than the export, but not one older than it, because the export is a rolling window and a
# fresh pull starts no earlier. The artifact states the direction per statement in
# excluded_statements[].exclusion_ends_when. See parse_bills.py's "THE CORPUS BOUNDARY"
# and TECHNICAL.md.
# Its fail-closed behaviour has negative tests (missing statement, corpus gaps, TOU
# layout drift, mid-write failure, and every shape of export/corpus mismatch). Run them
# after touching the parser:
./.venv/bin/python analysis/test_parse_bills.py     # from the repo root
# A bill refresh is complete only when everything downstream agrees with the new corpus.
# This suite checks every bill-corpus artifact and every corpus-size sentence (README.md,
# TECHNICAL.md, index.html) against data/bill_corpus_boundary.json. It reads committed
# files only, so it also runs in CI:
./.venv/bin/python analysis/test_corpus_consistency.py
# The legacy plan-ranking scripts (analyze_norelief.py, analyze.py) have a guard suite on
# a synthetic year (paper arithmetic on the published rate tables). Run it after touching
# either script:
./.venv/bin/python analysis/test_analyze_plans.py

# Carbon artifacts (rerun when needed): carbon_fullyear.py uses the raw CAISO day-cache
# private/1-raw-data/caiso_raw/ when present, otherwise rebuilds exactly from the
# committed data/caiso_hourly_intensity.csv; it fails closed if coverage would shrink
# and writes both artifacts atomically (TECHNICAL.md §3.15):
(cd private/verify && ../../.venv/bin/python ../../analysis/carbon_fullyear.py) && git diff --exit-code data/carbon_fullyear_results.json data/caiso_hourly_intensity.csv
# Fill the raw day-cache from CAISO's public per-day history (grid-wide data; the request
# carries only the date). From the repo root; START and END are YYYY-MM-DD, both inclusive,
# and --through-window in place of END ends on analysis/model_window.py's last day. It never overwrites a cached day, stores
# nothing for a missing, malformed or incomplete day, and makes one request at a time with
# a pause of at least one second. Exit 1 means a requested day is absent from the cache:
./.venv/bin/python analysis/fetch_caiso_days.py START END
./.venv/bin/python analysis/test_fetch_caiso_days.py     # its guard suite, no network

# Coverage gate (local, needs the private archive like the §9 gate): every test
# suite plus every generator on the real inputs must keep the analysis package
# at >= 90% statement coverage. The standalone test_scripts_runnable suite also
# needs coverage. Install this development dependency separately from the repo root:
./.venv/bin/pip install coverage
./analysis/check_coverage.sh                          # two workers; fails under 90%
./analysis/check_coverage.sh --jobs 1                 # sequential fallback
# One isolated token worker overlaps the serial suites. The real census supplies
# measured generator reproduction; billing_model_nem retains its separate run.
# Timings, measurements, and full task logs stay in private/verify-coverage-*/.
# Keep the checkout and its Git common directory outside iCloud-managed folders.
# A linked worktree still shares its source checkout's Git metadata. Use an
# independent clone outside iCloud if sync changes that metadata during checks.
# One run at a time: a second run refuses while the first holds its lock. `ps` will
# not show it reliably; ask `cat .check_coverage.holder` (pid, start, data file) or
# `lsof analysis` (a `9r` row is a live run or a child of one).

# Report prose gates (issue #251/#255/#256; no private archive needed, run from the repo
# root). Any hand edit to index.html must be followed by a restamp or the stamp gate fails:
./.venv/bin/python analysis/stamp_report_version.py index.html   # restamp after editing
./.venv/bin/python analysis/stamp_report_version.py --check index.html
./.venv/bin/python analysis/prose_rhythm.py --strict index.html  # em dashes, tails, caps,
                                                                 # intensifiers, block cap
./.venv/bin/python analysis/prose_blocks.py --max-chars 800 index.html

# Full-history secret scan (CI runs the generic rules automatically on every push):
gitleaks git --config .gitleaks.toml .                # committed generic rules
gitleaks git --config private/pii-rules.toml .        # + personal PII rules (local-only)
```

## 0. Prime directive: EVIDENCE-BASED ONLY. No guesses, no hallucination.
Every number, claim, and conclusion in the report MUST be traceable to (a) a datum you
loaded, (b) a rate/figure read off an official source or bill, or (c) a calculation you ran
and can show. If you cannot compute or cite it, do not state it — say "not determined" and
list what data would settle it.
- The report records events only AFTER they have happened. Never include future or scheduled
  events (an upcoming panel cleaning, a bill or evaluation date that hasn't arrived yet) — a
  data point enters the report when it exists, not when it is planned or anticipated.
- Never infer a value you can read directly. Climate zone, rate plan, CCA product, credits,
  baseline allowance, meter/account facts → read them off the **detailed bill**, don't guess
  from ZIP or assumptions. (We wrongly assumed "Inland" — the bill said Coastal. We assumed a
  CEA relief credit applied — the bill showed it doesn't.)
- Distinguish MODELED from ACTUAL everywhere. Label modeled figures as modeled; anchor absolute
  dollars to actual bills. (Our interval model overstated the annual bill ~40%.)
- Battery model results do not establish equipment ownership. The owner states that no
  battery is installed (2026-10-22). Check the project inventory and existing household
  evidence before asking the owner again. Treat proposed battery configurations as modeled
  unless newer direct evidence records an installation.
- When two methods disagree, reconcile them explicitly and quantify the gap before drawing a
  conclusion. Do not paper over a discrepancy.
- Prefer differences to levels: savings/paybacks computed as deltas between two model runs are
  far more robust than absolute levels. Say which is which.
- No figure appears in the report unless a script produced it. Keep the script in `analysis/`.
- Every conclusion must name its evidence in-line or in the methodology. If challenged with
  "how do you know that?", the answer must be a file, a bill line, or a computation — never a
  prior or a plausible-sounding estimate.

## 1. Validate against reality before quoting absolute dollars.
Build the billing model to reproduce the customer's ACTUAL bills (monthly, per-TOU-period NEM
netting), and validate month-by-month against the detailed statements. Only after it
reproduces the bills (state the residual error and where it concentrates) may you quote
absolute costs. If it doesn't fully reconcile, find the REAL driver before writing a story:
ours was NOT the NEM-export-crediting explanation we first wrote (the netting methods agreed
to under 1%), and NOT rate vintage either, which we wrote next. Measured, the $1,619.16 gap
(model $4,901.38 at June 2026 rates vs $3,282.22 billed) splits into: window dates $53.96;
a billed-versus-modeled generation difference of $273.12 (it includes a $17.41
delivery/PCIA netting-restart component the other way; no run changes only the TOU
calendar, so its cause is not isolated); sourced delivery and fixed-charge vintage $72.89;
two generation-side adders the model lacks, $17.03 the other way; and $1,236.21 (76.3%)
unexplained (`data/reprice_by_vintage.json`). The real driver is NOT determined. Say so;
do not name a cause the artifact does not price.
Anchor absolute dollars to the bills; use the model only for deltas.
- Check bill coverage in DAYS, not number of files. Our "12 months" of bills covered 338 days
  with a hidden 27-day October gap, silently understating the annual baseline ~9%.
- One PDF can contain multiple billing periods (short stub cycles) — parse periods, not files,
  and dedupe before summing.

## 1b. Move energy physically, not as lump sums.
When modeling load shifting or a battery, place shifted kWh into actual destination intervals
(respecting charger/inverter power caps, verifying energy conservation) and re-bill the
modified year. A year-end "shifted × average rate" credit misprices the shift and breaks the
monthly min/max bills. Attribute shiftable load honestly: identify EV sessions explicitly —
in our data only ~22% of on-peak import was EV; the rest was house load that may not move.
Model behavior and hardware together so savings aren't double-counted (one integrated
simulation re-billed end-to-end, per §9's one-pipeline rule — never a separately estimated
overlap deduction).

## 2. Payback honesty.
PACKAGE payback (hardware ÷ total savings incl. free behavior) ≠ ASSET payback (hardware ÷ the
hardware's OWN marginal savings). Always report the asset-alone payback for any purchase; never
credit free behavior savings to hardware. (We mislabeled a battery as "5.4-yr" when it was
~10 yr alone.)

## 3. Keep figures consistent across the whole document.
When a rigorous simulation supersedes an early estimate, replace EVERY instance — headline,
cards, findings, packages, methodology. (We left an early "$1,939/yr battery" in one finding
after the sim said $1,669.) After any figure change, grep the report for the old number.
GLOSSARY.md is pinned positively, not by blocklist: every figure it states with an artifact or
token behind it has a pin in `analysis/test_report_consistency.py`'s
`case_glossary_figures_match_the_artifacts_that_derive_them`, so a figure added there gets a
pin (or a line in that case's unpinnable list) in the same change (issue #216).

## 4. Privacy is non-negotiable and verified, not assumed.
- All raw PII (Green Button CSVs, bill PDFs, solar-monitoring exports) lives in `private/`,
  gitignored, never pushed. Public repo gets only de-identified aggregates.
- **Mechanical enforcement exists — enable it before your first commit:**
  `git config core.hooksPath .githooks` turns on a gitleaks pre-commit gate that blocks
  commits containing secrets or account data (it refuses to commit if gitleaks isn't
  installed). Rules chain: gitleaks defaults → committed `.gitleaks.toml` (generic SDGE
  account-format patterns) → `private/pii-rules.toml` (person-specific patterns: name,
  address, actual account/meter numbers — local-only, gitignored, NEVER commit it; it
  contains the very values it guards). CI re-scans full history on every push with the
  committed rules only — it cannot check person-specific patterns, so the local hook is
  the real gate.
- The hook screens staged changes; for anything it can't see (filenames, images, PDFs),
  still eyeball push-bound files for: name, street address, account/meter/RIN numbers,
  email, phone, exact coordinates, utility/solar/PVOutput account IDs, API keys.
  (We twice nearly leaked a name/meter number.)
- **Intake privacy tiers are binding:** every DATA-SOURCES-CHEATSHEET.md field is tagged
  public-ok / private-only / secret — no private-only or secret answer may ever be written
  into any committed artifact (report, data/, scripts, README, commit messages); private-only
  values live in gitignored private/household.yaml, secrets ONLY in gitignored .env (never
  household.yaml).
- Never type the user's password or enter credentials. The user logs in; you drive.
- git history is permanent — if PII is ever committed, recommend delete+recreate over scrubbing.
- **Never delete `.env`, in this checkout or any worktree, for any reason — not as
  "cleanup," not because a copy already exists elsewhere.**
  Copy-in is the only sanctioned operation; there is no sanctioned `rm`. On
  2026-08-02, two independent subagents each invented their own unrequested `rm -f`
  "cleanup" step while following the copy instructions above and deleted the live
  credential files from the main checkout — one was recoverable from a worktree's
  stale copy, one (an untracked `.env.backup`) was not. If a stray copy genuinely
  needs removing, stop and ask; do not act on that judgment call unsupervised.

## 5. Commits actually land — verify, don't assume.
The parent commits and pushes small logical milestones after independent checks, frequently
as work progresses. Do not hold all changes for one final commit. Subagents never commit.
Use the authorization already given in the current task; do not ask again at each milestone.
A branch push does not authorize publication or merge. All §9 publication gates still apply
before a report ships or a merge occurs, together with applicable tests, coverage, and review.

The GitHub web UI can silently fail if you navigate away before the commit POST completes.
After every commit, re-read the repo/commit list and confirm it's there before moving on.
(We had four commits silently fail this way.)
After a push, check that the remote branch contains the intended commit.

## 6. Browser hygiene.
- Single clicks; double-clicks caused a duplicate-request error on the bill PDF endpoint.
- Multiple Chrome windows: confirm which one holds the logged-in session before acting.
- Bulk file downloads that trigger native OS "Save As" dialogs can't be automated — have the
  user download, or read the content in-browser instead.

## 7. Solar is not Enphase-specific.
This project pulled Enphase Enlighten data, but the method is monitoring-agnostic: SolarEdge,
Tesla, SMA, Fronius, PVOutput, etc. all expose production feeds. Describe the DATA needed
(gross hourly/daily production, system size, metering config), not one vendor's menu.

## 8. Scope discipline, and use subagents wherever possible.
Ask clarifying questions when an unresolved ambiguity affects scope or correctness. Use
existing project evidence and current user instructions first. Keep a task list. Verify
programmatically. Do not expand scope silently.
Close an issue only when evidence addresses every acceptance criterion. State any unmet
criterion or limit before claiming completion.

**Default to delegating.** Any unit of work that can be stated as a self-contained brief —
an analysis, a script, a fix, an audit, a doc pass — should go to a subagent rather than be
done inline. Reserve inline work for deciding *what* to delegate, verifying what comes back,
and talking to the user. This is not about speed: a subagent that reads the files itself and
reports a conclusion keeps the main thread's attention on judgment, which is where the
mistakes in this project have actually happened.

Rules that make delegation work here, each learned by it failing:

- **Disjoint file ownership.** Parallel agents must own non-overlapping files, named
  explicitly in the brief ("you own EXACTLY these two files"). Two agents editing one file
  produce a mid-edit tree where a third agent's test run fails for reasons unrelated to its
  own work.
- **Give every agent a scope box** — the exact files and acceptance criteria in bounds — and
  tell it to stop and report rather than touch anything outside it. Agents are otherwise
  helpful in exactly the way that causes drift.
- **Never let a subagent commit.** They leave changes in the working tree; the parent reads
  the diff, verifies, and commits. A commit is a claim about verified state, and the agent
  cannot verify its own claim.
- **Verify independently, do not accept the report.** Re-run the assertions yourself with
  your own commands. Subagent reports here have been accurate about what was done and
  occasionally wrong about what it means — a summary saying "26/26 pass, artifact
  byte-identical" is a starting point for checking, not a substitute.
- **Make byte-identity a stated constraint.** Any agent touching a generator gets: "the
  committed artifact must regenerate byte-identically; prove it with cmp." That single line
  catches most accidental behavior changes.
- **Have agents sweep, not patch.** When a defect is found at one site, instruct the agent to
  find every other instance of the same shape rather than fixing the named one. Three review
  rounds were spent on the same defect appearing at three different exits.
- **Adversarial passes stay adversarial.** Use subagents for an independent verification pass
  over the math before presenting, and for the review loops. The parent classifies each
  finding as in or out of scope and reports that classification to the user *before* any fix
  is applied — never fix silently.
- **Isolate issue work in a git worktree** (never `worktrees/` inside the repo), with its own
  venv and private data staged per the clean-room procedure, so a branch cannot disturb the
  main checkout.

## 8b. Adversarial review protocol (issue #321: four rounds returned 13, 11, 14, 16 findings).
Open-ended rounds do not converge: each one reads deeper and finds more. Run every review
round to this protocol.
- **Materiality bar, set before the round.** MUST FIX: a published conclusion reverses or
  loses its support; a published sentence or figure is false for this household; a headline
  figure moves by more than $50/yr or 0.5 payback years; any privacy fault. Everything else
  (other-household robustness, corrupt-record handling, test gaps with no wrong figure today,
  wording that is weak but true) goes to a backlog issue with its evidence. The reviewer
  states, per finding, which bar clause it meets and the size of the effect.
- **Stop rule.** The rounds end when a round returns no confirmed finding above the bar.
  Say so in the pull request, with the reviewed commit.
- **Frozen scope.** A round reviews a stated commit range against stated criteria. "Anything
  else you can find" is a separate, planned audit, never a rider on a fix review.
- **One model audit per model, on a plan.** Gas billing, the load-shift model, dispatch
  inputs, the billing engine, and each study get one design review each, with hand
  counterexamples, instead of being discovered through later diffs.
- **Fix by class.** For each confirmed finding, name the rule it breaks, search the whole
  tree for that rule, and add a check whose inventory comes from a SCAN of the tree, not
  from a hand list. A fix at the named site alone is not a fix.
- **Small units.** Review one generator change before the page and documents follow it.
- **Runnable evidence.** The reviewer gets the public synthetic fixtures and may run the
  public suites in a scratch copy, so a claim arrives with a reproduction.
- **Final pass: deeper reasoning and a second model family.** The last round before a merge
  runs the usual reviewer at its highest reasoning setting AND a second reviewer from a
  different model family, on the same commit, scope and bar (owner decision, 2026-12-03).
  Merge and de-duplicate the findings; a finding only one reviewer raises still gets a
  check. The second reviewer receives tracked public files only, never `private/`.
  State both reviewers' settings with the reviewed commit.
- **Dispositions follow verification.** Record "fixed" on the issue only after a reviewer
  (not the fixing agent, not the parent) confirms it on the commit that contains the fix.

## 9. Pre-publication gates — run ALL of these before any report ships.
Round-three review found every one of these violated. Check them mechanically, not by memory:
- **Artifact–prose diff:** every figure in the report must match the committed data artifacts
  (data/*.json, *.csv). When prose is re-based, REGENERATE the artifacts — a stale
  package_results.json kept publishing a retired 5.4-yr payback long after the prose fixed it.
- **Code-implements-its-docs:** check each model's docstring against its code and tariff.
  The earlier NBC correction removed monthly energy netting (−$208/yr in that model).
  The canonical engine now uses positive physical interval net for NEM-ST NBC.
  Keep physical exports separate from credited exports. The reconciliation owner compares
  the 15-minute basis against printed NBC quantities; it does not prove exact utility
  interval mapping or rounding mechanics. See TECHNICAL.md's NBC basis and
  data/nbc_bill_reconciliation.json. NBT proxies retain a separate gross-import assumption.
- **One rate vintage per projection:** never subtract current-rate model deltas from
  prior-year actual bills to project a future bill — that mixes tariff vintages. Project on
  one basis (the current-rate model), label it "at constant current rates," and note that the
  audited statement year was billed at each period's own rates.
- **A script per headline number:** every headline figure needs a committed script that
  reproduces it (our lifetime-payback date initially had none → analysis/lifetime_payback.py).
- **Confidence labels:** precision must match evidence density. Tag thin-evidence sections
  visibly: measured (meters/bills/multi-source), modeled (validated model, current rates),
  estimated (scaled history, single events, sampled days). One cleaning event, four CAISO
  days, and a rate-index extrapolation must not read with the same authority as a year of
  15-minute data.
- **One canonical rates module:** all analysis scripts import rate constants and the
  billing engine from a single module (analysis/rates.py, bill-derived). Two scripts with
  independently declared rates WILL drift (ours disagreed by $209/yr on the same house —
  rate-table vs bill-derived values). Legacy cross-plan ranking may keep table rates, labeled.
- **Every committed artifact regenerable by its committed script:** run the script, diff its
  output against the committed JSON/CSV. A truncated script that can't reproduce its own
  artifact (ours imported json and never wrote it) fails this gate.
- **One pipeline per package figure:** composite results (behavior + hardware) come from a
  single integrated simulation re-billed end-to-end, never by adding numbers from different
  models and subtracting an overlap estimated in a third.
- **Process narrative stays out of the report:** the report presents data → analysis →
  conclusions only. Corrections, superseded drafts, and "we fixed X" belong in commits/PRs,
  never in the published document.
  **The report is a snapshot of the current dataset, not a changelog of the analysis.**
  It states what the data shows now. It never compares a figure to an earlier version of
  itself, explains why a number moved between revisions, or refers to superseded work.
  Ban these constructions in report prose: "X% below the earlier N-day estimate", "carried
  from the retired ... workpaper", "supersedes the previous ...", "originally we ...",
  "this replaces ...", "the legacy ... is kept for reference". If a figure changed because
  the method improved, publish the new figure and the reason it is right — a reader who
  never saw the old one must not be able to tell there was an old one. Method lineage,
  retired scripts, and correction history live in TECHNICAL.md, commit messages, and
  CLAUDE.md. Two things that are NOT process narrative and must stay: evidence labels
  about the CURRENT data ("estimated · 28 days sampled", "not artifact-backed"), and
  reconciliations between two live methods run on the same data ("the netting methods
  agree to 0.3%"), which §0 requires.

## 10. Report design & navigation requirements (index.html — keep on every regeneration).
Full requirements: REPORT-REQUIREMENTS.md, same section number. Read it completely before editing `index.html`
or `report-template.html`, or regenerating the report.

## 11. Production-provenance note (REQUIRED in every regeneration).
Full requirements: REPORT-REQUIREMENTS.md, same section number. Read it completely before any regeneration.

## Repo map (what's public vs private)
- Public: `index.html`, `report-template.html`, `README.md`, `TECHNICAL.md`, `AGENTS.md`, `CLAUDE.md`, `REPORT-REQUIREMENTS.md`,
  `reusable-prompt.md`, `DATA-SOURCES-CHEATSHEET.md`, `household.example.yaml` (placeholders
  only — the filled copy lives at `private/household.yaml`), `requirements.txt`,
  `data/` (de-identified), `analysis/` (scripts), `research/`.
- Private (gitignored): `private/` — raw Green Button, bill PDFs, monitoring exports, as-run
  scripts with personal headers. Exception: `private/README.md` is committed as a placeholder
  documenting what's withheld.


## 12. README structure requirements (keep on every regeneration).
Full requirements: REPORT-REQUIREMENTS.md, same section number. Read it completely before editing `README.md`.

## 13. Self-preservation (this file).
Any future edit of CLAUDE.md must keep: the "Commands" section at the top (hook setup,
venv/requirements.txt, the private/verify sandbox pattern, the regeneration gate, gitleaks
scan invocations), the mechanical-enforcement text in section 4, and the reference to the
committed requirements.txt (pandas, numpy, pyyaml, pdfplumber, openpyxl, scipy — the last
added for issue #13's perfect-foresight LP solver, `scipy.optimize.linprog`/HiGHS). These
encode the working developer setup;
dropping them in a regeneration silently breaks the privacy gate and the reproduction path.

## 14. Exploratory portable solar and storage study

`analysis/portable_solar_storage.py` owns only `data/portable_solar_storage.json`.
The household owns no battery; Powerwall and portable-storage cases are hypothetical.
Hardware deltas use the post-free-fix baseline at frozen June 2026 rates. They exclude
the free-behavior saving. See TECHNICAL.md §3.32 and
[`research/sb868-portable-solar-storage.md`](research/sb868-portable-solar-storage.md)
for methods, limitations, and equipment/legal evidence. These exploratory cases do not
establish grid-parallel eligibility, circuit coverage, or a purchase recommendation.

Run the synthetic suite from the repository root. It needs no private intake:

```bash
./.venv/bin/python analysis/test_portable_solar_storage.py
```

For real reproduction, first stage `private/household.yaml` and the meter/SAM inputs
under `private/verify`. Keep all raw sources inside `private/`. From the repository root:

```bash
cd private/verify
test -f usage.csv && test -f samA.csv && test -f samB.csv
../../.venv/bin/python ../../analysis/portable_solar_storage.py
git diff --exit-code -- ../../data/portable_solar_storage.json
```

The generator fails closed without staged inputs or production reconciliation.
The census checks exclusive ownership and real-artifact reproduction. CI runs the
synthetic study builder, physics, billing, and economics cases. Household input loading
and artifact byte reproduction remain local-only. The coverage gate includes both
the suite and the real generator; its 90% floor and privacy exclusions still apply.
