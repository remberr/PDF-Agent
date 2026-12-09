"""Non-destructive legacy snapshot. Never deserialize an untrusted pickle."""
import hashlib
import re
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

from migration_tools.integrity import new_output_directory, strict_json_dumps, strict_json_loads


def sha256(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def _regular_file(directory: Path, name: str) -> Path:
    path = directory / name
    if (not path.is_file() or path.is_symlink() or not path.resolve().is_relative_to(directory)
            or any(parent.is_symlink() for parent in path.parents if parent != directory)):
        raise ValueError('Snapshot requires regular files within its directory.')
    return path


def _session_rows(directory: Path) -> list[dict]:
    database = _regular_file(directory, 'sessions.db')
    with closing(sqlite3.connect(database.as_uri() + '?mode=ro', uri=True)) as connection:
        connection.row_factory = sqlite3.Row
        rows = [dict(row) for row in connection.execute('SELECT * FROM sessions ORDER BY session_id')]
    seen = set()
    for row in rows:
        sid = row['session_id']
        if not isinstance(sid, str) or not re.fullmatch('[a-f0-9]{32}', sid) or sid in seen:
            raise ValueError('Invalid or duplicate session identifier.')
        seen.add(sid)
        names, history = strict_json_loads(row['loaded_pdfs']), strict_json_loads(row['messages'])
        if (not isinstance(names, list) or any(not isinstance(name, str) or not name for name in names)
                or len(names) != len(set(names)) or not isinstance(history, list)
                or any(not isinstance(message, dict) for message in history)):
            raise ValueError('Invalid legacy document names or messages.')
    return rows


def _required_files(directory: Path, rows: list[dict]) -> set[str]:
    names = {'sessions.db'}
    if (directory / 'embedding-profile.json').exists() or (directory / 'embedding-profile.json').is_symlink():
        profile = _regular_file(directory, 'embedding-profile.json')
        if not isinstance(strict_json_loads(profile.read_text(encoding='utf-8')), dict):
            raise ValueError('Invalid embedding profile.')
        names.add('embedding-profile.json')
    for row in rows:
        if strict_json_loads(row['loaded_pdfs']):
            names.update(f'vectorstores/{row["session_id"]}/{name}' for name in ('index.faiss', 'index.pkl'))
    return names


def write_manifest(directory: Path) -> dict:
    rows = _session_rows(directory)
    manifest = {'format': 1, 'files': {name: sha256(_regular_file(directory, name))
                for name in sorted(_required_files(directory, rows))}, 'session_count': len(rows)}
    (directory / 'manifest.json').write_text(strict_json_dumps(manifest, indent=2), encoding='utf-8')
    return manifest


def snapshot(source, destination):
    """Caller must stop legacy writers; failed snapshots never publish a target."""
    source = Path(source).resolve()
    _regular_file(source, 'sessions.db')
    with new_output_directory(destination) as staging:
        with closing(sqlite3.connect((source / 'sessions.db').as_uri() + '?mode=ro', uri=True)) as original:
            with closing(sqlite3.connect(staging / 'sessions.db')) as backup:
                original.backup(backup)
        rows = _session_rows(staging)
        profile = source / 'embedding-profile.json'
        if profile.exists() or profile.is_symlink():
            shutil.copy2(_regular_file(source, profile.name), staging / profile.name)
        for row in rows:
            if not strict_json_loads(row['loaded_pdfs']):
                continue
            index = source / 'vectorstores' / row['session_id']
            configured = row['vectorstore_path']
            if (not isinstance(configured, str) or Path(configured).resolve() != index.resolve()
                    or index.is_symlink() or not index.resolve().is_relative_to(source)):
                raise ValueError('Stored index path does not match the session directory.')
            target = staging / 'vectorstores' / row['session_id']
            target.mkdir(parents=True)
            for name in ('index.faiss', 'index.pkl'):
                source_file = _regular_file(source, f'vectorstores/{row["session_id"]}/{name}')
                before = sha256(source_file)
                shutil.copy2(source_file, target / name)
                if before != sha256(source_file) or before != sha256(target / name):
                    raise ValueError('Index changed during snapshot; freeze writers and retry.')
        manifest = write_manifest(staging)
        verify_snapshot(staging)
    return manifest


def verify_snapshot(directory):
    directory = Path(directory).resolve()
    raw = _regular_file(directory, 'manifest.json')
    if raw.stat().st_size > 1024 * 1024:
        raise ValueError('Snapshot manifest is too large.')
    manifest = strict_json_loads(raw.read_text(encoding='utf-8'))
    if (not isinstance(manifest, dict) or type(manifest.get('format')) is not int or manifest['format'] != 1
            or not isinstance(manifest.get('files'), dict) or 'sessions.db' not in manifest['files']
            or type(manifest.get('session_count')) is not int or manifest['session_count'] < 0):
        raise ValueError('Incomplete or invalid snapshot manifest.')
    for name, expected in manifest['files'].items():
        if (not isinstance(name, str) or not re.fullmatch(r'sessions\.db|embedding-profile\.json|vectorstores/[a-f0-9]{32}/index\.(faiss|pkl)', name)
                or not isinstance(expected, str) or not re.fullmatch('[a-f0-9]{64}', expected)
                or sha256(_regular_file(directory, name)) != expected):
            raise ValueError('Snapshot integrity check failed.')
    rows = _session_rows(directory)
    if manifest['session_count'] != len(rows) or set(manifest['files']) != _required_files(directory, rows):
        raise ValueError('Snapshot manifest omits required data or has an incorrect session count.')
    return manifest
