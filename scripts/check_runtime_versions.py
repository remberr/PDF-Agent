"""Verify the installed Linux CPU environment against the validated constraints."""

import importlib.metadata
from pathlib import Path


def verify_versions(lock_path: Path) -> int:
    count = 0
    for line in lock_path.read_text(encoding='utf-8').splitlines():
        requirement = line.strip()
        if not requirement or requirement.startswith('#'):
            continue
        package, expected = requirement.split('==', 1)
        actual = importlib.metadata.version(package)
        if actual != expected:
            raise RuntimeError(f'Installed dependency differs from lock: {package}')
        count += 1
    return count


if __name__ == '__main__':
    count = verify_versions(Path(__file__).resolve().parents[1] / 'requirements.api.lock.txt')
    print(f'Locked runtime dependency versions verified: {count}')
