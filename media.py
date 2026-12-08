"""Uploaded images (sponsor product photos).

Every upload is re-encoded with Pillow, so only a clean JPEG is ever stored or
served (no EXIF/GPS, no scripts hidden in the file): turned upright, padded to a
square with its own edge colour (the cards crop to a square, so nothing gets cut
off), at most SIZE px, compressed.

Where it goes:
- MEDIA_BUCKET set (Cloud Run): a public Cloud Storage bucket, under a new name
  each time, so it can be cached for a year and replacing a photo is just a new URL.
- not set (local docker): static/uploads/, served by Flask.
"""

from __future__ import annotations

import io
import os
import re
import secrets

from PIL import Image, ImageOps, UnidentifiedImageError

SIZE = 900
MAX_BYTES = 15 * 1024 * 1024
Image.MAX_IMAGE_PIXELS = 60_000_000  # refuse decompression bombs
BUCKET = os.environ.get("MEDIA_BUCKET", "").strip()
LOCAL_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static", "uploads")

_client = None


def clean_image(data: bytes) -> bytes:
    """Any photo/screenshot -> square JPEG bytes. ValueError if it isn't an image."""
    if not data:
        raise ValueError("Choose a photo to upload.")
    if len(data) > MAX_BYTES:
        raise ValueError("That photo is too large (15 MB max).")
    try:
        im = Image.open(io.BytesIO(data))
        im.load()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError):
        raise ValueError("That file isn't a photo we can read - use a JPG, PNG or WebP.") from None
    im = ImageOps.exif_transpose(im)
    if im.mode in ("RGBA", "LA", "P"):
        im = im.convert("RGBA")
        flat = Image.new("RGB", im.size, (255, 255, 255))
        flat.paste(im, mask=im.getchannel("A"))
        im = flat
    im = im.convert("RGB")
    w, h = im.size
    if max(w, h) > min(w, h) * 1.06:  # not square: pad with the corner colour
        side = max(w, h)
        canvas = Image.new("RGB", (side, side), im.getpixel((1, 1)))
        canvas.paste(im, ((side - w) // 2, (side - h) // 2))
        im = canvas
    if max(im.size) > SIZE:
        im = im.resize((SIZE, round(SIZE * im.height / im.width)), Image.LANCZOS)
    out = io.BytesIO()
    im.save(out, "JPEG", quality=84, optimize=True, progressive=True)
    return out.getvalue()


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9-]+", "-", value.lower()).strip("-")[:60] or "x"


def save_product_image(sponsor_id: str, data: bytes) -> str:
    """Clean + store a product photo; returns the URL to put in image_url."""
    jpeg = clean_image(data)
    name = f"products/{_slug(sponsor_id)}/{secrets.token_hex(8)}.jpg"
    if BUCKET:
        global _client
        try:
            if _client is None:
                from google.cloud import storage
                _client = storage.Client()
            blob = _client.bucket(BUCKET).blob(name)
            blob.cache_control = "public, max-age=31536000, immutable"
            blob.upload_from_string(jpeg, content_type="image/jpeg")
        except Exception as e:  # permissions, missing bucket, network
            raise ValueError(f"Couldn't store the photo ({type(e).__name__}) - try again, or paste an image link.") from e
        return f"https://storage.googleapis.com/{BUCKET}/{name}"
    if os.environ.get("K_SERVICE"):  # on Cloud Run the disk is wiped on every restart
        raise ValueError("Photo uploads aren't set up yet (no MEDIA_BUCKET) - paste an image link for now.")
    path = os.path.join(LOCAL_DIR, *name.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(jpeg)
    return "/static/uploads/" + name
