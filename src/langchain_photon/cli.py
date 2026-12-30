"""``langchain-photon``: set up the Photon side of a Managed Agent from the terminal.

    langchain-photon init       Add channels/photon.py and prepare the Photon webhook. Run before `mda deploy`.
    langchain-photon connect    Point the webhook at the deployed agent and switch it on. Run after `mda deploy`.
    langchain-photon check      Is the project reachable, and which number do people text?

Each command reads its keys from the environment, then from the project's ``.env``. Secrets are written to
``.env`` and never printed.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import re
import sys
from pathlib import Path
from typing import Any

import httpx

from langchain_photon.client import PhotonClient, PhotonConfigError, describe_error

__all__ = ["main"]

CHANNEL_FILE = '''"""The Photon channel: people text the agent, and it answers in the same conversation."""

from langchain_photon import photon_channel

channel = photon_channel()
'''

EVENTS_PATH = "/channels/photon/events"
SECRET_NAME = "PHOTON_WEBHOOK_SECRET"
PENDING_URL = "https://pending.invalid" + EVENTS_PATH
"""Where a prepared webhook points until the agent has an address. It is switched off, so nothing is sent."""
LANGSMITH_HOST_API = "https://api.host.langchain.com"
MDA_PYTHON = (3, 12)
"""The oldest Python `mda deploy` builds on. `mda init` leaves a project on whatever uv picks, often older."""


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
    if url.split("/")[2].endswith("smith.langchain.com"):
        raise ValueError(
            "That is the LangSmith dashboard link. Use the Agent Server URL that `mda deploy` prints, "
            "on the line that starts with `Agent Server`."
        )
    return url if url.endswith(EVENTS_PATH) else url + EVENTS_PATH


def _client(project: Path) -> PhotonClient:
    env = read_env(project / ".env")
    return PhotonClient(
        os.getenv("PHOTON_PROJECT_ID") or env.get("PHOTON_PROJECT_ID"),
        api_key=os.getenv("PHOTON_API_KEY") or env.get("PHOTON_API_KEY"),
        base_url=os.getenv("PHOTON_API_URL") or env.get("PHOTON_API_URL"),
    )


async def _lines(client: PhotonClient) -> list[tuple[str, str]]:
    """The project's lines as (platform, handle), such as ("imessage", "+14155550100")."""
    page: dict[str, Any] = await client.request("list_users", query={"pageSize": 100})
    agents = [user for user in page.get("items", []) if user.get("kind") == "agent"]
    return sorted({(str(user.get("platform")), str(user.get("handle") or "")) for user in agents})


def _where_to_text(lines: list[tuple[str, str]]) -> str:
    reachable = [f"{handle} ({platform})" for platform, handle in lines if handle]
    return f"Text {' or '.join(reachable)} to reach your agent." if reachable else ""


async def check(project: Path) -> int:
    """Confirm the credentials work and list the project's lines."""
    client = _client(project)
    try:
        if client.project_id.startswith("pho_org_"):
            print("PHOTON_PROJECT_ID is an organization ID. Use the project ID, which starts with pho_prj_.")
            return 1
        lines = await _lines(client)
        if not lines:
            print("The project is reachable but has no lines yet. Connect one in the Photon dashboard.")
            return 1
        print(f"Connected. Lines: {', '.join(sorted({platform for platform, _ in lines}))}.")
        if where := _where_to_text(lines):
            print(where)
        return 0
    finally:
        await client.aclose()


def agent_name(project: Path) -> str:
    """The agent's name from ``agent.py``, which is also the name of its deployment."""
    source = (project / "agent.py").read_text() if (project / "agent.py").is_file() else ""
    found = re.search(r"""name\s*=\s*["']([^"']+)["']""", source)
    return found.group(1) if found else project.name


def _destination_id(destination: dict[str, Any]) -> str:
    """A webhook destination's ID. Photon has named the field both ``id`` and ``destinationId``."""
    return str(destination.get("id") or destination["destinationId"])


def _webhook_name(project: Path) -> str:
    return f"langchain-photon: {agent_name(project)}"


async def find_agent_url(project: Path) -> str:
    """The deployed agent's address, looked up in LangSmith by the agent's name."""
    env = read_env(project / ".env")
    key = os.getenv("LANGSMITH_API_KEY") or env.get("LANGSMITH_API_KEY")
    if not key:
        raise ValueError("Pass the Agent Server URL that `mda deploy` prints, or set LANGSMITH_API_KEY.")
    host = os.getenv("LANGSMITH_HOST_API_URL") or env.get("LANGSMITH_HOST_API_URL") or LANGSMITH_HOST_API
    async with httpx.AsyncClient(timeout=30) as http:
        response = await http.get(f"{host}/v2/deployments", headers={"X-Api-Key": key})
    deployments = response.json().get("resources", []) if response.status_code == 200 else []
    name = agent_name(project)
    urls = [d.get("url") for d in deployments if d.get("name") == name and d.get("url")]
    if len(urls) != 1:
        raise ValueError(
            f"Could not find a deployed agent named {name!r} in LangSmith. Run `mda deploy` first, "
            "or pass the Agent Server URL it prints."
        )
    return str(urls[0])


async def init(project: Path) -> int:
    """Add ``channels/photon.py`` and prepare the Photon webhook, so one ``mda deploy`` is enough."""
    if not (project / "agent.py").is_file():
        print(f"{project} has no agent.py. Run this in a Managed Agents project (see `mda init`).")
        return 1
    pin = project / ".python-version"
    if sys.version_info < MDA_PYTHON and not pin.exists():
        pin.write_text(".".join(map(str, MDA_PYTHON)) + "\n")
        print(f"Pinned Python {pin.read_text().strip()}, which `mda deploy` needs.")
    target = project / "channels" / "photon.py"
    if target.exists():
        print(f"{target.relative_to(project)} already exists. Left as it is.")
    else:
        target.parent.mkdir(exist_ok=True)
        target.write_text(CHANNEL_FILE)
        print(f"Created {target.relative_to(project)}.")
    try:
        client = _client(project)
    except PhotonConfigError:
        print("Add PHOTON_PROJECT_ID and PHOTON_API_KEY to .env, then run `langchain-photon init` again.")
        return 1
    try:
        if client.project_id.startswith("pho_org_"):
            print("PHOTON_PROJECT_ID is an organization ID. Use the project ID, which starts with pho_prj_.")
            return 1
        name = _webhook_name(project)
        mine = [d for d in await client.webhook_destinations() if d.get("name") == name]
        if mine and read_env(project / ".env").get(SECRET_NAME):
            print("The Photon webhook is already prepared.")
        else:
            for destination in mine:
                await client.delete_webhook_destination(_destination_id(destination))
            _, secret = await client.create_webhook_destination(PENDING_URL, name=name, enabled=False)
            write_env(project / ".env", SECRET_NAME, secret)
            print(f"Prepared the Photon webhook and saved {SECRET_NAME} to .env.")
        print("Next: `mda deploy`, then `langchain-photon connect`.")
        return 0
    finally:
        await client.aclose()


async def connect(project: Path, agent_url: str | None) -> int:
    """Point the Photon webhook at the deployed agent and switch it on."""
    url = events_url(agent_url or await find_agent_url(project))
    client = _client(project)
    try:
        name = _webhook_name(project)
        mine = [d for d in await client.webhook_destinations() if d.get("name") == name]
        if mine and read_env(project / ".env").get(SECRET_NAME):
            await client.update_webhook_destination(_destination_id(mine[0]), url=url, enabled=True)
            print(f"Photon now sends texts to {url}")
        else:
            for destination in mine:
                await client.delete_webhook_destination(_destination_id(destination))
            _, secret = await client.create_webhook_destination(url, name=name)
            write_env(project / ".env", SECRET_NAME, secret)
            print(f"Photon now sends texts to {url}")
            print(f"Saved {SECRET_NAME} to .env. Run `mda deploy` again so the agent can verify deliveries.")
        if where := _where_to_text(await _lines(client)):
            print(where)
        return 0
    finally:
        await client.aclose()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="langchain-photon", description="Set up Photon for a LangChain agent.")
    parser.add_argument("--dir", type=Path, default=Path.cwd(), help="The agent project. Defaults to this directory.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("init", help="Add channels/photon.py and prepare the Photon webhook. Run before `mda deploy`.")
    connecting = commands.add_parser("connect", help="Point the webhook at the deployed agent. Run after `mda deploy`.")
    connecting.add_argument("agent_url", nargs="?", help="The Agent Server URL. Looked up in LangSmith when omitted.")
    commands.add_parser("check", help="Check the Photon keys and print the number to text.")
    args = parser.parse_args(argv)
    project: Path = args.dir.resolve()
    try:
        if args.command == "init":
            return asyncio.run(init(project))
        if args.command == "check":
            return asyncio.run(check(project))
        return asyncio.run(connect(project, args.agent_url))
    except (PhotonConfigError, ValueError) as error:
        print(error)
        return 1
    except Exception as error:
        print(f"Photon refused the request. {describe_error(error)}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
