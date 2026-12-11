"""Turn an inbound message into LangChain content blocks the model can read.

Text passes through. An image becomes an image block, with iPhone HEIC photos converted to JPEG when
``langchain-photon[heic]`` is installed. Anything else becomes a short note carrying the attachment
ID, so the model knows it exists without the bytes entering the conversation.
"""

from __future__ import annotations

import base64
import io
import logging
from typing import Any, cast

from langchain_photon.client import PhotonClient, describe_error
from langchain_photon.events import PhotonMessage

__all__ = ["message_content"]

logger = logging.getLogger(__name__)

_MODEL_IMAGE_TYPES = frozenset({"image/jpeg", "image/png", "image/webp", "image/gif"})
_HEIC_TYPES = frozenset({"image/heic", "image/heif"})
DEFAULT_MAX_IMAGE_BYTES = 20 * 1024 * 1024

ContentBlock = dict[str, Any]


def _is_model_image(mime: str, data: bytes) -> bool:
    """Whether the bytes start with the signature of the declared image type."""
    if mime == "image/jpeg":
        return data.startswith(b"\xff\xd8\xff")
    if mime == "image/png":
        return data.startswith(b"\x89PNG\r\n\x1a\n")
    if mime == "image/gif":
        return data.startswith((b"GIF87a", b"GIF89a"))
    return mime == "image/webp" and data[:4] == b"RIFF" and data[8:12] == b"WEBP"


def _heic_to_jpeg(data: bytes) -> bytes | None:
    """Convert a HEIC photo to JPEG, or return None when the ``heic`` extra is not installed."""
    try:
        import pillow_heif  # pyright: ignore[reportMissingImports]
        from PIL import Image  # pyright: ignore[reportMissingImports]
    except ImportError:
        return None
    pillow_heif.register_heif_opener()
    with Image.open(io.BytesIO(data)) as image:
        output = io.BytesIO()
        image.convert("RGB").save(output, format="JPEG", quality=85)
        return output.getvalue()


def _note(text: str) -> ContentBlock:
    return {"type": "text", "text": text}


def _caption(part: dict[str, Any]) -> str | None:
    """Telegram carries a photo's caption on the attachment itself; iMessage sends it as a separate text."""
    metadata = part.get("metadata")
    caption = cast(dict[str, Any], metadata).get("caption") if isinstance(metadata, dict) else None
    if isinstance(caption, dict):
        caption = cast(dict[str, Any], caption).get("text")
    return caption if isinstance(caption, str) and caption.strip() else None


async def _attachment_block(client: PhotonClient, attachment_id: str, max_image_bytes: int) -> ContentBlock:
    try:
        meta = cast(dict[str, Any], await client.request("get_attachment", path={"attachmentId": attachment_id}))
    except Exception as error:
        logger.warning("Photon: could not read attachment %s: %s", attachment_id, describe_error(error))
        return _note(f"(Attachment {attachment_id} could not be read.)")
    mime = str(meta.get("contentType") or "application/octet-stream").split(";", 1)[0].strip().lower()
    size = meta.get("sizeBytes")
    described = f"{meta.get('filename') or 'unnamed'}, {mime}" + (f", {size} bytes" if size is not None else "")
    if mime not in _MODEL_IMAGE_TYPES and mime not in _HEIC_TYPES:
        return _note(f"(Attachment {attachment_id}: {described}. It was not opened.)")
    if isinstance(size, int) and size > max_image_bytes:
        return _note(f"(Attachment {attachment_id}: {described}. Too large to show.)")
    try:
        data = await client.request("download_attachment", path={"attachmentId": attachment_id})
    except Exception as error:
        logger.warning("Photon: could not download attachment %s: %s", attachment_id, describe_error(error))
        return _note(f"(Attachment {attachment_id}: {described}. It could not be downloaded.)")
    if not isinstance(data, bytes) or len(data) > max_image_bytes:
        return _note(f"(Attachment {attachment_id}: {described}. Too large to show.)")
    if mime in _HEIC_TYPES:
        try:
            converted = _heic_to_jpeg(data)
        except Exception:
            logger.warning("Photon: could not convert HEIC attachment %s", attachment_id, exc_info=True)
            return _note(f"(Attachment {attachment_id}: {described}. It could not be converted.)")
        if converted is None:
            return _note(
                f"(Attachment {attachment_id}: {described}. Install langchain-photon[heic] to show iPhone photos.)"
            )
        data, mime = converted, "image/jpeg"
    if not _is_model_image(mime, data):
        return _note(f"(Attachment {attachment_id}: {described}. Its content is not a readable {mime} image.)")
    return {"type": "image", "base64": base64.b64encode(data).decode("ascii"), "mime_type": mime}


async def message_content(
    client: PhotonClient, message: PhotonMessage, *, max_image_bytes: int = DEFAULT_MAX_IMAGE_BYTES
) -> str | list[ContentBlock]:
    """What a run starts with for this message: a plain string for text, content blocks otherwise."""
    parts = message.parts()
    if all(part.get("type") == "text" for part in parts):
        return "\n".join(str(part.get("text", "")) for part in parts)
    blocks: list[ContentBlock] = []
    for part in parts:
        if part.get("type") == "text":
            blocks.append(_note(str(part.get("text", ""))))
        elif part.get("type") == "attachment" and isinstance(part.get("attachmentId"), str):
            if caption := _caption(part):
                blocks.append(_note(caption))
            blocks.append(await _attachment_block(client, part["attachmentId"], max_image_bytes))
    return blocks
