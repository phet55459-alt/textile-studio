"""Download responses name files safely, whatever characters the name holds."""

from pathlib import Path
from urllib.parse import unquote

import pytest
from starlette.responses import Response

from app.api.responses import attachment_disposition
from app.core.errors import NotFoundError
from app.core.security import create_signed_download_token, verify_signed_download_token
from app.services.storage.backend import LocalStorageBackend


@pytest.mark.parametrize(
    ("name", "fallback"),
    [
        ("design_rev1_layered.psd", "design_rev1_layered.psd"),
        ("डिज़ाइन.png", "download.png"),
        ("ઓમ.psd", "download.psd"),
        ("Design – final’s.tif", "Design finals.tif"),
        ("résumé.png", "resume.png"),
        ('x"y\r\n.png', "x_y.png"),
        ("a/b\c.png", "a_b_c.png"),
        ("a;b.png", "a_b.png"),
        ("..", "download"),
    ],
)
def test_disposition_is_latin1_safe_and_keeps_the_real_name(name: str, fallback: str) -> None:
    value = attachment_disposition(name)
    # Starlette encodes headers as Latin-1: this raised for non-Latin names before.
    Response(b"", headers={"Content-Disposition": value})
    assert value.startswith(f'attachment; filename="{fallback}"')
    assert "\r" not in value and "\n" not in value
    if "filename*=" in value:
        encoded = value.split("filename*=UTF-8''", 1)[1]
        decoded = unquote(encoded)
        assert "/" not in decoded and '"' not in decoded
        if name.isprintable() and not any(c in name for c in '"/\;'):
            assert decoded == name


@pytest.mark.parametrize("token", ["é.abc", "abc.é", "ड.ड", "a.b.c", "", "."])
def test_malformed_download_tokens_are_rejected_not_crashed(token: str) -> None:
    scope = {
        "expected_organization_id": "o",
        "expected_export_id": "e",
        "expected_asset_id": "a",
    }
    assert verify_signed_download_token(token, secret="s" * 32, **scope) is None
    good, _ = create_signed_download_token(
        secret="s" * 32,
        organization_id="o",
        export_id="e",
        asset_id="a",
        user_id="u",
        ttl_seconds=60,
    )
    assert verify_signed_download_token(good, secret="s" * 32, **scope) == "u"


def test_a_missing_stored_file_fails_before_any_bytes_are_streamed(tmp_path: Path) -> None:
    """A download of a lost file must be a clean 404, not "200 OK" and a broken transfer."""
    backend = LocalStorageBackend(tmp_path / "vault")
    with pytest.raises(NotFoundError):
        backend.iter_chunks("organizations/x/missing.psd")  # raised at the call, not on next()
    backend.put_bytes("organizations/x/file.psd", b"8BPS" + b"\x00" * 200_000)
    stream = backend.iter_chunks("organizations/x/file.psd", chunk_size=65_536)
    assert b"".join(stream) == b"8BPS" + b"\x00" * 200_000
