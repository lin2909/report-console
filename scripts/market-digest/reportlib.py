# reportlib.py — market-digest 的跨平台公共库（Termux / Linux / Windows 通用）
# 替代 market-digest.ps1 里的 curl/PowerShell 文本处理，逻辑与 PS 版保持一致。

import csv
import datetime
import hashlib
import html
import json
import os
import re
import smtplib
import sqlite3
import subprocess
import sys
import unicodedata
import xml.etree.ElementTree as ET
from email.message import EmailMessage
from urllib.parse import urljoin

import requests

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")

BASE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(BASE, "..", ".."))
DATA_DIR = os.path.join(ROOT, "data")
LOG_DIR = os.path.join(ROOT, "logs")
REPORT_DIR = os.path.join(LOG_DIR, "reports")
DB_PATH = os.path.join(DATA_DIR, "news.db")
LLM_CFG_PATH = os.path.join(BASE, "llm.json")
MAIL_CFG_PATH = os.path.join(ROOT, "scripts", "news-digest", "mail.json")
SIGNAL_CSV = os.path.join(DATA_DIR, "market-signal.csv")
VALIDATE_SCRIPT = os.path.join(BASE, "validate.py")

SECTIONS = ["时政/民生", "军事", "国际", "科技", "财经", "农业", "医疗", "商品"]
HARD_EVENTS = {"并购", "订单", "业绩", "政策", "监管", "产能"}


# --------------------------------------------------------------------------- #
# 基础工具
# --------------------------------------------------------------------------- #
def load_json(path):
    with open(path, "r", encoding="utf-8-sig") as f:
        return json.load(f)


def write_json(path, obj):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False)


def now_str():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


class Logger:
    def __init__(self, path):
        self.path = path
        os.makedirs(os.path.dirname(path), exist_ok=True)

    def __call__(self, msg, echo=True):
        line = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S") + "  " + str(msg)
        try:
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except Exception:
            pass
        if echo:
            print(msg, flush=True)


# --------------------------------------------------------------------------- #
# 抓取 & 解析
# --------------------------------------------------------------------------- #
def fetch_text(url, timeout=25):
    try:
        r = requests.get(url, headers={"User-Agent": UA}, timeout=timeout)
    except Exception:
        return None
    b = r.content or b""
    if not b:
        return None
    head = b[:2048].decode("ascii", errors="ignore")
    m = re.search(r"""charset\s*=\s*["']?\s*(gb2312|gbk|gb18030)""", head, re.I)
    enc = "gb18030" if m else "utf-8"
    try:
        return b.decode(enc, errors="replace")
    except Exception:
        return None


def parse_eastmoney(txt, limit):
    s = re.sub(r"^\s*var\s+ajaxResult\s*=\s*", "", txt)
    s = re.sub(r";\s*$", "", s)
    try:
        o = json.loads(s)
    except Exception:
        return []
    out = []
    for i in (o.get("LivesList") or [])[:limit]:
        t = str(i.get("title") or "").strip()
        if not t:
            continue
        out.append({"Title": t, "Digest": str(i.get("digest") or ""),
                    "Link": str(i.get("url_w") or "")})
    return out


def parse_sina(txt, limit):
    try:
        o = json.loads(txt)
        lst = o["result"]["data"]["feed"]["list"]
    except Exception:
        return []
    out = []
    for i in (lst or [])[:limit]:
        rt = str(i.get("rich_text") or "")
        if not rt:
            continue
        m = re.match(r"^【([^】]{4,60})】", rt)
        t = m.group(1) if m else rt.split("\n")[0]
        t = t.strip()
        if len(t) < 6:
            continue
        out.append({"Title": t, "Digest": rt,
                    "Link": "https://zhibo.sina.com.cn/finance/7x24"})
    return out


def parse_html(txt, base, pattern, limit, exclude=None):
    out = []
    seen = set()
    for m in re.finditer(r'<a[^>]*href="([^"]+)"[^>]*>([\s\S]{2,120}?)</a>', txt):
        href = m.group(1)
        if pattern and not re.search(pattern, href):
            continue
        t = re.sub(r"<[^>]+>", "", m.group(2))
        t = html.unescape(t).strip()
        t = re.sub(r"\s+", " ", t)
        if len(t) < 8 or len(t) > 60:
            continue
        if exclude and re.search(exclude, t):
            continue
        if t in seen:
            continue
        seen.add(t)
        out.append({"Title": t, "Digest": "", "Link": urljoin(base, href)})
        if len(out) >= limit:
            break
    return out


def _local(tag):
    return tag.rsplit("}", 1)[-1]


def parse_rss(txt, limit):
    s = re.sub(r"^\s*<\?xml[^>]*\?>", "", txt)
    try:
        root = ET.fromstring(s)
    except Exception:
        return []
    items = []
    for el in root.iter():
        if _local(el.tag) == "item":
            items.append(el)
        if len(items) >= limit:
            break
    out = []
    for n in items:
        t = l = d = ""
        for ch in list(n):
            name = _local(ch.tag)
            if name == "title":
                t = "".join(ch.itertext())
            elif name == "link":
                l = "".join(ch.itertext()).strip() if len(ch) == 0 else "".join(ch.itertext()).strip()
            elif name == "description":
                d = "".join(ch.itertext())
        t = html.unescape(t).strip()
        if not t:
            continue
        out.append({"Title": t, "Digest": re.sub(r"<[^>]+>", "", d).strip(), "Link": l})
    return out


def fetch_source_items(s):
    typ = s.get("type") or "html"
    limit = int(s.get("limit") or 10)
    url = s["url"]
    if typ == "eastmoney":
        txt = fetch_text(url)
        return parse_eastmoney(txt, limit) if txt else []
    if typ == "sina":
        txt = fetch_text(url)
        return parse_sina(txt, limit) if txt else []
    if typ == "rss":
        txt = fetch_text(url)
        return parse_rss(txt, limit) if txt else []
    txt = fetch_text(url)
    if not txt:
        return []
    return parse_html(txt, url, s.get("hrefPattern"), limit, s.get("exclude"))


def normalize_title(t):
    return "".join(ch for ch in t if not ch.isspace()
                   and not unicodedata.category(ch).startswith("P"))


def title_hash(t):
    return hashlib.sha1(normalize_title(t).encode("utf-8")).hexdigest()[:16].lower()


def collect_items(cfg, log=print):
    """抓取所有源，按标题去重，匹配影响规则。返回带 Section/Source/Hits 的条目。"""
    exclude = cfg.get("excludeKeyword")
    rules = cfg.get("impactRules") or []
    all_items = []
    seen = set()
    for s in cfg.get("sources", []):
        if s.get("enabled", True) is False:
            continue
        items = fetch_source_items(s)
        kept = 0
        for i in items:
            if exclude and re.search(exclude, i["Title"]):
                continue
            key = normalize_title(i["Title"])
            if not key or key in seen:
                continue
            seen.add(key)
            hits = []
            if s.get("lang") != "en":
                for r in rules:
                    if re.search(r["pattern"], i["Title"]):
                        hits.append(r)
                        if len(hits) >= 3:
                            break
            all_items.append({
                "Section": s.get("section"), "Source": s.get("name"), "Title": i["Title"],
                "Digest": i.get("Digest", ""), "Link": i.get("Link", ""), "Hits": hits,
            })
            kept += 1
        log("[%s] %-16s 抓 %d 条，保留 %d 条" % (s.get("section"), s.get("name"), len(items), kept))
    return all_items


def collect_archive_items(cfg):
    """archive-news 用：只做抓取/过滤/哈希，不匹配影响规则。"""
    exclude = cfg.get("excludeKeyword")
    out = []
    for s in cfg.get("sources", []):
        if s.get("enabled", True) is False:
            continue
        for i in fetch_source_items(s):
            if exclude and re.search(exclude, i["Title"]):
                continue
            if not normalize_title(i["Title"]):
                continue
            out.append({
                "id": title_hash(i["Title"]), "title": i["Title"], "source": s.get("name"),
                "section": s.get("section"), "url": i.get("Link", ""), "digest": i.get("Digest", ""),
            })
    return out


# --------------------------------------------------------------------------- #
# SQLite（与 db.py 同一张 news 表）
# --------------------------------------------------------------------------- #
def db_conn():
    os.makedirs(DATA_DIR, exist_ok=True)
    c = sqlite3.connect(DB_PATH, timeout=30)
    c.execute("PRAGMA journal_mode=WAL")
    return c


def db_init():
    c = db_conn()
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


def db_add(items):
    db_init()
    c = db_conn()
    now = now_str()
    ins = upd = 0
    for it in items:
        if c.execute("SELECT id FROM news WHERE id=?", (it["id"],)).fetchone():
            c.execute("UPDATE news SET last_seen=? WHERE id=?", (now, it["id"]))
            upd += 1
        else:
            c.execute(
                "INSERT INTO news(id,title,source,section,url,digest,first_seen,last_seen) VALUES(?,?,?,?,?,?,?,?)",
                (it["id"], it["title"], it.get("source"), it.get("section"), it.get("url"),
                 it.get("digest"), now, now))
            ins += 1
    c.commit()
    c.close()
    return {"inserted": ins, "updated": upd}


def db_pending(hours, limit):
    c = db_conn()
    since = (datetime.datetime.now() - datetime.timedelta(hours=float(hours))).strftime("%Y-%m-%d %H:%M:%S")
    rows = c.execute(
        "SELECT id,title,source,section,url FROM news WHERE annotated=0 AND last_seen>=? "
        "ORDER BY first_seen ASC LIMIT ?", (since, int(limit))).fetchall()
    c.close()
    return [{"id": r[0], "title": r[1], "source": r[2], "section": r[3], "url": r[4]} for r in rows]


def db_recent(hours, minconf):
    c = db_conn()
    since = (datetime.datetime.now() - datetime.timedelta(hours=float(hours))).strftime("%Y-%m-%d %H:%M:%S")
    rows = c.execute(
        "SELECT id,title,source,section,url,event,dir,sectors,stocks,confidence,reason FROM news "
        "WHERE annotated=1 AND annotated_at>=? AND confidence>=? "
        "ORDER BY confidence DESC, annotated_at DESC LIMIT 300", (since, float(minconf))).fetchall()
    c.close()
    return [{"id": r[0], "title": r[1], "source": r[2], "section": r[3], "url": r[4],
             "event": r[5], "dir": r[6], "sectors": r[7], "stocks": r[8],
             "confidence": r[9], "reason": r[10]} for r in rows]


def db_annotate(items):
    c = db_conn()
    now = now_str()
    for it in items:
        c.execute(
            "UPDATE news SET annotated=1, event=?, dir=?, sectors=?, stocks=?, confidence=?, "
            "reason=?, annotated_at=? WHERE id=?",
            (it.get("event"), it.get("dir"), it.get("sectors"), it.get("stocks"),
             it.get("confidence"), it.get("reason"), now, it["id"]))
    c.commit()
    c.close()


# --------------------------------------------------------------------------- #
# LLM 标注
# --------------------------------------------------------------------------- #
LLM_SYS = ('你是A股研究员。逐条判断新闻对A股的影响，只输出JSON：{"items":[{"i":序号,"event":"事件类型",'
           '"dir":"利好/利空/中性/无关","sectors":"受影响板块","stocks":"1到2只A股，格式 公司名(6位代码)，用、分隔",'
           '"confidence":0到1之间的小数,"reason":"不超过20字"}]}。事件类型只能取以下之一：政策、订单、并购、业绩、'
           '产能、监管、事故、宏观、情绪、其他。要求：1)dir不是"无关"时必须给stocks，选公认龙头或直接相关公司，'
           '代码必须是真实存在的6位A股，绝不编造；2)纯社会、体育、天气、娱乐新闻 dir 填"无关"；3)方向要结合语境；'
           '4)confidence：硬事件（政策落地、中标、业绩预增、并购获批）给 0.7~0.9，一般题材 0.4~0.6，'
           '纯情绪 0.2~0.4；5)不要给投资建议。')


def _strip_code_fence(content):
    s = (content or "").strip()
    s = re.sub(r"^```(?:json)?", "", s).strip()
    s = re.sub(r"```$", "", s).strip()
    return s


def llm_annotate(items, llm_cfg, log=print, batch_size=40):
    """返回 (indexed_map, all_failed)。map 的 key 为 1 起的全局序号。"""
    api_key = (llm_cfg.get("apiKey") or "").strip()
    if not api_key:
        return {}, False
    base_url = (llm_cfg.get("baseUrl") or "").rstrip("/")
    model = llm_cfg.get("model")
    header = {"Authorization": "Bearer " + api_key, "Content-Type": "application/json"}
    result = {}
    total = len(items)
    batch_count = (total + batch_size - 1) // batch_size
    batch_fail = 0
    batch_no = 0
    for bs in range(0, total, batch_size):
        batch_no += 1
        batch = items[bs:bs + batch_size]
        lines = []
        for off, it in enumerate(batch):
            title = str(it.get("Title") or "")[:60]
            lines.append("%d. [%s] %s" % (bs + off + 1, it.get("Section") or "", title))
        body = {
            "model": model,
            "messages": [
                {"role": "system", "content": LLM_SYS},
                {"role": "user", "content": "\n".join(lines)},
            ],
            "temperature": 0.2,
            "max_tokens": 8000,
        }
        try:
            r = requests.post(base_url + "/chat/completions", headers=header,
                              json=body, timeout=180)
            resp = r.json()
            if not resp.get("choices"):
                raise RuntimeError("API 返回异常")
            content = resp["choices"][0]["message"]["content"]
            parsed = json.loads(_strip_code_fence(content))
            n_ok = 0
            for it in parsed.get("items") or []:
                try:
                    idx = int(it.get("i"))
                except Exception:
                    continue
                if it.get("dir") and it.get("dir") != "无关":
                    result[idx] = {
                        "event": it.get("event") or "其他",
                        "dir": it.get("dir"),
                        "sectors": it.get("sectors") or "",
                        "stocks": it.get("stocks") or "",
                        "confidence": it.get("confidence"),
                        "note": it.get("reason") or "",
                    }
                    n_ok += 1
            log("[LLM] 批次 %d/%d 完成，标注 %d 条，累计 %d 条"
                % (batch_no, batch_count, n_ok, len(result)))
        except Exception as e:
            batch_fail += 1
            log("[LLM] 批次 %d 失败: %s" % (batch_no, str(e)[:200]))
    all_failed = total > 0 and batch_fail >= batch_count
    return result, all_failed


def _market_prefix(c):
    if c[:1] in ("6", "9", "5"):
        return "sh"
    if c[:1] in ("0", "2", "3", "1"):
        return "sz"
    return "bj"


def fetch_quotes(codes, log=print, limit=80):
    """当日涨跌幅。优先腾讯批量接口（手机可直连），缺失的再用东财补。"""
    quotes = {}
    codes = list(codes)[:limit]
    for i in range(0, len(codes), 60):
        chunk = codes[i:i + 60]
        q = ",".join(_market_prefix(c) + c for c in chunk)
        txt = fetch_text("https://qt.gtimg.cn/q=" + q, timeout=8)
        if not txt:
            continue
        for line in txt.splitlines():
            m = re.match(r'v_(\w+)="([^"]*)"', line)
            if not m:
                continue
            f = m.group(2).split("~")
            if len(f) < 33:
                continue
            try:
                quotes[f[2]] = round(float(f[32]), 2)
            except Exception:
                pass
    missing = [c for c in codes if c not in quotes]
    for c in missing[:10]:
        secid = ("1." if c[:1] in ("6", "9") else "0.") + c
        txt = fetch_text("https://push2.eastmoney.com/api/qt/stock/get?secid=%s&fields=f58,f170"
                         % secid, timeout=4)
        if not txt:
            continue
        try:
            o = json.loads(txt)
            d = o.get("data") or {}
            if d.get("f170") is not None:
                quotes[c] = round(float(d["f170"]) / 100, 2)
        except Exception:
            continue
    log("[行情] 校验 %d 只标的" % len(quotes))
    return quotes


def akshare_validate(codes, log=print, python_exe=None, timeout=240):
    if not codes:
        return {}
    exe = python_exe or (load_json(LLM_CFG_PATH).get("python") if os.path.exists(LLM_CFG_PATH) else None) or sys.executable
    try:
        log("[AkShare] 正在拉取行情验证...")
        r = subprocess.run([exe, VALIDATE_SCRIPT, ",".join(codes)],
                           capture_output=True, text=True, timeout=timeout)
        if r.returncode != 0 and not r.stdout.strip():
            log("[AkShare] 失败: " + (r.stderr or "").strip()[-200:])
            return {}
        obj = json.loads(r.stdout)
        vals = {k: v for k, v in obj.items() if k != "__error__" and v}
        log("[AkShare] 返回 %d 只" % len(vals))
        return vals
    except Exception as e:
        log("[AkShare] 失败: " + str(e)[:200])
        return {}


# --------------------------------------------------------------------------- #
# 文本格式化
# --------------------------------------------------------------------------- #
def fmt_pct(x):
    try:
        f = float(x)
    except Exception:
        return ""
    return "%.2f%%" % f if abs(f) < 1e-9 else ("%+.2f%%" % f)


def get_anno_parts(h):
    parts = []
    if h.get("event"):
        parts.append("事件：" + str(h["event"]))
    if h.get("stocks"):
        ss = str(h["stocks"])
        quotes = h.get("quotes") or {}
        if quotes:
            for m in re.finditer(r"\d{6}", ss):
                code = m.group(0)
                if code in quotes:
                    ss = ss.replace(code, code + " " + fmt_pct(quotes[code]))
        parts.append(ss)
    if h.get("confidence") is not None and str(h.get("confidence")) != "":
        try:
            cf = float(h["confidence"])
        except Exception:
            cf = 0.0
        parts.append(("★ 置信度 " if cf > 0.6 else "置信度 ") + str(h["confidence"]))
    if h.get("sectors"):
        parts.append("板块：" + str(h["sectors"]))
    if h.get("note"):
        parts.append(str(h["note"]))
    vals = h.get("vals") or {}
    if vals and h.get("stocks"):
        m = re.search(r"\d{6}", str(h["stocks"]))
        code = m.group(0) if m else None
        if code and code in vals:
            v = vals[code] or {}
            vt = "验证："
            if v.get("pct") is not None:
                vt += "涨跌 " + fmt_pct(v["pct"])
            if v.get("volratio") is not None:
                vt += "｜量比 %.1f" % float(v["volratio"])
                pct = float(v["pct"]) if v.get("pct") is not None else 0.0
                if float(v["volratio"]) >= 1.5 and pct >= 3:
                    vt += "｜放量上涨"
                elif float(v["volratio"]) >= 1.5 and pct <= -3:
                    vt += "｜放量下跌"
                elif float(v["volratio"]) <= 0.7:
                    vt += "｜缩量"
                else:
                    vt += "｜量能平稳"
            if v.get("pct60") is not None and float(v["pct60"]) >= 30:
                vt += "｜60日涨幅已大"
            parts.append(vt)
    return parts


def dir_color(d):
    if d == "利好":
        return "#c0392b"
    if d == "利空":
        return "#27ae60"
    return "#888"


def anno_to_html(direction, rest):
    color = dir_color(direction)
    segs = []
    for seg in rest.split("｜"):
        m = re.match(r"^★?\s*置信度\s+([0-9.]+)$", seg)
        if m:
            try:
                cf = float(m.group(1))
            except Exception:
                cf = 0.0
            if cf > 0.6:
                segs.append("<b style='color:#1a9c4b'>★ 置信度 " + m.group(1) + "</b>")
            else:
                segs.append("<span style='color:#999'>置信度 " + m.group(1) + "</span>")
        else:
            segs.append(html.escape(seg))
    return "<b style='color:%s'>%s</b>｜%s" % (color, html.escape(direction), "｜".join(segs))


def get_hot_items(lines):
    hot = []
    sec = ""
    item = None
    for line in lines:
        l = line.strip()
        m = re.match(r"^## (.+)$", l)
        if m:
            sec = m.group(1)
            item = None
            continue
        m = re.match(r"^(\d+)\. \*\*(.+?)\*\* — (.+)$", l)
        if m:
            item = {"Section": sec, "No": int(m.group(1)), "Title": m.group(2),
                    "Source": m.group(3), "Link": "", "Anno": []}
            continue
        if item and re.match(r"^<?(https?://[^>]+)>?$", l):
            item["Link"] = re.match(r"^<?(https?://[^>]+)>?$", l).group(1)
            continue
        if item:
            m = re.match(r"^→ \*\*(利好|利空|中性)\*\*｜(.+)$", l)
            if m:
                direction, rest = m.group(1), m.group(2)
                cfv = 0.0
                for seg in rest.split("｜"):
                    mm = re.match(r"^★?\s*置信度\s+([0-9.]+)$", seg)
                    if mm:
                        try:
                            cfv = float(mm.group(1))
                        except Exception:
                            pass
                if cfv > 0.6:
                    item["Anno"].append({"Dir": direction, "Rest": rest, "Confidence": cfv})
                    hot.append(item)
    seen = set(h["Title"].strip() for h in hot)
    for line in lines:
        l = line.strip()
        if not l.startswith("|"):
            continue
        cells = [c.strip() for c in l.strip("|").split("|")]
        if len(cells) < 6:
            continue
        if not re.match(r"^[0-9.]+$", cells[4]):
            continue
        try:
            cv = float(cells[4])
        except Exception:
            continue
        if cv <= 0.6:
            continue
        tt = cells[0]
        if not tt or tt in seen:
            continue
        seen.add(tt)
        rest = "事件：%s｜%s｜★ 置信度 %s｜%s" % (cells[1], cells[3], cells[4], cells[5])
        hot.append({"Section": "", "No": 0, "Title": tt, "Source": "", "Link": "",
                    "Anno": [{"Dir": cells[2], "Rest": rest, "Confidence": cv}]})
    hot.sort(key=lambda h: h["Anno"][0]["Confidence"], reverse=True)
    return hot


def get_position_band():
    if not os.path.exists(SIGNAL_CSV):
        return ""
    try:
        with open(SIGNAL_CSV, "r", encoding="utf-8-sig", newline="") as f:
            rows = list(csv.DictReader(f))
    except Exception:
        return ""
    if not rows:
        return ""
    r = rows[-1]
    try:
        reward = float(str(r.get("reward", "")).strip())
    except Exception:
        return ""
    if reward >= 80:
        band, color = "满仓", "#1a9c4b"
    elif reward >= 60:
        band, color = "7–8 成", "#1a9c4b"
    elif reward >= 40:
        band, color = "5–6 成", "#b8860b"
    elif reward >= 20:
        band, color = "3–4 成", "#d35400"
    else:
        band, color = "1–2 成", "#c0392b"
    note = ""
    try:
        d = datetime.datetime.strptime(str(r.get("date", "")).strip()[:10], "%Y-%m-%d").date()
        age = (datetime.date.today() - d).days
        if age > 5:
            note = "（数据截至 %s，已过期）" % r.get("date", "").strip()
    except Exception:
        pass
    score = int(round(reward))
    return ("<div style='border:1px solid #cfd8dc;background:#f5f7fa;border-radius:8px;padding:10px 14px;"
            "margin:0 0 16px;font-size:14px'>📊 <b>仓位刻度</b>：赔率 <b style='color:%s'>%d/100</b>"
            "（越高越便宜） → 建议股票仓位 <b style='color:%s'>≤ %s</b>%s"
            "<div style='font-size:12px;color:#888;margin-top:4px'>只作风险刻度用，不是买卖信号；"
            "一个月看一次即可。</div></div>" % (color, score, color, band, note))


def new_mail_html(lines):
    hot = get_hot_items(lines)
    sb = []
    sb.append("<div style='font-family:Microsoft YaHei,Segoe UI,sans-serif;font-size:14px;"
              "line-height:1.7;color:#222'>")
    band = get_position_band()
    if band:
        sb.append(band)
    if hot:
        sb.append("<div style='border:2px solid #1a9c4b;border-radius:10px;padding:14px 18px;"
                  "margin:0 0 22px;background:#f6fdf8'>")
        sb.append("<div style='font-size:16px;font-weight:bold;color:#1a9c4b;margin:0 0 4px'>"
                  "⭐ 重点速览 · 置信度 &gt; 0.6（%d 条）</div>" % len(hot))
        sb.append("<div style='font-size:12px;color:#777;margin:0 0 12px'>按置信度从高到低排列，"
                  "完整明细见下方分板块正文。</div>")
        for k, h in enumerate(hot, 1):
            t = html.escape(h["Title"].strip())
            if h.get("Link"):
                title_html = "<a href='%s' style='color:#222;text-decoration:none'>%s</a>" % (
                    html.escape(h["Link"], quote=True), t)
            else:
                title_html = t
            meta = [x for x in (h.get("Source"), h.get("Section")) if x]
            meta_html = ""
            if meta:
                meta_html = " <span style='color:#999;font-size:12px'>— %s</span>" % html.escape(" · ".join(meta))
            sb.append("<div style='margin:12px 0 2px'><b>%d. %s</b>%s</div>" % (k, title_html, meta_html))
            for a in h["Anno"]:
                sb.append("<div style='margin:0 0 8px 20px;font-size:13px'>%s</div>"
                          % anno_to_html(a["Dir"], a["Rest"]))
        sb.append("</div>")
    for line in lines:
        l = line.strip()
        m = re.match(r"^# (.+)$", l)
        if m:
            sb.append("<h2 style='border-bottom:1px solid #ddd;padding-bottom:6px'>%s</h2>"
                      % html.escape(m.group(1)))
            continue
        m = re.match(r"^## (.+)$", l)
        if m:
            sb.append("<h3 style='margin:18px 0 8px'>%s</h3>" % html.escape(m.group(1)))
            continue
        m = re.match(r"^<?(https?://[^>]+)>?$", l)
        if m:
            u = m.group(1)
            sb.append("<div style='margin:0 0 8px 18px'><a href='%s'>%s</a></div>"
                      % (html.escape(u, quote=True), html.escape(u)))
            continue
        m = re.match(r"^(\d+)\. \*\*(.+?)\*\* — (.+)$", l)
        if m:
            sb.append("<div style='margin:10px 0 2px'><b>%s. %s</b> <span style='color:#888'>— %s</span></div>"
                      % (m.group(1), html.escape(m.group(2)), html.escape(m.group(3))))
            continue
        m = re.match(r"^→ \*\*(利好|利空|中性)\*\*｜(.+)$", l)
        if m:
            sb.append("<div style='margin:0 0 10px 18px'>%s</div>"
                      % anno_to_html(m.group(1), m.group(2)))
            continue
        if l.startswith("|---"):
            continue
        if l.startswith("|") and l.endswith("|"):
            cells = l.strip("|").split("|")
            if len(cells) >= 5:
                ct = cells[4].strip()
                if re.match(r"^[0-9.]+$", ct) and float(ct) > 0.6:
                    cells[4] = " <b style='color:#1a9c4b'>%s</b> " % ct
            sb.append("<div style='font-size:13px;margin:2px 0;color:#333'>%s</div>"
                      % "｜".join(c.strip() for c in cells))
            continue
        m = re.match(r"^> (.+)$", l)
        if m:
            sb.append("<p style='color:#888;font-size:12px'>%s</p>" % html.escape(m.group(1)))
            continue
        if l:
            sb.append("<div>%s</div>" % html.escape(l))
    sb.append("</div>")
    return "".join(sb)


def send_mail_html(html_body, subject, mail_cfg, log=print):
    if not mail_cfg or not str(mail_cfg.get("code") or "").strip():
        log("[邮件] code 为空或缺少配置")
        return False
    try:
        msg = EmailMessage()
        msg["From"] = "%s <%s>" % (mail_cfg.get("from_name") or "全领域热点", mail_cfg["user"])
        to_list = mail_cfg.get("to")
        if isinstance(to_list, str):
            to_list = [to_list]
        cc_list = mail_cfg.get("cc") or []
        if isinstance(cc_list, str):
            cc_list = [cc_list]
        bcc_list = mail_cfg.get("bcc") or []
        if isinstance(bcc_list, str):
            bcc_list = [bcc_list]
        msg["To"] = ", ".join(to_list or [])
        if cc_list:
            msg["Cc"] = ", ".join(cc_list)
        if bcc_list:
            msg["Bcc"] = ", ".join(bcc_list)
        msg["Subject"] = subject
        msg.set_content(html_body, subtype="html", charset="utf-8")
        smtp = smtplib.SMTP(mail_cfg["smtp"], int(mail_cfg["port"]), timeout=30)
        try:
            smtp.ehlo()
            smtp.starttls()
            smtp.ehlo()
            smtp.login(mail_cfg["user"], mail_cfg["code"])
            smtp.send_message(msg)
        finally:
            try:
                smtp.quit()
            except Exception:
                pass
        log("[邮件] 已发送到 " + ", ".join((to_list or []) + cc_list + bcc_list))
        return True
    except Exception as e:
        log("[邮件] 发送失败: " + str(e)[:300])
        return False


# --------------------------------------------------------------------------- #
# 报告 & 邮件
# --------------------------------------------------------------------------- #
def build_report(all_items, llm_ok, per_section=10, min_confidence=0.4, title_prefix="全领域热点与股市影响"):
    now = datetime.datetime.now()
    md = ["# " + now.strftime("%Y-%m-%d %H:%M"), ""]
    for sec in SECTIONS:
        rows = [a for a in all_items if a.get("Section") == sec]
        if llm_ok:
            rows = sorted(rows, key=lambda a: 0 if (a.get("LLM") and a["LLM"].get("event") in HARD_EVENTS) else 1)
        rows = rows[:per_section]
        if not rows:
            continue
        md.append("## " + sec)
        n = 0
        for r in rows:
            n += 1
            md.append("%d. **%s** — %s  " % (n, r["Title"], r["Source"]))
            if r.get("Link"):
                md.append("   <%s>" % r["Link"])
            anno = [r["LLM"]] if (llm_ok and r.get("LLM")) else (r.get("Hits") or [])
            for h in anno:
                parts = get_anno_parts(h)
                md.append("   → **%s**｜%s" % (h.get("dir") or "", "｜".join(parts)))
        md.append("")
    md.append("## 影响汇总（AI 判断，非投资建议）")
    md.append("")
    if llm_ok:
        rows = [a for a in all_items if a.get("LLM")]
    else:
        rows = [a for a in all_items if len(a.get("Hits") or []) > 0]
    if not rows:
        md.append("今日没有命中预设规则的新闻。")
    else:
        md.append("| 新闻 | 事件 | 方向 | 标的（含当日涨跌） | 置信度 | 逻辑 |")
        md.append("|---|---|---|---|---|---|")
        for r in rows:
            anno = [r["LLM"]] if llm_ok else (r.get("Hits") or [])
            for h in anno:
                t = r["Title"][:34] + "…" if len(r["Title"]) > 34 else r["Title"]
                ss = str(h.get("stocks") or "")
                quotes = h.get("quotes") or {}
                if quotes:
                    for m in re.finditer(r"\d{6}", ss):
                        cd = m.group(0)
                        if cd in quotes:
                            ss = ss.replace(cd, cd + " " + fmt_pct(quotes[cd]))
                md.append("| %s | %s | %s | %s | %s | %s |" % (
                    t, h.get("event") or "", h.get("dir") or "", ss,
                    h.get("confidence") if h.get("confidence") is not None else "",
                    h.get("note") or ""))
    md.append("")
    md.append("> 代码与方向由大模型判断，可能有误；括号内为当日涨跌幅，绝对值 ≥ 3% 说明消息可能已被市场消化，追高需谨慎。")
    md.append("> 本报告仅为信息整理，不构成任何投资建议。")
    return md


def save_report(md, out_dir, no_save=False):
    text = "\n".join(md)
    if no_save:
        return None
    os.makedirs(out_dir, exist_ok=True)
    name = "market-" + datetime.datetime.now().strftime("%Y%m%d-%H%M") + ".md"
    path = os.path.join(out_dir, name)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return path
