import unittest

import dialog
import presentation as ui
from tests import test_roundtrip as rt


class Routing(unittest.TestCase):
    def test_legacy_and_current_confirmation_buttons(self):
        for active in (True, False):
            self.assertEqual(dialog.route("delete", active, "", callback="cancel").name, "keep")
            self.assertEqual(dialog.route("delete", active, "", callback="erase").name, "erase")
            self.assertEqual(dialog.route("delete:12", active, "/cancel").name, "cancel_input")
            self.assertEqual(dialog.route("delete:12", active, "", callback="erase:12").name, "erase")
            for old in ("erase", "cancel", "erase:11", "keep:11"):
                self.assertEqual(dialog.route("delete:12", active, "", callback=old).name,
                                 "stale_confirmation")
        self.assertEqual(dialog.route("", False, "", callback="write:1").name, "inactive")

    def test_crossing_inputs_and_addressed_messages(self):
        for state in ("writing", "preview", "reply:1"):
            self.assertEqual(dialog.route(state, True, "", callback="write:2").name, "busy")
        for state in ("preview", "reply:1"):
            self.assertEqual(dialog.route(state, True, "/share").name, "busy")
            self.assertEqual(dialog.route(state, True, "", callback="share").name, "busy")
        self.assertEqual(dialog.route("reply:1", True, "x", explicit_reply=True).name, "reset_reply")
        self.assertEqual(dialog.route("reply:1", True, "x"), ("text", 1))
        self.assertEqual(dialog.route("reply:1", True, "", callback="cat:2"), ("cat", 2))
        self.assertEqual(dialog.route("writing", True, "x").name, "draft")
        self.assertEqual(dialog.route("preview", True, "x").name, "pending_draft")
        self.assertEqual(dialog.route("preview", True, "", callback="cancel:123"), ("cancel", 123))

    def test_keyboards_keep_story_ids_and_hide_unavailable_actions(self):
        def names(keys):
            return [b["callback_data"] for row in keys for b in row]
        self.assertEqual(names(ui.preview(5, "test", True)[1]),
                         ["send:5", "safe:5", "extra:5", "cancel:5"])
        self.assertNotIn("extra:5", names(ui.preview(5, "test", False)[1]))
        self.assertEqual(names(ui.invitation_keys(9, False)),
                         ["sun:9", "cat:9", "yay:9", "write:9", "skip:9"])
        self.assertNotIn("write:9", names(ui.invitation_keys(9, True)))
        story = {"id": 9, "mode": "batch", "body": "test", "state": "closed"}
        self.assertNotIn("@name", ui.render(story, [("ответ", "@name")]))


class CrossingDialogs(unittest.TestCase):
    setUp = rt.RoundTrip.setUp
    start = rt.RoundTrip.start

    def test_pending_preview_survives_unrelated_invitation(self):
        self.start(2)
        c = self.c
        c.post(1, "/share")
        c.post(1, "Свой черновик")
        publish = c.button(1, "отправить")
        c.share(2, "Чужая история")
        c.post(1, data=c.button(1, "написать"))
        c.post(1, data="share")
        c.post(1, data=c.button(1, "котик"))
        c.restart()
        c.post(1, data=publish)
        self.assertIn("Свой черновик", c.messages(2)[-1]["text"])
        self.assertEqual(c.bot.one("SELECT count(*) FROM stories")[0], 2)

    def test_old_confirmation_cannot_delete_during_new_request(self):
        self.start(1)
        c = self.c
        c.post(1, "/stop")
        c.post(1, "/delete")
        old = c.button(1, "удалить")
        c.post(1, "/cancel")
        c.post(1, "/delete")
        new = c.button(1, "удалить")
        c.restart()
        c.post(1, data=old)
        self.assertEqual(c.bot.one("SELECT active FROM users WHERE uid=1")[0], 0)
        c.post(1, data=new)
        self.assertFalse(c.bot.one("SELECT 1 FROM users WHERE uid=1"))
