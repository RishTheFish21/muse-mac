# SPDX-License-Identifier: Apache-2.0
"""Measure and stop the process group created for this model only."""

import ctypes
import fcntl
import os
import re
import signal
import struct
import subprocess
import time

GIB = 1 << 30
LIBC = ctypes.CDLL(None, use_errno=True)


def sysctl(name, fmt):
    buf = ctypes.create_string_buffer(128)
    size = ctypes.c_size_t(len(buf))
    if LIBC.sysctlbyname(name.encode(), buf, ctypes.byref(size), None, 0):
        raise OSError(ctypes.get_errno(), name)
    return struct.unpack_from(fmt, buf)[0]


def pressure():
    return sysctl("kern.memorystatus_vm_pressure_level", "=i")


def swap():
    return sysctl("vm.swapusage", "=16xQ")


def memory(pid):
    # Darwin rusage_info_v0: UUID, user/system time, wakes, pageins,
    # wired size, resident size, physical footprint. Reserve the full struct.
    buf = ctypes.create_string_buffer(512)
    if LIBC.proc_pid_rusage(pid, 0, buf):
        if ctypes.get_errno() == 3:
            return 0, 0
        raise OSError(ctypes.get_errno(), "proc_pid_rusage")
    return struct.unpack_from("=64xQQ", buf)


def footprint(pid):
    return memory(pid)[1]


def members(pgid):
    """Darwin libproc, PROC_PGRP_ONLY. Only the guarded private session is counted."""
    if pgid <= 1 or pgid == os.getpgrp():
        raise ValueError("Invalid worker process group")
    buf = (ctypes.c_int * 2048)()
    n = LIBC.proc_listpids(2, pgid, buf, ctypes.sizeof(buf))
    if n < 0 or n >= ctypes.sizeof(buf) or n % ctypes.sizeof(ctypes.c_int):
        raise OSError("Could not enumerate the full worker group")
    return {p for p in buf[: n // ctypes.sizeof(ctypes.c_int)] if p > 1}


def disk_io(pid=None):
    """Darwin rusage_info_v2 byte counters. Neither means on-media USB traffic."""
    buf = ctypes.create_string_buffer(512)
    if LIBC.proc_pid_rusage(os.getpid() if pid is None else pid, 2, buf):
        if ctypes.get_errno() == 3:
            return 0, 0
        raise OSError(ctypes.get_errno(), "proc_pid_rusage version 2")
    return struct.unpack_from("=144xQQ", buf)


def group_memory(pgid, counters=None):
    """Conservatively add resident and footprint totals separately, including helpers."""
    pids = members(pgid) | {pgid}
    if counters is not None:
        for pid in pids:
            before = counters.get(pid, (0, 0))
            counters[pid] = tuple(
                max(x, y) for x, y in zip(before, disk_io(pid), strict=True)
            )
    samples = [memory(pid) for pid in pids]
    return sum(r for r, _ in samples), sum(f for _, f in samples), len(pids)


def stop_helpers(pgid):
    """Reap workers remaining in our session even if their parent already exited."""
    if not members(pgid):
        return False
    try:
        os.killpg(pgid, signal.SIGTERM)
        for _ in range(20):
            if not members(pgid):
                return True
            time.sleep(0.05)
        os.killpg(pgid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    return True


def vm():
    """Sample global counters separately, including clean mapped pages."""
    report = subprocess.check_output(["vm_stat"], text=True)
    page = int(re.search(r"page size of (\d+) bytes", report)[1])
    rows = dict(re.findall(r"^([^:\n]+):\s+(\d+)\.", report, re.MULTILINE))
    labels = {
        "free": "Pages free",
        "wired": "Pages wired down",
        "files": "File-backed pages",
        "anon": "Anonymous pages",
        "compressor": "Pages occupied by compressor",
    }
    return {k: int(rows[v]) * page for k, v in labels.items()}


def stop(child):
    if child.poll() is None:
        try:
            os.killpg(child.pid, signal.SIGTERM)
            child.wait(timeout=3)
        except subprocess.TimeoutExpired:
            os.killpg(child.pid, signal.SIGKILL)
            child.wait()
        except ProcessLookupError:
            child.wait()


def job_lock(folder):
    """One model at a time across chat, the browser service and evaluations."""
    folder.mkdir(exist_ok=True, parents=True)
    handle = (folder / "nanoquant.lock").open("a")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        handle.close()
        raise SystemExit(
            "Another local model is running. Wait for it to finish or close its chat."
        )
    return handle
