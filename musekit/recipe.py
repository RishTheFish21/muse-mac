# SPDX-License-Identifier: Apache-2.0
"""Validate the compressed source layout, patches and repacked GGUF directory."""
from __future__ import annotations
import hashlib
import itertools
import os
import stat
import struct
import time
import monitor as mac
import corrections as correction
from models import DONOR_FILES, MIXED

VERSION = "muse-large-direct-v1"
TARGET = MIXED.identity
DONORS = ("ista", "ora25", "unsloth")
SOURCES = {
    "ista": "https://huggingface.co/ISTA-DASLab/Muse-Glimmer-1.5-30B-GSQ-RCO-GGUF/blob/910b6e20c9764098ef08b708df2e2be98a3c8394/Muse-Glimmer-1.5-30B-GSQ-RCO-IQ2_XS.gguf",
    "ora25": "https://huggingface.co/oracomputing/Muse-Glimmer-1.5-30B-Ora-GGUF/blob/58f7004c2a7fec4c466aa8ea4522209f01e1b626/Muse-Glimmer-1.5-30B-Ora-2.5bpw.gguf",
    "unsloth": "https://huggingface.co/unsloth/Muse-Glimmer-1.5-30B-GGUF/blob/3fd47b689ebdc2e160b537717cae869a85e1811a/Muse-Glimmer-1.5-30B-UD-IQ2_XXS.gguf",
}
EMBEDDING = "token_embd.weight"
ORIGINAL = "629fb9df82150286ac8fbfa550388a8e90c89297e0672c1eccdb1ba99fe27fec"
PACKED = "77a948910fa0fb6a96c60ad8d495974c0b790506f4341ae92936b9f3d52bfdfb"
V, W, TILE = 202048, 6656, 128
PER_ROW = 2860
BLOCK = 4 << 20
MAX_HEADER = 32 << 20
META = "recipe.json"
PATCH = "Ora230-v1.musepatch"
RATE = 80 << 20


def require(value, reason):
    if not value:
        raise ValueError(reason)


def sha(buf):
    return hashlib.sha256(buf).hexdigest()


def valid(s):
    return type(s) is str and len(s) == 64 and all(c in "0123456789abcdef" for c in s)


def norm_names():
    return {
        f"blk.{i}.{part}.weight"
        for i in range(52)
        for part in ("post_attention_norm", "post_ffw_norm")
    }


def sizes():
    for row in range(0, V, TILE):
        yield min(V - row, TILE) * W * 2


def validate(plan, deltas):
    require(
        plan["version"] == VERSION
        and plan["output"] == list(TARGET)
        and len(plan["rows"]) == 731
        and set(plan["inputs"]) == set(DONORS)
        and valid(plan["header"])
        and len(plan["tiles"]) == len(list(sizes()))
        and all(valid(s) for s in plan["tiles"]),
        "Unknown recipe",
    )
    for k in DONORS:
        h = plan["inputs"][k]
        require(
            (h["size"], h["sha"]) == DONOR_FILES[k]
            and valid(h["directory"])
            and type(h["prefix"]) is int
            and 24 < h["prefix"] <= MAX_HEADER,
            "Changed source identity",
        )
    header = plan["inputs"]["ista"]["prefix"]
    names = set()
    changed = set()
    offsets = set()
    parts = {k: [] for k in DONORS}
    total = header
    cursor = 24
    for row in plan["rows"]:
        name, owner, start, count, extent, where, kind, key, expected = row
        require(
            name not in names
            and owner in parts
            and valid(expected)
            and all(type(t) is int for t in (start, count, extent, where, kind))
            and plan["inputs"][owner]["prefix"]
            <= start
            < start + count
            <= DONOR_FILES[owner][0]
            and cursor <= where <= header - 12
            and 0 <= kind < 256
            and extent > 0
            and start % 32 == count % 32 == extent % 32 == 0,
            "Bad tensor route",
        )
        names.add(name)
        cursor = where + 12
        parts[owner].append((start, start + count))
        total += extent
        if name == EMBEDDING:
            require(
                (owner, count, extent, kind, key, expected)
                == ("ista", 2 * W * V, PER_ROW * V, 11, None, PACKED),
                "Unexpected table",
            )
        else:
            require(count == extent, "Mismatched matrix sizes")
            if key is not None:
                require(
                    owner == "ista"
                    and type(key) is int
                    and key in deltas
                    and key not in offsets
                    and len(deltas[key]) == count == correction.SIZE
                    and kind == 0,
                    "Unrecognized normalization edit",
                )
                changed.add(name)
                offsets.add(key)
    require(
        total == TARGET[0]
        and EMBEDDING in names
        and changed == norm_names()
        and offsets == set(deltas),
        "Incomplete recipe",
    )
    for ranges in parts.values():
        windows = sorted(ranges)
        require(
            windows and all(y <= z for (_, y), (z, _) in itertools.pairwise(windows)),
            "Repeated source ranges",
        )
    return plan


def slices(start, length, size=BLOCK):
    require(start >= 0 and size > 0 and length > 0, "Bad extent")
    for offset in range(0, length, size):
        yield start + offset, min(size, length - offset)


def directory(plan, source):
    out = bytearray(source)
    pos = len(out)
    for row in plan["rows"]:
        _, _, _, _, length, at, kind, _, _ = row
        struct.pack_into("<IQ", out, at, kind, pos - len(out))
        pos += length
    require(sha(out) == plan["header"], "Directory reconstruction differs")
    return out


def snapshot(file):
    s = os.fstat(file.fileno())
    require(stat.S_ISREG(s.st_mode), "Expected a regular GGUF")
    return (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns)


def same(file, path, identity):
    require(
        snapshot(file) == identity
        and not path.is_symlink()
        and os.path.samestat(os.fstat(file.fileno()), path.stat()),
        "A selected file changed",
    )


class Reader:
    """Use the same bounded rate for donor reads and final readback."""

    def __init__(self, files, check):
        self.files = files
        self.check = check
        self.bytes = {k: 0 for k in files}

    def __call__(self, k, offset, n):
        self.check()
        before = time.monotonic()
        raw = os.pread(self.files[k].fileno(), n, offset)
        require(len(raw) == n, "Short input")
        self.bytes[k] += n
        delay = n / RATE - (time.monotonic() - before)
        if delay > 0:
            time.sleep(delay)
        return raw
