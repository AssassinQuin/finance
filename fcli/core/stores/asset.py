"""Assets store —— 资产主数据表（assets）的 CRUD + 模糊搜索。

V5 起吸收原 funds 表与 asset_master 表（消灭镜像）：
- 基金细分（INDEX/ETF/FUND 场内外）放 extra.fund_type
- 5 层 ORDER BY 评分排序（精确 code > 名称前缀 > similarity > 类型优先级 > 名称长度）
"""

import json
from datetime import datetime

from ..database import Database
from ..models import AssetMaster
from ..models.base import AssetType, Market
from .base import BaseStore

# ---------------------------------------------------------------------------
# SQL 常量
# ---------------------------------------------------------------------------

_SELECT_SQL = """
    SELECT code, market, asset_type, name, extra, source, updated_at
    FROM assets
"""

_UPSERT_SQL = """
    INSERT INTO assets (code, market, asset_type, name, extra, source, updated_at)
    VALUES ($1, $2, $3, $4, $5, $6, $7)
    ON CONFLICT (code, market, asset_type) DO UPDATE SET
        name       = EXCLUDED.name,
        extra      = EXCLUDED.extra,
        source     = EXCLUDED.source,
        updated_at = EXCLUDED.updated_at
"""

# 搜索 SQL（评分排序）
# $1 = query                (用户输入)
# $2 = asset_types::text[]  (NULL 表示不过滤)
# $3 = markets::text[]      (NULL 表示不过滤)
# $4 = '%query%'            (ILIKE 包含)
# $5 = 'query%'             (ILIKE 前缀)
# $6 = limit
_SEARCH_SQL = """
    SELECT code, market, asset_type, name, extra, source, updated_at,
           GREATEST(
               similarity(code, $1),
               similarity(name, $1)
           ) AS score,
           CASE asset_type
               WHEN 'STOCK' THEN 3
               WHEN 'INDEX' THEN 2
               WHEN 'FUND'  THEN 1
               ELSE 0
           END AS type_priority
    FROM assets
    WHERE ($2::text[] IS NULL OR asset_type = ANY($2::text[]))
      AND ($3::text[] IS NULL OR market = ANY($3::text[]))
      AND (
          code % $1
          OR name % $1
          OR code ILIKE $4
          OR name ILIKE $4
      )
    ORDER BY
        (code = $1) DESC,
        (name ILIKE $5) DESC,
        score DESC,
        type_priority DESC,
        length(name) ASC
    LIMIT $6
"""

# 基金月度更新的时间基准：只看 fund-update 抓取写入的行，
# 避免 eastmoney suggest 回写普通 FUND 行推迟月度刷新判断。
_LAST_FUND_UPDATE_SQL = """
    SELECT MAX(updated_at) AS last_update
    FROM assets
    WHERE asset_type = 'FUND' AND source = 'fund-update'
"""


class AssetsStore(BaseStore[AssetMaster]):
    """assets 单表 CRUD + 模糊搜索 + 基金读取。"""

    def _row_to_model(self, row) -> AssetMaster:
        """asyncpg Record → AssetMaster 模型。"""
        d = dict(row)

        extra_raw = d.get("extra")
        if isinstance(extra_raw, str):
            extra = json.loads(extra_raw) if extra_raw else {}
        else:
            extra = extra_raw or {}

        updated_at = d.get("updated_at")
        if isinstance(updated_at, str):
            updated_at = datetime.fromisoformat(updated_at)

        return AssetMaster(
            code=d["code"],
            name=d["name"],
            asset_type=AssetType(d["asset_type"]),
            market=Market(d["market"]),
            extra=extra,
            source=d.get("source") or "",
            updated_at=updated_at or datetime.utcnow(),
        )

    # -----------------------------------------------------------------
    # 搜索（核心）
    # -----------------------------------------------------------------

    async def search(
        self,
        query: str,
        asset_types: list[AssetType] | None = None,
        markets: list[Market] | None = None,
        limit: int = 30,
    ) -> list[AssetMaster]:
        """模糊搜索资产宇宙（pg_trgm + ILIKE 联合 + 5 层排序）。

        排序键：
            1. code 精确匹配排首位
            2. name 前缀次之
            3. similarity 分值（pg_trgm）
            4. asset_type 优先级（STOCK > INDEX > FUND）
            5. name 长度（短者靠前）
        """
        if not Database.is_enabled():
            self._logger.warning("DB not enabled, search returning []")
            return []

        if not query or not query.strip():
            return []

        query = query.strip()
        # limit clamp（S-002）：防巨量结果集 DoS
        try:
            limit = max(1, min(int(limit), 100))
        except (TypeError, ValueError):
            limit = 30
        types_param: list[str] | None = [t.value for t in asset_types] if asset_types else None
        markets_param: list[str] | None = [m.value for m in markets] if markets else None
        # S-001：转义 ILIKE 通配符 % 和 _，避免用户输入 _ 匹配任意单字符
        escaped = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        ilike_contains = f"%{escaped}%"
        ilike_prefix = f"{escaped}%"

        # F-004：set_limit 是 per-connection 状态，必须和 fetch 用同一连接
        pool = Database.get_pool()
        if pool is None:
            self._logger.warning("DB pool unavailable, search returning []")
            return []
        try:
            async with pool.acquire() as conn:
                try:
                    await conn.execute("SELECT set_limit(0.15)")
                except Exception as e:
                    self._logger.warning(f"Failed to set pg_trgm limit: {e}")

                rows = await conn.fetch(
                    _SEARCH_SQL,
                    query,
                    types_param,
                    markets_param,
                    ilike_contains,
                    ilike_prefix,
                    limit,
                )
                return [self._row_to_model(row) for row in rows]
        except Exception as e:
            self._logger.error(f"Failed to search assets (query={query!r}): {e}")
            return []

    # -----------------------------------------------------------------
    # 单条查询
    # -----------------------------------------------------------------

    async def get(
        self,
        code: str,
        market: Market,
        asset_type: AssetType,
    ) -> AssetMaster | None:
        """按三元组主键精确查询，DB 不可用或未命中返回 None。"""
        return await self._fetch_one(
            f"{_SELECT_SQL} WHERE code = $1 AND market = $2 AND asset_type = $3",
            code,
            market.value,
            asset_type.value,
        )

    async def get_fund(self, code: str) -> AssetMaster | None:
        """按基金代码查 CN FUND 行（原 FundStore.get_by_code 的替代）。"""
        return await self.get(code, Market.CN, AssetType.FUND)

    async def get_last_fund_update_time(self) -> datetime | None:
        """基金月度更新的基准时间（只统计 fund-update 来源的 FUND 行）。"""
        row = await self._fetch_raw_one(_LAST_FUND_UPDATE_SQL)
        return row["last_update"] if row else None

    # -----------------------------------------------------------------
    # 写入
    # -----------------------------------------------------------------

    async def upsert(self, asset: AssetMaster) -> bool:
        """单条 upsert（按三元组主键冲突时更新）。"""
        return await self._safe_execute(
            _UPSERT_SQL,
            asset.code,
            asset.market.value,
            asset.asset_type.value,
            asset.name,
            json.dumps(asset.extra or {}, ensure_ascii=False),
            asset.source,
            asset.updated_at,
            error_msg=f"Failed to upsert asset ({asset.code}, {asset.market.value}, {asset.asset_type.value})",
        )

    async def upsert_batch(self, assets: list[AssetMaster]) -> int:
        """批量 upsert；返回成功处理的行数（DB 不可用或异常返回 0）。"""
        if not assets:
            return 0
        args_list = [
            (
                a.code,
                a.market.value,
                a.asset_type.value,
                a.name,
                json.dumps(a.extra or {}, ensure_ascii=False),
                a.source,
                a.updated_at,
            )
            for a in assets
        ]
        return await self._safe_execute_many(
            _UPSERT_SQL,
            args_list,
            error_msg=f"Failed to upsert_batch ({len(assets)} assets)",
        )
