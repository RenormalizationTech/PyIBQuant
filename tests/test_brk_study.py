"""Exercise the example through Market with an offline provider."""

from datetime import timedelta
from pathlib import Path
from unittest.mock import Mock

import pytest

from pyibquant import Bar, BarSeries, Market


def test_frozen_berkshire_inputs(tmp_path, monkeypatch):
    pytest.importorskip("pandas")
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1] / "examples/BRK_study"))
    import download
    import inputs

    monkeypatch.setattr(inputs, "ROOT", tmp_path)
    symbols = [inputs.TARGET, *inputs.HOLDINGS, "SPY"]

    def history(symbol, *, interval, duration, data_type, _end, **kwargs):
        label = symbol.replace(" ", ".")
        series = BarSeries(symbol, interval)
        series.instrument_id = symbols.index(label) + 1
        series.data_type, series.duration, series.currency = data_type, duration, "USD"
        volume, count = (100, 7) if data_type == "TRADES" else (None, None)
        series.update(Bar(_end - timedelta(minutes=1), 10, 10, 10, 10, volume, count))
        return series

    provider = Mock()
    provider.bars.side_effect = history
    market = Market(provider)
    download.download(market, "1min")
    assert provider.bars.call_count == len(symbols) * 3 * len(inputs.ENDS)
    provider.bars.reset_mock()
    download.download(market, "1min")
    provider.bars.assert_not_called()
    frame = inputs.aligned("1min")
    assert frame["BRK.B:trade_count"].tolist() == [7] * len(inputs.ENDS)
    assert frame["AAPL:volume"].eq(100).all()
    assert frame["BRK.B:BID"].eq(10).all()

    # A valid digest alone cannot detect a file copied to the wrong symbol.
    bid = inputs.source_path("1min", "AAPL", "BID", inputs.ENDS[0])
    other = inputs.source_path("1min", "SPY", "BID", inputs.ENDS[0])
    bid.write_bytes(other.read_bytes())
    with pytest.raises(ValueError, match="Unexpected source"):
        inputs.aligned("1min")
