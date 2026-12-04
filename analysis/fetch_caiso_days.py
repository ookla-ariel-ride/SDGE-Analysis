#!/usr/bin/env python3
"""Fetch raw CAISO per-day grid files into the private day-cache.

carbon_fullyear.py reads one pair of files per calendar day from
private/1-raw-data/caiso_raw/ (gitignored). This tool fills that cache from
the public source, so the cache can be rebuilt on any machine.

THE SOURCE (CAISO "Today's Outlook" per-day history, public, grid-wide):
    https://www.caiso.com/outlook/history/YYYYMMDD/co2.csv
    https://www.caiso.com/outlook/history/YYYYMMDD/demand.csv
The request carries the calendar date and nothing else: no credential, no
cookie, no household value. The User-Agent is a generic client name.

THE CACHE FORMAT is the response body, byte for byte:
    caiso_co2_YYYYMMDD.csv     header + 288 rows (00:00 .. 23:55, 5 minutes)
        Time,Biogas CO2,Biomass CO2,Natural Gas CO2,Coal CO2,Imports CO2,
        Geothermal CO2                       (mT CO2 per hour, integers;
                                              Imports CO2 can be negative)
    caiso_demand_YYYYMMDD.csv  header + 288 rows + one closing 00:00 row
        Time,Day ahead forecast,Hour ahead forecast,Current demand,
        Demand response                      (MW)
Lines end in CRLF. Times are Pacific prevailing time. The file holds NO date:
the date exists only in the URL and in the cache file name.

DAYLIGHT-SAVING DAYS keep the flat 288-row grid. On the spring-forward day
CAISO publishes the twelve 02:00..02:55 rows with every value blank, in both
files. That shape is expected and is stored as published. The fall-back day
has one 01:00 hour, not two.

WHAT THIS TOOL GUARANTEES
  * It never overwrites a cached day. A day that has both files is skipped
    and reported. Files are created with a no-clobber link, so a file that
    appears during the run is not replaced either.
  * A day is all-or-nothing. Both bodies are downloaded and checked in memory
    before either file is written, each file is written to a temporary name
    and linked into place, and a failure leaves no temporary file.
  * It fails closed. A day that is empty, truncated, malformed, a copy of a
    neighbouring day, or older than its own date is NOT stored. A day with
    blank intervals (other than the spring-forward 02:00 hour) is NOT stored.
    Nothing is filled or estimated. The run exits 1 if any requested day is
    absent from the cache at the end.
  * It is polite. Requests are sequential, with a pause of at least one
    second between them, and a failed request is retried at most twice.

Because the files carry no date, three checks stand in for one: the final URL
must be the requested URL (no redirect to another day), the Last-Modified
header (when sent) must be later than the day itself, and the body must
differ from the cached files of the day before and the day after.

Run from the repository root:
    ./.venv/bin/python analysis/fetch_caiso_days.py START END
    ./.venv/bin/python analysis/fetch_caiso_days.py START --through-window
START and END are YYYY-MM-DD and both inclusive.
--through-window takes the end date from analysis/model_window.py (END).

A library as well as a tool: importing it reads no file and opens no socket.
"""
import argparse
import collections
import datetime as dt
import email.utils
import math
import os
import pathlib
import sys
import tempfile
import time
import urllib.error
import urllib.request

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import model_window as MW  # noqa: E402

URL = "https://www.caiso.com/outlook/history/{ymd}/{kind}.csv"
USER_AGENT = "caiso-day-fetcher/1.0"      # generic: no name, contact or project
TIMEOUT_S = 60
MIN_PAUSE_S = 1.0                         # the politeness floor between requests
RETRIES = 2                               # extra attempts after a failed request
CACHE_PARTS = ("private", "1-raw-data", "caiso_raw")

KINDS = ("demand", "co2")   # demand is written first: the loader lists co2 files
                            # and needs the demand file beside each one
HEADERS = {
    "co2": ["Time", "Biogas CO2", "Biomass CO2", "Natural Gas CO2", "Coal CO2",
            "Imports CO2", "Geothermal CO2"],
    "demand": ["Time", "Day ahead forecast", "Hour ahead forecast",
               "Current demand", "Demand response"],
}
# The columns carbon_fullyear.py reads; a blank in one is a missing interval.
REQUIRED = {"co2": HEADERS["co2"][1:], "demand": ["Current demand"]}
ROWS_PER_DAY = 288
GRID = [f"{i // 12:02d}:{i % 12 * 5:02d}" for i in range(ROWS_PER_DAY)]
SPRING_GAP = frozenset(t for t in GRID if t.startswith("02:"))
# demand.csv closes with one row for the following midnight.
CLOSING_ROWS = {"co2": 0, "demand": 1}

# Outcomes. A day is in the cache after the run only for the first three.
FETCHED, EXISTS, COMPLETED = "fetched", "exists", "completed"
UNAVAILABLE, INCOMPLETE, INVALID = "unavailable", "incomplete", "invalid"
WRONG_DATE, CONFLICT, ERROR = "wrong-date", "conflict", "error"
IN_CACHE = (FETCHED, EXISTS, COMPLETED)

Response = collections.namedtuple("Response", "status url headers body")
Outcome = collections.namedtuple("Outcome", "day status rows blank note")


class DayRejected(Exception):
    """One day's response cannot be stored. Carries the outcome status."""

    def __init__(self, status, note):
        super().__init__(note)
        self.status, self.note = status, note


def repo_root():
    """The nearest ancestor holding analysis/ and data/, from the CWD first
    (the private/verify sandbox), then from this file."""
    for start in (pathlib.Path.cwd(), pathlib.Path(__file__).resolve().parent):
        for p in (start, *start.parents):
            if (p / "analysis").is_dir() and (p / "data").is_dir():
                return p
    raise SystemExit("repo root not found: no ancestor of the CWD or of this "
                     "script contains both analysis/ and data/")


def default_cache_dir():
    return repo_root().joinpath(*CACHE_PARTS)


def cache_path(cache_dir, kind, day):
    return pathlib.Path(cache_dir) / f"caiso_{kind}_{day:%Y%m%d}.csv"


def http_get(url):
    """One GET. Sends the URL and a generic User-Agent, nothing else."""
    req = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, "Accept": "text/csv"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
            return Response(r.status, r.geturl(), dict(r.headers.items()), r.read())
    except urllib.error.HTTPError as e:
        return Response(e.code, url, dict(e.headers.items()), e.read())


def validate(kind, day, body):
    """Check one response body against the cache format.

    Returns (data rows, blank rows): blank rows are the Time labels whose
    required values are all or partly blank. Raises DayRejected(INVALID) for
    anything that is not the format."""
    def bad(why):
        return DayRejected(INVALID, f"{kind}: {why}")

    if not body.strip():
        raise bad("empty response")
    try:
        text = body.decode("utf-8")
    except UnicodeDecodeError:
        raise bad("not UTF-8 text") from None
    if not text.endswith("\n"):
        raise bad("no final line end (truncated)")
    lines = text.splitlines()
    header = lines[0].split(",")
    if header != HEADERS[kind]:
        raise bad(f"unexpected header {lines[0][:80]!r}")
    rows = [ln.split(",") for ln in lines[1:]]
    want = ROWS_PER_DAY + CLOSING_ROWS[kind]
    if len(rows) != want:
        raise bad(f"{len(rows)} rows, expected {want}"
                  + (" (truncated)" if len(rows) < want else ""))
    need = [header.index(c) for c in REQUIRED[kind]]
    blank = []
    for i, row in enumerate(rows):
        label = GRID[i] if i < ROWS_PER_DAY else GRID[0]
        if len(row) != len(header):
            raise bad(f"row {i + 1} has {len(row)} fields, expected {len(header)}")
        if row[0] != label:
            raise bad(f"row {i + 1} is labelled {row[0]!r}, expected {label!r}")
        for cell in row[1:]:
            if cell == "":
                continue
            try:
                ok = math.isfinite(float(cell))
            except ValueError:
                ok = False
            if not ok:
                raise bad(f"row {label}: {cell[:20]!r} is not a number")
        if i < ROWS_PER_DAY and any(row[j] == "" for j in need):
            blank.append(label)
    return ROWS_PER_DAY, blank


def check_date(kind, day, resp, url, cache_dir):
    """The files hold no date, so check what does: the final URL, the
    Last-Modified header and the neighbouring cached days."""
    if resp.url != url:
        raise DayRejected(WRONG_DATE, f"{kind}: answered from {resp.url}")
    stamp = {k.lower(): v for k, v in resp.headers.items()}.get("last-modified")
    if stamp:
        try:
            modified = email.utils.parsedate_to_datetime(stamp).date()
        except (TypeError, ValueError):
            raise DayRejected(INVALID, f"{kind}: unreadable Last-Modified "
                                       f"{stamp[:40]!r}") from None
        if modified <= day:
            raise DayRejected(WRONG_DATE, f"{kind}: Last-Modified {modified} is "
                                          "not after the day it should hold")
    for step in (-1, 1):
        other = cache_path(cache_dir, kind, day + dt.timedelta(days=step))
        if other.exists() and other.read_bytes() == resp.body:
            raise DayRejected(WRONG_DATE, f"{kind}: body equals {other.name}")


def write_new(path, body):
    """Create `path` with `body`, atomically and without replacing anything:
    write a temporary file beside it, then hard-link it into place (a link
    fails if the name exists). The temporary file is always removed."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=".part")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(body)
            fh.flush()
            os.fsync(fh.fileno())
        os.link(tmp, path)
    finally:
        os.unlink(tmp)


def get_with_retry(url, fetch, sleep, pause):
    """Fetch one URL after a pause; retry a transport failure or a 5xx."""
    last = None
    for attempt in range(RETRIES + 1):
        sleep(pause * (1 + 3 * attempt))
        try:
            resp = fetch(url)
        except (OSError, ValueError) as e:      # URLError, timeout, bad read
            last = f"{type(e).__name__}: {e}"
            continue
        if resp.status >= 500:
            last = f"HTTP {resp.status}"
            continue
        return resp
    raise DayRejected(ERROR, f"request failed after {RETRIES + 1} attempts ({last})")


def fetch_day(day, cache_dir, fetch=http_get, sleep=time.sleep, pause=MIN_PAUSE_S):
    """Bring one day into the cache. Returns its Outcome; never raises for a
    bad day, and stores nothing unless both files pass every check."""
    paths = {k: cache_path(cache_dir, k, day) for k in KINDS}
    have = [k for k in KINDS if paths[k].exists()]
    if len(have) == len(KINDS):
        return Outcome(day, EXISTS, "", "", "already cached; not fetched")
    spring = day in {d for d, n in MW.dst_days(day, day)
                     if n == MW.SPRING_FORWARD_INTERVALS}
    bodies, blank = {}, set()
    try:
        for kind in KINDS:
            url = URL.format(ymd=f"{day:%Y%m%d}", kind=kind)
            resp = get_with_retry(url, fetch, sleep, pause)
            if resp.status == 404:
                raise DayRejected(UNAVAILABLE, f"{kind}: HTTP 404")
            if resp.status != 200:
                raise DayRejected(ERROR, f"{kind}: HTTP {resp.status}")
            _, gaps = validate(kind, day, resp.body)
            check_date(kind, day, resp, url, cache_dir)
            bodies[kind] = resp.body
            blank.update(gaps)
        unexpected = sorted(blank - SPRING_GAP) if spring else sorted(blank)
        if unexpected:
            raise DayRejected(
                INCOMPLETE, f"{len(unexpected)} blank interval(s): "
                + ", ".join(unexpected[:6]) + (" ..." if len(unexpected) > 6 else ""))
        for kind in have:
            if paths[kind].read_bytes() != bodies[kind]:
                raise DayRejected(CONFLICT, f"{paths[kind].name} is cached alone and "
                                            "differs from the source; left as it is")
        for kind in KINDS:
            if kind not in have:
                write_new(paths[kind], bodies[kind])
    except DayRejected as e:
        return Outcome(day, e.status, "", len(blank) or "", e.note)
    except FileExistsError as e:
        return Outcome(day, CONFLICT, "", "", f"appeared during the run: "
                                              f"{pathlib.Path(e.filename2 or '').name}")
    note = "02:00 hour blank as published (spring-forward)" if blank else ""
    if have:
        return Outcome(day, COMPLETED, ROWS_PER_DAY, len(blank) or "",
                       (f"added the file missing beside {paths[have[0]].name}. "
                        + note).strip())
    return Outcome(day, FETCHED, ROWS_PER_DAY, len(blank) or "", note)


def fetch_range(start, end, cache_dir, fetch=http_get, sleep=time.sleep,
                pause=MIN_PAUSE_S, out=print):
    """Fetch every day from `start` through `end` in date order, one request
    at a time, and print the per-day table. Returns the list of Outcomes."""
    out(f"{'date':10}  {'outcome':11}  {'rows':>4}  {'blank':>5}  note")
    outcomes = []
    for n in range((end - start).days + 1):
        o = fetch_day(start + dt.timedelta(days=n), cache_dir, fetch, sleep, pause)
        outcomes.append(o)
        out(f"{o.day.isoformat():10}  {o.status:11}  {o.rows!s:>4}  {o.blank!s:>5}  {o.note}")
    return outcomes


def summarize(outcomes, out=print):
    """Per-month counts by outcome, then the total."""
    months = collections.OrderedDict()
    for o in outcomes:
        months.setdefault(f"{o.day:%Y-%m}", collections.Counter())[o.status] += 1
    out("")
    for month, c in months.items():
        out(f"{month}: " + ", ".join(f"{c[s]} {s}" for s in sorted(c)))
    total = collections.Counter(o.status for o in outcomes)
    cached = sum(total[s] for s in IN_CACHE)
    out(f"total: {cached}/{len(outcomes)} requested day(s) in the cache ("
        + ", ".join(f"{total[s]} {s}" for s in sorted(total)) + ")")
    return cached


def parse_args(argv, today):
    p = argparse.ArgumentParser(
        description="Fetch raw CAISO per-day co2/demand files into the private "
                    "day-cache. Never overwrites a cached day.")
    p.add_argument("start", type=dt.date.fromisoformat, help="first day, YYYY-MM-DD")
    p.add_argument("end", type=dt.date.fromisoformat, nargs="?",
                   help="last day, YYYY-MM-DD (inclusive)")
    p.add_argument("--through-window", action="store_true",
                   help="end on the last day of analysis/model_window.py")
    p.add_argument("--pause", type=float, default=MIN_PAUSE_S,
                   help=f"seconds between requests (minimum {MIN_PAUSE_S:g})")
    a = p.parse_args(argv)
    if (a.end is None) == (not a.through_window):
        p.error("give an end date or --through-window, not both and not neither")
    if a.through_window:
        a.end = MW.END
    if a.end < a.start:
        p.error(f"the range ends {a.end} before it starts {a.start}")
    if a.end >= today:
        p.error(f"the range must end before today ({today}): CAISO completes a "
                "day's file after the day is over")
    if not a.pause >= MIN_PAUSE_S:
        p.error(f"--pause must be at least {MIN_PAUSE_S:g} s")
    return a


def main(argv=None, cache_dir=None, fetch=http_get, sleep=time.sleep, today=None):
    a = parse_args(argv, today or dt.date.today())
    cache_dir = pathlib.Path(cache_dir) if cache_dir else default_cache_dir()
    if not cache_dir.parent.is_dir():
        raise SystemExit(f"{cache_dir.parent} does not exist: the private "
                         "archive is not staged here; nothing fetched")
    cache_dir.mkdir(exist_ok=True)
    print(f"source: {URL.format(ymd='YYYYMMDD', kind='{co2,demand}')}")
    print(f"cache:  {cache_dir}")
    outcomes = fetch_range(a.start, a.end, cache_dir, fetch, sleep, a.pause)
    cached = summarize(outcomes)
    return 0 if cached == len(outcomes) else 1


if __name__ == "__main__":
    sys.exit(main())
