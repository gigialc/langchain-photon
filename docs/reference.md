# Reference

Everything the [README](../README.md) leaves out: what each part does, every option, the environment
variables and the limits.

## `PhotonListener`

### What it does for you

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

## `photon_channel()`

### What it does for you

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

## `PhotonToolkit`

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

## Findings from the live runs

Three things the live runs turned up, all handled in this package:

- **Photon's Python client changes request models between minor releases.** A fresh install picked 0.12 and
  `send_message` failed validation, so the dependency is pinned to the tested minor.
- **Read receipts and typing moved.** A read receipt is now `POST /spaces/{spaceId}/read`, and typing is a
  message with content `{"type": "typing"}`. The package calls both directly.
- **`mda deploy` fails on Python 3.11**, although `managed-deepagents` 0.10 declares it. `langchain-photon init`
  pins 3.12 when the project is on an older Python and has no pin.
