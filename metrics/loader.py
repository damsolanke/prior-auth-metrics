"""Read and validate the two CSV layouts the project accepts.

Requests CSV (one row per prior authorization request)::

    request_id,item_code,item_name,category,request_type,submitted_at,decided_at,
    initial_decision,extended,appealed,appeal_outcome,member_id

Items CSV (the prior authorization list)::

    item_code,code_system,item_name,category,effective_from,effective_to

Validation is strict on purpose. A column that is not in the layout is
rejected rather than ignored, so a file that accidentally carries extra member
details never reaches the database.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import TextIO, TypeVar

from .model import (
    APPEAL_OUTCOMES,
    DECISIONS,
    DENIED,
    REQUEST_TYPES,
    PriorAuthRequest,
    ServiceItem,
)

REQUEST_COLUMNS = (
    "request_id",
    "item_code",
    "item_name",
    "category",
    "request_type",
    "submitted_at",
    "decided_at",
    "initial_decision",
    "extended",
    "appealed",
    "appeal_outcome",
    "member_id",
)

ITEM_COLUMNS = (
    "item_code",
    "code_system",
    "item_name",
    "category",
    "effective_from",
    "effective_to",
)

REQUESTS = "requests"
ITEMS = "items"

# Lengths match the column sizes in sql/schema.sql so a file that passes here
# also fits the database.
MAX_LENGTHS = {
    "request_id": 40,
    "item_code": 20,
    "code_system": 20,
    "item_name": 200,
    "category": 100,
    "member_id": 40,
}

DEFAULT_MAX_ERRORS = 20

_TRUE = frozenset({"true", "t", "yes", "y", "1"})
_FALSE = frozenset({"false", "f", "no", "n", "0", ""})

T = TypeVar("T")


class CsvValidationError(ValueError):
    """Raised when a file fails validation. ``errors`` lists each problem."""

    def __init__(self, errors: list[str]):
        self.errors = list(errors)
        shown = "; ".join(self.errors[:5])
        extra = len(self.errors) - 5
        super().__init__(shown if extra <= 0 else f"{shown} (and {extra} more)")


@dataclass(frozen=True)
class ParsedCsv:
    kind: str
    records: list


def normalize_header(header: Iterable[str]) -> list[str]:
    return [name.strip().lower() for name in header]


def detect_kind(header: Iterable[str]) -> str | None:
    """Return ``"requests"`` or ``"items"`` for an exact column match, else None."""
    names = normalize_header(header)
    if len(names) == len(REQUEST_COLUMNS) and set(names) == set(REQUEST_COLUMNS):
        return REQUESTS
    if len(names) == len(ITEM_COLUMNS) and set(names) == set(ITEM_COLUMNS):
        return ITEMS
    return None


def header_problems(header: Iterable[str], expected: tuple[str, ...]) -> list[str]:
    """Describe how ``header`` differs from ``expected`` (order does not matter)."""
    names = normalize_header(header)
    problems = []
    duplicates = sorted({name for name in names if names.count(name) > 1})
    if duplicates:
        problems.append("duplicate columns " + ", ".join(duplicates))
    missing = [name for name in expected if name not in names]
    if missing:
        problems.append("missing columns " + ", ".join(missing))
    unexpected = [name for name in names if name not in expected]
    if unexpected:
        problems.append("unexpected columns " + ", ".join(unexpected))
    return problems


def parse_bool(value: str | None, field: str) -> bool:
    text = (value or "").strip().lower()
    if text in _TRUE:
        return True
    if text in _FALSE:
        return False
    raise ValueError(f"{field} must be true or false, got {value!r}")


def parse_timestamp(value: str | None, field: str) -> datetime:
    """Parse an ISO 8601 timestamp. Values without an offset are taken as UTC."""
    text = (value or "").strip()
    if not text:
        raise ValueError(f"{field} is required")
    if text[-1] in "Zz":
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        raise ValueError(f"{field} is not an ISO 8601 timestamp, got {value!r}") from None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def parse_date(value: str | None, field: str) -> date:
    text = (value or "").strip()
    if not text:
        raise ValueError(f"{field} is required")
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise ValueError(f"{field} is not a YYYY-MM-DD date, got {value!r}") from None


def _text(row: Mapping[str, str | None], field: str, required: bool = True) -> str:
    value = (row.get(field) or "").strip()
    if required and not value:
        raise ValueError(f"{field} is required")
    limit = MAX_LENGTHS.get(field)
    if limit is not None and len(value) > limit:
        raise ValueError(f"{field} is longer than {limit} characters")
    return value


def _choice(row: Mapping[str, str | None], field: str, allowed: tuple[str, ...], required: bool) -> str | None:
    value = (row.get(field) or "").strip().lower()
    if not value:
        if required:
            raise ValueError(f"{field} is required")
        return None
    if value not in allowed:
        raise ValueError(f"{field} must be one of {', '.join(allowed)}, got {value!r}")
    return value


def parse_request(row: Mapping[str, str | None]) -> PriorAuthRequest:
    """Build a request from one CSV row, enforcing the rules the database also enforces."""
    request_type = _choice(row, "request_type", REQUEST_TYPES, required=True)
    submitted_at = parse_timestamp(row.get("submitted_at"), "submitted_at")
    decided_raw = (row.get("decided_at") or "").strip()
    decided_at = parse_timestamp(decided_raw, "decided_at") if decided_raw else None
    decision = _choice(row, "initial_decision", DECISIONS, required=False)
    extended = parse_bool(row.get("extended"), "extended")
    appealed = parse_bool(row.get("appealed"), "appealed")
    appeal_outcome = _choice(row, "appeal_outcome", APPEAL_OUTCOMES, required=False)

    if (decided_at is None) != (decision is None):
        raise ValueError("decided_at and initial_decision must both be filled in or both be blank")
    if decided_at is not None and decided_at < submitted_at:
        raise ValueError("decided_at is earlier than submitted_at")
    if appealed and decision != DENIED:
        raise ValueError("only denied requests can be appealed")
    if appeal_outcome is not None and not appealed:
        raise ValueError("appeal_outcome is filled in but appealed is false")

    return PriorAuthRequest(
        request_id=_text(row, "request_id"),
        item_code=_text(row, "item_code").upper(),
        item_name=_text(row, "item_name"),
        category=_text(row, "category"),
        request_type=request_type,
        submitted_at=submitted_at,
        decided_at=decided_at,
        initial_decision=decision,
        extended=extended,
        appealed=appealed,
        appeal_outcome=appeal_outcome,
        member_id=_text(row, "member_id", required=False),
    )


def parse_item(row: Mapping[str, str | None]) -> ServiceItem:
    effective_from = parse_date(row.get("effective_from"), "effective_from")
    to_raw = (row.get("effective_to") or "").strip()
    effective_to = parse_date(to_raw, "effective_to") if to_raw else None
    if effective_to is not None and effective_to < effective_from:
        raise ValueError("effective_to is earlier than effective_from")
    return ServiceItem(
        item_code=_text(row, "item_code").upper(),
        code_system=_text(row, "code_system"),
        item_name=_text(row, "item_name"),
        category=_text(row, "category"),
        effective_from=effective_from,
        effective_to=effective_to,
    )


def _parse_rows(
    stream: TextIO,
    expected: tuple[str, ...],
    parse: Callable[[Mapping[str, str | None]], T],
    key: Callable[[T], str],
    max_errors: int,
) -> list[T]:
    reader = csv.reader(stream)
    try:
        header = next(reader)
    except StopIteration:
        raise CsvValidationError(["the file is empty"]) from None
    problems = header_problems(header, expected)
    if problems:
        raise CsvValidationError(["header has " + p for p in problems])
    names = normalize_header(header)

    records: list[T] = []
    errors: list[str] = []
    seen: dict[str, int] = {}
    for values in reader:
        line = reader.line_num
        if not any(value.strip() for value in values):
            continue
        if len(values) != len(names):
            errors.append(f"line {line}: expected {len(names)} fields, found {len(values)}")
        else:
            try:
                record = parse(dict(zip(names, values)))
            except ValueError as exc:
                errors.append(f"line {line}: {exc}")
            else:
                record_key = key(record)
                if record_key in seen:
                    errors.append(f"line {line}: duplicate {expected[0]} {record_key!r}, first seen on line {seen[record_key]}")
                else:
                    seen[record_key] = line
                    records.append(record)
        if len(errors) >= max_errors:
            errors.append(f"stopped after {max_errors} errors")
            break
    if errors:
        raise CsvValidationError(errors)
    return records


def _open(source: str | Path | TextIO) -> tuple[TextIO, bool]:
    if isinstance(source, (str, Path)):
        return open(source, newline="", encoding="utf-8-sig"), True
    return source, False


def read_requests(source: str | Path | TextIO, *, max_errors: int = DEFAULT_MAX_ERRORS) -> list[PriorAuthRequest]:
    stream, owned = _open(source)
    try:
        return _parse_rows(stream, REQUEST_COLUMNS, parse_request, lambda r: r.request_id, max_errors)
    finally:
        if owned:
            stream.close()


def read_items(source: str | Path | TextIO, *, max_errors: int = DEFAULT_MAX_ERRORS) -> list[ServiceItem]:
    stream, owned = _open(source)
    try:
        return _parse_rows(stream, ITEM_COLUMNS, parse_item, lambda i: i.item_code, max_errors)
    finally:
        if owned:
            stream.close()


def decode_csv_bytes(data: bytes) -> str:
    """Decode an uploaded file. UTF-8 with or without a byte order mark."""
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise CsvValidationError([f"the file is not UTF-8 text (byte {exc.start})"]) from None


def parse_csv_text(text: str, *, max_errors: int = DEFAULT_MAX_ERRORS) -> ParsedCsv:
    """Detect which layout ``text`` uses and parse it."""
    first_line = next(csv.reader(io.StringIO(text)), None)
    if first_line is None:
        raise CsvValidationError(["the file is empty"])
    kind = detect_kind(first_line)
    if kind == REQUESTS:
        return ParsedCsv(REQUESTS, read_requests(io.StringIO(text, newline=""), max_errors=max_errors))
    if kind == ITEMS:
        return ParsedCsv(ITEMS, read_items(io.StringIO(text, newline=""), max_errors=max_errors))
    requests_gap = header_problems(first_line, REQUEST_COLUMNS)
    items_gap = header_problems(first_line, ITEM_COLUMNS)
    closest = requests_gap if len(requests_gap) <= len(items_gap) else items_gap
    layout = "requests" if closest is requests_gap else "items"
    raise CsvValidationError(
        [f"the header does not match the requests or items layout; closest is {layout}, which has " + p for p in closest]
    )
