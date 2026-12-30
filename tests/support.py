"""A stand-in for the Photon API and helpers that build signed webhook deliveries."""

from __future__ import annotations

import base64
import json
import time
from dataclasses import dataclass, field
from typing import Any

import httpx
from managed_deepagents import HttpChannelRequest
from standardwebhooks import Webhook
from starlette.requests import Request

from langchain_photon import PhotonClient

PROJECT = "pho_prj_00000000000000000000000001"
AGENT = "pho_usr_00000000000000000000000002"
HUMAN = "pho_usr_00000000000000000000000001"
SPACE = "pho_spc_00000000000000000000000001"
SECRET = "whsec_" + base64.b64encode(b"a" * 32).decode()
NOW = "2026-12-08T12:00:00Z"

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


def user(user_id: str, kind: str, handle: str, platform: str = "imessage") -> dict[str, Any]:
    return {
        "id": user_id,
        "kind": kind,
        "handle": handle,
        "platform": platform,
        "projectId": PROJECT,
        "details": {},
        "metadata": {},
        "createdAt": NOW,
        "updatedAt": NOW,
    }


def space(space_id: str = SPACE, kind: str = "direct", platform: str = "imessage") -> dict[str, Any]:
    return {
        "id": space_id,
        "kind": kind,
        "platform": platform,
        "projectId": PROJECT,
        "participantIds": [AGENT, HUMAN],
        "details": {},
        "metadata": {},
        "createdAt": NOW,
        "updatedAt": NOW,
    }


def received(
    content: dict[str, Any],
    *,
    message_id: str = "pho_msg_00000000000000000000000001",
    platform: str = "imessage",
    space_kind: str = "direct",
    sender_kind: str = "human",
) -> dict[str, Any]:
    """An inbound message as Photon delivers it."""
    sender = HUMAN if sender_kind == "human" else AGENT
    return {
        "id": message_id,
        "platform": platform,
        "projectId": PROJECT,
        "status": "received",
        "content": content,
        "sentBy": user(sender, sender_kind, "+14155550123", platform),
        "receivedBy": user(AGENT, "agent", "+14155550188", platform),
        "space": space(kind=space_kind, platform=platform),
        "metadata": {},
        "timestamps": {"receivedAt": NOW},
        "createdAt": NOW,
        "updatedAt": NOW,
    }


def text(value: str) -> dict[str, Any]:
    return {"type": "text", "format": "plain", "text": value}


def event(message: dict[str, Any], *, event_id: str = "pho_evt_1", type: str = "message.received") -> dict[str, Any]:
    return {
        "id": event_id,
        "type": type,
        "apiVersion": "2026-07-01",
        "createdAt": NOW,
        "data": {"projectId": message.get("projectId", PROJECT), "object": message},
    }


def delivery(
    payload: dict[str, Any], *, secret: str = SECRET, timestamp: float | None = None, webhook_id: str | None = None
) -> HttpChannelRequest:
    """The request Managed Agents hands to ``verify`` and ``parse``, signed as Photon signs it."""
    from datetime import UTC, datetime

    body = json.dumps(payload).encode()
    msg_id = webhook_id or str(payload.get("id", "pho_evt_missing"))
    sent_at = datetime.fromtimestamp(timestamp if timestamp is not None else time.time(), tz=UTC)
    signature = Webhook(secret).sign(msg_id, sent_at, body.decode())
    headers = {
        "content-type": "application/json",
        "webhook-id": msg_id,
        "webhook-timestamp": str(int(sent_at.timestamp())),
        "webhook-signature": signature,
    }
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/channels/photon/events",
        "headers": [(name.encode(), value.encode()) for name, value in headers.items()],
    }
    return HttpChannelRequest(request=Request(scope), raw_body=body)


@dataclass
class FakePhoton:
    """Answers the Photon API routes the package calls, and records every request."""

    requests: list[httpx.Request] = field(default_factory=list)
    attachments: dict[str, tuple[str, bytes]] = field(default_factory=dict)
    agents: list[str] = field(default_factory=lambda: [AGENT])
    fail: dict[str, int] = field(default_factory=dict)
    history: list[dict[str, Any]] = field(default_factory=list)
    destinations: list[dict[str, Any]] = field(default_factory=list)
    id_field: str = "id"
    """The name of a webhook destination's ID. Photon called it ``destinationId`` before ``id``."""
    flat_created: bool = False
    """Answer a created destination with its fields at the top level, not under ``destination``."""

    def client(self) -> PhotonClient:
        http = httpx.AsyncClient(transport=httpx.MockTransport(self._handle))
        return PhotonClient(PROJECT, api_key="pho_sk_test", http_client=http)

    def calls(self, method: str, suffix: str) -> list[httpx.Request]:
        return [r for r in self.requests if r.method == method and r.url.path.endswith(suffix)]

    def posted(self) -> list[dict[str, Any]]:
        return [json.loads(r.content) for r in self.calls("POST", "/messages")]

    def sent(self) -> list[dict[str, Any]]:
        """The messages a person would see. Typing updates travel the same route and are left out."""
        return [body for body in self.posted() if body["content"]["type"] != "typing"]

    def typing(self) -> list[bool]:
        return [body["content"]["active"] for body in self.posted() if body["content"]["type"] == "typing"]

    def steps(self) -> list[str]:
        """What was asked of Photon, in order: ``read``, ``typing`` or ``message``, else the route's last part."""
        steps: list[str] = []
        for request in self.requests:
            last = request.url.path.rsplit("/", 1)[-1]
            if request.method == "POST" and last == "messages":
                last = "typing" if json.loads(request.content)["content"]["type"] == "typing" else "message"
            steps.append(last)
        return steps

    def _handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path.removeprefix(f"/v1/projects/{PROJECT}")
        kind = path
        if request.method == "POST" and path == "/messages" and b'"typing"' in request.content:
            kind = "/typing"
        for marker, status in self.fail.items():
            if marker in kind:
                return httpx.Response(status, json={"code": "TEST_FAILURE", "detail": "refused"})
        if path == "/webhooks/destinations" and request.method == "GET":
            return httpx.Response(200, json={"destinations": self.destinations})
        if path == "/webhooks/destinations" and request.method == "POST":
            destination = {**json.loads(request.content), self.id_field: f"pho_whd_{len(self.requests)}"}
            self.destinations.append(destination)
            created = dict(destination) if self.flat_created else {"destination": destination}
            return httpx.Response(201, json={**created, "signingSecret": SECRET})
        if path.startswith("/webhooks/destinations/") and request.method == "PATCH":
            for destination in self.destinations:
                if destination[self.id_field] == path.rsplit("/", 1)[-1]:
                    destination.update(json.loads(request.content))
            return httpx.Response(200, json={})
        if path.startswith("/webhooks/destinations/") and request.method == "DELETE":
            last = path.rsplit("/", 1)[-1]
            self.destinations = [d for d in self.destinations if d[self.id_field] != last]
            return httpx.Response(204)
        if request.method == "POST" and path == "/messages":
            body = json.loads(request.content)
            return httpx.Response(202, json=self._dispatched(body))
        if request.method == "GET" and path == "/messages":
            return httpx.Response(200, json={"items": self.history})
        if request.method == "POST" and path.startswith("/spaces/") and path.endswith("/read"):
            return httpx.Response(202)
        if path.endswith("/content"):
            return httpx.Response(200, content=self.attachments[path.split("/")[2]][1])
        if path.startswith("/attachments/"):
            attachment_id = path.split("/")[2]
            mime, data = self.attachments[attachment_id]
            return httpx.Response(
                200,
                json={
                    "id": attachment_id,
                    "projectId": PROJECT,
                    "contentType": mime,
                    "sizeBytes": len(data),
                    "filename": "photo",
                    "createdAt": NOW,
                    "updatedAt": NOW,
                },
            )
        if request.method == "GET" and path == "/users":
            return httpx.Response(200, json={"items": [user(a, "agent", "+14155550188") for a in self.agents]})
        if request.method == "POST" and path == "/users":
            return httpx.Response(200, json=user(HUMAN, "human", json.loads(request.content)["handle"]))
        if request.method == "POST" and path == "/spaces":
            return httpx.Response(200, json=space())
        return httpx.Response(404, json={"code": "NOT_FOUND", "detail": path})

    def _dispatched(self, body: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": f"pho_msg_sent_{len(self.requests)}",
            "platform": "imessage",
            "projectId": PROJECT,
            "status": "dispatched",
            "content": body["content"],
            "sentBy": user(AGENT, "agent", "+14155550188"),
            "space": space(),
            "metadata": {},
            "timestamps": {"dispatchedAt": NOW},
            "createdAt": NOW,
            "updatedAt": NOW,
        }
