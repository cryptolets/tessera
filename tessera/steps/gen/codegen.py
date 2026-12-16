"""
Generate Core Catapult Sweep files per-design header files
"""
import re
from pathlib import Path

from tessera.models.config import RunConfig
from tessera.models.sweep import Sweep
from tessera.templating import render
from tessera.parser.common import norm_to_cpp_conv, strip_tmpl_prefix
from tessera.models.common import load_catapult_directives
from tessera.models.design import PARAMS_MAPPED_TO_STRUCT
from tessera.models.ports import is_fixed, fixed_member
from tessera.models.sram import load_package, memory_specs
from tessera.const import CATAPULT_STATES, COMB_CHK_EXIT, HW_CONSTRAINTS_PARAMS, KERNEL_KEYS, KERNELS_DIR

# Catapult states that save the table to a file
SAVE_TABLE_STATES = {"schedule", "dpfsm", "extract"}


def gen_params_h(design, out_dir=None):
    out_dir = out_dir or design.build_dir
    enums = {
        norm_to_cpp_conv(value): i
        for values in Sweep.enums().values()
        for i, value in enumerate(values)
    }

    defines, usings = {}, {}
    for param, value in design.design.items():
        # Constraints steer the tools, not the C++, so they stay out of params.h
        if param in HW_CONSTRAINTS_PARAMS or param == "io_delay" or param.startswith(KERNEL_KEYS):
            continue
        if param in PARAMS_MAPPED_TO_STRUCT or isinstance(value, list):
            # A struct ref becomes a type alias, e.g.
            # using CMUL_CONST = BN254_BASE::Q_PRIME
            # and a list of fields one type, e.g.
            # using FIELDS = field_list<PALLAS_BASE, VESTA_BASE>
            usings[norm_to_cpp_conv(param)] = norm_to_cpp_conv(value)
        else:
            # rest are define macros
            defines[norm_to_cpp_conv(param)] = norm_to_cpp_conv(value)

    # Each memory's size after the sweep overrides, e.g. inst.run:mem -> INST_RUN_MEM_WORDS
    if design.kernel:
        for name, spec in memory_specs(design, design.kernel).items():
            arr = norm_to_cpp_conv(re.sub(r"[.:]+", "_", name))
            defines[f"{arr}_WORDS"] = spec.words
            defines[f"{arr}_BITS"] = spec.bits

    render(
        "params.h.j2",
        out_dir / 'include' / 'params.h',
        enums=enums,
        params=defines,
        usings=usings,
        structs=design.structs,
        # Only a design with a list needs it, so the rest stay as they were
        field_list=any(isinstance(v, list) for v in design.design.values()),
    )


def gen_kernel_top(design, kernel, combinational=False, out_dir=None):
    """
    Generate the top header and the source file Catapult synthesizes.
    A combinational kernel is wrapped, a sequential one is the top itself.
    """
    out_dir = out_dir or design.build_dir
    template_args = ", ".join(p["name"].upper()
                              for p in kernel.impl_spec["tmpl_params"])

    ports, args = [], []
    for param in kernel.impl_spec["run_params"]:
        if is_fixed(param["name"], design.design, kernel.config.coef_ports):
            # Several fields have no one FIELD to read the constant from,
            # so the impl gets a zero value and keeps its own per-field constants
            if "field" not in design.design:
                args.append("{}")
                continue
            member = fixed_member(param["name"], design.design)
            args.append(f"FIELD::{member.upper()}::VALUE()")
            continue

        # A template param _X resolves through the params.h name X at the top
        text = strip_tmpl_prefix(param["text"])
        ports.append({"name": param["name"], "text": text})
        args.append(param["name"])

    ctx = dict(
        kernel=kernel.name,
        ports=ports,
        args=args,
        combinational=combinational,
        template_args=template_args,
    )

    stub = out_dir / 'include' / f'{kernel.name}_impl.h'
    if kernel.stub_only:
        render("rtl_stub.h.j2", stub, kernel=kernel.name, params=kernel.impl_spec["run_params"])
    else:
        # A stub left from before the kernel had a C++ model would shadow it
        stub.unlink(missing_ok=True)
    render("kernel_top.h.j2", out_dir / 'include' / f'{kernel.name}_top.h', **ctx)
    render("kernel.cpp.j2", out_dir / 'src' / f'{kernel.name}_top.cpp', **ctx)
    

# Tech fields that reach Catapult on their own, not as tech_<field>
SRAM_TECH_FIELDS = {"sram_dir", "sram_verilog_defines"}
# Catapult ignore_memory_precedences pairs, as from and to
PRECEDENCES = {"rw": "read write", "wr": "write read", "ww": "write write"}


def memory_tcl(design, tech):
    "What Catapult needs for the kernel's memories, or None without memories"
    if not design.memories:
        return None
    directives, precedences, macros = [], [], set()
    for name, (spec, choice) in design.memories.items():
        # Flip-flops have no memory operations to order
        if spec.ignore_precedences and spec.impl != "ff":
            pairs = " ".join(PRECEDENCES[p] for p in spec.ignore_precedences)
            precedences.append(f"{{{name} {{{pairs}}}}}")
        if spec.impl == "ff":
            directives.append(f"{name} {{-MAP_TO_MODULE {{[Register]}}}}")
        if choice is None:
            continue
        macros.add(choice.macro)
        opts = f"-MAP_TO_MODULE {choice.macro}.{choice.macro}"
        if choice.block_size:
            opts += f" -BLOCK_SIZE {choice.block_size}"
        if choice.interleave:
            opts += f" -INTERLEAVE {choice.interleave}"
        directives.append(f"{name} {{{opts}}}")

    package = load_package(tech.sram_dir) if macros else None
    return {
        "lib_dirs": sorted({str(package.path(m, "catapult").parent) for m in macros}),
        "macros": sorted(macros),
        "directives": " ".join(directives),
        "precedences": precedences,
    }


def gen_catapult_design_tcl(design, kernel, comb_chk=False, combinational=False):
    # Add the design's tech node, lib paths and config from config.yaml
    node = RunConfig.load().tech[design.design['tech_type']]
    tech = node.model_dump(exclude=SRAM_TECH_FIELDS)
    tech = {k: str(Path(v).expanduser()) if v and k.endswith(('_path', '_file')) else (v or "")
            for k, v in tech.items()}

    render(
        "design.tcl.j2",
        design.build_dir / "design.tcl",
        design_name=design.build_dir.name,
        design_build_dir=design.build_dir.resolve(),
        design=design.design,
        kernel_keys=KERNEL_KEYS,
        tech=tech,
        comb_chk=comb_chk,
        uses_blackboxes=design.uses_blackboxes,
        top_class=f"{kernel.name}_top" if combinational else kernel.name,
        catapult_directives=directives_by_state(design, kernel),
        memories=memory_tcl(design, node),
    )


def directives_by_state(design, kernel):
    """
    This kernel's sweep directives, and those its memories need, as state ->
    "NAME value ..." pairs. Each is applied just before its last allowed
    state, when any object it names exists.
    """
    allowed = load_catapult_directives()
    by_state = {}
    for key, value in design.design.items():
        if key.startswith(f"catapult.{kernel.name}."):
            name = key.rsplit(".", 1)[1]
            by_state.setdefault(allowed[name]["last_state"], []).append(f"{name} {value}")
    # Catapult stops on a register array of REGISTER_THRESHOLD (256) words or more (MEM-8)
    ff_words = max((spec.words for spec, _ in design.memories.values() if spec.impl == "ff"), default=0)
    if ff_words >= 256:
        by_state.setdefault("loops", []).append(f"REGISTER_THRESHOLD {ff_words + 1}")
    return {state: " ".join(pairs) for state, pairs in by_state.items()}


def _state_bodies(kernel, run_inst, memories):
    "Kernel-agnostic TCL per Catapult state, before kernel.yaml additions are appended"
    cpp_path = Path(run_inst.root_dir, 'tessera', 'cpp')
    cpp_src_path = cpp_path / 'src'

    # Every kernel's impl dir is on the search path, so any dep's header
    # resolves without walking the dependency tree
    include_paths = [
        cpp_path / 'include',
        *sorted(KERNELS_DIR.glob("*/*/impl")),
    ]
    include_paths_str = "\n".join(f"  {p.resolve()}" for p in include_paths)

    analyze_state = [
        # The blackbox dir comes first, so a generated header shadows the
        # kernel's own when that dep is blackboxed.
        "options set Input/SearchPath [file join $design_build_dir blackbox impl] -append",
        "options set Input/SearchPath {\n" + include_paths_str + "\n} -append",
        "options set Input/SearchPath [file join $design_build_dir include] -append",
        "solution file add [file join $design_build_dir src " + f"{kernel.name}_top.cpp]",
        # A generated header stands in for its dep only under this flag, and
        # falls back to the real implementation without it
        "if { $uses_blackboxes } { options set Input/CompilerFlags "
        "\"[options get Input/CompilerFlags] -DBLACKBOX_FLOW\" }",
        f"solution file add [file join {(kernel.path / f'{kernel.name}_tb.cpp').resolve()}] -exclude true",
        f"solution file add [file join {(cpp_src_path / 'csvparser.cpp').resolve()}] -exclude true",
        f"solution file add [file join {(cpp_src_path / 'tb_helper.cpp').resolve()}] -exclude true",
    ]

    compile_state = [
        # A combinational kernel is wrapped, so the top class differs
        "solution design set $top_class.run -top",
        "directive set -CCORE_POINTS 1",
        "directive set -DESIGN_GOAL latency",
        "directive set -OUTPUT_REGISTERS false",
    ]

    libraries_state = [
        "run_osci_test $test_cpp $test_cpp_only $design_build_dir",
        "set_tech_lib $tech_type $root_dir $tech_lib_path $tech_catapult_lib_name \
     $tech_vendor $tech_technology $tech_catapult_lib_file \
     $tech_family $tech_speed $tech_part",
        *(["add_sram_libs $sram_lib_dirs $sram_macros"] if memories else []),
        "set_clock $period",
        # A sequential child leaves io_delay at its ports for the parent. A
        # combinational one reports its full delay to the parent instead.
        "if { [info exists io_delay] && $top_class eq $kernel_name } {",
        "    directive set -INPUT_DELAY $io_delay",
        "    directive set -OUTPUT_DELAY $io_delay",
        "}",
    ]

    bodies = {'analyze': analyze_state, 'compile': compile_state, 'libraries': libraries_state}
    if memories:
        bodies['memories'] = ["map_memories $top_class $memory_directives"]
        bodies['allocate'] = ["ignore_precedences $top_class $memory_precedences"]
    return bodies



def gen_catapult_kernel_tcl(flags, kernel, run_inst, memories):
    bodies = _state_bodies(kernel, run_inst, memories)
    for state, body in kernel.config.states.items():
        bodies.setdefault(state, []).extend(body.splitlines())

    states = [
        {
            'name': state,
            'body': "\n".join(bodies.get(state, [])),
            'save_table': state in SAVE_TABLE_STATES,
        }
        for state in CATAPULT_STATES
    ]

    tcl_dir = Path(run_inst.root_dir, 'tessera', 'tcl', 'catapult')
    render(
        "kernel.tcl.j2",
        kernel.build_dir / "kernel.tcl",
        root_dir=run_inst.root_dir,
        kernel_name=kernel.name,
        comb_chk_exit=COMB_CHK_EXIT,
        catapult_util_tcl=(tcl_dir / 'util.tcl').resolve(),
        catapult_init_tcl=(tcl_dir / 'init.tcl').resolve(),
        catapult_verify_tcl=(tcl_dir / 'verify.tcl').resolve(),
        catapult_vivado_tcl=(tcl_dir / 'vivado.tcl').resolve(),
        flags=flags,
        threads_per_process=run_inst.threads_per_process,
        vcd_size_limit=RunConfig.load().vcd_size_limit_mb,
        states=states,
        tools={k: str(Path(v).expanduser()) for k, v in RunConfig.load().tools.items()},
    )
