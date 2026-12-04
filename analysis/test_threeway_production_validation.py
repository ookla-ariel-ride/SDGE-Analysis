#!/usr/bin/env python3
"""Tests for threeway_production_validation.py (issue #37).

Same pattern as test_quiet_night_floor.py: synthetic-frame unit tests that
need no private archive at all, plus a handful of real-archive cases gated
with SkipCase when the private Green Button / SAM export is absent. The
issue's central acceptance criterion -- the two DST dates (2025-11-02,
2026-03-08) must be EXPLICITLY null in `meter_derived`, never silently
dropped or silently averaged in, and the correlation/MAE validation must
exclude them -- gets both a synthetic case (with a planted outlier that would
change the stats if it leaked in) and a real-archive case against the
regenerated artifact itself.

Run from the repo root:  ./.venv/bin/python analysis/test_threeway_production_validation.py
"""
import csv
import datetime as dt
import glob
import os
import pathlib
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import suite_runner  # noqa: E402

import rates as R                                  # noqa: E402
import threeway_production_validation as TPV        # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
SANDBOX = ROOT / "private" / "verify"
USAGE_GLOB = str(ROOT / "private" / "1-raw-data" / "Electric_15_Minute_*.csv")
ARTIFACT = ROOT / "data" / "threeway_production_validation.csv"

CASES = []


def case(fn):
    CASES.append(fn)
    return fn


class SkipCase(Exception):
    """Raised by a case whose preconditions this checkout cannot meet (no
    private Green Button / SAM archive). Counted as neither pass nor fail."""


def _require_archive():
    files = sorted(glob.glob(USAGE_GLOB))
    if (not files or not (SANDBOX / "samA.csv").exists()
            or not (SANDBOX / "samB.csv").exists()):
        raise SkipCase(f"needs the private archive ({USAGE_GLOB}) and "
                       f"{SANDBOX}/samA.csv, samB.csv, none of which this "
                       "checkout has")
    return files[0]


# ---------------------------------------------------------------------------
# (a) dst_dates_in -- reads the SAME table analysis/rates.py publishes
# ---------------------------------------------------------------------------
@case
def case_dst_dates_in_matches_the_canonical_rates_table():
    # The 365 days from 2025-11-26: one spring-forward and one fall-back day,
    # read off a 2026 calendar by hand (second Sunday of March, first Sunday
    # of November) and checked against the canonical rates table.
    dates = [dt.date(2025, 11, 26) + dt.timedelta(days=i) for i in range(365)]
    got = TPV.dst_dates_in(dates)
    spring_2026, fall_2026 = R.dst_transition_sundays(2026)
    assert got == {spring_2026, fall_2026}, got
    assert got == {dt.date(2026, 3, 8), dt.date(2026, 11, 1)}, got
    return f"dst_dates_in found exactly {sorted(got)}, matching rates.dst_transition_sundays"


@case
def case_dst_dates_in_is_empty_outside_the_transition_dates():
    dates = [dt.date(2026, 6, 1) + dt.timedelta(days=i) for i in range(10)]
    assert TPV.dst_dates_in(dates) == set()
    return "a window with no DST Sunday inside it returns an empty set"


# ---------------------------------------------------------------------------
# (b) window_dates -- the shared, contiguous pvoutput/enphase date range
# ---------------------------------------------------------------------------
def _without_a_committed_artifact():
    """Context manager: points TPV.OUT at a path that does not exist, so
    window_dates()'s shrink floor (issue #37 review) sees "no artifact
    committed yet" rather than comparing against the REAL, currently-365-day
    data/threeway_production_validation.csv this checkout has committed.
    Pure-synthetic window_dates tests that aren't specifically exercising
    the shrink guard need this, or a small synthetic window fails closed
    against the real file's own size for reasons unrelated to what the test
    is actually checking."""
    import contextlib

    @contextlib.contextmanager
    def _cm():
        real_out = TPV.OUT
        with tempfile.TemporaryDirectory() as td:
            TPV.OUT = pathlib.Path(td) / "does-not-exist.csv"
            try:
                yield
            finally:
                TPV.OUT = real_out
    return _cm()


@case
def case_window_dates_is_the_contiguous_shared_range():
    d0 = dt.date(2026, 1, 1)
    pv = {d0 + dt.timedelta(days=i): 1.0 for i in range(10)}
    en = {d0 + dt.timedelta(days=i): 1.0 for i in range(2, 12)}  # offset overlap
    with _without_a_committed_artifact():
        dates = TPV.window_dates(pv, en)
    assert dates[0] == d0 + dt.timedelta(days=2), dates
    assert dates[-1] == d0 + dt.timedelta(days=9), dates
    assert len(dates) == 8, dates
    return f"window_dates found the {len(dates)}-day shared range {dates[0]}..{dates[-1]}"


@case
def case_window_dates_fails_closed_on_a_gap_in_the_shared_range():
    d0 = dt.date(2026, 1, 1)
    dates_present = [d0, d0 + dt.timedelta(days=1), d0 + dt.timedelta(days=3)]  # day 2 missing
    pv = {d: 1.0 for d in dates_present}
    en = {d: 1.0 for d in dates_present}
    try:
        TPV.window_dates(pv, en)
    except SystemExit as e:
        assert "contiguous" in str(e), e
        return "a gap in the shared pvoutput/enphase date range is refused, not silently spanned"
    raise AssertionError("window_dates should have refused a non-contiguous shared range")


@case
def case_window_dates_refuses_a_window_smaller_than_the_committed_artifact():
    """A truncated re-export of either
    reference file (a partial 30-day refresh, say) that still happens to
    overlap the other file CONTIGUOUSLY passes the checks above with no
    signal anything shrank -- write_csv() would then silently replace a
    365-day artifact with a 30-day one. window_dates() must refuse a window
    smaller than what is ALREADY committed, using the existing artifact's
    own row count as the floor (not a guessed constant)."""
    with tempfile.TemporaryDirectory() as td:
        fake_out = pathlib.Path(td) / "threeway_production_validation.csv"
        fake_out.write_text(
            ",pvoutput,enphase_meter,meter_derived\n" +
            "".join(f"2026-01-{d:02d},1.0,1.0,1.0\n" for d in range(1, 32)))  # 31 rows
        real_out = TPV.OUT
        TPV.OUT = fake_out
        try:
            d0 = dt.date(2026, 6, 1)
            small_window = {d0 + dt.timedelta(days=i): 1.0 for i in range(10)}  # 10 days, contiguous
            try:
                TPV.window_dates(small_window, small_window)
                raise AssertionError(
                    "window_dates accepted a 10-day window when 31 days "
                    "are already committed")
            except SystemExit as e:
                assert "SMALLER than the currently committed artifact" in str(e), str(e)
                assert "31 days" in str(e), str(e)
        finally:
            TPV.OUT = real_out
    return ("window_dates refuses a contiguous-but-truncated 10-day window "
           "when 31 days are already committed, rather than silently "
           "shrinking the published artifact")


@case
def case_window_dates_allows_extending_past_the_committed_artifact():
    """The mirror case: a window LARGER than (or equal to) what's committed
    must still be accepted -- the floor guards against shrinking, not
    against the normal case of a fresh export extending the window."""
    with tempfile.TemporaryDirectory() as td:
        fake_out = pathlib.Path(td) / "threeway_production_validation.csv"
        fake_out.write_text(
            ",pvoutput,enphase_meter,meter_derived\n" +
            "".join(f"2026-01-{d:02d},1.0,1.0,1.0\n" for d in range(1, 11)))  # 10 rows
        real_out = TPV.OUT
        TPV.OUT = fake_out
        try:
            d0 = dt.date(2026, 6, 1)
            bigger_window = {d0 + dt.timedelta(days=i): 1.0 for i in range(31)}  # 31 days
            dates = TPV.window_dates(bigger_window, bigger_window)  # must not raise
            assert len(dates) == 31, dates
        finally:
            TPV.OUT = real_out
    return "window_dates accepts a 31-day window extending past a 10-day committed artifact"


# ---------------------------------------------------------------------------
# (c) derive_daily -- the core identity, and the DST exclusion
# ---------------------------------------------------------------------------
def _hourly_dicts_for(d, sam_by_hour, imp_by_hour, exp_by_hour=None, n_by_hour=None,
                       minutes_by_hour=None):
    """Build one day's {(d,h): kwh} and {(d,h): (imp,exp,n_intervals,minutes)}
    entries. n_by_hour defaults to a complete 4-interval hour everywhere, the
    well-formed case; cases proving the interval-count gate override it.
    minutes_by_hour defaults to the four genuine expected quarter-hours
    (0/15/30/45) everywhere; cases proving the minute-identity gate (issue
    #81) override it -- independently of n_by_hour, since a duplicated
    quarter paired with a different missing one keeps the COUNT at 4 while
    changing which minutes were actually seen."""
    exp_by_hour = exp_by_hour or {h: 0.0 for h in range(24)}
    n_by_hour = n_by_hour or {h: TPV.EXPECTED_INTERVALS_PER_HOUR for h in range(24)}
    minutes_by_hour = minutes_by_hour or {h: TPV.EXPECTED_MINUTES for h in range(24)}
    sam = {(d, h): sam_by_hour[h] for h in range(24)}
    gb = {(d, h): (imp_by_hour[h], exp_by_hour[h], n_by_hour[h], minutes_by_hour[h])
          for h in range(24)}
    return sam, gb


@case
def case_derive_daily_reproduces_the_load_minus_import_plus_export_identity():
    d = dt.date(2026, 6, 15)
    sam_h = {h: 2.0 for h in range(24)}
    imp_h = {h: 0.5 for h in range(24)}
    exp_h = {h: 0.2 for h in range(24)}
    sam, gb = _hourly_dicts_for(d, sam_h, imp_h, exp_h)
    daily = TPV.derive_daily([d], set(), sam, gb)
    # each hour: max(2.0 - 0.5 + 0.2, 0) = 1.7; 24 hours -> 40.8
    assert abs(daily[d] - 40.8) < 1e-9, daily
    return f"derive_daily reproduces max(sam-import+export,0) summed hourly: {daily[d]} kWh"


@case
def case_derive_daily_clips_negative_hours_at_zero():
    d = dt.date(2026, 6, 16)
    sam_h = {h: 1.0 for h in range(24)}
    imp_h = {h: 5.0 for h in range(24)}  # import >> sam+export -> raw identity goes negative
    sam, gb = _hourly_dicts_for(d, sam_h, imp_h)
    daily = TPV.derive_daily([d], set(), sam, gb)
    assert daily[d] == 0.0, daily
    return "an hour whose raw identity goes negative (instrument noise) clips to zero, not negative"


@case
def case_derive_daily_nulls_the_dst_dates_without_attempting_reconstruction():
    """The DST date is given a hourly grid that DOES NOT reconcile physically
    (an SAM value far below import - export, which would otherwise blow the
    identity deeply negative) -- proving derive_daily skips it outright
    rather than computing a wrong number and only null-ing it after the
    fact."""
    ok_day = dt.date(2026, 3, 7)
    dst_day = dt.date(2026, 3, 8)  # a real DST spring-forward Sunday
    sam_h = {h: 2.0 for h in range(24)}
    imp_h = {h: 0.5 for h in range(24)}
    sam_ok, gb_ok = _hourly_dicts_for(ok_day, sam_h, imp_h)
    sam_dst, gb_dst = _hourly_dicts_for(dst_day, sam_h, imp_h)
    sam = {**sam_ok, **sam_dst}
    gb = {**gb_ok, **gb_dst}
    daily = TPV.derive_daily([ok_day, dst_day], {dst_day}, sam, gb)
    assert daily[dst_day] is None, daily
    assert daily[ok_day] is not None and daily[ok_day] > 0, daily
    return "the DST date is null; the adjacent ordinary day (identical hourly inputs) is not"


@case
def case_derive_daily_fails_closed_on_a_genuine_non_dst_gap():
    d = dt.date(2026, 6, 17)
    sam_h = {h: 2.0 for h in range(24)}
    imp_h = {h: 0.5 for h in range(24)}
    sam, gb = _hourly_dicts_for(d, sam_h, imp_h)
    del gb[(d, 12)]  # a real gap, not a DST date
    try:
        TPV.derive_daily([d], set(), sam, gb)
    except SystemExit as e:
        assert str(d) in str(e), e
        assert "23/24" in str(e), e
        return "a non-DST day missing an hour of raw coverage is refused, not silently nulled"
    raise AssertionError("derive_daily should have refused an incomplete non-DST day")


@case
def case_derive_daily_fails_closed_on_a_missing_15min_interval():
    """The hour KEY is present (unlike the gap case above), but was built
    from only 3 of the expected 4 fifteen-minute rows -- a partial hour that
    a presence-only check would wrongly call complete."""
    d = dt.date(2026, 6, 18)
    sam_h = {h: 2.0 for h in range(24)}
    imp_h = {h: 0.5 for h in range(24)}
    n_h = {h: TPV.EXPECTED_INTERVALS_PER_HOUR for h in range(24)}
    n_h[9] = 3  # one 15-minute quarter missing from hour 9
    sam, gb = _hourly_dicts_for(d, sam_h, imp_h, n_by_hour=n_h)
    try:
        TPV.derive_daily([d], set(), sam, gb)
    except SystemExit as e:
        assert str(d) in str(e), e
        assert "hour 9 built from 3 intervals" in str(e), e
        return "a non-DST hour built from only 3 of 4 expected 15-minute intervals is refused"
    raise AssertionError("derive_daily should have refused a 3-interval hour")


@case
def case_derive_daily_fails_closed_on_a_duplicated_15min_interval():
    """The mirror case: an hour built from 5 rows (a duplicated or
    misdated 15-minute reading), which sums to a plausible-looking but
    wrong total if only presence is checked."""
    d = dt.date(2026, 6, 19)
    sam_h = {h: 2.0 for h in range(24)}
    imp_h = {h: 0.5 for h in range(24)}
    n_h = {h: TPV.EXPECTED_INTERVALS_PER_HOUR for h in range(24)}
    n_h[14] = 5  # one duplicated (or misdated) 15-minute row in hour 14
    sam, gb = _hourly_dicts_for(d, sam_h, imp_h, n_by_hour=n_h)
    try:
        TPV.derive_daily([d], set(), sam, gb)
    except SystemExit as e:
        assert str(d) in str(e), e
        assert "hour 14 built from 5 intervals" in str(e), e
        return "a non-DST hour built from 5 (duplicated/misdated) 15-minute intervals is refused"
    raise AssertionError("derive_daily should have refused a 5-interval hour")


@case
def case_derive_daily_fails_closed_on_a_duplicated_quarter_masking_a_missing_one():
    """issue #81: the count-only gate's blind spot. Hour 11 is built from
    exactly 4 rows -- :00, :15, :15 (duplicated), :30 -- with :45 missing
    entirely. n_intervals reads 4, which the ORIGINAL count-only check would
    wrongly call complete; minutes_seen ({0,15,30}, only 3 distinct values)
    is what actually proves this hour is not the four genuine quarter-hours."""
    d = dt.date(2026, 6, 20)
    sam_h = {h: 2.0 for h in range(24)}
    imp_h = {h: 0.5 for h in range(24)}
    n_h = {h: TPV.EXPECTED_INTERVALS_PER_HOUR for h in range(24)}  # count stays 4 everywhere
    minutes_h = {h: TPV.EXPECTED_MINUTES for h in range(24)}
    minutes_h[11] = frozenset({0, 15, 30})  # :45 missing, :15 duplicated in its place
    sam, gb = _hourly_dicts_for(d, sam_h, imp_h, n_by_hour=n_h, minutes_by_hour=minutes_h)
    try:
        TPV.derive_daily([d], set(), sam, gb)
    except SystemExit as e:
        assert str(d) in str(e), e
        assert "hour 11 built from minutes" in str(e), e
        return ("a non-DST hour with a duplicated quarter-hour masking a missing "
                "one is refused even though its row count reads exactly 4")
    raise AssertionError(
        "derive_daily should have refused an hour whose 4 rows are not the "
        "four expected quarter-hours")


@case
def case_load_green_button_hourly_counts_intervals_on_the_real_archive():
    """The loader's own interval-counting, against the real export: every
    non-DST hour in the archive must show exactly 4, proving the count
    isn't a synthetic-only concept -- it is what the real file's own rows
    actually look like."""
    _require_archive()
    cwd = os.getcwd()
    os.chdir(str(SANDBOX))
    try:
        gb = TPV.load_green_button_hourly()
    finally:
        os.chdir(cwd)
    bad = [(k, n) for k, (_, _, n, _) in gb.items() if n != TPV.EXPECTED_INTERVALS_PER_HOUR]
    # DST-day hours are allowed to be irregular (that's exactly why derive_daily
    # excludes the whole day before ever reading an interval count); everything
    # else must be exactly 4.
    dst_days_2025_2026 = set()
    for y in (2025, 2026):
        dst_days_2025_2026.update(R.dst_transition_sundays(y))
    non_dst_bad = [(k, n) for k, n in bad if k[0] not in dst_days_2025_2026]
    assert not non_dst_bad, (
        f"{len(non_dst_bad)} non-DST hour(s) in the real archive have "
        f"other than {TPV.EXPECTED_INTERVALS_PER_HOUR} intervals: "
        f"{non_dst_bad[:5]}")
    return (f"every non-DST hour in the real archive ({len(gb) - len(bad)} of "
           f"{len(gb)}) has exactly {TPV.EXPECTED_INTERVALS_PER_HOUR} "
           "15-minute intervals")


@case
def case_load_green_button_hourly_minutes_are_the_real_quarter_hours_on_the_real_archive():
    """issue #81's own minute-identity check, against the real export: every
    non-DST hour with a genuine 4-row count must also show the four EXPECTED
    quarter-hours themselves (0/15/30/45), not just four rows of some shape
    -- proving the household's own archive has no duplicate-plus-missing
    pair hiding behind a correct count."""
    _require_archive()
    cwd = os.getcwd()
    os.chdir(str(SANDBOX))
    try:
        gb = TPV.load_green_button_hourly()
    finally:
        os.chdir(cwd)
    dst_days_2025_2026 = set()
    for y in (2025, 2026):
        dst_days_2025_2026.update(R.dst_transition_sundays(y))
    bad = [(k, sorted(minutes)) for k, (_, _, n, minutes) in gb.items()
           if n == TPV.EXPECTED_INTERVALS_PER_HOUR
           and minutes != TPV.EXPECTED_MINUTES
           and k[0] not in dst_days_2025_2026]
    assert not bad, (
        f"{len(bad)} non-DST hour(s) with a 4-row count in the real archive "
        f"do not carry the four expected quarter-hours {sorted(TPV.EXPECTED_MINUTES)}: "
        f"{bad[:5]}")
    return ("every non-DST hour with a 4-row count in the real archive carries "
            f"exactly the four expected quarter-hours {sorted(TPV.EXPECTED_MINUTES)}")


# ---------------------------------------------------------------------------
# (d) validation_stats -- must exclude the DST dates, proven with a planted
#     outlier that WOULD move the stats if it leaked into the computation
# ---------------------------------------------------------------------------
@case
def case_validation_stats_excludes_the_dst_dates_even_with_a_planted_outlier():
    d0 = dt.date(2026, 1, 1)
    dates = [d0 + dt.timedelta(days=i) for i in range(10)]
    dst_day = dates[5]
    derived = {d: 10.0 for d in dates}
    reference = {d: 10.0 for d in dates}
    derived[dst_day] = None          # what the real generator would write
    reference[dst_day] = 999.0       # a reference series: it does not pass through the SAM join, so the SAM/DST issue cannot reach it

    stats = TPV.validation_stats(dates, {dst_day}, derived, reference)
    assert stats["n_days"] == 9, stats
    assert stats["mae_kwh"] == 0.0, (
        "the planted 999.0 outlier on the DST date must not reach the MAE -- "
        f"got {stats['mae_kwh']}")
    assert abs(stats["ratio_derived_over_reference"] - 1.0) < 1e-9, stats
    return (f"validation_stats used {stats['n_days']} of {len(dates)} days, correctly "
           "excluding the DST date's planted outlier from MAE/ratio")


@case
def case_validation_stats_would_have_caught_the_outlier_if_it_leaked_in():
    """A control: prove the planted outlier in the case above is actually
    capable of moving the statistic, so the previous case's pass is not
    vacuous (a validation_stats that accidentally excluded EVERY day would
    pass it too)."""
    d0 = dt.date(2026, 1, 1)
    dates = [d0 + dt.timedelta(days=i) for i in range(10)]
    outlier_day = dates[5]
    derived = {d: 10.0 for d in dates}
    reference = {d: 10.0 for d in dates}
    reference[outlier_day] = 999.0
    stats = TPV.validation_stats(dates, set(), derived, reference)  # no DST exclusion this time
    assert stats["mae_kwh"] > 50, (
        "control failed: an unexcluded 999.0 outlier should move the MAE "
        f"sharply, got {stats['mae_kwh']}")
    return f"the same outlier, NOT excluded, moves MAE to {stats['mae_kwh']:.1f} -- the exclusion in the case above is real"


# ---------------------------------------------------------------------------
# (e) write_csv -- round-trips the null convention as a blank/NaN cell
# ---------------------------------------------------------------------------
@case
def case_write_csv_writes_dst_nulls_as_blank_cells_parsed_as_nan():
    import pandas as pd
    d0 = dt.date(2026, 1, 1)
    dates = [d0, d0 + dt.timedelta(days=1), d0 + dt.timedelta(days=2)]
    pv = {d: 10.0 + i for i, d in enumerate(dates)}
    en = {d: 20.0 + i for i, d in enumerate(dates)}
    derived = {dates[0]: 5.0, dates[1]: None, dates[2]: 7.25}
    with tempfile.TemporaryDirectory() as td:
        out_path = pathlib.Path(td) / "out.csv"
        old_out = TPV.OUT
        TPV.OUT = out_path
        try:
            TPV.write_csv(dates, pv, en, derived)
        finally:
            TPV.OUT = old_out
        text = out_path.read_text()
        assert text.splitlines()[0] == ",pvoutput,enphase_meter,meter_derived", text.splitlines()[0]
        assert not text.endswith("\r\n") and "\r" not in text, "must use plain LF line endings"
        df = pd.read_csv(out_path)
        assert df["meter_derived"].isna().iloc[1], df
        assert not df["meter_derived"].isna().iloc[0]
        assert not df["meter_derived"].isna().iloc[2]
        assert df["meter_derived"].iloc[2] == 7.25, df
    return "write_csv emits a blank cell for a null day, which pandas parses back as NaN"


# ---------------------------------------------------------------------------
# (f) real-archive cases
# ---------------------------------------------------------------------------
@case
def case_regenerates_byte_identically_from_private_verify():
    _require_archive()
    if not ARTIFACT.exists():
        raise SkipCase(f"{ARTIFACT} not committed in this checkout")
    before = ARTIFACT.read_bytes()
    cwd = os.getcwd()
    os.chdir(str(SANDBOX))
    try:
        TPV.main()
    finally:
        os.chdir(cwd)
    after = ARTIFACT.read_bytes()
    assert after == before, "data/threeway_production_validation.csv is not reproducible"
    return "data/threeway_production_validation.csv regenerates byte-identically from private/verify"


@case
def case_the_two_real_dst_dates_are_null_in_meter_derived_only():
    _require_archive()
    if not ARTIFACT.exists():
        raise SkipCase(f"{ARTIFACT} not committed in this checkout")
    rows = {r[""]: r for r in _read_artifact_rows()}
    # The daylight-saving days inside the model window, from the calendar.
    import model_window as MW
    dst = [d.isoformat() for d, _n in MW.dst_days()]
    assert len(dst) == 2, dst
    for iso in dst:
        assert iso in rows, f"{iso} missing from the committed artifact entirely"
        r = rows[iso]
        assert r["meter_derived"] == "", (
            f"{iso} must be null in meter_derived (DST grid/wall-clock "
            f"mismatch), got {r['meter_derived']!r}")
        assert r["pvoutput"] not in ("", None), (
            f"{iso}: pvoutput is a reference series that does not pass "
            "through the SAM join and must still carry a real value")
        assert r["enphase_meter"] not in ("", None), (
            f"{iso}: enphase_meter is a reference series that does not pass "
            "through the SAM join and must still carry a real value")
    return "both real DST dates are null in meter_derived only; pvoutput/enphase_meter are populated"


@case
def case_all_365_rows_survive_the_dst_exclusion():
    _require_archive()
    if not ARTIFACT.exists():
        raise SkipCase(f"{ARTIFACT} not committed in this checkout")
    rows = _read_artifact_rows()
    assert len(rows) == 365, (
        f"the file must keep all 365 calendar rows -- the DST exclusion nulls "
        f"a column, it does not shrink the file -- got {len(rows)}")
    n_null = sum(1 for r in rows if r["meter_derived"] == "")
    assert n_null == 2, f"expected exactly 2 null meter_derived rows (the DST dates), got {n_null}"
    return f"all 365 rows present, exactly {n_null} null in meter_derived"


@case
def case_correlation_and_mae_on_the_real_archive_used_only_363_days():
    _require_archive()
    if not ARTIFACT.exists():
        raise SkipCase(f"{ARTIFACT} not committed in this checkout")
    pv = TPV.load_pvoutput(TPV.PVOUTPUT_CSV)
    en = TPV.load_enphase(TPV.ENPHASE_CSV)
    dates = TPV.window_dates(pv, en)
    dst_days = TPV.dst_dates_in(dates)
    assert len(dst_days) == 2, dst_days

    derived = {}
    for row in _read_artifact_rows():
        d = dt.date.fromisoformat(row[""])
        derived[d] = None if row["meter_derived"] == "" else float(row["meter_derived"])

    stats_en = TPV.validation_stats(dates, dst_days, derived, en)
    stats_pv = TPV.validation_stats(dates, dst_days, derived, pv)
    assert stats_en["n_days"] == 363, stats_en
    assert stats_pv["n_days"] == 363, stats_pv
    # A loose sanity bound, not a pinned figure (an ad-hoc estimate this
    # generator formalizes is not expected to reproduce to the last digit,
    # CLAUDE.md section 0) -- the derived series should track the Enphase
    # production CT closely, since both describe the same physical quantity.
    assert stats_en["correlation"] > 0.99, stats_en
    assert stats_en["mae_kwh"] < 2.0, stats_en
    return (f"corr={stats_en['correlation']:.5f} MAE={stats_en['mae_kwh']:.3f} kWh/day "
           f"vs enphase_meter, over exactly {stats_en['n_days']} non-DST days")


REF_CORRELATION = 0.99989
REF_RATIO = 1.0205  # measured pvoutput/enphase_meter ratio on the real archive


@case
def case_check_validation_passes_on_realistic_stats():
    stats_en = {"correlation": 0.99996, "mae_kwh": 0.160,
               "ratio_derived_over_reference": 1.0032}
    stats_pv = {"correlation": 0.99986, "mae_kwh": 0.789,
               "ratio_derived_over_reference": 0.9831}
    TPV.check_validation(stats_en, stats_pv, REF_CORRELATION, REF_RATIO)  # must not raise
    return "check_validation does not raise on realistic real-archive-shaped stats"


@case
def case_check_validation_fails_closed_on_low_correlation():
    stats_en = {"correlation": 0.5, "mae_kwh": 0.5,
               "ratio_derived_over_reference": 1.0}
    stats_pv = {"correlation": 0.99986, "mae_kwh": 0.789,
               "ratio_derived_over_reference": 0.9831}
    try:
        TPV.check_validation(stats_en, stats_pv, REF_CORRELATION, REF_RATIO)
        assert False, "check_validation accepted a 0.5 correlation"
    except SystemExit as e:
        assert "correlation 0.50000" in str(e), str(e)
        assert "enphase_meter" in str(e), str(e)
    return "check_validation refuses a meter_derived vs enphase_meter correlation of 0.5"


@case
def case_check_validation_fails_closed_on_none_correlation():
    stats_en = {"correlation": None, "mae_kwh": 0.5,
               "ratio_derived_over_reference": 1.0}
    stats_pv = {"correlation": 0.99986, "mae_kwh": 0.789,
               "ratio_derived_over_reference": 0.9831}
    try:
        TPV.check_validation(stats_en, stats_pv, REF_CORRELATION, REF_RATIO)
        assert False, "check_validation accepted a None (degenerate) correlation"
    except SystemExit as e:
        assert "undefined" in str(e), str(e)
    return "check_validation refuses a degenerate (None) correlation rather than crashing on it"


@case
def case_check_validation_fails_closed_on_bad_ratio():
    stats_en = {"correlation": 0.99996, "mae_kwh": 0.160,
               "ratio_derived_over_reference": 5.0}   # a 5x scale error
    stats_pv = {"correlation": 0.99986, "mae_kwh": 0.789,
               "ratio_derived_over_reference": 0.9831}
    try:
        TPV.check_validation(stats_en, stats_pv, REF_CORRELATION, REF_RATIO)
        assert False, "check_validation accepted a 5.0 ratio"
    except SystemExit as e:
        assert "ratio 5.0000" in str(e), str(e)
    return "check_validation refuses a meter_derived vs enphase_meter ratio of 5.0 (a scale-error shape)"


@case
def case_check_validation_fails_closed_on_a_proportionally_scaled_series():
    """Correlation is scale-invariant, so
    a series that is a CONSTANT multiple of the truth (60% of it, say) has
    near-perfect correlation with the reference it was scaled from and would
    have passed the OLD flat [0.5, 2.0] ratio band entirely. Both 0.60 and
    1.90 sit inside that old band; both must be refused by the new,
    evidence-derived one."""
    for bad_ratio in (0.60, 1.90):
        stats_en = {"correlation": 0.9999, "mae_kwh": 5.0,
                   "ratio_derived_over_reference": bad_ratio}
        stats_pv = {"correlation": 0.99986, "mae_kwh": 0.789,
                   "ratio_derived_over_reference": 0.9831}
        try:
            TPV.check_validation(stats_en, stats_pv, REF_CORRELATION, REF_RATIO)
            raise AssertionError(
                f"check_validation accepted a {bad_ratio} ratio despite "
                "near-perfect correlation -- a proportionally-scaled series "
                "was not caught")
        except SystemExit as e:
            assert f"ratio {bad_ratio:.4f}" in str(e), str(e)
    return ("check_validation refuses both a 0.60x and a 1.90x proportionally "
           "-scaled series despite near-perfect correlation with the "
           "reference -- correlation alone cannot catch a constant scale "
           "error, the tightened ratio band does")


@case
def case_check_validation_refuses_to_be_relaxed_by_a_corrupted_reference():
    """The scenario: pvoutput
    accidentally scaled 2x upstream while enphase_meter and meter_derived
    stay correct. Without a FIXED, non-adaptive check on the references
    themselves, ref_ratio=2.0 would widen the adaptive band enough to admit
    meter_derived/pvoutput=0.5 -- the corrupted reference relaxing the very
    check meant to catch it. check_reference_sanity() must refuse this
    BEFORE any adaptive threshold is derived, regardless of how the derived
    series itself looks."""
    stats_en = {"correlation": 0.99996, "mae_kwh": 0.160,
               "ratio_derived_over_reference": 1.0032}   # looks perfectly fine
    stats_pv = {"correlation": 0.9999, "mae_kwh": 5.0,
               "ratio_derived_over_reference": 0.5}       # matches the corrupted 2x reference
    try:
        TPV.check_validation(stats_en, stats_pv,
                             ref_correlation=0.9998, ref_ratio=2.0)
        raise AssertionError(
            "check_validation accepted a corrupted 2.0 reference ratio, "
            "which would have widened the adaptive band enough to pass "
            "meter_derived/pvoutput=0.5")
    except SystemExit as e:
        assert "REFERENCE instruments failed their own fixed sanity check" in str(e), str(e)
        assert "outside the fixed sanity band" in str(e), str(e)
    return ("check_validation refuses to derive an adaptive threshold from "
           "a corrupted (ratio=2.0) reference pair, even though the "
           "meter_derived-vs-enphase_meter comparison alone looks fine")


@case
def case_check_reference_sanity_refuses_a_corrupted_correlation():
    try:
        TPV.check_reference_sanity(ref_correlation=0.7, ref_ratio=1.0)
        raise AssertionError("check_reference_sanity accepted a 0.7 reference correlation")
    except SystemExit as e:
        assert "correlation, 0.70000" in str(e), str(e)
    return "check_reference_sanity refuses a 0.7 reference-to-reference correlation"


@case
def case_check_reference_sanity_passes_on_the_real_measured_values():
    TPV.check_reference_sanity(ref_correlation=REF_CORRELATION, ref_ratio=REF_RATIO)  # must not raise
    return "check_reference_sanity does not raise on the real archive's own measured reference agreement"


@case
def case_ratio_band_is_capped_by_the_absolute_ceiling_not_just_the_multiplier():
    """A reference ratio that clears the fixed sanity bound (0.9-1.1) but
    sits near its edge would, under the multiplier alone (10x), open a band
    far wider than RATIO_DEVIATION_ABSOLUTE_CEILING allows. The ceiling must
    still bind even for a reference that passes its own sanity check."""
    edge_ref_ratio = 1.09  # inside (0.9, 1.1), but 10x its 0.09 deviation is 0.9 -- way over the ceiling
    stats_en = {"correlation": 0.9999, "mae_kwh": 1.0,
               "ratio_derived_over_reference": 1.15}   # inside the uncapped 0.9x band, OUTSIDE the capped one
    stats_pv = {"correlation": 0.9999, "mae_kwh": 1.0,
               "ratio_derived_over_reference": 1.02}
    try:
        TPV.check_validation(stats_en, stats_pv,
                             ref_correlation=0.998, ref_ratio=edge_ref_ratio)
        raise AssertionError(
            "check_validation accepted ratio=1.15 despite the absolute "
            f"ceiling ({TPV.RATIO_DEVIATION_ABSOLUTE_CEILING}) being tighter "
            "than the uncapped multiplier would allow at this edge ref_ratio")
    except SystemExit as e:
        assert "ratio 1.1500" in str(e), str(e)
    return ("the absolute ratio-deviation ceiling binds even for a "
           "reference ratio that clears its own fixed sanity bound, not "
           "just the multiplier-derived band")


@case
def case_main_leaves_the_committed_artifact_untouched_on_a_failed_gate():
    """End-to-end proof of ORDERING, not just that check_validation() itself
    raises: monkeypatch derive_daily to return a derivation that is
    obviously broken (every day's value replaced with a huge constant, which
    both tanks correlation to ~undefined/near-zero AND blows the ratio band)
    and confirm main() raises BEFORE write_csv ever runs -- the committed
    artifact must come out byte-identical to how it went in, not overwritten
    with the bad run's output."""
    _require_archive()
    if not ARTIFACT.exists():
        raise SkipCase(f"{ARTIFACT} not committed in this checkout")
    before = ARTIFACT.read_bytes()
    real_derive_daily = TPV.derive_daily

    def _broken_derive_daily(dates, dst_days, sam_hourly, gb_hourly):
        real = real_derive_daily(dates, dst_days, sam_hourly, gb_hourly)
        return {d: (None if v is None else 999999.0) for d, v in real.items()}

    TPV.derive_daily = _broken_derive_daily
    cwd = os.getcwd()
    os.chdir(str(SANDBOX))
    try:
        try:
            TPV.main()
            assert False, "main() accepted an obviously-broken derivation"
        except SystemExit as e:
            assert "FAILED validation" in str(e), str(e)
    finally:
        os.chdir(cwd)
        TPV.derive_daily = real_derive_daily
    after = ARTIFACT.read_bytes()
    assert after == before, (
        "the committed artifact was modified despite the validation gate "
        "failing -- write_csv ran before (or despite) the failed check")
    return ("main() refuses an obviously-broken derivation (constant "
           "999999.0 kWh/day) and leaves the committed artifact "
           "byte-untouched, proving validation runs BEFORE publication")


def _read_artifact_rows():
    with open(ARTIFACT, newline="") as fh:
        return list(csv.DictReader(fh))


# ---------------------------------------------------------------------------
def main():
    listed = [fn.__name__ for fn in CASES]
    assert len(listed) == len(set(listed)), \
        f"CASES lists a case twice: {sorted(n for n in listed if listed.count(n) > 1)}"
    ran = skipped = failures = 0
    for fn in CASES:
        try:
            detail = fn()
        except SkipCase as e:
            print(f"SKIP {fn.__name__} ({e})")
            skipped += 1
        except AssertionError as e:
            print(f"FAIL {fn.__name__}\n     AssertionError: {e}")
            failures += 1
        except suite_runner.CASE_FAILURES as exc:  # noqa: BLE001
            print(f"FAIL {fn.__name__}\n     {type(exc).__name__}: {exc}")
            failures += 1
        else:
            print(f"ok   {fn.__name__} -- {detail}")
            ran += 1
    tail = f", {skipped} skipped" if skipped else ""
    print(f"\n{ran}/{len(CASES)} passed{tail}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
