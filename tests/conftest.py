from __future__ import annotations

import importlib.util
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
# Appended, not prepended, so the repository's own packages win over any
# vendored copies left in api/ or function_app/ by a local build.
for extra in (ROOT / "api",):
    if str(extra) not in sys.path:
        sys.path.append(str(extra))

from metrics import PriorAuthRequest, ServiceItem  # noqa: E402


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


UTC = timezone.utc
# Noon UTC on a mid-year day keeps test requests far from any year boundary.
BASE = datetime(2025, 6, 2, 12, 0, tzinfo=UTC)


def make_request(
    request_id: str = "R1",
    *,
    request_type: str = "standard",
    decision: str | None = "approved",
    hours: float | None = 24.0,
    submitted_at: datetime = BASE,
    extended: bool = False,
    appealed: bool = False,
    appeal_outcome: str | None = None,
    category: str = "Advanced imaging",
    item_code: str = "70553",
) -> PriorAuthRequest:
    decided_at = None if hours is None else submitted_at + timedelta(hours=hours)
    return PriorAuthRequest(
        request_id=request_id,
        item_code=item_code,
        item_name="MRI of the brain",
        category=category,
        request_type=request_type,
        submitted_at=submitted_at,
        decided_at=decided_at,
        initial_decision=decision if hours is not None else None,
        extended=extended,
        appealed=appealed,
        appeal_outcome=appeal_outcome,
        member_id="SYN-TEST0001",
    )


@pytest.fixture
def items() -> list[ServiceItem]:
    from datetime import date

    return [
        ServiceItem("70553", "CPT", "MRI of the brain", "Advanced imaging", date(2024, 1, 1)),
        ServiceItem("E0601", "HCPCS", "CPAP machine", "Durable medical equipment", date(2024, 1, 1)),
        ServiceItem("93798", "CPT", "Cardiac rehabilitation", "Rehabilitation", date(2024, 1, 1), date(2025, 6, 30)),
        ServiceItem("99999", "CPT", "Retired before 2025", "Other services", date(2020, 1, 1), date(2024, 12, 31)),
        ServiceItem("J1234", "HCPCS", "An injectable drug", "Part B drug", date(2024, 1, 1)),
    ]


@pytest.fixture(scope="session")
def generator():
    return load_module("pa_generate", ROOT / "data" / "generate.py")
