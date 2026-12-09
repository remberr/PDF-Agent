"""Local embedded-PostgreSQL status, consistent backup, and isolated restore check."""

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path


class OperationError(RuntimeError):
    pass


def file_hash(path: Path) -> str:
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def connect_database(database: str = 'pdf_agent'):
    import psycopg
    try:
        return psycopg.connect(dbname=database, host='/run/pdf-agent-postgres', user='postgres',
                               connect_timeout=3, options='-c statement_timeout=120000 -c lock_timeout=5000')
    except psycopg.Error:
        raise OperationError('Embedded database connection failed') from None


def describe_snapshot(connection) -> dict:
    from psycopg import sql
    from app.db.runtime import SCHEMA_REVISION
    from utils.embeddings import BGE_PROFILE, PROFILE_ID

    revision = connection.execute('SELECT version_num FROM alembic_version').fetchall()
    extension = connection.execute("SELECT extversion FROM pg_extension WHERE extname='vector'").fetchone()
    if revision != [(SCHEMA_REVISION,)] or extension is None:
        raise OperationError('Database schema or vector extension is incompatible')
    tables = {}
    names = connection.execute("SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename")
    for (name,) in names.fetchall():
        primary_key = connection.execute('''
            SELECT a.attname FROM pg_index i
            CROSS JOIN LATERAL unnest(i.indkey) WITH ORDINALITY k(attnum, position)
            JOIN pg_attribute a ON a.attrelid=i.indrelid AND a.attnum=k.attnum
            WHERE i.indrelid=to_regclass(%s) AND i.indisprimary AND k.position<=i.indnkeyatts
            ORDER BY k.position
        ''', ('public.' + name,)).fetchall()
        order = (sql.SQL(', ').join(sql.Identifier('t', row[0]) for row in primary_key)
                 if primary_key else sql.SQL('to_jsonb(t)::text COLLATE "C"'))
        query = sql.SQL('SELECT to_jsonb(t)::text FROM {} AS t ORDER BY {}').format(
            sql.Identifier('public', name), order)
        digest, count = hashlib.sha256(), 0
        with connection.cursor(name='backup_rows_' + uuid.uuid4().hex) as rows:
            rows.itersize = 256
            rows.execute(query)
            for (value,) in rows:
                digest.update(value.encode('utf-8') + b'\n')
                count += 1
        tables[name] = {'rows': count, 'sha256': digest.hexdigest()}
    profiles = connection.execute('SELECT DISTINCT embedding_profile_id FROM document_chunks ORDER BY 1').fetchall()
    if any(row[0] != PROFILE_ID for row in profiles):
        raise OperationError('Stored vectors require a different embedding profile')
    return {
        'schema_revision': SCHEMA_REVISION,
        'postgres_major': connection.info.server_version // 10000,
        'vector_extension': extension[0],
        'embedding_profile': dict(BGE_PROFILE),
        'embedding_profile_id': PROFILE_ID,
        'stored_profile_ids': [row[0] for row in profiles],
        'tables': tables,
    }


def snapshot_transaction(connection) -> None:
    connection.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
    connection.execute("SET TIME ZONE 'UTC'")


def export_backup(directory: Path) -> None:
    directory.mkdir(mode=0o700)
    archive = directory / 'database.dump'
    try:
        with connect_database() as connection:
            snapshot_transaction(connection)
            snapshot = connection.execute('SELECT pg_export_snapshot()').fetchone()[0]
            manifest = describe_snapshot(connection)
            result = subprocess.run([
                '/usr/lib/postgresql/17/bin/pg_dump', '-h', '/run/pdf-agent-postgres',
                '-Fc', '--snapshot=' + snapshot, '-f', str(archive), 'pdf_agent',
            ], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=180)
            if result.returncode:
                raise OperationError('Native PostgreSQL backup failed')
        manifest.update(format=1, created_at=datetime.now(timezone.utc).isoformat(),
                        archive_sha256=file_hash(archive), archive_bytes=archive.stat().st_size)
        (directory / 'manifest.json').write_text(json.dumps(manifest, indent=2, allow_nan=False), encoding='utf-8')
        os.chmod(archive, 0o600)
    except BaseException:
        shutil.rmtree(directory)
        raise


def unique_object(pairs: list[tuple]) -> dict:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise OperationError('Backup manifest contains duplicate keys')
    return result


def invalid_constant(_value: str):
    raise OperationError('Backup manifest contains an invalid JSON number')


def read_backup(directory: Path) -> dict:
    manifest_path, archive = directory / 'manifest.json', directory / 'database.dump'
    if any(path.is_symlink() or not path.is_file() for path in (manifest_path, archive)):
        raise OperationError('Backup files must be regular files')
    if manifest_path.stat().st_size > 1024 * 1024:
        raise OperationError('Backup manifest is too large')
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'), object_pairs_hook=unique_object,
                          parse_constant=invalid_constant)
    if (type(manifest) is not dict or type(manifest.get('format')) is not int or manifest['format'] != 1
            or not isinstance(manifest.get('tables'), dict) or not manifest['tables']
            or manifest.get('archive_bytes') != archive.stat().st_size
            or manifest.get('archive_sha256') != file_hash(archive)):
        raise OperationError('Backup manifest or archive checksum is invalid')
    return manifest


def restore_check(directory: Path) -> dict:
    from psycopg import sql
    from utils.embeddings import BGE_PROFILE, PROFILE_ID
    from app.db.runtime import SCHEMA_REVISION

    manifest = read_backup(directory)
    if (manifest.get('embedding_profile') != dict(BGE_PROFILE)
            or manifest.get('embedding_profile_id') != PROFILE_ID
            or manifest.get('schema_revision') != SCHEMA_REVISION):
        raise OperationError('Backup requires a different application or embedding profile')
    database = 'restore_' + uuid.uuid4().hex
    with connect_database('postgres') as admin:
        admin.autocommit = True
        admin.execute(sql.SQL('CREATE DATABASE {} OWNER pdf_agent_migrate').format(sql.Identifier(database)))
        try:
            result = subprocess.run([
                '/usr/lib/postgresql/17/bin/pg_restore', '-h', '/run/pdf-agent-postgres',
                '--exit-on-error', '--single-transaction', '-d', database,
                str(directory / 'database.dump'),
            ], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=180)
            if result.returncode:
                raise OperationError('Isolated PostgreSQL restore failed')
            with connect_database(database) as restored:
                snapshot_transaction(restored)
                actual = describe_snapshot(restored)
            if any(manifest.get(key) != value for key, value in actual.items()):
                raise OperationError('Restored database does not match the backup manifest')
            return {'verified': True, 'tables': len(actual['tables']),
                    'schema_revision': actual['schema_revision']}
        finally:
            admin.execute(sql.SQL('DROP DATABASE {}').format(sql.Identifier(database)))


def runtime_status() -> dict:
    from app.db.runtime import SCHEMA_REVISION
    with connect_database() as connection:
        revision = connection.execute('SELECT version_num FROM alembic_version').fetchall()
        extension = connection.execute("SELECT extversion FROM pg_extension WHERE extname='vector'").fetchone()
        size = connection.execute('SELECT pg_database_size(current_database())').fetchone()[0]
        connections = connection.execute("SELECT count(*) FROM pg_stat_activity WHERE datname=current_database()").fetchone()[0]
    cgroup = Path('/sys/fs/cgroup')
    memory_stat = dict(line.split() for line in (cgroup / 'memory.stat').read_text().splitlines())
    return {
        'database_ready': revision == [(SCHEMA_REVISION,)] and extension is not None,
        'schema_revision': revision[0][0] if len(revision) == 1 else 'mismatch',
        'pgvector': extension[0] if extension else None,
        'database_bytes': size, 'database_connections': connections,
        'disk_free_bytes': shutil.disk_usage('/data').free,
        'memory_current_bytes': int((cgroup / 'memory.current').read_text()),
        'memory_peak_bytes': int((cgroup / 'memory.peak').read_text()),
        'memory_anon_bytes': int(memory_stat['anon']),
        'memory_file_bytes': int(memory_stat['file']),
        'memory_events': dict(line.split() for line in (cgroup / 'memory.events').read_text().splitlines()),
    }


def run_docker(*arguments: str, check: bool = True) -> subprocess.CompletedProcess:
    result = subprocess.run(['docker', *arguments], capture_output=True, text=True, encoding='utf-8',
                            timeout=300)
    if check and result.returncode:
        raise OperationError(f'Docker operation failed: {arguments[0]}')
    return result


def validate_container(container: str) -> None:
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,127}', container):
        raise OperationError('Invalid container name')


def worker(container: str, operation: str, *arguments: str, check: bool = True) -> subprocess.CompletedProcess:
    validate_container(container)
    return run_docker('exec', '--user', 'postgres', container, 'python', '-m',
                      'scripts.postgres_operations', operation, *arguments, check=check)


def backup_container(container: str, destination: Path) -> dict:
    validate_container(container)
    destination = destination.absolute()
    if destination.exists() or destination.is_symlink():
        raise OperationError('Backup destination already exists')
    destination.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix='.backup-partial-', dir=destination.parent))
    remote = '/tmp/pdf-agent-backup-' + uuid.uuid4().hex
    try:
        image = run_docker('inspect', '--format', '{{.Image}}', container).stdout.strip()
        worker(container, '_export', remote)
        run_docker('cp', container + ':' + remote + '/.', str(staging))
        manifest = read_backup(staging)
        manifest['image_id'] = image
        (staging / 'manifest.json').write_text(json.dumps(manifest, indent=2, allow_nan=False), encoding='utf-8')
        if destination.exists():
            raise OperationError('Backup destination appeared concurrently')
        os.rename(staging, destination)
        return {'backup': str(destination), 'tables': len(manifest['tables']),
                'archive_bytes': manifest['archive_bytes'], 'sha256': manifest['archive_sha256']}
    finally:
        # Only remove directories created by this invocation, never old backups.
        run_docker('exec', '--user', 'postgres', container, 'python', '-c',
                   'import shutil,sys; shutil.rmtree(sys.argv[1], ignore_errors=True)', remote, check=False)
        if staging.exists():
            if staging.resolve().parent != destination.parent.resolve():
                raise OperationError('Temporary backup directory escaped its parent')
            shutil.rmtree(staging)


def verify_backup(directory: Path, image_override: str | None) -> dict:
    manifest = read_backup(directory)
    image = image_override or manifest.get('image_id')
    if not isinstance(image, str) or not image or image.startswith('-'):
        raise OperationError('A locally available matching application image is required')
    run_docker('image', 'inspect', image)
    name = 'pdf-agent-restore-' + uuid.uuid4().hex[:12]
    volume = name + '-data'
    run_docker('volume', 'create', volume)
    started = time.monotonic()
    try:
        run_docker('run', '-d', '--pull', 'never', '--name', name, '--network', 'none',
                   '--cpus', '1', '--memory', '2g', '--memory-swap', '2g', '--no-healthcheck',
                   '-v', volume + ':/data', '--mount', f'type=bind,source={directory.resolve()},target=/backup,readonly',
                   '-e', 'PDF_AGENT_DATABASE_MODE=embedded', '-e', 'PDF_AGENT_DISABLE_LLM_API=1',
                   image, 'python', '-c', 'import time; time.sleep(600)')
        for _ in range(60):
            ready = worker(name, '_ready', check=False)
            if ready.returncode == 0:
                break
            time.sleep(0.5)
        else:
            raise OperationError('Isolated restore instance did not become ready')
        result = json.loads(worker(name, '_verify', '/backup').stdout)
        result['elapsed_seconds'] = round(time.monotonic() - started, 2)
        return result
    finally:
        run_docker('stop', '--timeout', '30', name, check=False)
        run_docker('rm', '-f', name, check=False)
        run_docker('volume', 'rm', volume)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest='operation', required=True)
    backup = subparsers.add_parser('backup')
    backup.add_argument('--container', required=True)
    backup.add_argument('--output', type=Path, required=True)
    verify = subparsers.add_parser('verify')
    verify.add_argument('directory', type=Path)
    verify.add_argument('--image')
    status = subparsers.add_parser('status')
    status.add_argument('--container', required=True)
    for operation in ('_export', '_verify'):
        internal = subparsers.add_parser(operation, help=argparse.SUPPRESS)
        internal.add_argument('directory', type=Path)
    subparsers.add_parser('_ready', help=argparse.SUPPRESS)
    subparsers.add_parser('_status', help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.operation == 'backup':
        result = backup_container(args.container, args.output)
    elif args.operation == 'verify':
        result = verify_backup(args.directory, args.image)
    elif args.operation == 'status':
        result = json.loads(worker(args.container, '_status').stdout)
    elif args.operation == '_export':
        if args.directory.parent != Path('/tmp') or not args.directory.name.startswith('pdf-agent-backup-'):
            raise OperationError('Invalid temporary backup path')
        export_backup(args.directory)
        result = {'exported': True}
    elif args.operation == '_verify':
        result = restore_check(args.directory)
    elif args.operation == '_ready':
        with connect_database() as connection:
            ready = connection.execute("SELECT NOT rolcanlogin FROM pg_roles WHERE rolname='pdf_agent_migrate'").fetchone()
            if ready != (True,):
                raise OperationError('Embedded database provisioning is incomplete')
        result = {'ready': True}
    else:
        result = runtime_status()
    print(json.dumps(result, allow_nan=False))


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        # CLI boundary also covers psycopg SQL errors without exposing their values.
        print(f'PostgreSQL operation failed ({type(error).__name__})', file=sys.stderr)
        sys.exit(1)
