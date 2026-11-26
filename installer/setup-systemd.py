import argparse
import os
import shutil
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument("--install", action="store_true")
args = parser.parse_args()

base = Path(os.environ.get(
    "LOCAL_AI_HOME",
    str(Path.home() / ".local/share/local-ai-center")
)).expanduser().resolve()

target = Path.home() / ".config/systemd/user"

services = {
    "comfyui": (
        base / "ComfyUI",
        f'"{base}/ComfyUI/.venv/bin/python" main.py '
        '--listen 127.0.0.1 --port 8191 --lowvram',
        ""
    ),
    "litellm": (
        base,
        f'"{shutil.which("litellm") or Path.home() / ".local/bin/litellm"}" '
        f'--config "{base}/litellm/config.yaml" '
        '--host 127.0.0.1 --port 4001',
        f'EnvironmentFile="{base}/litellm/service.env"'
    ),
    "mcp": (
        base,
        f'/bin/bash "{base}/mcp/start.sh"',
        ""
    )
}

for name, (directory, command, extra) in services.items():
    filename = f"local-ai-center-{name}.service"

    content = f"""[Unit]
Description=Local AI Center - {name}
After=network.target

[Service]
Type=simple
WorkingDirectory="{directory}"
Environment="LOCAL_AI_HOME={base}"
Environment="PATH={Path.home()}/.local/bin:/usr/local/bin:/usr/bin:/bin"
{extra}
ExecStart={command}
Restart=on-failure
RestartSec=5
TimeoutStopSec=30
UMask=0077

[Install]
WantedBy=default.target
"""

    print(f"{filename}: READY")

    if args.install:
        target.mkdir(parents=True, exist_ok=True)
        path = target / filename

        if path.exists() and path.read_text() != content:
            raise SystemExit(f"Refusing to overwrite {path}")

        path.write_text(content)

if not args.install:
    print("DRY RUN: no services created")
    raise SystemExit(0)

print("Service definitions installed.")
print("Services have not been started.")
