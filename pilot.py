"""Opt-in trial. Separate database, same transaction, queue and transport as Bot."""
import re
import time

from bot import Bot
import presentation as ui
from presentation import button

DAY = 86400
SHARE = [[button("✍️ Поделиться своей историей", "share")]]
READ = [[button("💛 Поддержать кого-то", "read")]]
HOME = SHARE + READ
STATUS = [[button("Моя история", "mine")]]
CANCEL_WAIT = [[button("Не присылай", "unwait")]]
ABOUT = "Расскажи, что случилось, или поддержи другого человека. Грелка передаст ваши слова без имён."
DESCRIPTION = ("Есть чем похвастаться? Или день не задался?\n\n"
               "Напиши пару слов. Другой человек сможет выбрать для тебя тёплый ответ. "
               "А ты можешь поддержать кого-то ещё.\n\n"
               "Нажми «Старт», чтобы попробовать. Это не подписка на рассылку.")
COMMANDS = [("start", "Начать"), ("share", "Поделиться своей историей"),
            ("read", "Поддержать кого-то"), ("myfeedback", "Моя история и ответ"),
            ("help", "Как это работает"), ("privacy", "Кто видит мои данные"),
            ("cancel", "Отменить ввод"), ("stop", "Перестать получать истории"),
            ("delete", "Удалить мои данные")]
WELCOME = ("🦝 В Грелке люди поддерживают друг друга.\n\n"
           "Ты пишешь «Я наконец-то сдал проект!»\n"
           "Другой человек выбирает ответ «🙌 Радуюсь за тебя»\n\n"
           "Напиши прямо сюда, что у тебя случилось. Сначала покажу черновик тебе. "
           "Другим — только с твоего согласия и без имени.\n\nО данных — /privacy")
WRITING = ("Чем хочется поделиться? Хватит одной фразы.\n\n"
           "«Первый раз выступил на конференции!»\n"
           "«Завтра собеседование. Очень волнуюсь».\n\n"
           "Напиши своими словами, без имён и контактов. Черновик сохраню на сутки.")
HELP = ("Напиши историю прямо в чат. Проверь текст и нажми «Отправить». "
        "За сутки её смогут увидеть до трёх человек. Как только кто-то ответит, "
        "показ закончится. Ответ может и не прийти.\n\n"
        "Нажми «Поддержать кого-то», чтобы прочитать одну историю. "
        "Выбери фразу, и я передам её автору без твоего имени. Можно пропустить или пожаловаться.\n\n"
        "/myfeedback — последняя история и ответ\n/cancel — убрать черновик\n"
        "/stop — перестать получать истории\n/delete — удалить данные\n/privacy — о данных\n\n"
        "Здесь нет дежурного психолога. Если тебе угрожает опасность, обратись в местную экстренную службу.")
PRIVACY = ("Для обмена историями бот хранит твой Telegram ID, текст, выбранные фразы, жалобы "
           "и сведения об отправке. Оператор имеет доступ к базе. Участникам не показываем имя и ник. "
           "В маленькой группе тебя могут узнать по деталям. Не пиши о других людях, не добавляй контакты "
           "и чувствительные данные.\n\n"
           "При работающем боте черновик хранится около суток, история и ответы — около двух суток "
           "после публикации. Профиль остаётся до /delete. Остановить показ своей истории можно "
           "кнопкой под ней. /delete удаляет данные из рабочей базы после подтверждения. "
           "Уже полученные сообщения и резервные копии могут остаться.")


def preview(story):
    sid = story["id"]
    return ("Твоя история\n\n" + story["body"] +
            "\n\nПоказать без твоего имени максимум трём людям за сутки? "
            "Если кто-то выберет фразу поддержки, ответ придёт сюда.\n\n"
            "Чтобы исправить текст, пришли его заново.",
            [[button("Отправить", f"send:{sid}"), button("Отмена", f"cancel:{sid}")]])


def withdraw_key(sid):
    return [[button("Больше не показывать", f"withdraw:{sid}")]]


class Pilot(Bot):
    pilot = True
    quick = {"sun": "❤️ Я рядом", "yay": "🙌 Радуюсь за тебя", "cat": "🫂 Обнимаю"}

    def __init__(self, path, *, allowed, now=time.time, open_access=False):
        if not allowed and not open_access:
            raise ValueError("Для пилота обязателен закрытый список.")
        super().__init__(path, allowed=allowed, retention_days=1, cooldown=DAY, now=now)
        try:
            with self.db:
                self.sql("BEGIN IMMEDIATE")
                if not self.one("SELECT 1 FROM meta WHERE name='pilot'"):
                    if self.one("SELECT 1 FROM users") or self.one("SELECT 1 FROM outbox"):
                        raise ValueError("Пилот требует отдельной базы.")
                    self.sql("INSERT INTO meta VALUES('pilot', 1)")
                self.sql("""CREATE TABLE IF NOT EXISTS ready (
                    uid INTEGER PRIMARY KEY REFERENCES users ON DELETE CASCADE, until INTEGER NOT NULL)""")
                # Count offers independently of participant data. Erasure must never expand the audience.
                self.sql("""CREATE TABLE IF NOT EXISTS reach (
                    sid INTEGER PRIMARY KEY REFERENCES stories ON DELETE CASCADE,
                    offers INTEGER NOT NULL DEFAULT 0, next_at INTEGER NOT NULL DEFAULT 0,
                    first_invite INTEGER, first_reply INTEGER, reported INTEGER)""")
        except BaseException:
            self.close()
            raise

    @staticmethod
    def contains_contact(message):
        # Friction against accidental sharing only. Telegram does not mark every contact.
        sensitive = {"mention", "text_mention", "url", "text_link", "email", "phone_number"}
        return ("forward_origin" in message or
                any(e["type"] in sensitive for e in message.get("entities", [])) or
                bool(re.search(r"@\w|https?://|t\.me/|(?:\d[ ()+-]*){10}", message.get("text", ""), re.I)))

    def send(self, uid, text, keys=None, **kwargs):
        # Independent databases can reuse numeric IDs. No button should cross versions.
        if kwargs.get("kind") == "instant":
            keys = READ
        if keys:
            keys = [[button(b["text"], "p." + b["callback_data"]) for b in row] for row in keys]
        super().send(uid, text, keys, **kwargs)

    def menu(self, uid):
        return STATUS + READ if self.remaining(uid) else HOME

    def begin(self, uid):
        if self.remaining(uid):
            return self.send(uid, "Можно поделиться одной историей в сутки. "
                             "Пока можно поддержать кого-то ещё.", self.menu(uid))
        self.stage(uid, "writing")
        self.send(uid, WRITING, [[button("Назад", "back")]])

    def apply(self, uid, decision, text, source, update_id):
        name, sid = decision
        if name == "privacy":
            return self.send(uid, PRIVACY)
        if name in ("help", "unknown"):
            active = self.one("SELECT 1 FROM users WHERE uid=? AND active=1", uid)
            return self.send(uid, HELP, self.menu(uid) if active else None)
        if name == "start":
            self.sql("""INSERT INTO users(uid,last_active,signature) VALUES(?,?,'')
                ON CONFLICT(uid) DO UPDATE SET active=1,last_active=excluded.last_active""", uid, self.now())
            draft = self.one("SELECT * FROM stories WHERE author=? AND state='draft'", uid)
            if draft and draft["created"] + DAY > self.now():
                return self.send(uid, *preview(draft), sid=draft["id"])
            self.clear(uid)
            if self.remaining(uid):
                return self.mine(uid)
            return self.send(uid, WELCOME, HOME)
        if name == "resume_draft":
            draft = self.draft(uid)
            if draft:
                return self.send(uid, *preview(draft), sid=draft["id"])
            self.stage(uid)
            return self.send(uid, ui.NOTICES["stale_draft"], HOME)
        if name == "back":
            self.sql("UPDATE users SET stage='' WHERE uid=? AND stage='writing'", uid)
            return self.send(uid, WELCOME, self.menu(uid))
        if name == "example":
            return self.send(uid, "Пример. Представь, что кто-то написал тебе\n\n"
                             "«Завтра первый день на новой работе. Страшновато».\n\n"
                             "Попробуй выбрать ответ. Этот пример видишь только ты.",
                             [[button(self.quick[k], "demo" + k)] for k in ("sun", "cat")])
        if name in ("demosun", "democat"):
            return self.send(uid, f"В этом примере человек получил бы «{self.quick[name[4:]]}». "
                             "Никому ничего не отправлял. Теперь можно попробовать по-настоящему.",
                             self.menu(uid))
        if name == "stop":
            self.pause(uid)
            return self.send(uid, "Больше не пришлю чужих историй. Ответы на твою ещё могут прийти. "
                             "Вернуться — /start. Удалить данные — /delete.")
        if name == "unwait":
            self.sql("DELETE FROM ready WHERE uid=?", uid)
            return self.send(uid, "Ожидание отменено.", self.menu(uid))
        if name in ("read", "wait"):
            return self.read(uid, wait=name == "wait")
        if name in ("idle", "pending_draft", "draft"):
            if ui.units(text) > 2000:
                return self.send(uid, ui.NOTICES["long_story"])
            if self.waiting(uid) and name != "draft":
                return self.send(uid, "Текст никому не отправлен. Ответить человеку можно только "
                                 "кнопкой под его историей.", self.menu(uid))
            if self.remaining(uid):
                return self.begin(uid)
            self.clear(uid)
            sid = self.sql("""INSERT INTO stories(author,body,created,state,mode,quick_only)
                              VALUES(?,?,?,'draft','instant',1)""", uid, text, self.now()).lastrowid
            self.stage(uid, "preview")
            return self.send(uid, *preview(self.one("SELECT * FROM stories WHERE id=?", sid)), sid=sid)
        if name == "mine":
            return self.mine(uid)
        if name in ("extra", "safe", "write", "text", "unverified", "reset_reply"):
            return self.send(uid, "Ничего не отправлено. Ответить можно фразой под историей. Помощь — /help.")
        if name in ("withdraw", "report"):
            return self.remove(uid, sid, report=name == "report")
        if name in ("cancel", "cancel_input", "keep"):
            if name == "cancel" and not self.one(
                    "SELECT 1 FROM stories WHERE author=? AND state='draft' AND id=?", uid, sid):
                return self.send(uid, ui.NOTICES["stale_draft"])
            self.clear(uid)
            return self.send(uid, "Отменено.", self.menu(uid))
        return super().apply(uid, decision, text, source, update_id)

    def publish(self, uid, draft, action):
        if draft["created"] + DAY <= self.now():
            self.clear(uid)
            return self.send(uid, ui.NOTICES["stale_draft"])
        if self.remaining(uid):
            return self.send(uid, ui.NOTICES["cooldown"])
        sid = draft["id"]
        self.sql("UPDATE stories SET state='open',created=?,deadline=? WHERE id=?",
                 self.now(), self.now() + DAY, sid)
        self.sql("INSERT INTO reach(sid) VALUES(?)", sid)
        self.sql("UPDATE users SET stage='',last_share=? WHERE uid=?", self.now(), uid)
        self.send(uid, "Историю принял. Если в течение суток кто-то откликнется, "
                  "ответ придёт сюда. Пока ждёшь, можешь поддержать другого человека.",
                  READ + withdraw_key(sid), sid=sid)
        self.match()

    def waiting(self, uid):
        return self.one("""SELECT 1 FROM invitations i JOIN stories s ON s.id=i.sid
            WHERE i.reader=? AND i.state='waiting' AND s.state='open' AND s.deadline>?""", uid, self.now())

    def read(self, uid, wait):
        if self.waiting(uid):
            return self.send(uid, "Сначала ответь на предыдущую историю или пропусти её.")
        if self.one("SELECT 1 FROM ready WHERE uid=? AND until>?", uid, self.now()):
            return self.send(uid, "Жду для тебя одну историю.", CANCEL_WAIT)
        if self.offer(uid):
            return
        if not wait:
            return self.send(uid, "Пока нет историй для тебя. Прислать одну, если появится за сутки? "
                             "А пока можно попробовать на примере.",
                             [[button("Да, пришли одну", "wait")],
                              [button("Попробовать на примере", "example")]])
        self.sql("INSERT OR REPLACE INTO ready VALUES(?,?)", uid, self.now() + DAY)
        self.send(uid, "Пришлю одну историю, если она появится в течение суток.", CANCEL_WAIT)

    def offer(self, uid):
        story = self.one("""SELECT s.* FROM stories s JOIN reach r ON s.id=r.sid
            WHERE s.state='open' AND s.deadline>? AND s.author<>? AND r.offers<3 AND r.next_at<=?
            AND NOT EXISTS (SELECT 1 FROM invitations WHERE sid=s.id AND reader=?)
            ORDER BY r.offers,s.created,s.id LIMIT 1""", self.now(), uid, self.now(), uid)
        if not story:
            return False
        self.sql("DELETE FROM ready WHERE uid=?", uid)
        self.sql("UPDATE reach SET offers=offers+1,next_at=? WHERE sid=?", self.now()+300, story["id"])
        self.invite(story, [(uid, "")])
        return True

    def match(self):
        self.sql("DELETE FROM ready WHERE until<=?", self.now())
        for uid, in self.sql("""SELECT r.uid FROM ready r JOIN users u ON u.uid=r.uid
                                WHERE u.active=1 ORDER BY r.until,r.uid""").fetchall():
            self.offer(uid)

    @classmethod
    def invitation_keys(cls, sid, quick_only):
        return ([[button(phrase, f"{name}:{sid}")] for name, phrase in cls.quick.items()] +
                [[button("Пропустить", f"skip:{sid}"), button("Пожаловаться", f"report:{sid}")]])

    @staticmethod
    def invitation_text(story, signature):
        return ("История участника\n\n" + story["body"] +
                "\n\nНажми на фразу, и я отправлю её автору без твоего имени.")

    @staticmethod
    def feedback_text(row, feedback):
        return f"Тебе ответили на «{ui.brief(row['body'])}»\n\n{feedback}"

    def acknowledge(self, uid, sid, action):
        notice = "Пропустили. Автор этого не увидит." if action == "skip" else "Спасибо за поддержку! 💛"
        self.send(uid, notice, self.menu(uid), sid=sid)

    def finish(self, sid):
        # All offers stop after the first response. A skip frees the next slot immediately.
        story = self.one("""SELECT s.deadline,r.offers FROM stories s JOIN reach r ON r.sid=s.id
                            WHERE s.id=? AND s.state='open'""", sid)
        if not story:
            return
        answered = self.one("SELECT 1 FROM invitations WHERE sid=? AND state='answered'", sid)
        waiting = self.one("SELECT 1 FROM invitations WHERE sid=? AND state='waiting'", sid)
        if story["deadline"] <= self.now() or answered or (story["offers"] >= 3 and not waiting):
            self.close_story(sid)
        elif not waiting:
            self.sql("UPDATE reach SET next_at=0 WHERE sid=?", sid)

    def close_story(self, sid):
        self.sql("UPDATE stories SET state='closed' WHERE id=?", sid)
        self.sql("DELETE FROM outbox WHERE sid=? AND kind='invite'", sid)
        self.sql("UPDATE invitations SET state='skipped' WHERE sid=? AND state='waiting'", sid)

    def remove(self, uid, sid, report):
        if report:
            row = self.one("""SELECT 1 FROM invitations WHERE sid=? AND reader=?""", sid, uid)
            if not row:
                return self.send(uid, ui.NOTICES["unavailable"])
            self.sql("UPDATE reach SET reported=coalesce(reported,?) WHERE sid=?", self.now(), sid)
            notice = "Жалоба записана. Новым читателям эту историю больше не покажу."
        else:
            if not self.one("SELECT 1 FROM stories WHERE id=? AND author=? AND state='open'", sid, uid):
                return self.send(uid, ui.NOTICES["unavailable"])
            notice = "Показ остановлен. Уже доставленные сообщения останутся в чатах."
        self.close_story(sid)
        self.send(uid, notice, self.menu(uid))

    def mine(self, uid):
        if not self.one("SELECT 1 FROM users WHERE uid=?", uid):
            return self.send(uid, "Чтобы начать, нажми /start.")
        story = self.one("""SELECT s.*,r.first_invite FROM stories s JOIN reach r ON s.id=r.sid
                       WHERE s.author=? ORDER BY s.id DESC LIMIT 1""", uid)
        if not story:
            return self.send(uid, "Историй пока нет. Напиши свою прямо сюда.", HOME)
        sid = story["id"]
        reply = self.one("SELECT feedback FROM invitations WHERE sid=? AND state='answered'", sid)
        if reply:
            return self.send(uid, self.feedback_text(story, reply[0]), READ if self.remaining(uid) else HOME,
                             sid=sid, kind="history")
        if story["state"] == "open":
            status = "История отправлена. Жду отклика." if story["first_invite"] else "Пока ищу читателя."
            return self.send(uid, status, READ + withdraw_key(sid), sid=sid)
        self.send(uid, "Показ завершён. Ответов нет.", READ if self.remaining(uid) else HOME)

    def pause(self, uid):
        self.sql("DELETE FROM ready WHERE uid=?", uid)
        super().pause(uid)

    def delivered(self, item):
        if item["kind"] == "invite":
            self.sql("UPDATE reach SET first_invite=coalesce(first_invite,?) WHERE sid=?", self.now(), item["sid"])
        elif item["kind"] == "instant":
            self.sql("UPDATE reach SET first_reply=? WHERE sid=?", self.now(), item["sid"])

    def tick(self):
        super().tick()
        with self.db:
            self.sql("BEGIN IMMEDIATE")
            self.match()
