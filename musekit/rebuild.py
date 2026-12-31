# SPDX-License-Identifier: Apache-2.0
"""Selective local / public rebuild of the verified Muse Mixed GGUF.

The local manifest is read strictly as data. Every input range is selected by a fixed
recipe. No response may change URLs, names, offsets, or expected digests.
"""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import shutil
import signal
import stat
import time
from contextlib import ExitStack, contextmanager
from pathlib import Path

import embedding as bridge
import ranges as sel

core = sel.core
require = sel.require


def private(info):
    require(
        stat.S_ISREG(info.st_mode)
        and info.st_uid == os.getuid()
        and info.st_nlink == 1
        and stat.S_IMODE(info.st_mode) in (0o400, 0o600),
        "Use an original private staging file",
    )


def mark(out, handle):
    meta = os.fstat(handle.fileno())
    # Match this directory and file on the same volume, even after a USB remount.
    obj = [PINS[core.META], out.name, out.parent.stat().st_ino, meta.st_ino]
    return (
        json.dumps(obj, ensure_ascii=True, separators=(",", ":")).encode("ascii")
        + b"\n"
    )


def checked(path, mode):
    flags = (os.O_RDWR if mode == "r+" else os.O_RDONLY) | os.O_NOFOLLOW
    if mode == "x":
        flags = os.O_CREAT | os.O_EXCL | os.O_RDWR | os.O_NOFOLLOW
    else:
        private(path.lstat())
    f = os.fdopen(
        os.open(path, flags | os.O_NONBLOCK, 0o600),
        "rb" if mode == "r" else "r+b",
        buffering=0,
    )
    try:
        info = os.fstat(f.fileno())
        private(info)
        require(os.path.samestat(info, path.lstat()), "Workspace changed")
        return f
    except BaseException:
        f.close()
        raise


@contextmanager
def workspace(out, resume, check):
    """A private, single-writer prefix. Never open the requested output for writing."""
    require(
        out.name not in ("", ".", "..")
        and out.parent.is_dir()
        and not os.path.lexists(out),
        "Choose a new destination",
    )
    work = out.with_name("." + out.name + ".muse-assembly")
    if not resume:
        work.mkdir(mode=0o700)
    info = work.lstat()
    require(
        stat.S_ISDIR(info.st_mode)
        and info.st_uid == os.getuid()
        and stat.S_IMODE(info.st_mode) == 0o700,
        "Expected a private assembly folder",
    )
    file = work / "candidate"
    journal = work / "committed"
    with ExitStack() as stack:
        log = stack.enter_context(checked(journal, "r+" if resume else "x"))
        fcntl.flock(log, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if resume:
            # An interruption between chmod and the final link can leave a sealed file.
            with checked(file, "r") as probe:
                require(
                    log.readline(2048) == mark(out, probe),
                    "Partial belongs to a different build",
                )
                if stat.S_IMODE(os.fstat(probe.fileno()).st_mode) == 0o400:
                    os.fchmod(probe.fileno(), 0o600)
        handle = stack.enter_context(checked(file, "r+" if resume else "x"))
        token = mark(out, handle)
        if not resume:
            require(log.write(token) == len(token), "Short identity write")
            os.fsync(log.fileno())
        log.seek(0)
        require(log.readline(2048) == token, "Staging file replaced")
        ready = log.read(733)
        require(
            ready == b"." * len(ready) and len(ready) <= 732, "Invalid commit journal"
        )
        require(not os.path.lexists(work / "STOP"), "Assembly stopped")
        yield handle, log, len(ready)
        check()
        require(
            not os.path.lexists(work / "STOP")
            and os.path.samestat(info, work.lstat())
            and os.path.samestat(os.fstat(handle.fileno()), file.lstat())
            and os.path.samestat(os.fstat(log.fileno()), journal.lstat()),
            "Staging area changed",
        )
        private(os.fstat(handle.fileno()))
        os.fchmod(handle.fileno(), 0o400)
        os.link(file, out, follow_symlinks=False)
        file.unlink()
        journal.unlink()
    work.rmdir()


def on_disk(plan):
    yield plan["inputs"]["ista"]["prefix"], plan["header"]
    for row in plan["rows"]:
        yield row[4], row[8]


def recover(plan, handle, committed, check):
    """Reauthenticate every saved tensor. One uncommitted tail may be rewritten."""
    units = list(on_disk(plan))
    require(0 <= committed <= len(units), "More checkpoints than tensors")
    done = sum(n for n, _ in units[:committed])
    last = units[committed][0] if committed < len(units) else 0
    require(
        done <= core.snapshot(handle)[2] <= done + last,
        "Partial size differs from its journal",
    )
    reader = core.Reader({"part": handle}, check)
    pos = 0
    for length, digest in units[:committed]:
        h = hashlib.sha256()
        for a, b in core.slices(pos, length):
            h.update(reader("part", a, b))
        require(
            h.hexdigest() == digest,
            "A completed tensor changed. Keeping the partial file.",
        )
        pos += length
    require(handle.seek(pos) == done, "Resume seek failed")
    return max(0, committed - 1), done


def append_unit(handle, log, chunks, length, expected, check):
    seen = 0
    h = hashlib.sha256()
    for raw in chunks:
        check()
        h.update(raw)
        seen += len(raw)
        require(
            seen <= length and handle.write(raw) == len(raw), "Wrong payload extent"
        )
    require(
        seen == length and h.hexdigest() == expected, "Rebuilt payload digest differs"
    )
    # Both descriptors are unbuffered. A restarted process still rechecks the actual
    # file prefix independently. Disk damage or an inconsistent journal fails closed.
    require(log.write(b".") == 1, "Missing commit marker")


def build(
    plan,
    delta,
    out,
    fetch,
    check,
    *,
    resume=False,
    progress=lambda *_: None,
    after=lambda: None,
    patch,
):
    plan = bridge.route(plan, patch)
    with workspace(out, resume, check) as (handle, log, count):
        first, pos = recover(plan, handle, count, check)
        length, digest = plan["output"]
        require(
            shutil.disk_usage(out.parent).free >= length - pos + (4 << 30),
            "Insufficient assembly room",
        )
        read = sel.Selected(sel.schedule(plan, first), fetch, check)
        for k in core.DONORS:
            h = plan["inputs"][k]
            raw = read(k, 0, h["prefix"])
            require(
                core.sha(raw) == h["directory"], "Unexpected source directory for " + k
            )
            if k == "ista" and not count:
                header = core.directory(plan, raw)
                append_unit(handle, log, [header], len(header), plan["header"], check)
                del header
            del raw
        for i, row in enumerate(plan["rows"][first:], first + 1):
            name, k, start, n, extent, _, _, key, expected = row
            if name == core.EMBEDDING:
                chunks = bridge.corrected(patch, read)
            elif key is not None:
                chunks = (core.correction.difference(read(k, start, n), delta[key]),)
            else:
                chunks = (read(k, a, b) for a, b in core.slices(start, n))
            append_unit(handle, log, chunks, extent, expected, check)
            if i % 80 == 0 or i == len(plan["rows"]):
                os.fsync(handle.fileno())
                os.fsync(log.fileno())
                progress(i, handle.tell())
        totals = read.complete()
        check()
        os.fsync(handle.fileno())
        ref = core.snapshot(handle)
        require(ref[2] == length and handle.tell() == length, "Incomplete output")
        back = core.Reader({"out": handle}, check)
        h = hashlib.sha256()
        for start, n in core.slices(0, length):
            h.update(back("out", start, n))
        require(
            h.hexdigest() == digest and core.snapshot(handle) == ref,
            "Final file verification failed",
        )
        after()
        check()
    return {
        "sha256": digest,
        "output_bytes": length,
        "resumed_tensors": first,
        "bytes_read": totals,
    }


def rebuild(
    plan,
    delta,
    paths,
    output,
    check,
    *,
    resume=False,
    allow_remote=False,
    rate=4,
    patch,
):
    core.validate(plan, delta)
    missing = set(core.DONORS) - paths.keys()
    require(
        set(paths) <= set(core.DONORS) and (not missing or allow_remote),
        "Supply every donor locally or explicitly allow public reads",
    )
    with ExitStack() as stack:
        local, identities = {}, {}
        for k, path in paths.items():
            require(path.is_file() and not path.is_symlink(), "Select the real GGUF")
            f = stack.enter_context(
                os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb")
            )
            ids = core.snapshot(f)
            require(ids[2] == plan["inputs"][k]["size"], "Donor size differs for " + k)
            local[k] = f
            identities[k] = ids
        disk = core.Reader(local, check)
        remote = sel.remote(plan, check, rate) if missing else None

        def get(k, off, n):
            return (remote if k in missing else disk)(k, off, n)

        def after():
            for k, path in paths.items():
                core.same(local[k], path, identities[k])

        def progress(i, n):
            print(f"{i} tensors verified, {n / 1e9:.3f} GB assembled", flush=True)

        return build(
            plan,
            delta,
            output,
            get,
            check,
            resume=resume,
            progress=progress,
            after=after,
            patch=patch,
        )



RECIPE = Path(__file__).resolve().parent.parent / "recipe"
PINS = {
    "recipe.json": "4c06cc299ec241e2c0a90a0db1ac3b018e2399f1492a9329985f3e6ef9880d34",
    "Ora230-v1.musepatch": "1790489941b556d5e1971fb03157694e43eda39dc8ac59507d3c576df3e5767d",
    "Q3-input.musepatch": "eb7bd74db57b13c1336b76508e2d81c6131149675acd033be5a1ee3b861c5ca1",
}


def inputs():
    data = {}
    for name, expected in PINS.items():
        f = RECIPE / name
        require(f.is_file() and not f.is_symlink() and f.stat().st_size < 4 << 20, "Missing recipe data")
        data[name] = f.read_bytes()
        require(core.sha(data[name]) == expected, "Recipe data changed")
    delta = dict(core.correction.decode(data[core.PATCH]))
    plan = core.validate(json.loads(data[core.META]), delta)
    patch = bridge.parse(data[bridge.NAME], PINS[bridge.NAME])
    return plan, delta, patch


def main(argv):
    p = argparse.ArgumentParser(description=__doc__, prog="./muse-mac", allow_abbrev=False)
    p.add_argument("action", choices=("plan", "build"))
    for k in core.DONORS:
        p.add_argument("--" + k, type=Path, help="Existing local source GGUF")
    p.add_argument("--out", type=Path)
    p.add_argument("--resume", action="store_true")
    p.add_argument(
        "--fetch-public",
        action="store_true",
        help="Use anonymous Hub byte ranges for missing donors only",
    )
    p.add_argument("--mib-per-sec", type=int, default=4, choices=range(1, 17))
    a = p.parse_args(argv)
    plan, delta, patch = inputs()
    if a.action == "plan" and a.fetch_public:
        p.error("Only build accepts --fetch-public")
    paths = {k: getattr(a, k).expanduser() for k in core.DONORS if getattr(a, k)}
    report = sel.report(bridge.route(plan, patch))
    remote_bytes = sum(
        v["selected"] for k, v in report["donors"].items() if k not in paths
    )
    if a.action == "plan":
        print(
            json.dumps(
                {**report, "remote_if_fresh_build": remote_bytes},
                sort_keys=True,
                indent=2,
            )
        )
        return
    if a.out is None:
        p.error("Please specify a new --out")
    if remote_bytes and not a.fetch_public:
        p.error("Missing local donors. No download attempted. See --fetch-public")
    require(not os.path.lexists(a.out.expanduser()), "Choose a new output file")
    out = a.out.expanduser().absolute()
    stops = [
        Path(__file__).with_name("STOP"),
        out.parent / "STOP",
        out.with_name("." + out.name + ".muse-assembly") / "STOP",
        RECIPE / "STOP",
    ]

    def interrupt(*_):
        raise KeyboardInterrupt

    for sig in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, interrupt)
    with core.mac.lock():
        guard = core.mac.Monitor()
        for path in paths.values():
            guard.files[path] = core.mac.stamp(path)
        guard.tick(force=True)
        sample_at = 0.0
        peak = 0

        def check():
            nonlocal sample_at, peak
            guard.tick()
            now = time.monotonic()
            if now < sample_at:
                return
            sample_at = now + 0.4
            require(not any(os.path.lexists(f) for f in stops), "Assembly stopped")
            vm = core.mac.guard.vm()
            peak = max(peak, *core.mac.guard.memory(os.getpid()))
            require(
                peak < 850 * sel.MiB and vm["free"] + vm["files"] > 2.5 * 2**30,
                "Resource limit",
            )

        check()
        if remote_bytes:
            print(
                "Missing inputs will use anonymous public ranges. A fresh build needs",
                remote_bytes,
                "source bytes before retries.",
                flush=True,
            )
        result = rebuild(
            plan,
            delta,
            paths,
            out,
            check,
            resume=a.resume,
            allow_remote=a.fetch_public,
            rate=a.mib_per_sec,
            patch=patch,
        )
        print(json.dumps({**result, "worker_peak_mib": peak / sel.MiB}, sort_keys=True))
