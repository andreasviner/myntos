"""Isolated child-process normaliser for optional feedback screenshots.

Invoked via ``python -I -m myntos.domain.feedback._screenshot_worker`` so native
image decoders never run inside the API process. Strips all EXIF, GPS, ICC, and
PNG text metadata by pasting onto a fresh opaque RGB canvas, keeping UI text
sharp while bounding pixel count and memory.
"""

from __future__ import annotations

import io
import struct
import sys
import zlib
from typing import Final

# Cap decoded pixels before Pillow allocates a framebuffer (decompression bomb guard).
_MAX_INPUT_BYTES: Final = 5 * 1024 * 1024
_MAX_PIXELS: Final = 16_000_000
_CHILD_ADDRESS_SPACE: Final = 2 * 1024 * 1024 * 1024
_CHILD_TIMEOUT_SECONDS: Final = 20.0
_MAX_INPUT_DIMENSION: Final = 10_000
_MAX_ASPECT_RATIO: Final = 25
_MAX_DIMENSION: Final = 1920
# Keep lossless PNG for crisp UI screenshots when reasonably small; switch to
# high-quality baseline JPEG for large photographic screenshots.
_MAX_PNG_BYTES: Final = 1_500_000
_ALLOWED_FORMATS: Final = frozenset({"JPEG", "PNG", "WEBP"})


def normalize_screenshot_bytes(content: bytes) -> tuple[bytes, str]:
    """Decode PNG/JPEG/WebP bytes and return ``(clean_bytes, content_type)``.

    Strips all EXIF/XMP/ICC/tEXt metadata by copying pixels onto a fresh opaque
    RGB canvas and re-encoding cleanly.
    """
    from PIL import Image, ImageOps

    Image.MAX_IMAGE_PIXELS = _MAX_PIXELS
    with Image.open(io.BytesIO(content)) as source:
        if source.format not in _ALLOWED_FORMATS:
            raise ValueError(f"unsupported screenshot format: {source.format!r}")
        width, height = source.size
        if (
            width <= 0
            or height <= 0
            or width > _MAX_INPUT_DIMENSION
            or height > _MAX_INPUT_DIMENSION
            or width * height > _MAX_PIXELS
            or max(width, height) / min(width, height) > _MAX_ASPECT_RATIO
        ):
            raise ValueError("screenshot dimensions out of bounds")
        try:
            upright = ImageOps.exif_transpose(source)
        except (
            AttributeError,
            EOFError,
            IndexError,
            KeyError,
            OverflowError,
            TypeError,
            ZeroDivisionError,
            struct.error,
            zlib.error,
        ) as error:
            # Crafted EXIF or compressed chunks must fail as a clean 422 ValueError
            # rather than triggering an unexpected worker error on /drift/.
            raise ValueError("malformed screenshot EXIF metadata") from error
        try:
            upright.thumbnail((_MAX_DIMENSION, _MAX_DIMENSION), Image.Resampling.LANCZOS)
            with_alpha = upright.convert("RGBA")
        except (EOFError, OverflowError, struct.error, zlib.error) as error:
            raise ValueError("malformed screenshot pixel data") from error
        clean = Image.new("RGB", with_alpha.size, (255, 255, 255))
        clean.paste(with_alpha, mask=with_alpha.getchannel("A"))

    png_out = io.BytesIO()
    clean.save(png_out, format="PNG", optimize=True)
    png_bytes = png_out.getvalue()
    if len(png_bytes) <= _MAX_PNG_BYTES:
        return png_bytes, "image/png"

    jpg_out = io.BytesIO()
    clean.save(jpg_out, format="JPEG", quality=88, progressive=False, optimize=True)
    return jpg_out.getvalue(), "image/jpeg"


def _main() -> int:
    from myntos.core.media_subprocess import apply_media_worker_limits

    apply_media_worker_limits(_CHILD_ADDRESS_SPACE, cpu_seconds=int(_CHILD_TIMEOUT_SECONDS))
    try:
        raw = sys.stdin.buffer.read(_MAX_INPUT_BYTES + 1)
        if len(raw) > _MAX_INPUT_BYTES:
            raise ValueError("screenshot exceeds input byte cap")
        data, content_type = normalize_screenshot_bytes(raw)
    except Exception as error:
        print(type(error).__name__, file=sys.stderr)
        return 1
    # Single header line (content type) followed by raw normalised image bytes.
    sys.stdout.buffer.write(content_type.encode("ascii") + b"\n" + data)
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
