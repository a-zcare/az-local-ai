#!/usr/bin/env python3

import argparse
import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent

BASE = Path(os.environ.get(
    "LOCAL_AI_HOME",
    str(Path.home() / ".local/share/local-ai-center")
)).expanduser().resolve()

TARGET = BASE / "ComfyUI"

parser = argparse.ArgumentParser()
parser.add_argument("--install", action="store_true")
parser.add_argument("--resume", action="store_true")
args = parser.parse_args()

versions = json.loads(
    (ROOT / "configs/comfyui-versions.lock.json").read_text()
)

def run(*cmd):
    subprocess.run(cmd, check=True)

print("Installation directory:", TARGET)

for name, config in versions.items():
    url = config["repository"]
    commit = config["commit"]
    parsed = urlparse(url)

    if (
        parsed.scheme != "https"
        or parsed.netloc != "github.com"
        or not re.fullmatch(r"[A-Za-z0-9_-]+", name)
        or not re.fullmatch(r"[a-f0-9]{40}", commit)
    ):
        raise SystemExit("Invalid repository configuration")

    print(f"{name}: {commit[:12]}")

if not args.install:
    print("DRY RUN: no changes made")
    raise SystemExit(0)

for cmd in ("git", "uv"):
    if not shutil.which(cmd):
        raise SystemExit(f"Missing dependency: {cmd}")

if TARGET.exists() and not args.resume:
    raise SystemExit(
        "Target already exists. Refusing to overwrite."
    )

BASE.mkdir(parents=True, exist_ok=True)

for name, config in versions.items():
    destination = (
        TARGET if name == "ComfyUI"
        else TARGET / "custom_nodes" / name
    )

    destination.parent.mkdir(parents=True, exist_ok=True)

    if destination.exists():
        result = subprocess.check_output(
            ["git", "-C", str(destination), "remote", "get-url", "origin"], text=True
        ).strip()
        if result != config["repository"]:
            raise SystemExit(f"Unexpected repository: {destination}")
    else:
        run("git", "clone", config["repository"], str(destination))

    actual = subprocess.check_output(
        ["git", "-C", str(destination), "rev-parse", "HEAD"], text=True
    ).strip()
    if actual != config["commit"]:
        run("git", "-C", str(destination), "checkout", "--detach", config["commit"])

if not (TARGET / ".venv/bin/python").exists():
    run("uv", "venv", "--python", "3.12", str(TARGET / ".venv"))

python = str(TARGET / ".venv/bin/python")

run(
    "uv", "pip", "install",
    "--python", python,
    "-r", str(TARGET / "requirements.txt")
)

for folder in (TARGET / "custom_nodes").iterdir():
    requirements = folder / "requirements.txt"

    if requirements.is_file():
        run(
            "uv", "pip", "install",
            "--python", python,
            "-r", str(requirements)
        )

run("uv", "pip", "check", "--python", python)

print("ComfyUI installation completed.")
print("Models must be installed separately.")
