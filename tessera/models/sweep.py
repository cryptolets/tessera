"""
Pydantic models for sweep files.
"""
import itertools
import logging
import re
from typing import Literal, Optional, Union, get_args

import yaml
from pydantic import BaseModel, PositiveInt, model_validator, ConfigDict

from tessera.const import ARB_FIELD, KERNELS_DIR
from tessera.models.common import (load_and_validate_yaml, load_catapult_directives,
                                   load_curves, is_fpga)
from tessera.models.config import RunConfig
from tessera.models.sram import MemorySpec, memory_spec

# The settings deps can give one child kernel, in ns
# use pins a built design (its hash or archive) as the child, so the parent
# does not derive one from its own settings
DEP_SETTINGS = {"period", "io_delay", "use"}

# A deps name is a kernel, or a kernel and a selector that picks the instances
# whose params match, e.g. l0_int_cmul[cmul_output_type=cmul_output_lo]
DEP_NAME = re.compile(r"(\w+)(?:\[([^\]]*)\])?$")
DEP_KEY = re.compile(r"deps\.(\w+(?:\[[^\]]*\])?)\.(\w+)$")


def parse_dep_name(name):
    "A deps name as (kernel, selector params), or None if it is malformed"
    match = DEP_NAME.match(name)
    if not match:
        return None
    kernel, selector = match.groups()
    if selector is None:
        return kernel, {}
    pairs = [p.split("=", 1) for p in selector.split(",")]
    if not all(len(p) == 2 and p[0].strip() and p[1].strip() for p in pairs):
        return None
    params = {k.strip(): v.strip() for k, v in pairs}
    return (kernel, params) if len(params) == len(pairs) else None


def parse_dep_key(key):
    "A flattened deps key as (kernel, selector params, setting)"
    match = DEP_KEY.match(key)
    parsed = parse_dep_name(match.group(1)) if match else None
    if not parsed:
        raise ValueError(f"{key}: not deps.<kernel>.<setting> "
                         f"or deps.<kernel>[<param>=<value>,...].<setting>")
    return (*parsed, match.group(2))


def _check_kernel(block, kernel):
    # Kernel.find, without importing the kernel model, which imports this one
    if not any((level / kernel).is_dir() for level in KERNELS_DIR.iterdir()):
        raise ValueError(f"{block}: unknown kernel '{kernel}'")


def _kernel_yaml(kernel):
    "A kernel's raw kernel.yaml, read without the kernel model to avoid an import cycle"
    path = next(level / kernel / "kernel.yaml" for level in KERNELS_DIR.iterdir()
                if (level / kernel).is_dir())
    return yaml.safe_load(path.read_text()) or {}


def _check_directive_value(key, value, spec):
    # YAML reads an unquoted true as a bool, Catapult wants the word
    value = str(value).lower() if isinstance(value, bool) else value
    if "choices" in spec:
        if str(value) not in spec["choices"]:
            raise ValueError(f"{key}: {value} not in {spec['choices']}")
        return
    kind = {"int": int, "float": (int, float)}[spec["type"]]
    if isinstance(value, bool) or not isinstance(value, kind):
        raise ValueError(f"{key}: {value} is not a {spec['type']}")
    if value < spec.get("min", value) or value > spec.get("max", value):
        raise ValueError(f"{key}: {value} out of range")


class Sweep(BaseModel):
    # A misplaced or misspelled key would otherwise be dropped without a word
    model_config = ConfigDict(extra="forbid")

    bitwidth: list[int]
    tech_type: list[str]
    period: list[float]
    ii: list[int] # initation interval in HLS a.k.a throughput

    # Blackboxed deps are built at period * ratio, so a chain of them fits
    # the parent's clock. Applied again at each level of depth.
    # Helps meet timing constraints of the parent
    dep_period_ratio: Optional[list[float]] = [1]

    # The share of a blackboxed child's period kept for the parent's logic at
    # each child port. Applied again at each level of depth.
    dep_io_ratio: Optional[list[float]] = None

    # The time a parent keeps at each port, in ns. Builds a kernel alone as
    # the child it would be, with the same hash, so a later parent reuses it
    io_delay: Optional[list[float]] = None

    # Exact timing for one blackboxed child kernel, in ns, in place of the
    # ratios above, e.g. {l0_int_cmul: {period: [0.8], io_delay: [0.32]}},
    # or a pinned built design, e.g. {l0_int_cmul: {use: ["<hash>"]}}.
    # A selector sets only the instances whose params match, and wins over
    # the kernel-wide entry, e.g.
    # {"l0_int_cmul[cmul_output_type=cmul_output_lo]": {io_delay: [0.25]}}
    deps: Optional[dict[str, dict[str, list[Union[str, float]]]]] = None

    # Catapult directives for one kernel, e.g. {l1_mod_mul: {CLOCK_OVERHEAD: [0]}}.
    # Allowed names and values are in tessera/tcl/catapult/directives.yaml
    catapult: Optional[dict[str, dict[str, list]]] = None

    # Overrides of a kernel's kernel.yaml memories, per array and field,
    # e.g. {my_kernel: {mem: {impl: [sp, rfsp], banks: [1, 4]}}}
    memories: Optional[dict[str, dict[str, dict[str, list]]]] = None

    # The size of a memory primitive: the words of an l0_sram, the depth of an l0_fifo
    words: Optional[list[PositiveInt]] = None
    depth: Optional[list[PositiveInt]] = None

    # A named curve fixes n to its own bitwidth; arb_field follows n
    field: Optional[list[str]] = None

    # Several named fields in one design, in the order FIELDS lists them,
    # e.g. [[pallas_base, vesta_base]]. n follows the widest of them.
    fields: Optional[list[list[str]]] = None
    mred: Optional[list[Literal["mred_mont", "mred_bar"]]] = None # montgomery or barrett reduction

    # Loop over words of this width rather than the whole operand. null, or
    # the bitwidth itself, is full width.
    word_width: Optional[list[Optional[int]]] = None

    # fixed hardwires the const into the hardware, for mults, this uses a sometimes cheaper constant multiplier
    q_type: Optional[list[Literal["fixed_q", "var_q"]]] = None # modulus prime q

    # reduction constant q_prime for montgomery reduction and mu for barrett reduction
    rc_type: Optional[list[Literal["fixed_rc", "var_rc"]]] = None

    # normal (DesignWare mults), schoolbook, karatsuba multipliers
    mul_type: Optional[list[Literal["mul_nor", "mul_sb", "mul_kar"]]] = None

    # which part of the product a mul keeps
    mul_output_type: Optional[list[Literal[
        "mul_output_full", "mul_output_lo", "mul_output_hi"
    ]]] = None

    # which constant to use, specifically for the l0_int_cmul kernel
    cmul_const: Optional[list[str]] = None
    cmul_const_w: Optional[list[int]] = None
    cmul_hamming: Optional[list[float]] = None

    # which part of the product a cmul keeps
    cmul_output_type: Optional[list[Literal[
        "cmul_output_full", "cmul_output_lo", "cmul_output_hi"
    ]]] = None

    # point addtion formula selections
    pdbl_form: Optional[list[Literal["pdbl_a0", "pdbl_a2", "pdbl_a3", "pdbl_avar"]]] = None
    padd_te_form: Optional[list[Literal["padd_te_add", "padd_te_cyclone"]]] = None
    # Renes, Costello and Batina, eprint 2015/1060: alg7 adds two projective
    # points, alg8 a projective and an affine point
    padd_rcb_form: Optional[list[Literal["padd_rcb_alg7", "padd_rcb_alg8"]]] = None

    # fixed bakes the curve coefficients into the hardware, var takes them as ports
    coef_type: Optional[list[Literal["fixed_coef", "var_coef"]]] = None

    # Keyed by n, e.g. {16: [8, 16], 32: [16, 32]}
    # TODO: We can autogenerate this list given rough base width constraint
    base_mul_width: Optional[dict[int, list[int]]] = None
    kar_base_mul_width: Optional[dict[int, list[int]]] = None

    @classmethod
    def enums(cls):
        """
        Returns enums for each sweep key, which are then
        used to generate the params.h defines.
        """
        out = {}
        for name, field in cls.model_fields.items():
            for arg in get_args(field.annotation) or ():
                values = get_args(get_args(arg)[0]) if get_args(arg) else ()
                if values and all(isinstance(v, str) for v in values):
                    out[name] = list(values)
                    break
        return out

    @model_validator(mode="after")
    def _check_tech(self):
        known_tech = RunConfig.load().tech
        for name in self.tech_type:
            if name not in known_tech:
                raise ValueError(f"unknown tech_type '{name}', pick from: {', '.join(sorted(known_tech))}")

        # The two report different things and take different flows, so a sweep
        # holding both would compare designs that cannot be compared
        if len({is_fpga(name) for name in self.tech_type}) > 1:
            raise ValueError("a sweep is either FPGA or ASIC, not both")
        return self

    @model_validator(mode="after")
    def _check_deps(self):
        for name, settings in (self.deps or {}).items():
            parsed = parse_dep_name(name)
            if not parsed:
                raise ValueError(f"deps.{name}: not <kernel> or <kernel>[<param>=<value>,...]")
            kernel, selector = parsed
            _check_kernel("deps", kernel)
            # The schedule knows an instance only by its params
            outside = set(selector) - set(_kernel_yaml(kernel).get("design_key", []))
            if outside:
                raise ValueError(f"deps.{name}: {', '.join(sorted(outside))} is not in the "
                                 f"design_key of {kernel}, so it cannot pick an instance")
            unknown = set(settings) - DEP_SETTINGS
            if unknown:
                raise ValueError(f"deps.{name}: unknown {', '.join(sorted(unknown))}, "
                                 f"pick from: {', '.join(sorted(DEP_SETTINGS))}")
            if not all(isinstance(v, str) for v in settings.get("use", [])):
                raise ValueError(f"deps.{name}.use: quote each hash or path, so YAML keeps it text")
            if not all(isinstance(v, float) for k in ("period", "io_delay") for v in settings.get(k, [])):
                raise ValueError(f"deps.{name}: period and io_delay are numbers in ns")
            if "use" in settings and set(settings) & {"period", "io_delay"}:
                raise ValueError(f"deps.{name}: a pinned design keeps its own timing, "
                                 f"so use cannot go with period or io_delay")
        return self

    @model_validator(mode="after")
    def _check_catapult(self):
        allowed = load_catapult_directives()
        for kernel, directives in (self.catapult or {}).items():
            _check_kernel("catapult", kernel)
            for name, values in directives.items():
                if name not in allowed:
                    raise ValueError(f"catapult.{kernel}: unknown directive {name}, "
                                     f"pick from: {', '.join(sorted(allowed))}")
                for value in values:
                    _check_directive_value(f"catapult.{kernel}.{name}", value, allowed[name])
        return self

    @model_validator(mode="after")
    def _check_memories(self):
        for kernel, arrays in (self.memories or {}).items():
            _check_kernel("memories", kernel)
            declared = _kernel_yaml(kernel).get("memories") or {}
            for name, fields in arrays.items():
                if name not in declared:
                    raise ValueError(f"memories.{kernel}: {kernel} declares no memory {name}")
                for field in fields:
                    if field not in MemorySpec.model_fields:
                        raise ValueError(f"memories.{kernel}.{name}: unknown {field}, pick from: "
                                         f"{', '.join(MemorySpec.model_fields)}")
                # Fields depend on one another, so each combination the sweep makes is checked
                for values in itertools.product(*fields.values()):
                    memory_spec(f"memories.{kernel}.{name}",
                                {**declared[name], **dict(zip(fields, values))})
        return self

    @model_validator(mode="after")
    def _check_fields(self):
        if self.field:
            valid = {ARB_FIELD} | set(load_curves())
            for name in self.field:
                if name not in valid:
                    raise ValueError(f"unknown field '{name}', pick from: {', '.join(sorted(valid))}")
        if self.field and self.fields:
            raise ValueError("a sweep sets field or fields, not both")
        # arb_field follows n, which fields takes from the widest named field
        curves = set(load_curves())
        for names in self.fields or []:
            if not names or len(set(names)) != len(names):
                raise ValueError(f"fields {names}: give one or more fields, each once")
            unknown = [n for n in names if n not in curves]
            if unknown:
                raise ValueError(f"fields {names}: unknown {', '.join(unknown)}, "
                                 f"pick from: {', '.join(sorted(curves))}")
        return self

class SweepFlags(BaseModel):
    # A misplaced or misspelled key would otherwise be dropped without a word
    model_config = ConfigDict(extra="forbid")

    # Selects which designs go through logic synthesis
    syn_sel: Literal["all", "pareto", "small_fast"]

    # number of test samples for each design for C++/HLS-RTL/GLS Simulation/Verification
    num_test_samples: int = 100

    # Seeds the random test vectors only, not the design or its hash
    test_seed: int = 42

    # compile_ultra passes in synthesis: one full, the rest incremental
    syn_passes: int = 1

    # A blackbox carries the child's synthesized area and delay, rather than
    # what Catapult estimated for it. Needs the children through syn.
    bb_syn_metrics: bool = False

    # Switching activity that gls records and pwr reads. saif gives average
    # power from a small file; vcd keeps the waveform for peak power.
    power_activity: Literal["saif", "vcd"] = "saif"

    # Which deps each kernel reuses as packaged RTL; the rest are inlined.
    # A kernel outside the run's tree is ignored, so one map can serve many runs
    blackbox: dict[str, list[str]] = {}

    @model_validator(mode="after")
    def _check_blackbox(self):
        for kernel, children in self.blackbox.items():
            _check_kernel("blackbox", kernel)
            for child in children:
                _check_kernel(f"blackbox.{kernel}", child)
        return self


class SweepConfig(BaseModel):
    # A misplaced or misspelled key would otherwise be dropped without a word
    model_config = ConfigDict(extra="forbid")

    sweep: Sweep
    flags: SweepFlags

    # Each variant replaces the keys it names in the sweep and is swept on
    # its own, so values from two variants are never crossed
    variants: list[dict] = []

    def sweeps(self):
        "The sweep, or one sweep per variant"
        base = self.sweep.model_dump()
        if not self.variants:
            return [base]
        return [Sweep(**{**base, **v}).model_dump() for v in self.variants]

    def is_fpga_run(self):
        return any(is_fpga(tech) for sweep in self.sweeps() for tech in sweep["tech_type"])

    @model_validator(mode="after")
    def _warn_fixed_deps_across_periods(self):
        # deps times are in ns, so they stay put while the top period changes
        for sweep in self.sweeps():
            if sweep["deps"] and len(sweep["period"]) > 1:
                logging.warning(f"deps sets fixed times in ns for {', '.join(sweep['deps'])}, "
                                f"but the sweep has several periods {sweep['period']}. "
                                f"Use one variant per period.")
        return self

    @model_validator(mode="after")
    def _check_fpga_flags(self):
        if self.is_fpga_run() and self.flags.bb_syn_metrics:
            raise ValueError("FPGA does not support bb_syn_metrics=true. Set bb_syn_metrics=false.")
        return self

    @classmethod
    def load(cls, path):
        return load_and_validate_yaml(cls, path)

