"""Inspect pinned skills and back up recognized versions before replacing them."""
import argparse
from datetime import datetime, timezone
from difflib import SequenceMatcher, unified_diff
from pathlib import Path
import runpy
import subprocess

TARGETS = (".agents/skills", ".claude/skills")


def canonical(data):
    return data.replace(b"\r\n", b"\n")


def git(repo, *args):
    result = subprocess.run(["git", "--git-dir", str(repo), *args], capture_output=True, timeout=3)
    return result.stdout if result.returncode == 0 else None


def difference(repo, ref, name, previous):
    path = f"skills/az-{name}/SKILL.md"
    current = git(repo, "show", f"{ref}:{path}") if repo.is_dir() else None
    if current is None:
        return "kit-different", ""
    historical = f".agents/{path}"
    versions = git(repo, "log", "--format=%H", ref, "--", path, historical) or b""
    before = canonical(previous)
    after = canonical(current)
    for revision in versions.decode("ascii").splitlines():
        for candidate in (path, historical):
            data = git(repo, "show", f"{revision}:{candidate}")
            if data is not None and canonical(data) == before:
                lines = list(unified_diff(before.decode("utf-8").splitlines(), after.decode("utf-8").splitlines(),
                                          fromfile="installed", tofile="Agent Kit", n=1))
                return "kit-outdated", "\n".join(line[:240] for line in lines[:20]) + ("\n…" if len(lines) > 20 else "")
    # Summarize unrecognized text without returning local content to the browser.
    matcher = SequenceMatcher(None, before.splitlines(), after.splitlines())
    added = removed = 0
    for op, i, j, k, end in matcher.get_opcodes():
        if op != "equal":
            removed += j - i
            added += end - k
    return "kit-different", f"-{removed} / +{added}"


def update(checkout):
    """Use the pinned installer's --update plan and its guarded replacement."""
    api = runpy.run_path(str(checkout / "scripts/install.py"))
    parser = argparse.ArgumentParser(description=__doc__)
    source = checkout / "skills"
    files = sorted(source.glob("az-*/SKILL.md"))
    home = Path.home().resolve()
    args = argparse.Namespace(check=False, update=True)
    by_target = {}
    for target in api["TARGETS"]:
        pending, conflicts = api["plan_install"](parser, args, files, source, checkout, home, home, target)
        if conflicts:
            parser.error("Unrecognized skill files were kept:\n" + "\n".join(map(str, conflicts)))
        by_target[target] = pending

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    for target, folder in api["TARGETS"].items():
        backup = home / folder.with_name(f"skills.backup-{stamp}")
        backup.mkdir(mode=0o700, parents=True, exist_ok=False)
        for path, _, previous in by_target[target]:
            if previous is None:
                continue
            saved = backup / path.relative_to(home / folder)
            saved.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with saved.open("xb") as output:
                output.write(previous)
            saved.chmod(path.stat().st_mode & 0o777)
            if saved.read_bytes() != previous:
                raise OSError(f"Could not verify backup: {saved}")
        print(f"Backup: {backup}")

    for pending in by_target.values():
        for path, data, previous in pending:
            if path.resolve() != path or path.is_symlink():
                raise OSError(f"Destination changed: {path}")
            if previous is None:
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open("xb") as output:
                    output.write(data)
            else:
                api["replace_skill"](path, data, previous)
    print("Agent Kit updated.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkout", type=Path)
    update(parser.parse_args().checkout)
