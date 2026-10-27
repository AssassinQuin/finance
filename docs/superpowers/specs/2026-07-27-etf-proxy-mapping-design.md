# 场外基金 ETF 代理盘中估值 — 设计

## 元信息

- 日期: 2026-07-27
- 状态: Draft
- 关联代码: `services/scrapers/fund_nav_quote_source.py`(净值源)、`services/quote_service.py`(行情路由)、`utils/quote_presenter.py`(呈现)

## 1. 背景

场外开放式基金(如 003376 国开债、000218 黄金 ETF 联接)当前只有每日单位净值,无盘中实时行情,且存在两个独立问题:

1. **盘中实时估值已不可得**:`fundgz` 实时估值接口于 2026-01 被监管全面下架(`fund_nav_quote_source.py:3` 注释确认)。实测 `fund.eastmoney.com/pingzhongdata/{code}.js` 不含任何 `gsz`/`fundgz`/估值字段。官方层面场外基金盘中实时估值已不存在。
2. **净值源系统性滞后**:实测 `pingzhongdata` 对所有基金(含 510300 ETF)的 `Data_netWorthTrend` 末条均停在 `2026-07-23`,滞后约 2 个交易日。这是数据源降级,非 fcli 缓存或解析 bug(`fund_nav_quote_source.py:59` 取 `trend[-1]` 逻辑正确,数据源给到哪天就显示哪天)。

场内 ETF 不受影响:由 `QuoteService._fetch_fund_single` 经 `code_mapper.is_likely_listed` 路由到股票行情源(sina/eastmoney),取实时价。

用户诉求:盘中看到场外基金的涨跌。官方实时估值下架后,唯一实用且实时的途径是用**对应的场内 ETF 涨跌**作为该基金当日涨跌的代理。

## 2. 目标

- 对配置了代理 ETF 的场外基金,盘中提供「估算净值」:`基准净值 × (1 + 代理ETF今日涨跌幅)`,复刻当年 `fundgz` 盘中估值的产品体验。
- 估算 Quote 的状态列明确标注「估值」,价格与涨跌自洽,不误导。
- 复用现有股票源(sina/eastmoney)+ 净值源(fund_nav),**零新数据源、零领域模型改动**(`Quote.extra` 字段够用)。
- 未配置映射的场外基金保持现状(走净值源)。

## 3. 非目标(YAGNI)

- 不自动推荐/匹配代理 ETF(易错,由用户手动配置)。
- 不做持仓穿透自估算(季报重仓股×实时股价,数据滞后、误差大)。
- 不改 ETF / 股票 / 指数 / 其他资产的数据路径。
- 不引入新的 `Quote` 字段(只用 `extra`)。

## 4. 数据流

以 `000218`(国泰黄金 ETF 联接 A,代理 ETF = `518800` 黄金 ETF)为例:

```
watchlist 场外基金 000218
 → QuoteService._fetch_fund_single (基金路由)
   → ProxyQuoteResolver.resolve_single(000218)
     → ProxyMapStore.get('000218') → '518800'?
       ├─ 无映射           → 返回 None → QuoteService 走原 fund_nav 净值源(现状不变)
       └─ 有映射 '518800'
           → 基准净值: fund_nav_source.fetch_single(000218) → trend[-1] → nav=3.1908, date=2026-07-23
           → 代理ETF实时: 股票源.fetch_single(Asset(518800)) → change=-0.80%, update_time=2026-07-27 14:30
           → 合成: 估算净值 = 3.1908 × (1 + -0.008) = 3.1653
           → Quote(code=000218, name=基金名, price=3.1653, change_percent=-0.80,
                   update_time=ETF实时时间, type=FUND,
                   extra={data_type:'proxy_nav', proxy_etf:'518800',
                          base_nav:3.1908, base_nav_date:'2026-07-23'})
```

`fetch_all` 批量路径同理:把场外基金按「有映射 / 无映射」分组。有映射的一批,代理 ETF code **去重后**批量取实时(如 003376 与 009656 共享 511210,只取一次),基准净值批量取,逐一合成。

## 5. 组件(新增 / 改动)

| 组件 | 类型 | 路径 | 职责 |
|---|---|---|---|
| `ProxyMapStore` | 新增 | `core/stores/proxy_map.py` | 读写 `~/.fcli/fund_proxy.json`;`get(code)→etf\|None`、`set(code, etf)`、`remove(code)`、`list_all()→dict`;文件缺失/损坏兜底返回空映射 |
| `ProxyQuoteResolver` | 新增 | `services/proxy_resolver.py` | 注入 `proxy_map_store` + `fund_nav_source` + 股票源列表;`resolve_single(asset)→Quote\|None`、`resolve_all(assets)→list[Quote]`;纯合成逻辑,可独立测试 |
| `QuoteService` | 改 | `services/quote_service.py` | 构造函数加 `proxy_resolver: ProxyQuoteResolver \| None = None`;`_fetch_fund_single` 场外分支先 `resolve_single`,None 则兜底 `_fetch_from_fund_nav`;`fetch_all` 场外批量同理(有映射走 resolver,失败/无映射走 fund_nav 批量) |
| `Container` | 改 | `core/container.py` | 装配 `ProxyMapStore` + `ProxyQuoteResolver`,注入 `QuoteService`;向 proxy 命令暴露 store |
| `quote_presenter` | 改 | `utils/quote_presenter.py` | `_get_status_display` 增加 `data_type == 'proxy_nav'` 分支 → `("估值", "yellow")` |
| `proxy` 命令 | 新增 | `commands/proxy.py` | `fcli proxy set <fund_code> <etf_code>` / `list` / `rm <fund_code>`,按现有 typer 命令注册模式 |

### 代理 ETF Asset 构造

`ProxyQuoteResolver` 内部需要一个轻量工厂,把代理 ETF code(场内,如 `518800`)构造成喂给股票源的 `Asset`:`type=AssetType.ETF`,`market`/`api_code` 由 `code_mapper` 推导。

## 6. 映射文件格式

`~/.fcli/fund_proxy.json`:

```json
{
  "mappings": {
    "000218": "518800",
    "003376": "511210",
    "009656": "511210",
    "007605": "512890",
    "012708": "512890"
  }
}
```

简结构 `fund_code → etf_code`。`ProxyMapStore` 负责原子写(`FileStorage._atomic_write` 同款模式)与损坏兜底。

## 7. 合成公式 + 防重复计算

```
base_nav, base_date = 基金"最新但非今日"净值     # 见防重复计算规则
etf_change_pct      = 代理 ETF 今日涨跌幅(股票源,百分比)
est_price           = round(base_nav × (1 + etf_change_pct / 100), 4)
```

**防重复计算(关键)**:`fund_nav_source` 取 `Data_netWorthTrend` 末条作为基准净值。末条 `x` 时间戳按 CN 交易日(北京时区)落点;`today` 比较必须基于 CN 市场日期(复用 `utils/time_util` 的时区工具,**勿用裸 UTC**,否则跨日误判)。若末条净值日 == 今天(净值源盘后已更新当日净值),直接用它会把「今日涨幅」在基准里算一遍、再在 ETF 涨幅里算一遍,造成重复。规则:

- `trend[-1].date == today` → 基准改用 `trend[-2]`(昨日净值)
- 否则 → 用 `trend[-1]`

非交易时段(周末/夜间)代理 ETF 返回最近收盘涨幅,估算净值仍是合理近似。

## 8. CLI 命令

```
fcli proxy set <fund_code> <etf_code>   # 新增/覆盖映射
fcli proxy list                          # 列出全部映射(fund → etf)
fcli proxy rm <fund_code>                # 删除映射
```

按 `commands/` 现有 typer 注册模式接入主 app。`set` 时对 `etf_code` 做基本校验(长度/数字),不联网验证(YAGNI);无效 code 在取数阶段由降级链处理。

## 9. 缓存策略

`QuoteService._save_quote` 现有逻辑(`quote_service.py:120`)对 `data_type == 'daily_nav'` 强制 `ttl = 3600`。新增分支:

- `data_type == 'proxy_nav'` 是盘中实时估算,**强制短 TTL = 60s**(不走 daily_nav 的长缓存,否则盘中不刷新)。
- `Quote.type` 保持 `AssetType.FUND`(语义正确,presenter 仍按「基金」显示类型)。

## 10. 错误处理 / 降级(R12 显性化)

降级链:代理 ETF 取不到实时 / 基准净值取不到 / ETF code 无效 → `ProxyQuoteResolver` 返回 `None` 并 `logger.warning(...)` → `QuoteService` 兜底走原 `_fetch_from_fund_nav` 净值源。若净值源也失败,该基金本次无数据(诚实返回,不造假、不静默吞)。

具体场景:
- 代理 ETF 股票源全部失败或 `price <= 0` → 降级净值源。
- 基准净值 `fund_nav_source` 返回 `None`(代码无效/无 `Data_netWorthTrend`)→ 降级净值源(本就会失败,该基金本次无数据)。
- 批量场景中部分基金解析失败 → 成功的返回估算 Quote,失败的降级净值源,各自独立处理。

## 11. 测试(mock 两源,不触网)

单元测试覆盖(`tests/unit/`):

- **`ProxyMapStore`**:读写增删往返;文件缺失返回空映射;文件损坏(JSON 非法)返回空映射不抛。
- **`ProxyQuoteResolver`**:
  - 有映射 + 两源正常 → 合成公式正确(`est_price = base_nav × (1+change/100)`,`change` 等于 ETF 涨跌)。
  - 代理 ETF 取不到实时 → 返回 `None`。
  - 基准净值取不到 → 返回 `None`。
  - 无映射 → 返回 `None`。
  - `trend[-1].date == today` → 基准改用 `trend[-2]`(防重复计算)。
  - `resolve_all`:代理 ETF 去重(两只基金共享同一 ETF 只取一次)。
- **`QuoteService` 路由**:场外有映射走 resolver;无映射走 fund_nav;resolver 返回 `None` 时兜底 fund_nav;`proxy_nav` 写 60s 缓存。
- **`quote_presenter`**:`data_type == 'proxy_nav'` → 「估值」+ yellow。
- **`proxy` 命令**:`set/list/rm` 读写文件往返;`set` 对 etf_code 基本校验。

## 12. 验收标准(成功标准)

1. 配了映射的场外基金,在交易时段 `python run.py`(watchlist)显示「估算净值 + 代理 ETF 实时涨跌幅 + 状态=估值(yellow)」。
2. 未配映射的场外基金,显示与现状完全一致(净值源 + 状态=净值)。
3. 代理 ETF 或基准净值取数失败时,自动降级显示净值源数据(若可得),不抛异常、不显示伪造数据,warning 入日志。
4. `fcli proxy set 000218 518800` → `fcli proxy list` 能看到 → `fcli proxy rm 000218` 后消失,`~/.fcli/fund_proxy.json` 正确更新。
5. 单元测试全部通过,覆盖合成公式、防重复计算、降级路径三处核心逻辑。
