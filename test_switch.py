"""macOS integration check with temporary launchd jobs and a simulated Wi-Fi switch."""
import json
import os
import plistlib
import socket
import tempfile
from pathlib import Path
from unittest.mock import patch

import proxy


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def test_switch():
    root = proxy.ROOT
    pac_enabled = False

    def network(option, *args):
        nonlocal pac_enabled
        if option == "-getautoproxyurl":
            return f"URL: {proxy.PAC_URL}\nEnabled: " + ("Yes" if pac_enabled else "No")
        assert option == "-setautoproxystate"
        pac_enabled = args[0] == "on"

    proxy_port, pac_port = free_port(), free_port()
    label = f"local.codex-xray-test-{os.getpid()}"
    jobs = (label, label + "-pac")
    config = json.loads(proxy.CONFIG.read_bytes())
    config["inbounds"][0]["port"] = proxy_port
    with tempfile.TemporaryDirectory(dir=root) as directory:
        workspace = Path(directory)
        (workspace / "pac").mkdir()
        pac = (root / "pac/codex.pac").read_text().replace(str(proxy.PROXY_PORT), str(proxy_port))
        (workspace / "pac/codex.pac").write_text(pac)
        profile = workspace / "config.json"
        proxy.save(profile, json.dumps(config).encode())
        for job, original in zip(jobs, proxy.JOBS):
            settings = plistlib.loads((root / f"{original}.plist").read_bytes())
            settings["Label"] = job
            settings["WorkingDirectory"] = directory
            args = settings["ProgramArguments"]
            if job == label:
                args[-1] = str(profile)
            else:
                args[-2:] = [str(workspace / "pac"), str(pac_port)]
            (workspace / f"{job}.plist").write_bytes(plistlib.dumps(settings))
        with patch.multiple(proxy, ROOT=workspace, CONFIG=profile, CORE=label, JOBS=jobs,
                            PROXY_PORT=proxy_port, PAC_PORT=pac_port, network=network,
                            PAC_URL=f"http://127.0.0.1:{pac_port}/codex.pac"):
            try:
                assert proxy.run("on")["ready"] and pac_enabled
                for index in (1, 0):
                    state = proxy.run(f"select:{index}")
                    assert state["selected"] == index and state["ready"]
                    assert json.loads(profile.read_bytes())["routing"] == config["routing"]
                previous = profile.read_bytes()
                with patch.object(proxy, "measure", side_effect=[100, RuntimeError("test")]):
                    try:
                        proxy.run("select:1")
                        raise AssertionError("Expected failed connection")
                    except RuntimeError as error:
                        assert "Восстановлен" in str(error)
                assert profile.read_bytes() == previous and proxy.measure(proxy_port) > 0
                assert not proxy.run("off")["enabled"] and not any(map(proxy.loaded, jobs))
                assert proxy.run("select:2")["selected"] == 2 and not pac_enabled
                assert proxy.run("on")["ready"] and pac_enabled
            finally:
                for job in jobs:
                    proxy.stop_job(job)


if __name__ == "__main__":
    test_switch()
    print("OK: start, switch, rollback, stop, offline selection, restart")
