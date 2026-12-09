import json
import unittest
from pathlib import Path


class DevcontainerConfigurationTests(unittest.TestCase):
    def test_web_entrypoints_and_retired_prototype(self):
        config = json.loads(Path('.devcontainer/devcontainer.json').read_text(encoding='utf-8'))
        self.assertIn('Web', config['name'])
        self.assertIn('app/main.py', config['customizations']['codespaces']['openFiles'])
        self.assertEqual(config['forwardPorts'], [8000, 5173])
        self.assertEqual(config['containerEnv']['PDF_AGENT_DISABLE_LLM_API'], '1')
        self.assertIn('requirements.api.lock.txt', config['postCreateCommand'])
        self.assertNotIn('streamlit', str(config).lower())
        self.assertFalse(Path('main.py').exists())
        requirements = Path('requirements.txt').read_text(encoding='utf-8')
        self.assertNotIn('streamlit', requirements.lower())
        self.assertIn('-r requirements.api.txt', requirements)
