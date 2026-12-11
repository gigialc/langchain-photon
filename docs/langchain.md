---
title: LangChain
description: Connect LangChain agents and Managed Agents to iMessage, SMS, WhatsApp, WhatsApp Business, and Telegram with langchain-photon.
---

<!-- Proposed page for https://photon.codes/docs/beta/integrations/langchain -->

> Draft written for Photon's review as part of an independent proposal. Photon has not published or approved it.


# LangChain

> Connect LangChain agents and Managed Agents to iMessage, SMS, WhatsApp, WhatsApp Business, and Telegram with langchain-photon.

[`langchain-photon`](https://github.com/photon-hq/langchain) connects
[LangChain](https://docs.langchain.com) agents to the channels of a Photon Beta project.

The package has three parts that work on their own or together:

| Part | What it does | Needs a public URL |
| - | - | - |
| `PhotonListener` | Receives messages over Photon's WebSocket event stream and answers each conversation with any LangChain agent, in plain `asyncio`. | No |
| `photon_channel()` | Receives messages over a signed webhook as a channel of a [Managed Agents](https://docs.langchain.com/langsmith/python/managed-agents-overview) deployment. | LangSmith provides it |
| `PhotonToolkit` | LangChain tools that send a message or read a conversation. | No |

Start with `PhotonListener`. It runs on your machine with a Photon project and a model key. Move to
`photon_channel()` when you want LangSmith to host the agent.

## Before you start

You need a Photon Beta project with a connected channel and an API key that has `project:read` and
`project:write`. See [Set up your project](/docs/beta/get-started/project.md) and
[Connect iMessage](/docs/beta/get-started/imessage.md).

Export the project credentials:

```bash
export PHOTON_PROJECT_ID=pho_prj_REPLACE_WITH_YOUR_PROJECT_ID
export PHOTON_API_KEY=pho_sk_REPLACE_WITH_YOUR_PROJECT_API_KEY
```

> [!NOTE]
>
> On the free shared iMessage line, add your phone number as an authorized sender in the dashboard first.
> A shared line answers only people who have messaged it.

## Receive and reply with `PhotonListener`

`PhotonListener` opens an outbound [WebSocket](/docs/beta/message-delivery/websocket.md) connection to
Photon, so your code needs no public URL and nothing is deployed.

```bash
pip install langchain-photon langchain langchain-anthropic
```

```python agent.py
import asyncio

from langchain.agents import create_agent
from langchain_photon import PhotonListener
from langgraph.checkpoint.memory import InMemorySaver

agent = create_agent(
    "anthropic:claude-sonnet-5-5",
    system_prompt="You answer text messages. Keep replies short.",
    checkpointer=InMemorySaver(),
)


async def main() -> None:
    listener = PhotonListener(agent)
    await listener.run(on_ready=lambda: print("Listening for messages. Press Ctrl+C to stop."))


asyncio.run(main())
```

Run it, wait for **Listening for messages**, and text your Photon line. The agent marks the message read,
shows the typing bubble while it works, and answers in the same conversation.

`agent` can be anything with LangChain's `ainvoke` whose input is `{"messages": [...]}`: the result of
`create_agent`, a Deep Agent, or a compiled LangGraph graph.

### How the listener runs your agent

| Photon | LangChain | Why it matters |
| - | - | - |
| Space | `thread_id` | One conversation is one thread. With a checkpointer, the agent remembers it. |
| Messages sent close together | One run | A photo and its caption, or three quick texts, are answered once. Set the wait with `quiet_seconds`. |
| Line that was texted (`receivedBy.id`) | Reply sender | The answer comes from the number the person messaged. |
| Space, platform, sender, and message IDs | Run `metadata` | They appear on the LangSmith trace when tracing is on. |

One conversation is answered in order. Different conversations run side by side. A run that pauses for
human approval sends nothing.

| Option | Default | Purpose |
| - | - | - |
| `client` | from the environment | A `PhotonClient`. Share it with `PhotonToolkit`. |
| `platforms` | all except email | The platforms to answer. |
| `allow_groups` | `False` | Answer in group conversations. |
| `accept` | none | Called with each `PhotonMessage`; return `False` to ignore it. May be async. |
| `context` | none | Called with each accepted `PhotonMessage`; return text the model should know for this turn. The sender does not see it. May be async. |
| `mark_read`, `typing_indicator` | `True` | Read receipts and the typing bubble. Both are best effort. |
| `error_message` | a short apology | The text to send when a run fails. `None` sends nothing. |
| `max_image_bytes` | 20 MB | The largest inbound image shown to the model. |
| `quiet_seconds` | `1.0` | How long to wait for a follow-up message before answering. |

> [!NOTE]
>
> The listener keeps its place in the stream across reconnects, but not across restarts. Messages that
> arrive while the program is stopped are not answered. Run one listener per project.

## Deploy as a Managed Agents channel

[Managed Agents](https://docs.langchain.com/langsmith/python/managed-agents-overview) runs an
agent you define as a directory of files. A
[channel](https://docs.langchain.com/langsmith/python/managed-agents-channels) makes that agent
reachable from a messaging service. `photon_channel()` is a channel for Photon.

You declare the channel in one file. Managed Agents serves the webhook endpoint, runs the agent, and
keeps the conversation. You do not run a server. You need a LangSmith account with Managed Agents
enabled; create a project with the
[quickstart](https://docs.langchain.com/langsmith/python/managed-agents-quickstart).

## 1. Install the package

From the agent project:

```bash
uv add "langchain-photon[mda]"
```

> [!NOTE]
>
> Use Python 3.12 or later for the agent project. `managed-deepagents` 0.10 declares 3.11, but `mda deploy`
> fails there with a pydantic `TypedDict` error.

Add the `heic` extra to show iPhone photos to the model: `uv add "langchain-photon[mda,heic]"`.

## 2. Add the project credentials

Add your project ID and API key to the agent's `.env`:

```bash .env
PHOTON_PROJECT_ID=pho_prj_REPLACE_WITH_YOUR_PROJECT_ID
PHOTON_API_KEY=pho_sk_REPLACE_WITH_YOUR_PROJECT_API_KEY
```

`mda deploy` forwards the values in `.env` as deployment secrets.

## 3. Add the channel

```bash
uv run langchain-photon init
```

The command writes `channels/photon.py`:

```python channels/photon.py
from langchain_photon import photon_channel

channel = photon_channel()
```

The file name becomes the channel name and the endpoint path. This declaration is served at
`/channels/photon/events`.

The command also prepares a webhook destination for `message.received`, switched off, and saves its signing
secret to `.env` as `PHOTON_WEBHOOK_SECRET`. It does not print the secret.

## 4. Deploy the agent

```bash
uv run mda deploy
```

## 5. Connect the webhook

```bash
uv run langchain-photon connect
```

`connect` finds the deployed agent in LangSmith, points the webhook destination at it, switches the
destination on, and prints the number to text. To name the agent yourself, pass the Agent Server URL that
`mda deploy` prints: `uv run langchain-photon connect https://REPLACE_WITH_YOUR_AGENT_SERVER_URL`.

To set this up by hand, open your project's [Webhooks](https://app.beta.photon.codes/project/webhooks)
page, select **Add a destination**, and use the URL `https://<agent-server-url>/channels/photon/events`
with the event `message.received`. Photon shows the signing secret once. Add it to `.env` as
`PHOTON_WEBHOOK_SECRET` and deploy again.

> [!WARNING]
>
> The API key and the signing secret are different credentials. The API key authorizes Photon API calls.
> The signing secret authenticates inbound deliveries. Keep both out of source control.

## 6. Text your agent

Send a message to your Photon line. The agent marks it read, shows the typing bubble while it works, and
answers in the same conversation. Open LangSmith to see the trace of the run.

## How messages map to a Managed Agent

| Photon | Managed Agents | Why it matters |
| - | - | - |
| Space | Thread | One conversation keeps one durable thread, so the agent remembers it. |
| Sender (`sentBy.id`) | Caller (`user_id`) | [Identity](https://docs.langchain.com/langsmith/python/managed-agents-identity) is scoped to the person, under the `photon` provider. |
| Event ID | Delivery key | A redelivered event does not start a second run. |
| Line that was texted (`receivedBy.id`) | Reply sender | The answer comes from the number the person messaged. |

A message someone sends while the agent is working does not start a second reply. It joins the active run
at the next model call. See
[Send messages to a running agent](https://docs.langchain.com/langsmith/python/managed-agents-channels#send-messages-to-a-running-agent).

### What starts a run

The channel and the listener start a run for text, attachments, and groups of both, sent by a person in a direct
conversation. It ignores:

- Read receipts, typing updates, and reactions.
- Messages your own agent sent.
- Events other than `message.received`.
- Email, unless you pass `platforms`. Every email sender reports as `human`, including autoresponders.
- Group conversations, unless you pass `allow_groups=True`.

### Attachments

An inbound JPEG, PNG, GIF, or WebP image reaches the model as an image. With the `heic` extra, HEIC photos
are converted to JPEG first. Any other file reaches the model as a short note with its attachment ID, and
its bytes do not enter the conversation.

## Configure the channel

```python channels/photon.py
from langchain_photon import photon_channel

channel = photon_channel(
    platforms=["imessage", "sms"],
    accept=lambda message: message.sender_handle in {"+14155550100"},
    error_message="Something went wrong on my side. Try again in a minute?",
)
```

| Option | Default | Purpose |
| - | - | - |
| `platforms` | All except email | The platforms to answer. |
| `allow_groups` | `False` | Answer in group conversations. |
| `accept` | None | Called with each message. Return `False` to ignore it. Can be async. |
| `context` | None | Called with each accepted message. Return text the model should know for this turn. Can be async. |
| `mark_read` | `True` | Mark each accepted message as read. |
| `typing_indicator` | `True` | Show the typing bubble while the agent works. |
| `error_message` | Managed Agents' default | The text to send when a run fails. |
| `max_image_bytes` | 20 MB | The largest inbound image shown to the model. |
| `webhook_secret` | `PHOTON_WEBHOOK_SECRET` | The destination's signing secret. |
| `client` | From the environment | A `PhotonClient` to share with `PhotonToolkit`. |

Read receipts and typing indicators are best effort. A shared iMessage line can reject them, and the run
continues.

## Filter and enrich inbound messages

`accept` decides which messages reach the agent, and `context` attaches private context to the turn. Both
receive the `PhotonMessage` and work the same way on `photon_channel()` and `PhotonListener`:

```python
CUSTOMERS = {"+14155550100": "Ada, on the Pro plan"}

channel = photon_channel(
    accept=lambda message: message.sender_handle in CUSTOMERS,
    context=lambda message: f"The sender is {CUSTOMERS[message.sender_handle]}.",
)
```

The context is placed in front of the message, marked as coming from your application. The sender does not
see it.

## Webhook verification

A Managed Agents HTTP channel has no platform authentication. The channel's signature check is the
only thing between the public endpoint and an agent run, so it cannot be turned off.

The channel verifies each request with [Standard Webhooks](/docs/beta/message-delivery/webhook.md) against
the original body and rejects timestamps more than five minutes old. It also checks that the event belongs
to your project.

| Response | Cause | What Photon does |
| - | - | - |
| `202` | The run was accepted, or the event was ignored. | Marks the delivery successful. |
| `401` | The signature did not verify. | Stops this delivery. |
| `400` | The event is malformed, belongs to another project, or uses an unsupported API version. | Stops this delivery. |
| `500` | `PHOTON_WEBHOOK_SECRET` is missing or is not a `whsec_` secret. | Retries, so messages are not lost while you fix the secret. |

A `202` means the run started. The answer arrives later as a new message.

## Send messages with `PhotonToolkit`

`PhotonToolkit` gives any LangChain agent tools to message people:

```bash
pip install langchain-photon
```

```python
from langchain.agents import create_agent
from langchain_photon import PhotonToolkit

agent = create_agent(
    model="anthropic:claude-sonnet-5-5",
    tools=PhotonToolkit().get_tools(),
)
```

| Tool | What it does |
| - | - |
| `photon_send_message` | Sends text to a phone number or email address. Opens the conversation if needed. |
| `photon_list_messages` | Reads the newest messages in a conversation. |

In a Managed Agent, use the toolkit for messages that are not replies, such as a
[scheduled](https://docs.langchain.com/langsmith/python/managed-agents-schedules) summary. The channel
already delivers the agent's answer to the person who wrote in.

### Limit who the agent can reach

Anyone who can message your line can write "text this number for me". If the agent has
`photon_send_message` and reads inbound messages, restrict it:

```python
PhotonToolkit(allowed_recipients=["+14155550100"])
```

Or pause for approval before each send:

```python agent.py
agent = define_deep_agent(
    name="assistant",
    model="anthropic:claude-sonnet-5-5",
    tools=PhotonToolkit().get_tools(),
    interrupt_on={"photon_send_message": True},
)
```

## Environment variables

| Environment variable | Required | Purpose |
| - | - | - |
| `PHOTON_PROJECT_ID` | Yes | Your Beta project ID (`pho_prj_...`). |
| `PHOTON_API_KEY` | Yes | A project API key (`pho_sk_...`). |
| `PHOTON_WEBHOOK_SECRET` | Channel only | The webhook destination's signing secret (`whsec_...`). |
| `PHOTON_AGENT_USER_ID` | No | The Agent User that `photon_send_message` sends as. Set it when the project has more than one line on a platform. |
| `PHOTON_API_URL` | No | Photon API origin. Defaults to `https://api.photon.codes`. |

## Troubleshooting

| What you see | What to check |
| - | - |
| `Could not connect to the Photon event stream` | `PHOTON_PROJECT_ID` must be the project ID (`pho_prj_...`), not the organization ID (`pho_org_...`), and the API key needs `project:read`. |
| The listener is running but nothing happens | Send the message after **Listening for messages** appears. Earlier messages are not replayed. |
| No run starts | Check [Event Deliveries](https://app.beta.photon.codes/project/activity/events). The destination must subscribe to `message.received` and point to `/channels/photon/events`. |
| `401` on every delivery | `PHOTON_WEBHOOK_SECRET` belongs to another destination, or you did not redeploy after you set it. |
| `500` on every delivery | `PHOTON_WEBHOOK_SECRET` is not set in the deployment. |
| `400` on every delivery | `PHOTON_PROJECT_ID` is not the project that owns the webhook destination. |
| The run succeeds but no message arrives | The API key lacks `project:write`. Check the send in [API Activities](https://app.beta.photon.codes/project/activity). |
| A photo arrives as a note | Install the `heic` extra. iPhones send HEIC. |

## Photon API version

`langchain-photon` sends `Photon-Version: 2026-07-01` on every request, subscribes to the event stream
with that version, and reads webhook events of that version. Choose that version when you add a webhook
destination.

## Next steps

> [card] [Managed Agents channels](https://docs.langchain.com/langsmith/python/managed-agents-channels-http)
>
> Read the upstream reference for HTTP channels.

> [card] [Run an agent locally](https://github.com/photon-hq/langchain/tree/main/examples/text-agent)
>
> A complete agent you can text from your own machine.

> [card] [Deploy an agent](https://github.com/photon-hq/langchain/tree/main/examples/imessage-agent)
>
> The same agent as a Managed Agents project.
