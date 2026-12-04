import logging
import os
import time

from tessera.models.config import RunConfig
from tessera.steps.base import Step, empty_dir
from tessera.steps.questagls.libs import CELL_LIB, build_cells, questa_env
from tessera.const import CELLS_DIR
from tessera.steps.questagls.codegen import gen_gls_makefile
from tessera.steps.catapult.package import update_manifest
from tessera.helpers.archive import archive_run
from tessera.helpers.others import log_elapsed
from tessera.helpers.proc import TIMEOUT_EXIT


def sim_passed(code, log_path):
    """
    SCVerify exits 0 even when the simulation fails, so the log tells.
    A run that timed out or was killed fails, whatever it printed.
    """
    if code < 0 or code == TIMEOUT_EXIT:
        return False
    return "Simulation PASSED" in log_path.read_text(errors="replace")


def activity_path(design, mode):
    "The activity file gls writes and pwr reads, for the sweep's power_activity"
    return design.build_dir / "gls" / f"gate.{mode}"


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
        questa, env = questa_env()
        env["MODELSIM"] = str(cells_dir / "modelsim.ini")

        # Catapult's Questa flow records SAIF itself (power add / power report
        # -bsaif) when the file ends in .saif and this is set, so no VCD is written
        if activity == "saif":
            env["MSIM_NATIVE_SAIF"] = "true"

        solution_dir = design.build_dir / "Catapult" / f"{kernel.name}.v1"
        target_dir = os.path.relpath(gls_dir.resolve(), solution_dir.resolve())

        code = self.run_tool(
            design,
            ["make", "-f", str(makefile.resolve()), "SIMTOOL=msim",
             f"TARGET={target_dir}",
             "STAGE=gate", # The gate stage reads the netlist rather than the RTL, and an
             "RTLTOOL=", # blank because we already ran Design Compiler
             f"ADDED_VLOGLIBS={cells_dir / CELL_LIB}",
             "SIMLIBS_V=", # blank because gate level netlist doesn't need designware simulation models
             f"CCS_VCD_FILE={activity_path(design, activity).resolve()}", "sim"],
            log_path,
            cwd=solution_dir,
            env=env,
            passed=sim_passed,
            reset=lambda: empty_dir(gls_dir),
        )

        # Catapult's fixup drops the (DIVIDER /) line, which PrimePower then
        # fails to read. The raw Questa file it keeps as .old reads cleanly.
        raw = gls_dir / "gate.saif.old"
        if activity == "saif" and raw.exists():
            os.replace(raw, gls_dir / "gate.saif")
        return code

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
        code = self.run_sim(makefile, design, kernel, log_path, self.activity)

        passed = sim_passed(code, log_path)
        activity = activity_path(design, self.activity)
        if passed and not activity.exists():
            logging.error(f"GLS passed for {design_name} but wrote no {activity}")
            passed = False
        update_manifest(design, gls=passed)
        return log_elapsed(self.name, design_name, 0 if passed else 1, start_time)
