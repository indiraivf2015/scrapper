"""Public image storage on AWS S3 (profile photos, project images), the same way the marketing agent does it.

Files go to s3://<bucket>/<S3_KEY_PREFIX>/<key> with a plain PutObject; the bucket's own policy makes them readable,
and the public link is <S3_PUBLIC_BASE_URL or https://<bucket>.s3.<region>.amazonaws.com>/<prefix>/<key>.
Only JPEG, PNG and WebP up to 5 MB are accepted, and the file's own bytes must match its type.
"""

from __future__ import annotations

import base64
import re
import time
from typing import Any
from urllib.parse import quote

from .config import Settings

MAX_BYTES = 5 * 1024 * 1024
TYPES = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}
_DATA_URL = re.compile(r"^data:(image/(?:jpeg|png|webp));base64,([A-Za-z0-9+/=\s]+)$")


class StorageError(ValueError):
    """Shown to the user as is."""


def _sniff(body: bytes) -> str | None:
    """The real type from the file's first bytes (never trust the browser's label alone)."""
    if body.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if body.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if body[:4] == b"RIFF" and body[8:12] == b"WEBP":
        return "image/webp"
    return None


def decode_image(data_url: str) -> tuple[bytes, str]:
    match = _DATA_URL.match((data_url or "").strip())
    if not match:
        raise StorageError("Upload a JPEG, PNG or WebP image.")
    try:
        body = base64.b64decode(match.group(2), validate=False)
    except ValueError as exc:
        raise StorageError("That image couldn't be read.") from exc
    if len(body) > MAX_BYTES:
        raise StorageError("Images must be 5 MB or smaller.")
    real = _sniff(body)
    if real is None or real != match.group(1):
        raise StorageError("That file isn't a real JPEG, PNG or WebP image.")
    return body, real


class S3Storage:
    def __init__(self, settings: Settings, client: Any = None) -> None:
        self.s = settings
        self._client = client

    @property
    def configured(self) -> bool:
        s = self.s
        return bool(s.aws_access_key_id and s.aws_secret_access_key and s.aws_region and s.aws_bucket_name)

    @property
    def public_base(self) -> str:
        s = self.s
        return s.s3_public_base_url or f"https://{s.aws_bucket_name}.s3.{s.aws_region}.amazonaws.com"

    def client(self):
        if self._client is None:
            import boto3  # only needed when uploads are used
            self._client = boto3.client("s3", region_name=self.s.aws_region, aws_access_key_id=self.s.aws_access_key_id,
                                        aws_secret_access_key=self.s.aws_secret_access_key)
        return self._client

    def _full_key(self, key: str) -> str:
        prefix = (self.s.s3_key_prefix or "").strip("/")
        return f"{prefix}/{key.lstrip('/')}" if prefix else key.lstrip("/")

    def upload_image(self, folder: str, name: str, data_url: str) -> str:
        """Upload a data-URL image; returns its public link."""
        if not self.configured:
            raise StorageError("Image uploads aren't set up: add the AWS S3 settings to .env.")
        body, content_type = decode_image(data_url)
        key = self._full_key(f"{folder}/{name}-{int(time.time() * 1000)}.{TYPES[content_type]}")
        last: Exception | None = None
        for attempt in range(3):  # transient network faults get three tries; bad credentials fail at once
            try:
                self.client().put_object(Bucket=self.s.aws_bucket_name, Key=key, Body=body, ContentType=content_type,
                                         CacheControl="public, max-age=86400")
                return f"{self.public_base}/{quote(key)}"
            except Exception as exc:  # noqa: BLE001 - boto raises many types; turn them into one readable error
                last = exc
                code = getattr(exc, "response", {}).get("Error", {}).get("Code", "")
                if code in ("AccessDenied", "NoSuchBucket", "InvalidAccessKeyId", "SignatureDoesNotMatch"):
                    break
                time.sleep(0.5 * (attempt + 1))
        code = getattr(last, "response", {}).get("Error", {}).get("Code", "")
        setup = {  # server setup problems: retrying won't help, an admin has to fix the AWS side
            "NoSuchBucket": f"The S3 bucket “{self.s.aws_bucket_name}” doesn't exist yet. Ask your AWS admin to create it.",
            "AccessDenied": f"The AWS keys aren't allowed to upload to “{self.s.aws_bucket_name}”. Ask your AWS admin for s3:PutObject.",
            "InvalidAccessKeyId": "The AWS access key on the server isn't valid.",
            "SignatureDoesNotMatch": "The AWS secret key on the server doesn't match the access key.",
        }
        if code in setup:
            raise StorageError(f"Uploads aren't working: {setup[code]}")
        raise StorageError(f"The image couldn't be uploaded ({code or type(last).__name__}). Try again.")

    def delete_url(self, url: str | None) -> None:
        """Best effort: remove a file this app uploaded (never touches anything outside our prefix)."""
        if not url or not self.configured or not url.startswith(self.public_base + "/"):
            return
        from urllib.parse import unquote
        key = unquote(url[len(self.public_base) + 1:])
        if not key.startswith((self.s.s3_key_prefix or "").strip("/") + "/"):
            return
        try:
            self.client().delete_object(Bucket=self.s.aws_bucket_name, Key=key)
        except Exception:  # noqa: BLE001 - an orphaned old photo is harmless
            pass
