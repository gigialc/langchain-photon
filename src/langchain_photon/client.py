"""PhotonClient: the connection to one Photon project.

A thin layer over the official ``photonhq-api`` client. It reads the project's credentials from the
environment, pins the API version, and returns plain JSON dicts so callers never depend on generated
model classes.
"""

from __future__ import annotations

import hashlib
import logging
import uuid
from os import getenv
from types import TracebackType
from typing import Any, cast

import httpx
import photon_api.rpc_generated as rpc
from photon_api import ApiError, AsyncPhoton

__all__ = ["DEFAULT_BASE_URL", "PHOTON_API_VERSION", "PhotonClient", "PhotonConfigError", "PhotonRequestError"]

logger = logging.getLogger(__name__)

PHOTON_API_VERSION = "2026-07-01"
"""The Photon API version this package is written against, sent as ``Photon-Version`` on every request."""

DEFAULT_BASE_URL = "https://api.photon.codes"

_MAX_PAGE = 100


class PhotonConfigError(RuntimeError):
    """A required Photon setting is missing. The message names the environment variable to set."""


class PhotonRequestError(RuntimeError):
    """Photon refused a request this package sent directly. ``body`` is Photon's problem document."""

    def __init__(self, status: int, body: Any) -> None:
        self.status = status
        self.body: dict[str, Any] = cast(dict[str, Any], body) if isinstance(body, dict) else {}
        super().__init__(f"{self.body.get('code') or f'HTTP_{status}'}: {self.body.get('title') or 'request failed'}")


def _dump(result: Any) -> Any:
    if result is None or isinstance(result, bytes | dict | list):
        return result
    return result.model_dump(mode="json", by_alias=True)


def idempotency_key(*parts: str) -> str:
    """A stable key for one send: the same parts always give the same key, so a retry sends nothing new."""
    digest = hashlib.sha256("\x1f".join(parts).encode()).hexdigest()
    return f"lcp-{digest[:48]}"


class PhotonClient:
    """The connection to one Photon project.

    Every argument falls back to an environment variable, read when the client is created. Share one
    client between the channel and the tools of a deployment so they reuse one HTTP connection pool.
    """

    def __init__(
        self,
        project_id: str | None = None,
        *,
        api_key: str | None = None,
        agent_user_id: str | None = None,
        base_url: str | None = None,
        timeout: float = 30.0,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        """Create a client.

        Args:
            project_id: The Photon project ID (``pho_prj_...``). Defaults to ``PHOTON_PROJECT_ID``.
            api_key: A project API key (``pho_sk_...``) with ``project:read`` and ``project:write``.
                Defaults to ``PHOTON_API_KEY``.
            agent_user_id: The agent user (``pho_usr_...``) that sends when a message is not a reply.
                Defaults to ``PHOTON_AGENT_USER_ID``, then to the project's only agent user on the platform.
            base_url: The API origin. Defaults to ``PHOTON_API_URL``, then ``https://api.photon.codes``.
            timeout: Per-request timeout in seconds.
            http_client: An ``httpx.AsyncClient`` to send requests with, for a proxy or a test double.
        """
        resolved_project = project_id or getenv("PHOTON_PROJECT_ID")
        if not resolved_project:
            raise PhotonConfigError("No Photon project ID. Pass project_id or set PHOTON_PROJECT_ID.")
        key = api_key or getenv("PHOTON_API_KEY")
        if not key:
            raise PhotonConfigError("No Photon API key. Pass api_key or set PHOTON_API_KEY.")
        self.project_id: str = resolved_project
        self.base_url: str = (base_url or getenv("PHOTON_API_URL") or DEFAULT_BASE_URL).rstrip("/")
        self.agent_user_id: str | None = agent_user_id or getenv("PHOTON_AGENT_USER_ID") or None
        self._api_key = key
        self._timeout = timeout
        self._http_client = http_client
        self._sdk: AsyncPhoton | None = None
        self._direct: httpx.AsyncClient | None = None
        self._agent_users: dict[str, str] = {}

    def __repr__(self) -> str:
        return f"PhotonClient(project_id={self.project_id!r}, base_url={self.base_url!r})"

    async def __aenter__(self) -> PhotonClient:
        return self

    async def __aexit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        """Close the HTTP connections. The client opens new ones if it is used again."""
        if self._sdk is not None:
            sdk, self._sdk = self._sdk, None
            await sdk.close()
        if self._direct is not None:
            direct, self._direct = self._direct, None
            await direct.aclose()

    def auth_headers(self) -> dict[str, str]:
        """The headers that authenticate a request to this project. They carry the API key."""
        return {"Authorization": f"Bearer {self._api_key}", "Photon-Version": PHOTON_API_VERSION}

    def _client(self) -> AsyncPhoton:
        if self._sdk is None:
            self._sdk = AsyncPhoton(
                base_url=self.base_url, headers=self.auth_headers, timeout=self._timeout, client=self._http_client
            )
        return self._sdk

    async def request(self, operation: str, **parts: Any) -> Any:
        """Call one Photon API operation in this project and return its JSON.

        ``operation`` is the method name under ``projects`` in the Photon client, and ``parts`` are its
        input members: ``path``, ``query``, ``body``, ``headers``. The project ID is filled in.
        """
        name = "".join(part.capitalize() for part in operation.split("_")) + "Input"
        model = getattr(rpc, name)
        merged = dict(parts)
        merged["path"] = {**merged.get("path", {}), "id": self.project_id}
        method = getattr(self._client().projects, operation)
        logger.debug("Photon %s", operation)
        return _dump(await method(model.model_validate(merged)))

    async def _call(
        self,
        method: str,
        path: str,
        *,
        json: Any = None,
        params: dict[str, str] | None = None,
        key: str | None = None,
    ) -> Any:
        """Call a project route the pinned ``photonhq-api`` release has no working method for. Returns its JSON."""
        http = self._http_client
        if http is None:
            if self._direct is None:
                self._direct = httpx.AsyncClient(timeout=self._timeout)
            http = self._direct
        headers = self.auth_headers()
        if key:
            headers["Idempotency-Key"] = key
        response = await http.request(
            method, f"{self.base_url}/v1/projects/{self.project_id}{path}", json=json, params=params, headers=headers
        )
        try:
            body = response.json() if response.content else None
        except ValueError:
            body = None
        if response.status_code >= 400:
            raise PhotonRequestError(response.status_code, body)
        return body

    async def _post(
        self, path: str, *, json: Any = None, params: dict[str, str] | None = None, key: str | None = None
    ) -> None:
        await self._call("POST", path, json=json, params=params, key=key)

    # -- webhooks ----------------------------------------------------------------

    async def webhook_destinations(self) -> list[dict[str, Any]]:
        """The project's webhook destinations."""
        page = await self._call("GET", "/webhooks/destinations")
        items = page.get("destinations") if isinstance(page, dict) else None
        return cast(list[dict[str, Any]], items) if isinstance(items, list) else []

    async def create_webhook_destination(
        self,
        url: str,
        *,
        name: str = "langchain-photon",
        events: tuple[str, ...] = ("message.received",),
        enabled: bool = True,
    ) -> tuple[dict[str, Any], str]:
        """Send the project's events to ``url``. Returns the destination and its signing secret.

        Photon shows the signing secret (``whsec_...``) only in this answer. Store it; it cannot be read again.
        A destination created with ``enabled=False`` receives nothing until it is enabled.
        """
        created = await self._call(
            "POST",
            "/webhooks/destinations",
            json={
                "name": name,
                "url": url,
                "apiVersion": PHOTON_API_VERSION,
                "enabledEvents": list(events),
                "status": "enabled" if enabled else "disabled",
            },
        )
        secret = created.get("signingSecret") if isinstance(created, dict) else None
        if not isinstance(secret, str) or not secret.startswith("whsec_"):
            raise PhotonRequestError(502, {"code": "NO_SIGNING_SECRET", "title": "Photon returned no signing secret"})
        # Photon has answered both ways: the destination under "destination", or its fields at the top level.
        destination = created.get("destination")
        return cast(dict[str, Any], destination if isinstance(destination, dict) else created), secret

    async def update_webhook_destination(
        self, destination_id: str, *, url: str | None = None, enabled: bool | None = None
    ) -> None:
        """Change where a destination delivers, or switch it on or off. Its signing secret stays the same."""
        changes: dict[str, str] = {}
        if url is not None:
            changes["url"] = url
        if enabled is not None:
            changes["status"] = "enabled" if enabled else "disabled"
        await self._call("PATCH", f"/webhooks/destinations/{destination_id}", json=changes)

    async def delete_webhook_destination(self, destination_id: str) -> None:
        await self._call("DELETE", f"/webhooks/destinations/{destination_id}")

    # -- sending -----------------------------------------------------------------

    async def send(
        self,
        space_id: str,
        sender_id: str,
        content: dict[str, Any],
        *,
        idempotency_key: str,
        parent_message_id: str | None = None,
    ) -> dict[str, Any]:
        """Send one message into a space as an agent user. ``content`` is a Photon content object."""
        body: dict[str, Any] = {"spaceId": space_id, "senderId": sender_id, "content": content}
        if parent_message_id:
            body["parentMessageId"] = parent_message_id
        sent = await self.request("send_message", body=body, headers={"idempotency-key": idempotency_key})
        return cast(dict[str, Any], sent)

    async def send_text(
        self,
        space_id: str,
        sender_id: str,
        text: str,
        *,
        idempotency_key: str,
        format: str = "markdown",
        parent_message_id: str | None = None,
    ) -> dict[str, Any]:
        """Send text. Photon renders Markdown where the platform supports it."""
        content = {"type": "text", "format": format, "text": text}
        return await self.send(
            space_id, sender_id, content, idempotency_key=idempotency_key, parent_message_id=parent_message_id
        )

    async def set_typing(self, space_id: str, sender_id: str, typing: bool) -> None:
        """Show or clear the typing bubble. Photon carries it as a message whose content is ``typing``."""
        await self._post(
            "/messages",
            json={"spaceId": space_id, "senderId": sender_id, "content": {"type": "typing", "active": typing}},
            # Each update is its own event: showing the bubble twice is two requests, not a retry of one.
            key=f"lcp-typing-{uuid.uuid4().hex}",
        )

    async def mark_read(self, space_id: str, agent_user_id: str | None = None) -> None:
        """Mark a conversation as read, on platforms with read receipts. ``agent_user_id`` is the line that reads."""
        await self._post(f"/spaces/{space_id}/read", params={"actorId": agent_user_id} if agent_user_id else None)

    # -- starting a conversation -------------------------------------------------

    async def agent_user_on(self, platform: str) -> str:
        """The agent user that sends on a platform: the configured one, or the project's only one there."""
        if self.agent_user_id:
            return self.agent_user_id
        if platform in self._agent_users:
            return self._agent_users[platform]
        agents: list[str] = []
        query: dict[str, Any] = {"platform": platform, "pageSize": _MAX_PAGE}
        seen: set[str] = set()
        while True:
            page = cast(dict[str, Any], await self.request("list_users", query=query))
            agents.extend(user["id"] for user in page.get("items", []) if user.get("kind") == "agent")
            token = page.get("nextPageToken")
            if not token or token in seen:
                break
            seen.add(token)
            query = {**query, "pageToken": token}
        if len(agents) != 1:
            raise PhotonConfigError(
                f"The project has {len(agents)} agent users on {platform}. Set PHOTON_AGENT_USER_ID to choose one."
            )
        self._agent_users[platform] = agents[0]
        return agents[0]

    async def open_space(self, platform: str, handle: str) -> tuple[str, str]:
        """Get the direct space with a person, creating it if needed. Returns ``(space_id, agent_user_id)``."""
        agent_id = await self.agent_user_on(platform)
        user = cast(
            dict[str, Any], await self.request("create_or_get_user", body={"platform": platform, "handle": handle})
        )
        space = cast(
            dict[str, Any],
            await self.request(
                "create_or_get_space",
                # iMessage needs the project's own line listed first.
                body={"platform": platform, "participantIds": [agent_id, user["id"]]},
                headers={"idempotency-key": idempotency_key("space", platform, agent_id, user["id"])},
            ),
        )
        return space["id"], agent_id


def describe_error(error: Exception) -> str:
    """A Photon failure as one line a model or a log can act on, without credentials."""
    if isinstance(error, ApiError | PhotonRequestError):
        body = cast(dict[str, Any], error.body) if isinstance(error.body, dict) else {}
        code = body.get("code") or f"HTTP_{error.status}"
        detail = body.get("detail") or body.get("title") or str(error)
        hint = body.get("remediation")
        return f"{code}: {detail}" + (f" ({hint})" if hint else "")
    return f"{type(error).__name__}: {error}"
