"""Local, opt-in snapshots for az-agents and the launcher scheduler."""
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from uuid import uuid4

import accounts
import doctor
from status import runner_homes

SOURCES = ("github", "settings", "queue", "folders")
SNAPSHOT = re.compile(r"az-backup-\d{8}T\d{6}\.\d{6}Z-[0-9a-f]{8}")
REPOSITORY = re.compile(r"[A-Za-z\d-]+/[A-Za-z\d_.-]+", re.ASCII)
TIME = re.compile(r"(?:[01]\d|2[0-3]):[0-5]\d", re.ASCII)
PRIVATE_NAMES = re.compile(
    r"^(?:\.(?:netrc|npmrc|pgpass|pypirc|git-credentials)|\.env(?:\..*)?|ui-token|ui-server\.json|id_(?:rsa|ecdsa|ed25519)(?:\..*)?|"
    r".*(?:secret|credential|token|password|passwd).*|.*\.(?:pem|key|p12|pfx|kdbx))$", re.I
)
CONFIG_FILES = ("config", "agents.json", "ui.json", "roles.json", "settings.json", "accounts.json",
                "backup.json", "skills.json", "secrets.env", "ui-token")
QUEUE_DIRS = ("pending", "done", "failed", "logs", "scenarios", "inbox")
QUEUE_STATE = ("queue-state.json", "runner.conf")


class BackupError(ValueError):
    pass


def config_dir():
    return Path(os.getenv("XDG_CONFIG_HOME", Path.home() / ".config")) / "az-agents"


def state_dir():
    return Path(os.getenv("XDG_STATE_HOME", Path.home() / ".local/state")) / "az-agents/backups"


def command(argv, *, timeout=1800, env=None, code="command"):
    try:
        return subprocess.run(argv, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, text=True, encoding="utf-8", timeout=timeout, check=True).stdout
    except (OSError, subprocess.SubprocessError, UnicodeError):
        raise BackupError(code) from None


def absolute(value):
    if not isinstance(value, str) or len(value) > 4096 or any(ord(c) < 32 for c in value):
        raise BackupError("path")
    if os.getenv("WSL_DISTRO_NAME") and re.match(r"^[a-z]:[\\/]", value, re.I):
        value = command(["wslpath", "-u", value], timeout=5, code="path").rstrip("\n")
    path = Path(value).expanduser()
    if not path.is_absolute():
        raise BackupError("path")
    return path.resolve()


def desktop():
    if os.getenv("WSL_DISTRO_NAME"):
        try:
            value = command(["powershell.exe", "-NoProfile", "-Command",
                             "[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
                             "[Environment]::GetFolderPath('DesktopDirectory')"], timeout=5, code="path").strip()
            if value:
                return absolute(value)
        except BackupError:
            pass
    if shutil.which("xdg-user-dir"):
        value = command(["xdg-user-dir", "DESKTOP"], timeout=5, code="path").strip()
        if value and Path(value) != Path.home():
            return absolute(value)
    return Path.home() / "Desktop"


def read(path, fallback):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return fallback


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, name = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(data, stream, ensure_ascii=False)
            stream.write("\n")
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def validate(data):
    if (not isinstance(data, dict) or data.keys() != {
            "enabled", "sources", "folders", "destination", "schedule", "time", "weekday", "keep", "secrets"}
            or type(data["enabled"]) is not bool or type(data["secrets"]) is not bool
            or not isinstance(data["sources"], list) or any(x not in SOURCES for x in data["sources"])
            or not isinstance(data["folders"], list) or len(data["folders"]) > 100
            or data["schedule"] not in ("manual", "daily", "weekly")
            or not isinstance(data["time"], str) or not TIME.fullmatch(data["time"])
            or type(data["weekday"]) is not int or not 0 <= data["weekday"] <= 6
            or type(data["keep"]) is not int or not 1 <= data["keep"] <= 365):
        raise BackupError("request")
    if data["enabled"] and (not data["sources"] or ("folders" in data["sources"] and not data["folders"])):
        raise BackupError("sources")
    destination = absolute(data["destination"])
    if destination == Path(destination.anchor):
        raise BackupError("path")
    return dict(data, destination=str(destination), folders=list(dict.fromkeys(str(absolute(p)) for p in data["folders"])),
                sources=list(dict.fromkeys(data["sources"])))


def settings():
    data = read(config_dir() / "backup.json", None)
    if data is not None:
        return validate(data)
    return {"enabled": False, "sources": ["settings"], "folders": [],
            "destination": str(desktop() / "AZ-Backups"), "schedule": "manual",
            "time": "02:00", "weekday": 0, "keep": 7, "secrets": False}


@contextmanager
def lock():
    state_dir().mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(state_dir() / "lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "rb") as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise BackupError("busy") from None
        yield


def files(root, *, skip=None, strict=False):
    for base, dirs, names in os.walk(root, onerror=_raise):
        base = Path(base)
        for name in sorted(dirs + names):
            path = base / name
            mode = path.lstat().st_mode
            if stat.S_ISDIR(mode):
                if skip and skip(name) and name in dirs:
                    dirs.remove(name)
            elif stat.S_ISREG(mode):
                if not (skip and skip(name)):
                    yield path
            elif strict:
                raise BackupError("integrity")


def _raise(error):
    raise error


def copy_file(source, target, include_secrets, known, *, redact=False):
    if not include_secrets and PRIVATE_NAMES.fullmatch(source.name):
        return False
    fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            return False
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if include_secrets:
            with target.open("xb") as out:
                shutil.copyfileobj(stream, out)
            return True
        # Text only in filtered snapshots. Inspect one file at a time and skip opaque inputs.
        data = stream.read(32 * 1024 * 1024 + 1)
        if b"\0" in data or len(data) > 32 * 1024 * 1024:
            return False
        try:
            value = data.decode("utf-8")
        except UnicodeDecodeError:
            return False
        filtered = value
        for secret in known:
            filtered = filtered.replace(secret, "[secret]")
        for pattern, replacement in doctor.PATTERNS:
            if replacement in ("[email]", "[long value]"):
                continue
            filtered = pattern.sub(replacement, filtered)
        if filtered != value and not redact:
            raise BackupError("secret-found")
        target.write_text(filtered, encoding="utf-8", newline="")
        return True


def copy_tree(source, target, include_secrets, known, *, redact=False):
    def skip(name):
        return name.casefold() == ".git" or (not include_secrets and (
            PRIVATE_NAMES.fullmatch(name) or any(secret in name for secret in known)))

    target.mkdir(parents=True, exist_ok=True, mode=0o700)
    return sum(copy_file(path, target / path.relative_to(source), include_secrets, known, redact=redact)
               for path in files(source, skip=skip))


def git_environment():
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    return env | {"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_TERMINAL_PROMPT": "0",
                  "GH_PROMPT_DISABLED": "1", "GH_HOST": "github.com"}


def git(repo, *args):
    return command(["git", "-C", str(repo), *args], env=git_environment(), code="git")


def scan(target, kind, known):
    executable = shutil.which("gitleaks")
    if not executable:
        raise BackupError("scanner-missing")
    with tempfile.TemporaryDirectory() as folder:
        config = Path(folder) / "scan.toml"
        rules = "[extend]\nuseDefault = true\n"
        for index, value in enumerate(known):
            if "\n" in value or "\r" in value:
                continue
            # Quoting for Go regular expressions, then for a TOML basic string.
            pattern = re.sub(r"([.\\+*?()|\[\]{}^$])", r"\\\1", value)
            rules += f'[[rules]]\nid = "az-local-{index}"\nregex = {json.dumps(pattern, ensure_ascii=False)}\n'
        config.write_text(rules, encoding="utf-8")
        env = {key: value for key, value in git_environment().items() if not key.startswith("GITLEAKS_")}
        args = ["--log-opts=--all --full-history -m"] if kind == "git" else []
        proc = subprocess.run([executable, kind, "--config", str(config), "--gitleaks-ignore-path", folder,
                               "--ignore-gitleaks-allow", "--redact=100", "--exit-code", "23", *args, str(target)],
                              env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, timeout=1800)
        if proc.returncode:
            raise BackupError("secret-found" if proc.returncode == 23 else "scanner-failed")


def github_repositories():
    environment = git_environment()
    login = command(["gh", "api", "--hostname", "github.com", "user", "--jq", ".login"],
                    env=environment, code="github").strip()
    names = command(["gh", "api", "--hostname", "github.com", "--paginate",
                     "user/repos?affiliation=owner&visibility=all&per_page=100", "--jq", ".[].full_name"],
                    env=environment, code="github").splitlines()
    if not login or any(not REPOSITORY.fullmatch(name) or name.split("/")[0].casefold() != login.casefold()
                        or name.split("/")[1] in (".", "..") for name in names):
        raise BackupError("github")
    return sorted(set(names))


def mirror(name, target, include_secrets, known):
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    command(["git", "-c", "credential.helper=!gh auth git-credential", "clone", "--mirror", "--template=",
             f"https://github.com/{name}.git", str(target)], env=git_environment(), code="git")
    if not include_secrets:
        scan(target, "git", known)
    if git(target, "for-each-ref").strip():
        git(target, "bundle", "create", str(target.with_suffix(".bundle")), "--all")


def contents(payload):
    hashes = []
    size = 0
    for path in sorted(files(payload, strict=True)):
        name = path.relative_to(payload.parent).as_posix()
        if any(char in name for char in "\r\n\\"):
            raise BackupError("path")
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
                size += len(chunk)
        hashes.append(f"{digest.hexdigest()}  {name}\n")
    return "".join(hashes), size


def verify(snapshot):
    manifest = snapshot / "SHA256SUMS"
    payload = snapshot / "data"
    if (manifest.is_symlink() or payload.is_symlink() or not manifest.is_file() or not payload.is_dir()
            or manifest.read_text(encoding="utf-8") != contents(payload)[0]):
        raise BackupError("integrity")
    github = payload / "github"
    if github.exists():
        for repo in github.glob("*/*.git"):
            bundle = repo.with_suffix(".bundle")
            if git(repo, "for-each-ref").strip():
                if not bundle.is_file():
                    raise BackupError("integrity")
                git(repo, "bundle", "verify", str(bundle))
    return {"status": "verified"}


def snapshot_info(path):
    if not SNAPSHOT.fullmatch(path.name) or path.is_symlink() or not path.is_dir():
        return None
    marker = path / "snapshot.json"
    if marker.is_symlink() or not marker.is_file():
        return None
    try:
        data = read(marker, {})
    except (OSError, ValueError):
        return None
    if (not isinstance(data, dict) or data.get("format") != 1 or data.get("id") != path.name
            or type(data.get("size")) is not int or type(data.get("secrets")) is not bool):
        return None
    return data


def snapshots(root):
    return [info for path in sorted(root.iterdir(), reverse=True) if (info := snapshot_info(path))] if root.is_dir() else []


def isolated(root, source):
    source = source.resolve()
    if root.is_relative_to(source) or source.is_relative_to(root):
        raise BackupError("overlap")


def known_secrets():
    values = set(doctor.known_secrets())
    try:
        values.update(value for value, _ in accounts.read_keys(config_dir() / "secrets.env").values())
    except (OSError, ValueError):
        pass
    return sorted(values, key=len, reverse=True)


def capture(data, payload, root):
    include = data["secrets"]
    known = [] if include else known_secrets()
    sources = data["sources"]
    if "settings" in sources:
        source = config_dir()
        isolated(root, source)
        for name in CONFIG_FILES:
            path = source / name
            if path.is_file() and not path.is_symlink():
                copy_file(path, payload / "settings" / name, include, known, redact=True)
    if "queue" in sources:
        for index, source in enumerate(runner_homes(), 1):
            isolated(root, source)
            target = payload / "queue" / f"{index}-{source.name}"
            for name in QUEUE_DIRS:
                path = source / name
                if path.is_dir() and not path.is_symlink():
                    copy_tree(path, target / name, include, known, redact=True)
            for name in QUEUE_STATE:
                path = source / "state" / name
                if path.is_file() and not path.is_symlink() and not path.parent.is_symlink():
                    copy_file(path, target / "state" / name, include, known, redact=True)
        state = state_dir().parent
        logs = Path(os.getenv("AZ_LOG_DIR", state / "logs"))
        isolated(root, logs)
        if logs.is_dir() and not logs.is_symlink():
            copy_tree(logs, payload / "logs", include, known, redact=True)
        if (state / "ui-server.log").is_file() and not (state / "ui-server.log").is_symlink():
            copy_file(state / "ui-server.log", payload / "logs/ui-server.log", include, known, redact=True)
    if "folders" in sources:
        for index, value in enumerate(data["folders"], 1):
            source = Path(value)
            isolated(root, source)
            if not source.is_dir():
                raise BackupError("source-missing")
            target = payload / "folders" / f"{index}-{source.name}"
            copy_tree(source, target, include, known)
    if not include and any(payload.iterdir()):
        scan(payload, "dir", known)
    if "github" in sources:
        (payload / "github").mkdir()
        for name in github_repositories():
            mirror(name, payload / "github" / (name + ".git"), include, known)


def prune(root, keep):
    removed = []
    for entry in snapshots(root)[keep:]:
        shutil.rmtree(root / entry["id"])
        removed.append(entry["id"])
    return removed


def create(data):
    root = Path(data["destination"])
    for source in (config_dir(), state_dir().parent, *runner_homes(), *(Path(p) for p in data["folders"]
                                                                      if "folders" in data["sources"])):
        isolated(root, source)
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    ident = datetime.now(timezone.utc).strftime("az-backup-%Y%m%dT%H%M%S.%fZ-") + uuid4().hex[:8]
    # Inspect incoming content on the private local state filesystem before copying
    # anything to a destination that may be shared, removable, or synchronized.
    with tempfile.TemporaryDirectory(prefix=".az-capture-", dir=state_dir()) as folder:
        stage = Path(folder) / ident
        payload = stage / "data"
        payload.mkdir(parents=True, mode=0o700)
        capture(data, payload, root)
        checksums, size = contents(payload)
        (stage / "SHA256SUMS").write_text(checksums, encoding="utf-8")
        info = {"format": 1, "id": ident, "size": size, "secrets": data["secrets"]}
        write(stage / "snapshot.json", info)
        with tempfile.TemporaryDirectory(prefix=".az-staging-", dir=root) as publish:
            staged = shutil.copytree(stage, Path(publish) / ident)
            verify(staged)
            staged.rename(root / ident)
    try:
        return {"id": ident, "removed": prune(root, data["keep"])}
    except OSError:
        return {"id": ident, "warning": "retention"}


def restore(snapshot, raw_target):
    verify(snapshot)
    target = absolute(raw_target)
    isolated(snapshot.parent, target)
    for source in [config_dir(), state_dir().parent, *runner_homes()]:
        isolated(target, source)
    if not target.parent.is_dir():
        raise BackupError("path")
    try:
        target.mkdir(mode=0o700)
    except FileExistsError:
        raise BackupError("exists") from None
    try:
        shutil.copytree(snapshot / "data", target / "data")
        shutil.copyfile(snapshot / "SHA256SUMS", target / "SHA256SUMS")
        verify(target)
    except (OSError, ValueError):
        shutil.rmtree(target)
        raise
    return {"status": "restored", "destination": str(target)}


def due(data, now):
    mode = data["schedule"]
    if (mode == "manual" or now.strftime("%H:%M") < data["time"]
            or (mode == "weekly" and now.weekday() != data["weekday"])):
        return None
    return now.date().isoformat()


def run_backup(data, path, *, scheduled):
    if not data["enabled"]:
        if scheduled:
            return {"status": "idle"}
        raise BackupError("disabled")
    state = read(path, {})
    if scheduled:
        slot = due(data, datetime.now())
        if not slot or slot == state.get("slot"):
            return {"status": "idle"}
        state["slot"] = slot
    started = datetime.now().astimezone().isoformat()
    # Record the attempt before taking a snapshot, so restarts do not rerun the same slot.
    state["last"] = {"status": "running", "at": started, "scheduled": scheduled}
    write(path, state)
    try:
        outcome = {"status": "created", **create(data)}
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        outcome = {"status": "failed", "error": str(error) if isinstance(error, BackupError) else "io"}
    state["last"] = outcome | {"at": started, "scheduled": scheduled}
    write(path, state)
    return outcome


def action(name, request):
    state = state_dir() / "status.json"
    if name == "status":
        last = read(state, {}).get("last")
        if last and last.get("status") == "running":
            try:
                with lock():
                    last = read(state, {}).get("last")
                    if last and last.get("status") == "running":
                        last = last | {"status": "failed", "error": "interrupted"}
            except BackupError:
                pass
        return {"last": last}
    if name == "list":
        data = settings()
        return {"settings": data, "snapshots": snapshots(Path(data["destination"])), **action("status", {})}
    if name == "tick":
        if not (config_dir() / "backup.json").is_file():
            return {"status": "idle"}
        data = settings()
        if not data["enabled"] or not due(data, datetime.now()):
            return {"status": "idle"}
    with lock():
        data = settings()
        root = Path(data["destination"])
        if name == "configure":
            confirmed = request.pop("confirm_secrets", False)
            next_data = validate(request)
            if next_data["secrets"] and not data["secrets"] and confirmed is not True:
                raise BackupError("consent")
            for source in (config_dir(), state_dir().parent, *runner_homes()):
                isolated(Path(next_data["destination"]), source)
            write(config_dir() / "backup.json", next_data)
            return {"status": "saved", "settings": next_data}
        if name in ("run", "tick"):
            return run_backup(data, state, scheduled=name == "tick")
        if name == "prune" and request == {"confirmed": True}:
            return {"status": "pruned", "removed": prune(root, data["keep"])}
        ident = request.get("id")
        if not isinstance(ident, str) or not SNAPSHOT.fullmatch(ident) or not snapshot_info(root / ident):
            raise BackupError("snapshot")
        if name == "verify" and request.keys() == {"id"}:
            return verify(root / ident)
        if name == "restore" and request.keys() == {"id", "destination"}:
            return restore(root / ident, request["destination"])
        raise BackupError("request")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("list", "status", "configure", "run", "tick", "verify", "restore", "prune"))
    args = parser.parse_args()
    os.umask(0o077)
    try:
        request = json.load(sys.stdin) if args.action in ("configure", "verify", "restore", "prune") else {}
        if not isinstance(request, dict):
            raise BackupError("request")
        result = action(args.action, request)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        result = {"error": str(error) if isinstance(error, BackupError) else "io"}
    print(json.dumps(result, ensure_ascii=False))
    return int("error" in result)


if __name__ == "__main__":
    raise SystemExit(main())
