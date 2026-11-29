"""Verify Ollama blobs and copy official manifests from an existing model store."""
import hashlib
import json
import os
import re
import shutil
import urllib.request
from pathlib import Path

MODELS = {"qwen3:1.7b": 2, "qwen3:4b": 4, "qwen3:8b": 6, "bge-m3:latest": 2}
REGISTRY = "registry.ollama.ai"


def manifest_path(root, model):
    name, tag = model.split(":")
    return root / "manifests" / REGISTRY / "library" / name / tag


def initialize(root):
    (root / "blobs").mkdir(parents=True, exist_ok=True, mode=0o755)
    for model in MODELS:
        manifest_path(root, model).parent.mkdir(parents=True, exist_ok=True, mode=0o755)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def references(manifest):
    data = json.loads(manifest)
    if data.get("schemaVersion") != 2:
        raise ValueError("Unsupported Ollama manifest")
    for descriptor in [data["config"], *data["layers"]]:
        value = descriptor["digest"]
        size = descriptor["size"]
        if not re.fullmatch(r"sha256:[a-f0-9]{64}", value) or not isinstance(size, int) or size < 0:
            raise ValueError("Invalid Ollama blob descriptor")
        yield value.split(":")[1], size


def blob(root, sha):
    path = root / "blobs" / f"sha256-{sha}"
    if path.is_symlink() or not path.resolve().is_relative_to(root.resolve()):
        raise ValueError("Unexpected Ollama blob location")
    return path


def check(path, sha, size):
    if not path.is_file() or path.stat().st_size != size or digest(path) != sha:
        raise ValueError(f"Invalid Ollama SHA256 or size: {path.name}")


def verify(root, model):
    manifest = manifest_path(root, model)
    for sha, size in references(manifest.read_bytes()):
        check(blob(root, sha), sha, size)
    print(f"Ollama blobs verified: {model}", flush=True)


def import_model(root, source, model, check_host_space):
    origin = Path(source).expanduser().resolve(strict=True)
    if origin == root.resolve():
        raise ValueError("Choose a different Ollama models directory")
    current = manifest_path(root, model)
    if current.exists():
        verify(root, model)
        return
    name, tag = model.split(":")
    url = f"https://{REGISTRY}/v2/library/{name}/manifests/{tag}"
    with urllib.request.urlopen(url, timeout=30) as response:
        official = response.read(2**20 + 1)
    source_manifest = manifest_path(origin, model).resolve(strict=True)
    if (not source_manifest.is_relative_to(origin) or source_manifest.stat().st_size > 2**20
            or hashlib.sha256(source_manifest.read_bytes()).digest() != hashlib.sha256(official).digest()):
        raise ValueError("Local manifest does not match the official Ollama tag")
    items = list(dict(references(official)).items())
    missing = [(sha, size) for sha, size in items if not blob(root, sha).exists()]
    needed = sum(size for _, size in missing)
    if needed:
        check_host_space(needed)
    if shutil.disk_usage(root).free < needed + 2 * 2**30:
        raise RuntimeError("Insufficient disk space for Ollama model import")
    for sha, size in items:
        target = blob(root, sha)
        if target.exists():
            check(target, sha, size)
            continue
        path = blob(origin, sha)
        check(path, sha, size)
        partial = target.with_suffix(".import")
        if partial.is_symlink():
            raise ValueError("Unexpected symbolic link")
        shutil.copyfile(path, partial)
        check(partial, sha, size)
        os.link(partial, target)
        partial.unlink()
    partial = current.with_suffix(".import")
    if partial.is_symlink():
        raise ValueError("Unexpected symbolic link")
    with partial.open("wb") as stream:
        stream.write(official)
    partial.replace(current)
    print(f"Ollama model imported: {model}", flush=True)
