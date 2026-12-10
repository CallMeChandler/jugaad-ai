"""Isolated screenshot sanitizer process.

Invoked by `app.snapshots.sanitize_isolated` with the image bytes on stdin.
Decodes PNG/JPEG/WebP with Pillow (decompression-bomb limits enforced, first
frame only), applies EXIF orientation, flattens to RGB on white, downsizes to at
most `MAX_SIDE` pixels, and re-encodes. Re-encoding from pixels drops every
metadata chunk (EXIF, GPS, XMP, ICC, text chunks).

Output on stdout: one JSON line `{"width", "height", "mime"}` followed by the
encoded bytes, or a single JSON line `{"error": code}`. The parent applies CPU,
memory, file-size and time limits and kills the process on timeout. No network
or file access is needed here.
"""

from __future__ import annotations

import io
import json
import sys
import warnings

MAX_SIDE = 2048
MAX_PIXELS = 36_000_000  # e.g. 8000 x 4500; larger inputs are rejected, not decoded
PNG_LIMIT = 4 * 1024 * 1024  # above this, fall back to JPEG
JPEG_QUALITY = 85
ALLOWED_FORMATS = ("PNG", "JPEG", "WEBP")


def sanitize(data: bytes) -> tuple[dict[str, object], bytes]:
    from PIL import Image, ImageOps

    Image.MAX_IMAGE_PIXELS = MAX_PIXELS
    warnings.simplefilter("error", Image.DecompressionBombWarning)
    with Image.open(io.BytesIO(data), formats=ALLOWED_FORMATS) as src:
        width, height = src.size
        if width < 1 or height < 1 or width * height > MAX_PIXELS:
            return {"error": "image_too_large"}, b""
        src.seek(0)  # first frame only (animated PNG/WebP)
        src.draft("RGB", (MAX_SIDE, MAX_SIDE))  # JPEG: decode at reduced scale
        img = ImageOps.exif_transpose(src) or src
        img.load()
        if img.mode in ("RGBA", "LA", "PA") or (img.mode == "P" and "transparency" in img.info):
            rgba = img.convert("RGBA")
            flat = Image.new("RGB", rgba.size, (255, 255, 255))
            flat.paste(rgba, mask=rgba.getchannel("A"))
            img = flat
        else:
            img = img.convert("RGB")
        img.thumbnail((MAX_SIDE, MAX_SIDE), Image.Resampling.LANCZOS)
        out = io.BytesIO()
        img.save(out, format="PNG", optimize=True)
        mime = "image/png"
        if out.tell() > PNG_LIMIT:
            out = io.BytesIO()
            img.save(out, format="JPEG", quality=JPEG_QUALITY, optimize=True)
            mime = "image/jpeg"
        return {"width": img.width, "height": img.height, "mime": mime}, out.getvalue()


def main() -> None:
    data = sys.stdin.buffer.read()
    try:
        meta, body = sanitize(data)
    except Exception as exc:  # any decoder failure is a rejection
        from PIL import Image

        code = (
            "image_too_large"
            if isinstance(exc, (Image.DecompressionBombError, Image.DecompressionBombWarning))
            else "image_invalid"
        )
        meta, body = {"error": code}, b""
    sys.stdout.buffer.write(json.dumps(meta).encode() + b"\n" + body)
    sys.stdout.buffer.flush()


if __name__ == "__main__":
    main()
