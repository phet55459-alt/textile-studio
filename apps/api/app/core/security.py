"""Cryptographic token generation, hashing, and password verification helpers."""

import base64
import hashlib
import hmac
import secrets
import time

_SCRYPT_N = 2**14
_SCRYPT_R = 8
_SCRYPT_P = 1
_SCRYPT_DKLEN = 32


def generate_opaque_token(nbytes: int = 32) -> str:
    """Generate a URL-safe high-entropy opaque token."""
    return secrets.token_urlsafe(nbytes)


def hash_token(raw_token: str) -> str:
    """Return a SHA-256 hex digest for storing session/refresh/CSRF/invite tokens safely."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def verify_token_hash(raw_token: str, expected_hash: str) -> bool:
    """Constant-time verification of an opaque token against its stored SHA-256 hex digest."""
    computed = hash_token(raw_token)
    return hmac.compare_digest(computed, expected_hash)


def hash_password(password: str) -> str:
    """Hash a password using scrypt with a random 16-byte salt (for local/test provider)."""
    salt = secrets.token_bytes(16)
    derived = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=_SCRYPT_DKLEN,
    )
    salt_b64 = base64.b64encode(salt).decode("ascii")
    derived_b64 = base64.b64encode(derived).decode("ascii")
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${salt_b64}${derived_b64}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Constant-time password verification against a stored scrypt hash."""
    parts = stored_hash.split("$")
    if len(parts) != 6 or parts[0] != "scrypt":
        return False
    try:
        n = int(parts[1])
        r = int(parts[2])
        p = int(parts[3])
        salt = base64.b64decode(parts[4].encode("ascii"))
        expected = base64.b64decode(parts[5].encode("ascii"))
    except (ValueError, TypeError):
        return False

    derived = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=n,
        r=r,
        p=p,
        dklen=len(expected),
    )
    return hmac.compare_digest(derived, expected)


def create_signed_download_token(
    *,
    secret: str,
    organization_id: str,
    export_id: str,
    asset_id: str,
    user_id: str,
    ttl_seconds: int,
) -> tuple[str, int]:
    """Issue a short-lived HMAC-SHA256 download token bound to export, org, asset, and user."""
    expires_at_ts = int(time.time()) + max(1, int(ttl_seconds))
    payload = f"{organization_id}:{export_id}:{asset_id}:{user_id}:{expires_at_ts}"
    payload_b64 = base64.urlsafe_b64encode(payload.encode("utf-8")).decode("ascii").rstrip("=")
    sig = hmac.new(secret.encode("utf-8"), payload_b64.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{payload_b64}.{sig}", expires_at_ts


def verify_signed_download_token(
    token: str,
    *,
    secret: str,
    expected_organization_id: str,
    expected_export_id: str,
    expected_asset_id: str,
    now_ts: int | None = None,
) -> str | None:
    """
    Verify an expiring export download token and return the authorized user_id if valid,
    or None if malformed, tampered, scope-mismatched, or expired.
    """
    # Tokens are ASCII by construction; anything else is tampered (and would make the
    # encoders and compare_digest below raise instead of rejecting it).
    if not token.isascii():
        return None
    parts = token.split(".")
    if len(parts) != 2:
        return None
    payload_b64, sig_hex = parts
    expected_sig = hmac.new(
        secret.encode("utf-8"), payload_b64.encode("ascii"), hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(sig_hex, expected_sig):
        return None
    padded = payload_b64 + "=" * (-len(payload_b64) % 4)
    try:
        decoded = base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8")
        org_id, exp_id, asset_id, user_id, expires_str = decoded.split(":")
        expires_at = int(expires_str)
    except (ValueError, UnicodeDecodeError):
        return None

    current_ts = int(time.time()) if now_ts is None else int(now_ts)
    if expires_at < current_ts:
        return None
    if not (
        hmac.compare_digest(org_id, expected_organization_id)
        and hmac.compare_digest(exp_id, expected_export_id)
        and hmac.compare_digest(asset_id, expected_asset_id)
    ):
        return None
    return user_id
