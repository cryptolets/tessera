"""
The result of each stage of a design, in <design>/status.yaml.

A stage is true (passed), false (failed) or absent (did not run). A build
without the file has no recorded results, so every stage counts as not run.
"""
import os

import yaml

STATUS_FILE = "status.yaml"


def read_status(build_dir):
    "A design's stage values, as {stage: bool}"
    path = build_dir / STATUS_FILE
    if not path.exists():
        return {}
    return yaml.safe_load(path.read_text()) or {}


def write_status(build_dir, **stages):
    "Set stage values; None removes a stage"
    old = read_status(build_dir)
    new = {k: v for k, v in {**old, **stages}.items() if v is not None}
    if new == old:
        return
    path = build_dir / STATUS_FILE
    # Rename over the old file, so a killed run never leaves half of it
    tmp = path.with_suffix(f".tmp{os.getpid()}")
    tmp.write_text(yaml.safe_dump(new, sort_keys=False))
    os.replace(tmp, path)
