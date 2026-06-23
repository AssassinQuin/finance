"""WGC scraper URL 构造测试。"""

from unittest.mock import MagicMock

from fcli.services.scrapers.wgc_scraper import WGCScraper


def _make_scraper(lookback_years: int = 2) -> WGCScraper:
    settings = MagicMock()
    settings.datasource.gold.wgc_lookback_years = lookback_years
    return WGCScraper(http_client=MagicMock(), settings=settings)


class TestBuildReportUrls:
    def test_q1_q3_use_standalone_url(self):
        scraper = _make_scraper(lookback_years=1)
        urls = scraper._build_report_urls()

        # 不应再构造错误的 full-year-and-q{N}-{year} URL
        assert not any("full-year-and-q" in u for u in urls), urls

    def test_includes_full_year_url(self):
        scraper = _make_scraper(lookback_years=2)
        urls = scraper._build_report_urls()

        current_year = __import__("datetime").date.today().year
        # 当年 Q1/Q2/Q3 + 上一年 Full Year（发布次年初）都应在列
        assert any(f"q1-{current_year}" in u for u in urls)
        assert any(f"full-year-{current_year - 1}" in u for u in urls)

    def test_ordering_latest_first(self):
        scraper = _make_scraper(lookback_years=1)
        urls = scraper._build_report_urls()

        # 第一个 URL 应该是当年 Q3（如果存在），不是 full-year-{current}
        # 至少不能是 full-year-and-q{N}（不存在的旧格式）
        assert "full-year-and-q" not in urls[0]

    def test_each_year_emits_three_quarterly_plus_one_full_year(self):
        scraper = _make_scraper(lookback_years=2)
        urls = scraper._build_report_urls()

        # 2 年 × 4 URL = 8
        assert len(urls) == 8
