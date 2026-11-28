#!/usr/bin/env python3
"""Validate installed packages for an explicitly configured image profile."""
import argparse
import importlib.util
import re
from pathlib import Path

root = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('cfg', root / 'scripts/configure.py')
cfg = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cfg)


def verify_manifest(text, required, variant='slim'):
    packages = {line.split(' - ', 1)[0].strip() for line in text.splitlines() if line.strip()}
    missing = {name for name in required if not any(
        p == name or re.fullmatch(re.escape(name) + r'[0-9][0-9.-]*', p) for p in packages)}
    forbidden = {p for p in packages if cfg.is_samba(p)}
    if variant == 'slim':
        forbidden |= packages & {'luci-app-openclash', 'luci-app-passwall', 'luci-app-ssr-plus',
                                 'luci-app-dockerman', 'dockerd', 'qbittorrent'}
    elif variant == 'normal':
        forbidden |= packages & {'dockerd', 'luci-app-dockerman'}
    else:
        missing |= {'dockerd', 'luci-app-dockerman'} - packages
    if missing or forbidden:
        raise ValueError(f'Invalid {variant} manifest: missing={sorted(missing)}, forbidden={sorted(forbidden)}')
    return packages


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifest', type=Path)
    parser.add_argument('--required', type=Path, default=root / 'r2s-ec20.slim.packages')
    parser.add_argument('--variant', choices=('slim', 'normal', 'with-docker'), default='slim')
    args = parser.parse_args()
    packages = verify_manifest(args.manifest.read_text(encoding='utf-8'), cfg.package_list(args.required), args.variant)
    print(f'Verified {args.variant} manifest: {len(packages)} installed packages.')


if __name__ == '__main__':
    main()
