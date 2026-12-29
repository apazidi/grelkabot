"""Telegram-shaped local clients. No token or network."""
from bot import Bot


class Chat:
    def __init__(self, path, *, bot_class=Bot, **options):
        self.bot_class = bot_class
        self.path = path
        self.opts = options
        self.time = 1800000000
        self.events = []
        self.update_id = 0
        self.restart()

    def restart(self):
        if hasattr(self, 'bot'):
            self.bot.close()
        self.bot = self.bot_class(self.path, now=lambda: self.time, **self.opts)

    def api(self, method, **args):
        self.events.append((method, args))
        return {"message_id": len(self.events)} if method == "sendMessage" else True

    def post(self, uid, text=None, data=None):
        self.update_id += 1
        msg = {"chat": {"id": uid, "type": "private"}, "message_id": self.update_id}
        user = {"id": uid, "first_name": "Name" + str(uid), "username": "user" + str(uid)}
        up = {"update_id": self.update_id}
        if data is None:
            up["message"] = {**msg, "from": user, "text": text}
        else:
            up["callback_query"] = {"id": str(self.update_id), "from": user,
                                    "message": msg, "data": data}
        self.bot.handle(up)
        self.flush()
        return up

    def flush(self):
        self.bot.tick()
        self.bot.flush(self.api)

    def messages(self, uid):
        return [p for m, p in self.events if m == "sendMessage" and p["chat_id"] == uid]

    def button(self, uid, word, contains=""):
        for msg in reversed(self.messages(uid)):
            if contains in msg["text"]:
                for row in msg.get("reply_markup", {}).get("inline_keyboard", []):
                    for b in row:
                        if word.lower() in b["text"].lower():
                            return b["callback_data"]
        raise AssertionError(f"missing button {word} for {uid}")

    def share(self, uid, story):
        self.post(uid, "/share")
        self.post(uid, story)
        self.post(uid, data=self.button(uid, "отправить", story))
