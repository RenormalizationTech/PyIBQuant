"""Compare BRK.B with selected financial assets at two historical closes.

Run python examples/BRK_study/fundamental.py offline. All balances are USD millions.
These are retrospective snapshots. Filings became public after each close.
The residual includes operating businesses, equity-method investments, debt,
taxes, insurance liabilities and other items. It is not a fair value estimate.

Sources in date order
Berkshire 10-Q, comparative balance sheets, common stock note and float discussion
https://www.sec.gov/Archives/edgar/data/1067983/000119312525261548/brka-20250930.htm
BRK.B closes
https://www.statmuse.com/money/ask/brk.b-stock-price-dec-2024
https://www.statmuse.com/money/ask?q=brk-b+stock+price+in+september+2025
Rounded 13F manager holdings, for context only
https://the13f.com/filings/0001067983/2024-12-31/
https://the13f.com/filings/0001067983/2025-09-30/
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Snapshot:
    date: str
    close_b: float
    shares_a: int
    shares_b: int
    insurance_other_cash: int
    rail_energy_cash: int
    treasury_bills: int
    bills_payable: int
    fixed_maturities: int
    equities: int
    insurance_float: int
    apple: int
    coca_cola: int

    @property
    def shares_m(self) -> float:
        # Class A has the economic rights of 1,500 Class B shares.
        return (self.shares_b + 1500 * self.shares_a) / 1_000_000

    def per_share(self) -> dict[str, float]:
        shares_m = self.shares_m
        cash = self.insurance_other_cash + self.rail_energy_cash
        bills = self.treasury_bills - self.bills_payable
        assets = cash + bills + self.fixed_maturities + self.equities
        residual = self.close_b - assets / shares_m
        return {
            "BRK.B close": self.close_b,
            "Cash and equivalents": cash / shares_m,
            "T-bills less purchase payable": bills / shares_m,
            "Other fixed maturities": self.fixed_maturities / shares_m,
            "Equity securities": self.equities / shares_m,
            "  Memo: Apple (13F)": self.apple / shares_m,
            "  Memo: Coca-Cola (13F)": self.coca_cola / shares_m,
            "Selected assets": assets / shares_m,
            "Residual": residual,
            "Residual if float offsets assets": residual + self.insurance_float / shares_m,
        }


DEC = Snapshot(
    "2024-12-31", 453.28, 547_562, 1_335_992_139,
    insurance_other_cash=44_333, rail_energy_cash=3_396,
    treasury_bills=286_472, bills_payable=12_769, fixed_maturities=15_364,
    equities=271_588, insurance_float=171_000, apple=75_130, coca_cola=24_900,
)
SEP = Snapshot(
    "2025-09-30", 502.74, 523_424, 1_372_199_139,
    insurance_other_cash=72_156, rail_energy_cash=4_150,
    treasury_bills=305_367, bills_payable=23_241, fixed_maturities=17_943,
    equities=283_241, insurance_float=176_000, apple=60_660, coca_cola=26_530,
)


def main() -> None:
    first, last = DEC.per_share(), SEP.per_share()
    print(f"{'USD per Class B share':34} {DEC.date:>11} {SEP.date:>11} {'Change':>10}")
    for label, start in first.items():
        end = last[label]
        print(f"{label:34} {start:11.2f} {end:11.2f} {end-start:+10.2f}")
    print("\nUSD billions at Class B parity")
    for snapshot, values in ((DEC, first), (SEP, last)):
        scale = snapshot.shares_m / 1000
        print(f"{snapshot.date}   Implied cap {snapshot.close_b * scale:,.2f}   "
              f"Assets {values['Selected assets'] * scale:,.2f}   "
              f"Residual {values['Residual'] * scale:,.2f}")
    print("Memo rows are never added to equities. Float adjustment is a sensitivity only.")


if __name__ == "__main__":
    main()
