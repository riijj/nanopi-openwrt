#!/usr/bin/env python3
"""Read host dependencies from checked-out LEDE README (Ubuntu 22.04)."""
import argparse
import re
from pathlib import Path

ALIASES = {'libgmp3-dev': 'libgmp-dev', 'libncurses5-dev': 'libncurses-dev',
           'libncursesw5-dev': 'libncurses-dev', 'libpython3-dev': 'python3-dev'}


def dependency_names(readme, fallback):
    match = re.search(r'sudo apt install -y (.*?)\n\s*\x60{3}', readme, re.S)
    if not match:
        raise ValueError('Cannot locate README apt list; review upstream changes')
    names = match[1].replace(chr(92), ' ').split()
    if not names or any(not re.fullmatch(r'[a-z0-9][a-z0-9+.-]*', p) for p in names):
        raise ValueError('Unexpected package syntax in upstream README')
    extra = [s.strip() for s in fallback.splitlines() if s.strip() and not s.lstrip().startswith('#')]
    if any(not re.fullmatch(r'[a-z0-9][a-z0-9+.-]*', p) for p in extra):
        raise ValueError('Unexpected package syntax in dependency fallback')
    return sorted({ALIASES.get(p, p) for p in names} | set(extra))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--readme', type=Path, required=True)
    parser.add_argument('--fallback', type=Path, required=True)
    args = parser.parse_args()
    print('\n'.join(dependency_names(args.readme.read_text(encoding='utf-8'),
                                    args.fallback.read_text(encoding='utf-8'))))
