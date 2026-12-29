"""One SQLite transaction per update. The same handler runs in tests and Telegram."""
import json
import logging
import time

import dialog
import presentation as ui
from database import connect
from presentation import units


class ApiError(Exception):
    """Safe to log. No token, URL, story or feedback text."""

    def __init__(self, code, retry_after=0):
        self.code = code
        self.retry_after = retry_after
        super().__init__(f"Telegram API ({code})")


class Bot:
    pilot = False
    quick = ui.QUICK
    feedback_text = staticmethod(ui.instant)
    invitation_text = staticmethod(ui.invitation_text)
    invitation_keys = staticmethod(ui.invitation_keys)
    # A reader can have a private draft while replying to someone else.
    RESUME = """UPDATE users SET stage=CASE WHEN EXISTS (
        SELECT 1 FROM stories WHERE author=users.uid AND state='draft'
        ) THEN 'preview' ELSE '' END """

    def __init__(self, path, *, now=time.time, window=86400, cooldown=300,
                 admin=0, allowed=(), retention_days=30, mode="instant"):
        if mode not in ("batch", "instant"):
            raise ValueError("DELIVERY_MODE должен быть instant или batch.")
        self.mode = mode
        self.db = connect(path)
        if not self.pilot and self.one("SELECT 1 FROM meta WHERE name='pilot'"):
            self.db.close()
            raise ValueError("Нельзя открыть базу пилота в обычном режиме.")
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

    def draft(self, uid):
        return self.one("SELECT * FROM stories WHERE author=? AND state='draft'", uid)

    def show_draft(self, uid, draft, notice):
        self.stage(uid, "preview")
        text, keys = ui.preview(draft["id"], draft["body"], self.allow_extra(draft["mode"]))
        self.send(uid, notice + "\n\n" + text, keys, sid=draft["id"])

    def leave_reply(self, uid):
        self.sql("DELETE FROM outbox WHERE uid=? AND kind='reprompt'", uid)
        self.sql(self.RESUME + "WHERE uid=? AND stage LIKE 'reply:%'", uid)

    def clear(self, uid):
        self.sql("DELETE FROM outbox WHERE uid=? AND kind='reprompt'", uid)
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
            user = self.one("SELECT stage,active FROM users WHERE uid=?", uid)
            text = (msg.get("text") or "").strip() if not cb else ""
            decision = dialog.route(
                user["stage"] if user else "", user["active"] if user else None, text,
                callback=cb.get("data", "") if cb else None, admin=uid == self.admin, pilot=self.pilot,
                explicit_reply=any(k in msg for k in ("reply_to_message", "external_reply", "quote")))
            if user and user["active"]:
                self.sql("UPDATE users SET last_active=? WHERE uid=?", self.now(), uid)
            if user and user["stage"].startswith("reply:"):
                if decision.name == "cancel_input" or (decision.name == "busy" and
                        (not cb or cb.get("data") == "share")):
                    draft = self.draft(uid)
                    if draft:
                        self.leave_reply(uid)
                        return self.show_draft(uid, draft, "Ответ не отправлен. Вот твой черновик.")
                # Never attach an ambiguous text to a signed reply. For the anonymous
                # collection mode, reaffirm the original prompt before resuming.
                if decision.name == "busy":
                    if self.mode == "instant" or not cb or cb.get("data") == "share":
                        self.leave_reply(uid)
                        return self.send(uid, ui.NOTICES["unverified"])
                    sid = int(user["stage"].split(":")[1])
                    story = self.one("SELECT * FROM stories WHERE id=?", sid)
                    if story and story["mode"] == "batch" and story["state"] == "open":
                        return self.send(uid, "История не переключена. " + ui.prompt(story),
                                         sid=sid, kind="reprompt")
                    self.leave_reply(uid)
                    return self.send(uid, ui.NOTICES["unverified"])
                if decision.name == "text" and self.one(
                        "SELECT 1 FROM outbox WHERE uid=? AND kind='reprompt'", uid):
                    self.leave_reply(uid)
                    return self.send(uid, ui.NOTICES["unverified"])
            if self.pilot and decision.name in ("idle", "draft", "pending_draft"):
                if self.contains_contact(msg):
                    return self.send(uid, "Убери контакты, ссылки и пересланные сообщения. "
                                     "Напиши историю своими словами. Этот текст не сохранён.")
            self.apply(uid, decision, text, source, update["update_id"])

    def apply(self, uid, decision, text, source, update_id):
        name, target = decision
        if name == "help":
            return self.send(uid, ui.HELP + "\n\n" + ui.mode_note(self.mode))
        if name == "start":
            self.sql("""INSERT INTO users(uid,last_active,signature) VALUES(?,?,?)
                ON CONFLICT(uid) DO UPDATE SET active=1,last_active=excluded.last_active,
                signature=excluded.signature""", uid, self.now(), ui.signature_of(source))
            draft = self.draft(uid)
            if draft:
                self.leave_reply(uid)
                return self.show_draft(uid, draft, "У тебя остался черновик.")
            self.clear(uid)
            return self.send(uid, ui.welcome(self.mode), ui.MENU)
        if name == "delete":
            self.clear(uid)
            self.stage(uid, f"delete:{update_id}")
            return self.send(uid, *ui.confirm_delete(update_id))
        if name == "stats":
            counts = [self.one(q)[0] for q in (
                "SELECT COUNT(*) FROM users WHERE active=1",
                "SELECT COUNT(*) FROM stories WHERE state='open'",
                "SELECT COUNT(*) FROM invitations WHERE state='answered'",
                "SELECT COUNT(*) FROM outbox WHERE method='sendMessage'")]
            return self.send(uid, ui.stats(counts))
        if name == "mine":
            return self.mine(uid)
        if name == "share":
            return self.begin(uid)
        if name in ("pending_draft", "resume_draft"):
            draft = self.draft(uid)
            if draft:
                return self.show_draft(uid, draft, "Ничего не отправлено. Вот твой черновик.")
            self.stage(uid)
            return self.send(uid, ui.NOTICES["stale_draft"], ui.MENU)
        if name == "draft":
            if units(text) > 2000:
                return self.send(uid, ui.NOTICES["long_story"])
            sid = self.sql("INSERT INTO stories(author,body,created,state,mode) VALUES(?,?,?,'draft',?)",
                           uid, text, self.now(), self.mode).lastrowid
            self.stage(uid, "preview")
            return self.send(uid, *ui.preview(sid, text, self.allow_extra(self.mode)), sid=sid)
        if name in dialog.DRAFT_ACTIONS:
            draft = self.one("SELECT * FROM stories WHERE id=? AND author=? AND state='draft'", target, uid)
            if not draft:
                return self.send(uid, ui.NOTICES["stale_draft"])
            if name != "cancel":
                return self.publish(uid, draft, name)
        if name == "text":
            if units(text) > 300:
                return self.send(uid, ui.NOTICES["long_reply"])
            return self.respond(uid, target, name, text)
        if name in dialog.READER_ACTIONS:
            return self.respond(uid, target, name)
        if name == "stop":
            self.pause(uid)
        elif name == "erase":
            self.erase(uid)
        elif name in ("keep", "cancel_input", "cancel"):
            self.clear(uid)
        elif name == "reset_reply":
            self.leave_reply(uid)
            name = "unverified"
        if name in ui.MENU_NOTICES:
            return self.send(uid, ui.MENU_NOTICES[name], ui.MENU)
        return self.send(uid, ui.NOTICES[name])

    def allow_extra(self, mode):
        return mode == "instant" and self.window > 300

    def begin(self, uid):
        wait = self.remaining(uid)
        if wait:
            return self.send(uid, ui.cooldown(wait))
        self.clear(uid)
        self.stage(uid, "writing")
        self.send(uid, ui.NOTICES["writing"])

    def remaining(self, uid):
        last = self.one("SELECT last_share FROM users WHERE uid=?", uid)[0]
        return max(0, last + self.cooldown - self.now()) if last is not None else 0

    def readers(self, uid, sid):
        return self.sql("""SELECT uid,signature FROM users WHERE active=1 AND uid<>?
                           AND uid NOT IN (SELECT reader FROM invitations WHERE sid=?)
                           ORDER BY random() LIMIT 10""", uid, sid).fetchall()

    def publish(self, uid, draft, action):
        sid = draft["id"]
        users = self.readers(uid, sid)
        if not users:
            return self.show_draft(uid, draft, ui.NOTICES["no_readers"])
        if self.remaining(uid):
            return self.send(uid, ui.NOTICES["cooldown"])
        # Zero means opted in but no invitation delivered yet.
        extra = 0 if action == "extra" and self.allow_extra(draft["mode"]) else None
        self.sql("""UPDATE stories SET state='open',created=?,deadline=?,quick_only=?,extra_at=?
                    WHERE id=?""", self.now(), self.now()+self.window, action == "safe", extra, sid)
        self.sql("UPDATE users SET stage='',last_share=? WHERE uid=?", self.now(), uid)
        self.invite(self.one("SELECT * FROM stories WHERE id=?", sid), users)
        self.send(uid, ui.published(sid, len(users), draft["mode"], self.window), sid=sid)

    def invite(self, story, users):
        sid = story["id"]
        keys = self.invitation_keys(sid, story["quick_only"])
        for reader, signature in users:
            self.sql("INSERT INTO invitations(sid,reader,signature) VALUES(?,?,?)", sid, reader, signature)
            self.send(reader, self.invitation_text(story, signature), keys, sid=sid, kind="invite")

    def respond(self, uid, sid, action, text=None):
        row = self.one("""SELECT s.*,i.state AS status,i.signature FROM stories s JOIN invitations i ON s.id=i.sid
                          WHERE s.id=? AND i.reader=?""", sid, uid)
        if not row or row["state"] != "open" or row["deadline"] <= self.now() or row["status"] != "waiting":
            if self.one("SELECT 1 FROM users WHERE uid=? AND stage=?", uid, f"reply:{sid}"):
                self.leave_reply(uid)
            return self.send(uid, ui.NOTICES["unavailable"])
        if action in ("write", "text") and row["quick_only"]:
            return self.send(uid, ui.NOTICES["quick_only"])
        if action == "write":
            draft = self.draft(uid)
            self.stage(uid, f"reply:{sid}")
            prefix = "Твой черновик сохранён.\n\n" if draft else ""
            keys = [[ui.button("Вернуться к черновику", "share")]] if draft else None
            return self.send(uid, prefix + ui.prompt(row), keys, sid=sid, kind="reprompt")
        feedback = self.quick.get(action, text)
        skip = action == "skip"
        self.sql("""UPDATE invitations SET state=?,feedback=?,answered_at=?
                    WHERE sid=? AND reader=? AND state='waiting'""",
                 "skipped" if skip else "answered", feedback, self.now(), sid, uid)
        self.sql("DELETE FROM outbox WHERE uid=? AND sid=? AND kind='reprompt'", uid, sid)
        self.sql(self.RESUME + "WHERE uid=? AND stage=?", uid, f"reply:{sid}")
        if not skip:
            self.sql("UPDATE stories SET extra_at=NULL WHERE id=? AND extra_at IS NOT NULL", sid)
        if not skip and row["mode"] == "instant":
            self.send(row["author"], self.feedback_text(row, feedback), sid=sid, kind="instant", by_reader=uid)
        self.acknowledge(uid, sid, action)
        self.finish(sid)

    def acknowledge(self, uid, sid, action):
        if action == "skip":
            notice = ui.NOTICES["skip"]
        elif action == "text":
            notice = f"Твой текстовый ответ к истории №{sid} принят. Спасибо!"
        else:
            notice = f"К истории №{sid} принята реакция «{ui.QUICK[action]}»."
        keys = [[ui.button("Мой черновик", "share")]] if self.draft(uid) else None
        self.send(uid, notice, keys, sid=sid)

    def render(self, story):
        answers = self.sql("""SELECT feedback,signature FROM invitations WHERE sid=?
                  AND state='answered' ORDER BY answered_at,reader""", story["id"])
        return ui.render(story, answers)

    def finish(self, sid):
        # Only the connection that closes the story can enqueue its batch.
        closed = self.sql("""UPDATE stories SET state='closed', extra_at=NULL
            WHERE id=? AND state='open' AND (deadline<=? OR (extra_at IS NULL AND
                NOT EXISTS (SELECT 1 FROM invitations WHERE sid=? AND state='waiting')))""",
                          sid, self.now(), sid)
        if not closed.rowcount:
            return
        story = self.one("SELECT * FROM stories WHERE id=?", sid)
        self.sql("DELETE FROM outbox WHERE kind IN ('invite','reprompt') AND sid=?", sid)
        self.sql(self.RESUME + "WHERE stage=?", f"reply:{sid}")
        if story["mode"] == "batch":
            self.send(story["author"], self.render(story),
                      ui.MENU, sid=sid, kind="batch")

    def mine(self, uid):
        recent = self.sql("""SELECT * FROM stories WHERE author=? AND state<>'draft'
                            ORDER BY id DESC LIMIT 5""", uid).fetchall()
        if not recent:
            return self.send(uid, ui.NOTICES["no_history"])
        for row in reversed(recent):
            if row["state"] == "open" and row["mode"] == "batch":
                self.send(uid, ui.render(row, []), sid=row["id"])
            else:
                for page in ui.history_pages(row["id"], self.render(row)):
                    self.send(uid, page, sid=row["id"], kind="history")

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
        self.sql(self.RESUME + """WHERE stage IN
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
            if not self.db.in_transaction:
                self.sql("BEGIN IMMEDIATE")
            now = self.now()
            for sid, in self.sql("SELECT id FROM stories WHERE state='open' AND deadline<=?", now).fetchall():
                self.finish(sid)
            extras = self.sql("""SELECT * FROM stories WHERE state='open' AND extra_at>0 AND extra_at<=?
                               AND deadline>?""", now, now).fetchall()
            for row in extras:
                sid = row["id"]
                self.sql("UPDATE stories SET extra_at=NULL WHERE id=?", sid)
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

    def delivered(self, item):
        if item["kind"] == "invite":
            self.sql("UPDATE stories SET extra_at=? WHERE id=? AND extra_at=0 AND state='open'",
                     self.now() + 300, item["sid"])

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
            body = json.loads(item["body"])
            if item["kind"] == "invite":
                # Also refresh old queued invitations on upgrade or delivery retry.
                invite = self.one("""SELECT s.*, i.signature FROM stories s JOIN invitations i ON s.id=i.sid
                    WHERE s.id=? AND i.reader=? AND s.state='open' AND i.state='waiting'
                    AND s.deadline>?""", item["sid"], item["uid"], self.now())
                if not invite:
                    with self.db:
                        self.sql("DELETE FROM outbox WHERE id=?", item["id"])
                    continue
                body["text"] = self.invitation_text(invite, invite["signature"])
            try:
                api(item["method"], **body)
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
                        elif item["kind"] == "reprompt":
                            self.leave_reply(item["uid"])
                        elif item["kind"] == "invite":
                            self.sql("UPDATE invitations SET state='skipped' WHERE sid=? AND reader=? "
                                     "AND state='waiting'", item["sid"], item["uid"])
                            self.finish(item["sid"])
                    if exc.code == 429:
                        break
            else:
                with self.db:
                    self.delivered(item)
                    self.sql("DELETE FROM outbox WHERE id=?", item["id"])
