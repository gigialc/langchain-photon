"""The channel behind Managed Agents' own request handler, as a deployment serves it.

These call ``channel.events``, the handler mounted at ``/channels/<name>/events``, so the statuses are
the ones Photon receives. No agent runtime is running, so an accepted message stops where a run would start.
"""

from __future__ import annotations

import json
import sys
from typing import Any, cast

import pytest

if sys.version_info < (3, 12):
    # managed-deepagents 0.10 declares Python 3.11 but its runtime does not import there.
    pytest.skip("Managed Agents' request handler needs Python 3.12 or later", allow_module_level=True)

from managed_deepagents._channels.http import ingress  # noqa: E402

from langchain_photon import photon_channel  # noqa: E402
from tests.support import PNG, SECRET, FakePhoton, delivery, event, received, text  # noqa: E402


async def serve(photon: FakePhoton, payload: dict[str, Any], **signing: Any) -> tuple[int, dict[str, Any]]:
    channel = photon_channel(client=photon.client(), webhook_secret=signing.pop("channel_secret", SECRET))
    request = delivery(payload, **signing)
    context: Any = {"name": "photon", "request": request.request, "raw_body": request.raw_body, "channel": channel}
    response = await channel.events(context)
    return response.status_code, json.loads(bytes(response.body))


async def test_a_forged_request_gets_401(photon: FakePhoton) -> None:
    import base64

    forged = "whsec_" + base64.b64encode(b"z" * 32).decode()
    assert await serve(photon, event(received(text("hi"))), secret=forged) == (
        401,
        {"error": "invalid channel signature"},
    )
    assert not photon.requests


async def test_a_read_receipt_is_ignored_with_202(photon: FakePhoton) -> None:
    assert await serve(photon, event(received({"type": "message.read"}))) == (202, {"status": "ignored"})


async def test_another_projects_event_gets_400(photon: FakePhoton) -> None:
    foreign = received(text("hi"))
    foreign["projectId"] = "pho_prj_someone_else"
    assert await serve(photon, event(foreign)) == (400, {"error": "invalid channel payload"})


async def test_a_missing_secret_gets_500_so_photon_retries(photon: FakePhoton, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PHOTON_WEBHOOK_SECRET", raising=False)
    status, body = await serve(photon, event(received(text("hi"))), channel_secret=None)
    assert (status, body) == (500, {"error": "channel verification failed"})


async def test_a_valid_message_passes_validation_and_reaches_the_runtime(
    photon: FakePhoton, monkeypatch: pytest.MonkeyPatch
) -> None:
    # With no runtime configured, the handler stops at the point where it would start the run. Reaching
    # that point means the signature verified and the parsed message was accepted as valid.
    monkeypatch.delenv("MDA_ASSISTANT_ID", raising=False)
    assert await serve(photon, event(received(text("hi")))) == (500, {"error": "channel runtime is not configured"})


async def test_the_image_block_is_one_the_runtime_accepts(photon: FakePhoton) -> None:
    photon.attachments["pho_att_1"] = ("image/png", PNG)
    channel = photon_channel(client=photon.client(), webhook_secret=SECRET)
    photo = received({"type": "attachment", "attachmentId": "pho_att_1"})
    result = await cast(Any, channel.parse)(delivery(event(photo)))
    normalized: Any = ingress.normalize_http_message(result["message"]["content"])
    assert normalized["content"][0]["type"] == "image"
