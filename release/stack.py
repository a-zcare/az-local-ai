#!/usr/bin/env python3
"""Per-installation configuration and lifecycle for the Windows distribution."""
import argparse
import fcntl
import hashlib
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import tarfile
import time
import urllib.error
import urllib.request
from pathlib import Path

import ollama_models
import gpu

ROOT = Path(__file__).resolve().parents[1]
PRESETS = json.loads((ROOT / "release/components.json").read_text())
CATALOG = json.loads((ROOT / "release/model-catalog.json").read_text())
ENDPOINTS = {
    "ollama": (11435, "/api/tags", "/"),
    "open-webui": (3002, "/health", "/"),
    "searxng": (8889, "/healthz", "/"),
    "qdrant": (6334, "/collections", "/dashboard"),
    "n8n": (5679, "/healthz", "/"),
    "comfyui": (8192, "/system_stats", "/"),
    "litellm": (4002, "/health/readiness", "/docs"),
    "mcp": (8012, "/filesystem/openapi.json", "/docs"),
    "voice": (8022, "/health", "/"),
}
CONTAINERS = {"ollama", "open-webui", "searxng", "qdrant", "n8n"}
ADDONS = {"ai-teacher", "ollama", "open-webui", "searxng", "qdrant", "n8n",
          "comfyui", "litellm", "mcp", "whisper", "silero", "kokoro",
          "paddleocr", "docling", "playwright", "aider", "continue",
          "codex-gpt", "codex-qwen"}
VOICE = {"whisper", "silero", "kokoro"}
DEPENDENCIES = {
    "open-webui": {"ollama"}, "codex-qwen": {"ollama"},
    "aider": {"ollama"}, "continue": {"ollama"}, "litellm": {"ollama"},
}


def selection(profile, custom=None):
    selected = set()
    for item in PRESETS[profile] if custom is None else custom:
        selected.update(selection(item[1:]) if item.startswith("@") and custom is None else [item])
    if selected - ADDONS:
        raise ValueError(f"Unknown components: {sorted(selected - ADDONS)}")
    if "ai-teacher" in selected and not selected & {"codex-gpt", "codex-qwen"}:
        selected.add("codex-gpt")
    for name in tuple(selected):
        selected.update(DEPENDENCIES.get(name, set()))
    return selected


def model_for(ram, vram):
    if ram >= 24 and vram >= 8:
        return "qwen3:8b"
    if ram >= 12:
        return "qwen3:4b"
    return "qwen3:1.7b"


def allocate(reserved=()):
    used = set(reserved)
    result = {}
    for name, (port, _, _) in ENDPOINTS.items():
        while port < 65536:
            with socket.socket() as sock:
                try:
                    if port not in used:
                        sock.bind(("0.0.0.0", port))
                        break
                except OSError:
                    pass
            port += 1
        else:
            raise RuntimeError(f"No free port for {name}")
        used.add(port)
        result[name] = port
    return result


def write(path, value):
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(value, encoding="utf-8")
    temp.replace(path)


def write_json(path, value):
    write(path, json.dumps(value, indent=2) + "\n")


def run(*cmd, **kwargs):
    return subprocess.run(cmd, check=True, **kwargs)


class Stack:
    def __init__(self, base, config, host_free=None):
        self.base = base
        self.host_free = host_free
        self.config = config
        self.selected = set(config["components"])
        self.active = self.selected & ENDPOINTS.keys()
        if self.selected & VOICE:
            self.active.add("voice")
        self.ports = config["ports"]
        self.project = config["project"]
        self.model = config["model"]
        self.env = dict(os.environ, LOCAL_AI_HOME=str(base),
                        DOCKER_HOST="unix:///var/run/docker.sock",
                        UV_TOOL_DIR=str(base / "uv-tools"),
                        UV_TOOL_BIN_DIR=str(base / "bin"),
                        UV_CACHE_DIR=str(base / "cache/uv"),
                        XDG_CACHE_HOME=str(base / "cache"),
                        PLAYWRIGHT_BROWSERS_PATH=str(base / "browsers"))
        for key in ("DOCKER_CONTEXT", "DOCKER_TLS_VERIFY", "DOCKER_CERT_PATH"):
            self.env.pop(key, None)
        self.env["PATH"] = f"{base / 'bin'}:{base / 'node/bin'}:{self.env['PATH']}"
        self.compose_file = base / "compose.json"

    def url(self, name, path=""):
        return f"http://127.0.0.1:{self.ports[name]}{path}"

    def compose(self, *args, **kwargs):
        return run("docker", "compose", "--project-name", self.project,
                   "--file", str(self.compose_file), *args, env=self.env, **kwargs)

    def setup(self):
        images = json.loads((ROOT / "configs/images.lock.json").read_text())
        services = {}
        for name in sorted(self.active & CONTAINERS):
            services[name] = {"image": images.get(name), "restart": "unless-stopped"}
        if "ollama" in services:
            services["ollama"].update(
                image="ollama/ollama@sha256:910d0d8107b538fb0894e63163eb195de0cc7aefcbc666dc62d3b18f71124592", network_mode="host",
                environment={"OLLAMA_HOST": f"127.0.0.1:{self.ports['ollama']}",
                             "OLLAMA_NO_CLOUD": "1", "OLLAMA_MAX_LOADED_MODELS": "1",
                             "OLLAMA_NUM_PARALLEL": "1", "OLLAMA_CONTEXT_LENGTH": "8192"},
                volumes=[self.mount("ollama", "/root/.ollama")])
            self.configure_ollama(services["ollama"], self.config.get("ollama_backend", "cpu"))
        for name, path, port in (
            ("searxng", "/etc/searxng", 8080), ("qdrant", "/qdrant/storage", 6333),
            ("n8n", "/home/node/.n8n", 5678),
        ):
            if name in services:
                services[name].update(
                    ports=[f"127.0.0.1:{self.ports[name]}:{port}"],
                    volumes=[self.mount(name, path)])
        if "qdrant" in services:
            services["qdrant"]["environment"] = {
                "QDRANT__STORAGE__SNAPSHOTS_PATH": "/qdrant/storage/snapshots"
            }
        if "n8n" in services:
            origin = f"http://localhost:{self.ports['n8n']}"
            services["n8n"]["environment"] = {
                "N8N_EDITOR_BASE_URL": origin, "WEBHOOK_URL": origin + "/",
                "N8N_ENCRYPTION_KEY": self.config["keys"]["n8n"],
                "N8N_LISTEN_ADDRESS": "0.0.0.0", "N8N_HOST": "localhost",
                "N8N_PORT": "5678", "N8N_PROTOCOL": "http",
            }
        if "searxng" in services:
            services["searxng"]["environment"] = {
                "SEARXNG_SECRET": self.config["keys"]["searxng"]
            }
        if "open-webui" in services:
            services["open-webui"].update(
                network_mode="host", volumes=[self.mount("open-webui", "/app/backend/data")],
                environment=self.webui_environment())
        if services:
            self.prepare_storage(services)
        write_json(self.compose_file, {"services": services})

    @staticmethod
    def configure_ollama(service, backend):
        env = service["environment"]
        env["OLLAMA_VULKAN"] = "0"
        if backend == "gpu":
            env.pop("CUDA_VISIBLE_DEVICES", None)
            env.pop("OLLAMA_FLASH_ATTENTION", None)
            service["gpus"] = [{"driver": "nvidia", "count": "all"}]
        else:
            service.pop("gpus", None)
            env["CUDA_VISIBLE_DEVICES"] = "-1"
            env["OLLAMA_FLASH_ATTENTION"] = "false"

    def set_compute(self, mode, *, start=False):
        if "ollama" not in self.active:
            raise ValueError("Ollama is not installed")
        backend, reason = gpu.resolve(mode, self.env)
        print(f"Ollama: {mode} -> {backend} ({reason})", flush=True)
        services = json.loads(self.compose_file.read_text())
        before = self.compose_file.read_text()
        old_config = self.config.copy()
        was_running = self.running("ollama")
        previous_backend = old_config.get("ollama_backend", "cpu")
        self.configure_ollama(services["services"]["ollama"], backend)
        write_json(self.compose_file, services)
        self.config.update(ollama_mode=mode, ollama_backend=backend)
        try:
            self.compose("config", "--quiet")
            if was_running or start:
                self.start_ollama()
                if self.model in {item["name"] for item in self.probe("ollama")["models"]}:
                    self.verify_acceleration(self.model)
        except (OSError, RuntimeError, subprocess.CalledProcessError):
            write(self.compose_file, before)
            self.config.update(old_config, ollama_mode=old_config.get("ollama_mode", "cpu"),
                               ollama_backend=previous_backend)
            if was_running:
                self.start_ollama()
            raise
        write_json(self.base / "installation.json", self.config)

    def start_ollama(self):
        if self.config.get("ollama_mode") == "gpu" and self.config.get("ollama_backend") != "gpu":
            raise RuntimeError("GPU mode requires a working NVIDIA runtime")
        try:
            self.compose("up", "-d", "--no-deps", "--pull", "missing", "ollama")
            self.wait("ollama", timeout=120)
        except (OSError, RuntimeError, subprocess.CalledProcessError):
            if self.config.get("ollama_mode") != "auto" or self.config.get("ollama_backend") != "gpu":
                raise
            self.fallback_ollama("NVIDIA startup failed")

    def fallback_ollama(self, reason):
        print(f"{reason}. Retrying Ollama on CPU.", flush=True)
        services = json.loads(self.compose_file.read_text())
        self.configure_ollama(services["services"]["ollama"], "cpu")
        write_json(self.compose_file, services)
        self.config["ollama_backend"] = "cpu"
        self.compose("up", "-d", "--no-deps", "--pull", "missing", "ollama")
        self.wait("ollama", timeout=120)
        if self.compose_file.name == "compose.json":
            write_json(self.base / "installation.json", self.config)

    def ollama_api(self, path, payload=None, timeout=10):
        request = urllib.request.Request(self.url("ollama", path),
                                        data=json.dumps(payload).encode() if payload is not None else None,
                                        headers={"Content-Type": "application/json"})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(request, timeout=timeout) as response:
                return json.load(response)
        except urllib.error.HTTPError as error:
            detail = error.read(2048).decode(errors="replace")
            raise RuntimeError(f"Ollama {path}: HTTP {error.code}: {detail}") from error

    def verify_acceleration(self, model):
        if self.config.get("ollama_backend") != "gpu":
            return
        cid = self.compose("ps", "-q", "ollama", capture_output=True, text=True).stdout.strip()
        process = run("docker", "inspect", "--format", "{{.State.StartedAt}}", cid, env=self.env,
                      capture_output=True, text=True).stdout.strip()
        stamp = {"container": cid, "started": process, "model": model}
        marker = self.base / "ollama-cuda.json"
        if marker.is_file() and json.loads(marker.read_text()) == stamp:
            return
        try:
            result = self.ollama_api("/api/generate", {
                "model": model, "prompt": "Reply OK.", "think": False, "stream": False,
                "keep_alive": "2m", "options": {"num_predict": 4},
            }, timeout=180)
            loaded = self.ollama_api("/api/ps")["models"]
            if not result.get("done") or not result.get("eval_count") or not any(
                item["name"] == model and item["size_vram"] > 0 for item in loaded
            ):
                raise RuntimeError("Inference ran without measurable VRAM use")
        except (OSError, RuntimeError, ValueError) as error:
            if self.config.get("ollama_mode") != "auto":
                raise RuntimeError(f"NVIDIA inference validation failed: {error}") from error
            self.fallback_ollama(f"NVIDIA inference validation failed: {error}")
            return
        write_json(marker, stamp)
        print(f"NVIDIA inference and VRAM use verified for {model}", flush=True)

    def mount(self, name, target):
        return {"type": "bind", "source": str(self.base / "storage" / name), "target": target}

    def prepare_storage(self, services):
        for name in services:
            (self.base / "storage" / name).mkdir(parents=True, exist_ok=True, mode=0o755)
        if "ollama" in services:
            ollama_models.initialize(self.base / "storage/ollama/models")
        if "searxng" in services:
            settings = self.base / "storage/searxng/settings.yml"
            if not settings.exists():
                source = (ROOT / "configs/searxng/settings.yml").read_text()
                write(settings, source.replace("  limiter:", f"  secret_key: {self.config['keys']['searxng']}\n  limiter:"))
        # The n8n image runs as the distribution's first non-root user by default.
        for name in services.keys() & {"n8n", "qdrant"}:
            services[name]["user"] = f"{os.getuid()}:{os.getgid()}"

    def webui_environment(self):
        env = {
            "HOST": "127.0.0.1", "PORT": str(self.ports["open-webui"]),
            "CORS_ALLOW_ORIGIN": self.url("open-webui") + f";http://localhost:{self.ports['open-webui']}",
            "OLLAMA_BASE_URL": self.url("ollama"), "ENABLE_OPENAI_API": "false",
            "WEBUI_SECRET_KEY": self.config["keys"]["open-webui"],
            "ENABLE_PERSISTENT_CONFIG": "false",
            "ENABLE_VERSION_UPDATE_CHECK": "false",
            "OMP_NUM_THREADS": "2", "OPENBLAS_NUM_THREADS": "2",
            "ENABLE_WEB_SEARCH": str("searxng" in self.active).lower(),
            "WEB_SEARCH_ENGINE": "searxng",
            "SEARXNG_QUERY_URL": self.url("searxng", "/search?q=<query>"),
            "VECTOR_DB": "qdrant" if "qdrant" in self.active else "chroma",
            "QDRANT_URI": self.url("qdrant"),
            "RAG_EMBEDDING_ENGINE": "ollama", "RAG_EMBEDDING_MODEL": "bge-m3:latest",
            "RAG_OLLAMA_BASE_URL": self.url("ollama"),
        }
        if "comfyui" in self.active:
            env.update(ENABLE_IMAGE_GENERATION="true", IMAGE_GENERATION_ENGINE="comfyui",
                       COMFYUI_BASE_URL=self.url("comfyui"),
                       IMAGE_GENERATION_MODEL="sd_xl_base_1.0.safetensors",
                       COMFYUI_WORKFLOW=json.dumps(json.loads(
                           (ROOT / "workflows/comfyui/api/universal.json").read_text())),
                       COMFYUI_WORKFLOW_NODES=json.dumps([
                           {"type": "model", "key": "ckpt_name", "node_ids": ["1"]},
                           {"type": "prompt", "key": "text", "node_ids": ["2"]},
                           {"type": "negative_prompt", "key": "text", "node_ids": ["3"]},
                           {"type": "width", "key": "width", "node_ids": ["4"]},
                           {"type": "height", "key": "height", "node_ids": ["4"]},
                           {"type": "steps", "key": "steps", "node_ids": ["5"]},
                           {"type": "seed", "key": "seed", "node_ids": ["5"]},
                       ]))
        voice_url = self.url("voice", "/v1")
        if "whisper" in self.selected:
            env.update(AUDIO_STT_ENGINE="openai", AUDIO_STT_MODEL="whisper-1",
                       AUDIO_STT_OPENAI_API_BASE_URL=voice_url, AUDIO_STT_OPENAI_API_KEY="local")
        if self.selected & {"silero", "kokoro"}:
            env.update(AUDIO_TTS_ENGINE="openai", AUDIO_TTS_MODEL="local-tts",
                       AUDIO_TTS_OPENAI_API_BASE_URL=voice_url, AUDIO_TTS_OPENAI_API_KEY="local",
                       AUDIO_TTS_VOICE="ru" if "silero" in self.selected else "en")
        if "mcp" in self.active:
            tools = {"filesystem": "Workspace files"}
            if {"docling", "paddleocr"} <= self.selected:
                tools["documents"] = "Document processing"
            env["TOOL_SERVER_CONNECTIONS"] = json.dumps([{
                "type": "openapi", "url": self.url("mcp", "/" + route),
                "spec_type": "url", "path": "openapi.json", "auth_type": "bearer",
                "key": self.config["keys"]["mcp"], "config": {"enable": True},
                "info": {"name": label, "id": "lac-" + route},
            } for route, label in tools.items()])
        return env

    def unit(self, name):
        return f"{self.project}-{name}.service"

    def native_command(self, name):
        base = self.base
        other_env = {}
        cwd = base
        if name == "comfyui":
            cwd = base / "ComfyUI"
            mode = "--lowvram" if self.config["comfy_gpu"] else "--cpu"
            cmd = [str(cwd / ".venv/bin/python"), "main.py", "--listen", "127.0.0.1",
                   "--port", str(self.ports[name]), mode]
        elif name == "litellm":
            config = (ROOT / "configs/litellm/config.yaml").read_text()
            path = base / "litellm.yaml"
            write(path, config.replace("127.0.0.1:11434", self.url("ollama").split("//")[1])
                  .replace("qwen3.5:9b", self.model))
            other_env.update(LITELLM_MASTER_KEY=self.config["keys"][name],
                             OMP_NUM_THREADS="2", OPENBLAS_NUM_THREADS="2")
            cmd = [str(base / "bin/litellm"), "--config", str(path), "--host",
                   "127.0.0.1", "--port", str(self.ports[name])]
        elif name == "mcp":
            path = base / "mcp.json"
            workspace = base / "workspace"
            workspace.mkdir(exist_ok=True)
            servers = {"filesystem": {
                "command": str(base / "node/bin/mcp-server-filesystem"),
                "args": [str(workspace)],
            }}
            if {"docling", "paddleocr"} <= self.selected:
                servers["documents"] = {"command": str(base / "tools-env/bin/python"),
                                        "args": [str(base / "tools/document_mcp.py")]}
            write_json(path, {"mcpServers": servers})
            cmd = [str(base / "bin/mcpo"), "--host", "127.0.0.1", "--port",
                   str(self.ports[name]), "--api-key", self.config["keys"][name], "--config", str(path)]
        else:
            other_env.update(LAC_VOICE_COMPONENTS=",".join(sorted(self.selected & VOICE)),
                             OMP_NUM_THREADS="2", OPENBLAS_NUM_THREADS="2")
            cmd = [str(base / "voice-env/bin/python"), "-m", "uvicorn", "server:app",
                   "--app-dir", str(ROOT / "integrations/voice"), "--host", "127.0.0.1",
                   "--port", str(self.ports[name])]
        other_env.update(PATH=self.env["PATH"], LOCAL_AI_HOME=str(base),
                         XDG_CACHE_HOME=self.env["XDG_CACHE_HOME"])
        return cmd, other_env, cwd

    def native(self, name):
        if not self.unit_active(name):
            cmd, other_env, cwd = self.native_command(name)
            run("systemd-run", "--user", "--collect", f"--unit={self.unit(name)}",
                f"--working-directory={cwd}", "--property=UMask=0077",
                *(f"--setenv={key}={value}" for key, value in other_env.items()), *cmd)

    def unit_active(self, name):
        status = subprocess.run(["systemctl", "--user", "show", "-p", "ActiveState", "--value", self.unit(name)],
                                capture_output=True, text=True, check=False)
        return status.stdout.strip() in {"active", "activating", "reloading"}

    def probe(self, name):
        path = ENDPOINTS[name][1]
        request = urllib.request.Request(self.url(name, path))
        if name in {"mcp", "litellm"}:
            request.add_header("Authorization", f"Bearer {self.config['keys'][name]}")
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=3) as response:
            if response.status != 200:
                raise OSError(f"HTTP {response.status}")
            if name == "searxng":
                if response.read(16).strip() != b"OK":
                    raise ValueError("Unexpected SearXNG health response")
                return {"status": "ok"}
            return json.load(response)

    def wait(self, name, timeout=420):
        deadline = time.monotonic() + timeout
        while True:
            try:
                return self.probe(name)
            except (OSError, ValueError) as error:
                if time.monotonic() >= deadline:
                    raise RuntimeError(f"{name} did not become ready: {error}") from error
                time.sleep(2)

    def dependencies(self, name):
        deps = set(DEPENDENCIES.get(name, ()))
        if name == "open-webui":
            deps.update(self.active & {"searxng", "qdrant", "comfyui", "mcp", "voice"})
        return deps

    def start(self, names):
        started = set()

        def start_one(name):
            if name in started:
                return
            if name not in self.active:
                raise ValueError(f"Component is not installed: {name}")
            for dependency in sorted(self.dependencies(name)):
                start_one(dependency)
            print(f"Waiting for {name}", flush=True)
            if not self.running(name):
                with socket.socket() as sock:
                    try:
                        sock.bind(("0.0.0.0", self.ports[name]))
                    except OSError as error:
                        raise RuntimeError(f"{name} port {self.ports[name]} is occupied") from error
            if name == "ollama":
                self.start_ollama()
                if self.config.get("ollama_backend") == "gpu" and self.model in {
                    item["name"] for item in self.probe("ollama")["models"]
                }:
                    self.verify_acceleration(self.model)
            elif name in CONTAINERS:
                self.compose("up", "-d", "--no-deps", "--pull", "missing", name)
            else:
                self.native(name)
            self.wait(name)
            if not self.running(name):
                raise RuntimeError(f"{name} did not stay running")
            started.add(name)

        for name in names:
            start_one(name)

    def running(self, name):
        if name in CONTAINERS:
            return bool(self.compose("ps", "--status", "running", "--quiet", name,
                                     capture_output=True, text=True).stdout.strip())
        return self.unit_active(name)

    def stop(self):
        for name in self.active - CONTAINERS:
            if self.unit_active(name):
                run("systemctl", "--user", "stop", self.unit(name))
        if self.active & CONTAINERS:
            self.compose("stop")

    def check_host_space(self, required):
        if self.host_free is not None and self.host_free < required + 2 * 2**30:
            raise RuntimeError("Insufficient free space on the Windows virtual disk drive")

    def models(self, name=None, source=None, verify=False):
        if name in CATALOG:
            return self.visual_models(name, source)
        self.start(["ollama"])
        if name is None:
            return [item["name"] for item in self.probe("ollama")["models"]]
        if name not in ollama_models.MODELS:
            raise ValueError("Select a model from the release catalog")
        root = self.base / "storage/ollama/models"
        if source:
            return ollama_models.import_model(root, source, name, self.check_host_space)
        installed = {item["name"] for item in self.probe("ollama")["models"]}
        if name not in installed:
            size = ollama_models.MODELS[name] * 2**30
            self.check_host_space(size)
            needed = size + 2 * 2**30
            if shutil.disk_usage(self.base).free < needed:
                raise RuntimeError("Insufficient space for the selected Ollama model")
            self.compose("exec", "-T", "ollama", "ollama", "pull", name)
            verify = True
        else:
            print(f"Already installed: {name}")
        if verify:
            ollama_models.verify(root, name)
        if name == self.model:
            self.verify_acceleration(name)

    def visual_models(self, name, source):
        if "comfyui" not in self.selected:
            raise ValueError("Install ComfyUI first")
        entry = CATALOG[name]
        model_root = (self.base / "ComfyUI/models").resolve()
        print(f"{name} | {entry['license']} | {entry['source']}", flush=True)
        remaining = 0
        for _, destination, size, _ in entry["files"]:
            target = model_root / destination
            if not target.exists():
                partial = target.with_name(target.name + ".part")
                remaining += size - min(size, partial.stat().st_size) if not source and partial.is_file() else size
        if remaining:
            self.check_host_space(remaining)
        for path, destination, size, digest in entry["files"]:
            url = f"{entry['source']}/resolve/{entry['revision']}/{path}"
            if not source:
                run(sys.executable, str(ROOT / "scripts/download-model.py"), url, destination,
                    "--size", str(size), "--sha256", digest, "--install", env=self.env)
                continue
            origin = Path(source).resolve(strict=True)
            src = (origin / destination).resolve(strict=True)
            dst = (model_root / destination).resolve()
            if not src.is_relative_to(origin) or not dst.is_relative_to(model_root):
                raise ValueError("Invalid model path")
            if dst.exists():
                src = dst
            with src.open("rb") as stream:
                if src.stat().st_size != size or hashlib.file_digest(stream, "sha256").hexdigest() != digest:
                    raise ValueError(f"Model SHA256 or size differs: {src.name}")
            if dst.exists():
                print(f"Already installed: {dst.name}")
                continue
            if shutil.disk_usage(model_root).free < size + 2 * 2**30:
                raise RuntimeError("Insufficient space for import")
            dst.parent.mkdir(parents=True, exist_ok=True)
            temp = dst.with_suffix(dst.suffix + ".import")
            if temp.is_symlink():
                raise ValueError("Unexpected symbolic link")
            shutil.copyfile(src, temp)
            with temp.open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
                    raise ValueError("Imported model did not verify")
            os.link(temp, dst)
            temp.unlink()
            print(f"Imported: {dst.name}")

    def teacher_project(self):
        project = self.base / "AI-TEACHER"
        if "ai-teacher" not in self.selected or not (project / "AGENTS.md").is_file():
            raise ValueError("Install or repair the AI Teacher checkout first")
        if not any((project / ".agents/skills").glob("*/SKILL.md")):
            raise ValueError("AI Teacher project skills are missing")
        return project

    def prepare_client(self, name, teacher=False):
        if teacher:
            print(f"AI Teacher project: {self.teacher_project()}", flush=True)
        if name not in self.selected:
            raise ValueError(f"Component is not installed: {name}")
        if name != "codex-gpt":
            self.models(self.model)

    def launch(self, name, directory, full_access, teacher=False):
        if name not in self.selected:
            raise ValueError(f"Component is not installed: {name}")
        cwd = Path(self.teacher_project() if teacher else directory or self.base / "workspace").expanduser().resolve(strict=True)
        if not cwd.is_dir():
            raise ValueError("Select a working directory")
        env = self.env.copy()
        if name == "aider":
            env["OLLAMA_API_BASE"] = self.url("ollama")
            cmd = [str(self.base / "bin/aider"), "--model", f"ollama_chat/{self.model}"]
        elif name == "continue":
            raise ValueError("Launch Continue from the Windows launcher")
        else:
            home = self.base / name
            home.mkdir(exist_ok=True)
            env["CODEX_HOME"] = str(home)
            for key in ("OPENAI_API_KEY", "CODEX_API_KEY", "OPENAI_BASE_URL"):
                env.pop(key, None)
            cmd = [str(self.base / "node/bin/codex")]
            if name == "codex-qwen":
                env["CODEX_OSS_BASE_URL"] = self.url("ollama", "/v1")
                cmd.extend(["--oss", "--local-provider", "ollama", "--model", self.model,
                            "-c", "model_context_window=8192"])
            else:
                cmd.extend(["-c", 'model_provider="openai"'])
                if subprocess.run([cmd[0], "login", "status"], env=env).returncode:
                    run(cmd[0], "login", env=env)
            cmd.extend(["--sandbox", "danger-full-access" if full_access else "workspace-write",
                        "--ask-for-approval", "on-request"])
        os.chdir(cwd)
        os.execvpe(cmd[0], cmd, env)

    def install_tools(self, teacher_source, teacher_archive):
        base = self.base
        node_required = self.selected & {"codex-gpt", "codex-qwen", "mcp"}
        python_required = self.selected & (VOICE | {"aider", "litellm", "mcp", "docling",
                                                     "paddleocr", "playwright", "comfyui"})
        if node_required:
            run("bash", str(ROOT / "release/install-tools.sh"), "node", str(base), env=self.env)
        if python_required:
            run("bash", str(ROOT / "release/install-tools.sh"), "uv", str(base), env=self.env)
        if "mcp" in self.selected and not (base / "node/bin/mcp-server-filesystem").exists():
            run(str(base / "node/bin/npm"), "install", "--global", "--prefix", str(base / "node"),
                "@modelcontextprotocol/server-filesystem@2.4.0", env=self.env)
        if self.selected & {"codex-gpt", "codex-qwen"}:
            codex = base / "node/bin/codex"
            if not codex.exists():
                run(str(base / "node/bin/npm"), "install", "--global", "--prefix", str(base / "node"),
                    "@openai/codex@0.172.0", env=self.env)
            run(str(codex), "--version", env=self.env)
        groups = {
            "aider": "aider-chat==0.86.2",
            "litellm": "litellm[proxy]==1.111.0",
            "mcp": "mcpo==0.0.21",
            "whisper": "openai-whisper==20250625",
        }
        for name, package in groups.items():
            binary = base / "bin" / ("mcpo" if name == "mcp" else name)
            if name in self.selected and not binary.exists():
                run("uv", "tool", "install", "--python", "3.12", package, env=self.env)
        if self.selected & VOICE:
            requirements = [ROOT / "integrations/voice/requirements-api.txt"]
            if self.selected & {"silero", "kokoro"}:
                requirements.append(ROOT / "integrations/voice/requirements-tts.lock.txt")
            self.python_env("voice", requirements)
        for name, filename in (("docling", "requirements-docling.lock.txt"),
                               ("paddleocr", "requirements-ocr.lock.txt")):
            if name in self.selected:
                self.python_env("paddle" if name == "paddleocr" else name,
                                [ROOT / "integrations/documents" / filename])
        if "mcp" in self.selected and {"docling", "paddleocr"} <= self.selected:
            self.python_env("tools", [ROOT / "integrations/documents/requirements-mcp.lock.txt"])
            (base / "tools").mkdir(exist_ok=True)
            for path in (ROOT / "integrations/documents").glob("*.py"):
                shutil.copyfile(path, base / "tools" / path.name)
        if "playwright" in self.selected:
            python = self.python_env("playwright", packages=["playwright==1.65.0"])
            run(python, "-m", "playwright", "install", "chromium", env=self.env)
        if "comfyui" in self.selected:
            run(sys.executable, str(ROOT / "installer/install-comfyui.py"), "--install", "--resume",
                env=self.env)
        if "continue" in self.selected:
            config = base / "continue-config.yaml"
            write(config, json.dumps({"name": "Local AI Center", "version": "1.0.0", "schema": "v1",
                                      "models": [{"name": self.model, "provider": "ollama",
                                                  "model": self.model, "apiBase": self.url("ollama")}]},
                                     indent=2) + "\n")
        if "ai-teacher" in self.selected:
            self.install_teacher(teacher_source, teacher_archive)

    def python_env(self, name, requirements=(), packages=()):
        directory = self.base / f"{name}-env"
        python = str(directory / "bin/python")
        if not Path(python).exists():
            run("uv", "venv", "--python", "3.12", str(directory), env=self.env)
        run("uv", "pip", "install", "--python", python,
            *(arg for path in requirements for arg in ("-r", str(path))), *packages, env=self.env)
        run("uv", "pip", "check", "--python", python, env=self.env)
        return python

    def install_teacher(self, source, archive_path):
        target = self.base / "AI-TEACHER"
        remote = "https://github.com/a-zcare/az-agent-kit.git"
        if not target.exists():
            with tempfile.TemporaryDirectory(prefix=".teacher-", dir=self.base) as temp:
                staging = Path(temp) / "checkout"
                if archive_path:
                    staging.mkdir()
                    with tarfile.open(archive_path) as archive:
                        archive.extractall(staging, filter="data")
                elif source:
                    archive = subprocess.check_output(["git", "-C", source, "archive", "HEAD"], env=dict(self.env, GIT_CONFIG_COUNT="1",
                                                          GIT_CONFIG_KEY_0="safe.directory", GIT_CONFIG_VALUE_0=source))
                    staging.mkdir()
                    run("tar", "-xf", "-", "-C", str(staging), input=archive)
                else:
                    run("git", "-c", "credential.helper=", "clone", "--depth=1", remote, str(staging),
                        env=dict(self.env, GIT_TERMINAL_PROMPT="0"))
                if not (staging / "scripts/install.py").is_file() or not (staging / "WORKFLOWS.md").is_file():
                    raise ValueError("Select an AZ Agent Kit checkout")
                staging.rename(target)
        if not (target / "scripts/install.py").is_file() or not (target / "WORKFLOWS.md").is_file():
            raise ValueError("Select an AZ Agent Kit checkout")
        run(sys.executable, str(target / "scripts/install.py"), str(self.base / "workspace"))


def configure(base, args):
    custom = args.components.split(",") if args.components else []
    chosen = selection(args.profile, custom if args.components is not None else None)
    if args.dry_run:
        print(json.dumps({"components": sorted(chosen), "model": model_for(args.ram, args.vram),
                          "compute": getattr(args, "compute", "auto"),
                          "data": str(base), "proposed_ports": allocate(args.reserved)}, indent=2))
        return
    current = base / "installation.json"
    pending = base / "pending-installation.json"
    previous = json.loads(current.read_text()) if current.exists() else None
    if previous:
        chosen.update(previous["components"])
    if pending.exists() or previous:
        config = json.loads(pending.read_text()) if pending.exists() else previous.copy()
        if config["schema"] != 1:
            raise ValueError("Unsupported installation schema")
    else:
        config = {"schema": 1, "project": f"lac-alpha-{secrets.token_hex(6)}",
                  "ports": allocate(args.reserved), "model": model_for(args.ram, args.vram),
                  "comfy_gpu": args.vram >= 6 and Path("/dev/dxg").exists(),
                  "keys": {name: secrets.token_hex(32) for name in
                           ("open-webui", "searxng", "n8n", "mcp", "litellm")}}
    config["components"] = sorted(chosen)
    write_json(pending, config)
    (base / "workspace").mkdir(exist_ok=True)
    stack = Stack(base, config, args.host_free)
    published_compose = stack.compose_file
    stack.compose_file = base / "pending-compose.json"
    print("Install selected components", flush=True)
    stack.install_tools(args.teacher_source, args.teacher_archive)
    if "ollama" in chosen:
        mode = getattr(args, "compute", "auto")
        backend, reason = gpu.resolve(mode, stack.env)
        config.update(ollama_mode=mode, ollama_backend=backend)
        print(f"Ollama: {mode} -> {backend} ({reason})", flush=True)
    stack.setup()
    if stack.active & CONTAINERS:
        version = run("docker", "info", "--format", "{{.ServerVersion}}", env=stack.env,
                      capture_output=True, text=True).stdout.strip()
        if not version or int(version.split(".")[0]) < 28:
            raise ValueError("Docker Engine 28+ is required for loopback publishing")
        print(f"Docker Engine {version}", flush=True)
        stack.compose("version")
        stack.compose("config", "--quiet")
        stack.compose("pull", "--policy", "missing")
    chat_services = {"open-webui", "litellm"}
    if chosen & chat_services and not (previous and chat_services.intersection(previous["components"])):
        was_running = stack.running("ollama")
        try:
            stack.models(config["model"])
            stack.models("bge-m3:latest")
        finally:
            if not was_running:
                stack.compose("stop", "ollama")
    stack.compose_file.replace(published_compose)
    write_json(pending, config)
    pending.replace(current)
    write_json(base / "ready.json", {"components": sorted(chosen), "ports": config["ports"],
                                    "model": config["model"], "data": str(base)})
    print("Installation ready", flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", required=True, type=Path)
    parser.add_argument("--host-free", type=int)
    sub = parser.add_subparsers(dest="action", required=True)
    install = sub.add_parser("install")
    install.add_argument("--profile", choices=PRESETS, default="standard")
    install.add_argument("--components")
    install.add_argument("--ram", type=int, default=8)
    install.add_argument("--vram", type=int, default=0)
    install.add_argument("--reserved", default="", type=lambda value: [int(p) for p in value.split(",") if p])
    install.add_argument("--compute", choices=gpu.MODES, default="auto")
    install.add_argument("--teacher-source")
    install.add_argument("--teacher-archive")
    install.add_argument("--dry-run", action="store_true")
    for name in ("start", "stop", "status", "logs", "models", "launch", "prepare", "uninstall", "video", "compute"):
        action = sub.add_parser(name)
        if name == "start":
            action.add_argument("names", nargs="+")
        elif name in {"launch", "prepare"}:
            action.add_argument("name", choices=("codex-gpt", "codex-qwen", "aider", "continue"))
            action.add_argument("--teacher", action="store_true")
            if name == "launch":
                action.add_argument("--directory")
                action.add_argument("--full-access", action="store_true")
        elif name == "compute":
            action.add_argument("mode", choices=gpu.MODES)
        elif name == "video":
            action.add_argument("prompt")
        elif name == "models":
            action.add_argument("model", nargs="?")
            action.add_argument("--source")
    args = parser.parse_args()
    base = args.data.expanduser().resolve()
    os.umask(0o077)
    if args.action == "install" and args.dry_run:
        return configure(base, args)
    if args.action == "launch":
        stack = Stack(base, json.loads((base / "installation.json").read_text()), args.host_free)
        return stack.launch(args.name, args.directory, args.full_access, args.teacher)
    with (base / "control.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if args.action == "install":
            return configure(base, args)
        stack = Stack(base, json.loads((base / "installation.json").read_text()), args.host_free)
        if args.action == "start":
            names = sorted(stack.active) if args.names == ["all"] else args.names
            stack.start(names)
            print(json.dumps({
                name: (f"http://localhost:{stack.ports[name]}/" if name == "n8n"
                       else stack.url(name, ENDPOINTS[name][2]))
                for name in names
            }))
        elif args.action == "compute":
            stack.set_compute(args.mode)
        elif args.action == "video":
            stack.start(["comfyui"])
            run(sys.executable, str(ROOT / "scripts/generate-video.py"), "--url",
                stack.url("comfyui"), "--install", "--", args.prompt)
            print(json.dumps({"comfyui": stack.url("comfyui", "/")}))
        elif args.action == "prepare":
            stack.prepare_client(args.name, args.teacher)
        elif args.action == "models":
            print(stack.models(args.model, args.source, verify=True) or "")
        elif args.action in {"stop", "uninstall"}:
            stack.stop()
            if args.action == "uninstall" and stack.active & CONTAINERS:
                stack.compose("down")
        elif args.action == "logs":
            if stack.active & CONTAINERS:
                stack.compose("logs", "--tail", "35")
            for name in sorted(stack.active - CONTAINERS):
                run("journalctl", "--user", "-u", stack.unit(name), "-n", "35", "--no-pager")
        elif args.action == "status":
            if "ollama" in stack.active:
                print(f"Ollama configuration: {stack.config.get('ollama_mode', 'cpu')} / "
                      f"{stack.config.get('ollama_backend', 'cpu')}")
            for name in sorted(stack.active):
                try:
                    if not stack.running(name):
                        raise OSError("Service is not running")
                    stack.probe(name)
                    print(f"{name:16} Ready  {stack.ports[name]}")
                except (OSError, ValueError):
                    print(f"{name:16} Offline  {stack.ports[name]}")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as error:
        print(f"Error: {error}", file=sys.stderr)
        sys.exit(1)
