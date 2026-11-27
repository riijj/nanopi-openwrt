#!/usr/bin/env python3
"""Fail if the image lost core packages or gained excluded NAS/proxy apps."""
import sys
from pathlib import Path
import importlib.util
import re

root = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("cfg", root / "scripts/configure.py")
cfg = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cfg)
if len(sys.argv) != 2:
    raise SystemExit("Expected exactly one R2S package manifest")
packages = {line.split(" - ", 1)[0].strip() for line in Path(sys.argv[1]).read_text().splitlines() if line.strip()}
# OpenWrt appends numeric ABI suffixes to some installed library names.
missing = {name for name in cfg.package_list(root / "r2s.slim.packages") if not any(p == name or re.fullmatch(re.escape(name) + r"[0-9][0-9.-]*", p) for p in packages)}
forbidden = {p for p in packages if cfg.is_samba(p) or p in {"luci-app-openclash", "luci-app-passwall", "luci-app-ssr-plus", "luci-app-dockerman", "dockerd", "qbittorrent"}}
if missing or forbidden:
    raise SystemExit(f"Invalid slim manifest: missing={sorted(missing)}, forbidden={sorted(forbidden)}")
print(f"Verified slim manifest: {len(packages)} packages; core present and excluded NAS/proxy/Docker apps absent.")
