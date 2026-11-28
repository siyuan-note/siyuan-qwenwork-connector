#!/usr/bin/env python3
"""Emulate the desktop client's install-time checks for a CLI connector ZIP.

The client unpacks the uploaded package and runs a fixed set of structural
checks before it will register any command. Failing one aborts the install with
a message that says nothing about which rule broke, so the same checks are
replayed here while the package can still be edited.

Usage:
    python3 scripts/verify_install_zip.py dist/siyuan-qwenwork-cli-1.0.0.zip
"""

import argparse
import json
import re
import sys
import zipfile

PLATFORM_DIRS = {
    "bin/darwin_arm64",
    "bin/darwin_amd64",
    "bin/windows_amd64",
    "bin/windows_arm64",
    "bin/linux_amd64",
    "bin/linux_arm64",
}
MANIFEST_SUFFIX = ".qwenwork-plugin/plugin.json"
ENTRYPOINT_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,126}$")
MAX_ENTRIES = 2048


def safe_relative(name: str) -> bool:
    if "\\" in name or name.startswith("/"):
        return False
    parts = name.rstrip("/").split("/")
    return all(
        part and part not in (".", "..") and not re.search(r'[<>:"|?*]', part)
        for part in parts
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("zip_path")
    parser.add_argument("--name", default="siyuan")
    parser.add_argument("--version", default="1.0.0")
    parser.add_argument("--platform", default="windows_amd64")
    args = parser.parse_args()

    problems = []
    with zipfile.ZipFile(args.zip_path) as archive:
        infos = archive.infolist()
        files = [i.filename for i in infos if not i.filename.endswith("/")]

        if len(infos) > MAX_ENTRIES:
            problems.append(f"too many entries: {len(infos)} > {MAX_ENTRIES}")
        for name in files:
            if not safe_relative(name):
                problems.append(f"unsafe path: {name}")

        manifests = [f for f in files if re.search(r"(^|/)\.qwenwork-plugin/plugin\.json$", f)]
        if len(manifests) != 1:
            problems.append(f"expected exactly one plugin.json, found {len(manifests)}")
            return report(problems)
        manifest_path = manifests[0]
        if not re.match(r"^(?:[^/]+/)?\.qwenwork-plugin/plugin\.json$", manifest_path):
            problems.append(f"manifest nested deeper than one level: {manifest_path}")
            return report(problems)

        # A package wrapped in a top level directory must keep every file inside it.
        root = manifest_path[: -len(MANIFEST_SUFFIX)]
        if root:
            prefix = root.rstrip("/") + "/"
            stray = [f for f in files if not f.startswith(prefix)]
            if stray:
                problems.append(f"files outside package root {prefix}: {stray[:3]}")
        rel = [f[len(root):] if root else f for f in files]

        manifest = json.loads(archive.read(manifest_path).decode("utf-8"))
        for key in ("name", "version", "skills"):
            if key not in manifest:
                problems.append(f"plugin.json missing {key}")
        if manifest.get("name") != args.name:
            problems.append(
                f"plugin.json name {manifest.get('name')!r} != server_key {args.name!r}"
            )
        if manifest.get("version") != args.version:
            problems.append(
                f"plugin.json version {manifest.get('version')!r} != form version {args.version!r}"
            )

        skills = manifest.get("skills") or []
        if not isinstance(skills, list) or not skills:
            problems.append("plugin.json skills must be a non-empty array")
        for entry in skills:
            resolved = entry[2:] if entry.startswith("./") else entry
            if not resolved.endswith("/SKILL.md"):
                problems.append(f"skill entry must end with /SKILL.md: {entry!r}")
            elif resolved not in rel:
                problems.append(f"skill entry not found in package: {entry!r}")

        # Entrypoints must sit directly inside the platform directory, exactly one file.
        platform_dir = f"bin/{args.platform}/"
        if platform_dir.rstrip("/") not in PLATFORM_DIRS:
            problems.append(f"unsupported platform directory: {platform_dir}")
        else:
            candidates = [
                f for f in rel
                if f.startswith(platform_dir) and "/" not in f[len(platform_dir):]
            ]
            if not candidates:
                problems.append(f"no entrypoint in {platform_dir}")
            for candidate in candidates:
                command = candidate[len(platform_dir):]
                looks_like_command = command.lower().endswith(".exe") if args.platform.startswith("windows") else True
                if not looks_like_command:
                    problems.append(f"windows entrypoint must be .exe: {command}")
                    continue
                stem = command[:-4] if args.platform.startswith("windows") else command
                if not ENTRYPOINT_RE.match(stem):
                    problems.append(f"invalid command name: {stem!r}")

        for name in rel:
            lower = name.lower()
            if lower.endswith((".env", ".pem", ".key")) or "credential" in lower:
                problems.append(f"package looks like it carries secrets: {name}")

    return report(problems)


def report(problems: list[str]) -> int:
    if problems:
        print("FAIL")
        for problem in problems:
            print("  -", problem)
        return 1
    print("OK  package passes the client's install checks")
    return 0


if __name__ == "__main__":
    sys.exit(main())
