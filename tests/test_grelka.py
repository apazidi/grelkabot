import unittest
from tests import test_roundtrip as rt


class Grelka(unittest.TestCase):
    setUp = rt.RoundTrip.setUp
    start = rt.RoundTrip.start

    def setUp(self):
        rt.RoundTrip.setUp(self)
        self.c.opts["mode"] = "instant"
        self.c.restart()

    def test_real_april_flow(self):
        self.start(3)
        c = self.c
        c.share(1, "Очень устал. Можно обнять?")
        invitation = c.messages(2)[-1]["text"]
        self.assertNotIn("user1", invitation)
        self.assertNotIn("Name1", invitation)
        self.assertIn("@user2", invitation)
        c.post(2, data=c.button(2, "написать"))
        self.assertIn("@user2", c.messages(2)[-1]["text"])
        c.post(2, "Обнимаю тебя!")
        self.assertIn("Обнимаю тебя", c.messages(1)[-1]["text"])
        self.assertIn("@user2", c.messages(1)[-1]["text"])
        c.post(1, "/myfeedback")
        self.assertIn("Обнимаю тебя", c.messages(1)[-1]["text"])
        self.assertNotIn("Обнимаю тебя", str(c.messages(3)))
        c.events.clear()
        c.restart()
        cb = c.post(3, data="sun:1")
        c.bot.handle(cb)
        c.post(3, data="sun:1")
        c.time += 100
        c.flush()
        self.assertEqual(len(c.messages(1)), 1)
        self.assertIn("@user3", c.messages(1)[0]["text"])
        self.assertNotIn("@user2", c.messages(1)[0]["text"])

    def test_no_username_and_first_name_only(self):
        self.start(1)
        c = self.c
        c.bot.handle({"update_id":80,"message":{"from":{"id":2, "first_name":"Анна","last_name":"Тестова"},
                      "chat":{"id":2,"type":"private"},"text":"/start"}})
        c.flush()
        c.share(1,"Моя новость")
        self.assertIn("Анна",c.messages(2)[-1]["text"])
        c.post(2,data=c.button(2,"котик"))
        self.assertIn("Анна",c.messages(1)[-1]["text"])
        self.assertNotIn("Тестова", str(c.messages(1)))

    def test_extra_wave_once_and_only_with_author_consent(self):
        c = self.c
        c.opts["window"] = 600
        c.restart()
        self.start(23)
        c.post(1, "/share")
        c.post(1, "Просто нужен совет")
        c.post(1, data=c.button(1, "ещё 10"))
        def readers():
            return [uid for uid in range(2,24) for p in c.messages(uid) if "нужен совет" in p["text"]]
        first = readers()
        self.assertEqual(len(first), 10)
        c.time += 299
        c.flush()
        self.assertEqual(first, readers())
        c.restart()
        c.time += 1
        c.flush()
        c.flush()
        self.assertEqual(len(readers()), 20)
        self.assertEqual(len(set(readers())), 20)
        c.share(2, "Без продолжения")
        c.time += 301
        c.flush()
        self.assertEqual(sum("Без продолжения" in p["text"] for m,p in c.events
                             if m == "sendMessage" and p["chat_id"] != 2), 10)

    def test_no_extra_after_feedback(self):
        c = self.c
        c.opts["window"] = 600
        c.restart()
        self.start(16)
        c.post(1, "/share")
        c.post(1, "Пожелайте удачи")
        c.post(1, data=c.button(1, "ещё 10"))
        uid = c.bot.one("SELECT reader FROM invitations LIMIT 1")[0]
        c.post(uid, data=c.button(uid,"лучик"))
        c.time += 301
        c.flush()
        self.assertEqual(c.bot.one("SELECT count(*) FROM invitations")[0],10)
