"""Private asset storage backends with streaming upload hashing and traversal guards."""

import hashlib
import json
import os
import shutil
import tempfile
import uuid
from collections.abc import AsyncIterator, Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

import httpx

from app.core.config import Settings
from app.core.enums import StorageBackendType
from app.core.errors import NotFoundError, PayloadTooLargeError, ServiceUnavailableError

_MISSING_MESSAGE = "Stored asset data was not found."


def _is_missing_object_response(status_code: int, body: bytes) -> bool:
    """Detect missing objects across standard 404 and Supabase Storage HTTP 400 JSON errors."""
    if status_code == 404:
        return True
    if status_code != 400:
        return False
    text = body.decode("utf-8", errors="ignore").strip()
    if not text:
        return False
    try:
        payload = json.loads(text)
    except ValueError:
        lowered = text.lower()
        return "not_found" in lowered or "not found" in lowered
    if isinstance(payload, dict):
        status = payload.get("statusCode")
        error = str(payload.get("error", "")).lower()
        message = str(payload.get("message", "")).lower()
        return (
            status in (404, "404")
            or error in {"not_found", "no_such_key"}
            or "not found" in message
        )
    return False


@dataclass(frozen=True)
class StoredTempFile:
    """Bounded temporary file produced by streaming an untrusted upload."""

    path: Path
    byte_size: int
    sha256_hex: str


def build_private_storage_key(
    *,
    organization_id: uuid.UUID,
    job_id: uuid.UUID,
    folder: Literal["originals", "previews", "derived"],
    asset_uuid: uuid.UUID,
    extension: str,
) -> str:
    """Build an opaque organization-scoped object key containing no user filename."""
    clean_ext = extension.lstrip(".").lower()
    return f"organizations/{organization_id}/jobs/{job_id}/{folder}/{asset_uuid}.{clean_ext}"


class PrivateStorageBackend(Protocol):
    """Abstract private storage backend for source artwork and derived assets."""

    backend_type: StorageBackendType

    async def stream_to_temp_and_hash(
        self,
        chunk_reader: AsyncIterator[bytes],
        *,
        max_bytes: int,
    ) -> StoredTempFile: ...

    def commit_temp_file(self, temp_path: Path, storage_key: str) -> None: ...

    def put_bytes(self, storage_key: str, data: bytes) -> None: ...

    def read_bytes(self, storage_key: str) -> bytes: ...

    def iter_chunks(self, storage_key: str, *, chunk_size: int = 65_536) -> Iterator[bytes]: ...

    def delete_object(self, storage_key: str) -> None: ...

    def open_local_copy(self, storage_key: str) -> AbstractContextManager[Path]: ...


def _validate_storage_key(storage_key: str) -> str:
    """Reject empty keys, control/null characters, backslashes, and parent-directory traversal."""
    if (
        not storage_key
        or "\x00" in storage_key
        or "\\" in storage_key
        or storage_key.startswith("/")
        or any(ord(ch) < 32 for ch in storage_key)
    ):
        raise ValueError("Invalid storage key.")
    parts = [part for part in storage_key.split("/") if part]
    if not parts or any(part in (".", "..") for part in parts):
        raise ValueError("Invalid storage key path traversal.")
    return "/".join(parts)


class LocalStorageBackend:
    """Private filesystem storage adapter isolated outside public web directories."""

    backend_type = StorageBackendType.LOCAL

    def __init__(self, root_dir: Path) -> None:
        self.root_dir = root_dir.resolve()
        self.temp_dir = self.root_dir / ".tmp"
        self.root_dir.mkdir(parents=True, exist_ok=True)
        self.temp_dir.mkdir(parents=True, exist_ok=True)

    def _safe_resolve(self, storage_key: str) -> Path:
        clean_key = _validate_storage_key(storage_key)
        candidate = (self.root_dir / clean_key).resolve()
        if not candidate.is_relative_to(self.root_dir) or candidate == self.root_dir:
            raise ValueError("Storage key resolves outside configured root directory.")
        if candidate.is_relative_to(self.temp_dir):
            raise ValueError("Storage key cannot point inside temporary staging directory.")
        return candidate

    async def stream_to_temp_and_hash(
        self,
        chunk_reader: AsyncIterator[bytes],
        *,
        max_bytes: int,
    ) -> StoredTempFile:
        """Stream upload chunks into temp file, hash SHA-256 incrementally, enforce size cap."""
        self.temp_dir.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix="upload_", dir=self.temp_dir)
        tmp_path = Path(tmp_name)
        hasher = hashlib.sha256()
        total_bytes = 0
        try:
            with os.fdopen(fd, "wb") as handle:
                async for chunk in chunk_reader:
                    if not chunk:
                        continue
                    total_bytes += len(chunk)
                    if total_bytes > max_bytes:
                        raise PayloadTooLargeError(
                            message=(
                                "Uploaded file exceeds maximum allowed size of "
                                f"{max_bytes // (1024 * 1024)} MB."
                            ),
                            details={"max_bytes": max_bytes},
                        )
                    hasher.update(chunk)
                    handle.write(chunk)
        except BaseException:
            tmp_path.unlink(missing_ok=True)
            raise

        return StoredTempFile(path=tmp_path, byte_size=total_bytes, sha256_hex=hasher.hexdigest())

    def commit_temp_file(self, temp_path: Path, storage_key: str) -> None:
        """Atomically move validated temporary file into immutable private storage."""
        dest = self._safe_resolve(storage_key)
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists():
            raise FileExistsError("Target storage key already exists; refusing overwrite.")
        shutil.move(str(temp_path), str(dest))

    def put_bytes(self, storage_key: str, data: bytes) -> None:
        """Store small derived assets (e.g., generated previews) atomically."""
        dest = self._safe_resolve(storage_key)
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists():
            raise FileExistsError("Target storage key already exists; refusing overwrite.")
        fd, tmp_name = tempfile.mkstemp(prefix="derived_", dir=dest.parent)
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
            os.replace(tmp_path, dest)
        except BaseException:
            tmp_path.unlink(missing_ok=True)
            raise

    def read_bytes(self, storage_key: str) -> bytes:
        path = self._safe_resolve(storage_key)
        if not path.is_file():
            raise NotFoundError(code="ASSET_FILE_MISSING", message=_MISSING_MESSAGE)
        return path.read_bytes()

    def iter_chunks(self, storage_key: str, *, chunk_size: int = 65_536) -> Iterator[bytes]:
        # Not a generator itself: a missing file must fail here, before a streaming response
        # has sent "200 OK", not halfway through the download.
        path = self._safe_resolve(storage_key)
        if not path.is_file():
            raise NotFoundError(code="ASSET_FILE_MISSING", message=_MISSING_MESSAGE)
        handle = path.open("rb")

        def _chunks() -> Iterator[bytes]:
            with handle:
                while chunk := handle.read(chunk_size):
                    yield chunk

        return _chunks()

    def delete_object(self, storage_key: str) -> None:
        path = self._safe_resolve(storage_key)
        path.unlink(missing_ok=True)

    @contextmanager
    def open_local_copy(self, storage_key: str) -> Iterator[Path]:
        """Yield a readable local path without duplicating already-local assets."""
        path = self._safe_resolve(storage_key)
        if not path.is_file():
            raise NotFoundError(code="ASSET_FILE_MISSING", message=_MISSING_MESSAGE)
        yield path


class SupabaseS3StorageBackend:
    """Private Supabase Storage bucket backend (server-authenticated HTTP streaming)."""

    backend_type = StorageBackendType.S3

    def __init__(self, settings: Settings) -> None:
        if (
            not settings.supabase_url
            or not settings.supabase_service_role_key
            or not settings.object_storage_bucket
        ):
            raise ServiceUnavailableError(
                code="STORAGE_NOT_CONFIGURED",
                message=(
                    "Supabase Storage backend requires SUPABASE_URL, "
                    "SUPABASE_SERVICE_ROLE_KEY, and OBJECT_STORAGE_BUCKET."
                ),
            )
        self.base_url = settings.supabase_url.rstrip("/")
        self.bucket = settings.object_storage_bucket.strip("/")
        self.service_key = settings.supabase_service_role_key.get_secret_value()
        self.temp_dir = (settings.local_storage_path / ".tmp").resolve()
        self.temp_dir.mkdir(parents=True, exist_ok=True)

    def _headers(self, content_type: str = "application/octet-stream") -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.service_key}",
            "apikey": self.service_key,
            "Content-Type": content_type,
        }

    def _object_url(self, storage_key: str) -> str:
        clean_key = _validate_storage_key(storage_key)
        return f"{self.base_url}/storage/v1/object/{self.bucket}/{clean_key}"

    async def stream_to_temp_and_hash(
        self,
        chunk_reader: AsyncIterator[bytes],
        *,
        max_bytes: int,
    ) -> StoredTempFile:
        return await LocalStorageBackend(self.temp_dir.parent).stream_to_temp_and_hash(
            chunk_reader, max_bytes=max_bytes
        )

    def commit_temp_file(self, temp_path: Path, storage_key: str) -> None:
        try:
            with temp_path.open("rb") as handle:
                resp = httpx.post(
                    self._object_url(storage_key),
                    headers={**self._headers(), "x-upsert": "false"},
                    content=handle.read(),
                    timeout=60.0,
                )
            if resp.status_code >= 400:
                raise ServiceUnavailableError(
                    code="STORAGE_UPLOAD_FAILED",
                    message="Failed to persist artwork in private object storage.",
                )
        finally:
            temp_path.unlink(missing_ok=True)

    def put_bytes(self, storage_key: str, data: bytes) -> None:
        resp = httpx.post(
            self._object_url(storage_key),
            headers={**self._headers(), "x-upsert": "false"},
            content=data,
            timeout=60.0,
        )
        if resp.status_code >= 400:
            raise ServiceUnavailableError(
                code="STORAGE_UPLOAD_FAILED",
                message="Failed to persist derived preview in private object storage.",
            )

    def read_bytes(self, storage_key: str) -> bytes:
        try:
            resp = httpx.get(self._object_url(storage_key), headers=self._headers(), timeout=60.0)
        except httpx.HTTPError as exc:
            raise ServiceUnavailableError(
                code="STORAGE_READ_FAILED",
                message="Unable to retrieve asset from private object storage.",
            ) from exc
        if _is_missing_object_response(resp.status_code, resp.content):
            raise NotFoundError(code="ASSET_FILE_MISSING", message=_MISSING_MESSAGE)
        if resp.status_code >= 400:
            raise ServiceUnavailableError(
                code="STORAGE_READ_FAILED",
                message="Unable to retrieve asset from private object storage.",
            )
        return resp.content

    def iter_chunks(self, storage_key: str, *, chunk_size: int = 65_536) -> Iterator[bytes]:
        # The request is made and checked before returning, so a missing object or a storage
        # outage becomes a clean 404/503 instead of a download that breaks after "200 OK".
        client = httpx.Client(timeout=60.0)
        try:
            resp = client.send(
                client.build_request("GET", self._object_url(storage_key), headers=self._headers()),
                stream=True,
            )
        except httpx.HTTPError as exc:
            client.close()
            raise ServiceUnavailableError(
                code="STORAGE_READ_FAILED",
                message="Unable to stream asset from private object storage.",
            ) from exc
        if resp.status_code >= 400:
            status = resp.status_code
            body = resp.read() if status == 400 else b""
            resp.close()
            client.close()
            if _is_missing_object_response(status, body):
                raise NotFoundError(code="ASSET_FILE_MISSING", message=_MISSING_MESSAGE)
            raise ServiceUnavailableError(
                code="STORAGE_READ_FAILED",
                message="Unable to stream asset from private object storage.",
            )

        def _chunks() -> Iterator[bytes]:
            try:
                yield from resp.iter_bytes(chunk_size=chunk_size)
            finally:
                resp.close()
                client.close()

        return _chunks()

    def delete_object(self, storage_key: str) -> None:
        httpx.delete(self._object_url(storage_key), headers=self._headers(), timeout=30.0)

    @contextmanager
    def open_local_copy(self, storage_key: str) -> Iterator[Path]:
        data = self.read_bytes(storage_key)
        fd, tmp_name = tempfile.mkstemp(prefix="fetch_", dir=self.temp_dir)
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
            yield tmp_path
        finally:
            tmp_path.unlink(missing_ok=True)


@dataclass(frozen=True)
class StorageCheckResult:
    """Sanitized outcome of probing configured storage backend availability."""

    status: Literal["ready", "not_configured", "unreachable"]
    backend: Literal["local", "s3"]
    detail: str


def get_storage_backend(settings: Settings) -> LocalStorageBackend | SupabaseS3StorageBackend:
    """Construct the configured private storage adapter."""
    if settings.storage_backend == "s3":
        return SupabaseS3StorageBackend(settings)
    return LocalStorageBackend(settings.local_storage_path)


def check_storage_readiness(settings: Settings) -> StorageCheckResult:
    """Verify configured storage backend reachability/writability without exposing secrets."""
    if settings.storage_backend == "s3":
        if (
            not settings.supabase_url
            or not settings.supabase_service_role_key
            or not settings.supabase_service_role_key.get_secret_value().strip()
            or not settings.object_storage_bucket
            or not settings.object_storage_bucket.strip()
        ):
            return StorageCheckResult(
                status="not_configured",
                backend="s3",
                detail="Private object storage configuration is incomplete.",
            )
        base_url = settings.supabase_url.rstrip("/")
        bucket = settings.object_storage_bucket.strip("/")
        key = settings.supabase_service_role_key.get_secret_value()
        try:
            resp = httpx.get(
                f"{base_url}/storage/v1/bucket/{bucket}",
                headers={"Authorization": f"Bearer {key}", "apikey": key},
                timeout=5.0,
            )
            if resp.status_code < 400:
                return StorageCheckResult(
                    status="ready",
                    backend="s3",
                    detail="Private object storage bucket verified.",
                )
        except httpx.HTTPError:
            pass
        return StorageCheckResult(
            status="unreachable",
            backend="s3",
            detail="Private object storage bucket is unreachable or unauthorized.",
        )

    try:
        adapter = LocalStorageBackend(settings.local_storage_path)
        fd, probe_name = tempfile.mkstemp(prefix="ready_", dir=adapter.temp_dir)
        probe_path = Path(probe_name)
        try:
            os.close(fd)
        finally:
            probe_path.unlink(missing_ok=True)
        return StorageCheckResult(
            status="ready",
            backend="local",
            detail="Local private storage directory verified writable.",
        )
    except OSError:
        return StorageCheckResult(
            status="unreachable",
            backend="local",
            detail="Local private storage directory is inaccessible or read-only.",
        )
