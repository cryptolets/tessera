"""
Put a kernel's rtl_org in place of the RTL Catapult wrote, after hls and
before packaging, so the rtl step, the package and every later step use it.
"""
from tessera.parser.verilog import parse_verilog
from tessera.steps.catapult.package import find_sdc


def check_ports(kernel, shell):
    "rtl_org's top must have the shell's ports: the same names, directions and widths"
    org = {p["name"]: p for p in kernel.rtl_ports}
    hls = {p["name"]: p for p in shell}
    for name in sorted(org.keys() | hls.keys()):
        if name not in org:
            raise ValueError(f"{kernel.name}: rtl_org has no port {name}, which the HLS shell has")
        if name not in hls:
            raise ValueError(f"{kernel.name}: rtl_org port {name} is not in the HLS shell")
        for key in ("direction", "width"):
            if org[name][key] != hls[name][key]:
                raise ValueError(f"{kernel.name}: rtl_org port {name} has {key} {org[name][key]}, "
                                 f"the HLS shell has {hls[name][key]}")


def swap_file(path, kernel):
    """
    Replace the kernel's module in one Catapult file with rtl_org. Catapult's
    modules that only its own version used are dropped, and the ones the
    rest still use, such as its port library, are kept.
    """
    org = parse_verilog([kernel.path / f for f in kernel.config.rtl_org], kernel.name)
    modules = {m["name"]: m for m in parse_verilog(path, kernel.name)}
    top = list(modules)[-1]
    modules.update({m["name"]: m for m in org})

    used, todo = set(), [top]
    while todo:
        name = todo.pop()
        if name in modules and name not in used:
            used.add(name)
            todo += [i["module"] for i in modules[name]["instances"]]

    own = {m["name"] for m in org}
    kept = [m["text"] for name, m in modules.items() if name in used and name not in own]
    rtl_org = "\n".join((kernel.path / f).read_text() for f in kernel.config.rtl_org)
    path.write_text("\n\n".join(kept + [rtl_org]) + "\n")


def swap_rtl_org(design, kernel, combinational):
    """
    Check rtl_org's ports against the shell Catapult built, then swap it into
    the files SCVerify simulates and the package copies. A combinational
    kernel's module is its CCORE, which SCVerify reads from the CCORE solution.
    """
    solution = design.build_dir / "Catapult" / f"{kernel.name}.v1"
    concat = solution / "concat_rtl.v"
    shell = next((m["ports"] for m in parse_verilog(concat, kernel.name) if "ports" in m), None)
    if shell is None:
        raise ValueError(f"{kernel.name}: Catapult built no module {kernel.name} to replace")
    check_ports(kernel, shell)

    sim_rtl = find_sdc(design, kernel, True).parent / "rtl.v" if combinational else solution / "rtl.v"
    for path in (concat, sim_rtl):
        swap_file(path, kernel)
