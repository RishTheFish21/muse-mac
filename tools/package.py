# SPDX-License-Identifier: Apache-2.0
"""Reproduce the launcher ZIP from public source files tracked by Git."""
import argparse
import hashlib
from pathlib import Path
import stat
import subprocess
import zipfile

ROOT = Path(__file__).resolve().parents[1]
EXE = {"muse-mac", "contribute", "tests/check_app.sh"}
FILES = {
    ".gitattributes", ".gitignore", ".github/ISSUE_TEMPLATE/mac-benchmark.md",
    "README.md", "RESULTS.md", "RESULTS.json", "CONTRIBUTING.md", "BUILD.md",
    "LICENSE", "NOTICE", "NOTICE-Ora", "USAGE_POLICY.md", "muse-results.png",
    "recipe/recipe.json", "recipe/PROVENANCE.md", "recipe/Ora230-v1.musepatch",
    "recipe/Q3-input.musepatch", "app/Muse.swift", "app/make_app.py",
    "tests/test_launcher.py", "tests/queue.swift", "tests/stub_server.py",
    "tools/draw.swift", "tools/package.py",
} | EXE | {"musekit/"+m+".py" for m in (
    "ask", "cli", "corrections", "desktop", "download", "embedding", "engine", "guard",
    "metrics", "models", "monitor", "ranges", "rebuild", "recipe", "reports", "runtime", "transport"
)}
LIST = "SHA256SUMS"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def main():
    cmd = argparse.ArgumentParser(description=__doc__)
    cmd.add_argument("--update-checksums",action="store_true")
    cmd.add_argument("--out",type=Path,help="Fresh ZIP filename, e.g. ../muse-mac-preview.zip")
    args = cmd.parse_args()
    tracked = set(subprocess.check_output(["git","ls-files","-z"],cwd=ROOT)
                  .decode("utf-8").strip("\0").split("\0"))
    if (tracked - {LIST}) != FILES:
        raise SystemExit("Review changes to the release file list before packaging.")
    contents = {}
    for name in sorted(FILES):
        p = ROOT / name
        info = p.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_size > 2**21
                or bool(info.st_mode & 0o111) != (name in EXE)):
            raise SystemExit(f"Unexpected file or permissions for {name}")
        contents[name] = p.read_bytes()
    expected = "".join(f"{digest(b)}  {n}\n" for n,b in contents.items()).encode("utf-8")
    listing = ROOT/LIST
    if listing.is_symlink():
        raise SystemExit("Use a regular checksum file.")
    if args.update_checksums:
        listing.write_bytes(expected)
    if listing.read_bytes() != expected:
        raise SystemExit("Checksum mismatch. Review your changes before regenerating.")
    contents[LIST] = expected
    print(f"Verified {len(FILES)} source files.")
    if args.out:
        if not args.out.name.endswith(".zip"):
            raise SystemExit("Use a new .zip filename.")
        with zipfile.ZipFile(args.out,"x",compression=zipfile.ZIP_DEFLATED,compresslevel=9) as archive:
            for name in sorted(contents):
                item = zipfile.ZipInfo("muse-mac/"+name)
                item.create_system = 3
                item.external_attr = (0o100755 if name in EXE else 0o100644) << 16
                archive.writestr(item,contents[name],compress_type=zipfile.ZIP_DEFLATED,compresslevel=9)
        with zipfile.ZipFile(args.out) as archive:
            if archive.testzip() is not None:
                raise SystemExit("Archive check failed")
        print(f"{digest(args.out.read_bytes())}  {args.out.name}")


if __name__ == "__main__":
    main()
