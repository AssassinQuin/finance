"""FCLI 配置（v6：单类平铺，无嵌套配置类）。

配置来源: .env 文件 + 环境变量（FCLI_ 前缀）。
数据源 URL 不进配置——直接写在各源文件内的常量（单用户工具，改源=改代码）。
"""

from __future__ import annotations

from pathlib import Path

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

PACKAGE_ROOT = Path(__file__).resolve().parents[2]
PROJECT_ENV_PATH = str(PACKAGE_ROOT / ".env")


class Settings(BaseSettings):
    """全部配置。默认值即可用；.env / 环境变量按 FCLI_<field> 覆盖。"""

    # ── 日志与路径 ─────────────────────────────────────────────
    log_level: str = Field(default="WARNING")
    data_dir: Path = Field(default=Path.home() / ".fcli")  # watchlist.json / cache.json
    db_path: Path | None = Field(default=None)  # None → data_dir / "fcli.db"

    # ── HTTP ──────────────────────────────────────────────────
    http_timeout: int = Field(default=30)
    http_max_retries: int = Field(default=3)
    http_retry_delay: float = Field(default=0.5)
    http_max_connections: int = Field(default=20)
    http_max_per_host: int = Field(default=10)
    http_max_concurrent: int = Field(default=10)
    http_user_agent: str = Field(default="Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) fcli/6")
    proxy_enabled: bool = Field(default=False)
    proxy_http: str = Field(default="")
    proxy_https: str = Field(default="")
    fred_api_key: str = Field(
        default="",
        validation_alias=AliasChoices("FCLI_FRED_API_KEY", "FRED_API_KEY"),
    )

    # ── 缓存 TTL（秒，按资产类型 × 交易时段）─────────────────────
    stock_trading_ttl: int = Field(default=30)
    stock_non_trading_ttl: int = Field(default=300)
    fund_trading_ttl: int = Field(default=60)
    fund_non_trading_ttl: int = Field(default=300)
    index_trading_ttl: int = Field(default=30)
    index_non_trading_ttl: int = Field(default=300)
    default_ttl: int = Field(default=3600)
    sync_ttl: int = Field(default=43200)  # 低频数据自动同步最小间隔（秒），默认 12h

    # ── 行情源 ────────────────────────────────────────────────
    quote_priority: list[str] = Field(
        default=["eastmoney", "sina", "etf88", "fund_nav"],
        description="行情源优先级（股票源 → 估值源 → 净值源）",
    )
    fallback_enabled: bool = Field(default=True, description="单源失败后是否降级到下一源")

    # ── 交易时段（HH:MM，当地市场时间）───────────────────────────
    cn_morning_start: str = Field(default="09:30")
    cn_morning_end: str = Field(default="11:30")
    cn_afternoon_start: str = Field(default="13:00")
    cn_afternoon_end: str = Field(default="15:00")
    hk_morning_start: str = Field(default="09:30")
    hk_morning_end: str = Field(default="12:00")
    hk_afternoon_start: str = Field(default="13:00")
    hk_afternoon_end: str = Field(default="16:00")
    us_pre_market_start: str = Field(default="21:30")
    us_pre_market_end: str = Field(default="04:00")
    us_regular_start: str = Field(default="21:30")
    us_regular_end: str = Field(default="04:00")

    model_config = SettingsConfigDict(
        env_prefix="FCLI_",
        env_file=PROJECT_ENV_PATH,
        env_file_encoding="utf-8",
        extra="ignore",
    )


config = Settings()

__all__ = ["Settings", "config", "PACKAGE_ROOT", "PROJECT_ENV_PATH"]
