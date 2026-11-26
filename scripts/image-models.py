import os
import json
from pathlib import Path

base = Path(os.environ.get(
    "LOCAL_AI_HOME",
    str(Path.home() / ".local/share/local-ai-center")
))

root = base / "ComfyUI/models"

extensions = {
    ".safetensors", ".gguf", ".pth",
    ".pt", ".ckpt", ".onnx", ".bin"
}

models = []

if root.exists():
    for p in sorted(root.rglob("*")):
        if p.is_file() and p.suffix.lower() in extensions:
            models.append({
                "name": p.name,
                "category": p.relative_to(root).parts[0],
                "path": str(p.relative_to(root)),
                "size_bytes": p.stat().st_size
            })

for m in models:
    size = m["size_bytes"] / 1024**3
    print(f'{m["category"]:20} {size:6.2f} GB  {m["name"]}')

total = sum(m["size_bytes"] for m in models)

print(f"\nModels: {len(models)}")
print(f"Total: {total / 1024**3:.2f} GB")
