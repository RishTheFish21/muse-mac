# SPDX-License-Identifier: Apache-2.0
"""Verify and apply the packed row differences in the release recipe."""
import hashlib
import struct
import zlib
from models import DONOR_FILES

MAGIC = b"MG15ORA230\x00\x01"
BLOCKS = 104
SIZE = 6656 * 4
EXPANDED = BLOCKS * (8 + SIZE)
CHANGED = 692208
# Digest covers the ordered offsets and the byte planes, independent of zlib versions.
DELTA = "55b03624b2bb62c2a1ef952a1eabf047c60a981e31bd1404b75ff45b54ca54ef"


def require(ok, message="Invalid Ora230 correction data."):
    if not ok:
        raise ValueError(message)


def difference(a, b):
    require(len(a) == len(b) == SIZE)
    return bytes(x ^ y for x, y in zip(a, b, strict=True))


def undo(buf):
    require(len(buf) == SIZE)
    out = bytearray(SIZE)
    for i in range(4):
        out[i::4] = buf[i * (SIZE // 4) : (i + 1) * (SIZE // 4)]
    return bytes(out)


def decode(content):
    require(0 < len(content) <= EXPANDED + 8192 and content.startswith(MAGIC))
    codec = zlib.decompressobj()
    try:
        data = codec.decompress(content[len(MAGIC) :], EXPANDED + 1)
    except zlib.error as error:
        raise ValueError("Unreadable Ora230 patch.") from error
    require(codec.eof and not codec.unused_data and not codec.unconsumed_tail)
    require(len(data) == EXPANDED and hashlib.sha256(data).hexdigest() == DELTA)
    total = DONOR_FILES["ora25"][0]
    require(total == DONOR_FILES["ora230"][0])
    pieces = []
    changed = 0
    last = 32
    for i in range(0, EXPANDED, SIZE + 8):
        (offset,) = struct.unpack_from("<Q", data, i)
        require(last <= offset <= total - SIZE and offset % 32 == 0)
        buf = undo(data[i + 8 : i + 8 + SIZE])
        count = sum(v != 0 for (v,) in struct.iter_unpack("<I", buf))
        require(count > 0)
        changed += count
        last = offset + SIZE
        pieces.append((offset, buf))
    require(len(pieces) == BLOCKS and changed == CHANGED)
    return pieces
