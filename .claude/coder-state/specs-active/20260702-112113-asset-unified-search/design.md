# Design: 资产统一模糊搜索重构

**Spec**: `.claude/coder-state/specs-active/20260702-112113-asset-unified-search/spec.md`
**Date**: 2026-07-02

## 1. 总体架构

```
CLI (watchlist add) ──→ AssetSearchService ──→ AssetMasterStore (DB)
                              │                      ▲
                              │ fallback (DB miss)   │ upsert
                              ▼                      │
                    EastmoneySuggestSource ──────────┘
                              ▲
                              │ full refresh (background)
                              │
                    AkshareAssetScraper ─→ 全量列表 (CN/HK/US stocks + indices)
```

**核心原则**：
- asset_master 是单表搜索宇宙（STOCK/FUND/INDEX 三个 asset_type）
- FUND 数据是 funds 表的镜像（只放 code/name/market，详情仍在 funds）
- 搜索路径：DB ILIKE → eastmoney suggest 兜底 → 回写 DB
- 全量刷新：手动 `fcli data refresh-master`（不自动跑，避免阻塞 CLI）

## 2. 数据模型

### 2.1 新增 model: `AssetMaster`

`fcli/core/models/asset_master.py`:

```python
class AssetType(str, Enum):
    STOCK = "STOCK"
    FUND = "FUND"
    INDEX = "INDEX"  # 市场指数（沪深300/HSI/.DJI）

class AssetMaster(BaseModel):
    code: str                              # 600519 / 000300 / AAPL
    name: str                              # 贵州茅台 / 沪深300 / Apple Inc
    asset_type: AssetType
    market: Market                          # CN / HK / US (复用现有枚举)
    extra: dict = Field(default_factory=dict)  # industry / listing_date / pinyin / cn_spell
    source: str                             # akshare / eastmoney / funds-mirror
    updated_at: datetime                    # utcnow()
```

### 2.2 新增 DB 表

`data/migrations/20260702_01_asset_master.sql`:

```sql
CREATE TABLE IF NOT EXISTS asset_master (
    code        TEXT NOT NULL,
    market      TEXT NOT NULL,
    asset_type  TEXT NOT NULL,
    name        TEXT NOT NULL,
    extra       JSONB DEFAULT '{}'::jsonb,
    source      TEXT,
    updated_at  TIMESTAMPTZ DEFAULT NOW(),
    PRIMARY KEY (code, market, asset_type)
);

CREATE INDEX IF NOT EXISTS idx_asset_master_name_trgm
    ON asset_master USING gin (name gin_trgm_ops);
CREATE INDEX IF NOT EXISTS idx_asset_master_code_trgm
    ON asset_master USING gin (code gin_trgm_ops);
CREATE INDEX IF NOT EXISTS idx_asset_master_name
    ON asset_master (name);

-- 需要 pg_trgm 扩展（funds 表已用，应已安装）
-- ALTER chemistry 不需要；CREATE EXTENSION IF NOT EXISTS pg_trgm 已在 fund store setup 里
```

**为什么三列主键 `(code, market, asset_type)`**：
- 600519 + CN + STOCK = 茅台
- 510300 + CN + FUND = 沪深300ETF
- 000300 + CN + INDEX = 沪深300指数  
- 同 code 不同 type 不冲突
- 同 code 跨市场（00700 HK + 00700 US）不冲突

## 3. Store 层

### 3.1 `AssetMasterStore` (新)

`fcli/core/stores/asset_master.py`:

```python
class AssetMasterStore(BaseStore[AssetMaster]):
    """asset_master 单表 CRUD + 模糊搜索"""

    async def search(
        self,
        query: str,
        asset_types: list[AssetType] | None = None,
        markets: list[Market] | None = None,
        limit: int = 30,
    ) -> list[AssetMaster]:
        """三表 UNION 模糊搜索（asset_master + funds 镜像）

        评分排序：
        1. 精确 code 匹配 > name 前缀 > name 包含
        2. 同分时 STOCK > INDEX > FUND（用户场景：股票优先）
        3. 同类同分时 name 短的优先
        """

    async def get(self, code: str, market: Market, asset_type: AssetType) -> AssetMaster | None: ...

    async def upsert(self, asset: AssetMaster) -> bool: ...
    async def upsert_batch(self, assets: list[AssetMaster]) -> int: ...

    async def mirror_funds(self) -> int:
        """从 funds 表批量同步 FUND 镜像行（idempotent）
        
        INSERT INTO asset_master (code, market, asset_type, name, source, ...)
        SELECT fund_code, market, 'FUND', fund_name, 'funds-mirror', NOW()
        FROM funds
        ON CONFLICT (code, market, asset_type) DO UPDATE SET
            name = EXCLUDED.name,
            updated_at = NOW()
        WHERE asset_master.code IS NULL OR asset_master.name != EXCLUDED.name
        """
```

### 3.2 搜索 SQL（核心）

```sql
-- 复用 funds 表的 pg_trgm 模式
SET LOCAL pg_trgm.similarity_threshold = 0.15;

SELECT code, market, asset_type, name, extra, source, updated_at,
       GREATEST(
           similarity(code, $1),
           similarity(name, $1)
       ) AS score,
       CASE asset_type
           WHEN 'STOCK' THEN 3
           WHEN 'INDEX' THEN 2
           WHEN 'FUND' THEN 1
       END AS type_priority
FROM asset_master
WHERE ($2::text[] IS NULL OR asset_type = ANY($2::text[]))
  AND ($3::text[] IS NULL OR market = ANY($3::text[]))
  AND (
      code % $1
      OR name % $1
      OR code ILIKE $4
      OR name ILIKE $4
  )
ORDER BY
    (code = $1) DESC,           -- 精确 code 优先
    (name ILIKE $5) DESC,        -- name 前缀次之（$5 = query%）
    score DESC,
    type_priority DESC,
    length(name) ASC
LIMIT $6
```

参数：`$1 = query`, `$2 = asset_types`, `$3 = markets`, `$4 = '%query%'`, `$5 = 'query%'`, `$6 = limit`

## 4. Scraper 层

### 4.1 `AkshareAssetScraper` (新，扩展 akshare_scraper.py)

`fcli/services/scrapers/akshare_scraper.py` 加 5 个方法（保持单文件不拆）：

```python
async def scrape_cn_stocks(self) -> list[AssetMaster]:
    """A股全量 (~5000) — ak.stock_zh_a_spot_em()"""
    df = await asyncio.to_thread(ak.stock_zh_a_spot_em)
    # cols: 代码 名称 最新价 ... 涨跌幅
    return [AssetMaster(code=r['代码'], name=r['名称'], asset_type=AssetType.STOCK,
                        market=Market.CN, source='akshare', extra={'industry': r.get('行业')})
            for r in df.to_dict('records')]

async def scrape_hk_stocks(self) -> list[AssetMaster]:
    """港股全量 (~3000) — ak.stock_hk_spot_em()"""
    # cols: 代码 名称 ...

async def scrape_us_stocks(self) -> list[AssetMaster]:
    """美股全量 (~8000) — ak.stock_us_spot_em()"""
    # cols: 序号 代码 名称 ...

async def scrape_cn_indices(self) -> list[AssetMaster]:
    """A股市场指数 (~30) — ak.stock_zh_index_spot_em()"""
    # cols: 代码 名称 ...

async def scrape_global_indices(self) -> list[AssetMaster]:
    """全球指数 — ak.index_stock_info() 或 ak.stock_zh_index_spot_em(symbol='全球指数')
    覆盖 HSI / .DJI / .IXIC / .INX 等"""
```

**单市场失败不阻塞**：每个方法独立 try/except，失败返回 `[]` + logger.error。R12 显性化。

### 4.2 `EastmoneySuggestSource` (新)

`fcli/services/scrapers/eastmoney_suggest_source.py`:

```python
class EastmoneySuggestSource:
    """Eastmoney 搜索框 suggest API — DB 未命中兜底"""

    SUGGEST_URL = "https://searchapi.eastmoney.com/api/suggest/get"

    async def suggest(self, keyword: str, limit: int = 10) -> list[AssetMaster]:
        """调用 eastmoney suggest API
        
        参数: 
            keyword: 用户搜索词
            limit: 最多返回数
        
        返回:
            AssetMaster 列表（market + asset_type 已从 eastmoney type 编码解析）
        
        失败:
            返回 [] + logger.warning（R12：不静默吞错；调用方决定是否报错）
        """
        # params: 
        #   input = keyword
        #   type = '14'  ( suggest type: '14' = 网址&股票&基金&指数混合)
        #   count = limit
        # 响应 QuotationCodeTable:
        #   Code, Name, KindType (0=ETF? 1=股票? 2=指数? 实际编码需测试)
        #   MktNum (1=SH, 0=SZ, 116=HK, 105=纳斯达克, 100=纽交所)
```

**关键**：MktNum → Market + Classify → AssetType 映射（researcher 实测确认）：

| Classify | MktNum | SecurityType | 解析为 |
|---|---|---|---|
| `AStock` | `1` (SH) | `1` (沪A) | STOCK / CN |
| `AStock` | `0` (SZ) | `2` (深A) | STOCK / CN |
| `HK` | `116` | `19` | STOCK / HK |
| `UsStock` | `105` (NASDAQ) | `20` | STOCK / US |
| `UsStock` | `100` (NYSE) | `20` | STOCK / US |
| `Index` | `1`/`0` | `5` | INDEX / CN |
| `Index` | `116` | — | INDEX / HK |
| `Index` | `105`/`100` | — | INDEX / US |
| `Fund` | `0`/`1` | `8` | FUND / CN |

**实测响应**（2026-07-02 抓取）：
- `茅台` → `Code=600519, Name=贵州茅台, Classify=AStock, MktNum=1, QuoteID=1.600519`
- `沪深300` → `Code=000300, Name=沪深300, Classify=Index, MktNum=1, QuoteID=1.000300`
- `AAPL` → `Code=AAPL, Name=苹果, Classify=UsStock, MktNum=105, JYS=NASDAQ, QuoteID=105.AAPL`
- `腾讯` → `Code=00700, Name=腾讯控股, Classify=HK, MktNum=116, QuoteID=116.00700`
- `161725` → `Code=161725, Name=白酒基金LOF, Classify=Fund, MktNum=0, QuoteID=0.161725`

**字段映射**：
- `Code` → `AssetMaster.code`
- `Name` → `AssetMaster.name`
- `Classify` + `MktNum` → `asset_type` + `market`（按上表）
- `PinYin` → `extra['pinyin']`（用于后续拼音搜索 v2）
- `extra['security_type_name']` ← `SecurityTypeName`（沪A/深A/港股/美股/指数/基金）

**akshare 函数名（实测确认）**：
- A股股票：`ak.stock_zh_a_spot_em()` → cols: 代码, 名称, 最新价, 涨跌幅, ...
- 港股股票：`ak.stock_hk_spot_em()`
- 美股股票：`ak.stock_us_spot_em()`
- A股指数：`ak.stock_zh_index_spot_em()` (沪深京)
- 港股指数：`ak.stock_hk_index_spot_em()`
- 全球指数：`ak.index_stock_info()` (HSI / .DJI / .IXIC / .INX)
- 基金名称：`ak.fund_name_em()` (funds 表已用)

## 5. Service 层

### 5.1 `AssetSearchService` (新)

`fcli/services/asset_search_service.py`:

```python
class AssetSearchService:
    def __init__(
        self,
        asset_master_store: AssetMasterStore,
        suggest_source: EastmoneySuggestSource | None = None,
    ):
        self._store = asset_master_store
        self._suggest = suggest_source

    async def search(
        self,
        query: str,
        asset_types: list[AssetType] | None = None,
        markets: list[Market] | None = None,
        limit: int = 30,
    ) -> list[AssetMaster]:
        """统一搜索入口
        
        1. DB 命中 → 直接返回
        2. DB 未命中（或结果 < 3 条）→ 调 suggest
        3. suggest 结果回写 DB（增量）
        4. 合并返回
        """
        results = await self._store.search(query, asset_types, markets, limit)
        if len(results) >= 3 or not self._suggest:
            return results

        # DB 结果不足，触发兜底
        try:
            suggest_results = await self._suggest.suggest(query, limit=limit)
        except Exception as e:
            logger.warning(f"eastmoney suggest failed: {e}", exc_info=True)
            return results  # 不阻塞主流程

        if suggest_results:
            await self._store.upsert_batch(suggest_results)
            # 重新查询 DB（保证 sort 一致）
            results = await self._store.search(query, asset_types, markets, limit)

        return results

    async def refresh_master(self, markets: list[Market] | None = None) -> dict[str, int]:
        """全量刷新（CLI: fcli data refresh-master）
        
        Returns: {market_type: rows_synced} 字典，失败项为 -1
        """
        ...

    async def sync_fund_mirror(self) -> int:
        """从 funds 表同步 FUND 镜像"""
        return await self._store.mirror_funds()
```

### 5.2 WatchlistService 改造

`fcli/services/watchlist_service.py` 加新方法：

```python
async def add_by_search(
    self,
    query: str,
    interactive: bool = True,
) -> list[str]:
    """通过模糊搜索添加资产
    
    1. 调 AssetSearchService.search(query)
    2. 单结果 → 自动添加
    3. 多结果 → interactive 模式由 presenter 让用户选
    4. 0 结果 → 抛 AssetNotFoundError（不静默成功）
    
    返回: 成功添加的 code 列表
    """
```

**现有 `add_assets(codes)` 保留**：精确代码入口未变。但内部实现改为：
- 先查 asset_master → 已知 code 直接 add
- 未在 asset_master → 触发 suggest 单次兜底 → 找到则 add
- 仍未找到 → 显式抛错（修 R12 静默成功问题）

## 6. CLI 命令

### 6.1 watchlist add 改造（保持向后兼容）

`fcli/commands/watchlist.py`:

```python
@app.command()
def add(
    queries: Annotated[list[str], typer.Argument(help="代码或名称 (支持多个)")],
    yes: Annotated[bool, typer.Option("--yes", "-y", help="自动选第一个，不交互")] = False,
):
    """添加自选股（支持模糊搜索）

    示例:
        fcli watchlist add 600519              # 精确代码
        fcli watchlist add 茅台                 # 名称模糊搜索
        fcli watchlist add 沪深300              # 同时返回 510300(ETF) + 000300(指数)
        fcli watchlist add 茅台 -y              # 自动选第一个
    """
```

### 6.2 新增 refresh 命令

`fcli/commands/data.py` 或扩展已有 `commands/data*`：

```python
@app.command("refresh-master")
def refresh_master(
    markets: Annotated[list[str], typer.Option("--market", "-m")] = ["cn", "hk", "us"],
):
    """全量刷新 asset_master（CN/HK/US stocks + indices）
    
    示例:
        fcli data refresh-master
        fcli data refresh-master -m cn
    """
```

## 7. Container 改动

`fcli/core/container.py` 加 3 个 property:

```python
@property
def asset_master_store(self) -> AssetMasterStore:
    if self._asset_master_store is None:
        from ..core.stores.asset_master import AssetMasterStore
        self._asset_master_store = AssetMasterStore()
    return self._asset_master_store

@property
def eastmoney_suggest_source(self) -> EastmoneySuggestSource:
    if self._eastmoney_suggest_source is None:
        from ..services.scrapers.eastmoney_suggest_source import EastmoneySuggestSource
        self._eastmoney_suggest_source = EastmoneySuggestSource(http_client=self.http_client)
    return self._eastmoney_suggest_source

@property
def asset_search_service(self) -> AssetSearchService:
    if self._asset_search_service is None:
        from ..services.asset_search_service import AssetSearchService
        self._asset_search_service = AssetSearchService(
            asset_master_store=self.asset_master_store,
            suggest_source=self.eastmoney_suggest_source,
        )
    return self._asset_search_service
```

## 8. Vertical Slice 拆分（Phase 4 执行）

| Slice | 范围 | 文件 | 依赖 |
|---|---|---|---|
| **S1: 基础层** | model + store + migration | `core/models/asset_master.py`<br>`core/stores/asset_master.py`<br>`data/migrations/20260702_01_asset_master.sql`<br>`core/container.py` (asset_master_store property)<br>`core/models/__init__.py` | 无 |
| **S2: akshare 刷新** | akshare 扩展 + refresh 命令 + sync_fund_mirror | `services/scrapers/akshare_scraper.py` (扩展)<br>`services/asset_search_service.py` (refresh + sync 骨架)<br>`commands/data.py` 或扩展<br>`core/container.py` (asset_search_service property) | S1 |
| **S3: eastmoney suggest** | suggest source | `services/scrapers/eastmoney_suggest_source.py`<br>`core/container.py` (eastmoney_suggest_source property) | S1 |
| **S4: 搜索服务 + watchlist UX** | search 编排 + watchlist 改造 | `services/asset_search_service.py` (search 方法)<br>`services/watchlist_service.py` (add_by_search + add_assets 改造)<br>`commands/watchlist.py` (UI) | S1+S2+S3 |
| **S5: 测试** | unit + integration | `tests/unit/test_asset_master_store.py`<br>`tests/unit/test_asset_search_service.py`<br>`tests/unit/test_watchlist_search.py` | S1-S4 |

**并发依赖**：S1 是基础（其他都依赖）；S2 + S3 互不依赖可并发；S4 依赖 S2+S3；S5 最后。

**Phase 4 spawn 计划**：先 S1（1 个 subagent）→ 再 S2+S3+S4 三路并发（3 个 subagent，符合 §4 #14）→ S5（1 个 subagent）。或简化为 S1 → S2+S3+S4 → S5。

## 9. 风险与边界

### 9.1 R12 修复（顺带）
当前 `WatchlistService.add_assets` 在 probe 失败时静默成功（line 61-65）。本次重构顺带修：抛 `AssetNotFoundError`，CLI 显式报错。

### 9.2 funds 表镜像
- `sync_fund_mirror` 是 idempotent 单 SQL，不动 funds 原表。
- FUND 镜像仅在 asset_master 中作 search 索引；详情仍走 FundService → funds 表。

### 9.3 全量刷新失败处理
- 单市场失败 → 记录 + 继续；返回 `{market: rows_or_minus_1}`，CLI 表格展示。
- 全市场失败 → 抛错（R12）。

### 9.4 pg_trgm 索引性能
- asset_master 预计 ~16k 行（5000 A股 + 3000 港股 + 8000 美股 + ~50 指数）。
- GIN trgm 索引下，ILIKE / similarity 查询 < 50ms。
- 不需要分页（LIMIT 30 已足够）。

### 9.5 eastmoney suggest 编码
- 待 researcher 确认 MktNum/KindType 映射表（暂用 placeholder）。
- 失败回退：返回 [] + logger.warning，不阻塞主搜索。

## 10. 测试策略（待 test-strategist 详化）

- **Unit**: AssetMasterStore.search 排序逻辑、EastmoneySuggestSource MktNum 解析、AssetSearchService 兜底分支
- **Integration**: pg_trgm 真实 DB（用现有 conftest）、watchlist add 端到端
- **Smoke**: `fcli data refresh-master` 实跑（手动）

## 11. 待 researcher 确认项

1. akshare 各 stock_xxx_spot_em 函数的精确列名（代码 vs 序号）
2. akshare 全球指数函数名（候选：`index_stock_info` / `stock_zh_index_spot_em`）
3. eastmoney suggest API URL + 参数 + KindType 编码
4. eastmoney MktNum → Market 映射（1=SH, 0=SZ, 116=HK, 105/100=US 待确认）
