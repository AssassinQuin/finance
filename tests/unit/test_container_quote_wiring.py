"""container quote_service 装配测试（4 源注册表 + fund_nav 实例共享）。"""

from fcli.core.container import Container


async def test_quote_service_registry_contains_all_four_sources():
    c = Container()
    svc = c.quote_service
    names = {s.name for s in svc._registry._sources}
    assert names == {"eastmoney", "sina", "etf88", "fund_nav"}


async def test_priority_follows_config():
    c = Container()
    svc = c.quote_service
    assert svc._registry._priority == c.config.datasource.quote_priority


async def test_fund_nav_instance_shared_with_etf_premium():
    """fetch_base_nav 依赖保全：注册表与 ETF 折溢价链共享同一实例。"""
    c = Container()
    q = c.quote_service
    ep = c.etf_premium_service
    fund_in_registry = next(s for s in q._registry._sources if s.name == "fund_nav")
    assert fund_in_registry is ep._scraper._fund_nav_source
