"""A Photon channel for LangChain's Managed Agents.

``photon_channel()`` returns an HTTP channel declaration. Photon delivers each inbound message to the
deployment as a signed webhook; the channel verifies it, starts or continues the agent thread for that
conversation, and sends the agent's answer back through Photon::

    # channels/photon.py
    from langchain_photon import photon_channel

    channel = photon_channel()

The file name is the channel name, so this one is served at ``/channels/photon/events``.
"""

from __future__ import annotations

import logging
import sys
import uuid
from collections.abc import Awaitable, Collection, Mapping
from typing import TYPE_CHECKING, Any, Literal, cast

from langchain_photon._inbound import (
    DEFAULT_PLATFORMS,
    Accept,
    Context,
    answerable,
    reply_text,
    thread_id_for,
    with_context,
)
from langchain_photon.client import PhotonClient, describe_error, idempotency_key
from langchain_photon.events import PhotonEvent, PhotonMessage, WebhookPayloadError, verify_signature
from langchain_photon.media import DEFAULT_MAX_IMAGE_BYTES, message_content

if TYPE_CHECKING:
    from managed_deepagents import (
        HttpChannel,
        HttpChannelParseResult,
        HttpChannelPostInput,
        HttpChannelRequest,
        HttpFinishedDelivery,
        HttpPostedMessage,
    )

__all__ = ["DEFAULT_PLATFORMS", "PROVIDER", "PhotonChannelAdapter", "photon_channel", "thread_id_for"]

logger = logging.getLogger(__name__)

PROVIDER = "photon"
"""The provider name Managed Agents files callers under. It namespaces caller identities, so it
stays the same across releases."""

MultitaskStrategy = Literal["enqueue", "interrupt", "rollback", "reject"]


def _target(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping) or not isinstance(value.get("space_id"), str):
        raise ValueError("The reply target is not a Photon target")
    target = dict(cast(Mapping[str, Any], value))
    if not isinstance(target.get("sender_id"), str):
        raise ValueError("The reply target has no agent user to send as")
    return target


class PhotonChannelAdapter:
    """The callbacks behind ``photon_channel()``.

    Use it directly to wrap a callback, for example to add your own check before ``parse``::

        adapter = PhotonChannelAdapter()
        channel = channels.http(provider="photon", verify=adapter.verify, parse=my_parse, post=adapter.post)
    """

    def __init__(
        self,
        *,
        client: PhotonClient | None = None,
        webhook_secret: str | None = None,
        platforms: Collection[str] = DEFAULT_PLATFORMS,
        allow_groups: bool = False,
        accept: Accept | None = None,
        context: Context | None = None,
        mark_read: bool = True,
        typing_indicator: bool = True,
        error_message: str | None = None,
        max_image_bytes: int = DEFAULT_MAX_IMAGE_BYTES,
    ) -> None:
        self._client = client
        self._webhook_secret = webhook_secret
        self.platforms = frozenset(platforms)
        self.allow_groups = allow_groups
        self.accept = accept
        self.context = context
        self.mark_read = mark_read
        self.typing_indicator = typing_indicator
        self.error_message = error_message
        self.max_image_bytes = max_image_bytes

    @property
    def client(self) -> PhotonClient:
        """The project connection, created from the environment on first use.

        Created late so that importing the channel, which ``mda`` does to build a project, needs no secrets.
        """
        if self._client is None:
            self._client = PhotonClient()
        return self._client

    # -- inbound -----------------------------------------------------------------

    def verify(self, context: HttpChannelRequest) -> bool:
        """Whether Photon signed the request. A missing signing secret raises, which answers 500."""
        return verify_signature(context.raw_body, context.request.headers, secret=self._webhook_secret)

    async def parse(self, context: HttpChannelRequest) -> HttpChannelParseResult:
        """Turn a verified delivery into the message that starts a run, or ignore it."""
        event = PhotonEvent.from_body(context.raw_body)
        if context.request.headers.get("webhook-id") != event.id:
            raise WebhookPayloadError("The webhook-id header does not match the event ID")
        if event.project_id != self.client.project_id:
            raise WebhookPayloadError("The event belongs to another project")
        message = event.message
        if event.type != "message.received" or message is None:
            return {"type": "ignore"}
        if not await self._answerable(message):
            return {"type": "ignore"}
        assert message.agent_user_id is not None
        content = await message_content(self.client, message, max_image_bytes=self.max_image_bytes)
        if not content:
            return {"type": "ignore"}
        content = await with_context(content, message, self.context)
        return {
            "type": "message",
            "message": {
                "user_id": message.sender_id,
                "thread_id": thread_id_for(message.space_id),
                "content": cast(Any, content),
                "target": {
                    "space_id": message.space_id,
                    "sender_id": message.agent_user_id,
                    "message_id": message.id,
                    "event_id": event.id,
                    "platform": message.platform,
                },
                # Photon can deliver an event more than once. A thread runs each delivery key once.
                "delivery_key": event.id,
            },
            "raw_event": event.raw,
        }

    async def _answerable(self, message: PhotonMessage) -> bool:
        return await answerable(message, platforms=self.platforms, allow_groups=self.allow_groups, accept=self.accept)

    # -- outbound ----------------------------------------------------------------

    async def post(self, input: HttpChannelPostInput) -> HttpPostedMessage:
        """Send the agent's answer into the conversation the message came from."""
        target = _target(input["target"])
        space_id, sender_id = target["space_id"], target["sender_id"]
        origin = str(target.get("event_id") or uuid.uuid4())
        if input["type"] == "native":
            native = input["native"]
            if not isinstance(native, Mapping) or not isinstance(native.get("type"), str):
                raise ValueError("A native Photon message is a Photon content object, such as {'type': 'text', ...}")
            content = dict(cast(Mapping[str, Any], native))
            key = idempotency_key("native", origin, repr(sorted(content.items(), key=lambda item: item[0])))
            sent = await self.client.send(space_id, sender_id, content, idempotency_key=key)
        else:
            text = reply_text(input["content"])
            if not text:
                raise ValueError("The reply had no text to send")
            # The key covers the inbound event and the text, so a retried post sends nothing twice
            # while a second, different message for the same event still goes out.
            sent = await self.client.send_text(
                space_id, sender_id, text, idempotency_key=idempotency_key("reply", origin, text)
            )
        return {"id": str(sent["id"])}

    async def on_received(self, target: Any, delivery: Any) -> None:
        """Acknowledge the message the way a person would: mark it read, then show the typing bubble."""
        try:
            resolved = _target(target)
        except ValueError:
            return
        if self.mark_read:
            await self._best_effort("mark read", self.client.mark_read(resolved["space_id"], resolved["sender_id"]))
        if self.typing_indicator:
            await self._best_effort("typing", self.client.set_typing(resolved["space_id"], resolved["sender_id"], True))

    async def on_finish(self, target: Any, finished: HttpFinishedDelivery) -> None:
        """Clear the typing bubble when no answer is coming. A sent answer clears it on its own."""
        if not self.typing_indicator:
            return
        answered = finished["type"] == "run" and finished["run"]["status"] == "success"
        # A waiting or duplicate delivery never showed a new bubble that this one should clear.
        skipped_quietly = finished["type"] == "skipped" and finished["reason"] in ("duplicate", "waiting")
        if answered or skipped_quietly:
            return
        try:
            resolved = _target(target)
        except ValueError:
            return
        await self._best_effort("typing", self.client.set_typing(resolved["space_id"], resolved["sender_id"], False))

    async def on_error(self, error: Exception, target: Any) -> None:
        """Tell the sender the run failed, in the words the deployment chose."""
        assert self.error_message is not None
        resolved = _target(target)
        origin = str(resolved.get("event_id") or uuid.uuid4())
        await self.client.send_text(
            resolved["space_id"],
            resolved["sender_id"],
            self.error_message,
            idempotency_key=idempotency_key("error", origin),
        )

    async def _best_effort(self, what: str, call: Awaitable[None]) -> None:
        """Read receipts and typing are cosmetic: a shared line may refuse them, and that must not stop a run."""
        try:
            await call
        except Exception as error:
            logger.debug("Photon: %s skipped: %s", what, describe_error(error))


def photon_channel(
    *,
    client: PhotonClient | None = None,
    webhook_secret: str | None = None,
    platforms: Collection[str] = DEFAULT_PLATFORMS,
    allow_groups: bool = False,
    accept: Accept | None = None,
    context: Context | None = None,
    mark_read: bool = True,
    typing_indicator: bool = True,
    error_message: str | None = None,
    max_image_bytes: int = DEFAULT_MAX_IMAGE_BYTES,
    multitask_strategy: MultitaskStrategy = "enqueue",
) -> HttpChannel:
    """A Managed Agents channel that receives and answers messages through Photon.

    Export the result as ``channel`` from a module under ``channels/``. With no arguments it reads
    ``PHOTON_PROJECT_ID``, ``PHOTON_API_KEY`` and ``PHOTON_WEBHOOK_SECRET`` from the environment.

    Args:
        client: The project connection. Share it with ``PhotonToolkit``. Defaults to one built from the environment.
        webhook_secret: The webhook destination's signing secret (``whsec_...``). Defaults to ``PHOTON_WEBHOOK_SECRET``.
        platforms: The platforms to answer. Defaults to every messaging platform except email.
        allow_groups: Answer in group conversations too. Off by default, so the agent only answers direct messages.
        accept: Called with each answerable ``PhotonMessage``; return False to ignore it. May be async.
        context: Called with each accepted ``PhotonMessage``; return text the model should know for this turn,
            such as who the sender is. The sender does not see it. May be async.
        mark_read: Mark each accepted message as read.
        typing_indicator: Show the typing bubble while the agent works.
        error_message: The text to send when a run fails. Defaults to Managed Agents' own apology.
        max_image_bytes: The largest inbound image shown to the model.
        multitask_strategy: What a new message does while its thread already runs. ``enqueue`` lets a message
            from the same person join the active run at its next model call.
    """
    if sys.version_info < (3, 12):
        # managed-deepagents 0.10 declares 3.11, but its runtime fails there with a pydantic TypedDict error.
        raise RuntimeError("photon_channel() needs Python 3.12 or later, because Managed Agents does.")
    try:
        from managed_deepagents import channels
    except ImportError as error:
        raise ImportError("photon_channel() needs Managed Agents. Install langchain-photon[mda].") from error
    adapter = PhotonChannelAdapter(
        client=client,
        webhook_secret=webhook_secret,
        platforms=platforms,
        allow_groups=allow_groups,
        accept=accept,
        context=context,
        mark_read=mark_read,
        typing_indicator=typing_indicator,
        error_message=error_message,
        max_image_bytes=max_image_bytes,
    )
    acknowledges = mark_read or typing_indicator
    return channels.http(
        provider=PROVIDER,
        verify=adapter.verify,
        parse=adapter.parse,
        post=adapter.post,
        on_error=adapter.on_error if error_message is not None else None,
        on_received=adapter.on_received if acknowledges else None,
        on_finish=adapter.on_finish if typing_indicator else None,
        multitask_strategy=multitask_strategy,
    )
