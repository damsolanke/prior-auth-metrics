"""Compute the report from CSV files.

    python -m metrics --requests data/generated/pa_requests_2025.csv \\
        --items data/items_requiring_pa.csv --year 2025 --out-dir data/generated
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timezone

from .compute import (
    DEFAULT_TIMEZONE,
    AppealDenominator,
    Cohort,
    ExtensionDenominator,
    MetricOptions,
    OutcomeBasis,
    compute_metrics,
)
from .loader import CsvValidationError, read_items, read_requests
from .model import PlanInfo
from .report import build_document, write_outputs


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m metrics", description=__doc__.splitlines()[0])
    parser.add_argument("--requests", required=True, help="requests CSV")
    parser.add_argument("--items", required=True, help="prior authorization list CSV")
    parser.add_argument("--year", type=int, help="reporting year (default: the previous calendar year)")
    parser.add_argument("--out-dir", default="data/generated", help="where metrics.json and metrics.csv go")
    parser.add_argument("--plan-name", default=PlanInfo().name)
    parser.add_argument("--contract", default=PlanInfo().contract_number)
    parser.add_argument("--timezone", default=DEFAULT_TIMEZONE)
    parser.add_argument("--cohort", choices=[c.value for c in Cohort], default=Cohort.RECEIVED.value)
    parser.add_argument("--outcome-basis", choices=[c.value for c in OutcomeBasis], default=OutcomeBasis.FINAL.value)
    parser.add_argument(
        "--appeal-denominator", choices=[c.value for c in AppealDenominator], default=AppealDenominator.APPEALED.value
    )
    parser.add_argument(
        "--extension-denominator",
        choices=[c.value for c in ExtensionDenominator],
        default=ExtensionDenominator.ALL_REQUESTS.value,
    )
    parser.add_argument("--not-synthetic", action="store_true", help="leave out the fictional-plan notice")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    year = args.year or datetime.now(timezone.utc).year - 1
    try:
        requests = read_requests(args.requests)
        items = read_items(args.items)
    except CsvValidationError as exc:
        for error in exc.errors:
            print(f"error: {error}", file=sys.stderr)
        return 2

    options = MetricOptions(
        reporting_year=year,
        timezone=args.timezone,
        cohort=args.cohort,
        outcome_basis=args.outcome_basis,
        appeal_denominator=args.appeal_denominator,
        extension_denominator=args.extension_denominator,
    )
    result = compute_metrics(requests, items, options)
    document = build_document(
        result, PlanInfo(name=args.plan_name, contract_number=args.contract), synthetic=not args.not_synthetic
    )
    json_path, csv_path = write_outputs(document, args.out_dir)

    print(f"{document['plan_name']} ({document['contract_number']}), calendar year {year}")
    print(f"  items requiring prior authorization  {len(document['items_requiring_prior_authorization'])}")
    for entry in document["metrics"].values():
        if "percent" in entry:
            pct = "n/a" if entry["percent"] is None else f"{entry['percent']}%"
            print(f"  ({entry['item']}) {entry['label']:<58} {pct:>7}  ({entry['numerator']:,} of {entry['denominator']:,})")
        else:
            print(
                f"  ({entry['item']}) {entry['label']:<58} mean {entry['mean_hours']} h / {entry['mean_days']} d, "
                f"median {entry['median_hours']} h / {entry['median_days']} d  (n={entry['count']:,})"
            )
    print(f"wrote {json_path} and {csv_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
