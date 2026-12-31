# SPDX-License-Identifier: Apache-2.0
"""Resource accounting for a single local llama-server session on Apple silicon."""

from __future__ import annotations

import ctypes as c
import hashlib
import math
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import metrics as stats
import guard
from metrics import GIB, MIB


class Halt(Exception):
    """Codes map to local hints. No command, path or user data goes into reports."""


def ensure(ok, reason):
    if not ok:
        raise Halt(reason)


def capture(*args):
    return subprocess.check_output(
        args, timeout=6, stderr=subprocess.DEVNULL, text=True
    ).strip()


def thermal():
    # NSProcessInfo measures the Mac. It cannot detect the SSD temperature.
    c.CDLL("/System/Library/Frameworks/Foundation.framework/Foundation")
    objc = c.CDLL("/usr/lib/libobjc.A.dylib")
    pointer = c.c_void_p
    select, cls = objc.sel_registerName, objc.objc_getClass
    for fn in (select, cls):
        fn.argtypes = [c.c_char_p]
        fn.restype = pointer
    info = cls(b"NSProcessInfo")
    ensure(info, "monitor")
    get = c.CFUNCTYPE(pointer, pointer, pointer)(("objc_msgSend", objc))
    number = c.CFUNCTYPE(c.c_long, pointer, pointer)(("objc_msgSend", objc))
    obj = get(info, select(b"processInfo"))
    ensure(obj, "monitor")
    value = number(obj, select(b"thermalState"))
    ensure(value in range(4), "monitor")
    return value


def ac():
    text = capture("/usr/bin/pmset", "-g", "batt")
    ensure("AC Power" in text or "Battery Power" in text, "monitor")
    return "AC Power" in text


def system():
    if sys.platform != "darwin" or platform.machine() != "arm64":
        raise ValueError("Run natively on an Apple silicon Mac.")
    chip = capture("/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string")
    os_version = ".".join(platform.mac_ver()[0].split(".")[:2])
    if not (stats.CHIP.fullmatch(chip) and stats.VERSION.fullmatch(os_version)):
        raise ValueError("Unsupported chip or OS information.")
    ram = guard.sysctl("hw.memsize", "=Q")
    return {"chip": chip, "macos": os_version, "ram_mib": ram // MIB}


def stamp(p):
    f = p.stat()
    return f.st_dev, f.st_ino, f.st_size, f.st_mtime_ns, f.st_ctime_ns


def pin(path, group, tick, progress=None):
    before = stamp(path)
    eligible = [k for k, (n, _) in group.items() if before[2] == n]
    if not eligible:
        raise ValueError("This GGUF size is not on the list of supported files.")
    h = hashlib.sha256()
    done = 0
    next_mark = 5
    with path.open("rb", buffering=0) as f:
        if f.read(8) != b"GGUF\x03\x00\x00\x00":
            raise ValueError("Expected a GGUF v3 file.")
        f.seek(0)
        while block := f.read(4 * MIB):
            tick()
            h.update(block)
            done += len(block)
            if progress is not None and done * 100 >= before[2] * next_mark and done < before[2]:
                percent = done * 100 // before[2]
                progress(percent)
                next_mark = 5 * (1 + percent // 5)
    ensure(before == stamp(path), "drive")
    for k in eligible:
        if h.hexdigest() == group[k][1]:
            return k, before
    raise ValueError("GGUF checksum differs from the release. Check the full file.")


def lock():
    root = Path(tempfile.gettempdir()) / f"nanoquant-{os.getuid()}"
    root.mkdir(mode=0o700, exist_ok=True)
    if (
        root.is_symlink()
        or not root.is_dir()
        or root.stat().st_uid != os.getuid()
        or (root / "nanoquant.lock").is_symlink()
    ):
        raise ValueError("Unsafe job lock path.")
    return guard.job_lock(root)


class Monitor:
    def __init__(self):
        self.host = system()
        vm = guard.vm()
        self.baseline = guard.swap()
        self.ram = self.host["ram_mib"] * MIB
        self.limit = min(16 * GIB, self.ram - 3 * GIB)
        self.start = {
            "headroom_mib": (vm["free"] + vm["files"]) // MIB,
            "swap_mib": self.baseline // MIB,
            "ac": ac(),
        }
        self.peak = {
            "rss_mib": 0,
            "footprint_mib": 0,
            "swap_growth_mib": 0,
            "pressure": 0,
            "thermal": 0,
            "sampled_on_battery": not self.start["ac"],
        }
        self.off_since = None if self.start["ac"] else time.monotonic()
        self.next_slow = self.next_fast = 0.0
        self.files = {}
        self.stop = threading.Event()
        self.reason = None
        self.until = None

    def power(self, powered, now):
        if powered:
            self.off_since = None
        else:
            self.peak["sampled_on_battery"] = True
            if self.off_since is None:
                self.off_since = now
            ensure(now - self.off_since < 600, "power")

    def admission(self, size):
        self.tick(force=True)
        vm = guard.vm()
        headroom = min(self.start["headroom_mib"] * MIB, vm["free"] + vm["files"])
        # A conservative test budget. This is not a published RAM minimum.
        ensure(
            size + 512 * MIB <= min(headroom, self.limit),
            "headroom",
        )

    def tick(self, pid=None, *, force=False):
        now = time.monotonic()
        if not force and now < self.next_fast:
            return
        self.next_fast = now + 0.15
        p = self.peak
        if self.until is not None:
            ensure(now < self.until, "timeout")
        if pid is not None:
            rss, foot, _ = guard.group_memory(pid)
            p["rss_mib"] = max(p["rss_mib"], math.ceil(rss / MIB))
            p["footprint_mib"] = max(p["footprint_mib"], math.ceil(foot / MIB))
            ensure(max(rss, foot) <= self.limit, "memory")
        pressure = guard.pressure()
        growth = guard.swap() - self.baseline
        p["pressure"] = max(p["pressure"], pressure)
        p["swap_growth_mib"] = max(p["swap_growth_mib"], math.ceil(growth / MIB))
        ensure(pressure == 1, "pressure")
        ensure(growth < 128 * MIB, "swap")
        if now >= self.next_slow or force:
            self.next_slow = now + 3.0
            p["thermal"] = max(p["thermal"], thermal())
            ensure(p["thermal"] <= 1, "thermal")
            self.power(ac(), now)
            ensure(shutil.disk_usage(tempfile.gettempdir()).free > 11 * GIB, "space")
            for path, record in self.files.items():
                try:
                    ensure(
                        stamp(path) == record
                        and not os.path.lexists(path.parent / "STOP"),
                        "drive",
                    )
                except OSError:
                    raise Halt("drive") from None

    def watch(self, child):
        try:
            while not self.stop.wait(0.2):
                ensure(child.poll() is None, "server")
                self.tick(child.pid)
        except Exception as exc:  # noqa: BLE001 - stop the child if any monitor ever fails
            self.reason = str(exc) if isinstance(exc, Halt) else "monitor"
            guard.stop(child)
