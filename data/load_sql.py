"""Load the prior authorization list and requests into Azure SQL Database.

Signs in with ``DefaultAzureCredential`` (your ``az login`` session on a
laptop), passes the Entra access token to pyodbc, and bulk-inserts with
``fast_executemany`` into a session temp table that is then merged into the
real table, so rerunning the load updates rows instead of duplicating them.
There is no password anywhere.

Typical first run, as the server's Entra admin:

    python data/load_sql.py --server sql-lsshpa-xxxxxx.database.windows.net \\
        --database sqldb-pa-metrics --schema \\
        --items data/items_requiring_pa.csv \\
        --requests data/generated/pa_requests_2025.csv \\
        --grant-identity func-lsshpa-xxxxxx

Requires ODBC Driver 18 for SQL Server on the machine running it.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from metrics import CsvValidationError, read_items, read_requests  # noqa: E402
from pa_azure.settings import DEFAULT_ODBC_DRIVER  # noqa: E402
from pa_azure.sql import SqlRepository, connect, run_script  # noqa: E402

SCHEMA_FILE = ROOT / "sql" / "schema.sql"
GRANT_FILE = ROOT / "sql" / "grant_function_identity.sql"


def grant_script(identity_name: str) -> str:
    if not identity_name or any(ch in identity_name for ch in "[]\r\n"):
        raise ValueError(f"not a valid Function App name: {identity_name!r}")
    escaped = identity_name.replace("'", "''")
    return GRANT_FILE.read_text(encoding="utf-8").replace("$(FunctionAppName)", escaped)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--server", required=True, help="logical server host name, e.g. sql-x.database.windows.net")
    parser.add_argument("--database", required=True)
    parser.add_argument("--driver", default=DEFAULT_ODBC_DRIVER)
    parser.add_argument("--schema", action="store_true", help="create or update the tables first (sql/schema.sql)")
    parser.add_argument("--items", type=Path, help="prior authorization list CSV")
    parser.add_argument("--requests", type=Path, help="requests CSV")
    parser.add_argument("--grant-identity", metavar="FUNCTION_APP_NAME",
                        help="give the Function App's managed identity db_datareader and db_datawriter")
    args = parser.parse_args(argv)

    if not (args.schema or args.items or args.requests or args.grant_identity):
        parser.error("nothing to do: pass --schema, --items, --requests or --grant-identity")

    try:
        items = read_items(args.items) if args.items else []
        requests = read_requests(args.requests) if args.requests else []
    except CsvValidationError as exc:
        for error in exc.errors:
            print(f"error: {error}", file=sys.stderr)
        return 2

    connection = connect(args.server, args.database, driver=args.driver)
    repo = SqlRepository(connection)
    try:
        if args.schema:
            run_script(connection, SCHEMA_FILE.read_text(encoding="utf-8"))
            print("schema is up to date")
        if items:
            started = time.perf_counter()
            counts = repo.upsert_items(items, args.items.name)
            repo.commit()
            print(f"items: {counts.inserted} new, {counts.updated} updated ({time.perf_counter() - started:.1f} s)")
        if requests:
            started = time.perf_counter()
            counts = repo.upsert_requests(requests, args.requests.name)
            repo.commit()
            print(f"requests: {counts.inserted:,} new, {counts.updated:,} updated "
                  f"({time.perf_counter() - started:.1f} s)")
        if args.grant_identity:
            run_script(connection, grant_script(args.grant_identity))
            print(f"granted db_datareader and db_datawriter to {args.grant_identity}")
    except Exception:
        repo.rollback()
        raise
    finally:
        repo.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
