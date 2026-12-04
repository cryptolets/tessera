"License checks, so a pool is capped by what is free"
import logging
import re
import subprocess


# The licenses each tool checks out. A job needs all of them, so the one
# with the fewest free sets how many jobs can run.
PRODUCT_TO_LMSTAT_NAMES = {
    "catapult_ultra": ["CatapultUltra_c"],
    "dc": ["Design-Compiler", "DC-Expert", "DC-Ultra-Opt", "DC-Ultra-Features"],
    "prime_power": ["PrimePower"],
}

LMSTAT_TIMEOUT_S = 60

# Log lines that mean the tool could not get a license, not that the design
# failed. Such a failure is worth a retry. Add a tool's message here.
LICENSE_ERRORS = [re.compile(p, re.IGNORECASE) for p in (
    r"\bSEC-5[01]\b",                         # Synopsys: all in use, not licensed
    r"unable to (obtain|check ?out)\b.*\b(feature|license)",
    r"license checkout failed",
    r"cannot (connect|find|reach)\b.*license server",
    r"license server .*(is down|not responding)",
    r"licensed number of users already reached",
    r"FLEXnet Licensing error|FLEXlm error",  # FlexLM and Siemens SALT
    r"no (such feature exists|license available)",
)]


def license_error(log_text):
    "The first line that reads as a license failure, or None"
    for line in log_text.splitlines():
        if any(p.search(line) for p in LICENSE_ERRORS):
            return line.strip()
    return None


def get_license_info(product="catapult_ultra", per_job=None):
    """
    The product's scarcest feature: issued, in use and available licenses,
    and how many jobs those fit. per_job maps a feature to the licenses one
    job takes, 1 when absent. None when lmstat fails or lacks a feature.
    """
    per_job = per_job or {}
    try:
        out = subprocess.run(["lmstat", "-a"], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             universal_newlines=True, check=True,
                             timeout=LMSTAT_TIMEOUT_S).stdout
    except (OSError, subprocess.SubprocessError) as e:
        logging.warning(f"lmstat failed: {e}")
        return None

    tightest = None
    for name in PRODUCT_TO_LMSTAT_NAMES[product]:
        m = re.search(rf"Users of {re.escape(name)}:.*?Total of (\d+).*?issued.*?Total of (\d+).*?in use", out)
        if not m:
            logging.warning(f"lmstat lists no {name} licenses")
            return None
        issued, in_use = int(m.group(1)), int(m.group(2))
        available = max(issued - in_use, 0)
        need = per_job.get(name, 1)
        info = {"feature": name, "issued": issued, "in_use": in_use,
                "available": available, "per_job": need, "jobs": available // need}
        if tightest is None or info["jobs"] < tightest["jobs"]:
            tightest = info
    return tightest
