"""Isolated child-process normaliser for uploaded company invoice logos.

Invoked via ``python -I -m myntos.domain.faktura._logo_worker`` so native image
decoders never run inside the API process. Keeps zero ``myntos`` imports at
module scope to minimise child startup overhead.
"""

from __future__ import annotations

import io
import sys
from typing import Final

# Cap decoded pixels before Pillow allocates a framebuffer (decompression bomb guard).
_MAX_PIXELS: Final = 16_000_000
_CHILD_ADDRESS_SPACE: Final = 2 * 1024 * 1024 * 1024
# Crisp on 300 DPI PDF headers (max drawn size is 132 x 36 pt -> ~550 x 150 px).
_MAX_WIDTH: Final = 600
_MAX_HEIGHT: Final = 240
_ALLOWED_FORMATS: Final = frozenset({"JPEG", "PNG", "WEBP"})


def normalize_logo_bytes(content: bytes) -> bytes:
    """Decode JPEG/PNG/WebP bytes and re-encode as a clean baseline RGB JPEG.

    Strips all EXIF/XMP/ICC metadata by pasting onto a fresh white RGB canvas,
    handles PNG/WebP alpha transparency cleanly, and scales down to fit the header.
    """
    from PIL import Image, ImageOps

    Image.MAX_IMAGE_PIXELS = _MAX_PIXELS
    with Image.open(io.BytesIO(content)) as source:
        if source.format not in _ALLOWED_FORMATS:
            raise ValueError(f"unsupported logo format: {source.format!r}")
        width, height = source.size
        if width <= 0 or height <= 0 or width * height > _MAX_PIXELS:
            raise ValueError("logo dimensions out of bounds")
        upright = ImageOps.exif_transpose(source)
        upright.thumbnail((_MAX_WIDTH, _MAX_HEIGHT), Image.Resampling.LANCZOS)
        with_alpha = upright.convert("RGBA")
        clean = Image.new("RGB", with_alpha.size, (255, 255, 255))
        clean.paste(with_alpha, mask=with_alpha.getchannel("A"))

    out = io.BytesIO()
    # Baseline sequential JPEG (progressive=False) is universally supported by
    # PDF /DCTDecode viewers without extra filters.
    clean.save(out, format="JPEG", quality=90, progressive=False, optimize=True)
    return out.getvalue()


def _main() -> int:
    from myntos.core.media_subprocess import apply_media_worker_limits

    apply_media_worker_limits(_CHILD_ADDRESS_SPACE)
    try:
        result = normalize_logo_bytes(sys.stdin.buffer.read())
    except Exception as error:
        print(type(error).__name__, file=sys.stderr)
        return 1
    sys.stdout.buffer.write(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
