# watchlib.py — 自选行情/汇率/商品/利率的抓取与解析（腾讯接口）
import json
import os
import re

import requests

import reportlib as R

UA = R.UA
WATCH_CFG = os.path.join(R.ROOT, "config", "watchlist.json")
RATES_JSON = os.path.join(R.DATA_DIR, "rates.json")

DEFAULT_WATCHLIST = {
    "stocks": [
        {"symbol": "sh000001", "name": "上证指数", "alert_pct": 2.0},
        {"symbol": "sz399001", "name": "深证成指", "alert_pct": 2.5},
        {"symbol": "sz399006", "name": "创业板指", "alert_pct": 3.0},
        {"symbol": "sh000300", "name": "沪深300", "alert_pct": 2.0},
        {"symbol": "600519", "name": "贵州茅台", "alert_pct": 5.0},
        {"symbol": "300750", "name": "宁德时代", "alert_pct": 6.0},
        {"symbol": "002594", "name": "比亚迪", "alert_pct": 6.0},
        {"symbol": "510300", "name": "沪深300ETF", "alert_pct": 3.0},
        {"symbol": "518880", "name": "黄金ETF", "alert_pct": 3.0},
    ],
    "fx": [
        {"symbol": "whUSDCNY", "name": "美元/人民币", "alert_pct": 0.5},
        {"symbol": "whEURUSD", "name": "欧元/美元", "alert_pct": 0.5},
        {"symbol": "whUSDJPY", "name": "美元/日元", "alert_pct": 1.0},
    ],
    "commodities": [
        {"symbol": "hf_GC", "name": "COMEX黄金", "unit": "美元/盎司", "alert_pct": 3.0},
        {"symbol": "hf_CL", "name": "WTI原油", "unit": "美元/桶", "alert_pct": 3.0},
        {"symbol": "hf_SI", "name": "COMEX白银", "unit": "美元/盎司", "alert_pct": 3.0},
    ],
    "rates": [
        {"key": "cn10y", "name": "中国10年期国债", "alert_bp": 8.0},
        {"key": "us10y", "name": "美国10年期国债", "alert_bp": 15.0},
    ],
}


def load_watchlist(path=None):
    path = path or WATCH_CFG
    if not os.path.exists(path):
        return dict(DEFAULT_WATCHLIST)
    try:
        cfg = R.load_json(path)
        out = dict(DEFAULT_WATCHLIST)
        out.update(cfg)
        return out
    except Exception:
        return dict(DEFAULT_WATCHLIST)


def tencent_symbol(code):
    c = str(code).strip()
    if re.match(r"^(sh|sz|bj|hk|hf_|nf_|wh|fx_)", c):
        return c
    if re.match(r"^\d{6}$", c):
        if c[0] in "569":
            return "sh" + c
        if c[0] in "023":
            return "sz" + c
        return "bj" + c
    return c


def _to_float(s):
    try:
        return float(s)
    except Exception:
        return None


def parse_tencent(text):
    """解析腾讯 qt.gtimg.cn 返回文本，返回 {symbol: {...}}。"""
    out = {}
    for line in text.splitlines():
        m = re.match(r'v_(\w+)="([^"]*)"', line)
        if not m:
            continue
        sym, raw = m.group(1), m.group(2)
        is_futures = sym.startswith("hf_") or sym.startswith("nf_")
        f = raw.split(",") if is_futures else raw.split("~")
        if is_futures:
            if len(f) < 2:
                continue
            out[sym] = {
                "symbol": sym, "name": f[13] if len(f) > 13 else sym,
                "price": _to_float(f[0]), "pct": _to_float(f[1]), "kind": "commodity",
            }
        elif sym.startswith("wh") or sym.startswith("fx_"):
            if len(f) < 14:
                continue
            out[sym] = {
                "symbol": sym, "name": f[1] if len(f) > 1 else sym,
                "price": _to_float(f[3]), "pct": _to_float(f[13]), "kind": "fx",
            }
        else:
            if len(f) < 33:
                continue
            out[sym] = {
                "symbol": sym, "name": f[1] if len(f) > 1 else sym,
                "price": _to_float(f[3]), "pct": _to_float(f[32]), "kind": "stock",
            }
    return out


def fetch_symbols(symbols, timeout=10):
    """批量抓腾讯行情，返回 {symbol: quote}。"""
    uniq = []
    for s in symbols:
        s = tencent_symbol(s)
        if s and s not in uniq:
            uniq.append(s)
    result = {}
    session = requests.Session()
    session.headers["User-Agent"] = UA
    for i in range(0, len(uniq), 60):
        chunk = uniq[i:i + 60]
        url = "https://qt.gtimg.cn/q=" + ",".join(chunk)
        try:
            r = session.get(url, timeout=timeout)
            text = r.content.decode("gbk", errors="replace")
        except Exception:
            continue
        result.update(parse_tencent(text))
    return result


def fetch_groups(watch_cfg, timeout=10):
    """按 groups 返回 [{symbol,name,price,pct,kind,unit?}], 保持配置顺序。"""
    symbols = []
    for group in ("stocks", "fx", "commodities"):
        for item in watch_cfg.get(group, []):
            symbols.append(item.get("symbol"))
    quotes = fetch_symbols(symbols, timeout=timeout)
    groups = {"stocks": [], "fx": [], "commodities": []}
    for group in groups:
        for item in watch_cfg.get(group, []):
            sym = tencent_symbol(item.get("symbol"))
            q = quotes.get(sym)
            if not q:
                groups[group].append({
                    "symbol": sym, "name": item.get("name") or sym,
                    "price": None, "pct": None, "kind": group,
                    "unit": item.get("unit", ""), "alert_pct": item.get("alert_pct"),
                })
                continue
            row = {
                "symbol": sym,
                "name": item.get("name") or q.get("name") or sym,
                "quote_name": q.get("name"),
                "price": q.get("price"),
                "pct": q.get("pct"),
                "kind": q.get("kind", group),
                "unit": item.get("unit", ""),
                "alert_pct": item.get("alert_pct"),
            }
            groups[group].append(row)
    return groups


def load_rates():
    if not os.path.exists(RATES_JSON):
        return {}
    try:
        return R.load_json(RATES_JSON)
    except Exception:
        return {}


def find_rate(watch_cfg, key):
    for item in watch_cfg.get("rates", []):
        if item.get("key") == key:
            return item
    return {"key": key, "name": key, "alert_bp": None}
