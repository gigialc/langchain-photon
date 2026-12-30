# Photon for LangChain

Give a LangChain agent a phone number. People text it on iMessage, and it texts back.

```python
from langchain_photon import photon_channel

channel = photon_channel()
```

> [!NOTE]
>
> **Status: proposal.** An independent proposal for a [Photon](https://photon.codes) integration with
> [LangChain](https://docs.langchain.com). It is not an official Photon or LangChain package and is not on
> PyPI, so the commands below install it from this repository.

## Let your AI set it up

Paste this into Claude Code, Cursor, Codex or any coding agent. It does the whole setup and only stops to
ask you for keys.

```text
Set up a LangChain agent that I can text on iMessage, using langchain-photon:
https://github.com/gigialc/langchain-photon

Run every command yourself. Stop only where a step below says to ask me.

1. Ask me: run the agent on this computer (simplest, it answers while the program runs), or host it on
   LangSmith (it answers with my computer off, needs the LangSmith Plus plan)?

2. Keys. Never ask me to paste a key into this chat. Write the names below into the project's .env with
   empty values, tell me to fill them in, and wait until I say done.
     PHOTON_PROJECT_ID   starts with pho_prj_
     PHOTON_API_KEY
     ANTHROPIC_API_KEY
     LANGSMITH_API_KEY   hosted only
   If I have no Photon project yet, give me these two links, each on its own line:
     Create a project and API key:
     https://photon.codes/docs/beta/get-started/project
     Connect iMessage:
     https://photon.codes/docs/beta/get-started/imessage

3a. On this computer:
     uv init text-agent && cd text-agent
     uv add "langchain-photon @ git+https://github.com/gigialc/langchain-photon" langchain langchain-anthropic
   Write main.py from "Option A" in the repository's README. After step 2, run
   `uv run langchain-photon check`, which must print the number to text. Then start
   `uv run --env-file .env main.py` in the background and leave it running.

3b. Hosted on LangSmith:
     uvx --from managed-deepagents mda init my-agent --model anthropic:claude-sonnet-5-5
     cd my-agent
     uv add "langchain-photon[mda] @ git+https://github.com/gigialc/langchain-photon" langchain-anthropic
   After step 2, run these in order:
     uv run langchain-photon init      must end with "Next: `mda deploy`". If it fails, fix that first.
     uv run mda deploy                 ask me before this one: it creates a hosted deployment.
     uv run langchain-photon connect   prints the number to text.

4. Tell me the number and ask me to text it. If no answer comes, read the errors
   (3a: the program's output, 3b: `uv run mda logs --no-follow --level error`) and fix them.
   "channel verification failed" means the agent was deployed before `langchain-photon init` saved
   PHOTON_WEBHOOK_SECRET to .env: run `uv run mda deploy` again.
```

Or do it by hand:

## Before you start

You need three things. Each is set up once, on its website:

1. **A Photon project with a line.** [Create a project and API key](https://photon.codes/docs/beta/get-started/project),
   then [connect iMessage](https://photon.codes/docs/beta/get-started/imessage). The line's number is the
   number people text.
2. **A model key**, such as `ANTHROPIC_API_KEY`.
3. **A LangSmith API key**, only if LangSmith will host the agent (option B). Hosting needs the Plus plan.

Everything after that is the command line.

## Option A: run it on your laptop

No deployment and no public URL. The agent answers while the program runs.

```bash
pip install "langchain-photon @ git+https://github.com/gigialc/langchain-photon" langchain langchain-anthropic
export PHOTON_PROJECT_ID=pho_prj_...
export PHOTON_API_KEY=pho_sk_...
export ANTHROPIC_API_KEY=sk-ant-...
```

```python
import asyncio

from langchain.agents import create_agent
from langchain_photon import PhotonListener
from langgraph.checkpoint.memory import InMemorySaver

agent = create_agent("anthropic:claude-sonnet-5-5", checkpointer=InMemorySaver())
asyncio.run(PhotonListener(agent).run())
```

Run the file and text your Photon number. A complete project is in [`examples/text-agent`](examples/text-agent).

## Option B: host it on LangSmith

LangSmith runs the agent for you as a [Managed Agent](https://docs.langchain.com/langsmith/python/managed-agents-overview),
so it answers with your laptop closed.

**1. Create the agent and install the package**

```bash
uvx --from managed-deepagents mda init my-agent --model anthropic:claude-sonnet-5-5
cd my-agent
uv add "langchain-photon[mda] @ git+https://github.com/gigialc/langchain-photon" langchain-anthropic
```

**2. Put your keys in the project's `.env`**

```bash
LANGSMITH_API_KEY=...
ANTHROPIC_API_KEY=...
PHOTON_PROJECT_ID=pho_prj_...
PHOTON_API_KEY=pho_sk_...
```

**3. Add Photon, deploy, connect**

```bash
uv run langchain-photon init
uv run mda deploy
uv run langchain-photon connect
```

- `init` adds the channel file and prepares the Photon webhook.
- `mda deploy` puts the agent on LangSmith.
- `connect` points the webhook at the agent, switches it on, and prints the number to text.

Text that number. A complete project is in [`examples/imessage-agent`](examples/imessage-agent).

## What you get

- **It feels like texting.** The agent marks your message read and shows the typing bubble while it works.
- **It remembers.** One conversation is one thread.
- **Photos work.** A picture you send reaches the model as an image.
- **Signed webhooks.** The hosted agent rejects any request Photon did not sign.
- **Tools to send, too.** `PhotonToolkit().get_tools()` lets any LangChain agent send a text or read a
  conversation.

Options, environment variables and limits are in the [reference](docs/reference.md).

## What has run live

Checked on 2026-12-11 against a Photon 2.0 project with a shared iMessage line:

| Path | Result |
| - | - |
| Option A, `PhotonListener` on a laptop | Answered text and a photo. |
| Option B, `photon_channel()` on LangSmith Plus | Answered text through a signed webhook. |
| SMS, WhatsApp, Telegram | Not tried. |
| `PhotonToolkit` | Unit tests only. |

## More

- [Reference](docs/reference.md): every option, the environment variables, the limits.
- [Proposed Photon docs page](docs/langchain.md), [launch post](docs/launch-post.md) and
  [blog post](docs/blog-post.md): drafts for Photon's review.
- [Questions for Photon](docs/questions-for-photon.md): what would make setup a single command.

## Development

```bash
uv sync
uv run pytest
uv run ruff check . && uv run pyright
```

## License

Apache-2.0
