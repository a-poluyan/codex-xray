"""Prepare the local runtime for a first install, without changing network settings."""
import json
import os
import plistlib
from pathlib import Path

import proxy


def prepare():
    root = proxy.ROOT
    if not os.access(proxy.XRAY, os.X_OK):
        raise SystemExit("Сначала установите исполняемый файл Xray в папку Codex Xray.")
    pac = Path(__file__).with_name("codex.pac").read_bytes()
    domains = next(line for line in pac.decode().splitlines() if line.strip().startswith("var domains ="))
    allowed = json.loads(domains.split("=", 1)[1].strip().rstrip(";"))
    if not proxy.CONFIG.exists():
        # The menu replaces the placeholder when the user selects a server.
        config = {
            "log": {"loglevel": "none"},
            "inbounds": [{"listen": "127.0.0.1", "port": proxy.PROXY_PORT, "protocol": "http", "settings": {}}],
            "outbounds": [{"protocol": "blackhole", "tag": "block"},
                          {"protocol": "blackhole", "tag": "openai"}],
            "routing": {"domainStrategy": "AsIs", "rules": [{
                "type": "field", "domain": ["domain:" + name for name in allowed], "outboundTag": "openai"
            }]},
        }
        payload = json.dumps(config, indent=2).encode()
        proxy.validate(payload)
        proxy.save(proxy.CONFIG, payload)

    directory = root / "pac"
    directory.mkdir(mode=0o700, exist_ok=True)
    if not (directory / "codex.pac").exists():
        proxy.save(directory / "codex.pac", pac)
    commands = [
        [str(proxy.XRAY), "run", "-config", str(proxy.CONFIG)],
        ["/usr/bin/python3", "-m", "http.server", "--bind", "127.0.0.1",
         "--directory", str(directory), str(proxy.PAC_PORT)],
    ]
    for label, args in zip(proxy.JOBS, commands):
        path = root / f"{label}.plist"
        if not path.exists():
            job = {"Label": label, "ProgramArguments": args, "WorkingDirectory": str(root),
                   "RunAtLoad": True, "KeepAlive": True,
                   "StandardOutPath": os.devnull, "StandardErrorPath": os.devnull}
            proxy.save(path, plistlib.dumps(job))


if __name__ == "__main__":
    prepare()
