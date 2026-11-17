"""The Function App registrations and the Static Web Apps upload endpoint."""

from __future__ import annotations

import base64
import json

import azure.functions as func
import pytest

from tests.conftest import ROOT, load_module


@pytest.fixture(scope="module")
def function_module():
    return load_module("pa_function_app", ROOT / "function_app" / "function_app.py")


def test_function_app_registers_timer_and_http_triggers(function_module):
    functions = {f.get_function_name(): f for f in function_module.app.get_functions()}
    assert set(functions) == {"publish_metrics_daily", "publish_metrics_now", "health"}

    timer = functions["publish_metrics_daily"].get_trigger()
    assert timer.type == "timerTrigger"
    assert timer.schedule == "%METRICS_SCHEDULE%"

    http = functions["publish_metrics_now"].get_trigger()
    assert http.type == "httpTrigger"
    assert http.auth_level == func.AuthLevel.FUNCTION
    assert [m.upper() if isinstance(m, str) else m.value for m in http.methods] == ["POST"]


def test_on_demand_run_reports_configuration_problems(function_module, monkeypatch):
    for name in ("SQL_SERVER", "SQL_DATABASE", "PUBLIC_BLOB_ENDPOINT", "INTAKE_BLOB_ENDPOINT"):
        monkeypatch.delenv(name, raising=False)
    request = func.HttpRequest(method="POST", url="/api/metrics/publish", body=b"")
    response = function_module.publish_metrics_now(request)
    assert response.status_code == 500
    assert "missing app settings" in json.loads(response.get_body())["error"]


def test_health_lists_missing_settings_without_touching_sql(function_module, monkeypatch):
    monkeypatch.delenv("SQL_SERVER", raising=False)
    response = function_module.health(func.HttpRequest(method="GET", url="/api/health", body=b""))
    body = json.loads(response.get_body())
    assert "SQL_SERVER" in body["missing_settings"]
    assert "sql" not in body


# Static Web Apps managed function (v1 programming model).

GOOD_CSV = (ROOT / "data" / "sample.csv").read_bytes()


def principal(*roles: str) -> str:
    payload = {"identityProvider": "aad", "userId": "u1", "userDetails": "admin@example.org",
               "userRoles": ["anonymous", "authenticated", *roles]}
    return base64.b64encode(json.dumps(payload).encode()).decode().rstrip("=")


@pytest.fixture
def upload(monkeypatch):
    from shared_code import upload_rules

    module = load_module("pa_upload_api", ROOT / "api" / "upload" / "__init__.py")
    stored = []
    monkeypatch.setattr(upload_rules, "store", lambda conn, container, name, data, metadata: stored.append(
        {"conn": conn, "container": container, "name": name, "data": data, "metadata": metadata}))
    monkeypatch.setenv("INCOMING_STORAGE_CONNECTION_STRING", "BlobEndpoint=https://x.blob.core.windows.net/;SharedAccessSignature=sv=1")
    module.stored = stored
    return module


def post(module, body: bytes, roles=("admin",), content_type="text/csv", filename="pa_requests_2026.csv"):
    headers = {"content-type": content_type}
    if filename is not None:
        headers["x-upload-filename"] = filename
    if roles is not None:
        headers["x-ms-client-principal"] = principal(*roles)
    request = func.HttpRequest(method="POST", url="/api/upload", headers=headers, body=body)
    response = module.main(request)
    return response.status_code, json.loads(response.get_body())


def test_upload_stores_a_valid_requests_file(upload):
    status, body = post(upload, GOOD_CSV)
    assert status == 201
    assert body["kind"] == "requests" and body["rows"] == 200 and body["years"] == [2025]
    (saved,) = upload.stored
    assert saved["container"] == "incoming"
    assert "-requests-" in saved["name"]
    assert saved["name"].endswith("pa_requests_2026.csv")
    assert saved["metadata"]["uploaded_by"] == "admin@example.org"


def test_upload_requires_the_admin_role(upload):
    assert post(upload, GOOD_CSV, roles=())[0] == 403
    assert post(upload, GOOD_CSV, roles=None)[0] == 403
    assert upload.stored == []


def test_upload_rejects_bad_files(upload):
    status, body = post(upload, b"request_id,ssn\n1,123-45-6789\n")
    assert status == 400 and body["details"]
    assert post(upload, GOOD_CSV, filename="data.xlsx")[0] == 415
    assert post(upload, b"")[0] == 400
    too_big = GOOD_CSV + b"x" * (11 * 1024 * 1024)
    assert post(upload, too_big)[0] == 413
    assert upload.stored == []


def test_upload_accepts_a_multipart_form_post(upload):
    boundary = "----pa-boundary"
    body = (
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"items 2026.csv\"\r\n"
        "Content-Type: text/csv\r\n\r\n"
    ).encode() + (ROOT / "data" / "items_requiring_pa.csv").read_bytes() + f"\r\n--{boundary}--\r\n".encode()
    status, payload = post(upload, body, content_type=f"multipart/form-data; boundary={boundary}", filename=None)
    assert status == 201, payload
    assert payload["kind"] == "items" and payload["rows"] == 40
    assert upload.stored[0]["name"].endswith("items-2026.csv")


def test_upload_without_storage_setting(upload, monkeypatch):
    monkeypatch.delenv("INCOMING_STORAGE_CONNECTION_STRING")
    assert post(upload, GOOD_CSV)[0] == 500
