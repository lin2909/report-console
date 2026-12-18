# validate.py — 行情验证（腾讯行情接口，不依赖 AkShare）
# 用法: python validate.py 600519,601766
# 输出 JSON: {code: {name, pct, volratio, turnover, pct60, source}}
# 选腾讯是因为 PC 和手机（部分运营商网络）都能直连，且一次请求可取多只。

import json
import sys
import re
from concurrent.futures import ThreadPoolExecutor

import requests

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")

codes = [c.strip() for c in (sys.argv[1] if len(sys.argv) > 1 else "").split(",") if c.strip()]
out = {}
if not codes:
    print("{}")
    sys.exit(0)


def num(v):
    try:
        f = float(v)
        return None if f != f else f
    except Exception:
        return None


def market_prefix(code):
    if code[:1] in ("6", "9", "5"):
        return "sh"
    if code[:1] in ("0", "2", "3", "1"):
        return "sz"
    return "bj"


def fetch_spot(codes):
    res = {}
    session = requests.Session()
    session.headers["User-Agent"] = UA
    for i in range(0, len(codes), 60):
        chunk = codes[i:i + 60]
        q = ",".join(market_prefix(c) + c for c in chunk)
        try:
            r = session.get("https://qt.gtimg.cn/q=" + q, timeout=10)
            text = r.content.decode("gbk", errors="replace")
        except Exception:
            continue
        for line in text.splitlines():
            m = re.match(r'v_(\w+)="([^"]*)"', line)
            if not m:
                continue
            f = m.group(2).split("~")
            if len(f) < 50:
                continue
            code = f[2]
            res[code] = {
                "name": f[1],
                "pct": num(f[32]),
                "volratio": num(f[49]),
                "turnover": num(f[38]),
                "pct60": None,
                "source": "tencent",
            }
    return res


def fetch_pct60(code):
    key = market_prefix(code) + code
    try:
        r = requests.get(
            "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=%s,day,,,61,qfq" % key,
            headers={"User-Agent": UA}, timeout=10)
        o = r.json()
        node = (o.get("data") or {}).get(key) or {}
        bars = node.get("qfqday") or node.get("day") or []
        if len(bars) >= 61:
            last = float(bars[-1][2])
            old = float(bars[-61][2])
            if old:
                return round((last / old - 1) * 100, 2)
    except Exception:
        pass
    return None


try:
    out = fetch_spot(codes)
    missing = [c for c in codes if c not in out]
    # 兜底：AkShare（仅在腾讯接口完全不可用时尝试，避免手机上长时间阻塞）
    if not out:
        try:
            import akshare as ak
            try:
                df = ak.stock_zh_a_spot_em()
                for _, r in df[df["代码"].isin(codes)].iterrows():
                    out[str(r["代码"])] = {
                        "name": str(r["名称"]), "pct": num(r["涨跌幅"]),
                        "volratio": num(r["量比"]), "turnover": num(r["换手率"]),
                        "pct60": num(r["60日涨跌幅"]), "source": "eastmoney",
                    }
            except Exception:
                pass
            missing = [c for c in codes if c not in out]
            if missing:
                try:
                    df = ak.stock_zh_a_spot_sina()
                    df["code6"] = df["代码"].astype(str).str[-6:]
                    for _, r in df[df["code6"].isin(missing)].iterrows():
                        out[str(r["code6"])] = {
                            "name": str(r["名称"]), "pct": num(r["涨跌幅"]),
                            "volratio": None, "turnover": None, "pct60": None, "source": "sina",
                        }
                except Exception:
                    pass
        except Exception as e:
            out["__error__"] = str(e)[:200]
    need60 = [c for c in codes if c in out and out[c].get("pct60") is None]
    if need60:
        with ThreadPoolExecutor(max_workers=6) as ex:
            vals = dict(zip(need60, ex.map(fetch_pct60, need60)))
        for c, v in vals.items():
            if c in out:
                out[c]["pct60"] = v
except Exception as e:
    out["__error__"] = str(e)[:200]

sys.stdout.write(json.dumps(out, ensure_ascii=False))
