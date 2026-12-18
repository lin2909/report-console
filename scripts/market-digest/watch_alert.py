#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# watch_alert.py — 自选股/ETF/汇率/商品/利率阈值提醒
import argparse
import datetime
import html
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import reportlib as R  # noqa: E402
import watchlib as W  # noqa: E402

STATE_PATH = os.path.join(R.DATA_DIR, "watch_state.json")
LOG = R.Logger(os.path.join(R.LOG_DIR, "watch-alert.log"))


def load_state():
    if os.path.exists(STATE_PATH):
        try:
            st = R.load_json(STATE_PATH)
            st.setdefault("alerts", {})
            return st
        except Exception:
            pass
    return {"alerts": {}}


def save_state(st):
    os.makedirs(R.DATA_DIR, exist_ok=True)
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        import json
        json.dump(st, f, ensure_ascii=False, indent=2)
    os.replace(tmp, STATE_PATH)


def pct_span(v):
    try:
        v = float(v)
    except Exception:
        return "—"
    color = "#c0392b" if v > 0 else ("#27ae60" if v < 0 else "#888")
    return "<span style='color:%s;font-weight:bold'>%+.2f%%</span>" % (color, v)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=None)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    now = datetime.datetime.now()
    today = now.date().isoformat()
    cfg = W.load_watchlist(args.config)
    groups = W.fetch_groups(cfg)
    rates = W.load_rates()
    state = load_state()
    today_alerts = state.setdefault("alerts", {})
    alerts = []

    hm = now.strftime("%H:%M")
    trading = now.weekday() < 5 and ("09:25" <= hm <= "15:10")
    for group, rows in groups.items():
        if group == "stocks" and not trading:
            continue
        for r in rows:
            ap = r.get("alert_pct")
            pct = r.get("pct")
            if ap is None or pct is None:
                continue
            try:
                if abs(float(pct)) < float(ap):
                    continue
            except Exception:
                continue
            key = r["symbol"]
            if today_alerts.get(key) == today:
                continue
            alerts.append({
                "kind": group, "name": r.get("name"), "symbol": key,
                "price": r.get("price"), "pct": pct, "threshold": ap,
                "unit": r.get("unit", ""),
            })
            today_alerts[key] = today

    values = (rates or {}).get("values") or {}
    chg = (rates or {}).get("chg_bp") or {}
    rdate = (rates or {}).get("date") or today
    for item in cfg.get("rates", []):
        key = item.get("key")
        bp = chg.get(key)
        th = item.get("alert_bp")
        if bp is None or th is None:
            continue
        try:
            if abs(float(bp)) < float(th):
                continue
        except Exception:
            continue
        akey = "rate:" + str(key)
        if today_alerts.get(akey) == rdate:
            continue
        alerts.append({
            "kind": "rate", "name": item.get("name"), "symbol": akey,
            "price": values.get(key), "pct": bp, "threshold": th, "unit": "bp",
        })
        today_alerts[akey] = rdate

    if not alerts:
        save_state(state)
        return 0
    by_kind = {"stocks": "自选", "fx": "汇率", "commodities": "商品", "rate": "利率"}
    rows_html = []
    for a in alerts:
        if a["kind"] == "rate":
            val = ("%.2f%%" % float(a["price"])) if a.get("price") is not None else "—"
            move = "（较上期 %+.1fbp，阈值 ±%s bp）" % (float(a["pct"]), a["threshold"])
        else:
            val = ("%.2f" % float(a["price"])) if a.get("price") is not None else "—"
            if a.get("unit"):
                val += " " + html.escape(a["unit"])
            move = "（%s，阈值 ±%s%%）" % (pct_span(a["pct"]), a["threshold"])
        rows_html.append("<tr><td style='padding:3px 10px 3px 0;color:#777'>%s</td><td style='padding:3px 10px 3px 0'><b>%s</b></td><td style='padding:3px 10px 3px 0'>%s</td><td style='padding:3px 0'>%s</td></tr>" % (
            by_kind.get(a["kind"], a["kind"]), html.escape(a["name"] or ""), val, move))
        LOG("[提醒] %s %s 现值=%s 变动=%s 阈值=%s" % (a["kind"], a["name"], a["price"], a["pct"], a["threshold"]))
    subject = "【自选提醒】"
    if len(alerts) == 1:
        a = alerts[0]
        if a["kind"] == "rate":
            subject += "%s %+.1fbp" % (a["name"], float(a["pct"]))
        else:
            subject += "%s %+.2f%%" % (a["name"], float(a["pct"]))
    else:
        subject += "%d 项触发阈值：%s" % (len(alerts), "、".join(a["name"] for a in alerts[:4]))
    subject += " " + now.strftime("%Y-%m-%d %H:%M")
    html_body = (
        "<div style='font-family:Microsoft YaHei,Segoe UI,sans-serif;font-size:14px;line-height:1.7;color:#222'>"
        "<div style='font-size:16px;font-weight:bold;margin-bottom:6px'>🔔 自选阈值提醒</div>"
        "<div style='color:#777;font-size:12px;margin-bottom:10px'>%s</div>"
        "<table style='border-collapse:collapse'>%s</table>"
        "<div style='color:#888;font-size:12px;margin-top:10px'>同品种同一交易日只提醒一次；"
        "阈值可在手机 config/watchlist.json 修改。</div></div>"
        % (html.escape(now.strftime("%Y-%m-%d %H:%M")), "".join(rows_html)))
    if args.dry_run:
        print(subject)
        print(html_body)
        return 0
    save_state(state)
    try:
        mail_cfg = R.load_json(R.MAIL_CFG_PATH)
        ok = R.send_mail_html(html_body, subject, mail_cfg, LOG)
        LOG("[邮件] " + ("发送成功" if ok else "发送失败"))
    except Exception as e:
        LOG("[邮件] 异常: " + str(e)[:200])
    return 0


if __name__ == "__main__":
    sys.exit(main())
