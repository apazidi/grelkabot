"""Time-bounded Telegram polling for one private pilot. No web server integration."""
import fcntl
import json
import os
from pathlib import Path
import re
import sys
import time

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from telegram_bot import ApiError, Telegram, open_bot


import http.client as http
from urllib.parse import urlsplit


def record(method, state):
    try:
        file = ROOT / "health"
        lines = file.read_text().splitlines()[-79:] if file.exists() else []
        lines.append(f"{int(time.time())} {method} {state}")
        atomic("health", "\n".join(lines) + "\n")
    except OSError:
        pass


class Link(Telegram):
    conn = None

    def close(self):
        if self.conn:
            self.conn.close()
            self.conn = None

    def __call__(self, method, **params):
        step = "connect"
        try:
            if self.conn is None:
                self.conn = http.HTTPSConnection("api.telegram.org", timeout=3)
                try:
                    self.conn.connect()
                except (OSError, http.HTTPException):
                    self.close()
                    self.conn = http.HTTPSConnection("api.telegram.org", timeout=3)
                    self.conn.connect()
            step = "write"
            self.conn.sock.settimeout(5)
            self.conn.request("POST", urlsplit(self.url).path + method,
                              json.dumps(params).encode(), {"Content-Type":"application/json"})
            step = "read"
            self.conn.sock.settimeout(5 + params.get("timeout", 0))
            response = self.conn.getresponse()
            raw = response.read()
            if response.will_close:
                self.close()
            try:
                body = json.loads(raw)
            except ValueError:
                body = {}
            if response.status != 200 or not body.get("ok") or "result" not in body:
                code = int(body.get("error_code", response.status if response.status >= 400 else 0))
                record(method, "HTTP " + str(code))
                raise ApiError(code, int(body.get("parameters", {}).get("retry_after", 0)))
            result = body["result"]
            state = "OK"
            if method == "getUpdates" and result:
                dates = [item["message"]["date"] for item in result if "date" in item.get("message", {})]
                state += " updates=" + str(len(result))
                if dates:
                    state += " lag=" + str(max(0, int(time.time()) - min(dates)))
            record(method, state)
            return result
        except (OSError, ValueError, http.HTTPException) as e:
            self.close()
            record(method, step + " " + type(e).__name__)
            raise ApiError(0) from None


def atomic(name, value):
    tmp = ROOT / (name + ".part")
    with tmp.open("w", encoding="utf-8") as file:
        file.write(value)
    os.replace(tmp, ROOT / name)


def status(state):
    atomic("status", str(int(time.time())) + " " + state)


def config():
    cfg = ROOT / "config.json"
    if cfg.is_symlink() or cfg.stat().st_mode & 0o077:
        raise ValueError("permissions")
    data = json.loads(cfg.read_text(encoding="utf-8"))
    if not re.fullmatch(r"[1-9][0-9]{0,15}(,[1-9][0-9]{0,15})*", data["ids"]):
        raise ValueError("closed group required")
    return data


def loop(bot, api, duration=59):
    end = getattr(api, "deadline", None) or (time.monotonic() + duration)
    offset = 0  # Unconfirmed updates are deduplicated inside the SQLite transaction.
    while not (ROOT / "paused").exists():
        left = int(end - time.monotonic())
        if left <= 0:
            return
        bot.tick()
        bot.flush(api, limit=12)
        try:
            updates = api("getUpdates", offset=offset, timeout=min(8, left),
                          allowed_updates=["message", "callback_query"], limit=25)
        except ApiError as err:
            if err.code not in (0, 408, 429) and not 500 <= err.code < 600:
                raise
            status("Telegram " + str(err.code))
            delay = max(2, err.retry_after)
            if time.monotonic() + delay >= end:
                return
            time.sleep(delay)
            continue
        for update in updates:
            if (ROOT / "paused").exists():
                return
            bot.handle(update)
            offset = update["update_id"] + 1
        if updates:
            bot.flush(api, limit=20)
        status("OK")


def once():
    os.umask(0o077)
    if ROOT.stat().st_mode & 0o077 or (ROOT / "paused").exists():
        return
    with (ROOT / "worker.lock").open("a") as lock:
        deadline = time.monotonic() + 59
        while True:
            if time.monotonic() >= deadline or (ROOT / "paused").exists():
                return
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                time.sleep(0.2)
        try:
            data = config()
            token = data["token"]
            api = Link(token)
            api.deadline = deadline
            os.environ["ALLOWED_IDS"] = "" if (ROOT / "public").is_file() else data["ids"]
            os.environ["GRELKA_DATA_DIR"] = str(ROOT / "data")
            os.environ["ADMIN_ID"] = "0"
            os.environ["DELIVERY_MODE"] = "instant"
            bot = open_bot(int(token.split(":")[0]))
            try:
                loop(bot, api)
            finally:
                api.close()
                bot.close()
        except ApiError as err:
            if err.code in (401, 403, 404, 409):
                (ROOT / "paused").touch()
            status("Telegram " + str(err.code))
        except Exception as err:
            record("worker", type(err).__name__)
            status("ERROR")


if __name__ == "__main__":
    once()
