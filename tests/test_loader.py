import io
from datetime import date, datetime, timezone

import pytest

from metrics import (
    ITEM_COLUMNS,
    REQUEST_COLUMNS,
    CsvValidationError,
    decode_csv_bytes,
    detect_kind,
    parse_csv_text,
    read_items,
    read_requests,
)
from metrics.loader import parse_bool, parse_timestamp

HEADER = ",".join(REQUEST_COLUMNS)
GOOD = "PA-1,70553,MRI of the brain,Advanced imaging,standard,2025-03-03T15:00:00Z,2025-03-05T15:00:00Z,approved,false,false,,SYN-AAAA0001"


def requests_csv(*rows: str, header: str = HEADER) -> io.StringIO:
    return io.StringIO("\n".join([header, *rows]) + "\n", newline="")


def test_reads_a_valid_row():
    (request,) = read_requests(requests_csv(GOOD))
    assert request.request_id == "PA-1"
    assert request.submitted_at == datetime(2025, 3, 3, 15, tzinfo=timezone.utc)
    assert request.initial_decision == "approved"
    assert request.extended is False


def test_header_order_does_not_matter():
    columns = list(REQUEST_COLUMNS)
    values = GOOD.split(",")
    order = list(reversed(range(len(columns))))
    header = ",".join(columns[i] for i in order)
    row = ",".join(values[i] for i in order)
    (request,) = read_requests(requests_csv(row, header=header))
    assert request.member_id == "SYN-AAAA0001"


@pytest.mark.parametrize(
    ("row", "message"),
    [
        (GOOD.replace("standard", "urgent"), "request_type must be one of"),
        (GOOD.replace("2025-03-05T15:00:00Z", "2025-03-01T15:00:00Z"), "earlier than submitted_at"),
        (GOOD.replace("approved,false,false,", "approved,false,true,"), "only denied requests can be appealed"),
        (GOOD.replace("approved,false,false,", "denied,false,false,approved"), "appealed is false"),
        (GOOD.replace("2025-03-05T15:00:00Z,approved", ",approved"), "both be filled in or both be blank"),
        (GOOD.replace("2025-03-03T15:00:00Z", "March 3"), "not an ISO 8601 timestamp"),
        (GOOD.replace("false,false", "maybe,false"), "extended must be true or false"),
        (GOOD.replace("PA-1", "P" * 41), "longer than 40"),
    ],
)
def test_rejects_bad_rows(row, message):
    with pytest.raises(CsvValidationError) as caught:
        read_requests(requests_csv(row))
    assert message in caught.value.errors[0]
    assert caught.value.errors[0].startswith("line 2:")


def test_rejects_unexpected_and_missing_columns():
    with pytest.raises(CsvValidationError) as caught:
        read_requests(requests_csv(GOOD + ",x", header=HEADER.replace("member_id", "member_name") + ",ssn"))
    text = " ".join(caught.value.errors)
    assert "missing columns member_id" in text
    assert "unexpected columns member_name, ssn" in text


def test_rejects_duplicate_ids_and_wrong_field_counts():
    with pytest.raises(CsvValidationError) as caught:
        read_requests(requests_csv(GOOD, GOOD, "PA-2,70553"))
    assert any("duplicate request_id 'PA-1'" in e for e in caught.value.errors)
    assert any("expected 12 fields, found 2" in e for e in caught.value.errors)


def test_stops_after_max_errors():
    rows = [GOOD.replace("PA-1", f"PA-{i}").replace("standard", "urgent") for i in range(50)]
    with pytest.raises(CsvValidationError) as caught:
        read_requests(requests_csv(*rows), max_errors=5)
    assert len(caught.value.errors) == 6
    assert caught.value.errors[-1] == "stopped after 5 errors"


def test_blank_lines_are_skipped_and_pending_rows_allowed():
    pending = GOOD.replace("PA-1", "PA-2").replace("2025-03-05T15:00:00Z,approved", ",")
    loaded = read_requests(requests_csv(GOOD, "", pending))
    assert [r.request_id for r in loaded] == ["PA-1", "PA-2"]
    assert loaded[1].decided_at is None and loaded[1].initial_decision is None


def test_timestamps_and_booleans():
    assert parse_timestamp("2025-01-01T00:00:00-06:00", "t") == datetime(2025, 1, 1, 6, tzinfo=timezone.utc)
    assert parse_timestamp("2025-01-01 06:00:00", "t") == datetime(2025, 1, 1, 6, tzinfo=timezone.utc)
    assert parse_bool("YES", "b") is True and parse_bool("0", "b") is False and parse_bool("", "b") is False


def test_items_and_kind_detection():
    text = ",".join(ITEM_COLUMNS) + "\n70553,CPT,MRI of the brain,Advanced imaging,2024-01-01,\n"
    parsed = parse_csv_text(text)
    assert parsed.kind == "items"
    assert parsed.records[0].effective_from == date(2024, 1, 1)
    assert parsed.records[0].effective_to is None
    assert detect_kind(REQUEST_COLUMNS) == "requests"
    assert detect_kind(["item_code", "name"]) is None
    with pytest.raises(CsvValidationError):
        read_items(io.StringIO(",".join(ITEM_COLUMNS) + "\nX,CPT,Thing,Cat,2025-02-01,2025-01-01\n"))


def test_unknown_layout_names_the_closest_one():
    with pytest.raises(CsvValidationError) as caught:
        parse_csv_text(HEADER.replace("appealed", "appeal") + "\n")
    assert "closest is requests" in caught.value.errors[0]


def test_byte_order_mark_and_bad_encoding():
    text = decode_csv_bytes(("\ufeff" + HEADER + "\n" + GOOD + "\n").encode("utf-8"))
    assert parse_csv_text(text).kind == "requests"
    with pytest.raises(CsvValidationError):
        decode_csv_bytes(b"\xff\xfe\x00bad")


def test_reads_the_committed_sample(tmp_path):
    from pathlib import Path

    sample = Path(__file__).resolve().parents[1] / "data" / "sample.csv"
    rows = read_requests(sample)
    assert len(rows) == 200
