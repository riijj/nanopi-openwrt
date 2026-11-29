#!/usr/bin/env python3
"""Merge seeds against this LEDE revision and plan exact-build images."""
import argparse
import json
import re
from pathlib import Path

DOCKER = {'docker', 'dockerd', 'docker-compose', 'containerd', 'runc',
          'luci-app-docker', 'luci-app-dockerman'}
CORE = set('base-files busybox ca-bundle dnsmasq-full dropbear firewall4 fstools ip-full '
           'libc libgcc libustream-openssl logd luci luci-app-firewall '
           'luci-app-package-manager luci-proto-ipv6 luci-theme-bootstrap mtd netifd '
           'nftables-json odhcp6c odhcpd-ipv6only opkg procd ubox uci uclient-fetch '
           'urandom-seed urngd'.split())
EC20 = set('kmod-usb-core kmod-usb2 kmod-usb-serial kmod-usb-serial-wwan '
           'kmod-usb-serial-option kmod-usb-net kmod-usb-wdm kmod-usb-net-qmi-wwan '
           'uqmi wwan usb-modeswitch luci-proto-qmi kmod-sound-core kmod-usb-audio '
           'alsa-lib alsa-utils libqmi qmi-utils glib2 libffi libattr libmbim '
           'libqrtr-glib bash curl ca-bundle ubox sms-tool picocom usbutils'.split())
FEATURES = set('LIBQMI_COLLECTION_FULL LIBQMI_WITH_MBIM_QMUX LIBQMI_WITH_QRTR_GLIB '
               'LIBCURL_HTTP LIBCURL_OPENSSL BUSYBOX_CONFIG_FLOCK '
               'BUSYBOX_CONFIG_SHA256SUM BUSYBOX_CONFIG_FEATURE_MD5_SHA1_SUM_CHECK '
               'BUSYBOX_CONFIG_TAR BUSYBOX_CONFIG_FEATURE_TAR_AUTODETECT '
               'BUSYBOX_CONFIG_FEATURE_SEAMLESS_GZ BUSYBOX_CONFIG_MKTEMP'.split())
EC20_APPS = {'luci-app-easytier-next', 'luci-app-microsocks', 'luci-app-nlbwmon',
             'luci-app-tailscale-community', 'luci-app-wol', 'luci-app-wolplus',
             'luci-app-zerotier', 'luci-app-ksmbd', 'luci-app-passwall',
             'luci-app-ssr-plus', 'luci-app-dockerman'}


def parse_config(text):
    values = {}
    for line in text.splitlines():
        enabled = re.fullmatch(r'(CONFIG_[\w.+-]+)=(.*)', line)
        disabled = re.fullmatch(r'# (CONFIG_[\w.+-]+) is not set', line)
        if enabled or disabled:
            key, value = enabled.groups() if enabled else (disabled[1], 'n')
            if key in values:
                raise ValueError('Duplicate config symbol: ' + key)
            values[key] = value
    return values


def load_seeds(repo, device, variant):
    if not re.fullmatch(r'[a-z0-9-]+', device):
        raise ValueError('Invalid device')
    if variant not in ('original', 'ec20') or (variant == 'ec20' and device != 'r2s'):
        raise ValueError('EC20 seed is only valid for R2S')
    names = ['common.seed', 'extra_packages.seed', device + '.config.seed']
    if variant == 'ec20':
        names.append('r2s-ec20.config.seed')
    values = {}
    for name in names:
        values.update(parse_config((repo / name).read_text(encoding='utf-8')))
    return values


def apply_aliases(values, available):
    aliases = {'kmod-gpu-lima': 'kmod-drm-lima', 'wget': 'wget-ssl',
               'kmod-usb-net-rtl8152-vendor': 'kmod-usb-net-rtl8152',
               'ksmbd-utils': 'ksmbd-server', 'luci-app-wireguard': 'luci-proto-wireguard',
               'luci-app-socat': 'socat', 'luci-app-services-wolplus': 'luci-app-wolplus'}
    for old, new in aliases.items():
        key = 'CONFIG_PACKAGE_' + old
        if key in values and old not in available and new in available:
            # Disabled old names must disable their replacement as well.
            value = values.pop(key)
            new_key = 'CONFIG_PACKAGE_' + new
            if value == 'n' or new_key not in values:
                values[new_key] = value
    if 'wpad-basic-wolfssl' not in available:
        for name in ('wpad-basic-mbedtls', 'wpad-basic-openssl'):
            if name in available and 'CONFIG_PACKAGE_wpad-basic-wolfssl' in values:
                values['CONFIG_PACKAGE_' + name] = values.pop('CONFIG_PACKAGE_wpad-basic-wolfssl')
                break


def apply_providers(values, metadata, available):
    providers = {}
    for stanza in re.split(r'\n(?=Package: )', metadata):
        name = re.search(r'^Package: (.+)$', stanza, re.M)
        provides = re.search(r'^Provides: (.+)$', stanza, re.M)
        if name and provides:
            for old in provides[1].split():
                if not old.startswith('@'):
                    providers.setdefault(old, set()).add(name[1])
    for key, value in list(values.items()):
        if not key.startswith('CONFIG_PACKAGE_'):
            continue
        old = key.removeprefix('CONFIG_PACKAGE_')
        names = providers.get(old, set())
        if old not in available and len(names) == 1:
            new = 'CONFIG_PACKAGE_' + next(iter(names))
            values.pop(key)
            if value == 'n' or new not in values:
                values[new] = value


def render(values):
    return '\n'.join('# ' + k + ' is not set' if v == 'n' else k + '=' + v
                     for k, v in values.items()) + '\n'


def target_defaults(text, board, subtarget):
    sections = re.split(r'^Target: ', text, flags=re.M)
    for section in sections[1:]:
        if section.splitlines()[0] == board + '/' + subtarget:
            match = re.search(r'^Default-Packages: (.*)$', section, re.M)
            return set(match[1].split()) if match else set()
    raise ValueError('Target metadata not found: ' + board + '/' + subtarget)


def verify_selections(resolved, required, requested):
    lost = sorted(p for p in required if resolved.get('CONFIG_PACKAGE_' + p) != 'y')
    reselected = sorted(k for k, v in requested.items() if v == 'n'
                        and resolved.get(k, 'n') in ('y', 'm'))
    if lost or reselected:
        raise ValueError(f'Required packages missing: {lost}; disabled settings reselected: {reselected}')


def with_translations(packages, selected):
    result = set(packages)
    if 'luci' in packages and 'luci-i18n-base-zh-cn' in selected:
        result.add('luci-i18n-base-zh-cn')
    for name in packages:
        if name.startswith('luci-app-'):
            translation = name.replace('luci-app-', 'luci-i18n-', 1) + '-zh-cn'
            if translation in selected:
                result.add(translation)
    return result


def package_profiles(requested, resolved, available, required):
    selected = {p for p in available if resolved.get('CONFIG_PACKAGE_' + p) in ('y', 'm')}
    installed = {p for p in selected if requested.get('CONFIG_PACKAGE_' + p) == 'y'}
    slim = required | {p for p in installed if not p.startswith('luci-app-')}
    normal = required | installed
    profiles = {'slim': sorted(with_translations(slim - DOCKER, selected)),
                'normal': sorted(with_translations(normal - DOCKER, selected))}
    docker_apps = installed & DOCKER
    if docker_apps:
        docker = normal | docker_apps
        if 'dockerd' in selected:
            docker.add('dockerd')
        profiles['with-docker'] = sorted(with_translations(docker, selected))
    return profiles


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=('prepare', 'verify'))
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--repo', type=Path, required=True)
    parser.add_argument('--device', required=True)
    parser.add_argument('--variant', choices=('original', 'ec20'), required=True)
    args = parser.parse_args()
    meta = (args.source / 'tmp/.packageinfo').read_text(encoding='utf-8', errors='replace')
    available = set(re.findall(r'^Package: (.+)$', meta, re.M))
    symbols = set(re.findall(r'^\s*config (PACKAGE_[^\s]+)',
                            (args.source / 'tmp/.config-package.in').read_text(encoding='utf-8', errors='replace'), re.M))
    values = load_seeds(args.repo, args.device, args.variant)
    apply_aliases(values, available)
    apply_providers(values, meta, available)
    required = set(CORE)
    if args.device == 'r2s':
        required |= {'kmod-usb-net-rtl8152', 'kmod-gpio-button-hotplug', 'e2fsprogs', 'uboot-envtools', 'partx-utils'}
    if args.variant == 'ec20':
        required |= EC20
        apps = set(EC20_APPS)
        if 'luci-app-services-wolplus' in available:
            apps.remove('luci-app-wolplus')
            apps.add('luci-app-services-wolplus')
        absent_apps = apps - available
        if absent_apps:
            raise ValueError('Requested EC20 apps unavailable: ' + ', '.join(sorted(absent_apps)))
    absent = required - available
    if absent:
        raise ValueError('Required packages not available in this LEDE: ' + ', '.join(sorted(absent)))
    # These options implement the ImageBuilder/IPK pipeline, independent of seed variant.
    values.update({'CONFIG_DEVEL': 'y', 'CONFIG_TARGET_OPTIONS': 'y', 'CONFIG_IB': 'y',
                   'CONFIG_IB_STANDALONE': 'y', 'CONFIG_CCACHE': 'y', 'CONFIG_CCACHE_DIR': '""',
                   'CONFIG_TARGET_ROOTFS_EXT4FS': 'y', 'CONFIG_TARGET_ROOTFS_SQUASHFS': 'n',
                   'CONFIG_TARGET_IMAGES_GZIP': 'y', 'CONFIG_USE_APK': 'n', 'CONFIG_TESTING_KERNEL': 'n',
                   'CONFIG_LUCI_LANG_zh_Hans': 'y', 'CONFIG_PACKAGE_dnsmasq': 'n'})
    for package in required:
        values['CONFIG_PACKAGE_' + package] = 'y'
    values['CONFIG_PACKAGE_libustream-mbedtls'] = 'n'
    values['CONFIG_PACKAGE_libustream-wolfssl'] = 'n'
    # Building an app as m allows ImageBuilder to decide which image installs it.
    # No full LuCI scan: only seed-requested apps and their dependencies are compiled.
    build = dict(values)
    missing = []
    for key, value in list(build.items()):
        if key.startswith('CONFIG_PACKAGE_') and value in ('y', 'm'):
            name = key.removeprefix('CONFIG_PACKAGE_')
            if name not in available and key.removeprefix('CONFIG_') not in symbols:
                missing.append(name)
                build.pop(key)
            elif name in available and name.startswith('luci-app-') and name not in required:
                build[key] = 'm'
    reports = args.source / 'build-reports'
    reports.mkdir(exist_ok=True)
    def report(name, content):
        (reports / name).write_text(json.dumps(content, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    if args.mode == 'prepare':
        (args.source / '.config').write_text(render(build), encoding='utf-8', newline='\n')
        (reports / 'requested.seed').write_text(render(values), encoding='utf-8')
        report('unavailable-packages.json', sorted(missing))
        if missing:
            print('::warning::Unavailable historical packages/options skipped: ' + ', '.join(sorted(missing)))
        return
    resolved = parse_config((args.source / '.config').read_text(encoding='utf-8'))
    verify_selections(resolved, required, values)
    targets = [k for k, v in values.items() if k.startswith('CONFIG_TARGET_') and '_DEVICE_' in k and v == 'y']
    if len(targets) != 1:
        raise ValueError('Expected exactly one device target')
    for key in targets + ['CONFIG_IB', 'CONFIG_IB_STANDALONE', 'CONFIG_CCACHE', 'CONFIG_TARGET_ROOTFS_EXT4FS', 'CONFIG_TARGET_IMAGES_GZIP']:
        if resolved.get(key) != 'y':
            raise ValueError('Required build setting lost: ' + key)
    if args.variant == 'ec20':
        for app in apps:
            if resolved.get('CONFIG_PACKAGE_' + app) not in ('y', 'm'):
                raise ValueError('Requested EC20 app not selected: ' + app)
        for suffix in FEATURES:
            if resolved.get('CONFIG_' + suffix) != 'y':
                raise ValueError('Required EC20/VoCat setting lost: CONFIG_' + suffix)
    board = resolved['CONFIG_TARGET_BOARD'].strip('"')
    subtarget = resolved['CONFIG_TARGET_SUBTARGET'].strip('"')
    # Preserve upstream's device/network/system defaults. The old ImageBuilder
    # removed default LuCI apps too, but retained these non-app packages.
    defaults = target_defaults((args.source / 'tmp/.targetinfo').read_text(encoding='utf-8'), board, subtarget)
    required |= {p for p in defaults if not p.startswith('luci-app-') and p in available
                 and values.get('CONFIG_PACKAGE_' + p) != 'n'
                 and resolved.get('CONFIG_PACKAGE_' + p) in ('y', 'm')}
    changed = {k: {'requested': v, 'resolved': resolved.get(k, 'n')}
               for k, v in build.items() if k.startswith('CONFIG_PACKAGE_')
               and v in ('y', 'm') and resolved.get(k, 'n') != v}
    report('resolved-package-changes.json', changed)
    if changed:
        print('::warning::Some optional package requests changed; inspect resolved-package-changes.json')
    selected = {p for p in available if resolved.get('CONFIG_PACKAGE_' + p) in ('y', 'm')}
    for app in selected & DOCKER:
        if values.get('CONFIG_PACKAGE_' + app) in ('y', 'm') and 'dockerd' not in selected:
            raise ValueError('Docker backend was not selected')
    plan = {'device': args.device, 'variant': args.variant,
            'name': args.device + ('-ec20' if args.variant == 'ec20' else ''),
            'board': board,
            'subtarget': subtarget,
            'profile': resolved['CONFIG_TARGET_PROFILE'].strip('"').removeprefix('DEVICE_'),
            'required': sorted(required),
            'disabled_packages': sorted(k.removeprefix('CONFIG_PACKAGE_') for k, v in values.items()
                                        if k.startswith('CONFIG_PACKAGE_') and v == 'n'),
            'profiles': package_profiles(values, resolved, available, required)}
    if 'r1s' in args.device:
        plan['profiles'].pop('with-docker', None)
    report('image-plan.json', plan)
    print(f'Validated {args.device}/{args.variant}: {len(selected)} packages, {len(required)} core packages')


if __name__ == '__main__':
    main()
