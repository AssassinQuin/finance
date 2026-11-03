"""quotes 模块级装配测试（v6：container 已删，验证单例注册表）。"""

from fcli.quotes import quote_service


def test_registry_contains_all_four_sources():
    names = {s.name for s in quote_service._registry._sources}
    assert names == {"eastmoney", "sina", "etf88", "fund_nav"}


def test_priority_follows_config():
    from fcli.config import Settings

    assert quote_service._registry._priority == Settings().quote_priority
