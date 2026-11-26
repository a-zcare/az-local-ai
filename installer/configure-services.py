import json
import os
import secrets
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

BASE = Path(os.environ.get(
    "LOCAL_AI_HOME",
    str(Path.home() / ".local/share/local-ai-center")
)).expanduser().resolve()

os.umask(0o077)

for name in ("mcp", "litellm", "workspace", "logs"):
    (BASE / name).mkdir(parents=True, exist_ok=True)

for name in ("mcp", "litellm"):
    path = BASE / name / "api.key"

    if not path.exists():
        with path.open("x") as f:
            f.write(secrets.token_hex(32) + "\n")

    path.chmod(0o600)

config = {
    "mcpServers": {
        "filesystem": {
            "command": "npx",
            "args": [
                "-y",
                "@modelcontextprotocol/server-filesystem",
                str(BASE / "workspace")
            ]
        }
    }
}

python = BASE / "tools-env/bin/python"
documents = BASE / "tools/document_mcp.py"

if python.is_file() and documents.is_file():
    config["mcpServers"]["documents"] = {
        "command": str(python),
        "args": [str(documents)]
    }

target = BASE / "mcp/config.json"

if not target.exists():
    target.write_text(json.dumps(config, indent=2) + "\n")

target = BASE / "litellm/config.yaml"

if not target.exists():
    shutil.copyfile(
        ROOT / "configs/litellm/config.yaml",
        target
    )

print("Configuration directory:", BASE)
print("MCP configuration: READY")
print("LiteLLM configuration: READY")
print("API keys: READY (not displayed)")
