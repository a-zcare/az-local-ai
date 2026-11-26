import json
import secrets
import os
from pathlib import Path

root = Path(__file__).resolve().parent.parent
target = root / ".env"

if target.exists():
    print("Existing configuration preserved.")
    raise SystemExit(0)

config = (root / ".env.example").read_text()

for key in (
    "WEBUI_SECRET_KEY",
    "SEARXNG_SECRET",
    "N8N_ENCRYPTION_KEY"
):
    config = config.replace(
        key + "=",
        key + "=" + secrets.token_hex(32),
        1
    )

images = json.loads(
    (root / "configs/images.lock.json").read_text()
)

mapping = {
    "open-webui": "WEBUI_IMAGE",
    "searxng": "SEARXNG_IMAGE",
    "qdrant": "QDRANT_IMAGE",
    "n8n": "N8N_IMAGE"
}

for name, key in mapping.items():
    config += f"\n{key}={images[name]}"

fd = os.open(
    target,
    os.O_WRONLY | os.O_CREAT | os.O_EXCL,
    0o600
)

with os.fdopen(fd, "w") as f:
    f.write(config + "\n")

print("Configuration created securely.")
