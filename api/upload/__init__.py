"""POST /api/upload: accept next year's CSV from a signed-in admin and drop it in the private incoming container.

Static Web Apps managed functions cannot use a managed identity, so the
storage credential comes from the INCOMING_STORAGE_CONNECTION_STRING app
setting. Bicep fills it with a SAS that can only create new blobs in the
incoming container. See the README for the trade-off and the production fix.
"""

import json
import logging
import os

import azure.functions as func

from shared_code import upload_rules


def main(req: func.HttpRequest) -> func.HttpResponse:
    principal = upload_rules.read_client_principal(req.headers.get("x-ms-client-principal"))
    if not upload_rules.has_role(principal):
        return _json(403, {"error": "Only users with the admin role can upload files."})

    try:
        filename, data = upload_rules.extract_upload(
            req.headers.get("content-type", ""),
            req.get_body() or b"",
            req.headers.get("x-upload-filename") or req.params.get("filename"),
        )
        checked = upload_rules.check_csv(data)
    except upload_rules.UploadError as exc:
        return _json(exc.status, {"error": exc.message, "details": exc.details[:20]})

    connection_string = os.environ.get("INCOMING_STORAGE_CONNECTION_STRING", "")
    container = os.environ.get("INCOMING_CONTAINER", "incoming")
    if not connection_string:
        logging.error("INCOMING_STORAGE_CONNECTION_STRING is not set")
        return _json(500, {"error": "Uploads are not configured on this site yet."})

    name = upload_rules.blob_name(checked.kind, filename)
    metadata = {
        "uploaded_by": upload_rules.metadata_value(principal.get("userDetails", "")),
        "identity_provider": upload_rules.metadata_value(principal.get("identityProvider", "")),
        "kind": checked.kind,
        "rows": str(checked.rows),
        "original_name": upload_rules.metadata_value(filename),
    }
    try:
        upload_rules.store(connection_string, container, name, data, metadata)
    except Exception as exc:
        status = getattr(exc, "status_code", None)
        logging.exception("Upload to %s failed", container)
        if status in (401, 403):
            return _json(503, {"error": "The upload credential has expired or was revoked. "
                                        "Re-run the infrastructure workflow to issue a new one."})
        return _json(502, {"error": "The file could not be saved. Try again in a few minutes."})

    logging.info("Stored %s (%s, %d rows) from %s", name, checked.kind, checked.rows, metadata["uploaded_by"])
    return _json(
        201,
        {
            "stored_as": name,
            "kind": checked.kind,
            "rows": checked.rows,
            "years": checked.years,
            "next_step": "The daily job loads the file into the database and refreshes the public figures. "
                         "An operator can also trigger the job right away.",
        },
    )


def _json(status: int, payload: dict) -> func.HttpResponse:
    return func.HttpResponse(
        json.dumps(payload),
        status_code=status,
        mimetype="application/json",
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )
