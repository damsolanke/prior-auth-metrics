import csv
import io
import json
from datetime import datetime, timezone

from metrics import (
    AppealDenominator,
    MetricOptions,
    PlanInfo,
    build_document,
    compute_metrics,
    document_csv,
    document_json,
)
from metrics.report import CSV_COLUMNS
from tests.conftest import make_request

GENERATED = datetime(2026, 2, 20, 13, 5, 9, tzinfo=timezone.utc)


def document(items, requests=None, **option_overrides):
    requests = requests if requests is not None else [
        make_request("A"), make_request("D", decision="denied", appealed=True, appeal_outcome="approved"),
        make_request("E", request_type="expedited", hours=20),
    ]
    result = compute_metrics(requests, items, MetricOptions(reporting_year=2025, **option_overrides))
    return build_document(result, PlanInfo(), generated_at=GENERATED)


def test_document_has_the_required_top_level_fields(items):
    doc = document(items)
    assert doc["plan_name"] == "Lone Star Senior Health"
    assert doc["contract_number"] == "H9999"
    assert doc["reporting_year"] == 2025
    assert doc["generated_at"] == "2026-02-20T13:05:09Z"
    assert doc["reporting_period"] == {"start": "2025-01-01", "end": "2025-12-31", "timezone": "America/Chicago"}
    assert len(doc["items_requiring_prior_authorization"]) == 3
    assert "fictional" in doc["data_notice"]


def test_nine_items_are_present_and_numbered(items):
    metrics = document(items)["metrics"]
    assert sorted(entry["item"] for entry in metrics.values()) == [2, 3, 4, 5, 6, 7, 8, 9]
    assert metrics["standard_approved"]["percent"] == 100.0
    assert metrics["standard_approved_after_appeal"]["denominator_label"] == "decided appeals of standard requests"
    assert metrics["expedited_decision_time"]["median_hours"] == 20.0
    assert metrics["expedited_decision_time"]["median_days"] == 0.83
    assert all(entry["citation"].startswith("42 CFR 422.122(c)(") for entry in metrics.values())


def test_definitions_follow_the_options(items):
    doc = document(items, appeal_denominator=AppealDenominator.ALL)
    entry = doc["metrics"]["standard_approved_after_appeal"]
    assert entry["definition"].endswith("divided by all standard requests with a determination.")
    assert doc["method"]["appeal_denominator"] == "all"


def test_empty_values_become_null_in_json_and_blank_in_csv(items):
    doc = document(items, requests=[])
    parsed = json.loads(document_json(doc))
    assert parsed["metrics"]["standard_approved"]["percent"] is None
    rows = list(csv.DictReader(io.StringIO(document_csv(doc))))
    approved = next(r for r in rows if r["measure"] == "standard_approved")
    assert approved["value"] == "" and approved["denominator"] == "0"


def test_csv_layout(items):
    rows = list(csv.reader(io.StringIO(document_csv(document(items)))))
    assert tuple(rows[0]) == CSV_COLUMNS
    body = rows[1:]
    assert sum(1 for r in body if r[3] == "1") == 3
    time_rows = [r for r in body if r[3] == "8"]
    assert [(r[4], r[6]) for r in time_rows] == [
        ("standard_decision_time_mean", "hours"),
        ("standard_decision_time_mean", "days"),
        ("standard_decision_time_median", "hours"),
        ("standard_decision_time_median", "days"),
    ]


def test_no_request_level_data_in_the_published_document(items):
    text = document_json(document(items))
    assert "SYN-" not in text
    assert "request_id" not in text
