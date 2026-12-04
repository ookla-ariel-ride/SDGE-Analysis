#!/usr/bin/env python3
"""Model-window consistency gate (issue #325): a PARTIAL move of the model year
must fail loudly.

WHAT THIS EXISTS TO STOP. Every modeled figure in the report is computed on one
365-day window of 15-minute meter data. The window is written down in many
places: as a field in the artifacts the generators write, and as a date, a day
count or an interval count in the sentences of the report and its documents.
Regenerate one artifact on a moved window and not the others, and the tree
describes two model years at once. Before this suite no check compared them.

THE AUTHORITY. data/behavior_rebuild.json key `window` (start, end, days). The
interval count, the daylight-saving days inside the window and the calendar
months it touches are derived from those three values. Nothing below types a
window date: every expectation is a template rendered from the authority, so a
complete move needs no edit here.

WHERE THE GENERATORS GET IT. analysis/model_window.py holds the window as two
typed dates, and every generator that slices, prints or counts the window
imports it; behavior_rebuild.py writes the authority from the frame it
selects. One case asserts that the module and the authority agree. A window
date typed in any other generator fails, listed or not.

FOUR SURFACES, ONE RULE: every date-shaped value is classified, or the suite
fails.

  ARTIFACT_RULES   every leaf (and every key) in data/*.json that holds a date,
                   every numeric leaf that equals the window's interval count,
                   and every day-count key that equals the window's day count.
  CSV_RULES        every column in data/*.csv that holds a date or a month.
  LITERALS         every date literal in a generator (analysis/*.py that is not
                   a test): date()/datetime()/Timestamp() calls and date text in
                   string constants, found by an AST scan; and every date in a
                   comment or docstring that equals a window date.
  SITES            every place in a tracked document that states the window.

Each entry belongs to one class, read off its template:

  model         must equal a value DERIVED from the authority. Its template
                holds a model placeholder such as <<start|iso>> or <<days>>.
  within-model  a hard-coded date that must lie INSIDE the window (a sample
                day, a rain event). It fails when the window moves past it.
  other         belongs to another named window (OTHER_WINDOWS: the bill
                corpus, the fixed bill audit, the meter export, a study's own
                window). The value must equal that window's SOURCE, and the
                entry names the window. A published bill date is checked
                against the bill CSVs.
  bound         every date lies between two derived dates.
  not-window    a single dated fact (a tariff effective date, a date a page
                was checked), spelled out, with its reason. If it equals a
                window date, the entry must say why it is not the window.

A model-class literal in generator CODE is a "window literal": a code site the
move must change. `--window-literals` prints the table: the two dates in
analysis/model_window.py. WINDOW_LITERAL_ENTRIES and WINDOW_LITERAL_DATES pin
its size, a new literal is reported as unlisted, and a listed one outside
that module is reported as misplaced. WINDOW_PROSE_LEFT names the comments
and docstrings that still print a window date, each with its reason.

THE PROBES. One case moves the authority IN MEMORY, three ways, and changes
nothing else: to PROBE_WINDOW (the issue #325 window), to a window one day
shorter, and to a window three years later. Every model-class entry on every
surface must be reported stale by a probe that changes its value, and no entry
of another window may be. A move by one year keeps the day count, and this one
keeps the interval count and the spring daylight-saving day, so the case
prints how many sites the issue #325 move itself reports.

KNOWN_INCONSISTENCIES. A place where the current tree already disagrees with
the convention of the other artifacts is not exempted and is not corrected
here. It is listed with its evidence, reported in the run, and counted; the
entry fails when the tree stops showing the inconsistency, so it cannot outlive
its cause.

BLOCKED_ON_INPUT. A study that cannot be rerun for the current model year
because an input for that year does not exist yet keeps the window it was last
run on. Its entries are classed under that study's own named window, and the
study is listed here, reported by name and counted on every run; the entry
fails when the artifact carries the model window again.

WHAT THIS CANNOT CATCH. (1) A window written with no date, day count or
interval count ("the trailing year"), and an artifact that holds no date at
all: data/hourly_profile.csv is 24 hour-of-day rows over the window and
records nothing this suite can compare. (2) A day count under a key outside
DAY_KEYS, or a count in an artifact string that carries no date. (3) A
generator that builds the window from numbers that are not a date literal (a
tuple of integers, `timedelta(days=365)`), and a date after a hyphen
("pre-2025-10-01"). (4) A date in a comment, a docstring or a document that is
neither a window date nor part of a date range. (5) Whether an "other"
window's SOURCE is right: the regeneration gate owns that. (6) Whether an
entry's reason is true: that is a reading made once, when the entry is
written. (7) A model-class template also matches after a COMPLETE move; it
does not prove the figures beside the date were recomputed.

PUBLIC INPUTS ONLY. Reads tracked, de-identified files; needs no private archive
and runs in CI.

Run from the repo root:  ./.venv/bin/python analysis/test_window_consistency.py
"""
import ast
import csv
import datetime as dt
import functools
import io
import json
import pathlib
import re
import sys
import tokenize

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "analysis"))
import suite_runner  # noqa: E402

AUTHORITY_FILE = "data/behavior_rebuild.json"
AUTHORITY_KEY = "window"

MONTHS = ["January", "February", "March", "April", "May", "June", "July",
          "August", "September", "October", "November", "December"]
_MON = (r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|"
        r"Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)")


# ---------------------------------------------------------------------------
# The authority and what is derived from it
# ---------------------------------------------------------------------------
class Window:
    """The model window: inclusive first and last local dates."""

    def __init__(self, start, end):
        self.start, self.end = start, end

    @property
    def days(self):
        return (self.end - self.start).days + 1

    @property
    def dst(self):
        """The US daylight-saving days inside the window, in date order: the
        second Sunday of March (92 intervals) and the first Sunday of November
        (100 intervals)."""
        out = []
        for year in range(self.start.year, self.end.year + 1):
            for month, nth, n in ((3, 2, 92), (11, 1, 100)):
                first = dt.date(year, month, 1)
                day = first + dt.timedelta(days=(6 - first.weekday()) % 7
                                           + 7 * (nth - 1))
                if self.start <= day <= self.end:
                    out.append((day, n))
        return sorted(out)

    @property
    def intervals(self):
        return 96 * self.days + sum(n - 96 for _, n in self.dst)

    @property
    def months(self):
        out, y, m = [], self.start.year, self.start.month
        while (y, m) <= (self.end.year, self.end.month):
            out.append(f"{y:04d}-{m:02d}")
            y, m = (y + 1, 1) if m == 12 else (y, m + 1)
        return out


def read_authority(root):
    w = json.loads((root / AUTHORITY_FILE).read_text())[AUTHORITY_KEY]
    start = dt.datetime.strptime(w["start"], "%Y-%m-%d %H:%M:%S")
    end = dt.datetime.strptime(w["end"], "%Y-%m-%d %H:%M:%S")
    assert start.time() == dt.time(0, 0), (
        f"{AUTHORITY_FILE}:{AUTHORITY_KEY}.start is not a midnight: {w['start']}")
    assert end.time() == dt.time(23, 45), (
        f"{AUTHORITY_FILE}:{AUTHORITY_KEY}.end is not the last 15-minute "
        f"interval of a day: {w['end']}")
    win = Window(start.date(), end.date())
    assert win.days == w["days"], (
        f"{AUTHORITY_FILE}:{AUTHORITY_KEY}.days is {w['days']} and its own "
        f"start and end span {win.days} days")
    return win


# The window issue #325 moves to, and a window one day shorter than the current
# one. Both are used only in memory, to prove that stale entries are reported.
PROBE_WINDOW = Window(dt.date(2025, 11, 26), dt.date(2026, 11, 25))


def _shortened(win):
    return Window(win.start, win.end - dt.timedelta(days=1))


# ---------------------------------------------------------------------------
# Other named windows. Each is read from ITS source; an entry of class "other"
# renders its expected value from here, so it moves when its own source moves.
# ---------------------------------------------------------------------------
def _json(root, rel):
    return json.loads((root / rel).read_text())


def _rows(root, rel):
    with open(root / rel, newline="") as fh:
        return list(csv.reader(fh))


def _parse_date(text):
    """A date from one printed token, or None."""
    text = text.strip()
    m = re.fullmatch(r"(\d{4})-(\d\d)-(\d\d)", text)
    if m:
        y, mo, d = map(int, m.groups())
    elif re.fullmatch(r"\d{8}", text):
        y, mo, d = int(text[:4]), int(text[4:6]), int(text[6:])
    elif re.fullmatch(r"\d{1,2}/\d{1,2}/\d{2,4}", text):
        mo, d, y = map(int, text.split("/"))
        y += 2000 if y < 100 else 0
    else:
        m = re.fullmatch(rf"({_MON})\.? (\d{{1,2}}), (\d{{4}})", text)
        if not m:
            return None
        mo = next(i for i, name in enumerate(MONTHS, 1)
                  if name.startswith(m.group(1)[:3]))
        d, y = int(m.group(2)), int(m.group(3))
    try:
        return dt.date(y, mo, d)
    except ValueError:
        return None


def _period(text):
    a, b = re.split(r"\s+-\s+", text.strip())
    return _parse_date(a), _parse_date(b)


def _bill_periods(root, rel):
    rows = _rows(root, rel)
    col = rows[0].index("period")
    return [_period(r[col]) for r in rows[1:]]


def _col(root, rel, name):
    rows = _rows(root, rel)
    i = rows[0].index(name)
    return [r[i] for r in rows[1:]]


def _span(pair):
    return _parse_date(pair[0]), _parse_date(pair[1])


OTHER_WINDOWS = {
    # name: (what it is, its source, loader -> (first date, last date))
    "audit": ("the fixed 13-period electric bill audit",
              "data/electric_bill_summary.csv, first period start to last "
              "period end",
              lambda r: (lambda p: (p[0][0], p[-1][1]))(
                  _bill_periods(r, "data/electric_bill_summary.csv"))),
    "stmts": ("the published electric statement dates",
              "data/bill_corpus_boundary.json published_statement_span",
              lambda r: _span(_json(r, "data/bill_corpus_boundary.json")
                              ["published_statement_span"])),
    "periods": ("the published electric service periods",
                "data/bill_corpus_boundary.json published_period_span",
                lambda r: _span(_json(r, "data/bill_corpus_boundary.json")
                                ["published_period_span"])),
    "gasstmts": ("the published gas statement dates",
                 "data/bill_periods_gas.csv statement_date",
                 lambda r: (lambda c: (_parse_date(min(c)), _parse_date(max(c))))(
                     _col(r, "data/bill_periods_gas.csv", "statement_date"))),
    "export": ("the meter-interval export that the bill audits read",
               "data/tou_audit_summary.json coverage.interval_start/"
               "interval_end",
               lambda r: (lambda c: (_parse_date(c["interval_start"]),
                                     _parse_date(c["interval_end"])))(
                   _json(r, "data/tou_audit_summary.json")["coverage"])),
    "union": ("the union of the staged meter exports",
              "data/nbc_bill_reconciliation.json interval_union",
              lambda r: (lambda u: (_parse_date(u["first_date"]),
                                    _parse_date(u["last_date"])))(
                  _json(r, "data/nbc_bill_reconciliation.json")
                  ["interval_union"])),
    "dsgs": ("the 2025 DSGS event season",
             "data/dsgs_event_calendar_2025.csv, first and last event date",
             lambda r: (lambda c: (min(c), max(c)))(
                 [d for d in (_parse_date(row[0]) for row in
                              _rows(r, "data/dsgs_event_calendar_2025.csv")
                              if row) if d])),
    "svc": ("the service-voltage telemetry study",
            "data/service_voltage.json study.first_local_date/last_local_date",
            lambda r: (lambda s: (_parse_date(s["first_local_date"]),
                                  _parse_date(s["last_local_date"])))(
                _json(r, "data/service_voltage.json")["study"])),
    "clean": ("the panel-cleaning study's daily production record",
              "data/cleaning_study_daily.csv, first and last date",
              lambda r: (lambda c: (_parse_date(c[0]), _parse_date(c[-1])))(
                  _col(r, "data/cleaning_study_daily.csv", "date"))),
    "peaks": ("the 2024 cleaning study's daily peak record",
              "data/cleaning_study_peaks_2024.csv, first and last date",
              lambda r: (lambda c: (_parse_date(c[0]), _parse_date(c[-1])))(
                  _col(r, "data/cleaning_study_peaks_2024.csv", "date"))),
    "wall": ("the wall-charger daily record",
             "data/wall_charger_daily.csv, first and last date",
             lambda r: (lambda c: (_parse_date(c[0]), _parse_date(c[-1])))(
                 _col(r, "data/wall_charger_daily.csv", "date"))),
    "gasmonths": ("the calendar months of the gas meter record",
                  "data/gas_monthly_therms.csv, first and last month",
                  lambda r: (lambda c: (_parse_date(c[0] + "-01"),
                                        _parse_date(c[-1] + "-01")))(
                      _col(r, "data/gas_monthly_therms.csv", "month"))),
    "enphase": ("the staged Enphase hourly series",
                "data/service_headroom.json gross_reconstruction."
                "pv_ceiling_basis_split, first and last covered hour",
                lambda r: (lambda s: (
                    _parse_date(s["enphase_coverage_first_hour"][:10]),
                    _parse_date(s["enphase_coverage_last_hour"][:10])))(
                    _json(r, "data/service_headroom.json")
                    ["gross_reconstruction"]["pv_ceiling_basis_split"])),
    "binding": ("the interval that sets the conservative service-load basis",
                "data/service_headroom.json gross_reconstruction."
                "max_upper_bound_binding_interval.timestamp_local",
                lambda r: (lambda t: (_parse_date(t[:10]), _parse_date(t[:10])))(
                    _json(r, "data/service_headroom.json")
                    ["gross_reconstruction"]["max_upper_bound_binding_interval"]
                    ["timestamp_local"])),
    "unsep": ("the TOU change dates the bill audit cannot separate, main "
              "scenario",
              "data/lifetime_payback.json tou_change.unseparated_dates.main",
              lambda r: (lambda u: (_parse_date(u["earliest"]),
                                    _parse_date(u["latest"])))(
                  _json(r, "data/lifetime_payback.json")["tou_change"]
                  ["unseparated_dates"]["main"])),
    "unsep2": ("the TOU change dates the bill audit cannot separate, without "
               "the March and April midday window",
               "data/lifetime_payback.json tou_change.unseparated_dates."
               "without_march_april_midday",
               lambda r: (lambda u: (_parse_date(u["earliest"]),
                                     _parse_date(u["latest"])))(
                   _json(r, "data/lifetime_payback.json")["tou_change"]
                   ["unseparated_dates"]["without_march_april_midday"])),
    "itc": ("the dated part of the 2024 production record",
            "data/lifetime_payback.json crossover.net_itc.date_bounds",
            lambda r: (lambda b: (_parse_date(b["dated_from"]),
                                  _parse_date(b["dated_through"])))(
                _json(r, "data/lifetime_payback.json")["crossover"]["net_itc"]
                ["date_bounds"])),
    # Three studies that are records of THEIR OWN period (issue #325): they
    # are not rerun when the model year moves, and each artifact is the source
    # of its own window.
    "dsgsstudy": ("the DSGS backtest's own study period: the meter record it "
                  "replayed the 2025 event season against. A record of that "
                  "study, not rerun for a later model year",
                  "data/dsgs_vpp_backtest.json measured_window.start/end",
                  lambda r: (lambda w: (_parse_date(w["start"]),
                                        _parse_date(w["end"])))(
                      _json(r, "data/dsgs_vpp_backtest.json")
                      ["measured_window"])),
    "sample": ("the retired sample-day carbon study's own analysis year "
               "(carbon_timing.py, archived in data/carbon_results.json)",
               "data/carbon_results.json household_inputs.window",
               lambda r: (lambda t: (_parse_date(t[0]), _parse_date(t[1])))(
                   re.findall(r"\d{4}-\d\d-\d\d",
                              _json(r, "data/carbon_results.json")
                              ["household_inputs"]["window"]))),
    "soil": ("the soiling study's own window. BLOCKED ON RAINFALL: the study "
             "is not regenerated for the current model year until a rain "
             "record for that year exists (BLOCKED_ON_INPUT)",
             "data/soiling_results.json meta.window",
             lambda r: (lambda w: (_parse_date(w[0]), _parse_date(w[1])))(
                 _json(r, "data/soiling_results.json")["meta"]["window"])),
    "spread": ("the dated rate prints of the TOU-spread study",
               "data/tou_spread.json window.first/last",
               lambda r: (lambda w: (_parse_date(w["first"]),
                                     _parse_date(w["last"])))(
                   _json(r, "data/tou_spread.json")["window"])),
}

MODEL_FACTS = ("start", "end", "days", "intervals", "dst1", "dst2", "fall",
               "spring")


def facts(root, win=None):
    """Every value a template may name. `win` overrides the authority in
    memory; the other windows are always read from their own sources."""
    win = win or read_authority(root)
    out = {"start": win.start, "end": win.end, "days": win.days,
           "intervals": win.intervals, "_win": win}
    for i, (day, n) in enumerate(win.dst, 1):
        out[f"dst{i}"] = day                      # in date order
        out["fall" if n > 96 else "spring"] = day
    for name, (_, _, load) in OTHER_WINDOWS.items():
        a, b = load(root)
        out[f"{name}.start"], out[f"{name}.end"] = a, b
        out[f"{name}.days"] = (b - a).days + 1
    return out


_PLACE = re.compile(r"<<([a-z0-9_.]+)([+-]\d+)?(?:\|([a-z0-9]+))?>>")


def _fmt(value, how):
    if isinstance(value, int):
        return f"{value:,}" if how == "comma" else str(value)
    d = value
    return {
        "iso": d.isoformat(),
        "long": f"{MONTHS[d.month - 1]} {d.day}, {d.year}",
        "abbr": f"{MONTHS[d.month - 1][:3]} {d.day}, {d.year}",
        "md": f"{MONTHS[d.month - 1][:3]} {d.day}",
        "mdlong": f"{MONTHS[d.month - 1]} {d.day}",
        "monyr": f"{MONTHS[d.month - 1][:3]} {d.year}",
        "monthyr": f"{MONTHS[d.month - 1]} {d.year}",
        "month": MONTHS[d.month - 1],
        "us": f"{d.month}/{d.day}/{d.year % 100:02d}",
        "us4": f"{d.month}/{d.day}/{d.year}",
        "us0": f"{d.month:02d}/{d.day:02d}/{d.year}",
        "args": f"{d.year}, {d.month}, {d.day}",
        "argsc": f"{d.year},{d.month},{d.day}",
        "ym": f"{d.year:04d}-{d.month:02d}",
        "compact": d.strftime("%Y%m%d"),
        "year": str(d.year),
    }[how or "iso"]


def render(template, f):
    def one(m):
        name, off, how = m.groups()
        if name not in f:
            raise KeyError(f"template names an unknown fact <<{name}>>")
        value = f[name]
        if off:
            value = value + (dt.timedelta(days=int(off))
                             if isinstance(value, dt.date) else int(off))
        return _fmt(value, how)
    return _PLACE.sub(one, template)


def klass(*templates):
    """model / other:<names> / not-window, read off the placeholders used."""
    names = {m.group(1) for t in templates for m in _PLACE.finditer(t)}
    if names & set(MODEL_FACTS):
        return "model"
    others = sorted({n.split(".")[0] for n in names})
    return "other:" + "+".join(others) if others else "not-window"


# ---------------------------------------------------------------------------
# Date tokens
# ---------------------------------------------------------------------------
_TOKEN = re.compile(
    r"(?<![\d-])(?:19|20)\d\d-\d\d-\d\d(?![\d])"
    r"|(?<![\d/.])\d{1,2}/\d{1,2}/(?:\d{4}|\d{2})(?![\d/%])"
    rf"|\b{_MON}\.? \d{{1,2}}, \d{{4}}\b")
_YM = re.compile(r"(?:19|20)\d\d-(?:0[1-9]|1[0-2])")


@functools.lru_cache(maxsize=None)
def date_tokens(text):
    """((start, end, text, date), ...) for every full date printed in `text`."""
    out = []
    for m in _TOKEN.finditer(text):
        d = _parse_date(m.group())
        if d:
            out.append((m.start(), m.end(), m.group(), d))
    return tuple(out)


def _spans(text, fragment):
    out, i = [], text.find(fragment)
    while i >= 0:
        out.append((i, i + len(fragment)))
        i = text.find(fragment, i + 1)
    return out


def _covered(span, spans):
    return any(a <= span[0] and span[1] <= b for a, b in spans)


class Finding:
    """One thing a check reports. `tag` is stale (an entry's value is not the
    derived one), unlisted (nothing classifies it), coincide (a not-window
    value equals a window date) or broken (an entry matches nothing)."""

    def __init__(self, site, tag, message):
        self.site, self.tag, self.message = site, tag, message

    def __str__(self):
        return f"[{self.tag}] {self.site}: {self.message}"


# ---------------------------------------------------------------------------
# Surface 1 and 2: artifacts (data/*.json and data/*.csv)
# ---------------------------------------------------------------------------
# Day-count keys: a numeric leaf under one of these that equals the window's
# day count must be classified. A numeric leaf under ANY key that equals the
# window's interval count must be classified.
DAY_KEYS = {"days", "n_days", "window_days", "statement_days"}


def EQ(template):
    """The leaf equals the rendered template."""
    return ("eq", (template,))


def HAS(*templates):
    """A string that carries dates inside prose: every rendered fragment occurs
    in it, and every date it prints lies inside one of the fragments."""
    return ("has", templates)


def SERIES(first, last, n=None, field=None):
    """A list (or the keys of a dict) of dates: first, last and, where given,
    the number of distinct values. None leaves that end unchecked. Values
    that are not dates (a header, a total row) are skipped."""
    return ("series", (first, last, n, field))


def MONTHSET(first="<<start|ym>>", last="<<end|ym>>"):
    """Every YYYY-MM string in the subtree (keys and values): together, exactly
    the calendar months from `first` to `last`."""
    return ("months", (first, last))


def RANGE(lo, hi):
    """Every date in the subtree lies from `lo` to `hi`, both included."""
    return ("range", (lo, hi))


# Every date in the subtree is a published bill date: a statement date or the
# first or last day of a service period in data/bill_periods_electric.csv or
# data/bill_periods_gas.csv. Class other:bill, verified against that source.
BILL = ("bill", ())


def BILLS(*also):
    """BILL, plus the named ISO dates the statements print that are not
    themselves bill dates (a future true-up date)."""
    return ("bill", also)


def NOT(window_date_is=None):
    """Not a window. A date in the subtree that equals a model-window date is a
    finding unless `window_date_is` says why it is not the window."""
    return ("not", (window_date_is,))


def _pattern(glob):
    return re.compile(".*".join(re.escape(p) for p in glob.split("*")))


def _strings(node):
    if isinstance(node, dict):
        for k, v in node.items():
            yield str(k)
            yield from _strings(v)
    elif isinstance(node, list):
        for v in node:
            yield from _strings(v)
    elif isinstance(node, str):
        yield node


@functools.lru_cache(maxsize=None)
def _is_dated(text):
    text = text.strip()
    return (bool(date_tokens(text)) or bool(_YM.fullmatch(text))
            or bool(re.fullmatch(r"20\d{6}", text) and _parse_date(text)))


def bill_dates(root):
    out = set()
    for rel in ("data/bill_periods_electric.csv", "data/bill_periods_gas.csv"):
        rows = _rows(root, rel)
        s, p = rows[0].index("statement_date"), rows[0].index("period")
        for r in rows[1:]:
            out.add(_parse_date(r[s]))
            out.update(_period(r[p]))
    return out


def _values(node, field):
    if isinstance(node, dict):
        return [str(k) for k in node]
    return [str(x[field]) if field else str(x) for x in node]


def _scalar(node):
    if isinstance(node, float) and node == int(node):
        return str(int(node))
    return str(node)


def _apply(rule, node, site, f, bills, out):
    (kind, spec), win = rule[1], f["_win"]
    if kind == "eq":
        want, got = render(spec[0], f), _scalar(node)
        if got != want:
            out.append(Finding(site, "stale", f"states {got!r}; derived value "
                                              f"is {want!r}"))
        return klass(spec[0])
    if kind == "has":
        text, spans = str(node), []
        for t in spec:
            hit = _spans(text, render(t, f))
            if not hit:
                out.append(Finding(site, "stale", f"does not state "
                                                  f"{render(t, f)!r}"))
            spans += hit
        for a, b, tok, _ in date_tokens(text):
            if not _covered((a, b), spans):
                out.append(Finding(site, "unlisted", f"prints {tok!r}, which "
                                   "no fragment of its entry covers"))
        return klass(*spec)
    if kind == "series":
        first, last, n, field = spec
        vals = [v for v in _values(node, field) if _is_dated(v)]
        got = (vals[0], vals[-1]) if vals else (None, None)
        want = tuple(g if t is None else render(t, f)
                     for t, g in zip((first, last), got))
        if got != want or not vals:
            out.append(Finding(site, "stale", f"runs {got[0]}..{got[1]}; "
                               f"derived extent is {want[0]}..{want[1]}"))
        if n is not None and str(len(set(vals))) != render(n, f):
            out.append(Finding(site, "stale", f"holds {len(set(vals))} distinct "
                               f"values; derived count is {render(n, f)}"))
        return klass(first or "", last or "", n or "")
    if kind == "months":
        first, last = spec
        a, b = render(first, f), render(last, f)
        ya, ma, yb, mb = int(a[:4]), int(a[5:]), int(b[:4]), int(b[5:])
        want = [f"{y:04d}-{m:02d}" for y in range(ya, yb + 1)
                for m in range(1, 13) if (ya, ma) <= (y, m) <= (yb, mb)]
        got = sorted({v.strip() for v in _strings(node)
                      if _YM.fullmatch(v.strip())})
        if got != want:
            out.append(Finding(site, "stale", f"months {got[:1]}..{got[-1:]} "
                               f"({len(got)}); derived months are {want[0]}.."
                               f"{want[-1]} ({len(want)})"))
        return klass(first, last)
    tokens = [t for s in _strings(node) for t in date_tokens(s)]
    tokens += [(0, 8, s, _parse_date(s)) for s in _strings(node)
               if re.fullmatch(r"20\d{6}", s.strip()) and _parse_date(s)]
    if kind == "range":
        lo, hi = _parse_date(render(spec[0], f)), _parse_date(render(spec[1], f))
        bad = sorted({t[2] for t in tokens if not lo <= t[3] <= hi})
        if bad or not tokens:
            out.append(Finding(site, "stale", f"{bad[:3] or 'no date'} lies "
                               f"outside {lo}..{hi}"))
        both = klass(spec[0]) == klass(spec[1]) == "model"
        return "within-model" if both else "bound:" + klass(*spec)
    if kind == "bill":
        also = {_parse_date(x) for x in spec}
        bad = sorted({t[2] for t in tokens if t[3] not in bills | also})
        if bad:
            out.append(Finding(site, "stale", f"{bad[:3]} is not a published "
                               "bill date"))
        if not tokens:
            out.append(Finding(site, "broken", "its BILL entry finds no date"))
        return "other:bill"
    if kind == "not":
        if spec[0] is None:
            edge = {win.start, win.end, win.end + dt.timedelta(days=1)}
            hit = sorted({t[2] for t in tokens if t[3] in edge})
            if hit:
                out.append(Finding(site, "coincide", f"{hit} equals a "
                                   "model-window date under a not-window entry"))
        return "not-window"
    raise ValueError(kind)


def _tables(root):
    """{relative file: parsed content}. A CSV becomes {column: [values]}."""
    out = {}
    for p in sorted((root / "data").glob("*.json")):
        out[p.name] = json.loads(p.read_text())
    for p in sorted((root / "data").glob("*.csv")):
        rows = _rows(root, f"data/{p.name}")
        head = rows[0]
        names = [h if h and not head[0].startswith("#") else f"col{i}"
                 for i, h in enumerate(head)]
        out[p.name] = {n: [r[i] for r in rows[1:] if i < len(r)]
                       for i, n in enumerate(names)}
    return out


_INDEX = re.compile(r"#(\d+)")


def check_artifacts(root, f, rules=None, tables=None):
    """(findings, {site: (class, kind)}, {rule index: matches}) for data/."""
    rules = ARTIFACT_RULES if rules is None else rules
    compiled = [(_pattern(r[0]), r) for r in rules]
    bills, win = bill_dates(root), f["_win"]
    out, sites, used, cache = [], {}, {}, {}

    def find(site):
        key = _INDEX.sub(lambda m: "#" + min(m.group(1), "2", key=int), site)
        if key not in cache:
            cache[key] = next((i for i, (rx, _) in enumerate(compiled)
                               if rx.fullmatch(key)), None)
        return cache[key]

    def visit(node, name, path):
        site = f"data/{name}::" + ".".join(path)
        i = find(site)
        if i is not None and compiled[i][1][1][0] in ("has", "range", "bill") \
                and not any(_is_dated(x) for x in _strings(node)):
            i = None            # a wildcard entry reaches a value with no date
        if i is not None:
            used[i] = used.get(i, 0) + 1
            sites[site] = (_apply(compiled[i][1], node, site, f, bills, out),
                           compiled[i][1][1][0])
            return
        if isinstance(node, dict):
            if any(_is_dated(str(k)) for k in node):
                out.append(Finding(site, "unlisted", "a mapping keyed by dates "
                                   "that no entry classifies"))
            for k, v in node.items():
                visit(v, name, path + [str(k)])
        elif isinstance(node, list):
            for n, v in enumerate(node):
                visit(v, name, path + [f"#{n}"])
        elif isinstance(node, str):
            if _is_dated(node):
                out.append(Finding(site, "unlisted", f"holds {node[:70]!r}, "
                                   "which no entry classifies"))
        elif isinstance(node, (int, float)) and not isinstance(node, bool):
            leaf = path[-1] if path else ""
            if node == win.intervals or (leaf in DAY_KEYS and node == win.days):
                out.append(Finding(site, "unlisted", f"holds {node}, the "
                                   "window's count, and no entry classifies it"))

    for name, content in (tables or _tables(root)).items():
        visit(content, name, [])
    return out, sites, used


def _in(name, *entries):
    return [(f"data/{name}::{path}", spec, why) for path, spec, why in entries]


_S, _E = "<<start|iso>>", "<<end|iso>>"
_WIN = "the model window, as this artifact records it"
_STMT = "bill statement records"
_CITE = "a dated citation, fetch date or record date, not a window"
_FETCH = ("the day a source was captured or a study was run; a record of that "
          "day, which the window does not set")

ARTIFACT_RULES = (
    # ---- the authority, and the artifacts that restate the model window ----
    _in("behavior_rebuild.json",
        ("window.start", EQ("<<start|iso>> 00:00:00"), "the authority"),
        ("window.end", EQ("<<end|iso>> 23:45:00"), "the authority"),
        ("window.days", EQ("<<days>>"), "the authority"),
        ("baseline.actual_billed_window.start", EQ("<<audit.start|iso>>"),
         "the audited-bill window quoted beside the model baseline"),
        ("baseline.actual_billed_window.end", EQ("<<audit.end|iso>>"),
         "the audited-bill window quoted beside the model baseline"),
        ("baseline.actual_billed_window.days", EQ("<<audit.days>>"),
         "day count of the audited-bill window"),
        ("note", HAS("<<audit.start|iso>> through <<audit.end|iso>>"),
         "names the audited-bill window as distinct from the model window"))
    + _in("bill_corpus_boundary.json",
          ("export.span", BILL, "span of the billing-history export"),
          ("published_statement_span",
           SERIES("<<stmts.start|iso>>", "<<stmts.end|iso>>"),
           "source of the statement-date span"),
          ("published_period_span",
           SERIES("<<periods.start|iso>>", "<<periods.end|iso>>"),
           "source of the service-period span"),
          ("gas_corpus.published_period_span", BILL, "gas service-period span"),
          ("window_coverage.window", SERIES(_S, _E), _WIN),
          ("window_coverage.window_days", EQ("<<days>>"), _WIN))
    + _in("carbon_dispatch_tradeoff.json",
          ("coverage.days_interpolated_month_hour_mean", NOT(),
           "the CAISO day with no published data"),
          ("caveat.#*", NOT(), "names the CAISO day with no published data"),
          ("threshold.tou_interval_counts.total", EQ("<<intervals>>"),
           "interval count of the model window"))
    + _in("carbon_fullyear_results.json",
          ("source.fetched", NOT(), _FETCH),
          ("coverage.analysis_year",
           EQ("<<start|iso>> .. <<end|iso>> (<<days>> days)"), _WIN),
          ("coverage.covered_dates", SERIES(_S, _E), _WIN),
          ("coverage.missing_dates", NOT(),
           "the CAISO day with no published data"),
          ("household_inputs.window",
           EQ("<<start|iso>> .. <<end|iso>> (<<days>> days)"), _WIN),
          ("coverage.coverage_achieved",
           HAS("Fall-back day <<fall|iso>>", "Spring-forward day <<spring|iso>>"),
           "names the daylight-saving days inside the model window"),
          ("caveats", HAS("on both <<fall|iso>> (fall-back) and <<spring|iso>> "
                          "(spring-forward)", "and <<spring|iso>> is "
                          "interpolated"),
           "names the daylight-saving days inside the model window"))
    + _in("carbon_results.json",
          ("source.fetched", NOT("the day the four sample days were fetched"),
           _FETCH),
          ("household_inputs.window",
           HAS("<<sample.start|iso>> .. <<sample.end|iso>>"),
           "source of the retired sample-day study's own analysis year"),
          ("caveats", RANGE("<<sample.start|iso>>", "<<sample.end|iso>>"),
           "names one of the four sample days"),
          ("source.sample_days",
           RANGE("<<sample.start|iso>>", "<<sample.end|iso>>"),
           "the four seasonal sample days, chosen inside that study's year"))
    + _in("dsgs_vpp_backtest.json",
          ("events_in_window.dates",
           RANGE("<<dsgsstudy.start|iso>>", "<<dsgsstudy.end|iso>>"),
           "the DSGS event days inside the backtest's own study period"),
          ("events_outside_window.pre_window_dates",
           RANGE("<<dsgs.start|iso>>", "<<dsgsstudy.start-1|iso>>"),
           "the DSGS event days before the backtest's own study period"),
          ("hour_detail",
           RANGE("<<dsgsstudy.start|iso>>", "<<dsgsstudy.end|iso>>"),
           "the DSGS event hours inside the backtest's own study period"),
          ("measured_window.start", EQ("<<dsgsstudy.start|iso>>"),
           "source of the backtest's own study period"),
          ("measured_window.end", EQ("<<dsgsstudy.end|iso>>"),
           "source of the backtest's own study period"),
          ("events_outside_window.season_2026_note",
           HAS("(through <<dsgsstudy.end|iso>>)"),
           "names the last day of the backtest's own study period"),
          ("partial_season_caveat",
           HAS("ONLY <<dsgsstudy.start|iso>> through <<dsgs.end|iso>>",
               "before <<dsgsstudy.start|iso>> are excluded"),
           "the part of the 2025 DSGS season inside the backtest's own study "
           "period"),
          ("second_program_year_event_list_2024.replayable_note",
           HAS("(starts <<dsgsstudy.start|iso>>)"),
           "names the first day of the backtest's own study period"),
          ("grandfathering_interaction_finding", NOT(), _CITE),
          ("second_program_year_event_list_2024.source", NOT(), _CITE),
          ("second_program_year_event_list_2024.statewide_2hr_event_dates",
           NOT(), "2024 event days, before the meter record"))
    + _in("gross_import_decomposition.json",
          ("meta.bill_periods_compared", BILL, _STMT),
          ("bill_ground_truth", BILL, _STMT),
          ("production.trailing_year_window", SERIES(_S, _E), _WIN),
          ("meta.data_sources",
           HAS("(<<start|iso>>..<<end|iso>> daily production)",
               "(usage.csv, <<export.start|iso>>..<<export.end|iso>>)"),
           "names the model window and the meter-export span"),
          ("production.estimate_basis", HAS("both start <<start|iso>>"),
           "names the first model-window day"),
          ("ev_attribution.caveat",
           HAS("covers <<export.start|iso>>..<<export.end|iso>>"),
           "names the meter-export span"),
          ("degradation.single_event_soiling_basis", NOT(),
           "the day of the 2024 panel cleaning"),
          ("temperature_sensitivity.window", SERIES(_S, _E), _WIN))
    + _in("lifetime_payback.json",
          ("basis", HAS("rolling <<days>> days ending <<end|iso>>",
                        "production before 2026-03-01"),
           "the model window, stated by its day count and last day"),
          ("*data_through", EQ(_E), "last day of the model window"),
          ("tou_change", NOT(), "the day the TOU windows changed"),
          ("*crossing_date_*", NOT("a computed crossover date"),
           "a result: the day cumulative value crosses cost"),
          ("*.change_date", NOT(), "a TOU change-date case"),
          ("*.gross.date", NOT("a computed crossover date"),
           "a result: the day cumulative value crosses cost"),
          ("old_tou_windows", NOT(), "the day the TOU windows changed"),
          ("*net_itc.date_b*", NOT(), "bounds on a 2024 crossover date"))
    + _in("marginal_capacity_value.json",
          ("window.start", EQ(_S), _WIN), ("window.end", EQ(_E), _WIN),
          ("window.days", EQ("<<days>>"), _WIN),
          ("window.excluded_dst_days",
           SERIES("<<dst1|iso>>", "<<dst2|iso>>", "2"),
           "the daylight-saving days inside the model window"),
          ("verdict_check.tariff_rule", NOT(), _CITE),
          ("per_added_kw.monthly_delta_usd", MONTHSET(),
           "one bill per calendar month of the model window"))
    + _in("nem3_grandfathering.json",
          ("window.start", EQ("<<start|iso>> 00:00:00"), _WIN),
          ("window.end", EQ("<<end|iso>> 23:45:00"), _WIN),
          ("window.days", EQ("<<days>>"), _WIN),
          ("household.nem_version", NOT(), "permission-to-operate date"),
          ("actual_billed_anchor.window", BILL, "the audited bill periods"),
          ("nem2.label", HAS("<<audit.start|iso>> through <<audit.end|iso>>",
                             "<<start|iso>> through <<end|iso>>"),
           "names the bill-audit window and the model window side by side"),
          ("export_credit_shape.cea_bonus_source", NOT(), _FETCH))
    + _in("perfect_foresight_dispatch.json",
          ("lp_info.n_intervals", EQ("<<intervals>>"),
           "interval count of the model window"),
          ("*.n_days", EQ("<<days>>"), "day count of the model window"))
    + _in("portable_equipment.json",
          ("window.window_start", EQ(_S), _WIN),
          ("window.window_end", EQ(_E), _WIN),
          ("window.interval_count", EQ("<<intervals>>"), _WIN),
          ("sources", NOT(), "the day each vendor page was checked"),
          ("costs.*date", NOT(), "price and exchange-rate reference days"),
          ("*.monthly", MONTHSET(),
           "one bill per calendar month of the model window"))
    + _in("extended_results.json",
          ("tornado_battery.dsgs_excluded_note",
           HAS("<<dsgsstudy.start|iso>>..<<dsgs.end|iso>>",
               "(<<start|iso>>..<<end|iso>>)"),
           "the backtest's own study period, read from its record, and the "
           "model window it ends before"))
    + _in("portable_solar_storage.json",
          ("present_2026_nbt_sensitivity.observation_window.start", EQ(_S), _WIN),
          ("present_2026_nbt_sensitivity.observation_window.end", EQ(_E), _WIN),
          ("present_2026_nbt_sensitivity.observation_window.days",
           EQ("<<days>>"), _WIN),
          ("present_2026_nbt_sensitivity.observation_window.interval_count",
           EQ("<<intervals>>"), _WIN),
          ("present_2026_nbt_sensitivity.rate_provenance.inherited_cea_source",
           NOT(), _FETCH),
          ("*study_date", NOT(), _FETCH),
          ("provenance.window_start", EQ(_S), _WIN),
          ("provenance.window_end", EQ(_E), _WIN),
          ("provenance.interval_count", EQ("<<intervals>>"), _WIN),
          ("provenance.dst_pv_excluded_dates",
           SERIES("<<dst1|iso>>", "<<dst2|iso>>", "2"),
           "the daylight-saving days inside the model window"),
          ("installed_baseline.battery_ownership_evidence", NOT(), _CITE),
          ("assumptions.equipment_price", NOT(), _CITE),
          ("decision_support.candidate_allowances", NOT(),
           "the day each vendor page was checked"),
          ("decision_support.operating_cases", MONTHSET(),
           "the calendar months of the model window, split by season"),
          ("chart_data.basis.window_start", EQ(_S), _WIN),
          ("chart_data.basis.window_end", EQ(_E), _WIN),
          ("*.monthly*", MONTHSET(),
           "one figure per calendar month of the model window"))
    + _in("quiet_night_floor.json",
          ("night_floor.daily_series",
           SERIES(_S, _E, "<<days>>", field="date"),
           "one night per model-window day"),
          ("window.start", EQ(_S), _WIN),
          ("window.end", EQ(_E), _WIN),
          ("night_floor.issue_114_investigation.july_boundary_nights", NOT(),
           "two nights named in an investigation of the July boundary"),
          ("pricing.reconciliation.sign_flip_buckets", NOT(),
           "the months where two pricing methods differ in sign"))
    + _in("report_data.json",
          ("monthly.labels", MONTHSET(),
           "chart labels: the calendar months of the model window"))
    + _in("reprice_by_vintage.json",
          ("meta.bill_window",
           SERIES("<<audit.start|iso>>", "<<audit.end|iso>>"),
           "the audited-bill window"),
          ("meta.native_window", SERIES(_S, _E), _WIN),
          ("per_period", BILL, _STMT),
          ("notes.residual_concentration.window_change_date", NOT(),
           "the day the TOU windows changed"),
          ("notes.residual_concentration.periods_*", BILL, _STMT),
          ("notes.fixed_charge_vintage_note", NOT(), "tariff effective date"),
          ("notes.residual_concentration.note", NOT(),
           "the day the TOU windows changed"))
    + _in("soiling_results.json",
          ("meta.window", SERIES("<<soil.start|iso>>", "<<soil.end|iso>>"),
           "source of the soiling study's own window (blocked on rainfall)"),
          ("*.events", RANGE("<<soil.start|iso>>", "<<soil.end|iso>>"),
           "the rain events inside the soiling study's own window"),
          ("*.monthly_median_clearday_perf_kwh_per_kwhm2",
           MONTHSET("<<soil.start|ym>>", "<<soil.end|ym>>"),
           "one figure per calendar month of the soiling study's own window"),
          ("annual_economics.caveat", NOT(),
           "the day of the 2024 panel cleaning"),
          ("sanity_check_2024_cleaning.cleaning_date", NOT(),
           "the day of the 2024 panel cleaning"),
          ("sanity_check_2024_cleaning.last_ge5mm_rain_before", NOT(),
           "a 2024 rain day"))
    + _in("uncertainty_results.json",
          ("inputs.production_measurement_spread.stats.days", EQ("<<days>>"),
           "days of the three-way production comparison, one per window day"))
    # ---- other windows and dated facts ----
    + _in("all_electric_endgame.json",
          ("fixed_charge_check.bill_evidence", BILL, _STMT),
          ("gas_usage_by_period_kind.statement_period_therms", BILL, _STMT),
          ("gas_usage_by_period_kind.calendar_month_meter_therms.months",
           MONTHSET("<<gasmonths.start|ym>>", "<<gasmonths.end|ym>>"),
           "the calendar months of the gas meter record"),
          ("gas_usage_by_period_kind.calendar_month_meter_therms.partial_months",
           SERIES("<<gasmonths.start|ym>>", "<<gasmonths.end|ym>>", "2"),
           "the first and last, partial, months of the gas meter record"),
          ("gas_usage_by_period_kind.calendar_month_meter_therms.*_month.month",
           NOT(), "one calendar month, a result"),
          ("*.by_statement", BILL, _STMT),
          ("fixed_charge_check.regression.note",
           HAS("statement dates <<gasstmts.start|iso>> through "
               "<<gasstmts.end|iso>>"), "names the gas statement-date span"),
          ("gas_end_use_enumeration.independent_bill_cross_check.note", BILL,
           "names the first and last of the 12 audited gas statements"),
          ("price_basis.*.electricity", NOT(), "tariff effective date"),
          ("price_basis.matched_june2026_basis.gas", NOT(),
           "tariff effective date and the gas statement that carries it"),
          # No entry for water_heater_electric_schedule.placed_on_electric_days
          # or .statement_days_outside_the_electric_window: both are empty
          # lists while the audit year and the model window are the same
          # days. If they diverge again the dates there are reported as
          # unlisted, and the entries return (statement days outside the
          # model window, and the window days they are placed on).
          ("therm_allocation.water_heater_electric_schedule.statement_days",
           NOT(), "day count of the audited gas statements"),
          ("meter_removal_research", NOT(), _CITE),
          ("price_basis.matched_june2026_basis.gas_rate_source_rows", BILL, _STMT),
          ("price_basis.matched_june2026_basis.gas_statement_selection.s*",
           BILL, _STMT),
          ("*.electricity_rate_effective_date", NOT(), "tariff effective date"),
          ("reconciliation.regression_heating_therms_not_allocated."
           "clipped_statements", BILL, _STMT),
          ("water_heater_conversion.floor_savings_by_period", BILL, _STMT),
          ("water_heater_conversion.incentives.note", NOT(), _CITE),
          ("therm_allocation.water_heater_electric_schedule.electric_window",
           SERIES(_S, _E), _WIN))
    + _in("bill_decomposition.json",
          ("periods", BILL, _STMT),
          ("billing_mode", BILLS("2026-12-28"),
           _STMT + "; 2026-12-28 is the next true-up date the statements print"),
          ("confidence.not_measured",
           HAS("the corpus starts <<periods.start|us>>"),
           "names the first published service day"))
    + _in("cca_bundled_counterfactual.json",
          ("direction_*", BILL, _STMT), ("reconciliation*", BILL, _STMT),
          ("pcia_and_franchise_fee", BILL, _STMT),
          ("not_determined", BILL, _STMT),
          ("provider_vs_vintage_split.cells*", BILL, _STMT),
          ("provider_vs_vintage_split.g0_note", BILL, _STMT),
          ("provider_vs_vintage_split.g0_query_dates", NOT(),
           "the two dates the bundled rate was looked up on"))
    + _in("extended_results.json",
          ("nbt_2039.nem2_expiry", NOT(), "permission-to-operate date"))
    + _in("extra_results.json",
          ("ev_fleet.source", NOT("the day the owner supplied the readings"),
           _FETCH),
          ("ev_fleet.vehicles", NOT(), "vehicle purchase dates"),
          ("ev_fleet.tesla_app_stats_12mo.source",
           NOT("the day the app statistics were captured"), _FETCH))
    + _in("heat_pump_conversion.json",
          ("gas_savings_by_period", BILL, _STMT),
          ("incentives", NOT(), _CITE),
          ("price_basis.*.electricity", NOT(), "tariff effective date"),
          ("price_basis.matched_june2026_basis.gas", NOT(),
           "tariff effective date and the gas statement that carries it"),
          ("price_basis.matched_june2026_basis.gas_rate_source_rows", BILL, _STMT),
          ("price_basis.matched_june2026_basis.gas_statement_selection.s*",
           BILL, _STMT),
          ("*.electricity_rate_effective_date", NOT(), "tariff effective date"),
          ("price_basis.published_result.gas_statements_with_heating_therms",
           BILL, _STMT),
          ("therm_allocation.statements_with_clipped_heating", BILL, _STMT))
    + _in("irreducible_bill.json",
          ("minimum_bill_provision", BILLS("2026-12-28"),
           _STMT + "; 2026-12-28 is the next true-up date the statements print"),
          ("periods", BILL, _STMT),
          ("nbc_gross_reverification", BILL, _STMT),
          ("provenance.summary_statements_elec_window", BILL, _STMT),
          ("twelve_month_floor", BILL, _STMT),
          ("worst_residual_period", BILL, _STMT), ("caveat", BILL, _STMT))
    + _in("nbc_bill_reconciliation.json",
          ("dst_days", NOT(), "the daylight-saving days inside the interval "
                              "union, which is wider than the model window"),
          ("excluded_periods", BILL, _STMT), ("periods", BILL, _STMT),
          ("unbilled_interval_days",
           RANGE("<<union.start|iso>>", "<<union.end|iso>>"),
           "interval days inside the union that no parsed statement covers"),
          ("interval_union.first_date", EQ("<<union.start|iso>>"),
           "source of the interval-union span"),
          ("interval_union.last_date", EQ("<<union.end|iso>>"),
           "source of the interval-union span"),
          ("method.tariff", NOT(), "tariff effective date"))
    + _in("package_results.json",
          ("basis", HAS("modeled for <<start|iso>> through <<end|iso>>",
                        "at 6/1/2026 rates",
                        "for <<audit.start|iso>> through <<audit.end|iso>>"),
           "names the model window, the tariff date and the audited-bill "
           "window"))
    + _in("service_headroom.json",
          ("provenance.window_start", EQ("<<export.start|iso>>"),
           "this study reads the whole meter export"),
          ("provenance.window_end", EQ("<<export.end|iso>>"),
           "this study reads the whole meter export"),
          ("provenance.dst_days", NOT(),
           "the daylight-saving days inside the meter export"),
          ("provenance.enphase_consumption_ct",
           NOT("last measured hour of each staged Enphase file"),
           "extent of the staged Enphase hourly series"),
          ("gross_reconstruction.conservation.first_day", EQ(_S),
           "first day the meter export and the production record overlap"),
          ("gross_reconstruction.conservation.last_day", EQ(_E),
           "last day the meter export and the production record overlap"),
          ("gross_reconstruction.conservation.dst_days_excluded",
           RANGE("<<export.start|iso>>", "<<export.end|iso>>"),
           "the daylight-saving days inside the meter export, excluded from "
           "the hourly join"),
          ("gross_reconstruction.conservation.reading",
           HAS("(<<start|iso>> to <<end|iso>>)"),
           "names the overlap of the meter export and the production record"),
          ("gross_reconstruction.pv_ceiling_basis_split.enphase_coverage_lag."
           "meter_window_last_interval", EQ("<<export.end|iso>> 23:45"),
           "last interval of the meter export"),
          ("gross_reconstruction.pv_ceiling_basis_split.enphase_coverage_"
           "first_hour", EQ("<<enphase.start|iso>> 00:00"),
           "source of the staged Enphase series extent"),
          ("gross_reconstruction.pv_ceiling_basis_split.*enphase_coverage_"
           "last_hour", HAS("<<enphase.end|iso>>"),
           "source of the staged Enphase series extent"),
          ("*binding_interval.timestamp_local", HAS("<<binding.start|iso>>"),
           "the interval that sets the conservative basis"),
          ("*what_would_settle_it",
           HAS("(<<binding.start|iso>> "),
           "restates the binding interval"),
          ("cases.#*.*", HAS("interval at <<binding.start|iso>>"),
           "restates the binding interval"),
          ("gross_reconstruction.honesty",
           HAS("interval at <<binding.start|iso>>"),
           "restates the binding interval"),
          ("*binding_interval.reading",
           HAS("interval at <<binding.start|iso>>"),
           "restates the binding interval"),
          ("nec_220_87.sensitivity_on_the_upper_bound.why",
           HAS("interval at <<binding.start|iso>>"),
           "restates the binding interval"),
          ("noncoincident_loads.evidence_on_where_the_credit_sits."
           "annual_peak_month", NOT(), "the month of the measured peak"),
          ("maximum_demand", NOT(), "timestamps of measured demand peaks"))
    + _in("service_voltage.json",
          ("study.first_local_date", EQ("<<svc.start|iso>>"),
           "source of the telemetry study window"),
          ("study.last_local_date", EQ("<<svc.end|iso>>"),
           "source of the telemetry study window"),
          ("coverage.*.daily", RANGE("<<svc.start|iso>>", "<<svc.end|iso>>"),
           "telemetry days"),
          ("latest_60_local_dates.*.daily",
           RANGE("<<svc.end-59|iso>>", "<<svc.end|iso>>"), "telemetry days"),
          ("*.dates_without_samples", NOT(), "telemetry days with no sample"),
          ("measurement_chain.ambiguous_mirror_deployment_date", NOT(),
           "the day a sensor was deployed"),
          ("characterization.month", NOT(), "telemetry months"))
    + _in("soiling_results.json",
          ("meta.precip_source", NOT("the day the rain record was fetched"),
           _FETCH))
    + _in("tou_audit_summary.json",
          ("coverage.interval_start", EQ("<<export.start|iso>>"),
           "source of the meter-export span"),
          ("coverage.interval_end", EQ("<<export.end|iso>>"),
           "source of the meter-export span"),
          ("coverage.audited", BILL, _STMT), ("coverage.skipped", BILL, _STMT),
          ("dst_days", NOT(), "the daylight-saving days inside the meter export"),
          ("midday_sop_changeover.statement_period", BILL, _STMT),
          ("midday_sop_changeover.*", NOT(), "the day the TOU windows changed"),
          ("holiday_evidence",
           NOT("a tariff holiday or the first or last day of the audited "
               "bill period it falls in. The audit year and the model window "
               "are the same 365 days, so the first audited period starts on "
               "the window's first day and the last ends on its last day, and "
               "Thanksgiving 2026 is the day after the window's last day; "
               "each is a holiday or a statement date, verified by the bill "
               "audit, not a statement of the window"),
           "tariff holidays and the periods they fall in"),
          ("weekend_holiday_shift_evidence", NOT(), "a tariff holiday"),
          ("period_totals", BILL, _STMT), ("rules", BILL, _STMT),
          ("declared_range",
           RANGE("<<export.start|iso>>", "<<export.end+1|iso>>"),
           "the range the meter export declares; its final day can be a "
           "placeholder day that the coverage record drops"))
    + _in("tou_spread.json",
          ("window.first", EQ("<<spread.start|iso>>"),
           "source of the rate-print span"),
          ("window.last", EQ("<<spread.end|iso>>"),
           "source of the rate-print span"),
          ("delivery_cell_escalation",
           RANGE("<<spread.start|iso>>", "<<spread.end|iso>>"),
           "first and last dated rate print per cell"),
          ("delivery_spread.*.series",
           RANGE("<<spread.start|iso>>", "<<spread.end|iso>>"),
           "dated rate prints"),
          ("delivery_spread.*.first",
           RANGE("<<spread.start|iso>>", "<<spread.end|iso>>"),
           "dated rate prints"),
          ("delivery_spread.*.last",
           RANGE("<<spread.start|iso>>", "<<spread.end|iso>>"),
           "dated rate prints"),
          ("delivery_spread.*.break_date",
           RANGE("<<spread.start|iso>>", "<<spread.end|iso>>"),
           "dated rate prints"),
          ("*because.#*", RANGE("<<spread.start|iso>>", "<<spread.end|iso>>"),
           "names a dated rate print"),
          ("delivery_spread.*.would_settle_it",
           HAS("before <<periods.start|iso>>"),
           "names the first published service day"),
          ("not_determined.generation_escalation.reason", BILL,
           "names the provider-change day and the service-period span"))
    + _in("tou_structure_stress.json",
          ("scenarios.midday_sop_narrowed.precedent_note", NOT(),
           "the day the TOU windows changed"))
    # ---- CSV columns ----
    + [(f"data/{name}::{col}", BILL, _STMT) for name, col in (
        ("bill_gas_detail.csv", "statement_date"), ("bill_gas_detail.csv", "period"),
        ("bill_periods_electric.csv", "statement_date"),
        ("bill_periods_electric.csv", "period"),
        ("bill_periods_gas.csv", "statement_date"), ("bill_periods_gas.csv", "period"),
        ("bill_tou_detail.csv", "statement_date"), ("bill_tou_detail.csv", "period"),
        ("cca_generation_rates.csv", "statement_date"),
        ("cca_generation_rates.csv", "period"),
        ("cca_generation_rates.csv", "source_pdf"),
        ("cca_generation_rates.csv", "note"),
        ("electric_bill_summary.csv", "period"),
        ("rate_rebilling_residuals.csv", "statement_date"),
        ("rate_rebilling_residuals.csv", "period"), ("tou_audit.csv", "period"))]
    + _in("caiso_hourly_intensity.csv", ("date", SERIES(_S, _E), _WIN))
    + _in("pvoutput_daily.csv", ("date", SERIES(_S, _E, "<<days>>"), _WIN))
    + _in("threeway_production_validation.csv",
          ("col0", SERIES(_S, _E, "<<days>>"), _WIN))
    + _in("weather_daily_tmean.csv", ("col0", SERIES(_S, _E, "<<days>>"), _WIN))
    + _in("monthly.csv", ("dt", MONTHSET(),
                          "one row per calendar month of the model window"))
    + _in("gas_monthly_therms.csv",
          ("month", MONTHSET("<<gasmonths.start|ym>>", "<<gasmonths.end|ym>>"),
           "source of the gas meter months"))
    + _in("enphase_daily_production.csv",
          ("Date/Time", SERIES("<<start|us0>>", "<<end|us0>>", "<<days>>"), _WIN))
    + _in("dsgs_event_calendar_2025.csv",
          ("col0", RANGE("<<dsgs.start|iso>>", "<<dsgs.end|iso>>"),
           "source of the 2025 DSGS event season"))
    + _in("pvoutput_5min_sample.csv",
          ("DATE", RANGE(_S, _E),
           "one sample day of 5-minute production, inside the model window"))
    + _in("wall_charger_daily.csv",
          ("date", SERIES("<<wall.start|iso>>", "<<wall.end|iso>>"),
           "source of the wall-charger record"))
    + _in("cleaning_study_daily.csv",
          ("date", SERIES("<<clean.start|compact>>", "<<clean.end|compact>>"),
           "source of the cleaning-study record"))
    + _in("cleaning_study_peaks_2024.csv",
          ("date", SERIES("<<peaks.start|compact>>", "<<peaks.end|compact>>"),
           "source of the 2024 peak record"))
    + _in("rate_vintages.csv",
          ("vintage_*", RANGE("<<periods.start|iso>>", "<<periods.end|iso>>"),
           "rate vintages, bounded by the published service periods"),
          ("note", RANGE("<<periods.start|iso>>", "<<periods.end|iso>>"),
           "rate vintages, bounded by the published service periods"))
)


# ---------------------------------------------------------------------------
# Surface 3: date literals in generators
# ---------------------------------------------------------------------------
_CALLS = {"date", "datetime", "Timestamp"}
_EXACT = re.compile(r"""(?<=['"])(?:20\d\d-(?:0[1-9]|1[0-2])|20\d{6})(?=['"])""")


def generators(root):
    return sorted(p for p in (root / "analysis").glob("*.py")
                  if not p.name.startswith("test_"))


def _edge(win):
    """The dates that state the window: its first and last day, the day before
    and after the first, and the day after the last (the exclusive end)."""
    one = dt.timedelta(days=1)
    return {win.start - one, win.start, win.start + one, win.end, win.end + one}


class Occurrence:
    def __init__(self, rel, a, b, line, kind, text, date):
        self.rel, self.a, self.b, self.line = rel, a, b, line
        self.kind, self.text, self.date = kind, text, date

    @property
    def site(self):
        return f"{self.rel}:{self.line}"


def scan_generator(rel, source, win):
    """Every date literal in one generator. An AST pass finds the
    date()/datetime()/Timestamp() calls with literal arguments and the
    docstrings; the tokenizer finds the comments; date text anywhere else is a
    string literal. Calls and strings are returned whatever their value;
    comments and docstrings only where they print a window date."""
    tree = ast.parse(source)
    lines = source.splitlines(keepends=True)
    starts = [0]
    for ln in lines:
        starts.append(starts[-1] + len(ln))

    def offset(lineno, col_bytes):
        line = lines[lineno - 1]
        return starts[lineno - 1] + len(line.encode()[:col_bytes].decode())

    doc_spans, calls = [], []
    for node in ast.walk(tree):
        body = getattr(node, "body", None)
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.ClassDef,
                             ast.AsyncFunctionDef)) and body \
                and isinstance(body[0], ast.Expr) \
                and isinstance(body[0].value, ast.Constant) \
                and isinstance(body[0].value.value, str):
            d = body[0].value
            doc_spans.append((offset(d.lineno, d.col_offset),
                              offset(d.end_lineno, d.end_col_offset)))
        if isinstance(node, ast.Call) and len(node.args) >= 3 \
                and ast.unparse(node.func).split(".")[-1] in _CALLS \
                and all(isinstance(x, ast.Constant) and isinstance(x.value, int)
                        for x in node.args[:3]):
            y, m, d = (x.value for x in node.args[:3])
            a = offset(node.args[0].lineno, node.args[0].col_offset)
            b = offset(node.args[2].end_lineno, node.args[2].end_col_offset)
            calls.append(Occurrence(rel, a, b, node.lineno, "call",
                                    source[a:b], dt.date(y, m, d)))
    comment_spans = []
    for tok in tokenize.generate_tokens(io.StringIO(source).readline):
        if tok.type == tokenize.COMMENT:
            a = starts[tok.start[0] - 1] + tok.start[1]
            comment_spans.append((a, a + len(tok.string)))

    def line_of(pos):
        lo, hi = 0, len(starts) - 1
        while lo < hi:
            mid = (lo + hi + 1) // 2
            lo, hi = (mid, hi) if starts[mid] <= pos else (lo, mid - 1)
        return lo + 1

    edge, out = _edge(win), list(calls)
    found = list(date_tokens(source))
    found += [(m.start(), m.end(), m.group(),
               _parse_date(m.group() if len(m.group()) == 8
                           else m.group() + "-01"))
              for m in _EXACT.finditer(source)]
    for a, b, text, d in found:
        if d is None:
            continue
        kind = ("comment" if _covered((a, b), comment_spans) else
                "doc" if _covered((a, b), doc_spans) else "code")
        if kind == "code" or d in edge:
            out.append(Occurrence(rel, a, b, line_of(a), kind, text, d))
    return sorted(out, key=lambda o: o.a)


def _assign_span(source, name):
    """Character span of the top-level assignment to `name`."""
    lines = source.splitlines(keepends=True)
    for node in ast.parse(source).body:
        targets = (node.targets if isinstance(node, ast.Assign) else
                   [node.target] if isinstance(node, ast.AnnAssign) else [])
        if any(isinstance(t, ast.Name) and t.id == name for t in targets):
            return (sum(len(x) for x in lines[:node.lineno - 1]),
                    sum(len(x) for x in lines[:node.end_lineno]))
    return None


def check_text(rel, text, occurrences, entries, f, bills, tag_missing):
    """Shared by generators and documents. `entries` are (file, fragment
    template, reason[, options]) tuples for this file. Every occurrence must lie
    inside a rendered fragment; every fragment must be found its pinned number
    of times. Returns (findings, {entry index: class}, {entry index: [occ]})."""
    out, classes, held = [], {}, {}
    spans = []
    for i, entry in enumerate(entries):
        frag, opts = entry[1], (entry[3] if len(entry) > 3 else {})
        cls = ("within-model" if "within" in opts else
               "other:bill" if opts.get("bill") else klass(frag))
        classes[i] = cls
        site = f"{rel} [{frag}]"
        if "assign" in opts:
            span = _assign_span(text, opts["assign"])
            hit = [span] if span else []
        else:
            hit = _spans(text, render(frag, f))
        want = opts.get("n", 1)
        if len(hit) != want:
            tag = "stale" if cls == "model" else tag_missing
            out.append(Finding(site, tag, f"{render(frag, f)!r} is found "
                               f"{len(hit)} time(s), not {want}"))
        spans += [(a, b, i) for a, b in hit]
    win = f["_win"]
    edge = {win.start, win.end, win.end + dt.timedelta(days=1)}
    for occ in occurrences:
        owners = [i for a, b, i in spans if a <= occ.a and occ.b <= b]
        if not owners:
            out.append(Finding(occ.site, "unlisted", f"{occ.kind} prints "
                               f"{occ.text!r}, which no entry classifies"))
            continue
        for i in owners:
            held.setdefault(i, []).append(occ)
        opts = [entries[i][3] if len(entries[i]) > 3 else {} for i in owners]
        if occ.date in edge and not any(
                classes[i] in ("model", "within-model")
                or o.get("window_date_is")
                for i, o in zip(owners, opts)):
            out.append(Finding(occ.site, "coincide", f"{occ.text!r} equals a "
                               "model-window date under an entry of another "
                               "class"))
        for i, o in zip(owners, opts):
            if o.get("bill") and occ.date not in bills:
                out.append(Finding(occ.site, "stale", f"{occ.text!r} is not a "
                                   "published bill date"))
            if "within" in o:
                lo, hi = (_parse_date(render(t, f)) for t in o["within"])
                if not lo <= occ.date <= hi:
                    out.append(Finding(f"{rel} [{entries[i][1]}]", "stale",
                                       f"{occ.text!r} lies outside {lo}..{hi}"))
    for i, entry in enumerate(entries):
        opts = entry[3] if len(entry) > 3 else {}
        code = [o for o in held.get(i, []) if o.kind in ("code", "call")]
        if "dates" in opts and len(code) != opts["dates"]:
            out.append(Finding(f"{rel} [{entry[1]}]", "broken",
                               f"holds {len(code)} date literal(s), "
                               f"not {opts['dates']}"))
    return out, classes, held


def check_literals(root, f, entries=None):
    """(findings, [(entry, class, [occurrences])]) for the generators."""
    entries = LITERALS if entries is None else entries
    bills, out, table = bill_dates(root), [], []
    for path in generators(root):
        rel = f"analysis/{path.name}"
        source = path.read_text()
        mine = [e for e in entries if e[0] == path.name]
        found, classes, held = check_text(
            rel, source, scan_generator(rel, source, f["_win"]), mine, f,
            bills, "broken")
        out += found
        table += [(e, classes[i], held.get(i, [])) for i, e in enumerate(mine)]
    names = {p.name for p in generators(root)}
    out += [Finding(f"analysis/{e[0]}", "broken", "entry names no generator")
            for e in entries if e[0] not in names]
    return out, table


_W = "SETS the model window: a code site the move must change"
_ONE = "; the ONE place a generator types a window date"
_WT = ("states, in a comment or docstring, the date ranges the typed rainfall "
       "table (PRECIP_IN) was fetched for: the soiling study's own window, "
       "blocked on rainfall; it moves by hand with that table")
_IN = {"within": ("<<start|iso>>", "<<end|iso>>")}
_SOIL_IN = {"within": ("<<soil.start|iso>>", "<<soil.end|iso>>")}
_SOIL_INWHY = ("a hard-coded rain-event date inside the soiling study's own "
               "window (blocked on rainfall)")
_SAMPLE_IN = {"within": ("<<sample.start|iso>>", "<<sample.end|iso>>")}
_SAMPLE_INWHY = ("a sample day inside the retired sample-day study's own "
                 "analysis year")
_INWHY = "a hard-coded date that must lie inside the model window"
_B = {"bill": True}
_BILLFIX = "a fixed bill statement or service period"
_TARIFF = "tariff effective date"
_SAM = "first hour of an Enphase calendar-year file"
_RUN = {"window_date_is": "the day a capture or a run happened: the day after "
                          "the window's last day, and a record of that day"}

LITERALS = [
    ("all_electric_endgame.py", "gas-bills/sdge_gas_2025-07-30.pdf", _BILLFIX, _B),
    ("all_electric_endgame.py", '"statement_date": "2025-07-30",', _BILLFIX, _B),
    ("all_electric_endgame.py", '"period": "Jun 27, 2025 - Jul 28, 2025",',
     _BILLFIX, _B),
    ("all_electric_endgame.py", "gas-bills/sdge_gas_2025-12-30.pdf", _BILLFIX, _B),
    ("all_electric_endgame.py", '"statement_date": "2025-12-30",', _BILLFIX, _B),
    ("all_electric_endgame.py", '"period": "Nov 26, 2025 - Dec 26, 2025",',
     _BILLFIX,
     {"bill": True,
      "window_date_is": "the first service day of one gas statement the "
                        "minimum-bill evidence cites; the audit year and the "
                        "model window both start on that statement's first "
                        "day, and the statement is fixed evidence either way"}),
    ("all_electric_endgame.py", '"2025-12-31 regardless of appliance type',
     _CITE),
    ("all_electric_endgame.py", "disconnections as of 2020-06-20 ", _CITE),
    ("battery_backup_sims.py", 'idx25=pd.date_range("2025-01-01",', _SAM),
    ("battery_backup_sims.py", 'idx26=pd.date_range("2026-01-01",', _SAM),
    ("bill_decomposition.py",
     'BASE = {"statement": "2024-06-27", "period": "5/25/24 - 6/25/24"}',
     _BILLFIX, _B),
    ("bill_decomposition.py",
     'CURRENT = {"statement": "2026-07-02", "period": "5/29/26 - 6/26/26"}',
     _BILLFIX, _B),
    ("bill_decomposition.py", 'comparison statements dated 2024-06-27 and "',
     _BILLFIX, _B),
    ("bill_decomposition.py", '"2026-07-02; both early-summer "', _BILLFIX, _B),
    ("bill_decomposition.py", "corpus starts <<periods.start|us>>, so",
     "prints the first published service day"),
    ("billing_model_nem.py", "model baseline at 6/1/2026 rates", _TARIFF),
    ("carbon_fullyear.py", '"fetched": "2026-08-01 and 2026-12-04",',
     "the two days the grid-carbon day files were fetched"),
    ("carbon_timing.py",
     'STUDY_WINDOW = "<<sample.start|iso>> .. <<sample.end|iso>> (365 days)"',
     "the retired study's own recorded analysis year, typed as a record; it "
     "does not move with the model window"),
    ("carbon_timing.py", '"20260115": ("DJF"', _SAMPLE_INWHY, _SAMPLE_IN),
    ("carbon_timing.py", '"20260415": ("MAM"', _SAMPLE_INWHY, _SAMPLE_IN),
    ("carbon_timing.py", '"20260715": ("JJA"', _SAMPLE_INWHY, _SAMPLE_IN),
    ("carbon_timing.py", '"20251015": ("SON"', _SAMPLE_INWHY, _SAMPLE_IN),
    ("carbon_timing.py", '"fetched": "2026-07-24",', _FETCH, _RUN),
    ("carbon_timing.py", "2026-07-15 was a hot, gas-heavy", _SAMPLE_INWHY,
     _SAMPLE_IN),
    ("cca_bundled_counterfactual.py", 'BASE_STMT = "2024-06-27"', _BILLFIX, _B),
    ("cca_bundled_counterfactual.py", 'CURRENT_STMT = "2026-07-02"', _BILLFIX, _B),
    ("cca_bundled_counterfactual.py",
     '"summer": dt.date(2024, 10, 25), "winter": dt.date(2024, 12, 20)}',
     "the two dates the bundled rate is looked up on"),
    ("deep_analyses.py", 'idx25=pd.date_range("2025-01-01",', _SAM),
    ("deep_analyses.py", 'idx26=pd.date_range("2026-01-01",', _SAM),
    ("dsgs_vpp_backtest.py", "filed 2025-10-16, pages", _CITE),
    ("dsgs_vpp_backtest.py", '["2024-07-10", "2024-09-04", "2024-09-05"],',
     "2024 event days, before the meter record"),
    ("dsgs_vpp_backtest.py", "effective February 14, 2024, governs", _CITE),
    ("dsgs_vpp_backtest.py", "effective September 3, 2024, preserves", _CITE),
    ("dsgs_vpp_backtest.py", '"June 4, 2024 require', _CITE),
    ("gross_import_decomposition.py", 'PERIOD_2024 = "5/25/24 - 6/25/24"',
     _BILLFIX, _B),
    ("gross_import_decomposition.py", 'PERIOD_2026 = "5/29/26 - 6/26/26"',
     _BILLFIX, _B),
    ("gross_import_decomposition.py", "P26_START = dt.date(2026, 5, 29)",
     _BILLFIX, _B),
    ("gross_import_decomposition.py", "P26_END = dt.date(2026, 6, 26)",
     _BILLFIX, _B),
    ("gross_import_decomposition.py", "TEMPLATE_START = dt.date(2026, 5, 25)",
     "the 2024 period's calendar days, placed in 2026"),
    ("gross_import_decomposition.py", "TEMPLATE_END = dt.date(2026, 6, 25)",
     "the 2024 period's calendar days, placed in 2026"),
    ("gross_import_decomposition.py", "d = dt.date(2024, 1, 1)",
     "first day of a 2024 calendar walk"),
    ("gross_import_decomposition.py",
     'idx25 = pd.date_range("2025-01-01", periods=8760, freq="h")', _SAM),
    ("gross_import_decomposition.py",
     'idx26 = pd.date_range("2026-01-01", periods=8760, freq="h")', _SAM),
    ("gross_import_decomposition.py", "after the 2024-08-12 cleaning",
     "the day of the 2024 panel cleaning"),
    ("heat_pump_conversion.py", 'INCENTIVE_VERIFIED_DATE = "2026-08-06"', _CITE),
    ("heat_pump_conversion.py", '"after 2025-12-31 under P.L. 119-21', _CITE),
    ("heat_pump_conversion.py", "closed statewide 2025-11-14 -- ", _CITE),
    ("heat_pump_conversion.py", '"2026-02-24 -- techcleanca.com', _CITE),
    ("heat_pump_conversion.py", '"2025-12-31 regardless",', _CITE),
    ("irreducible_bill.py", '_NBC_EVIDENCE_STATEMENT = "2025-10-31"',
     _BILLFIX, _B),
    ("irreducible_bill.py", '_NBC_EVIDENCE_PERIOD = "9/26/25 - 9/30/25"',
     _BILLFIX, _B),
    ("irreducible_bill.py", "that replaced it 2025-10-01. Each", _TARIFF),
    ("irreducible_bill.py",
     '"sentence_absent_after": "2025-10-01 (statement template', _TARIFF),
    ("irreducible_bill.py", "printed on statements from 2025-10-01 on)", _TARIFF),
    ("irreducible_bill.py", 'periods_for_stmt = [period, "10/1/25 - 10/27/25"]',
     _BILLFIX, _B),
    ("lifetime_payback.py", "TOU_CHANGE_DATE = dt.date(2026, 3, 1)",
     "the day the TOU windows changed"),
    ("lifetime_payback.py", "audited statements before 2026-03-01: ",
     "the day the TOU windows changed"),
    ("lifetime_payback.py", "no audited statement before 2026-03-01 covers a ",
     "the day the TOU windows changed"),
    ("llm_providers.py", '"api_version": "2023-06-01",', "an API version string"),
    ("marginal_capacity_value.py", "effective February 14, 2024: growth", _CITE),
    ("nbc_bill_reconciliation.py", "effective 2023-03-01; consumption", _CITE),
    ("nem3_grandfathering.py", "fetched 2026-08-01: ", _FETCH),
    ("nem3_grandfathering.py", "PTO 2019-12-27)", "permission-to-operate date"),
    ("model_window.py", "START = dt.date(<<start|args>>)", _W + _ONE),
    ("model_window.py", "END = dt.date(<<end|args>>)", _W + _ONE),
    ("package_results.py", "at 6/1/2026 rates; ", _TARIFF),
    ("parse_bills.py", "SUMMARY_STATEMENTS_ELEC",
     "the 12 statements of the fixed electric bill audit",
     {"assign": "SUMMARY_STATEMENTS_ELEC", "dates": 12, "bill": True}),
    ("parse_bills.py", "SUMMARY_STATEMENTS_GAS",
     "the 12 statements of the fixed gas bill audit",
     {"assign": "SUMMARY_STATEMENTS_GAS", "dates": 12, "bill": True}),
    ("portable_equipment.py", "PRICE_DATE = '2026-10-24'", _FETCH),
    ("portable_equipment.py", "FX_DATE = '2026-10-23'", _FETCH),
    ("portable_equipment.py", "ECB EUR/USD reference, 2026-10-23", _FETCH),
    ("portable_solar_storage.py", "'2026-10-24T02:52:39.", _FETCH, {"n": 8}),
    ("portable_solar_storage.py", "'observation_date': '2026-10-23'", _FETCH),
    ("portable_solar_storage.py", "'warranty_observation_date': '2026-10-23',",
     _FETCH),
    ("portable_solar_storage.py", "study_date='2026-10-23')", _FETCH),
    ("portable_solar_storage.py", "'issue': 304, 'study_date': '2026-10-23',",
     _FETCH),
    ("portable_solar_storage.py", "t_extension={'study_date': '2026-10-23'",
     _FETCH),
    ("portable_solar_storage.py", "owner confirmation 2026-10-22'", _CITE),
    ("portable_solar_storage.py", "observation date 2026-10-22;", _CITE),
    ("private_egress.py", '"2026-08-13 incident shape', "the day of an incident"),
    ("private_egress.py", "half of the 2026-08-13 incident",
     "the day of an incident"),
    ("quiet_night_floor.py", "target = dt.date(2026, 5, 3)", _INWHY, _IN),
    ("quiet_night_floor.py", 'startswith("2026-05")', _INWHY, _IN),
    ("quiet_night_floor.py", '"2026-07-09": night_max_1_5am("2026-07-09"),',
     _INWHY, _IN),
    ("quiet_night_floor.py", '"2025-07-25": night_max_1_5am("2025-07-25"),',
     "a night named in an investigation of an earlier model year; it lies "
     "before the current model window, so the artifact records null for it"),
    ("rates.py", "RATES_EFFECTIVE_DATE = _dt.date(2026, 6, 1)", _TARIFF),
    ("rates_history.py", "holds the 6/1/2026 value", _TARIFF),
    ("rates_history.py", "10/1/25–10/27/25 period", _BILLFIX, _B),
    ("rates_history.py", "exact 2025-10-01 boundary", _TARIFF),
    ("rates_history.py", "(through 2024-12-26) price normally",
     "last bundled service day"),
    ("rates_history.py", "did not exist before 2025-10-01, when", _TARIFF),
    ("report_tokens.py", "checked 2026-10-23; equipment", _FETCH),
    ("reprice_by_vintage.py", "_TOU_WINDOW_CHANGE_DATE = dt.date(2026, 3, 1)",
     "the day the TOU windows changed"),
    ("reprice_by_vintage.py", "Fee before 2025-10-01, Base Services", _TARIFF),
    ("service_voltage.py", "'2026-07-25; all voltage channels",
     "the day a sensor was deployed"),
    ("soiling_analysis.py", "PRECIP_IN",
     "the embedded rain-gauge record; its last block was fetched for the "
     "model window, so a moved window needs the record extended",
     {"assign": "PRECIP_IN", "dates": 106}),
    ("soiling_analysis.py", 'fetched 2026-07-24"),', _FETCH, _RUN),
    ("soiling_analysis.py",
     '"E1_2025-10-14", "wet_start": date(2025, 10, 14),', _SOIL_INWHY, _SOIL_IN),
    ("soiling_analysis.py", '"wet_end": date(2025, 10, 14),', _SOIL_INWHY, _SOIL_IN),
    ("soiling_analysis.py",
     '"E2_2025-11-15_22", "wet_start": date(2025, 11, 15),', _SOIL_INWHY, _SOIL_IN),
    ("soiling_analysis.py", '"wet_end": date(2025, 11, 22),', _SOIL_INWHY, _SOIL_IN),
    ("soiling_analysis.py", "precip_mm(date(2025, 11, 15) + timedelta(k))",
     _SOIL_INWHY, _SOIL_IN),
    ("soiling_analysis.py",
     '"E3_2025-12-23_2026-01-05", "wet_start": date(2025, 12, 23),', _SOIL_INWHY, _SOIL_IN),
    ("soiling_analysis.py", '"wet_end": date(2026, 1, 5),', _SOIL_INWHY, _SOIL_IN),
    ("soiling_analysis.py", "precip_mm(date(2025, 12, 23) + timedelta(k))",
     _SOIL_INWHY, _SOIL_IN),
    ("soiling_analysis.py",
     '"E4_2026-02-11_19", "wet_start": date(2026, 2, 11),', _SOIL_INWHY, _SOIL_IN),
    ("soiling_analysis.py", '"wet_end": date(2026, 2, 19),', _SOIL_INWHY, _SOIL_IN),
    ("soiling_analysis.py", "precip_mm(date(2026, 2, 11) + timedelta(k))",
     _SOIL_INWHY, _SOIL_IN),
    ("soiling_analysis.py", 'MEASURED_CLEANING = "2024-08-12"',
     "the day of the 2024 panel cleaning"),
    ("soiling_analysis.py", '"last_ge5mm_rain_before": "2024-03-31 (8.6 mm)",',
     "a 2024 rain day"),
    ("tou_audit.py", "MIDDAY_SOP_START = dt.date(2026, 3, 1)",
     "the day the TOU windows changed"),
    ("tou_audit.py",
     "MIDDAY_SOP_AMBIGUITY = (dt.date(2026, 2, 28), dt.date(2026, 3, 2))",
     "the days around the TOU window change"),
    ("tou_spread.py", "CCA_START = dt.date(2024, 12, 27)",
     "first CCA service day"),
    ("tou_spread.py", "Statements from before <<periods.start|iso>>, which",
     "prints the first published service day"),
]


# ---------------------------------------------------------------------------
# Surface 4: documents
# ---------------------------------------------------------------------------
DOC_FILES = (
    "AGENTS.md", "CLAUDE.md", "DATA-SOURCES-CHEATSHEET.md", "GLOSSARY.md",
    "README.md", "REPORT-REQUIREMENTS.md", "TECHNICAL.md", "index.html",
    "private/README.md", "report-template.html", "reusable-prompt.md",
    "research/battery-research-notes.md", "research/extended-research-notes.md",
    "research/high-cadence-feasibility.md", "research/privacy-linkage-review.md",
    "research/rates-reference.md", "research/sb868-portable-solar-storage.md",
    "research/sdge-plan-comparison-capture.md", "research/service-voltage.md",
)

_JOIN = re.compile(r"\s*(?:\.\.\.?|–|—|-|→|&ndash;|&mdash;|to|through|until)\s*")
_MONYR = re.compile(rf"\b({_MON})\.? ((?:19|20)\d\d)\b")
_MD = re.compile(rf"\b({_MON})\.? (\d{{1,2}})\b(?!,? ?\d)")


def _month(name):
    return next(i for i, m in enumerate(MONTHS, 1) if m.startswith(name[:3]))


def scan_document(rel, text, f, bills):
    """(occurrences that an entry must cover, {other-window name: count}).

    BY VALUE: every full date equal to a window date (_edge); every month-year
    and every month-day without a year that equals the window's first or last;
    every "<days> days", "<days>-day" and interval count. BY SHAPE: every pair
    of full dates joined as a range, whatever its value. A range that equals a
    named other window, or a published bill period, classifies itself under
    that name and needs no entry; any other range needs one."""
    win, out, auto = f["_win"], [], {}
    starts = [0]
    for ln in text.splitlines(keepends=True):
        starts.append(starts[-1] + len(ln))

    def line_of(pos):
        lo, hi = 0, len(starts) - 1
        while lo < hi:
            mid = (lo + hi + 1) // 2
            lo, hi = (mid, hi) if starts[mid] <= pos else (lo, mid - 1)
        return lo + 1

    def add(a, b, kind, date=None):
        out.append(Occurrence(rel, a, b, line_of(a), kind, text[a:b], date))

    toks, edge = date_tokens(text), _edge(win)
    pairs = {}
    for name in OTHER_WINDOWS:
        pairs.setdefault((f[f"{name}.start"], f[f"{name}.end"]), name)
    for i, (a, b, _, d) in enumerate(toks):
        if d in edge:
            add(a, b, "date", d)
        if i + 1 < len(toks) and _JOIN.fullmatch(text[b:toks[i + 1][0]]):
            a2, b2, _, d2 = toks[i + 1]
            if d in edge or d2 in edge:
                continue                    # already required, token by token
            if (d, d2) in pairs:
                auto[pairs[(d, d2)]] = auto.get(pairs[(d, d2)], 0) + 1
            elif d in bills and d2 in bills:
                auto["bill"] = auto.get("bill", 0) + 1
            else:
                add(a, b2, "range", None)
    covered = [(a, b) for a, b, _, _ in toks]
    for m in _MONYR.finditer(text):
        ym = (int(m.group(2)), _month(m.group(1)))
        if ym in ((win.start.year, win.start.month),
                  (win.end.year, win.end.month)):
            add(m.start(), m.end(), "month")
    for m in _MD.finditer(text):
        md = (_month(m.group(1)), int(m.group(2)))
        if md in ((win.start.month, win.start.day), (win.end.month, win.end.day)) \
                and not any(a <= m.start() < b for a, b in covered):
            add(m.start(), m.end(), "day")
    counts = (rf"(?<![\d,.$]){win.days}[ -]days?\b"
              rf"|(?<![\d,.$]){win.intervals:,}(?![\d,])"
              rf"|(?<![\d,.$]){win.intervals}(?![\d,])")
    for m in re.finditer(counts, text):
        add(m.start(), m.end(), "count")
    return sorted(out, key=lambda o: o.a), auto


def check_documents(root, f, entries=None):
    """(findings, [(entry, class, [occurrences])], {other-window: ranges})."""
    entries = SITES if entries is None else entries
    bills, out, table, autos = bill_dates(root), [], [], {}
    for rel in DOC_FILES:
        text = (root / rel).read_text()
        occ, auto = scan_document(rel, text, f, bills)
        mine = [e for e in entries if e[0] == rel]
        found, classes, held = check_text(rel, text, occ, mine, f, bills,
                                          "broken")
        out += found
        table += [(e, classes[i], held.get(i, [])) for i, e in enumerate(mine)]
        for k, v in auto.items():
            autos[k] = autos.get(k, 0) + v
    out += [Finding(e[0], "broken", "entry names no scanned document")
            for e in entries if e[0] not in DOC_FILES]
    return out, table, autos


SITES = [
    ('GLOSSARY.md', 'les over the observed <<start|iso>>–<<dsgs.end|iso>> part',
     'the part of the 2025 DSGS season inside the model window'),
    ('GLOSSARY.md', 'ndatory monthly test; <<start|monthyr>> is excluded fro',
     'names the first or last calendar month of the model window'),
    ('GLOSSARY.md', "f the analysis year's <<days>> days, the solar-midd",
     "states the model window's day or interval count"),
    ('README.md', 'annual model covers **<<start|long>>–<<end|long>>**, at frozen Ju',
     'states the model window'),
    ('README.md', 'tion (public record), <<start|monyr>>–<<end|monyr>> |',
     'names the first or last calendar month of the model window'),
    ('README.md', 'roduction (CT meter), <<start|monyr>>–<<end|monyr>> |',
     'names the first or last calendar month of the model window'),
    ('README.md', 'arbon results: 364 of <<days>> days measured from C',
     "states the model window's day or interval count"),
    ('README.md', ' as a linear program (<<intervals|comma>> 15-minute inter',
     "states the model window's day or interval count"),
    ('README.md', 'ze.py` on a synthetic 365-day `usage.csv` and',
     'the length of a synthetic test fixture'),
    ('TECHNICAL.md', ' Analysis window: the <<days>> days <<start|iso>> through',
     'states the model window'),
    ('TECHNICAL.md', '<<end|iso>>. All raw inputs',
     'names a model-window day'),
    ('TECHNICAL.md', ' annual model remains <<start|long>>–<<end|long>> at frozen June ',
     'states the model window'),
    ('TECHNICAL.md', 'ipts window it to the <<days>> days',
     "states the model window's day or interval count"),
    ('TECHNICAL.md', '<<start|iso>> through <<end|iso>>. One export is ',
     'states the model window'),
    ('TECHNICAL.md', 'rolling <<days>>-day window. The sav',
     "states the model window's day or interval count"),
    ('TECHNICAL.md', 'mperature in °F (e.g. <<start|iso>> → 67.6). The co',
     'names a model-window day'),
    ('TECHNICAL.md', '`end = dt.datetime(<<end+1|argsc>>)` (the exclusive end of the <<days>>-day',
     'names the window anchor and its day count'),
    ('TECHNICAL.md', 'to `end − <<days>> days ≤ dt < end`.',
     "states the model window's day or interval count"),
    ('TECHNICAL.md', '*Purpose.** Price the <<days>>-day usage record un',
     "states the model window's day or interval count"),
    ('TECHNICAL.md', 'synthetic 365-day `usage.csv` wit',
     'the length of a synthetic test fixture'),
    ('TECHNICAL.md', 'his script prices the <<days>>-day interval window',
     "states the model window's day or interval count"),
    ('TECHNICAL.md', ' and slice the window <<start|iso>> → <<end|iso>> 23:00 → hourly ',
     'states the model window'),
    ('TECHNICAL.md', 'repository** (deleted 2026-07-24, commit `15f14b',
     'the day a script was deleted', _RUN),
    ('TECHNICAL.md', "ed baseline's window, <<start|iso>>",
     'names a model-window day'),
    ('TECHNICAL.md', '  through <<end|iso>>, and the actual <<audit.days>>-day billed baseline',
     'names the last model-window day and the audited-bill day count'),
    ('TECHNICAL.md', "` over the year's own <<intervals|comma>> fifteen-minute ",
     "states the model window's day or interval count"),
    ('TECHNICAL.md', 'actual billed $3,282 (<<audit.days>>-day audit); the',
     'the audited-bill window, by its day count'),
    ('TECHNICAL.md', '  over all <<days>> days; `meter_derived',
     "states the model window's day or interval count"),
    ('TECHNICAL.md', 'able to the other two <<days>>-day totals). These ',
     "states the model window's day or interval count"),
    ('TECHNICAL.md', '<<audit.end|iso>>, <<audit.days>> days, 13 bill period',
     'the audited-bill window, by its day count'),
    ('TECHNICAL.md', '. The model window is <<start|iso>> to',
     'names a model-window day'),
    ('TECHNICAL.md', '<<end|iso>>. The two figure',
     'names a model-window day'),
    ('TECHNICAL.md', 'mid-Jan, mid-Apr, mid-Jul 2026). Hourly',
     'the month of a carbon sample day'),
    ('TECHNICAL.md', 'rbon basis by the 364/<<days>>-day full year in',
     "states the model window's day or interval count"),
    ('TECHNICAL.md', "s daily record starts <<start|iso>>); every year's ",
     'names a model-window day'),
    ('TECHNICAL.md', 'd cases the margin on <<end|iso>> ranges from $16',
     'names a model-window day'),
    ('TECHNICAL.md', 'es from 2026-03-01 to <<end|iso>> (`gross_recover',
     'names a model-window day'),
    ('TECHNICAL.md', ' stands at $37,868 on <<end|iso>>, a margin of $2',
     'names a model-window day'),
    ('TECHNICAL.md', 'from <<unsep.start|iso>> through <<unsep.end-1|iso>> in the same TOU',
     'the TOU change dates the audit cannot separate, to the day before the last'),
    ('TECHNICAL.md', '26 production through <<end|iso>> is worth $3,233',
     'names a model-window day'),
    ('TECHNICAL.md', 'ds a margin of $23 on <<end|iso>>. It is one of s',
     'names a model-window day'),
    ('TECHNICAL.md', '<<end|iso>> runs from $16 t',
     'names a model-window day'),
    ('TECHNICAL.md', 'ns from 2026-03-01 to <<end|iso>> (`crossing_date',
     'names a model-window day'),
    ('TECHNICAL.md', 'etween 2026-06-29 and <<end|iso>> with margins of',
     'names a model-window day'),
    ('TECHNICAL.md', 'ue reaches $40,191 by <<end|iso>> with the config',
     'names a model-window day'),
    ('TECHNICAL.md', 'g 12 months, Aug 2025–Jul 2026, battery-side k',
     'the Tesla app Charge Stats window; data/extra_results.json records it'),
    ('TECHNICAL.md', '   captured 2026-07-24): combined home',
     'the day the app statistics were captured', _RUN),
    ('TECHNICAL.md', 'l-season observation (<<start|iso>>..<<dsgs.end|iso>> onl',
     'the part of the 2025 DSGS season inside the model window'),
    ('TECHNICAL.md', '<<start|iso>>..<<dsgs.end|iso>> win',
     'the part of the 2025 DSGS season inside the model window', {'n': 4}),
    ('TECHNICAL.md', ' analysis year**: all <<days>> days from <<start|iso>> to <<end|iso>> were',
     'states the model window'),
    ('TECHNICAL.md', ' in favor of the full <<days>>-day raw cache, the',
     "states the model window's day or interval count"),
    ('TECHNICAL.md', 'kg/MWh from the fresh <<days>>-day raw cache and c',
     "states the model window's day or interval count"),
    ('TECHNICAL.md', "e's shape changing to <<days>> days). Result:",
     "states the model window's day or interval count"),
    ('TECHNICAL.md', 't), it bills the same <<days>> days without a batte',
     "states the model window's day or interval count"),
    ('TECHNICAL.md', 'w), over the observed <<start|iso>>..<<dsgs.end|iso>> win',
     'the part of the 2025 DSGS season inside the model window'),
    ('TECHNICAL.md', 'ver the same observed <<start|iso>>..<<dsgs.end|iso>> win',
     'the part of the 2025 DSGS season inside the model window'),
    ('TECHNICAL.md', 'easured window starts <<start|iso>>, so 22 May–<<start|monthyr>> event',
     'states the model window'),
    ('TECHNICAL.md', '<<start|iso>> through 2025-10',
     'names a model-window day'),
    ('TECHNICAL.md', '-minute interval (n = <<intervals|comma>>/year): `grid_to',
     "states the model window's day or interval count"),
    ('TECHNICAL.md', 'each of <<days>> days, each starting ',
     "states the model window's day or interval count"),
    ('TECHNICAL.md', 'smatched days.** 4 of <<days>> days have no same-le',
     "states the model window's day or interval count"),
    ('TECHNICAL.md', 'tion_validation.csv` (<<days>> days, ≈2.05%; the la',
     "states the model window's day or interval count"),
    ('TECHNICAL.md', '407 of <<intervals|comma>> intervals. Each',
     "states the model window's day or interval count"),
    ('TECHNICAL.md', 'clock hour for ~48 of <<intervals|comma>> intervals a yea',
     "states the model window's day or interval count"),
    ('TECHNICAL.md', '" component (2,206 of <<intervals|comma>> intervals with ',
     "states the model window's day or interval count"),
    ('TECHNICAL.md', 'on the same <<start|iso>>..<<end|iso>> clear-day sampl',
     'states the model window'),
    ('TECHNICAL.md', 'extended before <<start|iso>> (no daily tempe',
     'names a model-window day'),
    ('TECHNICAL.md', "odel_nem.py`'s native <<days>>-day rolling window",
     "states the model window's day or interval count"),
    ('TECHNICAL.md', '(<<start|iso>> .. <<end|iso>>) prices the who',
     'states the model window'),
    ('TECHNICAL.md', 'sv`) span a different <<audit.days>>-day window,',
     'the audited-bill window, by its day count'),
    ('TECHNICAL.md', 'the same <<days>>-day window in the f',
     "states the model window's day or interval count"),
    ('TECHNICAL.md', 'kWh across 247 of the <<audit.days>> days,',
     'the audited-bill window, by its day count'),
    ('TECHNICAL.md', 'arithmetic, <<audit.days>>-day sum, period con',
     'the audited-bill window, by its day count'),
    ('TECHNICAL.md', ' peaks at 4.40 kW and 2025-07-25 at 6.64 kW, bot',
     'a night named in an investigation', {'window_date_is': 'one investigated night; it is the day after the first window day'}),
    ('TECHNICAL.md', 'electric window runs <<start|iso>> to <<end|iso>>; the statements',
     'states the model window'),
    ('TECHNICAL.md', 'udy uses the measured <<start|iso>> through <<end|iso>> meter',
     'states the model window'),
    ('TECHNICAL.md', 'vation window remains <<start|long>> through <<end|long>>.',
     'states the model window'),
    ('TECHNICAL.md', '($) | calendar months <<start|monyr>>*–<<end|monyr>>* (* = partial);',
     'names the first or last calendar month of the model window'),
    ('TECHNICAL.md', 'it, giving a complete <<audit.days>>-day actual of',
     'the audited-bill window, by its day count'),
    ('TECHNICAL.md', '.38 model window runs <<start|iso>> to <<end|iso>>, priced through',
     'states the model window'),
    ('TECHNICAL.md', 'dows are not the same <<days>> days, explains only ',
     "states the model window's day or interval count"),
    ('TECHNICAL.md', '<<audit.days>>-day coverage, and t',
     'the audited-bill window, by its day count'),
    ('TECHNICAL.md', 'a fully current-rate, <<days>>-day model via',
     "states the model window's day or interval count"),
    ('TECHNICAL.md', '  the <<days>>-day interval frame ',
     "states the model window's day or interval count"),
    ('TECHNICAL.md', ' only 216 of at least 365 days covered since',
     'the least number of days in a complete true-up year'),
    ('index.html', 'pan class="meta-v"><b><<start|abbr>> → <<end|abbr>></b> · rates eff',
     'states the model window'),
    ('index.html', 'riods covering a full <<audit.days>> days — + 12 gas) · S',
     'the audited-bill window, by its day count'),
    ('index.html', 'emand history (364-of-<<days>>-day hourly measurem',
     "states the model window's day or interval count"),
    ('index.html', '/b> across a complete <<audit.days>>-day audit of 12 sta',
     'the audited-bill window, by its day count'),
    ('index.html', ' in the model window, <<start|long>> to <<end|long>>. Shifting an as',
     'states the model window'),
    ('index.html', '37,845 gross cost. On <<end|abbr>>, their margins ',
     'names a model-window day'),
    ('index.html', 'e from Mar 1, 2026 to <<end|abbr>>. Two inputs tha',
     'names a model-window day'),
    ('index.html', 'SO data covers 364 of <<days>> days. Moving EV char',
     "states the model window's day or interval count"),
    ('index.html', '82/yr from a complete <<audit.days>>-day bill audit, Jun',
     'the audited-bill window, by its day count'),
    ('index.html', 'to $2,353 above it by <<end|abbr>>; no recovery da',
     'names a model-window day'),
    ('index.html', 'ted), across the full <<days>>-day window. Whole-h',
     "states the model window's day or interval count"),
    ('index.html', '<h3>Performance (<<start|monyr>> – <<end|monyr>>)</h3>',
     'names the first or last calendar month of the model window'),
    ('index.html', 'Center tool, captured July 24, 2026, gives the same',
     'the day a plan comparison was captured', _RUN),
    ('index.html', ' 3 policy</a>, across <<days>> days at published Ju',
     "states the model window's day or interval count"),
    ('index.html', 'class="small">Five of <<days>> days lack a matching',
     "states the model window's day or interval count"),
    ('index.html', 'ivery threshold, over <<start|iso>>–<<dsgs.end|iso>>. Dur',
     'the part of the 2025 DSGS season inside the model window'),
    ('index.html', 'ober DSGS season from <<start|iso>> through 2025-10',
     'names a model-window day'),
    ('index.html', '<tr><td><<start|monyr>>*</td><td>$20.25',
     'names the first or last calendar month of the model window'),
    ('index.html', '<tr><td><<end|monyr>>*</td><td>$51.09',
     'names the first or last calendar month of the model window'),
    ('index.html', ' (~$274/mo), complete <<audit.days>>-day audit, June 27,',
     'the audited-bill window, by its day count'),
    ('index.html', 'ion schedules for the <<start|iso>>–<<dsgs.end|iso>> part',
     'the part of the 2025 DSGS season inside the model window'),
    ('index.html', 'enue of $97–$213 over <<start|iso>>–<<dsgs.end|iso>>, dep',
     'the part of the 2025 DSGS season inside the model window'),
    ('index.html', 'oss the model window, <<start|long>> to <<end|long>>. About 81%, or ',
     'states the model window'),
    ('index.html', 'covers August 2025 to July 2026 and measures en',
     'the Tesla app Charge Stats window; data/extra_results.json records it'),
    ('index.html', ' in the model window, <<start|long>> to <<end|long>>. The windows di',
     'states the model window'),
    ('index.html', 'periods total exactly <<audit.days>> days. The longer pro',
     'the audited-bill window, by its day count'),
    ('index.html', 'otals cover different <<days>>-day windows. Their ',
     "states the model window's day or interval count"),
    ('index.html', '="win"><td>2026 (thru <<end|md>>)</td><td>9,893<',
     'names the last model-window day'),
    ('index.html', ' six stored cases. On <<end|abbr>>, the margin abo',
     'names a model-window day'),
    ('index.html', 's from Mar 1, 2026 to <<end|abbr>>. No recovery da',
     'names a model-window day'),
    ('index.html', 'ween Jun 29, 2026 and <<end|abbr>>, with a margin ',
     'names a model-window day'),
    ('index.html', 'he cost at $37,868 on <<end|abbr>>. It is one of t',
     'names a model-window day'),
    ('index.html', 'ue reaches $40,191 by <<end|abbr>> at the configur',
     'names a model-window day'),
    ('index.html', "f the analysis year's <<days>> days. Average grid i",
     "states the model window's day or interval count"),
    ('index.html', 'xport channels); last <<days>> days analyzed.</li>',
     "states the model window's day or interval count"),
    ('index.html', ' periods and the full <<audit.days>> days. One statement ',
     'the audited-bill window, by its day count'),
    ('index.html', "f the analysis year's <<days>> days. Hourly kg/MWh ",
     "states the model window's day or interval count"),
    ('index.html', 'nct rate vintages and 365 days per cell. A spr',
     'the least number of days the rate-spread adequacy rule needs'),
    ('index.html', 'demand, 5-min; 364 of <<days>> days in the analysis',
     "states the model window's day or interval count"),
    ('index.html', 'sis":{"window_start":"<<start|iso>>","window_end":"<<end|iso>>","interval_hour',
     'states the model window'),
    ('index.html', 'artial":true,"label":"<<start|monyr>>*"},{"id":"2025-',
     'names the first or last calendar month of the model window'),
    ('index.html', 'artial":true,"label":"<<end|monyr>>*"}],"home_stora',
     'names the first or last calendar month of the model window'),
    ('reusable-prompt.md', 'for a partial season (<<start|iso>> to <<dsgs.end|iso>>);',
     'the part of the 2025 DSGS season inside the model window'),
    ('research/battery-research-notes.md', 'earch notes (captured Jul 24, 2026; Powerwall 3 ch',
     'the day the notes were captured', _RUN),
    ('research/battery-research-notes.md', 'entives status (as of Jul 2026)',
     'the month the notes were written'),
    ('research/extended-research-notes.md', 'tory, CEA, NEM 2.0) — July 2026',
     'the month the notes were written'),
    ('research/privacy-linkage-review.md', 't_daily.csv` | Daily, <<days>> days | Yes | Daily p',
     "states the model window's day or interval count"),
    ('research/privacy-linkage-review.md', 'duction.csv` | Daily, <<days>> days plus total | Ye',
     "states the model window's day or interval count"),
    ('research/privacy-linkage-review.md', 'idation.csv` | Daily, <<days>> days | Yes | Three p',
     "states the model window's day or interval count"),
    ('research/privacy-linkage-review.md', 'ily mean temperature, <<days>> days. Not household ',
     "states the model window's day or interval count"),
    ('research/rates-reference.md', 'an analysis (captured July 24, 2026)',
     'the day the rates were captured', _RUN),
    ('research/rates-reference.md', '  unconfirmed; July 2026 bill reconstruc',
     'the month of one reconstructed bill'),
    ('research/rates-reference.md', 'rom My Energy Center (Jul 24, 2026)',
     'the day the account facts were captured', _RUN),
    ('research/sb868-portable-solar-storage.md', 'page manual, metadata 2025-07-25](https://ecoflo',
     "a vendor manual's metadata date", {'window_date_is': 'a vendor document date; it is the day after the first window day'}),
    ('research/sb868-portable-solar-storage.md', 'The comparison uses **<<start|iso>> through <<end|iso>>**, **<<intervals|comma>> meter intervals',
     'states the model window'),
    ('research/sb868-portable-solar-storage.md', 'itivity uses the same <<intervals|comma>> intervals from <<start|iso>> through <<end|iso>>. It keeps physi',
     'states the model window'),
    ('research/sb868-portable-solar-storage.md', 'fix bill. The partial <<start|monthyr>> and <<end|monthyr>> buckets stay se',
     'names the first or last calendar month of the model window'),
    ('research/sdge-plan-comparison-capture.md', 'Captured: Jul 24, 2026, from My Energy',
     'the day a plan comparison was captured', _RUN),
    ('research/sdge-plan-comparison-capture.md', 'prices the <<days>>-day interval window (<<start|iso>> to <<end|iso>>) at 6/1/2026 ta',
     'states the model window'),
]


# ---------------------------------------------------------------------------
# Places where the current tree already disagrees with the authority's
# convention. Listed, reported and counted; not exempted and not corrected here.
# ---------------------------------------------------------------------------
def _leaf(root, rel, *path):
    node = _json(root, rel)
    for key in path:
        node = node[key]
    return node


KNOWN_INCONSISTENCIES = [
    # (id, what is wrong, how to read the value, the value the convention
    #  would print, the form it prints instead)
    # None on this tree. The two that issue #325 recorded (the exclusive
    # window end in data/quiet_night_floor.json and the "ending" date in
    # data/lifetime_payback.json basis) were corrected in their generators.
]

# BLOCKED ON AN INPUT. A study whose generator cannot be rerun for the current
# model year because an input for that year does not exist yet. Its artifact
# keeps the window it was last run on, every one of its entries is classed
# under that study's own named window (never silently passed as the model
# window), and the entry here is counted and reported on every run. The entry
# FAILS when the artifact's window equals the model window, so it cannot
# outlive its cause: remove it, and re-class the study's entries as model.
BLOCKED_ON_INPUT = [
    # (id, what is blocked and on what, the OTHER_WINDOWS name it is classed
    #  under, how to read the artifact's own window start)
    ("soiling-blocked-on-rainfall",
     "analysis/soiling_analysis.py holds a typed rain-gauge table (PRECIP_IN) "
     "and rain events for the model year it was last run on. No rain record "
     "for the current model year is staged, so the generator and "
     "data/soiling_results.json are left as that earlier study; "
     "data/gross_import_decomposition.json reads that artifact as its "
     "soiling validation target.",
     "soil",
     lambda root: _leaf(root, "data/soiling_results.json", "meta", "window")[0]),
]

# Artifact fields that record the window's last day, inclusive. The count is
# the evidence beside each KNOWN_INCONSISTENCIES entry.
INCLUSIVE_END_SITES = (
    "data/marginal_capacity_value.json::window.end",
    "data/quiet_night_floor.json::window.end",
    "data/portable_equipment.json::window.window_end",
    "data/portable_solar_storage.json::provenance.window_end",
    "data/lifetime_payback.json::data_through",
)

# The generator literals of class model that are CODE (a call or a string
# constant, not a comment or docstring): the code sites the move must change.
# After issue #325's refactor they are the two dates in WINDOW_MODULE and
# nothing else: every other generator imports that module. A new one is
# reported as unlisted, and a LISTED one outside the module is refused by
# misplaced_window_literals; these two numbers pin the table.
WINDOW_MODULE = "model_window.py"
WINDOW_LITERAL_ENTRIES = 2
WINDOW_LITERAL_DATES = 2

# Comments and docstrings outside WINDOW_MODULE that still print a window date,
# each for a stated reason. Prose only: none of these is a code site.
WINDOW_PROSE_LEFT = set()
# None on this tree: the three soiling_analysis.py comments that printed the
# model window print the soiling study's own window (BLOCKED_ON_INPUT).


def misplaced_window_literals(table):
    """Findings for model-window dates typed outside WINDOW_MODULE. `table` is
    check_literals' [(entry, class, [occurrences])]. A code literal is refused
    wherever it is listed; a comment or docstring is refused unless
    WINDOW_PROSE_LEFT names it."""
    out = []
    for e, cls, occ in table:
        if cls != "model" or e[0] == WINDOW_MODULE:
            continue
        code = [o for o in occ if o.kind in ("code", "call")]
        for o in code:
            out.append(Finding(o.site, "misplaced", f"{o.kind} types the "
                               f"model-window date {o.text!r}; derive it from "
                               f"analysis/{WINDOW_MODULE} instead"))
        if not code and (e[0], e[1]) not in WINDOW_PROSE_LEFT:
            out.append(Finding(f"analysis/{e[0]} [{e[1]}]", "misplaced",
                               "a comment or docstring prints a model-window "
                               f"date; point it at analysis/{WINDOW_MODULE} "
                               "instead"))
    return out


def window_literals(root, f):
    """[(file, line, literal text, entry fragment, reason)], in file order."""
    _, table = check_literals(root, f)
    return [(e[0], o.line, o.text, e[1], e[2])
            for e, cls, occ in table if cls == "model"
            for o in occ if o.kind in ("code", "call")]


def _show(findings, limit=40):
    lines = [str(x) for x in findings]
    more = [f"... and {len(lines) - limit} more"] if len(lines) > limit else []
    return "\n  ".join(lines[:limit] + more)


def _survey(root, f, tables):
    """{surface: (findings, {site: class})} for one set of facts."""
    a_out, a_sites, used = check_artifacts(root, f, tables=tables)
    l_out, l_table = check_literals(root, f)
    d_out, d_table, autos = check_documents(root, f)
    return {
        "artifacts": (a_out, {k: v[0] for k, v in a_sites.items()}),
        "literals": (l_out, {f"analysis/{e[0]} [{e[1]}]": c
                             for e, c, _ in l_table}),
        "documents": (d_out, {f"{e[0]} [{e[1]}]": c for e, c, _ in d_table}),
    }, used, a_sites, l_table, d_table, autos


# ---------------------------------------------------------------------------
# Cases: the real tree
# ---------------------------------------------------------------------------
def case_the_authority_is_well_formed():
    win = read_authority(ROOT)
    assert win.intervals == 96 * win.days + sum(n - 96 for _, n in win.dst)
    assert win.months[0] == f"{win.start:%Y-%m}" and \
        win.months[-1] == f"{win.end:%Y-%m}"
    # the daylight-saving rule, against two years whose days are public record
    known = Window(dt.date(2023, 1, 1), dt.date(2024, 12, 31)).dst
    assert [d.isoformat() for d, _ in known] == [
        "2023-03-12", "2023-11-05", "2024-03-10", "2024-11-03"], known
    return (f"{AUTHORITY_FILE}:{AUTHORITY_KEY} is {win.start}..{win.end}, "
            f"{win.days} days, {win.intervals:,} intervals, daylight-saving "
            f"days {', '.join(str(d) for d, _ in win.dst)}")


def case_the_window_module_agrees_with_the_published_authority():
    """analysis/model_window.py sets the window the generators compute on;
    data/behavior_rebuild.json:window is what they published. Two statements
    of one window: they must agree, and behavior_rebuild.py must take its
    window from the module."""
    import model_window as MW
    win = read_authority(ROOT)
    got = (MW.START, MW.END, MW.DAYS, MW.INTERVALS, MW.dst_days())
    want = (win.start, win.end, win.days, win.intervals, win.dst)
    assert got == want, (
        f"analysis/{WINDOW_MODULE} says {got[0]}..{got[1]}, {got[2]} days, "
        f"{got[3]:,} intervals; {AUTHORITY_FILE}:{AUTHORITY_KEY} says "
        f"{want[0]}..{want[1]}, {want[2]} days, {want[3]:,} intervals. If the "
        "module moved, regenerate every artifact (behavior_rebuild.py first); "
        "until then the tree describes two model years.")
    assert MW.END_EXCLUSIVE == win.end + dt.timedelta(days=1)
    source = (ROOT / "analysis" / "behavior_rebuild.py").read_text()
    for line in ("WINDOW_START = MW.START_DT", "WINDOW_END = MW.END_EXCLUSIVE_DT"):
        assert re.search(rf"^{re.escape(line)}\b", source, re.M), (
            f"behavior_rebuild.py no longer holds `{line}`: the script that "
            "writes the authority must take its window from the module")
    users = sorted(p.name for p in generators(ROOT)
                   if re.search(r"^\s*import model_window\b", p.read_text(), re.M))
    assert len(users) >= 15, users
    return (f"analysis/{WINDOW_MODULE} and {AUTHORITY_FILE}:{AUTHORITY_KEY} "
            f"state one window ({win.start}..{win.end}, {win.days} days, "
            f"{win.intervals:,} intervals); behavior_rebuild.py takes it from "
            f"the module, as do {len(users)} generators in all")


def case_every_dated_artifact_value_is_classified_and_current():
    f = facts(ROOT)
    out, sites, used = check_artifacts(ROOT, f)
    assert not out, (f"{len(out)} artifact value(s) are stale or unclassified:"
                     f"\n  {_show(out)}\nA stale value: regenerate the artifact "
                     "from a generator that derives the window. An unlisted "
                     "value: add an ARTIFACT_RULES entry that says which window "
                     "it belongs to.")
    dead = [r[0] for i, r in enumerate(ARTIFACT_RULES) if i not in used]
    assert not dead, f"ARTIFACT_RULES entries that match nothing: {dead}"
    n = {}
    for cls, kind in sites.values():
        key = ("model, per-month series" if (cls, kind) == ("model", "months")
               else cls.split(":")[0])
        n[key] = n.get(key, 0) + 1
    return (f"all {len(sites)} dated fields in data/ are classified by "
            f"{len(ARTIFACT_RULES)} entries and current: "
            + ", ".join(f"{v} {k}" for k, v in sorted(n.items())))


def case_every_generator_date_literal_is_classified():
    f = facts(ROOT)
    out, table = check_literals(ROOT, f)
    assert not out, (f"{len(out)} generator date literal(s) are stale or "
                     f"unclassified:\n  {_show(out)}\nA new literal that sets "
                     "the window must be DERIVED from the authority instead. "
                     "Any other new literal needs a LITERALS entry with its "
                     "class and reason.")
    assert len({(e[0], e[1]) for e in LITERALS}) == len(LITERALS), "duplicates"
    idle = [e[:2] for e, _, occ in table if not occ]
    assert not idle, f"LITERALS entries that hold no date literal: {idle}"
    misplaced = misplaced_window_literals(table)
    assert not misplaced, (
        f"{len(misplaced)} model-window date(s) are typed outside "
        f"analysis/{WINDOW_MODULE}:\n  {_show(misplaced)}\nThe window is set "
        "in ONE place. Import model_window and derive the value.")
    listed = {(e[0], e[1]) for e in LITERALS}
    gone = sorted(WINDOW_PROSE_LEFT - listed)
    assert not gone, f"WINDOW_PROSE_LEFT names no LITERALS entry: {gone}"
    rows = window_literals(ROOT, f)
    assert {r[0] for r in rows} == {WINDOW_MODULE}, rows
    entries = len({(r[0], r[3]) for r in rows})
    assert (entries, len(rows)) == (WINDOW_LITERAL_ENTRIES, WINDOW_LITERAL_DATES), (
        f"the window-literal table holds {entries} entries and {len(rows)} "
        f"date literals; the pins say {WINDOW_LITERAL_ENTRIES} and "
        f"{WINDOW_LITERAL_DATES}. A literal that became derived lowers the "
        "pins; a new one must not be added.")
    n = {}
    for _, cls, _ in table:
        n[cls.split(":")[0]] = n.get(cls.split(":")[0], 0) + 1
    files = len({r[0] for r in rows})
    return (f"all {len(LITERALS)} entries over {len(generators(ROOT))} "
            f"generators are found ("
            + ", ".join(f"{v} {k}" for k, v in sorted(n.items()))
            + f"); WINDOW LITERALS, the code sites the move must change: "
              f"{len(rows)} date literals at {entries} sites in {files} file, "
              f"analysis/{WINDOW_MODULE}, and none in any other generator "
              f"(list them with --window-literals); {len(WINDOW_PROSE_LEFT)} "
              "comments or docstrings elsewhere still print a window date, "
              "each for a listed reason")


def case_every_document_window_statement_is_a_listed_site():
    f = facts(ROOT)
    out, table, autos = check_documents(ROOT, f)
    assert not out, (f"{len(out)} document statement(s) are stale or "
                     f"unlisted:\n  {_show(out)}\nA stale site: correct the "
                     "sentence. An unlisted one: add a SITES entry, as a "
                     "template of the window if it states the window.")
    assert len({(e[0], e[1]) for e in SITES}) == len(SITES), "duplicate sites"
    idle = [e[:2] for e, _, occ in table if not occ]
    assert not idle, f"SITES entries that cover no window-shaped text: {idle}"
    n = {}
    for _, cls, _ in table:
        n[cls.split(":")[0]] = n.get(cls.split(":")[0], 0) + 1
    return (f"all {len(SITES)} sites in {len(DOC_FILES)} documents are found "
            f"and state the derived value ("
            + ", ".join(f"{v} {k}" for k, v in sorted(n.items()))
            + "); date ranges that classify themselves as another window: "
            + ", ".join(f"{v} {k}" for k, v in sorted(autos.items())))


def _tracked_documents(root):
    import subprocess
    try:
        got = subprocess.run(["git", "ls-files", "*.md", "*.html"], cwd=root,
                             check=True, capture_output=True, text=True)
        return sorted(got.stdout.split("\n")[:-1])
    except (OSError, subprocess.CalledProcessError):   # pragma: no cover
        return sorted(DOC_FILES)


def case_every_tracked_document_is_scanned():
    tracked = _tracked_documents(ROOT)
    assert len(tracked) >= 15, tracked
    missing = sorted(set(tracked) - set(DOC_FILES))
    assert not missing, (f"tracked document(s) this suite does not scan: "
                         f"{missing}. Add each to DOC_FILES.")
    gone = sorted(x for x in DOC_FILES if not (ROOT / x).is_file())
    assert not gone, f"DOC_FILES names missing file(s): {gone}"
    return f"all {len(tracked)} tracked .md and .html files are scanned"


def case_every_other_window_is_read_from_its_source_and_used():
    f = facts(ROOT)
    _, used, a_sites, l_table, d_table, autos = _survey(ROOT, f, None)
    named = set(autos)
    for _, spec, _ in ARTIFACT_RULES:
        named |= {m.group(1).split(".")[0] for t in spec[1]
                  if isinstance(t, str) for m in _PLACE.finditer(t)}
    for e in LITERALS + SITES:
        named |= {m.group(1).split(".")[0] for m in _PLACE.finditer(e[1])}
    idle = sorted(set(OTHER_WINDOWS) - named)
    assert not idle, f"OTHER_WINDOWS entries that nothing uses: {idle}"
    for name in OTHER_WINDOWS:
        a, b = f[f"{name}.start"], f[f"{name}.end"]
        assert isinstance(a, dt.date) and isinstance(b, dt.date) and a <= b, name
    spans = "; ".join(f"{k} {f[k + '.start']}..{f[k + '.end']}"
                      for k in sorted(OTHER_WINDOWS))
    return (f"all {len(OTHER_WINDOWS)} other named windows load from their "
            f"sources and are used: {spans}")


def case_known_inconsistencies_are_still_present_and_reported():
    f = facts(ROOT)
    _, sites, _ = check_artifacts(ROOT, f)
    missing = [s for s in INCLUSIVE_END_SITES if s not in sites]
    assert not missing, f"INCLUSIVE_END_SITES names no field: {missing}"
    lines = []
    for name, what, read, convention, prints in KNOWN_INCONSISTENCIES:
        got = read(ROOT)
        assert got != render(convention, f), (
            f"{name}: the tree now prints {got!r}, the conventional value. "
            "The inconsistency is gone: remove its KNOWN_INCONSISTENCIES entry "
            "and change the entry that accepts the other form.")
        assert got == render(prints, f), (
            f"{name}: the tree prints {got!r}, neither the conventional "
            f"{render(convention, f)!r} nor the recorded {render(prints, f)!r}")
        lines.append(f"{name}: prints {got}, convention gives "
                     f"{render(convention, f)}")
    return (f"{len(KNOWN_INCONSISTENCIES)} KNOWN INCONSISTENCIES on this tree, "
            f"not corrected here ({len(INCLUSIVE_END_SITES)} artifact fields "
            f"record the inclusive last day): " + " | ".join(lines))


def case_studies_blocked_on_an_input_are_named_counted_and_still_blocked():
    """Every BLOCKED_ON_INPUT study is reported by name on every run. Its
    artifact must still carry a window that is NOT the model window (when it
    carries the model window the study was regenerated: the entry must go and
    the study's entries become model class), its named window must load from
    the artifact, and at least one artifact entry and one generator entry must
    be classed under that window, so the study is never passed silently."""
    f = facts(ROOT)
    _, sites, _ = check_artifacts(ROOT, f)
    lines = []
    for name, what, window, read in BLOCKED_ON_INPUT:
        assert window in OTHER_WINDOWS, f"{name}: no OTHER_WINDOWS[{window!r}]"
        got = str(read(ROOT))
        assert got != render("<<start|iso>>", f), (
            f"{name}: the artifact now starts on the model window's first day "
            f"({got}). The study was regenerated: remove its BLOCKED_ON_INPUT "
            "entry and class its entries as the model window.")
        assert got == render(f"<<{window}.start|iso>>", f), (
            f"{name}: the artifact starts {got}, not its named window's start")
        tag = f"<<{window}."
        in_rules = [r[0] for r in ARTIFACT_RULES
                    if any(tag in str(t) for t in r[1][1])]
        in_literals = [e[1] for e in LITERALS
                       if tag in e[1] or (len(e) > 3 and any(
                           tag in str(t) for t in e[3].get("within", ())))]
        assert in_rules and in_literals, (
            f"{name}: no artifact entry or no generator entry is classed "
            f"under {window!r} ({len(in_rules)} artifact, {len(in_literals)} "
            "generator)")
        lines.append(f"{name}: artifact window starts {got}, model window "
                     f"starts {render('<<start|iso>>', f)}; "
                     f"{len(in_rules)} artifact and {len(in_literals)} "
                     f"generator entries classed under {window!r}")
    return (f"{len(BLOCKED_ON_INPUT)} STUDY BLOCKED ON AN INPUT on this tree, "
            "not regenerated for the model year: " + " | ".join(lines))


# ---------------------------------------------------------------------------
# Cases: the checker itself
# ---------------------------------------------------------------------------
def case_a_moved_window_is_reported_at_every_model_site():
    """THE DEFECT. The authority moves in memory and nothing else does. Every
    entry of class model, on every surface, must be reported stale under the
    probe that changes its value; no entry of another window may be."""
    tables = _tables(ROOT)
    f = facts(ROOT)
    base = _survey(ROOT, f, tables)[0]
    dirty = [x for out, _ in base.values() for x in out]
    assert not dirty, f"the tree is not clean, so the probe proves nothing:\n  " \
                      f"{_show(dirty, 10)}"
    win = f["_win"]
    far = dt.timedelta(days=3 * 365 + 5)
    probes = (("moved to the issue #325 window", PROBE_WINDOW),
              ("shortened by one day", _shortened(win)),
              ("moved three years", Window(win.start + far, win.end + far)))
    seen = {s: set() for s in base}
    first, within, coincide = {}, {}, 0
    for label, probe in probes:
        got = _survey(ROOT, facts(ROOT, probe), tables)[0]
        for surface, (out, _) in got.items():
            classes = base[surface][1]
            stale = {x.site for x in out if x.tag == "stale"}
            wrong = sorted(s for s in stale
                           if classes.get(s, "").split(":")[0]
                           in ("other", "not-window"))
            assert not wrong, (f"{label}: {len(wrong)} {surface} entries of "
                               f"another window are reported stale: {wrong[:5]}")
            model = {s for s, c in classes.items() if c == "model"}
            seen[surface] |= stale & model
            if probe is PROBE_WINDOW:
                first[surface] = (len(stale & model), len(model))
                within[surface] = (
                    len({s for s in stale if classes.get(s) == "within-model"}),
                    sum(1 for c in classes.values() if c == "within-model"))
                coincide += sum(1 for x in out if x.tag == "coincide")
    missed = {surface: sorted(s for s, c in base[surface][1].items()
                              if c == "model" and s not in seen[surface])
              for surface in base}
    assert not any(missed.values()), (
        f"model-class entries that no probe reports stale: "
        f"{ {k: v[:5] for k, v in missed.items() if v} }")
    total = sum(n for n, _ in first.values())
    every = sum(n for _, n in first.values())
    return (f"with the authority moved in memory to {PROBE_WINDOW.start}.."
            f"{PROBE_WINDOW.end}, {total} of {every} model-class sites are "
            f"reported stale ("
            + ", ".join(f"{k} {a}/{b}" for k, (a, b) in first.items())
            + f"); the other {every - total} state only a count or a "
              "daylight-saving day that this move leaves unchanged, and each is "
              "reported stale by the one-day-shorter or the three-year probe. "
              "Hard-coded dates that must lie inside the window and fall "
              "outside the new one: "
            + ", ".join(f"{k} {a}/{b}" for k, (a, b) in within.items())
            + f". Not-window values that would equal a new window date: "
              f"{coincide}")


def case_a_wrong_or_new_artifact_value_is_reported():
    import copy
    f, tables = facts(ROOT), _tables(ROOT)
    win = f["_win"]
    other = (win.end - dt.timedelta(days=40)).isoformat()

    def tags(edit):
        t = copy.deepcopy({k: tables[k] for k in (
            "marginal_capacity_value.json", "pvoutput_daily.csv",
            "perfect_foresight_dispatch.json")})
        edit(t)
        return [(x.tag, x.site) for x in check_artifacts(ROOT, f, tables=t)[0]]

    def end(t):
        t["marginal_capacity_value.json"]["window"]["end"] = other

    def rows(t):
        t["pvoutput_daily.csv"]["date"].pop()

    def count(t):
        t["perfect_foresight_dispatch.json"]["lp_info"]["n_intervals"] += 96

    def field(t):
        t["marginal_capacity_value.json"]["second_window"] = {
            "from": other, "n_intervals": win.intervals}

    def artifact(t):
        t["new_study.json"] = {"meta": {"window": [other, win.end.isoformat()]}}
        t["new_series.csv"] = {"day": [other]}

    assert tags(lambda t: None) == []
    assert tags(end) == [
        ("stale", "data/marginal_capacity_value.json::window.end")], tags(end)
    assert [t for t, _ in tags(rows)] == ["stale", "stale"], tags(rows)
    assert tags(count) == [("stale", "data/perfect_foresight_dispatch.json::"
                            "lp_info.n_intervals")], tags(count)
    assert sorted(tags(field)) == [
        ("unlisted", "data/marginal_capacity_value.json::second_window.from"),
        ("unlisted", "data/marginal_capacity_value.json::second_window."
                     "n_intervals")], tags(field)
    assert sorted(tags(artifact)) == [
        ("unlisted", "data/new_series.csv::day.#0"),
        ("unlisted", "data/new_study.json::meta.window.#0"),
        ("unlisted", "data/new_study.json::meta.window.#1")], tags(artifact)
    return ("a changed window field, a shortened window series, a changed "
            "interval count, a new dated field and a new artifact are each "
            "reported at their own site (5 mutations)")


def case_a_new_generator_literal_is_reported():
    f = facts(ROOT)
    win, bills = f["_win"], bill_dates(ROOT)
    excl = win.end + dt.timedelta(days=1)
    source = ("import datetime as dt\n"
              f"END = dt.datetime({excl.year}, {excl.month}, {excl.day})\n"
              f"START = '{win.start.isoformat()}'\n"
              "OTHER = dt.date(2021, 3, 4)  # a comment with 2021-03-05\n"
              f"# the window ends {win.end.isoformat()}\n"
              "def f():\n"
              f"    '''Runs from {win.start.isoformat()} and from 2021-03-06.'''\n"
              f"    return f\"through {{x}} {win.end.isoformat()}\"\n")
    occ = scan_generator("analysis/new.py", source, win)
    got = sorted((o.kind, o.line) for o in occ)
    assert got == [("call", 2), ("call", 4), ("code", 3), ("code", 8),
                   ("comment", 5), ("doc", 7)], got
    out, _, _ = check_text("analysis/new.py", source, occ, [], f, bills, "broken")
    assert [x.tag for x in out] == ["unlisted"] * 6, out
    entries = [("new.py", "END = dt.datetime(<<end+1|args>>)", "sets it"),
               ("new.py", "START = '<<start|iso>>'", "sets it"),
               ("new.py", "OTHER = dt.date(2021, 3, 4)", "a fixed day"),
               ("new.py", "# the window ends <<end|iso>>", "says it"),
               ("new.py", "Runs from <<start|iso>> and", "says it"),
               ("new.py", "through {x} <<end|iso>>", "prints it")]
    out, classes, held = check_text("analysis/new.py", source, occ, entries,
                                    f, bills, "broken")
    assert not out and list(classes.values()).count("model") == 5, out
    # ... and a LISTED window date outside model_window.py is still refused:
    # three code literals, and two prose entries that no allow-list names
    table = [(e, classes[i], held.get(i, [])) for i, e in enumerate(entries)]
    refused = misplaced_window_literals(table)
    assert sorted((x.tag, x.site) for x in refused) == sorted(
        [("misplaced", "analysis/new.py:2"), ("misplaced", "analysis/new.py:3"),
         ("misplaced", "analysis/new.py:8"),
         ("misplaced", "analysis/new.py [# the window ends <<end|iso>>]"),
         ("misplaced", "analysis/new.py [Runs from <<start|iso>> and]")]), refused
    home = [((WINDOW_MODULE,) + e[1:], c, occ) for e, c, occ in table]
    assert misplaced_window_literals(home) == [], "the module itself is refused"
    # an entry of another class that sits on a window date must say why
    bad = [("new.py", f"START = '{win.start.isoformat()}'", "a fixed day")]
    out, _, _ = check_text("analysis/new.py", source, occ[1:2], bad, f, bills,
                           "broken")
    assert [x.tag for x in out] == ["coincide"], out
    return ("a date() call, a date string, an f-string date, and a window date "
            "in a comment or docstring are each found and reported until an "
            "entry classifies them; a fixed-fact entry on a window date is "
            "refused without its reason; a listed window date outside "
            f"{WINDOW_MODULE} is refused too (3 code literals, 2 comments)")


def case_a_new_or_reworded_document_statement_is_reported():
    f = facts(ROOT)
    win, bills = f["_win"], bill_dates(ROOT)
    a, b = f["audit.start"], f["audit.end"]
    text = (f"The model covers {_fmt(win.start, 'long')} to "
            f"{_fmt(win.end, 'long')}, {win.days} days and {win.intervals:,} "
            f"intervals ({_fmt(win.start, 'monyr')} to "
            f"{_fmt(win.end, 'monyr')}).\n"
            f"The audit covers {a.isoformat()} through {b.isoformat()}.\n"
            "An older study used 2021-01-01 through 2021-12-31.\n")
    occ, auto = scan_document("NEW.md", text, f, bills)
    assert sorted(o.kind for o in occ) == [
        "count", "count", "date", "date", "month", "month", "range"], occ
    assert auto == {"audit": 1}, auto
    out, _, _ = check_text("NEW.md", text, occ, [], f, bills, "broken")
    assert [x.tag for x in out] == ["unlisted"] * 7, out
    # a listed site that is reworded, or whose date is changed, is reported
    readme = (ROOT / "README.md").read_text()
    mine = [e for e in SITES if e[0] == "README.md" and klass(e[1]) == "model"]
    assert mine, "README.md lists no model-window site"
    for label, edit in (("value", lambda s: s.replace(str(win.start.year),
                                                     str(win.start.year - 9))),
                        ("wording", lambda s: s[:3] + "~" + s[3:])):
        shown = render(mine[0][1], f)
        changed = readme.replace(shown, edit(shown))
        assert changed != readme, label
        found, _, _ = check_text(
            "README.md", changed, scan_document("README.md", changed, f, bills)[0],
            [e for e in SITES if e[0] == "README.md"], f, bills, "broken")
        assert any(x.tag == "stale" and mine[0][1] in x.site for x in found), (
            label, found)
    return ("a new window statement (dates, month-years, day count, interval "
            "count) and a new foreign date range are each reported; a range "
            "equal to a named other window classifies itself; a listed site "
            "with a changed value or changed wording is reported under its "
            "own entry")


CASES = [
    case_the_authority_is_well_formed,
    case_the_window_module_agrees_with_the_published_authority,
    case_every_dated_artifact_value_is_classified_and_current,
    case_every_generator_date_literal_is_classified,
    case_every_document_window_statement_is_a_listed_site,
    case_every_tracked_document_is_scanned,
    case_every_other_window_is_read_from_its_source_and_used,
    case_known_inconsistencies_are_still_present_and_reported,
    case_studies_blocked_on_an_input_are_named_counted_and_still_blocked,
    case_a_moved_window_is_reported_at_every_model_site,
    case_a_wrong_or_new_artifact_value_is_reported,
    case_a_new_generator_literal_is_reported,
    case_a_new_or_reworded_document_statement_is_reported,
]


def main():
    if "--window-literals" in sys.argv:
        for name, line, text, _, why in window_literals(ROOT, facts(ROOT)):
            print(f"analysis/{name}:{line}  {text}  ({why})")
        return 0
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
