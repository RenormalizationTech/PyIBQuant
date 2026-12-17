"""Offline checks of the private two-session evidence comparison."""

from datetime import datetime

import pytest
from live_settlement_check import evidence, verify

from pyibquant.trading.funding import NY, SettlementPolicy


def sample(day, **changes):
    released = day >= 28
    fields = dict(
        blocked_reasons=[], usable="50", base_currency="USD", fee_reserve="0",
        pending_buy_estimate="0", SettledCash="50", TotalCashValue="200",
        AvailableFunds="180", BuyingPower="500", cash_ceiling="199" if released else "99",
        settlement_policy=SettlementPolicy().to_dict(), settled_source="SettledCash",
        local_unsettled="0" if released else "100",
        settlement_obligations=[dict(exec_id="private", gross="100", currency="USD",
                                     trade_date="2026-12-24", settlement_date="2026-12-28",
                                     released=released)],
    )
    fields.update(changes)
    return evidence(fields, datetime(2026, 12, day, 10, tzinfo=NY), "same",
                    {"private": {"asset_type": "STK"}})


def test_release_after_holiday_and_weekend_with_lower_broker_cap():
    before = sample(24)
    assert "private" not in str(before)
    verify(before, sample(28))
    with pytest.raises(ValueError, match="actual settlement date"):
        verify(before, sample(29))
    with pytest.raises(ValueError, match="full release"):
        verify(before, sample(27))
    with pytest.raises(ValueError, match="changed"):
        verify(before, dict(sample(28), identity="other"))
    with pytest.raises(ValueError, match="ceiling"):
        verify(before, sample(28, cash_ceiling="299"))


@pytest.mark.parametrize("fields", [
    dict(blocked_reasons=["stale"]), dict(usable="51"), dict(local_unsettled="0"),
    dict(fee_reserve="1"), dict(pending_buy_estimate="1"),
])
def test_reject_invalid_snapshot(fields):
    with pytest.raises(ValueError):
        sample(24, **fields)


def test_capture_isolates_original_journal_and_disables_orders(tmp_path, monkeypatch):
    from contextlib import closing

    from live_settlement_check import PaperBroker, capture

    from pyibquant.trading.journal import Journal
    from pyibquant.trading.profile import PaperProfile

    profile = PaperProfile(journal=tmp_path / "strategy.sqlite3")
    with closing(Journal(profile.journal)) as journal:
        journal.append("one", "DU123", "2026-12-24", "session", {"client_id": 276})
        original = journal.events()

    def inspect(**options):
        assert options["readonly"] and not options["paper_confirmed"]
        assert options["account"] == "DU123" and options["client_id"] == 276
        assert options["journal"] != profile.journal
        with closing(Journal(options["journal"])) as copy:
            assert copy.events() == original
            copy.append("two", "DU123", "2026-12-28", "session", {"client_id": 276})
        raise RuntimeError("simulated disconnect")

    monkeypatch.setattr(PaperBroker, "ibkr", inspect)
    with pytest.raises(RuntimeError, match="simulated disconnect"):
        capture(profile)
    with closing(Journal(profile.journal, readonly=True)) as journal:
        assert journal.events() == original
