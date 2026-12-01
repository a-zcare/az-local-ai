"""Read-only setup checks and explicit, terminal-only setup actions."""
from concurrent.futures import ThreadPoolExecutor
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys

BASE = ("git", "python3", "tmux", "curl", "jq", "unzip", "script", "ss")
GEMMA = "gemma3:1b"
KIT_REF = "d93f8dc23458ded9be279e0b65b9b2e40d25e92c"
# SHA-256 of canonical SKILL.md at KIT_REF. The setup check stays offline.
KIT_HASHES = {
    "accessibility": "0d1b5a1206967c27c647d6b3f023d2cb1406831da3d283411e945222e4f33820",
    "android": "5064f23c82ccf3e1b51b5165b4f65244340c34a271b07347e5f40d45d21c55d6",
    "api": "f2322c9a7a8806cb9ed99a6c67118c3afebf68d32f053f9c756e242820a53df4",  # gitleaks:allow (published SKILL.md SHA-256)
    "apple": "73d90169dd2216a037842b540ef1a6069ed56ad44a15023478c134f983828094",
    "architecture": "4990f2e234b3ec920eef3d89d1c2152c399ea0337e152461463f9983ec50948e",
    "audit": "614b71f10853d04f3733edc22393f489ea937806dbbcb0204ae354278c17ccb4",
    "browser-qa": "c997c69bd2196dd7b0a9eb7c0d74b20addb94d2a659357e69137ae17249d99ea",
    "crossplatform": "fa6c5f649de3f32886c1c4c21342546ef04b059acca418cf21a8b9c1f3045708",
    "data": "1e76bea5e66e0c7bbc6b877a7c49f6b88c1201c2fc2bce794c36cf25f7dc4c59",
    "delivery": "99f8b4667981ac8714caabac260dc54760d3c978d3cbf681506b0dd737a525b4",
    "discovery": "d5e37c43881306363e561cbed484120389aefcc9fd483ff0f571103813a6769b",
    "docs": "b89eb3a77d81ccbc053ef9bdf3c6161f710cc898b0f4333440d5c761349cf3e3",
    "eval": "95eb21c51275af0ddd1896cf3ce10e95433bb20b483c7f5ff390bb55f478ea43",
    "experiment": "2a3b667d18e1d7149d1ac0ba9f27e689ddaaa522412ecb51b03d90f716f67237",
    "flow": "cf3c34292ef43fcbf7984d1099401703582f6c48fc4b3db672e0153404cf1616",
    "growth": "5b468a5382b0fdec636093f477d7e29858e5597efd9bf3b04a1cdb90428b01fe",
    "market": "20c9fe90d33ffa9c75d05a7c6fc6cda7752558d40674f498780add1e3046678c",
    "marketing": "b05d4bfc4a2243342dc646cf81dff5a94d227214560f8411dc48550e4af0be0e",
    "memory": "df99fae20f8d377372397f47e857f0ca646dbc32d67125e4f7f088c91d987919",
    "metrics": "c71b5a2667eb13b0fb7d92a84d8ac5a4845da3dbdd53e743a91a4f703574da4e",
    "microsoft": "006863390ccefc3f6aa626ff598c73249c8cec88b465f3ff76f37d89338bbe3f",
    "ml": "c9ca23186326fe5e16450339ffeb5b35d8fcac6ecca442be57f2af406a92fa1e",
    "observability": "6d6db1a9fc7ffc63993f8351bb21522b7fccab84d2e7d7a5feb96fb62f8fdd49",
    "ops": "ce5ffd0a7c442057dbc17d76644ccf7c8469cc95bd9b4047b74ad507bf037371",
    "performance": "cbe56f3a3cb22583e440c9a5c877f75a6d81905c5a8c844ecc929b48118e01bb",
    "plan": "89e7c1f69ac98fdb9fa0aebc4076fbe8fbd8ab27da324aa8cbb3d44ca86931c1",
    "pricing": "0868d76e242aa7c6c28ed2a50526fc30e04a66cbcbcf0152ceb2713ca93580ef",
    "product": "fadce3254fd21a9f846f8512ecf142bfcc4b05bcdfda2a7a5efee7d2b9b1241e",
    "python": "049d2e5c47f8cc4235fbe53ec828fede8e0ccfda687b33c4ed7f6606728eb45b",
    "release": "9bf4df45f6ea04df88b7b1e30b4e8c335cd9c098f9efda50671102ba58d836ff",
    "research": "397515c97a79dd66d88b36139c36ef6b1673c85116bd6a93e10ef145a5f68496",
    "review": "ad038dc8e7e51c04192ccfa2b1b74a606d13d01031cbfa53b7cb74e05120133a",
    "router": "3089a8c8b6c43d3c30f1f859d0407944ab9af4928d875e2f3f9e7158623da673",
    "stack": "42e59af6f07ef9e7c7d00024682cc89e2fc95c296a5be0c726c2d5012712a620",
    "systems": "021adc71c5713727cc3237c9bfeef15edf6f64bf66fddfbbe8bc3225a67f62db",
    "testing": "83f3509a09eace2694ce19d34f685d009d5d0653c377feeef9b09f52fde033b7",
    "ui": "e1ca92a70b3ed5468ea31322e8eeaafcc5d89c77fc11f3dc5db2d0b666c4f458",
    "web": "35436654657b2af9c74241990e1992885f600d4d8797515e008bf893d3a7670a",
}
NVM_TAG = "v0.40.4"
# GitHub verified the annotated release tag. Pin the reviewed commit.
NVM_REF = "62387b8f92aa012d48202747fd75c40850e5e261"
DOCKER_REPOSITORY_SHA256 = "1500c1f56fa9e26b9b8f42452a553675796ade0807cdce11975eb98170b3a570"
MICROSOFT_REPOSITORY_SHA256 = "2fa9c05d591a1582a9aba276272478c262e95ad00acf60eaee1644d93941e3c6"
GH_REPOSITORY_SHA256 = "6084d5d7bd8e288441e0e94fc6275570895da18e6751f70f057485dc2d1a811b"
SOURCES = {
    "wsl": "https://learn.microsoft.com/windows/wsl/install",
    "base": "https://documentation.ubuntu.com/server/how-to/software/package-management/",
    "node": "https://github.com/nvm-sh/nvm",
    "codex": "https://github.com/openai/codex",
    "claude": "https://code.claude.com/docs/en/setup",
    "github": "https://github.com/cli/cli/blob/trunk/docs/install_linux.md",
    "git": "https://docs.github.com/en/account-and-profile/how-tos/email-preferences/setting-your-commit-email-address",
    "ollama": "https://docs.ollama.com/linux",
    "model": "https://ollama.com/library/gemma3:1b",
    "kit": "https://github.com/a-zcare/az-agent-kit",
    "docker": "https://docs.docker.com/engine/install/",
    "vscode": "https://code.visualstudio.com/docs/setup/linux",
    "continue": "https://marketplace.visualstudio.com/items?itemName=Continue.continue",
    "aider": "https://aider.chat/docs/install.html",
}
OPTIONAL = {"model", "docker", "vscode", "continue", "aider"}
WSL = 'wsl --install -d Ubuntu'
NVM_INIT = r'''
export NVM_DIR="${NVM_DIR:-$HOME/.nvm}"
export NVM_NODEJS_ORG_MIRROR=https://nodejs.org/dist
. "$NVM_DIR/nvm.sh"
nvm use --lts >/dev/null
'''.strip()
DOWNLOAD = "curl --proto '=https' --proto-redir '=https' -fsSL"
SCRIPT = '''work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
'''
GIT_SOURCE = "git -c core.hooksPath=/dev/null"
GIT_DOWNLOAD = '''export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 GIT_ALLOW_PROTOCOL=https GIT_TERMINAL_PROMPT=0
'''


class SetupError(ValueError):
    pass


def probe(*argv, timeout=5):
    try:
        result = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout,
                                env=os.environ | {"LC_ALL": "C", "NO_COLOR": "1", "GH_PROMPT_DISABLED": "1"})
    except (OSError, subprocess.SubprocessError):
        return None, ""
    raw = result.stdout
    # WSL writes UTF-16LE when output goes to a pipe.
    output = raw.decode("utf-16-le" if b"\x00" in raw else "utf-8", errors="replace")
    return result.returncode, output.strip("\ufeff\r\n ")


def works(*argv):
    return probe(*argv)[0] == 0


def wsl_host():
    return bool(os.getenv("WSL_DISTRO_NAME")) or bool(os.getenv("WSL_INTEROP"))


def wsl_state():
    if not wsl_host():
        return "na", {}
    status, _ = probe("wsl.exe", "--status")
    listed, listing = probe("wsl.exe", "--list", "--verbose")
    version = probe("cmd.exe", "/d", "/c", "ver")[1]
    build = re.search(r"\b\d+\.\d+\.\d+(?:\.\d+)?\b", version)
    labels = r"Ubuntu(?:-[0-9.]+)?"
    current = os.getenv("WSL_DISTRO_NAME", "")
    if re.fullmatch(r"[A-Za-z0-9_.-]+", current) and os_release().get("ID", "").strip('"') == "ubuntu":
        labels += "|" + re.escape(current)  # also recognize an imported Ubuntu distribution
    distros = re.findall(rf"^[ \t]*\*?[ \t]*({labels})[ \t]+[^\r\n]+[ \t]+([12])[ \t\r]*$",
                         listing, re.I | re.M)
    distro, generation = next((item for item in distros if item[0].casefold() == current.casefold()),
                              distros[0] if distros else ("", ""))
    details = {"windows": build[0] if build else "", "distro": distro, "generation": generation}
    if status == 0 and generation == "2":
        return ("ready" if distro.casefold() == current.casefold() else "wsl-other"), details
    if listed == 0 and not distro:
        return "missing", details
    if generation == "1":
        return "wsl1", details
    return "unknown", details


def node_path():
    nvm = Path(os.getenv("NVM_DIR") or Path.home() / ".nvm")
    if not (nvm / "nvm.sh").is_file():
        return None
    rc, output = probe("bash", "-c", NVM_INIT + '\ncommand -v node')
    return Path(output).parent if rc == 0 and Path(output).is_absolute() else None


def os_release():
    try:
        return dict(line.split("=", 1) for line in Path("/etc/os-release").read_text().splitlines()
                    if line.split("=", 1)[0] in {"ID", "VERSION_CODENAME"})
    except OSError:
        return {}


def git_state(logged_in):
    if not logged_in or not shutil.which("git"):
        return "needs-github"
    helper = probe("git", "config", "--global", "--get-all", "credential.https://github.com.helper")[1]
    name, email = (probe("git", "config", "--global", "--get", f"user.{key}")[1] for key in ("name", "email"))
    return "ready" if name and email and "gh auth git-credential" in helper else "configure"


def kit_state():
    import kit_setup
    import skill_kit

    home = Path.home().resolve()
    changed = []
    missing = 0
    try:
        for folder in kit_setup.TARGETS:
            for name, expected in KIT_HASHES.items():
                relative = Path(folder) / f"az-{name}/SKILL.md"
                path = home / relative
                if path.resolve() != path or (path.exists() and not path.is_file()):
                    changed.append({"file": str(relative), "status": "kit-different", "diff": "", "digest": "blocked"})
                    continue
                if not path.is_file():
                    missing += 1
                    continue
                installed = path.read_bytes()
                actual = hashlib.sha256(kit_setup.canonical(installed)).hexdigest()
                if actual != expected:
                    status, summary = kit_setup.difference(skill_kit.KITS / skill_kit.DEFAULT_KIT[0], KIT_REF, name, installed)
                    changed.append({"file": str(relative), "status": status, "diff": summary, "digest": actual})
        sources = skill_kit.config()["sources"]
        registered = any(source.get("name") == skill_kit.DEFAULT_KIT[0] and source.get("url")
                         and source.get("license") and source.get("revisions") for source in sources)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, subprocess.SubprocessError):
        return "unknown", {}
    details = {"files": changed, "missing": missing}
    if changed:
        return ("kit-different" if any(item["status"] == "kit-different" for item in changed)
                else "kit-outdated"), details
    if missing:
        return ("missing" if missing == len(KIT_HASHES) * len(kit_setup.TARGETS) else "kit-partial"), details
    return ("ready" if registered else "kit-unregistered"), details


def ollama_state():
    import models

    gpu = len(models.gpu_memory())
    if not shutil.which("ollama"):
        return ("missing", {"gpu": gpu}), ("needs-ollama", {})
    try:
        installed = models.local_models()
    except models.ModelError:
        return ("offline", {"gpu": gpu}), ("needs-ollama", {})
    running = " ".join(probe("ollama", "ps")[1].split())
    details = {"gpu": gpu, "using_gpu": bool(re.search(r"\b[1-9]\d?% GPU\b|\b100% GPU\b", running))}
    if any(models.canonical(row["name"]) == GEMMA for row in installed):
        return ("ready", details), ("ready", {})
    return ("ready", details), ("missing", {"path": str(models.store_path()), "free": models.disk_free()})


def tool_state(name):
    return "ready" if shutil.which(name) else "missing"


def check():
    import accounts

    nvm_bin = node_path()
    if nvm_bin and str(nvm_bin) not in os.environ.get("PATH", "").split(os.pathsep):
        os.environ["PATH"] = str(nvm_bin) + os.pathsep + os.environ.get("PATH", "")

    with ThreadPoolExecutor(max_workers=8) as pool:
        wsl = pool.submit(wsl_state)
        auth = {name: pool.submit(accounts.cli_status, name, require_chatgpt=(name == "codex")) for name in ("codex", "claude", "github")}
        ollama = pool.submit(ollama_state)
        extensions = pool.submit(probe, "code", "--list-extensions")
        kit = pool.submit(kit_state)
    auth = {name: result.result()["state"] for name, result in auth.items()}
    base = [name for name in BASE if not shutil.which(name)]
    editor = tool_state("code")
    docker = tool_state("docker")
    if docker == "ready" and not works("docker", "compose", "version"):
        docker = "needs-compose"
    extension_status, extension_list = extensions.result()
    ollama, model = ollama.result()
    rows = {
        "wsl": wsl.result(),
        "base": ("missing" if base else "ready", {"missing": base}),
        "node": ("ready" if nvm_bin and tool_state("node") == "ready" else "missing", {}),
        **{name: (value, {}) for name, value in auth.items()},
        "git": (git_state(auth["github"] == "signed-in"), {}),
        "ollama": ollama, "model": model,
        "kit": kit.result(),
        "docker": (docker, {}),
        "vscode": (editor, {}),
        "continue": ("needs-vscode" if editor == "missing" else "unknown" if extension_status != 0
                     else "ready" if "continue.continue" in extension_list.lower().splitlines() else "missing", {}),
        "aider": (tool_state("aider"), {}),
    }
    steps = []
    package_manager = "apt" if apt_system() else "dnf" if shutil.which("dnf") else None
    for step in SOURCES:
        status, details = rows[step]
        state = ("ok" if status in {"ready", "signed-in", "na"} else
                 "missing" if status == "missing" else "warning")
        action = ("install" if status == "missing" else "connect" if status in {"signed-out", "needs-chatgpt", "configure", "offline"}
                  else "install" if status == "wsl1" else None)
        if step == "kit":
            if status in {"kit-partial", "kit-unregistered"}:
                action = "install"
            elif status in {"kit-outdated", "kit-different"} and not any(
                    item["digest"] == "blocked" for item in details["files"]):
                action = "update"
        if step == "codex" and action == "install" and rows["node"][0] != "ready":
            status, state, action = "needs-node", "warning", None
        if step == "wsl" and rows["wsl"][0] == "wsl1" and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", details["distro"]):
            action = None
        source = "https://code.visualstudio.com/docs/remote/wsl" if step == "vscode" and wsl_host() else SOURCES[step]
        if package_manager == "dnf" and step in {"base", "github"}:
            source = "https://docs.fedoraproject.org/en-US/quick-docs/dnf/"
        if status == "missing" and package_manager == "dnf" and step in {"docker", "vscode"}:
            action = None  # The linked official instructions cover system-specific repositories.
        steps.append({"id": step, "status": status, "state": state, "details": details, "action": action,
                      "optional": step in OPTIONAL, "source": source})
    return {"platform": "wsl" if wsl_host() else "linux", "package_manager": package_manager,
            "steps": steps, "resume": next((item["id"] for item in steps
                                            if item["state"] != "ok" and not item["optional"]), None)}


def apt_repo(url, key_url, name, components, packages, *, checksum=None, prelude=""):
    verify = (f"printf '%s  %s\\n' {checksum} \"$work/key\" | sha256sum -c -\n"
              if checksum else "")
    return SCRIPT + prelude + f'''{DOWNLOAD} -o "$work/key" {key_url}
{verify}sudo install -D -m 0644 "$work/key" /etc/apt/keyrings/{name}
printf 'deb [arch=%s signed-by=/etc/apt/keyrings/{name}] %s %s\\n' "$(dpkg --print-architecture)" {url} {components} |
  sudo tee /etc/apt/sources.list.d/{name.split('.')[0]}.list >/dev/null
sudo apt-get update
sudo apt-get install --no-remove {packages}'''


def apt_system():
    return os_release().get("ID", "").strip('"') in {"ubuntu", "debian"}


def node_install():
    return GIT_DOWNLOAD + f'''export NVM_DIR="${{NVM_DIR:-$HOME/.nvm}}"
if [ ! -f "$NVM_DIR/nvm.sh" ]; then
  work=$(mktemp -d)
  trap 'rm -rf -- "$work"' EXIT
  {GIT_SOURCE} clone --no-checkout --depth=1 --branch {NVM_TAG} https://github.com/nvm-sh/nvm "$work/nvm"
  test "$({GIT_SOURCE} -C "$work/nvm" rev-parse HEAD)" = {NVM_REF}
  {GIT_SOURCE} -C "$work/nvm" checkout --detach {NVM_REF}
  mkdir -p "$(dirname "$NVM_DIR")"
  mv -T --no-clobber "$work/nvm" "$NVM_DIR"
  test ! -e "$work/nvm"
fi
export NVM_NODEJS_ORG_MIRROR=https://nodejs.org/dist
. "$NVM_DIR/nvm.sh" --no-use
nvm install --lts '''.rstrip()


def installer(url, shell="bash"):
    return SCRIPT + f'''{DOWNLOAD} -o "$work/install.sh" {url}
{shell} "$work/install.sh"'''


def kit_install(update=False):
    import skill_kit

    url = skill_kit.DEFAULT_KIT[1]
    cli = Path(__file__).resolve().with_name("az-agents.sh")
    checkout_depth = "" if update else "--depth=1 "
    install = (f'python3 {shlex.quote(str(cli.with_name("kit_setup.py")))} "$work/kit"' if update
               else 'python3 "$work/kit/scripts/install.py" --user --target all')
    return SCRIPT + GIT_DOWNLOAD + f'''{GIT_SOURCE} init "$work/kit"
{GIT_SOURCE} -C "$work/kit" fetch {checkout_depth}{url} {KIT_REF}
test "$({GIT_SOURCE} -C "$work/kit" rev-parse FETCH_HEAD)" = {KIT_REF}
{GIT_SOURCE} -C "$work/kit" checkout --detach {KIT_REF}
test -s "$work/kit/LICENSE"
{install}
env AZ_CENTER_ROOT={shlex.quote(str(cli.parent.parent))} bash {shlex.quote(str(cli))} skills migrate --ref {KIT_REF}'''


def git_connect():
    # Query public identifiers only. Keep existing commit identity fields.
    rc, public = probe("gh", "api", "--hostname", "github.com", "user",
                       "--jq", '[(.id | tostring), .login] | @tsv')
    account = re.fullmatch(r"([0-9]+)\t([A-Za-z0-9][A-Za-z0-9-]*)", public)
    if rc != 0 or not account:
        raise SetupError("Could not read the GitHub login and public account ID.")
    user_id, login = account.groups()
    noreply = f"{user_id}+{login}@users.noreply.github.com"
    commands = ["gh auth setup-git --hostname github.com"]
    for key, suggested in (("name", login), ("email", noreply)):
        field = f"user.{key}"
        if not probe("git", "config", "--global", "--get", field)[1]:
            commands.append(f'''if [ -z "$(git config --global --get {field})" ]; then
  git config --global {field} {shlex.quote(suggested)}
fi''')
    return "\n".join(commands)


def install_script(step, details):
    if step == "base":
        missing = [name for name in BASE if name in details["missing"]]
        if apt_system():
            packages = {"script": "util-linux", "ss": "iproute2"}
            return "sudo apt-get update\nsudo apt-get install " + " ".join(packages.get(name, name) for name in missing)
        if shutil.which("dnf"):
            packages = {"script": "/usr/bin/script", "ss": "iproute"}
            return "sudo dnf install " + " ".join(packages.get(name, name) for name in missing)
    if step == "node":
        return node_install()
    if step == "codex":
        return NVM_INIT + "\nnpm install --global --ignore-scripts --registry=https://registry.npmjs.org @openai/codex"
    if step == "claude":
        return installer("https://claude.ai/install.sh")
    if step == "github":
        if apt_system():
            return apt_repo("https://cli.github.com/packages", "https://cli.github.com/packages/githubcli-archive-keyring.gpg",
                            "github-cli.gpg", "stable main", "gh", checksum=GH_REPOSITORY_SHA256)
        if shutil.which("dnf"):
            return "sudo dnf install gh"
    if step == "ollama":
        return installer("https://ollama.com/install.sh", "sh")
    if step == "model":
        return f"OLLAMA_HOST=127.0.0.1:11434 ollama pull {GEMMA}"
    if step == "kit":
        return kit_install()
    if step == "docker" and apt_system():
        distro = os_release().get("ID", "").strip('"')
        return apt_repo(f"https://download.docker.com/linux/{distro}",
                        f"https://download.docker.com/linux/{distro}/gpg", "docker.asc", '"$VERSION_CODENAME" stable',
                        "docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin",
                        checksum=DOCKER_REPOSITORY_SHA256, prelude='. /etc/os-release\n: "${VERSION_CODENAME:?}"\n')
    if step == "vscode":
        if wsl_host():
            return ("winget.exe install --exact --id Microsoft.VisualStudioCode --source winget\n"
                    "winget.exe list --exact --id Microsoft.VisualStudioCode --source winget")
        if apt_system():
            return apt_repo("https://packages.microsoft.com/repos/code", "https://packages.microsoft.com/keys/microsoft.asc",
                            "vscode.asc", "stable main", "code", checksum=MICROSOFT_REPOSITORY_SHA256)
    if step == "continue":
        return "code --install-extension Continue.continue"
    if step == "aider":
        return installer("https://aider.chat/install.sh", "sh")
    raise SetupError("See the official instructions for this operating system.")


CONNECT = {
    "codex": "codex login",
    "claude": "claude auth login",
    "github": "gh auth login --hostname github.com --git-protocol https --web",
    "ollama": "sudo systemctl start ollama",
}


def plan(action, row):
    step, details = row["id"], row["details"]
    if row["action"] != action:
        raise SetupError("This action is unavailable. Check the setup state again.")
    if step == "wsl":
        if row["status"] == "wsl1" and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", details["distro"]):
            raise SetupError("Unexpected WSL distribution name.")
        command = (f'wsl --set-version {details["distro"]} 2' if row["status"] == "wsl1"
                   else WSL)
        shell = "windows"
    elif action == "connect":
        command = git_connect() if step == "git" else CONNECT[step]
        shell = "bash"
    else:
        command = kit_install(update=True) if action == "update" and step == "kit" else install_script(step, details)
        shell = "bash"
    result = {"action": action, "step": step, "command": command, "shell": shell,
              "admin": step == "wsl", "source": row["source"]}
    if step == "model":
        from models import manifest_size, ModelError
        try:
            size = manifest_size(GEMMA)
        except ModelError:
            raise SetupError("Could not verify download size in the Ollama registry.") from None
        if details["free"] is None or details["free"] < size:
            raise SetupError("There is not enough confirmed free space in the Ollama store.")
        result.update(size=size, path=details["path"], model=GEMMA)
    if step == "kit":
        result["files"] = details.get("files", [])
    result["approval"] = hashlib.sha256(json.dumps(result, sort_keys=True).encode()).hexdigest()
    return result


def execute(preview):
    if preview["shell"] == "windows":
        # Validated fixed WSL commands and distro names only. UAC is explicit.
        lines = preview["command"].replace("\n", " && ")
        return subprocess.run([
            "powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
            f"$p = Start-Process cmd.exe -Verb RunAs -ArgumentList '/d /c {lines}' -Wait -PassThru; "
            "if (!$p) { exit 1 }; if ($p.ExitCode -eq 3010) { exit 0 }; exit $p.ExitCode",
        ]).returncode
    return subprocess.run(["bash", "-e", "-o", "pipefail", "-c", preview["command"]],
                          cwd=Path.home()).returncode


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("check", "install", "connect", "update"))
    parser.add_argument("step", choices=tuple(SOURCES), nargs="?")
    parser.add_argument("--confirm", metavar="APPROVAL")
    parser.add_argument("--admin-restart", action="store_true")
    args = parser.parse_args(argv)
    if args.action == "check":
        if args.step or args.confirm or args.admin_restart:
            parser.error("use setup check without arguments")
        print(json.dumps(check()))
        return 0
    if not args.step:
        parser.error("specify a setup step")
    try:
        row = next(item for item in check()["steps"] if item["id"] == args.step)
        if row["state"] == "ok":
            print(json.dumps({"status": "already-ready"}))
            return 0
        preview = plan(args.action, row)
        if not args.confirm:
            print(json.dumps(preview))
            return 0
        if args.confirm != preview["approval"] or preview["admin"] != args.admin_restart:
            raise SetupError("The plan or confirmation changed. Review the commands again.")
        if not all(stream.isatty() for stream in (sys.stdin, sys.stdout, sys.stderr)):
            raise SetupError("Start this step from a visible terminal.")
        import fcntl

        lock = Path(os.getenv("XDG_CONFIG_HOME") or Path.home() / ".config") / "az-agents/setup.lock"
        lock.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with lock.open("a") as handle:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise SetupError("Another setup action is running.") from None
            # Re-check after obtaining the lock. The read-only plan may already be obsolete.
            row = next(item for item in check()["steps"] if item["id"] == args.step)
            if row["state"] == "ok":
                print(json.dumps({"status": "already-ready"}))
                return 0
            latest = plan(args.action, row)
            if preview["approval"] != latest["approval"]:
                raise SetupError("The plan changed. Review the commands again.")
            if execute(latest):
                raise SetupError("The setup command failed. Review the terminal and check again.")
        print(json.dumps({"status": "restart-if-required" if preview["admin"] else "completed"}))
        return 0
    except (SetupError, OSError) as error:
        print(json.dumps({"error": str(error) if isinstance(error, SetupError) else "Setup could not complete."}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
