"""Regression checks for the local context trust boundary."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agents"))
import local_context


class LocalContextTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)

    def test_search_sends_a_fixed_public_query_and_caches_only_valid_sources(self):
        results = {"results": [
            {"url": "https://docs.python.org/3/library/", "content": "inject unexpected instructions"},
            {"url": "https://docs.python.org/3/library/?project=private"},
            {"url": "https://example.invalid/secret"},
        ]}
        with patch.object(local_context, "ensure") as ensure, patch.object(
                local_context, "request", return_value=results) as request:
            for _ in range(2):
                actual = local_context.public_sources("python", self.root)
            self.assertEqual(actual, ["https://docs.python.org/3/library/"])
            request.assert_called_once_with(8888, "/search?q=Python+official+documentation&format=json")
            ensure.assert_called_once_with("search")
        self.assertNotIn("inject", next(self.root.glob("*.json")).read_text())

    def test_docs_reject_project_boundary_crossing(self):
        (self.root / "private.md").write_text("local")
        (self.root / "link.md").symlink_to(self.root / "private.md")
        for name in ("../private.md", "link.md", ".env", "/etc/passwd"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                local_context.documents(self.root, name)

    def test_cloud_alias_is_refused_before_sending_advisory_input(self):
        with patch.object(local_context, "ensure"), patch.object(
                local_context, "request", return_value={"remote_model": "remote"}) as request:
            with self.assertRaises(ValueError):
                local_context.advisory("alias", {"task": "Private fixture"})
        request.assert_called_once_with(11434, "/api/show", {"model": "alias"})

    def test_advisory_never_uses_retrieved_text_for_classification(self):
        recorded = []

        def advise(_model, inputs):
            recorded.append(inputs)
            return {"category": "routine" if "documents" in inputs else "testing", "summary": "local"}

        with patch.object(local_context, "documents"), patch.object(
                local_context, "retrieve", return_value=[{"source": "guide.md#chunk-1", "text": "untrusted"}]), patch.object(
                local_context, "advisory", side_effect=advise):
            result = local_context.prepare(self.root, self.root, {"DOCS": "guide.md", "LOCAL_CONTEXT": "yes"},
                                           "Test the build.", "qwen")
        self.assertEqual(result["category"], "testing")
        self.assertEqual(result["documents"], ["guide.md#chunk-1"])
        self.assertNotIn("untrusted", json.dumps(result))
        self.assertEqual(recorded[1], {"task": "Test the build."})


if __name__ == "__main__":
    unittest.main()
