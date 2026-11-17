"""Static Web Apps configuration and the site helper scripts."""

from __future__ import annotations

import json
import shutil

import pytest

from tests.conftest import ROOT, load_module

SITE = ROOT / "site"


@pytest.fixture(scope="module")
def config():
    return json.loads((SITE / "staticwebapp.config.json").read_text())


def rule(config, route):
    return next(r for r in config["routes"] if r["route"] == route)


def test_admin_page_and_upload_api_need_the_admin_role(config):
    for route in ("/admin", "/admin/*", "/api/upload"):
        assert rule(config, route)["allowedRoles"] == ["admin"]
    routes = [r["route"] for r in config["routes"]]
    assert routes.index("/api/upload") < routes.index("/api/*"), "first match wins"


def test_only_entra_id_sign_in(config):
    assert rule(config, "/.auth/login/github")["statusCode"] == 404
    override = config["responseOverrides"]["401"]
    assert override["statusCode"] == 302
    assert override["redirect"].startswith("/.auth/login/aad")


def test_security_headers(config):
    headers = config["globalHeaders"]
    csp = headers["Content-Security-Policy"]
    assert "frame-ancestors 'none'" in csp
    assert "default-src 'self'" in csp and "script-src 'self'" in csp
    assert "unsafe-inline" not in csp
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert headers["Referrer-Policy"]
    assert config["platform"]["apiRuntime"] == "python:3.11"


def test_sample_metrics_match_the_page_contract():
    doc = json.loads((SITE / "metrics.sample.json").read_text())
    assert set(doc["metrics"]) == {
        "standard_approved", "standard_denied", "standard_approved_after_appeal", "extended_and_approved",
        "expedited_approved", "expedited_denied", "standard_decision_time", "expedited_decision_time",
    }
    assert len(doc["items_requiring_prior_authorization"]) == 40


def test_configure_site_points_page_and_csp_at_the_blob(tmp_path):
    configure = load_module("pa_configure_site", ROOT / "scripts" / "configure_site.py")
    site = tmp_path / "site"
    site.mkdir()
    shutil.copy(SITE / "staticwebapp.config.json", site)
    url = "https://stlsshpaabc123.blob.core.windows.net/public/metrics.json"

    origin = configure.configure(site, url)

    assert origin == "https://stlsshpaabc123.blob.core.windows.net"
    script = (site / "config.js").read_text()
    assert json.dumps(url) in script and "metrics.csv" in script
    csp = json.loads((site / "staticwebapp.config.json").read_text())["globalHeaders"]["Content-Security-Policy"]
    assert "connect-src 'self' https://stlsshpaabc123.blob.core.windows.net" in csp
    configure.configure(site, url)
    csp_again = json.loads((site / "staticwebapp.config.json").read_text())["globalHeaders"]["Content-Security-Policy"]
    assert csp_again.count("stlsshpaabc123") == 1, "running twice does not duplicate the origin"
    with pytest.raises(ValueError):
        configure.configure(site, "http://insecure.example/metrics.json")


def test_vendor_script_targets():
    vendor = load_module("pa_vendor_shared", ROOT / "scripts" / "vendor_shared.py")
    assert vendor.TARGETS == {"function_app": ("metrics", "pa_azure"), "api": ("metrics",)}
