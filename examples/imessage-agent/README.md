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

`mda deploy` prints the deployment URL. In the Photon dashboard, add a webhook destination for
`message.received` that points to:

```text
https://<deployment-url>/channels/photon/events
```

Copy the signing secret into `.env` as `PHOTON_WEBHOOK_SECRET`, run `uv run mda deploy` again, and text your
Photon line.

To try the agent without Photon first, run `uv run mda chat`.
