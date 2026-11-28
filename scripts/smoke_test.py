#!/usr/bin/env python3
# SiYuan - https://github.com/siyuan-note/siyuan
# Copyright (c) 2020-present, b3log.org
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Check the five contract commands the QwenWork desktop client depends on.

This mirrors what the client does when it loads a CLI connector: ask for the
version, ask for auth status, and expect strict JSON on stdout. Run it before
submitting, and again after any change to cmd/siyuan.

Usage:
    python3 scripts/smoke_test.py
    python3 scripts/smoke_test.py --workspace "F:/SiYuan"   # also bind and list notebooks
"""

from __future__ import annotations

import argparse
import json
import platform
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def host_target() -> str:
    system = {"Windows": "windows", "Darwin": "darwin", "Linux": "linux"}.get(platform.system(), "linux")
    machine = {"AMD64": "amd64", "x86_64": "amd64", "ARM64": "arm64", "aarch64": "arm64"}.get(platform.machine(), "amd64")
    return f"{system}_{machine}"


def binary_path(target: str) -> Path:
    name = "siyuan.exe" if target.startswith("windows") else "siyuan"
    return ROOT / "bin" / target / name


class Checker:
    def __init__(self) -> None:
        self.failures = 0

    def ok(self, label: str, detail: str = "") -> None:
        print(f"  PASS  {label}" + (f" — {detail}" if detail else ""))

    def fail(self, label: str, detail: str) -> None:
        self.failures += 1
        print(f"  FAIL  {label} — {detail}")

    def run(self, binary: Path, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [str(binary), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )


def main() -> int:
    parser = argparse.ArgumentParser(description="Smoke-test the siyuan QwenWork CLI shim.")
    parser.add_argument("--workspace", help="also run auth init against this workspace")
    parser.add_argument("--target", default=host_target(), help="bin/<os>_<arch> to test")
    args = parser.parse_args()

    binary = binary_path(args.target)
    if not binary.is_file():
        print(f"error: {binary} not found; run python3 scripts/build_bin.py", file=sys.stderr)
        return 1

    print(f"testing {binary.relative_to(ROOT).as_posix()}")
    c = Checker()

    # 1. --version
    result = c.run(binary, "--version")
    out = result.stdout.strip()
    if result.returncode == 0 and out.startswith("siyuan version "):
        c.ok("--version", out)
    else:
        c.fail("--version", f"exit={result.returncode} stdout={out!r} stderr={result.stderr.strip()!r}")

    # 2. auth show --status must be strict JSON and exit 0 either way
    result = c.run(binary, "auth", "show", "--status")
    payload = None
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError:
        pass
    if payload is None:
        c.fail("auth show --status", f"stdout is not JSON: {result.stdout.strip()!r}")
    elif result.returncode != 0:
        c.fail("auth show --status", f"exit={result.returncode}, must be 0 for both states")
    elif payload.get("status") not in ("authorized", "unauthorized"):
        c.fail("auth show --status", f"unexpected status {payload.get('status')!r}")
    else:
        detail = payload["status"]
        if payload.get("reason"):
            detail += f" ({payload['reason']})"
        c.ok("auth show --status", detail)

    # 3. identity whoami
    result = c.run(binary, "identity", "whoami")
    try:
        who = json.loads(result.stdout)
    except json.JSONDecodeError:
        who = None
    if who is None:
        c.fail("identity whoami", f"stdout is not JSON: {result.stdout.strip()!r}")
    else:
        c.ok("identity whoami", str(who.get("identity")))

    # 4. auth init + a real read call, only when a workspace is given
    if args.workspace:
        result = c.run(binary, "auth", "init", "--workspace", args.workspace)
        try:
            init = json.loads(result.stdout)
        except json.JSONDecodeError:
            init = {}
        if init.get("status") == "authorized":
            c.ok("auth init", init.get("workspace", ""))
        else:
            c.fail("auth init", result.stdout.strip() or result.stderr.strip())

        result = c.run(binary, "notebook", "list", "-f", "json")
        try:
            notebooks = json.loads(result.stdout)
        except json.JSONDecodeError:
            notebooks = None
        if notebooks is None:
            c.fail("notebook list -f json", result.stderr.strip() or "stdout is not JSON")
        elif not notebooks:
            c.fail("notebook list -f json", "no notebooks; wrong workspace or empty workspace")
        else:
            c.ok("notebook list -f json", f"{len(notebooks)} notebook(s)")
    else:
        print("  SKIP  auth init / notebook list (pass --workspace to run them)")

    print()
    if c.failures:
        print(f"{c.failures} check(s) failed")
        return 1
    print("all checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
