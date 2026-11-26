import json
import sys
import os
import urllib.request
from pathlib import Path

root = Path(__file__).resolve().parent.parent
folder = root / "workflows/comfyui/api"
base = os.environ.get(
    "COMFYUI_URL", "http://127.0.0.1:8190"
).rstrip("/")

def get(path):
    with urllib.request.urlopen(
        base + path, timeout=30
    ) as r:
        return json.load(r)

mode = sys.argv[1] if len(sys.argv) > 1 else "list"

if mode == "list":
    for p in sorted(folder.glob("*.json")):
        print(p.stem)

elif mode == "check":
    nodes = get("/object_info")
    failed = False

    for p in sorted(folder.glob("*.json")):
        graph = json.loads(p.read_text())
        errors = []

        for n in graph.values():
            kind = n["class_type"]

            if kind not in nodes:
                errors.append("Missing node: " + kind)
                continue

            required = nodes[kind]["input"].get("required", {})

            for key, value in n["inputs"].items():
                spec = required.get(key)

                if spec and isinstance(spec[0], list):
                    if kind == "LoadImage" and key == "image":
                        continue
                    if value not in spec[0]:
                        errors.append(f"Invalid {key}: {value}")

        print(p.stem, "PASS" if not errors else errors)
        failed |= bool(errors)

    sys.exit(int(failed))

elif mode == "generate":
    if len(sys.argv) < 4:
        sys.exit("Usage: workflows.py generate PROFILE PROMPT")

    name = sys.argv[2]

    if name not in {p.stem for p in folder.glob("*.json")}:
        sys.exit("Unknown workflow")

    graph = json.loads(
        (folder / f"{name}.json").read_text()
    )

    if any(n["class_type"] == "LoadImage" for n in graph.values()):
        sys.exit("This workflow requires an uploaded image.")
    graph["2"]["inputs"]["text"] = sys.argv[3]

    req = urllib.request.Request(
        base + "/prompt",
        data=json.dumps({"prompt": graph}).encode(),
        headers={"Content-Type": "application/json"}
    )

    with urllib.request.urlopen(req, timeout=30) as r:
        print(r.read().decode())

else:
    print("Commands: list, check, generate")
