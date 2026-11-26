import argparse
import json
import os
import secrets
import subprocess
import urllib.request
from pathlib import Path

parser = argparse.ArgumentParser()

parser.add_argument(
    "mode",
    choices=["image-to-image", "inpainting", "upscale"]
)

parser.add_argument("image", type=Path)
parser.add_argument("--prompt", default="High quality image")
parser.add_argument("--denoise", type=float)

args = parser.parse_args()

image = args.image.resolve()

if not image.is_file():
    parser.error("Image not found")

if image.suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp"}:
    parser.error("Unsupported image format")

if image.stat().st_size > 50 * 1024 * 1024:
    parser.error("Image exceeds 50 MB")

if args.mode == "inpainting" and image.suffix.lower() != ".png":
    parser.error("Inpainting requires PNG with an alpha mask")

if args.denoise is not None and not 0 <= args.denoise <= 1:
    parser.error("Denoise must be between 0 and 1")

base = os.environ.get(
    "COMFYUI_URL",
    "http://127.0.0.1:8190"
).rstrip("/")

root = Path(__file__).resolve().parent.parent

filename = secrets.token_hex(8) + image.suffix.lower()

result = subprocess.check_output([
    "curl", "-fsS",
    "--max-time", "120",
    "-F", f"image=@{image};filename={filename}",
    "-F", "overwrite=false",
    base + "/upload/image"
], text=True)

uploaded = json.loads(result)

name = uploaded["name"]

if uploaded.get("subfolder"):
    name = uploaded["subfolder"] + "/" + name

graph = json.loads(
    (root / "workflows/comfyui/api" /
     f"{args.mode}.json").read_text()
)

for n in graph.values():
    kind = n["class_type"]

    if kind == "LoadImage":
        n["inputs"]["image"] = name

    if kind == "KSampler":
        n["inputs"]["seed"] = secrets.randbits(48)

        if args.denoise is not None:
            n["inputs"]["denoise"] = args.denoise

if args.mode != "upscale":
    graph["2"]["inputs"]["text"] = args.prompt

request = urllib.request.Request(
    base + "/prompt",
    data=json.dumps({"prompt": graph}).encode(),
    headers={"Content-Type": "application/json"}
)

with urllib.request.urlopen(request, timeout=30) as response:
    result = json.load(response)

print(json.dumps(result, indent=2))
