from datetime import datetime, timezone
from decimal import Decimal

import pytest

from metrics import (
    AppealDenominator,
    Cohort,
    ExtensionDenominator,
    MetricOptions,
    OutcomeBasis,
    compute_metrics,
    percent,
)
from tests.conftest import make_request

UTC = timezone.utc


def options(**overrides) -> MetricOptions:
    return MetricOptions(reporting_year=2025, **overrides)


def appeal_mix():
    """Ten standard requests: six approved, four denied; three denials appealed, two overturned."""
    approved = [make_request(f"A{i}") for i in range(6)]
    overturned = [
        make_request(f"O{i}", decision="denied", appealed=True, appeal_outcome="approved") for i in range(2)
    ]
    upheld = [make_request("U1", decision="denied", appealed=True, appeal_outcome="upheld")]
    unappealed = [make_request("D1", decision="denied")]
    return approved + overturned + upheld + unappealed


class TestNormalData:
    def test_standard_and_expedited_rates(self, items):
        requests = [
            *[make_request(f"S{i}") for i in range(8)],
            *[make_request(f"SD{i}", decision="denied") for i in range(2)],
            *[make_request(f"E{i}", request_type="expedited", hours=10) for i in range(3)],
            make_request("ED1", request_type="expedited", decision="denied", hours=30),
        ]
        result = compute_metrics(requests, items, options())

        assert (result.standard_approved.numerator, result.standard_approved.denominator) == (8, 10)
        assert result.standard_approved.percent == Decimal("80.0")
        assert result.standard_denied.percent == Decimal("20.0")
        assert result.expedited_approved.percent == Decimal("75.0")
        assert result.expedited_denied.percent == Decimal("25.0")
        assert result.counts["requests"] == 14

    def test_item_one_lists_items_in_force_during_the_year_without_drugs(self, items):
        result = compute_metrics([], items, options())
        codes = [i.item_code for i in result.items]
        assert "93798" in codes, "removed mid-year but still required prior authorization in 2025"
        assert "99999" not in codes, "retired before the year began"
        assert "J1234" not in codes, "drugs are excluded"
        assert len(codes) == 3


class TestAppeals:
    def test_final_outcome_counts_overturned_denials_as_approved(self, items):
        result = compute_metrics(appeal_mix(), items, options())
        assert result.standard_approved.percent == Decimal("80.0")
        assert result.standard_denied.percent == Decimal("20.0")

    def test_initial_outcome_counts_only_the_first_determination(self, items):
        result = compute_metrics(appeal_mix(), items, options(outcome_basis=OutcomeBasis.INITIAL))
        assert result.standard_approved.percent == Decimal("60.0")
        assert result.standard_denied.percent == Decimal("40.0")

    @pytest.mark.parametrize(
        ("denominator", "expected", "base"),
        [
            (AppealDenominator.APPEALED, Decimal("66.7"), 3),
            (AppealDenominator.DENIED, Decimal("50.0"), 4),
            (AppealDenominator.ALL, Decimal("20.0"), 10),
        ],
    )
    def test_approved_after_appeal_denominators(self, items, denominator, expected, base):
        result = compute_metrics(appeal_mix(), items, options(appeal_denominator=denominator))
        assert result.standard_approved_after_appeal.numerator == 2
        assert result.standard_approved_after_appeal.denominator == base
        assert result.standard_approved_after_appeal.percent == expected

    def test_open_appeal_is_not_approved_and_not_in_the_appeal_denominator(self, items):
        requests = appeal_mix() + [make_request("P1", decision="denied", appealed=True, appeal_outcome=None)]
        result = compute_metrics(requests, items, options())
        assert result.standard_approved_after_appeal.denominator == 3
        assert result.counts["appeals_open"] == 1
        assert result.standard_denied.numerator == 3, "an open appeal leaves the request denied for now"

    def test_supplementary_appeal_breakouts(self, items):
        expedited = [
            make_request("X1", request_type="expedited", decision="denied", appealed=True, appeal_outcome="approved"),
            make_request("X2", request_type="expedited", decision="denied", appealed=True, appeal_outcome="upheld"),
        ]
        result = compute_metrics(appeal_mix() + expedited, items, options())
        assert result.supplementary["standard_denied_after_appeal"].percent == Decimal("33.3")
        assert result.supplementary["expedited_approved_after_appeal"].percent == Decimal("50.0")


class TestExtensions:
    def requests(self):
        return [
            make_request("X1", extended=True, hours=400),
            make_request("X2", extended=True, decision="denied", hours=400),
            make_request("X3", extended=True, decision="denied", hours=400, appealed=True, appeal_outcome="approved"),
            *[make_request(f"N{i}") for i in range(6)],
            make_request("E1", request_type="expedited", extended=True, hours=200),
        ]

    def test_default_denominator_is_all_requests_of_both_types(self, items):
        result = compute_metrics(self.requests(), items, options())
        rate = result.extended_and_approved
        assert (rate.numerator, rate.denominator) == (2, 10)
        assert rate.percent == Decimal("20.0")

    def test_extended_requests_denominator(self, items):
        result = compute_metrics(self.requests(), items, options(extension_denominator=ExtensionDenominator.EXTENDED))
        rate = result.extended_and_approved
        assert (rate.numerator, rate.denominator) == (2, 4)
        assert rate.percent == Decimal("50.0")

    def test_approval_on_appeal_does_not_count_as_extended_and_approved(self, items):
        result = compute_metrics(self.requests(), items, options())
        assert result.supplementary["standard_extended_and_approved"].numerator == 1
        assert result.supplementary["expedited_extended_and_approved"].numerator == 1


class TestEmptyAndOneSided:
    def test_empty_input(self, items):
        result = compute_metrics([], items, options())
        for rate in (result.standard_approved, result.standard_denied, result.standard_approved_after_appeal,
                     result.extended_and_approved, result.expedited_approved, result.expedited_denied):
            assert rate.denominator == 0
            assert rate.percent is None
        assert result.standard_decision_time.count == 0
        assert result.standard_decision_time.mean_hours is None
        assert result.expedited_decision_time.median_days is None

    def test_all_expedited(self, items):
        requests = [make_request(f"E{i}", request_type="expedited", hours=h) for i, h in enumerate((6, 12, 48))]
        result = compute_metrics(requests, items, options())
        assert result.standard_approved.percent is None
        assert result.standard_decision_time.count == 0
        assert result.expedited_approved.percent == Decimal("100.0")
        assert result.expedited_decision_time.median_hours == Decimal("12.0")
        assert result.extended_and_approved.percent == Decimal("0.0")


class TestDecisionTimes:
    def test_mean_and_median_in_hours_and_days(self, items):
        requests = [make_request(f"S{i}", hours=h) for i, h in enumerate((1, 2, 4))]
        time = compute_metrics(requests, items, options()).standard_decision_time
        assert time.count == 3
        assert time.mean_hours == Decimal("2.3")
        assert time.median_hours == Decimal("2.0")
        assert time.mean_days == Decimal("0.10")
        assert time.median_days == Decimal("0.08")

    def test_even_count_median_is_mean_of_middle_pair(self, items):
        requests = [make_request(f"S{i}", hours=h) for i, h in enumerate((1, 3, 10, 50))]
        assert compute_metrics(requests, items, options()).standard_decision_time.median_hours == Decimal("6.5")

    def test_days_are_rounded_from_unrounded_hours(self, items):
        # 24.13 h is 1.0054 days, so 1.01; going through the rounded 24.1 h would give 1.00.
        requests = [make_request("S1", hours=24.13)]
        time = compute_metrics(requests, items, options()).standard_decision_time
        assert time.mean_hours == Decimal("24.1")
        assert time.mean_days == Decimal("1.01")


class TestRounding:
    @pytest.mark.parametrize(
        ("numerator", "denominator", "places", "expected"),
        [
            (1, 8, 0, Decimal("13")),  # 12.5 rounds half up; round() would give 12
            (1, 16, 1, Decimal("6.3")),  # 6.25 rounds half up; round() would give 6.2
            (1, 3, 1, Decimal("33.3")),
            (2, 3, 1, Decimal("66.7")),
            (7, 20, 1, Decimal("35.0")),
            (0, 5, 1, Decimal("0.0")),
            (5, 5, 1, Decimal("100.0")),
            (1, 2000, 2, Decimal("0.05")),
        ],
    )
    def test_percent_rounds_half_up(self, numerator, denominator, places, expected):
        assert percent(numerator, denominator, places) == expected

    def test_empty_denominator_is_none(self):
        assert percent(0, 0) is None

    def test_negative_counts_rejected(self):
        with pytest.raises(ValueError):
            percent(-1, 3)

    def test_complementary_rates_from_one_third(self, items):
        requests = [make_request("A1"), make_request("D1", decision="denied"), make_request("D2", decision="denied")]
        result = compute_metrics(requests, items, options())
        assert result.standard_approved.percent + result.standard_denied.percent == Decimal("100.0")


class TestCohortAndExclusions:
    def test_received_cohort_uses_plan_time_zone(self, items):
        new_years_eve_local = datetime(2026, 1, 1, 3, 0, tzinfo=UTC)  # 9 PM Dec 31 in Chicago
        new_years_day_utc = datetime(2025, 1, 1, 3, 0, tzinfo=UTC)  # 9 PM Dec 31, 2024 in Chicago
        requests = [
            make_request("IN", submitted_at=new_years_eve_local),
            make_request("OUT", submitted_at=new_years_day_utc),
        ]
        chicago = compute_metrics(requests, items, options())
        assert chicago.counts["requests"] == 1
        assert chicago.counts["outside_period"] == 1
        utc = compute_metrics(requests, items, options(timezone="UTC"))
        assert utc.counts["requests"] == 1
        assert utc.standard_approved.numerator == 1

    def test_decided_cohort(self, items):
        late_december = datetime(2024, 12, 30, 15, 0, tzinfo=UTC)
        requests = [make_request("CARRY", submitted_at=late_december, hours=72), make_request("NORMAL")]
        assert compute_metrics(requests, items, options()).counts["requests"] == 1
        assert compute_metrics(requests, items, options(cohort=Cohort.DECIDED)).counts["requests"] == 2

    def test_pending_requests_are_excluded_and_counted(self, items):
        requests = [make_request("DONE"), make_request("WAITING", hours=None)]
        result = compute_metrics(requests, items, options())
        assert result.counts["pending_excluded"] == 1
        assert result.standard_approved.denominator == 1

    def test_drug_requests_are_excluded(self, items):
        requests = [make_request("MRI"), make_request("DRUG", category="Part B drug", decision="denied")]
        result = compute_metrics(requests, items, options())
        assert result.counts["drug_excluded"] == 1
        assert result.standard_approved.percent == Decimal("100.0")

    def test_options_accept_strings_and_validate(self):
        opts = MetricOptions(reporting_year=2025, cohort="decided", appeal_denominator="all")
        assert opts.cohort is Cohort.DECIDED
        assert opts.appeal_denominator is AppealDenominator.ALL
        with pytest.raises(ValueError):
            MetricOptions(reporting_year=2025, cohort="sometime")
        with pytest.raises(Exception):
            MetricOptions(reporting_year=2025, timezone="Mars/Olympus_Mons")
