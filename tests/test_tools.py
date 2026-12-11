from __future__ import annotations

import json

from langchain_photon import PhotonToolkit
from tests.support import AGENT, HUMAN, SPACE, FakePhoton, received, text


def tools(toolkit: PhotonToolkit) -> dict[str, object]:
    return {tool.name: tool for tool in toolkit.get_tools()}


async def test_send_message_opens_the_space_and_sends(photon: FakePhoton) -> None:
    send = PhotonToolkit(photon.client()).get_tools()[0]
    result = await send.ainvoke({"to": "+14155550123", "text": "Your order shipped."})
    assert result["space_id"] == SPACE and result["status"] == "dispatched"
    (space,) = photon.calls("POST", "/spaces")
    # iMessage needs the project's own line listed first.
    assert json.loads(space.content)["participantIds"] == [AGENT, HUMAN]
    assert photon.sent()[0]["content"]["text"] == "Your order shipped."


async def test_send_message_respects_the_allowlist(photon: FakePhoton) -> None:
    send = PhotonToolkit(photon.client(), allowed_recipients=["+14155550123"]).get_tools()[0]
    result = await send.ainvoke({"to": "+19995550000", "text": "hello"})
    assert "not an allowed recipient" in result["error"]
    assert not photon.requests


async def test_send_message_returns_photons_error_to_the_model(photon: FakePhoton) -> None:
    photon.fail["/messages"] = 403
    send = PhotonToolkit(photon.client()).get_tools()[0]
    result = await send.ainvoke({"to": "+14155550123", "text": "hello"})
    assert result == {"error": "TEST_FAILURE: refused"}


async def test_send_message_needs_one_agent_user(photon: FakePhoton) -> None:
    photon.agents = [AGENT, "pho_usr_another_line"]
    send = PhotonToolkit(photon.client()).get_tools()[0]
    result = await send.ainvoke({"to": "+14155550123", "text": "hello"})
    assert "PHOTON_AGENT_USER_ID" in result["error"]


async def test_list_messages_returns_what_people_wrote(photon: FakePhoton) -> None:
    photon.history = [received(text("are you there?")), received({"type": "message.read"}, message_id="pho_msg_2")]
    read = PhotonToolkit(photon.client()).get_tools()[1]
    result = await read.ainvoke({"space_id": SPACE})
    assert [message["text"] for message in result["messages"]] == ["are you there?"]
    assert result["messages"][0]["from"] == "+14155550123"


def test_tool_names_are_namespaced(photon: FakePhoton) -> None:
    assert set(tools(PhotonToolkit(photon.client()))) == {"photon_send_message", "photon_list_messages"}
