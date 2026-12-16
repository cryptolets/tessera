"""
Which kernels to build, in what order, and which designs of each.
"""
import logging
from graphlib import TopologicalSorter

from tessera.const import HW_CONSTRAINTS_PARAMS
from tessera.models.design import Design, PARAMS_MAPPED_TO_STRUCT
from tessera.models.kernel import Kernel, KernelConfig
from tessera.models.sram import memory_specs
from tessera.models.sweep import parse_dep_key
from tessera.parser.cpp import live_instances
from tessera.package import load_built
from tessera.structs.field import field_width
from tessera.sweep import derive_word_width

# Multiplier splits a child inherits, which must fit the child's own width
SPLIT_PARAMS = ("base_mul_width", "kar_base_mul_width")


def resolve_kernels(kernels, kernel_name, blackbox):
    "Load a kernel and, recursively, the kernels it blackboxes"
    if kernel_name in kernels:
        return
    kernel = kernels[kernel_name] = Kernel(kernel_name)
    kernel.blackbox = blackbox.get(kernel_name, [])
    for dep in kernel.blackbox:
        resolve_kernels(kernels, dep, blackbox)
        # A blackbox cannot tell a call from an idle cycle, so state would drift
        if kernels[dep].config.stateful:
            raise ValueError(f"cannot blackbox '{dep}': it is stateful, so keep it inline")
        # The parent's C++ runs the child's, which a stub does not compute
        if kernels[dep].stub_only:
            raise ValueError(f"cannot blackbox '{dep}': its rtl_org has no C++ model, "
                             f"add impl/{dep}_impl.h")


def descendants(graph, name):
    "Every kernel a kernel blackboxes, at any depth"
    below = set()
    for dep in graph[name]:
        below |= {dep} | descendants(graph, dep)
    return below


def block_kernel(key):
    "The kernel a deps.*, catapult.* or memories.* key sets, without any selector"
    return parse_dep_key(key)[0] if key.startswith("deps.") else key.split(".")[1]


def own_deps(parent, child_kernel, params, matched=None):
    """
    The deps settings for one instance of a child: the kernel-wide entry,
    then any selector whose params all match the instance, which wins.
    Adds each selector key that matched to matched.
    """
    instance = {k: parent.design[k] for k in child_kernel.config.design_key
                if k in parent.design}
    instance.update(params)
    _fit_width(instance, params, parent)

    # Kernel-wide entries first, so a matching selector overrides them
    entries = sorted(((parse_dep_key(k), k, v) for k, v in parent.design.items()
                      if k.startswith("deps.")), key=lambda e: bool(e[0][1]))
    settings, picked_by = {}, {}
    for (kernel, selector, setting), key, value in entries:
        if kernel != child_kernel.name:
            continue
        if any(str(instance.get(k)) != v for k, v in selector.items()):
            continue
        if selector and setting in picked_by and settings[setting] != value:
            raise ValueError(f"{picked_by[setting]} and {key} both match the {kernel} "
                             f"instance {params} with different values")
        settings[setting] = value
        if selector:
            picked_by[setting] = key
            if matched is not None:
                matched.add(key)

    if "use" in settings and {"period", "io_delay"} & set(settings):
        raise ValueError(f"deps.{child_kernel.name}: the instance {params} gets both a pinned "
                         f"design and timing, but a pinned design keeps its own timing")
    return settings


def child_design(parent, params, child_kernel, own, below=()):
    """
    A child design: the parent's values for the child's design key, then
    the template arguments the compiler gave the child, then the hardware
    constraints, which a child inherits. own is the instance's deps settings.
    """
    design = {k: parent.design[k] for k in child_kernel.config.design_key
              if k in parent.design}
    design.update(params)
    _fit_width(design, params, parent)

    # A word-serial parent has no ii to pass on
    for param in HW_CONSTRAINTS_PARAMS:
        if param in parent.design:
            design[param] = parent.design[param]
    derive_word_width(design)

    deps = {k: v for k, v in parent.design.items() if k.startswith("deps.")}

    # deps gives this kernel exact times; otherwise the ratios apply, per level
    design["period"] = own.get("period",
                               parent.design["dep_period_ratio"] * parent.design["period"])

    # The parent's own io_delay is its parent's split, not this child's
    design.pop("io_delay", None)
    io_delay = own.get("io_delay")
    if "dep_io_ratio" in parent.design:
        design["dep_io_ratio"] = parent.design["dep_io_ratio"]
        if io_delay is None:
            # The parent keeps this share of the child's period at each child port
            io_delay = round(parent.design["dep_io_ratio"] * design["period"], 4)
    if io_delay:
        design["io_delay"] = io_delay

    # A child carries only the settings of kernels it reaches, so a change for
    # one kernel never renames the builds of another
    design.update({k: v for k, v in deps.items() if block_kernel(k) in below})
    design.update({k: v for k, v in parent.design.items()
                   if k.startswith(("catapult.", "memories."))
                   and k.split(".")[1] in {child_kernel.name, *below}})
    for flag in ("flags.syn_passes", "flags.bb_syn_metrics"):
        design[flag] = parent.design[flag]
    design["flags.blackbox"] = ",".join(child_kernel.blackbox)

    child = Design(design)
    # The parent already holds the structs the child's refs point at
    roots = [design.get(param, "").split("-")[0] for param in PARAMS_MAPPED_TO_STRUCT]
    for root in roots + design.get("fields", []):
        if root in parent.structs:
            child.structs[root] = parent.structs[root]
    return child


def _fit_width(design, params, parent):
    """
    A child on another field than its parent, as in a parent with several
    fields, takes its bitwidth from its own field. An inherited split wider
    than that is cut to it. A template argument is what the parent
    instantiates, so it is never changed.
    """
    fields = [design["field"]] if "field" in design else design.get("fields", [])
    if not fields or "bitwidth" not in design or "bitwidth" in params:
        return
    design["bitwidth"] = max(map(field_width, fields))
    if design["bitwidth"] >= parent.design["bitwidth"]:
        return
    for param in SPLIT_PARAMS:
        if param in design and param not in params:
            design[param] = min(design[param], design["bitwidth"])


def pinned_child(parent, child_kernel, ref, params):
    """
    The built design a sweep pins as the child, if it computes what the parent
    instantiates and uses its cell library. Its timing and II may differ.
    """
    child = load_built(child_kernel, ref)
    want = {**params, "tech_type": parent.design["tech_type"]}
    wrong = {k: (v, child.design.get(k)) for k, v in want.items() if child.design.get(k) != v}
    if wrong:
        details = ", ".join(f"{k} wants {want}, has {has}" for k, (want, has) in wrong.items())
        raise Exception(f"pinned {child_kernel.name} {ref} does not match the parent: {details}")
    child.pinned = True
    return child


def resolve_designs(parent_kernel, parent_designs, kernels, kernel_designs, graph, matched):
    "Add the child designs each parent design instantiates, deduplicated"
    for parent in parent_designs.values():
        # A pinned design is already built, so its own children are not needed
        if parent.pinned:
            continue
        instances = live_instances(parent, parent_kernel)

        # Inlined, an rtl_org kernel would be its C++, not its RTL. The C++
        # also runs what a blackboxed child holds, which is not inlined here.
        for name in sorted(instances.keys() - descendants(graph, parent_kernel.name)):
            if KernelConfig.load(Kernel.find(name)).rtl_org:
                raise ValueError(f"{parent_kernel.name} inlines '{name}', which has rtl_org; "
                                 f"blackbox it with flags.blackbox")

        for child_name in parent_kernel.blackbox:
            if child_name not in instances:
                logging.debug(f"{parent_kernel.name} {parent.build_dir.name} "
                                f"does not use blackboxed dep '{child_name}'")
                continue

            child_kernel = kernels[child_name]
            below = descendants(graph, child_name)
            for params in instances[child_name]:
                own = own_deps(parent, child_kernel, params, matched)
                child = pinned_child(parent, child_kernel, own["use"], params) if own.get("use") else \
                    child_design(parent, params, child_kernel, own, below)
                key = child.get_hash(child_kernel.config.design_key)
                child = kernel_designs[child_name].setdefault(key, child)
                parent.deps.setdefault(child_name, {})[key] = child


def pick_designs(kernel_name, designs, hashes):
    "The target designs whose hash starts with one of the given ones"
    picked = {}
    for want in hashes:
        found = [h for h in designs if h.startswith(want)]
        if len(found) != 1:
            why = "matches no design" if not found else f"matches {len(found)} designs"
            raise ValueError(f"--designs {want} {why} of {kernel_name} in this sweep; "
                             f"it has {', '.join(sorted(designs))}")
        picked[found[0]] = designs[found[0]]
    return picked


def get_schedule(kernel_name: str, designs: list[Design], flags: dict, hashes=None):
    """
    The kernels in build order, each with the designs it needs. Given hashes,
    only those target designs, and the children they need.
    """
    kernels = {}
    resolve_kernels(kernels, kernel_name, flags["blackbox"])
    graph = {name: kernel.blackbox for name, kernel in kernels.items()}
    order = list(TopologicalSorter(graph).static_order())

    # Only the target and its blackboxed children are built on their own; a
    # setting for an inlined kernel would silently do nothing
    below = descendants(graph, kernel_name)
    built = {"deps": below, "catapult": below | {kernel_name}, "memories": below | {kernel_name}}
    for block, kernels_built in built.items():
        named = {block_kernel(k) for d in designs for k in d.design if k.startswith(f"{block}.")}
        for name in sorted(named - kernels_built):
            logging.warning(f"{block}.{name}: {name} is not built on its own under "
                            f"{kernel_name}, so its settings have no effect")
        # Dropped, so they add nothing to the hash
        for design in designs:
            for key in [k for k in design.design if k.startswith(f"{block}.")]:
                if block_kernel(key) not in kernels_built:
                    del design.design[key]

    # The flags that change the hardware name the build, so a change rebuilds
    for design in designs:
        design.design["flags.syn_passes"] = flags["syn_passes"]
        design.design["flags.bb_syn_metrics"] = flags["bb_syn_metrics"]
        design.design["flags.blackbox"] = ",".join(kernels[kernel_name].blackbox)

    # name -> hash -> Design, so each kernel holds a design once
    kernel_designs = {name: {} for name in order}
    design_key = kernels[kernel_name].config.design_key
    kernel_designs[kernel_name] = {d.get_hash(design_key): d for d in designs}
    if hashes:
        kernel_designs[kernel_name] = pick_designs(kernel_name, kernel_designs[kernel_name], hashes)

    # Parents first, so a kernel's designs are complete before it passes
    # them down to its own deps
    matched = set()
    for name in reversed(order):
        for design in kernel_designs[name].values():
            design.attach(kernels[name])
            design.uses_blackboxes = bool(graph[name])
        resolve_designs(kernels[name], kernel_designs[name], kernels, kernel_designs, graph, matched)

    # A parent's synthesis and simulation do not link a child's SRAM macros
    for name in below:
        for design in kernel_designs[name].values():
            if any(s.uses_sram for s in memory_specs(design, kernels[name]).values()):
                raise ValueError(f"{name}: a blackboxed child cannot use SRAM macros; "
                                 f"set impl ff or catapult for its memories")

    # A selector that picks no instance is most likely a typo in a value
    selectors = {k for d in kernel_designs[kernel_name].values() for k in d.design
                 if k.startswith("deps.") and parse_dep_key(k)[1]}
    for key in sorted(selectors - matched):
        logging.warning(f"{key}: the selector matches no instance, so it has no effect")

    return [(kernels[name], list(kernel_designs[name].values())) for name in order]
