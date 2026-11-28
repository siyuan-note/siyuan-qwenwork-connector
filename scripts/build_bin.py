#!/usr/bin/env python3
# SiYuan - https://github.com/siyuan-note/siyuan
# Copyright (c) 2020-present, b3log.org
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Cross-compile the `siyuan` shim into bin/<os>_<arch>/.

QwenWork picks the desktop executable from an ``<os>_<arch>`` directory, so the
output layout is fixed. Only build platforms you can actually verify: the
platform rejects connectors that claim untested targets.

Usage:
    python3 scripts/build_bin.py                          # windows_amd64 on Windows, darwin_arm64 on macOS
    python3 scripts/build_bin.py -t windows_amd64,darwin_arm64
    python3 scripts/build_bin.py -t all
"""

from __future__ import annotations

import argparse
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BIN_DIR = ROOT / "bin"
PACKAGE = "./cmd/siyuan"

TARGETS = {
    "windows_amd64": ("windows", "amd64"),
    "windows_arm64": ("windows", "arm64"),
    "darwin_amd64": ("darwin", "amd64"),
    "darwin_arm64": ("darwin", "arm64"),
    "linux_amd64": ("linux", "amd64"),
    "linux_arm64": ("linux", "arm64"),
}


def host_target() -> str:
    system = {"Windows": "windows", "Darwin": "darwin", "Linux": "linux"}.get(platform.system(), "linux")
    machine = {"AMD64": "amd64", "x86_64": "amd64", "ARM64": "arm64", "aarch64": "arm64"}.get(platform.machine(), "amd64")
    return f"{system}_{machine}"


def build_one(target: str) -> Path:
    goos, goarch = TARGETS[target]
    name = "siyuan.exe" if goos == "windows" else "siyuan"
    out_dir = BIN_DIR / target
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / name

    env = dict(os.environ)
    env.update({"GOOS": goos, "GOARCH": goarch, "CGO_ENABLED": "0"})
    cmd = [
        "go", "build",
        "-trimpath",
        "-ldflags", "-s -w",
        "-o", str(out),
        PACKAGE,
    ]
    print(f"build {target}: {' '.join(cmd)}")
    subprocess.run(cmd, cwd=ROOT, env=env, check=True)
    print(f"  -> {out.relative_to(ROOT).as_posix()} ({out.stat().st_size} bytes)")
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description="Cross-compile the siyuan CLI shim.")
    parser.add_argument("-t", "--targets", default="",
                        help="comma separated os_arch list, or 'all' (default: current platform)")
    parser.add_argument("--clean", action="store_true", help="remove bin/ before building")
    args = parser.parse_args()

    if shutil.which("go") is None:
        print("error: go toolchain not found in PATH", file=sys.stderr)
        return 1

    if args.clean and BIN_DIR.is_dir():
        shutil.rmtree(BIN_DIR)

    if not args.targets:
        targets = [host_target()]
    elif args.targets == "all":
        targets = list(TARGETS)
    else:
        targets = [t.strip() for t in args.targets.split(",") if t.strip()]

    unknown = [t for t in targets if t not in TARGETS]
    if unknown:
        print(f"error: unknown targets {unknown}; known: {sorted(TARGETS)}", file=sys.stderr)
        return 1

    for target in targets:
        build_one(target)
    return 0


if __name__ == "__main__":
    sys.exit(main())
