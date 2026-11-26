import sys
import socket
import subprocess
import json
from pathlib import Path

root = Path(__file__).resolve().parent.parent

config = dict(
    line.split("=", 1)
    for line in (root / ".env").read_text().splitlines()
    if "=" in line and not line.startswith("#")
)

ports = {
    "open-webui": "WEBUI_PORT",
    "searxng": "SEARXNG_PORT",
    "qdrant": "QDRANT_PORT",
    "n8n": "N8N_PORT",
}

failed = False
used = set()

for service in sys.argv[1:]:
    port = int(config[ports[service]])

    if not 1 <= port <= 65535 or port in used:
        print(f"INVALID OR DUPLICATE PORT: {port}")
        failed = True
        continue

    used.add(port)

    with socket.socket() as sock:
        try:
            sock.bind(("127.0.0.1", port))
            print(f"OK: {service} - {port}")
            continue
        except OSError:
            pass

    ids = subprocess.check_output(
        ["docker", "compose", "ps", "-q", service],
        cwd=root,
        text=True
    ).split()

    owned = False

    for cid in ids:
        info = json.loads(subprocess.check_output(
            ["docker", "inspect", cid], text=True
        ))[0]

        labels = info["Config"].get("Labels", {})
        bindings = info["NetworkSettings"].get("Ports") or {}

        if (
            info["State"]["Running"]
            and labels.get("com.docker.compose.project") == "local-ai-center"
            and labels.get("com.docker.compose.service") == service
            and labels.get("com.docker.compose.project.working_dir") == str(root)
        ):
            owned = any(
                b.get("HostPort") == str(port)
                for values in bindings.values()
                for b in (values or [])
            )

    if owned:
        print(f"OK: {service} - existing container")
    else:
        print(f"CONFLICT: {service} - {port}")
        failed = True

sys.exit(1 if failed else 0)
