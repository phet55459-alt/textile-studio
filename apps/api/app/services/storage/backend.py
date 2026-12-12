"""Private asset storage backends with streaming upload hashing and traversal guards."""

import hashlib
import json
import logging
import os
import shutil
import tempfile
import time
import uuid
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

import httpx

from app.core.config import Settings
from app.core.enums import StorageBackendType
from app.core.errors import NotFoundError, PayloadTooLargeError, ServiceUnavailableError

_MISSING_MESSAGE = "Stored asset data was not found."
_CHUNK_MAGIC = "TEXTILE_STUDIO_CHUNKED_OBJECT_V1"
_CHUNK_MANIFEST_MAX_BYTES = 262_144
_CHUNK_THRESHOLD_BYTES = 40 * 1024 * 1024  # Safely under Supabase Storage's 50 MiB object cap
_CHUNK_PART_BYTES = 32 * 1024 * 1024
_STREAM_SLICE_BYTES = 1024 * 1024

logger = logging.getLogger(__name__)


def _parse_chunk_manifest(data: bytes) -> tuple[int, list[str]] | None:
    """Parse an internal chunked-object manifest, returning `(total_bytes, part_keys)` or None."""
    if len(data) > _CHUNK_MANIFEST_MAX_BYTES or not data.lstrip().startswith(b"{"):
        return None
    try:
        payload = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None
    if not isinstance(payload, dict) or set(payload.keys()) != {"magic", "total_bytes", "parts"}:
        return None
    if payload.get("magic") != _CHUNK_MAGIC:
        return None
    total_bytes = payload.get("total_bytes")
    parts = payload.get("parts")
    if (
        not isinstance(total_bytes, int)
        or isinstance(total_bytes, bool)
        or total_bytes < 0
        or not isinstance(parts, list)
        or not parts
        or not all(isinstance(part, str) and part for part in parts)
    ):
        return None
    try:
        clean_parts = [_validate_storage_key(part) for part in parts]
    except ValueError:
        return None
    return total_bytes, clean_parts


def _iter_memory_slices(mv: memoryview, start: int, end: int) -> Iterator[bytes]:
    """Yield 1 MiB byte slices from a memoryview span without duplicating the whole chunk."""
    for pos in range(start, end, _STREAM_SLICE_BYTES):
        yield bytes(mv[pos : min(pos + _STREAM_SLICE_BYTES, end)])


def _iter_file_slices(path: Path, start: int, length: int) -> Iterator[bytes]:
    """Stream `length` bytes from `path` starting at `start` using a bounded buffer."""
    remaining = length
    with path.open("rb") as handle:
        handle.seek(start)
        while remaining > 0:
            chunk = handle.read(min(_STREAM_SLICE_BYTES, remaining))
            if not chunk:
                break
            remaining -= len(chunk)
            yield chunk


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
        self.chunk_threshold_bytes = _CHUNK_THRESHOLD_BYTES
        self.chunk_part_bytes = _CHUNK_PART_BYTES

    def _headers(self, content_type: str = "application/octet-stream") -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.service_key}",
            "apikey": self.service_key,
            "Content-Type": content_type,
        }

    def _object_url(self, storage_key: str) -> str:
        clean_key = _validate_storage_key(storage_key)
        return f"{self.base_url}/storage/v1/object/{self.bucket}/{clean_key}"

    def _post_object(
        self,
        storage_key: str,
        *,
        body_factory: Callable[[], bytes | Iterator[bytes]],
        content_length: int,
        content_type: str = "application/octet-stream",
        error_message: str,
        retries: int = 2,
    ) -> None:
        url = self._object_url(storage_key)
        headers = {
            **self._headers(content_type),
            "x-upsert": "false",
            "Content-Length": str(content_length),
        }
        for attempt in range(retries):
            try:
                resp = httpx.post(
                    url,
                    headers=headers,
                    content=body_factory(),
                    timeout=180.0,
                )
            except httpx.HTTPError as exc:
                logger.warning(
                    "Supabase Storage POST failed (attempt %d/%d) for %s: %r",
                    attempt + 1,
                    retries,
                    storage_key,
                    exc,
                )
                if attempt + 1 < retries:
                    time.sleep(1.0)
                    continue
                raise ServiceUnavailableError(
                    code="STORAGE_UPLOAD_FAILED",
                    message=error_message,
                ) from exc
            if resp.status_code < 400:
                return
            logger.warning(
                "Supabase Storage POST returned HTTP %s (attempt %d/%d) for %s: %s",
                resp.status_code,
                attempt + 1,
                retries,
                storage_key,
                resp.text[:300],
            )
            if resp.status_code >= 500 and attempt + 1 < retries:
                time.sleep(1.0)
                continue
            raise ServiceUnavailableError(
                code="STORAGE_UPLOAD_FAILED",
                message=error_message,
            )

    def _cleanup_parts(self, part_keys: list[str]) -> None:
        for part_key in part_keys:
            try:
                httpx.delete(self._object_url(part_key), headers=self._headers(), timeout=30.0)
            except httpx.HTTPError:
                logger.warning("Failed cleanup for partial upload part %s.", part_key)

    def _upload_chunked(
        self,
        clean_key: str,
        *,
        total_bytes: int,
        part_factory_for_span: Callable[[int, int], Callable[[], bytes | Iterator[bytes]]],
        error_message: str,
    ) -> None:
        uploaded_parts: list[str] = []
        try:
            for idx, offset in enumerate(range(0, total_bytes, self.chunk_part_bytes)):
                end = min(total_bytes, offset + self.chunk_part_bytes)
                part_key = f"{clean_key}.part.{idx:04d}"
                self._post_object(
                    part_key,
                    body_factory=part_factory_for_span(offset, end),
                    content_length=end - offset,
                    error_message=error_message,
                )
                uploaded_parts.append(part_key)
            manifest = json.dumps(
                {"magic": _CHUNK_MAGIC, "total_bytes": total_bytes, "parts": uploaded_parts},
                separators=(",", ":"),
            ).encode("utf-8")
            self._post_object(
                clean_key,
                body_factory=lambda: manifest,
                content_length=len(manifest),
                content_type="application/json",
                error_message=error_message,
            )
        except Exception:
            self._cleanup_parts(uploaded_parts)
            raise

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
        err_msg = "Failed to persist artwork in private object storage."
        clean_key = _validate_storage_key(storage_key)
        try:
            total = temp_path.stat().st_size
            if total <= self.chunk_threshold_bytes:
                self._post_object(
                    clean_key,
                    body_factory=lambda: temp_path.read_bytes(),
                    content_length=total,
                    error_message=err_msg,
                )
            else:

                def _file_part_factory(start: int, end: int) -> Callable[[], Iterator[bytes]]:
                    return lambda: _iter_file_slices(temp_path, start, end - start)

                self._upload_chunked(
                    clean_key,
                    total_bytes=total,
                    part_factory_for_span=_file_part_factory,
                    error_message=err_msg,
                )
        finally:
            temp_path.unlink(missing_ok=True)

    def put_bytes(self, storage_key: str, data: bytes) -> None:
        err_msg = "Failed to persist derived asset in private object storage."
        clean_key = _validate_storage_key(storage_key)
        total = len(data)
        if total <= self.chunk_threshold_bytes:
            self._post_object(
                clean_key,
                body_factory=lambda: data,
                content_length=total,
                error_message=err_msg,
            )
            return
        mv = memoryview(data)

        def _memory_part_factory(start: int, end: int) -> Callable[[], Iterator[bytes]]:
            return lambda: _iter_memory_slices(mv, start, end)

        self._upload_chunked(
            clean_key,
            total_bytes=total,
            part_factory_for_span=_memory_part_factory,
            error_message=err_msg,
        )

    def _read_single_bytes(self, storage_key: str) -> bytes:
        try:
            resp = httpx.get(self._object_url(storage_key), headers=self._headers(), timeout=120.0)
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

    def read_bytes(self, storage_key: str) -> bytes:
        raw = self._read_single_bytes(storage_key)
        parsed = _parse_chunk_manifest(raw)
        if parsed is None:
            return raw
        expected_total, parts = parsed
        out = bytearray()
        for part_key in parts:
            out.extend(self._read_single_bytes(part_key))
        if len(out) != expected_total:
            raise ServiceUnavailableError(
                code="STORAGE_READ_FAILED",
                message="Retrieved chunked asset size does not match manifest.",
            )
        return bytes(out)

    def _open_stream(
        self, storage_key: str
    ) -> tuple[httpx.Client, httpx.Response]:
        client = httpx.Client(timeout=120.0)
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
        return client, resp

    def iter_chunks(self, storage_key: str, *, chunk_size: int = 65_536) -> Iterator[bytes]:
        # The request is made and checked before returning, so a missing object or a storage
        # outage becomes a clean 404/503 instead of a download that breaks after "200 OK".
        client, resp = self._open_stream(storage_key)
        try:
            raw_iter = resp.iter_bytes(chunk_size=chunk_size)
            first_chunk = next(raw_iter, b"")
        except httpx.HTTPError as exc:
            resp.close()
            client.close()
            raise ServiceUnavailableError(
                code="STORAGE_READ_FAILED",
                message="Unable to stream asset from private object storage.",
            ) from exc

        if not first_chunk:
            resp.close()
            client.close()
            return iter(())

        raw_clen = resp.headers.get("content-length")
        clen = int(raw_clen) if raw_clen is not None and raw_clen.isdigit() else None
        if first_chunk.lstrip().startswith(b"{") and (
            clen is None or clen <= _CHUNK_MANIFEST_MAX_BYTES
        ):
            prefix = bytearray(first_chunk)
            while len(prefix) <= _CHUNK_MANIFEST_MAX_BYTES:
                more = next(raw_iter, None)
                if more is None:
                    break
                prefix.extend(more)
            if len(prefix) <= _CHUNK_MANIFEST_MAX_BYTES:
                parsed = _parse_chunk_manifest(bytes(prefix))
                if parsed is not None:
                    expected_total, parts = parsed
                    resp.close()
                    client.close()
                    return self._iter_chunked_manifest(
                        expected_total=expected_total, parts=parts, chunk_size=chunk_size
                    )
            first_chunk = bytes(prefix)

        def _single_chunks() -> Iterator[bytes]:
            try:
                for pos in range(0, len(first_chunk), chunk_size):
                    yield first_chunk[pos : pos + chunk_size]
                yield from raw_iter
            finally:
                resp.close()
                client.close()

        return _single_chunks()

    def _iter_chunked_manifest(
        self,
        *,
        expected_total: int,
        parts: list[str],
        chunk_size: int,
    ) -> Iterator[bytes]:
        first_client, first_resp = self._open_stream(parts[0])

        def _parts_stream() -> Iterator[bytes]:
            streamed = 0
            cur_client: httpx.Client | None = first_client
            cur_resp: httpx.Response | None = first_resp
            try:
                for idx in range(len(parts)):
                    if idx > 0:
                        cur_client, cur_resp = self._open_stream(parts[idx])
                    assert cur_resp is not None
                    for chunk in cur_resp.iter_bytes(chunk_size=chunk_size):
                        streamed += len(chunk)
                        yield chunk
                    cur_resp.close()
                    if cur_client is not None:
                        cur_client.close()
                    cur_resp = None
                    cur_client = None
                if streamed != expected_total:
                    raise ServiceUnavailableError(
                        code="STORAGE_READ_FAILED",
                        message="Streamed chunked asset length does not match manifest.",
                    )
            finally:
                if cur_resp is not None:
                    cur_resp.close()
                if cur_client is not None:
                    cur_client.close()

        return _parts_stream()

    def delete_object(self, storage_key: str) -> None:
        clean_key = _validate_storage_key(storage_key)
        parts_to_delete: list[str] = []
        try:
            head = httpx.head(self._object_url(clean_key), headers=self._headers(), timeout=15.0)
            clen = head.headers.get("content-length")
            if (
                head.status_code == 200
                and clen is not None
                and clen.isdigit()
                and int(clen) <= _CHUNK_MANIFEST_MAX_BYTES
            ):
                get_resp = httpx.get(
                    self._object_url(clean_key), headers=self._headers(), timeout=15.0
                )
                if get_resp.status_code == 200:
                    parsed = _parse_chunk_manifest(get_resp.content)
                    if parsed is not None:
                        parts_to_delete = parsed[1]
        except httpx.HTTPError:
            pass
        for key in [*parts_to_delete, clean_key]:
            try:
                httpx.delete(self._object_url(key), headers=self._headers(), timeout=30.0)
            except httpx.HTTPError:
                logger.warning("Failed deleting storage key %s cleanly.", key, exc_info=True)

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
