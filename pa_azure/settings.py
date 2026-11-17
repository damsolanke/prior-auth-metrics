"""Configuration for the scheduled job, read from Function App settings."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from metrics import MetricOptions, PlanInfo
from metrics.compute import DEFAULT_TIMEZONE

DEFAULT_ODBC_DRIVER = "ODBC Driver 18 for SQL Server"

REQUIRED = ("SQL_SERVER", "SQL_DATABASE", "PUBLIC_BLOB_ENDPOINT", "INTAKE_BLOB_ENDPOINT")


class ConfigError(RuntimeError):
    pass


def _flag(value: str | None, default: bool) -> bool:
    if value is None or not value.strip():
        return default
    return value.strip().lower() in {"1", "true", "yes", "y"}


@dataclass(frozen=True)
class Settings:
    sql_server: str
    sql_database: str
    public_blob_endpoint: str
    intake_blob_endpoint: str
    public_container: str = "public"
    incoming_container: str = "incoming"
    processed_container: str = "processed"
    plan_name: str = "Lone Star Senior Health"
    contract_number: str = "H9999"
    reporting_year: int | None = None
    timezone: str = DEFAULT_TIMEZONE
    synthetic: bool = True
    odbc_driver: str = DEFAULT_ODBC_DRIVER
    cohort: str = "received"
    outcome_basis: str = "final"
    appeal_denominator: str = "appealed"
    extension_denominator: str = "all_requests"

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        env = os.environ if env is None else env
        missing = [name for name in REQUIRED if not (env.get(name) or "").strip()]
        if missing:
            raise ConfigError("missing app settings " + ", ".join(missing))
        year_text = (env.get("REPORTING_YEAR") or "").strip()
        try:
            year = int(year_text) if year_text else None
        except ValueError:
            raise ConfigError(f"REPORTING_YEAR must be a year, got {year_text!r}") from None

        def get(name: str, default: str) -> str:
            return (env.get(name) or "").strip() or default

        return cls(
            sql_server=env["SQL_SERVER"].strip(),
            sql_database=env["SQL_DATABASE"].strip(),
            public_blob_endpoint=env["PUBLIC_BLOB_ENDPOINT"].strip(),
            intake_blob_endpoint=env["INTAKE_BLOB_ENDPOINT"].strip(),
            public_container=get("PUBLIC_CONTAINER", "public"),
            incoming_container=get("INCOMING_CONTAINER", "incoming"),
            processed_container=get("PROCESSED_CONTAINER", "processed"),
            plan_name=get("PLAN_NAME", "Lone Star Senior Health"),
            contract_number=get("CONTRACT_NUMBER", "H9999"),
            reporting_year=year,
            timezone=get("REPORT_TIMEZONE", DEFAULT_TIMEZONE),
            synthetic=_flag(env.get("DATA_IS_SYNTHETIC"), True),
            odbc_driver=get("SQL_ODBC_DRIVER", DEFAULT_ODBC_DRIVER),
            cohort=get("METRICS_COHORT", "received"),
            outcome_basis=get("METRICS_OUTCOME_BASIS", "final"),
            appeal_denominator=get("METRICS_APPEAL_DENOMINATOR", "appealed"),
            extension_denominator=get("METRICS_EXTENSION_DENOMINATOR", "all_requests"),
        )

    def resolved_year(self, now: datetime | None = None) -> int:
        """The configured year, or the calendar year before ``now`` in the plan's time zone."""
        if self.reporting_year is not None:
            return self.reporting_year
        moment = now or datetime.now(timezone.utc)
        return moment.astimezone(ZoneInfo(self.timezone)).year - 1

    def metric_options(self, year: int) -> MetricOptions:
        return MetricOptions(
            reporting_year=year,
            timezone=self.timezone,
            cohort=self.cohort,
            outcome_basis=self.outcome_basis,
            appeal_denominator=self.appeal_denominator,
            extension_denominator=self.extension_denominator,
        )

    def plan(self) -> PlanInfo:
        return PlanInfo(name=self.plan_name, contract_number=self.contract_number)
