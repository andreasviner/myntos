"""Isolated child-process normaliser for uploaded company invoice logos.

Invoked via ``python -I -m myntos.domain.faktura._logo_worker`` so native image
decoders never run inside the API process. Keeps zero ``myntos`` imports at
module scope to minimise child startup overhead.
"""

from __future__ import annotations

import io
import sys
from typing import Final

# Cap decoded pixels and input/edge bounds before Pillow allocates a framebuffer
# (decompression bomb and extreme aspect-ratio guards).
_MAX_INPUT_BYTES: Final = 2 * 1024 * 1024
_MAX_PIXELS: Final = 16_000_000
_MAX_EDGE_PX: Final = 10_000
_CHILD_ADDRESS_SPACE: Final = 2 * 1024 * 1024 * 1024
_CHILD_TIMEOUT_SECONDS: Final = 20.0
# Crisp on 300 DPI PDF headers (max drawn size is 132 x 36 pt -> ~550 x 150 px).
_MAX_WIDTH: Final = 600
_MAX_HEIGHT: Final = 240
_ALLOWED_FORMATS: Final = frozenset({"JPEG", "PNG", "WEBP"})


def _dims_valid(width: int, height: int) -> bool:
    return (
        0 < width <= _MAX_EDGE_PX and 0 < height <= _MAX_EDGE_PX and width * height <= _MAX_PIXELS
    )


def normalize_logo_bytes(content: bytes) -> bytes:
    """Decode JPEG/PNG/WebP bytes and re-encode as a clean baseline RGB JPEG.

    Strips all EXIF/XMP/ICC metadata by pasting onto a fresh white RGB canvas,
    handles PNG/WebP alpha transparency cleanly, and scales down to fit the header.
    """
    if not content or len(content) > _MAX_INPUT_BYTES:
        raise ValueError("logo payload empty or exceeds byte limit")
    from PIL import Image, ImageOps

    previous_limit = Image.MAX_IMAGE_PIXELS
    Image.MAX_IMAGE_PIXELS = _MAX_PIXELS
    try:
        with Image.open(io.BytesIO(content)) as source:
            if source.format not in _ALLOWED_FORMATS:
                raise ValueError(f"unsupported logo format: {source.format!r}")
            if not _dims_valid(*source.size):
                raise ValueError("logo dimensions out of bounds")
            upright = ImageOps.exif_transpose(source)
            if not _dims_valid(upright.width, upright.height):
                raise ValueError("transposed logo dimensions out of bounds")
            upright.thumbnail((_MAX_WIDTH, _MAX_HEIGHT), Image.Resampling.LANCZOS)
            with_alpha = upright.convert("RGBA")
            clean = Image.new("RGB", with_alpha.size, (255, 255, 255))
            clean.paste(with_alpha, mask=with_alpha.getchannel("A"))
    finally:
        Image.MAX_IMAGE_PIXELS = previous_limit

    out = io.BytesIO()
    # Baseline sequential JPEG (progressive=False) is universally supported by
    # PDF /DCTDecode viewers without extra filters.
    clean.save(out, format="JPEG", quality=90, progressive=False, optimize=True)
    return out.getvalue()


def _main() -> int:
    from myntos.core.media_subprocess import apply_media_worker_limits

    apply_media_worker_limits(_CHILD_ADDRESS_SPACE, cpu_seconds=int(_CHILD_TIMEOUT_SECONDS))
    try:
        raw = sys.stdin.buffer.read(_MAX_INPUT_BYTES + 1)
        if not raw or len(raw) > _MAX_INPUT_BYTES:
            raise ValueError("logo stdin empty or exceeds byte limit")
        result = normalize_logo_bytes(raw)
    except Exception as error:
        print(type(error).__name__, file=sys.stderr)
        return 1
    sys.stdout.buffer.write(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
