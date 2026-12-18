# -*- coding: utf-8 -*-
"""
大盘信号历史回测

问题：赔率/情绪这套分数，历史上真的有区分度吗？

做法（严格避免未来函数）：
  - 每个指标的分位只用「当天及之前」的滚动窗口计算
  - 用当天收盘后的分数，对应未来 5/20/60 个交易日的沪深300 收益
  - 按赔率(低/中/高) × 情绪(低/中/高) 分 9 组，看各组未来收益与胜率
  - 再跑一个最简单的规则策略：赔率高 + 情绪低 才持仓，对比买入持有

输出：
  logs/reports/backtest-YYYYMMDD.md
  preview/backtest-heatmap.png
  preview/backtest-equity.png
"""
import os
from datetime import datetime

import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import rcParams

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
REPORT_DIR = os.path.join(ROOT, "logs", "reports")
PREVIEW_DIR = os.path.join(ROOT, "preview")
TODAY = datetime.now()

rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans"]
rcParams["axes.unicode_minus"] = False


def log(m):
    print(m, flush=True)


def rolling_pct(s, w, min_obs):
    """滚动分位（只用过去 w 个点，含当天）。"""
    v = s.values.astype(float)
    n = len(v)
    out = np.full(n, np.nan)
    for i in range(n):
        if i + 1 < min_obs:
            continue
        start = max(0, i - w + 1)
        win = v[start:i + 1]
        win = win[~np.isnan(win)]
        if len(win) < min_obs or np.isnan(v[i]):
            continue
        out[i] = (win <= v[i]).mean() * 100.0
    return pd.Series(out, index=s.index)


def fetch_all():
    import akshare as ak
    d = {}

    def g(name, fn):
        try:
            df = fn()
            log(f"[OK]   {name}: {len(df)} 行")
            return df
        except Exception as e:
            log(f"[ERR]  {name}: {e}")
            return None

    d["pe"] = g("沪深300 PE", lambda: ak.stock_index_pe_lg(symbol="沪深300"))
    d["bond"] = g("10Y 国债", lambda: ak.bond_zh_us_yield_em(start_date="20050101"))
    d["margin"] = g("沪市融资余额", lambda: ak.stock_margin_sse(start_date="20130101",
                                                              end_date=TODAY.strftime("%Y%m%d")))
    d["index"] = g("沪深300 日线", lambda: ak.index_zh_daily_tx(symbol="sh000300"))
    d["fut"] = g("IF 主力连续", lambda: ak.futures_main_sina(symbol="IF0",
                                                            start_date="20150101",
                                                            end_date=TODAY.strftime("%Y%m%d")))
    d["iv"] = g("300ETF QVIX", lambda: ak.index_option_300etf_qvix())
    return d


def dedupe(s):
    """去掉重复日期，保留最后一个。"""
    s = s[~s.index.duplicated(keep="last")]
    return s.sort_index()


def build(d):
    idx = d["index"].copy()
    idx["date"] = pd.to_datetime(idx["date"])
    idx = idx.drop_duplicates(subset="date", keep="last").set_index("date").sort_index()
    close = idx["close"].astype(float)
    amount = idx["amount"].astype(float) if "amount" in idx.columns else pd.Series(dtype=float)

    pe = d["pe"].copy()
    pe["日期"] = pd.to_datetime(pe["日期"])
    pe = pe.set_index("日期")["滚动市盈率"].astype(float).sort_index()

    bond = d["bond"].copy()
    bond["日期"] = pd.to_datetime(bond["日期"])
    y10 = bond.set_index("日期")["中国国债收益率10年"].astype(float).sort_index()

    mg = d["margin"].copy()
    mg["日期"] = pd.to_datetime(mg["信用交易日期"].astype(str), format="%Y%m%d", errors="coerce")
    margin = mg.set_index("日期")["融资余额"].astype(float).sort_index()

    fut = d["fut"].copy()
    fut["日期"] = pd.to_datetime(fut["日期"])
    fut = fut.set_index("日期")["收盘价"].astype(float).sort_index()

    iv = d["iv"].copy()
    iv["date"] = pd.to_datetime(iv["date"])
    iv = iv.set_index("date")["close"].astype(float).sort_index()
    iv = iv[iv > 0]

    # 全部对齐到交易日
    pe_d = dedupe(pe).reindex(close.index, method="ffill")
    y10_d = dedupe(y10).reindex(close.index, method="ffill")
    mg_d = dedupe(margin).reindex(close.index, method="ffill")
    fut_d = dedupe(fut).reindex(close.index, method="ffill")
    amt_d = amount.reindex(close.index, method="ffill") if len(amount) else None
    iv_d = dedupe(iv).reindex(close.index, method="ffill")

    erp = 100.0 / pe_d - y10_d
    turn = amt_d / amt_d.rolling(20).mean() if amt_d is not None else pd.Series(np.nan, index=close.index)
    basis = (fut_d - close) / close * 100.0
    mg_chg = mg_d.pct_change(20) * 100.0

    pe_pct = rolling_pct(pe_d, 2500, 500)
    erp_pct = rolling_pct(erp, 2500, 500)
    mg_pct = rolling_pct(mg_chg, 750, 120)
    turn_pct = rolling_pct(turn, 750, 120)
    basis_pct = rolling_pct(basis, 750, 120)
    iv_pct = rolling_pct(iv_d, 750, 250)

    reward = pd.concat([100 - pe_pct, erp_pct], axis=1).mean(axis=1, skipna=True)
    sentiment = pd.concat([mg_pct, turn_pct, basis_pct, 100 - iv_pct], axis=1).mean(axis=1, skipna=True)

    df = pd.DataFrame({
        "close": close, "pe": pe_d, "erp": erp, "reward": reward, "sentiment": sentiment,
        "mg_chg": mg_chg, "turn": turn, "basis": basis, "iv": iv_d,
    })
    for h in (5, 20, 60):
        df[f"fwd{h}"] = close.shift(-h) / close - 1
    return df


def bucket(x, lo=40, hi=60):
    if pd.isna(x):
        return None
    if x < lo:
        return "低"
    if x > hi:
        return "高"
    return "中"


def main():
    d = fetch_all()
    df = build(d)
    df = df.dropna(subset=["reward", "sentiment"])
    log(f"[样本] {df.index[0].date()} ~ {df.index[-1].date()}，{len(df)} 个交易日")

    df["r_b"] = df["reward"].apply(bucket)
    df["s_b"] = df["sentiment"].apply(bucket)

    rows = []
    order_r = ["低", "中", "高"]
    order_s = ["低", "中", "高"]
    for r in order_r:
        for s in order_s:
            sub = df[(df["r_b"] == r) & (df["s_b"] == s)]
            n = len(sub)
            rows.append({
                "赔率": r, "情绪": s, "样本": n,
                "未来5日均值": sub["fwd5"].mean(),
                "未来20日均值": sub["fwd20"].mean(),
                "未来20日胜率": (sub["fwd20"] > 0).mean(),
                "未来60日均值": sub["fwd60"].mean(),
                "未来60日胜率": (sub["fwd60"] > 0).mean(),
            })
    grid = pd.DataFrame(rows)

    # IC：分数与未来收益的秩相关
    def ic(col, fwd):
        s = df[[col, fwd]].dropna()
        if len(s) < 50:
            return np.nan
        # 秩相关 = 对秩做皮尔逊（避免依赖 scipy）
        return s[col].rank().corr(s[fwd].rank())

    ic_tbl = pd.DataFrame({
        "对未来5日": [ic("reward", "fwd5"), ic("sentiment", "fwd5")],
        "对未来20日": [ic("reward", "fwd20"), ic("sentiment", "fwd20")],
        "对未来60日": [ic("reward", "fwd60"), ic("sentiment", "fwd60")],
    }, index=["赔率分数(高=便宜)", "情绪分数(高=亢奋)"])

    # 规则策略对比（收盘出信号，次日生效）
    ret = df["close"].pct_change().fillna(0)
    eq_b = (1 + ret).cumprod()

    def perf(eq, r):
        years = (eq.index[-1] - eq.index[0]).days / 365.25
        cagr = eq.iloc[-1] ** (1 / years) - 1 if years > 0 else np.nan
        dd = (eq / eq.cummax() - 1).min()
        sharpe = r.mean() / r.std() * np.sqrt(252) if r.std() > 0 else np.nan
        return cagr, dd, sharpe

    b_cagr, b_dd, b_sharpe = perf(eq_b, ret)

    rules = {
        "A 赔率>60 且 情绪<40": ((df["reward"] > 60) & (df["sentiment"] < 40)),
        "B 只要求赔率>60": (df["reward"] > 60),
        "C 只要不贵就持有(赔率>=40)": (df["reward"] >= 40),
    }
    results = []
    eqs = {}
    for name, raw in rules.items():
        pos = raw.astype(float).shift(1).fillna(0)
        eq = (1 + pos * ret).cumprod()
        cagr, dd, sharpe = perf(eq, pos * ret)
        results.append({
            "规则": name, "持仓占比": float(pos.mean()), "年化": cagr,
            "最大回撤": dd, "夏普": sharpe,
            "年化/回撤": (cagr / abs(dd)) if dd else np.nan,
        })
        eqs[name] = eq
        eqs[name + "·仓位"] = pos
        log(f"[规则] {name}: 持仓 {pos.mean():.1%}  年化 {cagr:.1%}  回撤 {dd:.1%}  夏普 {sharpe:.2f}")

    log(f"[基准] 买入持有        CAGR {b_cagr:.1%}  最大回撤 {b_dd:.1%}  夏普 {b_sharpe:.2f}")
    cmp_df = pd.DataFrame(results)
    cmp_df.loc[len(cmp_df)] = {
        "规则": "买入持有", "持仓占比": 1.0, "年化": b_cagr,
        "最大回撤": b_dd, "夏普": b_sharpe, "年化/回撤": b_cagr / abs(b_dd),
    }

    # 稳健性：分年度 + 剔除 2008 年（最大的一波避险收益来源）
    pos_b = rules["B 只要求赔率>60"].astype(float).shift(1).fillna(0)
    yearly = pd.DataFrame({
        "规则B": (1 + pos_b * ret).groupby(ret.index.year).prod() - 1,
        "买入持有": (1 + ret).groupby(ret.index.year).prod() - 1,
    })
    beat_years = int((yearly["规则B"] > yearly["买入持有"]).sum())
    total_years = len(yearly)

    ns = ret.index.year != 2008
    eq_b_ex = (1 + (pos_b * ret)[ns]).cumprod()
    eq_h_ex = (1 + ret[ns]).cumprod()
    ex_cagr_b, ex_dd_b, ex_sharpe_b = perf(eq_b_ex, (pos_b * ret)[ns])
    ex_cagr_h, ex_dd_h, ex_sharpe_h = perf(eq_h_ex, ret[ns])

    # ---------- 报告 ----------
    os.makedirs(REPORT_DIR, exist_ok=True)
    rep = os.path.join(REPORT_DIR, f"backtest-{TODAY.strftime('%Y%m%d-%H%M')}.md")
    with open(rep, "w", encoding="utf-8") as f:
        f.write(f"# 大盘信号回测 {TODAY.strftime('%Y-%m-%d %H:%M')}\n\n")
        f.write(f"样本：沪深300，{df.index[0].date()} ~ {df.index[-1].date()}，{len(df)} 个交易日\n\n")
        f.write("## 九宫格：按赔率×情绪分组，未来 20 日收益\n\n")
        f.write(grid.to_markdown(index=False, floatfmt=".2%") + "\n\n")
        f.write("## 分数与未来收益的秩相关（IC）\n\n")
        f.write(ic_tbl.to_markdown(floatfmt=".3f") + "\n\n")
        f.write("## 三种规则 vs 买入持有（收盘出信号，次日生效）\n\n")
        disp = cmp_df.copy()
        for c in ("持仓占比", "年化", "最大回撤"):
            disp[c] = disp[c].map(lambda v: f"{v:.1%}")
        disp["夏普"] = disp["夏普"].map(lambda v: f"{v:.2f}")
        disp["年化/回撤"] = disp["年化/回撤"].map(lambda v: f"{v:.2f}")
        f.write(disp.to_markdown(index=False) + "\n\n")
        f.write(f"## 稳健性检查\n\n")
        f.write(f"- 剔除 2008 年后：规则B 年化 {ex_cagr_b:.1%}、回撤 {ex_dd_b:.1%}、夏普 {ex_sharpe_b:.2f}；"
                f"买入持有 年化 {ex_cagr_h:.1%}、回撤 {ex_dd_h:.1%}、夏普 {ex_sharpe_h:.2f}\n")
        f.write(f"- 分年度跑赢买入持有的年份：{beat_years}/{total_years}\n\n")
        f.write(yearly.to_markdown(floatfmt=".1%") + "\n\n")
        f.write("> 样本内回测，存在过拟合与幸存者偏差，仅用于证伪，不构成投资建议。\n")
    log(f"[报告] {rep}")

    # ---------- 图 ----------
    os.makedirs(PREVIEW_DIR, exist_ok=True)
    plot_heatmap(grid, df, os.path.join(PREVIEW_DIR, "backtest-heatmap.png"))
    plot_equity(eqs, eq_b, os.path.join(PREVIEW_DIR, "backtest-equity.png"))
    log("[图] backtest-heatmap.png / backtest-equity.png")
    return 0


def plot_heatmap(grid, df, path):
    fig, axes = plt.subplots(1, 2, figsize=(15, 5.6))
    fig.suptitle("赔率 × 情绪 九宫格：未来 20 日收益（样本内）", fontsize=15, fontweight="bold")
    order = ["低", "中", "高"]
    for ax, col, title in [(axes[0], "未来20日均值", "平均收益"), (axes[1], "未来20日胜率", "胜率")]:
        m = np.full((3, 3), np.nan)
        n = np.zeros((3, 3))
        for _, r in grid.iterrows():
            i = order.index(r["赔率"]); j = order.index(r["情绪"])
            m[i, j] = r[col]; n[i, j] = r["样本"]
        im = ax.imshow(m, cmap="RdYlGn", aspect="auto")
        ax.set_xticks(range(3), [f"情绪{o}" for o in order])
        ax.set_yticks(range(3), [f"赔率{o}" for o in order])
        ax.set_title(title)
        for i in range(3):
            for j in range(3):
                if np.isnan(m[i, j]):
                    continue
                txt = f"{m[i, j]:.1%}\nn={int(n[i, j])}"
                ax.text(j, i, txt, ha="center", va="center", fontsize=11, color="#222")
        plt.colorbar(im, ax=ax, fraction=0.046, pad=0.04)
    fig.tight_layout(rect=(0, 0, 1, 0.93))
    fig.savefig(path, dpi=125)
    plt.close(fig)


def plot_equity(eqs, eq_b, path):
    fig, axes = plt.subplots(2, 1, figsize=(14, 9), gridspec_kw={"height_ratios": [3, 1]},
                             sharex=True)
    axes[0].plot(eq_b.index, eq_b.values, label="买入持有", color="#7f8c8d", lw=1.3)
    colors = ["#c0392b", "#2980b9", "#16a085"]
    for (name, eq), c in zip([(k, v) for k, v in eqs.items() if "仓位" not in k], colors):
        axes[0].plot(eq.index, eq.values, label=name, color=c, lw=1.5)
    axes[0].set_yscale("log")
    axes[0].legend(loc="upper left", fontsize=9)
    axes[0].set_title("规则策略 vs 买入持有（对数净值，未计交易成本）")
    axes[0].grid(alpha=.3)

    for (name, pos), c in zip([(k, v) for k, v in eqs.items() if "仓位" in k], colors):
        axes[1].plot(pos.index, pos.values, color=c, lw=0.8, alpha=.75, label=name.replace("·仓位", ""))
    axes[1].set_ylim(-0.1, 1.15)
    axes[1].set_title("各规则仓位（0=空仓，1=满仓）")
    axes[1].legend(loc="upper left", fontsize=8, ncol=3)
    axes[1].grid(alpha=.3)
    fig.tight_layout()
    fig.savefig(path, dpi=125)
    plt.close(fig)


if __name__ == "__main__":
    raise SystemExit(main())
