import io
import json
import socket
import unittest
from urllib.error import HTTPError

from bot import ApiError, units
from telegram_bot import Telegram, poll
from tests import test_roundtrip as rt


class Edges(unittest.TestCase):
    setUp = rt.RoundTrip.setUp
    start = rt.RoundTrip.start

    def test_no_readers_retry_old_button_cooldown_and_pause(self):
        self.start(1)
        c = self.c
        c.share(1, "Научился печь хлеб")
        self.assertIn("нет других", c.messages(1)[-1]["text"])
        old = c.button(1, "отправить")
        c.post(2, "/start")
        c.post(3, "/start")
        c.post(3, "/stop")
        c.post(1, data=old)
        c.post(1, data=old)
        c.post(1, "/share")
        self.assertIn("20 с", c.messages(1)[-1]["text"])
        self.assertEqual(sum("хлеб" in p["text"] for p in c.messages(2)), 1)
        self.assertFalse(any("хлеб" in p["text"] for p in c.messages(3)))
        c.post(2, "/stop")
        self.assertIn("Ответов пока нет", c.messages(1)[-1]["text"])

    def test_only_buttons_no_forged_text(self):
        self.start(2)
        c = self.c
        c.post(1, "/share")
        c.post(1, "Были на вершине")
        c.post(1, data=c.button(1, "только добрые"))
        self.assertNotIn("Написать", str(c.messages(2)[-1]))
        c.post(2, data=c.button(2, "котик").replace("cat:", "write:"))
        c.post(2, "Это не должно попасть в подборку")
        c.post(2, data=c.button(2, "ура"))
        self.assertIn("🙌", c.messages(1)[-1]["text"])
        self.assertNotIn("не должно", str(c.messages(1)))

    def test_two_authors_cannot_mix(self):
        self.start(3)
        c = self.c
        c.share(1, "Выпустил проект")
        c.share(2, "Пробежал марафон")
        c.post(3, data=c.button(3, "написать", "Выпустил"))
        c.post(3, data=c.button(3, "написать", "Пробежал"))
        c.post(3, "Отличный релиз")
        c.post(3, data=c.button(3, "написать", "Пробежал"))
        c.post(3, "Отличный забег")
        c.time += 60
        c.flush()
        self.assertIn("релиз", c.messages(1)[-1]["text"])
        self.assertNotIn("забег", str(c.messages(1)))
        self.assertIn("забег", c.messages(2)[-1]["text"])
        self.assertNotIn("релиз", str(c.messages(2)))

    def test_delivery_retry_after_restart(self):
        self.start(2)
        c = self.c
        c.share(1, "Сдал экзамен")
        real = c.api

        def flaky(method, **args):
            if args.get("chat_id") == 1:
                raise ApiError(429, 7)
            return real(method, **args)

        c.api = flaky
        with self.assertLogs(level="WARNING"):
            c.post(2, data=c.button(2, "котик"))
        c.api = real
        c.restart()
        c.time += 6
        c.flush()
        self.assertNotIn("🐱", str(c.messages(1)))
        c.time += 1
        c.flush()
        c.flush()
        self.assertEqual(sum("🐱" in p["text"] for p in c.messages(1)), 1)

    def test_blocked_reader_does_not_hold_up_batch(self):
        self.start(3)
        c = self.c
        real = c.api

        def blocked(method, **args):
            if args.get("chat_id") == 2:
                raise ApiError(403)
            return real(method, **args)

        c.api = blocked
        with self.assertLogs(level="WARNING"):
            c.share(1, "Справился")
        c.post(3, data=c.button(3, "котик"))
        self.assertIn("🐱", c.messages(1)[-1]["text"])
        self.assertEqual(c.bot.one("SELECT active FROM users WHERE uid=2")[0], 0)

    def test_complete_ten_responses_max_length(self):
        self.start(11)
        c = self.c
        c.share(1, "😺"*1000)
        for i in range(2, 12):
            c.post(i, data=c.button(i, "написать"))
            c.post(i, "🎉"*151)
            self.assertIn("Сократи", c.messages(i)[-1]["text"])
            c.post(i, "🎉"*150)
        batch = c.messages(1)[-1]["text"]
        self.assertEqual(batch.count("🎉"), 1500)
        self.assertLessEqual(units(batch), 4096)
        for method, packet in c.events:
            if method == "sendMessage":
                self.assertTrue(packet["protect_content"])
                self.assertLessEqual(units(packet["text"]), 4096)
                for row in packet.get("reply_markup", {}).get("inline_keyboard", []):
                    self.assertTrue(all(1 <= len(x["callback_data"].encode()) <= 64 for x in row))

    def test_private_only_reject_groups_bots_wrong_chat_and_no_consent(self):
        c = self.c
        for i, (uid, chat, kind, bot) in enumerate([(1,-2,"group",False),(2,2,"private",True),
                                                    (3,4,"private",False)], 1):
            c.bot.handle(dict(update_id=100+i, message={"from":{"id":uid, "is_bot":bot},
                         "chat":{"id":chat,"type":kind},"text":"/start"}))
        c.post(4, "/share")
        self.assertEqual(c.bot.one("SELECT count(*) FROM users")[0], 0)
        self.assertIn("/start", c.messages(4)[-1]["text"])
        self.assertFalse(c.messages(1))

    def test_cancel_and_delete(self):
        self.start(2)
        c = self.c
        c.post(1, "/share")
        c.post(1, "черновик")
        stale = c.button(1, "отправить")
        c.post(1, "/cancel")
        c.post(1, data=stale)
        self.assertFalse(c.messages(2))
        c.share(1, "Новый день")
        c.post(2, data=c.button(2, "котик"))
        c.post(2, "/delete")
        c.post(2, data=c.button(2, "удалить"))
        c.post(1, "/myfeedback")
        self.assertNotIn("🐱", c.messages(1)[-1]["text"])
        c.post(1, "/delete")
        c.post(1, data=c.button(1, "удалить"))
        for table in ("users", "stories", "invitations", "outbox"):
            self.assertEqual(c.bot.one("SELECT COUNT(*) FROM " + table)[0], 0)

    def test_skip_and_expiry_with_no_responses(self):
        self.start(3)
        c = self.c
        c.share(1, "Починил баг")
        c.post(2, data=c.button(2, "пропустить"))
        c.post(3, data=c.button(3, "написать"))
        c.time += 61
        c.restart()
        c.flush()
        c.post(3, "Опоздал")
        self.assertNotIn("Опоздал", str(c.messages(1)))
        self.assertIn("Ответов пока нет", c.messages(1)[-1]["text"])
        c.time += 31*86400
        c.flush()
        self.assertEqual(c.bot.one("SELECT COUNT(*) FROM stories")[0], 0)

    def test_admin_and_allowlist(self):
        c = self.c
        c.bot.admin = 1
        c.bot.allowed = {1, 2}
        self.start(3)
        c.post(1, "/stats")
        self.assertIn("Участников · 2", c.messages(1)[-1]["text"])
        c.post(2, "/stats")
        self.assertNotIn("Участников", c.messages(2)[-1]["text"])
        c.share(1, "Тест")
        self.assertFalse(c.messages(3))

    def test_api_round_trip_through_poll_and_callback(self):
        c = self.c
        updates, sent = [], []
        def message(uid, value, callback=False):
            msg = {"chat":{"id": uid, "type": "private"}, "from":{"id":uid},
                   "text":value,"message_id":len(updates)+1}
            payload = {"callback_query":{"message":msg, "from":msg["from"], "data":value,
                       "id":"query"+str(len(updates))}} if callback else {"message":msg}
            updates.append({"update_id":100 + len(updates), **payload})
        def fake(req, timeout):
            self.assertEqual(req.get_method(), "POST")
            params = json.loads(req.data)
            method = req.full_url.rsplit("/", 1)[1]
            sent.append((method,params))
            result = [u for u in updates if u["update_id"] >= params["offset"]] if method == "getUpdates" else True
            return io.BytesIO(json.dumps({"ok":True,"result":result}).encode())
        api = Telegram("1:test", opener=fake)
        message(1, "/start")
        message(2, "/start")
        message(1, "/share")
        message(1, "Первый запуск")
        offset = poll(c.bot, api, 0)
        self.assertEqual(offset, 104)
        message(1, sent[-1][1]["reply_markup"]["inline_keyboard"][0][0]["callback_data"], True)
        offset = poll(c.bot, api, offset)
        invite = next(p for method, p in sent if p.get("chat_id")==2 and "Первый запуск" in p["text"])
        message(2, invite["reply_markup"]["inline_keyboard"][0][1]["callback_data"], True)
        self.assertEqual(poll(c.bot, api, offset), 106)
        self.assertEqual(sent[-1][1]["chat_id"], 1)
        self.assertIn("🐱",sent[-1][1]["text"])
        self.assertEqual(sum(m=="answerCallbackQuery" for m,_ in sent),2)

    def test_http_error_parsing_and_redaction(self):
        def fake(req, timeout):
            raise HTTPError(req.full_url, 429, "slow down", {}, io.BytesIO(b'{"parameters":{"retry_after":15}}'))
        with self.assertRaises(ApiError) as error:
            Telegram("10:secret", fake)("sendMessage", chat_id=1, text="TEST")
        self.assertEqual(error.exception.retry_after, 15)
        self.assertNotIn("secret", str(error.exception))
        def offline(req, timeout):
            raise socket.timeout(req.full_url)
        with self.assertRaises(ApiError) as error:
            Telegram("10:secret", offline)("getUpdates")
        self.assertEqual(error.exception.code, 0)
        self.assertNotIn("secret", str(error.exception))
