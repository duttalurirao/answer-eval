"""Image preparation before anything is sent to a model provider.

1. Identity masking: black out the configured band (name / roll number box).
2. Resize so the long side fits the policy limit (controls token cost).
3. Re-encode as JPEG, which also strips camera metadata (EXIF, GPS).
"""

import io

from PIL import Image, ImageDraw, ImageOps

from gateway import ImagePart
from pipeline.policy import Policy


def prepare_page(data: bytes, page_number: int, policy: Policy) -> ImagePart:
    with Image.open(io.BytesIO(data)) as raw:
        image = ImageOps.exif_transpose(raw).convert("RGB")

    band = (
        policy.redact.first_page_top_band
        if page_number == 1
        else policy.redact.other_pages_top_band
    )
    if band > 0:
        ImageDraw.Draw(image).rectangle((0, 0, image.width, int(image.height * band)), fill="black")

    image.thumbnail((policy.max_image_side_px, policy.max_image_side_px))

    out = io.BytesIO()
    image.save(out, format="JPEG", quality=85)  # no exif= argument: metadata is dropped
    return ImagePart(media_type="image/jpeg", data=out.getvalue())
