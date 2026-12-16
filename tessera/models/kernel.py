"""
Per kernel models: kernel.yaml and the kernel itself.
"""
from pathlib import Path
from typing import Optional, Union
from pydantic import BaseModel, Field, model_validator

from tessera.const import BUILD_DIR, KERNELS_DIR
from tessera.models.common import load_and_validate_yaml
from tessera.models.ports import FIXED_VALUE
from tessera.models.sram import MemorySpec
from tessera.parser.cpp import parse_header
from tessera.parser.verilog import parse_verilog


class KernelConfig(BaseModel):
    # parameters specific to the design, which helps use group
    # designs for given kernel which perform the same arithmetic operation 
    design_key: list[str] = []
    kernel_key: list[str] = [] # parameters specific to the kernel
    states: dict[str, str] = {} # TCL per Catapult state, from kernel.yaml
    fields: list[str] = [] # Fields the impl names directly, beyond the design's own
    structs: dict[str, dict] = {} # Structs the kernel defines itself
    force_combinational: bool = False # Skip the latency check, build as one combinational block
    force_sequential: bool = False # Skip the latency check, keep the sequential build
    stateful: bool = False # Keeps values between calls: sequential, and never blackboxed
    coef_ports: list[str] = [] # Ports that are curve coefficients, fixed or ports by coef_type
    # RTL that replaces Catapult's after hls, with the same ports as Catapult's shell
    rtl_org: Optional[Union[str, list[str]]] = None
    rtl_latency: Optional[int] = Field(None, ge=0) # The manifest latency, in place of Catapult's
    # Arrays by their C++ name, e.g. mem. Catapult's own name, e.g. inst.run:mem,
    # picks one where several arrays share the C++ name.
    memories: dict[str, MemorySpec] = {}


    @model_validator(mode="after")
    def _one_build_is_forced(self):
        if self.stateful:
            if self.force_combinational:
                raise ValueError("a stateful kernel cannot be force_combinational")
            self.force_sequential = True
        if self.force_combinational and self.force_sequential:
            raise ValueError("force_combinational and force_sequential cannot both be true")
        return self

    @model_validator(mode="after")
    def _check_memories(self):
        # A CCORE holds no memory resource, so a memory kernel stays sequential
        if self.memories:
            if self.force_combinational:
                raise ValueError("a kernel with memories cannot be force_combinational")
            self.force_sequential = True
        return self

    @model_validator(mode="after")
    def _rtl_org_is_a_file_list(self):
        if isinstance(self.rtl_org, str):
            self.rtl_org = [self.rtl_org]
        if self.rtl_org == []:
            raise ValueError("rtl_org is an empty list")
        if self.rtl_latency is not None and not self.rtl_org:
            raise ValueError("rtl_latency is set without rtl_org")
        return self

    @model_validator(mode="after")
    def _coef_ports_have_a_fixed_value(self):
        unknown = set(self.coef_ports) - (set(FIXED_VALUE) - {"q", "rc"})
        if unknown:
            raise ValueError(f"coef_ports: no fixed value for {', '.join(sorted(unknown))}")
        return self

    @model_validator(mode="after")
    def _kernel_key_is_part_of_the_design(self):
        extra = set(self.kernel_key) - set(self.design_key or self.kernel_key)
        if extra:
            raise ValueError(
                f"{', '.join(sorted(extra))} decide what the kernel computes, "
                f"so they belong in design_key as well")
        return self

    @classmethod
    def load(cls, kernel_path):
        return load_and_validate_yaml(cls, Path(kernel_path, "kernel.yaml"))


class Kernel:
    def __init__(self, name):
        self.name = name
        self.path = Kernel.find(name)
        self.build_dir = BUILD_DIR / name
        self.config = KernelConfig.load(self.path)
        impl = self.path / "impl" / f"{name}_impl.h"
        # rtl_org without a C++ model: a stub with its ports stands in for the C++
        self.stub_only = bool(self.config.rtl_org) and not impl.exists()
        self.rtl_ports = rtl_org_ports(self) if self.config.rtl_org else None
        if self.stub_only:
            self.impl_spec = stub_spec(self)
            # A z = 0 stub would schedule in one cycle, so rtl_org decides the build
            seq = any(p["name"] == "clk" for p in self.rtl_ports)
            if self.config.force_combinational and seq or self.config.force_sequential and not seq:
                raise ValueError(f"{name}: a stub-only rtl_org is sequential exactly when it has clk")
            self.config.force_sequential, self.config.force_combinational = seq, not seq
        else:
            self.impl_spec = parse_header(impl)
        self.blackbox = [] # set per run from the sweep's flags.blackbox
        # Channel ports rule out a combinational CCORE (ASM-18) and an ac_blackbox (CIN-281)
        self.streams = any("ac_channel" in p["text"] for p in self.impl_spec["run_params"])
        if self.streams and self.config.force_combinational:
            raise ValueError(f"{name}: a kernel with ac_channel ports cannot be force_combinational")

    @staticmethod
    def find(name):
        "The kernel's directory, under whichever level holds it"
        for level in KERNELS_DIR.iterdir():
            if level.is_dir() and (level / name).is_dir():
                return level / name
        raise Exception(f"Kernel '{name}' not found")


def rtl_org_ports(kernel):
    "The ports of rtl_org's top module, which is named after the kernel"
    files = [kernel.path / f for f in kernel.config.rtl_org]
    for f in files:
        if f.suffix not in (".v", ".sv") or not f.is_file():
            raise ValueError(f"{kernel.name}: rtl_org {f} is not a .v or .sv file")
    top = next((m for m in parse_verilog(files, kernel.name) if "ports" in m), None)
    if top is None:
        raise ValueError(f"{kernel.name}: rtl_org has no module {kernel.name}")
    return top["ports"]


def stub_spec(kernel):
    """
    The run arguments of the stub, from rtl_org's ports by Catapult's names:
    x_rsc_dat is a value x, with x_rsc_vld and x_rsc_rdy a channel x. A
    combinational CCORE names its ports x itself.
    """
    groups = {}
    for p in kernel.rtl_ports:
        if p["name"] in ("clk", "rst") or p["name"].endswith("_triosy_lz"):
            continue
        name, sig = p["name"].rsplit("_rsc_", 1) if "_rsc_" in p["name"] else (p["name"], "dat")
        groups.setdefault(name, {})[sig] = p

    params = []
    for name, sigs in groups.items():
        if sigs.keys() not in ({"dat"}, {"dat", "vld", "rdy"}):
            raise ValueError(f"{kernel.name}: rtl_org port {name} has {', '.join(sorted(sigs))}; "
                             f"a stub-only rtl_org takes values and channels only, "
                             f"so add impl/{kernel.name}_impl.h for any other port")
        dat = sigs["dat"]
        t = f"ac_int<{dat['width']}, false>"
        if "vld" in sigs:
            text = f"ac_channel<{t} > &{name}"
        else:
            text = f"const {t} {name}" if dat["direction"] == "input" else f"{t} &{name}"
        params.append({"name": name, "text": text, "direction": dat["direction"],
                       "width": dat["width"], "channel": "vld" in sigs})
    return {"tmpl_name": f"{kernel.name}_impl", "tmpl_params": [], "run_params": params}
