"""
What the rtl and gls steps share: both run the SCVerify makefile
Catapult writes during hls, so neither needs a Catapult license
"""
from tessera.helpers.proc import TIMEOUT_EXIT
from tessera.steps.questa.libs import questa_env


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
    code = step.run_tool(
        design,
        ["make", "-f", str(makefile.resolve()), "SIMTOOL=msim",
         *(f"{name}={value}" for name, value in make_vars.items()), "sim"],
        log_path,
        cwd=solution_dir(design, kernel),
        env={**questa_env()[1], **(env or {})},
        passed=sim_passed,
        reset=reset,
    )
    return sim_passed(code, log_path)
