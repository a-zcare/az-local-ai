import argparse
import hashlib
import importlib.util
import json
import os
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "release" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


sys.path.insert(0, str(ROOT / "release"))
stack = load("stack")
snapshot = load("snapshot")
package = load("package")


def configuration(components, reserved=()):
    return {"schema": 1, "project": f"lac-alpha-smoke-{os.getpid()}",
            "components": sorted(components), "ports": stack.allocate(reserved),
            "model": "qwen3:1.7b", "comfy_gpu": False,
            "keys": dict.fromkeys(("open-webui", "searxng", "n8n", "mcp", "litellm"), "test-value")}


class ReleaseTests(unittest.TestCase):
    def test_profiles_and_dependencies(self):
        self.assertEqual(stack.selection("lite"), {"ollama", "open-webui"})
        self.assertGreater(len(stack.selection("full")), len(stack.selection("developer")))
        self.assertEqual(stack.selection("custom", ["codex-qwen"]), {"ollama", "codex-qwen"})
        self.assertEqual(stack.selection("custom", ["ai-teacher"]), {"ai-teacher", "codex-gpt"})
        self.assertNotIn("codex-gpt", stack.selection("custom", ["ai-teacher", "codex-qwen"]))
        with self.assertRaisesRegex(ValueError, "Unknown"):
            stack.selection("custom", ["bogus"])

    def test_port_allocation_skips_os_and_windows_ports(self):
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            preferred = listener.getsockname()[1]
            with patch.dict(stack.ENDPOINTS, {"ollama": (preferred, "/api/tags", "/")}):
                ports = stack.allocate([preferred + 1])
        self.assertGreaterEqual(ports["ollama"], preferred + 2)
        self.assertEqual(len(ports), len(set(ports.values())))

    def test_model_selection(self):
        self.assertEqual(stack.model_for(32, 12), "qwen3:8b")
        self.assertEqual(stack.model_for(16, 0), "qwen3:4b")
        self.assertEqual(stack.model_for(8, 0), "qwen3:1.7b")

    def test_generated_compose_isolated_and_integration_urls(self):
        with tempfile.TemporaryDirectory(prefix="release files ") as tmp:
            instance = stack.Stack(Path(tmp), configuration(stack.selection("full")))
            instance.setup()
            generated = json.loads(instance.compose_file.read_text())["services"]
            webui = generated["open-webui"]["environment"]
            for name, service in generated.items():
                self.assertIn("@sha256:", service["image"])
                for port in service.get("ports", ()):
                    self.assertTrue(port.startswith("127.0.0.1:"))
                for mount in service["volumes"]:
                    self.assertTrue(Path(mount["source"]).is_relative_to(tmp))
            self.assertEqual(webui["OLLAMA_BASE_URL"], instance.url("ollama"))
            self.assertEqual(webui["QDRANT_URI"], instance.url("qdrant"))
            self.assertEqual(webui["COMFYUI_BASE_URL"], instance.url("comfyui"))
            self.assertEqual(webui["AUDIO_STT_OPENAI_API_BASE_URL"], instance.url("voice", "/v1"))
            self.assertEqual(json.loads(webui["TOOL_SERVER_CONNECTIONS"])[0]["url"],
                             instance.url("mcp", "/filesystem"))
            self.assertEqual(instance.dependencies("open-webui"),
                             {"qdrant", "searxng", "ollama", "comfyui", "mcp", "voice"})
            if os.getenv("LAC_VALIDATE_COMPOSE") == "1":
                instance.compose("config", "--quiet")

    def test_dry_run_creates_no_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "dry-run"
            result = subprocess.check_output([
                "python3", str(ROOT / "release/stack.py"), "--data", str(target),
                "install", "--components", "codex-qwen", "--dry-run",
            ], text=True)
            self.assertEqual(json.loads(result)["components"], ["codex-qwen", "ollama"])
            self.assertFalse(target.exists())

    def test_snapshot_restore_and_model_retention(self):
        with tempfile.TemporaryDirectory() as tmp:
            parent = Path(tmp)
            base = parent / "data"
            instance = stack.Stack(base, configuration(stack.selection("lite")))
            base.mkdir()
            instance.setup()
            stack.write_json(base / "installation.json", instance.config)
            stack.write_json(base / "ready.json", {})
            original = base / "storage/open-webui/test"
            original.write_text("old")
            model = base / "storage/ollama/test"
            model.write_text("unchanged")
            workspace = base / "workspace"
            workspace.mkdir()
            (workspace / "file").write_text("keep")
            (workspace / "link").symlink_to("file")
            archive = parent / "snapshot.tar.gz"
            snapshot.snapshot(base, archive)
            original.write_text("new")
            snapshot.restore(base, archive)
            self.assertEqual(original.read_text(), "old")
            self.assertEqual(model.read_text(), "unchanged")
            self.assertTrue((workspace / "link").is_symlink())
            self.assertEqual((workspace / "link").read_text(), "keep")
            self.assertEqual(len(list(base.glob("before-restore-*"))), 1)
            with archive.open("ab") as handle:
                handle.write(b"modified")
            with self.assertRaisesRegex(ValueError, "checksum"):
                snapshot.restore(base, archive)

    def test_backup_preserves_archive_created_by_another_writer(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            archive = base / "snapshot.tar.gz"
            original_open = Path.open

            def competing_open(path, mode="r", *args, **kwargs):
                if path == archive and mode == "xb":
                    with original_open(path, "wb") as other_writer:
                        other_writer.write(b"another backup")
                return original_open(path, mode, *args, **kwargs)

            with patch.object(Path, "open", new=competing_open):
                with self.assertRaises(FileExistsError):
                    snapshot.snapshot(base, archive)
            self.assertEqual(archive.read_bytes(), b"another backup")

    def test_interrupted_install_keeps_pending_identity(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            args = argparse.Namespace(profile="custom", components="whisper", dry_run=False,
                                      ram=8, vram=0, reserved=[], host_free=None,
                                      teacher_source=None, teacher_archive=None)
            with patch.object(stack.Stack, "install_tools", side_effect=RuntimeError("interrupted")):
                with self.assertRaisesRegex(RuntimeError, "interrupted"):
                    stack.configure(base, args)
            pending = json.loads((base / "pending-installation.json").read_text())
            self.assertFalse((base / "installation.json").exists())
            with patch.object(stack.Stack, "install_tools"):
                stack.configure(base, args)
            current = json.loads((base / "installation.json").read_text())
            self.assertEqual(pending, current)
            self.assertFalse((base / "pending-installation.json").exists())

    def test_ollama_digest_rejects_corruption(self):
        import ollama_models
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ollama_models.initialize(root)
            content = b"example image layer"
            sha = hashlib.sha256(content).hexdigest()
            digest = {"digest": f"sha256:{sha}", "size": len(content)}
            manifest = {"schemaVersion": 2, "config": digest, "layers": [digest]}
            ollama_models.manifest_path(root, "qwen3:1.7b").write_text(json.dumps(manifest))
            blob = ollama_models.blob(root, sha)
            blob.write_bytes(content)
            ollama_models.verify(root, "qwen3:1.7b")
            blob.write_bytes(b"x" * len(content))
            with self.assertRaisesRegex(ValueError, "Invalid Ollama SHA256"):
                ollama_models.verify(root, "qwen3:1.7b")

    def test_compute_requires_nvidia_runtime_or_explicit_fallback(self):
        with patch.object(stack.gpu, "nvidia_devices", return_value=[]):
            self.assertEqual(stack.gpu.resolve("auto", {})[0], "cpu")
            self.assertEqual(stack.gpu.resolve("cpu", {})[0], "cpu")
            with self.assertRaisesRegex(RuntimeError, "NVIDIA CUDA"):
                stack.gpu.resolve("gpu", {})
        runtime = subprocess.CompletedProcess([], 0, '{"nvidia":{}}', "")
        with patch.object(stack.gpu, "nvidia_devices", return_value=[{"name": "GPU test"}]), \
             patch.object(stack.gpu.subprocess, "run", return_value=runtime):
            self.assertEqual(stack.gpu.resolve("auto", {}), ("gpu", "GPU test"))

    def test_cuda_inference_failure_switches_only_auto_to_cpu(self):
        for mode in ("auto", "gpu"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as tmp:
                base = Path(tmp)
                config = configuration({"ollama"})
                config.update(ollama_mode=mode, ollama_backend="gpu")
                instance = stack.Stack(base, config)
                instance.setup()
                self.assertIn("gpus", json.loads(instance.compose_file.read_text())["services"]["ollama"])
                result = subprocess.CompletedProcess([], 0, "container-id", "")
                with patch.object(instance, "compose", return_value=result), \
                     patch.object(stack, "run", return_value=result), patch.object(instance, "wait"), \
                     patch.object(instance, "ollama_api", side_effect=RuntimeError("CUDA device busy")):
                    if mode == "gpu":
                        with self.assertRaisesRegex(RuntimeError, "NVIDIA inference validation failed"):
                            instance.verify_acceleration(config["model"])
                    else:
                        instance.verify_acceleration(config["model"])
                        compose = json.loads(instance.compose_file.read_text())["services"]["ollama"]
                        self.assertNotIn("gpus", compose)
                        self.assertEqual(compose["environment"]["CUDA_VISIBLE_DEVICES"], "-1")
                        self.assertEqual(json.loads((base / "installation.json").read_text())["ollama_backend"], "cpu")

    def test_start_waits_for_dependencies_before_starting_webui(self):
        with tempfile.TemporaryDirectory() as tmp:
            instance = stack.Stack(Path(tmp), configuration({"open-webui", "ollama", "qdrant", "mcp"}))
            order = []
            def compose(*args, **kwargs):
                order.append(args[-1])
            with patch.object(instance, "running", return_value=True), \
                 patch.object(instance, "wait", side_effect=lambda name: order.append(f"ready {name}")), \
                 patch.object(instance, "start_ollama", side_effect=lambda: order.append("ollama")), \
                 patch.object(instance, "native", side_effect=lambda name: order.append(name)), \
                 patch.object(instance, "compose", side_effect=compose):
                instance.start(["open-webui"])
            for dependency in ("ollama", "qdrant", "mcp"):
                self.assertLess(order.index(f"ready {dependency}"), order.index("open-webui"))

    def test_packaging_rules(self):
        for name in (".env", "cfg/auth.json", "x/.venv/foo", "models/foo.gguf", "service.db"):
            self.assertTrue(package.forbidden(Path(name)))
        self.assertTrue(package.selected(Path(".env.example")))
        self.assertFalse(package.selected(Path("tests/test_release.py")))
        with self.assertRaisesRegex(ValueError, "Potential credential"):
            package.scan("test", b"sk-" + b"x" * 40)


if __name__ == "__main__":
    unittest.main()
