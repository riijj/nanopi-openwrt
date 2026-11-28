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
    return {line.split("#", 1)[0].strip() for line in path.read_text(encoding="utf-8").splitlines() if line.split("#", 1)[0].strip()}


def render_config(values):
    return "\n".join(f"# {k} is not set" if v == "n" else f"{k}={v}" for k, v in values.items()) + "\n"


def load_seed(repo, device, variant="original"):
    if not re.fullmatch(r"[a-z0-9-]+", device):
        raise ValueError(f"Invalid device: {device}")
    if variant not in ("original", "ec20") or (variant == "ec20" and device != "r2s"):
        raise ValueError("EC20 configuration is for R2S")
    filenames = ["common.seed", "extra_packages.seed", f"{device}.config.seed"]
    if variant == "ec20":
        filenames.append("r2s-ec20.config.seed")
    values = {}
    for filename in filenames:
        values.update(parse_config((repo / filename).read_text(encoding="utf-8")))
    return values


def render_overlay(baseline, desired, required):
    delta = {k: v for k, v in desired.items() if v != baseline.get(k, "n")}
    delta.update({k: "n" for k, v in baseline.items() if k not in desired and v != "n"})
    groups = {name: [] for name in ("EC20 / USB audio / slim core packages",
              "Changes to inherited package selections", "Additional packages and package features",
              "Build, target and toolchain settings", "BusyBox / VoCat applet settings",
              "Library, kernel and other retained settings")}
    for key, value in delta.items():
        if key.startswith("CONFIG_PACKAGE_"):
            if key.removeprefix("CONFIG_PACKAGE_") in required:
                group = "EC20 / USB audio / slim core packages"
            elif key in baseline:
                group = "Changes to inherited package selections"
            else:
                group = "Additional packages and package features"
        elif key.startswith("CONFIG_BUSYBOX_"):
            group = "BusyBox / VoCat applet settings"
        elif key.startswith(("CONFIG_TARGET_", "CONFIG_IB", "CONFIG_CCACHE", "CONFIG_TOOLCHAIN_")) or key in {
                "CONFIG_DEVEL", "CONFIG_USE_APK", "CONFIG_SIGNED_PACKAGES", "CONFIG_SIGNATURE_CHECK",
                "CONFIG_TESTING_KERNEL"}:
            group = "Build, target and toolchain settings"
        else:
            group = "Library, kernel and other retained settings"
        groups[group].append((key, value))
    lines = ["# R2S-EC20 additions and overrides; this file is not a standalone .config.",
             "# Inherits: common.seed -> extra_packages.seed -> r2s.config.seed.",
             "# This file is applied last: =y installs, =m builds an optional package,",
             "# and explicit 'is not set' disables an inherited selection.",
             "# Unchanged selections are inherited rather than duplicated here.",
             "# R2S-EC20 Action merges these files before make defconfig.",
             "# Preserve user library/BusyBox settings and disable Samba/ksmbd.", ""]
    for group, entries in groups.items():
        if entries:
            lines += ["# " + group, ""]
            for key, value in sorted(entries):
                if key in baseline:
                    lines.append(f"# Base: {key}={baseline[key]}")
                lines.append(f"# {key} is not set" if value == "n" else f"{key}={value}")
            lines.append("")
    return "\n".join(lines)


def build_request(repo, device, variant, available, with_docker):
    if not re.fullmatch(r"[a-z0-9-]+", device):
        raise ValueError(f"Invalid device: {device}")
    values = load_seed(repo, device, variant)
    if variant == "ec20":
        if device != "r2s":
            raise ValueError("EC20 configuration is for R2S")
        required = package_list(repo / "r2s-ec20.slim.packages")
    else:
        required = package_list(repo / ("r2s.slim.packages" if device == "r2s" else "base.slim.packages"))

    aliases = {"kmod-gpu-lima": "kmod-drm-lima", "wget": "wget-ssl",
               "wpad-basic-wolfssl": "wpad-basic-mbedtls"}
    for old, new in aliases.items():
        key = "CONFIG_PACKAGE_" + old
        if old not in available and new in available and values.get(key) in ("y", "m"):
            values["CONFIG_PACKAGE_" + new] = values.pop(key)
    if device == "r2s":
        values["CONFIG_PACKAGE_kmod-usb-net-rtl8152-vendor"] = "n"
    for key in list(values):
        if is_samba(key):
            values[key] = "n"
    values.update({"CONFIG_DEVEL": "y", "CONFIG_IB": "y", "CONFIG_IB_STANDALONE": "y",
                   "CONFIG_CCACHE": "y", "CONFIG_TARGET_OPTIONS": "y",
                   "CONFIG_TARGET_ROOTFS_EXT4FS": "y", "CONFIG_TARGET_IMAGES_GZIP": "y",
                   "CONFIG_TARGET_ROOTFS_SQUASHFS": "n", "CONFIG_TESTING_KERNEL": "n",
                   "CONFIG_USE_APK": "n", "CONFIG_SIGNED_PACKAGES": "y",
                   "CONFIG_SIGNATURE_CHECK": "y", "CONFIG_PACKAGE_dnsmasq": "m",
                   "CONFIG_PACKAGE_dnsmasq-dhcpv6": "m"})
    if device == "x86":
        values["CONFIG_GRUB_IMAGES"] = "y"
    for name in required:
        values["CONFIG_PACKAGE_" + name] = "y"
    # Docker is installed only by the with-docker ImageBuilder profile.
    for name in ("dockerd", "docker", "luci-app-dockerman"):
        key = "CONFIG_PACKAGE_" + name
        if with_docker or values.get(key) in ("y", "m"):
            values[key] = "m"
    if with_docker:
        absent = {"dockerd", "luci-app-dockerman"} - available
        if absent:
            raise ValueError(f"with-docker packages unavailable: {sorted(absent)}")
    return values, required


def image_plan(requested, resolved, available, required, device, variant, with_docker):
    selected = {p for p in available if resolved.get("CONFIG_PACKAGE_" + p) in ("y", "m")}
    normal = required | {p for p in selected if requested.get("CONFIG_PACKAGE_" + p) == "y"}
    normal -= {"dockerd", "docker", "luci-app-dockerman"}
    for p in list(normal):
        if p.startswith("luci-app-"):
            translation = p.replace("luci-app-", "luci-i18n-", 1) + "-zh-cn"
            if translation in selected:
                normal.add(translation)
    profiles = {"slim": sorted(required), "normal": sorted(normal)}
    if with_docker:
        if not {"dockerd", "luci-app-dockerman"} <= selected:
            raise ValueError("Docker packages lost after defconfig")
        profiles["with-docker"] = sorted(normal | {"dockerd", "luci-app-dockerman"})
    board = resolved["CONFIG_TARGET_BOARD"].strip(chr(34))
    subtarget = resolved["CONFIG_TARGET_SUBTARGET"].strip(chr(34))
    profile = resolved["CONFIG_TARGET_PROFILE"].strip(chr(34)).removeprefix("DEVICE_")
    return {"device": device, "variant": variant, "board": board, "subtarget": subtarget,
            "profile": profile, "required": sorted(required), "profiles": profiles}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("prepare", "verify"))
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--device", default="r2s")
    parser.add_argument("--variant", choices=("original", "ec20"), default="ec20")
    parser.add_argument("--with-docker", choices=("true", "false"), default="true")
    args = parser.parse_args()
    meta = (args.source / "tmp/.packageinfo").read_text(encoding="utf-8", errors="replace")
    available = set(re.findall(r"^Package: (.+)$", meta, re.M))
    requested, required = build_request(args.repo, args.device, args.variant, available, args.with_docker == "true")
    seed = render_config(requested)
    report_dir = args.source / "build-reports"
    report_dir.mkdir(exist_ok=True)
    if args.mode == "prepare":
        parse_config(seed)
        (report_dir / "requested.seed").write_text(seed, encoding="utf-8", newline="\n")
        symbols = set(re.findall(r"^\s*config PACKAGE_(.+)$", (args.source / "tmp/.config-package.in").read_text(encoding="utf-8", errors="replace"), re.M))
        filtered, missing = filter_packages(seed, available, required, symbols)
        (args.source / ".config").write_text(filtered, encoding="utf-8", newline="\n")
        (report_dir / "unavailable-packages.json").write_text(json.dumps(missing, indent=2) + "\n")
        if missing:
            print("::warning::Unavailable optional packages skipped: " + ", ".join(missing))
    else:
        values = verify_config((args.source / ".config").read_text(encoding="utf-8"), required)
        targets = [k for k, v in requested.items() if k.startswith("CONFIG_TARGET_") and v == "y" and "_DEVICE_" in k]
        if len(targets) != 1:
            raise ValueError(f"Expected one requested device target: {targets}")
        for key in targets + ["CONFIG_IB", "CONFIG_IB_STANDALONE", "CONFIG_TARGET_ROOTFS_EXT4FS", "CONFIG_TARGET_IMAGES_GZIP"]:
            if values.get(key) != "y":
                raise ValueError(f"Required build option lost after defconfig: {key}")
        if values.get("CONFIG_USE_APK", "n") != "n":
            raise ValueError("This workflow requires opkg/IPK packages, not APK")
        if args.variant == "ec20":
            for key in ("CONFIG_LIBQMI_COLLECTION_FULL", "CONFIG_LIBQMI_WITH_MBIM_QMUX",
                        "CONFIG_LIBQMI_WITH_QRTR_GLIB", "CONFIG_LIBCURL_HTTP", "CONFIG_LIBCURL_OPENSSL",
                        "CONFIG_BUSYBOX_CONFIG_FLOCK",
                        "CONFIG_BUSYBOX_CONFIG_SHA256SUM", "CONFIG_BUSYBOX_CONFIG_FEATURE_MD5_SHA1_SUM_CHECK",
                        "CONFIG_BUSYBOX_CONFIG_TAR", "CONFIG_BUSYBOX_CONFIG_FEATURE_TAR_AUTODETECT",
                        "CONFIG_BUSYBOX_CONFIG_FEATURE_SEAMLESS_GZ", "CONFIG_BUSYBOX_CONFIG_MKTEMP"):
                if values.get(key) != "y":
                    raise ValueError(f"Required EC20/VoCat feature lost after defconfig: {key}")
        changed = {k: {"requested": v, "resolved": values.get(k, "n")} for k, v in requested.items() if k.startswith("CONFIG_PACKAGE_") and v in ("y", "m") and values.get(k, "n") != v}
        (report_dir / "resolved-package-changes.json").write_text(json.dumps(changed, indent=2) + "\n")
        if changed:
            print(f"::warning::{len(changed)} optional package selections changed by defconfig; see build reports")
        plan = image_plan(requested, values, available, required, args.device, args.variant, args.with_docker == "true")
        (report_dir / "image-plan.json").write_text(json.dumps(plan, indent=2) + "\n", encoding="utf-8")
        print(f"Validated {args.device}/{args.variant} and {len(required)} slim packages; Samba/ksmbd disabled.")


if __name__ == "__main__":
    main()
