import json
import os
import tempfile
import unittest
from io import BytesIO
from unittest.mock import patch

import webhook


@unittest.skipUnless(os.name == "posix", "Linux/Unix webhook")
class Webhook(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, {"WEBHOOK_SECRET": "A"*40, "BOT_TOKEN":"9999:test",
                        "GRELKA_DATA_DIR":tmp.name, "DELIVERY_MODE":"instant", "ALLOWED_IDS":""})
        env.start()
        self.addCleanup(env.stop)
        self.events = []
        def capture(method, **args):
            self.events.append((method, args))
            return True
        mock = patch("webhook.Telegram", return_value=capture)
        mock.start()
        self.addCleanup(mock.stop)

    def post(self, doc, key="A"*40, method="POST"):
        body = json.dumps(doc).encode()
        status = []
        webhook.application({"wsgi.input":BytesIO(body), "CONTENT_LENGTH":str(len(body)),
                            "REQUEST_METHOD":method, "HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN":key},
                            lambda s,h:status.append(s))
        return int(status[0][:3])

    def test_webhook_validation(self):
        self.assertEqual(self.post({}, method="GET"),405)
        self.assertEqual(self.post({}, key=""),403)
        self.assertEqual(self.post({}, key="B"*40),403)
        self.assertEqual(self.post({}),400)
        self.assertFalse(self.events)

    def test_new_connection_each_request(self):
        def event(n, uid, text, button=False):
            msg = {"chat":{"id":uid,"type":"private"},"from":{"id":uid,"first_name":f"Имя{uid}"},
                   "message_id":n,"text":text}
            payload = {"callback_query":{"message":msg,"id":"c","from":msg["from"],"data":text}} if button else {"message":msg}
            self.assertEqual(self.post({"update_id":n, **payload}), 200)
        event(1,1,"/start")
        event(2,2,"/start")
        event(3,1,"/share")
        event(4,1,"Мне нужен лучик")
        event(5,1,"send:1",True)
        event(6,2,"sun:1",True)
        event(6,2,"sun:1",True)
        matches = [p for m,p in self.events if p.get("chat_id")==1 and "Лови лучик" in p["text"]]
        self.assertEqual(len(matches),1)
        self.assertIn("Имя2",matches[0]["text"])

    def test_other_webhook_never_overwritten(self):
        with patch.dict(os.environ, {"WEBHOOK_URL":"https://example.org/bot"}), patch("webhook.Telegram") as api:
            api.return_value.return_value={"url":"https://example.org/existing"}
            with self.assertRaises(ValueError):
                webhook.enable()
            self.assertEqual(api.return_value.call_count, 1)
