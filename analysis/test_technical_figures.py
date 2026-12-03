#!/usr/bin/env python3
"""TECHNICAL.md figure gate (issue #321): every figure in a mapped section is
compared with the artifact that section describes.

WHAT THIS EXISTS TO STOP. TECHNICAL.md restates artifact values in prose. A
generator change regenerates the artifact, and the prose keeps the old figure
unless a check compares the two. A hand list of sentences only covers the
sentences somebody thought of, so the inventory here is a SCAN: every `$`, `%`,
`yr`/`years`, `kWh` and `therm(s)` figure inside a mapped section is extracted
and must be accounted for.

HOW A FIGURE IS ACCOUNTED FOR, in this order:

  matched   A number in one of the section's artifacts (a numeric leaf, a number
            inside a string, or a leaf x 100 for a percent) rounds to the figure
            at the figure's own number of decimals.
  ALLOW     The figure is not a leaf of the section's artifacts. Its entry is
            keyed by (section, figure text) and names a kind:
              derived         artifact leaves and an operator; RECOMPUTED here.
              other_artifact  a leaf of another tracked file; read here.
              constant        a literal in a tracked file; searched for here.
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
figure differs from its artifact key.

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


OPS = ("sum", "diff", "product", "ratio", "pct")
LEAVES = ("json", "csv")


def leaves(expr):
    if expr[0] in LEAVES:
        return [expr]
    if expr[0] == "call":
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
                    _numbers(self.text(rel), numbers)
            self._pools[artifacts] = (numbers, {})
        return self._pools[artifacts]

    def in_pool(self, artifacts, target, decimals, pct):
        numbers, cache = self.pool(artifacts)
        key = (decimals, pct)
        if key not in cache:
            rounded = set()
            for value in numbers:
                for scale in ((1, 100) if pct else (1,)):
                    for mode in (ROUND_HALF_UP, ROUND_HALF_EVEN):
                        try:
                            rounded.add((abs(value) * scale).quantize(
                                Decimal(1).scaleb(-decimals), rounding=mode))
                        except ArithmeticError:  # too large to quantize: no match
                            pass
            cache[key] = rounded
        return target in cache[key]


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


CALLS = {"fixture_boundary_gap": _fixture_boundary_gap}

NUM = re.compile(r"-?\d[\d,]*\.?\d*(?:[eE][-+]?\d+)?")
FIG = re.compile(
    r"(?P<usd>[−-]?\$\d[\d,]*(?:\.\d+)?)(?![\d])"
    r"|(?P<pct>(?<![\w.,])\d[\d,]*(?:\.\d+)?)\s?%"
    r"|(?P<yr>(?<![\w.,$/-])\d[\d,]*(?:\.\d+)?)[ -](?:yr|years?)\b"
    r"|(?P<q>(?<![\w.,$/-])\d[\d,]*(?:\.\d+)?)\s(?P<unit>kWh|therms?)\b")
HEADING = re.compile(r"#{2,3} ")
SUBHEADING = re.compile(r"### ")


def _dec(token):
    return Decimal(token.replace(",", "").rstrip("."))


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
        for token in NUM.findall(obj):
            try:
                out.add(_dec(token))
            except InvalidOperation:
                pass


def rounds_to(value, target, decimals, pct=False):
    """True when `value` (or value x 100 for a percent) rounds to `target`."""
    for scale in ((1, 100) if pct else (1,)):
        for mode in (ROUND_HALF_UP, ROUND_HALF_EVEN):
            try:
                if target == (abs(value) * scale).quantize(
                        Decimal(1).scaleb(-decimals), rounding=mode):
                    return True
            except ArithmeticError:  # too large to quantize: no match
                pass
    return False


def figures(body):
    """Every figure in a section body: (text, kind, value, decimals, offset)."""
    out = []
    for m in FIG.finditer(body):
        kind = "q" if m.lastgroup == "unit" else m.lastgroup
        token = m.group(kind).lstrip("−-").lstrip("$").replace(",", "")
        decimals = len(token.split(".")[1]) if "." in token else 0
        out.append((" ".join(m.group(0).split()), kind, Decimal(token),
                    decimals, m.start()))
    return out


# ----------------------------------------------------------------------------
# The section map. `start` is a heading prefix, or (with `marker=True`) text
# inside a section. The body runs to `stop`, or to the next heading.
# ----------------------------------------------------------------------------
def S(sid, start, artifacts, stop=None, marker=False):
    return {"id": sid, "start": start, "stop": stop, "marker": marker,
            "artifacts": tuple(f"data/{name}" for name in artifacts)}


SECTIONS = [
    S("3.4-package", "**The committed `data/package_results.json` was regenerated**",
      ["package_results.json"], marker=True),
    S("3.8", "### 3.8 ", ["behavior_rebuild.json"]),
    S("3.11-lifetime", "**Lifetime payback.**", ["lifetime_payback.json"],
      stop="**`data/extra_results.json` keys**", marker=True),
    S("3.12", "### 3.12 ", ["lifetime_payback.json"]),
    S("3.13", "### 3.13 ", ["battery_dispatch_policies.json"]),
    S("3.14", "### 3.14 ", ["extended_results.json"]),
    S("3.15", "### 3.15 ", ["carbon_fullyear_results.json"]),
    S("3.17", "### 3.17 ", ["carbon_dispatch_tradeoff.json"]),
    S("3.18", "### 3.18 ", ["nem3_grandfathering.json"]),
    S("3.19", "### 3.19 ", ["dsgs_vpp_backtest.json", "dsgs_event_calendar_2025.csv"]),
    S("3.20", "### 3.20 ", ["cca_generation_rates.csv"]),
    S("3.27", "### 3.27 ", ["reprice_by_vintage.json"]),
    S("3.29", "### 3.29 ", ["all_electric_endgame.json", "heat_pump_conversion.json"]),
    S("3.31", "### 3.31 ", ["marginal_capacity_value.json"]),
    S("3.32", "### 3.32 ", ["portable_solar_storage.json"]),
    S("3.33", "### 3.33 ", ["service_voltage.json"]),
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
KINDS = ("derived", "other_artifact", "constant", "lineage", "private_only")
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

_HIGH_POWER = (BR, "high_power_intervals", "by_band")
_OFFPEAK_HIGH_POWER = ("sum",
                       J(*_HIGH_POWER, "off_peak_9pm_to_midnight", "import_kwh"),
                       J(*_HIGH_POWER, "off_peak_other_hours", "import_kwh"))
_NOT_DETECTED_EV = ("diff", _OFFPEAK_HIGH_POWER, J(BR, "detection", "ev_kwh_offpeak"))
_SHIFT_A = (BR, "ev_shift_band_split", "a")
_VINTAGE_GAP = ("diff", J(RV, "native_window_total"), J(RV, "actual_total_sum"))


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
allow("3.12", "52 kWh", "other_artifact",
      ref=C(PVO, "generated_kwh", date="2026-03-01"))
allow("3.12", "58.0 kWh", "other_artifact",
      ref=C(PVO, "generated_kwh", date="2026-07-23"))
allow("3.12", "$18", "derived",
      expr=("product", C(PVO, "generated_kwh", date="2026-07-22"),
            J(LP, "blended_new_tou")))
allow("3.12", "$17", "derived",
      expr=("product", C(PVO, "generated_kwh", date="2026-07-23"),
            J(LP, "blended_new_tou")))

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
_WH = (AEE, "water_heater_conversion")

pin("weekend-half-shift", "3.14", r"half-shift (\$[\d,.]+)/yr, full shift",
    expr=J(*_WEEKEND, "value_if_half_shifts_yr"))
pin("weekend-full-shift", "3.14", r"half-shift \$[\d,.]+/yr, full shift (\$[\d,.]+)/yr",
    expr=J(*_WEEKEND, "value_if_all_shifts_yr"))
pin("lifetime-cumulative-3.11", "3.11-lifetime", r"stands at (\$[\d,]+) on 2026-07-23",
    expr=J(*_GROSS, "cumulative_usd"))
pin("lifetime-margin-3.11", "3.11-lifetime", r"a margin of (\$[\d,]+), which is about one day",
    expr=J(*_GROSS, "margin_usd"))
pin("lifetime-gross-date-3.11", "3.11-lifetime",
    r"\(gross\) on \*\*(\d{4}-\d\d-\d\d)\*\*", text=J(*_GROSS, "date"))
pin("lifetime-cumulative-3.12", "3.12", r"cumulative value is (\$[\d,]+) against the",
    expr=J(*_GROSS, "cumulative_usd"))
pin("lifetime-margin-3.12", "3.12", r"with a margin of (\$[\d,]+) on 2026-07-23",
    expr=J(*_GROSS, "margin_usd"))
pin("lifetime-gross-date-3.12", "3.12",
    r"Gross cost \*\*reached on (\d{4}-\d\d-\d\d)\*\*", text=J(*_GROSS, "date"))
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
    expr=("pct", J(RV, "generation_tou_window_effect"), _VINTAGE_GAP))
pin("vintage-gap-share-total-vintage", "3.27",
    r"`total_vintage_effect` is \*\*-\$[\d,.]+, about ([\d.]+%) of the",
    expr=("pct", J(RV, "total_vintage_effect"), _VINTAGE_GAP))
pin("vintage-gap-share-residual", "3.27",
    r"`residual_total` is \*\*-\$[\d,.]+, about ([\d.]+%) of the gap",
    expr=("pct", J(RV, "residual_total"), _VINTAGE_GAP))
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


def _fragment(pattern):
    return re.compile(pattern.replace(" ", r"\s+"))


# ----------------------------------------------------------------------------
# The check. Returns [(problem id, message)] and the tally.
# ----------------------------------------------------------------------------
def _figure_parts(figure_text):
    found = figures(figure_text)
    assert len(found) == 1, f"{figure_text!r} is not one figure"
    _, kind, value, decimals, _ = found[0]
    return value, decimals, kind == "pct"


def _check_entry(tree, section, figure, entry):
    """None when the entry's evidence still holds, else what is wrong."""
    value, decimals, pct = _figure_parts(figure)
    kind = entry["kind"]
    if kind == "derived":
        got = tree.evaluate(entry["expr"])
        if not rounds_to(got, value, decimals):
            return f"recomputes to {got:.6f}, which does not round to {figure}"
    elif kind == "other_artifact":
        ref = entry["ref"]
        leaf = tree.leaf(ref)
        numbers = set()
        _numbers(leaf if isinstance(leaf, str) else [leaf], numbers)
        if not any(rounds_to(n, value, decimals, pct) for n in numbers):
            return f"{ref[1]} {ref[2:]} holds {leaf!r}, which does not round to {figure}"
    elif kind == "constant":
        if entry["text"] not in tree.text(entry["file"]):
            return f"{entry['file']} no longer contains {entry['text']!r}"
        token = figure.lstrip("$").split()[0].rstrip("%").replace(",", "")
        literals = set()
        _numbers(entry["text"], literals)
        if not any(rounds_to(n, value, decimals) for n in literals):
            return f"the searched text {entry['text']!r} does not state {token}"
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
        for figure, kind, value, decimals, offset in figures(body):
            tally["figures"] += 1
            if tree.in_pool(sec["artifacts"], value, decimals, kind == "pct"):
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
                    expected = tree.leaf(p["text"])
                    ok = hits[0] == expected
                else:
                    value, decimals, pct = _figure_parts(hits[0])
                    expected = tree.evaluate(p["expr"])
                    ok = rounds_to(expected, value, decimals)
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
        if kind == "derived":
            expr = entry["expr"]
            assert expr[0] in OPS + ("call",), f"{where}: {expr[0]!r} is not an operator"
            if expr[0] == "call":
                assert expr[1] in CALLS and expr[2], f"{where}: call needs a function and its files"
                for rel in expr[2]:
                    assert (ROOT / rel).is_file(), f"{where}: {rel} is missing"
            else:
                assert len(leaves(expr)) >= 2, f"{where}: a derived figure needs two or more leaves"
        elif kind == "other_artifact":
            assert entry["ref"][0] in LEAVES, f"{where}: ref is not a leaf"
        elif kind == "constant":
            assert entry["file"] and len(entry["text"]) >= 8, f"{where}: needs a file and a specific text"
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


def case_every_pin_reports_a_changed_figure():
    text = Tree().document()
    for p in PINS:
        sec = next(s for s in SECTIONS if s["id"] == p["section"])
        first, body = section_body(text, sec)
        m = _fragment(p["fragment"]).search(body)
        figure = m.group(1)
        digit = max(i for i, ch in enumerate(figure) if ch.isdigit())
        changed = figure[:digit] + str((int(figure[digit]) + 1) % 10) + figure[digit + 1:]
        new_body = body[:m.start(1)] + changed + body[m.end(1):]
        assert text.count(body) == 1
        problems, _ = check(Tree(doc=text.replace(body, new_body)), {sec["id"]})
        assert f"pin:{p['id']}" in _ids(problems), (
            f"pin {p['id']}: {figure} -> {changed} was not reported")
    return f"all {len(PINS)} pins report their figure when its last digit changes"


def case_a_removed_figure_reports_its_stale_allow_entry():
    text = Tree().document()
    for (section, figure), entry in ALLOW.items():
        sec = next(s for s in SECTIONS if s["id"] == section)
        first, body = section_body(text, sec)
        spans = [(f[4], f[4] + len(FIG.match(body, f[4]).group(0)))
                 for f in figures(body) if f[0] == figure]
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
    case_every_pin_reports_a_changed_figure,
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
