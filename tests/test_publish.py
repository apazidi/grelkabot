import unittest

from tools.check_staged import safe


class Publish(unittest.TestCase):
    def test_private_files_are_rejected(self):
        for path in ["private/config.json", ".env", "test/.env.prod", "db.sqlite3-wal",
                     "server.key", "x.zip", "data/user.json", "archive/messages.txt"]:
            self.assertFalse(safe(path,b""), path)

    def test_credentials_are_rejected_even_in_allowed_files(self):
        for value in [b"00000000:" + b"x"*35, b"-----BEGIN " + b"PRIVATE KEY-----",
                      b"WEBHOOK_SECRET=" + b"x"*36, b"ghp_" + b"0"*36]:
            self.assertFalse(safe("README.md",value))
        self.assertTrue(safe("bot.py",b'token = os.getenv("BOT_TOKEN")'))
