#!/usr/bin/env python3
"""Prepare one ImageBuilder profile and validate/collect its output."""
import argparse
import json
import re
import shutil
import zlib
from pathlib import Path


def image_name(plan, variant):
    suffix = {'slim': '-slim', 'normal': '', 'with-docker': '-with-docker'}[variant]
    return plan['name'] + suffix + '-' + plan['date']


def verify_release(directory, plan):
    if not {'slim', 'normal'} <= plan['profiles'].keys():
        raise ValueError('Release plan must include slim and normal images')
    expected = []
    for variant in plan['profiles']:
        name = image_name(plan, variant)
        expected.extend(name + suffix for suffix in
                        ('.img.gz', '.manifest'))
    name = plan['name'] + '-' + plan['date']
    expected.extend(name + suffix for suffix in ('-packages.tar.gz', '-buildinfo.tar.gz'))
    missing = [name for name in expected if not (directory / name).is_file()
               or (directory / name).stat().st_size == 0]
    if missing:
        raise ValueError('Release assets missing or empty: ' + ', '.join(missing))
    print(f'Validated {len(expected)} required Release assets')


def choose_image(directory):
    for pattern in ('*ext4*sysupgrade.img.gz', '*ext4*sdcard.img.gz',
                    '*ext4*combined.img.gz', '*ext4*combined-efi.img.gz'):
        matches = sorted(directory.glob(pattern))
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            raise ValueError('Ambiguous images: ' + str(matches))
    raise ValueError('No supported ext4 SD/sysupgrade image: ' + str(directory))


def validate_gzip_image(path):
    decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
    with path.open('rb') as stream:
        while not decoder.eof:
            pending = stream.read(1024 * 1024)
            if not pending:
                raise ValueError('Truncated gzip image')
            while pending and not decoder.eof:
                decoder.decompress(pending, 1024 * 1024)
                pending = decoder.unconsumed_tail
    # Rockchip fwtool upgrade metadata may follow the gzip member.


def package_aliases(index, identities_only=False):
    aliases = {}
    for stanza in index.split('\n\n'):
        name = re.search(r'^Package: (.+)$', stanza, re.M)
        provides = re.search(r'^Provides: (.+)$', stanza, re.M)
        abi = re.search(r'^ABIVersion: (.+)$', stanza, re.M)
        source = re.search(r'^SourceName: (.+)$', stanza, re.M)
        if name:
            aliases[name[1]] = {name[1]}
            if provides:
                provided = {p.strip().split()[0] for p in provides[1].split(',') if p.strip()}
                if identities_only:
                    # An ABI suffix changes the actual library package name.
                    # Other Provides entries describe capabilities, not identity.
                    if abi:
                        provided = {p for p in provided if name[1] == p + abi[1]}
                        if source and name[1] == source[1] + abi[1]:
                            provided.add(source[1])
                    else:
                        provided = set()
                aliases[name[1]].update(provided)
    return aliases


def collect(directory, output, plan, variant, aliases=None, identities=None):
    manifests = sorted(directory.glob('*.manifest'))
    if len(manifests) != 1:
        raise ValueError('Expected one image manifest')
    packages = {s.split()[0] for s in manifests[0].read_text().splitlines() if s.strip()}
    identities = identities or {}
    installed = set().union(*(identities.get(p, {p}) for p in packages))
    # OpenWrt appends ABI versions to library names (libustream-openssl20201210).
    # Resolve through the exact build's index; never guess by a name prefix.
    aliases = aliases or {}
    packages = set().union(*(aliases.get(p, {p}) for p in packages))
    missing = set(plan['required']) - packages
    forbidden = set(plan['disabled_packages']) & installed
    missing |= set(plan['profiles'][variant]) - packages
    if variant != 'with-docker':
        forbidden |= {'docker', 'dockerd', 'luci-app-docker', 'luci-app-dockerman'} & installed
    if missing or forbidden:
        raise ValueError(f'Manifest missing required {sorted(missing)}; forbidden {sorted(forbidden)}')
    output.mkdir(parents=True, exist_ok=True)
    name = image_name(plan, variant)
    dest = output / (name + '.img.gz')
    source = choose_image(directory)
    validate_gzip_image(source)
    shutil.copyfile(source, dest)
    shutil.copyfile(manifests[0], output / (name + '.manifest'))


def prepare(builder, plan, variant):
    if variant not in plan['profiles']:
        print('This device does not request a Docker image')
        return False
    repositories = (builder / 'repositories.conf').read_text()
    if any(s.strip().startswith(('src ', 'src/gz ')) and 'file:' not in s
           for s in repositories.splitlines()):
        raise ValueError('Standalone ImageBuilder unexpectedly has remote package feeds')
    # LEDE leaves a bare semicolon when IB=1 suppresses this status update.
    # A shell no-op keeps the branch valid and preserves non-IB behavior.
    rootfs = builder / 'include/rootfs.mk'
    rootfs_text = rootfs.read_text()
    empty_branch = '$(if $(IB),,awk -i inplace'
    if rootfs_text.count(empty_branch) > 1:
        raise ValueError('Ambiguous ImageBuilder rootfs status-update workaround')
    if empty_branch in rootfs_text:
        rootfs.write_text(rootfs_text.replace(empty_branch, '$(if $(IB),:,awk -i inplace'))
        print('Fixed empty shell branch in ImageBuilder rootfs preparation')
    target = builder / 'include/target.mk'
    target.write_text(target.read_text() + '\n# Explicit profile package lists.\nDEFAULT_PACKAGES :=\n')
    packages = plan['profiles'][variant]
    (builder / 'selected.packages').write_text(' '.join(packages) + '\n')
    (builder / 'selected.profile').write_text(plan['profile'] + '\n')
    files = builder / 'custom-files'
    (files / 'etc/opkg').mkdir(parents=True, exist_ok=True)
    # Generate SSH host keys on the router; do not copy repository host keys.
    (files / 'etc/opkg/distfeeds.conf').write_text('# Use packages from this exact build.\n')
    if variant == 'slim':
        (files / 'etc/opkg/customfeeds.conf').write_text('src/gz local_build file:///local_feed\n')
    else:
        (files / 'etc/opkg/customfeeds.conf').write_text('# Register the matching exported package feed here.\n')
    return True


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=('prepare', 'collect', 'verify-release'))
    parser.add_argument('--plan', type=Path, required=True)
    parser.add_argument('--variant', choices=('slim', 'normal', 'with-docker'), required=True)
    parser.add_argument('--builder', type=Path)
    parser.add_argument('--bin', type=Path)
    parser.add_argument('--output', type=Path)
    parser.add_argument('--index', type=Path)
    args = parser.parse_args()
    plan = json.loads(args.plan.read_text())
    if args.mode == 'prepare':
        if not prepare(args.builder, plan, args.variant):
            raise SystemExit(0)
    elif args.mode == 'collect':
        index = args.index.read_text() if args.index else ''
        collect(args.bin, args.output, plan, args.variant,
                package_aliases(index), package_aliases(index, identities_only=True))
    else:
        verify_release(args.output, plan)
