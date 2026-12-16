"""
Map a kernel's abstract memories onto the SRAM macros of a tech's package.

A package is a directory with a manifest.yaml that gives, per macro, its
type, size, files (relative to the package) and timing. Selection reads only
that file, so a package from any foundry works without a change here.
"""
import math
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Literal, Optional, Union

import yaml
from pydantic import BaseModel, ConfigDict, PositiveInt, ValidationError, model_validator

from tessera.models.config import RunConfig

# Per macro type: (read ports, write ports). sp, rfsp and hdsp have one shared
# port, so they count as 1R1W but cannot read and write in the same cycle.
PORT_CAPS = {
    "sp":   (1, 1),
    "rfsp": (1, 1),
    "hdsp": (1, 1),
    "2p":   (1, 1),
    "rf2p": (1, 1),
    "dp":   (2, 2),
}
SramType = Literal[tuple(PORT_CAPS)]
# sram picks any macro type, a type picks only that type, ff maps to
# flip-flops and catapult lets Catapult pick
Impl = Literal[("sram", *PORT_CAPS, "ff", "catapult")]


# --- Models ---

class MemorySpec(BaseModel):
    """
    One array of a kernel, by geometry and ports only. words and bits are a
    number or the name of a design parameter that gives it.
    """
    model_config = ConfigDict(extra="forbid")

    words: Union[PositiveInt, str]
    bits: Union[PositiveInt, str]
    read_ports: int = 1
    write_ports: int = 1
    banks: int = 1
    bank_mode: Literal["depth", "interleave"] = "depth"
    impl: Impl = "sram"
    # Memory precedences Catapult may ignore: rw read then write, wr write
    # then read, ww write then write
    ignore_precedences: list[Literal["rw", "wr", "ww"]] = []

    @property
    def uses_sram(self):
        return self.impl not in ("ff", "catapult")

    @property
    def sram_type(self):
        "The one macro type the memory asks for, or None for any type"
        return self.impl if self.impl in PORT_CAPS else None

    @model_validator(mode="after")
    def _check(self):
        for name in ("read_ports", "write_ports", "banks"):
            if getattr(self, name) < 1:
                raise ValueError(f"{name} must be at least 1")

        if self.bank_mode == "interleave" and self.banks < 2:
            raise ValueError("bank_mode interleave needs banks of 2 or more")
        if isinstance(self.words, int) and self.banks > self.words:
            raise ValueError(f"banks {self.banks} is more than words {self.words}")

        return self


class Macro(BaseModel):
    "One entry of a package's manifest.yaml"
    type: SramType
    words: PositiveInt
    bits: PositiveInt
    catapult: str
    db: str
    verilog: str
    area_um2: float
    min_period_ns: float


@dataclass(frozen=True)
class MacroChoice:
    macro: str
    tiles: int
    area_um2: float # of all the tiles
    block_size: Optional[int] # words per macro, set for a depth split
    interleave: Optional[int] # banks, set for bank_mode interleave


@dataclass(frozen=True)
class Package:
    root: Path
    name: str
    macros: dict # name -> Macro

    def path(self, macro, kind):
        "The absolute path of a macro's catapult, db or verilog file"
        return self.root / getattr(self.macros[macro], kind)


# --- Package loading ---

@lru_cache
def load_package(sram_dir):
    root = Path(sram_dir).expanduser().resolve()
    manifest = root / "manifest.yaml"
    if not manifest.exists():
        raise ValueError(f"sram_dir {sram_dir} has no manifest.yaml")

    data = yaml.safe_load(manifest.read_text()) or {}
    macros = {}
    for name, entry in (data.get("macros") or {}).items():
        try:
            macros[name] = Macro.model_validate(entry)
        except Exception as e:
            raise ValueError(f"{manifest}: macro {name}: {e}") from e

    if not macros:
        raise ValueError(f"{manifest} lists no macros")

    return Package(root, data.get("package", root.name), macros)


def vlog_defines(tech):
    "The macro names the SRAM RTL models are compiled with"
    return (tech.sram_verilog_defines or "").split()


# --- Macro selection ---

def _ports_fit(spec, macro):
    reads, writes = PORT_CAPS[macro.type]
    # Interleaved banks serve accesses in parallel, so each bank needs fewer ports
    share = spec.banks if spec.bank_mode == "interleave" else 1
    return math.ceil(spec.read_ports / share) <= reads and math.ceil(spec.write_ports / share) <= writes


def _choice(name, spec, macro):
    "How the spec tiles in depth onto the macro, or None if a bank is too deep"
    bank_words = math.ceil(spec.words / spec.banks)

    if spec.bank_mode == "interleave":
        # Catapult interleaves whole banks, so each bank must fit one macro deep
        if bank_words > macro.words:
            return None
        tiles, block, interleave = spec.banks, None, spec.banks
    else:
        block = min(bank_words, macro.words)
        tiles = math.ceil(spec.words / block)
        block, interleave = (block if tiles > 1 else None), None

    return MacroChoice(name, tiles, tiles * macro.area_um2, block, interleave)


def select_macro(name, spec, package, period):
    """
    The macro that holds the array in the least total area, among those fast
    enough for period (ns). Each failure names its first cause: no such type,
    too few ports, too narrow, too shallow, too slow.
    """
    want = f"{spec.sram_type} macro" if spec.sram_type else "macro"
    where = f"{name}: package {package.name}"

    macros = {n: m for n, m in sorted(package.macros.items())
              if not spec.sram_type or m.type == spec.sram_type}
    if not macros:
        raise ValueError(f"{where} has no {want}")

    macros = {n: m for n, m in macros.items() if _ports_fit(spec, m)}
    if not macros:
        banks = f" in each of {spec.banks} interleaved banks" if spec.bank_mode == "interleave" else ""
        raise ValueError(f"{where} has no {want} with {spec.read_ports} read and "
                         f"{spec.write_ports} write ports{banks}")

    # Catapult maps one array word onto one macro word only (IFSYN-7)
    macros = {n: m for n, m in macros.items() if m.bits >= spec.bits}
    if not macros:
        raise ValueError(f"{where} has no {want} of {spec.bits} bits or wider")

    fits = {n: (m, c) for n, m in macros.items() if (c := _choice(n, spec, m))}
    if not fits:
        raise ValueError(f"{where} has no {want} that holds a bank of "
                         f"{math.ceil(spec.words / spec.banks)} words")

    fast = [c for m, c in fits.values() if m.min_period_ns <= period]
    if not fast:
        need = min(m.min_period_ns for m, _ in fits.values())
        raise ValueError(f"{where} has no {want} that meets {period:g} ns; "
                         f"the fastest that fits needs {need:g} ns")

    return min(fast, key=lambda c: c.area_um2)


# --- Design mapping ---

def memory_spec(label, entry):
    "A MemorySpec, or an error that names the memory and the field"
    try:
        return MemorySpec.model_validate(entry)
    except ValidationError as e:
        err = e.errors()[0]
        field = ".".join(map(str, err["loc"]))
        msg = err.get("ctx", {}).get("error", err["msg"])
        raise ValueError(f"{label}: {field + ': ' if field else ''}{msg}") from None


def memory_specs(design, kernel):
    """
    The kernel's memories, with the design's sweep overrides and with words
    and bits that name a design parameter set to its value
    """
    specs = {}
    for name, spec in kernel.config.memories.items():
        label = f"{kernel.name}: memory {name}"
        prefix = f"memories.{kernel.name}.{name}."
        entry = {**spec.model_dump(),
                 **{k[len(prefix):]: v for k, v in design.design.items() if k.startswith(prefix)}}

        for field in ("words", "bits"):
            value = entry[field]
            if isinstance(value, str):
                if value not in design.design:
                    raise ValueError(f"{label}: {field} {value} is not a design parameter")
                value = entry[field] = design.design[value]
            if not isinstance(value, int) or value < 1:
                raise ValueError(f"{label}: {field} {value} is not a positive integer")

        specs[name] = memory_spec(label, entry)

    return specs


def map_memories(design, kernel):
    """
    The design's memories as name -> (spec, MacroChoice or None). An sram
    memory that no macro fits raises, rather than falling back to registers.
    """
    specs = memory_specs(design, kernel)
    if not specs:
        return {}

    tech_type = design.design["tech_type"]
    tech = RunConfig.load().tech[tech_type]
    mapped = {}

    for name, spec in specs.items():
        label = f"{kernel.name}: memory {name}"
        if not spec.uses_sram:
            mapped[name] = (spec, None)
            continue

        if not tech.sram_dir:
            raise ValueError(f"{label} has impl {spec.impl}, but tech {tech_type} has no sram_dir")

        package = load_package(tech.sram_dir)
        mapped[name] = (spec, select_macro(label, spec, package, design.design["period"]))

    return mapped


def macro_files(tech_type, manifest, kind):
    """
    The db or verilog file of each macro a package/manifest.yaml names,
    found through the tech's sram_dir
    """
    names = manifest.get("sram_macros") or []
    if not names:
        return []

    tech = RunConfig.load().tech[tech_type]
    if not tech.sram_dir:
        raise ValueError(f"the design uses SRAM macros, but tech {tech_type} has no sram_dir")

    package = load_package(tech.sram_dir)
    missing = [n for n in names if n not in package.macros]
    if missing:
        raise ValueError(f"{package.root} has no macro {', '.join(missing)}")

    return [str(package.path(n, kind)) for n in names]
