"""Regressions from the December review. Real SQLite connections, no network."""
import json
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from bot import ApiError, Bot
from tests import test_roundtrip as rt


class Review(unittest.TestCase):
    start = rt.RoundTrip.start

    def setUp(self):
        rt.RoundTrip.setUp(self)
        self.c.opts.update(window=86400, mode="instant")
        self.c.restart()

    def message(self, uid, text, **extra):
        c = self.c
        c.update_id += 1
        return {"update_id": c.update_id, "message": {
            "message_id": c.update_id, "from": {"id": uid},
            "chat": {"id": uid, "type": "private"}, "text": text, **extra}}

    def test_reply_conflict_is_not_stored_or_sent_even_after_restart(self):
        self.start(3)
        c = self.c
        c.share(1, "Релиз")
        c.post(3, data=c.button(3, "написать", "Релиз"))
        c.share(2, "Марафон")
        mid, invitation = next((i, p) for i, (m, p) in enumerate(c.events, 1)
                               if m == "sendMessage" and p["chat_id"] == 3 and "Марафон" in p["text"])
        reply = {"message_id": mid, "chat": {"id": 3, "type": "private"},
                 "from": {"id": 900, "is_bot": True}, "text": invitation["text"],
                 "reply_markup": invitation["reply_markup"]}
        c.restart()
        c.bot.handle(self.message(3, "Поздравляю с забегом!", reply_to_message=reply))
        c.restart()
        c.flush()
        self.assertIn("Написать", c.messages(3)[-1]["text"])
        c.post(3, "Повтор без выбора")
        self.assertFalse(c.bot.one("SELECT 1 FROM invitations WHERE feedback IS NOT NULL"))
        for uid in (1, 2):
            self.assertNotIn("забегом", str(c.messages(uid)))
            self.assertNotIn("Повтор без выбора", str(c.messages(uid)))
        c.post(3, data=c.button(3, "написать", "Марафон"))
        c.restart()
        c.post(3, "С финишем!")
        self.assertNotIn("С финишем!", str(c.messages(1)))
        self.assertIn("С финишем!", c.messages(2)[-1]["text"])
        self.assertIn("@user3", c.messages(2)[-1]["text"])
        self.assertEqual([tuple(r) for r in c.bot.sql(
            "SELECT sid,reader,feedback FROM invitations WHERE feedback IS NOT NULL")],
            [(2, 3, "С финишем!")])

    def extra(self):
        c = self.c
        c.post(1, "/share")
        c.post(1, "Тестовая история")
        c.post(1, data=c.button(1, "ещё 10"))

    def test_erasure_does_not_reopen_second_wave(self):
        self.start(11)
        c = self.c
        self.extra()
        c.post(2, data=c.button(2, "котик"))
        self.assertIn("🐱", c.messages(1)[-1]["text"])
        c.post(12, "/start")
        c.post(2, "/delete")
        c.post(2, data=c.button(2, "удалить"))
        c.restart()
        self.assertFalse(c.bot.one("SELECT 1 FROM invitations WHERE reader=2"))
        self.assertIsNone(c.bot.one("SELECT extra_at FROM stories")[0])
        c.time += 301
        c.flush()
        self.assertNotIn("Тестовая история", str(c.messages(12)))

    def test_skip_allows_one_more_wave_with_the_same_deadline(self):
        self.start(2)
        c = self.c
        self.extra()
        end = datetime.fromtimestamp(c.time + 86400, timezone.utc)
        expected = f"{end:%d.%m.%Y %H:%M:%S} UTC"
        self.assertIn(expected, c.messages(2)[-1]["text"])
        c.post(2, data=c.button(2, "пропустить"))
        c.post(3, "/start")
        c.time += 300
        c.bot.tick()
        c.restart()
        c.time += 86040
        c.flush()
        self.assertIn(expected, c.messages(3)[-1]["text"])
        c.post(4, "/start")
        c.time += 1
        c.flush()
        self.assertEqual(c.bot.one("SELECT count(*) FROM invitations")[0], 2)
        self.assertNotIn("Тестовая история", str(c.messages(4)))

    def test_one_batch_when_timer_and_stop_compete(self):
        self.start(3)
        c = self.c
        c.opts.update(mode="batch", window=60)
        c.restart()
        with patch.object(c, "flush"):  # inspect persisted queue before touching transport
            for timer_first in (False, True):
                with self.subTest(timer_first=timer_first):
                    c.post(3, "/start")
                    c.bot.flush(c.api)
                    c.post(1, "/share")
                    c.post(1, "Один ответ")
                    c.bot.flush(c.api)
                    c.post(1, data=c.button(1, "отправить"))
                    c.bot.flush(c.api)
                    c.post(2, data=c.button(2, "котик"))
                    c.bot.flush(c.api)
                    c.events.clear()
                    c.time += 60
                    timer = Bot(c.path, now=lambda: c.time, **c.opts)
                    try:
                        stop = self.message(3, "/stop")
                        if timer_first:
                            timer.tick()
                            c.bot.handle(stop)
                        else:
                            c.bot.handle(stop)
                            timer.tick()
                        timer.tick()
                    finally:
                        timer.close()
                    c.restart()
                    c.bot.tick()
                    batches = list(c.bot.sql("SELECT body FROM outbox WHERE kind='batch'"))
                    self.assertEqual(len(batches), 1)
                    self.assertIn("🐱", json.loads(batches[0][0])["text"])
                    c.bot.flush(c.api)
                    c.bot.tick()
                    c.bot.flush(c.api)
                    self.assertEqual(len(c.messages(1)), 1)
                    self.assertEqual(c.messages(1)[0]["text"].count("🐱"), 1)

    def test_cancel_delete_preserves_activity_and_history(self):
        self.start(5)
        c = self.c
        for uid in range(1, 5):
            paused, button = uid in (3, 4), uid % 2 == 0
            with self.subTest(paused=paused, button=button):
                c.share(uid, "Моя история")
                if paused:
                    c.post(uid, "/stop")
                c.post(uid, "/delete")
                stale = c.button(uid, "удалить")
                if button:
                    c.post(uid, data=c.button(uid, "отмена"))
                else:
                    c.post(uid, "/cancel")
                c.restart()
                c.post(uid, data=stale)
                self.assertEqual(tuple(c.bot.one("SELECT active,stage FROM users WHERE uid=?", uid)),
                                 (not paused, ""))
                self.assertIsNotNone(c.bot.one("SELECT 1 FROM stories WHERE author=?", uid))
                c.post(uid, "/delete")
                c.post(uid, data=c.button(uid, "удалить"))
                self.assertIsNone(c.bot.one("SELECT 1 FROM users WHERE uid=?", uid))

    def test_invites_retried_with_absolute_time_and_never_sent_after_expiry(self):
        self.start(3)
        c = self.c
        end = datetime.fromtimestamp(c.time + 86400, timezone.utc)
        def unavailable(method, **params):
            if params.get("chat_id") in (2, 3):
                raise ApiError(503)
            return c.api(method, **params)
        real_flush = c.bot.flush
        with patch.object(c.bot, "flush", side_effect=lambda _: real_flush(unavailable)), \
                self.assertLogs(level="WARNING"):
            c.share(1, "После задержки")
        self.assertEqual(c.bot.one("SELECT count(*) FROM outbox WHERE attempts=1")[0], 2)
        c.time += 86340
        c.restart()
        c.bot.flush(c.api, limit=1)
        invited, pending = sorted((2, 3), key=lambda uid: not c.messages(uid))
        self.assertIn(f"{end:%d.%m.%Y %H:%M:%S} UTC", c.messages(invited)[-1]["text"])
        c.time += 60
        c.bot.flush(c.api)  # deadline passed between two sends, without tick()
        self.assertFalse(c.messages(pending))
        c.post(invited, data=c.button(invited, "котик"))
        self.assertIn("уже закрыта", c.messages(invited)[-1]["text"])
        self.assertNotIn("🐱", str(c.messages(1)))

    def test_order_is_per_chat_and_callback_has_priority(self):
        c = self.c
        with c.bot.db:
            c.bot.send(1, "first")
            c.bot.sql("UPDATE outbox SET due=due+20")
            c.bot.send(1, "second")
            c.bot.send(2, "unrelated")
            c.bot.queue(1, "answerCallbackQuery", {"callback_query_id": "ack"}, kind="callback")
        c.flush()
        self.assertEqual([m for m, _ in c.events], ["answerCallbackQuery", "sendMessage"])
        self.assertEqual(c.messages(2)[0]["text"], "unrelated")
        self.assertFalse(c.messages(1))
        c.time += 20
        c.flush()
        self.assertEqual([p["text"] for p in c.messages(1)], ["first", "second"])
