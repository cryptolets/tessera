"""
Pack a built design into one archive, unpack it into the build tree, and load
a built design so a parent can use it as a child.

An archive holds the design's package (manifest, RTL, SDC and, after DC, the
netlist) and its design.yaml. The kernel's C++ stays in kernels/.
"""
import logging
import tarfile
import tempfile
from pathlib import Path

import yaml

from tessera.const import BUILD_DIR
from tessera.models.design import Design
from tessera.models.kernel import Kernel
from tessera.status import STATUS_FILE, read_status, write_status

ARCHIVE_SUFFIX = ".tar.gz"


def archive_name(kernel_name, design_hash):
    return f"{kernel_name}-{design_hash}{ARCHIVE_SUFFIX}"


def pack(kernel_name, design_hash, out_dir=".", rtl_only=False):
    "Write the archive of a built design, and return its path"
    build_dir = Kernel(kernel_name).build_dir / design_hash
    manifest = checked_manifest(build_dir)
    if manifest.get("met_all") is not True:
        logging.warning(f"{build_dir.name} has no DC sign-off (met_all is not true)")

    root = f"{kernel_name}-{design_hash}"
    out = Path(out_dir) / archive_name(kernel_name, design_hash)
    out.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(out, "w:gz") as tar:
        tar.add(build_dir / "design.yaml", arcname=f"{root}/design.yaml")
        # The netlist is only needed to reuse the DC result, so it can stay out
        exclude = (lambda info: None if "/package/syn" in info.name else info) if rtl_only else None
        tar.add(build_dir / "package", arcname=f"{root}/package", filter=exclude)
        tar.add(build_dir / STATUS_FILE, arcname=f"{root}/{STATUS_FILE}")
    return out


def checked_manifest(build_dir, archive=None):
    "Check the simulation record and the RTL before sharing a package."
    where = archive or build_dir
    status = read_status(build_dir)
    failed = [stage for stage, passed in status.items() if passed is False]
    if failed or status.get("rtl") is not True:
        why = f"failed {', '.join(failed)}" if failed else "has no RTL simulation pass"
        raise Exception(f"{where} {why}. Rebuild with tessera run --to rtl and pack it again")

    package = build_dir / "package"
    path = package / "manifest.yaml"
    if not path.is_file():
        raise Exception(f"{where} has no package manifest")
    manifest = yaml.safe_load(path.read_text())
    rtl = manifest.get("rtl")
    if not rtl or Path(rtl).name != rtl or not (package / rtl).is_file():
        raise Exception(f"{where} has no packaged RTL")
    return manifest


def _safe_members(tar):
    "Only plain files and folders under one root folder, so nothing lands outside it"
    members = tar.getmembers()
    roots = {Path(m.name).parts[0] for m in members}
    if len(roots) != 1:
        raise Exception("archive must hold one root folder")
    for m in members:
        parts = Path(m.name).parts
        if Path(m.name).is_absolute() or ".." in parts or not (m.isfile() or m.isdir()):
            raise Exception(f"archive entry not allowed: {m.name}")
    return members, roots.pop()


def unpack(archive):
    "Install an archive as a finished build, and return its build folder"
    # Staged beside the builds, so the install is one rename and never partial
    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=BUILD_DIR, prefix=".unpack-") as tmp:
        with tarfile.open(archive, "r:gz") as tar:
            members, root = _safe_members(tar)
            tar.extractall(tmp, members=members)
        src = Path(tmp) / root

        meta = yaml.safe_load((src / "design.yaml").read_text())
        kernel = Kernel(meta["kernel"])
        # The hash must still name these settings, or the package is from a
        # framework whose hash differs and a parent would link the wrong build
        design_hash = Design(meta["params"]).get_hash(kernel.config.design_key)
        if design_hash != meta["hash"]:
            raise Exception(f"{archive}: its settings hash to {design_hash}, not {meta['hash']}")
        checked_manifest(src, archive)

        dest = kernel.build_dir / design_hash
        manifest = src / "package" / "manifest.yaml"
        if dest.exists():
            existing = dest / "package" / "manifest.yaml"
            if existing.exists() and existing.read_bytes() == manifest.read_bytes():
                logging.info(f"{dest} already holds this package")
                return dest
            raise Exception(f"{dest} already holds a different build")

        # Every step it holds the output of counts as passed, so a parent reuses it
        netlist = (src / "package" / "syn").exists()
        write_status(src, gen=True, hls=True, syn=True if netlist else None)
        dest.parent.mkdir(parents=True, exist_ok=True)
        src.rename(dest)
    return dest


def load_built(kernel, design_hash):
    """
    A built design as a Design, from its hash. The design is attached to the
    kernel, so its build folder is the one that holds it.
    """
    if "/" in design_hash or design_hash.endswith(ARCHIVE_SUFFIX):
        raise Exception(f"use takes a hash: run tessera unpack {design_hash} first")
    build_dir = kernel.build_dir / design_hash
    checked_manifest(build_dir)

    meta = yaml.safe_load((build_dir / "design.yaml").read_text())
    design = Design(meta["params"])
    design.attach(kernel)
    if design.build_dir != build_dir:
        raise Exception(f"{build_dir}: its design.yaml hashes to {design.build_dir.name}")
    return design
