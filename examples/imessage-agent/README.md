# imessage-agent

A Managed Agent you can text. Three files do the work:

- `agent.py` names the agent and its model.
- `channels/photon.py` connects it to Photon.
- `instructions.md` tells it to write like a person texting.

## Run it

```bash
cp .env.example .env    # fill in the values
uv sync
uv run langchain-photon init
uv run mda deploy
uv run langchain-photon connect
```

`init` prepares the Photon webhook, and `connect` points it at the deployed agent and prints the number to
text.

To try the agent without Photon first, run `uv run mda chat`.
