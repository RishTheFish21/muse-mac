# SPDX-License-Identifier: Apache-2.0
"""Send one question to the local Muse preview. Uses only the standard library."""

from __future__ import annotations

import argparse
import http.client
import json
import os
import re
import stat
from pathlib import Path
from urllib.parse import urlsplit


def session(path):
    folder = path.parent.lstat()
    if (
        path.name != "session.json"
        or not stat.S_ISDIR(folder.st_mode)
        or folder.st_uid != os.getuid()
        or folder.st_mode & 0o077
    ):
        raise ValueError("Choose the private session file printed by serve.")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as src:
        info = os.fstat(fd)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_nlink != 1
            or info.st_mode & 0o077
            or info.st_uid != os.getuid()
            or info.st_size > 2048
        ):
            raise ValueError("Invalid session permissions.")
        record = json.loads(src.read(2049))
    port = urlsplit(record["base_url"]).port
    if (
        not port
        or record["base_url"] != f"http://127.0.0.1:{port}/v1"
        or record["model"] != "local"
        or not re.fullmatch(r"[A-Za-z0-9_-]{32,128}", record["api_key"])
    ):
        raise ValueError("Expected a local preview session.")
    return port, record["api_key"]


def ask(path, question):
    port, key = session(path)
    message = {
        "model": "local",
        "messages": [{"role": "user", "content": question}],
        "reasoning_effort": "low",
        "max_tokens": 1024,
        "stream": False,
    }
    client = http.client.HTTPConnection("127.0.0.1", port, timeout=360)
    try:
        client.request(
            "POST",
            "/v1/chat/completions",
            json.dumps(message),
            {"Authorization": "Bearer " + key, "Content-Type": "application/json"},
        )
        with client.getresponse() as response:
            if response.status != 200:
                raise SystemExit(f"Local API returned HTTP {response.status}.")
            first = json.loads(response.read(1 << 20))["choices"][0]
            content = first["message"]["content"]
            if (
                first.get("finish_reason") != "stop"
                or not isinstance(content, str)
                or not content.strip()
            ):
                raise SystemExit(
                    "Muse did not finish a visible reply within the token limit."
                )
            return "".join(c for c in content if c.isprintable() or c in "\t\n")
    finally:
        client.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("file", type=Path)
    parser.add_argument(
        "question", nargs="?", help="Omit to type a question after launch."
    )
    args = parser.parse_args()
    try:
        prompt = args.question if args.question is not None else input("Question › ")
        if not prompt.strip():
            raise SystemExit("Enter a question.")
        print(ask(args.file.expanduser(), prompt))
    except (
        OSError,
        KeyError,
        IndexError,
        TypeError,
        AttributeError,
        ValueError,
        http.client.HTTPException,
    ):
        raise SystemExit(
            "Check that the Muse session is running and the private file is valid."
        ) from None
    except (EOFError, KeyboardInterrupt):
        raise SystemExit(130) from None
