#!/usr/bin/env python3
"""Guards for the canonical TOU assignment in rates.py.

The holiday rule is confirmed against the bills by analysis/tou_audit.py, which
shows that dropping any one of the eight tariff holidays makes its own billing
period reconcile measurably worse. The risk is not that the rule is wrong, it is
that a caller quietly bypasses it: for a long time several scripts derived the
day type from `weekday() >= 5` alone and so priced weekday holidays as ordinary
weekdays. These cases pin the rule to the canonical entry point and assert that
no analysis module still contains a private copy of the window logic.

Run from the repo root:  ./.venv/bin/python analysis/test_rates.py
"""
import datetime as dt
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import suite_runner  # noqa: E402
import rates as R

ANALYSIS = pathlib.Path(__file__).resolve().parent
# Window-shape enforcement lives in test_scripts_runnable.py, which detects the
# TOU period LABELS via the AST and so catches vectorised rewrites that a text
# search misses. What remains here is the day-type half: a bare weekday test
# silently drops the holiday rule even when the windows themselves are canonical.
# The legacy cross-plan ranking pair keeps its own table rates and its own
# calendar by design (TECHNICAL.md 3.1/3.2); tou_audit deliberately models
# alternative day-type rules in order to score them against the bills.
EXEMPT = {"analyze.py", "analyze_norelief.py", "tou_audit.py", "test_tou_audit.py",
          "test_rates.py", "rates.py",
          # lifetime_payback._per_old models the PRE-2026 window structure on
          # purpose (no midday super-off-peak outside March/April), for a
          # historical blended rate. It takes (hour, month) and so cannot apply
          # the holiday rule; the resulting bias on a fallback blended $/kWh is
          # far below its own uncertainty.
          "lifetime_payback.py"}


def case_eight_tariff_holidays():
    got = R.holidays([2026])
    assert len(got) == 8, sorted(got)
    for d in (dt.date(2026, 1, 1), dt.date(2026, 7, 4), dt.date(2026, 11, 11),
              dt.date(2026, 12, 25), dt.date(2026, 2, 16), dt.date(2026, 5, 25),
              dt.date(2026, 9, 7), dt.date(2026, 11, 26)):
        assert d in got, d
    return "holidays() is the eight tariff holidays in research/rates-reference.md"


def case_sunday_holidays_add_an_observed_monday():
    """The documented shift rule: Sunday -> following Monday, Saturday -> no shift.

    Source: SDG&E's holiday-TOU page (see the holidays() docstring). Not yet
    bill-confirmed -- tou_audit's weekend_shift_evidence adjudicates it whenever a
    weekend holiday enters the audited corpus -- but the canonical calendar and the
    operational layers (PVOutput, observatory) must agree in the meantime.
    """
    got = R.holidays(range(2021, 2028))
    assert dt.date(2027, 7, 5) in got, "July 4 2027 is a Sunday; Monday is observed"
    assert dt.date(2027, 7, 4) in got, "the Sunday itself keeps weekend windows"
    assert dt.date(2023, 1, 2) in got, "New Year's 2023 fell on a Sunday"
    assert dt.date(2022, 12, 26) in got, "Christmas 2022 fell on a Sunday"
    assert dt.date(2021, 7, 5) in got, "July 4 2021 fell on a Sunday"
    # Saturday holidays do not shift, in either direction:
    assert dt.date(2026, 7, 3) not in got and dt.date(2026, 7, 6) not in got
    assert dt.date(2021, 12, 24) not in got, "Christmas 2021 (Sat) must not shift to Friday"
    assert dt.date(2023, 11, 10) not in got, "Veterans 2023 (Sat) must not shift to Friday"
    assert len(R.holidays([2027])) == 9, "2027 carries 8 holidays + 1 observed Monday"
    assert R.off_peak_day(dt.date(2027, 7, 5)), "the observed Monday takes weekend windows"
    return "Sunday holidays add an observed Monday; Saturday holidays never shift"


def case_off_peak_day_covers_weekends_and_holidays():
    assert R.off_peak_day(dt.date(2026, 4, 11))          # Saturday
    assert R.off_peak_day(dt.date(2026, 4, 12))          # Sunday
    assert R.off_peak_day(dt.date(2025, 9, 1))           # Labor Day, a Monday
    assert not R.off_peak_day(dt.date(2025, 9, 3))       # ordinary Wednesday
    return "off_peak_day is true for weekends and for weekday tariff holidays"


def case_period_at_applies_the_holiday_rule():
    """08:00 separates the two: off-peak on a weekday, super-off-peak otherwise."""
    labor = dt.datetime(2025, 9, 1, 8, 0)
    plain = dt.datetime(2025, 9, 3, 8, 0)
    assert R.period_at(labor) == "sop", R.period_at(labor)
    assert R.period_at(plain) == "off", R.period_at(plain)
    assert R.period_at(dt.datetime(2025, 9, 1, 17, 0)) == "on"
    return "period_at treats a weekday holiday as a weekend without being asked"


def case_period_at_matches_period_when_told_the_truth():
    for d in (dt.date(2025, 9, 1), dt.date(2025, 9, 3), dt.date(2026, 4, 11)):
        for h in (0, 5.75, 6, 9.75, 10, 13.75, 14, 15.75, 16, 20.75, 21, 23.75):
            ts = dt.datetime(d.year, d.month, d.day) + dt.timedelta(hours=h)
            assert R.period_at(ts) == R.period(h, R.off_peak_day(d)), (d, h)
    return "period_at is period() plus the day-type derivation, nothing else"


def case_holiday_rule_spans_the_reporting_era():
    """_HOL must cover every year any analysis window can reach, including 2039."""
    for y in (2019, 2026, 2039, 2040):
        assert R.off_peak_day(dt.date(y, 12, 25)), y
    return "the holiday set spans 2019-2040, covering the NEM 2.0 horizon"


def case_no_analysis_module_derives_the_day_type_by_weekday_alone():
    # every idiomatic spelling of "day type from the calendar position alone":
    # weekday()/dayofweek/day_of_week, >= 5 / > 4 / isin([5, 6])
    bare = re.compile(
        r"(?:weekday\(\)|\.weekday|\.dayofweek|\.day_of_week)\s*(?:>=\s*5|>\s*4)"
        r"|(?:weekday|dayofweek|day_of_week)[^\n]{0,20}isin\(\s*[\[(]\s*5\s*,\s*6")
    offenders = []
    for f in sorted(ANALYSIS.glob("*.py")):
        if f.name in EXEMPT or f.name.startswith("test_"):
            continue
        if bare.search(f.read_text()):
            offenders.append(f.name)
    assert not offenders, f"bare weekday day-type test still in: {offenders}"
    return "no non-exempt analysis module derives the day type from weekday alone"


def case_summer_months_are_owned_by_rates():
    """The season rule was a six-module private copy of [6,7,8,9,10] — the same
    drift shape as the holiday rule. The set is pinned here and modules must
    reference rates.SUMMER_MONTHS rather than re-listing the months."""
    assert R.SUMMER_MONTHS == {6, 7, 8, 9, 10}
    lit = re.compile(r"isin\(\s*\[\s*6\s*,\s*7\s*,\s*8\s*,\s*9\s*,\s*10\s*\]")
    offenders = [f.name for f in sorted(ANALYSIS.glob("*.py"))
                 if f.name not in EXEMPT and not f.name.startswith("test_")
                 and lit.search(f.read_text())]
    assert not offenders, f"private month lists still in: {offenders}"
    return "the tariff season lives in rates.SUMMER_MONTHS, with no private month lists"


def case_effective_date_constant_matches_the_provenance_line():
    """The typed vintage date and the docstring's provenance line are two
    statements of one fact. The date is read from the source text, so this
    holds under `python -OO` too; the expected value is typed here."""
    stated = re.findall(r"effective (\d{1,2})/(\d{1,2})/(\d{4})",
                        (ANALYSIS / "rates.py").read_text().split('"""')[1])
    assert len(stated) == 1, stated
    month, day, year = (int(x) for x in stated[0])
    assert type(R.RATES_EFFECTIVE_DATE) is dt.date, type(R.RATES_EFFECTIVE_DATE)
    assert R.RATES_EFFECTIVE_DATE == dt.date(year, month, day) == dt.date(2026, 6, 1)
    return "rates.RATES_EFFECTIVE_DATE is the docstring's one effective date, 2026-06-01"


def case_interval_coverage_rejects_a_wholly_missing_day():
    """A day absent from the data never appears in a groupby, so count-based
    checks pass right over it -- the October-gap failure shape. The validator
    takes its calendar from the window, not from the data."""
    start, end = dt.date(2026, 4, 1), dt.date(2026, 4, 3)
    def day(d): return [(d, h) for h in R.expected_day_hours(d)]
    good = day(start) + day(dt.date(2026, 4, 2)) + day(end)
    R.validate_interval_coverage(good, start, end)          # complete: passes
    for gone in (start, dt.date(2026, 4, 2), end):
        broken = [x for x in good if x[0] != gone]
        try:
            R.validate_interval_coverage(broken, start, end)
            raise AssertionError(f"missing {gone} was accepted")
        except SystemExit as e:
            assert str(gone) in str(e), e
    return "a wholly missing day is rejected wherever it sits in the window"


def case_interval_coverage_rejects_offsetting_slot_errors():
    """Same count, wrong slots: a duplicated interval hiding an omitted one
    passes any count check; the multiset comparison catches it."""
    start = end = dt.date(2026, 4, 8)
    hours = R.expected_day_hours(start)
    swapped = hours[:-1] + [hours[0]]           # drop 23:45, duplicate 00:00
    assert len(swapped) == len(hours)
    try:
        R.validate_interval_coverage([(start, h) for h in swapped], start, end)
        raise AssertionError("offsetting duplicate+omission was accepted")
    except SystemExit as e:
        assert "malformed" in str(e), e
    return "offsetting duplicate and omission on one day is rejected"


def case_interval_coverage_accepts_dst_days_and_rejects_extras():
    spring, fall = R.dst_transition_sundays(2026)
    assert len(R.expected_day_hours(spring)) == 92
    assert len(R.expected_day_hours(fall)) == 100
    start = end = spring
    R.validate_interval_coverage([(spring, h) for h in R.expected_day_hours(spring)],
                                 start, end)
    outside = [(spring, h) for h in R.expected_day_hours(spring)] + [(fall, 0.0)]
    try:
        R.validate_interval_coverage(outside, start, end)
        raise AssertionError("a day outside the window was accepted")
    except SystemExit as e:
        assert "outside the window" in str(e), e
    return "DST slot counts are honored and out-of-window days are rejected"


def case_nbc_positive_interval_net_and_monthly_signs():
    import pandas as pd
    # Gross imports=4, monthly positive net=0, interval positive net=1.4.
    f = pd.DataFrame({'dt': pd.to_datetime(['2026-06-01'] * 5),
                      'ym': ['2026-06'] * 5, 'seas': ['S'] * 5, 'p': ['sop'] * 5,
                      'Consumption': [1., 1., 1., 1., 0.],
                      'Generation': [0., .6, 1., 2., 1.]})
    expected = R.BSC - .6 * R.credit('S', 'sop') + 1.4 * R.NBC
    assert abs(R.bill_nem(f) - expected) < 1e-12
    f.loc[4, 'Consumption'] = 2.
    expected = R.BSC + 1.4 * R.energy('S', 'sop') + 2.4 * R.NBC
    assert abs(R.bill_nem(f) - expected) < 1e-12
    return 'NBC uses positive physical interval net across both monthly signs'


def case_nbc_physical_exports_are_separate_from_credit():
    import pandas as pd
    f = pd.DataFrame({'dt': pd.to_datetime(['2026-06-01']), 'ym': ['2026-06'],
                      'seas': ['S'], 'p': ['sop'], 'I': [1.], 'E': [0.], 'physical': [.6]})
    assert abs(R.bill_nem(f, 'I', 'E', physical_exp='physical') -
               (R.BSC + R.energy('S', 'sop') + .4 * R.NBC)) < 1e-12
    return 'zero export credit does not remove physical interval netting'


def case_legacy_bill_entrypoint_uses_physical_interval_nbc():
    import pandas as pd
    import billing_model_nem as legacy
    f = pd.DataFrame({'dt': pd.to_datetime(['2026-06-01']), 'ym': ['2026-06'],
                      'seas': ['S'], 'p': ['sop'], 'I': [1.], 'E': [0.], 'physical': [.6]})
    expected = R.BSC + R.energy('S', 'sop') + .4 * R.NBC
    assert abs(legacy.bill(f, 'I', 'E', physical_exp='physical') - expected) < 1e-12
    return 'legacy entrypoint delegates physical NBC without changing its input loader'


CASES = [
    case_legacy_bill_entrypoint_uses_physical_interval_nbc,
    case_nbc_positive_interval_net_and_monthly_signs,
    case_nbc_physical_exports_are_separate_from_credit,
    case_eight_tariff_holidays,
    case_sunday_holidays_add_an_observed_monday,
    case_off_peak_day_covers_weekends_and_holidays,
    case_period_at_applies_the_holiday_rule,
    case_period_at_matches_period_when_told_the_truth,
    case_holiday_rule_spans_the_reporting_era,
    case_summer_months_are_owned_by_rates,
    case_interval_coverage_rejects_a_wholly_missing_day,
    case_interval_coverage_rejects_offsetting_slot_errors,
    case_interval_coverage_accepts_dst_days_and_rejects_extras,
    case_no_analysis_module_derives_the_day_type_by_weekday_alone,
    case_effective_date_constant_matches_the_provenance_line,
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
