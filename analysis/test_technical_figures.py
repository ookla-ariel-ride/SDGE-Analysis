#!/usr/bin/env python3
"""TECHNICAL.md figure gate (issue #321): every figure in a mapped section is
compared with the artifact that section describes.

WHAT THIS EXISTS TO STOP. TECHNICAL.md restates artifact values in prose. A
generator change regenerates the artifact, and the prose keeps the old figure
unless a check compares the two. A hand list of sentences only covers the
sentences somebody thought of, so the inventory here is a SCAN: every `$`, `%`,
`¢`, `yr`/`years`, `kWh` and `therm(s)` figure inside a mapped section is
extracted and must be accounted for. Both ends of a range are figures: in
"4.2 to 8.3 years", "27.7–78.8%", "between 3 and 8 kWh" and "13.5/27 kWh" the
left bound takes the unit of the right bound, and in "$25–250/yr" the right
bound takes the `$` of the left.

SIGN. A figure printed with a minus or a plus sign matches only an artifact
value of that sign. A figure printed without a sign matches on magnitude,
because prose states direction in words ("saves $417") where the artifact
stores a signed delta. A pin is stricter: it names one key, so its figure and
that key's value must agree in sign, and a pin figure without a sign is
positive.

HOW A FIGURE IS ACCOUNTED FOR, in this order:

  matched   A number in one of the section's artifacts (a numeric leaf, a number
            inside a string, or a leaf x 100 for a percent) rounds to the figure
            at the figure's own number of decimals (a leaf x 100 also for a
            cents figure), with the sign rule above.
  ALLOW     The figure is not a leaf of the section's artifacts. Its entry is
            keyed by (section, figure text) and names a kind:
              derived         artifact leaves and an operator; RECOMPUTED here.
              other_artifact  a leaf of another tracked file; read here.
              constant        a literal in a tracked file; searched for here.
                              With `fraction=True` the file holds a percent
                              figure as a fraction (0.025 for 2.5%).
              floor           a stated lower bound ("$1,000+ savings"); the
                              expression is RECOMPUTED here and must be at
                              least the figure.
              lineage         history text, not a claim about the current
                              artifact; carries its reason.
              private_only    recomputable only from the private archive;
                              carries its reason. Not checked by any public
                              suite.
  PINS      A whole-number figure matches when ANY artifact number rounds to
            it, so a wrong figure can pass by coincidence. A pin binds one
            sentence fragment to one artifact key. It applies on top of the scan.

The suite fails on: a mapped heading that no longer exists; an unmatched figure
with no ALLOW entry; an ALLOW entry whose figure no longer needs it; a derived
entry whose recomputation disagrees; an other_artifact or constant entry whose
file no longer carries the value; a pin whose fragment is missing or whose
figure differs from its artifact key; a floor entry whose recomputed value is
below the figure.

A derived expression may hold a literal, K("100"), beside its leaves: a unit
conversion or a count the sentence itself states ("two years apart"). A literal
never replaces a leaf: an expression needs two leaves, or one leaf and a literal.

Public inputs only: TECHNICAL.md, data/ and analysis/ as tracked.
"""
import csv
import json
import pathlib
import re
import sys
from decimal import ROUND_HALF_EVEN, ROUND_HALF_UP, Decimal, InvalidOperation

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "analysis"))
import suite_runner  # noqa: E402

DOC = "TECHNICAL.md"

# ----------------------------------------------------------------------------
# Value references. A leaf names one value in one tracked file; an expression
# combines leaves. Both are plain tuples so an entry can be listed, compared
# and mutated.
# ----------------------------------------------------------------------------
def J(rel, *path):
    """One JSON leaf: J('data/x.json', 'a', 'b', 0)."""
    return ("json", rel, tuple(path))


def C(rel, column, **where):
    """One CSV cell: the `column` of the single row whose fields equal `where`."""
    return ("csv", rel, column, tuple(sorted(where.items())))


def CALL(name, *files):
    """A recomputation too long for an operator; `files` are what it reads."""
    return ("call", name, tuple(files))


def K(literal):
    """A literal operand of an expression: K("100"), K("0.02")."""
    return ("k", str(literal))


OPS = ("sum", "diff", "product", "ratio", "pct")
LEAVES = ("json", "csv")


def leaves(expr):
    if expr[0] in LEAVES:
        return [expr]
    if expr[0] in ("call", "k"):
        return []
    return [leaf for part in expr[1:] for leaf in leaves(part)]


class Tree:
    """The tracked tree as the checks read it, with optional in-memory
    replacements so a mutation case never touches a file."""

    def __init__(self, root=ROOT, doc=None, values=None, files=None):
        self.root = pathlib.Path(root)
        self.doc = doc
        self.values = values or {}   # leaf -> replacement value
        self.files = files or {}     # relative path -> replacement text
        self._json, self._csv, self._pools = {}, {}, {}

    def text(self, rel):
        if rel in self.files:
            return self.files[rel]
        return (self.root / rel).read_text()

    def document(self):
        return self.doc if self.doc is not None else self.text(DOC)

    def leaf(self, ref):
        if ref in self.values:
            return self.values[ref]
        if ref[0] == "json":
            _, rel, path = ref
            if rel not in self._json:
                self._json[rel] = json.loads(self.text(rel))
            node = self._json[rel]
            for key in path:
                node = node[key]
            return node
        _, rel, column, where = ref
        if rel not in self._csv:
            self._csv[rel] = list(csv.DictReader(self.text(rel).splitlines()))
        rows = [r for r in self._csv[rel]
                if all(r[k] == v for k, v in where)]
        assert len(rows) == 1, (
            f"{rel}: {len(rows)} rows match {dict(where)}, expected exactly one")
        return rows[0][column]

    def number(self, ref):
        value = self.leaf(ref)
        assert not isinstance(value, bool) and isinstance(value, (int, float, str, Decimal)), (
            f"{ref[1]} {ref[2]}: {value!r} is not a number")
        return value if isinstance(value, Decimal) else Decimal(str(value))

    def evaluate(self, expr):
        kind = expr[0]
        if kind in LEAVES:
            return self.number(expr)
        if kind == "call":
            return CALLS[expr[1]](self)
        if kind == "k":
            return Decimal(expr[1])
        parts = [self.evaluate(part) for part in expr[1:]]
        if kind == "sum":
            return sum(parts, Decimal(0))
        if kind == "product":
            out = Decimal(1)
            for part in parts:
                out *= part
            return out
        assert len(parts) == 2, f"{kind} takes two operands: {expr}"
        if kind == "diff":
            return parts[0] - parts[1]
        if kind == "ratio":
            return parts[0] / parts[1]
        if kind == "pct":
            return parts[0] / parts[1] * 100
        raise AssertionError(f"unknown operator {kind!r}")

    def pool(self, artifacts):
        """Rounded-number lookup over a section's artifacts."""
        if artifacts not in self._pools:
            numbers = set()
            for rel in artifacts:
                if rel.endswith(".json"):
                    _numbers(json.loads(self.text(rel)), numbers)
                else:
                    # Cell by cell: across a whole line the thousands-separator
                    # rule would join "2026,72.0" into one number.
                    for row in csv.reader(self.text(rel).splitlines()):
                        _numbers(row, numbers)
            self._pools[artifacts] = (numbers, {})
        return self._pools[artifacts]

    def in_pool(self, artifacts, target, decimals, pct, sign=None):
        numbers, cache = self.pool(artifacts)
        key = (decimals, pct)
        if key not in cache:
            rounded = {None: set(), "-": set(), "+": set()}
            for value in numbers:
                for scale in ((1, 100) if pct else (1,)):
                    for mode in (ROUND_HALF_UP, ROUND_HALF_EVEN):
                        try:
                            q = (abs(value) * scale).quantize(
                                Decimal(1).scaleb(-decimals), rounding=mode)
                        except ArithmeticError:  # too large to quantize: no match
                            continue
                        rounded[None].add(q)
                        if value <= 0 or q == 0:
                            rounded["-"].add(q)
                        if value >= 0 or q == 0:
                            rounded["+"].add(q)
            cache[key] = rounded
        return target in cache[key][sign]


def _fixture_boundary_gap(tree):
    """The hand-derived gap of the zero-crossing fixture in
    test_all_electric_endgame.py: ten winter days of 15-minute intervals from
    Monday 2026-01-05, each contributing 0.25 * (energy - credit + NBC). The
    fixture's own definition is checked first, so a change there fails here."""
    import datetime as dt
    import rates as R
    source = tree.text("analysis/test_all_electric_endgame.py")
    for needle in ("def _synthetic_frame(n_days=10):",
                   "start = dt.datetime(2026, 1, 5)",
                   "sum(0.25 * (R.energy(s, p) - R.credit(s, p) + R.NBC)"):
        assert needle in source, (
            f"analysis/test_all_electric_endgame.py no longer contains {needle!r}; "
            f"the recomputation here describes a fixture that changed")
    assert 1 not in R.SUMMER_MONTHS
    total = Decimal(0)
    for step in range(10 * 96):
        period = R.period_at(dt.datetime(2026, 1, 5) + dt.timedelta(minutes=15 * step))
        total += Decimal(repr(0.25 * (R.energy("W", period) - R.credit("W", period) + R.NBC)))
    return total


def _import_rates_outside_super_off_peak(tree):
    """Cents per imported kWh (energy rate plus NBC) in every on-peak and
    off-peak cell of the canonical rates module."""
    import rates as R
    return [Decimal(repr((R.energy(season, period) + R.NBC) * 100))
            for season in ("S", "W") for period in ("on", "off")]


def _cross_check_rows(tree):
    """(period rows in statement order, largest |netted_energy_cross_check_diff_usd|,
    the rows that hold it). Recomputed from the rows of data/irreducible_bill.json,
    not read from the artifact's own worst_residual_period or period_count."""
    import json
    doc = json.loads(tree.text("data/irreducible_bill.json"))
    rows = sorted(doc["periods"], key=lambda r: r["statement_date"])
    assert rows, "data/irreducible_bill.json has no period rows"
    sizes = [abs(Decimal(repr(r["netted_energy_cross_check_diff_usd"]))) for r in rows]
    worst = max(sizes)
    ties = [r for r, size in zip(rows, sizes) if size == worst]
    # The artifact's own summary must name the earliest row at the largest size, or
    # the sentence's "which the artifact names" is false whatever the prose says.
    named = doc["worst_residual_period"]
    assert (named["period"], named["statement_date"]) == (
        ties[0]["period"], ties[0]["statement_date"]), (
        f"the earliest period at the largest residual is {ties[0]['period']!r} and the "
        f"artifact names {named['period']!r}")
    assert doc["period_count"] == len(rows), (
        f"period_count is {doc['period_count']} and the artifact holds {len(rows)} rows")
    return rows, worst, ties


def _largest_absolute_cross_check_residual(tree):
    """The largest |netted_energy_cross_check_diff_usd| over every period row."""
    return _cross_check_rows(tree)[1]


def _cross_check_period_count(tree):
    """The number of period rows, as the prose prints it ("31")."""
    return str(len(_cross_check_rows(tree)[0]))


def _cross_check_named_period(tree):
    """The service dates of the earliest row at the largest residual, as the prose
    prints them: the artifact's "9/26/24 - 10/25/24" with an en dash."""
    return _cross_check_rows(tree)[2][0]["period"].replace(" - ", " – ")


_TIMES = {1: "once", 2: "twice", 3: "three times", 4: "four times", 5: "five times"}


def _cross_check_later_ties(tree):
    """How often the largest residual occurs again after the named period, in the
    words the prose uses ("twice"). The named period is the earliest row at that
    size, so every other row at that size is later."""
    later = len(_cross_check_rows(tree)[2]) - 1
    assert later in _TIMES, (
        f"{later} later periods hold the largest residual; {DOC} states a count this "
        "check has no word for (it also has no word for none)")
    return _TIMES[later]


def _cca_period_provider_deltas(tree):
    """Direction A's provider delta per priced period: the sum of
    provider_delta_usd over that period's priced cells in
    data/cca_bundled_counterfactual.json."""
    import json
    rows = json.loads(tree.text("data/cca_bundled_counterfactual.json"))[
        "direction_a_cca_repriced_at_bundled"]["priced_detail"]
    totals = {}
    for row in rows:
        key = (row["statement_date"], row["period"])
        totals[key] = totals.get(key, Decimal(0)) + Decimal(repr(row["provider_delta_usd"]))
    return totals


def _cca_cheaper_period_delta(tree, pick):
    cheaper = [v for v in _cca_period_provider_deltas(tree).values() if v < 0]
    assert cheaper, "no priced period has a negative provider delta"
    return pick(cheaper)


def _four_config_cost_slope(tree):
    """Least-squares $/kWh slope over the four priced battery configs: the two
    anchors of the published fit and the two it excludes."""
    import json
    model = json.loads(tree.text("data/battery_sizing_curve.json"))["cost_model"]
    points = [(Decimal(repr(c["kwh"])), Decimal(repr(c["cost_usd"])))
              for c in model["anchors"] + model["excluded_from_fit"]]
    assert len(points) == 4, f"{len(points)} priced configs, expected four"
    mean_x = sum(x for x, _ in points) / 4
    mean_y = sum(y for _, y in points) / 4
    return (sum((x - mean_x) * (y - mean_y) for x, y in points)
            / sum((x - mean_x) ** 2 for x, _ in points))


def _threeway_full_year_spread_pct(tree):
    """PVOutput's full-year total over the Enphase meter's, as a percent excess,
    from the daily rows of data/threeway_production_validation.csv."""
    rows = list(csv.DictReader(tree.text(
        "data/threeway_production_validation.csv").splitlines()))
    assert all(r["pvoutput"] and r["enphase_meter"] for r in rows), "a day lacks a source"
    pvoutput = sum(Decimal(r["pvoutput"]) for r in rows)
    enphase = sum(Decimal(r["enphase_meter"]) for r in rows)
    return (pvoutput - enphase) / enphase * 100


def _smallest_cross_checked_battery_saving(tree):
    """The smallest of the four battery_dispatch_policies.json savings the sizing
    curve is cross-checked against."""
    import json
    doc = json.loads(tree.text("data/battery_dispatch_policies.json"))
    return min(Decimal(repr(v)) for v in (
        doc["pw3"]["value"]["save"], doc["pw3x"]["value"]["save"],
        doc["post_behavior"]["mid"]["battery_marginal"],
        doc["post_behavior"]["high"]["battery_marginal"]))


def _gas_window_therms(tree):
    """The sum of the monthly rows of data/gas_monthly_therms.csv."""
    rows = list(csv.DictReader(tree.text("data/gas_monthly_therms.csv").splitlines()))
    assert rows, "data/gas_monthly_therms.csv has no rows"
    return sum(Decimal(r["therms"]) for r in rows)


def _hour_weighted_all_in_rate(tree):
    """rates.allin averaged over the 35,040 fifteen-minute stamps of the analysis
    year, each assigned its season and its period by rates.period_at. The window
    start comes from the committed model window, not from this file."""
    import datetime as dt
    import json
    import rates as R
    start = dt.datetime.fromisoformat(json.loads(tree.text(
        "data/portable_solar_storage.json"))["provenance"]["window_start"])
    total = Decimal(0)
    for step in range(35040):
        stamp = start + dt.timedelta(minutes=15 * step)
        season = "S" if stamp.month in R.SUMMER_MONTHS else "W"
        total += Decimal(repr(R.allin(season, R.period_at(stamp))))
    return total / 35040


CALLS = {
    "hour_weighted_all_in_rate": _hour_weighted_all_in_rate,
    "phantom_kwh_at_the_all_in_rate":
        lambda tree: _hour_weighted_all_in_rate(tree) * Decimal(repr(json.loads(
            tree.text("data/deep_results.json"))["phantom"]["annual_kwh"])),
    "gas_window_therms": _gas_window_therms,
    "least_negative_cca_period_delta": lambda tree: _cca_cheaper_period_delta(tree, max),
    "most_negative_cca_period_delta": lambda tree: _cca_cheaper_period_delta(tree, min),
    "four_config_cost_slope": _four_config_cost_slope,
    "threeway_full_year_spread_pct": _threeway_full_year_spread_pct,
    "smallest_cross_checked_battery_saving": _smallest_cross_checked_battery_saving,
    "largest_absolute_cross_check_residual": _largest_absolute_cross_check_residual,
    "cross_check_period_count": _cross_check_period_count,
    "cross_check_named_period": _cross_check_named_period,
    "cross_check_later_ties": _cross_check_later_ties,
    "fixture_boundary_gap": _fixture_boundary_gap,
    "lowest_import_cents_outside_super_off_peak":
        lambda tree: min(_import_rates_outside_super_off_peak(tree)),
    "highest_import_cents_outside_super_off_peak":
        lambda tree: max(_import_rates_outside_super_off_peak(tree)),
}

NUM = re.compile(r"-?\d[\d,]*\.?\d*(?:[eE][-+]?\d+)?")
# A number inside artifact text. A hyphen that follows a word character joins
# two tokens ("2025-06-27", "3-8"), so it is not a minus sign there.
NUM_IN_TEXT = re.compile(r"(?:(?<![\w)])[−-])?\d[\d,]*\.?\d*(?:[eE][-+]?\d+)?")
_N = r"\d[\d,]*(?:\.\d+)?"
# A sign character is a sign only where it does not join two tokens.
_SIGN = r"(?<![\w.,$%/)\]−+-])[−+-]"
# A bare number starts a figure only where it is not the tail of another token
# (a date, an issue number, a rate after "$").
_BARE = r"(?<![\w.,$/#−+-])"
_UNIT = r"\s?%|\s?¢|[ -](?:yr|years?)\b|\s(?:kWh|therms?)\b"
FIG = re.compile(
    rf"(?P<usd>(?:{_SIGN})?\$[−-]?{_N})(?![\d])"
    rf"|(?P<pct>(?:{_SIGN}|(?<![\w.,])){_N})\s?%"
    rf"|(?P<cents>(?:{_SIGN}|{_BARE}){_N})\s?¢"
    rf"|(?P<yr>(?:{_SIGN}|{_BARE}){_N})[ -](?:yr|years?)\b"
    rf"|(?P<q>(?:{_SIGN}|{_BARE}){_N})\s(?P<unit>kWh|therms?)\b")
# Ranges whose two bounds share one printed unit. `a` and `b` are the bounds.
RANGES = (
    # "A to B unit", "A–B unit", "A-B unit": the unit follows B.
    re.compile(rf"(?P<a>(?:{_SIGN}|{_BARE}){_N})(?:\s?(?:–|-)\s?|\sto\s)"
               rf"(?P<b>{_N})(?P<unit>{_UNIT})"),
    # "A/B unit", "A / B / C unit": every member takes the unit. `mid` holds
    # the members between the first and the last.
    re.compile(rf"(?P<a>{_BARE}{_N})(?P<mid>(?:\s?/\s?{_N})*?)\s?/\s?"
               rf"(?P<b>{_N})(?P<unit>{_UNIT})"),
    # "between A and B unit".
    re.compile(rf"\bbetween\s(?P<a>[−+-]?{_N})\sand\s(?P<b>[−+-]?{_N})(?P<unit>{_UNIT})"),
    # "$A–B", "$A-B", "$A to B": the `$` precedes A. B must carry no unit of its
    # own, or it is a figure of that unit and not a dollar bound.
    re.compile(rf"(?P<a>(?:{_SIGN})?\$[−-]?{_N})(?:\s?(?:–|-)\s?|\sto\s)"
               rf"(?P<b>{_N})(?![\d$])(?!{_UNIT})(?P<unit>)"),
)
HEADING = re.compile(r"#{2,3} ")
SUBHEADING = re.compile(r"### ")


def _dec(token):
    return Decimal(token.replace(",", "").replace("−", "-").rstrip("."))


def _numbers(obj, out):
    if isinstance(obj, dict):
        for k, v in obj.items():
            _numbers(k, out)
            _numbers(v, out)
    elif isinstance(obj, list):
        for v in obj:
            _numbers(v, out)
    elif isinstance(obj, bool) or obj is None:
        pass
    elif isinstance(obj, (int, float)):
        out.add(Decimal(repr(obj)))
    elif isinstance(obj, str):
        for token in NUM_IN_TEXT.findall(obj):
            try:
                out.add(_dec(token))
            except InvalidOperation:
                pass


def rounds_to(value, target, decimals, pct=False, sign=None):
    """True when `value` (or value x 100 for a percent or a cents figure)
    rounds to `target`. With `sign` ("-" or "+"), `value` must also have that
    sign, unless the figure is zero at its own decimals."""
    if sign and target != 0 and (value < 0) != (sign == "-"):
        return False
    for scale in ((1, 100) if pct else (1,)):
        for mode in (ROUND_HALF_UP, ROUND_HALF_EVEN):
            try:
                if target == (abs(value) * scale).quantize(
                        Decimal(1).scaleb(-decimals), rounding=mode):
                    return True
            except ArithmeticError:  # too large to quantize: no match
                pass
    return False


class Figure(tuple):
    """(text, kind, value, decimals, offset, end, sign). `value` is the
    magnitude; `sign` is "-", "+" or None as printed; `offset:end` is the span
    whose removal removes the figure."""
    text, kind, value, decimals, offset, end, sign = (
        property(lambda self, i=i: self[i]) for i in range(7))

    @property
    def scaled(self):
        """True when an artifact leaf x 100 can state the figure."""
        return self.kind in ("pct", "cents")


_UNIT_KIND = {"%": "pct", "¢": "cents", "yr": "yr", "year": "yr", "years": "yr",
              "kWh": "q", "therm": "q", "therms": "q"}


def _figure(text, kind, token, offset, end):
    sign = None
    for ch in token:
        if ch in "−-+":
            sign = "+" if ch == "+" else "-"
    number = token.translate({ord(c): None for c in "−-+$,"})
    decimals = len(number.split(".")[1]) if "." in number else 0
    return Figure((" ".join(text.split()), kind, Decimal(number), decimals,
                   offset, end, sign))


def figures(body):
    """Every figure in a section body, in document order."""
    out, taken = [], []
    for pattern in RANGES:
        for m in pattern.finditer(body):
            if any(m.start() < e and s < m.end() for s, e in taken):
                continue
            taken.append(m.span())
            unit = m.group("unit")
            if unit == "":
                kind, a_text, b_text = "usd", m.group("a"), "$" + m.group("b")
            else:
                kind = _UNIT_KIND[unit.strip(" -\n\t")]
                a_text, b_text = m.group("a") + unit, m.group("b") + unit
            out.append(_figure(a_text, kind, m.group("a"), *m.span("a")))
            if m.groupdict().get("mid"):
                for mid in re.finditer(_N, m.group("mid")):
                    at = m.start("mid") + mid.start()
                    out.append(_figure(mid.group(0) + unit, kind, mid.group(0),
                                       at, at + len(mid.group(0))))
            out.append(_figure(b_text, kind, m.group("b"), m.start("b"), m.end()))
    for m in FIG.finditer(body):
        if any(m.start() < e and s < m.end() for s, e in taken):
            continue
        kind = "q" if m.lastgroup == "unit" else m.lastgroup
        out.append(_figure(m.group(0), kind, m.group(kind), *m.span()))
    return sorted(out, key=lambda f: f.offset)


# ----------------------------------------------------------------------------
# The section map. `start` is a heading prefix, or (with `marker=True`) text
# inside a section. The body runs to `stop`, or to the next heading.
# ----------------------------------------------------------------------------
def S(sid, start, artifacts, stop=None, marker=False):
    return {"id": sid, "start": start, "stop": stop, "marker": marker,
            "artifacts": tuple(f"data/{name}" for name in artifacts)}


# Sections that state no figure today. They are mapped with no artifact, so a
# figure added to one of them fails until it has an entry.
_NO_FIGURES = ("2.1", "2.2", "2.3", "2.6", "3.30", "5.1", "5.2", "11.1", "11.4", "11.6")

SECTIONS = [S(_sid, f"### {_sid} ", []) for _sid in _NO_FIGURES] + [
    S("3.4-package", "**The committed `data/package_results.json` was regenerated**",
      ["package_results.json"], marker=True),
    S("2.4", "### 2.4 ", ["pvoutput_yearly_2020-2025.csv"]),
    S("2.5", "### 2.5 ", ["gas_monthly_therms.csv"]),
    S("2.7", "### 2.7 ", ["gas_bill_summary.csv"]),
    S("3.0", "### 3.0 ", []),
    S("3.1", "### 3.1 ", ["plan_results.csv"]),
    S("3.2", "### 3.2 ", ["plan_results.csv"]),
    S("3.3", "### 3.3 ", ["battery_sim.json", "backup_endurance.json"]),
    S("3.5", "### 3.5 ", ["deep_results.json"]),
    S("3.6", "### 3.6 ", ["behavior_rebuild.json"]),
    S("3.7", "### 3.7 ", ["extra_results.json", "report_data.json", "weather_results.json",
                          "threeway_production_validation.csv"]),
    S("3.8", "### 3.8 ", ["behavior_rebuild.json"]),
    S("3.9", "### 3.9 ", ["soiling_results.json"]),
    S("3.10", "### 3.10 ", ["carbon_results.json"]),
    S("3.11-lifetime", "**Lifetime payback.**", ["lifetime_payback.json"],
      stop="**`data/extra_results.json` keys**", marker=True),
    S("3.12", "### 3.12 ", ["lifetime_payback.json"]),
    S("3.12b", "### 3.12b ", ["plan_results.csv"]),
    S("3.12c", "### 3.12c ", ["extra_results.json", "wall_charger_daily.csv"]),
    S("3.13", "### 3.13 ", ["battery_dispatch_policies.json"]),
    S("3.14", "### 3.14 ", ["extended_results.json"]),
    S("3.15", "### 3.15 ", ["carbon_fullyear_results.json"]),
    S("3.16", "### 3.16 ", ["battery_plan_matrix.json"]),
    S("3.17", "### 3.17 ", ["carbon_dispatch_tradeoff.json"]),
    S("3.18", "### 3.18 ", ["nem3_grandfathering.json"]),
    S("3.19", "### 3.19 ", ["dsgs_vpp_backtest.json", "dsgs_event_calendar_2025.csv"]),
    S("3.20", "### 3.20 ", ["cca_generation_rates.csv"]),
    S("3.21", "### 3.21 ", ["cca_bundled_counterfactual.json"]),
    S("3.22", "### 3.22 ", ["battery_sizing_curve.json"]),
    S("3.23", "### 3.23 ", ["perfect_foresight_dispatch.json"]),
    S("3.24", "### 3.24 ", ["tou_structure_stress.json"]),
    S("3.25", "### 3.25 ", ["uncertainty_results.json"]),
    S("3.26", "### 3.26 ", ["gross_import_decomposition.json"]),
    S("3.27", "### 3.27 ", ["reprice_by_vintage.json"]),
    S("3.28", "### 3.28 ", ["quiet_night_floor.json"]),
    S("3.29", "### 3.29 ", ["all_electric_endgame.json", "heat_pump_conversion.json"]),
    S("3.31", "### 3.31 ", ["marginal_capacity_value.json"]),
    S("3.32", "### 3.32 ", ["portable_solar_storage.json"]),
    S("3.32a", "### 3.32a ", ["portable_equipment.json"]),
    S("3.33", "### 3.33 ", ["service_voltage.json"]),
    S("12-cross-check", "**The independent cross-check.**", ["irreducible_bill.json"],
      stop="**Two parsing gaps found while building this.**", marker=True),
]


class MissingSection(AssertionError):
    pass


def section_body(text, sec):
    """(first line number, body) of one mapped section."""
    lines = text.split("\n")
    hits = [i for i, line in enumerate(lines)
            if (sec["start"] in line if sec["marker"] else line.startswith(sec["start"]))]
    if len(hits) != 1:
        raise MissingSection(
            f"section {sec['id']}: {sec['start']!r} found {len(hits)} times in "
            f"{DOC}, expected exactly once")
    first = hits[0]
    if sec["stop"] is None:
        ends = [i for i in range(first + 1, len(lines)) if HEADING.match(lines[i])]
        last = ends[0] if ends else len(lines)
    else:
        ends = [i for i in range(first + 1, len(lines)) if sec["stop"] in lines[i]]
        if not ends:
            raise MissingSection(
                f"section {sec['id']}: stop text {sec['stop']!r} not found after "
                f"its start in {DOC}")
        last = ends[0]
    return first + 1, "\n".join(lines[first:last])


def coverage(text):
    """(whole '### ' sections mapped, part-mapped, not mapped) by heading line."""
    lines = text.split("\n")
    heads = [i for i, line in enumerate(lines) if SUBHEADING.match(line)]
    whole, part = set(), set()
    for sec in SECTIONS:
        first = section_body(text, sec)[0] - 1
        if sec["marker"]:
            part.add(max(i for i in heads if i <= first))
        else:
            whole.add(first)
    part -= whole
    rest = [lines[i] for i in heads if i not in whole and i not in part]
    return len(whole), len(part), rest


# ----------------------------------------------------------------------------
# The allow-list: every figure that is not a leaf of its section's artifacts.
# ----------------------------------------------------------------------------
KINDS = ("derived", "floor", "other_artifact", "constant", "lineage", "private_only")
ALLOW = {}


def allow(section, figure, kind, **detail):
    assert (section, figure) not in ALLOW, (section, figure)
    ALLOW[(section, figure)] = dict(detail, kind=kind)


BR = "data/behavior_rebuild.json"
BDP = "data/battery_dispatch_policies.json"
LP = "data/lifetime_payback.json"
PFD = "data/perfect_foresight_dispatch.json"
RV = "data/reprice_by_vintage.json"
AEE = "data/all_electric_endgame.json"
GAS_DETAIL = "data/bill_gas_detail.csv"
GAS_PERIODS = "data/bill_periods_gas.csv"
PVO = "data/pvoutput_daily.csv"
CDT = "data/carbon_dispatch_tradeoff.json"
NEM3 = "data/nem3_grandfathering.json"
MCV = "data/marginal_capacity_value.json"
BPM = "data/battery_plan_matrix.json"
BD = "data/bill_decomposition.json"
CCA_CF = "data/cca_bundled_counterfactual.json"
BSC = "data/battery_sizing_curve.json"
TSS = "data/tou_structure_stress.json"
UR = "data/uncertainty_results.json"
GID = "data/gross_import_decomposition.json"

_HIGH_POWER = (BR, "high_power_intervals", "by_band")
_OFFPEAK_HIGH_POWER = ("sum",
                       J(*_HIGH_POWER, "off_peak_9pm_to_midnight", "import_kwh"),
                       J(*_HIGH_POWER, "off_peak_other_hours", "import_kwh"))
_NOT_DETECTED_EV = ("diff", _OFFPEAK_HIGH_POWER, J(BR, "detection", "ev_kwh_offpeak"))
_SHIFT_A = (BR, "ev_shift_band_split", "a")
_VINTAGE_GAP = ("diff", J(RV, "native_window_total"), J(RV, "actual_total_sum"))
# The same gap in the direction the effects are signed (actual less modeled), so
# a negative effect is a positive share of it.
_VINTAGE_GAP_SIGNED = ("diff", J(RV, "actual_total_sum"), J(RV, "native_window_total"))


def _gas_rate(column, segment):
    return C(GAS_DETAIL, column, statement_date="2025-01-29",
             charge_type="gas_service", segment=segment)


def _segment_days(segment):
    return C(GAS_DETAIL, "segment_days", statement_date="2025-10-29",
             charge_type="gas_service", segment=segment)


# 3.8 behavior_rebuild
allow("3.8", "$2,464", "other_artifact", ref=J(BDP, "pw3", "value", "save"))
allow("3.8", "$2,378", "other_artifact",
      ref=J(BDP, "post_behavior", "mid", "battery_marginal"))
for _band, _fig in (("on_peak", "34.8%"), ("off_peak_9pm_to_midnight", "11.9%"),
                    ("off_peak_other_hours", "53.3%")):
    allow("3.8", _fig, "derived",
          expr=("pct", J(*_SHIFT_A, "source_kwh_by_band", _band),
                J(*_SHIFT_A, "source_kwh_total")))
allow("3.8", "2,548.2 kWh", "derived", expr=_OFFPEAK_HIGH_POWER)
allow("3.8", "840.7 kWh", "derived", expr=_NOT_DETECTED_EV)

# 3.11 lifetime paragraph, 3.12 lifetime_payback
allow("3.11-lifetime", "$4,952", "derived",
      expr=("diff", J(LP, "nosolar_bill_usd"), J(BR, "baseline", "model_bill")))
allow("3.11-lifetime", "$4,901", "other_artifact", ref=J(BR, "baseline", "model_bill"))
allow("3.12", "0.54 kWh", "other_artifact",
      ref=J("data/tou_audit_summary.json", "midday_sop_changeover", "best_residual_kwh"))

# 3.13 battery_dispatch_policies
allow("3.13", "840.7 kWh", "derived", expr=_NOT_DETECTED_EV)
allow("3.13", "8,520 kWh", "derived",
      expr=("sum", J("data/report_data.json", "periods_chart", "import_kwh", 1),
            J("data/report_data.json", "periods_chart", "import_kwh", 2)))
allow("3.13", "$2,543.47", "other_artifact", ref=J(PFD, "perfect_foresight_save_usd"))
allow("3.13", "$79.47", "other_artifact",
      ref=J(PFD, "published_comparison", "optimality_gap_usd"))
allow("3.13", "3.23%", "other_artifact",
      ref=J(PFD, "published_comparison", "optimality_gap_pct_of_published"))
for _fig, _bound in (("51¢", "lowest"), ("87¢", "highest")):
    allow("3.13", _fig, "derived",
          expr=CALL(f"{_bound}_import_cents_outside_super_off_peak", "analysis/rates.py"))
allow("3.13", "40 kWh", "lineage",
      reason="the size of a convention gap the same sentence says is closed")
allow("3.13", "6.3%", "private_only",
      reason="share of 15-minute intervals with both import and export; needs "
             "the interval export, which is not tracked")
allow("3.13", "47.6%", "private_only",
      reason="midday share of the surplus the greedy policy stores; the "
             "artifact records the published value policy only")
allow("3.13", "50%", "private_only",
      reason="off-peak share of the surplus the greedy policy stores; the "
             "artifact records the published value policy only")

# 3.14 extended_results
allow("3.14", "$150", "other_artifact",
      ref=J("data/dsgs_vpp_backtest.json", "tesla_sanity_check_note"))
allow("3.14", "$350", "other_artifact",
      ref=J("data/dsgs_vpp_backtest.json", "tesla_sanity_check_note"))
allow("3.14", "$1.50", "constant", file="analysis/extended_findings.py",
      text='_bdp["pw3"][_pol]["save"]) <= 1.5, (')

# 3.15 carbon_fullyear
for _fig in ("0.039%", "0.137%"):
    allow("3.15", _fig, "private_only",
          reason="hour-by-hour difference against the raw CAISO day cache, "
                 "which is not tracked")

# 3.17 carbon_dispatch_tradeoff
allow("3.17", "14.6%", "private_only",
      reason="share of solar-surplus intervals above the charge threshold; "
             "needs the interval export, which is not tracked")
allow("3.17", "79%", "derived",
      expr=("pct", J(CDT, "policies", "C_union", "savings_vs_baseline_usd"),
            J(CDT, "policies", "A_cost_min", "savings_vs_baseline_usd")))

# 3.18 nem3_grandfathering
allow("3.18", "$2,106.32", "derived",
      expr=("diff", J(NEM3, "nbt_counterfactual", "NBT00", "annual_bill_usd"),
            J(NEM3, "nem2", "annual_bill_usd_modeled")))

# 3.19 dsgs_vpp_backtest: two run results the generator source states and the
# artifact does not record.
allow("3.19", "0.03%", "constant", file="analysis/dsgs_vpp_backtest.py",
      text="(this run found <0.03% relative spread per month)")
allow("3.19", "10.8%", "constant", file="analysis/dsgs_vpp_backtest.py",
      text="same UDC2/Residential/Stationary/2-hr aggregations (~10.8%)")

# 3.27 reprice_by_vintage
allow("3.27", "$1,622", "lineage",
      reason="the gap as an earlier section of this document stated it; the "
             "current gap is the $1,619.16 entry")
allow("3.27", "$1,619.16", "derived", expr=_VINTAGE_GAP)
allow("3.27", "16.9%", "derived",
      expr=("pct", J(RV, "generation_tou_window_effect"), _VINTAGE_GAP))
allow("3.27", "76.3%", "derived", expr=("pct", J(RV, "residual_total"), _VINTAGE_GAP))

# 3.29 all_electric_endgame, heat_pump_conversion
allow("3.29", "16.24 therms", "constant", file="analysis/test_heat_pump_conversion.py",
      text="assert abs(measured - 16.24) < 0.005, measured")
allow("3.29", "3.2 therms", "constant", file="analysis/all_electric_endgame.py",
      text="DRYER_THERMS_PER_MONTH_RANGE = (3.2, 9.0)\n")
allow("3.29", "-0.75 kWh", "constant", file="analysis/test_all_electric_endgame.py",
      text="Each interval starts at -0.75 net kWh (0.1 import, 0.85 export).")
allow("3.29", "0.5 therm", "constant", file="analysis/heat_pump_conversion.py",
      text="SEGMENT_ALLOCATION_TOLERANCE_THERMS = 0.5\n")
allow("3.29", "0.46875 therms", "derived",
      expr=("product",
            ("diff", C(GAS_PERIODS, "therms", statement_date="2025-10-29"),
             C(GAS_PERIODS, "baseline_allowance_therms", statement_date="2025-10-29")),
            ("ratio", _segment_days("0"),
             ("sum", _segment_days("0"), _segment_days("1")))))
allow("3.29", "$26.18", "constant", file="analysis/test_all_electric_endgame.py",
      text="assert abs(true_whole_bill_savings - 26.18) < 0.005")
allow("3.29", "$288.00", "derived",
      expr=("diff", J(AEE, "water_heater_conversion", "floor_savings_annual_usd"),
            J(AEE, "water_heater_conversion", "electric_cost_by_scenario",
              "central_3.88", "super_off_peak", "electric_cost_increase_usd")))
allow("3.29", "$767.25", "derived",
      expr=("sum",
            J(AEE, "sequencing_and_paybacks", "gas_states", "gas_savings_usd",
              "furnace_alone"),
            J(AEE, "sequencing_and_paybacks", "gas_states", "gas_savings_usd",
              "water_heater_alone")))
allow("3.29", "$1.56901", "other_artifact", ref=_gas_rate("baseline_rate", "0"))
allow("3.29", "$1.87417", "other_artifact", ref=_gas_rate("nonbaseline_rate", "0"))
allow("3.29", "$1.61980", "other_artifact", ref=_gas_rate("baseline_rate", "1"))
allow("3.29", "$1.91783", "other_artifact", ref=_gas_rate("nonbaseline_rate", "1"))
for _fig in ("$0.14", "$2.74", "$0.13"):
    allow("3.29", _fig, "lineage",
          reason="electric_interaction_overstatement_usd as it stood at issues "
                 "#119 and #127; the passage records why the method changed")
for _fig in ("$191.67", "$194.28", "97.7 yr", "96.4 yr"):
    allow("3.29", _fig, "lineage",
          reason="complete_transition_payback before and after issue #127; "
                 "the passage records that the change was small")
allow("3.29", "48.0 kWh", "constant", file="analysis/test_all_electric_endgame.py",
      text='assert joint["solar_absorbed_kwh"] == 48, joint')
allow("3.29", "0.5 kWh", "constant", file="analysis/test_all_electric_endgame.py",
      text='assert np.allclose(wh_added["uniform"], 0.5, atol=1e-12)')
allow("3.29", "$11.8272", "derived",
      expr=CALL("fixture_boundary_gap", "analysis/test_all_electric_endgame.py",
                "analysis/rates.py"))

# 3.31 marginal_capacity_value
allow("3.31", "$0.14", "derived",
      expr=("diff", J(MCV, "clipping", "scaled_ceiling", "bill_delta_usd_yr"),
            J(MCV, "clipping", "fixed_ceiling", "bill_delta_usd_yr")))

# 2.5 gas_monthly_therms; 3.0 and 3.1: constants of the plan model
allow("2.5", "342.6 therms", "derived",
      expr=CALL("gas_window_therms", "data/gas_monthly_therms.csv"))
allow("3.0", "0.5 kWh", "constant", file="analysis/tou_audit.py",
      text="ROUNDING_PER_BUCKET = 0.5 ")
for _sid, _file in (("3.0", "analysis/analyze_norelief.py"), ("3.1", "analysis/analyze.py")):
    allow(_sid, "130%", "constant", file=_file,
          text="BASELINE_CREDIT = -0.10663  # $/kWh up to 130% baseline")
    allow(_sid, "9.2 kWh", "constant", file=_file, text='BASELINE = {"S":9.0,"W":9.2}\n')
for _fig in ("100 kWh", "40 kWh"):
    allow("3.1", _fig, "constant", file="analysis/test_analyze_plans.py",
          text="i_kwh, e_kwh, r, n = 100.0, 40.0, 0.86814, 0.02099\n")

# 3.2 plan_results: the utility tool's figures are an external capture, held in
# research/sdge-plan-comparison-capture.md; each percent is recomputed from the
# model's plan_results.csv row and the captured figure.
_CAPTURE = "research/sdge-plan-comparison-capture.md"
allow("3.2", "−$0.03871", "constant", file="analysis/analyze_norelief.py",
      text="CEA_RELIEF = -0.03871 ")
allow("3.2", "+$0.001", "other_artifact", ref=J(RV, "notes", "cip_adder_usd_explanation"))
_TOOL_GAP = {}
for _plan, _tool, _model, _pct in (("EV-TOU-5", "4,519.65", "4,575.58", "+1.24%"),
                                   ("EV-TOU-2", "5,464.92", "5,536.82", "+1.32%"),
                                   ("TOU-DR1", "6,373.78", "6,465.87", "+1.44%"),
                                   ("TOU-DR2", "6,621.44", "6,720.42", "+1.49%")):
    allow("3.2", f"${_tool}", "constant", file=_CAPTURE,
          text=f"| {_plan} | ${_tool} | ${_model} | {_pct} |")
    _captured = K(_tool.replace(",", ""))
    _TOOL_GAP[_plan] = ("pct", ("diff", C("data/plan_results.csv", "total", plan=_plan,
                                          provider="SDGE"), _captured), _captured)
    allow("3.2", _pct, "derived", expr=_TOOL_GAP[_plan])
allow("3.2", "1.2%", "derived", expr=_TOOL_GAP["EV-TOU-5"])
allow("3.2", "1.5%", "derived", expr=_TOOL_GAP["TOU-DR2"])

# 3.5 deep_results
_DEEP = "analysis/deep_analyses.py"
_RATE_FILES = ("analysis/rates.py", "data/portable_solar_storage.json")
allow("3.5", "$1.16", "constant", file=_DEEP,
      text="r=rates(U,C)+np.where(d.event & adder_on_events,1.16,0)")
allow("3.5", "$1,787", "lineage",
      reason="value of a field that issue #172 deleted from the artifact; the "
             "passage records why it was deleted")
allow("3.5", "$0.37527", "derived", expr=CALL("hour_weighted_all_in_rate", *_RATE_FILES))
allow("3.5", "$3,353", "derived",
      expr=CALL("phantom_kwh_at_the_all_in_rate", "data/deep_results.json", *_RATE_FILES))
allow("3.5", "1.2%", "other_artifact",
      ref=J("data/quiet_night_floor.json", "pricing", "reconciliation", "gap_pct"))
allow("3.5", "−$102", "private_only",
      reason="change in wasted_vs_perfect per kW of assumed base with the "
             "session set held fixed; needs the interval export, which is not tracked")
for _fig in ("$3,009", "$1,795", "$1,214"):
    allow("3.5", _fig, "lineage",
          reason="session costs at the 0.4 kW base the passage says was "
                 "replaced by the measured base; the artifact holds the new values")
allow("3.5", "$1,222", "other_artifact", ref=J(BR, "scenarios", "a", "saved"))
allow("3.5", "$1,742", "other_artifact",
      ref=J("data/extended_results.json", "electrification_dividend",
            "home_ev_cost_if_all_sop"))
allow("3.5", "20 kWh", "constant", file=_DEEP, text="away=nonev_dl[nonev_dl<max(thresh,20)]")
allow("3.5", "2.5%", "constant", file=_DEEP, fraction=True,
      text="fade=rng.uniform(0.005,0.025,N)")
# "U($12,500, $17,000)": the scan reads the first bound with its comma.
# The two bounds are searched for apart: read as one text, "12500,17000" is one
# number with a thousands separator.
allow("3.5", "$12,500,", "constant", file=_DEEP, text="price=rng.uniform(12500,")
allow("3.5", "$17,000", "constant", file=_DEEP, text=",17000,N)      # installed cost")
allow("3.5", "$2,378", "other_artifact",
      ref=J(BDP, "post_behavior", "mid", "battery_marginal"))
allow("3.5", "$2,464", "other_artifact", ref=J(BDP, "pw3", "value", "save"))
allow("3.5", "$1,347", "lineage",
      reason="a hardcoded saving the passage says went stale and was replaced "
             "by a read of the artifact")
for _fig, _state in (("5.9 yr", "current_behavior"), ("6.1 yr", "post_behavior")):
    allow("3.5", _fig, "other_artifact",
          ref=J(BSC, _state, "shipping_products_on_curve", 0, "payback_years"))

# 3.6 billing_model_nem, 3.7 in-session artifacts, 3.12b rates
allow("3.6", "+$208", "lineage",
      reason="size of the NBC correction when it was made; the passage calls "
             "it a historical correction and the engine has since changed basis")
for _fig in ("$4,093", "$4,559", "$2,969", "$2,951"):
    allow("3.7", _fig, "private_only",
          reason="canonical and legacy costs on the superseded export, which "
                 "the passage places under private/; not tracked")
_CONSERVATION = ("data/service_headroom.json", "gross_reconstruction", "conservation")
_METER_RECORD = (MCV, "production_profile", "reconciliation_enphase_meter_record")
allow("3.7", "0.160 kWh", "other_artifact",
      ref=J(*_CONSERVATION, "against", "enphase_meter", "mae_kwh_per_day"))
allow("3.7", "0.789 kWh", "other_artifact",
      ref=J(*_CONSERVATION, "against", "pvoutput", "mae_kwh_per_day"))
allow("3.7", "2.05%", "derived",
      expr=CALL("threeway_full_year_spread_pct", "data/threeway_production_validation.csv"))
allow("3.7", "16,839.4 kWh", "other_artifact",
      ref=J(GID, "production", "trailing_year_total_pvoutput_kwh"))
allow("3.7", "16,501.9 kWh", "other_artifact", ref=J(*_METER_RECORD, "meter_record_kwh_all_days"))
allow("3.7", "16,459.2 kWh", "other_artifact", ref=J(*_METER_RECORD, "derived_kwh_non_dst_days"))
allow("3.12b", "$4,901.38", "other_artifact", ref=J(BR, "baseline", "model_bill"))

# 3.9 soiling_results, 3.10 carbon_results, 3.12c extra_results
allow("3.9", "$0.3011", "other_artifact", ref=J(LP, "blended_new_tou"))
allow("3.10", "$1,222.26", "other_artifact", ref=J(BR, "scenarios", "a", "saved"))
allow("3.12c", "6.6%", "derived",
      expr=("pct", J(BR, "detection", "ev_kwh_onpeak"), J(BR, "detection", "ev_kwh_total")))

# 3.16 battery_plan_matrix
_PLAN_ROW = C("data/plan_results.csv", "total", plan="EV-TOU-5", provider="CEA")
allow("3.16", "$4,901.38", "other_artifact", ref=J(BR, "baseline", "model_bill"))
allow("3.16", "$4,881.73", "other_artifact", ref=_PLAN_ROW)
allow("3.16", "$19.65", "derived", expr=("diff", J(BR, "baseline", "model_bill"), _PLAN_ROW))
allow("3.16", "$31", "derived",
      expr=("diff", J(BPM, "mid_package_on_plans", "plans", "EV-TOU-5", "package_save"),
            J(BDP, "post_behavior", "mid", "combined_save")))
allow("3.16", "$0.50", "constant", file="analysis/report_tokens.py",
      text="abs(c / 100 - d) > 0.5 + 1e-9:")
allow("3.16", "$2.01", "constant", file="analysis/test_report_consistency.py",
      text="past the $2.01 two of the generator's own $1.00 ")
allow("3.16", "$1.00", "constant", file="analysis/battery_plan_matrix.py",
      text="assert abs(no_b - ref[plan]) < 1.0, \\\n")

# 3.21 cca_bundled_counterfactual: the single-statement comparison that
# bill_decomposition.json publishes, and the range of the CCA-cheaper periods.
_PROVIDER = (BD, "decomposition", "aggregate", "provider_comparison")
_COMMON = (*_PROVIDER, "energy_only_on_the_common_cells")
_WHOLE = (*_PROVIDER, "whole_period_arrangement")
allow("3.21", "$170.59", "other_artifact", ref=J(*_COMMON, "cea_charged_supply_usd"))
allow("3.21", "$180.46", "other_artifact", ref=J(*_COMMON, "sdge_bundled_same_date_usd"))
allow("3.21", "−$9.87", "other_artifact", ref=J(*_COMMON, "difference_usd"))
allow("3.21", "$197.97", "other_artifact", ref=J(*_WHOLE, "cca_side", "total_usd"))
allow("3.21", "+$17.51", "other_artifact", ref=J(*_WHOLE, "difference_usd"))
allow("3.21", "−$1.36", "derived",
      expr=CALL("least_negative_cca_period_delta", CCA_CF))
allow("3.21", "−$27.87", "derived",
      expr=CALL("most_negative_cca_period_delta", CCA_CF))

# 3.22 battery_sizing_curve
_CURVE = (BSC, "current_behavior")
_ELASTICITY = J(*_CURVE, "sensitivity", "energy_elasticity")
allow("3.22", "90%", "lineage",
      reason="year-end state of charge of the single-pass run the passage says "
             "was replaced; the artifact stores the converged boundary only")
allow("3.22", "0.01 kWh", "constant", file="analysis/battery_sizing_curve.py",
      text="STEADY_STATE_TOL_KWH = 0.01\n")
allow("3.22", "$2,464.25", "other_artifact",
      ref=J(UR, "calibration", "pre_nominal_single_pass"))
allow("3.22", "$512.80", "derived", expr=CALL("four_config_cost_slope", BSC))
allow("3.22", "$43.70", "derived",
      expr=("ratio", J(BSC, "cost_model", "slope_usd_per_kwh"),
            J(*_CURVE, "knee", "threshold_years")))
for _fig, _upper, _lower in (("3.5 kWh", 2, 1), ("1.5 kWh", 3, 2)):
    allow("3.22", _fig, "derived",
          expr=("diff", J(BSC, "energy_grid_kwh", _upper), J(BSC, "energy_grid_kwh", _lower)))
allow("3.22", "0.1%", "derived",
      expr=("pct", ("diff", J(*_CURVE, "sensitivity",
                               "energy_elasticity_charge_held_fixed_diagnostic"),
                    _ELASTICITY), _ELASTICITY))
allow("3.22", "$2,933", "other_artifact", ref=J(BDP, "pw3x", "value", "save"))
allow("3.22", "$1.91", "derived",
      expr=("diff", J(BDP, "pw3x", "value", "save"),
            J(*_CURVE, "energy_sweep_at_11.5kw", 6, "save_usd")))
allow("3.22", "$1,000", "floor",
      expr=CALL("smallest_cross_checked_battery_saving", BDP))

# 3.23 perfect_foresight_dispatch
_PFD_PUBLISHED = J(PFD, "published_comparison", "published_save_usd")
allow("3.23", "90%", "derived", expr=("product", J(PFD, "eta"), J(PFD, "eta"), K("100")))
for _fig in ("64.4%", "$3,829.61", "$2,329", "$1,283", "7,922 kWh"):
    allow("3.23", _fig, "lineage",
          reason="result of the signed-net formulation the passage says was "
                 "replaced, against the greedy saving of that time")
for _fig in ("$2,546.24", "$217.24", "9.3%"):
    allow("3.23", _fig, "lineage",
          reason="first gross-flow result, before issue #40 split the charge "
                 "and discharge power; the passage points to the current figures")
for _fig in ("$2,545.39", "$217.39"):
    allow("3.23", _fig, "lineage",
          reason="result after issue #40 and before issue #240 changed the "
                 "published policy; the passage points to the current figures")
for _fig in ("$1,711.13", "$1,711.28", "$0.15", "$617.87", "$617.72"):
    allow("3.23", _fig, "lineage",
          reason="day-ahead result before and after the combined power cap was "
                 "added, at the symmetric power of that time")
allow("3.23", "0.23%", "lineage",
      reason="size of the day-ahead change when issue #40 set the 5 kW charge "
             "rate; the artifact stores the result at that rate only")
allow("3.23", "$2,328", "lineage",
      reason="a published saving of an earlier era the sentence says the "
             "current published_save_usd does not equal")
allow("3.23", "$2,327", "other_artifact", ref=J(BDP, "pw3", "greedy", "save"))
allow("3.23", "$0.000001", "constant", file="analysis/perfect_foresight_dispatch.py",
      text="more than the unrounded $0.000001 numerical tolerance")
allow("3.23", "$5.9", "derived",
      # "$5.9 × 10^-12": the printed mantissa.
      expr=("product", J(PFD, "verification", "agreement_usd"), K("1e12")))
allow("3.23", "$289.60", "other_artifact",
      ref=J(TSS, "current_balance_diagnostics", "annual_fixed_charge_usd"))
allow("3.23", "$0.79343", "constant", file="analysis/rates.py", text="BSC = 0.79343")
allow("3.23", "6.3%", "private_only",
      reason="share of 15-minute intervals with both import and export; needs "
             "the interval export, which is not tracked")
allow("3.23", "2.875 kWh", "derived", expr=("ratio", J(PFD, "power_kw"), K("4")))
allow("3.23", "96.9%", "derived",
      expr=("pct", _PFD_PUBLISHED, J(PFD, "perfect_foresight_save_usd")))
allow("3.23", "4,710 kWh", "other_artifact", ref=J(BDP, "pw3", "value", "kwh_served"))
allow("3.23", "+100 kWh", "constant", file="analysis/test_perfect_foresight_dispatch.py",
      text='soc_boundary=("fixed", 2.5), bucket_offsets=[100.0])')
allow("3.23", "$50", "constant", file="analysis/test_perfect_foresight_dispatch.py",
      text="100*0.5=50 (the whole slice now prices at the energy rate)")

# 3.24 tou_structure_stress
_SINGLE_PASS_MID = J(UR, "calibration", "mid_nominal_single_pass")
allow("3.24", "15 year", "lineage",
      reason="the horizon issue #14 names as its premise; no run in this "
             "section uses a 15-year horizon")
allow("3.24", "$2,377.50", "other_artifact", ref=_SINGLE_PASS_MID)
allow("3.24", "$0.80", "derived",
      expr=("diff", J(TSS, "current_figures_usd", "battery_marginal_save"),
            _SINGLE_PASS_MID))
for _fig in ("6.054 kWh", "6.056 kWh"):
    allow("3.24", _fig, "lineage",
          reason="boundary drift of the single-pass run, measured before the "
                 "steady-state iteration the passage describes replaced it")
allow("3.24", "0.01 kWh", "constant", file="analysis/tou_structure_stress.py",
      text="STEADY_STATE_TOL_KWH = 0.01\n")
for _fig in ("731.8 kWh", "6,508 kWh", "459 kWh"):
    allow("3.24", _fig, "private_only",
          reason="import or export summed over one clock window of the "
                 "measured year; needs the interval export, which is not tracked")

# 3.25 uncertainty_results
_LOSS_B = J(UR, "calibration", "lossB")
_SURPLUS_POINT = (UR, "calibration", "mid_pre_slope_unaveraging_fix", "soil_surplus_point_mid")
_SURPLUS_GAP = ("diff", J(*_SURPLUS_POINT, "old_averaged_slope_prediction"),
                J(*_SURPLUS_POINT, "real"))
_RECONSTRUCTED = J(UR, "calibration", "production_reconstruction", "gross_production_kwh")
_METER_DERIVED = J(MCV, "production_profile", "reconciliation_enphase_meter_record",
                   "derived_kwh_non_dst_days")
allow("3.25", "13,100 kWh", "other_artifact", ref=J(BR, "detection", "ev_kwh_expected"))
for _fig, _slope in (("0.55%", "soil_slope_loss_pre"), ("1.04%", "soil_slope_surplus_mid"),
                     ("0.73%", "soil_slope_loss_mid")):
    allow("3.25", _fig, "derived",
          expr=("product", J(UR, "calibration", _slope), _LOSS_B, K("100")))
allow("3.25", "29,866 kWh", "private_only",
      reason="annual sum of the raw SAM 8760 hourly column; the SAM export is "
             "not tracked")
allow("3.25", "16,459.2 kWh", "other_artifact", ref=_METER_DERIVED)
allow("3.25", "0.4%", "derived",
      expr=("pct", ("diff", _RECONSTRUCTED, _METER_DERIVED), _METER_DERIVED))
allow("3.25", "70.5 kWh", "other_artifact",
      ref=J(BDP, "post_behavior_channels", "kwh_met_by_recorded_export"))
for _fig in ("5.8 yr", "5.1 yr", "$7,474", "$7,510", "$4,318", "$4,359"):
    allow("3.25", _fig, "lineage",
          reason="Monte Carlo output at the resolution of issue #60; the passage "
                 "calls these historical effect sizes")
for _fig in ("0.0761 yr", "$7,496", "$4,357", "0.0789 yr"):
    allow("3.25", _fig, "lineage",
          reason="tornado swing and NPV at the resolution of issues #89 and "
                 "#107; the passage calls them recorded historical figures")
allow("3.25", "+0.28%", "constant", file="analysis/uncertainty_propagation.py",
      text="2M-draw simulation, a +0.28% mean bias across the Monte Carlo's own")
allow("3.25", "$2.18", "derived", expr=_SURPLUS_GAP)
allow("3.25", "0.09%", "derived", expr=("pct", _SURPLUS_GAP, J(*_SURPLUS_POINT, "real")))
for _fig, _end in (("$12.5", "low"), ("$17", "high")):
    # "$12.5-17k": the bounds are printed in thousands of dollars.
    allow("3.25", _fig, "derived",
          expr=("ratio", J(UR, "inputs", "install_cost", _end), K("1000")))
allow("3.25", "7.45%", "other_artifact",
      ref=J("data/tou_spread.json", "delivery_cell_escalation", "winter_off_peak",
            "escalation_pct_yr"))

# 3.26 gross_import_decomposition
_TRUTH = (GID, "bill_ground_truth")
allow("3.26", "2.05%", "derived",
      expr=CALL("threeway_full_year_spread_pct", "data/threeway_production_validation.csv"))
allow("3.26", "145 kWh", "derived",
      expr=("diff", J(*_TRUTH, "observed_delta_net_kwh"),
            J(*_TRUTH, "observed_delta_gross_kwh")))
for _fig in ("0.86%", "23.8%"):
    allow("3.26", _fig, "lineage",
          reason="decomposition error of the design the passage says was "
                 "replaced; the artifact stores the redesigned result")
allow("3.26", "2.4%", "derived",
      expr=("product", ("diff", J(GID, "decomposition", "production_scale_2024_over_2026"),
                        K("1")), K("100")))


# 3.28 quiet_night_floor. The section restates the sensitivity ladder and
# derives a delivery correction from four per-rung fields. Each derived figure
# is recomputed from those fields. Rung k is steps[k - 1]: steps[0] is the first
# 100 W, steps[9] the tenth (1,000 W), steps[11] the twelfth (1,200 W).
QNF = "data/quiet_night_floor.json"


def _rung(index, field):
    return J(QNF, "sensitivity_per_100w", "steps", index, field)


def _per_delivered(index):
    """A rung's marginal dollars over its marginal delivery ratio."""
    return ("ratio", _rung(index, "marginal_usd_per_100w"),
            _rung(index, "marginal_delivery_ratio"))


_QNF_RANGE = (QNF, "sensitivity_per_100w", "marginal_range")
_REACHABLE_SPREAD = ("diff", J(*_QNF_RANGE, "reachable", "max_usd"),
                     J(*_QNF_RANGE, "reachable", "min_usd"))
_TENTH_DELIVERED = ("diff", _rung(9, "delivered_kwh"), _rung(8, "delivered_kwh"))
_TENTH_DROPPED = ("diff", _rung(9, "dropped_kwh"), _rung(8, "dropped_kwh"))
_TENTH_CORRECTION = ("diff", _per_delivered(9), _rung(9, "marginal_usd_per_100w"))
# The section values the tenth slice's dropped kWh at $0.4207/kWh, a figure the
# sentence states and only the private interval series gives (its own entry
# below). The three figures built on it are recomputed from that stated rate.
_DROPPED_AT_TOU = ("product", _TENTH_DROPPED, K("0.4207"))

allow("3.28", "$0.375", "derived", expr=CALL("hour_weighted_all_in_rate", *_RATE_FILES))
allow("3.28", "76%", "derived",
      expr=("pct", J(QNF, "pricing", "method_a_price_map", "avoided_import_usd"),
            J(QNF, "pricing", "method_a_price_map", "total_usd")))
allow("3.28", "2.18%", "derived",
      expr=("pct", _rung(9, "dropped_kwh"), _rung(9, "requested_kwh")))
allow("3.28", "7.41%", "derived",
      expr=("product", ("diff", K("1"), _rung(9, "marginal_delivery_ratio")), K("100")))
allow("3.28", "$23.13", "derived", expr=_TENTH_CORRECTION)
allow("3.28", "$33.60", "derived", expr=_REACHABLE_SPREAD)
allow("3.28", "811.10 kWh", "derived", expr=_TENTH_DELIVERED)
allow("3.28", "$0.3564", "derived",
      expr=("ratio", _rung(9, "marginal_usd_per_100w"), _TENTH_DELIVERED))
allow("3.28", "64.90 kWh", "derived", expr=_TENTH_DROPPED)
allow("3.28", "$27.30", "derived", expr=_DROPPED_AT_TOU)
allow("3.28", "$316.36", "derived",
      expr=("sum", _rung(9, "marginal_usd_per_100w"), _DROPPED_AT_TOU))
allow("3.28", "81%", "derived", expr=("pct", _DROPPED_AT_TOU, _REACHABLE_SPREAD))
allow("3.28", "$322.69", "derived", expr=_per_delivered(0))
allow("3.28", "$309.55", "derived", expr=_per_delivered(11))
allow("3.28", "$10.50", "derived", expr=("diff", _per_delivered(0), _per_delivered(9)))
allow("3.28", "$13.14", "derived", expr=("diff", _per_delivered(0), _per_delivered(11)))
allow("3.28", "$73.69", "derived",
      expr=("diff", J(*_QNF_RANGE, "full_ladder", "max_usd"),
            J(*_QNF_RANGE, "full_ladder", "min_usd")))
# Figures that need the 15-minute meter series, which the artifact does not
# publish per interval or per channel. Each is one named computation. The
# section names them, in one passage, as computed from the interval series and
# not stored in the artifact; the case below holds that passage to this list.
for _fig, _what in (
        ("43.1%", "share of the year's 15-minute intervals whose metered import is below "
                  "the per-interval kWh that the 1,030 W floor asks to remove"),
        ("52.7%", "share of the year's 15-minute intervals whose metered import is below "
                  "the per-interval kWh that the 1,200 W rung asks to remove"),
        ("$0.4207", "import price of the tenth slice's dropped kWh, weighted by the dropped "
                    "kWh of each interval's own season and period"),
        ("$0.3947", "first rung's marginal reduce_from_import dollars at the flat price map "
                    "over its marginal reduce_from_import kWh"),
        ("$0.3883", "tenth rung's marginal reduce_from_import dollars at the flat price map "
                    "over its marginal reduce_from_import kWh"),
        ("$0.2740", "first rung's marginal leftover dollars at the flat price map over its "
                    "marginal leftover kWh"),
        ("$0.2892", "tenth rung's marginal leftover dollars at the flat price map over its "
                    "marginal leftover kWh"),
        ("27.17%", "leftover share of the first rung's marginal delivered kWh"),
        ("33.44%", "leftover share of the tenth rung's marginal delivered kWh"),
        ("38.73%", "leftover share of the twelfth rung's marginal delivered kWh"),
        ("$317.00", "first rung's marginal dollars at the flat price map per 876 delivered kWh"),
        ("$311.12", "tenth rung's marginal dollars at the flat price map per 876 delivered kWh"),
        ("$5.88", "the first rung's flat-map rate per delivered 100 W less the tenth rung's"),
        ("$316.56", "tenth rung's flat-map channel rates at the first rung's leftover share, "
                    "per 876 delivered kWh"),
        ("$0.45", "the first rung's flat-map rate per delivered 100 W less the tenth rung's "
                  "rate at the first rung's leftover share")):
    allow("3.28", _fig, "private_only",
          reason=f"{_what}; _split_floor's per-interval channels over the private "
                 "15-minute meter series, which data/quiet_night_floor.json does not carry")
# Four more figures of that kind match a number of the artifact by coincidence
# and so pass the scan with no entry: "28.0%" (the interval share under the
# first rung), "69%" and "74%" (the export channel's rate over the import
# channel's, at the first and tenth rung) and "92%" (the composition share of
# the flat-map residual at the first rung's fixed channel shares). An entry for
# a figure the pool matches is refused as stale. The delivery "69%" and the
# cost-share "74%" are pinned below.
_QNF_PRIVATE_BY_COINCIDENCE = ("28.0%", "69%", "74%", "92%")
# Three figures are recomputed above from the stated $0.4207, which is itself
# private_only, so the public artifact alone does not give them either.
_QNF_BUILT_ON_PRIVATE = ("$27.30", "$316.36", "81%")
_QNF_PRIVATE_PASSAGE = ("Some figures in the rest of this section are computed from the "
                        "private 15-minute interval")
_QNF_PRIVATE_PASSAGE_END = "comes from the artifact's per-rung fields."


# ----------------------------------------------------------------------------
# Pins. Each binds the figure captured by one sentence fragment to one artifact
# key (or to an expression over keys). Spaces in a fragment match any run of
# whitespace, so a re-wrapped paragraph keeps its pin.
# ----------------------------------------------------------------------------
PINS = []


def pin(pid, section, fragment, expr=None, text=None):
    PINS.append({"id": pid, "section": section, "fragment": fragment,
                 "expr": expr, "text": text})


_WEEKEND = ("data/extended_results.json", "weekend_sop")
_GROSS = (LP, "crossover", "gross")
_RECOVERY = (LP, "gross_recovery")
_WH = (AEE, "water_heater_conversion")

pin("weekend-half-shift", "3.14", r"half-shift (\$[\d,.]+)/yr, full shift",
    expr=J(*_WEEKEND, "value_if_half_shifts_yr"))
pin("weekend-full-shift", "3.14", r"half-shift \$[\d,.]+/yr, full shift (\$[\d,.]+)/yr",
    expr=J(*_WEEKEND, "value_if_all_shifts_yr"))
# The configured case, which both passages name as one case among the stored ones.
pin("lifetime-cumulative-3.11", "3.11-lifetime", r"stands at (\$[\d,]+) on 2026-07-23",
    expr=J(*_GROSS, "cumulative_usd"))
pin("lifetime-margin-3.11", "3.11-lifetime",
    r"stands at \$[\d,]+ on 2026-07-23, a margin of (\$[\d,]+)\.",
    expr=J(*_GROSS, "margin_usd"))
pin("lifetime-gross-date-3.11", "3.11-lifetime",
    r"one of the six: it crosses on (\d{4}-\d\d-\d\d) and stands",
    text=J(*_GROSS, "date"))
pin("lifetime-cumulative-3.12", "3.12", r"cumulative value is (\$[\d,]+) against the",
    expr=J(*_GROSS, "cumulative_usd"))
pin("lifetime-margin-3.12", "3.12", r"holds a margin of (\$[\d,]+) on 2026-07-23",
    expr=J(*_GROSS, "margin_usd"))
pin("lifetime-gross-date-3.12", "3.12",
    r"that case crosses on (\d{4}-\d\d-\d\d) and holds", text=J(*_GROSS, "date"))
# The result: the range of margins and of crossing dates over every stored case.
for _sid, _margins, _dates in (
        ("3.11-lifetime",
         r"the margin on 2026-07-23 ranges from {low} to {high} and the",
         r"crossing date ranges from {low} to {high} \(`gross_recovery`"),
        ("3.12",
         r"the margin on 2026-07-23 runs from {low} to {high} \(`margin_usd_min`",
         r"date runs from {low} to {high} \(`crossing_date_earliest`")):
    _usd, _any_usd = r"(\$[\d,]+)", r"\$[\d,]+"
    _day, _any_day = r"(\d{4}-\d\d-\d\d)", r"\d{4}-\d\d-\d\d"
    pin(f"lifetime-margin-min-{_sid}", _sid, _margins.format(low=_usd, high=_any_usd),
        expr=J(*_RECOVERY, "margin_usd_min"))
    pin(f"lifetime-margin-max-{_sid}", _sid, _margins.format(low=_any_usd, high=_usd),
        expr=J(*_RECOVERY, "margin_usd_max"))
    pin(f"lifetime-crossing-earliest-{_sid}", _sid, _dates.format(low=_day, high=_any_day),
        text=J(*_RECOVERY, "crossing_date_earliest"))
    pin(f"lifetime-crossing-latest-{_sid}", _sid, _dates.format(low=_any_day, high=_day),
        text=J(*_RECOVERY, "crossing_date_latest"))
# The change dates the evidence cannot separate, per scenario.
_DAY, _ANY_DAY = r"(\d{4}-\d\d-\d\d)", r"\d{4}-\d\d-\d\d"
_UNSEPARATED = (LP, "tou_change", "unseparated_dates")
for _pid, _sid, _shape, _scenario in (
        ("3.11-main", "3.11-lifetime",
         r"cannot separate from {low} to {high} in the main scenario", "main"),
        ("3.12-main", "3.12", r"`main`\s+{low} to {high}, and `without_march_april_midday`",
         "main"),
        ("3.12-without", "3.12",
         r"`without_march_april_midday` {low} to {high}, one\s+day either side",
         "without_march_april_midday")):
    pin(f"lifetime-unseparated-earliest-{_pid}", _sid,
        _shape.format(low=_DAY, high=_ANY_DAY), text=J(*_UNSEPARATED, _scenario, "earliest"))
    pin(f"lifetime-unseparated-latest-{_pid}", _sid,
        _shape.format(low=_ANY_DAY, high=_DAY), text=J(*_UNSEPARATED, _scenario, "latest"))
_NET_BOUNDS = (LP, "crossover", "net_itc", "date_bounds")
pin("lifetime-net-dated-from-3.12", "3.12",
    rf"is [\d,]+ kWh, from {_DAY} to {_ANY_DAY}; the other", text=J(*_NET_BOUNDS, "dated_from"))
pin("lifetime-net-dated-through-3.12", "3.12",
    rf"is [\d,]+ kWh, from {_ANY_DAY} to {_DAY}; the other",
    text=J(*_NET_BOUNDS, "dated_through"))
pin("lifetime-net-not-before-3.12", "3.12",
    r"it falls no earlier\s+than (\d{4}-\d\d-\d\d) \(`not_before`\)",
    text=J(LP, "crossover", "net_itc", "date_bounds", "not_before"))
pin("lifetime-thin-margin-3.12", "3.12", r"blended value \((\$[\d,]+),\s+`thin_margin_usd`\)",
    expr=J(*_RECOVERY, "thin_margin_usd"))
pin("water-heater-net-saving", "3.29",
    r"100%-floor basis: electric cost increase \*\*\$[\d,.]+/yr\*\*, net savings "
    r"\*\*(\$[\d,.]+)/yr\*\*",
    expr=J(*_WH, "payback", "central_3.88", "annual_net_savings_usd"))
pin("water-heater-payback", "3.29",
    r"central-install \(\$4,200\) payback \*\*([\d.]+ yr)\*\*",
    expr=J(*_WH, "payback", "central_3.88", "central_install", "payback_years"))
pin("high-dryer-payback", "3.29",
    r"At the 19\.5%-share basis: net savings \$[\d,.]+/yr, central payback ([\d.]+ yr)",
    expr=J(*_WH, "water_heater_share_sensitivity", "scenarios",
           "if_dryer_present_at_benchmark_high", "payback", "central_install",
           "payback_years"))
pin("vintage-gap-share-tou-window", "3.27",
    r"`generation_tou_window_effect` \(-\$[\d,.]+, about ([\d.]+%) of the gap\)",
    expr=("pct", J(RV, "generation_tou_window_effect"), _VINTAGE_GAP_SIGNED))
pin("vintage-gap-share-total-vintage", "3.27",
    r"`total_vintage_effect` is \*\*-\$[\d,.]+, about ([\d.]+%) of the",
    expr=("pct", J(RV, "total_vintage_effect"), _VINTAGE_GAP_SIGNED))
pin("vintage-gap-share-residual", "3.27",
    r"`residual_total` is \*\*-\$[\d,.]+, about ([\d.]+%) of the gap",
    expr=("pct", J(RV, "residual_total"), _VINTAGE_GAP_SIGNED))
pin("battery-marginal-above-nem2", "3.18",
    r"\*\*\+(\$[\d,.]+)\*\* above the NEM 2\.0 figure",
    expr=J(NEM3, "battery_marginal_reconciliation_vs_nbt_2039",
           "disagreement_vs_reference", "NBT00", "vs_nem2_usd"))
pin("added-kw-bill-delta", "3.31",
    r"`per_added_kw\.bill_delta_usd_yr` is the difference: (\$[\d,.]+)/yr",
    expr=J(MCV, "per_added_kw", "bill_delta_usd_yr"))
pin("added-kw-nbc", "3.31", r"buckets to surplus, and (\$[\d,.]+) is NBC",
    expr=J(MCV, "per_added_kw", "settlement_decomposition",
           "nbc_saved_on_offset_imports_usd"))
# 2.7: the example row is January 2026. December's row holds another baseline
# rate, which the scan alone accepts in January's place, so each figure of the
# example is bound to the January row.
_GAS_SUMMARY = "data/gas_bill_summary.csv"
for _pid, _fragment_324, _column in (
        ("therms", r"e\.g\. Jan 2026: (\d+ therms),", "therms"),
        ("total", r"Jan 2026: \d+ therms, (\$[\d,.]+), baseline", "total_gas_service"),
        ("baseline", r"\$[\d,.]+, baseline (\$[\d.]+)/therm,", "baseline_rate"),
        ("nonbaseline", r"non-baseline (\$[\d.]+)/therm\)", "nonbaseline_rate")):
    pin(f"gas-summary-january-{_pid}", "2.7", _fragment_324,
        expr=C(_GAS_SUMMARY, _column, file_month="jan 2026"))
# 3.23: the artifact stores the charged and the discharged energy side by side,
# and the sentence states the discharged one.
pin("optimum-discharged-kwh", "3.23", r"cycles/day, ([\d,.]+ kWh) discharged\) is close",
    expr=J(PFD, "lp_info", "discharge_kwh_total"))


# 3.28: figures that the scan also matches by coincidence (a night count of 69
# or 74, the sixth rung's $312.19 marginal), bound to what the sentence states.
_QNF_B = (QNF, "pricing", "method_b_rebill")
_QNF_A = (QNF, "pricing", "method_a_price_map")
pin("floor-avoided-import-share", "3.28", r"method \(b\) puts ~(\d+%) of the floor's cost",
    expr=("pct", J(*_QNF_B, "avoided_import_usd"), J(*_QNF_B, "total_usd")))
pin("floor-displaced-export-share", "3.28", r"and ~(\d+%) in displaced solar export credit",
    expr=("pct", J(*_QNF_B, "displaced_export_usd"), J(*_QNF_B, "total_usd")))
pin("floor-displaced-export-share-method-a", "3.28", r"\(method \(a\): ~\d+% and ~(\d+%)\)",
    expr=("pct", J(*_QNF_A, "displaced_export_usd"), J(*_QNF_A, "total_usd")))
_DELIVERY_SHARE = ("pct", _TENTH_CORRECTION, _REACHABLE_SPREAD)
for _pid, _fragment_324 in (
        ("first", r"`reachable` spread, (\d+%) of it,"),
        ("bound", r"That (\d+%) is a lower bound on the delivery correction"),
        ("errs", r"The (\d+%) figure errs downward"),
        ("keep", r"conservative figure can keep (\d+%),")):
    pin(f"floor-delivery-share-{_pid}", "3.28", _fragment_324, expr=_DELIVERY_SHARE)
for _pid, _fragment_324 in (
        ("published", r"prices at (\$[\d.]+) per delivered 100 W instead of the published"),
        ("tou", r"per delivered 100 W instead of (\$[\d.]+), making"),
        ("range", r"down to (\$[\d.]+) across the reachable range"),
        ("bound", r"down to (\$[\d.]+) reachable, \$[\d.]+ at 1,200 W\)")):
    pin(f"floor-tenth-rung-per-delivered-{_pid}", "3.28", _fragment_324,
        expr=_per_delivered(9))
pin("floor-battery-marginal-cut", "3.28", r"marginal saving by roughly (\d+%):",
    expr=("product", J(QNF, "battery_interaction", "delta_pct"), K("-1")))


def _fragment(pattern):
    return re.compile(pattern.replace(" ", r"\s+"))


# ----------------------------------------------------------------------------
# The check. Returns [(problem id, message)] and the tally.
# ----------------------------------------------------------------------------
def _literals(expr):
    if expr[0] == "k":
        return [expr]
    if expr[0] in LEAVES or expr[0] == "call":
        return []
    return [k for part in expr[1:] for k in _literals(part)]


def _figure_parts(figure_text):
    found = figures(figure_text)
    assert len(found) == 1, f"{figure_text!r} is not one figure"
    return found[0]


def _check_entry(tree, section, figure, entry):
    """None when the entry's evidence still holds, else what is wrong."""
    parts = _figure_parts(figure)
    value, decimals, pct, sign = parts.value, parts.decimals, parts.scaled, parts.sign
    kind = entry["kind"]
    if kind == "derived":
        got = tree.evaluate(entry["expr"])
        if not rounds_to(got, value, decimals, sign=sign):
            return f"recomputes to {got:.6f}, which does not round to {figure}"
    elif kind == "floor":
        got = tree.evaluate(entry["expr"])
        if got < value:
            return f"recomputes to {got:.6f}, which is below the stated floor {figure}"
    elif kind == "other_artifact":
        ref = entry["ref"]
        leaf = tree.leaf(ref)
        numbers = set()
        _numbers(leaf if isinstance(leaf, str) else [leaf], numbers)
        if not any(rounds_to(n, value, decimals, pct, sign) for n in numbers):
            return f"{ref[1]} {ref[2:]} holds {leaf!r}, which does not round to {figure}"
    elif kind == "constant":
        if entry["text"] not in tree.text(entry["file"]):
            return f"{entry['file']} no longer contains {entry['text']!r}"
        literals = set()
        _numbers(entry["text"], literals)
        # `fraction=True`: the file holds a percent figure as a fraction (0.025).
        scale = 100 if entry.get("fraction") else 1
        if not any(rounds_to(n * scale, value, decimals, sign=sign) for n in literals):
            return f"the searched text {entry['text']!r} does not state {figure}"
    return None


def check(tree=None, sections=None):
    tree = tree or Tree()
    text = tree.document()
    problems, tally = [], {"figures": 0, "matched": 0, "allowed": 0, "pins": 0}
    wanted = [s for s in SECTIONS if sections is None or s["id"] in sections]
    bodies = {}
    for sec in wanted:
        try:
            bodies[sec["id"]] = section_body(text, sec)
        except MissingSection as error:
            problems.append((f"section:{sec['id']}", str(error)))
    for sec in wanted:
        if sec["id"] not in bodies:
            continue
        first, body = bodies[sec["id"]]
        used = set()
        for fig in figures(body):
            figure, offset = fig.text, fig.offset
            tally["figures"] += 1
            if tree.in_pool(sec["artifacts"], fig.value, fig.decimals, fig.scaled,
                            fig.sign):
                tally["matched"] += 1
            elif (sec["id"], figure) in ALLOW:
                tally["allowed"] += 1
                used.add(figure)
            else:
                line = first + body.count("\n", 0, offset)
                context = " ".join(body[max(0, offset - 50):offset + len(figure) + 30].split())
                problems.append((
                    f"unmatched:{sec['id']}:{figure}",
                    f"{DOC}:{line} section {sec['id']}: {figure} is in none of "
                    f"{list(sec['artifacts'])} and has no ALLOW entry "
                    f"(...{context}...)"))
        for (section, figure), entry in ALLOW.items():
            if section != sec["id"]:
                continue
            if figure not in used:
                present = any(f[0] == figure for f in figures(body))
                problems.append((
                    f"stale-allow:{section}:{figure}",
                    f"ALLOW entry ({section}, {figure}) is stale: the figure "
                    + ("now matches the section's artifacts" if present else
                       "no longer occurs in the section")))
                continue
            try:
                wrong = _check_entry(tree, section, figure, entry)
            except (AssertionError, KeyError, IndexError, TypeError,
                    ArithmeticError, OSError) as error:
                wrong = f"cannot be evaluated: {type(error).__name__}: {error}"
            if wrong:
                problems.append((f"{entry['kind']}:{section}:{figure}",
                                 f"ALLOW entry ({section}, {figure}) {wrong}"))
        for p in PINS:
            if p["section"] != sec["id"]:
                continue
            tally["pins"] += 1
            hits = _fragment(p["fragment"]).findall(body)
            if len(hits) != 1:
                problems.append((
                    f"pin:{p['id']}",
                    f"pin {p['id']}: fragment {p['fragment']!r} found {len(hits)} "
                    f"times in section {sec['id']}, expected exactly once"))
                continue
            try:
                if p["text"] is not None:
                    expected = (CALLS[p["text"][1]](tree) if p["text"][0] == "call"
                                else tree.leaf(p["text"]))
                    ok = hits[0] == expected
                else:
                    parts = _figure_parts(hits[0])
                    expected = tree.evaluate(p["expr"])
                    ok = rounds_to(expected, parts.value, parts.decimals,
                                   sign=parts.sign or "+")
            except (AssertionError, KeyError, IndexError, TypeError,
                    ArithmeticError, OSError) as error:
                problems.append((f"pin:{p['id']}",
                                 f"pin {p['id']} cannot be evaluated: "
                                 f"{type(error).__name__}: {error}"))
                continue
            if not ok:
                problems.append((
                    f"pin:{p['id']}",
                    f"pin {p['id']}: {DOC} section {sec['id']} states "
                    f"{hits[0]} where its artifact key gives {expected}"))
    return problems, tally


def _ids(problems):
    return {pid for pid, _ in problems}


def _report(problems):
    return "\n      ".join(f"[{pid}] {message}" for pid, message in problems)


# ----------------------------------------------------------------------------
# Cases
# ----------------------------------------------------------------------------
def case_every_mapped_section_exists_and_coverage_is_stated():
    text = Tree().document()
    for sec in SECTIONS:
        section_body(text, sec)
        for rel in sec["artifacts"]:
            assert (ROOT / rel).is_file(), f"section {sec['id']}: {rel} is missing"
    ids = [s["id"] for s in SECTIONS]
    assert len(ids) == len(set(ids)), "duplicate section id"
    for sid in _NO_FIGURES:
        sec = next(s for s in SECTIONS if s["id"] == sid)
        found = figures(section_body(text, sec)[1])
        assert not found and not sec["artifacts"], (
            f"section {sid} is listed as stating no figure and states "
            f"{[f.text for f in found]}; give it its artifact in SECTIONS")
    whole, part, rest = coverage(text)
    return (f"{len(SECTIONS)} mapped ranges found once each: {whole} '### ' sections "
            f"mapped whole, {part} mapped in part, {len(rest)} '### ' sections not "
            f"mapped (their figures are not checked here)")


def case_every_figure_in_a_mapped_section_is_accounted_for():
    problems, tally = check()
    assert not problems, f"{len(problems)} problem(s):\n      {_report(problems)}"
    kinds = {k: sum(1 for e in ALLOW.values() if e["kind"] == k) for k in KINDS}
    return (f"{tally['figures']} figures scanned: {tally['matched']} match their "
            f"section's artifacts, {tally['allowed']} are covered by {len(ALLOW)} "
            f"ALLOW entries ({', '.join(f'{v} {k}' for k, v in kinds.items())}); "
            f"{tally['pins']} pins hold")


def case_every_allow_entry_and_pin_is_well_formed():
    sections = {s["id"] for s in SECTIONS}
    for (section, figure), entry in ALLOW.items():
        where = f"ALLOW ({section}, {figure})"
        assert section in sections, f"{where}: section is not mapped"
        _figure_parts(figure)
        kind = entry["kind"]
        assert kind in KINDS, f"{where}: unknown kind {kind!r}"
        if kind in ("derived", "floor"):
            expr = entry["expr"]
            assert expr[0] in OPS + ("call",), f"{where}: {expr[0]!r} is not an operator"
            if expr[0] == "call":
                assert expr[1] in CALLS and expr[2], f"{where}: call needs a function and its files"
                for rel in expr[2]:
                    assert (ROOT / rel).is_file(), f"{where}: {rel} is missing"
            else:
                n_leaves = len(leaves(expr))
                assert n_leaves >= 2 or (n_leaves == 1 and _literals(expr)), (
                    f"{where}: a derived figure needs two or more leaves, or one "
                    f"leaf and a literal")
        elif kind == "other_artifact":
            assert entry["ref"][0] in LEAVES, f"{where}: ref is not a leaf"
        elif kind == "constant":
            assert entry["file"] and len(entry["text"]) >= 8, f"{where}: needs a file and a specific text"
            assert not entry.get("fraction") or _figure_parts(figure).kind == "pct", (
                f"{where}: only a percent figure can be held as a fraction")
        else:
            assert len(entry.get("reason", "")) >= 20, f"{where}: needs a reason"
    for p in PINS:
        assert p["section"] in sections, f"pin {p['id']}: section is not mapped"
        assert _fragment(p["fragment"]).groups == 1, f"pin {p['id']}: one capture group"
        assert (p["expr"] is None) != (p["text"] is None), f"pin {p['id']}: expr or text"
    ids = [p["id"] for p in PINS]
    assert len(ids) == len(set(ids)), "duplicate pin id"
    private = sorted(f"{s} {f}" for (s, f), e in ALLOW.items() if e["kind"] == "private_only")
    return (f"{len(ALLOW)} ALLOW entries and {len(PINS)} pins are well formed; "
            f"{len(private)} private_only figures are not checked by this suite: "
            f"{', '.join(private)}")


def _mutated(old, new, count=1):
    text = Tree().document()
    assert text.count(old) == count, f"{old!r} occurs {text.count(old)} times, expected {count}"
    return Tree(doc=text.replace(old, new))


def case_the_stale_weekend_shift_figure_is_reported():
    problems, _ = check(_mutated("half-shift $415/yr", "half-shift $387/yr"), {"3.14"})
    assert "pin:weekend-half-shift" in _ids(problems), _report(problems)
    problems, _ = check(_mutated("full shift $829/yr", "full shift $772/yr"), {"3.14"})
    assert "pin:weekend-full-shift" in _ids(problems), _report(problems)
    return "$415 -> $387 and $829 -> $772 in the weekend-shift sentence each fail their pin"


def case_the_stale_gap_share_is_reported():
    problems, _ = check(_mutated("about 16.9% of the gap", "about 16.8% of the gap"), {"3.27"})
    ids = _ids(problems)
    assert "pin:vintage-gap-share-tou-window" in ids, _report(problems)
    assert "unmatched:3.27:16.8%" in ids and "stale-allow:3.27:16.9%" in ids, _report(problems)
    return "16.9% -> 16.8% fails its pin, is reported unmatched, and leaves a stale ALLOW entry"


def case_both_bounds_of_a_range_and_the_sign_are_extracted():
    expected = {
        "on 4.2 to 8.3 years here": [("4.2 years", None), ("8.3 years", None)],
        "from 27.7–78.8% of": [("27.7%", None), ("78.8%", None)],
        "misallocates 250-360 kWh per": [("250 kWh", None), ("360 kWh", None)],
        "between 3.2 and 9 therms a": [("3.2 therms", None), ("9 therms", None)],
        "uses 13.5/27 kWh.": [("13.5 kWh", None), ("27 kWh", None)],
        "b: 753.5 / 216.1 / 1,146.4 kWh by": [("753.5 kWh", None), ("216.1 kWh", None),
                                             ("1,146.4 kWh", None)],
        "about $25–250/yr in": [("$25", None), ("$250", None)],
        "$2.00 to $4.00/W": [("$2.00", None), ("$4.00", None)],
        "$5 to 10 kWh": [("$5", None), ("10 kWh", None)],
        "rates of 51–87¢ outside": [("51¢", None), ("87¢", None)],
        "costs 11.7¢/kWh": [("11.7¢", None)],
        "(+$31.27, +22.6%)": [("+$31.27", "+"), ("+22.6%", "+")],
        "is **-$72.89** or −$16.75 or $-53.96": [("-$72.89", "-"), ("−$16.75", "-"),
                                                ("$-53.96", "-")],
        "starts at -0.75 kWh and −2.58 kWh": [("-0.75 kWh", "-"), ("−2.58 kWh", "-")],
        "on 2026-07-23 years and issue #119-127 kWh": [],
        "sits inside the ~45-60\nkWh expected": [("45 kWh", None), ("60 kWh", None)],
    }
    for text, want in expected.items():
        got = [(f.text, f.sign) for f in figures(text)]
        assert got == want, f"{text!r}: extracted {got}, expected {want}"
    return (f"{len(expected)} printed forms give the expected figures: both bounds of "
            f"'A to B', 'A–B', 'A-B', 'between A and B', 'A/B' and '$A–B', the cents "
            f"unit, and a printed sign")


def case_a_stale_range_bound_and_a_stale_cents_figure_are_reported():
    old = "4.2 to 8.3 years on this value"
    for new, stale in (("4.1 to 8.3 years on this value", "4.1 years"),
                       ("4.2 to 8.4 years on this value", "8.4 years")):
        problems, _ = check(_mutated(old, new), {"3.31"})
        assert f"unmatched:3.31:{stale}" in _ids(problems), _report(problems)
    problems, _ = check(_mutated("29.39¢ per added", "29.93¢ per added"), {"3.31"})
    assert "unmatched:3.31:29.93¢" in _ids(problems), _report(problems)
    problems, _ = check(_mutated("rates of\n51–87¢ outside", "rates of\n15–87¢ outside"),
                        {"3.13"})
    assert {"unmatched:3.13:15¢", "stale-allow:3.13:51¢"} <= _ids(problems), _report(problems)
    return ("4.2 -> 4.1 on the left and 8.3 -> 8.4 on the right of the payback range, "
            "29.39¢ -> 29.93¢, and 51¢ -> 15¢ on the left of a cents range are each reported")


def case_a_flipped_sign_is_reported():
    for old, new, section, stale in (
            ("(**-$290.53**)", "(**+$290.53**)", "3.27", "+$290.53"),
            ("(**+$17.41**,", "(**-$17.41**,", "3.27", "-$17.41"),
            ("+$17.25 from the 8¢ figure", "−$17.25 from the 8¢ figure", "3.18", "−$17.25"),
            ("(+54.53 kWh,", "(-54.53 kWh,", "3.19", "-54.53 kWh")):
        problems, _ = check(_mutated(old, new), {section})
        assert f"unmatched:{section}:{stale}" in _ids(problems), _report(problems)
    problems, _ = check(_mutated("starts\nat -0.75 kWh interval net", "starts\nat +0.75 kWh interval net"),
                        {"3.29"})
    assert {"unmatched:3.29:+0.75 kWh", "stale-allow:3.29:-0.75 kWh"} <= _ids(problems), (
        _report(problems))
    n = 0
    for p in PINS:
        if p["expr"] is None:
            continue
        refs = leaves(p["expr"])
        if not refs:
            # A pin on a recomputation alone has no leaf to negate. Its figure is an
            # absolute size, so the equivalent change is to its input rows, below.
            assert p["id"] == "irreducible-worst-residual", (
                f"pin {p['id']} reads no leaf and has no input mutation in this case")
            continue
        ref = refs[0]
        tree = Tree(values={ref: -Tree().number(ref)})
        problems, _ = check(tree, {p["section"]})
        assert f"pin:{p['id']}" in _ids(problems), (
            f"pin {p['id']}: negating {ref} was not reported")
        n += 1
    # The recomputed pin: one period row's cross-check residual moved from its stored
    # value to -$0.03 makes the largest absolute residual $0.03, not the $0.01 stated.
    import json as _json
    doc = _json.loads(Tree().text(_IB))
    doc["periods"][5]["netted_energy_cross_check_diff_usd"] = -0.03
    problems, _ = check(Tree(files={_IB: _json.dumps(doc)}), {"12-cross-check"})
    assert "pin:irreducible-worst-residual" in _ids(problems), _report(problems)
    n += 1
    for figure, wrong in (("-$1,619.16", True), ("+$1,619.16", False), ("$1,619.16", False)):
        got = _check_entry(Tree(), "3.27", figure, {"kind": "derived", "expr": _VINTAGE_GAP})
        assert bool(got) == wrong, (figure, got)
    got = _check_entry(Tree(), "3.14", "-$150", ALLOW[("3.14", "$150")])
    assert got, "a negative figure matched a positive other-artifact value"
    entry = ALLOW[("3.29", "-0.75 kWh")]
    got = _check_entry(Tree(), "3.29", "+0.75 kWh", entry)
    assert got, "a positive figure matched a negative literal"
    return (f"4 signed figures and 1 signed ALLOW figure are reported when their sign "
            f"flips; all {n} value pins fail when their first input changes sign; "
            f"derived, other-artifact and constant entries each reject a figure of "
            f"the opposite sign")


_IB = "data/irreducible_bill.json"
pin("irreducible-worst-residual", "12-cross-check",
    r"worst observed residual is (\$[\d.]+) in absolute",
    expr=CALL("largest_absolute_cross_check_residual", _IB))
pin("irreducible-named-residual", "12-cross-check", r"\((−\$[\d.]+) on the 9/26/24",
    expr=J(_IB, "worst_residual_period", "cross_check_diff_usd"))
pin("irreducible-tolerance", "12-cross-check", r"agree to within \*\*(\$[\d.]+)\*\*",
    expr=J(_IB, "reconciliation_tolerance_usd"))
# The count of periods, the named period's service dates and the count of later
# ties are read from the sentence and compared with the period rows.
pin("irreducible-period-count", "12-cross-check",
    r"on every one of the (\d+) periods; the worst observed",
    text=CALL("cross_check_period_count", _IB))
pin("irreducible-named-period", "12-cross-check",
    r"−\$[\d.]+ on the (\d+/\d+/\d+ – \d+/\d+/\d+) period, which the artifact names",
    text=CALL("cross_check_named_period", _IB))
pin("irreducible-later-ties", "12-cross-check",
    r"the same absolute size occurs (once|twice|\w+ times) more, later\)",
    text=CALL("cross_check_later_ties", _IB))


def case_every_pin_reports_a_changed_figure():
    text = Tree().document()
    for p in PINS:
        sec = next(s for s in SECTIONS if s["id"] == p["section"])
        first, body = section_body(text, sec)
        m = _fragment(p["fragment"]).search(body)
        figure = m.group(1)
        if any(ch.isdigit() for ch in figure):
            digit = max(i for i, ch in enumerate(figure) if ch.isdigit())
            changed = figure[:digit] + str((int(figure[digit]) + 1) % 10) + figure[digit + 1:]
        else:
            # A count stated in words: the next count the fragment also accepts.
            changed = {"once": "twice", "twice": "once"}[figure]
        new_body = body[:m.start(1)] + changed + body[m.end(1):]
        assert text.count(body) == 1
        problems, _ = check(Tree(doc=text.replace(body, new_body)), {sec["id"]})
        assert f"pin:{p['id']}" in _ids(problems), (
            f"pin {p['id']}: {figure} -> {changed} was not reported")
    return f"all {len(PINS)} pins report their figure when its last digit changes"


def case_a_figure_of_the_wrong_row_or_key_is_reported():
    """Two figures the scan accepts from the wrong place in the right artifact.
    data/gas_bill_summary.csv: December 2025 has baseline 2.02136, January 2026
    has 2.00635. data/perfect_foresight_dispatch.json: charge_kwh_total is
    5,490.49 and discharge_kwh_total is 4,941.44. Each wrong value is a number
    of the section's artifact, so only its pin reports it."""
    assert Tree().leaf(C(_GAS_SUMMARY, "baseline_rate", file_month="dec 2025")) == "2.02136"
    assert Tree().leaf(C(_GAS_SUMMARY, "baseline_rate", file_month="jan 2026")) == "2.00635"
    assert Tree().leaf(J(PFD, "lp_info", "charge_kwh_total")) == 5490.49
    assert Tree().leaf(J(PFD, "lp_info", "discharge_kwh_total")) == 4941.44
    for old, new, section, pid in (
            ("baseline $2.00635/therm,", "baseline $2.02136/therm,", "2.7",
             "gas-summary-january-baseline"),
            ("non-baseline $2.37659/therm)", "non-baseline $2.37552/therm)", "2.7",
             "gas-summary-january-nonbaseline"),
            ("Jan 2026: 72 therms, $203.25,", "Jan 2026: 61 therms, $203.25,", "2.7",
             "gas-summary-january-therms"),
            ("Jan 2026: 72 therms, $203.25,", "Jan 2026: 72 therms, $170.88,", "2.7",
             "gas-summary-january-total"),
            ("4,941.44 kWh discharged) is close", "5,490.49 kWh discharged) is close", "3.23",
             "optimum-discharged-kwh")):
        problems, _ = check(_mutated(old, new), {section})
        assert _ids(problems) == {f"pin:{pid}"}, (old, new, _report(problems))
    return ("December's baseline and non-baseline rates, therms and total in January's "
            "example, and the charged energy in place of the discharged energy, are each "
            "reported by a pin and by nothing else")


def _quiet_night_passage_problems(text):
    """What is wrong with the passage of section 3.28 that names the figures
    computed from the private interval series: [] when it lists exactly them."""
    sec = next(s for s in SECTIONS if s["id"] == "3.28")
    flat = " ".join(section_body(text, sec)[1].split())
    if flat.count(_QNF_PRIVATE_PASSAGE) != 1:
        return ["the passage that names the private figures is not in the section once"]
    start = flat.index(_QNF_PRIVATE_PASSAGE)
    end = flat.find(_QNF_PRIVATE_PASSAGE_END, start)
    if end < 0:
        return ["the passage no longer sets the artifact-derived 69% apart at its end"]
    passage = flat[start:end]
    problems = []
    if "not stored in `data/quiet_night_floor.json`" not in passage:
        problems.append("the passage does not say the figures are not stored in the artifact")
    listed = sorted(f.text for f in figures(passage))
    private = [f for (s, f), e in ALLOW.items() if s == "3.28" and e["kind"] == "private_only"]
    # The last sentence of the passage sets the artifact-derived 69% apart, so
    # "69%" stands twice: once as the private channel ratio, once as that contrast.
    want = sorted(private + list(_QNF_PRIVATE_BY_COINCIDENCE) + list(_QNF_BUILT_ON_PRIVATE)
                  + ["69%"])
    if listed != want:
        problems.append(f"the passage lists {listed}; the private figures are {want}")
    if "directly measurable" in flat:
        problems.append("the section calls a figure directly measurable; the channel "
                        "figures need the private interval series")
    return problems


def case_the_quiet_night_section_names_its_private_figures():
    """Section 3.28 says, in one passage, which of its figures come from the
    private interval series and are not stored in the artifact. The passage
    must list every private_only figure of the section (15), the four that
    match an artifact number by coincidence, and the three built on the private
    $0.4207: 22 figures. It may list no figure that the artifact gives."""
    text = Tree().document()
    problems = _quiet_night_passage_problems(text)
    assert not problems, "\n      ".join(problems)
    private = [f for (s, f), e in ALLOW.items() if s == "3.28" and e["kind"] == "private_only"]
    total = len(private) + len(_QNF_PRIVATE_BY_COINCIDENCE) + len(_QNF_BUILT_ON_PRIVATE)
    assert (len(private), total) == (15, 22), (len(private), total)
    mutants = (("$0.3947, $0.3883, $0.2740 and $0.2892 per kWh",
                "$0.3947, $0.3883 and $0.2740 per kWh"),
               ("residuals $5.88 and $0.45;", "residuals $5.88;"),
               ("(43.1%, 52.7% and 28.0%)", "(43.1%, 52.7%, 28.0% and 7.41%)"),
               ("and are not stored in `data/quiet_night_floor.json`, so", "so"),
               ("interval series gives the two rates (the prices are public, the per-channel "
                "kWh are not)", "two rates are directly measurable"))
    flat_sites = " ".join(text.split())
    for old, new in mutants:
        # Sites are matched on re-wrapped text, so a re-wrap keeps the mutant.
        assert flat_sites.count(old) == 1, f"mutation site is not unique: {old!r}"
        assert _quiet_night_passage_problems(_rewrap_324(text, old, new)), (
            f"the passage check passed with {old!r} changed to {new!r}")
    return (f"the 3.28 passage names all {total} figures that need the private interval "
            f"series ({len(private)} private_only, {len(_QNF_PRIVATE_BY_COINCIDENCE)} matched "
            f"by coincidence, {len(_QNF_BUILT_ON_PRIVATE)} built on the private $0.4207) and "
            f"no other; {len(mutants)} mutants fail")


def _rewrap_324(text, old, new):
    """`text` with `old` replaced by `new`, where `old` may span line breaks."""
    pattern = re.compile(r"\s+".join(re.escape(word) for word in old.split(" ")))
    assert len(pattern.findall(text)) == 1, old
    return pattern.sub(lambda _m: new, text)


def case_the_cross_check_counts_and_dates_follow_the_period_rows():
    """Each of the three facts the cross-check sentence states beside its residual
    fails its pin when the period rows change and the prose does not."""
    import json as _json
    base = _json.loads(Tree().text(_IB))
    rows = sorted(base["periods"], key=lambda r: r["statement_date"])
    worst = max(abs(r["netted_energy_cross_check_diff_usd"]) for r in rows)
    tied = [r for r in rows if abs(r["netted_energy_cross_check_diff_usd"]) == worst]
    assert len(tied) >= 2 and worst > 0, "the committed rows no longer hold a tie to change"

    def run(change):
        doc = _json.loads(Tree().text(_IB))
        change(doc)
        return _ids(check(Tree(files={_IB: _json.dumps(doc)}), {"12-cross-check"})[0])

    def drop_an_untied_row(doc):
        untied = [r for r in doc["periods"]
                  if abs(r["netted_energy_cross_check_diff_usd"]) != worst]
        doc["periods"].remove(max(untied, key=lambda r: r["statement_date"]))
        doc["period_count"] -= 1

    def clear_a_later_tie(doc):
        for r in doc["periods"]:
            if r["statement_date"] == tied[-1]["statement_date"]:
                r["netted_energy_cross_check_diff_usd"] = 0.0

    def move_the_named_period(doc):
        # The earliest tied row loses its residual, so the next tied row is the
        # earliest, and the artifact's own summary follows it.
        for r in doc["periods"]:
            if r["statement_date"] == tied[0]["statement_date"]:
                r["netted_energy_cross_check_diff_usd"] = 0.0
        doc["worst_residual_period"] = {
            "cross_check_diff_usd": tied[1]["netted_energy_cross_check_diff_usd"],
            "period": tied[1]["period"], "statement_date": tied[1]["statement_date"]}

    def summary_names_a_later_tie(doc):
        doc["worst_residual_period"]["period"] = tied[1]["period"]
        doc["worst_residual_period"]["statement_date"] = tied[1]["statement_date"]

    got = run(drop_an_untied_row)
    assert "pin:irreducible-period-count" in got, got
    assert "pin:irreducible-later-ties" not in got, got
    got = run(clear_a_later_tie)
    assert "pin:irreducible-later-ties" in got, got
    assert "pin:irreducible-period-count" not in got, got
    got = run(move_the_named_period)
    assert {"pin:irreducible-named-period", "pin:irreducible-later-ties"} <= got, got
    got = run(summary_names_a_later_tie)
    assert {"pin:irreducible-named-period", "pin:irreducible-worst-residual"} <= got, got
    # The prose side: each stated fact changed alone.
    for old, new, pid in (
            ("on every one of the 31 periods", "on every one of the 30 periods",
             "irreducible-period-count"),
            ("on the 9/26/24 – 10/25/24 period", "on the 8/27/24 – 9/25/24 period",
             "irreducible-named-period"),
            ("occurs twice more, later", "occurs once more, later",
             "irreducible-later-ties")):
        got = _ids(check(_mutated(old, new), {"12-cross-check"})[0])
        assert f"pin:{pid}" in got, (old, got)
    return ("the cross-check sentence's period count, named service dates and count of "
            "later ties are read from the prose: a dropped row, a cleared tie, a moved "
            "worst period, a summary that names a later tie, and each of the three "
            "prose values changed alone all fail")


def case_a_floor_and_a_literal_operand_are_checked():
    """A stated floor fails when the recomputed value falls below it or the prose
    raises it past the value; a literal operand is recomputed with its leaf."""
    import json as _json
    assert ALLOW[("3.22", "$1,000")]["kind"] == "floor"
    doc = _json.loads(Tree().text(BDP))
    doc["post_behavior"]["mid"]["battery_marginal"] = 999
    problems, _ = check(Tree(files={BDP: _json.dumps(doc)}), {"3.22"})
    assert "floor:3.22:$1,000" in _ids(problems), _report(problems)
    smallest = _smallest_cross_checked_battery_saving(Tree())
    raised = f"${int(smallest) + 1:,}"
    problems, _ = check(_mutated("$1.91 against $1,000+ savings",
                                 f"$1.91 against {raised}+ savings"), {"3.22"})
    assert {f"unmatched:3.22:{raised}", "stale-allow:3.22:$1,000"} <= _ids(problems), (
        _report(problems))
    got = _check_entry(Tree(), "3.22", raised, ALLOW[("3.22", "$1,000")])
    assert got and "below the stated floor" in got, got
    # A literal operand: the leaf beside it still decides the figure.
    entry = ALLOW[("3.23", "2.875 kWh")]
    assert _literals(entry["expr"]) == [K("4")] and len(leaves(entry["expr"])) == 1
    ref = leaves(entry["expr"])[0]
    problems, _ = check(Tree(values={ref: Decimal("10")}), {"3.23"})
    assert "derived:3.23:2.875 kWh" in _ids(problems), _report(problems)
    # A percent held as a fraction: only the fraction x 100 states the figure.
    entry = ALLOW[("3.5", "2.5%")]
    assert entry["fraction"] and _check_entry(Tree(), "3.5", "2.5%", entry) is None
    assert _check_entry(Tree(), "3.5", "0.025%", entry), "the unscaled literal matched"
    assert _check_entry(Tree(), "3.5", "2.6%", entry), "a different percent matched"
    source = Tree().text(entry["file"])
    assert source.count("uniform(0.005,0.025,N)") == 1
    moved = Tree(files={entry["file"]: source.replace("uniform(0.005,0.025,N)",
                                                      "uniform(0.005,0.035,N)")})
    problems, _ = check(moved, {"3.5"})
    assert "constant:3.5:2.5%" in _ids(problems), _report(problems)
    lone = ("product", K("2"), K("3"))
    assert not leaves(lone), "an expression of literals alone has no leaf"
    return (f"the $1,000 floor fails when the smallest compared saving is $999 and "
            f"when the prose raises it to {raised}; a figure derived from one leaf "
            f"and a literal fails when the leaf changes; a percent held as a "
            f"fraction fails when the source's fraction changes")


def case_a_removed_figure_reports_its_stale_allow_entry():
    text = Tree().document()
    for (section, figure), entry in ALLOW.items():
        sec = next(s for s in SECTIONS if s["id"] == section)
        first, body = section_body(text, sec)
        spans = [(f.offset, f.end) for f in figures(body) if f.text == figure]
        assert spans, (section, figure)
        new_body = body
        for a, b in reversed(spans):
            new_body = new_body[:a] + "(removed)" + new_body[b:]
        problems, _ = check(Tree(doc=text.replace(body, new_body)), {section})
        assert f"stale-allow:{section}:{figure}" in _ids(problems), (
            f"ALLOW ({section}, {figure}): removing the figure was not reported")
    return f"all {len(ALLOW)} ALLOW entries are reported stale when their figure is removed"


def case_a_changed_input_fails_its_derived_or_carried_figure():
    derived = carried = 0
    for (section, figure), entry in ALLOW.items():
        if entry["kind"] == "derived":
            refs = leaves(entry["expr"])
        elif entry["kind"] == "other_artifact":
            refs = [entry["ref"]]
        else:
            continue
        for ref in dict.fromkeys(refs):
            original = Tree().leaf(ref)
            if isinstance(original, str) and not NUM.fullmatch(original.strip()):
                replacement = "no figure here"
            else:
                replacement = Decimal(str(original)) * 3 + 7
            problems, _ = check(Tree(values={ref: replacement}), {section})
            assert f"{entry['kind']}:{section}:{figure}" in _ids(problems), (
                f"ALLOW ({section}, {figure}): changing {ref} was not reported")
            if entry["kind"] == "derived":
                derived += 1
            else:
                carried += 1
    return (f"{derived} derived inputs and {carried} other-artifact values each fail "
            f"their figure when changed")


def case_a_constant_its_file_no_longer_states_is_reported():
    n = 0
    for (section, figure), entry in ALLOW.items():
        if entry["kind"] != "constant":
            continue
        source = Tree().text(entry["file"])
        tree = Tree(files={entry["file"]: source.replace(entry["text"], "")})
        problems, _ = check(tree, {section})
        assert f"constant:{section}:{figure}" in _ids(problems), (
            f"ALLOW ({section}, {figure}): removing its text from "
            f"{entry['file']} was not reported")
        n += 1
    source = Tree().text("analysis/test_all_electric_endgame.py")
    tree = Tree(files={"analysis/test_all_electric_endgame.py":
                       source.replace("start = dt.datetime(2026, 1, 5)",
                                      "start = dt.datetime(2026, 2, 2)")})
    problems, _ = check(tree, {"3.29"})
    assert "derived:3.29:$11.8272" in _ids(problems), _report(problems)
    return (f"all {n} constant entries are reported when their file drops the text, "
            f"and the fixture recomputation when the fixture's start date changes")


def case_an_unlisted_figure_and_a_missing_heading_are_reported():
    text = Tree().document()
    for sec in SECTIONS:
        first, body = section_body(text, sec)
        head, _, tail = body.partition("\n")
        injected = head + "\nA stray claim of $987,654.32 here.\n" + tail
        problems, _ = check(Tree(doc=text.replace(body, injected)), {sec["id"]})
        assert f"unmatched:{sec['id']}:$987,654.32" in _ids(problems), sec["id"]
        gone = text.replace(sec["start"], "(renamed) ")
        problems, _ = check(Tree(doc=gone), {sec["id"]})
        assert f"section:{sec['id']}" in _ids(problems), sec["id"]
    return (f"all {len(SECTIONS)} mapped ranges report an injected figure and a "
            f"removed start line")


CASES = [
    case_every_mapped_section_exists_and_coverage_is_stated,
    case_every_figure_in_a_mapped_section_is_accounted_for,
    case_every_allow_entry_and_pin_is_well_formed,
    case_the_stale_weekend_shift_figure_is_reported,
    case_the_stale_gap_share_is_reported,
    case_both_bounds_of_a_range_and_the_sign_are_extracted,
    case_a_stale_range_bound_and_a_stale_cents_figure_are_reported,
    case_a_flipped_sign_is_reported,
    case_every_pin_reports_a_changed_figure,
    case_the_cross_check_counts_and_dates_follow_the_period_rows,
    case_a_figure_of_the_wrong_row_or_key_is_reported,
    case_the_quiet_night_section_names_its_private_figures,
    case_a_floor_and_a_literal_operand_are_checked,
    case_a_removed_figure_reports_its_stale_allow_entry,
    case_a_changed_input_fails_its_derived_or_carried_figure,
    case_a_constant_its_file_no_longer_states_is_reported,
    case_an_unlisted_figure_and_a_missing_heading_are_reported,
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
