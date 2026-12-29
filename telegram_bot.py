"""Telegram long polling. No SDK, no third-party packages, no token in argv or logs."""
import getpass
import http.client
import json
import logging
import os
from pathlib import Path
import re
import sys
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from bot import ApiError, Bot

COMMANDS = [
    ("start", "Участвовать в обмене историями"), ("share", "Поделиться историей"),
    ("myfeedback", "Мои истории и ответы"), ("cancel", "Отменить ввод"),
    ("help", "Как всё устроено"), ("stop", "Приостановить получение историй"),
    ("delete", "Удалить свои данные")
]


class Telegram:
    def __init__(self, token, opener=urlopen):
        if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", token):
            raise ValueError("Проверь формат токена BotFather.")
        self.url = "https://api.telegram.org/bot" + token + "/"
        self.opener = opener

    def __call__(self, method, **params):
        req = Request(self.url + method, data=json.dumps(params).encode("utf-8"),
                      headers={"Content-Type": "application/json"}, method="POST")
        try:
            with self.opener(req, timeout=params.get("timeout", 0)+15) as response:
                result = json.load(response)
        except HTTPError as exc:
            with exc:
                try:
                    error = json.load(exc)
                    retry = int(error.get("parameters", {}).get("retry_after", 0))
                except (ValueError, OSError, AttributeError, TypeError, http.client.HTTPException):
                    retry = 0
            raise ApiError(exc.code, retry) from None
        except (ValueError, OSError, http.client.HTTPException):
            raise ApiError(0) from None
        if not result.get("ok"):
            raise ApiError(result.get("error_code", 0), result.get("parameters", {}).get("retry_after", 0))
        return result["result"]


def poll(bot, api, offset):
    bot.tick()
    bot.flush(api)
    updates = api("getUpdates", offset=offset, timeout=4, allowed_updates=["message", "callback_query"])
    for update in updates:
        bot.handle(update)
        offset = update["update_id"] + 1
    bot.tick()
    bot.flush(api)
    return offset


def run(bot, api):
    offset, delay = 0, 1
    while True:
        try:
            offset = poll(bot, api, offset)
            delay = 1
        except ApiError as exc:
            if exc.code in (401, 403, 404, 409):
                raise
            wait = max(exc.retry_after, delay)
            logging.warning("Связь с Telegram прервалась (%d). Повтор через %d с.", exc.code, wait)
            time.sleep(wait)
            delay = min(delay*2, 60)


def number(name, default, minimum, maximum):
    raw = os.getenv(name, str(default))
    if not raw.isdecimal() or not minimum <= int(raw) <= maximum:
        raise ValueError(f"{name} должно быть целым числом от {minimum} до {maximum}.")
    return int(raw)


def open_bot(bot_id, *, prune_queue=True, pilot=False):
    allowed = [x.strip() for x in os.getenv("ALLOWED_IDS", "").split(",") if x.strip()]
    if not all(x.isdecimal() and int(x) > 0 for x in allowed):
        raise ValueError("ALLOWED_IDS — числовые ID участников через запятую.")
    options = dict(mode=os.getenv("DELIVERY_MODE", "instant"), allowed=list(map(int, allowed)),
                   admin=number("ADMIN_ID", 0, 0, 2**53),
                   cooldown=number("COOLDOWN_SECONDS", 300, 0, 86400),
                   window=number("WINDOW_SECONDS", 86400, 1, 604800),
                   retention_days=number("RETENTION_DAYS", 30, 1, 365))
    root = Path(os.getenv("GRELKA_DATA_DIR", Path(__file__).resolve().parent / "data")).expanduser()
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if pilot:
        from pilot import Pilot
        bot = Pilot(root / f"{bot_id}.pilot.sqlite3", allowed=options["allowed"],
                    open_access=pilot == "open" and not allowed)
    else:
        bot = Bot(root / f"{bot_id}.sqlite3", **options)
    try:
        if allowed:
            with bot.db:
                for uid, in bot.sql("SELECT uid FROM users WHERE active=1").fetchall():
                    if uid not in bot.allowed:
                        bot.pause(uid)
                if prune_queue:
                    for uid, in bot.sql("SELECT DISTINCT uid FROM outbox").fetchall():
                        if uid not in bot.allowed:
                            bot.sql("DELETE FROM outbox WHERE uid=? AND kind NOT IN ('callback','denied')", uid)
        return bot
    except Exception:
        bot.close()
        raise


def main():
    os.umask(0o077)
    token = os.getenv("BOT_TOKEN", "").strip() or getpass.getpass("Токен тестового бота (ввод скрыт): ").strip()
    api = Telegram(token)
    me = api("getMe")
    if api("getWebhookInfo").get("url"):
        raise ValueError("У этого бота подключён webhook. Он оставлен без изменений. Используй отдельного бота.")
    bot = open_bot(me['id'])
    try:
        api("setMyCommands", commands=[dict(command=k, description=v) for k, v in COMMANDS])
        print(f"Бот запущен — https://t.me/{me['username']}    Остановка — Ctrl+C", flush=True)
        print("Доступ по списку." if bot.allowed else "Доступ открыт всем, кто запустит бота.", flush=True)
        run(bot, api)
    finally:
        bot.close()


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        print("\nОстановлено.")
    except ValueError as exc:
        sys.exit(str(exc))
    except ApiError as exc:
        sys.exit({401: "Telegram не принял токен.", 409: "Конфликт. Проверь, не работает ли уже другой экземпляр.",
                  404: "Проверь токен и адрес Telegram."}.get(exc.code,
                  f"Не удалось запустить бота. Проверь соединение с Telegram. Код {exc.code}."))
