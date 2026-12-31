# SPDX-License-Identifier: Apache-2.0
"""Resume anonymous downloads from pinned public revisions. No Hub login required."""
from __future__ import annotations

import errno
import fcntl
import hashlib
import http.client
import os
from pathlib import Path
import shutil
import stat
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.request import build_opener, Request

from models import MIXED, DRAFT
from transport import Redirect, trusted

MIB = 1 << 20
BLOCK = 4 * MIB


def require(test, hint):
    if not test:
        raise ValueError(hint)


def validate_response(response, start, size):
    require(trusted(response.geturl()), "The Hub redirected to an unexpected host.")
    require(response.headers.get("Content-Encoding", "identity") == "identity",
            "Unexpected compressed HTTP response.")
    if start or response.status == 206:
        require(response.status == 206 and
                response.headers.get("Content-Range") == f"bytes {start}-{size-1}/{size}",
                "Server did not honor the requested range. The partial file was preserved.")
    else:
        require(response.status == 200, "Unexpected response from the Hub.")
    length = response.headers.get("Content-Length")
    require(length is None or length == str(size-start), "Unexpected download length.")


def verify(path, item):
    """Read the file back before making it visible under the public filename."""
    before = path.lstat()
    require(stat.S_ISREG(before.st_mode) and before.st_size == item.size,
            f"Expected a {item.size:,}-byte regular file named {item.name}.")
    h = hashlib.sha256()
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
        require(os.path.samestat(before, os.fstat(f.fileno())), "File changed during verification.")
        while block := f.read(BLOCK):
            h.update(block)
    after = path.lstat()
    require(os.path.samestat(before, after) and before.st_mtime_ns == after.st_mtime_ns
            and h.hexdigest() == item.digest,
            f"Checksum failed for {path.name}. Move that file aside before trying again.")


def transfer(file, item, open_url, progress):
    start = file.seek(0, os.SEEK_END)
    if start == item.size:
        return
    require(0 <= start < item.size, "Oversized partial file. Move it aside before retrying.")
    headers = {"Accept-Encoding": "identity", "User-Agent": "ModelLab-Muse/0.1"}
    if start:
        headers["Range"] = f"bytes={start}-"
    request = Request(item.url, headers=headers)
    with open_url(request, timeout=60) as response:
        validate_response(response, start, item.size)
        pos = start
        while pos < item.size:
            block = response.read(min(BLOCK, item.size-pos))
            if not block:
                raise ConnectionError("Incomplete response")
            require(len(block) <= item.size - pos, "Unexpected response size.")
            if file.write(block) != len(block):
                raise OSError("Incomplete local write")
            pos += len(block)
            progress(pos)
        require(not response.read(1), "Unexpected trailing data.")


def collect(directory, item, *, open_url=None, sleep=time.sleep):
    dest = directory / item.name
    if os.path.lexists(dest):
        print(f"Checking existing {dest.name}…", file=sys.stderr)
        verify(dest, item)
        return dest
    partial = dest.with_name("." + dest.name + ".part")
    flags = os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK
    if os.path.lexists(partial):
        require(stat.S_ISREG(partial.lstat().st_mode), "Use a regular partial file.")
    with os.fdopen(os.open(partial, flags, 0o600), "r+b", buffering=0) as f:
        info = os.fstat(f.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_uid == os.getuid(),
                "Unexpected partial file. Use your own download directory.")
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError("Another download owns the partial file.") from exc
        require(shutil.disk_usage(directory).free >= item.size-info.st_size + 512*MIB,
                "Free more space on the download drive or choose a different folder.")
        opener = open_url or build_opener(Redirect()).open
        last = -10.0

        def progress(pos):
            nonlocal last
            now = time.monotonic()
            if now-last >= 3 or pos == item.size:
                print(f"{item.name}   {pos/item.size:6.1%}   {pos/1e9:.2f} / {item.size/1e9:.2f} GB",
                      file=sys.stderr, flush=True)
                last = now

        for attempt in range(4):
            try:
                transfer(f, item, opener, progress)
                break
            except HTTPError as error:
                error.close()
                if error.code not in (408, 429, 500, 502, 503, 504):
                    raise ValueError(f"Hub returned HTTP {error.code}. Check the release link.") from None
            except (ConnectionError, TimeoutError, URLError, http.client.IncompleteRead):
                pass
            if attempt == 3:
                raise ValueError("Download paused. Repeat the command to resume.")
            print("Connection interrupted. Resuming…", file=sys.stderr)
            sleep(2**attempt)
        os.fsync(f.fileno())
        print("Checking the complete SHA-256…", file=sys.stderr)
        verify(partial, item)
        require(os.path.samestat(partial.lstat(), info), "The download file changed.")
        # A hard link provides atomic no-replace installation on APFS.
        try:
            os.link(partial, dest, follow_symlinks=False)
        except OSError as exc:
            if exc.errno in (errno.ENOTSUP, errno.EPERM, errno.EOPNOTSUPP):
                raise ValueError("Download verified. This drive lacks hard links. "
                                 f"Rename {partial.name} to {dest.name} in Finder.") from None
            raise
        partial.unlink()
    return dest


def download(folder, draft):
    folder = Path(folder).expanduser()
    if folder.is_absolute() and len(folder.parts) >= 3 and folder.parts[1] == "Volumes":
        require(Path(*folder.parts[:3]).is_mount(), "Reconnect the selected drive.")
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    root = folder.resolve(strict=True)
    for item in ((MIXED, DRAFT) if draft else (MIXED,)):
        print("Verified", collect(root, item), flush=True)
