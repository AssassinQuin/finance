"""行情源子包：每源一文件，能力声明式接口统一在本包。"""

from fcli.sources.base import QuoteSourceABC
from fcli.sources.eastmoney import EastmoneyQuoteSource
from fcli.sources.etf88 import Etf88EstimateSource
from fcli.sources.fund_nav import FundNavQuoteSource
from fcli.sources.sina import SinaQuoteSource

__all__ = [
    "QuoteSourceABC",
    "EastmoneyQuoteSource",
    "SinaQuoteSource",
    "Etf88EstimateSource",
    "FundNavQuoteSource",
]
