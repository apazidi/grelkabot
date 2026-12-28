"""Compatibility with unversioned main, including in-flight work."""
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import database
from bot import Bot


class Migration(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "old.db"

    def old_database(self):
        db = sqlite3.connect(self.path)
        try:
            db.executescript(database.BASE_SCHEMA)
            with db:
                db.executemany("INSERT INTO users VALUES(?,1,?,?,NULL,100)",
                               [(1, "", "a"), (2, "", "b"), (3, "reply:1", "c")])
                db.execute("INSERT INTO stories VALUES(1,1,'Story',100,500,'open',0,'instant',400)")
                db.execute("INSERT INTO invitations VALUES(1,2,'answered','b','Good!',150)")
                db.execute("INSERT INTO invitations VALUES(1,3,'waiting','c',NULL,NULL)")
                db.execute("INSERT INTO received VALUES(9,125)")
                db.execute("INSERT INTO outbox VALUES(1,1,1,2,'instant','sendMessage',?,220,2)",
                           (json.dumps(dict(chat_id=1, text="Good!")),))
                db.execute("INSERT INTO outbox VALUES(2,3,1,NULL,'invite','sendMessage',?,200,1)",
                           (json.dumps(dict(chat_id=3, text="На ответ есть 24 ч.")),))
        finally:
            db.close()

    def test_main_upgrade_and_reopen(self):
        self.old_database()
        for _ in range(2):
            b = Bot(self.path, now=lambda: 200)
            try:
                self.assertEqual(b.one("PRAGMA user_version")[0], 1)
                self.assertTrue(b.one("SELECT 1 FROM sqlite_master WHERE name='queue_chat'"))
                self.assertEqual(b.one("SELECT count(*) FROM users")[0], 3)
                self.assertEqual(b.one("SELECT stage FROM users WHERE uid=3")[0], "reply:1")
                self.assertEqual(tuple(b.one("SELECT body,state,deadline,extra_at FROM stories")),
                                 ("Story", "open", 500, None))
                self.assertEqual(b.one("SELECT feedback FROM invitations WHERE reader=2")[0], "Good!")
                b.handle({"update_id": 9, "message": {"text": "/stop", "from": {"id": 3},
                          "chat": {"id": 3, "type": "private"}}})
                self.assertEqual(tuple(b.one("SELECT * FROM received")), (9, 125))
                self.assertEqual(b.one("SELECT active FROM users WHERE uid=3")[0], 1)
                self.assertEqual([tuple(r) for r in b.sql("SELECT due, attempts FROM outbox ORDER BY id")],
                                 [(220, 2), (200, 1)])
                self.assertIsNone(b.one("PRAGMA foreign_key_check"))
            finally:
                b.close()
        b = Bot(self.path, now=lambda: 225)
        self.addCleanup(b.close)
        sent = []
        b.flush(lambda method, **p: sent.append(p))
        self.assertEqual([p["chat_id"] for p in sent], [1, 3])
        self.assertIn("UTC", sent[1]["text"])
        self.assertNotIn("24 ч", sent[1]["text"])

    def test_migration_failure_rolls_back_schema_and_data(self):
        self.old_database()
        upgrade = database._upgrade_unversioned
        def interrupted(db):
            upgrade(db)
            raise sqlite3.OperationalError("simulated interruption")
        with patch.object(database, "_upgrade_unversioned", interrupted), \
                self.assertRaises(sqlite3.OperationalError):
            Bot(self.path)
        db = sqlite3.connect(self.path)
        self.addCleanup(db.close)
        self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 0)
        self.assertEqual(db.execute("SELECT extra_at FROM stories").fetchone()[0], 400)
        self.assertIsNone(db.execute("SELECT 1 FROM sqlite_master WHERE name='queue_chat'").fetchone())

    def test_newer_or_unrelated_schema_is_not_overwritten(self):
        db = sqlite3.connect(self.path)
        self.addCleanup(db.close)
        db.execute("CREATE TABLE other(id INTEGER)")
        with self.assertRaisesRegex(ValueError, "Неизвестная схема"):
            Bot(self.path)
        db.execute("PRAGMA user_version=99")
        with self.assertRaisesRegex(ValueError, "99"):
            Bot(self.path)
        self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 99)
        self.assertEqual(db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall(),
                         [("other",)])
