import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from alembic import command
from alembic.config import Config
from sqlalchemy import func, select

from app.db.engine import create_database_engine
from app.db.schema import sessions
from migration_tools.import_legacy import import_snapshot
from migration_tools.snapshot import snapshot
from tests.test_postgres_connection import local_test_settings
from tests.test_pgvector_storage import SyntheticEmbeddings


@unittest.skipUnless(os.getenv('PDF_AGENT_RUN_POSTGRES_TESTS') == '1', 'opt-in isolated PostgreSQL')
class MigrationAtomicityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = create_database_engine(local_test_settings(os.environ))
        with cls.engine.begin() as connection:
            config = Config('alembic.ini')
            config.attributes['connection'] = connection
            command.upgrade(config, 'head')

    @classmethod
    def tearDownClass(cls):
        cls.engine.dispose()

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.sid = uuid4().hex
        self.addCleanup(self.remove_owned_session)
        source = self.root / 'source'
        source.mkdir()
        with closing(sqlite3.connect(source / 'sessions.db')) as connection:
            connection.execute('CREATE TABLE sessions(session_id TEXT,loaded_pdfs TEXT,messages TEXT,vectorstore_path TEXT,document_count INTEGER,created_at INTEGER,updated_at INTEGER)')
            connection.execute('INSERT INTO sessions VALUES(?,?,?,?,?,?,?)', (self.sid, '[]', '[{"role":"user","content":"synthetic"}]', None, 0, 1000, 1000))
            connection.commit()
        self.backup = self.root / 'backup'
        snapshot(source, self.backup)

    def remove_owned_session(self):
        with self.engine.begin() as connection:
            connection.execute(sessions.delete().where(sessions.c.session_id == self.sid))

    def count_owned(self):
        with self.engine.connect() as connection:
            return connection.scalar(select(func.count()).select_from(sessions).where(sessions.c.session_id == self.sid))

    def test_verification_failure_rolls_back_before_commit(self):
        with patch('migration_tools.import_legacy.verify_import', side_effect=ValueError('synthetic reconciliation failure')):
            with self.assertRaises(ValueError):
                import_snapshot(self.backup, self.engine, embeddings=SyntheticEmbeddings())
        self.assertEqual(self.count_owned(), 0)

    def test_export_failure_never_publishes_and_source_is_unchanged(self):
        from migration_tools.export_legacy import export_legacy
        import_snapshot(self.backup, self.engine, embeddings=SyntheticEmbeddings())
        destination = self.root / 'failed-export'
        with patch('migration_tools.export_legacy.sqlite3.connect', side_effect=OSError('synthetic write failure')):
            with self.assertRaises(OSError):
                export_legacy(destination, self.engine, session_ids=[self.sid])
        self.assertFalse(destination.exists())
        self.assertEqual(self.count_owned(), 1)

    @unittest.skipUnless(os.getenv('PDF_AGENT_RUN_LEGACY_RECOVERY_TESTS') == '1', 'opt-in FAISS recovery')
    def test_valid_unit_vector_paired_with_wrong_text_never_commits(self):
        import faiss
        import numpy as np
        from langchain_core.documents import Document
        from app.services import postgres_store
        from migration_tools.export_legacy import export_legacy
        from migration_tools.snapshot import write_manifest

        import_snapshot(self.backup, self.engine, embeddings=SyntheticEmbeddings())
        with patch.object(postgres_store, 'get_engine', return_value=self.engine):
            postgres_store.commit_document(self.sid, 'synthetic.pdf', 1,
                [Document(page_content='synthetic source', metadata={'source': 'synthetic.pdf', 'page': 0})],
                [SyntheticEmbeddings().embed_query('synthetic source')])
        recovery = self.root / 'vector-recovery'
        export_legacy(recovery, self.engine, session_ids=[self.sid])
        self.remove_owned_session()
        index = faiss.IndexFlatIP(1024)
        wrong = np.zeros((1, 1024), dtype=np.float32)
        wrong[0, 1] = 1
        index.add(wrong)
        faiss.write_index(index, str(recovery / 'vectorstores' / self.sid / 'index.faiss'))
        write_manifest(recovery)
        with self.assertRaisesRegex(ValueError, 'Embedding does not match'):
            import_snapshot(recovery, self.engine, embeddings=SyntheticEmbeddings())
        self.assertEqual(self.count_owned(), 0)
