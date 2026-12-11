# Photon for LangChain

Give a LangChain agent a phone number.

`langchain-photon` connects [LangChain](https://docs.langchain.com) agents to the people who message your
[Photon](https://photon.codes) lines over iMessage, SMS, WhatsApp, WhatsApp Business and Telegram.

```python
agent = create_agent("anthropic:claude-sonnet-5-5", checkpointer=InMemorySaver())
asyncio.run(PhotonListener(agent).run())
```

> [!NOTE]
>
> **Status: proposal.** This is an independent proposal for a Photon integration with LangChain. It is not an
> official Photon or LangChain package, and the launch material in [`docs/`](docs) is a draft written for
> Photon's review. The package is not on PyPI yet. Until it is, install it from this repository:
> `pip install "langchain-photon @ git+https://github.com/gigialc/langchain-photon"`. Both ways of receiving
> have answered real messages on iMessage, see [What has run live](#what-has-run-live).

It has three parts. Use any of them on its own.

| Part | What it does | Needs |
| - | - | - |
| `PhotonListener` | People text any LangChain agent (`create_agent`, LangGraph, Deep Agents) and it texts back. Runs wherever Python runs, a laptop included. | Nothing else. No public URL. |
| `photon_channel()` | The same, as a channel for [Managed Agents](https://docs.langchain.com/langsmith/python/managed-agents-overview). One file, no server of your own. | A LangSmith deployment |
| `PhotonToolkit` | LangChain tools for an agent to send a message or read a conversation. | Nothing else |

This package targets Photon 2.0 (`photonhq-api`, `api.photon.codes`). It is tested against `langchain` 1.5,
`langgraph` 1.2 and `managed-deepagents` 0.10.

## Text any LangChain agent

`PhotonListener` connects out to Photon's [event stream](https://photon.codes/docs/beta/message-delivery/websocket)
and answers each message with your agent. There is nothing to deploy.

**1. Install**

```bash
pip install "langchain-photon @ git+https://github.com/gigialc/langchain-photon" langchain langchain-anthropic
```

**2. Add your Photon credentials**

[Create a Photon project and API key](https://photon.codes/docs/beta/get-started/project), connect
[iMessage](https://photon.codes/docs/beta/get-started/imessage) or another channel, and export the
project's values:

```bash
export PHOTON_PROJECT_ID=pho_prj_...
export PHOTON_API_KEY=pho_sk_...   # needs project:read and project:write
```

**3. Run the agent**

```python
import asyncio

from langchain.agents import create_agent
from langchain_photon import PhotonListener
from langgraph.checkpoint.memory import InMemorySaver

agent = create_agent(
    "anthropic:claude-sonnet-5-5",
    system_prompt="You answer text messages. Keep replies short.",
    checkpointer=InMemorySaver(),  # the agent's memory, one thread per conversation
)

asyncio.run(PhotonListener(agent).run())
```

**4. Text your agent**

Send a message to your Photon line. The agent marks it read, shows a typing bubble while it works, and
answers in the same conversation.

A complete project is in [`examples/text-agent`](examples/text-agent).

### What the listener does for you

| | |
| - | - |
| **One thread per conversation** | Each Photon space is one LangGraph `thread_id`. With a checkpointer, the agent remembers the conversation. |
| **Bursts become one run** | People send three short texts instead of one long one, and iMessage sends a photo and its caption as two messages. Messages that arrive close together are answered once, together. |
| **In order, side by side** | One conversation is answered in order. Different conversations do not wait for each other. |
| **Photos** | An inbound image reaches the model as an image. With the `heic` extra, iPhone HEIC photos are converted to JPEG first. |
| **Reconnects** | A dropped connection resubscribes from where it stopped, and a redelivered event is answered once. |
| **Skips what nobody wrote** | Read receipts, typing updates, reactions and the agent's own messages never start a run. |

| Option | Default | Purpose |
| - | - | - |
| `client` | from the environment | A `PhotonClient`. Share it with `PhotonToolkit`. |
| `platforms` | all except email | The platforms to answer. |
| `allow_groups` | `False` | Answer in group conversations. |
| `accept` | none | Called with each `PhotonMessage`; return `False` to ignore it. May be async. |
| `context` | none | Called with each accepted `PhotonMessage`; return text the model should know for this turn, such as who the sender is. The sender does not see it. May be async. |
| `mark_read`, `typing_indicator` | `True` | Read receipts and the typing bubble. Both are best effort. |
| `error_message` | a short apology | The text to send when a run fails. `None` sends nothing. |
| `max_image_bytes` | 20 MB | The largest inbound image shown to the model. |
| `quiet_seconds` | `1.0` | How long to wait for a follow-up message before answering. |

The agent is called with `{"messages": [...]}` and the conversation's `thread_id`. The Photon space,
platform, sender and message IDs are in the run's `metadata`. A run that pauses for human approval sends
nothing.

`listener.stop()` stops receiving; `run()` returns once the answers already being written are sent.

## Deploy it as a Managed Agent

A Managed Agent is a directory of files that LangSmith runs for you. A
[channel](https://docs.langchain.com/langsmith/python/managed-agents-channels) makes it reachable from a
messaging service. Slack is built in. This package adds Photon.

**1. Install**

In your agent project:

```bash
uv add "langchain-photon[mda] @ git+https://github.com/gigialc/langchain-photon"
```

Use Python 3.12 or later for the agent project. `managed-deepagents` 0.10 declares 3.11, but `mda deploy` fails
there with a pydantic `TypedDict` error.

**2. Add the channel**

```bash
uv run langchain-photon init
```

This writes `channels/photon.py`, which is the whole integration:

```python
from langchain_photon import photon_channel

channel = photon_channel()
```

The file name is the channel name, so the agent now accepts Photon events at `/channels/photon/events`.

**3. Add your Photon credentials**

[Create a Photon project and API key](https://photon.codes/docs/beta/get-started/project), connect
[iMessage](https://photon.codes/docs/beta/get-started/imessage) or another channel, and put the project's
values in the agent's `.env`. `mda deploy` forwards them as deployment secrets.

```bash
PHOTON_PROJECT_ID=pho_prj_...
PHOTON_API_KEY=pho_sk_...        # needs project:read and project:write
```

`uv run langchain-photon check` confirms they work, lists the project's lines, and prints the number to text.

**4. Deploy, then connect Photon**

```bash
uv run mda deploy
uv run langchain-photon connect https://<agent-server-url>
uv run mda deploy
```

`connect` creates the Photon webhook for `message.received`, pointed at the agent, and saves its signing
secret to `.env` as `PHOTON_WEBHOOK_SECRET` without printing it. The second deploy gives the agent that
secret. To do this by hand instead, add the destination in the Photon dashboard under
[Webhooks](https://app.beta.photon.codes/project/webhooks) with the URL
`https://<agent-server-url>/channels/photon/events`.

**5. Text your agent**

Send a message to your Photon line. The agent reads it, shows a typing bubble while it works, and answers in
the same conversation. Every run is traced in LangSmith.

A complete project is in [`examples/imessage-agent`](examples/imessage-agent).

### What the channel does for you

| | |
| - | - |
| **Verifies every request** | Checks Photon's [Standard Webhooks](https://photon.codes/docs/beta/message-delivery/webhook) signature against the raw body and rejects anything older than five minutes. An HTTP channel has no other authentication, so this check is the only thing between the internet and an agent run. |
| **One thread per conversation** | Each Photon space maps to one durable agent thread. The agent remembers the conversation. |
| **One identity per person** | The sender's Photon user ID is the caller. Managed Agents scopes [identity](https://docs.langchain.com/langsmith/python/managed-agents-identity) and user memory to it. |
| **Photos** | An inbound image reaches the model as an image. With the `heic` extra, iPhone HEIC photos are converted to JPEG first. Other files arrive as a note with their attachment ID. |
| **No double replies** | Photon can deliver an event twice. The event ID is the delivery key, and each reply carries an idempotency key, so a redelivery or a retried send answers once. |
| **Follow-up messages steer the run** | People send three short texts instead of one long one. A message that arrives while the agent is working joins the active run at its next model call. |
| **Feels like texting** | Marks the message read and shows the typing bubble. Both are best effort: a shared line may not support them, and the run continues either way. |
| **Skips what nobody wrote** | Read receipts, typing updates, reactions and the agent's own messages never start a run. |

### Options

```python
channel = photon_channel(
    platforms=["imessage", "sms"],  # default: every messaging platform except email
    allow_groups=False,  # default: answer direct messages only
    accept=lambda message: message.sender_handle in TEAM_NUMBERS,
    mark_read=True,
    typing_indicator=True,
    error_message="Something went wrong on my side. Try again in a minute?",
)
```

| Option | Default | Purpose |
| - | - | - |
| `client` | from the environment | A `PhotonClient`. Share it with `PhotonToolkit`. |
| `webhook_secret` | `PHOTON_WEBHOOK_SECRET` | The webhook destination's signing secret. |
| `platforms` | all except email | The platforms to answer. Email is opt-in because every email sender reports as a person, autoresponders included. |
| `allow_groups` | `False` | Answer in group conversations. |
| `accept` | none | Called with each `PhotonMessage`; return `False` to ignore it. May be async. |
| `context` | none | Called with each accepted `PhotonMessage`; return text the model should know for this turn, such as who the sender is. The sender does not see it. May be async. |
| `mark_read`, `typing_indicator` | `True` | Read receipts and the typing bubble. |
| `error_message` | Managed Agents' default | The text to send when a run fails. |
| `max_image_bytes` | 20 MB | The largest inbound image shown to the model. |
| `multitask_strategy` | `"enqueue"` | What a new message does while its thread already runs. |

Tools and middleware can read the inbound Photon event from
[`runtime.thread.origin.channel.raw_event`](https://docs.langchain.com/langsmith/python/managed-agents-runtime#channel).

### Responses

Managed Agents answers Photon directly, so the statuses line up with Photon's
[retry rules](https://photon.codes/docs/beta/message-delivery/webhook#retries-and-ordering):

| Status | Meaning | Photon |
| - | - | - |
| `202` | The run was accepted, or the event was ignored. | Done. |
| `401` | The signature did not verify. | Stops. No retry. |
| `400` | The event is malformed, for another project, or an API version this package does not read. | Stops. No retry. |
| `500` | `PHOTON_WEBHOOK_SECRET` is missing or not a `whsec_` secret. | Retries, so nothing is lost while you fix it. |

## Send from any LangChain agent

`PhotonToolkit` works anywhere LangChain tools do.

```bash
pip install "langchain-photon @ git+https://github.com/gigialc/langchain-photon"
```

```python
from langchain.agents import create_agent
from langchain_photon import PhotonToolkit

agent = create_agent(
    model="anthropic:claude-sonnet-5-5",
    tools=PhotonToolkit().get_tools(),
)
await agent.ainvoke({"messages": [{"role": "user", "content": "Text +14155550100: your table is ready."}]})
```

| Tool | What it does |
| - | - |
| `photon_send_message` | Sends a text to a phone number or email address, opening the conversation if needed. |
| `photon_list_messages` | Reads the newest messages in a conversation. |

An agent that can text anyone should not take instructions from just anyone. If the agent also reads
untrusted text, limit who it can reach, or approve each send:

```python
PhotonToolkit(allowed_recipients=["+14155550100"])
```

```python
from langchain.agents.middleware import HumanInTheLoopMiddleware

agent = create_agent(
    model="anthropic:claude-sonnet-5-5",
    tools=PhotonToolkit().get_tools(),
    middleware=[HumanInTheLoopMiddleware(interrupt_on={"photon_send_message": True})],
)
```

In a Managed Agent, pass the tools in `define_deep_agent(tools=...)` and set
`interrupt_on={"photon_send_message": True}` there.

## Configuration

| Environment variable | Required | Purpose |
| - | - | - |
| `PHOTON_PROJECT_ID` | Yes | Your project ID (`pho_prj_...`). |
| `PHOTON_API_KEY` | Yes | A project API key (`pho_sk_...`) with `project:read` and `project:write`. |
| `PHOTON_WEBHOOK_SECRET` | Channel only | The webhook destination's signing secret (`whsec_...`). |
| `PHOTON_AGENT_USER_ID` | No | The agent user (`pho_usr_...`) that `photon_send_message` sends as. Needed only when the project has more than one line on a platform. Replies always come from the line that was texted. |
| `PHOTON_API_URL` | No | The API origin. Defaults to `https://api.photon.codes`. |

Every setting can also be passed in code: `PhotonClient(project_id=..., api_key=...)`.

## Limits

- **Photon 2.0 is a preview.** iMessage there supports text, attachments, replies, read receipts and typing
  indicators. Tapbacks, polls and message effects are on Photon 1.0 (Spectrum) only for now.
- **A shared iMessage line cannot start a conversation.** The person texts first. `photon_send_message` to
  someone who has not written returns Photon's error to the model.
- **Replies are complete messages.** iMessage has no token streaming, so the answer arrives when the run ends.
- **The listener does not catch up after a restart.** It keeps its place in the stream while it runs.
  Messages that arrive while the program is stopped are not answered.
- **Run one listener per project.** Two listeners on the same project both answer.
- **With the channel, attachments are read while Photon waits.** Images are downloaded inside the webhook request, which Photon
  holds open for 20 seconds. Large images on a slow connection can exceed that.
- **Threads do not reset.** One conversation is one thread, so context grows with it. Add
  [summarization middleware](https://docs.langchain.com/langsmith/python/managed-agents-middleware) for
  long-lived conversations.

## What has run live

Checked on 2026-12-11 against a Photon 2.0 project with a shared iMessage line:

| Path | Result |
| - | - |
| `PhotonListener` on a laptop | Answered text and a photo. Read receipt and typing bubble accepted by Photon. |
| `photon_channel()` on a LangSmith Plus deployment | Answered text through a signed webhook. An unsigned request gets `401`. |
| SMS, WhatsApp, WhatsApp Business, Telegram | Not tried. The code path is the same; only the fixtures are iMessage-shaped. |
| `PhotonToolkit` | Unit tests only. |

Three things the live runs turned up, all handled in this package:

- **Photon's Python client changes request models between minor releases.** A fresh install picked 0.12 and
  `send_message` failed validation, so the dependency is pinned to the tested minor.
- **Read receipts and typing moved.** A read receipt is now `POST /spaces/{spaceId}/read`, and typing is a
  message with content `{"type": "typing"}`. The package calls both directly.
- **`mda deploy` fails on Python 3.11**, although `managed-deepagents` 0.10 declares it. Use 3.12 or later.

## Open questions

Two things need an answer from Photon before the setup can match the eve wizard: which credential can set
up a project's lines, and where the credentials should live on LangSmith. See
[`docs/questions-for-photon.md`](docs/questions-for-photon.md).

## Development

```bash
uv sync
uv run pytest
uv run ruff check . && uv run pyright
```

The tests run the channel's callbacks with the request and input types Managed Agents passes them, sign
deliveries the way Photon does, run the listener against a local Socket.IO server that speaks Photon's event
stream protocol, and answer Photon API calls with a local stand-in. They do not send real messages.

## License

Apache-2.0
