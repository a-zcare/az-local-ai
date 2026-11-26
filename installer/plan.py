import argparse
import json
import shutil
import platform
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

profiles = json.loads(
    (ROOT / "configs/profiles.json").read_text()
)

parser = argparse.ArgumentParser(
    description="Local AI Center installation planner"
)

parser.add_argument(
    "profile",
    choices=list(profiles),
    nargs="?",
    default="standard"
)

args = parser.parse_args()
profile = profiles[args.profile]

print("=" * 55)
print("LOCAL AI CENTER")
print("=" * 55)
print("Profile:", args.profile.upper())
print("System:", platform.system())
print("Kernel:", platform.release())
print("WSL:", "microsoft" in platform.release().lower())

print("\nSYSTEM REQUIREMENTS")
print("-" * 55)

for command in ["docker", "ollama", "uv", "git", "curl", "node"]:
    status = "READY" if shutil.which(command) else "MISSING"
    print(f"{command:20} {status}")

free = shutil.disk_usage(Path.home()).free / 2**30

print(f"\nFilesystem free: {free:.1f} GiB")
print("Recommended host RAM:", profile["ram_gb"], "GB")

if "recommended_vram_gb" in profile:
    print("Recommended VRAM:",
          profile["recommended_vram_gb"], "GB")

print("\nDOCKER PROFILES")
for name in profile["docker_profiles"]:
    print(" +", name)

print("\nADDITIONAL COMPONENTS")
for name in profile["components"]:
    print(" +", name)

print("\nOLLAMA MODELS")
for name in profile["ollama_models"]:
    print(" +", name)

print("\nDRY RUN: no installation performed")
