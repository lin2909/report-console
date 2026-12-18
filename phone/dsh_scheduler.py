#!/data/data/com.termux/files/usr/bin/python
# -*- coding: utf-8 -*-
# dsh_scheduler.py — 手机端任务调度器（Termux 原生 Python，只用标准库）
# 由 cron（每 5 分钟）和 termux-job-scheduler（每 15 分钟，persistent）共同触发；用文件锁防重复。
# 任务真正在 Ubuntu proot 里的 /root/dsh-report 运行。
# 调度与日报参数来自 /root/dsh-report/config/schedule.json 和 report.json。

import datetime
import fcntl
import json
import os
import subprocess
import sys
import time

HOME = os.environ.get("HOME", "/data/data/com.termux/files/home")
PREFIX = os.environ.get("PREFIX", "/data/data/com.termux/files/usr")
STATE_PATH = os.path.join(HOME, "dsh-schedule-state.json")
LOCK_PATH = os.path.join(HOME, ".dsh-scheduler.lock")
SCHED_LOG = os.path.join(HOME, "dsh-scheduler.log")
JOB_LOG = os.path.join(HOME, "dsh-report-cron.log")
PROOT = os.path.join(PREFIX, "bin", "proot-distro")
PY = "/root/dsh-report/.venv/bin/python"
ROOT = "/root/dsh-report"
CONFIG_ROOT_TERMUX = os.environ.get(
    "REPORT_CONFIG_ROOT",
    os.path.join(PREFIX, "var/lib/proot-distro/containers/ubuntu/rootfs/root/dsh-report"),
)
SCHEDULE_PATH = os.path.join(CONFIG_ROOT_TERMUX, "config", "schedule.json")
REPORT_CFG_PATH = os.path.join(CONFIG_ROOT_TERMUX, "config", "report.json")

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

ENV = os.environ.copy()
ENV.update({
    "HOME": HOME,
    "PREFIX": PREFIX,
    "PATH": PREFIX + "/bin:/system/bin:" + ENV.get("PATH", ""),
    "TZ": "Asia/Shanghai",
    "LANG": "en_US.UTF-8",
    "PYTHONIOENCODING": "utf-8",
})


def log(msg):
    line = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S") + "  " + str(msg)
    try:
        with open(SCHED_LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass
    print(line, flush=True)


def load_state():
    try:
        with open(STATE_PATH, "r", encoding="utf-8") as f:
            st = json.load(f)
        if isinstance(st, dict):
            return st
    except Exception:
        pass
    return {}


def save_state(st):
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=2)
    os.replace(tmp, STATE_PATH)


def _merge(default, loaded):
    out = {}
    for k, v in default.items():
        if isinstance(v, dict):
            d = dict(v)
            if isinstance(loaded, dict) and isinstance(loaded.get(k), dict):
                d.update(loaded[k])
            out[k] = d
        else:
            out[k] = loaded.get(k, v) if isinstance(loaded, dict) else v
    return out


def load_settings():
    schedule = dict(DEFAULT_SCHEDULE)
    report = dict(DEFAULT_REPORT)
    try:
        with open(SCHEDULE_PATH, "r", encoding="utf-8") as f:
            schedule = _merge(DEFAULT_SCHEDULE, json.load(f))
    except Exception:
        pass
    try:
        with open(REPORT_CFG_PATH, "r", encoding="utf-8") as f:
            report = _merge(DEFAULT_REPORT, json.load(f))
    except Exception:
        pass
    return schedule, report


def run_proot(script, args=(), timeout=2400):
    cmd = [PROOT, "login", "ubuntu", "--", PY, ROOT + "/" + script] + list(args)
    try:
        with open(JOB_LOG, "a", encoding="utf-8") as f:
            f.write("\n===== %s start %s =====\n" % (
                datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), " ".join(cmd)))
            f.flush()
            try:
                p = subprocess.run(cmd, stdout=f, stderr=subprocess.STDOUT, env=ENV, timeout=timeout)
                rc = p.returncode
            except subprocess.TimeoutExpired:
                rc = 124
                f.write("TIMEOUT after %ss\n" % timeout)
            except Exception as e:
                rc = 1
                f.write("EXCEPTION: " + str(e) + "\n")
            f.write("===== %s end rc=%s =====\n" % (
                datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), rc))
        return rc
    except Exception as e:
        log("run_proot log error: " + str(e)[:200])
        return 1


def digest_args(cfg, brief):
    d = cfg.get("digest") or {}
    args = ["--use-archive"]
    if d.get("send_mail", True):
        args.append("--mail")
    if brief:
        args.append("--brief")
    args += ["--per-section", str(int(d.get("per_section", 10))),
             "--window-hours", str(d.get("window_hours", 12)),
             "--min-confidence", str(d.get("min_confidence", 0.4)),
             "--title", str(d.get("title", "全领域热点与股市影响"))]
    return args


def weekly_args(cfg):
    w = cfg.get("weekly") or {}
    args = []
    if w.get("send_mail", True):
        args.append("--mail")
    args += ["--days", str(int(w.get("days", 7))),
             "--min-confidence", str(w.get("min_confidence", 0.6))]
    return args


def main():
    lock_f = open(LOCK_PATH, "w")
    try:
        fcntl.flock(lock_f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except Exception:
        print("another scheduler instance is running; skip", flush=True)
        return 0

    now = datetime.datetime.now()
    today = now.strftime("%Y-%m-%d")
    hour_key = now.strftime("%Y-%m-%d %H")
    hm = now.strftime("%H:%M")
    epoch = time.time()
    st = load_state()
    attempts = st.setdefault("attempts", {})
    sched, report_cfg = load_settings()

    arch = sched.get("archive") or {}
    am_cfg = sched.get("digest_am") or {}
    noon_cfg = sched.get("digest_noon") or {}
    sig_cfg = sched.get("signal") or {}
    weekly_cfg = sched.get("weekly") or {}
    probe_cfg = sched.get("netprobe") or {}
    watch_cfg = sched.get("watch") or {}

    archive_due = bool(arch.get("enabled", True)) and now.minute >= int(arch.get("minute", 5)) \
        and st.get("archive_hour") != hour_key
    am_due = bool(am_cfg.get("enabled", True)) and hm >= str(am_cfg.get("time", "08:00")) \
        and st.get("digest_am_date") != today
    noon_due = bool(noon_cfg.get("enabled", True)) and hm >= str(noon_cfg.get("time", "12:00")) \
        and st.get("digest_noon_date") != today
    if am_due and noon_due:
        # 早晨和中午都错过了：跳过早晨，只补中午那份
        st["digest_am_date"] = today
        am_due = False
        save_state(st)
        log("skip morning digest (noon also due)")
    signal_due = bool(sig_cfg.get("enabled", True)) and hm >= str(sig_cfg.get("time", "15:40")) \
        and st.get("signal_date") != today
    weekly_due = bool(weekly_cfg.get("enabled", True)) and now.weekday() == int(weekly_cfg.get("weekday", 6)) \
        and hm >= str(weekly_cfg.get("time", "20:00")) and st.get("weekly_date") != today
    if bool(probe_cfg.get("enabled", True)):
        gap = max(60, int(probe_cfg.get("every_minutes", 10)) * 60 - 60)
        netprobe_due = (epoch - float(st.get("netprobe_last") or 0)) >= gap
    else:
        netprobe_due = False
    if bool(watch_cfg.get("enabled", True)) and int(watch_cfg.get("start_hour", 8)) <= now.hour < int(watch_cfg.get("end_hour", 24)):
        gap = max(60, int(watch_cfg.get("every_minutes", 30)) * 60 - 60)
        watch_due = (epoch - float(st.get("watch_last") or 0)) >= gap
    else:
        watch_due = False

    jobs = []
    if netprobe_due:
        jobs.append(("netprobe", ["scripts/market-digest/netprobe.py"], None))
    if archive_due:
        jobs.append(("archive", ["scripts/market-digest/archive_news.py"], hour_key))
    if am_due:
        jobs.append(("digest_am", ["scripts/market-digest/market_digest.py"] + digest_args(report_cfg, bool(am_cfg.get("brief", True))), today))
    if noon_due:
        jobs.append(("digest_noon", ["scripts/market-digest/market_digest.py"] + digest_args(report_cfg, bool(noon_cfg.get("brief", False))), today))
    if signal_due:
        jobs.append(("signal", ["scripts/market-signal/market_signal.py"], today))
    if weekly_due:
        jobs.append(("weekly", ["scripts/market-digest/weekly_report.py"] + weekly_args(report_cfg), today))
    if watch_due:
        jobs.append(("watch", ["scripts/market-digest/watch_alert.py"], None))

    if "--check" in sys.argv:
        log("check: " + (", ".join(j[0] for j in jobs) if jobs else "no due jobs"))
        return 0

    if not jobs:
        log("no due jobs")
        return 0

    for name, script_args, markval in jobs:
        script = script_args[0]
        args = list(script_args[1:])
        attempt_key = name + ":" + (markval if markval is not None else str(int(epoch // 900)))
        attempts[attempt_key] = int(attempts.get(attempt_key, 0)) + 1
        log("start %s (attempt %d)" % (name, attempts[attempt_key]))
        rc = run_proot(script, args, timeout=2400 if name in ("digest_am", "digest_noon", "archive") else 1200)
        log("end %s rc=%s" % (name, rc))
        succeeded = (rc == 0) or (attempts[attempt_key] >= 3)
        if name == "archive":
            if succeeded:
                st["archive_hour"] = markval
        elif name == "digest_am":
            if succeeded:
                st["digest_am_date"] = markval
        elif name == "digest_noon":
            if succeeded:
                st["digest_noon_date"] = markval
        elif name == "signal":
            if succeeded:
                st["signal_date"] = markval
        elif name == "weekly":
            if succeeded:
                st["weekly_date"] = markval
        elif name == "netprobe":
            st["netprobe_last"] = epoch
        elif name == "watch":
            st["watch_last"] = epoch
        if len(attempts) > 80:
            for k in list(attempts.keys())[:-40]:
                attempts.pop(k, None)
        save_state(st)
    return 0


if __name__ == "__main__":
    sys.exit(main())
