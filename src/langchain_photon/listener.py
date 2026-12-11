"""Answer Photon messages with any LangChain agent, from a plain Python program.

``PhotonListener`` opens an outbound connection to Photon's event stream, so it needs no public URL and
no hosting platform. It runs anywhere Python runs, a laptop included::

    from langchain.agents import create_agent
    from langgraph.checkpoint.memory import InMemorySaver
    from langchain_photon import PhotonListener

    agent = create_agent("anthropic:claude-sonnet-5-5", checkpointer=InMemorySaver())
    asyncio.run(PhotonListener(agent).run())

Each conversation is one agent thread. The agent remembers earlier messages when it has a checkpointer.
"""

from __future__ import annotations

import asyncio
import logging
import random
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Collection, Mapping
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Any, Protocol, cast

import aiohttp
import socketio
import socketio.exceptions
from langchain_core.messages import AIMessage, BaseMessage

from langchain_photon._inbound import (
    DEFAULT_PLATFORMS,
    Accept,
    Context,
    answerable,
    reply_text,
    thread_id_for,
    with_context,
)
from langchain_photon.client import PHOTON_API_VERSION, PhotonClient, describe_error, idempotency_key
from langchain_photon.events import PhotonEvent, PhotonMessage, WebhookPayloadError
from langchain_photon.media import DEFAULT_MAX_IMAGE_BYTES, message_content

__all__ = ["DEFAULT_ERROR_MESSAGE", "Agent", "PhotonListener"]

logger = logging.getLogger(__name__)

DEFAULT_ERROR_MESSAGE = "Sorry, something went wrong. Please try again."
_RECENT_EVENTS = 1024
_MAX_QUIET_WAITS = 5
_MAX_RETRY_AFTER_SECONDS = 300.0


class Agent(Protocol):
    """What answers: anything with LangChain's ``ainvoke``, such as the result of ``create_agent``,
    a Deep Agent, or a compiled LangGraph graph whose state has ``messages``."""

    async def ainvoke(self, input: Any, config: Any = None, **kwargs: Any) -> Any: ...


@dataclass
class _Conversation:
    """The messages of one space that are waiting for an answer, oldest first."""

    waiting: list[tuple[PhotonEvent, PhotonMessage]] = field(default_factory=list)
    worker: asyncio.Task[None] | None = None


def _answer_text(result: Any) -> str:
    """The text to send back from what the agent returned."""
    if isinstance(result, str):
        return result.strip()
    if isinstance(result, BaseMessage):
        return reply_text(result.content)
    if isinstance(result, Mapping):
        state = cast(Mapping[str, Any], result)
        messages = state.get("messages")
        if isinstance(messages, list):
            for message in reversed(cast(list[Any], messages)):
                if isinstance(message, AIMessage):
                    return reply_text(message.content)
    return ""


def _retry_after(error: Any) -> float | None:
    value = cast(Mapping[str, Any], error).get("retryAfterMs") if isinstance(error, Mapping) else None
    if isinstance(value, bool) or not isinstance(value, int | float) or value < 0:
        return None
    return min(value / 1000, _MAX_RETRY_AFTER_SECONDS)


class PhotonListener:
    """Receive a Photon project's messages over its event stream and answer each with an agent.

    Messages in one conversation are answered in order; different conversations are answered side by
    side. Messages a person sends in quick succession, such as a photo and its caption, become one
    run. The listener keeps its place in the stream across reconnects, but not across restarts:
    messages that arrive while the program is stopped are not answered.
    """

    def __init__(
        self,
        agent: Agent,
        *,
        client: PhotonClient | None = None,
        platforms: Collection[str] = DEFAULT_PLATFORMS,
        allow_groups: bool = False,
        accept: Accept | None = None,
        context: Context | None = None,
        mark_read: bool = True,
        typing_indicator: bool = True,
        error_message: str | None = DEFAULT_ERROR_MESSAGE,
        max_image_bytes: int = DEFAULT_MAX_IMAGE_BYTES,
        quiet_seconds: float = 1.0,
        reconnect_seconds: float = 2.0,
    ) -> None:
        """Create a listener.

        Args:
            agent: What answers. It is called with ``{"messages": [...]}`` and a ``thread_id`` for the conversation.
            client: The project connection. Share it with ``PhotonToolkit``. Defaults to one built from the environment.
            platforms: The platforms to answer. Defaults to every messaging platform except email.
            allow_groups: Answer in group conversations too. Off by default, so the agent only answers direct messages.
            accept: Called with each answerable ``PhotonMessage``; return False to ignore it. May be async.
            context: Called with each accepted ``PhotonMessage``; return text the model should know for this
                turn, such as who the sender is. The sender does not see it. May be async.
            mark_read: Mark each accepted message as read.
            typing_indicator: Show the typing bubble while the agent works.
            error_message: The text to send when a run fails. ``None`` sends nothing.
            max_image_bytes: The largest inbound image shown to the model.
            quiet_seconds: How long to wait for a follow-up message before answering, so a burst is answered once.
            reconnect_seconds: The wait before reconnecting after the connection drops.
        """
        if quiet_seconds < 0 or reconnect_seconds < 0:
            raise ValueError("quiet_seconds and reconnect_seconds must not be negative")
        self.agent = agent
        self._client = client
        self.platforms = frozenset(platforms)
        self.allow_groups = allow_groups
        self.accept = accept
        self.context = context
        self.mark_read = mark_read
        self.typing_indicator = typing_indicator
        self.error_message = error_message
        self.max_image_bytes = max_image_bytes
        self.quiet_seconds = quiet_seconds
        self.reconnect_seconds = reconnect_seconds
        self._conversations: dict[str, _Conversation] = {}
        self._seen: OrderedDict[str, None] = OrderedDict()
        self._cursor = 0
        self._stop = asyncio.Event()
        self._failure: Exception | None = None
        self._retry_after: float | None = None

    @property
    def client(self) -> PhotonClient:
        """The project connection, created from the environment on first use."""
        if self._client is None:
            self._client = PhotonClient()
        return self._client

    # -- the event stream ----------------------------------------------------------

    async def run(self, *, on_ready: Callable[[], None] | None = None) -> None:
        """Connect and answer messages until ``stop()`` is called or Photon refuses the connection.

        ``on_ready`` is called each time the stream is subscribed, reconnects included.

        Raises:
            ConnectionError: The first connection failed, which usually means a wrong project ID or API key.
            RuntimeError: Photon ended the stream with an error that retrying cannot fix.
        """
        self._stop.clear()
        self._failure = None
        subscribed = False
        try:
            while not self._stop.is_set():
                subscribed = await self._connection(subscribed, on_ready)
                if self._stop.is_set():
                    break
                delay = self._retry_after
                if delay is None:
                    # Randomized, so listeners dropped together do not all return together.
                    delay = self.reconnect_seconds * random.uniform(0.5, 1.5)
                self._retry_after = None
                with suppress(TimeoutError):
                    await asyncio.wait_for(self._stop.wait(), timeout=delay)
            if self._failure is not None:
                raise self._failure
        finally:
            await self._finish_conversations()

    def stop(self) -> None:
        """Stop receiving. ``run()`` returns once the answers already being written are sent."""
        self._stop.set()

    async def _connection(self, previously_subscribed: bool, on_ready: Callable[[], None] | None) -> bool:
        """Hold one connection until it drops or the listener stops. Returns whether it ever subscribed."""
        client = self.client
        dropped = asyncio.Event()
        # The program owns Ctrl+C; Socket.IO's own handler would cancel every task in the loop.
        # Socket.IO does not close a session it made itself when the connection drops.
        http_session = aiohttp.ClientSession()
        sio = socketio.AsyncClient(reconnection=False, handle_sigint=False, http_session=http_session)

        async def delivery(event: Any, meta: Any) -> None:
            seq = cast(Mapping[str, Any], meta).get("seq") if isinstance(meta, Mapping) else None
            if type(seq) is not int or seq <= self._cursor:
                return
            self._cursor = seq
            try:
                await self.handle(PhotonEvent.from_api(event))
            except WebhookPayloadError as error:
                logger.warning("Photon: skipped an event that could not be read: %s", error)

        async def delivery_error(error: Any) -> None:
            details = cast(Mapping[str, Any], error) if isinstance(error, Mapping) else {}
            message = f"Photon event stream error: {details.get('code')}: {details.get('message')}"
            if details.get("fatal") and not details.get("retryable"):
                self._failure = RuntimeError(message)
                self._stop.set()
                return
            if details.get("fatal"):
                self._retry_after = _retry_after(details)
            logger.warning(message)

        async def disconnect(*_: Any) -> None:
            dropped.set()

        sio.on("delivery", delivery)
        sio.on("delivery_error", delivery_error)
        sio.on("disconnect", disconnect)

        try:
            try:
                await sio.connect(
                    client.base_url,
                    socketio_path=f"/v1/projects/{client.project_id}/events/ws",
                    transports=["websocket"],
                    headers=client.auth_headers(),
                )
            except socketio.exceptions.ConnectionError as error:
                message = (
                    f"Could not connect to the Photon event stream for project {client.project_id}: {error}. "
                    "Check that PHOTON_PROJECT_ID is the project ID (pho_prj_...) and that the API key has "
                    "project:read on it."
                )
                if not previously_subscribed:
                    raise ConnectionError(message) from error
                logger.warning(message)
                return previously_subscribed
            try:
                result = await sio.call(
                    "subscribe", {"startSeq": self._cursor, "apiVersion": PHOTON_API_VERSION}, timeout=10
                )
            except Exception as error:
                if not previously_subscribed:
                    raise ConnectionError("Photon did not acknowledge the event stream subscription.") from error
                logger.warning("Photon: subscribing failed, reconnecting: %s", error)
                return previously_subscribed
            acknowledged = cast(Mapping[str, Any], result) if isinstance(result, Mapping) else {}
            if not acknowledged.get("ok"):
                rejection = acknowledged.get("error")
                if not (isinstance(rejection, Mapping) and cast(Mapping[str, Any], rejection).get("retryable") is True):
                    raise RuntimeError(f"Photon refused the event stream subscription: {rejection}")
                self._retry_after = _retry_after(rejection)
                logger.warning("Photon: subscription refused for now, retrying: %s", rejection)
                return previously_subscribed
            start = acknowledged.get("startSeq")
            if self._cursor == 0 and type(start) is int and start > 0:
                self._cursor = start
            logger.info("Photon: listening from event %s", self._cursor)
            if on_ready is not None:
                on_ready()
            waits = [asyncio.create_task(dropped.wait()), asyncio.create_task(self._stop.wait())]
            try:
                await asyncio.wait(waits, return_when=asyncio.FIRST_COMPLETED)
            finally:
                for wait in waits:
                    wait.cancel()
                await asyncio.gather(*waits, return_exceptions=True)
            return True
        finally:
            with suppress(Exception):
                await sio.disconnect()
            await http_session.close()

    # -- answering -----------------------------------------------------------------

    async def handle(self, event: PhotonEvent) -> bool:
        """Take one event and queue its message for an answer. Returns whether the message will be answered.

        ``run()`` calls this for every delivery. Call it yourself to feed events from another source.
        """
        message = event.message
        if event.type != "message.received" or message is None:
            return False
        if event.project_id != self.client.project_id:
            logger.warning("Photon: skipped event %s, which belongs to another project", event.id)
            return False
        if event.id in self._seen:
            return False
        if not await answerable(message, platforms=self.platforms, allow_groups=self.allow_groups, accept=self.accept):
            return False
        self._seen[event.id] = None
        if len(self._seen) > _RECENT_EVENTS:
            self._seen.popitem(last=False)
        conversation = self._conversations.setdefault(message.space_id, _Conversation())
        conversation.waiting.append((event, message))
        if conversation.worker is None:
            conversation.worker = asyncio.create_task(self._converse(message.space_id, conversation))
        return True

    async def _converse(self, space_id: str, conversation: _Conversation) -> None:
        """Answer one space's waiting messages in order, then retire."""
        try:
            while conversation.waiting:
                _, first = conversation.waiting[0]
                assert first.agent_user_id is not None
                await self._acknowledge(first)
                # Wait for the burst to end: each new message extends the wait, up to a limit.
                for _ in range(_MAX_QUIET_WAITS):
                    count = len(conversation.waiting)
                    if self.quiet_seconds:
                        await asyncio.sleep(self.quiet_seconds)
                    if len(conversation.waiting) == count:
                        break
                # One run answers the consecutive messages of one sender, so turns stay in order in a group.
                turn = 1
                while turn < len(conversation.waiting) and conversation.waiting[turn][1].sender_id == first.sender_id:
                    turn += 1
                batch, conversation.waiting = conversation.waiting[:turn], conversation.waiting[turn:]
                for _, later in batch[1:]:
                    await self._acknowledge(later, typing=False)
                try:
                    await self._answer(batch)
                except Exception:
                    logger.exception("Photon: could not answer in %s", space_id)
        finally:
            conversation.worker = None
            if not conversation.waiting:
                self._conversations.pop(space_id, None)

    async def _answer(self, batch: list[tuple[PhotonEvent, PhotonMessage]]) -> None:
        event, message = batch[-1]
        space_id, agent_user_id = message.space_id, message.agent_user_id
        assert agent_user_id is not None
        sent = False
        try:
            try:
                content = await self._content([each for _, each in batch])
                if not content:
                    return
                content = await with_context(content, message, self.context)
                result = await self.agent.ainvoke(
                    {"messages": [{"role": "user", "content": content}]},
                    config={
                        "configurable": {"thread_id": thread_id_for(space_id)},
                        "metadata": {
                            "photon_space_id": space_id,
                            "photon_platform": message.platform,
                            "photon_sender_id": message.sender_id,
                            "photon_message_id": message.id,
                        },
                    },
                )
            except Exception as error:
                logger.error("Photon: the run for event %s failed: %s", event.id, describe_error(error))
                if self.error_message:
                    await self.client.send_text(
                        space_id, agent_user_id, self.error_message, idempotency_key=idempotency_key("error", event.id)
                    )
                    sent = True
                return
            if isinstance(result, Mapping) and cast(Mapping[str, Any], result).get("__interrupt__"):
                logger.warning("Photon: the run for event %s paused for approval, so nothing was sent.", event.id)
                return
            text = _answer_text(result)
            if not text:
                logger.info("Photon: the run for event %s produced no text, so nothing was sent.", event.id)
                return
            await self.client.send_text(
                space_id, agent_user_id, text, idempotency_key=idempotency_key("reply", event.id, text)
            )
            sent = True
            logger.info("Photon: replied in %s", space_id)
        finally:
            # A sent message clears the typing bubble on its own.
            if self.typing_indicator and not sent:
                await self._best_effort("typing", self.client.set_typing(space_id, agent_user_id, False))

    async def _content(self, messages: list[PhotonMessage]) -> str | list[dict[str, Any]]:
        """What the run starts with: the messages' text joined, or content blocks when any carries a file."""
        contents = [
            await message_content(self.client, message, max_image_bytes=self.max_image_bytes) for message in messages
        ]
        contents = [content for content in contents if content]
        if all(isinstance(content, str) for content in contents):
            return "\n".join(cast(list[str], contents))
        blocks: list[dict[str, Any]] = []
        for content in contents:
            blocks.extend([{"type": "text", "text": content}] if isinstance(content, str) else content)
        return blocks

    async def _acknowledge(self, message: PhotonMessage, *, typing: bool = True) -> None:
        """Acknowledge a message the way a person would: mark it read, then show the typing bubble."""
        assert message.agent_user_id is not None
        if self.mark_read:
            await self._best_effort("mark read", self.client.mark_read(message.space_id, message.agent_user_id))
        if self.typing_indicator and typing:
            await self._best_effort("typing", self.client.set_typing(message.space_id, message.agent_user_id, True))

    async def _best_effort(self, what: str, call: Awaitable[None]) -> None:
        """Read receipts and typing are cosmetic: a shared line may refuse them, and that must not stop a run."""
        try:
            await call
        except Exception as error:
            logger.debug("Photon: %s skipped: %s", what, describe_error(error))

    async def _finish_conversations(self) -> None:
        workers = [c.worker for c in self._conversations.values() if c.worker is not None]
        if workers:
            await asyncio.gather(*workers, return_exceptions=True)

    async def idle(self) -> None:
        """Wait until every queued message has been answered."""
        while self._conversations:
            await self._finish_conversations()
            await asyncio.sleep(0)
