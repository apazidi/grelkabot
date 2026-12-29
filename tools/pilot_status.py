"""Aggregate a short trial, without copying texts, user IDs or credentials."""
from contextlib import closing
from pathlib import Path
import json
import sqlite3
import sys
import time


def snapshot(path, now):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        if not db.execute("SELECT 1 FROM meta WHERE name='pilot'").fetchone():
            raise ValueError("Только для отдельной базы пилота.")
        totals = dict(db.execute("""SELECT count(*) AS published,
            count(first_invite) AS accepted_by_telegram_for_reader,
            count(first_reply) AS accepted_by_telegram_for_author,
            count(reported) AS reports,
            count(CASE WHEN s.created<=:cut THEN 1 END) AS observed_15m,
            count(CASE WHEN s.created<=:cut AND first_reply<=s.created+900 THEN 1 END) AS replied_in_15m
            FROM stories s JOIN reach r ON r.sid=s.id""", {"cut": now-900}).fetchone())
        totals.update(db.execute("""SELECT count(*) AS pending,
            coalesce(max(0,:now-min(due)),0) AS oldest_overdue_seconds,
            count(CASE WHEN attempts>0 THEN 1 END) AS retries FROM outbox""", {"now": now}).fetchone())
        totals.update(db.execute("""SELECT
            (SELECT count(*) FROM users) AS profiles,
            (SELECT count(*) FROM stories WHERE state='draft') AS drafts,
            (SELECT count(DISTINCT author) FROM stories WHERE state<>'draft') AS authors,
            (SELECT count(DISTINCT reader) FROM invitations WHERE state='answered') AS respondents
            """).fetchone())
        totals["volunteers_waiting"] = db.execute("SELECT count(*) FROM ready WHERE until>?", (now,)).fetchone()[0]
        return totals


if __name__ == "__main__":
    root = Path(sys.argv[1]) if len(sys.argv) == 2 else Path("data")
    matches = list(root.glob("*.pilot.sqlite3"))
    if len(matches) != 1:
        sys.exit("Укажи каталог с одной базой пилота.")
    print(json.dumps(snapshot(matches[0], int(time.time())), indent=2))
