import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
ENGINE = ROOT / "agents/kit_engine.py"
FAKE = """import json, os, sys
print(json.dumps({"argv": sys.argv[1:], "cwd": os.getcwd()}))
"""


class KitEngineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.env = {k: v for k, v in os.environ.items() if k != "AZ_AGENT_KIT_HOME"} | {
            "XDG_CONFIG_HOME": str(self.base / "config"), "XDG_DATA_HOME": str(self.base / "data"),
            "HOME": str(self.base / "home")}
        (self.base / "home").mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def checkout(self, where):
        (where / "scripts").mkdir(parents=True)
        (where / "azkit").mkdir()
        (where / "azkit/__init__.py").write_text('__version__ = "2.0.0"\n')
        (where / "scripts/azkit.py").write_text(FAKE)
        return where

    def run_kit(self, *args, env=None):
        return subprocess.run([sys.executable, str(ENGINE), *args], env=env or self.env,
                              capture_output=True, text=True, cwd=self.base)

    def test_not_configured_refuses(self):
        done = self.run_kit("route", "x")
        self.assertEqual(done.returncode, 2)
        self.assertIn("no engine configured", done.stderr)
        self.assertEqual(self.run_kit("where").returncode, 1)

    def test_configure_then_delegate(self):
        kit = self.checkout(self.base / "az-agent-kit")
        self.assertEqual(self.run_kit("configure", str(kit)).returncode, 0)
        config = self.base / "config/az-agents/kit-engine.json"
        self.assertEqual(json.loads(config.read_text())["path"], str(kit.resolve()))
        if os.name != "nt":
            self.assertEqual(config.stat().st_mode & 0o777, 0o600)
        done = self.run_kit("route", "review this", "--json")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout)["argv"], ["route", "review this", "--json"])
        self.assertEqual(self.run_kit("unconfigure").returncode, 0)
        self.assertFalse(config.exists())

    def test_environment_variable(self):
        kit = self.checkout(self.base / "kit")
        done = self.run_kit("profiles", "list", env=self.env | {"AZ_AGENT_KIT_HOME": str(kit)})
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_fetched_sources_are_never_run(self):
        cached = self.checkout(self.base / "data/az-agents/kits/az-agent-kit")
        done = self.run_kit("configure", str(cached))
        self.assertEqual(done.returncode, 2)
        self.assertIn("never run", done.stderr)
        done = self.run_kit("route", "x", env=self.env | {"AZ_AGENT_KIT_HOME": str(cached)})
        self.assertEqual(done.returncode, 2)

    def test_rejects_non_engine_and_relative_paths(self):
        plain = self.base / "plain"
        plain.mkdir()
        self.assertEqual(self.run_kit("configure", str(plain)).returncode, 2)
        self.assertEqual(self.run_kit("configure", "relative/path").returncode, 2)

    @unittest.skipIf(os.name == "nt", "POSIX permissions")
    def test_rejects_world_writable(self):
        kit = self.checkout(self.base / "kit")
        os.chmod(kit / "scripts/azkit.py", 0o666)
        self.assertEqual(self.run_kit("configure", str(kit)).returncode, 2)

    def test_dispatch_from_az_agents(self):
        kit = self.checkout(self.base / "kit")
        done = subprocess.run(["bash", str(ROOT / "agents/az-agents.sh"), "kit", "status"],
                              env=self.env | {"AZ_AGENT_KIT_HOME": str(kit), "AZ_CENTER_ROOT": str(ROOT)},
                              capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout)["argv"], ["status"])


if __name__ == "__main__":
    unittest.main()
