import os
import socket
import shutil
from pathlib import Path

root = Path(__file__).resolve().parent.parent
env = root / ".env"

ports = {
    "WEBUI_PORT": 3001,
    "SEARXNG_PORT": 8888,
    "QDRANT_PORT": 6333,
    "N8N_PORT": 5678,
}

lines = env.read_text().splitlines()
used = set()

def available(port):
    if port in used:
        return False
    with socket.socket() as sock:
        try:
            sock.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False

for i, line in enumerate(lines):
    key, sep, value = line.partition("=")

    if key not in ports:
        continue

    original = int(value)
    port = original

    while not available(port):
        port += 1
        if port > 65535:
            raise RuntimeError("No available port")

    used.add(port)
    lines[i] = f"{key}={port}"

    print(f"{key}: {original} -> {port}")

backup = root / ".env.backup-ports"
shutil.copy2(env, backup)

temp = root / ".env.tmp"
fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)

with os.fdopen(fd, "w") as f:
    f.write("\n".join(lines) + "\n")

os.replace(temp, env)

print("Port configuration saved.")
