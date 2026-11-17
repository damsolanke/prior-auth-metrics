import re
from datetime import date, datetime
from zoneinfo import ZoneInfo

from metrics import MetricOptions, compute_metrics, read_items, read_requests

CHICAGO = ZoneInfo("America/Chicago")


def parse(ts: str) -> datetime:
    return datetime.fromisoformat(ts.replace("Z", "+00:00"))


def test_same_seed_same_rows_and_different_seed_different_rows(generator):
    first = generator.generate(count=600, seed=11)
    assert first == generator.generate(count=600, seed=11)
    assert first != generator.generate(count=600, seed=12)


def test_rows_follow_the_rules(generator):
    rows = generator.generate(count=3000, seed=21)
    assert len(rows) == 3000
    assert [r["request_id"] for r in rows] == [f"PA-2025-{i:06d}" for i in range(1, 3001)]

    expedited = sum(r["request_type"] == "expedited" for r in rows) / len(rows)
    assert 0.12 <= expedited <= 0.18

    for row in rows:
        received = parse(row["submitted_at"])
        decided = parse(row["decided_at"])
        assert received.astimezone(CHICAGO).year == 2025
        assert decided >= received
        assert row["request_type"] in {"standard", "expedited"}
        if row["extended"] == "true":
            assert row["request_type"] == "standard"
        if row["appealed"] == "true":
            assert row["initial_decision"] == "denied"
        if row["appeal_outcome"]:
            assert row["appealed"] == "true"
        assert re.fullmatch(r"SYN-[A-HJ-NP-Z2-9]{8}", row["member_id"])
        if row["item_code"] == "93798":
            assert received.astimezone(CHICAGO).date() <= date(2025, 6, 30)

    standard_hours = sorted(
        (parse(r["decided_at"]) - parse(r["submitted_at"])).total_seconds() / 3600
        for r in rows
        if r["request_type"] == "standard"
    )
    expedited_hours = sorted(
        (parse(r["decided_at"]) - parse(r["submitted_at"])).total_seconds() / 3600
        for r in rows
        if r["request_type"] == "expedited"
    )
    within_72 = sum(h <= 72 for h in expedited_hours) / len(expedited_hours)
    within_14_days = sum(h <= 14 * 24 for h in standard_hours) / len(standard_hours)
    assert within_72 > 0.9
    assert within_14_days > 0.9
    assert max(standard_hours) > 14 * 24, "a tail beyond 14 days, from extensions"


def test_catalog_has_forty_non_drug_items(generator):
    rows = generator.item_rows()
    assert len(rows) == 40
    assert len({r["item_code"] for r in rows}) == 40
    assert not any("drug" in r["category"].lower() for r in rows)


def test_generated_files_round_trip_through_the_loader(generator, tmp_path):
    requests_path = tmp_path / "requests.csv"
    items_path = tmp_path / "items.csv"
    generator.write_csv(requests_path, generator.REQUEST_COLUMNS, generator.generate(count=800, seed=3))
    generator.write_csv(items_path, generator.ITEM_COLUMNS, generator.item_rows())
    result = compute_metrics(read_requests(requests_path), read_items(items_path), MetricOptions(reporting_year=2025))
    assert result.counts["requests"] == 800
    assert len(result.items) == 40
