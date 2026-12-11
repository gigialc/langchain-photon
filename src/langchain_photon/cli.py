"""``langchain-photon``: set up the Photon side of an agent from the terminal.

    langchain-photon check                 Is the project reachable, and which lines does it have?
    langchain-photon init                  Add channels/photon.py to a Managed Agents project.
    langchain-photon connect <agent-url>   Point a Photon webhook at the deployed agent and save its secret.

Each command reads ``PHOTON_PROJECT_ID`` and ``PHOTON_API_KEY`` from the environment, then from the
project's ``.env``. Secrets are written to ``.env`` and never printed.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path
from typing import Any

from langchain_photon.client import PhotonClient, PhotonConfigError, describe_error

__all__ = ["main"]

CHANNEL_FILE = '''"""The Photon channel: people text the agent, and it answers in the same conversation."""

from langchain_photon import photon_channel

channel = photon_channel()
'''

EVENTS_PATH = "/channels/photon/events"
SECRET_NAME = "PHOTON_WEBHOOK_SECRET"


def read_env(path: Path) -> dict[str, str]:
    """The ``NAME=value`` lines of a ``.env`` file. Quotes around a value are dropped."""
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for line in path.read_text().splitlines():
        name, separator, value = line.partition("=")
        if separator and name.strip() and not name.lstrip().startswith("#"):
            values[name.strip()] = value.strip().strip("\"'")
    return values


def write_env(path: Path, name: str, value: str) -> None:
    """Set one variable in a ``.env`` file, replacing its line or adding one. The file stays private."""
    lines = path.read_text().splitlines() if path.is_file() else []
    for index, line in enumerate(lines):
        if line.partition("=")[0].strip() == name:
            lines[index] = f"{name}={value}"
            break
    else:
        lines.append(f"{name}={value}")
    path.write_text("\n".join(lines) + "\n")
    path.chmod(0o600)


def events_url(agent_url: str) -> str:
    """The channel's endpoint on a deployment, from the URL ``mda deploy`` prints or the endpoint itself."""
    url = agent_url.strip().rstrip("/")
    if not url.startswith("https://"):
        raise ValueError("The agent URL must start with https://")
    return url if url.endswith(EVENTS_PATH) else url + EVENTS_PATH


def _client(project: Path) -> PhotonClient:
    env = read_env(project / ".env")
    return PhotonClient(
        os.getenv("PHOTON_PROJECT_ID") or env.get("PHOTON_PROJECT_ID"),
        api_key=os.getenv("PHOTON_API_KEY") or env.get("PHOTON_API_KEY"),
        base_url=os.getenv("PHOTON_API_URL") or env.get("PHOTON_API_URL"),
    )


async def check(project: Path) -> int:
    """Confirm the credentials work and list the project's lines."""
    client = _client(project)
    try:
        if client.project_id.startswith("pho_org_"):
            print("PHOTON_PROJECT_ID is an organization ID. Use the project ID, which starts with pho_prj_.")
            return 1
        page: dict[str, Any] = await client.request("list_users", query={"pageSize": 100})
        lines = sorted({str(user.get("platform")) for user in page.get("items", []) if user.get("kind") == "agent"})
        if not lines:
            print("The project is reachable but has no lines yet. Connect one in the Photon dashboard.")
            return 1
        print(f"Connected. Lines: {', '.join(lines)}.")
        return 0
    finally:
        await client.aclose()


def init(project: Path) -> int:
    """Add ``channels/photon.py`` to a Managed Agents project."""
    if not (project / "agent.py").is_file():
        print(f"{project} has no agent.py. Run this in a Managed Agents project (see `mda init`).")
        return 1
    target = project / "channels" / "photon.py"
    if target.exists():
        print(f"{target.relative_to(project)} already exists. Left as it is.")
    else:
        target.parent.mkdir(exist_ok=True)
        target.write_text(CHANNEL_FILE)
        print(f"Created {target.relative_to(project)}.")
    print("Next: `mda deploy`, then `langchain-photon connect <agent-url>` with the URL it prints.")
    return 0


async def connect(project: Path, agent_url: str, *, replace: bool) -> int:
    """Create the webhook destination for a deployed agent and save its signing secret to ``.env``."""
    url = events_url(agent_url)
    client = _client(project)
    try:
        existing = [d for d in await client.webhook_destinations() if d.get("url") == url]
        if existing and not replace:
            print(
                "Photon already sends events to this agent. Its signing secret cannot be read again.\n"
                f"If {SECRET_NAME} is lost, run this again with --replace to make a new destination."
            )
            return 1
        for destination in existing:
            await client.delete_webhook_destination(str(destination["destinationId"]))
        _, secret = await client.create_webhook_destination(url, name="LangSmith Managed Agent (langchain-photon)")
        write_env(project / ".env", SECRET_NAME, secret)
        print(f"Photon now sends message.received to {url}")
        print(f"Saved {SECRET_NAME} to .env. Run `mda deploy` again so the agent can verify deliveries.")
        return 0
    finally:
        await client.aclose()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="langchain-photon", description="Set up Photon for a LangChain agent.")
    parser.add_argument("--dir", type=Path, default=Path.cwd(), help="The agent project. Defaults to this directory.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check", help="Check the Photon credentials and list the project's lines.")
    commands.add_parser("init", help="Add channels/photon.py to a Managed Agents project.")
    connecting = commands.add_parser("connect", help="Point a Photon webhook at a deployed agent.")
    connecting.add_argument("agent_url", help="The Agent Server URL that `mda deploy` prints.")
    connecting.add_argument("--replace", action="store_true", help="Replace the destination that already exists.")
    args = parser.parse_args(argv)
    project: Path = args.dir.resolve()
    try:
        if args.command == "init":
            return init(project)
        if args.command == "check":
            return asyncio.run(check(project))
        return asyncio.run(connect(project, args.agent_url, replace=args.replace))
    except (PhotonConfigError, ValueError) as error:
        print(error)
        return 1
    except Exception as error:
        print(f"Photon refused the request. {describe_error(error)}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
