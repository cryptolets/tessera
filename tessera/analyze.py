"""
Collect what a sweep measured, as one row per design.

Every stage records its results in the design's manifest, so a sweep is read by
gathering those files. A design that has not been through a stage yet leaves
those columns empty.
"""
import csv
import logging
from pathlib import Path

from tessera.models.kernel import Kernel, KernelConfig
from tessera.status import read_status
from tessera.steps import PIPELINE
from tessera.steps.dc.select import catapult_met, pareto

import yaml

# The order results are shown in, after the parameters that the sweep varied
METRICS = ["cycles", "latency", "area (um^2)", "area_dc (um^2)", "area (mm^2)",
           "delay", "delay_dc",
           "luts", "ffs", "dsps", "brams", "carry",
           "power (uW)", "power_dc (uW)", "rtl", "gls", "done"]

STEP_ORDER = [step.name for step in PIPELINE]

# The order rows are shown in, by the first key, then the next within it
SORT_KEYS = ["tech_type", "period", "bitwidth"]

# What a column is called, and what its value is scaled by to suit that name
COLUMNS = {
    "latency": ("cycles", 1),
    "area": ("area (um^2)", 1),
    "period": ("period", 1),
    "dep_period_ratio": ("dpr", 1),
    "base_mul_width": ("base", 1),
    "kar_base_mul_width": ("kar", 1),
    "power": ("power (uW)", 1e6),
    "power_dc": ("power_dc (uW)", 1e6),
}

# What --pareto-by can compare, and the columns each reads, measured first
PARETO_AXES = {
    "area": ("area_dc (um^2)", "area (um^2)"),
    "latency": ("_latency_dc", "latency"),
    "power": ("power (uW)", "power_dc (uW)"),
}

# What --best and --then can rank by, where smaller is always better
RANK_METRICS = list(dict.fromkeys([*PARETO_AXES, *(m for m in METRICS if m not in ("rtl", "gls", "done"))]))


def collect(kernel_build_dir, design_key=None):
    """
    One row per design, holding its parameters and what each stage measured.

    A design carries the whole sweep's parameters, so only the ones the kernel
    builds from are shown.
    """
    rows = []
    for manifest_path in sorted(Path(kernel_build_dir).glob("*/package/manifest.yaml")):
        manifest = yaml.safe_load(manifest_path.read_text())
        design = yaml.safe_load((manifest_path.parent.parent / "design.yaml").read_text())

        params = design["params"]
        if design_key:
            params = {k: v for k, v in params.items() if k in design_key}

        row = {}
        for name, value in params.items():
            # A list of fields, as the design's name spells it, so rows can be grouped
            if isinstance(value, list):
                value = ",".join(value)
            label, scale = COLUMNS.get(name, (name, 1))
            row[label] = value * scale if isinstance(value, (int, float)) else value

        for metric in ("latency", "area"):
            label, scale = COLUMNS[metric]
            value = manifest.get(metric)
            row[label] = value * scale if value is not None else None

        # What the high level run estimated, and what synthesis achieved
        row["area_dc (um^2)"] = manifest.get("area_dc")
        row["delay"] = manifest.get("delay")
        row["delay_dc"] = manifest.get("delay_dc")

        # A sequential design takes its cycles at the clock it was built for
        cycles, period = manifest.get("latency"), manifest["params"]["period"]
        row["latency"] = cycles * period if cycles else manifest.get("delay")

        for metric in ("luts", "ffs", "dsps", "brams", "carry"):
            row[metric] = manifest.get(metric)

        area = manifest.get("area")
        row["area (mm^2)"] = area / 1e6 if area else None

        # The last step that passed, so a design a run skipped or failed shows
        status = read_status(manifest_path.parent.parent)
        steps = [s for s in STEP_ORDER if status.get(s) is True]
        row["done"] = steps[-1] if steps else None
        row["_status"] = status

        # Whether the RTL and the netlist compute what the design says they do
        for stage in ("rtl", "gls"):
            result = status.get(stage)
            row[stage] = "" if result is None else ("P" if result else "F")

        # Both are the whole design's power, one estimated and one measured
        for key in ("power", "power_dc"):
            label, scale = COLUMNS[key]
            measured = manifest.get(key)
            row[label] = measured["total"] * scale if measured else None

        # Kept for --pareto and --json and dropped before showing, as the table never had them
        row["_design"] = manifest_path.parent.parent.name
        row["_steps"] = steps
        row["_latency_dc"] = cycles * period if cycles else manifest.get("delay_dc")
        # DC's verdict once it synthesized the design, else Catapult's. --pareto
        # keeps a design whose timing is unknown; --best needs it known and met.
        if row["area_dc (um^2)"] is not None:
            verdicts = (manifest.get("met_dc"), manifest.get("met_all"))
        else:
            verdicts = (catapult_met(manifest),)
        row["_met_timing"] = False not in verdicts
        closed = all(v is True for v in verdicts)

        # Correct when nothing failed, RTL simulation passed and timing closed.
        # Read from stages alone, so it holds whichever step owns rtl
        row["_correct"] = False not in status.values() and status.get("rtl") is True and closed

        rows.append(row)

    return rows


def pareto_rows(rows, kernel_key, by=("area", "latency")):
    """
    The rows no other row of the same kernel_key beats on the metrics in by.

    A group that DC has synthesized is compared on what DC measured, among only
    the designs it synthesized and did not fail. Otherwise it is compared on
    Catapult's estimates, among the designs that met Catapult's clock. Power is
    PrimePower's when any row has it, else DC's estimate.
    """
    keep = set()
    for group in _groups(rows, kernel_key).values():
        synthesized = [row for row in group if row.get("area_dc (um^2)") is not None]
        if synthesized:
            candidates = [row for row in synthesized if row["_met_timing"]]
        else:
            candidates = [row for row in group if row["_met_timing"]]

        # Never compare DC's numbers with Catapult's on one axis
        cols = []
        for axis in by:
            measured, estimated = PARETO_AXES[axis]
            if axis != "power":
                cols.append(measured if synthesized else estimated)
            elif any(row.get(measured) is not None for row in candidates):
                cols.append(measured)
            elif any(row.get(estimated) is not None for row in candidates):
                cols.append(estimated)

        keep.update(id(row) for row in pareto(candidates, lambda row: tuple(row.get(c) for c in cols)))

    return [row for row in rows if id(row) in keep]


def best_rows(rows, kernel_key, metric, tie=0, then=None):
    """
    The best correct design of each kernel_key group, by the smallest metric.

    Designs within tie percent of the best count as equal. then picks among
    them, and the lowest design hash decides the rest, so each run gives the
    same design. A metric that DC or PrimePower measured is used when any
    candidate has it, as for --pareto.
    """
    best = set()
    for key, group in _groups(rows, kernel_key).items():
        correct = [row for row in group if row["_correct"]]
        col = _metric_column(metric, correct)
        have = [row for row in correct if row.get(col) is not None]
        if not have:
            name = " ".join(f"{k}={v}" for k, v in zip(kernel_key, key))
            logging.warning(f"{name}: no correct design has {metric}" if correct else f"{name}: no correct design")
            continue

        low = min(row[col] for row in have)
        tied = [row for row in have if row[col] <= low + abs(low) * tie / 100]
        then_col = _metric_column(then, tied) if then else None
        def rank(row):
            value = row.get(then_col) if then_col else None
            return value is None, value or 0, row["_design"]
        best.add(id(min(tied, key=rank)))

    return [row for row in rows if id(row) in best]


def _metric_column(metric, rows):
    "The column a metric reads, measured before estimated"
    cols = PARETO_AXES.get(metric, (metric,))
    return next((c for c in cols if any(row.get(c) is not None for row in rows)), cols[-1])


def _groups(rows, kernel_key):
    "Rows by kernel_key, so only designs that could replace one another are compared"
    groups = {}
    for row in rows:
        groups.setdefault(tuple(row.get(COLUMNS.get(k, (k,))[0]) for k in kernel_key), []).append(row)
    return groups


def where_rows(rows, filters):
    """
    Keep the rows whose parameters match, as {name: value}.

    A value is compared as a number when both sides read as one, so --where
    period=1 matches a design built at 1.0.
    """
    for name, wanted in filters.items():
        rows = [row for row in rows if _matches(row.get(name), wanted)]
    return rows


def _matches(value, wanted):
    try:
        return float(value) == float(wanted)
    except (TypeError, ValueError):
        return str(value) == str(wanted)


def sort_rows(rows):
    "Rows in SORT_KEYS order, with a row that lacks a key after those that have it"
    def key(row):
        return [(row.get(k) is None, row.get(k)) for k in SORT_KEYS]
    return sorted(rows, key=key)


def columns(rows):
    """
    Every column any row has, in first-seen order.

    Designs of one kernel can carry different params: a standalone cmul has
    cmul_const_w and cmul_hamming, a cmul built for a modmul has cmul_const.
    """
    return list(dict.fromkeys(k for row in rows for k in row))


def drop_empty_columns(rows):
    "Hide what the sweep did not vary or has not measured yet"
    keep = [k for k in columns(rows) if any(row.get(k) is not None for row in rows)]
    return [{k: row.get(k) for k in keep} for row in rows]


def order_columns(rows):
    "Parameters first, since they say which design a row is, then its results"
    cols = columns(rows)
    order = [*[k for k in cols if k not in METRICS], *[m for m in METRICS if m in cols]]
    return [{k: row.get(k) for k in order} for row in rows]


def _format(key, value):
    if value is None:
        return ""
    if key.startswith("power"):
        return f"{value:.2f}"
    if key == "area (mm^2)":
        return f"{value:.3f}"
    if isinstance(value, float):
        return f"{value:.2f}"
    return str(value)


def table(rows):
    "The rows as aligned text, with numbers to the right of their column"
    if not rows:
        return "No designs"

    keys = list(rows[0].keys())
    widths = {k: max(len(k), *(len(_format(k, row[k])) for row in rows)) for k in keys}

    lines = [
        " | ".join(f"{k:<{widths[k]}}" for k in keys),
        "-+-".join("-" * widths[k] for k in keys),
    ]
    for row in rows:
        lines.append(" | ".join(
            f"{_format(k, row[k]):>{widths[k]}}" if isinstance(row[k], (int, float))
            else f"{_format(k, row[k]):<{widths[k]}}"
            for k in keys))

    return "\n".join(lines)


def write_csv(rows, path):
    "The rows as they are, so a plot reads the numbers rather than the table"
    if not rows:
        return

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)


def run(kernel, where=(), csv_path=None, all_columns=False, build="build", pareto_by=None,
        details=False, passed=(), best=None, tie=0, then=None):
    """
    Every design's results, as rows ready to print, or only the frontier's with
    pareto_by, or each group's best with best. passed keeps the designs that
    passed those stages. details adds each design's hash and the steps it finished.
    """
    filters = dict(pair.split("=", 1) for pair in where)

    config = KernelConfig.load(Kernel.find(kernel))
    rows = sort_rows(where_rows(collect(Path(build, kernel), config.design_key), filters))
    rows = [row for row in rows if all(row["_status"].get(s) is True for s in passed)]
    if pareto_by:
        rows = pareto_rows(rows, config.kernel_key, pareto_by)
    if best:
        rows = best_rows(rows, config.kernel_key, best, tie, then)
    rows = [{**({"design": row["_design"], "steps_done": row["_steps"]} if details else {}),
             **{k: v for k, v in row.items() if not k.startswith("_")}} for row in rows]

    if not all_columns:
        rows = drop_empty_columns(rows)
    rows = order_columns(rows)

    if csv_path:
        write_csv(rows, csv_path)
    return rows
