"""Optional single-host WSGI entry point for Linux + one cron invocation per minute."""
import argparse
from contextlib import contextmanager
import hmac
import json
import os
import re
import sqlite3
import time
from urllib.parse import urlsplit

from telegram_bot import ApiError, COMMANDS, Telegram, open_bot


def secret():
    value = os.getenv("WEBHOOK_SECRET", "")
    if not re.fullmatch("[A-Za-z0-9_-]{32,256}", value):
        raise ValueError("Задай WEBHOOK_SECRET длиной 32–256 символов.")
    return value


@contextmanager
def service(*, receiving=False):
    token = os.getenv("BOT_TOKEN", "").strip()
    api = Telegram(token)
    bot = open_bot(int(token.split(":")[0]), prune_queue=not receiving)
    try:
        yield bot, api
    finally:
        bot.close()


def drain(bot, api):
    # One sender per local database. Avoid a second send from concurrent cron/WSGI.
    import fcntl
    dbname = bot.one("PRAGMA database_list")[2]
    with open(dbname + ".sender.lock", "a", encoding="utf8") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        bot.tick()
        bot.flush(api)


def worker(bot, api, duration=60):
    """Short cron worker. Reacquire the sender lock per pass across minute boundaries."""
    end = time.monotonic() + duration
    while True:
        drain(bot, api)
        remaining = end - time.monotonic()
        if remaining <= 0:
            return
        time.sleep(min(0.5, remaining))
        if time.monotonic() >= end:
            return


def application(environ, start_response):
    def respond(status):
        start_response(status, [("Content-Type", "text/plain"), ("Content-Length", "0")])
        return [b""]

    if environ.get("REQUEST_METHOD") != "POST":
        return respond("405 Method Not Allowed")
    try:
        key = secret()
    except ValueError:
        return respond("503 Service Unavailable")
    given = environ.get("HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN", "")
    if not given.isascii() or not hmac.compare_digest(given, key):
        return respond("403 Forbidden")
    try:
        size = int(environ.get("CONTENT_LENGTH") or 0)
        if not 1 <= size <= 1024 * 1024:
            return respond("400 Bad Request")
        update = json.loads(environ["wsgi.input"].read(size))
        if not isinstance(update, dict) or type(update.get("update_id")) is not int:
            return respond("400 Bad Request")
    except (ValueError, TypeError, OSError):
        return respond("400 Bad Request")
    try:
        # The commit is the acknowledgement boundary. Only the cron worker calls Telegram.
        with service(receiving=True) as (bot, _):
            bot.handle(update)
    except (ValueError, ApiError, sqlite3.Error, OSError):
        return respond("503 Service Unavailable")
    return respond("200 OK")


def enable():
    key = secret()
    url = os.getenv("WEBHOOK_URL", "")
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.query or parsed.fragment:
        raise ValueError("WEBHOOK_URL должен быть HTTPS-адресом приложения без параметров.")
    with service() as (_, api):
        old = api("getWebhookInfo").get("url")
        if old and old != url:
            raise ValueError("У бота есть другой webhook. Он оставлен без изменений.")
        api("setMyCommands", commands=[dict(command=k, description=v) for k, v in COMMANDS])
        api("setWebhook", url=url, secret_token=key, max_connections=1,
            allowed_updates=["message", "callback_query"], drop_pending_updates=False)
        if api("getWebhookInfo").get("url") != url:
            raise ValueError("Telegram не подтвердил адрес.")
        print("Адрес webhook подтверждён. Проверь /start с тестового аккаунта.")


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("enable", "tick", "worker"))
    try:
        command = parser.parse_args().command
        if command == "enable":
            enable()
        else:
            with service() as pair:
                if command == "worker":
                    worker(*pair)
                else:
                    drain(*pair)
    except (ValueError, ApiError) as exc:
        raise SystemExit(str(exc))
