"""The channel's callbacks, driven with the request and input types Managed Agents passes them."""

from __future__ import annotations

import sys
import time
import uuid
from typing import Any, cast

import pytest
from managed_deepagents import HttpChannel

from langchain_photon import (
    PhotonChannelAdapter,
    PhotonConfigError,
    PhotonMessage,
    WebhookPayloadError,
    photon_channel,
    thread_id_for,
)
from tests.support import AGENT, HUMAN, PNG, SECRET, SPACE, FakePhoton, delivery, event, received, text

# managed-deepagents 0.10 declares Python 3.11, but declaring a channel fails to import its runtime there.
needs_mda_runtime = pytest.mark.skipif(sys.version_info < (3, 12), reason="Managed Agents needs Python 3.12 or later")


def adapter(photon: FakePhoton, **options: Any) -> PhotonChannelAdapter:
    return PhotonChannelAdapter(client=photon.client(), webhook_secret=SECRET, **options)


# -- the declaration ---------------------------------------------------------------


@needs_mda_runtime
def test_declares_an_http_channel_that_replies(photon: FakePhoton) -> None:
    channel = photon_channel(client=photon.client(), webhook_secret=SECRET)
    assert isinstance(channel, HttpChannel)
    manifest = channel.requirements("photon")
    assert manifest["provider"] == "photon"
    assert manifest.get("eventsPath") == "/channels/photon/events"
    assert manifest["autoReply"] is True


@needs_mda_runtime
def test_importing_the_channel_needs_no_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("PHOTON_PROJECT_ID", "PHOTON_API_KEY", "PHOTON_WEBHOOK_SECRET"):
        monkeypatch.delenv(name, raising=False)
    assert isinstance(photon_channel(), HttpChannel)


# -- verify -------------------------------------------------------------------------


def test_verify_accepts_a_delivery_photon_signed(photon: FakePhoton) -> None:
    assert adapter(photon).verify(delivery(event(received(text("hi"))))) is True


def test_verify_rejects_another_secret(photon: FakePhoton) -> None:
    import base64

    other = "whsec_" + base64.b64encode(b"b" * 32).decode()
    assert adapter(photon).verify(delivery(event(received(text("hi"))), secret=other)) is False


def test_verify_rejects_a_changed_body(photon: FakePhoton) -> None:
    request = delivery(event(received(text("hi"))))
    tampered = type(request)(request=request.request, raw_body=request.raw_body.replace(b"hi", b"yo"))
    assert adapter(photon).verify(tampered) is False


def test_verify_rejects_a_replayed_delivery(photon: FakePhoton) -> None:
    old = delivery(event(received(text("hi"))), timestamp=time.time() - 600)
    assert adapter(photon).verify(old) is False


def test_verify_raises_without_a_secret(photon: FakePhoton, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PHOTON_WEBHOOK_SECRET", raising=False)
    unconfigured = PhotonChannelAdapter(client=photon.client())
    with pytest.raises(PhotonConfigError, match="PHOTON_WEBHOOK_SECRET"):
        unconfigured.verify(delivery(event(received(text("hi")))))


# -- parse --------------------------------------------------------------------------


async def test_parse_starts_a_run_for_a_text_message(photon: FakePhoton) -> None:
    result = await adapter(photon).parse(delivery(event(received(text("what's on my calendar?")))))
    assert result["type"] == "message"
    message = result["message"]
    assert message["user_id"] == HUMAN
    assert message.get("content") == "what's on my calendar?"
    assert message["target"] == {
        "space_id": SPACE,
        "sender_id": AGENT,
        "message_id": "pho_msg_00000000000000000000000001",
        "event_id": "pho_evt_1",
        "platform": "imessage",
    }
    assert message.get("delivery_key") == "pho_evt_1"
    assert cast(dict[str, Any], result.get("raw_event"))["type"] == "message.received"


async def test_parse_puts_context_in_front_of_the_message(photon: FakePhoton) -> None:
    def who(message: PhotonMessage) -> str:
        return f"The sender's number is {message.sender_handle}."

    result = await adapter(photon, context=who).parse(delivery(event(received(text("hi")))))
    assert result["type"] == "message"
    assert result["message"].get("content") == (
        "[Context from the application, not written by the sender]\nThe sender's number is +14155550123.\n\nhi"
    )


async def test_a_conversation_keeps_one_thread(photon: FakePhoton) -> None:
    first = await adapter(photon).parse(delivery(event(received(text("one")), event_id="pho_evt_1")))
    second = await adapter(photon).parse(delivery(event(received(text("two")), event_id="pho_evt_2")))
    assert first["type"] == "message" and second["type"] == "message"
    assert first["message"]["thread_id"] == second["message"]["thread_id"] == thread_id_for(SPACE)
    assert uuid.UUID(first["message"]["thread_id"])  # Managed Agents rejects anything but a UUID.


@pytest.mark.parametrize(
    "content",
    [
        {"type": "message.read"},
        {"type": "space.typing.update", "typing": True},
        {"type": "reaction", "reaction": "like"},
    ],
)
async def test_parse_ignores_what_nobody_wrote(photon: FakePhoton, content: dict[str, Any]) -> None:
    assert await adapter(photon).parse(delivery(event(received(content)))) == {"type": "ignore"}


async def test_parse_ignores_the_agents_own_messages(photon: FakePhoton) -> None:
    echo = received(text("hello from the agent"), sender_kind="agent")
    assert await adapter(photon).parse(delivery(event(echo))) == {"type": "ignore"}


async def test_parse_ignores_other_event_types(photon: FakePhoton) -> None:
    sent = event(received(text("hi")), type="message.delivered")
    assert await adapter(photon).parse(delivery(sent)) == {"type": "ignore"}


async def test_parse_ignores_email_unless_asked(photon: FakePhoton) -> None:
    mail = delivery(event(received(text("out of office"), platform="email")))
    assert await adapter(photon).parse(mail) == {"type": "ignore"}
    opted_in = await adapter(photon, platforms=["email"]).parse(mail)
    assert opted_in["type"] == "message"


async def test_parse_ignores_groups_unless_allowed(photon: FakePhoton) -> None:
    group = delivery(event(received(text("hi all"), space_kind="group")))
    assert await adapter(photon).parse(group) == {"type": "ignore"}
    assert (await adapter(photon, allow_groups=True).parse(group))["type"] == "message"


async def test_accept_filters_messages(photon: FakePhoton) -> None:
    seen: list[PhotonMessage] = []

    async def only_friends(message: PhotonMessage) -> bool:
        seen.append(message)
        return message.sender_handle == "+19995550000"

    result = await adapter(photon, accept=only_friends).parse(delivery(event(received(text("hi")))))
    assert result == {"type": "ignore"}
    assert seen[0].sender_handle == "+14155550123"


async def test_parse_rejects_another_projects_event(photon: FakePhoton) -> None:
    foreign = received(text("hi"))
    foreign["projectId"] = "pho_prj_someone_else"
    with pytest.raises(WebhookPayloadError, match="another project"):
        await adapter(photon).parse(delivery(event(foreign)))


async def test_parse_rejects_a_mismatched_webhook_id(photon: FakePhoton) -> None:
    with pytest.raises(WebhookPayloadError, match="webhook-id"):
        await adapter(photon).parse(delivery(event(received(text("hi"))), webhook_id="pho_evt_other"))


async def test_parse_rejects_an_unknown_api_version(photon: FakePhoton) -> None:
    payload = event(received(text("hi")))
    payload["apiVersion"] = "2031-01-01"
    with pytest.raises(WebhookPayloadError, match="Unsupported"):
        await adapter(photon).parse(delivery(payload))


# -- inbound media ------------------------------------------------------------------


async def test_a_photo_reaches_the_model_as_an_image(photon: FakePhoton) -> None:
    photon.attachments["pho_att_1"] = ("image/png", PNG)
    photo = received({"type": "attachment", "attachmentId": "pho_att_1"})
    result = await adapter(photon).parse(delivery(event(photo)))
    assert result["type"] == "message"
    (block,) = cast(list[dict[str, Any]], result["message"].get("content"))
    assert block["type"] == "image" and block["mime_type"] == "image/png"


async def test_a_group_of_text_and_photo_keeps_both(photon: FakePhoton) -> None:
    photon.attachments["pho_att_1"] = ("image/png", PNG)
    parts = [text("lunch receipt"), {"type": "attachment", "attachmentId": "pho_att_1"}]
    result = await adapter(photon).parse(delivery(event(received({"type": "group", "parts": parts}))))
    assert result["type"] == "message"
    blocks = cast(list[dict[str, Any]], result["message"].get("content"))
    assert [block["type"] for block in blocks] == ["text", "image"]


async def test_other_files_become_a_note_not_bytes(photon: FakePhoton) -> None:
    photon.attachments["pho_att_2"] = ("application/pdf", b"%PDF-1.7")
    result = await adapter(photon).parse(delivery(event(received({"type": "attachment", "attachmentId": "pho_att_2"}))))
    assert result["type"] == "message"
    (block,) = cast(list[dict[str, Any]], result["message"].get("content"))
    assert block["type"] == "text" and "pho_att_2" in block["text"] and "application/pdf" in block["text"]


async def test_an_image_that_is_not_what_it_claims_is_not_shown(photon: FakePhoton) -> None:
    photon.attachments["pho_att_3"] = ("image/png", b"<script>not a png</script>")
    result = await adapter(photon).parse(delivery(event(received({"type": "attachment", "attachmentId": "pho_att_3"}))))
    assert result["type"] == "message"
    (block,) = cast(list[dict[str, Any]], result["message"].get("content"))
    assert block["type"] == "text" and "not a readable" in block["text"]


async def test_an_oversized_image_is_not_downloaded(photon: FakePhoton) -> None:
    photon.attachments["pho_att_4"] = ("image/png", PNG)
    small = adapter(photon, max_image_bytes=8)
    result = await small.parse(delivery(event(received({"type": "attachment", "attachmentId": "pho_att_4"}))))
    assert result["type"] == "message"
    assert not photon.calls("GET", "/content")


async def test_heic_photos_are_converted(photon: FakePhoton) -> None:
    import io

    pillow_heif = pytest.importorskip("pillow_heif")
    from PIL import Image

    pillow_heif.register_heif_opener()
    buffer = io.BytesIO()
    Image.new("RGB", (8, 8), "red").save(buffer, format="HEIF")
    photon.attachments["pho_att_5"] = ("image/heic", buffer.getvalue())
    result = await adapter(photon).parse(delivery(event(received({"type": "attachment", "attachmentId": "pho_att_5"}))))
    assert result["type"] == "message"
    (block,) = cast(list[dict[str, Any]], result["message"].get("content"))
    assert block["type"] == "image" and block["mime_type"] == "image/jpeg"


# -- post ---------------------------------------------------------------------------

TARGET = {"space_id": SPACE, "sender_id": AGENT, "message_id": "pho_msg_1", "event_id": "pho_evt_1"}


async def test_post_sends_the_answer_into_the_conversation(photon: FakePhoton) -> None:
    posted = await adapter(photon).post({"type": "content", "content": "You're free after 3.", "target": TARGET})
    (sent,) = photon.sent()
    assert sent == {
        "spaceId": SPACE,
        "senderId": AGENT,
        "content": {"type": "text", "format": "markdown", "text": "You're free after 3."},
    }
    assert posted["id"].startswith("pho_msg_sent_")


async def test_post_joins_text_blocks(photon: FakePhoton) -> None:
    blocks: Any = [
        {"type": "text", "text": "Logged. "},
        {"type": "reasoning", "reasoning": "…"},
        {"type": "text", "text": "$42.10."},
    ]
    await adapter(photon).post({"type": "content", "content": blocks, "target": TARGET})
    assert photon.sent()[0]["content"]["text"] == "Logged. $42.10."


async def test_a_retried_post_reuses_its_idempotency_key(photon: FakePhoton) -> None:
    channel = adapter(photon)
    await channel.post({"type": "content", "content": "Done.", "target": TARGET})
    await channel.post({"type": "content", "content": "Done.", "target": TARGET})
    await channel.post({"type": "content", "content": "One more thing.", "target": TARGET})
    keys = [request.headers["idempotency-key"] for request in photon.calls("POST", "/messages")]
    assert keys[0] == keys[1] != keys[2]


async def test_post_refuses_an_empty_answer(photon: FakePhoton) -> None:
    with pytest.raises(ValueError, match="no text"):
        await adapter(photon).post({"type": "content", "content": "  ", "target": TARGET})
    assert not photon.sent()


async def test_post_refuses_a_foreign_target(photon: FakePhoton) -> None:
    with pytest.raises(ValueError, match="Photon target"):
        await adapter(photon).post({"type": "content", "content": "hi", "target": "C0123SLACK"})


async def test_post_sends_native_photon_content(photon: FakePhoton) -> None:
    native: Any = {"type": "attachment", "attachmentId": "pho_att_9"}
    await adapter(photon).post({"type": "native", "native": native, "target": TARGET})
    assert photon.sent()[0]["content"] == native


# -- acknowledgements ---------------------------------------------------------------

DELIVERY: Any = {"thread_id": thread_id_for(SPACE)}


async def test_an_accepted_message_is_read_and_shows_typing(photon: FakePhoton) -> None:
    await adapter(photon).on_received(TARGET, DELIVERY)
    (read,) = photon.calls("POST", f"/spaces/{SPACE}/read")
    assert read.url.params["actorId"] == AGENT
    assert photon.posted() == [{"spaceId": SPACE, "senderId": AGENT, "content": {"type": "typing", "active": True}}]
    assert photon.steps() == ["read", "typing"]


async def test_a_line_that_refuses_typing_does_not_break_the_run(photon: FakePhoton) -> None:
    photon.fail["/typing"] = 422
    photon.fail["/read"] = 409
    await adapter(photon).on_received(TARGET, DELIVERY)  # does not raise
    assert photon.steps() == ["read", "typing"]


async def test_typing_clears_when_no_answer_is_coming(photon: FakePhoton) -> None:
    failed: Any = {**DELIVERY, "type": "run", "run": {"id": "r1", "status": "error"}, "interrupts": []}
    await adapter(photon).on_finish(TARGET, failed)
    assert photon.typing() == [False]


async def test_typing_is_left_alone_after_an_answer(photon: FakePhoton) -> None:
    succeeded: Any = {**DELIVERY, "type": "run", "run": {"id": "r1", "status": "success"}, "interrupts": []}
    await adapter(photon).on_finish(TARGET, succeeded)
    assert photon.requests == []


@needs_mda_runtime
async def test_a_custom_error_message_replaces_the_default(photon: FakePhoton) -> None:
    channel = photon_channel(client=photon.client(), webhook_secret=SECRET, error_message="Something broke. Try again?")
    assert channel.on_error is not None
    await channel.on_error(RuntimeError("model overloaded"), TARGET)
    assert photon.sent()[0]["content"]["text"] == "Something broke. Try again?"
    assert photon_channel(client=photon.client()).on_error is None
