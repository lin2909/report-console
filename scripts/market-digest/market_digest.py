#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# market_digest.py — 全领域新闻 + 每条标注相关股票与多空方向（market-digest.ps1 的 Python 版）
# 用法：
#   python market_digest.py                    抓取并保存
#   python market_digest.py --use-archive --mail  从存档库读待标注新闻并发送邮件

import argparse
import datetime
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import reportlib as R  # noqa: E402

LOG = R.Logger(os.path.join(R.LOG_DIR, "market-digest.log"))


def read_lines(path):
    with open(path, "r", encoding="utf-8-sig") as f:
        return f.read().splitlines()


def main():
    ap = argparse.ArgumentParser(description="全领域热点与股市影响报告")
    ap.add_argument("--config", default=os.path.join(R.BASE, "config.json"))
    ap.add_argument("--mail-config", default=R.MAIL_CFG_PATH)
    ap.add_argument("--out-dir", default=R.REPORT_DIR)
    ap.add_argument("--per-section", type=int, default=10)
    ap.add_argument("--no-save", action="store_true")
    ap.add_argument("--mail", action="store_true")
    ap.add_argument("--use-archive", action="store_true")
    ap.add_argument("--replay", action="store_true")
    ap.add_argument("--title", default="全领域热点与股市影响")
    ap.add_argument("--window-hours", type=float, default=12)
    ap.add_argument("--min-confidence", type=float, default=0.4)
    ap.add_argument("--preview-report", default="")
    ap.add_argument("--html-out", default="")
    ap.add_argument("--subject-prefix", default="")
    ap.add_argument("--brief", action="store_true", help="在邮件顶部加入每日简报（天气/日程/自选/汇率/商品/利率）")
    args = ap.parse_args()

    mail_cfg = R.load_json(args.mail_config) if os.path.exists(args.mail_config) else None
    llm_cfg = R.load_json(R.LLM_CFG_PATH) if os.path.exists(R.LLM_CFG_PATH) else None

    # ---- 预览模式：读已有报告重新渲染邮件，不抓取、不调 LLM、不写库 ----
    if args.preview_report:
        if not os.path.exists(args.preview_report):
            print("[预览] 找不到报告: " + args.preview_report)
            return 1
        lines = read_lines(args.preview_report)
        hot = R.get_hot_items(lines)
        html_body = R.new_mail_html(lines)
        print("[预览] 报告行数 %d，高置信度(>0.6) %d 条，HTML %d 字符"
              % (len(lines), len(hot), len(html_body)))
        if args.html_out:
            d = os.path.dirname(os.path.abspath(args.html_out))
            os.makedirs(d, exist_ok=True)
            page = ("<!DOCTYPE html><html><head><meta charset='utf-8'><title>邮件预览</title></head>"
                    "<body style='margin:0;padding:18px;background:#fff'>" + html_body + "</body></html>")
            with open(args.html_out, "w", encoding="utf-8") as f:
                f.write(page)
            print("[预览] HTML 已写入 " + args.html_out)
        if args.mail:
            subject = (args.subject_prefix or "【测试】") + args.title + " " + \
                      datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
            R.send_mail_html(html_body, subject, mail_cfg, LOG)
        return 0

    # ---- 取数据 ----
    if args.replay:
        rows = R.db_recent(24, args.min_confidence)
        all_items = []
        for r in rows:
            all_items.append({
                "Section": r["section"], "Source": r["source"], "Title": r["title"],
                "Digest": "", "Link": r["url"], "Hits": [], "id": r["id"],
                "LLM": {"event": r["event"], "dir": r["dir"], "sectors": r["sectors"],
                        "stocks": r["stocks"], "confidence": r["confidence"], "note": r["reason"]},
            })
        print("[回看] 今日达标 %d 条" % len(all_items))
        llm_ok = True
        codes = []
        for a in all_items:
            for m in re.finditer(r"\d{6}", str((a.get("LLM") or {}).get("stocks") or "")):
                if m.group(0) not in codes:
                    codes.append(m.group(0))
        quotes = R.fetch_quotes(codes, LOG)
        for a in all_items:
            if a.get("LLM"):
                a["LLM"]["quotes"] = quotes
    elif args.use_archive:
        pend = R.db_pending(args.window_hours, 500)
        all_items = []
        for p in pend:
            all_items.append({
                "Section": p["section"], "Source": p["source"], "Title": p["title"],
                "Digest": "", "Link": p["url"], "Hits": [], "id": p["id"],
            })
        print("[存档] 待标注 %d 条" % len(all_items))
        llm_ok = False
    else:
        cfg = R.load_json(args.config)
        LOG("开始抓取全领域新闻")
        all_items = R.collect_items(cfg, print)
        llm_ok = False

    # ---- 大模型逐条标注 ----
    if not args.replay:
        if llm_cfg and str(llm_cfg.get("apiKey") or "").strip():
            print("[LLM] 正在分批标注...", flush=True)
            amap, all_failed = R.llm_annotate(all_items, llm_cfg, LOG)
            if all_failed:
                print("[LLM] 全部批次失败，本次不发送")
                LOG("LLM 全部批次失败")
                return 0
            for k, a in enumerate(all_items, 1):
                if k in amap:
                    a["LLM"] = amap[k]
            # 行情校验
            codes = []
            for a in all_items:
                if a.get("LLM"):
                    for m in re.finditer(r"\d{6}", str(a["LLM"].get("stocks") or "")):
                        if m.group(0) not in codes:
                            codes.append(m.group(0))
            quotes = R.fetch_quotes(codes, LOG)
            for a in all_items:
                if a.get("LLM"):
                    a["LLM"]["quotes"] = quotes
            # AkShare 验证
            vals = R.akshare_validate(codes, LOG)
            for a in all_items:
                if a.get("LLM"):
                    a["LLM"]["vals"] = vals
            # 存档：标注入库
            if args.use_archive:
                ann = []
                for k, a in enumerate(all_items, 1):
                    h = amap.get(k)
                    if h:
                        ann.append({"id": a["id"], "event": h.get("event"), "dir": h.get("dir"),
                                    "sectors": h.get("sectors"), "stocks": h.get("stocks"),
                                    "confidence": h.get("confidence"), "reason": h.get("note")})
                    else:
                        ann.append({"id": a["id"], "event": "其他", "dir": "无关", "sectors": "",
                                    "stocks": "", "confidence": 0, "reason": ""})
                R.db_annotate(ann)
                print("[存档] 标注入库: %d" % len(ann))
            llm_ok = True
            print("[LLM] 标注完成: %d 条" % len(amap))
            LOG("LLM 标注 %d 条" % len(amap))
        else:
            print("[LLM] 未配置 apiKey，使用关键词规则")
    else:
        llm_ok = True

    if args.use_archive:
        before = len(all_items)
        all_items = [a for a in all_items if a.get("LLM")
                     and float(a["LLM"].get("confidence") or 0) >= args.min_confidence]
        print("[筛选] 置信度 >= %s : %d / %d" % (args.min_confidence, len(all_items), before))
        if not all_items:
            print("[跳过] 没有达到阈值的新条目，本次不生成报告、不发邮件。")
            LOG("跳过发送: 待标注 %d 条，达标 0 条" % before)
            return 0

    # ---- 生成报告 ----
    md = R.build_report(all_items, llm_ok, args.per_section, args.min_confidence, args.title)
    if not args.no_save:
        path = R.save_report(md, args.out_dir)
        if path:
            print("报告已保存: " + path)
            LOG("报告已保存: " + path)
    print()
    text = "\n".join(md)
    print(text)

    if args.mail:
        hot = R.get_hot_items(md)
        html_body = R.new_mail_html(md)
        if args.brief:
            try:
                import brieflib
                brief = brieflib.build_brief()
                brieflib.save_brief(brief, args.out_dir)
                html_body = brief["html"] + "<div style='height:12px'></div>" + html_body
                print("[简报] 已加入每日简报")
            except Exception as e:
                print("[简报] 生成失败: " + str(e)[:200])
        print("[邮件] 高置信度(>0.6) %d 条" % len(hot))
        subject = (args.subject_prefix or "") + args.title + " " + \
                  datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
        ok = R.send_mail_html(html_body, subject, mail_cfg, LOG)
        print("[邮件] " + ("发送成功" if ok else "发送失败"))

    anno_count = len([a for a in all_items if (a.get("LLM") if llm_ok else a.get("Hits"))])
    LOG("完成: 保留 %d 条，标注 %d 条" % (len(all_items), anno_count))
    return 0


if __name__ == "__main__":
    sys.exit(main())
