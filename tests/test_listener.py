"""The listener: which messages it answers, how it batches and orders them, and the event stream it reads."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

import pytest
import socketio
from aiohttp import web
from aiohttp.test_utils import TestServer
from langchain_core.language_models.fake_chat_models import FakeListChatModel
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import START, MessagesState, StateGraph

from langchain_photon import PhotonClient, PhotonEvent, PhotonListener, PhotonMessage, thread_id_for
from tests.support import AGENT, PNG, PROJECT, SPACE, FakePhoton, event, received, text


class EchoAgent:
    """Answers with what it was sent, and records every call."""

    def __init__(self, reply: Any = None, *, fail: bool = False, hold: asyncio.Event | None = None) -> None:
        self.calls: list[tuple[Any, Any]] = []
        self.reply, self.fail, self.hold = reply, fail, hold

    async def ainvoke(self, input: Any, config: Any = None, **kwargs: Any) -> Any:
        self.calls.append((input, config))
        if self.hold is not None:
            await self.hold.wait()
        if self.fail:
            raise RuntimeError("model unavailable")
        if self.reply is not None:
            return self.reply
        content = input["messages"][0]["content"]
        return {"messages": [AIMessage(content=f"echo: {content}")]}

    def said(self) -> list[Any]:
        return [call[0]["messages"][0]["content"] for call in self.calls]


def listener(photon: FakePhoton, agent: Any, **options: Any) -> PhotonListener:
    options.setdefault("quiet_seconds", 0)
    return PhotonListener(agent, client=photon.client(), **options)


def inbound(value: str = "hi", *, n: int = 1, **options: Any) -> PhotonEvent:
    message = received(text(value), message_id=f"pho_msg_{n}", **options)
    return PhotonEvent.from_api(event(message, event_id=f"pho_evt_{n}"))


def replies(photon: FakePhoton) -> list[str]:
    return [body["content"]["text"] for body in photon.sent()]


# -- answering ----------------------------------------------------------------------


async def test_answers_a_message_in_its_conversation(photon: FakePhoton) -> None:
    agent = EchoAgent()
    listening = listener(photon, agent)
    assert await listening.handle(inbound("are you there?")) is True
    await listening.idle()
    assert photon.sent() == [
        {
            "spaceId": SPACE,
            "senderId": AGENT,
            "content": {"type": "text", "format": "markdown", "text": "echo: are you there?"},
        }
    ]
    _, config = agent.calls[0]
    assert config["configurable"] == {"thread_id": thread_id_for(SPACE)}
    assert config["metadata"]["photon_space_id"] == SPACE


async def test_marks_read_and_shows_typing_before_the_run(photon: FakePhoton) -> None:
    listening = listener(photon, EchoAgent())
    await listening.handle(inbound())
    await listening.idle()
    assert photon.steps() == ["read", "typing", "message"]
    assert photon.calls("POST", f"/spaces/{SPACE}/read")[0].url.params["actorId"] == AGENT
    assert photon.posted()[0] == {"spaceId": SPACE, "senderId": AGENT, "content": {"type": "typing", "active": True}}


async def test_acknowledgements_can_be_turned_off_and_refusals_do_not_stop_the_answer(photon: FakePhoton) -> None:
    quiet = listener(photon, EchoAgent(), mark_read=False, typing_indicator=False)
    await quiet.handle(inbound())
    await quiet.idle()
    assert photon.steps() == ["message"]

    photon.fail = {"/typing": 403, "/read": 403}
    refused = listener(photon, EchoAgent())
    await refused.handle(inbound(n=2))
    await refused.idle()
    assert len(photon.sent()) == 2


@pytest.mark.parametrize(
    "options",
    [
        {"sender_kind": "agent"},
        {"platform": "email"},
        {"space_kind": "group"},
    ],
)
async def test_ignores_what_the_channel_ignores(photon: FakePhoton, options: dict[str, Any]) -> None:
    agent = EchoAgent()
    listening = listener(photon, agent)
    assert await listening.handle(inbound(**options)) is False
    await listening.idle()
    assert agent.calls == [] and photon.requests == []


async def test_ignores_receipts_other_event_types_and_other_projects(photon: FakePhoton) -> None:
    agent = EchoAgent()
    listening = listener(photon, agent)
    receipt = PhotonEvent.from_api(event(received({"type": "message.read"})))
    sent = PhotonEvent.from_api(event(received(text("hi")), type="message.sent"))
    elsewhere = received(text("hi"))
    elsewhere["projectId"] = "pho_prj_other"
    for each in (receipt, sent, PhotonEvent.from_api(event(elsewhere))):
        assert await listening.handle(each) is False
    assert agent.calls == []


async def test_groups_platforms_and_accept_are_opt_in(photon: FakePhoton) -> None:
    agent = EchoAgent()

    def not_blocked(message: PhotonMessage) -> bool:
        return message.sender_handle != "blocked"

    listening = listener(photon, agent, allow_groups=True, platforms=["email"], accept=not_blocked)
    assert await listening.handle(inbound(platform="email", space_kind="group")) is True
    assert await listening.handle(inbound(n=2)) is False  # iMessage is no longer listed
    await listening.idle()
    assert len(agent.calls) == 1

    async def nobody(message: Any) -> bool:
        return False

    assert await listener(photon, agent, accept=nobody).handle(inbound(n=3)) is False


async def test_a_redelivered_event_is_answered_once(photon: FakePhoton) -> None:
    agent = EchoAgent()
    listening = listener(photon, agent)
    assert await listening.handle(inbound()) is True
    assert await listening.handle(inbound()) is False
    await listening.idle()
    assert await listening.handle(inbound()) is False
    assert len(agent.calls) == 1 and len(photon.sent()) == 1


async def test_a_burst_from_one_person_is_one_run(photon: FakePhoton) -> None:
    agent = EchoAgent()
    listening = listener(photon, agent, quiet_seconds=0.05)
    await listening.handle(inbound("one", n=1))
    await listening.handle(inbound("two", n=2))
    await listening.idle()
    assert agent.said() == ["one\ntwo"]
    assert len(photon.sent()) == 1
    assert len(photon.calls("POST", "/read")) == 2


async def test_a_photo_and_its_caption_reach_the_model_together(photon: FakePhoton) -> None:
    photon.attachments["pho_att_1"] = ("image/png", PNG)
    agent = EchoAgent(reply={"messages": [AIMessage(content="Logged it.")]})
    listening = listener(photon, agent, quiet_seconds=0.05)
    photo = received({"type": "attachment", "attachmentId": "pho_att_1"}, message_id="pho_msg_1")
    await listening.handle(PhotonEvent.from_api(event(photo, event_id="pho_evt_1")))
    await listening.handle(inbound("lunch receipt", n=2))
    await listening.idle()
    (content,) = agent.said()
    assert [block["type"] for block in content] == ["image", "text"]
    assert content[1]["text"] == "lunch receipt"
    assert replies(photon) == ["Logged it."]


async def test_messages_that_arrive_during_a_run_are_answered_next_in_order(photon: FakePhoton) -> None:
    hold = asyncio.Event()
    agent = EchoAgent(hold=hold)
    listening = listener(photon, agent)
    await listening.handle(inbound("first", n=1))
    while not agent.calls:
        await asyncio.sleep(0)
    await listening.handle(inbound("second", n=2))
    await listening.handle(inbound("third", n=3))
    hold.set()
    await listening.idle()
    assert agent.said() == ["first", "second\nthird"]
    assert replies(photon) == ["echo: first", "echo: second\nthird"]


async def test_conversations_do_not_wait_for_each_other(photon: FakePhoton) -> None:
    hold = asyncio.Event()
    agent = EchoAgent(hold=hold)
    listening = listener(photon, agent)
    await listening.handle(inbound("a", n=1))
    other = received(text("b"), message_id="pho_msg_2")
    other["space"]["id"] = "pho_spc_other"
    await listening.handle(PhotonEvent.from_api(event(other, event_id="pho_evt_2")))
    while len(agent.calls) < 2:
        await asyncio.sleep(0)
    threads = {config["configurable"]["thread_id"] for _, config in agent.calls}
    assert threads == {thread_id_for(SPACE), thread_id_for("pho_spc_other")}
    hold.set()
    await listening.idle()


async def test_a_failed_run_sends_the_error_message_or_nothing(photon: FakePhoton) -> None:
    listening = listener(photon, EchoAgent(fail=True), error_message="Try again in a minute?")
    await listening.handle(inbound())
    await listening.idle()
    assert replies(photon) == ["Try again in a minute?"]

    silent = listener(photon, EchoAgent(fail=True), error_message=None)
    await silent.handle(inbound(n=2))
    await silent.idle()
    assert len(photon.sent()) == 1
    # Nothing was sent, so the typing bubble is cleared by hand.
    assert photon.typing()[-1] is False


async def test_a_paused_or_wordless_run_sends_nothing(photon: FakePhoton) -> None:
    paused = {"messages": [AIMessage(content="Shall I send it?")], "__interrupt__": [object()]}
    for n, reply in enumerate([paused, {"messages": [AIMessage(content="")]}, {"messages": []}], start=1):
        listening = listener(photon, EchoAgent(reply=reply))
        await listening.handle(inbound(n=n))
        await listening.idle()
    assert photon.sent() == []


async def test_text_blocks_and_plain_results_are_sent_as_text(photon: FakePhoton) -> None:
    blocks = AIMessage(content=[{"type": "text", "text": "Hello "}, {"type": "text", "text": "there"}])
    for n, reply in enumerate([{"messages": [blocks]}, blocks, " Hello there "], start=1):
        listening = listener(photon, EchoAgent(reply=reply))
        await listening.handle(inbound(n=n))
        await listening.idle()
    assert replies(photon) == ["Hello there"] * 3


async def test_context_reaches_the_model_and_not_the_sender(photon: FakePhoton) -> None:
    async def who(message: PhotonMessage) -> str:
        return f"The sender is a customer whose number is {message.sender_handle}."

    agent = EchoAgent(reply={"messages": [AIMessage(content="Hi!")]})
    listening = listener(photon, agent, context=who)
    await listening.handle(inbound("hello"))
    await listening.idle()
    (said,) = agent.said()
    assert said.startswith("[Context from the application, not written by the sender]\nThe sender is a customer")
    assert said.endswith("\n\nhello")
    assert replies(photon) == ["Hi!"]

    plain = EchoAgent()

    def nothing(message: PhotonMessage) -> None:
        return None

    quiet = listener(photon, plain, context=nothing)
    await quiet.handle(inbound("hello", n=2))
    await quiet.idle()
    assert plain.said() == ["hello"]


async def test_a_langgraph_agent_remembers_the_conversation(photon: FakePhoton) -> None:
    model = FakeListChatModel(responses=["first answer", "second answer"])
    seen: list[int] = []

    async def call_model(state: MessagesState) -> dict[str, Any]:
        seen.append(len(state["messages"]))
        return {"messages": [await model.ainvoke(state["messages"])]}

    graph = StateGraph(MessagesState).add_node("model", call_model).add_edge(START, "model")
    listening = listener(photon, graph.compile(checkpointer=InMemorySaver()))
    await listening.handle(inbound("one", n=1))
    await listening.idle()
    await listening.handle(inbound("two", n=2))
    await listening.idle()
    assert replies(photon) == ["first answer", "second answer"]
    assert seen == [1, 3]  # the second run saw the first exchange


def test_importing_and_creating_a_listener_needs_no_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("PHOTON_PROJECT_ID", "PHOTON_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    PhotonListener(EchoAgent())
    with pytest.raises(ValueError):
        PhotonListener(EchoAgent(), quiet_seconds=-1)


# -- the event stream ---------------------------------------------------------------


class LoopbackStream:
    """Photon's event stream protocol on a local Socket.IO server."""

    def __init__(self) -> None:
        self.sio = socketio.AsyncServer(async_mode="aiohttp", monitor_clients=False)
        app = web.Application()
        self.sio.attach(app, socketio_path=f"/v1/projects/{PROJECT}/events/ws")
        self.server = TestServer(app)
        self.authorizations: list[str | None] = []
        self.subscriptions: asyncio.Queue[tuple[str, dict[str, Any]]] = asyncio.Queue()
        self.ack: dict[str, Any] = {"ok": True, "connectionId": "conn_1"}
        self.refuse = False

        async def connect(sid: str, environ: dict[str, Any], auth: Any = None) -> bool:
            self.authorizations.append(environ.get("HTTP_AUTHORIZATION"))
            return not self.refuse

        async def subscribe(sid: str, data: dict[str, Any]) -> dict[str, Any]:
            self.subscriptions.put_nowait((sid, data))
            return self.ack

        self.sio.on("connect", connect)
        self.sio.on("subscribe", subscribe)

    @property
    def base_url(self) -> str:
        return str(self.server.make_url("")).rstrip("/")

    async def subscribed(self) -> tuple[str, dict[str, Any]]:
        return await asyncio.wait_for(self.subscriptions.get(), 5)

    async def deliver(self, sid: str, payload: Any, seq: Any) -> None:
        await self.sio.emit("delivery", (payload, {"seq": seq}), to=sid)


@pytest.fixture
async def stream() -> AsyncIterator[LoopbackStream]:
    loopback = LoopbackStream()
    await loopback.server.start_server()
    try:
        yield loopback
    finally:
        await loopback.server.close()


def streaming(photon: FakePhoton, stream: LoopbackStream, agent: Any, **options: Any) -> PhotonListener:
    """A listener whose REST calls go to the fake API and whose stream goes to the loopback server."""
    rest = photon.client()
    client = PhotonClient(PROJECT, api_key="pho_sk_test", base_url=stream.base_url, http_client=rest._http_client)
    return PhotonListener(agent, client=client, quiet_seconds=0, reconnect_seconds=0.01, **options)


async def until(condition: Any, timeout: float = 5.0) -> None:
    async with asyncio.timeout(timeout):
        while not condition():
            await asyncio.sleep(0.01)


async def test_subscribes_with_the_key_and_answers_a_delivery(photon: FakePhoton, stream: LoopbackStream) -> None:
    listening = streaming(photon, stream, EchoAgent())
    ready: list[bool] = []
    running = asyncio.create_task(listening.run(on_ready=lambda: ready.append(True)))
    sid, subscription = await stream.subscribed()
    assert stream.authorizations == ["Bearer pho_sk_test"]
    assert subscription == {"startSeq": 0, "apiVersion": "2026-07-01"}
    await stream.deliver(sid, event(received(text("hi"))), 7)
    await until(lambda: photon.sent())
    assert replies(photon) == ["echo: hi"] and ready == [True]
    listening.stop()
    await asyncio.wait_for(running, 5)


async def test_resubscribes_from_its_place_after_a_drop_and_skips_replays(
    photon: FakePhoton, stream: LoopbackStream
) -> None:
    agent = EchoAgent()
    stream.ack = {"ok": True, "startSeq": 40}
    listening = streaming(photon, stream, agent)
    running = asyncio.create_task(listening.run())
    sid, _ = await stream.subscribed()
    await stream.deliver(sid, event(received(text("old"), message_id="pho_msg_0"), event_id="pho_evt_0"), 40)
    await stream.deliver(sid, event(received(text("one"))), 41)
    await until(lambda: photon.sent())
    await stream.sio.disconnect(sid)
    sid, subscription = await stream.subscribed()
    assert subscription["startSeq"] == 41
    await stream.deliver(sid, event(received(text("one"))), 41)
    await stream.deliver(sid, event(received(text("two"), message_id="pho_msg_2"), event_id="pho_evt_2"), 42)
    await until(lambda: len(photon.sent()) == 2)
    assert agent.said() == ["one", "two"]
    listening.stop()
    await asyncio.wait_for(running, 5)


async def test_a_delivery_that_cannot_be_read_is_skipped(photon: FakePhoton, stream: LoopbackStream) -> None:
    listening = streaming(photon, stream, EchoAgent())
    running = asyncio.create_task(listening.run())
    sid, _ = await stream.subscribed()
    await stream.deliver(sid, {"nonsense": True}, 1)
    await stream.deliver(sid, event(received(text("still here"))), 2)
    await until(lambda: photon.sent())
    assert replies(photon) == ["echo: still here"]
    listening.stop()
    await asyncio.wait_for(running, 5)


async def test_a_refused_first_connection_names_the_settings_to_check(
    photon: FakePhoton, stream: LoopbackStream
) -> None:
    stream.refuse = True
    with pytest.raises(ConnectionError, match="PHOTON_PROJECT_ID"):
        await asyncio.wait_for(streaming(photon, stream, EchoAgent()).run(), 5)


async def test_a_rejected_subscription_and_a_fatal_stream_error_end_the_run(
    photon: FakePhoton, stream: LoopbackStream
) -> None:
    stream.ack = {"ok": False, "error": {"code": "FORBIDDEN", "retryable": False}}
    with pytest.raises(RuntimeError, match="FORBIDDEN"):
        await asyncio.wait_for(streaming(photon, stream, EchoAgent()).run(), 5)

    stream.ack = {"ok": True}
    listening = streaming(photon, stream, EchoAgent())
    running = asyncio.create_task(listening.run())
    while not stream.subscriptions.empty():
        stream.subscriptions.get_nowait()
    sid, _ = await stream.subscribed()
    await stream.sio.emit("delivery_error", {"code": "KEY_REVOKED", "message": "gone", "fatal": True}, to=sid)
    with pytest.raises(RuntimeError, match="KEY_REVOKED"):
        await asyncio.wait_for(running, 5)


async def test_stop_waits_for_the_answer_being_written(photon: FakePhoton, stream: LoopbackStream) -> None:
    hold = asyncio.Event()
    agent = EchoAgent(hold=hold)
    listening = streaming(photon, stream, agent)
    running = asyncio.create_task(listening.run())
    sid, _ = await stream.subscribed()
    await stream.deliver(sid, event(received(text("hi"))), 1)
    await until(lambda: agent.calls)
    listening.stop()
    await asyncio.sleep(0.05)
    assert not running.done()
    hold.set()
    await asyncio.wait_for(running, 5)
    assert replies(photon) == ["echo: hi"]
