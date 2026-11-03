from .asset_presenter import AssetPresenter
from .fund_presenter import ForexPresenter, FundPresenter
from .quote_presenter import QuotePresenter


class ConsolePresenter(QuotePresenter, FundPresenter, ForexPresenter, AssetPresenter):
    pass
