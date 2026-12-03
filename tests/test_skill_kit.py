import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
KIT = ROOT / "agents/skill_kit.py"
GIT_ID = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
          "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}


def skill(folder, name, text="Do the thing.", base=".agents/skills"):
    target = Path(folder) / base / name
    target.mkdir(parents=True, exist_ok=True)
    (target / "SKILL.md").write_text(f"---\nname: {name}\ndescription: test\n---\n\n{text}\n", encoding="utf-8")


class SkillKitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.env = os.environ | GIT_ID | {
            "XDG_CONFIG_HOME": str(self.base / "config"), "XDG_DATA_HOME": str(self.base / "data"),
            "HOME": str(self.base / "home")}
        (self.base / "home").mkdir()
        self.project = self.base / "project"
        self.project.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def run_kit(self, *args, ok=True):
        result = subprocess.run([sys.executable, str(KIT), *args], env=self.env, cwd=self.base,
                                capture_output=True, text=True)
        if ok:
            self.assertEqual(result.returncode, 0, result.stderr)
        else:
            self.assertNotEqual(result.returncode, 0, result.stdout)
        return result

    def config(self):
        return json.loads((self.base / "config/az-agents/skills.json").read_text())

    def git(self, cwd, *args):
        return subprocess.check_output(["git", "-C", str(cwd), *args], env=self.env, text=True).strip()

    def upstream(self, skills=("alpha",), licensed=True):
        work = self.base / "upstream-work"
        bare = self.base / "upstream.git"
        work.mkdir()
        self.git(work, "init", "-q", "-b", "main")
        for name in skills:
            skill(work, name, f"{name} v1")
        if licensed:
            (work / "LICENSE").write_text("MIT\n")
        self.git(work, "add", "-A")
        self.git(work, "commit", "-qm", "v1")
        subprocess.check_call(["git", "clone", "-q", "--bare", str(work), str(bare)], env=self.env)
        self.git(work, "remote", "add", "origin", str(bare))
        return work, bare

    def commit(self, work, message):
        self.git(work, "add", "-A")
        self.git(work, "commit", "-qm", message)
        self.git(work, "push", "-q", "origin", "main")
        return self.git(work, "rev-parse", "HEAD")

    def local(self, name, skills, licensed=True):
        folder = self.base / name
        for item in skills:
            skill(folder, item, f"{item} from {name}", base="skills")
        if licensed:
            (folder / "LICENSE").write_text("Apache-2.0\n")
        return folder

    def test_git_source_add_update_rollback_remove(self):
        work, bare = self.upstream()
        first = self.git(work, "rev-parse", "HEAD")
        self.run_kit("add-source", "--name", "kit", "--git", str(bare), "--ref", "main")
        source = self.config()["sources"][0]
        self.assertEqual((source["type"], source["revisions"], source["enabled"]), ("git", [first], True))
        clone = Path(source["path"])
        self.assertEqual(clone, self.base / "data/az-agents/kits/kit")
        self.assertFalse((clone / ".agents").exists(), "git sources are never checked out")
        self.assertIn("kit", self.run_kit("sources").stdout)

        skill(work, "alpha", "alpha v2")
        second = self.commit(work, "v2")
        self.run_kit("update-source", "--name", "kit")
        self.assertEqual(self.config()["sources"][0]["revisions"], [first, second])
        self.run_kit("enable")
        self.assertIn("alpha v2", self.run_kit("preview", "--skill", "alpha").stdout)
        self.assertEqual(self.config()["versions"][-1], [str(clone), second])

        (work / "LICENSE").unlink()
        self.commit(work, "drop license")
        self.assertIn("no LICENSE", self.run_kit("update-source", "--name", "kit", ok=False).stderr)
        self.assertEqual(self.config()["sources"][0]["revisions"], [first, second])

        self.run_kit("rollback", "--name", "kit")
        self.assertIn("alpha v1", self.run_kit("preview", "--skill", "alpha").stdout)
        self.run_kit("rollback", "--name", "kit", ok=False)

        self.run_kit("remove-source", "--name", "kit")
        self.assertEqual(self.config()["sources"], [])
        self.assertFalse(clone.exists())

    def test_git_rollback_rechecks_license_and_preserves_managed_pins(self):
        work, bare = self.upstream(licensed=False)
        first = self.git(work, "rev-parse", "HEAD")
        self.run_kit("add-source", "--name", "kit", "--git", str(bare))
        (work / "LICENSE").write_text("MIT\n")
        second = self.commit(work, "add license")
        self.run_kit("update-source", "--name", "kit")
        self.run_kit("enable-source", "--name", "kit")

        self.run_kit("rollback", "--name", "kit")
        source = self.config()["sources"][0]
        self.assertEqual(source["revisions"], [first])
        self.assertFalse(source["enabled"])
        self.assertFalse(source["license"])
        self.assertEqual(self.git(source["path"], "rev-parse", f"refs/az/pins/{second}"), second)
        self.run_kit("enable-source", "--name", "kit", ok=False)

    def test_git_source_never_runs_hooks_or_installers(self):
        work, bare = self.upstream()
        marker = self.base / "ran"
        (work / "install.sh").write_text(f"#!/bin/sh\ntouch {marker}\n")
        (work / ".gitmodules").write_text('[submodule "x"]\n\tpath = x\n\turl = https://example.invalid/x\n')
        self.commit(work, "installer")
        for name in ("post-update", "upload-pack", "pre-upload-pack"):
            hook = bare / "hooks" / name
            hook.write_text(f"#!/bin/sh\ntouch {marker}\n")
            hook.chmod(0o755)
        self.run_kit("add-source", "--name", "kit", "--git", str(bare))
        self.run_kit("update-source", "--name", "kit")
        self.assertFalse(marker.exists())

    def test_invalid_git_url_and_ref_are_rejected(self):
        self.run_kit("add-source", "--name", "kit", "--git", "--upload-pack=touch", ok=False)
        _, bare = self.upstream()
        self.run_kit("add-source", "--name", "kit", "--git", str(bare), "--ref", "-x", ok=False)
        self.run_kit("add-source", "--name", "Bad Name", "--git", str(bare), ok=False)
        self.assertFalse((self.base / "data/az-agents/kits/kit").exists())

    def test_local_source_link_and_copy(self):
        folder = self.local("mine", ["beta"])
        self.run_kit("add-source", "--name", "linked", "--path", str(folder))
        self.run_kit("add-source", "--name", "copied", "--path", str(folder), "--copy")
        linked, copied = self.config()["sources"]
        self.assertEqual(linked["path"], str(folder))
        self.assertFalse((self.base / "data/az-agents/kits/linked").exists())
        copy_dir = self.base / "data/az-agents/kits/copied" / copied["revisions"][0]
        self.assertTrue((copy_dir / "skills/beta/SKILL.md").is_file())

        skill(folder, "beta", "beta changed", base="skills")
        self.run_kit("enable")
        self.assertIn("beta changed", self.run_kit("preview", "--skill", "beta").stdout)
        self.run_kit("disable-source", "--name", "linked")
        self.assertIn("beta from mine", self.run_kit("preview", "--skill", "beta").stdout)
        self.run_kit("update-source", "--name", "copied")
        self.assertIn("beta changed", self.run_kit("preview", "--skill", "beta").stdout)
        self.run_kit("rollback", "--name", "copied")
        self.assertIn("beta from mine", self.run_kit("preview", "--skill", "beta").stdout)

        self.run_kit("remove-source", "--name", "linked")
        self.run_kit("remove-source", "--name", "copied")
        self.assertTrue((folder / "skills/beta/SKILL.md").is_file(), "linked folders are never deleted")
        self.assertFalse((self.base / "data/az-agents/kits/copied").exists())

    def test_source_without_license_is_added_disabled(self):
        folder = self.local("unlicensed", ["gamma"], licensed=False)
        result = self.run_kit("add-source", "--name", "nolicense", "--path", str(folder))
        self.assertIn("no LICENSE", result.stderr)
        self.assertEqual((self.config()["sources"][0]["enabled"], self.config()["sources"][0]["license"]),
                         (False, False))
        self.run_kit("enable-source", "--name", "nolicense", ok=False)
        self.run_kit("enable")
        self.run_kit("preview", "--skill", "gamma", ok=False)
        (folder / "LICENSE").write_text("MIT\n")
        self.run_kit("update-source", "--name", "nolicense")
        self.run_kit("enable-source", "--name", "nolicense")
        self.assertIn("gamma from unlicensed", self.run_kit("preview", "--skill", "gamma").stdout)

    def test_name_priority_custom_then_source_order(self):
        first = self.local("first", ["shared", "one"])
        second = self.local("second", ["shared", "two"])
        self.run_kit("add-source", "--name", "first", "--path", str(first))
        self.run_kit("add-source", "--name", "second", "--path", str(second))
        self.run_kit("enable")
        preview = self.run_kit("preview", "--skill", "shared", "--skill", "two").stdout
        self.assertIn("shared from first", preview)
        self.assertIn("## shared (first)", preview)
        self.assertIn("## two (second)", preview)
        status = json.loads(self.run_kit("status").stdout)
        self.assertEqual(status["skills"]["shared"], {"source": "first", "shadowed": ["second"]})

        own = self.base / "own"
        skill(own, "shared", "shared mine", base=".")
        (own / "LICENSE").write_text("MIT\n")
        result = self.run_kit("custom", "--skill", "shared", "--dir", str(own / "shared"),
                              "--license-file", str(own / "LICENSE"))
        self.assertIn("takes priority", result.stderr)
        self.assertIn("## shared (custom)", self.run_kit("preview", "--skill", "shared").stdout)
        self.assertEqual(json.loads(self.run_kit("status").stdout)["skills"]["shared"]["source"], "custom")

    def test_custom_file_dir_copy_and_remove(self):
        own = self.base / "own"
        skill(own, "solo", "solo text", base=".")
        (own / "LICENSE").write_text("MIT\n")
        self.run_kit("custom", "--skill", "solo", "--file", str(own / "solo/SKILL.md"), ok=False)
        self.run_kit("custom", "--skill", "solo", "--file", str(own / "solo/SKILL.md"),
                     "--license-file", str(own / "LICENSE"), "--copy")
        copied = self.base / "data/az-agents/custom/solo"
        self.assertTrue((copied / "SKILL.md").is_file())
        self.assertEqual(self.config()["custom"]["solo"][0], str(copied / "SKILL.md"))
        self.run_kit("select", "--provider", "codex", "--project", str(self.project), "--skill", "solo")
        self.run_kit("enable")
        self.assertIn("solo text", self.run_kit("preview", "--project", str(self.project)).stdout)

        result = self.run_kit("remove-custom", "--skill", "solo")
        self.assertIn("unavailable", result.stderr)
        self.assertFalse(copied.exists())
        self.assertTrue((own / "solo/SKILL.md").is_file())
        self.assertEqual(self.config()["custom"], {})
        self.run_kit("remove-custom", "--skill", "solo", ok=False)
        preview = self.run_kit("preview", "--project", str(self.project))
        self.assertEqual(preview.stdout.strip(), "")

        (own / "solo/LICENSE").write_text("MIT\n")
        self.run_kit("custom", "--skill", "solo", "--dir", str(own / "solo"))
        self.assertEqual(self.config()["custom"]["solo"], [str(own / "solo/SKILL.md"), str(own / "solo/LICENSE")])
        self.run_kit("custom", "--skill", "other", "--dir", str(own / "solo"), ok=False)

    def test_migration_from_legacy_versions_keeps_project_choices(self):
        work, bare = self.upstream(skills=("az-delivery",))
        old = self.git(work, "rev-parse", "HEAD")
        legacy = {"enabled": True, "versions": [[str(work), old]],
                  "projects": {str(self.project): {"codex": ["az-delivery"]}}, "custom": {}}
        target = self.base / "config/az-agents/skills.json"
        target.parent.mkdir(parents=True)
        target.write_text(json.dumps(legacy))
        self.assertIn("az-delivery v1", self.run_kit("preview", "--project", str(self.project)).stdout)
        self.assertIn("legacy", self.run_kit("sources").stdout)

        skill(work, "az-delivery", "az-delivery v2")
        new = self.commit(work, "v2")
        self.run_kit("migrate", "--git", str(bare), "--ref", "main")
        data = self.config()
        source = data["sources"][0]
        self.assertEqual((source["name"], source["url"], source["ref"], source["revisions"], source["enabled"]),
                         ("az-agent-kit", str(bare), "main", [new], True))
        self.assertEqual(data["projects"], legacy["projects"])
        self.assertEqual(data["versions"], [[source["path"], new]])
        self.assertIn("az-delivery v2", self.run_kit("preview", "--project", str(self.project)).stdout)
        self.assertIn("already migrated", self.run_kit("migrate", "--git", str(bare)).stdout)

    def test_runner_render_uses_stored_selection(self):
        folder = self.local("kit", ["az-delivery"])
        self.run_kit("add-source", "--name", "kit", "--path", str(folder))
        self.run_kit("enable")
        sys.path.insert(0, str(ROOT / "agents"))
        try:
            import importlib
            module = importlib.import_module("skill_kit")
            module = importlib.reload(module)
            module.CONFIG = self.base / "config/az-agents/skills.json"
            module.KITS = self.base / "data/az-agents/kits"
            text = module.render("codex", self.project, "development", automatic=True)
        finally:
            sys.path.remove(str(ROOT / "agents"))
        self.assertIn("az-delivery from kit", text)


if __name__ == "__main__":
    unittest.main()
