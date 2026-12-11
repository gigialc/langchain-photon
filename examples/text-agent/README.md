# text-agent

A LangChain agent you can text, running on your own machine. Nothing is deployed: the program connects
out to Photon and answers each message as it arrives.

- `main.py` builds the agent and starts the listener.
- `instructions.md` tells it to write like a person texting.

## Run it

```bash
cp .env.example .env    # fill in the values
uv sync
uv run --env-file .env main.py
```

Wait for `Listening for messages`, then text your Photon number.

The agent remembers each conversation while the program runs. To keep memory across restarts, replace
`InMemorySaver` with a persistent LangGraph checkpointer.

To host the same agent on LangSmith instead, see [`../imessage-agent`](../imessage-agent).
