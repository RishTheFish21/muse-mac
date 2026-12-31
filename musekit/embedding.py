# SPDX-License-Identifier: Apache-2.0
"""Recover an exact Q3_K input table from the much smaller compatible donor table.

All edits are in the file domain. No numeric codec, approximation, or inference
change. Both complete tables are hashed separately and the plan pins the output.
"""

from __future__ import annotations

import hashlib
import struct
from typing import NamedTuple

import recipe as c

require = c.require
MAGIC = b"MG15Q3\x00\x01"
NAME = "Q3-input.musepatch"
SOURCE = "3d92cb1b2f6f052e5a6457512ea75418cb262158792f355cd65bc833cb40f633"
COUNT = 35
BATCH = 512


class Bridge(NamedTuple):
    at: int
    edits: dict[int, bytes]


def size():
    return len(MAGIC) + 8 + COUNT * (4 + c.PER_ROW)


def batches():
    for i in range(0, c.V, BATCH):
        yield i, min(BATCH, c.V - i) * c.PER_ROW


def register(at, edits):
    require(
        type(at) is int and at > 0 and at % 32 == 0 and len(edits) == COUNT,
        "Unexpected patch dimensions",
    )
    data = bytearray(MAGIC + struct.pack("<Q", at))
    last = -1
    for i, mask in edits.items():
        require(
            type(i) is int and last < i < c.V and len(mask) == c.PER_ROW and any(mask),
            "Invalid patch row",
        )
        data.extend(struct.pack("<I", i))
        data.extend(mask)
        last = i
    return bytes(data)


def parse(blob, seal=None):
    require(
        len(blob) == size()
        and blob.startswith(MAGIC)
        and (seal is None or c.sha(blob) == seal),
        "Wrong packed-table patch",
    )
    at = struct.unpack_from("<Q", blob, len(MAGIC))[0]
    data = blob[len(MAGIC) + 8 :]
    edits = dict(struct.iter_unpack(f"<I{c.PER_ROW}s", data))
    require(register(at, edits) == blob, "Noncanonical row edits")
    return Bridge(at, edits)


def xor(a, b):
    return bytes(x ^ y for x, y in zip(a, b, strict=True))


def route(plan, patch):
    """Alter one input source only. Keep the validated target directory and digests."""
    register(*patch)
    rows = [list(row) for row in plan["rows"]]
    names = [r for r in rows if r[0] == c.EMBEDDING]
    require(
        len(names) == 1
        and names[0][1] == "ista"
        and names[0][3] == 2 * c.W * c.V
        and names[0][4] == c.PER_ROW * c.V
        and names[0][6:] == [11, None, c.PACKED],
        "Wrong original table entry",
    )
    row = names[0]
    hdr = plan["inputs"]["unsloth"]
    end = patch.at + row[4]
    require(
        hdr["prefix"] <= patch.at < end <= hdr["size"]
        and all(
            o != "unsloth" or start >= end or start + n <= patch.at
            for _, o, start, n, *_ in rows
        ),
        "Unsafe alternate table range",
    )
    row[1:4] = ["unsloth", patch.at, row[4]]
    return {**plan, "rows": rows}


def corrected(patch, read):
    # Emit a batch at a time. The writer commits the tensor only after the two
    # digests below and its own independent per-tensor digest succeed.
    source = hashlib.sha256()
    result = hashlib.sha256()
    used = 0
    for i, n in batches():
        raw = read("unsloth", patch.at + i * c.PER_ROW, n)
        require(len(raw) == n, "Short table batch")
        source.update(raw)
        out = bytearray(raw)
        for j, mask in patch.edits.items():
            off = (j - i) * c.PER_ROW
            if 0 <= off < n:
                out[off : off + c.PER_ROW] = xor(out[off : off + c.PER_ROW], mask)
                used += 1
        result.update(out)
        yield out
    require(
        source.hexdigest() == SOURCE
        and used == COUNT
        and result.hexdigest() == c.PACKED,
        "Alternate input does not reproduce the approved table",
    )
