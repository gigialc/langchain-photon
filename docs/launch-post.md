# Launch post (draft, as @PhotonHQ)

> Draft written for Photon's review as part of an independent proposal. Photon has not published or approved it.


Modeled on LangChain's HTTP channels post (x.com/LangChain/status/2105342049700462829): what shipped in one
line, one concrete thing it does, one line you can picture, then a link. No emoji, no hashtags.

## Main post

```text
langchain-photon is live: give any @LangChain agent a phone number.

Run it on your laptop, or deploy it as a Managed Agents channel. iMessage, SMS, WhatsApp, and Telegram.

Text it a receipt, get it logged automatically.

Docs: photon.codes/docs/beta/integrations/langchain
```

274 characters as written; 252 as X counts it, since a link always counts as 23.

Attach: a 20 to 30 second screen recording. Left half, the editor with the agent and
the one `PhotonListener(agent).run()` line. Right half, an iPhone: a text goes out, the typing bubble appears, the answer lands.
End on the LangSmith trace of that run. LangChain's post led with a video, and the typing bubble is the
part people remember.

## Reply 1 (the code)

```text
The whole integration:

agent = create_agent("anthropic:claude-sonnet-5-5", checkpointer=InMemorySaver())
asyncio.run(PhotonListener(agent).run())

No server, no public URL. One thread per conversation, photos, read receipts, and typing indicators are handled for you.
```

## Reply 2 (credit and context)

```text
This started with @ndrezn's expense agent demo for the Managed Deep Agents 0.8 launch.

We turned that adapter into a package on the Photon 2.0 API: channels/photon.py is now one line, and the same agent runs anywhere with PhotonListener.

github.com/photon-hq/langchain
```

## Alternates for the main post

Shorter, closer to the LangChain original's rhythm:

```text
Managed Agents take requests over HTTP channels. Now they take them over iMessage.

langchain-photon gives a @LangChain agent a phone number in one file.

Text your agent, get an answer back.

More: photon.codes/docs/beta/integrations/langchain
```

Developer-first:

```text
pip install langchain-photon

PhotonListener(agent).run() and your @LangChain agent answers texts on iMessage, SMS, WhatsApp, and Telegram.

No server. No public URL. Deploys as a Managed Agents channel when you are ready.

photon.codes/docs/beta/integrations/langchain
```

## Integrations page card

Replaces the "Integration Under Exploration" card on photon.codes/integrations.

> **LangChain**
> Agent Messaging Layer
>
> `langchain-photon` gives any LangChain agent a phone number on iMessage, SMS, WhatsApp, and Telegram. It
> runs anywhere over Photon's event stream, and deploys as a channel for LangChain's Managed Agents with
> one file. Featured in LangChain's "HTTP Channels for Managed Deep Agents" post.
>
> Docs · GitHub · Post

## Before this goes out

The post says "live". These have to be true first:

- The package is on PyPI and the repository is public at the URL in the post.
- The docs page is published at the URL in the post.
- One run end to end against a real Photon line, on each platform the post names: once with
  `PhotonListener`, and once with a real Managed Agents deployment. The test suite covers the listener
  against a local event stream server, and the channel against Managed Agents' own request handler,
  both with a stand-in for the Photon API. Both have now run live on iMessage (2026-12-11): `PhotonListener`
  with text and a photo, and the channel on a LangSmith Plus deployment with text. SMS, WhatsApp and Telegram
  have not been tried.
