#!/usr/bin/env python3
"""Unit guards for model_window.py, the one place the model window is set
(issue #325).

Every generator that slices, prints or counts the window imports that module,
so a wrong derived value there is wrong in every artifact at once. These cases
check each derived value against START and END by an independent route, the
daylight-saving rule against years whose days are public record, and the
refusal to name "the" fall-back day of a window that holds none or two.

Whether the module agrees with the PUBLISHED window
(data/behavior_rebuild.json key `window`) is test_window_consistency.py's
case, beside the checks of every other place that states the window.

No private data; runs in CI.

Run from the repo root:  ./.venv/bin/python analysis/test_model_window.py
"""
import ast
import datetime as dt
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import suite_runner  # noqa: E402
import model_window as MW  # noqa: E402

SOURCE = pathlib.Path(MW.__file__)


def case_every_derived_value_follows_start_and_end():
    one = dt.timedelta(days=1)
    walked, day = 0, MW.START
    while day <= MW.END:
        walked, day = walked + 1, day + one
    assert MW.DAYS == walked == MW.days_in_window(), (MW.DAYS, walked)
    assert MW.END_EXCLUSIVE == MW.END + one
    assert MW.START_DT == dt.datetime.combine(MW.START, dt.time(0, 0))
    assert MW.END_EXCLUSIVE_DT == dt.datetime.combine(MW.END, dt.time(0, 0)) + one
    assert MW.END_EXCLUSIVE_DT - MW.START_DT == dt.timedelta(days=MW.DAYS)
    assert MW.START_ISO == MW.START.strftime("%Y-%m-%d")
    assert MW.END_ISO == MW.END.strftime("%Y-%m-%d")
    assert MW.END_EXCLUSIVE_ISO == MW.END_EXCLUSIVE.strftime("%Y-%m-%d")
    assert MW.HOURLY_SLICE_START == MW.START_ISO
    assert MW.HOURLY_SLICE_END == MW.END_ISO + " 23:00"
    assert MW.SPAN == f"{MW.START_ISO} .. {MW.END_ISO}"
    assert MW.SPAN_WITH_DAYS == f"{MW.START_ISO} .. {MW.END_ISO} ({walked} days)"
    assert MW.SPAN_COMPACT == f"{MW.START_ISO}..{MW.END_ISO}"
    assert MW.long_date(dt.date(2021, 3, 4)) == "March 4, 2021"
    assert MW.long_date(dt.date(2021, 12, 25)) == "December 25, 2021"
    return (f"the window is {MW.SPAN_WITH_DAYS}; its day count, exclusive end, "
            "datetimes and every printed form follow START and END")


def case_the_daylight_saving_rule_matches_the_public_record():
    got = MW.dst_days(dt.date(2023, 1, 1), dt.date(2024, 12, 31))
    assert [(d.isoformat(), n) for d, n in got] == [
        ("2023-03-12", 92), ("2023-11-05", 100),
        ("2024-03-10", 92), ("2024-11-03", 100)], got
    # the bounds are inclusive on both sides
    assert MW.dst_days(dt.date(2023, 3, 12), dt.date(2023, 3, 12)) == [
        (dt.date(2023, 3, 12), 92)]
    assert MW.dst_days(dt.date(2023, 3, 13), dt.date(2023, 11, 4)) == []
    # a calendar year: one 23-hour day and one 25-hour day cancel
    assert MW.intervals(dt.date(2023, 1, 1), dt.date(2023, 12, 31)) == 96 * 365
    assert MW.intervals(dt.date(2023, 3, 12), dt.date(2023, 3, 12)) == 92
    assert MW.intervals(dt.date(2023, 11, 5), dt.date(2023, 11, 5)) == 100
    assert MW.intervals(dt.date(2023, 6, 1), dt.date(2023, 6, 2)) == 192
    assert MW.INTERVALS == MW.intervals() == 96 * MW.DAYS + sum(
        n - 96 for _, n in MW.dst_days())
    return ("the second Sunday of March and the first Sunday of November match "
            "2023 and 2024; the interval count adds 4 and removes 4 on those "
            f"days; this window holds {MW.INTERVALS:,} intervals")


def case_the_one_fall_back_day_is_refused_when_there_is_not_exactly_one():
    assert MW.fall_back_day(dt.date(2023, 1, 1), dt.date(2023, 12, 31)) == \
        dt.date(2023, 11, 5)
    assert MW.spring_forward_day(dt.date(2023, 1, 1), dt.date(2023, 12, 31)) == \
        dt.date(2023, 3, 12)
    refused = 0
    for fn, a, b, word in (
            (MW.fall_back_day, dt.date(2023, 1, 1), dt.date(2023, 6, 30), "0"),
            (MW.fall_back_day, dt.date(2023, 11, 5), dt.date(2024, 11, 3), "2"),
            (MW.spring_forward_day, dt.date(2023, 4, 1), dt.date(2023, 12, 31), "0"),
            (MW.spring_forward_day, dt.date(2023, 3, 12), dt.date(2024, 3, 10), "2")):
        try:
            fn(a, b)
        except ValueError as e:
            assert f"holds {word} " in str(e), str(e)
            refused += 1
    assert refused == 4, refused
    # this window, and a 365-day window that starts in late November
    assert MW.fall_back_day() in [d for d, _ in MW.dst_days()]
    assert MW.spring_forward_day() in [d for d, _ in MW.dst_days()]
    a, b = dt.date(2025, 11, 26), dt.date(2026, 11, 25)
    assert (MW.fall_back_day(a, b), MW.spring_forward_day(a, b)) == (
        dt.date(2026, 11, 1), dt.date(2026, 3, 8))
    return ("a window with no fall-back or spring-forward day, or with two, "
            "raises instead of naming one (4 refusals); this window names "
            f"{MW.fall_back_day()} and {MW.spring_forward_day()}")


def case_the_module_is_a_side_effect_free_library_with_two_typed_dates():
    tree = ast.parse(SOURCE.read_text())
    imported = sorted(
        {a.name for n in ast.walk(tree) if isinstance(n, ast.Import)
         for a in n.names}
        | {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)})
    assert imported == ["datetime"], imported
    typed = [ast.unparse(n) for n in ast.walk(tree)
             if isinstance(n, ast.Call)
             and ast.unparse(n.func) in ("dt.date", "dt.datetime")
             and n.args and all(isinstance(x, ast.Constant) for x in n.args)]
    assert len(typed) == 2, typed
    assigned = {t.id: ast.unparse(n.value) for n in tree.body
                if isinstance(n, ast.Assign) for t in n.targets
                if isinstance(t, ast.Name)}
    assert sorted(typed) == sorted([assigned["START"], assigned["END"]]), (
        typed, assigned["START"], assigned["END"])
    return ("model_window.py imports only datetime, and START and END are its "
            "only two typed dates")


CASES = [
    case_every_derived_value_follows_start_and_end,
    case_the_daylight_saving_rule_matches_the_public_record,
    case_the_one_fall_back_day_is_refused_when_there_is_not_exactly_one,
    case_the_module_is_a_side_effect_free_library_with_two_typed_dates,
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
