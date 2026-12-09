import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from migration_tools.snapshot import sha256, snapshot, verify_snapshot


class MigrationIntegrityTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.source = self.root / 'source'
        self.source.mkdir()
        self.destination = self.root / 'snapshot'
        self.sid = 'a' * 32

    def database(self, names='[]', messages='[]'):
        index = self.source / 'vectorstores' / self.sid
        with closing(sqlite3.connect(self.source / 'sessions.db')) as connection:
            connection.execute('CREATE TABLE sessions(session_id TEXT,loaded_pdfs TEXT,messages TEXT,vectorstore_path TEXT,document_count INTEGER)')
            connection.execute('INSERT INTO sessions VALUES(?,?,?,?,?)',
                               (self.sid, names, messages, str(index), 0))
            connection.commit()
        return index

    def test_empty_omitted_and_wrong_count_manifests_rejected(self):
        self.database()
        original = snapshot(self.source, self.destination)
        for changes in ({'files': {}}, {'session_count': 0}, {'format': True}):
            with self.subTest(changes=changes):
                (self.destination / 'manifest.json').write_text(json.dumps(original | changes), encoding='utf-8')
                with self.assertRaises(ValueError):
                    verify_snapshot(self.destination)

    def test_required_database_and_both_index_files_cannot_be_omitted(self):
        index = self.database('["synthetic.pdf"]')
        index.mkdir(parents=True)
        for name in ('index.faiss', 'index.pkl'):
            (index / name).write_bytes(b'synthetic integrity fixture')
        manifest = snapshot(self.source, self.destination)
        for missing in list(manifest['files']):
            changed = dict(manifest, files={key: value for key, value in manifest['files'].items() if key != missing})
            (self.destination / 'manifest.json').write_text(json.dumps(changed), encoding='utf-8')
            with self.subTest(missing=missing), self.assertRaises(ValueError):
                verify_snapshot(self.destination)

    def test_duplicate_keys_and_nonfinite_manifest_rejected(self):
        self.database()
        manifest = snapshot(self.source, self.destination)
        valid = json.dumps(manifest)
        for raw in ('{"format":1,' + valid[1:], valid[:-1] + ',"extra":NaN}',
                    valid[:-1] + ',"extra":1e999}'):
            (self.destination / 'manifest.json').write_text(raw, encoding='utf-8')
            with self.subTest(raw=raw[:24]), self.assertRaises(ValueError):
                verify_snapshot(self.destination)

    def test_invalid_legacy_json_fails_without_publishing_or_changing_input(self):
        self.database()
        for value in ('[{"cost":NaN}]', '[{"x":1,"x":2}]', '[{"content":"\\ud800"}]'):
            with closing(sqlite3.connect(self.source / 'sessions.db')) as connection:
                connection.execute('UPDATE sessions SET messages=?', (value,))
                connection.commit()
            before = sha256(self.source / 'sessions.db')
            target = self.root / ('invalid-' + str(len(list(self.root.iterdir()))))
            with self.subTest(value=value), self.assertRaises(ValueError):
                snapshot(self.source, target)
            self.assertFalse(target.exists())
            self.assertEqual(sha256(self.source / 'sessions.db'), before)

    def test_missing_index_failure_never_publishes_partial_destination(self):
        index = self.database('["synthetic.pdf"]')
        index.mkdir(parents=True)
        (index / 'index.faiss').write_bytes(b'synthetic')
        before = sha256(self.source / 'sessions.db')
        with self.assertRaises((OSError, ValueError)):
            snapshot(self.source, self.destination)
        self.assertFalse(self.destination.exists())
        self.assertEqual(sha256(self.source / 'sessions.db'), before)
