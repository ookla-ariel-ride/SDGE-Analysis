# Report requirements

Moved verbatim from CLAUDE.md sections 10 to 12 on 2026-11-07. Section numbers are kept.

## 10. Report design & navigation requirements (index.html — keep on every regeneration).
Start from `report-template.html` — it implements everything below plus the chart scaffolds,
confidence pills, and provenance slot; replace {{TOKENS}} with script-produced values only.
Single self-contained file, vanilla CSS/JS; CDN allowed only for Chart.js (pinned with SRI
integrity hash) and Google Fonts (Space Grotesk display / Source Serif 4 body / IBM Plex
Mono data — with system fallbacks).

**Design system ("Solar ledger") — do not revert to the old dark-slate/emerald look:**
- Light default on warm-white paper (#FBFAF7/#1A2332 ink); dark variant via
  `[data-theme="dark"]` tokens, user-toggleable (◐ button, localStorage-persisted, honors
  prefers-color-scheme on first visit; charts read colors from CSS vars so toggle reloads).
- SEMANTIC TOU palette, used consistently everywhere (CSS tokens → chart palette via JS):
  on-peak #BF3B2B · off-peak #C98A3D · super-off-peak #2E7D6B · solar #E9B62F. A period's
  color is the same in the day-band, every chart series, tables, and the price map.
- **Sanctioned second use — ranking scale (issue #199):** the same three tokens (excluding
  solar) also serve as a good/neutral/bad ranking scale wherever a component ranks options
  rather than labels a TOU period: sop-green = wins/best, off-peak-amber = tie/middle or
  trails-in-one-column, on-peak-red = trails/worst. This is sanctioned reuse, stated once
  here rather than forbidden, for one reason: one palette, and the reader already learned
  from the day-band which color means expensive. Every ranking component uses it this way,
  and a new one joins the list rather than inventing a fourth color:
  - `tr.win`, `tr.tie-win`, `tr.tie`, `tr.s3-tie` — sop-green (wins or ties)
  - `tr.trails-win`, `tr.trails-tie` — off-peak-amber (trails in one column only)
  - `tr.trails`, `tr.s3-trails` — on-peak-red (trails outright)
  - `.pill.g` / `.pill.y` / `.pill.r` — the same measured/modeled/estimated confidence scale
    as the "Evidence pills" bullet below, not a TOU label
  `report-template.html` carries all of the above; a given household's `index.html` renders
  only the classes its own data triggers (a household with no tied or trailing plan emits
  none of the tie or trails row classes above) — that is a data difference, not a drift
  between the files.
  Dark-theme tokens carry both meanings automatically: ranking components reference the same
  `--sop`/`--offpeak`/`--onpeak` custom properties as the TOU day-band, so redefining a token
  under `[data-theme="dark"]` changes both roles together with no separate dark rule needed.
- Signature element: the DAY-BAND — pure-CSS 24-h TOU strip (segments at the tariff's TOU
  boundaries — 0-6-10-14-16-21 for this household's EV-TOU-5) with tick marks and prices,
  full-width under the header; keep it on every regeneration.
- Every time-axis chart shades the on-peak window (4-9pm on this tariff) via the
  `onpeakBand` Chart.js plugin.
- Evidence pills are mono uppercase stamps, color-coded measured=sop-green /
  modeled=off-peak-amber / estimated=on-peak-red.
- All numerals in IBM Plex Mono with tabular-nums (cards, tables, pills).
- Header meta: the household / window / sources facts under the h1 render as the `.meta`
  ledger rows (mono uppercase `.meta-k` labels + `.meta-v` values, hairline rules,
  single-column on mobile) — never as a run-on `.sub` paragraph.

**Basic/advanced tier structure (keep on every regeneration):**
- BASIC tier (always visible) = header + .meta ledger + day-band + Bottom line (§0) +
  §1–§7 (including the four §5 charts: #hourly #battery #monthly #periods) + the
  "What to do Monday" appendix (id="s15"), which sits directly AFTER §7's section.
  The basic tier carries the decision narrative and the majority of the charts.
- ADVANCED tier = §8–§14 only — the audit trail (array upgrades, deep dives sec9, bills,
  lifetime payback, cleaning sec12, carbon sec13, methodology) — wrapped in ONE native
  `<details id="advanced" class="advanced">`, CLOSED by default (no persistence, no
  position:sticky). Its <summary> is a loud full-width section divider: mono uppercase
  eyebrow "ADVANCED ANALYSIS" + display-font headline "The full evidence" + inventory
  line "7 sections · methods, source records, and stated evidence limits" + a ▸ affordance that rotates 90° when open (details[open]); hairline
  top/bottom rules like .meta rows; :focus-visible outline; cursor:pointer.
- REQUIRED mitigations (all four, wired in JS; verify on every regeneration):
  1. Every deep link into the tier auto-opens it — on load-with-hash AND hashchange —
     before scrolling (openHashTarget opens #advanced first, then any closed inner
     details, then re-scrolls).
  2. Nav pills whose targets sit inside the tier (the Audit-group pills s9–s14 and the
     Array-upgrades pill s8 in Evidence) dim to ~55% opacity while it is closed
     (nav.tier-closed class, driven by the details' native toggle event) but still
     navigate — hash navigation goes through openHashTarget, which opens the tier.
     Verdict-group pills never dim.
  3. EVERY canvas inside the tier lazy-inits on first reveal — a Chart.js canvas built
     while an ancestor <details> is closed measures 0x0 and never recovers. This is a
     generic registry (`lazyChart(id, build)` + `runLazyCharts()`), never a special case
     for one canvas: it walks each canvas's own <details> ancestors, is re-run on every
     details toggle, on deep-link opens (openHashTarget) and before printing
     (openForPrint), and guards double init. Adding a chart to a collapsed section must
     need no new wiring beyond one lazyChart() call. The four §5 basic-tier charts sit
     outside any <details> and keep initializing on load.
  4. Printing force-opens the tier and all inner details via a beforeprint listener
     (plus a matchMedia('print') change fallback) so print always emits the full
     report — CSS alone cannot open a details element.

**Formatting & navigation mechanics (implemented in the template — keep ALL of these):**
- Skip-link ("Skip to the bottom line") as the first element in <body>.
- "⌂ Top" home pill leads the Verdict nav group (href="#top", id="top" on the h1) — readers
  can always return to the full report from any section.
- Reading-progress hairline inside the sticky nav (passive rAF scroll handler — the
  no-scroll-listener rule applies to the scroll-SPY, which stays IntersectionObserver).
- Nav compacts after the reader passes §1 (only eyebrows + active pill + home pill remain;
  hover/focus-within expands) — reuses the existing #s2 observer.
- "▾ collapse audit" control in the Audit nav group toggles the three <details> sections.
- Hover-revealed # copy-links on every h2/h3 with an id — give h3s ids when adding them.
- Tables become their own horizontal scroll containers at ≤800px — never page-level
  horizontal scroll.
- .rec/.note boxes carry mono eyebrow labels (Verdict/Caveat defaults; override with
  data-label="..."); print adds break-inside:avoid on .chartbox/table/.rec/.note/.pkg.

**Content formatting rules (apply during every prose regeneration):**
- Every prose pass over the report (and README) ends with a de-AI-writing edit — in
  Claude Code, invoke the humanizer skill (https://github.com/blader/humanizer); elsewhere
  apply its source checklist manually
  (Wikipedia's "Signs of AI writing": https://en.wikipedia.org/wiki/Wikipedia:Signs_of_AI_writing):
  no inflated symbolism, no promotional language, no rule-of-three padding, no negative
  parallelisms ("not just X, but Y"), no filler transitions, no em-dash overuse. The
  report reads like a careful homeowner's engineering notebook, not marketing copy.
  Calibration: the report's structural em dashes (day-band labels, table cells, meta
  rows, heading verdicts) are the design language and stay; the rule targets running
  prose. See TECHNICAL.md §8 for the full LLM configuration.
- No paragraph over ~800 characters. Use connected paragraphs with one main claim each.
  Use .finding with table.evidence when a source/value/agreement comparison helps the reader.
  Keep methods in named supporting details within their section. Preserve every unique fact,
  citation, number, and material condition. Collapse does not replace a plain-language edit.
- **BASIC-tier density cap (issue #68):** every finding's FIRST claim sentence — a
  `.finding .claim`, a `.verdict` line or `<summary>` `.teaser`, or, absent a separate claim
  ahead of it, a `.small`/`.note` methodology block's own opening sentence — must state the
  plain-language conclusion in **35 words or fewer up to its first sentence-ending period**
  (a period followed by a space or the tag's end; ignore periods glued to digits, as in
  `$264.10` or `91.5%` — a human reader skips those too), with **at most one parenthetical
  or em-dash aside** before that break. Formula names, derivative/elasticity mechanics,
  confound explanations, and multi-term decomposition arithmetic move AFTER the lead: into
  connected explanatory sentences after the lead, a clearly named supporting detail, or a
  "see TECHNICAL.md §N" pointer. Supporting paragraphs still need plain language and short
  sentences. A collapsed block must not hide a condition needed to assess the conclusion.
  Checkable by inspection: count words to the first real sentence break and count asides
  before it; if either cap is blown on a LEAD sentence, split it and move the excess after
  the break. Governs ONLY the basic tier (§0–§7, "What to do Monday"); the ADVANCED tier
  (§8–§14) and TECHNICAL.md are exempt, since that audience reads for the full derivation on
  purpose. No figure, evidence pill, or artifact citation may be deleted to hit the cap —
  move it after the break, never drop it.
- Every h2 section opens with a one-line conclusion, and carries it exactly one of three
  ways: (a) the verdict written into the heading itself ({{S11_VERDICT_SHORT}});
  (b) for the three collapsible sections
  (§9, §12, §13), the `<span class="teaser">` inside their `<summary>`; (c) everywhere
  else, a `<p class="verdict">` directly after the h2. Keep the §4 and §8 headings short;
  their adjacent verdict paragraphs use {{S4_VERDICT_SHORT}} and {{S8_VERDICT_SHORT}}.
  The `#balcony-solar` verdict paragraph uses {{BALCONY_VERDICT}}.
  Start with one clear conclusion.
  Follow it with connected explanatory sentences when needed; the label "In one sentence:"
  is optional and must not describe a multi-sentence verdict.
  Every (c) paragraph is token-owned, using the tokens named above or the applicable
  {{S0_VERDICT}} … {{S15_VERDICT}} token. The token supplies the whole paragraph including
  every sigil and unit, and index.html must carry it verbatim
  (as rendered — token values are HTML-escaped on the way in). Never give one section two of
  these; a section with none is a bug.
- Every "§N" reference in prose is a real <a href="#sN"> link.
- Chart.js titles stay terse; the narrative conclusion goes in a .small caption below the
  .chartbox — never crammed into the chart title.

- Print stylesheet hides nav/toggle buttons. Sticky TOC in three labeled
groups — Verdict (Bottom line, Plans, Battery×plan, Packages, Do Monday), Evidence (Data,
System, Usage, Battery HW, Array upgrades), Audit (Deep dives, Bills, Payback, Cleaning,
Carbon/NEM, Methodology) — with uppercase eyebrow labels and compact pills. Scroll-spy via ONE
IntersectionObserver on h2s (no scroll listeners); active pill in --acc. h2
scroll-margin-top ≥ nav height; smooth scrolling gated by prefers-reduced-motion. The three
heaviest audit sections (Deep dives, Cleaning, Carbon/NEM) are native <details>/<summary>
and remain OPEN by default WITHIN the advanced tier (closed-by-default inner sections made
readers think the content was missing); the advanced tier itself is the single intentional
closed-by-default boundary, made discoverable by the loud divider summary — which is why the
closed-by-default lesson does not apply to it. Summary = h2 + one-line conclusion teaser;
hashchange/load JS opens a collapsed section (and the tier around it) before jumping; charts
inside collapsed sections lazy-init on first open.
Quiet back-to-top button (appears after §1, aria-label). Mobile ≤800px: grouped TOC ≤ ~2 rows
(horizontal scroll). Keyboard :focus-visible on pills/summaries. Page must degrade cleanly
with JS disabled.

## 11. Production-provenance note (REQUIRED in every regeneration).
index.html §Methodology's closing small-print paragraphs must end with the provenance note,
and README.md must carry the equivalent blockquote immediately before the
report-description paragraph.

THE NOTE IS ONE NEUTRAL STATEMENT. It names NO tool, vendor, product or model. It does not
credit software for the work, and it has no separate "original analysis" or "this revision"
credit lines. With every clause true, it reads:

"How this report was produced: the analysis, report, and supporting documents were produced
with AI assistance under the owner's direction. The data, methods, and conclusions went
through independent and adversarial review, and the analysis was re-worked to incorporate
the findings."

EACH CLAUSE IS PUBLISHED ONLY IF IT IS TRUE FOR THAT HOUSEHOLD'S RUN. The statement makes
up to four claims: AI assistance, an independent review, an adversarial review, and a
re-work that incorporated the review findings. Publishing a clause for a run where it did
not happen is a false provenance claim, and §0 forbids it as squarely as it forbids an
unsupported figure (issue #135).

- No AI assistance: the first sentence says that the work was produced under the owner's
  direction, without AI assistance.
- Only one kind of review: the note names that one and says that the other has not been
  performed.
- No re-work after a review: the note says that the analysis has not been re-worked to
  incorporate the findings.
- NO review at all, the normal case for a reproduction: the note says so plainly, "No
  independent or adversarial review of this report has been performed." It carries no
  review clause and no re-work clause.

THE FACTS ARE DATA, AND THEY ARE BOOLEANS. The statement is the `PROVENANCE_STATEMENT`
token. `analysis/report_tokens.py` builds it from four required true-or-false answers in the
`provenance` block of `private/household.yaml` (public-ok): `ai_assisted`,
`independent_review_performed`, `adversarial_review_performed`, `reworked_after_review`.
Two optional answers narrow a claim to part of its scope: `ai_assisted_in_part` (the note
says "parts of the analysis, report, and supporting documents") and
`review_covered_part_only` (the note says "Part of the data, methods, and conclusions").
An absent optional answer counts as false, so a required answer is true only when its
whole scope is true.
The fields state what happened. They hold no tool name. The render fails closed: it
refuses any answer that is not a YAML boolean (the shipped placeholder, a quoted word, a
name, null), and it refuses `reworked_after_review: true` or `review_covered_part_only: true`
beside two review answers that are false, and `ai_assisted_in_part: true` beside
`ai_assisted: true`. Anyone who reproduces this analysis states their own facts.

`analysis/generate_report.py` does not read those answers. A run of that script is a new
page, so it writes its own statement, which names no provider and no model and says that
no independent or adversarial review of this specific run has been performed. It never
emits review-claim text under any circumstance. Filling report-template.html by hand
instead? Write the statement yourself from the same facts, with the wording above.

Never drop the note. Never reword it into something that says less about how the document
was produced, and never add a claim of what a review covered (a commit, a build stamp, the
final page) unless a recorded review supports it. A review during production is not a
review of every later change to the page.

THIS IS A DISCLOSURE RULE, NOT A BAN ON TOOL NAMES. Operating instructions may name a tool
that they address (CLAUDE.md, AGENTS.md, reusable-prompt.md), and method text may name a
tool that is its subject (a monitoring vendor, the LLM provider adapters). What may not
appear in the report, README.md, TECHNICAL.md, GLOSSARY.md or a committed artifact is
credit of the form "<named tool or model> generated, reviewed, revised or found ...".

## 12. README structure requirements (keep on every regeneration).
README.md must retain: (a) a "Companion documents" block immediately after the provenance
blockquote (§11: the same neutral statement as the report, no tool or model name), linking TECHNICAL.md, GLOSSARY.md, DATA-SOURCES-CHEATSHEET.md, and
reusable-prompt.md with one-line descriptions; (b) a "Reproduce this for your own home -
start here" section (blank-slate clone commands, cheatsheet data-gathering, personal
private/pii-rules.toml setup, AI route vs manual route, the S9 validation gates, then
publish); (c) a privacy note describing the MECHANICAL enforcement (pre-commit hook via
core.hooksPath .githooks, CI gitleaks workflow, local-only private/pii-rules.toml) - never
manual grepping alone; (d) a "Refreshing this analysis" flow reflecting the current
pipeline (rates.py as single source of truth -> pipeline scripts -> regeneration
diff-check -> report-template.html), never the retired analyze.py/D-block flow.
