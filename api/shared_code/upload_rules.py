"""Checks behind the admin upload endpoint, kept apart from the HTTP plumbing so they can be tested.

Static Web Apps already blocks /api/upload for anyone without the ``admin``
role. The role is checked again here so a configuration mistake in
staticwebapp.config.json cannot open the endpoint by itself.
"""

from __future__ import annotations

import base64
import binascii
import json
import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email import policy
from email.parser import BytesParser

from metrics import CsvValidationError, decode_csv_bytes, parse_csv_text

MAX_UPLOAD_BYTES = 10 * 1024 * 1024
ADMIN_ROLE = "admin"
FORM_FIELD = "file"


class UploadError(Exception):
    def __init__(self, status: int, message: str, details: list[str] | None = None):
        super().__init__(message)
        self.status = status
        self.message = message
        self.details = details or []


@dataclass(frozen=True)
class CheckedUpload:
    kind: str
    rows: int
    years: list[int] = field(default_factory=list)


def read_client_principal(header: str | None) -> dict | None:
    """Decode the ``x-ms-client-principal`` header Static Web Apps adds for signed-in users."""
    if not header:
        return None
    try:
        padded = header + "=" * (-len(header) % 4)
        principal = json.loads(base64.b64decode(padded, validate=False).decode("utf-8"))
    except (binascii.Error, UnicodeDecodeError, json.JSONDecodeError):
        return None
    return principal if isinstance(principal, dict) else None


def has_role(principal: dict | None, role: str = ADMIN_ROLE) -> bool:
    roles = (principal or {}).get("userRoles") or []
    return isinstance(roles, list) and role in roles


def safe_filename(name: str | None) -> str:
    base = re.split(r"[\\/]", name or "")[-1]
    stem = re.sub(r"[^A-Za-z0-9._-]+", "-", base).strip(".-") or "upload.csv"
    if not stem.lower().endswith(".csv"):
        raise UploadError(415, "Only .csv files are accepted.")
    return stem[-80:]


def extract_upload(content_type: str, body: bytes, filename_hint: str | None) -> tuple[str, bytes]:
    """Return (filename, file bytes) from either a raw CSV body or a multipart form post."""
    if len(body) > MAX_UPLOAD_BYTES * 1.05 + 4096:
        raise UploadError(413, f"The file is larger than {MAX_UPLOAD_BYTES // (1024 * 1024)} MB.")
    if content_type.lower().startswith("multipart/form-data"):
        envelope = (
            b"Content-Type: " + content_type.encode("latin-1") + b"\r\nMIME-Version: 1.0\r\n\r\n" + body
        )
        message = BytesParser(policy=policy.HTTP).parsebytes(envelope)
        if not message.is_multipart():
            raise UploadError(400, "The form post could not be read.")
        for part in message.iter_parts():
            if part.get_param("name", header="content-disposition") == FORM_FIELD:
                data = part.get_payload(decode=True) or b""
                return safe_filename(part.get_filename() or filename_hint), data
        raise UploadError(400, f"The form has no field named {FORM_FIELD!r}.")
    return safe_filename(filename_hint or "upload.csv"), body


def check_csv(data: bytes) -> CheckedUpload:
    """Validate the whole file with the same rules the scheduled job uses."""
    if not data:
        raise UploadError(400, "The file is empty.")
    if len(data) > MAX_UPLOAD_BYTES:
        raise UploadError(413, f"The file is larger than {MAX_UPLOAD_BYTES // (1024 * 1024)} MB.")
    try:
        parsed = parse_csv_text(decode_csv_bytes(data))
    except CsvValidationError as exc:
        raise UploadError(400, "The file did not pass validation.", exc.errors) from None
    if not parsed.records:
        raise UploadError(400, "The file has a header but no rows.")
    years: list[int] = []
    if parsed.kind == "requests":
        years = sorted({r.submitted_at.year for r in parsed.records})
    return CheckedUpload(parsed.kind, len(parsed.records), years)


def blob_name(kind: str, filename: str, now: datetime | None = None) -> str:
    moment = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    return f"{moment:%Y%m%dT%H%M%SZ}-{kind}-{uuid.uuid4().hex[:8]}-{filename}"


def metadata_value(text: str, limit: int = 256) -> str:
    cleaned = re.sub(r"[\r\n\t]+", " ", text or "").encode("ascii", "replace").decode("ascii")
    return cleaned[:limit]


def store(connection_string: str, container: str, name: str, data: bytes, metadata: dict[str, str]) -> None:
    """Create the blob. The credential only allows creating new blobs in ``incoming``."""
    from azure.storage.blob import BlobServiceClient, ContentSettings

    service = BlobServiceClient.from_connection_string(connection_string)
    service.get_blob_client(container, name).upload_blob(
        data,
        overwrite=False,
        metadata=metadata,
        content_settings=ContentSettings(content_type="text/csv"),
    )
