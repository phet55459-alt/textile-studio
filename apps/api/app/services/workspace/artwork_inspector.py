"""Untrusted image validation, magic-byte inspection, metadata extraction, and safe previews."""

import io
import math
import re
import warnings
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pyvips  # type: ignore[import-untyped]
from PIL import ExifTags, Image, ImageOps, UnidentifiedImageError

from app.core.config import Settings
from app.core.errors import BadRequestError

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_JPEG_SIGNATURE = b"\xff\xd8\xff"

_EXT_TO_FORMAT: dict[str, str] = {
    ".png": "png",
    ".jpg": "jpeg",
    ".jpeg": "jpeg",
}

_FORMAT_TO_CANONICAL_EXT: dict[str, str] = {
    "png": "png",
    "jpeg": "jpg",
}

_FORMAT_TO_MIME: dict[str, str] = {
    "png": "image/png",
    "jpeg": "image/jpeg",
}

_CONTROL_OR_UNSAFE_RE = re.compile(r"[\x00-\x1f\x7f<>:\"/\\|?*]+")


@dataclass(frozen=True)
class InspectedArtworkMetadata:
    """Verified image metadata extracted server-side after signature & pixel validation."""

    normalized_filename: str
    canonical_extension: str
    format_name: str
    mime_type: str
    width: int
    height: int
    colour_mode: str
    has_alpha: bool
    embedded_dpi_x: float | None
    embedded_dpi_y: float | None
    embedded_metadata: dict[str, Any] = field(default_factory=dict)


def normalize_original_filename(raw_filename: str | None) -> tuple[str, str]:
    """Normalize an uploaded client filename safely against path traversal and unsafe characters."""
    if not raw_filename:
        raise BadRequestError(
            code="INVALID_FILENAME", message="Uploaded file must have a filename."
        )

    stripped = raw_filename.replace("\x00", "").strip()
    if not stripped:
        raise BadRequestError(
            code="INVALID_FILENAME", message="Uploaded file must have a filename."
        )

    # Reject explicit path traversal segments before stripping directory prefixes.
    parts = [p for p in re.split(r"[/\\]+", stripped) if p]
    if not parts or any(segment in (".", "..") for segment in parts):
        raise BadRequestError(
            code="INVALID_FILENAME",
            message="Filename contains disallowed path traversal segments.",
        )

    leaf = parts[-1]
    cleaned = _CONTROL_OR_UNSAFE_RE.sub("_", leaf).strip(" .")
    if not cleaned or "." not in cleaned:
        raise BadRequestError(
            code="UNSUPPORTED_FILE_TYPE",
            message="Filename must include a supported .png, .jpg, or .jpeg extension.",
        )

    stem, ext = cleaned.rsplit(".", 1)
    safe_stem = re.sub(r"\s+", " ", stem).strip("._ ") or "artwork"
    ext_with_dot = f".{ext.lower()}"
    if ext_with_dot not in _EXT_TO_FORMAT:
        raise BadRequestError(
            code="UNSUPPORTED_FILE_TYPE",
            message="Only PNG and JPEG/JPG artwork files are supported.",
        )

    max_stem_len = 255 - len(ext_with_dot)
    safe_stem = safe_stem[:max_stem_len]
    return f"{safe_stem}{ext_with_dot}", ext_with_dot


def detect_magic_format(header_bytes: bytes) -> str | None:
    """Detect supported raster container strictly by file header signature (magic bytes)."""
    if len(header_bytes) >= len(_PNG_SIGNATURE) and header_bytes.startswith(_PNG_SIGNATURE):
        return "png"
    if len(header_bytes) >= len(_JPEG_SIGNATURE) and header_bytes.startswith(_JPEG_SIGNATURE):
        return "jpeg"
    return None


def _extract_positive_dpi(raw_dpi: object) -> tuple[float | None, float | None]:
    if not isinstance(raw_dpi, tuple) or len(raw_dpi) < 2:
        return None, None
    try:
        dx = float(raw_dpi[0])
        dy = float(raw_dpi[1])
    except (TypeError, ValueError):
        return None, None
    if not (math.isfinite(dx) and math.isfinite(dy)) or dx <= 0 or dy <= 0:
        return None, None
    return round(dx, 2), round(dy, 2)


_SAFE_EXIF_TAGS: frozenset[str] = frozenset(
    {
        "Orientation",
        "Make",
        "Model",
        "Software",
        "DateTime",
        "DateTimeOriginal",
        "ColorSpace",
        "Artist",
        "Copyright",
        "ResolutionUnit",
    }
)


def _sanitize_scalar(value: object) -> str | int | float | bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return round(value, 4) if math.isfinite(value) else None
    if isinstance(value, bytes):
        try:
            decoded = value.decode("utf-8", errors="ignore").replace("\x00", "").strip()
        except Exception:
            return None
        return decoded[:200] if decoded else None
    if isinstance(value, str):
        cleaned = value.replace("\x00", "").strip()
        return cleaned[:200] if cleaned else None
    return None


def _extract_icc_description(raw_profile: bytes) -> str | None:
    """Safely extract printable ASCII ICC description snippet without trusting malformed tags."""
    if not raw_profile:
        return None
    marker = b"desc"
    idx = raw_profile.find(marker)
    if idx != -1 and idx + 16 < len(raw_profile):
        candidate = raw_profile[idx + 12 : idx + 120]
        ascii_chars = "".join(chr(b) for b in candidate if 32 <= b < 127).strip()
        if ascii_chars:
            return ascii_chars[:120]
    return None


def _extract_safe_embedded_metadata(image: Image.Image) -> dict[str, Any]:
    """Extract safe EXIF, ICC profile, and container metadata without failing on missing tags."""
    extracted: dict[str, Any] = {}

    icc_raw = image.info.get("icc_profile")
    if isinstance(icc_raw, (bytes, bytearray)) and len(icc_raw) > 0:
        extracted["has_icc_profile"] = True
        extracted["icc_profile_bytes"] = len(icc_raw)
        desc = _extract_icc_description(bytes(icc_raw))
        if desc:
            extracted["icc_profile_description"] = desc

    if "gamma" in image.info:
        gamma_val = _sanitize_scalar(image.info.get("gamma"))
        if gamma_val is not None:
            extracted["gamma"] = gamma_val

    if "progressive" in image.info and isinstance(image.info.get("progressive"), bool):
        extracted["progressive"] = bool(image.info.get("progressive"))

    if "interlace" in image.info and isinstance(image.info.get("interlace"), (bool, int)):
        extracted["interlaced"] = bool(image.info.get("interlace"))

    exif_map: dict[str, str | int | float | bool] = {}
    try:
        raw_exif = image.getexif()
        for tag_id, raw_val in raw_exif.items():
            tag_name = str(ExifTags.TAGS.get(tag_id, ""))
            if tag_name not in _SAFE_EXIF_TAGS:
                continue
            cleaned = _sanitize_scalar(raw_val)
            if cleaned is not None:
                exif_map[tag_name] = cleaned
    except Exception:
        # Malformed EXIF blocks in otherwise valid raster images must not block artwork intake.
        exif_map = {}

    if exif_map:
        extracted["exif"] = exif_map

    png_text: dict[str, str] = {}
    for key, raw_val in image.info.items():
        if key in (
            "icc_profile",
            "exif",
            "dpi",
            "gamma",
            "progressive",
            "interlace",
            "transparency",
        ):
            continue
        if len(png_text) >= 8:
            break
        cleaned = _sanitize_scalar(raw_val)
        if isinstance(cleaned, str) and key.isascii() and len(key) <= 40:
            png_text[key] = cleaned
    if png_text:
        extracted["container_text"] = png_text

    return extracted


def inspect_artwork_file(
    file_path: Path,
    *,
    raw_filename: str | None,
    settings: Settings,
) -> InspectedArtworkMetadata:
    """Validate extension, magic bytes, dimensions, pixel limit, and full decode integrity."""
    normalized_filename, ext_with_dot = normalize_original_filename(raw_filename)
    ext_format = _EXT_TO_FORMAT[ext_with_dot]
    if ext_format not in settings.allowed_upload_formats:
        raise BadRequestError(
            code="UNSUPPORTED_FILE_TYPE",
            message=(
                f"Format '{ext_format.upper()}' is disabled. Allowed formats: "
                + ", ".join(fmt.upper() for fmt in settings.allowed_upload_formats)
            ),
        )

    with file_path.open("rb") as handle:
        header = handle.read(16)
    if len(header) < 3:
        raise BadRequestError(
            code="CORRUPT_IMAGE_FILE",
            message="Uploaded file is empty or too short to be a valid image.",
        )

    magic_format = detect_magic_format(header)
    if magic_format is None:
        raise BadRequestError(
            code="UNSUPPORTED_FILE_TYPE",
            message="File signature is not a valid PNG or JPEG artwork image.",
        )
    if magic_format != ext_format:
        raise BadRequestError(
            code="EXTENSION_SIGNATURE_MISMATCH",
            message=(
                f"File extension '{ext_with_dot}' does not match its internal "
                f"{magic_format.upper()} signature."
            ),
        )

    previous_max = Image.MAX_IMAGE_PIXELS
    Image.MAX_IMAGE_PIXELS = settings.max_image_pixels
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)

            # Pass 1: inspect header & structural container checksums/markers.
            with Image.open(file_path, formats=["PNG", "JPEG"]) as img:
                pil_format = (img.format or "").lower()
                if pil_format != magic_format:
                    raise BadRequestError(
                        code="UNSUPPORTED_FILE_TYPE",
                        message="Image container format could not be verified safely.",
                    )
                width, height = img.size
                if width <= 0 or height <= 0:
                    raise BadRequestError(
                        code="CORRUPT_IMAGE_FILE",
                        message="Image dimensions must be positive.",
                    )
                if (
                    width > settings.max_image_dimension_px
                    or height > settings.max_image_dimension_px
                ):
                    raise BadRequestError(
                        code="IMAGE_DIMENSIONS_EXCEEDED",
                        message=(
                            f"Image dimensions {width}×{height} px exceed configured axis cap of "
                            f"{settings.max_image_dimension_px} px."
                        ),
                    )
                if width * height > settings.max_image_pixels:
                    raise BadRequestError(
                        code="IMAGE_TOO_LARGE_PIXELS",
                        message=(
                            f"Image resolution ({width * height:,} px) exceeds maximum allowed "
                            f"{settings.max_image_pixels:,} pixels."
                        ),
                    )
                img.verify()

            # Pass 2: verify full raster decode & extract accurate colour/alpha/DPI metadata.
            with Image.open(file_path, formats=["PNG", "JPEG"]) as img_decode:
                img_decode.load()
                exif = img_decode.getexif()
                orientation = int(exif.get(274, 1) or 1)
                if orientation in (5, 6, 7, 8):
                    width, height = height, width
                colour_mode = str(img_decode.mode)
                has_alpha = colour_mode in ("RGBA", "LA", "PA") or (
                    "transparency" in img_decode.info
                )
                dpi_x, dpi_y = _extract_positive_dpi(img_decode.info.get("dpi"))
                embedded_metadata = _extract_safe_embedded_metadata(img_decode)
    except BadRequestError:
        raise
    except (Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
        raise BadRequestError(
            code="IMAGE_TOO_LARGE_PIXELS",
            message="Image exceeds decompression safety pixel ceiling.",
        ) from exc
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError, EOFError) as exc:
        raise BadRequestError(
            code="CORRUPT_IMAGE_FILE",
            message="Uploaded image is corrupt or incomplete and could not be decoded.",
        ) from exc
    finally:
        Image.MAX_IMAGE_PIXELS = previous_max

    return InspectedArtworkMetadata(
        normalized_filename=normalized_filename,
        canonical_extension=_FORMAT_TO_CANONICAL_EXT[magic_format],
        format_name=magic_format,
        mime_type=_FORMAT_TO_MIME[magic_format],
        width=width,
        height=height,
        colour_mode=colour_mode,
        has_alpha=has_alpha,
        embedded_dpi_x=dpi_x,
        embedded_dpi_y=dpi_y,
        embedded_metadata=embedded_metadata,
    )


def generate_thumbnail_png_bytes(
    source_path: Path,
    *,
    settings: Settings,
) -> bytes:
    """Create a browser-safe, ICC-normalized PNG preview without altering the source original."""
    max_dim = settings.thumbnail_max_size_px
    try:
        header = pyvips.Image.new_from_file(str(source_path), access="sequential")
        if header.width * header.height <= settings.max_image_pixels:
            thumb = pyvips.Image.thumbnail(
                str(source_path), max_dim, height=max_dim, no_rotate=False
            )
            thumb = thumb.copy_memory()
            fields = set(thumb.get_fields())
            has_alpha_band = thumb.hasalpha() and thumb.bands >= 2
            alpha_band = thumb[thumb.bands - 1] if has_alpha_band else None
            color_bands = thumb[: thumb.bands - 1] if has_alpha_band else thumb
            if "icc-profile-data" in fields:
                try:
                    color_bands = color_bands.icc_transform("srgb", embedded=True)
                except pyvips.Error:
                    if str(color_bands.interpretation) not in ("srgb", "b-w"):
                        color_bands = color_bands.colourspace("srgb")
            elif str(color_bands.interpretation) not in ("srgb", "b-w"):
                color_bands = color_bands.colourspace("srgb")
            thumb = (
                color_bands.bandjoin(alpha_band)
                if alpha_band is not None
                else color_bands
            )
            return bytes(thumb.write_to_buffer(".png"))
    except Exception:
        pass

    previous_max = Image.MAX_IMAGE_PIXELS
    Image.MAX_IMAGE_PIXELS = settings.max_image_pixels
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(source_path, formats=["PNG", "JPEG"]) as img:
                oriented = ImageOps.exif_transpose(img)
                if oriented.mode not in ("RGB", "RGBA", "L", "LA"):
                    if "A" in oriented.getbands() or "transparency" in oriented.info:
                        converted = oriented.convert("RGBA")
                    else:
                        converted = oriented.convert("RGB")
                else:
                    converted = oriented.copy()

                converted.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
                out = io.BytesIO()
                converted.save(out, format="PNG", optimize=True)
                return out.getvalue()
    finally:
        Image.MAX_IMAGE_PIXELS = previous_max
