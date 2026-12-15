"""Market research without exposing brokerage API objects."""

from .bars import Bar, BarSeries
from .broker import (
    AccountSnapshot,
    AccountValue,
    BrokerError,
    OrderWaitError,
    PaperBroker,
    Reconciliation,
)
from .collection import AlignedData, BarDatasetCollection
from .data.cache import HistoricalCache
from .dataset import BarDataset, CoverageAudit
from .errors import DatasetCollectionError, HistoricalRangeError
from .market import Market
from .options import OptionChain, OptionChainGroup
from .quote_stream import QuoteStream
from .quotes import Option, Quote
from .requests import BarRequest
from .strategy import CompletedBarStrategy, TargetContext, builtin_strategy
from .trading.risk import AccountLimits

__all__ = [
    "AccountSnapshot",
    "AccountLimits",
    "AccountValue",
    "BrokerError",
    "OrderWaitError",
    "PaperBroker",
    "Reconciliation",
    "AlignedData",
    "Bar",
    "BarDataset",
    "BarDatasetCollection",
    "BarSeries",
    "BarRequest",
    "CoverageAudit",
    "CompletedBarStrategy",
    "DatasetCollectionError",
    "HistoricalCache",
    "HistoricalRangeError",
    "Market",
    "Option",
    "OptionChain",
    "OptionChainGroup",
    "Quote",
    "QuoteStream",
    "TargetContext",
    "builtin_strategy",
]
