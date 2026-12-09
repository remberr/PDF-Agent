"""Private container readiness probe. Public HTTP health stays a liveness check."""

import argparse
import os
import subprocess
import sys
import urllib.request
import ssl

from scripts.container_start import DB_NAME, DB_PORT, PG_BIN, SOCKET, admin_env, launch


def check_ready(certificate: str | None = None) -> None:
    port = int(os.environ.get('PORT', '8000'))
    if not 1 <= port <= 65535:
        raise ValueError('Invalid health probe port.')
    scheme = 'https' if certificate else 'http'
    handlers = [urllib.request.ProxyHandler({})]
    if certificate:
        handlers.append(urllib.request.HTTPSHandler(context=ssl.create_default_context(cafile=certificate)))
    opener = urllib.request.build_opener(*handlers)
    with opener.open(f'{scheme}://localhost:{port}/health', timeout=3) as response:
        if response.status != 200:
            raise RuntimeError('HTTP health is unavailable.')
    mode = os.environ.get('PDF_AGENT_DATABASE_MODE',
                          'embedded' if os.environ.get('RENDER') == 'true' else 'external')
    if mode == 'embedded':
        from app.db.runtime import SCHEMA_REVISION
        command = [str(PG_BIN / 'psql'), '-X', '-At', '-h', str(SOCKET), '-p', DB_PORT,
                   '-d', DB_NAME, '-v', 'ON_ERROR_STOP=1', '-c',
                   "SELECT version_num FROM alembic_version WHERE EXISTS "
                   "(SELECT 1 FROM pg_extension WHERE extname='vector')"]
        environment = admin_env() | {'PGCONNECT_TIMEOUT': '2', 'PGOPTIONS': '-c statement_timeout=2000'}
        process = launch(command, 'postgres', env=environment, stdout=subprocess.PIPE,
                         stderr=subprocess.DEVNULL, text=True)
        try:
            output, _ = process.communicate(timeout=3)
            if process.returncode != 0 or output.strip() != SCHEMA_REVISION:
                raise RuntimeError('PostgreSQL readiness is unavailable.')
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
    else:
        from app.db.runtime import dispose_engine, verify_schema
        try:
            verify_schema()
        finally:
            dispose_engine()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--tls-cert')
    try:
        check_ready(parser.parse_args().tls_cert)
    except Exception as error:
        # Health logs are operational metadata, never raw database or TLS errors.
        print(f'container readiness failed ({type(error).__name__})', file=sys.stderr)
        sys.exit(1)
