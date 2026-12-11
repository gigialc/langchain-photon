# Questions for Photon

Things this integration cannot settle on its own. Each one names what was tried and what the answer would
change.

## 1. Which credential can set up a project's lines?

**Question:** Is there a credential a setup command can use to create a Photon project and register a phone
number, the way `eve add channel/photon-imessage` does?

**What was tried:** A project API key with `project:read` and `project:write` can create the webhook
destination, so `langchain-photon connect` does that. The same key gets `403 FORBIDDEN` on every route under
`/platforms/` (WhatsApp assignments, SMS numbers, Telegram bots). The API spec lists those routes under a
separate `platforms:write` permission.

**What the answer changes:** With such a credential, `langchain-photon init` could go from an empty
directory to a working line in one command, which is the remaining gap against the eve setup wizard. Without
one, the first step stays in the dashboard, and the docs should say so.

## 2. Where should the credentials live on LangSmith?

**Question:** Would Photon and LangChain want a LangSmith-side home for the Photon credentials, comparable to
Vercel Connect for eve?

**What was tried:** `mda deploy` forwards the values in `.env` as deployment secrets, so the project ID, API
key and signing secret sit in the developer's `.env` file. Managed Agents has workspace connections
(`mda connections`), which this package does not use yet.

**What the answer changes:** A connection would keep secrets out of project files and let LangSmith verify
deliveries without a signing secret in the environment. It needs LangChain's cooperation, so it is
partnership work rather than a change to this package.
