"""Check the published version across Python, npm and the public docs."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
VERSION_PATTERN = re.compile(
    r'(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)'
    r'(?:(\.dev|rc)(0|[1-9][0-9]*))?'
)


def version_key(version: str) -> tuple[int, int, int, int, int]:
    match = VERSION_PATTERN.fullmatch(version)
    if not match:
        raise ValueError(f'Invalid project version {version!r}. Use X.Y.Z.devN, X.Y.ZrcN or X.Y.Z.')
    major, minor, patch, phase, number = match.groups()
    return int(major), int(minor), int(patch), {'.dev': 0, 'rc': 1, None: 2}[phase], int(number or 0)


def read_value(pattern: str, contents: str, source: str) -> str:
    match = re.search(pattern, contents, re.MULTILINE)
    if not match:
        raise ValueError(f'Missing version in {source}.')
    return match[1]


def python_version(pyproject: str) -> str:
    project = read_value(r'(?s)^\[project\][ \t]*\n(.*?)(?=^\[|\Z)', pyproject, 'pyproject.toml [project]')
    return read_value(r'''^version\s*=\s*["']([^"']+)["']''', project, 'pyproject.toml')


def check(base: str | None, tag: str | None) -> list[str]:
    def read(path: str) -> str:
        return (PROJECT / path).read_text(encoding='utf-8')

    version = python_version(read('pyproject.toml'))
    major, minor, patch, phase, number = version_key(version)
    npm_version = f'{major}.{minor}.{patch}'
    if phase < 2:
        qualifier = ('dev', 'rc')[phase]
        npm_version += f'-{qualifier}.{number}'

    lock = json.loads(read('package-lock.json'))
    expected = {
        'vroid_mcp/__init__.py': (
            read_value(r'''^__version__\s*=\s*["']([^"']+)["']''',
                       read('vroid_mcp/__init__.py'), 'vroid_mcp/__init__.py'), version),
        'package.json': (json.loads(read('package.json'))['version'], npm_version),
        'package-lock.json': (lock['version'], npm_version),
        'package-lock.json packages[""]': (lock['packages']['']['version'], npm_version),
        'CHANGELOG.md': (read_value(r'^## ([^\s]+)', read('CHANGELOG.md'), 'CHANGELOG.md'), version),
    }
    for path in ('README.md', 'README.zh-CN.md', 'README.zh-TW.md'):
        expected[path] = (read_value(r'· (?:Version|版本) `([^`]+)`', read(path), path), version)
    problems = [f'{path}: expected {want!r}, found {actual!r}'
                for path, (actual, want) in expected.items() if actual != want]

    if base and base != '0' * 40:
        previous_toml = subprocess.check_output(
            ['git', 'show', f'{base}:pyproject.toml'], cwd=PROJECT, encoding='utf-8')
        previous = python_version(previous_toml)
        if version_key(version) <= version_key(previous):
            problems.append(f'Increase the project version above {previous} (base {base}); found {version}.')
    if tag and tag != f'v{npm_version}':
        problems.append(f'Tag must be v{npm_version}; found {tag}.')
    if not problems:
        print(f'Version matches across Python {version}, npm {npm_version} and public docs.')
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base', help='require an increase over this Git revision')
    parser.add_argument('--tag', help='verify that a Git tag matches the npm version with a v prefix')
    args = parser.parse_args()
    try:
        problems = check(args.base, args.tag)
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as exc:
        problems = [str(exc)]
    for problem in problems:
        print(problem, file=sys.stderr)
    return int(bool(problems))


if __name__ == '__main__':
    raise SystemExit(main())
