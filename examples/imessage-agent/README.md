# imessage-agent

A Managed Agent you can text. Three files do the work:

- `agent.py` names the agent and its model.
- `channels/photon.py` connects it to Photon.
- `instructions.md` tells it to write like a person texting.

## Run it

```bash
cp .env.example .env    # fill in the values
uv sync
uv run mda deploy
```

`mda deploy` prints the Agent Server URL. Connect Photon to it and deploy once more:

```bash
uv run langchain-photon connect https://<agent-server-url>
uv run mda deploy
```

`connect` creates the Photon webhook and saves its signing secret to `.env`. Then text your Photon line.

To try the agent without Photon first, run `uv run mda chat`.
