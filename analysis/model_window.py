#!/usr/bin/env python3
"""The model window: the one year of 15-minute meter data that every modeled
figure in the report is computed on (issue #325).

ONE PLACE. START and END below are the only two window dates typed in any
generator. Every other value here is derived from them, and every generator
that slices, prints or counts the window imports this module. To move the
model year, change START and END, then regenerate every artifact.

THE PUBLISHED AUTHORITY is data/behavior_rebuild.json key `window`, which
analysis/behavior_rebuild.py writes from the frame this window selects.
analysis/test_window_consistency.py compares every artifact, generator and
document against that key, and asserts that this module and that key agree.
Between a change here and the regeneration, that suite fails by design.

WHAT IS NOT HERE. A date that lies inside the window by choice (a sampled day,
a rain event, an investigated night) is a fixed fact about the data, not the
window. It stays where it is used and moves by hand.

A library: it imports nothing from this project, reads no file and has no
side effects, so a test or a clean checkout can import it without the private
household intake.
"""
import datetime as dt

# The first and the last local calendar day of the model window, both inclusive.
START = dt.date(2025, 11, 26)
END = dt.date(2026, 11, 25)

if END < START:   # pragma: no cover - guards a hand edit of the two lines above
    raise ValueError(f"model window ends {END} before it starts {START}")

# ---- derived: dates and datetimes ------------------------------------------
DAYS = (END - START).days + 1                    # calendar days in the window
END_EXCLUSIVE = END + dt.timedelta(days=1)       # the day after the last day
START_DT = dt.datetime(START.year, START.month, START.day)      # first interval
END_EXCLUSIVE_DT = dt.datetime(END_EXCLUSIVE.year, END_EXCLUSIVE.month,
                               END_EXCLUSIVE.day)  # frame filter: dt < this

# ---- derived: the strings artifacts and slices carry -----------------------
START_ISO = START.isoformat()
END_ISO = END.isoformat()
END_EXCLUSIVE_ISO = END_EXCLUSIVE.isoformat()
# Label slices on an hourly index: first hour of START .. last hour of END.
HOURLY_SLICE_START = START_ISO
HOURLY_SLICE_END = f"{END_ISO} 23:00"
# "<start> .. <end>" and the same with the day count, as two artifacts print it.
SPAN = f"{START_ISO} .. {END_ISO}"
SPAN_WITH_DAYS = f"{SPAN} ({DAYS} days)"
# "<start>..<end>", the compact form other artifact strings print.
SPAN_COMPACT = f"{START_ISO}..{END_ISO}"

INTERVALS_PER_DAY = 96
FALL_BACK_INTERVALS = 100      # the 25-hour day
SPRING_FORWARD_INTERVALS = 92  # the 23-hour day


def days_in_window(start=START, end=END):
    """Calendar days from `start` through `end`, both inclusive."""
    return (end - start).days + 1


def _nth_sunday(year, month, nth):
    first = dt.date(year, month, 1)
    return first + dt.timedelta(days=(6 - first.weekday()) % 7 + 7 * (nth - 1))


def dst_days(start=START, end=END):
    """The US daylight-saving days from `start` through `end`, in date order,
    as (date, 15-minute intervals that day): the second Sunday of March (92)
    and the first Sunday of November (100). Computed from the calendar."""
    out = []
    for year in range(start.year, end.year + 1):
        for month, nth, n in ((3, 2, SPRING_FORWARD_INTERVALS),
                              (11, 1, FALL_BACK_INTERVALS)):
            day = _nth_sunday(year, month, nth)
            if start <= day <= end:
                out.append((day, n))
    return sorted(out)


def _the_one(n_intervals, name, start, end):
    days = [d for d, n in dst_days(start, end) if n == n_intervals]
    if len(days) != 1:
        raise ValueError(
            f"the window {start}..{end} holds {len(days)} {name} days, not one: "
            f"{[d.isoformat() for d in days]}. A sentence that names THE "
            f"{name} day cannot be written for it.")
    return days[0]


def fall_back_day(start=START, end=END):
    """The one fall-back day in the window. Raises unless there is exactly one."""
    return _the_one(FALL_BACK_INTERVALS, "fall-back", start, end)


def spring_forward_day(start=START, end=END):
    """The one spring-forward day in the window. Raises unless exactly one."""
    return _the_one(SPRING_FORWARD_INTERVALS, "spring-forward", start, end)


def intervals(start=START, end=END):
    """15-minute intervals from `start` through `end` on the local clock."""
    return (INTERVALS_PER_DAY * days_in_window(start, end)
            + sum(n - INTERVALS_PER_DAY for _, n in dst_days(start, end)))


INTERVALS = intervals()

_MONTHS = ("January", "February", "March", "April", "May", "June", "July",
           "August", "September", "October", "November", "December")


def long_date(day):
    """`July 4, 2025` form, without a platform-dependent strftime."""
    return f"{_MONTHS[day.month - 1]} {day.day}, {day.year}"
