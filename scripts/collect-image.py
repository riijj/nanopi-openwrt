#!/usr/bin/env python3
"""Choose one supported image and write the original compressed/raw checksums."""
import argparse
import hashlib
import importlib.util
import shutil
import zlib
from pathlib import Path

spec = importlib.util.spec_from_file_location('manifest', Path(__file__).with_name('verify-manifest.py'))
manifest = importlib.util.module_from_spec(spec)
spec.loader.exec_module(manifest)


def choose_image(directory):
    # Prefer BIOS combined images on x86; SD/sysupgrade images on NanoPi.
    for pattern in ('*ext4*sysupgrade.img.gz', '*ext4*sdcard.img.gz', '*ext4*combined.img.gz',
                    '*ext4*combined-efi.img.gz'):
        matches = sorted(directory.glob(pattern))
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            raise ValueError(f'Ambiguous images for {pattern}: {matches}')
    raise ValueError(f'No supported ext4 gzip image in {directory}')


def digest(stream):
    value = hashlib.md5()
    for block in iter(lambda: stream.read(1024 * 1024), b''):
        value.update(block)
    return value.hexdigest()


def raw_digest(stream):
    # Rockchip/x86 append fwtool metadata after the gzip member. Validate the
    # gzip CRC and completion, then leave the non-gzip upgrade trailer intact.
    decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
    value = hashlib.md5()
    while not decoder.eof:
        block = stream.read(1024 * 1024)
        if not block:
            raise ValueError("Truncated gzip image")
        pending = block
        while pending and not decoder.eof:
            value.update(decoder.decompress(pending, 1024 * 1024))
            pending = decoder.unconsumed_tail
    return value.hexdigest()


def collect(directory, output, name, required, variant):
    image = choose_image(directory)
    manifests = sorted(directory.glob('*.manifest'))
    if len(manifests) != 1:
        raise ValueError(f'Expected one profile manifest: {manifests}')
    manifest.verify_manifest(manifests[0].read_text(encoding='utf-8'), required, variant)
    output.mkdir(parents=True, exist_ok=True)
    dest = output / (name + '.img.gz')
    shutil.copyfile(image, dest)
    with dest.open('rb') as stream:
        compressed = digest(stream)
    with dest.open('rb') as stream:
        raw = raw_digest(stream)
    (output / (name + '.img.gz.md5')).write_text(f'{compressed}  {name}.img.gz\n', encoding='utf-8')
    (output / (name + '.img.md5')).write_text(f'{raw}  {name}.img\n', encoding='utf-8')
    info = output / 'buildinfo' / name
    info.mkdir(parents=True, exist_ok=True)
    for path in directory.iterdir():
        if path.is_file() and (path.suffix in ('.manifest', '.buildinfo') or path.name == 'profiles.json'):
            shutil.copyfile(path, info / path.name)
    print(f'Collected {dest.name} and compressed/uncompressed MD5 files.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bin', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--name', required=True)
    parser.add_argument('--required', type=Path, required=True)
    parser.add_argument('--variant', choices=('slim', 'normal', 'with-docker'), required=True)
    args = parser.parse_args()
    collect(args.bin, args.output, args.name, manifest.cfg.package_list(args.required), args.variant)


if __name__ == '__main__':
    main()
