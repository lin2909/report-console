# brieflib.py — 每日简报：天气 / 日程 / 自选 / 汇率 / 商品 / 利率 / 网络探针摘要
import datetime
import html
import os
import re

import requests

import reportlib as R
import watchlib as W

BRIEF_CFG = os.path.join(R.ROOT, "config", "brief.json")

WMO = {
    0: ("晴", "☀️"), 1: ("少云", "🌤️"), 2: ("多云", "⛅"), 3: ("阴", "☁️"),
    45: ("雾", "🌫️"), 48: ("霜雾", "🌫️"), 51: ("小毛毛雨", "🌦️"), 53: ("毛毛雨", "🌦️"),
    55: ("大毛毛雨", "🌧️"), 56: ("冻毛毛雨", "🌧️"), 57: ("冻毛毛雨", "🌧️"),
    61: ("小雨", "🌦️"), 63: ("中雨", "🌧️"), 65: ("大雨", "🌧️"), 66: ("冻雨", "🌧️"),
    67: ("冻雨", "🌧️"), 71: ("小雪", "🌨️"), 73: ("中雪", "❄️"), 75: ("大雪", "❄️"),
    77: ("雪粒", "❄️"), 80: ("阵雨", "🌦️"), 81: ("阵雨", "🌧️"), 82: ("强阵雨", "⛈️"),
    85: ("阵雪", "🌨️"), 86: ("强阵雪", "🌨️"), 95: ("雷阵雨", "⛈️"),
    96: ("雷阵雨伴冰雹", "⛈️"), 99: ("强雷阵雨", "⛈️"),
}


def load_brief_config():
    cfg = {}
    if os.path.exists(BRIEF_CFG):
        try:
            cfg = R.load_json(BRIEF_CFG)
        except Exception:
            cfg = {}
    cfg.setdefault("location", {"city": "示例城市", "latitude": 39.9042, "longitude": 116.4074})
    cfg.setdefault("reminders_file", os.path.join(R.ROOT, "config", "reminders.json"))
    cfg.setdefault("calendar_ics", os.path.join(R.ROOT, "config", "calendar.ics"))
    cfg.setdefault("calendar_url", "")
    cfg.setdefault("include_netprobe", True)
    return cfg


def _resolve_path(p):
    if not p:
        return p
    return p if os.path.isabs(p) else os.path.join(R.ROOT, p)


# --------------------------------------------------------------------------- #
# 天气（Open-Meteo）
# --------------------------------------------------------------------------- #
def fetch_weather(cfg):
    loc = cfg.get("location") or {}
    lat, lon = loc.get("latitude"), loc.get("longitude")
    if lat is None or lon is None:
        return None
    url = ("https://api.open-meteo.com/v1/forecast?latitude=%s&longitude=%s"
           "&current=temperature_2m,relative_humidity_2m,apparent_temperature,weather_code,wind_speed_10m"
           "&daily=weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max"
           "&timezone=Asia%%2FShanghai&forecast_days=2" % (lat, lon))
    try:
        r = requests.get(url, headers={"User-Agent": R.UA}, timeout=10)
        o = r.json()
    except Exception:
        return None
    cur = o.get("current") or {}
    daily = o.get("daily") or {}
    try:
        dates = daily.get("time") or []
        if not dates:
            return None
        today = 0
        wcode = cur.get("weather_code")
        desc, emoji = WMO.get(int(wcode), ("未知", "🌡️")) if wcode is not None else ("未知", "🌡️")
        out = {
            "city": loc.get("city", ""),
            "current_temp": cur.get("temperature_2m"),
            "feels_like": cur.get("apparent_temperature"),
            "humidity": cur.get("relative_humidity_2m"),
            "wind": cur.get("wind_speed_10m"),
            "desc": desc, "emoji": emoji,
            "today": {
                "date": dates[today],
                "code": int(daily.get("weather_code", [0])[today]),
                "max": daily.get("temperature_2m_max", [None])[today],
                "min": daily.get("temperature_2m_min", [None])[today],
                "rain": (daily.get("precipitation_probability_max") or [None])[today],
            },
            "tomorrow": None,
        }
        if len(dates) > 1:
            out["tomorrow"] = {
                "date": dates[1],
                "code": int(daily.get("weather_code", [0])[1]),
                "max": daily.get("temperature_2m_max", [None])[1],
                "min": daily.get("temperature_2m_min", [None])[1],
                "rain": (daily.get("precipitation_probability_max") or [None])[1],
            }
        return out
    except Exception:
        return None


def weather_text(w):
    if not w:
        return "天气：暂时获取失败"
    t = w.get("today") or {}
    tm = w.get("tomorrow") or {}
    s = "%s %s %.0f°C（体感 %.0f°C），湿度 %.0f%%" % (
        w.get("city", ""), w.get("emoji", ""), float(w.get("current_temp") or 0),
        float(w.get("feels_like") or 0), float(w.get("humidity") or 0))
    td, _ = WMO.get(int(t.get("code", 0)), ("", ""))
    s += "｜今天 %s %.0f~%.0f°C，降水概率 %.0f%%" % (
        td, float(t.get("min") or 0), float(t.get("max") or 0), float(t.get("rain") or 0))
    if tm:
        tmd, _ = WMO.get(int(tm.get("code", 0)), ("", ""))
        s += "｜明天 %s %.0f~%.0f°C，降水概率 %.0f%%" % (
            tmd, float(tm.get("min") or 0), float(tm.get("max") or 0), float(tm.get("rain") or 0))
    return s


# --------------------------------------------------------------------------- #
# 日程 / 提醒
# --------------------------------------------------------------------------- #
def _parse_ics_dt(value, params):
    value = value.strip()
    all_day = "VALUE=DATE" in params.upper() or re.match(r"^\d{8}$", value)
    if all_day:
        try:
            return datetime.datetime.strptime(value[:8], "%Y%m%d").date(), True
        except Exception:
            return None, True
    value = value.replace("Z", "")
    fmt = "%Y%m%dT%H%M%S" if "T" in value else "%Y%m%d%H%M"
    try:
        dt = datetime.datetime.strptime(value, fmt)
    except Exception:
        try:
            dt = datetime.datetime.strptime(value[:15], "%Y%m%dT%H%M%S")
        except Exception:
            return None, False
    if params and "Z" in params.upper():
        pass
    return dt, False


def parse_ics(text):
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = []
    for ln in text.split("\n"):
        if ln.startswith((" ", "\t")) and lines:
            lines[-1] += ln[1:]
        else:
            lines.append(ln)
    events = []
    cur = None
    for ln in lines:
        if ln == "BEGIN:VEVENT":
            cur = {}
            continue
        if ln == "END:VEVENT":
            if cur:
                events.append(cur)
            cur = None
            continue
        if cur is None or ":" not in ln:
            continue
        name_part, value = ln.split(":", 1)
        name = name_part.split(";", 1)[0].upper()
        params = name_part[len(name):]
        if name == "DTSTART":
            utc = value.endswith("Z")
            dt, all_day = _parse_ics_dt(value, params)
            if dt is not None and utc and not all_day:
                dt = dt.replace(tzinfo=datetime.timezone.utc).astimezone().replace(tzinfo=None)
            cur["start"] = dt
            cur["all_day"] = all_day
        elif name == "DTEND":
            utc = value.endswith("Z")
            dt, all_day = _parse_ics_dt(value, params)
            if dt is not None and utc and not all_day:
                dt = dt.replace(tzinfo=datetime.timezone.utc).astimezone().replace(tzinfo=None)
            cur["end"] = dt
        elif name == "SUMMARY":
            cur["title"] = value.strip()
        elif name == "LOCATION":
            cur["location"] = value.strip()
    return events


def calendar_events(cfg, days=3):
    """返回未来 days 天内的事项（今日起）。"""
    today = datetime.date.today()
    end = today + datetime.timedelta(days=days - 1)
    out = []  # (datetime for sorting, date, time_text, title, source)

    # 1) reminders.json
    rem_path = _resolve_path(cfg.get("reminders_file"))
    if rem_path and os.path.exists(rem_path):
        try:
            rem = R.load_json(rem_path)
        except Exception:
            rem = {}
        for ev in rem.get("events", []) or []:
            try:
                d = datetime.date.fromisoformat(str(ev.get("date")))
            except Exception:
                continue
            if today <= d <= end:
                out.append({"date": d, "time": str(ev.get("time") or ""), "title": str(ev.get("title") or ""),
                            "note": str(ev.get("note") or "")})
        for ev in rem.get("daily", []) or []:
            for d in (today + datetime.timedelta(days=i) for i in range(days)):
                out.append({"date": d, "time": str(ev.get("time") or ""), "title": str(ev.get("title") or ""),
                            "note": str(ev.get("note") or "")})
        for ev in rem.get("weekly", []) or []:
            try:
                wd = int(ev.get("weekday"))
            except Exception:
                continue
            for d in (today + datetime.timedelta(days=i) for i in range(days)):
                if d.weekday() == wd:
                    out.append({"date": d, "time": str(ev.get("time") or ""), "title": str(ev.get("title") or ""),
                                "note": str(ev.get("note") or "")})

    # 2) ICS：本地文件 + 可选远程 URL
    ics_text = ""
    url = str(cfg.get("calendar_url") or "").strip()
    if url:
        try:
            r = requests.get(url, headers={"User-Agent": R.UA}, timeout=15)
            if r.status_code < 400:
                ics_text = r.text
                cache = os.path.join(R.DATA_DIR, "calendar_cache.ics")
                with open(cache, "w", encoding="utf-8") as f:
                    f.write(ics_text)
        except Exception:
            pass
    if not ics_text:
        path = _resolve_path(cfg.get("calendar_ics"))
        if path and os.path.exists(path):
            try:
                ics_text = open(path, "r", encoding="utf-8-sig").read()
            except Exception:
                ics_text = ""
    if ics_text:
        for ev in parse_ics(ics_text):
            st = ev.get("start")
            if st is None:
                continue
            d = st if isinstance(st, datetime.date) and not isinstance(st, datetime.datetime) else st.date()
            if today <= d <= end:
                tt = "" if ev.get("all_day") else st.strftime("%H:%M")
                out.append({"date": d, "time": tt, "title": ev.get("title") or "(无标题)",
                            "note": ev.get("location") or ""})
    out.sort(key=lambda e: (e["date"], e["time"] or "00:00"))
    return out


def calendar_text(events):
    if not events:
        return "暂无日程"
    today = datetime.date.today()
    parts = []
    for e in events:
        d = e["date"]
        if d == today:
            label = "今天"
        elif d == today + datetime.timedelta(days=1):
            label = "明天"
        else:
            label = "%d月%d日" % (d.month, d.day)
        parts.append("%s %s %s%s" % (label, e.get("time", ""), e.get("title", ""),
                                     ("（%s）" % e["note"]) if e.get("note") else ""))
    return "；".join(parts)


# --------------------------------------------------------------------------- #
# 行情数字格式化
# --------------------------------------------------------------------------- #
def pct_html(p):
    if p is None:
        return "—"
    try:
        v = float(p)
    except Exception:
        return "—"
    color = "#c0392b" if v > 0 else ("#27ae60" if v < 0 else "#888")
    return "<span style='color:%s;font-weight:bold'>%+.2f%%</span>" % (color, v)


def num_text(v, digits=2):
    if v is None:
        return "—"
    try:
        return ("%%.%df" % digits) % float(v)
    except Exception:
        return "—"


def _table(rows, headers):
    if not rows:
        return "<div style='color:#888;font-size:13px'>暂无数据</div>"
    s = ["<table style='border-collapse:collapse;font-size:13px;margin:4px 0 8px'>"]
    s.append("<tr>" + "".join("<th style='text-align:left;padding:2px 10px 2px 0;color:#777;font-weight:normal'>%s</th>" % h for h in headers) + "</tr>")
    for r in rows:
        s.append("<tr>" + "".join("<td style='padding:2px 10px 2px 0'>%s</td>" % c for c in r) + "</tr>")
    s.append("</table>")
    return "".join(s)


# --------------------------------------------------------------------------- #
# 简报主体
# --------------------------------------------------------------------------- #
def build_brief(cfg=None):
    cfg = cfg or load_brief_config()
    now = datetime.datetime.now()
    text_lines = []
    html_parts = []
    modules = cfg.get("modules") or {}

    def on(key):
        return bool(modules.get(key, True))

    if on("weather"):
        try:
            w = fetch_weather(cfg)
        except Exception:
            w = None
        wt = weather_text(w)
        text_lines.append(wt)
        html_parts.append("<div style='margin:0 0 6px'>🌤️ %s</div>" % html.escape(wt))

    if on("calendar"):
        try:
            ev = calendar_events(cfg)
        except Exception:
            ev = []
        ct = calendar_text(ev)
        text_lines.append("日程：" + ct)
        html_parts.append("<div style='margin:0 0 6px'>📌 日程：%s</div>" % html.escape(ct))

    watch_cfg = W.load_watchlist()
    rates = W.load_rates()
    try:
        groups = W.fetch_groups(watch_cfg)
    except Exception:
        groups = {"stocks": [], "fx": [], "commodities": []}

    def quote_table(rows, unit=False):
        data = []
        for r in rows:
            name = html.escape(r.get("name") or "")
            val = "—"
            if r.get("price") is not None:
                val = num_text(r.get("price"), 2)
            if unit and r.get("unit"):
                val += " " + html.escape(r["unit"])
            extra = ""
            if r.get("symbol") in ("hf_GC", "hf_SI"):
                usdcny = next((x for x in groups.get("fx", []) if x.get("symbol") == "whUSDCNY"), None)
                if usdcny and usdcny.get("price") and r.get("price"):
                    extra = "（约 %.1f 元/克）" % (float(r["price"]) * float(usdcny["price"]) / 31.1035)
            data.append([name, val + extra, pct_html(r.get("pct"))])
        return data

    if on("watchlist"):
        st = quote_table(groups.get("stocks", []))
        text_lines.append("自选：")
        for r in groups.get("stocks", []):
            text_lines.append("  %s %s %s" % (r["name"], num_text(r.get("price")), ("%+.2f%%" % r["pct"]) if r.get("pct") is not None else "--"))
        html_parts.append("<div style='margin:8px 0 2px'><b>📈 自选</b></div>" + _table(st, ["名称", "最新", "涨跌"]))
    if on("fx"):
        fx = quote_table(groups.get("fx", []))
        for r in groups.get("fx", []):
            text_lines.append("  汇率 %s %s %s" % (r["name"], num_text(r.get("price"), 4), ("%+.2f%%" % r["pct"]) if r.get("pct") is not None else "--"))
        html_parts.append("<div style='margin:8px 0 2px'><b>💱 汇率</b></div>" + _table(fx, ["名称", "最新", "涨跌"]))
    if on("commodities"):
        cm = quote_table(groups.get("commodities", []), unit=True)
        for r in groups.get("commodities", []):
            text_lines.append("  商品 %s %s %s" % (r["name"], num_text(r.get("price")), ("%+.2f%%" % r["pct"]) if r.get("pct") is not None else "--"))
        html_parts.append("<div style='margin:8px 0 2px'><b>🛢️ 商品</b></div>" + _table(cm, ["名称", "最新", "涨跌"]))

    if on("rates"):
        rate_rows = []
        values = (rates or {}).get("values") or {}
        chg = (rates or {}).get("chg_bp") or {}
        for item in watch_cfg.get("rates", []):
            key = item.get("key")
            v = values.get(key)
            c = chg.get(key)
            if v is not None:
                vtxt = "%.2f%%" % float(v)
                if c is not None:
                    up = float(c) >= 0
                    vtxt += " <span style='color:%s'>%+.1fbp</span>" % ("#c0392b" if up else "#27ae60", float(c))
            else:
                vtxt = "—"
            rate_rows.append([html.escape(item.get("name") or key), vtxt])
            text_lines.append("  利率 %s %s" % (item.get("name") or key,
                                              ("%s%% (%+.1fbp)" % (num_text(v, 2), float(c))) if (v is not None and c is not None) else ("%s%%" % num_text(v, 2) if v is not None else "--")))
        rate_date = (rates or {}).get("date")
        html_parts.append("<div style='margin:8px 0 2px'><b>📊 利率</b>%s</div>" % (
            (" <span style='color:#999;font-size:12px'>%s</span>" % html.escape(str(rate_date)) if rate_date else "")
            + _table(rate_rows, ["品种", "最新 / 日变动"])))

    if on("netprobe") and cfg.get("include_netprobe", True):
        try:
            import netprobe
            ns = netprobe.summarize(hours=24)
            ntext = ("过去24小时 %d 次探测，异常 %d 次，DNS 平均 %s ms" % (
                ns.get("count", 0), ns.get("abnormal", 0),
                ("%.0f" % ns["dns_avg_ms"]) if ns.get("dns_avg_ms") is not None else "—"))
            if ns.get("last_status"):
                ntext += "，最近状态：" + ns["last_status"]
            text_lines.append("网络：" + ntext)
            html_parts.append("<div style='margin:6px 0 0'>🌐 网络探针：%s</div>" % html.escape(ntext))
        except Exception:
            pass

    header = "📋 每日简报 · " + now.strftime("%Y-%m-%d %H:%M")
    html_body = (
        "<div style='font-family:Microsoft YaHei,Segoe UI,sans-serif;font-size:14px;line-height:1.7;"
        "color:#222;border:1px solid #dfe7ef;border-radius:10px;padding:12px 16px;margin:0 0 18px;"
        "background:#fafcff'>"
        "<div style='font-size:16px;font-weight:bold;margin:0 0 8px;color:#1f5f99'>%s</div>%s</div>"
        % (html.escape(header), "".join(html_parts)))
    text = header + "\n" + "\n".join(text_lines)
    return {"html": html_body, "text": text, "date": now}


def save_brief(brief, out_dir=None):
    out_dir = out_dir or R.REPORT_DIR
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, "brief-" + brief["date"].strftime("%Y%m%d") + ".md")
    with open(path, "w", encoding="utf-8") as f:
        f.write("# " + brief["date"].strftime("%Y-%m-%d %H:%M") + " 每日简报\n\n")
        f.write(brief["text"])
        f.write("\n")
    return path
