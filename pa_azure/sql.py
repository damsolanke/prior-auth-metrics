"""Azure SQL Database access with a Microsoft Entra token. No passwords anywhere.

The token comes from ``azure.identity.DefaultAzureCredential``: the Function
App's managed identity in Azure, and the developer's ``az login`` session on a
laptop. pyodbc hands it to ODBC Driver 18 through the pre-connect attribute
``SQL_COPT_SS_ACCESS_TOKEN`` (1256).
"""

from __future__ import annotations

import logging
import re
import struct
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from metrics import PriorAuthRequest, ServiceItem

from .settings import DEFAULT_ODBC_DRIVER

log = logging.getLogger(__name__)

SQL_COPT_SS_ACCESS_TOKEN = 1256
SQL_TOKEN_SCOPE = "https://database.windows.net/.default"

# Error numbers worth a retry. 40613 is what a paused serverless database
# returns while it resumes, which is the normal case for the free offer after
# 15 idle minutes.
TRANSIENT_CODES = (
    "40613", "40501", "40197", "40540", "40143", "49918", "49919", "49920",
    "4221", "10928", "10929", "10053", "10054", "10060", "233", "64",
    "HYT00", "HYT01", "08S01", "08001",
)
_TRANSIENT_PATTERN = re.compile(r"(?<![0-9A-Z])(" + "|".join(TRANSIENT_CODES) + r")(?![0-9])")
_GO_LINE = re.compile(r"^\s*GO\s*(?:--.*)?$", re.IGNORECASE | re.MULTILINE)


@dataclass(frozen=True)
class UpsertCounts:
    inserted: int
    updated: int

    @property
    def total(self) -> int:
        return self.inserted + self.updated


def build_connection_string(server: str, database: str, driver: str = DEFAULT_ODBC_DRIVER) -> str:
    host = server if server.startswith("tcp:") else f"tcp:{server}"
    if "," not in host:
        host += ",1433"
    return (
        f"Driver={{{driver}}};Server={host};Database={database};"
        "Encrypt=yes;TrustServerCertificate=no;"
    )


def access_token_struct(token: str) -> bytes:
    """The layout ODBC expects for SQL_COPT_SS_ACCESS_TOKEN: a 4-byte length, then UTF-16-LE bytes."""
    encoded = token.encode("utf-16-le")
    return struct.pack(f"<I{len(encoded)}s", len(encoded), encoded)


def is_transient(error: BaseException) -> bool:
    text = " ".join(str(part) for part in getattr(error, "args", ()) or (error,))
    return bool(_TRANSIENT_PATTERN.search(text))


def connect(
    server: str,
    database: str,
    *,
    credential: Any = None,
    driver: str = DEFAULT_ODBC_DRIVER,
    attempts: int = 6,
    wait_seconds: float = 10.0,
    sleep: Callable[[float], None] = time.sleep,
    pyodbc_module: Any = None,
):
    """Open a connection, retrying while a paused database wakes up."""
    if pyodbc_module is None:
        import pyodbc as pyodbc_module  # imported here so tests and tools run without unixODBC
    if credential is None:
        from azure.identity import DefaultAzureCredential

        credential = DefaultAzureCredential()

    connection_string = build_connection_string(server, database, driver)
    for attempt in range(1, attempts + 1):
        token = credential.get_token(SQL_TOKEN_SCOPE).token
        try:
            return pyodbc_module.connect(
                connection_string,
                attrs_before={SQL_COPT_SS_ACCESS_TOKEN: access_token_struct(token)},
                timeout=30,
            )
        except pyodbc_module.Error as exc:
            if attempt == attempts or not is_transient(exc):
                raise
            delay = wait_seconds * attempt
            log.warning("SQL connection attempt %d of %d failed (%s); retrying in %.0f s", attempt, attempts, exc, delay)
            sleep(delay)
    raise RuntimeError("unreachable")


def split_batches(script: str) -> list[str]:
    """Split a T-SQL script on ``GO`` lines, the way sqlcmd does."""
    return [batch.strip() for batch in _GO_LINE.split(script) if batch.strip()]


def run_script(connection, script: str) -> None:
    cursor = connection.cursor()
    for batch in split_batches(script):
        cursor.execute(batch)
        while cursor.nextset():
            pass
    connection.commit()


def _utc_naive(moment: datetime | None) -> datetime | None:
    if moment is None:
        return None
    return moment.astimezone(timezone.utc).replace(tzinfo=None)


def _as_utc(moment: datetime | None) -> datetime | None:
    if moment is None:
        return None
    return moment.replace(tzinfo=timezone.utc) if moment.tzinfo is None else moment.astimezone(timezone.utc)


ITEM_STAGE = """
IF OBJECT_ID(N'tempdb..#items_stage') IS NOT NULL DROP TABLE #items_stage;
CREATE TABLE #items_stage
(
    item_code       varchar(20)   NOT NULL PRIMARY KEY,
    code_system     varchar(20)   NOT NULL,
    item_name       nvarchar(200) NOT NULL,
    category        nvarchar(100) NOT NULL,
    effective_from  date          NOT NULL,
    effective_to    date          NULL
);
"""

ITEM_INSERT = (
    "INSERT INTO #items_stage (item_code, code_system, item_name, category, effective_from, effective_to) "
    "VALUES (?, ?, ?, ?, ?, ?)"
)

ITEM_MERGE = """
SET NOCOUNT ON;
DECLARE @changes TABLE (change_type nvarchar(10) NOT NULL);
MERGE pa.items WITH (HOLDLOCK) AS target
USING #items_stage AS source
    ON target.item_code = source.item_code
WHEN MATCHED THEN UPDATE SET
    code_system = source.code_system,
    item_name = source.item_name,
    category = source.category,
    effective_from = source.effective_from,
    effective_to = source.effective_to,
    loaded_at = SYSUTCDATETIME()
WHEN NOT MATCHED BY TARGET THEN
    INSERT (item_code, code_system, item_name, category, effective_from, effective_to)
    VALUES (source.item_code, source.code_system, source.item_name, source.category,
            source.effective_from, source.effective_to)
OUTPUT $action INTO @changes;
SELECT
    COALESCE(SUM(CASE WHEN change_type = N'INSERT' THEN 1 ELSE 0 END), 0) AS inserted,
    COALESCE(SUM(CASE WHEN change_type = N'UPDATE' THEN 1 ELSE 0 END), 0) AS updated
FROM @changes;
"""

REQUEST_STAGE = """
IF OBJECT_ID(N'tempdb..#requests_stage') IS NOT NULL DROP TABLE #requests_stage;
CREATE TABLE #requests_stage
(
    request_id        varchar(40)  NOT NULL PRIMARY KEY,
    item_code         varchar(20)  NOT NULL,
    request_type      varchar(10)  NOT NULL,
    submitted_at      datetime2(0) NOT NULL,
    decided_at        datetime2(0) NULL,
    initial_decision  varchar(10)  NULL,
    extended          bit          NOT NULL,
    appealed          bit          NOT NULL,
    appeal_outcome    varchar(10)  NULL,
    member_id         varchar(40)  NULL
);
"""

REQUEST_INSERT = (
    "INSERT INTO #requests_stage (request_id, item_code, request_type, submitted_at, decided_at, "
    "initial_decision, extended, appealed, appeal_outcome, member_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
)

REQUEST_MERGE = """
SET NOCOUNT ON;
DECLARE @source_file nvarchar(400) = ?;
DECLARE @changes TABLE (change_type nvarchar(10) NOT NULL);
MERGE pa.requests WITH (HOLDLOCK) AS target
USING #requests_stage AS source
    ON target.request_id = source.request_id
WHEN MATCHED THEN UPDATE SET
    item_code = source.item_code,
    request_type = source.request_type,
    submitted_at = source.submitted_at,
    decided_at = source.decided_at,
    initial_decision = source.initial_decision,
    extended = source.extended,
    appealed = source.appealed,
    appeal_outcome = source.appeal_outcome,
    member_id = source.member_id,
    source_file = @source_file,
    loaded_at = SYSUTCDATETIME()
WHEN NOT MATCHED BY TARGET THEN
    INSERT (request_id, item_code, request_type, submitted_at, decided_at, initial_decision,
            extended, appealed, appeal_outcome, member_id, source_file)
    VALUES (source.request_id, source.item_code, source.request_type, source.submitted_at,
            source.decided_at, source.initial_decision, source.extended, source.appealed,
            source.appeal_outcome, source.member_id, @source_file)
OUTPUT $action INTO @changes;
SELECT
    COALESCE(SUM(CASE WHEN change_type = N'INSERT' THEN 1 ELSE 0 END), 0) AS inserted,
    COALESCE(SUM(CASE WHEN change_type = N'UPDATE' THEN 1 ELSE 0 END), 0) AS updated
FROM @changes;
"""

SELECT_ITEMS = (
    "SELECT item_code, code_system, item_name, category, effective_from, effective_to FROM pa.items"
)

# Only the columns the calculation needs. member_id stays in the database.
SELECT_REQUESTS = """
SELECT r.request_id, r.item_code, i.item_name, i.category, r.request_type,
       r.submitted_at, r.decided_at, r.initial_decision, r.extended, r.appealed, r.appeal_outcome
FROM pa.requests AS r
JOIN pa.items AS i ON i.item_code = r.item_code
WHERE (r.submitted_at >= ? AND r.submitted_at < ?)
   OR (r.decided_at >= ? AND r.decided_at < ?)
"""

BATCH_SIZE = 5_000


def _chunks(rows: Sequence[tuple], size: int) -> Iterable[Sequence[tuple]]:
    for start in range(0, len(rows), size):
        yield rows[start : start + size]


def _stage_and_merge(connection, stage_sql: str, insert_sql: str, merge_sql: str, rows: list[tuple],
                     input_sizes: list[tuple] | None, merge_params: tuple = ()) -> UpsertCounts:
    stage = connection.cursor()
    stage.execute(stage_sql)
    stage.fast_executemany = True
    if input_sizes:
        stage.setinputsizes(input_sizes)
    for chunk in _chunks(rows, BATCH_SIZE):
        stage.executemany(insert_sql, list(chunk))
    stage.close()

    # The temp table lives for the session, so a fresh cursor on the same
    # connection sees it without inheriting the bulk-insert parameter types.
    merge = connection.cursor()
    merge.execute(merge_sql, *merge_params)
    while merge.description is None and merge.nextset():
        pass
    inserted, updated = merge.fetchone()
    while merge.nextset():
        pass
    merge.close()
    return UpsertCounts(int(inserted), int(updated))


def _input_sizes(pyodbc_module, spec: list[tuple[str, int]]) -> list[tuple] | None:
    """Explicit parameter types keep fast_executemany from guessing a column's type from a NULL first row."""
    if pyodbc_module is None:
        return None
    kinds = {
        "varchar": pyodbc_module.SQL_VARCHAR,
        "nvarchar": pyodbc_module.SQL_WVARCHAR,
        "datetime2": pyodbc_module.SQL_TYPE_TIMESTAMP,
        "date": pyodbc_module.SQL_TYPE_DATE,
        "bit": pyodbc_module.SQL_BIT,
    }
    return [(kinds[kind], size, 0) for kind, size in spec]


class SqlRepository:
    """Reads and writes the ``pa`` schema over one pyodbc connection."""

    def __init__(self, connection, pyodbc_module: Any = None):
        self.connection = connection
        if pyodbc_module is None:
            try:
                import pyodbc as pyodbc_module
            except ImportError:
                pyodbc_module = None
        self._pyodbc = pyodbc_module

    def item_codes(self) -> set[str]:
        cursor = self.connection.cursor()
        cursor.execute("SELECT item_code FROM pa.items")
        return {row[0] for row in cursor.fetchall()}

    def upsert_items(self, items: Iterable[ServiceItem], source: str) -> UpsertCounts:
        rows = [
            (i.item_code, i.code_system, i.item_name, i.category, i.effective_from, i.effective_to)
            for i in items
        ]
        if not rows:
            return UpsertCounts(0, 0)
        sizes = _input_sizes(
            self._pyodbc,
            [("varchar", 20), ("varchar", 20), ("nvarchar", 200), ("nvarchar", 100), ("date", 10), ("date", 10)],
        )
        return _stage_and_merge(self.connection, ITEM_STAGE, ITEM_INSERT, ITEM_MERGE, rows, sizes)

    def upsert_requests(self, requests: Iterable[PriorAuthRequest], source: str) -> UpsertCounts:
        rows = [
            (
                r.request_id,
                r.item_code,
                r.request_type,
                _utc_naive(r.submitted_at),
                _utc_naive(r.decided_at),
                r.initial_decision,
                r.extended,
                r.appealed,
                r.appeal_outcome,
                r.member_id or None,
            )
            for r in requests
        ]
        if not rows:
            return UpsertCounts(0, 0)
        sizes = _input_sizes(
            self._pyodbc,
            [
                ("varchar", 40), ("varchar", 20), ("varchar", 10), ("datetime2", 19), ("datetime2", 19),
                ("varchar", 10), ("bit", 1), ("bit", 1), ("varchar", 10), ("varchar", 40),
            ],
        )
        return _stage_and_merge(
            self.connection, REQUEST_STAGE, REQUEST_INSERT, REQUEST_MERGE, rows, sizes, (source[:400],)
        )

    def fetch_items(self) -> list[ServiceItem]:
        cursor = self.connection.cursor()
        cursor.execute(SELECT_ITEMS)
        items = []
        for code, system, name, category, start, end in cursor.fetchall():
            items.append(ServiceItem(code, system, name, category, _as_date(start), _as_date(end)))
        return items

    def fetch_requests(self, year: int, tz_name: str) -> list[PriorAuthRequest]:
        """Requests received or decided near ``year``; the metrics package does the exact filtering."""
        tz = ZoneInfo(tz_name)
        start = datetime(year, 1, 1, tzinfo=tz) - timedelta(days=1)
        end = datetime(year + 1, 1, 1, tzinfo=tz) + timedelta(days=1)
        window = (_utc_naive(start), _utc_naive(end))
        cursor = self.connection.cursor()
        cursor.execute(SELECT_REQUESTS, *window, *window)
        return [
            PriorAuthRequest(
                request_id=row[0],
                item_code=row[1],
                item_name=row[2],
                category=row[3],
                request_type=row[4],
                submitted_at=_as_utc(row[5]),
                decided_at=_as_utc(row[6]),
                initial_decision=row[7],
                extended=bool(row[8]),
                appealed=bool(row[9]),
                appeal_outcome=row[10],
            )
            for row in cursor.fetchall()
        ]

    def commit(self) -> None:
        self.connection.commit()

    def rollback(self) -> None:
        self.connection.rollback()

    def close(self) -> None:
        self.connection.close()


def _as_date(value) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value))
