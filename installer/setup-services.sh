#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
source "$ROOT/installer/environment.sh"

export LOCAL_AI_HOME="${LOCAL_AI_HOME:-$HOME/.local/share/local-ai-center}"

cd "$ROOT"

if [[ "${1:-}" != "--install" ]]; then
    echo "Installation directory: $LOCAL_AI_HOME"
    echo "ComfyUI: 8191"
    echo "LiteLLM: 4001"
    echo "MCP: 8011"
    python3 installer/setup-systemd.py
    echo "DRY RUN: no changes made"
    exit 0
fi

python3 installer/configure-services.py

python3 - <<'PY'
import os
from pathlib import Path

os.umask(0o077)

base = Path(os.environ["LOCAL_AI_HOME"])

key = (base / "litellm/api.key").read_text().strip()

env = base / "litellm/service.env"
env.write_text(f"LITELLM_MASTER_KEY={key}\n")
env.chmod(0o600)

script = base / "mcp/start.sh"

script.write_text('''#!/usr/bin/env bash
set -euo pipefail

BASE="$(cd "$(dirname "$0")/.." && pwd)"

export PATH="$HOME/.local/bin:$PATH"

exec mcpo \\
    --host 127.0.0.1 \\
    --port 8011 \\
    --api-key "$(cat "$BASE/mcp/api.key")" \\
    --config "$BASE/mcp/config.json"
''')

script.chmod(0o700)

print("Startup configuration: READY")
PY

python3 installer/setup-systemd.py --install

systemctl --user daemon-reload

echo "Service registration completed."
echo "No services started."
