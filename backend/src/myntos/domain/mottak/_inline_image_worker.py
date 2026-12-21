"""Isolated child-process normaliser for inline receipt images and QR codes.

Invoked via ``python -I -m myntos.domain.mottak._inline_image_worker`` so native
image decoders never run inside the API process (SEC-28). Reads a JSON object
``{key: base64_bytes}`` from stdin and writes ``{key: {"w": int, "h": int,
"b64": base64_jpeg}}`` to stdout, silently dropping malformed images and tiny
tracking pixels (< 16x16 px).
"""

from __future__ import annotations

import base64
import io
import json
import sys
from typing import Final

_MAX_PIXELS: Final = 12_000_000
_CHILD_ADDRESS_SPACE: Final = 2 * 1024 * 1024 * 1024
_MAX_IMAGES: Final = 6
_MAX_INPUT_BYTES_PER_IMAGE: Final = 2 * 1024 * 1024
_MIN_DIMENSION_PX: Final = 16
_MAX_DIMENSION_PX: Final = 800
_ALLOWED_FORMATS: Final = frozenset({"JPEG", "PNG", "WEBP", "GIF"})


def normalize_inline_image(content: bytes) -> tuple[bytes, int, int] | None:
    """Decode one inline image and re-encode as baseline RGB JPEG on white."""
    if not content or len(content) > _MAX_INPUT_BYTES_PER_IMAGE:
        return None
    from PIL import Image, ImageOps

    Image.MAX_IMAGE_PIXELS = _MAX_PIXELS
    with Image.open(io.BytesIO(content)) as source:
        if source.format not in _ALLOWED_FORMATS:
            return None
        width, height = source.size
        if width < _MIN_DIMENSION_PX or height < _MIN_DIMENSION_PX or width * height > _MAX_PIXELS:
            return None
        # Skip extreme 1px-strip dividers/spacers.
        if max(width, height) / min(width, height) > 25:
            return None
        upright = ImageOps.exif_transpose(source)
        if upright.width > _MAX_DIMENSION_PX or upright.height > _MAX_DIMENSION_PX:
            upright.thumbnail((_MAX_DIMENSION_PX, _MAX_DIMENSION_PX), Image.Resampling.LANCZOS)
        with_alpha = upright.convert("RGBA")
        clean = Image.new("RGB", with_alpha.size, (255, 255, 255))
        clean.paste(with_alpha, mask=with_alpha.getchannel("A"))
        out_w, out_h = clean.size

    out = io.BytesIO()
    clean.save(out, format="JPEG", quality=90, progressive=False, optimize=True)
    return out.getvalue(), out_w, out_h


def _main() -> int:
    from myntos.core.media_subprocess import apply_media_worker_limits

    apply_media_worker_limits(_CHILD_ADDRESS_SPACE)
    try:
        payload = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return 1
    if not isinstance(payload, dict):
        return 1

    results: dict[str, dict[str, object]] = {}
    for key, encoded in list(payload.items())[:_MAX_IMAGES]:
        if not isinstance(key, str) or not isinstance(encoded, str):
            continue
        try:
            raw = base64.b64decode(encoded, validate=True)
            normalised = normalize_inline_image(raw)
        except Exception:  # noqa: S112 - drop malformed untrusted inline email image safely
            continue
        if normalised is None:
            continue
        jpeg_bytes, width, height = normalised
        results[key] = {
            "w": width,
            "h": height,
            "b64": base64.b64encode(jpeg_bytes).decode("ascii"),
        }

    sys.stdout.buffer.write(json.dumps(results).encode("utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
