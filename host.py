"""Private configuration for Linux hosting. Run from ~/grelka/app, outside the web root."""
import argparse
import getpass
import json
import os
from pathlib import Path
import re
import secrets
import stat
import sys
from urllib.parse import urlsplit

import webhook

ROOT = Path.home() / "grelka" / "private"


def configure():
    if not sys.stdin.isatty():
        raise ValueError("Запусти init в интерактивном терминале.")
    ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    check_permissions(ROOT)
    filename = ROOT / "config.json"
    if filename.exists():
        raise ValueError("Файл уже есть. Существующая конфигурация сохранена.")
    url = input("HTTPS-адрес с путём /telegram: ").strip()
    parts = urlsplit(url)
    if (parts.scheme != "https" or not parts.hostname or parts.username is not None
            or parts.query or parts.fragment or parts.path != "/telegram"):
        raise ValueError("Нужен HTTPS-адрес с путём /telegram.")
    ids = input("Telegram ID участников закрытого теста через запятую (минимум один): ").replace(" ","")
    if not re.fullmatch(r"[1-9][0-9]{0,15}(,[1-9][0-9]{0,15})*", ids):
        raise ValueError("Проверь список ID.")
    token = getpass.getpass("Токен тестового бота (ввод скрыт): ").strip()
    webhook.Telegram(token)
    webhook_secret = secrets.token_urlsafe(32)
    data = {"WEBHOOK_URL":url, "BOT_TOKEN":token, "WEBHOOK_SECRET":webhook_secret,
            "ALLOWED_IDS":ids}
    with os.fdopen(os.open(filename, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as out:
        json.dump(data, out)
    print("Конфигурация создана. Webhook ещё не подключён.")


def check_permissions(path):
    info = path.lstat()
    if info.st_uid != os.getuid() or stat.S_ISLNK(info.st_mode) or info.st_mode & 0o077:
        raise ValueError("Проверь владельца и приватные права на конфигурацию.")


def load():
    check_permissions(ROOT)
    filename = ROOT / "config.json"
    check_permissions(filename)
    data = json.loads(filename.read_text(encoding="utf8"))
    for name in ("BOT_TOKEN","WEBHOOK_SECRET","WEBHOOK_URL","ALLOWED_IDS"):
        if not isinstance(data.get(name),str) or not data[name].strip():
            raise ValueError("Нет обязательной настройки.")
    for name in ("BOT_TOKEN","WEBHOOK_SECRET","WEBHOOK_URL","ALLOWED_IDS",
                 "COOLDOWN_SECONDS","WINDOW_SECONDS","RETENTION_DAYS","DELIVERY_MODE","ADMIN_ID"):
        if name in data:
            os.environ[name] = str(data[name])
    os.environ["GRELKA_DATA_DIR"] = str(ROOT / "data")
    webhook.secret()


def application(environ, start_response):
    if environ.get("PATH_INFO") != "/telegram":
        start_response("404 Not Found", [("Content-Length","0")])
        return [b""]
    try:
        load()
    except (ValueError, OSError, TypeError):
        start_response("503 Service Unavailable", [("Content-Length","0")])
        return [b""]
    return webhook.application(environ, start_response)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["init", "check", "enable", "tick", "worker"])
    choice = parser.parse_args().command
    if choice == "init":
        return configure()
    load()
    if choice == "enable":
        return webhook.enable()
    with webhook.service() as (bot, api):
        if choice == "worker":
            webhook.worker(bot, api)
        elif choice == "tick":
            webhook.drain(bot, api)
        else:
            me = api("getMe")
            info = api("getWebhookInfo")
            print("Аккаунт — @" + me["username"])
            print("Webhook —", "не подключён" if not info.get("url") else
                  "наш адрес" if info["url"] == os.environ["WEBHOOK_URL"] else "другой адрес")
            print("Ожидают обработки —", info.get("pending_update_count", 0))
            print("Участников в списке —", len(bot.allowed))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, TypeError, webhook.ApiError) as exc:
        raise SystemExit(f"Настройка не завершена ({type(exc).__name__}). Проверь конфигурацию и доступ к Telegram.")
