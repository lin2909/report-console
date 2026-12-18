# db.py — 新闻存档库（SQLite），供 archive-news.ps1 / report-news.ps1 调用
# 用法:
#   python db.py init
#   python db.py add  <items.json>      # [{id,title,source,section,url,digest,first_seen}]
#   python db.py pending <hours> <limit>
#   python db.py annotate <json>        # [{id,event,dir,sectors,stocks,confidence,reason}]
#   python db.py stats

import sys, os, json, sqlite3, datetime
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

BASE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(BASE, "..", "..", "data", "news.db")
os.makedirs(os.path.dirname(DB), exist_ok=True)


def conn():
    c = sqlite3.connect(DB, timeout=30)
    c.execute("PRAGMA journal_mode=WAL")
    return c


def init():
    c = conn()
    c.execute("""
    CREATE TABLE IF NOT EXISTS news (
        id TEXT PRIMARY KEY,
        title TEXT NOT NULL,
        source TEXT,
        section TEXT,
        url TEXT,
        digest TEXT,
        first_seen TEXT,
        last_seen TEXT,
        annotated INTEGER DEFAULT 0,
        event TEXT,
        dir TEXT,
        sectors TEXT,
        stocks TEXT,
        confidence REAL,
        reason TEXT,
        annotated_at TEXT
    )""")
    c.execute("CREATE INDEX IF NOT EXISTS idx_last ON news(last_seen)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_anno ON news(annotated)")
    c.commit()
    c.close()


def add(path):
    items = json.load(open(path, encoding="utf-8-sig"))
    c = conn()
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    ins = 0
    upd = 0
    for it in items:
        cur = c.execute("SELECT id FROM news WHERE id=?", (it["id"],))
        if cur.fetchone():
            c.execute("UPDATE news SET last_seen=? WHERE id=?", (now, it["id"]))
            upd += 1
        else:
            c.execute(
                "INSERT INTO news(id,title,source,section,url,digest,first_seen,last_seen) VALUES(?,?,?,?,?,?,?,?)",
                (it["id"], it["title"], it.get("source"), it.get("section"), it.get("url"), it.get("digest"), now, now),
            )
            ins += 1
    c.commit()
    c.close()
    print(json.dumps({"inserted": ins, "updated": upd}, ensure_ascii=False))


def pending(hours, limit):
    c = conn()
    since = (datetime.datetime.now() - datetime.timedelta(hours=float(hours))).strftime("%Y-%m-%d %H:%M:%S")
    rows = c.execute(
        "SELECT id,title,source,section,url FROM news WHERE annotated=0 AND last_seen>=? ORDER BY first_seen ASC LIMIT ?",
        (since, int(limit)),
    ).fetchall()
    c.close()
    out = [{"id": r[0], "title": r[1], "source": r[2], "section": r[3], "url": r[4]} for r in rows]
    print(json.dumps(out, ensure_ascii=False))


def annotate(path):
    items = json.load(open(path, encoding="utf-8-sig"))
    c = conn()
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    n = 0
    for it in items:
        c.execute(
            "UPDATE news SET annotated=1, event=?, dir=?, sectors=?, stocks=?, confidence=?, reason=?, annotated_at=? WHERE id=?",
            (it.get("event"), it.get("dir"), it.get("sectors"), it.get("stocks"),
             it.get("confidence"), it.get("reason"), now, it["id"]),
        )
        n += 1
    c.commit()
    c.close()
    print(json.dumps({"annotated": n}, ensure_ascii=False))



def recent(hours, minconf):
    c = conn()
    since = (datetime.datetime.now() - datetime.timedelta(hours=float(hours))).strftime("%Y-%m-%d %H:%M:%S")
    rows = c.execute(
        "SELECT id,title,source,section,url,event,dir,sectors,stocks,confidence,reason FROM news "
        "WHERE annotated=1 AND annotated_at>=? AND confidence>=? ORDER BY confidence DESC, annotated_at DESC LIMIT 300",
        (since, float(minconf)),
    ).fetchall()
    c.close()
    out = [{"id": r[0], "title": r[1], "source": r[2], "section": r[3], "url": r[4], "event": r[5],
            "dir": r[6], "sectors": r[7], "stocks": r[8], "confidence": r[9], "reason": r[10]} for r in rows]
    print(json.dumps(out, ensure_ascii=False))

def stats():
    c = conn()
    total = c.execute("SELECT COUNT(*) FROM news").fetchone()[0]
    today = datetime.date.today().strftime("%Y-%m-%d")
    today_n = c.execute("SELECT COUNT(*) FROM news WHERE first_seen LIKE ?", (today + "%",)).fetchone()[0]
    pend = c.execute("SELECT COUNT(*) FROM news WHERE annotated=0").fetchone()[0]
    c.close()
    print(json.dumps({"total": total, "today_new": today_n, "pending": pend}, ensure_ascii=False))


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "stats"
    if cmd == "init":
        init(); print("ok")
    elif cmd == "add":
        init(); add(sys.argv[2])
    elif cmd == "pending":
        init(); pending(sys.argv[2] if len(sys.argv) > 2 else 12, sys.argv[3] if len(sys.argv) > 3 else 300)
    elif cmd == "recent":
        init(); recent(sys.argv[2] if len(sys.argv) > 2 else 24, sys.argv[3] if len(sys.argv) > 3 else 0.4)
    elif cmd == "annotate":
        annotate(sys.argv[2])
    else:
        init(); stats()
