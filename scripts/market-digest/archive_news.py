#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# archive_news.py — 每小时抓取所有源写入 SQLite（不调用大模型，零 token）
# 对应 Windows 版的 archive-news.ps1

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import reportlib as R  # noqa: E402

LOG = R.Logger(os.path.join(R.LOG_DIR, "archive-news.log"))


def main():
    ap = argparse.ArgumentParser(description="抓取新闻源并写入 news.db")
    ap.add_argument("--config", default=os.path.join(R.BASE, "config.json"))
    args = ap.parse_args()

    try:
        cfg = R.load_json(args.config)
    except Exception as e:
        LOG("读取配置失败: " + str(e))
        return 1

    items = R.collect_archive_items(cfg)
    if not items:
        LOG("抓取为空")
        return 0
    res = R.db_add(items)
    LOG("抓取 %d 条 -> %s" % (len(items), json.dumps(res, ensure_ascii=False)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
