"""Compare a saved simulation with one exact paper run, entirely offline."""

import argparse
import json
from pathlib import Path

from pyibquant.comparison import compare_run
from pyibquant.trading.offline import load_account
from pyibquant.trading.performance import write_report
from pyibquant.trading.run_performance import run_reports


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--simulation", required=True, type=Path)
    parser.add_argument("--journal", required=True, type=Path)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--account")
    parser.add_argument("--output", type=Path, default=Path("charts/paper/comparison.html"))
    args = parser.parse_args()
    if args.output.suffix.lower() != ".html" or args.output.resolve() in {
        args.journal.resolve(), args.simulation.resolve(),
    }:
        parser.error("Choose a separate HTML report path")
    events, snapshot = load_account(args.journal, account=args.account)
    runs = run_reports(events, snapshot)
    run = next((r for r in runs if r["run_id"] == args.run_id), None)
    if run is None:
        parser.error("Unknown run ID in selected journal")
    simulation = json.loads(args.simulation.read_text(encoding="utf-8"))
    comparison = compare_run(simulation, run)
    print(json.dumps(comparison, indent=2))
    print(write_report(events, snapshot, args.output, comparison=comparison))


if __name__ == "__main__":
    main()
