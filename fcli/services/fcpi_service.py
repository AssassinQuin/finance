"""FCPI (金融危机压力指数) 服务模块 —— 核心算分逻辑。

流程：抓自动指标 → 合并 manual 默认 + override → 算推算指标（中美利差）
     → 每指标 compute_score → 维度合成（5 维加权）→ 总分 + 灯 + 脆弱性判断
"""

import json

from ..core.config import Settings
from ..core.config import config as _config
from ..core.models.fcpi import (
    DIMENSION_INDICATORS,
    INDICATOR_SPECS,
    FCPIDimension,
    FCPIHistory,
    compute_score,
    level_from_total,
    status_from_score,
)
from ..core.stores.fcpi import FCPIHistoryStore
from ..utils.logger import get_logger
from ..utils.time_util import utcnow
from .scrapers.fcpi_scraper import FCPIScraper

logger = get_logger("fcli.fcpi")


class FCPIService:
    def __init__(
        self,
        fcpi_history_store: FCPIHistoryStore,
        settings: Settings | None = None,
        fcpi_scraper: FCPIScraper | None = None,
    ):
        self._store = fcpi_history_store
        self._config = settings or _config
        self._scraper = fcpi_scraper or FCPIScraper()

    async def get_fcpi_analysis(self, overrides: dict[str, float] | None = None) -> dict:
        """计算当前 FCPI。返回 analysis dict 给 presenter 渲染。"""
        overrides = overrides or {}

        # ① 抓自动指标（FRED + akshare）
        auto = await self._scraper.fetch_auto_indicators()

        # ② 合并每指标的 value + source_tag（优先级：override > 自动 > 默认）
        values: dict[str, dict] = {}
        for spec in INDICATOR_SPECS:
            key = spec["key"]
            source_type = spec.get("source")

            if key in overrides:
                values[key] = {"value": float(overrides[key]), "source_tag": "[override]", "date": None}
            elif source_type in ("fred", "akshare", "csindex"):
                info = auto.get(key, {})
                # 自动抓失败 → 降级默认（如果有 default），否则 None
                if info.get("value") is None and "default" in spec:
                    values[key] = {"value": spec["default"], "source_tag": "[默认]", "date": None}
                else:
                    values[key] = {
                        "value": info.get("value"),
                        "source_tag": info.get("source_tag", "[live]"),
                        "date": info.get("date"),
                    }
            elif source_type == "manual":
                values[key] = {"value": spec.get("default"), "source_tag": "[默认]", "date": None}
            elif source_type == "calc":
                values[key] = {"value": None, "source_tag": "[推算]", "date": None}

        # ③ 推算指标：中美 10Y 利差（BP）= 中国10Y - 美国10Y（负值=倒挂，越负越危险）
        us_val = values.get("us_10y", {}).get("value")
        cn_val = values.get("cn_10y", {}).get("value")
        if us_val is not None and cn_val is not None:
            spread_bp = round((cn_val - us_val) * 100, 1)
            values["cn_us_spread"] = {"value": spread_bp, "source_tag": "[推算]", "date": None}

        # ④ 每指标算分
        indicators = []
        for spec in INDICATOR_SPECS:
            key = spec["key"]
            info = values.get(key, {})
            value = info.get("value")
            score = compute_score(value, spec)
            indicators.append(
                {
                    "key": key,
                    "name": spec["name"],
                    "dimension": spec["dim"],
                    "value": value,
                    "score": round(score, 3),
                    "status": status_from_score(score).value,
                    "source_tag": info.get("source_tag", "[默认]"),
                    "date": info.get("date"),
                    "note": spec.get("note", ""),
                }
            )

        # ⑤ 维度合成（每维度内指标得分平均，见 DIMENSION_INDICATORS 映射）
        dim_scores: dict[str, float] = {}
        dim_red_counts: dict[str, int] = {}  # 每维度单指标🔴数（用于脆弱性判断 + 展示，防均分稀释漏报）
        for dim_key, indicator_keys in DIMENSION_INDICATORS.items():
            relevant = [ind for ind in indicators if ind["key"] in indicator_keys]
            scores = [ind["score"] for ind in relevant]
            dim_scores[dim_key] = round(sum(scores) / len(scores), 3) if scores else 0.0
            dim_red_counts[dim_key] = sum(1 for ind in relevant if ind["status"] == "red")

        # ⑥ 总分（维度加权）
        total = 0.0
        for dim in FCPIDimension:
            total += dim_scores.get(dim.value, 0.0) * dim.weight
        total_score = round(total * 100, 1)

        # ⑦ 灯
        cfg = self._config.datasource.fcpi
        level, status = level_from_total(total_score, cfg.score_green, cfg.score_yellow)

        # ⑧ 脆弱性 vs 触发判断（BIS 传导链：杠杆红 + 债市红 = 触发）
        # *_red：维度均分≥0.67（整体高潮）或 该维度有任一单指标🔴（单点雷，防被均分稀释漏报）
        leverage_red = dim_scores.get("leverage", 0) >= 0.67 or dim_red_counts.get("leverage", 0) > 0
        bond_red = dim_scores.get("bond", 0) >= 0.67 or dim_red_counts.get("bond", 0) > 0
        shock_red = dim_scores.get("shock", 0) >= 0.67 or dim_red_counts.get("shock", 0) > 0
        if leverage_red and bond_red:
            warning = "🔴 杠杆层+债市层同时转红：危机触发信号（对冲基金去杠杆 + 债市流动性崩塌同步）"
        elif leverage_red and shock_red:
            warning = "⚠️ 杠杆层+震源层红：脆弱性极高，待债市层确认即触发"
        elif leverage_red or shock_red:
            warning = "⚠️ 脆弱性高但债市层未同步：干柴已堆，未点燃"
        else:
            warning = "🟢 脆弱性中等，暂无即时触发信号"

        # 维度详情（含权重 + 灯）
        dimensions = {}
        for dim in FCPIDimension:
            s = dim_scores.get(dim.value, 0.0)
            dimensions[dim.value] = {
                "name": dim.display_name,
                "score": s,
                "weight": dim.weight,
                "status": status_from_score(s).value,
                "red_count": dim_red_counts.get(dim.value, 0),
                "total": len(DIMENSION_INDICATORS.get(dim.value, [])),
            }

        return {
            "total_score": total_score,
            "level": level,
            "status": status.value,
            "snapshot_date": str(utcnow().date()),
            "dimensions": dimensions,
            "indicators": indicators,
            "warning": warning,
            "thresholds": {"green": cfg.score_green, "yellow": cfg.score_yellow},
        }

    async def save_snapshot(self, analysis: dict) -> bool:
        """存当日 FCPI 快照（upsert）"""
        record = FCPIHistory(
            snapshot_date=utcnow().date(),
            total_score=analysis["total_score"],
            level=analysis["level"],
            dimension_scores=json.dumps(analysis["dimensions"], ensure_ascii=False),
            indicators_json=json.dumps(analysis["indicators"], ensure_ascii=False),
        )
        await self._store.ensure_schema()
        return await self._store.save_snapshot(record)

    async def get_fcpi_history(self, limit: int = 30) -> list[dict]:
        """取最近 N 条快照（升序，便于画趋势图）"""
        records = await self._store.get_history(limit=limit)
        return [
            {"date": str(r.snapshot_date), "value": r.total_score, "level": r.level}
            for r in reversed(records)
        ]
