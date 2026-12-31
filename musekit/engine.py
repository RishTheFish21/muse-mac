# SPDX-License-Identifier: Apache-2.0
"""Run the tested llama.cpp profile with loopback-only networking."""
import re
import subprocess

PROMPT_DATE = "2026-12-29"

LOCAL_ONLY = (
    "(version 1)(allow default)"
    '(deny network-outbound (remote ip "*:*"))'
    '(allow network-outbound (remote ip "localhost:*"))'
    '(deny network-outbound (literal "/private/var/run/mDNSResponder"))'
)


def local_only(argv):
    return ["/usr/bin/sandbox-exec", "-p", LOCAL_ONLY, *argv]


def version(server, env):
    """The first version number the program prints. A later one may be an update notice."""
    done = subprocess.run(
        local_only([server, "--version"]),
        capture_output=True,
        text=True,
        timeout=60,
        env=env,
    )
    found = re.search(r"\d+\.\d+(?:\.\d+)*", done.stdout + "\n" + done.stderr)
    if done.returncode or not found:
        raise RuntimeError("The server did not report its version")
    return found.group()
