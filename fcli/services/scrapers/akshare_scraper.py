"""
AkShare 数据源爬虫 - 中国黄金储备历史数据 + 全量资产搜索宇宙
数据来源: 中国人民银行 / 国家外汇管理局 / 东方财富 (via AkShare)
"""

import asyncio
import re
from typing import Any

import pandas as pd

from ...core.models import AssetMaster, AssetType, GoldReserve, Market
from ...core.models.base import COUNTRY_CN_CODE, COUNTRY_CN_NAME, SOURCE_PBOC
from ...utils.logger import get_logger
from .base import BaseScraper

logger = get_logger("fcli.scraper.akshare")

SOURCE_AKSHARE_ASSET = "akshare"


class AkShareScraper(BaseScraper):
    """
    AkShare 数据源爬虫

    使用 macro_china_foreign_exchange_gold() 获取中国官方黄金储备数据（万盎司）
    数据来源: 中国人民银行 / 国家外汇管理局
    """

    def __init__(self):
        super().__init__()
        self._source_name = SOURCE_PBOC

    @property
    def source_name(self) -> str:
        return self._source_name

    async def fetch(self) -> Any:
        """
        从 AkShare 获取中国黄金储备历史数据

        Returns:
            dict: {"type": "akshare", "data": [...]}
        """
        try:
            import akshare as ak
        except ImportError:
            logger.error("AkShare 未安装，请运行: pip install akshare")
            return None

        try:
            logger.info("Fetching China gold reserves from AkShare (PBOC)...")

            df = await asyncio.to_thread(ak.macro_china_foreign_exchange_gold)

            if df is None or df.empty:
                logger.warning("AkShare returned empty data")
                return None

            all_data = []
            for _, row in df.iterrows():
                try:
                    date_str = str(row.iloc[0]).strip()
                    gold_wan_oz = row.iloc[1]

                    if gold_wan_oz is None:
                        continue
                    gold_val = float(gold_wan_oz)
                    if gold_val <= 0:
                        continue

                    parsed_date = self._parse_date(date_str)
                    if not parsed_date:
                        continue

                    from ...core.config import config

                    amount_tonnes = gold_val * config.gold.wan_oz_to_tonne
                    all_data.append(
                        {
                            "country_code": COUNTRY_CN_CODE,
                            "country_name": COUNTRY_CN_NAME,
                            "amount": round(amount_tonnes, 2),
                            "date": parsed_date,
                        }
                    )
                except Exception as e:
                    logger.debug("Failed to parse row: %s", e)
                    continue

            if not all_data:
                logger.warning("No valid data parsed from AkShare")
                return None

            all_data.sort(key=lambda x: x["date"], reverse=True)

            logger.info("AkShare fetched %d records for China gold reserves", len(all_data))

            return {
                "type": "akshare",
                "data": all_data,
            }

        except Exception as e:
            logger.error("AkShare fetch failed: %s", e)
            return None

    def _parse_date(self, date_str: str) -> str | None:
        """
        解析日期字符串

        支持格式:
        - "2026.2" or "2026.02" -> "2026-02"
        - "2024年1月份" -> "2024-01"
        - "2024-01" -> "2024-01"
        - "202401" -> "2024-01"
        """
        if not date_str:
            return None

        date_str = str(date_str).strip()

        if "年" in date_str and "月" in date_str:
            match = re.search(r"(\d{4})年(\d{1,2})月", date_str)
            if match:
                year = match.group(1)
                month = match.group(2).zfill(2)
                return f"{year}-{month}"

        if "." in date_str and "年" not in date_str:
            match = re.match(r"(\d{4})\.(\d{1,2})", date_str)
            if match:
                year = match.group(1)
                month = match.group(2).zfill(2)
                return f"{year}-{month}"

        if len(date_str) == 7 and "-" in date_str:
            return date_str

        if len(date_str) == 6 and date_str.isdigit():
            return f"{date_str[:4]}-{date_str[4:6]}"

        return None

    def parse(self, raw_data: Any) -> list[GoldReserve]:
        if not raw_data or raw_data.get("type") != "akshare":
            return []

        reserves = []

        for item in raw_data.get("data", []):
            try:
                reserves.append(
                    GoldReserve.from_monthly(
                        date_str=item["date"],
                        tonnes=float(item["amount"]),
                        country_code=item["country_code"],
                        country_name=item["country_name"],
                        source=SOURCE_PBOC,
                    )
                )
            except Exception as e:
                logger.warning("Failed to parse AkShare item: %s", e)
                continue

        return reserves

    async def get_china_latest(self) -> GoldReserve | None:
        raw = await self.fetch()
        if not raw or not raw.get("data"):
            return None

        latest = raw["data"][0]
        return GoldReserve.from_monthly(
            date_str=latest["date"],
            tonnes=float(latest["amount"]),
            country_code=COUNTRY_CN_CODE,
            country_name=COUNTRY_CN_NAME,
            source=SOURCE_PBOC,
        )

    async def get_china_history(self) -> list[GoldReserve]:
        """Fetch China gold reserve history from PBOC via AkShare.

        Returns:
            List of GoldReserve objects sorted by date ascending.
        """
        raw = await self.fetch()
        reserves = self.parse(raw)
        reserves.sort(key=lambda r: r.report_date)
        return reserves

    # ===== Asset master universe scrapers (S2) =====
    # 每个 method 独立 try/except，失败显式 logger.error + 返回 []（R12 显性化）。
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
