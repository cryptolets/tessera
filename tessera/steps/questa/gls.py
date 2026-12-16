import logging
import os
import time
from pathlib import Path

import yaml

from tessera.models.config import RunConfig
from tessera.steps.base import Step, empty_dir
from tessera.steps.questa.sim import run_questa, scverify_makefile, solution_dir
from tessera.steps.questa.libs import CELL_LIB, build_cells, questa_env
from tessera.const import CELLS_DIR, GOLDENS_PATH, SAMPLES_PATH
from tessera.helpers.archive import archive_run
from tessera.helpers.others import log_elapsed


def activity_path(design, mode):
    "The activity file gls writes and pwr reads, for the sweep's power_activity"
    return design.build_dir / "gls" / f"gate.{mode}"


def gen_gls_makefile(design, kernel):
    """
    Write a makefile that runs Catapult's testbench against the DC netlist.

    It wraps Catapult's own SCVerify makefile rather than replacing it: the
    netlist is put in the gate slot, and a combinational kernel gets its
    clocked wrapper back as RTL, since DC synthesized only the CCORE inside it.
    """

    # catapult's makefile as the base
    catapult = scverify_makefile(design, kernel)

    netlist = (design.build_dir / "package" / "syn" / f"{kernel.name}_gate.v").resolve()
    manifest = yaml.safe_load((design.build_dir / "package" / "manifest.yaml").read_text())
    combinational = manifest["combinational"]

    stamp = f"{netlist.name}.vts"
    sources = {stamp: netlist}
    if combinational:
        sources[f"{kernel.name}_wrapper.v.vts"] = Path(catapult.parent.parent, "rtl.v").resolve()

    lines = [] # lines for new wrapper makefile
    lines.append(f"GATE_VLOG_DEP = {netlist.parent}/{stamp}") # point to netlist
    for name, src in sources.items():
        if name != stamp: # the netlist is already in the list, as GATE_VLOG_DEP
            lines.append(f"VLOG_SRC += {src.parent}/{name}")
    lines.append(f"include {catapult.resolve()}") # include catapult's makefile

    # For combinational kernels Catapult lists the CCORE's RTL
    # We want to make sure we are using the netlist, not the CCORE's RTL
    # The below lines skip the CCORE's RTL from being compiled
    if combinational: 
        lines.append("$(TARGET)/rtl.v.vts:")
        lines.append("\t@touch $@")

    for name, src in sources.items():
        lines.append(f"$(TARGET)/{name}: {src}")
        lines.append("\t$(VLOG) -work work $(VLOG_OPTS) $<")
        lines.append("\t@touch $@")

    makefile = design.build_dir / "gls.mk"
    makefile.write_text("\n".join(lines) + "\n")
    return makefile, combinational


class QuestaSimGLS(Step):
    """
    Gate-Level Simulation (GLS): 
        Run the RTL testbench against the synthesized netlist.

    Catapult generates a makefile listing the Verilog that SCVerify compiles. 
    For gate level simulation, we reuse all of it and swap one entry: 
    the design under test becomes the netlist Design Compiler produced.
    """
    name = "gls"

    # Set in setup(), so a resume redoes a design whose activity file is
    # from the other mode. None when gls is outside the run's range.
    activity = None

    def is_done(self, design):
        if not super().is_done(design):
            return False
        return self.activity is None or activity_path(design, self.activity).exists()

    def setup(self, kernel, designs, run_inst):
        self.activity = run_inst.sweep_flags["power_activity"]
        conf = RunConfig.load()
        questa, env = questa_env()

        for tech_type in sorted({d.design["tech_type"] for d in designs}):
            tech = conf.tech[tech_type]
            if not tech.lib_verilog:
                raise Exception(f"'{tech_type}' has no lib_verilog, so its cells "
                                f"cannot be simulated")
            log_path = CELLS_DIR / tech_type / "cells.log"
            log_path.parent.mkdir(parents=True, exist_ok=True)
            with log_path.open("a") as log:
                build_cells(tech_type, tech, questa, env, log)

    def run_sim(self, makefile, design, kernel, log_path, activity):
        gls_dir = design.build_dir / "gls"
        cells_dir = CELLS_DIR / design.design["tech_type"]

        # Questa reads the ini naming the cell models through its own variable
        env = {"MODELSIM": str(cells_dir / "modelsim.ini")}

        # Catapult's Questa flow records SAIF itself (power add / power report
        # -bsaif) when the file ends in .saif and this is set, so no VCD is written
        if activity == "saif":
            env["MSIM_NATIVE_SAIF"] = "true"

        target_dir = os.path.relpath(gls_dir.resolve(), solution_dir(design, kernel).resolve())
        passed = run_questa(
            self, design, kernel, makefile, log_path, env=env,
            reset=lambda: empty_dir(gls_dir),
            TARGET=target_dir,
            STAGE="gate", # The gate stage reads the netlist rather than the RTL, and an
            RTLTOOL="", # blank because we already ran Design Compiler
            ADDED_VLOGLIBS=cells_dir / CELL_LIB,
            SIMLIBS_V="", # blank because gate level netlist doesn't need designware simulation models
            CCS_VCD_FILE=activity_path(design, activity).resolve(),
            # The hls step sets these only when it runs the C++ test
            INVOKE_ARGS=f"{(design.build_dir / SAMPLES_PATH).resolve()} "
                        f"{(design.build_dir / GOLDENS_PATH.with_name('outputs_gls.csv')).resolve()}",
        )

        # Catapult's fixup drops the (DIVIDER /) line, which PrimePower then
        # fails to read. The raw Questa file it keeps as .old reads cleanly.
        raw = gls_dir / "gate.saif.old"
        if activity == "saif" and raw.exists():
            os.replace(raw, gls_dir / "gate.saif")
        return passed

    def run(self, design, kernel, run_inst):
        design_name = design.build_dir.name
        start_time = time.time()

        archive_run(design.build_dir, dirs=("gls",))
        (design.build_dir / "gls").mkdir(parents=True, exist_ok=True)

        # Generate the makefile that will be used to run the simulation
        # This uses Catapult's makefile, and builds a new gls.mk wrapper makefile
        makefile, combinational = gen_gls_makefile(design, kernel)
        logging.info(
            f"Running QuestaSim GLS for {design_name} "
            f"({'combinational' if combinational else 'sequential'})"
        )

        log_path = design.build_dir / "logs" / "gls.tessera.log"
        passed = self.run_sim(makefile, design, kernel, log_path, self.activity)
        activity = activity_path(design, self.activity)
        if passed and not activity.exists():
            logging.error(f"GLS passed for {design_name} but wrote no {activity}")
            passed = False
        return log_elapsed(self.name, design_name, 0 if passed else 1, start_time)
