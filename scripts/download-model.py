#!/usr/bin/env python3

import argparse
import hashlib
import os
import shutil
import subprocess
from pathlib import Path
from urllib.parse import urlparse

parser = argparse.ArgumentParser()
parser.add_argument("url")
parser.add_argument("destination")
parser.add_argument("--sha256", required=True)
parser.add_argument("--size", type=int, required=True)
parser.add_argument("--install", action="store_true")
args = parser.parse_args()

base = Path(os.environ.get(
    "LOCAL_AI_HOME",
    str(Path.home() / ".local/share/local-ai-center")
)).expanduser().resolve()

root = (base / "ComfyUI/models").resolve()
target = (root / args.destination).resolve()

if not target.is_relative_to(root):
    raise SystemExit("Invalid destination")

if urlparse(args.url).scheme != "https":
    raise SystemExit("HTTPS required")

if len(args.sha256) != 64 or any(
    c not in "0123456789abcdef"
    for c in args.sha256.lower()
):
    raise SystemExit("Invalid SHA256")

if args.size <= 0:
    raise SystemExit("Invalid file size")

def checksum(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()

if target.is_symlink():
    raise SystemExit("Unexpected model symbolic link")

if target.exists():
    if (
        target.stat().st_size == args.size
        and checksum(target) == args.sha256.lower()
    ):
        print("ALREADY INSTALLED:", target.name)
        raise SystemExit(0)

    raise SystemExit("Existing file differs. Refusing overwrite.")

parent = root
while not parent.exists():
    parent = parent.parent

free = shutil.disk_usage(parent).free
partial = target.with_name(target.name + ".part")

if partial.is_symlink():
    raise SystemExit("Unexpected partial model symbolic link")

downloaded = partial.stat().st_size if partial.exists() else 0
remaining = max(0, args.size - downloaded)

print("Model:", target.name)
print("Size:", round(args.size / 2**30, 2), "GiB")
print("Free:", round(free / 2**30, 2), "GiB")
print("Remaining:", round(remaining / 2**30, 2), "GiB")

if free < remaining + 2 * 2**30:
    raise SystemExit("Insufficient disk space")

if not args.install:
    print("DRY RUN: no download")
    raise SystemExit(0)

target.parent.mkdir(parents=True, exist_ok=True)

if downloaded < args.size:
    subprocess.run([
        "curl",
        "--fail",
        "--location",
        "--proto", "=https",
        "--proto-redir", "=https",
        "--retry", "3",
        "--continue-at", "-",
        "--output", str(partial),
        args.url
    ], check=True)

if partial.stat().st_size != args.size:
    raise SystemExit("File size mismatch")

if checksum(partial) != args.sha256.lower():
    raise SystemExit("Checksum mismatch")

os.link(partial, target)
partial.unlink()

print("DOWNLOAD VERIFIED:", target)
