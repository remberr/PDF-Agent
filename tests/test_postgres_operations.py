import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.postgres_operations import OperationError, backup_container, read_backup, verify_backup, worker


class BackupBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name)
        self.archive = self.directory / 'database.dump'
        self.archive.write_bytes(b'local synthetic archive')
        self.manifest = {
            'format': 1, 'tables': {'sessions': {'rows': 0, 'sha256': hashlib.sha256(b'').hexdigest()}},
            'archive_bytes': self.archive.stat().st_size,
            'archive_sha256': hashlib.sha256(self.archive.read_bytes()).hexdigest(),
        }
        self.write_manifest()

    def write_manifest(self):
        (self.directory / 'manifest.json').write_text(json.dumps(self.manifest), encoding='utf-8')

    def test_valid_archive_then_corruption_rejected(self):
        self.assertEqual(read_backup(self.directory), self.manifest)
        self.archive.write_bytes(b'corrupted archive')
        with self.assertRaises(OperationError):
            read_backup(self.directory)

    def test_missing_file_and_empty_manifest_rejected(self):
        self.manifest['tables'] = {}
        self.write_manifest()
        with self.assertRaises(OperationError):
            read_backup(self.directory)
        self.archive.unlink()
        with self.assertRaises(OperationError):
            read_backup(self.directory)

    def test_duplicate_keys_nonfinite_numbers_and_wrong_root_rejected(self):
        for raw in ('{"format":1,"format":1}', '{"format":NaN}', '[]',
                    '{"format":true}', '{"format":Infinity}'):
            with self.subTest(raw=raw):
                (self.directory / 'manifest.json').write_text(raw, encoding='utf-8')
                with self.assertRaises(OperationError):
                    read_backup(self.directory)

    def test_existing_backup_never_overwritten(self):
        before = self.archive.read_bytes()
        with patch('scripts.postgres_operations.run_docker') as docker:
            with self.assertRaises(OperationError):
                backup_container('synthetic-container', self.directory)
        docker.assert_not_called()
        self.assertEqual(self.archive.read_bytes(), before)

    def test_failed_export_does_not_publish_partial_backup(self):
        destination = self.directory / 'new-backup'
        with patch('scripts.postgres_operations.run_docker') as docker, \
                patch('scripts.postgres_operations.worker', side_effect=OperationError('synthetic failure')):
            docker.return_value.stdout = 'sha256:synthetic'
            with self.assertRaises(OperationError):
                backup_container('synthetic-container', destination)
        self.assertFalse(destination.exists())
        self.assertEqual(list(self.directory.glob('.backup-partial-*')), [])
        self.assertTrue(self.archive.is_file())

    def test_invalid_image_and_container_never_start_docker(self):
        with patch('scripts.postgres_operations.run_docker') as docker:
            with self.assertRaises(OperationError):
                verify_backup(self.directory, '--privileged')
            with self.assertRaises(OperationError):
                worker('--privileged', '_status')
            with self.assertRaises(OperationError):
                backup_container('--privileged', self.directory / 'new')
        docker.assert_not_called()
