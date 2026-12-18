#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# netprobe.py — 手机端网络探针：网关 ping / DNS / 依赖 HTTP / QQ SMTP
import argparse
import csv
import datetime
import json
import os
import re
import socket
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import reportlib as R  # noqa: E402

CSV_PATH = os.path.join(R.DATA_DIR, "netprobe.csv")
STATE_PATH = os.path.join(R.DATA_DIR, "netprobe_state.json")
LOG = R.Logger(os.path.join(R.LOG_DIR, "netprobe.log"))
GATEWAY = "192.168.1.1"
DNS_HOSTS = ["api.deepseek.com", "qt.gtimg.cn", "smtp.qq.com", "www.chinanews.com.cn"]
HTTP_TARGETS = {
    "deepseek": "https://api.deepseek.com",
    "tencent": "https://qt.gtimg.cn/q=sh000001",
    "news": "http://www.chinanews.com.cn/rss/scroll-news.xml",
    "tuna": "https://mirrors.tuna.tsinghua.edu.cn/",
}
CORE_HTTP = ["deepseek", "tencent", "news"]
FIELDS = ["ts", "gateway_ms", "dns_avg_ms", "dns_fail", "deepseek_ms", "tencent_ms",
          "news_ms", "tuna_ms", "smtp_ms", "status"]


def _ms_ok(v):
    return v is not None and v >= 0


def ping_host(host, timeout=1.5):
    ping_bin = "/system/bin/ping" if os.path.exists("/system/bin/ping") else "ping"
    try:
        p = subprocess.run([ping_bin, "-c", "1", "-W", "1", host],
                           capture_output=True, text=True, timeout=4)
        m = re.search(r"time[=<]([0-9.]+)\s*ms", p.stdout)
        if m:
            return float(m.group(1))
    except Exception:
        pass
    return None


def dns_ms(host):
    t0 = time.time()
    try:
        socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
        return (time.time() - t0) * 1000
    except Exception:
        return None


def http_ms(url, timeout=6):
    import requests
    t0 = time.time()
    try:
        r = requests.get(url, headers={"User-Agent": R.UA}, timeout=timeout, stream=True)
        ms = (time.time() - t0) * 1000
        try:
            r.raw.read(2048, decode_content=True)
        except Exception:
            pass
        ok = r.status_code < 500
        r.close()
        return (ms if ok else None)
    except Exception:
        return None


def smtp_ms(host="smtp.qq.com", port=587, timeout=5):
    t0 = time.time()
    try:
        s = socket.create_connection((host, port), timeout=timeout)
        try:
            s.settimeout(2)
            s.recv(256)
        except Exception:
            pass
        s.close()
        return (time.time() - t0) * 1000
    except Exception:
        return None


def probe_once():
    result = {}
    with ThreadPoolExecutor(max_workers=8) as ex:
        f_gw = ex.submit(ping_host, GATEWAY)
        f_dns = {h: ex.submit(dns_ms, h) for h in DNS_HOSTS}
        f_http = {k: ex.submit(http_ms, u) for k, u in HTTP_TARGETS.items()}
        f_smtp = ex.submit(smtp_ms)
        result["gateway_ms"] = f_gw.result()
        dns_vals = {h: f.result() for h, f in f_dns.items()}
        ok_dns = [v for v in dns_vals.values() if v is not None]
        result["dns_avg_ms"] = (sum(ok_dns) / len(ok_dns)) if ok_dns else None
        result["dns_fail"] = sum(1 for v in dns_vals.values() if v is None)
        for k, f in f_http.items():
            result[k + "_ms"] = f.result()
        result["smtp_ms"] = f_smtp.result()
    ext_fail = sum(1 for k in CORE_HTTP if result.get(k + "_ms") is None)
    ext_fail += 1 if result.get("smtp_ms") is None else 0
    gw_ok = result.get("gateway_ms") is not None
    if (not gw_ok and ext_fail >= 3) or (result.get("dns_fail", 0) >= 3 and ext_fail >= 3):
        status = "down"
    elif (not gw_ok) or ext_fail > 0 or result.get("dns_fail", 0) > 0:
        status = "degraded"
    else:
        status = "ok"
    result["status"] = status
    return result


def append_csv(row):
    os.makedirs(R.DATA_DIR, exist_ok=True)
    exists = os.path.exists(CSV_PATH)
    with open(CSV_PATH, "a", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        if not exists:
            w.writeheader()
        w.writerow({k: row.get(k) for k in FIELDS})


def _load_state():
    if os.path.exists(STATE_PATH):
        try:
            return R.load_json(STATE_PATH)
        except Exception:
            pass
    return {"status": "ok", "outage_start": None, "alert_pending": False, "alert_sent": False}


def _save_state(st):
    os.makedirs(R.DATA_DIR, exist_ok=True)
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=2)
    os.replace(tmp, STATE_PATH)


def _row_html(row, note=""):
    def m(k):
        v = row.get(k)
        return ("%.0f ms" % v) if v is not None else "失败"
    return (
        "<div style='font-family:Microsoft YaHei,Segoe UI,sans-serif;font-size:14px;line-height:1.7'>"
        "<b>网络探针告警</b><br>时间：%s<br>状态：<b>%s</b><br>"
        "网关 %s：%s<br>DNS 平均：%s，失败 %s/%d<br>"
        "DeepSeek API：%s<br>腾讯行情：%s<br>新闻源（中新网 RSS）：%s<br>QQ SMTP：%s<br>"
        "清华镜像：%s<br>%s</div>" % (
            row.get("ts"), row.get("status"),
            GATEWAY, m("gateway_ms"),
            ("%.0f ms" % row["dns_avg_ms"]) if row.get("dns_avg_ms") is not None else "—",
            row.get("dns_fail", 0), len(DNS_HOSTS),
            m("deepseek_ms"), m("tencent_ms"), m("news_ms"), m("smtp_ms"), m("tuna_ms"),
            note)
    )


def handle_alerts(row, mail_cfg):
    st = _load_state()
    prev = st.get("status", "ok")
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    status = row.get("status")
    note = ""
    if status != "ok":
        if prev == "ok":
            st["outage_start"] = now
            st["alert_pending"] = True
            st["alert_sent"] = False
        if st.get("alert_pending") and not st.get("alert_sent"):
            subj = "【网络告警】手机探针检测到网络%s %s" % ("中断" if status == "down" else "异常", now)
            html_body = _row_html(row, "提示：若手机已切到移动数据，请检查家庭路由/光猫/Wi-Fi。"
                                        "<br>恢复后会自动再发一封恢复通知。")
            ok = R.send_mail_html(html_body, subj, mail_cfg, LOG)
            if ok:
                st["alert_sent"] = True
                st["alert_pending"] = False
                st["last_alert"] = now
    else:
        if prev in ("degraded", "down") or st.get("outage_start"):
            start = st.get("outage_start")
            dur = ""
            if start:
                try:
                    d0 = datetime.datetime.strptime(start, "%Y-%m-%d %H:%M:%S")
                    d1 = datetime.datetime.strptime(now, "%Y-%m-%d %H:%M:%S")
                    mins = int((d1 - d0).total_seconds() // 60)
                    dur = "，持续约 %d 分钟" % mins
                except Exception:
                    pass
            subj = "【网络恢复】手机探针恢复正常 %s" % now
            html_body = _row_html(row, "网络已恢复%s。已发送过告警：%s。" % (
                dur, "是" if st.get("alert_sent") else "否（断网期间邮件未发出）"))
            R.send_mail_html(html_body, subj, mail_cfg, LOG)
        st["outage_start"] = None
        st["alert_pending"] = False
        st["alert_sent"] = False
    st["status"] = status
    st["last_probe"] = now
    _save_state(st)


def summarize(hours=24):
    if not os.path.exists(CSV_PATH):
        return {"count": 0, "abnormal": 0, "dns_avg_ms": None, "last_status": None}
    since = datetime.datetime.now() - datetime.timedelta(hours=hours)
    count = abnormal = 0
    dns_vals = []
    last_status = None
    try:
        with open(CSV_PATH, "r", encoding="utf-8-sig", newline="") as f:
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
                    dns_vals.append(float(row.get("dns_avg_ms")))
                except Exception:
                    pass
                last_status = row.get("status")
    except Exception:
        pass
    return {"count": count, "abnormal": abnormal,
            "dns_avg_ms": (sum(dns_vals) / len(dns_vals)) if dns_vals else None,
            "last_status": last_status}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-alert", action="store_true")
    ap.add_argument("--summary", action="store_true")
    args = ap.parse_args()
    if args.summary:
        print(json.dumps(summarize(24), ensure_ascii=False))
        return 0
    now = datetime.datetime.now()
    row = probe_once()
    row["ts"] = now.strftime("%Y-%m-%d %H:%M:%S")
    append_csv(row)
    LOG("[netprobe] status=%s gw=%s dns_avg=%s fail=%s deepseek=%s tencent=%s news=%s smtp=%s" % (
        row["status"], row.get("gateway_ms"), row.get("dns_avg_ms"), row.get("dns_fail"),
        row.get("deepseek_ms"), row.get("tencent_ms"), row.get("news_ms"), row.get("smtp_ms")))
    if not args.no_alert:
        try:
            mail_cfg = R.load_json(R.MAIL_CFG_PATH)
            handle_alerts(row, mail_cfg)
        except Exception as e:
            LOG("[netprobe] 告警处理失败: " + str(e)[:200])
    return 0


if __name__ == "__main__":
    sys.exit(main())
