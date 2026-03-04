---
name: cn-hk-findata
description: China/HK/US stock-data analyst skill powered by cninfo + AkShare stock interfaces. Use when user asks natural-language stock questions (行情、财务、估值、资金流、热榜、对比、趋势) and needs executable retrieval + structured output with source trace.
---

# CN/HK FinData Skill (NL-Router + Structured Delivery)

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

## 0) Preflight (always first)

```bash
bash skills/cn-hk-findata/run.sh --self-test --json
```

If `ok=false`:
1) Stop.
2) Report failing checks.
3) Include returned `hint`.

---

## 1) Capability Discovery (for model routing)

When user asks “能做什么 / 支持哪些接口 / 是否全量覆盖”：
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
- 财务/税率/估值
- 热榜/人气榜
- 趋势与结构化表格输出

### What `--ask` returns
- `summary`: human-readable summary
- `plan`: chosen function + inferred kwargs + multi-hit functions
- `derived`: extracted key metrics (when available)
- `data.rows`: primary table
- `data.csv`: CSV string for downstream use
- `extra_hits`: secondary successful interfaces
- `attempts`: tried/failed/skipped interfaces for explainability

---

## 3) Deterministic Commands (when user asks explicitly)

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

## 4) Natural-Language Routing Policy (must follow)

1. **Use `--ask` first** for free-form question.
2. If `--ask` returns `ok=true`, use its structured result directly.
3. If `--ask` returns `ok=false`:
   - surface `error + hint`
   - ask a minimal clarification (market/ticker/date/metric)
4. Never override returned data with guessed explanations.

### Specialized intents currently supported in `--ask`
- 双股票过去60天对比（收益、波动、成交额 + explain 字段）
- 雪球热股榜（快照聚合）
- 港股利润表税项/税前利润/有效税率提取
- 资金流（个股/全市场）
- 北向/沪深港通（资金汇总、持股排行）
- 两融（沪/深）
- 龙虎榜明细
- 大宗交易市场统计
- A/H 估值序列
- 限售解禁汇总
- 高管增减持
- 回购数据
- 公告快照
- 板块（概念/行业）历史
- 东方财富热股榜
- 个股研报

---

## 5) Output Contract (assistant reply formatting)

For user-facing answers, always produce:

1) **结论（1-3行）**
- Direct answer first (e.g., 谁涨得更多、有效税率多少、榜单前10是谁)

2) **关键数据（bullet）**
- Only values from output JSON
- Include units and periods

3) **调用与来源（bullet）**
- `plan.chosen_function`
- key kwargs
- mention if data is snapshot/aggregated

4) **数据质量提示（if needed）**
- network/proxy issue
- fallback used
- missing fields/null

Never output markdown tables on Discord; use bullets.

---

## 6) Reasoning/Explanation Guardrails

When user asks “为什么”：
- Use only measurable proxies from retrieved data (return, volatility, amount, rank movement, factor fields).
- Label as “数据支持的解释” rather than causal certainty.
- If evidence is insufficient, explicitly say “现有接口不足以做因果归因”。

---

## 7) Failure Handling

If command returns `ok=false`:
- Reply with:
  - `error`
  - `hint`
  - one concrete next step (e.g., provide ticker/date or retry after network fix)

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

# NL question
bash skills/cn-hk-findata/run.sh --json --backend akshare --ask "中际旭创和天孚通信过去60天股价表现有什么差异？为什么？"

# NL hot rank
bash skills/cn-hk-findata/run.sh --json --backend akshare --ask "过去5天的雪球热股排行榜有哪些股票？"

# deterministic HK financials
bash skills/cn-hk-findata/run.sh --json --backend akshare --ticker 00700 --financials
```
