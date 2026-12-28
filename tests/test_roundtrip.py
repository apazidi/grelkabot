"""Tests exercise Telegram-shaped messages, callback buttons and the delivery queue."""
import tempfile
import unittest
from pathlib import Path

from simulation import Chat


class RoundTrip(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.c = Chat(Path(tmp.name) / "test.db", window=60, cooldown=20, mode="batch")
        self.addCleanup(lambda: self.c.bot.close())

    def start(self, n):
        for uid in range(1, n + 1):
            self.c.post(uid, "/start")
        self.c.events.clear()

    def test_2025_regression_feedback_reaches_only_the_author(self):
        c = self.c
        self.start(3)
        c.share(1, "Провёл первый воркшоп!")
        action = c.button(2, "написать", "воркшоп")
        c.post(2, data=action)
        line = "Здорово, что ты решился. Поздравляю!"
        c.post(2, line)
        self.assertFalse(any(line in m["text"] for m in c.messages(1)))
        c.restart()
        last = c.post(3, data=c.button(3, "котик", "воркшоп"))
        c.bot.handle(last)  # repeated Telegram update
        c.flush()
        batches = [m for m in c.messages(1) if line in m["text"]]
        self.assertEqual(len(batches), 1)
        self.assertIn("🐱", batches[0]["text"])
        self.assertIn("воркшоп", batches[0]["text"])
        self.assertNotIn("Name2", batches[0]["text"])
        self.assertNotIn("user3", batches[0]["text"])
        self.assertFalse(any(line in m["text"] for m in c.messages(3)))
        c.post(1, "/myfeedback")
        self.assertIn(line, c.messages(1)[-1]["text"])

    def test_ten_distinct_non_authors_and_timeout(self):
        self.start(15)
        c = self.c
        c.share(1, "Разобрался с очередью")
        readers = [u for u in range(1, 16) if any("очередью" in m["text"]
                   and "написать" in str(m.get("reply_markup")).lower() for m in c.messages(u))]
        self.assertEqual(len(readers), 10)
        self.assertNotIn(1, readers)
        button = c.button(readers[0], "лучик", "очередью")
        outsider = next(u for u in range(2, 16) if u not in readers)
        c.post(outsider, data=button)
        c.post(1, data=button)
        c.post(readers[0], data=button)
        c.post(readers[0], data=button)
        c.time += 61
        c.flush()
        c.post(readers[1], data=button)
        c.flush()
        self.assertEqual(sum(p["text"].count("☀️") for p in c.messages(1)), 1)
