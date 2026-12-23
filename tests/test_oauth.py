import pathlib
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import setup_youtube_oauth as oauth


class Consent(unittest.TestCase):
    def test_replacement(self) -> None:
        scopes = oauth.SCOPES + [oauth.ANALYTICS]
        with tempfile.TemporaryDirectory(dir=".") as d:
            path = pathlib.Path(d) / "test.json"
            path.write_bytes(b"prior")
            with patch.object(oauth, "TOKEN_PATH", path), patch.object(oauth, "channel", return_value="same"):
                for granted, token, expected, old in [
                    (oauth.SCOPES, "fake", "same", b"prior"),
                    (scopes, None, "same", b"prior"),
                    (scopes, "fake", "different", b"prior"),
                    (scopes, "fake", "same", b"stale"),
                ]:
                    creds = SimpleNamespace(granted_scopes=granted, refresh_token=token,
                                            client_id="fixture", client_secret="fixture")
                    with self.assertRaises((ValueError, RuntimeError)):
                        oauth.save(creds, scopes, expected, old)
                    self.assertEqual(path.read_bytes(), b"prior")
                oauth.save(creds, scopes, "same", b"prior")
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                self.assertEqual(list(path.parent.iterdir()), [path])
