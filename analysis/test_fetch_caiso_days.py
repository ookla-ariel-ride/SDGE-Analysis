#!/usr/bin/env python3
"""Guards for fetch_caiso_days.py, the tool that fills the private CAISO
day-cache from the public per-day history files.

NO NETWORK. Every response here is built from the cache format (header, 288
five-minute rows, CRLF line ends, the closing 00:00 row of demand.csv) and
handed to the fetcher through its injectable `fetch`. The one case that
reaches http_get() replaces urllib's opener with a recorder.

The cases cover a normal day, both daylight-saving days, an empty response,
three wrong-date responses, truncated and malformed files, a cached day that
must not be overwritten, and failed downloads and writes that must leave no
partial file.

No private data; runs in CI.

Run from the repo root:  ./.venv/bin/python analysis/test_fetch_caiso_days.py
"""
import contextlib
import datetime as dt
import email.message
import io
import os
import pathlib
import sys
import tempfile
import urllib.error

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import suite_runner  # noqa: E402
import fetch_caiso_days as F  # noqa: E402
import model_window as MW  # noqa: E402

NORMAL = dt.date(2026, 8, 12)
SPRING = dt.date(2026, 3, 8)
FALL = dt.date(2026, 11, 1)
LATER = {"Last-Modified": "Tue, 01 Dec 2026 04:33:30 GMT", "Content-Type": "text/csv"}


def body(kind, seed=0, blank=(), rows=F.ROWS_PER_DAY, closing=None):
    """One response body in the cache format. `blank` names the Time labels
    whose values are all empty."""
    width = len(F.HEADERS[kind]) - 1
    lines = [",".join(F.HEADERS[kind])]
    for i, label in enumerate(F.GRID[:rows]):
        if label in blank:
            cells = [""] * width
        elif kind == "co2":
            cells = [str(80 + seed), "90", str(3000 + i), "0", str(-50 + i), "7"]
        else:
            cells = [str(26000 + i), "26500", str(25000 + i + seed), ""]
        lines.append(",".join([label] + cells))
    for _ in range(F.CLOSING_ROWS[kind] if closing is None else closing):
        lines.append("00:00,26874,26584,,")
    return ("\r\n".join(lines) + "\r\n").encode()


def url(kind, day):
    return F.URL.format(ymd=f"{day:%Y%m%d}", kind=kind)


class Source:
    """A fake public source: {url: Response | Exception | [those, in order]}.
    Records every URL asked for and every pause taken."""

    def __init__(self, table):
        self.table, self.asked, self.pauses = dict(table), [], []

    def fetch(self, u):
        self.asked.append(u)
        r = self.table[u]
        if isinstance(r, list):
            r = r.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    def sleep(self, s):
        self.pauses.append(s)


def good(day, seed=0, **kw):
    return {url(k, day): F.Response(200, url(k, day), LATER, body(k, seed, **kw))
            for k in F.KINDS}


def run_day(day, table, cache):
    src = Source(table)
    return F.fetch_day(day, cache, src.fetch, src.sleep), src


@contextlib.contextmanager
def cache_dir():
    with tempfile.TemporaryDirectory() as tmp:
        cache = pathlib.Path(tmp) / "1-raw-data" / "caiso_raw"
        cache.mkdir(parents=True)
        yield cache


def names(cache):
    return sorted(p.name for p in cache.iterdir())


def rejected(day, table, status, needle=""):
    """The day ends with `status`, and the cache directory stays empty."""
    with cache_dir() as cache:
        o, src = run_day(day, table, cache)
        assert o.status == status, (o.status, o.note)
        assert needle in o.note, o.note
        assert names(cache) == [], names(cache)
        return o, src


def case_a_normal_day_is_stored_byte_for_byte_under_the_cache_names():
    with cache_dir() as cache:
        table = good(NORMAL)
        o, src = run_day(NORMAL, table, cache)
        assert (o.status, o.rows, o.blank) == (F.FETCHED, 288, ""), o
        assert names(cache) == ["caiso_co2_20260812.csv", "caiso_demand_20260812.csv"]
        for kind in F.KINDS:
            stored = F.cache_path(cache, kind, NORMAL).read_bytes()
            assert stored == table[url(kind, NORMAL)].body
            lines = stored.split(b"\r\n")
            assert lines[0].decode().split(",") == F.HEADERS[kind]
            assert len(lines) - 2 == 288 + F.CLOSING_ROWS[kind]
        assert src.asked == [url("demand", NORMAL), url("co2", NORMAL)]
        assert src.pauses == [F.MIN_PAUSE_S] * 2, src.pauses
    return "a normal day is stored byte for byte as caiso_{co2,demand}_YYYYMMDD.csv"


def case_the_spring_forward_day_keeps_its_blank_hour_and_no_other_day_may():
    assert (SPRING, MW.SPRING_FORWARD_INTERVALS) in MW.dst_days(SPRING, SPRING)
    gap = [t for t in F.GRID if t.startswith("02:")]
    with cache_dir() as cache:
        table = good(SPRING, blank=gap)
        o, _ = run_day(SPRING, table, cache)
        assert (o.status, o.blank) == (F.FETCHED, 12), o
        assert "spring-forward" in o.note
        stored = F.cache_path(cache, "co2", SPRING).read_bytes()
        assert b"02:00,,,,,,\r\n" in stored and stored == table[url("co2", SPRING)].body
    rejected(NORMAL, good(NORMAL, blank=gap), F.INCOMPLETE, "12 blank interval(s)")
    o, _ = rejected(SPRING, good(SPRING, blank=gap + ["14:05"]), F.INCOMPLETE, "14:05")
    assert o.note.startswith("1 blank"), o.note
    return ("the spring-forward day is stored with its blank 02:00 hour; the same "
            "blank hour on another day, or a second gap that day, stores nothing")


def case_the_fall_back_day_is_the_flat_288_row_grid():
    assert (FALL, MW.FALL_BACK_INTERVALS) in MW.dst_days(FALL, FALL)
    with cache_dir() as cache:
        o, _ = run_day(FALL, good(FALL), cache)
        assert (o.status, o.rows, o.blank) == (F.FETCHED, 288, ""), o
    long = good(FALL)
    extra = body("co2")[:-2] + b"\r\n" + b"\r\n".join(
        f"01:{m:02d},80,90,3000,0,10,7".encode() for m in range(0, 60, 5)) + b"\r\n"
    long[url("co2", FALL)] = F.Response(200, url("co2", FALL), LATER, extra)
    rejected(FALL, long, F.INVALID, "300 rows, expected 288")
    return "the fall-back day is 288 rows with one 01:00 hour; a 300-row day is refused"


def case_an_empty_response_stores_nothing():
    for empty in (b"", b"\r\n", b"   \n"):
        table = good(NORMAL)
        table[url("co2", NORMAL)] = F.Response(200, url("co2", NORMAL), LATER, empty)
        rejected(NORMAL, table, F.INVALID, "empty response")
    head = (",".join(F.HEADERS["demand"]) + "\r\n").encode()
    table = good(NORMAL)
    table[url("demand", NORMAL)] = F.Response(200, url("demand", NORMAL), LATER, head)
    _, src = rejected(NORMAL, table, F.INVALID, "0 rows")
    assert src.asked == [url("demand", NORMAL)], "co2 was requested after a bad demand"
    return "an empty body or a header-only body stores nothing"


def case_a_response_for_another_date_stores_nothing():
    other = url("co2", NORMAL - dt.timedelta(days=1))
    table = good(NORMAL)
    table[url("co2", NORMAL)] = F.Response(200, other, LATER, body("co2"))
    rejected(NORMAL, table, F.WRONG_DATE, "answered from")

    early = dict(LATER, **{"Last-Modified": "Wed, 12 Aug 2026 23:00:00 GMT"})
    table = good(NORMAL)
    table[url("demand", NORMAL)] = F.Response(200, url("demand", NORMAL), early,
                                              body("demand"))
    rejected(NORMAL, table, F.WRONG_DATE, "Last-Modified 2026-08-12")

    table = good(NORMAL)
    table[url("co2", NORMAL)] = F.Response(200, url("co2", NORMAL),
                                           {"last-modified": "yesterday"}, body("co2"))
    rejected(NORMAL, table, F.INVALID, "unreadable Last-Modified")

    for step in (-1, 1):
        with cache_dir() as cache:
            near = NORMAL + dt.timedelta(days=step)
            o, _ = run_day(near, good(near, seed=5), cache)
            assert o.status == F.FETCHED
            o, _ = run_day(NORMAL, good(NORMAL, seed=5), cache)
            assert o.status == F.WRONG_DATE and "body equals" in o.note, o
            assert names(cache) == [f"caiso_co2_{near:%Y%m%d}.csv",
                                    f"caiso_demand_{near:%Y%m%d}.csv"]
    with cache_dir() as cache:      # no Last-Modified header: the other checks stand
        table = {u: r._replace(headers={}) for u, r in good(NORMAL).items()}
        assert run_day(NORMAL, table, cache)[0].status == F.FETCHED
    return ("a redirect to another day, a Last-Modified not after the day, and a "
            "copy of a neighbouring cached day each store nothing")


def case_a_truncated_or_malformed_file_stores_nothing():
    full = body("co2")
    variants = {
        "cut mid-line": (full[:len(full) // 2], "no final line end"),
        "cut at a line end": (b"\r\n".join(full.split(b"\r\n")[:200]) + b"\r\n",
                              "199 rows, expected 288 (truncated)"),
        "text in a value": (full.replace(b"00:10,80,", b"00:10,n/a,"), "is not a number"),
        "infinite value": (full.replace(b"00:10,80,", b"00:10,inf,"), "is not a number"),
        "wrong header": (full.replace(b"Biogas CO2", b"Biogas"), "unexpected header"),
        "short row": (full.replace(b"00:10,80,90,", b"00:10,80,"), "has 6 fields"),
        "off-grid time": (full.replace(b"\r\n00:10,", b"\r\n00:11,"), "labelled '00:11'"),
        "not text": (b"\xff\xfe" + full, "not UTF-8"),
        "an HTML page": (b"<html>\r\n<title>404</title>\r\n</html>\r\n", "unexpected header"),
    }
    for name, (bad, needle) in variants.items():
        table = good(NORMAL)
        table[url("co2", NORMAL)] = F.Response(200, url("co2", NORMAL), LATER, bad)
        try:
            rejected(NORMAL, table, F.INVALID, needle)
        except AssertionError as e:
            raise AssertionError(f"{name}: {e}") from None
    table = good(NORMAL)
    table[url("demand", NORMAL)] = F.Response(200, url("demand", NORMAL), LATER,
                                              body("demand", closing=0))
    rejected(NORMAL, table, F.INVALID, "288 rows, expected 289")
    return f"{len(variants) + 1} truncated or malformed bodies each store nothing"


def case_a_cached_day_is_never_fetched_or_overwritten():
    with cache_dir() as cache:
        for kind in F.KINDS:
            F.cache_path(cache, kind, NORMAL).write_bytes(b"the cached " + kind.encode())
        o, src = run_day(NORMAL, good(NORMAL), cache)
        assert o.status == F.EXISTS and src.asked == [] and src.pauses == [], (o, src.asked)
        for kind in F.KINDS:
            assert F.cache_path(cache, kind, NORMAL).read_bytes() == b"the cached " + kind.encode()
        # the write itself refuses an existing name, and removes its temp file
        target = F.cache_path(cache, "co2", NORMAL)
        try:
            F.write_new(target, b"replacement")
            raise AssertionError("write_new replaced an existing file")
        except FileExistsError:
            pass
        assert target.read_bytes() == b"the cached co2"
        assert names(cache) == ["caiso_co2_20260812.csv", "caiso_demand_20260812.csv"]
    return "a day with both files is skipped with no request, and write_new cannot replace a file"


def case_a_day_cached_as_one_file_is_completed_only_if_the_source_agrees():
    with cache_dir() as cache:
        table = good(NORMAL)
        F.cache_path(cache, "demand", NORMAL).write_bytes(table[url("demand", NORMAL)].body)
        o, _ = run_day(NORMAL, table, cache)
        assert o.status == F.COMPLETED and "caiso_demand_20260812.csv" in o.note, o
        assert F.cache_path(cache, "co2", NORMAL).read_bytes() == table[url("co2", NORMAL)].body
    with cache_dir() as cache:
        lone = F.cache_path(cache, "co2", NORMAL)
        lone.write_bytes(b"something else")
        o, _ = run_day(NORMAL, good(NORMAL), cache)
        assert o.status == F.CONFLICT and "left as it is" in o.note, o
        assert names(cache) == [lone.name] and lone.read_bytes() == b"something else"
    with cache_dir() as cache:      # the file appears between the check and the write
        real_link = os.link

        def racing_link(src, dst):
            pathlib.Path(dst).write_bytes(b"written by someone else")
            return real_link(src, dst)
        F.os.link = racing_link
        try:
            o, _ = run_day(NORMAL, good(NORMAL), cache)
        finally:
            F.os.link = real_link
        assert o.status == F.CONFLICT and "appeared during the run" in o.note, o
        assert names(cache) == ["caiso_demand_20260812.csv"]
        assert F.cache_path(cache, "demand", NORMAL).read_bytes() == b"written by someone else"
    return ("a half-cached day gains its missing file when the source matches, is left "
            "alone when it differs, and a file that appears mid-run is not replaced")


def case_a_failed_download_or_write_leaves_no_partial_file():
    down = urllib.error.URLError("connection reset")
    table = good(NORMAL)
    table[url("co2", NORMAL)] = [down, TimeoutError("timed out"), down]
    o, src = rejected(NORMAL, table, F.ERROR, "failed after 3 attempts")
    assert src.asked.count(url("co2", NORMAL)) == F.RETRIES + 1
    assert src.pauses[-3:] == [1.0, 4.0, 7.0], src.pauses

    table = good(NORMAL)
    table[url("co2", NORMAL)] = [F.Response(503, url("co2", NORMAL), {}, b"busy"), down,
                                 table[url("co2", NORMAL)]]
    with cache_dir() as cache:
        assert run_day(NORMAL, table, cache)[0].status == F.FETCHED

    for status, want in ((404, F.UNAVAILABLE), (403, F.ERROR), (500, F.ERROR)):
        table = good(NORMAL)
        table[url("demand", NORMAL)] = F.Response(status, url("demand", NORMAL), {},
                                                  b"<html>\r\n")
        _, src = rejected(NORMAL, table, want, "")
        assert url("co2", NORMAL) not in src.asked
        assert len(src.asked) == (F.RETRIES + 1 if status >= 500 else 1), src.asked

    with cache_dir() as cache:      # the disk refuses the link: no temp file stays
        real_link = os.link

        def no_link(src, dst):
            raise PermissionError(1, "refused", src, None, dst)
        F.os.link = no_link
        try:
            F.fetch_day(NORMAL, cache, Source(good(NORMAL)).fetch, lambda s: None)
            raise AssertionError("a refused write was reported as an outcome")
        except PermissionError:
            pass
        finally:
            F.os.link = real_link
        assert names(cache) == [], names(cache)
    return ("a dropped connection, a timeout, a 404, a 403, a 5xx and a refused write "
            "each leave the cache directory without a partial or temporary file")


def case_a_range_is_fetched_in_order_one_request_at_a_time_and_tabulated():
    days = [NORMAL + dt.timedelta(days=n) for n in range(4)]
    table = {}
    for n, day in enumerate(days):
        table.update(good(day, seed=n))
    table[url("demand", days[2])] = F.Response(404, url("demand", days[2]), {}, b"")
    with cache_dir() as cache:
        F.cache_path(cache, "co2", days[0]).write_bytes(b"x")
        F.cache_path(cache, "demand", days[0]).write_bytes(b"x")
        src, lines = Source(table), []
        outs = F.fetch_range(days[0], days[-1], cache, src.fetch, src.sleep,
                             pause=2.5, out=lines.append)
        assert [o.status for o in outs] == [F.EXISTS, F.FETCHED, F.UNAVAILABLE, F.FETCHED]
        assert src.asked == [url("demand", days[1]), url("co2", days[1]),
                             url("demand", days[2]),
                             url("demand", days[3]), url("co2", days[3])]
        assert src.pauses == [2.5] * 5, src.pauses
        assert len(lines) == 5 and lines[0].split() == ["date", "outcome", "rows", "blank", "note"]
        assert lines[3].split()[:2] == ["2026-08-14", "unavailable"]
        summary = []
        assert F.summarize(outs, summary.append) == 3
        assert "2026-08: 1 exists, 2 fetched, 1 unavailable" in summary
        assert summary[-1].startswith("total: 3/4 requested day(s) in the cache")
    return "a range runs in date order with a pause before every request and prints one row per day"


def _main(argv, cache, table, today=dt.date(2026, 12, 4)):
    src, out, err = Source(table), io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = F.main(argv, cache, src.fetch, src.sleep, today)
        except SystemExit as e:
            code = e.code
    return code, out.getvalue() + err.getvalue(), src


def case_the_command_line_takes_a_range_or_the_window_end_and_exits_nonzero_on_a_gap():
    two = {**good(NORMAL), **good(NORMAL + dt.timedelta(days=1), seed=1)}
    with cache_dir() as cache:
        code, text, _ = _main(["2026-08-12", "2026-08-13"], cache, two)
        assert code == 0 and "total: 2/2" in text and "outlook/history" in text, text
        gap = dict(two)
        gap[url("demand", NORMAL)] = F.Response(404, url("demand", NORMAL), {}, b"")
    with cache_dir() as cache:
        code, text, _ = _main(["2026-08-12", "2026-08-13"], cache, gap)
        assert code == 1 and "total: 1/2" in text, text
    with cache_dir() as cache:
        code, text, src = _main([MW.END.isoformat(), "--through-window"], cache,
                                good(MW.END), today=MW.END + dt.timedelta(days=30))
        assert code == 0 and src.asked[0] == url("demand", MW.END), (code, text)
        for argv, needle in (
                (["2026-08-12"], "not both and not neither"),
                (["2026-08-12", "2026-08-13", "--through-window"], "not both"),
                (["2026-08-13", "2026-08-12"], "before it starts"),
                (["2026-08-12", "2026-12-04"], "must end before today"),
                (["2026-08-12", "2026-08-13", "--pause", "0.2"], "at least 1"),
                (["2026-08-12", "2026-08-13", "--pause", "nan"], "at least 1"),
                (["12/08/2026", "2026-08-13"], "invalid")):
            code, text, src = _main(argv, cache, two)
            assert code == 2 and needle in text and src.asked == [], (argv, code, text)
        missing = cache.parent.parent / "absent" / "caiso_raw"
        code, text, src = _main(["2026-08-12", "2026-08-13"], missing, two)
        assert "not staged" in str(code) and src.asked == [] and not missing.parent.exists()
        fresh = cache.parent / "new_cache"
        code, _, _ = _main(["2026-08-12", "2026-08-12"], fresh, two)
        assert code == 0 and len(names(fresh)) == 2
    return ("the command line takes START END or START --through-window, refuses a bad "
            "range or a short pause before any request, and exits 1 when a day is missing")


def case_the_request_carries_the_date_and_a_generic_client_name_only():
    seen = []

    class Reply(io.BytesIO):
        status, headers = 200, email.message.Message()

        def geturl(self):
            return seen[-1].full_url

    def opener(req, timeout=None):
        seen.append(req)
        assert timeout == F.TIMEOUT_S
        if "demand" in req.full_url:
            raise urllib.error.HTTPError(req.full_url, 404, "Not Found",
                                         email.message.Message(), io.BytesIO(b"gone"))
        return Reply(b"payload")

    real = F.urllib.request.urlopen
    F.urllib.request.urlopen = opener
    try:
        ok = F.http_get(url("co2", NORMAL))
        gone = F.http_get(url("demand", NORMAL))
    finally:
        F.urllib.request.urlopen = real
    assert (ok.status, ok.body, ok.url) == (200, b"payload", url("co2", NORMAL))
    assert (gone.status, gone.body) == (404, b"gone")
    for req in seen:
        assert req.get_method() == "GET" and req.data is None
        assert req.full_url.startswith("https://www.caiso.com/outlook/history/20260812/")
        assert "?" not in req.full_url
        assert dict(req.header_items()) == {"User-agent": F.USER_AGENT, "Accept": "text/csv"}
    assert F.USER_AGENT == "caiso-day-fetcher/1.0"
    assert "@" not in F.USER_AGENT and "http" not in F.USER_AGENT
    assert F.MIN_PAUSE_S >= 1.0 and F.RETRIES <= 2
    return ("each request is a GET of the dated URL with a generic User-Agent and an "
            "Accept header: no query, no body, no cookie, no contact detail")


def case_the_cache_is_the_private_day_cache_under_the_repo_root():
    root = F.repo_root()
    assert (root / "analysis" / "fetch_caiso_days.py").is_file()
    assert F.default_cache_dir() == root / "private" / "1-raw-data" / "caiso_raw"
    assert F.cache_path("d", "co2", NORMAL).name == "caiso_co2_20260812.csv"
    assert F.GRID[0] == "00:00" and F.GRID[-1] == "23:55" and len(set(F.GRID)) == 288
    here = os.getcwd()
    with tempfile.TemporaryDirectory() as tmp:
        os.chdir(tmp)
        real = F.__file__
        F.__file__ = os.path.join(tmp, "fetch_caiso_days.py")
        try:
            F.repo_root()
            raise AssertionError("a root was found where there is none")
        except SystemExit as e:
            assert "repo root not found" in str(e)
        finally:
            F.__file__ = real
            os.chdir(here)
    return "the default cache is private/1-raw-data/caiso_raw under the repo root"


CASES = [
    case_a_normal_day_is_stored_byte_for_byte_under_the_cache_names,
    case_the_spring_forward_day_keeps_its_blank_hour_and_no_other_day_may,
    case_the_fall_back_day_is_the_flat_288_row_grid,
    case_an_empty_response_stores_nothing,
    case_a_response_for_another_date_stores_nothing,
    case_a_truncated_or_malformed_file_stores_nothing,
    case_a_cached_day_is_never_fetched_or_overwritten,
    case_a_day_cached_as_one_file_is_completed_only_if_the_source_agrees,
    case_a_failed_download_or_write_leaves_no_partial_file,
    case_a_range_is_fetched_in_order_one_request_at_a_time_and_tabulated,
    case_the_command_line_takes_a_range_or_the_window_end_and_exits_nonzero_on_a_gap,
    case_the_request_carries_the_date_and_a_generic_client_name_only,
    case_the_cache_is_the_private_day_cache_under_the_repo_root,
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
