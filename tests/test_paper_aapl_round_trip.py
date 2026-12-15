"""Exercise the round-trip CLI with a real local runner and synthetic adapters."""

import importlib.util
import json
import sys
from contextlib import closing, nullcontext
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from test_broker import Adapter, drain
from test_fill_pnl_guard import trading_clock as trading_clock
from test_paper_runner import T, feed

from pyibquant import Bar, PaperBroker
from pyibquant.quotes import QuoteInstrument
from pyibquant.trading.journal import Journal

spec = importlib.util.spec_from_file_location(
    "paper_aapl_round_trip", Path(__file__).parents[1] / "examples/paper_aapl_round_trip.py"
)
example = importlib.util.module_from_spec(spec)
spec.loader.exec_module(example)
ACCOUNT = "DUTEST276"


@pytest.fixture
def files(tmp_path):
    journal = tmp_path / "strategy.sqlite3"
    with closing(Journal(journal)) as source:
        source.append("history", ACCOUNT, T.isoformat(), "session", {"client_id": 276})
        source.append("history", ACCOUNT, T.isoformat(), "runner_start", {"run_id": "previous"})
    profile = tmp_path / "profile.json"
    profile.write_text(json.dumps({"journal": journal.name, "account": ACCOUNT}))
    return journal, profile, tmp_path / "results"


def argv(monkeypatch, files, *args):
    journal, profile, output = files
    monkeypatch.setattr(sys, "argv", [
        "paper_aapl_round_trip", "--profile", str(profile), "--journal", str(journal),
        "--output-dir", str(output), *args,
    ])


@pytest.mark.parametrize("configured, expected", [(10, 10), (50, 25)])
def test_round_trip_uses_stricter_loss_limit(files, configured, expected):
    journal = files[0]
    profile = example.PaperProfile(journal=journal, max_session_loss=configured)
    assert example.checked_profile(profile, journal, ACCOUNT).max_session_loss == expected


def test_preflight_never_connects_or_creates_evidence(files, monkeypatch, capsys):
    argv(monkeypatch, files)
    expected = files[0].read_bytes()
    monkeypatch.setattr(example, "check_profile", Mock(return_value={"local_ready": True}))
    monkeypatch.setattr(PaperBroker, "ibkr", Mock(side_effect=AssertionError("offline")))
    assert example.main() == 0
    assert json.loads(capsys.readouterr().out)["local_ready"]
    assert files[0].read_bytes() == expected
    assert not files[2].exists()
    PaperBroker.ibkr.assert_not_called()


@pytest.mark.parametrize("invalid", [
    ("--account", "DUOTHER"), ("--journal", "missing.sqlite3"),
])
def test_profile_refuses_account_or_journal_mismatch(files, monkeypatch, invalid):
    argv(monkeypatch, files, "--execute", *invalid)
    monkeypatch.setattr(PaperBroker, "ibkr", Mock(side_effect=AssertionError("offline")))
    with pytest.raises(SystemExit) as exc:
        example.main()
    assert exc.value.code == 1
    assert not files[2].exists()
    PaperBroker.ibkr.assert_not_called()


def test_another_existing_journal_is_not_accepted(files, monkeypatch):
    alternate = files[0].with_name("other.sqlite3")
    alternate.write_bytes(files[0].read_bytes())
    argv(monkeypatch, files, "--execute", "--journal", str(alternate))
    monkeypatch.setattr(PaperBroker, "ibkr", Mock(side_effect=AssertionError("offline")))
    with pytest.raises(SystemExit):
        example.main()
    assert not files[2].exists()
    PaperBroker.ibkr.assert_not_called()


def test_execute_respects_the_existing_journal_stop(files, trading_clock, monkeypatch):
    with closing(Journal(files[0])) as source:
        source.append("history", ACCOUNT, T.isoformat(), "account_order_stop",
                      {"reason": "Previously halted"})
    argv(monkeypatch, files, "--execute")
    fake = FakeRoundTrip(files, trading_clock, monkeypatch, "success")
    with pytest.raises(SystemExit):
        example.main()
    fake.adapter.send_order.assert_not_called()
    example.Market.ibkr.assert_not_called()
    assert "Previously halted" in evidence(files)["error"]


class FakeRoundTrip:
    def __init__(self, fixture, clock, monkeypatch, mode):
        self.journal = fixture[0]
        self.clock, self.mode = clock, mode
        self.series = feed()
        self.adapter = Adapter()
        self.adapter.client_id = 276
        self.adapter.allocate_id.side_effect = iter((10, 11))
        self.position = 1 if mode == "not-flat" else 0
        if mode == "short-session":
            self.series.sessions[0]["end"] = (T + timedelta(minutes=10)).timestamp()
        self.elapsed = 0.0
        self.request = 0
        self.orders = {}
        self.wait_timeouts = []
        self.pending_boundary = False

        class RunnerClockMeta(type):
            def __instancecheck__(cls, value):
                return isinstance(value, datetime)

        class RunnerClock(datetime, metaclass=RunnerClockMeta):
            @classmethod
            def now(cls, tz=None):
                return clock.now(tz)

        monkeypatch.setattr(example, "datetime", RunnerClock)
        monkeypatch.setattr("pyibquant.trading.runner.datetime", RunnerClock)
        monkeypatch.setattr("pyibquant.trading.risk.datetime", RunnerClock)
        monkeypatch.setattr(example, "monotonic", lambda: self.elapsed)
        monkeypatch.setattr(example, "sleep", self.tick)
        monkeypatch.setattr(PaperBroker, "ibkr", Mock(side_effect=self.open_broker))
        market = SimpleNamespace(
            bars=Mock(return_value=self.series),
            stream_quote=Mock(return_value=nullcontext(SimpleNamespace(latest=self.quote))),
        )
        monkeypatch.setattr(example.Market, "ibkr", Mock(return_value=nullcontext(market)))
        self.market = market

    def open_broker(self, **options):
        assert options["journal"] == self.journal and options["client_id"] == 276
        assert not options["readonly"] and options["paper_confirmed"]
        assert options["max_quantity"] == 1 and options["max_order_value"] == 500
        self.broker = PaperBroker(self.adapter, self.journal, account=ACCOUNT, readonly=False,
                                  paper_confirmed=True)
        refresh = self.adapter.refresh
        self.adapter.send_order.side_effect = self.send
        self.adapter.cancel_order.side_effect = self.cancel

        def refresh_account(account):
            refresh(account)
            drain(self.broker)
            self.portfolio()
            for order in self.orders.values():
                if order["status"] == "Submitted" and self.mode != "unknown":
                    self.broker._record("order", order)

        self.adapter.refresh = refresh_account
        self.adapter.request_pnl = Mock(side_effect=self.renew)
        self.broker.refresh()
        self.pnl()
        self.broker._record("pnl_validated", {"request_id": 0})
        self.broker.refresh_pnl = Mock(side_effect=lambda **kwargs: self.broker.snapshot())
        wait_order = self.broker.wait_order

        def wait(oid, *, timeout):
            self.wait_timeouts.append(timeout)
            return wait_order(oid, timeout=0)

        self.broker.wait_order = wait
        return self.broker

    def quote(self):
        at = self.clock.current
        status = "failed" if self.mode == "warmup" else "active"
        instrument = QuoteInstrument("AAPL", 100, "equity", "USD", "SMART", "NASDAQ",
                                     "AAPL", "NMS", 1, None, None, None)
        return SimpleNamespace(instrument=instrument, status=status, error=None, crossed=False,
                               market_data_type="live", is_delayed=False, bid=100, ask=100.02,
                               field_received_at=(("bid", at), ("ask", at)))

    def pnl(self):
        self.broker._record("pnl", dict(request_id=self.request, daily="0", unrealized="0",
                                        realized="0"), self.clock.current.isoformat())

    def portfolio(self):
        self.broker._record("portfolio", dict(con_id=100, symbol="AAPL", currency="USD",
                                             quantity=str(self.position), market_price="100"),
                            self.clock.current.isoformat())

    def renew(self, account):
        self.request += 1
        for _ in range(3):
            self.clock.current += timedelta(seconds=1)
            self.pnl()
        return self.request

    def send(self, oid, contract, side, quantity, price, account, ref):
        assert contract.conId == 100 and quantity == 1 and 0 < price <= 500
        self.orders[oid] = dict(client_id=276, order_id=oid, order_ref=ref, account=account,
                                con_id=100, side=side, status="Submitted")
        if self.mode in {"unknown", "cancel-race"}:
            raise OSError("Synthetic send outcome unknown")
        self.broker._record("order", self.orders[oid])

    def cancel(self, oid):
        if self.mode == "cancel-race":
            self.fill(oid)
        else:
            self.orders[oid]["status"] = "Cancelled"
            self.broker._record("order_status", {
                **self.orders[oid], "filled": "0", "remaining": "0",
            })

    def fill(self, oid):
        order = self.orders[oid]
        order["status"] = "Filled"
        self.position += 1 if order["side"] == "BUY" else -1
        exec_id = f"synthetic-{oid}"
        self.broker._record("execution", dict(exec_id=exec_id, client_id=276, order_id=oid,
            con_id=100, currency="USD", quantity="1", cumulative_quantity="1", price="100",
            side=order["side"], broker_time=self.clock.current.isoformat()),
            self.clock.current.isoformat())
        if self.mode != "missing-fee" or oid == 10:
            self.broker._record("fee", dict(exec_id=exec_id, commission=".35", fee_currency="USD"))
        self.portfolio()

    def tick(self, _delay):
        times = [61, 121, 124, 181, 184, 301]
        if self.mode in {"expire", "foreign"}:
            times = [61, 121, 301]
        self.elapsed = next(seconds for seconds in times if seconds > self.elapsed)
        now = T + timedelta(seconds=self.elapsed)
        self.clock.current = now
        self.series.last_live_update = now
        if self.elapsed in {61, 121, 181}:
            opened = now - timedelta(seconds=1)
            self.series.update(Bar(opened, 100, 100, 100, 100, 1))
        if self.elapsed == 121:
            assert self.adapter.send_order.call_count == 1
            self.pending_boundary = True
            if self.mode == "foreign":
                self.broker._record("order", dict(client_id=19, order_id=90, status="Submitted"))
        if self.elapsed == 124:
            self.fill(10)
        if self.elapsed == 184:
            self.fill(11)
        self.pnl()


def evidence(files):
    path, = files[2].glob("*.json")
    assert path.stat().st_mode & 0o777 == 0o600
    assert ACCOUNT not in path.read_text()
    return json.loads(path.read_text())


def test_execute_entry_completes_both_legs_across_boundary(files, trading_clock, monkeypatch):
    with closing(Journal(files[0])) as source:
        source.append("history", ACCOUNT, T.isoformat(), "account_limits", {"max_daily_orders": 2})
    argv(monkeypatch, files, "--execute")
    fake = FakeRoundTrip(files, trading_clock, monkeypatch, "success")
    assert example.main() == 0
    report = evidence(files)
    assert fake.pending_boundary
    assert [o["side"] for o in report["orders"]] == ["BUY", "SELL"]
    assert report["confirmed_orders"] == ["276:10", "276:11"]
    assert [row["order_key"] for row in report["pnl_confirmations"]] == report["confirmed_orders"]
    assert [fill["commission"] for fill in report["executions"]] == [".35", ".35"]
    assert report["commissions_usd"] == "0.70"
    assert report["remaining_aapl_shares"] == "0" and report["reconciliation_clear"]
    assert report["status"] == "passed" and report["run_id"] != "previous"
    fake.adapter.cancel_order.assert_not_called()
    assert fake.adapter.send_order.call_count == 2


@pytest.mark.parametrize("mode, remaining, cancels, sends", [
    ("warmup", "0", 0, 0),
    ("not-flat", "1", 0, 0),
    ("short-session", "0", 0, 0),
    ("expire", "0", 1, 1),
    ("foreign", "unknown", 1, 1),
    ("unknown", "unknown", 0, 1),
    ("cancel-race", "1", 1, 1),
    ("missing-fee", "0", 0, 2),
])
def test_failure_keeps_scoped_evidence_and_only_cancels_observed_orders(
    files, trading_clock, monkeypatch, mode, remaining, cancels, sends,
):
    argv(monkeypatch, files, "--execute")
    fake = FakeRoundTrip(files, trading_clock, monkeypatch, mode)
    with pytest.raises(SystemExit) as exc:
        example.main()
    assert exc.value.code == 1
    report = evidence(files)
    assert report["status"] == "failed"
    assert report["remaining_aapl_shares"] == remaining
    assert fake.adapter.send_order.call_count == sends
    assert fake.adapter.cancel_order.call_count == cancels
    if cancels:
        fake.adapter.cancel_order.assert_called_once_with(10)
    if mode == "expire":
        assert fake.pending_boundary
        assert fake.wait_timeouts == [example.CANCEL_GRACE]


def test_evidence_read_failure_does_not_skip_shutdown(files, trading_clock, monkeypatch):
    argv(monkeypatch, files, "--execute")
    fake = FakeRoundTrip(files, trading_clock, monkeypatch, "expire")
    original = example.RoundTripRunner.evidence

    def broken(runner):
        if fake.orders:
            raise OSError("Synthetic evidence read failure")
        return original(runner)

    monkeypatch.setattr(example.RoundTripRunner, "evidence", broken)
    with pytest.raises(SystemExit):
        example.main()
    report = evidence(files)
    assert report["remaining_aapl_shares"] == "0" and report["reconciliation_clear"]
    assert any("evidence read failure" in issue for issue in report["cleanup_issues"])
    fake.adapter.send_order.assert_called_once()
    fake.adapter.cancel_order.assert_called_once_with(10)
