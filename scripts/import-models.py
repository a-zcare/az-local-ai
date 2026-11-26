import argparse
import hashlib
import json
import os
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument("source")
parser.add_argument("--install", action="store_true")
args = parser.parse_args()

root = Path(__file__).resolve().parent.parent
source = Path(args.source).expanduser().resolve()

base = Path(os.environ.get(
    "LOCAL_AI_HOME",
    str(Path.home() / ".local/share/local-ai-center")
)).expanduser().resolve()

target = (base / "ComfyUI/models").resolve()

models = json.loads(
    (root / "models/image-manifest.json").read_text()
)

if source == target:
    raise SystemExit("Source and target must differ")

def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()

for model in models:
    src = (source / model["destination"]).resolve()
    dst = (target / model["destination"]).resolve()

    if not src.is_relative_to(source):
        raise SystemExit("Invalid source")

    if not dst.is_relative_to(target):
        raise SystemExit("Invalid destination")

    if not src.is_file():
        raise SystemExit(f"Missing: {src}")

    if src.stat().st_size != model["size"]:
        raise SystemExit(f"Size mismatch: {src}")

    if not model.get("sha256"):
        raise SystemExit(f"Missing checksum: {src}")

    if dst.exists():
        print("SKIP:", dst.name)
        continue

    if args.install:
        if digest(src) != model["sha256"]:
            raise SystemExit(f"Checksum mismatch: {src}")

        dst.parent.mkdir(parents=True, exist_ok=True)
        os.link(src, dst)
        print("IMPORTED:", dst.name)
    else:
        print("AVAILABLE:", src.name)

print("IMPORT COMPLETE" if args.install else "DRY RUN: PASS")
