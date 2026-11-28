#!/usr/bin/env python3
# SiYuan - https://github.com/siyuan-note/siyuan
# Copyright (c) 2020-present, b3log.org
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Validate the QwenWork CLI connector package and build both uploadable zips.

QwenWork wants two different archives and they are not interchangeable:

* install zip  -> ``.qwenwork-plugin/plugin.json`` + ``bin/<os>_<arch>/`` + ``skills/``
* config zip   -> only ``connector.json`` (+ optional icon), used by "Import Configuration"

Both are written to ``dist/``. Timestamps are fixed so identical sources
produce identical archives.

Usage:
    python3 scripts/build.py            # validate, then build both zips
    python3 scripts/build.py --check    # validate only (CI)
    python3 scripts/build.py --list     # list the files that would be packed
    python3 scripts/build.py --wrap     # wrap the install zip in a top-level directory
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import struct
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIST_DIR = ROOT / "dist"
PLUGIN_DIR = ROOT / ".qwenwork-plugin"
BIN_DIR = ROOT / "bin"
SKILLS_DIR = ROOT / "skills"
ICON = ROOT / "assets" / "icon.png"

INSTALL_ROOT_DIRS = ("skills", "bin", "assets")
# README.md stays in the repository only: it carries internal rationale about
# the platform's constraints, which does not belong in a marketplace package.
INSTALL_ROOT_FILES: tuple[str, ...] = ()

CATEGORY_CODES = {
    "data_storage", "HR", "design", "developer_tools", "ecommerce_retail",
    "industry_data", "marketing", "productivity", "project_management",
}
CLIENTS = {"qwenwork", "desktop"}
# Keys the "Import Configuration" importer understands. Anything else makes it
# fail with "不支持此字段" and the whole ZIP is rejected.
CONNECTOR_KEYS = {
    "connector_kind", "server_key", "display_name", "display_name_cn",
    "description", "version", "provider_name", "category_code", "clients",
    "auth_type",
}
PLATFORM_RE = re.compile(r"^(windows|darwin|linux)_(amd64|arm64)$")
# Platforms actually installed and exercised on a real device. The market
# rejects connectors that claim untested targets, so anything else in bin/ is a
# hard error: add the platform here only after running smoke_test.py on it.
VERIFIED_PLATFORMS = {"windows_amd64"}
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]*[a-z0-9]$")
SERVER_KEY_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,127}$")
SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+$")

# Platform limits for the install zip.
MAX_ZIP_BYTES = 50 * 1024 * 1024
MAX_ENTRIES = 2048
MAX_UNCOMPRESSED = 512 * 1024 * 1024
# Skill body is fully indexed up to this size; beyond it the tail is truncated.
MAX_SKILL_BODY = 64 * 1024
# Connector icon: exactly 200x200, up to 2 MiB.
ICON_EDGE = 200
MAX_ICON_BYTES = 2 * 1024 * 1024

FORBIDDEN_NAMES = {".env", ".git", ".DS_Store", "__pycache__", "node_modules"}
FORBIDDEN_SUFFIXES = (".key", ".pem", ".p12", ".pfx")

FIXED_TIMESTAMP = (1980, 1, 1, 0, 0, 0)


class Report:
    def __init__(self) -> None:
        self.errors: list[str] = []
        self.warnings: list[str] = []

    def error(self, message: str) -> None:
        self.errors.append(message)

    def warn(self, message: str) -> None:
        self.warnings.append(message)

    def emit(self) -> None:
        for message in self.warnings:
            print(f"warning: {message}")
        for message in self.errors:
            print(f"error: {message}")


def rel(path: Path) -> str:
    return path.relative_to(ROOT).as_posix()


def load_json(path: Path, report: Report) -> dict | None:
    try:
        with path.open(encoding="utf-8") as handle:
            return json.load(handle)
    except FileNotFoundError:
        report.error(f"missing {rel(path)}")
    except json.JSONDecodeError as err:
        report.error(f"{rel(path)} is not valid JSON: {err}")
    return None


def png_size(path: Path) -> tuple[int, int] | None:
    head = path.read_bytes()[:24]
    if head[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    return struct.unpack(">II", head[16:24])


def install_files() -> list[Path]:
    files: list[Path] = []
    manifest = PLUGIN_DIR / "plugin.json"
    if manifest.is_file():
        files.append(manifest)
    for name in INSTALL_ROOT_FILES:
        path = ROOT / name
        if path.is_file():
            files.append(path)
    for dirname in INSTALL_ROOT_DIRS:
        base = ROOT / dirname
        if base.is_dir():
            files.extend(sorted(p for p in base.rglob("*") if p.is_file()))
    return files


def config_files() -> list[Path]:
    files: list[Path] = []
    connector = ROOT / "connector.json"
    if connector.is_file():
        files.append(connector)
    if ICON.is_file():
        files.append(ICON)
    return files


def check_plugin(report: Report) -> dict | None:
    manifest = load_json(PLUGIN_DIR / "plugin.json", report)
    if manifest is None:
        return None

    name = manifest.get("name", "")
    if not isinstance(name, str) or not NAME_RE.match(name):
        report.error(f"plugin.json name must be kebab-case ascii, got {name!r}")
    for key in ("displayName", "displayNameEn", "displayNameCn", "version"):
        if not manifest.get(key):
            report.error(f"plugin.json is missing {key}")
    for key in ("description", "descriptionEn", "descriptionZh"):
        if not manifest.get(key):
            report.error(f"plugin.json is missing {key}")
    version = manifest.get("version")
    if isinstance(version, str) and not SEMVER_RE.match(version):
        report.error(f"plugin.json version must be x.y.z, got {version!r}")

    skills = manifest.get("skills")
    if not isinstance(skills, list) or not skills:
        report.error("plugin.json skills must be a non-empty array of relative paths")
        skills = []
    for entry in skills:
        if not isinstance(entry, str) or entry.startswith("/") or ".." in entry:
            report.error(f"plugin.json skills entry must be a relative path: {entry!r}")
            continue
        if entry.endswith("/"):
            report.error(f"plugin.json skills entry must not end with a slash: {entry!r}")
            continue
        # The client resolves each entry to a skill file, not a directory:
        # anything that does not end in /SKILL.md is rejected as an invalid
        # skill path at install time.
        if not entry.endswith("/SKILL.md"):
            report.error(
                f"plugin.json skills entry must point to a SKILL.md file: {entry!r}"
            )
            continue
        if not (ROOT / entry).is_file():
            report.error(f"plugin.json skills entry not found: {entry}")

    icon = manifest.get("icon")
    if icon:
        icon_path = ROOT / icon
        if icon.startswith("/") or ".." in icon:
            report.error("plugin.json icon must be a relative path without ..")
        elif not icon_path.is_file():
            report.error(f"plugin.json icon not found: {icon}")
        elif icon_path.suffix.lower() != ".png":
            report.error("plugin.json icon must be a PNG")
        else:
            size = png_size(icon_path)
            if size is None:
                report.error("icon is not a valid PNG")
            elif size != (ICON_EDGE, ICON_EDGE):
                report.error(f"icon must be {ICON_EDGE}x{ICON_EDGE}, got {size[0]}x{size[1]}")
            if icon_path.stat().st_size > MAX_ICON_BYTES:
                report.error("icon exceeds 2 MiB")

    return manifest


def check_connector(report: Report, manifest: dict | None) -> None:
    connector = load_json(ROOT / "connector.json", report)
    if connector is None:
        return

    # The importer rejects the whole ZIP when it meets a field it does not know
    # ("不支持此字段"), so keep connector.json to the documented key set.
    unknown = sorted(set(connector) - CONNECTOR_KEYS)
    if unknown:
        report.error(f"connector.json has unsupported fields: {unknown}")

    if connector.get("connector_kind") != "cli":
        report.error('connector.json connector_kind must be "cli"')
    clients = connector.get("clients")
    if not isinstance(clients, list) or not clients:
        report.error("connector.json clients is required (qwenwork / desktop)")
    elif not set(clients) <= CLIENTS:
        report.error(f"connector.json clients has unknown values: {sorted(set(clients) - CLIENTS)}")

    server_key = connector.get("server_key", "")
    if not isinstance(server_key, str) or not SERVER_KEY_RE.match(server_key):
        report.error("connector.json server_key must be 2-128 chars, lowercase/digit/_/-")
    if connector.get("category_code") not in CATEGORY_CODES:
        report.error(f"connector.json category_code is not one of {sorted(CATEGORY_CODES)}")
    for key in ("display_name", "display_name_cn", "description", "version", "provider_name"):
        if not connector.get(key):
            report.error(f"connector.json is missing {key}")

    if manifest:
        # The form version, plugin.json and connector.json must agree, or the
        # platform rejects the upload after a successful ZIP check.
        if manifest.get("version") != connector.get("version"):
            report.error(
                "version differs between .qwenwork-plugin/plugin.json "
                f"({manifest.get('version')}) and connector.json ({connector.get('version')})"
            )
        if manifest.get("name") != server_key:
            report.error(
                f"plugin.json name ({manifest.get('name')}) must equal connector server_key ({server_key})"
            )


def check_bin(report: Report) -> None:
    if not BIN_DIR.is_dir():
        report.error("missing bin/; run python3 scripts/build_bin.py first")
        return

    platforms = [p for p in BIN_DIR.iterdir() if p.is_dir()]
    if not platforms:
        report.error("bin/ has no <os>_<arch> directory")

    for platform_dir in platforms:
        if not PLATFORM_RE.match(platform_dir.name):
            report.error(f"bin/{platform_dir.name} must be named <os>_<arch>")
            continue
        if platform_dir.name not in VERIFIED_PLATFORMS:
            report.error(
                f"bin/{platform_dir.name} is not verified; run smoke_test.py on that platform "
                "and add it to VERIFIED_PLATFORMS before shipping"
            )
            continue
        files = [p for p in platform_dir.iterdir() if p.is_file()]
        if len(files) != 1:
            report.error(f"bin/{platform_dir.name} must contain exactly one executable, has {len(files)}")
            continue
        binary = files[0]
        expected = "siyuan.exe" if platform_dir.name.startswith("windows") else "siyuan"
        if binary.name != expected:
            report.error(f"bin/{platform_dir.name} must hold {expected}, found {binary.name}")


def check_skills(report: Report, manifest: dict | None) -> None:
    if not SKILLS_DIR.is_dir():
        report.error("missing skills/")
        return
    declared = set(manifest.get("skills") or []) if manifest else set()
    for skill_dir in sorted(p for p in SKILLS_DIR.iterdir() if p.is_dir()):
        skill_file = skill_dir / "SKILL.md"
        if not skill_file.is_file():
            report.error(f"skills/{skill_dir.name} has no SKILL.md")
            continue
        rel_dir = f"skills/{skill_dir.name}"
        if declared and f"{rel_dir}/SKILL.md" not in declared:
            report.warn(f"{rel_dir}/SKILL.md is not declared in plugin.json skills")

        text = skill_file.read_text(encoding="utf-8")
        if not text.startswith("---"):
            report.error(f"{rel_dir}/SKILL.md must start with YAML frontmatter")
            continue
        parts = text.split("---")
        front = parts[1] if len(parts) > 2 else ""
        for key in ("name:", "description:"):
            if key not in front:
                report.error(f"{rel_dir}/SKILL.md frontmatter is missing {key[:-1]}")
        body = "---".join(parts[2:]).encode("utf-8")
        if len(body) > MAX_SKILL_BODY:
            report.warn(f"{rel_dir}/SKILL.md body is {len(body)} bytes; only 64 KB is indexed")


def check_hygiene(report: Report, files: list[Path]) -> None:
    for path in files:
        parts = set(path.relative_to(ROOT).parts)
        if parts & FORBIDDEN_NAMES:
            report.error(f"{rel(path)} is inside a forbidden directory")
        if path.name in FORBIDDEN_NAMES:
            report.error(f"{rel(path)} is a forbidden file")
        if path.name.endswith(FORBIDDEN_SUFFIXES):
            report.error(f"{rel(path)} looks like a secret")

    total = sum(p.stat().st_size for p in files)
    if total > MAX_ZIP_BYTES:
        report.error(f"package is {total} bytes, limit is 50 MiB")
    if len(files) > MAX_ENTRIES:
        report.error(f"package has {len(files)} entries, limit is {MAX_ENTRIES}")
    if total > MAX_UNCOMPRESSED:
        report.error("package exceeds 512 MiB uncompressed")


def check_changelog(report: Report, version: str | None) -> None:
    changelog = ROOT / "CHANGELOG.md"
    if not changelog.is_file():
        report.warn("CHANGELOG.md is missing")
        return
    if version and version not in changelog.read_text(encoding="utf-8"):
        report.warn(f"CHANGELOG.md has no entry for {version}")


def write_zip(target: Path, files: list[Path], prefix: str = "") -> None:
    DIST_DIR.mkdir(exist_ok=True)
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for path in files:
            arcname = prefix + path.relative_to(ROOT).as_posix()
            info = zipfile.ZipInfo(arcname, date_time=FIXED_TIMESTAMP)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 3
            info.external_attr = 0o644 << 16
            archive.writestr(info, path.read_bytes())
    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    print(f"built {rel(target)} ({target.stat().st_size} bytes) sha256 {digest}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate and pack the SiYuan QwenWork CLI connector.")
    parser.add_argument("--check", action="store_true", help="validate only, do not build archives")
    parser.add_argument("--list", action="store_true", help="list files that would be packed")
    parser.add_argument("--wrap", action="store_true", help="wrap the install zip in a top-level directory")
    args = parser.parse_args()

    files = install_files()

    if args.list:
        for path in files:
            print(rel(path))
        return 0

    report = Report()
    manifest = check_plugin(report)
    check_connector(report, manifest)
    check_bin(report)
    check_skills(report, manifest)
    check_hygiene(report, files)
    version = manifest.get("version") if manifest else None
    if isinstance(version, str):
        check_changelog(report, version)

    report.emit()
    if report.errors:
        print(f"\n{len(report.errors)} error(s); package is not releasable")
        return 1

    print(f"package is valid (version {version})")
    if args.check:
        return 0

    name = manifest.get("name", "siyuan") if manifest else "siyuan"
    prefix = f"{name}-cli/" if args.wrap else ""
    write_zip(DIST_DIR / f"{name}-qwenwork-cli-{version}.zip", files, prefix)
    write_zip(DIST_DIR / f"{name}-qwenwork-config-{version}.zip", config_files())
    return 0


if __name__ == "__main__":
    sys.exit(main())
