"""One SQLite transaction per update. The same handler runs in tests and Telegram."""
import json
import logging
import re
import sqlite3
import time


class ApiError(Exception):
    """Safe to log. No token, URL, story or feedback text."""

    def __init__(self, code, retry_after=0):
        self.code = code
        self.retry_after = retry_after
        super().__init__(f"Telegram API ({code})")


def button(text, action):
    return {"text": text, "callback_data": action}


MENU = [[button("✍️ Поделиться", "share"), button("💌 Мои отзывы", "mine")]]
QUICK = {"sun": "☀️ Лови лучик добра!", "cat": "🐱 Котик тобой гордится!",
         "yay": "🙌 Радуюсь вместе с тобой!"}
HELP = ("🦝 Грелка · ботик-енотик\n\n"
        "Можно похвастаться, пожаловаться или попросить поддержки. До 10 случайных "
        "участников увидят текст без твоего имени. Дополнительная рассылка возможна только по твоему выбору. "
        "Люди сами решают, отвечать ли.\n\n"
        "/share — поделиться историей\n/myfeedback — мои истории и ответы\n"
        "/cancel — отменить ввод\n/stop — приостановить получение историй\n"
        "/start — участвовать снова\n/delete — удалить данные\n\n"
        "Пропуск не виден автору. Не указывай контакты или чужие личные данные. "
        "Личные детали могут тебя выдать. Автоматической модерации нет.")


def signature_of(source):
    name = source.get("username", "")
    if re.fullmatch(r"[A-Za-z0-9_]{1,32}", name):
        return "@" + name
    first = " ".join(source.get("first_name", "").split()) or "Участник"
    return first[:32].replace("@", "＠")


def units(s):
    return len(s.encode('utf-16-le')) // 2


def brief(text, n=100):
    text = " ".join(text.split())
    return text if len(text) <= n else text[:n].rstrip() + "…"


def interval(seconds):
    if seconds % 3600 == 0:
        return f"{seconds // 3600} ч"
    if seconds % 60 == 0:
        return f"{seconds // 60} мин"
    return f"{seconds} с"


SCHEMA = """
PRAGMA foreign_keys=ON;
PRAGMA journal_mode=WAL;
PRAGMA secure_delete=ON;
CREATE TABLE IF NOT EXISTS users (
    uid INTEGER PRIMARY KEY, active INTEGER NOT NULL DEFAULT 1,
    stage TEXT NOT NULL DEFAULT '', signature TEXT NOT NULL, last_share INTEGER, last_active INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS stories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    author INTEGER NOT NULL REFERENCES users ON DELETE CASCADE, body TEXT NOT NULL,
    created INTEGER NOT NULL, deadline INTEGER,
    state TEXT NOT NULL CHECK(state IN ('draft','open','closed')),
    quick_only INTEGER NOT NULL DEFAULT 0, mode TEXT NOT NULL, extra_at INTEGER);
CREATE UNIQUE INDEX IF NOT EXISTS single_draft ON stories(author) WHERE state='draft';
CREATE INDEX IF NOT EXISTS due ON stories(state,deadline);
CREATE TABLE IF NOT EXISTS invitations (
    sid INTEGER NOT NULL REFERENCES stories ON DELETE CASCADE,
    reader INTEGER NOT NULL REFERENCES users ON DELETE CASCADE,
    state TEXT NOT NULL DEFAULT 'waiting' CHECK(state IN ('waiting','answered','skipped')),
    signature TEXT NOT NULL, feedback TEXT, answered_at INTEGER, PRIMARY KEY(sid,reader));
CREATE INDEX IF NOT EXISTS waiting_by_user ON invitations(reader,state);
CREATE TABLE IF NOT EXISTS outbox (
    id INTEGER PRIMARY KEY AUTOINCREMENT, uid INTEGER NOT NULL,
    sid INTEGER REFERENCES stories ON DELETE CASCADE, by_reader INTEGER, kind TEXT NOT NULL,
    method TEXT NOT NULL, body TEXT NOT NULL, due INTEGER NOT NULL, attempts INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS received (id INTEGER PRIMARY KEY, stamp INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS meta (name TEXT PRIMARY KEY, val INTEGER NOT NULL);
"""


class Bot:
    def __init__(self, path, *, now=time.time, window=86400, cooldown=300,
                 admin=0, allowed=(), retention_days=30, mode="instant"):
        if mode not in ("batch", "instant"):
            raise ValueError("DELIVERY_MODE должен быть instant или batch.")
        self.mode = mode
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        self.now = lambda: int(now())
        self.window = window
        self.cooldown = cooldown
        self.admin = admin
        self.allowed = set(allowed)
        self.retention = retention_days * 86400

    def close(self):
        self.db.close()

    def sql(self, statement, *args):
        return self.db.execute(statement, args)

    def one(self, statement, *args):
        return self.sql(statement, *args).fetchone()

    def queue(self, uid, method, body, sid=None, kind="info", by_reader=None):
        self.sql("INSERT INTO outbox(uid,sid,kind,method,body,due,by_reader) VALUES(?,?,?,?,?,?,?)",
                 uid, sid, kind, method, json.dumps(body, ensure_ascii=False), self.now(), by_reader)

    def send(self, uid, text, keys=None, *, sid=None, kind="info", by_reader=None):
        args = dict(chat_id=uid, text=text, link_preview_options={"is_disabled": True},
                    protect_content=True)
        if keys:
            args["reply_markup"] = {"inline_keyboard": keys}
        self.queue(uid, "sendMessage", args, sid, kind, by_reader)

    def stage(self, uid, value=""):
        self.sql("UPDATE users SET stage=? WHERE uid=?", value, uid)

    def clear(self, uid):
        self.sql("DELETE FROM stories WHERE state='draft' AND author=?", uid)
        self.stage(uid)

    def handle(self, update):
        """Persist both effects and update ID before acknowledging a Telegram update."""
        with self.db:
            if not self.sql("INSERT OR IGNORE INTO received VALUES(?,?)",
                            update["update_id"], self.now()).rowcount:
                return
            cb = update.get("callback_query")
            msg = (cb or {}).get("message") if cb else update.get("message")
            source = (cb or msg or {}).get("from", {})
            uid = source.get("id")
            chat = (msg or {}).get("chat", {})
            if cb:
                self.queue(uid or 0, "answerCallbackQuery", {"callback_query_id": cb["id"]},
                           kind="callback")
            if not uid or source.get("is_bot") or chat.get("type") != "private" or chat.get("id") != uid:
                return
            if self.allowed and uid not in self.allowed:
                self.send(uid, "Сейчас идёт закрытый тест. Твой Telegram ID — " + str(uid), kind="denied")
                return
            if cb:
                self.action(uid, cb.get("data", ""))
            else:
                self.message(uid, (msg.get("text") or "").strip(), source)

    def active_user(self, uid):
        user = self.one("SELECT * FROM users WHERE uid=?", uid)
        if user is None or not user["active"]:
            self.send(uid, "Для участия нажми /start. Условия — /help.")
            return None
        self.sql("UPDATE users SET last_active=? WHERE uid=?", self.now(), uid)
        return user

    def mode_note(self):
        if self.mode == "instant":
            return ("Ответ сразу придёт автору с подписью. Перед ответом покажу, как ты будешь подписан. "
                    "Ник или имя беру при /start.")
        return "В этом режиме бот соберёт ответы без подписей и отправит их одной подборкой."

    def message(self, uid, text, source):
        cmd = text.split(maxsplit=1)[0].split("@")[0].lower() if text.startswith("/") else ""
        if cmd == "/help":
            return self.send(uid, HELP + "\n\n" + self.mode_note())
        if cmd == "/start":
            self.sql("""INSERT INTO users(uid,last_active,signature) VALUES(?,?,?)
                ON CONFLICT(uid) DO UPDATE SET active=1,last_active=excluded.last_active,
                signature=excluded.signature""", uid, self.now(), signature_of(source))
            self.clear(uid)
            return self.send(uid, "🦝 Привет! Я Грелка, ботик-енотик.\n\n"
                             "Хочешь похвастаться, пожаловаться или просто попросить поддержки? "
                             "До 10 случайных участников получат твою историю без имени.\n\n"
                             + self.mode_note() + "\n\nТебе тоже могут прийти истории. "
                             "Пауза — /stop. Подробнее — /help.", MENU)
        if cmd == "/delete":
            if not self.one("SELECT 1 FROM users WHERE uid=?",uid):
                return self.send(uid, "В базе нет твоего профиля.")
            self.clear(uid)
            self.stage(uid, "delete")
            return self.send(uid, "Удалить профиль, истории и ответы из базы бота? "
                             "Уже отправленные сообщения останутся в чатах.",
                             [[button("Удалить мои данные", "erase"), button("Отмена", "cancel")]])
        if cmd == "/stop":
            self.pause(uid)
            return self.send(uid, "Новые истории на паузе. Ответы на твои истории всё ещё могут прийти. "
                             "Вернуться — /start. Удалить данные — /delete.")
        if cmd == "/stats" and uid == self.admin:
            counts = [self.one(q)[0] for q in (
                "SELECT COUNT(*) FROM users WHERE active=1",
                "SELECT COUNT(*) FROM stories WHERE state='open'",
                "SELECT COUNT(*) FROM invitations WHERE state='answered'",
                "SELECT COUNT(*) FROM outbox WHERE method='sendMessage'")]
            return self.send(uid, "Участников · {}\nОткрытых историй · {}\nОтветов · {}\nВ очереди · {}".format(*counts))
        if cmd == "/myfeedback":
            return self.mine(uid)
        user = self.active_user(uid)
        if not user:
            return
        if cmd == "/cancel":
            self.clear(uid)
            return self.send(uid, "Ввод отменён.", MENU)
        if cmd == "/share":
            return self.begin(uid)
        if cmd:
            return self.send(uid, "Такой команды нет. Посмотри /help.", MENU)
        if not text:
            return self.send(uid, "Подойдёт сообщение с текстом. Отменить ввод — /cancel.")
        if user["stage"] == "writing":
            if units(text) > 2000:
                return self.send(uid, "Сократи историю до 2 000 знаков и пришли снова.")
            sid = self.sql("INSERT INTO stories(author,body,created,state,mode) VALUES(?,?,?,'draft',?)",
                           uid, text, self.now(), self.mode).lastrowid
            self.stage(uid, "preview")
            keys = [[button("Отправить · слова и реакции", f"send:{sid}")],
                    [button("Только добрые кнопки", f"safe:{sid}")]]
            if self.mode == "instant" and self.window > 300:
                keys.append([button("Отправить · ещё 10 при тишине", f"extra:{sid}")])
            keys.append([button("Отмена", f"cancel:{sid}")])
            note = ("\n\n«Ещё 10» разрешает один раз показать текст ещё 10 людям, "
                    "если за 5 минут никто не ответит. Доступны слова и реакции." if len(keys) == 4 else "")
            return self.send(uid, "Проверь текст. До 10 случайных участников увидят его без твоего имени."
                             "\n\n" + text + note, keys, sid=sid)
        if user["stage"].startswith("reply:"):
            if units(text) > 300:
                return self.send(uid, "Сократи ответ до 300 знаков и пришли ещё раз.")
            return self.respond(uid, int(user["stage"].split(":")[1]), "text", text)
        if user["stage"] == "preview":
            return self.send(uid, "Подтверди отправку кнопкой выше или нажми /cancel.")
        return self.send(uid, "Чтобы поделиться историей, нажми /share. "
                         "Чтобы ответить, выбери «Написать» под конкретной историей.", MENU)

    def begin(self, uid):
        wait = self.remaining(uid)
        if wait:
            return self.send(uid, f"Следующую историю можно отправить через {interval(wait)}.")
        self.clear(uid)
        self.stage(uid, "writing")
        self.send(uid, "Чем хочется поделиться? Напиши до 2 000 знаков. История уйдёт без подписи. "
                  "Перед рассылкой покажу текст. Отмена — /cancel.")

    def remaining(self, uid):
        last = self.one("SELECT last_share FROM users WHERE uid=?", uid)[0]
        return max(0, last + self.cooldown - self.now()) if last is not None else 0

    def action(self, uid, data):
        if data == "mine":
            return self.mine(uid)
        if data in ("erase", "cancel"):
            if self.one("SELECT 1 FROM users WHERE uid=? AND stage='delete'", uid):
                if data == "erase":
                    self.erase(uid)
                    return self.send(uid, "Данные удалены. Чтобы начать заново, нажми /start.")
                self.clear(uid)
                return self.send(uid, "Данные сохранены.")
            return self.send(uid, "Это подтверждение уже не действует.")
        if not self.active_user(uid):
            return
        if data == "share":
            return self.begin(uid)
        match = re.fullmatch(r"(send|safe|extra|cancel|write|sun|cat|yay|skip):([1-9][0-9]{0,17})", data)
        if not match:
            return self.send(uid, "Эта кнопка не действует. Помощь — /help.")
        action, ident = match.groups()
        sid = int(ident)
        if action in ("send", "safe", "extra", "cancel"):
            draft = self.one("SELECT * FROM stories WHERE id=? AND author=? AND state='draft'", sid, uid)
            if not draft:
                return self.send(uid, "Этот черновик уже закрыт.")
            if action == "cancel":
                self.clear(uid)
                return self.send(uid, "Черновик удалён.", MENU)
            return self.publish(uid, draft, action)
        self.respond(uid, sid, action)

    def readers(self, uid, sid):
        return self.sql("""SELECT uid,signature FROM users WHERE active=1 AND uid<>?
                           AND uid NOT IN (SELECT reader FROM invitations WHERE sid=?)
                           ORDER BY random() LIMIT 10""", uid, sid).fetchall()

    def publish(self, uid, draft, action):
        sid = draft["id"]
        users = self.readers(uid, sid)
        if not users:
            return self.send(uid, "Пока нет других участников. Черновик сохранён на сутки. "
                             "Когда кто-нибудь нажмёт /start, повтори отправку с кнопки выше.")
        if self.remaining(uid):
            return self.send(uid, "Дождись окончания паузы и попробуй снова.")
        extra = self.now() + 300 if action == "extra" and draft["mode"] == "instant" and self.window > 300 else None
        self.sql("""UPDATE stories SET state='open',created=?,deadline=?,quick_only=?,extra_at=?
                    WHERE id=?""", self.now(), self.now()+self.window, action == "safe", extra, sid)
        self.sql("UPDATE users SET stage='',last_share=? WHERE uid=?", self.now(), uid)
        self.invite(self.one("SELECT * FROM stories WHERE id=?", sid), users)
        delivery = ("Каждый ответ пришлю сразу с подписью." if draft["mode"] == "instant" else
                    f"Пришлю подборку, когда все ответят или пройдёт {interval(self.window)}.")
        self.send(uid, f"📨 История №{sid} в очереди на отправку. Участников выбрано — {len(users)}. "
                  + delivery + " А пока держи плюшевое сердечко ❤️", sid=sid)

    def invite(self, story, users):
        sid = story["id"]
        keys = [[button("☀️ Лучик", f"sun:{sid}"), button("🐱 Котик", f"cat:{sid}"),
                 button("🙌 Ура!", f"yay:{sid}")]]
        if not story["quick_only"]:
            keys.append([button("💬 Написать пару слов", f"write:{sid}")])
        keys.append([button("Пропустить", f"skip:{sid}")])
        for reader, signature in users:
            self.sql("INSERT INTO invitations(sid,reader,signature) VALUES(?,?,?)", sid, reader, signature)
            note = (f"Автор увидит твою подпись — {signature}." if story["mode"] == "instant"
                    else "Ответ уйдёт без подписи.")
            left = interval(max(1,story["deadline"]-self.now()))
            self.send(reader, f"🦝 История №{sid}\n\n{story['body']}\n\n"
                      f"Поддержишь? На ответ есть {left}. {note}", keys, sid=sid, kind="invite")

    def respond(self, uid, sid, action, text=None):
        row = self.one("""SELECT s.*,i.state AS status,i.signature FROM stories s JOIN invitations i ON s.id=i.sid
                          WHERE s.id=? AND i.reader=?""", sid, uid)
        if not row or row["state"] != "open" or row["deadline"] <= self.now() or row["status"] != "waiting":
            self.sql("UPDATE users SET stage='' WHERE uid=? AND stage=?", uid, f"reply:{sid}")
            return self.send(uid, "Эта история уже закрыта или ответ недоступен.")
        if action in ("write", "text") and row["quick_only"]:
            return self.send(uid, "Для этой истории можно выбрать только реакцию.")
        if action == "write":
            current = self.one("SELECT stage FROM users WHERE uid=?", uid)[0]
            if current in ("writing", "preview", "delete") or current.startswith("reply:") and current != f"reply:{sid}":
                return self.send(uid, "Заверши текущий ввод или нажми /cancel, затем выбери историю ещё раз.")
            self.stage(uid, f"reply:{sid}")
            note = (f"Автор сразу получит ответ с подписью {row['signature']}." if row["mode"] == "instant"
                    else "Ответ уйдёт в подборку без подписи.")
            return self.send(uid, f"Пара добрых слов к истории №{sid}\n«{brief(row['body'])}»\n\n"
                             "Напиши до 300 знаков. Без критики и непрошеных советов. "
                             + note + " Отмена — /cancel.", sid=sid)
        skip = action == "skip"
        self.sql("""UPDATE invitations SET state=?,feedback=?,answered_at=?
                    WHERE sid=? AND reader=? AND state='waiting'""",
                 "skipped" if skip else "answered", QUICK.get(action, text), self.now(), sid, uid)
        self.sql("UPDATE users SET stage='' WHERE uid=? AND stage=?", uid, f"reply:{sid}")
        if not skip and row["mode"] == "instant":
            self.send(row["author"], f"🦝 Енотик принёс ответ на историю №{sid}\n"
                      f"«{brief(row['body'])}»\n\n{QUICK.get(action,text)}\n\n"
                      f"От кого — {row['signature']}\nВсе ответы — /myfeedback",
                      sid=sid, kind="instant", by_reader=uid)
        self.send(uid, "Пропустили. Автор этого не увидит." if skip else
                  "Спасибо! Держи печеньку 🥠", sid=sid)
        self.finish(sid)

    def render(self, story):
        lines = []
        for feedback, name in self.sql("""SELECT feedback,signature FROM invitations WHERE sid=?
                  AND state='answered' ORDER BY answered_at,reader""", story["id"]):
            lines.append(feedback + ("  ·  " + name if story["mode"] == "instant" else ""))
        head = f"История №{story['id']} · «{brief(story['body'])}»"
        if not lines:
            return head + ("\n\nСобираю ответы." if story["state"] == "open" else "\n\nОтветов пока нет.")
        return f"💌 Тебе написали\n{head}\n\n" + "\n\n".join("• " + line for line in lines)

    def send_history(self, uid, row):
        text = self.render(row)
        while units(text) > 4000:
            end = text.rfind("\n\n• ", 0, 2500)
            end = end if end > 0 else 1800
            self.send(uid, text[:end], sid=row["id"], kind="history")
            text = f"История №{row['id']} · продолжение\n" + text[end:].lstrip()
        self.send(uid, text, sid=row["id"], kind="history")

    def finish(self, sid):
        story = self.one("SELECT * FROM stories WHERE id=? AND state='open'", sid)
        if story is None:
            return
        if story["deadline"] > self.now() and self.one(
                "SELECT 1 FROM invitations WHERE sid=? AND state='waiting'", sid):
            return
        if story["extra_at"] and story["deadline"] > self.now() and not self.one(
                "SELECT 1 FROM invitations WHERE sid=? AND state='answered'", sid):
            return
        self.sql("UPDATE stories SET state='closed', extra_at=NULL WHERE id=?", sid)
        self.sql("DELETE FROM outbox WHERE kind='invite' AND sid=?", sid)
        self.sql("UPDATE users SET stage='' WHERE stage=?", f"reply:{sid}")
        if story["mode"] == "batch":
            self.send(story["author"], self.render(self.one("SELECT * FROM stories WHERE id=?", sid)),
                      MENU, sid=sid, kind="batch")

    def mine(self, uid):
        recent = self.sql("""SELECT * FROM stories WHERE author=? AND state<>'draft'
                            ORDER BY id DESC LIMIT 5""", uid).fetchall()
        if not recent:
            return self.send(uid, "Историй пока нет. Начни с /share.")
        for row in reversed(recent):
            if row["state"] == "open" and row["mode"] == "batch":
                self.send(uid, f"История №{row['id']} · «{brief(row['body'])}»\nСобираю ответы.", sid=row["id"])
            else:
                self.send_history(uid, row)

    def pause(self, uid):
        self.clear(uid)
        self.sql("UPDATE users SET active=0 WHERE uid=?", uid)
        self.sql("DELETE FROM outbox WHERE uid=? AND kind='invite'", uid)
        ids = self.sql("SELECT sid FROM invitations WHERE reader=? AND state='waiting'", uid).fetchall()
        self.sql("UPDATE invitations SET state='skipped' WHERE reader=? AND state='waiting'", uid)
        for sid, in ids:
            self.finish(sid)

    def erase(self, uid):
        self.pause(uid)
        self.sql("DELETE FROM outbox WHERE uid=? AND kind<>'callback'", uid)
        self.sql("""UPDATE users SET stage='' WHERE stage IN
                    (SELECT 'reply:' || id FROM stories WHERE author=?)""", uid)
        self.sql("DELETE FROM outbox WHERE by_reader=?", uid)
        self.sql("DELETE FROM outbox WHERE kind='history' AND sid IN "
                 "(SELECT sid FROM invitations WHERE reader=?)", uid)
        affected = self.sql("""SELECT DISTINCT s.id FROM stories s JOIN invitations i ON s.id=i.sid
                               WHERE i.reader=? AND i.state='answered' AND s.state='closed'""", uid).fetchall()
        self.sql("DELETE FROM users WHERE uid=?", uid)
        for sid, in affected:
            story = self.one("SELECT * FROM stories WHERE id=?", sid)
            for item in self.sql("SELECT * FROM outbox WHERE sid=? AND kind='batch'", sid).fetchall():
                body = json.loads(item["body"])
                body["text"] = self.render(story)
                self.sql("UPDATE outbox SET body=? WHERE id=?", json.dumps(body), item["id"])

    def tick(self):
        """Run even if getUpdates times out or the bot has just restarted."""
        with self.db:
            now = self.now()
            for sid, in self.sql("SELECT id FROM stories WHERE state='open' AND deadline<=?", now).fetchall():
                self.finish(sid)
            extras = self.sql("""SELECT * FROM stories WHERE state='open' AND extra_at<=?
                               AND deadline>?""", now, now).fetchall()
            for row in extras:
                sid = row["id"]
                self.sql("UPDATE stories SET extra_at=NULL WHERE id=?", sid)
                if not self.one("SELECT 1 FROM invitations WHERE sid=? AND state='answered'", sid):
                    self.invite(row, self.readers(row["author"], sid))
                self.finish(sid)
            last = self.one("SELECT val FROM meta WHERE name='cleaned'")
            if last and now - last[0] < 600:
                return
            self.sql("DELETE FROM received WHERE stamp<?", now-2*86400)
            self.sql("UPDATE users SET stage='' WHERE stage='preview' AND uid IN "
                     "(SELECT author FROM stories WHERE state='draft' AND created<?)", now-86400)
            self.sql("DELETE FROM stories WHERE state='draft' AND created<?", now-86400)
            self.sql("DELETE FROM stories WHERE state='closed' AND deadline<?", now-self.retention)
            self.sql("DELETE FROM outbox WHERE kind='callback' AND due<?", now-15)
            self.sql("INSERT OR REPLACE INTO meta VALUES('cleaned',?)", now)

    def flush(self, api, limit=80):
        """Retry temporary failures without blocking unrelated chats. Single consumer."""
        for _ in range(limit):
            item = self.one("""SELECT * FROM outbox o WHERE due<=?
                AND (kind='callback' OR NOT EXISTS(
                     SELECT 1 FROM outbox p WHERE p.uid=o.uid AND p.kind<>'callback' AND p.id<o.id))
                ORDER BY (kind='callback') DESC,id LIMIT 1""", self.now())
            if item is None:
                break
            if self.allowed and item["uid"] not in self.allowed and item["kind"] not in ("denied", "callback"):
                with self.db:
                    self.sql("DELETE FROM outbox WHERE id=?", item["id"])
                continue
            try:
                api(item["method"], **json.loads(item["body"]))
            except ApiError as exc:
                if exc.code in (401, 409):
                    raise
                with self.db:
                    logging.warning("Telegram %s failed (%d)", item["method"], exc.code)
                    if item["kind"] != "callback" and (exc.code in (0, 408, 429) or exc.code >= 500):
                        delay = max(exc.retry_after, min(300, 2 ** min(item["attempts"] + 1, 9)))
                        self.sql("UPDATE outbox SET attempts=attempts+1,due=? WHERE id=?",
                                 self.now()+delay, item["id"])
                        if exc.code == 429:
                            break
                        continue
                    self.sql("DELETE FROM outbox WHERE id=?", item["id"])
                    if item["kind"] != "callback":
                        if exc.code == 403:
                            self.pause(item["uid"])
                        elif item["kind"] == "invite":
                            self.sql("UPDATE invitations SET state='skipped' WHERE sid=? AND reader=? "
                                     "AND state='waiting'", item["sid"], item["uid"])
                            self.finish(item["sid"])
            else:
                with self.db:
                    self.sql("DELETE FROM outbox WHERE id=?", item["id"])
