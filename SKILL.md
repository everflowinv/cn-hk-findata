---
name: cn-hk-findata
description: China/HK/US stock-data analyst skill powered by cninfo + AkShare stock interfaces. Use when user asks natural-language stock questions (行情、财务、估值、资金流、热榜、对比、趋势) and needs executable retrieval + structured output with source trace.
---

# CN/HK FinData Skill v2 (Registry-Router + Structured Delivery)

⚠️ **CRITICAL: NO HALLUCINATIONS**
- Never invent values, dates, links, rankings, or reasons.
- Every number must come from command output.
- If command fails, return `error + hint` and stop.

⚠️ **CRITICAL: EXECUTION RULE**
- Do NOT write ad-hoc Python/curl for user tasks.
- Always run through:
```bash
bash skills/cn-hk-findata/run.sh ...
```

---

## Architecture (v2 — Registry-Based)

Intent routing uses `scripts/intent_registry.yaml` (48 intents):
- **Layer 1**: YAML registry keyword matching (score ≥ 3 → direct hit)
- **Layer 2**: Generic fallback router (score-based over all 399 stock_* functions)
- **Layer 3**: Specialized handlers (60-day compare, XQ hot rank)

Adding new intents: edit `intent_registry.yaml` only — no code changes needed.

Company name → ticker resolution: `scripts/stock_name_cache.json` (5500+ entries, pre-built).

---

## 0) Preflight (always first)

```bash
bash skills/cn-hk-findata/run.sh --self-test --json
```

If `ok=false`:
1) Stop.
2) Report failing checks (legacy, akshare, registry, name_cache).
3) Include returned `hint`.

---

## 1) Capability Discovery (for model routing)

When user asks "能做什么 / 支持哪些接口 / 是否全量覆盖"：
```bash
bash skills/cn-hk-findata/run.sh --json --backend akshare --list-capabilities
```

Use this as the authoritative function inventory (AkShare `stock_*`).

---

## 2) Primary Entry: Natural Language Questions

Default for open-ended stock questions:
```bash
bash skills/cn-hk-findata/run.sh --json --backend akshare --ask "<用户问题>" --max-rows 50
```

Use this for:
- 个股/双股对比
- 行情区间表现
- 财务三表 (A股/港股)
- 业绩预告/快报/报表
- 涨停/跌停/异动池
- 股东分析 (十大股东/股东户数/基金/主要股东)
- 机构调研、分红配送
- 财务/税率/估值指标
- 热榜/人气榜
- 研报、分析师排名
- IPO/打新、ESG评级
- 美股/港股历史行情

### What `--ask` returns
- `summary`: human-readable summary
- `plan.module`: matched registry intent ID (or fallback function)
- `plan.chosen_function`: AkShare function called
- `plan.kwargs`: resolved arguments
- `plan.score`: match confidence score
- `data.rows`: primary table
- `data.csv`: CSV string for downstream use
- `extra_hits`: secondary successful interfaces (fallback only)
- `attempts`: tried/failed/skipped interfaces for explainability

---

## 3) Registry-Supported Intent Categories (48 intents)

### 资金流 & 市场资金
- `fund_flow_individual` — 个股资金流向
- `fund_flow_market` — 市场整体资金流向
- `hsgt_hold` / `hsgt_fund_flow` — 沪深港通持股/资金

### 财务报表
- `financial_a_income` / `financial_a_balance` / `financial_a_cashflow` — A股三表
- `financial_hk_income` / `financial_hk_balance` / `financial_hk_cashflow` — 港股三表
- `financial_indicator` — 财务分析指标 (ROE/ROA等)

### 业绩
- `yjyg` / `yjkb` / `yjbb` — 业绩预告/快报/报表

### 涨跌停 & 异动
- `zt_pool` / `zt_pool_strong` / `dt_pool` — 涨停/强势/跌停池
- `stock_changes` — 盘中异动

### 股东分析
- `top10_holders` — 前十大流通股东
- `shareholder_count` — 股东户数变化
- `circulate_holder` / `fund_holder` / `main_holder` — 流通股东/基金/主要股东

### 行情
- `hist_a` / `hist_hk` / `us_hist` — A/港/美股历史行情
- `valuation_a` / `valuation_hk` — 估值序列

### 交易 & 监管
- `lhb` — 龙虎榜
- `dzjy` — 大宗交易
- `margin_sse` / `margin_szse` — 两融
- `restricted_release` — 限售解禁
- `ggcg` — 高管增减持
- `repurchase` — 回购
- `pledge_ratio` — 股权质押

### 其他
- `hot_rank` / `research_report` / `notice` — 热榜/研报/公告
- `board_concept` / `board_industry` — 板块行情
- `individual_info` — 个股基本信息
- `jgdy` — 机构调研
- `fhps` — 分红配送
- `ipo_dxsyl` / `ipo_xgsglb` — 打新/新股申购
- `esg` — ESG评级
- `analyst_rank` — 分析师排名

---

## 4) Deterministic Commands (when user asks explicitly)

### A) Recent filings list (cninfo)
```bash
bash skills/cn-hk-findata/run.sh --json --ticker <TICKER> --limit 120 --max-pages 8 --list-filings
```

### B) Financial extraction (HK preferred via AkShare)
```bash
bash skills/cn-hk-findata/run.sh --json --backend akshare --ticker <TICKER> --financials
```

### C) Filing keyword search (cninfo report text)
```bash
bash skills/cn-hk-findata/run.sh --json --ticker <TICKER> --limit 200 --max-pages 12 --search-text "<KEYWORD>" --report-keyword "年度报告"
```

### D) Filing-based metric facts series
```bash
bash skills/cn-hk-findata/run.sh --json --ticker <TICKER> --max-pages 10 --facts-metric <METRIC> --facts-limit 5
```
Allowed metrics: `revenue net_profit gross_profit operating_profit assets liabilities operating_cashflow`

---

## 5) Natural-Language Routing Policy (must follow)

1. **Use `--ask` first** for free-form question.
2. If `--ask` returns `ok=true`, use its structured result directly.
3. If `--ask` returns `ok=false`:
   - surface `error + hint`
   - ask a minimal clarification (market/ticker/date/metric)
4. Never override returned data with guessed explanations.

---

## 6) Output Contract (assistant reply formatting)

For user-facing answers, always produce:

1) **结论（1-3行）** — Direct answer first
2) **关键数据（bullet）** — Only values from output JSON, with units and periods
3) **调用与来源（bullet）** — `plan.chosen_function` + key kwargs + module ID
4) **数据质量提示（if needed）** — network issues, fallback used, missing fields

Never output markdown tables on Discord; use bullets.

---

## 7) Failure Handling

If command returns `ok=false`:
- Reply with: `error` + `hint` + one concrete next step

If network/proxy errors occur:
- do not fabricate fallback numbers
- explicitly mark as environment connectivity issue

---

## 8) Quick Commands

```bash
# self-test
bash skills/cn-hk-findata/run.sh --self-test --json

# list all stock_* capabilities
bash skills/cn-hk-findata/run.sh --json --backend akshare --list-capabilities

# NL question examples
bash skills/cn-hk-findata/run.sh --json --backend akshare --ask "茅台资金流向"
bash skills/cn-hk-findata/run.sh --json --backend akshare --ask "今日涨停"
bash skills/cn-hk-findata/run.sh --json --backend akshare --ask "宁德时代利润表"
bash skills/cn-hk-findata/run.sh --json --backend akshare --ask "业绩预告"
bash skills/cn-hk-findata/run.sh --json --backend akshare --ask "600519股东户数"
bash skills/cn-hk-findata/run.sh --json --backend akshare --ask "茅台前十大股东"
bash skills/cn-hk-findata/run.sh --json --backend akshare --ask "中际旭创和天孚通信过去60天股价表现有什么差异？"
bash skills/cn-hk-findata/run.sh --json --backend akshare --ask "过去5天的雪球热股排行榜有哪些股票？"

# deterministic HK financials
bash skills/cn-hk-findata/run.sh --json --backend akshare --ticker 00700 --financials
```
