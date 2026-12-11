"""Read a Photon event: check a webhook's signature, then pick out the message the event carries."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from os import getenv
from typing import Any, cast

from photon_api import WebhookVerificationError, verify_webhook

from langchain_photon.client import PhotonConfigError

__all__ = [
    "SUPPORTED_API_VERSIONS",
    "PhotonEvent",
    "PhotonMessage",
    "WebhookPayloadError",
    "verify_signature",
]

SUPPORTED_API_VERSIONS = frozenset({"2026-07-01"})
"""The webhook API versions this package reads. A destination's version is fixed when it is created."""

ANSWERED_CONTENT = frozenset({"text", "attachment", "group"})
"""Content a person wrote. Read receipts, typing updates and reactions are messages too, and are skipped."""


class WebhookPayloadError(ValueError):
    """The delivery is signed but cannot be used: malformed, for another project, or an unsupported version."""


def verify_signature(body: bytes, headers: Mapping[str, str], *, secret: str | None = None) -> bool:
    """Whether Photon signed this delivery (Standard Webhooks, HMAC-SHA256, five-minute window).

    Pass the request body exactly as it arrived. ``secret`` defaults to ``PHOTON_WEBHOOK_SECRET``.
    During a rotation Photon signs with the new and the previous secret, so either one verifies.

    Raises:
        PhotonConfigError: No signing secret is configured, or it is not a ``whsec_`` secret.
    """
    signing_secret = secret or getenv("PHOTON_WEBHOOK_SECRET")
    if not signing_secret:
        raise PhotonConfigError("No webhook signing secret. Pass webhook_secret or set PHOTON_WEBHOOK_SECRET.")
    try:
        verify_webhook(body, headers, secret=signing_secret)
    except WebhookVerificationError:
        return False
    except ValueError as error:
        raise PhotonConfigError(f"PHOTON_WEBHOOK_SECRET is not a webhook signing secret: {error}") from None
    return True


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) and value.strip() else None


def _related(record: Mapping[str, Any], name: str) -> Mapping[str, Any]:
    relation = record.get(name)
    return cast(Mapping[str, Any], relation) if isinstance(relation, Mapping) else {}


@dataclass(frozen=True)
class PhotonMessage:
    """The fields of an inbound message needed to answer it. ``agent_user_id`` is the line that received it."""

    id: str
    platform: str
    space_id: str
    space_kind: str | None
    sender_id: str
    sender_kind: str | None
    sender_handle: str | None
    agent_user_id: str | None
    content: dict[str, Any]

    @classmethod
    def from_api(cls, message: Mapping[str, Any]) -> PhotonMessage:
        space, sent_by, received_by = (
            _related(message, "space"),
            _related(message, "sentBy"),
            _related(message, "receivedBy"),
        )
        message_id, platform = _text(message.get("id")), _text(message.get("platform"))
        space_id, sender_id = _text(space.get("id")), _text(sent_by.get("id"))
        if not (message_id and platform and space_id and sender_id):
            raise WebhookPayloadError("Missing message routing identity")
        content = message.get("content")
        if not isinstance(content, Mapping) or not _text(cast(Mapping[str, Any], content).get("type")):
            raise WebhookPayloadError("Missing message content type")
        return cls(
            id=message_id,
            platform=platform,
            space_id=space_id,
            space_kind=_text(space.get("kind")),
            sender_id=sender_id,
            sender_kind=_text(sent_by.get("kind")),
            sender_handle=_text(sent_by.get("handle")),
            agent_user_id=_text(received_by.get("id")),
            content=dict(cast(Mapping[str, Any], content)),
        )

    @property
    def content_type(self) -> str:
        return str(self.content.get("type", ""))

    @property
    def from_person(self) -> bool:
        """Whether a person wrote this, rather than the project's own agent echoing back."""
        return self.sender_kind != "agent" and self.sender_id != self.agent_user_id

    def parts(self) -> list[dict[str, Any]]:
        """The message as a list of parts: a group's parts, or the single content object."""
        parts = self.content.get("parts") if self.content_type == "group" else [self.content]
        if not isinstance(parts, list) or not all(isinstance(part, dict) for part in parts):
            raise WebhookPayloadError("Malformed message content")
        return cast(list[dict[str, Any]], parts)


@dataclass(frozen=True)
class PhotonEvent:
    """One Photon event. ``raw`` is the event exactly as delivered."""

    id: str
    type: str
    project_id: str
    message: PhotonMessage | None
    raw: dict[str, Any] = field(repr=False)

    @classmethod
    def from_body(cls, body: bytes | str) -> PhotonEvent:
        """Read a webhook delivery's body."""
        try:
            payload = json.loads(body)
        except ValueError:
            raise WebhookPayloadError("The body is not JSON") from None
        return cls.from_api(payload)

    @classmethod
    def from_api(cls, payload: Any) -> PhotonEvent:
        """Read an event that is already decoded, as the event stream delivers it."""
        if not isinstance(payload, dict):
            raise WebhookPayloadError("Malformed event")
        event = cast(dict[str, Any], payload)
        event_id, event_type = _text(event.get("id")), _text(event.get("type"))
        data = event.get("data")
        if not (event_id and event_type) or not isinstance(data, dict):
            raise WebhookPayloadError("Malformed event envelope")
        data = cast(dict[str, Any], data)
        project_id = _text(data.get("projectId"))
        if project_id is None:
            raise WebhookPayloadError("The event has no project")
        api_version = event.get("apiVersion")
        if api_version is not None and api_version not in SUPPORTED_API_VERSIONS:
            raise WebhookPayloadError(f"Unsupported webhook API version {api_version!r}")
        message = None
        if event_type.startswith("message."):
            obj = data.get("object")
            if not isinstance(obj, dict):
                raise WebhookPayloadError("The message event has no message")
            message = PhotonMessage.from_api(cast(dict[str, Any], obj))
        return cls(event_id, event_type, project_id, message, event)
