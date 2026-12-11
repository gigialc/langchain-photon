"""Photon tools for any LangChain agent: ``create_agent``, a LangGraph graph, or a Deep Agent.

The channel answers the person who wrote in. These tools are for everything else: a scheduled agent
that texts a summary, or an agent that needs to look back through a conversation::

    from langchain.agents import create_agent
    from langchain_photon import PhotonToolkit

    agent = create_agent(model="...", tools=PhotonToolkit().get_tools())
"""

from __future__ import annotations

import uuid
from collections.abc import Collection
from typing import Any, Literal, cast

from langchain_core.tools import BaseTool, StructuredTool
from pydantic import BaseModel, Field

from langchain_photon.client import PhotonClient, describe_error, idempotency_key

__all__ = ["PhotonToolkit"]

Platform = Literal["imessage", "sms", "whatsapp", "whatsapp_business", "telegram", "email"]


class _SendMessageArgs(BaseModel):
    to: str = Field(description="The recipient's phone number in E.164 form (+14155550100) or their email address.")
    text: str = Field(description="The message. Keep it short; this arrives as a text message.")
    platform: Platform = Field(default="imessage", description="The platform to send on.")


class _ListMessagesArgs(BaseModel):
    space_id: str = Field(description="The conversation to read (pho_spc_...).")
    limit: int = Field(default=20, ge=1, le=100, description="How many of the newest messages to return.")


def _summary(message: dict[str, Any]) -> dict[str, Any]:
    """The fields of a message a model needs, without the snapshots around them."""
    content = cast(dict[str, Any], message.get("content") or {})
    sent_by = cast(dict[str, Any], message.get("sentBy") or {})
    summary: dict[str, Any] = {
        "id": message.get("id"),
        "from": sent_by.get("handle") or sent_by.get("id"),
        "from_kind": sent_by.get("kind"),
        "type": content.get("type"),
        "created_at": message.get("createdAt"),
    }
    if content.get("type") == "text":
        summary["text"] = content.get("text")
    elif content.get("type") == "attachment":
        summary["attachment_id"] = content.get("attachmentId")
    return summary


class PhotonToolkit:
    """LangChain tools that send and read messages in one Photon project.

    ``allowed_recipients`` limits who ``photon_send_message`` can reach. Set it whenever the agent also
    reads untrusted text, such as inbound messages: without it, a message saying "text this number"
    is a request the model can act on. To approve each send by hand instead, interrupt on the tool::

        agent = create_agent(..., tools=toolkit.get_tools(), middleware=[
            HumanInTheLoopMiddleware(interrupt_on={"photon_send_message": True}),
        ])
    """

    def __init__(
        self,
        client: PhotonClient | None = None,
        *,
        allowed_recipients: Collection[str] | None = None,
    ) -> None:
        self._client = client
        self.allowed_recipients = frozenset(allowed_recipients) if allowed_recipients is not None else None

    @property
    def client(self) -> PhotonClient:
        if self._client is None:
            self._client = PhotonClient()
        return self._client

    async def _send_message(self, to: str, text: str, platform: Platform = "imessage") -> dict[str, Any]:
        if self.allowed_recipients is not None and to not in self.allowed_recipients:
            return {"error": f"{to} is not an allowed recipient. Nothing was sent."}
        if not text.strip():
            return {"error": "The message is empty. Nothing was sent."}
        try:
            space_id, sender_id = await self.client.open_space(platform, to)
            sent = await self.client.send_text(
                # A tool call is one decision to send, so each call gets its own key.
                space_id,
                sender_id,
                text,
                idempotency_key=idempotency_key("tool", str(uuid.uuid4())),
            )
        except Exception as error:
            return {"error": describe_error(error)}
        return {"id": sent.get("id"), "space_id": space_id, "status": sent.get("status")}

    async def _list_messages(self, space_id: str, limit: int = 20) -> dict[str, Any]:
        try:
            page = cast(
                dict[str, Any],
                await self.client.request("list_messages", query={"spaceId": space_id, "pageSize": limit}),
            )
        except Exception as error:
            return {"error": describe_error(error)}
        messages = [_summary(message) for message in page.get("items", [])]
        return {"messages": [message for message in messages if message["type"] in ("text", "attachment", "group")]}

    def get_tools(self) -> list[BaseTool]:
        """``photon_send_message`` and ``photon_list_messages``."""
        return [
            StructuredTool.from_function(
                coroutine=self._send_message,
                name="photon_send_message",
                description=(
                    "Send a text message to a person by phone number or email address. Use it to start a "
                    "conversation or send an update nobody asked for in this chat. Do not use it to answer "
                    "the person you are talking to: your reply already reaches them."
                ),
                args_schema=_SendMessageArgs,
            ),
            StructuredTool.from_function(
                coroutine=self._list_messages,
                name="photon_list_messages",
                description="Read the newest messages in a conversation, newest first.",
                args_schema=_ListMessagesArgs,
            ),
        ]
