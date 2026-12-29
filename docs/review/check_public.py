"""Дополнительная приёмка apazidi/grelkabot, PR #11, 523a6d8. Python 3.10+, Linux/macOS.

Из каталога проверяемой версии:
  python3 /путь/docs/review/check_public.py
Чтобы проверить и обновление настоящей базы старой версии, передайте второй каталог:
  python3 /путь/docs/review/check_public.py /путь/к/версии-PR /путь/к/main-d08445f

Только локальная SQLite, синтетические сообщения и подменённый транспорт.
Проверки выражают предложенные критерии приёмки. Код 1 означает расхождение.
Для таймера тестируется явно выбранная политика: дать людям пять минут хотя
бы с первой успешной отправки. В исходной версии таймер считался с публикации.
"""
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


def old_data(path):
    """Создать реальные данные через интерфейс прежней версии в отдельном процессе."""
    sys.path.insert(0, str(Path.cwd()))
    from simulation import Chat
    chat = Chat(path)
    try:
        for uid in (1, 2, 3):
            chat.post(uid, "/start")
        chat.post(1, "/share")
        chat.post(1, "История до обновления")
        chat.post(1, data=chat.button(1, "ещё 10"))
        chat.post(2, data=chat.button(2, "котик"))
        assert "🐱" in chat.messages(1)[-1]["text"]
        chat.post(4, "/start")
        chat.post(2, "/delete")
        chat.post(2, data=chat.button(2, "удалить"))
        assert not chat.bot.one("SELECT 1 FROM users WHERE uid=2")
        assert not chat.bot.one("SELECT 1 FROM invitations WHERE state='answered'")
        assert chat.bot.one("SELECT state FROM stories")[0] == "open"
    finally:
        chat.bot.close()


if __name__ == "__main__" and sys.argv[1:2] == ["--seed"]:
    old_data(Path(sys.argv[2]))
    sys.exit(0)


class TestDelivery(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.key = "T" * 40
        self.seq = 0
        self.clock = 1800000000
        self.sent = []

        # Both the receiver and sender must use the same clock across a second boundary.
        original_open = webhook.open_bot

        def open_at_clock(*args, **kwargs):
            bot = original_open(*args, **kwargs)
            bot.now = lambda: self.clock
            return bot

        def local_api(method, **data):
            if method == "sendMessage":
                self.sent.append(data)
                return {"message_id": len(self.sent)}
            if method != "answerCallbackQuery":
                raise AssertionError(method)
            return True

        opts = {"BOT_TOKEN": "7:offline", "WEBHOOK_SECRET": self.key,
                "GRELKA_DATA_DIR": tmp.name, "DELIVERY_MODE": "instant"}
        for ctx in (patch.dict(os.environ, opts, clear=True),
                    patch.object(webhook, "open_bot", open_at_clock),
                    patch.object(webhook, "Telegram", return_value=local_api)):
            ctx.start()
            self.addCleanup(ctx.stop)

    def deliver(self):
        with webhook.service() as (bot, api):
            webhook.drain(bot, api)

    def post(self, uid, text=None, *, button=None, pump=True):
        self.seq += 1
        sender = {"id": uid, "first_name": f"Name{uid}", "username": f"user{uid}"}
        msg = {"message_id": self.seq, "chat": {"type": "private", "id": uid}}
        if button:
            event = {"callback_query": {"id": str(self.seq), "from": sender,
                                       "message": msg, "data": button}}
        else:
            event = {"message": dict(msg, text=text, **{"from": sender})}
        body = json.dumps(dict(event, update_id=self.seq)).encode()
        req = {"REQUEST_METHOD": "POST", "CONTENT_LENGTH": str(len(body)),
               "wsgi.input": io.BytesIO(body),
               "HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN": self.key}
        status = []
        webhook.application(req, lambda code, headers: status.append(code))
        self.assertEqual(status, ["200 OK"])
        if pump:
            self.deliver()

    def button(self, uid, label, contains=""):
        for msg in reversed(self.sent):
            if msg["chat_id"] == uid and contains in msg["text"]:
                for row in msg.get("reply_markup", {}).get("inline_keyboard", []):
                    for item in row:
                        if label.lower() in item["text"].lower():
                            return item["callback_data"]
        self.fail(f"Нет кнопки {label} у {uid}")

    def recipients(self, text):
        return [m["chat_id"] for m in self.sent if text in m["text"]]

    def register(self, count):
        for uid in range(1, count + 1):
            self.post(uid, "/start")

    def share(self, uid, text):
        self.post(uid, "/share")
        self.post(uid, text)
        self.post(uid, button=self.button(uid, "отправить", text))

    def start_reply(self):
        self.register(3)
        self.share(1, "Релиз")
        self.share(2, "Марафон")
        self.post(3, button=self.button(3, "написать", "Релиз"))

    def assert_not_forwarded(self, text):
        with webhook.service(receiving=True) as (bot, _):
            saved = list(map(tuple, bot.sql(
                "SELECT sid,reader FROM invitations WHERE feedback=?", text)))
        public = [(m["chat_id"], m["text"]) for m in self.sent
                  if m["chat_id"] != 3 and text in m["text"]]
        self.assertEqual((saved, public), ([], []),
                         f"Сохранённые ответы {saved}, отправка другим участникам {public}")

    def test_regular_reply(self):
        self.start_reply()
        self.post(3, "Удачного релиза!")
        self.assertEqual(self.recipients("Удачного релиза!"), [1])

    def test_share_while_reply_is_open(self):
        self.start_reply()
        line = "Моя анонимная история"
        # Два валидных входящих события до следующего прохода отправителя.
        mark = len(self.sent)
        self.post(3, "/share", pump=False)
        self.post(3, line, pump=False)
        self.assertEqual(len(self.sent), mark)
        self.deliver()
        self.assert_not_forwarded(line)

    def test_change_of_addressee(self):
        self.start_reply()
        line = "Поздравляю с марафоном!"
        mark = len(self.sent)
        self.post(3, button=self.button(3, "написать", "Марафон"), pump=False)
        self.post(3, line, pump=False)
        self.assertEqual(len(self.sent), mark)
        self.deliver()
        self.assert_not_forwarded(line)

    def test_policy_give_readers_five_minutes(self):
        self.register(21)
        story = "Успел добежать"
        self.post(1, "/share")
        self.post(1, story)
        self.sent_before = len(self.sent)
        self.sent_before_story = len(self.recipients(story))
        self.post(1, button=self.button(1, "ещё 10"), pump=False)
        self.assertEqual(len(self.sent), self.sent_before)
        with webhook.service(receiving=True) as (bot, _):
            self.assertEqual(bot.one("SELECT COUNT(*) FROM invitations")[0], 10)
            self.clock = bot.one("SELECT created FROM stories")[0] + 301
        self.deliver()
        readers = {m["chat_id"] for m in self.sent[self.sent_before:]
                   if m["chat_id"] != 1 and story in m["text"]}
        self.assertEqual(len(readers), 10, f"При первом запуске рассылки получателей {len(readers)}")

        self.clock += 299
        self.deliver()
        self.assertEqual(len(self.recipients(story)), self.sent_before_story + 10)
        self.clock += 1
        self.deliver()
        self.deliver()
        invitations = [m["chat_id"] for m in self.sent[self.sent_before:]
                       if m["chat_id"] != 1 and story in m["text"]]
        self.assertEqual(len(invitations), 20)
        self.assertEqual(len(set(invitations)), 20)

    def check_old_database(self, root):
        dbfile = self.folder / "upgrade.sqlite3"
        subprocess.run([sys.executable, "-B", str(Path(__file__).resolve()),
                        "--seed", str(dbfile)], cwd=root, check=True)
        chat = Chat(dbfile)
        self.addCleanup(chat.bot.close)
        self.assertGreaterEqual(chat.bot.one("PRAGMA user_version")[0], 1)
        chat.time += 301
        chat.flush()
        self.assertFalse(any("История до обновления" in m["text"] for m in chat.messages(4)),
                         "После обновления приглашён новый читатель, хотя автора уже поддержали")

    def test_erasure_on_new_version(self):
        self.check_old_database(PR)

    def test_erasure_before_migration(self):
        if not OLD:
            self.skipTest("Передайте вторым аргументом каталог main на d08445f")
        self.check_old_database(OLD)


if __name__ == "__main__":
    PR = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
    OLD = Path(sys.argv[2]).resolve() if len(sys.argv) > 2 else None
    sys.path.insert(0, str(PR))
    sys.dont_write_bytecode = True
    from simulation import Chat
    import webhook
    unittest.main(argv=[sys.argv[0]], verbosity=2)
