"""Black box Telegram updates against the same SQLite and outbox used by the worker."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from bot import Bot, ApiError
from pilot import DAY, Pilot
from simulation import Chat


class Trial(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.c = Chat(Path(tmp.name)/"trial.db", bot_class=Pilot, allowed=range(1, 8))
        self.addCleanup(lambda: self.c.bot.close())
        for uid in range(1, 8):
            self.c.post(uid, "/start")

    def click(self, uid, label):
        return self.c.post(uid, data=self.c.button(uid, label))

    def publish(self, uid=1, text="Первая смена"):
        self.c.post(uid, text)
        return self.click(uid, "Отправить")

    def wait(self, uid):
        self.click(uid, "поддержать")
        self.click(uid, "пришли одну")

    def test_direct_text_single_choice_and_two_people(self):
        c = self.c
        c.post(1, "Сдал проект")
        buttons = c.messages(1)[-1]["reply_markup"]["inline_keyboard"]
        self.assertEqual([b["text"] for row in buttons for b in row], ["Отправить", "Отмена"])
        self.assertEqual(len(c.messages(2)), 1)
        up = self.click(1, "отправить")
        c.restart()
        c.bot.handle(up)
        c.post(1, data="send:1")
        self.assertEqual(len(c.messages(2)), 1)
        c.post(1, "/myfeedback")
        self.assertIn("ищу", c.messages(1)[-1]["text"])
        self.click(2, "поддержать")
        self.assertIn("Сдал проект", c.messages(2)[-1]["text"])
        self.assertNotIn("user1", str(c.messages(2)))
        self.assertNotIn("написать", str(c.messages(2)).lower())
        c.post(3, data="p.sun:1")
        c.post(2, data="p.write:1")
        c.post(2, "Произвольное сообщение")
        self.assertNotIn("Произвольное", str(c.messages(1)))
        self.assertEqual(c.bot.one("SELECT count(*) FROM stories")[0], 1)
        up = self.click(2, "Радуюсь")
        c.restart()
        c.bot.handle(up)
        c.post(2, data="p.sun:1")
        self.assertEqual(sum("Радуюсь" in e["text"] for e in c.messages(1)[1:]), 1)
        self.assertNotIn("Я рядом", str(c.messages(1)))
        self.assertNotIn("user2", str(c.messages(1)))
        self.assertFalse(c.bot.one("SELECT 1 FROM users WHERE signature<>''"))
        self.assertEqual(tuple(c.bot.one("SELECT offers,first_invite,first_reply FROM reach")),
                         (1, c.time, c.time))
        c.post(1, "/myfeedback")
        self.assertIn("Радуюсь", c.messages(1)[-1]["text"])
        c.post(1, "Ещё одна")
        self.assertIn("в сутки", c.messages(1)[-1]["text"])

    def test_rewrite_cancel_stale_preview_and_expiry(self):
        c = self.c
        c.post(1, "Было")
        old = c.button(1, "отправить")
        c.post(1, "Стало")
        c.post(1, "/start")
        self.assertIn("Стало", c.messages(1)[-1]["text"])
        for action in (old, "p.safe:2", "p.extra:2", "p.cancel:1", "send:2", "cancel:2"):
            c.post(1, data=action)
        self.assertEqual(tuple(c.bot.one("SELECT state,body FROM stories")), ("draft", "Стало"))
        self.click(1, "Отмена")
        self.assertIsNone(c.bot.one("SELECT 1 FROM stories"))
        c.post(1, "Забытый черновик")
        c.time += DAY
        self.click(1, "Отправить")
        self.assertIsNone(c.bot.one("SELECT 1 FROM stories"))

    def test_reader_consent_is_optional_revocable_and_single_use(self):
        c = self.c
        for uid in range(1, 6):
            self.wait(uid)
        self.click(2, "не присылай")
        c.post(3, "/stop")
        c.post(3, "/start")
        c.restart()
        self.publish()
        self.assertEqual(c.bot.one("SELECT reader FROM invitations")[0], 4)
        self.click(4, "Поддержать")
        self.click(4, "пропустить")
        self.assertEqual([r[0] for r in c.bot.sql("SELECT reader FROM invitations ORDER BY reader")], [4, 5])
        self.click(5, "Обнимаю")
        self.publish(6, "Другая история")
        self.assertEqual(c.bot.one("SELECT reader FROM invitations WHERE sid=2")[0], 1)
        self.assertIsNone(c.bot.one("SELECT 1 FROM ready"))
        self.assertNotIn("Другая история", str(c.messages(4)))
        self.assertNotIn("Другая история", str(c.messages(5)))

    def test_expired_consent_and_unanswered_story(self):
        c = self.c
        self.wait(2)
        c.time += DAY
        self.publish()
        self.assertIsNone(c.bot.one("SELECT 1 FROM invitations"))
        c.time += DAY
        self.click(3, "поддержать")
        self.assertNotIn("Первая смена", str(c.messages(3)))
        c.post(1, "/myfeedback")
        self.assertIn("Ответов нет", c.messages(1)[-1]["text"])
        c.time += DAY + 601
        c.flush()
        self.assertIsNone(c.bot.one("SELECT 1 FROM reach"))
        self.assertIsNone(c.bot.one("SELECT 1 FROM stories"))

    def test_offer_limit_survives_erasure_and_restart(self):
        c = self.c
        for uid in range(2, 7):
            self.wait(uid)
        self.publish()
        c.time += 299
        c.flush()
        self.assertEqual(c.bot.one("SELECT offers FROM reach")[0], 1)
        c.time += 1
        c.flush()
        c.post(2, "/delete")
        self.click(2, "удалить")
        c.restart()
        c.time += 300
        c.flush()
        c.time += 300
        c.flush()
        self.assertEqual(c.bot.one("SELECT offers FROM reach")[0], 3)
        self.assertNotIn("Первая смена", str(c.messages(5)))
        self.click(4, "обнимаю")
        self.click(3, "рядом")
        self.assertNotIn("Я рядом", str(c.messages(1)))
        self.assertIn("Обнимаю", c.messages(1)[-1]["text"])

    def test_report_and_withdraw_are_scoped_and_cancel_retries(self):
        c = self.c
        self.publish()
        self.click(2, "Поддержать")
        for action in ("p.withdraw:1", "p.report:1"):
            c.post(3, data=action)
        self.assertEqual(c.bot.one("SELECT state FROM stories")[0], "open")
        c.time += 301
        with patch.object(c, "flush"):
            c.post(4, "/read")
            self.assertTrue(c.bot.one("SELECT 1 FROM outbox WHERE kind='invite'"))
            self.click(2, "пожаловаться")
        c.restart()
        c.flush()
        self.assertNotIn("Первая смена", str(c.messages(4)))
        self.assertEqual(c.bot.one("SELECT reported FROM reach")[0], c.time)
        self.click(2, "обнимаю")
        self.assertNotIn("Обнимаю", str(c.messages(1)))
        self.publish(3, "Вторая")
        self.click(3, "Больше не показывать")
        self.click(4, "Поддержать")
        self.assertNotIn("Вторая", str(c.messages(4)))
        self.assertIsNone(c.bot.one("SELECT 1 FROM stories WHERE state='open'"))

    def test_erase_cascades_before_delivery(self):
        c = self.c
        self.publish()
        c.post(2, "/read")
        c.post(1, "/delete")
        with patch.object(c, "flush"):
            self.click(2, "Радуюсь")
            self.click(1, "Удалить")
        c.restart()
        c.flush()
        self.assertNotIn("Радуюсь", str(c.messages(1)[1:]))
        for table in ("invitations", "stories", "reach", "outbox"):
            self.assertFalse(c.bot.one("SELECT 1 FROM " + table))
        self.assertFalse(c.bot.one("PRAGMA foreign_key_check"))

    def test_telegram_acceptance_not_enqueue_time(self):
        c = self.c
        self.publish()
        c.post(2, "/read")
        with patch.object(c, "flush"):
            self.click(2, "обнимаю")
        def limited(method, **args):
            if args.get("chat_id") == 1:
                raise ApiError(429, 10)
            return c.api(method, **args)
        with self.assertLogs(level="WARNING"):
            c.bot.flush(limited)
        c.restart()
        c.time += 9
        c.flush()
        self.assertIsNone(c.bot.one("SELECT first_reply FROM reach")[0])
        c.time += 1
        c.flush()
        self.assertEqual(c.bot.one("SELECT first_reply FROM reach")[0], c.time)

    def test_fail_closed_and_no_cross_profile_reuse(self):
        c = self.c
        c.post(8, "/start")
        self.assertFalse(c.bot.one("SELECT 1 FROM users WHERE uid=8"))
        with self.assertRaises(ValueError):
            Pilot(":memory:", allowed=[])
        with self.assertRaises(ValueError):
            Bot(c.path)
        other = c.path.parent/"classic.db"
        legacy = Chat(other)
        legacy.post(1, "/start")
        legacy.bot.close()
        with self.assertRaises(ValueError):
            Pilot(other, allowed=[1])

    def test_metrics_only_mature_stories_and_no_personal_data(self):
        from tools.pilot_status import snapshot
        c = self.c
        self.publish()
        c.post(2, "/read")
        self.click(2, "рядом")
        self.publish(3, "Вторая история")
        c.post(4, "/read")
        self.click(4, "пожаловаться")
        self.assertEqual(snapshot(c.path, c.time)["observed_15m"], 0)
        c.time += 901
        self.publish(5, "Свежая")
        status = snapshot(c.path, c.time)
        self.assertEqual(status, dict(published=3, accepted_by_telegram_for_reader=2,
                         accepted_by_telegram_for_author=1, reports=1, observed_15m=2,
                         replied_in_15m=1, pending=0, retries=0, oldest_overdue_seconds=0,
                         volunteers_waiting=0, profiles=7, drafts=0, authors=3, respondents=1))

    def test_restored_database_preserves_draft_opt_in_and_deduplication(self):
        import sqlite3
        from contextlib import closing
        c = self.c
        self.wait(2)
        up = c.post(1, "Ещё не отправлено")
        backup = c.path.parent/"restored.db"
        with closing(sqlite3.connect(backup)) as db:
            c.bot.db.backup(db)
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchall(), [("ok",)])
            self.assertFalse(db.execute("PRAGMA foreign_key_check").fetchall())
        c.path = backup
        c.restart()
        c.bot.handle(up)
        c.flush()
        self.click(1, "отправить")
        self.click(2, "рядом")
        self.assertEqual(sum("Я рядом" in e["text"] for e in c.messages(1)), 1)

    def test_contacts_links_and_forwards_rejected_before_storage(self):
        c = self.c
        for fields in [{"text":"Напиши @someone"}, {"text":"https://example.org"},
                       {"text":"Посмотри здесь", "entities":[{"type":"text_link"}]},
                       {"text":"Переслано", "forward_origin":{"type":"hidden_user"}}]:
            c.update_id += 1
            c.bot.handle({"update_id": c.update_id, "message": {"from":{"id":1},
                          "chat":{"id":1, "type":"private"}, **fields}})
        self.assertIsNone(c.bot.one("SELECT 1 FROM stories"))
        for item in c.bot.sql("SELECT body FROM outbox"):
            self.assertNotIn("@someone", item[0])
            self.assertNotIn("example.org", item[0])

    def test_start_share_and_return_without_commands(self):
        c = self.c
        welcome = c.messages(1)[0]
        self.assertIn("Радуюсь за тебя", welcome["text"])
        self.assertEqual([b["callback_data"] for row in welcome["reply_markup"]["inline_keyboard"]
                          for b in row], ["p.share", "p.read"])
        self.click(1, "поделиться")
        self.assertIn("собеседование", c.messages(1)[-1]["text"])
        self.click(1, "Назад")
        self.assertEqual(c.messages(1)[-1], welcome)
        self.click(1, "поделиться")
        self.publish()
        self.assertIn("Поддержать", str(c.messages(1)[-1]))
        self.assertNotIn("/myfeedback", c.messages(1)[-1]["text"])
        c.post(1, "/start")
        self.assertIn("ищу", c.messages(1)[-1]["text"])
        self.click(2, "поддержать")
        self.click(2, "радуюсь")
        self.assertIn("Поделиться", str(c.messages(2)[-1]))
        c.post(1, "/start")
        self.assertIn("Тебе ответили", c.messages(1)[-1]["text"])

    def test_empty_room_example_stays_private_even_after_a_real_story_arrives(self):
        c = self.c
        self.click(2, "поддержать")
        self.click(2, "на примере")
        self.assertIn("Пример", c.messages(2)[-1]["text"])
        demo = c.button(2, "Я рядом")
        self.assertNotIn("p.sun:", demo)
        self.assertIsNone(c.bot.one("SELECT 1 FROM ready"))
        self.assertIsNone(c.bot.one("SELECT 1 FROM stories"))
        self.publish()
        self.click(2, "поддержать")
        count = len(c.messages(1))
        c.post(2, data=demo)
        self.assertIn("Никому", c.messages(2)[-1]["text"])
        self.assertEqual(len(c.messages(1)), count)
        self.assertIsNone(c.bot.one("SELECT 1 FROM invitations WHERE state='answered'"))
        self.click(2, "Обнимаю")
        self.assertIn("Обнимаю", c.messages(1)[-1]["text"])
