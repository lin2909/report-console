# -*- coding: utf-8 -*-
"""
market-signal — 大盘「赔率 + 情绪」信号面板

数据（全部免费源，AkShare）：
  1. 沪深300 滚动市盈率（乐咕乐股，月频，2005 起）      -> 估值分位
  2. 中国 10 年期国债收益率（东财债券，日频）            -> 股债性价比 ERP
  3. 沪市融资余额（上交所官方，日频）                    -> 杠杆资金 20 日变化
  4. 沪深300 收盘 / 成交额（腾讯源，日频）               -> 成交额活跃度
  5. IF 主力连续收盘（新浪，日频）                       -> 期货基差
  6. 300ETF 期权隐含波动率 QVIX（日频，源可能滞后）      -> 恐慌度

输出：
  data/market-signal.csv                 每日快照（追加）
  logs/reports/signal-YYYYMMDD-HHmm.md   当日解读
  preview/signal-dashboard.png           近三年曲线看板

用法：
  python signal.py          # 采集 + 计算 + 出图 + 报告
  python signal.py --no-plot
"""
import argparse
import json
import os
import sys
import traceback
from datetime import datetime

import numpy as np
import pandas as pd

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import rcParams

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
DATA_CSV = os.path.join(ROOT, "data", "market-signal.csv")
RATES_JSON = os.path.join(ROOT, "data", "rates.json")
REPORT_DIR = os.path.join(ROOT, "logs", "reports")
PREVIEW_DIR = os.path.join(ROOT, "preview")
LOG_FILE = os.path.join(ROOT, "logs", "market-signal.log")

rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "Noto Sans CJK SC", "WenQuanYi Micro Hei", "DejaVu Sans"]
rcParams["axes.unicode_minus"] = False

TODAY = datetime.now()


def log(msg):
    print(msg, flush=True)
    try:
        os.makedirs(os.path.dirname(LOG_FILE), exist_ok=True)
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S}  {msg}\n")
    except Exception:
        pass


def safe(name, fn, default=None):
    """单独取数失败不影响整体。"""
    try:
        df = fn()
        if df is None or len(df) == 0:
            log(f"[WARN] {name}: 空数据")
            return default
        log(f"[OK]   {name}: {len(df)} 行")
        return df
    except Exception as e:
        log(f"[ERR]  {name}: {type(e).__name__}: {str(e)[:150]}")
        return default


def pct_rank(series, window=None, min_obs=36):
    """滚动分位（0-100）。window=None 表示用全部历史。"""
    s = pd.Series(series).dropna()
    if len(s) < min_obs:
        return pd.Series(index=s.index, dtype=float)
    if window is None:
        return s.expanding(min_periods=min_obs).apply(lambda x: (x <= x.iloc[-1]).mean() * 100, raw=False)
    return s.rolling(window, min_periods=min_obs).apply(lambda x: (x <= x.iloc[-1]).mean() * 100, raw=False)


def latest(series):
    s = pd.Series(series).dropna()
    return (s.index[-1], float(s.iloc[-1])) if len(s) else (None, np.nan)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-plot", action="store_true")
    args = ap.parse_args()

    import akshare as ak

    start = (TODAY - pd.Timedelta(days=365 * 12)).strftime("%Y%m%d")
    today = TODAY.strftime("%Y%m%d")

    # ---------- 1. 估值：沪深300 滚动市盈率 ----------
    pe_df = safe("沪深300 PE", lambda: ak.stock_index_pe_lg(symbol="沪深300"))
    pe = pd.Series(dtype=float)
    if pe_df is not None:
        pe_df["日期"] = pd.to_datetime(pe_df["日期"])
        pe = pe_df.set_index("日期")["滚动市盈率"].astype(float).sort_index().dropna()

    # ---------- 2. 10Y 国债 ----------
    bond_df = safe("10Y 国债", lambda: ak.bond_zh_us_yield_em(start_date=start))
    y10 = pd.Series(dtype=float)
    us10 = pd.Series(dtype=float)
    if bond_df is not None:
        bond_df["日期"] = pd.to_datetime(bond_df["日期"])
        y10 = bond_df.set_index("日期")["中国国债收益率10年"].astype(float).sort_index().dropna()
        if "美国国债收益率10年" in bond_df.columns:
            us10 = bond_df.set_index("日期")["美国国债收益率10年"].astype(float).sort_index().dropna()

    # ---------- 3. 沪市融资余额 ----------
    mg_df = safe("沪市融资余额", lambda: ak.stock_margin_sse(start_date=start, end_date=today))
    margin = pd.Series(dtype=float)
    if mg_df is not None:
        mg_df["日期"] = pd.to_datetime(mg_df["信用交易日期"].astype(str), format="%Y%m%d", errors="coerce")
        margin = mg_df.set_index("日期")["融资余额"].astype(float).sort_index().dropna()

    # ---------- 4. 沪深300 日线（收盘 + 成交额） ----------
    idx_df = safe("沪深300 日线(腾讯)", lambda: ak.index_zh_daily_tx(symbol="sh000300"))
    close = pd.Series(dtype=float)
    amount = pd.Series(dtype=float)
    if idx_df is not None:
        idx_df["date"] = pd.to_datetime(idx_df["date"])
        idx_df = idx_df.set_index("date").sort_index()
        close = idx_df["close"].astype(float).dropna()
        if "amount" in idx_df.columns:
            amount = idx_df["amount"].astype(float).dropna()
    if close.empty:
        idx_df = safe("沪深300 日线(新浪)", lambda: ak.index_zh_daily_sina(symbol="sh000300"))
        if idx_df is not None:
            idx_df["date"] = pd.to_datetime(idx_df["date"])
            close = idx_df.set_index("date")["close"].astype(float).sort_index().dropna()

    # ---------- 5. IF 主力连续 ----------
    fut_df = safe("IF 主力连续", lambda: ak.futures_main_sina(symbol="IF0",
                                                              start_date=(TODAY - pd.Timedelta(days=365 * 4)).strftime("%Y%m%d"),
                                                              end_date=today))
    fut = pd.Series(dtype=float)
    if fut_df is not None:
        fut_df["日期"] = pd.to_datetime(fut_df["日期"])
        fut = fut_df.set_index("日期")["收盘价"].astype(float).sort_index().dropna()

    # ---------- 6. 300ETF QVIX ----------
    iv_df = safe("300ETF QVIX", lambda: ak.index_option_300etf_qvix())
    iv = pd.Series(dtype=float)
    if iv_df is not None:
        iv_df["date"] = pd.to_datetime(iv_df["date"])
        iv = iv_df.set_index("date")["close"].astype(float).sort_index().dropna()
        iv = iv[iv > 0]

    # ---------- 指标计算 ----------
    out = {}

    # 估值分位：10 年滚动窗口（月频 ≈ 120 期）
    pe_pct = pct_rank(pe, window=120, min_obs=48)
    d, v = latest(pe)
    out["pe"] = v
    d_pe, v = latest(pe_pct)
    out["pe_pct"] = v

    # ERP = 盈利收益率 - 10Y；按月对齐
    erp = pd.Series(dtype=float)
    erp_pct = pd.Series(dtype=float)
    if len(pe) and len(y10):
        y10_m = y10.resample("ME").last()
        pe_m = pe.copy()
        pe_m.index = pe_m.index.to_period("M").to_timestamp("M")
        pe_m = pe_m.groupby(level=0).last()
        joined = pd.concat([pe_m.rename("pe"), y10_m.rename("y10")], axis=1).dropna()
        erp = (100.0 / joined["pe"] - joined["y10"]).dropna()
        erp_pct = pct_rank(erp, window=None, min_obs=24)
        d_erp, v = latest(erp)
        out["erp"] = v
        _, v = latest(erp_pct)
        out["erp_pct"] = v

    # 两融 20 日变化
    mg_chg = margin.pct_change(20) * 100 if len(margin) > 25 else pd.Series(dtype=float)
    mg_pct = pct_rank(mg_chg, window=750, min_obs=120) if len(mg_chg) else pd.Series(dtype=float)
    out["margin_bal"] = latest(margin)[1] / 1e8  # 亿元
    out["margin_chg20"] = latest(mg_chg)[1]
    out["margin_pct"] = latest(mg_pct)[1]

    # 成交额活跃度：当日 / 20 日均值
    turn_ratio = (amount / amount.rolling(20).mean()) if len(amount) > 25 else pd.Series(dtype=float)
    turn_pct = pct_rank(turn_ratio, window=750, min_obs=120) if len(turn_ratio) else pd.Series(dtype=float)
    out["amount"] = latest(amount)[1] / 1e8 if len(amount) else np.nan
    out["turn_ratio"] = latest(turn_ratio)[1]
    out["turn_pct"] = latest(turn_pct)[1]

    # 基差（IF 收盘 - 现货）/ 现货
    basis = pd.Series(dtype=float)
    basis_pct = pd.Series(dtype=float)
    if len(fut) and len(close):
        both = pd.concat([fut.rename("fut"), close.rename("spot")], axis=1, sort=False).dropna()
        basis = (both["fut"] - both["spot"]) / both["spot"] * 100
        basis_pct = pct_rank(basis, window=750, min_obs=120)
        out["basis"] = latest(basis)[1]
        out["basis_pct"] = latest(basis_pct)[1]

    # IV 分位（源常滞后，超过 10 天不参与打分）
    iv_pct = pct_rank(iv, window=750, min_obs=250) if len(iv) else pd.Series(dtype=float)
    out["iv"] = latest(iv)[1]
    out["iv_pct"] = latest(iv_pct)[1]
    iv_date = latest(iv)[0]
    out["iv_date"] = iv_date
    iv_fresh = bool(pd.notna(iv_date) and (TODAY - pd.Timestamp(iv_date)).days <= 10)
    out["iv_stale_days"] = (TODAY - pd.Timestamp(iv_date)).days if pd.notna(iv_date) else None

    # ---------- 评分 ----------
    reward_parts = [100 - out["pe_pct"]] if pd.notna(out["pe_pct"]) else []
    if pd.notna(out.get("erp_pct", np.nan)):
        reward_parts.append(out["erp_pct"])
    reward = float(np.mean(reward_parts)) if reward_parts else np.nan

    sent_parts = []
    for k in ("margin_pct", "turn_pct", "basis_pct"):
        if pd.notna(out.get(k, np.nan)):
            sent_parts.append(out[k])
    if pd.notna(out.get("iv_pct", np.nan)) and iv_fresh:
        sent_parts.append(100 - out["iv_pct"])
    sentiment = float(np.mean(sent_parts)) if sent_parts else np.nan

    out["reward"] = reward
    out["sentiment"] = sentiment
    out["close"] = latest(close)[1]
    out["date"] = TODAY.strftime("%Y-%m-%d")

    # 利率快照（供每日简报 / 阈值提醒读取）
    rates = {"date": out["date"], "values": {}, "chg_bp": {}}
    for key, series in (("cn10y", y10), ("us10y", us10)):
        if len(series) == 0:
            continue
        rates["values"][key] = round(float(series.iloc[-1]), 4)
        if len(series) >= 2:
            rates["chg_bp"][key] = round((float(series.iloc[-1]) - float(series.iloc[-2])) * 100, 2)
    os.makedirs(os.path.dirname(RATES_JSON), exist_ok=True)
    with open(RATES_JSON, "w", encoding="utf-8") as f:
        json.dump(rates, f, ensure_ascii=False, indent=2)

    # ---------- 落库 ----------
    os.makedirs(os.path.dirname(DATA_CSV), exist_ok=True)
    cols = ["date", "close", "pe", "pe_pct", "erp", "erp_pct",
            "margin_bal", "margin_chg20", "margin_pct",
            "amount", "turn_ratio", "turn_pct",
            "basis", "basis_pct", "iv", "iv_pct", "reward", "sentiment"]
    row = pd.DataFrame([{c: out.get(c) for c in cols}])
    if os.path.exists(DATA_CSV):
        old = pd.read_csv(DATA_CSV)
        old = old[old["date"] != row.iloc[0]["date"]]
        row = pd.concat([old, row], ignore_index=True)
    row.to_csv(DATA_CSV, index=False, encoding="utf-8-sig")

    # ---------- 报告 ----------
    os.makedirs(REPORT_DIR, exist_ok=True)
    rep = os.path.join(REPORT_DIR, f"signal-{TODAY.strftime('%Y%m%d-%H%M')}.md")
    def n(v, spec=".2f"):
        try:
            if v is None or (isinstance(v, float) and np.isnan(v)):
                return "—"
            return format(float(v), spec)
        except Exception:
            return "—"

    with open(rep, "w", encoding="utf-8") as f:
        f.write(f"# 大盘信号 {TODAY.strftime('%Y-%m-%d %H:%M')}\n\n")
        f.write(f"**赔率指数（高=便宜）**：{n(reward, '.0f')}/100　**情绪指数（高=亢奋）**：{n(sentiment, '.0f')}/100\n\n")
        f.write("| 指标 | 当前值 | 分位 | 含义 |\n|---|---|---|---|\n")
        f.write(f"| 沪深300 PE | {n(out.get('pe'))} | {n(out.get('pe_pct'), '.0f')}% | 估值越低越便宜 |\n")
        f.write(f"| 股债性价比 ERP | {n(out.get('erp'))}% | {n(out.get('erp_pct'), '.0f')}% | 越高股票越划算 |\n")
        f.write(f"| 沪市融资余额 | {n(out.get('margin_bal'), '.0f')} 亿 | {n(out.get('margin_pct'), '.0f')}% | 20日变化 {n(out.get('margin_chg20'), '+.1f')}% |\n")
        f.write(f"| 成交额/20日均 | {n(out.get('turn_ratio'))} | {n(out.get('turn_pct'), '.0f')}% | 越高越亢奋 |\n")
        f.write(f"| IF 基差 | {n(out.get('basis'), '+.2f')}% | {n(out.get('basis_pct'), '.0f')}% | 贴水越深越悲观 |\n")
        iv_note = "越高越恐慌"
        if out.get("iv_stale_days") and out["iv_stale_days"] > 10:
            iv_note += f"（数据滞后 {out['iv_stale_days']} 天，未计入情绪分）"
        f.write(f"| 300ETF IV | {n(out.get('iv'), '.1f')} | {n(out.get('iv_pct'), '.0f')}% | {iv_note} |\n")
        f.write("\n> 数据仅供研究，不构成投资建议。\n")
    log(f"[报告] {rep}")

    # ---------- 看板 ----------
    if not args.no_plot:
        os.makedirs(PREVIEW_DIR, exist_ok=True)
        png = os.path.join(PREVIEW_DIR, "signal-dashboard.png")
        plot_dashboard(close, pe_pct, erp, mg_chg, turn_ratio, basis, iv, amount,
                       reward, sentiment, png, iv_date=iv_date)
        log(f"[看板] {png}")

    log(f"[完成] 赔率 {reward:.0f} / 情绪 {sentiment:.0f}")
    return 0


def plot_dashboard(close, pe_pct, erp, mg_chg, turn_ratio, basis, iv, amount,
                   reward, sentiment, path, iv_date=None):
    fig, axes = plt.subplots(4, 2, figsize=(15, 14))
    fig.suptitle(f"大盘信号面板  {TODAY.strftime('%Y-%m-%d')}    "
                 f"赔率 {reward:.0f}/100（高=便宜）   情绪 {sentiment:.0f}/100（高=亢奋）",
                 fontsize=16, fontweight="bold")

    def cut(s, years=3):
        if len(s) == 0:
            return s
        return s[s.index >= (TODAY - pd.Timedelta(days=365 * years))]

    ax = axes[0, 0]
    c = cut(close)
    if len(c):
        ax.plot(c.index, c.values, color="#c0392b", lw=1.4)
        ax.set_title("沪深300 收盘（近3年）")
        ax.grid(alpha=.3)

    ax = axes[0, 1]
    p = cut(pe_pct, 5)
    if len(p):
        ax.plot(p.index, p.values, color="#2c6fbb", lw=1.4)
        ax.axhline(30, color="#27ae60", ls="--", lw=1)
        ax.axhline(70, color="#c0392b", ls="--", lw=1)
        ax.set_ylim(0, 100)
        ax.set_title("PE 10年滚动分位（%）— 越低越便宜")
        ax.grid(alpha=.3)

    ax = axes[1, 0]
    e = cut(erp, 5)
    if len(e):
        ax.plot(e.index, e.values, color="#8e44ad", lw=1.4)
        ax.axhline(0, color="#999", lw=1)
        ax.set_title("股债性价比 ERP（%）— 越高越划算")
        ax.grid(alpha=.3)

    ax = axes[1, 1]
    m = cut(mg_chg)
    if len(m):
        ax.bar(m.index, m.values, width=2, color="#16a085")
        ax.axhline(0, color="#999", lw=1)
        ax.set_title("沪市融资余额 20日变化（%）— 越高加杠杆越猛")
        ax.grid(alpha=.3)

    ax = axes[2, 0]
    t = cut(turn_ratio)
    if len(t):
        ax.plot(t.index, t.values, color="#d35400", lw=1.2)
        ax.axhline(1.0, color="#999", ls="--", lw=1)
        ax.set_title("成交额 / 20日均（倍）— 越高越活跃")
        ax.grid(alpha=.3)

    ax = axes[2, 1]
    b = cut(basis)
    if len(b):
        ax.plot(b.index, b.values, color="#34495e", lw=1.2)
        ax.axhline(0, color="#999", lw=1)
        ax.set_title("IF 主力基差（%）— 贴水越深越悲观")
        ax.grid(alpha=.3)

    ax = axes[3, 0]
    v = cut(iv, 3)
    if len(v):
        lag = f"，数据截至 {pd.Timestamp(iv_date).strftime('%Y-%m-%d')}" if iv_date is not None else ""
        ax.plot(v.index, v.values, color="#e67e22", lw=1.2)
        ax.set_title("300ETF 期权隐含波动率 QVIX（%）— 越高越恐慌" + lag)
        ax.grid(alpha=.3)
    else:
        ax.set_title("300ETF 期权隐含波动率（数据源无数据）")
        ax.grid(alpha=.3)

    ax = axes[3, 1]
    a = cut(amount, 1)
    if len(a):
        ax.plot(a.index, a.values / 1e8, color="#7f8c8d", lw=1.0)
        ax.set_title("沪深300 成交额（亿元，近1年）")
        ax.grid(alpha=.3)

    for ax in axes.flat:
        ax.tick_params(labelsize=9)

    fig.tight_layout(rect=(0, 0, 1, 0.965))
    fig.savefig(path, dpi=125)
    plt.close(fig)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        traceback.print_exc()
        sys.exit(1)
