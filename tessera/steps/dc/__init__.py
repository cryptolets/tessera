import json
import logging
import math
import time

import yaml

from tessera.steps.base import Step, empty_dir
from tessera.steps.catapult.package import update_manifest
from tessera.steps.dc.codegen import gen_dc_tcl
from tessera.steps.dc.select import select_designs
from tessera.parser.metrics.dc import parse_dc_qor, parse_dc_power, load_dc_timing, timing_brief
from tessera.helpers.archive import archive_run
from tessera.helpers.license import PRODUCT_TO_LMSTAT_NAMES
from tessera.helpers.others import log_elapsed
from tessera.const import BUILD_DIR

# What DC adds to the manifest
DC_RESULTS = ("area_dc", "delay_dc", "slack_dc", "tns_dc", "check_errors", "met_dc",
              "power_dc", "met_all", "timing_dc")

# Measured on this server: 8 cores hold 1 DC-Expert seat, 9 and 16 cores hold 2
CORES_PER_LICENSE = 8


def met_all(manifest, build_dir=BUILD_DIR):
    """
    Whether this design and every child below it met DC. A parent links its
    children untouched, so its own report cannot show a miss inside one.
    None when a child has no verdict yet, so unknown never reads as met.
    """
    verdicts = [manifest.get("met_dc")]
    for child in manifest.get("children", []):
        path = build_dir / child / "package" / "manifest.yaml"
        verdicts.append(yaml.safe_load(path.read_text()).get("met_all") if path.exists() else None)
    if False in verdicts:
        return False
    return None if None in verdicts else True


def child_budgets(design):
    "The period and port delay each linked child was built for, by its module name"
    return {child.blackbox_module: {k: child.design.get(k) for k in ("period", "io_delay")}
            for designs in design.deps.values() for child in designs.values()}


def write_timing(design, run_inst):
    """
    Write reports/dc/timing_summary.json and a brief of it in the manifest:
    per pass and path group, where the worst path spent its time
    """
    summary = load_dc_timing(design.build_dir, run_inst.sweep_flags["syn_passes"])
    budgets = child_budgets(design)
    for n, p in summary["passes"].items():
        for error in p.get("errors", []):
            logging.warning(f"Timing summary of {design.build_dir.name} pass {n}: {error}")
        for child in p["children"].values():
            child["budget"] = budgets.get(child.get("ref"))
    path = design.build_dir / "reports" / "dc" / "timing_summary.json"
    path.write_text(json.dumps(summary, indent=2) + "\n")

    brief = timing_brief(summary)
    for child in brief.get("children", {}).values():
        child["budget"] = budgets.get(child["ref"])
    update_manifest(design, timing_dc=brief)


class DesignCompiler(Step):
    """
    Logic synthesis using Design Compiler. RTL to a Gate netlist.
    """
    name = "syn"
    license = "dc"

    def licenses_per_job(self, run_inst):
        seats = math.ceil(run_inst.threads_per_process / CORES_PER_LICENSE)
        return {name: seats for name in PRODUCT_TO_LMSTAT_NAMES[self.license]}

    def clear_outputs(self, design):
        update_manifest(design, remove=DC_RESULTS)
        archive_run(design.build_dir, dirs=("dc",))

    def select(self, designs, kernel, run_inst):
        # Synthesis costs far more than the run that estimated it, so a sweep
        # can ask for only the designs on its frontier
        return select_designs(designs, kernel, run_inst.sweep_flags["syn_sel"])

    def run(self, design, kernel, run_inst):
        design_name = design.build_dir.name
        start_time = time.time()

        # Design Compiler writes its work directories into the current one, so
        # it gets its own. Catapult's is left alone for a syn only run.
        dc_dir = design.build_dir / "dc"
        dc_dir.mkdir(parents=True, exist_ok=True)

        module = gen_dc_tcl(design, kernel, run_inst)
        passes = run_inst.sweep_flags["syn_passes"]

        def reset():
            # dc.tcl writes into dc/pass_N, so a clean dc/ must keep them
            empty_dir(dc_dir)
            for n in range(1, passes + 1):
                (dc_dir / f"pass_{n}").mkdir()

        logging.info(f"Running Design Compiler for {design_name}")

        code = self.run_tool(
            design,
            ["dc_shell", "-f", str((design.build_dir / "dc.tcl").resolve())],
            design.build_dir / "logs" / "dc.tessera.log",
            cwd=dc_dir,
            reset=reset,
        )

        ok = log_elapsed(self.name, design_name, code, start_time)
        if ok:
            manifest = update_manifest(
                design, **parse_dc_qor(design, passes),
                power_dc=parse_dc_power(design, module, passes)
            )
            update_manifest(design, met_all=met_all(manifest))
            # The breakdown only explains the verdict, so a fault in it
            # never fails a design DC built
            try:
                write_timing(design, run_inst)
            except Exception:
                logging.exception(f"No timing summary for {design_name}")
        return ok
