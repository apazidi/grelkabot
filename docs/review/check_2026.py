"""Дополнительные проверки для apazidi/grelkabot, снимок 40b60b5.

Из корня проверяемой версии выполните python3 /путь/к/check_2026.py -v
Для замеров очереди и вебхука на Linux добавьте --bench вместо -v.

Python 3.10+, стандартная библиотека. Базы временные, Telegram имитируется.
Здесь зафиксировано желаемое поведение. На исходном коммите 5 тестов
выявляют расхождения. Пятый проверяет конкретный текст старого приглашения.
"""
import io
import json
import os
import statistics
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path.cwd()))
from bot import Bot
from simulation import Chat


def message(n, uid, text, **extra):
    return {"update_id": n, "message": {
        "message_id": n, "from": {"id": uid, "is_bot": False, "first_name": "User"},
        "chat": {"type": "private", "id": uid}, "text": text, **extra}}


class Review(unittest.TestCase):
    def start(self, n, **options):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        c = Chat(Path(root.name) / "local.db", **options)
        self.addCleanup(lambda: c.bot.close())
        for uid in range(1, n+1):
            c.post(uid, "/start")
        return c

    def test_1_conflicting_reply_must_not_go_to_first_author(self):
        """При конфликте допустимо запросить уточнение. Первому автору отправлять нельзя."""
        c = self.start(3)
        c.share(1, "Релиз")
        c.post(3, data=c.button(3, "написать", "Релиз"))
        c.share(2, "Марафон")
        # Chat.api присваивает message_id по позиции в журнале исходящих событий.
        mid, invitation = next((i, p) for i, (method, p) in enumerate(c.events, 1)
                               if method == "sendMessage" and p["chat_id"] == 3
                               and "Марафон" in p["text"])
        reply = {"message_id": mid, "chat": {"type": "private", "id": 3},
                 "from": {"id": 900, "is_bot": True, "first_name": "Grelka"},
                 "text": invitation["text"], "reply_markup": invitation["reply_markup"]}
        line = "Поздравляю с марафоном!"
        c.update_id = max(c.update_id, mid) + 1
        c.bot.handle(message(c.update_id, 3, line, reply_to_message=reply))
        c.flush()
        self.assertEqual([p["text"] for p in c.messages(1) if line in p["text"]], [])

    def test_2_deletion_does_not_reopen_distribution(self):
        """Доставленный ответ отменяет рассылку даже после удаления профиля читателя."""
        c = self.start(11)
        c.post(1, "/share")
        c.post(1, "Тестовая история")
        c.post(1, data=c.button(1, "ещё 10"))
        c.post(2, data=c.button(2, "котик"))
        self.assertIn("🐱", c.messages(1)[-1]["text"])
        c.post(12, "/start")
        c.post(2, "/delete")
        c.post(2, data=c.button(2, "удалить"))
        c.time += 301
        c.flush()
        self.assertEqual([p["text"] for p in c.messages(12) if "Тестовая история" in p["text"]], [])

    def test_3_timer_and_stop_should_queue_one_batch(self):
        """Два соединения SQLite. Вставляем обработку /stop между чтением и записью таймера."""
        c = self.start(3, mode="batch", window=60)
        c.share(1, "Проект")
        c.post(2, data=c.button(2, "котик"))
        c.time += 60
        timer = Bot(c.path, now=lambda: c.time, **c.opts)
        self.addCleanup(timer.close)
        real_sql = timer.sql
        paused = False

        def stop():
            nonlocal paused
            paused = True
            c.update_id += 1
            c.bot.handle(message(c.update_id, 3, "/stop"))

        def scheduled_sql(stmt, *args):
            # Перехват задаёт только порядок двух действий. Все запросы исполняет SQLite.
            if (stmt.startswith("UPDATE stories SET state='closed'") and
                    not paused and not timer.db.in_transaction):
                stop()
            return real_sql(stmt, *args)

        with patch.object(timer, "sql", side_effect=scheduled_sql):
            timer.tick()
        if not paused:
            stop()  # Если таймер уже владел транзакцией, обрабатываем команду после него.
        timer.flush(c.api)
        batches = [p["text"] for p in c.messages(1) if "🐱" in p["text"]]
        self.assertEqual(len(batches), 1, batches)

    def test_4_cancel_delete_while_paused(self):
        """Если бот принял /delete, пользователь может отменить его командой /cancel."""
        c = self.start(1)
        c.post(1, "/stop")
        c.post(1, "/delete")
        erase = c.button(1, "удалить")
        c.post(1, "/cancel")
        c.post(1, data=erase)
        self.assertIsNotNone(c.bot.one("SELECT 1 FROM users WHERE uid=1"),
                             "Старое подтверждение сработало вопреки /cancel")

    def test_5_delayed_invitation_must_not_promise_another_day(self):
        """В очереди прошло 23 ч 59 мин. До истечения срока осталась минута."""
        c = self.start(2)
        c.post(1, "/share")
        c.post(1, "Проверка задержки")
        with patch.object(c, "flush", return_value=None):
            c.post(1, data=c.button(1, "отправить"))
        c.time += 86400 - 60
        c.restart()
        c.flush()
        invite = c.messages(2)[-1]["text"]
        c.time += 61
        c.post(2, data=c.button(2, "котик"))
        self.assertFalse("На ответ есть 24 ч" in invite and
                         "уже закрыта" in c.messages(2)[-1]["text"], invite)


def bench_queue():
    print("SQLite :memory:, по одному сообщению на адресата, первые 10 отправок без сети.")
    for n in (100, 1000):
        for indexed in (False, True):
            times = []
            for _ in range(5):
                b = Bot(":memory:")
                try:
                    b.sql("DROP INDEX IF EXISTS queue_chat")
                    if indexed:
                        b.sql("CREATE INDEX queue_chat ON outbox(uid,id) WHERE kind<>'callback'")
                    with b.db:
                        for uid in range(1, n + 1):
                            b.send(uid, "Test")
                    start = time.perf_counter()
                    b.flush(lambda *a, **kw: True, limit=10)
                    times.append(1000 * (time.perf_counter() - start))
                    assert b.one("SELECT count(*) FROM outbox")[0] == n - 10
                    if n == 1000 and len(times) == 1:
                        statements = []
                        b.db.set_trace_callback(statements.append)
                        b.flush(lambda *a, **kw: True, limit=1)
                        b.db.set_trace_callback(None)
                        query = next(q for q in statements if "FROM outbox o" in q)
                        for row in b.sql("EXPLAIN QUERY PLAN " + query):
                            print(" ", row[3])
                finally:
                    b.close()
            print(f"n={n}, index={indexed}, медиана 5 прогонов {statistics.median(times):.2f} мс")


def bench_webhook():
    if os.name != "posix":
        print("Демо webhook рассчитано на Linux.")
        return
    import webhook
    with tempfile.TemporaryDirectory() as root:
        key = "A" * 40
        opts = {"WEBHOOK_SECRET": key, "BOT_TOKEN": "9999:local", "GRELKA_DATA_DIR": root,
                "DELIVERY_MODE": "instant", "ALLOWED_IDS": ""}
        c = Chat(Path(root)/"9999.sqlite3")
        try:
            for uid in range(1, 12):
                c.post(uid, "/start")
            c.post(1, "/share")
            c.post(1, "Проверка webhook")
            button = c.button(1, "отправить")
        finally:
            c.bot.close()
        update = {"update_id": 100, "callback_query": {
            "id": "100", "from": {"id": 1}, "data": button,
            "message": {"message_id": 77, "chat": {"id": 1, "type": "private"}}}}
        body = json.dumps(update).encode()
        env = {"wsgi.input": io.BytesIO(body), "CONTENT_LENGTH": str(len(body)),
               "REQUEST_METHOD": "POST", "HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN": key}
        calls = []
        def fake(method, **params):
            calls.append(method)
            time.sleep(.1)
            return {"message_id": len(calls)} if method == "sendMessage" else True
        def ack(status, headers):
            elapsed = time.perf_counter()-started
            print(f"Webhook {status}, вызовов API до HTTP-ответа {len(calls)}, "
                  f"задержка каждого 100 мс (имитация), всего {elapsed:.2f} с")
        with patch.dict(os.environ, opts, clear=True), patch.object(webhook, "Telegram", return_value=fake):
            started = time.perf_counter()
            webhook.application(env, ack)


if __name__ == "__main__":
    if sys.argv[1:] == ["--bench"]:
        bench_queue()
        bench_webhook()
    else:
        unittest.main()
