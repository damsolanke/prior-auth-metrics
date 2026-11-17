"""Scheduled metrics job for the prior authorization metrics site (Python v2 programming model).

The ``metrics`` and ``pa_azure`` packages are copied into this folder by
``scripts/vendor_shared.py`` before the app is packaged or run locally.
"""

import json
import logging
import platform

import azure.functions as func

from pa_azure.pipeline import run_from_environment
from pa_azure.settings import REQUIRED, ConfigError, Settings

app = func.FunctionApp(http_auth_level=func.AuthLevel.FUNCTION)

# Application Insights alerts on this marker, so keep it stable.
SUCCESS_MARKER = "PA_METRICS_PUBLISHED"


def _publish() -> dict:
    summary = run_from_environment().to_dict()
    if summary["published"]:
        logging.info("%s %s", SUCCESS_MARKER, json.dumps(summary))
    else:
        logging.warning("Metrics run finished without publishing: %s", json.dumps(summary))
    waiting = [f["name"] for f in summary["files"] if f["status"] == "waiting"]
    if waiting:
        logging.error("Files left in incoming for the next run: %s", ", ".join(waiting))
    return summary


@app.function_name("publish_metrics_daily")
@app.timer_trigger(schedule="%METRICS_SCHEDULE%", arg_name="timer", run_on_startup=False, use_monitor=True)
def publish_metrics_daily(timer: func.TimerRequest) -> None:
    if timer.past_due:
        logging.warning("The daily metrics run started late.")
    _publish()


@app.function_name("publish_metrics_now")
@app.route(route="metrics/publish", methods=["POST"])
def publish_metrics_now(req: func.HttpRequest) -> func.HttpResponse:
    """Run the same job on demand. Needs a function key (x-functions-key header or ?code=)."""
    try:
        summary = _publish()
    except ConfigError as exc:
        logging.error("Configuration problem: %s", exc)
        return _json({"error": str(exc)}, 500)
    except Exception:
        logging.exception("On-demand metrics run failed")
        return _json({"error": "the run failed; see Application Insights for the exception"}, 500)
    return _json(summary, 200)


@app.function_name("health")
@app.route(route="health", methods=["GET"])
def health(req: func.HttpRequest) -> func.HttpResponse:
    """Report the ODBC drivers present and, with ?sql=1, whether the database answers."""
    import os

    try:
        import pyodbc

        drivers = pyodbc.drivers()
    except Exception as exc:  # the image may lack unixODBC; say so instead of failing
        drivers = [f"unavailable: {type(exc).__name__}"]

    body = {
        "python": platform.python_version(),
        "odbc_drivers": drivers,
        "missing_settings": [name for name in REQUIRED if not os.environ.get(name)],
    }
    if req.params.get("sql") == "1" and not body["missing_settings"]:
        from pa_azure.sql import SqlRepository, connect

        settings = Settings.from_env()
        body["odbc_driver_configured"] = settings.odbc_driver
        try:
            # Fewer retries than the job, so a health call answers quickly even while SQL resumes.
            repo = SqlRepository(
                connect(settings.sql_server, settings.sql_database, driver=settings.odbc_driver, attempts=3)
            )
            try:
                body["items_in_database"] = len(repo.item_codes())
            finally:
                repo.close()
            body["sql"] = "ok"
        except Exception as exc:
            logging.exception("Health check could not reach SQL")
            body["sql"] = f"failed: {type(exc).__name__}"
    return _json(body, 200)


def _json(payload: dict, status: int) -> func.HttpResponse:
    return func.HttpResponse(
        json.dumps(payload, indent=2),
        status_code=status,
        mimetype="application/json",
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )
