"""BytePlus TOS upload helper for temporary public artifact references."""

from __future__ import annotations

import os
import hashlib
import sys
from collections.abc import Callable
from pathlib import Path


TOS_SETTINGS = (
    "TOS_ACCESS_KEY", "TOS_SECRET_KEY", "TOS_SESSION_TOKEN", "TOS_BUCKET_NAME",
    "TOS_REGION", "TOS_ENDPOINT", "TOS_OBJECT_PREFIX", "TOS_PRESIGN_EXPIRES",
)


Uploader = Callable[[str, str], str]


def upload_public_url(
    local_path: str | Path,
    *,
    uploader: Uploader | None = None,
    key: str | None = None,
) -> str:
    """Upload a local file and return its validated temporary public URL."""

    path = Path(local_path)
    if not path.is_file():
        _raise_provider_error(f"upload source file does not exist: {path}")

    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    prefix = (os.environ.get("TOS_OBJECT_PREFIX") or "seedvoice").strip("/") or "seedvoice"
    object_key = key if key is not None else f"{prefix}/{digest.hexdigest()}/{path.name}"
    public_url = (uploader or _default_uploader)(str(path), object_key)
    if not isinstance(public_url, str) or not public_url.startswith("https://"):
        _raise_provider_error("TOS uploader must return a non-empty HTTPS URL")
    return public_url


def _default_uploader(local_path: str, key: str) -> str:
    """Upload one local file with the BytePlus TOS Python SDK."""

    access_key = os.environ.get("TOS_ACCESS_KEY")
    secret_key = os.environ.get("TOS_SECRET_KEY")
    session_token = os.environ.get("TOS_SESSION_TOKEN")
    bucket = os.environ.get("TOS_BUCKET_NAME")
    region = os.environ.get("TOS_REGION") or "ap-southeast-1"
    endpoint = os.environ.get("TOS_ENDPOINT") or f"tos-{region}.bytepluses.com"
    try:
        expires = int(os.environ.get("TOS_PRESIGN_EXPIRES") or "3600")
    except ValueError:
        _raise_provider_error("TOS_PRESIGN_EXPIRES must be a positive integer")
    if expires <= 0:
        _raise_provider_error("TOS_PRESIGN_EXPIRES must be a positive integer")
    if not access_key or not secret_key:
        _raise_provider_error(
            "TOS_ACCESS_KEY and TOS_SECRET_KEY are required for BytePlus TOS upload"
        )
    if not bucket:
        _raise_provider_error("TOS_BUCKET_NAME is required for BytePlus TOS upload")

    # network path, not unit-tested
    try:
        import tos
    except ImportError as exc:
        _raise_provider_error(
            "BytePlus TOS SDK is required for BytePlus TOS upload; install the "
            "TOS Python SDK",
            cause=exc,
        )

    try:
        if session_token and session_token.strip():
            client = tos.TosClientV2(
                access_key,
                secret_key,
                endpoint,
                region,
                security_token=session_token,
            )
        else:
            client = tos.TosClientV2(
                access_key,
                secret_key,
                endpoint,
                region,
            )
        client.put_object_from_file(bucket, key, local_path)
        presigned = client.pre_signed_url(
            tos.HttpMethodType.Http_Method_Get,
            bucket,
            key,
            expires=expires,
        )
        signed_url = presigned.signed_url
        if not isinstance(signed_url, str) or not signed_url.startswith("https://"):
            raise ValueError("invalid pre-signed URL")
        return signed_url
    except Exception:
        # Keep SDK exception details out of the public error so credentials can
        # never be exposed by an unexpected SDK error representation.
        _raise_provider_error("BytePlus TOS upload failed")


def _raise_provider_error(message: str, *, cause: Exception | None = None) -> None:
    # This skill has no scripts.providers package. Keep SDK details private.
    from seedvoice.config import UserError
    raise UserError(message) from None


if __name__ == "__main__":
    from seedvoice.config import load_env, UserError
    try:
        if len(sys.argv) != 2:
            raise UserError("Usage: uploader.py /path/to/media")
        settings = load_env(Path(__file__).resolve().parents[1] / ".env")
        for name in TOS_SETTINGS:
            if settings.get(name):
                os.environ[name] = settings[name]
        print(upload_public_url(sys.argv[1]))
    except UserError as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(1)
