"""Snapshot product state while its services are stopped."""
import argparse
import hashlib
import json
import pwd
import os
import re
import subprocess
import tarfile
import tempfile
from pathlib import Path

ITEMS = {"installation.json", "ready.json", "compose.json", "storage", "workspace", "continue-config.yaml"}
STORES = {"open-webui", "searxng", "qdrant", "n8n"}
EXCLUDED = {"storage/ollama", "workspace/.git", "*/.git"}


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def snapshot_members(archive, destination):
    for member in archive.getmembers():
        path = Path(member.name)
        if (not path.parts or path.parts[0] not in ITEMS or ".." in path.parts
                or (path.parts[0] == "storage" and len(path.parts) > 1 and path.parts[1] not in STORES)):
            raise ValueError(f"Unsupported snapshot entry: {member.name}")
        tarfile.data_filter(member, destination)
        yield member


def snapshot(base, output):
    checksum = sidecar(output)
    if checksum.exists():
        raise FileExistsError(checksum)
    created_checksum = False
    # Open exclusively before entering cleanup. A competing backup may own this path.
    stream = output.open("xb")
    try:
        with stream:
            subprocess.run(
                ["tar", "-czf", "-", "-C", str(base),
                 *(f"--exclude={item}" for item in EXCLUDED),
                 *sorted(item for item in ITEMS if (base / item).exists())],
                stdout=stream, check=True,
            )
        with tarfile.open(output, "r:gz") as archive, tempfile.TemporaryDirectory() as destination:
            list(snapshot_members(archive, destination))
        with checksum.open("x") as handle:
            created_checksum = True
            handle.write(sha256(output) + "\n")
    except BaseException:
        if created_checksum:
            checksum.unlink(missing_ok=True)
        output.unlink(missing_ok=True)
        raise


def sidecar(path):
    return path.with_name(path.name + ".sha256")


def restore(base, archive):
    if sha256(archive) != sidecar(archive).read_text().strip().lower():
        raise ValueError("Snapshot checksum mismatch")
    with tempfile.TemporaryDirectory(prefix=".restore-", dir=base) as temp:
        stage = Path(temp)
        with tarfile.open(archive, "r:gz") as tar:
            members = list(snapshot_members(tar, stage))
            def preserve_owner(member, path):
                filtered = tarfile.data_filter(member, path)
                return filtered.replace(uid=member.uid, gid=member.gid, uname=None, gname=None)
            tar.extractall(stage, members=members, filter=preserve_owner)
        for required in ("installation.json", "ready.json", "compose.json"):
            if not (stage / required).is_file():
                raise ValueError(f"Incomplete snapshot: {required}")
        current_config = json.loads((base / "installation.json").read_text())
        saved_config = json.loads((stage / "installation.json").read_text())
        if current_config["project"] != saved_config.get("project") or current_config["schema"] != saved_config.get("schema"):
            raise ValueError("Snapshot is from a different installation")
        if current_config["components"] != saved_config.get("components"):
            raise ValueError("Install matching components before restoring")
        # Keep the pre-restore state under a private directory for recovery.
        previous = Path(tempfile.mkdtemp(prefix="before-restore-", dir=base))
        replaced = []
        paths = (ITEMS - {"storage"}) | {f"storage/{name}" for name in STORES}
        for staged in stage.rglob("*"):
            if staged.parts[len(stage.parts)] != "storage":
                os.chown(staged, base.stat().st_uid, base.stat().st_gid, follow_symlinks=False)
        try:
            for item in sorted(paths):
                original = base / item
                incoming = stage / item
                old = previous / item
                if original.exists():
                    old.parent.mkdir(parents=True, exist_ok=True)
                    original.rename(old)
                replaced.append(item)
                if incoming.exists():
                    original.parent.mkdir(parents=True, exist_ok=True, mode=0o755)
                    incoming.rename(original)
        except BaseException:
            for item in reversed(replaced):
                original = base / item
                if original.exists():
                    original.rename(stage / item)
                old = previous / item
                if old.exists():
                    old.rename(original)
            raise
        print(f"Pre-restore state retained at {previous}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("backup", "restore"))
    parser.add_argument("base", type=Path)
    parser.add_argument("archive", type=Path)
    args = parser.parse_args()
    base = args.base.resolve(strict=True)
    if (os.geteuid() != 0 or os.environ.get("WSL_DISTRO_NAME") != "LocalAI-Center-Alpha"
            or not Path("/etc/local-ai-center/owned").is_file()
            or not re.fullmatch(r"/home/lac/.+", str(base))):
        raise SystemExit("Snapshot operation requires the owned distribution")
    os.umask(0o077)
    import fcntl
    with (base / "control.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        uid = pwd.getpwnam("lac").pw_uid
        code = ("import json, sys; from pathlib import Path; from stack import Stack; "
                "p = Path(sys.argv[1]); Stack(p, json.loads((p / 'installation.json').read_text())).stop()")
        subprocess.run(["runuser", "-u", "lac", "--", "env", "HOME=/home/lac",
                        f"XDG_RUNTIME_DIR=/run/user/{uid}",
                        f"DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/{uid}/bus",
                        f"PYTHONPATH={Path(__file__).resolve().parent}", "python3", "-c", code, str(base)],
                       check=True)
        if args.action == "backup":
            snapshot(base, args.archive)
        else:
            restore(base, args.archive)


if __name__ == "__main__":
    main()
