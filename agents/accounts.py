"""Local account status, terminal actions and API credential storage."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import fcntl
from http.client import HTTPConnection, HTTPException
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile

import executors

AUTH = {
    "claude": (("claude", "auth", "login"), ("claude", "auth", "logout")),
    "codex": (("codex", "login"), ("codex", "logout")),
    "github": (("gh", "auth", "login", "--hostname", "github.com", "--git-protocol", "https"),
               ("gh", "auth", "logout", "--hostname", "github.com")),
    "ollama": (("ollama", "signin"), ("ollama", "signout")),
}
ENTRY = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)=(.*)")
DATE = re.compile(r"# az-modified ([A-Za-z_][A-Za-z0-9_]*) (\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+00:00)")
KEY = re.compile(r"[!-~]{1,4096}")


def secrets_path():
    return Path.home() / ".config/az-agents/secrets.env"


def read_keys(path):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return {}
    with os.fdopen(fd, encoding="utf-8") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o600:
            raise OSError("Credentials must be a private regular file owned by the current user.")
        modified = datetime.fromtimestamp(info.st_mtime, timezone.utc).isoformat(timespec="seconds")
        entries, dates = {}, {}
        for line in stream:
            line = line.strip()
            if date := DATE.fullmatch(line):
                dates[date[1]] = date[2]
            elif line and not line.startswith("#"):
                entry = ENTRY.fullmatch(line)
                if entry is None:
                    raise ValueError("Invalid credential file.")
                parts = shlex.split(entry[2])
                if len(parts) != 1 or not KEY.fullmatch(parts[0]):
                    raise ValueError("Invalid credential file.")
                entries[entry[1]] = parts[0]
    return {name: (value, dates.get(name, modified)) for name, value in entries.items()}


def update_key(name, value):
    if value is not None and (not isinstance(value, str) or not KEY.fullmatch(value)):
        raise ValueError("Use a nonempty API key without spaces or line breaks.")
    path = secrets_path()
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(directory, fcntl.LOCK_EX)
        entries = read_keys(path)
        if value is None and name not in entries:
            return {"mask": None, "modified": None}
        if value is None:
            del entries[name]
        else:
            entries[name] = (value, datetime.now(timezone.utc).isoformat(timespec="seconds"))
        fd, temp = tempfile.mkstemp(prefix=".secrets.env.", dir=path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                for env, (key, modified) in entries.items():
                    stream.write(f"# az-modified {env} {modified}\n{env}={shlex.quote(key)}\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp, path)
            os.fsync(directory)
        finally:
            Path(temp).unlink(missing_ok=True)
        return metadata(entries.get(name))
    finally:
        os.close(directory)


def metadata(entry):
    return {"mask": "••••••••" if entry else None, "modified": entry[1] if entry else None}


def credential(name):
    return read_keys(secrets_path()).get(name, (None, None))[0]


def probe(argv):
    return subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          errors="replace", timeout=7, env=os.environ | {"LC_ALL": "C", "NO_COLOR": "1"})


def cli_status(ident, *, require_chatgpt=False):
    executable = AUTH[ident][0][0]
    result = {"id": ident, "state": "unknown", "cli": bool(shutil.which(executable))}
    try:
        if not result["cli"]:
            result["state"] = "missing"
        elif ident == "claude":
            logged_in = json.loads(probe(["claude", "auth", "status"]).stdout).get("loggedIn")
            if isinstance(logged_in, bool):
                result["state"] = "signed-in" if logged_in else "signed-out"
        elif ident == "codex":
            status = probe(["codex", "login", "status"])
            output = status.stdout + "\n" + status.stderr
            if status.returncode == 0:
                if not require_chatgpt or re.search(r"\bLogged in using ChatGPT\b", output, re.I):
                    result["state"] = "signed-in"
                elif re.search(r"\bLogged in using (?:an API key|Agent Identity)\b", output, re.I):
                    result["state"] = "needs-chatgpt"
            elif re.search(r"\bnot logged in\b", output, re.I):
                result["state"] = "signed-out"
        else:
            status = probe(["gh", "auth", "status", "--hostname", "github.com"])
            output = status.stdout + "\n" + status.stderr
            blocks = re.split(r"(?m)^\s*[✓X]\s+", output)
            active = next((line for line in blocks if re.search(r"(?m)^\s*- Active account: true\s*$", line)), output)
            if re.search(r"\bLogged in to github\.com\b", active) and (
                    active != output or status.returncode == 0):
                result["state"] = "signed-in"
                scopes = re.search(r"(?m)^\s*- Token scopes: ([^\r\n]+)", active)
                result["scopes"] = re.findall(r"'([a-zA-Z0-9:_-]{1,64})'", scopes[1]) if scopes else []
            elif re.search(r"not logged|failed to log in|token in .* is invalid", active, re.I):
                result["state"] = "signed-out"
    except (OSError, ValueError, AttributeError, subprocess.SubprocessError):
        pass
    return result


def ollama_status():
    result = {"id": "ollama", "state": "down", "models": [], "cli": bool(shutil.which("ollama"))}
    try:
        port = int(os.getenv("AZ_OLLAMA_PORT", "11434"))
    except ValueError:
        return result
    if not 1 <= port <= 65535:
        return result
    connection = HTTPConnection("127.0.0.1", port, timeout=2)
    try:
        connection.request("GET", "/api/tags")
        response = connection.getresponse()
        result["state"] = "unknown"
        if response.status == 200:
            rows = json.loads(response.read(1024 * 1024))["models"]
            if isinstance(rows, list) and all(isinstance(row, dict) and isinstance(row.get("name"), str)
                                               for row in rows):
                result.update(state="ready", models=[row["name"] for row in rows])
    except (OSError, HTTPException, ValueError, KeyError, TypeError):
        pass
    finally:
        connection.close()
    return result


def status():
    with ThreadPoolExecutor(max_workers=4) as pool:
        ollama = pool.submit(ollama_status)
        accounts = list(pool.map(cli_status, ("claude", "codex", "github")))
    try:
        keys = read_keys(secrets_path())
        storage_error = False
    except (OSError, ValueError):
        keys, storage_error = {}, True
    providers = [{"id": ident, "enabled": entry["enabled"],
                  **metadata(keys.get(entry["api_key_env"]))}
                 for ident, entry in executors.load().items() if entry.get("api_key_env")]
    return {"accounts": [*accounts, ollama.result()], "providers": providers, "storage_error": storage_error}


def dispatch(action, data):
    if action == "status":
        return status()
    if action in ("save-key", "remove-key"):
        ident = data.get("provider")
        entry = executors.load().get(ident, {}) if isinstance(ident, str) else {}
        if not entry.get("api_key_env"):
            raise ValueError("Unknown API credential provider.")
        value = data.get("key") if action == "save-key" else None
        if action == "save-key" and value is None:
            raise ValueError("An API key is required.")
        return update_key(entry["api_key_env"], value)
    raise ValueError("Unknown Accounts operation.")


def main():
    args = sys.argv[1:]
    if len(args) == 3 and args[0] == "auth" and args[1] in AUTH and args[2] in ("login", "logout"):
        command = AUTH[args[1]][args[2] == "logout"]
        try:
            if args[1:] == ["github", "logout"] and "--no-revoke" in probe(["gh", "auth", "logout", "--help"]).stdout:
                command += ("--no-revoke",)
            return subprocess.call(command, cwd=Path.home())
        except (OSError, subprocess.SubprocessError):
            print("Unable to start the account CLI.", file=sys.stderr)
            return 1
    try:
        if len(args) != 1:
            raise ValueError("Expected one Accounts operation.")
        data = json.loads(sys.stdin.read(65537) or "{}") if args[0] != "status" else {}
        if not isinstance(data, dict):
            raise ValueError("Expected a JSON object.")
        print(json.dumps(dispatch(args[0], data)))
        return 0
    except (OSError, ValueError):
        # Parser errors may include credential data.
        print(json.dumps({"error": "Accounts operation failed."}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
