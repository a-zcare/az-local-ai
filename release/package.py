"""Build a reproducible installer ZIP from an exact Git revision."""
import argparse
import hashlib
import json
import re
import stat
import subprocess
import sys
import zipfile
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agents"))
DOCUMENTS = {"README.md", "README.ru.md", "INSTALL.md", "TROUBLESHOOTING.md",
             "SECURITY.md", "FAQ.md", "CHANGELOG.md", "LICENSE", "THIRD_PARTY_LICENSES.md", "RELEASE_READINESS.md"}
ROOT_FILES = DOCUMENTS | {"Install-LocalAI.cmd", "install.sh", "compose.yaml", ".env.example"}
PREFIXES = {"release", "installer", "configs", "integrations", "launcher", "models", "scripts", "workflows"}
SUFFIXES = {".ps1", ".py", ".sh", ".vbs", ".json", ".yaml", ".yml", ".txt", ".html"}
SENSITIVE = re.compile(r"(?i)(auth\.json|credentials\.json|\.env(?!\.example)|"
                       r"\.(?:key|pem|token|sqlite3?|db|safetensors|gguf|pth|pt|bin|wav)$)")
SECRET_PATTERNS = (
    re.compile(rb"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----"),
    re.compile(rb"(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,})"),
    re.compile(rb"(?<![\w-])sk-(?:proj-|svcacct-)?[A-Za-z0-9_-]{26,}"),
    re.compile(rb"AKIA[0-9A-Z]{16}"),
    re.compile(rb"(?im)^\s*(?:WEBUI_SECRET_KEY|SEARXNG_SECRET|N8N_ENCRYPTION_KEY|OPENAI_API_KEY)\s*=\s*[A-Za-z0-9_-]{20,}\s*$"),
)


def git(*args):
    return subprocess.check_output(["git", "-C", str(ROOT), *args])


def forbidden(path):
    return any(SENSITIVE.search(part) or part in {
        ".git", "__pycache__", ".venv", "node_modules", "secrets", "workspace", "data", "logs",
    } or part.endswith("-env") for part in path.parts)


def scan(path, content):
    if any(expression.search(content) for expression in SECRET_PATTERNS):
        raise ValueError(f"Potential credential in {path}")


def selected(path):
    return str(path) in ROOT_FILES or str(path) == "tests/windows-vm-release.ps1" or (
        len(path.parts) > 1 and path.parts[0] in PREFIXES and path.suffix in SUFFIXES
        and str(path) != "release/package.py" and not forbidden(path)
    )


def files(revision, include=selected):
    content = {}
    for record in git("ls-tree", "-rz", revision).split(b"\0"):
        if not record:
            continue
        metadata, raw = record.split(b"\t", 1)
        mode, kind, blob = metadata.decode().split()
        path = PurePosixPath(raw.decode())
        if forbidden(path):
            raise ValueError(f"Sensitive-looking tracked path: {path}")
        if kind != "blob" or mode not in {"100644", "100755"}:
            raise ValueError(f"Unexpected tracked entry: {path}")
        data = git("cat-file", "blob", blob)
        scan(path, data)
        if include(path):
            content[str(path)] = data
    return content


def add(archive, path, content):
    entry = zipfile.ZipInfo(path, date_time=(2026, 1, 1, 0, 0, 0))
    entry.external_attr = (stat.S_IFREG | 0o644) << 16
    archive.writestr(entry, content, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)


def build_web(revision, output):
    from updates import REQUIRED, VERSION_FILE, asset_name, runtime_file

    content = files(revision, runtime_file)
    if missing := REQUIRED - content.keys():
        raise ValueError(f"Missing web release files: {sorted(missing)}")
    output.mkdir(parents=True, exist_ok=True)
    path = output / asset_name(json.loads(content[VERSION_FILE])["version"])
    with zipfile.ZipFile(path, "w") as archive:
        for name, data in sorted(content.items()):
            add(archive, name, data)
    with zipfile.ZipFile(path) as archive:
        if archive.testzip() is not None or set(archive.namelist()) != content.keys():
            raise RuntimeError("Invalid web release archive")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    path.with_name(path.name + ".sha256").write_text(f"{digest}  {path.name}\n", encoding="ascii")
    print(path)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--revision", default="HEAD")
    parser.add_argument("--output", type=Path, default=ROOT / "dist")
    parser.add_argument("--scan-only", action="store_true")
    parser.add_argument("--web", action="store_true", help="Build the separate web launcher update ZIP")
    args = parser.parse_args()
    revision = git("rev-parse", "--verify", f"{args.revision}^{{commit}}").decode().strip()
    if args.web and not args.scan_only:
        return build_web(revision, args.output)
    content = files(revision)
    print(f"Tracked content scan passed for {revision[:12]}")
    if args.scan_only:
        return
    if missing := ROOT_FILES - content.keys():
        raise ValueError(f"Missing release files: {sorted(missing)}")
    metadata = json.loads(content["release/metadata.json"])
    version = metadata["version"]
    if not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+(?:-[a-z0-9.]+)?", version):
        raise ValueError("Unsupported release version")
    sequence = metadata["sequence"]
    if type(sequence) is not int or sequence < 1:
        raise ValueError("Invalid release build number")
    manifest = {**metadata, "commit": revision,
                "files": {name: hashlib.sha256(data).hexdigest() for name, data in sorted(content.items())}}
    args.output.mkdir(parents=True, exist_ok=True)
    output = args.output / f"Local-AI-Center-{version}-build.{sequence}-Windows-WSL2.zip"
    with zipfile.ZipFile(output, "w") as archive:
        for path, data in sorted(content.items()):
            add(archive, path, data)
        add(archive, "release-manifest.json", (json.dumps(manifest, indent=2) + "\n").encode())
    with zipfile.ZipFile(output) as archive:
        if archive.testzip() is not None or set(archive.namelist()) != content.keys() | {"release-manifest.json"}:
            raise RuntimeError("Invalid release archive")
    digest = hashlib.sha256(output.read_bytes()).hexdigest()
    output.with_name(output.name + ".sha256").write_text(f"{digest}  {output.name}\n", encoding="ascii")
    (args.output / "release-feed.json").write_text(json.dumps(
        {**metadata, "commit": revision, "asset": output.name, "sha256": digest}, indent=2
    ) + "\n", encoding="ascii")
    print(output)


if __name__ == "__main__":
    main()
