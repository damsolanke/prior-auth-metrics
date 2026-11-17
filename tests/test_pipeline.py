"""The scheduled job with in-memory stand-ins for Azure SQL and Blob Storage."""

from __future__ import annotations

import dataclasses
import json
import struct
from datetime import datetime, timezone

import pytest

from metrics import ServiceItem
from pa_azure import pipeline
from pa_azure.settings import ConfigError, Settings
from pa_azure.sql import (
    UpsertCounts,
    access_token_struct,
    build_connection_string,
    connect,
    is_transient,
    split_batches,
)

NOW = datetime(2026, 11, 17, 7, 0, tzinfo=timezone.utc)


class MemoryRepository:
    def __init__(self):
        self.items: dict[str, ServiceItem] = {}
        self.requests: dict[str, object] = {}
        self._pending_items: dict = {}
        self._pending_requests: dict = {}
        self.commits = 0
        self.rollbacks = 0
        self.closed = False
        self.fail_requests = False

    def item_codes(self):
        return set(self.items) | set(self._pending_items)

    def upsert_items(self, items, source):
        new = sum(1 for i in items if i.item_code not in self.items)
        self._pending_items.update({i.item_code: i for i in items})
        return UpsertCounts(new, len(items) - new)

    def upsert_requests(self, requests, source):
        if self.fail_requests:
            raise ConnectionError("database is paused")
        new = sum(1 for r in requests if r.request_id not in self.requests)
        self._pending_requests.update({r.request_id: r for r in requests})
        return UpsertCounts(new, len(requests) - new)

    def fetch_items(self):
        return list(self.items.values())

    def fetch_requests(self, year, tz_name):
        return list(self.requests.values())

    def commit(self):
        self.items.update(self._pending_items)
        self.requests.update(self._pending_requests)
        self._pending_items.clear()
        self._pending_requests.clear()
        self.commits += 1

    def rollback(self):
        self._pending_items.clear()
        self._pending_requests.clear()
        self.rollbacks += 1

    def close(self):
        self.closed = True


class MemoryBlobStore:
    def __init__(self):
        self.blobs: dict[tuple[str, str], dict] = {}

    def put(self, container, name, data: bytes):
        self.blobs[(container, name)] = {"data": data, "content_type": "text/csv", "metadata": {}}

    def list_names(self, container):
        return sorted(name for (c, name) in self.blobs if c == container)

    def read(self, container, name):
        return self.blobs[(container, name)]["data"]

    def size(self, container, name):
        return len(self.blobs[(container, name)]["data"])

    def write(self, container, name, data, content_type, cache_control=None, content_disposition=None, metadata=None):
        self.blobs[(container, name)] = {
            "data": data,
            "content_type": content_type,
            "cache_control": cache_control,
            "content_disposition": content_disposition,
            "metadata": metadata or {},
        }

    def delete(self, container, name):
        del self.blobs[(container, name)]


@pytest.fixture
def settings():
    return Settings(
        sql_server="sql-test.database.windows.net",
        sql_database="sqldb-pa-metrics",
        public_blob_endpoint="https://public.example/",
        intake_blob_endpoint="https://intake.example/",
    )


@pytest.fixture
def csv_files(generator, tmp_path):
    requests_path = tmp_path / "requests.csv"
    items_path = tmp_path / "items.csv"
    generator.write_csv(requests_path, generator.REQUEST_COLUMNS, generator.generate(count=400, seed=9))
    generator.write_csv(items_path, generator.ITEM_COLUMNS, generator.item_rows())
    return requests_path.read_bytes(), items_path.read_bytes()


def run_job(settings, repo, public, intake, now=NOW):
    return pipeline.run(settings, repo_factory=lambda: repo, public=public, intake=intake, now=now)


def test_loads_files_publishes_totals_and_moves_files(settings, csv_files):
    requests_csv, items_csv = csv_files
    repo, public, intake = MemoryRepository(), MemoryBlobStore(), MemoryBlobStore()
    # The requests file sorts first by name; the job must still load the list before it.
    intake.put("incoming", "a-requests.csv", requests_csv)
    intake.put("incoming", "z-items.csv", items_csv)

    summary = run_job(settings, repo, public, intake)

    assert [(f.name, f.status, f.kind) for f in summary.files] == [
        ("z-items.csv", "loaded", "items"),
        ("a-requests.csv", "loaded", "requests"),
    ]
    assert intake.list_names("incoming") == []
    assert intake.list_names("processed") == ["a-requests.csv", "z-items.csv"]
    assert intake.blobs[("processed", "a-requests.csv")]["metadata"]["status"] == "loaded"
    assert repo.closed and len(repo.requests) == 400

    assert summary.reporting_year == 2025 and summary.requests_counted == 400
    assert public.list_names("public") == ["2025/metrics.csv", "2025/metrics.json", "metrics.csv", "metrics.json"]
    published = public.blobs[("public", "metrics.json")]
    assert published["content_type"].startswith("application/json")
    assert published["cache_control"] == "public, max-age=300"
    doc = json.loads(published["data"])
    assert doc["metrics"]["standard_approved"]["denominator"] > 0
    assert doc["generated_at"] == "2026-11-17T07:00:00Z"
    assert b"SYN-" not in published["data"], "member tokens never reach the public container"
    assert "lone-star-senior-health-H9999-2025" in public.blobs[("public", "metrics.csv")]["content_disposition"]


def test_invalid_file_is_rejected_with_reason(settings, csv_files):
    _, items_csv = csv_files
    repo, public, intake = MemoryRepository(), MemoryBlobStore(), MemoryBlobStore()
    intake.put("incoming", "items.csv", items_csv)
    intake.put("incoming", "broken.csv", b"request_id,ssn\n1,123\n")
    intake.put("incoming", "notes.txt", b"hello")

    summary = run_job(settings, repo, public, intake)

    statuses = {f.name: f.status for f in summary.files}
    assert statuses == {"broken.csv": "rejected", "items.csv": "loaded", "notes.txt": "skipped"}
    rejected = intake.blobs[("processed", "rejected/broken.csv")]
    assert rejected["metadata"]["status"] == "rejected"
    assert "header" in rejected["metadata"]["error"]
    assert intake.list_names("incoming") == ["notes.txt"]


def test_requests_for_unlisted_items_are_rejected(settings, csv_files):
    requests_csv, _ = csv_files
    repo, public, intake = MemoryRepository(), MemoryBlobStore(), MemoryBlobStore()
    intake.put("incoming", "requests.csv", requests_csv)
    summary = run_job(settings, repo, public, intake)
    assert summary.files[0].status == "rejected"
    assert "not on the prior authorization list" in summary.files[0].detail
    assert repo.rollbacks == 1 and repo.requests == {}


def test_database_failure_leaves_the_file_for_the_next_run(settings, csv_files):
    requests_csv, items_csv = csv_files
    repo, public, intake = MemoryRepository(), MemoryBlobStore(), MemoryBlobStore()
    repo.fail_requests = True
    intake.put("incoming", "items.csv", items_csv)
    intake.put("incoming", "requests.csv", requests_csv)

    summary = run_job(settings, repo, public, intake)

    assert {f.name: f.status for f in summary.files} == {"items.csv": "loaded", "requests.csv": "waiting"}
    assert intake.list_names("incoming") == ["requests.csv"]
    assert summary.published == [], "no requests loaded, so nothing to publish"


def test_falls_back_to_the_prior_year_until_new_data_arrives(settings, csv_files):
    requests_csv, items_csv = csv_files
    repo, public, intake = MemoryRepository(), MemoryBlobStore(), MemoryBlobStore()
    intake.put("incoming", "items.csv", items_csv)
    intake.put("incoming", "requests.csv", requests_csv)
    january_2027 = datetime(2027, 1, 15, 13, 0, tzinfo=timezone.utc)

    summary = run_job(settings, repo, public, intake, now=january_2027)

    assert summary.reporting_year == 2025
    pinned = dataclasses.replace(settings, reporting_year=2026)
    assert run_job(pinned, repo, MemoryBlobStore(), MemoryBlobStore(), now=january_2027).published == []


def test_settings_from_environment():
    env = {
        "SQL_SERVER": "sql-x.database.windows.net",
        "SQL_DATABASE": "db",
        "PUBLIC_BLOB_ENDPOINT": "https://p.blob.core.windows.net/",
        "INTAKE_BLOB_ENDPOINT": "https://i.blob.core.windows.net/",
        "REPORTING_YEAR": "",
        "DATA_IS_SYNTHETIC": "false",
        "METRICS_APPEAL_DENOMINATOR": "all",
    }
    loaded = Settings.from_env(env)
    assert loaded.reporting_year is None and loaded.synthetic is False
    assert loaded.resolved_year(datetime(2026, 1, 1, 3, tzinfo=timezone.utc)) == 2024, "still Dec 31 in Chicago"
    assert loaded.metric_options(2025).appeal_denominator.value == "all"
    with pytest.raises(ConfigError, match="SQL_SERVER, INTAKE_BLOB_ENDPOINT"):
        Settings.from_env({"SQL_DATABASE": "db", "PUBLIC_BLOB_ENDPOINT": "x"})
    with pytest.raises(ConfigError):
        Settings.from_env({**env, "REPORTING_YEAR": "last year"})


class TestSqlHelpers:
    def test_connection_string_uses_driver_18_and_encryption(self):
        text = build_connection_string("sql-x.database.windows.net", "db")
        assert text.startswith("Driver={ODBC Driver 18 for SQL Server};")
        assert "Server=tcp:sql-x.database.windows.net,1433;" in text
        assert "Encrypt=yes;TrustServerCertificate=no;" in text
        assert "Pwd" not in text and "Password" not in text

    def test_access_token_struct(self):
        packed = access_token_struct("abc")
        (length,) = struct.unpack("<I", packed[:4])
        assert length == 6 and packed[4:] == "abc".encode("utf-16-le")

    def test_transient_detection(self):
        assert is_transient(Exception("HY000", "[42000] Database 'x' is not currently available. (40613)"))
        assert is_transient(Exception("08S01", "Communication link failure"))
        assert not is_transient(Exception("28000", "Login failed for user '<token-identified principal>'. (18456)"))

    def test_connect_retries_while_the_database_resumes(self):
        class FakeError(Exception):
            pass

        class FakePyodbc:
            Error = FakeError
            calls = []

            @classmethod
            def connect(cls, connection_string, attrs_before, timeout):
                cls.calls.append(attrs_before)
                if len(cls.calls) < 3:
                    raise FakeError("HY000", "Database is not currently available. (40613)")
                return "connection"

        class FakeCredential:
            scopes = []

            def get_token(self, scope):
                self.scopes.append(scope)
                return type("Token", (), {"token": "t0ken"})()

        waits = []
        credential = FakeCredential()
        result = connect("s", "d", credential=credential, sleep=waits.append, pyodbc_module=FakePyodbc, wait_seconds=1)
        assert result == "connection"
        assert waits == [1, 2]
        assert credential.scopes == ["https://database.windows.net/.default"] * 3
        assert list(FakePyodbc.calls[0]) == [1256]

    def test_connect_does_not_retry_a_login_failure(self):
        class FakeError(Exception):
            pass

        class FakePyodbc:
            Error = FakeError

            @staticmethod
            def connect(*args, **kwargs):
                raise FakeError("28000", "Login failed (18456)")

        token = type("Token", (), {"token": "t"})()
        credential = type("Cred", (), {"get_token": lambda self, scope: token})()
        with pytest.raises(FakeError):
            connect("s", "d", credential=credential, sleep=lambda s: None, pyodbc_module=FakePyodbc)

    def test_split_batches_on_go_lines(self):
        script = "CREATE TABLE a (go_live int);\nGO\nSELECT 1;\n  go  \nSELECT 'GO';\nGO -- done\n"
        assert split_batches(script) == ["CREATE TABLE a (go_live int);", "SELECT 1;", "SELECT 'GO';"]


def test_grant_script_fills_in_the_identity_name():
    from tests.conftest import ROOT, load_module

    loader = load_module("pa_load_sql", ROOT / "data" / "load_sql.py")
    script = loader.grant_script("func-lsshpa-abc123")
    assert "N'func-lsshpa-abc123'" in script
    assert "$(FunctionAppName)" not in script
    with pytest.raises(ValueError):
        loader.grant_script("bad]name")
