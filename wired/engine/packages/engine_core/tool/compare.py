"""Compile both cores in clean directories and run one identical AOT benchmark."""
import argparse
import json
from pathlib import Path
import shutil
import statistics
import subprocess
import tempfile

current = Path(__file__).resolve().parents[1]


def compile_core(source, target, offline):
    (target / 'tool').mkdir(parents=True)
    for name in ['pubspec.yaml', 'pubspec.lock']:
        shutil.copyfile(source / name, target / name)
    shutil.copytree(source / 'lib', target / 'lib')
    shutil.copyfile(current / 'tool' / 'benchmark.dart', target / 'tool' / 'benchmark.dart')
    subprocess.run(['dart', 'pub', 'get'] + (['--offline'] if offline else []),
                   cwd=target, check=True)
    executable = target / 'benchmark.exe'
    subprocess.run(['dart', 'compile', 'exe', 'tool/benchmark.dart', '-o', executable],
                   cwd=target, check=True)
    return executable


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('previous', type=Path, help='previous packages/engine_core folder')
    parser.add_argument('--offline', action='store_true', help='use populated local Pub cache')
    args = parser.parse_args()
    samples = [[], []]
    with tempfile.TemporaryDirectory(prefix='wired-compare-') as work:
        programs = [compile_core(source, Path(work) / name, args.offline)
                    for source, name in [(args.previous, 'before'), (current, 'after')]]
        for index in (0, 1, 1, 0):
            output = subprocess.check_output([programs[index]], text=True)
            rows = [json.loads(line) for line in output.splitlines()]
            if len(rows) != 7:
                raise RuntimeError('Expected 7 measured passes per launch')
            samples[index].extend(rows)
    for key in ['microtasks', 'fresh_500_us', 'restart_2000_us', 'lookup_500000_us']:
        before, after = [statistics.median(row[key] for row in batch) for batch in samples]
        print(f'{key}  before={before:g}  after={after:g}')


if __name__ == '__main__':
    main()
