"""
What the rtl and gls steps share: both run the SCVerify makefile
Catapult writes during hls, so neither needs a Catapult license
"""
import yaml

from tessera.const import SAMPLES_PATH
from tessera.helpers.proc import TIMEOUT_EXIT
from tessera.models.config import RunConfig
from tessera.models.sram import vlog_defines
from tessera.steps.questa.libs import questa_env

# SCVerify's deadlock check does not trip when an RTL never raises its output
# triosy, so the simulated time is capped at this many cycles per sample
MAX_CYCLES_PER_SAMPLE = 10000


def sim_passed(code, log_path):
    """
    SCVerify exits 0 even when the simulation fails, so the log tells.
    A run that timed out or was killed fails, whatever it printed.
    """
    if code < 0 or code == TIMEOUT_EXIT:
        return False
    return "Simulation PASSED" in log_path.read_text(errors="replace")


def solution_dir(design, kernel):
    return design.build_dir / "Catapult" / f"{kernel.name}.v1"


def scverify_makefile(design, kernel):
    "The makefile that simulates the HLS RTL against the testbench"
    makefile = solution_dir(design, kernel) / "scverify" / "Verify_rtl_v_msim.mk"
    if not makefile.exists():
        raise Exception(f"No SCVerify makefile at {makefile}, run hls first")
    return makefile


def run_questa(step, design, kernel, makefile, log_path, env=None, reset=None, **make_vars):
    """
    Run the makefile's sim target in Questa, and return whether it passed.
    make_vars override the makefile's own, e.g. ADDED_VLOGLIBS or VLOG_DEFS.
    """
    samples = design.build_dir / SAMPLES_PATH
    cycles = MAX_CYCLES_PER_SAMPLE * len(samples.read_text().splitlines())
    max_ns = {"SCVerify_MAX_SIM_TIME": str(round(cycles * design.design["period"]))}

    # SRAM Verilog sim models fail internal timing checks without their defines
    manifest_path = design.build_dir / "package" / "manifest.yaml"
    if manifest_path.exists() and (yaml.safe_load(manifest_path.read_text()) or {}).get("sram_macros"):
        defs = vlog_defines(RunConfig.load().tech[design.design["tech_type"]])
        if defs:
            make_vars.setdefault("VLOG_DEFS", " ".join(defs))

    code = step.run_tool(
        design,
        ["make", "-f", str(makefile.resolve()), "SIMTOOL=msim",
         *(f"{name}={value}" for name, value in make_vars.items()), "sim"],
        log_path,
        cwd=solution_dir(design, kernel),
        env={**questa_env()[1], **max_ns, **(env or {})},
        passed=sim_passed,
        reset=reset,
    )
    return sim_passed(code, log_path)
