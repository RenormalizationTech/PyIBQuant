"""Small public entry point; provider imports are lazy."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from threading import Event, RLock, Thread
from time import monotonic
from types import TracebackType
from typing import TYPE_CHECKING

from .bars import BarSeries
from .collection import BarDatasetCollection
from .data.cache import HistoricalCache
from .data.history import HistoryBoundary, normalize_range
from .dataset import BarDataset
from .errors import ConnectionError, DataError, DatasetCollectionError, PyIBQuantError
from .options import OptionChain
from .quote_stream import QuoteStream
from .quotes import Option, Quote
from .requests import BarRequest

if TYPE_CHECKING:
    from .data.providers.ibkr import IBKRProvider


class Market:
    def __init__(self, provider: IBKRProvider) -> None:
        self._provider = provider
        self._operation_lock = RLock()
        self._subscriptions: dict[BarSeries, None] = {}
        self._quote_subscriptions: dict[QuoteStream, None] = {}
        self._stop = Event()
        self._recovery_thread: Thread | None = None

    @classmethod
    def ibkr(
        cls,
        host: str = "127.0.0.1",
        port: int = 7497,
        client_id: int = 71,
        timeout: float = 30,
        *,
        cache_dir: str | Path | None = None,
        cache_max_age: float = 86400,
        refresh_cache: bool = False,
        reconnect: bool = True,
    ) -> Market:
        """Connect to TWS/IB Gateway. This adapter only requests market data."""
        from .data.providers.ibkr import IBKRProvider

        if not 1 <= port <= 65535 or client_id < 0 or timeout <= 0:
            raise ValueError("Use a valid port, nonnegative client_id, and positive timeout")
        cache = HistoricalCache(cache_dir, max_age=cache_max_age) if cache_dir is not None else None
        provider = IBKRProvider(
            host, port, client_id, timeout, cache=cache, refresh_cache=refresh_cache
        )
        provider.open()
        market = cls(provider)
        if reconnect:
            market._recovery_thread = Thread(
                target=market._maintain_connection, daemon=True, name="pyibquant-reconnect"
            )
            market._recovery_thread.start()
        return market

    def option_chain(self, symbol: str, *, primary_exchange: str = "") -> OptionChain:
        """Discover option expiry/strike partitions; select candidates before quoting."""
        with self._operation_lock:
            provider = self._provider
        return provider.option_chain(symbol, primary_exchange=primary_exchange)

    def stream_quote(
        self, symbol: str | Option, *, primary_exchange: str = "",
        market_data_type: str = "live",
        reconnect: bool = False,
    ) -> QuoteStream:
        """Own a continuous Level-one subscription independent of chart selection.

        Opt into reconnect to retain the handle across connection loss, with empty
        fields, new feed confirmation and explicit gap/generation history. Default
        handles end on disconnect. All active streams must request the same mode.
        """
        with self._operation_lock:
            if self._stop.is_set():
                raise ConnectionError('Market is closed')
            if not isinstance(reconnect, bool):
                raise ValueError('reconnect must be a boolean')
            if reconnect and self._recovery_thread is None:
                raise ValueError('Quote reconnect requires Market.ibkr(reconnect=True)')
            provider = self._provider
        stream = provider.stream_quote(symbol, primary_exchange=primary_exchange,
                                       market_data_type=market_data_type, reconnect=reconnect)
        with self._operation_lock:
            if self._stop.is_set() or provider is not self._provider:
                stream.close()
                raise ConnectionError('Market connection changed during quote subscription')
            if reconnect:
                self._quote_subscriptions[stream] = None
        return stream

    def quote(
        self, symbol: str | Option, *, primary_exchange: str = "",
        market_data_type: str = "live",
    ) -> Quote:
        """Return one immutable Level-one snapshot, separate from historical bars.

        Uses standard reqMktData, never a regulatory snapshot. Missing fields stay
        None; actual delayed/frozen feed type and local receipt times are explicit.
        Snapshot completion normally takes about 11 seconds; use a longer timeout.
        A disconnect raises instead of silently reissuing the snapshot request.
        """
        with self._operation_lock:
            provider = self._provider
        return provider.quote(symbol, primary_exchange=primary_exchange,
                              market_data_type=market_data_type)

    def bars(
        self,
        symbol: str | Option,
        *,
        interval: str = "1min",
        duration: str | None = None,
        start: HistoryBoundary | None = None,
        end: HistoryBoundary | None = None,
        live: bool = False,
        regular_hours: bool = True,
        primary_exchange: str = "",
        refresh: bool = False,
        include_sessions: bool = False,
        data_type: str = "TRADES",
    ) -> BarSeries:
        """Request stock bars or bounded intraday history for an explicit Option.

        Use start/end for paged history or duration and an aware end for one
        intraday equity window. Quote bars require bounded intraday history.
        Options require start/end. Only TRADES supplies volume.
        """
        if not isinstance(include_sessions, bool):
            raise ValueError("include_sessions must be a boolean")
        if isinstance(symbol, Option):
            if (start is None or end is None or duration is not None or live
                    or include_sessions or primary_exchange):
                raise ValueError('Option history requires fixed start/end bounds, without '
                                 'duration, live, include_sessions or primary_exchange')
            if interval not in {'30s', '1min', '5min', '15min', '30min', '1h', '2h', '4h'}:
                raise ValueError('Option history supports intraday intervals only')
            if data_type not in {'TRADES', 'MIDPOINT', 'BID', 'ASK'}:
                raise ValueError('Option data_type must be TRADES, MIDPOINT, BID or ASK')
        elif data_type != 'TRADES':
            BarRequest(symbol, data_type, primary_exchange)
            if interval in {'1d', '1w', '1y'} or end is None or live:
                raise ValueError('Equity quote history requires intraday bars and a fixed end')
        if start is None and duration is not None and end is not None:
            if (live or include_sessions or interval in {'1d', '1w', '1y'}
                    or not isinstance(end, datetime) or end.utcoffset() is None
                    or end.microsecond or end > datetime.now(UTC)):
                raise ValueError('Anchored lookback needs a past, aware intraday end '
                                 'without live updates or session enrichment')
            with self._operation_lock:
                provider = self._provider
            series = provider.bars(
                symbol, interval=interval, duration=duration, regular_hours=regular_hours,
                primary_exchange=primary_exchange, data_type=data_type, refresh=refresh,
                _end=end,
            )
            series.requested_end = end
            return series
        bounds = None
        if start is not None or end is not None:
            if start is None or end is None:
                raise ValueError("Provide both start and end for a historical range")
            if duration is not None or live:
                raise ValueError("Historical ranges cannot be combined with duration or live=True")
            bounds = normalize_range(start, end, interval)
        if bounds is not None:
            # Keep a single provider generation for this dataset, but do not hold
            # the connection/control lock through a potentially lengthy download.
            with self._operation_lock:
                provider = self._provider
            if isinstance(symbol, Option):
                series = provider.bars_range(
                    symbol, interval=interval, bounds=bounds, regular_hours=regular_hours,
                    data_type=data_type, refresh=refresh,
                )
            else:
                series = provider.bars_range(
                    symbol, interval=interval, bounds=bounds, regular_hours=regular_hours,
                    primary_exchange=primary_exchange, refresh=refresh, data_type=data_type,
                )
            series.include_sessions = include_sessions
            if include_sessions:
                if isinstance(bounds.end, datetime):
                    provider.load_sessions(series, before=bounds.end)
                else:
                    provider.load_sessions(series)
            return series
        with self._operation_lock:
            series = self._provider.bars(
                symbol,
                interval=interval,
                duration="1 D" if duration is None else duration,
                live=live,
                regular_hours=regular_hours,
                primary_exchange=primary_exchange,
                refresh=refresh,
            )
            series.include_sessions = include_sessions
            if include_sessions:
                self._provider.load_sessions(series)
            if live:
                self._subscriptions[series] = None
            return series

    def datasets(
        self, instruments: Mapping[str, str | Option | BarRequest], *,
        start: HistoryBoundary, end: HistoryBoundary, interval: str = '1d',
        regular_hours: bool = True, refresh: bool = False, include_sessions: bool = False,
    ) -> BarDatasetCollection:
        """Fetch named frozen inputs sequentially with common bounds and sampling.

        Strings and Options use TRADES. Use BarRequest for per-input price
        sources or equity primary exchanges. Existing bars() paging/pacing/cache
        applies. No live subscription, file write, automatic retry or bulk discovery.
        Fail on the first error/empty/incomplete input; DatasetCollectionError names
        it and exposes completed frozen inputs, with the original error as cause.
        Completed windows do not establish complete market-bar coverage or finality.
        """
        if not isinstance(instruments, Mapping) or not instruments:
            raise ValueError('Provide a nonempty mapping of labels to instruments')
        for key in instruments:
            if not isinstance(key, str) or not key.strip() or key == 'timestamp':
                raise ValueError('Dataset labels must be nonempty strings other than timestamp')
        for name, value in (('regular_hours', regular_hours), ('refresh', refresh),
                            ('include_sessions', include_sessions)):
            if not isinstance(value, bool):
                raise ValueError(f'{name} must be a boolean')
        intraday = {'30s', '1min', '5min', '15min', '30min', '1h', '2h', '4h'}
        if not isinstance(interval, str) or interval not in intraday | {'1d', '1w', '1y'}:
            raise ValueError('Provide a supported bar interval')
        bounds = normalize_range(start, end, interval)
        requests = {}
        for key, selector in instruments.items():
            try:
                requests[key] = (selector if isinstance(selector, BarRequest)
                                 else BarRequest(selector))
            except ValueError as exc:
                raise ValueError(f'{key}: {exc}') from exc
        # Validate cross-input mode conflicts before issuing any broker requests.
        for key, request in requests.items():
            if request.data_type != 'TRADES' and interval not in intraday:
                raise ValueError(f'{key}: quote history requires intraday bars')
            if isinstance(request.instrument, Option) and (interval not in intraday
                                                          or include_sessions):
                raise ValueError(f'{key}: option history requires intraday bars without sessions')
        completed: dict[str, BarDataset] = {}
        for key, request in requests.items():
            try:
                with self._operation_lock:
                    if self._stop.is_set():
                        raise ConnectionError('Market is closed')
                series = self.bars(
                    request.instrument, interval=interval, start=bounds.start, end=bounds.end,
                    regular_hours=regular_hours, primary_exchange=request.primary_exchange,
                    refresh=refresh, include_sessions=include_sessions, data_type=request.data_type,
                )
                dataset = BarDataset.from_series(series)
                if not len(dataset):
                    raise DataError('No observed bars returned')
                if dataset.metadata().get('download', {}).get('complete') is not True:
                    raise DataError('Historical download did not complete')
            except Exception as exc:
                raise DatasetCollectionError(key, completed, str(exc)) from exc
            completed[key] = dataset
        return BarDatasetCollection(completed)

    def _recover(self) -> None:
        """Reopen the socket and restore series in place, preserving chart identity."""
        with self._operation_lock:
            quotes = [stream for stream in self._quote_subscriptions if not stream.closed]
            if self._stop.is_set() or not (self._subscriptions or quotes):
                return
            old = self._provider
            for series in self._subscriptions:
                series.connection_state = "reconnecting"
                series.status = "Reconnecting to IBKR; existing bars retained"
            for stream in quotes:
                stream._state.interrupt('Market connection recovery; quote continuity lost')
                old.detach_quote(stream)
            old.close()
            replacement = old.new_connection()
            self._provider = replacement
            try:
                replacement.open()
                if self._stop.is_set():
                    replacement.close()
                    return
                for stream in quotes:
                    replacement.restore_quote(stream)
                for series in self._subscriptions:
                    if self._stop.is_set():
                        replacement.close()
                        return
                    replacement.restore_series(series)
                    if series.include_sessions:
                        replacement.load_sessions(series)
            except (PyIBQuantError, OSError) as exc:
                for stream in quotes:
                    stream._state.interrupt(str(exc))
                    replacement.detach_quote(stream)
                replacement.close()
                for series in self._subscriptions:
                    series.connection_state = "reconnecting"
                    series.status = "IBKR reconnect failed; retrying automatically"
                    series.error = str(exc)
                raise

    def _maintain_connection(self) -> None:
        delay = 1.0
        next_schedule_check = monotonic() + 300
        while not self._stop.wait(delay):
            try:
                with self._operation_lock:
                    active = list(self._subscriptions)
                    self._quote_subscriptions = {
                        stream: None for stream in self._quote_subscriptions if not stream.closed
                    }
                    quotes = list(self._quote_subscriptions)
                    broken = (active or quotes) and (
                        not self._provider.isConnected() or any(
                            s.connection_state in {"disconnected", "reconnecting"} for s in active
                        ) or any(s.latest().status == 'disconnected' for s in quotes)
                    )
                    if broken:
                        self._recover()
                    if monotonic() >= next_schedule_check:
                        for series in active:
                            if series.include_sessions:
                                self._provider.load_sessions(series, recent_only=True)
                        next_schedule_check = monotonic() + 300
                delay = 1.0
            except (PyIBQuantError, OSError):
                delay = min(30.0, delay * 2)

    def cancel(self, series: BarSeries) -> None:
        """Cancel a subscription, including automatic restoration after disconnects."""
        with self._operation_lock:
            self._subscriptions.pop(series, None)
            self._provider.cancel_bars(series)

    def serve(
        self, bars: BarSeries, *, port: int = 0, open_browser: bool = True,
        include_sessions: bool = True,
    ) -> None:
        """Serve a chart until Ctrl+C, enabling session enrichment by default."""
        from .visualization.chart import serve_chart

        if bars.asset_type == 'option':
            # Option history has fixed identity/bounds; stock reload/session controls
            # must not silently replace it with the underlying equity.
            serve_chart(bars, port=port, open_browser=open_browser)
            return
        if not isinstance(include_sessions, bool):
            raise ValueError("include_sessions must be a boolean")
        with self._operation_lock:
            enabled = bars.include_sessions
            bars.include_sessions = include_sessions
            if include_sessions and not enabled:
                if isinstance(bars.requested_end, datetime):
                    self._provider.load_sessions(bars, before=bars.requested_end)
                else:
                    self._provider.load_sessions(bars)

        def load(symbol: str, interval: str, duration: str, regular_hours: bool) -> BarSeries:
            return self.bars(
                symbol,
                interval=interval,
                duration=duration,
                live=bars.live,
                regular_hours=regular_hours,
                primary_exchange=bars.primary_exchange if symbol.upper() == bars.symbol else "",
                include_sessions=include_sessions,
            )

        serve_chart(
            bars,
            port=port,
            open_browser=open_browser,
            loader=load,
            cancel=self.cancel,
            history_loader=self.load_older,
        )

    def load_older(self, bars: BarSeries, *, refresh: bool = False) -> int:
        """Fetch one older page, retaining existing candles and any live subscription."""
        if bars.requested_start is not None or bars.requested_end is not None:
            raise ValueError("Fixed-range datasets cannot load older bars; request a new range")
        with self._operation_lock:
            previous = bars.snapshot()
            added = self._provider.load_older(bars, refresh=refresh)
            before = previous[0].timestamp if previous else None
            if bars.include_sessions and added and isinstance(before, datetime):
                self._provider.load_sessions(bars, before=before)
            return added

    @property
    def cache(self) -> HistoricalCache | None:
        """Configured cache, or None when historical caching is disabled."""
        return self._provider.cache

    def close(self) -> None:
        self._stop.set()
        # Close managed owners even between replacement construction and binding.
        # No control lock is needed to stop/cancel an individual quote stream.
        for stream in list(self._quote_subscriptions):
            stream.close()
        self._provider.close()
        if self._recovery_thread is not None:
            self._recovery_thread.join(timeout=self._provider.timeout + 3)
        with self._operation_lock:
            self._subscriptions.clear()
            self._quote_subscriptions.clear()

    def __enter__(self) -> Market:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()
