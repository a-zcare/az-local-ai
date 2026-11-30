"""Run API checks on an isolated Compose project and optionally the Voice API."""
import argparse
import json
import os
import subprocess
import sys
import tempfile
import urllib.request
from contextlib import ExitStack
from pathlib import Path

from test_release import configuration, stack, ROOT
os.environ.setdefault("AZ_NO_DESKTOP_LAUNCH", "1")  # never open VS Code, terminals or Explorer during tests


def request(url, data=None, token=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    payload = None if data is None else json.dumps(data).encode()
    with urllib.request.urlopen(urllib.request.Request(url, data=payload, headers=headers), timeout=10) as result:
        return json.load(result)


def reclaim_test_storage(instance):
    services = json.loads(instance.compose_file.read_text())["services"]
    for name in ("open-webui", "searxng"):
        if name not in services:
            continue
        mount = f"type=bind,source={instance.base / 'storage' / name},target=/lac-test"
        stack.run("docker", "run", "--rm", "--network", "none", "--user", "0",
                  "--entrypoint", "chown", "--mount", mount, services[name]["image"],
                  "-hR", f"{os.getuid()}:{os.getgid()}", "/lac-test", env=instance.env)


def compose_smoke(directory, use_local_ollama, reserved, services):
    instance = stack.Stack(directory, configuration(
        set(services) | {"ollama"}, reserved))
    instance.setup()
    backend = None
    if use_local_ollama:
        backend = subprocess.Popen(["ollama", "serve"], env=dict(os.environ, HOME=str(directory),
                                   OLLAMA_HOST=f"127.0.0.1:{instance.ports['ollama']}",
                                   OLLAMA_MODELS=str(directory / "storage/ollama"),
                                   OLLAMA_NO_CLOUD="1", CUDA_VISIBLE_DEVICES="-1",
                                   ROCR_VISIBLE_DEVICES="-1"), stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL)
    try:
        if use_local_ollama:
            instance.wait("ollama")
            services = sorted(instance.active - {"ollama"})
            instance.compose("up", "--detach", "--no-deps", "--pull", "missing", *services)
            for service in services:
                try:
                    instance.wait(service, timeout=420)
                except RuntimeError:
                    instance.compose("logs", "--tail", "20", service)
                    raise
                print(f"PASS {service} readiness", flush=True)
        else:
            instance.start(sorted(instance.active))
        print("PASS Ollama /api/tags", flush=True)
        assert "models" in instance.probe("ollama")
        if "qdrant" in services:
            assert "collections" in instance.probe("qdrant")["result"]
        if "open-webui" not in services:
            return
        webui = instance.url("open-webui")
        login = request(webui + "/api/v1/auths/signup",
                        {"name": "Smoke Test", "email": "smoke@example.invalid",
                         "password": "TransientOnlyPassphrase25!"})
        response = request(webui + "/ollama/api/tags", token=login["token"])
        assert "models" in response
        print("PASS signed-in Open WebUI → actual Ollama", flush=True)
    finally:
        try:
            instance.compose("down")
            reclaim_test_storage(instance)
        finally:
            if backend is not None:
                backend.terminate()
                backend.wait(timeout=20)


def voice_smoke(directory):
    instance = stack.Stack(directory, configuration({"whisper"}))
    env = dict(os.environ, LAC_VOICE_COMPONENTS="whisper")
    with subprocess.Popen([
        sys.executable, "-m", "uvicorn", "server:app", "--app-dir", str(ROOT / "integrations/voice"),
        "--host", "127.0.0.1", "--port", str(instance.ports["voice"]),
    ], env=env, stdout=subprocess.DEVNULL) as server:
        try:
            assert instance.wait("voice", timeout=15) == {"status": "ok"}
            with urllib.request.urlopen(instance.url("voice", "/"), timeout=5) as page:
                assert b"Voice Studio" in page.read()
            assert request(instance.url("voice", "/v1/models"))["object"] == "list"
            try:
                request(instance.url("voice", "/v1/audio/speech"), {"input": "test", "voice": "ru"})
            except urllib.error.HTTPError as error:
                assert error.code == 503, error
            else:
                raise AssertionError("Speech should refuse an uninstalled backend")
            print("PASS Voice health, model listing and backend availability", flush=True)
        finally:
            server.terminate()


def gateway_smoke(directory, reserved):
    instance = stack.Stack(directory, configuration({"litellm", "mcp"}, reserved))
    instance.install_tools(None, None)
    with ExitStack() as processes:
        for service in ("mcp", "litellm"):
            cmd, env, cwd = instance.native_command(service)
            logfile = processes.enter_context((directory / f"{service}.log").open("w+"))
            process = processes.enter_context(subprocess.Popen(cmd, env=dict(os.environ, **env),
                                                               cwd=cwd, stdout=logfile,
                                                               stderr=subprocess.STDOUT))
            processes.callback(process.terminate)
            try:
                instance.wait(service, timeout=150)
            except RuntimeError:
                logfile.seek(0)
                print(logfile.read(), file=sys.stderr)
                raise
        mcp = instance.probe("mcp")
        assert any("list_directory" in route or "list-directory" in route for route in mcp["paths"])
        response = request(instance.url("litellm", "/v1/models"),
                           token=instance.config["keys"]["litellm"])
        assert {"local-chat", "local-embedding"} <= {item["id"] for item in response["data"]}
        print("PASS MCPO filesystem OpenAPI and LiteLLM model router", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--compose", action="store_true")
    parser.add_argument("--local-ollama", action="store_true")
    parser.add_argument("--services", default="open-webui,qdrant,searxng,n8n")
    parser.add_argument("--scratch", type=Path)
    parser.add_argument("--voice", action="store_true")
    parser.add_argument("--gateway", action="store_true")
    parser.add_argument("--reserved", default="")
    args = parser.parse_args()
    reserved = [int(x) for x in args.reserved.split(",") if x]
    with tempfile.TemporaryDirectory(prefix="lac-alpha-smoke-", dir=args.scratch, ignore_cleanup_errors=True) as temp:
        if args.compose:
            compose_smoke(Path(temp), args.local_ollama, reserved, args.services.split(","))
        if args.voice:
            voice_smoke(Path(temp))
        if args.gateway:
            gateway_smoke(Path(temp), reserved)
