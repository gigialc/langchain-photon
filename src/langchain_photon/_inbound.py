"""The rules shared by every way of receiving: which messages get an answer, and what an answer's text is."""

from __future__ import annotations

import inspect
import uuid
from collections.abc import Awaitable, Callable, Collection, Mapping
from typing import Any

from langchain_photon.events import ANSWERED_CONTENT, PhotonMessage

__all__ = ["DEFAULT_PLATFORMS", "Accept", "answerable", "reply_text", "thread_id_for"]

DEFAULT_PLATFORMS: tuple[str, ...] = ("imessage", "sms", "whatsapp", "whatsapp_business", "telegram")
"""The platforms answered by default. Email is left out: every sender there reports as a person, so an
agent that answers all email also answers autoresponders. Pass ``platforms`` to opt in."""

_THREAD_NAMESPACE = uuid.UUID("3f0d6c1e-7a52-5e0b-9d44-70686f746f6e")

Accept = Callable[[PhotonMessage], "bool | Awaitable[bool]"]


def thread_id_for(space_id: str) -> str:
    """The agent thread for a Photon space. One space is one conversation, so it keeps one thread."""
    return str(uuid.uuid5(_THREAD_NAMESPACE, space_id))


async def answerable(
    message: PhotonMessage, *, platforms: Collection[str], allow_groups: bool, accept: Accept | None
) -> bool:
    """Whether a person wrote this message somewhere the agent is set to answer."""
    if message.content_type not in ANSWERED_CONTENT or not message.agent_user_id or not message.from_person:
        return False
    if message.platform not in platforms:
        return False
    if message.space_kind == "group" and not allow_groups:
        return False
    if accept is not None:
        accepted = accept(message)
        if inspect.isawaitable(accepted):
            accepted = await accepted
        return bool(accepted)
    return True


def reply_text(content: Any) -> str:
    """The text of an agent answer: the string itself, or its text blocks joined."""
    if isinstance(content, str):
        return content.strip()
    if not isinstance(content, list):
        return ""
    texts = [
        str(block.get("text", "")) for block in content if isinstance(block, Mapping) and block.get("type") == "text"
    ]
    return "".join(texts).strip()
