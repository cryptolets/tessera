import logging
import os
import shutil
import time
from pathlib import Path

from tessera.const import GOLDENS_PATH
from tessera.status import write_status
from tessera.steps.base import Step
from tessera.helpers.archive import archive_run
from tessera.helpers.others import log_elapsed
from tessera.steps.catapult.comb import COMB_CHK_EXIT, is_combinational, mark_combinational
from tessera.steps.catapult.package import write_package
from tessera.steps.catapult.swap import swap_rtl_org
from tessera.steps.gen.codegen import gen_catapult_design_tcl, gen_kernel_top


class CatapultHLS(Step):
    """
    High level synthesis with Catapult HLS Ultra, C++ to RTL

    A design that schedules in one cycle can be built as a combinational CCORE: 
    Doing so reduces the latency. combinational CCOREs don't have a top level wrapper.
    Therefore, throughout the framework combinational designs are accounted for differently.
    """
    name = "hls"
    stages = ("cpp", "hls")
    license = "catapult_ultra"
    multi_threaded = False

    def clear_outputs(self, design):
        # Later steps read the fixed Catapult/ path, and a project left there
        # makes Catapult build in Catapult_N instead, so all projects go too
        projects = [p.name for p in design.build_dir.glob("Catapult_*")]
        archive_run(design.build_dir, dirs=("Catapult", *projects, "package", "dc"))

    def record(self, design, ok, kernel, run_inst):
        """
        The C++ test exits Catapult on a mismatch, so the output it left says
        whether cpp failed. A missing output means its simulation did not finish.
        """
        flags = self.flags(run_inst, kernel)
        stages = {}
        if flags["test_cpp"]:
            output = self.cpp_output(design)
            goldens = (design.build_dir / GOLDENS_PATH).read_bytes()
            stages["cpp"] = output.exists() and output.read_bytes() == goldens
        if stages.get("cpp") is not False and not flags["test_cpp_only"]:
            # Only a run that passed every check writes the package
            stages["hls"] = bool(ok)
        write_status(design.build_dir, **stages)

    @staticmethod
    def cpp_output(design):
        "What the C++ test wrote, which verify.tcl compares with the goldens"
        return design.build_dir / GOLDENS_PATH.with_name("outputs_cpp.csv")

    @staticmethod
    def flags(run_inst, kernel):
        "What the kernel tcl reads, which the range decides rather than the sweep"
        from tessera.steps import has_stage
        return {
            "threads_per_process": run_inst.threads_per_process,
            # The test runs inside catapult and is cheap, so a range that
            # synthesizes always includes it. A stub has no C++ to test.
            "test_cpp": has_stage("cpp", "gen", run_inst.to) and not kernel.stub_only,
            # Stopping at cpp leaves catapult nothing to do after the test
            "test_cpp_only": run_inst.to == "cpp",
            # FPGA "syn" is Vivado inside Catapult. Run it only for the target.
            "run_vivado": run_inst.is_fpga_run
                          and has_stage("syn", run_inst.frm, run_inst.to)
                          and kernel.name == run_inst.target,
        }

    def run_catapult(self, design, kernel_build_dir, flags):
        def reset():
            # A new project would take the next free name, not Catapult
            for name in ("Catapult", "Catapult.ccs"):
                shutil.rmtree(design.build_dir / name, ignore_errors=True)

        env = os.environ.copy()
        for name, value in flags.items():
            env[f"TESSERA_{name.upper()}"] = str(int(value))

        return self.run_tool(
            design,
            ["catapult", "-shell", "-file", str(Path(kernel_build_dir, 'kernel.tcl').resolve())],
            design.build_dir / "logs" / "catapult.tessera.log",
            cwd=design.build_dir, env=env,
            # The first of two passes exits COMB_CHK_EXIT to ask for the second
            passed=lambda code, _: code in (0, COMB_CHK_EXIT),
            reset=reset,
        )

    def run(self, design, kernel, run_inst):
        design_name = design.build_dir.name
        start_time = time.time()
        logging.info(f"Running Catapult for {design_name}")
        flags = self.flags(run_inst, kernel)
        if flags["run_vivado"]:
            logging.info(f"Running Vivado FPGA for {design_name} after")
        # An output from an old run must not stand for this one
        self.cpp_output(design).unlink(missing_ok=True)

        # gen clears the mark, so a mark left here means design.tcl is already
        # combinational and a rerun from hls must keep it
        if kernel.config.force_combinational or is_combinational(design.build_dir):
            combinational = True
        else:
            # First Catapult run
            return_code = self.run_catapult(design, kernel.build_dir, flags)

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
            return_code = self.run_catapult(design, kernel.build_dir, flags)

        # A parent blackboxes the design through its package, so only a
        # successful run leaves one
        if return_code == 0 and not flags["test_cpp_only"]:
            try:
                if kernel.config.rtl_org:
                    swap_rtl_org(design, kernel, combinational)
                write_package(design, kernel, combinational)
            except ValueError as e:
                logging.error(e)
                return_code = 1

        return log_elapsed(self.name, design_name, return_code, start_time)
