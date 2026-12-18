import logging
import time

from tessera.const import DWARE_DIR, GOLDENS_PATH, SAMPLES_PATH
from tessera.models.config import RunConfig
from tessera.steps.base import Step
from tessera.steps.questa.sim import run_questa, scverify_makefile
from tessera.steps.questa.libs import DWARE_LIBS, build_dware
from tessera.helpers.others import log_elapsed

OUTPUTS_PATH = GOLDENS_PATH.with_name("outputs_rtl.csv")


class QuestaSimRTL(Step):
    """
    RTL simulation: run the kernel's testbench against the HLS RTL in Questa.

    The RTL passes only when Questa reports a pass and its outputs equal the
    goldens, so a testbench that compares nothing cannot pass.
    """
    name = "rtl"

    def setup(self, kernel, designs, run_inst):
        # A blackboxed child's RTL names DesignWare parts Catapult did not map
        # itself, so the parent's simulation needs their models compiled once
        if kernel.blackbox:
            logging.info("Compiling the DesignWare sim models")
            conf = RunConfig.load()
            DWARE_DIR.mkdir(parents=True, exist_ok=True)
            with (DWARE_DIR / "dware.log").open("a") as log:
                build_dware(conf.tools["dc"], conf.tools["catapult"], conf.tools["questa"], log)

    def run(self, design, kernel, run_inst):
        design_name = design.build_dir.name
        start_time = time.time()
        logging.info(f"Running QuestaSim RTL for {design_name}")

        outputs = design.build_dir / OUTPUTS_PATH
        outputs.unlink(missing_ok=True)
        make_vars = {"INVOKE_ARGS": f"{(design.build_dir / SAMPLES_PATH).resolve()} {outputs.resolve()}"}
        if design.uses_blackboxes:
            make_vars["ADDED_VLOGLIBS"] = " ".join(str(DWARE_DIR / lib) for lib in DWARE_LIBS)

        log_path = design.build_dir / "logs" / "rtl.tessera.log"
        passed = run_questa(self, design, kernel, scverify_makefile(design, kernel),
                            log_path, **make_vars)

        goldens = design.build_dir / GOLDENS_PATH
        if passed and not (outputs.exists() and outputs.read_bytes() == goldens.read_bytes()):
            logging.error(f"RTL outputs of {design_name} differ from goldens, "
                          f"see diff {goldens} {outputs}")
            passed = False
        return log_elapsed(self.name, design_name, 0 if passed else 1, start_time)
