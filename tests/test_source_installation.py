"""Deployment boundaries of a source checkout, without a live server."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import jimitalk_phone as app


class InstallationTests(unittest.TestCase):
    def test_cache_is_local_stable_and_not_shared_between_installations(self):
        with tempfile.TemporaryDirectory() as directory:
            def key(name):
                folder = Path(directory, name)
                with patch.dict(os.environ, FLET_APP_STORAGE_DATA=str(folder)):
                    return app.LocalStore()._ai_storage_key()

            first = key("one")
            self.assertEqual(len(first), 32)
            self.assertEqual(first, key("one"))
            self.assertNotEqual(first, key("two"))
            Path(directory, "one", "ai_services", "installation.key").write_bytes(b"invalid")
            with self.assertRaises(ValueError):
                key("one")

    def test_legacy_provider_fails_closed_without_deployment_credentials(self):
        with patch.dict(os.environ, JIMI_LEGACY_AI_API_KEY=""):
            with self.assertRaises(app.ApiError):
                app._desktop_api_key()
        with patch.dict(os.environ, JIMI_LEGACY_AI_API_KEY="example.only"):
            self.assertEqual("example.only", app._desktop_api_key())
