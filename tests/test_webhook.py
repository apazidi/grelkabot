import json
import os
import sqlite3
import tempfile
from concurrent.futures import ThreadPoolExecutor
from threading import Event
import unittest
from io import BytesIO
from unittest.mock import patch

import webhook


@unittest.skipUnless(os.name == "posix", "Linux/Unix webhook")
class Webhook(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, {"WEBHOOK_SECRET": "A"*40, "BOT_TOKEN":"9999:test",
                        "GRELKA_DATA_DIR":tmp.name, "DELIVERY_MODE":"instant", "ALLOWED_IDS":""})
        env.start()
        self.addCleanup(env.stop)
        self.events = []
        def capture(method, **args):
            self.events.append((method, args))
            return True
        mock = patch("webhook.Telegram", return_value=capture)
        mock.start()
        self.addCleanup(mock.stop)

    def post(self, doc, key="A"*40, method="POST"):
        body = json.dumps(doc).encode()
        status = []
        webhook.application({"wsgi.input":BytesIO(body), "CONTENT_LENGTH":str(len(body)),
                            "REQUEST_METHOD":method, "HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN":key},
                            lambda s,h:status.append(s))
        return int(status[0][:3])

    def test_webhook_validation(self):
        self.assertEqual(self.post({}, method="GET"),405)
        self.assertEqual(self.post({}, key=""),403)
        self.assertEqual(self.post({}, key="B"*40),403)
        self.assertEqual(self.post({}),400)
        self.assertFalse(self.events)

    def test_new_connection_each_request(self):
        def event(n, uid, text, button=False):
            msg = {"chat":{"id":uid,"type":"private"},"from":{"id":uid,"first_name":f"Имя{uid}"},
                   "message_id":n,"text":text}
            payload = {"callback_query":{"message":msg,"id":"c","from":msg["from"],"data":text}} if button else {"message":msg}
            self.assertEqual(self.post({"update_id":n, **payload}), 200)
        event(1,1,"/start")
        event(2,2,"/start")
        event(3,1,"/share")
        event(4,1,"Мне нужен лучик")
        event(5,1,"send:1",True)
        event(6,2,"sun:1",True)
        event(6,2,"sun:1",True)
        self.assertFalse(self.events)
        with webhook.service() as pair:
            webhook.drain(*pair)
        matches = [p for m,p in self.events if p.get("chat_id")==1 and "Лови лучик" in p["text"]]
        self.assertEqual(len(matches),1)
        self.assertIn("Имя2",matches[0]["text"])

    @staticmethod
    def update(n, text="/start"):
        return {"update_id": n, "message": {"from": {"id": 1}, "chat": {"id": 1, "type": "private"},
                                             "message_id": n, "text": text}}

    def test_no_ack_on_failed_transaction_and_retry_once(self):
        from bot import Bot
        with patch.object(Bot, "queue", side_effect=sqlite3.OperationalError("full")):
            self.assertEqual(self.post(self.update(1)), 503)
        with webhook.service() as (bot, api):
            self.assertIsNone(bot.one("SELECT 1 FROM users"))
            self.assertIsNone(bot.one("SELECT 1 FROM received"))
        self.assertEqual(self.post(self.update(1)), 200)
        self.assertEqual(self.post(self.update(1)), 200)
        self.assertFalse(self.events)
        with webhook.service() as pair:
            webhook.drain(*pair)
        self.assertEqual(len(self.events), 1)

    def test_slow_delivery_does_not_hold_webhook_or_duplicate_callbacks(self):
        started, release = Event(), Event()
        def slow(method, **params):
            self.events.append((method, params))
            if len(self.events) == 1:
                started.set()
                if not release.wait(5):
                    raise AssertionError("webhook waited for Telegram")
            return True
        def send():
            with webhook.service() as (bot, _):
                webhook.drain(bot, slow)
        self.assertEqual(self.post(self.update(1)), 200)
        self.assertFalse(self.events)
        callback = {"update_id": 3, "callback_query": {"id": "third", "data": "mine",
                    "message": self.update(3)["message"], "from": {"id": 1}}}
        with ThreadPoolExecutor(max_workers=1) as pool:
            sending = pool.submit(send)
            try:
                self.assertTrue(started.wait(5))
                self.assertEqual(self.post(self.update(2, "/help")), 200)
                self.assertEqual(self.post(callback), 200)
                self.assertEqual(self.post(callback), 200)
                with webhook.service() as (bot, api):
                    self.assertEqual(bot.one("SELECT COUNT(*) FROM outbox")[0], 4)
                    webhook.drain(bot, api)
                self.assertEqual(len(self.events), 1)
            finally:
                release.set()
            sending.result()
        self.assertEqual([m for m, _ in self.events],
                         ["sendMessage", "answerCallbackQuery", "sendMessage", "sendMessage"])
        self.assertEqual(self.events[1][1], {"callback_query_id": "third"})

    def test_worker_picks_up_new_update_between_passes_and_retries_on_restart(self):
        clock = [100.0]
        def pause(seconds):
            clock[0] += seconds
            if clock[0] == 100.5:
                self.assertEqual(self.post(self.update(1)), 200)
        def offline(*args, **kwargs):
            raise webhook.ApiError(503)
        with webhook.service() as (bot, _), patch.object(webhook.time, "monotonic", lambda: clock[0]), \
                patch.object(webhook.time, "sleep", pause), self.assertLogs(level="WARNING"):
            bot.now = lambda: int(clock[0])
            real_open = webhook.open_bot

            def open_at_clock(*args, **kw):
                receiver = real_open(*args, **kw)
                receiver.now = bot.now
                return receiver

            with patch.object(webhook, "open_bot", open_at_clock):
                webhook.worker(bot, offline, duration=1)
            self.assertEqual(bot.one("SELECT attempts FROM outbox")[0], 1)
        with webhook.service() as (bot, api):
            bot.now = lambda: 103
            webhook.drain(bot, api)
            webhook.drain(bot, api)
        self.assertEqual(len(self.events), 1)

    def test_allowlist_worker_preserves_closed_test_notice(self):
        with patch.dict(os.environ, {"ALLOWED_IDS": "2"}):
            self.assertEqual(self.post(self.update(1)), 200)
            with webhook.service() as pair:
                webhook.drain(*pair)
        self.assertIn("закрытый тест", self.events[0][1]["text"])

    def test_other_webhook_never_overwritten(self):
        with patch.dict(os.environ, {"WEBHOOK_URL":"https://example.org/bot"}), patch("webhook.Telegram") as api:
            api.return_value.return_value={"url":"https://example.org/existing"}
            with self.assertRaises(ValueError):
                webhook.enable()
            self.assertEqual(api.return_value.call_count, 1)
