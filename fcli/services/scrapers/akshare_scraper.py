"""
AkShare asset-master 数据源爬虫（S2）
数据来源: 东方财富 (via AkShare)；gold 段已随 v6 gold 链删除。
"""

import asyncio
from typing import Any

import pandas as pd

from ...core.models import AssetMaster, AssetType, Market
from ...utils.logger import get_logger

logger = get_logger("fcli.scraper.akshare")

SOURCE_AKSHARE_ASSET = "akshare"


class AkShareScraper:
    """AkShare asset-master 爬虫（仅资产主数据；随 search/fund 链 v6 移除）。"""

    # ===== Asset master universe scrapers (S2) =====
    # 每个 method 独立 try/except，失败显性 logger.error + 返回 []（R12 显性化）。
    # 单市场失败不阻塞其他市场（design.md §4.1）。

    def _df_to_assets(
        self,
        df: pd.DataFrame | None,
        asset_type: AssetType,
        market: Market,
        code_col: str = "代码",
        name_col: str = "名称",
        extra_cols: tuple[str, ...] = (),
    ) -> list[AssetMaster]:
        """统一 df → AssetMaster 转换器。

        Args:
            df: akshare 返回的 DataFrame；None 或 empty → 返回 []。
            asset_type: 目标资产类型（STOCK / INDEX）。
            market: 目标市场（CN / HK / US / GLOBAL）。
            code_col: 代码列名（A股/港股/指数默认「代码」，美股是「编码」）。
            name_col: 名称列名。
            extra_cols: 需要带进 extra 字段的附加列名（缺失列忽略）。
        """
        if df is None or df.empty:
            return []

        # 容错：若指定列不存在，降级到第一/第二列
        cols = set(df.columns)
        if code_col not in cols or name_col not in cols:
            logger.warning(
                "_df_to_assets: 缺少列 code_col=%s name_col=%s 实际列=%s",
                code_col,
                name_col,
                list(cols)[:8],
            )
            return []

        results: list[AssetMaster] = []
        for _, row in df.iterrows():
            try:
                code = str(row[code_col]).strip()
                name = str(row[name_col]).strip()
                if not code or code == "nan" or not name or name == "nan":
                    continue
                extra: dict[str, Any] = {}
                for col in extra_cols:
                    if col in cols:
                        val = row.get(col)
                        if val is not None and str(val) != "nan":
                            # numpy 类型 → Python native（防 json.dumps TypeError）
                            if hasattr(val, "item"):
                                try:
                                    val = val.item()
                                except Exception:
                                    val = str(val)
                            extra[col] = val
                results.append(
                    AssetMaster(
                        code=code,
                        name=name,
                        asset_type=asset_type,
                        market=market,
                        source=SOURCE_AKSHARE_ASSET,
                        extra=extra,
                    )
                )
            except Exception as e:
                logger.debug("Skip row during asset parse: %s", e)
                continue
        return results

    async def scrape_cn_stocks(self) -> list[AssetMaster]:
        """A股股票 (~5000) — ak.stock_zh_a_spot_em()

        列名（实测 akshare 源码）：代码 / 名称 / 最新价 / ... / 总市值 / 流通市值
        """
        try:
            import akshare as ak
        except ImportError:
            logger.error("AkShare 未安装，无法刷新 A 股")
            return []

        try:
            df = await asyncio.to_thread(ak.stock_zh_a_spot_em)
            return self._df_to_assets(df, AssetType.STOCK, Market.CN)
        except Exception as e:
            logger.error("scrape_cn_stocks 失败: %s", e)
            return []

    async def scrape_hk_stocks(self) -> list[AssetMaster]:
        """港股股票 (~3000) — ak.stock_hk_spot_em()"""
        try:
            import akshare as ak
        except ImportError:
            logger.error("AkShare 未安装，无法刷新港股")
            return []

        try:
            df = await asyncio.to_thread(ak.stock_hk_spot_em)
            return self._df_to_assets(df, AssetType.STOCK, Market.HK)
        except Exception as e:
            logger.error("scrape_hk_stocks 失败: %s", e)
            return []

    async def scrape_us_stocks(self) -> list[AssetMaster]:
        """美股股票 (~8000) — ak.stock_us_spot_em()

        列名（实测 akshare 源码）：编码（不是「代码」）/ 简称 / 名称 / ...
        """
        try:
            import akshare as ak
        except ImportError:
            logger.error("AkShare 未安装，无法刷新美股")
            return []

        try:
            df = await asyncio.to_thread(ak.stock_us_spot_em)
            # 美股列是「编码」+「名称」（全名），「简称」放 extra
            return self._df_to_assets(
                df,
                AssetType.STOCK,
                Market.US,
                code_col="编码",
                name_col="名称",
                extra_cols=("简称",),
            )
        except Exception as e:
            logger.error("scrape_us_stocks 失败: %s", e)
            return []

    async def scrape_cn_indices(self) -> list[AssetMaster]:
        """A 股市场指数 — ak.stock_zh_index_spot_em(symbol='沪深重要指数')

        覆盖沪深300 / 上证50 / 中证500 等核心指数（~30 条）。
        """
        try:
            import akshare as ak
        except ImportError:
            logger.error("AkShare 未安装，无法刷新 A 股指数")
            return []

        try:
            df = await asyncio.to_thread(ak.stock_zh_index_spot_em, symbol="沪深重要指数")
            return self._df_to_assets(df, AssetType.INDEX, Market.CN)
        except Exception as e:
            logger.error("scrape_cn_indices 失败: %s", e)
            return []

    async def scrape_global_indices(self) -> list[AssetMaster]:
        """全球指数 — ak.index_global_spot_em()

        覆盖 HSI / HSCEI / DJIA (.DJI) / SPX (.INX) / NDX (.IXIC) / N225 / FTSE / DAX 等。
        注意：代码字段是符号形式（HSI / DJIA / SPX），不是纯数字。
        """
        try:
            import akshare as ak
        except ImportError:
            logger.error("AkShare 未安装，无法刷新全球指数")
            return []

        try:
            df = await asyncio.to_thread(ak.index_global_spot_em)
            return self._df_to_assets(df, AssetType.INDEX, Market.GLOBAL)
        except Exception as e:
            logger.error("scrape_global_indices 失败: %s", e)
            return []
