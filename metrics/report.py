"""Turn a ``MetricsResult`` into the published JSON document and CSV file.

The JSON is what the public page renders. The CSV is the same content in a
long layout (one row per figure) for anyone who wants to load it into a
spreadsheet. Both carry counts next to percentages, which CMS recommends so
readers can see the scale behind each rate.
"""

from __future__ import annotations

import csv
import io
import json
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

from .compute import (
    AppealDenominator,
    Cohort,
    DecisionTime,
    ExtensionDenominator,
    MetricsResult,
    OutcomeBasis,
    Rate,
)
from .model import PlanInfo

SCHEMA_VERSION = "1.0"

REGULATION = {
    "citation": "42 CFR 422.122(c)",
    "rule": "CMS Interoperability and Prior Authorization Final Rule (CMS-0057-F)",
    "ecfr_url": "https://www.ecfr.gov/current/title-42/chapter-IV/subchapter-B/part-422/subpart-C/section-422.122",
    "fact_sheet_url": "https://www.cms.gov/newsroom/fact-sheets/cms-interoperability-prior-authorization-final-rule-cms-0057-f",
    "reporting_level": "Medicare Advantage contract",
    "excludes": "Drugs",
}

SYNTHETIC_NOTICE = (
    "{plan} is a fictional health plan and {contract} is not a real contract. "
    "Every figure here is computed from synthetic data generated for a course project. "
    "No real members, providers or claims are involved."
)

CSV_COLUMNS = (
    "contract_number",
    "plan_name",
    "reporting_year",
    "item",
    "measure",
    "value",
    "unit",
    "numerator",
    "denominator",
)


def _number(value: Decimal | None) -> float | None:
    return None if value is None else float(value)


def _cohort_text(result: MetricsResult) -> str:
    year = result.options.reporting_year
    zone = result.options.timezone
    if result.options.cohort is Cohort.RECEIVED:
        return f"Requests the plan received from January 1 through December 31, {year} ({zone} time)."
    return f"Requests the plan decided from January 1 through December 31, {year} ({zone} time)."


def _definitions(result: MetricsResult) -> dict[str, str]:
    final = result.options.outcome_basis is OutcomeBasis.FINAL
    approved_rule = (
        "approved at the initial determination or later on appeal" if final else "approved at the initial determination"
    )
    denied_rule = (
        "denied at the initial determination and not overturned on appeal"
        if final
        else "denied at the initial determination, including any later overturned on appeal"
    )
    appeal_base = {
        AppealDenominator.APPEALED: "standard requests whose appeal has been decided",
        AppealDenominator.DENIED: "standard requests denied at the initial determination",
        AppealDenominator.ALL: "all standard requests with a determination",
    }[result.options.appeal_denominator]
    extension_base = {
        ExtensionDenominator.ALL_REQUESTS: "all requests with a determination, standard and expedited",
        ExtensionDenominator.EXTENDED: "all requests whose review timeframe was extended",
    }[result.options.extension_denominator]
    time_rule = (
        "Calendar time from when the plan received the request to its initial determination, "
        "across {kind} requests with a determination. Days are hours divided by 24."
    )
    return {
        "standard_approved": f"Standard requests {approved_rule}, divided by all standard requests with a determination.",
        "standard_denied": f"Standard requests {denied_rule}, divided by all standard requests with a determination.",
        "standard_approved_after_appeal": (
            f"Standard requests denied, appealed and approved on appeal (any appeal level), divided by {appeal_base}."
        ),
        "extended_and_approved": (
            "Requests whose review timeframe was extended and that were approved at the initial determination, "
            f"divided by {extension_base}."
        ),
        "expedited_approved": f"Expedited requests {approved_rule}, divided by all expedited requests with a determination.",
        "expedited_denied": f"Expedited requests {denied_rule}, divided by all expedited requests with a determination.",
        "standard_decision_time": time_rule.format(kind="standard"),
        "expedited_decision_time": time_rule.format(kind="expedited"),
    }


def _rate_entry(item: int | None, label: str, rate: Rate, definition: str, base_label: str) -> dict:
    entry = {
        "label": label,
        "percent": _number(rate.percent),
        "numerator": rate.numerator,
        "denominator": rate.denominator,
        "denominator_label": base_label,
        "definition": definition,
    }
    if item is not None:
        entry = {"item": item, "citation": f"42 CFR 422.122(c)({item})", **entry}
    return entry


def _time_entry(item: int, label: str, value: DecisionTime, definition: str) -> dict:
    return {
        "item": item,
        "citation": f"42 CFR 422.122(c)({item})",
        "label": label,
        "count": value.count,
        "mean_hours": _number(value.mean_hours),
        "median_hours": _number(value.median_hours),
        "mean_days": _number(value.mean_days),
        "median_days": _number(value.median_days),
        "definition": definition,
    }


def _notes(result: MetricsResult) -> list[str]:
    counts = result.counts
    year = result.options.reporting_year
    notes = []
    if counts.get("pending_excluded"):
        notes.append(
            f"{counts['pending_excluded']:,} requests received in {year} had no determination when this report "
            "was generated and are left out of every measure."
        )
    if counts.get("appeals_open"):
        notes.append(
            f"{counts['appeals_open']:,} appeals were still open when this report was generated. They do not "
            "count as approved after appeal and are left out of the appeal denominator."
        )
    if counts.get("drug_excluded"):
        notes.append(f"{counts['drug_excluded']:,} requests for drugs were left out, as the rule requires.")
    notes.append("Appeal outcomes are counted as of the date this report was generated.")
    return notes


def build_document(
    result: MetricsResult, plan: PlanInfo, generated_at: datetime | None = None, synthetic: bool = True
) -> dict:
    """The published JSON document. ``synthetic`` adds the fictional-plan notice."""
    generated = (generated_at or datetime.now(timezone.utc)).astimezone(timezone.utc)
    defs = _definitions(result)
    options = result.options
    return {
        "schema_version": SCHEMA_VERSION,
        "plan_name": plan.name,
        "contract_number": plan.contract_number,
        "organization_type": plan.organization_type,
        "reporting_year": options.reporting_year,
        "reporting_period": {
            "start": result.period_start.date().isoformat(),
            "end": date(options.reporting_year, 12, 31).isoformat(),
            "timezone": options.timezone,
        },
        "generated_at": generated.replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "regulation": REGULATION,
        "data_notice": SYNTHETIC_NOTICE.format(plan=plan.name, contract=plan.contract_number) if synthetic else None,
        "method": {
            "cohort": options.cohort.value,
            "cohort_description": _cohort_text(result),
            "outcome_basis": options.outcome_basis.value,
            "appeal_denominator": options.appeal_denominator.value,
            "extension_denominator": options.extension_denominator.value,
            "rounding": (
                f"Percentages are rounded half up to {options.percent_places} decimal place(s). "
                f"Hours are rounded to {options.hours_places} and days to {options.days_places}."
            ),
            "counting": (
                "Each prior authorization request counts once, including follow-on requests within one episode of "
                "care. Drugs are excluded. Response times are calendar time, not business hours."
            ),
        },
        "counts": dict(result.counts),
        "items_requiring_prior_authorization": [
            {
                "item_code": item.item_code,
                "code_system": item.code_system,
                "description": item.item_name,
                "category": item.category,
                "effective_from": item.effective_from.isoformat(),
                "effective_to": item.effective_to.isoformat() if item.effective_to else None,
            }
            for item in result.items
        ],
        "metrics": {
            "standard_approved": _rate_entry(
                2, "Standard requests approved", result.standard_approved, defs["standard_approved"],
                "standard requests",
            ),
            "standard_denied": _rate_entry(
                3, "Standard requests denied", result.standard_denied, defs["standard_denied"], "standard requests"
            ),
            "standard_approved_after_appeal": _rate_entry(
                4,
                "Standard requests approved after appeal",
                result.standard_approved_after_appeal,
                defs["standard_approved_after_appeal"],
                {
                    AppealDenominator.APPEALED: "decided appeals of standard requests",
                    AppealDenominator.DENIED: "denied standard requests",
                    AppealDenominator.ALL: "standard requests",
                }[options.appeal_denominator],
            ),
            "extended_and_approved": _rate_entry(
                5,
                "Requests approved after the review timeframe was extended",
                result.extended_and_approved,
                defs["extended_and_approved"],
                "requests" if options.extension_denominator is ExtensionDenominator.ALL_REQUESTS else "extended requests",
            ),
            "expedited_approved": _rate_entry(
                6, "Expedited requests approved", result.expedited_approved, defs["expedited_approved"],
                "expedited requests",
            ),
            "expedited_denied": _rate_entry(
                7, "Expedited requests denied", result.expedited_denied, defs["expedited_denied"], "expedited requests"
            ),
            "standard_decision_time": _time_entry(
                8, "Time to a decision for standard requests", result.standard_decision_time,
                defs["standard_decision_time"],
            ),
            "expedited_decision_time": _time_entry(
                9, "Time to a decision for expedited requests", result.expedited_decision_time,
                defs["expedited_decision_time"],
            ),
        },
        "supplementary": {
            "standard_extended_and_approved": _rate_entry(
                None,
                "Standard requests approved after an extension",
                result.supplementary["standard_extended_and_approved"],
                "Standard requests whose review timeframe was extended and that were approved at the initial "
                "determination, divided by all standard requests with a determination.",
                "standard requests",
            ),
            "expedited_extended_and_approved": _rate_entry(
                None,
                "Expedited requests approved after an extension",
                result.supplementary["expedited_extended_and_approved"],
                "Expedited requests whose review timeframe was extended and that were approved at the initial "
                "determination, divided by all expedited requests with a determination.",
                "expedited requests",
            ),
            "standard_denied_after_appeal": _rate_entry(
                None,
                "Standard requests still denied after appeal",
                result.supplementary["standard_denied_after_appeal"],
                "Standard requests whose denial was upheld on appeal, divided by standard requests whose appeal "
                "has been decided.",
                "decided appeals of standard requests",
            ),
            "expedited_approved_after_appeal": _rate_entry(
                None,
                "Expedited requests approved after appeal",
                result.supplementary["expedited_approved_after_appeal"],
                "Expedited requests denied, appealed and approved on appeal, divided by expedited requests whose "
                "appeal has been decided.",
                "decided appeals of expedited requests",
            ),
        },
        "data_quality_notes": _notes(result),
    }


def document_json(document: dict) -> str:
    return json.dumps(document, indent=2, ensure_ascii=False) + "\n"


def csv_rows(document: dict) -> list[list[str]]:
    """Long layout. Item 1 contributes one row per listed item or service."""
    base = [document["contract_number"], document["plan_name"], str(document["reporting_year"])]

    def fmt(value) -> str:
        return "" if value is None else str(value)

    rows = []
    for entry in document["items_requiring_prior_authorization"]:
        label = f"{entry['code_system']} {entry['item_code']} {entry['description']} ({entry['category']})"
        rows.append(base + ["1", "item_or_service_requiring_prior_authorization", label, "", "", ""])
    for key, entry in document["metrics"].items():
        item = str(entry["item"])
        if "percent" in entry:
            rows.append(base + [item, key, fmt(entry["percent"]), "percent", fmt(entry["numerator"]), fmt(entry["denominator"])])
        else:
            for stat in ("mean", "median"):
                for unit in ("hours", "days"):
                    rows.append(base + [item, f"{key}_{stat}", fmt(entry[f"{stat}_{unit}"]), unit, "", fmt(entry["count"])])
    for key, entry in document["supplementary"].items():
        rows.append(base + ["", key, fmt(entry["percent"]), "percent", fmt(entry["numerator"]), fmt(entry["denominator"])])
    return rows


def document_csv(document: dict) -> str:
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(CSV_COLUMNS)
    writer.writerows(csv_rows(document))
    return buffer.getvalue()


def write_outputs(document: dict, out_dir: str | Path) -> tuple[Path, Path]:
    target = Path(out_dir)
    target.mkdir(parents=True, exist_ok=True)
    json_path = target / "metrics.json"
    csv_path = target / "metrics.csv"
    json_path.write_text(document_json(document), encoding="utf-8")
    csv_path.write_text(document_csv(document), encoding="utf-8", newline="")
    return json_path, csv_path
