"""Time-bounded Telegram polling for a single bot. No web server integration."""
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
    if type(data.get("pilot", False)) is not bool and data["pilot"] != "open":
        raise ValueError("pilot must be boolean or open")
    return data


class StopPolling(Exception):
    """Stop between requests. The unsent item stays in the transactional outbox."""


def loop(bot, api, duration=59):
    end = getattr(api, "deadline", None) or (time.monotonic() + duration)

    def request(method, **params):
        if time.monotonic() >= end or (ROOT / "paused").exists():
            raise StopPolling
        try:
            return api(method, **params)
        except ApiError as err:
            if err.code == 429:
                # Also applies to callbacks. The next cron invocation must respect retry_after.
                with bot.db:
                    bot.sql("INSERT OR REPLACE INTO meta VALUES('retry_after',?)",
                            bot.now() + max(2, err.retry_after) + 1)
                status("Telegram 429")
            raise

    try:
        poll_until(bot, request, end)
    except StopPolling:
        return


def poll_until(bot, api, end):
    offset = 0  # Unconfirmed updates are deduplicated inside the SQLite transaction.
    while not (ROOT / "paused").exists():
        left = int(end - time.monotonic())
        if left <= 0:
            return
        retry = bot.one("SELECT val FROM meta WHERE name='retry_after'")
        if retry and retry[0] > bot.now():
            delay = retry[0] - bot.now()
            if delay >= left:
                return
            time.sleep(max(0, delay))
            continue
        bot.tick()
        bot.flush(api, limit=12)
        if bot.one("SELECT 1 FROM meta WHERE name='retry_after' AND val>?", bot.now()):
            continue
        # Do not long-poll for eight seconds while there are sendable messages.
        due = bot.one("""SELECT min(due) FROM outbox o WHERE kind='callback' OR NOT EXISTS
                      (SELECT 1 FROM outbox p WHERE p.uid=o.uid AND p.kind<>'callback' AND p.id<o.id)""")[0]
        timeout = min(8, max(0, int(end - time.monotonic())))
        if due is not None:
            timeout = min(timeout, max(0, due - bot.now()))
        try:
            updates = api("getUpdates", offset=offset, timeout=timeout,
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
            if bot.one("SELECT 1 FROM meta WHERE name='retry_after' AND val>?", bot.now()):
                continue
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
            public = (ROOT / "public").is_file()
            pilot = data.get("pilot", False)
            if pilot is True and public:
                raise ValueError("pilot requires closed access")
            os.environ["ALLOWED_IDS"] = "" if public else data["ids"]
            os.environ["GRELKA_DATA_DIR"] = str(ROOT / "data")
            os.environ["ADMIN_ID"] = "0"
            os.environ["DELIVERY_MODE"] = "instant"
            bot = open_bot(int(token.split(":")[0]), pilot=pilot)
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


def set_profile(api):
    """Explicit one-off setup. Never write Telegram profile settings from cron."""
    from pilot import ABOUT, DESCRIPTION, COMMANDS
    commands = [dict(command=cmd, description=desc) for cmd, desc in COMMANDS]
    for lang in ("", "ru"):
        for key, value, field in (("Description", DESCRIPTION, "description"),
                                  ("ShortDescription", ABOUT, "short_description"),
                                  ("Commands", commands, "commands")):
            api("setMy" + key, language_code=lang, **{field: value})
            state = api("getMy" + key, language_code=lang)
            actual = state if key == "Commands" else state[field]
            if actual != value:
                raise ValueError(f"Проверь поле {key} в Telegram.")


def profile():
    os.umask(0o077)
    data = config()
    if not data.get("pilot") or ROOT.stat().st_mode & 0o077:
        raise ValueError("Нужна приватная установка пилота.")
    api = Link(data["token"])
    try:
        set_profile(api)
    finally:
        api.close()


if __name__ == "__main__":
    if len(sys.argv) == 1:
        once()
    elif sys.argv[1:] == ["profile"]:
        profile()
        print("Карточка и команды пилота проверены.")
    else:
        sys.exit("worker.py [profile]")
