# 基金实时信息获取方式调研报告

> 日期：2026-10-30 ｜ 模式：deep → deep ｜ 查询：复用 0 / 新搜 12（含空结果 1）｜ 读取 URL：7/8 ｜ prime：0/3（预算保留未用）

## 摘要

fundgz 实时估值通道已死亡——本轮由编排者**一手探测确认**（HTTP 200 + 「页面未找到-东方财富网」软 404），并有 4 个相互独立的二手来源交叉（2026-07 至 2026-10）。但「实时估值」品类没死：易天富（etf88.com）当天实测存活，免登录 JSON 接口返回**分钟级**自建估算估值（季报持仓×实时行情），自带偏离度对账与可信度分级。场外基金的可行路径收敛为四条：pingzhongdata 日净值（一手确认存活，非实时）、易天富类第三方估算站（实时但非官方）、券商 Level1/2 行情（授权合规但覆盖场内）、自建估算（lilac Fund 项目路线）。开源生态（leek-fund 3.8k★、xalpha 2.7k★、Qbot 18.7k★）的 master 分支仍挂着 fundgz 死代码——单源依赖之死至少打断了 4+ 个下游项目，是 FCLI 当前 FundNavQuoteSource 单源结构的预演。

## 发现

### q1 · 当前项目已有源（本地审计，answered）

| 源 | 接口 | 覆盖 | 数据种类 |
|---|---|---|---|
| SinaQuoteSource | sina 批量 text 协议 | CN 股票/指数/场内 ETF/LOF | 实时 |
| EastmoneyQuoteSource | push2 JSON | CN/HK/US 股票/指数/场内基金 | 实时 |
| FundNavQuoteSource | fund.eastmoney.com/pingzhongdata（JS 正则解析） | CN 场外基金 | **日净值（非实时）** |
| （内联）QuoteService._fetch_global_batch | 东财 batch_quote_url | GLOBAL 指数 | 实时 |

结构问题：fund_source 特殊参数化、Global 批量内联在编排层、单只与批量降级顺序不一致（eastmoney→sina vs sina→eastmoney）。详见 `parts/q1-local-audit.md`。

### q4 · fundgz 可用性（answered，high 置信）

- **一手探测（2026-10-30）**：`fundgz.1234567.com.cn/js/000001.js` 返回 200 + 3924B HTML 错误页「页面未找到-东方财富网」——资源级下线（软 404），非封禁非限流 [S9]
- 独立二手交叉：GoFundBot「接口返回的是 不存在」（2026-07-22，最早）[S2]、cn-funds-mcp「不能用了」（2026-07-24）[S1]、lilac Fund 立项文档「fundgz 已失效，正是本项目需求的起点」（2026-10-23）[S3]
- **时间线只能确证「不晚于 2026-07-22」**；本项目代码注释的「2026-01 被监管全面下架」单源无引用，2026-01 至 07 有证据空窗，且软 404 无法反推监管归因（low 置信，如实标注）

### q3 · 非官方接口与开源生态（answered，high 置信）

- **pingzhongdata 日净值一手确认存活**（200、764KB、完整 Data_netWorthTrend 序列）[S9]——FCLI 当前生产路径有效，是事实主流替代；但 lilac Fund TECH-PRD 将其列为「非正式 API 同类风险」[S3]
- 开源库全线残留：leek-fund master 仍调 fundgz 且写死 2020 年 rt 时间戳、无 failover [S4]；xalpha realtime 模块整体 deprecated（弃用理由是模块定位而非失效）[S5]；Qbot/fund-helper-vscode 等同理。**代码存在 ≠ 调用成功**，全部为未修复存量

### q6 · 场外基金盘中实时估值的可行路径（answered）

1. **第三方估算站（新发现）**：易天富 etf88.com 当天 13:13 实测存活，`/fundcode/getfundguzhi` 免登录返回分钟级估计净值；自建模型（季报持仓×实时行情），字段组 `gzmodel/using_alt_estimate/report_age_days/gzrisk_level/偏离度` 是"估值溯源元数据"的现成蓝本 [S8]
2. **自建估算**：lilac Fund（2026-10 立项）路线——四个数据适配器 + 探活加固（适配器接口化、上游结构变化检测、降级矩阵、失败留痕）[S3]
3. **pingzhongdata 日净值**：可用但非实时 [S9]
4. **券商 Level1/2 行情**：合规但只覆盖场内；Ptrade 快照含 iopv 字段的实战文被微信风控拦截，仅摘要级线索（low）

### q2 · 官方/授权商业渠道（partial）

- 深市 SZSI 官方授权体系：124 家数据商（2026-09-11 更新、每月 10 日刷新），层级 **L2 ⊃ L1 ⊃ 延迟**，Vendor/End-User 双轨申请（szsi_mds@szse.cn）；东方财富/同花顺/华泰持 L2 [S6]
- 缺口：名录页无 IOPV/ETF 专列（IOPV 授权范围未确认）；沪市 SSE 未取证；HKEX 2024 名录仅摘要级

### q5 · 全球 NAV API（partial）

两轮检索（sogou 反爬×3、bing 误解析）未见权威 intraday NAV API 文档，仅门户站与泛行情 API 盘点——**残缺引擎上的负面结论，非穷尽检索**（low）。

## 最强反驳

（verifier lead 裁决 + 已闭环）核心失效结论此前全为二手、0 次一手探测——已由编排者当日 curl 补齐（fundgz=200+软404 / pingzhongdata=正常）。**剩余最强反驳**：易天富依赖非正式接口与自建模型，单站点、无交叉验证、字段自曝模型脆弱性（`using_alt_estimate`/`report_age_days`），长期依赖置信度 low-medium，随时可能步 fundgz 后尘。

## 未解问题

1. IOPV 授权范围与沪市 SSE 授权名录未取证；Ptrade IOPV 文正文被微信风控拦截
2. 「2026-01 失效时间」「监管归因」单源存疑（可补 Wayback 快照或 2026 上半年带时间戳 issue）
3. q5 全球 intraday NAV API 属残缺检索的负面结论
4. lilac Fund 四个适配器的具体数据源（前置 ISSUE-004~007）未读取
5. 易天富接口限频/字段稳定性未多次采样

## 架构启示（对 FCLI 多源行情重构）

1. **关键数据类型禁止单源**：fundgz 之死同时打死 4+ 下游项目；FCLI 的 FundNavQuoteSource 是下一个预演对象
2. **探活验内容 schema 而非 HTTP 状态**：fundgz 死法是 200+软404；本地 `Data_netWorthTrend not in text → None` 只记 debug，应升级为可定位告警
3. **估值≠净值，是独立数据种类**：易天富的偏离度/可信度字段组证明估值需要溯源元数据，防估算值冒充净值（强化本地 DATA_TYPE 标签体系）
4. **官方/非官方通道显式分层** + 实时价/估值/日净值三种期望新鲜度
5. **失败留痕 + 统一优先序**：把单只/批量两套降级序统一，失败历史让上游改版从偶发 bug 变成可观测趋势

## 引用

- S1: cn-funds-mcp issue「不能用了」— https://github.com/smallke/cn-funds-mcp/issues/1 — github — 2026-07-24
- S2: GoFundBot issue「实时估值的接口不存在」— https://github.com/Sebastian6848/GoFundBot/issues/10 — github — 2026-07-22
- S3: lilac-xky/Fund ISSUE-025 数据源失效降级与多源探活加固 — https://github.com/lilac-xky/Fund/issues/25 — github — 2026-10-23
- S4: leek-fund fundService.ts — https://github.com/LeekHub/leek-fund/blob/master/src/explorer/fundService.ts — github — 2026-06-30
- S5: xalpha realtime.py — https://github.com/refraction-ray/xalpha/blob/master/xalpha/realtime.py — github — 2026-07-25
- S6: SZSI Licensed Data Vendor List — http://www.szsi.cn/cpfw/overseas/market/licensed/ — glb — 2026-09-11
- S8: 易天富实时估值页（实测）— https://www.etf88.com/datacenter/jj/jjdata_gz_index.html — cn — 2026-10-30
- S9: fundgz/pingzhongdata 一手探测（orchestrator）— https://fundgz.1234567.com.cn/js/000001.js — human — 2026-10-30

## Meta

- lane 健康：cn 部分降级（sogou 全程反爬，靠 csdn/juejin/issues 补位）/ glb ok（bing 主、duckduckgo 补、brave 429）/ github ok（gh CLI）/ zhihu 未用 / prime 未用（预算保留）
- model_usage：search/reader/verifier_search/verifier_reader = glm-5.3-flash/high；github/verifier/synthesis = glm-5.3/high（harness 无 glm 模型名，flash→haiku、base→sonnet 映射，能力等级一致；详见 findings.json meta.harness_note）
- read_urls：7 个（S1-S6、S8）；rejected_urls：6 个（HKEX 2024 PDF、微信 Ptrade 文、zhihu 背景文、etf.com.cn、jijindou、hackernoon）
- 降级记录：cn sogou 反爬、glb brave 429、微信 Ptrade 三通道全败——置信度已相应降级
- contrarian_run: true（qV1-qV4 + verifier-reader + verifier-lead 全流程）
- 任务目录：reports/research/fund-realtime-sources
