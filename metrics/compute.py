"""The nine prior authorization items in 42 CFR 422.122(c).

The regulation names the measures but not their denominators. CMS filled that
gap in two places, and the defaults below follow both:

* The Prior Authorization Metrics Reporting Overview and Template (CMS, PDF)
  gives the expected numerators and denominators. Approved and denied use all
  requests of that type. Approved after appeal uses the number of appeals.
  Extended and approved uses all requests.
* The CMS FAQ on improving prior authorization processes says the approved
  total includes requests approved after appeal, and the denied total includes
  requests denied after appeal, so approved and denied reflect where each
  request ended up.

Where a reasonable reading of the rule differs, the choice is an option on
``MetricOptions`` so a plan can match its own compliance interpretation.

Cohort. A request belongs to the reporting year when the plan received it
during that calendar year in the plan's time zone (``Cohort.RECEIVED``). CMS's
template phrases the totals as requests received in the year. The alternative,
``Cohort.DECIDED``, uses the date of the determination instead.

Counting. Each request counts once, including follow-on requests within the
same episode of care, as the CMS FAQ directs. Requests for drugs are removed
before anything is counted. Requests with no determination yet are excluded
from every measure and reported in ``counts["pending_excluded"]``.

Appeals are counted as of the moment the report is generated. An appeal that
is still open does not count as approved after appeal, and it is left out of
the appeal denominator because it has no outcome yet.

Rounding. Percentages use round-half-up on exact decimal arithmetic (Python's
built-in ``round`` would round 12.5 to 12). Times are calendar time, not
business hours, reported in hours and in days, where days are hours divided by
24 and rounded separately from the unrounded hours.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from enum import Enum
from zoneinfo import ZoneInfo

from .model import APPROVED, DENIED, EXPEDITED, STANDARD, UPHELD, PriorAuthRequest, ServiceItem

DEFAULT_TIMEZONE = "America/Chicago"

# The rule excludes drugs. Requests and list entries in these categories are
# dropped before counting.
DRUG_CATEGORIES = frozenset(
    {"drug", "drugs", "part b drug", "part b drugs", "pharmacy", "prescription drug", "prescription drugs"}
)

_MICROSECONDS_PER_HOUR = Decimal(3_600_000_000)


class Cohort(str, Enum):
    RECEIVED = "received"
    DECIDED = "decided"


class OutcomeBasis(str, Enum):
    """How items 2, 3, 6 and 7 classify a request that was appealed.

    FINAL counts the outcome after any appeal (CMS FAQ). INITIAL counts only the
    first determination, so an overturned denial still counts as denied.
    """

    FINAL = "final"
    INITIAL = "initial"


class AppealDenominator(str, Enum):
    """Denominator for item 4, approved after appeal.

    APPEALED divides by standard requests whose appeal has an outcome (CMS
    template). DENIED divides by standard requests denied at the initial
    determination. ALL divides by every standard request with a determination.
    """

    APPEALED = "appealed"
    DENIED = "denied"
    ALL = "all"


class ExtensionDenominator(str, Enum):
    """Denominator for item 5.

    ALL_REQUESTS divides by every request with a determination, standard and
    expedited (CMS template). EXTENDED divides by requests whose review
    timeframe was extended, which reads the item as an approval rate among
    extended reviews.
    """

    ALL_REQUESTS = "all_requests"
    EXTENDED = "extended"


@dataclass(frozen=True)
class MetricOptions:
    reporting_year: int
    timezone: str = DEFAULT_TIMEZONE
    cohort: Cohort = Cohort.RECEIVED
    outcome_basis: OutcomeBasis = OutcomeBasis.FINAL
    appeal_denominator: AppealDenominator = AppealDenominator.APPEALED
    extension_denominator: ExtensionDenominator = ExtensionDenominator.ALL_REQUESTS
    percent_places: int = 1
    hours_places: int = 1
    days_places: int = 2
    excluded_categories: frozenset[str] = DRUG_CATEGORIES

    def __post_init__(self) -> None:
        # Accept plain strings from settings and the command line.
        object.__setattr__(self, "cohort", Cohort(self.cohort))
        object.__setattr__(self, "outcome_basis", OutcomeBasis(self.outcome_basis))
        object.__setattr__(self, "appeal_denominator", AppealDenominator(self.appeal_denominator))
        object.__setattr__(self, "extension_denominator", ExtensionDenominator(self.extension_denominator))
        object.__setattr__(self, "excluded_categories", frozenset(c.strip().lower() for c in self.excluded_categories))
        ZoneInfo(self.timezone)
        if not 1900 <= self.reporting_year <= 2999:
            raise ValueError(f"reporting_year looks wrong: {self.reporting_year}")


@dataclass(frozen=True)
class Rate:
    """A percentage with the counts behind it. ``percent`` is None when there is no denominator."""

    numerator: int
    denominator: int
    percent: Decimal | None


@dataclass(frozen=True)
class DecisionTime:
    """Calendar time from receipt to determination across ``count`` requests."""

    count: int
    mean_hours: Decimal | None
    median_hours: Decimal | None
    mean_days: Decimal | None
    median_days: Decimal | None


@dataclass(frozen=True)
class MetricsResult:
    options: MetricOptions
    period_start: datetime
    period_end: datetime
    items: list[ServiceItem]
    standard_approved: Rate
    standard_denied: Rate
    standard_approved_after_appeal: Rate
    extended_and_approved: Rate
    expedited_approved: Rate
    expedited_denied: Rate
    standard_decision_time: DecisionTime
    expedited_decision_time: DecisionTime
    supplementary: dict[str, Rate] = field(default_factory=dict)
    counts: dict[str, int] = field(default_factory=dict)


def percent(numerator: int, denominator: int, places: int = 1) -> Decimal | None:
    """``numerator / denominator`` as a percentage, rounded half up. None for an empty denominator."""
    if denominator < 0 or numerator < 0:
        raise ValueError("counts cannot be negative")
    if denominator == 0:
        return None
    value = Decimal(numerator) * 100 / Decimal(denominator)
    return value.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)


def _quantize(value: Decimal, places: int) -> Decimal:
    return value.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)


def _elapsed_microseconds(start: datetime, end: datetime) -> int:
    delta: timedelta = end - start
    return (delta.days * 86_400 + delta.seconds) * 1_000_000 + delta.microseconds


def decision_time(requests: Iterable[PriorAuthRequest], options: MetricOptions) -> DecisionTime:
    """Mean and median time from receipt to determination.

    The median of an even count is the mean of the two middle values. Requests
    without a determination are skipped.
    """
    spans = sorted(
        _elapsed_microseconds(r.submitted_at, r.decided_at) for r in requests if r.decided_at is not None
    )
    if not spans:
        return DecisionTime(0, None, None, None, None)
    count = len(spans)
    mean_hours = Decimal(sum(spans)) / count / _MICROSECONDS_PER_HOUR
    middle = count // 2
    if count % 2:
        median_us = Decimal(spans[middle])
    else:
        median_us = (Decimal(spans[middle - 1]) + Decimal(spans[middle])) / 2
    median_hours = median_us / _MICROSECONDS_PER_HOUR
    return DecisionTime(
        count=count,
        mean_hours=_quantize(mean_hours, options.hours_places),
        median_hours=_quantize(median_hours, options.hours_places),
        mean_days=_quantize(mean_hours / 24, options.days_places),
        median_days=_quantize(median_hours / 24, options.days_places),
    )


def reporting_period(year: int, tz_name: str) -> tuple[datetime, datetime]:
    """First and last instants of ``year`` in the plan's time zone (end is exclusive)."""
    tz = ZoneInfo(tz_name)
    return datetime(year, 1, 1, tzinfo=tz), datetime(year + 1, 1, 1, tzinfo=tz)


def is_approved(request: PriorAuthRequest, basis: OutcomeBasis) -> bool:
    if request.initial_decision == APPROVED:
        return True
    return basis is OutcomeBasis.FINAL and request.approved_on_appeal


def is_denied(request: PriorAuthRequest, basis: OutcomeBasis) -> bool:
    return request.initial_decision == DENIED and not is_approved(request, basis)


def _rate(requests: list[PriorAuthRequest], hit, denominator: list[PriorAuthRequest], places: int) -> Rate:
    numerator = sum(1 for r in requests if hit(r))
    return Rate(numerator, len(denominator), percent(numerator, len(denominator), places))


def select_cohort(
    requests: Iterable[PriorAuthRequest], options: MetricOptions
) -> tuple[list[PriorAuthRequest], dict[str, int]]:
    """Split requests into the decided cohort for the year plus exclusion counts."""
    start, end = reporting_period(options.reporting_year, options.timezone)
    decided: list[PriorAuthRequest] = []
    counts = {"drug_excluded": 0, "pending_excluded": 0, "outside_period": 0}
    for request in requests:
        if request.category.strip().lower() in options.excluded_categories:
            counts["drug_excluded"] += 1
            continue
        anchor = request.submitted_at if options.cohort is Cohort.RECEIVED else request.decided_at
        if anchor is None or not start <= anchor < end:
            if options.cohort is Cohort.RECEIVED or request.decided_at is not None:
                counts["outside_period"] += 1
            continue
        if not request.is_decided:
            counts["pending_excluded"] += 1
            continue
        decided.append(request)
    return decided, counts


def items_for_year(items: Iterable[ServiceItem], options: MetricOptions) -> list[ServiceItem]:
    """Item 1. Every non-drug item whose prior authorization requirement applied during the year."""
    kept = [
        item
        for item in items
        if item.requires_prior_auth_during(options.reporting_year)
        and item.category.strip().lower() not in options.excluded_categories
    ]
    return sorted(kept, key=lambda i: (i.category.lower(), i.item_name.lower(), i.item_code))


def compute_metrics(
    requests: Iterable[PriorAuthRequest], items: Iterable[ServiceItem], options: MetricOptions
) -> MetricsResult:
    """Compute items 1 through 9 of 42 CFR 422.122(c) for ``options.reporting_year``.

    Item 2, standard approved. Numerator is standard requests approved
    (counting approvals on appeal under ``OutcomeBasis.FINAL``). Denominator is
    all standard requests with a determination.

    Item 3, standard denied. Numerator is standard requests denied and, under
    FINAL, not overturned on appeal. Same denominator as item 2, so items 2 and
    3 add up to 100 percent before rounding.

    Item 4, standard approved after appeal. Numerator is standard requests
    denied at the initial determination, appealed, and approved on appeal.
    Denominator depends on ``AppealDenominator`` (default, appeals with an
    outcome).

    Item 5, extended and approved. Numerator is requests of either type whose
    review timeframe was extended and that were approved at the initial
    determination; an approval that came later through an appeal belongs to
    item 4 instead. Denominator depends on ``ExtensionDenominator`` (default,
    all requests with a determination).

    Items 6 and 7 mirror items 2 and 3 for expedited requests.

    Items 8 and 9 are the mean and median calendar time from receipt to the
    initial determination for standard and expedited requests.
    """
    request_list = list(requests)
    cohort, counts = select_cohort(request_list, options)
    basis = options.outcome_basis
    places = options.percent_places

    standard = [r for r in cohort if r.request_type == STANDARD]
    expedited = [r for r in cohort if r.request_type == EXPEDITED]

    def approved(r: PriorAuthRequest) -> bool:
        return is_approved(r, basis)

    def denied(r: PriorAuthRequest) -> bool:
        return is_denied(r, basis)

    def overturned(r: PriorAuthRequest) -> bool:
        return r.initial_decision == DENIED and r.approved_on_appeal

    def extended_approved(r: PriorAuthRequest) -> bool:
        return r.extended and r.initial_decision == APPROVED

    standard_appeals = [r for r in standard if r.appeal_resolved]
    if options.appeal_denominator is AppealDenominator.APPEALED:
        appeal_base = standard_appeals
    elif options.appeal_denominator is AppealDenominator.DENIED:
        appeal_base = [r for r in standard if r.initial_decision == DENIED]
    else:
        appeal_base = standard

    if options.extension_denominator is ExtensionDenominator.ALL_REQUESTS:
        extension_base = cohort
    else:
        extension_base = [r for r in cohort if r.extended]

    expedited_appeals = [r for r in expedited if r.appeal_resolved]
    supplementary = {
        "standard_extended_and_approved": _rate(standard, extended_approved, standard, places),
        "expedited_extended_and_approved": _rate(expedited, extended_approved, expedited, places),
        "standard_denied_after_appeal": _rate(
            standard_appeals, lambda r: r.appeal_outcome == UPHELD, standard_appeals, places
        ),
        "expedited_approved_after_appeal": _rate(expedited_appeals, overturned, expedited_appeals, places),
    }

    counts.update(
        {
            "requests": len(cohort),
            "standard_requests": len(standard),
            "expedited_requests": len(expedited),
            "extended_requests": sum(1 for r in cohort if r.extended),
            "appeals": sum(1 for r in cohort if r.appealed),
            "appeals_decided": sum(1 for r in cohort if r.appeal_resolved),
            "appeals_open": sum(1 for r in cohort if r.appealed and not r.appeal_resolved),
        }
    )

    start, end = reporting_period(options.reporting_year, options.timezone)
    return MetricsResult(
        options=options,
        period_start=start,
        period_end=end,
        items=items_for_year(items, options),
        standard_approved=_rate(standard, approved, standard, places),
        standard_denied=_rate(standard, denied, standard, places),
        standard_approved_after_appeal=_rate(standard, overturned, appeal_base, places),
        extended_and_approved=_rate(cohort, extended_approved, extension_base, places),
        expedited_approved=_rate(expedited, approved, expedited, places),
        expedited_denied=_rate(expedited, denied, expedited, places),
        standard_decision_time=decision_time(standard, options),
        expedited_decision_time=decision_time(expedited, options),
        supplementary=supplementary,
        counts=counts,
    )
