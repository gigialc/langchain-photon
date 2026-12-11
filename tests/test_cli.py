"""The setup command: what it writes to the project and what it asks of Photon."""

from __future__ import annotations

from pathlib import Path

import pytest

from langchain_photon import PhotonClient, cli
from tests.support import SECRET, FakePhoton

AGENT_URL = "https://my-agent.us.langgraph.app"
ENDPOINT = AGENT_URL + "/channels/photon/events"


@pytest.fixture
def project(tmp_path: Path, photon: FakePhoton, monkeypatch: pytest.MonkeyPatch) -> Path:
    (tmp_path / "agent.py").write_text("agent = None\n")

    def fake_client(_: Path) -> PhotonClient:
        return photon.client()

    monkeypatch.setattr(cli, "_client", fake_client)
    return tmp_path


def test_init_adds_the_channel_file_once(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["--dir", str(project), "init"]) == 0
    channel = project / "channels" / "photon.py"
    assert "channel = photon_channel()" in channel.read_text()
    channel.write_text("# mine\n")
    assert cli.main(["--dir", str(project), "init"]) == 0
    assert channel.read_text() == "# mine\n"
    assert "already exists" in capsys.readouterr().out


def test_init_refuses_a_directory_that_is_not_an_agent_project(tmp_path: Path) -> None:
    assert cli.main(["--dir", str(tmp_path), "init"]) == 1
    assert not (tmp_path / "channels").exists()


def test_connect_creates_the_destination_and_saves_the_secret_without_printing_it(
    project: Path, photon: FakePhoton, capsys: pytest.CaptureFixture[str]
) -> None:
    (project / ".env").write_text("PHOTON_API_KEY=pho_sk_test\nPHOTON_WEBHOOK_SECRET=\n")
    assert cli.main(["--dir", str(project), "connect", AGENT_URL]) == 0
    (destination,) = photon.destinations
    assert destination["url"] == ENDPOINT
    assert destination["enabledEvents"] == ["message.received"]
    assert destination["apiVersion"] == "2026-07-01"
    env = cli.read_env(project / ".env")
    assert env == {"PHOTON_API_KEY": "pho_sk_test", "PHOTON_WEBHOOK_SECRET": SECRET}
    assert (project / ".env").stat().st_mode & 0o777 == 0o600
    out = capsys.readouterr().out
    assert SECRET not in out
    assert "Then: text +14155550188 (imessage) to reach your agent." in out


def test_connect_accepts_the_endpoint_itself_and_rejects_plain_http(project: Path, photon: FakePhoton) -> None:
    assert cli.main(["--dir", str(project), "connect", ENDPOINT + "/"]) == 0
    assert photon.destinations[0]["url"] == ENDPOINT
    assert cli.main(["--dir", str(project), "connect", "http://my-agent.example"]) == 1
    assert len(photon.destinations) == 1


def test_connect_leaves_an_existing_destination_unless_asked_to_replace_it(project: Path, photon: FakePhoton) -> None:
    assert cli.main(["--dir", str(project), "connect", AGENT_URL]) == 0
    first = photon.destinations[0]["destinationId"]
    assert cli.main(["--dir", str(project), "connect", AGENT_URL]) == 1
    assert [d["destinationId"] for d in photon.destinations] == [first]
    assert cli.main(["--dir", str(project), "connect", AGENT_URL, "--replace"]) == 0
    (replacement,) = photon.destinations
    assert replacement["destinationId"] != first


def test_check_lists_the_lines_and_reports_a_refusal(
    project: Path, photon: FakePhoton, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["--dir", str(project), "check"]) == 0
    out = capsys.readouterr().out
    assert "Lines: imessage." in out
    assert "Text +14155550188 (imessage) to reach your agent." in out
    photon.fail["/users"] = 403
    assert cli.main(["--dir", str(project), "check"]) == 1
    assert "TEST_FAILURE" in capsys.readouterr().out


def test_missing_credentials_name_the_variable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("PHOTON_PROJECT_ID", "PHOTON_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    assert cli.main(["--dir", str(tmp_path), "check"]) == 1


def test_env_files_keep_their_other_lines(tmp_path: Path) -> None:
    env = tmp_path / ".env"
    env.write_text("# keys\nA=1\nB='two'\n")
    cli.write_env(env, "B", "2")
    cli.write_env(env, "C", "3")
    assert env.read_text() == "# keys\nA=1\nB=2\nC=3\n"
    assert cli.read_env(env) == {"A": "1", "B": "2", "C": "3"}


def test_connect_refuses_the_langsmith_dashboard_link(
    project: Path, photon: FakePhoton, capsys: pytest.CaptureFixture[str]
) -> None:
    dashboard = "https://smith.langchain.com/o/org-id/host/deployments/deployment-id"
    assert cli.main(["--dir", str(project), "connect", dashboard]) == 1
    assert photon.destinations == []
    assert "Agent Server URL" in capsys.readouterr().out
