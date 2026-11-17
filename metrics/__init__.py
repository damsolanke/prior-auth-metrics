"""Prior authorization metrics required by 42 CFR 422.122(c).

Plain Python with no Azure or database imports, so the same code runs in the
tests, on the command line, in the scheduled Azure Function and in the upload
API.
"""

from .compute import (
    AppealDenominator,
    Cohort,
    DecisionTime,
    ExtensionDenominator,
    MetricOptions,
    MetricsResult,
    OutcomeBasis,
    Rate,
    compute_metrics,
    percent,
)
from .loader import (
    ITEM_COLUMNS,
    ITEMS,
    REQUEST_COLUMNS,
    REQUESTS,
    CsvValidationError,
    ParsedCsv,
    decode_csv_bytes,
    detect_kind,
    parse_csv_text,
    read_items,
    read_requests,
)
from .model import PlanInfo, PriorAuthRequest, ServiceItem
from .report import build_document, csv_rows, document_csv, document_json, write_outputs

__all__ = [
    "AppealDenominator",
    "Cohort",
    "CsvValidationError",
    "DecisionTime",
    "ExtensionDenominator",
    "ITEMS",
    "ITEM_COLUMNS",
    "MetricOptions",
    "MetricsResult",
    "OutcomeBasis",
    "ParsedCsv",
    "PlanInfo",
    "PriorAuthRequest",
    "REQUESTS",
    "REQUEST_COLUMNS",
    "Rate",
    "ServiceItem",
    "build_document",
    "compute_metrics",
    "csv_rows",
    "decode_csv_bytes",
    "detect_kind",
    "document_csv",
    "document_json",
    "parse_csv_text",
    "percent",
    "read_items",
    "read_requests",
    "write_outputs",
]
