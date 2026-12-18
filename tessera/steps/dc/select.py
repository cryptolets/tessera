"""
Choose which designs for logic synthesizing.
"""
import logging

import yaml


def pareto(items, key):
    """
    The items no other item beats. One beats another when it is no worse on
    every metric of key(item) and better on at least one, so items with equal
    metrics all stay. An item missing a metric is left out.
    """
    points = [(item, key(item)) for item in items]
    points = [(item, p) for item, p in points if None not in p]
    return [item for item, p in points
            if not any(q != p and all(x <= y for x, y in zip(q, p)) for _, q in points)]


def catapult_met(manifest):
    """
    Whether Catapult's schedule met the clock, since its delay is the period
    less the slack. None when either is missing, so unknown never reads as failed.
    """
    delay, period = manifest.get("delay"), manifest.get("params", {}).get("period")
    if delay is None or period is None:
        return None
    return delay <= period


def latency_time(row):
    if row.get("latency"):
        return row["latency"] * row["design"].design["period"]
    # A combinational design finishes within one cycle, so its delay is the time
    return row.get("delay")


def pareto_frontier(rows, mode):
    """
    Get designs which are on the Pareto frontier (Catapult area vs latency)
    """
    # A design that missed Catapult's clock only stands in when none met it
    met = [row for row in rows if row.get("met") is not False]
    if rows and not met:
        logging.warning(f"No design met Catapult timing in {[r['design'].build_dir.name for r in rows]}")

    best = sorted(pareto(met or rows, lambda r: (r.get("area"), latency_time(r))),
                  key=lambda r: (r["area"], latency_time(r)))

    if mode == "pareto":
        return best

    # Sorted by area, so the ends are the smallest and the fastest
    return best[:1] if len(best) < 2 else [best[0], best[-1]]


def _hashable(value):
    return tuple(value) if isinstance(value, list) else value


def select_rows(rows, mode, kernel_key):
    """
    Select the rows worth synthesizing.
    """
    if mode == "all": return rows

    units = {}
    for row in rows:
        # A list, such as fields, is not hashable, so it is keyed as a tuple
        key = tuple(_hashable(row["design"].design.get(k)) for k in kernel_key)
        units.setdefault(key, []).append(row)

    return [row for unit in units.values() for row in pareto_frontier(unit, mode)]


def select_designs(designs, kernel, mode):
    """
    The sweep's designs, narrowed to the ones worth synthesizing
    """
    if mode == "all":
        return designs

    kernel_key = kernel.config.kernel_key
    if not kernel_key:
        raise Exception(
            f"'{mode}' only compares designs that compute the same thing, so "
            f"the kernel needs a kernel_key in its kernel.yaml")

    # What a design is worth is in its package, written by the Catapult step.
    # Only Catapult's estimates are compared, as DC has not run on every design.
    ranked, unranked = [], []
    for design in designs:
        path = design.build_dir / "package" / "manifest.yaml"
        # Keep pinned packages for reuse and missing packages for the prerequisite check.
        if design.pinned or not path.is_file():
            unranked.append(design)
            continue
        manifest = yaml.safe_load(path.read_text())
        ranked.append({"design": design, "met": catapult_met(manifest),
                       **{k: manifest.get(k) for k in ("area", "delay", "latency")}})

    selected = [row["design"] for row in select_rows(ranked, mode, kernel_key)]
    logging.info(f"{mode} picks {len(selected)} of {len(ranked)} designs for synthesis")
    for design in selected:
        logging.info(f"  {design.build_dir.name}")

    return selected + unranked
