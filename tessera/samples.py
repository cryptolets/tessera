"Generate samples for a kernel"
import csv
import random
import importlib.util
from pathlib import Path

from tessera.const import GOLDENS_PATH, SAMPLES_PATH, TEST_SEED_PATH
from tessera.models.ports import fixed_member

# Set from the sweep's test_seed before each gen_samples runs, so no kernel passes it
_test_seed = 42

def get_rng():
    return random.Random(_test_seed)


def stored_test_seed(design):
    """
    The test_seed of the design's vectors. Builds from before test_seed existed used 42.
    """
    path = design.build_dir / TEST_SEED_PATH
    return int(path.read_text()) if path.exists() else 42


def _write_csv(path, header, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(header)
        w.writerows(rows)


def write_csvs(samples, goldens, design_build_dir):
    samples_header = [f"i{i}" for i in range(len(samples[0]))]
    goldens_header = [f"o{i}" for i in range(len(goldens[0]))]
    _write_csv(design_build_dir / SAMPLES_PATH, samples_header, samples)
    _write_csv(design_build_dir / GOLDENS_PATH, goldens_header, goldens)


def write_test_samples(design, kernel, run_inst):
    "Calls the gen_samples module for the given kernel"
    # Load by file path: the installed tessera command does not put the repo root,
    # and so the kernels folder, on the import path
    spec = importlib.util.spec_from_file_location(
        f"{kernel.path.name}_gen_samples", kernel.path / "gen_samples.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    global _test_seed
    _test_seed = run_inst.sweep_flags["test_seed"]
    mod.generate(design, run_inst.sweep_flags)
    # gen reads it back, so a run with another seed makes new vectors
    (design.build_dir / TEST_SEED_PATH).write_text(f"{_test_seed}\n")


def get_fields(design):
    "The design's fields in FIELDS order, or its one field"
    return list(design.design.get("fields") or [design.design["field"]])


# field picks one of a design's fields; it defaults to the design's own field
def get_q(design, field=None):
    field = field or design.design["field"]
    return int(design.structs[field]["q"]["val"], 16)


def get_rc(design, field=None):
    field = field or design.design["field"]
    const = fixed_member("rc", design.design)
    return int(design.structs[field][const]["val"], 16)


def get_coef(design, name, field=None):
    "A curve coefficient (a, d, k or b3), in the form the design multiplies by"
    field = field or design.design["field"]
    const = fixed_member(name, design.design)
    return int(design.structs[field][const]["val"], 16)


def get_cmul_const(design):
    struct = design.get_param_struct("cmul_const")
    return struct["w"], int(struct["val"], 16)