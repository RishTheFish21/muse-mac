# SPDX-License-Identifier: Apache-2.0
"""Run Muse Glimmer 1.5 30B Mixed on an Apple silicon Mac."""
from __future__ import annotations
import argparse
import errno
import http.client
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import metrics
from models import DEFAULT, MIXED, DRAFT
import monitor
import runtime

HELP = """Muse Glimmer 1.5 30B Mixed · Apple silicon

  ./muse-mac setup                           Check the Mac and llama-server
  ./muse-mac download [FOLDER] [--draft]     Resume a verified public download
  ./muse-mac check [MODEL] [--draft FILE]    Verify an existing file without loading it
  ./muse-mac chat [MODEL]                    Chat in Terminal
  ./muse-mac app [MODEL] [--draft FILE]      Build the optional native Mac app
  ./muse-mac serve [MODEL]                   Run a private loopback API
  ./muse-mac ask SESSION_FILE                Send a question to that API
  ./contribute --preview                     See report fields without running a model
  ./contribute [MODEL] --out test.json       Run a local compatibility test
  ./muse-mac review test.json                Inspect one saved report
  ./muse-mac reports FILE [FILE ...]         Compare reports offline
  ./muse-mac plan                            Inspect the reconstruction recipe
  ./muse-mac build --help                    Optional reconstruction from other GGUFs

MODEL can be a GGUF file or a folder. Default folder is ~/Models/Muse.
Add --draft after MODEL to use Meta's draft in that folder, or --draft FILE.
Only download and an explicit build --fetch-public can contact the Hub.
No messages or reports are uploaded. See README.md and CONTRIBUTING.md.
"""
FIELDS = """The optional local JSON records the chip, installed RAM, macOS and engine
versions, model and draft identities, context, status, startup memory, swap,
power, pressure and thermal state. It records load time, server memory peaks
and numeric measurements for up to three fixed prompts including token counts,
stop reasons, latency, draft acceptance and prefill and decode times.
No conversation, completion, name, path, key or serial number is recorded.
Hardware combinations may still be distinctive. Inspect every field before sharing.
Run ./contribute MODEL --out test.json to create a new local file."""


def expand(s):
    return Path(s).expanduser()


def parser():
    p = argparse.ArgumentParser(prog="./muse-mac", description=__doc__, allow_abbrev=False)
    group = p.add_subparsers(dest="mode", required=True)
    for mode, description in (
        ("setup", "Check your Mac and installed engine without loading a model."),
        ("download", "Download Mixed into this folder, resuming automatically."),
        ("app", "Compile a local Mac app with Apple's command line tools."),
        ("check", "Verify the complete SHA-256. No inference."),
        ("chat", "Chat here. Use /new to reset and /exit to quit."),
        ("serve", "Keep the local API running. Stop with Control-C."),
        ("probe", "Run a warmup and three short compatibility tests."),
        ("review", "Read a complete validated report."),
        ("fields", FIELDS),
    ):
        cmd = group.add_parser(mode, description=description, allow_abbrev=False)
        if mode == "download":
            cmd.add_argument("folder", nargs="?", type=expand, default=DEFAULT)
            cmd.add_argument("--draft", action="store_true", help="Also download the 1.88 GB draft.")
        if mode in ("setup", "app", "chat", "serve", "probe"):
            cmd.add_argument("--server", type=expand, help="Path to a trusted llama-server executable.")
        if mode in ("app", "chat", "serve", "probe", "check"):
            cmd.add_argument("model", nargs="?", default=DEFAULT, type=expand,
                             help="Mixed GGUF file or its directory. Default ~/Models/Muse.")
            if mode == "app":
                cmd.add_argument("--draft", type=expand, metavar="FILE",
                                 help="Optional initial location for the DFlash-2 toggle.")
            else:
                cmd.add_argument("--draft", nargs="?", const="", metavar="FILE",
                                 help="Use DFlash-2. Without FILE, look next to the target.")
        if mode == "probe":
            cmd.add_argument("--out", type=expand, help="New private JSON file. Omit to display only.")
        if mode == "app":
            cmd.add_argument("--out", type=expand, default=ROOT.parent / "Muse 30B.app",
                             help="Choose a new .app location. Default next to muse-mac.")
        if mode == "review":
            cmd.add_argument("file", type=expand)
    return p


def check_setup(server):
    watch = monitor.Monitor()
    print(f"{watch.host['chip']} · {watch.host['ram_mib']/1024:g} GiB · macOS {watch.host['macos']}")
    print(f"Python {sys.version.split()[0]} · {watch.start['headroom_mib']:,} MiB free plus file-backed")
    for extra in (0, DRAFT.size):
        need = (MIXED.size + extra + metrics.MIB - 1) // metrics.MIB + 512
        state = "ready" if need <= min(watch.start["headroom_mib"], watch.limit // metrics.MIB) else "low headroom"
        label = "With draft" if extra else "Solo"
        print(f"{label} · {need:,} MiB recommended at startup · {state}")
    if not watch.start["ac"]:
        print("Battery power. A running session stops after ten continuous minutes off power.")
    if shutil.disk_usage(tempfile.gettempdir()).free <= 11 * metrics.GIB:
        print("Storage warning. Free more than 11 GiB on the Mac's temporary volume.")
    exe, version = runtime.installed(server)
    print(f"llama-server {version} · development used 0.9.0")
    result = subprocess.run(runtime.engine.local_only([str(exe), "--help"]),
                            env=runtime.clean(), text=True, capture_output=True, timeout=30)
    help_text = result.stdout + result.stderr
    flags = runtime.command(exe, "large", "target.gguf", None, 12345, "key")[4:]
    if result.returncode or any(f not in help_text for f in flags if f.startswith("--")):
        raise ValueError("Some required llama-server flags are unavailable. See README.md.")
    if "draft-dflash" not in help_text or "--spec-draft-sampling" not in help_text:
        print("DFlash flags were not found. Try the solo profile first.")
    print("Setup check finished. No weights were opened. Muse support requires a compatible engine.")
    return 0


def main(argv):
    if not argv or argv[0] in ("help", "-h", "--help"):
        print(HELP)
        return 0
    if argv[0] in ("plan", "build"):
        import rebuild
        rebuild.main(argv)
        return 0
    if argv[0] == "reports":
        import reports
        return reports.main(argv[1:])
    if argv[0] == "ask":
        return subprocess.call([sys.executable, "-IBS", str(ROOT / "ask.py"), *argv[1:]])
    args = parser().parse_args(argv)
    if args.mode == "download":
        from download import download
        download(args.folder, args.draft)
        return 0
    if args.mode == "review":
        import reports
        record = reports.read(args.file)
        print(metrics.summary(record))
        print(json.dumps(record, indent=2, sort_keys=True))
        return 0
    if args.mode == "fields":
        print(FIELDS)
        return 0
    if hasattr(args, "server") and args.server is None:
        args.server = shutil.which("llama-server") or "/opt/homebrew/bin/llama-server"
        if not Path(args.server).is_file():
            raise ValueError("Install llama.cpp or provide --server /path/to/llama-server.")
    if args.mode == "setup":
        return check_setup(args.server)
    if args.mode == "app":
        sys.path.insert(0, str(ROOT.parent / "app"))
        from make_app import build
        build(args.out, args.server, args.model, args.draft)
        return 0
    return runtime.run(args)


def interrupt(*_):
    raise KeyboardInterrupt


def entry(argv):
    os.umask(0o077)
    for sig in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, interrupt)
    try:
        return main(argv)
    except KeyboardInterrupt:
        runtime.note("Stopped. Repeat the download command to resume, or use build --resume for a reconstruction.")
        return 130
    except monitor.Halt as error:
        runtime.note(runtime.REASONS.get(str(error), runtime.REASONS["monitor"]))
    except FileExistsError:
        runtime.note("That file already exists. Choose a new name.")
    except FileNotFoundError:
        runtime.note("Missing file or program. Check the drive, model and installed server.")
    except (RuntimeError, ValueError) as error:
        if argv and argv[0] == "review":
            runtime.note("Invalid report. Share only an unmodified probe JSON.")
        else:
            runtime.note(str(error))
    except OSError as error:
        message = {
            errno.EIO: "The drive reported an I/O error. Check its connection.",
            errno.ENOSPC: "The destination is full. Free some space on that drive.",
            errno.EROFS: "The destination is read-only. Choose a writable folder.",
            errno.EACCES: "Access denied. Check file permissions and macOS privacy settings.",
            errno.EPERM: "Operation denied. Check permissions and use a drive with hard links.",
            errno.EBUSY: "The selected resource is busy. Close other sessions first.",
        }.get(error.errno, f"System error {error.errno}. Check file access, storage and the engine.")
        runtime.note(message)
        if argv and argv[0] == "build":
            runtime.note("If the build started, keep its partial files and repeat with --resume.")
    except (KeyError, TypeError, RecursionError, OverflowError, http.client.HTTPException,
            subprocess.SubprocessError):
        runtime.note("Check permissions, file paths, free space and the selected engine.")
    return 1


if __name__ == "__main__":
    sys.exit(entry(sys.argv[1:]))
