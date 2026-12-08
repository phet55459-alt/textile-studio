"""Response helpers shared by the download routes."""

import re
import unicodedata
from urllib.parse import quote

_UNSAFE_ASCII = re.compile(r'[\x00-\x1f\x7f"\\/;]+')


def _to_ascii(text: str) -> str:
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")


def attachment_disposition(filename: str) -> str:
    """Build a ``Content-Disposition: attachment`` value that is safe for any filename.

    HTTP headers are Latin-1, so a raw non-ASCII name (Hindi or Gujarati text, or even a
    curly quote or an en dash) made the response fail with a server error. Browsers get an
    ASCII fallback in ``filename`` and the real name, percent-encoded, in ``filename*``
    (RFC 6266 and RFC 5987). Quotes, slashes and control characters never reach the header.
    """
    name = _UNSAFE_ASCII.sub("_", filename).strip(" .") or "download"
    stem, dot, ext = name.rpartition(".") if "." in name else (name, "", "")
    ascii_stem = re.sub(r"\s+", " ", _to_ascii(stem)).strip(" ._")
    ascii_ext = _to_ascii(ext).strip(" .")
    # Nothing readable survives in ASCII: keep the extension so the file still opens.
    ascii_name = (ascii_stem or "download") + (f".{ascii_ext}" if dot and ascii_ext else "")
    value = f'attachment; filename="{ascii_name}"'
    if ascii_name != name:
        value += f"; filename*=UTF-8''{quote(name, safe='')}"
    return value
