import base64
import concurrent.futures
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
import uuid
from pathlib import Path


ROOT = Path.home() / "Library/Application Support/Codex Xray"
CONFIG = ROOT / "config.json"
SERVERS = ROOT / "servers.json"
XRAY = ROOT / "xray"
PROXY_PORT = 10809
PAC_PORT = 18765
PAC_URL = f"http://127.0.0.1:{PAC_PORT}/codex.pac"
SERVICE = "Wi-Fi"
DOMAIN = f"gui/{os.getuid()}"
CORE = "local.codex-xray"
JOBS = (CORE, "local.codex-xray-pac")


def command(*args, data=None, timeout=10):
    return subprocess.run(args, input=data, capture_output=True, check=True,
                          timeout=timeout).stdout.decode().strip()


def save(path, data):
    with tempfile.TemporaryDirectory(dir=path.parent) as directory:
        staged = Path(directory) / path.name
        staged.touch(mode=0o600)
        staged.write_bytes(data)
        os.replace(staged, path)


def parse_server(link, index):
    url = urllib.parse.urlsplit(link)
    params = dict(urllib.parse.parse_qsl(url.query, keep_blank_values=True))
    if (url.scheme != "vless" or not url.hostname or not url.port or url.password
            or params.get("security") != "reality" or params.get("type", "tcp") not in ("tcp", "raw")
            or params.get("headerType", "none") != "none"):
        raise ValueError("Нужна подписка VLESS с TCP и REALITY.")
    password = params.get("pbk", "")
    short_id = params.get("sid", "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{43}=?", password) or not re.fullmatch(r"(?:[a-fA-F0-9]{2}){0,8}", short_id):
        raise ValueError("Некорректные параметры REALITY.")
    user = {"id": str(uuid.UUID(urllib.parse.unquote(url.username or ""))),
            "encryption": params.get("encryption", "none")}
    if params.get("flow"):
        user["flow"] = params["flow"]
    reality = {"serverName": params.get("sni", ""), "fingerprint": params.get("fp") or "chrome",
               "password": password, "shortId": short_id, "spiderX": params.get("spx", "")}
    if params.get("pqv"):
        reality["mldsa65Verify"] = params["pqv"]
    server = {"address": url.hostname, "port": url.port, "users": [user]}
    outbound = {"protocol": "vless", "tag": "openai", "settings": {"vnext": [server]},
                "streamSettings": {"network": "raw", "security": "reality", "realitySettings": reality}}
    name = " ".join(urllib.parse.unquote(url.fragment).split())[:80]
    return {"name": name or f"Сервер {index}", "outbound": outbound}


def import_servers():
    url = sys.stdin.read().strip()
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or any(c.isspace() for c in url):
        raise RuntimeError("Скопируйте HTTPS-ссылку подписки и повторите обновление.")
    request = urllib.request.Request(url, headers={"User-Agent": "Xray", "Accept": "*/*"})
    # Only the original subscription endpoint should receive its access URL.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    with opener.open(request, timeout=12) as response:
        raw = response.read(2_000_001)
    if len(raw) > 2_000_000:
        raise RuntimeError("Ответ сервера подписки слишком большой.")
    text = raw.decode("utf-8-sig").strip()
    if "://" not in text:
        compact = "".join(text.split())
        text = base64.b64decode(compact + "=" * (-len(compact) % 4),
                                altchars=b"-_", validate=True).decode("utf-8-sig")
    links = [line.strip() for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")]
    if not links:
        raise RuntimeError("В подписке нет серверов.")
    servers = [parse_server(link, i) for i, link in enumerate(links, 1)]
    for server in servers:
        validate(configuration(server))
    save(SERVERS, json.dumps(servers, ensure_ascii=False).encode())


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def configuration(server, port=None):
    settings = json.loads(CONFIG.read_bytes())
    index = next(i for i, out in enumerate(settings["outbounds"]) if out.get("tag") == "openai")
    settings["outbounds"][index] = server["outbound"]
    if port is not None:
        settings["inbounds"][0]["port"] = port
    return json.dumps(settings, indent=2).encode()


def validate(payload):
    command(XRAY, "run", "-test", "-config", "stdin:", data=payload)


def available(port):
    with socket.socket() as sock:
        sock.settimeout(0.2)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def wait_for_port(port, process=None):
    for _ in range(60):
        if process and process.poll() is not None:
            break
        if available(port):
            return
        time.sleep(0.05)
    raise RuntimeError(f"Локальный порт {port} недоступен.")


def measure(port):
    started = time.monotonic()
    code = command("/usr/bin/curl", "-q", "--proxy", f"http://127.0.0.1:{port}",
                   "--noproxy", "", "--silent", "--max-time", "6", "--output", "/dev/null",
                   "--write-out", "%{http_code}", "https://chatgpt.com/cdn-cgi/trace")
    if code != "200":
        raise RuntimeError("ChatGPT недоступен через этот сервер.")
    return round((time.monotonic() - started) * 1000)


def probe(server):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    payload = configuration(server, port)
    with subprocess.Popen([XRAY, "run", "-config", "stdin:"], stdin=subprocess.PIPE,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as process:
        try:
            process.stdin.write(payload)
            process.stdin.close()
            wait_for_port(port, process)
            return measure(port)
        except (OSError, RuntimeError, subprocess.SubprocessError):
            return None
        finally:
            if process.poll() is None:
                process.terminate()


def network(option, *args):
    return command("/usr/sbin/networksetup", option, SERVICE, *args)


def enabled():
    values = dict(line.split(": ", 1) for line in network("-getautoproxyurl").splitlines() if ": " in line)
    if values.get("URL") != PAC_URL:
        raise RuntimeError("Для Wi-Fi выбран другой PAC. Проверьте настройки прокси macOS.")
    return values.get("Enabled") == "Yes"


def launch(*args):
    return command("/bin/launchctl", *args)


def loaded(job):
    try:
        launch("print", f"{DOMAIN}/{job}")
        return True
    except subprocess.CalledProcessError:
        return False


def stop_job(job):
    if not loaded(job):
        return
    launch("bootout", f"{DOMAIN}/{job}")
    for _ in range(60):
        if not loaded(job):
            return
        time.sleep(0.05)
    raise RuntimeError("macOS не завершила локальную службу Xray.")


def start_job(job):
    if not loaded(job):
        launch("bootstrap", DOMAIN, ROOT / f"{job}.plist")


def start():
    for job in JOBS:
        start_job(job)
    wait_for_port(PROXY_PORT)
    wait_for_port(PAC_PORT)
    served_pac = command("/usr/bin/curl", "-q", "--noproxy", "*", "--silent",
                         "--fail", "--max-time", "3", PAC_URL)
    if served_pac != (ROOT / "pac/codex.pac").read_text().strip():
        raise RuntimeError("Не удалось проверить локальный PAC.")


def set_enabled(wanted):
    current = enabled()
    try:
        if wanted:
            start()
            measure(PROXY_PORT)
        if current != wanted:
            network("-setautoproxystate", "on" if wanted else "off")
            if enabled() != wanted:
                raise RuntimeError("macOS не применила настройку прокси Wi-Fi.")
    finally:
        if not enabled():
            for job in JOBS:
                stop_job(job)


def restart_core():
    stop_job(CORE)
    start_job(CORE)
    wait_for_port(PROXY_PORT)


def select(server):
    previous = CONFIG.read_bytes()
    payload = configuration(server)
    validate(payload)
    if probe(server) is None:
        raise RuntimeError("Сервер не прошёл проверку доступа к ChatGPT. Выбран прежний сервер.")
    running = loaded(CORE)
    save(CONFIG, payload)
    if running:
        try:
            restart_core()
            measure(PROXY_PORT)
        except Exception:
            save(CONFIG, previous)
            restart_core()
            raise RuntimeError("Не удалось переключиться. Восстановлен прежний профиль.")


def run(action):
    if action == "import":
        import_servers()
    servers = json.loads(SERVERS.read_bytes()) if SERVERS.exists() else []
    times = None
    if action == "start" and enabled():
        start()
    elif action in ("on", "off"):
        set_enabled(action == "on")
    elif action.startswith("select:"):
        select(servers[int(action.split(":")[1])])
    elif action == "check":
        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
            times = list(pool.map(probe, servers))
    active = json.loads(CONFIG.read_bytes())["outbounds"]
    selected = next((i for i, server in enumerate(servers) if server["outbound"] in active), None)
    return {"names": [s["name"] for s in servers], "selected": selected, "times": times,
            "enabled": enabled(), "ready": available(PROXY_PORT) and available(PAC_PORT)}


if __name__ == "__main__":
    try:
        print(json.dumps(run(sys.argv[1])))
    except RuntimeError as error:
        print(json.dumps({"error": str(error)}))
    except (ValueError, KeyError, IndexError, StopIteration):
        print(json.dumps({"error": "Проверьте ссылку и формат подписки VLESS TCP REALITY."}))
    except (OSError, subprocess.SubprocessError):
        print(json.dumps({"error": "Операция не удалась. Проверьте сеть и доступ к локальным службам Xray."}))
