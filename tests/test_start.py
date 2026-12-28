import io
import os
import tempfile
import unittest
from unittest.mock import patch
import telegram_bot


class Launcher(unittest.TestCase):
    def test_start_and_refuse_existing_webhook(self):
        for url in ("", "https://example.org/old"):
            with self.subTest(url=url), tempfile.TemporaryDirectory() as tmp, \
                    patch.dict(os.environ, {"BOT_TOKEN":"1:secret","GRELKA_DATA_DIR":tmp,"ALLOWED_IDS":"123"}), \
                    patch.object(telegram_bot,"Telegram") as api, patch.object(telegram_bot,"run") as run, \
                    patch("sys.stdout", new_callable=io.StringIO) as output, patch("os.umask"):
                api.return_value.side_effect = [{"id":1, "username":"demo_bot"},{"url":url},True]
                if url:
                    with self.assertRaises(ValueError):
                        telegram_bot.main()
                    self.assertEqual(api.return_value.call_count,2)
                    run.assert_not_called()
                else:
                    telegram_bot.main()
                    run.assert_called_once()
                    self.assertIn("по списку",output.getvalue())
                    self.assertNotIn("secret",output.getvalue())
