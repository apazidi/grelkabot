"""Run the hosted Linux worker against a temporary home and a fake Telegram API."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

if os.name == "posix":
    import worker


@unittest.skipUnless(os.name == "posix", "Linux polling worker")
class Worker(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for ctx in (patch.object(worker, "ROOT", self.root), patch.dict(os.environ, {}, clear=True),
                    patch("os.umask"), patch.object(worker.http, "HTTPSConnection")):
            mock = ctx.start()
            self.addCleanup(ctx.stop)
        self.connection = mock.return_value
        self.conf = self.root / "config.json"
        self.conf.write_text(json.dumps({"token": "7:offline", "ids": "1"}))
        self.conf.chmod(0o600)

    @staticmethod
    def response(result):
        reply = Mock(status=200, will_close=False)
        reply.read.return_value = json.dumps({"ok": True, "result": result}).encode()
        return reply

    def test_public_poll_replay_reuses_connection_without_logging_content(self):
        (self.root / "public").touch()
        event = {"update_id": 101, "message": {"from": {"id": 2, "first_name": "Private"},
                 "chat": {"type": "private", "id": 2}, "text": "/start", "date": 100}}
        replies = iter([self.response([event]), self.response({"message_id": 1}),
                        self.response([event])])
        def receive():
            response = next(replies, None)
            if response is None:
                (self.root / "paused").touch()
                return self.response([])
            return response
        self.connection.getresponse.side_effect = receive
        worker.once()
        self.connection.connect.assert_called_once()
        self.connection.close.assert_called_once()
        calls = self.connection.request.call_args_list
        self.assertEqual([call.args[1].split("/")[-1] for call in calls],
                         ["getUpdates", "sendMessage", "getUpdates", "getUpdates"])
        self.assertEqual(json.loads(calls[1].args[2])["chat_id"], 2)
        self.assertIn("Грелка", json.loads(calls[1].args[2])["text"])
        self.assertEqual(json.loads(calls[2].args[2])["offset"], 102)
        health = (self.root / "health").read_text()
        self.assertIn("getUpdates OK updates=1 lag=", health)
        for value in ("7:offline", "Private", "/start", "chat_id", "Грелка"):
            self.assertNotIn(value, health)
        self.assertTrue((self.root / "status").read_text().endswith(" OK"))

    def test_closed_and_paused_modes(self):
        with patch.object(worker, "loop") as loop:
            worker.once()
            self.assertEqual(loop.call_args.args[0].allowed, {1})
            (self.root / "paused").touch()
            worker.once()
            loop.assert_called_once()
        self.connection.request.assert_not_called()

    def test_unsafe_config_does_not_start_polling(self):
        self.conf.chmod(0o644)
        worker.once()
        self.connection.request.assert_not_called()
        self.assertTrue((self.root / "status").read_text().endswith(" ERROR"))

    def test_transient_poll_failure_retries_but_conflict_pauses(self):
        conflict = Mock(status=409, will_close=True)
        conflict.read.return_value = b'{"ok": false, "error_code": 409}'
        self.connection.getresponse.side_effect = [TimeoutError(), conflict]
        with patch.object(worker.time, "sleep") as sleep:
            worker.once()
        sleep.assert_called_once_with(2)
        self.assertEqual(self.connection.connect.call_count, 2)
        self.assertTrue((self.root / "paused").is_file())
        self.assertTrue((self.root / "status").read_text().endswith(" Telegram 409"))

    def test_second_worker_does_not_poll_while_locked(self):
        with (self.root / "worker.lock").open("a") as lock:
            worker.fcntl.flock(lock, worker.fcntl.LOCK_EX)
            with patch.object(worker.time, "monotonic", side_effect=[0, 1, 60]), \
                    patch.object(worker.time, "sleep") as sleep:
                worker.once()
            sleep.assert_called_once_with(0.2)
        self.connection.request.assert_not_called()

    def test_pilot_isolated_and_public_flag_is_rejected(self):
        cfg = json.loads(self.conf.read_text())
        cfg.update(pilot=True, ids="1,2")
        self.conf.write_text(json.dumps(cfg))
        with patch.object(worker, "loop") as loop:
            worker.once()
            trial = loop.call_args.args[0]
            self.assertTrue(trial.pilot)
            self.assertEqual(trial.allowed, {1, 2})
            self.assertTrue((self.root / "data/7.pilot.sqlite3").is_file())
            self.assertFalse((self.root / "data/7.sqlite3").exists())
            (self.root / "public").touch()
            worker.once()
            self.assertTrue((self.root / "status").read_text().endswith(" ERROR"))
            loop.assert_called_once()
            self.conf.write_text(json.dumps(dict(cfg, pilot="false")))
            worker.once()
            loop.assert_called_once()

    def test_backlog_short_poll_and_stop_between_sends(self):
        from bot import Bot
        bot = Bot(":memory:")
        self.addCleanup(bot.close)
        with bot.db:
            for uid in range(30):
                bot.send(uid, "test")
        calls = []
        def api(method, **args):
            calls.append(method)
            if method == "getUpdates":
                self.assertEqual(args["timeout"], 0)
                return []
            if len(calls) == 14:
                (self.root / "paused").touch()
        worker.loop(bot, api)
        self.assertEqual(calls.count("getUpdates"), 1)
        self.assertEqual(bot.one("SELECT count(*) FROM outbox")[0], 17)

    def test_retry_after_survives_cron_even_for_callback(self):
        from bot import Bot
        path = self.root / "tmp.db"
        bot = Bot(path)
        with bot.db:
            bot.queue(1, "answerCallbackQuery", {"callback_query_id":"test"}, kind="callback")
            bot.send(2, "test")
        api = Mock(deadline=None, side_effect=worker.ApiError(429, 90))
        with self.assertLogs(level="WARNING"):
            worker.loop(bot, api)
        bot.close()
        reopened = Bot(path)
        self.addCleanup(reopened.close)
        worker.loop(reopened, api)
        api.assert_called_once()
        self.assertEqual(reopened.one("SELECT count(*) FROM outbox")[0], 1)
        self.assertTrue((self.root / "status").read_text().endswith(" Telegram 429"))

    def test_open_pilot_needs_both_explicit_mode_and_public_flag(self):
        cfg = json.loads(self.conf.read_text())
        self.conf.write_text(json.dumps(dict(cfg, pilot="open")))
        with patch.object(worker, "loop") as loop:
            worker.once()
            self.assertTrue(loop.call_args.args[0].pilot)
            self.assertEqual(loop.call_args.args[0].allowed, {1})
            (self.root / "public").touch()
            worker.once()
            self.assertTrue(loop.call_args.args[0].pilot)
            self.assertEqual(loop.call_args.args[0].allowed, set())
            (self.root / "public").unlink()
            worker.once()
            self.assertEqual(loop.call_args.args[0].allowed, {1})
        self.connection.request.assert_not_called()

    def test_explicit_profile_writes_and_verifies_both_locales(self):
        fields = {}
        def api(method, language_code, **kwargs):
            key = (method[3:], language_code)
            if method.startswith("set"):
                fields[key] = kwargs if "commands" not in kwargs else kwargs["commands"]
                return True
            return fields[key]
        worker.set_profile(api)
        self.assertEqual(len(fields), 6)
        self.assertIn("Старт", fields["MyDescription", "ru"]["description"])
        self.assertLessEqual(len(fields["MyShortDescription", ""]["short_description"]), 120)
        self.assertIn("read", {c["command"] for c in fields["MyCommands", "ru"]})
        with self.assertRaises(ValueError):
            worker.set_profile(lambda *a, **kw: {"description":"old"})

    def test_mixed_trial_spread_and_burst_deliver_to_correct_authors(self):
        from tools.pilot_drill import journey
        for interval in (6, 0):
            with self.subTest(interval=interval), tempfile.TemporaryDirectory() as home:
                p95, last, replies = journey(Path(home), interval)
                self.assertEqual(replies, 20)
                self.assertLessEqual(p95, last)
                self.assertLess(last, 30 if not interval else 5)
