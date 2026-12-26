"""Startup configuration, and the promise that tests never touch the developer's database."""
import unittest
from pathlib import Path
from unittest.mock import patch

from support import DB_PATH, server
from scripts import serve

ROOT = Path(__file__).resolve().parent.parent


class SetupTests(unittest.TestCase):
    def test_tests_use_a_temporary_database(self):
        opened = server.commerce.db.execute('PRAGMA database_list').fetchone()['file']
        self.assertEqual(Path(opened).resolve(), Path(DB_PATH).resolve())
        self.assertFalse(Path(opened).resolve().is_relative_to(ROOT))

    def test_loopback_mcp_address_follows_the_port(self):
        for stale in (None, '', 'http://127.0.0.1:8000/mcp', 'http://localhost:9/mcp', 'http://[::1]:8000/mcp'):
            self.assertEqual(serve.internal_mcp_url(stale, 8080), 'http://127.0.0.1:8080/mcp')
        self.assertEqual(serve.internal_mcp_url('https://mcp.example.com/mcp', 8080), 'https://mcp.example.com/mcp')
        self.assertNotIn('MCP_INTERNAL_URL', (ROOT / '.env.example').read_text())

    def start(self, **environment):
        with patch.dict('os.environ', environment, clear=True), patch.object(serve, 'load_dotenv'), \
                patch.object(serve, 'prepare'), patch.object(serve.uvicorn, 'run') as run, \
                patch.object(serve.logging.getLogger('twiggy'), 'warning') as warning:
            serve.main()
        return run, warning

    def test_starts_without_a_model_key_and_says_so(self):
        run, warning = self.start()
        run.assert_called_once()
        self.assertIn('GEMINI_API_KEY is not set', warning.call_args[0][0])
        self.assertFalse(self.start(GEMINI_API_KEY='x')[1].called)

    def test_binding_all_interfaces_needs_the_public_origin(self):
        with self.assertRaisesRegex(SystemExit, 'PUBLIC_ORIGIN'):
            self.start(HOST='0.0.0.0')


if __name__ == '__main__':
    unittest.main()
