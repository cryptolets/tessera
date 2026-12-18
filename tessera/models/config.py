"""
Pydantic models for config.yaml.
"""
from typing import Optional
from pydantic import BaseModel, field_validator

from tessera.const import RUN_CONFIG_FILE
from tessera.models.common import load_and_validate_yaml

# The steps that run an EDA tool, so the ones a timeout applies to
TIMEOUT_STEPS = ("hls", "rtl", "syn", "gls", "pwr")


class TechNode(BaseModel):
    """
    Model for the technology node in config.yaml
    """
    catapult_lib_name: str
    vendor: str
    technology: str
    
    # ASIC specific
    lib_path: Optional[str] = None
    lib_db: Optional[str] = None
    catapult_lib_file: Optional[str] = None
    lib_verilog: Optional[str] = None
    lib_verilog_defines: Optional[str] = None

    # ASIC SRAM macros, see docs/memories.md
    sram_dir: Optional[str] = None
    sram_verilog_defines: Optional[str] = None

    # FPGA specific
    family: Optional[str] = None
    speed: Optional[str] = None
    part: Optional[str] = None


class RunConfig(BaseModel):
    """
    Load from config.yaml
    """
    total_threads: int
    threads_per_process: int
    min_free_gb: int
    vcd_size_limit_mb: int
    frm: str
    to: str
    tools: dict[str, str] = {}
    tech: dict[str, TechNode] = {}

    # Minutes a step's tool may run before it is killed; unset means no limit
    timeouts_min: dict[str, Optional[int]] = {}

    # A tool that fails to get a license is retried this many times
    license_retries: int = 3
    license_retry_s: int = 120

    @field_validator("timeouts_min")
    @classmethod
    def check_timeouts(cls, timeouts):
        for step, minutes in timeouts.items():
            if step not in TIMEOUT_STEPS:
                raise ValueError(f"timeouts_min: unknown step '{step}', use one of {TIMEOUT_STEPS}")
            if minutes is not None and minutes <= 0:
                raise ValueError(f"timeouts_min: {step} must be a positive number of minutes")
        return timeouts

    @field_validator("license_retries", "license_retry_s")
    @classmethod
    def check_not_negative(cls, value):
        if value < 0:
            raise ValueError("must not be negative")
        return value

    @classmethod
    def load(cls, path=RUN_CONFIG_FILE):
        return load_and_validate_yaml(cls, path)
