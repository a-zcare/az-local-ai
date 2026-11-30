"""Manual GitHub Release updates for the side-by-side web launcher."""
import argparse
from contextlib import contextmanager
from io import BytesIO
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
import zipfile

REPOSITORY = "a-zcare/az-local-ai"
LATEST = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"
MARKER = ".az-center-web-runtime"
VERSION_FILE = "launcher/web/version.json"
VERSION = re.compile(r"v?(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})(?:-([0-9]{1,8})(?:([a-z]{1,4})([0-9]{0,8}))?)?")
RUNTIME_ID = re.compile(r"runtime\.[A-Za-z0-9_]+")
RELEASE_HOSTS = {"api.github.com", "github.com", "release-assets.githubusercontent.com",
                 "objects.githubusercontent.com"}
MAX_ARCHIVE = 32 * 1024 * 1024
MAX_UNPACKED = 96 * 1024 * 1024
LICENSE_FILES = {"LICENSE", "THIRD_PARTY_LICENSES.md"}
REQUIRED = LICENSE_FILES | {VERSION_FILE, "launcher/web/app.py", "launcher/web/server.py",
            "launcher/web/static/index.html", "launcher/web/static/i18n/en.json",
            "launcher/web/static/i18n/ru.json", "agents/az-agents.sh", "agents/updates.py",
            "launcher/windows/az-agents.ico", "workflows/comfyui/api/fast.json"}


class UpdateError(Exception):
    """JSON error code understood by the web launcher."""


def version_key(value):
    match = VERSION.fullmatch(value) if isinstance(value, str) else None
    if not match:
        raise UpdateError("version")
    major, minor, patch, legacy_build, variant, variant_build = match.groups()
    return (int(major), int(minor), int(patch), legacy_build is None,
            int(legacy_build or 0), variant or "", int(variant_build or 0))


def release_tag(value):
    version_key(value)
    if not value.startswith("v") or "-" in value:
        raise UpdateError("version")
    return value


def runtime_version(runtime):
    marker = runtime / VERSION_FILE
    try:
        return release_tag(json.loads(marker.read_text(encoding="utf-8"))["version"])
    except FileNotFoundError:
        # Installations before the version manifest used a Linux server build number.
        source = (runtime / "launcher/web/server.py").read_text(encoding="utf-8")
        match = re.search(r'^VERSION = "([^"]+)"$', source, re.MULTILINE)
        if match:
            version_key(match[1])
            return match[1]
        raise UpdateError("version") from None
    except (ValueError, TypeError, KeyError):
        raise UpdateError("version") from None


def asset_name(tag):
    return f"AZ-AI-Center-{release_tag(tag)}-web.zip"


def runtime_file(path):
    """Shared packaging and extraction policy for app-owned runtime files."""
    return (str(path) in LICENSE_FILES | {"launcher/windows/az-agents.ico", "workflows/comfyui/api/fast.json"}
            or ((path.parts[:1] == ("agents",) and len(path.parts) > 1
                 or path.parts[:2] == ("launcher", "web") and len(path.parts) > 2)
                and path.suffix in {".py", ".sh", ".ps1", ".js", ".css", ".svg", ".html",
                                    ".json", ".yaml", ".yml", ".md", ".txt"}))


class ReleaseRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urlsplit(newurl)
        if (target.scheme != "https" or target.netloc not in RELEASE_HOSTS):
            raise UpdateError("download")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def download(url, destination, limit):
    deadline = time.monotonic() + 90
    digest = hashlib.sha256()
    try:
        request = Request(url, headers={"User-Agent": "AZ-AI-Center-Web"})
        with build_opener(ReleaseRedirect()).open(request, timeout=15) as response:
            size = 0
            while chunk := response.read1(64 * 1024):
                size += len(chunk)
                if size > limit or time.monotonic() > deadline:
                    raise UpdateError("download")
                destination.write(chunk)
                digest.update(chunk)
    except (OSError, ValueError) as error:
        raise UpdateError("download") from error
    return digest.hexdigest()


def release_info(installed):
    buffer = BytesIO()
    try:
        download(LATEST, buffer, 2 * 1024 * 1024)
    except UpdateError as error:
        if isinstance(error.__cause__, HTTPError) and error.__cause__.code == 404:
            return {"status": "no-release", "installed": installed}
        raise
    try:
        release = json.loads(buffer.getvalue())
        tag = release_tag(release["tag_name"])
        notes = release.get("body") or ""
        if not isinstance(notes, str):
            raise ValueError("release notes")
        names = {asset["name"] for asset in release["assets"]}
    except (KeyError, TypeError, ValueError, UpdateError) as error:
        raise UpdateError("release") from error
    name = asset_name(tag)
    newer = version_key(tag) > version_key(installed)
    status = ("current" if not newer else "available" if {name, name + ".sha256"} <= names
              else "no-package")
    return {"status": status, "installed": installed, "latest": tag, "notes": notes[:65536]}


def fetch_archive(tag, folder):
    name = asset_name(tag)
    base = f"https://github.com/{REPOSITORY}/releases/download/{tag}/{name}"
    checksum = folder / "checksum"
    with checksum.open("wb") as stream:
        download(base + ".sha256", stream, 1024)
    match = re.fullmatch(rb"([a-fA-F0-9]{64}) [ *]" + re.escape(name.encode("ascii")) + rb"\r?\n?",
                         checksum.read_bytes())
    if not match:
        raise UpdateError("checksum")
    archive = folder / name
    with archive.open("wb") as stream:
        actual = download(base, stream, MAX_ARCHIVE)
    if actual != match[1].decode("ascii").lower():
        raise UpdateError("checksum")
    return archive


def unpack(archive, staged):
    try:
        with zipfile.ZipFile(archive) as bundle:
            entries = bundle.infolist()
            names = {entry.filename for entry in entries}
            if (len(entries) != len(names) or len(entries) > 2000 or not REQUIRED <= names
                    or sum(entry.file_size for entry in entries) > MAX_UNPACKED):
                raise UpdateError("archive")
            for entry in entries:
                name = entry.filename
                path = PurePosixPath(name)
                kind = stat.S_IFMT(entry.external_attr >> 16)
                if (name != entry.orig_filename or not re.fullmatch(r"[a-zA-Z0-9_./-]+", name)
                        or path.is_absolute() or path.as_posix() != name or ".." in path.parts
                        or not runtime_file(path) or kind not in (0, stat.S_IFREG)):
                    raise UpdateError("archive")
            for entry in entries:
                target = staged / entry.filename
                target.parent.mkdir(parents=True, exist_ok=True)
                with bundle.open(entry) as source, target.open("xb") as output:
                    shutil.copyfileobj(source, output)
                target.chmod(0o700 if target.suffix == ".sh" else 0o600)
    except (OSError, zipfile.BadZipFile, RuntimeError, NotImplementedError, ValueError) as error:
        raise UpdateError("archive") from error


def verify_runtime(runtime, version, scratch):
    """Start only a disposable loopback server and verify the bundled CLI loads."""
    # No owner environment, runner, config, profile, or user site packages in the probe.
    env = {"PATH": os.defpath, "HOME": str(scratch), "XDG_CONFIG_HOME": str(scratch / "config"),
           "AZ_CENTER_ROOT": str(runtime), "PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1"}
    try:
        for root in (runtime / "agents", runtime / "launcher/web"):
            for source in root.rglob("*.py"):
                compile(source.read_bytes(), str(source), "exec")
        subprocess.run(["bash", str(runtime / "agents/az-agents.sh"), "ui", "--help"],
                       env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       check=True, timeout=10)
        with subprocess.Popen([sys.executable, str(runtime / "launcher/web/server.py"), "serve", "--port", "0"],
                              env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as process:
            try:
                record = scratch / "config/az-agents/ui-server.json"
                deadline = time.monotonic() + 10
                while process.poll() is None and time.monotonic() < deadline:
                    if record.is_file():
                        port = json.loads(record.read_text())["port"]
                        with build_opener(ProxyHandler({})).open(f"http://127.0.0.1:{port}/api/health",
                                                                 timeout=2) as response:
                            if json.load(response) == {"ok": True, "app": "az-ai-center-web", "version": version}:
                                return
                        break
                    time.sleep(0.05)
            finally:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()
    except (OSError, ValueError, KeyError, SyntaxError, subprocess.SubprocessError) as error:
        raise UpdateError("health") from error
    raise UpdateError("health")


class Installation:
    def __init__(self, root):
        self.root = root.resolve()
        self.link = self.root / "current"

    def managed_runtime(self, identifier):
        path = self.root / identifier
        marker = path / MARKER
        if (RUNTIME_ID.fullmatch(identifier) and path.is_dir() and not path.is_symlink()
                and marker.is_file() and not marker.is_symlink()):
            return path
        raise UpdateError("runtime")

    def current(self):
        try:
            active = self.link.resolve(strict=True)
        except (OSError, RuntimeError):
            raise UpdateError("runtime") from None
        if not self.link.is_symlink() or active.parent != self.root:
            raise UpdateError("runtime")
        return self.managed_runtime(active.name)

    def list(self):
        try:
            active = self.current()
            installed = runtime_version(active)
        except (OSError, UpdateError):
            return {"status": "no-runtime", "installed": None, "versions": []}
        versions = []
        for path in self.root.glob("runtime.*"):
            try:
                version = runtime_version(self.managed_runtime(path.name))
            except (OSError, UpdateError):
                continue
            versions.append({"id": path.name, "version": version, "active": path == active})
        versions.sort(key=lambda item: (item["active"], version_key(item["version"]), item["id"]), reverse=True)
        return {"status": "ready", "installed": installed, "versions": versions}

    @contextmanager
    def transaction(self):
        import fcntl

        self.current()
        flags = os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW
        with os.fdopen(os.open(self.root.with_suffix(".lock"), flags, 0o600), "wb") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise UpdateError("busy") from None
            with tempfile.TemporaryDirectory(prefix=".update-", dir=self.root, ignore_cleanup_errors=True) as temp:
                yield Path(temp)

    def activate(self, runtime, scratch):
        pending = scratch / "next"
        pending.symlink_to(runtime)
        os.replace(pending, self.link)

    def apply(self, tag):
        tag = release_tag(tag)
        with self.transaction() as work:
            if version_key(tag) <= version_key(runtime_version(self.current())):
                raise UpdateError("not-newer")
            archive = fetch_archive(tag, work)
            staged = work / "runtime"
            unpack(archive, staged)
            if runtime_version(staged) != tag:
                raise UpdateError("version")
            verify_runtime(staged, tag, work / "probe")
            (staged / MARKER).touch()
            target = Path(tempfile.mkdtemp(prefix="runtime.", dir=self.root))
            try:
                os.replace(staged, target)
                self.activate(target, work)
            except OSError:
                shutil.rmtree(target)
                raise
        return {"status": "updated", "installed": tag, "restart_required": True}

    def rollback(self, identifier):
        with self.transaction() as work:
            target = self.managed_runtime(identifier)
            if target == self.current():
                raise UpdateError("already-active")
            version = runtime_version(target)
            verify_runtime(target, version, work / "probe")
            self.activate(target, work)
        return {"status": "rolled-back", "installed": version, "restart_required": True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("list")
    commands.add_parser("check")
    commands.add_parser("apply").add_argument("tag")
    commands.add_parser("rollback").add_argument("runtime")
    args = parser.parse_args()
    data = Path(os.getenv("XDG_DATA_HOME", Path.home() / ".local/share"))
    os.umask(0o077)
    installation = Installation(data / "az-ai-center/web")
    try:
        if args.action == "list":
            result = installation.list()
        elif args.action == "check":
            result = release_info(runtime_version(installation.current()))
        elif args.action == "apply":
            result = installation.apply(args.tag)
        else:
            result = installation.rollback(args.runtime)
    except (UpdateError, OSError) as error:
        print(json.dumps({"error": str(error) if isinstance(error, UpdateError) else "filesystem"}))
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
