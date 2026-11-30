#!/usr/bin/env python3
"""Inspect and manage the loopback Ollama store. Commands return JSON."""
import fcntl
from http.client import HTTPException
import json
import os
from pathlib import Path
import pwd
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from urllib.parse import unquote, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

import executors
import miniyaml

LOCAL_URLS = ("http://127.0.0.1:11434", "http://localhost:11434")
OLLAMA = "http://127.0.0.1:11434"
COMPONENT = r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}"
NAME = re.compile(rf"{COMPONENT}(?:/{COMPONENT}){{0,2}}(?::{COMPONENT})?")
HF = re.compile(rf"({COMPONENT})/({COMPONENT})(?::{COMPONENT})?")
HF_HOSTS = ("hf.co", "huggingface.co")
REGISTRY = "registry.ollama.ai"
ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
PROGRESS = re.compile(
    r"(pulling|copying|uploading)\s+(?:file\s+)?(?:sha256:)?([a-f0-9]{8,64})(?:\.\.\.)?:?\s+(\d{1,3})%"
)
PROGRESS_LINE = re.compile(rb"[\r\n]+|\x1b\[(?:0)?K")
STAGES = {
    "pulling manifest": "manifest", "verifying sha256 digest": "verify", "writing manifest": "write",
    "gathering model components": "prepare", "creating new layer": "create",
    "parsing GGUF": "prepare", "copying file": "copy", "uploading": "copy",
}


class ModelError(ValueError):
    pass


class RegistryRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urlsplit(newurl)
        if target.scheme == "https" and target.netloc in (*HF_HOSTS, REGISTRY):
            return super().redirect_request(req, fp, code, msg, headers, newurl)
        raise ModelError("Unexpected model registry redirect.")


def read_json(url, *, local=False):
    opener = build_opener(ProxyHandler({}), RegistryRedirect()) if local else build_opener(RegistryRedirect())
    request = Request(url, headers={"Accept": "application/vnd.docker.distribution.manifest.v2+json, application/json"})
    with opener.open(request, timeout=5) as response:
        return json.loads(response.read(4 * 1024 * 1024 + 1))


def normalize_hf(value):
    if not isinstance(value, str) or any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise ModelError("Enter a Hugging Face model link.")
    value = value.strip()
    if "://" not in value:
        value = "https://" + value
    url = urlsplit(value)
    if url.scheme != "https" or url.netloc.lower() not in HF_HOSTS:
        raise ModelError("Use an HTTPS link on Hugging Face.")
    path = unquote(url.path.removeprefix("/").removesuffix("/"))
    parts = path.split("/")
    if len(parts) == 5 and parts[2] in ("blob", "resolve") and parts[3] == "main":
        if parts[4].lower().endswith(".gguf"):
            path = f"{parts[0]}/{parts[1]}:{parts[4]}"
    if not HF.fullmatch(path):
        raise ModelError("Enter a repository link or a GGUF file link from the main branch.")
    return f"hf.co/{path}"


def model_name(value, *, local=False):
    if (not isinstance(value, str) or not NAME.fullmatch(value)
            or (local and (value.count("/") > 1 or "/" in value and "." in value.split("/")[0]))):
        raise ModelError("Enter an Ollama model name and optional tag.")
    return value


def canonical(name):
    name = name.lower().removeprefix(REGISTRY + "/").removeprefix("library/")
    name = name.replace("huggingface.co/", "hf.co/", 1) if name.startswith("huggingface.co/") else name
    return name if ":" in name.rsplit("/", 1)[-1] else name + ":latest"


def manifest_url(name):
    if name.startswith("hf.co/"):
        host, repo = name.split("/", 1)
    else:
        host, repo = REGISTRY, name if "/" in name else f"library/{name}"
    repo, _, tag = repo.partition(":")
    if "cloud" in (tag or repo.rsplit("/", 1)[-1]).lower().split("-"):
        raise ModelError("Choose a model that runs locally.")
    return f"https://{host}/v2/{repo}/manifests/{tag or 'latest'}"


def manifest_size(name):
    url = manifest_url(name)
    try:
        manifest = read_json(url)
        layers = [manifest["config"], *manifest["layers"]]
        if not any(layer.get("mediaType") == "application/vnd.ollama.image.model" for layer in layers):
            raise ValueError()
        sizes = [layer["size"] for layer in layers]
        if any(type(size) is not int or size < 0 for size in sizes) or not sum(sizes):
            raise ValueError()
        return sum(sizes)
    except (OSError, HTTPException, ValueError, KeyError, TypeError, AttributeError):
        raise ModelError("Could not estimate the size of this local model from its registry.") from None


def local_models():
    try:
        rows = read_json(OLLAMA + "/api/tags", local=True)["models"]
        return [row for row in rows if isinstance(row.get("name"), str) and not row.get("remote_host")]
    except (OSError, HTTPException, ValueError, KeyError, TypeError, AttributeError):
        raise ModelError("Local Ollama is unavailable. Start it in Services.") from None


def output(*argv):
    return subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          errors="replace", timeout=3, check=True).stdout.strip()


def store_path():
    override = executors._local_config("AZ_OLLAMA_MODELS_DIR", "")
    if override:
        return Path(override).expanduser()
    # The system service usually runs under the ollama account, independently of the UI.
    try:
        props = dict(line.split("=", 1) for line in output(
            "systemctl", "show", "ollama", "-p", "User", "-p", "ActiveState", "-p", "Environment",
        ).splitlines() if "=" in line)
        if props.get("ActiveState") == "active":
            env = dict(item.split("=", 1) for item in shlex.split(props.get("Environment", "")) if "=" in item)
            if env.get("OLLAMA_MODELS"):
                return Path(env["OLLAMA_MODELS"])
            home = env.get("HOME") or pwd.getpwnam(props.get("User") or "root").pw_dir
            return Path(home) / ".ollama/models"
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        pass
    return Path(os.getenv("OLLAMA_MODELS") or Path.home() / ".ollama/models")


def disk_free():
    path = store_path()
    while not path.exists() and path != path.parent:
        path = path.parent
    try:
        return shutil.disk_usage(path).free
    except OSError:
        return None


def gpu_memory():
    try:
        values = output("nvidia-smi", "--query-gpu=memory.free,memory.total", "--format=csv,noheader,nounits")
        return [{"free": int(free) * 2**20, "total": int(total) * 2**20}
                for free, total in (line.split(",") for line in values.splitlines())]
    except (ValueError, OSError, subprocess.SubprocessError):
        pass
    cards = []
    for path in sorted(Path("/sys/class/drm").glob("card[0-9]*/device/mem_info_vram_total")):
        try:
            total = int(path.read_text())
            used = int(path.with_name("mem_info_vram_used").read_text())
            cards.append({"free": max(0, total - used), "total": total})
        except (OSError, ValueError):
            continue
    return cards


def stack_yaml(path):
    try:
        result = miniyaml.loads(path.read_text(encoding="utf-8"))
        return result if isinstance(result, dict) else {}
    except (OSError, ValueError):
        return {}


def service_usage():
    stack = Path(os.getenv("AZ_STACK_DIR") or Path.home() / "local-ai")
    lite = set()
    for item in stack_yaml(stack / "litellm/config.yaml").get("model_list") or []:
        params = item.get("litellm_params") if isinstance(item, dict) else None
        if not isinstance(params, dict):
            continue
        model, base = params.get("model", ""), params.get("api_base", OLLAMA)
        if isinstance(model, str) and model.startswith(("ollama/", "ollama_chat/")) and base in LOCAL_URLS:
            lite.add(canonical(model.split("/", 1)[1]))
    services = stack_yaml(stack / "compose.yaml").get("services")
    web = services.get("open-webui") if isinstance(services, dict) else None
    env = web.get("environment") if isinstance(web, dict) else None
    if not isinstance(env, dict) or env.get("OLLAMA_BASE_URL") not in LOCAL_URLS:
        return lite, False, set()
    defaults = env.get("DEFAULT_MODELS")
    configured = {canonical(name.strip()) for name in defaults.split(",") if name.strip()} if isinstance(defaults, str) else set()
    embedding = env.get("RAG_EMBEDDING_MODEL")
    if (env.get("RAG_EMBEDDING_ENGINE") == "ollama" and isinstance(embedding, str)
            and env.get("RAG_OLLAMA_BASE_URL", env["OLLAMA_BASE_URL"]) in LOCAL_URLS):
        configured.add(canonical(embedding))
    return lite, True, configured


def inventory():
    from runner import model as qwen_model

    qwen = executors.load()["qwen"].get("model") or qwen_model()
    lite, webui, configured = service_usage()
    try:
        rows, available = local_models(), True
    except ModelError:
        rows, available = [], False
    return {"available": available, "disk_free": disk_free(), "gpus": gpu_memory(), "qwen": qwen,
            "job": job_status(), "models": [
                {"name": row["name"], "size": row.get("size"), "modified_at": row.get("modified_at"),
                 "qwen": canonical(row["name"]) == canonical(qwen),
                 "litellm": canonical(row["name"]) in lite,
                 "open_webui": "configured" if canonical(row["name"]) in configured else webui}
                for row in rows]}


def gguf_path(value):
    if not isinstance(value, str) or any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise ModelError("Choose a local GGUF file.")
    if re.match(r"^[A-Za-z]:[\\/]", value):
        try:
            value = output("wslpath", "-u", value)
        except (OSError, subprocess.SubprocessError):
            raise ModelError("Windows path is unavailable in this WSL distribution.") from None
    if value.startswith("\\\\"):
        parts = value[2:].split("\\", 2)
        if (len(parts) == 3 and parts[0].lower() in ("wsl.localhost", "wsl$")
                and parts[1].lower() == os.getenv("WSL_DISTRO_NAME", "").lower()):
            value = "/" + parts[2].replace("\\", "/")
    path = Path(value).expanduser()
    modelfile_text(path)
    try:
        if not path.is_file():
            raise OSError()
        path = path.resolve(strict=True)
        modelfile_text(path)
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK), "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or stream.read(4) != b"GGUF":
                raise OSError()
    except OSError:
        raise ModelError("Select a readable local file with a GGUF header.") from None
    return path, info.st_size


def modelfile_text(path):
    if (not path.is_absolute() or path.suffix.lower() != ".gguf"
            or any(ord(char) < 32 or ord(char) == 127 or char == '"' for char in str(path))):
        raise ModelError("Select an absolute GGUF file path without quotes or control characters.")
    # Ollama interprets FROM paths as Go filepath globs.
    escaped = re.sub(r"([\\*?\[\]])", lambda match: "\\" + match[0], str(path))
    return f'FROM "{escaped}"\n'


def preview(data):
    source = data.get("source")
    installed = local_models()
    path = None
    if source == "gguf":
        name = model_name(data.get("name"), local=True)
        path, size = gguf_path(data.get("value"))
    elif source in ("ollama", "hf"):
        value = data.get("value")
        name = normalize_hf(value) if source == "hf" else model_name(value, local=True)
        size = manifest_size(name)
    else:
        raise ModelError("Select a model source.")
    free = disk_free()
    existing = any(canonical(row["name"]) == canonical(name) for row in installed)
    return {"name": name, "size": size, "disk_free": free, "exists": existing,
            "fits": free is not None and size <= free}, path


def job_path():
    return Path(os.getenv("XDG_CONFIG_HOME", Path.home() / ".config")) / "az-agents/model-job.json"


def job_lock():
    path = job_path()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(path.with_suffix(".lock"), os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BaseException:
        os.close(fd)
        raise
    return fd


def job_status():
    try:
        job = json.loads(job_path().read_text())
    except (OSError, ValueError):
        return None
    if isinstance(job, dict) and job.get("state") == "running":
        try:
            fd = job_lock()
        except BlockingIOError:
            return job
        try:
            job = json.loads(job_path().read_text())
            if job.get("state") == "running":
                return {**job, "state": "interrupted"}
        finally:
            os.close(fd)
    return job if isinstance(job, dict) else None


def write_job(job):
    path = job_path()
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as stream:
        json.dump(job, stream)
    os.replace(stream.name, path)


def ollama_env():
    return dict(os.environ, OLLAMA_HOST=OLLAMA, NO_PROXY="127.0.0.1,localhost",
                no_proxy="127.0.0.1,localhost", TERM="xterm", LC_ALL="C.UTF-8")


def parse_progress(line):
    line = ANSI.sub("", line)
    if match := PROGRESS.search(line):
        operation, layer, percent = match.groups()
        return ("download" if operation == "pulling" else "copy", layer, min(100, int(percent)))
    for label, stage in STAGES.items():
        if label in line:
            return stage, None, None
    return None


def run_ollama(command, job, lock_fd):
    with subprocess.Popen(["ollama", *command], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                          stderr=subprocess.PIPE, pass_fds=(lock_fd,), env=ollama_env()) as proc:
        written = 0.0
        pending = b""
        shown = None
        while chunk := proc.stderr.read1(8192):
            *lines, pending = PROGRESS_LINE.split(pending + chunk)
            pending = pending[-8192:]
            # The CLI redraws old lines as well as the current stage.
            updates = [update for line in lines if (update := parse_progress(line.decode(errors="replace")))]
            if not updates:
                continue
            stage, _, percent = updates[-1]
            if stage in ("download", "copy"):
                percentages = [value for label, _, value in updates if label == stage and value is not None]
                percent = min(percentages) if percentages else None
            now = time.monotonic()
            if shown != (stage, percent) and now - written >= 0.5:
                job.update(stage=stage, percent=percent)
                write_job(job)
                shown, written = (stage, percent), now
        return proc.wait() == 0


def worker(lock_fd):
    data = json.load(sys.stdin)
    job = {"name": data["name"], "state": "running", "stage": "prepare", "percent": None}
    try:
        write_job(job)
        with tempfile.TemporaryDirectory(prefix="az-model-") as temp:
            if data.get("path"):
                path, size = gguf_path(data["path"])
                if size != data["size"]:
                    raise ModelError("The GGUF file changed.")
                modelfile = Path(temp) / "Modelfile"
                modelfile.write_text(modelfile_text(path), encoding="utf-8")
                command = ["create", data["name"], "-f", str(modelfile)]
            else:
                command = ["pull", data["name"]]
            job["state"] = "done" if run_ollama(command, job, lock_fd) else "failed"
    except (OSError, ValueError, subprocess.SubprocessError):
        job["state"] = "failed"
    finally:
        write_job(job)
        os.close(lock_fd)


def mutate(action, data):
    try:
        lock_fd = job_lock()
    except BlockingIOError:
        raise ModelError("A model operation is already running.") from None
    try:
        if action in ("start", "remove") and (job_path().parent / "session.json").exists():
            raise ModelError("Restore the saved session first.")
        if action == "start":
            result, path = preview(data)
            if data.get("size") != result["size"] or data.get("name_checked") != result["name"]:
                raise ModelError("The model estimate changed. Review its size again.")
            if not result["fits"]:
                raise ModelError("Available disk space is insufficient or unknown.")
            if path and result["exists"]:
                raise ModelError("That model name already exists. Choose another name.")
            if not shutil.which("ollama"):
                raise ModelError("The Ollama CLI is unavailable.")
            job = {"name": result["name"], "state": "running", "stage": "prepare", "percent": None}
            write_job(job)
            try:
                proc = subprocess.Popen([sys.executable, __file__, "_worker", str(lock_fd)],
                                        stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                        start_new_session=True, pass_fds=(lock_fd,))
                with proc.stdin:
                    proc.stdin.write(json.dumps({"name": result["name"], "size": result["size"],
                                                 "path": str(path) if path else None}).encode())
            except OSError:
                write_job({**job, "state": "failed"})
                raise
            return job
        name = model_name(data.get("name"))
        row = next((row for row in local_models() if row["name"] == name), None)
        if row is None:
            raise ModelError("This model is no longer installed.")
        if action == "default":
            executors.save_override("qwen", {"model": name})
        elif action == "remove" and data.get("confirm") is True:
            result = subprocess.run(["ollama", "rm", name], capture_output=True, stdin=subprocess.DEVNULL,
                                    env=ollama_env(), timeout=15)
            if result.returncode:
                raise ModelError("Ollama could not remove the model.")
        else:
            raise ModelError("Confirm removal before deleting a model.")
        return {"ok": True}
    finally:
        os.close(lock_fd)


def main():
    action = sys.argv[1] if len(sys.argv) > 1 else "list"
    if action == "_worker":
        return worker(int(sys.argv[2]))
    try:
        if action in ("list", "job"):
            result = inventory() if action == "list" else {"job": job_status()}
        else:
            data = json.load(sys.stdin)
            if not isinstance(data, dict):
                raise ModelError("Expected a JSON object.")
            if action == "preview":
                result, _ = preview(data)
            elif action in ("start", "default", "remove"):
                result = mutate(action, data)
            else:
                raise ModelError("Use models list, job, preview, start, default or remove.")
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except ModelError as error:
        print(json.dumps({"error": str(error)}))
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        print(json.dumps({"error": "Could not complete the model operation."}))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
