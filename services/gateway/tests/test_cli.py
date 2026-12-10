"""The openrois-gateway command: exit codes, and a graceful stop on a signal."""

from __future__ import annotations

import asyncio
import re
import signal
import socket
import sys
from pathlib import Path

import pytest
import yaml
from websockets.asyncio.client import connect

from openrois.gateway import main


def test_version_prints_the_package_version(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--version"]) == 0
    assert capsys.readouterr().out.startswith("openrois-gateway ")


def test_an_invalid_configuration_exits_with_2(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--port", "70000"]) == 2
    assert "port: Input should be less than or equal to 65535" in capsys.readouterr().err


def test_a_taken_port_exits_with_1() -> None:
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        port = taken.getsockname()[1]
        assert main(["--port", str(port)]) == 1


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")
@pytest.mark.parametrize("stop_signal", [signal.SIGTERM, signal.SIGINT])
async def test_a_signal_stops_the_process_gracefully(stop_signal: signal.Signals) -> None:
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "openrois.gateway",
        "--port",
        "0",
        stderr=asyncio.subprocess.PIPE,
    )
    assert process.stderr is not None
    try:
        port = await asyncio.wait_for(_listening_port(process.stderr), timeout=10.0)
        async with connect(f"ws://127.0.0.1:{port}") as client:
            process.send_signal(stop_signal)
            assert await asyncio.wait_for(process.wait(), timeout=5.0) == 0
            await asyncio.wait_for(client.wait_closed(), timeout=2.0)
            assert client.close_code == 1001
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()


async def _listening_port(stderr: asyncio.StreamReader) -> int:
    """Read the gateway's log until it reports the port it listens on."""
    pattern = re.compile(rb"Listening on ws://[^:]+:(\d+)")
    while True:
        line = await stderr.readline()
        if not line:
            raise AssertionError("The gateway exited before it listened.")
        match = pattern.search(line)
        if match:
            return int(match.group(1))


def test_the_help_names_the_auth_command(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        main(["--help"])
    assert "openrois-gateway auth add" in capsys.readouterr().out


def test_auth_add_binds_an_adapter_to_its_engine_ids(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    auth = tmp_path / "auth.yaml"
    assert main(["auth", "add", "kachaka", "--adapter", "--file", str(auth)]) == 0
    assert main(["auth", "add", "lab", "--adapter", "--engine-id", "lab-*",
                 "--engine-id", "kachaka-2", "--file", str(auth)]) == 0
    data = yaml.safe_load(auth.read_text())
    assert [a["engine_ids"] for a in data["adapters"]] == [["kachaka"], ["lab-*", "kachaka-2"]]
    capsys.readouterr()
    assert main(["auth", "list", "--file", str(auth)]) == 0
    assert "engine_ids=['lab-*', 'kachaka-2']" in capsys.readouterr().out


@pytest.mark.parametrize(
    "argv",
    [["app", "--engine-id", "x"], ["robot", "--adapter", "--see", "*"]],
)
def test_auth_add_refuses_options_of_the_other_kind(tmp_path: Path, argv: list[str]) -> None:
    assert main(["auth", "add", *argv, "--file", str(tmp_path / "auth.yaml")]) == 2
    assert not (tmp_path / "auth.yaml").exists()


def test_auth_add_writes_a_file_only_its_owner_reads(tmp_path: Path) -> None:
    auth = tmp_path / "auth.yaml"
    target = tmp_path / "elsewhere.yaml"
    target.write_text("clients: []\n")
    auth.symlink_to(target)
    assert main(["auth", "add", "app", "--file", str(auth)]) == 0
    assert not auth.is_symlink()
    assert auth.stat().st_mode & 0o777 == 0o600
    assert target.read_text() == "clients: []\n"
    assert [p.name for p in tmp_path.iterdir() if p.name.startswith(".")] == []


@pytest.mark.parametrize("content", ["clients: [{name: app}]\n", "clients: [\n"])
def test_an_invalid_auth_file_exits_with_2(
    tmp_path: Path, content: str, capsys: pytest.CaptureFixture[str]
) -> None:
    auth = tmp_path / "auth.yaml"
    auth.write_text(content)
    assert main(["--port", "0", "--auth-file", str(auth)]) == 2
    assert "cannot read the auth file" in capsys.readouterr().err


def test_a_missing_auth_file_exits_with_2(tmp_path: Path) -> None:
    assert main(["--port", "0", "--auth-file", str(tmp_path / "nope.yaml")]) == 2
