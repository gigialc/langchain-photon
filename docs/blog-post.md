# Blog post (draft, for photon.codes/blog)

> Draft written for Photon's review as part of an independent proposal. Photon has not published or approved it.


Modeled on Photon's Mastra and NanoClaw posts: a TLDR, why it matters, the code, what you get, how to try it.

---

# Give Your LangChain Agent a Phone Number, Using Photon

**TLDR:** `langchain-photon` connects any LangChain agent to iMessage, SMS, WhatsApp and Telegram. Run it on
your laptop with one line, or deploy it as a channel for LangSmith Managed Agents. No server, no public URL,
no webhook code.

## Agents should be where people already are

Most LangChain agents live in a chat box on a web page. The people they are built for live in their
messages. A phone number is the one interface nobody has to learn.

LangChain made this possible when Managed Agents gained
[HTTP channels](https://x.com/LangChain/status/2105342049700462829) and shipped with an expense agent you
could text over Photon. That demo used a hand-written adapter. Today it is a package.

## One line to receive

```python
import asyncio

from langchain.agents import create_agent
from langchain_photon import PhotonListener
from langgraph.checkpoint.memory import InMemorySaver

agent = create_agent("anthropic:claude-sonnet-5-5", checkpointer=InMemorySaver())

asyncio.run(PhotonListener(agent).run())
```

`PhotonListener` connects out to Photon's event stream, so it runs anywhere Python runs. Text your Photon
number and the agent answers in the same conversation.

## One file to deploy

When you want LangSmith to host the agent, the same integration is a Managed Agents channel:

```python
# channels/photon.py
from langchain_photon import photon_channel

channel = photon_channel()
```

`mda deploy`, then `langchain-photon connect <url>` to create the Photon webhook and store its signing
secret, and the agent keeps answering after you close your laptop. Every run is traced in LangSmith.

## What you get

- **A conversation is a thread.** Each Photon conversation maps to one LangGraph thread, so the agent
  remembers it.
- **It reads like texting.** Messages are marked read, a typing bubble shows while the agent works, and
  three quick texts get one answer instead of three.
- **Photos work.** An image reaches the model as an image, iPhone HEIC included.
- **Signed and deduplicated.** The channel verifies every webhook and answers a redelivered event once.
- **Tools for sending.** `PhotonToolkit` lets any agent start a conversation, with an allowlist or human
  approval for who it can reach.

## Try it

```bash
pip install langchain-photon
```

Create a project at [app.beta.photon.codes](https://app.beta.photon.codes), connect iMessage, and follow the
[LangChain guide](https://photon.codes/docs/beta/integrations/langchain). The source and examples are at
[github.com/photon-hq/langchain](https://github.com/photon-hq/langchain).

---

Before this is published: the package has to be on PyPI and the two URLs above have to exist.
