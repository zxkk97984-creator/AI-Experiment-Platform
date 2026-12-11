#!/usr/bin/env python3
"""Fail-closed high-signal scan of tracked source; never print matched contents."""
import argparse
from pathlib import Path
import re
import subprocess
import sys

TARGETS = ('backend', 'frontend', 'scripts', 'docs', '.github')
EXTENSIONS = {
    '.py', '.yml', '.yaml', '.js', '.ts', '.vue', '.md', '.sh', '.json',
    '.toml', '.ini', '.ipynb', '.ps1', '.cmd', '.bat', '.pem', '.key',
    '.txt', '.html', '.css', '.xml', '.cfg',
}
PATTERN = re.compile(
    rb'(?:sk-(?:proj-|ant-)?[A-Za-z0-9_-]{20,}|oc_sk_[A-Za-z0-9_-]{20,})'
    rb'|\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}|(?:AKIA|ASIA)[A-Z0-9]{16})\b'
    rb'|\b(?:AIza[A-Za-z0-9_-]{35}|xox[baprs]-[A-Za-z0-9-]{16,})\b'
    rb'|-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----'
)


def scan(root):
    root = root.resolve(strict=True)
    if any(not (root / target).is_dir() for target in TARGETS):
        raise ValueError('A required scan directory is missing')
    result = subprocess.run(['git', '-C', str(root), 'ls-files', '-z'],
                            check=True, capture_output=True)
    candidates = [Path(path.decode('utf-8')) for path in result.stdout.split(b'\0') if path]
    candidates = [
        path for path in candidates
        if path.suffix.lower() in EXTENSIONS or path.name == '.env' or path.name.startswith('.env.')
    ]
    if not candidates:
        raise ValueError('No tracked source files found')
    found = []
    for relative in candidates:
        env_file = relative.name == '.env' or relative.name.startswith('.env.')
        if env_file and not relative.name.endswith('.example'):
            found.append(relative.as_posix())
            continue
        path = (root / relative).resolve(strict=True)
        if not path.is_relative_to(root):
            raise ValueError('A tracked source path escapes the repository')
        if PATTERN.search(path.read_bytes()):
            found.append(relative.as_posix())
    return found


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args()
    try:
        matches = scan(args.root)
    except (OSError, ValueError, subprocess.SubprocessError):
        print('Secret scan could not complete; refusing to pass.', file=sys.stderr)
        return 2
    if matches:
        for path in matches:
            print(f'Potential secret in tracked file: {path}')
        return 1
    print('Secret scan clean (tracked source files).')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
