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
        for state in ("writing", "preview"):
            self.assertEqual(dialog.route(state, True, "", callback="write:2"), ("write", 2))
        self.assertEqual(dialog.route("reply:1", True, "", callback="write:2").name, "busy")
        for state, result in (("preview", "resume_draft"), ("reply:1", "busy")):
            self.assertEqual(dialog.route(state, True, "/share").name, result)
            self.assertEqual(dialog.route(state, True, "", callback="share").name, result)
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


class DraftAndReply(unittest.TestCase):
    def setUp(self):
        rt.RoundTrip.setUp(self)
        c = self.c
        c.opts.update(mode="instant", window=86400)
        c.restart()
        c.post(1, "/start")
        c.share(1, "Свой черновик")
        c.post(2, "/start")
        c.share(2, "История другого человека")
        self.write = c.button(1, "Написать", "История другого человека")

    def assert_draft(self):
        self.assertEqual(tuple(self.c.bot.one("SELECT stage,body FROM users JOIN stories ON "
                         "author=uid WHERE uid=1 AND state='draft'")), ("preview", "Свой черновик"))
        self.assertNotIn("Свой черновик", str(self.c.messages(2)))

    def test_private_draft_does_not_block_text_reply(self):
        c = self.c
        c.post(1, data=self.write)
        prompt = c.messages(1)[-1]
        self.assertIn("История другого человека", prompt["text"])
        self.assertIn("@user1", prompt["text"])
        self.assertIn("Вернуться к черновику", str(prompt))
        c.restart()
        up = c.post(1, "Я в тебя верю!")
        c.bot.handle(up)
        c.flush()
        self.assertEqual(sum("Я в тебя верю!" in m["text"] for m in c.messages(2)), 1)
        self.assertIn("текстовый ответ к истории №2", c.messages(1)[-1]["text"])
        self.assert_draft()
        c.post(1, data=c.button(1, "мой черновик"))
        self.assertIn("Свой черновик", c.messages(1)[-1]["text"])
        self.assertIn("Отправить", str(c.messages(1)[-1]))

    def test_pending_text_and_start_show_original_draft_with_real_buttons(self):
        c = self.c
        for text in ("Новый текст", "/start", "/share"):
            c.post(1, text)
            self.assert_draft()
            msg = c.messages(1)[-1]
            self.assertIn("Свой черновик", msg["text"])
            self.assertNotIn("Новый текст", msg["text"])
            self.assertIn("send:1", str(msg["reply_markup"]))
            self.assertIn("cancel:1", str(msg["reply_markup"]))

    def test_cancel_reply_and_quick_feedback_are_unambiguous(self):
        c = self.c
        c.post(1, data=self.write)
        c.post(1, "/cancel")
        self.assert_draft()
        self.assertIn("Отправить", str(c.messages(1)[-1]))
        c.post(1, data=c.button(1, "котик"))
        self.assertIn("реакция", c.messages(1)[-1]["text"])
        self.assertIn("Котик", c.messages(1)[-1]["text"])
        self.assert_draft()

    def test_no_cross_send_before_prompt_or_after_expiry(self):
        from unittest.mock import patch
        c = self.c
        with patch.object(c, "flush"):
            c.post(1, data=self.write)
            c.post(1, "Это моё личное")
        c.restart()
        c.flush()
        self.assert_draft()
        self.assertNotIn("Это моё личное", str(c.messages(2)))
        self.assertIsNone(c.bot.one("SELECT 1 FROM invitations WHERE feedback IS NOT NULL"))
        c.post(1, data=self.write)
        with c.bot.db:
            c.bot.sql("UPDATE stories SET deadline=? WHERE id=2", c.time)
        c.flush()
        self.assert_draft()
        c.post(1, "Сообщение после закрытия")
        self.assertNotIn("Сообщение после закрытия", str(c.messages(2)))
