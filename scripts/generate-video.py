import argparse
import json
import secrets
from pathlib import Path
from urllib.request import Request, urlopen

parser = argparse.ArgumentParser()
parser.add_argument("prompt")
parser.add_argument("--url", default="http://127.0.0.1:8191")
parser.add_argument("--steps", type=int, default=20)
parser.add_argument("--frames", type=int, default=33)
parser.add_argument("--install", action="store_true")
args = parser.parse_args()

if not 1 <= args.steps <= 50:
    raise SystemExit("Invalid steps")

if not 9 <= args.frames <= 81 or (args.frames - 1) % 4:
    raise SystemExit("Frames must follow 4n+1")

root = Path(__file__).resolve().parent.parent

workflow = json.loads(
    (root / "workflows/comfyui/api/text-to-video.json").read_text()
)

workflow["5"]["inputs"]["text"] = args.prompt
workflow["7"]["inputs"]["length"] = args.frames
workflow["8"]["inputs"]["steps"] = args.steps
workflow["8"]["inputs"]["seed"] = secrets.randbits(32)

with urlopen(args.url + "/object_info", timeout=30) as response:
    schema = json.load(response)

errors = []

for node in workflow.values():
    name = node["class_type"]

    if name not in schema:
        errors.append(f"Missing node: {name}")
        continue

    required = schema[name]["input"].get("required", {})

    for key, spec in required.items():
        if key not in node["inputs"]:
            errors.append(f"{name}: missing {key}")
            continue

        value = node["inputs"][key]

        if isinstance(spec[0], list) and value not in spec[0]:
            errors.append(f"{name}: invalid {key}={value}")

if errors:
    raise SystemExit("\n".join(errors))

print("WORKFLOW VALIDATION: PASS")

if not args.install:
    print("DRY RUN: no generation")
    raise SystemExit(0)

request = Request(
    args.url + "/prompt",
    data=json.dumps({"prompt": workflow}).encode(),
    headers={"Content-Type": "application/json"}
)

with urlopen(request, timeout=60) as response:
    result = json.load(response)

print(json.dumps(result, indent=2))
