"""
Measure power with PrimePower, from the activity recorded in GLS.
"""
import yaml
from pathlib import Path

from tessera.models.config import RunConfig
from tessera.models.sram import macro_files
from tessera.templating import render
from tessera.steps.questa.gls import activity_path

def gen_power_tcl(design, kernel, run_inst):
    """
    Write the PrimePower tcl script
    """
    mode = run_inst.sweep_flags["power_activity"]
    activity = activity_path(design, mode)
    if not activity.exists():
        raise Exception(f"No {activity} for power_activity: {mode}. "
                        f"Rerun gls with this power_activity.")

    tech = RunConfig.load().tech[design.design["tech_type"]]

    package_dir = design.build_dir / "package"
    manifest = yaml.safe_load((package_dir / "manifest.yaml").read_text())
    sdc = package_dir / "syn" / f"{kernel.name}_gate.sdc"

    power_dir = design.build_dir / "power"
    power_dir.mkdir(parents=True, exist_ok=True)
    render(
        "power.tcl.j2",
        design.build_dir / "power.tcl",
        module=manifest["module"],
        netlist=str((package_dir / "syn" / f"{kernel.name}_gate.v").resolve()),
        sdc=str(sdc.resolve()),
        mode=mode,
        activity=str(activity.resolve()),
        dut_path=manifest["dut_path"],
        clock=None if manifest["combinational"] else "clk",
        target_library=str(Path(tech.lib_db).expanduser()),
        sram_dbs=macro_files(design.design["tech_type"], manifest, "db"),
        max_cores=run_inst.threads_per_process,
    )
