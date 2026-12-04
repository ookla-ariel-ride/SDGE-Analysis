#!/usr/bin/env python3
"""Guards for the legacy cross-plan ranking pair, analyze_norelief.py and analyze.py.

Both scripts run at import and read usage.csv, so this suite never imports them. It
builds a throwaway repo-shaped root with a synthetic 365-day usage.csv and runs each
script there as a subprocess. The synthetic year is zero everywhere except 12
intervals, so every expected dollar below is paper arithmetic on the published
6/1/2026 rate tables in research/rates-reference.md. No expectation is read from the
scripts or from data/plan_results.csv.

THE FIXTURE (all dates are non-holiday Wednesdays; kWh per 15-minute interval)
  A  2026-08-12 17:00  import 4            summer, on-peak
  B  2026-08-12 12:00  import 1, export 3  summer, super-off-peak (2-period: off)
  E  2026-09-09 02:00..02:45  import 100 x 4 = 400   summer, super-off-peak
  C  2026-01-14 02:00..03:00  import 100 x 5 = 500   winter, super-off-peak
  D  2026-02-11 12:00  export 5            winter, super-off-peak
  Imports total 905 kWh; exports total 8 kWh.

THE PAPER BILL
  NBC = 0.01515 - 0.00007 + 0.00591 = 0.02099. An export earns (rate - NBC).
  Fixed = 0.79343 x 365 = 289.60195.

  EV-TOU-5, CEA generation, no relief credit (rate = UDC + 0.00591 + 0.02828 + CEA):
    summer on 0.86814; summer sop 0.12494; winter sop 0.12720
    A  4 x 0.86814                        =   3.47256
    B  1 x 0.12494 - 3 x 0.10395          =  -0.18691
    E  400 x 0.12494                      =  49.97600
    C  500 x 0.12720                      =  63.60000
    D  -5 x 0.10621                       =  -0.53105
    energy 116.33060; no baseline credit; total 405.93255
    (If the code netted interval B first, B = -2 x 0.10395 = -0.20790 and the
     energy sum is 116.30961. The expected 116.33 separates the two methods.)

  TOU-DR1, CEA generation, no relief credit:
    summer on 0.91764; summer sop 0.41281; winter sop 0.41505
    A 3.67056; B 0.41281 - 3 x 0.39182 = -0.76265; E 165.12400; C 207.52500;
    D -5 x 0.39406 = -1.97030; energy 373.58661
    Baseline credit, -0.10663 per kWh on the positive calendar-month net, capped at
    130% of the COASTAL basic allowance (summer 9.0, winter 9.2 kWh/day):
      Aug 2025  net 2 (4 + 1 - 3), cap 1.3 x 9.0 x 31 = 362.70  ->   2.00 kWh
      Sep 2025  net 400,           cap 1.3 x 9.0 x 30 = 351.00  -> 351.00 kWh
      Jan 2026  net 500,           cap 1.3 x 9.2 x 31 = 370.76  -> 370.76 kWh
      Feb 2026  net -5                                           ->   0 kWh
      723.76 kWh x -0.10663 = -77.1745288
    total 373.58661 - 77.1745288 + 289.60195 = 586.0140312
    (Inland allowances 10.4/9.6 give Sep 400.00 and Jan 386.88 kWh: credit -84.12.)

  TOU-DR2, SDG&E bundled (rate = UDC + 0.00591 + EECC; two periods, on 4pm-9pm):
    summer on 0.68907; summer off 0.41773; winter off 0.47316
    A 2.75628; B 0.41773 - 3 x 0.39674 = -0.77249; E 167.09200; C 236.58000;
    D -5 x 0.45217 = -2.26085; energy 403.39494
    total 403.39494 - 77.1745288 + 289.60195 = 615.8223612

  TOU-DR1, CEA generation WITH the -0.03871 relief credit (analyze.py only):
    every rate falls 0.03871, on 905 import kWh and 8 export kWh:
    energy 373.58661 - 0.03871 x 897 = 338.86374
    total 338.86374 - 77.1745288 + 289.60195 = 551.2912912

THE NBC ALGEBRA (issue #321; two more one-cell years, EV-TOU-5 / CEA, no relief)
  Summer on-peak cell: r = 0.31711 + 0.00591 + 0.02828 + 0.51684 = 0.86814,
  n = 0.02099, r - n = 0.84715. The code prices a cell as I x r - E x (r - n).

  ONE_KWH   2026-08-12 17:00  import 1, no export anywhere in the year.
    energy 1 x 0.86814 = 0.86814 -> 0.87; total 0.86814 + 289.60195 = 290.47
    "Net at the full rate plus NBC on every imported kWh" gives
    1 x 0.86814 + 1 x 0.02099 = 0.88913 -> 0.89. The description is wrong.

  ONE_CELL  2026-08-12 17:00  import 100;  2026-08-13 17:00  export 40
    (two Wednesday/Thursday intervals of the same month and TOU period)
    code:                 100 x 0.86814 - 40 x 0.84715 = 86.814 - 33.886 = 52.928
    (I-E)(r-n) + I n:     60 x 0.84715 + 100 x 0.02099 = 50.829 + 2.099  = 52.928
    (I-E) r    + E n:     60 x 0.86814 +  40 x 0.02099 = 52.0884 + 0.8396 = 52.928
    WRONG (I-E) r + I n:  52.0884 + 2.099 = 54.1874, high by n (I-E) = 1.2594
    total 52.928 + 289.60195 = 342.52995 -> 342.53

Run from the repo root:  ./.venv/bin/python analysis/test_analyze_plans.py
"""
import ast
import csv
import datetime as dt
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import suite_runner  # noqa: E402
import rates as R  # noqa: E402  (slot scaffolding for the coverage check only)

ANALYSIS = pathlib.Path(__file__).resolve().parent
ROOT = ANALYSIS.parent
import model_window as MW  # noqa: E402  (the fixture moves with the model window)
WINDOW_START = MW.START
WINDOW_DAYS = 365

# (date, hour) -> (import kWh, export kWh)
FIXTURE = {
    (dt.date(2026, 8, 12), 17.0): (4.0, 0.0),
    (dt.date(2026, 8, 12), 12.0): (1.0, 3.0),
    (dt.date(2026, 2, 11), 12.0): (0.0, 5.0),
}
for _h in (2.0, 2.25, 2.5, 2.75):
    FIXTURE[(dt.date(2026, 9, 9), _h)] = (100.0, 0.0)
for _h in (2.0, 2.25, 2.5, 2.75, 3.0):
    FIXTURE[(dt.date(2026, 1, 14), _h)] = (100.0, 0.0)

# The two NBC-algebra years (module docstring, THE NBC ALGEBRA).
ONE_KWH = {(dt.date(2026, 8, 12), 17.0): (1.0, 0.0)}
ONE_CELL = {(dt.date(2026, 8, 12), 17.0): (100.0, 0.0),
            (dt.date(2026, 8, 13), 17.0): (0.0, 40.0)}

COASTAL_CREDIT = -77.17
INLAND_CREDIT = -84.12
TIERED = {"TOU-DR1", "TOU-DR2", "TOU-DR-P"}


def _write_usage(path, fixture=None):
    fixture = FIXTURE if fixture is None else fixture
    lines = ["synthetic header line"] * 13
    lines.append("Meter Number,Date,Start Time,Duration,Consumption,Generation,Net")
    placed = 0
    for i in range(WINDOW_DAYS):
        day = WINDOW_START + dt.timedelta(days=i)
        for h in R.expected_day_hours(day):
            imp, exp = fixture.get((day, h), (0.0, 0.0))
            placed += (day, h) in fixture
            hh, mm = int(h), int(round((h - int(h)) * 60))
            start = dt.time(hh, mm).strftime("%I:%M %p")
            lines.append(f'"0",{day.strftime("%m/%d/%Y")},{start},15,'
                         f'{imp:.2f},{exp:.2f},{imp - exp:.2f}')
    assert placed == len(fixture), placed
    assert fixture is not FIXTURE or placed == 12, placed
    path.write_text("\n".join(lines) + "\n")


_RUNS = {}


def _run(script, artifact, fixture=None, key=None):
    """Run one script in a throwaway root; return {(plan, provider): row}."""
    cache = (script, key)
    if cache not in _RUNS:
        with tempfile.TemporaryDirectory() as td:
            tmp = pathlib.Path(td)
            (tmp / "analysis").mkdir()
            (tmp / "data").mkdir()
            for f in ANALYSIS.glob("*.py"):
                shutil.copy(f, tmp / f.name)
            _write_usage(tmp / "usage.csv", fixture)
            r = subprocess.run([sys.executable, script], cwd=tmp,
                               capture_output=True, text=True, timeout=900)
            assert r.returncode == 0, (r.stderr or r.stdout)[-600:]
            with open(tmp / "data" / artifact, newline="") as fh:
                _RUNS[cache] = {(row["plan"], row["provider"]): row
                                for row in csv.DictReader(fh)}
    return _RUNS[cache]


def _norelief():
    return _run("analyze_norelief.py", "plan_results.csv")


def _money(row, key):
    return round(float(row[key]), 2)


def case_each_import_and_export_is_priced_separately():
    row = _norelief()[("EV-TOU-5", "CEA")]
    assert _money(row, "energy") == 116.33, row
    assert _money(row, "energy") != 116.31, "interval B was netted before pricing"
    assert _money(row, "baseline_credit") == 0.0, row
    assert _money(row, "fixed") == 289.6, row
    assert _money(row, "total") == 405.93, row
    return ("EV-TOU-5/CEA: 12 intervals price to $116.33 energy and $405.93 total, "
            "with import and export priced separately in interval B")


def case_baseline_credit_splits_at_130pct_of_the_coastal_allowance():
    row = _norelief()[("TOU-DR1", "CEA")]
    assert _money(row, "energy") == 373.59, row
    got = _money(row, "baseline_credit")
    assert got != INLAND_CREDIT, "the tier split uses the Inland allowance (10.4/9.6)"
    assert got == COASTAL_CREDIT, row
    assert _money(row, "total") == 586.01, row
    return ("TOU-DR1/CEA: credit -$77.17 on 2 + 351.00 + 370.76 kWh (Coastal 9.0/9.2), "
            "none for the net-export month; total $586.01")


def case_two_period_bundled_plan_matches_the_paper_bill():
    row = _norelief()[("TOU-DR2", "SDGE")]
    assert _money(row, "energy") == 403.39, row
    assert _money(row, "baseline_credit") == COASTAL_CREDIT, row
    assert _money(row, "total") == 615.82, row
    return "TOU-DR2/SDG&E bundled: $403.39 energy, -$77.17 credit, $615.82 total"


def case_only_the_three_tiered_plans_take_the_coastal_credit():
    rows = _norelief()
    assert len(rows) == 12, sorted(rows)
    for (plan, provider), row in rows.items():
        want = COASTAL_CREDIT if plan in TIERED else 0.0
        assert _money(row, "baseline_credit") == want, (plan, provider, row)
    return ("TOU-DR1, TOU-DR2 and TOU-DR-P take the Coastal credit under both "
            "providers; EV-TOU-5, EV-TOU-2 and TOU-ELEC take none")


def case_relief_variant_uses_the_same_coastal_allowance():
    rows = _run("analyze.py", "plan_results_relief.csv")
    row = rows[("TOU-DR1", "CEA")]
    assert _money(row, "energy") == 338.86, row
    assert _money(row, "baseline_credit") == COASTAL_CREDIT, row
    assert _money(row, "total") == 551.29, row
    for (plan, provider), r in rows.items():
        want = COASTAL_CREDIT if plan in TIERED else 0.0
        assert _money(r, "baseline_credit") == want, (plan, provider, r)
    return ("analyze.py TOU-DR1/CEA with the relief credit: $338.86 energy, "
            "-$77.17 Coastal credit, $551.29 total")


def case_one_imported_kwh_costs_the_full_rate_once():
    """ONE_KWH: one imported kWh and no export costs r, not r + NBC."""
    row = _run("analyze_norelief.py", "plan_results.csv", ONE_KWH, "one_kwh")[
        ("EV-TOU-5", "CEA")]
    assert _money(row, "energy") != 0.89, (
        "one imported kWh was charged the full rate AND a second NBC", row)
    assert _money(row, "energy") == 0.87, row
    assert _money(row, "total") == 290.47, row
    return ("one imported kWh, no export: $0.87 energy (0.86814), not the $0.89 "
            "that 'net at the full rate plus NBC on imports' implies")


def case_cell_cost_equals_both_correct_forms_and_not_the_double_count():
    """ONE_CELL: I = 100, E = 40 in one (month, period) cell. Every number below is
    typed from the module docstring's paper arithmetic, not computed from the code."""
    i_kwh, e_kwh, r, n = 100.0, 40.0, 0.86814, 0.02099
    paper = 52.928                                   # 86.814 - 33.886
    nbc_exclusive_net_plus_import_nbc = 50.829 + 2.099
    full_rate_net_plus_export_nbc = 52.0884 + 0.8396
    wrong_full_rate_net_plus_import_nbc = 52.0884 + 2.099
    assert abs(nbc_exclusive_net_plus_import_nbc - paper) < 1e-9
    assert abs(full_rate_net_plus_export_nbc - paper) < 1e-9
    assert abs((i_kwh - e_kwh) * (r - n) + i_kwh * n - paper) < 1e-9
    assert abs((i_kwh - e_kwh) * r + e_kwh * n - paper) < 1e-9
    assert abs(wrong_full_rate_net_plus_import_nbc - 54.1874) < 1e-9
    assert abs(wrong_full_rate_net_plus_import_nbc - paper - 1.2594) < 1e-9
    row = _run("analyze_norelief.py", "plan_results.csv", ONE_CELL, "one_cell")[
        ("EV-TOU-5", "CEA")]
    got = _money(row, "energy")
    assert got != round(wrong_full_rate_net_plus_import_nbc, 2), (
        "the cell was priced as net at the full rate plus NBC on imports", row)
    assert got == round(paper, 2) == 52.93, row
    assert _money(row, "total") == 342.53, row
    return ("one cell, 100 kWh in and 40 kWh out: $52.93 = (I-E)(r-n) + I*n = "
            "(I-E)r + E*n, and not the $54.19 of (I-E)r + I*n")


def case_docstrings_state_the_netting_identity_without_the_double_count():
    """Both scripts must carry the two correct readings and must not assert the
    double-counting one as an equivalence."""
    for script in ("analyze_norelief.py", "analyze.py"):
        tree = ast.parse((ANALYSIS / script).read_text())
        fn = next(node for node in tree.body
                  if isinstance(node, ast.FunctionDef) and node.name == "bill")
        doc = " ".join(ast.get_docstring(fn).split())
        assert "(I - E)*(r - n) + I*n" in doc, script
        assert "(I - E)*r + E*n" in doc, script
        assert "carry no PCIA term" in doc, script
        assert ("credited at the full rate, plus NBC on every import-channel"
                not in doc), f"{script} still states the double-counting form"
    return ("both bill() docstrings give (I-E)(r-n) + I*n and (I-E)r + E*n, and "
            "say the bundled rows carry no PCIA")


def _declared_baseline(script):
    for node in ast.parse((ANALYSIS / script).read_text()).body:
        if isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == "BASELINE" for t in node.targets):
            return ast.literal_eval(node.value)
    raise AssertionError(f"{script} declares no module-level BASELINE literal")


def case_declared_allowance_is_the_sourced_coastal_row():
    """The household is Coastal (the detailed bill; CLAUDE.md section 0). The
    sourced allowances live in research/rates-reference.md."""
    table = (ROOT / "research" / "rates-reference.md").read_text()
    rows = {}
    for line in table.splitlines():
        m = re.match(r"\|\s*\**(Coastal|Inland)[^|]*\|\s*\**([\d.]+)\**\s*\|\s*\**([\d.]+)\**\s*\|", line)
        if m:
            rows[m.group(1)] = {"S": float(m.group(2)), "W": float(m.group(3))}
    assert rows.get("Coastal") == {"S": 9.0, "W": 9.2}, rows
    assert rows.get("Inland") == {"S": 10.4, "W": 9.6}, rows
    for script in ("analyze_norelief.py", "analyze.py"):
        got = _declared_baseline(script)
        assert got != rows["Inland"], f"{script} declares the Inland allowance"
        assert got == rows["Coastal"], (script, got)
    return ("both scripts declare the Coastal basic allowance 9.0/9.2 kWh/day, the "
            "row research/rates-reference.md marks as this home")


CASES = [
    case_each_import_and_export_is_priced_separately,
    case_baseline_credit_splits_at_130pct_of_the_coastal_allowance,
    case_two_period_bundled_plan_matches_the_paper_bill,
    case_only_the_three_tiered_plans_take_the_coastal_credit,
    case_relief_variant_uses_the_same_coastal_allowance,
    case_one_imported_kwh_costs_the_full_rate_once,
    case_cell_cost_equals_both_correct_forms_and_not_the_double_count,
    case_docstrings_state_the_netting_identity_without_the_double_count,
    case_declared_allowance_is_the_sourced_coastal_row,
]


def main():
    ran = failures = 0
    for case in CASES:
        try:
            print(f"PASS  {case()}")
            ran += 1
        except suite_runner.CASE_FAILURES as e:  # noqa: BLE001
            suite_runner.report_case_failure(case, e)
            failures += 1
    print(f"\n{ran}/{len(CASES)} passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
