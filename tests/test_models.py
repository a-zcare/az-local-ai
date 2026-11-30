"""Local model command tests using metadata and file fixtures."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agents"))
import models


class Models(unittest.TestCase):
    def test_hugging_face_repository_and_file_links(self):
        for source, name in (
            ("hf.co/team/Example-GGUF", "hf.co/team/Example-GGUF"),
            ("https://huggingface.co/team/Example-GGUF:Q4_K_M/", "hf.co/team/Example-GGUF:Q4_K_M"),
            ("https://hf.co/team/Example-GGUF?tab=files", "hf.co/team/Example-GGUF"),
            ("https://huggingface.co/team/Example-GGUF/blob/main/Example.Q4_K_M.gguf",
             "hf.co/team/Example-GGUF:Example.Q4_K_M.gguf"),
        ):
            with self.subTest(source=source):
                self.assertEqual(models.normalize_hf(source), name)
        for source in ("http://hf.co/team/model", "https://example.org/team/model",
                       "https://hf.co/team/model/tree/main", "hf.co/team",
                       "https://huggingface.co/team/model/blob/main/readme.md"):
            with self.subTest(source=source), self.assertRaises(models.ModelError):
                models.normalize_hf(source)

    def test_manifest_estimate_from_local_model_layers(self):
        manifest = {"config": {"size": 128}, "layers": [
            {"mediaType": "application/vnd.ollama.image.model", "size": 1_200_000_000},
            {"mediaType": "application/vnd.ollama.image.template", "size": 1000},
        ]}
        with patch.object(models, "read_json", return_value=manifest) as read:
            self.assertEqual(models.manifest_size("qwen3.5:9b"), 1_200_001_128)
            read.assert_called_once_with("https://registry.ollama.ai/v2/library/qwen3.5/manifests/9b")
            self.assertEqual(models.manifest_url("hf.co/team/model:Q8_0"),
                             "https://hf.co/v2/team/model/manifests/Q8_0")
            with self.assertRaises(models.ModelError):
                models.manifest_size("example:cloud")

    def test_modelfile_uses_single_absolute_path(self):
        with tempfile.TemporaryDirectory() as temp:
            sample = Path(temp) / "Файл модели [Q4].GGUF"
            sample.write_bytes(b"GGUFfixture")
            path, size = models.gguf_path(str(sample))
            expected = str(sample).replace("[", r"\[").replace("]", r"\]")
            self.assertEqual(models.modelfile_text(path), f'FROM "{expected}"\n')
            self.assertEqual(size, 11)
            sample.write_bytes(b"Other file")
            with self.assertRaises(models.ModelError):
                models.gguf_path(str(sample))
        for source in ("relative.gguf", "/data/model.txt", "/data/two\nlines.gguf"):
            with self.subTest(source=source), self.assertRaises(models.ModelError):
                models.modelfile_text(Path(source))

    def test_windows_drive_and_wsl_unc_paths(self):
        with tempfile.TemporaryDirectory() as temp:
            sample = Path(temp) / "model.gguf"
            sample.write_bytes(b"GGUF")
            windows = r"C:\Users\Example\model.gguf"
            with patch.object(models, "output", return_value=str(sample)) as translate:
                self.assertEqual(models.gguf_path(windows), (sample, 4))
                translate.assert_called_once_with("wslpath", "-u", windows)
            unc = r"\\wsl.localhost\Test" + str(sample).replace("/", "\\")
            with patch.dict(os.environ, {"WSL_DISTRO_NAME": "Test"}):
                self.assertEqual(models.gguf_path(unc), (sample, 4))

    def test_ollama_progress_formats(self):
        self.assertEqual(models.parse_progress("\x1b[1Gpulling abcdef123456:  45%"), ("download", "abcdef123456", 45))
        self.assertEqual(models.parse_progress("copying file sha256:deadbeef 18%"), ("copy", "deadbeef", 18))
        self.assertEqual(models.parse_progress("writing manifest"), ("write", None, None))

    def test_preflight_rejects_unconfirmed_size_and_low_space(self):
        params = {"source": "ollama", "value": "llama:1b", "name_checked": "llama:1b"}
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {"XDG_CONFIG_HOME": temp}):
            with (patch.object(models, "local_models", return_value=[]),
                  patch.object(models, "manifest_size", return_value=1024),
                  patch.object(models, "disk_free", return_value=512),
                  patch.object(models.subprocess, "Popen") as spawn):
                self.assertEqual(models.preview(params)[0]["disk_free"], 512)
                with self.assertRaisesRegex(models.ModelError, "estimate changed"):
                    models.mutate("start", {**params, "size": 128})
                with self.assertRaisesRegex(models.ModelError, "disk space"):
                    models.mutate("start", {**params, "size": 1024})
                spawn.assert_not_called()

    def test_inventory_usage_and_default_use_same_registry_as_runner(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {"XDG_CONFIG_HOME": temp, "AZ_STACK_DIR": temp}):
            stack = Path(temp)
            (stack / "litellm").mkdir()
            (stack / "litellm/config.yaml").write_text(
                "model_list:\n  - model_name: local\n    litellm_params:\n"
                "      model: ollama_chat/fixture\n      api_base: http://127.0.0.1:11434\n")
            (stack / "compose.yaml").write_text(
                "services:\n  open-webui:\n    environment:\n      OLLAMA_BASE_URL: http://127.0.0.1:11434\n"
                "      RAG_EMBEDDING_ENGINE: ollama\n      RAG_EMBEDDING_MODEL: fixture\n")
            row = {"name": "fixture:latest", "size": 4000, "modified_at": "2026-11-30T01:00:00Z"}
            with (patch.object(models, "local_models", return_value=[row]),
                  patch.object(models, "disk_free", return_value=8192),
                  patch.object(models, "gpu_memory", return_value=[]),
                  patch.object(models.subprocess, "run") as run):
                with self.assertRaisesRegex(models.ModelError, "Confirm removal"):
                    models.mutate("remove", {"name": row["name"]})
                run.assert_not_called()
                models.mutate("default", {"name": row["name"]})
                report = models.inventory()
            self.assertEqual(report["qwen"], row["name"])
            self.assertEqual(report["models"], [{**row, "qwen": True, "litellm": True, "open_webui": "configured"}])
            self.assertEqual(models.executors.registry_path().stat().st_mode & 0o777, 0o600)

    def test_cli_job_and_interrupted_worker(self):
        with tempfile.TemporaryDirectory() as temp:
            config = Path(temp) / "config"
            env = dict(os.environ, HOME=temp, XDG_CONFIG_HOME=str(config), AZ_CENTER_ROOT=str(ROOT))
            command = ["bash", str(ROOT / "agents/az-agents.sh"), "models", "job"]
            proc = subprocess.run(command, env=env, capture_output=True, text=True, check=True, timeout=15)
            self.assertEqual(json.loads(proc.stdout), {"job": None})
            with patch.dict(os.environ, env):
                fd = models.job_lock()
                try:
                    models.write_job({"name": "sample", "state": "running"})
                    self.assertEqual(models.job_status()["state"], "running")
                finally:
                    os.close(fd)
                self.assertEqual(models.job_status()["state"], "interrupted")

    def test_gguf_worker_invokes_ollama_create_with_modelfile(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {"XDG_CONFIG_HOME": temp}):
            sample = Path(temp) / "sample with spaces.gguf"
            sample.write_bytes(b"GGUF")
            fd = models.job_lock()

            def create(command, job, lock_fd):
                self.assertEqual(command[:3], ["create", "sample", "-f"])
                self.assertEqual(Path(command[3]).read_text(), f'FROM "{sample}"\n')
                self.assertEqual(models.job_status()["state"], "running")
                self.assertEqual(lock_fd, fd)
                return True

            payload = {"name": "sample", "path": str(sample), "size": 4}
            with (patch.object(models.json, "load", return_value=payload),
                  patch.object(models, "run_ollama", side_effect=create)):
                models.worker(fd)
            self.assertEqual(models.job_status()["state"], "done")
