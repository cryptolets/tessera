"""
Collect what a sweep measured, as one row per design.

Every stage records its results in the design's manifest, so a sweep is read by
gathering those files. A design that has not been through a stage yet leaves
those columns empty.
"""
import csv
from pathlib import Path

from tessera.const import DONE_DIR
from tessera.models.kernel import Kernel, KernelConfig
from tessera.steps import PIPELINE
from tessera.steps.dc.select import catapult_met, pareto

import yaml

# The order results are shown in, after the parameters that the sweep varied
METRICS = ["cycles", "latency", "area (um^2)", "area_dc (um^2)", "area (mm^2)",
           "delay", "delay_dc",
           "luts", "ffs", "dsps", "brams", "carry",
           "power (uW)", "power_dc (uW)", "gls", "done"]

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

        # The last step that finished, so a design a run skipped or failed shows
        done = manifest_path.parent.parent / DONE_DIR
        steps = [s for s in STEP_ORDER if (done / f"{s}.done").exists()]
        row["done"] = steps[-1] if steps else None

        # Whether the netlist still computes what the design says it does
        gls = manifest.get("gls")
        row["gls"] = "" if gls is None else ("P" if gls else "F")

        # Both are the whole design's power, one estimated and one measured
        for key in ("power", "power_dc"):
            label, scale = COLUMNS[key]
            measured = manifest.get(key)
            row[label] = measured["total"] * scale if measured else None

        # Kept for --pareto and --json and dropped before showing, as the table never had them
        row["_design"] = manifest_path.parent.parent.name
        row["_steps"] = steps
        row["_latency_dc"] = cycles * period if cycles else manifest.get("delay_dc")
        row["_met_hls"] = catapult_met(manifest)
        row["_failed_dc"] = False in (manifest.get("met_dc"), manifest.get("met_all"))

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
    groups = {}
    for row in rows:
        groups.setdefault(tuple(row.get(COLUMNS.get(k, (k,))[0]) for k in kernel_key), []).append(row)

    keep = set()
    for group in groups.values():
        synthesized = [row for row in group if row.get("area_dc (um^2)") is not None]
        if synthesized:
            candidates = [row for row in synthesized if not row["_failed_dc"]]
        else:
            candidates = [row for row in group if row["_met_hls"] is not False]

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
        details=False):
    """
    Every design's results, as rows ready to print, or only the frontier's with
    pareto_by. details adds each design's hash and the steps it finished.
    """
    filters = dict(pair.split("=", 1) for pair in where)

    config = KernelConfig.load(Kernel.find(kernel))
    rows = sort_rows(where_rows(collect(Path(build, kernel), config.design_key), filters))
    if pareto_by:
        rows = pareto_rows(rows, config.kernel_key, pareto_by)
    rows = [{**({"design": row["_design"], "steps_done": row["_steps"]} if details else {}),
             **{k: v for k, v in row.items() if not k.startswith("_")}} for row in rows]

    if not all_columns:
        rows = drop_empty_columns(rows)
    rows = order_columns(rows)

    if csv_path:
        write_csv(rows, csv_path)
    return rows
