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



def journey(root, interval, latency=.2):
    """100 starts, 20 authors, 20 readers, 60 curious visitors. All times in seconds."""
    import heapq
    from itertools import count

    now = 0.0
    pending, updates, starts, replies = [], [], {}, set()
    sequence = count(1)
    arrival = {uid: (uid - 1) * interval for uid in range(1, 101)}
    for uid, when in arrival.items():
        heapq.heappush(pending, (when, uid, "/start"))

    def poll(offset, timeout, limit):
        nonlocal now
        updates[:] = [event for event in updates if event["update_id"] >= offset]
        if not updates:
            now = min(now + timeout, max(now, pending[0][0])) if pending else now + timeout
        while pending and pending[0][0] <= now:
            _, uid, value = heapq.heappop(pending)
            number = next(sequence)
            msg = {"chat": {"type": "private", "id": uid}, "message_id": number}
            if value.startswith("p."):
                event = {"callback_query": {"id": str(number), "from": {"id": uid},
                         "message": msg, "data": value}}
            else:
                event = {"message": {**msg, "from": {"id": uid}, "text": value}}
            updates.append({"update_id": number, **event})
        return updates[:limit]

    def api(method, **args):
        nonlocal now
        now += latency
        if method == "getUpdates":
            return poll(args["offset"], args["timeout"], args["limit"])
        if method == "answerCallbackQuery":
            return True
        uid = args["chat_id"]
        keys = [b["callback_data"] for row in args.get("reply_markup", {}).get("inline_keyboard", [])
                for b in row]
        if uid not in starts:
            assert "p.share" in keys and "p.read" in keys
            starts[uid] = now - arrival[uid]
            if uid % 5 == 1:
                heapq.heappush(pending, (now+4, uid, f"Моя история {uid}"))
            elif uid % 5 == 2:
                heapq.heappush(pending, (now+2, uid, "p.read"))
        elif args["text"].startswith("Тебе ответили"):
            assert uid % 5 == 1 and uid not in replies and f"«Моя история {uid}»" in args["text"]
            replies.add(uid)
        else:
            for key in keys:
                if key.startswith(("p.send:", "p.sun:")) or key == "p.wait":
                    heapq.heappush(pending, (now+2, uid, key))
                    break
        return True

    path = root/"journey.db"
    with patch.object(worker, "ROOT", root), patch.object(worker.time, "monotonic", lambda: now):
        for minute in range(20):
            now = max(now, minute * 60)
            with closing(Pilot(path, allowed=(), open_access=True, now=lambda: 1800000000+now)) as bot:
                worker.loop(bot, api)
                if len(starts) == 100 and len(replies) == 20 and not pending and not bot.one("SELECT 1 FROM outbox"):
                    assert bot.one("SELECT count(*) FROM invitations")[0] == 20
                    return sorted(starts.values())[94], max(starts.values()), len(replies)
    raise AssertionError("journey did not finish")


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

    for interval in (6, 0):
        with tempfile.TemporaryDirectory() as directory:
            p95, last, replies = journey(Path(directory), interval)
            print(f"100 visitors every {interval}s, greetings p95 {p95:.1f}s, last {last:.1f}s, "
                  f"{replies}/20 replies, outbox empty")
