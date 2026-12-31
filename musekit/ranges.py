# SPDX-License-Identifier: Apache-2.0
"""Plan and read exactly the donor bytes required by the pinned Muse Mixed recipe.

The default data source is external to this module. No network access at import,
planning or testing. The CLI only enables anonymous HTTP for explicitly missing files.
"""

from __future__ import annotations

import time
from collections import deque
from urllib.parse import urlsplit

import recipe as core

require = core.require
WINDOW = 32 << 20
MiB = 1 << 20


def entries(plan):
    files = {}
    for k, url in core.SOURCES.items():
        u = urlsplit(url)
        parts = u.path.split("/")
        require(
            u.scheme == "https"
            and u.netloc == "huggingface.co"
            and not u.query
            and not u.fragment
            and len(parts) == 6
            and parts[3] == "blob"
            and len(parts[4]) == 40
            and all(s in "0123456789abcdef" for s in parts[4]),
            "Unknown source revision",
        )
        files[k] = {
            "repo": "/".join(parts[1:3]),
            "revision": parts[4],
            "path": parts[5],
            "bytes": plan["inputs"][k]["size"],
        }
    return files


def coalesce(pieces, size, limit=WINDOW):
    """Fuse adjacent requested bytes, in consumption order. Never bridge a gap."""
    require(type(limit) is int and 0 < limit <= WINDOW, "Invalid request cap")
    out = []
    for start, length in pieces:
        require(
            type(length) is int and length > 0 and 0 <= start <= size - length,
            "Invalid source extent",
        )
        while length:
            if out and out[-1][0] + out[-1][1] == start and out[-1][1] < limit:
                old, n = out.pop()
                add = min(limit - n, length)
                out.append((old, n + add))
            else:
                add = min(limit, length)
                out.append((start, add))
            start += add
            length -= add
    return out


def schedule(plan, first=0, limit=WINDOW):
    require(type(first) is int and 0 <= first <= len(plan["rows"]), "Bad resume index")
    pieces = {k: [(0, plan["inputs"][k]["prefix"])] for k in core.DONORS}
    for _, owner, off, size, *_ in plan["rows"][first:]:
        pieces[owner].append((off, size))
    return {k: coalesce(v, plan["inputs"][k]["size"], limit) for k, v in pieces.items()}


def report(plan, first=0):
    jobs = schedule(plan, first)
    totals = {
        k: {
            "size": plan["inputs"][k]["size"],
            "requests": len(v),
            "selected": sum(x[1] for x in v),
        }
        for k, v in jobs.items()
    }
    return {
        "donors": totals,
        "selected": sum(t["selected"] for t in totals.values()),
        "requests": sum(t["requests"] for t in totals.values()),
        "donor_bytes": sum(t["size"] for t in totals.values()),
        "target_bytes": plan["output"][0],
    }


class Selected:
    """One forward buffer per donor. A partial range can supply many tensor slices."""

    def __init__(self, jobs, fetch, check):
        self.pending = {k: deque(v) for k, v in jobs.items()}
        self.active = {}
        self.totals = {k: 0 for k in jobs}
        self.fetch = fetch
        self.check = check

    def __call__(self, k, start, n):
        require(
            k in self.pending and type(n) is int and 0 < n <= core.MAX_HEADER,
            "Unexpected read",
        )
        result = bytearray()
        while len(result) < n:
            self.check()
            if k not in self.active:
                require(self.pending[k], "Source exhausted")
                pos, length = self.pending[k][0]
                require(start == pos, "Unexpected request order")
                data = self.fetch(k, pos, length)
                require(len(data) == length, "Truncated or oversized range")
                self.pending[k].popleft()
                self.totals[k] += length
                self.active[k] = (pos, memoryview(data))
            pos, view = self.active[k]
            require(start == pos, "Source cursor mismatch")
            used = min(len(view), n - len(result))
            result.extend(view[:used])
            start += used
            if used == len(view):
                del self.active[k]
            else:
                self.active[k] = (start, view[used:])
        return result

    def complete(self):
        require(not self.active and not any(self.pending.values()), "Unused donor data")
        return dict(self.totals)


def remote(plan, check, mib_per_sec=4):
    """Only called when explicitly requested. The existing Hub reader checks each range."""
    import transport as net

    require(
        type(mib_per_sec) is int and 1 <= mib_per_sec <= 16, "Invalid transfer rate"
    )
    sources = entries(plan)
    # read_range calls its guard immediately before each <=1 MiB read.
    # No saved-up credit across retries, server stalls, or model conversion work.
    next_read = 0.0

    def pace():
        nonlocal next_read
        check()
        while (left := next_read - time.monotonic()) > 0:
            time.sleep(min(0.2, left))
            check()
        next_read = time.monotonic() + net.BUFSIZE / (mib_per_sec * MiB)

    def one(entry, start, n, stop):
        return net.read_range(entry, start, n, pace)

    def get(k, off, n):
        return net.obtain(sources[k], off, n, check, reader=one)

    return get
