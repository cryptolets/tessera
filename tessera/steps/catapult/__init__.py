import logging
import shutil
import time
from pathlib import Path

from tessera.const import DWARE_DIR, GOLDENS_PATH
from tessera.models.config import RunConfig
from tessera.status import write_status
from tessera.steps.base import Step
from tessera.steps.questagls.libs import build_dware
from tessera.helpers.archive import archive_run
from tessera.helpers.others import log_elapsed
from tessera.steps.catapult.comb import COMB_CHK_EXIT, mark_combinational
from tessera.steps.catapult.package import write_package
from tessera.steps.gen.codegen import gen_catapult_design_tcl, gen_kernel_top


class CatapultHLS(Step):
    """
    High level synthesis with Catapult HLS Ultra, C++ to RTL

    A design that schedules in one cycle can be built as a combinational CCORE: 
    Doing so reduces the latency. combinational CCOREs don't have a top level wrapper.
    Therefore, throughout the framework combinational designs are accounted for differently.
    """
    name = "hls"
    stages = ("cpp", "hls", "rtl")
    license = "catapult_ultra"
    multi_threaded = False

    def record(self, design, ok, kernel, run_inst):
        """
        Every check exits Catapult on a mismatch, so the outputs it left say
        which stage failed. A missing output means its simulation did not finish.
        """
        flags = self.flags(run_inst, kernel)
        goldens = (design.build_dir / GOLDENS_PATH).read_bytes()
        def matches(output):
            return output.exists() and output.read_bytes() == goldens

        stages = {}
        if flags["test_cpp"]:
            stages["cpp"] = matches(self.output(design, "cpp"))
        if stages.get("cpp") is not False and not flags["test_cpp_only"]:
            # Only a run that passed every check writes the package
            stages["hls"] = bool(ok)
            rtl = self.output(design, "rtl")
            if flags["verify_rtl"] and (ok or rtl.exists()):
                stages["rtl"] = matches(rtl)
        write_status(design.build_dir, **stages)

    @staticmethod
    def output(design, sim):
        "What the C++ or RTL simulation wrote, which verify.tcl compares with the goldens"
        return design.build_dir / GOLDENS_PATH.with_name(f"outputs_{sim}.csv")

    def setup(self, kernel, designs, run_inst):
        # A blackboxed child's RTL names DesignWare parts Catapult did not map
        # itself, so its RTL verify needs their models compiled once
        if kernel.blackbox:
            logging.info(f"Compiling the DesignWare sim models")
            conf = RunConfig.load()
            log_path = DWARE_DIR / "dware.log"
            DWARE_DIR.mkdir(parents=True, exist_ok=True)
            with log_path.open("a") as log:
                build_dware(conf.tools["dc"], conf.tools["catapult"], conf.tools["questa"], log)

    @staticmethod
    def flags(run_inst, kernel):
        "What the kernel tcl reads, which the range decides rather than the sweep"
        from tessera.steps import has_stage
        return {
            **run_inst.sweep_flags,
            # The test runs inside catapult and is cheap, so a range that
            # synthesizes always includes it
            "test_cpp": has_stage("cpp", "gen", run_inst.to),
            # Stopping at cpp leaves catapult nothing to do after the test
            "test_cpp_only": run_inst.to == "cpp",
            "verify_rtl": has_stage("rtl", run_inst.frm, run_inst.to),
            # FPGA "syn" is Vivado inside Catapult. Run it only for the target.
            "run_vivado": run_inst.is_fpga_run
                          and has_stage("syn", run_inst.frm, run_inst.to)
                          and kernel.name == run_inst.target,
        }

    def run_catapult(self, design, kernel_build_dir):
        def reset():
            # A new project would take the next free name, not Catapult
            for name in ("Catapult", "Catapult.ccs"):
                shutil.rmtree(design.build_dir / name, ignore_errors=True)

        return self.run_tool(
            design,
            ["catapult", "-shell", "-file", str(Path(kernel_build_dir, 'kernel.tcl').resolve())],
            design.build_dir / "logs" / "catapult.tessera.log",
            cwd=design.build_dir,
            # The first of two passes exits COMB_CHK_EXIT to ask for the second
            passed=lambda code, _: code in (0, COMB_CHK_EXIT),
            reset=reset,
        )

    def run(self, design, kernel, run_inst):
        design_name = design.build_dir.name
        start_time = time.time()
        logging.info(f"Running Catapult for {design_name}")
        if self.flags(run_inst, kernel)["run_vivado"]:
            logging.info(f"Running Vivado FPGA for {design_name} after")
        # An output from an old run must not stand for this one
        for sim in ("cpp", "rtl"):
            self.output(design, sim).unlink(missing_ok=True)

        if kernel.config.force_combinational:
            combinational = True
        else:
            # First Catapult run
            return_code = self.run_catapult(design, kernel.build_dir)

            # After the first run, check if the design can be built as a combinational
            # By checking if the latency <= 1 cycle.
            latency_fp = design.build_dir / "Catapult" / "latency.txt"
            combinational = (return_code == COMB_CHK_EXIT and latency_fp.exists()
                             and int(latency_fp.read_text()) <= 1)
            if combinational:
                logging.info(f"{design_name} schedules in one cycle, rebuilding as combinational")
                archive_run(design.build_dir, label="comb_chk_", dirs=("Catapult",))
        mark_combinational(design.build_dir, combinational)

        # Second Catapult run if the design can be built as a combinational
        if combinational:
            gen_kernel_top(design, kernel, combinational=True)
            gen_catapult_design_tcl(design, kernel, combinational=True)
            return_code = self.run_catapult(design, kernel.build_dir)

        # A parent blackboxes the design through its package, so only a
        # successful run leaves one
        if return_code == 0 and not self.flags(run_inst, kernel)["test_cpp_only"]:
            write_package(design, kernel, combinational)

        return log_elapsed(self.name, design_name, return_code, start_time)
