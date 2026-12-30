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


def test_init_adds_the_channel_and_prepares_a_switched_off_webhook(
    project: Path, photon: FakePhoton, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["--dir", str(project), "init"]) == 0
    assert "channel = photon_channel()" in (project / "channels" / "photon.py").read_text()
    (destination,) = photon.destinations
    assert destination["status"] == "disabled"
    assert destination["url"] == cli.PENDING_URL
    assert destination["name"] == f"langchain-photon: {project.name}"
    assert destination["enabledEvents"] == ["message.received"]
    assert cli.read_env(project / ".env")[cli.SECRET_NAME] == SECRET
    assert (project / ".env").stat().st_mode & 0o777 == 0o600
    assert SECRET not in capsys.readouterr().out


def test_init_pins_python_for_a_project_on_an_older_one(
    project: Path, photon: FakePhoton, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli.sys, "version_info", (3, 11, 9))
    assert cli.main(["--dir", str(project), "init"]) == 0
    assert (project / ".python-version").read_text() == "3.12\n"


def test_init_leaves_an_existing_python_pin_alone(
    project: Path, photon: FakePhoton, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli.sys, "version_info", (3, 11, 9))
    (project / ".python-version").write_text("3.13\n")
    assert cli.main(["--dir", str(project), "init"]) == 0
    assert (project / ".python-version").read_text() == "3.13\n"


def test_init_twice_changes_nothing(project: Path, photon: FakePhoton, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["--dir", str(project), "init"]) == 0
    (project / "channels" / "photon.py").write_text("# mine\n")
    first = photon.destinations[0]["id"]
    assert cli.main(["--dir", str(project), "init"]) == 0
    assert (project / "channels" / "photon.py").read_text() == "# mine\n"
    assert [d["id"] for d in photon.destinations] == [first]
    assert "already prepared" in capsys.readouterr().out


def test_init_remakes_the_webhook_when_its_secret_is_lost(project: Path, photon: FakePhoton) -> None:
    assert cli.main(["--dir", str(project), "init"]) == 0
    first = photon.destinations[0]["id"]
    (project / ".env").unlink()
    assert cli.main(["--dir", str(project), "init"]) == 0
    (remade,) = photon.destinations
    assert remade["id"] != first


@pytest.mark.parametrize(("id_field", "flat_created"), [("id", True), ("destinationId", False)])
def test_setup_reads_each_way_photon_has_answered_for_a_destination(
    project: Path, photon: FakePhoton, id_field: str, flat_created: bool
) -> None:
    photon.id_field, photon.flat_created = id_field, flat_created
    assert cli.main(["--dir", str(project), "init"]) == 0
    assert f"PHOTON_WEBHOOK_SECRET={SECRET}" in (project / ".env").read_text()
    first = photon.destinations[0][id_field]
    (project / ".env").unlink()
    assert cli.main(["--dir", str(project), "init"]) == 0
    (remade,) = photon.destinations
    assert remade[id_field] != first
    assert cli.main(["--dir", str(project), "connect", AGENT_URL]) == 0
    (destination,) = photon.destinations
    assert destination["url"] == ENDPOINT
    assert destination["status"] == "enabled"


def test_init_refuses_a_directory_that_is_not_an_agent_project(tmp_path: Path) -> None:
    assert cli.main(["--dir", str(tmp_path), "init"]) == 1
    assert not (tmp_path / "channels").exists()


def test_init_without_keys_still_adds_the_channel_and_says_what_is_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for name in ("PHOTON_PROJECT_ID", "PHOTON_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    (tmp_path / "agent.py").write_text("agent = None\n")
    assert cli.main(["--dir", str(tmp_path), "init"]) == 1
    assert (tmp_path / "channels" / "photon.py").is_file()
    assert "PHOTON_PROJECT_ID" in capsys.readouterr().out


def test_connect_points_the_prepared_webhook_at_the_agent_and_switches_it_on(
    project: Path, photon: FakePhoton, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["--dir", str(project), "init"]) == 0
    prepared = photon.destinations[0]["id"]
    capsys.readouterr()
    assert cli.main(["--dir", str(project), "connect", AGENT_URL]) == 0
    (destination,) = photon.destinations
    assert destination["id"] == prepared
    assert destination["url"] == ENDPOINT
    assert destination["status"] == "enabled"
    out = capsys.readouterr().out
    assert "deploy" not in out
    assert "Text +14155550188 (imessage) to reach your agent." in out


def test_connect_finds_the_agent_in_langsmith_when_no_url_is_given(
    project: Path, photon: FakePhoton, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def found(_: Path) -> str:
        return AGENT_URL

    monkeypatch.setattr(cli, "find_agent_url", found)
    assert cli.main(["--dir", str(project), "init"]) == 0
    assert cli.main(["--dir", str(project), "connect"]) == 0
    assert photon.destinations[0]["url"] == ENDPOINT


def test_connect_without_init_creates_the_webhook_and_asks_for_one_more_deploy(
    project: Path, photon: FakePhoton, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["--dir", str(project), "connect", ENDPOINT + "/"]) == 0
    (destination,) = photon.destinations
    assert destination["url"] == ENDPOINT
    assert destination["status"] == "enabled"
    assert cli.read_env(project / ".env")[cli.SECRET_NAME] == SECRET
    out = capsys.readouterr().out
    assert SECRET not in out
    assert "Run `mda deploy` again" in out


def test_connect_rejects_plain_http(project: Path, photon: FakePhoton) -> None:
    assert cli.main(["--dir", str(project), "connect", "http://my-agent.example"]) == 1
    assert photon.destinations == []


def test_the_agent_name_comes_from_agent_py(tmp_path: Path) -> None:
    (tmp_path / "agent.py").write_text('agent = define_deep_agent(\n    name="coffee-guide",\n)\n')
    assert cli.agent_name(tmp_path) == "coffee-guide"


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
