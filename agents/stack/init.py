"""Initialize a new optional stack without modifying an existing one."""

import json
import os
from pathlib import Path
from secrets import token_hex
import shutil
import sys
from tempfile import TemporaryDirectory


def chat_defaults(templates: Path) -> str:
    workflow_path = templates.parent.parent / "workflows/comfyui/api/fast.json"
    if not workflow_path.is_file():
        return ""
    workflow = json.loads(workflow_path.read_text(encoding="utf-8"))
    model = workflow["1"]["inputs"]["ckpt_name"]
    nodes = [
        {"type": "model", "key": "ckpt_name", "node_ids": ["1"]},
        {"type": "prompt", "key": "text", "node_ids": ["2"]},
        {"type": "width", "key": "width", "node_ids": ["4"]},
        {"type": "height", "key": "height", "node_ids": ["4"]},
        {"type": "steps", "key": "steps", "node_ids": ["5"]},
        {"type": "seed", "key": "seed", "node_ids": ["5"]},
    ]
    return (
        "AZ_CHAT_IMAGES=true\nAZ_CHAT_COMFYUI_URL=http://127.0.0.1:8190\n"
        f"AZ_CHAT_MODEL={model}\n"
        f"AZ_CHAT_WORKFLOW='{json.dumps(workflow, separators=(',', ':'))}'\n"
        f"AZ_CHAT_WORKFLOW_NODES='{json.dumps(nodes, separators=(',', ':'))}'\n"
    )


def main() -> None:
    stack = Path(sys.argv[1])
    templates = Path(__file__).resolve().parent
    if stack.is_symlink() or (
        stack.exists() and (not stack.is_dir() or any(stack.iterdir()))
    ):
        sys.exit("Stack directory already contains files. Choose an empty AZ_STACK_DIR.")
    stack.parent.mkdir(parents=True, exist_ok=True)
    os.umask(0o077)
    with TemporaryDirectory(dir=stack.parent, prefix=".az-stack-") as staging:
        root = Path(staging) / "stack"
        root.mkdir()
        for name in ("litellm", "mcp", "searxng"):
            shutil.copytree(templates / name, root / name)
        # The container reads this non-secret file as its own unprivileged user.
        (root / "searxng/settings.yml").chmod(0o644)
        shutil.copyfile(templates / "compose.yaml", root / "compose.yaml")
        (root / ".env").write_text("".join(
            f"{key}={token_hex(32)}\n"
            for key in ("WEBUI_SECRET_KEY", "N8N_ENCRYPTION_KEY", "SEARXNG_SECRET")
        ) + chat_defaults(templates))
        (root / "litellm/api.key").write_text(f"sk-{token_hex(32)}\n")
        (root / "mcp/api.key").write_text(f"{token_hex(32)}\n")
        (root / ".az-stack").touch()
        try:
            root.rename(stack)
        except OSError as error:
            sys.exit(f"Could not initialize {stack}: {error.strerror}")
    print(f"Initialized local stack in {stack}. Run az-agents stack help for next steps.")


if __name__ == "__main__":
    main()
