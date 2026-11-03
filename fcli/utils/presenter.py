from .asset_presenter import AssetPresenter
from .fund_presenter import FundPresenter
from .quote_presenter import QuotePresenter


class ConsolePresenter(QuotePresenter, FundPresenter, AssetPresenter):
    pass
