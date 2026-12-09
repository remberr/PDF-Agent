import os
import unittest
from unittest.mock import Mock, patch

from app.main import app, lifespan


class StartupReadinessTests(unittest.IsolatedAsyncioTestCase):
    async def test_preloads_embedding_before_entering_lifespan(self):
        calls = []
        with patch.dict(os.environ, {'PDF_AGENT_PRELOAD_EMBEDDINGS': '1'}), patch.multiple(
            'app.main',
            init_session_store=Mock(side_effect=lambda: calls.append('database')),
            get_bge_embeddings=Mock(side_effect=lambda: calls.append('model')),
            cleanup_expired_sessions=Mock(side_effect=lambda: calls.append('cleanup')),
            dispose_engine=Mock(side_effect=lambda: calls.append('dispose')),
        ):
            async with lifespan(app):
                self.assertEqual(calls, ['database', 'model', 'cleanup'])
            self.assertEqual(calls[-1], 'dispose')

    async def test_missing_model_aborts_startup_and_disposes_database(self):
        dispose = Mock()
        with patch.dict(os.environ, {'PDF_AGENT_PRELOAD_EMBEDDINGS': '1'}), patch.multiple(
            'app.main', init_session_store=Mock(),
            get_bge_embeddings=Mock(side_effect=OSError('private model cache location')),
            cleanup_expired_sessions=Mock(), dispose_engine=dispose,
        ):
            with self.assertRaisesRegex(RuntimeError, '^Application dependency initialization failed.$'):
                async with lifespan(app):
                    self.fail('Startup accepted a missing model')
            dispose.assert_called_once()

    async def test_external_development_can_keep_lazy_loading(self):
        model = Mock()
        with patch.dict(os.environ, {'PDF_AGENT_PRELOAD_EMBEDDINGS': '0'}), patch.multiple(
            'app.main', init_session_store=Mock(), get_bge_embeddings=model,
            cleanup_expired_sessions=Mock(), dispose_engine=Mock(),
        ):
            async with lifespan(app):
                model.assert_not_called()

    async def test_database_failure_does_not_start_model_or_accept_traffic(self):
        model, dispose = Mock(), Mock()
        with patch.dict(os.environ, {'PDF_AGENT_PRELOAD_EMBEDDINGS': '1'}), patch.multiple(
            'app.main', init_session_store=Mock(side_effect=RuntimeError('schema unavailable')),
            get_bge_embeddings=model, cleanup_expired_sessions=Mock(), dispose_engine=dispose,
        ):
            with self.assertRaisesRegex(RuntimeError, '^Application dependency initialization failed.$'):
                async with lifespan(app):
                    self.fail('Startup accepted an unavailable database')
            model.assert_not_called()
            dispose.assert_called_once()
