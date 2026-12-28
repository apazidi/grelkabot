import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import host


@unittest.skipUnless(os.name == "posix", "Linux hosting")
class PrivateHost(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        for effect in (patch.object(host, "ROOT", Path(temp.name) / "private"),
                       patch.dict(os.environ, {}), patch("sys.stdin.isatty", return_value=True),
                       patch("sys.stdout", new_callable=io.StringIO)):
            effect.start()
            self.addCleanup(effect.stop)

    def init(self):
        with patch("builtins.input", side_effect=["https://example.org/telegram","1,2"]), \
             patch("getpass.getpass", return_value="1:dummy"):
            host.configure()

    def test_config_is_private_and_cannot_be_overwritten(self):
        self.init()
        host.load()
        self.assertEqual(len(os.environ["WEBHOOK_SECRET"]),43)
        path = host.ROOT / "config.json"
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        with self.assertRaises(ValueError):
            self.init()
        path.chmod(0o644)
        with self.assertRaises(ValueError):
            host.load()

    def test_route_and_closed_default(self):
        def status(path):
            data = []
            host.application({"PATH_INFO":path, "REQUEST_METHOD":"POST"},lambda code,headers:data.append(code))
            return data[0][:3]
        self.assertEqual(status("/"),"404")
        self.assertEqual(status("/telegram"),"503")
        self.init()
        self.assertEqual(status("/telegram"),"403")
