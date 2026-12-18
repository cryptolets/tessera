import threading
import logging
import signal
import sys
import time
from itertools import groupby
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor

from tessera.models.config import RunConfig

from tessera.models.sweep import SweepConfig
from tessera.models.run import Run
from tessera.helpers.license import get_license_info
from tessera.helpers.memory import watch_memory
from tessera.helpers.proc import kill_all
from tessera.samples import stored_test_seed
from tessera.status import read_status, write_status
from tessera.sweep import flatten_sweep
from tessera.schedule import get_schedule
from tessera.const import BUILD_DIR, FLATTENED_SWEEP_FILE, ROOT_DIR
from tessera.steps import PIPELINE, STAGES, has_stage

LICENSE_WAIT_S = 300
LICENSE_POLL_S = 60


def wait_for_license(step, run):
    """
    How many of the step's jobs the free licenses fit, checking again while
    not one fits; 0 if none freed up. 1 if lmstat never answered, so a run
    goes on and a license failure is retried by the step.
    """
    per_job = step.licenses_per_job(run)
    answered = False
    for waited in range(0, LICENSE_WAIT_S + 1, LICENSE_POLL_S):
        if waited:
            time.sleep(LICENSE_POLL_S)
        info = get_license_info(step.license, per_job)
        if info is None:
            continue
        answered = True
        logging.info(f"{info['available']} {step.name} licenses available ({info['feature']}, "
                     f"{info['per_job']} per job), enough for {info['jobs']} jobs")
        if info['jobs']:
            return info['jobs']
    if not answered:
        logging.warning(f"Could not read {step.name} licenses, using 1 worker")
        return 1
    return 0


def clear_stale_parent(design, steps):
    "A parent links child RTL at generation and uses later results at the corresponding step."
    failed = set()
    for children in design.deps.values():
        for child in children.values():
            if not child.pinned:
                status = read_status(child.build_dir)
                failed.update(stage for stage, ok in status.items() if ok is False)
    if not failed or not any(read_status(design.build_dir).values()):
        return
    if failed.intersection(("cpp", "hls", "rtl")):
        failed.add("gen")
    for step in steps:
        if failed.intersection(step.stages):
            logging.warning(f"{design.build_dir.name}: a child failed, clearing results from {step.name}")
            step.clear(design)
            break


def run_step(step, designs, kernel, run):
    "Pool one step over a kernel's designs, and return the ones that failed"

    # If a step doesn't support multi-threading it uses 1 thread per worker
    # Instead of hogging multiple threads per worker.
    workers = max(1, run.workers if step.multi_threaded else run.threads)

    if step.license and designs:
        available = wait_for_license(step, run)
        if not available:
            logging.error(f"No {step.name} license after {LICENSE_WAIT_S // 60} min, "
                          f"skipping {len(designs)} designs. Rerun with --resume.")
            return designs
        if available < workers:
            logging.warning(f"Not enough {step.name} licenses available, "
                            f"using {available} workers")
        workers = min(workers, available)

    logging.info(f"Running {step.name} for {kernel.name}")
    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(lambda d: step.run_wrapper(d, kernel, run), designs))

    for design, ok in zip(designs, results):
        step.record(design, ok, kernel, run)

    # A worker that stops early reports nothing, so it did not pass
    passed, total = sum(bool(r) for r in results), len(results)
    if total:
        logging.info(f"{step.name} Success Rate: {rate(passed, total)}")
    return [d for d, ok in zip(designs, results) if not ok]


def rate(passed, total):
    return f"{passed}/{total} ({100 * passed / total:.0f}%)"


def stop_on_signal(signum, frame):
    "Kill every tool, which runs in its own process group, then exit"
    logging.error(f"Got {signal.Signals(signum).name}, stopping every tool")
    kill_all()
    sys.exit(128 + signum)


def run(kernel, threads, threads_per_process, sweep, frm, to, only, resume=False,
        designs=None, *, record):
    "Build the sweep, adding each step's counts and failed designs to record"
    record.update(steps=[], failed=[])
    logging.info(f"Running Tessera")
    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, stop_on_signal)

    kernel_build_dir = Path(BUILD_DIR, kernel)
    flattened_sweep_path = kernel_build_dir / FLATTENED_SWEEP_FILE

    # One stage names both ends of the range
    if only: frm = to = only
    kernel_build_dir.mkdir(parents=True, exist_ok=True)

    # The flags are settings, so they always come from the sweep file. Only
    # the designs are stored, since a rerun has to match what was built.
    sweep_conf = SweepConfig.load(sweep)
    sweep_conf_map = sweep_conf.model_dump()
    sweep_flags = sweep_conf_map['flags']
    record["flags"] = sweep_flags
    fpga_run = sweep_conf.is_fpga_run()

    if fpga_run:
        if sweep_flags["bb_syn_metrics"]:
            raise ValueError("FPGA does not support bb_syn_metrics=true. Set bb_syn_metrics=false.")
        if has_stage("gls", frm, to) or has_stage("pwr", frm, to):
            raise ValueError("FPGA does not support gls/pwr stages in this flow.")
        if has_stage("syn", frm, to) and not has_stage("hls", frm, to):
            raise ValueError("FPGA syn runs inside Catapult hls; use --from gen/cpp/hls.")

    # Flatten the sweep, and reuse stored flattened sweep if
    # the generate (first) stage is skipped
    flattened_sweep = flatten_sweep(
        sweep_conf.sweeps(),
        flattened_sweep_path,
        reuse=frm != STAGES[0]
    )

    num_workers = threads // threads_per_process
    logging.info(f"Running {len(flattened_sweep)} designs for {kernel}")
    logging.info(f"{num_workers} workers, {threads_per_process} threads each, "
                 f"{threads} total")

    logging.info(f"Flattened sweep designs:")
    for i, design in enumerate(flattened_sweep, 1):
        logging.debug(f"  [{i}/{len(flattened_sweep)}] {design.get_name()}")

    # automatic dependency resolution and scheduling
    schedule = get_schedule(kernel, flattened_sweep, sweep_flags, hashes=designs)
    if to == "cpp" and schedule[-1][0].stub_only:
        logging.error(f"{kernel} has rtl_org and no C++ model, so it has no cpp stage")
        return False
    if designs:
        logging.info(f"Building {len(schedule[-1][1])} of {len(flattened_sweep)} designs "
                     f"of {kernel} (--designs)")

    # A C++ test runs the children's C++, so it needs neither their builds
    # nor the blackbox headers that stand in for them. A run that starts
    # after HLS, such as --only syn, still links the children it built.
    cpp_only = STAGES.index(to) < STAGES.index("hls")
    inlined = []
    if cpp_only:
        schedule = [(k, ds) for k, ds in schedule if k.name == kernel]
        inlined = [d for d in schedule[0][1] if d.uses_blackboxes]
        for design in inlined:
            design.uses_blackboxes = False
            
    # Only gen makes test vectors. A new test_seed redoes gen, which starts the design
    # dir clean, so later steps redo too. A run that skips gen cannot use the new seed.
    seed = sweep_flags["test_seed"]
    stale = [d for _, ds in schedule for d in ds if not d.pinned and stored_test_seed(d) != seed]
    if stale and has_stage("gen", frm, to):
        for design in stale:
            write_status(design.build_dir, gen=None)
    elif stale and any(has_stage(s, frm, to) for s in ("cpp", "rtl", "gls", "pwr")):
        raise ValueError(f"{stale[0].build_dir.name}: the test vectors use test_seed "
                         f"{stored_test_seed(stale[0])}, but the sweep sets {seed}. "
                         f"Run again with --from gen")

    if len(schedule) > 1:
        logging.info("Parent kernel requires resolving the following dependencies in order:")
        for cur_kernel, cur_designs in schedule:
            logging.info(f"  {cur_kernel.name}: {len(cur_designs)} designs")

    run_inst = Run(
        target=kernel,
        is_fpga_run=fpga_run,
        threads=threads,
        threads_per_process=threads_per_process,
        workers=num_workers,
        sweep_flags=sweep_flags,
        frm=frm,
        to=to,
        root_dir=ROOT_DIR,
        resume=resume,
    )

    # Warn if HLS RTL verification is skipped when HLS was generated
    if has_stage("hls", frm, to) and not has_stage("rtl", frm, to):
        logging.warning("SKIPPING RTL Verification")

    # The C++ test is embedded in the Catapult run, so it cannot run without HLS
    if has_stage("cpp", frm, to) and not has_stage("hls", frm, to):
        logging.warning("cpp cannot be run without HLS flow")

    # An unblackboxed design can grow until the machine has nothing left
    stop = threading.Event()
    threading.Thread(target=watch_memory, daemon=True,
                     args=(stop, RunConfig.load().min_free_gb)).start()

    steps_to_run = [step for step in PIPELINE if has_stage(step.stages[0], "gen", to)]
    if fpga_run:
        logging.info("FPGA flow: using Catapult-embedded Vivado; skipping standalone syn/gls/pwr steps.")
        steps_to_run = [step for step in steps_to_run if step.name not in ("syn", "gls", "pwr")]

    for cur_kernel, cur_designs in schedule:
        for design in cur_designs:
            clear_stale_parent(design, steps_to_run)

        for step in steps_to_run:
            # Later steps inherit the selection even when --from skips synthesis.
            cur_designs = step.select(cur_designs, cur_kernel, run_inst)
            if not any(has_stage(s, frm, to) for s in step.stages):
                continue
            step.setup(cur_kernel, cur_designs, run_inst)
            designs, blocked, reused = step.designs(cur_designs, cur_kernel, run_inst)
            failed = run_step(step, designs, cur_kernel, run_inst)
            record["steps"].append({
                "kernel": cur_kernel.name, "step": step.name,
                "passed": len(designs) - len(failed), "failed": len(failed),
                "blocked": len(blocked), "reused": reused,
            })
            for design in failed:
                code, log = step.tool_runs.get(design.build_dir, (None, None))
                record["failed"].append({
                    "kernel": cur_kernel.name, "design": design.build_dir.name,
                    "step": step.name, "exit_code": code, "log": log and str(log),
                })
            for design in blocked:
                record["failed"].append({
                    "kernel": cur_kernel.name, "design": design.build_dir.name,
                    "step": step.name, "blocked_by": step.prev.name,
                })

    stop.set()

    # Generated without the blackbox headers, so a later run must generate again
    for design in inlined:
        write_status(design.build_dir, gen=None)

    # Kernels in build order, steps in pipeline order, as they ran
    logging.info("Summary:")
    for name, rows in groupby(record["steps"], key=lambda row: row["kernel"]):
        logging.info(f"  {name}:")
        for row in rows:
            total = row["passed"] + row["failed"] + row["blocked"]
            line = rate(row["passed"], total) if total else "no designs"
            if row["blocked"]:
                line += f", {row['blocked']} blocked"
            logging.info(f"    {row['step']}: {line}")

    return not record["failed"]
