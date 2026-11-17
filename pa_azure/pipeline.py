"""The scheduled job: load new files into SQL, compute the report, publish the totals.

Only aggregate figures leave the database. The published files contain the
plan's list of items and services, percentages and counts; request rows and
member tokens are never written to the public container.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Protocol

from metrics import (
    ITEMS,
    CsvValidationError,
    MetricsResult,
    PriorAuthRequest,
    ServiceItem,
    build_document,
    compute_metrics,
    decode_csv_bytes,
    document_csv,
    document_json,
    parse_csv_text,
)

from .blobs import AzureBlobStore, BlobStore
from .settings import Settings
from .sql import SqlRepository, UpsertCounts, connect

log = logging.getLogger(__name__)

# The upload page caps files at 10 MB. Anything far larger was put in the
# container by hand and is left alone rather than pulled into memory.
MAX_INGEST_BYTES = 50 * 1024 * 1024
REJECTED_PREFIX = "rejected/"
PUBLIC_CACHE_CONTROL = "public, max-age=300"


class Repository(Protocol):
    def item_codes(self) -> set[str]: ...
    def upsert_items(self, items: list[ServiceItem], source: str) -> UpsertCounts: ...
    def upsert_requests(self, requests: list[PriorAuthRequest], source: str) -> UpsertCounts: ...
    def fetch_items(self) -> list[ServiceItem]: ...
    def fetch_requests(self, year: int, tz_name: str) -> list[PriorAuthRequest]: ...
    def commit(self) -> None: ...
    def rollback(self) -> None: ...
    def close(self) -> None: ...


@dataclass
class FileResult:
    name: str
    status: str  # loaded, rejected, waiting or skipped
    kind: str | None = None
    rows: int = 0
    inserted: int = 0
    updated: int = 0
    detail: str = ""


@dataclass
class RunSummary:
    reporting_year: int | None
    generated_at: str
    requests_counted: int
    files: list[FileResult] = field(default_factory=list)
    published: list[str] = field(default_factory=list)
    note: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


def _metadata_value(text: str, limit: int = 512) -> str:
    """Blob metadata must be ASCII without line breaks."""
    cleaned = re.sub(r"[\r\n\t]+", " ", text).encode("ascii", "replace").decode("ascii")
    return cleaned[:limit]


def _archive(intake: BlobStore, settings: Settings, name: str, data: bytes, metadata: dict[str, str]) -> None:
    target = (REJECTED_PREFIX + name) if metadata.get("status") == "rejected" else name
    intake.write(settings.processed_container, target, data, "text/csv", metadata=metadata)
    intake.delete(settings.incoming_container, name)


def _reject(intake: BlobStore, settings: Settings, name: str, data: bytes, errors: list[str]) -> FileResult:
    summary = "; ".join(errors[:3])
    log.error("Rejected %s: %s", name, summary)
    _archive(intake, settings, name, data, {"status": "rejected", "error": _metadata_value(summary)})
    return FileResult(name, "rejected", detail=summary)


def ingest_incoming(repo: Repository, intake: BlobStore, settings: Settings) -> list[FileResult]:
    """Load every CSV waiting in the incoming container, then move it to processed.

    Each file is its own transaction. A file that fails validation is moved to
    ``processed/rejected/`` with the reason in its metadata. A file that fails
    for another reason, such as the database being unavailable, stays in
    ``incoming`` so the next run tries again.
    """
    results: list[FileResult] = []
    ready = []
    for name in intake.list_names(settings.incoming_container):
        if not name.lower().endswith(".csv"):
            results.append(FileResult(name, "skipped", detail="not a .csv file"))
            continue
        size = intake.size(settings.incoming_container, name)
        if size > MAX_INGEST_BYTES:
            log.error("Left %s in place: %d bytes is over the %d byte limit", name, size, MAX_INGEST_BYTES)
            results.append(FileResult(name, "skipped", detail=f"{size} bytes is over the limit"))
            continue
        data = intake.read(settings.incoming_container, name)
        try:
            parsed = parse_csv_text(decode_csv_bytes(data))
        except CsvValidationError as exc:
            results.append(_reject(intake, settings, name, data, exc.errors))
            continue
        ready.append((name, data, parsed))

    # Items first, so a newly listed service exists before requests that use it.
    ready.sort(key=lambda entry: (entry[2].kind != ITEMS, entry[0]))
    for name, data, parsed in ready:
        try:
            if parsed.kind == ITEMS:
                counts = repo.upsert_items(parsed.records, name)
            else:
                unknown = sorted({r.item_code for r in parsed.records} - repo.item_codes())
                if unknown:
                    raise CsvValidationError(
                        ["item codes not on the prior authorization list " + ", ".join(unknown[:20])]
                    )
                counts = repo.upsert_requests(parsed.records, name)
            repo.commit()
        except CsvValidationError as exc:
            repo.rollback()
            results.append(_reject(intake, settings, name, data, exc.errors))
            continue
        except Exception as exc:  # the file is fine; the load did not happen, so try again next run
            repo.rollback()
            log.exception("Could not load %s; it stays in %s", name, settings.incoming_container)
            results.append(FileResult(name, "waiting", parsed.kind, len(parsed.records), detail=type(exc).__name__))
            continue
        _archive(
            intake,
            settings,
            name,
            data,
            {"status": "loaded", "kind": parsed.kind, "rows": str(len(parsed.records))},
        )
        log.info("Loaded %s: %d %s rows (%d new, %d updated)", name, len(parsed.records), parsed.kind,
                 counts.inserted, counts.updated)
        results.append(
            FileResult(name, "loaded", parsed.kind, len(parsed.records), counts.inserted, counts.updated)
        )
    return results


def publish(public: BlobStore, settings: Settings, document: dict) -> list[str]:
    """Write metrics.json and metrics.csv, plus a copy under the reporting year for history."""
    year = document["reporting_year"]
    body_json = document_json(document).encode("utf-8")
    body_csv = document_csv(document).encode("utf-8")
    slug = re.sub(r"[^a-z0-9]+", "-", document["plan_name"].lower()).strip("-")
    download_name = f'attachment; filename="{slug}-{document["contract_number"]}-{year}-prior-auth-metrics.csv"'
    written = []
    for prefix in ("", f"{year}/"):
        public.write(settings.public_container, f"{prefix}metrics.json", body_json,
                     "application/json; charset=utf-8", cache_control=PUBLIC_CACHE_CONTROL)
        public.write(settings.public_container, f"{prefix}metrics.csv", body_csv, "text/csv; charset=utf-8",
                     cache_control=PUBLIC_CACHE_CONTROL, content_disposition=download_name)
        written += [f"{prefix}metrics.json", f"{prefix}metrics.csv"]
    return written


def _choose_report(
    repo: Repository, settings: Settings, items: list[ServiceItem], now: datetime
) -> MetricsResult | None:
    """Compute the report for the target year.

    With REPORTING_YEAR unset the target is last calendar year. Until that
    year's data is loaded (January through March, typically), the job keeps
    publishing the year before rather than replacing the page with an empty
    report.
    """
    target = settings.resolved_year(now)
    years = [target] if settings.reporting_year is not None else [target, target - 1]
    for year in years:
        result = compute_metrics(repo.fetch_requests(year, settings.timezone), items, settings.metric_options(year))
        if result.counts["requests"]:
            return result
        log.warning("No decided requests for %d yet", year)
    return None


def run(
    settings: Settings,
    *,
    repo_factory: Callable[[], Repository],
    public: BlobStore,
    intake: BlobStore,
    now: datetime | None = None,
) -> RunSummary:
    moment = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).replace(microsecond=0)
    repo = repo_factory()
    try:
        files = ingest_incoming(repo, intake, settings)
        items = repo.fetch_items()
        result = _choose_report(repo, settings, items, moment)
    finally:
        repo.close()

    stamp = moment.isoformat().replace("+00:00", "Z")
    if result is None:
        return RunSummary(None, stamp, 0, files, [], note="nothing published: no decided requests for the target years")
    document = build_document(result, settings.plan(), generated_at=moment, synthetic=settings.synthetic)
    published = publish(public, settings, document)
    return RunSummary(result.options.reporting_year, stamp, result.counts["requests"], files, published)


def run_from_environment(now: datetime | None = None) -> RunSummary:
    """Production wiring: app settings, managed identity, Azure SQL and two storage accounts."""
    from azure.identity import DefaultAzureCredential

    settings = Settings.from_env()
    credential = DefaultAzureCredential()

    def repo_factory() -> SqlRepository:
        connection = connect(
            settings.sql_server, settings.sql_database, credential=credential, driver=settings.odbc_driver
        )
        return SqlRepository(connection)

    return run(
        settings,
        repo_factory=repo_factory,
        public=AzureBlobStore.from_endpoint(settings.public_blob_endpoint, credential),
        intake=AzureBlobStore.from_endpoint(settings.intake_blob_endpoint, credential),
        now=now,
    )
