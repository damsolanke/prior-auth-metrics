"""Record types shared by the loader, the calculations and the report writer."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime

STANDARD = "standard"
EXPEDITED = "expedited"
REQUEST_TYPES = (STANDARD, EXPEDITED)

APPROVED = "approved"
DENIED = "denied"
DECISIONS = (APPROVED, DENIED)

UPHELD = "upheld"
APPEAL_OUTCOMES = (APPROVED, UPHELD)


@dataclass(frozen=True, slots=True)
class PriorAuthRequest:
    """One prior authorization request as the plan recorded it.

    ``submitted_at`` is the moment the plan received the request. CMS starts the
    decision clock at receipt, not when the provider sent it, so durations are
    measured from this field.

    ``decided_at`` and ``initial_decision`` describe the plan's determination
    (the organization determination for Medicare Advantage). Both are ``None``
    while a request is still pending.

    ``appealed`` and ``appeal_outcome`` describe an appeal of a denial at any
    level. ``appeal_outcome`` is ``"approved"`` when the denial was overturned,
    ``"upheld"`` when it stood, and ``None`` while the appeal is still open.

    All timestamps are timezone-aware and normalized to UTC.
    """

    request_id: str
    item_code: str
    item_name: str
    category: str
    request_type: str
    submitted_at: datetime
    decided_at: datetime | None
    initial_decision: str | None
    extended: bool
    appealed: bool
    appeal_outcome: str | None
    member_id: str = ""

    @property
    def is_decided(self) -> bool:
        return self.initial_decision is not None

    @property
    def approved_on_appeal(self) -> bool:
        return self.appealed and self.appeal_outcome == APPROVED

    @property
    def appeal_resolved(self) -> bool:
        return self.appealed and self.appeal_outcome is not None


@dataclass(frozen=True, slots=True)
class ServiceItem:
    """An item or service on the plan's prior authorization list.

    ``effective_to`` is the last day prior authorization applied, or ``None``
    when the requirement is still in force.
    """

    item_code: str
    code_system: str
    item_name: str
    category: str
    effective_from: date
    effective_to: date | None = None

    def requires_prior_auth_during(self, year: int) -> bool:
        """True when the requirement applied on at least one day of ``year``."""
        starts_in_time = self.effective_from <= date(year, 12, 31)
        still_active = self.effective_to is None or self.effective_to >= date(year, 1, 1)
        return starts_in_time and still_active


@dataclass(frozen=True, slots=True)
class PlanInfo:
    """Who the report is about. Medicare Advantage reports at the contract level."""

    name: str = "Lone Star Senior Health"
    contract_number: str = "H9999"
    organization_type: str = "Medicare Advantage organization"
