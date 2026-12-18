"Tool processes, each in its own process group so a stop kills all it spawned"
import logging
import os
import signal
import subprocess
import threading

TIMEOUT_EXIT = 124      # same code as coreutils timeout
KILL_GRACE_S = 10

_groups = set()
_lock = threading.Lock()
_stopping = threading.Event()


def _kill_group(pgid, proc=None, grace_s=KILL_GRACE_S):
    "SIGTERM the group, then SIGKILL what is left after the grace period"
    try:
        os.killpg(pgid, signal.SIGTERM)
    except ProcessLookupError:
        return
    if proc is not None:
        try:
            proc.wait(timeout=grace_s)
        except subprocess.TimeoutExpired:
            pass
    # Children can outlive the leader or ignore SIGTERM
    try:
        os.killpg(pgid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def kill_all():
    "Kill every running tool, and start no more"
    with _lock:
        _stopping.set()
        groups = list(_groups)
    for pgid in groups:
        _kill_group(pgid, grace_s=0)


def stopping(timeout=None):
    "Wait up to timeout s for kill_all(), and return True if it ran"
    return _stopping.wait(timeout)


def run_with_timeout(cmd, log, cwd=None, env=None, timeout_min=None, label=""):
    """
    Run a tool with output to log, and return its exit code. Past timeout_min
    its whole process group is killed and TIMEOUT_EXIT returned.
    """
    # Under the lock, so kill_all() cannot run between Popen and the add
    with _lock:
        if _stopping.is_set():
            logging.error(f"Not starting {label}, the run is stopping")
            return -signal.SIGTERM
        proc = subprocess.Popen(cmd, cwd=cwd, env=env, stdout=log,
                                stderr=subprocess.STDOUT, start_new_session=True)
        _groups.add(proc.pid)
    try:
        return proc.wait(timeout=timeout_min * 60 if timeout_min else None)
    except subprocess.TimeoutExpired:
        logging.error(f"[TIMEOUT] {label} ran over {timeout_min} min, killing it, see {log.name}")
        _kill_group(proc.pid, proc)
        proc.wait()
        return TIMEOUT_EXIT
    except BaseException:
        _kill_group(proc.pid, proc)
        raise
    finally:
        with _lock:
            _groups.discard(proc.pid)
