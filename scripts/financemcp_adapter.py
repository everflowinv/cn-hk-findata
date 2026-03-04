#!/usr/bin/env python3
import argparse
import datetime as dt
import inspect
import json
import re
import subprocess
import sys
from pathlib import Path

import requests


def emit(payload):
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))


def error_hint(msg: str) -> str:
    m = (msg or "").lower()
    if "akshare" in m and ("import" in m or "no module" in m):
        return "缺少 akshare 依赖。请重跑 run.sh 让 venv 自动安装 requirements。"
    if "ticker" in m or "symbol" in m:
        return "请在问题里给出股票代码（如 00700/600519/AAPL）或名称。"
    if "no candidate" in m:
        return "问题意图过于宽泛；请补充市场、标的、时间范围或指标关键词。"
    return "检查参数、依赖与网络后重试。"


def run_legacy(python_bin: str, legacy_script: str, argv_for_legacy):
    cmd = [python_bin, legacy_script] + argv_for_legacy
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError((p.stderr or p.stdout or "legacy script failed").strip())
    out = p.stdout.strip()
    if not out:
        raise RuntimeError("legacy script returned empty output")
    try:
        return json.loads(out)
    except Exception:
        raise RuntimeError(f"legacy script returned non-json output: {out[:300]}")


def _latest_amount(df, item_name: str):
    if df is None or df.empty:
        return None, None
    data = df[df["STD_ITEM_NAME"].astype(str) == item_name]
    if data.empty:
        return None, None
    latest_date = data["REPORT_DATE"].max()
    row = data[data["REPORT_DATE"] == latest_date].iloc[0]
    return float(row.get("AMOUNT")) if row.get("AMOUNT") is not None else None, str(latest_date)[:10]


def build_financials_from_akshare(args):
    import akshare as ak

    ticker = str(args.ticker).strip().zfill(5)
    df_income = ak.stock_financial_hk_report_em(stock=ticker, symbol="利润表", indicator="年度")
    if df_income is None or df_income.empty:
        raise RuntimeError(f"No HK income statement rows from AkShare for ticker={ticker}")

    revenue, d1 = _latest_amount(df_income, "营业额")
    gross_profit, d2 = _latest_amount(df_income, "毛利")
    operating_profit, d3 = _latest_amount(df_income, "经营溢利")
    pretax_profit, d4 = _latest_amount(df_income, "除税前溢利")
    tax_item, d5 = _latest_amount(df_income, "税项")
    net_profit, d6 = _latest_amount(df_income, "股东应占溢利")
    if net_profit is None:
        net_profit, d6 = _latest_amount(df_income, "除税后溢利")

    report_date = next((d for d in [d1, d2, d3, d4, d5, d6] if d), dt.date.today().strftime("%Y-%m-%d"))

    effective_tax_rate = None
    if pretax_profit is not None and tax_item is not None and pretax_profit != 0:
        effective_tax_rate = abs(tax_item) / abs(pretax_profit)

    return {
        "ok": True,
        "mode": "financials",
        "announcement": {
            "ticker": ticker,
            "date": report_date,
            "title": "AkShare 东方财富港股财务报表-利润表(年度)",
            "category": "annual_report",
            "pdf_link": "",
            "source": "akshare",
            "index": 1,
        },
        "metrics": {
            "revenue": revenue,
            "net_profit": net_profit,
            "gross_profit": gross_profit,
            "operating_profit": operating_profit,
            "assets": None,
            "liabilities": None,
            "operating_cashflow": None,
        },
        "derived": {
            "pretax_profit": pretax_profit,
            "tax_item": tax_item,
            "effective_tax_rate": effective_tax_rate,
        },
        "backend": "akshare",
        "note": "Data pulled via ak.stock_financial_hk_report_em(..., symbol='利润表', indicator='年度').",
    }


# ---------------------- NL Router over AkShare stock_* universe ----------------------
KW_FUNC_HINTS = {
    "财务": ["stock_financial", "financial_indicator", "report"],
    "利润表": ["stock_financial_hk_report_em"],
    "资产负债表": ["stock_financial_hk_report_em"],
    "现金流": ["stock_financial_hk_report_em"],
    "港股": ["_hk_", "_hk"],
    "美股": ["_us_", "_us"],
    "分红": ["dividend", "bonus"],
    "龙虎榜": ["lhb", "dragon"],
    "资金流": ["fund_flow", "money"],
    "行情": ["hist", "spot", "minute", "daily"],
    "指标": ["indicator"],
    "估值": ["indicator", "valuation", "pe", "pb"],
}

NAME_TO_CODE = {
    "腾讯": "00700",
    "腾讯控股": "00700",
    "茅台": "600519",
    "贵州茅台": "600519",
    "宁德时代": "300750",
    "苹果": "AAPL",
    "特斯拉": "TSLA",
    "中际旭创": "300308",
    "天孚通信": "300394",
}

_RESOLVE_CACHE = {}


def _resolve_symbol_via_akshare(name: str, market_hint: str = ""):
    key = f"{market_hint}:{name}"
    if key in _RESOLVE_CACHE:
        return _RESOLVE_CACHE[key]
    try:
        import akshare as ak
        if market_hint in {"hk", ""}:
            df_hk = ak.stock_hk_spot_em()
            if df_hk is not None and not df_hk.empty:
                for col in ["名称", "name", "NAME"]:
                    if col in df_hk.columns:
                        hit = df_hk[df_hk[col].astype(str).str.contains(name, regex=False, na=False)]
                        if not hit.empty:
                            code_col = "代码" if "代码" in hit.columns else ("symbol" if "symbol" in hit.columns else None)
                            if code_col:
                                code = str(hit.iloc[0][code_col]).zfill(5)
                                _RESOLVE_CACHE[key] = code
                                return code
        if market_hint in {"cn", ""}:
            df_a = ak.stock_zh_a_spot_em()
            if df_a is not None and not df_a.empty:
                for col in ["名称", "name", "NAME"]:
                    if col in df_a.columns:
                        hit = df_a[df_a[col].astype(str).str.contains(name, regex=False, na=False)]
                        if not hit.empty:
                            code_col = "代码" if "代码" in hit.columns else ("symbol" if "symbol" in hit.columns else None)
                            if code_col:
                                code = str(hit.iloc[0][code_col])
                                _RESOLVE_CACHE[key] = code
                                return code
    except Exception:
        return None
    return None


def _extract_ticker_from_text(q: str):
    q = q.strip()
    for n, c in NAME_TO_CODE.items():
        if n in q:
            return c

    m_hk = re.search(r"(?<!\d)(\d{5})(?!\d)", q)
    if m_hk:
        return m_hk.group(1)
    m_cn = re.search(r"(?<!\d)(\d{6})(?!\d)", q)
    if m_cn:
        return m_cn.group(1)
    m_us = re.search(r"\b([A-Z]{1,5})\b", q)
    if m_us:
        return m_us.group(1)

    # fallback: resolve by chinese company name using live AkShare spots
    name_candidates = ["腾讯", "阿里", "茅台", "宁德", "比亚迪", "美团", "小米", "京东", "百度", "网易"]
    for n in name_candidates:
        if n in q:
            code = _resolve_symbol_via_akshare(n, market_hint="hk" if "港" in q else "")
            if code:
                return code

    return None


def _extract_two_tickers(question: str):
    # explicit numeric first
    nums = re.findall(r"(?<!\d)(\d{5,6})(?!\d)", question)
    if len(nums) >= 2:
        return nums[0], nums[1]

    # split by connectors for name-based extraction
    parts = re.split(r"和|与|vs|VS|对比|比较", question)
    candidates = []
    for p in parts:
        p = p.strip()
        if not p:
            continue
        t = _extract_ticker_from_text(p)
        if t:
            candidates.append(t)
    if len(candidates) >= 2:
        return candidates[0], candidates[1]
    return None, None


def _extract_dates(q: str):
    out = re.findall(r"(20\d{2}[-/]?\d{2}[-/]?\d{2})", q)
    norm = [d.replace("/", "-") for d in out]
    norm = [d if "-" in d else f"{d[:4]}-{d[4:6]}-{d[6:8]}" for d in norm]

    today = dt.date.today()
    if "近一年" in q or "最近一年" in q:
        norm = [(today - dt.timedelta(days=365)).strftime("%Y-%m-%d"), today.strftime("%Y-%m-%d")]
    elif "近三年" in q or "最近三年" in q:
        norm = [(today - dt.timedelta(days=365 * 3)).strftime("%Y-%m-%d"), today.strftime("%Y-%m-%d")]
    elif "近五年" in q or "最近五年" in q:
        norm = [(today - dt.timedelta(days=365 * 5)).strftime("%Y-%m-%d"), today.strftime("%Y-%m-%d")]

    return norm


def _to_yyyymmdd(d: str):
    return d.replace("-", "")


def _ak_functions_stock(ak):
    funcs = [n for n in dir(ak) if n.startswith("stock_") and callable(getattr(ak, n))]
    # suppress historically unstable families in NL auto-route
    bad_keys = ["_ths", "_tx", "_sina"]
    funcs = [f for f in funcs if not any(k in f for k in bad_keys)]
    return funcs


def _score_func(func_name: str, question: str):
    s = 0
    low_f = func_name.lower()
    for k, hints in KW_FUNC_HINTS.items():
        if k in question:
            for h in hints:
                if h in low_f:
                    s += 3
    if "hk" in low_f and ("港股" in question or re.search(r"(?<!\d)\d{5}(?!\d)", question)):
        s += 4
    if "hist" in low_f and any(x in question for x in ["历史", "走势", "区间", "近"]):
        s += 2
    if "indicator" in low_f and any(x in question for x in ["指标", "估值", "roe", "pe", "pb"]):
        s += 2
    if "financial" in low_f and any(x in question for x in ["财务", "利润", "税", "报表"]):
        s += 3
    return s


def _infer_args(func, question: str, fname: str):
    sig = inspect.signature(func)
    params = sig.parameters
    ticker = _extract_ticker_from_text(question)
    dates = _extract_dates(question)

    kwargs = {}
    missing_required = []

    for name, p in params.items():
        required = p.default is inspect._empty
        lname = name.lower()

        # 港股财务接口特判：stock=代码, symbol=报表类型
        if fname == "stock_financial_hk_report_em" and lname == "stock":
            if ticker:
                kwargs[name] = str(ticker).zfill(5) if str(ticker).isdigit() else str(ticker)
            elif required:
                missing_required.append(name)
            continue

        if fname == "stock_financial_hk_report_em" and lname == "symbol":
            if "利润表" in question:
                kwargs[name] = "利润表"
            elif "资产负债" in question:
                kwargs[name] = "资产负债表"
            elif "现金流" in question:
                kwargs[name] = "现金流量表"
            else:
                kwargs[name] = "利润表"
            continue

        if fname == "stock_financial_hk_report_em" and lname == "indicator":
            if "季度" in question:
                kwargs[name] = "报告期"
            else:
                kwargs[name] = "年度"
            continue

        if lname in {"stock", "symbol", "code", "ts_code"}:
            if ticker:
                kwargs[name] = ticker
            elif required:
                missing_required.append(name)
            continue

        if lname in {"start_date", "begin_date", "from_date"}:
            if len(dates) >= 1:
                kwargs[name] = _to_yyyymmdd(dates[0])
            elif required:
                missing_required.append(name)
            continue

        if lname in {"end_date", "to_date"}:
            if len(dates) >= 2:
                kwargs[name] = _to_yyyymmdd(dates[1])
            elif required:
                missing_required.append(name)
            continue

    return kwargs, missing_required


def _df_to_records(df, limit=50):
    if df is None:
        return []
    if hasattr(df, "head") and hasattr(df, "to_dict"):
        small = df.head(limit)
        return small.to_dict(orient="records")
    return []


def _rows_to_csv(columns, rows, max_rows=200):
    if not columns or not rows:
        return ""
    lines = [",".join([str(c) for c in columns])]
    for r in rows[:max_rows]:
        vals = []
        for c in columns:
            v = r.get(c, "")
            s = str(v).replace('"', '""')
            if "," in s or '"' in s:
                s = f'"{s}"'
            vals.append(s)
        lines.append(",".join(vals))
    return "\n".join(lines)


def _extract_key_metrics_from_rows(question: str, rows):
    if not rows:
        return {}

    ask_tax = any(k in question for k in ["税", "有效税率", "税率", "除税前", "税项"])
    metrics = {}

    # Try to parse HK financial table semantics
    by_name = {}
    for r in rows:
        n = str(r.get("STD_ITEM_NAME", ""))
        if n:
            by_name[n] = r.get("AMOUNT")

    if "除税前溢利" in by_name:
        metrics["pretax_profit"] = by_name.get("除税前溢利")
    if "税项" in by_name:
        metrics["tax_item"] = by_name.get("税项")
    if "股东应占溢利" in by_name:
        metrics["net_profit"] = by_name.get("股东应占溢利")
    if "营业额" in by_name:
        metrics["revenue"] = by_name.get("营业额")

    if ask_tax and metrics.get("pretax_profit") not in (None, 0) and metrics.get("tax_item") is not None:
        metrics["effective_tax_rate"] = abs(float(metrics["tax_item"])) / abs(float(metrics["pretax_profit"]))

    return metrics


def _compare_two_stocks_60d(question: str):
    import akshare as ak

    a, b = _extract_two_tickers(question)
    if not a or not b:
        raise RuntimeError("need two tickers for compare")

    end = dt.date.today()
    start = end - dt.timedelta(days=90)

    def fetch_hist(code):
        if str(code).isdigit() and len(str(code)) == 5:
            return ak.stock_hk_hist(symbol=str(code), period="daily", start_date=start.strftime("%Y%m%d"), end_date=end.strftime("%Y%m%d"), adjust="")
        return ak.stock_zh_a_hist(symbol=str(code).zfill(6), period="daily", start_date=start.strftime("%Y%m%d"), end_date=end.strftime("%Y%m%d"), adjust="qfq")

    dfa = fetch_hist(a)
    dfb = fetch_hist(b)
    if dfa is None or dfa.empty or dfb is None or dfb.empty:
        raise RuntimeError("hist data empty for one or both tickers")

    # normalize close/volume columns
    def norm(df):
        close_col = "收盘" if "收盘" in df.columns else ("close" if "close" in df.columns else None)
        vol_col = "成交量" if "成交量" in df.columns else ("volume" if "volume" in df.columns else None)
        amt_col = "成交额" if "成交额" in df.columns else ("amount" if "amount" in df.columns else None)
        out = df.copy()
        out = out.tail(60)
        out["_close"] = out[close_col].astype(float)
        if vol_col:
            out["_vol"] = out[vol_col].astype(float)
        else:
            out["_vol"] = None
        if amt_col:
            out["_amt"] = out[amt_col].astype(float)
        else:
            out["_amt"] = None
        return out

    a60 = norm(dfa)
    b60 = norm(dfb)

    def metrics(df):
        ret = (df["_close"].iloc[-1] / df["_close"].iloc[0] - 1.0) if len(df) > 1 else 0.0
        vol = df["_close"].pct_change().std() * (252 ** 0.5)
        avg_amt = float(df["_amt"].dropna().mean()) if "_amt" in df.columns else None
        return ret, vol, avg_amt

    ra, vola, amta = metrics(a60)
    rb, volb, amtb = metrics(b60)

    diff_ret = ra - rb
    diff_vol = vola - volb
    reason = []
    reason.append("收益差异主要由区间涨跌幅决定。")
    reason.append("波动差异来自日收益率标准差，波动更高通常意味着交易情绪更强。")
    if amta is not None and amtb is not None:
        reason.append("成交额差异反映资金参与度不同。")

    return {
        "ok": True,
        "mode": "ask",
        "backend": "akshare",
        "question": question,
        "summary": f"过去60个交易日：{a}收益{ra:.2%}，{b}收益{rb:.2%}，差异{diff_ret:.2%}。",
        "comparison": {
            "ticker_a": a,
            "ticker_b": b,
            "return_60d": {a: ra, b: rb, "diff": diff_ret},
            "volatility_ann": {a: vola, b: volb, "diff": diff_vol},
            "avg_amount": {a: amta, b: amtb},
            "explain": reason,
        },
        "data": {
            "a_rows": a60.tail(20).to_dict(orient="records"),
            "b_rows": b60.tail(20).to_dict(orient="records"),
        },
    }


def _xq_hot_rank_5d(question: str):
    import akshare as ak
    # AkShare雪球接口当前为快照榜；这里聚合三类榜（关注/讨论/交易）作为近5日替代热度视角
    follow = ak.stock_hot_follow_xq(symbol="最热门")
    tweet = ak.stock_hot_tweet_xq(symbol="最热门")
    deal = ak.stock_hot_deal_xq(symbol="最热门")

    def to_scores(df, w):
        if df is None or df.empty:
            return {}
        code_col = "代码" if "代码" in df.columns else ("股票代码" if "股票代码" in df.columns else df.columns[0])
        name_col = "股票简称" if "股票简称" in df.columns else ("名称" if "名称" in df.columns else (df.columns[1] if len(df.columns) > 1 else df.columns[0]))
        out = {}
        for i, r in df.head(100).reset_index(drop=True).iterrows():
            c = str(r.get(code_col))
            n = str(r.get(name_col))
            score = (100 - i) * w
            out[c] = {"code": c, "name": n, "score": out.get(c, {}).get("score", 0) + score}
        return out

    s = {}
    for part in [to_scores(follow, 1.0), to_scores(tweet, 1.0), to_scores(deal, 1.0)]:
        for k, v in part.items():
            if k not in s:
                s[k] = v
            else:
                s[k]["score"] += v["score"]

    top = sorted(s.values(), key=lambda x: x["score"], reverse=True)[:50]
    return {
        "ok": True,
        "mode": "ask",
        "backend": "akshare",
        "question": question,
        "summary": "返回雪球热股综合榜（关注+讨论+交易快照聚合）。注：AkShare 雪球接口不直接提供逐日历史榜单。",
        "data": {"rows": top},
    }


def _extract_period_days(question: str, default_days: int = 30) -> int:
    m = re.search(r"(近|过去|最近)\s*(\d{1,4})\s*天", question)
    if m:
        return max(1, min(3650, int(m.group(2))))
    if "近一年" in question or "最近一年" in question:
        return 365
    if "近三年" in question or "最近三年" in question:
        return 365 * 3
    return default_days


def _call_df(func, kwargs, max_rows):
    df = func(**kwargs) if kwargs else func()
    rows = _df_to_records(df, limit=max_rows)
    cols = list(df.columns) if hasattr(df, "columns") else []
    return cols, rows


def _intent_modules(question: str, max_rows: int = 50):
    import akshare as ak

    q = question
    ticker = _extract_ticker_from_text(q)
    end = dt.date.today()
    start = end - dt.timedelta(days=_extract_period_days(q, 30))

    def ok_payload(module, summary, function, kwargs, cols, rows, derived=None):
        return {
            "ok": True,
            "mode": "ask",
            "backend": "akshare",
            "question": q,
            "plan": {
                "chosen_function": function,
                "kwargs": kwargs,
                "module": module,
            },
            "summary": summary,
            "derived": derived or {},
            "data": {
                "columns": cols,
                "rows": rows,
                "csv": _rows_to_csv(cols, rows),
            },
        }

    # 1) 资金流
    if "资金流" in q:
        if ticker:
            market = "sh" if str(ticker).startswith("6") else "sz"
            kwargs = {"stock": str(ticker).zfill(6), "market": market}
            cols, rows = _call_df(ak.stock_individual_fund_flow, kwargs, max_rows)
            return ok_payload("fund_flow", f"返回个股资金流：{ticker}", "stock_individual_fund_flow", kwargs, cols, rows)
        kwargs = {}
        cols, rows = _call_df(ak.stock_market_fund_flow, kwargs, max_rows)
        return ok_payload("fund_flow", "返回市场资金流总览", "stock_market_fund_flow", kwargs, cols, rows)

    # 2) 北向/沪深港通
    if any(k in q for k in ["北向", "沪深港通", "沪股通", "深股通", "港股通"]):
        if any(k in q for k in ["持股", "排行", "排名"]):
            market = "沪股通"
            if "深股通" in q:
                market = "深股通"
            elif "港股通" in q:
                market = "港股通"
            kwargs = {"market": market, "indicator": "5日排行"}
            cols, rows = _call_df(ak.stock_hsgt_hold_stock_em, kwargs, max_rows)
            return ok_payload("hsgt", f"返回{market}持股排行", "stock_hsgt_hold_stock_em", kwargs, cols, rows)
        kwargs = {}
        cols, rows = _call_df(ak.stock_hsgt_fund_flow_summary_em, kwargs, max_rows)
        return ok_payload("hsgt", "返回沪深港通资金流汇总", "stock_hsgt_fund_flow_summary_em", kwargs, cols, rows)

    # 3) 两融
    if any(k in q for k in ["两融", "融资融券", "融资余额", "融券余额"]):
        if "深" in q:
            kwargs = {"date": end.strftime("%Y%m%d")}
            cols, rows = _call_df(ak.stock_margin_szse, kwargs, max_rows)
            return ok_payload("margin", "返回深市融资融券数据", "stock_margin_szse", kwargs, cols, rows)
        kwargs = {"start_date": start.strftime("%Y%m%d"), "end_date": end.strftime("%Y%m%d")}
        cols, rows = _call_df(ak.stock_margin_sse, kwargs, max_rows)
        return ok_payload("margin", "返回沪市融资融券数据", "stock_margin_sse", kwargs, cols, rows)

    # 4) 龙虎榜
    if "龙虎榜" in q:
        kwargs = {"start_date": start.strftime("%Y%m%d"), "end_date": end.strftime("%Y%m%d")}
        cols, rows = _call_df(ak.stock_lhb_detail_em, kwargs, max_rows)
        return ok_payload("lhb", "返回龙虎榜明细", "stock_lhb_detail_em", kwargs, cols, rows)

    # 5) 大宗交易
    if "大宗交易" in q:
        kwargs = {}
        cols, rows = _call_df(ak.stock_dzjy_sctj, kwargs, max_rows)
        return ok_payload("dzjy", "返回大宗交易市场统计", "stock_dzjy_sctj", kwargs, cols, rows)

    # 6) 估值
    if any(k in q for k in ["估值", "市值", "PE", "PB", "pe", "pb"]):
        if ticker and str(ticker).isdigit() and len(str(ticker)) == 5:
            kwargs = {"symbol": str(ticker).zfill(5), "indicator": "总市值", "period": "近一年"}
            cols, rows = _call_df(ak.stock_hk_valuation_baidu, kwargs, max_rows)
            return ok_payload("valuation", f"返回港股估值序列：{ticker}", "stock_hk_valuation_baidu", kwargs, cols, rows)
        if ticker:
            kwargs = {"symbol": str(ticker).zfill(6), "indicator": "总市值", "period": "近一年"}
            cols, rows = _call_df(ak.stock_zh_valuation_baidu, kwargs, max_rows)
            return ok_payload("valuation", f"返回A股估值序列：{ticker}", "stock_zh_valuation_baidu", kwargs, cols, rows)

    # 7) 解禁
    if any(k in q for k in ["解禁", "限售"]):
        kwargs = {"symbol": "全部股票", "start_date": start.strftime("%Y%m%d"), "end_date": end.strftime("%Y%m%d")}
        cols, rows = _call_df(ak.stock_restricted_release_summary_em, kwargs, max_rows)
        return ok_payload("restricted_release", "返回限售解禁汇总", "stock_restricted_release_summary_em", kwargs, cols, rows)

    # 8) 增减持
    if any(k in q for k in ["增减持", "高管持股", "董监高"]):
        kwargs = {"symbol": "全部"}
        cols, rows = _call_df(ak.stock_ggcg_em, kwargs, max_rows)
        return ok_payload("ggcg", "返回高管持股变动", "stock_ggcg_em", kwargs, cols, rows)

    # 9) 回购
    if "回购" in q:
        kwargs = {}
        cols, rows = _call_df(ak.stock_repurchase_em, kwargs, max_rows)
        return ok_payload("repurchase", "返回回购数据", "stock_repurchase_em", kwargs, cols, rows)

    # 10) 公告
    if any(k in q for k in ["公告", "公告列表", "公告摘要"]):
        kwargs = {"symbol": "全部", "date": end.strftime("%Y%m%d")}
        cols, rows = _call_df(ak.stock_notice_report, kwargs, max_rows)
        return ok_payload("notice", "返回公告快照", "stock_notice_report", kwargs, cols, rows)

    # 11) 板块
    if any(k in q for k in ["板块", "概念", "行业"]):
        board_name = "CPO概念"
        m = re.search(r"[\"“](.*?)[\"”]", q)
        if m and m.group(1).strip():
            board_name = m.group(1).strip()
        if "行业" in q:
            kwargs = {"symbol": board_name, "start_date": start.strftime("%Y%m%d"), "end_date": end.strftime("%Y%m%d"), "period": "日k", "adjust": ""}
            cols, rows = _call_df(ak.stock_board_industry_hist_em, kwargs, max_rows)
            return ok_payload("board", f"返回行业板块历史：{board_name}", "stock_board_industry_hist_em", kwargs, cols, rows)
        kwargs = {"symbol": board_name, "period": "daily", "start_date": start.strftime("%Y%m%d"), "end_date": end.strftime("%Y%m%d"), "adjust": ""}
        cols, rows = _call_df(ak.stock_board_concept_hist_em, kwargs, max_rows)
        return ok_payload("board", f"返回概念板块历史：{board_name}", "stock_board_concept_hist_em", kwargs, cols, rows)

    # 12) 东方财富热榜
    if any(k in q for k in ["热榜", "人气榜", "热门股"]):
        kwargs = {}
        cols, rows = _call_df(ak.stock_hot_rank_em, kwargs, max_rows)
        return ok_payload("hot_rank", "返回东方财富热股榜", "stock_hot_rank_em", kwargs, cols, rows)

    # 13) 研报
    if any(k in q for k in ["研报", "评级", "目标价"]):
        if ticker:
            kwargs = {"symbol": str(ticker).zfill(6 if len(str(ticker)) != 5 else 5)}
            cols, rows = _call_df(ak.stock_research_report_em, kwargs, max_rows)
            return ok_payload("research_report", f"返回个股研报：{ticker}", "stock_research_report_em", kwargs, cols, rows)

    return None


def run_ask_akshare(question: str, max_rows: int = 50):
    import akshare as ak

    # specialized intents first
    if ("过去60" in question or "60天" in question) and any(k in question for k in ["差异", "比较", "对比"]):
        try:
            return _compare_two_stocks_60d(question)
        except Exception as e:
            return {"ok": False, "mode": "ask", "backend": "akshare", "question": question, "error": str(e), "hint": error_hint(str(e))}

    if ("雪球" in question) and any(k in question for k in ["热股", "排行榜", "榜"]):
        try:
            return _xq_hot_rank_5d(question)
        except Exception as e:
            return {"ok": False, "mode": "ask", "backend": "akshare", "question": question, "error": str(e), "hint": error_hint(str(e))}

    # expanded intent modules across major AkShare stock domains
    try:
        intent_payload = _intent_modules(question, max_rows=max_rows)
        if intent_payload is not None:
            return intent_payload
    except Exception as e:
        # let generic router continue if specific module fails to match stably
        pass

    funcs = _ak_functions_stock(ak)
    scored = sorted([(f, _score_func(f, question)) for f in funcs], key=lambda x: x[1], reverse=True)
    scored = [x for x in scored if x[1] > 0]
    if not scored:
        raise RuntimeError("No candidate AkShare stock function matched the question")

    attempts = []
    hits = []

    for fname, score in scored[:12]:
        f = getattr(ak, fname)
        kwargs, missing = _infer_args(f, question, fname)
        if missing:
            attempts.append({"function": fname, "score": score, "status": "skip", "reason": f"missing required args: {missing}", "kwargs": kwargs})
            continue

        try:
            result = f(**kwargs) if kwargs else f()
            records = _df_to_records(result, limit=max_rows)
            cols = list(result.columns) if hasattr(result, "columns") else []
            if len(records) == 0:
                attempts.append({"function": fname, "score": score, "status": "empty", "kwargs": kwargs})
                continue

            metrics = _extract_key_metrics_from_rows(question, records)
            hits.append({
                "function": fname,
                "score": score,
                "kwargs": kwargs,
                "columns": cols,
                "rows": records,
                "derived": metrics,
            })
            attempts.append({"function": fname, "score": score, "status": "ok", "kwargs": kwargs, "rows": len(records)})

            # keep a few successful interfaces, don't over-fetch
            if len(hits) >= 3:
                break
        except Exception as e:
            attempts.append({"function": fname, "score": score, "status": "error", "kwargs": kwargs, "error": str(e)[:240]})

    if not hits:
        return {
            "ok": False,
            "mode": "ask",
            "backend": "akshare",
            "question": question,
            "error": "All candidate functions failed or returned empty",
            "hint": "请补充：市场（A/H/US）、标的代码、日期区间、指标关键词（如估值/财务/行情）。",
            "attempts": attempts,
        }

    primary = hits[0]
    summary = f"命中 {len(hits)} 个接口，主接口 {primary['function']}，展示主接口前 {len(primary['rows'])} 行。"

    return {
        "ok": True,
        "mode": "ask",
        "backend": "akshare",
        "question": question,
        "plan": {
            "chosen_function": primary["function"],
            "kwargs": primary["kwargs"],
            "score": primary["score"],
            "multi_hits": [h["function"] for h in hits],
        },
        "summary": summary,
        "derived": primary.get("derived", {}),
        "data": {
            "columns": primary["columns"],
            "rows": primary["rows"],
            "csv": _rows_to_csv(primary["columns"], primary["rows"]),
        },
        "extra_hits": [
            {
                "function": h["function"],
                "kwargs": h["kwargs"],
                "derived": h.get("derived", {}),
                "columns": h["columns"],
                "rows": h["rows"],
            }
            for h in hits[1:]
        ],
        "attempts": attempts,
    }


def list_capabilities_akshare():
    import akshare as ak
    out = []
    for n in sorted([x for x in dir(ak) if x.startswith("stock_") and callable(getattr(ak, x))]):
        f = getattr(ak, n)
        try:
            sig = str(inspect.signature(f))
        except Exception:
            sig = "()"
        doc = (inspect.getdoc(f) or "").split("\n")[0]
        out.append({"function": n, "signature": sig, "doc": doc})
    return {"ok": True, "backend": "akshare", "count": len(out), "capabilities": out}


def run_self_test(python_bin: str, legacy_script: str):
    checks = []
    try:
        legacy = run_legacy(python_bin, legacy_script, ["--self-test", "--json", "--ticker", "00700"])
        checks.append({"name": "legacy.runtime", "ok": bool(legacy.get("ok"))})
    except Exception as e:
        checks.append({"name": "legacy.runtime", "ok": False, "error": str(e), "hint": error_hint(str(e))})

    try:
        import akshare as ak  # noqa
        checks.append({"name": "akshare.import", "ok": True})
    except Exception as e:
        checks.append({"name": "akshare.import", "ok": False, "error": str(e), "hint": error_hint(str(e))})

    return {"ok": all(c.get("ok") for c in checks), "checks": checks}


def main():
    parser = argparse.ArgumentParser(description="cn-hk-findata backend adapter")
    parser.add_argument("--backend", choices=["legacy", "akshare", "financemcp"], default="legacy")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--ticker", type=str)
    parser.add_argument("--ask", type=str, help="Natural language question for auto-routing over AkShare stock_* interfaces")
    parser.add_argument("--max-rows", type=int, default=50)
    parser.add_argument("--list-capabilities", action="store_true", help="List all AkShare stock_* callable capabilities")

    # passthrough flags for compatibility
    parser.add_argument("--limit", type=int, default=10)
    parser.add_argument("--max-pages", type=int, default=1)
    parser.add_argument("--date-from", type=str, default="")
    parser.add_argument("--date-to", type=str, default="")
    parser.add_argument("--list-filings", action="store_true")
    parser.add_argument("--financials", action="store_true")
    parser.add_argument("--search-text", type=str)
    parser.add_argument("--facts-metric", type=str)
    parser.add_argument("--facts-limit", type=int, default=5)
    parser.add_argument("--report-index", type=int)
    parser.add_argument("--report-keyword", type=str)
    parser.add_argument("--read-report-index", type=int)
    parser.add_argument("--extract-financials-index", type=int)
    parser.add_argument("--read-report-keyword", type=str)
    parser.add_argument("--extract-financials-keyword", type=str)
    parser.add_argument("--extract-financials-latest", action="store_true")
    parser.add_argument("--max-chars", type=int, default=12000)
    parser.add_argument("--ocr-fallback", choices=["true", "false"], default="true")
    parser.add_argument("--window", type=int, default=200)
    parser.add_argument("--max-matches", type=int, default=5)

    args = parser.parse_args()

    skill_dir = Path(__file__).resolve().parents[1]
    legacy_script = str(skill_dir / "fetch_announcements.py")
    python_bin = sys.executable

    try:
        if args.self_test:
            emit(run_self_test(python_bin, legacy_script))
            return

        if args.backend == "legacy":
            argv = [a for a in sys.argv[1:] if a not in ("--backend", "legacy", "akshare", "financemcp")]
            payload = run_legacy(python_bin, legacy_script, argv)
            if isinstance(payload, dict):
                payload.setdefault("backend", "legacy")
            emit(payload)
            return

        if args.list_capabilities:
            if args.backend != "akshare":
                raise RuntimeError("--list-capabilities currently supports backend=akshare only")
            emit(list_capabilities_akshare())
            return

        if args.ask:
            if args.backend != "akshare":
                raise RuntimeError("--ask currently supports backend=akshare only")
            emit(run_ask_akshare(args.ask, max_rows=args.max_rows))
            return

        if not args.ticker:
            raise RuntimeError("--ticker is required")

        if args.financials or args.extract_financials_latest or args.extract_financials_index or args.extract_financials_keyword:
            if args.backend == "akshare":
                emit(build_financials_from_akshare(args))
                return

        # fallback for non-implemented modes
        argv = [a for a in sys.argv[1:] if a not in ("--backend", "legacy", "akshare", "financemcp")]
        payload = run_legacy(python_bin, legacy_script, argv)
        if isinstance(payload, dict):
            payload["backend"] = "legacy-fallback"
            payload["note"] = f"Mode not yet supported by backend={args.backend}, fallback to legacy extractor."
        emit(payload)

    except Exception as e:
        emit({"ok": False, "error": str(e), "hint": error_hint(str(e))})


if __name__ == "__main__":
    main()
