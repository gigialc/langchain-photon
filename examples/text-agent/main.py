"""A LangChain agent you can text, running on your own machine.

PhotonListener connects out to Photon, so there is nothing to deploy and no public URL to set up.

Run:  uv run --env-file .env main.py
Try:  text your Photon number "what can you do?", then send a photo.
"""

import asyncio
import logging
from pathlib import Path

from langchain.agents import create_agent
from langgraph.checkpoint.memory import InMemorySaver

from langchain_photon import PhotonListener

agent = create_agent(
    "anthropic:claude-sonnet-5-5",
    system_prompt=Path(__file__).with_name("instructions.md").read_text(),
    # The checkpointer is the agent's memory. Each conversation is its own thread.
    checkpointer=InMemorySaver(),
)


async def main() -> None:
    listener = PhotonListener(agent, error_message="Something went wrong on my side. Try again in a minute?")
    await listener.run(on_ready=lambda: print("Listening for messages. Press Ctrl+C to stop."))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("Stopped.")
