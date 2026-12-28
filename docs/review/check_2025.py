"""Офлайн-приёмка снимков apazidi/grelkabot за апрель 2025.

Используйте чистое окружение Python для каждого коммита.
Установите requirements.txt именно проверяемой версии.
Запуск из корня проверяемой версии: python /путь/check_2025.py
Или передайте каталог исходников единственным аргументом.
Для дополнительной проверки webhook от 23.04 установите Flask отдельно.
Сетевой обмен с Telegram заменён имитацией. Используются временные файлы.
Исходники не меняются. FAIL означает нарушение ожидаемого поведения.
Проверки с меткой «изоляция» обходят только названную предшествующую
поломку, чтобы отличать первичные дефекты от последствий.
"""
import asyncio
import importlib
import importlib.util
import json
import logging
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
from unittest.mock import patch

import dotenv
import sqlalchemy
import telegram
from telegram.ext import Application
from telegram.request import HTTPXRequest


ROOT = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
CURSOR = (ROOT / "models.py").is_file() and not (ROOT / "app.py").is_file()
LATE = (ROOT / "app.py").is_file()
TOKEN = "9:offline"
ME = dict(id=9, is_bot=True, first_name="Demo", username="demo_bot")
sent, errors, checks = [], [], []


def check(name, ok, detail):
    checks.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {name} — {detail}")


def incoming(n, uid, value):
    msg = {"message_id": n, "date": 1745000000, "chat": {"id": uid, "type": "private"},
           "from": {"id": uid, "is_bot": False, "first_name": f"User{uid}"},
           "text": value}
    if value.startswith("/"):
        msg["entities"] = [{"type": "bot_command", "offset": 0, "length": len(value)}]
    return {"update_id": n, "message": msg}


async def transport(self, url, method, request_data=None, **kwargs):
    op = url.split("/")[-1]
    params = request_data.parameters if request_data else {}
    if op == "getMe":
        result = ME
    elif op == "sendMessage":
        uid = int(params["chat_id"])
        sent.append((uid, params["text"]))
        result = {"message_id": 100 + len(sent), "date": 1745000001, "from": ME,
                  "chat": {"id": uid, "type": "private"}, "text": params["text"]}
    elif op == "answerCallbackQuery":
        result = True
    else:
        raise AssertionError(f"Неожиданный вызов API {op}")
    return 200, json.dumps({"ok": True, "result": result}).encode()


class Recorder(logging.Handler):
    def emit(self, record):
        if record.levelno >= logging.ERROR:
            detail = str(record.exc_info[1]) if record.exc_info else record.getMessage()
            errors.append(detail.rsplit(" caused error ", 1)[-1].splitlines()[0][:170])


def tables(filename):
    if not filename.exists():
        return []
    con = sqlite3.connect(filename)
    try:
        return sorted(t[0] for t in con.execute("SELECT name FROM sqlite_master WHERE type='table'"))
    finally:
        con.close()


def application_from(bot):
    built = []
    with patch.object(Application, "run_polling", lambda app, *a, **k: built.append(app)):
        bot.main()
    app, = built
    return app


async def inspect_cursor(bot, db):
    """Проверка копии 18 апреля с новой сессией приложения на той же SQLite."""
    from itertools import count
    db.engine.echo = False
    serial = count(1)
    author = 11
    story = "Сегодня я пробежал марафон"
    answer = "Поздравляю с финишем!"
    invitations = {}

    async def deliver(app, uid, text=None):
        n = next(serial)
        body = incoming(n, uid, text or story)
        if text is None:
            msg = body.pop("message")
            msg["from"] = ME
            body["callback_query"] = {
                "id": str(n), "from": {"id": uid, "first_name": f"User{uid}", "is_bot": False},
                "chat_instance": "test", "message": msg, "data": invitations[uid]}
        before = len(sent)
        await app.process_update(telegram.Update.de_json(body, app.bot))
        return sent[before:]

    async def collect(self, url, method, request_data=None, **kwargs):
        if url.endswith("/sendMessage"):
            params = request_data.parameters
            if story in params["text"] and "reply_markup" in params:
                keyboard = params["reply_markup"]
                if isinstance(keyboard, str):
                    keyboard = json.loads(keyboard)
                invitations[int(params["chat_id"])] = keyboard["inline_keyboard"][0][0]["callback_data"]
        return await transport(self, url, method, request_data, **kwargs)

    try:
        await db.init_db()
        with patch.object(HTTPXRequest, "do_request", collect):
            async with application_from(bot) as app:
                for uid in range(11, 23):
                    await deliver(app, uid, "/start")
                await deliver(app, author, "/share")
                rows = await deliver(app, author, story)
                targets = [uid for uid, text in rows if story in text]
                check("У 12 участников историю получили 10 разных читателей, автор исключён",
                      len(targets) == len(set(targets)) == 10 and author not in targets
                      and set(targets) == set(invitations), f"получателей {len(targets)}")
                if not invitations:
                    return
                reader = min(invitations)
                await deliver(app, reader)
                rows = await deliver(app, reader, answer)
                targets = [uid for uid, text in rows if answer in text and f"User{reader}" in text]
                check("Подписанный ответ вернулся только автору", targets == [author],
                      f"получателей {len(targets)}")
                rows = await deliver(app, author, "/myfeedback")
                check("Ответ доступен через /myfeedback", any(answer in t for _, t in rows),
                      f"сообщений {len(rows)}")
                rows = await deliver(app, reader)
                check("В том же процессе повторный ответ отклонён",
                      (reader, bot.FEEDBACK_ALREADY_GIVEN) in rows, f"сообщений {len(rows)}")
            # Состояние модуля при рестарте теряется, файл БД остаётся.
            bot.active_feedback_requests.clear()
            await db.engine.dispose()
            async with application_from(bot) as app:
                await deliver(app, reader)
                rows = await deliver(app, reader, "Вторая попытка")
                sid = int(invitations[reader].split("_")[1])
                total = len(await db.get_story_feedback(sid))
                delivered = any(uid == author and "Вторая попытка" in t for uid, t in rows)
                check("После перезапуска повторный ответ отклонён",
                      total == 1 and not delivered,
                      f"записей в БД {total}, второй ответ доставлен: {delivered}")
    finally:
        await db.engine.dispose()


async def inspect_bot(bot, db, path):
    # Запускаем именно main() из снимка. Останавливаем его только на границе сети.
    app = application_from(bot)
    database = db if LATE else bot.db
    engine = database.engine
    engine.echo = False
    try:
        async with app:
            async def post(n, uid, value):
                errors.clear()
                start = len(sent)
                event = telegram.Update.de_json(incoming(n, uid, value), app.bot)
                await app.process_update(event)
                return sent[start:], list(errors)

            async def press_feedback(sid):
                # Готовое приглашение моделируется независимо от поломки рассылки.
                msg = incoming(89, 22, "История")["message"]
                msg["from"] = ME
                body = {"update_id": 90, "callback_query": {
                    "id": "90", "from": {"id": 22, "first_name": "User22", "is_bot": False},
                    "chat_instance": "test", "message": msg, "data": f"feedback_{sid}"}}
                errors.clear()
                await app.process_update(telegram.Update.de_json(body, app.bot))
                field = "story_id" if LATE else "feedback_story_id"
                check("Изоляция. Нажатие кнопки открывает ввод отзыва",
                      app.user_data[22].get(field) == sid and not errors, str(errors))
                # Имитируем завершение предыдущего шага, чтобы проверить отправку.
                app.user_data[22][field] = sid

            rows, err = await post(1, 11, "/help")
            check("Диспетчер и /help", len(rows) == 1 and not err, f"сообщений {len(rows)}")
            if not LATE:
                check("Автосоздание таблиц при запуске", len(tables(path)) == 3, str(tables(path)))
            # Для раннего снимка это явный вызов пропущенной инициализации.
            await database.init_db()
            schema = tables(path)
            check("Явный init_db()", schema == ["feedback", "stories", "users"], str(schema))
            rows, err = await post(2, 11, "/start")
            check("/start регистрирует автора", bool(rows) and not err, str(err or rows)[:145])
            rows, err = await post(3, 11, "/share")
            check("/share запрашивает историю", bool(rows) and not err, str(rows)[:75])
            rows, err = await post(4, 11, "История про марафон")
            count = 0
            if "stories" in schema:
                with sqlite3.connect(path) as conn:
                    count = conn.execute("SELECT count(*) FROM stories WHERE story_text=?",
                                         ("История про марафон",)).fetchone()[0]
                conn.close()
            check("Текст после /share сохраняется", count == 1 and not err,
                  f"записей {count}, ответов бота {len(rows)}, ошибки {err}")
            rows, err = await post(5, 11, "/myfeedback")
            check("/myfeedback показывает историю или пустой список", bool(rows) and not err,
                  str(err or rows)[:145])

            if not LATE:
                rows, err = await post(6, 11, "/share")
                with sqlite3.connect(path) as conn:
                    bodies = conn.execute("SELECT story_text FROM stories").fetchall()
                conn.close()
                check("Команда не становится историей", ("/share",) not in bodies,
                      f"сохранено {bodies}, ошибки {err}")
                try:
                    await database.get_all_users()
                except Exception as exc:
                    check("Выборка читателей", False, repr(exc))
                else:
                    check("Выборка читателей", True, "запрос выполнен")
                # Для этой проверки регистрация и создание истории уже состоялись.
                async with database.async_session() as session:
                    for uid in (11, 22):
                        session.add(db.User(user_id=uid, first_name="User", chat_id=uid))
                    await session.commit()
                sid = await database.add_story(11, "Первая история")
                await press_feedback(sid)
                rows, err = await post(91, 22, "Удачи")
                with sqlite3.connect(path) as conn:
                    n = conn.execute("SELECT count(*) FROM feedback WHERE story_id=?", (sid,)).fetchone()[0]
                conn.close()
                check("Изоляция. Отзыв сохраняется и возвращается автору",
                      n == 1 and any(uid == 11 and "Удачи" in t for uid, t in rows),
                      f"записей в БД {n}, сообщений автору {sum(uid == 11 for uid, _ in rows)}, ошибки {err}")
                return

            # Независимая проверка интерфейса БД, который ожидают обработчики.
            names = ["create_or_update_user", "has_user_given_feedback", "get_user_stories_with_feedback"]
            missing = [name for name in names if not hasattr(db, name)]
            check("Функции, запрошенные bot.py, есть в database.py", not missing, str(missing))
            import models
            async with engine.begin() as conn:
                await conn.run_sync(models.Base.metadata.create_all)
            for uid in (11, 22, 33):
                await db.get_or_create_user(uid, f"User{uid}", f"u{uid}", uid)
            users = await db.get_random_users(11, 10)
            check("Изоляция. Выборка двух читателей без автора", {u.user_id for u in users} == {22, 33},
                  f"читателей {len(users)}")
            # Схему создали из models.Base. Временная подстановка даёт обработчику
            # настоящие db.async_session и db.create_story, но не добавляет рассылку.
            with patch.object(bot, "get_db", return_value=db):
                await post(7, 11, "/share")
                rows, err = await post(8, 11, "История для читателей")
            story, = await db.get_user_stories(11)
            destinations = [uid for uid, body in rows if "История для читателей" in body]
            check("Изоляция. Историю получают оба читателя", {22, 33}.issubset(destinations),
                  f"адресаты {destinations}, автор 11, ошибки {err}")

            await press_feedback(story.story_id)
            # Контроль нижнего участка. Обходим несогласованные get_db и кнопку.
            from telegram.ext import CallbackContext
            event = telegram.Update.de_json(incoming(91, 22, "Первый отзыв"), app.bot)
            ctx = CallbackContext.from_update(event, app)
            before = len(sent)
            with patch.object(bot, "get_db", return_value=db):
                await bot.receive_feedback(event, ctx)
            recipients = [u for u, t in sent[before:] if "Первый отзыв" in t]
            check("Изоляция. При известной истории и рабочем интерфейсе БД автор видит ответ",
                  recipients == [11], f"адресаты {recipients}")
            if len(await db.get_story_feedback(story.story_id)) != 1:
                print('SKIP  Не сохранён исходный отзыв для проверки дублей')
                return

            try:
                await db.create_feedback(story.story_id, 22, "Второй отзыв")
            except (ValueError, sqlalchemy.exc.IntegrityError):
                pass
            total = len(await db.get_story_feedback(story.story_id))
            check("Изоляция. Слой хранения исключает повторный отзыв", total == 1,
                  f"отзывов от одного читателя к одной истории {total}")

            # Другой читатель, первая попытка. Сбой строго при доставке автору.
            async def timeout_owner(self, url, method, request_data=None, **kwargs):
                if url.endswith("/sendMessage") and int(request_data.parameters["chat_id"]) == 11:
                    raise telegram.error.TimedOut("offline test")
                return await transport(self, url, method, request_data, **kwargs)

            event = telegram.Update.de_json(incoming(92, 33, "Хорошего дня"), app.bot)
            ctx = CallbackContext.from_update(event, app)
            ctx.user_data["story_id"] = story.story_id
            before = len(sent)
            with patch.object(bot, "get_db", return_value=db), \
                    patch.object(HTTPXRequest, "do_request", timeout_owner):
                await bot.receive_feedback(event, ctx)
            stored = [f for f in await db.get_story_feedback(story.story_id) if f.responder_id == 33]
            to_reader = [t for u, t in sent[before:] if u == 33]
            bad_ack = any("при сохранении" in t for t in to_reader)
            check("Изоляция. Тайм-аут доставки не называется ошибкой сохранения",
                  len(stored) == 1 and bool(to_reader) and not bad_ack,
                  f"записей от читателя 33: {len(stored)}, ответ читателю: {to_reader}")
    finally:
        await engine.dispose()


def inspect_webhook():
    has_flask = importlib.util.find_spec("flask") is not None
    manifest = (ROOT / "requirements.txt").read_text(encoding="utf8").lower()
    check("Flask объявлен для app.py", "flask" in manifest, f"Flask в среде: {has_flask}")
    if not has_flask:
        print("SKIP  HTTP-проверка требует отдельной установки Flask")
        return
    mod = importlib.import_module("app")
    client = mod.application.test_client()
    print("INFO  Ответ на GET / —", client.get("/").get_data(as_text=True))
    reply = client.post("/" + TOKEN, json=incoming(20, 11, "/help"))
    handlers = sum(map(len, mod.bot_application.handlers.values()))
    check("Локальный webhook обрабатывает /help", reply.status_code == 200 and handlers > 0,
          f"HTTP {reply.status_code}, обработчиков {handlers}, ответ {reply.get_json()}")


def run():
    if not (ROOT / "database.py").is_file() or not (ROOT / "bot.py").is_file():
        sys.exit("Передайте путь к проверяемому снимку за апрель 2025.")
    print("23 апреля" if LATE else "18 апреля" if CURSOR else "7 апреля", "| Python", sys.version.split()[0],
          "| python-telegram-bot", telegram.__version__, "| SQLAlchemy", sqlalchemy.__version__)
    home = Path.cwd()
    sys.path.insert(0, str(ROOT))
    sys.dont_write_bytecode = True
    with tempfile.TemporaryDirectory() as work:
        os.chdir(work)
        try:
            fake = {"BOT_TOKEN": TOKEN, "TELEGRAM_BOT_TOKEN": TOKEN, "TELEGRAM_TOKEN": TOKEN,
                    "DATABASE_URL": "sqlite+aiosqlite:///bot.db"}
            logging.basicConfig(handlers=[Recorder()], level=logging.ERROR, force=True)
            with patch.dict(os.environ, fake, clear=True), patch.object(dotenv, "load_dotenv", return_value=False), \
                    patch.object(HTTPXRequest, "do_request", transport):
                bot = importlib.import_module("bot")
                db = importlib.import_module("database")
                path = Path("bot.db" if LATE or CURSOR else "story_bot.db")
                asyncio.run(inspect_cursor(bot, db) if CURSOR else inspect_bot(bot, db, path))
                if LATE:
                    inspect_webhook()
        finally:
            os.chdir(home)
    print(f"PASS {sum(checks)}, FAIL {checks.count(False)}")
    return 0 if all(checks) else 1


if __name__ == "__main__":
    sys.exit(run())
