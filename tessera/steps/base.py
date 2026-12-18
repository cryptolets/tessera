import logging
import random
import shutil
import signal

from tessera.helpers.license import license_error
from tessera.helpers.proc import TIMEOUT_EXIT, run_with_timeout, stopping
from tessera.models.config import RunConfig
from tessera.status import read_status, write_status

# Longest wait between license retries
LICENSE_RETRY_MAX_S = 900


def empty_dir(path):
    shutil.rmtree(path, ignore_errors=True)
    path.mkdir(parents=True)


class Step:
    """
    One step of the pipeline, run over a kernel's designs.
    """
    name = ""

    # The checkpoints --from and --to can name. Most steps are one checkpoint
    # named after the step itself; Catapult owns several.
    stages = ()

    # The license the tool checks out, so the pool is capped by what is free
    license = None

    # Catapult holds one thread per process, the rest take what they are given
    multi_threaded = True

    def __init__(self):
        self.stages = list(self.stages) or [self.name]
        self.prev = None # the step before this one, set by the pipeline
        # build_dir -> (exit code, log path) of the last tool run, for the run record
        self.tool_runs = {}

    def licenses_per_job(self, run_inst):
        "Licenses one job checks out, per feature; a feature left out takes 1"
        return {}

    def run_tool(self, design, cmd, log_path, cwd, env=None, passed=None, reset=None):
        """
        Run the step's tool with its timeout, and return its exit code.
        A failure whose log reads as a license error is retried after a
        backoff, with reset() clearing what the failed run left first.
        passed(code, log_path) says whether a run passed, by default an exit
        code of 0.
        """
        passed = passed or (lambda code, _: code == 0)
        conf = RunConfig.load()
        label = f"{self.name} for {design.build_dir.name}"
        log_path.parent.mkdir(parents=True, exist_ok=True)

        for attempt in range(conf.license_retries + 1):
            with log_path.open("w") as log:
                code = run_with_timeout(cmd, log, cwd=cwd, env=env, label=label,
                                        timeout_min=conf.timeouts_min.get(self.name))
            self.tool_runs[design.build_dir] = (code, log_path)
            # A timeout or a kill is final, whatever the log says
            if code == TIMEOUT_EXIT or code < 0 or passed(code, log_path):
                return code

            error = license_error(log_path.read_text(errors="replace"))
            if not error:
                return code
            if attempt == conf.license_retries:
                logging.error(f"[LICENSE] {label} failed, no license after "
                              f"{attempt} retries: {error}")
                return code or 1

            # Jitter so workers that failed together do not retry together
            delay = min(conf.license_retry_s * 2 ** attempt, LICENSE_RETRY_MAX_S)
            delay *= random.uniform(0.5, 1.5)
            logging.warning(f"[LICENSE] {label}: {error}. Retry "
                            f"{attempt + 1}/{conf.license_retries} in {delay:.0f} s")
            if stopping(delay):
                return -signal.SIGTERM
            # Start over in place, so a retry leaves nothing in prior/
            if reset:
                reset()

    def record(self, design, ok, kernel, run_inst):
        "Write the step's stage values for a design it ran"
        write_status(design.build_dir, **{self.name: bool(ok)})

    def is_done(self, design):
        "Whether the step passed for a design, so --resume and a parent can reuse it"
        return read_status(design.build_dir).get(self.name) is True

    def ready(self, design):
        "Whether the step before this one left what this one reads"
        return self.prev is None or self.prev.is_done(design)

    def clear(self, design):
        "Clear status first so an interruption cannot leave a stale pass."
        from tessera.steps import PIPELINE
        steps = PIPELINE[PIPELINE.index(self):]
        write_status(design.build_dir, **dict.fromkeys(s for step in steps for s in step.stages))
        for step in steps:
            step.clear_outputs(design)

    def clear_outputs(self, design):
        "Hook to remove the results a step adds to the package, e.g. its metrics"
        pass

    def setup(self, kernel, designs, run_inst):
        "Hook for once-per-kernel work, e.g. generating the kernel tcl"
        pass

    def designs(self, designs, kernel, run_inst):
        "Return ready designs, blocked designs and the number of reused designs."
        # A pinned design is a finished package with no tool projects to rerun
        reused = sum(self.is_done(d) for d in designs if d.pinned)
        designs = [d for d in designs if not d.pinned]

        # The requested kernel is always rebuilt, since that is the request,
        # unless --resume asks to redo only what did not finish.
        # A dependency is reused when this step already ran for it.
        if kernel.name != run_inst.target or run_inst.resume:
            todo = [d for d in designs if not self.is_done(d)]
            if len(todo) < len(designs):
                logging.info(f"{kernel.name}: {len(designs) - len(todo)} of "
                             f"{len(designs)} designs already built")
            reused += len(designs) - len(todo)
            designs = todo

        ready, blocked = [], []
        for design in designs:
            if self.ready(design):
                ready.append(design)
            else:
                blocked.append(design)
        if blocked:
            logging.error(f"{kernel.name}: {len(blocked)} designs cannot run {self.name}, "
                          f"as {self.prev.name} did not pass for them")
        return ready, blocked, reused

    def select(self, designs, kernel, run_inst):
        "Hook to narrow the designs, e.g. to a pareto front"
        return designs

    def run(self, design, kernel, run_inst):
        "Run the step for one design, and return whether it passed"
        raise NotImplementedError

    def run_wrapper(self, design, kernel, run_inst):
        "A design that errors fails on its own, rather than ending the run"
        # An old result must never stand for the output of this run
        self.clear(design)
        try:
            return self.run(design, kernel, run_inst)
        except Exception:
            logging.exception(f"{self.name} FAILED for {design.build_dir.name}")
            return False
