"""Offline launch drill. Temporary files only. No Telegram credentials or network."""
from contextlib import closing
import math
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pilot import Pilot
from simulation import Chat
import worker


def offers(path, size, *, pilot):
    # Same audience and ten authors. In the trial ten other people request exactly one story.
    options = dict(bot_class=Pilot, allowed=range(1, size+1)) if pilot else {}
    chat = Chat(path, **options)
    with closing(chat.bot) as bot:
        for uid in range(1, size+1):
            chat.post(uid, "/start")
        for uid in range(1, 11):
            if pilot:
                chat.post(uid, "История")
                chat.post(uid, data=chat.button(uid, "Отправить"))
            else:
                chat.share(uid, "История")
        before = bot.one("SELECT count(*) FROM invitations")[0]
        if pilot:
            for uid in range(11, 21):
                chat.post(uid, "/read")
        return before, bot.one("SELECT count(*) FROM invitations")[0]


def burst(root, size, latency):
    # Model a single polling worker. Artificial synchronous API latency, no rate limits,
    # CPU cost or faults. All /start requests arrive simultaneously at the start of a minute.
    events = [{"update_id": uid, "message": {"from": {"id": uid}, "text": "/start",
               "chat": {"id": uid, "type": "private"}}} for uid in range(1, size+1)]
    now = 0.0
    received = {}

    def api(method, **args):
        nonlocal now
        now += latency
        if method == "getUpdates":
            events[:] = [e for e in events if e["update_id"] >= args["offset"]]
            batch = events[:args["limit"]]
            if not batch:
                now += args["timeout"]
            return batch
        if method != "sendMessage" or args["chat_id"] in received:
            raise AssertionError("unexpected method or duplicate")
        received[args["chat_id"]] = now
        if len(received) == size:
            (root / "paused").touch()
        return True

    path = root / "burst.db"
    with patch.object(worker, "ROOT", root), patch.object(worker.time, "monotonic", lambda: now):
        for minute in range(10):
            now = max(now, minute * 60)
            with closing(Pilot(path, allowed=range(1, size+1), now=lambda: 1800000000+now)) as bot:
                worker.loop(bot, api)
            if len(received) == size:
                return sorted(received.values())[math.ceil(.95*size)-1], max(received.values())
    raise AssertionError("undelivered greetings")


if __name__ == "__main__":
    print("10 authors / trial readers explicitly request 1 each / API latency 200 ms")
    print("users   classic   trial-before   trial-after   /start p95   last")
    for size in (20, 50, 100, 300):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            _, classic = offers(root/"classic.db", size, pilot=False)
            before, after = offers(root/"pilot.db", size, pilot=True)
            assert (classic, before, after) == (100, 0, 10)
            p95, last = burst(root, size, .2)
            print(f"{size:5} {classic:9} {before:14} {after:13} {p95:12.1f} {last:6.1f}")
