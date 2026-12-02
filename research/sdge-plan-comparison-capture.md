# SDG&E My Energy Center plan-comparison tool — captured output

Captured: Jul 24, 2026, from My Energy Center → Billing → Pricing Plans.
SDG&E's tool uses the last 12 months of billed usage priced at bundled SDG&E rates
(their disclaimer: CCA generation costs are proxied by SDG&E generation and "do not
reflect the actual CCA costs").

## Their verdict
"Your Best Plan" = **EV-TOU-5** (currently enrolled) — $4,519.65 est./yr.

## Full table ("View All (6)")

| Plan | Est. yearly cost | Est. annual savings vs current |
|---|---|---|
| EV-TOU-5 (current) | $4,519.65 | $0.00 |
| EV-TOU-2 | $5,464.92 | −$945.27 |
| DR-SES (legacy solar TOU) | $6,098.32 | −$1,578.67 |
| TOU-DR1 | $6,373.78 | −$1,854.13 |
| TOU-DR (grandfathered) | $6,491.35 | −$1,971.70 |
| TOU-DR2 | $6,621.44 | −$2,101.79 |

## Comparison with this analysis (SDG&E-bundled scenario)

"Our model" is the `SDGE` (bundled) row of `data/plan_results.csv`, written by
`analysis/analyze_norelief.py`. Δ is the model minus the tool, as a share of the tool.

| Plan | SDG&E tool | Our model | Δ |
|---|---|---|---|
| EV-TOU-5 | $4,519.65 | $4,575.58 | +1.24% |
| EV-TOU-2 | $5,464.92 | $5,536.82 | +1.32% |
| TOU-DR1 | $6,373.78 | $6,465.87 | +1.44% |
| TOU-DR2 | $6,621.44 | $6,720.42 | +1.49% |

Same ranking and same recommendation. The model is above the tool on every overlapping
plan, by 1.24% to 1.49%. The tool prices the last 12 months of billed usage; the model
prices the 365-day interval window (2025-07-24 to 2026-07-23) at 6/1/2026 table rates. The
cause of the difference is not determined.
Their tool omitted TOU-ELEC and TOU-DR-P; it cannot model CEA generation rates, the CEA
relief credit, behavior changes, or batteries.
