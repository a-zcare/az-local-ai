"""Functional probes against explicitly selected, disposable local services."""
import argparse
import json
import os
import sqlite3
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

from test_release import ROOT, configuration, snapshot, stack


def local_origin(value):
    parts = urllib.parse.urlparse(value)
    if parts.scheme != "http" or parts.hostname != "127.0.0.1" or not parts.port or parts.path:
        raise argparse.ArgumentTypeError("Use an explicit loopback HTTP origin with a port")
    return value


def call(base, path, payload=None, *, method=None, token=None, timeout=300, binary=False):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = json.dumps(payload).encode() if payload is not None else None
    request = urllib.request.Request(base + path, data=data, method=method, headers=headers)
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=timeout) as response:
        return response.read() if binary else json.load(response)


def generation(args):
    response = call(args.ollama, "/api/generate", {"model": args.model, "think": False,
                    "prompt": "Reply with a short greeting.", "stream": False,
                    "options": {"num_predict": 24, "num_ctx": 2048}})
    assert response.get("done") and response.get("eval_count", 0) > 0 and response.get("response", "").strip()
    loaded = call(args.ollama, "/api/ps")["models"]
    vram = next(item["size_vram"] for item in loaded if item["name"] == args.model)
    print(f"PASS Ollama generation, {response['eval_count']} generated tokens, VRAM bytes={vram}")
    if args.expect_gpu:
        assert vram > 0
    if args.codex:
        with tempfile.TemporaryDirectory(prefix="lac-functional-codex-") as tmp:
            env = {key: value for key, value in os.environ.items() if key not in {
                "OPENAI_API_KEY", "CODEX_API_KEY", "OPENAI_BASE_URL"}}
            env.update(CODEX_HOME=str(Path(tmp) / "codex"), CODEX_OSS_BASE_URL=args.ollama + "/v1")
            result = subprocess.run([args.codex, "exec", "--oss", "--local-provider", "ollama",
                                     "--model", args.model, "--sandbox", "read-only",
                                     "--skip-git-repo-check", "-C", tmp,
                                     "Reply with exactly LAC-QWEN-OK. Do not use tools."],
                                    env=env, capture_output=True, text=True, check=True, timeout=420)
            assert result.stdout.strip(), result.stderr
            print("PASS Codex Qwen local response:", result.stdout.strip()[:160])


def rag(args):
    facts = ["The maintenance window for Mariner starts at 04:15 UTC on Friday.",
             "Gardenias thrive in humid, acidic soil with partial sunlight."]
    question = "When is the scheduled maintenance for Mariner?"
    vectors = call(args.ollama, "/api/embed", {"model": args.embed_model, "input": facts + [question],
                                             "keep_alive": "30s"})["embeddings"]
    assert len(vectors) == 3 and len(vectors[0]) > 0
    collection = f"lac_functional_{uuid.uuid4().hex}"
    prefix = "/collections/" + collection
    call(args.qdrant, prefix, {"vectors": {"size": len(vectors[0]), "distance": "Cosine"}}, method="PUT")
    try:
        call(args.qdrant, prefix + "/points?wait=true", {"points": [
            {"id": i, "vector": vector, "payload": {"text": text}}
            for i, (vector, text) in enumerate(zip(vectors, facts, strict=False))
        ]}, method="PUT")
        matches = call(args.qdrant, prefix + "/points/query", {"query": vectors[2],
                       "limit": 1, "with_payload": True})["result"]["points"]
        context = matches[0]["payload"]["text"]
        assert context == facts[0]
        print(f"PASS Ollama embeddings and Qdrant retrieval, dimension={len(vectors[0])}", flush=True)
        answer = call(args.ollama, "/api/generate", {"model": args.model, "think": False, "stream": False,
                      "prompt": f"Use only this context: {context}\n{question}",
                      "options": {"num_predict": 40, "num_ctx": 2048}})
        assert answer.get("done") and "04:15" in answer.get("response", ""), answer.get("response")
        print("PASS answer grounded in retrieved text")
    finally:
        call(args.qdrant, prefix, method="DELETE")


def mcp(args):
    token = os.environ["LAC_MCP_TOKEN"]
    paths = call(args.mcp, "/filesystem/openapi.json", token=token)["paths"]
    route = next(name for name in paths if name.endswith(("/list_directory", "/list-directory")))
    response = call(args.mcp, "/filesystem" + route, {"path": args.workspace}, token=token)
    assert "lac-mcp-probe.txt" in json.dumps(response)
    try:
        call(args.mcp, "/filesystem" + route, {"path": args.workspace})
    except urllib.error.HTTPError as error:
        assert error.code in {401, 403}
    else:
        raise AssertionError("MCP data endpoint permits unauthenticated access")
    print("PASS authenticated MCPO tool execution and rejection without a token")


def voice(args):
    assert b"Voice Studio" in call(args.voice, "/", binary=True)
    models = call(args.voice, "/v1/models")
    assert {entry["id"] for entry in models["data"]} >= {"local-tts", "whisper-1"}
    if args.input:
        audio = Path(args.input).read_bytes()
    else:
        audio = call(args.voice, "/v1/audio/speech", {"model": "local-tts",
                     "input": "The quick brown fox jumps over the lazy dog.", "voice": args.voice_id,
                     "response_format": "wav"}, binary=True, timeout=360)
        assert audio[:4] == b"RIFF" and audio[8:12] == b"WAVE" and len(audio) > 2048
        print(f"PASS Voice API TTS ({len(audio)} WAV bytes)", flush=True)
        if args.tts_only:
            return
    with tempfile.TemporaryDirectory(prefix="lac-functional-voice-") as tmp:
        audio_file = Path(tmp) / "input.wav"
        audio_file.write_bytes(audio)
        result = subprocess.check_output(["curl", "-fsS", "--max-time", "650",
            "-F", f"file=@{audio_file}", "-F", "model=whisper-1", "-F",
            f"language={args.language}", args.voice + "/v1/audio/transcriptions"])
    text = json.loads(result)["text"]
    assert text.strip()
    if args.language == "en":
        assert "fox" in text.lower(), text
    print("PASS Voice API Whisper transcription:", text)


def image(args):
    workflow = json.loads(Path(args.workflow).read_text())
    prompt = call(args.comfy, "/prompt", {"prompt": workflow})
    ident = prompt["prompt_id"]
    for _ in range(180):
        history = call(args.comfy, f"/history/{ident}", timeout=10)
        if ident not in history:
            time.sleep(2)
            continue
        result = history[ident]
        assert result["status"]["status_str"] == "success", result["status"]
        output = next(entry for node in result["outputs"].values() for entry in node.get("images", []))
        data = call(args.comfy, "/view?" + urllib.parse.urlencode(output), binary=True)
        assert data.startswith(b"\x89PNG\r\n\x1a\n")
        print(f"PASS ComfyUI workflow produced a PNG ({len(data)} bytes). Workflow: {args.workflow}")
        return
    raise TimeoutError("ComfyUI workflow timed out")


def backup(_):
    with tempfile.TemporaryDirectory(prefix="lac-functional-backup-") as tmp:
        base = Path(tmp) / "instance"
        base.mkdir()
        config = configuration({"ollama", "open-webui"})
        instance = stack.Stack(base, config)
        instance.setup()
        stack.write_json(base / "installation.json", config)
        stack.write_json(base / "ready.json", {"components": config["components"]})
        db = base / "storage/open-webui/webui.db"
        with sqlite3.connect(db) as client:
            client.execute("CREATE TABLE messages (content TEXT)")
            client.execute("INSERT INTO messages VALUES (?)", ("before backup",))
        model = base / "storage/ollama/models/model-test"
        model.write_bytes(b"model remains outside restore")
        archive = Path(tmp) / "backup.tar.gz"
        snapshot.snapshot(base, archive)
        with sqlite3.connect(db) as client:
            client.execute("UPDATE messages SET content = ?", ("after backup",))
        snapshot.restore(base, archive)
        with sqlite3.connect(db) as client:
            assert client.execute("PRAGMA integrity_check").fetchone() == ("ok",)
            assert client.execute("SELECT content FROM messages").fetchone() == ("before backup",)
        previous, = base.glob("before-restore-*")
        with sqlite3.connect(previous / "storage/open-webui/webui.db") as client:
            assert client.execute("SELECT content FROM messages").fetchone() == ("after backup",)
        assert model.read_bytes() == b"model remains outside restore"
        print("PASS SQLite backup/restore, integrity check, previous state and model retention")


def teacher(args):
    with tempfile.TemporaryDirectory(prefix="lac-functional-teacher-") as tmp:
        base = Path(tmp)
        (base / "workspace").mkdir()
        instance = stack.Stack(base, configuration({"ai-teacher", "codex-qwen", "ollama"}))
        instance.install_teacher(args.source, None)
        project = instance.teacher_project()
        home = base / "codex-qwen"
        home.mkdir()
        env = dict(os.environ, CODEX_HOME=str(home), HOME=str(base))
        lines = [
            {"id": 1, "method": "initialize", "params": {"clientInfo": {"name": "lac-test", "version": "1"}}},
            {"method": "initialized"},
            {"id": 2, "method": "skills/list", "params": {"cwds": [str(project)], "forceReload": True}},
        ]
        with subprocess.Popen([args.codex, "app-server", "--stdio"], cwd=project,
                              env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as app:
            try:
                app.stdin.write("\n".join(json.dumps(line) for line in lines) + "\n")
                app.stdin.flush()
                for line in app.stdout:
                    message = json.loads(line)
                    if message.get("id") == 2:
                        data = message["result"]["data"]
                        skills = [skill for entry in data for skill in entry["skills"]
                                  if Path(skill["path"]).is_relative_to(project)]
                        assert any(skill["name"] == "az-release" for skill in skills), data
                        print(f"PASS Codex app-server discovered {len(skills)} AI Teacher project skills")
                        return
                raise RuntimeError("Codex returned no skills/list response")
            finally:
                app.terminate()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    cases = parser.add_subparsers(dest="case", required=True)
    for scenario, function in (("generate", generation), ("rag", rag), ("mcp", mcp),
                               ("voice", voice), ("image", image), ("backup", backup), ("teacher", teacher)):
        item = cases.add_parser(scenario)
        item.set_defaults(run=function)
        if scenario in {"generate", "rag"}:
            item.add_argument("--ollama", type=local_origin, required=True)
            item.add_argument("--model", default="qwen3:1.7b")
        if scenario == "generate":
            item.add_argument("--codex")
            item.add_argument("--expect-gpu", action="store_true")
        if scenario == "rag":
            item.add_argument("--qdrant", type=local_origin, required=True)
            item.add_argument("--embed-model", default="bge-m3")
        if scenario == "mcp":
            item.add_argument("--mcp", type=local_origin, required=True)
            item.add_argument("--workspace", required=True)
        if scenario == "voice":
            item.add_argument("--voice", type=local_origin, required=True)
            item.add_argument("--voice-id", default="en")
            item.add_argument("--input", help="Use a recorded WAV to test STT independently")
            item.add_argument("--tts-only", action="store_true")
            item.add_argument("--language", default="en")
        if scenario == "image":
            item.add_argument("--comfy", type=local_origin, required=True)
            item.add_argument("--workflow", default=str(ROOT / "workflows/comfyui/api/universal.json"))
        if scenario == "teacher":
            item.add_argument("--source", required=True)
            item.add_argument("--codex", required=True)
    arguments = parser.parse_args()
    arguments.run(arguments)
