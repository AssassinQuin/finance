from datetime import datetime, time, timezone
from zoneinfo import ZoneInfo

from fcli.config import config
from fcli.models import Market

DATE_FORMAT = "%Y-%m-%d"
MARKET_TIMEZONES: dict[Market, ZoneInfo] = {
    Market.CN: ZoneInfo("Asia/Shanghai"),
    Market.HK: ZoneInfo("Asia/Hong_Kong"),
    Market.US: ZoneInfo("America/New_York"),
    Market.GLOBAL: ZoneInfo("UTC"),
}


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def now_for_market(market: Market) -> datetime:
    tz = MARKET_TIMEZONES.get(market, ZoneInfo("UTC"))
    return datetime.now(tz).replace(tzinfo=None)


def _parse_time(time_str: str) -> time:
    parts = time_str.split(":")
    return time(int(parts[0]), int(parts[1]))


def is_trading_hours(market: Market, check_time: datetime | None = None) -> bool:
    if check_time is None:
        check_time = now_for_market(market)
    current_time = check_time.time()
    weekday = check_time.weekday()
    if weekday >= 5:
        return False
    if market == Market.CN:
        morning_start = _parse_time(config.cn_morning_start)
        morning_end = _parse_time(config.cn_morning_end)
        afternoon_start = _parse_time(config.cn_afternoon_start)
        afternoon_end = _parse_time(config.cn_afternoon_end)
        return morning_start <= current_time <= morning_end or afternoon_start <= current_time <= afternoon_end
    elif market == Market.HK:
        morning_start = _parse_time(config.hk_morning_start)
        morning_end = _parse_time(config.hk_morning_end)
        afternoon_start = _parse_time(config.hk_afternoon_start)
        afternoon_end = _parse_time(config.hk_afternoon_end)
        return morning_start <= current_time <= morning_end or afternoon_start <= current_time <= afternoon_end
    elif market == Market.US:
        start = _parse_time(config.us_pre_market_start)
        end = _parse_time(config.us_pre_market_end)
        if start > end:
            return current_time >= start or current_time <= end
        else:
            return start <= current_time <= end
    elif market == Market.GLOBAL:
        return weekday < 5
    return False
