#!/usr/bin/env python3
"""Prepare and validate the seed against the checked-out LEDE metadata."""
import argparse
import json
import re
from pathlib import Path


def parse_config(text):
    values = {}
    for line in text.splitlines():
        match = re.fullmatch(r"(CONFIG_\w[\w.+-]*)=(.*)", line)
        disabled = re.fullmatch(r"# (CONFIG_\w[\w.+-]*) is not set", line)
        if match or disabled:
            key, value = match.groups() if match else (disabled.group(1), "n")
            if key in values:
                raise ValueError(f"Duplicate configuration symbol: {key}")
            values[key] = value
    return values


def is_samba(name):
    return "samba" in name.lower() or "ksmbd" in name.lower()


def filter_packages(text, available, required, symbols=None):
    missing = []
    lines = []
    for line in text.splitlines(keepends=True):
        match = re.fullmatch(r"CONFIG_PACKAGE_([^=]+)=([ym])\s*", line)
        if match:
            name = match.group(1)
            # PACKAGE_* includes feature booleans as well as real package names.
            feature = bool(re.search(r"_INCLUDE_|_COMPRESS_|^dnsmasq_full_", name))
            known = name in available or (symbols is not None and name in symbols) or feature
            if is_samba(name):
                raise ValueError(f"Samba/ksmbd must be disabled: {name}")
            if not known:
                if name in required:
                    raise ValueError(f"Required package missing in this LEDE: {name}")
                missing.append(name)
                lines.append(f"# Unavailable in this LEDE/feed revision: {name}\n")
                continue
        lines.append(line)
    absent = required - available
    if absent:
        raise ValueError(f"Required packages absent from metadata: {sorted(absent)}")
    return "".join(lines), sorted(set(missing))


def verify_config(text, required):
    values = parse_config(text)
    missing = sorted(p for p in required if values.get("CONFIG_PACKAGE_" + p) != "y")
    samba = sorted(k for k, v in values.items() if is_samba(k) and v in ("y", "m"))
    if missing or samba:
        raise ValueError(f"Core packages not installed (=y): {missing}; forbidden Samba/ksmbd: {samba}")
    return values


def package_list(path):
    return {line.split("#", 1)[0].strip() for line in path.read_text().splitlines() if line.split("#", 1)[0].strip()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("prepare", "verify"))
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args()
    required = package_list(args.repo / "r2s.slim.packages")
    report_dir = args.source / "build-reports"
    report_dir.mkdir(exist_ok=True)
    if args.mode == "prepare":
        seed = (args.repo / "r2s.config.seed").read_text(encoding="utf-8")
        parse_config(seed)
        meta = (args.source / "tmp/.packageinfo").read_text(encoding="utf-8", errors="replace")
        available = set(re.findall(r"^Package: (.+)$", meta, re.M))
        symbols = set(re.findall(r"^\s*config PACKAGE_(.+)$", (args.source / "tmp/.config-package.in").read_text(encoding="utf-8", errors="replace"), re.M))
        filtered, missing = filter_packages(seed, available, required, symbols)
        (args.source / ".config").write_text(filtered, encoding="utf-8", newline="\n")
        (report_dir / "unavailable-packages.json").write_text(json.dumps(missing, indent=2) + "\n")
        if missing:
            print("::warning::Unavailable optional packages skipped: " + ", ".join(missing))
    else:
        values = verify_config((args.source / ".config").read_text(), required)
        for key in ("CONFIG_TARGET_rockchip", "CONFIG_TARGET_rockchip_armv8", "CONFIG_TARGET_rockchip_armv8_DEVICE_friendlyarm_nanopi-r2s", "CONFIG_IB", "CONFIG_IB_STANDALONE", "CONFIG_TARGET_ROOTFS_EXT4FS", "CONFIG_TARGET_IMAGES_GZIP"):
            if values.get(key) != "y":
                raise ValueError(f"Required build option lost after defconfig: {key}")
        if values.get("CONFIG_USE_APK", "n") != "n":
            raise ValueError("This workflow requires opkg/IPK packages, not APK")
        requested = parse_config((args.repo / "r2s.config.seed").read_text(encoding="utf-8"))
        changed = {k: {"requested": v, "resolved": values.get(k, "n")} for k, v in requested.items() if k.startswith("CONFIG_PACKAGE_") and v in ("y", "m") and values.get(k, "n") != v}
        (report_dir / "resolved-package-changes.json").write_text(json.dumps(changed, indent=2) + "\n")
        if changed:
            print(f"::warning::{len(changed)} optional package selections changed by defconfig; see build reports")
        print(f"Validated R2S target and {len(required)} slim packages; Samba/ksmbd disabled.")


if __name__ == "__main__":
    main()
