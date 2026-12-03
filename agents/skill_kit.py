#!/usr/bin/env python3
"""Manage Agent Kit skill sources and select reviewed skills per project and provider.

Sources are read as text only: no installer, hook, submodule or script of a
source is ever executed. Git sources are fetched into a private bare clone and
pinned to a commit; local sources are linked (or copied with --copy).
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

CONFIG = Path(os.getenv("XDG_CONFIG_HOME", Path.home() / ".config")) / "az-agents/skills.json"
DATA = Path(os.getenv("XDG_DATA_HOME", Path.home() / ".local/share")) / "az-agents"
KITS = DATA / "kits"
CUSTOM = DATA / "custom"
FORMATS = {
    "claude": "prompt", "codex": "prompt", "qwen": "prompt", "ollama": "prompt",
    "aider": "markdown", "continue": "continue",
}
SKILL = re.compile(r"[a-z0-9][a-z0-9-]*")
BASES = (".agents/skills", "skills")
TREE = re.compile(r"(\.agents/skills|skills)/([a-z0-9][a-z0-9-]*)/SKILL\.md")
LICENSES = ("LICENSE", "LICENSE.md", "LICENSE.txt")
REF = re.compile(r"[A-Za-z0-9._][A-Za-z0-9._/-]*")
URL = re.compile(r"(https://|ssh://|file://|git@[A-Za-z0-9.-]+:)[^\s]+")
AUTO = {"architecture": "az-architecture", "development": "az-delivery",
        "testing": "az-testing", "documentation": "az-docs", "routine": "az-delivery"}
DEFAULT_KIT = ("az-agent-kit", "https://github.com/a-zcare/az-agent-kit", "main")
GIT_ENV = {"GIT_TERMINAL_PROMPT": "0", "GIT_ALLOW_PROTOCOL": "https:ssh:file",
           "GIT_CONFIG_NOSYSTEM": "1", "GIT_LFS_SKIP_SMUDGE": "1"}


def warn(message):
    print(f"Warning: {message}", file=sys.stderr)


def config():
    if not CONFIG.exists():
        data = {"enabled": False, "versions": [], "projects": {}, "custom": {}}
    else:
        data = json.loads(CONFIG.read_text(encoding="utf-8"))
    for key, empty in (("versions", []), ("projects", {}), ("custom", {}), ("custom_meta", {})):
        data.setdefault(key, empty)
    data.setdefault("enabled", False)
    if "sources" not in data:
        # Legacy single stack: one checkout, a list of pinned revisions.
        data["sources"] = []
        if data["versions"]:
            path = data["versions"][-1][0]
            data["sources"].append({
                "name": DEFAULT_KIT[0], "type": "git", "url": None, "ref": None, "path": path,
                "revisions": [sha for where, sha in data["versions"] if where == path],
                "enabled": True, "license": True, "legacy": True})
    return data


def save(data):
    # Mirror the first enabled git source into the legacy keys so older readers keep working.
    mirror = next((s for s in data["sources"] if s["type"] == "git" and s["enabled"]
                   and s["license"] and s.get("revisions")), None)
    data["versions"] = [[mirror["path"], sha] for sha in mirror["revisions"]] if mirror else []
    CONFIG.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=CONFIG.parent, delete=False) as out:
        json.dump(data, out, ensure_ascii=False, indent=2)
    Path(out.name).replace(CONFIG)


def git(source, *args):
    env = os.environ | GIT_ENV
    return subprocess.check_output(["git", "-c", "core.hooksPath=/dev/null", "-C", str(source), *args],
                                   text=True, stderr=subprocess.PIPE, env=env)


def managed(path):
    """True only for directories this tool owns (safe to delete)."""
    path = Path(path).resolve()
    return any(path != root.resolve() and path.is_relative_to(root.resolve()) for root in (KITS, CUSTOM))


def find(data, name):
    for source in data["sources"]:
        if source["name"] == name:
            return source
    raise ValueError(f"Unknown source: {name}")


def pinned(source):
    """Git sources (and --copy sources) read a pinned revision; linked folders read live."""
    revisions = source.get("revisions") or []
    return revisions[-1] if revisions else None


def root(source):
    if source["type"] == "local" and source.get("copy"):
        return KITS / source["name"] / pinned(source)
    return Path(source["path"])


def git_backed(source):
    return source["type"] == "git"


# ---- catalog --------------------------------------------------------------

def tree_catalog(paths):
    found = {}
    for path in paths:
        match = TREE.fullmatch(path)
        if match:
            found.setdefault(match[1], {})[match[2]] = path
    for base in BASES:
        if found.get(base):
            return found[base]
    return {}


def catalog_at(directory, revision):
    listing = git(directory, "ls-tree", "-r", revision, "--", *BASES)
    paths = []
    for line in listing.splitlines():
        metadata, _, path = line.partition("\t")
        if metadata.startswith("100644 blob "):
            paths.append(path)
    return tree_catalog(paths)


def folder_catalog(directory):
    directory = Path(directory)
    top = directory.resolve()
    paths = []
    for base in BASES:
        folder = directory / base
        if not folder.is_dir():
            continue
        for skill in sorted(folder.iterdir()):
            file = skill / "SKILL.md"
            if file.is_file() and not file.is_symlink() and file.resolve().is_relative_to(top):
                paths.append(f"{base}/{skill.name}/SKILL.md")
    return tree_catalog(paths)


def catalog(source):
    """Skill name -> relative path for one source (legacy callers may pass [dir, sha])."""
    if isinstance(source, (list, tuple)):
        return catalog_at(*source)
    if git_backed(source):
        return catalog_at(source["path"], pinned(source)) if pinned(source) else {}
    return folder_catalog(root(source))


def read(source, path):
    if git_backed(source):
        return git(source["path"], "show", f"{pinned(source)}:{path}")
    return (root(source) / path).read_text(encoding="utf-8")


def license_text(source):
    for name in LICENSES:
        try:
            if git_backed(source):
                text = git(source["path"], "show", f"{pinned(source)}:{name}")
            else:
                file = root(source) / name
                text = file.read_text(encoding="utf-8") if file.is_file() else ""
        except subprocess.CalledProcessError:
            text = ""
        if text.strip():
            return text
    return ""


def merged(data, include_disabled=False):
    """Ordered skill map: custom skills first, then sources in list order."""
    result = {}
    for name, pair in data["custom"].items():
        result.setdefault(name, []).append(("custom", None, pair))
    for source in data["sources"]:
        if not include_disabled and not (source["enabled"] and source["license"]):
            continue
        try:
            entries = catalog(source)
        except (OSError, subprocess.CalledProcessError) as error:
            warn(f"source {source['name']} unreadable: {error}")
            continue
        for name, path in entries.items():
            result.setdefault(name, []).append((source["name"], source, path))
    bundled = Path(__file__).resolve().parent / "skills/az-center-control/SKILL.md"
    license_file = bundled.parents[3] / "LICENSE"
    if bundled.is_file() and license_file.is_file():
        result.setdefault("az-center-control", []).append(
            ("AZ AI Center", None, (str(bundled), str(license_file))))
    return result


def label(source):
    if source is None:
        return "custom"
    revision = pinned(source)
    return f"{source['name']}@{revision[:7]}" if revision else source["name"]


def body_of(name, entry):
    _origin, source, path = entry
    if source is None:
        file, license_file = map(Path, path)
        if not license_file.is_file() or not license_file.stat().st_size:
            raise ValueError(f"License missing for {name}")
        return file.read_text(encoding="utf-8")
    return read(source, path)


def render(provider, project, category="", names=None, adapter=None, automatic=False):
    data = config()
    if not data["enabled"] and names is None:
        return ""
    mode = adapter or data.get("adapters", {}).get(provider) or FORMATS.get(provider)
    if mode not in set(FORMATS.values()):
        raise ValueError(f"Unsupported adapter for {provider}")
    explicit = names is not None
    if names is None:
        names = data["projects"].get(str(Path(project).expanduser().resolve()), {}).get(provider)
        if names is None:
            names = ["auto"] if automatic and data["sources"] else []
        if names == ["auto"]:
            names = [AUTO[category]] if category in AUTO else []
    skills = merged(data)
    instructions = []
    for name in dict.fromkeys(names):
        if name not in skills:
            if explicit:
                raise ValueError(f"Skill unavailable: {name}")
            warn(f"selected skill {name} is unavailable (source removed or disabled); skipped")
            continue
        entry = skills[name][0]
        body = body_of(name, entry)
        try:
            _, front, content = body.split("---", 2)
        except ValueError:
            raise ValueError(f"Skill has no front matter: {name}") from None
        if not re.search(rf"^name:\s*{re.escape(name)}\s*$", front, re.M):
            raise ValueError(f"Skill name mismatch: {name}")
        instructions.append(f"## {name} ({label(entry[1])})\n\n{content.strip()}")
    result = "\n\n".join(instructions)
    if result and mode == "continue":
        return "---\nname: AZ Agent Kit\nalwaysApply: true\n---\n\n" + result
    return result


# ---- Continue rules (unchanged behaviour) ---------------------------------

def continue_rule(data, project, instructions):
    project = project.expanduser().resolve()
    if not project.is_dir():
        raise ValueError("Continue requires an existing project directory")
    target = project / ".continue/rules/az-agent-kit.md"
    if target.resolve() != target:
        raise ValueError(f"Symbolic links are unsupported for {target}")
    managed_rules = data.setdefault("continue_rules", {})
    key = str(project)
    if target.exists() and hashlib.sha256(target.read_bytes()).hexdigest() != managed_rules.get(key):
        if not instructions and key not in managed_rules:
            return
        raise ValueError(f"Continue rule has local changes: {target}")
    if instructions:
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as out:
            body = instructions.encode("utf-8")
            out.write(body)
        Path(out.name).replace(target)
        managed_rules[key] = hashlib.sha256(body).hexdigest()
    else:
        target.unlink(missing_ok=True)
        managed_rules.pop(key, None)


def clear_continue_rules(data):
    for project in list(data.get("continue_rules", {})):
        try:
            continue_rule(data, Path(project), "")
        except ValueError as error:
            print(f"Kept local rule: {error}", file=sys.stderr)


# ---- sources --------------------------------------------------------------

def check_name(name, what="name"):
    if not name or not SKILL.fullmatch(name) or len(name) > 64:
        raise ValueError(f"Invalid {what}: use lowercase letters, digits and dashes")
    return name


def check_git(url, ref):
    local = Path(url).expanduser()
    if local.is_absolute() and local.exists():
        url = str(local.resolve())
    elif not URL.fullmatch(url):
        raise ValueError("Git URL must be https://, ssh://, git@host: or a local repository path")
    if not REF.fullmatch(ref) or ".." in ref or ref.endswith((".lock", "/")):
        raise ValueError(f"Invalid ref: {ref}")
    return url


def fetch(repo, url, ref):
    """Fetch ref into a private bare clone (no checkout, hooks or submodules) and keep it reachable."""
    repo = Path(repo)
    if not (repo / "HEAD").exists():
        repo.mkdir(parents=True, exist_ok=True)
        git(repo, "init", "--bare", "-q")
    git(repo, "fetch", "--no-tags", "--no-recurse-submodules", "--quiet", "--end-of-options", url, ref)
    sha = git(repo, "rev-parse", "--verify", "--end-of-options", "FETCH_HEAD^{commit}").strip()
    git(repo, "update-ref", f"refs/az/pins/{sha}", sha)
    return sha


def copy_tree(source_dir, destination_parent):
    """Copy a folder (without .git) and name the copy by its content digest."""
    destination_parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".copy-", dir=destination_parent))
    try:
        shutil.copytree(source_dir, staging / "tree", symlinks=True,
                        ignore=shutil.ignore_patterns(".git"))
        digest = hashlib.sha256()
        for file in sorted(p for p in (staging / "tree").rglob("*") if p.is_file() and not p.is_symlink()):
            digest.update(str(file.relative_to(staging / "tree")).encode() + b"\0" + file.read_bytes())
        name = digest.hexdigest()[:12]
        final = destination_parent / name
        if final.exists():
            shutil.rmtree(staging / "tree")
        else:
            (staging / "tree").rename(final)
        return name
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def inspect(source):
    """Verify catalog and license; return (count, licensed)."""
    count = len(catalog(source))
    if not count:
        raise ValueError(f"No skills found (expected {' or '.join(BASES)}/<name>/SKILL.md)")
    return count, bool(license_text(source).strip())


def add_source(data, name, path=None, url=None, ref="main", copy=False):
    check_name(name, "source name")
    if any(s["name"] == name for s in data["sources"]):
        raise ValueError(f"Source already exists: {name}")
    target = KITS / name
    if url:
        url = check_git(url, ref)
        if target.exists():
            raise ValueError(f"{target} already exists; remove it first")
        source = {"name": name, "type": "git", "url": url, "ref": ref, "path": str(target),
                  "revisions": [], "enabled": False, "license": False}
        try:
            source["revisions"].append(fetch(target, url, ref))
            count, licensed = inspect(source)
        except (ValueError, OSError, subprocess.CalledProcessError):
            shutil.rmtree(target, ignore_errors=True)
            raise
    else:
        folder = Path(path).expanduser().resolve()
        if not folder.is_dir():
            raise ValueError(f"Not a folder: {folder}")
        source = {"name": name, "type": "local", "path": str(folder), "copy": bool(copy),
                  "revisions": [], "enabled": False, "license": False}
        if copy:
            if target.exists():
                raise ValueError(f"{target} already exists; remove it first")
            source["revisions"].append(copy_tree(folder, target))
        try:
            count, licensed = inspect(source)
        except ValueError:
            if copy:
                shutil.rmtree(target, ignore_errors=True)
            raise
    source["license"] = licensed
    source["enabled"] = licensed
    data["sources"].append(source)
    if licensed:
        print(f"Added source {name}: {count} skills, {label(source)}")
    else:
        warn(f"source {name} has no LICENSE in its root; added DISABLED. "
             "Add a license, run update-source, then enable-source.")
    return source


def update_source(data, source):
    previous = pinned(source)
    if source["type"] == "git":
        if not source.get("url"):
            raise ValueError(f"{source['name']} is a legacy checkout; run `skills migrate` first")
        candidate = dict(source, revisions=source["revisions"] + [fetch(source["path"], source["url"], source["ref"])])
    elif source.get("copy"):
        candidate = dict(source, revisions=source["revisions"] + [copy_tree(Path(source["path"]), KITS / source["name"])])
    else:
        candidate = dict(source)
    try:
        count, licensed = inspect(candidate)
    except ValueError as error:
        discard(source, pinned(candidate), keep=previous)
        raise ValueError(f"Update rejected, kept {label(source)}: {error}") from None
    if not licensed and (source["type"] == "git" or source.get("copy")):
        discard(source, pinned(candidate), keep=previous)
        raise ValueError(f"Update rejected, kept {label(source)}: new revision has no LICENSE")
    if pinned(candidate) == previous:
        candidate["revisions"] = source["revisions"]
    source.update(candidate)
    if source["license"] and not licensed:
        source["enabled"] = False
        warn(f"{source['name']}: LICENSE disappeared; source disabled")
    source["license"] = licensed
    state = "unchanged" if pinned(source) == previous else f"pinned {label(source)}"
    print(f"{source['name']}: {state}, {count} skills, license {'yes' if licensed else 'no'}")


def discard(source, revision, keep):
    if not revision or revision == keep or revision in source.get("revisions", []):
        return
    if source["type"] == "git":
        try:
            git(source["path"], "update-ref", "-d", f"refs/az/pins/{revision}")
        except subprocess.CalledProcessError:
            pass
    elif source.get("copy"):
        shutil.rmtree(KITS / source["name"] / revision, ignore_errors=True)


def rollback(source):
    revisions = source.get("revisions") or []
    if len(revisions) < 2:
        raise ValueError(f"No prior revision for {source['name']}")
    candidate = dict(source, revisions=revisions[:-1])
    _, licensed = inspect(candidate)
    source.update(candidate, license=licensed, enabled=source["enabled"] and licensed)
    if not licensed:
        warn(f"{source['name']}: previous revision has no LICENSE; source disabled")
    print(f"{source['name']}: rolled back to {label(source)}")


def remove_source(data, source):
    data["sources"].remove(source)
    if (source["type"] == "git" and not source.get("legacy")) or source.get("copy"):
        target = KITS / source["name"]
        if target.exists() and managed(target):
            shutil.rmtree(target)
    print(f"Removed source {source['name']}" + ("" if source["type"] == "git" or source.get("copy")
                                                 else " (linked folder left untouched)"))
    report_orphans(data)


def report_orphans(data):
    available = merged(data)
    for project, providers in data["projects"].items():
        for provider, names in providers.items():
            missing = [n for n in names if n != "auto" and n not in available]
            if missing:
                warn(f"{project} [{provider}] selects unavailable skills: {', '.join(missing)}")


def migrate(data, url, ref):
    name = DEFAULT_KIT[0]
    existing = next((s for s in data["sources"] if s["name"] == name), None)
    if existing and existing.get("url") and not existing.get("legacy"):
        print(f"{name} already migrated: {existing['url']} {label(existing)}")
        return
    if existing:
        data["sources"].remove(existing)
    target = KITS / name
    url = check_git(url, ref)
    source = {"name": name, "type": "git", "url": url, "ref": ref, "path": str(target),
              "revisions": [], "enabled": False, "license": False}
    try:
        source["revisions"].append(fetch(target, url, ref))
        count, licensed = inspect(source)
        if not licensed:
            raise ValueError("Upstream revision has no LICENSE")
    except (ValueError, OSError, subprocess.CalledProcessError):
        if existing:
            data["sources"].insert(0, existing)
        raise
    source["license"] = True
    source["enabled"] = existing["enabled"] if existing else True
    data["sources"].insert(0, source)
    print(f"Migrated to {name}: {url} {ref} {label(source)}, {count} skills; project selections kept")
    report_orphans(data)


# ---- own skills -----------------------------------------------------------

def add_custom(data, name, file=None, folder=None, license_file=None, copy=False):
    check_name(name, "skill name")
    if folder:
        folder = folder.expanduser().resolve()
        file = folder / "SKILL.md"
        if not folder.is_dir() or not file.is_file() or file.is_symlink():
            raise ValueError("--dir must contain a regular SKILL.md")
        if not license_file:
            license_file = next((folder / n for n in LICENSES if (folder / n).is_file()), None)
    elif not file or not file.is_file():
        raise ValueError("Supply --file or --dir")
    if not license_file or not license_file.is_file() or not license_file.stat().st_size:
        raise ValueError("A non-empty --license-file is required (or LICENSE inside --dir)")
    file, license_file = file.expanduser().resolve(), license_file.expanduser().resolve()
    text = file.read_text(encoding="utf-8")
    if text.count("---") < 2 or not re.search(rf"^name:\s*{re.escape(name)}\s*$", text.split("---", 2)[1], re.M):
        raise ValueError(f"SKILL.md front matter must contain `name: {name}`")
    if name in data["custom"]:
        drop_custom(data, name)
    origin = folder or file
    if copy:
        target = CUSTOM / name
        shutil.rmtree(target, ignore_errors=True)
        if folder:
            shutil.copytree(folder, target, symlinks=True, ignore=shutil.ignore_patterns(".git"))
        else:
            target.mkdir(parents=True)
            shutil.copy2(file, target / "SKILL.md")
        copied_license = target / ".az-license"
        shutil.copy2(license_file, copied_license)
        file, license_file = target / "SKILL.md", copied_license
    data["custom"][name] = [str(file), str(license_file)]
    data["custom_meta"][name] = {"kind": "dir" if folder else "file", "copy": bool(copy), "origin": str(origin)}
    shadowed = [s["name"] for s in data["sources"] if name in safe_catalog(s)]
    if shadowed:
        warn(f"own skill {name} takes priority over the same name in: {', '.join(shadowed)}")
    print(f"Own skill {name}: {'copied to ' + str(file.parent) if copy else 'linked ' + str(origin)}")


def safe_catalog(source):
    try:
        return catalog(source)
    except (OSError, subprocess.CalledProcessError, ValueError):
        return {}


def drop_custom(data, name):
    data["custom"].pop(name)
    meta = data["custom_meta"].pop(name, {})
    target = CUSTOM / name
    if meta.get("copy") and target.exists() and managed(target):
        shutil.rmtree(target)


# ---- reporting ------------------------------------------------------------

def sources_table(data):
    rows = [("NAME", "TYPE", "ENABLED", "LICENSE", "SKILLS", "REVISION", "LOCATION")]
    for source in data["sources"]:
        kind = source["type"] + (" (copy)" if source.get("copy") else "") + (" (legacy)" if source.get("legacy") else "")
        location = source.get("url") or source["path"]
        if git_backed(source) and source.get("ref"):
            location += f" [{source['ref']}]"
        rows.append((source["name"], kind, "yes" if source["enabled"] else "no",
                     "yes" if source["license"] else "MISSING", str(len(safe_catalog(source))),
                     (pinned(source) or "live")[:12], location))
    custom = len(data["custom"])
    widths = [max(len(row[i]) for row in rows) for i in range(len(rows[0]) - 1)]
    lines = ["  ".join(cell.ljust(widths[i]) for i, cell in enumerate(row[:-1])) + "  " + row[-1] for row in rows]
    lines.append(f"Own skills: {custom}. Priority: own skills, then sources top to bottom. "
                 f"Agent Kit {'enabled' if data['enabled'] else 'disabled'}.")
    return "\n".join(lines)


def status(data):
    everything = merged(data, include_disabled=True)
    active = merged(data)
    skills = {}
    for name in sorted(everything):
        if name in active:
            winner = active[name][0]
            skills[name] = {"source": label(winner[1]) if winner[1] else winner[0],
                            "shadowed": [label(e[1]) if e[1] else e[0] for e in active[name][1:]]}
        else:
            skills[name] = {"source": None, "inactive_in": [label(e[1]) for e in everything[name]]}
    view = {k: v for k, v in data.items() if k not in ("versions",)}
    return view | {"available": sorted(active), "skills": skills, "adapters": FORMATS}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=(
        "sources", "add-source", "remove-source", "update-source", "enable-source", "disable-source",
        "migrate", "install", "update", "remove", "enable", "disable", "rollback", "status", "select",
        "preview", "custom", "remove-custom", "license", "apply-continue"))
    parser.add_argument("--name")
    parser.add_argument("--path", type=Path)
    parser.add_argument("--git")
    parser.add_argument("--ref")
    parser.add_argument("--copy", action="store_true")
    parser.add_argument("--source", type=Path, help="legacy alias of add-source --path")
    parser.add_argument("--revision", default="HEAD", help=argparse.SUPPRESS)
    parser.add_argument("--project", type=Path, default=Path.cwd())
    parser.add_argument("--provider", default="codex")
    parser.add_argument("--adapter", choices=sorted(set(FORMATS.values())))
    parser.add_argument("--category", choices=sorted(AUTO), default="")
    parser.add_argument("--skill", action="append")
    parser.add_argument("--file", type=Path)
    parser.add_argument("--dir", type=Path)
    parser.add_argument("--license-file", type=Path)
    args = parser.parse_args()
    data = config()
    try:
        action = args.action
        if action == "sources":
            print(sources_table(data))
            return
        if action == "add-source" or action == "install":
            name = args.name or (args.source.resolve().name.lower() if args.source else None)
            path = args.path or args.source
            if not name or bool(path) == bool(args.git):
                raise ValueError("Use add-source --name N (--path DIR | --git URL [--ref REF]) [--copy]")
            if args.git and args.copy:
                raise ValueError("--copy applies to --path sources; git sources are always cloned")
            add_source(data, name, path=path, url=args.git, ref=args.ref or "main", copy=args.copy)
        elif action == "remove-source":
            remove_source(data, find(data, args.name))
        elif action == "update-source" or action == "update":
            targets = [find(data, args.name)] if args.name else [
                s for s in data["sources"] if s["type"] == "git" and s.get("url")]
            if not targets:
                raise ValueError("No updatable source; use --name")
            for source in targets:
                update_source(data, source)
        elif action in ("enable-source", "disable-source"):
            source = find(data, args.name)
            if action == "enable-source" and not source["license"]:
                raise ValueError(f"{source['name']} has no LICENSE; it stays disabled")
            source["enabled"] = action == "enable-source"
        elif action == "migrate":
            migrate(data, args.git or DEFAULT_KIT[1], args.ref or DEFAULT_KIT[2])
        elif action == "rollback":
            source = find(data, args.name) if args.name else next(
                (s for s in data["sources"] if len(s.get("revisions") or []) > 1), None)
            if source is None:
                raise ValueError("No prior revision")
            rollback(source)
        elif action == "remove":
            clear_continue_rules(data)
            for source in list(data["sources"]):
                remove_source(data, source)
            data["enabled"] = False
        elif action in ("enable", "disable"):
            data["enabled"] = action == "enable"
            if not data["enabled"]:
                clear_continue_rules(data)
        elif action == "status":
            print(json.dumps(status(data), indent=2, ensure_ascii=False))
            return
        elif action == "license":
            source = find(data, args.name) if args.name else next(iter(data["sources"]), None)
            if source is None:
                raise ValueError("No source registered")
            text = license_text(source)
            if not text:
                raise ValueError(f"{source['name']} has no LICENSE")
            print(text, end="")
            return
        elif action == "preview":
            print(render(args.provider, args.project, args.category, args.skill, args.adapter))
            return
        elif action == "apply-continue":
            continue_rule(data, args.project, render("continue", args.project, args.category))
        elif action == "select":
            adapter = args.adapter or data.get("adapters", {}).get(args.provider) or FORMATS.get(args.provider)
            if adapter is None:
                raise ValueError(f"Specify an adapter for {args.provider}")
            if args.skill != ["auto"]:
                render(args.provider, args.project, names=args.skill or [], adapter=adapter)
            data["projects"].setdefault(str(args.project.expanduser().resolve()), {})[args.provider] = args.skill or []
            if args.adapter:
                data.setdefault("adapters", {})[args.provider] = adapter
        elif action == "custom":
            if not args.skill or len(args.skill) != 1 or bool(args.file) == bool(args.dir):
                raise ValueError("Use custom --skill N (--file SKILL.md --license-file L | --dir DIR) [--copy]")
            add_custom(data, args.skill[0], args.file, args.dir, args.license_file, args.copy)
        elif action == "remove-custom":
            if not args.skill or len(args.skill) != 1 or args.skill[0] not in data["custom"]:
                raise ValueError("Use remove-custom --skill N with a registered own skill")
            drop_custom(data, args.skill[0])
            print(f"Removed own skill {args.skill[0]}")
            report_orphans(data)
        save(data)
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        detail = getattr(error, "stderr", None)
        parser.error(f"{error}{': ' + detail.strip() if detail else ''}")


if __name__ == "__main__":
    main()
