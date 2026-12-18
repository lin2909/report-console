#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""report-console — 运行在手机上的本地日报控制台（Python 标准库 HTTP 服务）"""

import argparse
import base64
import datetime
try:
    import fcntl
except Exception:  # Windows 本地开发/测试环境
    fcntl = None
import hashlib
import hmac
import html
import json
import mimetypes
import os
import re
import secrets
import subprocess
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

APP_DIR = os.path.dirname(os.path.abspath(__file__))
PARENT_DIR = os.path.dirname(APP_DIR)
STATIC_DIR = os.path.join(APP_DIR, "static")


def _version():
    for p in (os.path.join(APP_DIR, "VERSION"), os.path.join(PARENT_DIR, "VERSION")):
        try:
            with open(p, "r", encoding="utf-8-sig") as f:
                return f.read().strip()
        except Exception:
            pass
    return "0.0.0"


VERSION = _version()
ROOT = os.environ.get("REPORT_ROOT") or ("/root/dsh-report" if os.path.isdir("/root/dsh-report") else PARENT_DIR)
CONFIG_DIR = os.path.join(ROOT, "config")
SCRIPTS_DIR = os.path.join(ROOT, "scripts")
DATA_DIR = os.path.join(ROOT, "data")
LOG_DIR = os.path.join(ROOT, "logs")
BACKUP_DIR = os.path.join(LOG_DIR, "config-backups")
TERMUX_HOME = os.environ.get("TERMUX_HOME") or ("/data/data/com.termux/files/home" if os.path.isdir("/data/data/com.termux/files/home") else "")
SCHED_LOCK = os.path.join(TERMUX_HOME, ".dsh-scheduler.lock") if TERMUX_HOME else os.path.join(ROOT, ".console-run.lock")

PATHS = {
    "schedule": os.path.join(CONFIG_DIR, "schedule.json"),
    "report": os.path.join(CONFIG_DIR, "report.json"),
    "brief": os.path.join(CONFIG_DIR, "brief.json"),
    "watchlist": os.path.join(CONFIG_DIR, "watchlist.json"),
    "reminders": os.path.join(CONFIG_DIR, "reminders.json"),
    "sources": os.path.join(SCRIPTS_DIR, "market-digest", "config.json"),
    "mail": os.path.join(SCRIPTS_DIR, "news-digest", "mail.json"),
    "llm": os.path.join(SCRIPTS_DIR, "market-digest", "llm.json"),
    "console": os.path.join(CONFIG_DIR, "console.json"),
}

DEFAULT_SCHEDULE = {
    "archive": {"enabled": True, "minute": 5},
    "digest_am": {"enabled": True, "time": "08:00", "brief": True},
    "digest_noon": {"enabled": True, "time": "12:00", "brief": False},
    "signal": {"enabled": True, "time": "15:40"},
    "weekly": {"enabled": True, "weekday": 6, "time": "20:00"},
    "netprobe": {"enabled": True, "every_minutes": 10},
    "watch": {"enabled": True, "every_minutes": 30, "start_hour": 8, "end_hour": 24},
}
DEFAULT_REPORT = {
    "digest": {"per_section": 10, "window_hours": 12, "min_confidence": 0.4,
               "title": "全领域热点与股市影响", "send_mail": True},
    "weekly": {"days": 7, "min_confidence": 0.6, "send_mail": True},
}
DEFAULT_BRIEF = {
    "location": {"city": "示例城市", "latitude": 39.9042, "longitude": 116.4074},
    "modules": {"weather": True, "calendar": True, "watchlist": True, "fx": True,
                "commodities": True, "rates": True, "netprobe": True},
    "reminders_file": "config/reminders.json",
    "calendar_ics": "config/calendar.ics",
    "calendar_url": "",
    "include_netprobe": True,
}

RUNS = {}
RUNS_LOCK = threading.Lock()

LOG_FILES = {
    "market-digest": os.path.join(LOG_DIR, "market-digest.log"),
    "archive-news": os.path.join(LOG_DIR, "archive-news.log"),
    "market-signal": os.path.join(LOG_DIR, "market-signal.log"),
    "weekly-report": os.path.join(LOG_DIR, "weekly-report.log"),
    "watch-alert": os.path.join(LOG_DIR, "watch-alert.log"),
    "netprobe": os.path.join(LOG_DIR, "netprobe.log"),
    "scheduler": os.path.join(TERMUX_HOME, "dsh-scheduler.log") if TERMUX_HOME else "",
    "scheduler-err": os.path.join(TERMUX_HOME, "dsh-scheduler.err") if TERMUX_HOME else "",
    "cron": os.path.join(TERMUX_HOME, "dsh-report-cron.log") if TERMUX_HOME else "",
    "console": os.path.join(TERMUX_HOME, "console.log") if TERMUX_HOME else os.path.join(LOG_DIR, "console.log"),
}


class ApiError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def log(msg):
    print("[%s] %s" % (datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), msg), flush=True)


def read_json(path, default=None):
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    except Exception:
        return default


def write_json(path, obj, backup=True):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if backup and os.path.exists(path):
        try:
            os.makedirs(BACKUP_DIR, exist_ok=True)
            base = os.path.basename(path)
            stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
            dst = os.path.join(BACKUP_DIR, base + "." + stamp + ".bak")
            with open(path, "rb") as src, open(dst, "wb") as out:
                out.write(src.read())
            # 每个文件只保留最近 15 份
            olds = sorted([x for x in os.listdir(BACKUP_DIR) if x.startswith(base + ".")], reverse=True)
            for x in olds[15:]:
                try:
                    os.remove(os.path.join(BACKUP_DIR, x))
                except Exception:
                    pass
        except Exception:
            pass
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def console_cfg():
    cfg = read_json(PATHS["console"], {}) or {}
    if not isinstance(cfg, dict):
        cfg = {}
    if not cfg.get("session_secret"):
        cfg["session_secret"] = secrets.token_urlsafe(32)
        try:
            write_json(PATHS["console"], cfg)
        except Exception:
            pass
    cfg.setdefault("pin", "")
    cfg.setdefault("host", "0.0.0.0")
    cfg.setdefault("port", 8787)
    return cfg


def session_token(secret):
    return hmac.new(str(secret).encode("utf-8"), b"report-console-session-v1", hashlib.sha256).hexdigest()


def normalize_list(value):
    if value is None:
        return []
    if isinstance(value, str):
        return [x.strip() for x in re.split(r"[,;\s\n]+", value) if x.strip()]
    if isinstance(value, list):
        return [str(x).strip() for x in value if str(x).strip()]
    return []


def _time_ok(v):
    return bool(re.match(r"^([01]\d|2[0-3]):[0-5]\d$", str(v)))


def validate_schedule(s):
    if not isinstance(s, dict):
        raise ApiError("schedule 必须是对象")
    out = {}
    for key, default in DEFAULT_SCHEDULE.items():
        cur = s.get(key)
        if not isinstance(cur, dict):
            cur = {}
        d = dict(default)
        d.update(cur)
        if key == "archive":
            try:
                d["minute"] = int(d.get("minute", 5))
            except Exception:
                raise ApiError("archive.minute 必须是 0-59 的整数")
            if not 0 <= d["minute"] <= 59:
                raise ApiError("archive.minute 必须是 0-59 的整数")
            d["enabled"] = bool(d.get("enabled", True))
        elif key in ("digest_am", "digest_noon", "signal", "weekly"):
            if not _time_ok(d.get("time")):
                raise ApiError("%s.time 需要 HH:MM 格式" % key)
            d["enabled"] = bool(d.get("enabled", True))
            if key in ("digest_am", "digest_noon"):
                d["brief"] = bool(d.get("brief", default.get("brief", False)))
            if key == "weekly":
                try:
                    d["weekday"] = int(d.get("weekday", 6))
                except Exception:
                    raise ApiError("weekly.weekday 必须是 0-6 的整数")
                if not 0 <= d["weekday"] <= 6:
                    raise ApiError("weekly.weekday 必须是 0-6（0=周一，6=周日）")
            d = {"enabled": d["enabled"], "time": d["time"], **{k: v for k, v in d.items() if k not in ("enabled", "time")}}
        elif key in ("netprobe", "watch"):
            try:
                d["every_minutes"] = int(d.get("every_minutes", default.get("every_minutes", 10)))
            except Exception:
                raise ApiError("%s.every_minutes 必须是正整数" % key)
            if not 1 <= d["every_minutes"] <= 1440:
                raise ApiError("%s.every_minutes 需要在 1-1440 之间" % key)
            d["enabled"] = bool(d.get("enabled", True))
            if key == "watch":
                try:
                    d["start_hour"] = int(d.get("start_hour", 8))
                    d["end_hour"] = int(d.get("end_hour", 24))
                except Exception:
                    raise ApiError("watch 的 start_hour/end_hour 必须是整数")
                if not (0 <= d["start_hour"] <= 23 and 1 <= d["end_hour"] <= 24 and d["start_hour"] < d["end_hour"]):
                    raise ApiError("watch 的检查时段需要 0<=start<end<=24")
        out[key] = d
    return out


def validate_report(r):
    if not isinstance(r, dict):
        raise ApiError("report 必须是对象")
    out = {}
    d = (r.get("digest") if isinstance(r.get("digest"), dict) else {}) or {}
    w = (r.get("weekly") if isinstance(r.get("weekly"), dict) else {}) or {}
    try:
        per = int(d.get("per_section", 10))
        win = float(d.get("window_hours", 12))
        conf = float(d.get("min_confidence", 0.4))
        if not (1 <= per <= 50 and 1 <= win <= 72 and 0 <= conf <= 1):
            raise ValueError
    except Exception:
        raise ApiError("digest 参数超出范围")
    try:
        days = int(w.get("days", 7))
        wconf = float(w.get("min_confidence", 0.6))
        if not (1 <= days <= 31 and 0 <= wconf <= 1):
            raise ValueError
    except Exception:
        raise ApiError("weekly 参数超出范围")
    out["digest"] = {"per_section": per, "window_hours": win, "min_confidence": conf,
                     "title": str(d.get("title", "全领域热点与股市影响"))[:120],
                     "send_mail": bool(d.get("send_mail", True))}
    out["weekly"] = {"days": days, "min_confidence": wconf, "send_mail": bool(w.get("send_mail", True))}
    return out


def validate_brief(b):
    if not isinstance(b, dict):
        raise ApiError("brief 必须是对象")
    out = dict(b)
    loc = b.get("location") or {}
    try:
        lat = float(loc.get("latitude"))
        lon = float(loc.get("longitude"))
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise ValueError
    except Exception:
        raise ApiError("location 经纬度无效")
    out["location"] = {"city": str(loc.get("city") or "")[:50], "latitude": lat, "longitude": lon}
    mods = b.get("modules") or {}
    out["modules"] = {k: bool(mods.get(k, True)) for k in
                      ("weather", "calendar", "watchlist", "fx", "commodities", "rates", "netprobe")}
    out["reminders_file"] = str(b.get("reminders_file") or "config/reminders.json")
    out["calendar_ics"] = str(b.get("calendar_ics") or "config/calendar.ics")
    out["calendar_url"] = str(b.get("calendar_url") or "").strip()[:500]
    out["include_netprobe"] = bool(b.get("include_netprobe", True))
    return out


def validate_mail(m, old):
    if not isinstance(m, dict):
        raise ApiError("收件人配置必须是对象")
    out = dict(old or {})
    out["smtp"] = str(m.get("smtp") if m.get("smtp") is not None else out.get("smtp", "")).strip()
    if not out["smtp"]:
        raise ApiError("SMTP 服务器不能为空")
    try:
        port = int(m.get("port", out.get("port", 587)))
        if not 1 <= port <= 65535:
            raise ValueError
    except Exception:
        raise ApiError("SMTP 端口无效")
    out["port"] = port
    out["user"] = str(m.get("user") if m.get("user") is not None else out.get("user", "")).strip()
    if not out["user"]:
        raise ApiError("发件邮箱不能为空")
    code = m.get("code")
    if code is not None and str(code).strip():
        out["code"] = str(code).strip()
    out["to"] = normalize_list(m.get("to") if "to" in m else out.get("to"))
    out["cc"] = normalize_list(m.get("cc") if "cc" in m else out.get("cc"))
    out["bcc"] = normalize_list(m.get("bcc") if "bcc" in m else out.get("bcc"))
    if not out["to"]:
        raise ApiError("至少需要一个收件人")
    out["from_name"] = str(m.get("from_name") if m.get("from_name") is not None else out.get("from_name", "全领域热点"))[:60]
    return out


def validate_llm(m, old):
    if not isinstance(m, dict):
        raise ApiError("AI 配置必须是对象")
    out = dict(old or {})
    out["baseUrl"] = str(m.get("baseUrl") if m.get("baseUrl") is not None else out.get("baseUrl", "")).strip()
    out["model"] = str(m.get("model") if m.get("model") is not None else out.get("model", "")).strip()
    if not out["baseUrl"] or not out["model"]:
        raise ApiError("baseUrl 与 model 不能为空")
    key = m.get("apiKey")
    if key is not None and str(key).strip():
        out["apiKey"] = str(key).strip()
    out["python"] = str(m.get("python") or out.get("python") or "/root/dsh-report/.venv/bin/python")
    return out


def validate_watchlist(w):
    if not isinstance(w, dict):
        raise ApiError("watchlist 必须是对象")
    for k in ("stocks", "fx", "commodities", "rates"):
        if k in w and not isinstance(w[k], list):
            raise ApiError("%s 必须是数组" % k)
        if k in w:
            for it in w[k]:
                if not isinstance(it, dict):
                    raise ApiError("%s 的每一项必须是对象" % k)
                if k == "rates":
                    if not it.get("key"):
                        raise ApiError("rates 每项需要 key")
                elif not it.get("symbol"):
                    raise ApiError("%s 每项需要 symbol" % k)
    return w


def validate_reminders(r):
    if not isinstance(r, dict):
        raise ApiError("reminders 必须是对象")
    for k in ("events", "daily", "weekly"):
        if k in r and not isinstance(r[k], list):
            raise ApiError("%s 必须是数组" % k)
    return r


def validate_sources(s):
    if not isinstance(s, dict) or not isinstance(s.get("sources"), list):
        raise ApiError("sources 配置必须包含 sources 数组")
    for src in s["sources"]:
        if not isinstance(src, dict):
            raise ApiError("sources 每项必须是对象")
        for key in ("name", "url", "section"):
            if not src.get(key):
                raise ApiError("source 缺少字段: " + key)
        if "enabled" in src and not isinstance(src["enabled"], bool):
            raise ApiError("source.enabled 必须是 true/false")
    if "impactRules" in s and not isinstance(s["impactRules"], list):
        raise ApiError("impactRules 必须是数组")
    return s


def mask_mail(m):
    out = dict(m or {})
    out["has_code"] = bool(out.get("code"))
    out["code"] = ""
    out["has_secret"] = bool(out.get("code"))
    return out


def mask_llm(m):
    out = dict(m or {})
    out["has_apiKey"] = bool(out.get("apiKey"))
    out["apiKey"] = ""
    return out


# --------------------------------------------------------------------------- #
# 状态、健康、日志
# --------------------------------------------------------------------------- #
def _read_text(path):
    try:
        with open(path, "rb") as f:
            return f.read().decode("utf-8", "ignore").strip()
    except Exception:
        return ""


def read_system_health():
    if TERMUX_HOME:
        b = read_json(os.path.join(TERMUX_HOME, "battery.json"), None)
        if isinstance(b, dict) and b.get("percentage") is not None:
            return {"battery": b.get("percentage"), "temperature_c": b.get("temperature"),
                    "charge_status": b.get("status") or b.get("plugged")}
    capacity = _read_text("/sys/class/power_supply/battery/capacity")
    temp = _read_text("/sys/class/power_supply/battery/temp")
    status = _read_text("/sys/class/power_supply/battery/status")
    out = {"battery": None, "temperature_c": None, "charge_status": status or None}
    try:
        out["battery"] = int(float(capacity))
    except Exception:
        pass
    try:
        t = int(float(temp))
        out["temperature_c"] = round(t / 10.0, 1) if t > 100 else float(t)
    except Exception:
        pass
    return out


def read_net_summary(hours=24):
    path = os.path.join(DATA_DIR, "netprobe.csv")
    try:
        import csv
        since = datetime.datetime.now() - datetime.timedelta(hours=hours)
        count = abnormal = 0
        dns = []
        last = None
        with open(path, "r", encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                try:
                    ts = datetime.datetime.strptime(row.get("ts", ""), "%Y-%m-%d %H:%M:%S")
                except Exception:
                    continue
                if ts < since:
                    continue
                count += 1
                if row.get("status") != "ok":
                    abnormal += 1
                try:
                    dns.append(float(row.get("dns_avg_ms")))
                except Exception:
                    pass
                last = row.get("status")
        return {"count": count, "abnormal": abnormal,
                "dns_avg_ms": (sum(dns) / len(dns)) if dns else None,
                "last_status": last}
    except Exception:
        return {"count": 0, "abnormal": 0, "dns_avg_ms": None, "last_status": None}


def read_scheduler_state():
    if not TERMUX_HOME:
        return {}
    return read_json(os.path.join(TERMUX_HOME, "dsh-schedule-state.json"), {}) or {}


def tail_file(path, n=120):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
        return [x.rstrip("\n") for x in lines[-n:]]
    except Exception:
        return []


def make_status():
    sched_state = read_scheduler_state()
    last_log = tail_file(LOG_FILES["scheduler"], 1)
    return {
        "version": VERSION,
        "time": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "root": ROOT,
        "health": read_system_health(),
        "net": read_net_summary(24),
        "scheduler_state": sched_state,
        "scheduler_last_log": last_log[0] if last_log else "",
        "schedule": read_json(PATHS["schedule"], DEFAULT_SCHEDULE) or DEFAULT_SCHEDULE,
        "auth": bool(console_cfg().get("pin")),
        "has_mail_code": bool((read_json(PATHS["mail"], {}) or {}).get("code")),
    }


# --------------------------------------------------------------------------- #
# 手动运行
# --------------------------------------------------------------------------- #
def build_job_cmd(job):
    sched = validate_schedule(read_json(PATHS["schedule"], DEFAULT_SCHEDULE) or DEFAULT_SCHEDULE)
    rep = validate_report(read_json(PATHS["report"], DEFAULT_REPORT) or DEFAULT_REPORT)

    def digest_args(brief):
        d = rep["digest"]
        args = ["--use-archive"]
        if d["send_mail"]:
            args.append("--mail")
        if brief:
            args.append("--brief")
        args += ["--per-section", str(d["per_section"]), "--window-hours", str(d["window_hours"]),
                 "--min-confidence", str(d["min_confidence"]), "--title", d["title"]]
        return args

    if job == "archive":
        return "scripts/market-digest/archive_news.py", []
    if job == "digest_am":
        return "scripts/market-digest/market_digest.py", digest_args(bool(sched["digest_am"].get("brief", True)))
    if job == "digest_noon":
        return "scripts/market-digest/market_digest.py", digest_args(bool(sched["digest_noon"].get("brief", False)))
    if job == "signal":
        return "scripts/market-signal/market_signal.py", []
    if job == "weekly":
        w = rep["weekly"]
        args = ["--days", str(w["days"]), "--min-confidence", str(w["min_confidence"])]
        if w["send_mail"]:
            args.append("--mail")
        return "scripts/market-digest/weekly_report.py", args
    if job == "netprobe":
        return "scripts/market-digest/netprobe.py", []
    if job == "watch":
        return "scripts/market-digest/watch_alert.py", []
    raise ApiError("未知任务: " + str(job))


def reap_runs():
    with RUNS_LOCK:
        for jid, r in RUNS.items():
            if r.get("status") == "running" and r.get("proc") is not None:
                rc = r["proc"].poll()
                if rc is not None:
                    r["status"] = "done" if rc == 0 else "failed"
                    r["rc"] = rc
                    r["ended"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                    fh = r.pop("lock_fh", None)
                    if fh is not None:
                        try:
                            if fcntl is not None:
                                fcntl.flock(fh, fcntl.LOCK_UN)
                            fh.close()
                        except Exception:
                            pass


def start_job(job):
    script, args = build_job_cmd(job)
    reap_runs()
    with RUNS_LOCK:
        if any(r.get("status") == "running" for r in RUNS.values()):
            raise ApiError("已有手动任务在运行，请稍后再试", 409)
        lock_fh = None
        if fcntl is not None:
            try:
                lock_fh = open(SCHED_LOCK, "w")
                fcntl.flock(lock_fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except Exception:
                if lock_fh is not None:
                    lock_fh.close()
                raise ApiError("调度器当前正在执行任务，请稍后再试", 409)
        os.makedirs(LOG_DIR, exist_ok=True)
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        jid = "%s-%s" % (job, stamp)
        log_path = os.path.join(LOG_DIR, "manual-%s.log" % jid)
        env = os.environ.copy()
        env.setdefault("TZ", "Asia/Shanghai")
        env.setdefault("LANG", "en_US.UTF-8")
        env["PYTHONIOENCODING"] = "utf-8"
        py = sys.executable
        cmd = [py, os.path.join(ROOT, script)] + list(args)
        out = open(log_path, "ab")
        out.write(("\n===== %s manual %s =====\n" % (datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), job)).encode("utf-8"))
        out.flush()
        p = subprocess.Popen(cmd, stdout=out, stderr=subprocess.STDOUT, cwd=ROOT, env=env)
        out.close()
        RUNS[jid] = {"id": jid, "job": job, "status": "running", "started": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                     "ended": None, "log": log_path, "proc": p, "lock_fh": lock_fh}
        # 只保留最近 12 条记录
        ids = list(RUNS.keys())
        for old in ids[:-12]:
            if RUNS[old].get("status") != "running":
                RUNS.pop(old, None)
    log("manual run started: %s (%s)" % (job, jid))
    return {"id": jid, "job": job, "status": "running"}


def send_test_mail():
    mail_cfg = read_json(PATHS["mail"], None)
    if not mail_cfg:
        raise ApiError("还没有保存邮箱配置")
    sys.path.insert(0, os.path.join(SCRIPTS_DIR, "market-digest"))
    import reportlib as R
    body = ("<div style='font-family:Microsoft YaHei,Segoe UI,sans-serif;font-size:14px'>"
            "<b>report-console 测试邮件</b><br>这是通过手机上的控制台发送的一封测试邮件。<br>"
            "时间：%s<br>版本：%s</div>" % (datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), VERSION))
    ok = R.send_mail_html(body, "【报告控制台】测试邮件 " + datetime.datetime.now().strftime("%Y-%m-%d %H:%M"), mail_cfg, log)
    if not ok:
        raise ApiError("发送失败，请查看控制台/服务日志", 500)
    return {"ok": True}


# --------------------------------------------------------------------------- #
# HTTP
# --------------------------------------------------------------------------- #
def json_bytes(obj):
    return json.dumps(obj, ensure_ascii=False).encode("utf-8")


class Handler(BaseHTTPRequestHandler):
    server_version = "report-console/" + VERSION
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        return

    def _auth_ok(self):
        cfg = console_cfg()
        if not cfg.get("pin"):
            return True
        cookies = self.headers.get("Cookie", "")
        token = session_token(cfg.get("session_secret", ""))
        for part in cookies.split(";"):
            if "=" in part:
                k, v = part.strip().split("=", 1)
                if k == "rc_session" and hmac.compare_digest(v, token):
                    return True
        return False

    def _send(self, status, body, ctype="application/json; charset=utf-8", extra_headers=None):
        if isinstance(body, (dict, list)):
            body = json_bytes(body)
        elif isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (extra_headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(body)
        except Exception:
            pass

    def _json_error(self, msg, status=400):
        self._send(status, {"ok": False, "error": str(msg)})

    def _read_body(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except Exception:
            length = 0
        if length > 2 * 1024 * 1024:
            raise ApiError("请求体过大", 413)
        raw = self.rfile.read(length) if length else b""
        if not raw:
            return {}
        try:
            return json.loads(raw.decode("utf-8"))
        except Exception:
            raise ApiError("JSON 解析失败")

    def do_GET(self):
        try:
            self._route_get()
        except ApiError as e:
            self._json_error(e, e.status)
        except Exception as e:
            log("GET error: " + traceback.format_exc())
            self._json_error("内部错误: " + str(e)[:200], 500)

    def do_POST(self):
        try:
            self._route_post()
        except ApiError as e:
            self._json_error(e, e.status)
        except Exception as e:
            log("POST error: " + traceback.format_exc())
            self._json_error("内部错误: " + str(e)[:200], 500)

    # ---- GET ----
    def _route_get(self):
        u = urlparse(self.path)
        path = u.path
        if path == "/api/ping":
            cfg = console_cfg()
            self._send(200, {"ok": True, "version": VERSION, "auth_required": bool(cfg.get("pin"))})
            return
        if path.startswith("/api/"):
            if not self._auth_ok():
                self._json_error("需要登录", 401)
                return
        else:
            self._serve_static(path)
            return
        qs = parse_qs(u.query)
        if path == "/api/status":
            self._send(200, make_status())
        elif path == "/api/schedule":
            self._send(200, validate_schedule(read_json(PATHS["schedule"], DEFAULT_SCHEDULE) or DEFAULT_SCHEDULE))
        elif path == "/api/report":
            self._send(200, validate_report(read_json(PATHS["report"], DEFAULT_REPORT) or DEFAULT_REPORT))
        elif path == "/api/brief":
            b = read_json(PATHS["brief"], DEFAULT_BRIEF) or DEFAULT_BRIEF
            self._send(200, validate_brief(b))
        elif path == "/api/recipients":
            m = read_json(PATHS["mail"], {}) or {}
            self._send(200, {"config": mask_mail(m)})
        elif path == "/api/llm":
            m = read_json(PATHS["llm"], {}) or {}
            self._send(200, mask_llm(m))
        elif path == "/api/watchlist":
            self._send(200, read_json(PATHS["watchlist"], {}) or {})
        elif path == "/api/reminders":
            self._send(200, read_json(PATHS["reminders"], {"events": [], "daily": [], "weekly": []}) or {"events": [], "daily": [], "weekly": []})
        elif path == "/api/sources":
            self._send(200, read_json(PATHS["sources"], {}) or {})
        elif path == "/api/console":
            cfg = console_cfg()
            self._send(200, {"pin_set": bool(cfg.get("pin")), "host": cfg.get("host"), "port": cfg.get("port")})
        elif path == "/api/run":
            reap_runs()
            with RUNS_LOCK:
                runs = []
                for r in RUNS.values():
                    runs.append({k: r.get(k) for k in ("id", "job", "status", "started", "ended", "rc", "log")})
            runs.sort(key=lambda x: x.get("started") or "", reverse=True)
            self._send(200, {"runs": runs})
        elif path == "/api/logs":
            name = (qs.get("name") or ["scheduler"])[0]
            try:
                n = max(10, min(2000, int((qs.get("lines") or ["200"])[0])))
            except Exception:
                n = 200
            if name not in LOG_FILES:
                raise ApiError("未知日志")
            self._send(200, {"name": name, "lines": tail_file(LOG_FILES[name], n)})
        else:
            self._json_error("未找到接口", 404)

    # ---- POST ----
    def _route_post(self):
        path = urlparse(self.path).path
        if path == "/api/login":
            body = self._read_body()
            cfg = console_cfg()
            if not cfg.get("pin") or hmac.compare_digest(str(body.get("pin", "")), str(cfg.get("pin", ""))):
                token = session_token(cfg.get("session_secret", ""))
                hdrs = {"Set-Cookie": "rc_session=%s; Path=/; HttpOnly; SameSite=Lax; Max-Age=2592000" % token}
                self._send(200, {"ok": True}, extra_headers=hdrs)
            else:
                time.sleep(0.4)
                self._json_error("PIN 不正确", 403)
            return
        if path == "/api/logout":
            try:
                self._read_body()
            except Exception:
                pass
            self._send(200, {"ok": True}, extra_headers={"Set-Cookie": "rc_session=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax"})
            return
        if not self._auth_ok():
            self._json_error("需要登录", 401)
            return
        body = self._read_body()
        if path == "/api/schedule":
            self._send(200, {"ok": True, "config": write_and_return(PATHS["schedule"], validate_schedule(body))})
        elif path == "/api/report":
            self._send(200, {"ok": True, "config": write_and_return(PATHS["report"], validate_report(body))})
        elif path == "/api/brief":
            self._send(200, {"ok": True, "config": write_and_return(PATHS["brief"], validate_brief(body))})
        elif path == "/api/recipients":
            old = read_json(PATHS["mail"], {}) or {}
            new = validate_mail(body.get("config") if isinstance(body.get("config"), dict) else body, old)
            write_json(PATHS["mail"], new)
            self._send(200, {"ok": True, "config": mask_mail(new)})
        elif path == "/api/llm":
            old = read_json(PATHS["llm"], {}) or {}
            new = validate_llm(body.get("config") if isinstance(body.get("config"), dict) else body, old)
            write_json(PATHS["llm"], new)
            self._send(200, {"ok": True, "config": mask_llm(new)})
        elif path == "/api/watchlist":
            self._send(200, {"ok": True, "config": write_and_return(PATHS["watchlist"], validate_watchlist(body))})
        elif path == "/api/reminders":
            self._send(200, {"ok": True, "config": write_and_return(PATHS["reminders"], validate_reminders(body))})
        elif path == "/api/sources":
            self._send(200, {"ok": True, "config": write_and_return(PATHS["sources"], validate_sources(body))})
        elif path == "/api/console":
            cfg = console_cfg()
            pin = str(body.get("pin", "")).strip()
            if not 4 <= len(pin) <= 64:
                raise ApiError("PIN 长度需要在 4-64 个字符之间")
            cfg["pin"] = pin
            write_json(PATHS["console"], cfg)
            self._send(200, {"ok": True, "pin_set": True})
        elif path == "/api/run":
            job = str(body.get("job", ""))
            self._send(200, {"ok": True, **start_job(job)})
        elif path == "/api/test-mail":
            self._send(200, send_test_mail())
        else:
            self._json_error("未找到接口", 404)

    def _serve_static(self, path):
        if path in ("/", ""):
            path = "/index.html"
        rel = unquote(path.lstrip("/"))
        if rel.startswith("static/"):
            rel = rel[len("static/"):]
        rel = rel.replace("\\", "/")
        if ".." in rel.split("/"):
            self._send(403, "forbidden", ctype="text/plain; charset=utf-8")
            return
        full = os.path.join(STATIC_DIR, rel.replace("/", os.sep))
        if not os.path.isfile(full):
            self._send(404, "not found", ctype="text/plain; charset=utf-8")
            return
        ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
        try:
            with open(full, "rb") as f:
                data = f.read()
        except Exception:
            self._send(500, "read error", ctype="text/plain; charset=utf-8")
            return
        self._send(200, data, ctype=ctype)


def write_and_return(path, obj):
    write_json(path, obj)
    return obj


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default=None)
    ap.add_argument("--port", type=int, default=None)
    args = ap.parse_args()
    cfg = console_cfg()
    host = args.host or cfg.get("host") or "0.0.0.0"
    port = args.port or int(cfg.get("port") or 8787)
    log("report-console %s starting on http://%s:%s (root=%s, auth=%s)" % (VERSION, host, port, ROOT, bool(cfg.get("pin"))))
    httpd = ThreadingHTTPServer((host, port), Handler)
    httpd.daemon_threads = True
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
