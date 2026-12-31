# SPDX-License-Identifier: Apache-2.0
"""Build the local app from reviewed sources, with no network or model loads."""
import json
import os
from pathlib import Path
import platform
import plistlib
import shutil
import subprocess
import sys
import tempfile

from models import MIXED, DRAFT
from runtime import installed

HERE = Path(__file__).resolve().parent
RUNTIME = HERE.parent / "musekit"
CLIENT = ("models.py", "runtime.py", "desktop.py", "metrics.py", "guard.py",
          "monitor.py", "engine.py")


def build(output, server, model, draft=None):
    if sys.platform != "darwin" or platform.machine() != "arm64" or int(platform.mac_ver()[0].split(".")[0]) < 14:
        raise ValueError("The app requires macOS 14 or newer on Apple silicon.")
    if output.suffix != ".app" or not output.parent.is_dir() or os.path.lexists(output):
        raise ValueError("Choose a new .app name in an existing directory with --out.")
    if subprocess.run(["/usr/bin/xcode-select", "-p"], capture_output=True).returncode:
        raise ValueError("Install Apple's developer tools with xcode-select --install.")
    server, _ = installed(server)
    model = model.expanduser().absolute()
    if model.suffix.lower() != ".gguf" or model.is_dir():
        model = model / MIXED.name
    if draft is not None:
        draft = draft.expanduser().absolute()
        if draft.is_dir():
            draft = draft / DRAFT.name
    output = output.parent.resolve() / output.name
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        stage = Path(tmp) / "Muse 30B.app"
        contents = stage / "Contents"
        resources = contents / "Resources"
        binary = contents / "MacOS/MuseChat"
        resources.mkdir(parents=True)
        binary.parent.mkdir()
        # Keep stable Homebrew symlinks so a patch upgrade doesn't strand the app.
        stable = Path("/opt/homebrew/bin/llama-server")
        executable = stable if stable.exists() and stable.samefile(server) else server
        python = Path(f"/opt/homebrew/bin/python{sys.version_info.major}.{sys.version_info.minor}")
        py = str(python) if python.exists() and python.samefile(sys.executable) else sys.executable
        config = dict(server=str(executable), python=py, initial=str(model),
                      draftInitial=str(draft) if draft is not None else None, draftBytes=DRAFT.size,
                      filename=MIXED.name, draftName=DRAFT.name, bytes=MIXED.size,
                      download="https://huggingface.co/" + MIXED.repo)
        (resources / "Settings.json").write_text(json.dumps(config))
        for file in CLIENT:
            shutil.copyfile(RUNTIME / file, resources / file)
        for file in ("LICENSE", "NOTICE", "NOTICE-Ora", "USAGE_POLICY.md"):
            shutil.copyfile(HERE.parent / file, resources / file)
        info = {
            "CFBundleDevelopmentRegion": "en",
            "CFBundleDisplayName": "Muse 30B",
            "CFBundleExecutable": binary.name,
            "CFBundleIconFile": "AppIcon",
            "CFBundleIdentifier": "local.modellab.muse30b",
            "CFBundleName": "Muse 30B",
            "CFBundlePackageType": "APPL",
            "CFBundleShortVersionString": "0.1.0",
            "CFBundleVersion": "1",
            "LSMinimumSystemVersion": "14.0",
            "NSHighResolutionCapable": True,
            "NSPrincipalClass": "NSApplication",
            "NSRemovableVolumesUsageDescription": "Use the local Muse model you selected.",
            "NSDownloadsFolderUsageDescription": "Read the GGUF you selected.",
            "NSDocumentsFolderUsageDescription": "Read the local model you selected.",
        }
        (contents / "Info.plist").write_bytes(plistlib.dumps(info))
        subprocess.run(["/usr/bin/xcrun", "swiftc", "-swift-version", "5", "-j", "1",
                        "-parse-as-library", "-target", "arm64-apple-macosx14.0",
                        str(HERE / "Muse.swift"), "-o", str(binary)], check=True)
        icons = Path(tmp) / "AppIcon.iconset"
        icons.mkdir()
        subprocess.run([str(binary), "--icons", str(icons)], check=True)
        subprocess.run(["/usr/bin/iconutil", "-c", "icns", str(icons), "-o",
                        str(resources / "AppIcon.icns")], check=True)
        subprocess.run(["/usr/bin/codesign", "--sign", "-", "--timestamp=none", str(stage)], check=True)
        subprocess.run(["/usr/bin/codesign", "--verify", "--strict", str(stage)], check=True)
        if os.path.lexists(output):
            raise FileExistsError(output)
        stage.rename(output)
    print(f"Built {output}. Open it and select the Mixed GGUF.")
