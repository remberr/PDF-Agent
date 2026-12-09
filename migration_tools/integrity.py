"""Strict JSON and atomic publication for trusted local migration artifacts."""
import json
import math
import os
import shutil
import tempfile
from contextlib import contextmanager
from pathlib import Path


def _object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError('Duplicate JSON keys are not permitted.')
    return result


def _constant(_value):
    raise ValueError('Non-finite JSON numbers are not permitted.')


def _validate(value) -> None:
    pending, seen = [value], set()
    while pending:
        item = pending.pop()
        if isinstance(item, str):
            item.encode('utf-8', errors='strict')
        elif isinstance(item, float) and not math.isfinite(item):
            raise ValueError('Non-finite JSON numbers are not permitted.')
        elif isinstance(item, (list, dict)):
            if id(item) in seen:
                continue
            seen.add(id(item))
            if isinstance(item, dict):
                if any(not isinstance(key, str) for key in item):
                    raise ValueError('JSON object keys must be strings.')
                pending.extend(item.keys())
                pending.extend(item.values())
            else:
                pending.extend(item)


def strict_json_loads(raw: str) -> object:
    try:
        value = json.loads(raw, object_pairs_hook=_object, parse_constant=_constant)
        _validate(value)
        return value
    except (UnicodeError, RecursionError, OverflowError) as error:
        raise ValueError('Invalid JSON text.') from error


def strict_json_dumps(value: object, *, indent=None) -> str:
    try:
        _validate(value)
        result = json.dumps(value, ensure_ascii=False, allow_nan=False, indent=indent)
        result.encode('utf-8', errors='strict')
        return result
    except (UnicodeError, RecursionError, TypeError, OverflowError) as error:
        raise ValueError('Invalid JSON value.') from error


@contextmanager
def new_output_directory(destination):
    requested = Path(destination).absolute()
    if requested.exists() or requested.is_symlink():
        raise ValueError('Destination must be new; existing data is never overwritten.')
    destination = requested.resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix='.' + destination.name + '.partial-', dir=destination.parent))
    try:
        yield staging
        if destination.exists() or destination.is_symlink():
            raise ValueError('Destination appeared during publication.')
        os.rename(staging, destination)
    finally:
        if staging.exists():
            if staging.resolve().parent != destination.parent.resolve():
                raise ValueError('Temporary directory escaped its parent.')
            shutil.rmtree(staging)
