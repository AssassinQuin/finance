# 行情源注册表架构设计（Quote Source Registry）

- 日期：2026-10-30
- 状态：已获用户批准的设计，待生成实施计划
- 依据：`reports/research/fund-realtime-sources/report.md`（2026-10-30 深度调研）+ `parts/q1-local-audit.md`（现状审计）

## 1. 背景与动机

### 现状问题（q1 本地审计确认）

1. `FundNavQuoteSource` 以特殊参数 `fund_source` 注入 `QuoteService`，场内/场外路由（`code_mapper.is_likely_listed` + `price<=0` 兜底）硬编码在 service 的 3 个专用方法里
2. `QuoteService._fetch_global_batch` 把东财 GLOBAL 批量行情的 HTTP 细节（URL/字段映射）内联在编排层，源逻辑泄漏
3. 单只行情按 `config.datasource.quote_priority`（eastmoney→sina）降级，批量按 `sources` 构造序（sina→eastmoney）降级，两套顺序不一致
4. `Quote.extra["data_type"]` 弱标签区分日净值，估值/净值/实时价没有正式的数据种类概念

### 调研结论（设计的证据基础）

- fundgz 实时估值接口已死（一手探测 200+软404 + 4 独立源交叉）；其死法证明**探活必须验内容 schema 而非 HTTP 状态码**
- 单源依赖之死同时打断 4+ 下游开源项目——FCLI 的 FundNavQuoteSource 是同款单源结构
- 易天富（etf88.com）实测存活：免登录分钟级估算估值 + 偏离度/可信度元数据（`/fundcode/getfundguzhi`）
- 估值（estimate）与净值（nav）是不同数据种类，需要溯源元数据

## 2. 目标与非目标

**目标**

1. 新增一个行情源 = 1 个类 + 注册 1 行 + 配置序插 1 个名字；使用端（命令层/watchlist）零感知
2. 消灭 fund_source 特殊参数、Global batch 泄漏、两套降级序
3. 内容 schema 验证内建（200+软404 / price=0 类失效自动落链）
4. 接入易天富估算估值源：场外基金从「日净值」升级为「盘中估算 + 日净值兜底」

**非目标**

- 不做后台探活定时器/健康检查面板（CLI 工具，YAGNI）
- 不动 ForexSourceABC（汇率走 FileCache，无 DB/源注册诉求）
- 不动 EastmoneySuggestSource（搜索宇宙，非行情）
- 不改 ETFPremiumService 对 `fetch_base_nav`/`fetch_nav_history` 的直接依赖

## 3. 架构

### 3.1 数据种类 `DataKind`

```python
# fcli/core/models/base.py（与 AssetType/Market 同层）
class DataKind(str, Enum):
    REALTIME = "realtime"    # 场内实时行情
    ESTIMATE = "estimate"    # 盘中估算估值（带溯源元数据）
    DAILY_NAV = "daily_nav"  # 日净值（非实时）
```

`Quote` 新增字段 `data_kind: DataKind = DataKind.REALTIME`；`FundNavQuoteSource.DATA_TYPE` 与 `extra["data_type"]` 读取处保持向后兼容（读 data_kind 优先）。

### 3.2 接口层 `QuoteSourceABC` 扩展

```python
# fcli/core/interfaces/source.py
class QuoteSourceABC(DataSourceABC):
    data_kinds: ClassVar[set[DataKind]] = {DataKind.REALTIME}

    async def supports(self, asset: Asset) -> bool:
        """默认按 asset_type/market 判定，子类可覆写。"""
        # 各源覆写为自身规则（见 3.3）

    def validate(self, quote: Quote) -> bool:
        """内容 schema 验证：price>0 且必填字段完整。子类可加强。"""
```

各源 supports 规则：

| 源 | supports(asset) | data_kinds |
|---|---|---|
| EastmoneyQuoteSource | 非 FUND → True；FUND → `is_likely_listed(code)`（场内） | {REALTIME} |
| SinaQuoteSource | 同上（CN 市场限定，现有行为） | {REALTIME} |
| Etf88EstimateSource（新） | FUND → True | {ESTIMATE} |
| FundNavQuoteSource | FUND → True | {DAILY_NAV} |

`validate` 默认拒绝 `price<=0`——现「eastmoney 对场外基金返回 0 → 兜底净值源」的 163806 特例分支转化为通用落链规则，service 中删除该特判。

### 3.3 注册表 `SourceRegistry`

```python
# fcli/services/quote_registry.py（或 core/，实施时按依赖方向定）
class SourceRegistry:
    def __init__(self, sources: list[QuoteSourceABC], priority: list[str]): ...
    async def candidates(self, asset: Asset) -> list[QuoteSourceABC]:
        """按 priority 顺序过滤 supports，返回该资产的候选源链。"""
```

配置：`quote_priority`（现有键扩展）= `["eastmoney", "sina", "etf88", "fund_nav"]`。

候选链示例（自动得出，无硬编码路由）：

| 资产 | 候选链 |
|---|---|
| 股票/指数（CN/HK/US） | eastmoney → sina |
| GLOBAL 指数 | eastmoney（batch 接口在其 fetch_all 内部） |
| 场内 ETF/LOF | eastmoney → sina → etf88 → fund_nav |
| 场外基金 | etf88 → fund_nav |

### 3.4 `QuoteService` 瘦身为纯编排器

统一单只与批量路径：`缓存查询 → registry.candidates → 逐源 fetch → validate 通过即采用 → 按 data_kind 写缓存 → 失败留痕`。

删除：`fund_source` 构造参数、`_fetch_fund_single`、`_fetch_from_fund_nav`、`_fetch_fund_from_source`、`_fetch_global_batch`（代码迁入 EastmoneyQuoteSource，含 GLOBAL secid 组装与字段映射）、`_fetch_from_priority_sources` 与 `_fetch_from_sources` 的双路径。

TTL：`data_kind=ESTIMATE` 用盘中交易时段 TTL（同 REALTIME）；`DAILY_NAV` 保留现有「最低 3600s」规则。

### 3.5 新源 `Etf88EstimateSource`

- 端点：`GET https://www.etf88.com/fundcode/getfundguzhi`（调研一手验证免登录、分钟级；**实施首步需侦察完整响应结构**——调研只确认了字段存在性：gz_update_time/gzmodel/gzzf_model/using_alt_estimate/gzreport_date/report_age_days/gzrisk_level/gzrisk_reasons/偏离度）
- 产出：`Quote(price=估算净值, change_percent=估算涨幅, data_kind=ESTIMATE, extra={deviation, confidence, model, report_age_days})`
- 展示：watchlist 表格对 ESTIMATE 行标注「估」（presenter 按 data_kind 渲染，估算值不冒充净值）
- 死亡预案内建：接口变更 → validate 拒绝 → 自动落 fund_nav

### 3.6 装配（container）

`quote_service` property：构造 4 源 + `SourceRegistry(priority=config.datasource.quote_priority)`，注入 `QuoteService(registry=..., cache=..., ...)`。`fund_nav` 实例同时传给 `etf_premium_service`（现状保留，共享同一对象）。

## 4. 错误处理

- 单源网络失败：`logger.warning`（含源名/资产码/异常摘要），继续下一源——现有 fallback_enabled 语义保留
- 单源 schema 失败（validate 拒绝或响应形状不符）：warning + 落下一源；**同源连续 schema 失败 ≥3 次 → error 级告警**（上游改版信号，fundgz 式无声死亡的观测钩子）
- 全链失败：返回 None / 空列表（现有行为），批量聚合时 warning 汇总
- 严格落实 R12：任何被跳过的源/资产在日志中可见

## 5. 测试策略

1. `SourceRegistry.candidates` 排序：股票 / GLOBAL / 场内 FUND / 场外 FUND 四类资产的链断言（mock supports）
2. `validate`：price=0 拒绝（163806 回归用例）、必填字段缺失拒绝
3. `Etf88EstimateSource` 解析：fixture 假响应 → Quote 字段/data_kind/extra 元数据断言
4. `QuoteService` 编排：候选链逐源落链（第一源失败→第二源成功）、缓存命中不触源、DAILY_NAV TTL 下限
5. 现有 `test_quote_service.py` 迁移：mock 源列表 → mock registry；命令层/watchlist 测试零改动（验证使用端无感知）

## 6. 兼容与迁移

- 命令层、watchlist_service、ETFPremiumService：零改动
- `Quote.extra["data_type"]` 的历史缓存条目：读取时兼容映射到 data_kind
- 现有 `test_fund_nav_quote_source.py` 保留（该源本身逻辑不变，仅新增 supports/validate）

## 7. 风险与对策

| 风险 | 对策 |
|---|---|
| 易天富接口结构未知细节/限频 | 实施首步侦察真实响应；schema 验证 + 落链兜底；失败留痕观察 |
| 易天富长期稳定性（非官方，单站点） | data_kind=ESTIMATE 元数据标注 + fund_nav 兜底链；调研已确认其为低-中置信长期依赖 |
| 批量路径重构引入行为回归 | 现有 229 测试全绿为基线 + 新增回归用例（163806） |
| GLOBAL 批量迁移 | 东财源内单测覆盖 secid 组装与字段映射 |
