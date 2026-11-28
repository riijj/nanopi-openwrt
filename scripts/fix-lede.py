#!/usr/bin/env python3
"""Apply the missing Lima kernel-package dependency before LEDE metadata generation."""
import argparse
from pathlib import Path
import re


def fix_lima_dependency(text):
    blocks = {match.group(1): match for match in re.finditer(
        r"^define KernelPackage/([^/\s]+)\n(.*?)^endef$", text, re.M | re.S)}
    lima = blocks.get("drm-lima")
    if lima is None:
        raise ValueError("Expected KernelPackage/drm-lima definition in modules/video.mk")
    # Some LEDE revisions retain both names. Prefer the current concrete package
    # to avoid ambiguity between the old package and its virtual replacement.
    provider = next((name for name in ("drm-gem-shmem-helper", "drm-shmem-helper")
                     if name in blocks and "drivers/gpu/drm/drm_shmem_helper.ko" in blocks[name].group(2)), None)
    if provider is None:
        raise ValueError("Missing package definition for drm_shmem_helper.ko")
    dependency = "kmod-" + provider
    body = lima.group(2)
    depends = re.search(r"^([ \t]*DEPENDS\s*:?=)([^\n]*)", body, re.M)
    if depends is None:
        raise ValueError("Expected a DEPENDS line for KernelPackage/drm-lima")
    if re.search(r"\+(?:[^ \t]+:)?kmod-drm-(?:gem-)?shmem-helper(?:\s|$)", body):
        return text, False
    if re.search(r"CONFIG_DRM_LIMA\b", body) is None:
        raise ValueError("Unexpected Lima KCONFIG; review the upstream package layout")
    line_end = lima.start(2) + depends.end()
    return text[:line_end] + " +" + dependency + text[line_end:], True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    args = parser.parse_args()
    path = args.source / "package/kernel/linux/modules/video.mk"
    original = path.read_text(encoding="utf-8")
    updated, changed = fix_lima_dependency(original)
    if changed:
        path.write_text(updated, encoding="utf-8", newline="\n")
        print("Added missing shmem-helper dependency to kmod-drm-lima.")
    else:
        print("kmod-drm-lima already declares its shmem-helper dependency; no change.")


if __name__ == "__main__":
    main()
