#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# weekly_report.py — 每周市场周报：一周高置信度新闻 + 大盘赔率/情绪走势 + 重要事件
import argparse
import csv
import datetime
import html
import os
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import reportlib as R  # noqa: E402
import watchlib as W  # noqa: E402

LOG = R.Logger(os.path.join(R.LOG_DIR, "weekly-report.log"))


def load_news(since, min_conf):
    c = sqlite3.connect(R.DB_PATH, timeout=30)
    try:
        rows = c.execute(
            "SELECT id,title,source,section,url,event,dir,sectors,stocks,confidence,reason,annotated_at "
            "FROM news WHERE annotated=1 AND confidence>=? AND annotated_at>=? "
            "ORDER BY confidence DESC, annotated_at DESC LIMIT 400",
            (float(min_conf), since)).fetchall()
    finally:
        c.close()
    out = []
    for r in rows:
        out.append({"id": r[0], "title": r[1], "source": r[2], "section": r[3], "url": r[4],
                    "event": r[5], "dir": r[6], "sectors": r[7], "stocks": r[8],
                    "confidence": r[9], "reason": r[10], "annotated_at": r[11]})
    return out


def load_signal(since_date):
    if not os.path.exists(R.SIGNAL_CSV):
        return []
    rows = []
    try:
        with open(R.SIGNAL_CSV, "r", encoding="utf-8-sig", newline="") as f:
            for r in csv.DictReader(f):
                if str(r.get("date", "")) >= since_date:
                    rows.append(r)
    except Exception:
        return []
    return rows


def fmt_num(v, spec=".2f", default="—"):
    try:
        if v is None or str(v) == "":
            return default
        return format(float(v), spec)
    except Exception:
        return default


def band_text(reward):
    try:
        v = float(reward)
    except Exception:
        return "—"
    if v >= 80:
        return "满仓"
    if v >= 60:
        return "7–8 成"
    if v >= 40:
        return "5–6 成"
    if v >= 20:
        return "3–4 成"
    return "1–2 成"


def llm_summary(rows, signal_rows):
    if not os.path.exists(R.LLM_CFG_PATH):
        return ""
    try:
        cfg = R.load_json(R.LLM_CFG_PATH)
        if not str(cfg.get("apiKey") or "").strip():
            return ""
        lines = []
        for r in rows[:18]:
            lines.append("%s ｜ %s ｜ %s ｜ 置信度 %s ｜ %s ｜ %s" % (
                (r.get("annotated_at") or "")[:10], r.get("dir"), r.get("event"),
                r.get("confidence"), r.get("title"), r.get("reason") or ""))
        if signal_rows:
            s0, s1 = signal_rows[0], signal_rows[-1]
            lines.append("大盘信号：%s 赔率 %s/情绪 %s → %s 赔率 %s/情绪 %s" % (
                s0.get("date"), s0.get("reward"), s0.get("sentiment"),
                s1.get("date"), s1.get("reward"), s1.get("sentiment")))
        prompt = "请基于以下本周数据写一段中文综述，不超过220字，概括3-4个最重要的变化与市场信号变化，提示风险，不要给具体投资建议，不要编造，只输出正文。\n" + "\n".join(lines)
        body = {
            "model": cfg.get("model"),
            "messages": [
                {"role": "system", "content": "你是A股研究员，负责撰写每周市场综述。"},
                {"role": "user", "content": prompt},
            ],
            "temperature": 0.3,
            "max_tokens": 700,
        }
        import requests
        r = requests.post(str(cfg.get("baseUrl")).rstrip("/") + "/chat/completions",
                          headers={"Authorization": "Bearer " + cfg.get("apiKey"),
                                   "Content-Type": "application/json"},
                          json=body, timeout=90)
        o = r.json()
        return (o["choices"][0]["message"]["content"] or "").strip()
    except Exception as e:
        LOG("[周报] AI 综述失败: " + str(e)[:200])
        return ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--min-confidence", type=float, default=0.6)
    ap.add_argument("--mail", action="store_true")
    ap.add_argument("--subject-prefix", default="")
    ap.add_argument("--out-dir", default=R.REPORT_DIR)
    ap.add_argument("--no-save", action="store_true")
    ap.add_argument("--no-llm", action="store_true")
    args = ap.parse_args()

    now = datetime.datetime.now()
    since = now - datetime.timedelta(days=args.days)
    since_s = since.strftime("%Y-%m-%d %H:%M:%S")
    since_d = since.strftime("%Y-%m-%d")
    today_d = now.strftime("%Y-%m-%d")
    rows = load_news(since_s, args.min_confidence)
    sig = load_signal(since_d)

    directions = {}
    sections = {}
    hard = []
    for r in rows:
        directions[r.get("dir") or "—"] = directions.get(r.get("dir") or "—", 0) + 1
        sections[r.get("section") or "—"] = sections.get(r.get("section") or "—", 0) + 1
        if r.get("event") in R.HARD_EVENTS:
            hard.append(r)
    hard = hard[:10]
    top_news = rows[:20]
    direction_text = "、".join("%s %d" % (k, v) for k, v in sorted(directions.items(), key=lambda x: -x[1]))
    section_text = "、".join("%s %d" % (k, v) for k, v in sorted(sections.items(), key=lambda x: -x[1])[:8])
    summary = "" if args.no_llm else llm_summary(rows, sig)

    net_txt = ""
    try:
        import netprobe
        ns = netprobe.summarize(hours=args.days * 24)
        if ns.get("count"):
            net_txt = "过去%d天共 %d 次探测，异常 %d 次，DNS 平均 %s ms" % (
                args.days, ns["count"], ns["abnormal"],
                ("%.0f" % ns["dns_avg_ms"]) if ns.get("dns_avg_ms") is not None else "—")
    except Exception:
        pass

    # ---------------- Markdown ----------------
    md = ["# 每周市场周报 %s" % today_d, "", "统计区间：%s 至 %s" % (since_d, today_d), ""]
    md += ["## 本周概览", "",
           "- 高置信度新闻（置信度≥%s）：%d 条" % (args.min_confidence, len(rows)),
           "- 方向分布：%s" % (direction_text or "—"),
           "- 板块分布：%s" % (section_text or "—"),
           "- 硬事件（政策/订单/并购/业绩/产能/监管）：%d 条" % len(hard)]
    if sig:
        s0, s1 = sig[0], sig[-1]
        md.append("- 大盘信号：%s 赔率 %s / 情绪 %s → %s 赔率 %s / 情绪 %s（赔率%s）" % (
            s0.get("date"), fmt_num(s0.get("reward"), ".0f"), fmt_num(s0.get("sentiment"), ".0f"),
            s1.get("date"), fmt_num(s1.get("reward"), ".0f"), fmt_num(s1.get("sentiment"), ".0f"),
            band_text(s1.get("reward"))))
    if net_txt:
        md.append("- 网络探针：" + net_txt)
    md.append("")
    md += ["## 大盘信号走势", ""]
    if sig:
        md.append("| 日期 | 沪深300 | 赔率 | 情绪 | PE分位 | ERP分位 |")
        md.append("|---|---|---|---|---|---|")
        for s in sig:
            md.append("| %s | %s | %s | %s | %s | %s |" % (
                s.get("date"), fmt_num(s.get("close")), fmt_num(s.get("reward"), ".0f"),
                fmt_num(s.get("sentiment"), ".0f"), fmt_num(s.get("pe_pct"), ".0f"),
                fmt_num(s.get("erp_pct"), ".0f")))
    else:
        md.append("暂无信号数据。")
    md.append("")
    md += ["## 本周重要事件", ""]
    if hard:
        for i, r in enumerate(hard, 1):
            md.append("%d. **%s** — %s｜%s｜置信度 %s" % (
                i, r["title"], r["dir"] or "—", r["event"] or "—", fmt_num(r["confidence"], ".2f")))
            meta = []
            if r.get("stocks"):
                meta.append("标的：" + str(r["stocks"]))
            if r.get("reason"):
                meta.append(str(r["reason"]))
            if meta:
                md.append("   " + "；".join(meta))
    else:
        md.append("本周没有达到阈值的硬事件。")
    md.append("")
    md += ["## 高置信度新闻摘录", ""]
    for i, r in enumerate(top_news[:15], 1):
        md.append("%d. **%s** — %s｜%s｜%s" % (
            i, r["title"], r["dir"] or "—", r["section"] or "—", fmt_num(r["confidence"], ".2f")))
        meta = []
        if r.get("stocks"):
            meta.append(str(r["stocks"]))
        if r.get("reason"):
            meta.append(str(r["reason"]))
        if meta:
            md.append("   " + "；".join(meta))
    if not top_news:
        md.append("本周暂无高置信度新闻。")
    md.append("")
    if summary:
        md += ["## 本周综述（AI）", "", summary, ""]
    md += ["> 以上内容由模型自动整理，可能有误，仅供信息参考，不构成投资建议。"]
    md_text = "\n".join(md)

    # ---------------- HTML ----------------
    def chips(txt, color="#555"):
        return "<span style='display:inline-block;background:#f1f4f8;border-radius:4px;padding:0 6px;margin-right:6px;font-size:12px;color:%s'>%s</span>" % (color, html.escape(str(txt)))

    def news_item_html(r, show_date=True):
        color = {"利好": "#c0392b", "利空": "#27ae60", "中性": "#888"}.get(r.get("dir"), "#555")
        title = html.escape(str(r.get("title") or ""))
        link = r.get("url") or ""
        t_html = ("<a href='%s' style='color:#222;text-decoration:none'>%s</a>" % (html.escape(link, quote=True), title)) if link else title
        meta = chips(r.get("dir") or "—", color)
        if r.get("event"):
            meta += chips(r.get("event"))
        if r.get("stocks"):
            meta += "<span style='font-size:12px;color:#555'>标的：%s</span> " % html.escape(str(r["stocks"]))
        if r.get("reason"):
            meta += "<span style='font-size:12px;color:#888'>· %s</span>" % html.escape(str(r["reason"]))
        date_txt = (" <span style='color:#aaa;font-size:12px'>%s</span>" % html.escape(str(r.get("annotated_at") or "")[:10])) if show_date else ""
        return "<div style='margin:6px 0;padding:6px 0;border-bottom:1px dashed #eee'><div><b>%s</b> <span style='color:#aaa;font-size:12px'>· 置信度 %s</span>%s</div><div style='font-size:12px;color:#666;margin-top:2px'>%s</div></div>" % (
            t_html, fmt_num(r.get("confidence"), ".2f"), date_txt, meta)

    h = []
    h.append("<div style='font-family:Microsoft YaHei,Segoe UI,sans-serif;font-size:14px;line-height:1.7;color:#222'>")
    h.append("<div style='font-size:22px;font-weight:bold;margin-bottom:4px'>📅 每周市场周报</div>")
    h.append("<div style='color:#888;font-size:12px;margin-bottom:14px'>%s 至 %s</div>" % (since_d, today_d))
    h.append("<div style='background:#f5f7fa;border:1px solid #dfe7ef;border-radius:8px;padding:10px 14px;margin-bottom:16px'>")
    h.append("<b>本周概览</b><br>高置信度新闻 <b>%d</b> 条；方向：%s<br>板块：%s<br>硬事件 <b>%d</b> 条" % (
        len(rows), html.escape(direction_text or "—"), html.escape(section_text or "—"), len(hard)))
    if sig:
        s0, s1 = sig[0], sig[-1]
        h.append("<br>大盘信号：%s → %s：赔率 <b>%s → %s</b>（当前建议仓位 ≤ %s），情绪 <b>%s → %s</b>" % (
            html.escape(s0.get("date") or ""), html.escape(s1.get("date") or ""),
            fmt_num(s0.get("reward"), ".0f"), fmt_num(s1.get("reward"), ".0f"), band_text(s1.get("reward")),
            fmt_num(s0.get("sentiment"), ".0f"), fmt_num(s1.get("sentiment"), ".0f")))
    if net_txt:
        h.append("<br>🌐 网络探针：%s" % html.escape(net_txt))
    h.append("</div>")
    if sig:
        h.append("<h3 style='margin:14px 0 6px'>大盘信号走势</h3>")
        h.append("<table style='border-collapse:collapse;font-size:13px'><tr>")
        for col in ("日期", "沪深300", "赔率", "情绪", "PE分位", "ERP分位"):
            h.append("<th style='text-align:left;padding:3px 14px 3px 0;color:#777;font-weight:normal'>%s</th>" % col)
        h.append("</tr>")
        for s in sig:
            h.append("<tr><td style='padding:3px 14px 3px 0'>%s</td><td style='padding:3px 14px 3px 0'>%s</td><td style='padding:3px 14px 3px 0'>%s</td><td style='padding:3px 14px 3px 0'>%s</td><td style='padding:3px 14px 3px 0'>%s</td><td style='padding:3px 14px 3px 0'>%s</td></tr>" % (
                html.escape(str(s.get("date") or "")), fmt_num(s.get("close")), fmt_num(s.get("reward"), ".0f"),
                fmt_num(s.get("sentiment"), ".0f"), fmt_num(s.get("pe_pct"), ".0f"), fmt_num(s.get("erp_pct"), ".0f")))
        h.append("</table>")
    h.append("<h3 style='margin:16px 0 6px'>本周重要事件</h3>")
    if hard:
        for r in hard:
            h.append(news_item_html(r))
    else:
        h.append("<div style='color:#888;font-size:13px'>本周没有达到阈值的硬事件。</div>")
    h.append("<h3 style='margin:16px 0 6px'>高置信度新闻摘录</h3>")
    if top_news:
        for r in top_news[:15]:
            h.append(news_item_html(r))
    else:
        h.append("<div style='color:#888;font-size:13px'>本周暂无高置信度新闻。</div>")
    if summary:
        h.append("<div style='border-left:3px solid #1a9c4b;background:#f6fdf8;padding:10px 14px;margin:16px 0'><b>本周综述（AI）</b><br>%s</div>" % html.escape(summary).replace("\n", "<br>"))
    h.append("<div style='color:#888;font-size:12px;margin-top:14px'>以上内容由模型自动整理，可能有误，仅供信息参考，不构成投资建议。</div>")
    h.append("</div>")
    html_body = "".join(h)

    if not args.no_save:
        os.makedirs(args.out_dir, exist_ok=True)
        path = os.path.join(args.out_dir, "weekly-%s.md" % now.strftime("%Y%m%d"))
        with open(path, "w", encoding="utf-8") as f:
            f.write(md_text + "\n")
        print("周报已保存: " + path)
    print(md_text)

    if args.mail:
        subject = (args.subject_prefix or "") + "每周市场周报 " + now.strftime("%Y-%m-%d")
        mail_cfg = R.load_json(R.MAIL_CFG_PATH)
        ok = R.send_mail_html(html_body, subject, mail_cfg, LOG)
        print("[邮件] " + ("发送成功" if ok else "发送失败"))
    LOG("周报完成: 高置信度 %d 条，硬事件 %d 条" % (len(rows), len(hard)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
