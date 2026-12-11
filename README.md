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

```bash
# 1. Create the agent project
uvx --from managed-deepagents mda init my-agent --model anthropic:claude-sonnet-5-5
cd my-agent
uv python pin 3.12

# 2. Add Photon
uv add "langchain-photon[mda] @ git+https://github.com/gigialc/langchain-photon" langchain-anthropic
uv run langchain-photon init
```

Put your keys in the project's `.env`:

```bash
LANGSMITH_API_KEY=...
ANTHROPIC_API_KEY=...
PHOTON_PROJECT_ID=pho_prj_...
PHOTON_API_KEY=pho_sk_...
```

```bash
# 3. Check the keys. This also prints the number to text.
uv run langchain-photon check

# 4. Deploy, connect Photon to the agent, and deploy once more
uv run mda deploy
uv run langchain-photon connect https://<agent-server-url>
uv run mda deploy
```

`<agent-server-url>` is on the line that starts with `Agent Server` in the output of `mda deploy`. It ends
in `.langgraph.app`. `connect` creates the Photon webhook and saves its signing secret to `.env`; the second
deploy hands that secret to the agent.

Text your Photon number. A complete project is in [`examples/imessage-agent`](examples/imessage-agent).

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
