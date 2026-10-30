# q1 本地审计：当前项目已支持的基金行情来源（local lane，orchestrator 产出）

- date: 2026-10-30
- lane: local（代码审计，无网络）

## 结论

| 源 | 类/位置 | 接口 | 覆盖 | 数据种类 |
|---|---|---|---|---|
| 新浪行情 | `SinaQuoteSource` (fcli/services/scrapers/sina_quote_source.py) | sina cn_quote_url，逗号拼接批量，text 协议 | CN 股票/指数/场内 ETF/LOF | 实时 |
| 东财行情 | `EastmoneyQuoteSource` (eastmoney_quote_source.py) | push2 quote_api_url，单只+批量 JSON | CN/HK/US 股票/指数/场内基金 | 实时 |
| 基金净值 | `FundNavQuoteSource` (fund_nav_quote_source.py) | fund.eastmoney.com/pingzhongdata JS 文件正则解析 `Data_netWorthTrend` | CN 场外开放式基金（场内不走路由此源兜底） | **日净值（非实时）** |
| 东财建议 | `EastmoneySuggestSource` (eastmoney_suggest_source.py) | suggest 接口 | 股/基/指搜索 | 非行情（搜索宇宙） |
| （内联）Global 批量 | `QuoteService._fetch_global_batch` (quote_service.py L263-316) | 东财 batch_quote_url | GLOBAL 指数（XAU 等） | 实时 |

## 关键事实

1. **fundgz 已死**：`fund_nav_quote_source.py` 文档字符串明确记载 "fundgz 实时估值接口 2026-01 被监管全面下架后，场外开放式基金改用 pingzhongdata 获取每日单位净值(非实时)"。q4 的本地证据 = 2026-01 下架，当前无可用的官方实时估值接口，本项目已迁移。
2. **路由规则在 QuoteService 内**：`code_mapper.is_likely_listed(code)` 判定场内/场外；场内先走股票源，price<=0 或无数据兜底净值源（注释举例 163806 实为场外债基）。
3. **FundNavQuoteSource 有三个额外职责**：fetch_single（日净值 Quote）、fetch_base_nav（ETF 折溢价基准，防当日涨跌重复计算——末条净值日==CN今日时退倒数第二条）、fetch_nav_history（净值历史，ETF 折溢价回填用）。这些被 ETFPremiumService 直接依赖，不是纯 QuoteSourceABC。
4. **Global 批量行情内联在 QuoteService**（东财 batch_quote_url + 字段映射写死在 service），是源逻辑泄漏进编排层的实证。
5. 单只降级顺序 = `config.datasource.quote_priority`（eastmoney→sina），批量降级顺序 = `sources` 构造列表序（sina→eastmoney，container 装配序），**两者不一致**。
